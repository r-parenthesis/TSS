#!/usr/bin/env python3
"""
人のプレイ記録から、編隊のパーフェクトの取り方を取り出し、手順の探索の手がかりにする

記録（*.tssrec、tss_record.py の形式）には毎フレームの RAM がすべて入っているので、人が 1P（または 2P）で
編隊を相手にしたときの、自機の動き・撃ったフレーム・どのザコにいつ撃ち込んだか・どのザコで起爆したかが分かる。
これを 2P 側の座標に直し（1P の X + $4800 = 2P の X。Y は同じ）、シミュレーターで 2P 側にその編隊を出して
同じように動かして確かめ、パーフェクトになれば手順のライブラリに入れる。そのままではうまくいかないときは、
人の起爆のタイミング・事前の撃ち込み・待つ位置を手がかりに、探索（tss_perfect.realize_planned）で手順を作る。

使い方:
  1. 記録を取る（どちらか）
     a) ふだんの対戦: 人が 1P、エージェントが 2P
          python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --record rec
     b) 練習: 指定した編隊を 1P 側へ順に出す（練習用 ROM。2P は何もしない。Lua の CONFIG.perfect_demo = true）
          python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --record rec --practice-1p --perfect-keys 21/0@15,13/0@20
  2. 記録の中の編隊を一覧する
          python3 tss_human_ref.py scan rec/*.tssrec
  3. 人の取り方を手順にして確かめる（パーフェクトだったものだけ。--keys で編隊を限れる）
          python3 tss_human_ref.py replay rec/*.tssrec --rom twinspri.zip --bios neogeo.zip -o perfect/human_plans.json
     --add-lib を付けると、確かめられた手順をライブラリ（perfect/tss_perfect_lib.json）の各キーの最後に足す
     （--first なら先頭）。--mirror で左右反転した手順（もう一方の向き）も確かめて足す。

人の取り方そのままでは、記録と同じ位置から始めないと成功しないことが多い（人は編隊を見て合わせているので）。
replay は、開始位置を少しずらした 6 通り（tss_perfect の PERTURB と同じ）で確かめ、成功した数を robust に書く。
そのままでは 1 通りも成功しなければ、人の「起爆したザコ・起爆の時刻・事前に撃ち込んだザコと発数・外した泡・
自機の通った位置」を手がかりに tss_perfect.realize_planned で手順を作り直す（type "act"、source "human+plan"）。
"""
import argparse
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from tss_record import read_records  # noqa: E402

LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
ZAKO_KINDS = (1, 2, 3)
# 1P / 2P の番地（RAM $100000 からのオフセット）。dx は 2P の座標に直すとき X に足す値
SIDES = {
    1: dict(S=0xC000, F=0x0000, me=0x2500, shots=0x2700, life=0xC014, dx=0x4800),
    2: dict(S=0xD000, F=0x3400, me=0x5900, shots=0x5B00, life=0xD014, dx=0),
}
PERTURB = [(0, 0), (0x400, 0), (-0x400, 0), (0, 0x400), (0x400, 0x400), (-0x400, 0x400)]
MAX_LEN = 1000           # 1 つの編隊を追う最長のフレーム数
LOGIC = 0xBB0A           # ゲームの処理の回数（処理落ちしたフレームでは増えない）
LOGIC_CAP = 59999        # ゲーム内時間の上限（999.98 秒）。ここで止まった後は、フレーム数で数える


def key_of(sc, d, sp, base_speed=9):
    return f"{sc}/{d}" + ("" if sp == base_speed else f"@{sp}")


# ---------------------------------------------------------------------------------------------
# 1. 記録から、編隊ごとの人の取り方を取り出す

