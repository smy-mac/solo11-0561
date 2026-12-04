"""Traction eligibility and per-cell soil transfers."""


def cut(tx, req):
    i, d = req['i'], req['d']
    if tx.state['status'] != 'RUNNING':
        return 'INVALID_STATE', {}
    if not 0 <= i < tx.config['N']:
        return 'INVALID_CELL', {}
    if not 1 <= d <= tx.config['dmax']:
        return 'INVALID_DEPTH', {}
    span = tx.span(i)
    if span is None:
        return 'NOT_GROUNDED', {}
    if span['unsupported']:
        return 'UNSUPPORTED_SPAN', {'span': span}
    if tx.cell(i) is not None:
        return 'ALREADY_CUT', {}
    F = tx.state['T'] + tx.config['f'][i]*d
    if F > tx.config['Fmax']:
        return 'TRACTION_LIMIT', {'F': F}
    after = dict(d=d, P=d, C=0, E=0, coverage='OPEN', ever_covered=False)
    tx.save_soil(i, None, after, d)
    return 'OK', {'F': F, 'cell': after}


def maintain(tx, req, erosion):
    i = req['i']
    if not 0 <= i < tx.config['N']:
        return 'INVALID_CELL', {}
    before = tx.cell(i)
    if before is None:
        return 'UNCUT', {}
    amount = req['r' if erosion else 'b']
    if amount <= 0:
        return 'INVALID_QUANTITY', {}
    after = before.copy()
    if erosion:
        amount = min(amount, before['C'])
        after['C'] -= amount
        after['E'] += amount
    else:
        if amount > min(before['P'], before['d']-before['C']):
            return 'FILL_LIMIT', {}
        after['P'] -= amount
        after['C'] += amount
    if after['C'] >= tx.config['Ctarget']:
        after.update(coverage='COVERED', ever_covered=True)
    else:
        after['coverage'] = 'REEXPOSED' if after['ever_covered'] else 'OPEN'
    tx.save_soil(i, before, after, amount)
    return 'OK', {'amount': amount, 'cell': after}


def fill(tx, req):
    return maintain(tx, req, False)


def scour(tx, req):
    return maintain(tx, req, True)
