#!/usr/bin/env python3
"""
Twinkle Star Sprites  編隊のパーフェクトを探す（tss_sim.py のシミュレーターを使う）

パーフェクト: 編隊のザコを、最初にショットで倒した 1 匹以外すべて、ザコの爆発（連爆）で倒すこと。
  ゲームは編隊ごとに、出たザコの数 $450E と、爆発で倒れたザコの数 $450F を数え、
  次の編隊を選ぶときに $450F + 1 == $450E ならパーフェクトの印 $4220 を立てる（P ROM $02AF0E）。
  （2P 側は $10D50E / $10D50F / $10D220）

編隊（台本）を出す: 2P 側の編隊の係（a4 = $109000）に、ゲームが台本を始めるとき（$02AF42）と同じ値を書く。
  $4509 台本の番号（0〜39。番号はリポジトリ r-parenthesis/TSS の編隊の番号と同じ）、$450C 向き（0 / 1）、
  $4504 台本の読み出し位置、$4502 最初の待ち（×8）、$4500 / $450D〜$4510 を 0、$450A = 0（台本を進める）

段階 A（find_triggers）: 編隊を出して、各フレーム t・各ザコ i について「t にザコ i をショットで倒した」場合を
  試し（ザコの +$92 にためるショットの威力に残りの体力を書く）、パーフェクトになる (i, t) を探す。

使い方:
    python3 tss_perfect.py --rom twinspri.zip --bios neogeo.zip --record rec/xxx.tssrec --script 0 --dir 0
"""
import argparse
import functools
import struct
import sys
from typing import List, Optional, Tuple

# unicorn の m68k のレジスタの番号（unicorn.m68k_const と同じ値。tss_fastsim だけを使うときは unicorn がなくても動くように数値で持つ）
UC_M68K_REG_A7, UC_M68K_REG_SR, UC_M68K_REG_PC = 8, 17, 18
_DREGS = tuple(range(9, 17))     # D0〜D7
_AREGS = tuple(range(1, 8))      # A0〜A6

SCRIPT_TABLE = 0x011666
P2F = 0x3400            # 2P のフィールドの物体（RAM $100000 からのオフセット）
S2 = 0xD000             # 2P 側の値（$10D000〜）
GROUPS2 = 0xDD00        # 2P の編隊の組の枠（$4D00(a4)、$20 × 4）
ZAKO_KINDS = (1, 2, 3)   # 1 ザコ / 2 泡ザコ / 3 オーブ（オーブも編隊の 1 匹として数えられる）

# 編隊ザコのいる枠を、30 個の物体を 1 つずつ調べずに求める（先読みの途中で毎フレーム呼ぶため。2026-12-26）
_TAB_USED = bytes([0] + [1] * 255)                             # 物体の +$28（0 でなければ使っている枠）→ 0 / 1
_TAB_ZAKO = bytes(int(k in ZAKO_KINDS) for k in range(256))    # 物体の +$7B（種類）→ 編隊ザコなら 1


def zako_mask(m, base):
    """2P のフィールドの編隊ザコがいる枠を表す整数（枠 k にいれば、下から k 番目のバイトが 1。1 匹もいなければ 0）。
    m の base 番目から、2P のフィールドの物体（$100 バイト × 30 個）が並んでいること（RAM の 64KB なら base = P2F）"""
    end = base + 30 * 0x100
    return (int.from_bytes(m[base + 0x28:end:0x100].translate(_TAB_USED), "little")
            & int.from_bytes(m[base + 0x7B:end:0x100].translate(_TAB_ZAKO), "little"))


@functools.lru_cache(maxsize=1024)
def mask_slots(mask):
    """zako_mask の値が表す枠の番号（小さい順）"""
    return tuple(k for k in range(30) if mask >> 8 * k & 1)


def run_quiet(sim, ram, regs, n, p2_input, p1_input=None):
    """記録（1 フレームごとの物体の一覧と箱）を作らない先読み。途中の局面を p2_input の関数の中で調べ、戻り値の一覧を使わない
    ときに使う（記録を作らないぶん速い。2026-12-26）"""
    keep, sim.record_boxes = sim.record_boxes, False
    try:
        sim.predict_run(ram, regs, n, kinds=(), p2_input=p2_input, p1_input=p1_input)
    finally:
        sim.record_boxes = keep


# 編隊の始まりを、実機と同じにする（2026-12-04）。
# 実機では、ゲームが次の編隊を選ぶと台本の状態 $x50A を 2 にし、次のフレームで台本を読み込む（$02AF42）。読み込んだフレームの
# うちに最初の組まで進めるので、台本のカウンター $x500 は、編隊を RAM に書き込んで出したとき（デモ）より 1 回分（速さの値だけ）
# 遅れて進む。1 組目の動きは同じだが、2 組目より後の組は 1 フレーム遅れて出る。手順のフレームの数え方は
# tss_perfect_play.PerfectPlayer と同じ（最初の待ちが 0 の台本は、読み込んだ局面が 1 フレーム目、0 でない台本は 0 フレーム目）。
# 書き込みの局面（0 フレーム目）を、実機のその局面と同じにする:
#   最初の待ちが 0: 読み込む前の局面と同じ = 台本の位置は 1 組目、カウンター = -速さ（次のフレームでゲームが 1 組目を出し、
#     カウンターが 0 になる。1 組目が空の泡の特殊編隊 32〜39 も同じ。ゲームは読み込みのフレームに枠 30 の物体も出す）
#   最初の待ちが 0 でない: 読み込んだ局面と同じ = 今までの書き込みと同じ
# どちらも $x512 = 0。$x512 は、ラウンドの始めに条件がそろったときだけ、最初の 8 編隊で立つ印（$x511 が残り回数。P ROM $02ACC6・
# $02AE9E）で、立つと泡ザコが出ず、組の全員の体力がそろう（docs/zako_and_blasts.md）。ライブラリの手順は、ふつうの編隊用。
# シミュレーターで、全台本（0〜39）× 両方の向き × 速さ 9・14・20 について、ゲーム自身に読ませた開始と 300 フレームの間、2P の物体・
# 編隊の値が一致することを確かめた。False: 今までの書き込み（ライブラリの手順を作ったときの開始）
NATURAL_START = True


# 自機の X で動きが分かれる編隊（自機を止めて置いたシミュレーターで確かめた。2026-12-16）:
#   編隊 16 の最初のザコの組（4 体。編隊の始めから 4〜10 フレーム目に出る。速さで変わる）は、出るフレームに自機が動いた後の X が
#   正中線のどちら側かで、動く向きを変える。編隊の向きの反対側（向き 0 は X $B400 以上、向き 1 は X $B400 以下）なら X によらず
#   同じ動きで、編隊の出てくる側では 47〜50 ドットずれる。手順の確かめで開始をずらすとき（tss_human_ref.PERTURB など）、
#   待つ位置が反対側の手順なのに、ずらした開始が出てくる側になると、別の動きの編隊で試すことになる。そのときは、反対側に
#   1 ドット入った位置から始める（start_x）。
SIDE_SWITCH_FORMS = (16,)
SIDE_SWITCH_X = 0xB400


def start_x(sc: int, d: int, px: int, dx: int) -> int:
    """手順の確かめで、待つ位置 px から開始を dx ずらしたときの X（SIDE_SWITCH_FORMS の説明を参照）"""
    x = px + dx
    if sc in SIDE_SWITCH_FORMS and dx:
        if d == 0 and px >= SIDE_SWITCH_X > x:
            return SIDE_SWITCH_X + 0x80
        if d == 1 and px <= SIDE_SWITCH_X < x:
            return SIDE_SWITCH_X - 0x80
    return x


def script_start(wait0: int, script_ptr: int, speed: int, natural: Optional[bool] = None, even: bool = False):
    """編隊を書き込むときの (台本の位置, 待ち $x502, カウンター $x500, $x512)。
    wait0: 台本の最初の待ち（台本の始まりの word）。script_ptr: 台本の始まり（$011666 の表の値）。
    even: 体力がそろう編隊（$x512 = 1。ラウンドの最初の 8 編隊のことがある）として出す"""
    if natural is None:
        natural = NATURAL_START
    if not natural:
        return script_ptr + 2, (wait0 * 8) & 0xFFFF, 0, int(even)
    if wait0 == 0:
        return script_ptr + 2, 0, (-speed) & 0xFFFF, int(even)
    return script_ptr + 2, (wait0 * 8) & 0xFFFF, 0, int(even)



def regs_of(u) -> Tuple[int, ...]:
    return (tuple(u.reg_read(r) & 0xFFFFFFFF for r in _DREGS) + tuple(u.reg_read(r) & 0xFFFFFFFF for r in _AREGS)
            + (u.reg_read(UC_M68K_REG_A7) & 0xFFFFFFFF, u.reg_read(UC_M68K_REG_SR) & 0xFFFF,
               u.reg_read(UC_M68K_REG_PC) & 0xFFFFFFFF))


