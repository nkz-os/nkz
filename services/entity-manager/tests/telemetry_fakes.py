"""In-memory stand-ins for the datalogger tables, dynsec and the IoT Agent helper.

The fake connection keeps a working copy per connection: `commit()` publishes it,
`rollback()` or leaving the block discards it, so tests can assert what really
survives a failure. Every observable step also lands in `state.log`, in order.
"""
import copy
import logging
import re
import uuid
import requests
from datetime import datetime, timedelta, timezone
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock


class _Log(list):
    """The event log; notes any Orion or agent call made while the ingestion or a row lock is held."""

    def __init__(self, state):
        super().__init__()
        self._state = state

    def append(self, entry):
        if entry and entry[0] in ("orion", "iota"):
            for kinds in self._state.held.values():
                if kinds & {"ingestion", "row"}:
                    self._state.locked_network.append(entry)
        super().append(entry)


class FakeState:
    def __init__(self):
        self.held = {}  # connection id -> {"ingestion", "row", "gateway"} currently held
        self.locked_network = []  # network events seen while a datalogger lock was held
        self.dataloggers = {}
        self.devices = []
        self.profiles = {}
        self.profile_history = []  # rows of sensor_profile_history, in order
        self.catalogue = {}  # external_id -> row of the `sensors` catalogue ({"profile_code": ...})
        self.log = _Log(self)
        self.suspended = set()
        self.missing_clients = set()
        self.role_topics = {}
        self.fail = {}
        # Row locks of iot_dataloggers taken so far; those whose number is in fail["row_lock_at"]
        # answer like PostgreSQL when lock_timeout ends the wait (`LockNotAvailable`).
        self.row_locks = 0
        self.iota_update_fail_for = set()
        self.after_update = None  # callback(n) after the n-th IoT Agent update (simulates a race)
        self.iota_updates = 0
        self.iota_attrs = []  # (device_id, attributes) of every provision / update
        self.iota_devices = {}  # device_id -> the agent's document (gateway projection tests)
        self.no_gateway_columns = False  # a schema before migration 123
        self.iota_strict = False  # True: provisioning an existing device answers 409
        self.iota_lost_replies = []  # per provision call: "before" / "after" / "cut" / None
        self.iota_timeouts = []  # (call, timeout) of every provision / get / delete
        self.iota_calls = []  # (call, Fiware-Service, apikey) of every provision / get / delete
        self.iota_ignores_apikey = False  # True: get/delete answer as if ?apikey= were not sent
        self.before_iota_get = None  # hook: called with the device id before a get answers
        self.credentials = {}  # credential_hash -> row of iot_datalogger_credentials
        self.pairing_codes = {}  # code_hash -> row of iot_datalogger_pairing_codes
        self.links = {}  # datalogger_id -> row of iot_datalogger_links
        self.declared_sensors = {}  # (datalogger_id, sensor_uid) -> row of iot_datalogger_declared_sensors
        self.declared_outputs = {}  # (datalogger_id, sensor_uid, output_uid) -> row of ..._declared_outputs
        self.routed_outputs = {}  # (datalogger_id, output_uid) -> row of iot_datalogger_routed_outputs
        self.routing_history = []  # rows of iot_datalogger_routing_history, in order
        self.deployments = {}  # device urn -> its open deployment
        self.ticks = 0  # the fake clock: every `now()` is one second later than the last

    @staticmethod
    def unique_violation():
        import psycopg2.errors
        return psycopg2.errors.UniqueViolation("duplicate")


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def close(self):
        pass

    def _now(self):
        state = self.conn.state
        state.ticks += 1
        return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=state.ticks)

    @property
    def rowcount(self):
        return self._rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def execute(self, sql, params=()):
        sql = " ".join(sql.split())
        w = self.conn.working
        log = self.conn.state.log
        self._rows = []
        self._rowcount = 0
        if sql.startswith(("SAVEPOINT", "ROLLBACK TO SAVEPOINT")):
            return
        if "FOR UPDATE" in sql:
            log.append(("sql", "FOR UPDATE"))
        elif "FOR NO KEY UPDATE" in sql:
            log.append(("sql", "FOR NO KEY UPDATE"))
        if "gateway_" in sql and not sql.startswith("UPDATE") and "information_schema" not in sql:
            log.append(("db", "gateway_read"))
            if self.conn.state.no_gateway_columns:
                import psycopg2.errors
                raise psycopg2.errors.UndefinedColumn("no such column")
        held = self.conn.state.held.setdefault(id(self.conn), set())
        if ("FOR UPDATE" in sql or "FOR NO KEY UPDATE" in sql) and "FROM iot_dataloggers" in sql:
            self.conn.state.row_locks += 1
            if self.conn.state.row_locks in self.conn.state.fail.get("row_lock_at", ()):
                import psycopg2.errors
                log.append(("sql", "lock_not_available"))  # the real helper then rolls back
                raise psycopg2.errors.LockNotAvailable("lock timeout")
        if "FOR UPDATE" in sql or "FOR NO KEY UPDATE" in sql:
            held.add("row")
        if "pg_advisory_xact_lock" in sql:
            log.append(("sql", "lock", params[0]))
            kind = params[0].split(":")[0]
            if kind == "gateway" and self.conn.state.fail.get("lock_timeout"):
                import psycopg2.errors
                raise psycopg2.errors.LockNotAvailable("lock timeout")
            held.add(kind)
        elif sql.startswith("SELECT set_config('lock_timeout'"):
            local = sql.rstrip(")").replace(" ", "").endswith(",true")
            log.append(("sql", "lock_timeout" if local else "lock_timeout_session", params[0]))
        elif sql.startswith("SELECT set_config('app."):
            name = re.match(r"SELECT set_config\('(app\.[a-z_]+)'", sql).group(1)
            local = sql.rstrip(")").endswith("true")
            log.append(("sql", "set_config", name, params[0] if params else None, local))
            self.conn.gucs[name] = params[0] if params else None
        elif sql.startswith("SELECT * FROM iot_datalogger_credentials WHERE credential_hash = %s") or \
                sql.startswith("SELECT * FROM iot_datalogger_pairing_codes WHERE code_hash = %s"):
            # The hash-lookup policy: the row is visible only to a session presenting its hash.
            store = (self.conn.state.credentials if "credentials" in sql
                     else self.conn.state.pairing_codes)
            row = store.get(params[0])
            visible = row is not None and self.conn.gucs.get("app.datalogger_lookup_hash") == params[0]
            self._rows = [dict(row)] if visible else []
        elif sql.startswith("SELECT column_name FROM information_schema.columns"):
            log.append(("db", "gateway_schema"))
            self._rows = [] if self.conn.state.no_gateway_columns else [
                {"column_name": c} for c in params[0]]
        elif sql.startswith("SELECT deleted_at IS NOT NULL AS suspended FROM tenants WHERE tenant_id = %s"):
            self._rows = [{"suspended": params[0] in self.conn.state.suspended}]
        elif sql.startswith("SELECT 1 FROM tenants"):
            assert sql == "SELECT 1 FROM tenants WHERE tenant_id = %s AND deleted_at IS NOT NULL"
            self._rows = [{"?column?": 1}] if params[0] in self.conn.state.suspended else []
        elif sql.startswith("SELECT mqtt_username FROM iot_dataloggers"):
            assert "WHERE tenant_id = %s AND status = 'active'" in sql
            self._rows = [{"mqtt_username": r["mqtt_username"]} for r in w["dataloggers"].values()
                          if r["tenant_id"] == params[0] and r["status"] == "active"]
        elif sql.startswith("INSERT INTO iot_dataloggers"):
            tenant, name, kind, username = params
            did = str(uuid.uuid4())
            w["dataloggers"][did] = dict(id=did, tenant_id=tenant, name=name, kind=kind,
                                         mqtt_username=username, status="active",
                                         created_at=None, credentials_rotated_at=None,
                                         revoked_at=None)
            self._rows = [{"id": did}]
        elif sql.startswith("SELECT") and "FROM iot_dataloggers" in sql:
            if "WHERE id" in sql:
                row = w["dataloggers"].get(str(params[0]))
                ok = row and row["tenant_id"] == params[1]
                self._rows = [dict(row)] if ok else []
            else:
                self._rows = [dict(r) for r in w["dataloggers"].values()
                              if r["tenant_id"] == params[0]]
        elif sql.startswith("UPDATE iot_dataloggers SET gateway_external_id"):
            ext, dl, tenant = params
            row = w["dataloggers"].get(str(dl))
            if row and row["tenant_id"] == tenant and row.get("gateway_external_id") is None:
                row["gateway_external_id"] = ext
                self._rowcount = 1
            log.append(("db", "gateway_id"))
        elif sql.startswith("UPDATE iot_dataloggers SET gateway_provisioned_at = NULL"):
            row = w["dataloggers"].get(str(params[0]))
            if row and row["tenant_id"] == params[1]:
                row["gateway_provisioned_at"] = None
                self._rowcount = 1
            log.append(("db", "gateway_marker_clear"))
        elif sql.startswith("UPDATE iot_dataloggers SET gateway_provisioned_at"):
            row = w["dataloggers"].get(str(params[0]))
            if row and row["tenant_id"] == params[1] and row.get("gateway_provisioned_at") is None:
                row["gateway_provisioned_at"] = "now"
                self._rowcount = 1
            log.append(("db", "gateway_marker"))
        elif sql.startswith("UPDATE iot_dataloggers"):
            row = w["dataloggers"].get(str(params[0]))
            if row and row["tenant_id"] == params[1]:
                if "'revoked'" in sql:
                    row["status"] = "revoked"
                elif "'active'" in sql:
                    row["status"] = "active"
                else:
                    row["credentials_rotated_at"] = datetime.now(timezone.utc)
                self._rowcount = 1
        elif sql.startswith("DELETE FROM iot_dataloggers"):
            row = w["dataloggers"].get(str(params[0]))
            if row and row["tenant_id"] == params[1]:
                del w["dataloggers"][str(params[0])]
                self._rowcount = 1
        elif sql.startswith("SELECT") and "FROM iot_datalogger_devices" in sql:
            if "dm_writer" in sql and self.conn.state.fail.get("dm_state"):
                raise RuntimeError("state read failed")
            rows = [r for r in w["devices"] if r["tenant_id"] == params[0]]
            if "device_urn = %s" in sql:
                rows = [r for r in rows if r["device_urn"] == params[1]]
            elif "datalogger_id = %s" in sql:
                rows = [r for r in rows if str(r["datalogger_id"]) == str(params[1])]
            self._rows = [dict(r) for r in rows]
        elif sql.startswith("INSERT INTO iot_datalogger_devices"):
            dl, tenant, urn, ext, *state = params
            writer, shape = state if state else ("em", None)
            if any(r["tenant_id"] == tenant and r["device_urn"] == urn for r in w["devices"]):
                self._rows = []
            else:
                w["devices"].append(dict(datalogger_id=str(dl), tenant_id=tenant,
                                         device_urn=urn, external_id=ext,
                                         dm_writer=writer, dm_shape=shape))
                self._rows = [{"device_urn": urn}]
                log.append(("db", "link"))
        elif sql.startswith("DELETE FROM iot_datalogger_devices"):
            before = len(w["devices"])
            w["devices"] = [r for r in w["devices"]
                            if not (r["tenant_id"] == params[0] and r["device_urn"] == params[1])]
            self._rowcount = before - len(w["devices"])
            log.append(("db", "unlink"))
        elif sql.startswith("UPDATE iot_datalogger_devices"):
            for r in w["devices"]:
                if r["tenant_id"] == params[1] and r["device_urn"] == params[2]:
                    r["datalogger_id"] = str(params[0])
                    self._rowcount += 1
            log.append(("db", "move"))
        elif sql.startswith("INSERT INTO sensor_profiles"):
            columns = [c.strip() for c in re.search(r"\(([^)]*)\) VALUES", sql).group(1).split(",")]
            row = dict(zip(columns, (getattr(v, "adapted", v) for v in params), strict=True))
            if self.conn.state.fail.get("profile_unique"):
                raise self.conn.state.unique_violation()
            code = row["code"]
            self.conn.state.profiles[code] = row
            self._rows = [{"code": code}]
            self._rowcount = 1
        elif sql.startswith("UPDATE sensor_profiles SET metadata = metadata - %s"):
            key, code, tenant = params     # jsonb minus a key: the other keys stay
            row = self.conn.state.profiles.get(code)
            if row and row.get("tenant_id") == tenant:
                row["metadata"] = {k: v for k, v in (getattr(row.get("metadata"), "adapted", row.get("metadata"))
                                                     or {}).items() if k != key}
                self._rowcount = 1
        elif sql.startswith("UPDATE sensor_profiles"):
            *values, code, tenant = params
            assignments = re.search(r" SET (.*?) WHERE ", sql).group(1).split(", ")
            columns = [a.removesuffix(" = %s") for a in assignments]
            row = self.conn.state.profiles.get(code)
            if row and row.get("tenant_id") == tenant:
                row.update(zip(columns, (getattr(v, "adapted", v) for v in values), strict=True))
                self._rowcount = 1
                if "RETURNING" in sql:
                    self._rows = [{c.strip(): row.get(c.strip())
                                   for c in sql.split(" RETURNING ")[1].split(",")}]
        elif sql.startswith("DELETE FROM sensor_profiles WHERE tenant_id = %s AND instance_device_urn = %s"):
            tenant, instance_urn = params  # every instance profile of that Device
            codes = [c for c, r in self.conn.state.profiles.items()
                     if r.get("tenant_id") == tenant and r.get("instance_device_urn") == instance_urn]
            for c in codes:
                del self.conn.state.profiles[c]
            self._rowcount = len(codes)
        elif sql.startswith("DELETE FROM sensors WHERE tenant_id = %s AND external_id = %s"):
            tenant, ext = params
            self._rowcount = 1 if self.conn.state.catalogue.pop(ext, None) is not None else 0
            self.conn.state.log.append(("catalogue", "delete", ext, self._rowcount))
        elif sql.startswith("DELETE FROM sensor_profiles"):
            code, tenant, instance_urn = params  # only an instance profile of that Device
            row = self.conn.state.profiles.get(code)
            if row and row.get("tenant_id") == tenant and row.get("instance_device_urn") == instance_urn:
                del self.conn.state.profiles[code]
                self._rowcount = 1
        elif sql.startswith("INSERT INTO sensor_profile_history"):
            tenant, code, mapping, changed_by = params
            self.conn.state.profile_history.append(dict(
                tenant_id=tenant, code=code, mapping=getattr(mapping, "adapted", mapping),
                changed_by=changed_by))
            self._rowcount = 1
        elif "FROM sensor_profiles" in sql and "SELECT tenant_id" in sql:
            p = self.conn.state.profiles.get(params[0])
            self._rows = [{"tenant_id": p.get("tenant_id"),
                           "instance_device_urn": p.get("instance_device_urn")}] if p else []
        elif "FROM sensor_profiles" in sql and "WHERE (tenant_id IS NULL OR tenant_id = %s)" in sql:
            # the profile list: the tenant's and the global ones, instance profiles left out
            columns = re.search(r"^SELECT (.*?) FROM", sql).group(1).split(", ")
            self._rows = [{c: (p.get(c) if c != "code" else code) for c in columns}
                          for code, p in sorted(self.conn.state.profiles.items())
                          if p.get("tenant_id") in (None, params[0])
                          and not ("instance_device_urn IS NULL" in sql and p.get("instance_device_urn"))]
        elif "FROM sensor_profiles" in sql:
            if "ANY(%s)" in sql:
                own = "AND tenant_id = %s" in sql and "IS NULL" not in sql     # the link status: this tenant's only
                self._rows = [{"code": c, **self.conn.state.profiles[c]}
                              for c in params[0] if c in self.conn.state.profiles
                              and (not own or self.conn.state.profiles[c].get("tenant_id") == params[1])]
            else:
                p = self.conn.state.profiles.get(params[0])
                row = {"code": params[0], **(p or {})}
                columns = re.search(r"^SELECT (.*?) FROM", sql).group(1).split(", ")
                self._rows = [{c: row.get(c) for c in columns}] if p else []
        elif sql.startswith("SELECT routing_state FROM iot_datalogger_links WHERE datalogger_id = %s"):
            row = w["links"].get(str(params[0]))
            self._rows = [{"routing_state": row["routing_state"]}] \
                if row and row["tenant_id"] == params[1] else []
        elif sql.startswith("SELECT mqtt_password_reissue_required, paired_at FROM iot_datalogger_links "
                            "WHERE datalogger_id = %s"):
            row = w["links"].get(str(params[0]))
            self._rows = [{"mqtt_password_reissue_required": row["mqtt_password_reissue_required"],
                           "paired_at": row.get("paired_at")}] \
                if row and row["tenant_id"] == params[1] else []
        elif sql.startswith("SELECT credentials_rotated_at FROM iot_dataloggers WHERE id = %s AND tenant_id = %s"):
            row = w["dataloggers"].get(str(params[0]))
            self._rows = [{"credentials_rotated_at": row.get("credentials_rotated_at")}] \
                if row and row["tenant_id"] == params[1] else []
        elif sql.startswith("UPDATE iot_datalogger_links SET mqtt_password_reissue_required = true WHERE datalogger_id = %s"):
            row = w["links"].get(str(params[0]))
            if row and row["tenant_id"] == params[1]:
                row["mqtt_password_reissue_required"] = True
                self._rowcount = 1
        elif sql.startswith("DELETE FROM iot_datalogger_pairing_codes WHERE datalogger_id = %s"):
            assert "used_at IS NULL" in sql
            for h, r in list(w["pairing_codes"].items()):
                if str(r["datalogger_id"]) == str(params[0]) and r["tenant_id"] == params[1] \
                        and r["used_at"] is None:
                    del w["pairing_codes"][h]
                    self._rowcount += 1
        elif sql.startswith("INSERT INTO iot_datalogger_pairing_codes"):
            dl, tenant, code_hash, issue, created_by, ttl = params
            expires = datetime.now(timezone.utc) + timedelta(seconds=ttl)
            w["pairing_codes"][code_hash] = dict(
                id=str(uuid.uuid4()), datalogger_id=str(dl), tenant_id=tenant, code_hash=code_hash,
                issue_mqtt_password=issue, created_by=created_by, expires_at=expires, used_at=None)
            self._rows = [{"expires_at": expires}]
        elif sql.startswith("UPDATE iot_datalogger_pairing_codes SET used_at = now()"):
            assert "used_at IS NULL AND expires_at > now()" in sql and "RETURNING" in sql
            for r in w["pairing_codes"].values():
                if r["id"] == str(params[0]) and r["tenant_id"] == params[1] and r["used_at"] is None \
                        and r["expires_at"] > datetime.now(timezone.utc):
                    r["used_at"] = datetime.now(timezone.utc)
                    self._rows = [{"issue_mqtt_password": r["issue_mqtt_password"]}]
                    self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_pairing_codes SET used_at = NULL"):
            assert sql.endswith("AND expires_at > clock_timestamp()")
            log.append(("sql", "give_back_update"))
            for r in w["pairing_codes"].values():
                if r["id"] == str(params[0]) and r["tenant_id"] == params[1] \
                        and r["expires_at"] > datetime.now(timezone.utc):
                    r["used_at"] = None
                    self._rowcount += 1
        elif sql.startswith("SELECT 1 FROM iot_datalogger_pairing_codes WHERE id = %s"):
            assert ("used_at IS NOT NULL AND expires_at = %s "
                    "AND expires_at > clock_timestamp() - make_interval(secs => %s)") in sql
            since = datetime.now(timezone.utc) - timedelta(seconds=params[3])
            self._rows = [{"?column?": 1} for r in w["pairing_codes"].values()
                          if r["id"] == str(params[0]) and r["tenant_id"] == params[1]
                          and r["used_at"] is not None and r["expires_at"] == params[2] and r["expires_at"] > since]
        elif sql.startswith("UPDATE iot_datalogger_pairing_codes SET expires_at = now()"):
            assert "used_at IS NOT NULL AND expires_at > now() - make_interval(secs => %s)" in sql
            now = datetime.now(timezone.utc)
            since = now - timedelta(seconds=params[2])
            for r in w["pairing_codes"].values():
                if str(r["datalogger_id"]) == str(params[0]) and r["tenant_id"] == params[1] \
                        and r["used_at"] is not None and r["expires_at"] > since:
                    r["expires_at"] = now
                    self._rowcount += 1
        elif sql.startswith("SELECT datalogger_id FROM iot_datalogger_credentials WHERE datalogger_id = %s"):
            self._rows = [{"datalogger_id": r["datalogger_id"]} for r in w["credentials"].values()
                          if str(r["datalogger_id"]) == str(params[0]) and r["tenant_id"] == params[1]]
        elif sql.startswith("DELETE FROM iot_datalogger_credentials WHERE datalogger_id = %s"):
            for h, r in list(w["credentials"].items()):
                if str(r["datalogger_id"]) == str(params[0]) and r["tenant_id"] == params[1]:
                    del w["credentials"][h]
                    self._rowcount += 1
        elif sql.startswith("INSERT INTO iot_datalogger_credentials"):
            dl, tenant, cred_hash = params
            for h, r in list(w["credentials"].items()):
                if str(r["datalogger_id"]) == str(dl):
                    del w["credentials"][h]
            w["credentials"][cred_hash] = dict(datalogger_id=str(dl), tenant_id=tenant,
                                               credential_hash=cred_hash)
        elif sql.startswith("INSERT INTO iot_datalogger_links"):
            assert "routing_state = EXCLUDED" not in sql  # re-pairing keeps the routing state
            dl, tenant, install, software, state, issued = params
            row = w["links"].get(str(dl))
            if row is None:
                row = w["links"][str(dl)] = dict(datalogger_id=str(dl), tenant_id=tenant,
                                                 routing_state=state,
                                                 mqtt_password_reissue_required=False)
            row.update(install_id=install, software=getattr(software, "adapted", software),
                       paired_at=datetime.now(timezone.utc))
            row["mqtt_password_reissue_required"] = row["mqtt_password_reissue_required"] and not issued
            self._rows = [{"routing_state": row["routing_state"]}]
        elif sql.startswith("SELECT declaration_hash, declaration_error FROM iot_datalogger_links"):
            row = w["links"].get(str(params[0]))
            ok = row and row["tenant_id"] == params[1]
            self._rows = [{"declaration_hash": row.get("declaration_hash"),
                           "declaration_error": row.get("declaration_error")}] if ok else []
        elif sql.startswith("SELECT routing_state, last_seen_at, software, declaration_received_at"):
            row = w["links"].get(str(params[0]))
            ok = row and row["tenant_id"] == params[1]
            cols = [c.strip() for c in re.search(r"^SELECT (.*?) FROM", sql).group(1).split(",")]
            self._rows = [{c: row.get(c) for c in cols}] if ok else []
        elif sql.startswith("UPDATE iot_datalogger_links SET last_seen_at = now(), declaration_error = NULL"):
            row = w["links"].get(str(params[0]))
            if row and row["tenant_id"] == params[1]:
                row.update(last_seen_at=self._now(), declaration_error=None)
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_links SET declaration_error = %s, last_seen_at = now()"):
            reason, dl, tenant = params
            row = w["links"].get(str(dl))
            if row and row["tenant_id"] == tenant:
                row.update(declaration_error=reason, last_seen_at=self._now())
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_links SET declaration = %s, declaration_hash = %s"):
            doc, digest, dl, tenant = params
            row = w["links"].get(str(dl))
            if row and row["tenant_id"] == tenant:
                now = self._now()
                row.update(declaration=getattr(doc, "adapted", doc), declaration_hash=digest,
                           declaration_received_at=now, declaration_error=None, last_seen_at=now)
                self._rowcount = 1
        elif sql.startswith("SELECT DISTINCT s.datalogger_id FROM iot_datalogger_declared_sensors"):
            # the platform loggers with a connected sensor on one of the Devices (no log entry: a probe)
            tenant, urns = params
            self._rows = [{"datalogger_id": dl} for dl in sorted({
                r["datalogger_id"] for r in w["declared_sensors"].values()
                if r["tenant_id"] == tenant and r["state"] == "connected" and r["device_urn"] in urns
                and (w["links"].get(str(r["datalogger_id"])) or {}).get("tenant_id") == tenant
                and w["links"][str(r["datalogger_id"])]["routing_state"] == "platform"})]
        elif sql.startswith("SELECT datalogger_id FROM iot_datalogger_links WHERE tenant_id = %s"):
            self._rows = [{"datalogger_id": k} for k, r in sorted(w["links"].items())
                          if r["tenant_id"] == params[0] and r["routing_state"] == "platform"]
        elif sql.startswith("UPDATE iot_datalogger_links SET routing_stale"):
            if self.conn.state.fail.get("stale_marker"):
                raise RuntimeError("marker write failed")
            value = "= true" in sql
            dl, tenant = params
            row = w["links"].get(str(dl))
            if row and row["tenant_id"] == tenant and (not value or row["routing_state"] == "platform"):
                row["routing_stale"] = value
                self._rowcount = 1
        elif sql.startswith("SELECT datalogger_id, sensor_uid FROM iot_datalogger_declared_sensors"):
            tenant, urn = params[0], params[1]
            ext = params[2] if "external_id = %s" in sql else None
            only_placed = "profile_code IS NOT NULL" in sql
            self._rows = [{"datalogger_id": r["datalogger_id"], "sensor_uid": r["sensor_uid"]}
                          for r in w["declared_sensors"].values()
                          if r["tenant_id"] == tenant
                          and (r["device_urn"] == urn or (ext is not None and r["external_id"] == ext))
                          and (not only_placed or r["profile_code"] is not None)]
        elif sql.startswith("SELECT sensor_uid, device_update_pending FROM iot_datalogger_declared_sensors"):
            # READ COMMITTED: this statement sees what was committed meanwhile, not the transaction's start
            self._rows = [dict(r) for k, r in self.conn.state.declared_sensors.items()
                          if k[0] == str(params[0]) and r["tenant_id"] == params[1]
                          and r.get("device_update_pending")]
        elif sql.startswith("SELECT") and "FROM iot_datalogger_declared_sensors" in sql:
            log.append(("db", "read", "declared_sensors"))
            self._rows = [dict(r) for k, r in w["declared_sensors"].items()
                          if k[0] == str(params[0]) and r["tenant_id"] == params[1]]
        elif sql.startswith("SELECT") and "FROM iot_datalogger_declared_outputs" in sql:
            log.append(("db", "read", "declared_outputs"))
            self._rows = [dict(r) for k, r in w["declared_outputs"].items()
                          if k[0] == str(params[0]) and r["tenant_id"] == params[1]]
        elif sql.startswith("INSERT INTO iot_datalogger_declared_sensors"):
            dl, tenant, uid, name, description, active, read_only, poll, maker, legacy = params
            now = self._now()
            w["declared_sensors"][(str(dl), uid)] = dict(
                datalogger_id=str(dl), tenant_id=tenant, sensor_uid=uid, name=name,
                description=description, active=active, read_only=read_only, poll_seconds=poll,
                maker=getattr(maker, "adapted", maker), legacy_external_id=legacy, declared=True,
                first_seen_at=now, last_seen_at=now, resumed_at=None, state="pending",
                external_id=None, device_urn=None, profile_code=None, device_update_pending=False)
            self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_sensors SET profile_code = %s, device_update_pending = true"):
            assert sql.endswith("AND profile_code IS NULL")
            code, dl, tenant, uid = params
            row = w["declared_sensors"].get((str(dl), uid))
            if row is not None and row["tenant_id"] == tenant and row["profile_code"] is None:
                row["profile_code"] = code
                row["device_update_pending"] = True
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_sensors SET profile_code = NULL, device_update_pending = false"):
            assert sql.endswith("AND profile_code = %s")
            dl, tenant, uid, code = params
            row = w["declared_sensors"].get((str(dl), uid))
            if row is not None and row["tenant_id"] == tenant and row["profile_code"] == code:
                row["profile_code"] = None
                row["device_update_pending"] = False
                self._rowcount = 1
            log.append(("db", "adopt_undo"))
        elif sql.startswith("UPDATE iot_datalogger_declared_sensors SET device_update_pending = "):
            dl, tenant, uid = params
            row = w["declared_sensors"].get((str(dl), uid))
            if row is not None and row["tenant_id"] == tenant:
                row["device_update_pending"] = "= true" in sql
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_sensors SET name = %s"):
            name, description, active, read_only, poll, maker, legacy, dl, tenant, uid = params
            row = w["declared_sensors"][(str(dl), uid)]
            assert row["tenant_id"] == tenant
            row.update(name=name, description=description, active=active, read_only=read_only,
                       poll_seconds=poll, maker=getattr(maker, "adapted", maker),
                       legacy_external_id=legacy, declared=True, last_seen_at=self._now())
            if "resumed_at = now()" in sql:
                row["resumed_at"] = self._now()
            self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_sensors SET state = 'connected'"):
            ext, urn, dl, tenant, uid = params
            row = w["declared_sensors"].get((str(dl), uid))
            if row is not None:     # a vanished row is a zero rowcount, as in PostgreSQL
                assert row["tenant_id"] == tenant
                row.update(state="connected", external_id=ext, device_urn=urn)
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_sensors SET state = 'pending'"):
            dl, tenant, uid, *on_device = params   # `_forget_device` adds "AND device_urn = %s"
            row = w["declared_sensors"][(str(dl), uid)]
            assert row["tenant_id"] == tenant
            if on_device and row.get("device_urn") != on_device[0]:
                self._rowcount = 0
                return
            row.update(state="pending", external_id=None, device_urn=None, profile_code=None)
            if "device_update_pending = false" in sql:
                row["device_update_pending"] = False
            self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_sensors SET external_id = %s, profile_code = %s"):
            ext, code, dl, tenant, uid = params
            row = w["declared_sensors"][(str(dl), uid)]
            assert row["tenant_id"] == tenant
            row.update(external_id=ext, profile_code=code, state="incomplete")
            self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_sensors SET declared = false"):
            dl, tenant, uid = params
            row = w["declared_sensors"][(str(dl), uid)]
            assert row["tenant_id"] == tenant
            row["declared"] = False
            self._rowcount = 1
        elif sql.startswith("DELETE FROM iot_datalogger_declared_outputs WHERE datalogger_id = %s AND tenant_id = %s "
                            "AND sensor_uid = %s AND output_uid = %s"):
            dl, tenant, suid, ouid = params
            row = w["declared_outputs"].get((str(dl), suid, ouid))
            if row is not None and row["tenant_id"] == tenant:
                del w["declared_outputs"][(str(dl), suid, ouid)]
                self._rowcount = 1
        elif sql.startswith("DELETE FROM iot_datalogger_declared_sensors WHERE datalogger_id = %s AND tenant_id = %s "
                            "AND sensor_uid = %s AND state = 'pending' AND device_urn IS NULL "
                            "AND external_id IS NULL AND profile_code IS NULL"):
            dl, tenant, uid = params
            row = w["declared_sensors"].get((str(dl), uid))
            if row is not None and row["tenant_id"] == tenant and row["state"] == "pending" \
                    and row["device_urn"] is None and row["external_id"] is None and row["profile_code"] is None:
                del w["declared_sensors"][(str(dl), uid)]
                self._rowcount = 1
                if "RETURNING sensor_uid" in sql:
                    self._rows = [{"sensor_uid": uid}]
        elif sql.startswith("INSERT INTO iot_datalogger_declared_outputs"):
            dl, tenant, suid, ouid, name, unit, value_type, legacy_key, dup = params
            now = self._now()
            w["declared_outputs"][(str(dl), suid, ouid)] = dict(
                datalogger_id=str(dl), tenant_id=tenant, sensor_uid=suid, output_uid=ouid, name=name,
                unit=unit, value_type=value_type, legacy_key=legacy_key, declared=True,
                duplicate_name=dup, first_seen_at=now, last_seen_at=now)
            self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_outputs SET name = %s"):
            name, unit, value_type, legacy_key, dup, dl, tenant, suid, ouid = params
            row = w["declared_outputs"][(str(dl), suid, ouid)]
            assert row["tenant_id"] == tenant
            row.update(name=name, unit=unit, value_type=value_type, legacy_key=legacy_key,
                       duplicate_name=dup, declared=True, last_seen_at=self._now())
            self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_declared_outputs SET declared = false"):
            dl, tenant, suid, ouid = params
            row = w["declared_outputs"][(str(dl), suid, ouid)]
            assert row["tenant_id"] == tenant
            row.update(declared=False, duplicate_name=False)
            self._rowcount = 1
        elif sql.startswith("SELECT") and "FROM iot_datalogger_links" in sql:
            # any other column list (routing and applied state), with or without FOR UPDATE
            row = w["links"].get(str(params[0]))
            ok = row and row["tenant_id"] == params[1]
            cols = [c.strip() for c in re.search(r"^SELECT (.*?) FROM", sql).group(1).split(",")]
            self._rows = [{c: row.get(c) for c in cols}] if ok else []
        elif sql.startswith("UPDATE iot_datalogger_links SET routing_state = 'platform' WHERE"):
            row = w["links"].get(str(params[0]))
            if row and row["tenant_id"] == params[1]:
                row["routing_state"] = "platform"
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_links SET routing_version = %s, routing_document = %s"):
            version, doc, digest, dl, tenant = params
            row = w["links"].get(str(dl))
            if row and row["tenant_id"] == tenant:
                row.update(routing_version=version, routing_document=getattr(doc, "adapted", doc),
                           routing_hash=digest)
                if "routing_stale = false" in sql:
                    row["routing_stale"] = False
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_links SET last_seen_at = now() WHERE"):
            row = w["links"].get(str(params[0]))
            if row and row["tenant_id"] == params[1]:
                row["last_seen_at"] = self._now()
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_links SET applied_version = %s"):
            version, digest, result, report, dl, tenant = params
            row = w["links"].get(str(dl))
            if row and row["tenant_id"] == tenant:
                now = self._now()
                row.update(applied_version=version, applied_hash=digest, applied_result=result,
                           applied_report=getattr(report, "adapted", report), applied_at=now,
                           last_seen_at=now)
                self._rowcount = 1
        elif sql.startswith("UPDATE iot_datalogger_links SET applied_report = %s"):
            report, dl, tenant = params
            row = w["links"].get(str(dl))
            if row and row["tenant_id"] == tenant:
                row.update(applied_report=getattr(report, "adapted", report), last_seen_at=self._now())
                self._rowcount = 1
        elif sql.startswith("SELECT") and "FROM iot_datalogger_routed_outputs" in sql:
            self._rows = [dict(r) for k, r in w["routed_outputs"].items()
                          if k[0] == str(params[0]) and r["tenant_id"] == params[1]]
        elif sql.startswith("INSERT INTO iot_datalogger_routed_outputs (datalogger_id, tenant_id, output_uid) "):
            assert "ON CONFLICT (datalogger_id, output_uid) DO NOTHING" in sql
            dl, tenant, ouid = params
            w["routed_outputs"].setdefault((str(dl), ouid), dict(
                datalogger_id=str(dl), tenant_id=tenant, output_uid=ouid, first_routed_at=self._now(),
                stopped_at=None, stopped_by=None))
        elif sql.startswith("INSERT INTO iot_datalogger_routed_outputs (datalogger_id, tenant_id, output_uid, "
                            "stopped_at, stopped_by)"):
            assert "ON CONFLICT (datalogger_id, output_uid) DO UPDATE" in sql
            dl, tenant, ouid, user = params
            now = self._now()
            row = w["routed_outputs"].setdefault((str(dl), ouid), dict(
                datalogger_id=str(dl), tenant_id=tenant, output_uid=ouid, first_routed_at=now))
            row.update(stopped_at=now, stopped_by=user)
        elif sql.startswith("INSERT INTO iot_datalogger_routing_history"):
            dl, tenant, version, digest, doc, user = params
            w["routing_history"].append(dict(
                datalogger_id=str(dl), tenant_id=tenant, version=version, hash=digest,
                document=getattr(doc, "adapted", doc), created_by=user, created_at=self._now()))
        else:
            raise AssertionError(f"unexpected SQL: {sql}")


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.gucs = {}  # transaction-local settings; gone at commit / rollback
        self.working = self._snapshot()

    def _snapshot(self):
        s = self.state
        return copy.deepcopy({"dataloggers": s.dataloggers, "devices": s.devices,
                              "credentials": s.credentials, "pairing_codes": s.pairing_codes,
                              "links": s.links,
                              "declared_sensors": s.declared_sensors,
                              "declared_outputs": s.declared_outputs,
                              "routed_outputs": s.routed_outputs,
                              "routing_history": s.routing_history})

    def cursor(self, *a, **kw):
        return _Cursor(self)

    def commit(self):
        if self.state.fail.get("commit"):
            raise RuntimeError("commit failed")
        if self.state.fail.get("commit_of_marker") and self.state.log and self.state.log[-1] == ("db", "gateway_marker"):
            raise RuntimeError("commit failed")
        self.state.held.pop(id(self), None)
        self.gucs = {}
        self.state.dataloggers = self.working["dataloggers"]
        self.state.devices = self.working["devices"]
        self.state.credentials = self.working["credentials"]
        self.state.pairing_codes = self.working["pairing_codes"]
        self.state.links = self.working["links"]
        self.state.declared_sensors = self.working["declared_sensors"]
        self.state.declared_outputs = self.working["declared_outputs"]
        self.state.routed_outputs = self.working["routed_outputs"]
        self.state.routing_history = self.working["routing_history"]
        self.state.log.append(("sql", "commit"))

    def rollback(self):
        self.state.held.pop(id(self), None)
        self.state.log.append(("sql", "rollback"))
        self.gucs = {}
        self.working = self._snapshot()


