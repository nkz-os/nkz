"""
Notifications Blueprint — Device/ManufacturingMachine → DeviceMeasurement pipeline.
"""

import asyncio
import json
import logging
import os
from time import monotonic
from typing import Any, Dict, List, Optional

import psycopg2
import requests
from flask import Blueprint, jsonify, request
from prometheus_client import Counter
from psycopg2.extras import RealDictCursor

from common.active_tenants import ACTIVE_TENANT_IDS_SQL
from entity_turn import EntityTurns
from nkz_platform_sdk import SubscriptionRegistrar, SyncOrionClient
from nkz_platform_sdk.notify_auth import (
    accept_master_from_env,
    derived_tokens_from_env,
    verify_notification,
)

logger = logging.getLogger(__name__)

notifications_bp = Blueprint('notifications', __name__)

# ── Configuration ──────────────────────────────────────────────────────
ORION_URL = os.getenv('ORION_URL', 'http://orion-ld-service:1026')
SERVICE_HOST = os.getenv('SERVICE_HOST', 'entity-manager-service')
SERVICE_PORT = os.getenv('SERVICE_PORT', '5000')
# Device/ManufacturingMachine -> DeviceMeasurement pipeline (see
# ensure_device_measurement_subscriptions below). The SDK's SubscriptionRegistrar
# carries the receiver auth header in receiverInfo (master secret, or the derived
# per-tenant token behind NKZ_NOTIFY_DERIVED_TOKENS), and the route is flag-gated
# like the other receivers (NOTIFY_REQUIRE_INTERNAL_SECRET).
DEVICE_MEASUREMENT_NOTIFICATION_URL = (
    f'http://{SERVICE_HOST}:{SERVICE_PORT}/api/internal/notify/measurements'
)
POSTGRES_URL = os.getenv('POSTGRES_URL', '')
INTERNAL_SERVICE_SECRET = os.getenv('INTERNAL_SERVICE_SECRET', '')

DEFAULT_TENANT = 'platform'

# Readings of one device are written in arrival order: gunicorn threads would otherwise let
# an older reading land last and stay as the current value.
_device_turns = EntityTurns()

# The broker (Orion-LD 1.15, default -httpTimeout; measured): it waits BROKER_NOTIFICATION_TIMEOUT_SECONDS
# for the answer to a notification, then closes the connection and counts a failure; a non-2xx answer
# is a failure too. A success resets the count; three failures in a row pause the subscription
# (status paused, isActive false). A paused subscription sends nothing and does not come back by
# itself; what it did not send is never sent (no redelivery). The subscription watchdog re-arms it
# within about a minute, so a pause loses that minute of every device of the tenant. The broker sends
# notifications of one subscription in parallel: two readings of one device can be handled at once.
# A handler that ends after the broker gave up still writes its reading.
BROKER_NOTIFICATION_TIMEOUT_SECONDS = 5

# The wait for a device's turn: one budget for the whole notification, whatever the number of
# devices in it, so the turn adds at most DEVICE_TURN_WAIT_BUDGET_SECONDS to the answer. A device
# whose turn is not free by then is written without its turn, counted and logged: nothing is
# dropped, an older reading may land after it. Threads parked on the turn: at most one per hung
# device, for at most 1 s at a time. With the image default (2 workers x 2 threads) they run out
# only if four devices hang at once and each sends again within the second; a deployment that runs
# a single worker with a single thread never waits for a turn, because no other request runs.
DEVICE_TURN_WAIT_BUDGET_SECONDS = 1.0

# The profile read: bounds against a hang, not a fit within the broker's budget (a read that
# takes seconds already costs the delivery). It had none.
PROFILE_READ_CONNECT_TIMEOUT_SECONDS = 5
PROFILE_READ_STATEMENT_TIMEOUT_MS = 5000
# A peer that goes silent mid-query (statement_timeout is the server's: it cannot end a read the
# server never answers): keepalive probes after 3 s idle, every 2 s, 2 misses -> dead in ~7 s;
# tcp_user_timeout bounds data sent and not acknowledged.
PROFILE_READ_KEEPALIVES = {
    'keepalives': 1, 'keepalives_idle': 3, 'keepalives_interval': 2, 'keepalives_count': 2,
    'tcp_user_timeout': 7000,
}
DEVICE_TURN_TIMEOUTS = Counter(
    'entity_manager_device_turn_timeouts_total',
    'Device readings written without their turn: the wait for the one ahead passed its bound.',
)
PROFILE_READ_FAILURES = Counter(
    'entity_manager_profile_read_failures_total',
    'Device readings dropped because their sensor profile could not be read (not: had none).',
)
DM_WRITER_READ_FAILURES = Counter(
    'entity_manager_dm_writer_read_failures_total',
    'Device readings whose writer could not be read: written by entity-manager, a duplicate of the '
    "IoT Agent's is preferred to a hole.",
)
# The answer to a notification whose profile could not be read. 2xx: the broker never redelivers,
# so a non-2xx recovers nothing, and three in a row pause the subscription for every device of the
# tenant (see the note on the broker above). The drop is counted and logged instead.
PROFILE_READ_FAILED_STATUS = 200


