"""Datalogger service layer: PostgreSQL rows, broker accounts and IoT Agent devices.

No Flask here. Every function raises `ApiError` (status, message and the step that
failed) and undoes what it already did before raising. Passwords are generated
here, handed back to the caller once and never stored or logged.

All datalogger tables are forced-RLS: always go through
`get_db_connection_with_tenant`, never the simple connection.
"""
import logging
import os
import re
import secrets
import time
import uuid
from contextlib import ExitStack, contextmanager
from functools import wraps
from typing import Callable, Iterable, List, Optional

import psycopg2
import requests
from psycopg2 import errors as pg_errors
from psycopg2.extras import RealDictCursor

from common import iot_agent, mqtt_dynsec, mqtt_endpoint
from common.context_aliases import canonical_attribute
from common.device_model import profile_codes as stored_profile_codes
from common.device_measurement_shape import SHAPES, measurement_channels
from common.iota_dm_mappings import device_attributes
from common.ngsi_headers import inject_fiware_headers
from common.window_statistics import gateway_statistics
from db_helper import get_db_connection_with_tenant
from device_profile import entity_profile_code
from device_urn import DEVICE_TYPES, EXTERNAL_ID_RE, external_id_of, is_device_type  # noqa: F401
from helpers import ORION_URL
import gateways
import writer_move_lock

logger = logging.getLogger(__name__)

KINDS = ('datak', 'generic_mqtt')
_CLIENT_NOT_FOUND = 'Client not found'
# Roles that may set up dataloggers and the sensors on them; a Farmer may not.
INSTALLER_ROLES = frozenset({'PlatformAdmin', 'TenantAdmin', 'TechnicalConsultant'})


class ApiError(Exception):
    """A request that must be answered with `status`; `step` names the failed step."""

    def __init__(self, status: int, message: str, step: Optional[str] = None,
                 code: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.step = step
        self.code = code  # stable, for screens to decide on; the message is for people and logs

    def body(self) -> dict:
        out = {'error': self.message}
        if self.step:
            out['step'] = self.step
        if self.code:
            out['code'] = self.code
        return out


def in_step(step: str, message: str = 'Operation failed'):
    """Decorator: any non-ApiError exception becomes ApiError(502, message, step)."""
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except ApiError:
                raise
            except Exception as exc:
                logger.error("step %s failed in %s: %s", step, fn.__name__, type(exc).__name__)
                raise ApiError(502, message, step) from None
        return wrapper
    return deco


class UndoStack:
    """Compensations for completed steps; `unwind` runs them in reverse, never raising.

    A step pushed with `barrier=True` is one the earlier steps' compensations depend on: when it
    fails, they are not run (left in place, named in the log with `context`)."""

    def __init__(self, context: str = ''):
        self._steps: List[tuple] = []
        self._context = context

    def push(self, name: str, fn: Callable[[], object], barrier: bool = False) -> None:
        self._steps.append((name, fn, barrier))

    def unwind(self) -> None:
        while self._steps:
            name, fn, barrier = self._steps.pop()
            try:
                fn()
            except Exception as exc:  # compensation must continue past a failure
                logger.critical("compensation failed: step=%s error=%s %s", name, type(exc).__name__,
                                self._context)
                if barrier:
                    left = [step[0] for step in reversed(self._steps)]
                    self._steps.clear()
                    logger.critical("compensation stopped after step=%s; left in place: %s %s", name,
                                    ', '.join(left) or 'nothing', self._context)


def _run_undo(fn: Callable[[], object], name: str) -> None:
    stack = UndoStack()
    stack.push(name, fn)
    stack.unwind()


# ── helpers ────────────────────────────────────────────────────────────

def iota_url() -> str:
    return os.getenv('IOT_AGENT_URL', 'http://iot-agent-json-service:4041')


def iota_headers(tenant: str) -> dict:
    # inject_fiware_headers adds NGSILD-Tenant, Fiware-Service and Fiware-ServicePath: /
    return inject_fiware_headers({'Content-Type': 'application/json'}, tenant=tenant)


def require_installer(roles) -> None:
    """403 unless the caller holds one of INSTALLER_ROLES."""
    if not INSTALLER_ROLES.intersection(roles or ()):
        raise ApiError(403, 'TenantAdmin, PlatformAdmin or TechnicalConsultant required')


def mqtt_endpoint_for_devices() -> dict:
    return mqtt_endpoint.endpoint_for_devices(
        os.getenv('MQTT_EXTERNAL_HOST', ''),
        mqtt_endpoint.parse_port(os.getenv('MQTT_EXTERNAL_PORT')))


def get_apikey(tenant: str) -> str:
    apikey = iot_agent.get_or_create_service_group(
        tenant, iota_url(), iota_headers(tenant), cbroker=ORION_URL)
    if not apikey:
        raise ApiError(502, 'IoT Agent service group unavailable', 'service_group')
    return check_apikey(apikey)


_UNSAFE_TOPIC_CHARS = re.compile(r'[+#/\s]')


def check_apikey(apikey: str) -> str:
    """An apikey becomes a topic level of the ACL: wildcards or separators would widen it."""
    if not isinstance(apikey, str) or not apikey or _UNSAFE_TOPIC_CHARS.search(apikey):
        logger.error("IoT Agent service key is not usable as a topic level")
        raise ApiError(502, 'IoT Agent service key is not usable in a topic', 'service_group')
    return apikey


def topic_for(apikey: str, external_id: str) -> str:
    check_apikey(apikey)
    return f'/{apikey}/{external_id}/attrs'


def check_dynsec_config() -> None:
    """Startup check: datalogger routes fail closed per request without broker admin credentials."""
    missing = [n for n in ('MQTT_DYNSEC_USERNAME', 'MQTT_DYNSEC_PASSWORD') if not os.getenv(n)]
    if missing:
        logger.critical("MQTT dynsec credentials missing (%s): datalogger routes will answer 502",
                        ', '.join(missing))


def _dynsec():
    try:
        return mqtt_dynsec.dynsec_from_env()
    except Exception as exc:
        logger.error("dynsec unavailable: %s", type(exc).__name__)
        raise ApiError(502, 'MQTT account service unavailable', 'mqtt_account')


def _broker_error(exc: Exception) -> str:
    return getattr(exc, 'error', '') or ''


def parse_device_urn(tenant: str, urn: str) -> str:
    """The externalId of `urn:ngsi-ld:<Device|ManufacturingMachine>:<tenant>:<externalId>`."""
    external_id = external_id_of(tenant, urn)
    if external_id is None:
        raise ApiError(404, 'Device not found')
    if gateways.is_gateway_urn(urn):
        raise ApiError(409, 'This is a gateway, not a sensor', 'gateway')
    return external_id


def reject_gateway_external_id(external_id) -> None:
    """400 for an id that starts with `gw-` (any case): that namespace belongs to gateways."""
    if isinstance(external_id, str) and external_id[:3].lower() == 'gw-':
        raise ApiError(400, 'external_id must not start with gw-')


def is_registered_device_urn(tenant: str, urn: str) -> bool:
    """True for the URN shape register_sensor writes (tenant-scoped externalId)."""
    # A gateway URN has this shape too: the delete route must reach the guard of parse_device_urn.
    return external_id_of(tenant, urn) is not None


def removal_needs_installer(tenant: str, urn: str) -> bool:
    """Whether removing `urn` takes an installer role.

    A Device of the registered shape always does (a sensor, or a gateway). A machine does only
    when registration left a fact for it: a datalogger link row, a declared sensor placed on
    it, or an IoT Agent device that maps to it. Its id's shape is not one, since robot twins
    and fleet machines share it, and whoever may delete those today still may. An id outside
    this tenant's registered shape and a lookup that fails count as registered, so a failed
    read removes nothing.
    """
    external_id = external_id_of(tenant, urn)
    if external_id is None or is_device_type(urn):
        return True
    step = 'link'
    try:
        if device_link(tenant, urn) or declared_sensors_on_device(tenant, urn):
            return True
        step = 'iota_device'
        try:
            document = iot_agent.get_device(iota_url(), iota_headers(tenant), external_id)
        except iot_agent.IotAgentError as exc:
            if exc.status_code == 404:
                return False
            raise
        owner = document.get('entity_name')
        if not isinstance(owner, str):
            raise ValueError('IoT Agent device without an entity_name')
        return owner == urn
    except Exception as exc:
        logger.warning("registration lookup failed, removal kept to installers: tenant=%s entity=%s "
                       "step=%s error=%s", tenant, urn, step, type(exc).__name__)
        return True


def _dl_id(value) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise ApiError(404, 'Datalogger not found')


def _row(cur, tenant: str, dl_id: str, lock: bool = False) -> dict:
    sql = ("SELECT id, name, kind, mqtt_username, status FROM iot_dataloggers "
           "WHERE id = %s AND tenant_id = %s")
    if lock:
        sql += " FOR UPDATE"
    cur.execute(sql, (dl_id, tenant))
    row = cur.fetchone()
    if not row:
        raise ApiError(404, 'Datalogger not found')
    return row


_GATEWAY_COLUMNS = ('created_at', 'gateway_external_id', 'gateway_provisioned_at')
_columns_exist = False  # once true it stays true in this process; false is never cached


def _gateway_columns_exist(cur) -> bool:
    global _columns_exist
    if not _columns_exist:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
                    "AND table_name = 'iot_dataloggers' AND column_name = ANY(%s)", (list(_GATEWAY_COLUMNS),))
        if len(cur.fetchall()) != len(_GATEWAY_COLUMNS):
            return False
        _columns_exist = True
    return True


