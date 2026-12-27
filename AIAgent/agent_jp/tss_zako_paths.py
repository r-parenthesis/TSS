#!/usr/bin/env python3
"""
編隊ザコの組（グループ）ごとの動き（経路）の表を作り、対戦中にザコのこの先の位置を引く

編隊は、いくつかの組（同じ動きをするザコの集まり）でできている。例えば編隊 5（向き 0）は、逆 N 字に動く赤 4 匹の組（経路
$02F6D4）と、右端から出て自機へ向かって直線で飛ぶ緑 4 匹の組（経路 $02F70C）。組の動き（経路）は、編隊をまたいで使い回されて
いる（docs/zako_and_blasts.md の付録の「経路の番号」。ROM の中では経路のプログラムの番地で、ザコの物体の +$44 に入る）。

ザコの物体（2P は $103400 から 30 枠）のうち、動きを決める値:
  +$44（long）: 経路のプログラムの番地（$02F6C4 など。32 種類）
  +$60: 組の向き（0 / 1）    +$63: 組の中の何匹目か（0 から）
  1 フレームの移動量は「経路の速度 × 編隊の速さ（$10D50B）÷ 8」で、区間の終わりは決まった座標で切り替わるため、
  速さが違うと道の形も少し違う。そこで、速さ（8〜20）ごとに表を作る。

表の作り方（build）: シミュレーターで、全部の台本（0〜35。36〜39 は 32〜35 と同じ）× 向き × 速さについて、自機を何か所か
（BUILD_PXS × BUILD_PYS）に止めて置いて編隊を出し、ザコ 1 匹ごとに、出たフレームからの位置を毎フレーム記録する。
  - 出た位置からの相対の道（毎フレームの移動量）を、(速さ, 経路, 向き, 何匹目) ごとにまとめる（同じ道は 1 つにする）。
  - 自機の位置で動きが変わる経路（自機に向かって飛ぶ・自機の側へ曲がるなど）は、自機の位置の違う記録の道が分かれる
    フレームまでを「確かな部分」（valid）とする。そこから先は表を使わない。
  - 確かな部分の終わりで画面の外へ出ていなくなるなら exit = True（いなくなるフレームが分かる）。
  - 分かれた後の動きが、どの記録でも終わりまで直線（毎フレーム同じ移動量）なら、その直線が始まるフレーム（lin）を書く。
    対戦中は、そのフレームを過ぎたら、ザコの直前の移動量（前に見たフレームとの位置の差）でまっすぐ先を読む。

対戦中の使い方（ZakoPaths）: 毎フレーム observe(ram, now) を呼ぶ（now: ゲームの処理の回数で数えた時刻）。ザコが出たときから
の相対の道を表の候補と照らし合わせ、合う候補だけを残す。predict(slot, k) で k フレーム先の位置を返す（分からなければ None）。
表と合わなくなったザコは、直前の移動量でまっすぐ先を読む（LIN_MAX フレームまで）。

  python3 tss_zako_paths.py build --rom twinspri.zip --bios neogeo.zip [--jobs N] [-o perfect/tss_zako_paths.json.gz]
  python3 tss_zako_paths.py info [perfect/tss_zako_paths.json.gz]
"""
import argparse
import gzip
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
PATHS_FILE = os.path.join(HERE, "perfect", "tss_zako_paths.json.gz")
FORMAT = "tss-zako-paths-1"

P2F = 0x3400                     # 2P のフィールドの物体（$103400 から 30 枠、$100 おき）
ZAKO_KINDS = (1, 2, 3)           # 編隊ザコ・泡ザコ・オーブ（同じ動きの処理を使う）
SPEED = 0xD50B                   # 2P の編隊の速さ
SPEEDS = tuple(range(8, 21))     # 編隊の速さ（基本の速さ 8 から上限 20 まで）
SCRIPTS = tuple(range(36))       # 台本（36〜39 は 32〜35 と同じ台本）
BUILD_PXS = (0x9C00, 0xAC00, 0xBC00, 0xCC00)   # 表を作るときに自機を置く X
BUILD_PYS = (0x5000, 0x7000)                   # 同じく Y
MAX_FRAMES = 1500                # 1 つの編隊を追う最長のフレーム数
LIN_MAX = 90                     # 表と合わないザコを、直前の移動量でまっすぐ先読みする最長のフレーム数


def jp_now():
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def obj_key(ram, i):
    """2P のフィールドの枠 i のザコの (経路の番地, 向き, 何匹目) か None"""
    o = P2F + i * 0x100
    if not ram[o + 0x28] or ram[o + 0x7B] not in ZAKO_KINDS:
        return None
    return (struct.unpack(">I", bytes(ram[o + 0x44:o + 0x48]))[0], ram[o + 0x60], ram[o + 0x63])


def obj_pos(ram, i):
    o = P2F + i * 0x100
    y, x = struct.unpack(">HH", bytes(ram[o:o + 4]))
    return x, y


# ---------------------------------------------------------------------------------------------
# 表を作る

def runs_of(pts):
    """位置の並び [(x, y), ...] → 毎フレームの移動量の連長 [[dx, dy, n], ...]"""
    out = []
    for i in range(1, len(pts)):
        dx, dy = pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]
        if out and out[-1][0] == dx and out[-1][1] == dy:
            out[-1][2] += 1
        else:
            out.append([dx, dy, 1])
    return out


def rel_of(runs, n=None):
    """連長 → 出た位置からの相対の位置の並び（0 フレーム目 = (0, 0)）。n: 長さの上限"""
    xs, ys = [0], [0]
    x = y = 0
    for dx, dy, k in runs:
        for _ in range(k):
            x += dx
            y += dy
            xs.append(x)
            ys.append(y)
            if n is not None and len(xs) >= n:
                return xs, ys
    return xs, ys


