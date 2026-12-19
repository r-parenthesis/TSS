"""Predict the paths of sent attacks (kind 10 and 11) with formulas, without the simulator (2026-12-18).

Used during plans as a filter before the lookahead (simulator) (tss_perfect_play.PerfectPlayer AIM_PREFILTER).
Also has queued, which reads attacks before they appear (the queue of attacks to send) (tss_p2_agent.Agent ATT_QUEUE; see the end of the file).

Values in a 2P field object ($103400 + slot x $100), checked against 7 records:
  +$00 Y, +$02 X, +$0C vertical speed, +$0E horizontal speed, +$10 gravity (each frame: position += speed, vertical speed += gravity)
  +$40 movement stage, +$41 counts up while waiting (frames to launch = 2 x (11 - this) + 5)
  +$4A / +$4C target X / Y (set at launch)
  +$8C X where a type 2 starts slowing down (= target X - 4 x horizontal speed at launch; set at launch)
  +$8E gravity of a type 2 while dropping straight down (set at launch; mostly -12 or -22)
  +$A1 flight type (0 = parabola, 1 = straight line bouncing at the ceiling, 2 = vertical drop; known while waiting)
  +$A3 something like the attack's strength (known while waiting). Sets the width of the aim offset and the longer flight times
  +$A8 flight-time group (known while waiting)

Rules at launch:
  Flight time N: by default set by +$A8 (types 0 and 2: 0 -> 42, 1 -> 32 / type 1: 0 -> 52, 1 -> 42).
              When +$A3 is 6 or less it can be longer, so that attacks sent together land at the same time (shares in N_EXTRA_W)
  Target Y: the player's Y one frame before launch
  Target X: the player's X one frame before launch + a uniform random offset of +-(+$A3 x 4 dots). Never left of $9800
  Horizontal speed: (target X - launch X) / N (rounded toward 0; so are the divisions below)
  Type 0 (parabola): the vertical speed comes from a table of the launch height (para_vy). Gravity = 2 x (target Y - launch Y - vertical speed x N) / N^2
  Type 1 (straight line bouncing at the ceiling): vertical speed = ((CEIL - launch Y) + (CEIL - target Y)) / N, gravity 0, bounces at CEIL.
              When launched above the ceiling it goes straight to the target Y without bouncing (vertical speed = (target Y - launch Y) / N)
  Type 2 (vertical drop): vertical speed = 2 x ($A400 - launch Y) / (N - 4), gravity = -vertical speed / (N - 5).
              Within 4 x the horizontal speed of the target X, the gravity changes to +$8E and the horizontal speed drops by 1/8 each frame;
              after passing the target X it stops moving sideways and drops straight down
Only three things are random: the target X offset, the longer flight times, and the drop gravity of type 2.
"""
import struct
DOT = 128
NEAR = 20 * DOT        # closer than this counts as "about to hit" (center to center, the larger of X and Y)
CEIL = 0xAC00          # height where type 1 bounces
DROP_TOP = 0xA400      # type 2 rises to this height in N - 4 frames
FIELD_LEFT = 0x9800    # the target X is never left of this
AIM_STEP = 4 * DOT     # width of the aim offset: +-(+$A3 x 4 dots)

def w(b, a): return struct.unpack(">H", b[a:a + 2])[0]
def s(b, a): v = w(b, a); return v - 0x10000 if v & 0x8000 else v

def _trunc(a, b):
    """Division rounded toward 0"""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q

# ---------------------------------------------------------------- attacks in flight
def fly(y, x, vy, vx, g, n, ceil=CEIL):
    """Positions of a type 0 or 1 attack over n frames (from 1 frame ahead). An attack with gravity 0 bounces at ceil"""
    out = []
    for _ in range(n):
        y += vy; x += vx
        if g == 0 and vy > 0 and y >= ceil:
            vy = -vy
        else:
            vy += g
        out.append((x, y))
    return out

