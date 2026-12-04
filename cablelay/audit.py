"""Rebuild a scene from its frozen configuration and event requests."""
import json

from .protocol import ProtocolError, require
from .store import Store, TABLES


def difference(table, row=None, **details):
    identity = {key: row[key] for key in ('scene', 'event', 'version', 'i', 't') if row and key in row}
    return 2, {'reason': 'AUDIT_DIFFERENCE', 'table': table, **identity, **details}


def audit(source, scene):
    with source.transaction(), Store(':memory:') as replay:
        saved = {table: source.rows(table, scene) for table in TABLES}
        require(bool(saved['scenes']), 'UNKNOWN_SCENE')
        replay.init()
        for row in saved['events']:
            try:
                req = json.loads(row['request'])
                if row['command'] == 'seed' and req['config'] != json.loads(saved['scenes'][0]['config']):
                    return difference('scenes', saved['scenes'][0], field='config', event=row['event'])
                code, receipt = replay.apply(row['command'], req)
                if code > 1 or receipt != json.loads(row['receipt']):
                    return difference('events', row, field='receipt', recomputed=receipt)
            except (ProtocolError, KeyError, TypeError, ValueError) as exc:
                return difference('events', row, field='request', detail=str(exc))
        for table in ('events', 'cable_entries', 'soil_entries', 'candidates', 'spans', 'reels', 'cells', 'scenes'):
            actual, expected = saved[table], replay.rows(table, scene)
            for index in range(max(len(actual), len(expected))):
                a = actual[index] if index < len(actual) else None
                b = expected[index] if index < len(expected) else None
                if a != b:
                    return difference(table, a or b, stored=a, recomputed=b)
        return 0, {'reason': 'OK', 'scene': scene, 'events_verified': len(saved['events'])}