class Env:
    """シミュレーターの上で 2P 側に編隊を出し、フレームを進める"""

    def __init__(self, sim):
        self.sim = sim

    def step(self, ram: bytes, regs, n: int, p2_input=None, p1_input=None):
        """n フレーム進めた (ram, regs)。p2_input(t) は t = 1..n の 2P の入力"""
        p1 = p1_input or (lambda t: 0)
        self.sim.predict_run(ram, regs, n, p2_input=p2_input or (lambda t: 0), p1_input=p1)
        if QUIET_P1:
            # 2P のフィールドに送られた攻撃（kind 10〜12）を消す。始めの状態（char_bases）によっては、1P の台本・1P の状態から
            # 攻撃が送られ、編隊のザコへのショットを受け止めて手順の成否を変えていた（キャラクター 6・11・12。2026-12-06）。
            # 攻撃は出てから 27 回（ゲームの処理の回数）止まって待つので、n（ふつう 15 以下）フレームごとに消せば手順に触れない。
            # （FastSim は入力の関数の中からの書き込みを受け付けないので、ここで消す）
            ram = self.sim.u.mem_read(0x100000, 0x10000)
            for i in range(30):
                o = P2F + i * 0x100
                if ram[o + 0x28] and ram[o + 0x7B] in ATTACK_KINDS:
                    self.sim.u.mem_write(0x100000 + o + 0x28, b"\0")
        return bytes(self.sim.u.mem_read(0x100000, 0x10000)), regs_of(self.sim.u)

    def start_script(self, ram: bytes, script: int, direction: int, px: Optional[int] = None,
                     py: Optional[int] = None, speed: Optional[int] = None, orb: Optional[int] = None,
                     even: bool = False, fever: bool = False) -> bytes:
        """orb: オーブ入りの編隊にする。台本で「o」の印のあるザコのうち、orb 番目（0 から）をオーブにする
        （ゲームは警告の後、$4240 = 1、$4241 = 0〜3 の乱数にして出す。P ROM $02AE88・$02B132）"""
        r = bytearray(ram)
        for i in range(32):                      # 2P のフィールドを空にする（枠 30, 31 のコインも）
            r[P2F + i * 0x100 + 0x28] = 0
        for g in range(4):
            r[GROUPS2 + g * 0x20] = 0
        for i in range(4):                       # 2P のショット（飛んでいる途中のものが編隊に当たらないように）
            r[0x5B00 + i * 0x100 + 0x28] = 0
        ptr = struct.unpack(">I", bytes(self.sim.u.mem_read(SCRIPT_TABLE + script * 4, 4)))[0]
        sp = speed if speed is not None else r[S2 + 0x50B]
        wait0 = struct.unpack(">H", bytes(self.sim.u.mem_read(ptr, 2)))[0]
        pos, wait8, counter, f512 = script_start(wait0, ptr, sp, even=even)
        r[S2 + 0x502:S2 + 0x504] = struct.pack(">H", wait8)
        r[S2 + 0x504:S2 + 0x508] = struct.pack(">I", pos)
        r[S2 + 0x500:S2 + 0x502] = struct.pack(">H", counter)
        for a in (0x50D, 0x50E, 0x50F, 0x510, 0x512, 0x240, 0x220):
            r[S2 + a] = 0
        r[S2 + 0x512] = f512
        if orb is not None:
            r[S2 + 0x240] = 1
            r[S2 + 0x241] = orb
        if fever:                                # フィーバー中（$4251 ≠ 0）：泡の印のザコが、普通のザコになる
            r[S2 + 0x251] = 1
            r[S2 + 0x252:S2 + 0x254] = struct.pack(">H", 0x300)
        r[S2 + 0x509] = script
        r[S2 + 0x50A] = 0
        r[S2 + 0x50C] = direction
        if speed is not None:
            r[S2 + 0x50B] = speed
        if px is not None:
            r[0x5902:0x5904] = struct.pack(">H", px)
        if py is not None:
            r[0x5900:0x5902] = struct.pack(">H", py)
        # QUIET_P1: 1P のフィールドを空にする（1P の物体が 2P に影響しないように）。送られた攻撃は step で消す
        if QUIET_P1:
            for i in range(30):
                r[i * 0x100 + 0x28] = 0
        return bytes(r)

    @staticmethod
    def zako(ram: bytes):
        """2P のフィールドのザコ [(slot, x, y, hp, bubble)]"""
        out = []
        for i in mask_slots(zako_mask(ram, P2F)):
            o = P2F + i * 0x100
            y, x = struct.unpack_from(">HH", ram, o)
            out.append((i, x, y, ram[o + 0x90], ram[o + 0x7C]))
        return out

    @staticmethod
    def counts(ram: bytes):
        """(出たザコの数 $450E, 爆発で倒れた数 $450F, 台本の状態 $450A)"""
        return ram[S2 + 0x50E], ram[S2 + 0x50F], ram[S2 + 0x50A]

    def run_to_end(self, ram, regs, max_frames=900, chunk=15, p2_input=None):
        """編隊が終わる（台本が最後まで進み、ザコがいなくなる）まで進める。
        戻り値 (perfect, 出た数, 爆発で倒れた数, 進めたフレーム数)"""
        t = 0
        while t < max_frames:
            ram, regs = self.step(ram, regs, chunk, p2_input)
            t += chunk
            n, c, st = self.counts(ram)
            if st != 0 and not self.zako(ram):
                return c + 1 == n and n > 0, n, c, t
            if ram[S2 + 0x220]:
                return True, n, c, t
        n, c, st = self.counts(ram)
        return False, n, c, t


def find_triggers(env: Env, ram, regs, frames=600, step=2, p2_input=None, log=None):
    """段階 A: 各フレーム t（step おき）・各ザコ i について、t に i をショットで倒した場合にパーフェクトになるか。
    戻り値 [(t, slot, x, y, perfect, chain)]"""
    res = []
    t = 0
    cur_ram, cur_regs = ram, regs
    while t < frames:
        cur_ram, cur_regs = env.step(cur_ram, cur_regs, step, p2_input)
        t += step
        zs = env.zako(cur_ram)
        n, c, st = env.counts(cur_ram)
        if st != 0 and not zs:
            break
        for slot, x, y, hp, bubble in zs:
            if bubble:
                continue
            r = bytearray(cur_ram)
            r[P2F + slot * 0x100 + 0x92] = max(hp, 1)       # 次のフレームで、ショットで倒れる
            perfect, n2, c2, _ = env.run_to_end(bytes(r), cur_regs)
            res.append((t, slot, x, y, perfect, c2))
            if log and perfect:
                log(f"t={t} slot={slot} x={x:04x} y={y:04x} PERFECT ({c2 + 1}/{n2})")
    return res


class ShootController:
    """段階 B のための簡単な操作: 目標のザコの真下へ動き、start フレーム目からは
    真下にいるとき（X の差が tol 以内）に A を押して離す（押しっぱなしだと溜め撃ちになるので 1 フレームおき）。
    シミュレーターの中から毎フレーム呼ばれ、その時点の RAM を読んで入力を決める。"""

    def __init__(self, sim, target: int, start: int, tol: int = 2 * 128, by_order: bool = False,
                 star_at: Optional[int] = None):
        """target: by_order が False なら枠の番号、True なら「編隊の何番目（0 から）に出たザコか」
        star_at: このフレームに星コインを取った（$10D510 = 1。編隊の泡がすべて外れる）ことにする。None なら取らない"""
        self.sim, self.target, self.start, self.tol = sim, target, start, tol
        self.star_at = star_at
        self.by_order = by_order
        self.order = []          # 出た順のザコの枠
        self.prev_fire = False
        self.inputs = []
        self.frame = 0           # 何フレーム目か（シミュレーターは数フレームずつ進めるので、自分で数える）

    def __call__(self, _t: int) -> int:
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        slot = self.target
        if self.by_order:
            blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
            for i in range(30):
                o = i * 0x100
                if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS and i not in self.order:
                    self.order.append(i)
            if self.target >= len(self.order):
                self.inputs.append(0)
                self.prev_fire = False
                return 0
            slot = self.order[self.target]
        m = bytes(self.sim.u.mem_read(0x100000 + P2F + slot * 0x100, 0x100))
        me = bytes(self.sim.u.mem_read(0x105900, 4))
        py, px = struct.unpack(">HH", me)
        bits = 0
        if m[0x28] and m[0x7B] in ZAKO_KINDS:
            zx = struct.unpack(">H", m[2:4])[0]
            if zx > px + self.tol // 2:
                bits |= 8
            elif zx < px - self.tol // 2:
                bits |= 4
            if t >= self.start and abs(zx - px) <= self.tol and not self.prev_fire:
                bits |= 16
        self.prev_fire = bool(bits & 16)
        self.inputs.append(bits)
        return bits


