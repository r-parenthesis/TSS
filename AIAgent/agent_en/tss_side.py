"""Swapped view for running on 1P (tss_p2_agent.lua with CONFIG.side = 1 or "both")

The agent (tss_p2_agent.py, tss_perfect_play.py, the plan library, the simulator) is written with 2P's addresses and
coordinates. The game is almost symmetric between 1P and 2P, and so is the RAM layout (docs/ram_map.md), so when running
on 1P, the agent is given a "view" of RAM with 1P and 2P swapped. The agent keeps thinking it is 2P, and the simulator runs
the game's code as is on the swapped RAM (from the game's point of view, a match with 1P and 2P swapped).

What is swapped:
- object slots: 1P $100000-$1033FF <-> 2P $103400-$1067FF (2P = 1P + $3400)
- per-player values: 1P $10C000-$10CFFF <-> 2P $10D000-$10DFFF (2P = 1P + $1000)
- BIOS pad input: 1P $10FD94-$10FD99 <-> 2P $10FD9A-$10FD9F
- X coordinates (X on 2P's field = X on 1P's field + $4800): objects' +$02 (X), +$14, +$4A (target X), +$64, +$8C,
  per-player values $xB00-$xBF8 (table every 8 bytes), $xC0C, and +$0A of the formation groups ($xD0A, $xD2A, $xD4A, $xD6A).
  Chosen by checking, in recorded matches, which fields fall in 1P's field range on 1P and in 2P's field range on 2P
- pointers (long): objects' +$70 (points to the group list $10CD00 / $10DD00), +$74 (points to an object), and +$04 of the
  formation group list ($xD04, $xD24, $xD44, $xD64; points to an object). Limited to fields that always hold a pointer in
  recorded matches (values in other fields sometimes happen to look like addresses)
- the owner values of objects +$34, +$79, +$A0 (1 = 1P, 2 = 2P) and the global value $10BA14 (1 / 2). Found by searching the
  P ROM for the comparisons that decide whether to add the X offset $4800 (cmpi.b #1, $34(a5) etc.)
- not swapped: the per-player value $x008 (the player number of that block: 1P 0 / 2P 1)
- CPU register values pointing into the ranges above
- only extra attacks still flying in (kind 12) are mirrored about the target X instead of translated (_approaching)

The Lua sends 1P's S, O and K lines converted to 2P's coordinates, and tells Python it is on 1P with the first M line.
Only then does tss_p2_agent.py swap the received RAM and registers here, and fix the addresses of W lines with swap_addr.
In recorded matches, running the simulator 30 frames from the RAM as is and from the swapped RAM matched in life for 53/56
and in the player for 49/56 positions (mismatches are e.g. positions where 1P and 2P draw random numbers in a different order).

Swapping twice gives the original (swap_ram(swap_ram(r)) == r).
"""
import struct
from typing import Optional, Sequence, Tuple

OBJ_SPAN = 0x3400               # distance between 1P's and 2P's object slots
SIDE_SPAN = 0x1000              # distance between 1P's and 2P's per-player values
XOFS = 0x4800                   # X on 2P's field - X on 1P's field
OBJ_X = (0x02, 0x14, 0x4A, 0x64)      # always shifted (wraps at $10000; sent attacks fly in with X of the opponent's field)
OBJ_X_ABS = (0x8C,)                    # shifted only when it looks like an absolute coordinate (+$8C of boss debris is an offset from the boss. P ROM $034EF2)
# Coin object slot (1P $101F00 / 2P $105300). +$64 holds the animation table index (+$65) etc., not X.
# Shifting it broke the index, the lookahead stopped (out-of-range read) at the frame the animation advanced, and hits
# after that were not seen (2026-12-06: why reaper hits were not predicted on the 1P side; P ROM $023808-$02381A).
# For the coin, only X (+$02) is shifted
COIN_SLOT = 0x1F00
COIN_X = (0x02,)
# range of values that look like absolute coordinates (1P). 2P: + $4800
X_LO, X_HI = 0x2000, 0xA000
SIDE_X = tuple(range(0xB00, 0xC00, 8)) + (0xC0C, 0xD0A, 0xD2A, 0xD4A, 0xD6A)
OWNERS = (0x34, 0x79, 0xA0)       # owner values of objects (1 = 1P, 2 = 2P). The game uses them to choose the X offset ($4800) and the per-player block
GLOBAL_OWNERS = (0xBA14,)       # global values holding 1 / 2 ($10BA14: alternates between 1 and 2 every frame)
SIDE_KEEP = (0x008,)            # $x008: player number of that block (1P 0, 2P 1). The game uses it to decide the X offset etc.
BIOS1, BIOS2, BIOS_LEN = 0xFD94, 0xFD9A, 6
RAM_BASE = 0x100000


