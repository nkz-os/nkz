import logging
import asyncio
from contextlib import asynccontextmanager
from typing import Any, Optional

import asyncpg
from fastapi import FastAPI
from prometheus_client import make_asgi_app

from telemetry_worker.calibration import CalibrationService
from telemetry_worker.config import Settings
from telemetry_worker.dedup import NotificationDedup
from telemetry_worker.event_sink import PostgreSQLSink
from telemetry_worker.inbox import LATE_QUEUE, NotificationInbox
from telemetry_worker.inbox_consumer import InboxConsumer
from telemetry_worker.late_consumer import (
    AllGates,
    ChunkOps,
    CpuIdleGate,
    MAINTENANCE_COMMAND_TIMEOUT_SECONDS,
    LateQueueConsumer,
    LiveQueueGate,
    parse_blackouts,
)
from telemetry_worker.geometry_backfill import run_geometry_backfill
from telemetry_worker.health_checker import HealthChecker
from telemetry_worker.observation_lookup import ObservationLookup
from telemetry_worker.notification_handler import (
    init_handler,
    router as notification_router,
)
from telemetry_worker.profiles import ProfileService
from telemetry_worker.recompute import RecomputeLoop, recompute_interval_from_env
from telemetry_worker.routers import health
from telemetry_worker.subscription_manager import (
    ensure_subscriptions_for_all_tenants,
    run_subscription_reconcile,
)

# Configure Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def _on_background_task_done(task: asyncio.Task, name: str, shutting_down: bool) -> None:
    """Done-callback of the subscription and backfill tasks: they only end at shutdown
    (the backfill also when it has finished). Ending by an exception is logged ERROR, so a
    task that died is not mistaken for one still running."""
    if shutting_down or task.cancelled() or task.exception() is None:
        return
    logger.error(
        f"background_task_ended name={name} error={task.exception()!r}", exc_info=task.exception(),
    )


def late_consumer_from_settings(
    settings: Settings, sink_pool: Any, live_inbox: NotificationInbox, lock_pool: Any, maintenance_pool: Any,
) -> Optional[LateQueueConsumer]:
    """The late queue's consumer when switched on (LATE_QUEUE_ENABLED), else None.

    Its own lock pool (its advisory lock is per queue) and its own maintenance pool: a chunk
    operation holds a connection for minutes and must not take one from the sink pool.
    """
    if not settings.late_queue_enabled:
        return None
    gate = AllGates([LiveQueueGate(live_inbox), CpuIdleGate(min_idle=settings.late_queue_min_cpu_idle)])
    return LateQueueConsumer(
        NotificationInbox(sink_pool, queue=LATE_QUEUE), lock_pool, ChunkOps(maintenance_pool), gate,
        blackouts=parse_blackouts(settings.late_queue_blackouts_utc),
    )


def _on_late_consumer_task_done(task: asyncio.Task, shutting_down: bool) -> None:
    """Done-callback of the late queue's consumer: like the live one, it only ends at shutdown.

    Ending any other way leaves the late queue unread, and nothing else would show it: its rows
    count no failed window (none dies) and the late_* series have no alert. Logged CRITICAL.
    """
    if shutting_down:
        return
    if task.cancelled():
        reason, exc = "cancelled", None
    else:
        exc = task.exception()
        reason = "exception" if exc is not None else "returned"
    logger.critical(
        f"late_consumer_task_ended reason={reason} error={exc!r} - readings of compressed weeks "
        f"wait in the late queue, no longer written by this replica",
        exc_info=exc,
    )


