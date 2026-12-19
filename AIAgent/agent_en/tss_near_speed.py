#!/usr/bin/env python3
"""
Twinkle Star Sprites  make plans for speeds that have none, from plans for nearby speeds

For each key with no plan (formation, direction, speed; no plan usable in actual play),
plans for nearby speeds (up to 4, smallest difference first) are tried in the simulator in two ways:
  (1) as they are
  (2) with frames scaled by "original speed / target speed" (the formation moves faster in proportion to its speed, so the shots land in nearly the same situations)
Those that get a perfect without being hit are also tried with 6 shifted start positions (PERTURB),
and those succeeding 5/6 or more are kept (up to 3, best first).

Usage:
    python3 tss_near_speed.py run --rom twinspri.zip --bios neogeo.zip -o near.json [--speeds 8-20] [--forms 0-35] [--jobs 4]
    python3 tss_near_speed.py merge near.json      # append to the end of the library (source: "near-speed")
"""
import argparse
import copy
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
PERTURB = [(0, 0), (0x400, 0), (-0x400, 0), (0, 0x400), (0x400, 0x400), (-0x400, 0x400)]


def key_of(sc, d, sp, base=9):
    return f"{sc}/{d}" if sp == base else f"{sc}/{d}@{sp}"


def usable(e):
    return not e.get("star_at") and not e.get("hurt_at") and not e.get("char_speed")


def scale(e, k):
    """Scale the frames of a plan by k"""
    e = copy.deepcopy(e)
    f = lambda v: max(1, int(round(v * k))) if v else 0
    t = e["type"]
    if isinstance(e.get("hold"), list):
        e["hold"] = [[f(w[0])] + list(w[1:]) for w in e["hold"]]
    if t == "timed":
        for s in e["shots"]:
            s["h"] = f(s["h"])
        e["steer"] = [[f(w[0])] + list(w[1:]) for w in e.get("steer", [])]
    elif t == "act":
        e["actions"] = [[f(a[0])] + list(a[1:]) for a in e["actions"]]
        if e.get("approach"):
            e["approach"] = max(4, f(e["approach"]))
    elif t == "seq":
        e["steps"] = [[a, b, f(c)] + list(rest) for a, b, c, *rest in e["steps"]]
    elif t == "shoot":
        e["start"] = f(e["start"])
    return e


class Runner:
    def __init__(self, rom, bios, base):
        from tss_human_ref import Sim
        import tss_perfect_play as PP
        self.PP = PP
        self.h = Sim(rom, bios, [base])

    def run(self, sc, d, sp, e, dx=0, dy=0):
        env, h = self.h.env, self.h
        ram = env.start_script(h.base.ram, sc, d, px=h.P.start_x(sc, d, e.get("px", 0xB400), dx),
                               py=max(0x5000, e.get("py", 0x5800) + dy), speed=sp)
        ctl = self.PP.make_controller(e, h.sim, demo=False, robust=True)
        ok, n, c, t = env.run_to_end(ram, h.base.regs, max_frames=900, chunk=3, p2_input=ctl)
        hurt = bytes(h.sim.u.mem_read(0x10D014, 1))[0] < ram[0xD014]
        return ok and not hurt, t

    def robust(self, sc, d, sp, e):
        n = 0
        for i, (dx, dy) in enumerate(PERTURB):
            n += self.run(sc, d, sp, e, dx, dy)[0]
            if n + (len(PERTURB) - 1 - i) < 5:      # can no longer reach 5/6
                return n
        return n


def todo_keys(lib, speeds, forms, base=9):
    out = []
    for sc in forms:
        for d in (0, 1):
            for sp in speeds:
                k = key_of(sc, d, sp, base)
                if any(usable(e) for e in lib["plans"].get(k, [])):
                    continue
                out.append((sc, d, sp))
    return out


def sources(lib, sc, d, sp, base=9, n_speeds=4, per_speed=2):
    have = []
    for s in range(1, 31):
        k = key_of(sc, d, s, base)
        es = [e for e in lib["plans"].get(k, []) if usable(e)]
        if es and s != sp:
            have.append((abs(s - sp), s, es[:per_speed]))
    have.sort()
    return [(s, es) for _, s, es in have[:n_speeds]]


