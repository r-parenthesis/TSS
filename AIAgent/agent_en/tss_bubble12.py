#!/usr/bin/env python3
"""
Twinkle Star Sprites  formation 12: splitting the plan by missed bubbles

In formation 12 the first 4 zako (red HP1, yellow HP2, green HP3, blue HP4; sprite color value +$83 = $22, $32, $42, $52) come with bubbles.
A zako's color is set by its durability: 1 red, 2 yellow, 3 green, 4 blue, 5 purple.
Every plan pops the 4 bubbles in roughly the first 100 frames and, about 200 frames later, destroys a later zako without a bubble
(6th to 8th in order of appearance) to detonate.

1. build (offline): run the 12/x plans of the library in the simulator, and write the frame each bubble popped and the detonation frame (the first
   zako destroyed by a shot) into the plan as "bubble_pops": [[index, frame, color value], ...] and "trigger_at".
2. Run time (PerfectPlayer uses Bubble12):
   - If a bubble remains MISS_MARGIN frames after the frame the plan should have popped all 4 (the last bubble), it is a miss
     (the plan sometimes re-fires after missing, so no judgement before that).
   - The red bubble (color $22, 1st zako) remains RED_MARGIN frames after the frame it should have popped: red will not join the chain
     and there will be no perfect, so give up and return to normal play (evasion, clearing the remaining zako).
   - Another bubble remains: continue the plan as is (default). The chain explosion from the detonation often pops the bubble and that zako joins the chain.
     With RECOVER = True, go below that zako and fire one shot at a time to pop the bubble (no firing while another zako is in the shot's path;
     stop firing as soon as the bubble pops, and do not destroy the zako). Once popped, return to the plan.
     If it has not popped RECOVER_END frames before the detonation, give up.

Usage:
    python3 tss_bubble12.py build --rom twinspri.zip --bios neogeo.zip
"""
import argparse
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
FORMATION = 12
RED = 0x22               # sprite color value of red (durability 1)
DOT = 128
P2F = 0x3400
SHOTS = 0x5B00
FIELD_X = (0x9800, 0xD000)
FIELD_Y = (0x5000, 0xA000)


def zako_list(ram):
    """{slot: (x, y, dx, dy, bubble, color, hp)} (zako, bubble zako, orbs)"""
    out = {}
    for i in range(30):
        o = P2F + i * 0x100
        if ram[o + 0x28] and ram[o + 0x7B] in (1, 2, 3):
            y, x = struct.unpack(">HH", ram[o:o + 4])
            dx, dy = struct.unpack(">hh", ram[o + 0x68:o + 0x6C])
            out[i] = (x, y, dx, dy, ram[o + 0x7C], ram[o + 0x83], ram[o + 0x90])
    return out


def trace(env, sim, ram, regs, ctl, P, max_frames=600):
    order, bub, pops, first_kill, alive, first_k = [], {}, {}, None, set(), None
    r, g = ram, regs
    for t in range(1, max_frames):
        r, g = env.step(r, g, 1, ctl)
        zs = zako_list(r)
        for i, z in zs.items():
            if i not in alive and i not in order:
                order.append(i)
                if z[4] == 1:
                    bub[i] = z[5]
            if i in bub and i not in pops and z[4] != 1:
                pops[i] = t
        for i in list(alive):
            if i not in zs and first_kill is None:
                first_kill = t
                first_k = order.index(i)
        alive = set(zs)
        n_, c_, s_ = P.Env.counts(r)
        if t > 5 and s_ != 0 and not P.Env.zako(r):
            ok = n_ > 0 and c_ + 1 == n_
            return ok, [[order.index(i), pops.get(i), p] for i, p in bub.items()], first_kill, first_k
    return False, [], None, None