def scan_file(path, ptrs, sides=(1, 2)):
    """記録 1 つの中の編隊（台本の始まり〜終わり）を取り出す。戻り値: [instance dict]"""
    out = []
    cur = {s: None for s in sides}
    prev_ptr = {s: None for s in sides}

    def finish(side):
        inst = cur[side]
        cur[side] = None
        if inst and inst["n"] > 0:
            inst["perfect"] = inst["c"] + 1 == inst["n"] and not inst["hurt"]
            out.append(_summarize(inst))

    for r in read_records(path):
        ram = r.ram
        if ram is None:
            continue
        for side in sides:
            A = SIDES[side]
            S, F = A["S"], A["F"]
            sc = ram[S + 0x509]
            st0 = ram[S + 0x50A]
            ptr = struct.unpack(">I", ram[S + 0x504:S + 0x508])[0]
            # 編隊の始まり: 台本の状態が 2（終わり）から変わったフレーム（= 台本の位置が最初 + 2 になるフレーム）、
            # または台本の位置が最初 + 2 に戻ったフレーム（練習で編隊を途中から差し替えたとき）
            pst, pptr = prev_ptr[side] or (None, None)
            # 練習メニューの BLOK で出した編隊は、待ち（4）から始まる
            started = sc < len(ptrs) and ((pst in (2, 4) and st0 not in (2, 4)) or (ptr == ptrs[sc] + 2 and pptr != ptr and pst not in (2, 4)))
            prev_ptr[side] = (st0, ptr)
            if started:
                finish(side)
                cur[side] = dict(file=os.path.basename(path), path=path, side=side, start=r.frame, sc=sc,
                                 d=ram[S + 0x50C], speed=ram[S + 0x50B], n=0, c=0, hurt=False,
                                 life0=ram[A["life"]], track={}, shots=[], events=[], seen={}, bubbles=set(),
                                 popped={}, prev={}, prev_shot=[None] * 4, last_c=0, lc0=None, lc_prev=None)
            inst = cur[side]
            if inst is None:
                continue
            # 処理落ち: 対戦中は物体が多いとゲームの処理が 2 フレームに 1 回などに落ちる。フレームはゲームの処理の回数
            # （$10BB0A。処理が進むたびに 1 増える）で数える（シミュレーターには処理落ちがない）
            lc = struct.unpack(">H", ram[LOGIC:LOGIC + 2])[0]
            # ゲーム内時間が上限（LOGIC_CAP）で止まった後は、処理が進んでも増えないので、フレームごとに 1 進める
            # （止まった後の編隊が、始めの 1 フレームだけで終わり、ザコ 3 匹・パーフェクトなしに見えていた。2026-12-12）
            if inst.get("lc0") is None:
                inst["lc0"] = lc
                inst["t"] = 0
            elif lc == inst["lc_prev"] and lc < LOGIC_CAP:
                continue
            else:
                inst["t"] += ((lc - inst["lc_prev"]) & 0xFFFF) or 1
            inst["lc_prev"] = lc
            t = inst["t"]
            if t > MAX_LEN:
                finish(side)
                continue
            y, x = struct.unpack(">HH", ram[A["me"]:A["me"] + 4])
            inst["track"][t] = (x + A["dx"], y)
            if ram[A["life"]] < inst["life0"]:
                inst["hurt"] = True
            # 撃った（ショットの枠が空 → 使用中、または同じ枠のショットの高さが戻った = 当たって消えた次のフレームに撃ち直した。
            # 枠が空にならないので、枠の使用中の印だけでは数え落とす。2026-12-06）
            for i in range(4):
                o = A["shots"] + i * 0x100
                act = ram[o + 0x28]
                sy = struct.unpack(">H", ram[o:o + 2])[0] if act else None
                ps = inst["prev_shot"][i]
                if act and (ps is None or sy < ps - 0x200):
                    inst["shots"].append((t, x + A["dx"], y))
                inst["prev_shot"][i] = sy
                if act:
                    inst["last_shot_t"] = t
            # ザコ
            zs = {}
            for i in range(30):
                o = F + i * 0x100
                if ram[o + 0x28] and ram[o + 0x7B] in ZAKO_KINDS:
                    zy, zx = struct.unpack(">HH", ram[o:o + 4])
                    zs[i] = (zx + A["dx"], zy, ram[o + 0x90], ram[o + 0x7C])
                    if i not in inst["seen"]:
                        inst["seen"][i] = t
                        if ram[o + 0x7C] == 1:
                            inst["bubbles"].add(i)
            c = ram[S + 0x50F]
            dc = (c - inst["last_c"]) % 256
            died = [i for i in inst["prev"] if i not in zs]
            # ショットは当たると消えるので、ここ数フレームの間にショットが飛んでいたかで見る
            shots_live = t - inst.get("last_shot_t", -99) <= 3
            for i in died:
                # 爆発で倒れた数（$50F の増え）より多く倒れたら、残りはショットで倒した（= 起爆）。
                # ショットが飛んでいないのに消えたものは、画面の外へ出た
                by = "blast" if dc > 0 else ("shot" if shots_live and inst["prev"][i][2] <= 5 else "gone")
                if dc > 0:
                    dc -= 1
                inst["events"].append((t, i, "kill", by, inst["prev"][i][:2]))
            for i, z in zs.items():
                p = inst["prev"].get(i)
                if p and z[2] < p[2]:
                    inst["events"].append((t, i, "dmg", p[2] - z[2], z[:2]))
                if p and p[3] == 1 and z[3] != 1 and i not in inst["popped"]:
                    inst["popped"][i] = t
                    inst["events"].append((t, i, "pop", 0, z[:2]))
            inst["prev"] = zs
            inst["last_c"] = c
            if ram[S + 0x510]:
                inst["star"] = True              # 星コインを取った（泡ザコの泡が消える。編隊 32〜35 以外では手本にしない: tss_plan_faster.py）
            inst["n"], inst["c"] = ram[S + 0x50E], c
            st = ram[S + 0x50A]
            if st != 0 and not zs and t > 30 and inst["n"] > 0:
                finish(side)
    for side in sides:
        finish(side)
    return out


