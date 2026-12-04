"""Transactional event processing and durable projections."""
import json
from pathlib import Path
import sqlite3
from contextlib import contextmanager

from . import bed, deck, shape
from .protocol import encode, request, require

SCHEMA = '''
CREATE TABLE IF NOT EXISTS scenes (
    scene TEXT PRIMARY KEY, version INTEGER NOT NULL, config TEXT NOT NULL, state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    scene TEXT REFERENCES scenes, event TEXT NOT NULL, version INTEGER NOT NULL,
    command TEXT NOT NULL, request TEXT NOT NULL, receipt TEXT NOT NULL,
    PRIMARY KEY(scene,event), UNIQUE(scene,version)
);
CREATE TABLE IF NOT EXISTS reels (
    scene TEXT PRIMARY KEY REFERENCES scenes, remaining INTEGER NOT NULL CHECK(remaining>=0)
);
CREATE TABLE IF NOT EXISTS cable_entries (
    scene TEXT, event TEXT, data TEXT NOT NULL, PRIMARY KEY(scene,event),
    FOREIGN KEY(scene,event) REFERENCES events DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE IF NOT EXISTS candidates (
    scene TEXT, event TEXT, t INTEGER, data TEXT NOT NULL, PRIMARY KEY(scene,event,t),
    FOREIGN KEY(scene,event) REFERENCES events DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE IF NOT EXISTS spans (
    scene TEXT, event TEXT, i INTEGER, data TEXT NOT NULL, PRIMARY KEY(scene,event,i),
    FOREIGN KEY(scene,event) REFERENCES events DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE IF NOT EXISTS cells (
    scene TEXT REFERENCES scenes, i INTEGER, data TEXT NOT NULL, PRIMARY KEY(scene,i)
);
CREATE TABLE IF NOT EXISTS soil_entries (
    scene TEXT, event TEXT, i INTEGER, data TEXT NOT NULL, PRIMARY KEY(scene,event),
    FOREIGN KEY(scene,event) REFERENCES events DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(scene,i) REFERENCES cells
);
'''
HANDLERS = {'deck advance': deck.advance, 'deck recover': deck.recover,
            'deck hold': deck.hold, 'deck resume': deck.resume, 'shape survey': shape.survey,
            'bed cut': bed.cut, 'bed fill': bed.fill, 'bed scour': bed.scour}
TABLES = {'scenes': 'scene', 'events': 'version', 'reels': 'scene',
          'candidates': 'event,t', 'spans': 'event,i', 'cells': 'i',
          'cable_entries': 'event', 'soil_entries': 'event'}


class Transaction:
    def __init__(self, db, scene, event, config, state):
        self.db, self.scene, self.event = db, scene, event
        self.config, self.state = config, state

    def insert(self, table, **columns):
        values = dict(scene=self.scene, event=self.event, **columns)
        placeholders = ','.join('?' for _ in values)
        self.db.execute(f'INSERT INTO {table} ({",".join(values)}) VALUES ({placeholders})',
                        [encode(v) if isinstance(v, dict) else v for v in values.values()])

    def geometry_rows(self, table, event, key):
        return [json.loads(row['data']) for row in self.db.execute(
            f'SELECT data FROM {table} WHERE scene=? AND event=? ORDER BY {key}', (self.scene, event))]

    def span(self, i):
        row = self.db.execute('SELECT data FROM spans WHERE scene=? AND event=? AND i=?',
                              (self.scene, self.state['geometry_event'], i)).fetchone()
        return json.loads(row['data']) if row else None

    def protected(self):
        return [row['i'] for row in self.db.execute('SELECT i FROM cells WHERE scene=?', (self.scene,))]

    def reel(self):
        return self.db.execute('SELECT remaining FROM reels WHERE scene=?', (self.scene,)).fetchone()

    def move_reel(self, delta, before, geometry):
        after = before-delta
        self.db.execute('UPDATE reels SET remaining=? WHERE scene=?', (after, self.scene))
        self.insert('cable_entries', data=dict(delta=delta, before=before, after=after,
                                               geometry_event=geometry))

    def cell(self, i):
        row = self.db.execute('SELECT data FROM cells WHERE scene=? AND i=?', (self.scene, i)).fetchone()
        return json.loads(row['data']) if row else None

    def save_soil(self, i, before, after, amount):
        self.db.execute('INSERT INTO cells VALUES (?,?,?) ON CONFLICT(scene,i) DO UPDATE SET data=excluded.data',
                        (self.scene, i, encode(after)))
        self.insert('soil_entries', i=i, data=dict(before=before, after=after, amount=amount,
                                                   geometry_event=self.state['geometry_event']))


