#!/usr/bin/env python3
"""
Twinkle Star Sprites  編隊 12: 泡の外し漏らしで手順を分ける

編隊 12 は、最初の 4 匹（赤 HP1・黄 HP2・緑 HP3・青 HP4。絵の色の値 +$83 = $22・$32・$42・$52）が泡を持って出る。
ザコの色は耐久力で決まる: 1 赤・2 黄・3 緑・4 青・5 紫。
手順はどれも、最初の 100 フレームほどで 4 つの泡を外し、200 フレームほど後に、後から出る泡のないザコ（出た順で 6〜8 匹目）を
倒して起爆する。

1. build（オフライン）: ライブラリの 12/x の手順をシミュレーターで実行し、泡がそれぞれ割れたフレームと、起爆（最初に
   ショットで倒す）フレームを、手順に "bubble_pops": [[何匹目, フレーム, 色の値], ...]、"trigger_at" として書く。
2. 実行時（PerfectPlayer が Bubble12 を使う）:
   - 手順で 4 つの泡を割り終えるはずのフレーム（最後の泡）から MISS_MARGIN 過ぎても泡が残っていたら、外し漏らし
     （手順は外れたときに撃ち直すことがあるので、それより前には判断しない）。
   - 赤（色 $22・1 匹目）の泡が、手順で割れるはずのフレームから RED_MARGIN 過ぎても残った: 赤が連鎖に入らず
     パーフェクトにならないので、あきらめ、ふだんの動き（回避・残ったザコの掃討）に戻る。
   - ほかの泡が残った: 手順をそのまま続ける（既定）。起爆の連鎖の爆発で泡が割れ、そのザコも連鎖に入ることが多い。
     RECOVER = True にすると、そのザコの下へ行き、ショットを 1 発ずつ撃って泡を割る（ほかのザコがショットの通り道にいるときは
     撃たない。泡が割れたらすぐ撃つのをやめ、ザコを倒さない）。割れたら手順に戻る。
     起爆の RECOVER_END フレーム前までに割れなければ、あきらめる。

使い方:
    python3 tss_bubble12.py build --rom twinspri.zip --bios neogeo.zip
"""
import argparse
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
FORMATION = 12
RED = 0x22               # 赤（耐久力 1）の絵の色の値
DOT = 128
P2F = 0x3400
SHOTS = 0x5B00
FIELD_X = (0x9800, 0xD000)
FIELD_Y = (0x5000, 0xA000)


def zako_list(ram):
    """{枠: (x, y, dx, dy, 泡, 色, hp)}（ザコ・泡ザコ・オーブ）"""
    out = {}
    for i in range(30):
        o = P2F + i * 0x100
        if ram[o + 0x28] and ram[o + 0x7B] in (1, 2, 3):
            y, x = struct.unpack(">HH", ram[o:o + 4])
            dx, dy = struct.unpack(">hh", ram[o + 0x68:o + 0x6C])
            out[i] = (x, y, dx, dy, ram[o + 0x7C], ram[o + 0x83], ram[o + 0x90])
    return out


def trace(env, sim, ram, regs, ctl, P, max_frames=600):
    order, bub, pops, first_kill, alive, first_k = [], {}, {}, None, set(), None
    r, g = ram, regs
    for t in range(1, max_frames):
        r, g = env.step(r, g, 1, ctl)
        zs = zako_list(r)
        for i, z in zs.items():
            if i not in alive and i not in order:
                order.append(i)
                if z[4] == 1:
                    bub[i] = z[5]
            if i in bub and i not in pops and z[4] != 1:
                pops[i] = t
        for i in list(alive):
            if i not in zs and first_kill is None:
                first_kill = t
                first_k = order.index(i)
        alive = set(zs)
        n_, c_, s_ = P.Env.counts(r)
        if t > 5 and s_ != 0 and not P.Env.zako(r):
            ok = n_ > 0 and c_ + 1 == n_
            return ok, [[order.index(i), pops.get(i), p] for i, p in bub.items()], first_kill, first_k
    return False, [], None, None


def cmd_build(a):
    from tss_human_ref import Sim
    import tss_perfect_play as PP
    import tss_perfect as P
    lib = json.load(open(a.lib, encoding="utf-8"))
    h = Sim(a.rom, a.bios, [a.base])
    n = 0
    for key, pl in lib["plans"].items():
        sc, d, sp = PP.PerfectPlayer.parse_key(key, lib["speed"])
        if sc != FORMATION:
            continue
        for e in pl:
            if e.get("star_at") or e.get("hurt_at"):
                continue
            ram = h.env.start_script(h.base.ram, sc, d, px=e.get("px", 0xB400), py=max(0x5000, e.get("py", 0x5800)), speed=sp)
            ctl = PP.make_controller(e, h.sim, demo=False, robust=True)
            ok, pops, fk, k = trace(h.env, h.sim, ram, h.base.regs, ctl, P)
            if ok and pops and all(p[1] for p in pops) and fk:
                e["bubble_pops"], e["trigger_at"], e["trigger_k"] = pops, fk, k
                n += 1
            else:
                for f in ("bubble_pops", "trigger_at", "trigger_k"):
                    e.pop(f, None)
        print(key, [(e.get("bubble_pops"), e.get("trigger_at")) for e in pl][:2], flush=True)
    json.dump(lib, open(a.lib, "w"), ensure_ascii=False)
    print(f"{n} 手順に bubble_pops / trigger_at を書いた")


