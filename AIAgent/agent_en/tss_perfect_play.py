#!/usr/bin/env python3
"""
Twinkle Star Sprites  running formation perfect plans for 2P in the actual game (MAME)

Uses the plans found by tss_perfect.py (perfect/tss_perfect_lib.json) from tss_p2_agent.py.

  - Normal: when a formation starts on 2P's side (the script position $10D504 returns to the start of the script), if there is a plan for that script and direction
          and the formation speed ($10D50B) is the same as when the plan was made, move and fire as planned.
          When something dangerous other than the formation (reaper, sent attack, boss, etc.) is near, abandon the plan and return to normal evasion.
  - Demo (--perfect-demo, Lua CONFIG.perfect_demo = true): on the practice ROM etc., spawn formations that have plans on the 2P side
          in order (by rewriting RAM) and run the plans. Shows the result (whether the game awarded the perfect bonus).

Plan types (the library's "type"):
  "shoot" : just fire at one zako (ShootController; results of the old search)
  "seq"   : sequence of shot steps (SequenceController; preparation, bubble popping, etc.)
  "act"   : fire from fixed positions at fixed frames, and move to fixed positions for luring (PlanController; results of the luring search)
  "timed" : plans written as "which zako each shot hits, at which frame" (TimedController). The firing frame is
            decided on the spot from the frames the shot takes to reach (based on the time the detonating zako is destroyed)
All plans are written in frames counted one at a time from the state where the formation starts.
"""
import copy
import json
import struct
import time
from typing import List, Optional, Tuple

import tss_perfect as P

S2 = 0xD000
SCRIPT_PTR = S2 + 0x504     # current script position (long)
MARK, MARK_VAL = S2 + 0xFF, 0xA5   # marker for formations spawned in the demo ($10D0FF; unused by the game)
BONUS = S2 + 0x22C          # attack acceleration value. +10 on a perfect
LOGIC = 0xBB0A               # number of game logic runs (word; does not increase on slowed-down frames)
LOGIC_CAP = 59999           # cap of the in-game time (999.98 s). After it stops there, count frames instead (PerfectPlayer._logic)
LIFE = S2 + 0x14
LIFE1 = 0xC014              # 1P's life (used to judge the end of a round)
SPEED = S2 + 0x50B
DOT = 128
import tss_speeds as SPD
import tss_attack_formula as AF
from tss_start_survey import StartSurvey


def attack_level(hits):
    """Level of an attack the chain sends (docs/zako_and_blasts.md. Hits 2-5: 1, 6-10: 2, 11-15: 3, 16 or more: 4).
    Its health is the level + 1"""
    return 1 if hits <= 5 else (2 if hits <= 10 else (3 if hits <= 15 else 4))


class RamShim:
    """Controllers read and write memory with sim.u.mem_read / mem_write. This replaces that with the RAM received from MAME"""

    class _U:
        def __init__(self, outer):
            self.o = outer

        def mem_read(self, addr, n):
            a = addr - 0x100000
            if 0 <= a and a + n <= len(self.o.ram):
                return self.o.ram[a:a + n]
            return bytes(n)

        def mem_write(self, addr, data):
            self.o.writes.append((addr, bytes(data)))

    def __init__(self):
        self.ram = bytes(0x10000)
        self.writes: List[Tuple[int, bytes]] = []
        self.u = RamShim._U(self)


class LureController:
    """After detonation, move to the position (goal) that diverts the aim of incoming attacks to the screen edge. No shots.
    After leave_at (plan frame), head to the next formation's waiting position (wait) (to be in time for the next formation).
    Reads 2P's player position with sim.u.mem_read (RamShim in actual matches, the simulator in lookahead)"""
    TOL = 0x180

    def __init__(self, sim, goal, wait=None, leave_at=None):
        self.sim, self.goal, self.wait, self.leave_at, self.frame = sim, goal, wait, leave_at, 0

    def __call__(self, t):
        self.frame = t
        y, x = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        gx, gy = self.wait if (self.wait is not None and self.leave_at is not None and t >= self.leave_at) else self.goal
        b = 0
        if gx > x + self.TOL:
            b |= 8
        elif gx < x - self.TOL:
            b |= 4
        if gy > y + self.TOL:
            b |= 1
        elif gy < y - self.TOL:
            b |= 2
        return b


class _LureStop(Exception):
    pass


def no_input(sim):
    """The value to pass as the 1P input of a lookahead when 1P presses nothing (an integer for simulators that accept one, so
    that Python is not called every frame)"""
    return 0 if getattr(sim, "FAST_INPUTS", False) else (lambda _i: 0)


class OneShotController(P.PlanController):
    """Control for the one-shot move (ONE_SHOT): shoot exactly one zako of the formation. Pick one target (low health,
    and near the spot a shot fired now would meet it) and keep it until it dies or leaves. Move under it and fire only
    while fewer shots are in the air than its health (at most 2). With health 1 only one shot is in the air, so a second
    zako is never shot. Once a zako is lost outside the chain (came - blast kills - alive goes up: done), stop firing and
    stay put, moving away from zako. With column, pick no target: move to that X, stay there, and fire when a shot fired
    now would hit a zako (zako coming in fast on a slant cannot be chased, so wait on their way).
    Reads with sim.u.mem_read (RamShim in a real match, the simulator in a look-ahead)"""
    AIM_TOL = 0x180

    def __init__(self, sim, column=None, lost0=0):
        super().__init__(sim, [], None, avoid=True)
        self.column, self.lost0, self.done, self.fired, self.target = column, lost0, False, 0, None

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        rd = self.sim.u.mem_read
        came, chain = rd(0x100000 + S2 + 0x50E, 2)
        blk = rd(0x100000 + P.P2F, 30 * 0x100)
        live = P.mask_slots(P.zako_mask(blk, 0))
        if came - chain - len(live) > self.lost0:
            self.done = True
        py, px = struct.unpack(">HH", rd(0x105900, 4))
        if self.done or not live:
            self.prev_fire = False
            return self._move_bits(t, px, py, px, py)
        zs, aim = {}, {}
        for k in live:
            o = k * 0x100
            zy, zx = struct.unpack_from(">HH", blk, o)
            vx, vy = struct.unpack_from(">hh", blk, o + 0x68)
            zs[k] = (zx, zy, vx, vy, blk[o + 0x90])
            kf = P.TimedController._flight(None, py, zy, vy)
            if kf is not None:
                aim[k] = zx + vx * kf
        fly = lambda: sum(1 for a in P.SHOT_OBJS if rd(a + 0x28, 1)[0])      # shots in the air (counted only when it could fire)
        if self.column is not None:
            bits = self._move_bits(t, px, py, self.column, None)
            hp = [] if self.prev_fire else [zs[k][4] for k, gx in aim.items() if abs(gx - px) <= self.AIM_TOL]
            if hp and fly() < min(2, max(1, max(hp))):
                bits |= 16
                self.fired += 1
            self.prev_fire = bool(bits & 16)
            return bits
        if self.target not in aim:
            self.target = min(aim, key=lambda k: (max(1, zs[k][4]), abs(aim[k] - px))) if aim else None
        if self.target is None:
            zx, zy = min(((z[0], z[1]) for z in zs.values()), key=lambda z: abs(z[0] - px))
            self.prev_fire = False
            return self._move_bits(t, px, py, zx, max(0x5000, zy - 0x1000))
        gx = aim[self.target]
        bits = self._move_bits(t, px, py, gx, None)
        if abs(gx - px) <= self.AIM_TOL and not self.prev_fire and fly() < min(2, max(1, zs[self.target][4])):
            bits |= 16
            self.fired += 1
        self.prev_fire = bool(bits & 16)
        return bits


class SpawnShotController(P.PlanController):
    """Control for the spawn shot (FEVER_SPAWN). All zako of a formation group are made on top of each other at the spawn
    point (outside the top of the screen) and leave onto their path one at a time. Killing one that has just left, near
    the spawn point, lets its blast catch the rest still waiting there.
    targets = [(frame to start firing, X to fire at, shots, Y to fire at or None), ...] (frames since the plan start +
    PLAN_LEAD, the same count as plan_bits; with Y None, do not move up or down). In order: move to the spot, and from the
    start frame fire the given number of shots while the X is lined
    up and fewer than 2 shots are in the air (give up when still not fired LATE frames later). When all are through
    (done), stop firing and stay put, moving away from zako.
    killed: a zako was lost outside the chain (came - blast kills - alive went up: it was shot). With lost0 None, the
    value at the first state is the base; once the next formation starts, 0 is the base.
    Reads with sim.u.mem_read (RamShim in a real match, the simulator in a look-ahead)"""
    AIM_TOL = 0x180
    LATE = 4

    def __init__(self, sim, targets, frame0=0, lost0=0):
        super().__init__(sim, [], None, frame0=frame0, avoid=True)
        self.targets, self.lost0 = [tuple(g) for g in targets], lost0
        self.k, self.n, self.done, self.killed, self.fired, self.came_last = 0, 0, False, False, 0, 0

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        rd = self.sim.u.mem_read
        came, chain = rd(0x100000 + S2 + 0x50E, 2)
        alive = len(P.mask_slots(P.zako_mask(rd(0x100000 + P.P2F, 30 * 0x100), 0)))
        if self.lost0 is None:
            self.lost0 = came - chain - alive       # the value at the first state is the base
        elif came < self.came_last:
            self.lost0 = 0              # the next formation started (came and blast kills went back to 0)
        self.came_last = came
        if came - chain - alive > self.lost0:
            self.killed = True
        py, px = struct.unpack(">HH", rd(0x105900, 4))
        while self.k < len(self.targets):
            tf, _x, hp, _y = self.targets[self.k]
            if self.n >= hp or t > tf + self.LATE + 2 * (hp - 1):
                self.k, self.n = self.k + 1, 0
                continue
            break
        if self.k >= len(self.targets):
            self.done = True
            self.prev_fire = False
            return self._move_bits(t, px, py, px, py)
        tf, gx, hp, gy = self.targets[self.k]
        bits = self._move_bits(t, px, py, gx, gy)
        if (t >= tf and abs(gx - px) <= self.AIM_TOL and not self.prev_fire
                and sum(1 for a in P.SHOT_OBJS if rd(a + 0x28, 1)[0]) < 2):
            bits |= 16
            self.n += 1
            self.fired += 1
        self.prev_fire = bool(bits & 16)
        return bits


class EvadeController(P.PlanController):
    """Control that keeps evading without firing (the "evade without firing" rescue before aborting). Heads to goal = (X, Y) (None: stay),
    avoiding directions that approach dangerous objects. No shots.
    When the chain is already progressing and the remaining zako will be destroyed by blasts (no need to fire), stay away from zako and attacks and wait for the chain to end.
    Choosing a direction: look at the 9 directions LOOK frames ahead (objects advance at their current movement +$68 / +$6A), and among the directions
    that do not get too close to any object (formation zako: AVOID_R, others: AVOID_ATT), take the one that gets closest to goal.
    If all get too close, the one that gets farthest away"""
    KINDS = (1, 2, 3, 5, 9, 10, 11, 12, 20, 21, 22, 23)   # formation zako, reapers, sent attacks, boss-related
    AVOID_ATT = 0xA00         # avoid directions that come closer than this to the center of attacks etc. (10 dots; some attacks have large hitboxes)
    LOOK = 12

    def __init__(self, sim, goal=None):
        super().__init__(sim, [], [(0, goal[0], goal[1])] if goal else None, avoid=True)
        self.goal = goal

    def __call__(self, _t):
        self.frame += 1
        self.prev_fire = False
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        core = getattr(self.sim, "core", None) if P.AVOID_C else None
        if core is not None and hasattr(core, "avoid_pick"):
            gx, gy = self.goal if self.goal else (-1, -1)
            return core.avoid_pick(1, px, py, gx, gy, 0, self.SPEED, self.LOOK, self.AVOID_R, self.AVOID_ATT, self.FIELD,
                                   P.ZAKO_KINDS, self.KINDS)
        gx, gy = self.goal if self.goal else (px, py)
        blk = bytes(self.sim.u.mem_read(0x100000 + P.P2F, 30 * 0x100))
        objs = []
        for i in range(30):
            o = i * 0x100
            k = blk[o + 0x7B]
            if blk[o + 0x28] and k in self.KINDS:
                y, x = struct.unpack(">HH", blk[o:o + 4])
                vx, vy = struct.unpack(">hh", blk[o + 0x68:o + 0x6C]) if k != 5 else (0, 0)
                objs.append((x, y, vx, vy, self.AVOID_R if k in P.ZAKO_KINDS else self.AVOID_ATT))
        sp = self.SPEED
        x0, x1, y0, y1 = self.FIELD
        best = None
        for b in (0, 1, 2, 4, 8, 5, 9, 6, 10):
            vx = (sp if b & 8 else 0) - (sp if b & 4 else 0)
            vy = (sp if b & 1 else 0) - (sp if b & 2 else 0)
            margin = 1 << 30
            for kf in range(1, self.LOOK + 1):
                mx = min(max(px + vx * kf, x0), x1)
                my = min(max(py + vy * kf, y0), y1)
                for ox, oy, ovx, ovy, r in objs:
                    d = max(abs(ox + ovx * kf - mx), abs(oy + ovy * kf - my)) - r
                    if d < margin:
                        margin = d
            mx = min(max(px + vx * self.LOOK, x0), x1)
            my = min(max(py + vy * self.LOOK, y0), y1)
            gd = max(abs(gx - mx), abs(gy - my))
            key = (0, gd, -margin) if margin >= 0 else (1, -margin, gd)
            if best is None or key < best[0]:
                best = (key, b)
        return best[1]


class RobustPlanController(P.PlanController):
    """Same as PlanController, but if a firing frame is skipped (due to Python delays), it still fires within 2 frames"""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fired = set()

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        nxt = next((a for a in self.actions if a[0] >= t), None)
        due = next((a for a in self.actions if a[3] and a[0] <= t <= a[0] + 2 and a[0] not in self.fired), None)
        if nxt is not None and not (self.approach and self.hold is not None and nxt[3] and nxt[0] - t > self.approach):
            gx, gy = nxt[1], nxt[2]
        else:
            gx, gy = P.hold_at(self.hold, t), P.hold_y_at(self.hold, t)
        bits = self._move_bits(t, px, py, gx, gy)
        if due is not None and not self.prev_fire:
            bits |= 16
            self.fired.add(due[0])
        self.prev_fire = bool(bits & 16)
        return bits

    def finished(self, t):
        return all(a[0] < t for a in self.actions if a[3])


class HpAwareShootController(P.ShootController):
    """Same as ShootController, but does not fire when our shots already in flight (up to 2 normal shots) are enough for
    the target zako's remaining HP.
    Plans from the old search ("shoot"; e.g. formation 2 plans at speed 10 or more) assume zako with HP 5 and keep firing every other frame
    until the target is destroyed. When the zako come with HP 1, after the first shot destroyed the target and detonated, the shots in flight destroyed the next zako in the column,
    and there was no perfect (MAME tests 2026-12-02 to 03: 12 of 16 times for formation 2 at speed 10 or more)"""
    SHOTS = (0x105B00, 0x105C00)     # 2P's normal shot objects

    def __call__(self, _t: int) -> int:
        bits = super().__call__(_t)
        if not (bits & 16):
            return bits
        slot = self.target
        if self.by_order:
            if self.target >= len(self.order):
                return bits
            slot = self.order[self.target]
        m = bytes(self.sim.u.mem_read(0x100000 + P.P2F + slot * 0x100, 0x100))
        if not (m[0x28] and m[0x7B] in P.ZAKO_KINDS):
            return bits
        need = m[0x90] + (1 if m[0x7C] == 1 else 0)          # with a bubble, one more shot is needed to pop it
        flying = sum(1 for a in self.SHOTS if bytes(self.sim.u.mem_read(a + 0x28, 1))[0])
        if flying >= need:
            bits &= ~16
            self.prev_fire = False
            if self.inputs:
                self.inputs[-1] = bits
        return bits


# --- shifting shot times -------------------------------------------------------------------------
# List the plan's "shots still to fire", and shift the times of selected shots a few frames earlier or later.
# Used by: the rescue before aborting (PerfectPlayer._rescue; shift later by the time spent dodging, or slightly earlier/later).
# Can also be used by processing that changes how the chain happens by changing shot times (e.g. avoiding normal attacks getting caught up).
#   "act"  (RobustPlanController / PlanController): frame of the firing actions (frame, X, Y, True) in actions.
#           Moving to that position also follows the shifted time
#   "timed" (TimedController): hit frame h in shots (the firing frame is decided on the spot from the frames for the shot to reach)
#   "shoot" / "seq": cannot be shifted (plan_shots returns an empty list)
def plan_shots(ctl, t):
    """Shots ctl will fire [(number, frame)] (in frame order). The number is passed to shift_shots.
    The frame is the firing frame for act and the hit frame for timed. Shots that should have been fired before t (already fired) are not included"""
    if isinstance(ctl, P.TimedController):
        return sorted(((i, s_["h"]) for i, s_ in enumerate(ctl.shots) if i not in ctl.done and s_["h"] + ctl.LATE >= t),
                      key=lambda x: x[1])
    if isinstance(ctl, P.PlanController):
        fired = getattr(ctl, "fired", set())
        return [(i, a[0]) for i, a in enumerate(ctl.actions) if a[3] and a[0] >= t and a[0] not in fired]
    return []


def shift_shots(ctl, ids, delta, t=None):
    """Shift the shots with plan_shots numbers ids of ctl (a copy) by delta frames (positive = later). Modifies ctl.
    True if shifted. If the shifted time would be t or earlier, or overlap an already-fired mark, does nothing and returns False"""
    ids = set(ids)
    if not ids or not delta:
        return False
    if isinstance(ctl, P.TimedController):
        if t is not None and any(ctl.shots[i]["h"] + delta <= t for i in ids):
            return False
        for i in ids:
            ctl.shots[i] = dict(ctl.shots[i], h=ctl.shots[i]["h"] + delta)
        return True
    if isinstance(ctl, P.PlanController):
        fired = getattr(ctl, "fired", set())
        new = []
        for i, a in enumerate(ctl.actions):
            if i in ids:
                f = a[0] + delta
                if (t is not None and f <= t) or f in fired:
                    return False
                a = (f,) + tuple(a[1:])
            new.append(a)
        # swap without re-sorting so that the numbers (list positions) do not change (PlanController selects the next action as "the first
        # whose frame is t or more", so shifts that would make list order and frame order disagree are not used)
        if any(new[j][0] > new[j + 1][0] for j in range(len(new) - 1)):
            return False
        ctl.actions = new
        return True
    return False


def entry_shot_targets(entry, char=None):
    """The shot_targets used for that character. The order in which zako appear (the indices of zako appearing at nearly the same frame) can
    change with the character; where it differs from the shot_targets found with character 3, the character's own list is in
    "shot_targets_by_char" (tss_shot_targets.py chars)"""
    by = entry.get("shot_targets_by_char")
    if by and char is not None:
        tg = by.get(str(PerfectPlayer.CHAR_ALIAS.get(char, char)))
        if tg is not None:
            return tg
    return entry.get("shot_targets")


def shot_char(pp):
    """The character used for the shot targets (entry_shot_targets). In formations with even health and during fever, character
    3's shot_targets are used (None). shot_targets_by_char were made from the start of normal formations and do not fit these
    formations, whose zako appear in a different order; many plans failed from the unshifted start (2026-12-11). The same goes
    for orb formations (cur_orb: shots do not affect the zako that became the orb, so the targets shift; 318 cases failed in
    the simulator, and 304 of them succeed with character 3's shot_targets. 2026-12-11).
    pp: PerfectPlayer (or something with the same attributes)"""
    if getattr(pp, "cur_even", False) or getattr(pp, "cur_fever", False) or getattr(pp, "cur_orb", False):
        return None
    return getattr(pp, "agent_char", None)


def shift_shot_targets(entry, ctl, t, used, ids, delta, char=None):
    """Return a copy of the plan in which the times of shot_targets (used by _filter_fire: each shot's target and the HP before firing) are also
    shifted to match the shifted shots. Unused shot_targets and shots still to fire (plan_shots) are matched one to one in frame order
    (if the counts differ, from the front up to the smaller count). char: the character (entry_shot_targets)"""
    tg = entry_shot_targets(entry, char)
    if not tg:
        return entry
    shots = [i for i, _f in plan_shots(ctl, t)]
    rest = sorted((j for j in range(len(tg)) if j not in used), key=lambda j: tg[j][0])
    e = dict(entry)
    tg2 = [list(x) for x in tg]
    for i, j in zip(shots, rest):
        if i in ids:
            tg2[j][0] += delta
    e["shot_targets"] = tg2
    e.pop("shot_targets_by_char", None)          # the shifted copy holds only this character's list
    return e


def _hold(h):
    return [tuple(w) for w in h] if isinstance(h, list) else h


def make_controller(entry, sim, demo=False, robust=False):
    """Make a controller (t -> input bits) from one plan in the library.
    The write that treats a star coin as collected (star) is done only in demo (unusable in normal matches)"""
    typ = entry["type"]
    star_at = entry.get("star_at") if demo else None
    if typ == "shoot":
        cls = HpAwareShootController if robust else P.ShootController
        return cls(sim, entry["target"], entry["start"], entry["tol"], by_order=True, star_at=star_at)
    if typ == "seq":
        return P.SequenceController(sim, [tuple(s) for s in entry["steps"]], entry["tol"], _hold(entry["hold"]),
                                    star_at, lead=entry.get("lead", False))
    if typ == "act":
        cls = RobustPlanController if robust else P.PlanController
        return cls(sim, [tuple(a) for a in entry["actions"]], _hold(entry["hold"]), star_at,
                   avoid=entry.get("avoid", False), approach=entry.get("approach"), ytol=entry.get("ytol"))
    if typ == "timed":
        return P.TimedController(sim, entry["shots"], [tuple(w) for w in entry.get("steer", [])], _hold(entry["hold"]),
                                 star_at, avoid=entry.get("avoid", True))
    raise ValueError(typ)



MIRROR_SUM = 0x16800     # left- and right-facing formations are (nearly) mirror-symmetric about the center of 2P's field X = $B400 (x0 + x1 = $16800)


def _mx(x):
    return None if x is None else MIRROR_SUM - x


def _mhold(h):
    if h is None:
        return None
    if isinstance(h, int):
        return _mx(h)
    return [[w[0], _mx(w[1])] + list(w[2:]) for w in h]


def mirror_entry(entry):
    """Mirror a plan left-right (for the same formation in the other direction). The order zako appear is the same on both sides.
    Rounding differences can make left and right not perfectly symmetric, so check in the simulator before use"""
    e = json.loads(json.dumps(entry))
    e["px"] = _mx(e.get("px", 0xB400))
    typ = e["type"]
    if typ == "seq":
        e["hold"] = _mhold(e["hold"])
    elif typ == "act":
        e["actions"] = [[a[0], _mx(a[1]), a[2], a[3]] for a in e["actions"]]
        e["hold"] = _mhold(e["hold"])
    elif typ == "timed":
        for s_ in e["shots"]:
            s_["dx"] = -s_["dx"]
        e["steer"] = [[w[0], _mx(w[1])] + list(w[2:]) for w in e.get("steer", [])]
        e["hold"] = _mhold(e["hold"])
    e["note"] = "左右反転: " + e.get("note", "")   # "左右反転" = "mirrored". Kept in Japanese: the data tables (tss_plan_paths.json, tss_dodge_profiles.json) match plans by note text
    e["mirrored"] = True
    return e

def load_library(path, style=None):
    """style: "standard" puts advanced plans (style = "early"; detonate early, a little risky) last.
    "early" uses them first. None keeps the library order"""
    with open(path, encoding="utf-8") as f:
        lib = json.load(f)
    if style in ("standard", "early"):
        for k, plans in lib["plans"].items():
            plans.sort(key=lambda e: (e.get("style") == "early") == (style == "standard"))
    return lib


def plan_bits(c, tt):
    """The plan input the agent returns in the state at time tt (frames since the plan start), and the controller frame u.
    The returned input takes effect in the game from the next logic run (frame tt + 1). When plans were made and checked in the
    simulator, the controller's frame-u input takes effect on frame u, so u = tt + 1 (PLAN_LEAD = 1) matches.
    PLAN_LEAD = 0 is the behaviour up to 2026-12-04 (the plan runs one or more frames behind)"""
    u = tt + PerfectPlayer.PLAN_LEAD
    if u <= 0:
        return 0, u
    c.frame = u - 1
    return c(u), u


