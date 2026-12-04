"""Reel transfers and vessel state transitions."""
from . import shape


def stop(tx):
    tx.state['status'] = 'HOLD'
    tx.state['generation'] += 1


def hold(tx, req):
    if tx.state['status'] != 'RUNNING':
        return 'INVALID_STATE', {}
    stop(tx)
    return 'OK', {}


def geometry_check(tx, report, direction=0):
    reason = shape.limits(tx.config, report)
    if reason != 'OK':
        return reason
    touch = report['selected']['t']
    old = tx.state['t']
    if (direction < 0 and touch > old) or (direction > 0 and touch < old):
        return 'TOUCH_DIRECTION'
    if any(i < touch for i in tx.protected()):
        return 'PROTECTED_CELL'
    return 'OK'


def resume(tx, req):
    st = tx.state
    if st['status'] != 'HOLD':
        return 'INVALID_STATE', {}
    if req['generation'] != st['generation']:
        return 'STALE_GENERATION', {}
    report = shape.solve(tx, st['s'], st['H'], st['L'])
    reason = geometry_check(tx, report)
    if reason == 'OK':
        st['status'] = 'RUNNING'
    return reason, {'report': report}


def commit_geometry(tx, report):
    selected = report['selected']
    tx.state.update({key: report[key] for key in ('s', 'H', 'L', 'geometry_event')})
    tx.state.update(t=selected['t'], T=selected['T'])


def transfer(tx, req, recover):
    st = tx.state
    if st['status'] != ('HOLD' if recover else 'RUNNING'):
        return 'INVALID_STATE', {}
    if recover and req['generation'] != st['generation']:
        return 'STALE_GENERATION', {}
    s, H, q = (req[key] for key in ('s', 'H', 'q'))
    direction = 1 if recover else -1
    if not 0 <= s < tx.config['N'] or s not in (st['s'], st['s']+direction):
        return 'INVALID_MOVE', {}
    if q < int(recover):
        return 'INVALID_QUANTITY', {}
    reel = tx.reel()
    if q > (st['L'] if recover else reel['remaining']):
        return 'CABLE_SHORTAGE', {}
    delta = -q if recover else q
    report = shape.solve(tx, s, H, st['L']+delta)
    reason = geometry_check(tx, report, direction)
    if reason == 'OK':
        commit_geometry(tx, report)
        tx.move_reel(delta, reel['remaining'], report['geometry_event'])
    elif not recover and reason in ('NO_TOUCH', 'TENSION_LIMIT', 'SLACK_LIMIT', 'BEND_LIMIT'):
        stop(tx)
    return reason, {'report': report}


def advance(tx, req):
    return transfer(tx, req, False)


def recover(tx, req):
    return transfer(tx, req, True)
