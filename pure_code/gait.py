"""Distance-driven running in actor-local metres. Forward is negative Z."""
from math import cos, sin, pi, hypot, sqrt, ceil

SPEED = 3.04
STRIDE = 2.10
STANCE = .32
LEG = .46


def segment(rows, i):
    duration, tag = rows[i][:2]
    if tag == 'relay':
        return 0., 12.16
    if tag == 'sprint' and i+1 < len(rows) and rows[i+1][1] == 'load':
        return 0., 21.28 * duration / (duration + rows[i+1][0])
    if tag == 'load' and i and rows[i-1][1] == 'sprint':
        return 21.28 * rows[i-1][0] / (duration + rows[i-1][0]), 21.28
    return (12.16, 21.28) if tag == 'load' else (0., 12.16)


def path(rows, i, progress):
    start, end = segment(rows, i)
    return start + (end-start)*progress


def contacts(rows, i):
    duration, tag = rows[i][:2]
    start, end = segment(rows, i)
    for scale in ((1.,) if tag == 'relay' else (1., .93)):
        step = STRIDE * scale / 2
        for j in range(ceil(start/step), ceil(end/step)):
            yield duration*(j*step-start)/(end-start), j%2, scale


def body(distance):
    phase = distance / STRIDE
    hip = .906 - .029 * cos(4*pi*(phase-STANCE/2))
    return phase, hip


def foot(phase):
    u = phase % 1
    reach = STANCE * STRIDE / 2
    if u <= STANCE:
        return 0., STRIDE * u - reach, 0.
    a = (u-STANCE)/(1-STANCE)
    # Hermite swing matches the belt velocity at both contacts.
    arc = sin(pi*a)**2
    z = reach + STRIDE*(u-STANCE) - STRIDE*a*a*(3-2*a)
    lift = arc*(.231 + .086*sin(2*pi*a))
    pitch = arc*(-23 - 33*sin(2*pi*a))
    return lift, z, pitch


def knee(hip, lift, z):
    drop = hip - .106 - lift
    span = hypot(drop, z)
    bend = sqrt(max(0., LEG**2 - .25*span**2))
    return hip-.5*drop-z*bend/span, .5*z-drop*bend/span
