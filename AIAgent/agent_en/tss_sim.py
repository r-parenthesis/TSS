#!/usr/bin/env python3
"""
Twinkle Star Sprites  lookahead (runs the game's own routines in a 68000 emulator)

There are many kinds of movement routines: zako formations, sent attacks, boss attacks, the reaper, chain explosions, and so on.
Instead of transcribing them one by one, the original routines in the P ROM are run with unicorn to obtain the state a few frames ahead.

  GameSim.predict_field(ram, frames, p2_input=..., p1_input=...)
      Advances the whole game logic (pre-processing of the main flow -> processing of all objects -> post-processing).
      Also reproduces newly appearing formations, zako destroyed by the player's shots, and chain explosions. 2P inputs can be given.
  GameSim.predict_run(ram, regs, frames, p2_input=..., p1_input=...)
      Also uses MAME's CPU registers (the C line from Lua) and continues the main flow from where the CPU stopped.
      Sent attacks (including extra attacks and boss attacks), and scenes where the main flow waits for the next frame midway
      during chain explosions, also proceed in the same order as the game. The most accurate (tss_p2_agent.py's predict_field
      uses this when registers are available).
  GameSim.predict(ram, frames)
      A light version that runs only the routines of boss-related objects (kinds 20-23).

Requirements:
    pip install unicorn
    twinspri.zip (reads the P ROM 224-p1.p1)
    neogeo.zip (optional. Reads the BIOS random table. Without it, only predictions of attacks that use random numbers drift)

Usage:
    sim = GameSim("twinspri.zip", "neogeo.zip")
    frames = sim.predict_field(ram, 30)    # ram: the 64KB of $100000-$10FFFF received from MAME
    # frames[t-1] = [(slot, kind, x, y, hp), ...]  objects on 2P's field t frames later
    frames = sim.predict_field(ram, 30, p2_input=lambda t: 8 | 16)   # when holding right and A

How it works:
    Loads the received RAM into the emulator and, for the boss-related slots (10-29) among the objects on 2P's field,
    repeats, as one frame, "call the routine at +$04 of each object in slot order", the same as the game's object processing.
    If a boss routine creates a new bullet, that bullet is also moved from the next frame.
    The player is assumed not to move unless me_path is given.
"""
import io
import math
import struct
import zipfile
from typing import Callable, List, Optional, Tuple

from unicorn import Uc, UcError, UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, UC_HOOK_MEM_UNMAPPED, UC_HOOK_CODE, UC_HOOK_INTR
from unicorn.m68k_const import (UC_CPU_M68K_M68000, UC_M68K_REG_A5, UC_M68K_REG_A6, UC_M68K_REG_A7, UC_M68K_REG_SR,
                                UC_M68K_REG_PC, UC_M68K_REG_D0, UC_M68K_REG_D1, UC_M68K_REG_D2, UC_M68K_REG_D3,
                                UC_M68K_REG_D4, UC_M68K_REG_D5, UC_M68K_REG_D6, UC_M68K_REG_D7, UC_M68K_REG_A0,
                                UC_M68K_REG_A1, UC_M68K_REG_A2, UC_M68K_REG_A3, UC_M68K_REG_A4)
_DREGS = (UC_M68K_REG_D0, UC_M68K_REG_D1, UC_M68K_REG_D2, UC_M68K_REG_D3,
          UC_M68K_REG_D4, UC_M68K_REG_D5, UC_M68K_REG_D6, UC_M68K_REG_D7)
_AREGS = (UC_M68K_REG_A0, UC_M68K_REG_A1, UC_M68K_REG_A2, UC_M68K_REG_A3,
          UC_M68K_REG_A4, UC_M68K_REG_A5, UC_M68K_REG_A6)
FRAME_WAIT = 0x00492A        # loop where the main flow waits for the next frame (cmp.w $206(a6),d0 / beq)

RAM_BASE = 0x100000
RAM_SIZE = 0x10000
A6 = 0x108000
P2_FIELD = 0x103400          # 30 object slots on 2P's field ($100 apart)
P2_PLAYER = 0x105900         # 2P's player
BOSS_SLOTS = range(10, 30)   # slots holding boss bodies, parts and bullets
STOP = 0xF00000              # address used to detect the return from a call