def collect_one(env, base, sc, d, sp, px, py):
    """1 つの編隊を最後まで動かし、ザコ 1 匹ごとの [(経路, 向き, 何匹目), 出たフレーム, [(x, y), ...]] を返す"""
    ram = env.start_script(base.ram, sc, d, px=px, py=py, speed=sp)
    regs = base.regs
    live, done = {}, []
    for t in range(1, MAX_FRAMES):
        ram, regs = env.step(ram, regs, 1)
        seen = set()
        for i in range(30):
            k = obj_key(ram, i)
            if k is None:
                continue
            if i in live and live[i][0] != k:
                done.append(live.pop(i))
            if i not in live:
                live[i] = [k, t, []]
            live[i][2].append(obj_pos(ram, i))
            seen.add(i)
        for i in list(live):
            if i not in seen:
                done.append(live.pop(i))
        if ram[0xD50A] != 0 and not live and t > 30:
            break
    return done + list(live.values())


def _diverge(a, b):
    """相対の道 a, b（[(x, y), ...]）が初めて違うフレーム（短い方の終わりまで同じなら None）"""
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            return i
    return None


def build_task(args):
    """台本 1 つ分（全部の向き・速さ・自機の位置）。戻り値 {(速さ, 経路, 向き, 何匹目): [variant...]}"""
    sc, rom, bios, speeds, pxs, pys = args
    from tss_human_ref import Sim
    import tss_plan_faster as F
    h = Sim(rom, bios, [F.base_for(3)])
    out = {}
    for d in (0, 1):
        for sp in speeds:
            # 同じザコ（同じ経路・向き・何匹目・出たフレーム）の、自機の位置の違う記録を比べる
            # （出た位置が自機の位置で変わる経路もあるので、出た位置からの相対の道で比べる）
            by_member = {}
            for px in pxs:
                for py in pys:
                    for k, t0, pts in collect_one(h.env, h.base, sc, d, sp, px, py):
                        rel = [(x - pts[0][0], y - pts[0][1]) for x, y in pts]
                        by_member.setdefault((k, t0), []).append(rel)
            for (k, t0), rels in by_member.items():
                ref = rels[0]
                valid = len(ref)
                for r in rels[1:]:
                    dv = _diverge(ref, r)
                    if dv is None and len(r) != len(ref):
                        dv = min(len(r), len(ref))
                    if dv is not None:
                        valid = min(valid, dv)
                exit_ = all(len(r) == len(ref) for r in rels) and valid == len(ref)
                # 分かれた後、どの記録でも終わりまで直線なら、その直線が始まるフレーム
                lin = None
                if not exit_:
                    lin = 0
                    for r in rels:
                        j = len(r) - 1
                        while j >= 2 and (r[j][0] - r[j - 1][0], r[j][1] - r[j - 1][1]) == (r[j - 1][0] - r[j - 2][0], r[j - 1][1] - r[j - 2][1]):
                            j -= 1
                        lin = max(lin, j)
                v = {"runs": runs_of(ref[:valid]), "valid": valid, "exit": exit_, "lin": lin, "scripts": [sc]}
                out.setdefault((sp,) + k, []).append(v)
    return sc, out


def merge_variants(vs):
    """同じ (速さ, 経路, 向き, 何匹目) の候補をまとめる: 確かな部分が同じ道なら 1 つにする（短い方に合わせる）"""
    out = []
    for v in vs:
        for w in out:
            if w["runs"] == v["runs"] and w["valid"] == v["valid"]:
                w["exit"] = w["exit"] and v["exit"]
                w["lin"] = None if (w["lin"] is None or v["lin"] is None) else max(w["lin"], v["lin"])
                w["scripts"] = sorted(set(w["scripts"]) | set(v["scripts"]))
                break
        else:
            out.append(dict(v))
    return out


def cmd_build(a):
    speeds = tuple(int(x) for x in a.speeds.split(",")) if a.speeds else SPEEDS
    scripts = tuple(int(x) for x in a.scripts.split(",")) if a.scripts else SCRIPTS
    tasks = [(sc, a.rom, a.bios, speeds, BUILD_PXS, BUILD_PYS) for sc in scripts]
    t0 = time.time()
    table = {}
    print(f"[{jp_now()}] 経路の表を作ります: 台本 {len(scripts)} 個 × 向き 2 × 速さ {len(speeds)} 通り × 自機の位置 "
          f"{len(BUILD_PXS) * len(BUILD_PYS)} か所（並列 {a.jobs}）", flush=True)

    def take(res):
        sc, out = res
        for k, vs in out.items():
            table.setdefault(k, []).extend(vs)
        print(f"[{jp_now()}] 台本 {sc} おわり（{time.time() - t0:.0f} 秒）", flush=True)

    if a.jobs > 1:
        import multiprocessing as mp
        with mp.Pool(a.jobs) as pool:
            for res in pool.imap_unordered(build_task, tasks):
                take(res)
    else:
        for t in tasks:
            take(build_task(t))
    data = {"format": FORMAT, "made": jp_now(), "speeds": list(speeds), "pxs": list(BUILD_PXS), "pys": list(BUILD_PYS),
            "paths": {}}
    for (sp, ptr, d, m), vs in sorted(table.items()):
        data["paths"].setdefault(str(sp), {})[f"{ptr:06x}/{d}/{m}"] = merge_variants(vs)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    n = sum(len(v) for s in data["paths"].values() for v in s.values())
    print(f"[{jp_now()}] {a.out} に書きました: 候補 {n} 個（{os.path.getsize(a.out) // 1024} KB、{time.time() - t0:.0f} 秒）")