def fake_db(state):
    @contextmanager
    def _helper(tenant):
        conn = FakeConn(state)
        try:
            yield conn
        except Exception as exc:
            # what the real helper does with every exception raised inside its block
            logging.getLogger("db_helper").error("Database error with tenant context: %s", exc)
            raise
        finally:
            state.held.pop(id(conn), None)

    return _helper


class _DynsecError(Exception):
    def __init__(self, command, error):
        super().__init__(f"dynsec {command} failed: {error}")
        self.command = command
        self.error = error


class _IotAgentError(Exception):
    def __init__(self, status_code, body=""):
        super().__init__(f"IoT Agent error: {status_code}")
        self.status_code = status_code


def fake_dynsec(state):
    """Module-shaped stand-in for common.mqtt_dynsec."""
    client = MagicMock(name="dynsec_client")

    def run(cmds):
        for c in cmds:
            if c["command"] == "getClient" and c["username"] in state.missing_clients:
                raise _DynsecError("getClient", "Client not found")
        return [{}]

    client.run.side_effect = run

    def _maybe_fail(step, *a):
        mode = state.fail.get(step)
        if mode == "once":  # the broker fails this call and is back for the next
            state.fail.pop(step)
        if mode:
            raise _DynsecError(step, "boom")

    def create_account(c, name, password):
        state.log.append(("dynsec", "create_account", name))
        _maybe_fail("create_account")
        state.missing_clients.discard(name)

    def set_role_topics(c, role, topics):
        state.log.append(("dynsec", "set_role_topics", role))
        _maybe_fail("set_role_topics")
        state.role_topics[role] = set(topics)

    def set_password(c, name, password):
        state.log.append(("dynsec", "set_password", name))
        if name in state.missing_clients:
            raise _DynsecError("setClientPassword", "Client not found")

    def disable(c, name):
        state.log.append(("dynsec", "disable", name))
        if name in state.missing_clients:
            raise _DynsecError("disableClient", "Client not found")

    def enable(c, name):
        state.log.append(("dynsec", "enable", name))
        if name in state.missing_clients:
            raise _DynsecError("enableClient", "Client not found")

    def delete_account(c, name):
        state.log.append(("dynsec", "delete_account", name))
        state.role_topics.pop(name, None)

    return SimpleNamespace(
        DynsecError=_DynsecError, DynsecTimeout=_DynsecError,
        dynsec_from_env=lambda: client, create_account=create_account,
        set_role_topics=set_role_topics, set_password=set_password, disable=disable,
        enable=enable, delete_account=delete_account, client=client)


