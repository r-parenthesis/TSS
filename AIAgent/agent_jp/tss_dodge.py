#!/usr/bin/env python3
"""
Twinkle Star Sprites  パーフェクトの手順の途中で攻撃をかわし、手順に戻る仕組み

1. 許容の表（オフライン、このファイルの build）
   手順ごとに、シミュレーターで次を調べる。
     - 手順の始まりから STEP フレームごとの時刻 a に、ある方向（DIRS）を k フレーム（DURS）押し続けて手順から離れる
       （その間は撃たない）。そのあと手順に戻る（コントローラーは、離れた分のフレームも数えたうえで続きから動く）。
     - それでもパーフェクトが取れ、被弾もしないか。
   取れる (方向, k) を、時刻 a ごとに perfect/tss_dodge_profiles.json に書く。
   誘導の途中・事前の撃ち込み・起爆の直前など、離れると失敗する時刻は、表で「どれもだめ」になる。

2. 実行（tss_perfect_play.PerfectPlayer が使う。--dodge）
   手順の実行中に危ない物体（死神・送られた攻撃・ボス関係）が近づいたら、すぐ手順をやめる代わりに:
     (1) --rom があれば、手順をそのまま続けた場合の 24 フレーム先までをゲームの処理で先読みし、
         当たらないなら続ける（そばを通るだけの攻撃で手順をやめない）。
     (2) 当たるなら、表で今の時刻に許される (方向, k) のうち、先読みで当たらないもの（--rom がないときは、危ない物体から
         いちばん離れるもの）を選んで k フレームかわし、そのあと手順に戻る。
     (3) どれもだめなら、これまでどおり手順をやめて普段の避け方に戻る。

使い方:
    python3 tss_dodge.py build --rom twinspri.zip --bios neogeo.zip [--keys 21/0@15,13/0] [--jobs 4]
        → perfect/tss_dodge_profiles.json（途中で止めても、できた分は残る。もう一度実行すると続きから）
    python3 tss_dodge.py show 21/0@15
    ライブラリの手順を足したり変えたりしたら、build をもう一度実行する（表のないキーだけ作る。作り直すなら --redo と --keys）
"""
import argparse
import copy
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PROFILE_PATH = os.path.join(HERE, "perfect", "tss_dodge_profiles.json")
STEP = 12                         # 何フレームごとの時刻で調べるか
UP, DOWN, LEFT, RIGHT = 1, 2, 4, 8
DIRS = (LEFT, RIGHT, UP, DOWN, UP | LEFT, UP | RIGHT)
DURS = (10, 20)                   # かわす長さ（フレーム）
DIR_NAME = {LEFT: "L", RIGHT: "R", UP: "U", DOWN: "D", UP | LEFT: "UL", UP | RIGHT: "UR",
            DOWN | LEFT: "DL", DOWN | RIGHT: "DR"}


def clone_controller(ctl):
    """コントローラーの写し（シミュレーターへの参照 sim はそのまま、ほかの状態は別にする）"""
    c = copy.copy(ctl)
    for k, v in vars(ctl).items():
        if k == "sim":
            continue
        if isinstance(v, (list, dict, set)):
            setattr(c, k, copy.deepcopy(v))
    return c


class DodgeInput:
    """a フレーム目（手順の始まりから）の局面から: dir を k フレーム押し（撃たない）、その後は手順のコントローラーに戻る"""

    def __init__(self, ctl, a, direction, k):
        self.ctl, self.a, self.dir, self.k = ctl, a, direction, k
        self.t = 0

    def __call__(self, _t):
        self.t += 1
        if self.t <= self.k:
            return self.dir
        self.ctl.frame = self.a + self.t - 1     # 離れていた分のフレームも進める（実行時と同じ）
        return self.ctl(self.a + self.t)


def usable_entry(plans):
    return next((e for e in plans if not e.get("star_at") and not e.get("hurt_at")), None)