def cmd_build(a):
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    import tss_perfect as P
    lib = json.load(open(a.lib, encoding="utf-8"))
    h = Sim(a.rom, a.bios, [a.base])
    n = 0
    for key, pl in lib["plans"].items():
        sc, d, sp = PP.PerfectPlayer.parse_key(key, lib["speed"])
        if sc != FORMATION:
            continue
        for e in pl:
            if e.get("star_at") or e.get("hurt_at"):
                continue
            ram = h.env.start_script(h.base.ram, sc, d, px=e.get("px", 0xB400), py=max(0x5000, e.get("py", 0x5800)), speed=sp)
            ctl = PP.make_controller(e, h.sim, demo=False, robust=True)
            ok, pops, fk, k = trace(h.env, h.sim, ram, h.base.regs, ctl, P)
            if ok and pops and all(p[1] for p in pops) and fk:
                e["bubble_pops"], e["trigger_at"], e["trigger_k"] = pops, fk, k
                n += 1
            else:
                for f in ("bubble_pops", "trigger_at", "trigger_k"):
                    e.pop(f, None)
        print(key, [(e.get("bubble_pops"), e.get("trigger_at")) for e in pl][:2], flush=True)
    json.dump(lib, open(a.lib, "w"), ensure_ascii=False)
    print(f"wrote bubble_pops / trigger_at to {n} plans")


