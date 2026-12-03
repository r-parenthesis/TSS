#!/usr/bin/env python3
"""
Twinkle Star Sprites  the player's path for each plan (simulator)

Runs each plan to the end in the simulator and writes 2P's player position every STEP frames from the start of the plan,
and the frame where the formation ends, to perfect/tss_plan_paths.json:
    {"step": 2, "paths": {key: {plan index: {"note": first 60 characters of the plan's note, "t_end": end frame,
                                             "xy": [x0, y0, x1, y1, ...]}}}}

At run time (tss_perfect_play.PerfectPlayer._death_check), before starting a plan, the agent predicts whether the reaper
reaches the player moving along this path during the plan (this path is given to tss_p2_agent.death_arrival as me_path).

Usage:
    python3 tss_plan_paths.py build --rom twinspri.zip --bios neogeo.zip [--jobs 4] [--keys ...] [--redo]
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
OUT_PATH = os.path.join(HERE, "perfect", "tss_plan_paths.json")
BASE_PATH = os.path.join(HERE, "perfect", "base_state.tssrec")
STEP = 2
MAX_FRAMES = 900


def usable(e):
    return not e.get("star_at") and not e.get("hurt_at")


def trace(env, ram, regs, ctl, P):
    """Advance the plan one frame at a time and record the player position. Returns (end frame or None, [x, y, ...])"""
    xy = [int.from_bytes(ram[0x5902:0x5904], "big"), int.from_bytes(ram[0x5900:0x5902], "big")]
    r, g = ram, regs
    for t in range(1, MAX_FRAMES):
        r, g = env.step(r, g, 1, ctl)
        if t % STEP == 0:
            xy += [int.from_bytes(r[0x5902:0x5904], "big"), int.from_bytes(r[0x5900:0x5902], "big")]
        n, c, st = P.Env.counts(r)
        if t > 5 and st != 0 and not P.Env.zako(r):
            return t, xy
    return None, xy


def cmd_build(a):
    lib = json.load(open(a.lib, encoding="utf-8"))
    keys = a.keys.split(",") if a.keys else list(lib["plans"])
    old = json.load(open(a.out)) if os.path.exists(a.out) else {"step": STEP, "paths": {}}
    if not a.redo:
        keys = [k for k in keys if k not in old["paths"]]
    if a.jobs > 1 and not a.worker:
        procs = []
        for i in range(a.jobs):
            part = keys[i::a.jobs]
            if not part:
                continue
            outp = f"{a.out}.part{i}"
            cmd = [sys.executable, os.path.abspath(__file__), "build", "--rom", a.rom, "--bios", a.bios, "--lib", a.lib,
                   "--base", a.base, "--out", outp, "--keys", ",".join(part), "--worker", "--redo"]
            procs.append((outp, subprocess.Popen(cmd, stdout=open(outp + ".log", "w"), stderr=subprocess.STDOUT)))
        for outp, p in procs:
            p.wait()
            if os.path.exists(outp):
                old["paths"].update(json.load(open(outp))["paths"])
        json.dump(old, open(a.out, "w"), separators=(",", ":"))
        print(f"done: {len(old['paths'])} keys -> {a.out}")
        return
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    import tss_perfect as P
    h = Sim(a.rom, a.bios, [a.base])
    res = {"step": STEP, "paths": {}}
    t0 = time.time()
    for ki, key in enumerate(keys):
        pl = lib["plans"].get(key, [])
        sc, d, sp = PP.PerfectPlayer.parse_key(key, lib["speed"])
        out = {}
        for ei, e in enumerate(pl):
            if not usable(e):
                continue
            ram = h.env.start_script(h.base.ram, sc, d, px=e.get("px", 0xB400), py=max(0x5000, e.get("py", 0x5800)), speed=sp)
            ctl = PP.make_controller(e, h.sim, demo=False, robust=True)
            t_end, xy = trace(h.env, ram, h.base.regs, ctl, P)
            out[str(ei)] = {"note": e.get("note", "")[:60], "t_end": t_end, "xy": xy}
        res["paths"][key] = out
        if (ki + 1) % 20 == 0:
            print(f"[{ki + 1}/{len(keys)}] ({time.time() - t0:.0f} s)", flush=True)
    if a.worker:
        json.dump(res, open(a.out, "w"), separators=(",", ":"))
    else:
        old["paths"].update(res["paths"])
        json.dump(old, open(a.out, "w"), separators=(",", ":"))
        print(f"done: {len(old['paths'])} keys -> {a.out}")


class PlanPaths:
    """Used at run time: the path of a plan (key and plan contents)"""

    def __init__(self, path=OUT_PATH):
        d = json.load(open(path)) if path and os.path.exists(path) else {"step": STEP, "paths": {}}
        self.step, self.paths = d.get("step", STEP), d.get("paths", {})

    def get(self, key, entry, lib_plans):
        """(t_end, f(t) -> (x, y)) or None. None if the plan contents (note) differ from when the path was made"""
        by = self.paths.get(key)
        if not by:
            return None
        try:
            ei = next(i for i, e in enumerate(lib_plans) if e is entry)
        except StopIteration:
            return None
        p = by.get(str(ei))
        if not p or p["note"] != entry.get("note", "")[:60] or not p["xy"]:
            return None
        xy, st = p["xy"], self.step
        n = len(xy) // 2

        def at(t):
            i = min(max(0, t // st), n - 1)
            return xy[2 * i], xy[2 * i + 1]
        return (p["t_end"] or (n - 1) * st), at


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--rom", required=True)
    b.add_argument("--bios", required=True)
    b.add_argument("--lib", default=LIB_PATH)
    b.add_argument("--base", default=BASE_PATH)
    b.add_argument("--out", default=OUT_PATH)
    b.add_argument("--keys", default=None)
    b.add_argument("--jobs", type=int, default=1)
    b.add_argument("--redo", action="store_true")
    b.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    cmd_build(a)


if __name__ == "__main__":
    main()
