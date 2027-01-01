#!/usr/bin/env python3
"""
Twinkle Star Sprites (MAME: twinspri) 2P AI agent - Python side.

MAME 側の tss_p2_agent.lua から毎フレーム状態を受け取り、2P の入力を返します。

使い方:
    python3 tss_p2_agent.py            # 127.0.0.1:5555 で待ち受け
    python3 tss_p2_agent.py --port 6000 --log agent.log
    python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip   # 先読み（tss_sim.py）を使う（要 pip install unicorn）
その後で MAME を起動:
    mame twinspri -autoboot_script tss_p2_agent.lua

decide() を書き換えて AI を作ります。

対戦記録を集める（--record DIR。形式と読み方は tss_record.py）:
    ・AI 対 ゲームの CPU（放っておいて集める）
        Lua の CONFIG: mode = "agent", p1_cpu = true, autostart = true
        python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3 --record rec
        mame twinspri -autoboot_script tss_p2_agent.lua -nothrottle      （速度制限なしで速く回せる）
        ゲームオーバーやコンティニューの画面でも自動でコイン・スタート・A を押して遊び続ける。
    ・あなた（1P）対 AI（2P）
        Lua の CONFIG: mode = "agent", p1_cpu = false, autostart = false。いつもどおり 1P でスタートする
        python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3 --record rec
    ・あなた（1P）対 ゲームの CPU（人の操作のお手本として）
        Lua の CONFIG: mode = "record"（2P はゲームの CPU のまま。何も操作せず、状態を送るだけ）
        python3 tss_p2_agent.py --record rec            （--rom はいらない）
    記録には毎フレームの RAM が入っているので、両方の入力（1P $10FD96 / 2P $10FD9C）、キャラクター
    （$10C007 / $10D007）、体力（$10C014 / $10D014。ラウンド開始時 40、0 になると負け）などを後から取り出せる。
    --record のときは、コンソールに出すログも同じフォルダの agent_log_<日付>_<時刻>.txt に書く（--no-log-file で止める）。

--workers N: 動きの候補の評価（24 フレーム先までの先読み）を、エージェント自身を含む N 個のプロセスで分担する（tss_score_pool.py）。
    選ぶ動きは同じで、評価にかかる時間が 2 で約 1/1.6、3 で約 1/2.1 になる。4 より大きくしても、ほとんど変わらない。

先回り（--no-ahead で止める）: 返事を送った後の空き時間に、先読みした次の局面での判断を済ませておき、次の状態が届いたらすぐに返す
    （class Ahead）。

通信の形式（1 行ずつ、改行区切り、数値は 10 進）:
    MAME -> Python
        S <frame> <x> <y> <slowed 0/1> <shots> <物体の数> <gauge> <gauge_max> <charging 0/1>
          <bombs> <bombing 0/1> <bomb_lock 0/1> <boss 0/1> <boss_x> <boss_y> <boss_hp> <boss_state>
          <death_next_hp> <death_turn> <death_speed> <ticks>
                (ticks: ゲームの処理の回数。Lua が $10BB0A への書き込みを数えた通算で、999.98 秒の上限で止まらない。
                 2026-12-08 より前の Lua にはない)
        O <kind> <x> <y> <dx> <dy> <hp> <harmful 0/1> <ylo> <yhi> <xlo> <xhi> <heading> <dtimer>
                (物体の数だけ。箱がなければ "-"。heading / dtimer は死神の向きと 120 フレームの時計、他は 0)
                <slot> も最後に付く（2P 側のフィールドの枠の番号 0〜29）
        R 65536      (Lua の CONFIG.send_ram の条件のとき。この行の直後に RAM の 64KB が続く)
        C <d0>..<d7> <a0>..<a6> <sp> <sr> <pc>   (R と同じとき。68000 のレジスタ 18 個。先読みに使う)
        E
        M <mode> <p1_cpu 0/1> <perfect_demo 0/1> <side 1/2>
                (つないだ最初に 1 回。Lua の CONFIG.mode・p1_cpu・perfect_demo と、このつながりが操作する側。
                 side = 1 なら、届いた RAM とレジスタの 1P と 2P を入れ替えて見る。README_side.md)
    Python -> MAME
        A <bits> <frame> <next>   bits: 1=上 2=下 4=左 8=右 16=ショット 32=ボム。frame はどの S への返事か。
                           next: 次のフレームに押すと見込む入力（NEXT_HINT。次の返事が遅れたときに MAME の Lua が使う）

座標は内部単位（128 = 1 ドット、Y は上が大きい）。2P のフィールドは
X = 0x9800..0xD000, Y = 0x5000..0xA000。
物体の kind: 1 ザコ, 2 泡ザコ, 3 オーブ, 5 死神, 9-12 送られた攻撃, 20-23 ボス関係。
dx, dy は 1 フレームの移動量。ザコ・送られた攻撃（kind 1-3, 9-12）は物体に記録された値、
死神（kind 5）は向きと速さから計算した値、ボス関係（kind 20-23）は前のフレームとの位置の差
（出た最初のフレームは 0）。それ以外は 0。
gauge は溜めゲージ（$1000 で 1 段階）、gauge_max はその上限（$1000〜$3000）、
charging は溜め撃ちを撃っている最中（この間は A を押しても通常ショットも出ない）。
溜め撃ちは A を「放したフレーム」に、gauge // 0x1000 の段階で出る
（1: キャラ別の溜め撃ち、2: レベル2 の EX、3: 相手側にボスがいなければボスアタック、いればレベル3 の EX）。
bombs はボムの残り数（ラウンド開始時 2、最大 8）、bombing はボムの効果中（この間はショットも出ない）、
bomb_lock はボムを使えない間（B を押しても出ない）。
boss は自分のフィールドにいるボスの本体（種類 20 の物体）。いなければ None。
  boss.hp は体力。送られてくる途中は 0、着くと体力が入り（例 22）、倒されると 0 に戻って落ちていく。
  boss.state はボスの物体の +$40（動きの段階）。ボスの体の部品（種類 21）や弾（22, 23）は objects に入っている。
deaths は自分のフィールドにいる死神（種類 5 の物体）の一覧。位置と体力 hp。
  死神は画面の上から入ってきて、フィールドの外まで動き回る（dx, dy は 0 として届く）。
death_next_hp は次に出る死神の体力（出るたびに +3、上限 100）。
死神の dx, dy は、向き heading（1 周 = 0x8000、0 = 右、反時計回り）と移動速度 death_speed から計算した値
（実際の動きとの差は 1〜2 単位）。死神は 2P の自機の方向（32 方向に丸めた向き）へ、
毎フレーム death_turn ずつ向きを変えながら進む。death_turn は初期 0x40・上限 0x180、
death_speed は初期 0x60・上限 0x100。120 フレームごとに +6 / +4、死神が 1 体消えるたびに +12 / +8 され、
ラウンド開始時にしか戻らない。
箱（ylo..xhi）は物体の位置からの相対値。
"""
import argparse
import gc
from tss_side import swap_ram, swap_regs, swap_addr
import math
import os
import select
import tss_speeds as SPD
import tss_attack_formula as AF
import socket
import struct
import sys
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
try:
    import _tss_fastsim as _FS          # 死神の予測の C 版（DEATH_C）。ない・古いときは Python で計算する
except ImportError:
    _FS = None

UP, DOWN, LEFT, RIGHT, FIRE, BOMB = 1, 2, 4, 8, 16, 32
DOT = 128
FIELD_X = (0x5000 + 0x4800, 0x8800 + 0x4800)
FIELD_Y = (0x5000, 0xA000)


@dataclass
class Obj:
    kind: int
    x: int
    y: int
    dx: int
    dy: int
    hp: int
    harmful: bool
    box: Optional[tuple]  # (ylo, yhi, xlo, xhi) relative, or None
    heading: int = 0      # 死神（kind 5）の向き。1 周 = 0x8000、0 = 右、反時計回り
    dtimer: int = 0       # 死神の 120 フレームの時計（0 になると速さが上がり、119 に戻る）
    slot: int = -1        # 2P 側のフィールドの枠の番号（0〜29）


@dataclass
class Coin:
    """2P 側のコイン（フィールドの枠 31）"""
    x: int
    y: int
    dx: int
    dy: int
    state: int      # 1 = 取れる（斜めに 1 ドット/フレームで動き、壁で跳ね返る）、2 = 運ばれている（画面の上を横切る物体の下）
    face: int       # 今の面: 0 = 点数、1 = ボム、2 = 星（取ったときの面の効果が出る）
    type: int       # 1 = ボムコイン（面が 0 と 1 で入れ替わる）、0 = 星コイン（0 と 2）
    bounces: int    # 跳ね返った回数（5 回を超えると跳ね返らずに外へ出て消える）

    @property
    def is_bomb_coin(self) -> bool:
        return self.type == 1


@dataclass
class Boss:
    x: int
    y: int
    hp: int
    state: int
    dx: int = 0      # 前のフレームとの位置の差（種類 20 の物体から）
    dy: int = 0


@dataclass
class State:
    frame: int
    x: int
    y: int
    slowed: bool
    shots: int
    gauge: int = 0
    gauge_max: int = 0
    charging: bool = False
    bombs: int = 0
    bombing: bool = False
    bomb_lock: bool = False
    boss: Optional[Boss] = None
    death_next_hp: int = 0
    death_turn: int = 0
    death_speed: int = 0
    ram: Optional[bytes] = None     # RAM $100000-$10FFFF（Lua の CONFIG.send_ram の条件のとき届く）
    ticks: Optional[int] = None     # ゲームの処理の回数（Lua の TICK.n。通算。$10BB0A と違い 999.98 秒の上限で止まらない。古い Lua は None）
    regs: Optional[Tuple[int, ...]] = None   # 68000 のレジスタ 18 個（d0..d7, a0..a6, sp, sr, pc。RAM と一緒に届く）
    objects: List[Obj] = field(default_factory=list)
    coin: Optional[Coin] = None     # 2P 側のコイン（なければ None）

    @property
    def boss_shots(self) -> List["Obj"]:
        """ボスの弾（種類 22 = ボムで消える、23 = ボムで消えない）の一覧。dx, dy は前のフレームとの位置の差"""
        return [o for o in self.objects if o.kind in (22, 23)]

    @property
    def deaths(self) -> List["Obj"]:
        """自分のフィールドにいる死神（種類 5）の一覧"""
        return [o for o in self.objects if o.kind == 5]

    @property
    def level(self) -> int:
        """今 A を放したときの溜め撃ちの段階（0〜3）"""
        return self.gauge // 0x1000

    @property
    def level_max(self) -> int:
        """今溜められる最大の段階"""
        return self.gauge_max // 0x1000


def parse_state(lines: List[str]) -> State:
    h = lines[0].split()
    st = State(int(h[1]), int(h[2]), int(h[3]), h[4] == "1", int(h[5]))
    if len(h) >= 10:
        st.gauge, st.gauge_max, st.charging = int(h[7]), int(h[8]), h[9] == "1"
    if len(h) >= 13:
        st.bombs, st.bombing, st.bomb_lock = int(h[10]), h[11] == "1", h[12] == "1"
    if len(h) >= 18 and h[13] == "1":
        st.boss = Boss(int(h[14]), int(h[15]), int(h[16]), int(h[17]))
    if len(h) >= 19:
        st.death_next_hp = int(h[18])
    if len(h) >= 21:
        st.death_turn, st.death_speed = int(h[19]), int(h[20])
    if len(h) >= 22:
        st.ticks = int(h[21])
    for ln in lines[1:]:
        p = ln.split()
        if p and p[0] == "K" and len(p) >= 9:
            st.coin = Coin(*(int(v) for v in p[1:9]))
            continue
        if not p or p[0] != "O":
            continue
        box = None if p[8] == "-" else tuple(int(v) for v in p[8:12])
        st.objects.append(Obj(int(p[1]), int(p[2]), int(p[3]), int(p[4]), int(p[5]),
                              int(p[6]), p[7] == "1", box, int(p[12]) if len(p) > 12 else 0,
                              int(p[13]) if len(p) > 13 else 0,
                              int(p[14]) if len(p) > 14 else -1))
    if st.boss:
        for o in st.objects:
            if o.kind == 20:
                st.boss.dx, st.boss.dy = o.dx, o.dy
                break
    return st


def state_from_ram(ram: bytes, regs, frame: int, ticks: Optional[int], hitbox, prev: Optional[State] = None) -> State:
    """RAM（2P 側の見え方）から、Lua の read_state と同じ局面を作る。先回り（AHEAD）で、先読みした次の局面を考えるときに使う。
    hitbox(番地): 絵の当たり判定の箱（先読みの hitbox）。prev: 1 つ前の局面（ボス関係の物体の移動量は、位置の差から求める）"""
    v = 0xD000
    u16 = lambda a: ram[a] << 8 | ram[a + 1]
    st = State(frame, u16(0x5902), u16(0x5900), ram[0x5978] != 0,
               sum(1 for a in range(0x5B00, 0x5F00, 0x100) if ram[a + 0x28] and ram[a + 0x68]),
               u16(v + 0x88), u16(v + 0x8A), ram[v + 0x84] != 0, ram[v + 0x21], ram[v + 0x30] != 0, ram[v + 0x31] != 0,
               None, ram[v + 0x288], u16(v + 0x28C), u16(v + 0x28E), ram, ticks, regs)
    old = {o.slot: o for o in prev.objects if 20 <= o.kind <= 23} if prev is not None else {}
    for slot in range(30):
        a = 0x3400 + slot * 0x100
        if not ram[a + 0x28]:
            continue
        kind, hp = ram[a + 0x7B], ram[a + 0x90]
        y, x = _S4H.unpack_from(ram, a)[:2]
        dx = dy = heading = dtimer = 0
        if 1 <= kind <= 3 or 9 <= kind <= 12:
            dx, dy = _S2h.unpack_from(ram, a + 0x68)
        elif 20 <= kind <= 23:
            o = old.get(slot)
            if o is not None and o.kind == kind:
                dx, dy = ((x - o.x + 0x8000) & 0xFFFF) - 0x8000, ((y - o.y + 0x8000) & 0xFFFF) - 0x8000
        elif kind == 5:
            heading, dtimer = u16(a + 0xD4), u16(a + 0x6C)
            r = heading * 2 * math.pi / 0x8000
            dx, dy = math.floor(st.death_speed * math.cos(r) + 0.5), math.floor(st.death_speed * math.sin(r) + 0.5)
        if kind == 20 and st.boss is None:
            st.boss = Boss(x, y, hp, ram[a + 0x40], dx, dy)
        st.objects.append(Obj(kind, x, y, dx, dy, hp, ram[a + 0x96] != 0, hitbox(0x100000 + a), heading, dtimer, slot))
    c = 0x5300
    if ram[c + 0x28]:
        dy, dx = _S2h.unpack_from(ram, c + 0x0C)
        st.coin = Coin(u16(c + 2), u16(c), dx, dy, ram[c + 0x40], ram[c + 0x65], ram[c + 0x63], ram[c + 0x62])
    return st


_S4H, _S2h = struct.Struct(">4H"), struct.Struct(">2h")


# ---------------------------------------------------------------------------
# 死神の動きの再現（ゲームの処理を 16 ビットの計算のまま写したもの）
#   向きを決める $029754 / 向きを変える $023CF6 / 進む $0297DC / 速さを上げる $023D44
# ---------------------------------------------------------------------------
# sin の表（BIOS $C04000 と同じ値。i = 0..63、1/4 周 = 64）
_SIN = [round(65536 * math.sin(i * math.pi / 128)) for i in range(64)]
# 32 方向に丸めるときの境目（P ROM $01139C。tan(5.625°), tan(16.875°), ... の 16.16 固定小数点）
_TAN = [0x1937, 0x4DA8, 0x88D4, 0xD218, 0x137EF, 0x1DEF3, 0x34BEC, 0xA270D]
P2_XOFS = 0x4800