def gateway_columns(cur, tenant: str, dl_id: str) -> Optional[dict]:
    """The gateway columns of a datalogger row (migration 123), or None when they do not exist.

    Kept out of `_row` so no sensor or datalogger route depends on the migration; asked only by
    the projection and, with the flag on, by `role_topics`. The schema is looked at first: a
    failed SELECT would abort the caller's transaction.
    """
    if not _gateway_columns_exist(cur):
        return None
    cur.execute("SELECT created_at, gateway_external_id, gateway_provisioned_at FROM iot_dataloggers "
                "WHERE id = %s AND tenant_id = %s", (dl_id, tenant))
    found = cur.fetchone()
    return dict(found) if found else None


def role_topics(cur, tenant: str, row: dict, apikey: Optional[str] = None) -> set:
    """The topics a datalogger's broker role must hold: the one place they are computed.

    Its sensors' topics, plus the beacon topic of its gateway once the projection has completed
    (`gateway_provisioned_at`): the permission only exists after the IoT Agent device does. No
    IoT Agent call here. With the flag off, with the columns missing or with no marker, the
    result is exactly the sensors' topics and, flag off, nothing new is read.
    """
    apikey = get_apikey(tenant) if apikey is None else apikey
    topics = {topic_for(apikey, d['external_id']) for d in _device_rows(cur, tenant, str(row['id']))}
    if not gateways.enabled(tenant):
        return topics  # flag off: today's topics, no new column is read
    gw = gateway_columns(cur, tenant, str(row['id'])) or {}
    if gw.get('gateway_provisioned_at') is not None and gw.get('gateway_external_id'):
        topics.add(gateways.beacon_topic(apikey, gw['gateway_external_id']))
    return topics


def _device_rows(cur, tenant: str, dl_id: str) -> list:
    cur.execute("SELECT datalogger_id, device_urn, external_id FROM iot_datalogger_devices "
                "WHERE tenant_id = %s AND datalogger_id = %s ORDER BY external_id",
                (tenant, dl_id))
    return cur.fetchall()


def _link_row(cur, tenant: str, urn: str) -> Optional[dict]:
    cur.execute("SELECT datalogger_id, device_urn, external_id FROM iot_datalogger_devices "
                "WHERE tenant_id = %s AND device_urn = %s", (tenant, urn))
    return cur.fetchone()


# ── datalogger accounts ────────────────────────────────────────────────

def _lock_ingestion(cur, tenant: str) -> None:
    """Accounts of a tenant change one operation at a time. Released with the transaction."""
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ingestion:{tenant}",))


def require_active_tenant(cur, tenant: str) -> None:
    """409 for a suspended tenant: its accounts stay as the suspension left them."""
    _lock_ingestion(cur, tenant)
    cur.execute("SELECT 1 FROM tenants WHERE tenant_id = %s AND deleted_at IS NOT NULL", (tenant,))
    if cur.fetchone():
        raise ApiError(409, 'Tenant is suspended', 'tenant_suspended')


def set_tenant_ingestion(tenant: str, enabled: bool) -> dict:
    """Enable or disable every account of the tenant that its user has not revoked.

    The rows are not written: `revoked` belongs to the user, and restoring must
    find the accounts as they were. Idempotent; a failure on one account does
    not stop the others.
    """
    client = _dynsec()
    change = mqtt_dynsec.enable if enabled else mqtt_dynsec.disable
    changed, failed = 0, []
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        _lock_ingestion(cur, tenant)
        # A late call must not undo a newer one: what is asked has to match the tenant.
        cur.execute("SELECT deleted_at IS NOT NULL AS suspended FROM tenants WHERE tenant_id = %s",
                    (tenant,))
        row = cur.fetchone()
        if not row or row['suspended'] == enabled:
            conn.rollback()
            raise ApiError(409, 'The tenant is not in that state', 'stale')
        cur.execute("SELECT mqtt_username FROM iot_dataloggers "
                    "WHERE tenant_id = %s AND status = 'active' ORDER BY mqtt_username", (tenant,))
        for username in [r['mqtt_username'] for r in cur.fetchall()]:
            try:
                change(client, username)
                changed += 1
            except Exception as exc:
                # A client the broker lost cannot connect anyway: closing it is already true.
                if not enabled and _broker_error(exc) == _CLIENT_NOT_FOUND:
                    changed += 1
                    continue
                logger.error("ingestion change failed: tenant=%s datalogger=%s enabled=%s error=%s",
                             tenant, username, enabled, type(exc).__name__)
                failed.append(username)
        conn.commit()
    return {'changed': changed, 'failed': failed}


def create_datalogger(tenant: str, name: str, kind: str) -> dict:
    username = 'dl_' + secrets.token_hex(8)
    password = secrets.token_urlsafe(24)
    client = _dynsec()
    # Before any write: a bad MQTT_EXTERNAL_PORT must not leave a row and an account
    # behind with the one-time password lost.
    endpoint = mqtt_endpoint_for_devices()
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        require_active_tenant(cur, tenant)
        try:
            cur.execute("INSERT INTO iot_dataloggers (tenant_id, name, kind, mqtt_username) "
                        "VALUES (%s, %s, %s, %s) RETURNING id", (tenant, name, kind, username))
            dl_id = str(cur.fetchone()['id'])
        except Exception as exc:
            logger.error("datalogger insert failed: error=%s", type(exc).__name__)
            raise ApiError(502, 'Could not save the datalogger', 'db')
        try:
            mqtt_dynsec.create_account(client, username, password)
        except Exception as exc:
            conn.rollback()
            logger.error("create_account failed: datalogger=%s error=%s", username, type(exc).__name__)
            raise ApiError(502, 'Could not create the MQTT account', 'mqtt_account')
        try:
            conn.commit()
        except Exception as exc:
            logger.error("commit failed after account creation: datalogger=%s error=%s",
                         username, type(exc).__name__)
            _run_undo(lambda: mqtt_dynsec.delete_account(client, username), 'delete_account')
            raise ApiError(502, 'Could not save the datalogger', 'db_commit')
    gateways.start_projection(tenant, [dl_id])
    return {'id': dl_id, 'username': username, 'password': password,
            'mqtt': {**endpoint, 'username': username, 'password': password}}


@in_step('db', 'Database error')
def list_dataloggers(tenant: str) -> list:
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id, name, kind, mqtt_username, status, created_at "
                    "FROM iot_dataloggers WHERE tenant_id = %s ORDER BY created_at", (tenant,))
        rows = cur.fetchall()
        cur.execute("SELECT datalogger_id, device_urn, external_id FROM iot_datalogger_devices "
                    "WHERE tenant_id = %s ORDER BY external_id", (tenant,))
        devices = cur.fetchall()
        # Flag off: nothing below runs and the answer is today's, key for key.
        gateway_ext = _gateway_ids(cur, tenant) if gateways.enabled(tenant) else None
    status = _gateway_status(tenant, [gateways.gateway_urn(tenant, e) for e in gateway_ext.values()]) \
        if gateway_ext else None
    out = []
    for r in rows:
        rid = str(r['id'])
        created = r.get('created_at')
        item = {
            'id': rid, 'name': r['name'], 'kind': r['kind'],
            'username': r['mqtt_username'], 'status': r['status'],
            'created_at': created.isoformat() if hasattr(created, 'isoformat') else created,
            'devices': [{'externalId': d['external_id'], 'deviceUrn': d['device_urn']}
                        for d in devices if str(d['datalogger_id']) == rid],
        }
        if gateway_ext is not None:
            ext = gateway_ext.get(rid)
            item['gateway'] = (status[gateways.gateway_urn(tenant, ext)]
                               if ext and status is not None else None)
        out.append(item)
    return out


def _gateway_ids(cur, tenant: str) -> dict:
    """`{datalogger id: gateway external id}` for the tenant, or {} when they cannot be read.

    Runs in a savepoint: a failed read (schema before migration 123, a lost connection state)
    must not fail the list, which then answers without gateways.
    """
    cur.execute("SAVEPOINT gateway_ids")
    try:
        if not _gateway_columns_exist(cur):
            return {}
        cur.execute("SELECT id, gateway_external_id FROM iot_dataloggers WHERE tenant_id = %s", (tenant,))
        return {str(r['id']): r['gateway_external_id'] for r in cur.fetchall()
                if r.get('gateway_external_id') and gateways.is_gateway_external_id(r['gateway_external_id'])}
    except Exception as exc:
        cur.execute("ROLLBACK TO SAVEPOINT gateway_ids")
        logger.warning("gateway ids not read for the list: error=%s", type(exc).__name__)
        return {}


_STATUS_ATTRS = 'dateLastValueReported,rssi,softwareVersion'


def _scalar(ent: dict, key: str):
    v = (ent or {}).get(key)
    v = v.get('value') if isinstance(v, dict) else v
    if isinstance(v, dict) and '@value' in v:  # a DateTime as Orion may return it
        v = v['@value']
    return v


