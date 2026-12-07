"""1P 側で動かすための「入れ替えた見え方」（tss_p2_agent.lua の CONFIG.side = 1 か "both"）

エージェント（tss_p2_agent.py・tss_perfect_play.py・手順のライブラリ・シミュレーター）は、2P 側の番地と座標で
書いてあります。ゲームは 1P と 2P でほぼ対称で、RAM の並びも対称なので（docs/ram_map.md）、1P 側で動かすときは、
RAM の 1P と 2P を入れ替えた「見え方」をエージェントに渡します。エージェントは自分を 2P だと思ったまま動き、
シミュレーターも入れ替えた RAM でゲームの処理をそのまま走らせます（ゲームから見ると、1P と 2P が入れ替わった対戦）。

入れ替えるもの:
- 物体の枠: 1P $100000〜$1033FF ⇔ 2P $103400〜$1067FF（2P = 1P + $3400）
- プレイヤーごとの値: 1P $10C000〜$10CFFF ⇔ 2P $10D000〜$10DFFF（2P = 1P + $1000）
- BIOS のパッドの入力: 1P $10FD94〜$10FD99 ⇔ 2P $10FD9A〜$10FD9F
- X 座標（2P のフィールドの X = 1P の X + $4800）: 物体の +$02（X）・+$14・+$4A（目標の X）・+$64・+$8C、
  プレイヤーごとの値の $xB00〜$xBF8（8 バイトおきの表）・$xC0C・編隊の組の +$0A（$xD0A・$xD2A・$xD4A・$xD6A）。
  記録した対戦の RAM で、1P 側では 1P のフィールドの範囲、2P 側では 2P のフィールドの範囲に入る欄を調べて決めた
- ポインター（long）: 物体の +$70（組の一覧 $10CD00 / $10DD00 を指す）・+$74（物体を指す）と、編隊の組の一覧の +$04
  （$xD04・$xD24・$xD44・$xD64。物体を指す）。記録した対戦の RAM で、ポインターの値がいつも入っている欄だけにした
  （ほかの欄の値が、たまたま番地に見えることがあるため）
- 物体の持ち主の値 +$34・+$79・+$A0（1 = 1P、2 = 2P）と、共通の値 $10BA14（1 / 2）。P ROM で、X のずれ $4800 を
  足すかどうかを決めている比べ方（cmpi.b #1, $34(a5) など）を探して見つけた
- 入れ替えないもの: プレイヤーごとの値の $x008（その欄のプレイヤーの番号。1P 0 / 2P 1）
- CPU のレジスタのうち、上と同じ範囲を指す値
- 飛んでくる途中のエキストラアタック（種類 12）だけは、平行移動ではなく、目標の X を中心に折り返す（_approaching）

Lua は、1P 側の S・O・K の行を 2P 側の座標に直して送り、最初の M の行で 1P 側だと知らせます。tss_p2_agent.py は、
そのときだけ、届いた RAM とレジスタをここで入れ替え、W の行の番地を swap_addr で直します。
記録した対戦で、そのままの RAM と入れ替えた RAM からシミュレーターを 30 フレーム進めて比べると、ライフ 53/56、
自機 49/56 の局面で一致しました（合わないのは、乱数を引く順番が 1P と 2P で違う局面など）。

入れ替えは 2 回行うと元に戻ります（swap_ram(swap_ram(r)) == r）。
"""
import struct
from typing import Optional, Sequence, Tuple

