#!/usr/bin/env python3
"""
Twinkle Star Sprites  a tool that searches offline for perfect plans for formations and adds them to the agent's library

Works in the Windows command prompt too (Python 3.10 or later; faster with the .pyd of the fast lookahead _tss_fastsim in the same folder).

Usage (plan_tool.bat can be used instead of python):

  1. From test-play records, list the formations where the agent (2P) did not get a perfect
       python tss_plan_tool.py failures rec\\20261202_205102.tssrec -o failures.txt
     Each line of failures.txt is "character number key" (e.g. 3 25/1@12). It may also be written by hand

  2. Search for plans (search in the simulator / make them from records of human play; found plans are checked from that character's starting state)
       python tss_plan_tool.py search --rom twinspri.zip --bios neogeo.zip --from failures.txt --records rec\\*.tssrec -o found.json
       python tss_plan_tool.py search --rom twinspri.zip --bios neogeo.zip --char 3 --keys 25/1@12,6/1@15 -o found.json
     --method sim / human / both (default both). --jobs searches in parallel (about the number of CPU cores - 1)

  3. Add the found plans to the library (a backup of the library is saved to perfect\\backup before adding)
       python tss_plan_tool.py add found.json --rom twinspri.zip --bios neogeo.zip --first
     --first: for that character, use the new plans before the existing ones (if omitted, they are used only when the existing plans cannot be used)
     Also rebuilds the player paths of the added formations (tss_plan_paths.json; used for reaper prediction).
     The table of times when dodging is allowed (tss_dodge_profiles.json) holds only one plan per key, so it is not rebuilt
     (new plans do not dodge midway; when in danger the plan is dropped and the agent switches to evasion)

  4. Number of formations with plans, per character
       python tss_plan_tool.py status [--char 3]

Key: "script/direction" (speed 9) or "script/direction@speed". Script 0-39, direction 0 / 1, speed 8-20.
New plans are used only by the character they were searched for ("for_chars"). Character 0 (Load Ran) uses the plans of 10 (Dark Ran).
"""
import argparse
import datetime
import glob
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
BASE_DIR = os.path.join(HERE, "perfect", "char_bases")
BACKUP_DIR = os.path.join(HERE, "perfect", "backup")
CHAR_ALIAS = {0: 10}               # same as tss_perfect_play.PerfectPlayer.CHAR_ALIAS
CHAR_SHIFTS = 3                    # character check: count over the first 3 shifted starts (same as tss_char_check)
CHAR_MIN_OK = 2                    # only take plans that succeeded at least this many of them (tss_perfect_play.PerfectPlayer.CHAR_MIN_OK)
MAX_WINDOWS = 12                   # in the simulator search, number of detonation candidates tried per waiting position