def _gateway_status(tenant: str, urns: list) -> Optional[dict]:
    """`{gateway urn: {urn, lastSeen, rssi, softwareVersion}}` from one Orion read for all of them
    (chunks of 50 URNs only to keep the URL short), or None when Orion cannot be read.

    A gateway whose entity is missing or has no value yet reads as never seen: nulls.
    """
    entities = {}
    try:
        headers = inject_fiware_headers({'Accept': 'application/json'}, tenant=tenant,
                                        has_context_in_body=False)
        for i in range(0, len(urns), 50):
            chunk = urns[i:i + 50]
            resp = requests.get(
                f"{ORION_URL}/ngsi-ld/v1/entities?id={','.join(chunk)}&type=Device"
                f"&attrs={_STATUS_ATTRS}&limit=1000", headers=headers, timeout=10)
            if resp.status_code != 200:
                raise RuntimeError(f"orion {resp.status_code}")
            for ent in resp.json():
                entities[ent.get('id')] = ent
    except Exception as exc:
        logger.warning("gateway status not read: error=%s", type(exc).__name__)
        return None
    out = {}
    for urn in urns:
        ent = entities.get(urn, {})
        last, rssi, version = (_scalar(ent, 'dateLastValueReported'), _scalar(ent, 'rssi'),
                               _scalar(ent, 'softwareVersion'))
        out[urn] = {
            'urn': urn,
            'lastSeen': last if isinstance(last, str) and last else None,
            'rssi': rssi if isinstance(rssi, (int, float)) and not isinstance(rssi, bool) else None,
            'softwareVersion': version if isinstance(version, str) and version else None,
        }
    return out


@in_step('orion_read', 'Could not read the devices from the context broker')
def _orion_devices(tenant: str, urns: list) -> dict:
    found = {}
    headers = inject_fiware_headers({'Accept': 'application/json'}, tenant=tenant,
                                    has_context_in_body=False)
    for i in range(0, len(urns), 50):
        chunk = urns[i:i + 50]
        resp = requests.get(
            f"{ORION_URL}/ngsi-ld/v1/entities?id={','.join(chunk)}"
            f"&type={','.join(DEVICE_TYPES)}&attrs=name,profileCode,refDeviceModel&limit=1000",
            headers=headers, timeout=10)
        if resp.status_code != 200:
            raise ApiError(502, 'Could not read the devices from the context broker', 'orion_read')
        for ent in resp.json():
            found[ent.get('id')] = ent
    return found


def _prop(ent: dict, key: str):
    v = (ent or {}).get(key)
    return v.get('value') if isinstance(v, dict) else v


def _config_measurement(m: dict) -> dict:
    entry = {'key': m.get('incomingKey') or m.get('type'),
             'sdmAttribute': (canonical_attribute(m['sdmAttribute']) if m.get('sdmAttribute') else None),
             'unit': m.get('unit')}
    stats = gateway_statistics(m)
    if stats is not None:
        entry['statistics'] = stats
    return entry


@in_step('db', 'Database error')
def get_datalogger_config(tenant: str, dl_id: str) -> dict:
    dl_id = _dl_id(dl_id)
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        row = _row(cur, tenant, dl_id)
        devices = _device_rows(cur, tenant, dl_id)
        gateway = _provisioned_gateway(cur, tenant, dl_id) if gateways.enabled(tenant) else None
    apikey = get_apikey(tenant)
    entities = _orion_devices(tenant, [d['device_urn'] for d in devices]) if devices else {}
    profile_of = {urn: entity_profile_code(tenant, e) for urn, e in entities.items()}
    codes = sorted({code for code in profile_of.values() if code})
    mappings = {}
    if codes:
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT code, mapping FROM sensor_profiles WHERE code = ANY(%s) "
                        "AND (tenant_id IS NULL OR tenant_id = %s) ORDER BY tenant_id NULLS LAST",
                        (codes, tenant))
            for r in cur.fetchall():
                mappings.setdefault(r['code'], r.get('mapping') or {})
    out_devices = []
    for d in devices:
        ent = entities.get(d['device_urn'], {})
        mapping = mappings.get(profile_of.get(d['device_urn'])) or {}
        ms = mapping.get('measurements', [])
        out_devices.append({
            'externalId': d['external_id'],
            'name': _prop(ent, 'name') or d['external_id'],
            'topic': topic_for(apikey, d['external_id']),
            'measurements': [_config_measurement(m) for m in ms],
        })
        if mapping.get('windowSeconds'):
            out_devices[-1]['windowSeconds'] = mapping['windowSeconds']
    ep = mqtt_endpoint_for_devices()
    mqtt = {k: ep[k] for k in ('host', 'port') if k in ep} if ep.get('configured') else dict(ep)
    mqtt.update({'username': row['mqtt_username'], 'apikey': apikey, 'password': None})
    config = {'datalogger_id': dl_id, 'name': row['name'], 'mqtt': mqtt, 'devices': out_devices}
    if gateway:
        config['beacon'] = {'topic': gateways.beacon_topic(apikey, gateway),
                            'intervalSeconds': gateways.BEACON_INTERVAL_S}
    return config


def _provisioned_gateway(cur, tenant: str, dl_id: str) -> Optional[str]:
    """The gateway's external id once its projection completed (`gateway_provisioned_at`), else None.

    A savepoint keeps a failed read from failing the configuration: it then has no beacon.
    """
    cur.execute("SAVEPOINT gateway_beacon")
    try:
        gw = gateway_columns(cur, tenant, dl_id) or {}
    except Exception as exc:
        cur.execute("ROLLBACK TO SAVEPOINT gateway_beacon")
        logger.warning("gateway columns not read for the config: datalogger=%s error=%s",
                       dl_id, type(exc).__name__)
        return None
    if gw.get('gateway_provisioned_at') is not None and gateways.is_gateway_external_id(
            gw.get('gateway_external_id')):
        return gw['gateway_external_id']
    return None


@in_step('acl', 'ACL update failed')
def reconcile_datalogger_acl(tenant: str, dl_id: str, client=None, mutate=None) -> dict:
    """Make the broker role equal to the device rows. Never creates a client.

    The row lock is held from reading the device rows until the broker call is done,
    so two concurrent reconciles of one datalogger cannot interleave.

    `mutate(cur)`, when given, changes the link rows inside that same transaction
    (after the lock, before the rows are read): a broker failure rolls it back, so a
    retry still finds the change to make.
    """
    dl_id = _dl_id(dl_id)
    client = client or _dynsec()
    apikey = get_apikey(tenant)
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        row = _row(cur, tenant, dl_id, lock=True)
        username = row['mqtt_username']
        if mutate is not None:
            try:
                mutate(cur)
            except Exception as exc:
                conn.rollback()
                logger.error("link change failed: datalogger=%s error=%s", username, type(exc).__name__)
                raise ApiError(502, 'Could not update the device link', 'link')
        topics = role_topics(cur, tenant, row, apikey)
        needs_rotation = False
        try:
            client.run([{'command': 'getClient', 'username': username}])
        except Exception as exc:
            if _broker_error(exc) != _CLIENT_NOT_FOUND:
                conn.rollback()
                logger.error("getClient failed: datalogger=%s error=%s", username, type(exc).__name__)
                raise ApiError(502, 'ACL update failed', 'acl')
            needs_rotation = True
        try:
            mqtt_dynsec.set_role_topics(client, username, topics)
        except Exception as exc:
            conn.rollback()
            logger.error("set_role_topics failed: datalogger=%s error=%s", username, type(exc).__name__)
            raise ApiError(502, 'ACL update failed', 'acl')
        conn.commit()
    if needs_rotation:
        logger.warning("datalogger %s is unknown to the broker; its password must be rotated", username)
    return {'needs_rotation': needs_rotation, 'topics': topics}


@in_step('mqtt_account', 'Could not change the MQTT password')
def rotate_datalogger(tenant: str, dl_id: str, lock_timeout: Optional[str] = None,
                      rebuild_missing_account: bool = True) -> dict:
    """A new MQTT password for the logger. With `lock_timeout`, no lock wait lasts longer: a busy
    tenant or logger row answers 503 `lock`, nothing changed. Without `rebuild_missing_account`, a
    broker that lost the account answers 502 instead of the four-command rebuild (the pairing path,
    bounded in time)."""
    dl_id = _dl_id(dl_id)
    client = _dynsec()
    password = secrets.token_urlsafe(24)
    try:
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            if lock_timeout is not None:
                cur.execute("SELECT set_config('lock_timeout', %s, true)", (lock_timeout,))
            require_active_tenant(cur, tenant)
            row = _row(cur, tenant, dl_id, lock=True)
            username = row['mqtt_username']
            try:
                mqtt_dynsec.set_password(client, username, password)
            except Exception as exc:
                if _broker_error(exc) != _CLIENT_NOT_FOUND:
                    conn.rollback()
                    logger.error("set_password failed: datalogger=%s error=%s", username, type(exc).__name__)
                    raise ApiError(502, 'Could not change the MQTT password', 'mqtt_account')
                if not rebuild_missing_account:
                    conn.rollback()
                    logger.error("set_password failed, the broker lost the account and it is not rebuilt "
                                 "here: datalogger=%s", username)
                    raise ApiError(502, 'Could not change the MQTT password', 'mqtt_account')
                _recreate_account(cur, conn, tenant, dl_id, username, password, client,
                                  revoked=row['status'] == 'revoked', row=row)
            cur.execute("UPDATE iot_dataloggers SET credentials_rotated_at = now() "
                        "WHERE id = %s AND tenant_id = %s", (dl_id, tenant))
            try:
                conn.commit()
            except Exception as exc:
                # The broker already holds the new password; the timestamp is metadata only.
                logger.error("rotation timestamp not saved: datalogger=%s error=%s", username, type(exc).__name__)
    except pg_errors.LockNotAvailable:
        logger.warning("rotation stopped, datalogger busy: datalogger=%s", dl_id)
        raise ApiError(503, 'Datalogger busy, try again', 'lock') from None
    gateways.start_projection(tenant, [dl_id])
    return {'password': password}


