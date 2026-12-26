#!/usr/bin/env python3
"""
Twinkle Star Sprites  fast lookahead (used the same way as tss_sim.GameSim)

tss_sim.GameSim runs the 68000 with unicorn and handles frame boundaries and hitbox recording in Python.
This FastSim does them in the C extension module _tss_fastsim (68000 execution by Musashi).
Memory mapping, frame boundaries, how inputs are given, and return values are the same as GameSim.

    from tss_fastsim import FastSim
    sim = FastSim("twinspri.zip", "neogeo.zip")
    frames = sim.predict_run(ram, regs, 24, p2_input=lambda t: 8)

Available (same as GameSim):
    predict_run / predict_field / predict / hitbox / coin / field_objects / player_pos /
    record_boxes / last_boxes / last_player_path / faults / waits / max_insn_per_frame /
    u.mem_read / u.mem_write / u.reg_read (accepts unicorn register numbers)

Build: python3 setup_fastsim.py build_ext --inplace
"""
import math
import struct
from typing import Callable, List, Optional, Tuple

import _tss_fastsim

FRAME_WAIT = 0x00492A
RAM_BASE = 0x100000
RAM_SIZE = 0x10000
A6 = 0x108000
P2_FIELD = 0x103400
P2_PLAYER = 0x105900
BOSS_SLOTS = range(10, 30)
STOP = 0xF00000

# unicorn m68k register number -> index in get_regs() (d0..d7, a0..a6, sp, sr, pc)
_UC_TO_IDX = {9 + i: i for i in range(8)}
_UC_TO_IDX.update({1 + i: 8 + i for i in range(7)})
_UC_TO_IDX.update({8: 15, 17: 16, 18: 17})


def _p1_to_cpu(raw: bytes) -> bytes:
    b = bytearray(len(raw))
    b[0::2], b[1::2] = raw[1::2], raw[0::2]
    return bytes(b[0x100000:] + b[:0x100000])


def _read_zip(path: str, name: str) -> bytes:
    import zipfile
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if n.lower() == name.lower():
                return z.read(n)
    raise FileNotFoundError(f"{name} not in {path}")


class _U:
    """The part of unicorn's Uc that other files use (mem_read / mem_write / reg_read / reg_write)"""

    def __init__(self, core):
        self._c = core

    def mem_read(self, addr: int, n: int) -> bytearray:
        return self._c.mem_read(addr, n)

    def mem_write(self, addr: int, data) -> None:
        self._c.mem_write(addr, bytes(data))

    def reg_read(self, reg: int) -> int:
        return self._c.get_regs()[_UC_TO_IDX[reg]]

    def reg_write(self, reg: int, value: int) -> None:
        self._c.set_reg(_UC_TO_IDX[reg], value & 0xFFFFFFFF)


# Routines that exist only for drawing the screen; skipped in the lookahead (an RTS is placed at the entry; 2026-12-04).
# They take about 60% of the 68000 instructions of one in-game frame (the ones added on 2026-12-09 take about 30% of the rest);
# skipping them does not change 2P's field objects, player, hitboxes, coin, bomb count or life (README_fastsim.md, "Skipping the display routines").
SKIP_DISPLAY = (
    0x0021B0,   # sort objects into drawing order (the list at $108500)
    0x00307A,   # sprite display (writes to the video hardware at $3C0000)
    0x002FE8,   # transfer to the text layer (FIX)
    0x004744,   # color calculation (color tables from $109000)
    # added on 2026-12-09 (one lookahead frame goes from about 7,700 to about 5,600 instructions)
    0x01AB5C,   # each player's status display (display fields $10C015, $10C060- / $10D015, $10D060-, $10BB70-, text layer)
    0x0051B6,   # write the background layers' scroll values to the video hardware (shared part of $0051A8 / $0051AE / $0051B4)
    0x01780A,   # advance the background scroll and draw the newly visible part ($108200- display positions, $004A3C / $004A30)
    0x00CDDC,   # write a string to the text layer
    0x00C358,   # credit display (called from the "wait for the next frame" routine $0048EA)
    0x00C48E,   # same as above
)


def _or_input(fn, mask):
    """2P input fn (function, integer sequence, integer or None) with the buttons in mask added every frame (FastSim.p2_or)"""
    if not mask:
        return fn
    if fn is None:
        return mask
    if isinstance(fn, int):
        return fn | mask
    if callable(fn):
        return lambda t: fn(t) | mask
    return [b | mask for b in fn]


