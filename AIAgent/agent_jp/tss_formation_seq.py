#!/usr/bin/env python3
"""
Twinkle Star Sprites  次の編隊の予測（出た編隊の記録から、次の編隊と向きの候補を絞り込む）

ゲームの決まり（P ROM の解析）:
  - 台本 0〜31 は 4 つずつ 8 グループ（グループ g = 台本 4g〜4g+3）。
  - グループの中: 4 つの台本を並べ替えて順に使い、使い切ったら並べ替え直す（$02B018）。
  - グループの順番: ラウンド開始直後の 8 編隊は、8 種類の決まった順番（$02BD72）から 1 つ。
    9 編隊目からは、グループ 2〜7 を並べ替えて 6 つずつ使う（$02AFC2）。
  - 泡の特殊編隊（台本 32〜39）は警告で出て、上の順番を進めない。オーブ入りの警告編隊は順番を進める。
  - 向き（$x50C）は、泡も含めた編隊ごとに 0, 1, 0, 1 …と交互（ラウンド最初の編隊が 0）。
  - 警告: カウンタ（$x250）が編隊ごとに 1 減り、0 から減らそうとすると警告。そのとき 4〜12 に設定し直す。
    フィーバー中（$x252≠0）は減らない。前の編隊がパーフェクトだと、さらに 1 減る（0 で止まる）。
    警告のとき、1/2 で泡の特殊編隊（4 種類から 1 つ）、1/2 でオーブ入りの通常の編隊。

予測の方法は 2 つ:
  1. rules: 上の決まりだけを使う（どの乱数が出たかは分からないものとして、残りの候補を同じ確率とする）。
  2. seed : 乱数まで再現する。乱数は BIOS の 256 バイトの表（$C04200）を順に読むだけで、
     ラウンド開始時の読み出し位置（$3924 の 1 バイト）が決まれば、編隊の並びも警告の中身もすべて決まる。
     そこで 256 通りの位置を全部試し、出た編隊と合わないものを消していく。
     ふつうは 1〜2 編隊で 1 通りに決まり、以後は次の編隊が確定する（警告の時期は、パーフェクトと
     フィーバーの有無で変わるので、それも記録から追う）。
  1P と 2P は同じ乱数の位置から始まるので、通常の編隊（泡を除く）の並びは両者で同じ。
  どちらかの記録が先に進んでいれば、もう一方の次の編隊はそれで分かる。

使い方:
    from tss_formation_seq import SeqTracker
    tr = SeqTracker()
    tr.update(ram)                 # 毎フレーム（64KB の RAM、$100000〜）
    p = tr.predict(side=1)         # 2P の次の編隊: {"dir":…, "warn":…, "cands":[(sc, prob), …], "mode":…}

    python3 tss_formation_seq.py rec/*.tssrec      # 記録で、予測が当たったかを確かめる
"""
import sys
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

# BIOS の乱数表（$C04200〜$C042FF、68000 から見た並び）。Neo Geo の BIOS はどれも同じ。
BIOS_RAND = bytes.fromhex(
    "efd4466690a010d7f04b28d8f6f85b56d9479a5fc65aed982aeec0f5ccd0b9a1"
    "c571d5dda6c485ac25686db0df7a03eca219293b9f220bb33007d66454310d45"
    "0ee3b726ada98f4fc1e693b214212ea7af73759d67e1d336bb694880819e861f"
    "defbf99b94fe8a34fd921283022fe249f11801a87dea7884d22023b14a591558"
    "4c00b5f72c32654113725311883fbd3752a505768d63577ce8b63d6c2b97c738"
    "1ef355a443e7277b77cdc2066e5daacf1acabae0ff50fa6acbce35f47f42db16"
    "0ce97e09620a956f74916151c317dad1bf3a5cb40fdc084da399b85e8b3c7096"
    "ae2d1d9c894e24821c1b44abc93e60e48c046bbe79403933f287ebc8e5fcbc8e")

GROUP_SCRIPTS = [[4 * g + i for i in range(4)] for g in range(8)]      # $011626
FIRST8 = [                                                               # $02BD72
    [0, 1, 2, 1, 0, 2, 1, 2],
    [1, 0, 1, 0, 2, 3, 1, 0],
    [0, 1, 0, 2, 1, 0, 2, 1],
    [1, 2, 0, 1, 0, 2, 2, 1],
    [0, 2, 1, 0, 1, 1, 0, 2],
    [0, 0, 1, 1, 0, 2, 3, 1],
    [1, 2, 1, 0, 2, 0, 1, 3],
    [1, 0, 0, 2, 1, 0, 2, 0],
]
BUBBLE_KINDS = 4            # 台本 32〜35 と 36〜39 は同じ中身