def _recreate_account(cur, conn, tenant, dl_id, username, password, client, revoked=False,
                      row=None) -> None:
    """The broker lost the client (e.g. a new volume): rebuild it and its role from the rows."""
    try:
        apikey = get_apikey(tenant)
        topics = role_topics(cur, tenant, row if row is not None else _row(cur, tenant, dl_id), apikey)
        mqtt_dynsec.delete_account(client, username)
        mqtt_dynsec.create_account(client, username, password)
        mqtt_dynsec.set_role_topics(client, username, topics)
        if revoked:
            mqtt_dynsec.disable(client, username)  # status stays revoked
    except ApiError:
        conn.rollback()
        raise
    except Exception as exc:
        conn.rollback()
        logger.error("account rebuild failed: datalogger=%s error=%s", username, type(exc).__name__)
        raise ApiError(502, 'Could not rebuild the MQTT account', 'mqtt_account')


@in_step('mqtt_account', 'Could not change the MQTT account state')
def set_datalogger_status(tenant: str, dl_id: str, revoke: bool) -> None:
    dl_id = _dl_id(dl_id)
    client = _dynsec()
    sql = ("UPDATE iot_dataloggers SET status = 'revoked', revoked_at = now() "
           "WHERE id = %s AND tenant_id = %s") if revoke else (
          "UPDATE iot_dataloggers SET status = 'active', revoked_at = NULL "
          "WHERE id = %s AND tenant_id = %s")
    do, undo = (mqtt_dynsec.disable, mqtt_dynsec.enable) if revoke else (
        mqtt_dynsec.enable, mqtt_dynsec.disable)
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if revoke:
            _lock_ingestion(cur, tenant)  # a suspended tenant may still revoke
        else:
            require_active_tenant(cur, tenant)
        row = _row(cur, tenant, dl_id, lock=True)
        username = row['mqtt_username']
        cur.execute(sql, (dl_id, tenant))
        if revoke:
            import link_store  # lazy: link_store imports this module
            link_store.drop_credential(cur, tenant, dl_id, revoked=True)
        try:
            do(client, username)
        except Exception as exc:
            # A client the broker lost cannot connect anyway: revoking it is already true.
            if revoke and _broker_error(exc) == _CLIENT_NOT_FOUND:
                logger.warning("revoke: datalogger %s is unknown to the broker", username)
            else:
                conn.rollback()
                logger.error("status change failed: datalogger=%s error=%s", username, type(exc).__name__)
                raise ApiError(502, 'Could not change the MQTT account state', 'mqtt_account')
        try:
            conn.commit()
        except Exception:
            _run_undo(lambda: undo(client, username), 'restore_account_state')
            raise ApiError(502, 'Could not save the datalogger', 'db_commit')
    gateways.start_projection(tenant, [dl_id])


@in_step('db', 'Database error')
def delete_datalogger(tenant: str, dl_id: str) -> None:
    dl_id = _dl_id(dl_id)
    client = _dynsec()
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        row = _row(cur, tenant, dl_id, lock=True)
        if _device_rows(cur, tenant, dl_id):
            conn.rollback()
            raise ApiError(409, 'Datalogger still has devices')
        # Only with the flag on: its gateway goes with it once the row is gone.
        gateway = {}
        if gateways.enabled(tenant):
            # A failed read must not fail the user's delete (the repair cleans up): a savepoint
            # keeps the transaction, and its row lock, usable.
            cur.execute("SAVEPOINT gateway_columns")
            try:
                gateway = gateway_columns(cur, tenant, dl_id) or {}
            except Exception as exc:
                cur.execute("ROLLBACK TO SAVEPOINT gateway_columns")
                logger.warning("gateway columns not read on delete: datalogger=%s error=%s",
                               dl_id, type(exc).__name__)
        import link_store  # lazy: link_store imports this module
        link_store.drop_credential(cur, tenant, dl_id)
        cur.execute("DELETE FROM iot_dataloggers WHERE id = %s AND tenant_id = %s", (dl_id, tenant))
        try:
            mqtt_dynsec.delete_account(client, row['mqtt_username'])
        except Exception as exc:
            conn.rollback()
            logger.error("delete_account failed: datalogger=%s error=%s",
                         row['mqtt_username'], type(exc).__name__)
            raise ApiError(502, 'Could not delete the MQTT account', 'mqtt_account')
        try:
            conn.commit()
        except Exception:
            # The account is gone but the row stays: rotate rebuilds it.
            logger.critical("datalogger %s: account deleted, row kept", row['mqtt_username'])
            raise ApiError(502, 'Could not save the datalogger', 'db_commit')
    gateways.start_deletion(tenant, dl_id, gateway.get('gateway_external_id'))


# ── devices ────────────────────────────────────────────────────────────

@in_step('db', 'Database error')
def require_usable_datalogger(tenant: str, dl_id) -> dict:
    """404 when it is not the tenant's, 409 when revoked."""
    dl_id = _dl_id(dl_id)
    with get_db_connection_with_tenant(tenant) as conn:
        row = _row(conn.cursor(cursor_factory=RealDictCursor), tenant, dl_id)
    if row['status'] != 'active':
        raise ApiError(409, 'Datalogger is revoked')
    row['id'] = dl_id
    return row


@in_step('link', 'Database error')
def device_link(tenant: str, urn: str) -> Optional[dict]:
    with get_db_connection_with_tenant(tenant) as conn:
        return _link_row(conn.cursor(cursor_factory=RealDictCursor), tenant, urn)


@in_step('link', 'Database error')
def platform_loggers_of_devices(tenant: str, urns: Iterable[str]) -> list:
    """Ids of the tenant's dataloggers in `platform` routing state with a `connected` declared sensor
    on one of `urns`. A read; no urn, or none declared on a logger, is `[]`."""
    wanted = sorted(set(urns))
    if not wanted:
        return []
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT DISTINCT s.datalogger_id FROM iot_datalogger_declared_sensors s "
                    "JOIN iot_datalogger_links l ON l.datalogger_id = s.datalogger_id "
                    "AND l.tenant_id = s.tenant_id "
                    "WHERE s.tenant_id = %s AND s.state = 'connected' AND s.device_urn = ANY(%s) "
                    "AND l.routing_state = 'platform' ORDER BY s.datalogger_id", (tenant, wanted))
        return [str(r['datalogger_id']) for r in cur.fetchall()]


