#!/usr/bin/env python3
"""
Twinkle Star Sprites  predicting the next formation (narrowing down candidates for the next formation and its direction from the formations seen so far)

Game rules (from analysing the P ROM):
  - Scripts 0-31 form 8 groups of 4 (group g = scripts 4g to 4g+3).
  - Within a group: the 4 scripts are shuffled and used in order; when all are used, they are shuffled again ($02B018).
  - Group order: the first 8 formations after the round starts follow one of 8 fixed orders ($02BD72).
    From the 9th formation on, groups 2-7 are shuffled and used 6 at a time ($02AFC2).
  - Special bubble formations (scripts 32-39) come with a warning and do not advance the order above. Warning formations with an orb do advance it.
  - The direction ($x50C) alternates 0, 1, 0, 1 ... per formation, bubbles included (the first formation of a round is 0).
  - Warning: a counter ($x250) decreases by 1 per formation; trying to decrease it from 0 gives a warning, and it is then reset to 4-12.
    It does not decrease during fever ($x252 != 0). If the previous formation was a perfect, it decreases by 1 more (stops at 0).
    On a warning, with 1/2 a special bubble formation (one of 4 kinds), with 1/2 a normal formation with an orb.

Two prediction methods:
  1. rules: only the rules above (which random numbers came up is unknown, so the remaining candidates are equally likely).
  2. seed : reproduce the random numbers too. Random numbers are read one by one from a 256-byte table in the BIOS ($C04200),
     so once the read position at the start of the round ($3924, 1 byte) is known, the order of formations and the contents of warnings are all determined.
     All 256 positions are tried, and those that disagree with the formations seen are eliminated.
     Usually 1-2 formations narrow it to one, and from then on the next formation is certain (the timing of warnings depends on perfects
     and fevers, which are also tracked from the record).
  1P and 2P start from the same random position, so the order of normal formations (excluding bubbles) is the same for both.
  If one side's record is ahead, it tells the other side's next formation.

Usage:
    from tss_formation_seq import SeqTracker
    tr = SeqTracker()
    tr.update(ram)                 # every frame (64KB RAM from $100000)
    p = tr.predict(side=1)         # 2P's next formation: {"dir":..., "warn":..., "cands":[(sc, prob), ...], "mode":...}

    python3 tss_formation_seq.py rec/*.tssrec      # check against records whether the predictions were right
"""
import sys
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

# BIOS random table ($C04200-$C042FF, in the order seen by the 68000). The same in every Neo Geo BIOS.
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
BUBBLE_KINDS = 4            # scripts 32-35 and 36-39 have the same contents

# RAM (offset from $100000). 1P = $C000 + ..., 2P = $D000 + ...
SIDE_BASE = (0xC000, 0xD000)
O_STATE, O_SCRIPT, O_DIR, O_SPAWNED, O_CHAIN = 0x50A, 0x509, 0x50C, 0x50E, 0x50F
O_FEVER_T = 0x252
O_GRPIDX = 0x508


# ---------------------------------------------------------------------------
# Reproducing the random numbers and the formation order
# ---------------------------------------------------------------------------
class TableRng:
    """$00CCD6 etc.: read the table one byte at a time, re-reading until the value is in 0..n (upper bits dropped)."""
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
    """At round start ($016B2A): read two values 0-255 with $00CCA2. The first is the position for formations, the second for warnings."""
    return BIOS_RAND[k & 0xFF], BIOS_RAND[(k + 1) & 0xFF]


class MainSeq:
    """Reproduce the order of normal formations (excluding bubbles) from one random position."""

    def __init__(self, seed: int):
        self.rng = TableRng(seed)
        self.lst = list(FIRST8[self.rng.rand(7)])
        self.perm = [None] * 8
        self.cnt = [0] * 8
        for g in range(7, -1, -1):
            self._shuffle_group(g)
        self.c0 = self.rng.rand(8) + 4          # initial value of the counter until the warning ($016C8A)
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
    """Random numbers for warnings ($00CD10 / $00CD84): per warning, (counter, bubble?, bubble kind or orb zako)."""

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
# One observed formation appearance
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
# Prediction with the rules only (rules)
# ---------------------------------------------------------------------------
def rule_group_dist(groups: List[int]) -> Dict[int, float]:
    """Probability of the next group from the order of normal formation groups (in observed order)."""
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
    """Probability of the next script from the order of normal formation scripts."""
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
    """Track the warning counter probabilistically and give the probability that the next formation is a warning."""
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
        if tot <= 0:                                    # disagrees with observations (e.g. something missed): start over
            dist = {c: 1 / 9 for c in range(4, 13)}
            continue
        dist = {c: p / tot for c, p in nd.items()}
    if fever_next:
        return 0.0
    return dist.get(0, 0.0)