# RAM（$100000 からのずれ）。1P = $C000 + …、2P = $D000 + …
SIDE_BASE = (0xC000, 0xD000)
O_STATE, O_SCRIPT, O_DIR, O_SPAWNED, O_CHAIN = 0x50A, 0x509, 0x50C, 0x50E, 0x50F
O_FEVER_T = 0x252
O_GRPIDX = 0x508


# ---------------------------------------------------------------------------
# 乱数と編隊の並びの再現
# ---------------------------------------------------------------------------
class TableRng:
    """$00CCD6 など: 表を 1 バイトずつ読み、0〜n に入るまで読み直す（上位ビットは落とす）。"""
    __slots__ = ("i",)

    def __init__(self, idx: int):
        self.i = idx & 0xFF

    def rand(self, n: int) -> int:
        mask = (1 << n.bit_length()) - 1
        while True:
            v = BIOS_RAND[self.i] & mask
            self.i = (self.i + 1) & 0xFF
            if v <= n:
                return v


def _seed_pair(k: int) -> Tuple[int, int]:
    """ラウンド開始時（$016B2A）: $00CCA2 で 0〜255 を 2 つ読む。1 つ目が編隊用、2 つ目が警告用の位置。"""
    return BIOS_RAND[k & 0xFF], BIOS_RAND[(k + 1) & 0xFF]


class MainSeq:
    """1 つの乱数位置から、通常の編隊（泡を除く）の並びを再現する。"""

    def __init__(self, seed: int):
        self.rng = TableRng(seed)
        self.lst = list(FIRST8[self.rng.rand(7)])
        self.perm = [None] * 8
        self.cnt = [0] * 8
        for g in range(7, -1, -1):
            self._shuffle_group(g)
        self.c0 = self.rng.rand(8) + 4          # 警告までのカウンタの初期値（$016C8A）
        self.pos = 0
        self.out: List[int] = []

    def _shuffle_group(self, g):
        a = list(GROUP_SCRIPTS[g])
        for d1 in range(3, -1, -1):
            j = self.rng.rand(d1)
            a[j], a[d1] = a[d1], a[j]
        self.perm[g] = a
        self.cnt[g] = 0

    def _shuffle_list(self):
        a = [2, 3, 4, 5, 6, 7]
        for d1 in range(5, -1, -1):
            j = self.rng.rand(d1)
            a[j], a[d1] = a[d1], a[j]
        self.lst = a
        self.pos = 0

    def _next(self) -> int:
        g = self.lst[self.pos]
        s = self.perm[g][self.cnt[g]]
        self.cnt[g] += 1
        if self.cnt[g] > 3:
            self._shuffle_group(g)
        self.pos += 1
        if self.pos >= len(self.lst):
            self._shuffle_list()
        return s

    def get(self, n: int) -> int:
        while len(self.out) <= n:
            self.out.append(self._next())
        return self.out[n]


class WarnSeq:
    """警告用の乱数（$00CD10 / $00CD84）: 警告ごとに (カウンタ, 泡か, 泡の種類 or オーブのザコ)。"""

    def __init__(self, seed: int):
        self.rng = TableRng(seed)
        self.out = []

    def get(self, n: int):
        while len(self.out) <= n:
            c = self.rng.rand(8) + 4
            if self.rng.rand(1) == 0:
                self.out.append((c, True, 32 + self.rng.rand(7)))
            else:
                self.out.append((c, False, self.rng.rand(3)))
        return self.out[n]


# ---------------------------------------------------------------------------
# 観測した 1 つの編隊の出現
# ---------------------------------------------------------------------------
class Spawn:
    __slots__ = ("script", "dir", "warn", "fever", "perfect_prev", "t")

    def __init__(self, script, dir_, warn, fever, perfect_prev, t=0):
        self.script, self.dir, self.warn = script, dir_, warn
        self.fever, self.perfect_prev, self.t = fever, perfect_prev, t

    @property
    def bubble(self):
        return self.script >= 32

    def __repr__(self):
        f = ("W" if self.warn else "") + ("F" if self.fever else "") + ("P" if self.perfect_prev else "")
        return "%d/%d%s" % (self.script, self.dir, ("[" + f + "]") if f else "")