@in_step('link', 'Database error')
def platform_loggers(tenant: str) -> list:
    """Ids of every dataloggers of the tenant whose link is in `platform` routing state. A read."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT datalogger_id FROM iot_datalogger_links "
                    "WHERE tenant_id = %s AND routing_state = 'platform' ORDER BY datalogger_id", (tenant,))
        return [str(r['datalogger_id']) for r in cur.fetchall()]


@in_step('link', 'Database error')
def declared_sensors_on_device(tenant: str, urn: str, placed_only: bool = False,
                               external_id: Optional[str] = None) -> list:
    """`[(datalogger id, sensor uid)]` of the declared sensors (any state) whose Device is `urn`.

    With `placed_only`, only those placed through the link (they have an instance profile); a legacy
    sensor, bound to a Device that existed before pairing, is left out. A sensor that is still
    `incomplete` has its Device but no `device_urn` yet, so with `external_id` a sensor reserved for
    that external id counts as placed too.
    """
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if placed_only and external_id:
            cur.execute("SELECT datalogger_id, sensor_uid FROM iot_datalogger_declared_sensors "
                        "WHERE tenant_id = %s AND (device_urn = %s OR external_id = %s) "
                        "AND profile_code IS NOT NULL", (tenant, urn, external_id))
        else:
            cur.execute("SELECT datalogger_id, sensor_uid FROM iot_datalogger_declared_sensors "
                        "WHERE tenant_id = %s AND device_urn = %s"
                        + (" AND profile_code IS NOT NULL" if placed_only else ""), (tenant, urn))
        return [(str(r['datalogger_id']), r['sensor_uid']) for r in cur.fetchall()]


@in_step('link', 'Could not link the device to the datalogger')
def link_device(tenant: str, dl_id: str, urn: str, external_id: str,
                state: tuple = ('em', None)) -> None:
    """Link a new device to its datalogger with its writer state in the same INSERT.

    `state` is the one its IoT Agent device was provisioned with (`birth_dm_state`), so the row
    never says `iota` for a device whose agent holds Device-only mappings.
    """
    writer, shape = state
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("INSERT INTO iot_datalogger_devices "
                    "(datalogger_id, tenant_id, device_urn, external_id, dm_writer, dm_shape) "
                    "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING device_urn",
                    (dl_id, tenant, urn, external_id, writer, shape))
        if not cur.fetchone():
            conn.rollback()
            raise ApiError(409, 'Device is already on a datalogger', code=SENSOR_LINKED)
        conn.commit()


@in_step('link', 'Could not unlink the device')
def unlink_device(tenant: str, urn: str) -> None:
    with get_db_connection_with_tenant(tenant) as conn:
        conn.cursor(cursor_factory=RealDictCursor).execute(
            "DELETE FROM iot_datalogger_devices WHERE tenant_id = %s AND device_urn = %s",
            (tenant, urn))
        conn.commit()


def unlink_and_reconcile(tenant: str, urn: str) -> None:
    """Remove the link row and close the ACL for it in ONE transaction.

    The DELETE runs under the datalogger lock inside the reconcile, so a broker
    failure rolls it back and a retry still finds the link to close.
    No-op when the device had no link.
    """
    link = device_link(tenant, urn)
    if not link:
        return

    def _delete_link(cur):
        cur.execute("DELETE FROM iot_datalogger_devices WHERE tenant_id = %s AND device_urn = %s",
                    (tenant, urn))

    reconcile_datalogger_acl(tenant, str(link['datalogger_id']), mutate=_delete_link)
    gateways.start_projection(tenant, [str(link['datalogger_id'])])


def undo_link(tenant: str, urn: str) -> None:
    """Compensation for a link made by this request: drop the row first, then rebuild the ACL.

    Unlike a user delete, the row must go even if the broker is down (the request is
    being abandoned); the next reconcile of that datalogger rebuilds the role from the rows.
    Raises when the ACL was not rebuilt: the sensor's topic may still be open.
    """
    link = device_link(tenant, urn)
    unlink_device(tenant, urn)
    if link:
        try:
            reconcile_datalogger_acl(tenant, str(link['datalogger_id']))
        except ApiError:
            logger.critical("INCONSISTENCY: ACL of datalogger %s not rebuilt after undoing %s; "
                            "reconcile it", link['datalogger_id'], urn)
            raise


# Moving devices to the IoT Agent, and new devices born on it: one gate for both
# (`dm_writer_cutover --apply --to iota` and `birth_dm_state`). Only a code change turns it off
# (no flag, no environment); the way back for devices already on it is `--to em`.
IOTA_WRITER_ENABLED = True


def birth_dm_state() -> tuple:
    """`(dm_writer, dm_shape)` of a device registered now.

    Behind the gate, `("iota", shape in force)`: the IoT Agent writes its DeviceMeasurement entities
    from the first reading. Otherwise `("em", None)`, the column default.
    """
    if not IOTA_WRITER_ENABLED:
        return 'em', None
    from blueprints.measurements import shape_in_force
    return 'iota', shape_in_force()


@in_step('db', 'Database error')
def device_dm_state(tenant: str, urn: str) -> tuple:
    """`(dm_writer, dm_shape)` of a device; no row means `("em", None)` (the default)."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT dm_writer, dm_shape FROM iot_datalogger_devices "
                    "WHERE tenant_id = %s AND device_urn = %s", (tenant, urn))
        row = cur.fetchone()
    if not row:
        return 'em', None
    return row['dm_writer'], row['dm_shape']


_VALIDATION_URN = 'urn:ngsi-ld:Device:validation:validation'


def validate_profile_mappings(measurements: list) -> None:
    """Build the mappings of a profile in every shape with placeholder ids; nothing is written.

    Raises ValueError (invalid key, unsupported channel, unknown unit) or KeyError (a
    measurement with neither incomingKey nor type); callers answer 400.
    """
    for shape in SHAPES:
        channels = measurement_channels(
            measurements, tenant='validation', external_id='validation',
            device_urn=_VALIDATION_URN, profile_code='validation', shape=shape)
        device_attributes(measurements, channels, device_urn=_VALIDATION_URN)


def _attributes_for_state(state: tuple, tenant: str, urn: str, external_id: str,
                          profile_code: Optional[str], measurements: list) -> list:
    writer, shape = state
    if writer == 'em':
        return iot_agent.build_iota_attributes(measurements)
    if writer != 'iota' or shape not in SHAPES:
        logger.error("device %s has dm_writer=%r dm_shape=%r", external_id, writer, shape)
        raise ApiError(500, 'Device measurement writer state is incomplete', 'dm_state')
    channels = measurement_channels(
        measurements, tenant=tenant, external_id=external_id, device_urn=urn,
        profile_code=profile_code, shape=shape)
    return device_attributes(measurements, channels, device_urn=urn)


def iota_attributes_for(tenant: str, urn: str, external_id: str, profile_code: Optional[str],
                        measurements: list) -> list:
    """The IoT Agent attributes of a device: the only builder used by the entity-manager.

    `em` devices get the Device mappings only. `iota` devices also get the
    DeviceMeasurement mappings of their provisioned shape: the entity-manager skips them,
    so a Device-only list would drop every reading. A state that cannot be read or is
    incomplete is an error, never a guess.
    """
    return _attributes_for_state(device_dm_state(tenant, urn), tenant, urn, external_id,
                                 profile_code, measurements)


class WriterStateError(ApiError):
    """A push after the first one failed or the writer state could not be confirmed.

    The first push has been applied, so the caller must restore the previous attributes.
    Always HTTP 502, step `dm_state`. `last_state` is the last `(dm_writer, dm_shape)` the
    pushed attributes were built from: a restore that cannot read the state builds the previous
    attributes from it. `push_iota_attributes` always sets it. It is None only when a caller
    raises this error without having built attributes; a restore then has nothing to build from
    and puts nothing back blindly.
    """

    def __init__(self, message: str, last_state: Optional[tuple] = None):
        super().__init__(502, message, 'dm_state')
        self.last_state = last_state


_PUSH_ROUNDS = 3


def _late_failure(exc: Exception, external_id: str, what: str, state: tuple) -> WriterStateError:
    logger.error("IoT Agent push: %s failed after an earlier push: device=%s error=%s",
                 what, external_id, type(exc).__name__, exc_info=exc)
    return WriterStateError(f'Device writer state could not be confirmed ({what})', state)


def _no_check() -> None:
    return None


def push_iota_attributes(tenant: str, urn: str, external_id: str, profile_code: Optional[str],
                         measurements: list, before_put: Callable[[], None] = _no_check) -> tuple:
    """Replace a device's IoT Agent attributes and make sure they match its writer state.

    The state is read, the attributes built from it, then pushed; the state is read again
    afterwards. A move to `iota` committed between the first read and the push would leave
    Device-only mappings on a device the entity-manager skips (every reading lost), so a
    changed state means build and push again (at most `_PUSH_ROUNDS` pushes). The cutover
    command does the other half (push, update the row, push again after the commit).

    Failure handling: building errors (KeyError, ValueError, ApiError) and a failure of the
    first push propagate as they are (nothing was applied). A first push that raises after
    the agent applied it (a timeout) is not detected here either. Once the first push went
    out, ANY later failure (re-read, rebuild, another push, or a state that never settles)
    is a WriterStateError, so the caller restores the previous attributes. Returns the
    state the attributes were finally built from.

    `before_put` is called right before EVERY PUT. Before the first one its exception propagates
    as it is (nothing was applied); before a later one it is a late failure, like a failing push.
    """
    state = device_dm_state(tenant, urn)
    attrs = _attributes_for_state(state, tenant, urn, external_id, profile_code, measurements)
    for push in range(_PUSH_ROUNDS):
        if push == 0:
            before_put()
            iot_agent.update_device_attributes(iota_url(), iota_headers(tenant), external_id,
                                               attrs)
        else:
            try:
                before_put()
                iot_agent.update_device_attributes(iota_url(), iota_headers(tenant),
                                                   external_id, attrs)
            except Exception as exc:
                raise _late_failure(exc, external_id, 'push', state) from exc
        try:
            current = device_dm_state(tenant, urn)
        except Exception as exc:
            raise _late_failure(exc, external_id, 're-read', state) from exc
        if current == state:
            return state
        state = current
        if push == _PUSH_ROUNDS - 1:
            break
        try:
            attrs = _attributes_for_state(state, tenant, urn, external_id, profile_code,
                                          measurements)
        except Exception as exc:
            raise _late_failure(exc, external_id, 'rebuild', state) from exc
    raise WriterStateError('Device writer state kept changing', state)


def check_entity_type(entity_type: str) -> None:
    """400 for a main entity type the IoT Agent may not be given (before any write)."""
    if entity_type not in DEVICE_TYPES:
        raise ApiError(400, f'Entity type "{entity_type}" is not allowed for IoT Agent devices')


