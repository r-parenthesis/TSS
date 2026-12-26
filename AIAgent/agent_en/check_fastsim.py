#!/usr/bin/env python3
"""
Check that tss_fastsim (the C extension module) works correctly.

    python check_fastsim.py --rom twinspri.zip --bios neogeo.zip

From positions in perfect/char_bases/*.tssrec, run 24-frame lookaheads with several inputs and compare the results with
the results computed on Linux (hashes in fastsim_reference.json). The results are compared in 5 parts (object lists,
player positions, the record of hitboxes etc., RAM after the lookahead, registers), and when they differ, the differing
parts are shown.
It also checks that the version that skips the display routines (used by the agent) gives the same results as the version
that does not, and that the way the agent passes inputs (integer sequences, integers, stopping at a hit) gives the same
results as passing functions, and that evaluating candidates together in C (score_plans) gives the same results as
tss_p2_agent.score_candidate (also when a shared start runs only once, share, and with shared starts found automatically,
share = -1), that the avoiding direction of plan controllers computed in C (avoid_pick) is the same as the Python code, and
that the results are the same with and without the fast-forward of small loops (hle), the table of pre-decoded instructions (dec)
and the C version of the reaper prediction. Finally, it measures the speed.

--make-reference: rebuild the reference file (fastsim_reference.json) (for development, e.g. after changing the recorded values).
--unicorn: also compare with the results of tss_sim.py (unicorn), if unicorn is installed.
"""
import argparse
import glob
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

INPUTS = ((0,), (8,), (4 | 16,), (1 | 16,), (2,), (5,), (10 | 16,), (16, 0, 8, 8, 16, 4))
FRAMES = 24
STOP_FRAMES = 120   # the stop-at-hit check looks further ahead (no hits occur within 24 frames)
REF_VERSION = 2
PARTS = ("objects", "path", "boxes", "ram", "regs")   # parts of a result (hashed and compared in this order)


def _h(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:32]


def digest(sim, out) -> dict:
    """Hash of each part of the result {part: hash}"""
    r = sim.core.get_regs() if hasattr(sim, "core") else None
    if r is None:                       # unicorn
        from tss_perfect import regs_of
        r = regs_of(sim.u)
    r = list(r)
    r[16] &= ~2                         # the V flag can differ from unicorn (see tss_fastsim.py)
    return {"objects": _h(repr(out).encode()),
            "path": _h(repr(sim.last_player_path).encode()),
            "boxes": _h(repr(sim.last_boxes).encode()),
            "ram": _h(bytes(sim.u.mem_read(0x100000, 0x10000))),
            "regs": _h(repr(r).encode())}


def box_keys(sim) -> list:
    keys = set()
    for d in sim.last_boxes:
        keys.update(k for k in d if isinstance(k, str))
    return sorted(keys)


def need_files():
    """Whether the files needed for the check are present. If not, return a description of what is missing"""
    missing = []
    if not os.path.exists(os.path.join(HERE, "tss_record.py")):
        missing.append("tss_record.py")
    if not glob.glob(os.path.join(HERE, "perfect", "char_bases", "*.tssrec")):
        missing.append(os.path.join("perfect", "char_bases", "*.tssrec"))
    return missing


def cases():
    from tss_record import read_records
    for path in sorted(glob.glob(os.path.join(HERE, "perfect", "char_bases", "*.tssrec"))):
        rec = next(iter(read_records(path)))
        for k, pat in enumerate(INPUTS):
            yield f"{os.path.basename(path)}#{k}", rec, [pat[i % len(pat)] for i in range(FRAMES)]


def run_all(sim, raw=False, fast_inputs=False):
    """Hashes of the parts of the result for each case. raw: return (object lists, player positions, boxes) as is instead.
    fast_inputs: pass inputs as the agent does, as an integer sequence (2P) and an integer (1P)"""
    sim.record_boxes = True
    res = {}
    for name, rec, inp in cases():
        if fast_inputs:
            out = sim.predict_run(rec.ram, rec.regs, FRAMES, p2_input=list(inp), p1_input=0)
        else:
            out = sim.predict_run(rec.ram, rec.regs, FRAMES, p2_input=lambda t, inp=inp: inp[t - 1],
                                  p1_input=lambda t: 0)
        res[name] = (out, sim.last_player_path, sim.last_boxes) if raw else digest(sim, out)
    return res


