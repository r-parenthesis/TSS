#!/usr/bin/env python3
"""
Twinkle Star Sprites  dodging attacks in the middle of a perfect plan and returning to the plan

1. Allowance table (offline; build in this file)
   For each plan, the simulator checks the following.
     - At times a every STEP frames from the start of the plan, leave the plan by holding a direction (DIRS) for k frames (DURS)
       (no shots meanwhile). Then return to the plan (the controller continues from where it should be, counting the frames spent away).
     - Is the perfect still achieved without being hit?
   The (direction, k) pairs that work are written per time a to perfect/tss_dodge_profiles.json.
   Times where leaving makes the plan fail (during luring, pre-shooting, just before detonation, etc.) become "none allowed" in the table.

2. Run time (used by tss_perfect_play.PerfectPlayer; --dodge)
   When a dangerous object (reaper, sent attack, boss-related) comes near while a plan is running, instead of dropping the plan at once:
     (1) with --rom, look ahead 24 frames with the game's own routines assuming the plan continues as is,
         and continue if nothing hits (do not drop the plan for an attack that only passes nearby).
     (2) if something hits, pick from the (direction, k) pairs the table allows now one that the lookahead says is not hit (without --rom, the one
         that moves farthest from the dangerous object), dodge for k frames, then return to the plan.
     (3) if none works, drop the plan as before and return to normal evasion.

Usage:
    python3 tss_dodge.py build --rom twinspri.zip --bios neogeo.zip [--keys 21/0@15,13/0] [--jobs 4]
        -> perfect/tss_dodge_profiles.json (if stopped midway, the finished part remains; running again resumes)
    python3 tss_dodge.py show 21/0@15
    After adding or changing library plans, run build again (only keys without a table are built; to rebuild, use --redo and --keys)
"""
import argparse
import copy
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PROFILE_PATH = os.path.join(HERE, "perfect", "tss_dodge_profiles.json")
STEP = 12                         # check at times every this many frames
UP, DOWN, LEFT, RIGHT = 1, 2, 4, 8
DIRS = (LEFT, RIGHT, UP, DOWN, UP | LEFT, UP | RIGHT)
DURS = (10, 20)                   # dodge lengths (frames)
DIR_NAME = {LEFT: "L", RIGHT: "R", UP: "U", DOWN: "D", UP | LEFT: "UL", UP | RIGHT: "UR",
            DOWN | LEFT: "DL", DOWN | RIGHT: "DR"}


def clone_controller(ctl):
    """Copy of a controller (keeps the reference to the simulator sim, separates the other state)"""
    c = copy.copy(ctl)
    for k, v in vars(ctl).items():
        if k == "sim":
            continue
        if isinstance(v, (list, dict, set)):
            setattr(c, k, copy.deepcopy(v))
    return c


class DodgeInput:
    """From the position at frame a (from the start of the plan): hold dir for k frames (no shots), then go back to the plan's controller"""

    def __init__(self, ctl, a, direction, k):
        self.ctl, self.a, self.dir, self.k = ctl, a, direction, k
        self.t = 0

    def __call__(self, _t):
        self.t += 1
        if self.t <= self.k:
            return self.dir
        self.ctl.frame = self.a + self.t - 1     # also advance by the frames spent away (same as at run time)
        return self.ctl(self.a + self.t)


def usable_entry(plans):
    return next((e for e in plans if not e.get("star_at") and not e.get("hurt_at")), None)


def build_one(hsim, key, entry, base_speed, log=print):
    """Allowance table of one plan. Returns {"step", "t_end", "ok": {a: [[dir, k], ...]}}, or None if the plan itself fails"""
    import tss_perfect_play as PP
    P, env = hsim.P, hsim.env
    sc, d, sp = PP.PerfectPlayer.parse_key(key, base_speed)
    base = hsim.base
    ram = env.start_script(base.ram, sc, d, px=entry["px"], py=max(0x5000, entry["py"]), speed=sp)
    regs = base.regs
    life0 = ram[0xD014]
    ctl = PP.make_controller(entry, hsim.sim, demo=False, robust=True)
    # keep the position every STEP frames while following the plan
    snaps = []
    r, g, t = ram, regs, 0
    end_t = None
    while t < 900:
        n, c, st = P.Env.counts(r)
        if t > 0 and st != 0 and not P.Env.zako(r):
            end_t = t
            break
        snaps.append((t, r, g, clone_controller(ctl)))
        r, g = env.step(r, g, STEP, ctl)
        t += STEP
    if end_t is None:
        return None
    n, c, _ = P.Env.counts(r)
    if not (n > 0 and c + 1 == n) or r[0xD014] < life0:
        return None

    def trial(a, r_a, g_a, ctl_a, direction, k):
        inp = DodgeInput(clone_controller(ctl_a), a, direction, k)
        perfect, n_, c_, t_ = env.run_to_end(r_a, g_a, max_frames=900, chunk=3, p2_input=inp)
        hurt = bytes(hsim.sim.u.mem_read(0x10D014, 1))[0] < life0
        return perfect and not hurt

    ok = {}
    for a, r_a, g_a, ctl_a in snaps:
        good = []
        for direction in DIRS:
            for k in DURS:
                if trial(a, r_a, g_a, ctl_a, direction, k):
                    good.append([direction, k])
                else:
                    break                  # if the shorter one fails, do not check the longer one
        ok[str(a)] = good
    return {"step": STEP, "t_end": end_t, "ok": ok}