class SequenceController:
    """撃つ手順の並び steps = [(k, 発数, 開始フレーム, 前の手順の最後の発射からの間), ...] に従う操作。
    k は編隊の何番目（0 から）に出たザコか。各手順で、そのザコの真下に動き、真下にいるとき（X の差が tol 以内）に
    A を押して離して「発数」発撃つ。撃ち終えたら次の手順へ。開始フレームより前、または前の手順の最後の発射から
    「間」フレームたつまでは撃たない（動きはする）。全部撃ち終えたら、何もしない（撃たない）。
    hold_x: 最初の手順を始めるまで待つ自機の X（None なら最初の目標の真下で待つ）"""

    def __init__(self, sim, steps, tol: int = 256, hold_x: Optional[int] = None, star_at: Optional[int] = None,
                 lead: bool = False):
        self.sim, self.steps, self.tol, self.hold_x = sim, list(steps), tol, hold_x
        self.lead = lead            # True: ザコの動きを先読みして、ショットが当たる位置で撃つ
        self.hist = {}
        self.star_at = star_at
        self.refire = True
        self.order = []
        self.frame = 0
        self.step = 0
        self.fired = 0
        self.last_fire = -10 ** 6
        self.prev_fire = False
        self.events = []        # (フレーム, 内容)

    APPROACH = 60

    def _shots_out(self):
        b = bytes(self.sim.u.mem_read(0x105B00, 4 * 0x100))
        return sum(1 for i in range(4) if b[i * 0x100 + 0x28] and b[i * 0x100 + 0x68])

    def _slot(self, k):
        blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
        for i in range(30):
            o = i * 0x100
            if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS and i not in self.order:
                self.order.append(i)
        return self.order[k] if k < len(self.order) else None

    SHOT_VY = 0x2C0            # ショットは毎フレーム $2C0（2.75 ドット）上がる

    def lead_point(self, h, py):
        """ザコの最近の位置 h（新しい順）から 2 次で先読みして、今撃ったショットが届く (x, y, フレーム数)。届かなければ None"""
        x0, y0 = h[0]
        vx = vy = ax = ay = 0
        if len(h) >= 2:
            vx, vy = x0 - h[1][0], y0 - h[1][1]
            if abs(vx) > 0x800 or abs(vy) > 0x800:      # 枠の使い回しなどで飛んだ
                vx = vy = 0
        if len(h) >= 3:
            ax = x0 - 2 * h[1][0] + h[2][0]
            ay = y0 - 2 * h[1][1] + h[2][1]
            if abs(ax) > 0x100 or abs(ay) > 0x100:
                ax = ay = 0
        for k in range(1, 90):
            zx = x0 + vx * k + ax * k * k // 2
            zy = y0 + vy * k + ay * k * k // 2
            sy = py + self.SHOT_VY * k
            if sy >= zy - 0x400:
                if zy < py + 0x800:
                    return None
                return zx, zy, k
        return None

    HIT = 0x600                # ショットとザコの当たり判定の半幅の和（$300 + $400 より少し狭く）

    @staticmethod
    def _extrap(h):
        x0, y0 = h[0]
        vx = vy = ax = ay = 0
        if len(h) >= 2:
            vx, vy = x0 - h[1][0], y0 - h[1][1]
            if abs(vx) > 0x800 or abs(vy) > 0x800:
                vx = vy = 0
        if len(h) >= 3:
            ax = x0 - 2 * h[1][0] + h[2][0]
            ay = y0 - 2 * h[1][1] + h[2][1]
            if abs(ax) > 0x100 or abs(ay) > 0x100:
                ax = ay = 0
        return x0, y0, vx, vy, ax, ay

    def first_contact(self, h, px, py):
        """今 px から撃ったショットが、このザコ（最近の位置 h）に当たるフレーム数（当たらなければ None）"""
        x0, y0, vx, vy, ax, ay = self._extrap(h)
        for k in range(1, 70):
            zx = x0 + vx * k + ax * k * k // 2
            zy = y0 + vy * k + ay * k * k // 2
            sy = py + self.SHOT_VY * k
            if abs(sy - zy) < self.HIT and abs(zx - px) < self.HIT:
                return k
            if sy > zy + self.HIT and sy > 0xC000:
                break
        return None

    def __call__(self, _t: int) -> int:
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        me = bytes(self.sim.u.mem_read(0x105900, 4))
        py, px = struct.unpack(">HH", me)
        if self.step >= len(self.steps):
            self._slot(0)
            self.prev_fire = False
            return 0
        k, n, start, gap = self.steps[self.step]
        slot = self._slot(k)
        bits = 0
        if slot is None:
            self.prev_fire = False
            return 0
        m = bytes(self.sim.u.mem_read(0x100000 + P2F + slot * 0x100, 0x100))
        if not (m[0x28] and m[0x7B] in ZAKO_KINDS):
            self.events.append((t, f"step {self.step}: target #{k} gone"))
            self.step += 1
            self.fired = 0
            self.prev_fire = False
            return 0
        zy, zx = struct.unpack(">HH", m[0:4])
        aiming = self.step > 0 or t >= start - self.APPROACH or self.hold_x is None
        ax = zx
        first_ok = True
        if self.lead:
            blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
            alive = {}
            for i in range(30):
                o = i * 0x100
                if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS:
                    alive[i] = struct.unpack(">HH", blk[o:o + 4])
            for i in list(self.hist):
                if i not in alive:
                    del self.hist[i]
            for i, (yy, xx) in alive.items():
                h = self.hist.setdefault(i, [])
                h.insert(0, (xx, yy))
                del h[3:]
            hit = self.lead_point(self.hist[slot], py)
            ax = None if hit is None else hit[0]
            # 今撃ったら最初に当たるザコ（ほかのザコに先に当たるなら撃たない）
            best = None
            for i, h in self.hist.items():
                kk = self.first_contact(h, px, py)
                if kk is not None and (best is None or kk < best[0]):
                    best = (kk, i)
            first_ok = best is not None and best[1] == slot
        # 目標の真下へは、撃ち始めの APPROACH フレーム前から動く（それまでは待つ位置にいる）
        gx = (ax if ax is not None else zx) if aiming else hold_at(self.hold_x, t)
        if gx > px + self.tol // 2:
            bits |= 8
        elif gx < px - self.tol // 2:
            bits |= 4
        if self.lead:
            if aiming and zy < py + 0x1000:
                bits |= 2                      # 目標が低い: 下がる
            elif not aiming or self.step == 0:
                bits |= y_bits(py, hold_y_at(self.hold_x, t))
            zx = ax if ax is not None else -0x10000   # 当たる見込みがないときは撃たない
        # 決めた発数を撃ったら次の手順へ。ただし最後の手順（起爆）は、撃ち終えても目標が残っていて、
        # 自分のショットが画面にない（外れた）ときは撃ち足す
        shots_out = self._shots_out()
        last = self.step == len(self.steps) - 1
        can = self.fired < n or (last and self.refire and shots_out == 0 and self.fired < n + 3)
        if t >= start and t - self.last_fire >= gap and abs(zx - px) <= (max(self.tol, 0x400) if self.lead else self.tol) and not self.prev_fire and can and first_ok:
            bits |= 16
            self.fired += 1
            self.last_fire = t
            self.events.append((t, f"step {self.step}: shot {self.fired}/{n} at #{k} (hp {m[0x90]})"))
            if self.fired >= n and not last:
                self.step += 1
                self.fired = 0
        self.prev_fire = bool(bits & 16)
        return bits


def try_sequence(env: Env, ram, regs, steps, tol=256, hold_x=None, max_frames=900, star_at=None, lead=False):
    """撃つ手順の並びを試す。(perfect, 出た数, 爆発で倒れた数, SequenceController)"""
    ctl = SequenceController(env.sim, steps, tol, hold_x, star_at, lead=lead)
    perfect, n, c, t = env.run_to_end(ram, regs, max_frames=max_frames, chunk=15, p2_input=ctl)
    return perfect, n, c, ctl


def try_shoot(env: Env, ram, regs, target: int, start: int, tol: int, max_frames=900, by_order=False,
              star_at: Optional[int] = None):
    """目標と撃ち始めのフレームを決めて、編隊の終わりまで進める。(perfect, 出た数, 爆発で倒れた数, 入力の並び)"""
    ctl = ShootController(env.sim, target, start, tol, by_order=by_order, star_at=star_at)
    perfect, n, c, t = env.run_to_end(ram, regs, max_frames=max_frames, chunk=15, p2_input=ctl)
    return perfect, n, c, ctl.inputs


def search_shots(env: Env, ram, regs, slots, starts, tols=(128, 256, 512), log=None, by_order=False,
                 star_at: Optional[int] = None):
    """段階 B: 目標のザコ × 撃ち始め × 揃える幅 を総当たりで試し、パーフェクトになるものを返す"""
    found = []
    for target in slots:
        for start in starts:
            for tol in tols:
                perfect, n, c, inputs = try_shoot(env, ram, regs, target, start, tol, by_order=by_order,
                                                  star_at=star_at)
                if perfect:
                    found.append((target, start, tol, inputs))
                    if log:
                        log(f"target slot {target} start {start} tol {tol // 128} dots: PERFECT ({c + 1}/{n})")
    return found


STAR_TIMES = (1, 90)   # 泡の編隊で、星コインを取ったことにして探すフレーム


def formation_info(env: Env, ram, regs, max_frames=1500):
    """何もしないで編隊を最後まで流したときの (出たザコの数, 編隊が終わるまでのフレーム数)"""
    perfect, n, c, t = env.run_to_end(ram, regs, max_frames=max_frames)
    return n, t


def build_library(env: Env, base_ram, base_regs, scripts, dirs=(0, 1), px=0xB400, py=0x5800,
                  start_step=10, out=None, log=print):
    """段階 B を台本 × 向きごとに行い、見つかった撃ち方を {"script/dir": [[k, start, tol], ...]} にまとめる"""
    import json
    lib = {}
    if out:
        try:
            lib = json.load(open(out))
        except (OSError, ValueError):
            lib = {}
    for sc in scripts:
        for d in dirs:
            key = f"{sc}/{d}"
            if key in lib:
                continue
            ram = env.start_script(base_ram, sc, d, px=px, py=py)
            n, length = formation_info(env, ram, base_regs)
            starts = range(0, max(length - 20, 10), start_step * (2 if sc >= 32 else 1))
            # 泡の編隊（台本 32〜39）は、星コインを取って泡を外さないとパーフェクトが難しいので、
            # 星コインを取ったフレーム（STAR_TIMES）ごとにも探す。plans の 4 つ目は星コインのフレーム（なしは -1）
            plans = []
            for star in ([None] + list(STAR_TIMES) if sc >= 32 else [None]):
                found = search_shots(env, ram, base_regs, range(n), starts, by_order=True, star_at=star)
                plans += [[k, st, tol, -1 if star is None else star] for k, st, tol, _ in found]
            lib[key] = {"zako": n, "length": length, "speed": base_ram[S2 + 0x50B], "plans": plans}
            if log:
                log(f"script {sc} dir {d}: zako {n}, length {length}, {len(plans)} perfect plans "
                    f"({sum(1 for p in plans if p[3] >= 0)} with star coin)")
            if out:
                json.dump(lib, open(out, "w"))
    return lib


def build_orb_library(env: Env, base_ram, base_regs, scripts, dirs=(0, 1), px=0xB400, py=0x5800,
                      start_step=20, tols=(256,), out=None, log=print):
    """オーブ入りの編隊（台本 0〜31、「o」の印の何番目がオーブになるか K = 0〜3）ごとに撃ち方を探す。
    {"script/dir/K": {"zako":.., "length":.., "orb_order": オーブが編隊の何番目に出るか, "plans": [[k, start, tol, -1], ...]}}
    オーブにならない K（「o」の印が K 個以下）は入れない"""
    import json
    lib = {}
    if out:
        try:
            lib = json.load(open(out))
        except (OSError, ValueError):
            lib = {}
    for sc in scripts:
        for d in dirs:
            for K in range(4):
                key = f"{sc}/{d}/{K}"
                if key in lib:
                    continue
                ram = env.start_script(base_ram, sc, d, px=px, py=py, orb=K)
                # オーブが出るか、編隊の何番目か
                ctl = ShootController(env.sim, 99, 10 ** 6, by_order=True)
                cur, regs, orb_order = ram, base_regs, None
                for _ in range(60):
                    cur, regs = env.step(cur, regs, 15, ctl)
                    for idx, slot in enumerate(ctl.order):
                        if cur[P2F + slot * 0x100 + 0x7B] == 3 and orb_order is None:
                            orb_order = idx
                    if orb_order is not None or (env.counts(cur)[2] != 0 and not env.zako(cur)):
                        break
                if orb_order is None:
                    lib[key] = None
                    continue
                n, length = formation_info(env, ram, base_regs)
                found = search_shots(env, ram, base_regs, range(n), range(0, max(length - 20, 10), start_step),
                                     tols=tols, by_order=True)
                lib[key] = {"zako": n, "length": length, "speed": base_ram[S2 + 0x50B], "orb_order": orb_order,
                            "plans": [[k, st, tol, -1] for k, st, tol, _ in found]}
                if log:
                    by_orb = sum(1 for k, st, tol, _ in found if k == orb_order)
                    log(f"script {sc} dir {d} orb K={K} (orb is #{orb_order}): {len(found)} perfect plans "
                        f"({by_orb} shooting the orb first)")
                if out:
                    json.dump(lib, open(out, "w"))
    return lib