class ProfileReadError(Exception):
    """The sensor profile could not be read (timeout, connection, query): not the same as none."""


def _db_error(exc: Exception) -> str:
    """Class and SQLSTATE of a database error, never its text: libpq quotes pieces of a malformed
    connection string in its messages, password included."""
    return f"{type(exc).__name__} sqlstate={getattr(exc, 'pgcode', None) or '-'}"


# ── Subscription management ──────────────────────────────────────────


def _get_active_tenants() -> list:
    if not POSTGRES_URL:
        return [DEFAULT_TENANT]
    try:
        conn = psycopg2.connect(POSTGRES_URL)
        try:
            cur = conn.cursor()
            cur.execute(ACTIVE_TENANT_IDS_SQL)
            rows = cur.fetchall()
            cur.close()
            return [r[0] for r in rows]
        finally:
            conn.close()
    except Exception as e:
        logger.error('Error querying active tenants: %s', e)
        return [DEFAULT_TENANT]


# ── Device/ManufacturingMachine -> DeviceMeasurement subscriptions ────
#
# entity-manager reads Device and ManufacturingMachine attribute updates and turns them
# into DeviceMeasurement entities (see _handle_device_measurement_notification below and
# blueprints/measurements.py:build_measurements). Deliberately NOT subscribed here:
# DeviceMeasurement itself — that is what this pipeline WRITES, so subscribing to it would
# feed entity-manager its own output.
#
# Uses the SDK's SubscriptionRegistrar (deterministic subscription id + Orion's own 409 as
# the concurrency arbiter) rather than the hand-rolled list-then-create above: this service
# runs under gunicorn with several worker processes, and a plain listing read is not safe
# against several of them calling ensure at once.
#
# No throttling: Orion applies it per subscription, and each of these covers every entity of
# its type in a tenant, so any window would drop readings from other devices publishing inside
# it. `throttling: None` makes the SDK omit the key (an omitted field would mean its default).
DEVICE_MEASUREMENT_SUBSCRIPTIONS = [
    {'type': 'Device', 'throttling': None},
    {'type': 'ManufacturingMachine', 'throttling': None},
]


def registrar_auth_kwargs() -> dict:
    """Receiver-auth kwargs for the SDK registrar (shared by every creator here).

    With a master secret the registrar emits it as the legacy header or, when
    NKZ_NOTIFY_DERIVED_TOKENS is on, a token bound to the tenant and the receiver
    host, so the broker never stores the master. No secret: no auth header.
    """
    if not INTERNAL_SERVICE_SECRET:
        return {}
    return {
        'internal_secret': INTERNAL_SERVICE_SECRET,
        'derived_tokens': derived_tokens_from_env(),
    }


def ensure_device_measurement_subscriptions(tenants: Optional[List[str]] = None):
    """Ensure the Device/ManufacturingMachine subscriptions exist.

    Default: every active tenant (startup heal). Pass `tenants` to ensure just those,
    e.g. right after a sensor is registered.
    """
    tenants = list(tenants) if tenants is not None else _get_active_tenants()
    registrar = SubscriptionRegistrar(
        orion_url=ORION_URL,
        notification_url=DEVICE_MEASUREMENT_NOTIFICATION_URL,
        subscriptions=DEVICE_MEASUREMENT_SUBSCRIPTIONS,
        module_name='entity-manager-measurements',
        **registrar_auth_kwargs(),
    )
    result = asyncio.run(registrar.ensure_all(tenants))
    log = logger.error if result['errors'] else logger.info
    log(
        'Device measurement subscription heal: created=%d skipped=%d errors=%d',
        result['created'], result['skipped'], len(result['errors']),
    )
    return result


