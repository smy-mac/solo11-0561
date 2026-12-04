"""Exact discrete geometry, candidate selection, and support projections."""
from fractions import Fraction
from math import isqrt

from .protocol import require


def ceil_root(value):
    p, q = value.numerator, value.denominator
    u = isqrt(p // q)
    return u + (u*u*q < p)


def candidates(c, s, H, L):
    z, m, a = c['z'], c['m'], c['a']
    for t in range(s+1, min(s+c['J'], c['N'])+1):
        n = t-s
        y = [z[t] + (H-z[t])*Fraction(n-j, n)**2 for j in range(n+1)]
        candidate = {'t': t, 'suspended_y': list(map(str, y))}
        if H <= z[t]:
            yield candidate | {'reason': 'TOP_NOT_ABOVE_TOUCH'}
            continue
        penetration = [str(Fraction(i, 2)) for i in range(2*s, 2*t)
                       if (y[i//2-s] if i % 2 == 0 else
                           (y[i//2-s]+y[i//2-s+1])/2) <= (z[i//2] if i % 2 == 0 else m[i//2])]
        if penetration:
            yield candidate | {'reason': 'BED_INTERSECTION', 'intersection': penetration}
            continue
        y.extend(z[t+1:])
        segments = [ceil_root(a*a+(right-left)**2) for left, right in zip(y, y[1:])]
        G, A = sum(segments[:n]), sum(segments[n:])
        e = L-G-A
        S = max(0, e)
        curvature = [abs(left-2*mid+right) for left, mid, right in zip(y, y[1:], y[2:])]
        radii = [Fraction(a*a, v) if v else None for v in curvature]
        slack_radius = Fraction(a*a, S) if S else None
        finite = [v for v in [*radii, slack_radius] if v is not None]
        spans = []
        for i in range(t, c['N']):
            gap = Fraction(z[i]+z[i+1], 2)-m[i]
            spans.append({'i': i, 'gap': str(gap), 'unsupported': gap > c['gmax']})
        yield candidate | {'reason': 'OK', 'G': G, 'A': A, 'D': G+A, 'e': e, 'S': S,
                           'T': c['B']+c['w']*G+c['k']*max(0, -e), 'segments': segments,
                           'y': list(map(str, y)), 'radii': {str(i): str(v) if v is not None else 'INF'
                                                            for i, v in enumerate(radii, s+1)},
                           'slack_radius': str(slack_radius) if S else 'INF',
                           'R': str(min(finite)) if finite else 'INF', 'spans': spans}


def solve(tx, s, H, L):
    """Persist every surveyed candidate, then rank the stored legal candidates."""
    for candidate in candidates(tx.config, s, H, L):
        tx.insert('candidates', t=candidate['t'], data=candidate)
    rows = tx.geometry_rows('candidates', tx.event, 't')
    valid = [row for row in rows if row['reason'] == 'OK']
    selected = min(valid, key=lambda row: (abs(row['e']), row['t']), default=None)
    report = {'s': s, 'H': H, 'L': L, 'geometry_event': tx.event,
              'candidates': rows, 'selected': selected}
    if selected:
        for span in selected['spans']:
            tx.insert('spans', i=span['i'], data=span)
    return report


def limits(config, report):
    chosen = report['selected']
    if chosen is None:
        return 'NO_TOUCH'
    if chosen['T'] > config['Tmax']:
        return 'TENSION_LIMIT'
    if chosen['S'] > config['Smax']:
        return 'SLACK_LIMIT'
    if chosen['R'] != 'INF' and Fraction(chosen['R']) < config['Rmin']:
        return 'BEND_LIMIT'
    return 'OK'


def survey(tx, req):
    trial = tx.config['mode'] == 'shape'
    require(trial == ('s' in req), 'trial inputs required only on the shape bench')
    inputs = req if trial else tx.state
    if not (0 <= inputs['s'] < tx.config['N'] and 0 <= inputs['L'] <= tx.config['M']):
        return 'INVALID_TRIAL', {}
    report = solve(tx, inputs['s'], inputs['H'], inputs['L'])
    return limits(tx.config, report), {'report': report}