class Store:
    def __init__(self, path, readonly=False):
        if readonly:
            path = Path(path).resolve().as_uri() + '?mode=ro'
        self.db = sqlite3.connect(path, isolation_level=None, uri=readonly)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    def init(self):
        self.db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA + 'COMMIT;')

    @contextmanager
    def transaction(self, write=False):
        self.db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def apply(self, command, req, before_commit=None):
        request(command, req)
        scene, event, expected = (req[k] for k in ('scene', 'event', 'version'))
        canonical = encode(req)
        with self.transaction(write=True):
            previous = self.db.execute('SELECT command, request, receipt FROM events WHERE scene=? AND event=?',
                                       (scene, event)).fetchone()
            if previous:
                if (previous['command'], previous['request']) != (command, canonical):
                    return 2, {'reason': 'EVENT_CONFLICT', 'scene': scene, 'event': event}
                receipt = json.loads(previous['receipt'])
                return int(receipt['reason'] != 'OK'), receipt
            row = self.db.execute('SELECT * FROM scenes WHERE scene=?', (scene,)).fetchone()
            version = row['version'] if row else 0
            if expected != version:
                return 2, {'reason': 'STALE_VERSION', 'scene': scene, 'event': event, 'version': version}
            if row is None and command != 'seed':
                return 2, {'reason': 'UNKNOWN_SCENE', 'scene': scene, 'event': event}
            if command == 'seed':
                config, state = req['config'], {'status': 'UNINITIALIZED', 'generation': 0}
                self.db.execute('INSERT INTO scenes VALUES (?,?,?,?)', (scene, 0, encode(config), encode(state)))
            else:
                config, state = json.loads(row['config']), json.loads(row['state'])
            tx = Transaction(self.db, scene, event, config, state)
            if command == 'seed':
                reason, details = self.seed(tx)
            else:
                subsystem = command.split()[0]
                if config['mode'] not in ('joint', subsystem):
                    reason, details = 'WRONG_BENCH', {}
                elif state['status'] == 'UNINITIALIZED':
                    reason, details = 'UNINITIALIZED', {}
                else:
                    reason, details = HANDLERS[command](tx, req)
            reel = tx.reel()
            receipt = {'scene': scene, 'event': event, 'version': version+1, 'reason': reason,
                       'state': state, 'remaining': reel['remaining'] if reel else None, **details}
            self.db.execute('UPDATE scenes SET version=?,state=? WHERE scene=?',
                            (version+1, encode(state), scene))
            self.db.execute('INSERT INTO events VALUES (?,?,?,?,?,?)',
                            (scene, event, version+1, command, canonical, encode(receipt)))
            if before_commit is not None:
                before_commit()
            return int(reason != 'OK'), receipt

    def seed(self, tx):
        c = tx.config
        report = shape.solve(tx, c['s'], c['H'], c['L'])
        reason = shape.limits(c, report)
        if reason == 'OK':
            deck.commit_geometry(tx, report)
            tx.state['status'] = 'RUNNING'
            self.db.execute('INSERT INTO reels VALUES (?,?)', (tx.scene, c['M']))
            tx.move_reel(c['L'], c['M'], tx.event)
        return reason, {'report': report}

    def rows(self, table, scene):
        return [dict(row) for row in self.db.execute(
            f'SELECT * FROM {table} WHERE scene=? ORDER BY {TABLES[table]}', (scene,))]

    def show(self, scene):
        with self.transaction():
            data = {table: self.rows(table, scene) for table in TABLES}
            require(bool(data['scenes']), 'UNKNOWN_SCENE')
            for rows in data.values():
                for row in rows:
                    for key in ('data', 'config', 'state', 'request', 'receipt'):
                        if key in row:
                            row[key] = json.loads(row[key])
            state = data['scenes'][0]['state']
            geometry = state.get('geometry_event')
            data['current_spans'] = [row for row in data['spans'] if row['event'] == geometry]
            data['current_geometry'] = next((row['receipt']['report'] for row in data['events']
                                             if row['event'] == geometry), None)
            return data