# ---------------------------------------------------------------------------
# unicorn (2.1)'s m68k does not execute the memory forms of the one-bit shift instructions (asr/asl/lsr/lsl/roxr/roxl/ror/rol)
# correctly (e.g. asr.w $c(a5) drops the sign like lsr. When an exploding zako's speed is negative it becomes
# $7Fxx, trips the game's "stop if the speed is $2000 or more" check, and processing stops there).
# So those instructions in the P ROM (list below; only places reachable as code) are replaced with A-line exception instructions,
# and when the exception occurs Python executes them correctly and advances to the next instruction. Unlike a per-instruction hook, normal speed is not reduced.
_MEMSHIFT_SITES = (
    0x029FB6, 0x029FDE, 0x02A0EE, 0x02A0F8, 0x02A276, 0x02A280, 0x02A442, 0x02A44C, 0x039FC0, 0x0502C2,
    0x0502C6, 0x06F6E0, 0x0895A8, 0x0895AC, 0x0895B0, 0x0895B4, 0x08A062, 0x08A066, 0x08A06A, 0x08A06E,
    0x08A072, 0x08FADA, 0x08FAFE, 0x08FB08, 0x08FB0A, 0x08FB0E, 0x08FB10, 0x08FB14, 0x08FB16, 0x08FB1A,
    0x08FB1C, 0x08FB20, 0x08FB22, 0x090F36, 0x098E8E, 0x098E92, 0x098E96, 0x098E9A, 0x098E9E, 0x09A194,
    0x09DA1A, 0x09DA7A, 0x09DA94, 0x09DAAE, 0x09DAB2, 0x09DAB6, 0x09DABA, 0x09DABE, 0x09DAC2, 0x09DAC6,
    0x09DACA, 0x09E2F0, 0x09E2F4, 0x09E2F8, 0x09E312, 0x09E316, 0x09E318, 0x09EA3C, 0x09EA56, 0x09EA5A,
    0x09EA5E, 0x09EABA, 0x09EAD4, 0x09EAD8, 0x09EADC, 0x09EAE0, 0x09EAE4, 0x09EAE8, 0x09EAEC, 0x09EAF0,
    0x09EAF4, 0x09EAF8, 0x09F352, 0x09F356, 0x09F35A, 0x09F35E, 0x09F362, 0x09F366, 0x09F36A, 0x09F36E,
    0x09FB7E, 0x0A03AC, 0x0A03C6, 0x0A03CA
)
_MS_D = [UC_M68K_REG_D0 + i for i in range(8)]
_MS_A = [UC_M68K_REG_A0 + i for i in range(8)]