def _notify_unauthorized() -> bool:
    """Flag-gated auth for notification receivers (two-phase rollout).

    NOTIFY_REQUIRE_INTERNAL_SECRET stays off until subscription creators have
    converged to carry receiverInfo; then it flips on with no code deploy.
    """
    require = os.getenv('NOTIFY_REQUIRE_INTERNAL_SECRET', '').lower() in (
        '1', 'true', 'yes', 'on'
    )
    if not require:
        return False
    # Derived per-tenant token (nkz_platform_sdk.notify_auth) or, until
    # NKZ_NOTIFY_ACCEPT_MASTER is false, the master secret itself.
    return not verify_notification(
        request.headers,
        secret=INTERNAL_SERVICE_SECRET,
        accept_master=accept_master_from_env(),
    )


def _read_dm_writer_and_profile(
    tenant_id: str, entity_id: str, profile_code: str
) -> tuple:
    """Return (dm_writer, profile) read in ONE connection.

    dm_writer is 'iota' when the IoT Agent writes this device's measurements; then the
    profile is not read (None). Anything else, including a missing row or any error
    reading the state, is 'em': a duplicate is preferred to a hole.

    The profile row is the sensor_profiles row by code (tenant override wins over the
    global row), same query shape as blueprints/sensors.py's profile lookup.

    iot_datalogger_devices has forced row-level security on app.current_tenant, and this
    raw connection does not set it, so it is set here (transaction-scoped, same setting
    as common.db_helper) and the query also filters by tenant. The state read runs in a
    savepoint so a failure (e.g. column not migrated yet) does not abort the profile read.
    """
    if not POSTGRES_URL or not profile_code:
        return 'em', None
    try:
        conn = psycopg2.connect(POSTGRES_URL, connect_timeout=PROFILE_READ_CONNECT_TIMEOUT_SECONDS,
                                **PROFILE_READ_KEEPALIVES)
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(f"SET statement_timeout = '{PROFILE_READ_STATEMENT_TIMEOUT_MS}ms'")
            writer = 'em'
            try:
                cur.execute('SAVEPOINT dm_writer_read')
                cur.execute(
                    "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
                )
                cur.execute(
                    'SELECT dm_writer FROM iot_datalogger_devices '
                    'WHERE tenant_id = %s AND device_urn = %s',
                    (tenant_id, entity_id),
                )
                row = cur.fetchone()
                cur.execute('RELEASE SAVEPOINT dm_writer_read')
                if row and row['dm_writer'] == 'iota':
                    writer = 'iota'
            except Exception as e:
                DM_WRITER_READ_FAILURES.inc()
                logger.warning(
                    'dm_writer_read_failed tenant=%s entity=%s error=%s: written by entity-manager',
                    tenant_id, entity_id, _db_error(e),
                )
                cur.execute('ROLLBACK TO SAVEPOINT dm_writer_read')
            if writer == 'iota':
                cur.close()
                return writer, None
            cur.execute(
                """
                SELECT id, sdm_entity_type, mapping
                FROM sensor_profiles
                WHERE code = %s AND (tenant_id IS NULL OR tenant_id = %s)
                ORDER BY tenant_id NULLS LAST
                LIMIT 1
                """,
                (profile_code, tenant_id),
            )
            row = cur.fetchone()
            cur.close()
            return writer, (dict(row) if row else None)
        finally:
            conn.close()
    except Exception as e:
        raise ProfileReadError(_db_error(e)) from e


