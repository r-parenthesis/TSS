"""
Twinkle Star Sprites  player movement speed and shot speed for each character (P ROM tables)

Player speed: P ROM $0E4CE, shot speed: P ROM $0E502 (immediately after).
Both hold 4 bytes per character ($10C007 / $10D007, 0-12): words for (normal, after touching a formation).
After touching a formation (player object +$78 = 1; for 2P, $105978) the second value is used.
  Player: read at $01CC8C / $021542; this value is added to the internal coordinates every frame (diagonals add it to both X and Y)
  Shot: read at $025330; becomes the upward speed of the shot when it is fired (shot object +$0C)
Units are internal units ($80 = 1 dot) per frame.
"""

MOVE_TABLE = 0x0E4CE
SHOT_TABLE = 0x0E502
N_CHARS = 13

#            normal  after touch
MOVE = {0: (0x100, 0x080), 1: (0x0E0, 0x080), 2: (0x190, 0x0D0), 3: (0x0D0, 0x0A0), 4: (0x120, 0x08C),
        5: (0x140, 0x090), 6: (0x100, 0x080), 7: (0x100, 0x080), 8: (0x160, 0x0B0), 9: (0x100, 0x080),
        10: (0x100, 0x080), 11: (0x160, 0x0C0), 12: (0x170, 0x0C0)}
SHOT = {0: (0x300, 0x200), 1: (0x380, 0x280), 2: (0x280, 0x1C0), 3: (0x2C0, 0x240), 4: (0x2C0, 0x1C0),
        5: (0x300, 0x1F0), 6: (0x2F0, 0x1E0), 7: (0x3C0, 0x2C0), 8: (0x2A0, 0x1D0), 9: (0x380, 0x220),
        10: (0x300, 0x200), 11: (0x400, 0x2E0), 12: (0x3C0, 0x2C0)}
BASE_CHAR = 3          # character the library plans were made with (Yan-Yan)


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
    """(player speed, shot speed) of 2P now. ram is the 64KB from $100000"""
    ch, slowed = ram[0xD007], bool(ram[0x5978])
    return move_speed(ch, slowed), shot_speed(ch, slowed)


def read_tables(mem_read):
    """Re-read the tables from the P ROM (mem_read(addr, n) -> bytes, e.g. tss_sim.GameSim.u.mem_read). For checking they match the values above"""
    w = lambda a: int.from_bytes(bytes(mem_read(a, 2)), "big")
    move = {c: (w(MOVE_TABLE + c * 4), w(MOVE_TABLE + c * 4 + 2)) for c in range(N_CHARS)}
    shot = {c: (w(SHOT_TABLE + c * 4), w(SHOT_TABLE + c * 4 + 2)) for c in range(N_CHARS)}
    return move, shot