class Bubble12:
    """手順の実行中に毎フレーム step(t, ram, char, slowed) を呼ぶ。
    戻り値: None（手順どおり）/ 入力のビット（泡を割りに行く）/ ("abort", 理由)"""
    MISS_MARGIN = 20        # 手順で割れるはずのフレームから、これだけ過ぎても泡が残っていたら外し漏らし
    RECOVER_END = 25        # 起爆のこれだけ前までに割れなければ、あきらめる
    RECOVER_START = 90      # 起爆のこれだけ前になるまでは、手順に任せる（手順は外れたときに撃ち直すことがある）
    BELOW = 0x1C00          # 泡のザコのこれだけ下から撃つ
    MIN_BELOW = 0x0C00
    ALIGN = 4 * DOT         # 横がこれ以内なら撃つ
    LANE = 10 * DOT         # ショットの通り道（自機の X ± LANE）にほかのザコがいれば撃たない
    UP, DOWN, LEFT, RIGHT, FIRE = 1, 2, 4, 8, 16

    def __init__(self, entry, fallback=None):
        self.pops = entry.get("bubble_pops") or []
        self.trigger = entry.get("trigger_at")
        self.trigger_k = entry.get("trigger_k")       # 起爆に使うザコ（出た順、0 から。参考）
        # 泡が残ったときに切り替える手順（端に寄らない手順を使っているときだけ。同じキーの、これまでの手順）
        self.fallback = fallback if entry.get("edge_safe") else None
        self.switched = False
        self.slots = {}          # 何匹目 -> 枠
        self.order = []
        self.target = None       # 割りに行っている泡（何匹目）
        self.fire_hold = 0
        self.log = []

    LOOK = 12               # 動きを選ぶとき、何フレーム先まで見るか（ザコは今の移動量でまっすぐ進むとみなす）
    SAFE = 14 * DOT         # ザコとのすき間がこれ以上ある動きだけを選ぶ（なければ、いちばん離れる動き）

    def _move(self, mx, my, gx, gy, v, zs):
        """9 通りの向きのうち、LOOK フレームの間ザコから SAFE 以上離れていて、目標にいちばん近づくもの"""
        best = None
        for bits in (0, 1, 2, 4, 8, 5, 9, 6, 10):
            vx = (v if bits & self.RIGHT else 0) - (v if bits & self.LEFT else 0)
            vy = (v if bits & self.UP else 0) - (v if bits & self.DOWN else 0)
            gap = 1 << 30
            for k in range(1, self.LOOK + 1):
                px = min(max(mx + vx * k, FIELD_X[0]), FIELD_X[1])
                py = min(max(my + vy * k, FIELD_Y[0]), FIELD_Y[1])
                for z in zs.values():
                    gap = min(gap, max(abs(z[0] + z[2] * k - px), abs(z[1] + z[3] * k - py)))
            ex = min(max(mx + vx * self.LOOK, FIELD_X[0]), FIELD_X[1])
            ey = min(max(my + vy * self.LOOK, FIELD_Y[0]), FIELD_Y[1])
            dist = max(abs(gx - ex), abs(gy - ey))
            key = (min(gap, self.SAFE), -dist)
            if best is None or key > best[0]:
                best = (key, bits)
        return best[1]

    def _track(self, ram):
        zs = zako_list(ram)
        for i in zs:
            if i not in self.order:
                self.order.append(i)
        return zs

    RECOVER = False         # 赤以外の泡が残ったとき、割りに行く（試験では、手順をそのまま続けた方がよかったので使わない）
    RED_MARGIN = 30         # 赤の泡が、手順で割れるはずのフレームからこれだけ過ぎても残っていたら、あきらめる

    def step(self, t, ram, char=3, slowed=False):
        if not self.pops or self.trigger is None:
            return None
        import tss_speeds as SPD
        zs = self._track(ram)
        # 赤の泡: 残ると、赤が連鎖に入らず、パーフェクトにならない（シミュレーターで、赤の泡を残すと 16 回中 11 回失敗、
        # ほかの泡は多くが連鎖で割れて入る）。手順は赤の泡を撃ち直さないので、すぐあきらめる
        for n, f, pal in self.pops:
            if pal == RED and n < len(self.order) and t > min(f + self.RED_MARGIN, self.trigger - 10):
                z = zs.get(self.order[n])
                if z is not None and z[4] == 1:
                    return ("abort", f"the red bubble (zako #{n + 1}) was not popped by t={f + self.RED_MARGIN}")
        if self.fallback is not None and not self.switched:
            # 端に寄らない手順（edge_safe）は、泡が 1 つでも残ると失敗しやすい。手順で泡を割り終えるはずのフレームから
            # MISS_MARGIN 過ぎて、赤以外の泡が残っていたら、これまでの手順（泡が残っても連鎖に入りやすい）に切り替える
            last = max(f for n, f, pal in self.pops)
            if t > last + self.MISS_MARGIN:
                left = [n for n, f, pal in self.pops
                        if n < len(self.order) and zs.get(self.order[n]) is not None and zs[self.order[n]][4] == 1]
                if left:
                    self.switched = True
                    self.log.append(f"t={t} bubble(s) {[n + 1 for n in left]} left — switch to the plan that tolerates "
                                    f"leftover bubbles")
                    return ("switch", self.fallback)
        if not self.RECOVER:
            # 赤以外の泡は、手順をそのまま続ける: 起爆の連鎖の爆発で泡が割れ、そのザコも連鎖に入ることが多い
            # （入らなければ、倒し漏らしの判定 _perfect_lost があきらめる）
            return None
        # 外し漏らし: 手順で泡を割り終えるはずのフレーム（4 つのうち最後）から MISS_MARGIN 過ぎても、泡が残っている
        # （手順は、外れたら撃ち直すことがあるので、それより前には判断しない）。自分のショットが飛んでいる間も待つ
        last = max(f for n, f, pal in self.pops)
        shot_out = any(ram[SHOTS + i * 0x100 + 0x28] for i in range(4))
        start = max(last + self.MISS_MARGIN, self.trigger - self.RECOVER_START)
        missed = []
        if t > start and (self.target is not None or not shot_out):
            for n, f, pal in self.pops:
                if n >= len(self.order):
                    continue
                z = zs.get(self.order[n])
                if z is not None and z[4] == 1:
                    missed.append((n, pal, z))
        if not missed:
            if self.target is not None:
                self.log.append(f"t={t} bubble #{self.target + 1} popped — back to the plan")
                self.target = None
            return None
        if any(pal == RED for n, pal, z in missed):
            return ("abort", f"the red bubble (zako #{[n for n, p, z in missed if p == RED][0] + 1}) was not popped")
        if t > self.trigger - self.RECOVER_END:
            return ("abort", f"bubble(s) {[n + 1 for n, p, z in missed]} still not popped {self.RECOVER_END} frames before the trigger")
        n, pal, z = min(missed, key=lambda m: m[2][1])        # いちばん低い泡から
        if self.target != n:
            self.target = n
            self.log.append(f"t={t} bubble #{n + 1} (color ${pal:02X}) was not popped — go and pop it")
        mx, my = struct.unpack(">H", ram[0x5902:0x5904])[0], struct.unpack(">H", ram[0x5900:0x5902])[0]
        vs = SPD.shot_speed(char, slowed)
        zx, zy, zdx, zdy = z[0], z[1], z[2], z[3]
        gy = max(FIELD_Y[0], min(zy - self.BELOW, FIELD_Y[1]))
        k = max(1, (zy - my) // vs) if zy > my else 1
        gx = min(max(zx + zdx * k, FIELD_X[0]), FIELD_X[1])
        v = SPD.move_speed(char, slowed)
        bits = self._move(mx, my, gx, gy, v, zs)
        # 撃つ: 横が合っていて、ザコが届く高さにあり、自分のショットが出ていなくて、通り道にほかのザコがいない
        lane_clear = all(not (abs(o[0] - mx) < self.LANE and my < o[1] < zy) for i, o in zs.items() if i != self.order[n])
        if self.fire_hold > 0:
            self.fire_hold -= 1
            bits |= self.FIRE if self.fire_hold >= 2 else 0
        elif (abs(zx + zdx * k - mx) <= self.ALIGN and self.MIN_BELOW <= zy - my <= 0x3000 and not shot_out and lane_clear):
            self.fire_hold = 4                       # 2 フレーム押して離す（1 発だけ）
            bits |= self.FIRE
        return bits


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--rom", required=True)
    b.add_argument("--bios", required=True)
    b.add_argument("--lib", default=LIB_PATH)
    b.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"))
    a = ap.parse_args()
    cmd_build(a)


if __name__ == "__main__":
    main()
