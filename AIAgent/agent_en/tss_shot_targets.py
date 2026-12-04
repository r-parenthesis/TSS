#!/usr/bin/env python3
"""
Twinkle Star Sprites  find the target of each shot of a plan (which zako it hits and its life before the hit)

Runs the plan in the simulator, and when the player's shot hits and a zako's life decreases (a bubble breaks or it is destroyed),
records the frame the shot was fired, the zako hit (index in order of appearance), its life before the hit, and whether it had a bubble.
Stored in the library plan as "shot_targets": [[fired frame, zako index, life before hit, had bubble before hit], ...].

At run time (tss_perfect_play.PerfectPlayer), when the plan is about to fire a shot, it does not fire if the current life of the shot's target zako
is at or below "life before the hit in the plan - 1" (= already at the target life after the shot).
This handles formation zako that appear with reduced life, e.g. early in stage 1.

Usage:
    python3 tss_shot_targets.py build --rom twinspri.zip --bios neogeo.zip [--jobs 4] [--keys ...] [--redo]
"""
import argparse
import json
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
P2F = 0x3400
SHOTS = 0x5B00
ZAKO_KINDS = (1, 2, 3)


def zako_state(ram):
    out = {}
    for i in range(30):
        o = P2F + i * 0x100
        if ram[o + 0x28] and ram[o + 0x7B] in ZAKO_KINDS:
            y, x = struct.unpack(">HH", ram[o:o + 4])
            out[i] = (x, y, ram[o + 0x90], ram[o + 0x7C])
    return out


def shot_state(ram):
    out = {}
    for i in range(4):
        o = SHOTS + i * 0x100
        if ram[o + 0x28]:
            y, x = struct.unpack(">HH", ram[o:o + 4])
            out[i] = (x, y)
    return out


def trace(env, sim, ram, regs, ctl, max_frames=900):
    """Advance the plan one frame at a time and record the shot targets. Returns (perfect?, [[f, k, hp, bubble], ...])"""
    import tss_perfect as P
    fires = []

    def inp(_t, _c=ctl):
        b = _c(_t)
        if b & 16:
            fires.append(t_now[0])
        return b
    t_now = [0]
    r, g = ram, regs
    order = []                   # zako slots (in order of appearance)
    zprev, sprev = {}, {}
    born = {}                    # shot slot -> frame fired (frame the shot appeared)
    out = []
    for t in range(1, max_frames):
        t_now[0] = t
        r, g = env.step(r, g, 1, inp)
        zs, ss = zako_state(r), shot_state(r)
        for i in zs:
            if i not in order and i not in zprev:
                order.append(i)
        for i in ss:
            if i not in sprev:
                born[i] = t
        gone = [i for i in sprev if i not in ss]
        for zi, (x, y, hp, bub) in zprev.items():
            now = zs.get(zi)
            if now is None:
                nhit = 1
            else:
                nhit = max(0, hp - now[2]) + (1 if (bub == 1 and now[3] != 1) else 0)   # a bubble counts as hit at 1 -> 2 (starting to break)
            for j in range(nhit):
                if not gone:
                    # fired at point-blank range, a shot hits and disappears within the frame it appeared (it never shows in the shot slots)
                    near = [f for f in fires if t - 1 <= f <= t]
                    if near and zi in order:
                        out.append([near[-1], order.index(zi), hp - j, int(bub == 1 and j == 0)])
                        fires.remove(near[-1])
                    break
                # among the shots that disappeared, the one nearest the zako
                si = min(gone, key=lambda i: abs(sprev[i][0] - x) + abs(sprev[i][1] - y))
                sx, sy = sprev[si]
                if abs(sx - x) > 0x1400 or abs(sy - y) > 0x1800:
                    break
                gone.remove(si)
                if zi in order:
                    out.append([born.get(si, t), order.index(zi), hp - j, int(bub == 1 and j == 0)])
        zprev, sprev = zs, ss
        n, c, st = P.Env.counts(r)
        if t > 5 and st != 0 and not zs:
            return (n > 0 and c + 1 == n), fix_order(out)
    return False, fix_order(out)


def fix_order(out):
    """Reorder shots at the same zako (other than those breaking a bubble) so that, in firing order, the life is highest first
    (when two shots hit at nearly the same time, they can be mixed up)"""
    by = {}
    for i, (f, k, hp, bub) in enumerate(out):
        if not bub:
            by.setdefault(k, []).append(i)
    for k, idx in by.items():
        idx.sort(key=lambda i: out[i][0])
        hps = sorted((out[i][2] for i in idx), reverse=True)
        for i, hp in zip(idx, hps):
            out[i][2] = hp
    return sorted(out)


def cmd_build(a):
    lib = json.load(open(a.lib, encoding="utf-8"))
    keys = a.keys.split(",") if a.keys else list(lib["plans"])
    if a.jobs > 1 and not a.worker:
        parts = [keys[i::a.jobs] for i in range(a.jobs)]
        procs = []
        for i, part in enumerate(parts):
            outp = f"{a.out}.part{i}"
            cmd = [sys.executable, os.path.abspath(__file__), "build", "--rom", a.rom, "--bios", a.bios, "--lib", a.lib,
                   "--base", a.base, "--out", outp, "--keys", ",".join(part), "--worker"] + (["--redo"] if a.redo else [])
            procs.append((outp, subprocess.Popen(cmd, stdout=open(outp + ".log", "w"), stderr=subprocess.STDOUT)))
        res = {}
        for outp, p in procs:
            p.wait()
            if os.path.exists(outp):
                res.update(json.load(open(outp)))
        merge(a.lib, res)
        print(f"done: shot targets of {sum(len(v) for v in res.values())} plans -> {a.lib}")
        return
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    h = Sim(a.rom, a.bios, [a.base])
    res = {}
    for ki, key in enumerate(keys):
        pl = lib["plans"].get(key, [])
        sc, d, sp = PP.PerfectPlayer.parse_key(key, lib["speed"])
        res[key] = {}
        for ei, e in enumerate(pl):
            if e.get("shot_targets") is not None and not a.redo:
                continue
            if e.get("hurt_at"):
                continue
            ram = h.env.start_script(h.base.ram, sc, d, px=e.get("px", 0xB400), py=max(0x5000, e.get("py", 0x5800)), speed=sp)
            ctl = PP.make_controller(e, h.sim, demo=True, robust=True)
            ok, tg = trace(h.env, h.sim, ram, h.base.regs, ctl)
            res[key][str(ei)] = tg
        print(f"[{ki + 1}/{len(keys)}] {key}: {len(res[key])} plans", flush=True)
    json.dump(res, open(a.out, "w"))
    if not a.worker:
        merge(a.lib, res)


def merge(lib_path, res):
    lib = json.load(open(lib_path, encoding="utf-8"))
    for key, v in res.items():
        pl = lib["plans"].get(key, [])
        for ei, tg in v.items():
            ei = int(ei)
            if ei < len(pl):
                pl[ei]["shot_targets"] = tg
    json.dump(lib, open(lib_path, "w"), ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--rom", required=True)
    b.add_argument("--bios", required=True)
    b.add_argument("--lib", default=LIB_PATH)
    b.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"))
    b.add_argument("--out", default="/tmp/shot_targets.json")
    b.add_argument("--keys", default=None)
    b.add_argument("--jobs", type=int, default=1)
    b.add_argument("--redo", action="store_true")
    b.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    cmd_build(a)


if __name__ == "__main__":
    main()