def provision_iota_device(tenant: str, apikey: str, external_id: str, urn: str,
                          entity_type: str, measurements: list,
                          profile_code: Optional[str] = None,
                          state: Optional[tuple] = None) -> None:
    """Create the IoT Agent device. `state`: the writer state a new device is about to be linked
    with (`birth_dm_state`); without it, the stored row decides (`iota_attributes_for`).

    Every agent call gets what is left of IOTA_STEP_BUDGET_SECONDS as its timeout, and none starts
    with less than _MIN_CALL_SECONDS left: an agent that is down or hangs never holds the step past
    it. Not bounded: an answer that trickles in (a timeout is per socket read, not for the whole
    call) and the datalogger link read. No answer (timed out, refused, cut: the
    agent may have created it) and a 409 (the agent holds the id) both go to _settle_existing:
    adopt our device as this registration makes it, or remove ours made otherwise and create it
    once more, or leave it (someone else's: 409; unreadable: 503). A retry converges: it finds the
    device the agent made late and adopts it. A 5xx of the agent: 503; any other error: 502.
    """
    check_entity_type(entity_type)
    try:
        if state is None:
            attributes = iota_attributes_for(tenant, urn, external_id, profile_code, measurements)
        else:
            attributes = _attributes_for_state(state, tenant, urn, external_id, profile_code,
                                               measurements)
    except ValueError as exc:
        raise ApiError(400, str(exc))

    budget = _Budget(IOTA_STEP_BUDGET_SECONDS)

    def create(cap: float) -> None:
        iot_agent.provision_device(
            iota_url(), iota_headers(tenant), apikey=apikey, device_id=external_id,
            entity_name=urn, entity_type=entity_type, attributes=attributes,
            timeout=budget.timeout(cap))

    try:
        create(IOTA_CREATE_TIMEOUT_SECONDS)
        return
    except _LOST_ANSWER as exc:
        # A bad URL or any other transport error never reached the agent: the 502 below.
        logger.error("IoT Agent provisioning answer lost: device=%s error=%s", external_id, type(exc).__name__)
    except ApiError:
        raise
    except Exception as exc:
        status = exc.status_code if isinstance(exc, iot_agent.IotAgentError) else None
        if status != 409:
            logger.error("IoT Agent provisioning failed: device=%s error=%s status=%s", external_id,
                         type(exc).__name__, status)
            if status is not None and status >= 500:  # the agent's own trouble (its store down)
                raise ApiError(503, f'IoT Agent unavailable; {_RETRY}', 'iota_device', AGENT_UNAVAILABLE)
            raise ApiError(502, 'IoT Agent device provisioning failed', 'iota_device', AGENT_ERROR)
    if _settle_existing(tenant, apikey, external_id, urn, entity_type, attributes, budget):
        return
    try:
        create(IOTA_CREATE_TIMEOUT_SECONDS)
    except ApiError:
        raise
    except Exception as exc:
        # Never a second removal: a device that is back (an earlier attempt landing only now) is
        # what the next retry adopts.
        logger.error("IoT Agent provisioning after removing a leftover failed: device=%s error=%s",
                     external_id, type(exc).__name__)
        raise ApiError(503, f'IoT Agent device provisioning failed; {_RETRY}', 'iota_device',
                       AGENT_UNAVAILABLE)
    logger.info("IoT Agent leftover replaced: device=%s entity=%s", external_id, urn)


# The agent step of a registration, every agent call included. The entity-manager answers one
# request at a time, and the broker gives up on a notification after 5 s: this is what main gave
# the one provisioning call, so recovering from a lost answer of an agent that is down or hangs
# never holds the worker longer (a trickling answer is not bounded, as it was not on main).
IOTA_STEP_BUDGET_SECONDS = 10.0
IOTA_CREATE_TIMEOUT_SECONDS = 4.0   # the agent answers in ~0.1 s when well; a slower one is caught
IOTA_RECOVERY_TIMEOUT_SECONDS = 3.0  # by the read below (adopted) or by the retry
_MIN_CALL_SECONDS = 0.5  # less than this left: no call is started
_monotonic = time.monotonic

_LOST_ANSWER = (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError)
_RETRY = 'try again'

# Stable `code` values of a registration's errors (the screen decides on these, never on text).
AGENT_UNAVAILABLE = 'agent_unavailable'    # 503: nothing was registered; the same request again may work
AGENT_ERROR = 'agent_error'                # 502: the agent refused the device (4xx); retrying will not help
EXTERNAL_ID_IN_USE = 'external_id_in_use'  # 409: another device holds this external id in the agent
SENSOR_LINKED = 'sensor_linked'            # 409: the sensor is already on a datalogger
SENSOR_EXISTS = 'sensor_exists'            # 409: a sensor with this external id already exists


class _Budget:
    def __init__(self, seconds: float):
        self._deadline = _monotonic() + seconds

    def timeout(self, cap: float) -> float:
        """The timeout of the next call: its cap, or what is left; 503 when too little is left."""
        left = self._deadline - _monotonic()
        if left < _MIN_CALL_SECONDS:
            raise ApiError(503, f'IoT Agent too slow; {_RETRY}', 'iota_device', AGENT_UNAVAILABLE)
        return min(cap, left)


def _settle_existing(tenant: str, apikey: str, external_id: str, urn: str, entity_type: str,
                     attributes: list, budget: _Budget) -> bool:
    """After a lost answer or a 409: True when the agent already holds our device as asked
    (adopted); False after removing our device with other mappings (create it again); ApiError
    otherwise, nothing removed.

    Ours and orphaned: read under our apikey (a twin under another key is never the one read) in
    our tenant service (the headers), naming our entity, of our type, with no datalogger link.
    The entity was created by this very request (the caller provisions only after Orion answered
    201), so none existed before: the device named an entity that did not exist, or this request
    made it.
    """
    try:
        document = iot_agent.get_device(iota_url(), iota_headers(tenant), external_id,
                                        timeout=budget.timeout(IOTA_RECOVERY_TIMEOUT_SECONDS),
                                        apikey=apikey)
    except ApiError:
        raise
    except Exception as exc:  # absent included: not created (yet), or gone; the retry sees
        logger.error("IoT Agent device read failed: device=%s error=%s", external_id, type(exc).__name__)
        raise ApiError(503, f'IoT Agent device could not be read; {_RETRY}', 'iota_device',
                       AGENT_UNAVAILABLE)
    if not _is_ours(document, apikey, urn, entity_type):
        logger.warning("IoT Agent id in use by another entity: device=%s entity=%s", external_id, urn)
        raise ApiError(409, f'External id "{external_id}" is already used by another device in the IoT Agent',
                       'iota_device', EXTERNAL_ID_IN_USE)
    try:
        linked = device_link(tenant, urn)
    except Exception as exc:
        logger.error("Datalogger link read failed, IoT Agent device left in place: device=%s error=%s",
                     external_id, type(exc).__name__)
        raise ApiError(503, f'Datalogger link could not be read; {_RETRY}', 'iota_device',
                       AGENT_UNAVAILABLE)
    if linked is not None:
        logger.warning("IoT Agent device has a datalogger link, left in place: device=%s entity=%s",
                       external_id, urn)
        raise ApiError(409, f'Sensor "{external_id}" is still linked to a datalogger', 'iota_device',
                       SENSOR_LINKED)
    if gateways.agent_attributes_ok(document, attributes) and _made_as_now(document):
        logger.info("IoT Agent device adopted: device=%s entity=%s", external_id, urn)
        return True
    try:
        gone = iot_agent.delete_device(iota_url(), iota_headers(tenant), external_id,
                                       timeout=budget.timeout(IOTA_RECOVERY_TIMEOUT_SECONDS),
                                       apikey=apikey)
    except ApiError:
        raise
    except Exception as exc:
        logger.error("IoT Agent leftover removal failed: device=%s error=%s", external_id, type(exc).__name__)
        gone = False
    if not gone:
        raise ApiError(503, f'IoT Agent leftover could not be removed; {_RETRY}', 'iota_device',
                       AGENT_UNAVAILABLE)
    return False


def _is_ours(document: dict, apikey: str, urn: str, entity_type: str) -> bool:
    """The agent device is the one this registration asks for. Stricter than
    gateways.agent_identity_ok on purpose: a removal needs the apikey present and equal."""
    return (document.get('entity_name') == urn and document.get('apikey') == apikey
            and document.get('entity_type') == entity_type)


def _made_as_now(document: dict) -> bool:
    """Protocol, transport, lazy attributes, commands and static attributes as a registration
    creates a device now (the client's own settings, never a copy of them)."""
    return all(document.get(key) == value for key, value in iot_agent.device_settings().items())


def delete_iota_device(tenant: str, external_id: str, apikey: Optional[str] = None) -> None:
    """With `apikey`, only the device under that key (a twin under another key is never it)."""
    try:
        by_key = {'apikey': apikey} if apikey else {}  # without it, the call as it always was
        ok = iot_agent.delete_device(iota_url(), iota_headers(tenant), external_id, **by_key)
    except Exception as exc:
        logger.error("IoT Agent delete failed: device=%s error=%s", external_id, type(exc).__name__)
        ok = False
    if not ok:
        raise ApiError(502, 'IoT Agent device removal failed', 'iota_device')


def delete_own_iota_device(tenant: str, external_id: str, urn: str) -> None:
    """Remove the agent device only when it maps to `urn`.

    The agent keys a device on its externalId alone, so `Device:<t>:X` and
    `ManufacturingMachine:<t>:X` share one agent id: the namesake's device is left alone.
    Absent (404) means nothing to remove. A read that fails removes nothing and answers 502,
    so the entity (removed last) stays and a retry finishes the job.
    """
    try:
        document = iot_agent.get_device(iota_url(), iota_headers(tenant), external_id)
    except Exception as exc:
        if isinstance(exc, iot_agent.IotAgentError) and exc.status_code == 404:
            return
        logger.error("IoT Agent read before delete failed, device left in place: device=%s "
                     "entity=%s error=%s", external_id, urn, type(exc).__name__)
        raise ApiError(502, 'IoT Agent device read failed; device left in place', 'iota_device')
    owner = document.get('entity_name')
    if owner != urn:
        logger.warning("IoT Agent device belongs to another entity, left in place: device=%s "
                       "entity=%s owner=%s", external_id, urn, owner)
        return
    delete_iota_device(tenant, external_id)