OBJ_SPAN = 0x3400               # 物体の枠の、1P と 2P の間隔
SIDE_SPAN = 0x1000              # プレイヤーごとの値の、1P と 2P の間隔
XOFS = 0x4800                   # 2P のフィールドの X − 1P のフィールドの X
OBJ_X = (0x02, 0x14, 0x4A, 0x64)      # いつも動かす（$10000 で回る。送られた攻撃は相手のフィールドの X を持って飛んでくる）
OBJ_X_ABS = (0x8C,)                    # 絶対の座標に見える値だけ動かす（ボスの破片の +$8C はボスからのずれ。P ROM $034EF2）
# コインの物体の枠（1P $101F00 / 2P $105300）。+$64 はアニメーションの表の番号（+$65）などで X ではない。
# ずらすと表の番号が壊れ、先読みがアニメーションの進むフレームで止まって（範囲外の読み出し）、その先の被弾が見えなくなっていた
# （2026-12-06: 1P 側で死神に当たる予測が出なかった原因。P ROM $023808〜$02381A）。コインは X（+$02）だけをずらす
COIN_SLOT = 0x1F00
COIN_X = (0x02,)
# 絶対の座標に見える値の範囲（1P 側）。2P 側は + $4800
X_LO, X_HI = 0x2000, 0xA000
SIDE_X = tuple(range(0xB00, 0xC00, 8)) + (0xC0C, 0xD0A, 0xD2A, 0xD4A, 0xD6A)
OWNERS = (0x34, 0x79, 0xA0)       # 物体の持ち主の値（1 = 1P、2 = 2P）。ゲームはこれで X のずれ（$4800）と、プレイヤーの値の欄を選ぶ
GLOBAL_OWNERS = (0xBA14,)       # 共通の値で 1 / 2 を持つもの（$10BA14: フレームごとに 1 と 2 が入れ替わる）
SIDE_KEEP = (0x008,)            # $x008: その欄のプレイヤーの番号（1P 0、2P 1）。ゲームはこれで X のずれなどを決める
BIOS1, BIOS2, BIOS_LEN = 0xFD94, 0xFD9A, 6
RAM_BASE = 0x100000


def _swap_ptr(v: int) -> int:
    """ポインター（$10xxxx の番地）を相手側の同じ場所へ。範囲外ならそのまま"""
    if RAM_BASE <= v < RAM_BASE + 2 * OBJ_SPAN and (v & 0xFF) == 0:
        return v + OBJ_SPAN if v < RAM_BASE + OBJ_SPAN else v - OBJ_SPAN
    if 0x10C000 <= v < 0x10E000 and not (v & 1):
        return v + SIDE_SPAN if v < 0x10D000 else v - SIDE_SPAN
    return v

OBJ_PTR = (0x70, 0x74)
SIDE_PTR = (0xD04, 0xD24, 0xD44, 0xD64)


def _fix_ptr(b: bytearray, a: int):
    v = struct.unpack_from(">I", b, a)[0]
    w = _swap_ptr(v)
    if w != v:
        struct.pack_into(">I", b, a, w)


def _shift_x(v: int, d: int) -> int:
    if d > 0:
        return v + d if X_LO <= v < X_HI else v
    return v + d if X_LO + XOFS <= v < X_HI + XOFS else v


# 相手のフィールドから飛んでくる途中のエキストラアタック（種類 12、+$90 = 1）: 1P へは右から、2P へは左から入ってきて、
# 目標の X +$4A に着いたかを、受け手（+$A0）で向きを変えて比べる（P ROM $031DBA）。この部分だけは 1P と 2P が左右反転で、
# 平行移動では表せない（平行移動すると、すぐに着いたことになる）。そこで、目標の X を中心に折り返す
# （X' = T' − (X − T)、横の速さの符号を変える）。目標の列に着く時刻と位置はそろう。
# ノーマル・リバースアタック（10, 11）も、画面の中央 $9000 を越えるまでは同じく左右反転だが（$03111A）、折り返すと
# 中央を越える時刻と目標の列に着く時刻の両方はそろわず、記録した対戦で試すと、平行移動のほうが先読みが合った。
def _approaching(r, o) -> bool:
    return r[o + 0x7B] == 12 and r[o + 0x90] == 1 and struct.unpack_from(">H", r, o + 0x4A)[0] != 0


def _mirror_flight(r: bytearray, o: int, d: int):
    t = struct.unpack_from(">H", r, o + 0x4A)[0]          # 元の側の目標の X
    for f in (0x02, 0x64):
        v = struct.unpack_from(">H", r, o + f)[0]
        struct.pack_into(">H", r, o + f, (2 * t + d - v) & 0xFFFF)
    for f in (0x0E, 0x68):
        v = struct.unpack_from(">h", r, o + f)[0]
        struct.pack_into(">h", r, o + f, max(-0x7FFF, min(0x7FFF, -v)))


