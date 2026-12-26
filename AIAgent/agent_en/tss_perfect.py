#!/usr/bin/env python3
"""
Twinkle Star Sprites  searching for formation perfects (uses the simulator in tss_sim.py)

Perfect: destroying every zako of a formation, except the one first destroyed by a shot, with zako explosions (chain explosion).
  For each formation the game counts the zako that appeared, $450E, and the zako destroyed by explosions, $450F,
  and when choosing the next formation sets the perfect flag $4220 if $450F + 1 == $450E (P ROM $02AF0E).
  (on the 2P side: $10D50E / $10D50F / $10D220)

Spawning a formation (script): write to 2P's formation manager (a4 = $109000) the same values the game writes when it starts a script ($02AF42).
  $4509 script number (0-39; the same numbers as the formations in the repository r-parenthesis/TSS), $450C direction (0 / 1),
  $4504 script read position, $4502 initial wait (x8), $4500 / $450D-$4510 to 0, $450A = 0 (advance the script)

Stage A (find_triggers): spawn the formation and, for each frame t and each zako i, try "zako i destroyed by a shot at t"
  (write the remaining HP into the zako's accumulated shot power at +$92), and look for (i, t) that give a perfect.

Usage:
    python3 tss_perfect.py --rom twinspri.zip --bios neogeo.zip --record rec/xxx.tssrec --script 0 --dir 0
"""
import argparse
import functools
import struct
import sys
from typing import List, Optional, Tuple

# unicorn m68k register numbers (same values as unicorn.m68k_const; kept as numbers so this works without unicorn when only tss_fastsim is used)
UC_M68K_REG_A7, UC_M68K_REG_SR, UC_M68K_REG_PC = 8, 17, 18
_DREGS = tuple(range(9, 17))     # D0-D7
_AREGS = tuple(range(1, 8))      # A0-A6

SCRIPT_TABLE = 0x011666
P2F = 0x3400            # objects on 2P's field (offset from RAM $100000)
S2 = 0xD000             # 2P-side values ($10D000-)
GROUPS2 = 0xDD00        # 2P's formation group slots ($4D00(a4), $20 x 4)
ZAKO_KINDS = (1, 2, 3)   # 1 zako / 2 bubble zako / 3 orb (an orb also counts as one of the formation)

# Find the slots that hold a formation zako without checking the 30 objects one by one (called every frame during lookaheads; 2026-12-26)
_TAB_USED = bytes([0] + [1] * 255)                             # +$28 of an object (the slot is in use if it is not 0) -> 0 / 1
_TAB_ZAKO = bytes(int(k in ZAKO_KINDS) for k in range(256))    # +$7B of an object (its kind) -> 1 for a formation zako


def zako_mask(m, base):
    """An integer that shows which slots of the 2P field hold a formation zako (byte k from the low end is 1 if slot k holds one;
    0 if there are none). The objects of the 2P field ($100 bytes x 30) must start at m[base] (base = P2F for the 64KB RAM)"""
    end = base + 30 * 0x100
    return (int.from_bytes(m[base + 0x28:end:0x100].translate(_TAB_USED), "little")
            & int.from_bytes(m[base + 0x7B:end:0x100].translate(_TAB_ZAKO), "little"))


@functools.lru_cache(maxsize=1024)
def mask_slots(mask):
    """The slot numbers shown by a value of zako_mask (in ascending order)"""
    return tuple(k for k in range(30) if mask >> 8 * k & 1)


def run_quiet(sim, ram, regs, n, p2_input, p1_input=None):
    """A lookahead that makes no records (the list of objects and the boxes of every frame). For lookaheads that inspect the
    positions inside the p2_input function and do not use the returned list (faster without the records; 2026-12-26)"""
    keep, sim.record_boxes = sim.record_boxes, False
    try:
        sim.predict_run(ram, regs, n, kinds=(), p2_input=p2_input, p1_input=p1_input)
    finally:
        sim.record_boxes = keep


# Start formations the same way as a real match (2026-12-04).
# In a real match the game sets the script state $x50A to 2 when it picks the next formation, and loads the script on the
# next frame ($02AF42). It runs up to the first group within the load frame, so the script counter $x500 runs one step (the
# speed value) behind the case where the formation is written into RAM (the demo). The first group moves the same, but the
# groups after it come out one frame later. Plan frames are counted as in tss_perfect_play.PerfectPlayer (for a script whose
# first wait is 0, the loaded state is plan frame 1; otherwise it is plan frame 0).
# The written state (plan frame 0) is made identical to that state of a real match:
#   first wait 0: the same as the state before loading = script position at the first group, counter = -speed (on the
#     next frame the game puts out the first group and the counter becomes 0. Same for the special bubble formations 32-39,
#     whose first group is empty; the game also puts out an object in slot 30 in the load frame)
#   first wait not 0: the same as the loaded state = the same as the old write
# In both cases $x512 = 0. $x512 is a flag set only for the first 8 formations when some conditions hold at the start of a
# round ($x511 is the remaining count; P ROM $02ACC6, $02AE9E). While it is set, no bubble zako come out and all the zako
# of a group get the same HP (docs/zako_and_blasts.md). The library plans are for normal formations.
# Checked in the simulator for all scripts (0-39) x both directions x speeds 9, 14, 20: the 2P objects and formation values
# match a start loaded by the game itself for 300 frames. False: the old write (the start the library plans were made with)
NATURAL_START = True


# Formations that change with the player's X (checked in the simulator with the player standing still, 2026-12-16):
#   in formation 16, the first group of zako (4 zako, appearing 4-10 frames after the formation starts, depending on the speed)
#   chooses its direction by which side of the center line the player's X is on, after the player moves in that frame. On the
#   side opposite to the formation's direction (X $B400 or more for direction 0, X $B400 or less for direction 1) they move the
#   same way for any X; on the side the formation comes from they move 47-50 dots away from that. When a plan check shifts the
#   start (tss_human_ref.PERTURB and others), a plan whose waiting position is on the opposite side would be tried against a
#   different formation if the shifted start is on the other side. Then the start is 1 dot inside the opposite side (start_x).
SIDE_SWITCH_FORMS = (16,)
SIDE_SWITCH_X = 0xB400


def start_x(sc: int, d: int, px: int, dx: int) -> int:
    """X of the start when a plan check shifts the start by dx from the waiting position px (see SIDE_SWITCH_FORMS)"""
    x = px + dx
    if sc in SIDE_SWITCH_FORMS and dx:
        if d == 0 and px >= SIDE_SWITCH_X > x:
            return SIDE_SWITCH_X + 0x80
        if d == 1 and px <= SIDE_SWITCH_X < x:
            return SIDE_SWITCH_X - 0x80
    return x


def script_start(wait0: int, script_ptr: int, speed: int, natural: Optional[bool] = None, even: bool = False):
    """(script position, wait $x502, counter $x500, $x512) for writing a formation.
    wait0: the first wait of the script (the word at its start). script_ptr: the script start (value in the $011666 table).
    even: put it out as a same-HP formation ($x512 = 1; can be one of the first 8 formations of a round)"""
    if natural is None:
        natural = NATURAL_START
    if not natural:
        return script_ptr + 2, (wait0 * 8) & 0xFFFF, 0, int(even)
    if wait0 == 0:
        return script_ptr + 2, 0, (-speed) & 0xFFFF, int(even)
    return script_ptr + 2, (wait0 * 8) & 0xFFFF, 0, int(even)



def regs_of(u) -> Tuple[int, ...]:
    return (tuple(u.reg_read(r) & 0xFFFFFFFF for r in _DREGS) + tuple(u.reg_read(r) & 0xFFFFFFFF for r in _AREGS)
            + (u.reg_read(UC_M68K_REG_A7) & 0xFFFFFFFF, u.reg_read(UC_M68K_REG_SR) & 0xFFFF,
               u.reg_read(UC_M68K_REG_PC) & 0xFFFFFFFF))


