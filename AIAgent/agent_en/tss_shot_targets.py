#!/usr/bin/env python3
"""
Twinkle Star Sprites  find the target of each shot of a plan (which zako it hits and its life before the hit)

Runs the plan in the simulator, and when the player's shot hits and a zako's life decreases (a bubble breaks or it is destroyed),
records the frame the shot was fired, the zako hit (index in order of appearance), its life before the hit, and whether it had a bubble.
Stored in the library plan as "shot_targets": [[fired frame, zako index, life before hit, had bubble before hit], ...].

At run time (tss_perfect_play.PerfectPlayer), when the plan is about to fire a shot, it does not fire if the current life of the shot's target zako
is at or below "life before the hit in the plan - 1" (= already at the target life after the shot).
This handles formation zako that appear with reduced life, e.g. early in stage 1.

The order in which zako appear (the indices of zako appearing at about the same time) can change with the character. With the shot_targets found
from character 3's start state, another character may compare against the wrong zako's life and hold back a shot it needs.
chars finds the shot targets from each character's start state (perfect/char_bases/base_c<number>.tssrec) and, only for plans where they
differ from the same check with character 3, adds "shot_targets_by_char": {"<character>": [...]} (used first at run time).

Detonation time (det. 2026-12-19): runs each plan in the simulator from each character's start state, and stores the plan frame at which
the first zako disappeared (the detonation) as "det_at": {"<character>": frame, ...} (only for the characters that got the perfect).
Runs as a same-HP formation go to "det_at_even", runs of orb plans (orb_plans) as orb formations to "det_at_orb", and runs of formations with
bubble zako as in a Fever (they come as normal zako) to "det_at_fever" (2026-12-28) (HP, orbs and bubbles change the detonation time). As at run time, shots are held back by the target's life (_filter_fire).
At run time (tss_perfect_play.PerfectPlayer.DET_DEADLINE), if there is still no detonation after this time plus a margin (DET_GRACE),
the plan is taken as broken (e.g. a dodge kept it from firing the detonating shot), and the agent stops it and moves on to clearing the zako left.
The "detonate by killing ... at N F" in the plan's note cannot be used: in plans made from human records it is sometimes counted from a different start.

Usage:
    python3 tss_shot_targets.py build --rom twinspri.zip --bios neogeo.zip [--jobs 4] [--keys ...] [--redo]
    python3 tss_shot_targets.py chars --rom twinspri.zip --bios neogeo.zip [--jobs 4] [--chars 1,2,4]
    python3 tss_shot_targets.py det --rom twinspri.zip --bios neogeo.zip [--jobs 4] [--chars 3,1] [--keys 3/1,5/0]
        [--names det_at_fever]   # measure only this kind (the others are kept)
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


CHARS = (1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12)    # all but character 3 (character 0 is the same as 10: PerfectPlayer.CHAR_ALIAS)


def _entries(lib):
    """Plans that have shot targets [(where, key, K (orb mark of an orb plan; None for a normal plan), index, plan)]"""
    out = []
    for key, pl in lib["plans"].items():
        for ei, e in enumerate(pl):
            if e.get("shot_targets") and not e.get("hurt_at"):
                out.append(("plans", key, None, ei, e))
    for key, v in lib.get("orb_plans", {}).items():
        for K, pl in v.items():
            for ei, e in enumerate(pl):
                if e.get("shot_targets") and not e.get("hurt_at"):
                    out.append(("orb_plans", key, K, ei, e))
    return out


def _chars_worker(args):
    rom, bios, lib_path, ch = args
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    lib = json.load(open(lib_path, encoding="utf-8"))
    base = os.path.join(HERE, "perfect", "base_state.tssrec") if ch == 3 else \
        os.path.join(HERE, "perfect", "char_bases", f"base_c{ch}.tssrec")
    h = Sim(rom, bios, [base])
    res = {}
    for where, key, K, ei, e in _entries(lib):
        fc = e.get("for_chars")
        if fc and ch != 3 and ch not in fc:
            continue
        sc, d, sp = PP.PerfectPlayer.parse_key(key, lib["speed"])
        ram = h.env.start_script(h.base.ram, sc, d, px=e.get("px", 0xB400), py=max(0x5000, e.get("py", 0x5800)), speed=sp,
                                 orb=None if K is None else int(K))
        ctl = PP.make_controller(e, h.sim, demo=True, robust=True)
        res[f"{where}|{key}|{K}|{ei}"] = trace(h.env, h.sim, ram, h.base.regs, ctl)[1]
    return ch, res


def det_trace(env, ram, regs, ctl, max_frames=900, fire_filter=None):
    """Advances the plan one frame at a time. Returns (perfect or not, plan frame at which the first zako disappeared (None if none)).
    The plan frame is the number of calls to the controller (a controller advances its own frame by 1 on each call).
    fire_filter(bits, plan frame): holds back shots as at run time (none if not given)"""
    import tss_perfect as P
    calls = [0]

    def inp(_t, _c=ctl):
        calls[0] += 1
        b = _c(_t)
        return fire_filter(b, getattr(_c, "frame", calls[0])) if fire_filter is not None else b
    r, g = ram, regs
    det = None
    for _ in range(max_frames):
        r, g = env.step(r, g, 1, inp)
        alive = sum(1 for i in range(30) if r[P2F + i * 0x100 + 0x28] and r[P2F + i * 0x100 + 0x7B] in ZAKO_KINDS)
        n, c, st = P.Env.counts(r)
        if det is None and n > alive:
            det = calls[0]
        if st != 0 and not alive and calls[0] > 5:
            return (n > 0 and c + 1 == n), det
    return False, det


DET_NAMES = ("det_at", "det_at_even", "det_at_orb", "det_at_fever")


def _det_worker(args):
    rom, bios, lib_path, ch, keys, names = args
    from tss_human_ref import Sim
    import tss_perfect as P
    import tss_perfect_play as PP
    lib = json.load(open(lib_path, encoding="utf-8"))
    base = os.path.join(HERE, "perfect", "base_state.tssrec") if ch == 3 else \
        os.path.join(HERE, "perfect", "char_bases", f"base_c{ch}.tssrec")
    h = Sim(rom, bios, [base])
    import types
    res = {}
    for where, key, K, ei, e in _det_entries(lib):
        fc = e.get("for_chars")
        if (fc and ch != 3 and ch not in fc) or (keys and key not in keys):
            continue
        sc, d, sp = PP.PerfectPlayer.parse_key(key, lib["speed"])
        # (name, same-HP formation or not): orb plans as orb formations; normal plans as normal formations, same-HP formations (below 32)
        # and Fever formations (plans checked in a Fever, which have "chars_fever")
        runs = [("det_at_orb", False)] if K is not None else [("det_at", False)] + ([("det_at_even", True)] if sc < 32 else [])
        if K is None and "chars_fever" in e:
            runs.append(("det_at_fever", False))
        for name, even in runs:
            if name not in names:
                continue
            fever = name == "det_at_fever"
            ram = h.env.start_script(h.base.ram, sc, d, px=P.start_x(sc, d, e.get("px", 0xB400), 0),
                                     py=max(0x5000, e.get("py", 0x5800)), speed=sp, orb=None if K is None else int(K), even=even,
                                     fever=fever)
            ctl = PP.make_controller(e, h.sim, demo=False, robust=True)
            ns = types.SimpleNamespace(zorder=[], zorder_seen=set(), st_used=set(), SHOT_CHECK=True, agent_char=ch,
                                       cur_even=even, cur_fever=fever, cur_orb=K is not None and not even, log=lambda m: None)
            sim = h.sim

            def filt(b, f, _e=e, _ns=ns, _sim=sim):
                return PP.PerfectPlayer._filter_fire(_ns, b, f, "", _e, bytes(_sim.u.mem_read(0x100000, 0x10000)))
            ok, det = det_trace(h.env, ram, h.base.regs, ctl, fire_filter=filt)
            hurt = bytes(h.sim.u.mem_read(0x10D014, 1))[0] < ram[0xD014]
            if ok and not hurt and det is not None:
                res[f"{name}|{where}|{key}|{K}|{ei}"] = det
    return ch, res


def _det_entries(lib):
    """Plans whose detonation time is found (same form as _entries; also those without shot targets)"""
    out = []
    for key, pl in lib["plans"].items():
        for ei, e in enumerate(pl):
            if not e.get("hurt_at"):
                out.append(("plans", key, None, ei, e))
    for key, v in lib.get("orb_plans", {}).items():
        for K, pl in v.items():
            for ei, e in enumerate(pl):
                if not e.get("hurt_at"):
                    out.append(("orb_plans", key, K, ei, e))
    return out


def cmd_det(a):
    from concurrent.futures import ProcessPoolExecutor
    chars = [int(c) for c in a.chars.split(",")] if a.chars else [3] + list(CHARS)
    keys = set(a.keys.split(",")) if a.keys else None
    names = [n for n in DET_NAMES if not a.names or n in a.names.split(",")]
    with ProcessPoolExecutor(max(1, a.jobs)) as ex:
        out = dict(ex.map(_det_worker, [(a.rom, a.bios, a.lib, c, keys, names) for c in chars]))
    lib = json.load(open(a.lib, encoding="utf-8"))
    n_set = {}
    for where, key, K, ei, e in _det_entries(lib):
        if keys and key not in keys:
            for name in DET_NAMES:
                if name in e:
                    n_set[name] = n_set.get(name, 0) + 1
            continue
        for name in names:
            tag = f"{name}|{where}|{key}|{K}|{ei}"
            by = {k: v for k, v in e.get(name, {}).items() if int(k) not in chars}
            for c in chars:
                if tag in out[c]:
                    by[str(c)] = out[c][tag]
            if by:
                e[name] = dict(sorted(by.items(), key=lambda kv: int(kv[0])))
                n_set[name] = n_set.get(name, 0) + 1
            else:
                e.pop(name, None)
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False)
    for c in chars:
        print(f"character {c}: detonation time found in {len(out[c])} runs")
    print(f"done: plans with a detonation time {n_set} (of {len(_det_entries(lib))}) -> {a.lib}")


def cmd_chars(a):
    from concurrent.futures import ProcessPoolExecutor
    chars = [int(c) for c in a.chars.split(",")] if a.chars else list(CHARS)
    with ProcessPoolExecutor(max(1, a.jobs)) as ex:
        out = dict(ex.map(_chars_worker, [(a.rom, a.bios, a.lib, c) for c in [3] + chars]))
    ref = out.pop(3)
    lib = json.load(open(a.lib, encoding="utf-8"))
    n_set = 0
    for where, key, K, ei, e in _entries(lib):
        tag = f"{where}|{key}|{K}|{ei}"
        by = {k: v for k, v in e.get("shot_targets_by_char", {}).items() if int(k) not in chars}
        for c in chars:
            tg = out[c].get(tag)
            if tg is not None and tg != ref.get(tag):
                by[str(c)] = tg
        n_set += len(by)
        if by:
            e["shot_targets_by_char"] = by
        else:
            e.pop("shot_targets_by_char", None)
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False)
    for c in chars:
        n = sum(1 for _, _, _, _, e in _entries(lib) if str(c) in e.get("shot_targets_by_char", {}))
        print(f"character {c}: {n} plans whose shot targets differ from character 3")
    print(f"done: {n_set} lists -> {a.lib}")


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
    c = sub.add_parser("chars", help="add per-character shot targets (only where they differ from character 3)")
    c.add_argument("--rom", required=True)
    c.add_argument("--bios", required=True)
    c.add_argument("--lib", default=LIB_PATH)
    c.add_argument("--chars", default=None, help="only these characters (default: all but 3)")
    c.add_argument("--jobs", type=int, default=1)
    t = sub.add_parser("det", help="add each plan's detonation time (det_at) per character")
    t.add_argument("--rom", required=True)
    t.add_argument("--bios", required=True)
    t.add_argument("--lib", default=LIB_PATH)
    t.add_argument("--chars", default=None, help="only these characters (default: all. Character 0 is the same as 10)")
    t.add_argument("--keys", default=None, help="only the plans of these formation keys (comma separated; default: all)")
    t.add_argument("--names", default=None,
                   help="measure only these kinds of times (comma-separated; det_at,det_at_even,det_at_orb,det_at_fever; default: all)")
    t.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args()
    {"chars": cmd_chars, "det": cmd_det}.get(a.cmd, cmd_build)(a)


if __name__ == "__main__":
    main()