def load_lib(path=LIB_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def expand(paths):
    """The Windows command prompt does not expand *, so expand it here"""
    out = []
    for p in paths:
        g = sorted(glob.glob(p))
        out += g if g else [p]
    return out


def base_path(ch):
    c = CHAR_ALIAS.get(ch, ch)
    p = os.path.join(BASE_DIR, f"base_c{c}.tssrec")
    if not os.path.exists(p):
        raise SystemExit(f"no starting state for character {ch}: {p}")
    return p


def parse_key(key, base_speed):
    import tss_perfect_play as PP
    return PP.PerfectPlayer.parse_key(key, base_speed)


def key_of(sc, d, sp, base_speed):
    return f"{sc}/{d}" + ("" if sp == base_speed else f"@{sp}")


def usable_plan(lib, ch, key):
    """Whether the current library has a plan usable by that character (same judgement as the agent)"""
    import tss_perfect_play as PP
    pp = PP.PerfectPlayer(lib, log=lambda *a: None)
    pp.agent_char = ch
    sc, d, sp = parse_key(key, lib["speed"])
    k, e = pp.lookup(sc, d, sp)
    return e is not None


# ---------------------------------------------------------------------------------------------
# failures: formations in the records where 2P (the agent) did not get a perfect

def chars_by_frame(path, side):
    """Points in a record where the character number changes [(frame, character)]"""
    from tss_record import read_records
    adr = 0xC007 if side == 1 else 0xD007
    out = []
    for r in read_records(path):
        if r.ram is None:
            continue
        c = r.ram[adr]
        if not out or out[-1][1] != c:
            out.append((r.frame, c))
    return out


def char_at(changes, frame):
    c = None
    for f, ch in changes:
        if f > frame:
            break
        c = ch
    return c


def cmd_failures(a):
    import tss_human_ref as H
    lib = load_lib(a.lib)
    rows = []
    for path in expand(a.records):
        changes = chars_by_frame(path, a.side)
        for ref in H.scan_file(path, lib["script_ptrs"], sides=(a.side,)):
            ch = char_at(changes, ref["start"])
            key = key_of(ref["sc"], ref["d"], ref["speed"], lib["speed"])
            rows.append((path, ref, ch, key))
    bad = {}
    print(f"{'record':20s} {'frame':>7s} char  key          result")
    for path, ref, ch, key in rows:
        if ch is None or ref["sc"] >= 40:
            continue
        has = usable_plan(lib, ch, key)
        res = "perfect" if ref["perfect"] else ("hit" if ref.get("hurt") else f"failed ({ref['c']}/{ref['n'] - 1} chained)")
        print(f"{os.path.basename(path)[:20]:20s} {ref['start']:7d} {ch:5d}  {key:12s} {res}{'' if has else ' (no plan)'}")
        if not ref["perfect"]:
            bad.setdefault((ch, key), 0)
            bad[(ch, key)] += 1
    print(f"\nformations {len(rows)}, not perfect {sum(bad.values())} (character/key pairs {len(bad)})")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write("# character_number key   (list made by tss_plan_tool.py failures; anything after # is ignored)\n")
            for (ch, key), n in sorted(bad.items()):
                f.write(f"{ch} {key}   # {n} times\n")
        print(f"-> {a.out}")


# ---------------------------------------------------------------------------------------------
# search: search for plans (run in worker processes in parallel)

_SIMS = {}


def _sim(rom, bios, ch):
    """Simulator per character (tss_human_ref.Sim; the starting state is that character's base_c<number>.tssrec)"""
    if ch not in _SIMS:
        import tss_human_ref as H
        _SIMS[ch] = H.Sim(rom, bios, [base_path(ch)])
    return _SIMS[ch]


def _verify(S, sc, d, sp, e):
    """Try with 6 slightly shifted starts. (successes of the 6, successes of the first 3, frame of the perfect)"""
    import tss_human_ref as H
    n_ok, n3, at = 0, 0, None
    for i, (dx, dy) in enumerate(H.PERTURB):
        ok, c, n, t = S.run(sc, d, sp, e, dx, dy)
        n_ok += ok
        if i < CHAR_SHIFTS:
            n3 += ok
        if i == 0:
            if not ok:
                return 0, 0, None            # plans that fail from the unshifted start are not used
            at = t
    return n_ok, n3, at


def _search_sim(S, sc, d, sp, log):
    """Search with the simulator only (tss_perfect.find_windows finds detonation candidates, realize_planned turns them into a shot sequence)"""
    P, env = S.P, S.env
    found = []
    for hx in P.HOLD_XS:
        ram = env.start_script(S.base.ram, sc, d, px=hx, py=0x5800, speed=sp)
        try:
            wins, mon0 = P.find_windows(env, ram, S.base.regs)
        except Exception as ex:
            log(f"    waiting position {hx:#06x}: could not find candidates ({ex})")
            continue
        order = sorted(mon0.seen, key=lambda s_: mon0.seen[s_])
        wins = sorted(wins, key=lambda w: (len(w[2]), abs(w[0] - 150)))[:MAX_WINDOWS]
        log(f"    waiting position {hx:#06x}: {len(wins)} detonation candidates")
        for w in wins:
            hold = [(0, hx, 0x5800)]
            try:
                plan = P.realize_planned(env, ram, S.base.regs, w, hold=hold, order=order)
            except Exception:
                plan = None
            if not plan:
                continue
            t, k, preps, hp_k, delay = w
            e = {"type": "act", "actions": plan["actions"], "hold": [list(h) for h in hold], "avoid": plan.get("avoid", False),
                 "approach": plan.get("approach"), "px": hx, "py": 0x5800,
                 "note": f"simulator search (sim): detonate by destroying zako #{k + 1} around frame {t}, preparation {len(preps)}, {sum(1 for x in plan['actions'] if x[3])} shots",
                 "source": "sim"}
            found.append(e)
            break                             # one per waiting position
    return found


def _search_human(S, refs, sc, d, sp, log):
    """Make plans from records of human play (same as tss_human_ref.replay: trace the human; if that fails, search using how the human did it as a hint)"""
    import tss_human_ref as H
    out = []
    for ref in refs:
        best = None
        for shift in (0, 1, -1, 2, -2, 3):
            for avoid in (False, True):
                e = H.entry_from_ref(ref, shift=shift, avoid=avoid)
                if e is None:
                    continue
                ok, c, n, t = S.run(sc, d, sp, e)
                if ok:
                    best = (e, "human", shift)
                    break
            if best:
                break
        if best is None:
            for shift in (0, 1, -1):
                e = H.plan_from_ref(S, ref, shift)
                if e is None:
                    continue
                ok, c, n, t = S.run(sc, d, sp, e)
                if ok:
                    best = (e, "human+plan", shift)
                    break
        if best is None:
            log(f"    human record {os.path.basename(ref['file'])} F{ref['start']}: could not make a plan")
            continue
        e, src, shift = best
        e = dict(e)
        e.update({"note": f"from human play ({src}): " + H.describe(ref), "source": src,
                  "human": {"file": os.path.basename(ref["file"]), "start": ref["start"], "side": ref["side"], "shift": shift}})
        out.append(e)
    return out


def search_task(args):
    """Search one (character, key). Runs in a worker process. Returns (ch, key, [plans], log lines)"""
    rom, bios, ch, key, base_speed, methods, refs, mirror_refs = args
    lines = []
    log = lambda m: lines.append(m)
    t0 = time.time()
    S = _sim(rom, bios, ch)
    sc, d, sp = parse_key(key, base_speed)
    cands = []
    if "human" in methods:
        cands += _search_human(S, refs, sc, d, sp, log)
        if mirror_refs:
            import tss_perfect_play as PP
            for e in _search_human(S, mirror_refs, sc, 1 - d, sp, log):
                m = PP.mirror_entry(e)
                m["note"] = "mirrored: " + e["note"]
                cands.append(m)
    if "sim" in methods:
        cands += _search_sim(S, sc, d, sp, log)
    good = []
    for e in cands:
        n6, n3, at = _verify(S, sc, d, sp, e)
        log(f"    check: {e['note'][:50]}... -> shifted starts {n6}/6, character {ch} check {n3}/{CHAR_SHIFTS}")
        if n3 < CHAR_MIN_OK:
            continue
        e = dict(e)
        e.update({"robust": f"{n6}/6", "chars": {str(CHAR_ALIAS.get(ch, ch)): n3}, "for_chars": [CHAR_ALIAS.get(ch, ch)],
                  "found": datetime.date.today().isoformat()})
        if at:
            e["perfect_at"] = at
        good.append(e)
    good.sort(key=lambda e: (-e["chars"][str(CHAR_ALIAS.get(ch, ch))], -int(e["robust"].split("/")[0])))
    lines.append(f"  -> {len(good)} plans ({time.time() - t0:.0f} s)")
    return ch, key, good, lines


def _init_worker(here):
    if here not in sys.path:
        sys.path.insert(0, here)


def read_targets(a, base_speed):
    targets = []
    if a.from_file:
        with open(a.from_file, encoding="utf-8") as f:
            for ln in f:
                ln = ln.split("#", 1)[0].strip()
                if not ln:
                    continue
                p = ln.split()
                targets.append((int(p[0]), p[1]))
    if a.keys:
        if a.char is None:
            raise SystemExit("with --keys, also give --char (character number)")
        targets += [(a.char, k.strip()) for k in a.keys.split(",") if k.strip()]
    if a.char is not None and a.from_file:
        targets = [t for t in targets if t[0] == a.char]
    seen, out = set(), []
    for t in targets:
        parse_key(t[1], base_speed)          # check the notation
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def cmd_search(a):
    import tss_human_ref as H
    lib = load_lib(a.lib)
    bs = lib["speed"]
    targets = read_targets(a, bs)
    if not targets:
        raise SystemExit("no formations to search (give --from, or --char and --keys)")
    methods = ("sim", "human") if a.method == "both" else (a.method,)
    refs_by_key = {}
    if "human" in methods:
        recs = expand(a.records or [])
        if not recs:
            print("no records of human play (--records), so only the simulator search is done")
            methods = tuple(m for m in methods if m != "human")
        for p in recs:
            for ref in H.scan_file(p, lib["script_ptrs"], sides=(1, 2)):
                if ref["perfect"] and not ref.get("contaminated"):
                    refs_by_key.setdefault(key_of(ref["sc"], ref["d"], ref["speed"], bs), []).append(ref)
        if recs:
            print(f"records of human play: {len(recs)} files, {sum(len(v) for v in refs_by_key.values())} formations with a perfect")
    if not methods:
        raise SystemExit("no search method")
    tasks = []
    for ch, key in targets:
        sc, d, sp = parse_key(key, bs)
        refs = refs_by_key.get(key, [])[:a.max_refs]
        mirror = refs_by_key.get(key_of(sc, 1 - d, sp, bs), [])[:a.max_refs] if a.mirror else []
        tasks.append((os.path.abspath(a.rom), os.path.abspath(a.bios) if a.bios else None, ch, key, bs, methods, refs, mirror))
    print(f"formations to search: {len(tasks)} (methods: {'/'.join(methods)}, parallel jobs {a.jobs})", flush=True)
    found = json.load(open(a.out, encoding="utf-8")) if (a.out and os.path.exists(a.out) and a.append) else {}
    t0 = time.time()

    def done(res):
        ch, key, good, lines = res
        print(f"[character {ch}] {key}", flush=True)
        for ln in lines:
            print(ln, flush=True)
        if good:
            found.setdefault(key, []).extend(good)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as f:
                json.dump(found, f, ensure_ascii=False, indent=1)

    if a.jobs > 1:
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor, as_completed
        # use the same start method as Windows (spawn)
        with ProcessPoolExecutor(max_workers=a.jobs, initializer=_init_worker, initargs=(HERE,),
                                 mp_context=mp.get_context("spawn")) as ex:
            futs = [ex.submit(search_task, t) for t in tasks]
            for fu in as_completed(futs):
                done(fu.result())
    else:
        for t in tasks:
            done(search_task(t))
    n = sum(len(v) for v in found.values())
    print(f"\ndone: {n} plans / {len(found)} keys ({time.time() - t0:.0f} s)" + (f" -> {a.out}" if a.out else ""))
    if n and a.out:
        print(f"to add them to the library: python tss_plan_tool.py add {a.out} --rom {a.rom}" + (f" --bios {a.bios}" if a.bios else "")
              + " [--first]")


# ---------------------------------------------------------------------------------------------
# add: add to the library

def _same(e1, e2):
    k = ("type", "actions", "shots", "hold", "px", "py")
    return all(e1.get(x) == e2.get(x) for x in k)


def cmd_add(a):
    found = json.load(open(a.found, encoding="utf-8"))
    lib = load_lib(a.lib)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(BACKUP_DIR, f"tss_perfect_lib_{stamp}.json")
    shutil.copyfile(a.lib, bak)
    print(f"backup: {bak}")
    changed = []
    for key, es in found.items():
        cur = lib["plans"].setdefault(key, [])
        new = [e for e in es if not any(_same(e, x) for x in cur)]
        if not new:
            continue
        lib["plans"][key] = (new + cur) if a.first else (cur + new)
        changed.append(key)
        print(f"{key}: added {len(new)} {'at the front' if a.first else 'at the end'} (characters {sorted({c for e in new for c in e.get('for_chars', [])})})")
    if not changed:
        print("no plans to add (already in the library)")
        return
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False, indent=0)
    print(f"-> {a.lib} ({len(changed)} keys)")
    if a.rom:
        keys = ",".join(changed)
        cmd = [sys.executable, os.path.join(HERE, "tss_plan_paths.py"), "build", "--rom", a.rom, "--keys", keys, "--redo",
               "--lib", a.lib]
        if a.bios:
            cmd += ["--bios", a.bios]
        print("rebuilding the player paths (tss_plan_paths.json)...", flush=True)
        subprocess.run(cmd, check=False)
    else:
        print("note: no --rom, so the player paths (tss_plan_paths.json) were not rebuilt")
    print(f"to undo, copy {bak} over {a.lib}")