class Env:
    """Spawn a formation on 2P's side in the simulator and advance frames"""

    def __init__(self, sim):
        self.sim = sim

    def step(self, ram: bytes, regs, n: int, p2_input=None, p1_input=None):
        """(ram, regs) after advancing n frames. p2_input(t) is 2P's input for t = 1..n"""
        p1 = p1_input or (lambda t: 0)
        self.sim.predict_run(ram, regs, n, p2_input=p2_input or (lambda t: 0), p1_input=p1)
        if QUIET_P1:
            # Remove attacks (kind 10-12) sent to 2P's field. Depending on the start state (char_bases), 1P's script or state sent
            # attacks, which absorbed shots meant for the formation and changed whether plans succeeded (characters 6, 11, 12;
            # 2026-12-06). An attack waits for 27 game updates after it appears, so removing it every n (usually 15 or less)
            # frames keeps it away from the plan. (FastSim ignores writes from inside the input function, so it is done here)
            ram = self.sim.u.mem_read(0x100000, 0x10000)
            for i in range(30):
                o = P2F + i * 0x100
                if ram[o + 0x28] and ram[o + 0x7B] in ATTACK_KINDS:
                    self.sim.u.mem_write(0x100000 + o + 0x28, b"\0")
        return bytes(self.sim.u.mem_read(0x100000, 0x10000)), regs_of(self.sim.u)

    def start_script(self, ram: bytes, script: int, direction: int, px: Optional[int] = None,
                     py: Optional[int] = None, speed: Optional[int] = None, orb: Optional[int] = None,
                     even: bool = False, fever: bool = False) -> bytes:
        """orb: make it a formation with an orb. Of the zako marked "o" in the script, the orb-th (from 0) becomes the orb
        (after a warning the game sets $4240 = 1 and $4241 = random 0-3. P ROM $02AE88, $02B132)"""
        r = bytearray(ram)
        for i in range(32):                      # empty 2P's field (including coins in slots 30, 31)
            r[P2F + i * 0x100 + 0x28] = 0
        for g in range(4):
            r[GROUPS2 + g * 0x20] = 0
        for i in range(4):                       # 2P's shots (so that shots in flight do not hit the formation)
            r[0x5B00 + i * 0x100 + 0x28] = 0
        ptr = struct.unpack(">I", bytes(self.sim.u.mem_read(SCRIPT_TABLE + script * 4, 4)))[0]
        sp = speed if speed is not None else r[S2 + 0x50B]
        wait0 = struct.unpack(">H", bytes(self.sim.u.mem_read(ptr, 2)))[0]
        pos, wait8, counter, f512 = script_start(wait0, ptr, sp, even=even)
        r[S2 + 0x502:S2 + 0x504] = struct.pack(">H", wait8)
        r[S2 + 0x504:S2 + 0x508] = struct.pack(">I", pos)
        r[S2 + 0x500:S2 + 0x502] = struct.pack(">H", counter)
        for a in (0x50D, 0x50E, 0x50F, 0x510, 0x512, 0x240, 0x220):
            r[S2 + a] = 0
        r[S2 + 0x512] = f512
        if orb is not None:
            r[S2 + 0x240] = 1
            r[S2 + 0x241] = orb
        if fever:                                # in fever ($4251 != 0): bubble-marked zako become normal zako
            r[S2 + 0x251] = 1
            r[S2 + 0x252:S2 + 0x254] = struct.pack(">H", 0x300)
        r[S2 + 0x509] = script
        r[S2 + 0x50A] = 0
        r[S2 + 0x50C] = direction
        if speed is not None:
            r[S2 + 0x50B] = speed
        if px is not None:
            r[0x5902:0x5904] = struct.pack(">H", px)
        if py is not None:
            r[0x5900:0x5902] = struct.pack(">H", py)
        # QUIET_P1: empty 1P's field (so that 1P's objects do not affect 2P). Sent attacks are removed in step
        if QUIET_P1:
            for i in range(30):
                r[i * 0x100 + 0x28] = 0
        return bytes(r)

    @staticmethod
    def zako(ram: bytes):
        """Zako on 2P's field [(slot, x, y, hp, bubble)]"""
        out = []
        for i in mask_slots(zako_mask(ram, P2F)):
            o = P2F + i * 0x100
            y, x = struct.unpack_from(">HH", ram, o)
            out.append((i, x, y, ram[o + 0x90], ram[o + 0x7C]))
        return out

    @staticmethod
    def counts(ram: bytes):
        """(zako appeared $450E, destroyed by explosions $450F, script state $450A)"""
        return ram[S2 + 0x50E], ram[S2 + 0x50F], ram[S2 + 0x50A]

    def run_to_end(self, ram, regs, max_frames=900, chunk=15, p2_input=None):
        """Advance until the formation ends (the script runs to the end and no zako remain).
        Returns (perfect, appeared, destroyed by explosions, frames advanced)"""
        t = 0
        while t < max_frames:
            ram, regs = self.step(ram, regs, chunk, p2_input)
            t += chunk
            n, c, st = self.counts(ram)
            if st != 0 and not self.zako(ram):
                return c + 1 == n and n > 0, n, c, t
            if ram[S2 + 0x220]:
                return True, n, c, t
        n, c, st = self.counts(ram)
        return False, n, c, t


def find_triggers(env: Env, ram, regs, frames=600, step=2, p2_input=None, log=None):
    """Stage A: for each frame t (every step) and each zako i, whether destroying i by a shot at t gives a perfect.
    Returns [(t, slot, x, y, perfect, chain)]"""
    res = []
    t = 0
    cur_ram, cur_regs = ram, regs
    while t < frames:
        cur_ram, cur_regs = env.step(cur_ram, cur_regs, step, p2_input)
        t += step
        zs = env.zako(cur_ram)
        n, c, st = env.counts(cur_ram)
        if st != 0 and not zs:
            break
        for slot, x, y, hp, bubble in zs:
            if bubble:
                continue
            r = bytearray(cur_ram)
            r[P2F + slot * 0x100 + 0x92] = max(hp, 1)       # destroyed by a shot on the next frame
            perfect, n2, c2, _ = env.run_to_end(bytes(r), cur_regs)
            res.append((t, slot, x, y, perfect, c2))
            if log and perfect:
                log(f"t={t} slot={slot} x={x:04x} y={y:04x} PERFECT ({c2 + 1}/{n2})")
    return res


class ShootController:
    """Simple control for stage B: move directly below the target zako and, from frame start on,
    press and release A when directly below it (X difference within tol) (every other frame, since holding it charges a shot).
    Called from inside the simulator every frame; reads the RAM at that point to decide the input."""

    def __init__(self, sim, target: int, start: int, tol: int = 2 * 128, by_order: bool = False,
                 star_at: Optional[int] = None):
        """target: slot number if by_order is False; if True, "the n-th zako (from 0) of the formation to appear"
        star_at: treat a star coin as collected at this frame ($10D510 = 1; all bubbles of the formation pop). None: not collected"""
        self.sim, self.target, self.start, self.tol = sim, target, start, tol
        self.star_at = star_at
        self.by_order = by_order
        self.order = []          # slots of zako in order of appearance
        self.prev_fire = False
        self.inputs = []
        self.frame = 0           # current frame (the simulator advances several frames at a time, so count ourselves)

    def __call__(self, _t: int) -> int:
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        slot = self.target
        if self.by_order:
            blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
            for i in range(30):
                o = i * 0x100
                if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS and i not in self.order:
                    self.order.append(i)
            if self.target >= len(self.order):
                self.inputs.append(0)
                self.prev_fire = False
                return 0
            slot = self.order[self.target]
        m = bytes(self.sim.u.mem_read(0x100000 + P2F + slot * 0x100, 0x100))
        me = bytes(self.sim.u.mem_read(0x105900, 4))
        py, px = struct.unpack(">HH", me)
        bits = 0
        if m[0x28] and m[0x7B] in ZAKO_KINDS:
            zx = struct.unpack(">H", m[2:4])[0]
            if zx > px + self.tol // 2:
                bits |= 8
            elif zx < px - self.tol // 2:
                bits |= 4
            if t >= self.start and abs(zx - px) <= self.tol and not self.prev_fire:
                bits |= 16
        self.prev_fire = bool(bits & 16)
        self.inputs.append(bits)
        return bits