def _on_consumer_task_done(task: asyncio.Task, shutting_down: bool) -> None:
    """Done-callback of the inbox consumer task: it only ends at shutdown.

    Ending any other way (an exception, a return, a cancel) leaves this replica storing
    notifications that nobody processes: logged CRITICAL with the error.
    """
    if shutting_down:
        return
    if task.cancelled():
        reason, exc = "cancelled", None
    else:
        exc = task.exception()
        reason = "exception" if exc is not None else "returned"
    logger.critical(
        f"inbox_consumer_task_ended reason={reason} error={exc!r} - notifications are "
        f"stored in the inbox but no longer processed by this replica",
        exc_info=exc,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("Telemetry Worker starting up...")

    settings = Settings()

    # Initialize async connection pool (shared between sink and profiles)
    sink = PostgreSQLSink(
        dsn=settings.postgres_url,
        max_pool=20,
    )
    await sink.start()
    await sink.require_cutoffs()

    # ProfileService gets the same pool for async DB queries
    profile_service = ProfileService(settings, pool=sink._pool)

    # Health checker (evaluates sensor thresholds from Orion healthConfig)
    health_checker = HealthChecker(
        orion_url=settings.orion_url,
        redis_url=settings.redis_url,
        context_url=settings.context_url,
        redis_password=settings.redis_password or None,
    )
    await health_checker.start()

    # Calibration service
    calibration_service = CalibrationService(
        redis_url=settings.redis_url,
        pg_pool=sink._pool,
        redis_password=settings.redis_password or None,
    )
    await calibration_service.start()

    # Notification dedup (drops duplicate Orion-LD redeliveries before write)
    dedup = NotificationDedup(
        redis_url=settings.redis_url,
        enabled=settings.telemetry_dedup_enabled,
        redis_password=settings.redis_password or None,
    )
    await dedup.start()

    # Wire dependencies into notification handler
    observation_lookup = ObservationLookup(sink._pool)
    inbox = NotificationInbox(sink._pool)
    init_handler(
        settings, profile_service, sink, health_checker, calibration_service, dedup,
        observation_lookup=observation_lookup,
        geometry_pool=sink._pool,
        inbox=inbox,
    )

    # Inbox consumer: only now, with the handler wired and the sink pool started (an
    # unwired handler would let rows be acknowledged unprocessed). Its advisory lock
    # lives on a dedicated one-connection pool (no connection until it is first
    # needed), so the lock's lifetime is independent of the sink pool.
    lock_pool = await asyncpg.create_pool(
        dsn=settings.postgres_url, min_size=0, max_size=1, command_timeout=30
    )
    consumer_stopping = asyncio.Event()
    # Late data in a compressed chunk is moved to LATE_QUEUE, never decompressed here;
    # the late queue's consumer (off unless LATE_QUEUE_ENABLED) writes it, one week per window.
    consumer_task = asyncio.create_task(InboxConsumer(inbox, lock_pool, defer_to=LATE_QUEUE).run())
    consumer_task.add_done_callback(
        lambda task: _on_consumer_task_done(task, shutting_down=consumer_stopping.is_set())
    )
    late_pools = []
    late_task = None
    if settings.late_queue_enabled:
        late_pools = [  # lock pool as the live one's; maintenance pool above every chunk-operation cap
            await asyncpg.create_pool(dsn=settings.postgres_url, min_size=0, max_size=1, command_timeout=timeout)
            for timeout in (30, MAINTENANCE_COMMAND_TIMEOUT_SECONDS)
        ]
        late_consumer = late_consumer_from_settings(
            settings, sink._pool, inbox, lock_pool=late_pools[0], maintenance_pool=late_pools[1])
        late_task = asyncio.create_task(late_consumer.run())
        late_task.add_done_callback(
            lambda task: _on_late_consumer_task_done(task, shutting_down=consumer_stopping.is_set())
        )

    # Audited recompute of stored observation context (contract 8.6); only with
    # the observation lookup wired. A bad interval value fails startup loudly.
    recompute_task = None
    if observation_lookup is not None:
        recompute = RecomputeLoop(
            sink._pool, observation_lookup, interval_s=recompute_interval_from_env()
        )
        recompute_task = asyncio.create_task(recompute.run())

    # NGSI-LD subscriptions, in the background: the start pass once this service receives
    # (it re-arms paused ones, see run_subscription_reconcile), retried until complete;
    # then an extra pass 240 s later (retires replaced subscriptions within minutes) and
    # one every 60 minutes.
    subscriptions_complete = asyncio.Event()
    subscription_task = asyncio.create_task(
        run_subscription_reconcile(ensure_subscriptions_for_all_tenants, complete=subscriptions_complete)
    )
    subscription_task.add_done_callback(
        lambda task: _on_background_task_done(
            task, "subscription_task", shutting_down=consumer_stopping.is_set())
    )

    # The geometry subscription only fires on a create or a location change, so
    # features that already exist are backfilled here, in the background: readiness
    # does not wait for it. It lists after the first complete subscription pass (or a
    # time limit), so a change made while it lists is still notified, and retries what
    # failed until Orion and the database answer (see run_geometry_backfill).
    backfill_task = asyncio.create_task(
        run_geometry_backfill(sink._pool, subscriptions_complete=subscriptions_complete)
    )
    backfill_task.add_done_callback(
        lambda task: _on_background_task_done(
            task, "backfill_task", shutting_down=consumer_stopping.is_set())
    )

    yield

    # Shutdown: stop the inbox consumer first, while what it uses is still up; rows in
    # flight stay in the inbox and are processed again (a row whose write committed left
    # the inbox in that transaction, see EventSink.write). Ending its
    # lock connection releases the lock for the other replica.
    consumer_stopping.set()
    consumer_task.cancel()
    try:
        await consumer_task
    except asyncio.CancelledError:
        pass
    try:
        await asyncio.wait_for(lock_pool.close(), 10)
    except Exception as e:
        logger.warning(f"Inbox lock pool did not close cleanly: {e!r}")
        lock_pool.terminate()
    if late_task is not None:
        late_task.cancel()
        try:
            await late_task
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"late_consumer_task ended with an error: {e!r}")
    for pool in late_pools:
        try:
            await asyncio.wait_for(pool.close(), 10)
        except Exception as e:
            logger.warning(f"Late-queue pool did not close cleanly: {e!r}")
            pool.terminate()

    # Cancel the subscription task and close pool
    # A task that already ended with an error must not stop the rest of the shutdown
    # (its error was logged by _on_background_task_done).
    subscription_task.cancel()
    try:
        await subscription_task
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.error(f"subscription_task ended with an error: {e!r}")
    backfill_task.cancel()
    try:
        await backfill_task
    except asyncio.CancelledError:
        pass
    except Exception as e:
        logger.error(f"backfill_task ended with an error: {e!r}")
    if recompute_task is not None:
        recompute_task.cancel()
        try:
            await recompute_task
        except asyncio.CancelledError:
            pass
    await dedup.stop()
    await calibration_service.stop()
    await health_checker.stop()
    await sink.stop()
    logger.info("Telemetry Worker shut down.")


app = FastAPI(
    title="Nekazari Telemetry Worker",
    version="2.0.0",
    lifespan=lifespan,
)

app.include_router(health.health_router)
app.include_router(notification_router)
app.mount("/metrics", make_asgi_app())

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)