def _memshift_exec(uc, addr, w):
    """Correctly execute the memory one-bit shift instruction w (at address addr) and advance PC to the next instruction"""
    e1, e2 = struct.unpack(">HH", uc.mem_read(addr + 2, 4))
    typ, left = (w >> 9) & 3, (w >> 8) & 1
    m, r = (w >> 3) & 7, w & 7
    n = 2
    if m == 2:
        ea = uc.reg_read(_MS_A[r])
    elif m == 3:
        ea = uc.reg_read(_MS_A[r]); uc.reg_write(_MS_A[r], (ea + 2) & 0xFFFFFFFF)
    elif m == 4:
        ea = (uc.reg_read(_MS_A[r]) - 2) & 0xFFFFFFFF; uc.reg_write(_MS_A[r], ea)
    elif m == 5:
        ea = uc.reg_read(_MS_A[r]) + (e1 - 0x10000 if e1 & 0x8000 else e1); n = 4
    elif m == 6:
        xr = (_MS_A if e1 & 0x8000 else _MS_D)[(e1 >> 12) & 7]
        xv = uc.reg_read(xr) & 0xFFFFFFFF
        if not e1 & 0x800:
            xv &= 0xFFFF
            if xv & 0x8000:
                xv -= 0x10000
        d8 = e1 & 0xFF
        if d8 & 0x80:
            d8 -= 0x100
        ea = uc.reg_read(_MS_A[r]) + xv + d8; n = 4
    elif r == 0:
        ea = e1 - 0x10000 if e1 & 0x8000 else e1; n = 4
    else:
        ea = e1 << 16 | e2; n = 6
    ea &= 0xFFFFFF
    v = struct.unpack(">H", uc.mem_read(ea, 2))[0]
    sr = uc.reg_read(UC_M68K_REG_SR)
    x = (sr >> 4) & 1
    vflag = 0
    if left:
        c = v >> 15
        if typ == 0:
            res = (v << 1) & 0xFFFF; vflag = ((v ^ res) >> 15) & 1
        elif typ == 1:
            res = (v << 1) & 0xFFFF
        elif typ == 2:
            res = ((v << 1) | x) & 0xFFFF
        else:
            res = ((v << 1) | c) & 0xFFFF
    else:
        c = v & 1
        if typ == 0:
            res = (v >> 1) | (v & 0x8000)
        elif typ == 1:
            res = v >> 1
        elif typ == 2:
            res = (v >> 1) | (x << 15)
        else:
            res = (v >> 1) | (c << 15)
    uc.mem_write(ea, struct.pack(">H", res))
    if typ != 3:
        x = c
    ccr = (x << 4) | ((res >> 15) << 3) | ((res == 0) << 2) | (vflag << 1) | c
    uc.reg_write(UC_M68K_REG_SR, (sr & 0xFFE0) | ccr)
    uc.reg_write(UC_M68K_REG_PC, addr + n)


def _memshift_install(u):
    """Replace the listed instructions with A-line exception instructions ($Axxx) and execute them correctly in the exception hook"""
    orig = {}
    for a in _MEMSHIFT_SITES:
        w = struct.unpack(">H", u.mem_read(a, 2))[0]
        if (w & 0xF8C0) != 0xE0C0:      # do not replace if the P ROM is a different version
            continue
        orig[a] = w
        u.mem_write(a, b"\xA0\x00")

    def _intr(uc, intno, ud):
        # On an A-line exception (number 10), execute correctly only at the replaced addresses.
        # Other exceptions (which the game never raises itself) stop immediately (so as not to loop on the same instruction)
        pc = uc.reg_read(UC_M68K_REG_PC)
        w = orig.get(pc) if intno == 10 else None
        if w is None:
            ud_faults[0] += 1
            uc.emu_stop()
            return
        _memshift_exec(uc, pc, w)
    ud_faults = [0]
    u.hook_add(UC_HOOK_INTR, _intr)
    return orig, ud_faults


def _p1_to_cpu(raw: bytes) -> bytes:
    """Put 224-p1.p1 (2MB, byte-swapped) into the order seen by the CPU"""
    b = bytearray(len(raw))
    b[0::2], b[1::2] = raw[1::2], raw[0::2]
    return bytes(b[0x100000:] + b[:0x100000])


def _read_zip(path: str, name: str) -> bytes:
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.lower() == name.lower():
                return z.read(n)
    raise FileNotFoundError(f"{name} not in {path}")