class Bubble12:
    """Call step(t, ram, char, slowed) every frame while a plan runs.
    Returns: None (follow the plan) / input bits (going to pop a bubble) / ("abort", reason)"""
    MISS_MARGIN = 20        # a bubble still present this many frames after the plan should have popped it is a miss
    RECOVER_END = 25        # give up if not popped this many frames before the detonation
    RECOVER_START = 90      # leave it to the plan until this many frames before the detonation (the plan may re-fire after missing)
    BELOW = 0x1C00          # fire from this far below the bubble zako
    MIN_BELOW = 0x0C00
    ALIGN = 4 * DOT         # fire when horizontally within this
    LANE = 10 * DOT         # do not fire if another zako is in the shot's path (player X ± LANE)
    UP, DOWN, LEFT, RIGHT, FIRE = 1, 2, 4, 8, 16

    def __init__(self, entry, fallback=None):
        self.pops = entry.get("bubble_pops") or []
        self.trigger = entry.get("trigger_at")
        self.trigger_k = entry.get("trigger_k")       # zako used for the detonation (order of appearance, from 0; for reference)
        # plan to switch to when a bubble remains (only when using a plan that does not move to the edge; earlier plans for the same key)
        self.fallback = fallback if entry.get("edge_safe") else None
        self.switched = False
        self.slots = {}          # index -> slot
        self.order = []
        self.target = None       # bubble being popped (index)
        self.fire_hold = 0
        self.log = []

    LOOK = 12               # how many frames ahead to look when choosing a move (zako are assumed to move straight at their current velocity)
    SAFE = 14 * DOT         # only choose moves with at least this gap to the zako (if none, the move that gets farthest away)

    def _move(self, mx, my, gx, gy, v, zs):
        """Of the 9 directions, the one that stays at least SAFE from zako for LOOK frames and gets closest to the target"""
        best = None
        for bits in (0, 1, 2, 4, 8, 5, 9, 6, 10):
            vx = (v if bits & self.RIGHT else 0) - (v if bits & self.LEFT else 0)
            vy = (v if bits & self.UP else 0) - (v if bits & self.DOWN else 0)
            gap = 1 << 30
            for k in range(1, self.LOOK + 1):
                px = min(max(mx + vx * k, FIELD_X[0]), FIELD_X[1])
                py = min(max(my + vy * k, FIELD_Y[0]), FIELD_Y[1])
                for z in zs.values():
                    gap = min(gap, max(abs(z[0] + z[2] * k - px), abs(z[1] + z[3] * k - py)))
            ex = min(max(mx + vx * self.LOOK, FIELD_X[0]), FIELD_X[1])
            ey = min(max(my + vy * self.LOOK, FIELD_Y[0]), FIELD_Y[1])
            dist = max(abs(gx - ex), abs(gy - ey))
            key = (min(gap, self.SAFE), -dist)
            if best is None or key > best[0]:
                best = (key, bits)
        return best[1]

    def _track(self, ram):
        zs = zako_list(ram)
        for i in zs:
            if i not in self.order:
                self.order.append(i)
        return zs

    RECOVER = False         # go and pop a remaining non-red bubble (not used: in tests, continuing the plan as is worked better)
    RED_MARGIN = 30         # give up if the red bubble remains this many frames after the plan should have popped it

    def step(self, t, ram, char=3, slowed=False):
        if not self.pops or self.trigger is None:
            return None
        import tss_speeds as SPD
        zs = self._track(ram)
        # Red bubble: if it remains, red does not join the chain and there is no perfect (in the simulator, leaving the red bubble failed 11 of 16 times;
        # most other bubbles pop in the chain and join it). The plan does not re-fire at the red bubble, so give up at once
        for n, f, pal in self.pops:
            if pal == RED and n < len(self.order) and t > min(f + self.RED_MARGIN, self.trigger - 10):
                z = zs.get(self.order[n])
                if z is not None and z[4] == 1:
                    return ("abort", f"the red bubble (zako #{n + 1}) was not popped by t={f + self.RED_MARGIN}")
        if self.fallback is not None and not self.switched:
            # A plan that does not move to the edge (edge_safe) tends to fail if even one bubble remains. If a non-red bubble remains MISS_MARGIN frames
            # after the plan should have popped all bubbles, switch to the earlier plan (which joins the chain more easily with a bubble remaining)
            last = max(f for n, f, pal in self.pops)
            if t > last + self.MISS_MARGIN:
                left = [n for n, f, pal in self.pops
                        if n < len(self.order) and zs.get(self.order[n]) is not None and zs[self.order[n]][4] == 1]
                if left:
                    self.switched = True
                    self.log.append(f"t={t} bubble(s) {[n + 1 for n in left]} left — switch to the plan that tolerates "
                                    f"leftover bubbles")
                    return ("switch", self.fallback)
        if not self.RECOVER:
            # Other bubbles: continue the plan as is; the chain explosion from the detonation often pops the bubble and that zako joins the chain
            # (if it does not, the missed-zako check _perfect_lost gives up)
            return None
        # Miss: a bubble remains MISS_MARGIN frames after the frame the plan should have popped all bubbles (the last of the 4)
        # (the plan may re-fire after missing, so no judgement before that). Also wait while our shot is in flight
        last = max(f for n, f, pal in self.pops)
        shot_out = any(ram[SHOTS + i * 0x100 + 0x28] for i in range(4))
        start = max(last + self.MISS_MARGIN, self.trigger - self.RECOVER_START)
        missed = []
        if t > start and (self.target is not None or not shot_out):
            for n, f, pal in self.pops:
                if n >= len(self.order):
                    continue
                z = zs.get(self.order[n])
                if z is not None and z[4] == 1:
                    missed.append((n, pal, z))
        if not missed:
            if self.target is not None:
                self.log.append(f"t={t} bubble #{self.target + 1} popped — back to the plan")
                self.target = None
            return None
        if any(pal == RED for n, pal, z in missed):
            return ("abort", f"the red bubble (zako #{[n for n, p, z in missed if p == RED][0] + 1}) was not popped")
        if t > self.trigger - self.RECOVER_END:
            return ("abort", f"bubble(s) {[n + 1 for n, p, z in missed]} still not popped {self.RECOVER_END} frames before the trigger")
        n, pal, z = min(missed, key=lambda m: m[2][1])        # lowest bubble first
        if self.target != n:
            self.target = n
            self.log.append(f"t={t} bubble #{n + 1} (color ${pal:02X}) was not popped — go and pop it")
        mx, my = struct.unpack(">H", ram[0x5902:0x5904])[0], struct.unpack(">H", ram[0x5900:0x5902])[0]
        vs = SPD.shot_speed(char, slowed)
        zx, zy, zdx, zdy = z[0], z[1], z[2], z[3]
        gy = max(FIELD_Y[0], min(zy - self.BELOW, FIELD_Y[1]))
        k = max(1, (zy - my) // vs) if zy > my else 1
        gx = min(max(zx + zdx * k, FIELD_X[0]), FIELD_X[1])
        v = SPD.move_speed(char, slowed)
        bits = self._move(mx, my, gx, gy, v, zs)
        # fire: horizontally aligned, the zako at reachable height, no shot of ours out, and no other zako in the path
        lane_clear = all(not (abs(o[0] - mx) < self.LANE and my < o[1] < zy) for i, o in zs.items() if i != self.order[n])
        if self.fire_hold > 0:
            self.fire_hold -= 1
            bits |= self.FIRE if self.fire_hold >= 2 else 0
        elif (abs(zx + zdx * k - mx) <= self.ALIGN and self.MIN_BELOW <= zy - my <= 0x3000 and not shot_out and lane_clear):
            self.fire_hold = 4                       # press for 2 frames and release (one shot)
            bits |= self.FIRE
        return bits


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--rom", required=True)
    b.add_argument("--bios", required=True)
    b.add_argument("--lib", default=LIB_PATH)
    b.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"))
    a = ap.parse_args()
    cmd_build(a)


if __name__ == "__main__":
    main()