def fly_drop(y, x, vy, vx, g, n, tx, g2, st=1, vx0=None):
    """Positions of a type 2 attack (vertical drop) over n frames. st is the object's +$40 (stage):
      stage 1: within 4 x the horizontal speed of the target X, go to stage 2 (the gravity becomes g2 = +$8E)
      stage 2: the horizontal speed drops by (launch horizontal speed vx0 / 8) each frame; after passing the target X, go to stage 3
      stage 3: no sideways movement; drops straight down"""
    if vx0 is None: vx0 = vx
    dec = vx0 >> 3 if vx0 >= 0 else -((-vx0) >> 3)
    out = []
    for _ in range(n):
        x0 = x
        y += vy; x += vx
        if st == 2:
            if (vx > 0 and x0 < tx <= x) or (vx < 0 and x0 > tx >= x):
                vx = 0; st = 3
            else:
                vx -= dec
        vy += g
        if st == 1 and abs(tx - x) <= 4 * abs(vx):
            st = 2; g = g2
        out.append((x, y))
    return out

def predict(b, n=90):
    """Positions of an attack in flight (256 RAM bytes of the object) from 1 frame ahead for n frames. None before launch"""
    y, x, vy, vx, g = w(b, 0), w(b, 2), s(b, 0x0C), s(b, 0x0E), s(b, 0x10)
    if not (vy or vx or b[0x40] == 3):
        return None
    if b[0xA1] == 2:
        tx = w(b, 0x4A)
        vx0 = (tx - w(b, 0x8C)) // 4
        st = b[0x40] if b[0x40] in (1, 2, 3) else 1
        return fly_drop(y, x, vy, vx, g, n, tx, s(b, 0x8E), st=st, vx0=vx0)
    return fly(y, x, vy, vx, g, n)

def comes_near(traj, path, near=NEAR):
    """First time the path traj (from 1 frame ahead) comes closer than near to the player's path (None if it never does)"""
    for t, (ax, ay) in enumerate(traj, 1):
        if t >= len(path): break
        mx, my = path[t]
        if abs(ax - mx) < near and abs(ay - my) < near:
            return t
    return None

def min_gap(traj, path):
    """Closest approach to the player's path path[t] (t = 0 is now; center to center, the larger of X and Y) and its time"""
    best = (1 << 30, None)
    for t, (ax, ay) in enumerate(traj, 1):
        if t >= len(path): break
        mx, my = path[t]
        d = max(abs(ax - mx), abs(ay - my))
        if d < best[0]: best = (d, t)
    return best

# ---------------------------------------------------------------- attacks before launch
N_EXTRA_W = (   # per +$A3 group: time added to the base N and its share (from the records)
    ((0, .207), (4, .162), (8, .222), (12, .181), (16, .106), (20, .051), (24, .070)),   # +$A3 <= 4
    ((0, .697), (4, .171), (8, .058), (12, .028), (16, .029), (24, .017)),                # +$A3 5-6
    ((0, 1.0),),                                                                          # +$A3 >= 7
)
G2_W = ((-22, .288), (-12, .478), (-8, .234))   # drop gravity of type 2 and its share (from the records)

def base_n(kind, a8):
    return ((42, 32), (52, 42), (42, 32))[kind][1 if a8 else 0]

def para_vy(yL):
    """Vertical speed of type 0 (table of the launch height)"""
    i = yL >> 11
    return 64 * (24 - i) if i <= 20 else (128 if i == 21 else 0)