def cmd_build(a):
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    lib = PP.load_library(a.lib)
    keys = a.keys.split(",") if a.keys else list(lib["plans"])
    if a.jobs > 1 and not a.worker:
        return _build_parallel(a, keys)
    prof = {}
    if os.path.exists(a.out):
        prof = json.load(open(a.out))
    hsim = Sim(a.rom, a.bios, [a.base])
    t0 = time.time()
    todo = [k for k in keys if (k not in prof or a.redo) and k in lib["plans"]]
    for i, key in enumerate(todo):
        entry = usable_entry(lib["plans"][key])
        if entry is None:
            continue
        t1 = time.time()
        res = build_one(hsim, key, entry, lib["speed"])
        if res is None:
            prof[key] = {"step": STEP, "t_end": None, "ok": {}, "base_fail": True}
            print(f"[{i + 1}/{len(todo)}] {key}: the plan itself fails in the simulator (no table)", flush=True)
        else:
            res["entry_note"] = entry.get("note", "")[:60]
            prof[key] = res
            free = sum(1 for v in res["ok"].values() if v)
            print(f"[{i + 1}/{len(todo)}] {key}: {free} of {len(res['ok'])} times allow dodging"
                  f" ({time.time() - t1:.0f} s)", flush=True)
        tmp = a.out + ".tmp"
        json.dump(prof, open(tmp, "w"))
        os.replace(tmp, a.out)
    print(f"done: {len(todo)} ({time.time() - t0:.0f} s) -> {a.out}")


def _build_parallel(a, keys):
    """--jobs N: split the keys into N parts, build them in separate processes, and merge at the end"""
    import subprocess
    prof = json.load(open(a.out)) if os.path.exists(a.out) else {}
    todo = [k for k in keys if k not in prof or a.redo]
    parts = [todo[i::a.jobs] for i in range(a.jobs)]
    procs = []
    for i, part in enumerate(parts):
        if not part:
            continue
        out_i = f"{a.out}.part{i}"
        cmd = [sys.executable, os.path.abspath(__file__), "build", "--rom", a.rom, "--lib", a.lib, "--base", a.base,
               "--out", out_i, "--keys", ",".join(part), "--worker"] + (["--bios", a.bios] if a.bios else []) + \
              (["--redo"] if a.redo else [])
        procs.append((out_i, subprocess.Popen(cmd, stdout=open(out_i + ".log", "w"), stderr=subprocess.STDOUT)))
    for out_i, p in procs:
        p.wait()
        if os.path.exists(out_i):
            prof.update(json.load(open(out_i)))
    json.dump(prof, open(a.out, "w"))
    print(f"done: {len(prof)} -> {a.out} (each process's log is {a.out}.part*.log)")


def cmd_show(a):
    prof = json.load(open(a.out))
    for key in a.keys:
        p = prof.get(key)
        if p is None:
            print(key, ": no table"); continue
        if p.get("base_fail"):
            print(key, ": the plan itself fails in the simulator"); continue
        print(f"{key}: the formation ends at {p['t_end']} F")
        for t_, good in sorted(p["ok"].items(), key=lambda x: int(x[0])):
            s = " ".join(f"{DIR_NAME[d]}{k}" for d, k in good) or "(none allowed)"
            print(f"  {int(t_):4d} F: {s}")


def summarize(prof):
    tot = free = 0
    for p in prof.values():
        for v in p.get("ok", {}).values():
            tot += 1
            free += bool(v)
    return tot, free


# ---------------------------------------------------------------------------------------------
# Run time (used from tss_perfect_play.PerfectPlayer)

def alt_key(key, entry):
    """Name under which the table of a plan of key other than the table's main plan (usable_entry) is kept (e.g. plans added by
    tss_plan_faster.py). Plans are told apart by the first 60 characters of their note"""
    return f"{key}|{entry.get('note', '')[:60]}"


class DodgeTable:
    def __init__(self, path=PROFILE_PATH):
        self.prof = json.load(open(path)) if path and os.path.exists(path) else {}

    def allowed(self, key, t, entry=None):
        """List of (direction, k) allowed when starting at frame t of plan key. Only those allowed at both checked times before and after.
        entry: the plan in use now. If it differs from the plan the table was built from (e.g. after updating the library), the table is not used"""
        p = self.prof.get(alt_key(key, entry)) if entry is not None else None
        if p is None:
            p = self.prof.get(key)
            if p and entry is not None and p.get("entry_note") is not None and p["entry_note"] != entry.get("note", "")[:60]:
                return []
        if not p or not p.get("ok"):
            return []
        step = p.get("step", STEP)
        a0 = (t // step) * step
        a1 = a0 + step
        g0 = p["ok"].get(str(a0))
        if g0 is None:
            return []
        g1 = p["ok"].get(str(a1))
        s0 = {tuple(x) for x in g0}
        if g1 is not None:
            s0 &= {tuple(x) for x in g1}
        return sorted(s0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--rom", required=True)
    b.add_argument("--bios", default=None)
    b.add_argument("--lib", default=os.path.join(HERE, "perfect", "tss_perfect_lib.json"))
    b.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"))
    b.add_argument("--out", default=PROFILE_PATH)
    b.add_argument("--keys", default=None)
    b.add_argument("--jobs", type=int, default=1)
    b.add_argument("--redo", action="store_true")
    b.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    s = sub.add_parser("show")
    s.add_argument("keys", nargs="+")
    s.add_argument("--out", default=PROFILE_PATH)
    a = ap.parse_args()
    {"build": cmd_build, "show": cmd_show}[a.cmd](a)


if __name__ == "__main__":
    main()