def cmd_run(a):
    lib = json.load(open(a.lib, encoding="utf-8"))
    lo, hi = map(int, a.speeds.split("-"))
    flo, fhi = map(int, a.forms.split("-"))
    forms = list(range(flo, fhi + 1))
    if a.jobs > 1 and not a.worker:
        procs = []
        for i in range(a.jobs):
            part = forms[i::a.jobs]
            if not part:
                continue
            outp = f"{a.out}.part{i}"
            cmd = [sys.executable, os.path.abspath(__file__), "run", "--rom", a.rom, "--bios", a.bios, "--lib", a.lib,
                   "--base", a.base, "-o", outp, "--speeds", a.speeds, "--forms-list", ",".join(map(str, part)), "--worker"]
            procs.append((outp, subprocess.Popen(cmd, stdout=open(outp + ".log", "w"), stderr=subprocess.STDOUT)))
        out = json.load(open(a.out)) if os.path.exists(a.out) else {}
        for outp, p in procs:
            p.wait()
            if os.path.exists(outp):
                out.update(json.load(open(outp)))
        json.dump(out, open(a.out, "w"), ensure_ascii=False)
        found = sum(1 for v in out.values() if v)
        print(f"done: tried {len(out)} keys, found plans for {found} keys -> {a.out}")
        return
    if a.forms_list:
        forms = [int(x) for x in a.forms_list.split(",")]
    R = Runner(a.rom, a.bios, a.base)
    out = json.load(open(a.out)) if os.path.exists(a.out) else {}
    keys = todo_keys(lib, range(lo, hi + 1), forms)
    t0 = time.time()
    for i, (sc, d, sp) in enumerate(keys):
        key = key_of(sc, d, sp)
        if key in out:
            continue
        good = []
        for s, es in sources(lib, sc, d, sp):
            for e in es:
                for k in ((1.0, s / sp) if s != sp else (1.0,)):
                    se = scale(e, k) if k != 1.0 else copy.deepcopy(e)
                    ok, t = R.run(sc, d, sp, se)
                    if not ok:
                        continue
                    rob = R.robust(sc, d, sp, se)
                    if rob < 5:
                        continue
                    how = "as is" if k == 1.0 else f"with time scaled by {s}/{sp}"
                    se.update(robust=f"{rob}/6", perfect_at=t, source="near-speed", near={"speed": s, "scale": round(k, 4)},
                              note=f"use the plan for speed {s} {how}: " + e.get("note", ""))
                    for x in ("mame", "human"):
                        se.pop(x, None)
                    good.append(se)
            if len([g for g in good if g["robust"] == "6/6"]) >= 3:
                break
        good.sort(key=lambda g: (-int(g["robust"][0]), g.get("perfect_at") or 999))
        out[key] = good[:3]
        print(f"[{i + 1}/{len(keys)}] {key}: " + (", ".join(f"{g['near']['speed']}x{g['near']['scale']} {g['robust']}"
                                                         for g in good[:3]) or "none found")
              + f"  ({time.time() - t0:.0f} s)", flush=True)
        json.dump(out, open(a.out, "w"), ensure_ascii=False)


def cmd_merge(a):
    lib = json.load(open(a.lib, encoding="utf-8"))
    out = json.load(open(a.near))
    n = 0
    for k, es in out.items():
        if not es:
            continue
        lib["plans"].setdefault(k, [])
        if any(usable(e) for e in lib["plans"][k]):
            continue
        lib["plans"][k] = es + lib["plans"][k]
        n += 1
    json.dump(lib, open(a.lib, "w"), ensure_ascii=False)
    print(f"added plans for {n} keys -> {a.lib}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--rom", required=True)
    r.add_argument("--bios", required=True)
    r.add_argument("--lib", default=LIB_PATH)
    r.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"))
    r.add_argument("-o", "--out", required=True)
    r.add_argument("--speeds", default="8-20")
    r.add_argument("--forms", default="0-35")
    r.add_argument("--forms-list", default=None, help=argparse.SUPPRESS)
    r.add_argument("--jobs", type=int, default=1)
    r.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    m = sub.add_parser("merge")
    m.add_argument("near")
    m.add_argument("--lib", default=LIB_PATH)
    a = ap.parse_args()
    {"run": cmd_run, "merge": cmd_merge}[a.cmd](a)


if __name__ == "__main__":
    main()