class PerfectPlayer:
    """Built into tss_p2_agent.Agent. Call step(state) every frame; returns input bits while running a plan,
    otherwise None (then the usual decide is used). pop_writes() is what MAME should write (for the demo)"""

    # how many frames ahead the plan input is returned (plan_bits; --plan-lead in tss_p2_agent.py). 0 -> 1 on 2026-12-04
    PLAN_LEAD = 1
    DANGER_KINDS = (5, 9, 10, 11, 12, 20, 21, 22, 23)    # reapers, sent attacks, boss-related
    DANGER_DIST = 40 * DOT     # abandon the plan if one comes closer than this
    GAP = 90                   # demo: interval before spawning the next formation (frames)
    MAX_T = 1000
    # move ahead to the next formation's waiting position (uses tss_formation_seq predictions; normal matches only)
    PREP = False               # move ahead to the waiting position (player position at plan start px, py)
    PREP_MIN_P = 0.5           # move only when the probability of the next formation prediction is at least this
    DECOY = False              # while the opponent's chain continues, stay at a "decoy" position away from the waiting position
    DECOY_DX = 48 * DOT        # decoy position: this far to the side of the waiting position (about 24 frames to return)
    DECOY_HOLD = 30            # the chain is considered continuing for this many frames after the opponent's chain count (destroyed by explosions $C50F) increases
    FIELD_X2 = (0x9800, 0xD000)   # horizontal range 2P's player can move (tss_p2_agent.FIELD_X)

    # Practice MOD practice menu (C+D): setting ZAKO to "BLOK" lets you spawn a chosen formation (the real script) while the game's formation processing keeps running.
    # Settings on that screen (offsets from RAM $100000; P ROM $02B7BC-). Pressing C puts the script number, speed and direction (and orb)
    # into the waiting side ($x50A = 4) and spawns it
    ZAKO_MODE = 0xBA40         # 0 AUTO (normal) / 1 ZAKO (ZAKO TEST MODE; zako groups only, formation processing stops) / 2 BLOK
    BK_SCRIPT, BK_SPEED, BK_LR, BK_ORB = 0xBA16, 0xBA17, 0xBA18, 0xBA19
    BK_HPSAME = 0xBA1D         # HP-SAME of the modified trainer ROM (1: put out as a same-HP formation; unused in the original ROM)
    BK_NOFEVER = 0xBA1E        # NOFEVER of the modified trainer ROM (1: fever ends at once after an orb is destroyed; only logged)

    def __init__(self, lib, demo=False, any_speed=False, keys=None, log=print, menu=False):
        self.lib, self.demo, self.any_speed, self.log = lib, demo, any_speed, log
        self.seq = None          # tss_formation_seq.SeqTracker (set by tss_p2_agent.py; next formation prediction)
        self.prep_cache = None   # (number of formations appeared, fever) -> prediction
        self.prep_last = None    # waiting goal of the previous frame (for display changes)
        self.opp_chain = (None, -999)   # opponent's (1P) chain count and the frame it last increased
        self.prep_stats = []     # distance from the waiting position when plans started (dots)
        self.prep_why = None     # why prep_goal returned no waiting position (tss_start_survey category noprep:...)
        self.survey = StartSurvey(log=log)   # survey of the player position when formations appear (tss_start_survey.py)
        self.started_n = 0       # number of formations started (counted by the number of self.seq.spawns[1])
        self.prev_st = None      # 2P's formation state $10D50A in the previous frame
        self.prev_orb = (0, 0)   # 2P's orb preparation $10D240 and count $10D241 in the previous frame
        self.agent_char = None   # 2P's character ($10D007)
        self.det_extra = 0       # detonation deadline (DET_DEADLINE): delay the deadline by as much as rescues delayed the shots
        self.det_last, self.det_next = 0, 0   # in a Fever: the deadline for the shots left / the next frame to look ahead
        self.det_why = None
        self.det_stats = {"aborted": 0, "collapsed": 0, "collapse_checked": 0, "collapse_delayed": 0}
        self.collapse_at = None  # the plan has not been checked since going back after a dodge (time of going back)
        self.collapse_i = self.collapse_to = 0   # next shot delay to try (index into COLLAPSE_DELAYS) / retries after running out of time
        self.os_stats = {"checked": 0, "switched": 0, "kept": 0, "sims": 0, "bridge_checked": 0, "bridged": 0, "spawned": 0,
                         "next_checked": 0, "next_spawned": 0}
        # spawn shot into the next formation (SPAWN_NEXT): state, look-ahead job, its (state, logic time), at formation over
        self.xs, self.xs_job, self.xs_ctx, self.xs_ctx0, self.xs_tried = None, None, None, None, False
        # dodge and return to the plan (--dodge; tss_dodge.py)
        self.dodge_table = None  # tss_dodge.DodgeTable (times and directions allowed for dodging, per plan)
        self.evaluator = None    # (state, [input sequences]) -> lookahead results (tss_p2_agent.Agent.evaluate_plans; with --rom)
        self.plan_sim = None     # simulator for looking ahead the rest of the plan (tss_p2_agent.GAME_SIM)
        # (sim, return value of predict_run) -> smallest gap between the player's and objects' boxes (tss_p2_agent.path_min_gap),
        # and the object kinds to measure
        self.path_gap = None
        self.gap_kinds = None
        # [direction to press, frame the dodge ends, frame to return to the plan (wait in place after the dodge), frames waited so far]
        self.dodging = None
        self.verified_wait = 0   # frames to wait after the dodge chosen by _verify_dodges
        self.return_stats = {"checked": 0, "wait": 0, "unsafe": 0}
        self.n_dodges = 0
        self.safe_until = -1     # known that "continuing the plan does not get hit" up to this frame
        self.dodge_log = None
        self.dodge_stats = {"continue": 0, "dodge": 0, "none": 0, "eval_cut": 0, "carried": 0}
        self.dodge_carry = None      # (key, t, [(direction, k), ...]): dodge candidates not evaluated in the previous frame because of the time limit
        self.rescue_stats = {"tried": 0, "rescued": 0, "evade": 0, "dodge_checked": 0, "dodge_kept": 0,
                             "out_of_time": 0, "carried": 0}
        self.frame_deadline = None   # reply deadline for this frame (time.time(); none if FRAME_BUDGET is None)
        self.soft_deadline = None    # this frame's soft deadline (FRAME_SOFT; used for work that can be put off)
        self.soft_on = False         # while True, _time_left returns the time left until the soft deadline
        self.rescue_resume = {}      # when rescue candidates could not all be checked in time: only_dodges -> (key, last t checked, candidate number, time used)
        self.aim_stats = {"checked": 0, "danger": 0, "shift": 0, "no_shift": 0, "cancelled": 0, "deferred": 0,
                          "prefiltered": 0}
        # Comparison for the formula filter (with AIM_PRE_DRY): (band of the formula's chance, whether the lookahead came within AIM_SAFE) -> count.
        # Also sums the time in seconds ("formula_s": formula, "sim_s": lookahead)
        self.aim_pre_stats = {"formula_s": 0.0, "sim_s": 0.0, "n_formula": 0, "n_sim": 0}
        self.move_stats = {"checked": 0, "stopped": 0}
        self.move_check_next = -1
        self.death_arrival = None  # tss_p2_agent.death_arrival (reaper arrival prediction)
        self.death_skips = self.death_checks = self.death_aborts = 0
        self.side_picks = 0      # plans chosen instead of the main plan to suit the player's side (side_pick)
        self.slow_picks = 0      # of those, chosen by the successes right after contact (chars_side_slow)
        self.boss_skips = self.boss_checks = 0
        try:
            from tss_plan_paths import PlanPaths
            self.plan_paths = PlanPaths()
        except Exception:
            self.plan_paths = None
        self.agent = None        # tss_p2_agent.Agent (uses att_track, the record of sent attack appearance and launch)
        self.aim_checked, self.pre_dodge = set(), None
        # menu: when C is pressed on the practice menu screen with ZAKO set to BLOK, respawn the chosen formation (script number, speed, direction) on the 2P side
        # with the same start as when the plan was made (player position etc.) and demonstrate the plan
        self.menu = menu
        self.menu_restore = False
        if menu:
            self.demo = True
        self.ptrs = lib["script_ptrs"]
        self.shim = RamShim()
        self.active = None         # (key, entry, controller, start frame, bonus0, life0)
        self.prev_ptr = None
        self.keys = keys or [k for k in lib["plans"]]
        self.demo_i = 0
        self.demo_wait = 300       # demo: from round start until the first formation is spawned
        self.pending_start = None
        self.results = {}          # key -> [successes, attempts]
        self.fails = {}            # key -> number of failures (changes the plan used next in the demo)
        self.award = None          # demo: after the formation ends, waiting for the game's bonus (frame, before bonus, conditions met)

    def pop_writes(self):
        w = self.shim.writes
        self.shim.writes = []
        return w

    def key_of(self, sc, d, speed):
        """Library key: "formation/direction" at the speed the plans were made (lib["speed"]), "formation/direction@speed" otherwise"""
        return f"{sc}/{d}" if speed == self.lib["speed"] else f"{sc}/{d}@{speed}"

    @staticmethod
    def parse_key(key, base_speed):
        k, _, sp = key.partition("@")
        sc, d = map(int, k.split("/"))
        return sc, d, (int(sp) if sp else base_speed)

    # --- demo: spawn a formation (same writes as tss_perfect.Env.start_script) --------------------------------
    def _inject(self, key, entry, even=None, orb=None, ship=None):
        sc, d, speed = self.parse_key(key, self.lib["speed"])
        w = self.shim.u.mem_write
        for i in range(32):
            w(0x103400 + i * 0x100 + 0x28, b"\0")
        for g in range(4):
            w(0x10DD00 + g * 0x20, b"\0")
        w(0x10D00C, b"\0")                       # number of groups (+1 at P ROM $02B224, −1 in the zako removal $029BD4). The zako are erased directly, so reset it (if it stays, the side never returns to waiting, $x50A = 4)
        for i in range(4):
            w(0x105B00 + i * 0x100 + 0x28, b"\0")
        # End the 2P chain (Hit count $10D8F1, boss-attack count $10D8F3, blast list $10D940- and its copy $10D900-,
        # per-object hit marks $10D980-). The practice menu can start the next formation while the previous chain is still going;
        # if the chain is left after the blasts are removed, new blasts continue it and the plan's result changes (2026-12-05: 29/0@17)
        w(0x10D8F1, b"\0")
        w(0x10D8F3, b"\0")
        w(0x10D900, bytes(0xF4))
        # Same start as a real match (tss_perfect.NATURAL_START): a script whose first wait is 0 is written as "the state
        # before loading", and the game puts out the first group
        pos, wait8, counter, f512 = P.script_start(self.lib["script_waits"][sc], self.ptrs[sc], speed,
                                                 even=self.DEMO_EVEN if even is None else even)
        w(0x10D502, struct.pack(">H", wait8))
        w(0x10D504, struct.pack(">I", pos))
        w(0x10D500, struct.pack(">H", counter))
        for a in (0x50D, 0x50E, 0x50F, 0x510, 0x512, 0x240, 0x220):
            w(0x10D000 + a, b"\0")
        w(0x10D512, bytes([f512]))
        if orb is not None:                     # orb formation: the marked zako number orb + 1 becomes the orb
            w(0x10D240, b"\1")
            w(0x10D241, bytes([orb]))
        if self.DEMO_FEVER:                     # demo: make it fever (bubble-marked zako become normal zako; the timer decreases by 1 per frame)
            w(0x10D251, b"\1")
            w(0x10D252, struct.pack(">H", 0x300))
        w(0x10D509, bytes([sc]))
        w(0x10D50A, b"\0")
        w(0x10D50C, bytes([d]))
        w(0x10D50B, bytes([speed]))
        px, py = ship if ship is not None else (entry.get("px", 0xB400), entry.get("py", 0x5800))
        w(0x105902, struct.pack(">H", px))
        w(0x105900, struct.pack(">H", py))
        w(0x10D088, b"\0\0")                    # clear the charge gauge and charging flag (so leftover holding does not fire a charged shot)
        w(0x10D084, b"\0")
        w(0x105978, b"\0")                       # clear the player's "slowed" flag (leftover from a previous hit)
        if self.DEMO_SLOW is not None:          # demo: put the player right after contact (movement and shots slow)
            w(0x105978, b"\1")
            w(0x105976, struct.pack(">H", self.DEMO_SLOW))
        w(0x100000 + MARK, bytes([MARK_VAL]))   # marker: confirm in the received RAM that the writes were made

    # Plan time is counted in game logic runs ($10BB0A; does not increase on slowed-down frames), not screen frames.
    # Plans were made and checked in the simulator with one game logic run as one frame. Counting screen frames would
    # advance the plan by the slowdown and mismatch the zako movement (2026-12-02 test play: 60 slowdowns in 200 frames in formation 30)
    LOGIC_TIME = True

    # After detonation, if no luring of zako is needed (lookahead shows that moving there without firing keeps the perfect and avoids hits),
    # move to a position that diverts the aim of incoming attacks to the screen edge. Attacks aim at the player position when they appear, so the aim can be pulled away from the waiting position.
    # Positions checked in order: lower inside of the screen (bottom left of 2P's field), upper outside (top right)
    # Not used by default (enabled with --lure-after-trigger)
    LURE = False
    LURE_GOALS = (("bottom-inner", 0x9C00, 0x5400), ("top-outer", 0xCC00, 0x9C00))   # when the next formation is unknown
    # when the next formation's waiting position is known: check from these in order of distance from it (inside = left of 2P's field, outside = right)
    LURE_CANDS = (("bottom-inner", 0x9C00, 0x5400), ("bottom-center", 0xB400, 0x5400), ("bottom-outer", 0xCC00, 0x5400),
                  ("top-inner", 0x9C00, 0x9C00), ("top-center", 0xB400, 0x9C00), ("top-outer", 0xCC00, 0x9C00))
    LURE_NEXT_GAP = 21         # frames from the end of a formation to the start of the next (usually 21-23)
    LURE_MIN_STAY = 16         # do not use candidates where the player can stay at the destination for fewer frames than this
    LURE_MIN_AWAY = 24 * DOT   # do not use candidates closer than this to the next waiting position (cannot divert the aim)

    def _next_wait(self, s):
        """Waiting position of the next formation's plan (x, y, key). None if unknown (same prediction as prep_goal)"""
        ram = s.ram
        if self.seq is None or ram is None:
            return None
        try:
            fever = ram[S2 + 0x251] != 0
            sp2 = self.seq.spawns[1]
            if len(sp2) > self.started_n:
                cands, d, speed = [(sp2[-1].script, 1.0)], sp2[-1].dir, ram[SPEED]
            else:
                pred = self.seq.predict(1, fever)
                cands, d, speed = pred.get("cands") or [], pred.get("dir"), self.next_speed(ram)
            for sc, pr in cands:
                if pr < self.LURE_NEXT_MIN_P:
                    break
                for sp in (speed, speed - 1, speed + 1, speed - 2, speed + 2):
                    ev_, orb_ = self.next_even(ram, sc, len(sp2) > self.started_n), self.orb_k(sc, (ram[S2 + 0x240], ram[S2 + 0x241]))
                    fev_ = self.fever_formation(ram, sc, sp)
                    key, entry = self.lookup(sc, d, sp, ev_, orb_, fev_)
                    if entry is not None:
                        gx, gy = self.wait_pos(entry, ev_, fev_, orb_)
                        if self.parse_key(key, self.lib["speed"])[0] in self.SIDE_RULE:
                            gx = self._side_x(d, gx)
                        return gx, gy, key
        except Exception:
            return None
        return None
    LURE_CHECK_MAX = 300       # maximum frames to advance in the lookahead until the formation ends
    LURE_RETRY = 6             # interval for re-checking (frames)
    LURE_TRIES = 4             # maximum number of checks per formation
    LURE_NEXT = True           # choose the destination weighing the next formation's waiting position (False: always bottom left -> top right)
    LURE_WAIT_MAX = 150        # after a formation where the player moved to the edge ends, keep heading to the next waiting position for at most this many frames
    # use the next formation's waiting position only if the next formation is already chosen or the prediction probability is at least this
    # (in MAME tests, predictions made after detonation (probability 0.5 or more) were right only 3 of 9 times)
    LURE_NEXT_MIN_P = 0.95

    def _lure_sim(self, s, t, ctl):
        """Lookahead when moving by ctl's control without firing. (frame the formation ended (lookahead index) or None, hit?, (appeared, by explosions))"""
        sim = self.plan_sim
        rd = sim.u.mem_read
        life0 = s.ram[LIFE]
        st = {"over": None, "hurt": False, "i": None}

        # The state before lookahead frame i (from 1) is the agent's state at time t + i - 1. The input the agent returns at that time
        # takes effect in the game from the next logic run (= lookahead frame i), so frame i is given the input of time t + i - 1
        # (2026-12-03: previously the input of t + i was given, predicting the player one frame ahead of reality)
        def inp(i):
            if rd(0x100000 + LIFE, 1)[0] < life0:
                st["hurt"] = True
                raise _LureStop()
            if rd(0x100000 + S2 + 0x50A, 1)[0] != 0 and not P.zako_mask(rd(0x100000 + P.P2F, 30 * 0x100), 0):
                st["over"], st["i"] = tuple(rd(0x100000 + S2 + 0x50E, 2)), i - 1
                raise _LureStop()
            return ctl(t + i - 1)
        try:
            P.run_quiet(sim, s.ram, s.regs, self.LURE_CHECK_MAX, inp)
        except _LureStop:
            pass
        return st["i"], st["hurt"], st["over"]

    def _lure_try(self, s, key, t):
        """Whether moving to the edge position now without firing keeps the perfect and avoids hits. If so, (name, (x, y), next waiting position or None, leave time).
        If the next formation's waiting position is known, check candidates farthest from it first, and head to it in time for the next formation
        (runs _lure_job to the end at once)"""
        self.lure_ctx = (s, t)
        job = self._lure_job(key)
        try:
            while True:
                next(job)
        except StopIteration as e:
            return e.value

    # The checks that are split into single lookaheads (moving to an edge, one-shot, chain bridge, spawn shot) take a
    # few ms per lookahead. If the next one started just before the soft time (FRAME_SOFT), the reply would miss the frame
    # (16.7 ms). So if JOB_MARGIN times the longest one of this frame does not fit in the time left, the rest is done in the next
    # frame (2026-12-26; until then, new ones were started until the soft time had passed)
    JOB_MARGIN = 1.2

    def _run_job(self, job, what):
        """Advance job, which yields after every lookahead, while the next one is expected to fit in the soft time (FRAME_SOFT);
        at least one lookahead. (result, finished). what: the name shown in the log when it fails"""
        longest = 0.0
        try:
            while True:
                t0 = time.perf_counter()
                next(job)
                longest = max(longest, time.perf_counter() - t0)
                if self._soft_left() <= longest * self.JOB_MARGIN:
                    return None, False
        except StopIteration as e:
            return e.value, True
        except Exception as e:
            self.log(f"[perfect] {what} check failed ({e})")
            return None, True

    def _lure_job(self, key):
        """The body of _lure_try (a generator). Yields after each lookahead. The state and time are taken from
        self.lure_ctx's (s, t) each time (when the work is spread over several frames, it looks ahead from that frame's state)"""
        ok = lambda r: r[0] is not None and not r[1] and r[2][0] > 0 and r[2][1] + 1 == r[2][0]
        s, t = self.lure_ctx
        nw = self._next_wait(s) if self.LURE_NEXT else None
        if nw is not None:
            g = yield from self._lure_try_next(nw, ok)
            if g is not None:
                return g
        # next waiting position unknown, or no candidate fits it: fixed order (bottom left -> top right)
        for name, gx, gy in self.LURE_GOALS:
            s, t = self.lure_ctx
            r = self._lure_sim(s, t, LureController(self.plan_sim, (gx, gy)))
            if ok(r):
                return name, (gx, gy), None, None
            yield
        return None

    def _lure_try_next(self, nw, ok):
        """Check candidates in order of distance from the next waiting position nw = (x, y, key) (a generator; yields after
        each lookahead). Same form as _lure_try if found, else None"""
        wx, wy, nkey = nw
        s, t = self.lure_ctx
        v = max(1, self.cur_speed(s.ram))
        cheb = lambda ax, ay, bx, by: max(abs(ax - bx), abs(ay - by))
        cands = sorted(self.LURE_CANDS, key=lambda c: -cheb(c[1], c[2], wx, wy))
        for name, gx, gy in cands:
            away = cheb(gx, gy, wx, wy)
            if away < self.LURE_MIN_AWAY:
                break
            # first, look ahead staying at the destination until the formation ends
            s, t = self.lure_ctx
            r = self._lure_sim(s, t, LureController(self.plan_sim, (gx, gy)))
            yield
            if not ok(r):
                continue
            arrive = -(-cheb(s.x, s.y, gx, gy) // v)            # until reaching the destination
            back = -(-away // v)                                 # from the destination to the next waiting position
            leave = t + r[0] + self.LURE_NEXT_GAP - back          # latest time to leave and reach the waiting position before the next formation starts
            if leave - (t + arrive) < self.LURE_MIN_STAY:
                continue                                          # too little time to stay (little diverting effect)
            if leave < t + r[0]:
                # leave before the formation ends: check that this movement also keeps the perfect and avoids hits
                s, t = self.lure_ctx
                r2 = self._lure_sim(s, t, LureController(self.plan_sim, (gx, gy), (wx, wy), leave))
                yield
                if not ok(r2):
                    continue
            return name, (gx, gy), (wx, wy, nkey), leave
        return None

    def _logic(self, ram, frame):
        """Logic step counter ($10BB0A). After it stops at the cap (LOGIC_CAP, 999.98 s), add the frames since it stopped
        (before, plan time stopped advancing at the cap and the plan froze).
        Uses the count from the Lua (State.ticks; does not stop at the cap) when it is sent (step puts it in cur_ticks)"""
        if getattr(self, "cur_ticks", None) is not None:
            return self.cur_ticks & 0xFFFF
        lc = struct.unpack(">H", ram[LOGIC:LOGIC + 2])[0]
        if lc != LOGIC_CAP:
            self.cap_frame = None
            return lc
        if getattr(self, "cap_frame", None) is None:
            self.cap_frame = frame
        return (lc + frame - self.cap_frame) & 0xFFFF

    def _start(self, key, entry, frame, ram, now=None, orb=None):
        ctl = self.make_ctl(entry, self.shim)
        self.active = [key, entry, ctl, frame, ram[BONUS], ram[LIFE]]
        # from which plan frame this state is (now - frame; 0 or 1), compute the game logic count at plan frame 0
        lc = self._logic(ram, now if now is not None else frame)
        self.lc0 = (lc - ((now - frame) if now is not None else 0)) & 0xFFFF
        self.prev_t, self.prev_bits = None, None
        self.last_lives = (ram[LIFE1], ram[LIFE])
        self.lure, self.lure_next, self.lure_tries = None, 0, 0
        self.lure_job, self.lure_ctx = None, None
        self.oneshot, self.os_next, self.os_tries, self.os_job, self.os_ctx = None, 0, 0, None, None
        self.br_tries, self.os_mode, self.os_lost0 = 0, None, 0
        self.lure_wait, self.lure_wait_plan = None, None
        self.dodging, self.n_dodges, self.safe_until, self.dodge_log = None, 0, -1, None
        self.aim_checked, self.pre_dodge = set(), None
        self.move_check_next = -1
        self.det_extra = 0
        self.det_last = self.det_next = 0
        self.collapse_at = None
        self.collapse_i = self.collapse_to = 0
        # formation 12: split by missed bubbles (tss_bubble12.Bubble12). Not used for same-HP formations, which have no bubbles
        self.bubble12 = None
        self.cur_even = self.EVEN_PLANS and bool(ram[S2 + 0x512])
        sc_, _, sp_ = self.parse_key(key, self.lib["speed"])
        self.cur_fever = not self.cur_even and self.fever_formation(ram, sc_, sp_)
        self.cur_orb = orb is not None and not self.cur_even
        if self.BUBBLE12 and not self.cur_even and not self.cur_fever and sc_ == 12 and entry.get("bubble_pops"):
            from tss_bubble12 import Bubble12
            # earlier plans (same key, usable by this character) to switch to when a bubble remains with a plan that does not move to the edge (edge_safe)
            fb = next((e for e in self.lib["plans"].get(key, []) if not e.get("edge_safe") and not e.get("star_at")
                       and not e.get("hurt_at") and self.char_ok(e)), None)
            self.bubble12 = Bubble12(entry, fb)
        self.fc_prev, self.fc_chain, self.fc_lost, self.fc_last_chain, self.lost_why = None, 0, 0, None, ""
        self.chasing, self.coin_face, self.coin_flip = False, None, None
        self.zorder, self.zorder_seen, self.st_used = [], set(), set()
        self.log(f"[perfect] formation {key}: start plan ({entry['type']}, {entry.get('note', '')})")

    def _finish(self, ok, why, round_over=False):
        """round_over: the round ended midway through the formation. Counted as neither success nor failure (logged as "round over")"""
        key = self.active[0]
        # formation where the player moved to the edge after detonation: even after it ends, head to the chosen next waiting position until the next formation starts (prep_goal)
        lw = getattr(self, "lure_wait_plan", None)
        self.lure_wait = (lw[0], lw[1], lw[2], self.LURE_WAIT_MAX) if (lw and getattr(self, "lure", None) is not None) else None
        r = self.results.setdefault(key, [0, 0])
        if not round_over:
            r[1] += 1
            r[0] += int(ok)
            if not ok:
                self.fails[key] = self.fails.get(key, 0) + 1
        if self.n_dodges and "dodges" not in why:
            why += f", after {self.n_dodges} dodges"
        res = "round over" if round_over else ("PERFECT" if ok else "no perfect")
        self.survey.end("round_over" if round_over else ("perfect" if ok else "fail"), why)
        self.log(f"[perfect] formation {key}: {res} ({why})  "
                 f"[{r[0]}/{r[1]}]")
        self.dodging = None
        self.active = None
        if self.menu:
            self.menu_restore = True

    def step(self, s) -> Optional[int]:
        import time
        ram = s.ram
        if ram is None:
            return None
        self.frame_deadline = (time.time() + self.FRAME_BUDGET) if self.FRAME_BUDGET else None
        self.soft_deadline = (time.time() + self.FRAME_SOFT) if (self.FRAME_BUDGET and self.FRAME_SOFT) else None
        self.soft_on = False
        self.hint_t = None
        self.cur_ticks = getattr(s, "ticks", None)
        self.shim.ram = ram
        in_round = ram[0x5928] != 0 and ram[0x597A] == 1
        ptr = struct.unpack(">I", ram[SCRIPT_PTR:SCRIPT_PTR + 4])[0]
        sc, d = ram[S2 + 0x509], ram[S2 + 0x50C]
        prev_st, self.prev_st = self.prev_st, ram[S2 + 0x50A]      # remember every frame (also while running a plan)
        prev_orb, self.prev_orb = self.prev_orb, (ram[S2 + 0x240], ram[S2 + 0x241])
        self.agent_char = ram[S2 + 0x007]                            # 2P's character

        if self.active:
            key, entry, ctl, f0, bonus0, life0 = self.active[:6]
            if self.LOGIC_TIME:
                t = (self._logic(ram, s.frame) - self.lc0) & 0xFFFF
            else:
                t = s.frame - f0
            self.hint_t = t
            # End of round: either life reached 0 (2 frames later the zako in the scene disappear and the control flag $10597A becomes 0),
            # left the round, or the game logic count went back (the next round started; t becomes large).
            # The result kind $10BB04 keeps its previous value, so it is not used. Who won is decided by the life values at the frame life reached 0,
            # or by the life last seen
            lives = (ram[LIFE1], ram[LIFE])
            if 0 in lives or not in_round or t >= 0x8000:
                lv = lives if 0 in lives else self.last_lives
                who = {(True, True): "double K.O.", (True, False): "2P won (1P K.O.)",
                       (False, True): "2P lost (2P K.O.)"}.get((lv[0] == 0, lv[1] == 0), "ended")
                when = f"t={t}" if t < 0x8000 else "detected at the next round"
                self._finish(False, f"{when}: {who}; not counted", round_over=True)
                self.prev_ptr = ptr
                return None
            self.last_lives = lives
            if not self.demo and self.DEATH_RUN and s.deaths and t % self.DEATH_RUN_EVERY == 0:
                why = self._death_run(s, key, entry, t)
                if why:
                    # A reaper reaches the player soon during the plan: give up the plan and leave it to normal play
                    # (destroy the reaper with a bomb, or run away from it)
                    self.death_aborts += 1
                    self._finish(False, f"reaper check at t={t}: {why} — gave up the perfect, back to normal play")
                    self.prev_ptr = ptr
                    return None
            if ((not self.demo or self.GUARD_IN_DEMO) and t >= self.STAR_CHECK_T and self.parse_key(key, self.lib["speed"])[0] in self.STAR_FORMS
                    and not ram[S2 + 0x510]):
                # Special bubble formations (32-39) spawn a star coin together with the formation (except e.g. when another coin is out).
                # All plans assume collecting the star coin to pop the bubbles (no plan that perfects without collecting it has been found).
                # Give up on the star coin (collected when $10D510 = 1) when:
                #   - there is no star coin (did not appear, collected on the points face, left the screen)
                #   - it has not been collected STAR_MARGIN after the frame it was collected when the plan was checked in the simulator (star_by)
                why = None
                self._coin_observe(s)
                if not self._star_coin(s):
                    why = "no star coin on the field (not appeared, taken on the score face, or gone)"
                elif self.COIN_CHASE and (self.chasing or self.n_dodges
                                          or (entry.get("star_by") and t > entry["star_by"] + self.STAR_MARGIN)):
                    # go get it: look ahead the coin's movement (diagonal 1 dot/frame, bouncing off walls) and face (switching every 40 frames),
                    # and head to the earliest reachable position while on the star face. Return to the plan once collected
                    goal = self._coin_intercept(s)
                    if goal is None:
                        why = "the star coin cannot be reached on the star face before it leaves"
                    elif not self.demo and self._danger(s):
                        pass                      # something dangerous is near: leave it to the judgement below (continue the plan, dodge, or abandon)
                    else:
                        if not self.chasing:
                            self.log(f"[perfect] formation {key}: t={t} the star coin was not taken — go and take it "
                                     f"(at {goal[0]:#06x},{goal[1]:#06x} in {goal[2]} frames)")
                            self.chasing = True
                        b_ = self._move_to_coin(s, goal)
                        if self.COIN_SAFE_CHECK and self._zako_near(s) and not self._coin_move_safe(s, b_):
                            # the move to get it touches formation zako (bubble zako etc.): give up the coin and return to normal movement (evasion)
                            self._finish(False, f"star coin chase at t={t}: zako contact predicted on the way — gave up the perfect")
                            self.prev_ptr = ptr
                            return None
                        return b_
                elif entry.get("star_by") and t > entry["star_by"] + self.STAR_MARGIN:
                    why = f"the star coin was not taken by t={entry['star_by'] + self.STAR_MARGIN}"
                if why:
                    self._finish(False, f"star coin check at t={t}: {why} — gave up the perfect, back to normal play")
                    self.prev_ptr = ptr
                    return None
            elif self.chasing and ram[S2 + 0x510]:
                self.chasing = False
                self.log(f"[perfect] formation {key}: t={t} took the star coin — back to the plan")
            if t <= 20 and not self.demo:
                # The previous formation's perfect bonus is added when the next formation is chosen, and may overlap the start of this formation.
                # The bonus is not counted in the first 20 frames (the baseline is set to the value then; in MAME it arrived as late as frame 12)
                self.active[4] = bonus0 = ram[BONUS]
            if ram[LIFE] < life0 and self.demo and len(self.active) == 6:
                self.active.append(t)
                self.log(f"[perfect] formation {key}: hit at t={t} (continue)")
            if ram[BONUS] < bonus0:
                # The acceleration value drops by 4 on the opponent's perfect and may also drop by 1 over time. If it drops, lower the baseline to that value
                # (previously judged by (now - baseline) % 256 >= 10, so a drop was mistaken for a perfect and the plan was abandoned)
                self.active[4] = bonus0 = ram[BONUS]
            if not self.menu and ram[BONUS] - bonus0 >= 10:
                self._finish(True, f"bonus at t={t}")
            elif ram[LIFE] < life0 and not self.demo:
                self._finish(False, f"hit at t={t}")
            elif not self.demo and self.FAIL_CHECK and self._perfect_lost(ram, t):
                # The perfect can no longer be achieved (missed zako): abandon the plan. Leave it to normal movement (avoid dangerous things,
                # and if safe move under remaining zako and fire; fire only when there is a target) to destroy or avoid the remaining zako
                self._finish(False, f"perfect impossible at t={t}: {self.lost_why}, back to normal play")
                self.prev_ptr = ptr
                return None
            elif not self.demo and self.DET_DEADLINE and self._det_late(ram, entry, t, s, key, ctl):
                # no detonation past the planned time (e.g. a dodge kept it from firing the detonating shot): stop the plan and clear
                self.det_stats["aborted"] += 1
                self._finish(False, f"detonation check at t={t}: {self.det_why}, back to normal play"
                                    + (f" (after {self.n_dodges} dodges)" if self.n_dodges else ""))
                self.prev_ptr = ptr
                return None
            elif t > self.MAX_T:
                self._finish(False, "timeout")
            elif self.demo and ram[S2 + 0x509] != self.parse_key(key, self.lib["speed"])[0]:
                self.log(f"[perfect] formation {key}: interrupted by the game (formation state reset at t={t})")
                self.active = None
                if self.menu:
                    self.menu_restore = True
            elif ram[S2 + 0x50A] != 0 and not P.Env.zako(ram):
                # The formation ended. The perfect condition is "destroyed by explosions + 1 = appeared" (the game adds the bonus
                # when it chooses the next formation after the end wait: P ROM $02AF0E)
                n_, c_ = ram[S2 + 0x50E], ram[S2 + 0x50F]
                ok = n_ > 0 and c_ + 1 == n_
                self._finish(ok, f"formation over at t={t}: {c_} of {n_} by explosion")
                if self.demo:
                    self.award = [s.frame, bonus0, ok]
                    # shorten the end wait (hundreds of frames) so the game chooses the next formation at once (= judges the perfect and adds the bonus)
                    self.shim.u.mem_write(0x100000 + S2 + 0x502, b"\0\x08")
            else:
                # Check the one-shot move and the fever chain bridge (one look-ahead per step; if the next one does not fit
                # in the soft time (FRAME_SOFT), go on next frame; _run_job).
                #   Chain bridge: in a fever, while the 2P chain (hit count $D8F1) goes on, shoot one zako of this
                #     formation into it (detonate while the previous formation's chain is still alive, or stretch a chain
                #     that is about to stop)
                #   One-shot: before the detonation, blasts are on the field, or a chain or blast left on the field
                #     started taking this formation's zako (none lost outside the chain yet): if the whole formation dies by
                #     blasts, it is no perfect
                lost_now = ram[S2 + 0x50E] - ram[S2 + 0x50F] - len(P.Env.zako(ram))
                if (self.oneshot is None and self.lure is None and self.lure_job is None and self.os_job is None
                        and not self.demo and self.plan_sim is not None and s.regs is not None and t >= self.os_next
                        and self.parse_key(key, self.lib["speed"])[0] not in self.STAR_FORMS):
                    mode = None
                    if (self.FEVER_BRIDGE and ram[S2 + 0x251] and ram[S2 + 0x8F1] and lost_now <= 1
                            and self.br_tries < self.BRIDGE_TRIES and not self._shots_up(ram)):
                        mode = "bridge"
                        self.br_tries += 1
                        self.os_stats["bridge_checked"] += 1
                    elif (self.ONE_SHOT and lost_now == 0 and self.os_tries < self.ONE_SHOT_TRIES
                            and (ram[S2 + 0x50F] > 0 or self._blasts(ram))):
                        mode = "perfect"
                        self.os_tries += 1
                        self.os_stats["checked"] += 1
                    if mode is not None:
                        self.os_mode, self.os_lost0 = mode, lost_now
                        self.os_ctx = (s, t, ctl)
                        self.os_job = self._bridge_job() if mode == "bridge" else self._one_shot_job()
                if self.os_job is not None and lost_now != self.os_lost0:
                    self.os_job = None              # a zako was lost outside the chain meanwhile (the plan's detonation etc.)
                if self.os_job is not None:
                    self.os_ctx = (s, t, ctl)
                    g, done = self._run_job(self.os_job, "one-shot")
                    if done:
                        self.os_job = None
                        self.os_next = t + (self.BRIDGE_EVERY if self.os_mode == "bridge" else self.ONE_SHOT_EVERY)
                    if g and self.os_mode == "bridge" and self._shots_up(ram):
                        g = None            # the plan fired while checking (could shoot a second zako): do not switch
                    if g:
                        if isinstance(g[0], list):
                            self.oneshot = SpawnShotController(self.shim, g[0], t, self.os_lost0)
                            self.os_stats["spawned"] += 1
                        else:
                            self.oneshot = OneShotController(self.shim, g[0], self.os_lost0)
                            self.os_stats["bridged" if self.os_mode == "bridge" else "switched"] += 1
                        self.log(f"[perfect] formation {key}: t={t} {g[1]}")
                if ((self.oneshot is None or self.oneshot.done) and self.os_job is None and self.lure is None
                        and self.lure_job is None and self.LURE and not self.demo and self.plan_sim is not None
                        and s.regs is not None and t >= self.lure_next and self.lure_tries < self.LURE_TRIES
                        and ram[S2 + 0x50F] > 0 and ram[S2 + 0x50A] != 0):
                    # the chain has started and all zako have appeared: look ahead whether moving to the edge without firing
                    # still gives a perfect. The check is split per lookahead (up to LURE_CHECK_MAX frames); if the next one
                    # does not fit in the soft time (FRAME_SOFT), it continues in the next frame (_run_job; 2026-12-09:
                    # 8 lookaheads in a row in one frame once took 77 ms)
                    self.lure_next = t + self.LURE_RETRY
                    self.lure_tries += 1
                    self.lure_job = self._lure_job(key)
                g = None
                if self.lure_job is not None and self.lure is None and s.regs is not None:
                    self.lure_ctx = (s, t)
                    g, done = self._run_job(self.lure_job, "lure")
                    if done:
                        self.lure_job = None
                    if g:
                        name, goal, nw, leave = g
                        self.lure = LureController(self.shim, goal, nw[:2] if nw else None, leave)
                        self.lure_wait_plan = nw
                        self.log(f"[perfect] formation {key}: t={t} the chain needs no more help: move to the {name} "
                                 f"({goal[0]:#06x},{goal[1]:#06x}) to lure the attacks to the edge"
                                 + (f"; leave at t={leave} for the next formation {nw[2]} waiting position ({nw[0]:#06x},{nw[1]:#06x})"
                                    if nw else ""))
                if self.oneshot is not None:
                    ctl = self.oneshot
                if self.lure is not None:
                    ctl = self.lure             # from here, treat the move to the edge as the rest of the plan (danger checks and dodging use it too)
                if (self.dodging is not None and self.MOVE_RECHECK and not self.demo
                        and t < self.dodging[2] and t >= self.move_check_next):
                    # while dodging / side-stepping / waiting, every MOVE_RECHECK frames look ahead the rest of the move from the
                    # current state, and if life drops, stop the move and choose again (2026-12-08 test play 20261208_224930, hit at
                    # frame 4536: while side-stepping left for 20 frames to divert an attack's aim, another sent attack hit; the move
                    # was not rechecked. At the state where the side-step started, staying or going right was safe)
                    act = self._move_recheck(s, key, ctl, t)
                    if act == "stop":
                        self._finish(False, f"the side-step would be hit at t={t}, and the plan cannot go on safely: back to dodging"
                                            + (f" (after {self.n_dodges} dodges)" if self.n_dodges else ""))
                        self.prev_ptr = ptr
                        return None
                    if act is not None and act != "continue":
                        dir_, k = act
                        w = self.verified_wait if self.verified_wait else 0
                        self.verified_wait = 0
                        self.dodging = [dir_, t + k, t + k + w, w]
                        self.n_dodges += 1
                        return dir_
                if self.dodging is not None:
                    # while dodging: keep pressing the chosen direction (no shots), then wait in place for the chosen frames.
                    # When done, look ahead the move back to the plan; if it gets hit or grazes an attack, wait a little longer first
                    dir_, until, back, waited = self.dodging
                    if t < until:
                        return dir_
                    if t < back:
                        return 0
                    w = self._return_wait(s, key, ctl, t, waited) if self.RETURN_CHECK and not self.demo else 0
                    if w:
                        self.dodging = [0, t, t + w, waited + w]
                        return 0
                    self.dodging = None
                    self.log(f"[perfect] formation {key}: t={t} back to the plan"
                             + (f" (after waiting {waited} frames)" if waited else ""))
                    self.collapse_at = t if self.COLLAPSE_CHECK and not self.demo else None
                    self.collapse_i = self.collapse_to = 0
                if self.collapse_at is not None and self.oneshot is None and self.lure is None:
                    why = self._collapsed(s, key, ctl, entry, t)
                    if why:
                        self.det_stats["collapsed"] += 1
                        self._finish(False, f"plan check after a dodge at t={t}: {why}, back to normal play")
                        self.prev_ptr = ptr
                        return None
                    entry = self.active[1]
                if not self.demo and self.AIM_DODGE:
                    # attacks launching midway through the plan: if they will come down aimed at the plan position, side-step just before launch to divert the aim
                    try:
                        self._aim_check(s, key, ctl, t)
                    except Exception as e:
                        self.log(f"[perfect] aim check failed ({e})")
                    if self.pre_dodge is not None:
                        a_, dir_, k_, why_ = self.pre_dodge
                        if t >= a_:
                            self.pre_dodge = None
                            if t <= a_ + 2:
                                from tss_dodge import DIR_NAME
                                if self.MOVE_RECHECK and self._shift_hits_now(s, ctl, t, dir_, k_):
                                    # recheck from the current position at the state where the side-step starts; if it would lose
                                    # life, keep the plan without side-stepping (the check when the side-step was chosen assumes the
                                    # planned moves until then; a late reply can move the ship off the plan, and a side-step that was
                                    # safe can then be hit. The 2026-12-08 hit)
                                    self.aim_stats["cancelled"] += 1
                                    self.log(f"[perfect] formation {key}: t={t} {why_}: shifting {DIR_NAME.get(dir_, dir_)} now "
                                             f"would be hit: keep the plan")
                                else:
                                    self.log(f"[perfect] formation {key}: t={t} {why_}: shift {DIR_NAME.get(dir_, dir_)} for {k_} frames, "
                                             f"then back to the plan")
                                    self.dodging = [dir_, t + k_, t + k_, 0]
                                    self.move_check_next = t + self.MOVE_RECHECK
                                    self.n_dodges += 1
                                    self.aim_stats["shift"] += 1
                                    return dir_
                if (not self.demo or self.GUARD_IN_DEMO) and self.ZAKO_GUARD and self.parse_key(key, self.lib["speed"])[0] in self.ZAKO_GUARD \
                        and self._zako_near(s):
                    # formations prone to zako contact: when zako are near, look ahead whether continuing the plan gets hit,
                    # and if so (and cannot dodge), give up the perfect early for safety
                    act = self._zako_guard(s, key, ctl, t)
                    if act is None:
                        self._finish(False, f"zako guard at t={t}: contact predicted, gave up the perfect for safety")
                        self.prev_ptr = ptr
                        return None
                    if act != "continue":
                        dir_, k = act
                        w = self.verified_wait if self.verified_wait else 0
                        self.verified_wait = 0
                        self.dodging = [dir_, t + k, t + k + w, w]
                        self.n_dodges += 1
                        return dir_
                if not self.demo and self._danger(s):
                    act = self._danger_act(s, key, ctl, t)
                    if act != "continue":
                        self.prev_ptr = ptr
                        return act
                if self.bubble12 is not None and not self.demo:
                    b12 = self.bubble12.step(t, ram, self.agent_char, bool(ram[0x5978]))
                    for m in self.bubble12.log:
                        self.log(f"[perfect] formation {key}: {m}")
                    self.bubble12.log.clear()
                    if isinstance(b12, tuple) and b12[0] == "switch":
                        # switch to the earlier plan (frames from the plan start stay the same)
                        entry = self.active[1] = b12[1]
                        ctl = self.active[2] = make_controller(entry, self.shim, demo=self.demo, robust=True)
                    elif isinstance(b12, tuple):
                        self._finish(False, f"bubble check at t={t}: {b12[1]} — gave up the perfect, back to normal play")
                        self.prev_ptr = ptr
                        return None
                    elif b12 is not None:
                        return b12
                if self.LOGIC_TIME and t == self.prev_t and self.prev_bits is not None:
                    return self.prev_bits    # the game did not advance due to slowdown: do not advance the plan, keep the previous input
                b_, u_ = plan_bits(ctl, t)    # even if frames are skipped, align to the frames since the formation start
                if ctl is self.oneshot:
                    # one-shot and spawn shots have nothing to do with the plan's shot targets: do not skip them (as in the look-ahead)
                    bits = self._filter_fire(b_ & ~16, u_, key, entry, ram) | (b_ & 16)
                else:
                    bits = self._filter_fire(b_, u_, key, entry, ram)
                self.prev_t, self.prev_bits = t, bits
                return bits
            if self.demo:
                self.demo_wait = self.GAP
            self.prev_ptr = ptr
            return 0 if self.demo else None

        if self.demo:
            self._clean(ram)
        if self.demo and self.award:
            # wait for the game to add the perfect bonus (show when added). If it takes too long, move on
            f_, b0, ok = self.award
            if ram[BONUS] != b0:
                self.log(f"[perfect]   -> the game added the perfect bonus (attack speed {b0} -> {ram[BONUS]})")
                self.award = None
            elif s.frame - f_ > 150:
                if ok:
                    self.log("[perfect]   -> (the game did not add the bonus within 150 frames)")
                self.award = None
            else:
                return 0
            self.demo_wait = self.GAP
            return 0
        if self.demo and self.pending_start:
            key, entry, f_inj = self.pending_start
            if ram[MARK] == MARK_VAL:
                # the first state after the writes = plan frame 1
                self.pending_start = None
                self.shim.u.mem_write(0x100000 + MARK, b"\0")
                self._start(key, entry, s.frame - 1, ram, now=s.frame, orb=getattr(self, "pending_orb", None))
                if getattr(self, "pre_ctl", None) is not None:
                # continue with the controller made at the writes (it returned the frame-1 input in the frame-0 state)
                    self.active[2], self.pre_ctl = self.pre_ctl, None
                b_, u_ = plan_bits(self.active[2], 1)
                return self._filter_fire(b_, u_, key, entry, ram)
            if s.frame - f_inj > 30:
                self.pending_start = None      # not written (e.g. Lua's CONFIG.perfect_demo is false)
                self.log("[perfect] demo: injection not seen (CONFIG.perfect_demo = true ?)")
                if self.menu:
                    self.menu_restore = True
                self.demo_wait = self.GAP
            return 0
        if self.menu:
            return self._menu_step(s, ram, in_round)
        if self.demo:
            # spawn only when the formation machinery is running (the round has really started). At round start the formation speed is 0,
            # and spawning then is delayed until the game restarts formations (about 40 frames), shifting the plan frames.
            # Also, spawning between formations ($10D509 = $FF) leaves it stopped until the game starts the next formation, so
            # spawn while a game formation is in progress (overwriting it)
            if (not in_round or not (ram[0xBB31] & 0x80) or ram[SPEED] == 0 or ram[S2 + 0x509] == 0xFF
                    or ram[S2 + 0x50A] > 1):
                self.demo_wait = max(self.demo_wait, 60)
                return None
            self.demo_wait -= 1
            if self.demo_wait > 0:
                return 0
            key = self.keys[self.demo_i % len(self.keys)]
            self.demo_i += 1
            plans = self.lib["plans"][key]
            # for formations that did not work, use the next plan in the library next time
            # use only plans the 2P character can use (not plans added for other characters, "for_chars", etc. 2026-12-11).
            # --perfect-fever / --perfect-even: use only plans checked as such formations (chars_fever / chars_even)
            sc_, d_, sp_ = self.parse_key(key, self.lib["speed"])
            fev = self.DEMO_FEVER and not self.DEMO_EVEN and self.bubble_last(sc_, sp_) > 0
            plans = [e for e in plans if not e.get("star_at") and not e.get("hurt_at")
                     and self.char_ok(e, self.DEMO_EVEN, fev)] or plans
            entry = plans[self.fails.get(key, 0) % len(plans)]
            pos = None
            if self.DEMO_SIDE is not None:
                # --perfect-demo-side: put the player on that side and spawn the formation. Plans are chosen as in real matches (main plan and side_pick)
                side_, dots_, y_ = self.DEMO_SIDE
                pos = (self.side_start_x(side_, d_, dots_), y_)
                entry = plans[0]
                slow_ = self.DEMO_SLOW is not None and self.DEMO_SLOW >= self.SLOW_PICK_MIN
                entry2, picked = self.side_pick(key, entry, pos[0], d_, self.DEMO_EVEN, fev, y=pos[1], slow=slow_)
                if picked:
                    self.log(f"[perfect] formation {key}: {picked}")
                    self.side_picks += 1
                    self.slow_picks += slow_ and self.SLOW_SELECT
                    entry = entry2
            if pos is None and self.WAIT_SELECT:
                pos = self.wait_pos(entry, self.DEMO_EVEN, fev)
            self.set_path(entry, self.DEMO_EVEN, fev)
            if self.path_for is not None:
                self.log(f"[perfect] formation {key}: hit-frame control (PathController)")
            self._inject(key, entry, ship=pos)
            self.pending_start, self.pending_orb = (key, entry, s.frame), None
            # This state with the writes is plan frame 0 (same as the "first group not out yet" state in a normal match). The input
            # returned here takes effect on frame 1, when the formation appears. Returning 0 drops the frame-1 input and leaves the
            # player one frame behind (2026-12-04)
            return self._pre_start(entry)

        # spawn shot into the next formation (FEVER_SPAWN; see SPAWN_NEXT)
        xb = self._xs_step(s, ram, in_round) if self.FEVER_SPAWN and not self.demo else None
        # Normal: detect formation starts. When the game chooses the next formation it sets state 2 ($02AE98), and on the next frame loads the script and
        # sets state 0 ($02AF42). Scripts with initial wait 0 (70% of all) also spawn the first group within the loading frame, so
        # the state where the script position is "start + 2" is never seen. So "the frame state 2 ended" is the start, and
        #   script whose first wait is not 0: that state is plan frame 0
        #   script whose first wait is 0      : that state is plan frame 1 (the state-2 state is plan frame 0)
        # The demo and simulator writes (tss_perfect.script_start) are made identical to plan frame 0 counted this way.
        # This used to be decided by whether the first group is out ($x50D), but for the special bubble formations 32-39,
        # whose first group is empty, $x50D stays 0 in the loaded state, so decide by the script's first wait (2026-12-04)
        started = (in_round and prev_st == 2 and self.prev_st != 2 and sc < len(self.ptrs))
        self.prev_ptr = ptr
        if started:
            self.xs_tried = False
            if self.xs_job is not None:
                self.xs_job = None          # the next formation started before the check finished: do not use it
            if self.xs is not None:
                # in the middle of a spawn shot: do not start this formation's plan (no perfect wanted)
                self.xs["started"] = True
                self.survey.start(s.frame, sc, d, ram[SPEED], s.x, s.y)
                self.log(f"[perfect] formation {sc}/{d}: spawn shot from the previous formation's end in progress (no plan)")
                self.survey.end("skip", "spawn shot")
                if self.seq is not None:
                    self.started_n = len(self.seq.spawns[1])
                self.prep_last = None
                return xb
        if not started:
            return xb
        self.survey.start(s.frame, sc, d, ram[SPEED], s.x, s.y)
        if getattr(self, "charge_hold", False):
            # while A is held for a charged shot (tss_charge.ChargeEX), and shortly before it, do not start a plan
            # (plans press and release A, which would lose the charge)
            self.log(f"[perfect] formation {sc}/{d}: "
                     + (getattr(self, "hold_why", None) or "charging (or about to charge) a level-2 shot for an extra attack") + " (skip)")
            self.survey.end("skip", "charge")
            self.prep_last = None
            return None
        first_now = self.lib["script_waits"][sc] != 0 if P.NATURAL_START else ram[S2 + 0x50D] == 0
        if self.seq is not None:
            self.started_n = len(self.seq.spawns[1])     # formations chosen so far have already started
        if not self.side_ok(sc, d, s.x):
            self.log(f"[perfect] formation {sc}/{d}: the player was on the same side as the formation's direction "
                     f"(X {s.x:#06x}) — the yellow zako follow the player, so give up the perfect")
            self.survey.end("skip", "side rule")
            self.prep_last = None
            return None
        even = self.next_even(ram, sc, True)
        # orb: on the start frame the first group may already be out and $x241 decremented, so use the previous frame (state 2)
        orb = self.orb_k(sc, prev_orb)
        fever = not even and self.fever_formation(ram, sc, ram[SPEED])
        key, entry = self.lookup(sc, d, ram[SPEED], even, orb, fever)
        if entry is None:
            if key is None:
                if ram[SPEED] != self.lib["speed"]:
                    self.log(f"[perfect] formation {sc}/{d}: no plan for speed {ram[SPEED]} (skip)")
            else:
                self.log(f"[perfect] formation {key}: no plan usable in a real match (star coin / hit / too slow character) (skip)")
            self.survey.end("skip", "no plan" if key is None else "no usable plan")
            return None
        picked = None
        slow = self.is_slow(ram)
        if orb is None:
            entry2, picked = self.side_pick(key, entry, s.x, d, even, fever, y=s.y, slow=slow)
            if picked:
                self.log(f"[perfect] formation {key}: {picked}")
                self.side_picks += 1
                self.slow_picks += slow and self.SLOW_SELECT
                entry = entry2
        if not self.demo and self.DEATH_CHECK:
            why = self._death_check(s, key, entry)
            if why:
                # a reaper reaches the player midway through the plan: do not start the plan; leave it to normal movement (dodge reapers, chase and shoot remaining formation zako)
                self.log(f"[perfect] formation {key}: {why} — do not start the plan, stay safe instead")
                self.death_skips += 1
                self.survey.end("skip", f"reaper: {why}")
                self.prep_last = None
                return None
        if not self.demo and self.BOSS_CHECK:
            why = self._boss_check(s, key, entry, first_now)
            if why:
                # the boss comes into the plan's path: do not start the plan; leave it to normal movement (avoid the boss)
                self.log(f"[perfect] formation {key}: {why} — do not start the plan, stay safe instead")
                self.boss_skips += 1
                self.survey.end("skip", f"boss: {why}")
                self.prep_last = None
                return None
        if even:
            self.log(f"[perfect] formation {key}: same-HP formation ($x512 = 1): plans checked as one (chars_even)")
        elif fever and entry.get("orb_k") is None:
            self.log(f"[perfect] formation {key}: fever (timer {self.fever_timer(ram)}): the bubble zako come as normal zako: "
                     f"plans checked in fever (chars_fever)")
        elif ram[S2 + 0x251] and self.bubble_last(sc, ram[SPEED]):
            self.log(f"[perfect] formation {key}: fever ends (timer {self.fever_timer(ram)}) before the last bubble zako "
                     f"comes (frame {self.bubble_last(sc, ram[SPEED])}): normal plans (chars)")
        if orb is not None and not even:
            self.log(f"[perfect] formation {key}: orb formation (K = {orb}: the orb is marked zako #{orb + 1}): "
                     + ("a plan checked with the orb (orb_plans)" if entry.get("orb_k") is not None else "the normal plan, which also succeeds with the orb"))
        gx, gy = self.wait_pos(entry, even, fever, orb)
        self.set_path(entry, even, fever, orb)
        if self.path_for is not None:
            self.log(f"[perfect] formation {key}: hit-frame control (PathController)")
        dist = max(abs(s.x - gx), abs(s.y - gy)) // DOT
        self.prep_stats.append(dist)
        prepared = self.prep_last[3] if self.prep_last is not None else "-"
        self.survey.plan(key, gx, gy, dist, prepared, picked=bool(picked), slow=slow)
        since = s.frame - getattr(self, "prep_since", s.frame) if self.prep_last is not None else -1
        self.log(f"[perfect] f={s.frame} formation {key}: start {dist} dots from the waiting position (prepared for {prepared}, "
                 f"last mode {self.prep_last[2] if self.prep_last else '-'} for {since} frames)")
        self.prep_last = None
        if first_now:
            self._start(key, entry, s.frame, ram, now=s.frame, orb=orb)       # this state is frame 0. This input is used for frame 0 -> 1
            act = self._start_check(s, key, 0)
            if act != "continue":
                return act
            b_, u_ = plan_bits(self.active[2], 0)
            return self._filter_fire(b_, u_, key, self.active[1], ram) if u_ > 0 else 0
        self._start(key, entry, s.frame - 1, ram, now=s.frame, orb=orb)       # this state is frame 1
        act = self._start_check(s, key, 1)
        if act != "continue":
            return act
        b_, u_ = plan_bits(self.active[2], 1)
        return self._filter_fire(b_, u_, key, self.active[1], ram)

    # player movement per frame by character ($x007) (normal; P ROM $0E4CE table; see tss_speeds.py)
    CHAR_SPEED = {c: v[0] for c, v in SPD.MOVE.items()}
    BASE_CHAR_SPEED = SPD.MOVE[SPD.BASE_CHAR][0]   # speed of 2P (character 3) in the simulator starting state used to make plans

    def plan_fire_done(self):
        """Whether the running plan has no shots left to fire (tss_orb_charge.OrbCharge checks this to see if it may hold A
        and charge after the plan's last shot). False if the kind of controller is unknown (do not hold)"""
        if not self.active:
            return False
        ctl = self.active[2]
        t = getattr(ctl, "frame", None)
        if t is None:
            return False
        if isinstance(ctl, (OneShotController, SpawnShotController)):
            return bool(ctl.done)
        if isinstance(ctl, (P.TimedController, P.PathController)):
            if len(ctl.done) < len(ctl.shots):
                return False
            return not any(len(a) > 3 and a[3] and a[0] >= t for a in ctl.actions)
        if isinstance(ctl, RobustPlanController):
            return not any(a[3] and a[0] not in ctl.fired and a[0] + 2 >= t for a in ctl.actions)
        if type(ctl) is P.PlanController:
            return not any(a[3] and a[0] >= t for a in ctl.actions)
        return False

    def cur_speed(self, ram=None):
        """2P's current player speed (the slower one after touching a formation; P ROM table)"""
        slowed = bool(ram[0x5978]) if ram is not None else False
        return SPD.move_speed(self.agent_char, slowed, self.BASE_CHAR_SPEED)

    # characters checked per character with tss_char_check.py (perfect/char_bases holds simulator starting states).
    # Character 3 uses the result checked from the starting state the plans were made with (perfect/base_state; "3" in "chars").
    # 3 was added on 2026-12-04: with the same formation start as a real match (tss_perfect.NATURAL_START), the first plan fails
    # for some keys of character 3 too (15 keys; the successful plans were moved to the front). Continuing a failing plan can
    # get the player hit by the remaining zako (MAME demo with same-HP formations: 13/1@15 and 13/1@17 hit at the same time
    # every time, 12/1@11 in 4 of 8 tries)
    CHECKED_CHARS = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}
    CHAR_MIN_OK = 2             # use only plans that succeeded at least this many of the 3 starts

    # same-HP formations ($x512 = 1: the first 8 formations of a round when some conditions hold at its start. No bubble zako
    # come out and all the zako of a group get the same HP. P ROM $02ACC6, $02AE9E, docs/zako_and_blasts.md) pick plans by the
    # result checked as such a formation ("chars_even"). False: use the same plans as a normal formation ("chars")
    EVEN_PLANS = True
    DEMO_EVEN = False          # demo: put formations out as same-HP formations (tss_p2_agent.py --perfect-even)
    DEMO_FEVER = False         # demo: put formations out in fever (tss_p2_agent.py --perfect-fever)
    DEMO_SIDE = None           # demo: the side to put the player on ("same" / "opp", dots from the center line, Y) (tss_p2_agent.py --perfect-demo-side)

    # characters with the same performance: character 0 uses plans checked with character 10
    #   (same speed table. In the simulator, running 40 keys with only the character number set to 0 was identical every frame)
    CHAR_ALIAS = {0: 10}

    # Zako that appear in fever ($x251 != 0) become normal formation zako even with the bubble mark (P ROM $02B144-,
    # docs/zako_and_blasts.md). A plan that relies on popping bubbles to lower HP may then break its chain
    # (test play F30455: in fever, the bubbleless 5th zako died early and the chain stopped at 4 of 8). For scripts with
    # bubble zako, choose plans by the results checked in fever ("chars_fever"). This is decided per zako when it appears,
    # so only when fever lasts until the frame the last bubble-marked zako appears ("bubble_last", per script and speed).
    # If it ends earlier (bubble zako are mixed in), use the normal plans
    FEVER_PLANS = True
    FEVER_MARGIN = 2           # margin of the fever timer (frames)

    @staticmethod
    def fever_timer(ram):
        return struct.unpack(">H", bytes(ram[S2 + 0x252:S2 + 0x254]))[0]

    def bubble_last(self, sc, speed):
        """the frame the last bubble-marked zako appears in script sc at speed speed (0 for scripts without bubble zako)"""
        t = self.lib.get("bubble_last", {}).get(str(sc))
        if not t:
            return 0
        return t.get(str(speed)) or max(t.values())

    def fever_formation(self, ram, sc, speed):
        """whether all bubble-marked zako of this formation appear in fever (and become normal zako)"""
        if not self.FEVER_PLANS or ram is None or not ram[S2 + 0x251]:
            return False
        need = self.bubble_last(sc, speed)
        return need > 0 and self.fever_timer(ram) >= need + self.FEVER_MARGIN

    def char_ok(self, entry, even=False, fever=False):
        """Whether a plan is usable by 2P's character.
        Checked characters (CHECKED_CHARS): only plans checked and successful from that character's starting state ("chars").
        Characters not checked (none now; character 0 uses the results of 10): not used if the player is slower than the character
        the plan was made with (char_speed)"""
        c = self.CHAR_ALIAS.get(self.agent_char, self.agent_char)
        if entry.get("for_chars") and c not in entry["for_chars"]:
            return False                      # a plan added for other characters
        if c in self.CHECKED_CHARS:
            if even:
                n = entry.get("chars_even", {}).get(str(c))
            elif fever and "chars_fever" in entry:
                n = entry["chars_fever"].get(str(c))
            else:
                n = entry.get("chars", {}).get(str(c))
            return n is not None and n >= self.CHAR_MIN_OK
        need = entry.get("char_speed", self.BASE_CHAR_SPEED)
        have = self.CHAR_SPEED.get(c)
        return have is None or have >= need

    def orb_k(self, sc, orb):
        """From (orb preparation $x240, count $x241) before the formation starts, the number K (from 0) of the marked zako that
        becomes the orb in this formation. None if no orb comes out (not prepared, or the formation has K or fewer marked zako and
        it carries over to the next formation)"""
        if not orb or orb[0] != 1:
            return None
        marks = self.lib.get("orb_marks", {}).get(str(sc), 0)
        return orb[1] if orb[1] < marks else None

    def lookup(self, sc, d, speed, even=False, orb=None, fever=False):
        """(key, plan usable in actual matches) from script, direction and speed. (None, None) if there is no plan,
        (key, None) if there are plans but none usable. Special bubble formations 36-39 use the same scripts as 32-35, so their plans are used too.
        orb: orb formation (K = 0-3, orb_k). Plans checked with the orb ("orb_plans") are looked up first; otherwise the normal plan is
        used, but not for characters whose normal plan is known to fail with the orb ("orb_fail").
        fever: the bubble zako come as normal zako (fever_formation). Choose by the results checked in fever ("chars_fever")"""
        if orb is not None and not even:
            key = self.key_of(sc, d, speed)
            entry = next((e for e in self.lib.get("orb_plans", {}).get(key, {}).get(str(orb), [])
                          if not e.get("star_at") and not e.get("hurt_at") and self.char_ok(e)), None)
            if entry is not None:
                return key, entry
            c = self.CHAR_ALIAS.get(self.agent_char, self.agent_char)
            if c in self.lib.get("orb_fail", {}).get(key, {}).get(str(orb), []):
                return key, None
        for sc_ in ([sc, sc - 4] if 36 <= sc <= 39 else [sc]):
            key = self.key_of(sc_, d, speed)
            plans = self.lib["plans"].get(key)
            if not plans and self.any_speed:
                key = f"{sc_}/{d}"
                plans = self.lib["plans"].get(key)
            if plans:
                entry = next((e for e in plans if not e.get("star_at") and not e.get("hurt_at") and self.char_ok(e, even, fever)), None)
                return key, entry
        return None, None

    def next_even(self, ram, sc, selected):
        """whether the next formation is a same-HP formation. selected: the game has already picked it ($x512 is its value).
        Otherwise it is set if the remaining count $x511 is not 0 (P ROM $02AE9E). The special bubble formations 32-39 do not go
        through the code that sets it ($02AE4C -> $02AE5A)"""
        if not self.EVEN_PLANS or ram is None or sc >= 32:
            return False
        return bool(ram[S2 + 0x512]) if selected else ram[S2 + 0x511] > 0

    @staticmethod
    def next_speed(ram):
        """Speed of the next formation ($02AE16: $x212 + $x228, +3 during fever, max 20)"""
        v = ram[S2 + 0x212] + ram[S2 + 0x228] + (3 if ram[S2 + 0x251] else 0)
        return min(v, 20)

    def prep_goal(self, s):
        """Call when not running a plan. If moving ahead to the waiting position of the next formation's plan, (x, y, "wait"/"decoy", key);
        None if not moving.

        - The next formation is predicted with self.seq (tss_formation_seq.SeqTracker). Among candidates with probability PREP_MIN_P or more,
          choose one that has a plan.
        - While zako of the current formation remain on your field and the opponent's (1P) chain continues, "decoy":
          sent attacks aim at the player position at the time they appear (X with a random offset) and do not chase afterwards.
          So meanwhile stay DECOY_DX to the side of the waiting position, diverting the attacks' aim from the waiting position.
          When the chain stops (or the current formation's zako are gone), head to the waiting position
          (from when all zako of the current formation are gone until the next formation starts there are usually only 21-23 frames)."""
        ram = s.ram
        lw = getattr(self, "lure_wait", None)
        if lw is not None and not self.active and not self.demo:
            # a formation where the player moved to the edge after detonation ended: until the next formation starts, head to the next waiting position chosen then
            x, y, k, left = lw
            if left <= 0:
                self.lure_wait = None
            else:
                self.lure_wait = (x, y, k, left - 1)
                return (x, y, "wait", k)
        self.prep_why = None
        if (not self.PREP and not self.SIDE_RULE) or self.demo or self.seq is None or self.active or ram is None:
            self.prep_why = "active" if self.active else "off"
            return None
        if not (ram[0x5928] != 0 and ram[0x597A] == 1):
            self.prep_why = "state"
            return None
        # state of the opponent's chain
        c1 = ram[0xC50F]
        n0, f0 = self.opp_chain
        if n0 is None or c1 != n0:
            self.opp_chain = (c1, s.frame if (n0 is not None and c1 > n0) else f0)
        chain_on = s.frame - self.opp_chain[1] <= self.DECOY_HOLD
        fever = ram[S2 + 0x251] != 0
        sp2 = self.seq.spawns[1]
        if self.started_n > len(sp2):          # the round changed and the record was cleared
            self.started_n = 0
        if len(sp2) > self.started_n:
            # the game has already chosen the next formation but it has not started (between state 2 -> 0): the chosen formation itself
            pred = {"cands": [(sp2[-1].script, 1.0)], "dir": sp2[-1].dir}
            speed = ram[SPEED]
        else:
            ck = (len(sp2), fever, self.seq.synced)
            if self.prep_cache is None or self.prep_cache[0] != ck:
                self.prep_cache = (ck, self.seq.predict(1, fever))
            pred = self.prep_cache[1]
            speed = self.next_speed(ram)
        if not pred.get("cands"):
            self.prep_why = "no_pred"
            return None
        if not self.PREP:
            # without --prep: only for formations with a position condition (16 etc.), put the player on the correct side
            for sc, pr in pred["cands"]:
                if pr < self.PREP_MIN_P:
                    break
                if sc in self.SIDE_RULE:
                    return self._side_goal(s, sc, pred["dir"], pr, None)
            self.prep_last = None
            self.prep_why = "off"
            return None
        best = None
        for sc, pr in pred["cands"]:
            if pr < self.PREP_MIN_P:
                break
            # the expected speed may change at the moment of choosing. If there is no plan for that speed, use the waiting position of a plan at a nearby speed
            for sp in (speed, speed - 1, speed + 1, speed - 2, speed + 2, speed - 3, speed + 3):
                ev_, orb_ = self.next_even(ram, sc, len(sp2) > self.started_n), self.orb_k(sc, (ram[S2 + 0x240], ram[S2 + 0x241]))
                fev_ = self.fever_formation(ram, sc, sp)
                key, entry = self.lookup(sc, pred["dir"], sp, ev_, orb_, fev_)
                if entry is not None:
                    best = (key, entry, pr, ev_, orb_, fev_)
                    break
            if best:
                break
        if best is None:
            if self.prep_last is not None:
                self.prep_last = None
            self.prep_why = "low_p" if pred["cands"][0][1] < self.PREP_MIN_P else "no_plan"
            return None
        key, entry, pr, ev_, orb_, fev_ = best
        gx, gy = self.wait_pos(entry, ev_, fev_, orb_)
        sc_ = self.parse_key(key, self.lib["speed"])[0]
        if sc_ in self.SIDE_RULE:
            gx = self._side_x(pred["dir"], gx)          # restrict the waiting position to the side opposite the formation direction
        own_zako = any(o.kind in (1, 2, 3) for o in s.objects)
        mode = "wait"
        x, y = gx, gy
        if self.DECOY and chain_on and own_zako:
            room_r, room_l = self.FIELD_X2[1] - gx, gx - self.FIELD_X2[0]
            x = gx + self.DECOY_DX if room_r >= room_l else gx - self.DECOY_DX
            x = min(max(x, self.FIELD_X2[0]), self.FIELD_X2[1])
            mode = "decoy"
        goal = (x, y, mode, key)
        if self.prep_last is None or self.prep_last[2:] != goal[2:]:
            self.prep_since = s.frame
            self.log(f"[perfect] f={s.frame} next formation {key} ({pr:.0%}): {'decoy' if mode == 'decoy' else 'go to waiting position'} "
                     f"[now {max(abs(s.x - x), abs(s.y - y)) // DOT} dots away, own zako {sum(o.kind in (1, 2, 3) for o in s.objects)}] "
                     f"({x:#06x}, {y:#06x})" + (f", waiting position ({gx:#06x}, {gy:#06x})" if mode == "decoy" else ""))
        self.prep_last = goal
        return goal

    # Formations (script numbers) whose zako positions depend on the player position at spawn.
    # Formation 16: the position of the yellow zako (1st group) depends on the player X at spawn. But if the player is, relative to 2P's center line (X = $B400),
    # on the side opposite the formation direction (X >= $B400 for direction 0, X <= $B400 for direction 1), the yellow zako position is the same regardless of the player
    # (apparently a coordinate calculation bug; confirmed in the simulator). Plans were made for this "same" case, so
    # restrict the waiting position to the opposite side, and give up the perfect if on the same side at spawn.
    STAR_FORMS = set(range(32, 40))   # formations assuming the star coin is collected (special bubble formations)
    COIN_CHASE = True                 # if the star coin is likely to be missed, look ahead its movement and go get it
    COIN_X = (0x9800, 0xD000)         # range in which the coin bounces (2P side; P ROM $0237B6-)
    COIN_Y = (0x5000, 0xA800)
    COIN_FACE_PERIOD = 40             # interval at which the coin face (points / star) switches (frames; confirmed in the simulator)
    COIN_REACH = 4 * DOT              # consider it collected if this close (margin for aiming slightly short)
    COIN_LOOK = 220                   # how many frames ahead to look

    def _coin_observe(self, s):
        c = getattr(s, "coin", None)
        if c is None:
            return
        if self.coin_face is not None and c.face != self.coin_face:
            self.coin_flip = s.frame
        self.coin_face = c.face

    def _coin_intercept(self, s):
        """Earliest coin position the player can reach while on the star face (x, y, frames later). None if none"""
        c = getattr(s, "coin", None)
        if c is None or c.state != 1:
            return None if c is None or c.state != 2 else (c.x, max(s.y, 0x5000), 0)   # while being carried, wait under it
        spd = self.cur_speed(getattr(s, "ram", None))
        x, y, dx, dy, b = c.x, c.y, c.dx, c.dy, c.bounces
        face = c.face
        # frame when the face next switches (if no switch has been seen, somewhere within 40 frames from now: to be safe, assume right now)
        nxt = (self.coin_flip + self.COIN_FACE_PERIOD - s.frame) if self.coin_flip is not None else 1
        while nxt <= 0:
            nxt += self.COIN_FACE_PERIOD
        for k in range(1, self.COIN_LOOK):
            x += dx; y += dy
            if not (self.COIN_X[0] <= x <= self.COIN_X[1]):
                x = min(max(x, self.COIN_X[0]), self.COIN_X[1]); dx = -dx; b += 1
            if not (self.COIN_Y[0] <= y <= self.COIN_Y[1]):
                y = min(max(y, self.COIN_Y[0]), self.COIN_Y[1]); dy = -dy; b += 1
            if b > 5:
                return None                       # after more than 5 bounces it leaves and disappears
            if k == nxt:
                face = 0 if face == 2 else 2
                nxt += self.COIN_FACE_PERIOD
            if face != 2 or k + 2 >= nxt or k < nxt - self.COIN_FACE_PERIOD + 3:   # on the star face, not just after or just before a switch
                continue
            # the player can move spd per frame in each of up/down/left/right (diagonals both)
            if max(abs(x - s.x), abs(y - s.y)) <= spd * k + self.COIN_REACH:
                return (x, y, k)
        return None

    COIN_KEEP = 12 * DOT              # do not come closer than this to a coin on the points face (collecting it on the points face does not pop the bubbles)

    def _coin_path(self, s, n):
        """(x, y, face) of the coin for the next n frames"""
        c = s.coin
        x, y, dx, dy, face = c.x, c.y, c.dx, c.dy, c.face
        nxt = (self.coin_flip + self.COIN_FACE_PERIOD - s.frame) if self.coin_flip is not None else 10 ** 6
        while nxt <= 0:
            nxt += self.COIN_FACE_PERIOD
        out = []
        for k in range(1, n + 1):
            if c.state == 1:
                x += dx; y += dy
                if not (self.COIN_X[0] <= x <= self.COIN_X[1]):
                    x = min(max(x, self.COIN_X[0]), self.COIN_X[1]); dx = -dx
                if not (self.COIN_Y[0] <= y <= self.COIN_Y[1]):
                    y = min(max(y, self.COIN_Y[0]), self.COIN_Y[1]); dy = -dy
            if k == nxt:
                face = 0 if face == 2 else 2
                nxt += self.COIN_FACE_PERIOD
            out.append((x, y, face))
        return out

    # look ahead whether the move to get the star coin touches formation zako (MAME test 2026-12-02: in special bubble formations,
    # there were hits from touching bubble zako on the way to the coin)
    COIN_SAFE_CHECK = True
    COIN_HIT_H = 10            # dangerous if life drops within this many frames
    COIN_NEAR_H = 6            # dangerous if the box gap falls to Agent.MARGIN or less within this many frames

    def _coin_move_safe(self, s, b):
        if self.evaluator is None or s.regs is None:
            return True
        try:
            ev = self.evaluator(s, [[b] * self.DODGE_H])[0]
        except Exception:
            return True
        return ev[6] > self.COIN_HIT_H and ev[0] > self.COIN_NEAR_H

    def _move_to_coin(self, s, goal):
        """Head to goal, but do not come closer than COIN_KEEP to a coin on the points face (look at 9 directions 6 frames ahead)"""
        spd = self.cur_speed(getattr(s, "ram", None))
        path = self._coin_path(s, 6)
        best = None
        for b in (0, 1, 2, 4, 8, 5, 9, 6, 10):
            vx = (spd if b & 8 else 0) - (spd if b & 4 else 0)
            vy = (spd if b & 1 else 0) - (spd if b & 2 else 0)
            safe = True
            for k, (cx, cy, face) in enumerate(path, 1):
                mx = min(max(s.x + vx * k, self.COIN_X[0]), self.COIN_X[1])
                my = min(max(s.y + vy * k, 0x5000), 0xA000)
                if face != 2 and max(abs(cx - mx), abs(cy - my)) < self.COIN_KEEP:
                    safe = False
                    break
            mx, my = s.x + vx, s.y + vy
            d = max(abs(goal[0] - mx), abs(goal[1] - my))
            key = (not safe, d)
            if best is None or key < best[0]:
                best = (key, b)
        return best[1]

    def _move_to(self, s, gx, gy):
        b = 0
        tol = DOT // 2
        if gx > s.x + tol:
            b |= 8
        elif gx < s.x - tol:
            b |= 4
        if gy > s.y + tol:
            b |= 1
        elif gy < s.y - tol:
            b |= 2
        return b
    STAR_CHECK_T = 12                 # from this frame on, give up if there is no star coin (and it has not been collected)
    STAR_MARGIN = 10                  # give up if not collected this many frames past the plan's star_by (frame the star coin is collected)

    @staticmethod
    def _star_coin(s):
        c = getattr(s, "coin", None)
        return c is not None and c.type == 0 and c.state in (1, 2)

    # Choose the plan by the player's side when the formation appears (seen from the 2P center line CENTER_X: the same side as
    # the formation's direction "same" / the opposite side "opp"). Uses "chars_side" of the library ({char: {"same": successes,
    # "opp": successes}}, measured by tss_plan_faster.py sides from the 3 SIDE_STARTS on that side). If the main plan (the one
    # lookup chooses) succeeds SIDE_KEEP times or more from that side, it is used as is. Otherwise the plan with the most
    # successes from that side (the earlier one in the library on ties) is used, only if it has more than the main plan.
    # If the player is near the main plan's waiting position (within SIDE_NEAR), the main plan is kept, unless a SIDE_STARTS
    # point where the side successes were measured is closer: then the successes decide (so that the main plan is not kept
    # just because it is near when it fails from the measured point. 2026-12-21).
    # The reaper and boss checks run only on the plan chosen this way (the number of lookaheads does not change). 2026-12-15
    SIDE_SELECT = True
    SIDE_KEEP = 3
    SIDE_CENTER_DOTS = 4
    SIDE_NEAR = 8 * DOT        # within this of the main plan's waiting position, keep it (main plans are checked from ±8 dots of it)
    SIDE_STARTS = ((12, 0x6400), (20, 0x7200), (36, 0x8000))   # (dots from the center line, Y). Middle of the player positions at formation starts in MAME matches
    # When a formation appears right after contact (after touching a formation zako, while movement and shots are slow:
    # player +$78 is not 0, including the knock-back and the stun), the choice by side uses the successes right after contact
    # ("chars_side_slow", measured by tss_plan_faster.py sides --what slow with the player at the 3 SIDE_STARTS and 299 left
    # on the timer). If less than SLOW_PICK_MIN is left on timer +$76, the player recovers during the plan, so the normal
    # successes are used. 2026-12-15
    SLOW_SELECT = True
    SLOW_PICK_MIN = 150
    DEMO_SLOW = None           # demo: timer left when the formation appears with the player right after contact (tss_p2_agent.py --perfect-demo-slow)

    # Waiting positions by plan ("waits"; tss_plan_faster.py waits): in formations whose zako do not change with the player's
    # position, a position to wait at instead of the plan's waiting position (px, py) where normal successes stay the same and
    # the plan succeeds more often right after contact. By character. Used only before a normal formation (not with even
    # health, not in fever, no orb), as it was checked as a normal formation. 2026-12-16
    WAIT_SELECT = True
    # If "waits" has control by hit frames ("path", "shots"; tss_perfect.PathController), move with it instead of the plan.
    # Started from the plan's waiting position without contact, it moves the same as the plan; right after contact (slow
    # movement and shots) or from a shifted start, it keeps the frame where each shot hits. 2026-12-16
    PATH_SELECT = True

    def _wait_rec(self, entry, even=False, fever=False, orb=None):
        if self.WAIT_SELECT and not even and not fever and orb is None:
            w = entry.get("waits", {}).get(str(self.CHAR_ALIAS.get(self.agent_char, self.agent_char)))
            if w is not None and (self.PATH_SELECT or "path" not in w):
                return w
        return None

    def wait_pos(self, entry, even=False, fever=False, orb=None):
        """Position (x, y) to wait at before the plan: this character's "waits" if any and the formation is normal, otherwise
        the plan's waiting position"""
        w = self._wait_rec(entry, even, fever, orb)
        if w is not None:
            return w["x"], w["y"]
        return entry.get("px", 0xB400), entry.get("py", 0x5800)

    def set_path(self, entry, even=False, fever=False, orb=None):
        """Decide whether the plan entry about to start uses control by hit frames (make_ctl looks at it)"""
        w = self._wait_rec(entry, even, fever, orb)
        self.path_for = (entry, w) if w is not None and "path" in w else None

    def make_ctl(self, entry, sim):
        """Controller of the plan. PathController for the plan decided by set_path"""
        pf = getattr(self, "path_for", None)
        if pf is not None and pf[0] is entry:
            return P.PathController(sim, pf[1]["path"], pf[1]["shots"], entry.get("star_at") if self.demo else None,
                                    avoid=entry.get("avoid", False))
        return make_controller(entry, sim, demo=self.demo, robust=True)

    def side_of(self, x, d):
        """The player's side seen from formation direction d ("same" / "opp"; None within SIDE_CENTER_DOTS of the center line) and the dots from the center line (positive on the opposite side)"""
        off = (x - self.CENTER_X) // DOT if d == 0 else (self.CENTER_X - x) // DOT
        if abs(off) <= self.SIDE_CENTER_DOTS:
            return None, off
        return ("opp" if off > 0 else "same"), off

    @classmethod
    def side_start_x(cls, side, d, dots):
        """X on that side, dots from the center line"""
        sign = 1 if side == "opp" else -1
        return cls.CENTER_X + (sign if d == 0 else -sign) * dots * DOT

    def is_slow(self, ram):
        """Right after contact (movement and shots are slow; including the knock-back and the stun) with at least SLOW_PICK_MIN
        left on timer +$76"""
        if ram is None or not ram[0x5978]:
            return False
        return (ram[0x5976] << 8 | ram[0x5977]) >= self.SLOW_PICK_MIN

    def side_count(self, entry, side, slow=False):
        c = self.CHAR_ALIAS.get(self.agent_char, self.agent_char)
        v = entry.get("chars_side_slow" if slow else "chars_side", {}).get(str(c))
        return None if v is None else v.get(side)

    def near_main(self, entry, x, y, d, side, even=False, fever=False):
        """Whether the player is within SIDE_NEAR of the main plan's waiting position (px/py or "waits") and closer to it
        than to every SIDE_STARTS point where the side successes were measured, or as close
        (then the main plan is kept).
        If a measured point is closer, the successes decide. 2026-12-21"""
        wx, wy = self.wait_pos(entry, even, fever)
        dm = min(max(abs(x - entry.get("px", 0xB400)), abs(y - max(0x5000, entry.get("py", 0x5800)))),
                 max(abs(x - wx), abs(y - max(0x5000, wy))))
        if dm > self.SIDE_NEAR:
            return False
        ds = min(max(abs(x - self.side_start_x(side, d, dots)), abs(y - sy)) for dots, sy in self.SIDE_STARTS)
        return dm <= ds

    def side_pick(self, key, entry, x, d, even=False, fever=False, y=None, slow=False):
        """The plan for the player's X. Returns (plan, description). The description is None if the main plan is kept.
        Not used for same-HP formations and during fever (not measured in those states). slow: right after contact
        (is_slow), choose by the successes right after contact"""
        if not self.SIDE_SELECT or entry is None or x is None or even or fever:
            return entry, None
        side, off = self.side_of(x, d)
        if side is None:
            return entry, None
        if y is not None and self.near_main(entry, x, y, d, side, even, fever):
            return entry, None
        slow = slow and self.SLOW_SELECT
        cur = self.side_count(entry, side, slow)
        if cur is None or cur >= self.SIDE_KEEP:
            return entry, None
        best, bn = None, cur
        for e in self.lib["plans"].get(key, []):
            if e is entry or e.get("star_at") or e.get("hurt_at") or not self.char_ok(e):
                continue
            n = self.side_count(e, side, slow)
            if n is not None and n > bn:
                best, bn = e, n
        if best is None:
            return entry, None
        rc = " right after contact" if slow else ""
        return best, (f"the player is on the {side} side ({off:+d} dots from the center){rc}: use the plan that succeeds {bn}/3 "
                      f"from that side{rc} ({best.get('note', '')[:40]}) instead of the main plan ({cur}/3)")

    SIDE_RULE = {16}
    CENTER_X = 0xB400
    SIDE_MARGIN = 6 * DOT      # aim this far inside the center line

    def side_ok(self, sc, d, x):
        if sc not in self.SIDE_RULE:
            return True
        return x >= self.CENTER_X if d == 0 else x <= self.CENTER_X

    def _side_x(self, d, x):
        if d == 0:
            return max(x, self.CENTER_X + self.SIDE_MARGIN)
        return min(x, self.CENTER_X - self.SIDE_MARGIN)

    def _side_goal(self, s, sc, d, pr, key):
        """Goal to move to if the player is not on the correct side (SIDE_MARGIN inside it). None if it is (as usual)"""
        tx = self._side_x(d, s.x)
        if tx == s.x:
            if self.prep_last is not None and self.prep_last[2] == "side":
                self.prep_last = None
            return None
        goal = (tx, s.y, "side", key or f"{sc}/{d}")
        if self.prep_last is None or self.prep_last[2:] != goal[2:]:
            self.prep_since = s.frame
            self.log(f"[perfect] f={s.frame} next formation {sc}/{d} ({pr:.0%}): move to the {'right' if d == 0 else 'left'} "
                     f"half (formation {sc} needs the player on the side opposite to its direction)")
        self.prep_last = goal
        return goal

    def latch_menu_c(self, ram):
        """Called also on frames that are not decided (mid-logic / catching up). True on a practice-menu C frame (the caller then calls step on
        that frame). C is visible for one frame only, so it must not be missed during slowdown. Deferring it to the next frame lets the game
        start the formation first, and the re-written formation can then never end ($x50A stays 1)"""
        return bool(self.menu and ram is not None and ram[self.ZAKO_MODE] == 2 and (ram[0xFD97] | ram[0xFD9D]) & 0x40)

    def _menu_step(self, s, ram, in_round):
        """Practice menu (ZAKO = BLOK): when C is pressed, spawn the chosen formation on the 2P side and demonstrate the plan"""
        self.menu_restore = False
        if not in_round or ram[self.ZAKO_MODE] != 2:
            return None
        if not ((ram[0xFD97] | ram[0xFD9D]) & 0x40):      # frame C was pressed ($10FD97 / $10FD9D: newly pressed buttons)
            return None
        sc, sp, d, orb = ram[self.BK_SCRIPT], ram[self.BK_SPEED], ram[self.BK_LR] & 1, ram[self.BK_ORB]
        key = self.key_of(sc, d, sp)
        even = ram[self.BK_HPSAME] == 1
        # HOSHI (orb) = 1-4: the game puts the formation out with $x240 = 1 and $x241 = HOSHI - 1 (P ROM $02B948-). The marked
        # zako number HOSHI becomes the orb. Do the same on 2P, and use plans checked with the orb (lookup's orb)
        k = self.orb_k(sc, (1, orb - 1)) if orb else None
        if orb and even:
            self.log(f"[perfect] menu: {key} with orb {orb} and HP-SAME 1 — no plans checked for both (skip)")
            return None
        if k is not None:
            key, entry = self.lookup(sc, d, sp, False, k)
            if entry is None:
                self.log(f"[perfect] menu: no usable plan for {key} with orb {orb} (BLOK {sc} SPEED {sp} L-R {d})")
                return None
            self.set_path(entry, False, False, k)
            self._inject(key, entry, even=False, orb=k)
            self.pending_start, self.pending_orb = (key, entry, s.frame), k
            b0 = self._pre_start(entry)
            self.log(f"[perfect] menu: BLOK {sc} SPEED {sp} L-R {d} HOSHI {orb} NOFEVER {ram[self.BK_NOFEVER]} -> {key} (orb K = {k})")
            return b0
        plans = self.lib["plans"].get(key)
        if not plans:
            self.log(f"[perfect] menu: no plan for {key} (BLOK {sc} SPEED {sp} L-R {d})")
            return None
        # HP-SAME = 1 (modified trainer ROM): the game puts the formation out as a same-HP formation ($x512 = 1). Do the
        # same on 2P, and use only plans checked as a same-HP formation ("chars_even")
        if even:
            plans = [e for e in plans if not e.get("star_at") and not e.get("hurt_at") and self.char_ok(e, True)]
            if not plans:
                self.log(f"[perfect] menu: no usable plan for {key} as a same-HP formation (HP-SAME 1)")
                return None
        # in fever: bubble zako come as normal zako, so use only plans checked in fever ("chars_fever")
        fever = not even and self.fever_formation(ram, sc, sp)
        if fever:
            plans = [e for e in plans if not e.get("star_at") and not e.get("hurt_at") and self.char_ok(e, False, True)]
            if not plans:
                self.log(f"[perfect] menu: no usable plan for {key} in fever (timer {self.fever_timer(ram)})")
                return None
        entry = plans[self.fails.get(key, 0) % len(plans)]
        # the game also puts the same formation on the 2P side (when waiting), but respawn it here to get the same start as when the plan was made
        self.set_path(entry, even, fever)
        self._inject(key, entry, even=even)
        self.pending_start, self.pending_orb = (key, entry, s.frame), None
        b0 = self._pre_start(entry)
        self.log(f"[perfect] menu: BLOK {sc} SPEED {sp} L-R {d} HP-SAME {int(even)} -> {key}"
                 + (f" (fever, timer {self.fever_timer(ram)}: chars_fever)" if fever else ""))
        return b0

    def _pre_start(self, entry):
        """The input to return on the injected state (plan frame 0); it takes effect on the first frame of the formation.
        Returning 0 drops the frame-1 input (2026-12-05: the practice menu dropped it, so plans such as
        29/0@17 that are perfect in the simulator failed on MAME)"""
        self.pre_ctl = None
        if self.PLAN_LEAD <= 0:
            return 0
        self.pre_ctl = self.make_ctl(entry, self.shim)
        # Decide the input on the state after the writes (ship position etc.); the received RAM is from before the writes
        ram0 = self.shim.ram
        r = bytearray(ram0)
        for addr, data in self.shim.writes:
            a = addr - 0x100000
            if 0 <= a and a + len(data) <= len(r):
                r[a:a + len(data)] = data
        self.shim.ram = bytes(r)
        try:
            return plan_bits(self.pre_ctl, 0)[0]
        finally:
            self.shim.ram = ram0

    def _clean(self, ram):
        """Demo: remove reapers and sent attacks from 2P's field (the same formation-only situation as when the plan was made)"""
        for i in range(30):
            o = 0x3400 + i * 0x100
            if ram[o + 0x28] and ram[o + 0x7B] in (5, 9, 10, 11, 12):
                self.shim.u.mem_write(0x100000 + o + 0x28, b"\0")

    DODGE = False              # when a dangerous object approaches, do not abandon the plan at once; dodge and return (uses the table from tss_dodge.py)
    DODGE_H = 24               # lookahead frames (same as tss_p2_agent.Agent.H)
    # Condition for continuing the plan when a dangerous object is near. True: in addition to no life loss in the lookahead, the hitbox gap
    # must not fall to Agent.MARGIN (3 dots) or less (plans that barely graze are not continued, since a slight difference between
    # lookahead input and actual input makes them hit). False: continue if life does not drop (the old behaviour)
    CONTINUE_MARGIN = True
    # Lower bound of the box gap with CONTINUE_MARGIN (do not continue if it falls to this or less). Previously Agent.MARGIN (3 dots) was used.
    # 3 dots was a margin for the lookahead input being one frame earlier than reality (fixed 2026-12-03); after the fix, predictions of the player position
    # 8 frames ahead from recorded states matched reality 907 of 907 times. With 3 dots, gaps of 2-3 dots that actually do not hit
    # also abandoned the plan (in MAME tests there were scenes that would have been perfects if continued), so it is smaller
    CONTINUE_GAP = 1 * DOT
    PLAYER_SPEED = 0xD0        # player movement per frame (for estimates without --rom)

    hint_t = None

    def next_hint(self, bits=None):
        """The input expected to be returned in the next frame (plan time t + 1). None when no plan is running (the
        agent's guess is used). While dodging, side-stepping or waiting, the input that continues that movement. Otherwise
        the input of a copy of the plan's controller advanced by one frame (without the shot check _filter_fire). The
        controller is shown the player moved by one frame with the current input bits (from the current position it cannot
        foresee left/right flips or stops around its target). Call after step"""
        if not self.active or self.hint_t is None:
            return None
        tn = self.hint_t + 1
        if self.dodging is not None:
            dir_, until, back = self.dodging[:3]
            if tn < until:
                return dir_
            if tn < back:
                return 0
        if self.pre_dodge is not None and tn >= self.pre_dodge[0]:
            return self.pre_dodge[1]
        from tss_dodge import clone_controller
        c = clone_controller(self.lure if self.lure is not None else
                             self.oneshot if getattr(self, "oneshot", None) is not None else self.active[2])
        ram0 = self.shim.ram
        if bits and bits & 0x0F and ram0 is not None and len(ram0) >= 0x10000:
            v = self.cur_speed(ram0)
            y, x = struct.unpack(">HH", ram0[0x5900:0x5904])
            x0, x1, y0, y1 = P.PlanController.FIELD
            x = min(max(x + (v if bits & 8 else 0) - (v if bits & 4 else 0), x0), x1)
            y = min(max(y + (v if bits & 1 else 0) - (v if bits & 2 else 0), y0), y1)
            m = bytearray(ram0)
            m[0x5900:0x5904] = struct.pack(">HH", y, x)
            self.shim.ram = bytes(m)
        try:
            return plan_bits(c, tn)[0]
        finally:
            self.shim.ram = ram0

    def _plan_inputs(self, s, ctl, t, n):
        """Inputs for the next n frames if the plan continues as is (obtained by running a copy of the controller in the simulator)"""
        from tss_dodge import clone_controller
        c = clone_controller(ctl)
        c.sim = self.plan_sim
        out = []

        # The state before lookahead frame i (from 1) is the agent's state at time t + i - 1. The input the agent returns at that time
        # (plan_bits) takes effect in the game from the next logic run (= lookahead frame i), so frame i is given the input returned at t + i - 1
        # (2026-12-03: previously the input of t + i was given, predicting the player one frame ahead of reality)
        def inp(i):
            b = plan_bits(c, t + i - 1)[0]
            out.append(b)
            return b
        P.run_quiet(self.plan_sim, s.ram, s.regs, n, inp)
        out += [0] * (n - len(out))
        return out[:n]

    # Reaper: before starting a plan, predict whether a reaper reaches the player midway through it
    #   Player movement: the plan's path (perfect/tss_plan_paths.json made by tss_plan_paths.py; player positions when the plan was run
    #   in the simulator). Without a plan path, the player is assumed to stay at the plan's start position (px, py).
    #   Reaper movement: tss_p2_agent.death_arrival (predict_deaths; also accounts for the whole game being stopped).
    #   If any reaper's box gap falls to DEATH_MARGIN or less before the formation ends (t_end + DEATH_AFTER), the plan is not started.
    DEATH_CHECK = True
    DEATH_MARGIN = 4 * DOT     # margin for differences between the plan path and actual movement
    DEATH_AFTER = 20           # also check this many frames after the formation ends (at the plan's end position)

    def _death_check(self, s, key, entry):
        """A description string if a reaper reaches the player midway through the plan. None if not"""
        if not s.deaths or self.death_arrival is None:
            return None
        pp = self.plan_paths.get(key, entry, self.lib["plans"].get(key, [])) if self.plan_paths is not None else None
        if pp is not None:
            t_end, at = pp
            how = "along the plan's path"
        else:
            px, py = entry.get("px", 0xB400), max(0x5000, entry.get("py", 0x5800))
            t_end, at = (entry.get("perfect_at") or 300), (lambda t: (px, py))
            how = "at the plan's start position (no path)"
        # At plan start the player may be away from the waiting position (plans have an approach). Assume the player approaches
        # the plan path from the current position at the player's speed (within speed x t in each of X and Y after t frames)
        v = self.cur_speed(s.ram)
        x0, y0 = s.x, s.y

        def me_at(t, _at=at):
            tx, ty = _at(t)
            lim = v * t
            return x0 + max(-lim, min(lim, tx - x0)), y0 + max(-lim, min(lim, ty - y0))
        ag = self.agent
        info = self.death_arrival(s, t_end + self.DEATH_AFTER, me_path=me_at, margin=self.DEATH_MARGIN,
                                  freeze=(ag.freeze_left if ag is not None else 0))
        hits = [(r["hit_t"], r["slot"]) for r in info if r["hit_t"] is not None]
        self.death_checks += 1
        if not hits:
            self.log(f"[perfect] formation {key}: {len(info)} reaper(s) on the field, but none reaches the player {how} "
                     f"before the formation ends (t={t_end}): start the plan")
            return None
        t, slot = min(hits)
        return f"a reaper (slot {slot}) would reach the player at t={t} {how} (the formation ends at t={t_end})"

    # Reaper (during a plan): a reaper that did not reach the player when the plan started can still reach it mid-plan, e.g. a new
    # reaper appears, or the path shifts after a dodge (2026-12-07 test: in the 31/1 plan the player dodged at t=84, went back to
    # the plan and was caught by a reaper at t=111. During a plan, normal play's reaper handling (bombs, escape direction) does not run).
    # Every DEATH_RUN_EVERY frames, predict the reapers assuming the player moves from its current position along the rest of the
    # plan's path (approaching it as in _death_check); if one reaches the player within DEATH_RUN_SOON frames, give up the plan
    # (--no-death-run turns this off)
    DEATH_RUN = True
    DEATH_RUN_EVERY = 4
    DEATH_RUN_SOON = 45
    DEATH_RUN_MARGIN = 4 * DOT

    def _death_run(self, s, key, entry, t):
        """During a plan: a description string if a reaper reaches the player within DEATH_RUN_SOON frames, else None"""
        if self.death_arrival is None:
            return None
        pp = self.plan_paths.get(key, entry, self.lib["plans"].get(key, [])) if self.plan_paths is not None else None
        x0, y0 = s.x, s.y
        if pp is not None:
            at = pp[1]
            v = self.cur_speed(s.ram)

            def me_at(u, _at=at):
                tx, ty = _at(t + u)
                lim = v * u
                return x0 + max(-lim, min(lim, tx - x0)), y0 + max(-lim, min(lim, ty - y0))
            how = "along the rest of the plan's path"
        else:
            me_at = (lambda u: (x0, y0))
            how = "staying here (no path)"
        ag = self.agent
        info = self.death_arrival(s, self.DEATH_RUN_SOON, me_path=me_at, margin=self.DEATH_RUN_MARGIN,
                                  freeze=(ag.freeze_left if ag is not None else 0))
        hits = [(r["hit_t"], r["slot"]) for r in info if r["hit_t"] is not None]
        if not hits:
            return None
        u, slot = min(hits)
        return f"a reaper (slot {slot}) would reach the player in {u} frames {how}"

    # Boss: before starting a plan, look ahead whether the boss body (kind 20) or damageable parts (21) come near the player when moving as planned
    # (2026-12-04 test play: the next formation's waiting position was in the path of a boss coming straight down; the plan was started
    # as is, and the player hit the boss). Only checked when the boss is on your field. Player movement is the plan controller
    # run in the simulator (starting from the current position). Lookahead runs to the formation end + BOSS_AFTER frames (up to BOSS_LOOK).
    # If the box gap falls to BOSS_MARGIN or less, the plan is not started
    BOSS_CHECK = True
    BOSS_KINDS = (20, 21)
    BOSS_MARGIN = 6 * DOT
    BOSS_AFTER = 20
    BOSS_LOOK = 200

    def _boss_check(self, s, key, entry, first_now):
        """A description string if the boss comes near the player midway through the plan. None if not"""
        if self.plan_sim is None or s.regs is None or s.ram is None:
            return None
        if not any(o.kind in self.BOSS_KINDS for o in s.objects):
            return None
        pp = self.plan_paths.get(key, entry, self.lib["plans"].get(key, [])) if self.plan_paths is not None else None
        t_end = pp[0] if pp is not None else (entry.get("perfect_at") or 300)
        n = max(1, min(self.BOSS_LOOK, t_end + self.BOSS_AFTER))
        sim = self.plan_sim
        try:
            c = make_controller(entry, sim, demo=self.demo, robust=True)
        except Exception:
            return None
        t0 = 0 if first_now else 1                 # plan frame of this state (same as step)

        def inp(i):
            tt = t0 + i - 1
            return plan_bits(c, tt)[0]
        self.boss_checks += 1
        try:
            frames = sim.predict_run(s.ram, s.regs, n, kinds=self.BOSS_KINDS, p2_input=inp)
        except Exception as e:
            self.log(f"[perfect] formation {key}: boss check failed ({e})")
            return None
        path, boxes = sim.last_player_path, sim.last_boxes
        me_def = (-3 * DOT, 3 * DOT, -3 * DOT, 3 * DOT)
        ob_def = (-16 * DOT, 16 * DOT, -16 * DOT, 16 * DOT)

        def gap(ax, ay, ab, bx, by, bb):
            gx = max(bx + bb[2] - (ax + ab[3]), ax + ab[2] - (bx + bb[3]))
            gy = max(by + bb[0] - (ay + ab[1]), ay + ab[0] - (by + bb[1]))
            return max(gx, gy)
        for i, objs in enumerate(frames):
            if i >= len(path):
                break
            mx, my = path[i]
            bx = boxes[i] if i < len(boxes) else {}
            mb = bx.get("me") or me_def
            for slot, kind, ox, oy, hp in objs:
                g = gap(mx, my, mb, ox, oy, bx.get(slot) or ob_def)
                if g <= self.BOSS_MARGIN:
                    return (f"the boss (kind {kind}) would come {max(0, g) // DOT} dots near the player at t={t0 + i + 1} "
                            f"along the plan (the formation ends at t={t_end})")
        self.log(f"[perfect] formation {key}: the boss is on the field, but it does not come near the plan "
                 f"(checked {len(frames)} frames)")
        return None

    # Diverting the aim of parabolic attacks (kinds 10-12) that launch midway through a plan
    #   An attack waits 27 runs after appearing, then aims at the player X at the launch frame (see tss_p2_agent.Agent.lure_goal).
    #   Horizontal speed at launch is "(aimed X - current X) / T" (T: frames until the attack reaches the player's height), vertical speed
    #   does not depend on the player position (confirmed in the simulator). So if the player X at launch is off by d,
    #   the attack X τ frames after launch is off by d × τ / T.
    #   1. When an attack appears (during the plan, or before it starts and launching midway), look ahead once, past the launch,
    #      the case of continuing the plan as is (player path and attack path)
    #   2. If the attack comes closer than AIM_SAFE, among the sideways shifts (k frames) allowed by the dodge table (tss_dodge)
    #      that finish at the moment of launch, recompute the attack path with the formula above and choose the one that gets farthest away
    #   3. Press that direction from k frames before launch (no shots). Then return to the plan
    BUBBLE12 = True            # check for missed bubbles in formation 12 (tss_bubble12.py)
    AIM_DODGE = True
    AIM_DRY = False            # for testing: only predict, do not side-step
    AIM_AFTER = 110            # how many frames after launch to look ahead
    AIM_SAFE = 20 * DOT        # divert the aim if the attack comes closer than this
    AIM_GAIN = 6 * DOT         # only use diversions that gain at least this much distance
    AIM_DIRS = (4, 8, 5, 9)    # left, right, up-left, up-right
    # Formula filter (2026-12-18; --no-aim-prefilter disables it): before the lookahead, compute with formulas
    # (tss_attack_formula.hit_chance) the chance that an attack before launch (kind 10 or 11) comes near the plan's path, and skip
    # the lookahead when it is below AIM_PRE_P (no need to divert the aim). The formulas know the flight type, flight time and
    # aiming rules, but not the random offset of the target X or whether the attack is destroyed on the way (the chance adds up
    # that random offset). One formula call takes about 0.1 ms, one lookahead about 5 ms (checked with 7 records and the lookahead).
    # The player's path is the plan's path (tss_plan_paths; as in _death_run, the player approaches it from the current position at its speed).
    # To allow for drift from that path, the near distance is AIM_PRE_PAD wider than AIM_SAFE.
    # AIM_PRE_DRY: for testing. Only counts the chance, never skips the lookahead, and compares with its result (--aim-pre-dry)
    # AIM_PRE_DEV: when the player is farther than this from the plan's path now, use the lookahead instead of the formula
    # (in the 2026-12-18 test (15 rounds), all 5 attacks the formula missed were in plans started 23-76 dots from the waiting
    # position or in the middle of a plan after a dodge)
    AIM_PREFILTER = True
    AIM_PRE_P = 0.03
    AIM_PRE_PAD = 6 * DOT
    AIM_PRE_DEV = 8 * DOT
    AIM_PRE_DRY = False

    # rechecking dodges / side-steps / waits while they run (every MOVE_RECHECK frames; 0 disables; --no-move-recheck):
    # look ahead the rest of the move + MOVE_RECHECK_TAIL frames from the current state, and if life drops, stop the move and
    # choose again with _dodge_decision (continue the plan / another dodge / give up the plan for normal dodging).
    # Side-steps diverting an attack's aim (AIM_DODGE) are also rechecked at the state where they start: if life drops either
    # when side-stepping right now or when the reply is MOVE_START_LAG frames late, do not side-step.
    # Checked every frame (at the 2026-12-08 hit, checking every 3 frames found the hit only one frame before it, too late)
    MOVE_RECHECK = 1
    MOVE_RECHECK_TAIL = 4
    MOVE_START_LAG = 2
    # at most AIM_PER_FRAME aim checks (_aim_plan) per frame. When less than AIM_MIN_LEFT seconds of this frame's time
    # (FRAME_BUDGET) remain, leave it for the next frame (the 2026-12-08 hit: the end-of-dodge check, checks of two attacks and
    # the plan check came in the same frame, and the reply was 2 frames late)
    AIM_PER_FRAME = 1
    AIM_MIN_LEFT = 0.015
    AIM_MIN_SOFT = 0.008       # if less than this is left of the soft time (FRAME_SOFT), put it off to the next frame (2026-12-09)

    def _shift_hits_now(self, s, ctl, t, d, k):
        """whether life drops when pressing d for k frames from now (plan frame t) and then going back to the plan
        (also checks the case where the reply is MOVE_START_LAG frames late and the ship follows the plan meanwhile)"""
        if self.plan_sim is None or s.regs is None:
            return False
        try:
            lead = self._plan_inputs(s, ctl, t, self.MOVE_START_LAG) if self.MOVE_START_LAG else []
            for pre in ([d] * k, list(lead) + [d] * k):
                if self._return_run(s, ctl, t, pre, len(pre) + self.MOVE_RECHECK_TAIL)[0]:
                    return True
                if not self.MOVE_START_LAG:
                    break
        except Exception as e:
            self.log(f"[perfect] shift check failed ({e})")
        return False

    def _move_recheck(self, s, key, ctl, t):
        """recheck while dodging / side-stepping / waiting. None to keep going. If life drops, stop the move and return
        _dodge_decision's answer ("continue" / (direction, k)), or "stop" when giving up the plan"""
        if self.plan_sim is None or s.regs is None:
            return None
        self.move_check_next = t + self.MOVE_RECHECK
        dir_, until, back, waited = self.dodging
        pre = [dir_] * max(0, until - t) + [0] * max(0, back - max(t, until))
        self.move_stats["checked"] += 1
        try:
            hurt = self._return_run(s, ctl, t, pre, len(pre) + self.MOVE_RECHECK_TAIL)[0]
        except Exception as e:
            self.log(f"[perfect] move check failed ({e})")
            return None
        if not hurt:
            return None
        from tss_dodge import DIR_NAME
        self.move_stats["stopped"] += 1
        what = f"{DIR_NAME.get(dir_, dir_)} for {until - t} more frames" if t < until else f"waiting {back - t} more frames"
        self.log(f"[perfect] formation {key}: t={t} the current move ({what}) would be hit: stop it and choose again")
        self.dodging = None
        self.safe_until = -1
        act = self._dodge_decision(s, key, ctl, t, why="a hit ahead on the current move")
        return "stop" if act is None else act

    def _aim_check(self, s, key, ctl, t):
        ag = self.agent
        if ag is None or self.plan_sim is None or s.regs is None or self.dodge_table is None or self.pre_dodge is not None:
            return
        if self.AIM_PER_FRAME and (self._time_left() < self.AIM_MIN_LEFT or self._soft_left() < self.AIM_MIN_SOFT):
            self.aim_stats["deferred"] += 1
            return
        n_checked = 0
        for slot, a in list(ag.att_track.items()):
            if slot in self.aim_checked or a["launch"] is not None or a["appear"] is None:
                continue
            pre = None
            if self.AIM_PREFILTER:
                lin = a["appear"] + ag.LAUNCH_WAIT - ag.logic_t
                if lin >= 11:
                    t0 = time.perf_counter()
                    try:
                        pre = self._aim_pre(s, key, t, slot, lin)
                    except Exception as e:
                        self.log(f"[perfect] aim prefilter failed ({e})")
                    if pre is not None:
                        self.aim_pre_stats["formula_s"] += time.perf_counter() - t0
                        self.aim_pre_stats["n_formula"] += 1
                    if pre is not None and pre < self.AIM_PRE_P and not self.AIM_PRE_DRY:
                        self.aim_checked.add(slot)
                        self.aim_stats["prefiltered"] += 1
                        continue
            if self.AIM_PER_FRAME and n_checked >= self.AIM_PER_FRAME:
                self.aim_stats["deferred"] += 1
                return
            self.aim_checked.add(slot)
            lin = a["appear"] + ag.LAUNCH_WAIT - ag.logic_t          # until launch (game logic runs)
            if lin < 11:
                continue                                              # no time to side-step
            self.aim_stats["checked"] += 1
            n_checked += 1
            self._aim_last_d0 = None
            t0 = time.perf_counter()
            r = self._aim_plan(s, key, ctl, t, slot, lin)
            self.aim_pre_stats["sim_s"] += time.perf_counter() - t0
            self.aim_pre_stats["n_sim"] += 1
            if pre is not None:
                # Compare the formula's chance with the lookahead (attacks that did not come near or whose launch was not seen count as "far")
                d0 = self._aim_last_d0
                near = d0 is not None and d0 < self.AIM_SAFE
                band = "p<0.03" if pre < 0.03 else ("p<0.1" if pre < 0.1 else ("p<0.3" if pre < 0.3 else "p>=0.3"))
                k_ = f"{band} sim {'near' if near else 'far'}"
                self.aim_pre_stats[k_] = self.aim_pre_stats.get(k_, 0) + 1
                if near and pre < self.AIM_PRE_P:
                    self.log(f"[perfect] formation {key}: t={t} aim prefilter would have missed attack (slot {slot}): "
                             f"formula {pre:.3f}, prediction {d0 // DOT} dots; {self._aim_pre_dbg} / sim {self._aim_last_dbg}")
            if r is not None:
                a["aim"] = "dry" if self.AIM_DRY else "shifted"
                if not self.AIM_DRY:
                    self.pre_dodge = r
                    return

    def _aim_pre(self, s, key, t, slot, lin):
        """Formula filter: chance (0 to 1) that an attack before launch (slot slot; starts moving after lin logic runs) comes
        closer than AIM_SAFE + AIM_PRE_PAD to the plan's path. None for attacks the formulas do not handle (kind 12, flight type 3
        or more) or when the plan has no path"""
        if s.ram is None or self.active is None or self.plan_paths is None:
            return None
        o = P.P2F + slot * 0x100
        b = bytes(s.ram[o:o + 0x100])
        if not b[0x28] or b[0x7B] not in (10, 11) or b[0xA1] > 2 or AF.s(b, 0x0C) or AF.s(b, 0x0E):
            return None
        pp = self.plan_paths.get(key, self.active[1], self.lib["plans"].get(key, []))
        if pp is None:
            return None
        at = pp[1]
        v = self.cur_speed(s.ram)
        x0, y0 = s.x, s.y
        px, py = at(t)
        if max(abs(x0 - px), abs(y0 - py)) > self.AIM_PRE_DEV:
            self.aim_pre_stats["off_path"] = self.aim_pre_stats.get("off_path", 0) + 1
            return None
        n = lin + self.AIM_AFTER
        path = []
        for u in range(n + 1):
            tx, ty = at(t + u)
            lim = v * u
            path.append((x0 + max(-lim, min(lim, tx - x0)), y0 + max(-lim, min(lim, ty - y0))))
        # The lookahead's "launch" is the frame it starts moving (lin). The formula's rem is one frame earlier, when the speed is set
        p, _ = AF.hit_chance(b, path, near=self.AIM_SAFE + self.AIM_PRE_PAD, n=n, rem=max(1, lin - 1))
        self._aim_pre_dbg = (f"type {b[0xA1]} kind {b[0x7B]} a3 {b[0xA3]} a8 {b[0xA8]} pos ({AF.w(b, 2):#06x},{AF.w(b, 0):#06x}) "
                             f"lin {lin} me ({x0:#06x},{y0:#06x}) path@launch ({path[lin - 2][0]:#06x},{path[lin - 2][1]:#06x}) "
                             f"path@end ({path[-1][0]:#06x},{path[-1][1]:#06x})")
        return p

    def _aim_plan(self, s, key, ctl, t, slot, lin):
        from tss_dodge import clone_controller
        c = clone_controller(ctl)
        c.sim = self.plan_sim

        # The state before lookahead frame i (from 1) is the agent's state at time t + i - 1. The input the agent returns at that time
        # (plan_bits) takes effect in the game from the next logic run (= lookahead frame i), so frame i is given the input returned at t + i - 1
        # (2026-12-03: previously the input of t + i was given, predicting the player one frame ahead of reality)
        def inp(i):
            return plan_bits(c, t + i - 1)[0]
        n = lin + self.AIM_AFTER
        sim = self.plan_sim
        keep, sim.record_boxes = sim.record_boxes, False        # only the attack objects and our position are used
        try:
            pred = sim.predict_run(s.ram, s.regs, n, kinds=(10, 11, 12), p2_input=inp)
        finally:
            sim.record_boxes = keep
        me = sim.last_player_path
        att = []
        for fr in pred:
            p = [(x, y) for sl, k_, x, y, hp in fr if sl == slot]
            if not p:
                break
            att.append(p[0])
        m = min(len(att), len(me))
        L = next((i for i in range(1, m) if att[i] != att[i - 1]), None)      # launch frame (lookahead index)
        if L is None:
            return None
        dist = lambda i, ax, mx_: max(abs(ax - mx_), abs(att[i][1] - me[i][1]))
        d0 = min((dist(i, att[i][0], me[i][0]) for i in range(L, m)), default=1 << 30)
        self._aim_last_d0 = d0
        i0 = min(range(L, m), key=lambda i: dist(i, att[i][0], me[i][0]), default=L)
        self._aim_last_dbg = (L, me[L - 1], i0, att[i0] if i0 < m else None, me[i0] if i0 < m else None)
        if d0 >= self.AIM_SAFE:
            return None
        self.aim_stats["danger"] += 1
        # T: frames for the attack to come down to the player's height at launch
        my = me[L - 1][1]
        T = next((i - L for i in range(L + 1, len(att)) if att[i - 1][1] >= my > att[i][1]), None)
        if not T or T < 10:
            return None
        tL = t + L                                    # launch in plan frames
        cands_ = []
        speed = self.cur_speed(s.ram)
        best = None
        for k in (10, 20):
            a0 = tL - k
            if a0 <= t:
                continue
            for d, kk in self.dodge_table.allowed(key, a0, self.active[1] if self.active else None):
                if kk != k or d not in self.AIM_DIRS:
                    continue
                sh = speed * k * (1 if d & 8 else -1)
                # while shifted it widens up to sh, and returns to 0 while returning (k frames)
                def me_x(i):
                    j = i - (L - k)
                    if j <= 0:
                        return me[i][0]
                    if j <= k:
                        return me[i][0] + sh * j // k
                    return me[i][0] + sh * max(0, 2 * k - j) // k
                dmin = min(dist(i, att[i][0] + sh * (i - L) // T, me_x(i)) for i in range(max(1, L - k), m))
                cands_.append((dmin, a0, d, k))
        need = max(self.AIM_SAFE, d0 + self.AIM_GAIN)
        best = None
        unsafe = 0
        for c_ in sorted(cands_, reverse=True):
            if c_[0] < need:
                break
            if self.AIM_SAFE_CHECK and not self._shift_safe(s, ctl, t, c_[1], c_[2], c_[3]):
                unsafe += 1                   # touches zako (or attacks) at the shifted position
                continue
            best = c_
            break
        if best is None and unsafe:
            self.aim_stats["no_shift"] += 1
            self.agent.att_track[slot]["aim"] = "noshift"
            self.log(f"[perfect] formation {key}: t={t} attack (slot {slot}) launching at t={tL} will come {d0 // DOT} dots "
                     f"near the plan; every shift that helps would touch a zako ({unsafe} tried)")
            return None
        if best is None and cands_:
            best = max(cands_)
        if best is None or best[0] < need:
            self.aim_stats["no_shift"] += 1
            self.agent.att_track[slot]["aim"] = "noshift"
            self.log(f"[perfect] formation {key}: t={t} attack (slot {slot}) launching at t={tL} will come {d0 // DOT} dots "
                     f"near the plan; no shift helps" + (f" (best {best[0] // DOT} dots)" if best else ""))
            return None
        dmin, a0, d, k = best
        return (a0, d, k, f"attack (slot {slot}) launching at t={tL} would come {d0 // DOT} dots near the plan "
                          f"(after shifting: {dmin // DOT} dots)")

    # when side-stepping to divert an attack's aim, look ahead whether the player touches zako or attacks at the shifted position
    # (MAME test 2026-12-02: after --prep made plans start near the waiting position, hits from touching zako at the shifted position increased)
    AIM_SAFE_CHECK = True
    SHIFT_CONTACT = 7 * DOT    # while shifted until a while after returning, consider it touching if closer than this to a formation zako center
    # also check this many frames after returning. 12 -> 24 (replay of the 2026-12-06 match against 1.2.1: after shifting or dodging,
    # the player went back to the plan and, just after the checked range, moved under a falling attack and was hit)
    SHIFT_AFTER = 24
    # When replies are late, the side-step input stays for a few frames (2026-12-03 test play: after shifting toward a column of zako,
    # the return was delayed by late replies and the player touched a zako). Also check with the same criterion with the shift extended by SHIFT_LAG frames
    SHIFT_LAG = 4

    def _shift_path(self, s, ctl, t, a0, d, k, plan_only=False, lag=0):
        """From a0 (plan frame), press d for k frames (as planned if plan_only), then look ahead the movement returning to the plan.
        (life dropped?, closest distance to a formation zako center from a0 to a0 + k + SHIFT_AFTER)"""
        from tss_dodge import clone_controller
        sim = self.plan_sim
        rd = sim.u.mem_read
        c = clone_controller(ctl)
        c.sim = sim
        life0 = s.ram[LIFE]
        st = {"hurt": False, "min": 1 << 30}
        end = a0 + k + lag + self.SHIFT_AFTER

        # The state before lookahead frame i (from 1) is the agent's state at time t + i - 1. The input the agent returns at that time
        # (plan_bits) takes effect in the game from the next logic run (= lookahead frame i), so frame i is given the input returned at t + i - 1
        # (2026-12-03: previously the input of t + i was given, predicting the player one frame ahead of reality)
        def inp(i):
            tt = t + i - 1
            if tt > a0:
                if rd(0x100000 + LIFE, 1)[0] < life0:
                    st["hurt"] = True
                    raise _LureStop()
                blk = rd(0x100000 + P.P2F, 30 * 0x100)
                py, px = struct.unpack(">HH", rd(0x105900, 4))
                for k_ in P.mask_slots(P.zako_mask(blk, 0)):
                    zy, zx = struct.unpack_from(">HH", blk, k_ * 0x100)
                    st["min"] = min(st["min"], max(abs(zx - px), abs(zy - py)))
            if not plan_only and a0 <= tt < a0 + k + lag:
                return d
            return plan_bits(c, tt)[0]
        try:
            P.run_quiet(sim, s.ram, s.regs, max(1, end - t + 1), inp)
        except _LureStop:
            pass
        return st["hurt"], st["min"]

    def _shift_safe(self, s, ctl, t, a0, d, k):
        """Whether the side-step does not lose life and does not come closer to formation zako than following the plan (or not closer than SHIFT_CONTACT)"""
        if self.plan_sim is None or s.regs is None:
            return True
        for lag in ((0, self.SHIFT_LAG) if self.SHIFT_LAG else (0,)):
            hurt, mn = self._shift_path(s, ctl, t, a0, d, k, lag=lag)
            if hurt:
                return False
            if mn >= self.SHIFT_CONTACT:
                continue
            bk = (t, a0, k + lag)
            base = self._shift_base.get(bk) if hasattr(self, "_shift_base") else None
            if base is None:
                base = self._shift_path(s, ctl, t, a0, d, k + lag, plan_only=True)[1]   # as planned (checked over the same time span)
                if not hasattr(self, "_shift_base") or any(k_[0] != t for k_ in self._shift_base):
                    self._shift_base = {}
                self._shift_base[bk] = base
            if mn < base - DOT:                                  # shifting comes closer than following the plan
                return False
        return True

    def _danger_act(self, s, key, ctl, t):
        """The judgement when a dangerous object is near (during a plan and in its first frame). "continue" if the plan can go on, the
        input to dodge, or None after giving up the plan when no dodge helps"""
        act = self._dodge_decision(s, key, ctl, t) if self.DODGE else None
        if act is None:
            o = self._danger_obj(s)
            self._finish(False, f"danger at t={t}: kind {o.kind} {max(abs(o.x - s.x), abs(o.y - s.y)) // DOT} dots, "
                                f"back to dodging" + (f" (after {self.n_dodges} dodges)" if self.n_dodges else ""))
            return None
        if act != "continue":
            dir_, k = act
            w = self.verified_wait if self.verified_wait else 0
            self.verified_wait = 0
            self.dodging = [dir_, t + k, t + k + w, w]
            self.n_dodges += 1
            return dir_
        return act

    # The check in the frame that starts a plan (disable with --no-start-check; 2026-12-26):
    # The first frame just returns the plan's input, and dangerous objects are checked from the next frame on. A plan often does not shoot, so
    # an attack that normal play was shooting down stayed alive, and giving up the plan in the next frame could be too late (in a corner with
    # few ways out). So if one frame of the plan would leave no way out, the judgement is made at once instead of in the next frame: dodge
    # right away if the plan can go on after it, otherwise do not start the plan and keep shooting in normal play. If a way out remains, the
    # movement is the same as before (if the plan is given up in the next frame, normal play chooses its move again at once;
    # tss_p2_agent.Agent.RESUME_NOW)
    START_CHECK = True
    WAY_DIRS = (8, 4, 2, 0, 10, 6, 9, 5, 1)       # the order in which the ways out are checked (in the records, 1-3 are enough)

    def _way_out(self, s, ctl, t):
        """Whether one frame of the plan is still in time: from the next frame on, moving in some direction with normal play's firing does
        not get hit (lookahead of DODGE_H frames; stops at the first one found)"""
        H = self.DODGE_H
        b = self._plan_inputs(s, ctl, t, 1)[0]
        fires = self.agent._cand_fires(s)[:H - 1] if self.agent is not None else []
        for d in self.WAY_DIRS if fires else ():
            if self._time_left() < 0.003:
                break
            ev = self._eval_dodges(s, [[[b] + [d | f for f in fires]]])[0]
            if ev is not None and ev[6] > H:
                return True
        return False

    def _start_check(self, s, key, t):
        """The check in the frame that starts a plan. Returns the same values as _danger_act ("continue" if the plan can start as it is)"""
        if self.demo or not self.START_CHECK or not self._danger(s):
            return "continue"
        ctl = self.active[2]
        if self.DODGE and self.evaluator is not None and self.plan_sim is not None and s.regs is not None:
            try:
                if self._way_out(s, ctl, t):
                    return "continue"
                self.log(f"[perfect] formation {key}: t={t} one more frame of the plan would leave no way out: decide now")
            except Exception as e:
                self.log(f"[perfect] formation {key}: t={t} start check failed ({e}): decide now")
        act = self._danger_act(s, key, ctl, t)
        if act == "continue":
            self.safe_until = -1            # check again in the next frame
        return act

    def _dodge_decision(self, s, key, ctl, t, why="danger"):
        """When a dangerous object is near: "continue" (continuing the plan does not get hit) / (direction, k) (dodge) / None (abandon the plan)"""
        self.verified_wait = 0
        if t <= self.safe_until:
            return "continue"
        allowed = self.dodge_table.allowed(key, t, self.active[1] if self.active else None) if self.dodge_table else []
        H = self.DODGE_H
        use_sim = self.evaluator is not None and self.plan_sim is not None and s.regs is not None
        if use_sim:
            # evaluate first the candidates that were not evaluated in the previous frame because of the time limit
            carry = self.dodge_carry
            self.dodge_carry = None
            first = [dk for dk in carry[2] if dk in allowed] if carry and carry[0] == key and carry[1] == t - 1 else []
            rest = [dk for dk in allowed if dk not in first]
            seqs = lambda lst: [[d] * min(k, H) + [0] * max(0, H - k) for d, k in lst]
            try:
                plan_seq = self._plan_inputs(s, ctl, t, H)
                evs = self._eval_dodges(s, [[plan_seq] + seqs(first), seqs(rest)])
            except Exception as e:
                self.log(f"[perfect] dodge: prediction failed ({e}); stop the plan")
                return None
            ev_of = dict(zip(first + rest, evs[1:]))
            cut = [dk for dk in allowed if ev_of.get(dk) is None]
            if cut:
                self.dodge_stats["eval_cut"] += 1
            real_hit = lambda ev: ev[6]
            if real_hit(evs[0]) > H and (not self.CONTINUE_MARGIN or evs[0][1] > self.CONTINUE_GAP):
                self.safe_until = t + 3            # re-check every 3 frames
                if self.dodge_log != (key, "continue"):
                    self.log(f"[perfect] formation {key}: t={t} {why} nearby, but the plan is predicted safe: continue")
                    self.dodge_log = (key, "continue")
                self.dodge_stats["continue"] += 1
                return "continue"
            best = None
            safe = []
            for (d, k) in allowed:
                ev = ev_of.get((d, k))
                if ev is None or real_hit(ev) <= H:
                    continue
                sc = (ev[0], ev[1], -k)            # boxes approach later, larger gap, shorter
                safe.append((sc, (d, k)))
                if best is None or sc > best[0]:
                    best = (sc, (d, k))
            # if the hit when following the plan is still some frames away (it can be carried to the next frame), the rescue
            # lookaheads are cut at the soft time (FRAME_SOFT)
            soft = real_hit(evs[0]) > self.RESCUE_CARRY_MIN
            if best is not None and self.RESCUE and self.RESCUE_DODGE_CHECK:
                # look ahead dodge candidates to the formation end after returning to the plan, and choose those that keep the perfect
                r = self._rescue_soft(soft, s, key, ctl, t, why, dodges=[dk for _sc, dk in sorted(safe, reverse=True)],
                                      only_dodges=True)
                if r is not None and r != "pending":
                    return r
            if best is not None and self.DODGE_VERIFY:
                # the evaluation above assumes "stop after dodging". Actually the player returns to the plan, so look ahead the dodge-and-return movement
                # for k + DODGE_TAIL frames and choose, best first, those that really do not hit (2026-12-04 test play:
                # after dodging down for 20 frames, returning to the plan moved toward a boss coming straight down and hit it at the bottom of the screen)
                best = self._verify_dodges(s, ctl, t, [dk for _sc, dk in sorted(safe, reverse=True)], key)
            if best is None and cut and real_hit(evs[0]) > self.RESCUE_CARRY_MIN:
                # some candidates were left unevaluated by the time limit: if the hit when following the plan is still
                # some frames away, follow the plan for one more frame and evaluate the rest first in the next frame
                # (the same idea as the rescue's "pending")
                self.dodge_carry = (key, t, cut)
                self.dodge_stats["carried"] += 1
                return "continue"
            if best is None:
                self.dodge_stats["none"] += 1
                if allowed:
                    self.log(f"[perfect] formation {key}: t={t} no safe dodge among {len(allowed)} allowed")
                if (self.RESCUE and self.RESCUE_SKIP_NEAR and real_hit(evs[0]) <= self.RESCUE_SKIP_NEAR):
                    # following the plan hits soon: skip the time-consuming rescue lookahead and leave it to normal evasion at once (do not delay the reply)
                    return None
                if self.RESCUE:
                    r = self._rescue_soft(soft, s, key, ctl, t, why, dodges=list(allowed))
                    if r == "pending":
                        # candidates could not all be checked within this frame's time. If the hit when following the plan is still further ahead,
                        # continue the plan for just one frame and check the remaining candidates on the next frame
                        if real_hit(evs[0]) > self.RESCUE_CARRY_MIN:
                            self.rescue_stats["carried"] += 1
                            return "continue"
                        r = None
                    if r is not None:
                        return r
                return None
        else:
            # without --rom: among allowed (direction, k), the one that gets farthest from the dangerous object (assuming it moves straight at its current movement)
            objs = [o for o in s.objects if o.kind in self.DANGER_KINDS]
            best = None
            for d, k in allowed:
                v_ = self.cur_speed(s.ram)
                vx = (v_ if d & 8 else 0) - (v_ if d & 4 else 0)
                vy = (v_ if d & 1 else 0) - (v_ if d & 2 else 0)
                dmin = 1 << 30
                for i in range(1, H + 1):
                    j = min(i, k)
                    mx, my = s.x + vx * j, s.y + vy * j
                    for o in objs:
                        dmin = min(dmin, max(abs(o.x + o.dx * i - mx), abs(o.y + o.dy * i - my)))
                if dmin >= self.ATTACK_NEAR and (best is None or dmin > best[0]):
                    best = (dmin, (d, k))
            if best is None:
                self.dodge_stats["none"] += 1
                return None
        d, k = best[1]
        from tss_dodge import DIR_NAME
        self.dodge_stats["dodge"] += 1
        self.dodge_log = (key, "dodge", t)
        self.log(f"[perfect] formation {key}: t={t} dodge {DIR_NAME.get(d, d)} for {k} frames, then back to the plan")
        return (d, k)

    # evaluating dodge candidates (2026-12-09): in the C evaluation, candidates whose inputs begin the same way (such as
    # pressing the same direction for k frames) run that part only once (DODGE_SHARE = -1; same results). The evaluation
    # stops after DODGE_EVAL_BUDGET seconds (or earlier if little of this frame's time is left; the follow-the-plan
    # candidate is always evaluated). Candidates left unevaluated are evaluated first in the next frame. Before, there was
    # no limit; one evaluation took 14-20 ms, and the reply often missed the frame
    DODGE_EVAL_BUDGET = 0.010
    DODGE_SHARE = -1

    def _eval_dodges(self, s, batches):
        """batches: a list of groups of candidate input sequences (evaluated from the first group). Returns the results
        in the concatenated order (None for candidates not evaluated)"""
        import time
        lim = self.DODGE_EVAL_BUDGET or None
        if self.frame_deadline is not None:
            left = max(0.0, self._time_left() - 0.003)
            lim = left if lim is None else min(lim, left)
        dl = None if lim is None else time.perf_counter() + lim
        out = []
        for i, b in enumerate(batches):
            if not b:
                continue
            if out and dl is not None and time.perf_counter() >= dl:
                out += [None] * len(b)
                continue
            try:
                out += self.evaluator(s, b, share=self.DODGE_SHARE, deadline=dl)
            except TypeError:                    # an evaluator that does not take share or deadline (old wiring)
                out += self.evaluator(s, b)
        return out

    DODGE_VERIFY = True
    # after dodging and returning to the plan, also confirm no hit for this many frames. 16 -> 32 (same reason as SHIFT_AFTER).
    # Besides life not dropping, the boxes' gap over this whole range must be larger than CONTINUE_GAP (no grazing)
    DODGE_TAIL = 32
    # Check before returning to the plan (RETURN_CHECK): when a dodge ends, look ahead the move back to the plan for RETURN_LOOK
    # frames. If life drops, or the boxes' gap becomes CONTINUE_GAP or less (crossing an attack's path, moving under a falling
    # attack), try waiting in place for RETURN_WAITS frames before returning, in order, and wait if one is safe (at most
    # RETURN_WAIT_MAX frames in total per dodge). The plan controllers head straight to the plan's next position at full speed and do
    # not avoid attacks (2026-12-06 replay: after dodging right, going back left passed 11 dots from an attack, then stopped right
    # under another attack to shoot and was hit). When choosing a dodge (_verify_dodges), if no dodge is safe returning right away,
    # dodges that wait before returning are also tried
    RETURN_CHECK = True
    RETURN_LOOK = 32
    RETURN_WAITS = (6, 12, 18)
    RETURN_WAIT_MAX = 24
    RESCUE_SKIP_NEAR = 6       # if following the plan hits within this many frames, do not do the rescue lookahead

    def _return_run(self, s, ctl, t, pre, n):
        """From now (frame t of the plan), give the inputs pre (dodge, wait), then look ahead the move back to the plan for n frames.
        (whether life dropped, smallest gap between boxes (None without path_gap), the inputs given)"""
        from tss_dodge import clone_controller
        sim = self.plan_sim
        life0 = s.ram[LIFE]
        c = clone_controller(ctl)
        c.sim = sim
        out = []
        hurt = [False]

        def inp(i):
            tt = t + i - 1
            if i > 1 and sim.u.mem_read(0x100000 + LIFE, 1)[0] < life0:
                hurt[0] = True
                raise _LureStop()
            b = pre[i - 1] if i - 1 < len(pre) else plan_bits(c, tt)[0]
            out.append(b)
            return b
        frames = None
        try:
            frames = sim.predict_run(s.ram, s.regs, n, kinds=self.gap_kinds, p2_input=inp)
            if bytes(sim.u.mem_read(0x100000 + LIFE, 1))[0] < life0:
                hurt[0] = True
        except _LureStop:
            pass
        gap = None
        if not hurt[0] and frames is not None and self.path_gap is not None:
            gap = self.path_gap(sim, frames)
        return hurt[0], gap, out

    def _return_safe(self, hurt, gap):
        return not hurt and (gap is None or gap > self.CONTINUE_GAP)

    def _return_wait(self, s, key, ctl, t, waited):
        """When a dodge ends: 0 if returning to the plan right away is fine, else the frames to wait in place (see RETURN_CHECK)"""
        if self.plan_sim is None or s.regs is None:
            return 0
        self.return_stats["checked"] += 1
        try:
            hurt, gap, _ = self._return_run(s, ctl, t, [], self.RETURN_LOOK)
            if self._return_safe(hurt, gap):
                return 0
            why = "would be hit" if hurt else f"would come within {gap / DOT:.1f} dots of an object"
            for w in self.RETURN_WAITS:
                if waited + w > self.RETURN_WAIT_MAX or self._time_left() <= 0.003:
                    break
                hurt_w, gap_w, _ = self._return_run(s, ctl, t, [0] * w, w + self.RETURN_LOOK)
                if self._return_safe(hurt_w, gap_w):
                    self.return_stats["wait"] += 1
                    self.log(f"[perfect] formation {key}: t={t} going back to the plan now {why}: "
                             f"wait {w} frames here first")
                    return w
        except Exception as e:
            self.log(f"[perfect] return check failed ({e})")
            return 0
        self.return_stats["unsafe"] += 1
        self.log(f"[perfect] formation {key}: t={t} going back to the plan now {why}, and waiting does not help: go back")
        return 0

    def _verify_dodges(self, s, ctl, t, dodges, key):
        """Of dodges (best first), look ahead dodging and returning to the plan for k + DODGE_TAIL frames, and return one where life
        does not drop, the boxes' gap over that range is larger than CONTINUE_GAP, and the gap over the first DODGE_H frames is also
        larger than CONTINUE_GAP (as (score, (d, k)); None if none). If returning right away fails, also try waiting RETURN_WAITS
        frames after the dodge before returning, and put the chosen wait in self.verified_wait.
        Stop checking once the per-frame time (FRAME_BUDGET) is used up (the first one is always checked)"""
        H = self.DODGE_H
        self.verified_wait = 0
        waits = (0,) + (tuple(self.RETURN_WAITS) if self.RETURN_CHECK else ())
        n_ = 0
        for d, k in dodges:
            for w in waits:
                if n_ > 0 and self._time_left() <= 0.003:
                    self.dodge_stats["verify_timeout"] = self.dodge_stats.get("verify_timeout", 0) + 1
                    return None
                if w > self.RETURN_WAIT_MAX:
                    break
                n_ += 1
                hurt, gap, out = self._return_run(s, ctl, t, [d] * k + [0] * w, k + w + self.DODGE_TAIL)
                if hurt:
                    self.dodge_stats["verify_hit"] = self.dodge_stats.get("verify_hit", 0) + 1
                    continue
                if not self._return_safe(hurt, gap):
                    self.dodge_stats["verify_graze"] = self.dodge_stats.get("verify_graze", 0) + 1
                    continue
                seq = (out + [0] * H)[:H]
                ev = self.evaluator(s, [seq])[0]
                if ev[6] > H and ev[1] > self.CONTINUE_GAP:
                    self.verified_wait = w
                    if w:
                        self.dodge_stats["verify_wait"] = self.dodge_stats.get("verify_wait", 0) + 1
                        self.log(f"[perfect] formation {key}: t={t} going back right after the dodge is not safe: "
                                 f"wait {w} frames after it")
                    return ((ev[0], ev[1], -k), (d, k))
                self.dodge_stats["verify_close"] = self.dodge_stats.get("verify_close", 0) + 1
        return None

    # Rescue before aborting: when the short-range (DODGE_H frames) lookahead shows "continuing the plan gets hit, and the dodge table's dodges do not work either",
    # do not abandon at once; look ahead the following changes to the formation end, and if one perfects without being hit, continue with it.
    #   1. shift shot times (only the next shot / all remaining by ±1-4 frames)
    #   2. dodge and return to the plan (those allowed by the dodge table, then 8 directions x RESCUE_KS frames)
    #   3. in addition to 2, delay shots by the dodge time (k frames) (only the next shot / all remaining)
    #   4. evade without firing (when the chain has started or no shots remain; RESCUE_EVADE below)
    # The lookahead uses the same input as the actual movement (press the direction while dodging, then back to the controller; the plan's shots go through _filter_fire).
    # The chosen one is confirmed to also satisfy the short-range judgement (box gap larger than CONTINUE_GAP).
    # RESCUE_DODGE_CHECK: even when the dodge table has safe dodges, first choose ones that keep the perfect after returning to the plan
    # (previously the one with the best short-range evaluation was chosen, and the chain sometimes broke after returning). If none is found, choose as before
    RESCUE = True
    RESCUE_DODGE_CHECK = True
    RESCUE_MAX = 400           # maximum lookahead frames (if the formation has not ended by then, considered a failure)
    RESCUE_BUDGET = 0.6        # upper limit of lookahead time per rescue (seconds)
    RESCUE_SHIFTS = (1, -1, 2, -2, 3, -3, 4, -4)
    RESCUE_DIRS = (4, 8, 1, 2, 5, 9, 6, 10)    # left, right, up, down, up-left, up-right, down-left, down-right
    RESCUE_KS = (4, 8, 12)
    # 4. Evade without firing (EvadeController): abandon the plan and move to the current position or an edge position (LURE_CANDS) while avoiding formation zako,
    #    waiting for the chain to end (also after dodging). Effective when the chain is already progressing and no more shots are needed.
    #    If found, this control is treated as the rest of the plan from then on (same as lure, moving to the edge after detonation)
    RESCUE_EVADE = True
    RESCUE_DEBUG = False       # for testing: log all candidates tried in the rescue and their results
    # Real-time limit (2026-12-03 test play: a rescue lookahead took 184-612 ms, during which MAME could not wait for replies
    # (Lua py_timeout = 0.05 s) and proceeded with the previous input; input stopped for 6+ frames and the player was hit).
    # FRAME_BUDGET: time allowed for thinking per frame (seconds since step was called). None = no limit (for tests where the game waits for replies).
    # The rescue lookahead is cut off at this deadline; if candidates remain and the hit when following the plan is more than RESCUE_CARRY_MIN frames away,
    # continue the plan for one frame and check the remaining candidates on the next frame (up to RESCUE_BUDGET seconds in total)
    FRAME_BUDGET = None
    # 2026-12-26: 6 -> 16. With 6, the plan went on without a safe dodge after a hit was predicted, and when it was stopped there was no way
    # out and a bomb was used (third record of 12/26, formation 13; there was a way out until 4 frames before). --rescue-carry changes it
    RESCUE_CARRY_MIN = 16
    # FRAME_SOFT: the soft time for one frame (seconds; 2026-12-09). Work that can be carried to the next frame (rescue
    # lookaheads while the hit when following the plan is still some frames away, the aim-shift check, the check of moving
    # to the edge to lure attacks) is cut at this time. Using up to FRAME_BUDGET makes the reply miss the frame (16.7 ms)
    # and slows the game down. Not used when FRAME_BUDGET is None
    FRAME_SOFT = 0.012

    def _time_left(self):
        import time
        if self.frame_deadline is None:
            return 1e9
        dl = min(self.frame_deadline, self.soft_deadline) if (self.soft_on and self.soft_deadline) else self.frame_deadline
        return dl - time.time()

    def _rescue_soft(self, soft, *a, **k):
        """The same as _rescue. If soft, the lookaheads are cut at the soft time (FRAME_SOFT; the rest continues in the
        next frame)"""
        self.soft_on = bool(soft)
        try:
            return self._rescue(*a, **k)
        finally:
            self.soft_on = False

    def _soft_left(self):
        """Time left until the soft deadline (FRAME_SOFT), in seconds"""
        import time
        return 1e9 if self.soft_deadline is None else self.soft_deadline - time.time()

    def _full_check(self, s, key, ctl, entry, t, dodge=None, ids=None, delta=0, alt=None):
        """From now (plan frame t), dodge with dodge = (direction, k) (None: no dodge), shift shots ids by delta,
        and look ahead continuing the plan to the formation end. (perfect without hit?, input sequence, description). None if shifting is not possible.
        alt: control used instead of the plan (e.g. EvadeController that evades without firing; followed after dodging)"""
        import types, time
        from tss_dodge import clone_controller
        sim = self.plan_sim
        rd = sim.u.mem_read
        c = clone_controller(alt if alt is not None else ctl)
        c.sim = sim
        e2 = entry
        if ids:
            e2 = shift_shot_targets(entry, c, t, self.st_used, ids, delta, shot_char(self))
            if not shift_shots(c, ids, delta, t):
                return None
        fp = self._fire_ns()
        life0 = s.ram[LIFE]
        st = {"res": None, "prev": None, "chain": None, "lost": 0}
        out = []

        dl = None if self.frame_deadline is None else time.time() + self._time_left()

        def inp(i):
            tt = t + i - 1
            if dl is not None and time.time() > dl:
                st["res"] = "out of time"
                raise _LureStop()
            # Read only the objects of the 2P field (_filter_fire also looks only at these) and 2P's life and formation values
            # (copying a wider range takes more time)
            if rd(0x100000 + LIFE, 1)[0] < life0:
                st["res"] = f"hit at t={tt}"
                raise _LureStop()
            blk = rd(0x100000 + P.P2F, 30 * 0x100)
            cur = P.zako_mask(blk, 0)
            over, _, _, _, n_, chain = rd(0x100000 + S2 + 0x50A, 6)      # script finished, number that came, number destroyed by explosions
            died = 0 if st["prev"] is None else st["prev"] & ~cur
            if died:
                st["lost"] += max(0, len(P.mask_slots(died)) - (chain - st["chain"]) % 256)
                if st["lost"] >= 2:
                    st["res"] = f"2 zako lost outside the chain by t={tt}"
                    raise _LureStop()
            st["prev"], st["chain"] = cur, chain
            if over != 0 and not cur:
                st["res"] = "perfect" if (n_ > 0 and chain + 1 == n_) else f"over at t={tt}: {chain} of {n_} by explosion"
                st["end"] = tt
                raise _LureStop()
            if dodge is not None and tt < t + dodge[1]:
                b = dodge[0]
            else:
                b_, u_ = plan_bits(c, tt)
                b = b_ if alt is not None else PerfectPlayer._filter_fire(fp, b_, u_, key, e2, blk, P.P2F)
            out.append(b)
            return b
        try:
            P.run_quiet(sim, s.ram, s.regs, self.RESCUE_MAX, inp)
        except _LureStop:
            pass
        res = st["res"] or f"not over by t={t + self.RESCUE_MAX}"
        if res == "out of time":
            return "timeout"
        if res != "perfect":
            return False, out, res
        # short-range judgement (same criterion as when continuing the plan)
        H = self.DODGE_H
        seq = (out + [0] * H)[:H]
        ev = self.evaluator(s, [seq])[0]
        if not (ev[6] > H and ev[1] > self.CONTINUE_GAP):
            return False, out, f"perfect at t={st['end']}, but too close in the next {H} frames (gap {ev[1] // DOT} dots)"
        return True, out, f"perfect at t={st['end']}"

    def _rescue(self, s, key, ctl, t, why, dodges=(), only_dodges=False):
        """Rescue before aborting (described above). If found, returns "continue" or (direction, k); if shots are shifted, the actual plan
        (controller and shot_targets) is shifted too. None if not found"""
        import time
        if self.plan_sim is None or s.regs is None or self.evaluator is None or not self.active:
            return None
        from tss_dodge import DIR_NAME
        entry = self.active[1]
        t0 = time.time()
        shots = plan_shots(ctl, t)
        nxt = [shots[0][0]] if shots else []
        alls = [i for i, _f in shots]
        cands = []                                   # (dodge or None, shots to shift, amount, description)
        if only_dodges:
            for d, k in dodges:
                cands.append(((d, k), None, 0, ""))
        else:
            shift = [(None, nxt, dl, f"shift the next shot by {dl:+d}") for dl in self.RESCUE_SHIFTS if nxt]
            shift += [(None, alls, dl, f"shift all {len(alls)} remaining shots by {dl:+d}")
                      for dl in self.RESCUE_SHIFTS if len(alls) > 1]
            seen = set()
            table, other = [], []
            for dk in list(dodges) + [(d, k) for k in self.RESCUE_KS for d in self.RESCUE_DIRS]:
                if dk not in seen:
                    seen.add(dk)
                    (table if dk in dodges else other).append((dk, None, 0, ""))
            delay = []
            for k in self.RESCUE_KS:
                for d in self.RESCUE_DIRS:
                    if alls:
                        delay.append(((d, k), nxt, k, f"and delay the next shot by {k}"))
                    if len(alls) > 1:
                        delay.append(((d, k), alls, k, f"and delay all remaining shots by {k}"))
            evade = []
            chain = s.ram[S2 + 0x50F] > 0                # the chain (detonation) has already started
            if self.RESCUE_EVADE and (chain or not shots):
                # evade without firing: at the current position (avoiding zako only) and at edge positions (LURE_CANDS). Also after dodging
                goals = [("stay", None)] + [(nm, (gx, gy)) for nm, gx, gy in self.LURE_CANDS]
                evade += [(None, None, 0, f"stop shooting and evade ({nm})", g) for nm, g in goals]
                evade += [((d, k), None, 0, "then stop shooting and evade (stay)", None)
                          for k in self.RESCUE_KS for d in self.RESCUE_DIRS]
                n_first = len(evade)                     # current position, and current position after dodging (tried first)
                evade += [((d, k), None, 0, f"then stop shooting and evade ({nm})", g)
                          for nm, g in goals[1:] for k in self.RESCUE_KS for d in self.RESCUE_DIRS]
            else:
                n_first = 0
            # order: if no shots remain, evading without firing first (returning to the plan would only move).
            # if shots remain, continuing the plan first (evading without firing only when the chain has started)
            if not shots:
                cands = evade + table + other
            else:
                cands = shift + table + evade[:n_first] + other + delay + evade[n_first:]
        if not cands:
            return None
        cands = [c_ if len(c_) == 5 else c_ + (False,) for c_ in cands]     # 5th: goal when evading without firing (False: continue the plan)
        # whether this continues one that timed out on the previous frame (same formation, same kind of rescue, continuing from the previous frame)
        rk = (key, only_dodges)
        start, spent = 0, 0.0
        # (2026-12-26: the place to resume is kept for each kind of rescue. A frame can check twice, so resuming at the same t is also
        # allowed. Before, there was only one place, and checking both kinds in turn started over from the first candidate every frame)
        rr = self.rescue_resume.pop(only_dodges, None)
        if rr is not None and rr[0] == rk and 0 <= t - rr[1] <= 2:
            start, spent = rr[2], rr[3]
        else:
            self.rescue_stats["dodge_checked" if only_dodges else "tried"] += 1
        n = 0
        found = None
        last = ""
        timed_out = False
        i = start
        while i < len(cands):
            dk, ids, dl, desc, eg = cands[i]
            if time.time() - t0 + spent > self.RESCUE_BUDGET:
                break
            if self._time_left() <= 0.002:
                timed_out = True
                break
            alt = EvadeController(self.plan_sim, eg) if eg is not False else None
            r = self._full_check(s, key, ctl, entry, t, dk, ids, dl, alt=alt)
            if r == "timeout":
                timed_out = True
                if i == start:
                    i += 1             # skip candidates that cannot be checked even within one frame's time (so as not to stay stuck on the same one)
                break
            i += 1
            if r is None:
                continue
            n += 1
            ok, _inputs, res = r
            last = res
            if self.RESCUE_DEBUG:
                self.log(f"[perfect]   rescue candidate: dodge={dk} shift={dl if ids else 0} evade={eg} {desc}: {res}")
            if ok:
                found = (dk, ids, dl, desc, res, eg)
                break
        ms = int((time.time() - t0) * 1000)
        if found is None and timed_out and i < len(cands) and time.time() - t0 + spent <= self.RESCUE_BUDGET:
            self.rescue_resume[only_dodges] = (rk, t, i, spent + time.time() - t0)
            self.rescue_stats["out_of_time"] += 1
            if self.RESCUE_DEBUG:
                self.log(f"[perfect] formation {key}: t={t} rescue ({why}): out of time after {i} of {len(cands)} ({ms} ms)")
            return "pending"
        if found is None:
            if not only_dodges:
                self.log(f"[perfect] formation {key}: t={t} rescue ({why}): none of {i} variants keeps the perfect "
                         f"({ms} ms; last: {last})")
            return None
        dk, ids, dl, desc, res, eg = found
        if eg is not False:
            # from here on, evade without firing (treated like lure, moving to the edge after detonation: danger checks and rescue continue with this control)
            self.lure = EvadeController(self.shim, eg)
            self.lure_wait_plan = None
            self.rescue_stats["evade"] += 1
        if ids:
            self.active[1] = shift_shot_targets(entry, ctl, t, self.st_used, ids, dl, shot_char(self))
            shift_shots(ctl, ids, dl, t)
            if dl > 0:
                self.det_extra += dl            # the detonation may be delayed too: delay the deadline (DET_DEADLINE)
        if eg is not False:
            what = (f"dodge {DIR_NAME.get(dk[0], dk[0])} for {dk[1]} frames, " if dk else "") + desc
        else:
            what = (f"dodge {DIR_NAME.get(dk[0], dk[0])} for {dk[1]} frames then back to the plan" if dk else "continue the plan") \
                + (f" ({desc})" if desc else "")
        if only_dodges:
            self.rescue_stats["dodge_kept"] += 1
            self.log(f"[perfect] formation {key}: t={t} {why} nearby: {what} — the full lookahead keeps the perfect "
                     f"({res}; {n} checked, {ms} ms)")
        else:
            self.rescue_stats["rescued"] += 1
            self.log(f"[perfect] formation {key}: t={t} rescue ({why}): {what} — the full lookahead keeps the perfect "
                     f"({res}; {n} checked, {ms} ms)")
        if dk is None:
            self.safe_until = t + 3
            return "continue"
        self.dodge_stats["dodge"] += 1
        self.dodge_log = (key, "dodge", t)
        return dk

    # formations (script numbers) for which the perfect is given up early on zako contact. Those prone to zako contact because of the detonation position
    ZAKO_GUARD = {15, 25, 30}
    GUARD_IN_DEMO = False      # for testing: also give up early on zako contact in the demo
    GUARD_NO_SIM = False       # even without --rom, give up based on the current-movement estimate (in tests gave up 71 of 101 times; too many)
    GUARD_NEAR = 32 * DOT      # check when a formation zako is closer than this
    GUARD_LOOK = 12            # without --rom: how many frames ahead to look at the current movement
    GUARD_HIT = 7 * DOT        # without --rom: consider it a hit if closer than this

    def _zako_near(self, s):
        return any(o.kind in (1, 2, 3) and max(abs(o.x - s.x), abs(o.y - s.y)) < self.GUARD_NEAR for o in s.objects)

    def _zako_guard(self, s, key, ctl, t):
        """"continue" / (direction, k) / None (give up). With --rom, lookahead (also while a bubble pops and the zako comes out, following the game's routines)"""
        if t <= self.safe_until:
            return "continue"
        if self.evaluator is not None and self.plan_sim is not None and s.regs is not None:
            return self._dodge_decision(s, key, ctl, t, why="zako")
        if not self.GUARD_NO_SIM:
            return "continue"        # not used without --rom (the current-movement estimate gave up too often)
        for o in s.objects:
            if o.kind not in (1, 2, 3):
                continue
            for i in range(0, self.GUARD_LOOK + 1):
                if max(abs(o.x + o.dx * i - s.x), abs(o.y + o.dy * i - s.y)) < self.GUARD_HIT:
                    return None
        self.safe_until = t + 2
        return "continue"

    # checking the HP of shot targets (uses the shot_targets that tss_shot_targets.py put into plans; per character where it differs:
    # shot_targets_by_char)
    SHOT_CHECK = True

    def _filter_fire(self, bits, t, key, entry, ram, base=0):
        """Do not fire if the zako targeted by the shot the plan is about to fire is already at or below the target HP (or has no bubble left, or is gone).
        Handles formation zako that come out with reduced HP, e.g. early in stage 1.
        ram: the RAM from byte base on (counted from $100000). Only the objects of the 2P field are used"""
        # remember the order zako appeared (from the plan start)
        for z in P.mask_slots(P.zako_mask(ram, P.P2F - base)):
            if z not in self.zorder_seen:
                self.zorder_seen.add(z)
                self.zorder.append(z)
        if not (bits & 16) or not self.SHOT_CHECK:
            return bits
        tg = entry_shot_targets(entry, shot_char(self))
        if not tg:
            return bits
        rec = None
        for i, (f, k, hp0, bub0) in enumerate(tg):
            if i in self.st_used or abs(f - t) > 2:
                continue
            if rec is None or abs(f - t) < abs(tg[rec][0] - t):
                rec = i
        if rec is None:
            return bits
        self.st_used.add(rec)
        f, k, hp0, bub0 = tg[rec]
        if k >= len(self.zorder):
            return bits                       # the target has not appeared yet (differs from the plan): fire as is
        o = P.P2F - base + self.zorder[k] * 0x100
        alive = ram[o + 0x28] and ram[o + 0x7B] in P.ZAKO_KINDS
        hp, bub = ram[o + 0x90], ram[o + 0x7C]
        skip = None
        if not alive:
            skip = "already gone"
        elif bub0 and bub != 1:
            skip = "the bubble is already off"
        elif not bub0 and hp <= hp0 - 1:
            skip = f"its health is already {hp} (the plan expects {hp0} before this shot)"
        if skip:
            self.log(f"[perfect] formation {key}: t={t} skip the shot at zako #{k + 1}: {skip}")
            return bits & ~16
        return bits

    # judging missed zako (abandon the plan once the perfect can no longer be achieved)
    FAIL_CHECK = True
    CHAIN_GAP = 45             # after detonation, if no zako is destroyed by the chain for this many frames, the chain is considered over
                               # (a blast appears 8 frames after destruction and lasts about 29 frames)

    # One-shot move (ONE_SHOT; --no-one-shot turns it off; 2026-12-19): a perfect needs blast kills + 1 = zako that came, so
    # when a chain or blast left over from the previous formation takes this whole formation by blasts, it is no perfect
    # (11 times in the five 12/19 records; all 6 at night were during a plan). During a plan, before the detonation, while a
    # blast is on the field or blast kills went up, every ONE_SHOT_EVERY frames (at most ONE_SHOT_TRIES times) look ahead
    # with the one-shot move (OneShotController) to the end of the formation; switch to it if that ends in a perfect and
    # going on with the plan does not (after the shot, the move to the edge (LURE) may still be used)
    ONE_SHOT = True
    ONE_SHOT_EVERY = 4
    ONE_SHOT_TRIES = 6

    @staticmethod
    def _shots_up(ram):
        """Whether a 2P shot is in the air"""
        return any(ram[a - 0x100000 + 0x28] for a in P.SHOT_OBJS)

    @staticmethod
    def _blasts(ram):
        """Whether a blast (kind 0 object) is on the 2P field"""
        return any(ram[P.P2F + k * 0x100 + 0x28] and ram[P.P2F + k * 0x100 + 0x7B] == 0 for k in range(30))

    ONE_SHOT_CANDS = 6

    def _one_shot_job(self):
        """Check whether to switch to the one-shot move (generator; yields after each look-ahead). Takes the state, time and
        plan control from self.os_ctx = (s, t, ctl) each time. First look ahead with the one-shot candidates (chase a zako,
        or wait at an X on the zako's way; at most ONE_SHOT_CANDS), and if one ends in a perfect, also with the plan.
        (column, description) to switch, None to keep the plan"""
        ok = lambda r: r[0] is not None and not r[1] and r[2][0] > 0 and r[2][1] + 1 == r[2][0]
        s, t, _ = self.os_ctx
        found = None
        for col in ([None] + self._os_columns(s))[:self.ONE_SHOT_CANDS]:
            s, t, _ = self.os_ctx
            r = self._lure_sim(s, t, OneShotController(self.plan_sim, col))
            self.os_stats["sims"] += 1
            yield
            if ok(r):
                found = (col, r)
                break
        if found is None:
            return None
        from tss_dodge import clone_controller
        s, t, ctl = self.os_ctx
        c = clone_controller(ctl)
        c.sim = self.plan_sim
        ra = self._lure_sim(s, t, lambda tt: plan_bits(c, tt)[0])
        self.os_stats["sims"] += 1
        if ok(ra):
            self.os_stats["kept"] += 1
            return None
        col, rb = found
        pa = (f"{ra[2][1]} of {ra[2][0]} by explosion" if ra[2] else "not over") + (", hit" if ra[1] else "")
        how = "chase a zako" if col is None else f"wait at X {col:#06x}"
        return col, (f"a chain or blast left on the field is taking this formation before the detonation; the plan would "
                     f"end with {pa}: shoot just one zako instead ({how}; perfect predicted, "
                     f"{rb[2][1]} of {rb[2][0]} by explosion)")

    # Fever chain bridge (FEVER_BRIDGE; --no-fever-bridge turns it off; 2026-12-19): a zako shot during a chain adds no
    # hit, but its blast joins the chain and the zako it catches add hits (docs/zako_and_blasts.md ch. 3). In a fever,
    # every hit from the 2nd sends a fast attack (flagged normal/reverse attack), and a higher hit count gives a higher
    # level (health) (docs/attacks.md). In the 12/19 night records, the next formation often came while the previous
    # chain in a fever was still alive (one chain spanned three formations for 35 hits). In a fever, while a plan runs
    # and the 2P chain goes on, every BRIDGE_EVERY frames (at most BRIDGE_TRIES times) look ahead to the end of the
    # formation with the plan and with the one-shot candidates (OneShotController: shoot one more zako of this
    # formation); switch to the one with the most hits if it raises the top hit count by BRIDGE_MIN or more, is not hit,
    # and stays a perfect when the plan would be one. The plan look-ahead drops shots as in play, and dodges
    # BRIDGE_DODGE_LEAD frames before a hit (dodge-table candidates; at most BRIDGE_DODGE_HITS times). If it is hit even
    # so, do not compare (without dodges the plan looks worse than it is; that lost two perfects in a test). The chosen
    # candidate must meet the same conditions with 1P doing nothing too (BRIDGE_VERIFY)
    FEVER_BRIDGE = True
    BRIDGE_EVERY = 6
    BRIDGE_TRIES = 10
    BRIDGE_MIN = 3
    BRIDGE_MIN_PERFECT = 5     # the same when the plan is predicted to be a perfect (a wrong look-ahead loses the perfect)
    BRIDGE_VERIFY = 2          # how many candidates to check again with 1P doing nothing
    BRIDGE_DODGE_HITS = 2      # how many hits to dodge in the plan look-ahead at most
    BRIDGE_DODGE_LEAD = 12     # start dodging this many frames before the hit
    BRIDGE_DODGE_DEFAULT = [(d, k) for k in (8, 16) for d in (4, 8, 2, 1, 6, 10, 5, 9)]
    BRIDGE_DODGE_CANDS = 8     # how many dodges to try for one hit at most
    # Spawn shot (FEVER_SPAWN; turn off with --no-fever-spawn; 2026-12-19): when the chain bridge (one shot) has no
    # candidate, in a fever give up the perfect and shoot zako coming out of a group's spawn point. All zako of a formation
    # group are made on top of each other at the spawn point (outside the top of the screen, e.g. X $D000, Y $B800) and
    # leave onto their path one at a time (the "wait" in the appendix of docs/zako_and_blasts.md). Shots cannot reach the
    # spawn point itself (shots vanish around Y $B250 and the player only moves up to X $CFA0), but killing a zako that has
    # just left, near the spawn point, lets the blast catch the rest still there, so the whole group joins the chain
    # (checked in the simulator: the group (3 yellow) from frame 2137 of 20261219_230746, killed right after it comes out
    # with 2 shots, gives 3 hits).
    # A look-ahead with the player not moving or firing gives the group's zako movement and the frame the chain ends
    # (_spawn_tracks). Up to SPAWN_CANDS candidates that fire to meet a zako after it leaves, once it is low enough for a
    # shot, before the chain ends (_spawn_cands; from the current height, or after moving up to SPAWN_UP_Y) are looked
    # ahead; among those that shoot into the running chain (first target), take no hit, send at least SPAWN_MIN_SENT more
    # attacks and keep the top hit count, take the one sending the most. Then add a shot at the next group if that
    # sends more (at most SPAWN_MAX_TARGETS targets). Also check with 1P doing nothing, and again from the state when the
    # check is over
    FEVER_SPAWN = True
    SPAWN_TOP = 0xB400         # highest zako Y a shot reaches
    SPAWN_UP_Y = 0x9000        # height of the candidates that move up to fire (the shot gets there sooner)
    SPAWN_MAX_HP = 2           # aim only at zako with at most this health (at most 2 shots in the air)
    SPAWN_LATER = 4            # besides the first frame low enough, also try hitting this many frames later
    SPAWN_SLACK = 8            # start firing more than this many frames after the look-ahead state (time to check; one
                               # look-ahead takes a few ms, 1-2 per frame; not used if already past when the check is over)
    SPAWN_CANDS = 6            # first-target candidates at most
    SPAWN_MORE = 3             # next-target candidates at most
    SPAWN_MAX_TARGETS = 2      # targets at most
    SPAWN_GAP = 12             # the next target starts firing more than this many frames after the previous one
    SPAWN_MIN_SENT = 2         # least increase in attacks sent

    # Spawn shot into the next formation (stops together with FEVER_SPAWN; 2026-12-20): in a fever, when a formation ends
    # with the 2P chain still going, shoot zako coming out of the spawn point of the next formation's group, to join the
    # next formation to the chain. After a formation ends it takes about 20 logic frames until the next formation is chosen
    # and its zako are made at the spawn point (the wait at the end of $x502), and the chain ends with the last blast
    # (about 33 logic frames). Shots take 7-20 logic frames to get there, so firing must start under that spawn point before
    # the next formation comes out. The next formation is known at that point from the simulator look-ahead (it runs the
    # same, random numbers included: in record 231840, script, direction and spawn positions matched at all 22 places;
    # tss_formation_seq's prediction was also right at all 45 places at that point).
    # From the state at formation over, find the next formation's zako movement and the chain end frame with a look-ahead
    # where the player does not move or fire (_spawn_tracks), look ahead with the candidates that hit before the chain
    # ends (_spawn_cands; _chain_sim, 1P idle), and among those that shoot into the running chain, are not hit, and make
    # the total health of the attacks sent (level + 1; the level is set by the hit count when queued: attack_level) at
    # least SPAWN_NEXT_MIN_HP larger than the estimate "if the next formation's plan is a perfect" (what the current chain
    # sends + what the new chain sends at hits 2-n, n being the next formation's zako count), pick the largest (zako not
    # killed by the end of the look-ahead do not count). Not used when the fever is over SPAWN_NEXT_FEVER_AT logic frames
    # after the next formation's zako appear (take the next formation's perfect bonus instead. Record 232940, f=81091:
    # 3 more attacks sent, but the perfect was lost and 5 zako escaped). Check that it is not hit with the simulator's 1P
    # either, and that the state now, after the checks, still meets the same conditions.
    # Once picked, do not start the next formation's plan. After the targets are through, stay put (moving away from zako)
    # until the shot zako dies, the chain ends, the next formation ends, or SPAWN_NEXT_HOLD logic frames pass, then leave it
    # to normal play (staying put let the rest of the zako escape; test of 2026-12-20). When something dangerous
    # (_danger) comes near, continue only when a look-ahead says DODGE_H more frames of it are not hit (_xs_safe);
    # otherwise stop at once and leave it to normal play
    SPAWN_NEXT_SLACK = 8       # start firing after this many logic frames from the looked-ahead state (time for checks)
    SPAWN_NEXT_FEVER_AT = 60   # used only if the fever lasts this many logic frames after the next formation's zako appear
    SPAWN_NEXT_HOLD = 200      # at most this many logic frames staying put after the targets are through
    SPAWN_NEXT_MIN_HP = 3      # the total health of the attacks sent must beat the estimate by at least this

    def _chain_sim(self, s, t, ctl, p1=None, after_over=False):
        """Look-ahead with control ctl. dict(over=frame the formation ended or None, hurt, came, chain=zako that came and
        blast kills, peak=top 2P chain hit count, sent=attacks put on the send queue, hp=total health of the attacks sent
        (from the hit count when queued, by attack_level), shot=time of the one-shot kill).
        p1: 1P input (None: the simulator's default). after_over: from the state at formation over, look ahead until the
        next formation ends (it is not over until zako have come out once)"""
        ram = s.ram
        sim = self.plan_sim
        rd = sim.u.mem_read
        seen = [not after_over]
        life0 = ram[LIFE]
        st = dict(over=None, hurt=False, came=0, chain=0, peak=ram[S2 + 0x8F1], sent=0, wr=ram[S2 + 0xAF1], shot=None,
                  bridge=0, hist=[ram[S2 + 0x8F1]] * 3, hp=0)

        def inp(i):
            m = rd(0x100000 + S2, 0xAF2)
            st["peak"] = max(st["peak"], m[0x8F1])
            k = (m[0xAF1] - st["wr"]) & 31
            st["sent"] += k
            st["hp"] += k * (attack_level(m[0x8F1]) + 1)
            st["wr"] = m[0xAF1]
            st["came"], st["chain"] = m[0x50E], m[0x50F]
            if m[0x14] < life0:
                st["hurt"] = True
                raise _LureStop()
            st["hist"].append(m[0x8F1])
            if st["shot"] is None and getattr(ctl, "killed", getattr(ctl, "done", False)):
                # ctl saw the kill in the previous frame's state. If the hit count one state before that (before the kill)
                # is not 0, the shot went into a running chain (with no chain, a shot kill starts one at 1 hit)
                st["bridge"] = st["hist"][-3]
                st["shot"] = t + i - 2            # plan time the one-shot zako died
            if m[0x50A] != 0 or not seen[0]:
                if P.zako_mask(rd(0x100000 + P.P2F, 30 * 0x100), 0):
                    seen[0] = True
                elif m[0x50A] != 0 and seen[0]:
                    st["over"] = i - 1
                    raise _LureStop()
            return ctl(t + i - 1)
        try:
            P.run_quiet(sim, ram, s.regs, self.LURE_CHECK_MAX, inp, p1)
        except _LureStop:
            pass
        return st

    def _fire_ns(self):
        """A copy of the plan state for _filter_fire (changing it in a look-ahead leaves the real state alone)"""
        import types
        return types.SimpleNamespace(zorder=list(self.zorder), zorder_seen=set(self.zorder_seen), st_used=set(self.st_used),
                                     SHOT_CHECK=self.SHOT_CHECK, agent_char=self.agent_char,
                                     cur_even=getattr(self, "cur_even", False), cur_fever=getattr(self, "cur_fever", False),
                                     cur_orb=getattr(self, "cur_orb", False),
                                     log=lambda *a: None)

    def rest_inputs(self, s, sim, hold=0):
        """The inputs if the running plan just goes on (a function that gives the input of lookahead frame i, from 1). hold:
        buttons kept held. During a dodge, the dodge ends first and then the plan goes on. For looking ahead from outside the
        plan (tss_boss_lure, tss_orb_charge)"""
        from tss_dodge import clone_controller
        key, entry, ctl = self.active[:3]
        for c in (self.lure, self.oneshot):
            if c is not None and not getattr(c, "done", False):
                ctl = c
                break
        # the time of this state (called before step, so the count kept by step, cur_ticks, is still the previous state's)
        ticks = getattr(s, "ticks", None)
        t = ((self._logic(s.ram, s.frame) if ticks is None else ticks) - self.lc0) & 0xFFFF
        c = clone_controller(ctl)
        c.sim = sim
        fp = self._fire_ns()
        dg = self.dodging
        keep = 16 if ctl is self.oneshot else 0     # a one-shot is not tied to the plan's targets: never called off (as in step)
        rd = sim.u.mem_read

        def fn(i):
            tt = t + i - 1
            if dg is not None and tt < dg[2]:
                return dg[0] if tt < dg[1] else 0
            b_, u_ = plan_bits(c, tt)
            return (PerfectPlayer._filter_fire(fp, b_ & ~keep, u_, key, entry, rd(0x100000 + P.P2F, 30 * 0x100), P.P2F)
                    | (b_ & keep) | hold)
        return fn

    def _plan_chain_sim(self, s, key, ctl, entry, t, dodges=(), p1=None):
        """Look-ahead going on with the plan (drops shots as _full_check does). dodges = [(time, direction, k), ...]:
        from that time move that way for k frames (no fire). The same dict as _chain_sim, plus hit_t (plan time of a hit)"""
        from tss_dodge import clone_controller
        sim = self.plan_sim
        rd = sim.u.mem_read
        c = clone_controller(ctl)
        c.sim = sim
        fp = self._fire_ns()
        ram0 = s.ram
        life0 = ram0[LIFE]
        st = dict(over=None, hurt=False, hit_t=None, came=0, chain=0, peak=ram0[S2 + 0x8F1], sent=0, wr=ram0[S2 + 0xAF1])

        def inp(i):
            tt = t + i - 1
            m = rd(0x100000 + S2, 0xAF2)
            st["peak"] = max(st["peak"], m[0x8F1])
            st["sent"] += (m[0xAF1] - st["wr"]) & 31
            st["wr"] = m[0xAF1]
            st["came"], st["chain"] = m[0x50E], m[0x50F]
            if m[0x14] < life0:
                st["hurt"], st["hit_t"] = True, tt
                raise _LureStop()
            blk = rd(0x100000 + P.P2F, 30 * 0x100)
            if m[0x50A] != 0 and not P.zako_mask(blk, 0):
                st["over"] = i - 1
                raise _LureStop()
            for td, d, k in dodges:
                if td <= tt < td + k:
                    return d
            b_, u_ = plan_bits(c, tt)
            return PerfectPlayer._filter_fire(fp, b_, u_, key, entry, blk, P.P2F)
        try:
            P.run_quiet(sim, ram0, s.regs, self.LURE_CHECK_MAX, inp, p1)
        except _LureStop:
            pass
        return st

    def _bridge_job(self):
        """Check the fever chain bridge (generator; yields after each look-ahead). (column, description) or None"""
        perfect = lambda r: r["over"] is not None and r["came"] > 0 and r["chain"] + 1 == r["came"]
        # Going on with the plan: drop shots the same way as in play (_filter_fire); if it is hit, dodge a little
        # before (candidates from the dodge table, as dodges during a plan). If it is hit even so, do not compare
        s, t, ctl = self.os_ctx
        key, entry = self.active[0], self.active[1]
        dodges = []
        rp = self._plan_chain_sim(s, key, ctl, entry, t)
        self.os_stats["sims"] += 1
        yield
        for _ in range(self.BRIDGE_DODGE_HITS):
            if not rp["hurt"]:
                break
            th = rp["hit_t"]
            td = max(t, th - self.BRIDGE_DODGE_LEAD)
            cands = (self.dodge_table.allowed(key, td, entry) if self.dodge_table else []) or self.BRIDGE_DODGE_DEFAULT
            nxt = None
            for d, k in cands[:self.BRIDGE_DODGE_CANDS]:
                r = self._plan_chain_sim(s, key, ctl, entry, t, dodges + [(td, d, k)])
                self.os_stats["sims"] += 1
                yield
                if not r["hurt"] or r["hit_t"] > th + self.BRIDGE_DODGE_LEAD:
                    nxt = (td, d, k, r)
                    break
            if nxt is None:
                break
            dodges.append(nxt[:3])
            rp = nxt[3]
        if rp["hurt"]:
            return None      # hit even with dodges: nothing to compare with
        need = self.BRIDGE_MIN_PERFECT if perfect(rp) else self.BRIDGE_MIN
        good = []
        for col in ([None] + self._os_columns(s))[:self.ONE_SHOT_CANDS]:
            r = self._chain_sim(s, t, OneShotController(self.plan_sim, col, self.os_lost0))
            self.os_stats["sims"] += 1
            yield
            # Only shots into the running chain (a shot after the chain ended may look good because the new chain is
            # expected to catch sent attacks, but their aim is random, so this often misses)
            if (r["hurt"] or r["over"] is None or not r["bridge"] or (perfect(rp) and not perfect(r))
                    or r["peak"] < rp["peak"] + need):
                continue
            good.append((r["peak"], r["sent"], col is None, col, r))
        if not good:
            if self.FEVER_SPAWN:
                res = yield from self._spawn_search(s, t, ctl, dodges, rp)
                if res is not None:
                    return res
            return None
        # Also check with 1P doing nothing (attacks sent from 1P's chains are unknown to the look-ahead, so a chain that
        # goes on by catching them may not happen. In a test the shot counted on the previous chain going on, it ended
        # first, and the perfect was lost)
        idle = no_input(self.plan_sim)
        rq = self._plan_chain_sim(s, key, ctl, entry, t, dodges, p1=idle)
        self.os_stats["sims"] += 1
        yield
        best = None
        for _pk, _sn, _ch, col, r in sorted(good, key=lambda g: g[:3], reverse=True)[:self.BRIDGE_VERIFY]:
            r2 = self._chain_sim(s, t, OneShotController(self.plan_sim, col, self.os_lost0), p1=idle)
            self.os_stats["sims"] += 1
            yield
            if (r2["hurt"] or r2["over"] is None or not r2["bridge"] or ((perfect(rp) or perfect(rq)) and not perfect(r2))
                    or (not rq["hurt"] and r2["peak"] < rq["peak"] + need)):
                continue
            best = (col, r)
            break
        if best is None:
            return None
        col, r = best
        how = "chase a zako" if col is None else f"wait at X {col:#06x}"
        return col, (f"fever chain bridge: shoot one zako of this formation into the chain ({how}): top hit count "
                     f"{rp['peak']} -> {r['peak']}, attacks sent {rp['sent']} -> {r['sent']}"
                     + (f", shot at t={r['shot']} into the chain at {r['bridge']} hits" if r["shot"] is not None else "")
                     + (f" (the plan with {len(dodges)} dodges)" if dodges else "")
                     + (" (still a perfect)" if perfect(r) else ""))

    def _spawn_tracks(self, s, after_over=False):
        """Formation zako movement, and the frame the 2P chain ends (None if it does not), in a look-ahead where the
        player does not move or fire. ([[slot, kind, health, leave frame, [(frame, X, Y), ...]], ...], chain end frame).
        Frames are look-ahead input numbers (from 1). The leave frame is the first frame the zako moved from where it was made.
        after_over: from the state at formation over, look ahead until the next formation ends (it is not over until zako
        have come out once). Also returns, third, dict(made=frame zako first appeared, sent=attacks put on the send queue,
        hp=their total health (attack_level), peak=top hit count, fever=[fever or not, per frame])"""
        sim = self.plan_sim
        rd = sim.u.mem_read
        tr, out, end = {}, [], [None]
        info = dict(made=None, sent=0, hp=0, peak=s.ram[S2 + 0x8F1], fever=[], wr=s.ram[S2 + 0xAF1])

        def inp(i):
            m = rd(0x100000 + P.P2F, 30 * 0x100)
            live = P.mask_slots(P.zako_mask(m, 0))
            for k in live:
                o = k * 0x100
                y, x = struct.unpack_from(">HH", m, o)
                if k not in tr:
                    tr[k] = [k, m[o + 0x7B], m[o + 0x90], None, []]
                    out.append(tr[k])
                g = tr[k]
                if g[3] is None and g[4] and (x, y) != g[4][-1][1:]:
                    g[3] = i
                g[4].append((i, x, y))
            for k in [k for k in tr if k not in live]:
                del tr[k]
            w = rd(0x100000 + S2, 0xAF2)
            if end[0] is None and not w[0x8F1]:
                end[0] = i
            info["peak"] = max(info["peak"], w[0x8F1])
            k = (w[0xAF1] - info["wr"]) & 31
            info["sent"] += k
            info["hp"] += k * (attack_level(w[0x8F1]) + 1)
            info["wr"] = w[0xAF1]
            info["fever"].append(bool(w[0x251]))
            if live and info["made"] is None:
                info["made"] = i
            if w[0x50A] != 0 and not live and (info["made"] is not None or not after_over):
                raise _LureStop()
            return 0
        try:
            P.run_quiet(sim, s.ram, s.regs, self.LURE_CHECK_MAX, inp)
        except _LureStop:
            pass
        return out, end[0], info

    def _spawn_cands(self, tracks, px, py, after, end=None):
        """Spawn-shot target candidates [(frame to start firing, X, shots, fire Y or None, hit frame), ...] (earliest start
        first). after: start firing after this (plus the time to move from the current position). end: hit before this
        (None: no limit). For plain formation zako (no bubble zako or orbs) with health up to SPAWN_MAX_HP: fire to hit them
        at the first frame after they leave that they are low enough for a shot (SPAWN_TOP or lower), and SPAWN_LATER frames
        after that. X is the zako's X at the hit frame. Fire from the current height, or from SPAWN_UP_Y (when higher: a
        shot fired higher gets there sooner)"""
        out = []
        for gy in (None, self.SPAWN_UP_Y):
            fy = py if gy is None else gy
            if gy is not None and gy <= py:
                continue
            for _k, kind, hp, leave, pts in tracks:
                if kind != 1 or hp > self.SPAWN_MAX_HP or leave is None:
                    continue
                first = None
                for i, x, y in pts:
                    if i < leave or y > self.SPAWN_TOP:
                        continue
                    if y < fy + 0x1000 or (end is not None and i > end - 2):
                        break                   # near the player (no longer near the spawn point), or the chain ends
                    if first is not None and i < first + self.SPAWN_LATER:
                        continue
                    f = max(1, -(-(y - 0x300 - fy) // P.SHOT_VY))      # frames for a shot to get there (estimate)
                    tf = i - f
                    if tf < after + max(abs(x - px), abs(fy - py)) // P.PlanController.SPEED + 1:
                        continue
                    if all(abs(tf - c[0]) > 1 or abs(x - c[1]) >= 0x200 or c[3] != gy for c in out):
                        out.append((tf, x, hp, gy, i))
                    if first is not None:
                        break
                    first = i
        out.sort(key=lambda c: c[0])
        return out

    def _spawn_search(self, s, t, ctl, dodges, rp):
        """Pick spawn-shot (FEVER_SPAWN) candidates by look-ahead (generator; yields after each look-ahead).
        (targets, description) or None. targets is [(frame to start firing, X, shots, fire Y or None), ...] (frames since
        the plan start + PLAN_LEAD). The perfect is not needed. The first target must shoot into the running chain (bridge)"""
        tracks, end, _info = self._spawn_tracks(s)
        self.os_stats["sims"] += 1
        first = self._spawn_cands(tracks, s.x, s.y, self.SPAWN_SLACK, end)[:self.SPAWN_CANDS]
        if not first:
            return None             # no candidate hits before the chain ends
        yield
        px, py = s.x, s.y
        lost0 = self.os_lost0
        key = lambda r: (r["sent"], r["peak"])

        def run(tg, s_=s, t_=t, p1=None):
            return self._chain_sim(s_, t_, SpawnShotController(self.plan_sim, [(t + g[0],) + g[1:] for g in tg], t_, lost0),
                                   p1=p1)

        def gain(r, base):
            return (not r["hurt"] and r["over"] is not None and r["sent"] >= base["sent"] + self.SPAWN_MIN_SENT
                    and r["peak"] >= base["peak"])
        best = None
        for c in first:
            r = run([c[:4]])
            self.os_stats["sims"] += 1
            yield
            if r["bridge"] and gain(r, rp) and (best is None or key(r) > key(best[1])):
                best = ([c[:4]], r)
        if best is None:
            return None
        # Shoot the next group as well (starting more than SPAWN_GAP frames after the previous target): add it if it sends
        # more attacks or gives more hits
        for _ in range(self.SPAWN_MAX_TARGETS - 1):
            last = best[0][-1]
            add = None
            ly = py if last[3] is None else last[3]
            for c in self._spawn_cands(tracks, last[1], ly, last[0] + self.SPAWN_GAP)[:self.SPAWN_MORE]:
                tg = best[0] + [c[:4]]
                r = run(tg)
                self.os_stats["sims"] += 1
                yield
                if (not r["hurt"] and r["over"] is not None and r["bridge"] and key(r) > key(best[1])
                        and (add is None or key(r) > key(add[1]))):
                    add = (tg, r)
            if add is None:
                break
            best = add
        tg, r = best
        # More attacks sent even with 1P doing nothing (do not count on catching attacks sent from 1P)
        idle = no_input(self.plan_sim)
        rq = self._plan_chain_sim(s, self.active[0], ctl, self.active[1], t, dodges, p1=idle)
        self.os_stats["sims"] += 1
        yield
        r2 = run(tg, p1=idle)
        self.os_stats["sims"] += 1
        yield
        if not r2["bridge"] or not gain(r2, rq if not rq["hurt"] else dict(sent=0, peak=0)):
            return None
        # The game went on while checking: look ahead again from the current state; the first target must still be in
        # time, take no hit, and send more attacks
        s2, t2, _c = self.os_ctx
        if t2 + 2 > t + tg[0][0]:
            return None
        k0 = (s2.ram[S2 + 0xAF1] - s.ram[S2 + 0xAF1]) & 31      # attacks sent while checking
        r3 = run(tg, s2, t2)
        self.os_stats["sims"] += 1
        if r3["hurt"] or r3["over"] is None or r3["sent"] + k0 < rp["sent"] + self.SPAWN_MIN_SENT:
            return None
        where = ", ".join(f"X {x:#06x}" + (f" Y {y:#06x}" if y is not None else "") + f" from t={t + a}"
                          + (f" ({h} shots)" if h > 1 else "") for a, x, h, y in tg)
        return ([(t + g[0],) + g[1:] for g in tg],
                f"fever spawn shot (gives up the perfect): shoot {len(tg)} zako just out of the spawn point ({where}): "
                f"top hit count {rp['peak']} -> {r['peak']}, attacks sent {rp['sent']} -> {r['sent']}"
                + (f", first kill at t={r['shot']} into the chain at {r['bridge']} hits" if r["shot"] is not None else ""))

    def _xs_job(self):
        """Pick spawn-shot candidates into the next formation by look-ahead (generator; yields after each look-ahead).
        (targets, description) or None. The targets' frames are logic frames since the state at formation over
        (xs_ctx0) + 1"""
        s, _L0 = self.xs_ctx0
        tracks, end, info = self._spawn_tracks(s, after_over=True)
        self.os_stats["sims"] += 1
        made = info["made"]
        if made is None:
            return None
        cands = self._spawn_cands(tracks, s.x, s.y, self.SPAWN_NEXT_SLACK, end)[:self.SPAWN_CANDS]
        if not cands:
            return None                     # no candidate hits before the chain ends
        yield
        n = len(tracks)
        fv = info["fever"]
        k = made + self.SPAWN_NEXT_FEVER_AT
        fever_later = fv[min(k, len(fv)) - 1] if fv else False
        if not fever_later:
            return None                     # the fever ends soon: take the next formation's perfect (attack speed-up)
        # the estimate if the next formation's plan is a perfect: a new chain of 1-n hits, sending from the 2nd hit
        base_sent = info["sent"] + n - 1
        base_hp = info["hp"] + sum(attack_level(h) + 1 for h in range(2, n + 1))
        base_peak = max(info["peak"], n)
        idle = no_input(self.plan_sim)
        key = lambda r: (r["hp"], r["peak"])

        def run(tg, s_=s, t_=0, p1=idle):
            return self._chain_sim(s_, t_, SpawnShotController(self.plan_sim, tg, t_, None), p1=p1, after_over=True)

        def ok(r, k0=0):
            return not r["hurt"] and r["bridge"] and r["hp"] + k0 >= base_hp + self.SPAWN_NEXT_MIN_HP
        best = None
        for c in cands:
            r = run([c[:4]])
            self.os_stats["sims"] += 1
            yield
            if ok(r) and (best is None or key(r) > key(best[1])):
                best = ([c[:4]], r)
        if best is None:
            return None
        for _ in range(self.SPAWN_MAX_TARGETS - 1):
            last = best[0][-1]
            ly = s.y if last[3] is None else last[3]
            add = None
            for c in self._spawn_cands(tracks, last[1], ly, last[0] + self.SPAWN_GAP)[:self.SPAWN_MORE]:
                tg = best[0] + [c[:4]]
                r = run(tg)
                self.os_stats["sims"] += 1
                yield
                if ok(r) and key(r) > key(best[1]) and (add is None or key(r) > key(add[1])):
                    add = (tg, r)
            if add is None:
                break
            best = add
        tg, r = best
        # not hit with the simulator's 1P moves (attacks sent over) either
        r2 = run(tg, p1=None)
        self.os_stats["sims"] += 1
        yield
        if r2["hurt"]:
            return None
        # the game went on during the checks: look ahead again from the state now; still in time for the first target, and the same conditions
        s2, L2 = self.xs_ctx
        t2 = (L2 - _L0) & 0xFFFF
        if t2 + 2 > tg[0][0]:
            return None
        k0 = ((s2.ram[S2 + 0xAF1] - s.ram[S2 + 0xAF1]) & 31) * (attack_level(s2.ram[S2 + 0x8F1]) + 1)  # sent during the checks
        r3 = run(tg, s2, t2)
        self.os_stats["sims"] += 1
        if not ok(r3, k0):
            return None
        where = ", ".join(f"X {x:#06x}" + (f" Y {y:#06x}" if y is not None else "") + f" from t={a}"
                          + (f" ({h} shots)" if h > 1 else "") for a, x, h, y in tg)
        perf = r["over"] is not None and r["came"] > 0 and r["chain"] + 1 == r["came"]
        return tg, (f"fever spawn shot into the next formation (the chain is still going at {s.ram[S2 + 0x8F1]} hits; "
                    f"the next formation comes at t={made}): shoot {len(tg)} zako just out of the spawn point ({where}): "
                    f"top hit count {base_peak} -> {r['peak']}, attacks sent {base_sent} -> {r['sent']}, their health "
                    f"{base_hp} -> {r['hp']} (vs. a perfect plan)"
                    + (f", first kill at t={r['shot']} into the chain at {r['bridge']} hits" if r["shot"] is not None else "")
                    + (" (the next formation is still a perfect)" if perf else ""))

    def _xs_step(self, s, ram, in_round):
        """Call every frame while not running a plan. Starts and continues the checks for the spawn shot into the next
        formation, and returns the input while shooting (otherwise None)"""
        L = self._logic(ram, s.frame) if self.LOGIC_TIME else s.frame
        if self.xs is None and self.xs_job is None:
            if (not self.xs_tried and in_round and self.plan_sim is not None and s.regs is not None
                    and ram[S2 + 0x251] and ram[S2 + 0x8F1] and ram[S2 + 0x50A] != 0 and not P.Env.zako(ram)):
                # in a fever, a formation ended with the chain still going
                self.xs_tried = True
                self.xs_ctx0 = self.xs_ctx = (s, L)
                self.xs_life = ram[LIFE]
                self.xs_job = self._xs_job()
                self.os_stats["next_checked"] += 1
            return None
        if not in_round or ram[LIFE] < self.xs_life or (self.xs is not None and self._danger(s)
                                                         and not self._xs_safe(s, ram)):
            if self.xs is not None:
                o = self._danger_obj(s)
                self.log(f"[perfect] spawn shot into the next formation stopped: "
                         + (f"danger (kind {o.kind})" if o is not None else "hit or the round is over"))
            self.xs, self.xs_job = None, None
            return None
        if self.xs_job is not None:
            self.xs_ctx = (s, L)
            g, done = self._run_job(self.xs_job, "spawn shot")
            if done:
                self.xs_job = None
            if g:
                tg, msg = g
                self.xs = dict(ctl=SpawnShotController(self.shim, tg, 0, None), L0=self.xs_ctx0[1], prev=None, bits=None,
                               done_t=None, started=False)
                self.os_stats["next_spawned"] += 1
                self.log(f"[perfect] f={s.frame} {msg}")
            if self.xs is None:
                return None
        x = self.xs
        t = (L - x["L0"]) & 0xFFFF
        if self.LOGIC_TIME and t == x["prev"] and x["bits"] is not None:
            return x["bits"]                # slowdown, the game did not advance: keep the previous input
        c = x["ctl"]
        if c.done:
            if x["done_t"] is None:
                x["done_t"] = t
            over = x["started"] and ram[S2 + 0x50A] != 0 and not P.Env.zako(ram)
            if c.killed or not ram[S2 + 0x8F1] or over or t - x["done_t"] > self.SPAWN_NEXT_HOLD:
                self.log(f"[perfect] f={s.frame} spawn shot into the next formation done (t={t}, hits {ram[S2 + 0x8F1]}, "
                         f"{ram[S2 + 0x50F]} of {ram[S2 + 0x50E]} by explosion so far)")
                self.xs = None
                return None
        c.frame = t
        bits = c(t + 1)
        x["prev"], x["bits"] = t, bits
        return bits

    def _xs_safe(self, s, ram):
        """With a dangerous object near: whether DODGE_H more frames of the spawn shot into the next formation are not hit
        (checked the same way as the plan's "continue"; once checked, not checked again for 3 logic frames)"""
        x = self.xs
        L = self._logic(ram, s.frame) if self.LOGIC_TIME else s.frame
        t = (L - x["L0"]) & 0xFFFF
        if t <= x.get("safe_until", -1):
            return True
        if self.evaluator is None or self.plan_sim is None or s.regs is None:
            return False
        try:
            seq = self._plan_inputs(s, x["ctl"], t, self.DODGE_H)
            ev = self._eval_dodges(s, [[seq]])[0]
        except Exception as e:
            self.log(f"[perfect] spawn shot into the next formation: prediction failed ({e})")
            return False
        if ev is None or ev[6] <= self.DODGE_H or (self.CONTINUE_MARGIN and ev[1] <= self.CONTINUE_GAP):
            return False
        x["safe_until"] = t + 3
        if not x.get("safe_logged"):
            x["safe_logged"] = True
            self.log(f"[perfect] f={s.frame} spawn shot into the next formation: danger nearby, but predicted safe: continue")
        return True

    def _os_columns(self, s):
        """X candidates to wait at for the one-shot move (the X of each zako now; nearest to the player first, 8+ dots apart)"""
        x0, x1 = P.PlanController.FIELD[:2]
        o = [min(max(z[1], x0), x1) for z in P.Env.zako(s.ram)]
        o.sort(key=lambda x: abs(x - s.x))
        out = []
        for x in o:
            if all(abs(x - y) >= 8 * DOT for y in out):
                out.append(x)
        return out

    # Detonation deadline (DET_DEADLINE. Turned off by --no-det-deadline. 2026-12-19): if the first zako has still not disappeared
    # DET_GRACE after the detonation time found by running the plan in the simulator (the library's "det_at". tss_shot_targets.py det),
    # the plan is taken as broken: stop it and leave it to normal play (clearing the zako left). In the 2026-12-19 test play records,
    # a dodge kept the plan from firing the detonating shot, the agent waited without firing 120-300 frames past the planned
    # detonation, and meanwhile the zako went below the player and escaped (formations 3/1 and 5/0)
    DET_DEADLINE = True
    DET_GRACE = 30
    # Use the deadline in Fever formations too (DET_FEVER. Turned off by --no-det-fever. 2026-12-28): it was not used there, and in formation
    # 11/1 of the 2026-12-27 test play a returned reverse attack blocked the detonating shot and the agent then waited about 270 frames
    # without firing. In a Fever, bubble zako come as normal zako and the detonation time changes (with the normal formation's "det_at",
    # some plans that succeed would be stopped by mistake), so "det_at_fever", measured as a Fever formation, is used
    # Past the planned time, the plan is not stopped at once while it has shots left (depending on the zako's HP, the same plan can detonate
    # with a later shot): the rest of the plan is looked ahead every DET_FEVER_EVERY frames, up to its last shot + DET_GRACE, and it is
    # stopped when it would not detonate. Not used during a one-shot move or a chain bridge, which do not follow the plan's times
    DET_FEVER = True
    DET_FEVER_EVERY = 8

    def _det_plan(self, entry):
        """Detonation time of the plan (before any delay). None where it is not used (not measured)"""
        even, orb = getattr(self, "cur_even", False), getattr(self, "cur_orb", False)
        fever = getattr(self, "cur_fever", False)
        if fever and (orb or not self.DET_FEVER):
            return None
        d = entry.get("det_at_fever" if fever else "det_at_even" if even else "det_at_orb" if orb else "det_at")
        if not d:
            return None
        ch = self.agent_char
        det = d.get(str(self.CHAR_ALIAS.get(ch, ch))) if ch is not None else None
        if det is None:
            det = max(d.values())   # not measured for this character: the latest time among the characters
        return det

    def _det_limit(self, entry, ctl=None, t=None):
        """Detonation deadline. None where it is not used. In a Fever, extended to the last of the shots left (plan_shots) + DET_GRACE"""
        det = self._det_plan(entry)
        if det is None:
            return None
        limit = det + self.det_extra + self.DET_GRACE
        if self.cur_fever and ctl is not None:
            shots = plan_shots(ctl, t)
            if shots:
                self.det_last = max(self.det_last, max(f for _i, f in shots) + self.DET_GRACE)
            limit = max(limit, self.det_last)
        return limit

    def _det_late(self, ram, entry, t, s=None, key=None, ctl=None):
        """True if the detonation deadline has passed with no detonation (the reason in self.det_why).
        Same-HP formations use "det_at_even", and orb formations the orb plans' (orb_plans) "det_at_orb" (not used when a normal plan
        runs in an orb formation, since the orb changes the detonation time). Fever formations use "det_at_fever" (DET_FEVER)"""
        det = self._det_plan(entry)
        if det is None:
            return False
        fever = self.cur_fever
        if fever and self.oneshot is not None:
            return False
        first = det + self.det_extra + self.DET_GRACE
        limit = self._det_limit(entry, ctl, t) if fever else first
        if t <= first:
            return False
        if ram[S2 + 0x50F] or ram[S2 + 0x50E] > len(P.Env.zako(ram)):
            return False            # detonated (a zako was destroyed by an explosion or disappeared)
        if t <= limit and not self._det_fever_dead(s, key, ctl, entry, t, limit):
            return False
        self.det_why = (f"no detonation by t={limit} (planned at t={det}"
                        + (f", shots delayed by {self.det_extra}" if self.det_extra else "") + ")")
        return True

    def _det_fever_dead(self, s, key, ctl, entry, t, limit):
        """In a Fever, past the planned detonation + DET_GRACE but before the deadline for the shots left (limit): look ahead over the
        rest of the plan, and True if it would not detonate. Looks every DET_FEVER_EVERY frames (moved to the next frame if short of time; not during a
        dodge)"""
        if self.dodging is not None or t < self.det_next or self.plan_sim is None or s.regs is None or self._time_left() <= 0.006:
            return False
        self.det_next = t + self.DET_FEVER_EVERY
        s = copy.copy(s)                # 1P does not dodge: give it full life so that it is not K.O.'d (same as _collapsed)
        ram = bytearray(s.ram)
        ram[LIFE1] = 40
        s.ram = bytes(ram)
        try:
            r = self._plan_until_detonation(s, key, ctl, entry, t, limit)
        except Exception as e:
            self.log(f"[perfect] detonation check failed ({e})")
            return False
        return r is not None and r[0].startswith("nothing")

    # Check that the plan has not collapsed (COLLAPSE_CHECK; disable with --no-collapse-check; 2026-12-24): when going back to the plan after a dodge
    # and nothing has been detonated yet, look ahead along the rest of the plan up to the detonation deadline. If, after all remaining shots, no zako
    # is destroyed by an explosion and the deadline passes or the player is hit, the plan has collapsed. If delaying the remaining shots
    # (COLLAPSE_DELAYS) gives a perfect, do that; otherwise give up the plan once that is less than COLLAPSE_LEAD frames away (and shoot the zako in normal play while there is still room).
    # In formation 15 of the play test on 12/24, going back after a dodge was late and every shot fired on the way missed, yet the player went to the
    # corner as planned, waited there, was cornered by the descending zako and used a bomb
    COLLAPSE_CHECK = True
    COLLAPSE_DELAYS = (6, 12, 18, 24)
    COLLAPSE_LEAD = 60         # if the hit or the deadline is further away than this, do not give up yet; check again COLLAPSE_EVERY frames later
    COLLAPSE_EVERY = 8
    COLLAPSE_WITHIN = 6        # if there is not enough time, put it off to the next frame for up to this many frames

    def _collapsed(self, s, key, ctl, entry, t):
        """The reason if the plan has collapsed, else None (see above). If delaying the shots fixes it, delay them and return None"""
        ram = s.ram
        if t < self.collapse_at:
            return None
        t0, self.collapse_at = self.collapse_at, None
        if (self.plan_sim is None or s.regs is None or self.evaluator is None or ram[S2 + 0x50F]
                or ram[S2 + 0x50E] > len(P.Env.zako(ram))):
            return None
        if self._time_left() <= 0.006 and t - t0 < self.COLLAPSE_WITHIN:
            self.collapse_at = t0
            return None
        self.det_stats["collapse_checked"] += 1
        limit = self._det_limit(entry, ctl, t)
        if limit is None:
            return None
        # 1P does not dodge in the look-ahead, so with little life left it would be K.O.ed and every zako on the field would vanish: check with full life
        s = copy.copy(s)
        ram = bytearray(ram)
        ram[LIFE1] = 40
        s.ram = bytes(ram)
        try:
            r = self._plan_until_detonation(s, key, ctl, entry, t, limit)
            if r is None:
                return None
            shots = [i for i, _f in plan_shots(ctl, t)]
            delays = self.COLLAPSE_DELAYS if shots else ()
            longest = 0.0
            while self.collapse_i < len(delays):
                if r[1] - t > self.COLLAPSE_WITHIN and (self._time_left() <= 0.004
                                                        or (longest and self._soft_left() <= longest * self.JOB_MARGIN)):
                    self.collapse_at = t + 1              # out of time (or the next one does not fit in the soft time): continue in the next frame
                    return None
                dl = delays[self.collapse_i]
                self.collapse_i += 1
                t1 = time.perf_counter()
                c = self._full_check(s, key, ctl, entry, t, None, shots, dl)
                longest = max(longest, time.perf_counter() - t1)
                if c == "timeout" and self.collapse_to < len(delays):
                    self.collapse_i -= 1                  # ran out of time midway: same delay again in the next frame
                    self.collapse_to += 1
                    self.collapse_at = t + 1
                    return None
                if c and c != "timeout" and c[0]:
                    self.active[1] = shift_shot_targets(entry, ctl, t, self.st_used, shots, dl, shot_char(self))
                    shift_shots(ctl, shots, dl, t)
                    self.det_extra += dl
                    self.det_stats["collapse_delayed"] += 1
                    self.log(f"[perfect] formation {key}: t={t} the plan would not detonate after the dodge ({r[0]}): "
                             f"delay the {len(shots)} remaining shots by {dl} ({c[2]})")
                    return None
            self.collapse_i = self.collapse_to = 0
            if r[1] - t > self.COLLAPSE_LEAD:
                self.collapse_at = t + self.COLLAPSE_EVERY     # still far away: go on with the plan and check again later (it may recover by then)
                return None
            return f"it would not detonate any more ({r[0]})"
        except Exception as e:
            self.log(f"[perfect] collapse check failed ({e})")
            return None

    def _plan_until_detonation(self, s, key, ctl, entry, t, limit):
        """Look ahead along the rest of the plan until the detonation (any zako destroyed by the chain, or gone). None if it detonates; (description, time) if it does
        not detonate after all remaining shots and the limit passes or the player is hit. None if hit before the last shot or with a shot in flight (left to the dodging)"""
        from tss_dodge import clone_controller
        sim = self.plan_sim
        rd = sim.u.mem_read
        c = clone_controller(ctl)
        c.sim = sim
        fp = self._fire_ns()
        life0 = s.ram[LIFE]
        shots = plan_shots(ctl, t)
        last = max((f for _i, f in shots), default=t)
        st = {"res": None}

        def inp(i):
            tt = t + i - 1
            if rd(0x100000 + LIFE, 1)[0] < life0:
                st["res"] = (f"hit at t={tt}", tt) if tt > last and not PerfectPlayer._shots_up(rd(0x100000, 0x6000)) else None
                raise _LureStop()
            blk = rd(0x100000 + P.P2F, 30 * 0x100)
            came, chain = rd(0x100000 + S2 + 0x50E, 2)
            if chain or came > len(P.mask_slots(P.zako_mask(blk, 0))):
                raise _LureStop()
            if tt > limit:
                st["res"] = (f"nothing destroyed by t={limit}", limit)
                raise _LureStop()
            b_, u_ = plan_bits(c, tt)
            return PerfectPlayer._filter_fire(fp, b_, u_, key, entry, blk, P.P2F)
        try:
            P.run_quiet(sim, s.ram, s.regs, max(1, limit - t + 3), inp)
        except _LureStop:
            pass
        return st["res"]

    def _perfect_lost(self, ram, t):
        """The perfect condition is "destroyed by explosions + 1 = appeared". If 2 or more zako disappeared other than by the chain (destroyed by shots, left the screen),
        or zako remain (or are still coming) after the chain stopped following detonation, it can no longer be achieved"""
        cur = {z[0] for z in P.Env.zako(ram)}
        chain = ram[S2 + 0x50F]
        if self.fc_prev is None or t <= 1:
            self.fc_prev, self.fc_chain, self.fc_lost, self.fc_last_chain = cur, chain, 0, None
            return False
        died = self.fc_prev - cur
        dchain = (chain - self.fc_chain) % 256
        nonchain = max(0, len(died) - dchain)
        self.fc_lost += nonchain
        if dchain:
            self.fc_last_chain = t
        if nonchain and self.fc_last_chain is None:
            self.fc_last_chain = t            # detonation (the chain starts here)
        self.fc_prev, self.fc_chain = cur, chain
        if self.fc_lost >= 2:
            self.lost_why = f"{self.fc_lost} zako were lost outside the chain (shot or escaped)"
            return True
        still_coming = ram[S2 + 0x50A] == 0           # the script is still running (more zako to come)
        if self.fc_lost >= 1 and self.fc_last_chain is not None and t - self.fc_last_chain > self.CHAIN_GAP \
                and (cur or still_coming):
            self.lost_why = f"the chain stopped {t - self.fc_last_chain} frames ago with {len(cur)} zako left" \
                            + (" (more to come)" if still_coming else "")
            return True
        return False

    ATTACK_KINDS = (9, 10, 11, 12)
    ATTACK_LOOK = 24           # sent attacks: how many frames ahead to look at their current movement
    ATTACK_NEAR = 14 * DOT     # sent attacks: dangerous if they come closer than this meanwhile
    # "path": judge sent attacks by where they are heading / "dist": the old judgement (dangerous within DANGER_DIST) /
    # "both": dangerous within DANGER_DIST, or if closer than ATTACK_NEAR where they are heading (default. In the 2026-12-03 test play, an attack falling fast
    # straight down was not noticed until 40 dots (about 6 frames before) and hit. After noticing, lookahead checks whether continuing the plan gets hit,
    # so noticing early does not abandon the plan for attacks that do not hit)
    DANGER_MODE = "both"

    def _danger_obj(self, s):
        """Dangerous object for which the plan should be abandoned (None if none).
        Reapers and boss-related are dangerous within DANGER_DIST. Sent attacks decide their aim when they appear and do not chase the player
        afterwards (they move straight or in a parabola), so advance them ATTACK_LOOK frames at their current movement and treat them as dangerous only if they come
        closer than ATTACK_NEAR (do not abandon the plan for attacks that just pass nearby)"""
        mode = self.DANGER_MODE
        if mode == "both" and not (self.DODGE and self.plan_sim is not None):
            mode = "dist"              # when lookahead cannot confirm, noticing early would abandon plans too often
        for o in s.objects:
            if o.kind not in self.DANGER_KINDS:
                continue
            d0 = max(abs(o.x - s.x), abs(o.y - s.y))
            if o.kind in self.ATTACK_KINDS and mode in ("path", "both"):
                if d0 < (self.DANGER_DIST if mode == "both" else self.ATTACK_NEAR):
                    return o
                if d0 > self.DANGER_DIST + self.ATTACK_LOOK * 6 * DOT:
                    continue
                for t in range(1, self.ATTACK_LOOK + 1):
                    if max(abs(o.x + o.dx * t - s.x), abs(o.y + o.dy * t - s.y)) < self.ATTACK_NEAR:
                        return o
            elif d0 < self.DANGER_DIST:
                return o
        return None

    def _danger(self, s):
        return self._danger_obj(s) is not None


# ---------------------------------------------------------------------------------------------
# Practice: spawn the specified formations on the 1P side in order (a human practices as 1P, records with --record, and tss_human_ref.py turns it into plans)

S1 = 0xC000                    # 1P-side values ($10C000-)
P1F = 0x0000                   # objects on 1P's field


class Practice1P:
    """Same usage as PerfectPlayer (step / pop_writes). 2P is controlled by the agent as usual (step returns None), and
    formations specified in library key form ("21/0@15", etc.) are spawned on the 1P side in order. To avoid disturbing the human's practice,
    reapers and sent attacks that come to 1P's field are removed. Shows the result (perfect or not). Needs Lua's CONFIG.perfect_demo = true"""

    GAP = 120
    MAX_T = 1200

    def __init__(self, lib, keys, log=print):
        self.lib, self.keys, self.log = lib, keys, log
        self.ptrs = lib["script_ptrs"]
        self.shim = RamShim()
        self.demo = True               # used to check Lua's write permission (tss_p2_agent)
        self.i = 0
        self.wait = 300
        self.active = None             # (key, start frame)
        self.pending = None
        self.results = {}

    def pop_writes(self):
        w = self.shim.writes
        self.shim.writes = []
        return w

    def _inject(self, key):
        sc, d, speed = PerfectPlayer.parse_key(key, self.lib["speed"])
        w = self.shim.u.mem_write
        for i in range(32):
            w(0x100000 + P1F + i * 0x100 + 0x28, b"\0")
        for g in range(4):
            w(0x10CD00 + g * 0x20, b"\0")
        w(0x10C00C, b"\0")                       # number of groups (+1 at P ROM $02B224, −1 in the zako removal $029BD4). The zako are erased directly, so reset it (if it stays, the side never returns to waiting, $x50A = 4)
        # Same start as a real match (tss_perfect.NATURAL_START): a script whose first wait is 0 is written as "the state
        # before loading", and the game puts out the first group
        pos, wait8, counter, f512 = P.script_start(self.lib["script_waits"][sc], self.ptrs[sc], speed)
        w(0x10C502, struct.pack(">H", wait8))
        w(0x10C504, struct.pack(">I", pos))
        w(0x10C500, struct.pack(">H", counter))
        for a in (0x50D, 0x50E, 0x50F, 0x510, 0x512, 0x240, 0x220):
            w(0x10C000 + a, b"\0")
        w(0x10C512, bytes([f512]))
        w(0x10C509, bytes([sc]))
        w(0x10C50A, b"\0")
        w(0x10C50C, bytes([d]))
        w(0x10C50B, bytes([speed]))
        w(0x100000 + MARK, bytes([MARK_VAL]))

    def _clean(self, ram):
        for i in range(30):
            o = P1F + i * 0x100
            if ram[o + 0x28] and ram[o + 0x7B] in (5, 9, 10, 11, 12):
                self.shim.u.mem_write(0x100000 + o + 0x28, b"\0")

    def step(self, s):
        ram = s.ram
        if ram is None:
            return None
        self.shim.ram = ram
        in_round = ram[0x2528] != 0 and ram[0x5928] != 0
        if in_round:
            self._clean(ram)
        if self.active:
            key, f0 = self.active
            t = s.frame - f0
            zs = [i for i in range(30) if ram[P1F + i * 0x100 + 0x28] and ram[P1F + i * 0x100 + 0x7B] in (1, 2, 3)]
            sc = PerfectPlayer.parse_key(key, self.lib["speed"])[0]
            if ram[S1 + 0x509] != sc or t > self.MAX_T:
                self.log(f"[practice] {key}: interrupted (t={t})")
                self.active = None
            elif ram[S1 + 0x50A] != 0 and not zs:
                n_, c_ = ram[S1 + 0x50E], ram[S1 + 0x50F]
                ok = n_ > 0 and c_ + 1 == n_
                r = self.results.setdefault(key, [0, 0])
                r[0] += ok
                r[1] += 1
                self.log(f"[practice] {key}: {'PERFECT' if ok else 'no perfect'} ({c_} of {n_} by explosion, t={t})  [{r[0]}/{r[1]}]")
                self.shim.u.mem_write(0x100000 + S1 + 0x502, b"\0\x08")
                self.active = None
                self.wait = self.GAP
            return None
        if self.pending:
            key, f_inj = self.pending
            if ram[MARK] == MARK_VAL:
                self.pending = None
                self.shim.u.mem_write(0x100000 + MARK, b"\0")
                self.active = (key, s.frame - 1)
                self.log(f"[practice] {key}: start")
            elif s.frame - f_inj > 30:
                self.pending = None
                self.log("[practice] injection not seen (CONFIG.perfect_demo = true ?)")
                self.wait = self.GAP
            return None
        if (not in_round or not (ram[0xBB31] & 0x80) or ram[S1 + 0x50B] == 0 or ram[S1 + 0x509] == 0xFF
                or ram[S1 + 0x50A] > 1):
            self.wait = max(self.wait, 60)
            return None
        self.wait -= 1
        if self.wait > 0:
            return None
        key = self.keys[self.i % len(self.keys)]
        self.i += 1
        self._inject(key)
        self.pending = (key, s.frame)
        return None