def compare(ref_cases: dict, got: dict):
    """Compare with the reference. Returns (number matched, names of differing cases, number of differences per part)"""
    bad, per_part = [], {p: 0 for p in PARTS}
    for k, v in ref_cases.items():
        g = got.get(k)
        if g == v:
            continue
        bad.append(k)
        for p in PARTS:
            if g is None or not isinstance(v, dict) or g.get(p) != v.get(p):
                per_part[p] += 1
    return len(ref_cases) - len(bad), bad, per_part


def check_score(sim, jobs) -> bool:
    """score_plans vs tss_p2_agent.score_candidate"""
    try:
        import tss_p2_agent as A
    except Exception as e:              # tss_p2_agent.py is not next to this file
        print(f"score: skipped ({e})")
        return True
    if not getattr(sim, "FAST_SCORE", False):
        print("score: skipped (this tss_fastsim has no score_plans)")
        return True
    Ag = A.Agent
    bad = total = 0
    auto = hasattr(sim.core, "avoid_pick")        # versions with share = -1 (shared starts found automatically; from 2026-12-09)
    sim.record_boxes = True
    for name, rec, inp in cases():
        k = 6
        plans = [list(inp)] + [[inp[0]] * k + [x | (inp[t] & 16) for t, x in zip(range(k, FRAMES), [b] * FRAMES)]
                               for b in (0, 1, 2, 4, 8)]
        if auto:
            # candidates that branch at various points (with share = -1, states at several depths are kept and continued)
            plans += [[inp[0]] * k2 + [b] * (FRAMES - k2) for k2, b in ((3, 8), (3, 4), (12, 1), (12, 2), (18, 5))]
        st_hit = A.HIT_STATES_REAL and rec.ram[0x5940] not in A.HIT_STATES
        params = (Ag.MARGIN, Ag.SAFE_GAP, tuple(Ag.ME_BOX), tuple(Ag.OBJ_BOX), tuple(A.HIT_STATES), st_hit,
                  (A.FIELD_X[0], A.FIELD_X[1], A.FIELD_Y[0], A.FIELD_Y[1]), 24 * A.DOT)
        A.STOP_ON_HIT = True
        ref = [tuple(A.score_candidate(sim, rec.ram, rec.regs, p, A.DODGE_KINDS, Ag.MARGIN, Ag.SAFE_GAP, Ag.ME_BOX,
                                       Ag.OBJ_BOX)) for p in plans]
        for share in ((0, k, -1) if auto else (0, k)):
            got = sim.score_plans(rec.ram, rec.regs, FRAMES, A.DODGE_KINDS, plans, rec.ram[0xFD96], True, params, share=share)
            total += 1
            if [tuple(g) for g in got] != ref:
                bad += 1
        jobs.append((rec, plans, params, ref, (0, k, -1) if auto else (0, k)))
    print(f"score: {total - bad}/{total} same results")
    return not bad


def check_shared(rom, bios, sim, jobs) -> bool:
    """Whether the evaluation of the candidates shared by 3 processes (tss_score_pool; --workers of the agent) gives the same results as
    one process. jobs: the candidates evaluated in check_score and their results"""
    import tss_p2_agent as A
    from tss_score_pool import ScorePool
    bad = n = 0
    pool = ScorePool(3, os.path.abspath(rom), os.path.abspath(bios) if bios else None, skip_display=sim.skip_display)
    try:
        if len(pool) != 3:
            print(f"shared evaluation: only {len(pool)} of 3 processes could be started")
            return False
        sim.pool = pool
        for rec, plans, params, ref, shares in jobs:
            for share in shares:
                got = sim.score_plans(rec.ram, rec.regs, FRAMES, A.DODGE_KINDS, plans, rec.ram[0xFD96], True, params, share=share)
                n += 1
                bad += [tuple(g) for g in got] != ref
        late = pool.late
    finally:
        sim.pool = None
        pool.close()
    print(f"shared evaluation: {n - bad}/{n} same results (3 processes" + (f"; a helper was late {late} times" if late else "") + ")")
    return not bad


