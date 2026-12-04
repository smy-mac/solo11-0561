"""Strict JSON and command schemas."""
import json
from pathlib import Path


class ProtocolError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ProtocolError(message)


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'))


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'duplicate key {key}')
        result[key] = value
    return result


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'),
                          object_pairs_hook=unique_object)
    except (UnicodeError, ValueError) as exc:
        raise ProtocolError(str(exc)) from exc


def fields(obj, names):
    require(isinstance(obj, dict) and set(obj) == set(names.split()),
            f'expected fields: {names}')


def integer(obj, key, low=None, high=None):
    value = obj[key]
    require(type(value) is int, f'{key} must be an integer')
    require((low is None or value >= low) and (high is None or value <= high),
            f'{key} out of range')


CONFIG = 'mode N a J z m s H L M B w k Tmax Smax Rmin gmax f Fmax dmax Ctarget'
COMMANDS = {
    'seed': 'config', 'deck advance': 's H q', 'deck hold': '',
    'deck resume': 'generation', 'deck recover': 'generation s H q',
    'shape survey': '', 'bed cut': 'i d', 'bed fill': 'i b', 'bed scour': 'i r',
}


def config(c):
    fields(c, CONFIG)
    require(c['mode'] in ('joint', 'deck', 'shape', 'bed'), 'invalid mode')
    for key, lo, hi in [('N', 2, 64), ('a', 1, 100), ('M', 1, 100000),
                        ('H', -1000, 1000)]:
        integer(c, key, lo, hi)
    integer(c, 'J', 1, min(16, c['N']))
    integer(c, 's', 0, c['N'] - 1)
    integer(c, 'L', 0, c['M'])
    for key in 'B w k Tmax Smax Rmin gmax Fmax dmax Ctarget'.split():
        integer(c, key, int(key in ('Tmax', 'Rmin', 'Fmax', 'dmax', 'Ctarget')), 100000)
    require(c['Ctarget'] <= c['dmax'], 'Ctarget exceeds dmax')
    for key, count, lo, hi in [('z', c['N'] + 1, -1000, 1000),
                               ('m', c['N'], -1000, 1000), ('f', c['N'], 0, 100000)]:
        values = c[key]
        require(type(values) is list and len(values) == count, f'invalid {key} length')
        require(all(type(v) is int and lo <= v <= hi for v in values), f'invalid {key}')
    require(all(2*m <= l+r for l, r, m in zip(c['z'], c['z'][1:], c['m'])),
            'midpoint above chord')


def request(command, obj):
    names = COMMANDS[command]
    if command == 'shape survey' and isinstance(obj, dict) and {'s', 'H', 'L'} & obj.keys():
        names = 's H L'
    fields(obj, f'scene event version {names}')
    for key in ('scene', 'event'):
        require(type(obj[key]) is str and bool(obj[key].strip()), f'invalid {key}')
    integer(obj, 'version', 0)
    if command == 'seed':
        require(obj['version'] == 0, 'seed version must be zero')
        config(obj['config'])
    for key in names.split():
        if key != 'config':
            integer(obj, key)
    if 'H' in obj:
        integer(obj, 'H', -1000, 1000)