def straight_vy(yL, ty, N):
    """Vertical speed of type 1"""
    if yL >= CEIL:
        return _trunc(ty - yL, N)
    return max(1, ((CEIL - yL) + (CEIL - ty)) // N)

def drop_launch(yL, N):
    """(vertical speed, gravity) of type 2 at launch"""
    vy = _trunc(2 * (DROP_TOP - yL), N - 4)
    return vy, _trunc(-vy, N - 5)

def aim_cdf_for(a3, px0):
    """Function giving the share of aim offsets (target X - player X) at or below o"""
    R = AIM_STEP * max(1, a3)
    c = FIELD_LEFT - px0
    def cdf(o):
        if o < c: return 0.0
        f = (o + R) / (2 * R)
        return 0.0 if f < 0 else (1.0 if f > 1 else f)
    return cdf

def _mass(iv, cdf):
    """Share of aim offsets falling in the union of the intervals"""
    iv.sort(); tot = 0.0; cl = ch = None
    for lo, hi in iv:
        if cl is None or lo > ch:
            if cl is not None: tot += cdf(ch) - cdf(cl)
            cl, ch = lo, hi
        elif hi > ch:
            ch = hi
    if cl is not None: tot += cdf(ch) - cdf(cl)
    return tot

def hit_chance(b, path, near=NEAR, n=90, rem=None):
    """Chance (0 to 1) that an attack before launch (256 RAM bytes of the object) comes within near of the player's path
    path[t] (t = 0 is now), and the earliest time it can come near. rem: launch frame (from now, if known; otherwise from +$41).
    The vertical motion does not depend on the target X, and the X is "launch X + horizontal speed x s(t)", so for each frame
    find the interval of aim offsets that come near and add up the share of offsets in those intervals (attacks destroyed
    on the way are not counted)"""
    kind = b[0xA1]
    if kind > 2: return (None, None)
    if rem is None:
        rem = max(1, 2 * (11 - b[0x41]) + 5) if b[0x41] <= 11 else 1   # launch frame (still standing; moves from the next)
    rem = max(1, rem)
    last = min(n, len(path) - 1)
    if rem >= last: return (0.0, None)
    m = last - rem
    yL, xL = w(b, 0), w(b, 2)
    px0, ty = path[rem - 1]
    a3 = b[0xA3]
    nw = N_EXTRA_W[0 if a3 <= 4 else (1 if a3 <= 6 else 2)]
    N0 = base_n(kind, b[0xA8])
    cdf = aim_cdf_for(a3, px0)
    p = 0.0; first = None
    for ex, wn in nw:
        N = N0 + ex
        if kind == 0:
            vy = para_vy(yL)
            g = _trunc(2 * (ty - yL - vy * N), N * N)
            ys = []; y = yL; v = vy
            for _ in range(m):
                y += v; v += g; ys.append(y)
            runs = ((range(1, m + 1), ys, 1.0),)
        elif kind == 1:
            ys = [q[1] for q in fly(yL, xL, straight_vy(yL, ty, N), 0, 0, m)]
            runs = ((range(1, m + 1), ys, 1.0),)
        else:
            vy, g = drop_launch(yL, N)
            vref = 1 << 10     # provisional horizontal speed to find the sideways progress s(t) (the target X is N frames ahead)
            runs = []
            for g2, wg in G2_W:
                tr = fly_drop(yL, 0, vy, vref, g, m, vref * N, g2, vx0=vref)
                runs.append(([q[0] / vref for q in tr], [q[1] for q in tr], wg))
        for ss, ys, wg in runs:
            iv = []; tfirst = None
            for i in range(m):
                mx, my = path[rem + 1 + i]
                if abs(ys[i] - my) >= near: continue
                sv = ss[i]
                if sv <= 0:
                    if abs(xL - mx) < near:
                        iv.append((-1 << 20, 1 << 20))
                        if tfirst is None: tfirst = rem + 1 + i
                    continue
                # with horizontal speed = (player X + offset - launch X) / N, X = launch X + horizontal speed x s. Offsets that come near
                lo = (mx - near - xL) * N / sv - (px0 - xL)
                hi = (mx + near - xL) * N / sv - (px0 - xL)
                if tfirst is None and cdf(hi) - cdf(lo) > 0.005: tfirst = rem + 1 + i
                iv.append((lo, hi))
            if iv:
                p += wn * wg * _mass(iv, cdf)
                if tfirst is not None and (first is None or tfirst < first): first = tfirst
    return (min(1.0, p), first)

# ---------------------------------------------------------------- attacks before they appear (queue of attacks to send)
# Attacks sent to 2P by 1P's chain explosions are first put in a queue and come out on 2P's field one at a time (read from
# the P ROM and checked with 2 records; 2026-12-18).
#   Queued (P ROM $02A31E -> $0335E4): each time an object on 1P's field explodes, the chain count ($10C8F1; up to 99) goes
#     up by 1. An attack is queued in these cases (checked with 2 records):
#       - a formation zako explodes and the chain count is an even number of 4 or more (Normal Attack)
#       - a sent attack is destroyed (+$A2 not 0). A destroyed Normal Attack is sent back as a Reverse Attack, and a destroyed
#         Reverse Attack as an Extra Attack (the character's own attack; cannot be destroyed)
#       - during Fever ($10C251 not 0), every time the hit count goes up, except the first hit
#     Entry (8 bytes): X (X on 1P's field, kept in $5000-$8800), Y, strength (chain count; up to 32; +$80 = +$A8 is 1 during
#     Fever), 0, type (+$A2: 1 = kind 10 Normal Attack, 2 = kind 11 Reverse Attack, 3 = kind 12 Extra Attack; from formation
#     zako it is a Normal Attack except for random exceptions; the records also rarely had 0 (kind 9) and 4 (comes out as
#     kind 12)), in-use mark
#   Coming out (P ROM $0333E8; every game tick): if the read index $10CAF0 differs from the write index $10CAF1, the gap
#     $10CAF2 is 0, and one of slots 2-17 of 2P's field (2-9 when $10CC00 is not 0) is free, one comes out. If more remain,
#     the gap is set to 8 (the next one 9 ticks later). If the gap is not 0, it only goes down by 1. +$A1 (flight type) of
#     the attack that comes out is $10CAF4.
#   Often one comes out on the same tick it is queued (about 40% of the attacks in 2 records; these are not known in advance).
#   Predicting from the state one tick earlier gave the exact tick for 95% of the attacks (later when no slot is free;
#   never earlier)
Q_RD, Q_WR, Q_GAP, Q_TYPE, Q_BUF = 0xCAF0, 0xCAF1, 0xCAF2, 0xCAF4, 0xCB00
CHAIN = 0xC8F1         # 1P's chain count
Q_EVERY = 9            # interval when they come out one after another (game ticks)
Q_SLOTS = 0xCC00       # when not 0, the slots they can use narrow to 2-9 (2-17 when 0)
P2F = 0x3400

def queued(ram):
    """Attacks in the queue (in the order they come out). ram is 64KB from $100000. Each is
    dict(eta=game ticks until it comes out (earliest case), x, y, a3, a8, kind, a1, idx=position in the queue,
         blocked=no slot is free for them now (they do not come out until one frees up; later than eta))"""
    rd, wr, gap = ram[Q_RD] & 31, ram[Q_WR] & 31, w(ram, Q_GAP)
    out = []
    if rd == wr:
        return out
    hi = 10 if ram[Q_SLOTS] else 18
    blocked = all(ram[P2F + i * 0x100 + 0x28] for i in range(2, hi))
    while rd != wr and len(out) < 32:
        e = bytes(ram[Q_BUF + 8 * rd:Q_BUF + 8 * rd + 8])
        out.append(dict(eta=gap + 1 + Q_EVERY * len(out), x=w(e, 0), y=w(e, 2), a3=e[4] & 0x7F, a8=e[4] >> 7,
                        kind=9 + min(e[6], 3), a1=ram[Q_TYPE], idx=rd, blocked=blocked))
        rd = (rd + 1) & 31
    return out