def _summarize(inst):
    order = sorted(inst["seen"], key=lambda s: inst["seen"][s])
    idx = {s: i for i, s in enumerate(order)}
    ev = inst["events"]
    trig = next(((t, i) for t, i, k, by, _ in ev if k == "kill" and by == "shot"), None)
    t_trig = trig[0] if trig else None
    # 起爆のショットより前に爆風で倒れたザコがいれば、前の編隊の爆風が誘爆した（不正なパーフェクト。手本にしない）
    early_blast = [(t, i) for t, i, k, by, _ in ev if k == "kill" and by == "blast" and (t_trig is None or t < t_trig)]
    pre = {}
    for t, i, k, a, _ in ev:
        if k == "dmg" and (t_trig is None or t < t_trig) and (trig is None or i != trig[1]):
            pre[idx[i]] = pre.get(idx[i], 0) + a
    return dict(
        file=inst["file"], path=inst["path"], side=inst["side"], start=inst["start"], sc=inst["sc"], d=inst["d"],
        speed=inst["speed"], n=inst["n"], c=inst["c"], perfect=inst["perfect"] and not early_blast, hurt=inst["hurt"],
        contaminated=bool(early_blast), raw_perfect=inst["perfect"], star=bool(inst.get("star")),
        order=order, bubbles=[idx[s] for s in sorted(inst["bubbles"])],
        trigger=(None if trig is None else {"t": trig[0], "k": idx[trig[1]]}),
        pre={str(k): v for k, v in sorted(pre.items())},
        pops={str(idx[s]): t for s, t in inst["popped"].items()},
        shots=[list(s) for s in inst["shots"]],
        track=[[t, x, y] for t, (x, y) in sorted(inst["track"].items())],
        events=[[t, idx.get(i, -1), k, a, list(p)] for t, i, k, a, p in ev],
    )


def describe(ref):
    """人の取り方を一行で"""
    side = f"{ref['side']}P"
    res = "パーフェクト" if ref["perfect"] else f"{ref['c']}/{ref['n'] - 1} が連鎖"
    if ref.get("contaminated"):
        res = ("パーフェクト扱いだが前の編隊の爆風で誘爆（除外）" if ref.get("raw_perfect")
               else res + "（前の編隊の爆風で誘爆）")
    tr = ref["trigger"]
    pre = "・".join(f"{int(k) + 1} 匹目に {v}" for k, v in ref["pre"].items()) or "なし"
    pops = "・".join(f"{int(k) + 1} 匹目" for k in ref["pops"]) or "なし"
    trs = f"{tr['k'] + 1} 匹目を {tr['t']} F に倒して起爆" if tr else "起爆なし"
    return f"{res}（{side}）: 事前の撃ち込み {pre}、泡を外した {pops}、{trs}、撃った数 {len(ref['shots'])}"