class SequenceController:
    """Control following the shot steps steps = [(k, shots, start frame, gap after the last shot of the previous step), ...].
    k is the n-th zako (from 0) of the formation to appear. In each step, move directly below that zako and, when directly below (X difference within tol),
    press and release A to fire "shots" shots. When done, go to the next step. Do not fire before the start frame or until "gap" frames
    have passed since the last shot of the previous step (movement still happens). When all are fired, do nothing (no shots).
    hold_x: player X to wait at before the first step starts (None: wait directly below the first target)"""

    def __init__(self, sim, steps, tol: int = 256, hold_x: Optional[int] = None, star_at: Optional[int] = None,
                 lead: bool = False):
        self.sim, self.steps, self.tol, self.hold_x = sim, list(steps), tol, hold_x
        self.lead = lead            # True: predict the zako's movement and fire where the shot will hit
        self.hist = {}
        self.star_at = star_at
        self.refire = True
        self.order = []
        self.frame = 0
        self.step = 0
        self.fired = 0
        self.last_fire = -10 ** 6
        self.prev_fire = False
        self.events = []        # (frame, content)

    APPROACH = 60

    def _shots_out(self):
        b = bytes(self.sim.u.mem_read(0x105B00, 4 * 0x100))
        return sum(1 for i in range(4) if b[i * 0x100 + 0x28] and b[i * 0x100 + 0x68])

    def _slot(self, k):
        blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
        for i in range(30):
            o = i * 0x100
            if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS and i not in self.order:
                self.order.append(i)
        return self.order[k] if k < len(self.order) else None

    SHOT_VY = 0x2C0            # shots rise $2C0 (2.75 dots) per frame

    def lead_point(self, h, py):
        """From the zako's recent positions h (newest first), predict quadratically where a shot fired now reaches it (x, y, frames). None if it does not"""
        x0, y0 = h[0]
        vx = vy = ax = ay = 0
        if len(h) >= 2:
            vx, vy = x0 - h[1][0], y0 - h[1][1]
            if abs(vx) > 0x800 or abs(vy) > 0x800:      # jumped (e.g. slot reuse)
                vx = vy = 0
        if len(h) >= 3:
            ax = x0 - 2 * h[1][0] + h[2][0]
            ay = y0 - 2 * h[1][1] + h[2][1]
            if abs(ax) > 0x100 or abs(ay) > 0x100:
                ax = ay = 0
        for k in range(1, 90):
            zx = x0 + vx * k + ax * k * k // 2
            zy = y0 + vy * k + ay * k * k // 2
            sy = py + self.SHOT_VY * k
            if sy >= zy - 0x400:
                if zy < py + 0x800:
                    return None
                return zx, zy, k
        return None

    HIT = 0x600                # sum of half widths of the shot and zako hitboxes (a little narrower than $300 + $400)

    @staticmethod
    def _extrap(h):
        x0, y0 = h[0]
        vx = vy = ax = ay = 0
        if len(h) >= 2:
            vx, vy = x0 - h[1][0], y0 - h[1][1]
            if abs(vx) > 0x800 or abs(vy) > 0x800:
                vx = vy = 0
        if len(h) >= 3:
            ax = x0 - 2 * h[1][0] + h[2][0]
            ay = y0 - 2 * h[1][1] + h[2][1]
            if abs(ax) > 0x100 or abs(ay) > 0x100:
                ax = ay = 0
        return x0, y0, vx, vy, ax, ay

    def first_contact(self, h, px, py):
        """Frames until a shot fired now from px hits this zako (recent positions h) (None if it does not)"""
        x0, y0, vx, vy, ax, ay = self._extrap(h)
        for k in range(1, 70):
            zx = x0 + vx * k + ax * k * k // 2
            zy = y0 + vy * k + ay * k * k // 2
            sy = py + self.SHOT_VY * k
            if abs(sy - zy) < self.HIT and abs(zx - px) < self.HIT:
                return k
            if sy > zy + self.HIT and sy > 0xC000:
                break
        return None

    def __call__(self, _t: int) -> int:
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        me = bytes(self.sim.u.mem_read(0x105900, 4))
        py, px = struct.unpack(">HH", me)
        if self.step >= len(self.steps):
            self._slot(0)
            self.prev_fire = False
            return 0
        k, n, start, gap = self.steps[self.step]
        slot = self._slot(k)
        bits = 0
        if slot is None:
            self.prev_fire = False
            return 0
        m = bytes(self.sim.u.mem_read(0x100000 + P2F + slot * 0x100, 0x100))
        if not (m[0x28] and m[0x7B] in ZAKO_KINDS):
            self.events.append((t, f"step {self.step}: target #{k} gone"))
            self.step += 1
            self.fired = 0
            self.prev_fire = False
            return 0
        zy, zx = struct.unpack(">HH", m[0:4])
        aiming = self.step > 0 or t >= start - self.APPROACH or self.hold_x is None
        ax = zx
        first_ok = True
        if self.lead:
            blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
            alive = {}
            for i in range(30):
                o = i * 0x100
                if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS:
                    alive[i] = struct.unpack(">HH", blk[o:o + 4])
            for i in list(self.hist):
                if i not in alive:
                    del self.hist[i]
            for i, (yy, xx) in alive.items():
                h = self.hist.setdefault(i, [])
                h.insert(0, (xx, yy))
                del h[3:]
            hit = self.lead_point(self.hist[slot], py)
            ax = None if hit is None else hit[0]
            # the first zako a shot fired now would hit (do not fire if it would hit another zako first)
            best = None
            for i, h in self.hist.items():
                kk = self.first_contact(h, px, py)
                if kk is not None and (best is None or kk < best[0]):
                    best = (kk, i)
            first_ok = best is not None and best[1] == slot
        # move below the target from APPROACH frames before firing starts (until then stay at the waiting position)
        gx = (ax if ax is not None else zx) if aiming else hold_at(self.hold_x, t)
        if gx > px + self.tol // 2:
            bits |= 8
        elif gx < px - self.tol // 2:
            bits |= 4
        if self.lead:
            if aiming and zy < py + 0x1000:
                bits |= 2                      # target is low: move down
            elif not aiming or self.step == 0:
                bits |= y_bits(py, hold_y_at(self.hold_x, t))
            zx = ax if ax is not None else -0x10000   # do not fire if there is no chance of hitting
        # after firing the decided number of shots, go to the next step. But for the last step (detonation), if the target remains
        # after firing and our shot is not on screen (missed), fire again
        shots_out = self._shots_out()
        last = self.step == len(self.steps) - 1
        can = self.fired < n or (last and self.refire and shots_out == 0 and self.fired < n + 3)
        if t >= start and t - self.last_fire >= gap and abs(zx - px) <= (max(self.tol, 0x400) if self.lead else self.tol) and not self.prev_fire and can and first_ok:
            bits |= 16
            self.fired += 1
            self.last_fire = t
            self.events.append((t, f"step {self.step}: shot {self.fired}/{n} at #{k} (hp {m[0x90]})"))
            if self.fired >= n and not last:
                self.step += 1
                self.fired = 0
        self.prev_fire = bool(bits & 16)
        return bits


def try_sequence(env: Env, ram, regs, steps, tol=256, hold_x=None, max_frames=900, star_at=None, lead=False):
    """Try a sequence of shot steps. (perfect, appeared, destroyed by explosions, SequenceController)"""
    ctl = SequenceController(env.sim, steps, tol, hold_x, star_at, lead=lead)
    perfect, n, c, t = env.run_to_end(ram, regs, max_frames=max_frames, chunk=15, p2_input=ctl)
    return perfect, n, c, ctl


def try_shoot(env: Env, ram, regs, target: int, start: int, tol: int, max_frames=900, by_order=False,
              star_at: Optional[int] = None):
    """Decide the target and the frame to start firing, and advance to the end of the formation. (perfect, appeared, destroyed by explosions, input sequence)"""
    ctl = ShootController(env.sim, target, start, tol, by_order=by_order, star_at=star_at)
    perfect, n, c, t = env.run_to_end(ram, regs, max_frames=max_frames, chunk=15, p2_input=ctl)
    return perfect, n, c, ctl.inputs


def search_shots(env: Env, ram, regs, slots, starts, tols=(128, 256, 512), log=None, by_order=False,
                 star_at: Optional[int] = None):
    """Stage B: try all target zako x firing start x alignment width, and return those that give a perfect"""
    found = []
    for target in slots:
        for start in starts:
            for tol in tols:
                perfect, n, c, inputs = try_shoot(env, ram, regs, target, start, tol, by_order=by_order,
                                                  star_at=star_at)
                if perfect:
                    found.append((target, start, tol, inputs))
                    if log:
                        log(f"target slot {target} start {start} tol {tol // 128} dots: PERFECT ({c + 1}/{n})")
    return found


STAR_TIMES = (1, 90)   # frames at which a star coin is treated as collected when searching bubble formations


def formation_info(env: Env, ram, regs, max_frames=1500):
    """(zako appeared, frames until the formation ends) when the formation runs to the end with no input"""
    perfect, n, c, t = env.run_to_end(ram, regs, max_frames=max_frames)
    return n, t


def build_library(env: Env, base_ram, base_regs, scripts, dirs=(0, 1), px=0xB400, py=0x5800,
                  start_step=10, out=None, log=print):
    """Run stage B for each script x direction and collect the shot methods found as {"script/dir": [[k, start, tol], ...]}"""
    import json
    lib = {}
    if out:
        try:
            lib = json.load(open(out))
        except (OSError, ValueError):
            lib = {}
    for sc in scripts:
        for d in dirs:
            key = f"{sc}/{d}"
            if key in lib:
                continue
            ram = env.start_script(base_ram, sc, d, px=px, py=py)
            n, length = formation_info(env, ram, base_regs)
            starts = range(0, max(length - 20, 10), start_step * (2 if sc >= 32 else 1))
            # Bubble formations (scripts 32-39) are hard to perfect without collecting a star coin to pop the bubbles,
            # so also search per frame of collecting the star coin (STAR_TIMES). The 4th element of plans is the star coin frame (-1 if none)
            plans = []
            for star in ([None] + list(STAR_TIMES) if sc >= 32 else [None]):
                found = search_shots(env, ram, base_regs, range(n), starts, by_order=True, star_at=star)
                plans += [[k, st, tol, -1 if star is None else star] for k, st, tol, _ in found]
            lib[key] = {"zako": n, "length": length, "speed": base_ram[S2 + 0x50B], "plans": plans}
            if log:
                log(f"script {sc} dir {d}: zako {n}, length {length}, {len(plans)} perfect plans "
                    f"({sum(1 for p in plans if p[3] >= 0)} with star coin)")
            if out:
                json.dump(lib, open(out, "w"))
    return lib


def build_orb_library(env: Env, base_ram, base_regs, scripts, dirs=(0, 1), px=0xB400, py=0x5800,
                      start_step=20, tols=(256,), out=None, log=print):
    """Search shot methods per formation with an orb (scripts 0-31, K = 0-3: which "o" mark becomes the orb).
    {"script/dir/K": {"zako":.., "length":.., "orb_order": position of the orb in the formation, "plans": [[k, start, tol, -1], ...]}}
    K values that give no orb (K or fewer "o" marks) are not included"""
    import json
    lib = {}
    if out:
        try:
            lib = json.load(open(out))
        except (OSError, ValueError):
            lib = {}
    for sc in scripts:
        for d in dirs:
            for K in range(4):
                key = f"{sc}/{d}/{K}"
                if key in lib:
                    continue
                ram = env.start_script(base_ram, sc, d, px=px, py=py, orb=K)
                # whether an orb appears, and at which position in the formation
                ctl = ShootController(env.sim, 99, 10 ** 6, by_order=True)
                cur, regs, orb_order = ram, base_regs, None
                for _ in range(60):
                    cur, regs = env.step(cur, regs, 15, ctl)
                    for idx, slot in enumerate(ctl.order):
                        if cur[P2F + slot * 0x100 + 0x7B] == 3 and orb_order is None:
                            orb_order = idx
                    if orb_order is not None or (env.counts(cur)[2] != 0 and not env.zako(cur)):
                        break
                if orb_order is None:
                    lib[key] = None
                    continue
                n, length = formation_info(env, ram, base_regs)
                found = search_shots(env, ram, base_regs, range(n), range(0, max(length - 20, 10), start_step),
                                     tols=tols, by_order=True)
                lib[key] = {"zako": n, "length": length, "speed": base_ram[S2 + 0x50B], "orb_order": orb_order,
                            "plans": [[k, st, tol, -1] for k, st, tol, _ in found]}
                if log:
                    by_orb = sum(1 for k, st, tol, _ in found if k == orb_order)
                    log(f"script {sc} dir {d} orb K={K} (orb is #{orb_order}): {len(found)} perfect plans "
                        f"({by_orb} shooting the orb first)")
                if out:
                    json.dump(lib, open(out, "w"))
    return lib