def swap_ram(ram: bytes) -> bytes:
    """RAM（$100000〜$10FFFF の 64KB）の 1P と 2P を入れ替える"""
    r = bytearray(ram)
    o1, o2 = bytes(r[0:OBJ_SPAN]), bytes(r[OBJ_SPAN:2 * OBJ_SPAN])
    r[0:OBJ_SPAN], r[OBJ_SPAN:2 * OBJ_SPAN] = o2, o1
    s1, s2 = bytes(r[0xC000:0xD000]), bytes(r[0xD000:0xE000])
    r[0xC000:0xD000], r[0xD000:0xE000] = s2, s1
    for f in SIDE_KEEP:                        # 欄の持ち主を表す値は、入れ替えない
        r[0xC000 + f], r[0xD000 + f] = s1[f], s2[f]
    b1, b2 = bytes(r[BIOS1:BIOS1 + BIOS_LEN]), bytes(r[BIOS2:BIOS2 + BIOS_LEN])
    r[BIOS1:BIOS1 + BIOS_LEN], r[BIOS2:BIOS2 + BIOS_LEN] = b2, b1
    # X 座標: 1P 側へ来たもの（元は 2P）は −$4800、2P 側へ来たもの（元は 1P）は +$4800
    for base, d in ((0, -XOFS), (OBJ_SPAN, XOFS)):
        for s in range(OBJ_SPAN // 0x100):
            o = base + s * 0x100
            if not r[o + 0x28]:
                continue
            fly = _approaching(r, o)
            if fly:
                _mirror_flight(r, o, d)
            for f in (COIN_X if s * 0x100 == COIN_SLOT else OBJ_X):
                if fly and f in (0x02, 0x64):
                    continue
                v = struct.unpack_from(">H", r, o + f)[0]
                if f == 0x4A and v == 0:        # 目標の X がない（0）ときは 0 のまま
                    continue
                struct.pack_into(">H", r, o + f, (v + d) & 0xFFFF)
            for f in OBJ_X_ABS:
                v = struct.unpack_from(">H", r, o + f)[0]
                struct.pack_into(">H", r, o + f, _shift_x(v, d))
            for f in OWNERS:
                if r[o + f] in (1, 2):
                    r[o + f] = 3 - r[o + f]
            for f in OBJ_PTR:
                _fix_ptr(r, o + f)
    for base, d in ((0xC000, -XOFS), (0xD000, XOFS)):
        for f in SIDE_X:
            v = struct.unpack_from(">H", r, base + f)[0]
            struct.pack_into(">H", r, base + f, _shift_x(v, d))
        for f in SIDE_PTR:
            _fix_ptr(r, base + f)
    for a in GLOBAL_OWNERS:
        if r[a] in (1, 2):
            r[a] = 3 - r[a]
    return bytes(r)


def swap_regs(regs: Optional[Sequence[int]]) -> Optional[Tuple[int, ...]]:
    """68000 のレジスタ（d0..d7, a0..a6, sp, sr, pc）のうち、入れ替える範囲を指す値を相手側へ"""
    if regs is None:
        return None
    r = list(regs)
    for i in range(15):
        r[i] = _swap_ptr(r[i] & 0xFFFFFFFF)
    return tuple(r)


def swap_addr(a: int) -> int:
    """1 バイトの番地（$10xxxx）を相手側の同じ場所へ（W の行の書き換え用）"""
    if RAM_BASE <= a < RAM_BASE + 2 * OBJ_SPAN:
        return a + OBJ_SPAN if a < RAM_BASE + OBJ_SPAN else a - OBJ_SPAN
    if 0x10C000 <= a < 0x10E000:
        return a + SIDE_SPAN if a < 0x10D000 else a - SIDE_SPAN
    if 0x10FD94 <= a < 0x10FDA0:
        return a + 6 if a < 0x10FD9A else a - 6
    return a