# ---------------------------------------------------------------------------------------------
# 2. 2P 側のシミュレーターで確かめ、手順にする

class Sim:
    def __init__(self, rom, bios, base_paths):
        import tss_perfect as P
        self.P = P
        try:
            from tss_fastsim import FastSim as GameSim       # 先読みの高速版（ビルドされていれば。結果は tss_sim と同じ）
        except ImportError:
            from tss_sim import GameSim
        self.sim = GameSim(rom, bios)
        self.env = P.Env(self.sim)
        self.base = None
        for path in base_paths:
            for r in read_records(path):
                ram = r.ram
                if ram is not None and r.regs is not None and ram[0x2528] and ram[0x5928] and ram[0xBB31] & 0x80 \
                        and ram[0xD50B] > 0:
                    self.base = r
                    break
            if self.base:
                break
        if self.base is None:
            raise SystemExit("記録の中に、対戦中（両方の自機が出ている）のフレームが見つかりません（--base で別の記録を指定）")

    def run(self, sc, d, sp, entry, dx=0, dy=0, max_frames=900):
        import tss_perfect_play as PP
        P, env = self.P, self.env
        ram = env.start_script(self.base.ram, sc, d, px=P.start_x(sc, d, entry["px"], dx), py=max(0x5000, entry["py"] + dy), speed=sp)
        ctl = PP.make_controller(entry, self.sim, demo=True, robust=True)
        perfect, n, c, t = env.run_to_end(ram, self.base.regs, max_frames=max_frames, chunk=3, p2_input=ctl)
        hurt = bytes(self.sim.u.mem_read(0x10D014, 1))[0] < ram[0xD014]
        return perfect and not hurt, c, n, t

    def robust(self, sc, d, sp, entry):
        n_ok, at = 0, None
        for dx, dy in PERTURB:
            ok, c, n, t = self.run(sc, d, sp, entry, dx, dy)
            n_ok += ok
            if (dx, dy) == (0, 0) and ok:
                at = t
        return n_ok, at


    def miss_safety(self, sc, d, sp, entry, after=120):
        """起爆の位置の安全さ: 起爆のショット（手順の最後に撃つ 1 発）を撃たなかったとき、起爆の位置にそのまま留まって、
        after フレームの間にザコに当たらないか。被弾したか・いちばん近づいたザコとの距離（ドット）を返す"""
        import copy
        import tss_perfect_play as PP
        P, env = self.P, self.env
        e = copy.deepcopy(entry)
        fires = sorted(a for a in e.get("actions", []) if a[3])
        if not fires:
            return None
        t_trig = fires[-1][0]
        e["actions"] = [a for a in e["actions"] if a != fires[-1]]
        ram = env.start_script(self.base.ram, sc, d, px=e["px"], py=max(0x5000, e["py"]), speed=sp)
        ctl = PP.make_controller(e, self.sim, demo=True, robust=True)
        life0 = ram[0xD014]
        r, g = env.step(ram, self.base.regs, t_trig, ctl)
        dmin, hurt = 9999, False
        for _ in range(after):
            r, g = env.step(r, g, 1, lambda _t: 0)          # 起爆の位置に留まる
            if r[0xD014] < life0:
                hurt = True
                break
            py, px = struct.unpack(">HH", r[0x5900:0x5904])
            for _s, x, y, _hp, _b in env.zako(r):
                dmin = min(dmin, max(abs(x - px), abs(y - py)) >> 8)
            if not env.zako(r):
                break
        return {"hurt": hurt, "min_dist": dmin, "trigger_at": t_trig}


REPLAY_YTOL = 0x80