# ---------------------------------------------------------------------------
# 探し直し（下準備の撃ち込み・泡外し・自機の位置での誘導を含める）
# ---------------------------------------------------------------------------
HOLD_XS = (0xA400, 0xB400, 0xC400)   # 自機の待つ位置（2P のフィールドの左寄り・中央・右寄り）
HOLD_XS_WIDE = (0x9C00, 0xA400, 0xAC00, 0xB400, 0xBC00, 0xC400, 0xCC00)   # 見つからないときに試す位置
LATE_PREPS = (0, 10, 20, 30)
HOLD_MOVES = [[(0, a), (tau, b)] for a in (0x9C00, 0xB400, 0xCC00) for b in (0x9C00, 0xB400, 0xCC00) if a != b
              for tau in (150, 300)]   # 途中で待つ位置を変える（ザコの誘導）          # 下準備を起爆の何フレーム後に入れるか


def hold_at(hold, t):
    """待つ位置: 数値ならその X、[(開始フレーム, X[, Y]), ...] なら t の時点の X"""
    if hold is None or isinstance(hold, int):
        return hold
    x = hold[0][1]
    for w in hold:
        if t >= w[0]:
            x = w[1]
    return x


def hold_y_at(hold, t):
    """待つ位置の Y（指定がなければ None = 上下には動かない）"""
    if hold is None or isinstance(hold, int):
        return None
    y = None
    for w in hold:
        if t >= w[0]:
            y = w[2] if len(w) > 2 else None
    return y


def y_bits(py, gy, tol=0x200):
    """自機の Y を gy に近づける入力（上 = 1 で Y が増える、下 = 2）"""
    if gy is None:
        return 0
    return 1 if gy > py + tol else (2 if gy < py - tol else 0)


QUIET_P1 = True   # Env.start_script で 1P のフィールドを空にし、Env.step で 2P に送られた攻撃を消す（False: 以前の動き）
ATTACK_KINDS = (10, 11, 12)   # 送られた攻撃の物体の種類
PLAN_APPROACH = None   # PlanController の approach の既定値（None: 次の行動の位置へすぐ向かう。今までの手順はこれで作った）
# 手順の操作のよける向き（_move_bits・tss_perfect_play.EvadeController）を、シミュレーターが fastsim なら C で計算する
# （Core.avoid_pick。結果は Python の計算と同じ。2026-12-09: 先読みの途中で毎フレーム Python を呼ぶのが遅かったため）
AVOID_C = True

AVOID = False     # True: HoldMover・PlanController（avoid を指定しないとき）が、編隊ザコを避けながら動く