# ---------------------------------------------------------------------------
# Prediction reproducing the random numbers (seed)
# ---------------------------------------------------------------------------
class Hyp:
    """Hypothesis for one random position k. Holds the progress of both sides."""
    __slots__ = ("k", "main", "warn", "c", "nmain", "nwarn")

    def __init__(self, k):
        self.k = k
        sm, sw = _seed_pair(k)
        self.main = (MainSeq(sm), MainSeq(sm))           # both sides start from the same position (and advance separately)
        self.warn = (WarnSeq(sw), WarnSeq(sw))
        c0 = self.main[0].c0
        self.c = [c0, c0]
        self.nmain = [0, 0]
        self.nwarn = [0, 0]

    def step(self, side: int, sp: Spawn) -> bool:
        """If it agrees with the observed appearance, advance the state and return True."""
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
        """Next appearance: (warning?, bubble?, script or bubble kind). The counter does not decrease during fever."""
        if not fever and self.c[side] == 0:
            c, bub, val = self.warn[side].get(self.nwarn[side])
            if bub:
                return True, True, val
            return True, False, self.main[side].get(self.nmain[side])
        return False, False, self.main[side].get(self.nmain[side])


class SeqTracker:
    """Watch formation appearances on both sides and predict the next formation."""

    def __init__(self, use_seed=True, verbose=False):
        self.use_seed = use_seed
        self.verbose = verbose
        self.reset(synced=False)
        self.hyps = []

    def reset(self, synced=True):
        self.synced = synced                  # whether watching from the start of the round (if started midway, random numbers are not reproduced)
        self.spawns: List[List[Spawn]] = [[], []]
        self.hyps = [Hyp(k) for k in range(256)] if self.use_seed else []
        self.seed_lost = False
        self.prev_state = [None, None]
        self.prev_chain = [(0, 0), (0, 0)]
        self.warn_seen = [False, False]
        self.events: List[Tuple[int, Spawn]] = []

    # ---- observation ----
    def update(self, ram: bytes, t: int = 0) -> List[Tuple[int, Spawn]]:
        """Call every frame. Returns the appearances found in this call [(side, Spawn)]."""
        new = []
        b0 = SIDE_BASE[0]
        # Round start ($02AC6E): state 1, group position 0, script $FF
        if ram[b0 + O_SCRIPT] == 0xFF and ram[b0 + O_GRPIDX] == 0 and (self.spawns[0] or not self.synced):
            self.reset()
        for side in (0, 1):
            b = SIDE_BASE[side]
            st = ram[b + O_STATE]
            ps = self.prev_state[side]
            if st == 3:
                self.warn_seen[side] = True
            # Choosing the next formation sets state 2 ($02AE98; with a warning, 3 -> 2). Script $x509 is already set at this point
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
                    print("[seq] the random reproduction no longer agrees with observations; switching to rule-only prediction")

    # ---- prediction ----
    def main_hist(self, side: int) -> List[int]:
        return [s.script for s in self.spawns[side] if not s.bubble]

    def predict(self, side: int, fever: bool = False) -> dict:
        """Prediction of the next formation. cands is [(script, probability)] (bubbles are represented by 32-35), dir is the direction."""
        n_all = len(self.spawns[side])
        # Direction alternates per formation. If the previous formation is visible, the opposite of it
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
        # Rules only: if the other side is ahead, use its order as is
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
        """When seed has narrowed it to one, return the next depth normal formations (excluding bubbles)."""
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
# Checking against records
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
                print("  --- round start ---")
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
                    print("  %dP #%-3d actual %-12s predicted %s  ->%s" % (side + 1, len(tr.spawns[side]), sp,
                          fmt_pred(p), "hit" if pr >= 0.999 else ("in candidates %.0f%%" % (100 * pr) if pr > 0 else "miss")))
            fever = (ram[SIDE_BASE[side] + O_FEVER_T] | ram[SIDE_BASE[side] + O_FEVER_T + 1]) != 0
            preds[side] = tr.predict(side, fever)
        t += 1
    return stats, tr


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--rules", action="store_true", help="predict with the rules only, without reproducing the random numbers")
    ap.add_argument("-q", "--quiet", action="store_true")
    a = ap.parse_args()
    tot = Counter()
    for f in a.files:
        print("==", f)
        st, _ = check_file(f, use_seed=not a.rules, quiet=a.quiet)
        tot.update(st)
        n = max(1, st["n"])
        print("   %d predictions: direction %d / certain and right %d / in candidates %d / top was right %d / mean number of candidates %.1f"
              % (st["n"], st["dir_ok"], st["sure"], st["in_cands"], st["hit_top"], st["ncand"] / n))
    if len(a.files) > 1:
        n = max(1, tot["n"])
        print("total %d: direction %d / certain and right %d / in candidates %d / top %d / candidates %.1f"
              % (tot["n"], tot["dir_ok"], tot["sure"], tot["in_cands"], tot["hit_top"], tot["ncand"] / n))


if __name__ == "__main__":
    main()
