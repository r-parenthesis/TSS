#!/usr/bin/env python3
"""
Twinkle Star Sprites  check plans in the simulator for each character

The player's speed ($D0-$190) and shots differ by character (2P's $10D007). The library plans were checked
from the starting state of character 3 (Yan-Yan). Whether they work for other characters is checked with
perfect/char_bases/base_c<number>.tssrec (positions where 2P is that character; 2P is human-controlled, $10597A = 1).

For each key, the usable plans are tried in order:
  if one succeeds from the unshifted start, it is also tried from starts shifted ±4 dots sideways, and the number of successes (0-3) goes into the plan's "chars".
  Once a 3/3 plan is found, the remaining plans for that key are not tried (at most 4 are tried).

At run time (tss_perfect_play.PerfectPlayer.char_ok), for characters with a starting state, only plans with 2/3 or more in chars are used
(if no plan succeeded, perfects are given up for that key).

Usage:
    python3 tss_char_check.py run --rom twinspri.zip --bios neogeo.zip [--chars 1,2,4] [--jobs 4] [--keys ...]
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
BASE_DIR = os.path.join(HERE, "perfect", "char_bases")
SHIFTS = [(0, 0), (0x400, 0), (-0x400, 0)]
MAX_ENTRIES = 4


def available_chars():
    out = []
    for f in glob.glob(os.path.join(BASE_DIR, "base_c*.tssrec")):
        out.append(int(os.path.basename(f)[6:-7]))
    return sorted(out)


def usable(e):
    return not e.get("star_at") and not e.get("hurt_at")


def check_char(a, ch, keys, lib):
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    h = Sim(a.rom, a.bios, [os.path.join(BASE_DIR, f"base_c{ch}.tssrec")])
    env = h.env

    def run(sc, d, sp, e, dx, dy):
        ram = env.start_script(h.base.ram, sc, d, px=h.P.start_x(sc, d, e.get("px", 0xB400), dx), py=max(0x5000, e.get("py", 0x5800) + dy), speed=sp)
        ctl = PP.make_controller(e, h.sim, demo=False, robust=True)
        ok, n, c, t = env.run_to_end(ram, h.base.regs, max_frames=900, chunk=3, p2_input=ctl)
        hurt = bytes(h.sim.u.mem_read(0x10D014, 1))[0] < ram[0xD014]
        return ok and not hurt

    res = {}
    t0 = time.time()
    for ki, key in enumerate(keys):
        pl = lib["plans"].get(key, [])
        sc, d, sp = PP.PerfectPlayer.parse_key(key, lib["speed"])
        r = {}
        tried = 0
        for ei, e in enumerate(pl):
            if not usable(e):
                continue
            if tried >= MAX_ENTRIES:
                break
            tried += 1
            n = 0
            for i, (dx, dy) in enumerate(SHIFTS):
                if run(sc, d, sp, e, dx, dy):
                    n += 1
                elif i == 0:
                    break
            r[str(ei)] = n
            if n == len(SHIFTS):
                break
        res[key] = r
        if (ki + 1) % 50 == 0:
            print(f"char {ch}: {ki + 1}/{len(keys)} ({time.time() - t0:.0f} s)", flush=True)
    return res


def merge(lib_path, allres):
    lib = json.load(open(lib_path, encoding="utf-8"))
    for ch, res in allres.items():
        for key, r in res.items():
            pl = lib["plans"].get(key, [])
            for ei, n in r.items():
                ei = int(ei)
                if ei < len(pl):
                    pl[ei].setdefault("chars", {})[str(ch)] = n
    json.dump(lib, open(lib_path, "w"), ensure_ascii=False)


def cmd_run(a):
    lib = json.load(open(a.lib, encoding="utf-8"))
    chars = [int(c) for c in a.chars.split(",")] if a.chars else [c for c in available_chars() if c != 3]
    keys = a.keys.split(",") if a.keys else [k for k, pl in lib["plans"].items() if any(usable(e) for e in pl)]
    if a.jobs > 1 and not a.worker:
        # split the work into (character, group of keys) jobs
        jobs = [(ch, keys[i::2]) for ch in chars for i in range(2)]
        procs, running, allres = [], [], {}
        os.makedirs(a.work, exist_ok=True)
        for j, (ch, ks) in enumerate(jobs):
            outp = os.path.join(a.work, f"c{ch}_{j}.json")
            cmd = [sys.executable, os.path.abspath(__file__), "run", "--rom", a.rom, "--bios", a.bios, "--lib", a.lib,
                   "--chars", str(ch), "--keys", ",".join(ks), "--out", outp, "--worker"]
            while len([p for p in running if p.poll() is None]) >= a.jobs:
                time.sleep(5)
            p = subprocess.Popen(cmd, stdout=open(outp + ".log", "w"), stderr=subprocess.STDOUT)
            running.append(p)
            procs.append((ch, outp, p))
        for ch, outp, p in procs:
            p.wait()
            if os.path.exists(outp):
                allres.setdefault(ch, {}).update(json.load(open(outp))[str(ch)])
        merge(a.lib, allres)
        print(f"done: characters {chars} -> {a.lib}")
        return
    allres = {}
    for ch in chars:
        allres[ch] = check_char(a, ch, keys, lib)
    if a.out:
        json.dump({str(k): v for k, v in allres.items()}, open(a.out, "w"))
    if not a.worker:
        merge(a.lib, allres)


def fill_char(a, ch, lib):
    """For keys with no plan usable by character ch, try plans for nearby speeds (those that succeeded with ch, as is / with time stretched or shrunk)
    and plans not yet tried, and add them. Added plans have for_chars = [ch] and are used only by that character"""
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    import tss_near_speed as NS
    import copy
    h = Sim(a.rom, a.bios, [os.path.join(BASE_DIR, f"base_c{ch}.tssrec")])
    env = h.env
    c = str(ch)

    def run(sc, d, sp, e, dx, dy):
        ram = env.start_script(h.base.ram, sc, d, px=h.P.start_x(sc, d, e.get("px", 0xB400), dx), py=max(0x5000, e.get("py", 0x5800) + dy), speed=sp)
        ctl = PP.make_controller(e, h.sim, demo=False, robust=True)
        ok, n, cc, t = env.run_to_end(ram, h.base.regs, max_frames=900, chunk=3, p2_input=ctl)
        hurt = bytes(h.sim.u.mem_read(0x10D014, 1))[0] < ram[0xD014]
        return ok and not hurt, t

    def score(sc, d, sp, e):
        n = 0
        for i, (dx, dy) in enumerate(SHIFTS):
            ok, t = run(sc, d, sp, e, dx, dy)
            n += ok
            if not ok and i == 0:
                break
        return n

    added = {}
    for key, pl in lib["plans"].items():
        if not any(usable(e) for e in pl):
            continue
        if any(e.get("chars", {}).get(c, -1) >= 2 for e in pl):
            continue
        sc, d, sp = PP.PerfectPlayer.parse_key(key, lib["speed"])
        cands = [(copy.deepcopy(e), "untested") for e in pl if usable(e) and c not in e.get("chars", {})]
        for s_ in range(8, 21):
            if s_ == sp:
                continue
            for e in lib["plans"].get(NS.key_of(sc, d, s_), []):
                if usable(e) and e.get("chars", {}).get(c, -1) >= 2:
                    cands.append((copy.deepcopy(e), f"{s_}x1"))
                    cands.append((NS.scale(e, s_ / sp), f"{s_}x{s_ / sp:.3f}"))
        cands.sort(key=lambda x: 0 if x[1] == "untested" else abs(int(x[1].split("x")[0]) - sp))
        for e, how in cands[:12]:
            n = score(sc, d, sp, e)
            if n >= 2:
                e["chars"] = {c: n}
                e["for_chars"] = [ch]
                e["source"] = e.get("source") or "near-speed"
                e["note"] = f"for character {ch} ({how}): " + e.get("note", "")
                e.pop("mame", None)
                added[key] = e
                break
        print(f"char {ch} {key}: " + ("found" if key in added else "none found"), flush=True)
    return added


def cmd_fill(a):
    lib = json.load(open(a.lib, encoding="utf-8"))
    chars = [int(x) for x in a.chars.split(",")] if a.chars else [x for x in available_chars() if x != 3]
    if a.jobs > 1 and not a.worker:
        os.makedirs(a.work, exist_ok=True)
        procs, running = [], []
        for ch in chars:
            outp = os.path.join(a.work, f"fill{ch}.json")
            cmd = [sys.executable, os.path.abspath(__file__), "fill", "--rom", a.rom, "--bios", a.bios, "--lib", a.lib,
                   "--chars", str(ch), "--out", outp, "--worker"]
            while len([p for p in running if p.poll() is None]) >= a.jobs:
                time.sleep(5)
            p = subprocess.Popen(cmd, stdout=open(outp + ".log", "w"), stderr=subprocess.STDOUT)
            running.append(p); procs.append((ch, outp, p))
        lib = json.load(open(a.lib, encoding="utf-8"))
        n = 0
        for ch, outp, p in procs:
            p.wait()
            if os.path.exists(outp):
                for key, e in json.load(open(outp)).items():
                    lib["plans"][key].append(e); n += 1
        json.dump(lib, open(a.lib, "w"), ensure_ascii=False)
        print(f"done: added {n} plans -> {a.lib}")
        return
    res = {}
    for ch in chars:
        res.update(fill_char(a, ch, lib))
    json.dump(res, open(a.out, "w"), ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--rom", required=True)
    r.add_argument("--bios", required=True)
    r.add_argument("--lib", default=LIB_PATH)
    r.add_argument("--chars", default=None)
    r.add_argument("--keys", default=None)
    r.add_argument("--jobs", type=int, default=1)
    r.add_argument("--work", default="/tmp/tss_char_check")
    r.add_argument("--out", default=None)
    r.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    f = sub.add_parser("fill")
    f.add_argument("--rom", required=True)
    f.add_argument("--bios", required=True)
    f.add_argument("--lib", default=LIB_PATH)
    f.add_argument("--chars", default=None)
    f.add_argument("--jobs", type=int, default=1)
    f.add_argument("--work", default="/tmp/tss_char_check")
    f.add_argument("--out", default="/tmp/tss_char_fill.json")
    f.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    {"run": cmd_run, "fill": cmd_fill}[a.cmd](a)


if __name__ == "__main__":
    main()