# ---------------------------------------------------------------------------------------------
# status: number of formations with plans, per character

def cmd_status(a):
    import tss_perfect_play as PP
    lib = load_lib(a.lib)
    speeds = list(range(8, 21))
    chars = [a.char] if a.char is not None else list(range(0, 13))
    pp = PP.PerfectPlayer(lib, log=lambda *x: None)
    total = 32 * 2                                  # count scripts 0-31 (normal) and special bubble formations 32-35 (36-39 are the same scripts)
    print("char  " + " ".join(f"s{s:2d}" for s in speeds) + "   (script/direction pairs with plans / " + str(36 * 2) + ")")
    for ch in chars:
        pp.agent_char = ch
        row = []
        for sp in speeds:
            n = 0
            for sc in range(36):
                for d in (0, 1):
                    k, e = pp.lookup(sc, d, sp)
                    n += e is not None
            row.append(n)
        print(f"{ch:4d}    " + " ".join(f"{n:4d}" for n in row))
    if a.char is not None and a.missing:
        pp.agent_char = a.char
        miss = [key_of(sc, d, sp, lib["speed"]) for sp in speeds for sc in range(36) for d in (0, 1)
                if pp.lookup(sc, d, sp)[1] is None]
        print(f"\nformations with no plan for character {a.char}: {len(miss)}")
        print(",".join(miss))
        if a.out:
            with open(a.out, "w", encoding="utf-8") as f:
                for k in miss:
                    f.write(f"{a.char} {k}\n")
            print(f"-> {a.out} (usable with search --from)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lib", default=LIB_PATH, help="plan library (default perfect/tss_perfect_lib.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("failures", help="list the formations in records where no perfect was achieved")
    f.add_argument("records", nargs="+", help="*.tssrec (records of the agent's test play)")
    f.add_argument("--side", type=int, default=2, help="side to check (default 2 = agent)")
    f.add_argument("-o", "--out", default=None, help="file to write the list to (used with search --from)")
    s = sub.add_parser("search", help="search for plans")
    s.add_argument("--rom", required=True, help="twinspri.zip")
    s.add_argument("--bios", default=None, help="neogeo.zip")
    s.add_argument("--from", dest="from_file", default=None, help="list made by failures / status --missing")
    s.add_argument("--char", type=int, default=None, help="character number (with --keys; with --from, only that character)")
    s.add_argument("--keys", default=None, help="keys (e.g. 25/1@12,6/1@15)")
    s.add_argument("--method", choices=("both", "sim", "human"), default="both")
    s.add_argument("--records", nargs="*", default=None, help="records of human play (*.tssrec; either 1P or 2P side)")
    s.add_argument("--mirror", action="store_true", help="also use the mirrored formations of the other direction from the human records")
    s.add_argument("--max-refs", type=int, default=4, help="maximum number of human records used per key")
    s.add_argument("--jobs", type=int, default=1)
    s.add_argument("-o", "--out", default="found.json")
    s.add_argument("--append", action="store_true", help="add to the results already in the -o file")
    d = sub.add_parser("add", help="add the found plans to the library")
    d.add_argument("found", help="result of search (found.json)")
    d.add_argument("--rom", default=None, help="twinspri.zip (used to rebuild the player paths)")
    d.add_argument("--bios", default=None)
    d.add_argument("--first", action="store_true", help="for that character, use them before the existing plans")
    t = sub.add_parser("status", help="number of formations with plans, per character")
    t.add_argument("--char", type=int, default=None)
    t.add_argument("--missing", action="store_true", help="list the formations with no plan for the --char character")
    t.add_argument("-o", "--out", default=None)
    a = ap.parse_args()
    {"failures": cmd_failures, "search": cmd_search, "add": cmd_add, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    main()
