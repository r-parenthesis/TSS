"""
Twinkle Star Sprites  キャラクターごとの自機の速さとショットの速さ（P ROM の表）

自機の速さ  P ROM $0E4CE、ショットの速さ  P ROM $0E502（すぐ後ろに続く）。
どちらもキャラクター（$10C007 / $10D007、0〜12）ごとに 4 バイト: (通常時, 編隊接触後) の word。
編隊に触れた後（自機の物体 +$78 = 1。2P は $105978）は 2 つ目の値を使う。
  自機: $01CC8C・$021542 で読み、毎フレーム内部座標にこの値を足す（斜めは X・Y の両方に足す）
  ショット: $025330 で読み、ショットを出したときの上向きの速さ（ショットの物体 +$0C）にする
単位は内部単位（$80 = 1 ドット）/ フレーム。
"""

MOVE_TABLE = 0x0E4CE
SHOT_TABLE = 0x0E502
N_CHARS = 13

#            通常   接触後
MOVE = {0: (0x100, 0x080), 1: (0x0E0, 0x080), 2: (0x190, 0x0D0), 3: (0x0D0, 0x0A0), 4: (0x120, 0x08C),
        5: (0x140, 0x090), 6: (0x100, 0x080), 7: (0x100, 0x080), 8: (0x160, 0x0B0), 9: (0x100, 0x080),
        10: (0x100, 0x080), 11: (0x160, 0x0C0), 12: (0x170, 0x0C0)}
SHOT = {0: (0x300, 0x200), 1: (0x380, 0x280), 2: (0x280, 0x1C0), 3: (0x2C0, 0x240), 4: (0x2C0, 0x1C0),
        5: (0x300, 0x1F0), 6: (0x2F0, 0x1E0), 7: (0x3C0, 0x2C0), 8: (0x2A0, 0x1D0), 9: (0x380, 0x220),
        10: (0x300, 0x200), 11: (0x400, 0x2E0), 12: (0x3C0, 0x2C0)}
BASE_CHAR = 3          # ライブラリの手順を作ったキャラクター（ヤン・ヤンヤン）


def move_speed(char, slowed=False, default=None):
    v = MOVE.get(char)
    if v is None:
        return default if default is not None else MOVE[BASE_CHAR][1 if slowed else 0]
    return v[1 if slowed else 0]


def shot_speed(char, slowed=False, default=None):
    v = SHOT.get(char)
    if v is None:
        return default if default is not None else SHOT[BASE_CHAR][1 if slowed else 0]
    return v[1 if slowed else 0]


def p2_speeds(ram):
    """2P の今の (自機の速さ, ショットの速さ)。ram は $100000〜 の 64KB"""
    ch, slowed = ram[0xD007], bool(ram[0x5978])
    return move_speed(ch, slowed), shot_speed(ch, slowed)


def read_tables(mem_read):
    """P ROM から表を読み直す（mem_read(addr, n) -> bytes。tss_sim.GameSim.u.mem_read など）。上の値と同じか確かめる用"""
    w = lambda a: int.from_bytes(bytes(mem_read(a, 2)), "big")
    move = {c: (w(MOVE_TABLE + c * 4), w(MOVE_TABLE + c * 4 + 2)) for c in range(N_CHARS)}
    shot = {c: (w(SHOT_TABLE + c * 4), w(SHOT_TABLE + c * 4 + 2)) for c in range(N_CHARS)}
    return move, shot