def check_next(sim) -> bool:
    """Whether looking ahead from the state one frame ahead (its RAM and registers) gives the same results as looking ahead in one go.
    This checks that the agent can think about the next state it has built (tss_p2_agent.Ahead)"""
    bad = n = 0

    def end():                          # RAM and registers at the end of a lookahead
        return bytes(sim.u.mem_read(0x100000, 0x10000)), tuple(sim.core.get_regs())
    sim.record_boxes = True
    for name, rec, inp in cases():
        full = sim.predict_run(rec.ram, rec.regs, FRAMES, p2_input=inp, p1_input=0)
        want = (full[1:], sim.last_player_path[1:], sim.last_boxes[1:], end())
        sim.predict_run(rec.ram, rec.regs, 1, p2_input=inp, p1_input=0)
        ram, regs = end()
        out = sim.predict_run(ram, regs, FRAMES - 1, p2_input=inp[1:], p1_input=0)
        n += 1
        bad += (out, sim.last_player_path, sim.last_boxes, end()) != want
    print(f"next state: {n - bad}/{n} same results")
    return not bad


def check_hle(rom, bios, FastSim) -> bool:
    """Fast-forwarding the uneventful iterations of small loops in C (fastsim_src/fs_hle.c): are the look-ahead results, RAM,
    registers and the rough instruction count all the same as without it?"""
    a, b = FastSim(rom, bios, hle=False), FastSim(rom, bios, hle=True)
    if not hasattr(b.core, "hle"):
        print("loop fast-forward: this _tss_fastsim is an old build without it; skipped")
        return True
    n = bad = 0
    for name, rec, inp in cases():
        pat = INPUTS[int(name.rsplit("#", 1)[1])]
        seq = [pat[i % len(pat)] for i in range(STOP_FRAMES)]
        r = []
        for sim in (a, b):
            sim.record_boxes = True
            out = sim.predict_run(rec.ram, rec.regs, STOP_FRAMES, p2_input=seq, p1_input=seq)
            r.append((digest(sim, out), sim.core.get_regs(), sim.core.last_insn))
        n += 1
        bad += r[0] != r[1]
    print(f"loop fast-forward: {n - bad}/{n} same results ({STOP_FRAMES} frames)")
    return not bad


def check_dec(rom, bios, FastSim) -> bool:
    """Running from the table of pre-decoded instructions (fastsim_src/fs_dec.c): are the lookahead results, RAM, registers, clock
    cycles and number of faults all the same as without it? Also compared from positions whose RAM, registers or PC were changed
    at random (including address faults and runs that reach the instruction limit)"""
    import random
    a, b = FastSim(rom, bios, dec=False), FastSim(rom, bios, dec=True)
    if not getattr(b.core, "dec", False):
        print("pre-decoded table: this _tss_fastsim does not have it (an old build, or a compiler that cannot use it); skipped")
        return True
    rnd = random.Random(1)

    def same(ram, regs, frames, seq) -> bool:
        r = []
        for sim in (a, b):
            sim.record_boxes = True
            sim.core.faults = 0
            out = sim.predict_run(ram, regs, frames, p2_input=seq, p1_input=seq)
            r.append((digest(sim, out), sim.core.get_regs(), sim.core.last_cycles, sim.core.faults, sim.core.rom_writes))
        return r[0] == r[1]

    n = bad = n2 = bad2 = 0
    for name, rec, inp in cases():
        pat = INPUTS[int(name.rsplit("#", 1)[1])]
        n += 1
        bad += not same(rec.ram, rec.regs, STOP_FRAMES, [pat[i % len(pat)] for i in range(STOP_FRAMES)])
        for kind in ("ram", "regs", "pc"):
            ram, regs = bytearray(rec.ram), list(rec.regs)
            if kind == "ram":
                for _ in range(rnd.choice((1, 8, 64))):
                    ram[rnd.randrange(0x10000)] = rnd.randrange(256)
            elif kind == "regs":
                regs[rnd.randrange(16)] = rnd.getrandbits(32)
            else:
                regs[17] = rnd.randrange(0x400, 0x30000) & ~1
            n2 += 1
            bad2 += not same(bytes(ram), regs, 6, list(inp))
    print(f"pre-decoded table: {n - bad}/{n} same results ({STOP_FRAMES} frames), {n2 - bad2}/{n2} from broken states")
    return not bad and not bad2