def build_one(hsim, key, entry, base_speed, log=print):
    """1 つの手順の許容の表。戻り値 {"step", "t_end", "ok": {a: [[dir, k], ...]}} か、手順そのものが失敗なら None"""
    import tss_perfect_play as PP
    P, env = hsim.P, hsim.env
    sc, d, sp = PP.PerfectPlayer.parse_key(key, base_speed)
    base = hsim.base
    ram = env.start_script(base.ram, sc, d, px=entry["px"], py=max(0x5000, entry["py"]), speed=sp)
    regs = base.regs
    life0 = ram[0xD014]
    ctl = PP.make_controller(entry, hsim.sim, demo=False, robust=True)
    # 手順どおりに進めながら、STEP フレームごとの局面を残す
    snaps = []
    r, g, t = ram, regs, 0
    end_t = None
    while t < 900:
        n, c, st = P.Env.counts(r)
        if t > 0 and st != 0 and not P.Env.zako(r):
            end_t = t
            break
        snaps.append((t, r, g, clone_controller(ctl)))
        r, g = env.step(r, g, STEP, ctl)
        t += STEP
    if end_t is None:
        return None
    n, c, _ = P.Env.counts(r)
    if not (n > 0 and c + 1 == n) or r[0xD014] < life0:
        return None

    def trial(a, r_a, g_a, ctl_a, direction, k):
        inp = DodgeInput(clone_controller(ctl_a), a, direction, k)
        perfect, n_, c_, t_ = env.run_to_end(r_a, g_a, max_frames=900, chunk=3, p2_input=inp)
        hurt = bytes(hsim.sim.u.mem_read(0x10D014, 1))[0] < life0
        return perfect and not hurt

    ok = {}
    for a, r_a, g_a, ctl_a in snaps:
        good = []
        for direction in DIRS:
            for k in DURS:
                if trial(a, r_a, g_a, ctl_a, direction, k):
                    good.append([direction, k])
                else:
                    break                  # 短い方でだめなら、長い方も調べない
        ok[str(a)] = good
    return {"step": STEP, "t_end": end_t, "ok": ok}


def cmd_build(a):
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    lib = PP.load_library(a.lib)
    keys = a.keys.split(",") if a.keys else list(lib["plans"])
    if a.jobs > 1 and not a.worker:
        return _build_parallel(a, keys)
    prof = {}
    if os.path.exists(a.out):
        prof = json.load(open(a.out))
    hsim = Sim(a.rom, a.bios, [a.base])
    t0 = time.time()
    todo = [k for k in keys if (k not in prof or a.redo) and k in lib["plans"]]
    for i, key in enumerate(todo):
        entry = usable_entry(lib["plans"][key])
        if entry is None:
            continue
        t1 = time.time()
        res = build_one(hsim, key, entry, lib["speed"])
        if res is None:
            prof[key] = {"step": STEP, "t_end": None, "ok": {}, "base_fail": True}
            print(f"[{i + 1}/{len(todo)}] {key}: 手順そのものがシミュレーターで失敗（表なし）", flush=True)
        else:
            res["entry_note"] = entry.get("note", "")[:60]
            prof[key] = res
            free = sum(1 for v in res["ok"].values() if v)
            print(f"[{i + 1}/{len(todo)}] {key}: 時刻 {len(res['ok'])} 個のうち、かわせる時刻 {free} 個"
                  f"（{time.time() - t1:.0f} 秒）", flush=True)
        tmp = a.out + ".tmp"
        json.dump(prof, open(tmp, "w"))
        os.replace(tmp, a.out)
    print(f"完了: {len(todo)} 個（{time.time() - t0:.0f} 秒）→ {a.out}")


