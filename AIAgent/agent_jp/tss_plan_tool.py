#!/usr/bin/env python3
"""
Twinkle Star Sprites  編隊のパーフェクトの手順をオフラインで探し、エージェントのライブラリに加える道具

Windows のコマンドプロンプトでも動く（Python 3.10 以上。先読みの高速版 _tss_fastsim の .pyd を同じフォルダに置くと速い）。

使い方（python の代わりに plan_tool.bat でもよい）:

  1. テストプレイの記録から、エージェント（2P）がパーフェクトを取れなかった編隊を一覧にする
       python tss_plan_tool.py failures rec\\20261202_205102.tssrec -o failures.txt
     failures.txt の 1 行は「キャラクター番号 キー」（例: 3 25/1@12）。手で書いてもよい

  2. 手順を探す（シミュレーターで探す・人のプレイの記録から作る。見つかった手順は、そのキャラクターの始めの状態で確かめる）
       python tss_plan_tool.py search --rom twinspri.zip --bios neogeo.zip --from failures.txt --records rec\\*.tssrec -o found.json
       python tss_plan_tool.py search --rom twinspri.zip --bios neogeo.zip --char 3 --keys 25/1@12,6/1@15 -o found.json
     --method sim / human / both（既定 both）。--jobs で並べて探す（CPU のコア数 - 1 くらい）

  3. 見つかった手順をライブラリに加える（加える前にライブラリのバックアップを perfect\\backup に取る）
       python tss_plan_tool.py add found.json --rom twinspri.zip --bios neogeo.zip --first
     --first: そのキャラクターでは、今ある手順より先に新しい手順を使う（省略すると、今ある手順が使えないときだけ使う）
     加えた編隊の自機の通り道（tss_plan_paths.json。死神の予測に使う）も作り直す。
     かわしてよい時刻の表（tss_dodge_profiles.json）は 1 つのキーにつき 1 つの手順の分しか持てないので作り直さない
     （新しい手順では手順の途中のかわしは使わず、危ないときは手順をやめて回避に移る）

  4. キャラクターごとの、手順のある編隊の数
       python tss_plan_tool.py status [--char 3]

キー: 「台本/向き」（速さ 9）または「台本/向き@速さ」。台本 0〜39、向き 0 / 1、速さ 8〜20。
新しい手順は、探したキャラクターだけが使う（"for_chars"）。キャラクター 0（ロードラン）は 10（ダークラン）の手順を使う。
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
CHAR_ALIAS = {0: 10}               # tss_perfect_play.PerfectPlayer.CHAR_ALIAS と同じ
CHAR_SHIFTS = 3                    # キャラクターの確認: 開始をずらした最初の 3 通り（tss_char_check と同じ）で数える
CHAR_MIN_OK = 2                    # そのうち、これ以上成功した手順だけを採る（tss_perfect_play.PerfectPlayer.CHAR_MIN_OK）
MAX_WINDOWS = 12                   # シミュレーターの探索で、待つ位置ごとに試す起爆の候補の数


def load_lib(path=LIB_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def expand(paths):
    """Windows のコマンドプロンプトは * を展開しないので、ここで展開する"""
    out = []
    for p in paths:
        g = sorted(glob.glob(p))
        out += g if g else [p]
    return out


def base_path(ch):
    c = CHAR_ALIAS.get(ch, ch)
    p = os.path.join(BASE_DIR, f"base_c{c}.tssrec")
    if not os.path.exists(p):
        raise SystemExit(f"キャラクター {ch} の始めの状態がありません: {p}")
    return p


def parse_key(key, base_speed):
    import tss_perfect_play as PP
    return PP.PerfectPlayer.parse_key(key, base_speed)


def key_of(sc, d, sp, base_speed):
    return f"{sc}/{d}" + ("" if sp == base_speed else f"@{sp}")


def usable_plan(lib, ch, key):
    """そのキャラクターで、今のライブラリに使える手順があるか（エージェントと同じ判断）"""
    import tss_perfect_play as PP
    pp = PP.PerfectPlayer(lib, log=lambda *a: None)
    pp.agent_char = ch
    sc, d, sp = parse_key(key, lib["speed"])
    k, e = pp.lookup(sc, d, sp)
    return e is not None


# ---------------------------------------------------------------------------------------------
# failures: 記録から、2P（エージェント）がパーフェクトを取れなかった編隊

def chars_by_frame(path, side):
    """記録の中のキャラクター番号の変わり目 [(フレーム, キャラクター)]"""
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
    print(f"{'記録':20s} {'フレーム':>7s} キャラ キー         結果")
    for path, ref, ch, key in rows:
        if ch is None or ref["sc"] >= 40:
            continue
        has = usable_plan(lib, ch, key)
        res = "パーフェクト" if ref["perfect"] else ("被弾" if ref.get("hurt") else f"失敗（{ref['c']}/{ref['n'] - 1} が連鎖）")
        print(f"{os.path.basename(path)[:20]:20s} {ref['start']:7d} {ch:5d}  {key:12s} {res}{'' if has else '（手順なし）'}")
        if not ref["perfect"]:
            bad.setdefault((ch, key), 0)
            bad[(ch, key)] += 1
    print(f"\n編隊 {len(rows)}、パーフェクトでなかった {sum(bad.values())}（キャラクターとキーの組 {len(bad)}）")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write("# キャラクター番号 キー   （tss_plan_tool.py failures で作った一覧。# から後は無視）\n")
            for (ch, key), n in sorted(bad.items()):
                f.write(f"{ch} {key}   # {n} 回\n")
        print(f"-> {a.out}")


# ---------------------------------------------------------------------------------------------
# search: 手順を探す（並べて動かす作業者のプロセスで実行する）

_SIMS = {}


def _sim(rom, bios, ch):
    """キャラクターごとのシミュレーター（tss_human_ref.Sim。始めの状態はそのキャラクターの base_c<番号>.tssrec）"""
    if ch not in _SIMS:
        import tss_human_ref as H
        _SIMS[ch] = H.Sim(rom, bios, [base_path(ch)])
    return _SIMS[ch]


def _verify(S, sc, d, sp, e):
    """開始を少しずつずらした 6 通りで試す。(6 通りの成功数, 最初の 3 通りの成功数, パーフェクトになったフレーム)"""
    import tss_human_ref as H
    n_ok, n3, at = 0, 0, None
    for i, (dx, dy) in enumerate(H.PERTURB):
        ok, c, n, t = S.run(sc, d, sp, e, dx, dy)
        n_ok += ok
        if i < CHAR_SHIFTS:
            n3 += ok
        if i == 0:
            if not ok:
                return 0, 0, None            # ずらさない開始で失敗する手順は使わない
            at = t
    return n_ok, n3, at


def _search_sim(S, sc, d, sp, log):
    """シミュレーターだけで探す（tss_perfect.find_windows で起爆の候補を探し、realize_planned でショットの並びにする）"""
    P, env = S.P, S.env
    found = []
    for hx in P.HOLD_XS:
        ram = env.start_script(S.base.ram, sc, d, px=hx, py=0x5800, speed=sp)
        try:
            wins, mon0 = P.find_windows(env, ram, S.base.regs)
        except Exception as ex:
            log(f"    待つ位置 {hx:#06x}: 候補を探せなかった（{ex}）")
            continue
        order = sorted(mon0.seen, key=lambda s_: mon0.seen[s_])
        wins = sorted(wins, key=lambda w: (len(w[2]), abs(w[0] - 150)))[:MAX_WINDOWS]
        log(f"    待つ位置 {hx:#06x}: 起爆の候補 {len(wins)}")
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
                 "note": f"シミュレーターの探索（sim）: {k + 1} 匹目を {t} F ごろに倒して起爆、下準備 {len(preps)}、撃つ {sum(1 for x in plan['actions'] if x[3])} 発",
                 "source": "sim"}
            found.append(e)
            break                             # 待つ位置ごとに 1 つ
    return found


def _search_human(S, refs, sc, d, sp, log):
    """人のプレイの記録から作る（tss_human_ref.replay と同じ: なぞる → だめなら人の取り方を手がかりに探索）"""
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
            log(f"    人の記録 {os.path.basename(ref['file'])} F{ref['start']}: 手順にできなかった")
            continue
        e, src, shift = best
        e = dict(e)
        e.update({"note": f"人のプレイから（{src}）: " + H.describe(ref), "source": src,
                  "human": {"file": os.path.basename(ref["file"]), "start": ref["start"], "side": ref["side"], "shift": shift}})
        out.append(e)
    return out


def search_task(args):
    """1 つの（キャラクター, キー）を探す。作業者のプロセスで動く。戻り値 (ch, key, [手順], ログの行)"""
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
                m["note"] = "左右反転: " + e["note"]
                cands.append(m)
    if "sim" in methods:
        cands += _search_sim(S, sc, d, sp, log)
    good = []
    for e in cands:
        n6, n3, at = _verify(S, sc, d, sp, e)
        log(f"    確かめ: {e['note'][:50]}… → ずらした開始 {n6}/6、キャラクター {ch} の確認 {n3}/{CHAR_SHIFTS}")
        if n3 < CHAR_MIN_OK:
            continue
        e = dict(e)
        e.update({"robust": f"{n6}/6", "chars": {str(CHAR_ALIAS.get(ch, ch)): n3}, "for_chars": [CHAR_ALIAS.get(ch, ch)],
                  "found": datetime.date.today().isoformat()})
        if at:
            e["perfect_at"] = at
        good.append(e)
    good.sort(key=lambda e: (-e["chars"][str(CHAR_ALIAS.get(ch, ch))], -int(e["robust"].split("/")[0])))
    lines.append(f"  -> {len(good)} 個の手順（{time.time() - t0:.0f} 秒）")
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
            raise SystemExit("--keys には --char（キャラクター番号）も指定してください")
        targets += [(a.char, k.strip()) for k in a.keys.split(",") if k.strip()]
    if a.char is not None and a.from_file:
        targets = [t for t in targets if t[0] == a.char]
    seen, out = set(), []
    for t in targets:
        parse_key(t[1], base_speed)          # 書き方の確認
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
        raise SystemExit("探す編隊がありません（--from か --char と --keys を指定）")
    methods = ("sim", "human") if a.method == "both" else (a.method,)
    refs_by_key = {}
    if "human" in methods:
        recs = expand(a.records or [])
        if not recs:
            print("人のプレイの記録（--records）がないので、シミュレーターの探索だけを行います")
            methods = tuple(m for m in methods if m != "human")
        for p in recs:
            for ref in H.scan_file(p, lib["script_ptrs"], sides=(1, 2)):
                if ref["perfect"] and not ref.get("contaminated"):
                    refs_by_key.setdefault(key_of(ref["sc"], ref["d"], ref["speed"], bs), []).append(ref)
        if recs:
            print(f"人のプレイの記録: {len(recs)} ファイル、パーフェクトだった編隊 {sum(len(v) for v in refs_by_key.values())}")
    if not methods:
        raise SystemExit("探し方がありません")
    tasks = []
    for ch, key in targets:
        sc, d, sp = parse_key(key, bs)
        refs = refs_by_key.get(key, [])[:a.max_refs]
        mirror = refs_by_key.get(key_of(sc, 1 - d, sp, bs), [])[:a.max_refs] if a.mirror else []
        tasks.append((os.path.abspath(a.rom), os.path.abspath(a.bios) if a.bios else None, ch, key, bs, methods, refs, mirror))
    print(f"探す編隊: {len(tasks)}（探し方: {'・'.join(methods)}、並べる数 {a.jobs}）", flush=True)
    found = json.load(open(a.out, encoding="utf-8")) if (a.out and os.path.exists(a.out) and a.append) else {}
    t0 = time.time()

    def done(res):
        ch, key, good, lines = res
        print(f"[キャラクター {ch}] {key}", flush=True)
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
        # Windows と同じ起動のしかた（spawn）にそろえる
        with ProcessPoolExecutor(max_workers=a.jobs, initializer=_init_worker, initargs=(HERE,),
                                 mp_context=mp.get_context("spawn")) as ex:
            futs = [ex.submit(search_task, t) for t in tasks]
            for fu in as_completed(futs):
                done(fu.result())
    else:
        for t in tasks:
            done(search_task(t))
    n = sum(len(v) for v in found.values())
    print(f"\n完了: {n} 個の手順 / {len(found)} キー（{time.time() - t0:.0f} 秒）" + (f" -> {a.out}" if a.out else ""))
    if n and a.out:
        print(f"ライブラリに加えるには: python tss_plan_tool.py add {a.out} --rom {a.rom}" + (f" --bios {a.bios}" if a.bios else "")
              + " [--first]")


# ---------------------------------------------------------------------------------------------
# add: ライブラリに加える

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
    print(f"バックアップ: {bak}")
    changed = []
    for key, es in found.items():
        cur = lib["plans"].setdefault(key, [])
        new = [e for e in es if not any(_same(e, x) for x in cur)]
        if not new:
            continue
        lib["plans"][key] = (new + cur) if a.first else (cur + new)
        changed.append(key)
        print(f"{key}: {len(new)} 個を{'先頭' if a.first else '最後'}に加えた（キャラクター {sorted({c for e in new for c in e.get('for_chars', [])})}）")
    if not changed:
        print("加える手順はありませんでした（すでにライブラリにある）")
        return
    with open(a.lib, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False, indent=0)
    print(f"-> {a.lib}（{len(changed)} キー）")
    if a.rom:
        keys = ",".join(changed)
        cmd = [sys.executable, os.path.join(HERE, "tss_plan_paths.py"), "build", "--rom", a.rom, "--keys", keys, "--redo",
               "--lib", a.lib]
        if a.bios:
            cmd += ["--bios", a.bios]
        print("自機の通り道（tss_plan_paths.json）を作り直しています…", flush=True)
        subprocess.run(cmd, check=False)
    else:
        print("注意: --rom がないので、自機の通り道（tss_plan_paths.json）は作り直していません")
    print(f"元に戻すには、{bak} を {a.lib} に上書きしてください")


# ---------------------------------------------------------------------------------------------
# status: キャラクターごとの、手順のある編隊の数

def cmd_status(a):
    import tss_perfect_play as PP
    lib = load_lib(a.lib)
    speeds = list(range(8, 21))
    chars = [a.char] if a.char is not None else list(range(0, 13))
    pp = PP.PerfectPlayer(lib, log=lambda *x: None)
    total = 32 * 2                                  # 台本 0〜31（通常）と泡の特殊編隊 32〜35（36〜39 は同じ台本）を数える
    print("キャラ  " + " ".join(f"速{s:2d}" for s in speeds) + "   （手順のある台本・向きの数 / " + str(36 * 2) + "）")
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
        print(f"\nキャラクター {a.char} で手順のない編隊 {len(miss)}:")
        print(",".join(miss))
        if a.out:
            with open(a.out, "w", encoding="utf-8") as f:
                for k in miss:
                    f.write(f"{a.char} {k}\n")
            print(f"-> {a.out}（search --from で使える）")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lib", default=LIB_PATH, help="手順のライブラリ（既定 perfect/tss_perfect_lib.json）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("failures", help="記録から、パーフェクトを取れなかった編隊を一覧にする")
    f.add_argument("records", nargs="+", help="*.tssrec（エージェントのテストプレイの記録）")
    f.add_argument("--side", type=int, default=2, help="調べる側（既定 2 = エージェント）")
    f.add_argument("-o", "--out", default=None, help="一覧を書くファイル（search --from で使う）")
    s = sub.add_parser("search", help="手順を探す")
    s.add_argument("--rom", required=True, help="twinspri.zip")
    s.add_argument("--bios", default=None, help="neogeo.zip")
    s.add_argument("--from", dest="from_file", default=None, help="failures / status --missing で作った一覧")
    s.add_argument("--char", type=int, default=None, help="キャラクター番号（--keys と一緒に。--from と一緒なら、そのキャラクターだけ）")
    s.add_argument("--keys", default=None, help="キー（例 25/1@12,6/1@15）")
    s.add_argument("--method", choices=("both", "sim", "human"), default="both")
    s.add_argument("--records", nargs="*", default=None, help="人のプレイの記録（*.tssrec。1P・2P どちらの側でもよい）")
    s.add_argument("--mirror", action="store_true", help="人の記録の、もう一方の向きの編隊も左右反転して使う")
    s.add_argument("--max-refs", type=int, default=4, help="1 つのキーで使う人の記録の数の上限")
    s.add_argument("--jobs", type=int, default=1)
    s.add_argument("-o", "--out", default="found.json")
    s.add_argument("--append", action="store_true", help="-o のファイルにすでにある結果に足す")
    d = sub.add_parser("add", help="見つかった手順をライブラリに加える")
    d.add_argument("found", help="search の結果（found.json）")
    d.add_argument("--rom", default=None, help="twinspri.zip（自機の通り道を作り直すのに使う）")
    d.add_argument("--bios", default=None)
    d.add_argument("--first", action="store_true", help="そのキャラクターでは、今ある手順より先に使う")
    t = sub.add_parser("status", help="キャラクターごとの、手順のある編隊の数")
    t.add_argument("--char", type=int, default=None)
    t.add_argument("--missing", action="store_true", help="--char のキャラクターで手順のない編隊を一覧にする")
    t.add_argument("-o", "--out", default=None)
    a = ap.parse_args()
    {"failures": cmd_failures, "search": cmd_search, "add": cmd_add, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    main()