class GameSim:
    # Buttons added to 2P's input every frame (0: none. The same as tss_fastsim.FastSim.p2_or)
    p2_or = 0

    def __init__(self, rom_zip: str, bios_zip: Optional[str] = None, bios_name: str = "sp-s2.sp1"):
        p = _p1_to_cpu(_read_zip(rom_zip, "224-p1.p1"))
        u = self.u = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        u.ctl_set_cpu_model(UC_CPU_M68K_M68000)
        u.mem_map(0x000000, 0x100000); u.mem_write(0, p[:0x100000])
        u.mem_map(RAM_BASE, RAM_SIZE)
        u.mem_map(0x200000, 0x100000); u.mem_write(0x200000, p[0x100000:])
        u.mem_map(0x300000, 0x100000)            # I/O and VRAM registers (writes are discarded)
        u.mem_map(0x400000, 0x2000)              # palette
        u.mem_map(0xC00000, 0x20000)             # BIOS (all calls return without doing anything)
        u.mem_write(0xC00000, b"\x4e\x75" * 0x10000)
        u.mem_map(0xD00000, 0x10000)
        u.mem_map(STOP, 0x10000)                 # return target and stack for calls
        u.mem_write(STOP, b"\x4e\x71" * 8)
        self.memshift_sites, self.exceptions = _memshift_install(u)   # work around unicorn's instruction bug
        # BIOS sin table ($C04000, 256 entries): round(65536*|sin(i*pi/128)|). The BIOS table has quirks, though:
        # entries 64 and 192 are 1, 94/222 are 48634, 110/238 are 26580 (made the same as the real BIOS)
        sin_tab = [min(65535, round(65536 * abs(math.sin(i * math.pi / 128)))) for i in range(256)]
        for i, v in ((64, 1), (192, 1), (94, 48634), (222, 48634), (110, 26580), (238, 26580)):
            sin_tab[i] = v
        u.mem_write(0xC04000, b"".join(struct.pack(">H", v) for v in sin_tab))
        # BIOS random table ($C04200, 256 bytes)
        rng = None
        if bios_zip:
            try:
                b = _read_zip(bios_zip, bios_name)
                sw = bytearray(len(b)); sw[0::2], sw[1::2] = b[1::2], b[0::2]
                rng = bytes(sw[0x4200:0x4300])
                u.mem_write(0xC04000, bytes(sw[0x4000:0x4200]))      # the sin table also uses the real BIOS
            except (FileNotFoundError, KeyError, zipfile.BadZipFile):
                rng = None
        if rng is None:
            import random
            r = list(range(256)); random.Random(1).shuffle(r); rng = bytes(r)
        u.mem_write(0xC04200, rng)
        # ROM areas (fixed and banked P ROM areas, BIOS) are write-protected. On real hardware writes are ignored, but
        # unicorn lets them through, and when looking ahead from a broken state (e.g. CPU inside the BIOS) the ROM gets rewritten and
        # all later lookaheads go wrong (the cause of the hits in the 2026-12-02 test play). With protection, lookahead stops at that write
        from unicorn import UC_PROT_READ, UC_PROT_EXEC
        for addr, size in ((0x000000, 0x100000), (0x200000, 0x100000), (0xC00000, 0x20000)):
            u.mem_protect(addr, size, UC_PROT_READ | UC_PROT_EXEC)
        self.faults = 0
        self.waits = 0
        # Maximum instructions per frame executed by predict_run (cut off at frames times this).
        # In records of matches, the results did not change even with 50,000. Prevents running for a long time when the main flow
        # does not advance, e.g. at scene changes
        self.max_insn_per_frame = 300000
        self.record_boxes = False     # if True, keep the hitboxes of each lookahead frame in last_boxes
        self._boxes = []
        self.last_boxes = []          # [{slot: (ylo, yhi, xlo, xhi) or None, ..., "me": 2P player's box,
                                      #   "coin": coin (same as coin()), "bombs": 2P's bombs, "life": 2P's life, "pstate": 2P player state $105940 (5 = knocked back, 6 = stunned)}, ...]
        self.last_player_path = []    # 2P player's position after each lookahead frame [(x, y), ...]
        # Stop on entering the "wait for the next frame" routine ($0048EA) (called e.g. at scene changes.
        # Inside the emulator the next frame never comes, so it would loop forever)
        def _wait_hook(uc, addr, size, ud):
            self.waits += 1
            uc.emu_stop()
        self._wait_hook_handle = u.hook_add(UC_HOOK_CODE, _wait_hook, begin=0x0048EA, end=0x0048EA)
        # frame boundary hook used by the method that runs the main flow as is (predict_run)
        self._run = None
        def _frame_hook(uc, addr, size, ud):
            r = self._run
            if r is None:
                return
            if r["t"] > 0 or not r["first"]:
                # one frame of logic is done
                r["out"].append(self.field_objects(r["kinds"]))
                r["ppos"].append(self.player_pos())
                self._record_boxes(r["out"][-1])
                if len(r["out"]) >= r["frames"]:
                    uc.emu_stop()
                    return
            r["first"] = False
            r["t"] += 1
            self._next_frame(r["t"], r["p1"], r["p2"], r["prev"])
        u.hook_add(UC_HOOK_CODE, _frame_hook, begin=FRAME_WAIT, end=FRAME_WAIT)

    # call the routine of one object
    def _call(self, obj: int):
        u = self.u
        routine = struct.unpack(">I", u.mem_read(obj + 4, 4))[0]
        if not (0x400 <= routine < 0x100000 or 0x200000 <= routine < 0x300000):
            return
        sp = STOP + 0xFF00
        u.mem_write(sp, struct.pack(">I", STOP))
        u.reg_write(UC_M68K_REG_SR, 0x2700)
        u.reg_write(UC_M68K_REG_A7, sp)
        u.reg_write(UC_M68K_REG_A6, A6)
        u.reg_write(UC_M68K_REG_A5, obj)
        try:
            u.emu_start(routine, STOP, count=200000)
        except UcError:
            self.faults += 1

    # advance by one the values the game's main flow advances every frame (frame count, random position, etc.)
    _LONG_COUNTERS = (0x108204, 0x108208, 0x10820C, 0x108220, 0x108224)
    _BYTE_COUNTERS = (0x10B924, 0x10BB0B)

    def _tick(self):
        """Advance by one the values the main flow and the vertical blank interrupt advance every frame"""
        u = self.u
        for a in self._LONG_COUNTERS:
            v = struct.unpack(">I", u.mem_read(a, 4))[0]
            u.mem_write(a, struct.pack(">I", (v + 1) & 0xFFFFFFFF))
        for a in self._BYTE_COUNTERS:
            v = bytes(u.mem_read(a, 1))[0]
            u.mem_write(a, bytes([(v + 1) & 0xFF]))

    def _call_addr(self, addr: int, a5: int = 0):
        """Call the routine at address addr (a6 = $108000)"""
        u = self.u
        if not (0x400 <= addr < 0x100000 or 0x200000 <= addr < 0x300000):
            return
        sp = STOP + 0xFF00
        u.mem_write(sp, struct.pack(">I", STOP))
        u.reg_write(UC_M68K_REG_SR, 0x2700)
        u.reg_write(UC_M68K_REG_A7, sp)
        u.reg_write(UC_M68K_REG_A6, A6)
        u.reg_write(UC_M68K_REG_A5, a5)
        try:
            u.emu_start(addr, STOP, count=2000000)
        except UcError:
            self.faults += 1

    def game_frame(self):
        """Run one frame of game logic (the logic part of the main flow from $00D3E0).
        Advances the random position etc., then pre-processing ($10B930) -> processing of all objects ($002238) -> post-processing ($10B934)."""
        self._tick()
        pre = struct.unpack(">I", self.u.mem_read(0x10B930, 4))[0]
        if pre:
            self._call_addr(pre)
        self._call_addr(0x002238)
        post = struct.unpack(">I", self.u.mem_read(0x10B934, 4))[0]
        if post:
            self._call_addr(post)

    def hitbox(self, obj: int) -> Optional[Tuple[int, int, int, int]]:
        """Hitbox (ylo, yhi, xlo, xhi) of the current sprite of the object (at address obj), relative to the object's position. None if none.
        Same calculation as Lua's hitbox() (sprite list table $040000, the 8 bytes just before each sprite)."""
        u = self.u
        fid, = struct.unpack(">H", u.mem_read(obj + 0x08, 2))
        p, = struct.unpack(">I", u.mem_read(0x040000 + fid, 4))
        if p < 8 or p >= 0x300000:
            return None
        f8, f6, f4, f2 = struct.unpack(">hhhh", u.mem_read(p - 8, 8))
        if f2 == 0 and f4 == 0 and f6 == 0 and f8 == 0:
            return None
        y1, y2 = -f2, -f6
        if bytes(u.mem_read(obj + 0x21, 1))[0] >= 0x80:
            x1, x2 = -f8, -f4
        else:
            x1, x2 = f4, f8
        return (min(y1, y2), max(y1, y2), min(x1, x2), max(x1, x2))

    def _record_boxes(self, objs):
        """When record_boxes is True, append the boxes of the player and objects for that frame to last_boxes"""
        if not self.record_boxes:
            return
        d = {s: self.hitbox(P2_FIELD + s * 0x100) for s, *_ in objs}
        d["me"] = self.hitbox(P2_PLAYER)
        d["coin"] = self.coin()
        d["bombs"] = bytes(self.u.mem_read(0x10D021, 1))[0]
        d["life"] = bytes(self.u.mem_read(0x10D014, 1))[0]
        d["pstate"] = bytes(self.u.mem_read(0x105940, 1))[0]
        self._boxes.append(d)

    def coin(self):
        """2P's coin (slot 31). (x, y, state, face, type), or None.
        state 1 = collectable (moves diagonally, bounces off walls), 2 = being carried. face 0 points / 1 bomb / 2 star. type 1 = bomb coin"""
        b = bytes(self.u.mem_read(P2_FIELD + 31 * 0x100, 0x70))
        if not b[0x28]:
            return None
        y, x = struct.unpack(">HH", b[0:4])
        return (x, y, b[0x40], b[0x65], b[0x63])

    def field_objects(self, kinds=None) -> List[Tuple[int, int, int, int, int]]:
        """Objects on 2P's field [(slot, kind, x, y, hp), ...] (only those kinds if kinds is given)"""
        out = []
        blk = bytes(self.u.mem_read(P2_FIELD, 30 * 0x100))
        for i in range(30):
            o = i * 0x100
            if blk[o + 0x28] and (kinds is None or blk[o + 0x7B] in kinds):
                y, x = struct.unpack(">HH", blk[o:o + 4])
                out.append((i, blk[o + 0x7B], x, y, blk[o + 0x90]))
        return out

    def predict_field(self, ram: bytes, frames: int, kinds=None,
                      p2_input: Optional[Callable[[int], int]] = None,
                      p1_input: Optional[Callable[[int], int]] = None):
        """Advance the whole game logic by frames frames and return the objects on 2P's field for each frame.

        Zako formations (including newly appearing ones), sent attacks, bosses, the reaper, chain explosions, and the player's movement and
        shots all move by the game's own routines.
        p2_input(t) / p1_input(t): pad input at frame t (1..frames) (bits 1=up 2=down 4=left 8=right
            16=A 32=B, the same order as the agent's A <bits>). If omitted, nothing is pressed.
        Returns: [list of objects at t=1, ...]. Each list is [(slot, kind, x, y, hp), ...].
                2P player's position can be read with self.player_pos() (after each frame)."""
        u = self.u
        if self.p2_or:
            fn0, mask = p2_input, self.p2_or
            p2_input = lambda t: (fn0(t) if fn0 else 0) | mask
        u.mem_write(RAM_BASE, ram)
        prev = {1: ram[0xFD96], 2: ram[0xFD9C]}
        res = []
        ppos = []
        self._boxes = []
        for t in range(1, frames + 1):
            for side, fn, base in ((1, p1_input, 0x10FD94), (2, p2_input, 0x10FD9A)):
                cur = (fn(t) if fn else 0) & 0xFF
                # BIOS input values: +1 previous frame, +2 currently pressed, +3 newly pressed
                u.mem_write(base + 1, bytes([prev[side], cur, cur & ~prev[side] & 0xFF]))
                prev[side] = cur
            self.game_frame()
            res.append(self.field_objects(kinds))
            ppos.append(self.player_pos())
            self._record_boxes(res[-1])
        self.last_player_path = ppos
        self.last_boxes = self._boxes
        return res

    def _next_frame(self, t, p1_input, p2_input, prev):
        """What the vertical blank interrupt does: increment the frame count ($108204) and the BIOS updates the pad input"""
        u = self.u
        v = struct.unpack(">I", u.mem_read(0x108204, 4))[0]
        u.mem_write(0x108204, struct.pack(">I", (v + 1) & 0xFFFFFFFF))
        for side, fn, base in ((1, p1_input, 0x10FD94), (2, p2_input, 0x10FD9A)):
            cur = (fn(t) if fn else 0) & 0xFF
            u.mem_write(base + 1, bytes([prev[side], cur, cur & ~prev[side] & 0xFF]))
            prev[side] = cur

    def predict_run(self, ram: bytes, regs, frames: int, kinds=None,
                    p2_input: Optional[Callable[[int], int]] = None,
                    p1_input: Optional[Callable[[int], int]] = None):
        """From MAME's CPU state (regs) and RAM, run the main flow as is and advance frames frames.

        Scenes where the game calls "wait for the next frame" midway (chain explosions, fever effects, etc.) also
        proceed in the same order as the game. Each time the main flow reaches the loop that waits for the next frame ($00492A) counts as one frame.
        regs: 18 values (d0..d7, a0..a6, sp, sr, pc) (the C line sent from Lua).
        Return value is the same as predict_field. 2P player's position after each frame goes into self.last_player_path.
        """
        u = self.u
        if self.p2_or:
            fn0, mask = p2_input, self.p2_or
            p2_input = lambda t: (fn0(t) if fn0 else 0) | mask
        u.mem_write(RAM_BASE, ram)
        d, a, sp, sr, pc = regs[0:8], regs[8:15], regs[15], regs[16], regs[17]
        u.reg_write(UC_M68K_REG_SR, sr | 0x2000)
        u.reg_write(UC_M68K_REG_A7, sp)
        for r, v in zip(_DREGS, d):
            u.reg_write(r, v & 0xFFFFFFFF)
        for r, v in zip(_AREGS, a):
            u.reg_write(r, v & 0xFFFFFFFF)
        self._boxes = []
        self._run = {"t": 0, "first": (pc in (FRAME_WAIT, FRAME_WAIT + 4)), "frames": frames, "kinds": kinds, "out": [], "ppos": [],
                     "p1": p1_input, "p2": p2_input,
                     # input of the previous frame is the buttons held at the snapshot (the BIOS "currently pressed" value)
                     "prev": {1: ram[0xFD96], 2: ram[0xFD9C]}}
        try:
            u.hook_del(self._wait_hook_handle)          # in this method the "wait for the next frame" routine runs normally too
            u.emu_start(pc, 0xFFFFFFFF, count=self.max_insn_per_frame * max(1, frames))
        except UcError:
            self.faults += 1
        finally:
            def _wait_hook(uc, addr, size, ud):
                self.waits += 1
                uc.emu_stop()
            self._wait_hook_handle = u.hook_add(UC_HOOK_CODE, _wait_hook, begin=0x0048EA, end=0x0048EA)
        r, self._run = self._run, None
        self.last_player_path = r["ppos"]
        self.last_boxes = self._boxes
        return r["out"]

    def player_pos(self) -> Tuple[int, int]:
        """2P player's position (x, y)"""
        y, x = struct.unpack(">HH", self.u.mem_read(P2_PLAYER, 4))
        return x, y

    def _snapshot(self, kinds=(20, 21, 22, 23)) -> List[Tuple[int, int, int, int]]:
        out = []
        blk = bytes(self.u.mem_read(P2_FIELD, 30 * 0x100))
        for i in BOSS_SLOTS:
            o = i * 0x100
            if blk[o + 0x28] and blk[o + 0x7B] in kinds:
                y, x = struct.unpack(">HH", blk[o:o + 4])
                out.append((i, blk[o + 0x7B], x, y))
        return out

    def predict(self, ram: bytes, frames: int,
                me_path: Optional[Callable[[int], Tuple[int, int]]] = None) -> List[List[Tuple[int, int, int, int]]]:
        """Advance frames frames from ram (64KB from $100000) and return the boss-related objects for each frame"""
        u = self.u
        u.mem_write(RAM_BASE, ram)
        res = []
        for t in range(1, frames + 1):
            self._tick()
            if me_path:
                x, y = me_path(t - 1)
                u.mem_write(P2_PLAYER, struct.pack(">HH", y & 0xFFFF, x & 0xFFFF))
            for i in BOSS_SLOTS:
                obj = P2_FIELD + i * 0x100
                hdr = bytes(u.mem_read(obj + 0x28, 1))
                if hdr[0] == 0:
                    continue
                kind = bytes(u.mem_read(obj + 0x7B, 1))[0]
                if kind < 20 or kind > 23:
                    continue
                self._call(obj)
            res.append(self._snapshot())
        return res


# keep the old name usable too
BossSim = GameSim
