#!/usr/bin/env python3
"""
tss_fastsim（C の拡張モジュール）が正しく動くかを確かめる。

    python check_fastsim.py --rom twinspri.zip --bios neogeo.zip

perfect/char_bases/*.tssrec の局面から、いくつかの入力で 24 フレーム先読みし、その結果を、Linux 版で求めた結果
（fastsim_reference.json のハッシュ値）と比べる。結果は 5 つの部分（物体の一覧・自機の位置・当たり判定の箱などの記録・
先読み後の RAM・レジスタ）ごとに比べ、違ったときはどの部分が違うかを示す。
また、表示の処理を飛ばす版（エージェントが使う）が飛ばさない版と同じ結果になるか、エージェントと同じ入力の渡し方
（整数の並び・整数・被弾で止める）が関数で渡した場合と同じ結果になるか、候補をまとめて C で評価した結果（score_plans）が
tss_p2_agent.score_candidate と同じになるか（共通の始まりを 1 回だけ進める share、自動で使う share = -1 も）、
手順の操作のよける向きを C で計算した結果（avoid_pick）が Python の計算と同じになるか、小さいループの早送り（hle）・命令を先に
解読した表（dec）・死神の予測の C 版を使う場合と使わない場合で結果が同じかも確かめる。最後に速さも測る。

--make-reference: 正解のファイル（fastsim_reference.json）を作り直す（開発用。記録する値を変えたときなど）。
--unicorn: tss_sim.py（unicorn）の結果とも比べる（unicorn が入っていれば）。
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
STOP_FRAMES = 120   # 被弾で止める確かめは長めに先読みする（24 フレームでは被弾しない）
REF_VERSION = 2
PARTS = ("objects", "path", "boxes", "ram", "regs")   # 結果の部分（この順にハッシュ値を求めて比べる）


def _h(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:32]


def digest(sim, out) -> dict:
    """結果の部分ごとのハッシュ値 {部分: ハッシュ値}"""
    r = sim.core.get_regs() if hasattr(sim, "core") else None
    if r is None:                       # unicorn
        from tss_perfect import regs_of
        r = regs_of(sim.u)
    r = list(r)
    r[16] &= ~2                         # V フラグは unicorn と違うことがある（tss_fastsim.py の説明）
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
    """確認に使うファイルがそろっているか。足りなければ、その説明を返す"""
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
    """各場合の結果の部分ごとのハッシュ値。raw: ハッシュ値ではなく (物体の一覧, 自機の位置, 箱) をそのまま返す。
    fast_inputs: エージェントと同じく、入力を整数の並び（2P）と整数（1P）で渡す"""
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
    """正解と比べる。(一致した数, 違った場合の名前の一覧, 部分ごとの違った数) を返す"""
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
    auto = hasattr(sim.core, "avoid_pick")        # share = -1（共通の始まりを自動で使う）がある版（2026-12-09 から）
    sim.record_boxes = True
    for name, rec, inp in cases():
        k = 6
        plans = [list(inp)] + [[inp[0]] * k + [x | (inp[t] & 16) for t, x in zip(range(k, FRAMES), [b] * FRAMES)]
                               for b in (0, 1, 2, 4, 8)]
        if auto:
            # 分かれる位置がいろいろな候補（share = -1 で、いくつもの深さの状態を取っておいて続ける場合）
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
    """候補の評価を 3 つのプロセスで分担した結果（tss_score_pool。エージェントの --workers）が、1 つのプロセスでの結果と同じか。
    jobs: check_score で評価した候補と、その結果"""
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
    """1 フレーム先の局面（RAM とレジスタ）を作り、そこから続けて先読みした結果が、まとめて先読みした結果と同じか。
    エージェントの先回り（tss_p2_agent.Ahead）が、作った次の局面で考えられることの確かめ"""
    bad = n = 0

    def end():                          # 先読みの終わりの RAM とレジスタ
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
    """小さいループの、何も起きない回を C でまとめて進める処理（fastsim_src/fs_hle.c）: 使わない場合と、先読みの結果・RAM・
    レジスタ・命令数の目安がすべて同じか"""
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
    """命令を先に解読した表から実行する処理（fastsim_src/fs_dec.c）: 使わない場合と、先読みの結果・RAM・レジスタ・クロック数・
    異常の回数がすべて同じか。RAM・レジスタ・PC をでたらめに変えた局面（番地の誤り・命令数の上限に届く場合を含む）でも比べる"""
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
    """死神の動きの予測を C で計算した結果（death_arrival・death_escape）が、Python の計算と同じか（でたらめな位置・速さ）"""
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
    """手順の操作のよける向き: C で計算した結果（Core.avoid_pick）が、Python の計算（tss_perfect.PlanController._move_bits の
    avoid の部分・tss_perfect_play.EvadeController）と同じか。手順の始めの局面から数十フレーム進めた局面（編隊ザコが出ている）で、
    自機の位置と目標をいろいろに変えて比べる"""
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
    # 正解と比べるのは、表示の処理を飛ばさない版（RAM 全体も比べるため。表示の処理を飛ばすと、表示用の RAM は違う）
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
            # 記録する値（箱などの記録の項目）が正解を作ったときと違う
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
    # 表示の処理を飛ばす版（エージェントが使う）: 先読みの結果（物体・自機の位置・箱）が飛ばさない版と同じか
    fast = FastSim(a.rom, a.bios, skip_display=True)
    r0, r1 = run_all(sim, raw=True), run_all(fast, raw=True)
    bad = [k for k in r0 if r0[k] != r1[k]]
    print(f"skip display: {len(r0) - len(bad)}/{len(r0)} same results")
    ok = ok and not bad
    # エージェントと同じ入力の渡し方（整数の並び・整数）: 関数で渡した場合と同じ結果か
    r2 = run_all(fast, raw=True, fast_inputs=True)
    bad = [k for k in r1 if r1[k] != r2[k]]
    print(f"fast inputs: {len(r1) - len(bad)}/{len(r1)} same results")
    ok = ok and not bad
    # 被弾で止める（stop_on_hit）: 止めない場合の、体力が減ったフレームまでと同じか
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
    # 候補をまとめて C の中で評価する（score_plans。エージェントが使う）: tss_p2_agent.score_candidate と同じ結果か。
    # 途中で向きを変える候補（最初の 6 フレームが同じ）で、始まりを 1 回だけ進める方式（share）も確かめる。
    # 分かれる位置がいろいろな候補で、共通の始まりを自動で使う方式（share = -1）も確かめる
    jobs = []                                     # 分担の確かめ（check_shared）で使う
    ok = ok and check_score(fast, jobs)
    # 1 フレーム先の局面から続けた先読みと、候補の評価の分担（2026-12-26）
    ok = check_next(fast) and ok
    if jobs:
        ok = check_shared(a.rom, a.bios, fast, jobs) and ok
    # 手順の操作のよける向きを C で計算した結果（avoid_pick）が、Python の計算と同じか
    ok = ok and check_avoid(fast)
    # 小さいループの早送り・命令を先に解読した表・死神の予測の C 版が、使わない場合と同じ結果か（2026-12-23・2026-12-26）
    ok = check_hle(a.rom, a.bios, FastSim) and ok
    ok = check_dec(a.rom, a.bios, FastSim) and ok
    ok = check_death() and ok
    # 速さ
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