class FastSim:
    def __init__(self, rom_zip: str, bios_zip: Optional[str] = None, bios_name: str = "sp-s2.sp1",
                 skip_display: bool = True, hle: bool = True, dec: bool = True):
        p = _p1_to_cpu(_read_zip(rom_zip, "224-p1.p1"))
        c = self.core = _tss_fastsim.Core()
        # same mapping as GameSim
        for addr, size in ((0x000000, 0x100000), (RAM_BASE, RAM_SIZE), (0x200000, 0x100000), (0x300000, 0x100000),
                           (0x400000, 0x2000), (0xC00000, 0x20000), (0xD00000, 0x10000), (STOP, 0x10000)):
            c.map(addr, size)
        # Writes by the game to ROM areas (fixed and banked P ROM areas, BIOS) are ignored, as on real hardware.
        # Otherwise, a lookahead from a broken state (e.g. the CPU inside the BIOS) would overwrite ROM and
        # every later lookahead would go wrong (the cause of a hit in the 2026-12-02 test play)
        for addr, size in ((0x000000, 0x100000), (0x200000, 0x100000), (0xC00000, 0x20000)):
            c.map_readonly(addr, size)
        c.mem_write(0, p[:0x100000])
        c.mem_write(0x200000, p[0x100000:])
        c.mem_write(0xC00000, b"\x4e\x75" * 0x10000)       # BIOS calls return immediately
        self.skip_display = skip_display
        if skip_display:
            for a in SKIP_DISPLAY:
                c.mem_write(a, b"\x4e\x75")                   # RTS
        # Fast-forward uneventful iterations of small loops in C (fastsim_src/fs_hle.c; 2026-12-23; same results).
        # Also works with an old _tss_fastsim (without hle)
        if hasattr(c, "hle"):
            c.hle = hle
        # Decode the instructions once and run them from that table (fastsim_src/fs_dec.c, 2026-12-26; the results are the same).
        # Old builds (without dec) also work. In builds that cannot use it (MSVC etc.), dec stays False even if set to True
        if hasattr(c, "dec"):
            c.dec = dec
        c.mem_write(STOP, b"\x4e\x71" * 8)
        sin_tab = [min(65535, round(65536 * abs(math.sin(i * math.pi / 128)))) for i in range(256)]
        for i, v in ((64, 1), (192, 1), (94, 48634), (222, 48634), (110, 26580), (238, 26580)):
            sin_tab[i] = v
        c.mem_write(0xC04000, b"".join(struct.pack(">H", v) for v in sin_tab))
        rng = None
        if bios_zip:
            try:
                import zipfile
                b = _read_zip(bios_zip, bios_name)
                sw = bytearray(len(b)); sw[0::2], sw[1::2] = b[1::2], b[0::2]
                rng = bytes(sw[0x4200:0x4300])
                c.mem_write(0xC04000, bytes(sw[0x4000:0x4200]))
            except (FileNotFoundError, KeyError, zipfile.BadZipFile):
                rng = None
        if rng is None:
            import random
            r = list(range(256)); random.Random(1).shuffle(r); rng = bytes(r)
        c.mem_write(0xC04200, rng)
        if hasattr(c, "prepare"):
            c.prepare()                                       # build the table now (so that the first lookahead is not slow)
        self.u = _U(c)
        self.max_insn_per_frame = 300000
        # states that never reach the first frame boundary (2026-12-09): (ram, regs, instructions run without reaching it).
        # When a lookahead from such a state spun up to its instruction cap, a later lookahead from the same state with
        # the same or a smaller cap returns the same result (not even one frame advances) right away
        self._stuck = None
        self.stuck_skips = 0
        self.record_boxes = False
        self.last_boxes = []
        self.last_player_path = []
        self.memshift_sites = {}            # compatibility with GameSim (not needed with Musashi)
        self.exceptions = [0]

    # values with the same names as GameSim
    @property
    def faults(self) -> int:
        return self.core.faults

    @faults.setter
    def faults(self, v: int):
        self.core.faults = v

    @property
    def waits(self) -> int:
        return self.core.waits

    @waits.setter
    def waits(self, v: int):
        self.core.waits = v

    @property
    def rom_writes(self) -> int:
        """Number of ignored writes to ROM"""
        return self.core.rom_writes

    def hitbox(self, obj: int):
        return self.core.hitbox(obj)

    def coin(self):
        return self.core.coin()

    def field_objects(self, kinds=None):
        return self.core.field_objects(kinds)

    def player_pos(self) -> Tuple[int, int]:
        y, x = struct.unpack(">HH", bytes(self.core.mem_read(P2_PLAYER, 4)))
        return x, y

    # Inputs may be given as integer sequences or integers, and stop_on_hit is available (not in tss_sim.GameSim)
    FAST_INPUTS = True

    # Buttons added to 2P's input every frame (0: none). While the orb charge (tss_orb_charge) holds A during a plan, the plan's
    # lookahead (whose input does not press A) also treats A as held (a release would fire a charged shot only in the lookahead)
    p2_or = 0

    def predict_run(self, ram: bytes, regs, frames: int, kinds=None,
                    p2_input: Optional[Callable[[int], int]] = None,
                    p1_input: Optional[Callable[[int], int]] = None, stop_on_hit: bool = False):
        """Same as GameSim.predict_run. p2_input / p1_input accept, besides functions, integer sequences (in order t = 1..)
        and integers (the same value throughout). With sequences or integers, Python is not called during the lookahead, so it is faster.
        stop_on_hit: stop at the frame where 2P's life ($10D014) decreases (the return value lists frames up to that frame)"""
        c = self.core
        p2_input = _or_input(p2_input, self.p2_or)
        cap = self.max_insn_per_frame * max(1, frames)
        if self._stuck_hit(ram, regs, cap):
            self.last_player_path, self.last_boxes = [], []
            return []
        c.mem_write(RAM_BASE, bytes(ram))
        out, ppos, boxes, _ = c.run(tuple(regs), frames, kinds, p2_input, p1_input, ram[0xFD96], ram[0xFD9C],
                                    self.max_insn_per_frame * max(1, frames), bool(self.record_boxes),
                                    ram[0xD014] if stop_on_hit else -1)
        self.last_player_path = ppos
        self.last_boxes = boxes if boxes is not None else []
        if not out and c.last_insn >= cap:
            self._stuck_note(ram, regs, c.last_insn)
        return out

    # ---- states that never reach the first frame boundary ----
    # The lookahead inputs (2P and 1P) are applied at frame boundaries (next_frame in C). Up to the first boundary the run
    # is the same whatever the inputs, so a state that did not reach a boundary within some number of instructions will
    # not advance even one frame with any inputs under the same or a smaller cap.
    # About 0.2% of recorded states are like this (it depends on where the CPU was when Lua took the state); each lookahead
    # from them spun up to the cap of 7.2 million instructions (about 48 ms), and a frame could take more than 100 ms.
    # The same state is recognized by the same ram (bytes) and regs that the agent passes during one frame (the ram is
    # kept, so the same id is never reused for another state)
    def _stuck_hit(self, ram, regs, cap: int) -> bool:
        st = self._stuck
        if st is not None and st[0] is ram and st[1] == tuple(regs) and cap <= st[2]:
            self.stuck_skips += 1
            return True
        return False

    def _stuck_note(self, ram, regs, insn: int):
        if isinstance(ram, bytes):
            self._stuck = (ram, tuple(regs), insn)

    # candidates can be evaluated together inside C (score_plans; same results as tss_p2_agent.score_candidate)
    FAST_SCORE = True
    # Share the evaluation of the candidates among several CPU cores (tss_score_pool.ScorePool; --workers of the agent). None: evaluate in this process only
    pool = None

    def score_plans(self, ram: bytes, regs, frames: int, kinds, plans, p1_input, stop_on_hit: bool, params,
                    share: int = 0, budget: float = 0.0):
        """Evaluate the candidate input sequences plans (each the 2P inputs for t = 1..; length frames) and return a
        sequence of results in the same form as tss_p2_agent.score_candidate (same order as plans) (2026-12-08).
        It is fast because the record (object lists, boxes, etc.) is not built as Python values; C evaluates frame by frame.
        params: (margin, safe_gap, me_box, obj_box, hit_states, st_hit, (xlo, xhi, ylo, yhi), wasted_dist)
        share: candidates with the same inputs for the first share frames run that part only once and continue from that
        state (same results).
        With share = -1, the candidates are sorted by their input sequences, and for each length that neighbours share
        (the longest common prefix) the state reached there is kept and the later candidates continue from it (2026-12-09;
        same results; the first candidate is evaluated first). The instruction cap (max_insn_per_frame x frames) is
        counted per candidate from the start of the lookahead, including the shared prefix (the same as running each alone).
        budget: if more than 0, the remaining candidates are not evaluated after this many seconds (their result is None;
        the first candidate is always evaluated).
        p1_input is an integer or None. The learned value (value in score_candidate) is 0.0."""
        c = self.core
        if self._stuck_hit(ram, regs, self.max_insn_per_frame * max(1, frames)):
            # not even one frame advances: every candidate keeps the values it had when the evaluation began
            # (the same as score_reset and score_result in C)
            return [(frames + 1, params[1], False, False, 0, 0.0, frames + 1, 0) for _ in plans]
        if self.p2_or:
            plans = [_or_input(list(pl), self.p2_or) for pl in plans]
        a = (tuple(regs), frames, kinds, p1_input, ram[0xFD96], ram[0xFD9C], self.max_insn_per_frame,
             ram[0xD014] if stop_on_hit else -1, params, share, float(budget))
        if self.pool is not None:
            return self.pool.score(c, bytes(ram), a, plans, share, budget)
        c.mem_write(RAM_BASE, bytes(ram))
        return c.score(*a[:3], plans, *a[3:])

    # ---- calling the routines once per frame (same as GameSim.predict_field / predict) ----
    _LONG_COUNTERS = (0x108204, 0x108208, 0x10820C, 0x108220, 0x108224)
    _BYTE_COUNTERS = (0x10B924, 0x10BB0B)

    def _tick(self):
        c = self.core
        for a in self._LONG_COUNTERS:
            v = struct.unpack(">I", bytes(c.mem_read(a, 4)))[0]
            c.mem_write(a, struct.pack(">I", (v + 1) & 0xFFFFFFFF))
        for a in self._BYTE_COUNTERS:
            v = c.mem_read(a, 1)[0]
            c.mem_write(a, bytes([(v + 1) & 0xFF]))

    def _call_addr(self, addr: int, a5: int = 0, count: int = 2000000):
        if not (0x400 <= addr < 0x100000 or 0x200000 <= addr < 0x300000):
            return
        self.core.call(addr, a5, count)

    def _call(self, obj: int):
        routine = struct.unpack(">I", bytes(self.core.mem_read(obj + 4, 4)))[0]
        self._call_addr(routine, obj, 200000)

    def game_frame(self):
        self._tick()
        pre = struct.unpack(">I", bytes(self.core.mem_read(0x10B930, 4)))[0]
        if pre:
            self._call_addr(pre)
        self._call_addr(0x002238)
        post = struct.unpack(">I", bytes(self.core.mem_read(0x10B934, 4)))[0]
        if post:
            self._call_addr(post)

    def _record_boxes(self, objs, boxes):
        if not self.record_boxes:
            return
        c = self.core
        d = {s: c.hitbox(P2_FIELD + s * 0x100) for s, *_ in objs}
        d["me"] = c.hitbox(P2_PLAYER)
        d["coin"] = c.coin()
        d["bombs"] = c.mem_read(0x10D021, 1)[0]
        d["life"] = c.mem_read(0x10D014, 1)[0]
        d["pstate"] = c.mem_read(0x105940, 1)[0]
        boxes.append(d)

    def predict_field(self, ram: bytes, frames: int, kinds=None,
                      p2_input: Optional[Callable[[int], int]] = None,
                      p1_input: Optional[Callable[[int], int]] = None):
        c = self.core
        if self.p2_or:
            fn0, mask = p2_input, self.p2_or
            p2_input = lambda t: (fn0(t) if fn0 else 0) | mask
        c.mem_write(RAM_BASE, bytes(ram))
        prev = {1: ram[0xFD96], 2: ram[0xFD9C]}
        res, ppos, boxes = [], [], []
        for t in range(1, frames + 1):
            for side, fn, base in ((1, p1_input, 0x10FD94), (2, p2_input, 0x10FD9A)):
                cur = (fn(t) if fn else 0) & 0xFF
                c.mem_write(base + 1, bytes([prev[side], cur, cur & ~prev[side] & 0xFF]))
                prev[side] = cur
            self.game_frame()
            res.append(c.field_objects(kinds))
            ppos.append(self.player_pos())
            self._record_boxes(res[-1], boxes)
        self.last_player_path = ppos
        self.last_boxes = boxes
        return res

    def _snapshot(self, kinds=(20, 21, 22, 23)):
        return [(s, k, x, y) for s, k, x, y, hp in self.core.field_objects(kinds) if s in BOSS_SLOTS]

    def predict(self, ram: bytes, frames: int, me_path=None):
        c = self.core
        c.mem_write(RAM_BASE, bytes(ram))
        res = []
        for t in range(1, frames + 1):
            self._tick()
            if me_path:
                x, y = me_path(t - 1)
                c.mem_write(P2_PLAYER, struct.pack(">HH", y & 0xFFFF, x & 0xFFFF))
            for i in BOSS_SLOTS:
                obj = P2_FIELD + i * 0x100
                if c.mem_read(obj + 0x28, 1)[0] == 0 or not (20 <= c.mem_read(obj + 0x7B, 1)[0] <= 23):
                    continue
                self._call(obj)
            res.append(self._snapshot())
        return res


# so that it can also be used under the same name as tss_sim
GameSim = FastSim