class HoldMover:
    """待つ位置へ動くだけの操作（撃たない）。avoid（省略時は AVOID）なら、編隊ザコを避けながら動く"""

    def __init__(self, sim, hold, tol=256, avoid=None):
        self.sim, self.hold, self.tol, self.frame = sim, hold, tol, 0
        self.avoid = AVOID if avoid is None else avoid
        self._pc = PlanController(sim, [], hold, None, 0, tol, avoid=True) if self.avoid else None

    def __call__(self, _t):
        if self._pc is not None:
            self._pc.frame = self.frame
            self.frame += 1
            return self._pc(_t) & ~16
        self.frame += 1
        x = hold_at(self.hold, self.frame)
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        if x is None:
            return 0
        yb = y_bits(py, hold_y_at(self.hold, self.frame))
        return (8 if x > px + self.tol // 2 else (4 if x < px - self.tol // 2 else 0)) | yb


class Monitor:
    """シミュレーターの中から毎フレーム呼ばれ、決まったフレームに書き込み（injections）をして、
    ザコごとに「爆発に変わった（倒れた）フレーム」と「出たフレーム」を記録する。入力は inner に任せる（None なら何もしない）"""

    def __init__(self, sim, injections=None, inner=None, pop_on_seen=False):
        self.sim, self.inj, self.inner = sim, injections or {}, inner
        self.pop_on_seen = pop_on_seen      # 泡ザコが出たら、すぐ泡を外す（ショットを 1 発当てたことにする）
        self.frame = 0
        self.seen = {}      # slot -> 出たフレーム
        self.bubbles = set()  # 泡を付けて出たザコ
        self.died = {}      # slot -> 倒れたフレーム
        self.prev_kind = {}

    def __call__(self, t):
        self.frame += 1
        for addr, val in self.inj.get(self.frame, ()):
            self.sim.u.mem_write(addr, bytes([val]))
        blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
        for i in range(30):
            o = i * 0x100
            act, k = blk[o + 0x28], blk[o + 0x7B]
            if act and k in ZAKO_KINDS and i not in self.seen:
                self.seen[i] = self.frame
                if blk[o + 0x7C] == 1:
                    self.bubbles.add(i)
                if self.pop_on_seen and blk[o + 0x7C] == 1:
                    self.sim.u.mem_write(0x100000 + P2F + i * 0x100 + 0x92, b"\x01")
            if i in self.seen and i not in self.died and self.prev_kind.get(i) in ZAKO_KINDS and act and k not in ZAKO_KINDS:
                self.died[i] = self.frame
            self.prev_kind[i] = k if act else None
        return self.inner(t) if self.inner else 0


def _run_monitor(env: Env, ram, regs, injections=None, inner=None, max_frames=900):
    mon = Monitor(env.sim, injections, inner)
    perfect, n, c, t = env.run_to_end(ram, regs, max_frames=max_frames, chunk=15, p2_input=mon)
    return perfect, n, c, mon


def speed_step(ram, base=6):
    """起爆を試すフレームの間隔を、編隊の速さ（$10D50B）に合わせる。速さ 9 で base フレーム、速いほど細かく
    （速さ 12 → 4、15 → 4、20 → 3）。ザコが同じ距離を進むフレーム数でそろえ、速い編隊の短い起爆の窓を見落とさないようにする"""
    sp = ram[S2 + 0x50B] or 9
    return max(2, int(round(base * 9 / sp)))


def find_windows(env: Env, ram, regs, step=None, star=False, max_prep=2, log=None, pop_all=False, hold=None, t_max=None):
    """段階 A': 自機は動かず（start_script の位置で待つ）、各フレーム t・各ザコ k について、t に k をショットで倒した場合を試す。
    パーフェクトにならなければ、生き残ったザコに下準備（体力を 1〜2 減らす / 泡を外す）を同じフレームに入れて試す。
    戻り値 [(t, k の出た順, ((j の出た順, 量), ...), k の体力)]（量: 1, 2 = 撃ち込む発数、0 = 泡を外す）
    t_max: これより後のフレーム t の起爆は試さない（tss_plan_faster.py が、今の手順より早く終わる手順だけを探すときに使う）"""
    if step is None:
        step = speed_step(ram)
    base_inj = {1: [(0x100000 + S2 + 0x510, 1)]} if star else {}
    # 何もしないで流したときの各フレームの局面
    states = []
    mover = HoldMover(env.sim, hold) if (hold is not None and (AVOID or not isinstance(hold, int))) else None
    mon0 = Monitor(env.sim, base_inj, inner=mover, pop_on_seen=pop_all)
    cur, cregs = ram, regs
    t = 0
    while t < 1200:
        cur, cregs = env.step(cur, cregs, step, mon0)
        t += step
        states.append((t, cur, cregs))
        n, c, st = env.counts(cur)
        if st != 0 and not env.zako(cur):
            break
    order = sorted(mon0.seen, key=lambda s_: mon0.seen[s_])
    idx = {s_: i for i, s_ in enumerate(order)}
    found = []
    for t, cur, cregs in states:
        if t_max is not None and t > t_max:
            break
        zs = [z for z in env.zako(cur) if z[0] in idx]
        if len(zs) < 1:
            continue
        def branch_mover():
            if mover is None:
                return None
            m_ = HoldMover(env.sim, hold)
            m_.frame = t
            if m_._pc is not None:
                m_._pc.zhist = {}
            return m_
        for slot, x, y, hp, bubble in zs:
            if bubble == 1:
                continue
            inj = {1: [(0x100000 + P2F + slot * 0x100 + 0x92, max(hp, 1))]}
            perfect, n, c, mon = _run_monitor(env, cur, cregs, inj, inner=branch_mover())
            if perfect:
                found.append((t, idx[slot], (), max(hp, 1), 0))
                continue
            if c + 1 < n - 3:
                continue
            # 生き残ったザコ（倒れずに消えた、またはまだいる）に下準備を入れてみる
            surv = [s_ for s_ in mon.seen if s_ != slot and s_ not in mon.died and s_ in idx]
            alive_now = {z[0]: z for z in zs}
            cand = [s_ for s_ in surv if s_ in alive_now][:max_prep]
            if not cand:
                continue
            options = []
            for j in cand:
                zj = alive_now[j]
                opts = [0] if zj[4] == 1 else [a for a in (1, 2) if zj[3] > a]
                options.append([(j, a) for a in opts])
            import itertools
            done = False
            for delay in LATE_PREPS:              # 下準備を起爆と同じフレーム、または delay フレーム後に入れる
                for combo in itertools.product(*options):
                    inj2 = {1: [(0x100000 + P2F + slot * 0x100 + 0x92, max(hp, 1))]}
                    pre = [(0x100000 + P2F + j * 0x100 + 0x92, a if a else 1) for j, a in combo]
                    if delay == 0:
                        inj2[1] += pre
                    else:
                        inj2[1 + delay] = pre
                    perfect, n, c, _ = _run_monitor(env, cur, cregs, inj2, inner=branch_mover())
                    if perfect:
                        found.append((t, idx[slot], tuple((idx[j], a) for j, a in combo), max(hp, 1), delay))
                        done = True
                        break
                if done:
                    break
    if log:
        log(f"  windows: {len(found)}")
    return found, mon0


def realize(env: Env, ram, regs, window, hold_x, star=False, tols=(256,), pop_order=(), lead=False):
    """段階 B: 段階 A' の (t, k, 下準備) を、実際のショットの手順にして試す。パーフェクトになった手順の並びを返す"""
    t, k, preps, hp_k, delay = window
    out = []
    star_at = 1 if star else None
    hp_of = {}
    # 出た順のザコの体力と泡（何もしないで流して調べる）
    perfect, n, c, mon = _run_monitor(env, ram, regs, {1: [(0x100000 + S2 + 0x510, 1)]} if star else None,
                                      max_frames=60)
    for prep_first in ((True, False) if delay == 0 else (False,)):
        for dk in ((40, 30, 20, 14, 10, 6) if lead else (40, 30, 20, 12)):
            start_k = max(1, t - dk)
            for dp in (80, 40):
                start_p = max(1, t - dp)
                psteps = [(j, (1 if a == 0 else a), start_p, 0) for j, a in preps]
                ksteps = [(k, hp_k, start_k, 0)]   # 起爆するザコの体力の分だけ撃つ
                pop_steps = [(j, 1, 0, 0) for j in pop_order]     # 出た泡ザコの泡を、出た順にすぐ外す
                if prep_first:
                    steps = pop_steps + psteps + ksteps
                else:
                    if not preps or dp != 80:
                        continue
                    steps = pop_steps + ksteps + [(j, n_, 0, max(0, delay - 6)) for j, n_, _, _ in psteps]
                for tol in tols:
                    perfect, n, c, ctl = try_sequence(env, ram, regs, steps, tol=tol, hold_x=hold_x, star_at=star_at,
                                                      lead=lead)
                    if perfect:
                        out.append({"hold_x": hold_x, "star": star, "tol": tol, "steps": steps, "lead": lead})
                        return out
    return out


def search_formation(env: Env, base_ram, base_regs, script, direction, step=None, log=print, max_windows=12,
                     holds=HOLD_XS):
    """1 つの台本・向きについて、待つ位置 × （泡の編隊なら星コインの有無）ごとに段階 A' と B を行う。見つかった手順の一覧"""
    plans = []
    # 泡ザコがいる編隊か（何もしないで流して調べる）
    variants = [(False, False)]
    if script >= 32:
        variants.append((True, False))           # 星コイン
    else:
        variants.append((False, True))           # 泡を出たらすぐ外す
    for star, pop_all in variants:
        for hold_x in holds:
            px0 = hold_at(hold_x, 0)
            ram = env.start_script(base_ram, script, direction, px=px0, py=0x5800)
            wins, mon0 = find_windows(env, ram, base_regs, step=step, star=star, pop_all=pop_all,
                                      hold=None if isinstance(hold_x, int) else hold_x)
            pop_order = []
            if pop_all:
                order = sorted(mon0.seen, key=lambda s_: mon0.seen[s_])
                pop_order = [i for i, s_ in enumerate(order) if s_ in mon0.bubbles]
                if not pop_order:
                    continue
            # 時刻の幅が広い窓を優先して、いくつか実際のショットで試す
            wins_sorted = sorted(wins, key=lambda w: (len(w[2]), abs(w[0] - 150)))
            tried = 0
            for w in wins_sorted:
                if tried >= max_windows:
                    break
                tried += 1
                got = realize(env, ram, base_regs, w, hold_x, star, pop_order=pop_order)
                if got:
                    for g in got:
                        g["window"] = [w[0], w[1], [list(x) for x in w[2]], w[3], w[4]]
                    for g in got:
                        g["pop_all"] = pop_all
                    plans += got
                    break
            if log:
                hs = f"{hold_x:04x}" if isinstance(hold_x, int) else "->".join(f"{f}:{x:04x}" for f, x in hold_x)
                log(f"script {script} dir {direction} star {star} pop {pop_all} hold {hs}: {len(wins)} windows, "
                    f"{'FOUND' if plans and plans[-1]['hold_x'] == hold_x and plans[-1]['star'] == star else 'none'}", )
    return plans



# ---------------------------------------------------------------------------------------------
# ショットの計画（シミュレーターで 1 発ずつ確かめる）
#
# 段階 A' の窓 (t, k, 下準備, k の体力, 遅らせ) を、実際のショットの並びにする。手で書いた操作（先読みして撃つ）は、
# 曲がる軌道で外れたり、狙っていない隣のザコに当たったり、自機がザコに体当たりして倒してしまったりする。
# そこで「このフレームにこの位置から撃つ」という候補を、シミュレーターで実際に撃って、狙ったザコに最初に当たるかを
# 確かめながら、1 発ずつ決めていく。

class PlanController:
    """actions = [(フレーム, X, Y, 撃つか), ...] に従う操作。次の行動の位置へ動き、そのフレームに撃つ（撃つ行動なら）。
    行動が残っていなければ hold（待つ位置。None ならその場）へ動く。Y が None なら上下には動かない。
    avoid: True なら、編隊ザコに近づきすぎない向きを選んで動く（_move_bits を参照）"""

    SPEED = 0xD0          # 自機の 1 フレームの移動量（上下左右とも。斜めは両方）
    AVOID_R = 0x600       # 自機とザコの中心がこれ（チェビシェフ距離）より近づく向きは避ける
                          # （自機の当たり判定 ±2 ドット + ザコ ±3 ドット + 余裕 1 ドット）
    LOOK = 8              # 何フレーム先まで見るか
    FIELD = (0x9800, 0xD000, 0x5000, 0x9D00)

    def __init__(self, sim, actions, hold=None, star_at=None, frame0=0, tol=0x100, avoid=None, approach=None, ytol=None):
        self.sim, self.actions, self.hold, self.star_at, self.tol = sim, sorted(actions, key=lambda a: a[0]), hold, star_at, tol
        # ytol: 上下の止まり幅（自機の Y と目標の差がこれ以内なら上下に動かない。None: y_bits の既定 $200 = 2 ドット）
        self.ytol = 0x200 if ytol is None else ytol
        self.frame = frame0
        # approach: 次に撃つまで approach フレームより先なら、撃つ位置へ向かわず待つ位置（hold）にいる（None: すぐ向かう）
        self.approach = PLAN_APPROACH if approach is None else approach
        self.prev_fire = False
        self.avoid = AVOID if avoid is None else avoid
        self.zhist = {}       # 枠 -> (フレーム, x, y)

    def _zako_motion(self, t):
        """編隊ザコの (x, y, vx, vy)。速度は物体の +$68 / +$6A（1 フレームの移動量。実際の移動と一致する）"""
        blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
        out = []
        for i in range(30):
            o = i * 0x100
            if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS:
                y, x = struct.unpack(">HH", blk[o:o + 4])
                vx, vy = struct.unpack(">hh", blk[o + 0x68:o + 0x6C])
                out.append((x, y, vx, vy))
        return out

    def _move_bits(self, t, px, py, gx, gy):
        """目標 (gx, gy) へ向かう入力。avoid なら、9 通りの向きを LOOK フレーム先まで見て、
        ザコに AVOID_R より近づかない向きのうち、目標にいちばん近づくものを選ぶ（どれも近づくなら、いちばん離れるもの）"""
        want = 0
        if gx is not None:
            want |= 8 if gx > px + self.tol // 2 else (4 if gx < px - self.tol // 2 else 0)
        want |= y_bits(py, gy, self.ytol)
        if not self.avoid:
            return want
        core = getattr(self.sim, "core", None) if AVOID_C else None
        if core is not None and hasattr(core, "avoid_pick"):
            return core.avoid_pick(0, px, py, -1 if gx is None else gx, -1 if gy is None else gy, want, self.SPEED,
                                   self.LOOK, self.AVOID_R, 0, self.FIELD, ZAKO_KINDS, ())
        zs = self._zako_motion(t)
        # 近くに（LOOK フレームで届きうる範囲に）ザコがいなければ、そのまま目標へ
        reach = self.AVOID_R + (self.SPEED + 0x300) * self.LOOK
        zs = [z for z in zs if abs(z[0] - px) < reach + abs(z[2]) * self.LOOK and abs(z[1] - py) < reach + abs(z[3]) * self.LOOK]
        if not zs:
            return want
        x0, x1, y0, y1 = self.FIELD

        def risk_and_goal(b):
            vx = (self.SPEED if b & 8 else 0) - (self.SPEED if b & 4 else 0)
            vy = (self.SPEED if b & 1 else 0) - (self.SPEED if b & 2 else 0)
            dmin = 1 << 30
            mx, my = px, py
            for k in range(1, self.LOOK + 1):
                mx = min(max(px + vx * k, x0), x1)
                my = min(max(py + vy * k, y0), y1)
                for zx, zy, zvx, zvy in zs:
                    d = max(abs(zx + zvx * k - mx), abs(zy + zvy * k - my))
                    if d < dmin:
                        dmin = d
            gd = max(abs((gx if gx is not None else mx) - mx), abs((gy if gy is not None else my) - my))
            return dmin, gd
        r, _ = risk_and_goal(want)
        if r >= self.AVOID_R:
            return want
        best = None
        for b in (0, 1, 2, 4, 8, 5, 9, 6, 10):
            r, gd = risk_and_goal(b)
            key = (0, gd) if r >= self.AVOID_R else (1, -r)
            if best is None or key < best[0]:
                best = (key, b)
        return best[1]

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        nxt = next((a for a in self.actions if a[0] >= t), None)
        if nxt is not None and not (self.approach and self.hold is not None and nxt[3] and nxt[0] - t > self.approach):
            gx, gy = nxt[1], nxt[2]
        else:
            gx, gy = hold_at(self.hold, t), hold_y_at(self.hold, t)
        bits = self._move_bits(t, px, py, gx, gy)
        if nxt is not None and nxt[0] == t and nxt[3] and not self.prev_fire:
            bits |= 16
        self.prev_fire = bool(bits & 16)
        return bits



class TimedController(PlanController):
    """起爆するザコを倒す時刻（各ショットが当たるフレーム）を基準に撃つ操作。

    shots = [{"k": 出た順のザコの番号, "h": 当たるフレーム, "dx": 横のずれ, "y": 撃つ高さ or None}, ...]
    各ショットについて、今の自機の高さからショットが届くまでのフレーム数を、ザコの今の位置と 1 フレームの移動量
    （+$68 / +$6A）から求め、「今撃つと h に当たる」フレームに撃つ。立つ位置も、h の時点のザコの位置（の見込み）に
    dx を足したところ。自機の位置や編隊の動きが少しずれても、当たる（倒す）時刻は計画どおりになる。
    steer: 誘導のための移動 [(フレーム, X, Y), ...]。撃つ準備（h の APPROACH フレーム前から）をしていない間はこれに従う"""

    APPROACH = 45        # 当たるフレームの何フレーム前から、撃つ位置へ動くか
    FIRE_TOL = 0x180     # 撃つ位置からのずれがこれ以内なら撃つ
    LATE = 4             # 当たるフレームを何フレーム過ぎるまで撃とうとするか

    def __init__(self, sim, shots, steer=(), hold=None, star_at=None, frame0=0, avoid=None):
        super().__init__(sim, [tuple(w) + (False,) if len(w) == 3 else tuple(w) for w in steer], hold, star_at,
                         frame0, avoid=avoid)
        self.shots = sorted([dict(s_) for s_ in shots], key=lambda s_: s_["h"])
        self.done = set()
        self.order = []
        self.fired_log = []     # (フレーム, ショットの番号)

    def _flight(self, py, zy, vy):
        """今撃ったショットがザコに届くまでのフレーム数（届かなければ None）"""
        # k フレーム後に届く: py + SHOT_VY * k >= zy + vy * k - 0x400、つまり a * k >= b。これを満たす最小の k（1〜59）
        a, b = SHOT_VY - vy, zy - 0x400 - py
        k = 1 if a >= b else -(-b // a) if a > 0 else 60
        return k if k < 60 and zy + vy * k > py + 0x400 else None

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        blk = bytes(self.sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
        for i in range(30):
            o = i * 0x100
            if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS and i not in self.order:
                self.order.append(i)
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        cur = None
        for i, s_ in enumerate(self.shots):
            if i in self.done:
                continue
            if t > s_["h"] + self.LATE:
                self.done.add(i)          # 間に合わなかった
                continue
            cur = i
            break
        bits = None
        if cur is not None:
            s_ = self.shots[cur]
            slot = self.order[s_["k"]] if s_["k"] < len(self.order) else None
            o = slot * 0x100 if slot is not None else None
            alive = o is not None and blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS
            if alive and s_["h"] - t <= self.APPROACH:
                zy, zx = struct.unpack(">HH", blk[o:o + 4])
                vx, vy = struct.unpack(">hh", blk[o + 0x68:o + 0x6C])
                kf = self._flight(py, zy, vy)
                gx_h = zx + vx * max(1, s_["h"] - t) + s_["dx"]     # 当たるフレームにザコがいる位置（+ dx）に立つ
                gy = s_.get("y")
                if kf is None and gy is None:
                    gy = max(0x5000, zy - 0x1000)                  # ザコが低い（届かない）: 下がる
                bits = self._move_bits(t, px, py, gx_h, gy)
                if (kf is not None and t + kf + s_.get("c", 0) >= s_["h"] and abs(zx + vx * kf + s_["dx"] - px) <= self.FIRE_TOL
                        and not self.prev_fire):
                    bits |= 16
                    self.done.add(cur)
                    self.fired_log.append((t, cur))
            elif not alive and slot is not None:
                self.done.add(cur)        # 狙うザコがもういない
        if bits is None:
            nxt = next((a for a in self.actions if a[0] >= t), None)
            if nxt is not None:
                gx, gy = nxt[1], nxt[2]
            else:
                gx, gy = hold_at(self.hold, t), hold_y_at(self.hold, t)
            bits = self._move_bits(t, px, py, gx, gy)
        self.prev_fire = bool(bits & 16)
        return bits

SHOT_OBJS = (0x105B00, 0x105C00)  # 2P の通常のショットの物体
SLOW_SHOT_VY = 0x240              # 接触直後（自機の +$78 = 1）のショットの速さ（ふつうは SHOT_VY = $2C0。移動は $D0 → $A0）


def path_runs(pts):
    """1 フレームごとの自機の位置 [(x, y), ...] を、同じ移動の連なり [[dx, dy, フレーム数], ...] にする"""
    out = []
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        d = [x1 - x0, y1 - y0]
        if out and out[-1][:2] == d:
            out[-1][2] += 1
        else:
            out.append(d + [1])
    return out


def path_points(x, y, runs):
    """path_runs の逆。戻り値 (xs, ys): 1 フレーム目からの自機の位置"""
    xs, ys = [x], [y]
    for dx, dy, n in runs:
        for _ in range(n):
            x += dx
            y += dy
            xs.append(x)
            ys.append(y)
    return xs, ys


class ShotRecorder:
    """入力の関数 fn を包み、毎フレームの自機の位置と、撃ったショットが当たったフレーム・高さを記録する（PathController 用）。
    ショットはザコに触れるとその場で止まり、何フレームか後に消える。止まる前の最後の高さと、そのフレームの次を「当たった」とする。
    外れたショットは、消えたとき（同じ枠が次のショットに使われたときも）の前の高さとフレームの次。
    撃ってもショットが出なかった（2 発まで）ものは数えない。shots = [[撃ったフレーム, 当たったフレーム, 高さ], ...]"""

    def __init__(self, sim, fn):
        self.sim, self.fn, self.t = sim, fn, 0
        self.pts, self.pend, self.live, self.shots = [], [], {}, []

    def _end(self, a):
        f, ly, lt, stop = self.live.pop(a)
        lt, ly = stop or (lt, ly)
        self.shots.append([f, lt + 1, ly])

    def __call__(self, x):
        self.t += 1
        t = self.t
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        self.pts.append((px, py))
        for a in SHOT_OBJS:
            b = bytes(self.sim.u.mem_read(a, 0x2A))
            on, y = b[0x28] != 0, struct.unpack(">H", b[0:2])[0]
            L = self.live.get(a)
            if L is not None and (not on or y < L[1]):
                self._end(a)
                L = None
            if on and L is None:
                fs = [f for f in self.pend if 1 <= t - f <= 2]     # ショットは撃った次か次の次のフレームに出る
                if fs:
                    self.pend = [g for g in self.pend if g > fs[-1]]
                    self.live[a] = [fs[-1], y, t, None]
            elif on and L[3] is None:
                if y == L[1]:
                    L[3] = (L[2], L[1])        # 止まった: 前のフレームで触れた
                else:
                    L[1], L[2] = y, t
        bits = self.fn(x)
        if bits & 16:
            self.pend.append(t)
        return bits

    def finish(self):
        for a in list(self.live):
            self._end(a)
        self.shots.sort()
        return self.shots


class PathController(PlanController):
    """自機の道（手順の待つ位置から手順どおりに動いたときの、1 フレームごとの位置）と、各ショットが当たったフレーム h・高さ yh
    （ShotRecorder）で動く操作。撃つのは、今の高さ cy と今のショットの速さ v（接触直後は遅い）から、h に yh へ届くフレーム
    h - 1 - (yh - cy) / v。道より低い（遅い）ときは早く撃ち、そのぶん道を先へずらして追う（ずらしは、今の道の高さとのずれが撃つ
    ときまで変わらないと見込んで求める）。撃つ見込みの APPROACH フレーム前からは、そのショットを撃つ X へまっすぐ向かい、撃つ X
    から FIRE_TOL 以内か、見込みを WAIT_X フレーム過ぎたら撃つ。待つ位置から始めて接触していなければ、元の手順と同じに動く。
    自機の位置でザコの動きが変わらない編隊（tss_plan_faster.WAIT_FORMS）だけで使う。2026-12-16"""

    APPROACH = 6
    FIRE_TOL = 0x180
    WAIT_X = 2
    LATE = 2

    def __init__(self, sim, path, shots, star_at=None, frame0=0, avoid=False):
        super().__init__(sim, [], None, star_at, frame0, tol=0xD0, avoid=avoid, ytol=0x68)
        self.xs, self.ys = path_points(path["x"], path["y"], path["runs"])
        self.shots = sorted([list(s_) for s_ in shots])
        self.done = set()
        self.fired_log = []

    def _at(self, t):
        i = min(max(t, 1), len(self.xs)) - 1
        return self.xs[i], self.ys[i]

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        if self.star_at is not None and t == self.star_at:
            self.sim.u.mem_write(0x100000 + S2 + 0x510, b"\x01")
        m = bytes(self.sim.u.mem_read(0x105900, 0x80))
        py, px = struct.unpack(">HH", m[0:4])
        v = SLOW_SHOT_VY if m[0x78] == 1 else SHOT_VY
        cur = None
        for i, (f, h, yh) in enumerate(self.shots):
            if i in self.done:
                continue
            tf = h - 1 - (yh - py) / v
            if t > tf + self.WAIT_X + self.LATE:
                self.done.add(i)          # 間に合わなかった
                continue
            cur = (i, tf, f, h, yh)
            break
        sp, gx = 0, None
        if cur is not None:
            i, tf, f, h, yh = cur
            fx, fy = self._at(f)
            ypred = py + fy - self._at(t)[1]
            sp = int(round(f - (h - 1 - (yh - ypred) / v)))
            if tf - t <= self.APPROACH:
                gx = fx
        nx, ny = self._at(t + sp + 1)
        bits = self._move_bits(t, px, py, nx if gx is None else gx, ny)
        if (cur is not None and t >= cur[1] - 0.5 and not self.prev_fire
                and (abs(px - self._at(cur[2])[0]) <= self.FIRE_TOL or t >= cur[1] + self.WAIT_X)):
            bits |= 16
            self.done.add(cur[0])
            self.fired_log.append((t, cur[0]))
        self.prev_fire = bool(bits & 16)
        return bits


def _zstate(sim):
    """2P のザコ {枠: (x, y, 体力, 泡)}"""
    blk = bytes(sim.u.mem_read(0x100000 + P2F, 30 * 0x100))
    out = {}
    for i in range(30):
        o = i * 0x100
        if blk[o + 0x28] and blk[o + 0x7B] in ZAKO_KINDS:
            y, x = struct.unpack(">HH", blk[o:o + 4])
            out[i] = (x, y, blk[o + 0x90], blk[o + 0x7C])
    return out


class _Probe:
    """PlanController を包み、毎フレームのザコの様子を記録する"""

    def __init__(self, sim, ctl):
        self.sim, self.ctl, self.log = sim, ctl, []
        self.me = {}          # フレーム -> 自機の (x, y)

    def __call__(self, t):
        self.log.append((self.ctl.frame, _zstate(self.sim)))
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        self.me[self.ctl.frame] = (px, py)
        return self.ctl(t)


SHOT_VY = 0x2C0
SHOT_RANGES = (0x0400, 0x0600, 0x0C00, 0x1800)          # 撃つ位置: 狙うザコの何ドット下か（近い方から）
MAX_TRIALS = 400  # 1 発あたりに試す候補の上限
SHOT_XRANGE = None    # (x0, x1): 撃つ位置の X をこの範囲に限る（画面の端に寄らない。None: 限らない）
SHOT_YMIN = None      # 撃つ位置の Y の下限（画面の下に寄らない。None: 限らない）
SHOT_DX = (0, -0x680, 0x680)              # 撃つ位置: 狙う位置からの横のずれ


def _first_hit(probe_log, f):
    """撃ったフレーム f の後で、最初に様子が変わったザコ (フレーム, 枠, 変わる前の様子, 変わった後の様子 or None)"""
    prev = None
    for fr, z in probe_log:
        if prev is not None and fr > f:
            for i, st in prev.items():
                if i in z:
                    if z[i][2] < st[2] or (st[3] == 1 and z[i][3] != 1):
                        return fr, i, st, z[i]
                else:
                    return fr, i, st, None
        prev = z
    return None


def plan_shots(env: Env, ram, regs, goals, order, hold=None, star_at=None, lookahead=90, log=None, steer=()):
    """goals = [(k, 種類, 最早フレーム, (当たるべき最早, 最遅) または None, 段), ...] を満たすショットを 1 発ずつ決める。
    種類: "pop"（泡を外す）/ "dmg"（体力を 1 減らす。1 なら倒す）。段の小さい目標を全部満たしてから次の段へ。
    各発は、撃つフレームの早い順に候補を試し、最初に当たったザコがまだ残っている（今の段の）どれかの目標を満たせば採る
    （狙ったザコでなくても、泡を外すべき別のザコに当たったのなら、それでよい）。order: 出た順のザコの枠。
    戻り値: actions（決まらなければ None）"""
    actions = list(steer)            # 誘導のための移動（撃たない行動）
    meta = []                        # 各発: 撃ったフレーム・位置・当たったザコ（出た順）・当たったフレーム
    plan_shots.last_meta = meta
    snap = (ram, regs, 0)
    py0 = struct.unpack(">H", ram[0x5900:0x5902])[0]
    pending = list(goals)
    while pending:
        phase = min(g[4] for g in pending)
        cur = [g for g in pending if g[4] == phase]
        ram0, regs0, f0 = snap
        fires = [a[0] for a in actions if a[3]]
        lo0 = max(f0 + 2, (max(fires) + 2) if fires else 0)
        horizon = max(700 - f0, max(max(lo0, g[2]) for g in cur) + lookahead + 50 - f0)
        probe = _Probe(env.sim, PlanController(env.sim, [a for a in actions if a[0] > f0], hold, star_at, f0))
        env.step(ram0, regs0, horizon, probe)
        py_now = struct.unpack(">H", ram0[0x5900:0x5902])[0]
        cands = []
        for g in cur:
            slot = order[g[0]] if g[0] < len(order) else None
            s0 = max(lo0, g[2])
            # 狙うザコがまだ出ていない・撃てる状態でない間は飛ばす（泡を外すなら泡付き、体力を減らすなら泡なし）
            for fr_, z_ in probe.log:
                if fr_ < s0:
                    continue
                zz = z_.get(slot)
                if zz is not None and ((zz[3] == 1) if g[1] == "pop" else (zz[3] != 1)):
                    s0 = fr_
                    break
            for f in range(s0, s0 + lookahead, 2):
                zf = probe.log[f - f0 - 1][1].get(slot) if 0 <= f - f0 - 1 < len(probe.log) else None
                if zf is None:
                    continue
                # 撃つ高さ: ザコの 10・16・24・32 ドット下（近いほど早く当たり、ショットの同時 2 発の制限の下で連射しやすい）と、
                # その場（None）。近い方から試す
                yos = [max(0x5000, zf[1] - dy_) for dy_ in SHOT_RANGES] + [None]
                for yi, yo in enumerate(yos):
                    pyu = py_now if yo is None else yo
                    hitx = None
                    for kk in range(1, 50):
                        z = probe.log[f + kk - f0 - 1][1].get(slot) if 0 <= f + kk - f0 - 1 < len(probe.log) else None
                        if z is None:
                            break
                        if pyu + SHOT_VY * kk >= z[1] - 0x400:
                            hitx = z[0]
                            break
                    if hitx is None:
                        continue
                    # 横のずれ: 真下・3 ドット・6.5 ドット（ショットの当たり判定 ±4 ドットは自機 ±2 ドットより広いので、
                    # 横にずれた位置から、ザコに触れずに当てられる）
                    for dx in SHOT_DX:
                        cands.append((f, yi, hitx + dx, yo))
        # 撃つフレームまでに行けない位置は除く（自機は 1 フレームに $D0 動く）
        px_now = struct.unpack(">H", ram0[0x5902:0x5904])[0]
        cands = [c for c in set(cands)
                 if max(abs(c[2] - px_now), abs(c[3] - py_now) if c[3] is not None else 0)
                 <= (c[0] - f0) * PlanController.SPEED + 0x200
                 and (SHOT_XRANGE is None or SHOT_XRANGE[0] <= c[2] <= SHOT_XRANGE[1])
                 and (SHOT_YMIN is None or c[3] is None or c[3] >= SHOT_YMIN)]
        cands.sort(key=lambda c: (c[0], c[1], c[2]))
        chosen = None
        for f, _, x, yo in cands[:MAX_TRIALS]:
            trial = actions + [(f, x, yo, True)]
            probe = _Probe(env.sim, PlanController(env.sim, [a for a in trial if a[0] > f0], hold, star_at, f0))
            # 撃つフレームまで進め、その後は 8 フレームずつ、最初に当たったザコが決まるまで進める
            r_, g_ = env.step(ram0, regs0, f - f0 + 1, probe)
            h = None
            for _ in range(6):
                r_, g_ = env.step(r_, g_, 8, probe)
                h = _first_hit(probe.log, f)
                if h is not None:
                    break
            if h is None:
                continue
            fr, slot, before, after = h
            if slot not in order:
                continue
            k = order.index(slot)
            for g in cur:
                if g[0] != k or fr < g[2]:
                    continue
                if g[1] == "pop" and not (before[3] == 1 and after is not None and after[2] == before[2]):
                    continue
                if g[1] == "dmg" and not (before[3] != 1 and (after is None or after[2] == before[2] - 1)):
                    continue
                if g[3] is not None and not (g[3][0] <= fr <= g[3][1]):
                    continue
                chosen = (f, x, yo, g, fr)
                break
            if chosen:
                break
        if not chosen:
            if log:
                log(f"    no shot for phase {phase} goals {[(g[0], g[1]) for g in cur]} (from {lo0})")
            return None
        f, x, yo, g, fr = chosen
        actions = actions + [(f, x, yo, True)]
        meta.append({"f": f, "x": x, "y": yo, "k": g[0], "hit": fr})
        pending.remove(g)
        r2, g2 = env.step(ram0, regs0, f - f0,
                          PlanController(env.sim, [a for a in actions if a[0] > f0], hold, star_at, f0))
        snap = (r2, g2, f)
        if log:
            log(f"    #{g[0]} {g[1]}: fire {f} at x {x:04x}, hit {fr}")
    return actions


def _perfect_frame(env: Env, ram, regs, acts, hold, star_at, frames=900):
    """パーフェクトの加点（$10D22C）が入ったフレーム"""
    ctl = PlanController(env.sim, acts, hold, star_at)
    r, g = ram, regs
    for t in range(0, frames, 3):
        r, g = env.step(r, g, 3, ctl)
        if r[S2 + 0x22C] != ram[S2 + 0x22C]:
            return t + 3
    return None


PRE_WINDOW = None     # 起爆するザコへの撃ち込みを、倒す時刻の何フレーム前から許すか（None: いつでも）


def realize_planned(env: Env, ram, regs, window, hold=None, star=False, pop_order=(), order=None, log=None, steer=(),
                    det_tol=3, lookahead=90):
    """段階 A' の窓を、plan_shots でショットの並びにして、最後まで流してパーフェクトか確かめる。
    det_tol: 起爆のザコに当たってよいフレームの幅（窓の t の前後。tss_plan_faster.py は当てられないとき広げて試す）。
    lookahead: plan_shots の、1 発を探すフレームの幅。戻り値: plan の dict（なければ None）"""
    t, k, preps, hp_k, delay = window
    star_at = 1 if star else None
    goals = []
    for j in pop_order:
        goals.append((j, "pop", 1, None, 0))
    pre_now = [(j, a) for j, a in preps] if delay == 0 else []
    for j, a in pre_now:
        if a == 0:
            if j not in pop_order:
                goals.append((j, "pop", 1, None, 0))
        else:
            goals += [(j, "dmg", 1, None, 0)] * a
    # 起爆するザコへの撃ち込みは早くてよい（ザコが上から降りてくる間なら当てやすく、誘導の判定の時刻とも重ならない）
    pre_from = 1 if PRE_WINDOW is None else max(1, t - PRE_WINDOW)
    goals += [(k, "dmg", pre_from, None, 0)] * (hp_k - 1)
    goals.append((k, "dmg", max(1, t - 50), (t - det_tol, t + det_tol), 1))
    if delay:
        for j, a in preps:
            n_ = 1 if a == 0 else a
            goals += [(j, "pop" if a == 0 else "dmg", t - 10, (t + 1, t + delay + 3), 2)] * n_
    acts = plan_shots(env, ram, regs, goals, order, hold=hold, star_at=star_at, log=log, steer=steer, lookahead=lookahead)
    if acts is None:
        return None
    ctl = PlanController(env.sim, acts, hold, star_at)
    life0 = ram[S2 + 0x14]
    hurt = []

    def watch(t_):
        if bytes(env.sim.u.mem_read(0x100000 + S2 + 0x14, 1))[0] < life0 and not hurt:
            hurt.append(ctl.frame)
        return ctl(t_)
    perfect, n, c, _ = env.run_to_end(ram, regs, max_frames=900, chunk=15, p2_input=watch)
    if hurt and perfect:
        # パーフェクトが決まる前に被弾した（気絶して動けなくなる）手順は使わない
        bonus_at = _perfect_frame(env, ram, regs, acts, hold, star_at)
        if bonus_at is None or hurt[0] <= bonus_at:
            perfect = False
            if log:
                log(f"    hurt at {hurt[0]} before the perfect ({bonus_at})")
    if log:
        log(f"    plan of {len(acts)} shots: perfect={perfect} ({c}/{n})")
    if not perfect:
        return None
    timed = to_timed(env, ram, regs, plan_shots.last_meta, order, steer, hold, star_at, log=log)
    return {"actions": [list(a) for a in acts], "hold": hold, "star": star, "avoid": AVOID, "approach": PLAN_APPROACH, "timed": timed,
            "window": [t, k, [list(p) for p in preps], hp_k, delay]}


# ---------------------------------------------------------------------------------------------
# 誘導の候補を速く選ぶための、爆発の連鎖の見積もり（シミュレーターを使わない）
#
# 倒れたザコは 8 フレーム後に爆風（当たり判定 ±14 ドットが 3 フレーム、その後 ±8 ドットが 18 フレーム）になり、
# 触れたザコに「爆発したザコのもとの体力」だけのダメージを与える。ザコの当たり判定は ±3 ドット。

BLAST = ((8, 11, 0x1100), (11, 29, 0x0B00))     # (爆風が出てからのフレームの範囲, 中心からの距離の上限)
# 爆風は、倒れたザコの速度（+$0C が Y、+$0E が X）を半分（算術右シフト）にして受け継ぎ、そのまま動き続ける（慣性）。
# 編隊が速いほど爆風がずれるので、見積もりでも倒れたときの速度の半分で動かす。False にすると、以前の止まった爆風の見積もり。
BLAST_INERTIA = True


def record_traj(env: Env, ram, regs, frames, inner=None, pop_all=False, star=False):
    """何もしないで（inner の操作で）流したときの {フレーム: {枠: (x, y, 体力, 泡)}}"""
    base_inj = {1: [(0x100000 + S2 + 0x510, 1)]} if star else {}
    mon = Monitor(env.sim, base_inj, inner, pop_on_seen=pop_all)
    log = []

    class _P:
        def __call__(self_, t):
            r = mon(t)
            log.append(_zstate(env.sim))
            return r
    env.step(ram, regs, frames, _P())
    return {i + 1: z for i, z in enumerate(log)}, mon


def chain_estimate(traj, t0, trig):
    """t0 に枠 trig を倒したとき、爆発で倒れる枠の集合（見積もり）"""
    dead = {trig: t0}
    dmg = {}
    queue = [(t0, trig)]
    hp0 = {}
    for f in sorted(traj):
        for i, z in traj[f].items():
            hp0.setdefault(i, z[2])
    while queue:
        queue.sort()
        te, e = queue.pop(0)
        he = hp0.get(e, 1)
        if traj.get(te, {}).get(e) is None and e != trig:
            pass
        pos = None
        for f in range(te, te - 4, -1):
            if e in traj.get(f, {}):
                pos = traj[f][e][:2]
                break
        if pos is None:
            continue
        vx = vy = 0
        if BLAST_INERTIA:
            # 倒れる直前の 1 フレームの動き（= 速度）の半分で、爆風が動き続ける
            for f in range(te, te - 4, -1):
                a0, a1 = traj.get(f, {}).get(e), traj.get(f - 1, {}).get(e)
                if a0 and a1:
                    vx, vy = (a0[0] - a1[0]) >> 1, (a0[1] - a1[1]) >> 1
                    break
        hit = set()
        for a, b, r in BLAST:
            for f in range(te + a, te + b):
                bx, by = pos[0] + vx * (f - te), pos[1] + vy * (f - te)
                for j, z in traj.get(f, {}).items():
                    if j in dead or j in hit:
                        continue
                    if abs(z[0] - bx) <= r and abs(z[1] - by) <= r:
                        hit.add(j)
                        if z[3] == 1:
                            continue           # 泡が付いている: 泡が外れるだけ（とみなす）
                        dmg[j] = dmg.get(j, 0) + he
                        if dmg[j] >= z[2]:
                            dead[j] = f
                            queue.append((f, j))
    return dead


def chain_score(traj, step=3):
    """各フレーム・各ザコを倒したときの連鎖の見積もりのうち最大の (倒れる数, t, 枠)。全体の数も返す"""
    allz = set()
    for z in traj.values():
        allz |= set(z)
    best = (0, None, None)
    hits = 0
    for t in range(1, max(traj) - 30, step):
        for i, z in traj[t].items():
            if z[3] == 1:
                continue
            d = chain_estimate(traj, t, i)
            if len(d) > best[0]:
                best = (len(d), t, i)
                hits = 0
            if len(d) == best[0]:
                hits += 1
    return best + (hits,), len(allz)


def to_timed(env: Env, ram, regs, meta, order, steer, hold, star_at, log=None):
    """plan_shots の結果（撃つフレームで書いた手順）を、当たるフレームを基準にした手順（TimedController）に直し、
    シミュレーターで確かめる。パーフェクトになり、その前に被弾しなければ {"shots", "steer", "perfect_at"}。だめなら None"""
    acts = [(m["f"], m["x"], m["y"], True) for m in meta] + list(steer)
    probe = _Probe(env.sim, PlanController(env.sim, acts, hold, star_at))
    env.step(ram, regs, max(m["hit"] for m in meta) + 2, probe)
    zpos = {fr: z for fr, z in probe.log}
    shots = []
    for m in meta:
        slot = order[m["k"]]
        z = None
        for fr in (m["hit"], m["hit"] - 1, m["hit"] - 2):
            z = zpos.get(fr, {}).get(slot)
            if z:
                break
        if z is None:
            return None
        # 撃ったときの実際の自機の位置（壁で止まっていたり、ザコを避けていたりして、計画の位置と違うことがある）
        mx, my = probe.me.get(m["f"], (m["x"], m["y"]))
        # 撃ったフレームに見込んだ届くまでのフレーム数と、実際（当たったフレーム - 撃ったフレーム）との差 c
        zf, zf1 = zpos.get(m["f"], {}).get(slot), zpos.get(m["f"] - 1, {}).get(slot)
        c = 0
        if zf and zf1:
            kf = TimedController._flight(None, my, zf[1], zf[1] - zf1[1])
            if kf is not None:
                c = (m["hit"] - m["f"]) - kf
        shots.append({"k": m["k"], "h": m["hit"], "dx": mx - z[0], "y": my if m["y"] is not None else None, "c": c})
    st = [(a[0], a[1], a[2]) for a in steer]
    ctl = TimedController(env.sim, shots, st, hold, star_at)
    life0 = ram[S2 + 0x14]
    r, g = ram, regs
    hurt = bonus = None
    for t in range(0, 900, 3):
        r, g = env.step(r, g, 3, ctl)
        if hurt is None and r[S2 + 0x14] < life0:
            hurt = t + 3
        n_, c_, st_ = env.counts(r)
        if st_ != 0 and not env.zako(r):
            if n_ > 0 and c_ + 1 == n_:
                bonus = t + 3
            break
    ok = bonus is not None and (hurt is None or hurt > bonus)
    if log:
        log(f"    timed version: {'perfect' if ok else 'NG'} (over {bonus}, hurt {hurt}, fired {ctl.fired_log})")
    return {"shots": shots, "steer": st, "perfect_at": bonus} if ok else None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rom", required=True)
    ap.add_argument("--bios", default=None)
    ap.add_argument("--record", required=True, help="対戦の記録（ラウンドの局面を土台に使う）")
    ap.add_argument("--frame", type=int, default=None, help="土台にする記録のフレーム（省略するとラウンドの最初）")
    ap.add_argument("--script", type=int, default=0)
    ap.add_argument("--dir", type=int, default=0)
    ap.add_argument("--px", type=lambda v: int(v, 0), default=0xB400)
    ap.add_argument("--step", type=int, default=2)
    a = ap.parse_args()
    import os
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from tss_sim import GameSim
    from tss_record import read_records
    sim = GameSim(a.rom, a.bios)
    base = None
    for r in read_records(a.record):
        if r.ram is None or r.regs is None:
            continue
        if r.ram[0x2528] and r.ram[0x5928] and (a.frame is None or r.frame >= a.frame):
            base = r
            break
    env = Env(sim)
    ram = env.start_script(base.ram, a.script, a.dir, px=a.px, py=0x5800)
    res = find_triggers(env, ram, base.regs, step=a.step, log=lambda s: print(s, flush=True))
    ok = [x for x in res if x[4]]
    print(f"script {a.script} dir {a.dir}: {len(ok)} / {len(res)} (t, zako) pairs give a perfect")


if __name__ == "__main__":
    main()