def entry_from_ref(ref, shift=0, step=1, approach=4, avoid=False, ytol=REPLAY_YTOL):
    """人の動きをそのままなぞる act 手順（shift: 記録のフレームから引く数 = 開始の合わせのずれ）。
    待つ位置は step フレームごと（既定は毎フレーム）で、上下の止まり幅 ytol（既定 $80 = 0.5 ドット）を手順に入れる。
    4 フレームごと・止まり幅 2 ドット（PlanController の既定）では、自機が人より 1〜2 ドット低くなり、ショットの届く
    フレームがずれて別のザコに当たることがあった（2026-12-06）"""
    tr = [(t - shift, x, y) for t, x, y in ref["track"] if t - shift >= 0]
    if not tr:
        return None
    hold = [[t, x, y] for t, x, y in tr if t % step == 0]
    if not hold or hold[0][0] != 0:
        hold.insert(0, [0, tr[0][1], tr[0][2]])
    acts = [[t - shift, x, y, True] for t, x, y in ref["shots"] if t - shift >= 1]
    e = {"type": "act", "actions": acts, "hold": hold, "avoid": avoid, "approach": approach,
         "px": tr[0][1], "py": tr[0][2]}
    if ytol is not None:
        e["ytol"] = ytol
    return e


def plan_from_ref(S, ref, shift, wide=4, hold_step=8):
    """人の取り方を手がかりに、ショットの手順を作り直す。人のショットが当たったザコとフレーム（事前の撃ち込み・泡を外す・起爆）を
    そのまま目標にして、tss_perfect.plan_shots でこちらの自機のショットを決める（人とこちらでキャラクターが違うと、
    ショットの速さや自機の速さが違うので、撃つフレームではなく当たるフレームで合わせる）。待つ位置は人の通った位置"""
    P, env = S.P, S.env
    tr = ref["trigger"]
    if not tr:
        return None
    sc, d, sp = ref["sc"], ref["d"], ref["speed"]
    ram = env.start_script(S.base.ram, sc, d, px=0xB400, py=0x5800, speed=sp)
    mon = P.Monitor(S.sim, None, None)
    env.step(ram, S.base.regs, 500, mon)
    order = sorted(mon.seen, key=lambda s_: mon.seen[s_])
    goals = []
    for t, k, kind, a, _pos in ref["events"]:
        if t > tr["t"] or k < 0 or k >= len(order):
            continue
        hit = t - shift - 1                      # 体力が減ったフレームの 1 つ前に当たった
        if kind == "dmg":
            for _ in range(a):
                goals.append((k, "dmg", max(1, hit - 40), (hit - wide, hit + wide), len(goals)))
        elif kind == "pop":
            goals.append((k, "pop", max(1, hit - 40), (hit - wide, hit + wide), len(goals)))
        elif kind == "kill" and a == "shot":
            goals.append((k, "dmg", max(1, hit - 40), (hit - 3, hit + 3), len(goals)))
    if not goals:
        return None
    hold = [[t - shift, x, y] for t, x, y in ref["track"] if t - shift >= 0 and (t - shift) % hold_step == 0]
    if not hold:
        return None
    hold[0][0] = 0
    ram = env.start_script(S.base.ram, sc, d, px=hold[0][1], py=hold[0][2], speed=sp)
    P.AVOID = True
    try:
        acts = P.plan_shots(env, ram, S.base.regs, goals, order, hold=[tuple(h) for h in hold],
                            steer=[(t, x, y, False) for t, x, y in hold])
    except Exception:
        return None
    if not acts:
        return None
    return {"type": "act", "actions": [list(a) for a in acts if a[3]], "hold": hold, "avoid": True,
            "approach": 12, "px": hold[0][1], "py": hold[0][2]}