@in_step('orion_entity', 'Entity removal failed')
def delete_orion_entity(tenant: str, urn: str) -> None:
    resp = requests.delete(f"{ORION_URL}/ngsi-ld/v1/entities/{urn}",
                           headers=inject_fiware_headers({}, tenant=tenant, has_context_in_body=False),
                           timeout=10)
    if resp.status_code not in (200, 204, 404):
        raise ApiError(502, 'Entity removal failed', 'orion_entity')


def delete_device(tenant: str, urn: str) -> None:
    """Close the ACL, remove the IoT Agent device, then the entity.

    Every step is idempotent, so a 502 is recovered by repeating the call; the entity
    goes last so a half-deleted device is still visible and can be retried.
    """
    external_id = parse_device_urn(tenant, urn)
    unlink_and_reconcile(tenant, urn)
    delete_own_iota_device(tenant, external_id, urn)
    delete_orion_entity(tenant, urn)


def move_device(tenant: str, urn: str, new_dl_id) -> None:
    parse_device_urn(tenant, urn)
    if declared_sensors_on_device(tenant, urn):
        # The declaration binds the Device to the logger that declared it.
        raise ApiError(409, 'Device is declared by its datalogger; delete it and place it again', 'link')
    target = require_usable_datalogger(tenant, new_dl_id)
    link = device_link(tenant, urn)
    if not link:
        raise ApiError(404, 'Device is not on a datalogger')
    old_id = str(link['datalogger_id'])
    if old_id == target['id']:
        return
    def _move(cur):
        cur.execute("UPDATE iot_datalogger_devices SET datalogger_id = %s "
                    "WHERE tenant_id = %s AND device_urn = %s", (target['id'], tenant, urn))

    # The row moves inside the target's reconcile transaction: if the broker refuses,
    # nothing was committed.
    reconcile_datalogger_acl(tenant, target['id'], mutate=_move)
    try:
        reconcile_datalogger_acl(tenant, old_id)
    except ApiError:
        _set_link_datalogger(tenant, urn, old_id)
        for dl in (target['id'], old_id):
            _run_undo(lambda dl=dl: reconcile_datalogger_acl(tenant, dl), 'reconcile')
        raise
    gateways.start_projection(tenant, [target['id'], old_id])


@in_step('link', 'Database error')
def _set_link_datalogger(tenant: str, urn: str, dl_id: str) -> None:
    with get_db_connection_with_tenant(tenant) as conn:
        conn.cursor(cursor_factory=RealDictCursor).execute(
            "UPDATE iot_datalogger_devices SET datalogger_id = %s "
            "WHERE tenant_id = %s AND device_urn = %s", (dl_id, tenant, urn))
        conn.commit()


@in_step('db', 'Database error')
def read_profile(tenant: str, code: str) -> Optional[dict]:
    """The `sensor_profiles` row of `code`: the tenant's own, else the global one, else None."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id, code, name, sdm_entity_type, sdm_device_category, mapping, "
                    "manufacturer_name, brand_name, model_name, instance_device_urn, metadata "
                    "FROM sensor_profiles WHERE code = %s "
                    "AND (tenant_id IS NULL OR tenant_id = %s) ORDER BY tenant_id NULLS LAST LIMIT 1",
                    (code, tenant))
        return cur.fetchone()


def refuse_foreign_instance_profile(profile: Optional[dict], urn: str) -> None:
    """409 when `profile` is the instance profile of another Device; shared profiles pass."""
    owner = (profile or {}).get('instance_device_urn')
    if owner and owner != urn:
        raise ApiError(409, 'Profile belongs to another device', 'profile')


def _measurements_of(profile: Optional[dict]) -> Optional[list]:
    if not profile:
        return None
    return (profile.get('mapping') or {}).get('measurements', [])


def _profile_measurements(tenant: str, code: str) -> Optional[list]:
    return _measurements_of(read_profile(tenant, code))


# ── the writer move lock, shared, for profile changes ──────────────────

# seconds: a PUT started under a live lock is EXPECTED to land before a move that took the lock
# afterwards can commit (the move waits at least MIN_SETTLE). Not covered: the DNS lookup, the
# separate connect/send/read timeouts of a request, and an agent that applies a PUT late.
_FALLBACK_WINDOW = 30


@contextmanager
def profile_change_lock(tenant: str):
    """The shared writer-move lock of the tenant, held for the whole body; yields the SharedLock.

    A move in progress is 409, a lock that cannot be taken or queried is 502 `db`. Exceptions of
    the body pass unchanged.
    """
    with ExitStack() as stack:
        try:
            lock = stack.enter_context(writer_move_lock.shared(tenant))
        except writer_move_lock.MoveInProgress:
            raise ApiError(409, 'Sensors are being moved; try again in a few minutes',
                           'writer_move') from None
        except writer_move_lock.LockUnavailable:
            raise ApiError(502, 'Database error', 'db') from None
        yield lock


def _lock_alive(lock) -> bool:
    try:
        return bool(lock.alive())
    except Exception as exc:  # a lock that cannot say it is alive is lost
        logger.error("writer move lock check failed (%s)", type(exc).__name__)
        return False


def _guard(lock) -> Callable[[], None]:
    """A `before_put`: raises ApiError(502, db) when the lock is no longer alive."""
    def check() -> None:
        if not _lock_alive(lock):
            raise ApiError(502, 'Database error', 'db')
    return check


def _push_from_last_state(tenant: str, urn: str, external_id: str, old_code: Optional[str],
                          old_ms: list, last_state: tuple) -> None:
    """Put the old profile's attributes back, built from the last known writer state.

    For when the state cannot be read: leaving the new profile's mappings on the device while
    Orion keeps the old profile loses every reading.
    """
    logger.critical(
        "device=%s urn=%s: writer state unreadable while restoring the profile mappings; "
        "pushing the old profile's attributes built from the last known state %r; "
        "save the profile again once the database answers", external_id, urn, last_state)
    iot_agent.update_device_attributes(
        iota_url(), iota_headers(tenant), external_id,
        _attributes_for_state(last_state, tenant, urn, external_id, old_code, old_ms))


DEVICE_PROFILE_LOCK_CLASS = "device-profile"
# Set in the instance profile's metadata while a conversion to it is half done (`link_adopt`), cleared
# with the sensor's pending flag in one transaction: it tells a half-done conversion from a half-done
# outputs change, which both leave `device_update_pending` set.
ADOPT_IN_PROGRESS = "adoptInProgress"


def _connect_device_lock():
    """The dedicated connection of `device_profile_lock` (the writer-move lock's connector)."""
    return writer_move_lock._connect()


@contextmanager
def device_profile_lock(tenant: str, urn: str):
    """Exclusive, non-blocking lock of one Device's profile, held for the body (closing its connection
    releases it): a change of the profile and a datalogger-link conversion of the same Device never
    run at once. Busy is 409 `device_profile`; a lock that cannot be taken or queried is 502 `db`."""
    try:
        conn = _connect_device_lock()
    except writer_move_lock.LockUnavailable:
        raise ApiError(502, 'Database error', 'db') from None
    try:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_lock(hashtext(%s), hashtext(%s))",
                            (DEVICE_PROFILE_LOCK_CLASS, f"{tenant}:{urn}"))
                got = bool(cur.fetchone()[0])
            conn.commit()
        except psycopg2.Error as exc:
            writer_move_lock._rollback(conn)
            logger.error("device profile lock query failed: %s", type(exc).__name__)
            raise ApiError(502, 'Database error', 'db') from None
        if not got:
            raise ApiError(409, 'The profile of this device is being changed; try again', 'device_profile')
        yield
    finally:
        writer_move_lock._close(conn)


def change_device_profile(tenant: str, urn: str, code: str) -> None:
    """Re-provision the IoT Agent attributes, then write the profile on the entity; undo the first
    if the second fails. A Device's DeviceModel comes before both (idempotent, never undone): a
    failure of it leaves the agent untouched, and the mappings are built (a 400 leaves nothing
    behind) before it.

    The shared writer-move lock is held from before the first read until after the undo. Every
    IoT Agent PUT is preceded by a check that the lock is alive; a lost lock before the first PUT
    changes nothing but possibly the DeviceModel (idempotent, kept), a lost lock later is a failed write that is restored (see `restore`).

    For a Device the official attributes go after its DeviceModel; `profileCode` and `sensorType`
    go with them only when the Device still carries a `profileCode` (registered before they stopped
    being written, not yet cleaned): the previous image reads `profileCode` first, so it is kept in
    step for a rollback or a mixed rollout. The one
    failure that is not undone is a leftover attribute that could not be deleted: IoT Agent and
    entity are both on the new profile by then, and repeating the call finishes the job.
    """
    external_id = parse_device_urn(tenant, urn)   # reads nothing
    with profile_change_lock(tenant) as lock, device_profile_lock(tenant, urn):
        _change_device_profile_locked(tenant, urn, code, external_id, lock)


def adopt_device_profile(tenant: str, urn: str, code: str, lock) -> None:
    """`change_device_profile` for a Device its datalogger declares, onto ITS OWN instance profile
    only (the datalogger link converting a sensor recognised from before pairing). The caller holds
    `profile_change_lock` (`lock`) and `device_profile_lock` of `urn`."""
    external_id = parse_device_urn(tenant, urn)
    _change_device_profile_locked(tenant, urn, code, external_id, lock, own_instance=True)