# ---------------------------------------------------------------------------
# Re-search (including preparatory shots, bubble popping, and luring with the player's position)
# ---------------------------------------------------------------------------
HOLD_XS = (0xA400, 0xB400, 0xC400)   # player waiting positions (left, center, right of 2P's field)
HOLD_XS_WIDE = (0x9C00, 0xA400, 0xAC00, 0xB400, 0xBC00, 0xC400, 0xCC00)   # positions tried when nothing is found
LATE_PREPS = (0, 10, 20, 30)
HOLD_MOVES = [[(0, a), (tau, b)] for a in (0x9C00, 0xB400, 0xCC00) for b in (0x9C00, 0xB400, 0xCC00) if a != b
              for tau in (150, 300)]   # change the waiting position midway (luring the zako)          # how many frames after the detonation to put preparation


def hold_at(hold, t):
    """Waiting position: a number is that X; [(start frame, X[, Y]), ...] gives the X at time t"""
    if hold is None or isinstance(hold, int):
        return hold
    x = hold[0][1]
    for w in hold:
        if t >= w[0]:
            x = w[1]
    return x


def hold_y_at(hold, t):
    """Y of the waiting position (None if not given = no vertical movement)"""
    if hold is None or isinstance(hold, int):
        return None
    y = None
    for w in hold:
        if t >= w[0]:
            y = w[2] if len(w) > 2 else None
    return y


def y_bits(py, gy, tol=0x200):
    """Input that brings the player's Y toward gy (up = 1 increases Y, down = 2)"""
    if gy is None:
        return 0
    return 1 if gy > py + tol else (2 if gy < py - tol else 0)


QUIET_P1 = True   # Env.start_script empties 1P's field and Env.step removes attacks sent to 2P (False: the old behavior)
ATTACK_KINDS = (10, 11, 12)   # object kinds of sent attacks
PLAN_APPROACH = None   # default approach of PlanController (None: go to the next action's position at once. Existing plans were made with this)
# compute the avoiding direction of plan controllers (_move_bits, tss_perfect_play.EvadeController) in C when the
# simulator is fastsim (Core.avoid_pick; same result as the Python code. 2026-12-09: calling Python every frame during
# lookaheads was slow)
AVOID_C = True

AVOID = False     # True: HoldMover and PlanController (when avoid is not given) move while avoiding formation zako