def cmd_info(a):
    data = load(a.file)
    ptrs = {}
    for sp, s in data["paths"].items():
        for key, vs in s.items():
            ptr = key.split("/")[0]
            e = ptrs.setdefault(ptr, {"scripts": set(), "variants": 0, "player": 0, "members": set()})
            e["members"].add(tuple(key.split("/")[1:]))
            e["variants"] += len(vs)
            e["player"] += sum(not v["exit"] for v in vs)
            for v in vs:
                e["scripts"] |= set(v["scripts"])
    print(f"{data['made']} 速さ {data['speeds']} 経路 {len(ptrs)} 種類")
    for ptr, e in sorted(ptrs.items()):
        print(f"  ${ptr.upper()}: 台本 {sorted(e['scripts'])} 組の向き・何匹目 {len(e['members'])} 通り、候補 {e['variants']} 個"
              f"（うち自機の位置で動きが変わるもの {e['player']}）")


# ---------------------------------------------------------------------------------------------
# 対戦中に引く

def load(path=PATHS_FILE):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("format") != FORMAT:
        raise ValueError(f"形式が違います: {data.get('format')}")
    return data


class ZakoPaths:
    """自分（2P）のフィールドのザコの、この先の位置を表から引く"""

    def __init__(self, data):
        self.data = data["paths"]
        self.cache = {}           # (速さ, キー) → [(相対 X の並び, 相対 Y の並び, valid, exit, lin)]
        self.track = {}           # 枠 → 追っているザコの情報（Z）
        self.blasts = {}          # 枠 → 爆風（種類 0 の物体）を初めて見た時刻（爆風の 1 フレーム目）
        self.now = 0
        self.stats = {"seen": 0, "matched": 0, "lost": 0}

    def reset(self):
        """追っているザコ・爆風を忘れる（MAME との接続ごと）"""
        self.track.clear()
        self.blasts.clear()

    def variants(self, sp, key):
        ck = (sp, key)
        if ck not in self.cache:
            vs = self.data.get(str(sp), {}).get(key, [])
            self.cache[ck] = [rel_of(v["runs"]) + (v["valid"], v["exit"], v["lin"]) for v in vs]
        return self.cache[ck]

    OFFSETS = 3                  # 初めて見えたのが、出てから何フレーム後までなら表と合わせるか（MAME で状態が抜けたとき）

    def observe(self, ram, now):
        """毎フレーム呼ぶ。ram: RAM $100000〜（64KB）、now: ゲームの処理の回数で数えた時刻。
        ゲームの処理の途中の局面（物体の一部だけが動いた RAM）では呼ばない"""
        sp = ram[SPEED]
        self.now = now
        seen = set()
        for i in range(30):
            o = P2F + i * 0x100
            if ram[o + 0x28] and ram[o + 0x7B] == 0:
                self.blasts.setdefault(i, now)
            else:
                self.blasts.pop(i, None)
            k = obj_key(ram, i)
            if k is None:
                continue
            seen.add(i)
            x, y = obj_pos(ram, i)
            z = self.track.get(i)
            if z is None or z["key"] != k:
                key = f"{k[0]:06x}/{k[1]}/{k[2]}"
                vs = self.variants(sp, key)
                # 候補 = (表の何番目, 初めて見えたのが出てから何フレーム後か, 出たときの X, Y)
                cands = [(c, off, x - vs[c][0][off], y - vs[c][1][off])
                         for c in range(len(vs)) for off in range(self.OFFSETS)
                         if off < vs[c][2] and off < len(vs[c][0])]
                z = self.track[i] = {"key": k, "skey": key, "sp": sp, "t0": now, "cands": cands,
                                     "lost": False, "last": (x, y), "v": (0, 0), "seen_t": now}
                self.stats["seen"] += 1
                if cands:
                    self.stats["matched"] += 1
            age = now - z["t0"]
            if z["cands"] and not z["lost"]:
                vs = self.variants(z["sp"], z["skey"])
                keep = []
                for cd in z["cands"]:
                    c, off, bx, by = cd
                    xs, ys, valid, _, _ = vs[c]
                    a = age + off
                    if a < valid and a < len(xs):
                        if bx + xs[a] == x and by + ys[a] == y:
                            keep.append(cd)
                    else:
                        keep.append(cd)         # 確かな部分を過ぎた候補は、位置では確かめられない
                if not keep:
                    z["lost"] = True
                    self.stats["lost"] += 1
                z["cands"] = keep
            dt = max(1, now - z["seen_t"])
            if now != z["seen_t"]:
                z["v"] = ((x - z["last"][0]) // dt, (y - z["last"][1]) // dt)
                z["last"], z["seen_t"] = (x, y), now
            z["age"] = age
        for i in list(self.track):
            if i not in seen:
                del self.track[i]

    @staticmethod
    def _best(z):
        """位置が合っている候補のうち、遅れ（初めて見えたのが出てから何フレーム後か）がいちばん小さいもの。
        出始めがまっすぐな動きでは、遅れの違う候補も位置が合い続けるので、ふだんどおり（遅れ 0）を先に信じる"""
        m = min(cd[1] for cd in z["cands"])
        return [cd for cd in z["cands"] if cd[1] == m]

    def predict(self, slot, k):
        """枠 slot のザコの、k フレーム先の位置 (x, y)。画面から出ていなくなるなら "gone"。分からなければ None"""
        z = self.track.get(slot)
        if z is None:
            return None
        if z["cands"] and not z["lost"]:
            vs = self.variants(z["sp"], z["skey"])
            pos = None
            for c, off, bx, by in self._best(z):
                xs, ys, valid, exit_, lin = vs[c]
                a = z["age"] + off + k
                if a < valid and a < len(xs):
                    p = (bx + xs[a], by + ys[a])
                elif exit_ and a >= len(xs):
                    p = "gone"
                elif lin is not None and z["age"] + off >= lin and k <= LIN_MAX:
                    p = (z["last"][0] + z["v"][0] * k, z["last"][1] + z["v"][1] * k)
                else:
                    return None
                if pos is None:
                    pos = p
                elif pos != p:
                    return None                 # 候補どうしで違う
            return pos
        if k <= LIN_MAX and z["lost"]:
            return (z["last"][0] + z["v"][0] * k, z["last"][1] + z["v"][1] * k)
        return None

    def predict_seq(self, slot, n):
        """[predict(slot, 1), predict(slot, 2), ...]。n 個まで。分からなくなる手前まで、"gone" ならそれを最後に終わる。
        predict を順に呼ぶのと同じ結果で、候補の表を 1 回だけ引く（2026-12-23）"""
        z = self.track.get(slot)
        if z is None:
            return []
        lx, ly = z["last"]
        dx, dy = z["v"]
        if not z["cands"] or z["lost"]:
            return [(lx + dx * k, ly + dy * k) for k in range(1, min(n, LIN_MAX) + 1)] if z["lost"] else []
        vs = self.variants(z["sp"], z["skey"])
        out = None
        for c, off, bx, by in self._best(z):
            xs, ys, valid, exit_, lin = vs[c]
            a0 = z["age"] + off
            m = n if out is None else len(out)
            seq = [(bx + X, by + Y) for X, Y in zip(xs[a0 + 1:min(valid, a0 + m + 1)], ys[a0 + 1:min(valid, a0 + m + 1)])]
            while len(seq) < m:
                k = len(seq) + 1
                if exit_ and a0 + k >= len(xs):
                    seq.append("gone")
                    break
                if lin is None or a0 < lin or k > LIN_MAX:
                    break
                seq.append((lx + dx * k, ly + dy * k))
            if out is None:
                out = seq
            else:                               # 候補どうしで違うところの手前まで
                j = 0
                while j < len(seq) and j < len(out) and seq[j] == out[j]:
                    j += 1
                out = out[:j]
        return out or []

    def exit_in(self, slot):
        """枠 slot のザコが画面から出ていなくなるまでのフレーム数（分からなければ None）"""
        z = self.track.get(slot)
        if z is None or not z["cands"] or z["lost"]:
            return None
        vs = self.variants(z["sp"], z["skey"])
        ends = set()
        for c, off, _, _ in self._best(z):
            xs, ys, valid, exit_, lin = vs[c]
            if not exit_:
                return None
            ends.add(len(xs) - z["age"] - off)
        return ends.pop() if len(ends) == 1 else None


# ---------------------------------------------------------------------------------------------
# 残ったザコを撃って片付ける（パーフェクトを逃したとき・編隊が欠けているとき）

SHOT_OBJS = (0x5B00, 0x5C00)     # 2P の通常のショットの物体（同時に 2 発まで）
SHOT_Y0 = 0x2C0                  # ショットは、A を押したフレームに自機の Y + $2C0 に出る（その後、毎フレームショットの速さずつ上がる）
SHOT_TOP = 0xB000                # ショットは、Y がおよそここを越えると消える（シミュレーターで $A280〜$B080 まで見えた。遅めに見積もる）
FIELD_X = (0x9800, 0xD000)       # 2P の自機が動ける X の範囲（tss_p2_agent.FIELD_X と同じ）
FIELD_Y = (0x5000, 0xA000)       # 同じく Y


def zako_half(level):
    """編隊ザコの当たり判定の箱の半幅（レベル 0〜4 で $300〜$500。docs/zako_and_blasts.md の 2 章）"""
    return 0x300 + 0x80 * min(max(level, 0), 4)


class ZakoClear:
    """表（ZakoPaths）で引いたザコの先の位置から、撃って倒す相手・撃つ位置・撃つ時刻を選ぶ。

    撃つ相手は、倒したときに編隊が終わる時刻（最後のザコがいなくなる時刻）の見込みが、いちばん早くなるもの:
      - 相手ごとに、初めて当てられる時刻 th（そのときのザコの X へ、自機の移動の速さで間に合い、ショットが届く最初の時刻）と、
        倒れる時刻（th + (当てる回数 - 1) × SHOT_GAP）を出す。
      - 倒れたザコの爆風が届くザコも倒れるものとして、連爆をたどる（爆風は 9〜11 フレーム目に大きい箱、12〜29 フレーム目に
        小さい箱。もとのザコの半分の速さで動く。威力 = もとのレベル + 1 がザコの体力以上なら倒れる。docs/zako_and_blasts.md の 4 章）。
      - 残ったザコは、表で分かる画面から出ていく時刻（分からなければ LATE_END）までいるものとして、編隊が終わる時刻を見込む。
      - 連爆でオーブも倒れる相手を、ほかのどの相手よりも先に選ぶ（フィーバーが始まる。ORB_FIRST。オーブはショットでは倒れず、
        ふだんの動きの間に逃がすと、フィーバーを取り逃す）。間に合う相手の中に、そういう相手がなければ、編隊が終わる見込みで選ぶ。
    撃つ位置は、その相手に初めて当てられる時刻のザコの X と、撃つ高さ（今の高さ、またはザコの SHOOT_DY 下。SHOOT_Y_MAX まで。
    同じ時刻に当てられるなら、上下に動く量の少ない方）。向かう高さは、それより低くなければ、そのときのザコの STAND_DY 下
    （SHOOT_Y_MAX まで。近くから撃つほど早く当たり、次の相手にも早く当てられる）。
    撃つ瞬間は、今撃ったショットが、撃てるザコに当たると表から分かるときだけ（fire_now）。

    表で分からなくなった先（自機の位置で動きが変わる経路の、分かれた後など）は、分かっている最後の 2 フレームの移動量で
    LIN_EXTEND フレームまでまっすぐ延ばす"""

    H = 100                      # 何フレーム先まで探すか
    SHOT_LOOK = 60               # 撃つ瞬間の判断で、ショットを何フレーム先まで追うか
    HIT_X = 0x100                # ショットの当たり判定の半幅（ザコの箱の半幅に足す。少し狭めにとる）
    HIT_Y = 0x300                # 同じく縦（ショットは 1 フレームに $2C0 以上進むので、すり抜けない幅）
    MIN_UP = 0x800               # 自機よりこれ以上高いザコだけを撃つ（低いザコは避けるだけ）
    SHOOT_DY = (0x1800, 0x2800)  # 今の高さのほかに、ザコのこれだけ下からも撃つ（近くから撃つと早く当たり、下へ逃げられない）
    SHOOT_Y_MAX = 0x7800         # 撃つ高さの上限（上へ行きすぎない。次の編隊は上から来て、待つ位置は下の方）
    STAND_DY = 0x1C00            # 向かう高さ: 撃つ相手のこれだけ下（tss_p2_agent の CHASE_BELOW と同じ）
    SAFE = 0x800                 # 撃つ位置の安全: 撃つ少し前から当たる少し後まで、ザコの箱からこれだけ離れていること
    SAFE_PRE, SAFE_POST = 4, 6   # その期間（撃つ時刻の何フレーム前から、当たる時刻の何フレーム後まで）
    SAFE_TRIES = 12              # 1 匹の相手について、安全を確かめる撃つ位置の数の上限（それを超えたら、その相手はあきらめる）
    LATE_END = 600               # 出ていく時刻が分からないザコは、この先まで残るものとする
    LIN_EXTEND = 20              # 表で分からなくなった先を、まっすぐ延ばすフレーム数
    SHOT_GAP = 4                 # 同じザコに続けて当てる間隔（フレーム。押して放すのと、同時に 2 発までの分）
    # オーブを先に（ORB_FIRST。--no-orb-first で止める。2026-12-20）: 記録 7 本（12/18・12/19）で、2P に出たオーブ 40 個のうち
    # 7 個を逃がしていた（1P の人は 47 個のうち 2 個）。7 個とも、手順をやめた・始めなかった・失敗した後のふだんの動きの間だった。
    # 前は ORB_BONUS（編隊が終わる見込みを 60 フレーム早く見る）だけで、編隊を早く終わらせる相手を選んでいた。
    # 比べるときの見込みの組の最初を、連爆でオーブも倒れる相手 0・ほかの間に合う相手 1・間に合わない相手 2 にして、
    # オーブを倒せる相手を先に選ぶ（今の相手を続ける・切り替えを待つ決まりも、同じ組の中でだけ働く）
    ORB_FIRST = True
    ORB_BONUS = 60               # ORB_FIRST = False のとき: 連爆でオーブも倒れるなら、編隊が終わる見込みからこれだけ引いて比べる
    # 撃つ相手を続ける（2026-12-17）: 毎フレーム相手を選び直すと、見込みが同じ相手どうしや、余裕 0 フレームで間に合う相手が
    # 1 フレームごとに入れ替わり、目標の X が左右に往復していた（シミュレーターで片付けの 8700 フレームのうち、X が 16 ドット
    # 以上跳んだのが 175 回、3 フレーム以内の往復が 29 回）。新しく選ぶ相手には KEEP_SLACK フレームの余裕を求め、
    # 今の相手は KEEP_LATE フレーム遅れても間に合うものとして、編隊が終わる見込みが KEEP_MARGIN フレーム以内なら続ける。
    # 今の相手は、前に決めた当たる時刻のまま見込みを出す（当たる時刻を毎フレーム選び直すと、自機の動きで当たる時刻が変わり、
    # 連爆の見込みが 20 フレーム以上ぶれて、相手どうしが入れ替わり続けた。間に合わない相手へ寄るときも同じ）
    KEEP_SLACK = 2               # 新しく選ぶ相手に求める余裕（移動にかかるフレーム数が、撃つ時刻よりこれだけ早いこと）
    KEEP_LATE = 2                # 今の相手は、これだけ遅れても間に合うものとする
    KEEP_MARGIN = 8              # 今の相手の見込みが、いちばん良い相手よりこれだけ遅くても続ける（間に合わない相手へ寄るときも同じ）
    # 目標を切り替える前に確かめる（2026-12-17）: 上の決まりを入れても、今の相手が間に合うかどうかの境目を行き来したり、
    # 連爆の見込みが予測の変化で跳んだりして、3 フレーム以内に目標が往復することが残っていた（6 通りの試験で 13 回）。
    # ほかの相手が SWITCH_CONFIRM フレーム続けていちばん良いとき、または今の相手に SWITCH_CONFIRM フレーム続けて当てられない
    # ときに切り替える。今の相手がいなくなった（倒れた・画面から出た）ときは、すぐ切り替える。撃つかどうかは fire_now で
    # 毎フレーム決めるので、撃つ機会は減らない
    SWITCH_CONFIRM = 2
    # ショットの物体に空きがないとき、ほかの相手は、空くまでを撃つ時刻にしない（今の相手には使わない: 今あるショットは今の相手へ
    # 撃ったもので、当たれば空く。今の相手にも使うと、ショットが当たって空くたびに見込みが跳び、目標が往復した）
    SHOT_WAIT = True
    BIG = (0xB00, 0xE00, 0x1000, 0x1100, 0x1280)   # 爆風の大きい箱の半幅（もとのレベル 0〜4）
    SMALL = (0x400, 0x800, 0x900, 0xC00, 0x1000)    # 小さい箱

    def __init__(self, zp: ZakoPaths):
        self.zp = zp
        self.preds = {}
        self.tg = []
        self.info = {}
        self.cur = None           # 今の撃つ相手（枠, 追い始めた時刻, 当たる時刻）。枠が別のザコに使われたら別の相手
        self.last = None          # 前のフレームに返した plan の結果
        self.pend = None          # 切り替えを待っている相手（枠, いちばん良かったフレーム数）
        self.miss = 0             # 今の相手に当てられないフレームが続いた数
        self.shot_ys = []         # 画面にあるショットの Y（ショットの物体に空きがなければ、空く時刻をこれから見積もる）
        self.fire_from = 1        # 撃てるいちばん早い時刻（plan で決める）
        self.wall = None          # ショットを遮るボスの範囲 (左, 右, 下, 上)（tss_p2_agent.Agent._boss_wall）。いなければ None

    def _walled(self, x, y, zy):
        """高さ y から真上に撃ったショット（X = x）が、高さ zy のザコに届く前に、ボスに当たるか"""
        w = self.wall
        return w is not None and w[0] <= x <= w[1] and y < w[3] and zy > w[2]

    def update(self, ram):
        """このフレームの各ザコの先の位置を引いておく: preds[枠] = [1 フレーム先, 2 フレーム先, …]（分からなくなるところまで。
        いなくなる先は "gone"）。info[枠] = (種類, 泡の状態, レベル, 体力, 箱の半幅)"""
        self.preds, self.info, self.tg = {}, {}, []
        self.shot_ys = [struct.unpack(">H", bytes(ram[a:a + 2]))[0] for a in SHOT_OBJS if ram[a + 0x28]]
        for i in range(30):
            o = P2F + i * 0x100
            if not ram[o + 0x28] or ram[o + 0x7B] not in ZAKO_KINDS:
                continue
            kind, bub, lv, hp = ram[o + 0x7B], ram[o + 0x7C], ram[o + 0x7A], ram[o + 0x90]
            self.info[i] = (kind, bub, lv, hp, zako_half(lv))
            seq = self.zp.predict_seq(i, self.H)
            if seq and seq[-1] != "gone" and len(seq) < self.H:
                # 分からなくなった先を、最後の 2 フレームの移動量（なければ今の移動量）でまっすぐ延ばす
                z = self.zp.track.get(i)
                if len(seq) >= 2:
                    vx, vy = seq[-1][0] - seq[-2][0], seq[-1][1] - seq[-2][1]
                elif z is not None:
                    vx, vy = z["v"]
                else:
                    vx = vy = 0
                x, y = seq[-1]
                for k in range(1, min(self.LIN_EXTEND, self.H - len(seq)) + 1):
                    seq.append((x + vx * k, y + vy * k))
            elif not seq:
                z = self.zp.track.get(i)
                if z is not None:
                    x, y = z["last"]
                    vx, vy = z["v"]
                    seq = [(x + vx * k, y + vy * k) for k in range(1, self.LIN_EXTEND + 1)]
            self.preds[i] = seq
            if kind == 1 or (kind == 2 and bub == 1):
                # 撃って倒せるザコ（泡ザコは泡を割る 1 発を足す。泡が割れている最中・オーブは撃っても効かない）
                self.tg.append((i, hp + (1 if kind == 2 else 0), zako_half(lv)))

    def _pos(self, i, k):
        seq = self.preds.get(i, ())
        if k < 1 or k > len(seq):
            return None
        return seq[k - 1]

    def fire_now(self, px, py, vs):
        """今 A を押して出るショット（自機の X、自機の Y + SHOT_Y0）が、撃てるザコに当たると分かるか"""
        for i, _, half in self.tg:
            seq = self.preds.get(i, ())
            for j in range(min(self.SHOT_LOOK, len(seq))):
                p = seq[j]
                if p == "gone":
                    break
                sy = py + SHOT_Y0 + vs * j
                if sy > p[1] + half + self.HIT_Y:
                    break
                if abs(p[0] - px) <= half + self.HIT_X and abs(p[1] - sy) <= half + self.HIT_Y:
                    if self._walled(px, py, p[1]):
                        break
                    return True
        return False

    def first_hit(self, i, half, px, py, vm, vs, slack=0, only_th=None, fire_from=1):
        """枠 i のザコに初めて当てられる (当たる時刻 th, 撃つ時刻 tf, 撃つ X, 遅れ, 向かう Y)。
        間に合う時刻がなければ、遅れ（移動にかかるフレーム数 - 撃つ時刻）がいちばん小さい時刻（遅れ > 0）。どちらもなければ None。
        slack: 間に合うとみなすのに求める余裕のフレーム数（負なら、その分の遅れまで間に合うとみなす。遅れは 0 として返す）。
        余裕のある時刻がなければ、余裕が足りなくても間に合う最初の時刻。only_th: この当たる時刻だけを調べる。
        fire_from: 撃てるいちばん早い時刻（これより早く撃つ時刻は調べない）"""
        seq = self.preds.get(i, ())
        late = tight = None
        vm = max(1, vm)
        tries = 0
        for th in (range(1, len(seq) + 1) if only_th is None else (only_th,) if 1 <= only_th <= len(seq) else ()):
            p = seq[th - 1]
            if p == "gone":
                break
            zx, zy = p
            if not (FIELD_X[0] <= zx <= FIELD_X[1]):
                continue
            rx = -(-max(0, abs(zx - px) - half) // vm)       # 横に動くフレーム数
            hs = [min(py, self.SHOOT_Y_MAX)] + [min(max(zy - dy, FIELD_Y[0]), self.SHOOT_Y_MAX) for dy in self.SHOOT_DY]
            hs.sort(key=lambda y: abs(y - py))
            for y in hs:
                if zy - y < self.MIN_UP:
                    continue
                if self._walled(zx, y, zy):
                    continue                    # ボスに遮られて届かない
                j = max(0, -(-(zy - half - self.HIT_Y - y - SHOT_Y0) // vs))   # ショットが届くまでのフレーム数
                tf = th - j
                if tf < fire_from:
                    continue                    # ショットの物体に空きがない（今あるショットが消えるまで撃てない）
                d = max(rx, -(-abs(y - py) // vm)) - tf
                if d <= max(0, -slack):
                    tries += 1
                    if tries > self.SAFE_TRIES:
                        return tight or late
                    if not self._safe_at(i, zx, y, tf, th):
                        continue                # 撃つ位置にザコが降りてくる（そこには行けない・行くと危ない）
                    hit = (th, tf, zx, 0, max(y, min(zy - self.STAND_DY, self.SHOOT_Y_MAX)))
                    if d <= -slack:
                        return hit
                    if tight is None:
                        tight = hit             # 余裕が足りない: もっと先に余裕のある時刻がなければ、これにする
                    continue
                if late is None or d < late[3]:
                    late = (th, tf, zx, d, min(y, py))   # 間に合わない相手へ寄るときは、上へは動かない
        return tight or late

    def _safe_at(self, i, x, y, tf, th):
        """撃つ位置 (x, y) に、撃つ SAFE_PRE フレーム前から当たる SAFE_POST フレーム後まで（撃つ相手は当たるまで）とどまって、
        どのザコの箱にも SAFE より近づかないか（表で位置が分かる範囲で）"""
        lo = max(1, tf - self.SAFE_PRE) - 1
        for z, (kind, bub, lv, hp, half) in self.info.items():
            r = half + self.SAFE
            x0, x1, y0, y1 = x - r, x + r, y - r, y + r
            for p in self.preds.get(z, ())[lo:th if z == i else th + self.SAFE_POST]:
                if p == "gone":
                    break
                if x0 < p[0] < x1 and y0 < p[1] < y1:
                    return False
        return True

    def chain(self, i0, tk):
        """枠 i0 のザコが時刻 tk に倒れたとき、連爆で倒れるザコ {枠: 倒れる時刻}（表で位置が分かる範囲で）"""
        dead = {i0: tk}
        todo = [i0]
        while todo:
            a = todo.pop()
            ta = dead[a]
            pa, pb = self._pos(a, ta), self._pos(a, ta - 1)
            if pa is None or pa == "gone":
                continue
            va = (0, 0) if (pb is None or pb == "gone") else ((pa[0] - pb[0]) // 2, (pa[1] - pb[1]) // 2)
            lv = self.info[a][2]
            power = lv + 1
            for b, (kind, bub, lvb, hpb, halfb) in self.info.items():
                if b in dead or kind == 2 and bub != 0:
                    continue                    # 泡のあるザコは泡が割れるだけ
                if hpb > power:
                    continue
                for f in range(9, 30):
                    pz = self._pos(b, ta + f - 1)
                    if pz is None or pz == "gone":
                        break
                    box = self.BIG[min(lv, 4)] if f <= 11 else self.SMALL[min(lv, 4)]
                    bx, by = pa[0] + va[0] * (f - 1), pa[1] + va[1] * (f - 1)
                    if abs(pz[0] - bx) <= box + halfb and abs(pz[1] - by) <= box + halfb:
                        dead[b] = ta + f
                        todo.append(b)
                        break
        return dead

    def blast_chain(self, ram):
        """今ある爆風から続く連鎖で倒れるザコ {枠: 倒れる時刻（今から何フレーム後）}、と、全部のザコが倒れると見込めるか。
        見込み: True（全部倒れる）/ False（残るザコがある）/ None（分からない: 位置の分からないザコ・泡のあるザコがいる）"""
        dead = {}
        unknown = False
        for b, t0 in self.zp.blasts.items():
            o = P2F + b * 0x100
            if not ram[o + 0x28] or ram[o + 0x7B] != 0:
                continue
            age = self.zp.now - t0 + 1                 # 爆風の何フレーム目か
            y, x = struct.unpack(">HH", bytes(ram[o:o + 4]))
            vx, vy = struct.unpack(">hh", bytes(ram[o + 0x68:o + 0x6C]))
            lv = min(ram[o + 0x7A], 4)
            for z, (kind, bub, lvz, hpz, halfz) in self.info.items():
                if z in dead or (kind == 2 and bub != 0) or hpz > lv + 1:
                    continue
                for f in range(max(age, 9), 30):
                    k = f - age
                    pz = obj_pos(ram, z) if k == 0 else self._pos(z, k)
                    if pz is None:
                        unknown = True
                        break
                    if pz == "gone":
                        break
                    box = self.BIG[lv] if f <= 11 else self.SMALL[lv]
                    if abs(pz[0] - (x + vx * k)) <= box + halfz and abs(pz[1] - (y + vy * k)) <= box + halfz:
                        dead[z] = k
                        break
        for z, k in list(dead.items()):
            for z2, k2 in self.chain(z, k).items():
                if z2 not in dead or k2 < dead[z2]:
                    dead[z2] = k2
        if any(kind == 2 and bub != 0 for kind, bub, _, _, _ in self.info.values()):
            unknown = True
        rest = [z for z in self.info if z not in dead]
        return dead, (None if unknown and rest else not rest)

    def plan(self, px, py, vm, vs):
        """撃つ相手と位置: (枠, 撃つ X, 撃つ時刻 tf, 当たる時刻 th, 編隊が終わる見込み, 連爆で倒れる数, 撃つ Y) か None。
        どの相手にも間に合わないときは、間に合わなさのいちばん小さい相手の (枠, X, None, th, None, 0, Y)（そこへ寄っておく）。
        vm: 自機の 1 フレームの移動量、vs: ショットの 1 フレームの上向きの速さ"""
        ends = {}
        for i in self.info:
            ex = self.zp.exit_in(i)
            ends[i] = ex if ex is not None else self.LATE_END
        cur = None
        if self.cur is not None:
            z = self.zp.track.get(self.cur[0])
            if z is not None and z["t0"] == self.cur[1]:
                cur = self.cur[0]
        now = self.zp.now
        # 撃てるいちばん早い時刻: ショットの物体に空きがなければ、いちばん早く消えるショットが消えた次のフレーム
        self.fire_from = 1
        if self.SHOT_WAIT and len(self.shot_ys) >= len(SHOT_OBJS):
            self.fire_from = 1 + min(max(0, -(-(SHOT_TOP - y) // max(1, vs))) for y in self.shot_ys) + 1
        def score(i, need, h):
            th, tf, zx, late, zy = h
            if late > 0:
                # 今からでは間に合わない: 間に合わなさのいちばん小さい相手の位置へ寄っておく（撃つ予定は立てない）
                return (2, late, th), (i, zx, None, th, None, 0, zy)
            tk = th + (need - 1) * self.SHOT_GAP
            dead = self.chain(i, tk)
            end = max([t for t in dead.values()] + [e for j, e in ends.items() if j not in dead])
            orb = any(self.info[j][0] == 3 for j in dead)
            if orb and not self.ORB_FIRST:
                end -= self.ORB_BONUS
            return (0 if orb and self.ORB_FIRST else 1, end, tk), (i, zx, tf, th, end, len(dead), zy)

        best = keep = None
        for i, need, half in self.tg:
            if i == cur:
                # 今の相手: 前に決めた当たる時刻と、選び直した時刻の、見込みの良い方（前に決めた時刻だけで比べると、
                # もっと早く当てられるようになったときに、ほかの相手より悪く見えて入れ替わる）
                hs = [self.first_hit(i, half, px, py, vm, vs, slack=-self.KEEP_LATE, only_th=self.cur[2] - now),
                      self.first_hit(i, half, px, py, vm, vs, slack=-self.KEEP_LATE)]
            else:
                hs = [self.first_hit(i, half, px, py, vm, vs, slack=self.KEEP_SLACK, fire_from=self.fire_from)]
            cs = [score(i, need, h) for h in hs if h is not None]
            if not cs:
                continue
            cand = min(cs, key=lambda c: c[0])
            if i == cur and hs[0] is not None and cs[0] is not cand and cs[0][0][0] == cand[0][0] \
                    and cs[0][0][1] <= cand[0][1] + self.KEEP_MARGIN:
                # 同じ相手でも、前に決めた当たる時刻の見込みとの差が小さいなら、その時刻の位置へ向かい続ける（ほかの相手とは
                # 良い方の見込みで比べる。間に合わない相手へ寄るときに、寄る先が 2 つの時刻の間で入れ替わり続けていた）
                cand = (cand[0], cs[0][1])
            if best is None or cand[0] < best[0]:
                best = cand
            if i == cur:
                keep = cand
        if keep is not None and best is not keep and keep[0][0] == best[0][0] and keep[0][1] <= best[0][1] + self.KEEP_MARGIN:
            best = keep              # 今の相手を続ける（見込みの差が小さいなら選び直さない）
        if cur is not None and best is not None and best[1][0] != cur:
            if keep is not None:
                # ほかの相手がいちばん良い: SWITCH_CONFIRM フレーム続いたら切り替える
                n = self.pend[1] + 1 if self.pend is not None and self.pend[0] == best[1][0] else 1
                self.pend = (best[1][0], n)
                self.miss = 0
                if n < self.SWITCH_CONFIRM:
                    best = keep
            else:
                # 今の相手に当てられない: SWITCH_CONFIRM フレーム続くまでは、前の目標のまま
                self.miss += 1
                if self.miss < self.SWITCH_CONFIRM and self.last is not None and self.last[0] == cur:
                    return self.last
        if best is None or best[1][0] == cur:
            self.pend = None
        if best is None or best[1][0] != cur or keep is not None:
            self.miss = 0
        if best is None:
            self.cur = self.last = None
            self.orb_aim = False
            return None
        i = best[1][0]
        z = self.zp.track.get(i)
        self.cur = (i, z["t0"], now + best[1][3]) if z is not None else None
        self.last = best[1]
        self.orb_aim = best[0][0] == 0      # 連爆でオーブも倒れる相手を選んだか
        return best[1]


def main():
    ap = argparse.ArgumentParser(description="編隊ザコの組ごとの動き（経路）の表")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="シミュレーターで経路の表を作る")
    b.add_argument("--rom", required=True)
    b.add_argument("--bios", default=None)
    b.add_argument("--jobs", type=int, default=1)
    b.add_argument("--speeds", default=None, help="速さを限る（例 14,20）")
    b.add_argument("--scripts", default=None, help="台本を限る（例 5,18）")
    b.add_argument("-o", "--out", default=PATHS_FILE)
    i = sub.add_parser("info", help="表の中身の一覧")
    i.add_argument("file", nargs="?", default=PATHS_FILE)
    a = ap.parse_args()
    {"build": cmd_build, "info": cmd_info}[a.cmd](a)


if __name__ == "__main__":
    main()
