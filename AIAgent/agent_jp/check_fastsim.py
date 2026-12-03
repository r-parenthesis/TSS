#!/usr/bin/env python3
"""
tss_fastsim（C の拡張モジュール）が正しく動くかを確かめる。

    python check_fastsim.py --rom twinspri.zip --bios neogeo.zip

perfect/char_bases/*.tssrec の局面から、いくつかの入力で 24 フレーム先読みし、その結果
（物体・自機の位置・当たり判定の箱・先読み後の RAM とレジスタ）を、Linux 版で求めた結果
（fastsim_reference.json のハッシュ値）と比べる。最後に速さも測る。

--make-reference: 正解のファイル（fastsim_reference.json）を作り直す（開発用）。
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


def digest(sim, out) -> str:
    r = sim.core.get_regs() if hasattr(sim, "core") else None
    if r is None:                       # unicorn
        from tss_perfect import regs_of
        r = regs_of(sim.u)
    r = list(r)
    r[16] &= ~2                         # V フラグは unicorn と違うことがある（tss_fastsim.py の説明）
    h = hashlib.sha256()
    h.update(repr(out).encode())
    h.update(repr(sim.last_player_path).encode())
    h.update(repr(sim.last_boxes).encode())
    h.update(bytes(sim.u.mem_read(0x100000, 0x10000)))
    h.update(repr(r).encode())
    return h.hexdigest()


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


def run_all(sim, raw=False):
    """各場合の結果のハッシュ値。raw: ハッシュ値ではなく (物体の一覧, 自機の位置, 箱) をそのまま返す"""
    sim.record_boxes = True
    res = {}
    for name, rec, inp in cases():
        out = sim.predict_run(rec.ram, rec.regs, FRAMES, p2_input=lambda t, inp=inp: inp[t - 1],
                              p1_input=lambda t: 0)
        res[name] = (out, sim.last_player_path, sim.last_boxes) if raw else digest(sim, out)
    return res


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
    # 正解のファイルと比べるのは、表示の処理を飛ばさない版（RAM 全体も比べるため。表示の処理を飛ばすと、表示用の RAM は違う）
    sim = FastSim(a.rom, a.bios, skip_display=False)
    got = run_all(sim)
    ref_path = os.path.join(HERE, "fastsim_reference.json")
    if a.make_reference:
        with open(ref_path, "w") as f:
            json.dump({"bios": bool(a.bios), "cases": got}, f, indent=0, sort_keys=True)
        print("wrote", ref_path, len(got), "cases")
        return
    ok = True
    if os.path.exists(ref_path):
        ref = json.load(open(ref_path))
        if ref.get("bios") != bool(a.bios):
            print("NOTE: the reference was made", "with" if ref.get("bios") else "without", "--bios")
        bad = [k for k, v in ref["cases"].items() if got.get(k) != v]
        print(f"reference: {len(ref['cases']) - len(bad)}/{len(ref['cases'])} match")
        for k in bad[:10]:
            print("  differs:", k)
        ok = not bad
    else:
        print("no fastsim_reference.json; skipped the reference check")
    if a.unicorn:
        from tss_sim import GameSim
        u = run_all(GameSim(a.rom, a.bios))
        bad = [k for k in got if got[k] != u[k]]
        print(f"unicorn: {len(got) - len(bad)}/{len(got)} match")
        ok = ok and not bad
    # 表示の処理を飛ばす版（エージェントが使う）: 先読みの結果（物体・自機の位置・箱）が飛ばさない版と同じか
    fast = FastSim(a.rom, a.bios, skip_display=True)
    r0, r1 = run_all(sim, raw=True), run_all(fast, raw=True)
    bad = [k for k in r0 if r0[k] != r1[k]]
    print(f"skip display: {len(r0) - len(bad)}/{len(r0)} same results")
    ok = ok and not bad
    # 速さ
    name, rec, inp = next(iter(cases()))
    for label, s_ in (("", fast), (" (without skipping the display)", sim)):
        s_.record_boxes = True
        n = 50
        t = time.perf_counter()
        for _ in range(n):
            s_.predict_run(rec.ram, rec.regs, FRAMES, p2_input=inp, p1_input=[0] * FRAMES)
        print(f"speed: {(time.perf_counter() - t) / n * 1000:.2f} ms per {FRAMES}-frame lookahead{label}")
    print("OK" if ok else "NG")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