def replay(args):
    lib = json.load(open(args.lib, encoding="utf-8"))
    refs = []
    for p in args.records:
        refs += scan_file(p, lib["script_ptrs"], sides=tuple(args.sides))
    keys = set(args.keys.split(",")) if args.keys else None
    S = Sim(args.rom, args.bios, [args.base] if args.base and os.path.exists(args.base) else args.records)
    import tss_perfect_play as PP
    out = {}
    for ref in refs:
        key = key_of(ref["sc"], ref["d"], ref["speed"], lib["speed"])
        if keys and key not in keys:
            continue
        if not ref["perfect"] and not args.all:
            continue
        print(f"{key}  {ref['file']} F{ref['start']}: {describe(ref)}", flush=True)
        best = None
        for shift in args.shifts:
            for avoid in (False, True):
                e = entry_from_ref(ref, shift=shift, avoid=avoid)
                if e is None:
                    continue
                ok, c, n, t = S.run(ref["sc"], ref["d"], ref["speed"], e)
                if not ok:
                    continue
                r_ok, at = S.robust(ref["sc"], ref["d"], ref["speed"], e)
                if best is None or r_ok > best[0]:
                    best = (r_ok, at, e, "human", shift)
            if best and best[0] == len(PERTURB):
                break
        print(f"    人の動きをなぞる: " + (f"成功（ずらした開始 {best[0]}/{len(PERTURB)}、ずれ {best[4]} F）" if best else "失敗"), flush=True)
        if (best is None or best[0] < len(PERTURB)) and args.plan:
            for shift in args.shifts[:3]:
                e = plan_from_ref(S, ref, shift)
                if e is None:
                    continue
                ok, c, n, t = S.run(ref["sc"], ref["d"], ref["speed"], e)
                if ok:
                    r_ok, at = S.robust(ref["sc"], ref["d"], ref["speed"], e)
                    print(f"    人の取り方を手がかりに探索: 成功（ずらした開始 {r_ok}/{len(PERTURB)}）", flush=True)
                    if best is None or r_ok > best[0]:
                        best = (r_ok, at, e, "human+plan", shift)
                    break
            else:
                print("    人の取り方を手がかりに探索: 見つからない", flush=True)
        if best is None:
            continue
        r_ok, at, e, src, shift = best
        e = dict(e)
        e.update({"note": f"人のプレイから（{src}）: " + describe(ref), "source": src, "robust": f"{r_ok}/{len(PERTURB)}",
                  "human": {"file": ref["file"], "start": ref["start"], "side": ref["side"], "shift": shift}})
        ms = S.miss_safety(ref["sc"], ref["d"], ref["speed"], e)
        if ms:
            e["miss_safe"] = not ms["hurt"]
            e["miss_min_dist"] = ms["min_dist"]
            print(f"    起爆を外して、その位置に留まったとき: " + ("被弾する" if ms["hurt"] else f"被弾しない（ザコに最も近づいて {ms['min_dist']} ドット）"), flush=True)
        if at:
            e["perfect_at"] = at
        out.setdefault(key, []).append(e)
        if args.mirror:
            m = PP.mirror_entry(e)
            k2 = key_of(ref["sc"], 1 - ref["d"], ref["speed"], lib["speed"])
            ok = S.robust(ref["sc"], 1 - ref["d"], ref["speed"], m)
            if ok[0]:
                m["robust"] = f"{ok[0]}/{len(PERTURB)}"
                if ok[1]:
                    m["perfect_at"] = ok[1]
                out.setdefault(k2, []).append(m)
                print(f"    左右反転（{k2}）: 成功（{ok[0]}/{len(PERTURB)}）", flush=True)
    if args.out:
        json.dump(out, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"-> {args.out}: {sum(len(v) for v in out.values())} 手順 / {len(out)} キー")
    if args.add_lib:
        lib = json.load(open(args.lib, encoding="utf-8"))
        for k, es in out.items():
            cur = lib["plans"].setdefault(k, [])
            have = {json.dumps(x.get("human")) for x in cur}
            es = [e for e in es if json.dumps(e.get("human")) not in have]
            lib["plans"][k] = (es + cur) if args.first else (cur + es)
        json.dump(lib, open(args.lib, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
        print(f"-> ライブラリに足した: {args.lib}")


def cmd_safety(args):
    """ライブラリの手順について、起爆を外したときの安全さを調べて表示する（--write で miss_safe / miss_min_dist を書き込む）"""
    lib = json.load(open(args.lib, encoding="utf-8"))
    S = Sim(args.rom, args.bios, [args.base])
    keys = args.keys.split(",") if args.keys else list(lib["plans"])
    for k in keys:
        kk, _, sp = k.partition("@")
        sc, d = map(int, kk.split("/"))
        sp = int(sp) if sp else lib["speed"]
        for i, e in enumerate(lib["plans"].get(k, [])):
            if e.get("type") != "act":
                continue
            ms = S.miss_safety(sc, d, sp, e)
            if not ms:
                continue
            e["miss_safe"], e["miss_min_dist"] = not ms["hurt"], ms["min_dist"]
            print(f"{k:9s} #{i} {e.get('source', 'search'):10s} mame {e.get('mame', '-'):6s} 起爆 {ms['trigger_at']:4d} F: "
                  + ("外すと被弾" if ms["hurt"] else f"外しても被弾しない（最も近づいて {ms['min_dist']} ドット）"), flush=True)
    if args.write:
        json.dump(lib, open(args.lib, "w", encoding="utf-8"), ensure_ascii=False, indent=0)


def cmd_scan(args):
    lib = json.load(open(args.lib, encoding="utf-8"))
    refs = []
    for p in args.records:
        refs += scan_file(p, lib["script_ptrs"], sides=tuple(args.sides))
    for ref in refs:
        key = key_of(ref["sc"], ref["d"], ref["speed"], lib["speed"])
        have = "手順あり" if lib["plans"].get(key) else "手順なし"
        print(f"{key:9s} {ref['file']} F{ref['start']:<7d} [{have}] {describe(ref)}")
    if args.out:
        json.dump(refs, open(args.out, "w", encoding="utf-8"), ensure_ascii=False)
        print(f"-> {args.out}: {len(refs)} 編隊")
    n_p = sum(r["perfect"] for r in refs)
    print(f"編隊 {len(refs)}、うちパーフェクト {n_p}")


def main():
    ap = argparse.ArgumentParser(description="人のプレイ記録から編隊の取り方を取り出し、パーフェクトの手順にする")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("scan", "replay"):
        p = sub.add_parser(name)
        p.add_argument("records", nargs="+", help="*.tssrec")
        p.add_argument("--lib", default=LIB_PATH)
        p.add_argument("--sides", type=int, nargs="+", default=[1, 2], help="調べる側（1P / 2P）")
        p.add_argument("-o", "--out", default=None)
    p = sub.choices["replay"]
    p.add_argument("--rom", required=True)
    p.add_argument("--bios", required=True)
    p.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"),
                   help="シミュレーターの始めの状態を取る記録（省略時は perfect/base_state.tssrec）")
    p.add_argument("--keys", default=None, help="調べる編隊（例 21/0@15,13/0）")
    p.add_argument("--all", action="store_true", help="パーフェクトでなかった編隊も試す")
    p.add_argument("--no-plan", dest="plan", action="store_false", help="なぞって失敗したときに探索しない")
    p.add_argument("--shifts", type=int, nargs="+", default=[0, 1, -1, 2, -2, 3], help="開始の合わせのずれの候補（フレーム）")
    p.add_argument("--mirror", action="store_true", help="左右反転した手順（もう一方の向き）も確かめる")
    p.add_argument("--add-lib", action="store_true", help="確かめられた手順をライブラリに足す")
    p.add_argument("--first", action="store_true", help="ライブラリの先頭に足す（省略時は最後）")
    p = sub.add_parser("safety", help="ライブラリの手順の、起爆を外したときの安全さを調べる")
    p.add_argument("--lib", default=LIB_PATH)
    p.add_argument("--rom", required=True)
    p.add_argument("--bios", required=True)
    p.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"),
                   help="シミュレーターの始めの状態を取る記録（省略時は perfect/base_state.tssrec）")
    p.add_argument("--keys", default=None)
    p.add_argument("--write", action="store_true", help="結果をライブラリに書き込む")
    a = ap.parse_args()
    if a.cmd == "scan":
        cmd_scan(a)
    elif a.cmd == "safety":
        cmd_safety(a)
    else:
        replay(a)


if __name__ == "__main__":
    main()
