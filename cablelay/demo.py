"""Repeatable offline fixtures through the production command dispatcher."""
from pathlib import Path
import sqlite3

from .audit import audit
from .protocol import load
from .store import Store

FIXTURES = Path(__file__).resolve().parent.parent / 'fixtures'


def interrupted():
    raise sqlite3.OperationalError('demo interruption before commit')


def run(path):
    results = []
    with Store(path) as store:
        store.init()
    for filename in sorted((FIXTURES / 'scenarios').glob('*.json')):
        fixture = load(filename)
        scene = fixture['scene']
        seed = load(FIXTURES / filename.name)
        steps = [('seed', {'config': seed['config']}, 'OK'), *fixture['steps']]
        for version, (command, params, expected) in enumerate(steps):
            event = f'{version+1:02d}'
            req = dict(scene=scene, event=event, version=version, **params)
            if scene == 'joint-recover' and command == 'deck recover':
                try:
                    with Store(path) as store:
                        store.apply(command, req, interrupted)
                except sqlite3.OperationalError as exc:
                    if str(exc) != 'demo interruption before commit':
                        raise
                    with Store(path, readonly=True) as store:
                        snapshot = store.show(scene)
                        rolled_back = (snapshot['scenes'][0]['version'] == version
                                       and snapshot['reels'][0]['remaining'] == 18
                                       and snapshot['scenes'][0]['state']['t'] == 2
                                       and all(row['event'] != event for row in snapshot['events']))
                        if not rolled_back:
                            return 2, {'reason': 'DEMO_DIFFERENCE', 'scene': scene, 'event': event}
                    results.append({'scene': scene, 'event': event, 'reason': 'ROLLED_BACK'})
            with Store(path) as store:
                code, receipt = store.apply(command, req)
            results.append(receipt)
            if code > 1 or receipt['reason'] != expected:
                return 2, {'reason': 'DEMO_DIFFERENCE', 'expected': expected, 'results': results}
        with Store(path, readonly=True) as store:
            code, receipt = audit(store, scene)
        results.append(receipt)
        if code:
            return code, {'reason': 'DEMO_DIFFERENCE', 'results': results}
    return 0, {'reason': 'OK', 'results': results}