def _real_iot_agent():
    """common.iot_agent from its file: `common.iot_agent` may be a MagicMock in sys.modules."""
    spec = importlib.util.spec_from_file_location(
        "_real_iot_agent", os.path.join(_services_dir, "common", "iot_agent.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fake_iota(state, apikey="KEY123"):
    """Module-shaped stand-in for common.iot_agent."""
    device_settings = _real_iot_agent().device_settings  # what the real client creates a device with

    def provision_device(url, headers, timeout=None, **kw):
        state.log.append(("iota", "provision", kw["device_id"]))
        state.iota_calls.append(("provision", headers.get("Fiware-Service"), kw["apikey"]))
        state.iota_attrs.append((kw["device_id"], kw["attributes"]))
        state.iota_timeouts.append(("provision", timeout))
        if state.fail.get("provision"):
            code = state.fail["provision"]  # True: the agent refuses the device; a number: that status
            raise _IotAgentError(code if isinstance(code, int) and not isinstance(code, bool) else 400, "boom")
        lost = state.iota_lost_replies.pop(0) if state.iota_lost_replies else None
        if lost == "before":  # the agent never got it (or has not yet): nothing created
            raise requests.exceptions.ReadTimeout("lost")
        if state.iota_strict and kw["device_id"] in state.iota_devices:
            raise _IotAgentError(409, "duplicate")
        state.iota_devices[kw["device_id"]] = {
            "device_id": kw["device_id"], "entity_name": kw["entity_name"],
            "entity_type": kw["entity_type"], "apikey": kw["apikey"],
            "attributes": copy.deepcopy(kw["attributes"]),
            **device_settings(kw.get("static_attributes"))}
        if lost == "after":  # created, but the answer never came back
            raise requests.exceptions.ReadTimeout("lost")
        if lost == "cut":
            raise requests.exceptions.ConnectionError("cut")

    def delete_device(url, headers, device_id, timeout=None, apikey=None):
        state.log.append(("iota", "delete", device_id))
        state.iota_timeouts.append(("delete", timeout))
        state.iota_calls.append(("delete", headers.get("Fiware-Service"), apikey))
        doc = state.iota_devices.get(device_id)
        if apikey and not state.iota_ignores_apikey and doc is not None and doc.get("apikey") != apikey:
            # the twin under another key stays
            return True
        if state.fail.get("iota_delete") == "timeout":
            raise requests.exceptions.ReadTimeout("lost")
        if state.fail.get("iota_delete") is True:
            return False
        state.iota_devices.pop(device_id, None)
        return True

    def get_device(url, headers, device_id, timeout=None, apikey=None):
        state.log.append(("iota", "get", device_id))
        state.iota_timeouts.append(("get", timeout))
        state.iota_calls.append(("get", headers.get("Fiware-Service"), apikey))
        if state.before_iota_get:
            state.before_iota_get(device_id)
        if state.fail.get("iota_get") == "timeout":
            raise requests.exceptions.ReadTimeout("lost")
        if state.fail.get("iota_get"):
            code = state.fail["iota_get"]
            raise _IotAgentError(code if isinstance(code, int) and not isinstance(code, bool) else 500, "boom")
        if device_id not in state.iota_devices or (
                apikey and not state.iota_ignores_apikey
                and state.iota_devices[device_id].get("apikey") != apikey):
            raise _IotAgentError(404, "not found")
        return copy.deepcopy(state.iota_devices[device_id])

    def update_device_attributes(url, headers, device_id, attributes):
        state.log.append(("iota", "update", device_id))
        state.iota_attrs.append((device_id, attributes))
        state.iota_updates += 1
        if device_id in state.iota_devices and not (
                state.fail.get("iota_update") or device_id in state.iota_update_fail_for):
            state.iota_devices[device_id]["attributes"] = copy.deepcopy(attributes)
        if state.fail.get("iota_update") or device_id in state.iota_update_fail_for:
            raise _IotAgentError(500, "boom")
        if state.after_update:
            state.after_update(state.iota_updates)

    return SimpleNamespace(
        IotAgentError=_IotAgentError,
        get_or_create_service_group=lambda *a, **kw: apikey,
        build_iota_attributes=lambda ms: [
            {"object_id": m.get("incomingKey") or m["type"], "name": m["sdmAttribute"]}
            for m in ms],
        device_settings=device_settings,
        provision_device=provision_device, delete_device=delete_device, get_device=get_device,
        update_device_attributes=update_device_attributes)


# ---------------------------------------------------------------------------
# Orion + wiring
# ---------------------------------------------------------------------------
import importlib.util  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
from functools import wraps  # noqa: E402
from unittest.mock import patch  # noqa: E402

import requests as _real_requests  # noqa: E402

os.environ.setdefault("POSTGRES_URL", "postgresql://test:test@localhost:5432/test")
os.environ.setdefault("ORION_URL", "http://orion:1026")
os.environ.setdefault("INTERNAL_SERVICE_SECRET", "test-secret")

_test_dir = os.path.dirname(os.path.abspath(__file__))
_svc_dir = os.path.normpath(os.path.join(_test_dir, ".."))
_services_dir = os.path.normpath(os.path.join(_svc_dir, ".."))
for _p in (_svc_dir, _services_dir, os.path.join(_services_dir, "common")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _require_auth(f=None, **kwargs):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kw):
            return func(*args, **kw)

        return wrapper

    return decorator(f) if f else decorator


_common_mock = MagicMock()
_common_mock.require_auth = _require_auth
_common_mock.inject_fiware_headers = lambda h, t=None, **kw: dict(h)
_common_mock.internal_error = lambda *a, **kw: ({"error": "internal"}, 500)
# Every common.* module the blueprints import at module level must exist when this file
# is the first to load them (a MagicMock `common` is not a package).
from tests.real_common import seed_real_common  # noqa: E402

seed_real_common()
for _mod in ("common", "common.auth_middleware", "common.api_errors", "common.ngsi_headers",
             "common.ngsi_payload_guard", "common.tenant_utils", "common.config_manager",
             "common.tier_quotas", "common.iot_agent", "common.mqtt_dynsec",
             "common.mqtt_endpoint"):
    sys.modules.setdefault(_mod, _common_mock if _mod in (
        "common", "common.auth_middleware", "common.api_errors", "common.ngsi_headers")
        else MagicMock())

_spec = importlib.util.spec_from_file_location(
    "_real_mqtt_endpoint", os.path.join(_services_dir, "common", "mqtt_endpoint.py"))
real_mqtt_endpoint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(real_mqtt_endpoint)

TENANT = "tenant-a"
PARCEL = "urn:ngsi-ld:AgriParcel:p1"


def _resp(status=200, body=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body if body is not None else []
    r.text = ""
    r.headers = {}
    return r


def _as_orion_returns(entity):
    """A one-element array is read back as its bare element."""
    out = copy.deepcopy(entity)
    for attr in out.values():
        if isinstance(attr, dict):
            for member in ("value", "object"):
                if isinstance(attr.get(member), list) and len(attr[member]) == 1:
                    attr[member] = attr[member][0]
    return out


class FakeOrion:
    """Just enough of Orion-LD, logging every write.

    `DeviceModel` entities live apart from `entities`, so a test can still compare
    everything else the request wrote.
    """

    def __init__(self, state):
        self.state = state
        self.entities = {}
        self.device_models = {}
        self.exceptions = _real_requests.exceptions
        self.posted_urls = []
        self.attr_posts = []

    def _find(self, eid):
        return self.entities.get(eid) or self.device_models.get(eid)

    def get(self, url, **kw):
        m = re.search(r"[?&]id=([^&]+)", url)
        if m:
            found = [self.entities[i] for i in m.group(1).split(",") if i in self.entities]
            attrs = re.search(r"[?&]attrs=([^&]+)", url)
            if attrs:
                kept = {"id", "type", *attrs.group(1).split(",")}
                found = [{k: v for k, v in e.items() if k in kept} for e in found]
            return _resp(200, found)
        m = re.search(r"/entities/([^?]+)$", url)
        if m:
            fail = self.state.fail.get("orion_read")
            if isinstance(fail, dict) and m.group(1) in fail:
                if isinstance(fail[m.group(1)], Exception):
                    raise fail[m.group(1)]
                return _resp(fail[m.group(1)])
            if fail == m.group(1):
                return _resp(500)
            found = self._find(m.group(1))
            return _resp(200, _as_orion_returns(found)) if found else _resp(404, {})
        return _resp(200, [])

    def post(self, url, **kw):
        if url.endswith("/attrs"):
            return self._append(url.rsplit("/entities/", 1)[-1][:-len("/attrs")], kw.get("json"))
        self.posted_urls.append(url)
        if "/ngsi-ld/v1/entities" not in url:
            return _resp(500)
        self.state.log.append(("orion", "post"))
        if self.state.fail.get("orion_post"):
            return _resp(500)
        ent = kw.get("json")
        self.entities[ent["id"]] = ent
        return _resp(201)

    def _append(self, eid, attrs):
        self.state.log.append(("orion", "attrs", eid))
        self.attr_posts.append((eid, copy.deepcopy(attrs)))
        fail = self.state.fail.get("orion_attrs")
        if isinstance(fail, Exception):
            raise fail
        if fail:
            return _resp(fail)
        entity = self._find(eid)
        if entity is None:
            return _resp(404)
        entity.update(copy.deepcopy(attrs))
        return _resp(204)

    def delete(self, url, **kw):
        eid = url.rsplit("/entities/", 1)[-1]
        if "/attrs/" in eid:
            eid, attr = eid.split("/attrs/")
            self.state.log.append(("orion", "delete_attr", eid, attr))
            fail = self.state.fail.get("orion_attr_delete")
            if isinstance(fail, Exception):
                raise fail
            if fail:
                return _resp(fail)
            return _resp(204 if (self._find(eid) or {}).pop(attr, None) else 404)
        self.state.log.append(("orion", "delete", eid))
        if self.state.fail.get("orion_delete"):
            return _resp(500)
        return _resp(204 if self.entities.pop(eid, None) else 404)

    def patch(self, url, **kw):
        self.state.log.append(("orion", "patch"))
        if self.state.fail.get("orion_patch"):
            return _resp(500)
        entity = self._find(url.rsplit("/entities/", 1)[-1][:-len("/attrs")])
        if entity is None:
            return _resp(404)
        # PATCH /attrs updates what exists; a missing attribute is a partial answer.
        known = {k: v for k, v in kw["json"].items() if k in entity}
        entity.update(copy.deepcopy(known))
        return _resp(204 if len(known) == len(kw["json"]) else 207)


def fake_sync_orion_client(state, orion):
    """Class-shaped stand-in for the SDK's SyncOrionClient: the batch upsert only."""

    class _Client:
        def __init__(self, tenant_id, base_url=None, context_url=None):
            orion.client_args = (tenant_id, base_url, context_url)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def upsert_entities_batch(self, entities):
            for entity in entities:
                state.log.append(("orion", "upsert", entity["id"]))
            fail = state.fail.get("upsert")
            if isinstance(fail, Exception):
                raise fail
            if fail:  # what the SDK answers for a 207: it does not raise
                return {"upserted": 0, "errors": fail, "entity_ids": []}
            for entity in entities:
                orion.device_models.setdefault(entity["id"], {}).update(copy.deepcopy(entity))
            return {"upserted": len(entities), "errors": [],
                    "entity_ids": [e["id"] for e in entities]}

    return _Client


def _fiware_headers(headers, **kw):
    """`device_models` sends nothing without a Link; test_device_models_headers.py has the real ones."""
    return {**headers, "Link": "<http://context.test>"}


@contextmanager
def wired(state, monkeypatch=None, host="mqtt.example.org", port="8883"):
    """Patch every collaborator of dataloggers.py, device_models.py and blueprints/sensors.py."""
    import dataloggers
    import blueprints.sensors as sensors
    import device_models

    orion = FakeOrion(state)
    db = fake_db(state)
    dyn = fake_dynsec(state)
    iota = fake_iota(state)
    env = {"MQTT_EXTERNAL_HOST": host, "MQTT_EXTERNAL_PORT": port, "IOT_AGENT_URL": "http://iota:4041"}

    def bridge(tenants=None):
        state.log.append(("bridge", tuple(tenants or ())))
        if state.fail.get("bridge"):
            raise RuntimeError("bridge down")
        if state.fail.get("bridge_errors"):
            return {"created": 0, "skipped": 0, "errors": [{"tenant": "t", "error": "orion 500"}]}
        return {"created": 1, "skipped": 0, "errors": []}

    import blueprints.notifications as notifications
    import deployments
    import link_confirm  # its device deletion writes in one transaction of its own
    import notification_handler
    import registration_subscriptions

    def registration(tenant):
        state.log.append(("registration", (tenant,)))
        if state.fail.get("registration"):
            raise RuntimeError("broker down")
        if state.fail.get("registration_missing"):
            raise registration_subscriptions.RegistrationSubscriptionMissing("not in place")

    def sensor_row(tenant, entities, connect=None):
        state.log.append(("sensor_row", tenant, tuple(e.get("id") for e in entities)))
        state.row_connect = connect
        if state.fail.get("sensor_row"):
            raise RuntimeError("database down")
        return 0 if state.fail.get("sensor_row_zero") else len(entities)

    def open_deployment(tenant, urn, spec, valid_from, actor, reason, first=False):
        # No database here: just the row the real function would return.
        state.deployments[urn] = {
            "id": "dep-1", "device_urn": urn, "valid_from": valid_from, "valid_to": None,
            "observesFeature": spec.observes_feature,
            "observationContext": spec.observation_context,
            "channelOverrides": spec.channel_overrides, "mobility": spec.mobility,
            "location": None}
        return state.deployments[urn]

    def current_by_device(tenant, urns):
        return {u: state.deployments[u] for u in urns if u in state.deployments}

    with patch.dict(os.environ, env), \
         patch.object(dataloggers, "_columns_exist", False), \
         patch.object(dataloggers, "get_db_connection_with_tenant", db), \
         patch.object(dataloggers, "mqtt_dynsec", dyn), \
         patch.object(dataloggers, "iot_agent", iota), \
         patch.object(dataloggers, "mqtt_endpoint", real_mqtt_endpoint), \
         patch.object(dataloggers, "requests", orion), \
         patch.object(sensors, "get_db_connection_with_tenant", db), \
         patch.object(sensors, "requests", orion), \
         patch.object(device_models, "requests", orion), \
         patch.object(device_models, "inject_fiware_headers", _fiware_headers), \
         patch.object(device_models, "SyncOrionClient", fake_sync_orion_client(state, orion)), \
         patch.object(sensors, "mqtt", MagicMock()), \
         patch.object(sensors, "_tenant", lambda: TENANT), \
         patch.object(deployments, "open_deployment", open_deployment), \
         patch.object(deployments, "current_by_device", current_by_device), \
         patch.object(deployments, "delete_deployment", lambda tenant, dep_id: None), \
         patch.object(deployments, "close_open_deployment", lambda tenant, urn, actor, reason: None), \
         patch.object(deployments, "list_deployments", lambda tenant, urn: []), \
         ExitStack() as more:
        # A second stack: Python caps statically nested blocks at 20.
        more.enter_context(patch.object(notifications, "ensure_device_measurement_subscriptions", bridge))
        more.enter_context(patch.object(deployments, "close_open_on", lambda cur, tenant, urn, actor, reason: None))
        more.enter_context(patch.object(link_confirm, "get_db_connection_with_tenant", db))
        more.enter_context(patch.object(registration_subscriptions, "ensure_device_registration", registration))
        more.enter_context(patch.object(notification_handler, "_handle_agrisensor", sensor_row))
        yield SimpleNamespace(orion=orion, dynsec=dyn, iota=iota, state=state)


def client(roles=("TenantAdmin",)):
    from flask import Flask, g
    import blueprints.sensors as sensors

    app = Flask(__name__)

    # Which `require_auth` stub decorated the views depends on which test module
    # imported first (some overwrite g.tenant), so `wired` pins sensors._tenant too.
    @app.before_request
    def _seed_identity():
        g.tenant = TENANT
        g.current_user = {"tenant_id": TENANT, "user_id": "u1"}
        g.roles = list(roles)

    app.register_blueprint(sensors.sensors_bp)
    return app.test_client()


AUTH = {"Authorization": "Bearer test-token"}


def seed_datalogger(state, status="active", dl_id="11111111-1111-1111-1111-111111111111",
                    tenant=TENANT, username="dl_aaaaaaaaaaaaaaaa", name="Logger"):
    state.dataloggers[dl_id] = dict(id=dl_id, tenant_id=tenant, name=name, kind="datak",
                                    mqtt_username=username, status=status, created_at=None,
                                    credentials_rotated_at=None, revoked_at=None)
    return dl_id


def seed_device(state, dl_id, external_id, tenant=TENANT, dm_writer="em", dm_shape=None):
    urn = f"urn:ngsi-ld:Device:{tenant}:{external_id}"
    state.devices.append(dict(datalogger_id=dl_id, tenant_id=tenant, device_urn=urn,
                              external_id=external_id, dm_writer=dm_writer, dm_shape=dm_shape))
    return urn


def seed_agent_device(state, external_id, urn):
    """The IoT Agent device a registration leaves for `urn` (agent id = externalId)."""
    state.iota_devices[external_id] = {"device_id": external_id, "entity_name": urn,
                                       "entity_type": urn.split(":")[2], "apikey": "KEY123",
                                       "attributes": []}


PROFILE = {"id": 1, "sdm_entity_type": "Device", "sdm_device_category": None,
           "mapping": {"measurements": [
               {"type": "t", "incomingKey": "r1", "sdmAttribute": "airTemperature", "unit": "°C"},
               {"type": "hum", "sdmAttribute": "relativeHumidity", "unit": "%"}]}}


def post_json(c, path, body=None):
    import json as _json
    return c.post(path, content_type="application/json", headers=AUTH, data=_json.dumps(body or {}))
