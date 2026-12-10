#!/usr/bin/env python3
"""
Twinkle Star Sprites  手順の各ショットの撃ち込み先（どのザコに当たるか・当たる前の体力）を調べる

手順をシミュレーターで実行し、自機のショットが当たってザコの体力が減った（泡が割れた・倒れた）ときに、
そのショットを撃ったフレームと、当たったザコ（出た順の番号）・当たる前の体力・泡の有無を記録する。
ライブラリの手順に "shot_targets": [[撃ったフレーム, ザコの番号, 当たる前の体力, 当たる前に泡があったか], ...] として入れる。

実行時（tss_perfect_play.PerfectPlayer）は、手順がショットを撃とうとしたとき、そのショットの撃ち込み先のザコの今の体力が
「手順で当たる前の体力 - 1」以下（= 撃ったあとの目標の体力にもうなっている）なら撃たない。
ステージ 1 の序盤などで、体力が減った状態で出てくる編隊ザコに対応するため。

ザコの出る順（同じころに出るザコの番号）は、キャラクターで変わることがある。キャラクター 3 の始めの状態で調べた
shot_targets のままでは、ほかのキャラクターで別のザコの体力と比べてしまい、撃つべきショットを止めることがある。
chars は、キャラクターごとの始めの状態（perfect/char_bases/base_c<番号>.tssrec）で撃ち込み先を調べ、キャラクター 3 で
同じように調べた結果と違う手順にだけ "shot_targets_by_char": {"<キャラクター>": [...]} を入れる（実行時はこちらが優先）。

使い方:
    python3 tss_shot_targets.py build --rom twinspri.zip --bios neogeo.zip [--jobs 4] [--keys ...] [--redo]
    python3 tss_shot_targets.py chars --rom twinspri.zip --bios neogeo.zip [--jobs 4] [--chars 1,2,4]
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
    """手順を 1 フレームずつ進め、ショットの撃ち込み先を記録する。戻り値 (パーフェクトか, [[f, k, hp, bubble], ...])"""
    import tss_perfect as P
    fires = []

    def inp(_t, _c=ctl):
        b = _c(_t)
        if b & 16:
            fires.append(t_now[0])
        return b
    t_now = [0]
    r, g = ram, regs
    order = []                   # ザコの枠（出た順）
    zprev, sprev = {}, {}
    born = {}                    # ショットの枠 -> 撃ったフレーム（ショットが出たフレーム）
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
                nhit = max(0, hp - now[2]) + (1 if (bub == 1 and now[3] != 1) else 0)   # 泡は 1 → 2（割れ始め）で当たり
            for j in range(nhit):
                if not gone:
                    # 至近で撃つと、ショットは出たフレームのうちに当たって消える（ショットの枠に現れない）
                    near = [f for f in fires if t - 1 <= f <= t]
                    if near and zi in order:
                        out.append([near[-1], order.index(zi), hp - j, int(bub == 1 and j == 0)])
                        fires.remove(near[-1])
                    break
                # 消えたショットのうち、ザコにいちばん近いもの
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
    """同じザコへの（泡を割る以外の）ショットは、撃った順に体力が高い順になるよう並べ直す
    （近い時刻に 2 発が当たると、どちらがどちらか取り違えることがあるため）"""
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
        print(f"完了: {sum(len(v) for v in res.values())} 手順の撃ち込み先 → {a.lib}")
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
        print(f"[{ki + 1}/{len(keys)}] {key}: {len(res[key])} 手順", flush=True)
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


CHARS = (1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12)    # キャラクター 3 以外（キャラクター 0 は 10 と同じ: PerfectPlayer.CHAR_ALIAS）


def _entries(lib):
    """撃ち込み先を持つ手順の一覧 [(場所, キー, K（オーブ入りの手順の印の数。ふつうの手順は None）, 番号, 手順)]"""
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
        print(f"キャラクター {c}: 撃ち込み先がキャラクター 3 と違う手順 {n} 個")
    print(f"完了: {n_set} 個 → {a.lib}")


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
    c = sub.add_parser("chars", help="キャラクターごとの撃ち込み先（キャラクター 3 と違う分だけ）を入れる")
    c.add_argument("--rom", required=True)
    c.add_argument("--bios", required=True)
    c.add_argument("--lib", default=LIB_PATH)
    c.add_argument("--chars", default=None, help="このキャラクターの分だけ（既定: 3 以外の全員）")
    c.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args()
    cmd_chars(a) if a.cmd == "chars" else cmd_build(a)


if __name__ == "__main__":
    main()