def _change_device_profile_locked(tenant: str, urn: str, code: str, external_id: str,
                                  lock, own_instance: bool = False) -> None:
    import device_models  # it imports this module

    if IOTA_WRITER_ENABLED and not device_link(tenant, urn):
        # Behind the gate a registration may be in flight: agent device made on `iota`, row not yet
        # written. A Device-only PUT now would leave it without its DeviceMeasurement mappings once
        # its row says `iota`. Every registration links its device, so no row is refused.
        raise ApiError(409, 'Device is not on a datalogger', 'link')
    if not own_instance and declared_sensors_on_device(tenant, urn, placed_only=True, external_id=external_id):
        # Its outputs belong to the instance profile the logger was told about: twin of `move_device`.
        raise ApiError(409, 'Device is declared by its datalogger; change its outputs through the datalogger link',
                       'link')
    guard = _guard(lock)
    profile = read_profile(tenant, code)
    if own_instance and (profile or {}).get('instance_device_urn') != urn:
        raise ApiError(409, 'Profile is not the instance profile of this device', 'profile')
    new_ms = _measurements_of(profile)
    if new_ms is None:
        raise ApiError(404, f'Profile "{code}" not found')
    refuse_foreign_instance_profile(profile, urn)
    entity = _orion_devices(tenant, [urn]).get(urn)
    if not entity:
        raise ApiError(404, 'Device not found')
    old_code = entity_profile_code(tenant, entity)
    old_ms = _profile_measurements(tenant, old_code) if old_code else None
    is_device = is_device_type(urn)
    if is_device:
        # 400 before anything is written. The Device would get a sensor DeviceModel made of the
        # profile of something else.
        if (profile.get('sdm_entity_type') or 'Device') != 'Device':
            raise ApiError(400, f'Profile "{code}" is not for a Device')
        device_models.profile_attrs(tenant, profile)
        try:
            # The mappings are built (for the device's writer state now) before anything is
            # written: a 400 leaves no DeviceModel and no PUT.
            iota_attributes_for(tenant, urn, external_id, code, new_ms)
        except KeyError:
            raise ApiError(400, 'Profile has measurements without sdmAttribute')
        except ValueError as exc:
            raise ApiError(400, str(exc))
        except ApiError:
            raise
        except Exception as exc:
            logger.error("IoT Agent update failed: device=%s error=%s", external_id,
                         type(exc).__name__)
            raise ApiError(502, 'IoT Agent device update failed', 'iota_device')

    def fallback(in_use, last_state: tuple) -> None:
        """The blind restore: only under a lock that answers now or answered within 30 s."""
        if _lock_alive(in_use) or time.monotonic() - in_use.last_alive <= _FALLBACK_WINDOW:
            _push_from_last_state(tenant, urn, external_id, old_code, old_ms, last_state)
        else:
            logger.critical(
                "INCONSISTENCY: the lock was lost more than %d s ago and the device state "
                "cannot be read; the IoT Agent attributes of device=%s urn=%s were not put back "
                "(profile %s -> %s); save the profile again once the database answers",
                _FALLBACK_WINDOW, external_id, urn, old_code, code)

    def restore(last_state: Optional[tuple]) -> None:
        if old_ms is not None:
            def push_old():
                try:
                    with ExitStack() as stack:
                        current = lock
                        if not _lock_alive(lock):
                            logger.error("profile change: the lock was lost; taking it again to "
                                         "restore: device=%s urn=%s", external_id, urn)
                            try:
                                current = stack.enter_context(writer_move_lock.shared(tenant))
                            except writer_move_lock.MoveInProgress:
                                # Only a move that includes this device puts its mappings right
                                # (its second PUT applies the entity's profile, still the old one);
                                # another device's move, or one that stops before this device, leaves
                                # the new profile's mappings. Waiting would hold the service's only
                                # worker for as long as the move runs.
                                logger.critical(
                                    "INCONSISTENCY: a move holds the lock; the IoT Agent attributes "
                                    "of device=%s urn=%s were not put back (profile %s -> %s); if the "
                                    "move does not include this device it keeps the new profile's "
                                    "mappings; save the profile again once the move ends",
                                    external_id, urn, old_code, code)
                                return
                            except writer_move_lock.LockUnavailable:
                                if last_state is None:
                                    raise
                                fallback(lock, last_state)
                                return
                        try:
                            push_iota_attributes(tenant, urn, external_id, old_code, old_ms,
                                                 _guard(current))
                        except ApiError as exc:
                            # The state cannot even be read: leaving the new profile's mappings
                            # on the device while Orion keeps the old profile loses every reading,
                            # so push the old attributes built from the last known state.
                            if isinstance(exc, WriterStateError) or exc.step != 'db' or last_state is None:
                                raise
                            fallback(current, last_state)
                except Exception:
                    logger.critical("INCONSISTENCY: could not restore IoT Agent attributes: "
                                    "device=%s urn=%s old_profile=%s new_profile=%s",
                                    external_id, urn, old_code, code)
                    raise
            _run_undo(push_old, 'restore_iota_attributes')
        else:
            logger.critical("INCONSISTENCY: device %s keeps IoT Agent attributes of profile %s "
                            "but the entity still has profile %s (previous profile not readable)",
                            external_id, code, old_code)

    if is_device:
        # The DeviceModel first: it is idempotent and never undone, so a failure here leaves the
        # agent untouched and there is nothing to restore; and the window between the agent push and
        # the Device write shrinks to one request.
        guard()
        device_models.ensure_device_model(tenant, profile)
    try:
        pushed_state = push_iota_attributes(tenant, urn, external_id, code, new_ms, guard)
    except KeyError:
        raise ApiError(400, 'Profile has measurements without sdmAttribute')
    except ValueError as exc:
        raise ApiError(400, str(exc))
    except WriterStateError as exc:
        restore(exc.last_state)
        raise
    except ApiError:
        raise
    except Exception as exc:
        logger.error("IoT Agent update failed: device=%s error=%s", external_id, type(exc).__name__)
        raise ApiError(502, 'IoT Agent device update failed', 'iota_device')
    failure = None
    # Device only: `refDeviceModel`, `deviceCategory` and `controlledProperty` are attributes of the
    # official Device, not of ManufacturingMachine (whose own equivalent is another model), and
    # `installedAt` and `status` are OFFICIAL on ManufacturingMachine. A machine keeps exactly the
    # request it always had: do not unify the two branches.
    try:
        if is_device:
            # ASSUMPTION: "still carries" means a usable `profileCode` (`.legacy`): an unusable one
            # is ignored by every reader, the previous image included, so it cannot win.
            extra = None
            if stored_profile_codes(tenant, entity).legacy is not None:
                extra = {'profileCode': {'type': 'Property', 'value': code},
                         'sensorType': {'type': 'Property', 'value': code}}
            guard()
            device_models.write_profile_attrs(tenant, urn, profile, extra=extra)
        else:
            profile_codes = {'profileCode': {'type': 'Property', 'value': code},
                             'sensorType': {'type': 'Property', 'value': code}}
            guard()
            resp = requests.patch(
                f"{ORION_URL}/ngsi-ld/v1/entities/{urn}/attrs", json=profile_codes,
                headers=inject_fiware_headers({}, tenant=tenant, has_context_in_body=False), timeout=10)
            if resp.status_code not in (200, 204):
                failure = ApiError(502, 'Entity update failed', 'orion_profile')
    except device_models.StaleAttributeError:
        raise
    except ApiError as exc:
        failure = exc
    except Exception as exc:
        logger.error("profile write failed: device=%s error=%s", external_id, type(exc).__name__)
        failure = ApiError(502, 'Entity update failed', 'orion_profile')
    if failure is not None:
        restore(pushed_state)
        raise failure


def is_on_profile(tenant: str, entity: Optional[dict], code: str) -> bool:
    """The one rule for "this device is on that profile" when a profile is edited."""
    return entity_profile_code(tenant, entity) == code


def links_on_profile(tenant: str, code: str) -> list:
    """The datalogger link rows of the tenant's devices on a profile.

    Only devices with a datalogger link: those are the ones that own an IoT Agent device.
    """
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT datalogger_id, device_urn, external_id FROM iot_datalogger_devices "
                    "WHERE tenant_id = %s ORDER BY external_id", (tenant,))
        links = cur.fetchall()
    if not links:
        return []
    entities = _orion_devices(tenant, [d['device_urn'] for d in links])
    return [d for d in links if is_on_profile(tenant, entities.get(d['device_urn']), code)]


def reprovision_profile_devices(tenant: str, code: str, measurements: list, lock=None) -> dict:
    """Push a profile's new attributes to the IoT Agent device of every device on it.

    Best effort per device: a failure is logged and listed, never raised. With a `lock` every PUT
    is guarded and, once the lock is lost, the remaining devices are listed in `failed` untouched.
    """
    out = {'reprovisioned': [], 'failed': []}
    guard = _guard(lock) if lock is not None else _no_check
    links = links_on_profile(tenant, code)
    for index, link in enumerate(links):
        urn = link['device_urn']
        if lock is not None and not _lock_alive(lock):
            logger.error("profile re-provision stopped, the writer move lock was lost: profile=%s "
                         "not_done=%d", code, len(links) - index)
            out['failed'].extend(rest['device_urn'] for rest in links[index:])
            break
        try:
            push_iota_attributes(tenant, urn, link['external_id'], code, measurements, guard)
            out['reprovisioned'].append(urn)
        except Exception as exc:
            logger.error("profile re-provision failed: device=%s profile=%s error=%s",
                         link['external_id'], code, type(exc).__name__)
            out['failed'].append(urn)
    return out