def _build_parallel(a, keys):
    """--jobs N: キーを N 個に分けて別々のプロセスで作り、最後にまとめる"""
    import subprocess
    prof = json.load(open(a.out)) if os.path.exists(a.out) else {}
    todo = [k for k in keys if k not in prof or a.redo]
    parts = [todo[i::a.jobs] for i in range(a.jobs)]
    procs = []
    for i, part in enumerate(parts):
        if not part:
            continue
        out_i = f"{a.out}.part{i}"
        cmd = [sys.executable, os.path.abspath(__file__), "build", "--rom", a.rom, "--lib", a.lib, "--base", a.base,
               "--out", out_i, "--keys", ",".join(part), "--worker"] + (["--bios", a.bios] if a.bios else []) + \
              (["--redo"] if a.redo else [])
        procs.append((out_i, subprocess.Popen(cmd, stdout=open(out_i + ".log", "w"), stderr=subprocess.STDOUT)))
    for out_i, p in procs:
        p.wait()
        if os.path.exists(out_i):
            prof.update(json.load(open(out_i)))
    json.dump(prof, open(a.out, "w"))
    print(f"完了: {len(prof)} 個 → {a.out}（各プロセスの記録は {a.out}.part*.log）")


def cmd_show(a):
    prof = json.load(open(a.out))
    for key in a.keys:
        p = prof.get(key)
        if p is None:
            print(key, ": 表がありません"); continue
        if p.get("base_fail"):
            print(key, ": 手順そのものがシミュレーターで失敗"); continue
        print(f"{key}: 編隊が終わるのは {p['t_end']} F")
        for t_, good in sorted(p["ok"].items(), key=lambda x: int(x[0])):
            s = " ".join(f"{DIR_NAME[d]}{k}" for d, k in good) or "（どれもだめ）"
            print(f"  {int(t_):4d} F: {s}")


def summarize(prof):
    tot = free = 0
    for p in prof.values():
        for v in p.get("ok", {}).values():
            tot += 1
            free += bool(v)
    return tot, free


# ---------------------------------------------------------------------------------------------
# 実行時（tss_perfect_play.PerfectPlayer から使う）

def alt_key(key, entry):
    """キー key の手順のうち、表の主な手順（usable_entry）以外の手順の表を置く名前（tss_plan_faster.py が足した手順など）。
    手順の note の先頭 60 文字で区別する"""
    return f"{key}|{entry.get('note', '')[:60]}"


class DodgeTable:
    def __init__(self, path=PROFILE_PATH):
        self.prof = json.load(open(path)) if path and os.path.exists(path) else {}

    def allowed(self, key, t, entry=None):
        """手順 key の t フレーム目から始めてよい (方向, k) の一覧。前後の調べた時刻の両方で許されるものだけ。
        entry: 今使っている手順。表を作ったときの手順と違えば（ライブラリを更新した後など）、表は使わない"""
        p = self.prof.get(alt_key(key, entry)) if entry is not None else None
        if p is None:
            p = self.prof.get(key)
            if p and entry is not None and p.get("entry_note") is not None and p["entry_note"] != entry.get("note", "")[:60]:
                return []
        if not p or not p.get("ok"):
            return []
        step = p.get("step", STEP)
        a0 = (t // step) * step
        a1 = a0 + step
        g0 = p["ok"].get(str(a0))
        if g0 is None:
            return []
        g1 = p["ok"].get(str(a1))
        s0 = {tuple(x) for x in g0}
        if g1 is not None:
            s0 &= {tuple(x) for x in g1}
        return sorted(s0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--rom", required=True)
    b.add_argument("--bios", default=None)
    b.add_argument("--lib", default=os.path.join(HERE, "perfect", "tss_perfect_lib.json"))
    b.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"))
    b.add_argument("--out", default=PROFILE_PATH)
    b.add_argument("--keys", default=None)
    b.add_argument("--jobs", type=int, default=1)
    b.add_argument("--redo", action="store_true")
    b.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    s = sub.add_parser("show")
    s.add_argument("keys", nargs="+")
    s.add_argument("--out", default=PROFILE_PATH)
    a = ap.parse_args()
    {"build": cmd_build, "show": cmd_show}[a.cmd](a)


if __name__ == "__main__":
    main()