def _swap_ptr(v: int) -> int:
    """Move a pointer ($10xxxx address) to the same place on the other side. Unchanged if out of range"""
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


# Extra attacks still flying in from the opponent's field (kind 12, +$90 = 1) enter 1P from the right and 2P from the left,
# and the check whether they reached the target X +$4A changes direction by the receiver (+$A0) (P ROM $031DBA). Only this part
# is mirrored between 1P and 2P and cannot be expressed by translation (translated, it would arrive immediately). So it is
# mirrored about the target X (X' = T' - (X - T), negating the horizontal speed). The time and place of reaching the target
# column match.
# Normal / reverse attacks (10, 11) are also mirrored until they cross the screen center $9000 ($03111A), but mirroring cannot
# match both the time of crossing the center and the time of reaching the target column; in recorded matches, translation
# gave the better lookahead.
def _approaching(r, o) -> bool:
    return r[o + 0x7B] == 12 and r[o + 0x90] == 1 and struct.unpack_from(">H", r, o + 0x4A)[0] != 0


def _mirror_flight(r: bytearray, o: int, d: int):
    t = struct.unpack_from(">H", r, o + 0x4A)[0]          # target X on the original side
    for f in (0x02, 0x64):
        v = struct.unpack_from(">H", r, o + f)[0]
        struct.pack_into(">H", r, o + f, (2 * t + d - v) & 0xFFFF)
    for f in (0x0E, 0x68):
        v = struct.unpack_from(">h", r, o + f)[0]
        struct.pack_into(">h", r, o + f, max(-0x7FFF, min(0x7FFF, -v)))


def swap_ram(ram: bytes) -> bytes:
    """Swap 1P and 2P in RAM (the 64KB of $100000-$10FFFF)"""
    r = bytearray(ram)
    o1, o2 = bytes(r[0:OBJ_SPAN]), bytes(r[OBJ_SPAN:2 * OBJ_SPAN])
    r[0:OBJ_SPAN], r[OBJ_SPAN:2 * OBJ_SPAN] = o2, o1
    s1, s2 = bytes(r[0xC000:0xD000]), bytes(r[0xD000:0xE000])
    r[0xC000:0xD000], r[0xD000:0xE000] = s2, s1
    for f in SIDE_KEEP:                        # values that tell the block's owner are not swapped
        r[0xC000 + f], r[0xD000 + f] = s1[f], s2[f]
    b1, b2 = bytes(r[BIOS1:BIOS1 + BIOS_LEN]), bytes(r[BIOS2:BIOS2 + BIOS_LEN])
    r[BIOS1:BIOS1 + BIOS_LEN], r[BIOS2:BIOS2 + BIOS_LEN] = b2, b1
    # X coordinates: -$4800 for what moved to 1P (originally 2P), +$4800 for what moved to 2P (originally 1P)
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
                if f == 0x4A and v == 0:        # no target X (0): keep 0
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
    """Move 68000 register values (d0..d7, a0..a6, sp, sr, pc) that point into the swapped ranges to the other side"""
    if regs is None:
        return None
    r = list(regs)
    for i in range(15):
        r[i] = _swap_ptr(r[i] & 0xFFFFFFFF)
    return tuple(r)


def swap_addr(a: int) -> int:
    """Move a byte address ($10xxxx) to the same place on the other side (for W lines)"""
    if RAM_BASE <= a < RAM_BASE + 2 * OBJ_SPAN:
        return a + OBJ_SPAN if a < RAM_BASE + OBJ_SPAN else a - OBJ_SPAN
    if 0x10C000 <= a < 0x10E000:
        return a + SIDE_SPAN if a < 0x10D000 else a - SIDE_SPAN
    if 0x10FD94 <= a < 0x10FDA0:
        return a + 6 if a < 0x10FD9A else a - 6
    return a