def check_death() -> bool:
    """Is the reaper prediction computed in C (death_arrival, death_escape) the same as the Python one (random positions and speeds)?"""
    import random
    from types import SimpleNamespace as NS
    import tss_p2_agent as A
    if not hasattr(A._FS, "death_escape"):
        print("reaper prediction: this _tss_fastsim is an old build without it; skipped")
        return True
    rnd = random.Random(1)
    ag = A.Agent()
    n, bad, keep = 300, 0, A.DEATH_C
    for _ in range(n):
        ds = [NS(x=rnd.randrange(0x8000, 0xE000), y=rnd.randrange(0x3800, 0xB800), heading=rnd.randrange(0x8000),
                 dtimer=rnd.randrange(120), slot=i, box=rnd.choice((None, (-1024, 1000, -900, 1100))))
              for i in range(rnd.choice((1, 1, 2, 4)))]
        ram = bytearray(0x10000)
        inv = rnd.choice((0xFFFF, 0xFFFF, rnd.randrange(80)))
        ram[A.INV_ADDR], ram[A.INV_ADDR + 1] = inv >> 8, inv & 0xFF
        s = NS(deaths=ds, x=rnd.randrange(*A.FIELD_X), y=rnd.randrange(*A.FIELD_Y), ram=ram,
               death_turn=rnd.randrange(0x40, 0x181), death_speed=rnd.randrange(0x60, 0x101))
        ag.speed, ag.freeze_left = rnd.choice((256, 320, 448)), rnd.choice((0, 0, 20))
        pts = [(rnd.randrange(*A.FIELD_X), rnd.randrange(*A.FIELD_Y)) for _ in range(20)]
        path = rnd.choice((None, lambda t: pts[t // 40]))
        plan = rnd.choice((rnd.choice(A.MOVES), [rnd.choice(A.MOVES) for _ in range(24)]))
        r = []
        for A.DEATH_C in (True, False):
            r.append((A.death_arrival(s, freeze=ag.freeze_left, me_path=path), ag.death_escape_cont(s, plan)))
        bad += r[0] != r[1]
    A.DEATH_C = keep
    print(f"reaper prediction: {n - bad}/{n} same results")
    return not bad


def check_avoid(sim) -> bool:
    """Avoiding direction of plan controllers: whether the result computed in C (Core.avoid_pick) is the same as the Python
    code (the avoid part of tss_perfect.PlanController._move_bits and tss_perfect_play.EvadeController). Compared on states
    some tens of frames after the plan starts (formation zako are out), with various player positions and goals"""
    import random
    import struct
    if not hasattr(sim.core, "avoid_pick"):
        print("avoid: skipped (this tss_fastsim has no avoid_pick)")
        return True
    try:
        import tss_perfect as P
        import tss_perfect_play as PP
    except Exception as e:
        print(f"avoid: skipped ({e})")
        return True
    rnd = random.Random(1)
    x0, x1, y0, y1 = P.PlanController.FIELD
    total = bad = near = 0
    saved = P.AVOID_C
    try:
        for path in sorted(glob.glob(os.path.join(HERE, "perfect", "char_bases", "*.tssrec"))):
            from tss_record import read_records
            rec = next(iter(read_records(path)))
            for n in (20, 40, 60, 80):
                sim.predict_run(rec.ram, rec.regs, n, p2_input=[0] * n, p1_input=0)
                ram = bytes(sim.u.mem_read(0x100000, 0x10000))
                objs = [struct.unpack(">HH", ram[o:o + 4])[::-1] for o in range(P.P2F, P.P2F + 30 * 0x100, 0x100)
                        if ram[o + 0x28] and ram[o + 0x7B] in PP.EvadeController.KINDS]
                for _ in range(20):
                    if objs and rnd.random() < 0.8:
                        ox, oy = rnd.choice(objs)
                        px, py = ox + rnd.randint(-0x2000, 0x2000), oy + rnd.randint(-0x2000, 0x2000)
                    else:
                        px, py = rnd.randint(x0, x1), rnd.randint(y0, y1)
                    px, py = min(max(px, x0), x1), min(max(py, y0), y1)
                    goal = None if rnd.random() < 0.3 else (rnd.randint(x0, x1), rnd.randint(y0, y1))
                    gx, gy = goal if goal else (None, None)
                    res = []
                    for use_c in (True, False):
                        P.AVOID_C = use_c
                        sim.u.mem_write(0x100000, ram)
                        a = P.PlanController(sim, [], None, None, 0, 0x200, avoid=True)._move_bits(0, px, py, gx, gy)
                        sim.u.mem_write(0x105900, struct.pack(">HH", py, px))
                        b = PP.EvadeController(sim, goal)(0)
                        res.append((a, b))
                    total += 1
                    bad += res[0] != res[1]
                    near += bool(objs)
    finally:
        P.AVOID_C = saved
    print(f"avoid: {total - bad}/{total} same results ({near} with objects on the field)")
    return not bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rom", required=True)
    ap.add_argument("--bios", default=None)
    ap.add_argument("--make-reference", action="store_true")
    ap.add_argument("--unicorn", action="store_true")
    a = ap.parse_args()
    missing = need_files()
    if missing:
        print("ERROR: these files are missing next to check_fastsim.py (" + HERE + "):", file=sys.stderr)
        for m in missing:
            print("  " + m, file=sys.stderr)
        print("Put check_fastsim.py in the agent folder, or extract tss_fastsim_win64.zip with its folders.", file=sys.stderr)
        sys.exit(2)
    import _tss_fastsim
    print("module:", _tss_fastsim.__file__)
    print("python:", sys.version.split()[0], sys.platform)
    from tss_fastsim import FastSim
    # Compare with the reference using the version that does not skip the display routines (the whole RAM is compared too; skipping the display routines changes display RAM)
    sim = FastSim(a.rom, a.bios, skip_display=False)
    got = run_all(sim)
    keys = box_keys(sim)
    ref_path = os.path.join(HERE, "fastsim_reference.json")
    if a.make_reference:
        with open(ref_path, "w") as f:
            json.dump({"version": REF_VERSION, "bios": bool(a.bios), "box_keys": keys, "cases": got},
                      f, indent=0, sort_keys=True)
        print("wrote", ref_path, len(got), "cases")
        return
    ok = True
    if os.path.exists(ref_path):
        ref = json.load(open(ref_path))
        if ref.get("bios") != bool(a.bios):
            print("NOTE: the reference was made", "with" if ref.get("bios") else "without", "--bios")
        if ref.get("version") != REF_VERSION:
            print('NOTE: fastsim_reference.json is in the old format (one hash per case); rebuild it with --make-reference')
        n_ok, bad, per_part = compare(ref["cases"], got)
        print(f"reference: {n_ok}/{len(ref['cases'])} match")
        if bad:
            print("  differing parts:", ", ".join(f"{p} {n}" for p, n in per_part.items() if n))
            for k in bad[:10]:
                print("  differs:", k)
            # the recorded values (items of the record of boxes etc.) differ from when the reference was made
            if ref.get("box_keys") is not None and ref["box_keys"] != keys:
                print("  NOTE: the recorded items changed (reference: " + ", ".join(ref["box_keys"]) +
                      " / now: " + ", ".join(keys) + "); if this is intended, rebuild with --make-reference")
        ok = not bad
    else:
        print("no fastsim_reference.json; skipped the reference check")
    if a.unicorn:
        from tss_sim import GameSim
        u = run_all(GameSim(a.rom, a.bios))
        n_ok, bad, per_part = compare(u, got)
        print(f"unicorn: {n_ok}/{len(got)} match")
        if bad:
            print("  differing parts:", ", ".join(f"{p} {n}" for p, n in per_part.items() if n))
        ok = ok and not bad
    # Version that skips the display routines (used by the agent): are the lookahead results (objects, player position, boxes) the same as without skipping?
    fast = FastSim(a.rom, a.bios, skip_display=True)
    r0, r1 = run_all(sim, raw=True), run_all(fast, raw=True)
    bad = [k for k in r0 if r0[k] != r1[k]]
    print(f"skip display: {len(r0) - len(bad)}/{len(r0)} same results")
    ok = ok and not bad
    # The way the agent passes inputs (integer sequence, integer): same results as passing functions?
    r2 = run_all(fast, raw=True, fast_inputs=True)
    bad = [k for k in r1 if r1[k] != r2[k]]
    print(f"fast inputs: {len(r1) - len(bad)}/{len(r1)} same results")
    ok = ok and not bad
    # Stopping at a hit (stop_on_hit): same as the run without stopping, up to the frame where life dropped?
    bad, stopped = [], 0
    fast.record_boxes = True
    for name, rec, inp in cases():
        pat = INPUTS[int(name.rsplit("#", 1)[1])]
        seq = [pat[i % len(pat)] for i in range(STOP_FRAMES)]
        full = fast.predict_run(rec.ram, rec.regs, STOP_FRAMES, p2_input=seq, p1_input=0)
        path, boxes = fast.last_player_path, fast.last_boxes
        out = fast.predict_run(rec.ram, rec.regs, STOP_FRAMES, p2_input=seq, p1_input=0, stop_on_hit=True)
        n = len(out)
        hit = [t for t in range(len(boxes)) if boxes[t]["life"] < rec.ram[0xD014]]
        want = hit[0] + 1 if hit else len(full)
        stopped += n < len(full)
        if n != want or out != full[:n] or fast.last_player_path != path[:n] or fast.last_boxes != boxes[:n]:
            bad.append(name)
    print(f"stop on hit: {len(r1) - len(bad)}/{len(r1)} same results ({stopped} stopped at a hit, {STOP_FRAMES} frames)")
    ok = ok and not bad
    # Evaluating candidates together inside C (score_plans; used by the agent): same results as tss_p2_agent.score_candidate?
    # Also checks running a shared start only once (share) with candidates that change direction (same first 6 frames)
    # Also checks shared starts found automatically (share = -1) with candidates that branch at various points
    jobs = []                                     # used by the check of the shared evaluation (check_shared)
    ok = ok and check_score(fast, jobs)
    # Lookahead continued from the state one frame ahead, and the shared evaluation of the candidates (2026-12-26)
    ok = check_next(fast) and ok
    if jobs:
        ok = check_shared(a.rom, a.bios, fast, jobs) and ok
    # whether the avoiding direction of plan controllers computed in C (avoid_pick) is the same as the Python code
    ok = ok and check_avoid(fast)
    # Are the results the same with and without the loop fast-forward, the table of pre-decoded instructions and the C reaper prediction? (2026-12-23, 2026-12-26)
    ok = check_hle(a.rom, a.bios, FastSim) and ok
    ok = check_dec(a.rom, a.bios, FastSim) and ok
    ok = check_death() and ok
    # Speed
    name, rec, inp = next(iter(cases()))
    for label, s_ in (("", fast), (" (without skipping the display)", sim)):
        s_.record_boxes = True
        n = 50
        t = time.perf_counter()
        for _ in range(n):
            s_.predict_run(rec.ram, rec.regs, FRAMES, p2_input=inp, p1_input=[0] * FRAMES)
        print(f"speed: {(time.perf_counter() - t) / n * 1000:.2f} ms per {FRAMES}-frame lookahead{label}")
    if getattr(fast.core, "dec", False):
        fast.core.dec = False
        t = time.perf_counter()
        for _ in range(n):
            fast.predict_run(rec.ram, rec.regs, FRAMES, p2_input=inp, p1_input=[0] * FRAMES)
        print(f"speed: {(time.perf_counter() - t) / n * 1000:.2f} ms per {FRAMES}-frame lookahead (without the pre-decoded table)")
    print("OK" if ok else "NG")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