def death_target_dir(dx_pos: int, dy_pos: int, tx: int, ty: int) -> int:
    """死神 (dx_pos, dy_pos) から目標 (tx, ty) への向き（32 方向に丸めた値、1 周 = 0x8000）"""
    neg_y = neg_x = False
    d1 = (ty - dy_pos) & 0xFFFF
    if ty < dy_pos:
        neg_y = True
        d1 = (dy_pos - ty) & 0xFFFF
    if tx == dx_pos:
        d3 = 0xFFFFFFFF
    else:
        d2 = (tx - dx_pos) & 0xFFFF
        if tx < dx_pos:
            neg_x = True
            d2 = (dx_pos - tx) & 0xFFFF
        q1, r1 = divmod(d1, d2)
        q2 = ((r1 << 16) // d2) & 0xFFFF
        d3 = ((q1 & 0xFFFF) << 16) | q2
    k = 7
    while k >= 0 and not (d3 >= _TAN[k]):
        k -= 1
    ang = (k + 1) * 8
    if neg_x:
        ang = 0x80 - ang
    if neg_y:
        ang = 0x100 - ang
    return (ang << 7) & 0xFFFF


def death_turn_step(heading: int, target: int, turn: int) -> int:
    """向きを target の方へ turn だけ回す（近い回り方。ぴったり合わせる処理はない）"""
    d1, d0 = heading, target
    if d1 <= 0x4000:
        d2 = d1 + 0x4000
        if d0 == d1:
            return d1
        add = (d0 > d1) and (d0 < d2)
    else:
        d2 = d1 - 0x4000
        if d0 == d1:
            return d1
        add = (d0 > d1) or (d0 < d2)
    if add:
        d1 = (d1 + turn) & 0xFFFF
        if d1 & 0x8000:
            d1 = (d1 - 0x8000) & 0xFFFF
    else:
        d1 = (d1 - turn) & 0xFFFF
        if d1 & 0x8000:
            d1 = (d1 + 0x8000) & 0xFFFF
    return d1


def death_move_step(x: int, y: int, heading: int, speed: int):
    """向き heading に speed だけ進んだ位置"""
    d1 = (heading >> 7) & 0x1FF
    neg_y = neg_x = False
    if d1 > 0x80:
        neg_y = True
        d1 = 0x100 - d1
    if d1 == 0x40:
        y = (y + (-speed if neg_y else speed)) & 0xFFFF
        return x, y
    if d1 > 0x40:
        neg_x = True
        d1 = 0x80 - d1
    if d1 == 0:
        x = (x + (-speed if neg_x else speed)) & 0xFFFF
        return x, y
    vy = (_SIN[d1] * speed) >> 16
    vx = (_SIN[0x40 - d1] * speed) >> 16
    y = (y + (-vy if neg_y else vy)) & 0xFFFF
    x = (x + (-vx if neg_x else vx)) & 0xFFFF
    return x, y


def predict_deaths(s: "State", frames: int, me_path=None, freeze: int = 0):
    """死神の動きを frames フレーム先まで再現する。

    me_path: 自機の位置を返す関数 f(t) -> (x, y)。t フレーム後の自機の位置（t = 0 は今の位置）。
             省略すると今の位置のまま。
             死神は自機が動く前に向きを決めるので、t フレーム目の死神は t-1 フレーム後の自機を狙う
             （MAME の記録と比べて確認済み）。
    戻り値: 死神ごとの予測のリスト。各予測は [(x, y, heading), ...]（t = 1..frames）。
            途中でフィールドの外に出て消える場合は、そこで打ち切られる。
    死神が複数いるときは、旋回速度と移動速度を共有するので、まとめて計算する。
    freeze: 始めの何フレームは、ゲーム全体が止まっていて死神も動かないか（$10BB40 = 1 の間。death_arrival を参照）。
    """
    turn, speed = s.death_turn, s.death_speed
    ds = [[d.x, d.y, d.heading, d.dtimer, True] for d in s.deaths]
    out = [[] for _ in ds]
    for t in range(1, frames + 1):
        tx, ty = me_path(t - 1) if me_path else (s.x, s.y)
        for i, d in enumerate(ds):
            if not d[4]:
                continue
            if t <= freeze:
                out[i].append((d[0], d[1], d[2]))
                continue
            x, y, h, tm, _ = d
            tgt = death_target_dir(x, y, tx, ty)
            h = death_turn_step(h, tgt, turn)
            x, y = death_move_step(x, y, h, speed)
            if tm:
                tm -= 1
            else:
                tm = 0x77
                turn = min(turn + 6, 0x180)
                speed = min(speed + 4, 0x100)
            if not (0x3800 < y < 0xB800) or not (0x3800 < ((x - P2_XOFS) & 0xFFFF) < 0xA000):
                d[4] = False          # フィールドの外に出て消える（このとき旋回 +12・移動 +8）
                turn = min(turn + 12, 0x180)
                speed = min(speed + 8, 0x100)
                continue
            d[0], d[1], d[2], d[3] = x, y, h, tm
            out[i].append((x, y, h))
    return out


# 死神の予測（death_arrival・Agent.death_escape_cont）を C で行う（fastsim_src/fs_death.h。--no-death-c で止める。2026-12-23）。
# 結果は Python の計算と同じ（check_fastsim.py の「reaper prediction」の行）。C で扱わない値（壊れた局面など）のときは Python で計算する
DEATH_C = True


def _death_args(s: "State"):
    """C に渡す死神の一覧"""
    return [((d.x, d.y, d.heading, d.dtimer), tuple(d.box or DEATH_BOX)) for d in s.deaths]


DEATH_LOOK = 600         # 死神の到達を何フレーム先まで調べるか
DEATH_ME_BOX = (-3 * 128, 3 * 128, -3 * 128, 3 * 128)   # 自機の箱が分からないときの代わり
DEATH_BOX = (-8 * 128, 8 * 128, -8 * 128, 8 * 128)      # 死神の箱が分からないときの代わり


def player_box(s: "State"):
    """2P の自機の今の当たり判定の箱 (ylo, yhi, xlo, xhi)。--rom があれば、絵の一覧表（P ROM $040000）から求める"""
    if GAME_SIM is None or s.ram is None:
        return None
    try:
        import struct as _st
        o = 0x5900
        fid = _st.unpack(">H", s.ram[o + 8:o + 10])[0]
        p, = _st.unpack(">I", bytes(GAME_SIM.u.mem_read(0x040000 + fid, 4)))
        if p < 8 or p >= 0x300000:
            return None
        f8, f6, f4, f2 = _st.unpack(">hhhh", bytes(GAME_SIM.u.mem_read(p - 8, 8)))
        if f2 == 0 and f4 == 0 and f6 == 0 and f8 == 0:
            return None
        y1, y2 = -f2, -f6
        x1, x2 = (-f8, -f4) if s.ram[o + 0x21] >= 0x80 else (f4, f8)
        return (min(y1, y2), max(y1, y2), min(x1, x2), max(x1, x2))
    except Exception:
        return None


FREEZE_LEN = 35          # $10BB40 = 1（ゲーム全体が止まる）が続く、ゲームの処理の回数（MAME の記録で 14 回とも 35。画面のフレームでは 46〜47）

# 気絶が解けた後の無敵時間（INV_DEATH。--no-inv-death で止める）: 自機（2P）の +$7C（$10597C、ワード）が残りのゲームの処理の回数。
# 使っていないときは $FFFF。2026-12-07 の MAME の記録（tss_fdeath3.inp）では、気絶が解けた 122722 フレームに 59 になり、
# 1 ずつ減って 122786 フレームごろに $FFFF に戻った。この間は死神にもザコにも当たらない（fastsim で確認）。
# 死神の到達予測（death_arrival）では、この間に重なっても届いたことにしない
INV_DEATH = True
INV_ADDR = 0x597C


def death_arrival(s: "State", frames: int = DEATH_LOOK, me=None, me_box=None, margin: int = 0, freeze: int = 0,
                  me_path=None):
    """死神の軌道を予測し、自機が me（省略すると今の位置）にとどまるとき、死神が自機に届くか・届くなら何フレーム後かを求める。

    死神の動き（predict_deaths）: 毎フレーム、自機への向き（32 方向に丸める）へ旋回速度だけ向きを変え、移動速度で進む。
    旋回速度・移動速度は 120 フレームごと・死神が 1 体消えるたびに上がる（死神どうしで共有）。フィールドの外へ出ると消える。
    届く = 死神の箱と自機の箱のすき間が margin 以下になる（margin = 0 で重なる）。
    me_path: 自機が動く場合の位置 f(t) -> (x, y)（t フレーム後。t = 0 は今）。渡すと me より優先する
             （パーフェクトの手順の通り道など。tss_perfect_play.PerfectPlayer._death_check）。
    freeze: ゲーム全体が止まっている残りのフレーム数（$10BB40 = 1 の間。この間は死神も動かない）。
            $10BB40 = 3（ラウンドの終わり）のときは、死神はもう動かないので、届かない扱いにする。
    MAME の記録の局面 65 個で、ゲームの処理（自機は動かない）と比べ、届くと予測した 55 個はすべて同じフレームに届いた
    （ほかの物体に当たってはじかれた・ラウンドが終わった局面は除く）。

    無敵時間（INV_DEATH）: 自機の +$7C が残っている間（t がその値以下）は、重なっても届いたことにしない。

    戻り値: s.deaths と同じ順の一覧。各要素は dict:
        hit_t   届く最初のフレーム（t フレーム後。1 = 次のフレーム）。届かなければ None
        min_gap 調べた範囲（届くまで、または消えるまで）で、いちばん近づいたときのすき間（内部単位。0 以下は重なり）
        min_t   いちばん近づくフレーム
        exit_t  フィールドの外へ出て消えるフレーム（frames までに消えなければ None）
        slot    フィールドの枠の番号
    """
    if not s.deaths:
        return []
    mx, my = me if me is not None else (s.x, s.y)
    path = me_path or (lambda t: (mx, my))
    mbox = me_box or player_box(s) or DEATH_ME_BOX
    if s.ram is not None and s.ram[0xBB40] == 3:
        freeze = frames
    inv = 0
    if INV_DEATH and s.ram is not None:
        w = (s.ram[INV_ADDR] << 8) | s.ram[INV_ADDR + 1]
        inv = 0 if w == 0xFFFF else w
    if DEATH_C and hasattr(_FS, "death_arrival"):
        try:
            res = _FS.death_arrival(_death_args(s), s.death_turn, s.death_speed,
                                    [path(t) for t in range(frames + 1)] if me_path else (mx, my),
                                    frames, freeze, inv, margin, tuple(mbox))
        except (TypeError, OverflowError):        # 整数でない位置など
            res = None
        if res is not None:
            return [{"slot": d.slot, "hit_t": h, "min_gap": g, "min_t": t, "exit_t": e} for d, (h, g, t, e) in zip(s.deaths, res)]
    preds = predict_deaths(s, frames, me_path=path, freeze=freeze)
    out = []
    for d, dpath in zip(s.deaths, preds):
        box = d.box or DEATH_BOX
        r = {"slot": d.slot, "hit_t": None, "min_gap": 1 << 30, "min_t": None,
             "exit_t": (len(dpath) + 1) if len(dpath) < frames else None}
        for t, (x, y, _h) in enumerate(dpath, 1):
            px_, py_ = path(t)
            g = _gap(px_, py_, mbox, x, y, box)
            if g < r["min_gap"]:
                r["min_gap"], r["min_t"] = g, t
            if g <= margin and t > inv:
                r["hit_t"] = t
                break
        out.append(r)
    return out


# ---------------------------------------------------------------------------
# 先読み（tss_sim.py。ゲーム本来の処理を 68000 エミュレーターで実行する）
# ---------------------------------------------------------------------------
# ゲーム内時間（ゲームの処理の回数 $10BB0A）の上限。999.98 秒でここに止まり、その後はゲームが進んでも増えない
LOGIC_CAP = 59999
LOGIC_CAP_B = LOGIC_CAP.to_bytes(2, "big")
GAME_SIM = None          # main() で --rom を指定すると作られる
# 気絶中の連打: 自機（2P）の状態 $105940 が 6（気絶）の間、この 2 つを 1 フレームごとに交互に押す。
# 気絶の時間（自機の +$68）は、押した瞬間のボタン（$10D0C3）1 つにつき 4 減る（毎フレーム 2 ずつも減る）。
# ボム（B）は回復した瞬間に押していると出てしまうので使わない。シミュレーターでの比較（2026-12-03 のテストプレイの気絶の局面、
# 残り 177）: 何もしない 55 フレーム（その間に再び被弾）/ 上・右・A を 1 フレームおき 24 / この押し方 16 / 全ボタン 1 フレームおき 15
STUN_MASH = True
# ゲームの処理の途中で届いた局面（処理落ちで、1 フレームに処理が終わらなかったとき。PC が次のフレームを待つループ
# $00492A〜$00492F の外）では考えず、前の入力のままにする（MID_LOGIC_SKIP。--no-mid-logic-skip で止める）。
# その局面からの先読みは、ゲームの処理の途中から始まるので、進まない（すべての物体が止まったまま）ことがあり、
# 「どの方向でも当たらない」と誤って判断する（2026-12-04 のテストプレイ 20261204_213313 の 37143 フレーム目の被弾）。
# この局面への返事は、次の局面（同じ処理の回の終わり。次のフレームを待つループ）への返事で上書きされるので、考えなくてよい
MID_LOGIC_SKIP = True
FRAME_WAIT_PC = (0x00492A, 0x00492F)
# 返事「A <bits> <frame> <next>」の 3 つ目の数に、次のフレームに押すと見込む入力を付ける（NEXT_HINT）。
# MAME の Lua は、次のフレームへの返事が py_timeout までに来なかったとき、前の入力のままにする代わりにこれを使う。
# 見込みは、手順の実行中は PerfectPlayer.next_hint（かわす動きの続き・手順のコントローラーの次の入力）、ふだんは
# Agent.next_hint（選んだ動きの並びの次の動き）。False（--no-next-hint）なら今の入力と同じ値を付ける（前の入力のままと同じ）
NEXT_HINT = True


def _next_hint(obj, bits):
    """obj.next_hint(bits)（bits は今返す入力）の値。例外が出たら None（今の入力を返す処理は止めない）"""
    try:
        return obj.next_hint(bits)
    except Exception:
        return None
def _survey_note(perfect, st, cat, agent):
    """編隊が出たときの自機の位置の調べ（tss_start_survey）に、このフレームの分類を渡す。例外は出さない"""
    sv = getattr(perfect, "survey", None)
    if sv is None:
        return
    try:
        sv.note(st.frame, cat, getattr(agent, "charge_fire", None) is not None)
    except Exception:
        pass


def _survey_cat(agent, perfect, st, g0, bits):
    """ふだんの動きのフレームの分類（tss_start_survey の「分類」）。g0: prep_goal が返した待つ位置（decide の前の agent.goal）"""
    if g0 is None:
        return f"noprep:{getattr(perfect, 'prep_why', None) or '-'}"
    g = agent.goal
    if g is None or g[2] != g0[2] or (g[0], g[1]) != (g0[0], g0[1]):
        return f"over:{g[2] if g is not None else 'none'}"
    want = agent.preferred(st)
    if want == STAY:
        return "at"
    move = bits & (UP | DOWN | LEFT | RIGHT)
    opp = (RIGHT if want & LEFT else 0) | (LEFT if want & RIGHT else 0) | (DOWN if want & UP else 0) | (UP if want & DOWN else 0)
    return "toward" if (move & want) and not (move & opp) else "dodge"


STUN_PATTERN = (0x15, 0x0A)     # 上・左・A / 下・右
STUN_STATE = 6
# はじかれた硬直（$105940 = 5）と気絶（6）: この間は動けず、ボムも出せない。体力が少ないとき（2026-12-07 の試験では 4）は、
# ザコに触れても体力は減らずに、この状態になる。先読みで体力が減らなくても、この状態に入るなら被弾とみなす
# （HIT_STATES_REAL。--no-stun-hit で止める。2026-12-07 の試験のラウンド 3: 体力 4 でザコに触れて硬直・気絶が続き、
# ボムを 7 個持ったまま死神に捕まった。123070 フレームの局面では、どの方向でも 8〜23 フレームでザコに触れ、ボムだけが防げた）
HIT_STATES = (5, 6)
HIT_STATES_REAL = True

PERFECT = None           # 編隊のパーフェクトの手順（tss_perfect_play.PerfectPlayer）。main() の --perfect で読み込む
CHARGE = None            # 溜め撃ちのエキストラアタック（tss_charge.ChargeEX）。main() で作る（--no-charge-ex で止める）
ORB_CHARGE = None        # オーブの編隊で溜め撃ち（段階 1）を溜めておき、オーブを起爆する（tss_orb_charge.OrbCharge）。main() で作る（--no-orb-charge で止める）
BOSS_CHARGE = None       # 自分が送ったボスの攻撃に合わせて、溜め撃ち（段階 2）のエキストラアタックを届かせる（tss_boss_charge.BossCharge）。main() で作る（--no-boss-charge で止める）
BOSS_LURE = None         # 返ってきたリバースアタックをザコの爆風に誘い込み、ボスアタックを送る（tss_boss_lure.BossLure）。main() で作る（--no-boss-lure で止める）
REVERSE_SHOT = None      # ティンカー＆リンカーの溜め撃ちでリバースアタックを壊し、エキストラアタックを送る（tss_reverse_shot.ReverseShot）。main() で作る（--no-reverse-shot で止める）
ZAKO_CLEAR = None        # 残ったザコを撃って片付ける（tss_zako_paths.ZakoClear）。main() で経路の表を読み込む（--no-zako-clear で止める）


def predict_field(s: "State", frames: int, p2_input=None, kinds=None, p1_input=None):
    """ゲームのロジックを丸ごと frames フレーム進めたときの、2P 側のフィールドの物体。

    ザコの編隊（これから出る編隊を含む）、送られた攻撃（エキストラアタック・ボスアタックを含む）、
    ボスとその弾、死神、連爆の爆発、2P の自機の動きとショットが、すべてゲーム本来の処理で動く。
    p2_input(t): t フレーム目（1〜frames）の 2P の入力（A <bits> と同じビット）。省略すると何も押さない。
    p1_input(t): 1P（相手）の入力。省略すると、今押しているボタンを押し続けるものとする。
    kinds: 返す物体の種類を絞る（例 (1, 2, 3) でザコだけ、(9, 10, 11, 12) で送られた攻撃だけ）。
    戻り値: [t=1 の一覧, t=2 の一覧, ...]。各一覧は [(slot, kind, x, y, hp), ...]。
            RAM が届いていないか、--rom が指定されていなければ None。

    レジスタ（C の行）が届いていれば、MAME の CPU が止まった場所から主な流れをそのまま続ける
    （GameSim.predict_run）。連爆の演出などで主な流れが途中で次のフレームを待つ場面も、ゲームと同じ順に進む。
    届いていなければ、1 フレームごとに「前の処理 → 物体の処理 → 後の処理」を呼ぶ方式（predict_field）。
    処理落ちのフレームは予測できない（ゲームでは 1 フレーム飛ぶ）。
    """
    if GAME_SIM is None or s.ram is None:
        return None
    pin = _input_fn(p2_input)
    if p1_input is None:
        held1 = s.ram[0xFD96]
        p1_input = lambda t: held1
    if s.regs is not None:
        return GAME_SIM.predict_run(s.ram, s.regs, frames, kinds=kinds, p2_input=pin, p1_input=p1_input)
    return GAME_SIM.predict_field(s.ram, frames, kinds=kinds, p2_input=pin, p1_input=p1_input)


def _input_fn(p):
    """入力の指定（関数・整数・None）を「t → ビット」の関数にし、A <bits> のビットを BIOS の並びに変える"""
    if p is None:
        return None
    f = p if callable(p) else (lambda t, v=p: v)
    return lambda t: to_bios_bits(f(t))


def to_bios_bits(bits: int) -> int:
    """A <bits>（1 上 2 下 4 左 8 右 16 A 32 B）を BIOS のパッドの値（1 上 2 下 4 左 8 右 16 A 32 B …）にする"""
    return bits & 0x3F


def predict_attacks(s: "State", frames: int, p2_input=None, p1_input=None):
    """送られた攻撃（種類 9〜12）だけを返す predict_field。
    戻り値: [t=1 の一覧, ...]。各一覧は [(slot, kind, x, y, hp), ...]。使えなければ None。"""
    return predict_field(s, frames, p2_input=p2_input, kinds=(9, 10, 11, 12), p1_input=p1_input)


def predict_boss(s: "State", frames: int, me_path=None):
    """ボス関係の物体（本体 20、部品 21、弾 22/23）だけを動かす軽い先読み。
    戻り値: [t=1 の一覧, ...]。各一覧は [(slot, kind, x, y), ...]。使えなければ None。
    me_path: 自機の位置を返す関数 f(t) -> (x, y)（t = 0 は今の位置）。省略すると動かないものとする。"""
    if GAME_SIM is None or s.ram is None:
        return None
    return GAME_SIM.predict(s.ram, frames, me_path)


# ---------------------------------------------------------------------------
# ここを書き換えて AI を作る
# ---------------------------------------------------------------------------
def edge_room(x: int, y: int) -> int:
    """2P の自機の位置からフィールドの上下左右の端までの最小の距離（内部単位）"""
    return min(x - FIELD_X[0], FIELD_X[1] - x, y - FIELD_Y[0], FIELD_Y[1] - y)


# コインが跳ね返る範囲（2P 側。P ROM $0237B6〜$023808）
COIN_X = (0x5000 + 0x4800, 0x8800 + 0x4800)
COIN_Y = (0x5000, 0xA800)

STAY = 0
MOVES = (STAY, UP, DOWN, LEFT, RIGHT, UP | LEFT, UP | RIGHT, DOWN | LEFT, DOWN | RIGHT)
# 避ける物体の種類
#   1 編隊ザコ / 2 泡ザコ / 3 オーブ / 5 死神 / 9〜12 送られた攻撃
#   20 ボスの本体 / 21 ボスの体の部品（本体と一緒に動く体の一部なので本体と同じく避ける）/ 22, 23 ボスの弾
DODGE_KINDS = (1, 2, 3, 5, 9, 10, 11, 12, 20, 21, 22, 23)


def _gap(ax, ay, abox, bx, by, bbox) -> int:
    """2 つの箱のすき間（内部単位）。重なっていれば 0 以下（深く重なるほど小さい）。
    箱は (ylo, yhi, xlo, xhi) の相対値。X と Y のすき間の大きいほう（チェビシェフ距離）。"""
    gx = max(bx + bbox[2] - (ax + abox[3]), ax + abox[2] - (bx + bbox[3]))
    gy = max(by + bbox[0] - (ay + abox[1]), ay + abox[0] - (by + bbox[1]))
    return max(gx, gy)


# 候補の先読みを、2P の体力が減ったフレームで打ち切る（--no-stop-on-hit で止める）。
# 打ち切った候補は、被弾した後のフレームを評価に使わない（最小のすき間・ボムコイン・最後の位置は被弾までの値）。
# 候補の並べ方は「本当に体力が減るフレーム」がいちばん先なので、変わりうるのは、同じフレームに被弾する候補どうしの順だけ
STOP_ON_HIT = True


def path_min_gap(sim, frames):
    """sim.predict_run（kinds を渡したもの）の戻り値 frames と、sim.last_player_path / last_boxes から、各フレームの
    2P の自機と物体の箱のすき間の最小を求める（score_candidate と同じ計算。Agent.SAFE_GAP で頭打ち）。
    手順に戻る動きの先読み（tss_perfect_play.PerfectPlayer._return_run）で使う"""
    path, boxes = sim.last_player_path, sim.last_boxes
    min_gap = Agent.SAFE_GAP
    for t, objs in enumerate(frames):
        if t >= len(path):
            break
        mx, my = path[t]
        bx = boxes[t] if t < len(boxes) else {}
        mbox = bx.get("me") or Agent.ME_BOX
        for slot, kind, ox, oy, hp in objs:
            g = _gap(mx, my, mbox, ox, oy, bx.get(slot) or Agent.OBJ_BOX)
            if g < min_gap:
                min_gap = g
    return min_gap


def score_candidate(sim, ram: bytes, regs, inputs, kinds, margin, safe_gap, me_box, obj_box, value_t=None):
    """候補の入力 inputs（t = 1.. の 2P の入力の並び）でゲームを進めたときの
    (最初に当たるフレーム, 最小のすき間, ボムが増えたか, コインを無駄に取ったか, ボムコインまでの最小の距離, 評価,
     本当に体力が減るフレーム, 最後の位置の端までの余裕)。
    本当に体力が減るフレーム: 先読みの中で 2P の体力（$10D014）が減った最初のフレーム（減らなければ len(inputs) + 1）。
    最初に当たるフレームは箱のすき間が margin 以下になったフレームで、余裕を持たせた判定。こちらは実際の被弾。
    端までの余裕: 最後の位置からフィールドの上下左右の端までの最小の距離（内部単位）。
    評価: VALUE_NET（--value で読み込む学習済みの評価）があれば、先読みの最後の局面で 2P が勝つ見込み（0〜1）。
    なければ 0。value_t はその局面がラウンドの始めから何フレーム目か。
    当たらなければ最初に当たるフレームは len(inputs) + 1。すき間は safe_gap で頭打ち。
    「コインを無駄に取った」は、ボムコインがボムの面でないときに自機の近くで消えた（点数の面で取った）こと。
    ボムコインまでの距離は内部単位（チェビシェフ距離）。ボムコインがないか、ボムが 8 個なら 0。
    sim は GameSim（record_boxes = True にしておく）。1P（相手）は今押しているボタンを押し続けるものとする。"""
    n = len(inputs)
    p2 = lambda t: inputs[t - 1]
    held1 = ram[0xFD96]
    p1 = lambda t: held1
    if regs is not None and getattr(sim, "FAST_INPUTS", False):
        # C の先読み（tss_fastsim）: 入力は並びと整数で渡し（途中で Python を呼ばない）、
        # STOP_ON_HIT なら体力が減ったフレームで打ち切る（その先は評価に使わないので省く）
        frames = sim.predict_run(ram, regs, n, kinds=kinds, p2_input=list(inputs), p1_input=held1,
                                 stop_on_hit=STOP_ON_HIT)
    elif regs is not None:
        frames = sim.predict_run(ram, regs, n, kinds=kinds, p2_input=p2, p1_input=p1)
    else:
        frames = sim.predict_field(ram, n, kinds=kinds, p2_input=p2, p1_input=p1)
    path, boxes = sim.last_player_path, sim.last_boxes
    first_hit, min_gap = n + 1, safe_gap
    for t, objs in enumerate(frames):
        if t >= len(path):
            break
        mx, my = path[t]
        bx = boxes[t] if t < len(boxes) else {}
        mbox = bx.get("me") or me_box
        # 今は当たらない物体（出てくる途中など）も、先で当たるようになるので避ける対象に入れる
        for slot, kind, ox, oy, hp in objs:
            g = _gap(mx, my, mbox, ox, oy, bx.get(slot) or obj_box)
            if g < min_gap:
                min_gap = g
            if g <= margin and first_hit > t + 1:
                first_hit = t + 1
    # ボムコイン
    bombs0 = ram[0xD021]
    bomb_gain = wasted = False
    coin_dist = 0
    if bombs0 < 8:
        prev_coin = None
        coin_dist = None
        for t in range(min(len(path), len(boxes))):
            bx = boxes[t]
            c = bx.get("coin")
            if bx.get("bombs", bombs0) > bombs0:
                bomb_gain = True
            mx, my = path[t]
            if c and c[4] == 1:
                d = max(abs(c[0] - mx), abs(c[1] - my))
                coin_dist = d if coin_dist is None else min(coin_dist, d)
            elif prev_coin and prev_coin[2] == 1 and not bomb_gain:
                if max(abs(prev_coin[0] - mx), abs(prev_coin[1] - my)) < 24 * DOT:
                    wasted = True          # ボムの面でないときに取ってしまった
            prev_coin = c if (c and c[4] == 1) else None
        coin_dist = coin_dist or 0
    life0 = ram[0xD014]
    st_hit = HIT_STATES_REAL and ram[0x5940] not in HIT_STATES      # 今が硬直・気絶でなければ、それに入るのも被弾
    real_hit = n + 1
    for t in range(min(len(path), len(boxes))):
        if boxes[t].get("life", life0) < life0 or (st_hit and boxes[t].get("pstate") in HIT_STATES):
            real_hit = t + 1
            break
    room = edge_room(*path[-1]) if path else 0
    value = 0.0
    if VALUE_NET is not None:
        value, _ = VALUE_NET.value(bytes(sim.u.mem_read(0x100000, 0x10000)), 2, value_t or 0)
    return first_hit, min_gap, bomb_gain, wasted, coin_dist, value, real_hit, room


# 候補の評価（score_candidate）を、別のプロセスで並べて行う以前の方式。学習済みの評価（--value）・unicorn・--no-c-score のときの
# --workers で使う。ふだんの --workers は、C の評価（score_plans）を分担する（tss_score_pool.py。2026-12-26）
EVAL_POOL = None
_W_SIM = None
VALUE_NET = None         # 学習済みの局面の評価（tss_learn.ValueNet）。main() の --value で読み込む


# 先読み（tss_fastsim）で画面の表示の処理を飛ばす（--no-skip-display で止める）
SKIP_DISPLAY = True
SIM_HLE = True           # 先読みで、何も起きないループの繰り返しを C でまとめて進める（--no-hle で止める。fastsim_src/fs_hle.c）
SIM_DEC = True           # 先読みで、68000 の命令を先に解読した表から実行する（--no-dec で止める。fastsim_src/fs_dec.c。2026-12-26）

# 候補の評価を C の中で行う（tss_fastsim の score_plans。--no-c-score で止める。2026-12-08）。
# score_candidate と同じ結果で、記録を Python の値にしないぶん速い。途中で向きを変える動きは、同じ始まりを 1 回だけ進める。
# 学習済みの評価（--value）・unicorn のときは、今までどおり score_candidate を使う
C_SCORE = True
# 1 回の判断で候補の評価に使う時間の上限（ミリ秒。--eval-budget。0 で上限なし。2026-12-08）。
# 上限を過ぎたら残りの候補は評価しない（評価する順: 続けている動き・中心へ向かう動きなど → 今の方向 → 行きたい方向 → ほか）。
# 途中で向きを変える動き（EMERGENCY）も、時間が残っているときだけ調べる。1 フレームは約 16.7 ミリ秒で、返事が遅れると
# 入力が遅れて届く（2026-12-08 の計測: 死神の近くで 1 回の判断が平均 30〜40 ミリ秒かかっていた）
EVAL_BUDGET_MS = 10.0
# 候補の評価を、状態が届いてから何ミリ秒までに終えるか（--frame-eval。0 で使わない。2026-12-23）: EVAL_BUDGET_MS は判断（decide）の
# 始めから数えるので、その前の計算（リバースアタックの誘い込み・残ったザコの片付け・手順を始めるかの確認など）が長いと、
# 返事が 1 フレーム（16.7 ms）に間に合わなかった。前の計算が長くても、評価には少なくとも EVAL_MIN_MS を使う
FRAME_EVAL_MS = 13.0
EVAL_MIN_MS = 4.0


def new_game_sim(rom, bios, kind: str = "auto"):
    """先読みのシミュレーターを作る。
    kind: "fast" = C の拡張モジュール（tss_fastsim。68000 の実行は Musashi。unicorn の版の約 4〜5 倍速い）、
          "unicorn" = tss_sim（unicorn）、"auto" = tss_fastsim がビルドされていればそれ、なければ unicorn。
    どちらも使い方と結果は同じ（tss_fastsim.py の説明）。"""
    if kind in ("auto", "fast"):
        try:
            from tss_fastsim import FastSim
            return FastSim(rom, bios, skip_display=SKIP_DISPLAY, hle=SIM_HLE, dec=SIM_DEC)
        except ImportError:
            if kind == "fast":
                raise
    from tss_sim import GameSim
    return GameSim(rom, bios)


# 処理プロセスへの RAM の渡し方（2026-12-03）: 以前は候補ごとに 64KB の RAM を写して送っていた（9 候補で約 590KB / フレーム）。
# 今は、フレームごとに 1 回だけ共有メモリ（EVAL_SHM）に置き、候補には「何番目の RAM か」だけを付けて送る。
# 処理プロセスは、番号が変わったときだけ共有メモリから読む（評価が終わるまで次の RAM は書かないので、読み違いはない）
EVAL_SHM = None
EVAL_SHM_SEQ = 0
RAM_SIZE = 0x10000
_W_SHM = None
_W_RAM = (None, None)        # (番号, RAM)


def _worker_init(script_dir, rom, bios, value_path=None, sim_kind="auto", shm_name=None, stop_on_hit=True,
                 skip_display=True, hle=True, dec=True):
    global _W_SIM, VALUE_NET, _W_SHM, STOP_ON_HIT, SKIP_DISPLAY, SIM_HLE, SIM_DEC
    STOP_ON_HIT = stop_on_hit
    SKIP_DISPLAY, SIM_HLE, SIM_DEC = skip_display, hle, dec
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    _W_SIM = new_game_sim(rom, bios, sim_kind)
    _W_SIM.record_boxes = True
    if value_path:
        from tss_learn import ValueNet
        VALUE_NET = ValueNet.load(value_path)
    if shm_name:
        from multiprocessing import shared_memory
        _W_SHM = shared_memory.SharedMemory(name=shm_name)


def _worker_score(args):
    global _W_RAM
    if isinstance(args[0], int):                 # 共有メモリの RAM の番号
        seq = args[0]
        if _W_RAM[0] != seq:
            _W_RAM = (seq, bytes(_W_SHM.buf[:RAM_SIZE]))
        args = (_W_RAM[1],) + tuple(args[1:])
    return score_candidate(_W_SIM, *args)


class Agent:
    """フィールドの物体（DODGE_KINDS: 編隊ザコ・泡ザコ・オーブ・死神・送られた攻撃・ボスとその弾）をまとめて避ける例。

    考え方: 「このまま H フレーム同じ方向を押し続けたらどうなるか」を、止まる・上下左右・斜めの 9 通りについて
    先読みし、いちばん長く当たらず、いちばん余裕のある方向を選ぶ。

    --rom を指定したとき（いちばん正確）
        候補ごとに predict_field() でゲームのロジックを丸ごと H フレーム進める。
        2P の自機も候補の入力どおりゲーム本来の処理で動き（壁で止まる、編隊接触後の減速なども含む）、
        死神は動いた自機を狙って曲がり、編隊・送られた攻撃・ボスとその弾もゲームどおりに動く
        （これから出る編隊や弾、ショットで倒れるザコも入る）。
        当たり判定は、先読みの各フレームの自機と物体の絵の箱（GameSim.last_boxes）で調べる。
    --rom がないとき
        死神は predict_deaths()（自機の動きに合わせて狙いを変える）、そのほかは今の移動量（dx, dy）のまま進める。
        自機は候補の方向に self.speed ずつ進むものとする（実際に動いた量から覚える）。

    どの方向でも当たらず、すき間も SAFE_GAP 以上あるなら、自分より上にいる一番近いザコの真下へ寄る
    （前の例と同じ。ショットでザコを倒しに行く）。
    どの方向でも DANGER_BOMB フレーム以内に当たるなら、ボムを使う。

    ボムコイン（State.coin。type 1）が出ていてボムが 8 個未満なら、危険な物体とのすき間が COIN_GAP 以上ある範囲で
    取りに行く。--rom を指定したときは、先読みの中でボムが増える候補（ボムの面で取れる）を選び、点数の面で取って
    しまう候補は避ける。--rom がないときは、コインが今の移動量で進み壁で跳ね返るとして近づく（面は考えない）。
    """
    H = 24               # 何フレーム先まで見るか。速い攻撃（左右から加速してくる攻撃ザコなど）は、20 フレーム以上前から
                         # 逃げ始めないと間に合わないことがある（記録で確認: 12 だと気づいたときには手遅れだった）
    REPLAN = 3           # 何フレームごとに選び直すか（9 通りの先読みは、tss_fastsim で 1 回 1〜3 ミリ秒ほどかかる）
    # 安全なときは選び直す間を延ばす（2026-12-03。先読みの回数を減らし、返事の遅れを減らす）:
    # 前に選んだ動きで H フレーム先まで箱が近づかず（すき間が SAFE_GAP 以上）、本当に当たることもないなら、
    # REPLAN_SAFE フレームごと（すき間が REPLAN_MID_GAP 以上なら REPLAN_MID フレームごと）に選び直す。ただし、新しい危ない物体（ザコ以外。死神・送られた攻撃・ボスとその弾・泡・オーブ）が
    # 出たとき、目標の位置（待機位置・誘導の位置など）が変わったときは、すぐ選び直す。0 で使わない（いつも REPLAN）
    REPLAN_SAFE = 0        # 既定は使わない（2026-12-04 の MAME の試験: 6 にすると被弾が 10 分あたり 2.4 → 4.1〜4.5 に増えた）
    FREEZE_KEEP = 8        # フィールドが止まっている間は、選んだ動きの残りがこれより少なくなるまで選び直さない（0 で使わない）
    REPLAN_MID = 4         # すき間が REPLAN_MID_GAP 以上（SAFE_GAP 未満）なら、このフレームごと
    REPLAN_MID_GAP = 6 * DOT
    REPLAN_NEAR = 64 * DOT # ザコ以外の危ない物体がこれより近くにいる間は、いつも REPLAN フレームごと
    LAUNCH_DV = DOT        # 移動量がこれより変わったら「飛び出した」とみなし、すぐ選び直す
    GOAL_REPLAN = 8 * DOT  # 目標の位置がこれより動いたら「変わった」とみなす（ザコを追いかける目標は毎フレーム少しずつ動く）
    MARGIN = 3 * DOT     # 箱のすき間がこれ以下なら「当たる」とみなす（予測のずれの分の余裕）
    SAFE_GAP = 12 * DOT  # すき間がこれ以上あれば、どの方向でも同じくらい安全とみなす
                         # （ザコはいつも近くにいるので、大きくしすぎるとザコの下へ寄らなくなる）
    DANGER_BOMB = 10     # どの方向でもこのフレーム数以内に当たるならボム（2026-12-04: 3 → 5。返事が 2〜3 フレーム遅れると、
                         # 3 フレーム前に決めたボムが被弾に間に合わなかった。--bomb-frames で変えられる）
                         # 2026-12-08: 5 → 10。死神がいると考えるのに時間がかかり、入力が 3〜4 フレーム遅れて、ボムが 2 個
                         # 残ったまま捕まった（対戦モードの試験のラウンド 2: ボムを押したのは当たる 5 フレーム前で、ゲームに
                         # 届いたのは 1 フレーム前）。シミュレーターの試験（死神に捕まった場面 67 個、入力を 3 フレーム遅らせる）:
                         # 5 では 10 個で捕まり、10 では 7 個。ボムの使用数はほぼ同じ（遅らせないときは、どちらも 1 個で捕まる）
    COIN_GAP = 6 * DOT   # 危険な物体とのすき間がこれ以上あれば、ボムコインを取りに行くことを優先する
    VALUE_STEP = 0.02    # 学習済みの評価（勝つ見込み）をこの幅で丸めて比べる
    ROOM = 16 * DOT      # フィールドの端までこれだけ余裕があれば同じとみなす（それより端に寄る候補を避ける）
    EMERGENCY_FIRST = 4  # どの方向でも被弾するとき、途中で向きを変える動きを、よい方から何個の方向で試すか
    EMERGENCY_SWITCH = 6 # 何フレーム目で向きを変えるか
    BOMB_REAL = True     # ボムを使う判断を、本当に体力が減るか（True）/ 箱の判定（False）で行う
    ME_BOX = (-3 * DOT, 3 * DOT, -3 * DOT, 3 * DOT)    # 自機の箱が分からないときの代わり
    OBJ_BOX = (-8 * DOT, 8 * DOT, -8 * DOT, 8 * DOT)   # 物体の箱が分からないときの代わり

    GOAL_DEAD = DOT // 2  # 待機位置にこれ以内なら止まる
    GOAL_GAP = 8 * DOT    # 待機位置へ向かう間、物体とのすき間がこれ以上あれば、すき間より行きたい方向を優先する
    GOAL_SAFE = 6 * DOT   # 待機位置へ向かう間の、ボムコインより優先するすき間（ふだんの COIN_GAP の代わり）
    # 溜めている間（A を押し続けている間）は、COIN_GAP・GOAL_SAFE の代わりにこのすき間を使う（--no-charge-room で止める。2026-12-26）:
    # 溜めている間は、近づくザコを撃って消せないので、隅に入ると出口をふさがれやすい。先読み（H フレーム）で箱が当たらない
    # （すき間が MARGIN より大きい）なら、すき間をそれ以上広げることより、端から離れること（ROOM）を優先する。
    # 2026-12-26 のテストプレイのラウンド 10: 右（すき間 4 ドット、24 フレーム後に端から 25 ドット）より下（すき間 12 ドット、
    # 下端まで 0 ドット）を選んで左下の隅に入り、編隊 12 のザコ 4 匹に囲まれて、ボムを 1 個使った
    CHARGE_SAFE = 3 * DOT
    GOAL_HOLD_FIRE = 6 * DOT   # 待機位置にこれ以内で、自分のフィールドにザコがいなければ撃たない
    # 先読みの候補の A を、実際に送る A と同じ決め方にする（FIRE_MATCH。--no-fire-match で止める。2026-12-18）:
    # 片付けている間（clear_fire）や待機位置で撃たない間は、実際の A をふだんの撃ち方（fire_at）から上書きする（fire_override）。
    # 先読みもそれに合わせ、最初のフレームは実際に送る A、その後は撃たないものとする（撃たない分だけ慎重な見積もり）。
    # 2026-12-18 の比較試験のラウンド 3・9: 片付け中、先読みはふだんの撃ち方で体力 1 のザコを消せるとみて「当たらない」としたが、
    # 実際は A を押しておらず、当たる 1 フレーム前まで避けもボムもしなかった。被弾ののけぞり（状態 5）の間はボムが出ず、
    # 近くの死神に当たって K.O.（ボムを 2 個・3 個残していた）
    FIRE_MATCH = True
    # フィーバー開始の停止を見込む（FREEZE_LOOK。--no-freeze-look で止める。2026-12-18）:
    # どちらかのフィーバーが始まると、$10BB42 が 0 でない間（36〜48 フレーム）フィールド全体が止まり、その間はボムが出ない
    # （押しても押し続けても）。先読み（H フレーム）が停止に食われて、停止の直後の被弾が見えない。
    # 箱が H フレーム以内に当たり、本当の被弾が DANGER_BOMB より先と見えるときに、選んだ動きを FREEZE_PROBE フレーム進めて
    # 停止が始まるかを調べる。始まるなら、停止しているフレームを除いて FREEZE_ACT フレームまで数えて、体力が減るかを見る。
    # 減るなら、よい方から FREEZE_CANDS 個の候補も同じように調べ、減らない（遅い）ものに替える。どれも DANGER_BOMB 以内なら、
    # 停止の前にボムを使う。2026-12-18 の動作確認のラウンド 2: 停止の 1 フレーム後に死神に当たり、ボムを 1 個残して K.O.
    # （停止中に押したボムは出なかった。シミュレーターでは停止の前に押せば出て、被弾しない）
    FREEZE_LOOK = True
    FREEZE_PROBE = 11
    FREEZE_ACT = 16
    FREEZE_CANDS = 12
    # オーブがある間は毎回確かめる（FREEZE_ORB。--no-freeze-orb で止める。2026-12-27）: オーブを起爆するとフィーバーが始まって止まる。
    # 先読みは停止中のフレームも数えるので、停止が近いときは「H フレーム以内に箱が当たらない」と見えて、上の確認が始まらなかった
    # （記録 1227_211245 の 44564 フレーム目: 起爆の 2 フレーム前まで安全と見え、停止が明けてすぐボスアタックに当たるのでボムを使った）
    FREEZE_ORB = True
                               # （手順は「編隊が始まったときにショットが出ていない」状態で作ってある）

    # 撃つ目標があるときだけ撃つ（編隊の合間などに撃ったショットが、次の編隊に当たってしまうのを防ぐ）
    SHOOT_KINDS = (1, 2, 3, 5, 9, 10, 11, 12, 20, 21)   # ショットで撃てる物体（ザコ・泡・オーブ・死神・送られた攻撃・ボス）
    SHOT_RANGE = 0x3400       # ショットが届く高さ（自機より上へ。通常ショットは約 50 × $100 で消える）
    SHOT_LOOK = 12            # 何フレーム先の位置まで見て、ショットの通り道に入るか
    SHOT_HALF = 6 * DOT       # ショットの通り道の幅の半分（物体の箱が分からないときの物体の半幅を含む）

    def fire_ok(self, s: State) -> bool:
        """撃ってよいか: 撃つ目標がある（has_target）か、自分のフィールドの自機より上に送られた攻撃がある。
        先読み（_cand_args）も同じ条件で撃つものとする（2026-12-08 の対戦モードの試験のラウンド 3: 先読みはいつも撃つものと
        して、落ちてくる送られた攻撃（体力 1）をショットで消せるので左下へ動いても安全と見たが、実際は撃つ目標がない
        （攻撃はまだショットの通り道の外）ので撃たず、その攻撃に当たった）"""
        if getattr(self, "charge_fire", None) is not None or self.has_target(s):
            return True                    # 溜め撃ちの間は、fire_at が押し続ける・放すを決める
        return any(o.kind in self.ATTACK_KINDS and o.y > s.y and FIELD_X[0] <= o.x <= FIELD_X[1] for o in s.objects)

    def has_target(self, s: State) -> bool:
        """自機の真上（ショットの届く高さまで）に、撃てる物体がある（SHOT_LOOK フレーム先までに入ってくる）か"""
        for o in s.objects:
            if o.kind not in self.SHOOT_KINDS:
                continue
            half = self.SHOT_HALF if o.box is None else max(abs(o.box[2]), abs(o.box[3])) + 3 * DOT
            for t in (0, self.SHOT_LOOK // 2, self.SHOT_LOOK):
                ox, oy = o.x + o.dx * t, o.y + o.dy * t
                if 0 < oy - s.y <= self.SHOT_RANGE and abs(ox - s.x) <= half:
                    return True
        return False

    # 残った編隊ザコを追いかけて撃つ（手順を実行していないとき）
    # --- 送られたボスをすぐに倒す（BOSS_RUSH。--no-boss-rush で止める） ---------------------------------------
    # 自分のフィールドのボスが活動中（本体の +$96 ≠ 0。登場の演出が終わり、ショットが当たる）で、撃破の段階（+$B2 = 2）でなければ、
    # ボスの真下 BOSS_DIST の位置を目標（"boss"）にして、ショットを 1 フレームおきに押して離す（BOSS_FIRE_PERIOD）。
    # ダメージはボスの中心より下寄りの部分（種類 21）にだけ入るので、下から撃つ。動きは、ほかの目標と同じく先読みで選ぶ
    # （被弾しない動きが先）。シミュレーターでの測定（2026-12-07。ボスの真下から撃ち続けた場合）: 体力 17〜25 のボスを、
    # 1 フレームおき（周期 2）なら 58〜84 フレームで倒せた。今までの撃ち方（3 フレーム押して 3 フレーム離す）では 116 フレーム
    # 以上かかり、体力 25 のボスは 150 フレームで倒せなかった。距離（28〜60 ドット）はほとんど影響しなかった
    BOSS_RUSH = True
    BOSS_DIST = 48 * DOT      # ボスの中心からこれだけ下で撃つ
    BOSS_LEAD = 8             # ボスの動き（前のフレームとの差）をこのフレーム数だけ先へ延ばした位置の真下へ向かう
    BOSS_FIRE_PERIOD = 2      # ショットを押して離す周期（考える回数。MAME ではゲームの処理が 2 フレームに 1 回の場面が多く、その間は 4 フレーム）
    # 登場中（+$B2 = 0。撃てるようになるまで 100〜190 フレームほど、出た位置にとどまる）から、その位置の真下へ先回りする。
    # 2026-12-07 の MAME の試験: 撃てるようになってから向かうと、自分のザコの編隊がボスとの間に残っていて下へ入れず、
    # 12 体のうち 5 体を時間切れで逃がした（撃破までも 355〜509 フレーム）。--no-boss-prep で止める
    BOSS_PREP = True
    # 溜めている間に、避けられないと予測したら、溜めるのをやめて撃つ（CHARGE_QUIT。--no-charge-quit で止める。2026-12-28）:
    # A を押し続けている（charge_fire = "hold"）とき、途中で向きを変える動きも含めて、どの動きでも H フレーム以内に体力が減るなら、
    # 「A を放し、その後は撃ちながら動く」場合も先読みする。体力が減らない動きがあれば、溜めるのをやめてそれを選び、QUIT_FRAMES
    # フレームの間は溜め直さない（charge_fire = "quit"）。なければ、これまでどおり溜め続ける。
    # 記録 1228_195838 の 46935 フレーム目: 溜めたまま右下の隅でザコに囲まれ、ボムを使った（放して撃てば、直前でも避けられた）
    CHARGE_QUIT = True
    QUIT_LOOK = 24            # どの動きでもこのフレーム数以内に体力が減るときに、やめるかを調べる
    QUIT_FRAMES = 24
    QUIT_PERIOD = 4           # やめた後の撃つ周期（フレーム。半分押して半分離す）。最初の 2 フレームは放し、その次から撃つ
    BOSS_OBJ = 0x3F00         # 2P のフィールドのボスの本体の物体（$103F00 = フィールドの基準 $10B400 − $7500）

    # ボスと端に挟まれる所へは行かない（BOSS_PIN。--no-boss-pin で止める。2026-12-27）: ORB_AIM_FIRST で、ボスより先にオーブを
    # 巻き込めるザコを狙うとき、撃つ位置のある側の、ボス（ショットの幅を足した範囲）と端の間が BOSS_PIN_ROOM より狭く、
    # BOSS_PIN_LOOK フレーム後のボスも狭いまま、撃つ位置の高さの近く（BOSS_PIN_ABOVE 以内）まで降りてくるなら、ザコを追わずに
    # ふだんどおりボスを撃つ。先読みは BOSS_PIN_EVERY フレームに 1 回だけで、降りてくると分かったら BOSS_PIN_HOLD フレームの間続ける。
    # 記録 1227_163159 の 30800 フレーム目: 左端でザコを狙ううちに、降りてきたボスと端の間に挟まれてボムを使った
    BOSS_PIN = True
    BOSS_PIN_ROOM = 28 * DOT
    BOSS_PIN_LOOK = 60
    BOSS_PIN_ABOVE = 40 * DOT
    BOSS_PIN_EVERY = 8
    BOSS_PIN_HOLD = 60
    pin_seen = (-999, False)

    def boss_pin(self, s: State) -> bool:
        """今の目標（self.goal）へ行くと、ボスと端の間に挟まれそうか"""
        w = self._boss_wall(s)
        if w is None or GAME_SIM is None or s.regs is None:
            return False
        gx, gy = self.goal[0], self.goal[1]
        left = gx < s.boss.x
        room = w[0] - FIELD_X[0] if left else FIELD_X[1] - w[1]
        if room >= self.BOSS_PIN_ROOM:
            return False
        f0, res = self.pin_seen
        if 0 <= s.frame - f0 < (self.BOSS_PIN_HOLD if res else self.BOSS_PIN_EVERY):
            return res
        res = False
        if GAME_SIM.predict_run(s.ram, s.regs, self.BOSS_PIN_LOOK, kinds=(), p2_input=0, p1_input=s.ram[0xFD96]):
            b = bytes(GAME_SIM.u.mem_read(0x100000 + self.BOSS_OBJ, 0x100))
            if b[0x28] and b[0x7B] == 20 and b[0xB2] != 2:
                dx = (b[2] << 8 | b[3]) - s.boss.x
                room2 = room + (dx if left else -dx)
                res = room2 < self.BOSS_PIN_ROOM and (b[0] << 8 | b[1]) - gy < self.BOSS_PIN_ABOVE
                if res:
                    print(f"[boss] f{s.frame}: the boss will come down beside the position to shoot the zako that takes the orb "
                          f"(room to the edge {room / DOT:.0f} -> {room2 / DOT:.0f} dots): the boss comes first", file=sys.stderr, flush=True)
        self.pin_seen = (s.frame, res)
        return res

    def boss_goal(self, s: State):
        """ボスを撃つ位置 (x, y, "boss", None)。ボスがいない・倒した後なら None。
        まだ撃てない登場中（+$B2 = 0。ボスは出た位置にとどまる）は、BOSS_PREP なら、その位置の下へ先回りする（self.boss_prep = True）"""
        self.boss_prep = False
        b = s.boss
        if b is None or b.hp <= 0:
            return None
        r = s.ram
        if r is not None:
            o = self.BOSS_OBJ
            if not (r[o + 0x28] and r[o + 0x7B] == 20 and r[o + 0xB2] != 2):
                return None
            if not r[o + 0x96]:
                if not (self.BOSS_PREP and r[o + 0xB2] == 0):
                    return None
                self.boss_prep = True
        lead = 0 if self.boss_prep else b.dx * self.BOSS_LEAD
        gx = min(max(b.x + lead, FIELD_X[0]), FIELD_X[1])
        gy = min(max(b.y - self.BOSS_DIST, FIELD_Y[0]), FIELD_Y[1])
        return (gx, gy, "boss", None)

    def boss_watch(self, s: State):
        """ボスの体力と相（+$B2）を覚えておく（ボスモードの終わりに、倒したのか時間切れで去ったのかを出すため）"""
        r = s.ram
        if r is None:
            return
        o = self.BOSS_OBJ
        if r[o + 0x28] and r[o + 0x7B] == 20:
            self.boss_last = (r[o + 0x90], r[o + 0xB2])
            if r[o + 0xB2] == 2:
                self.boss_dead = True
            if r[o + 0x96] and self.boss_hittable is None and self.boss_mode:
                self.boss_hittable = s.frame
                print(f"[boss] f{s.frame}: the boss (health {r[o + 0x90]}) can be hit now: fire every other step"
                      + (f" (went under it from f{self.boss_since})" if self.boss_since < s.frame else ""), file=sys.stderr, flush=True)

    CHASE = True
    RESUME_GAP = 3            # decide がこれより長く呼ばれなかったら（手順の実行など）、動きを選び直す
    RESUME_NOW = True         # 手順・誘い込みが 1〜2 フレームで終わったときも、戻ったらすぐ選び直す（--no-start-check で止める。2026-12-26）
    resume = False            # 前のフレームの入力を、手順か誘い込みが決めた（RESUME_NOW のとき、serve が入れる）
    HURT_LOG = True           # 被弾したときに、直前 30 フレーム（考えたフレーム）の様子を表示する
    CHASE_BELOW = 0x1C00      # 狙うザコのこれだけ下から撃つ（ショットの届く高さ SHOT_RANGE の内側）
    CHASE_MIN_UP = 0x0C00     # ザコが自機の動ける下端（$5000）からこれより下にいれば撃てないので狙わない
    CHASE_THREAT = 24 * DOT   # この先 40 フレームでこれより近づくザコを先に狙う
    CHASE_DIVE = 0x40         # これより速く降りてきて自機に近づくザコは、追いかけない
    SHOT_VY = 0x2C0           # ショットの 1 フレームの上向きの速さ（RAM がないときの代わり。キャラクター 3。tss_speeds.SHOT）

    def _plan_path(self, s: State, plan):
        """候補の動き（方向 1 つか、フレームごとの並び）で動いた自機の位置 f(t)（t = 0 は今。H フレームの後はとどまる）"""
        seq = list(plan) if isinstance(plan, (list, tuple)) else [plan] * self.H
        sp = max(self.speed, DOT)
        x, y = s.x, s.y
        pts = []
        for b in seq[:self.H]:
            if b & RIGHT:
                x = min(x + sp, FIELD_X[1])
            elif b & LEFT:
                x = max(x - sp, FIELD_X[0])
            if b & UP:
                y = min(y + sp, FIELD_Y[1])
            elif b & DOWN:
                y = max(y - sp, FIELD_Y[0])
            pts.append((x, y))
        if not pts:
            pts = [(x, y)]
        return lambda t: (s.x, s.y) if t <= 0 else pts[min(t, len(pts)) - 1]

    def center_plan(self, s: State, target=None):
        """いちばん近い死神の旋回円の中心へ向かい、着いたらとどまる動き（H フレームの並び）。中心とその向かい方の説明も返す"""
        if target is not None:
            cx, cy = target
        elif not s.deaths or not s.death_turn or not s.death_speed:
            return None, None
        else:
            cx, cy = self._circle_center(s)
        return self._seq_to(s, cx, cy), (cx, cy)

    def _circle_center(self, s: State):
        d = min(s.deaths, key=lambda o: (o.x - s.x) ** 2 + (o.y - s.y) ** 2)
        a = d.heading * 2 * math.pi / 0x8000
        R = s.death_speed / (s.death_turn * 2 * math.pi / 0x8000)
        ca, sa = math.cos(a), math.sin(a)
        side = 1 if ca * (s.y - d.y) - sa * (s.x - d.x) >= 0 else -1      # 自機が向きの左（反時計回り）か右か
        cx = int(d.x - sa * R * side)
        cy = int(d.y + ca * R * side)
        cx = max(FIELD_X[0], min(cx, FIELD_X[1]))
        cy = max(FIELD_Y[0], min(cy, FIELD_Y[1]))
        return cx, cy

    def _seq_to(self, s: State, cx: int, cy: int):
        sp = max(self.speed, DOT)
        x, y, seq = s.x, s.y, []
        for _ in range(self.H):
            b = 0
            if cx - x > sp // 2:
                b |= RIGHT; x += sp
            elif x - cx > sp // 2:
                b |= LEFT; x -= sp
            if cy - y > sp // 2:
                b |= UP; y += sp
            elif y - cy > sp // 2:
                b |= DOWN; y -= sp
            seq.append(b)
        return seq

    def death_escape(self, s: State, plan) -> int:
        """候補の動きの後にとどまったとき、死神が届くまでのフレーム数（届かなければ DEATH_ESC_LOOK + 1）"""
        if self.DEATH_ESC_CONT:
            return self.death_escape_cont(s, plan)
        L = self.DEATH_ESC_LOOK
        res = death_arrival(s, L, me_path=self._plan_path(s, plan), freeze=self.freeze_left)
        return min((r["hit_t"] for r in res if r["hit_t"] is not None), default=L + 1)

    def death_escape_cont(self, s: State, plan) -> int:
        """候補の動き（H フレーム）の後に、9 方向のどれかへ動き続けたとき、死神が届くまでのフレーム数の最大（どれかの方向で DEATH_ESC_CONT_LOOK フレーム届かなければ DEATH_ESC_CONT_LOOK + 1）"""
        # 候補の動きの部分（H フレーム）は 1 回だけ予測し、そこから 9 方向へ続ける。届いたらその方向は打ち切る
        # （death_arrival を 9 回呼ぶのと同じ結果。1 回の判断で 50〜80 ミリ秒かかり、入力が 3〜4 フレーム遅れたので速くした）
        L = self.DEATH_ESC_CONT_LOOK
        if not s.deaths:
            return L + 1
        seq = list(plan) if isinstance(plan, (list, tuple)) else [plan] * self.H
        seq = seq[:min(self.H, L)]
        sp = max(self.speed, DOT)
        mbox = player_box(s) or DEATH_ME_BOX
        freeze = L if (s.ram is not None and s.ram[0xBB40] == 3) else self.freeze_left
        inv = 0
        if INV_DEATH and s.ram is not None:
            w = (s.ram[INV_ADDR] << 8) | s.ram[INV_ADDR + 1]
            inv = 0 if w == 0xFFFF else w
        if DEATH_C and hasattr(_FS, "death_escape"):
            try:
                r = _FS.death_escape(_death_args(s), s.death_turn, s.death_speed, (s.x, s.y), seq, MOVES, sp, L, freeze, inv,
                                     tuple(mbox), FIELD_X + FIELD_Y)
            except (TypeError, OverflowError):
                r = None
            if r is not None:
                return r
        boxes = [d.box or DEATH_BOX for d in s.deaths]

        def step_me(x, y, b):
            if b & RIGHT:
                x = min(x + sp, FIELD_X[1])
            elif b & LEFT:
                x = max(x - sp, FIELD_X[0])
            if b & UP:
                y = min(y + sp, FIELD_Y[1])
            elif b & DOWN:
                y = max(y - sp, FIELD_Y[0])
            return x, y

        def run(t, me, ds, turn, speed, dirs):
            """t フレーム目から dirs（フレームごとの入力。尽きたら最後のまま）で進め、届いたフレーム（届かなければ L + 1）と
            最後の状態を返す"""
            px, py = me
            k = 0
            while t <= L:
                tx, ty = px, py                       # 死神は 1 フレーム前の自機を狙う
                b = dirs[min(k, len(dirs) - 1)]
                px, py = step_me(px, py, b)
                k += 1
                for d in ds:
                    if not d[4]:
                        continue
                    if t > freeze:
                        x, y, h, tm = d[0], d[1], d[2], d[3]
                        h = death_turn_step(h, death_target_dir(x, y, tx, ty), turn)
                        x, y = death_move_step(x, y, h, speed)
                        if tm:
                            tm -= 1
                        else:
                            tm = 0x77
                            turn = min(turn + 6, 0x180)
                            speed = min(speed + 4, 0x100)
                        if not (0x3800 < y < 0xB800) or not (0x3800 < ((x - P2_XOFS) & 0xFFFF) < 0xA000):
                            d[4] = False
                            turn = min(turn + 12, 0x180)
                            speed = min(speed + 8, 0x100)
                            continue
                        d[0], d[1], d[2], d[3] = x, y, h, tm
                    if t > inv and _gap(px, py, mbox, d[0], d[1], boxes[d[5]]) <= 0:
                        return t, None
                t += 1
                if k >= len(dirs) and dirs is seq:
                    break
            return L + 1, (t, (px, py), ds, turn, speed)

        ds0 = [[d.x, d.y, d.heading, d.dtimer, True, i] for i, d in enumerate(s.deaths)]
        hit, snap = run(1, (s.x, s.y), ds0, s.death_turn, s.death_speed, seq)
        if snap is None:
            return hit
        t0, me0, ds_h, turn_h, speed_h = snap
        if t0 > L:
            return L + 1
        best = 0
        for d in MOVES:
            hit, _ = run(t0, me0, [list(x) for x in ds_h], turn_h, speed_h, [d])
            best = max(best, hit)
            if best > L:
                break
        return best

    # 上がってくるザコと上端に挟まれない（RISE_TRAP。--no-rise-trap で止める）: 編隊 4・25 などのザコは、フィールドの下の方で
    # 折り返して、まっすぐ上へ上がってくる。その真上にいると、24 フレーム先までの先読みでは上へよけ続けるのが良く見え、
    # 上端に押しつけられて逃げ場がなくなる。候補の動き（H フレーム）の後の位置で、真下から上がってくるザコと横に重なっているなら、
    # 「上端まで逃げてもザコが届くまでのフレーム数」から「横へ抜け出すのに要るフレーム数」を引いた余裕を求め、
    # 余裕が RISE_CAP 以上あれば同じとみなし、それより小さいほど悪いとする（すき間などより先に比べる）
    RISE_TRAP = True
    RISE_VY = 0x40            # Y の移動量（上向き）がこれ以上のザコを「上がってくるザコ」とみなす
    RISE_CAP = 30             # 余裕（フレーム）がこれ以上なら同じとみなす
    RISE_STEP = 6             # 余裕をこの幅でまとめて比べる

    def rise_slack(self, s: State, plan) -> int:
        """候補の動きの後の位置で、上がってくるザコと上端に挟まれるまでの余裕（フレーム。挟まれる心配がなければ RISE_CAP）。
        自機より下で横に重なるザコがいれば、左右それぞれへ、横に並んだザコ（隣の列など）を順にたどって抜け出す道を調べる。
        各ザコについて「上端まで逃げてもそのザコが届くまでのフレーム数 − そのザコの横を抜けるまでのフレーム数」の最小が、
        その向きの余裕。フィールドの端で抜けられない向きは使えない。左右の良いほうを返す"""
        risers = [o for o in s.objects if o.kind in (1, 2, 3) and o.hp > 0 and o.dy >= self.RISE_VY and abs(o.dx) * 2 <= o.dy]
        if not risers:
            return self.RISE_CAP
        H = self.H
        ex, ey = self._plan_path(s, plan)(H)
        sp = max(self.speed, DOT)
        mb, m = self.ME_BOX, self.MARGIN
        iv = []          # (lo, hi, 上端まで逃げても届くまでのフレーム数): 自機の X が (lo, hi) の中なら横に重なる
        for o in risers:
            box = o.box or self.OBJ_BOX
            zx, zy = o.x + o.dx * H, o.y + o.dy * H
            ztop = zy + box[1]
            if ztop > ey + mb[0] + m:
                continue                          # もう重なっているか上にいる（ふだんの先読みで避ける）
            iv.append((zx + box[2] - mb[3] - m, zx + box[3] - mb[2] + m, (FIELD_Y[1] + mb[0] - m - ztop) // o.dy))
        if not any(lo < ex < hi for lo, hi, _ in iv):
            return self.RISE_CAP
        best = None
        for sgn in (-1, 1):
            x, slack, ok = ex, self.RISE_CAP, True
            while True:
                cover = [(lo, hi, tt) for lo, hi, tt in iv if lo < x < hi]
                if not cover:
                    break
                edge = min(lo for lo, _, _ in cover) if sgn < 0 else max(hi for _, hi, _ in cover)
                if not (FIELD_X[0] < edge < FIELD_X[1]):
                    ok = False                    # 端に突き当たって抜けられない
                    break
                for lo, hi, tt in cover:
                    e = lo if sgn < 0 else hi
                    slack = min(slack, tt - (abs(e - ex) + sp - 1) // sp)
                x = edge + sgn                    # 抜けた先（隣のザコと重なっていれば、続けてたどる）
            if ok:
                best = slack if best is None else max(best, slack)
        return best if best is not None else -self.RISE_CAP

    def chase_goal(self, s: State):
        """撃つ位置 (x, y, "chase", None) か None。狙う順: 近づいてくるザコ → 低いザコ → 体力の少ないザコ"""
        zs = [o for o in s.objects if o.kind in (1, 2, 3) and o.hp > 0]
        if not zs:
            return None

        def threat(o):
            for t in range(0, 41, 4):
                if max(abs(o.x + o.dx * t - s.x), abs(o.y + o.dy * t - s.y)) < self.CHASE_THREAT:
                    return t
            return 99
        zs.sort(key=lambda o: (threat(o), o.y, o.hp))
        for o in zs:
            if o.dy < -self.CHASE_DIVE and threat(o) < 99:
                continue                              # 自機の方へ降りてくるザコの通り道には入らない（避ける処理に任せる）
            gy = max(FIELD_Y[0], min(o.y - self.CHASE_BELOW, FIELD_Y[1]))
            if o.y - gy < self.CHASE_MIN_UP:
                continue                              # 低すぎて撃てない（避けるだけにする）
            k = max(1, (o.y - gy) // (self.shot_vy or self.SHOT_VY))   # ショットが届くまでのフレーム数（おおよそ）
            gx = min(max(o.x + o.dx * k, FIELD_X[0]), FIELD_X[1])
            gy = max(FIELD_Y[0], min(o.y + o.dy * k - self.CHASE_BELOW, FIELD_Y[1]))
            return (gx, gy, "chase", None)
        return None

    # --- 残った編隊ザコを撃って片付け、次の編隊を早く出す（ZAKO_CLEAR。--no-zako-clear で止める） ----------------
    # 編隊は、いくつかの小さな組（同じ動きをするザコの組）でできていて、組の動き（経路）は編隊をまたいで使い回されている
    # （tss_zako_paths.py）。その経路の表で、残ったザコの先の位置を引き、倒したときに編隊が早く終わる相手を選んで、
    # 撃てる位置へ動いて撃つ。次の編隊は、今の編隊のザコがいなくなってから約 20 フレームで始まるので、早く片付けるほど
    # 次の編隊（と、そのパーフェクト）が早く来る。片付けるのは次のときだけ:
    #   - パーフェクトの手順を実行していない（手順がない編隊・手順をやめた後・編隊が欠けていて手順を始めなかったなど）
    #   - パーフェクトがもう取れない: 連鎖以外で消えたザコ（ショットで倒した・画面の外へ出た）が 2 匹以上、
    #     または 1 匹で、連鎖が止まっている（爆風が残っていない）か、今ある爆風から続く連鎖では倒れないザコが残ると
    #     見込める（連鎖が続く間で、全部倒れると見込める・分からないときは、撃たずに次に撃つ位置へ動いておく）。
    #     まだ 1 匹も消えていない（起爆の前）なら片付けてよい（手順を実行していないので、そのままではパーフェクトにならない。
    #     片付ける相手は連爆も含めて選ぶ）
    # 動きは、ほかの目標と同じく先読みで選ぶ（被弾しない動きが先）。撃つのは、今撃ったショットが撃つ相手に当たると
    # 表から分かるときだけ（押して放す。ショットの物体に空きがあるとき）。溜め撃ちの間は溜め撃ちの方を先にする
    CLEAR_CHAIN_GAP = 3       # 爆風がなくなり、爆発で倒れた数がこのフレーム数増えなければ、連鎖は終わったとみなす
    CLEAR_LOG = True

    # ボスはショットを遮る（ORB_AIM_FIRST のとき。2026-12-27）: ボスの箱（±26 ドット）にショットの幅を足した範囲の下からは、
    # その上のザコに届かない。知らずに狙うと、ボスの端の下で、ザコが通り過ぎるまで撃ち続けていた
    WALL_SHOT = 6 * DOT       # ショットの横の半幅

    def _boss_wall(self, s: State):
        """ショットを遮るボスの範囲 (左, 右, 下, 上)。ボスがいない・倒した後・登場の初め（体の部品の箱がまだない）なら None"""
        b = next((o for o in s.objects if o.kind == 20), None)
        if b is None or b.box is None or b.hp <= 0 or not any(o.kind == 21 and o.box for o in s.objects):
            return None
        ylo, yhi, xlo, xhi = b.box
        return (b.x + xlo - self.WALL_SHOT, b.x + xhi + self.WALL_SHOT, b.y + ylo, b.y + yhi)

    def clear_goal(self, s: State, perfect):
        """片付けるなら目標 (x, y, "clear", 枠)、片付けないなら None"""
        zc = ZAKO_CLEAR
        ram = s.ram
        goal = None
        self.clear_hold = self.clear_orb_now = False
        if zc is not None and ram is not None and ram[0x5928] and ram[0x597A] == 1 \
                and not (perfect is not None and getattr(perfect, "active", None)):
            alive = sum(1 for i in range(30) if ram[0x3400 + i * 0x100 + 0x28] and ram[0x3400 + i * 0x100 + 0x7B] in (1, 2, 3))
            n, c = ram[0xD50E], ram[0xD50F]
            if c != self.clear_chain[0]:
                self.clear_chain = (c, self.logic_t)
            nonchain = n - c - alive
            # 連鎖が続いているか: 爆風（種類 0 の物体）が残っているか、爆発で倒れた数が増えたばかり
            # （爆風は 30 フレームほど残り、その終わり近くでほかのザコを巻き込むこともある）
            blasts = any(ram[0x3400 + i * 0x100 + 0x28] and ram[0x3400 + i * 0x100 + 0x7B] == 0 for i in range(30))
            chain_on = blasts or self.logic_t - self.clear_chain[1] <= self.CLEAR_CHAIN_GAP
            if alive:
                self.speed, self.shot_vy = SPD.p2_speeds(ram)
                zc.update(ram)
                zc.wall = self._boss_wall(s) if self.ORB_AIM_FIRST else None
                if nonchain == 1 and chain_on:
                    # 起爆の後の連鎖が続いている: 今ある爆風から続く連鎖で、残ったザコが全部倒れると見込めるか、分からないなら、
                    # 撃たずに、次に撃つ位置へ動いておくだけ（連鎖でパーフェクトになるかもしれない）。残るザコがあると
                    # 見込めるなら、パーフェクトはもう取れないので撃つ
                    self.clear_hold = zc.blast_chain(ram)[1] is not False
                p = zc.plan(s.x, s.y, self.speed, self.shot_vy or self.SHOT_VY)
                self.clear_plan = p
                self.clear_orb_now = p is not None and getattr(zc, "orb_aim", False)
                if p is not None:
                    goal = (min(max(p[1], FIELD_X[0]), FIELD_X[1]), min(max(p[6], FIELD_Y[0]), FIELD_Y[1]), "clear", p[0])
                    if self.clear_since is None and not self.clear_hold:
                        self.clear_since = self.logic_t
                        self.clear_stats["episodes"] += 1
                        if self.CLEAR_LOG:
                            print(f"[clear] f{s.frame}: formation {ram[0xD509]}: clear the {alive} zako left "
                                  f"({n} came, {c} by explosion, {nonchain} lost outside the chain); first target slot {p[0]} at X {p[1]:#06x}"
                                  + (f", hit in {p[3]} frames, formation over in ~{p[4]} frames ({p[5]} by the chain)" if p[2] is not None
                                     else " (cannot reach it in time yet)"), file=sys.stderr, flush=True)
                    self.clear_stats["frames"] += 1
                    if self.clear_orb_now and not self.clear_orb:
                        self.clear_orb = True
                        self.clear_stats["orb_aims"] += 1
                        if self.CLEAR_LOG:
                            print(f"[clear] f{s.frame}: aim at slot {p[0]} at X {p[1]:#06x}: its chain also takes the orb "
                                  f"(the fever starts)", file=sys.stderr, flush=True)
            if not alive and self.clear_since is not None:
                if self.CLEAR_LOG:
                    print(f"[clear] f{s.frame}: formation over {self.logic_t - self.clear_since} frames after starting to clear",
                          file=sys.stderr, flush=True)
                self.clear_since = None
                self.clear_orb = False
        if goal is None:
            self.clear_plan = None
        return goal

    def clear_fire(self, s: State, count=True) -> int:
        """片付けている間の A: 今撃ったショットが撃つ相手に当たると分かり、前のフレームに押しておらず、ショットの物体に空きがあれば押す。
        count: 撃った数（clear_stats）に数える（先読みの候補の入力を作るときは数えない）"""
        zc = ZAKO_CLEAR
        if zc is None or s.ram is None or self.clear_hold:
            return 0
        if self.prev is not None and self.prev[2] & FIRE:
            return 0
        from tss_zako_paths import SHOT_OBJS
        if all(s.ram[a + 0x28] for a in SHOT_OBJS):
            return 0
        if zc.fire_now(s.x, s.y, self.shot_vy or self.SHOT_VY):
            if count:
                self.clear_stats["shots"] += 1
            return FIRE
        return 0

    # オーブを巻き込めるザコを狙うのを先にする（ORB_AIM_FIRST。--no-orb-aim-first で止める。2026-12-27）: 片付け（clear_goal）が、
    # 連爆でオーブも倒れるザコを今狙っている（clear_orb_now）間は、
    # (1) 送られた攻撃が自機より上にあっても、当たると分かった瞬間に撃つ（以前は、攻撃が上にあると、当たるかどうかを見ない
    #     ふだんの撃ち方（3 フレーム押して 3 フレーム離す）になり、当てるのが遅れて、爆風がオーブに届かなかった）
    # (2) 自分のフィールドにボスがいても、ボスの真下（boss_goal）へは行かず、そのザコを撃つ位置へ動く
    # 被弾しない動きを先に選ぶことは変わらない
    ORB_AIM_FIRST = True

    def fire_override(self, s: State):
        """実際に送る A を、ふだんの撃ち方（fire_at）から上書きする場面なら、その A（0 か FIRE）。上書きしないなら None。
        片付けている間（自機より上に送られた攻撃がなければ clear_fire。あっても、連爆でオーブも倒れるザコを狙っている間は、
        当たると分かるときに撃つ。ORB_AIM_FIRST）と、待機位置で撃たない間（GOAL_HOLD_FIRE）"""
        if self.goal is None or self.charge_fire is not None:
            return None
        if self.goal[2] == "clear" and not any(o.kind in self.ATTACK_KINDS and o.y > s.y for o in s.objects):
            return self.clear_fire(s, count=False)
        if self.goal[2] == "clear" and self.ORB_AIM_FIRST and self.clear_orb_now and not self.clear_hold:
            if self.clear_fire(s, count=False):
                return FIRE
            # 今撃つと当たるが、前のフレームに押していた: 離す（次のフレームに、また押せるように）
            if self.prev is not None and self.prev[2] & FIRE and ZAKO_CLEAR.fire_now(s.x, s.y, self.shot_vy or self.SHOT_VY):
                return 0
            # 当たらない: ふだんの撃ち方（上から来る攻撃を撃ち落とす）
        if (self.goal[2] == "wait" and max(abs(s.x - self.goal[0]), abs(s.y - self.goal[1])) <= self.GOAL_HOLD_FIRE
                and not any(o.kind in (1, 2, 3) for o in s.objects)):
            return 0
        return None

    # 送られた攻撃（放物線で飛ぶもの）を画面の端へ誘導する（手順を実行していないとき。lure_goal を参照）
    LURE = True
    LURE_IN = 10 * DOT        # 端からこれだけ内側で待つ（端にぴったり付くと、避ける余裕がない）
    LURE_LOW = 0x1800         # 待つ高さの上限（下端からこれだけ上まで）
    # 出る前の攻撃も見る（ATT_QUEUE。--no-attack-queue で止める。2026-12-18）: 1P の連爆から送られる攻撃は、待ち行列
    # （tss_attack_formula.queued）に積まれ、9 回おきに 1 個ずつ出る。待ち行列の攻撃の飛び出す時刻（出る回 + LAUNCH_WAIT）も
    # 端へ寄り始める判断（lure_goal）に入れる（出たのを見てからでは、遠い端まで間に合わないことがある）
    ATT_QUEUE = True
    # 相手の連爆にこちらのノーマルアタックが巻き込まれるかの判定（ENGULF_COUNT。--engulf-count で有効。2026-12-18。数えるだけ）:
    # こちらが送ったノーマルアタック（相手のフィールドの kind 10）が飛び出した後、ENGULF_EVERY 回ごとに、その局面から
    # ENGULF_LOOK 回先までシミュレーターで進め（相手・自分の入力は今の入力を続けるとみなす）、爆発（kind 0）に変われば
    # 「巻き込まれる」とする。巻き込まれたノーマルアタックは、リバースアタックになって送り返される。
    # 返事を送った後、次の局面がまだ届いていないときに、1 フレームに 1 回だけ先読みする（考える処理を遅らせない）。
    # 記録 2 本の試作: 巻き込まれた 248 個中 247 個を、多くは 20〜50 回前に当てた。空振り 21 個。1 回約 1.9 ms
    ENGULF_COUNT = False
    ENGULF_EVERY = 5
    ENGULF_LOOK = 60
    ENGULF_SLOTS = range(2, 18)   # 送られた攻撃が入る、相手のフィールドの枠
    ATTACK_KINDS = (9, 10, 11, 12)
    DEATH_LOOK = DEATH_LOOK   # 死神の到達を何フレーム先まで調べるか（death_arrival）
    DEATH_LOG = False         # --death-log: 死神の到達の予測を表示する
    # 死神から逃げる方向の選び方（DEATH_ESCAPE。--no-death-escape で止める）: 死神がいるときは、候補の動き（H フレーム）の後に
    # その場にとどまったとして、死神が何フレームで届くか（death_arrival）を比べ、遅いほど良いとする。24 フレーム先までの
    # 被弾だけで選ぶと、逃げ続けるうちに隅や端に追い込まれ、ボムがなければ捕まっていた（2026-12-06 の MAME の試験:
    # 2P の負けはすべて、ボムがないときに死神に捕まったもの）。端までの余裕（DEATH_ROOM まで）も、すき間より先に比べる
    DEATH_ESCAPE = True
    DEATH_ESC_LOOK = 180      # 死神が届くまでを何フレーム先まで調べるか
    DEATH_ESC_STEP = 15       # 届くまでのフレーム数を、この幅でまとめて比べる（近い値どうしは、すき間などで選ぶ）
    # 届くまでのフレーム数の上限（DEATH_ESC_CAP。--death-esc-cap で変える）: これ以上かかるなら、どこも同じとみなす。
    # 上限がないと、死神からいちばん遠い場所（反対側の隅）がいつも最も良く見え、隅へ逃げ込んで捕まっていた
    # （2026-12-07 の試験: ボムがないときに右下の隅へ逃げてとどまり、左上から来た死神に捕まった）
    # 上限を 60 から 30 に下げた（2026-12-08 の対戦モードの試験: ボムがないときに、右上から来る死神から左下へ逃げ続け、
    # 左下の隅で捕まった。上限 60 では、隅へ向かう動きの届くまでのフレーム数がほかより大きく見えていた。過去の試験で死神に
    # 捕まった場面 32 個から始めたシミュレーターの試験で、上限 60 は 1 個で捕まり、30 と 20 は 0 個）
    # （DEATH_ESC_CONT（下）を使うときは 120。main() で決める。クラスの値は DEATH_ESC_CONT = True の場合）
    DEATH_ESC_CAP = 120
    # 動き続けて逃げる場合で比べる（DEATH_ESC_CONT。--no-death-esc-cont で止める）: 候補の動きの後に「とどまる」とすると、
    # 死神から遠い隅や端へ逃げる動きが良く見え、隅に追い込まれて捕まっていた（2026-12-08 の対戦モードの試験: 5 ラウンドの
    # 負けはすべて、ボムがないときに死神に捕まったもの。うち多くは隅や端で捕まった）。候補の動きの後に 9 方向のどれかへ
    # 動き続けた場合の、届くまでのフレーム数の最大で比べる（死神の横を抜けて逃げる動きが良く見える）。
    # シミュレーターの試験（過去の試験で死神に捕まった場面 64 個から始め、ゲームを進めながら 400 フレーム）: とどまる場合で
    # 比べると 7 個で捕まり、動き続ける場合で比べると 1 個（どの動きでも逃げられない場面）。上限は 120 にする
    DEATH_ESC_CONT = True
    DEATH_ESC_CONT_LOOK = 120   # 動き続ける場合に、死神が届くまでを何フレーム先まで調べるか
    # 死神の旋回円の中心へ向かう動き（DEATH_CENTER。--no-death-center で止める）: 死神は 1 フレームに曲がれる角度に上限があり、
    # 半径 = 移動速度 ÷ 1 フレームの旋回角 の円より内側には入れない（2026-12-07 にシミュレーターで確認: 旋回円の中心や内側に
    # 止まった自機には、初期・中間・上限のどの速さでも 600 フレーム届かなかった）。死神がいるときは、いちばん近い死神の
    # 今の旋回円（自機のいる側へ曲がる円）の中心へ向かい、着いたらとどまる動きを候補に加える（ほかの候補と同じく先読みで比べる）
    DEATH_CENTER = True
    # 中心へ向かう動きを続ける（CENTER_HOLD。--center-hold 0 で止める）: 一度選んだら、着くまで（最長 CENTER_HOLD フレーム）
    # その中心へ向かう。毎フレーム選び直すと、ほかの動きと入れ替わってその場で揺れ、死神に捕まった（2026-12-07 の試験の
    # ラウンド 3）。ほかの候補のほうが本当の被弾が遅いときだけ、そちらを選ぶ
    CENTER_HOLD = 40
    DEATH_ROOM = 32 * DOT     # 死神がいるとき、端までこれだけ余裕があれば同じとみなす
    # ボムが残っていても、死神の項目を「箱が近づくのが遅い」より先に比べる（DEATH_FIRST。2026-12-17）: ボムがあるときは
    # 死神の項目を後に比べていたため、死神やザコの列に隅へ追い込まれ、ボムを使っていた（20261217_213109 の記録で 3 回中 2 回。
    # 記録の場面からシミュレーターで動かす試験で、ボムを使ったのが 31 回中 17 回 → 6 回。本当に体力が減るかは、これまでどおり先に比べる）。
    # MAME でキャラクター 12 と対戦した試験（キャラクター 3。68 ラウンド）: 10 分あたりの被弾 2.04 → 1.11 回、ボム 5.54 → 4.56 回
    DEATH_FIRST = True
    AIM_KINDS = (10, 11, 12)  # 飛び出したフレームの自機の X を狙って放物線で飛ぶ攻撃
    LAUNCH_WAIT = 27          # 出てから飛び出すまでの、ゲームの処理の回数（MAME で 366 個中 297 個が 27）
    LURE_LEAD = 6             # 端へ着くのに要るフレーム数に、これだけ余裕を足して向かい始める
    LAND_WITHIN = 140         # 飛び出してからこれだけのフレームは、その攻撃の落ちる列から離れる
    AWAY_DX = 28 * DOT        # 落ちる列からこれ以上離れていれば、離れる動きはしない
    ATT_LOG = bool(__import__("os").environ.get("TSS_ATT_LOG"))

    HURT_KIND = {1: "zako", 2: "bubble", 3: "orb", 5: "reaper", 9: "attack9", 10: "normal", 11: "reverse", 12: "extra",
                 20: "boss", 21: "boss-part", 22: "boss-shot", 23: "boss-shot"}

    def track_hurt(self, s: State, in_plan: bool):
        """毎フレーム（手順の実行中も、気絶中も、考えずに返したフレームも）呼ぶ。自機の体力（$10D014）が減ったら被弾として数える。
        以前は考えたフレーム（decide）でだけ比べていたので、気絶中に体力が減る被弾をほとんど数えていなかった。
        数えるのは、ラウンドの始まりを見つけてから、どちらかの体力が 0 になる（決着する）までの間だけ。in_plan: 手順を実行中だったか

        ラウンドの始まり: 両方の自機の枠（$102528・$105928）が使われていない状態から使われている状態になり、ゲーム内の時間
        （$10BB0A。ラウンドの始めに 0 に戻る）が 0 に近く、両方の体力が 40（最大）のとき。起動時の RAM の検査でも自機の枠に
        値が入って「ラウンド中」に見えるが、体力が 0 や 40 を超える値なので、始まりとはみなさない。
        エージェントがラウンドの途中からつないだときは、そのラウンドも途中から数える（体力が 1〜40 のとき。「途中から」と出す）。
        ラウンドが終わると、そのラウンドの被弾をまとめて出す"""
        r = s.ram
        if r is None:
            self.prev_hurt_state = None
            return
        in_round = r[0x2528] != 0 and r[0x5928] != 0
        life, opp = r[0xD014], r[0xC014]
        clock = (r[0xBB0A] << 8) | r[0xBB0B]
        p = self.prev_hurt_state
        hr = self.hurt_round
        fresh = in_round and life == 40 and opp == 40 and clock < 60     # ラウンドの始めの形
        if hr is not None and (not in_round or (p is not None and not p[2]) or (fresh and clock < hr["clk"])):
            self.end_hurt_round()                        # ラウンドが終わった（自機の枠が空いた。フレームが抜けて、もう次のラウンド）
            hr = None
        if hr is None and in_round and 0 < life <= 40 and 0 < opp <= 40:
            if fresh and (p is None or not p[2] or self.hurt_rounds_n > 0):
                hr = self.start_hurt_round(clock, partial=False, ticks=s.ticks)
            elif self.hurt_seen == 0:                    # つないで最初に見たフレームが、もうラウンドの途中
                hr = self.start_hurt_round(clock, partial=True, ticks=s.ticks)
        if hr is not None:
            hr["clk"] = clock
        self.hurt_seen += 1
        if (hr is not None and not hr["over"] and p is not None and p[2] and in_round
                and life < p[0] and s.frame <= p[1] + 2):
            t = self.hurt_elapsed(hr, clock, s.ticks)
            hr["hurt"] += 1
            hr["life"] += p[0] - life
            self.stats["hurt"] += 1
            self.stats["hurt_life"] += p[0] - life
            if p[3]:
                hr["plan"] += 1
                self.stats["hurt_plan"] += 1
            cause = p[4] or "?"
            self.stats["hurt_by"][cause] = self.stats["hurt_by"].get(cause, 0) + 1
            if self.HURT_LOG:
                print(f"[hurt] round {hr['n']} hit {hr['hurt']} at frame {s.frame} (in-game {t} = {t / 60:.2f} s) "
                      f"life {p[0]}->{life} {'in plan' if p[3] else 'normal play'}, nearest {cause}", file=sys.stderr)
                if not p[3]:
                    for h in self.hist[-30:]:
                        print("[hurt]   " + h, file=sys.stderr)
                sys.stderr.flush()
        if hr is not None and not hr["over"] and in_round and (life == 0 or opp == 0):
            hr["over"] = True                            # 決着した。このあとの体力の変化は数えない
            hr["t"] = self.hurt_elapsed(hr, clock, s.ticks)
            hr["result"] = "draw" if life == 0 and opp == 0 else ("lost" if life == 0 else "won")
        # いちばん近い危ない物体（当たったものの見当。自機の位置からの距離）
        near = None
        bd = None
        for o in s.objects:
            if o.harmful:
                d = max(abs(o.x - s.x), abs(o.y - s.y))
                if bd is None or d < bd:
                    bd, near = d, self.HURT_KIND.get(o.kind, f"kind{o.kind}")
        self.prev_hurt_state = (life, s.frame, in_round, in_plan, near)

    def start_hurt_round(self, clock: int, partial: bool, ticks: Optional[int] = None) -> dict:
        self.hurt_rounds_n += 1
        # ゲーム内の時間はラウンドの始めに 0 に戻るので、途中からつないだときは 0 を起点にする（Lua の経過時間と合う）
        self.hurt_round = {"n": self.hurt_rounds_n, "c0": 0 if partial else clock,
                           "k0": None if ticks is None else ((ticks - clock) if partial else ticks) & 0xFFFFFFFF,
                           "partial": partial, "hurt": 0, "life": 0, "plan": 0, "over": False, "t": None, "result": None}
        if self.HURT_LOG:
            print(f"[hurt] round {self.hurt_rounds_n} start" + (" (joined mid-round: counting from here)" if partial else ""),
                  file=sys.stderr, flush=True)
        return self.hurt_round

    @staticmethod
    def hurt_elapsed(hr: dict, clock: int, ticks: Optional[int]) -> int:
        """ラウンドの始めからのゲーム内の時間（処理の回数）。Lua が数えた回数（ticks）が届いていれば、それで数える
        （$10BB0A は 999.98 秒で止まるが、ticks は止まらない）。届いていなければ $10BB0A の差"""
        if ticks is not None and hr.get("k0") is not None:
            return (ticks - hr["k0"]) & 0xFFFFFFFF
        return (clock - hr["c0"]) & 0xFFFF

    def end_hurt_round(self):
        hr = self.hurt_round
        self.hurt_round = None
        if hr is None:
            return
        self.stats["rounds"] += 1
        self.stats["hurt_rounds"].append(hr["hurt"])
        if self.HURT_LOG:
            t = f"in-game {hr['t']} = {hr['t'] / 60:.2f} s" if hr["t"] is not None else "not decided"
            print(f"[hurt] round {hr['n']} over: {hr['result'] or '-'}, {t}, hit {hr['hurt']} times "
                  f"(life lost {hr['life']}, in plan {hr['plan']})" + (" (counted from mid-round)" if hr["partial"] else ""),
                  file=sys.stderr, flush=True)

    def observe(self, s: State):
        """毎フレーム（手順の実行中も）呼ぶ。送られた攻撃（kind 10〜12）の出現と飛び出しを記録する。
        att_track[枠] = {"appear": 出たフレーム, "launch": 飛び出したフレーム, "land_x": 狙われた X（飛び出した瞬間の自機の X）}"""
        live = set()
        # 時刻はゲームの処理の回数（$10BB0A）で数える（処理落ちや演出で MAME のフレームと進み方がずれるため）。
        # Lua が数えた回数（s.ticks。999.98 秒の上限で止まらない）が届いていれば、それを使う
        if s.ticks is not None:
            if self.logic_prev is not None:
                self.logic_t += (s.ticks - self.logic_prev) & 0xFFFFFFFF
            self.logic_prev = s.ticks
        elif s.ram is not None:
            lc = (s.ram[0xBB0A] << 8) | s.ram[0xBB0B]
            if self.logic_prev is not None:
                self.logic_t += (lc - self.logic_prev) & 0xFFFF if lc != LOGIC_CAP else 1
            self.logic_prev = lc
        else:
            self.logic_t += 1
        now = self.logic_t
        if self.ATT_QUEUE and s.ram is not None:
            self._observe_queue(s, now)
        if self.ENGULF_COUNT and s.ram is not None:
            self._engulf_track(s, now)
        zc = ZAKO_CLEAR
        if (zc is not None and s.ram is not None
                and not (s.regs is not None and s.ram[0x5928] and not (FRAME_WAIT_PC[0] <= s.regs[17] <= FRAME_WAIT_PC[1]))):
            # 編隊ザコの経路を表と照らし合わせる（ゲームの処理の途中の局面は、物体の一部だけが動いているので使わない）
            try:
                zc.zp.observe(s.ram, now)
            except Exception as e:
                self.clear_errors += 1
                if self.clear_errors == 1:
                    print(f"[clear] path tracking failed ({e})", file=sys.stderr, flush=True)
        for o in s.objects:
            if o.kind not in self.AIM_KINDS:
                continue
            live.add(o.slot)
            a = self.att_track.get(o.slot)
            moving = bool(o.dx or o.dy)
            if a is None:
                a = self.att_track[o.slot] = {"appear": None if moving else now, "launch": None, "land_x": None}
                if moving:
                    a["launch"] = -1                      # 飛び出した後で初めて見えた（狙いの X は分からない）
                elif self.ATT_QUEUE:
                    self._queue_check(o.kind, now)
            if moving and a["launch"] is None:
                a["launch"] = now
                a["land_x"] = self.prev_x if self.prev_x is not None else s.x   # 飛び出したフレームの直前の自機の X
                if self.goal is not None and self.goal[2] == "lure":
                    self.stats["launch_lured"] = self.stats.get("launch_lured", 0) + 1
                self.stats["launch"] = self.stats.get("launch", 0) + 1
                if a["appear"] is not None:
                    w = self.stats.setdefault("wait", {})
                    w[now - a["appear"]] = w.get(now - a["appear"], 0) + 1
                self.stats["launch_edge"] = self.stats.get("launch_edge", 0) + (
                    min(a["land_x"] - FIELD_X[0], FIELD_X[1] - a["land_x"]) < 16 * DOT)
            # 降りてきて自機の高さを横切ったときの、自機との横の距離（誘導の効果の集計。手順の実行中も含む）
            if a["launch"] is not None and o.dy < 0 and not a.get("crossed") and o.y <= s.y:
                a["crossed"] = True
                d = abs(o.x - s.x)
                self.stats["cross"] = self.stats.get("cross", 0) + 1
                self.stats["cross_near16"] = self.stats.get("cross_near16", 0) + (d < 16 * DOT)
                self.stats["cross_near32"] = self.stats.get("cross_near32", 0) + (d < 32 * DOT)
        for o in s.objects:
            a = self.att_track.get(o.slot)
            if a is not None and o.kind in self.AIM_KINDS and a["launch"] is not None:
                d = max(abs(o.x - s.x), abs(o.y - s.y))
                a["mind"] = min(a.get("mind", 1 << 30), d)
        for k in [k for k in self.att_track if k not in live]:
            a = self.att_track.pop(k)
            if a.get("aim") and "mind" in a:
                # 手順の途中で「手順の位置に近づく」と予測した攻撃: 実際にいちばん近づいた距離（ドット）
                self.stats.setdefault("aim_" + a["aim"], []).append(a["mind"] // DOT)
        self.prev_x = s.x
        # 死神: 今の位置にとどまったら届くか、届くなら何フレーム後か（毎フレーム。手順の実行中も）
        fz = s.ram[0xBB40] if s.ram is not None else 0
        if fz == 1 and self.freeze_start is None:
            self.freeze_start = self.logic_t
        elif fz != 1:
            self.freeze_start = None
        self.freeze_left = max(0, FREEZE_LEN - (self.logic_t - self.freeze_start)) if self.freeze_start is not None else 0
        self.death_info = death_arrival(s, self.DEATH_LOOK, freeze=self.freeze_left) if s.deaths else []
        if self.DEATH_LOG and self.death_info:
            for d, r in zip(s.deaths, self.death_info):
                key = (d.slot, r["hit_t"] is None)
                prev = self.death_logged.get(d.slot)
                # 届くかどうかが変わったとき・30 フレームごとに表示
                if prev is None or prev[0] != key or s.frame - prev[1] >= 30:
                    self.death_logged[d.slot] = (key, s.frame)
                    print(f"[death] f{s.frame} slot{d.slot} at {d.x:04x},{d.y:04x} me {s.x:04x},{s.y:04x}: "
                          + (f"reaches me in {r['hit_t']} frames" if r["hit_t"] is not None else
                             f"does not reach me (closest {max(0, r['min_gap']) // DOT} dots at +{r['min_t']}"
                             + (f", leaves the field at +{r['exit_t']}" if r["exit_t"] else "") + ")"),
                          file=sys.stderr)

    def _engulf_track(self, s: State, now: int):
        """毎フレーム（observe から）: 相手のフィールドのこちらのノーマルアタックの飛び出しと行方を見て、判定（engulf_judge）と見比べる"""
        ram = s.ram
        st = self.stats
        for i in self.ENGULF_SLOTS:
            o = i * 0x100
            k = ram[o + 0x7B] if ram[o + 0x28] else None
            e = self.engulf.get(i)
            if e is not None and k != 10:
                del self.engulf[i]
                true = k == 0
                pred = e["first"] is not None
                key = f"engulf_{'yes' if pred else 'no'}_{'yes' if true else 'no'}"   # 判定_本当
                st[key] = st.get(key, 0) + 1
                if pred and true:
                    h = st.setdefault("engulf_lead", {})          # 初めて当てたのが、巻き込まれる何回前か（10 回ずつ）
                    b = (now - e["first"]) // 10 * 10
                    h[b] = h.get(b, 0) + 1
                    h = st.setdefault("engulf_when", {})          # 予測した巻き込まれる回と本当の回の差
                    d = max(-9, min(9, now - e["at"]))
                    h[d] = h.get(d, 0) + 1
                e = None
            if k == 10 and e is None and any(ram[o + 0x0C:o + 0x10]):
                self.engulf[i] = {"first": None, "at": None, "next": now}

    def engulf_judge(self, s: State, sim) -> bool:
        """返事を送った後に呼ぶ: 判定の時刻が来たノーマルアタックを 1 つだけ先読みする。先読みしたら True"""
        if s.ram is None or s.regs is None or not self.engulf:
            return False
        now = self.logic_t
        due = [(e["next"], i) for i, e in self.engulf.items() if e["first"] is None and e["next"] <= now]
        if not due:
            return False
        _, i = min(due)
        e = self.engulf[i]
        e["next"] = now + self.ENGULF_EVERY
        ram, o = s.ram, i * 0x100
        res = {}

        class _Stop(Exception):
            pass

        def p1(j):
            m = bytes(sim.u.mem_read(0x100000 + o, 0x100))
            if j > 1 and (not m[0x28] or m[0x7B] != 10):
                if m[0x28] and m[0x7B] == 0:
                    res["at"] = j
                raise _Stop()
            return ram[0xFD96]
        t0 = time.perf_counter()
        try:
            sim.predict_run(ram, s.regs, self.ENGULF_LOOK, p2_input=lambda j: ram[0xFD9C], p1_input=p1)
        except _Stop:
            pass
        st = self.stats
        st["engulf_runs"] = st.get("engulf_runs", 0) + 1
        st["engulf_ms"] = round(st.get("engulf_ms", 0) + 1000 * (time.perf_counter() - t0), 1)
        if "at" in res:
            e["first"], e["at"] = now, now + res["at"] - 1
        return True

    def _observe_queue(self, s: State, now: int):
        """待ち行列（tss_attack_formula.queued）を読む。前のゲームの処理の分は、出た攻撃と照らし合わせる（_queue_check）ために残す"""
        if now != self.q_t:
            self.q_prev, self.q_prev_t, self.q_first_prev = self.att_queue, self.q_t, self.q_first
            self.q_t = now
        self.att_queue = AF.queued(s.ram)
        first = {}
        for q in self.att_queue:
            k = (q["idx"], q["x"], q["y"])
            first[k] = self.q_first.get(k, now)
        self.q_first = first

    def _queue_check(self, kind: int, now: int):
        """攻撃（kind 10〜12）が止まった状態で出た: 1 回前の待ち行列の先頭の予測と比べる（集計だけ）"""
        st = self.stats
        q = self.q_prev[0] if self.q_prev and self.q_prev_t is not None else None
        if q is None:
            st["queue_unseen"] = st.get("queue_unseen", 0) + 1         # 積んだ回にそのまま出た（前もって分からない）
            return
        d = now - (self.q_prev_t + q["eta"])
        k_ = "queue_eta_exact" if d == 0 else ("queue_eta_late" if d > 0 else "queue_eta_early")
        if q["blocked"]:
            k_ = "queue_eta_blocked"
        st[k_] = st.get(k_, 0) + 1
        if q["kind"] != kind:
            st["queue_kind_diff"] = st.get("queue_kind_diff", 0) + 1
        f = self.q_first_prev.get((q["idx"], q["x"], q["y"]))
        if f is not None:
            h = st.setdefault("queue_lead", {})          # 待ち行列で最初に見てから出るまで（9 回ずつにまとめる）
            b = (now - f) // 9 * 9
            h[b] = h.get(b, 0) + 1

    def lure_goal(self, s: State):
        """(x, y, "lure" / "away", None) か None

        送られた攻撃のうち放物線で飛ぶもの（kind 10・11、kind 12 の一部）は、出てから 27 回（ゲームの処理の回数）止まって待ち、
        飛び出したフレームの自機の X（＋攻撃ごとの乱数のずれ。多くは ±12 ドット）へ向かって飛ぶ。
        飛び出した後に自機が動いても、狙いは変わらない（シミュレーターで確かめた）。そこで:
          1. 次の飛び出しに間に合うように、近い方の端の少し内側へ行く（それまでは、ほかのことをしてよい）
          2. 飛び出した攻撃が落ちてくる列（狙われた X）から、いちばん離れた位置へ動く"""
        mid = (FIELD_X[0] + FIELD_X[1]) // 2
        speed = max(self.speed, DOT)
        side = self.lure_side if self.lure_side is not None else (-1 if s.x < mid else 1)
        lx = FIELD_X[0] + self.LURE_IN if side < 0 else FIELD_X[1] - self.LURE_IN
        pend = [a["appear"] + self.LAUNCH_WAIT - self.logic_t for a in self.att_track.values()
                if a["launch"] is None and a["appear"] is not None]
        pend = [t for t in pend if t >= -2]
        need = abs(s.x - lx) // speed + self.LURE_LEAD
        # 出せる枠に空きがない間（blocked）は、いつ出るか分からないので数えない
        qpend = ([q["eta"] + self.LAUNCH_WAIT for q in self.att_queue if q["kind"] in (10, 11) and not q["blocked"]]
                 if self.ATT_QUEUE else [])
        if qpend and min(qpend) <= need and not (pend and min(pend) <= need):
            self.stats["lure_queue"] = self.stats.get("lure_queue", 0) + 1    # 待ち行列を見たので端へ寄り始めたフレーム
        pend += qpend
        if pend and min(pend) <= need:
            self.lure_side = side
            y = max(FIELD_Y[0], min(s.y, FIELD_Y[0] + self.LURE_LOW))
            return (lx, y, "lure", None)
        if not pend:
            self.lure_side = None
        # 飛び出した攻撃の落ちる列から離れる
        cols = [a["land_x"] for a in self.att_track.values() if a["land_x"] is not None
                and self.logic_t - a["launch"] <= self.LAND_WITHIN]
        if cols:
            best = max(range(FIELD_X[0] + self.LURE_IN, FIELD_X[1] - self.LURE_IN + 1, 2 * DOT),
                       key=lambda x: (min(abs(x - c) for c in cols), -abs(x - s.x)))
            if min(abs(s.x - c) for c in cols) < self.AWAY_DX or abs(best - s.x) > 4 * DOT:
                return (best, s.y, "away", None)
        return None

    # --- 安全な位置へ移る（SAFE_SPOT） ---------------------------------------------------------------
    # すぐに当たる攻撃がない（先読みの H フレームでは体力が減らない）とき、今の動き（目標がなければその場にとどまる、
    # 目標があればそこへ向かって止まる）を SAFE_LOOK フレーム続けると、攻撃などの箱とのすき間が SAFE_WANT より小さくなるなら、
    # 近くの位置（自機から SAFE_REACH 以内、SAFE_STEP おき）のうち、そこへ向かってとどまったときのすき間が最も大きい位置
    # （同じくらいなら、端までの余裕が大きく、近い位置）を目標（"safe"）にする。すき間が今より SAFE_GAIN 以上大きくなる
    # ときだけ移る。物体の動きは、何も押さずにとどまった場合をシミュレーターで 1 回先読みしたもの（--rom がなければ、
    # 今の移動量のまま進むとする）。2026-12-06 の 1.2.1 との対戦のリプレイで、攻撃を誘う位置や手順をやめた位置で
    # 18〜40 フレーム止まったまま、曲がって飛んでくるエキストラアタックに当たっていたため
    SAFE_SPOT = False
    SAFE_LOOK = 48
    SAFE_EVERY = 8            # 何フレームおきに調べ直すか（新しい危ない物体が出たときは、すぐ調べ直す）
    SAFE_WANT = 12 * DOT
    SAFE_GAIN = 4 * DOT
    SAFE_CAP = 20 * DOT       # すき間がこれ以上なら同じとみなす
    SAFE_STEP = 16 * DOT
    SAFE_REACH = 48 * DOT
    # 調べる物体: 死神・送られた攻撃・ボス関係。編隊ザコは入れない（手順の待機位置やザコを追う位置にはザコが来るのが当たり前で、
    # ザコとの接触は H フレームの先読みで避ける）
    SAFE_KINDS = (5, 9, 10, 11, 12, 20, 21, 22, 23)
    # ただし、移る先の候補は、編隊ザコとの箱のすき間がこれ以下になり、しかも今の動きより近づくなら選ばない
    # （2026-12-06 の MAME の試験: ザコを数えずに移る先を選ぶと、ザコとの接触が 10 ラウンドで 1 回から 7 回に増えた）
    SAFE_ZAKO = 4 * DOT

    def _safe_tracks(self, s: State):
        """この先 SAFE_LOOK フレームの、危ない物体の [(x, y, 箱), ...] と自機の箱（フレームごと）"""
        L = self.SAFE_LOOK
        if GAME_SIM is not None and s.ram is not None and s.regs is not None:
            held1 = s.ram[0xFD96]
            if getattr(GAME_SIM, "FAST_INPUTS", False):
                frames = GAME_SIM.predict_run(s.ram, s.regs, L, kinds=DODGE_KINDS, p2_input=[0] * L, p1_input=held1)
            else:
                frames = GAME_SIM.predict_run(s.ram, s.regs, L, kinds=DODGE_KINDS, p2_input=lambda t: 0,
                                              p1_input=lambda t: held1)
            boxes = GAME_SIM.last_boxes
            tracks, me_boxes = [], []
            for t, objs in enumerate(frames):
                bx = boxes[t] if t < len(boxes) else {}
                me_boxes.append(bx.get("me") or self.ME_BOX)
                tracks.append([(ox, oy, bx.get(slot) or self.OBJ_BOX, kind in self.SAFE_KINDS)
                               for slot, kind, ox, oy, hp in objs])
            return tracks, me_boxes
        objs = [o for o in s.objects if o.kind in DODGE_KINDS]
        tracks = [[(o.x + o.dx * t, o.y + o.dy * t, o.box or self.OBJ_BOX, o.kind in self.SAFE_KINDS) for o in objs]
                  for t in range(1, L + 1)]
        return tracks, [self.ME_BOX] * L

    def _safe_gap(self, s: State, tracks, me_boxes, gx, gy):
        """(gx, gy) へまっすぐ向かい、着いたらとどまったときの、SAFE_LOOK フレームの間の箱のすき間の最小
        (SAFE_KINDS の物体とのすき間, 編隊ザコとのすき間)（どちらも SAFE_CAP で頭打ち）"""
        x, y = s.x, s.y
        sp = max(self.speed, DOT)
        g_att = g_zako = self.SAFE_CAP
        for objs, mbox in zip(tracks, me_boxes):
            x += max(-sp, min(sp, gx - x))
            y += max(-sp, min(sp, gy - y))
            for ox, oy, ob, att in objs:
                g = _gap(x, y, mbox, ox, oy, ob)
                if att:
                    if g < g_att:
                        g_att = g
                elif g < g_zako:
                    g_zako = g
        return g_att, g_zako

    def safe_spot(self, s: State, fresh: bool):
        """SAFE_SPOT の目標 (x, y, "safe", None) か None（今の動きのままでよい）"""
        if not any(o.kind in self.SAFE_KINDS for o in s.objects):
            self.safe_cache = None
            return None
        c = self.safe_cache
        if c is not None and not fresh and 0 <= s.frame - c[0] < self.SAFE_EVERY:
            return c[1]
        tracks, me_boxes = self._safe_tracks(s)
        g = self.goal
        rx, ry = (g[0], g[1]) if g is not None else (s.x, s.y)
        ref, ref_z = self._safe_gap(s, tracks, me_boxes, rx, ry)
        res = None
        if ref < self.SAFE_WANT:
            best = None
            st = self.SAFE_STEP
            for gx in range(max(FIELD_X[0], s.x - self.SAFE_REACH), min(FIELD_X[1], s.x + self.SAFE_REACH) + 1, st):
                for gy in range(max(FIELD_Y[0], s.y - self.SAFE_REACH), min(FIELD_Y[1], s.y + self.SAFE_REACH) + 1, st):
                    gap, zgap = self._safe_gap(s, tracks, me_boxes, gx, gy)
                    if zgap <= self.SAFE_ZAKO and zgap < ref_z:
                        continue                  # 編隊ザコに触れそうになる位置へは移らない（今の動きより近づくとき）
                    k = (gap, min(edge_room(gx, gy), self.ROOM), -max(abs(gx - s.x), abs(gy - s.y)))
                    if best is None or k > best[0]:
                        best = (k, gx, gy)
            if best is not None and best[0][0] >= ref + self.SAFE_GAIN:
                res = (best[1], best[2], "safe", None)
                self.stats["safe_move"] = self.stats.get("safe_move", 0) + 1
                if self.HURT_LOG and (c is None or c[1] is None or max(abs(c[1][0] - res[0]), abs(c[1][1] - res[1])) > self.SAFE_STEP):
                    print(f"[safe] f{s.frame} {'staying' if g is None else 'going to the ' + g[2] + ' goal'} would come within "
                          f"{ref / DOT:.1f} dots of an object in {self.SAFE_LOOK} frames: move to ({res[0]:#06x},{res[1]:#06x}) "
                          f"(gap {best[0][0] / DOT:.1f} dots)", file=sys.stderr, flush=True)
        self.safe_cache = (s.frame, res)
        return res

    def __init__(self):
        self.safe_cache = None    # (調べたフレーム, safe_spot の結果)
        self.att_track = {}
        self.att_queue = []       # 出る前の攻撃（tss_attack_formula.queued。ATT_QUEUE のとき毎フレーム読む）
        self.q_prev, self.q_prev_t, self.q_t = [], None, None
        self.q_first, self.q_first_prev = {}, {}
        self.engulf = {}          # 相手のフィールドの枠 → こちらのノーマルアタックの判定（ENGULF_COUNT）
        self.death_info = []      # 死神ごとの到達の予測（death_arrival の戻り値。s.deaths と同じ順）
        self.death_logged = {}
        self.freeze_start = None
        self.freeze_left = 0
        self.prev_x = None
        self.logic_prev = None
        self.logic_t = 0
        self.lure_side = None
        self.goal = None          # (x, y, "wait" / "decoy", キー): 次の編隊の待機位置（tss_perfect_play.PerfectPlayer.prep_goal）
        self.fire_timer = 0
        self.charge_fire = None     # 溜め撃ち（tss_charge.ChargeEX が毎フレーム決める）: None / "hold"（A を押し続ける）/ "release"（放す）
        self.boss_mode = False      # BOSS_RUSH: shooting the boss now
        self.boss_since = 0
        self.boss_frames = 0
        self.boss_prep = False      # BOSS_PREP: the boss is still coming in; going under it first
        self.boss_hittable = None   # frame the boss could first be hit in this boss mode
        self.boss_dead = False
        self.boss_last = (0, 0)     # (health, phase) last seen
        self.boss_kills = 0
        self.boss_escapes = 0
        self.plan = STAY          # 今押し続けている方向
        self.plan_age = 0
        self.speed = 2 * DOT      # 自機の 1 フレームの移動量（RAM があれば P ROM の表から。なければ動いた量から覚える）
        self.shot_vy = None       # ショットの 1 フレームの上向きの速さ（P ROM の表）
        self.prev = None          # 前のフレームの (x, y, 押した方向)
        self.round_t = 0          # ラウンドの始めから何フレーム目か
        self.plan_seq = []        # これから押す方向の並び（途中で向きを変える動きのとき）
        self.clear_plan = None    # 残ったザコを片付ける（clear_goal）: ZakoClear.plan の結果
        self.clear_chain = (None, 0)   # (爆発で倒れた数 $10D50F, 最後に増えた時刻)
        self.clear_since = None   # 片付け始めた時刻（ゲームの処理の回数）
        self.clear_hold = False   # 起爆の後の連鎖を待っている（撃たない）
        self.clear_errors = 0
        self.clear_stats = {"episodes": 0, "frames": 0, "shots": 0, "orb_aims": 0}
        self.clear_orb = False    # 片付けで、連爆でオーブも倒れる相手を選んだか（記録に 1 回だけ出す）
        self.clear_orb_now = False   # 今（最後に clear_goal を呼んだフレームに）狙っている相手がそうか
        self.fire_hold = False    # オーブの溜め撃ち（tss_orb_charge）が、手順の実行中に A を押し続けている（手順の続きの先読みも押し続ける）
        if ZAKO_CLEAR is not None:
            ZAKO_CLEAR.zp.reset()
        self.stats = {"zako_frames": 0, "zako_still": 0, "zako_fire": 0, "hurt": 0,   # 手順を実行していないときの集計
                      # 被弾（track_hurt。手順の実行中も数える）: 回数・減った体力・手順の途中だったか・いちばん近かった危ない物体
                      "hurt_plan": 0, "hurt_life": 0, "hurt_by": {},
                      "rounds": 0, "hurt_rounds": []}   # 被弾を数えたラウンドの数と、ラウンドごとの被弾の回数
        self.prev_hurt_state = None
        self.hurt_round = None            # 被弾を数えているラウンド（track_hurt）
        self.hurt_rounds_n = 0
        self.hurt_seen = 0                # track_hurt で RAM を見たフレームの数
        self.hist = []
        self.seen_attacks = set()
        self.emergencies = 0      # 途中で向きを変える動きまで調べた回数
        self.frame_t0 = None      # このフレームの状態が届いた時刻（time.perf_counter()。serve が入れる）
        self.budget_cuts = 0      # 時間の上限（EVAL_BUDGET_MS）で評価しなかった候補があった回数
        self.charge_quits = 0     # 溜めるのをやめて撃った回数（CHARGE_QUIT）
        self.quit_at = None       # 溜めるのをやめた時刻（ゲームの処理の回数。やめた後の QUIT_FRAMES フレームの間だけ）
        self.quit_t0 = 0          # そのときの fire_timer
        self.budget_skips = 0     # 時間の上限で、途中で向きを変える動きを調べなかった回数
        self.death_center_n = 0   # DEATH_CENTER: frames the center move was chosen
        self.death_center_on = False
        self.center_lock = None     # CENTER_HOLD: (x, y, until frame)
        self.center_holds = 0
        self.prev_threat_ids = set()
        self.prev_sig = None      # 前のフレームの自機と物体の位置（フィールドが止まっているかの判定）
        self.frozen = 0           # フィールドが止まっているフレーム数
        self.freeze_planned = False   # 止まっている間に動きを選んだか
        self.prev_lc = None
        self.prev_vel = {}
        self.plan_goal = None     # 動きを選んだときの目標の位置
        self.last_gap = 0         # 選んだ動きの、箱のすき間（H フレームの間の最小）
        self.last_real = 0        # 選んだ動きで、本当に体力が減るフレーム（H + 1 なら減らない）
        self.replans = 0          # 動きを選び直した回数（先読みをした回数）
        self.last_frame = None
        if GAME_SIM is not None:
            GAME_SIM.record_boxes = True

    # --- 射撃: 押して離す形（押しっぱなしは溜め撃ち） -------------------------------
    def fire_at(self, t: int) -> int:
        """t フレーム後（t = 1 が次のフレーム）に押す A。ボスを撃つ間（boss_mode）は BOSS_FIRE_PERIOD フレームごと。
        溜め撃ちで溜めている間（charge_fire = "hold"）は押し続け、放すとき（"release"）は 2 フレーム放す"""
        cf = getattr(self, "charge_fire", None)
        if cf == "hold":
            return FIRE
        if cf == "release" and t <= 2:
            return 0
        if cf == "quit":
            k = self.fire_timer + t - 1 - self.quit_t0 - 2
            return FIRE if k >= 0 and k % self.QUIT_PERIOD < self.QUIT_PERIOD // 2 else 0
        p = self.BOSS_FIRE_PERIOD if self.boss_mode else 6
        return FIRE if (self.fire_timer + t - 1) % p < max(1, p // 2) else 0

    # --- 危険がないときに行きたい方向 ---------------------------------------------
    def preferred(self, s: State) -> int:
        # 次の編隊の待機位置（またはおとりの位置）へ先に動く（PerfectPlayer.prep_goal が入れる）
        if self.goal is not None:
            gx, gy = self.goal[0], self.goal[1]
            d = 0
            if gx > s.x + self.GOAL_DEAD:
                d |= RIGHT
            elif gx < s.x - self.GOAL_DEAD:
                d |= LEFT
            if gy > s.y + self.GOAL_DEAD:
                d |= UP
            elif gy < s.y - self.GOAL_DEAD:
                d |= DOWN
            return d if d else STAY
        cands = [o for o in s.objects if o.kind in (1, 2) and o.y > s.y and o.hp > 0]
        if cands:
            t = min(cands, key=lambda o: abs(o.x - s.x))
            if t.x > s.x + 2 * DOT:
                return RIGHT
            if t.x < s.x - 2 * DOT:
                return LEFT
        return STAY

    # --- 1 つの候補を評価: (最初に当たるフレーム, 最小のすき間) ------------------------
    def _cand_fires(self, s: State, fire=True):
        """先読みの候補に足す A（t = 1..H の並び）。fire = False なら撃たない。実際に送る A と同じ決め方（fire_ok・fire_override）。
        fire_hold（オーブの溜め撃ちが、手順の実行中に A を押し続けている間）なら、fire = False でも押し続ける"""
        if not fire:
            return [FIRE if self.fire_hold else 0] * self.H
        if self.FIRE_MATCH:
            ov = self.fire_override(s)
            if ov is not None:
                if self.goal[2] == "clear" and any(o.kind in self.ATTACK_KINDS and o.y > s.y for o in s.objects):
                    # 攻撃が上にある間（ORB_AIM_FIRST）: 今撃つなら次は離し、今離すなら次に撃ってまた離す。その後は、ふだんの撃ち方を
                    # 続けるとみなす（離した後に撃つのを入れないと、攻撃を撃ち落として通れる動きが、危ないと見えた）
                    head = [FIRE, 0] if ov else [0, FIRE, 0]
                    return head + [self.fire_at(t) for t in range(len(head) + 1, self.H + 1)]
                return [ov] + [0] * (self.H - 1)
        if not self.fire_ok(s):
            return [0] * self.H
        return [self.fire_at(t) for t in range(1, self.H + 1)]

    def _cand_args(self, s: State, plan, fire=True):
        """plan: 方向（全フレーム同じ）か、フレームごとの方向の並び（長さ H）。
        fire: ふだんの撃ち方（押して離す）を足す（False: plan の入力そのまま。手順の続きの先読み用）"""
        seq = plan if isinstance(plan, (list, tuple)) else [plan] * self.H
        fires = self._cand_fires(s, fire)
        inputs = [seq[t - 1] | fires[t - 1] for t in range(1, self.H + 1)]
        return (s.ram, s.regs, inputs, DODGE_KINDS, self.MARGIN, self.SAFE_GAP, self.ME_BOX, self.OBJ_BOX,
                self.round_t + self.H)

    def evaluate_sim(self, s: State, plan):
        return score_candidate(GAME_SIM, *self._cand_args(s, plan))

    def _c_score_ok(self, s: State) -> bool:
        return (C_SCORE and EVAL_POOL is None and VALUE_NET is None and s.regs is not None and s.ram is not None
                and getattr(GAME_SIM, "FAST_SCORE", False))

    def freeze_hit(self, s: State, plan, look: int, frames=None):
        """plan の動き（候補と同じ A）で進め、(フィーバー開始の停止（$10BB42 が 0 でない）が始まるフレーム, 停止しているフレームを
        除いて数えて体力が減るフレーム) を返す。FREEZE_PROBE フレーム以内に停止が始まらなければ、停止は None で打ち切る。
        体力が減らなければ look + 1。H フレームより先は、最後の方向を押し続ける"""
        sim = GAME_SIM
        seq = list(plan) if isinstance(plan, (list, tuple)) else [plan] * self.H
        fires = self._cand_fires(s, True)
        inputs = [seq[t] | fires[t] for t in range(self.H)]
        last = seq[-1]
        ram = s.ram
        life = ram[0xD014]
        res = {"fz": None, "act": 0, "hit": look + 1}

        class _Stop(Exception):
            pass

        def p2(t):
            if t > 1:
                b = bytes(sim.u.mem_read(0x10BB42, 2))
                if b[0] | b[1]:
                    if res["fz"] is None:
                        res["fz"] = t - 1
                else:
                    res["act"] += 1
                if bytes(sim.u.mem_read(0x10D014, 1))[0] < life:
                    res["hit"] = res["act"]
                    raise _Stop()
                if res["act"] > look or (res["fz"] is None and t - 1 >= self.FREEZE_PROBE):
                    raise _Stop()
            return inputs[t - 1] if t <= self.H else last
        try:
            sim.predict_run(ram, s.regs, frames or self.FREEZE_PROBE + look + 64, p2_input=p2, p1_input=ram[0xFD96])
        except _Stop:
            pass
        return res["fz"], res["hit"]

    def orb_near_fever(self, s: State) -> bool:
        """どちらかのフィールドにオーブ（種類 3）があるか"""
        m = s.ram
        return any(m[o + 0x28] and m[o + 0x7B] == 3 for a in (0x3400, 0x0000) for o in range(a, a + 30 * 0x100, 0x100))

    def freeze_check(self, s: State, scored, plan, ev):
        """停止を見込んだ確認（FREEZE_LOOK を参照）。戻り値は (使う動き, その評価, 停止の前にボムを使うか)"""
        st = self.stats
        t0 = time.perf_counter()
        st["freeze_probe"] = st.get("freeze_probe", 0) + 1
        out = (plan, ev, False)
        # まず FREEZE_PROBE フレームだけ進めて、停止が始まるかを見る（ほとんどの場面はここで終わる。最初のフレームの区切りまで
        # 進まない局面でも、空回りがこのフレーム数の分で済む）
        fz, act = self.freeze_hit(s, plan, self.FREEZE_ACT, self.FREEZE_PROBE + 1)
        if fz is not None and act > self.FREEZE_ACT:
            fz, act = self.freeze_hit(s, plan, self.FREEZE_ACT)
        if fz is not None:
            st["freeze_seen"] = st.get("freeze_seen", 0) + 1
            if act <= self.FREEZE_ACT:
                st["freeze_danger"] = st.get("freeze_danger", 0) + 1
                best = (act, plan, ev)
                tried = 0
                for _, m, e in scored:
                    if tried >= self.FREEZE_CANDS:
                        break
                    if m is plan or m == plan:
                        continue
                    tried += 1
                    _, a = self.freeze_hit(s, m, self.FREEZE_ACT)
                    if a > best[0]:
                        best = (a, m, e)
                        if a > self.FREEZE_ACT:
                            break
                bomb = best[0] <= self.DANGER_BOMB
                fmt = lambda p: str(p) if not isinstance(p, (list, tuple)) else f"{p[0]}..{p[-1]}"
                msg = (f"[freeze] f{s.frame}: the field stops in {fz} frames (a Fever starts); the chosen move {fmt(plan)} is hit "
                       f"after {act} moving frames")
                if best[1] is not plan:
                    st["freeze_switch"] = st.get("freeze_switch", 0) + 1
                    msg += (f"; switch to {fmt(best[1])} ("
                            + ("not hit" if best[0] > self.FREEZE_ACT else f"hit after {best[0]}") + ")")
                if bomb:
                    msg += f"; bomb before the freeze (bombs {s.bombs})"
                print(msg, file=sys.stderr, flush=True)
                out = (best[1], best[2], bomb)
        st["freeze_ms"] = round(st.get("freeze_ms", 0) + 1000 * (time.perf_counter() - t0), 1)
        return out

    def evaluate_plans(self, s: State, plans, fire=True, share=0, deadline=None):
        """plans の各候補（方向、またはフレームごとの方向の並び）を評価する。score_candidate と同じ形の結果の並び。
        share: 最初の share フレームが同じ候補は、そこまでを 1 回だけ先読みする（C の評価のとき。結果は同じ）。
        deadline: time.perf_counter() の値。これを過ぎたら残りの候補は評価せず、結果は None（C の評価のとき。
        最初の候補は必ず評価する）"""
        if self._c_score_ok(s):
            fires = self._cand_fires(s, fire)
            inputs = []
            for plan in plans:
                seq = plan if isinstance(plan, (list, tuple)) else [plan] * self.H
                inputs.append([seq[t - 1] | fires[t - 1] for t in range(1, self.H + 1)])
            st_hit = HIT_STATES_REAL and s.ram[0x5940] not in HIT_STATES
            params = (self.MARGIN, self.SAFE_GAP, tuple(self.ME_BOX), tuple(self.OBJ_BOX), tuple(HIT_STATES), st_hit,
                      (FIELD_X[0], FIELD_X[1], FIELD_Y[0], FIELD_Y[1]), 24 * DOT)
            budget = 0.0 if deadline is None else max(1e-6, deadline - time.perf_counter())
            return GAME_SIM.score_plans(s.ram, s.regs, self.H, DODGE_KINDS, inputs, s.ram[0xFD96], STOP_ON_HIT, params,
                                        share=share, budget=budget)
        if EVAL_POOL is not None:
            args = [self._cand_args(s, p, fire) for p in plans]
            if EVAL_SHM is not None and s.ram is not None and len(s.ram) == RAM_SIZE:
                global EVAL_SHM_SEQ
                EVAL_SHM_SEQ += 1
                EVAL_SHM.buf[:RAM_SIZE] = s.ram
                args = [(EVAL_SHM_SEQ,) + tuple(a[1:]) for a in args]
            return EVAL_POOL.map(_worker_score, args)
        return [score_candidate(GAME_SIM, *self._cand_args(s, p, fire)) for p in plans]

    def evaluate_all(self, s: State):
        """MOVES の全候補（同じ方向を押し続ける）を評価する（MOVES と同じ順。score_candidate を参照）"""
        if GAME_SIM is None or s.ram is None:
            return [self.evaluate_simple(s, m) for m in MOVES]
        return self.evaluate_plans(s, MOVES)

    def evaluate_simple(self, s: State, move: int):
        dx = (self.speed if move & RIGHT else 0) - (self.speed if move & LEFT else 0)
        dy = (self.speed if move & UP else 0) - (self.speed if move & DOWN else 0)

        def me(t):
            x = min(max(s.x + dx * t, FIELD_X[0]), FIELD_X[1])
            y = min(max(s.y + dy * t, FIELD_Y[0]), FIELD_Y[1])
            return x, y
        tracks = []      # [(box, [(x, y) t=1..H])]
        deaths = [o for o in s.objects if o.kind == 5]
        for o, pred in zip(deaths, predict_deaths(s, self.H, me_path=me) if deaths else []):
            tracks.append((o.box or self.OBJ_BOX, [(x, y) for x, y, _ in pred]))
        for o in s.objects:
            if o.kind in DODGE_KINDS and o.kind != 5:
                tracks.append((o.box or self.OBJ_BOX, [(o.x + o.dx * t, o.y + o.dy * t) for t in range(1, self.H + 1)]))
        first_hit, min_gap = self.H + 1, self.SAFE_GAP
        # ボムコイン: 今の移動量で進み、フィールドの端で跳ね返るものとする（面の入れ替わりは分からないので考えない）
        coin_dist = 0
        c = s.coin
        if c and c.is_bomb_coin and c.state == 1 and s.bombs < 8:
            cx, cy, cdx, cdy = c.x, c.y, c.dx, c.dy
            coin_dist = None
            for t in range(1, self.H + 1):
                cx += cdx; cy += cdy
                if not (COIN_X[0] <= cx <= COIN_X[1]):
                    cx = min(max(cx, COIN_X[0]), COIN_X[1]); cdx = -cdx
                if not (COIN_Y[0] <= cy <= COIN_Y[1]):
                    cy = min(max(cy, COIN_Y[0]), COIN_Y[1]); cdy = -cdy
                mx, my = me(t)
                d = max(abs(cx - mx), abs(cy - my))
                coin_dist = d if coin_dist is None else min(coin_dist, d)
        for box, pts in tracks:
            for t, (ox, oy) in enumerate(pts, 1):
                mx, my = me(t)
                g = _gap(mx, my, self.ME_BOX, ox, oy, box)
                min_gap = min(min_gap, g)
                if g <= self.MARGIN and first_hit > t:
                    first_hit = t
        return first_hit, min_gap, False, False, coin_dist, 0.0, first_hit, edge_room(*me(self.H))

    def decide(self, s: State) -> int:
        t_dec = time.perf_counter()
        deadline = t_dec + EVAL_BUDGET_MS / 1000.0 if EVAL_BUDGET_MS > 0 else None
        if deadline is not None and FRAME_EVAL_MS > 0 and self.frame_t0 is not None:
            # 状態が届いてから FRAME_EVAL_MS までに評価を終える（判断の前の計算が長かったフレーム。少なくとも EVAL_MIN_MS は使う）
            deadline = min(deadline, max(self.frame_t0 + FRAME_EVAL_MS / 1000.0, t_dec + EVAL_MIN_MS / 1000.0))
        # 自機の速さ・ショットの速さ: キャラクター（$10D007）と編隊接触後か（$105978）で、P ROM の表から決める
        if s.ram is not None:
            self.speed, self.shot_vy = SPD.p2_speeds(s.ram)
        # RAM が届いていなければ、自機の移動量を覚える（--rom がないときの予測用）
        elif self.prev and self.prev[2] & (LEFT | RIGHT):
            d = abs(s.x - self.prev[0])
            if 0 < d < 8 * DOT:
                self.speed = max(self.speed, d)

        # フィールドが止まっている（ゲーム全体が止まる間・処理落ち）: 自機も物体も前のフレームと同じ位置なら、入力は効かない。
        # 止まっている間に一度選んだ動き（plan_seq。止まっている残りと、動き出した後を、フレームごとに並べたもの）を、
        # 先読みせずに順に使う。残りが FREEZE_KEEP フレームより少なくなったら選び直す（2026-12-04 のテストプレイ:
        # ゲームが約 40 フレーム止まった間、どの方向でも止まった後に当たると予測されて、毎フレーム途中で向きを変える動きまで
        # 調べ（1 フレーム 150〜190 ms）、返事が遅れ、動き出した直後のボムが 3 フレーム遅れて被弾した）
        sig = (s.x, s.y, tuple(sorted((o.slot, o.kind, o.x, o.y) for o in s.objects)))
        # 前に考えたときから、ゲームの処理（$10BB0A）が何回進んだか（先読みの 1 フレームはゲームの処理 1 回。
        # 処理落ちのフレームでは 0、返事が遅れて考えなかったフレームがあれば 2 以上）。選んだ動きの並びはこの数だけ進める
        # Lua が数えた回数（s.ticks）が届いていれば、999.98 秒の上限の後もそれで数える
        if s.ticks is not None:
            lc, wrap = s.ticks, 0xFFFFFFFF
        else:
            lc, wrap = (int.from_bytes(s.ram[0xBB0A:0xBB0C], "big") if s.ram is not None else None), 0xFFFF
            if lc == LOGIC_CAP:
                lc = None                                  # 上限で止まっている: 1 フレームに 1 回進むとみなす
        ticks = 1
        if lc is not None and self.prev_lc is not None:
            ticks = (lc - self.prev_lc) & wrap
            if ticks > self.RESUME_GAP + 2:
                ticks = 1                                  # ラウンドが変わったなど
        self.prev_lc = lc
        if (self.FREEZE_KEEP and not self.resume and sig == self.prev_sig and self.prev is not None and self.last_frame is not None
                and 0 < s.frame - self.last_frame <= self.RESUME_GAP):
            self.frozen += 1
            if self.freeze_planned and len(self.plan_seq) >= self.FREEZE_KEEP + ticks:
                self.last_frame = s.frame
                self.round_t += 1
                for _ in range(ticks):
                    self.plan = self.plan_seq.pop(0)
                    self.plan_age += 1
                bits = self.plan | ((self.prev[2] & FIRE) if self.charge_fire is None else self.fire_at(1))
                self.prev = (s.x, s.y, bits)
                return bits
        else:
            self.frozen = 0
            self.freeze_planned = False
        self.prev_sig = sig

        # ラウンドの始めから何フレーム目か（学習済みの評価に渡す。フレームが飛んだら新しいラウンドとみなす）
        if self.last_frame is None or s.frame != self.last_frame + 1:
            self.round_t = 0
        else:
            self.round_t += 1
        if self.resume or self.last_frame is None or not (0 < s.frame - self.last_frame <= self.RESUME_GAP):
            # 手順を実行していた間（など）は decide が呼ばれない。戻った最初のフレームで、手順の前に選んだ動きの残りを
            # 使わず、すぐ選び直す（以前は、戻ってから最大 2 フレーム、古い動きのまま止まっていて被弾した）。
            # 手順が 1〜2 フレームで終わったときも選び直す（resume。2026-12-26）: 以前は処理落ちで飛んだフレームと同じ扱いで、
            # 「撃ち続ければ当たらない」と見て選んだ動きを、手順で撃つのが止まった後もそのまま続けて被弾した（記録 1219_230746 の
            # 21668 フレーム目: 右下の隅で、真上から落ちてくる攻撃を撃ち落とす途中に、編隊 11 の手順が 1 フレームだけ動いた）
            self.plan_seq = []
            self.plan_age = 0
            self.plan = STAY
            self.last_first_hit = 0
        self.resume = False
        self.last_frame = s.frame
        bg = self.boss_goal(s) if self.BOSS_RUSH else None
        if bg is not None:
            if not self.boss_mode:
                self.boss_since = s.frame
                self.boss_hittable = None
                self.boss_dead = False
                if self.boss_prep:
                    print(f"[boss] f{s.frame}: the boss (health {s.boss.hp}) is coming in at ({s.boss.x:#06x},{s.boss.y:#06x}): go under it first",
                          file=sys.stderr, flush=True)
            self.boss_mode = True
            self.boss_watch(s)
            self.boss_frames += 1
            if not (self.ORB_AIM_FIRST and self.clear_orb_now and self.goal is not None and self.goal[2] == "clear"
                    and not (self.BOSS_PIN and self.boss_pin(s))):
                self.goal = bg            # オーブを巻き込めるザコを狙えるときは、そちらが先
        elif self.boss_mode:
            self.boss_watch(s)
            self.boss_mode = False
            self.goal = None
            hp, ph = self.boss_last
            h0 = self.boss_hittable if self.boss_hittable is not None else self.boss_since
            if self.boss_dead:
                self.boss_kills += 1
                what = "destroyed"
            elif ph == 3:
                self.boss_escapes += 1
                what = f"NOT destroyed: it left with health {hp} (time up)"
            else:
                self.boss_escapes += 1
                what = f"NOT destroyed: gone with health {hp} (phase {ph})"
            print(f"[boss] f{s.frame}: boss mode over after {s.frame - self.boss_since} frames ({s.frame - h0} since it could be hit): {what}",
                  file=sys.stderr, flush=True)
        if bg is None and (self.goal is None or self.goal[2] in ("chase", "lure", "away", "safe")):
            self.goal = None
            if self.LURE:
                self.goal = self.lure_goal(s)         # 送られた攻撃を端へ誘導する位置 / 誘導した端から離れる位置
            if self.goal is None and self.CHASE:
                self.goal = self.chase_goal(s)        # 残った編隊ザコを追いかけて撃つ位置
        threats = any(o.kind in DODGE_KINDS for o in s.objects)
        # 新しく出た危ない物体（ザコ以外）・目標の変化: すぐ選び直す（REPLAN_SAFE）
        others = [o for o in s.objects if o.kind in DODGE_KINDS and o.kind not in (1, 2)]
        cur_ids = {(o.slot, o.kind) for o in others}
        fresh = bool(cur_ids - self.prev_threat_ids)
        if self.SAFE_SPOT and self.last_real > self.H and self.last_first_hit > self.H:
            # すぐに当たる攻撃がない: 今の動きを続けると危なくなるなら、より安全な位置を目標にする
            try:
                sg = self.safe_spot(s, fresh)
            except Exception as e:
                sg = None
                print(f"[safe] failed ({e})", file=sys.stderr)
            if sg is not None:
                self.goal = sg
        self.prev_threat_ids = cur_ids
        # 飛び出した（移動量が急に変わった）物体もすぐ選び直す（待っていた送られた攻撃が飛び出すときなど）
        vel = {(o.slot, o.kind): (o.dx, o.dy) for o in others}
        for k_, (dx_, dy_) in vel.items():
            pv = self.prev_vel.get(k_)
            if pv is not None and abs(dx_ - pv[0]) + abs(dy_ - pv[1]) > self.LAUNCH_DV:
                fresh = True
                break
        self.prev_vel = vel
        near_other = any(max(abs(o.x - s.x), abs(o.y - s.y)) < self.REPLAN_NEAR for o in others)
        goal_key = None if self.goal is None else (self.goal[0], self.goal[1], self.goal[2])
        pg = self.plan_goal
        goal_changed = ((goal_key is None) != (pg is None)
                        or (goal_key is not None and (goal_key[2] != pg[2]
                                                      or max(abs(goal_key[0] - pg[0]), abs(goal_key[1] - pg[1])) > self.GOAL_REPLAN)))
        interval = self.REPLAN
        if self.REPLAN_SAFE and self.last_first_hit > self.H and self.last_real > self.H and not near_other:
            if self.last_gap >= self.SAFE_GAP:
                interval = self.REPLAN_SAFE
            elif self.last_gap >= self.REPLAN_MID_GAP:
                interval = self.REPLAN_MID
        # ボムコインを取りに行くか（ボムが 8 個未満で、ボムコインが出ているとき）
        chase = bool(s.coin and s.coin.is_bomb_coin and s.coin.state in (1, 2) and s.bombs < 8)
        want = self.preferred(s)
        bits = 0
        if not threats and not chase and VALUE_NET is None:
            self.plan, self.plan_age = want, 0
            self.plan_seq = []
        elif (self.plan_age <= 0 or self.plan_age >= interval or self.last_first_hit <= self.H or chase
              or (self.REPLAN_SAFE and (fresh or goal_changed))):
            if goal_changed or self.plan_goal is None:
                self.plan_goal = goal_key
            self.replans += 1
            use_sim = GAME_SIM is not None and s.ram is not None

            death_cache = {}
            reaper = bool(self.DEATH_ESCAPE and s.deaths)

            def death_key(plan, room):
                """死神がいるとき: (届くまでのフレーム数（DEATH_ESC_STEP でまとめる）, 端までの余裕（DEATH_ROOM まで））"""
                if not reaper:
                    return (0, 0)
                k = tuple(plan) if isinstance(plan, (list, tuple)) else plan
                if k not in death_cache:
                    death_cache[k] = self.death_escape(s, plan)
                return (min(death_cache[k], self.DEATH_ESC_CAP) // self.DEATH_ESC_STEP, min(room, self.DEATH_ROOM))

            rise_cache = {}
            rising = bool(self.RISE_TRAP and any(o.kind in (1, 2, 3) and o.dy >= self.RISE_VY for o in s.objects))

            def rise_key(plan):
                """上がってくるザコと上端に挟まれるまでの余裕（RISE_STEP でまとめる。RISE_CAP で頭打ち）"""
                if not rising:
                    return 0
                k = tuple(plan) if isinstance(plan, (list, tuple)) else plan
                if k not in rise_cache:
                    rise_cache[k] = self.rise_slack(s, plan)
                return min(rise_cache[k], self.RISE_CAP) // self.RISE_STEP

            def key(plan, ev):
                first_hit, gap, bomb_gain, wasted, coin_dist, value, real_hit, room = ev
                first = plan[0] if isinstance(plan, (list, tuple)) else plan
                dk = death_key(plan, room)
                rk = rise_key(plan)
                # ボムがないとき（死神に捕まると防げない）は、死神の項目を「箱が近づくのが遅い」より先に比べる
                # （2026-12-07 の MAME の試験: 箱の判定を先に比べたため、近くの攻撃を避けるうちに隅にとどまり、死神に捕まった）。
                # DEATH_FIRST なら、ボムがあるときも先に比べる
                dk_first = dk if s.bombs == 0 or self.DEATH_FIRST else (0, 0)
                # 1) 本当に体力が減るのが遅いほど良い（減らないのが一番）
                # 2) 箱が近づく（余裕を持たせた判定で当たる）のが遅いほど良い
                # 2.5) 死神がいるとき: 動いた後に死神が届くのが遅いほど良い・端まで DEATH_ROOM 以上の余裕がある（DEATH_ESCAPE）
                # 2.6) 上がってくるザコと上端に挟まれるまでの余裕が大きいほど良い（RISE_TRAP。RISE_CAP 以上は同じ）
                # 3) すき間が COIN_GAP 以上あれば同じとみなす（その範囲ならコインを優先する）
                # 4) ボムが増える 5) コインを点数の面で取ってしまわない 6) ボムコインに近づく
                # 7) 端まで ROOM 以上の余裕がある（端や隅に追い込まれない）
                # 8) 学習済みの評価（--value） 9) すき間が大きいほど良い 10) 行きたい方向 11) 今の方向（ふらつき防止）
                # 溜めている間は、3) のすき間を CHARGE_SAFE までにする（それ以上は同じとみなし、7) の端までの余裕を先に比べる）
                holding = self.charge_fire == "hold" and self.CHARGE_SAFE is not None
                if self.goal is not None:
                    # 次の編隊の待機位置へ向かう間は、すき間が GOAL_GAP 以上あれば、行きたい方向をすき間の大きさより優先する
                    # 待機位置が端に近いときは、端までの余裕の条件をその位置の余裕までゆるめる
                    # 目標へ向かう方向は、目標で止まるので、24 フレーム押し続けた先（壁際）の余裕ではなく、目標の余裕で比べる
                    room_cap = max(0, min(self.ROOM, edge_room(self.goal[0], self.goal[1])))
                    r_ = room_cap if first == want else min(room, room_cap)
                    safe = min(self.GOAL_SAFE, self.CHARGE_SAFE) if holding else self.GOAL_SAFE
                    return (real_hit, dk_first, first_hit, dk, rk, min(gap, safe), bomb_gain, not wasted, -coin_dist,
                            r_, round(value / self.VALUE_STEP), min(gap, self.GOAL_GAP),
                            first == want, gap, first == self.plan)
                safe = min(self.COIN_GAP, self.CHARGE_SAFE) if holding else self.COIN_GAP
                return (real_hit, dk_first, first_hit, dk, rk, min(gap, safe), bomb_gain, not wasted, -coin_dist,
                        min(room, self.ROOM), round(value / self.VALUE_STEP), gap, first == want, first == self.plan)

            plans = list(MOVES)
            if use_sim and self.plan_seq and len(set(self.plan_seq)) > 1:
                # 途中で向きを変える動きの続き（選び直しても、まだ良ければそのまま続ける）
                plans.append(self.plan_seq + [self.plan_seq[-1]] * (self.H - len(self.plan_seq)))
            center = cseq = calias = None
            lock = self.center_lock
            if lock is not None and (not s.deaths or s.frame > lock[2]
                                     or max(abs(s.x - lock[0]), abs(s.y - lock[1])) <= max(self.speed, DOT)):
                lock = self.center_lock = None
            if use_sim and self.DEATH_CENTER and s.deaths:
                # 中心へ向かう動きを続けている（CENTER_HOLD）
                cseq, center = self.center_plan(s, target=(lock[:2] if lock is not None else None))
                if cseq and cseq == [cseq[0]] * self.H:
                    calias = cseq[0]          # 9 方向のどれかと同じ
                elif cseq and cseq not in plans:
                    plans.append(cseq)
            if use_sim and self.boss_mode and self.goal is not None and self.goal[2] == "boss":
                # ボスの真下へ向かい、着いたら止まる動き（方向を H フレーム押し続ける候補では、ボスに近づきすぎて選ばれない）
                gseq = self._seq_to(s, self.goal[0], self.goal[1])
                if gseq != [gseq[0]] * self.H and gseq not in plans:
                    plans.append(gseq)
            if use_sim and self._c_score_ok(s):
                # 時間の上限があるときに備えて、大事な候補から評価する: 続けている動き・中心へ向かう動きなど（並び）→
                # 今の方向 → 行きたい方向 → ほかの方向（MOVES の順）。並べ替えは評価の順だけで、比べ方は変わらない
                def prio(i):
                    m = plans[i]
                    if isinstance(m, (list, tuple)):
                        return (0, i)
                    return (1, 0) if m == self.plan else ((2, 0) if m == want else (3, i))
                order = sorted(range(len(plans)), key=prio)
                evs = [None] * len(plans)
                for i, ev in zip(order, self.evaluate_plans(s, [plans[i] for i in order], deadline=deadline)):
                    evs[i] = ev
                if any(ev is None for ev in evs):
                    self.budget_cuts += 1
            else:
                evs = self.evaluate_all(s) if len(plans) == len(MOVES) else (
                    self.evaluate_plans(s, plans) if use_sim else self.evaluate_all(s))
            scored = [(key(m, ev), m, ev) for m, ev in zip(plans, evs) if ev is not None]
            scored.sort(key=lambda x: x[0], reverse=True)
            # どの方向を押し続けても H フレーム以内に体力が減るなら、途中で向きを変える動きも調べる:
            # よい方から EMERGENCY_FIRST 個の方向を EMERGENCY_SWITCH フレーム押し、そのあと別の方向を押し続ける
            if (use_sim and self.EMERGENCY_FIRST > 0 and scored[0][2][6] <= self.H
                    and deadline is not None and time.perf_counter() >= deadline):
                self.budget_skips += 1             # 時間の上限を過ぎた: 途中で向きを変える動きは調べない
            elif use_sim and self.EMERGENCY_FIRST > 0 and scored[0][2][6] <= self.H:
                firsts = []
                for _, m, _ in scored:            # 途中で向きを変える動きの続きなら、その最初の方向を使う
                    m0 = m[0] if isinstance(m, (list, tuple)) else m
                    if m0 not in firsts:
                        firsts.append(m0)
                    if len(firsts) >= self.EMERGENCY_FIRST:
                        break
                k = self.EMERGENCY_SWITCH
                plans = [[a] * k + [b] * (self.H - k) for a in firsts for b in MOVES if b != a]
                evs2 = self.evaluate_plans(s, plans, share=k, deadline=deadline)
                if any(ev is None for ev in evs2):
                    self.budget_cuts += 1
                scored += [(key(p, ev), p, ev) for p, ev in zip(plans, evs2) if ev is not None]
                scored.sort(key=lambda x: x[0], reverse=True)
                self.emergencies += 1
                if self.CHARGE_QUIT and self.charge_fire == "hold" and scored[0][2][6] <= self.QUIT_LOOK:
                    q = self.quit_moves(s, key, k, deadline)      # 溜めるのをやめて撃てば、避けられるか
                    if q:
                        scored = q
            is_center = (lambda m: center is not None and ((isinstance(m, list) and m == cseq) or
                                                           (calias is not None and m == calias)))
            if lock is not None and self.CENTER_HOLD and not is_center(scored[0][1]):
                # 中心へ向かう動きを続けている間は、本当の被弾がそれより遅い候補がなければ、中心へ向かう
                ce = next((e for e in scored if is_center(e[1])), None)
                if ce is not None and ce[0][0] >= scored[0][0][0]:
                    scored.remove(ce)
                    scored.insert(0, ce)
                    self.center_holds += 1
            _, plan, ev = scored[0]
            # フィーバー開始の停止が近いとき: 停止を除いて数えて被弾するなら、動きを替えるか、停止の前にボムを使う（FREEZE_LOOK）
            fz_bomb = False
            # オーブがあれば、箱が H フレーム以内に当たらないと見えるときも確かめる（FREEZE_ORB）
            if (self.FREEZE_LOOK and use_sim and s.regs is not None and ev[6] > self.DANGER_BOMB
                    and (ev[0] <= self.H or (self.FREEZE_ORB and self.orb_near_fever(s)))
                    and not (s.ram[0xBB42] | s.ram[0xBB43])):
                plan, ev, fz_bomb = self.freeze_check(s, scored, plan, ev)
            if is_center(plan):
                if lock is None and self.CENTER_HOLD and calias != STAY:
                    self.center_lock = (center[0], center[1], s.frame + self.CENTER_HOLD)
            if center is not None and is_center(plan) and calias != STAY:
                self.death_center_n += 1
                if not self.death_center_on:
                    print(f"[center] f{s.frame}: head for the reaper's turning-circle center ({center[0]:#06x},{center[1]:#06x})",
                          file=sys.stderr, flush=True)
                self.death_center_on = True
            else:
                self.death_center_on = False
            if self.ATT_LOG and self.goal is not None and self.goal[2] == "lure":
                wk = next((k for k, m, _ in scored if m == want), None)
                print(f"[lure] f{s.frame} me {s.x:04x},{s.y:04x} goal {self.goal[0]:04x},{self.goal[1]:04x} want {want} chose "
                      f"{plan if not isinstance(plan, list) else plan[:2]} best {scored[0][0][:9]} want_key {wk[:9] if wk else None}",
                      file=sys.stderr)
            self.plan_seq = list(plan) if isinstance(plan, (list, tuple)) else [plan] * self.H
            self.last_first_hit = ev[0]
            self.last_gap, self.last_real = ev[1], ev[6]
            self.plan_age = 0
            if self.frozen:
                self.freeze_planned = True
            # ボム: どの候補でも DANGER_BOMB フレーム以内に本当に体力が減るときだけ使う（ボムは避けられない被弾のために残す）。
            # --rom がないときは箱の判定（余裕を持たせた判定）で決める
            danger = ev[6] if (use_sim and self.BOMB_REAL) else ev[0]
            if (danger <= self.DANGER_BOMB or fz_bomb) and s.bombs > 0 and not s.bomb_lock and not s.bombing:
                bits |= BOMB
                if fz_bomb:
                    self.stats["freeze_bomb"] = self.stats.get("freeze_bomb", 0) + 1
        # 選んだ動きの並びを、ゲームの処理が進んだ回数だけ進める（このフレームに選び直したなら、その最初から）
        n_pop = 1 if self.plan_age == 0 else ticks
        for _ in range(n_pop):
            if self.plan_seq:
                self.plan = self.plan_seq.pop(0)
            self.plan_age += 1
        self.fire_on = self.fire_ok(s)
        fire = self.fire_at(1) if self.fire_on else 0
        if self.fire_override(s) is not None:
            if self.goal[2] == "clear":
                # 片付けている間: 撃つ相手に当たると分かるときだけ押して放す（自機より上に送られた攻撃があるときの決め方は fire_override）
                fire = self.clear_fire(s)
            else:
                # 待機位置で撃たない
                fire = 0
            self.fire_on = False              # 次のフレームの見込みの入力（next_hint）には A を入れない
        bits |= self.plan | fire
        if self.HURT_LOG:
            near = sorted(s.objects, key=lambda o: max(abs(o.x - s.x), abs(o.y - s.y)))[:4]
            g = self.goal
            self.hist.append(f"f{s.frame} me {s.x:04x},{s.y:04x} bits {bits:02x} first_hit {self.last_first_hit} "
                             f"goal {'-' if g is None else f'{g[2]}@{g[0]:04x},{g[1]:04x}'} | " +
                             " ".join(f"k{o.kind}@{o.x:04x},{o.y:04x}({o.dx:+d},{o.dy:+d})hp{o.hp}" for o in near))
            del self.hist[:-40]
        # 送られた攻撃: 初めて見たときに、自機の高さを横切る X が、端から 30 ドット以内か（誘導の効果の集計）
        for o in s.objects:
            if o.kind in self.ATTACK_KINDS and o.slot not in self.seen_attacks and o.dy < 0:
                self.seen_attacks.add(o.slot)
                cx = o.x + o.dx * (o.y - s.y) // max(1, -o.dy)
                st_ = self.stats
                st_["att_seen"] = st_.get("att_seen", 0) + 1
                st_["att_edge"] = st_.get("att_edge", 0) + (min(cx - FIELD_X[0], FIELD_X[1] - cx) < 30 * DOT)
                if self.goal is not None and self.goal[2] == "lure":
                    st_["att_lure"] = st_.get("att_lure", 0) + 1
        if self.ATT_LOG:
            for o in s.objects:
                if o.kind in self.ATTACK_KINDS:
                    g = self.goal[2] if self.goal else "-"
                    print(f"[att] f{s.frame} slot{o.slot} k{o.kind} {o.x:04x},{o.y:04x} d{o.dx:+d},{o.dy:+d} me {s.x:04x},{s.y:04x} {g}",
                          file=sys.stderr)
        live = {o.slot for o in s.objects if o.kind in self.ATTACK_KINDS}
        self.seen_attacks &= live
        if any(o.kind in self.ATTACK_KINDS and max(abs(o.x - s.x), abs(o.y - s.y)) < 16 * DOT for o in s.objects):
            self.stats["att_close"] = self.stats.get("att_close", 0) + 1
        if self.goal is not None and self.goal[2] in ("lure", "away"):
            self.stats[self.goal[2]] = self.stats.get(self.goal[2], 0) + 1
        if any(o.kind in (1, 2, 3) for o in s.objects):
            self.stats["zako_frames"] += 1
            self.stats["zako_still"] += (self.plan == STAY)
            self.stats["zako_fire"] += bool(fire)
        self.fire_timer += 1
        self.prev = (s.x, s.y, bits)
        return bits

    def quit_moves(self, s: State, key, k: int, deadline=None):
        """溜めるのをやめて撃ちながら動く場合の候補（よい順）。体力が減らない動きがなければ None（溜め続ける）。
        あれば、charge_fire を "quit" にする（CHARGE_QUIT）。まず 9 方向を押し続ける動き、なければ途中で向きを変える動きも調べる"""
        t0 = self.quit_t0
        self.charge_fire, self.quit_t0 = "quit", self.fire_timer
        out = []
        for plans, share in ((list(MOVES), 0), ([[a] * k + [b] * (self.H - k) for a in MOVES for b in MOVES if b != a], k)):
            if deadline is not None and time.perf_counter() >= deadline:
                break
            out += [(key(p, ev), p, ev) for p, ev in zip(plans, self.evaluate_plans(s, plans, share=share, deadline=deadline))
                    if ev is not None]
            if any(e[2][6] > self.H for e in out):
                out.sort(key=lambda x: x[0], reverse=True)
                self.quit_at = s.ticks if s.ticks is not None else s.frame
                self.charge_quits += 1
                gauge = 0 if s.ram is None else s.ram[0xD088] << 8 | s.ram[0xD089]
                print(f"[charge-quit] f{s.frame}: every move loses life within {self.H} frames while charging (gauge {gauge:#06x}): "
                      f"release and shoot instead", file=sys.stderr, flush=True)
                return out
        self.charge_fire, self.quit_t0 = "hold", t0
        return None

    def quitting(self, s: State) -> bool:
        """溜めるのをやめた後の QUIT_FRAMES フレームの間か"""
        if self.quit_at is None:
            return False
        if not 0 <= (s.ticks if s.ticks is not None else s.frame) - self.quit_at < self.QUIT_FRAMES:
            self.quit_at = None
        return self.quit_at is not None

    last_first_hit = H + 1
    fire_on = False

    def next_hint(self, bits=None) -> int:
        """次のフレームに押すと見込む入力（decide の後に呼ぶ）。選んだ動きの並びの次の動きと、撃つ・撃たないの周期の次の値。
        ボムは含めない。返事に付けて送り、次のフレームへの返事が遅れたときに Lua が使う"""
        move = self.plan_seq[0] if self.plan_seq else self.plan
        return move | (self.fire_at(1) if self.fire_on else 0)


class SimpleAgent:
    """前の版の例（8 フレーム先の位置で危険な物体から離れる）。Agent = SimpleAgent にすると使える"""
    def __init__(self):
        self.fire_timer = 0

    def decide(self, s: State) -> int:
        bits = 0

        # 例1: 8 フレーム先の位置で、24 ドット以内の危険な物体から離れる
        r = 24 * DOT
        ax = ay = 0
        harmful_slots = {o.slot for o in s.objects if o.harmful}
        danger: List[Tuple[int, int]] = []

        # (a) --rom 指定時: ゲームのロジックを丸ごと 8 フレーム進めた位置（何も押さないと仮定）。
        #     ザコの編隊・攻撃・ボスの弾・死神がすべてゲーム本来の処理で動き、これから出る弾や編隊も入る。
        field_pred = predict_field(s, 8)
        if field_pred:
            for slot, kind, fx, fy, hp in field_pred[-1]:
                if slot in harmful_slots or kind in (1, 2, 5, 9, 10, 11, 12, 20, 22, 23):
                    danger.append((fx, fy))
        else:
            # (b) 先読みが使えないとき: 死神は predict_deaths() で動きを再現、ほかは今の移動量のまま進める
            death_pred = predict_deaths(s, 8) if s.deaths else []
            death_iter = iter(death_pred)
            for o in s.objects:
                if o.kind == 5:
                    pred = next(death_iter, [])   # s.deaths と同じ順番で並んでいる
                    if o.harmful and pred:        # 8 フレーム以内に外へ出て消える場合は除く
                        danger.append((pred[-1][0], pred[-1][1]))
                elif o.harmful:
                    danger.append((o.x + o.dx * 8, o.y + o.dy * 8))

        for fx, fy in danger:
            ddx, ddy = s.x - fx, s.y - fy
            if abs(ddx) < r and abs(ddy) < r:
                ax += 1 if ddx >= 0 else -1
                ay += 1 if ddy >= 0 else -1
        if ax or ay:
            if ax > 0: bits |= RIGHT
            if ax < 0: bits |= LEFT
            if ay > 0: bits |= UP
            if ay < 0: bits |= DOWN
        else:
            # 例2: 自分より上にいる一番近いザコの真下へ
            cands = [o for o in s.objects if o.kind in (1, 2) and o.y > s.y and o.hp > 0]
            if cands:
                t = min(cands, key=lambda o: abs(o.x - s.x))
                if t.x > s.x + 2 * DOT:
                    bits |= RIGHT
                elif t.x < s.x - 2 * DOT:
                    bits |= LEFT

        # 例3: 押して離す形でショット（押しっぱなしは溜め撃ち）
        self.fire_timer += 1
        if self.fire_timer % 6 < 3:
            bits |= FIRE
        return bits


# ---------------------------------------------------------------------------
# 通信
# ---------------------------------------------------------------------------
SEQ_PREDICT = True
SEQ_LAST = {0: None, 1: None}


def seq_update(seq, ram: bytes, frame: int):
    """出た編隊を記録し、次の編隊と向きの候補を表示する（tss_formation_seq.py）。"""
    from tss_formation_seq import fmt_pred, BUBBLE_KINDS, SIDE_BASE, O_FEVER_T
    n0 = len(seq.spawns[0]) + len(seq.spawns[1])
    new = seq.update(ram, frame)
    if len(seq.spawns[0]) + len(seq.spawns[1]) < n0:
        SEQ_LAST[0] = SEQ_LAST[1] = None
        print("[seq] round start: formation history cleared", file=sys.stderr, flush=True)
    for side, sp in new:
        p = SEQ_LAST[side]
        key = 32 + (sp.script - 32) % BUBBLE_KINDS if sp.bubble else sp.script
        res = ""
        if p is not None:
            pr = dict(p["cands"]).get(key, 0.0)
            res = "  (predicted: " + ("sure hit" if pr >= 0.999 else ("in candidates %.0f%%" % (100 * pr) if pr > 0 else "MISS")) + ")"
        b = SIDE_BASE[side]
        fever = (ram[b + O_FEVER_T] | ram[b + O_FEVER_T + 1]) != 0
        nxt = seq.predict(side, fever)
        SEQ_LAST[side] = nxt
        fut = seq.forecast(side, 6)
        print(f"[seq] {side + 1}P #{len(seq.spawns[side])}: {sp}{res}\n"
              f"[seq]    next {side + 1}P: {fmt_pred(nxt)}" + (f"  later: {fut[1:]}" if fut else ""),
              file=sys.stderr, flush=True)


def attach_perfect(agent, perfect):
    """パーフェクトの手順（PerfectPlayer）に、先読みの道具をつなぐ（serve と、記録からの再現の試験で使う）"""
    if perfect is not None and hasattr(perfect, "evaluator"):
        # かわしてから手順に戻る（--dodge）: 手順の続きと、かわす動きの先読みに使う。
        # share・deadline は evaluate_plans と同じ（共通の始まりの共有と、時間の上限）
        perfect.evaluator = ((lambda st_, plans_, share=0, deadline=None:
                              agent.evaluate_plans(st_, plans_, fire=False, share=share, deadline=deadline))
                             if GAME_SIM is not None else None)
        perfect.plan_sim = GAME_SIM
        perfect.path_gap = path_min_gap       # 手順に戻る動きの先読みで、攻撃などとの箱のすき間を測る
        perfect.gap_kinds = DODGE_KINDS
        perfect.agent = agent
        perfect.death_arrival = death_arrival


class _Tee:
    """書いたものを、元の出力（コンソール）とファイルの両方へ書く"""

    def __init__(self, base, f):
        self.base, self.f = base, f

    def write(self, s):
        n = self.base.write(s)
        try:
            self.f.write(s)
            if s.endswith("\n"):
                self.f.flush()
        except Exception:
            pass
        return n

    def flush(self):
        self.base.flush()
        try:
            self.f.flush()
        except Exception:
            pass

    def rest(self):
        """MAME の接続を待つ間、ファイルを閉じておく（tss_record.TextLog）"""
        try:
            self.f.rest()
        except Exception:
            pass

    def __getattr__(self, k):
        return getattr(self.base, k)


def tee_console(directory):
    """コンソールに出すログ（標準出力・標準エラー出力）を、directory/agent_log_<日付>_<時刻>.txt にも書く（--record のとき。
    --no-log-file で止める）。コンソールを閉じた後でも、記録ファイル・start_survey と一緒にログを見られるように"""
    from tss_record import TextLog
    try:
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"agent_log_{time.strftime('%Y%m%d_%H%M%S')}.txt")
        f = TextLog(path)
    except OSError as e:
        print(f"[agent] cannot write the log file in {directory}: {e}", file=sys.stderr)
        return None
    sys.stdout = _Tee(sys.stdout, f)
    sys.stderr = _Tee(sys.stderr, f)
    print(f"[agent] writing the console log to {path} too", file=sys.stderr)
    return path


# 先回り（Ahead。--no-ahead で止める。2026-12-26）
AHEAD = False


def _ahead_fields():
    """先回りで作った局面と、届いた局面とで比べる RAM の場所: (始まりの番地の並び, それらを一度に取り出す struct)。比べないもの:
    画面の表示だけに使う欄（先読みでは表示の処理を飛ばすので、作った局面では古いまま。tss_fastsim.SKIP_DISPLAY）と、
    1P の自機・ショット・溜めゲージ（1P がこれから押すボタンは分からない。Ahead の説明）"""
    m = bytearray(RAM_SIZE)
    # 1P のフィールドの物体、2P 側のすべての物体、乱数・ゲーム内の時計・止まっている間の印など、両側の値、2P のボタン
    for a, b in ((0x0000, 0x2000), (0x3400, 0x6800), (0xB910, 0xBB70), (0xBB74, 0xBC00), (0xC000, 0xE000), (0xFD9C, 0xFD9D)):
        m[a:b] = b"\1" * (b - a)
    for o in (*range(0x0000, 0x2000, 0x100), *range(0x3400, 0x6800, 0x100)):
        for a, b in ((0x14, 0x18), (0x22, 0x26), (0x30, 0x36)):                             # 物体の表示の欄
            m[o + a:o + b] = bytes(b - a)
    for v in (0xC000, 0xD000):
        for a, b in ((0x15, 0x16), (0x22, 0x23), (0x25, 0x26), (0x2C, 0x30), (0x60, 0x74)):   # 体力・点数などの表示の欄
            m[v + a:v + b] = bytes(b - a)
    for a, b in ((0xC080, 0xC0A8), (0xC0C2, 0xC0C4)):                                       # 1P の溜めゲージ・ボタン
        m[a:b] = bytes(b - a)
    starts, fmt, a = [], ">", 0
    while a < RAM_SIZE:                         # 続いている所ごとに、比べる（s）か、とばす（x）
        b = m.find(1 - m[a], a)
        b = RAM_SIZE if b < 0 else b
        fmt += f"{b - a}{'s' if m[a] else 'x'}"
        if m[a]:
            starts.append(a)
        a = b
    return starts, struct.Struct(fmt)


class Ahead:
    """先回り: 返事を送ってから次の状態が届くまで（MAME が次のフレームを進める約 16 ミリ秒）、Python は待っているだけだった。
    その間に、返した入力で 1 フレーム先の局面を先読みで作り（make）、その局面で、いつもの判断（serve の think）を済ませておく。
    次の状態が届いたら、作った局面と同じかを確かめ（check）、同じなら、用意しておいた入力をすぐに返す。違えば、届いた状態で考え直す。
    考える局面は同じなので、選ぶ動きは変わらず、返事だけが早くなる。

    1P（相手）がこれから押すボタンは分からないので、今のボタンを押し続けるものとして進める。1P がボタンを変えたフレームでは、1P の自機・
    ショット・溜めゲージが 1 フレーム分だけ古いが、2P の盤面は同じなので、そのまま使う。ほかの値も違うとき（1P がボムを使った、
    乱数がずれた、返事が間に合わず別の入力で進んだなど）は使わない（2026-12-26 の記録 3 本の 56,247 局面のうち 52 回）"""

    STARTS, FIELDS = _ahead_fields()
    HOLD, HOLD_MAX = 4, 240       # 違っていたら、この回数の判断の間は先回りを休む。続けて違うたびに 2 倍にする
    GOOD = 60                     # この回数だけ続けて同じなら、休む回数を HOLD に戻す

    def __init__(self, sim):
        self.sim = sim
        self.st = None            # 作った局面（考え終えて、次の状態を待っている）
        self.val = ()             # その RAM のうち、届いた局面と比べる所（FIELDS）
        self.out = (0, None)      # その局面で選んだ入力と、その次のフレームの見込みの入力
        self.clock = None         # 考える前のエージェントの時計（違っていたら戻す）
        self.hold = self.row = self.good = 0
        self.hold_tick = None
        self.same = self.differ = self.late = self.errors = 0
        self.ms = self.ms_max = 0.0
        self.where = {}           # 違っていた番地の種類ごとの回数

    @staticmethod
    def _tick(ram) -> int:
        return ram[0xBB0A] << 8 | ram[0xBB0B]

    def _usable(self, ram, regs) -> bool:
        """対戦中（2P は人の操作の扱い、両方の体力が残っていて、2P は気絶中でない）で、ゲームが次のフレームを待っている局面か"""
        return (FRAME_WAIT_PC[0] <= regs[17] <= FRAME_WAIT_PC[1] and ram[0x5928] != 0 and ram[0x597A] == 1 and ram[0x2528] != 0
                and ram[0xD014] != 0 and ram[0xC014] != 0 and ram[0x5940] != STUN_STATE and self._tick(ram) < LOGIC_CAP - 1)

    def make(self, st: State, bits: int, side: int = 2) -> Optional[State]:
        """返事 bits で 1 フレーム進めた局面。先回りしないとき（対戦中でない、休んでいる間など）は None。side: 操作している側"""
        self.st = None
        ram, regs = st.ram, st.regs
        if ram is None or regs is None or not self._usable(ram, regs):
            return None
        if self.hold > 0:
            if self._tick(ram) != self.hold_tick:     # ゲームが止まっている間（練習メニューなど）は減らさない
                self.hold -= 1
                self.hold_tick = self._tick(ram)
            return None
        sim = self.sim
        por, sim.p2_or = sim.p2_or, 0                 # 返した入力をそのまま使う（溜め撃ちで A を足す仕組みは、返事に入っている）
        try:
            if side == 1:
                # 1P 側: 入れ替えた見え方のまま進めると、乱数を引く順番（ゲームは 1P から処理する）が変わるので、元の並びで進める
                raw = swap_ram(ram)
                n = len(sim.predict_run(raw, swap_regs(regs), 1, kinds=(), p2_input=raw[0xFD9C], p1_input=bits))
            else:
                n = len(sim.predict_run(ram, regs, 1, kinds=(), p2_input=bits, p1_input=ram[0xFD96]))
        finally:
            sim.p2_or = por
        r = tuple(sim.core.get_regs())
        m = bytes(sim.u.mem_read(0x100000, RAM_SIZE))
        if side == 1:
            r, m = swap_regs(r), swap_ram(m)
            sim.u.mem_write(0x100000, m)              # 下の hitbox は、先読みのメモリの物体を見る
        if n != 1 or not self._usable(m, r):
            return None
        ticks = None if st.ticks is None else st.ticks + ((self._tick(m) - self._tick(ram)) & 0xFFFF)
        self.val = self.FIELDS.unpack(m)
        self.st = state_from_ram(m, r, st.frame + 1, ticks, sim.hitbox, st)
        return self.st

    def check(self, st: State) -> str:
        """届いた状態が、作った局面と同じか: "same" / "differ" / "mid"（ゲームの処理の途中。前の入力のまま、もう少し待つ）"""
        ram, regs, nx = st.ram, st.regs, self.st
        if ram is not None and regs is not None and ram[0x5928] and not FRAME_WAIT_PC[0] <= regs[17] <= FRAME_WAIT_PC[1]:
            return "mid"
        self.st = None
        v = None if ram is None or regs is None or st.ticks != nx.ticks else self.FIELDS.unpack(ram)
        if v == self.val:
            self.same += 1
            self.good += 1
            if self.good >= self.GOOD:
                self.row = 0
            return "same"
        self.differ += 1
        self.row, self.good = self.row + 1, 0
        self.hold = min(self.HOLD << min(self.row - 1, 10), self.HOLD_MAX)
        k = "time"                                                   # 最初の違いの番地（記録用）
        for a, x, y in zip(self.STARTS, v or (), self.val):
            if x != y:
                a += next(i for i in range(len(x)) if x[i] != y[i])
                k = f"$10{a & 0xFF00:04X}+{a & 0xFF:02X}" if a < 0x6800 else f"$10{a:04X}"
                break
        self.where[k] = self.where.get(k, 0) + 1
        return "differ"

    def summary(self) -> str:
        n = self.same + self.differ
        w = ", ".join(f"{k} x{v}" for k, v in sorted(self.where.items(), key=lambda e: -e[1])[:8])
        return (f"ready when the state arrived {self.same}, differed from the look-ahead {self.differ}{f' ({w})' if w else ''}, "
                f"next state came first {self.late}, errors {self.errors}; thinking {self.ms / max(1, n):.2f} ms on average, "
                f"{self.ms_max:.1f} ms at most")


class SockConn:
    """MAME とのソケットの読み書き（tss_pipe.PipeConn と同じ使い方）。届いている分をまとめて受け取り、行・バイト数で取り出す。
    以前は makefile(buffering=0) の readline を使っていて、1 バイトごとに受信の呼び出しをしていた（1 フレームに約 1,200 回。2026-12-23）"""

    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()
        self.closed = False

    def _more(self) -> bool:
        b = self.sock.recv(0x20000)
        self.buf += b
        return bool(b)

    def readline(self) -> bytes:
        frm = 0
        while True:
            i = self.buf.find(b"\n", frm)
            if i >= 0:
                r = bytes(self.buf[:i + 1])
                del self.buf[:i + 1]
                return r
            frm = len(self.buf)
            if not self._more():
                r = bytes(self.buf)
                self.buf.clear()
                return r

    def read(self, n: int) -> bytes:
        while len(self.buf) < n:
            if not self._more():
                break
        r = bytes(self.buf[:n])
        del self.buf[:n]
        return r

    def write(self, b) -> int:
        self.sock.sendall(b)
        return len(b)

    def pending(self) -> bool:
        """次のデータがもう届いているか"""
        if self.buf:
            return True
        return bool(select.select([self.sock], [], [], 0)[0])

    def close(self):
        if not self.closed:
            self.closed = True
            self.sock.close()


def serve(host: str, port: int, log_path: Optional[str], record_dir: Optional[str] = None,
          record_rotate: int = 36000, pipe: Optional[str] = None):
    """MAME からの接続を待ち、毎フレームの状態に入力を返す。

    record_dir: 指定すると、届いた状態をすべて記録する（tss_record.py の形式。接続ごと・
                record_rotate フレームごとに新しいファイル）。
    返事は「A <bits> <frame> <next>」（next は次のフレームに押すと見込む入力。NEXT_HINT）。
    考えるのが遅れて次の状態がもう届いているときは、その状態では考えずに
    前の入力をすぐ返して追いつく（遅れた返事を MAME が 1 フレームずつ使って遅れが残るのを防ぐ）。
    """
    agent = Agent()
    perfect = PERFECT
    charge = CHARGE
    orbc = ORB_CHARGE
    bossc = BOSS_CHARGE
    bossc_err = 0
    revs = REVERSE_SHOT
    revs_err = 0
    blure = BOSS_LURE
    attach_perfect(agent, perfect)
    seq = None
    if SEQ_PREDICT:
        from tss_formation_seq import SeqTracker
        seq = SeqTracker()
        if perfect is not None:
            perfect.seq = seq             # 次の編隊の予測（手順の側から使えるように）
    log = open(log_path, "w") if log_path else None
    # 起動のときに読み込んだもの（手順の JSON など）を、ごみ集め（gc）の対象から外す（2026-12-23）: 数百万個の値を調べ直すたびに、
    # 200 ms 前後（12 フレームほど）返事が止まっていた。起動の後に作った値は、今までどおりごみ集めの対象になる
    gc.collect()
    gc.freeze()
    if pipe:
        # FBNeo（Windows 版）の Lua とは名前付きパイプでやり取りする（tss_p2_agent_fbneo.lua。中身の行の並びはソケットと同じ）
        from tss_pipe import PipeServer
        psrv = PipeServer(pipe)
        print(f"[agent] waiting on named pipes {psrv.path_up} / {psrv.path_down} (FBNeo)", file=sys.stderr)
    else:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            # 受け取る前のデータを置く場所を、状態 3 回分あまりに広げる（先回りで考えている間に次の状態が届いても、MAME の送る側を待たせない）
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 0x40000)
        except OSError:
            pass
        srv.bind((host, port))
        srv.listen(1)
        print(f"[agent] listening on {host}:{port}", file=sys.stderr)
    while True:
        # 接続を待つ間は、ログのファイルを閉じておく（開いたままアップロードすると、空のファイルになることがある。tss_record.TextLog）
        for o in (sys.stdout, sys.stderr, getattr(perfect, "survey", None)):
            if hasattr(o, "rest"):
                o.rest()
        if pipe:
            conn = f = psrv.accept()
            print("[agent] FBNeo connected (named pipes)", file=sys.stderr)
        else:
            conn, addr = srv.accept()
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            print(f"[agent] MAME connected from {addr}", file=sys.stderr)
            conn = f = SockConn(conn)
        buf: List[str] = []
        ram = None
        regs = None
        mode, p1_cpu = "agent", False
        side = 2                  # Lua が操作する側（M の行の 5 つ目）。1 なら RAM とレジスタの 1P と 2P を入れ替えて見る
        rec = None
        bits = 0
        skipped = decided = errors = bad = mid_skips = orbc_err = blure_err = 0
        last_lc = None
        still = last_bits = 0
        nodecide = False
        ahead = Ahead(GAME_SIM) if AHEAD else None

        def open_rec():
            from tss_record import RecordWriter, new_path
            path = new_path(record_dir)
            print(f"[agent] recording to {path}", file=sys.stderr)
            # 編隊が出たときの自機の位置の調べ（tss_start_survey）も、同じフォルダに書く
            sv = getattr(perfect, "survey", None)
            if sv is not None and sv.f is None:
                sv.open(os.path.join(record_dir, f"start_survey_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"))
            # side = 1 のときも、記録するのは入れ替えた見え方（2P 側の形）。入れ替えは 2 回で元に戻る（tss_side.swap_ram）
            return RecordWriter(path, {"mode": mode, "p1_cpu": p1_cpu, "start": time.strftime("%Y-%m-%d %H:%M:%S"),
                                       "agent": type(agent).__name__, "side": side})

        def think(st: State, early: bool = False):
            """1 フレームの見張り（編隊・被弾・送られた攻撃）と判断。2P の入力を bits に入れ、次のフレームに押すと見込む入力
            （返事に付ける。None なら bits と同じ）を返す。early: 先回り（Ahead）。返事を送った後に、先読みした次の局面で考えている"""
            nonlocal bits, skipped, decided, errors, mid_skips, orbc_err, blure_err, bossc_err, revs_err, still, last_lc, last_bits
            ram = st.ram
            if seq is not None and ram is not None:
                try:
                    seq_update(seq, ram, st.frame)
                except Exception:
                    pass
            try:
                # 被弾を数える（毎フレーム。手順の実行中かどうかは、このフレームを考える前の状態）
                agent.track_hurt(st, perfect is not None and getattr(perfect, "active", None) is not None)
            except Exception:
                pass
            try:
                agent.observe(st)             # 送られた攻撃の出現・飛び出し（手順の実行中も毎フレーム）
            except Exception:
                pass
            hint = None        # 次のフレームに押すと見込む入力（返事に付ける。None なら今の入力と同じ）
            if mode == "record":
                bits = 0
            elif nodecide:
                # 先読みはしない。練習（1P 側へ編隊を出す）など、2P を操作しない処理だけ動かす
                try:
                    if perfect is not None and type(perfect).__name__ == "Practice1P":
                        perfect.step(st)
                except Exception:
                    pass
                bits = 0
            elif STUN_MASH and ram is not None and ram[0x5940] == STUN_STATE:
                # 気絶中: ふだんの先読みはせず、下で連打だけする（気絶中は動けずボムも出せない）。
                # 手順の側は、編隊の始まりなどを見落とさないように毎フレーム呼ぶ（返す入力は使わない）
                try:
                    if perfect is not None:
                        perfect.step(st)
                    _survey_note(perfect, st, "stun", agent)
                except Exception:
                    pass
            elif (MID_LOGIC_SKIP and st.regs is not None and ram is not None and ram[0x5928]
                  and not (FRAME_WAIT_PC[0] <= st.regs[17] <= FRAME_WAIT_PC[1])):
                mid_skips += 1        # ゲームの処理の途中の局面: 考えずに前の入力のまま（MID_LOGIC_SKIP）
                if perfect is not None and hasattr(perfect, "latch_menu_c") and perfect.latch_menu_c(ram):
                    try:
                        pb = perfect.step(st)        # 練習メニューの C のフレーム: 考えないフレームでも、ここで編隊を出し直す
                        if pb is not None:
                            bits = pb
                    except Exception:
                        pass
            elif not early and conn.pending():
                skipped += 1          # 次の状態がもう届いている: 考えずに前の入力で追いつく
                if perfect is not None and hasattr(perfect, "latch_menu_c") and perfect.latch_menu_c(ram):
                    try:
                        pb = perfect.step(st)        # 練習メニューの C のフレーム: 考えないフレームでも、ここで編隊を出し直す
                        if pb is not None:
                            bits = pb
                    except Exception:
                        pass
            else:
                # 返ってきたリバースアタックをザコの爆風に誘い込み、ボスアタックを送れるなら、その動きにする（溜め撃ち・手順より先）
                lb = None
                if blure is not None:
                    try:
                        lb = blure.step(st, agent, perfect, charge, orbc)
                    except Exception:
                        blure._drop()
                        blure_err += 1
                        if blure_err == 1 or blure_err % 100 == 0:
                            import traceback
                            print(f"[boss-lure] ERROR at frame {st.frame} (#{blure_err}):\n{traceback.format_exc()}",
                                  file=sys.stderr, flush=True)
                # 考える処理で例外が出ても、止まらずに続ける（記録が途切れないように）。例外は 1 回目と 100 回ごとに表示する
                try:
                    if lb is None and charge is not None:
                        # 溜め撃ち: 溜め始める・放す時刻を決め、agent.charge_fire を決める（手順より先。溜めている間は手順を始めない）
                        try:
                            charge.update(st, agent, perfect)
                        except Exception:
                            agent.charge_fire = None
                            charge.errors += 1
                            if charge.errors == 1 or charge.errors % 100 == 0:
                                import traceback
                                print(f"[charge] ERROR at frame {st.frame} (#{charge.errors}):\n{traceback.format_exc()}",
                                      file=sys.stderr, flush=True)
                        if perfect is not None:
                            perfect.charge_hold = charge.busy()
                    if lb is None and orbc is not None:
                        # オーブの編隊: 溜め撃ち（段階 1）を溜めておき、オーブを起爆できる時刻に放す（ChargeEX の後、手順より先）
                        try:
                            orbc.update(st, agent, perfect, charge)
                        except Exception:
                            orbc.want = None
                            agent.charge_fire = None if charge is None or not charge.busy() else agent.charge_fire
                            orbc_err += 1
                            if orbc_err == 1 or orbc_err % 100 == 0:
                                import traceback
                                print(f"[orb-charge] ERROR at frame {st.frame} (#{orbc_err}):\n{traceback.format_exc()}",
                                      file=sys.stderr, flush=True)
                    if bossc is not None:
                        # 自分のボスの攻撃に合わせる溜め撃ち（ChargeEX・OrbCharge の後、手順より先）
                        try:
                            if perfect is not None and charge is None:
                                perfect.charge_hold = False
                            if lb is None:
                                bossc.update(st, agent, perfect, charge, orbc)
                            else:
                                bossc.interrupted()
                        except Exception:
                            bossc.interrupted()
                            bossc_err += 1
                            if bossc_err == 1 or bossc_err % 100 == 0:
                                import traceback
                                print(f"[boss-charge] ERROR at frame {st.frame} (#{bossc_err}):\n{traceback.format_exc()}",
                                      file=sys.stderr, flush=True)
                    if revs is not None:
                        # ティンカー＆リンカー: 溜め撃ちでリバースアタックを壊す（ほかの溜め撃ちの後、手順より先）
                        try:
                            if lb is None:
                                revs.update(st, agent, perfect, (charge is not None and charge.busy())
                                            or (orbc is not None and orbc.want is not None)
                                            or (bossc is not None and bossc.want is not None) or agent.charge_fire is not None)
                                revs.begin_plan(st)
                            else:
                                revs.interrupted()
                        except Exception:
                            revs.interrupted()
                            revs_err += 1
                            if revs_err == 1 or revs_err % 100 == 0:
                                import traceback
                                print(f"[reverse-shot] ERROR at frame {st.frame} (#{revs_err}):\n{traceback.format_exc()}",
                                      file=sys.stderr, flush=True)
                    if agent.quitting(st) and agent.charge_fire is None:
                        agent.charge_fire = "quit"      # 溜めるのをやめた直後: 溜め直さずに撃つ（CHARGE_QUIT）
                    try:
                        pb = perfect.step(st) if perfect is not None and lb is None else None
                    finally:
                        if revs is not None:
                            revs.end_plan(st)
                    # ゲームが止まっている（練習メニューを開いている間など。$10BB0A のゲームの処理の回数が増えない）ときは、
                    # 先読みをせずにすぐ返す（止まった局面の先読みは遅く、返事が遅れて MAME 側の送り待ちがあふれるのを防ぐ）
                    # Lua が数えた回数（st.ticks）が届いていれば、それで見る（999.98 秒の上限の後も、止まっているかが分かる）
                    lc = st.ticks if st.ticks is not None else (ram[0xBB0A:0xBB0C] if ram is not None else None)
                    # ゲーム内時間が上限（59999 = 999.98 秒）で止まった後は、ゲームが進んでいても増えないので、止まったとはみなさない
                    still = still + 1 if (lc is not None and lc == last_lc and lc != LOGIC_CAP_B) else 0
                    last_lc = lc
                    if lb is not None or pb is not None:
                        agent.resume = getattr(agent, "RESUME_NOW", False)      # ふだんの動きに戻ったら、すぐに動きを選び直す
                    if lb is not None:
                        bits = lb
                        hint = lb & ~FIRE
                        _survey_note(perfect, st, "boss-lure", agent)
                    elif pb is not None:
                        bits = pb
                        _survey_note(perfect, st, "plan" if getattr(perfect, "active", None) else "perfect", agent)
                        if NEXT_HINT and hasattr(perfect, "next_hint"):
                            hint = _next_hint(perfect, bits)
                        if orbc is not None:
                            # 手順の最後のショットの後は、A を押し続けて溜める（手順が撃つ番になったら放す）
                            bits = orbc.filter(bits, True)
                            if hint is not None and orbc.want is not None:
                                hint = (hint & ~FIRE) | (bits & FIRE)
                    elif still >= 3:              # 処理落ち（1〜2 フレーム）ではなく、止まっている（メニューを開いているなど）
                        bits = 0                  # 何も押さない（練習メニューは 2P のボタンでも動くので、押したままにしない）
                    else:
                        agent.goal = perfect.prep_goal(st) if hasattr(perfect, "prep_goal") else None
                        if ZAKO_CLEAR is not None:
                            cg = agent.clear_goal(st, perfect)   # 残ったザコを片付ける（次の編隊の待つ位置より先）
                            if cg is not None:
                                agent.goal = cg
                        if orbc is not None:
                            og = orbc.goal_for(st)      # 溜め撃ちでオーブを起爆できる位置（片付け・待つ位置より先）
                            if og is not None:
                                agent.goal = og
                        if revs is not None:
                            rg = revs.goal_for(st, agent.goal)      # 下端を越えるリバースアタックをねらえる位置
                            if rg is not None:
                                agent.goal = rg
                        g0 = agent.goal
                        n_quit = agent.charge_quits
                        bits = agent.decide(st)
                        if agent.charge_quits != n_quit:
                            for c in (charge, orbc, bossc, revs):     # 溜めるのをやめた（CHARGE_QUIT）: 溜め撃ちのしくみにも伝える
                                if c is not None:
                                    c.quit(st, agent.QUIT_FRAMES)
                        if getattr(perfect, "survey", None) is not None:
                            _survey_note(perfect, st, _survey_cat(agent, perfect, st, g0, bits), agent)
                        if NEXT_HINT and hasattr(agent, "next_hint"):
                            hint = _next_hint(agent, bits)
                        if agent.charge_fire in ("hold", "release"):
                            # 溜め撃ち: A は押し続ける・放す（ふだんの動きの撃つ・撃たないは使わない）
                            bits = (bits & ~FIRE) | agent.fire_at(1)
                            if hint is not None:
                                hint = (hint & ~FIRE) | (FIRE if agent.charge_fire == "hold" else 0)
                        if orbc is not None:
                            bits = orbc.filter(bits, False)   # 手順がこのフレームで終わった: 手順の間の押し続けを続ける
                            if hint is not None and orbc.want is not None:
                                hint = (hint & ~FIRE) | (bits & FIRE)
                    if bossc is not None:
                        bits = bossc.filter(bits, pb is not None)
                        if hint is not None and bossc.want is not None:
                            hint = (hint & ~FIRE) | (bits & FIRE)
                    if revs is not None:
                        b0 = bits
                        bits = revs.filter(st, bits, pb is not None)
                        if bossc is not None:
                            bossc.last_fire = bool(bits & FIRE)
                        if hint is not None and (revs.want is not None or bits != b0):
                            hint = (hint & ~FIRE) | (bits & FIRE)
                    last_bits = bits
                except Exception:
                    errors += 1
                    if errors == 1 or errors % 100 == 0:
                        import traceback
                        print(f"[agent] ERROR at frame {st.frame} (#{errors}, continuing):\n{traceback.format_exc()}",
                              file=sys.stderr, flush=True)
                    bits = 0
                decided += 1
            if (STUN_MASH and mode != "record" and not nodecide and ram is not None
                    and ram[0x5940] == STUN_STATE):
                # 気絶中は連打だけ（遅れて考えなかったフレームも、押す・離すが交互になるように）
                bits = STUN_PATTERN[0] if last_bits != STUN_PATTERN[0] else STUN_PATTERN[1]
                last_bits = bits
                hint = STUN_PATTERN[1] if bits == STUN_PATTERN[0] else STUN_PATTERN[0]
            return hint

        try:
            while True:
                raw = f.readline()
                if not raw:
                    break
                line = raw.decode("ascii", "replace").strip()
                if not line:
                    continue
                if line.startswith("M "):
                    p = line.split()
                    mode = p[1]
                    p1_cpu = len(p) > 2 and p[2] == "1"
                    lua_demo = len(p) > 3 and p[3] == "1"
                    side = 1 if len(p) > 4 and p[4] == "1" else 2
                    print(f"[agent] mode={mode} p1_cpu={p1_cpu} perfect_demo(lua)={lua_demo} side={side}P", file=sys.stderr)
                    if side == 1 and perfect is not None and perfect.demo:
                        print("[agent] WARNING: --perfect-demo / --perfect-menu / --practice-1p は 2P 側だけで使えます"
                              "（1P 側では編隊を出す書き込みが合いません）", file=sys.stderr)
                    if perfect is not None and perfect.demo and not lua_demo:
                        print("[agent] WARNING: --perfect-demo / --perfect-menu / --practice-1p なのに Lua の CONFIG.perfect_demo が false です。"
                              "編隊を出す書き込みが行われません", file=sys.stderr)
                    if rec:
                        rec.close(); rec = None
                elif line == "X":
                    nodecide = True           # 2P を AI が操作していない: 考えずに記録だけする（Lua は返事を待たない）
                elif line.startswith("S"):
                    buf = [line]
                    ram = None
                    regs = None
                elif line.startswith("R "):
                    try:
                        n = int(line.split()[1])
                    except ValueError:
                        bad += 1
                        continue
                    ram = f.read(n)
                    while len(ram) < n:
                        more = f.read(n - len(ram))
                        if not more:
                            break
                        ram += more
                    if side == 1 and len(ram) == 0x10000:
                        ram = swap_ram(ram)       # 1P 側: 1P と 2P を入れ替えた見え方にする（エージェントは 2P のつもりで動く）
                elif line.startswith("C "):
                    try:
                        regs = tuple(int(v) for v in line.split()[1:19])
                        if side == 1:
                            regs = swap_regs(regs)
                    except ValueError:
                        regs = None
                elif line == "E":
                    if not buf:
                        continue
                    agent.frame_t0 = time.perf_counter()
                    # 届いたデータが途中で欠けていた（MAME 側で取りこぼした）ときは、その状態を捨てて次の「S」から読み直す
                    try:
                        st = parse_state(buf)
                    except Exception:
                        bad += 1
                        if bad == 1 or bad % 100 == 0:
                            print(f"[agent] WARNING: broken state message (#{bad}), skipped", file=sys.stderr, flush=True)
                        buf = []
                        if pipe:
                            f.write(b"A 0\n")         # FBNeo の Lua は返事を待っているので、フレームの番号なしの A を返す
                        continue
                    if ram is not None and len(ram) != 0x10000:
                        ram = None
                    st.ram = ram
                    st.regs = regs if ram is not None and regs is not None and len(regs) == 18 else None
                    got = None
                    if ahead is not None and ahead.st is not None:
                        if mode == "agent" and not nodecide:
                            got = ahead.check(st)
                        else:
                            ahead.st = None
                    if got == "mid":              # ゲームの処理の途中の局面: 前の入力のまま。用意した判断は、処理が終わった局面で使う
                        mid_skips += 1
                        hint = None
                    elif got == "same":
                        bits, hint = ahead.out
                        ph = agent.prev_hurt_state
                        if ph is not None:        # 作った局面のフレームの番号は、処理の途中の局面の分だけ少ない
                            agent.prev_hurt_state = (ph[0], st.frame) + ph[2:]
                    else:
                        if got == "differ":       # 届いた状態で考え直す
                            agent.logic_t, agent.logic_prev = ahead.clock
                            last_bits = bits
                            decided -= 1
                            if blure is not None:
                                blure.redo()
                        hint = think(st)
                    if perfect is not None:
                        for addr, data in perfect.pop_writes():
                            for i, v in enumerate(data):
                                a = addr + i if side == 2 else swap_addr(addr + i)
                                f.write(b"W %d %d\n" % (a, v))
                    if not nodecide or pipe:
                        # FBNeo の Lua は読むのを待たずに戻れないので、X の状態にも A の行を返す（Lua は A の行まで読んで入力は使わない）。
                        # 3 つ目の数は次のフレームに押すと見込む入力（NEXT_HINT）。MAME の Lua は、次のフレームへの返事が py_timeout
                        # までに来なかったとき、前の入力の代わりにこれを使う（古い版の Lua は 3 つ目の数を読まない）
                        f.write(b"A %d %d %d\n" % (bits, st.frame, bits if hint is None else hint))
                    idle = not nodecide and mode == "agent"
                    nodecide = False
                    if record_dir:
                        if rec is None:
                            rec = open_rec()
                        rec.write(st.frame, bits, st.regs, st.ram, st.ticks)
                        if rec.frames >= record_rotate:
                            rec.close(); rec = open_rec()
                    seen = st                     # エージェントが最後に考えた局面
                    if ahead is not None and ahead.st is not None:
                        seen = ahead.st           # 処理の途中の局面だった: 用意した判断が残っている
                    elif ahead is not None and idle and not conn.pending():
                        # 先回り: 次の状態が届くまでの空き時間に、次の局面を作って、判断まで済ませておく
                        sent, t0 = bits, time.perf_counter()
                        try:
                            nx = ahead.make(st, bits, side)
                        except Exception:
                            nx = ahead.st = None
                            ahead.errors += 1
                            if ahead.errors == 1 or ahead.errors % 100 == 0:
                                import traceback
                                print(f"[ahead] ERROR at frame {st.frame} (#{ahead.errors}):\n{traceback.format_exc()}",
                                      file=sys.stderr, flush=True)
                        if nx is not None:
                            ahead.clock = agent.logic_t, agent.logic_prev
                            agent.frame_t0 = t0
                            hint = think(nx, True)
                            ahead.out = bits, hint
                            bits, seen = sent, nx
                            t = 1000 * (time.perf_counter() - t0)
                            ahead.ms, ahead.ms_max = ahead.ms + t, max(ahead.ms_max, t)
                            ahead.late += conn.pending()
                    if (Agent.ENGULF_COUNT and GAME_SIM is not None and mode != "record"
                            and not conn.pending()):
                        try:
                            agent.engulf_judge(seen, GAME_SIM)    # 返事の後の空き時間に（数えるだけ）
                        except Exception:
                            pass
                    if log and st.frame % 60 == 0:
                        log.write(f"f={st.frame} x={st.x:04x} y={st.y:04x} gauge={st.gauge:04x}/{st.gauge_max:04x} "
                                  f"charging={int(st.charging)} bombs={st.bombs} bombing={int(st.bombing)} "
                                  f"boss={'-' if not st.boss else f'{st.boss.x:04x},{st.boss.y:04x},hp{st.boss.hp}'} deaths={len(st.deaths)} objs={len(st.objects)} bits={bits} "
                                  f"decided={decided} skipped={skipped} mid_logic={mid_skips}\n")
                        log.flush()
                    buf = []
                else:
                    buf.append(line)
        except (ConnectionResetError, BrokenPipeError):
            pass
        except Exception:
            import traceback
            print(f"[agent] ERROR (connection loop):\n{traceback.format_exc()}", file=sys.stderr, flush=True)
        if rec:
            rec.close()
        agent.end_hurt_round()                # 途中で切れたラウンドの被弾も出す
        print(f"[agent] normal play: {agent.stats}", file=sys.stderr)
        if ahead is not None:
            print(f"[agent] think ahead: {ahead.summary()}", file=sys.stderr)
        if getattr(GAME_SIM, "pool", None) is not None:
            print(f"[agent] shared evaluation: {GAME_SIM.pool.summary()}", file=sys.stderr)
        if charge is not None:
            print(f"[agent] charge attacks: {charge.summary()}", file=sys.stderr)
        if orbc is not None:
            print(f"[agent] orb charge: {orbc.summary()}", file=sys.stderr)
        if bossc is not None:
            print(f"[agent] boss charge: {bossc.summary()}", file=sys.stderr)
        if revs is not None:
            print(f"[agent] reverse shot: {revs.summary()}", file=sys.stderr)
        if blure is not None:
            print(f"[agent] boss lure: {blure.summary()}", file=sys.stderr)
        if perfect is not None and hasattr(perfect, "aim_stats"):
            print(f"[agent] aim shift: {perfect.aim_stats}, move recheck: {getattr(perfect, 'move_stats', {})}", file=sys.stderr)
            if getattr(perfect, "aim_pre_stats", None):
                print(f"[agent] aim prefilter: {perfect.aim_pre_stats}", file=sys.stderr)
            print(f"[agent] dodges: {perfect.dodge_stats}, return check: {getattr(perfect, 'return_stats', {})}",
                  file=sys.stderr)
            if getattr(perfect, "det_stats", None) is not None:
                print(f"[agent] detonation check: gave up {perfect.det_stats['aborted']} plans", file=sys.stderr)
                print(f"[agent] plan check after dodges: checked {perfect.det_stats['collapse_checked']}, "
                      f"delayed the shots {perfect.det_stats['collapse_delayed']}, gave up {perfect.det_stats['collapsed']}", file=sys.stderr)
            if getattr(perfect, "os_stats", None) is not None:
                o_ = perfect.os_stats
                print(f"[agent] one-shot check: checked {o_['checked']}, kept the plan {o_['kept']}, switched {o_['switched']}; "
                      f"fever chain bridge: checked {o_['bridge_checked']}, bridged {o_['bridged']}, spawn shots {o_['spawned']}; "
                      f"spawn shot into the next formation: checked {o_['next_checked']}, used {o_['next_spawned']} "
                      f"({o_['sims']} look-aheads)",
                      file=sys.stderr)
            print(f"[agent] boss check before plans: checked {getattr(perfect, 'boss_checks', 0)}, "
                  f"did not start {getattr(perfect, 'boss_skips', 0)}", file=sys.stderr)
            print(f"[agent] reaper check before plans: checked {perfect.death_checks}, did not start {perfect.death_skips}; "
                  f"gave up during plans {getattr(perfect, 'death_aborts', 0)}", file=sys.stderr)
            print(f"[agent] plans chosen by the player's side: {getattr(perfect, 'side_picks', 0)} "
                  f"(right after contact: {getattr(perfect, 'slow_picks', 0)})", file=sys.stderr)
        print(f"[agent] MAME disconnected (decided {decided}, skipped {skipped}, mid-logic {mid_skips}, errors {errors}, broken {bad}, boss-rush frames {agent.boss_frames}, bosses destroyed {agent.boss_kills} / left {agent.boss_escapes}, reaper-center moves {agent.death_center_n}, center holds {agent.center_holds}, emergencies {agent.emergencies}, charge quits {agent.charge_quits}, budget cuts {agent.budget_cuts} / emergency skips {agent.budget_skips})", file=sys.stderr)
        if ZAKO_CLEAR is not None:
            zs_ = ZAKO_CLEAR.zp.stats
            print(f"[agent] zako clearing: {agent.clear_stats['episodes']} times, {agent.clear_stats['frames']} frames, "
                  f"{agent.clear_stats['shots']} shots, aimed at the orb {agent.clear_stats['orb_aims']} times; path table: {zs_['matched']} of {zs_['seen']} zako matched, "
                  f"{zs_['lost']} lost the match", file=sys.stderr)
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--pipe", nargs="?", const="tss_agent", default=None, metavar="NAME",
                    help="FBNeo（Windows 版）用: ソケットの代わりに名前付きパイプ \\\\.\\pipe\\NAME_up / NAME_down で待つ"
                         "（既定の NAME = tss_agent。Lua は tss_p2_agent_fbneo.lua）")
    ap.add_argument("--log", default=None)
    ap.add_argument("--rom", default=None, help="twinspri.zip（先読みに使う）")
    ap.add_argument("--bios", default=None, help="neogeo.zip（任意。乱数と sin の表を読む）")
    ap.add_argument("--sim", choices=("auto", "fast", "unicorn"), default="auto",
                    help="先読みのシミュレーター。fast = C の拡張モジュール（python3 setup_fastsim.py build_ext --inplace で作る）、"
                         "unicorn = tss_sim.py、auto = fast がビルドされていればそれ（既定）")
    ap.add_argument("--lure-after-trigger", action="store_true",
                    help="起爆の後に、送られてくる攻撃の狙いを画面の端へそらす位置（左下、だめなら右上）へ動く。"
                         "先読みで、撃たずにその位置へ動いてもパーフェクトのままで被弾もしないと分かれば動く。"
                         "既定では動かない")
    ap.add_argument("--no-lure-after-trigger", action="store_true",
                    help="起爆の後に端へ動かない（今は既定。以前のコマンドラインのために残してある。--lure-after-trigger より優先）")
    ap.add_argument("--lure-fixed", action="store_true",
                    help="--lure-after-trigger のとき、起爆の後に端へ動く位置を、次の編隊の待つ位置との兼ね合いで選ばず、いつも左下 → 右上の順に確かめる")
    ap.add_argument("--no-continue-margin", action="store_true",
                    help="手順の途中で危ない物体が近いとき、先読みで体力が減らなければ手順を続ける（以前の動き）。"
                         "既定では、当たり判定の箱のすき間が 3 ドット以下になる（ぎりぎりかすめる）ときも続けない")
    ap.add_argument("--continue-gap", type=float, default=1.0,
                    help="手順の途中で危ない物体が近いとき、手順を続けるのに必要な当たり判定の箱のすき間（ドット。既定 1）。"
                         "これ以下になるなら続けない（--no-continue-margin なら使わない）")
    ap.add_argument("--workers", type=int, default=0,
                    help="動きの候補の評価を分担するプロセスの数（エージェント自身を含む。0 か 1 = 分担しない）。結果は同じで、"
                         "評価にかかる時間が 2 で約 1/1.6、3 で約 1/2.1 になる。MAME も CPU を使うので、CPU のコア数 - 1 まで。"
                         "4 より大きくしても、ほとんど変わらない（tss_score_pool.py）")
    ap.add_argument("--record", default=None, metavar="DIR", help="届いた状態をすべて DIR に記録する（tss_record.py）")
    ap.add_argument("--no-log-file", action="store_true",
                    help="--record のとき、コンソールに出すログ（標準出力・標準エラー出力）を DIR/agent_log_<日付>_<時刻>.txt にも"
                         "書くのをやめる")
    ap.add_argument("--value", default=None, metavar="FILE",
                    help="学習済みの局面の評価（tss_learn.py train で作る .npz）。先読みの最後の局面の良さを測るのに使う（--rom が必要）")
    ap.add_argument("--rotate", type=int, default=36000, help="記録のファイルを何フレームごとに分けるか（既定 36000 = 10 分）")
    ap.add_argument("--perfect", default="auto", metavar="FILE",
                    help="編隊のパーフェクトの手順（tss_perfect_lib.json）。既定 auto = このファイルと同じフォルダの "
                         "perfect/tss_perfect_lib.json があれば使う。none で使わない")
    ap.add_argument("--perfect-demo", action="store_true",
                    help="デモ: 手順のある編隊を順番に 2P 側へ出して手順を実行する（Lua の CONFIG.perfect_demo = true も必要）")
    ap.add_argument("--perfect-keys", default=None,
                    help="デモで出す編隊（例 \"0/0,3/1,27/0\"）。省略すると手順のある全部を順番に")
    ap.add_argument("--perfect-style", choices=("early", "standard"), default=None,
                    help="編隊に手順が複数あるとき、early: 上級者向け（早く起爆する・やや危険）を先に、standard: 後回しに"
                         "（省略時はライブラリの並び）")
    ap.add_argument("--perfect-even", action="store_true",
                    help="デモ: 編隊を体力がそろう編隊（$x512 = 1。泡ザコが出ず、組の全員の体力がそろう）として出す")
    ap.add_argument("--perfect-demo-side", default=None, metavar="SIDE[:DOTS[:Y]]",
                    help="デモ: 自機を正中線のその側（same: 編隊の向きと同じ側、opp: 反対側）の DOTS ドット（既定 20）、"
                         "Y（既定 0x7200）に置いて編隊を出す。手順は実際の対戦と同じく、主な手順と自機の側による選び直しで決める")
    ap.add_argument("--perfect-demo-slow", nargs="?", const=299, type=lambda v: int(v, 0), default=None, metavar="TIMER",
                    help='デモ: 自機を接触直後（移動とショットが遅い間。+$78 = 1）にして編隊を出す。TIMER はタイマー +$76 の残り（既定 299）')
    ap.add_argument("--no-wait-pos", action="store_true",
                    help='手順ごとの待つ位置（ライブラリの "waits"。tss_plan_faster.py waits）を使わず、いつも手順の待つ位置で待つ（PerfectPlayer.WAIT_SELECT）')
    ap.add_argument("--no-path-ctl", action="store_true",
                    help='当たるフレーム基準の操作（"waits" の "path"。tss_perfect.PathController）を使わず、手順のとおりに動く（PerfectPlayer.PATH_SELECT）')
    ap.add_argument("--no-slow-pick", action="store_true",
                    help='接触直後に編隊が出ても、接触直後の成功数（chars_side_slow）で手順を選び直さない（PerfectPlayer.SLOW_SELECT。ふつうの成功数で選ぶ）')
    ap.add_argument("--no-side-pick", action="store_true",
                    help="編隊が出たときの自機の側に合わせて手順を選び直さない（PerfectPlayer.SIDE_SELECT。主な手順だけを使う）")
    ap.add_argument("--perfect-fever", action="store_true",
                    help="デモ: 編隊をフィーバー中（$x251 = 1、タイマー $x252 = $300）に出す（泡の印のザコが普通のザコになる）")
    ap.add_argument("--perfect-menu", action="store_true",
                    help="練習 MOD の練習メニュー（C+D）で ZAKO を BLOK にし、編隊の番号・速さ・向きを選んで C を押すと、"
                         "その編隊を 2P 側へ出して手順を実演する（Lua の CONFIG.perfect_demo = true も必要）")
    ap.add_argument("--practice-1p", action="store_true",
                    help="練習: --perfect-keys の編隊を 1P 側へ順に出す（人が 1P で練習する。--record で記録し、"
                         "tss_human_ref.py で手順にする。Lua の CONFIG.perfect_demo = true も必要）")
    ap.add_argument("--plan-lead", type=int, default=1,
                    help="手順の入力を何フレーム先の分で返すか（tss_perfect_play.plan_bits）。既定 1: シミュレーターで手順を確かめたときと"
                         "同じ時刻に入力が効く。0 で 2026-12-04 までの動き（手順が 1 フレーム以上遅れて、速いキャラクターほど外れやすい）")
    ap.add_argument("--no-seq", action="store_true",
                    help="出た編隊の記録から次の編隊を予測する処理（tss_formation_seq.py）を止める"
                         "（デモ・練習メニュー・練習 1P では、編隊を書き込んで出すので自動で止める）")
    ap.add_argument("--no-lure", action="store_true",
                    help="送られた攻撃（放物線で飛ぶもの）が飛び出すときに端へ寄って、落ちる位置を端へそらす動きを止める")
    ap.add_argument("--engulf-count", action="store_true",
                    help="こちらが送ったノーマルアタックが相手の連爆に巻き込まれるかを先読みで判定し、当たったかを数える"
                         "（数えるだけ。動きは変わらない。返事を送った後の空き時間に、1 フレームに 1 回だけ先読みする）")
    ap.add_argument("--no-fire-match", action="store_true",
                    help="先読みの候補の A を、ふだんの撃ち方のままにする（片付け中・待機位置で実際の A を上書きしても、先読みは撃つものとする。"
                         "2026-12-18 より前の動き）")
    ap.add_argument("--no-freeze-look", action="store_true",
                    help="フィーバー開始の停止を見込まない（停止の直後の被弾が先読みに見えなくても、動きを替えず、停止の前にボムを使わない。"
                         "2026-12-18 より前の動き）")
    ap.add_argument("--no-attack-queue", action="store_true",
                    help="相手の連爆から送られる攻撃の待ち行列（出る前の攻撃）を見ない。見る場合は、その飛び出す時刻も、"
                         "端へ寄り始める判断に入れる")
    ap.add_argument("--no-chase", action="store_true",
                    help="手順を実行していないとき、残った編隊ザコを追いかけて撃つ動きを止める（前の版: 上にいるザコの真下へ寄るだけ）")
    ap.add_argument("--no-zako-clear", action="store_true",
                    help="パーフェクトを逃したとき・編隊が欠けているときなどに、ザコの組の経路の表（perfect/tss_zako_paths.json.gz）で"
                         "残ったザコの先の位置を引き、撃てる位置へ動いて撃って片付ける（次の編隊を早く出す）処理を止める")
    ap.add_argument("--no-orb-first", action="store_true",
                    help="片付けで、連爆でオーブも倒れる相手を先に選ぶのをやめる（前の版: 編隊が終わる見込みを 60 フレーム早く見るだけ）")
    ap.add_argument("--prep", dest="prep", action="store_true", default=True,
                    help="次の編隊の手順の待機位置（手順の始まりの自機の位置）へ先に動く（tss_formation_seq の予測を使う）。既定で有効。"
                         "2026-12-02 の MAME の試験（相手は CPU、3 回ずつ）: 手順の始まりの待機位置からの距離が中央値 48 → 21 ドット、"
                         "パーフェクトが 10 分あたり 72.6 → 77.7、被弾は 1.4 → 1.4（ずれる動き・星コインを取りに行く動きの安全の確かめを入れた後）")
    ap.add_argument("--no-prep", dest="prep", action="store_false",
                    help="次の編隊の待機位置へ先に動かない（以前の既定）")
    ap.add_argument("--prep-hold-fire", action="store_true",
                    help="待機位置に着いたら（自分のフィールドにザコがいなければ）撃つのをやめる")
    ap.add_argument("--no-bubble12", action="store_true",
                    help="編隊 12 で、赤の泡が残ったらパーフェクトをあきらめる確認をしない")
    ap.add_argument("--no-det-deadline", action="store_true",
                    help="手順の起爆の予定（ライブラリの det_at）を過ぎても起爆していなければ手順をやめる処理を止める（DET_DEADLINE）")
    ap.add_argument("--no-det-fever", action="store_true",
                    help="フィーバー中の編隊では、起爆の締め切り（DET_DEADLINE）を使わない（DET_FEVER）")
    ap.add_argument("--no-one-shot", action="store_true",
                    help="手順の起爆の前に、残っていた連鎖・爆風が編隊を丸ごと倒しそうなとき、ザコを 1 匹だけ撃つ処理（1 匹撃ち。ONE_SHOT）を止める")
    ap.add_argument("--no-fever-bridge", action="store_true",
                    help="フィーバー中、2P の連爆が続いている間に編隊のザコを 1 匹撃ち足して連爆をつなぐ処理（FEVER_BRIDGE）を止める")
    ap.add_argument("--no-fever-spawn", action="store_true",
                    help="フィーバー中、連爆つなぎの候補がないとき、パーフェクトをあきらめて組の出口から出てきたザコを撃ち、連爆を伸ばす処理"
                         "（FEVER_SPAWN）を止める")
    ap.add_argument("--safe-spot", action="store_true",
                    help="安全な位置へ移る動き（SAFE_SPOT）を有効にする（既定では無効）。すぐに当たる攻撃がないとき、今の動きを続けると攻撃に近づくなら、近くのより安全な位置へ移る")
    ap.add_argument("--no-death-run", action="store_true",
                    help="パーフェクトの手順の実行中に、死神がまもなく届くと予測しても手順をやめない")
    ap.add_argument("--no-death-check", action="store_true",
                    help="パーフェクトの手順を始める前に、死神が手順の途中で届くかを確かめるのをやめる（届くなら手順を始めない）")
    ap.add_argument("--death-log", action="store_true",
                    help="死神ごとに、今の位置にとどまったら届くか・届くなら何フレーム後かの予測を表示する（[death] ...）")
    ap.add_argument("--aim-dry", action="store_true", help=argparse.SUPPRESS)   # 試験用: 予測だけして、ずれない
    ap.add_argument("--no-aim-prefilter", action="store_true",
                    help="手順の途中で飛び出す攻撃の先読みの前に、式（tss_attack_formula）で手順の通り道に近づく見込みを出し、"
                         "見込みが小さければ先読みを省くのをやめる")
    ap.add_argument("--aim-pre-dry", action="store_true", help=argparse.SUPPRESS)   # 試験用: 式の見込みを数えるだけで、先読みは省かない
    ap.add_argument("--no-aim-dodge", action="store_true",
                    help="手順の途中で飛び出す攻撃が手順の位置を狙うとき、飛び出す直前に横へずれて狙いをそらす動きを止める")
    ap.add_argument("--no-move-recheck", action="store_true",
                    help="手順の途中でかわす・ずれる・待つ動きを、実行中に確かめ直さない（ずれ始める局面での確かめ直しもしない）。確かめ直す場合は、MOVE_RECHECK フレームごとに残りの動きを先読みし、体力が減るなら選び直す")
    ap.add_argument("--no-dodge", action="store_true",
                    help="かわしてから手順に戻る仕組みを止める。この仕組みは --rom があるときに既定で動く: 手順の途中で危ない物体が"
                         "近づいたら、手順を続けて当たらないかを先読みし、当たるなら perfect/tss_dodge_profiles.json の表で"
                         "許される向き・長さでかわしてから手順に戻る（perfect/README_dodge.md）")
    ap.add_argument("--no-start-check", action="store_true",
                    help="2026-12-26 までの動き: 手順を始めるフレームでは危ない物体が近くても確かめず、手順が 1〜2 フレームで終わったときは、"
                         "手順の前に選んだ動きを続ける（既定では、手順を 1 フレーム進めると逃げ道がなくなるときは始めるフレームで判断し、"
                         "手順から戻ったらすぐに動きを選び直す）")
    ap.add_argument("--dodge", action="store_true",
                    help="--rom がなくても、かわしてから戻る仕組みを使う（先読みなしの簡単な判定。MAME の試験では効果がなかった）")
    ap.add_argument("--zako-guard", default="all", metavar="LIST",
                    help="手順の途中で、編隊ザコとの接触を先読みで確かめる編隊（台本の番号のコンマ区切り、all ですべて、none で使わない）。"
                         "既定 all（2026-12-02: 先読みと手順の時刻の不具合を直した後、MAME の試験で、ザコとの接触による被弾が 10 分あたり 8 回から 0 回になった）。"
                         "以前の既定は 15,25,30")
    ap.add_argument("--side-rule", default="16", metavar="LIST",
                    help="出現時の自機の位置でザコの位置が変わる編隊（台本の番号）。次の編隊がこれだと予測したら、自機を2Pの"
                         "正中線（X=$B400）に関して編隊の向きと逆側に置き、出現時に同じ側にいたらパーフェクトをあきらめる。"
                         "none で使わない（既定 16）")
    ap.add_argument("--guard-in-demo", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--danger-path", action="store_true",
                    help="手順をやめる判定: 送られた攻撃は、今の移動量で 24 フレーム先まで進めて 14 ドット以内に来るときだけやめる"
                         "（既定は --danger both）")
    ap.add_argument("--danger", choices=("both", "dist", "path"), default="both",
                    help="手順の途中で危ない物体に気づく判定。dist: 40 ドット以内に来たら（以前の既定）。"
                         "both: それに加えて、送られた攻撃が今の移動量で 24 フレーム先までに 14 ドット以内に来るなら（既定。"
                         "速く落ちてくる攻撃に早く気づく。気づいた後は先読みで、手順を続けて当たらないかを確かめる）")
    ap.add_argument("--frame-budget", type=float, default=0.03, metavar="SEC",
                    help="1 フレームで手順の先読み（救済）に使ってよい時間（秒。既定 0.03）。MAME の Lua は py_timeout（既定 0.05 秒）"
                         "までしか返事を待たず、超えると前の入力のまま進むため。調べ切れない救済の候補は、次のフレームで続きから調べる。"
                         "0 で制限なし（ゲームが返事を待つ試験用。PY_TIMEOUT を大きくしたとき）")
    ap.add_argument("--bomb-frames", type=int, default=None, metavar="N",
                    help="どの方向へ動いても N フレーム以内に被弾すると予測したらボムを使う（既定 10。以前は 5、その前は 3）")
    ap.add_argument("--no-skip-display", action="store_true",
                    help="先読み（tss_fastsim）で、画面の表示だけのための処理を飛ばすのをやめる（飛ばすと約 2 倍速い）")
    ap.add_argument("--no-c-score", action="store_true",
                    help="候補の評価を C の中で行うのをやめ、Python（score_candidate）で行う（結果は同じで、C の方が速い）")
    ap.add_argument("--eval-budget", type=float, default=None, metavar="MS",
                    help="1 回の判断で候補の評価に使う時間の上限（ミリ秒。既定 10。0 で上限なし。C の評価のときだけ）")
    ap.add_argument("--frame-eval", type=float, default=None, metavar="MS",
                    help="候補の評価を、状態が届いてから何ミリ秒までに終えるか（既定 13。0 で使わない。--eval-budget の上限と早い方。"
                         "C の評価のときだけ）")
    ap.add_argument("--no-hle", action="store_true",
                    help="先読み（tss_fastsim）で、何も起きないループの繰り返しを C でまとめて進めるのをやめる（結果は同じで、まとめる方が速い）")
    ap.add_argument("--no-dec", action="store_true",
                    help="先読み（tss_fastsim）で、68000 の命令を先に解読した表から実行するのをやめる（結果は同じで、表を使う方が約 3 倍速い）")
    ap.add_argument("--no-ahead", action="store_true",
                    help="先回り（返事を送った後の空き時間に、次の局面を先読みで作って、判断まで済ませておく）をやめ、状態が届いてから考える")
    ap.add_argument("--no-death-c", action="store_true",
                    help="死神の動きの予測を C ではなく Python で計算する（結果は同じで、C の方が速い）")
    ap.add_argument("--no-stop-on-hit", action="store_true",
                    help="候補の先読みを、2P の体力が減ったフレームで打ち切るのをやめる（打ち切ると速い。tss_fastsim のときだけ）")
    ap.add_argument("--no-boss-check", action="store_true",
                    help="パーフェクトの手順を始める前に、ボスが手順の通り道に来るかを確かめるのをやめる（来るなら手順を始めない）")
    ap.add_argument("--no-next-hint", action="store_true",
                    help="返事に次のフレームの見込みの入力を付けない（今の入力と同じ値を付ける。NEXT_HINT を止める）")
    ap.add_argument("--no-mid-logic-skip", action="store_true",
                    help="ゲームの処理の途中で届いた局面（処理落ちのとき）でも考える（2026-12-04 までの動き。MID_LOGIC_SKIP を止める）")
    ap.add_argument("--no-death-escape", action="store_true",
                    help="死神がいるとき、動いた後に死神が届くまでの長さと端までの余裕で逃げる方向を選ぶのをやめる（24 フレーム先までの被弾だけで選ぶ）")
    ap.add_argument("--no-death-esc-cont", action="store_true",
                    help="死神から逃げる方向を、候補の動きの後に動き続ける場合ではなく、とどまる場合の届くまでの長さで比べる")
    ap.add_argument("--death-esc-cap", type=int, default=None,
                    help="死神がいるとき、届くまでのフレーム数がこれ以上なら、どの動きも同じとみなす（既定 120。--no-death-esc-cont のときは 30）")
    ap.add_argument("--no-death-center", action="store_true",
                    help="死神の旋回円の中心へ向かう動きを候補に加えない")
    ap.add_argument("--center-hold", type=int, default=40,
                    help="死神の旋回円の中心へ向かう動きを選んだら、着くまで最長このフレーム数だけ続ける（0 で止める。既定 40）")
    ap.add_argument("--no-boss-rush", action="store_true",
                    help="送られたボスの真下へ行き、ショットを 1 フレームおきに押して離してすぐに倒す動きを止める")
    ap.add_argument("--no-rise-trap", action="store_true",
                    help="下の方で折り返して上がってくるザコ（編隊 4・25 など）と上端に挟まれないように動く処理を止める")
    ap.add_argument("--no-boss-prep", action="store_true",
                    help="送られたボスの登場中（まだ撃てない間）に、その位置の真下へ先回りする動きを止める")
    ap.add_argument("--boss-dist", type=int, default=48,
                    help="ボスを撃つとき、ボスの中心からこのドット数だけ下に行く（既定 48）")
    ap.add_argument("--no-stun-hit", action="store_true",
                    help="先読みで、はじかれた硬直・気絶（$105940 = 5・6）に入るのを被弾とみなさない（体力が減るときだけ被弾）")
    ap.add_argument("--no-inv-death", action="store_true",
                    help="気絶が解けた後の無敵時間（$10597C）を、死神の到達予測に反映しない")
    ap.add_argument("--no-orb-over-charge", action="store_true",
                    help="自分のフィールドにオーブが来るときも、溜め撃ち（段階 2）のエキストラアタックを優先する（既定ではオーブを優先し、"
                         "溜めるのをやめる。tss_charge.ChargeEX.ORB_FIRST）")
    ap.add_argument("--rescue-carry", type=int, default=None, metavar="N",
                    help="手順どおりでは当たると分かり、かわし方を調べ切れていないとき、当たる N フレーム前には手順をやめて、"
                         "ふだんの避け方に戻る（既定 16。2026-12-26 より前は 6）")
    ap.add_argument("--no-collapse-check", action="store_true",
                    help="かわした後に手順へ戻るとき、手順がもう起爆しないかを先読みで確かめて、だめならやめる処理を止める（COLLAPSE_CHECK）")
    ap.add_argument("--no-charge-ex", action="store_true",
                    help="溜め撃ち（段階 2）のエキストラアタックを送らない（既定では、相手に perfect/charge_ex.json の編隊"
                         "（今は編隊 12 と泡の編隊 32〜39）が出るときに送る。README_charge.md）")
    ap.add_argument("--no-boss-lure", action="store_true",
                    help="相手が返してきたリバースアタックをザコの爆風に誘い込み、ボスアタックを送る動きを使わない（既定では使う。"
                         "ボスアタックを送れるなら、パーフェクトの手順を途中でやめる。tss_boss_lure.py）")
    ap.add_argument("--no-orb-charge", action="store_true",
                    help="オーブの編隊で、溜め撃ち（段階 1）を溜めておき、オーブの近くのザコを撃ってオーブを起爆するしくみを止める"
                         "（tss_orb_charge.py）")
    ap.add_argument("--no-boss-charge", action="store_true",
                    help="自分が送ったボスの攻撃に合わせて、溜め撃ち（段階 2）のエキストラアタックを送るしくみを止める（tss_boss_charge.py）")
    ap.add_argument("--boss-charge-plan-first", action="store_true",
                    help="その溜め撃ちがパーフェクトの手順とぶつかるとき、手順をやめずに、溜め撃ちをあきらめる")
    ap.add_argument("--no-boss-charge-early", action="store_true",
                    help="その溜め撃ちを、ボスの攻撃の種類が分かる（送ってから 56 フレーム）前には溜め始めない")
    ap.add_argument("--no-boss-charge-exact", action="store_true",
                    help="リアリーのボスの炎に、エキストラアタックの到達をぴったり合わせるしくみを止める（ほかの攻撃と同じ合わせ方にする）")
    ap.add_argument("--boss-charge-fever", action="store_true",
                    help="その溜め撃ちを、自分のフィーバー中にも使う（合う回数は増えるが、攻撃の合計は減る）")
    ap.add_argument("--no-reverse-shot", action="store_true",
                    help="ティンカー＆リンカーの溜め撃ちを 8 方向に撃ち分けて、リバースアタックを壊し、エキストラアタックを送るしくみを止める"
                         "（tss_reverse_shot.py）")
    ap.add_argument("--no-orb-plan-hold", action="store_true",
                    help="オーブの編隊で、手順の実行中（最後のショットの後）は押し続けない（ふだんの動きの間だけ溜める）")
    ap.add_argument("--no-orb-plan-stop", action="store_true",
                    help="オーブの編隊で、手順の失敗が決まったと先読みで分かっても、手順を途中でやめない"
                         "（既定では、すぐにやめて、オーブの起爆をねらう）")
    ap.add_argument("--no-freeze-orb", action="store_true",
                    help="オーブがある間も、24 フレーム以内に物体が当たると見えるときだけ、フィーバー開始の停止を見込む（これまでの動き。既定では、オーブがある間は毎回見込む）")
    ap.add_argument("--no-charge-quit", action="store_true",
                    help="溜めている間に、どの動きでも 24 フレーム以内に体力が減ると予測しても、溜め続ける（既定では、放して撃てば避けられるなら、溜めるのをやめる）")
    ap.add_argument("--no-boss-pin", action="store_true",
                    help="降りてくるボスと画面の端の間に挟まれそうでも、オーブを巻き込めるザコをボスより先に狙う（既定では、挟まれそうならボスを先に撃つ）")
    ap.add_argument("--no-orb-aim-first", action="store_true",
                    help="2026-12-27 までの動き: 連爆でオーブも倒れるザコを狙っているときも、送られた攻撃が上にあればふだんの撃ち方をし、"
                         "ボスがいればボスの真下へ行く（既定では、そのザコに当たると分かった瞬間に撃ち、ボスより先に狙う）")
    ap.add_argument("--no-charge-room", action="store_true",
                    help="溜めている間も、端から離れることより、物体とのすき間を 6 ドットまで広げることを優先する"
                         "（既定では、溜めている間は、すき間が 3 ドットを超えていれば、端から離れるほうを選ぶ）")
    ap.add_argument("--charge-config", default=None, metavar="JSON",
                    help="溜め撃ちの設定のファイル（既定 perfect/charge_ex.json。狙うフレーム・キャラクターごとの届くまでのフレーム数・調整）")
    ap.add_argument("--no-stun-mash", action="store_true",
                    help="気絶中（自機の状態 6）に、上・左・A と下・右を 1 フレームごとに交互に押して早く回復する動きを止める")
    ap.add_argument("--prep-gap", type=float, default=None, metavar="DOTS",
                    help="待機位置へ向かう間、物体とのすき間がこのドット数以上あれば行きたい方向を優先する（既定 6）")
    ap.add_argument("--decoy", action="store_true",
                    help="--prep と一緒に使う: 相手の連鎖が続いている間は待機位置から横に離れた位置（おとり）にいて、"
                         "送られた攻撃の狙いを待機位置からそらす。MAME の試験では効果は出なかった")
    ap.add_argument("--perfect-any-speed", action="store_true",
                    help="編隊の速さが手順を作ったときと違っても手順を使う（通常は同じ速さのときだけ）")
    a = ap.parse_args()
    import os
    if a.record and not a.no_log_file:
        tee_console(a.record)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, script_dir)          # tss_sim.py / tss_record.py は同じフォルダに置く
    global STOP_ON_HIT, SKIP_DISPLAY, C_SCORE, EVAL_BUDGET_MS, FRAME_EVAL_MS, DEATH_C, SIM_HLE, SIM_DEC
    STOP_ON_HIT = not a.no_stop_on_hit
    C_SCORE = not a.no_c_score
    if a.eval_budget is not None:
        EVAL_BUDGET_MS = a.eval_budget
    if a.frame_eval is not None:
        FRAME_EVAL_MS = a.frame_eval
    DEATH_C = not a.no_death_c
    SIM_HLE = not a.no_hle
    SIM_DEC = not a.no_dec
    SKIP_DISPLAY = not a.no_skip_display
    if a.rom:
        global GAME_SIM, EVAL_POOL, VALUE_NET, EVAL_SHM
        GAME_SIM = new_game_sim(a.rom, a.bios, a.sim)
        print(f"[agent] lookahead: {type(GAME_SIM).__module__}.{type(GAME_SIM).__name__}"
              + (f" (skip display: {'on' if GAME_SIM.skip_display else 'off'}, pre-decoded: "
                 f"{'on' if getattr(GAME_SIM.core, 'dec', False) else 'off'})" if hasattr(GAME_SIM, "skip_display") else ""),
              file=sys.stderr)
        m_, s_ = SPD.read_tables(GAME_SIM.u.mem_read)
        if m_ != SPD.MOVE or s_ != SPD.SHOT:
            # 別の版の ROM など: ROM の表を使う
            print("[agent] WARNING: the speed tables in the ROM differ from tss_speeds.py; using the ROM's values", file=sys.stderr)
            SPD.MOVE.clear(); SPD.MOVE.update(m_); SPD.SHOT.clear(); SPD.SHOT.update(s_)
        value_path = os.path.abspath(a.value) if a.value else None
        if value_path:
            from tss_learn import ValueNet
            VALUE_NET = ValueNet.load(value_path)
            print(f"[agent] value net {value_path}", file=sys.stderr)
        shared = 1                               # 候補の評価を分担するプロセスの数（エージェント自身を含む）
        if a.workers > 1 and C_SCORE and VALUE_NET is None and getattr(GAME_SIM, "FAST_SCORE", False):
            # C の評価（score_plans）を、手伝いのプロセスと分担する（2026-12-26）
            if a.workers > (os.cpu_count() or a.workers):
                print(f"[agent] WARNING: --workers {a.workers} is more than the {os.cpu_count()} CPU cores of this PC", file=sys.stderr)
            from tss_score_pool import ScorePool
            GAME_SIM.pool = ScorePool(a.workers, os.path.abspath(a.rom), os.path.abspath(a.bios) if a.bios else None,
                                      log=lambda m: print(m, file=sys.stderr, flush=True),
                                      skip_display=SKIP_DISPLAY, hle=SIM_HLE, dec=SIM_DEC)
            shared = len(GAME_SIM.pool)
        elif a.workers > 1:
            # 学習済みの評価（--value）・unicorn・--no-c-score のとき: 以前の、候補ごとに Python で評価する方式
            import multiprocessing as mp
            from multiprocessing import shared_memory
            EVAL_SHM = shared_memory.SharedMemory(create=True, size=RAM_SIZE)
            EVAL_POOL = mp.Pool(min(a.workers, len(MOVES)), initializer=_worker_init,
                                initargs=(script_dir, os.path.abspath(a.rom), os.path.abspath(a.bios) if a.bios else None,
                                          value_path, a.sim, EVAL_SHM.name, not a.no_stop_on_hit,
                                          not a.no_skip_display, not a.no_hle, not a.no_dec))
            import atexit

            def _free_shm():
                try:
                    EVAL_POOL.terminate()
                except Exception:
                    pass
                try:
                    EVAL_SHM.close(); EVAL_SHM.unlink()
                except Exception:
                    pass
            atexit.register(_free_shm)
            shared = min(a.workers, len(MOVES))
        print("[agent] predictor ready" + (f" (evaluation shared by {shared} processes)" if shared > 1 else ""), file=sys.stderr)
    global PERFECT
    lib_path = a.perfect
    if lib_path == "auto":
        lib_path = os.path.join(script_dir, "perfect", "tss_perfect_lib.json")
        if not os.path.exists(lib_path):
            lib_path = None
    if a.practice_1p:
        from tss_perfect_play import Practice1P, load_library
        lib = load_library(lib_path or os.path.join(script_dir, "perfect", "tss_perfect_lib.json"))
        if not a.perfect_keys:
            raise SystemExit("--practice-1p には --perfect-keys（例 21/0@15,13/0@20）が必要です")
        PERFECT = Practice1P(lib, a.perfect_keys.split(","), log=lambda m: print(m, file=sys.stderr, flush=True))
        print(f"[agent] practice: formations {a.perfect_keys} on the 1P side", file=sys.stderr)
    elif lib_path and lib_path != "none":
        from tss_perfect_play import PerfectPlayer, load_library
        lib = load_library(lib_path, style=a.perfect_style)
        keys = a.perfect_keys.split(",") if a.perfect_keys else None
        PERFECT = PerfectPlayer(lib, demo=a.perfect_demo, any_speed=a.perfect_any_speed, keys=keys,
                                log=lambda m: print(m, file=sys.stderr, flush=True), menu=a.perfect_menu)
        Agent.GOAL_HOLD_FIRE = 6 * DOT if a.prep_hold_fire else -1
        PERFECT.DANGER_MODE = "path" if a.danger_path else a.danger
        PERFECT.DEMO_EVEN = a.perfect_even
        PERFECT.DEMO_FEVER = a.perfect_fever
        PERFECT.SIDE_SELECT = not a.no_side_pick
        PERFECT.SLOW_SELECT = not a.no_slow_pick
        PERFECT.WAIT_SELECT = not a.no_wait_pos
        PERFECT.PATH_SELECT = not a.no_path_ctl
        PERFECT.DEMO_SLOW = a.perfect_demo_slow
        if a.perfect_demo_side:
            ps = a.perfect_demo_side.split(":")
            if ps[0] not in ("same", "opp"):
                raise SystemExit("--perfect-demo-side は same か opp（例 opp:20:0x7200）")
            PERFECT.DEMO_SIDE = (ps[0], int(ps[1]) if len(ps) > 1 else 20, int(ps[2], 0) if len(ps) > 2 else 0x7200)
        PERFECT.FRAME_BUDGET = a.frame_budget if a.frame_budget > 0 else None
        PERFECT.BOSS_CHECK = not a.no_boss_check
        PERFECT.START_CHECK = not a.no_start_check
        PerfectPlayer.PLAN_LEAD = a.plan_lead
        PERFECT.CONTINUE_MARGIN = not a.no_continue_margin
        PERFECT.CONTINUE_GAP = int(a.continue_gap * 128)
        PERFECT.LURE = a.lure_after_trigger and not a.no_lure_after_trigger
        PERFECT.LURE_NEXT = not a.lure_fixed
        PERFECT.AIM_DODGE = not a.no_aim_dodge
        if a.no_move_recheck:
            PERFECT.MOVE_RECHECK = 0
        PERFECT.AIM_DRY = a.aim_dry
        PERFECT.AIM_PREFILTER = not a.no_aim_prefilter
        PERFECT.AIM_PRE_DRY = a.aim_pre_dry
        PERFECT.DEATH_CHECK = not a.no_death_check
        PERFECT.DEATH_RUN = not a.no_death_run
        PERFECT.BUBBLE12 = not a.no_bubble12
        PERFECT.DET_DEADLINE = not a.no_det_deadline
        PERFECT.DET_FEVER = not a.no_det_fever
        PERFECT.COLLAPSE_CHECK = not a.no_collapse_check
        if a.rescue_carry is not None:
            PERFECT.RESCUE_CARRY_MIN = a.rescue_carry
        PERFECT.ONE_SHOT = not a.no_one_shot
        PERFECT.FEVER_BRIDGE = not a.no_fever_bridge
        PERFECT.FEVER_SPAWN = not a.no_fever_spawn
        PERFECT.GUARD_IN_DEMO = a.guard_in_demo
        PERFECT.SIDE_RULE = set() if a.side_rule in ("none", "") else {int(x) for x in a.side_rule.split(",")}
        PERFECT.ZAKO_GUARD = (set() if a.zako_guard in ("none", "") else set(range(40)) if a.zako_guard == "all"
                              else {int(x) for x in a.zako_guard.split(",")})
        if (a.rom and not a.no_dodge) or a.dodge:
            from tss_dodge import DodgeTable, PROFILE_PATH
            PERFECT.DODGE = True
            PERFECT.dodge_table = DodgeTable(PROFILE_PATH)
            n_prof = sum(1 for v in PERFECT.dodge_table.prof.values() if v.get("ok"))
            print(f"[agent] dodge: tables for {n_prof} plans ({PROFILE_PATH})"
                  + ("" if GAME_SIM is not None else "  (--rom がないので、先読みなしの簡単な判定)"), file=sys.stderr)
        if a.prep_gap is not None:
            Agent.GOAL_SAFE = int(a.prep_gap * DOT)
            Agent.GOAL_GAP = Agent.GOAL_SAFE
        PERFECT.PREP = a.prep
        PERFECT.DECOY = a.decoy
        print(f"[agent] perfect plans: {len(lib['plans'])} formations ({lib_path})"
              + ("  DEMO" if a.perfect_demo else "") + ("  MENU" if a.perfect_menu else ""), file=sys.stderr)
    elif a.perfect_demo:
        print("[agent] --perfect-demo には手順のファイルが必要です", file=sys.stderr)
    global CHARGE
    if not (a.no_charge_ex or a.practice_1p or a.perfect_demo):
        from tss_charge import ChargeEX, CONFIG_PATH
        cpath = a.charge_config or CONFIG_PATH
        CHARGE = ChargeEX(cpath)
        CHARGE.ORB_FIRST = not a.no_orb_over_charge
        print(f"[agent] charge attacks: level {CHARGE.level} extra attacks for the opponent's formations "
              f"{sorted(CHARGE.targets)} ({cpath})", file=sys.stderr)
    global ORB_CHARGE
    if not (a.no_orb_charge or a.practice_1p or a.perfect_demo) and GAME_SIM is not None:
        from tss_orb_charge import OrbCharge
        OrbCharge.PLAN_HOLD = not a.no_orb_plan_hold
        OrbCharge.PLAN_STOP = not a.no_orb_plan_stop and hasattr(GAME_SIM, "core")   # 速い先読み（_tss_fastsim）があるときだけ
        ORB_CHARGE = OrbCharge(GAME_SIM, log=lambda m: print(m, file=sys.stderr, flush=True))
        print(f"[agent] orb charge: hold a level-1 charge in orb formations"
              + (" (also after the plan's last shot)" if OrbCharge.PLAN_HOLD else ""), file=sys.stderr)
    global BOSS_CHARGE
    if not (a.no_boss_charge or a.practice_1p or a.perfect_demo or a.perfect_menu) and hasattr(GAME_SIM, "core"):   # 速い先読み（_tss_fastsim）があるときだけ
        from tss_boss_charge import BossCharge
        from tss_charge import ChargeEX as _CEX, CONFIG_PATH as _CP
        BossCharge.PLAN_FIRST = a.boss_charge_plan_first
        BossCharge.EARLY_LIST = not a.no_boss_charge_early
        BossCharge.EXACT_ON = not a.no_boss_charge_exact
        BossCharge.FEVER_OK = a.boss_charge_fever
        BOSS_CHARGE = BossCharge(GAME_SIM, _CEX(a.charge_config or _CP), log=lambda m: print(m, file=sys.stderr, flush=True))
        print("[agent] boss charge: time level-2 extra attacks to our boss's attack"
              + (" (perfect plans come first)" if BossCharge.PLAN_FIRST else ""), file=sys.stderr)
    global REVERSE_SHOT
    if not (a.no_reverse_shot or a.practice_1p or a.perfect_demo or a.perfect_menu):
        from tss_reverse_shot import ReverseShot
        REVERSE_SHOT = ReverseShot(log=lambda m: print(m, file=sys.stderr, flush=True))
        print("[agent] reverse shot: as Tinker & Linker, destroy reverse attacks below the bottom edge with the charge shot (fast extra attacks)", file=sys.stderr)
    global BOSS_LURE
    if not (a.no_boss_lure or a.practice_1p or a.perfect_demo or a.perfect_menu) and hasattr(GAME_SIM, "core"):   # 速い先読み（_tss_fastsim）があるときだけ
        from tss_boss_lure import BossLure
        BOSS_LURE = BossLure(GAME_SIM, log=lambda m: print(m, file=sys.stderr, flush=True))
        print("[agent] boss lure: lure returned reverse attacks into zako blasts to send boss attacks", file=sys.stderr)
    Agent.CHASE = not a.no_chase
    Agent.RESUME_NOW = not a.no_start_check
    Agent.ORB_AIM_FIRST = not a.no_orb_aim_first
    Agent.FREEZE_ORB = not a.no_freeze_orb
    Agent.BOSS_PIN = not a.no_boss_pin
    Agent.CHARGE_QUIT = not a.no_charge_quit
    global ZAKO_CLEAR
    zp_path = os.path.join(script_dir, "perfect", "tss_zako_paths.json.gz")
    if not a.no_zako_clear and os.path.exists(zp_path):
        import tss_zako_paths as ZP
        ZAKO_CLEAR = ZP.ZakoClear(ZP.ZakoPaths(ZP.load(zp_path)))
        ZP.ZakoClear.ORB_FIRST = not a.no_orb_first
        print(f"[agent] zako clearing: path table {os.path.basename(zp_path)} loaded", file=sys.stderr)
    Agent.BOSS_RUSH = not a.no_boss_rush
    Agent.BOSS_PREP = not a.no_boss_prep
    Agent.RISE_TRAP = not a.no_rise_trap
    if a.no_charge_room:
        Agent.CHARGE_SAFE = None
    Agent.BOSS_DIST = a.boss_dist * DOT
    Agent.SAFE_SPOT = a.safe_spot
    Agent.DEATH_ESCAPE = not a.no_death_escape
    Agent.DEATH_ESC_CONT = not a.no_death_esc_cont
    Agent.DEATH_ESC_CAP = a.death_esc_cap if a.death_esc_cap is not None else (120 if Agent.DEATH_ESC_CONT else 30)
    Agent.DEATH_CENTER = not a.no_death_center
    Agent.CENTER_HOLD = a.center_hold
    if a.bomb_frames is not None:
        Agent.DANGER_BOMB = a.bomb_frames
    global STUN_MASH, MID_LOGIC_SKIP, HIT_STATES_REAL, INV_DEATH, NEXT_HINT, AHEAD
    INV_DEATH = not a.no_inv_death
    STUN_MASH = not a.no_stun_mash
    HIT_STATES_REAL = not a.no_stun_hit
    MID_LOGIC_SKIP = not a.no_mid_logic_skip
    NEXT_HINT = not a.no_next_hint
    # 先回りは、C の先読み（tss_fastsim）があり、処理の途中の局面で考えない設定のときだけ
    # デモと練習では先回りをしない（編隊を RAM に書き込む・1P が C を押した瞬間を見るため、届いた状態で考える必要がある）
    AHEAD = (not (a.no_ahead or a.perfect_demo or a.perfect_menu or a.practice_1p) and MID_LOGIC_SKIP
             and getattr(GAME_SIM, "FAST_INPUTS", False))
    print(f"[agent] think ahead: {'on' if AHEAD else 'off'}", file=sys.stderr)
    Agent.LURE = not a.no_lure
    Agent.ATT_QUEUE = not a.no_attack_queue
    Agent.FIRE_MATCH = not a.no_fire_match
    Agent.FREEZE_LOOK = not a.no_freeze_look
    Agent.ENGULF_COUNT = a.engulf_count
    Agent.DEATH_LOG = a.death_log
    global SEQ_PREDICT
    SEQ_PREDICT = not (a.no_seq or a.perfect_demo or a.perfect_menu or a.practice_1p)
    serve(a.host, a.port, a.log, a.record, a.rotate, a.pipe)


if __name__ == "__main__":
    main()