# ---------------------------------------------------------------------------
# 決まりだけを使う予測（rules）
# ---------------------------------------------------------------------------
def rule_group_dist(groups: List[int]) -> Dict[int, float]:
    """通常の編隊のグループの並び（観測順）から、次のグループの確率。"""
    n = len(groups)
    if n < 8:
        ok = [t for t in FIRST8 if t[:n] == groups]
        if not ok:
            return {}
        c = Counter(t[n] for t in ok)
        return {g: v / len(ok) for g, v in c.items()}
    start = 8 + 6 * ((n - 8) // 6)
    used = set(groups[start:n])
    rest = [g for g in range(2, 8) if g not in used]
    return {g: 1 / len(rest) for g in rest} if rest else {}


def rule_script_dist(hist: List[int]) -> Dict[int, float]:
    """通常の編隊の台本の並びから、次の台本の確率。"""
    groups = [s // 4 for s in hist]
    out: Dict[int, float] = {}
    for g, pg in rule_group_dist(groups).items():
        uses = [s for s in hist if s // 4 == g]
        k = len(uses) % 4
        cur = set(uses[len(uses) - k:]) if k else set()
        rest = [s for s in GROUP_SCRIPTS[g] if s not in cur]
        for s in rest:
            out[s] = out.get(s, 0) + pg / len(rest)
    return out


def rule_warn_prob(spawns: List[Spawn], fever_next=False) -> float:
    """警告のカウンタを確率で追い、次の編隊が警告になる確率を出す。"""
    dist = {c: 1 / 9 for c in range(4, 13)}
    for sp in spawns:
        nd = defaultdict(float)
        for c, p in dist.items():
            if sp.fever:
                if sp.warn:
                    continue
                nd[c] += p
            elif c == 0:
                if not sp.warn:
                    continue
                for c2 in range(4, 13):
                    nd[c2] += p / 9
            else:
                if sp.warn:
                    continue
                nd[c - 1] += p
        if sp.perfect_prev:
            d2 = defaultdict(float)
            for c, p in nd.items():
                d2[max(0, c - 1)] += p
            nd = d2
        tot = sum(nd.values())
        if tot <= 0:                                    # 観測と合わない（取りこぼしなど）: やり直す
            dist = {c: 1 / 9 for c in range(4, 13)}
            continue
        dist = {c: p / tot for c, p in nd.items()}
    if fever_next:
        return 0.0
    return dist.get(0, 0.0)


# ---------------------------------------------------------------------------
# 乱数まで再現する予測（seed）
# ---------------------------------------------------------------------------
class Hyp:
    """1 つの乱数位置 k の仮説。両方の側の進み具合を持つ。"""
    __slots__ = ("k", "main", "warn", "c", "nmain", "nwarn")

    def __init__(self, k):
        self.k = k
        sm, sw = _seed_pair(k)
        self.main = (MainSeq(sm), MainSeq(sm))           # 両側とも同じ位置から（別々に進む）
        self.warn = (WarnSeq(sw), WarnSeq(sw))
        c0 = self.main[0].c0
        self.c = [c0, c0]
        self.nmain = [0, 0]
        self.nwarn = [0, 0]

    def step(self, side: int, sp: Spawn) -> bool:
        """観測した出現と合えば、状態を進めて True。"""
        warn_now = False
        if not sp.fever:
            if self.c[side] == 0:
                warn_now = True
            else:
                self.c[side] -= 1
        if warn_now != sp.warn:
            return False
        if warn_now:
            c, bub, val = self.warn[side].get(self.nwarn[side])
            self.nwarn[side] += 1
            self.c[side] = c
            if bub != sp.bubble:
                return False
            if bub and (val - 32) % BUBBLE_KINDS != (sp.script - 32) % BUBBLE_KINDS:
                return False
        if not sp.bubble:
            if self.main[side].get(self.nmain[side]) != sp.script:
                return False
            self.nmain[side] += 1
        if sp.perfect_prev:
            self.c[side] = max(0, self.c[side] - 1)
        return True

    def predict(self, side: int, fever: bool):
        """次の出現: (警告か, 泡か, 台本 or 泡の種類)。フィーバー中はカウンタが減らない。"""
        if not fever and self.c[side] == 0:
            c, bub, val = self.warn[side].get(self.nwarn[side])
            if bub:
                return True, True, val
            return True, False, self.main[side].get(self.nmain[side])
        return False, False, self.main[side].get(self.nmain[side])


class SeqTracker:
    """両方の側の編隊の出現を見張り、次の編隊を予測する。"""

    def __init__(self, use_seed=True, verbose=False):
        self.use_seed = use_seed
        self.verbose = verbose
        self.reset(synced=False)
        self.hyps = []

    def reset(self, synced=True):
        self.synced = synced                  # ラウンドの始めから見ているか（途中から見始めたときは乱数の再現をしない）
        self.spawns: List[List[Spawn]] = [[], []]
        self.hyps = [Hyp(k) for k in range(256)] if self.use_seed else []
        self.seed_lost = False
        self.prev_state = [None, None]
        self.prev_chain = [(0, 0), (0, 0)]
        self.warn_seen = [False, False]
        self.events: List[Tuple[int, Spawn]] = []

    # ---- 観測 ----
    def update(self, ram: bytes, t: int = 0) -> List[Tuple[int, Spawn]]:
        """毎フレーム呼ぶ。この呼び出しで見つかった出現 [(side, Spawn)] を返す。"""
        new = []
        b0 = SIDE_BASE[0]
        # ラウンド開始（$02AC6E）: 状態 1・グループの位置 0・台本 $FF
        if ram[b0 + O_SCRIPT] == 0xFF and ram[b0 + O_GRPIDX] == 0 and (self.spawns[0] or not self.synced):
            self.reset()
        for side in (0, 1):
            b = SIDE_BASE[side]
            st = ram[b + O_STATE]
            ps = self.prev_state[side]
            if st == 3:
                self.warn_seen[side] = True
            # 次の編隊を決めると状態 2 になる（$02AE98。警告なら 3 → 2）。台本 $x509 はこの時点で決まっている
            if ps is not None and ps != 2 and st == 2 and ram[b + O_SCRIPT] != 0xFF:
                spawned, chain = self.prev_chain[side]
                perfect_prev = spawned > 0 and chain + 1 == spawned
                fever = (ram[b + O_FEVER_T] | ram[b + O_FEVER_T + 1]) != 0
                sp = Spawn(ram[b + O_SCRIPT], ram[b + O_DIR], self.warn_seen[side] or ps == 3, fever, perfect_prev, t)
                self.warn_seen[side] = False
                self._add(side, sp)
                new.append((side, sp))
            if st == 0 or st == 1:
                self.prev_chain[side] = (ram[b + O_SPAWNED], ram[b + O_CHAIN])
            self.prev_state[side] = st
        return new

    def _add(self, side: int, sp: Spawn):
        self.spawns[side].append(sp)
        self.events.append((side, sp))
        if self.hyps:
            self.hyps = [h for h in self.hyps if h.step(side, sp)]
            if not self.hyps:
                self.seed_lost = True
                if self.verbose:
                    print("[seq] 乱数の再現が観測と合わなくなりました。決まりだけの予測に切り替えます")

    # ---- 予測 ----
    def main_hist(self, side: int) -> List[int]:
        return [s.script for s in self.spawns[side] if not s.bubble]

    def predict(self, side: int, fever: bool = False) -> dict:
        """次の編隊の予測。cands は [(台本, 確率)]（泡は 32〜35 の代表で表す）、dir は向き。"""
        n_all = len(self.spawns[side])
        # 向きは編隊ごとに交互。前の編隊が見えていれば、その逆
        d = 1 - self.spawns[side][-1].dir if self.spawns[side] else n_all % 2
        res = {"dir": d, "n": n_all}
        if not self.synced:
            res.update(mode="unsynced", warn=0.0, cands=[])
            return res
        if self.hyps:
            c = Counter()
            warn = 0
            for h in self.hyps:
                w, bub, val = h.predict(side, fever)
                warn += w
                c[32 + (val - 32) % BUBBLE_KINDS if bub else val] += 1
            tot = len(self.hyps)
            res.update(mode="seed", hyps=tot, warn=warn / tot,
                       cands=sorted(((s, v / tot) for s, v in c.items()), key=lambda x: -x[1]))
            return res
        # 決まりだけ: もう一方の側が先に進んでいれば、その並びをそのまま使う
        mine, other = self.main_hist(side), self.main_hist(1 - side)
        pw = rule_warn_prob(self.spawns[side], fever)
        if len(other) > len(mine) and other[:len(mine)] == mine:
            nxt = {other[len(mine)]: 1.0}
            src = "rules+other"
        else:
            nxt = rule_script_dist(mine)
            src = "rules"
        cands = {s: p * (1 - pw / 2) for s, p in nxt.items()}
        for b in range(BUBBLE_KINDS):
            if pw > 0:
                cands[32 + b] = pw / 2 / BUBBLE_KINDS
        res.update(mode=src, warn=pw, cands=sorted(cands.items(), key=lambda x: -x[1]))
        return res

    def forecast(self, side: int, depth: int = 6) -> List[Optional[int]]:
        """seed で 1 通りに決まっているとき、この先の通常の編隊（泡を除く）を depth 個返す。"""
        if len(self.hyps) != 1:
            return []
        h = self.hyps[0]
        return [h.main[side].get(h.nmain[side] + i) for i in range(depth)]


def fmt_pred(p: dict, top: int = 6) -> str:
    cs = " ".join("%d:%.0f%%" % (s, 100 * q) for s, q in p["cands"][:top])
    more = "" if len(p["cands"]) <= top else " …(%d)" % len(p["cands"])
    extra = (" hyps=%d" % p["hyps"]) if "hyps" in p else ""
    return "dir=%d warn=%.0f%% [%s%s] (%s%s)" % (p["dir"], 100 * p["warn"], cs, more, p["mode"], extra)


# ---------------------------------------------------------------------------
# 記録で確かめる
# ---------------------------------------------------------------------------
def check_file(path: str, use_seed=True, quiet=False):
    from tss_record import read_records
    tr = SeqTracker(use_seed=use_seed)
    stats = Counter()
    preds = {0: tr.predict(0), 1: tr.predict(1)}
    t = 0
    for r in read_records(path):
        if r.ram is None:
            continue
        ram = r.ram
        nrounds = len(tr.spawns[0]) + len(tr.spawns[1])
        new = tr.update(ram, t)
        if len(tr.spawns[0]) + len(tr.spawns[1]) < nrounds:
            preds = {0: tr.predict(0), 1: tr.predict(1)}
            if not quiet:
                print("  --- ラウンド開始 ---")
        for side, sp in new:
            p = preds[side]
            key = 32 + (sp.script - 32) % BUBBLE_KINDS if sp.bubble else sp.script
            if p is not None and p["mode"] != "unsynced":
                probs = dict(p["cands"])
                pr = probs.get(key, 0.0)
                stats["n"] += 1
                stats["dir_ok"] += (p["dir"] == sp.dir)
                stats["hit_top"] += (p["cands"][0][0] == key) if p["cands"] else 0
                stats["in_cands"] += pr > 0
                stats["sure"] += pr >= 0.999
                stats["ncand"] += len(p["cands"])
                stats["mode_" + p["mode"]] += 1
                if not quiet:
                    print("  %dP #%-3d 実際 %-12s 予測 %s  →%s" % (side + 1, len(tr.spawns[side]), sp,
                          fmt_pred(p), "当たり" if pr >= 0.999 else ("候補内 %.0f%%" % (100 * pr) if pr > 0 else "外れ")))
            fever = (ram[SIDE_BASE[side] + O_FEVER_T] | ram[SIDE_BASE[side] + O_FEVER_T + 1]) != 0
            preds[side] = tr.predict(side, fever)
        t += 1
    return stats, tr


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--rules", action="store_true", help="乱数を再現せず、決まりだけで予測する")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args()
    tot = Counter()
    for f in a.files:
        print("==", f)
        st, _ = check_file(f, use_seed=not a.rules, quiet=a.quiet)
        tot.update(st)
        n = max(1, st["n"])
        print("   予測 %d 回: 向き %d / 確定して当たり %d / 候補内 %d / 1 位が当たり %d / 候補の数の平均 %.1f"
              % (st["n"], st["dir_ok"], st["sure"], st["in_cands"], st["hit_top"], st["ncand"] / n))
    if len(a.files) > 1:
        n = max(1, tot["n"])
        print("合計 %d 回: 向き %d / 確定して当たり %d / 候補内 %d / 1 位 %d / 候補の数 %.1f"
              % (tot["n"], tot["dir_ok"], tot["sure"], tot["in_cands"], tot["hit_top"], tot["ncand"] / n))


if __name__ == "__main__":
    main()
