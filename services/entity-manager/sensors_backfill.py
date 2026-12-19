"""Backfill of the sensors rows of registered Devices that have none.

    python -m sensors_backfill --tenant T [--apply]

A Device registered while its tenant had no Device registration subscription never reached the
sensors table. Each such Device, read from the broker, is written with the function `/notify`
uses, so the row is the one a notification would have written. Rows already there are left alone;
Devices that are not registered ones (no profile, another id) are ignored. Dry run unless
`--apply`; safe to run again.

Run it in a one-off pod with the entity-manager image and environment, never inside the serving
pod. stdout carries one JSON summary, logs go to stderr. Exit codes: 0 ok; 1 the run could not be
done or, with `--apply`, a row was not written; 2 bad arguments.
"""
import argparse
import json
import logging
import sys
from typing import Optional

import device_models
import notification_handler
from device_official_backfill import _tenant_argument

logger = logging.getLogger('sensors_backfill')

OUTCOMES = ('planned', 'present', 'ignored', 'written', 'failed')


def existing_external_ids(tenant: str) -> set:
    """External ids with a sensors row in this tenant; raises when they cannot be read."""
    conn = notification_handler._get_conn()
    try:
        notification_handler._set_tenant_context(conn, tenant)
        with conn.cursor() as cur:
            # Row-level security reads an unapplied context as "no rows", which is never an answer.
            cur.execute("SELECT current_setting('app.current_tenant', true)")
            if cur.fetchone()[0] != tenant:
                raise RuntimeError("tenant context not applied, the sensors rows cannot be read")
            cur.execute("SELECT external_id FROM sensors WHERE tenant_id = %s", (tenant,))
            return {row[0] for row in cur.fetchall()}
    finally:
        conn.rollback()
        conn.close()


def run(tenant: str, apply: bool = False) -> tuple:
    """(summary, exit code) of one tenant's backfill."""
    summary = {'tenant': tenant, 'apply': apply, 'counts': dict.fromkeys(OUTCOMES, 0),
               'devices': {'planned': [], 'written': [], 'failed': []}}
    try:
        devices = device_models.list_entities(tenant, 'Device')
    except Exception as exc:
        logger.error("backfill stopped: reason=broker_read tenant=%s error=%s", tenant, type(exc).__name__)
        summary['error'] = {'code': 'broker_read'}
        return summary, 1
    try:
        present = existing_external_ids(tenant)
    except Exception as exc:
        logger.error("backfill stopped: reason=rows_read tenant=%s error=%s", tenant, type(exc).__name__)
        summary['error'] = {'code': 'rows_read'}
        return summary, 1

    for entity in sorted(devices, key=lambda e: e.get('id', '')):
        urn = entity.get('id')
        sensor = notification_handler._registered_device(tenant, entity)
        if sensor is None:
            outcome = 'ignored'
        elif sensor['external_id'] in present:
            outcome = 'present'
        elif not apply:
            outcome = 'planned'
        elif notification_handler._handle_agrisensor(tenant, [entity]) == 1:
            outcome = 'written'
        else:
            outcome = 'failed'
            logger.error("sensor row not written: tenant=%s device=%s", tenant, urn)
        summary['counts'][outcome] += 1
        if outcome in summary['devices']:
            summary['devices'][outcome].append(urn)
    logger.info("backfill done: tenant=%s apply=%s counts=%s", tenant, apply, summary['counts'])
    return summary, 1 if summary['counts']['failed'] else 0


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog='sensors_backfill',
                                     description='Write the missing sensors rows of registered Devices.')
    parser.add_argument('--tenant', required=True, type=_tenant_argument)
    parser.add_argument('--apply', action='store_true', help='write; without it, a dry run')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format='%(asctime)s %(levelname)s %(name)s %(message)s')
    summary, code = run(args.tenant, apply=args.apply)
    print(json.dumps(summary, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
