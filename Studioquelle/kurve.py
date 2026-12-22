"""Volume curves. A curve runs once over a note or an audio clip, from its start to its end.

A curve is a tuple of (x, y) points with whole numbers from 0 to 100. x is the time
within it, y the volume. An empty tuple is the straight line at full volume.
Webseite/js/kurve.js computes the same.
"""
from functools import lru_cache

import numpy as np

MAX_POINTS = 12
STRAIGHT = ((0,100),(100,100))
PRESETS = {
    "Gerade": (),
    "Lauter": ((0,0),(100,100)),
    "Leiser": ((0,100),(100,0)),
    "Bogen": ((0,0),(50,100),(100,0)),
    "Welle": ((0,100),(25,30),(50,100),(75,30),(100,100)),
    "Pumpen": ((0,10),(40,100),(100,100)),
}


def checked(points):
    """The curve as a tuple. Raises ValueError for anything that is not a curve."""
    if not isinstance(points,(tuple,list)):
        raise ValueError("Ungültige Lautstärkekurve.")
    curve = tuple(tuple(p) if isinstance(p,(tuple,list)) else () for p in points)
    if not curve:
        return ()
    if (not 2 <= len(curve) <= MAX_POINTS
            or any(len(p) != 2 or any(type(v) is not int or not 0 <= v <= 100 for v in p) for p in curve)
            or curve[0][0] != 0 or curve[-1][0] != 100
            or any(a[0] >= b[0] for a,b in zip(curve,curve[1:]))):
        raise ValueError("Ungültige Lautstärkekurve.")
    return () if all(y == 100 for _,y in curve) else curve


def values(curve, at):
    """Smooth heights from 0 to 100 through all points, without overshooting them."""
    x, y = np.array(curve or STRAIGHT,float).T
    width = np.diff(x)
    slope = np.diff(y)/width
    tangent = np.concatenate((slope[:1],np.zeros(len(x)-2),slope[-1:]))
    for k in range(1,len(x)-1):
        if slope[k-1]*slope[k] > 0:
            a, b = 2*width[k]+width[k-1], width[k]+2*width[k-1]
            tangent[k] = (a+b)/(a/slope[k-1]+b/slope[k])
    at = np.clip(np.asarray(at,float),0,100)
    k = np.clip(np.searchsorted(x,at,"right")-1,0,len(x)-2)
    h, t = width[k], (at-x[k])/width[k]
    return ((1+2*t)*(1-t)**2*y[k] + t*(1-t)**2*h*tangent[k]
            + t*t*(3-2*t)*y[k+1] + t*t*(t-1)*h*tangent[k+1])


@lru_cache(maxsize=64)
def gains(curve):
    """257 gain steps from start to end. Squared, so an even line sounds evenly louder."""
    return np.clip(values(curve,np.linspace(0,100,257))/100,0,1)**2


def envelope(curve, hold, frames):
    """Gain for every sample. The release keeps the volume of the last point."""
    steps, hold = gains(curve), max(1,hold)
    if frames < 100_000:
        return np.interp(np.arange(frames),np.linspace(0,hold,257),steps).astype(np.float32)
    # Straight pieces between the steps, several times faster for whole songs.
    out = np.full(frames,steps[-1],np.float32)
    ramp = np.arange(hold//256+2,dtype=np.float32)
    for k in range(256):
        lo, hi = -(-k*hold//256), min(frames,-(-(k+1)*hold//256))
        if lo >= hi:
            break
        slope = (steps[k+1]-steps[k])*256/hold
        out[lo:hi] = ramp[:hi-lo]*np.float32(slope)+np.float32(steps[k]+(lo-k*hold/256)*slope)
    return out


def level(curve, at):
    """Gain at positions from 0 to 1, for drawing."""
    return np.interp(at,np.linspace(0,1,257),gains(curve))


def section(curve, first, last):
    """The part of a curve between two positions from 0 to 1, for a cut note or clip."""
    if not curve or (first <= 0 and last >= 1):
        return curve
    start, end = (int(round(float(v))) for v in values(curve,(100*first,100*last)))
    inside = {}
    for x, y in curve:
        place = int(round((x/100-first)/(last-first)*100))
        if 0 < place < 100:
            inside[place] = y
    return checked(((0,start),*sorted(inside.items()),(100,end)))