class HoldMover:
    """Control that only moves to the waiting position (no shots). With avoid (default AVOID), moves while avoiding formation zako"""

    def __init__(self, sim, hold, tol=256, avoid=None):
        self.sim, self.hold, self.tol, self.frame = sim, hold, tol, 0
        self.avoid = AVOID if avoid is None else avoid
        self._pc = PlanController(sim, [], hold, None, 0, tol, avoid=True) if self.avoid else None

    def __call__(self, _t):
        if self._pc is not None:
            self._pc.frame = self.frame
            self.frame += 1
            return self._pc(_t) & ~16
        self.frame += 1
        x = hold_at(self.hold, self.frame)
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        if x is None:
            return 0
        yb = y_bits(py, hold_y_at(self.hold, self.frame))
        return (8 if x > px + self.tol // 2 else (4 if x < px - self.tol // 2 else 0)) | yb


class Monitor:
    """Called from inside the simulator every frame; writes (injections) at fixed frames and,
    per zako, records "the frame it turned into an explosion (was destroyed)" and "the frame it appeared". Input is left to inner (None: nothing)"""

    def __init__(self, sim, injections=None, inner=None, pop_on_seen=False):
        self.sim, self.inj, self.inner = sim, injections or {}, inner
        self.pop_on_seen = pop_on_seen      # pop the bubble as soon as a bubble zako appears (treat one shot as hit)
        self.frame = 0
        self.seen = {}      # slot -> frame it appeared
        self.bubbles = set()  # zako that appeared with a bubble
        self.died = {}      # slot -> frame it was destroyed
        self.prev_kind = {}

    def __call__(self, t):
        self.frame += 1
        for addr, val in self.inj.get(self.frame, ()):
            self.sim.u.mem_write(addr, bytes([val]))
        blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
        for i in range(30):
            o = i * 0x100
            act, k = blk[o + 0x28], blk[o + 0x7B]
            if act and k in ZAKO_KINDS and i not in self.seen:
                self.seen[i] = self.frame
                if blk[o + 0x7C] == 1:
                    self.bubbles.add(i)
                if self.pop_on_seen and blk[o + 0x7C] == 1:
                    self.sim.u.mem_write(0x100000 + P2F + i * 0x100 + 0x92, b"\x01")
            if i in self.seen and i not in self.died and self.prev_kind.get(i) in ZAKO_KINDS and act and k not in ZAKO_KINDS:
                self.died[i] = self.frame
            self.prev_kind[i] = k if act else None
        return self.inner(t) if self.inner else 0


def _run_monitor(env: Env, ram, regs, injections=None, inner=None, max_frames=900):
    mon = Monitor(env.sim, injections, inner)
    perfect, n, c, t = env.run_to_end(ram, regs, max_frames=max_frames, chunk=15, p2_input=mon)
    return perfect, n, c, mon


def speed_step(ram, base=6):
    """Match the interval of detonation frames tried to the formation speed ($10D50B). base frames at speed 9, finer when faster
    (speed 12 -> 4, 15 -> 4, 20 -> 3). Aligned by the frames the zako take to travel the same distance, so short detonation windows of fast formations are not missed"""
    sp = ram[S2 + 0x50B] or 9
    return max(2, int(round(base * 9 / sp)))


def find_windows(env: Env, ram, regs, step=None, star=False, max_prep=2, log=None, pop_all=False, hold=None, t_max=None):
    """Stage A': the player does not move (waits at the start_script position); for each frame t and each zako k, try destroying k by a shot at t.
    If that is not a perfect, try adding preparation to surviving zako (reduce HP by 1-2 / pop the bubble) at the same frame.
    Returns [(t, order of k, ((order of j, amount), ...), HP of k)] (amount: 1, 2 = shots to put in, 0 = pop the bubble)
    t_max: detonations at frames t later than this are not tried (used by tss_plan_faster.py to look only for plans that end
    earlier than the current one)"""
    if step is None:
        step = speed_step(ram)
    base_inj = {1: [(0x100000 + S2 + 0x510, 1)]} if star else {}
    # state at each frame when running with no input
    states = []
    mover = HoldMover(env.sim, hold) if (hold is not None and (AVOID or not isinstance(hold, int))) else None
    mon0 = Monitor(env.sim, base_inj, inner=mover, pop_on_seen=pop_all)
    cur, cregs = ram, regs
    t = 0
    while t < 1200:
        cur, cregs = env.step(cur, cregs, step, mon0)
        t += step
        states.append((t, cur, cregs))
        n, c, st = env.counts(cur)
        if st != 0 and not env.zako(cur):
            break
    order = sorted(mon0.seen, key=lambda s_: mon0.seen[s_])
    idx = {s_: i for i, s_ in enumerate(order)}
    found = []
    for t, cur, cregs in states:
        if t_max is not None and t > t_max:
            break
        zs = [z for z in env.zako(cur) if z[0] in idx]
        if len(zs) < 1:
            continue
        def branch_mover():
            if mover is None:
                return None
            m_ = HoldMover(env.sim, hold)
            m_.frame = t
            if m_._pc is not None:
                m_._pc.zhist = {}
            return m_
        for slot, x, y, hp, bubble in zs:
            if bubble == 1:
                continue
            inj = {1: [(0x100000 + P2F + slot * 0x100 + 0x92, max(hp, 1))]}
            perfect, n, c, mon = _run_monitor(env, cur, cregs, inj, inner=branch_mover())
            if perfect:
                found.append((t, idx[slot], (), max(hp, 1), 0))
                continue
            if c + 1 < n - 3:
                continue
            # try adding preparation to surviving zako (vanished without being destroyed, or still present)
            surv = [s_ for s_ in mon.seen if s_ != slot and s_ not in mon.died and s_ in idx]
            alive_now = {z[0]: z for z in zs}
            cand = [s_ for s_ in surv if s_ in alive_now][:max_prep]
            if not cand:
                continue
            options = []
            for j in cand:
                zj = alive_now[j]
                opts = [0] if zj[4] == 1 else [a for a in (1, 2) if zj[3] > a]
                options.append([(j, a) for a in opts])
            import itertools
            done = False
            for delay in LATE_PREPS:              # put preparation at the same frame as the detonation, or delay frames later
                for combo in itertools.product(*options):
                    inj2 = {1: [(0x100000 + P2F + slot * 0x100 + 0x92, max(hp, 1))]}
                    pre = [(0x100000 + P2F + j * 0x100 + 0x92, a if a else 1) for j, a in combo]
                    if delay == 0:
                        inj2[1] += pre
                    else:
                        inj2[1 + delay] = pre
                    perfect, n, c, _ = _run_monitor(env, cur, cregs, inj2, inner=branch_mover())
                    if perfect:
                        found.append((t, idx[slot], tuple((idx[j], a) for j, a in combo), max(hp, 1), delay))
                        done = True
                        break
                if done:
                    break
    if log:
        log(f"  windows: {len(found)}")
    return found, mon0


def realize(env: Env, ram, regs, window, hold_x, star=False, tols=(256,), pop_order=(), lead=False):
    """Stage B: turn the (t, k, preparation) of stage A' into actual shot steps and try them. Returns the step sequences that gave a perfect"""
    t, k, preps, hp_k, delay = window
    out = []
    star_at = 1 if star else None
    hp_of = {}
    # HP and bubbles of zako in order of appearance (found by running with no input)
    perfect, n, c, mon = _run_monitor(env, ram, regs, {1: [(0x100000 + S2 + 0x510, 1)]} if star else None,
                                      max_frames=60)
    for prep_first in ((True, False) if delay == 0 else (False,)):
        for dk in ((40, 30, 20, 14, 10, 6) if lead else (40, 30, 20, 12)):
            start_k = max(1, t - dk)
            for dp in (80, 40):
                start_p = max(1, t - dp)
                psteps = [(j, (1 if a == 0 else a), start_p, 0) for j, a in preps]
                ksteps = [(k, hp_k, start_k, 0)]   # fire as many shots as the detonating zako's HP
                pop_steps = [(j, 1, 0, 0) for j in pop_order]     # pop bubbles of bubble zako as soon as they appear, in order
                if prep_first:
                    steps = pop_steps + psteps + ksteps
                else:
                    if not preps or dp != 80:
                        continue
                    steps = pop_steps + ksteps + [(j, n_, 0, max(0, delay - 6)) for j, n_, _, _ in psteps]
                for tol in tols:
                    perfect, n, c, ctl = try_sequence(env, ram, regs, steps, tol=tol, hold_x=hold_x, star_at=star_at,
                                                      lead=lead)
                    if perfect:
                        out.append({"hold_x": hold_x, "star": star, "tol": tol, "steps": steps, "lead": lead})
                        return out
    return out


def search_formation(env: Env, base_ram, base_regs, script, direction, step=None, log=print, max_windows=12,
                     holds=HOLD_XS):
    """For one script and direction, run stages A' and B per waiting position x (for bubble formations, with/without star coin). List of plans found"""
    plans = []
    # whether the formation has bubble zako (found by running with no input)
    variants = [(False, False)]
    if script >= 32:
        variants.append((True, False))           # star coin
    else:
        variants.append((False, True))           # pop bubbles as soon as they appear
    for star, pop_all in variants:
        for hold_x in holds:
            px0 = hold_at(hold_x, 0)
            ram = env.start_script(base_ram, script, direction, px=px0, py=0x5800)
            wins, mon0 = find_windows(env, ram, base_regs, step=step, star=star, pop_all=pop_all,
                                      hold=None if isinstance(hold_x, int) else hold_x)
            pop_order = []
            if pop_all:
                order = sorted(mon0.seen, key=lambda s_: mon0.seen[s_])
                pop_order = [i for i, s_ in enumerate(order) if s_ in mon0.bubbles]
                if not pop_order:
                    continue
            # prefer windows with a wide time range, and try a few with actual shots
            wins_sorted = sorted(wins, key=lambda w: (len(w[2]), abs(w[0] - 150)))
            tried = 0
            for w in wins_sorted:
                if tried >= max_windows:
                    break
                tried += 1
                got = realize(env, ram, base_regs, w, hold_x, star, pop_order=pop_order)
                if got:
                    for g in got:
                        g["window"] = [w[0], w[1], [list(x) for x in w[2]], w[3], w[4]]
                    for g in got:
                        g["pop_all"] = pop_all
                    plans += got
                    break
            if log:
                hs = f"{hold_x:04x}" if isinstance(hold_x, int) else "->".join(f"{f}:{x:04x}" for f, x in hold_x)
                log(f"script {script} dir {direction} star {star} pop {pop_all} hold {hs}: {len(wins)} windows, "
                    f"{'FOUND' if plans and plans[-1]['hold_x'] == hold_x and plans[-1]['star'] == star else 'none'}", )
    return plans



# ---------------------------------------------------------------------------------------------
# Shot planning (checked one shot at a time in the simulator)
#
# Turn a stage A' window (t, k, preparation, HP of k, delay) into an actual shot sequence. Hand-written control (firing with prediction)
# misses on curved paths, hits an untargeted neighbouring zako, or the player rams and destroys a zako.
# So candidates "fire from this position at this frame" are actually fired in the simulator, checking that the targeted zako is hit first,
# and decided one shot at a time.

class PlanController:
    """Control following actions = [(frame, X, Y, fire?), ...]. Move to the next action's position and fire at that frame (for firing actions).
    When no actions remain, move to hold (waiting position; None: stay). If Y is None, no vertical movement.
    avoid: if True, choose directions that do not get too close to formation zako (see _move_bits)"""

    SPEED = 0xD0          # player movement per frame (up/down/left/right; diagonals both)
    AVOID_R = 0x600       # avoid directions where player and zako centers come closer than this (Chebyshev distance)
                          # (player hitbox ±2 dots + zako ±3 dots + 1 dot margin)
    LOOK = 8              # how many frames ahead to look
    FIELD = (0x9800, 0xD000, 0x5000, 0x9D00)

    def __init__(self, sim, actions, hold=None, star_at=None, frame0=0, tol=0x100, avoid=None, approach=None, ytol=None):
        self.sim, self.actions, self.hold, self.star_at, self.tol = sim, sorted(actions, key=lambda a: a[0]), hold, star_at, tol
        # ytol: vertical dead zone (no up/down input while the player's Y is this close to the goal. None: y_bits's default $200 = 2 dots)
        self.ytol = 0x200 if ytol is None else ytol
        self.frame = frame0
        # approach: if the next shot is more than approach frames away, stay at the waiting position (hold) instead of going to the firing position (None: go at once)
        self.approach = PLAN_APPROACH if approach is None else approach
        self.prev_fire = False
        self.avoid = AVOID if avoid is None else avoid
        self.zhist = {}       # slot -> (frame, x, y)

    def _zako_motion(self, t):
        """(x, y, vx, vy) of formation zako. Velocity is the object's +$68 / +$6A (movement per frame; matches actual movement)"""
        blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
        out = []
        for i in range(30):
            o = i * 0x100
            if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS:
                y, x = struct.unpack(">HH", blk[o:o + 4])
                vx, vy = struct.unpack(">hh", blk[o + 0x68:o + 0x6C])
                out.append((x, y, vx, vy))
        return out

    def _move_bits(self, t, px, py, gx, gy):
        """Input toward the target (gx, gy). With avoid, look at the 9 directions LOOK frames ahead and
        choose, among those that keep zako farther than AVOID_R, the one that gets closest to the target (if all get close, the one that gets farthest)"""
        want = 0
        if gx is not None:
            want |= 8 if gx > px + self.tol // 2 else (4 if gx < px - self.tol // 2 else 0)
        want |= y_bits(py, gy, self.ytol)
        if not self.avoid:
            return want
        core = getattr(self.sim, "core", None) if AVOID_C else None
        if core is not None and hasattr(core, "avoid_pick"):
            return core.avoid_pick(0, px, py, -1 if gx is None else gx, -1 if gy is None else gy, want, self.SPEED,
                                   self.LOOK, self.AVOID_R, 0, self.FIELD, ZAKO_KINDS, ())
        zs = self._zako_motion(t)
        # if no zako is near (within reach in LOOK frames), go straight to the target
        reach = self.AVOID_R + (self.SPEED + 0x300) * self.LOOK
        zs = [z for z in zs if abs(z[0] - px) < reach + abs(z[2]) * self.LOOK and abs(z[1] - py) < reach + abs(z[3]) * self.LOOK]
        if not zs:
            return want
        x0, x1, y0, y1 = self.FIELD

        def risk_and_goal(b):
            vx = (self.SPEED if b & 8 else 0) - (self.SPEED if b & 4 else 0)
            vy = (self.SPEED if b & 1 else 0) - (self.SPEED if b & 2 else 0)
            dmin = 1 << 30
            mx, my = px, py
            for k in range(1, self.LOOK + 1):
                mx = min(max(px + vx * k, x0), x1)
                my = min(max(py + vy * k, y0), y1)
                for zx, zy, zvx, zvy in zs:
                    d = max(abs(zx + zvx * k - mx), abs(zy + zvy * k - my))
                    if d < dmin:
                        dmin = d
            gd = max(abs((gx if gx is not None else mx) - mx), abs((gy if gy is not None else my) - my))
            return dmin, gd
        r, _ = risk_and_goal(want)
        if r >= self.AVOID_R:
            return want
        best = None
        for b in (0, 1, 2, 4, 8, 5, 9, 6, 10):
            r, gd = risk_and_goal(b)
            key = (0, gd) if r >= self.AVOID_R else (1, -r)
            if best is None or key < best[0]:
                best = (key, b)
        return best[1]

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        nxt = next((a for a in self.actions if a[0] >= t), None)
        if nxt is not None and not (self.approach and self.hold is not None and nxt[3] and nxt[0] - t > self.approach):
            gx, gy = nxt[1], nxt[2]
        else:
            gx, gy = hold_at(self.hold, t), hold_y_at(self.hold, t)
        bits = self._move_bits(t, px, py, gx, gy)
        if nxt is not None and nxt[0] == t and nxt[3] and not self.prev_fire:
            bits |= 16
        self.prev_fire = bool(bits & 16)
        return bits



class TimedController(PlanController):
    """Control that fires based on the time the detonating zako is destroyed (the frame each shot hits).

    shots = [{"k": zako number in order of appearance, "h": hit frame, "dx": horizontal offset, "y": firing height or None}, ...]
    For each shot, the frames for a shot to reach from the player's current height are computed from the zako's current position and per-frame movement
    (+$68 / +$6A), and it fires at the frame where "firing now hits at h". The standing position is also the zako's (expected) position at h
    plus dx. Even if the player's position or the formation's movement drifts a little, the hit (destroy) time stays as planned.
    steer: movement for luring [(frame, X, Y), ...]. Followed while not preparing to fire (from APPROACH frames before h)"""

    APPROACH = 45        # how many frames before the hit frame to move to the firing position
    FIRE_TOL = 0x180     # fire if within this of the firing position
    LATE = 4             # how many frames past the hit frame to keep trying to fire

    def __init__(self, sim, shots, steer=(), hold=None, star_at=None, frame0=0, avoid=None):
        super().__init__(sim, [tuple(w) + (False,) if len(w) == 3 else tuple(w) for w in steer], hold, star_at,
                         frame0, avoid=avoid)
        self.shots = sorted([dict(s_) for s_ in shots], key=lambda s_: s_["h"])
        self.done = set()
        self.order = []
        self.fired_log = []     # (frame, shot number)

    def _flight(self, py, zy, vy):
        """Frames until a shot fired now reaches the zako (None if it does not)"""
        # It arrives after k frames: py + SHOT_VY * k >= zy + vy * k - 0x400, that is a * k >= b. The smallest such k (1 to 59)
        a, b = SHOT_VY - vy, zy - 0x400 - py
        k = 1 if a >= b else -(-b // a) if a > 0 else 60
        return k if k < 60 and zy + vy * k > py + 0x400 else None

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
        for i in range(30):
            o = i * 0x100
            if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS and i not in self.order:
                self.order.append(i)
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        cur = None
        for i, s_ in enumerate(self.shots):
            if i in self.done:
                continue
            if t > s_["h"] + self.LATE:
                self.done.add(i)          # too late
                continue
            cur = i
            break
        bits = None
        if cur is not None:
            s_ = self.shots[cur]
            slot = self.order[s_["k"]] if s_["k"] < len(self.order) else None
            o = slot * 0x100 if slot is not None else None
            alive = o is not None and blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS
            if alive and s_["h"] - t <= self.APPROACH:
                zy, zx = struct.unpack(">HH", blk[o:o + 4])
                vx, vy = struct.unpack(">hh", blk[o + 0x68:o + 0x6C])
                kf = self._flight(py, zy, vy)
                gx_h = zx + vx * max(1, s_["h"] - t) + s_["dx"]     # stand where the zako will be at the hit frame (+ dx)
                gy = s_.get("y")
                if kf is None and gy is None:
                    gy = max(0x5000, zy - 0x1000)                  # zako is low (out of reach): move down
                bits = self._move_bits(t, px, py, gx_h, gy)
                if (kf is not None and t + kf + s_.get("c", 0) >= s_["h"] and abs(zx + vx * kf + s_["dx"] - px) <= self.FIRE_TOL
                        and not self.prev_fire):
                    bits |= 16
                    self.done.add(cur)
                    self.fired_log.append((t, cur))
            elif not alive and slot is not None:
                self.done.add(cur)        # the targeted zako is gone
        if bits is None:
            nxt = next((a for a in self.actions if a[0] >= t), None)
            if nxt is not None:
                gx, gy = nxt[1], nxt[2]
            else:
                gx, gy = hold_at(self.hold, t), hold_y_at(self.hold, t)
            bits = self._move_bits(t, px, py, gx, gy)
        self.prev_fire = bool(bits & 16)
        return bits

SHOT_OBJS = (0x105B00, 0x105C00)  # 2P normal shot objects
SLOW_SHOT_VY = 0x240              # shot speed right after contact (player +$78 = 1; normally SHOT_VY = $2C0. Movement $D0 -> $A0)


def path_runs(pts):
    """Turn the player's position at each frame [(x, y), ...] into runs of the same move [[dx, dy, frames], ...]"""
    out = []
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        d = [x1 - x0, y1 - y0]
        if out and out[-1][:2] == d:
            out[-1][2] += 1
        else:
            out.append(d + [1])
    return out


def path_points(x, y, runs):
    """The inverse of path_runs. Returns (xs, ys): the player's positions from frame 1"""
    xs, ys = [x], [y]
    for dx, dy, n in runs:
        for _ in range(n):
            x += dx
            y += dy
            xs.append(x)
            ys.append(y)
    return xs, ys


class ShotRecorder:
    """Wraps an input function fn and records the player's position at each frame and the frame and height where each shot hit
    (for PathController). A shot that touches a zako stops there and disappears a few frames later. The last height before it
    stopped and the frame after it are taken as the hit. For a shot that missed, the height and the frame after it before it
    disappeared (also when the same slot was used for the next shot). Fire inputs that gave no shot (2 at most) are not counted.
    shots = [[frame fired, frame hit, height], ...]"""

    def __init__(self, sim, fn):
        self.sim, self.fn, self.t = sim, fn, 0
        self.pts, self.pend, self.live, self.shots = [], [], {}, []

    def _end(self, a):
        f, ly, lt, stop = self.live.pop(a)
        lt, ly = stop or (lt, ly)
        self.shots.append([f, lt + 1, ly])

    def __call__(self, x):
        self.t += 1
        t = self.t
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        self.pts.append((px, py))
        for a in SHOT_OBJS:
            b = bytes(self.sim.u.mem_read(a, 0x2A))
            on, y = b[0x28] != 0, struct.unpack(">H", b[0:2])[0]
            L = self.live.get(a)
            if L is not None and (not on or y < L[1]):
                self._end(a)
                L = None
            if on and L is None:
                fs = [f for f in self.pend if 1 <= t - f <= 2]     # a shot appears 1 or 2 frames after the fire input
                if fs:
                    self.pend = [g for g in self.pend if g > fs[-1]]
                    self.live[a] = [fs[-1], y, t, None]
            elif on and L[3] is None:
                if y == L[1]:
                    L[3] = (L[2], L[1])        # stopped: it touched in the previous frame
                else:
                    L[1], L[2] = y, t
        bits = self.fn(x)
        if bits & 16:
            self.pend.append(t)
        return bits

    def finish(self):
        for a in list(self.live):
            self._end(a)
        self.shots.sort()
        return self.shots


class PathController(PlanController):
    """Control by the player's path (the position at each frame when the plan is followed from its waiting position) and the
    frame h and height yh where each shot hit (ShotRecorder). A shot is fired at the frame when, from the current height cy at
    the current shot speed v (slower right after contact), it reaches yh at h: h - 1 - (yh - cy) / v. When the player is
    lower (or slower) than the path, it fires earlier and follows the path that much ahead (the shift assumes the current gap from
    the path's height stays until the shot). From APPROACH frames before the expected shot, it goes straight to that shot's X,
    and fires within FIRE_TOL of that X, or WAIT_X frames after the expected frame. Started from the waiting position without
    contact, it moves the same as the plan. Used only in formations whose zako move the same wherever the player is
    (tss_plan_faster.WAIT_FORMS). 2026-12-16"""

    APPROACH = 6
    FIRE_TOL = 0x180
    WAIT_X = 2
    LATE = 2

    def __init__(self, sim, path, shots, star_at=None, frame0=0, avoid=False):
        super().__init__(sim, [], None, star_at, frame0, tol=0xD0, avoid=avoid, ytol=0x68)
        self.xs, self.ys = path_points(path["x"], path["y"], path["runs"])
        self.shots = sorted([list(s_) for s_ in shots])
        self.done = set()
        self.fired_log = []

    def _at(self, t):
        i = min(max(t, 1), len(self.xs)) - 1
        return self.xs[i], self.ys[i]

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        m = bytes(self.sim.u.mem_read(0x105900, 0x80))
        py, px = struct.unpack(">HH", m[0:4])
        v = SLOW_SHOT_VY if m[0x78] == 1 else SHOT_VY
        cur = None
        for i, (f, h, yh) in enumerate(self.shots):
            if i in self.done:
                continue
            tf = h - 1 - (yh - py) / v
            if t > tf + self.WAIT_X + self.LATE:
                self.done.add(i)          # too late
                continue
            cur = (i, tf, f, h, yh)
            break
        sp, gx = 0, None
        if cur is not None:
            i, tf, f, h, yh = cur
            fx, fy = self._at(f)
            ypred = py + fy - self._at(t)[1]
            sp = int(round(f - (h - 1 - (yh - ypred) / v)))
            if tf - t <= self.APPROACH:
                gx = fx
        nx, ny = self._at(t + sp + 1)
        bits = self._move_bits(t, px, py, nx if gx is None else gx, ny)
        if (cur is not None and t >= cur[1] - 0.5 and not self.prev_fire
                and (abs(px - self._at(cur[2])[0]) <= self.FIRE_TOL or t >= cur[1] + self.WAIT_X)):
            bits |= 16
            self.done.add(cur[0])
            self.fired_log.append((t, cur[0]))
        self.prev_fire = bool(bits & 16)
        return bits


def _zstate(sim):
    """2P's zako {slot: (x, y, hp, bubble)}"""
    blk = bytes(sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
    out = {}
    for i in range(30):
        o = i * 0x100
        if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS:
            y, x = struct.unpack(">HH", blk[o:o + 4])
            out[i] = (x, y, blk[o + 0x90], blk[o + 0x7C])
    return out


class _Probe:
    """Wraps PlanController and records the zako state every frame"""

    def __init__(self, sim, ctl):
        self.sim, self.ctl, self.log = sim, ctl, []
        self.me = {}          # frame -> player (x, y)

    def __call__(self, t):
        self.log.append((self.ctl.frame, _zstate(self.sim)))
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        self.me[self.ctl.frame] = (px, py)
        return self.ctl(t)


SHOT_VY = 0x2C0
SHOT_RANGES = (0x0400, 0x0600, 0x0C00, 0x1800)          # firing position: how many dots below the targeted zako (nearest first)
MAX_TRIALS = 400  # maximum candidates tried per shot
SHOT_XRANGE = None    # (x0, x1): limit the firing X to this range (stay away from screen edges. None: no limit)
SHOT_YMIN = None      # lower bound of firing Y (stay away from the bottom of the screen. None: no limit)
SHOT_DX = (0, -0x680, 0x680)              # firing position: horizontal offset from the aimed position


def _first_hit(probe_log, f):
    """After firing at frame f, the first zako whose state changes (frame, slot, state before, state after or None)"""
    prev = None
    for fr, z in probe_log:
        if prev is not None and fr > f:
            for i, st in prev.items():
                if i in z:
                    if z[i][2] < st[2] or (st[3] == 1 and z[i][3] != 1):
                        return fr, i, st, z[i]
                else:
                    return fr, i, st, None
        prev = z
    return None


def plan_shots(env: Env, ram, regs, goals, order, hold=None, star_at=None, lookahead=90, log=None, steer=()):
    """Decide shots one at a time to satisfy goals = [(k, kind, earliest frame, (earliest, latest) hit or None, stage), ...].
    kind: "pop" (pop the bubble) / "dmg" (reduce HP by 1; destroys if 1). All goals of a lower stage are satisfied before the next stage.
    For each shot, candidates are tried in order of firing frame, and taken if the first zako hit satisfies any remaining goal (of the current stage)
    (even if not the aimed zako, hitting another zako whose bubble should be popped is fine). order: slots of zako in order of appearance.
    Returns: actions (None if not decided)"""
    actions = list(steer)            # movement for luring (non-firing actions)
    meta = []                        # per shot: firing frame, position, zako hit (order of appearance), hit frame
    plan_shots.last_meta = meta
    snap = (ram, regs, 0)
    py0 = struct.unpack(">H", ram[0x5900:0x5902])[0]
    pending = list(goals)
    while pending:
        phase = min(g[4] for g in pending)
        cur = [g for g in pending if g[4] == phase]
        ram0, regs0, f0 = snap
        fires = [a[0] for a in actions if a[3]]
        lo0 = max(f0 + 2, (max(fires) + 2) if fires else 0)
        horizon = max(700 - f0, max(max(lo0, g[2]) for g in cur) + lookahead + 50 - f0)
        probe = _Probe(env.sim, PlanController(env.sim, [a for a in actions if a[0] > f0], hold, star_at, f0))
        env.step(ram0, regs0, horizon, probe)
        py_now = struct.unpack(">H", ram0[0x5900:0x5902])[0]
        cands = []
        for g in cur:
            slot = order[g[0]] if g[0] < len(order) else None
            s0 = max(lo0, g[2])
            # skip while the aimed zako has not appeared or cannot be shot (with bubble for popping, without bubble for reducing HP)
            for fr_, z_ in probe.log:
                if fr_ < s0:
                    continue
                zz = z_.get(slot)
                if zz is not None and ((zz[3] == 1) if g[1] == "pop" else (zz[3] != 1)):
                    s0 = fr_
                    break
            for f in range(s0, s0 + lookahead, 2):
                zf = probe.log[f - f0 - 1][1].get(slot) if 0 <= f - f0 - 1 < len(probe.log) else None
                if zf is None:
                    continue
                # firing height: 10, 16, 24, 32 dots below the zako (closer hits sooner and makes rapid fire easier under the 2-shots-at-once limit),
                # and the current position (None). Tried nearest first
                yos = [max(0x5000, zf[1] - dy_) for dy_ in SHOT_RANGES] + [None]
                for yi, yo in enumerate(yos):
                    pyu = py_now if yo is None else yo
                    hitx = None
                    for kk in range(1, 50):
                        z = probe.log[f + kk - f0 - 1][1].get(slot) if 0 <= f + kk - f0 - 1 < len(probe.log) else None
                        if z is None:
                            break
                        if pyu + SHOT_VY * kk >= z[1] - 0x400:
                            hitx = z[0]
                            break
                    if hitx is None:
                        continue
                    # horizontal offset: directly below, 3 dots, 6.5 dots (the shot hitbox ±4 dots is wider than the player's ±2 dots,
                    # so a zako can be hit from an offset position without touching it)
                    for dx in SHOT_DX:
                        cands.append((f, yi, hitx + dx, yo))
        # exclude positions that cannot be reached by the firing frame (the player moves $D0 per frame)
        px_now = struct.unpack(">H", ram0[0x5902:0x5904])[0]
        cands = [c for c in set(cands)
                 if max(abs(c[2] - px_now), abs(c[3] - py_now) if c[3] is not None else 0)
                 <= (c[0] - f0) * PlanController.SPEED + 0x200
                 and (SHOT_XRANGE is None or SHOT_XRANGE[0] <= c[2] <= SHOT_XRANGE[1])
                 and (SHOT_YMIN is None or c[3] is None or c[3] >= SHOT_YMIN)]
        cands.sort(key=lambda c: (c[0], c[1], c[2]))
        chosen = None
        for f, _, x, yo in cands[:MAX_TRIALS]:
            trial = actions + [(f, x, yo, True)]
            probe = _Probe(env.sim, PlanController(env.sim, [a for a in trial if a[0] > f0], hold, star_at, f0))
            # advance to the firing frame, then 8 frames at a time until the first zako hit is decided
            r_, g_ = env.step(ram0, regs0, f - f0 + 1, probe)
            h = None
            for _ in range(6):
                r_, g_ = env.step(r_, g_, 8, probe)
                h = _first_hit(probe.log, f)
                if h is not None:
                    break
            if h is None:
                continue
            fr, slot, before, after = h
            if slot not in order:
                continue
            k = order.index(slot)
            for g in cur:
                if g[0] != k or fr < g[2]:
                    continue
                if g[1] == "pop" and not (before[3] == 1 and after is not None and after[2] == before[2]):
                    continue
                if g[1] == "dmg" and not (before[3] != 1 and (after is None or after[2] == before[2] - 1)):
                    continue
                if g[3] is not None and not (g[3][0] <= fr <= g[3][1]):
                    continue
                chosen = (f, x, yo, g, fr)
                break
            if chosen:
                break
        if not chosen:
            if log:
                log(f"    no shot for phase {phase} goals {[(g[0], g[1]) for g in cur]} (from {lo0})")
            return None
        f, x, yo, g, fr = chosen
        actions = actions + [(f, x, yo, True)]
        meta.append({"f": f, "x": x, "y": yo, "k": g[0], "hit": fr})
        pending.remove(g)
        r2, g2 = env.step(ram0, regs0, f - f0,
                          PlanController(env.sim, [a for a in actions if a[0] > f0], hold, star_at, f0))
        snap = (r2, g2, f)
        if log:
            log(f"    #{g[0]} {g[1]}: fire {f} at x {x:04x}, hit {fr}")
    return actions


def _perfect_frame(env: Env, ram, regs, acts, hold, star_at, frames=900):
    """Frame at which the perfect bonus ($10D22C) was added"""
    ctl = PlanController(env.sim, acts, hold, star_at)
    r, g = ram, regs
    for t in range(0, frames, 3):
        r, g = env.step(r, g, 3, ctl)
        if r[S2 + 0x22C] != ram[S2 + 0x22C]:
            return t + 3
    return None


PRE_WINDOW = None     # how many frames before the destroy time to allow shots into the detonating zako (None: any time)


def realize_planned(env: Env, ram, regs, window, hold=None, star=False, pop_order=(), order=None, log=None, steer=(),
                    det_tol=3, lookahead=90):
    """Turn a stage A' window into a shot sequence with plan_shots, run to the end and check for a perfect.
    det_tol: how many frames before/after the window's t the detonating zako may be hit (tss_plan_faster.py widens it when no shot fits).
    lookahead: plan_shots' frame range for finding one shot. Returns: plan dict (None if none)"""
    t, k, preps, hp_k, delay = window
    star_at = 1 if star else None
    goals = []
    for j in pop_order:
        goals.append((j, "pop", 1, None, 0))
    pre_now = [(j, a) for j, a in preps] if delay == 0 else []
    for j, a in pre_now:
        if a == 0:
            if j not in pop_order:
                goals.append((j, "pop", 1, None, 0))
        else:
            goals += [(j, "dmg", 1, None, 0)] * a
    # shots into the detonating zako may be early (easy to hit while the zako comes down from above, and do not overlap the luring timing)
    pre_from = 1 if PRE_WINDOW is None else max(1, t - PRE_WINDOW)
    goals += [(k, "dmg", pre_from, None, 0)] * (hp_k - 1)
    goals.append((k, "dmg", max(1, t - 50), (t - det_tol, t + det_tol), 1))
    if delay:
        for j, a in preps:
            n_ = 1 if a == 0 else a
            goals += [(j, "pop" if a == 0 else "dmg", t - 10, (t + 1, t + delay + 3), 2)] * n_
    acts = plan_shots(env, ram, regs, goals, order, hold=hold, star_at=star_at, log=log, steer=steer, lookahead=lookahead)
    if acts is None:
        return None
    ctl = PlanController(env.sim, acts, hold, star_at)
    life0 = ram[S2 + 0x14]
    hurt = []

    def watch(t_):
        if bytes(env.sim.u.mem_read(0x100000 + S2 + 0x14, 1))[0] < life0 and not hurt:
            hurt.append(ctl.frame)
        return ctl(t_)
    perfect, n, c, _ = env.run_to_end(ram, regs, max_frames=900, chunk=15, p2_input=watch)
    if hurt and perfect:
        # do not use plans that get hit (stunned and unable to move) before the perfect is decided
        bonus_at = _perfect_frame(env, ram, regs, acts, hold, star_at)
        if bonus_at is None or hurt[0] <= bonus_at:
            perfect = False
            if log:
                log(f"    hurt at {hurt[0]} before the perfect ({bonus_at})")
    if log:
        log(f"    plan of {len(acts)} shots: perfect={perfect} ({c}/{n})")
    if not perfect:
        return None
    timed = to_timed(env, ram, regs, plan_shots.last_meta, order, steer, hold, star_at, log=log)
    return {"actions": [list(a) for a in acts], "hold": hold, "star": star, "avoid": AVOID, "approach": PLAN_APPROACH, "timed": timed,
            "window": [t, k, [list(p) for p in preps], hp_k, delay]}


# ---------------------------------------------------------------------------------------------
# Estimating explosion chains to pick luring candidates quickly (without the simulator)
#
# A destroyed zako becomes a blast 8 frames later (hitbox ±14 dots for 3 frames, then ±8 dots for 18 frames),
# dealing damage equal to "the exploded zako's original HP" to zako it touches. Zako hitboxes are ±3 dots.

BLAST = ((8, 11, 0x1100), (11, 29, 0x0B00))     # (frame range from blast start, maximum distance from center)
# The blast inherits half (arithmetic right shift) of the destroyed zako's velocity (+$0C is Y, +$0E is X) and keeps moving (inertia).
# The faster the formation, the more the blast drifts, so the estimate also moves it at half the velocity at destruction. False gives the old stationary-blast estimate.
BLAST_INERTIA = True


def record_traj(env: Env, ram, regs, frames, inner=None, pop_all=False, star=False):
    """{frame: {slot: (x, y, hp, bubble)}} when run with no input (with inner's control)"""
    base_inj = {1: [(0x100000 + S2 + 0x510, 1)]} if star else {}
    mon = Monitor(env.sim, base_inj, inner, pop_on_seen=pop_all)
    log = []

    class _P:
        def __call__(self_, t):
            r = mon(t)
            log.append(_zstate(env.sim))
            return r
    env.step(ram, regs, frames, _P())
    return {i + 1: z for i, z in enumerate(log)}, mon


def chain_estimate(traj, t0, trig):
    """Set of slots destroyed by explosions when slot trig is destroyed at t0 (estimate)"""
    dead = {trig: t0}
    dmg = {}
    queue = [(t0, trig)]
    hp0 = {}
    for f in sorted(traj):
        for i, z in traj[f].items():
            hp0.setdefault(i, z[2])
    while queue:
        queue.sort()
        te, e = queue.pop(0)
        he = hp0.get(e, 1)
        if traj.get(te, {}).get(e) is None and e != trig:
            pass
        pos = None
        for f in range(te, te - 4, -1):
            if e in traj.get(f, {}):
                pos = traj[f][e][:2]
                break
        if pos is None:
            continue
        vx = vy = 0
        if BLAST_INERTIA:
            # the blast keeps moving at half the movement (= velocity) of the frame just before destruction
            for f in range(te, te - 4, -1):
                a0, a1 = traj.get(f, {}).get(e), traj.get(f - 1, {}).get(e)
                if a0 and a1:
                    vx, vy = (a0[0] - a1[0]) >> 1, (a0[1] - a1[1]) >> 1
                    break
        hit = set()
        for a, b, r in BLAST:
            for f in range(te + a, te + b):
                bx, by = pos[0] + vx * (f - te), pos[1] + vy * (f - te)
                for j, z in traj.get(f, {}).items():
                    if j in dead or j in hit:
                        continue
                    if abs(z[0] - bx) <= r and abs(z[1] - by) <= r:
                        hit.add(j)
                        if z[3] == 1:
                            continue           # has a bubble: only the bubble pops (assumed)
                        dmg[j] = dmg.get(j, 0) + he
                        if dmg[j] >= z[2]:
                            dead[j] = f
                            queue.append((f, j))
    return dead


def chain_score(traj, step=3):
    """Largest (number destroyed, t, slot) of the chain estimates for destroying each zako at each frame. Also returns the total count"""
    allz = set()
    for z in traj.values():
        allz |= set(z)
    best = (0, None, None)
    hits = 0
    for t in range(1, max(traj) - 30, step):
        for i, z in traj[t].items():
            if z[3] == 1:
                continue
            d = chain_estimate(traj, t, i)
            if len(d) > best[0]:
                best = (len(d), t, i)
                hits = 0
            if len(d) == best[0]:
                hits += 1
    return best + (hits,), len(allz)


def to_timed(env: Env, ram, regs, meta, order, steer, hold, star_at, log=None):
    """Turn the result of plan_shots (steps written by firing frame) into steps based on hit frames (TimedController)
    and check in the simulator. If it gives a perfect and no hit before that, {"shots", "steer", "perfect_at"}. Otherwise None"""
    acts = [(m["f"], m["x"], m["y"], True) for m in meta] + list(steer)
    probe = _Probe(env.sim, PlanController(env.sim, acts, hold, star_at))
    env.step(ram, regs, max(m["hit"] for m in meta) + 2, probe)
    zpos = {fr: z for fr, z in probe.log}
    shots = []
    for m in meta:
        slot = order[m["k"]]
        z = None
        for fr in (m["hit"], m["hit"] - 1, m["hit"] - 2):
            z = zpos.get(fr, {}).get(slot)
            if z:
                break
        if z is None:
            return None
        # actual player position when firing (may differ from the planned position, e.g. stopped by a wall or avoiding zako)
        mx, my = probe.me.get(m["f"], (m["x"], m["y"]))
        # difference c between the frames-to-reach predicted at firing and the actual (hit frame - firing frame)
        zf, zf1 = zpos.get(m["f"], {}).get(slot), zpos.get(m["f"] - 1, {}).get(slot)
        c = 0
        if zf and zf1:
            kf = TimedController._flight(None, my, zf[1], zf[1] - zf1[1])
            if kf is not None:
                c = (m["hit"] - m["f"]) - kf
        shots.append({"k": m["k"], "h": m["hit"], "dx": mx - z[0], "y": my if m["y"] is not None else None, "c": c})
    st = [(a[0], a[1], a[2]) for a in steer]
    ctl = TimedController(env.sim, shots, st, hold, star_at)
    life0 = ram[S2 + 0x14]
    r, g = ram, regs
    hurt = bonus = None
    for t in range(0, 900, 3):
        r, g = env.step(r, g, 3, ctl)
        if hurt is None and r[S2 + 0x14] < life0:
            hurt = t + 3
        n_, c_, st_ = env.counts(r)
        if st_ != 0 and not env.zako(r):
            if n_ > 0 and c_ + 1 == n_:
                bonus = t + 3
            break
    ok = bonus is not None and (hurt is None or hurt > bonus)
    if log:
        log(f"    timed version: {'perfect' if ok else 'NG'} (over {bonus}, hurt {hurt}, fired {ctl.fired_log})")
    return {"shots": shots, "steer": st, "perfect_at": bonus} if ok else None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rom", required=True)
    ap.add_argument("--bios", default=None)
    ap.add_argument("--record", required=True, help="match record (the round state is used as the base)")
    ap.add_argument("--frame", type=int, default=None, help="frame of the record used as the base (default: start of the round)")
    ap.add_argument("--script", type=int, default=0)
    ap.add_argument("--dir", type=int, default=0)
    ap.add_argument("--px", type=lambda v: int(v, 0), default=0xB400)
    ap.add_argument("--step", type=int, default=2)
    a = ap.parse_args()
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from tss_sim import GameSim
    from tss_record import read_records
    sim = GameSim(a.rom, a.bios)
    base = None
    for r in read_records(a.record):
        if r.ram is None or r.regs is None:
            continue
        if r.ram[0x2528] and r.ram[0x5928] and (a.frame is None or r.frame >= a.frame):
            base = r
            break
    env = Env(sim)
    ram = env.start_script(base.ram, a.script, a.dir, px=a.px, py=0x5800)
    res = find_triggers(env, ram, base.regs, step=a.step, log=lambda s: print(s, flush=True))
    ok = [x for x in res if x[4]]
    print(f"script {a.script} dir {a.dir}: {len(ok)} / {len(res)} (t, zako) pairs give a perfect")


if __name__ == "__main__":
    main()