def _handle_device_measurement_notification(tenant_id: str, entity: dict) -> bool:
    """Turn one Device/ManufacturingMachine notification into DeviceMeasurement writes.

    Returns True once the entity was handled (including the legitimate "nothing to write"
    case — no profile code, no matching profile, or a profile with no measurement
    attributes present on this entity), False only for an unexpected failure building or
    writing the batch, so callers can distinguish "processed" from "errored".

    Imports build_measurements lazily, only once there is an actual profile to build
    against (not at module level, and not at the top of this function): blueprints/
    measurements.py pulls in common.unit_codes at import time, and entity-manager's test
    suite stubs `common` as a bare MagicMock for files that never touch it — importing
    eagerly would break every one of those unrelated test files at collection time, and
    importing unconditionally at the top of this function would do the same to any test
    that exercises the no-profile-code/no-matching-profile early-outs below without also
    setting up common.unit_codes. See tests/test_measurement_transformer.py's docstring
    for the same constraint from the other side. device_profile reads common.device_model
    at import time, so it is imported here as well, when a notification is handled.
    """
    from device_profile import entity_profile_code

    entity_id = entity.get('id', '')
    # ASSUMPTION: the tenant of the notification header here and the tenant of the entity id in
    # build_measurements are the same one, because registration never gives an id of another tenant.
    # If they differed, a refDeviceModel of the id's tenant would be foreign here and count only there.
    profile_code = entity_profile_code(tenant_id, entity)
    if not profile_code:
        logger.debug('No profile code on %s, skipping measurement build', entity_id)
        return True

    dm_writer, profile = _read_dm_writer_and_profile(tenant_id, entity_id, profile_code)
    if dm_writer == 'iota':
        logger.debug('%s is written by the IoT Agent, skipping measurement build', entity_id)
        return True
    if not profile:
        logger.warning(
            'No sensor_profiles row for code=%s (entity=%s, tenant=%s)',
            profile_code, entity_id, tenant_id,
        )
        return True

    from blueprints.measurements import build_measurements

    try:
        measurements = build_measurements(entity, profile)
    except Exception as e:
        # Task 1 made an unknown unit raise rather than guess a code. Operationally that
        # means: log it loudly and drop this one notification, not crash the request or
        # write a partial/garbage batch.
        logger.error(
            'build_measurements failed for %s (profile=%s, tenant=%s): %s',
            entity_id, profile_code, tenant_id, e,
        )
        return False

    if not measurements:
        return True

    try:
        client = SyncOrionClient(tenant_id, base_url=ORION_URL)
        result = client.upsert_entities_batch(measurements)
        logger.info(
            'Wrote %d DeviceMeasurement entities for %s (tenant=%s)',
            result.get('upserted', 0), entity_id, tenant_id,
        )
        if result.get('errors'):
            logger.warning(
                'Partial DeviceMeasurement upsert errors for %s: %s',
                entity_id, result['errors'],
            )
        return True
    except Exception as e:
        logger.error(
            'Failed to write DeviceMeasurement batch for %s (tenant=%s): %s',
            entity_id, tenant_id, e, exc_info=True,
        )
        return False


@notifications_bp.route('/api/internal/notify/measurements', methods=['POST'])
def handle_device_measurement_notification():
    """Receive Device/ManufacturingMachine notifications, write DeviceMeasurement entities.

    Flag-gated (NOTIFY_REQUIRE_INTERNAL_SECRET): the SDK subscription targeting this
    route carries receiverInfo, so the gate can close once the rollout flips it on.
    """
    if _notify_unauthorized():
        logger.warning('Invalid notification credentials on /notify/measurements')
        return jsonify({'error': 'Unauthorized'}), 401

    tenant_id = (
        request.headers.get('NGSILD-Tenant')
        or request.headers.get('Fiware-Service')
        or 'unknown'
    )

    body = request.get_json(force=True, silent=True)
    if not body:
        return jsonify({'status': 'ok', 'handled': 0})

    entities = body.get('data', [])
    if not entities:
        return jsonify({'status': 'ok', 'handled': 0})

    handled = 0
    unreadable = 0
    turn_deadline = monotonic() + DEVICE_TURN_WAIT_BUDGET_SECONDS
    for entity in entities:
        if entity.get('type') in ('Device', 'ManufacturingMachine'):
            asked = monotonic()
            remaining = max(0.0, turn_deadline - asked)
            with _device_turns.hold((tenant_id, entity.get('id')), timeout=remaining) as in_turn:
                if not in_turn:
                    DEVICE_TURN_TIMEOUTS.inc()
                    logger.warning(
                        'device_turn_wait_timeout tenant=%s entity=%s waited_s=%.2f: written without its '
                        'turn, an older reading of this device may land after it',
                        tenant_id, entity.get('id'), monotonic() - asked,
                    )
                try:
                    if _handle_device_measurement_notification(tenant_id, entity):
                        handled += 1
                except ProfileReadError as exc:
                    unreadable += 1
                    PROFILE_READ_FAILURES.inc()
                    logger.error(
                        'profile_read_failed tenant=%s entity=%s error=%s: reading dropped, its '
                        'DeviceMeasurement is not written and never reaches the time series',
                        tenant_id, entity.get('id'), exc,
                    )

    logger.info(
        'Processed %d device/machine notifications for tenant=%s', handled, tenant_id,
    )
    if unreadable:
        return jsonify({'status': 'profile_unreadable', 'handled': handled,
                        'dropped': unreadable}), PROFILE_READ_FAILED_STATUS
    return jsonify({'status': 'ok', 'handled': handled})

# ── Init ─────────────────────────────────────────────────────────────


def init_notifications(app):
    """Register blueprint and bootstrap device measurement subscriptions."""
    app.register_blueprint(notifications_bp)
    logger.info('Notifications blueprint registered')
    try:
        ensure_device_measurement_subscriptions()
        logger.info('Device measurement subscription bootstrap complete')
    except Exception as e:
        logger.error(
            'Device measurement subscription bootstrap failed (non-fatal): %s', e, exc_info=True,
        )
