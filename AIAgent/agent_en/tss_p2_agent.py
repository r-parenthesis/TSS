#!/usr/bin/env python3
"""
Twinkle Star Sprites (MAME: twinspri) 2P AI agent - Python side.

Receives the state every frame from tss_p2_agent.lua on the MAME side and returns 2P's input.

Usage:
    python3 tss_p2_agent.py            # listens on 127.0.0.1:5555
    python3 tss_p2_agent.py --port 6000 --log agent.log
    python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip   # use the lookahead (tss_sim.py) (needs pip install unicorn)
Then start MAME:
    mame twinspri -autoboot_script tss_p2_agent.lua

Rewrite decide() to make an AI.

Collecting match records (--record DIR; format and reading in tss_record.py):
    - AI vs the game's CPU (collect unattended)
        Lua CONFIG: mode = "agent", p1_cpu = true, autostart = true
        python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3 --record rec
        mame twinspri -autoboot_script tss_p2_agent.lua -nothrottle      (runs fast without speed limit)
        Keeps playing by automatically inserting coins, starting and pressing A on game over and continue screens.
    - You (1P) vs AI (2P)
        Lua CONFIG: mode = "agent", p1_cpu = false, autostart = false. Start as 1P as usual
        python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3 --record rec
    - You (1P) vs the game's CPU (as a model of human play)
        Lua CONFIG: mode = "record" (2P stays the game's CPU; no control, only sends the state)
        python3 tss_p2_agent.py --record rec            (no --rom needed)
    Records contain the RAM of every frame, so both inputs (1P $10FD96 / 2P $10FD9C), characters
    ($10C007 / $10D007), life ($10C014 / $10D014; 40 at round start, lose at 0), etc. can be extracted later.
    With --record, the console log is also written to agent_log_<date>_<time>.txt in the same folder (turned off by --no-log-file).

--workers N: share the evaluation of the candidate moves (24-frame lookaheads) among N processes, the agent itself included (tss_score_pool.py).
    The chosen moves are the same; the evaluation takes about 1/1.6 of the time with 2 and about 1/2.1 with 3. More than 4 makes little difference.

Thinking ahead (turned off by --no-ahead): in the idle time after sending a reply, the decision for the next state predicted by the lookahead
    is already made, so that the reply to the next state can be sent at once (class Ahead).

Protocol (one line at a time, newline separated, numbers in decimal):
    MAME -> Python
        S <frame> <x> <y> <slowed 0/1> <shots> <number of objects> <gauge> <gauge_max> <charging 0/1>
          <bombs> <bombing 0/1> <bomb_lock 0/1> <boss 0/1> <boss_x> <boss_y> <boss_hp> <boss_state>
          <death_next_hp> <death_turn> <death_speed> <ticks>
                (ticks: the game logic run count. The Lua's total count of writes to $10BB0A; does not stop at the
                 999.98 s cap. Not sent by Lua before 2026-12-08)
        O <kind> <x> <y> <dx> <dy> <hp> <harmful 0/1> <ylo> <yhi> <xlo> <xhi> <heading> <dtimer>
                (one per object. "-" if there is no box. heading / dtimer are the reaper's heading and 120-frame clock, 0 otherwise)
                <slot> also comes last (slot number on 2P's field, 0-29)
        R 65536      (when Lua's CONFIG.send_ram condition holds. The 64KB of RAM follows right after this line)
        C <d0>..<d7> <a0>..<a6> <sp> <sr> <pc>   (same time as R. The 18 68000 registers. Used for lookahead)
        E
        M <mode> <p1_cpu 0/1> <perfect_demo 0/1> <side 1/2>
                (once at connection. Lua's CONFIG.mode, p1_cpu, perfect_demo, and the side this connection controls.
                 With side = 1, 1P and 2P of the received RAM and registers are swapped. README_side.md)
    Python -> MAME
        A <bits> <frame> <next>   bits: 1=up 2=down 4=left 8=right 16=shot 32=bomb. frame: which S this replies to.
                           next: the input expected to be pressed in the next frame (NEXT_HINT; MAME's Lua uses it when
                           the next reply is late)

Coordinates are internal units (128 = 1 dot, Y larger toward the top). 2P's field is
X = 0x9800..0xD000, Y = 0x5000..0xA000.
Object kind: 1 zako, 2 bubble zako, 3 orb, 5 reaper, 9-12 sent attacks, 20-23 boss-related.
dx, dy are the movement per frame. For zako and sent attacks (kinds 1-3, 9-12) the value recorded in the object,
for the reaper (kind 5) computed from heading and speed, for boss-related (kinds 20-23) the position difference from the previous frame
(0 on the first frame). 0 otherwise.
gauge is the charge gauge ($1000 per level), gauge_max its maximum ($1000-$3000),
charging means a charged shot is being fired (meanwhile pressing A does not even give a normal shot).
A charged shot comes out on the frame A is released, at level gauge // 0x1000
(1: the character's charged shot, 2: level 2 EX, 3: boss attack if the opponent has no boss, else level 3 EX).
bombs is the number of bombs left (2 at round start, max 8), bombing means a bomb is in effect (no shots meanwhile),
bomb_lock means bombs cannot be used (pressing B does nothing).
boss is the boss body (kind-20 object) on your field. None if absent.
  boss.hp is its HP. 0 while being sent, set when it arrives (e.g. 22), back to 0 and falling when defeated.
  boss.state is +$40 of the boss object (movement stage). Boss body parts (kind 21) and bullets (22, 23) are in objects.
deaths is the list of reapers (kind-5 objects) on your field. Position and HP hp.
  Reapers enter from the top of the screen and move around, even outside the field (dx, dy arrive as 0).
death_next_hp is the HP of the next reaper (+3 each time one appears, max 100).
The reaper's dx, dy are computed from heading (one turn = 0x8000, 0 = right, counterclockwise) and speed death_speed
(1-2 units off the actual movement). The reaper moves toward 2P's player (heading rounded to 32 directions),
turning by death_turn each frame. death_turn starts at 0x40, max 0x180;
death_speed starts at 0x60, max 0x100. They increase by +6 / +4 every 120 frames and by +12 / +8 each time a reaper disappears,
and are only reset at round start.
Boxes (ylo..xhi) are relative to the object's position.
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
    import _tss_fastsim as _FS          # C version of the reaper prediction (DEATH_C). If missing or old, Python computes it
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
    heading: int = 0      # heading of the reaper (kind 5). One turn = 0x8000, 0 = right, counterclockwise
    dtimer: int = 0       # reaper's 120-frame clock (when it reaches 0, speed increases and it returns to 119)
    slot: int = -1        # slot number on 2P's field (0-29)


@dataclass
class Coin:
    """2P-side coin (field slot 31)"""
    x: int
    y: int
    dx: int
    dy: int
    state: int      # 1 = collectable (moves diagonally 1 dot/frame and bounces off walls), 2 = being carried (under the object crossing the top of the screen)
    face: int       # current face: 0 = points, 1 = bomb, 2 = star (the face's effect applies when collected)
    type: int       # 1 = bomb coin (face alternates 0 and 1), 0 = star coin (0 and 2)
    bounces: int    # bounce count (after more than 5 it no longer bounces, leaves and disappears)

    @property
    def is_bomb_coin(self) -> bool:
        return self.type == 1


@dataclass
class Boss:
    x: int
    y: int
    hp: int
    state: int
    dx: int = 0      # position difference from the previous frame (from the kind-20 object)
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
    ram: Optional[bytes] = None     # RAM $100000-$10FFFF (arrives when Lua's CONFIG.send_ram condition holds)
    ticks: Optional[int] = None     # the game logic run count (TICK.n of the Lua; total; unlike $10BB0A it does not stop at 999.98 s; None with old Lua)
    regs: Optional[Tuple[int, ...]] = None   # the 18 68000 registers (d0..d7, a0..a6, sp, sr, pc; arrive with the RAM)
    objects: List[Obj] = field(default_factory=list)
    coin: Optional[Coin] = None     # 2P-side coin (None if absent)

    @property
    def boss_shots(self) -> List["Obj"]:
        """List of boss bullets (kind 22 = erased by bombs, 23 = not erased by bombs). dx, dy are the position difference from the previous frame"""
        return [o for o in self.objects if o.kind in (22, 23)]

    @property
    def deaths(self) -> List["Obj"]:
        """List of reapers (kind 5) on your field"""
        return [o for o in self.objects if o.kind == 5]

    @property
    def level(self) -> int:
        """Level of the charged shot if A is released now (0-3)"""
        return self.gauge // 0x1000

    @property
    def level_max(self) -> int:
        """Maximum level that can be charged now"""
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
    """Build the same state as read_state in the Lua script from the RAM (as seen from the 2P side). Used to think about the next state
    predicted by the lookahead (Ahead). hitbox(address): hitbox of a picture (hitbox of the lookahead). prev: the state before it (the
    movement of boss-related objects is the difference between the two positions)"""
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
# Reproducing reaper movement (the game's routines transcribed, keeping 16-bit arithmetic)
#   choose heading $029754 / turn $023CF6 / advance $0297DC / speed up $023D44
# ---------------------------------------------------------------------------
# sin table (same values as BIOS $C04000. i = 0..63, quarter turn = 64)
_SIN = [round(65536 * math.sin(i * math.pi / 128)) for i in range(64)]
# boundaries for rounding to 32 directions (P ROM $01139C. tan(5.625°), tan(16.875°), ... in 16.16 fixed point)
_TAN = [0x1937, 0x4DA8, 0x88D4, 0xD218, 0x137EF, 0x1DEF3, 0x34BEC, 0xA270D]
P2_XOFS = 0x4800


def death_target_dir(dx_pos: int, dy_pos: int, tx: int, ty: int) -> int:
    """Heading from the reaper (dx_pos, dy_pos) to the target (tx, ty) (rounded to 32 directions, one turn = 0x8000)"""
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
    """Turn heading toward target by turn (the shorter way; there is no exact snapping)"""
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
    """Position after advancing speed along heading"""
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
    """Reproduce reaper movement up to frames frames ahead.

    me_path: function f(t) -> (x, y) giving the player's position t frames later (t = 0 is now).
             If omitted, the player stays at the current position.
             The reaper decides its heading before the player moves, so the reaper at frame t aims at the player at t-1
             (confirmed against MAME records).
    Returns: list of predictions per reaper. Each prediction is [(x, y, heading), ...] (t = 1..frames).
            Cut off if it leaves the field and disappears midway.
    With several reapers, turn speed and movement speed are shared, so they are computed together.
    freeze: number of initial frames during which the whole game is stopped and reapers do not move either ($10BB40 = 1; see death_arrival).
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
                d[4] = False          # leaves the field and disappears (turn +12, move +8 at this time)
                turn = min(turn + 12, 0x180)
                speed = min(speed + 8, 0x100)
                continue
            d[0], d[1], d[2], d[3] = x, y, h, tm
            out[i].append((x, y, h))
    return out


# Compute the reaper prediction (death_arrival, Agent.death_escape_cont) in C (fastsim_src/fs_death.h; disable with --no-death-c; 2026-12-23).
# Same results as the Python computation (the "reaper prediction" line of check_fastsim.py). Values the C code does not handle
# (broken states etc.) are computed in Python
DEATH_C = True


def _death_args(s: "State"):
    """The list of reapers passed to C"""
    return [((d.x, d.y, d.heading, d.dtimer), tuple(d.box or DEATH_BOX)) for d in s.deaths]


DEATH_LOOK = 600         # how many frames ahead to check reaper arrival
DEATH_ME_BOX = (-3 * 128, 3 * 128, -3 * 128, 3 * 128)   # substitute when the player's box is unknown
DEATH_BOX = (-8 * 128, 8 * 128, -8 * 128, 8 * 128)      # substitute when the reaper's box is unknown


def player_box(s: "State"):
    """Current hitbox (ylo, yhi, xlo, xhi) of 2P's player. With --rom, computed from the sprite list table (P ROM $040000)"""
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


FREEZE_LEN = 35          # number of game logic runs during which $10BB40 = 1 (whole game stopped) lasts (35 in all 14 cases in MAME records; 46-47 screen frames)

# Invincibility after stun (INV_DEATH; --no-inv-death turns it off): player (2P) +$7C ($10597C, word) holds the remaining number
# of game logic runs; $FFFF when unused. In the 2026-12-07 MAME record (tss_fdeath3.inp) it became 59 at frame 122722 when the stun
# ended and counted down by 1 back to $FFFF around frame 122786. Neither reapers nor zako hit the player meanwhile (checked in fastsim).
# The reaper arrival prediction (death_arrival) does not count an overlap during this time as a hit
INV_DEATH = True
INV_ADDR = 0x597C


def death_arrival(s: "State", frames: int = DEATH_LOOK, me=None, me_box=None, margin: int = 0, freeze: int = 0,
                  me_path=None):
    """Predict reaper paths and find whether, if the player stays at me (default: current position), the reaper reaches the player, and after how many frames.

    Reaper movement (predict_deaths): every frame, turn by the turn speed toward the player (rounded to 32 directions) and advance by the movement speed.
    Turn and movement speeds increase every 120 frames and each time a reaper disappears (shared among reapers). Leaving the field makes it disappear.
    Reaches = the gap between the reaper's box and the player's box becomes margin or less (margin = 0 means overlap).
    me_path: position f(t) -> (x, y) when the player moves (t frames later; t = 0 is now). Takes precedence over me
             (e.g. the path of a perfect plan; tss_perfect_play.PerfectPlayer._death_check).
    freeze: remaining frames during which the whole game is stopped ($10BB40 = 1; reapers do not move meanwhile).
            When $10BB40 = 3 (end of round), reapers no longer move, so treated as not reaching.
    Compared with the game's routines (player not moving) on 65 states from MAME records, all 55 predicted to reach did so on the same frame
    (excluding states where it was deflected by other objects or the round ended).

    Invincibility (INV_DEATH): while the player's +$7C remains (t at most that value), an overlap does not count as a hit.

    Returns: list in the same order as s.deaths. Each element is a dict:
        hit_t   first frame of arrival (t frames later; 1 = next frame). None if it does not reach
        min_gap smallest gap within the checked range (until arrival or disappearance) (internal units; 0 or less is overlap)
        min_t   frame of closest approach
        exit_t  frame it leaves the field and disappears (None if not within frames)
        slot    field slot number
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
        except (TypeError, OverflowError):        # non-integer positions etc.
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
# Lookahead (tss_sim.py; runs the game's own routines in a 68000 emulator)
# ---------------------------------------------------------------------------
# cap of the in-game time (logic step counter $10BB0A). It stops here at 999.98 s and no longer increases while the game runs
LOGIC_CAP = 59999
LOGIC_CAP_B = LOGIC_CAP.to_bytes(2, "big")
GAME_SIM = None          # created in main() when --rom is given
# Mashing while stunned: while 2P's player state $105940 is 6 (stunned), press these two alternately every frame.
# Stun time (player +$68) decreases by 4 per button newly pressed ($10D0C3) (and also by 2 every frame).
# Bomb (B) is not used, since holding it at the moment of recovery fires a bomb. Simulator comparison (a stun state from the 2026-12-03 test play,
# 177 remaining): nothing 55 frames (hit again meanwhile) / up, right, A every other frame 24 / this pattern 16 / all buttons every other frame 15
STUN_MASH = True
# Do not think on states that arrive in the middle of the game's logic (slowdown: the logic did not finish within one frame; the PC
# is outside the next-frame wait loop $00492A-$00492F); keep the previous input (MID_LOGIC_SKIP; --no-mid-logic-skip disables it).
# Lookahead from such a state starts in the middle of the logic and may not advance (every object stays still), wrongly judging
# that no direction gets hit (the hit at frame 37143 of the 2026-12-04 test play 20261204_213313).
# The reply to this state is overwritten by the reply to the next state (the end of the same logic run, in the wait loop)
MID_LOGIC_SKIP = True
FRAME_WAIT_PC = (0x00492A, 0x00492F)
# Append to the reply "A <bits> <frame> <next>" a third number: the input expected to be pressed in the next frame
# (NEXT_HINT). When the reply for the next frame does not arrive within py_timeout, MAME's Lua uses it instead of keeping the
# previous input. The guess is PerfectPlayer.next_hint while a plan runs (the rest of the dodging move, the plan
# controller's next input), otherwise Agent.next_hint (the next move of the chosen move sequence). With False
# (--no-next-hint) the current input is sent there (the same as keeping the previous input)
NEXT_HINT = True


def _next_hint(obj, bits):
    """The value of obj.next_hint(bits) (bits: the input returned now). None if it raises (the reply is still sent)"""
    try:
        return obj.next_hint(bits)
    except Exception:
        return None
def _survey_note(perfect, st, cat, agent):
    """Pass this frame's category to the survey of the player position when formations appear (tss_start_survey). Never raises"""
    sv = getattr(perfect, "survey", None)
    if sv is None:
        return
    try:
        sv.note(st.frame, cat, getattr(agent, "charge_fire", None) is not None)
    except Exception:
        pass


def _survey_cat(agent, perfect, st, g0, bits):
    """Category of a normal-play frame (see "categories" in tss_start_survey). g0: the waiting position from prep_goal (agent.goal before decide)"""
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


STUN_PATTERN = (0x15, 0x0A)     # up, left, A / down, right
STUN_STATE = 6
# Knocked-back stiffness ($105940 = 5) and stun (6): the player cannot move and cannot bomb. With low life (4 in the 2026-12-07
# test), touching a zako does not reduce life but puts the player in this state. In the lookahead, entering this state counts as
# a hit even if life does not drop (HIT_STATES_REAL; --no-stun-hit turns it off. 2026-12-07 test, round 3: at life 4 the player
# touched zako, stayed stiff/stunned and was caught by a reaper while holding 7 bombs. From frame 123070, every direction touched
# a zako within 8-23 frames; only a bomb prevented it)
HIT_STATES = (5, 6)
HIT_STATES_REAL = True

PERFECT = None           # formation perfect plans (tss_perfect_play.PerfectPlayer). Loaded with --perfect in main()
CHARGE = None            # extra attacks with a charged shot (tss_charge.ChargeEX). Made in main() (off with --no-charge-ex)
ORB_CHARGE = None        # hold a level-1 charge in orb formations and detonate the orb with it (tss_orb_charge.OrbCharge). Made in main() (off with --no-orb-charge)
BOSS_CHARGE = None       # time level-2 charged extra attacks to the attack of the boss we sent (tss_boss_charge.BossCharge). Made in main() (--no-boss-charge turns it off)
BOSS_LURE = None         # lure returned reverse attacks into zako blasts to send a boss attack (tss_boss_lure.BossLure). Made in main() (off with --no-boss-lure)
REVERSE_SHOT = None      # Tinker & Linker's charge shot destroys reverse attacks and sends extra attacks (tss_reverse_shot.ReverseShot). Made in main() (--no-reverse-shot turns it off)
ZAKO_CLEAR = None        # shooting down the remaining zako (tss_zako_paths.ZakoClear). main() loads the path table (off with --no-zako-clear)


def predict_field(s: "State", frames: int, p2_input=None, kinds=None, p1_input=None):
    """Objects on 2P's field when the whole game logic is advanced frames frames.

    Zako formations (including formations yet to appear), sent attacks (including extra attacks and boss attacks),
    bosses and their bullets, reapers, chain explosions, and 2P's player movement and shots all move by the game's own routines.
    p2_input(t): 2P's input at frame t (1..frames) (same bits as A <bits>). If omitted, nothing is pressed.
    p1_input(t): 1P's (opponent's) input. If omitted, the buttons currently pressed are assumed held.
    kinds: restrict the kinds of objects returned (e.g. (1, 2, 3) for zako only, (9, 10, 11, 12) for sent attacks only).
    Returns: [list at t=1, list at t=2, ...]. Each list is [(slot, kind, x, y, hp), ...].
            None if the RAM has not arrived or --rom was not given.

    If registers (the C line) have arrived, the main flow continues from where MAME's CPU stopped
    (GameSim.predict_run). Scenes where the main flow waits for the next frame midway (e.g. chain explosion effects) also proceed in the same order as the game.
    If not, "pre-processing -> object processing -> post-processing" is called each frame (predict_field).
    Slowed-down frames cannot be predicted (the game skips a frame).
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
    """Turn an input spec (function, integer, None) into a function "t -> bits", converting A <bits> bits to the BIOS order"""
    if p is None:
        return None
    f = p if callable(p) else (lambda t, v=p: v)
    return lambda t: to_bios_bits(f(t))


def to_bios_bits(bits: int) -> int:
    """Convert A <bits> (1 up 2 down 4 left 8 right 16 A 32 B) to the BIOS pad value (1 up 2 down 4 left 8 right 16 A 32 B ...)"""
    return bits & 0x3F


def predict_attacks(s: "State", frames: int, p2_input=None, p1_input=None):
    """predict_field returning only sent attacks (kinds 9-12).
    Returns: [list at t=1, ...]. Each list is [(slot, kind, x, y, hp), ...]. None if unavailable."""
    return predict_field(s, frames, p2_input=p2_input, kinds=(9, 10, 11, 12), p1_input=p1_input)


def predict_boss(s: "State", frames: int, me_path=None):
    """Light lookahead moving only boss-related objects (body 20, parts 21, bullets 22/23).
    Returns: [list at t=1, ...]. Each list is [(slot, kind, x, y), ...]. None if unavailable.
    me_path: function f(t) -> (x, y) giving the player's position (t = 0 is now). If omitted, the player is assumed not to move."""
    if GAME_SIM is None or s.ram is None:
        return None
    return GAME_SIM.predict(s.ram, frames, me_path)


# ---------------------------------------------------------------------------
# rewrite here to make an AI
# ---------------------------------------------------------------------------
def edge_room(x: int, y: int) -> int:
    """Smallest distance from 2P's player position to the top/bottom/left/right edges of the field (internal units)"""
    return min(x - FIELD_X[0], FIELD_X[1] - x, y - FIELD_Y[0], FIELD_Y[1] - y)


# range in which coins bounce (2P side; P ROM $0237B6-$023808)
COIN_X = (0x5000 + 0x4800, 0x8800 + 0x4800)
COIN_Y = (0x5000, 0xA800)

STAY = 0
MOVES = (STAY, UP, DOWN, LEFT, RIGHT, UP | LEFT, UP | RIGHT, DOWN | LEFT, DOWN | RIGHT)
# kinds of objects to avoid
#   1 formation zako / 2 bubble zako / 3 orb / 5 reaper / 9-12 sent attacks
#   20 boss body / 21 boss body parts (parts of the body moving with it, avoided like the body) / 22, 23 boss bullets
DODGE_KINDS = (1, 2, 3, 5, 9, 10, 11, 12, 20, 21, 22, 23)


def _gap(ax, ay, abox, bx, by, bbox) -> int:
    """Gap between two boxes (internal units). 0 or less if overlapping (smaller the deeper the overlap).
    Boxes are relative (ylo, yhi, xlo, xhi). The larger of the X and Y gaps (Chebyshev distance)."""
    gx = max(bx + bbox[2] - (ax + abox[3]), ax + abox[2] - (bx + bbox[3]))
    gy = max(by + bbox[0] - (ay + abox[1]), ay + abox[0] - (by + bbox[1]))
    return max(gx, gy)


# Cut off candidate lookahead at the frame 2P's life drops (disable with --no-stop-on-hit).
# For cut-off candidates, frames after the hit are not used for evaluation (minimum gap, bomb coin, final position are values up to the hit).
# Candidates are ranked first by "the frame life really drops", so only the order among candidates hit on the same frame can change
STOP_ON_HIT = True


def path_min_gap(sim, frames):
    """From frames returned by sim.predict_run (called with kinds) and sim.last_player_path / last_boxes, the smallest gap between
    2P's player box and the objects' boxes over all frames (same computation as score_candidate; capped at Agent.SAFE_GAP).
    Used when looking ahead the move back to the plan (tss_perfect_play.PerfectPlayer._return_run)"""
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
    """When the game is advanced with the candidate inputs inputs (2P's input sequence for t = 1..),
    (first hit frame, minimum gap, bombs increased?, coin wasted?, minimum distance to the bomb coin, value,
     frame life really drops, margin of the final position to the edges).
    Frame life really drops: the first frame in the lookahead where 2P's life ($10D014) dropped (len(inputs) + 1 if it does not).
    First hit frame is the frame where the box gap becomes margin or less, a judgement with margin. The former is an actual hit.
    Margin to the edges: smallest distance from the final position to the top/bottom/left/right edges of the field (internal units).
    Value: if VALUE_NET (trained evaluation loaded with --value) exists, the probability that 2P wins (0-1) at the final lookahead state.
    0 otherwise. value_t is how many frames from the start of the round that state is.
    If nothing hits, first hit frame is len(inputs) + 1. The gap is capped at safe_gap.
    "Coin wasted" means the bomb coin disappeared near the player while not on the bomb face (collected on the points face).
    Distance to the bomb coin is in internal units (Chebyshev distance). 0 if there is no bomb coin or bombs are 8.
    sim is a GameSim (with record_boxes = True). 1P (the opponent) is assumed to keep holding the buttons currently pressed."""
    n = len(inputs)
    p2 = lambda t: inputs[t - 1]
    held1 = ram[0xFD96]
    p1 = lambda t: held1
    if regs is not None and getattr(sim, "FAST_INPUTS", False):
        # C lookahead (tss_fastsim): inputs are passed as a sequence and an integer (Python is not called midway),
        # and with STOP_ON_HIT it is cut off at the frame life drops (the rest is not used for evaluation, so skipped)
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
        # objects that do not hit now (e.g. still appearing) will hit later, so include them as things to avoid
        for slot, kind, ox, oy, hp in objs:
            g = _gap(mx, my, mbox, ox, oy, bx.get(slot) or obj_box)
            if g < min_gap:
                min_gap = g
            if g <= margin and first_hit > t + 1:
                first_hit = t + 1
    # bomb coin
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
                    wasted = True          # collected while not on the bomb face
            prev_coin = c if (c and c[4] == 1) else None
        coin_dist = coin_dist or 0
    life0 = ram[0xD014]
    st_hit = HIT_STATES_REAL and ram[0x5940] not in HIT_STATES      # if not stiff/stunned now, entering it is also a hit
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


# The older way of evaluating the candidates (score_candidate) in separate processes. Used by --workers with the learned value (--value),
# unicorn or --no-c-score. Otherwise --workers shares the C evaluation (score_plans) among processes (tss_score_pool.py; 2026-12-26)
EVAL_POOL = None
_W_SIM = None
VALUE_NET = None         # trained state evaluation (tss_learn.ValueNet). Loaded with --value in main()


# skip display processing in the lookahead (tss_fastsim) (disable with --no-skip-display)
SKIP_DISPLAY = True
SIM_HLE = True           # fast-forward uneventful loop iterations in C during lookahead (disable with --no-hle; fastsim_src/fs_hle.c)
SIM_DEC = True           # in lookaheads, run the 68000 instructions from a table decoded beforehand (--no-dec turns it off; fastsim_src/fs_dec.c, 2026-12-26)

# Evaluate candidates inside C (score_plans of tss_fastsim; disable with --no-c-score; 2026-12-08).
# Same results as score_candidate, and faster because the record is not turned into Python values. For moves that change
# direction midway, the shared start is run only once.
# With the learned value (--value) or unicorn, score_candidate is used as before
C_SCORE = True
# Time limit for evaluating candidates in one decision (milliseconds; --eval-budget; 0 = no limit; 2026-12-08).
# After the limit, the remaining candidates are not evaluated (order: the move being continued, the move toward the
# center, etc. -> the current direction -> the preferred direction -> others).
# Moves that change direction midway (EMERGENCY) are also examined only while time remains. One frame is about 16.7 ms,
# and a late reply makes the input arrive late (2026-12-08 measurement: near the reaper, one decision took 30-40 ms on average)
EVAL_BUDGET_MS = 10.0
# Finish evaluating candidates within this many milliseconds of the state's arrival (--frame-eval; 0 = off; 2026-12-23): EVAL_BUDGET_MS counts from
# the start of decide, so when the work before it was long (luring reverse attacks, clearing leftover zakos, checking whether to start a plan, etc.)
# the reply missed the frame (16.7 ms). Even when that work is long, evaluation gets at least EVAL_MIN_MS
FRAME_EVAL_MS = 13.0
EVAL_MIN_MS = 4.0


def new_game_sim(rom, bios, kind: str = "auto"):
    """Create the lookahead simulator.
    kind: "fast" = C extension module (tss_fastsim; 68000 execution by Musashi; about 4-5 times faster than the unicorn version),
          "unicorn" = tss_sim (unicorn), "auto" = tss_fastsim if built, else unicorn.
    Both are used the same way and give the same results (see tss_fastsim.py)."""
    if kind in ("auto", "fast"):
        try:
            from tss_fastsim import FastSim
            return FastSim(rom, bios, skip_display=SKIP_DISPLAY, hle=SIM_HLE, dec=SIM_DEC)
        except ImportError:
            if kind == "fast":
                raise
    from tss_sim import GameSim
    return GameSim(rom, bios)


# How RAM is passed to worker processes (2026-12-03): previously the 64KB RAM was copied and sent per candidate (about 590KB / frame for 9 candidates).
# Now it is put once per frame in shared memory (EVAL_SHM), and candidates only carry "which RAM number".
# Workers read from shared memory only when the number changes (the next RAM is not written until evaluation finishes, so no misreads)
EVAL_SHM = None
EVAL_SHM_SEQ = 0
RAM_SIZE = 0x10000
_W_SHM = None
_W_RAM = (None, None)        # (number, RAM)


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
    if isinstance(args[0], int):                 # number of the RAM in shared memory
        seq = args[0]
        if _W_RAM[0] != seq:
            _W_RAM = (seq, bytes(_W_SHM.buf[:RAM_SIZE]))
        args = (_W_RAM[1],) + tuple(args[1:])
    return score_candidate(_W_SIM, *args)


class Agent:
    """Example that avoids field objects together (DODGE_KINDS: formation zako, bubble zako, orbs, reapers, sent attacks, bosses and their bullets).

    Idea: look ahead "what happens if the same direction is held for H frames" for the 9 options (stop, up/down/left/right, diagonals),
    and choose the direction that avoids hits longest with the most margin.

    With --rom (most accurate)
        For each candidate, predict_field() advances the whole game logic H frames.
        2P's player also moves by the game's own routines following the candidate input (including stopping at walls, slowdown after touching a formation),
        reapers turn to aim at the moved player, and formations, sent attacks, bosses and their bullets move as in the game
        (formations and bullets yet to appear, and zako destroyed by shots, are included).
        Hits are checked with the player and object sprite boxes of each lookahead frame (GameSim.last_boxes).
    Without --rom
        Reapers use predict_deaths() (changing aim with the player's movement), others advance at their current movement (dx, dy).
        The player is assumed to advance self.speed per frame in the candidate direction (learned from the actual movement).

    If no direction hits and the gap is SAFE_GAP or more, move directly below the nearest zako above
    (same as the earlier example; go destroy zako with shots).
    If every direction hits within DANGER_BOMB frames, use a bomb.

    If a bomb coin (State.coin, type 1) is out and bombs are fewer than 8, go get it as long as the gap to dangerous objects is COIN_GAP or more.
    With --rom, choose candidates in which bombs increase in the lookahead (collected on the bomb face), and avoid candidates
    that collect it on the points face. Without --rom, approach assuming the coin moves at its current movement and bounces off walls (faces ignored).
    """
    H = 24               # how many frames ahead to look. Fast attacks (e.g. attack zako accelerating in from the sides) may need escaping
                         # from 20 or more frames ahead (confirmed in records: with 12 it was too late when noticed)
    REPLAN = 3           # how often (frames) to choose again (the 9 lookaheads take about 1-3 ms with tss_fastsim)
    # Stretch the replan interval when safe (2026-12-03; fewer lookaheads, smaller reply delay):
    # if the previously chosen move keeps boxes apart for H frames (gap SAFE_GAP or more) and never really hits,
    # choose again every REPLAN_SAFE frames (every REPLAN_MID frames if the gap is REPLAN_MID_GAP or more). But when a new dangerous object (not zako: reaper, sent attack, boss and its bullets, bubble, orb)
    # appears, or the goal position (waiting position, luring position, etc.) changes, choose again at once. 0 disables (always REPLAN)
    REPLAN_SAFE = 0        # disabled by default (MAME test 2026-12-04: with 6, hits per 10 minutes rose from 2.4 to 4.1-4.5)
    FREEZE_KEEP = 8        # while the field is stopped, do not choose again until fewer than this many frames of the chosen move remain (0 disables)
    REPLAN_MID = 4         # every this many frames if the gap is REPLAN_MID_GAP or more (below SAFE_GAP)
    REPLAN_MID_GAP = 6 * DOT
    REPLAN_NEAR = 64 * DOT # while a non-zako dangerous object is closer than this, always every REPLAN frames
    LAUNCH_DV = DOT        # if movement changes by more than this, treat as "launched" and choose again at once
    GOAL_REPLAN = 8 * DOT  # treat the goal as "changed" if it moves more than this (goals chasing zako move a little every frame)
    MARGIN = 3 * DOT     # treat as "hit" if the box gap is this or less (margin for prediction error)
    SAFE_GAP = 12 * DOT  # if the gap is this or more, all directions are considered equally safe
                         # (zako are always nearby, so making this too large stops the player going under zako)
    DANGER_BOMB = 10     # bomb if every direction hits within this many frames (2026-12-04: 3 -> 5. With replies 2-3 frames late,
                         # a bomb decided 3 frames ahead was too late for the hit. Changeable with --bomb-frames)
                         # 2026-12-08: 5 -> 10. With a reaper present, thinking took longer and the input came 3-4 frames late,
                         # so the player was caught with 2 bombs left (versus-mode test, round 2: the bomb was pressed 5 frames
                         # before the hit and reached the game 1 frame before it). Simulator test (67 scenes where a reaper caught
                         # the player, input delayed 3 frames): caught in 10 with 5 and in 7 with 10, using about the same number
                         # of bombs (without the delay, both are caught in 1)
    COIN_GAP = 6 * DOT   # if the gap to dangerous objects is this or more, prioritize getting the bomb coin
    VALUE_STEP = 0.02    # round the trained evaluation (win probability) to this step when comparing
    ROOM = 16 * DOT      # treat as equal if there is this much room to the field edge (avoid candidates closer to the edge)
    EMERGENCY_FIRST = 4  # when every direction gets hit, how many directions, best first, to try moves that change direction midway
    EMERGENCY_SWITCH = 6 # at which frame to change direction
    BOMB_REAL = True     # decide bombing by whether life really drops (True) / by the box judgement (False)
    ME_BOX = (-3 * DOT, 3 * DOT, -3 * DOT, 3 * DOT)    # substitute when the player's box is unknown
    OBJ_BOX = (-8 * DOT, 8 * DOT, -8 * DOT, 8 * DOT)   # substitute when an object's box is unknown

    GOAL_DEAD = DOT // 2  # stop if within this of the waiting position
    GOAL_GAP = 8 * DOT    # while heading to the waiting position, if the gap to objects is this or more, prefer the desired direction over the gap
    GOAL_SAFE = 6 * DOT   # gap prioritized over the bomb coin while heading to the waiting position (instead of the usual COIN_GAP)
    # while charging (holding A), this gap is used instead of COIN_GAP / GOAL_SAFE (off with --no-charge-room. 2026-12-26):
    # while charging, approaching zako cannot be shot away, so in a corner the exits are easily closed. If the lookahead (H frames)
    # shows no box contact (the gap stays above MARGIN), prefer staying away from the edges (ROOM) to widening the gap any further.
    # Round 10 of the 2026-12-26 test play: it chose down (gap 12 dots, 0 dots to the bottom edge) over right (gap 4 dots, 25 dots
    # from the edges after 24 frames), went into the bottom-left corner, was surrounded by the 4 zako of formation 12, and used a bomb
    CHARGE_SAFE = 3 * DOT
    GOAL_HOLD_FIRE = 6 * DOT   # within this of the waiting position and with no zako on your field, do not fire
    # Give the candidates in the lookahead the same A as the A actually sent (FIRE_MATCH; --no-fire-match disables; 2026-12-18):
    # while clearing (clear_fire) and while holding fire at the waiting position, the actual A overrides the usual firing
    # (fire_at) (fire_override). The lookahead follows it: the first frame uses the A actually sent and later frames do not fire
    # (a more cautious estimate by the shots left out).
    # Rounds 3 and 9 of the 2026-12-18 comparison test: while clearing, the lookahead took the usual firing to remove a zako with
    # health 1 and judged "no hit", but A was not actually pressed, so the agent neither dodged nor bombed until 1 frame before the
    # hit. During the knock-back after a hit (state 5) no bomb comes out, and the nearby reaper hit for a K.O. (2 and 3 bombs left)
    FIRE_MATCH = True
    # Look past the freeze at the start of a Fever (FREEZE_LOOK; --no-freeze-look disables; 2026-12-18):
    # when either side's Fever starts, the whole field stops while $10BB42 is not 0 (36-48 frames), and no bomb fires during
    # that time (pressed or held). The freeze eats the lookahead (H frames), so a hit right after the freeze is not seen.
    # When the box hits within H frames and the real hit looks later than DANGER_BOMB, run the chosen move FREEZE_PROBE frames
    # to see whether a freeze starts. If it does, count up to FREEZE_ACT frames, leaving out the frozen ones, and see whether
    # the life drops. If it does, check up to FREEZE_CANDS candidates from the best the same way and switch to one that is not
    # hit (or is hit later). If all are hit within DANGER_BOMB, bomb before the freeze. Round 2 of the 2026-12-18 smoke run:
    # the reaper hit 1 frame after a freeze, and the round was lost with 1 bomb left (the bomb pressed during the freeze did not
    # fire; in the simulator, pressing before the freeze fires it and avoids the hit)
    FREEZE_LOOK = True
    FREEZE_PROBE = 11
    FREEZE_ACT = 16
    FREEZE_CANDS = 12
    # Always look while there is an orb (FREEZE_ORB; off with --no-freeze-orb; 2026-12-27): destroying an orb starts a Fever and the
    # freeze. The lookahead counts the frozen frames too, so close to the freeze it saw "no box hit within H frames" and the check
    # above did not start (record 1227_211245, frame 44564: it looked safe up to 2 frames before the detonation; a boss attack would
    # have hit right after the freeze, so a bomb was used)
    FREEZE_ORB = True
                               # (plans are made in the state "no shots out when the formation starts")

    # fire only when there is a target (prevents shots fired between formations from hitting the next formation)
    SHOOT_KINDS = (1, 2, 3, 5, 9, 10, 11, 12, 20, 21)   # objects that can be shot (zako, bubbles, orbs, reapers, sent attacks, bosses)
    SHOT_RANGE = 0x3400       # height shots reach (above the player; normal shots vanish after about 50 x $100)
    SHOT_LOOK = 12            # how many frames ahead to look to see whether something enters the shot's path
    SHOT_HALF = 6 * DOT       # half width of the shot's path (includes the object's half width when its box is unknown)

    def fire_ok(self, s: State) -> bool:
        """Whether to fire: there is a target to shoot (has_target), or an attack sent by the opponent is above the player in its
        own field. Looking ahead (_cand_args) fires under the same condition (2026-12-08 versus-mode test, round 3: the look-ahead
        always fired, so it judged moving down-left safe because the shot would destroy the falling sent attack (health 1), but
        in play there was no target (the attack was still outside the shot's path), so the player did not fire and was hit)"""
        if getattr(self, "charge_fire", None) is not None or self.has_target(s):
            return True                    # while charging, fire_at decides holding / releasing
        return any(o.kind in self.ATTACK_KINDS and o.y > s.y and FIELD_X[0] <= o.x <= FIELD_X[1] for o in s.objects)

    def has_target(self, s: State) -> bool:
        """Whether a shootable object is directly above the player (up to the shot's reach) (or enters within SHOT_LOOK frames)"""
        for o in s.objects:
            if o.kind not in self.SHOOT_KINDS:
                continue
            half = self.SHOT_HALF if o.box is None else max(abs(o.box[2]), abs(o.box[3])) + 3 * DOT
            for t in (0, self.SHOT_LOOK // 2, self.SHOT_LOOK):
                ox, oy = o.x + o.dx * t, o.y + o.dy * t
                if 0 < oy - s.y <= self.SHOT_RANGE and abs(ox - s.x) <= half:
                    return True
        return False

    # chase and shoot remaining formation zako (when not running a plan)
    # --- Destroying a sent boss quickly (BOSS_RUSH; --no-boss-rush turns it off) ------------------------------------------
    # While the boss on this field is active (body +$96 != 0: its entrance is over and shots hit it) and not being destroyed
    # (+$B2 = 2), make the point BOSS_DIST below the boss the goal ("boss") and press/release the shot every other frame
    # (BOSS_FIRE_PERIOD). Damage only goes into the part below the boss's center (kind 21), so shoot from below. The movement is
    # chosen by the lookahead like any other goal (avoiding hits first). Simulator measurement (2026-12-07, firing from right below
    # the boss): bosses with 17-25 health were destroyed in 58-84 frames with period 2. With the old pattern (3 frames pressed,
    # 3 released) it took 116 frames or more, and a boss with 25 health survived 150 frames. The distance (28-60 dots) barely mattered
    BOSS_RUSH = True
    BOSS_DIST = 48 * DOT      # shoot from this far below the boss's center
    BOSS_LEAD = 8             # head below the boss position extrapolated this many frames from its movement
    BOSS_FIRE_PERIOD = 2      # period (decisions) of pressing and releasing the shot (in MAME the game logic often runs every 2 frames, so 4 frames)
    # While the boss is still coming in (+$B2 = 0; it stays where it appeared for about 100-190 frames until it can be hit),
    # go under that position first. MAME test 2026-12-07: going there only after it could be hit, own zako formations were often
    # left between us and the boss and blocked the way; 5 of 12 bosses left (time up), and kills took 355-509 frames. --no-boss-prep turns it off
    BOSS_PREP = True
    # Stop charging and shoot when no move avoids damage (CHARGE_QUIT; off with --no-charge-quit; 2026-12-28): while A is held
    # (charge_fire = "hold") and every move, including the ones that turn once, loses life within H frames, also look ahead with
    # "release A, then move while shooting". If a move then loses no life, stop charging, take it, and do not charge again for
    # QUIT_FRAMES frames (charge_fire = "quit"). If there is none, keep charging as before.
    # Record 1228_195838, frame 46935: surrounded by zako in the bottom-right corner while charging, a bomb was used (releasing and
    # shooting would still have avoided it right before that)
    CHARGE_QUIT = True
    QUIT_LOOK = 24            # check whether to stop when every move loses life within this many frames
    QUIT_FRAMES = 24
    QUIT_PERIOD = 4           # shooting period after that (frames; half pressed, half released). The first 2 frames are released, then shoot
    BOSS_OBJ = 0x3F00         # the boss body object on 2P's field ($103F00 = field base $10B400 - $7500)

    # Do not go where the boss and the edge close in (BOSS_PIN; off with --no-boss-pin; 2026-12-27): when ORB_AIM_FIRST would aim at
    # a zako that takes the orb before the boss, and the room between the boss (widened by the shot's width) and the edge, on the side
    # of the shooting position, is narrower than BOSS_PIN_ROOM, and BOSS_PIN_LOOK frames later it is still narrow and the boss has come
    # down close to the height of the shooting position (within BOSS_PIN_ABOVE), shoot the boss as usual instead of going after the
    # zako. The lookahead runs only once every BOSS_PIN_EVERY frames; once the boss is seen to come down, this holds for BOSS_PIN_HOLD
    # frames. Record 1227_163159, frame 30800: while aiming at the left edge, the boss came down, closed the way out, and a bomb was used
    BOSS_PIN = True
    BOSS_PIN_ROOM = 28 * DOT
    BOSS_PIN_LOOK = 60
    BOSS_PIN_ABOVE = 40 * DOT
    BOSS_PIN_EVERY = 8
    BOSS_PIN_HOLD = 60
    pin_seen = (-999, False)

    def boss_pin(self, s: State) -> bool:
        """Would going to the current goal (self.goal) get the player caught between the boss and the edge?"""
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
        """Position to shoot the boss from (x, y, "boss", None). None if there is no boss or it is destroyed.
        While it is still coming in and cannot be hit (+$B2 = 0; the boss stays where it appeared), go under that position
        first if BOSS_PREP (self.boss_prep = True)"""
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
        """Remember the boss's health and phase (+$B2), to tell at the end of boss mode whether it was destroyed or left (time up)"""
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
    RESUME_GAP = 3            # if decide was not called for longer than this (e.g. running a plan), choose the move again
    RESUME_NOW = True         # also choose again at once when a plan or a lure ran for only 1-2 frames (disable with --no-start-check; 2026-12-26)
    resume = False            # the input of the previous frame came from a plan or a lure (set by serve when RESUME_NOW is on)
    HURT_LOG = True           # on a hit, show the last 30 frames (frames that were thought about)
    CHASE_BELOW = 0x1C00      # fire from this far below the targeted zako (inside the shot's reach SHOT_RANGE)
    CHASE_MIN_UP = 0x0C00     # if the zako is lower than this above the player's lowest position ($5000), it cannot be shot, so do not target it
    CHASE_THREAT = 24 * DOT   # target first zako that come closer than this within the next 40 frames
    CHASE_DIVE = 0x40         # do not chase zako that come down toward the player faster than this
    SHOT_VY = 0x2C0           # upward shot speed per frame (substitute when there is no RAM; character 3; tss_speeds.SHOT)

    def _plan_path(self, s: State, plan):
        """Player position f(t) after the candidate move (one direction or a per-frame sequence) (t = 0 is now; stays after H frames)"""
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
        """A move (sequence of H frames) toward the center of the nearest reaper's turning circle, staying once there; also returns the center"""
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
        side = 1 if ca * (s.y - d.y) - sa * (s.x - d.x) >= 0 else -1      # player on the left (CCW) or right of the heading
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
        """Frames until a reaper reaches the player if it stays after the candidate move (DEATH_ESC_LOOK + 1 if none does)"""
        if self.DEATH_ESC_CONT:
            return self.death_escape_cont(s, plan)
        L = self.DEATH_ESC_LOOK
        res = death_arrival(s, L, me_path=self._plan_path(s, plan), freeze=self.freeze_left)
        return min((r["hit_t"] for r in res if r["hit_t"] is not None), default=L + 1)

    def death_escape_cont(self, s: State, plan) -> int:
        """Frames until a reaper reaches the player when, after the candidate move (H frames), the player keeps moving in one of the 9 directions; the best of them (DEATH_ESC_CONT_LOOK + 1 if some direction stays clear that long)"""
        # Look ahead through the candidate move (H frames) once and continue in the 9 directions from there; stop a direction
        # once the reaper reaches the player (same result as calling death_arrival 9 times; that took 50-80 ms per decision
        # and the input came 3-4 frames late, so it was made faster)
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
            """Advance from frame t with dirs (input per frame; the last one is held when it runs out); returns the arrival frame
            (L + 1 if it never arrives) and the last state"""
            px, py = me
            k = 0
            while t <= L:
                tx, ty = px, py                       # the reaper aims at the player's position one frame earlier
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

    # Do not get pinned between rising zako and the top edge (RISE_TRAP; --no-rise-trap turns it off): zako of formations 4, 25 etc.
    # turn around low in the field and rise straight up. Right above them, the 24-frame lookahead keeps preferring to dodge upward,
    # and the player is pushed against the top edge with nowhere to go. At the position after the candidate move (H frames), if a
    # rising zako below overlaps horizontally, compute the slack "frames until the zako reaches us even if we flee to the top edge"
    # minus "frames needed to get out sideways"; slack of RISE_CAP or more counts as equal, smaller is worse (compared before gaps etc.)
    RISE_TRAP = True
    RISE_VY = 0x40            # zako moving up at least this fast (Y per frame) count as rising
    RISE_CAP = 30             # slack (frames) of this or more counts as equal
    RISE_STEP = 6             # compare slack in steps of this width

    def rise_slack(self, s: State, plan) -> int:
        """Slack (frames) before being pinned between rising zako and the top edge, at the position after the candidate move
        (RISE_CAP if there is no such danger). If zako below us overlap horizontally, follow the way out to the left and to the
        right, through zako lined up side by side (neighbouring columns etc.). For each zako, "frames until it reaches us even if
        we flee to the top edge" minus "frames until we are past its side"; the minimum is the slack of that direction. A direction
        that runs into the field edge cannot be used. Returns the better of left and right"""
        risers = [o for o in s.objects if o.kind in (1, 2, 3) and o.hp > 0 and o.dy >= self.RISE_VY and abs(o.dx) * 2 <= o.dy]
        if not risers:
            return self.RISE_CAP
        H = self.H
        ex, ey = self._plan_path(s, plan)(H)
        sp = max(self.speed, DOT)
        mb, m = self.ME_BOX, self.MARGIN
        iv = []          # (lo, hi, frames until it reaches us at the top edge): our X inside (lo, hi) overlaps it horizontally
        for o in risers:
            box = o.box or self.OBJ_BOX
            zx, zy = o.x + o.dx * H, o.y + o.dy * H
            ztop = zy + box[1]
            if ztop > ey + mb[0] + m:
                continue                          # already overlapping or above us (the normal lookahead dodges it)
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
                    ok = False                    # runs into the field edge: no way out
                    break
                for lo, hi, tt in cover:
                    e = lo if sgn < 0 else hi
                    slack = min(slack, tt - (abs(e - ex) + sp - 1) // sp)
                x = edge + sgn                    # just past it (if it overlaps the next zako, keep following)
            if ok:
                best = slack if best is None else max(best, slack)
        return best if best is not None else -self.RISE_CAP

    def chase_goal(self, s: State):
        """Firing position (x, y, "chase", None) or None. Target order: approaching zako -> low zako -> zako with little HP"""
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
                continue                              # do not enter the path of zako coming down toward the player (leave it to avoidance)
            gy = max(FIELD_Y[0], min(o.y - self.CHASE_BELOW, FIELD_Y[1]))
            if o.y - gy < self.CHASE_MIN_UP:
                continue                              # too low to shoot (just avoid)
            k = max(1, (o.y - gy) // (self.shot_vy or self.SHOT_VY))   # frames for the shot to reach (approximate)
            gx = min(max(o.x + o.dx * k, FIELD_X[0]), FIELD_X[1])
            gy = max(FIELD_Y[0], min(o.y + o.dy * k - self.CHASE_BELOW, FIELD_Y[1]))
            return (gx, gy, "chase", None)
        return None

    # --- shoot down the remaining formation zako so that the next formation comes sooner (ZAKO_CLEAR; off with --no-zako-clear) ---
    # A formation is made of a few small groups (sets of zako that move the same way), and the group movements (paths) are
    # reused across formations (tss_zako_paths.py). With the path table, the future positions of the remaining zako are looked up,
    # the target whose destruction ends the formation soonest is chosen, and the player moves to a position to shoot it and shoots.
    # The next formation starts about 20 frames after the zako of the current one are gone, so the sooner they are cleared,
    # the sooner the next formation (and its perfect) comes. Clearing happens only when:
    #   - no perfect plan is running (a formation without a plan, after giving up a plan, a broken formation where no plan started, ...)
    #   - the perfect can no longer be made: 2 or more zako gone outside the chain (destroyed by a shot or left the screen),
    #     or 1 with the chain stopped (no blasts left), or with zako expected to remain after the chain that continues from
    #     the blasts on the field now (while the chain goes on and every zako is expected to be destroyed, or it is unknown,
    #     the player only moves to the next shooting position without firing).
    #     Clearing is also allowed while no zako is gone yet (before the trigger) (no plan is running, so it would not become
    #     a perfect anyway; the target is chosen including the chain)
    # The movement is chosen by the lookahead like the other goals (not getting hit comes first). A shot is fired only when the
    # table shows that a shot fired now hits the target (press and release, when a shot object is free). Charged shots come first
    CLEAR_CHAIN_GAP = 3       # once no blasts are left and the count of zako destroyed by explosions has not grown for this many frames, the chain is over
    CLEAR_LOG = True

    # The boss blocks shots (with ORB_AIM_FIRST; 2026-12-27): from below the boss's box (+-26 dots) widened by the shot's width, a shot
    # does not reach the zako above it. Without knowing this, it kept shooting from under the boss's edge until the zako had passed
    WALL_SHOT = 6 * DOT       # half width of a shot

    def _boss_wall(self, s: State):
        """The area of the boss that blocks shots (left, right, bottom, top). None without a boss, after it was destroyed, and early in its
        entrance (while its body part has no box yet)"""
        b = next((o for o in s.objects if o.kind == 20), None)
        if b is None or b.box is None or b.hp <= 0 or not any(o.kind == 21 and o.box for o in s.objects):
            return None
        ylo, yhi, xlo, xhi = b.box
        return (b.x + xlo - self.WALL_SHOT, b.x + xhi + self.WALL_SHOT, b.y + ylo, b.y + yhi)

    def clear_goal(self, s: State, perfect):
        """Goal (x, y, "clear", slot) when clearing, None otherwise"""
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
            # whether the chain goes on: blasts (objects of kind 0) are left, or the count of zako destroyed by explosions just grew
            # (a blast lasts about 30 frames and can catch other zako near its end)
            blasts = any(ram[0x3400 + i * 0x100 + 0x28] and ram[0x3400 + i * 0x100 + 0x7B] == 0 for i in range(30))
            chain_on = blasts or self.logic_t - self.clear_chain[1] <= self.CLEAR_CHAIN_GAP
            if alive:
                self.speed, self.shot_vy = SPD.p2_speeds(ram)
                zc.update(ram)
                zc.wall = self._boss_wall(s) if self.ORB_AIM_FIRST else None
                if nonchain == 1 and chain_on:
                    # the chain after the trigger goes on: if every remaining zako is expected to be destroyed by the chain that
                    # continues from the blasts on the field now, or it is unknown, only move to the next shooting position
                    # without firing (the chain may still make a perfect). If some zako are expected to remain,
                    # the perfect can no longer be made, so fire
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
        """A while clearing: pressed when a shot fired now is known to hit the target, A was not pressed on the previous frame,
        and a shot object is free.
        count: count it in the shots fired (clear_stats) (not counted when building the inputs of lookahead candidates)"""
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

    # Aiming at a zako that takes the orb comes first (ORB_AIM_FIRST; off with --no-orb-aim-first; 2026-12-27): while clearing
    # (clear_goal) aims right now at a zako whose chain also takes the orb (clear_orb_now),
    # (1) shoot at the moment the shot is known to hit even with a sent attack above the player (before, an attack above meant the
    #     usual firing (3 frames pressed, 3 released), which does not look at whether it hits: the zako was hit late and its
    #     blast did not reach the orb)
    # (2) with a boss on our own field, go to the position to shoot that zako, not under the boss (boss_goal)
    # Moves without a hit still come first
    ORB_AIM_FIRST = True

    def fire_override(self, s: State):
        """When the actual A overrides the usual firing (fire_at), that A (0 or FIRE); None when it does not.
        While clearing (clear_fire, when no sent attack is above the player; also with one above, while aiming at a zako whose
        chain takes the orb, when the shot is known to hit: ORB_AIM_FIRST) and while holding fire at the waiting position
        (GOAL_HOLD_FIRE)"""
        if self.goal is None or self.charge_fire is not None:
            return None
        if self.goal[2] == "clear" and not any(o.kind in self.ATTACK_KINDS and o.y > s.y for o in s.objects):
            return self.clear_fire(s, count=False)
        if self.goal[2] == "clear" and self.ORB_AIM_FIRST and self.clear_orb_now and not self.clear_hold:
            if self.clear_fire(s, count=False):
                return FIRE
            # a shot now would hit, but A was pressed in the previous frame: release it (to press again in the next frame)
            if self.prev is not None and self.prev[2] & FIRE and ZAKO_CLEAR.fire_now(s.x, s.y, self.shot_vy or self.SHOT_VY):
                return 0
            # it would not hit: the usual firing (shoots down attacks coming from above)
        if (self.goal[2] == "wait" and max(abs(s.x - self.goal[0]), abs(s.y - self.goal[1])) <= self.GOAL_HOLD_FIRE
                and not any(o.kind in (1, 2, 3) for o in s.objects)):
            return 0
        return None

    # lure sent attacks (those flying in parabolas) to the screen edge (when not running a plan; see lure_goal)
    LURE = True
    LURE_IN = 10 * DOT        # wait this far inside the edge (touching the edge leaves no room to dodge)
    LURE_LOW = 0x1800         # upper limit of the waiting height (up to this far above the bottom)
    # Also watch attacks before they appear (ATT_QUEUE; --no-attack-queue disables; 2026-12-18): attacks sent by 1P's chain
    # explosions are put in a queue (tss_attack_formula.queued) and come out one every 9 ticks. The launch times of queued
    # attacks (tick they come out + LAUNCH_WAIT) are also used when deciding to move to the edge (lure_goal) (waiting until
    # they appear is sometimes too late to reach the far edge)
    ATT_QUEUE = True
    # Judging whether our Normal Attacks get caught in the opponent's chain (ENGULF_COUNT; --engulf-count enables;
    # 2026-12-18; counting only): after a Normal Attack we sent (kind 10 on the opponent's field) launches, every ENGULF_EVERY
    # ticks the simulator runs ENGULF_LOOK ticks ahead from that state (both players are assumed to keep their current
    # input), and if it turns into an explosion (kind 0) it is judged "caught". A caught Normal Attack is sent back as a
    # Reverse Attack.
    # It looks ahead only once per frame, after the reply is sent and before the next state arrives (it does not delay
    # deciding). Prototype on 2 records: caught 247 of 248 caught attacks, mostly 20-50 ticks before; 21 false alarms;
    # about 1.9 ms per run
    ENGULF_COUNT = False
    ENGULF_EVERY = 5
    ENGULF_LOOK = 60
    ENGULF_SLOTS = range(2, 18)   # slots on the opponent's field that sent attacks use
    ATTACK_KINDS = (9, 10, 11, 12)
    DEATH_LOOK = DEATH_LOOK   # how many frames ahead to check reaper arrival (death_arrival)
    DEATH_LOG = False         # --death-log: show reaper arrival predictions
    # How to pick the direction to flee from reapers (DEATH_ESCAPE; --no-death-escape turns it off): while a reaper is on the field,
    # assume the player stays after the candidate move (H frames) and compare how many frames until a reaper reaches it
    # (death_arrival); later is better. Choosing only by hits within 24 frames drove the player into corners and edges while
    # fleeing, and without bombs it got caught (2026-12-06 MAME test: every 2P loss was a reaper catch with no bombs left).
    # Room to the edges (up to DEATH_ROOM) is also compared before the gap
    DEATH_ESCAPE = True
    DEATH_ESC_LOOK = 180      # how many frames ahead to check for a reaper reaching the player
    DEATH_ESC_STEP = 15       # compare the frames until it reaches in steps of this size (close values are decided by the gap etc.)
    # Upper limit on the frames until a reaper reaches the player (DEATH_ESC_CAP; change with --death-esc-cap): at or beyond this,
    # every move counts as equal. Without the cap, the place farthest from the reaper (the opposite corner) always looked best and
    # the player ran into corners and was caught (2026-12-07 test: with no bombs the player ran into the bottom-right corner,
    # stayed there and was caught by a reaper coming from the top left)
    # The cap was lowered from 60 to 30 (2026-12-08 versus-mode test: with no bombs the player kept running down-left away from a
    # reaper coming from the top right and was caught in the bottom-left corner; with a cap of 60 the moves toward the corner still
    # looked later to be reached than the others. In a simulator test starting from 32 scenes where a reaper caught the player in
    # earlier tests, a cap of 60 was caught in 1 and caps of 30 and 20 in none)
    # (120 when DEATH_ESC_CONT (below) is used; main() decides. The class value is for DEATH_ESC_CONT = True)
    DEATH_ESC_CAP = 120
    # Compare by fleeing while moving on (DEATH_ESC_CONT; --no-death-esc-cont turns it off): assuming the player stays after the
    # candidate move made moves toward corners and edges far from the reaper look best, and the player was driven into corners
    # and caught (2026-12-08 versus-mode tests: every lost round was a reaper catching the player with no bombs, many of them in
    # corners or at edges). Compare by the most frames until a reaper reaches the player when, after the candidate move, the
    # player keeps moving in one of the 9 directions (moves that slip past the reaper's side look good).
    # Simulator test (64 scenes where a reaper caught the player in earlier tests, running the game for 400 frames): comparing
    # by staying, the player was caught in 7; comparing by moving on, in 1 (a scene no move escapes). The cap becomes 120
    DEATH_ESC_CONT = True
    DEATH_ESC_CONT_LOOK = 120   # how many frames ahead to check when the player keeps moving
    # Move toward the reaper's turning-circle center (DEATH_CENTER; --no-death-center turns it off): a reaper can only turn a limited
    # angle per frame, so it cannot get inside the circle of radius = speed / turn angle per frame (confirmed in the simulator on
    # 2026-12-07: a player standing at the center of the turning circle, or inside it, was not reached in 600 frames at the initial,
    # middle and maximum speeds). With a reaper present, add a candidate that heads for the center of the nearest reaper's current
    # turning circle (the circle turning toward the player's side) and stays there (compared by the lookahead like the others)
    DEATH_CENTER = True
    # Keep heading for the center (CENTER_HOLD; --center-hold 0 turns it off): once chosen, keep heading for that center until
    # reaching it (at most CENTER_HOLD frames). Re-choosing every frame swapped it with other moves, the player jittered in place
    # and a reaper caught it (2026-12-07 test, round 3). Another candidate is chosen only if its real hit comes later
    CENTER_HOLD = 40
    DEATH_ROOM = 32 * DOT     # while a reaper is on the field, this much room to the edges counts as enough
    # Compare the reaper items before "the later the boxes get close" even while bombs remain (DEATH_FIRST, 2026-12-17): with
    # bombs, the reaper items were compared later, so the agent was driven into corners by a reaper or rows of zako and used a
    # bomb (2 of the 3 bombs in the record 20261217_213109. In tests running the agent in the simulator from the recorded
    # states, bombs were used in 17 of 31 runs -> 6. Whether life really drops is still compared first, as before).
    # MAME test against character 12 (character 3, 68 rounds): hits per 10 minutes 2.04 -> 1.11, bombs 5.54 -> 4.56
    DEATH_FIRST = True
    AIM_KINDS = (10, 11, 12)  # attacks that fly in a parabola aimed at the player's X at the frame of launch
    LAUNCH_WAIT = 27          # game logic runs from appearing to launching (297 of 366 in MAME were 27)
    LURE_LEAD = 6             # start heading out this many frames earlier than needed to reach the edge
    LAND_WITHIN = 140         # for this many frames after launch, stay away from the column where the attack lands
    AWAY_DX = 28 * DOT        # if this far or more from the landing column, no moving away
    ATT_LOG = bool(__import__("os").environ.get("TSS_ATT_LOG"))

    HURT_KIND = {1: "zako", 2: "bubble", 3: "orb", 5: "reaper", 9: "attack9", 10: "normal", 11: "reverse", 12: "extra",
                 20: "boss", 21: "boss-part", 22: "boss-shot", 23: "boss-shot"}

    def track_hurt(self, s: State, in_plan: bool):
        """Called every frame (also while running plans, while stunned, and on frames returned without thinking). Counts a hit
        when the player's life ($10D014) drops. Previously this was compared only on frames that were thought about (decide),
        so hits whose life drop happens while stunned were mostly not counted.
        Hits are counted only from the detected start of a round until either life becomes 0 (the round is decided).
        in_plan: whether a plan was running

        Start of a round: both player slots ($102528, $105928) go from unused to used, the in-game time ($10BB0A, reset to 0 at
        the start of a round) is near 0, and both lives are 40 (the maximum). The RAM test at boot also fills the player slots
        and looks "in round", but the lives are 0 or above 40 there, so it is not taken as a start.
        When the agent connects in the middle of a round, that round is counted from there (when lives are 1-40; shown as
        "mid-round"). When a round ends, its hits are summarized"""
        r = s.ram
        if r is None:
            self.prev_hurt_state = None
            return
        in_round = r[0x2528] != 0 and r[0x5928] != 0
        life, opp = r[0xD014], r[0xC014]
        clock = (r[0xBB0A] << 8) | r[0xBB0B]
        p = self.prev_hurt_state
        hr = self.hurt_round
        fresh = in_round and life == 40 and opp == 40 and clock < 60     # the form of a round start
        if hr is not None and (not in_round or (p is not None and not p[2]) or (fresh and clock < hr["clk"])):
            self.end_hurt_round()                        # the round ended (player slots freed, or frames were skipped and it is already the next round)
            hr = None
        if hr is None and in_round and 0 < life <= 40 and 0 < opp <= 40:
            if fresh and (p is None or not p[2] or self.hurt_rounds_n > 0):
                hr = self.start_hurt_round(clock, partial=False, ticks=s.ticks)
            elif self.hurt_seen == 0:                    # the first frame seen after connecting is already mid-round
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
            hr["over"] = True                            # decided; later life changes are not counted
            hr["t"] = self.hurt_elapsed(hr, clock, s.ticks)
            hr["result"] = "draw" if life == 0 and opp == 0 else ("lost" if life == 0 else "won")
        # nearest harmful object (a guess at what hit; distance from the player's position)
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
        # the in-game time is reset to 0 at round start, so when joined mid-round, count from 0 (matches the Lua elapsed time)
        self.hurt_round = {"n": self.hurt_rounds_n, "c0": 0 if partial else clock,
                           "k0": None if ticks is None else ((ticks - clock) if partial else ticks) & 0xFFFFFFFF,
                           "partial": partial, "hurt": 0, "life": 0, "plan": 0, "over": False, "t": None, "result": None}
        if self.HURT_LOG:
            print(f"[hurt] round {self.hurt_rounds_n} start" + (" (joined mid-round: counting from here)" if partial else ""),
                  file=sys.stderr, flush=True)
        return self.hurt_round

    @staticmethod
    def hurt_elapsed(hr: dict, clock: int, ticks: Optional[int]) -> int:
        """In-game time since the round start (logic steps). When the Lua count (ticks) arrives, count with it
        ($10BB0A stops at 999.98 s, ticks does not). Otherwise the difference of $10BB0A"""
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
        """Call every frame (also while running a plan). Records the appearance and launch of sent attacks (kinds 10-12).
        att_track[slot] = {"appear": frame it appeared, "launch": frame it launched, "land_x": X aimed at (player X at launch)}"""
        live = set()
        # time is counted in game logic runs ($10BB0A) (slowdown and effects make it drift from MAME frames)
        # Use the count from the Lua (s.ticks; does not stop at the 999.98 s cap) when it is sent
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
            # check the formation zako's paths against the table (states in the middle of the game logic are not used:
            # only some of the objects have moved)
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
                    a["launch"] = -1                      # first seen after launch (aimed X unknown)
                elif self.ATT_QUEUE:
                    self._queue_check(o.kind, now)
            if moving and a["launch"] is None:
                a["launch"] = now
                a["land_x"] = self.prev_x if self.prev_x is not None else s.x   # player X just before the launch frame
                if self.goal is not None and self.goal[2] == "lure":
                    self.stats["launch_lured"] = self.stats.get("launch_lured", 0) + 1
                self.stats["launch"] = self.stats.get("launch", 0) + 1
                if a["appear"] is not None:
                    w = self.stats.setdefault("wait", {})
                    w[now - a["appear"]] = w.get(now - a["appear"], 0) + 1
                self.stats["launch_edge"] = self.stats.get("launch_edge", 0) + (
                    min(a["land_x"] - FIELD_X[0], FIELD_X[1] - a["land_x"]) < 16 * DOT)
            # horizontal distance to the player when it came down and crossed the player's height (statistics on luring; also while running plans)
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
                # attacks predicted midway through a plan to "approach the plan position": closest actual distance (dots)
                self.stats.setdefault("aim_" + a["aim"], []).append(a["mind"] // DOT)
        self.prev_x = s.x
        # reaper: if staying at the current position, does it reach, and after how many frames (every frame; also while running plans)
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
                # show when reaching/not reaching changes, and every 30 frames
                if prev is None or prev[0] != key or s.frame - prev[1] >= 30:
                    self.death_logged[d.slot] = (key, s.frame)
                    print(f"[death] f{s.frame} slot{d.slot} at {d.x:04x},{d.y:04x} me {s.x:04x},{s.y:04x}: "
                          + (f"reaches me in {r['hit_t']} frames" if r["hit_t"] is not None else
                             f"does not reach me (closest {max(0, r['min_gap']) // DOT} dots at +{r['min_t']}"
                             + (f", leaves the field at +{r['exit_t']}" if r["exit_t"] else "") + ")"),
                          file=sys.stderr)

    def _engulf_track(self, s: State, now: int):
        """Every frame (from observe): watch our Normal Attacks on the opponent's field launch and what becomes of them, and
        compare with the judgement (engulf_judge)"""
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
                key = f"engulf_{'yes' if pred else 'no'}_{'yes' if true else 'no'}"   # judged_actual
                st[key] = st.get(key, 0) + 1
                if pred and true:
                    h = st.setdefault("engulf_lead", {})          # how many ticks before being caught it was first judged (by 10)
                    b = (now - e["first"]) // 10 * 10
                    h[b] = h.get(b, 0) + 1
                    h = st.setdefault("engulf_when", {})          # actual tick minus predicted tick of being caught
                    d = max(-9, min(9, now - e["at"]))
                    h[d] = h.get(d, 0) + 1
                e = None
            if k == 10 and e is None and any(ram[o + 0x0C:o + 0x10]):
                self.engulf[i] = {"first": None, "at": None, "next": now}

    def engulf_judge(self, s: State, sim) -> bool:
        """Call after sending the reply: look ahead for just one Normal Attack whose judging time has come. True if it looked ahead"""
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
        """Read the queue (tss_attack_formula.queued). The one from the previous game tick is kept for comparing with attacks
        that come out (_queue_check)"""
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
        """An attack (kind 10-12) came out standing still: compare with the prediction for the head of the queue one tick
        earlier (statistics only)"""
        st = self.stats
        q = self.q_prev[0] if self.q_prev and self.q_prev_t is not None else None
        if q is None:
            st["queue_unseen"] = st.get("queue_unseen", 0) + 1         # came out on the tick it was queued (not known in advance)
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
            h = st.setdefault("queue_lead", {})          # from first seen in the queue to coming out (grouped by 9 ticks)
            b = (now - f) // 9 * 9
            h[b] = h.get(b, 0) + 1

    def lure_goal(self, s: State):
        """(x, y, "lure" / "away", None) or None

        Sent attacks that fly in parabolas (kinds 10, 11, and some of 12) stop and wait 27 game logic runs after appearing,
        then fly toward the player's X at the launch frame (+ a random offset per attack, mostly ±12 dots).
        Moving after launch does not change the aim (confirmed in the simulator). So:
          1. go just inside the nearer edge in time for the next launch (do other things until then)
          2. move to the position farthest from the column where launched attacks land (the aimed X)"""
        mid = (FIELD_X[0] + FIELD_X[1]) // 2
        speed = max(self.speed, DOT)
        side = self.lure_side if self.lure_side is not None else (-1 if s.x < mid else 1)
        lx = FIELD_X[0] + self.LURE_IN if side < 0 else FIELD_X[1] - self.LURE_IN
        pend = [a["appear"] + self.LAUNCH_WAIT - self.logic_t for a in self.att_track.values()
                if a["launch"] is None and a["appear"] is not None]
        pend = [t for t in pend if t >= -2]
        need = abs(s.x - lx) // speed + self.LURE_LEAD
        # while no slot is free for them (blocked), it is not known when they come out, so they are not counted
        qpend = ([q["eta"] + self.LAUNCH_WAIT for q in self.att_queue if q["kind"] in (10, 11) and not q["blocked"]]
                 if self.ATT_QUEUE else [])
        if qpend and min(qpend) <= need and not (pend and min(pend) <= need):
            self.stats["lure_queue"] = self.stats.get("lure_queue", 0) + 1    # frames that started moving to the edge because of the queue
        pend += qpend
        if pend and min(pend) <= need:
            self.lure_side = side
            y = max(FIELD_Y[0], min(s.y, FIELD_Y[0] + self.LURE_LOW))
            return (lx, y, "lure", None)
        if not pend:
            self.lure_side = None
        # move away from the landing column of launched attacks
        cols = [a["land_x"] for a in self.att_track.values() if a["land_x"] is not None
                and self.logic_t - a["launch"] <= self.LAND_WITHIN]
        if cols:
            best = max(range(FIELD_X[0] + self.LURE_IN, FIELD_X[1] - self.LURE_IN + 1, 2 * DOT),
                       key=lambda x: (min(abs(x - c) for c in cols), -abs(x - s.x)))
            if min(abs(s.x - c) for c in cols) < self.AWAY_DX or abs(best - s.x) > 4 * DOT:
                return (best, s.y, "away", None)
        return None

    # --- Moving to a safer position (SAFE_SPOT) -------------------------------------------------------
    # When no attack hits soon (life does not drop in the H-frame lookahead), and continuing the current movement (stay in place
    # without a goal, or go to the goal and stop) for SAFE_LOOK frames would bring the boxes' gap to attacks etc. below SAFE_WANT,
    # make the nearby position (within SAFE_REACH of the player, every SAFE_STEP) with the largest gap when going there and staying
    # (on ties, more room to the edges, then closer) the goal ("safe"). Move only when the gap becomes at least SAFE_GAIN larger.
    # Object movement comes from one simulator lookahead with no input (staying); without --rom, objects keep their current velocity.
    # In the replay of the 2026-12-06 match against 1.2.1, the player stayed still for 18-40 frames at the luring position or where
    # a plan was abandoned, and was hit by curving extra attacks
    SAFE_SPOT = False
    SAFE_LOOK = 48
    SAFE_EVERY = 8            # check again every this many frames (right away when a new dangerous object appears)
    SAFE_WANT = 12 * DOT
    SAFE_GAIN = 4 * DOT
    SAFE_CAP = 20 * DOT       # gaps at least this large count as equal
    SAFE_STEP = 16 * DOT
    SAFE_REACH = 48 * DOT
    # objects checked: reapers, sent attacks, boss-related. Formation zako are excluded (zako naturally come to plan waiting positions
    # and zako-chasing positions; contact with zako is avoided by the H-frame lookahead)
    SAFE_KINDS = (5, 9, 10, 11, 12, 20, 21, 22, 23)
    # however, a candidate position is not chosen if the boxes' gap to formation zako becomes this or less and closer than with
    # the current movement (2026-12-06 MAME test: choosing positions without zako raised zako contacts from 1 to 7 in 10 rounds)
    SAFE_ZAKO = 4 * DOT

    def _safe_tracks(self, s: State):
        """For the next SAFE_LOOK frames: dangerous objects [(x, y, box), ...] and the player's box (per frame)"""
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
        """Smallest boxes' gaps over SAFE_LOOK frames when heading straight to (gx, gy) and staying there:
        (gap to SAFE_KINDS objects, gap to formation zako) (both capped at SAFE_CAP)"""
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
        """The SAFE_SPOT goal (x, y, "safe", None), or None (the current movement is fine)"""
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
                        continue                  # do not move where formation zako would nearly touch (closer than now)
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
        self.safe_cache = None    # (frame checked, result of safe_spot)
        self.att_track = {}
        self.att_queue = []       # attacks before they appear (tss_attack_formula.queued; read every frame when ATT_QUEUE)
        self.q_prev, self.q_prev_t, self.q_t = [], None, None
        self.q_first, self.q_first_prev = {}, {}
        self.engulf = {}          # slot on the opponent's field -> judgement of our Normal Attack (ENGULF_COUNT)
        self.death_info = []      # arrival predictions per reaper (return value of death_arrival; same order as s.deaths)
        self.death_logged = {}
        self.freeze_start = None
        self.freeze_left = 0
        self.prev_x = None
        self.logic_prev = None
        self.logic_t = 0
        self.lure_side = None
        self.goal = None          # (x, y, "wait" / "decoy", key): waiting position for the next formation (tss_perfect_play.PerfectPlayer.prep_goal)
        self.fire_timer = 0
        self.charge_fire = None     # charged shot (set every frame by tss_charge.ChargeEX): None / "hold" (keep A pressed) / "release"
        self.boss_mode = False      # BOSS_RUSH: shooting the boss now
        self.boss_since = 0
        self.boss_frames = 0
        self.boss_prep = False      # BOSS_PREP: the boss is still coming in; going under it first
        self.boss_hittable = None   # frame the boss could first be hit in this boss mode
        self.boss_dead = False
        self.boss_last = (0, 0)     # (health, phase) last seen
        self.boss_kills = 0
        self.boss_escapes = 0
        self.plan = STAY          # direction currently being held
        self.plan_age = 0
        self.speed = 2 * DOT      # player movement per frame (from the P ROM table if RAM is available; otherwise learned from movement)
        self.shot_vy = None       # upward shot speed per frame (P ROM table)
        self.prev = None          # previous frame's (x, y, direction pressed)
        self.round_t = 0          # frames since the start of the round
        self.plan_seq = []        # sequence of directions to press (for moves that change direction midway)
        self.clear_plan = None    # clearing the remaining zako (clear_goal): result of ZakoClear.plan
        self.clear_chain = (None, 0)   # (zako destroyed by explosions $10D50F, time it last grew)
        self.clear_since = None   # time clearing started (game logic runs)
        self.clear_hold = False   # waiting for the chain after the trigger (no firing)
        self.clear_errors = 0
        self.clear_stats = {"episodes": 0, "frames": 0, "shots": 0, "orb_aims": 0}
        self.clear_orb = False    # clearing picked a target whose chain also destroys the orb (logged once)
        self.clear_orb_now = False   # whether the target aimed at now (on the last frame clear_goal ran) is such a one
        self.fire_hold = False    # the orb charge (tss_orb_charge) holds A during a plan (the lookahead of the rest of the plan holds it too)
        if ZAKO_CLEAR is not None:
            ZAKO_CLEAR.zp.reset()
        self.stats = {"zako_frames": 0, "zako_still": 0, "zako_fire": 0, "hurt": 0,   # statistics while not running a plan
                      # hits (track_hurt; also counted while running plans): count, life lost, in a plan, nearest harmful object
                      "hurt_plan": 0, "hurt_life": 0, "hurt_by": {},
                      "rounds": 0, "hurt_rounds": []}   # number of rounds counted, and hits per round
        self.prev_hurt_state = None
        self.hurt_round = None            # the round whose hits are being counted (track_hurt)
        self.hurt_rounds_n = 0
        self.hurt_seen = 0                # frames whose RAM track_hurt has seen
        self.hist = []
        self.seen_attacks = set()
        self.emergencies = 0      # number of times moves changing direction midway were examined
        self.frame_t0 = None      # when this frame's state arrived (time.perf_counter(); set by serve)
        self.budget_cuts = 0      # number of times some candidates were not evaluated because of the time limit (EVAL_BUDGET_MS)
        self.charge_quits = 0     # times charging was stopped to shoot (CHARGE_QUIT)
        self.quit_at = None       # when charging was stopped (game logic count; only for QUIT_FRAMES frames after that)
        self.quit_t0 = 0          # fire_timer at that time
        self.budget_skips = 0     # number of times moves changing direction midway were not examined because of the time limit
        self.death_center_n = 0   # DEATH_CENTER: frames the center move was chosen
        self.death_center_on = False
        self.center_lock = None     # CENTER_HOLD: (x, y, until frame)
        self.center_holds = 0
        self.prev_threat_ids = set()
        self.prev_sig = None      # positions of the player and objects in the previous frame (to judge whether the field is stopped)
        self.frozen = 0           # number of frames the field has been stopped
        self.freeze_planned = False   # whether a move was chosen while stopped
        self.prev_lc = None
        self.prev_vel = {}
        self.plan_goal = None     # goal position when the move was chosen
        self.last_gap = 0         # box gap of the chosen move (minimum over H frames)
        self.last_real = 0        # frame life really drops with the chosen move (H + 1 if it does not)
        self.replans = 0          # number of times the move was chosen again (lookaheads done)
        self.last_frame = None
        if GAME_SIM is not None:
            GAME_SIM.record_boxes = True

    # --- firing: press and release (holding charges a shot) -------------------------------
    def fire_at(self, t: int) -> int:
        """A to press t frames later (t = 1 is the next frame). While shooting a boss (boss_mode), period BOSS_FIRE_PERIOD.
        While charging a shot (charge_fire = "hold") keep A pressed; when releasing ("release"), release it for 2 frames"""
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

    # --- desired direction when there is no danger ---------------------------------------------
    def preferred(self, s: State) -> int:
        # move ahead to the waiting position (or decoy position) of the next formation (set by PerfectPlayer.prep_goal)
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

    # --- evaluate one candidate: (first hit frame, minimum gap) ------------------------
    def _cand_fires(self, s: State, fire=True):
        """A added to a lookahead candidate (sequence for t = 1..H). fire = False: no firing. Decided the same way as the A
        actually sent (fire_ok, fire_override)"""
        if not fire:
            return [FIRE if self.fire_hold else 0] * self.H
        if self.FIRE_MATCH:
            ov = self.fire_override(s)
            if ov is not None:
                if self.goal[2] == "clear" and any(o.kind in self.ATTACK_KINDS and o.y > s.y for o in s.objects):
                    # with an attack above (ORB_AIM_FIRST): after a shot now, release; after a release now, shoot and release again. Then
                    # the usual firing is assumed to go on (without the shot after the release, moves that get through by shooting
                    # down the attack looked dangerous)
                    head = [FIRE, 0] if ov else [0, FIRE, 0]
                    return head + [self.fire_at(t) for t in range(len(head) + 1, self.H + 1)]
                return [ov] + [0] * (self.H - 1)
        if not self.fire_ok(s):
            return [0] * self.H
        return [self.fire_at(t) for t in range(1, self.H + 1)]

    def _cand_args(self, s: State, plan, fire=True):
        """plan: a direction (same for all frames) or a sequence of directions per frame (length H).
        fire: add the usual firing (press and release) (False: plan input as is; for looking ahead the rest of a plan)"""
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
        """Run the move plan (with the same A as the candidates) and return (the frame where the freeze at the start of a
        Fever ($10BB42 not 0) begins, the frame where the life drops, counting only the frames that are not frozen).
        If no freeze begins within FREEZE_PROBE frames, stop there with None for the freeze. If the life does not drop,
        look + 1. After H frames, keep holding the last direction"""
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
        """Is there an orb (kind 3) on either field?"""
        m = s.ram
        return any(m[o + 0x28] and m[o + 0x7B] == 3 for a in (0x3400, 0x0000) for o in range(a, a + 30 * 0x100, 0x100))

    def freeze_check(self, s: State, scored, plan, ev):
        """The check that looks past the freeze (see FREEZE_LOOK). Returns (the move to use, its evaluation, bomb before the freeze)"""
        st = self.stats
        t0 = time.perf_counter()
        st["freeze_probe"] = st.get("freeze_probe", 0) + 1
        out = (plan, ev, False)
        # First run only FREEZE_PROBE frames to see whether a freeze begins (most cases end here; a state that does not reach
        # the first frame boundary also spins only for this many frames)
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
        """Evaluate each candidate in plans (direction, or per-frame direction sequence). Sequence of results in the same form as score_candidate.
        share: candidates whose first share frames are the same look ahead that part only once (with the C evaluation; same results).
        deadline: a time.perf_counter() value. After it, the remaining candidates are not evaluated and their result is None
        (with the C evaluation; the first candidate is always evaluated)"""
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
        """Evaluate all MOVES candidates (holding the same direction) (same order as MOVES; see score_candidate)"""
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
        # bomb coin: assumed to move at its current movement and bounce at the field edges (face changes unknown, so ignored)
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
            # finish evaluating within FRAME_EVAL_MS of the state's arrival (for frames with long computation before the decision; use at least EVAL_MIN_MS)
            deadline = min(deadline, max(self.frame_t0 + FRAME_EVAL_MS / 1000.0, t_dec + EVAL_MIN_MS / 1000.0))
        # player speed and shot speed: from the P ROM table by character ($10D007) and whether after touching a formation ($105978)
        if s.ram is not None:
            self.speed, self.shot_vy = SPD.p2_speeds(s.ram)
        # if RAM has not arrived, learn the player's movement (for prediction without --rom)
        elif self.prev and self.prev[2] & (LEFT | RIGHT):
            d = abs(s.x - self.prev[0])
            if 0 < d < 8 * DOT:
                self.speed = max(self.speed, d)

        # field stopped (whole game stopped, slowdown): if the player and objects are at the same positions as the previous frame, input has no effect.
        # A move chosen once while stopped (plan_seq: per-frame sequence for the remaining stop and after movement resumes)
        # is used in order without lookahead. Choose again when fewer than FREEZE_KEEP frames remain (2026-12-04 test play:
        # while the game stopped for about 40 frames, every direction was predicted to hit after the stop, so moves changing direction midway were
        # examined every frame (150-190 ms per frame), replies were late, and the bomb right after movement resumed was 3 frames late and the player was hit)
        sig = (s.x, s.y, tuple(sorted((o.slot, o.kind, o.x, o.y) for o in s.objects)))
        # how many game logic runs ($10BB0A) since the last decision (one lookahead frame is one game logic run.
        # 0 on slowed-down frames, 2 or more if replies were late and frames were skipped). The chosen move sequence is advanced by this many
        # when the count from the Lua (s.ticks) is sent, use it, also after the 999.98 s cap
        if s.ticks is not None:
            lc, wrap = s.ticks, 0xFFFFFFFF
        else:
            lc, wrap = (int.from_bytes(s.ram[0xBB0A:0xBB0C], "big") if s.ram is not None else None), 0xFFFF
            if lc == LOGIC_CAP:
                lc = None                                      # stuck at the cap: count one step per frame
        ticks = 1
        if lc is not None and self.prev_lc is not None:
            ticks = (lc - self.prev_lc) & wrap
            if ticks > self.RESUME_GAP + 2:
                ticks = 1                                  # e.g. the round changed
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

        # frames since the start of the round (passed to the trained evaluation; a jump in frames means a new round)
        if self.last_frame is None or s.frame != self.last_frame + 1:
            self.round_t = 0
        else:
            self.round_t += 1
        if self.resume or self.last_frame is None or not (0 < s.frame - self.last_frame <= self.RESUME_GAP):
            # decide is not called while running a plan (etc.). On the first frame back, do not use the remainder of the move chosen before the plan;
            # choose again at once (previously it kept the old move for up to 2 frames after returning and was hit).
            # Also choose again when the plan ran for only 1-2 frames (resume; 2026-12-26): before, this was treated like frames skipped by lag,
            # and the move chosen because "it is not hit if the firing goes on" was kept although the plan had stopped the firing, and the agent was
            # hit (record 1219_230746, frame 21668: in the bottom-right corner, the plan of formation 11 ran for just 1 frame while an attack
            # falling from right above was being shot down)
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
                self.goal = bg            # a zako that takes the orb comes first when it can be aimed at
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
                self.goal = self.lure_goal(s)         # position to lure sent attacks to the edge / position to leave the lured edge
            if self.goal is None and self.CHASE:
                self.goal = self.chase_goal(s)        # position to chase and shoot remaining formation zako
        threats = any(o.kind in DODGE_KINDS for o in s.objects)
        # new dangerous objects (non-zako) and goal changes: choose again at once (REPLAN_SAFE)
        others = [o for o in s.objects if o.kind in DODGE_KINDS and o.kind not in (1, 2)]
        cur_ids = {(o.slot, o.kind) for o in others}
        fresh = bool(cur_ids - self.prev_threat_ids)
        if self.SAFE_SPOT and self.last_real > self.H and self.last_first_hit > self.H:
            # no attack hits soon: if continuing the current movement gets dangerous, make a safer position the goal
            try:
                sg = self.safe_spot(s, fresh)
            except Exception as e:
                sg = None
                print(f"[safe] failed ({e})", file=sys.stderr)
            if sg is not None:
                self.goal = sg
        self.prev_threat_ids = cur_ids
        # objects that launched (sudden change in movement) also trigger choosing again (e.g. a waiting sent attack launching)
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
        # whether to go get the bomb coin (bombs fewer than 8 and a bomb coin is out)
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
                """While a reaper is on the field: (frames until it reaches (in DEATH_ESC_STEP steps), room to the edges (up to DEATH_ROOM))"""
                if not reaper:
                    return (0, 0)
                k = tuple(plan) if isinstance(plan, (list, tuple)) else plan
                if k not in death_cache:
                    death_cache[k] = self.death_escape(s, plan)
                return (min(death_cache[k], self.DEATH_ESC_CAP) // self.DEATH_ESC_STEP, min(room, self.DEATH_ROOM))

            rise_cache = {}
            rising = bool(self.RISE_TRAP and any(o.kind in (1, 2, 3) and o.dy >= self.RISE_VY for o in s.objects))

            def rise_key(plan):
                """slack before being pinned by rising zako at the top edge (in steps of RISE_STEP, capped at RISE_CAP)"""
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
                # with no bombs (being caught by the reaper cannot be prevented), compare the reaper items before "the later the
                # boxes get close" (MAME test of 2026-12-07: comparing the boxes first kept the agent in a corner while avoiding
                # nearby attacks, and the reaper caught it). With DEATH_FIRST, also while bombs remain
                dk_first = dk if s.bombs == 0 or self.DEATH_FIRST else (0, 0)
                # 1) the later life really drops the better (not dropping is best)
                # 2) the later the boxes get close (hit with the margin judgement) the better
                # 2.5) while a reaper is on the field: the later it reaches the player after the move the better, and DEATH_ROOM or more
                # 2.6) the more slack before being pinned between rising zako and the top edge the better (RISE_TRAP; RISE_CAP or more is equal)
                # 3) gaps of COIN_GAP or more count as equal (within that, prefer the coin)
                # 4) bombs increase 5) do not collect the coin on the points face 6) approach the bomb coin
                # 7) ROOM or more room to the edges (not cornered at edges or corners)
                # 8) trained evaluation (--value) 9) larger gap 10) desired direction 11) current direction (avoids wobbling)
                # while charging, cap the gap of 3) at CHARGE_SAFE (more than that counts as equal, and the room to the edges of 7) comes first)
                holding = self.charge_fire == "hold" and self.CHARGE_SAFE is not None
                if self.goal is not None:
                    # while heading to the next formation's waiting position, if the gap is GOAL_GAP or more, prefer the desired direction over gap size
                    # if the waiting position is near the edge, relax the room-to-edge condition to that position's room
                    # directions toward the goal stop at the goal, so compare the goal's room, not the room after holding 24 frames (at the wall)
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
                # continuation of a move that changes direction midway (keep it if still good after choosing again)
                plans.append(self.plan_seq + [self.plan_seq[-1]] * (self.H - len(self.plan_seq)))
            center = cseq = calias = None
            lock = self.center_lock
            if lock is not None and (not s.deaths or s.frame > lock[2]
                                     or max(abs(s.x - lock[0]), abs(s.y - lock[1])) <= max(self.speed, DOT)):
                lock = self.center_lock = None
            if use_sim and self.DEATH_CENTER and s.deaths:
                # keeping on toward the center (CENTER_HOLD)
                cseq, center = self.center_plan(s, target=(lock[:2] if lock is not None else None))
                if cseq and cseq == [cseq[0]] * self.H:
                    calias = cseq[0]          # same as one of the 9 directions
                elif cseq and cseq not in plans:
                    plans.append(cseq)
            if use_sim and self.boss_mode and self.goal is not None and self.goal[2] == "boss":
                # Go right below the boss and stop there (holding one direction for H frames comes too close to the boss and loses)
                gseq = self._seq_to(s, self.goal[0], self.goal[1])
                if gseq != [gseq[0]] * self.H and gseq not in plans:
                    plans.append(gseq)
            if use_sim and self._c_score_ok(s):
                # In case of a time limit, evaluate the important candidates first: the move being continued, the move toward
                # the center, etc. (sequences) -> the current direction -> the preferred direction -> other directions (MOVES order).
                # This only changes the evaluation order; the comparison is unchanged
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
            # if holding any direction makes life drop within H frames, also examine moves that change direction midway:
            # press each of the EMERGENCY_FIRST best directions for EMERGENCY_SWITCH frames, then hold another direction
            if (use_sim and self.EMERGENCY_FIRST > 0 and scored[0][2][6] <= self.H
                    and deadline is not None and time.perf_counter() >= deadline):
                self.budget_skips += 1             # past the time limit: do not examine moves changing direction midway
            elif use_sim and self.EMERGENCY_FIRST > 0 and scored[0][2][6] <= self.H:
                firsts = []
                for _, m, _ in scored:            # if continuing a move that changes direction midway, use its first direction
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
                    q = self.quit_moves(s, key, k, deadline)      # can it be avoided by releasing the charge and shooting
                    if q:
                        scored = q
            is_center = (lambda m: center is not None and ((isinstance(m, list) and m == cseq) or
                                                           (calias is not None and m == calias)))
            if lock is not None and self.CENTER_HOLD and not is_center(scored[0][1]):
                # while keeping on toward the center, head for it unless another candidate's real hit comes later
                ce = next((e for e in scored if is_center(e[1])), None)
                if ce is not None and ce[0][0] >= scored[0][0][0]:
                    scored.remove(ce)
                    scored.insert(0, ce)
                    self.center_holds += 1
            _, plan, ev = scored[0]
            # A freeze at the start of a Fever is near: if hit counting only the moving frames, switch the move or bomb before it (FREEZE_LOOK)
            fz_bomb = False
            # With an orb, look also when no box seems to hit within H frames (FREEZE_ORB)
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
            # bomb: use only when every candidate really loses life within DANGER_BOMB frames (bombs are kept for unavoidable hits).
            # without --rom, decide by the box judgement (with margin)
            danger = ev[6] if (use_sim and self.BOMB_REAL) else ev[0]
            if (danger <= self.DANGER_BOMB or fz_bomb) and s.bombs > 0 and not s.bomb_lock and not s.bombing:
                bits |= BOMB
                if fz_bomb:
                    self.stats["freeze_bomb"] = self.stats.get("freeze_bomb", 0) + 1
        # advance the chosen move sequence by the number of game logic runs (from its start if chosen again this frame)
        n_pop = 1 if self.plan_age == 0 else ticks
        for _ in range(n_pop):
            if self.plan_seq:
                self.plan = self.plan_seq.pop(0)
            self.plan_age += 1
        self.fire_on = self.fire_ok(s)
        fire = self.fire_at(1) if self.fire_on else 0
        if self.fire_override(s) is not None:
            if self.goal[2] == "clear":
                # while clearing: press and release only when the shot is known to hit the target (with a sent attack above the player, fire_override decides)
                fire = self.clear_fire(s)
            else:
                # do not fire at the waiting position
                fire = 0
            self.fire_on = False              # do not include A in the expected input of the next frame (next_hint)
        bits |= self.plan | fire
        if self.HURT_LOG:
            near = sorted(s.objects, key=lambda o: max(abs(o.x - s.x), abs(o.y - s.y)))[:4]
            g = self.goal
            self.hist.append(f"f{s.frame} me {s.x:04x},{s.y:04x} bits {bits:02x} first_hit {self.last_first_hit} "
                             f"goal {'-' if g is None else f'{g[2]}@{g[0]:04x},{g[1]:04x}'} | " +
                             " ".join(f"k{o.kind}@{o.x:04x},{o.y:04x}({o.dx:+d},{o.dy:+d})hp{o.hp}" for o in near))
            del self.hist[:-40]
        # sent attacks: when first seen, whether the X where they cross the player's height is within 30 dots of the edge (statistics on luring)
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
        """The candidates (best first) when charging stops and we move while shooting. None if every move loses life (keep charging).
        Otherwise charge_fire becomes "quit" (CHARGE_QUIT). First holding each of the 9 directions, then also turning once"""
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
        """Whether we are within QUIT_FRAMES frames after charging was stopped"""
        if self.quit_at is None:
            return False
        if not 0 <= (s.ticks if s.ticks is not None else s.frame) - self.quit_at < self.QUIT_FRAMES:
            self.quit_at = None
        return self.quit_at is not None

    last_first_hit = H + 1
    fire_on = False

    def next_hint(self, bits=None) -> int:
        """The input expected to be pressed in the next frame (call after decide): the next move of the chosen move
        sequence and the next value of the fire cycle. No bomb. Sent with the reply; Lua uses it when the reply for the
        next frame is late"""
        move = self.plan_seq[0] if self.plan_seq else self.plan
        return move | (self.fire_at(1) if self.fire_on else 0)


class SimpleAgent:
    """Example from the previous version (moves away from dangerous objects at the position 8 frames ahead). Usable with Agent = SimpleAgent"""
    def __init__(self):
        self.fire_timer = 0

    def decide(self, s: State) -> int:
        bits = 0

        # Example 1: at the position 8 frames ahead, move away from dangerous objects within 24 dots
        r = 24 * DOT
        ax = ay = 0
        harmful_slots = {o.slot for o in s.objects if o.harmful}
        danger: List[Tuple[int, int]] = []

        # (a) with --rom: positions after advancing the whole game logic 8 frames (assuming nothing pressed).
        #     Zako formations, attacks, boss bullets and reapers all move by the game's own routines; bullets and formations yet to appear are included.
        field_pred = predict_field(s, 8)
        if field_pred:
            for slot, kind, fx, fy, hp in field_pred[-1]:
                if slot in harmful_slots or kind in (1, 2, 5, 9, 10, 11, 12, 20, 22, 23):
                    danger.append((fx, fy))
        else:
            # (b) when lookahead is unavailable: reapers are reproduced with predict_deaths(), others advance at their current movement
            death_pred = predict_deaths(s, 8) if s.deaths else []
            death_iter = iter(death_pred)
            for o in s.objects:
                if o.kind == 5:
                    pred = next(death_iter, [])   # in the same order as s.deaths
                    if o.harmful and pred:        # exclude those leaving and disappearing within 8 frames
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
            # Example 2: directly below the nearest zako above
            cands = [o for o in s.objects if o.kind in (1, 2) and o.y > s.y and o.hp > 0]
            if cands:
                t = min(cands, key=lambda o: abs(o.x - s.x))
                if t.x > s.x + 2 * DOT:
                    bits |= RIGHT
                elif t.x < s.x - 2 * DOT:
                    bits |= LEFT

        # Example 3: shots by press and release (holding charges a shot)
        self.fire_timer += 1
        if self.fire_timer % 6 < 3:
            bits |= FIRE
        return bits


# ---------------------------------------------------------------------------
# communication
# ---------------------------------------------------------------------------
SEQ_PREDICT = True
SEQ_LAST = {0: None, 1: None}


def seq_update(seq, ram: bytes, frame: int):
    """Record formations that appeared and show candidates for the next formation and direction (tss_formation_seq.py)."""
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
    """Connect the lookahead tools to the perfect plans (PerfectPlayer) (used by serve and by replay tests from records)"""
    if perfect is not None and hasattr(perfect, "evaluator"):
        # dodge and return to the plan (--dodge): used to look ahead the rest of the plan and the dodging move.
        # share and deadline are those of evaluate_plans (sharing common prefixes, and the time limit)
        perfect.evaluator = ((lambda st_, plans_, share=0, deadline=None:
                              agent.evaluate_plans(st_, plans_, fire=False, share=share, deadline=deadline))
                             if GAME_SIM is not None else None)
        perfect.plan_sim = GAME_SIM
        perfect.path_gap = path_min_gap       # measures the boxes' gap to attacks etc. when looking ahead the move back to the plan
        perfect.gap_kinds = DODGE_KINDS
        perfect.agent = agent
        perfect.death_arrival = death_arrival


class _Tee:
    """Writes to both the original output (the console) and a file"""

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
        """Keep the file closed while waiting for MAME to connect (tss_record.TextLog)"""
        try:
            self.f.rest()
        except Exception:
            pass

    def __getattr__(self, k):
        return getattr(self.base, k)


def tee_console(directory):
    """Also writes the console log (standard output and standard error) to directory/agent_log_<date>_<time>.txt (with --record;
    turned off by --no-log-file), so the log can be read with the record files and start_survey even after the console is closed"""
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


# Thinking ahead (Ahead; turned off by --no-ahead; 2026-12-26)
AHEAD = False


def _ahead_fields():
    """The places in RAM compared between the state built ahead and the state that arrived: (list of start addresses, struct that takes
    them all out at once). Not compared: fields used only for drawing (the lookahead skips the drawing code, so they stay old in the
    built state; tss_fastsim.SKIP_DISPLAY) and the 1P player, shots and charge gauge (the buttons 1P will press are unknown; see Ahead)"""
    m = bytearray(RAM_SIZE)
    # Objects of the 1P field, all objects of the 2P side, values of both sides (random numbers, game clock, stop flags, etc.), 2P buttons
    for a, b in ((0x0000, 0x2000), (0x3400, 0x6800), (0xB910, 0xBB70), (0xBB74, 0xBC00), (0xC000, 0xE000), (0xFD9C, 0xFD9D)):
        m[a:b] = b"\1" * (b - a)
    for o in (*range(0x0000, 0x2000, 0x100), *range(0x3400, 0x6800, 0x100)):
        for a, b in ((0x14, 0x18), (0x22, 0x26), (0x30, 0x36)):                             # drawing fields of an object
            m[o + a:o + b] = bytes(b - a)
    for v in (0xC000, 0xD000):
        for a, b in ((0x15, 0x16), (0x22, 0x23), (0x25, 0x26), (0x2C, 0x30), (0x60, 0x74)):   # drawing fields of life, score, etc.
            m[v + a:v + b] = bytes(b - a)
    for a, b in ((0xC080, 0xC0A8), (0xC0C2, 0xC0C4)):                                       # charge gauge and buttons of 1P
        m[a:b] = bytes(b - a)
    starts, fmt, a = [], ">", 0
    while a < RAM_SIZE:                         # for each continuous part: compare (s) or skip (x)
        b = m.find(1 - m[a], a)
        b = RAM_SIZE if b < 0 else b
        fmt += f"{b - a}{'s' if m[a] else 'x'}"
        if m[a]:
            starts.append(a)
        a = b
    return starts, struct.Struct(fmt)


class Ahead:
    """Thinking ahead: after sending a reply, Python only waited until the next state arrived (about 16 ms, while MAME runs the next frame).
    In that time, build the state one frame ahead with the lookahead and the input just sent (make), and make the usual decision (think in
    serve) for it. When the next state arrives, check that it is the same as the built one (check); if so, reply at once with the prepared
    input. If not, think again with the state that arrived. The state being thought about is the same, so the chosen moves do not change;
    only the reply gets earlier.

    The buttons 1P (the opponent) will press are unknown, so the lookahead assumes that 1P keeps holding the current ones. In frames where 1P
    changes the buttons, the 1P player, shots and charge gauge are one frame old, but the 2P field is the same, so the decision is used.
    When other values differ too (1P used a bomb, the random numbers shifted, the reply was late and the game went on with another input,
    etc.), it is not used (52 of 56,247 states in the three records of 2026-12-26)"""

    STARTS, FIELDS = _ahead_fields()
    HOLD, HOLD_MAX = 4, 240       # after a difference, do not think ahead for this many decisions; doubled each time it differs again
    GOOD = 60                     # after this many matches in a row, set the pause back to HOLD

    def __init__(self, sim):
        self.sim = sim
        self.st = None            # the state built ahead (thinking is finished; waiting for the next state)
        self.val = ()             # the parts of its RAM that are compared with the state that arrives (FIELDS)
        self.out = (0, None)      # the input chosen for it, and the input expected for the frame after it
        self.clock = None         # the clock of the agent before thinking (restored after a difference)
        self.hold = self.row = self.good = 0
        self.hold_tick = None
        self.same = self.differ = self.late = self.errors = 0
        self.ms = self.ms_max = 0.0
        self.where = {}           # number of differences for each kind of address

    @staticmethod
    def _tick(ram) -> int:
        return ram[0xBB0A] << 8 | ram[0xBB0B]

    def _usable(self, ram, regs) -> bool:
        """Whether this is a state in a round (2P is controlled as a human player, both have life left, 2P is not stunned) where the game
        is waiting for the next frame"""
        return (FRAME_WAIT_PC[0] <= regs[17] <= FRAME_WAIT_PC[1] and ram[0x5928] != 0 and ram[0x597A] == 1 and ram[0x2528] != 0
                and ram[0xD014] != 0 and ram[0xC014] != 0 and ram[0x5940] != STUN_STATE and self._tick(ram) < LOGIC_CAP - 1)

    def make(self, st: State, bits: int, side: int = 2) -> Optional[State]:
        """The state one frame ahead with the reply bits. None when not thinking ahead (outside a round, during a pause, etc.).
        side: the side being controlled"""
        self.st = None
        ram, regs = st.ram, st.regs
        if ram is None or regs is None or not self._usable(ram, regs):
            return None
        if self.hold > 0:
            if self._tick(ram) != self.hold_tick:     # do not count while the game stands still (practice menu, etc.)
                self.hold -= 1
                self.hold_tick = self._tick(ram)
            return None
        sim = self.sim
        por, sim.p2_or = sim.p2_or, 0                 # use the input as sent (the A added for a charge is already in the reply)
        try:
            if side == 1:
                # 1P side: running the swapped view would change the order in which random numbers are drawn (the game handles 1P first),
                # so run it in the original order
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
            sim.u.mem_write(0x100000, m)              # hitbox below looks at the objects in the memory of the lookahead
        if n != 1 or not self._usable(m, r):
            return None
        ticks = None if st.ticks is None else st.ticks + ((self._tick(m) - self._tick(ram)) & 0xFFFF)
        self.val = self.FIELDS.unpack(m)
        self.st = state_from_ram(m, r, st.frame + 1, ticks, sim.hitbox, st)
        return self.st

    def check(self, st: State) -> str:
        """Whether the state that arrived is the same as the built one: "same" / "differ" / "mid" (in the middle of the game's logic:
        keep the previous input and wait a little longer)"""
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
        k = "time"                                                   # address of the first difference (for the log)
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
    """Reads and writes the socket to MAME (same interface as tss_pipe.PipeConn). Receives everything that has arrived at once and hands it out by line or byte count.
    Previously readline of makefile(buffering=0) was used, which made one receive call per byte (about 1,200 per frame; 2026-12-23)"""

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
        """Whether the next data has already arrived"""
        if self.buf:
            return True
        return bool(select.select([self.sock], [], [], 0)[0])

    def close(self):
        if not self.closed:
            self.closed = True
            self.sock.close()


def serve(host: str, port: int, log_path: Optional[str], record_dir: Optional[str] = None,
          record_rotate: int = 36000, pipe: Optional[str] = None):
    """Wait for a connection from MAME and return input for each frame's state.

    record_dir: if given, record all received states (tss_record.py format; a new file per connection
                and every record_rotate frames).
    The reply is "A <bits> <frame> <next>" (next: the input expected to be pressed in the next frame; NEXT_HINT). If thinking is late and the next state has already arrived, do not think about that state;
    return the previous input at once to catch up (prevents MAME from using late replies one per frame and keeping the delay).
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
            perfect.seq = seq             # prediction of the next formation (so the plan side can use it)
    log = open(log_path, "w") if log_path else None
    # Exclude what was loaded at startup (plan JSON etc.) from garbage collection (gc) (2026-12-23): each time it re-examined millions of values,
    # replies stopped for around 200 ms (about 12 frames). Values created after startup are still garbage-collected as before
    gc.collect()
    gc.freeze()
    if pipe:
        # Talk to FBNeo's (Windows) Lua through named pipes (tss_p2_agent_fbneo.lua; the lines are the same as over the socket)
        from tss_pipe import PipeServer
        psrv = PipeServer(pipe)
        print(f"[agent] waiting on named pipes {psrv.path_up} / {psrv.path_down} (FBNeo)", file=sys.stderr)
    else:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            # Widen the room for data not read yet to more than 3 states (so that MAME does not have to wait while sending when the next
            # state arrives during the thinking ahead)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 0x40000)
        except OSError:
            pass
        srv.bind((host, port))
        srv.listen(1)
        print(f"[agent] listening on {host}:{port}", file=sys.stderr)
    while True:
        # While waiting for a connection, keep the log files closed (uploaded while open, they can become empty files. tss_record.TextLog)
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
        side = 2                  # side driven by the Lua (5th field of the M line). With 1, 1P and 2P of RAM and registers are swapped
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
            # the survey of the player position when formations appear (tss_start_survey) goes to the same folder
            sv = getattr(perfect, "survey", None)
            if sv is not None and sv.f is None:
                sv.open(os.path.join(record_dir, f"start_survey_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"))
            # with side = 1 too, the swapped view (2P's form) is recorded. Swapping twice gives the original (tss_side.swap_ram)
            return RecordWriter(path, {"mode": mode, "p1_cpu": p1_cpu, "start": time.strftime("%Y-%m-%d %H:%M:%S"),
                                       "agent": type(agent).__name__, "side": side})

        def think(st: State, early: bool = False):
            """Watching (formations, hits, sent attacks) and decision of one frame. Puts the 2P input into bits and returns the input expected
            for the next frame (attached to the reply; None: same as bits). early: thinking ahead (Ahead), i.e. after sending the reply,
            thinking about the next state predicted by the lookahead"""
            nonlocal bits, skipped, decided, errors, mid_skips, orbc_err, blure_err, bossc_err, revs_err, still, last_lc, last_bits
            ram = st.ram
            if seq is not None and ram is not None:
                try:
                    seq_update(seq, ram, st.frame)
                except Exception:
                    pass
            try:
                # count hits (every frame; whether a plan is running is the state before thinking about this frame)
                agent.track_hurt(st, perfect is not None and getattr(perfect, "active", None) is not None)
            except Exception:
                pass
            try:
                agent.observe(st)             # appearance and launch of sent attacks (every frame, also while running plans)
            except Exception:
                pass
            hint = None        # input expected in the next frame (sent with the reply; None: the same as now)
            if mode == "record":
                bits = 0
            elif nodecide:
                # no lookahead. Only run processing that does not control 2P, such as practice (spawning formations on the 1P side)
                try:
                    if perfect is not None and type(perfect).__name__ == "Practice1P":
                        perfect.step(st)
                except Exception:
                    pass
                bits = 0
            elif STUN_MASH and ram is not None and ram[0x5940] == STUN_STATE:
                # stunned: no usual lookahead; just mash below (while stunned, the player cannot move or bomb).
                # the plan side is called every frame so as not to miss formation starts etc. (its returned input is not used)
                try:
                    if perfect is not None:
                        perfect.step(st)
                    _survey_note(perfect, st, "stun", agent)
                except Exception:
                    pass
            elif (MID_LOGIC_SKIP and st.regs is not None and ram is not None and ram[0x5928]
                  and not (FRAME_WAIT_PC[0] <= st.regs[17] <= FRAME_WAIT_PC[1])):
                mid_skips += 1        # a state in the middle of the game's logic: keep the previous input (MID_LOGIC_SKIP)
                if perfect is not None and hasattr(perfect, "latch_menu_c") and perfect.latch_menu_c(ram):
                    try:
                        pb = perfect.step(st)        # practice-menu C frame: re-write the formation here even on a frame that is not decided
                        if pb is not None:
                            bits = pb
                    except Exception:
                        pass
            elif not early and conn.pending():
                skipped += 1          # the next state has already arrived: catch up with the previous input without thinking
                if perfect is not None and hasattr(perfect, "latch_menu_c") and perfect.latch_menu_c(ram):
                    try:
                        pb = perfect.step(st)        # practice-menu C frame: re-write the formation here even on a frame that is not decided
                        if pb is not None:
                            bits = pb
                    except Exception:
                        pass
            else:
                # If returned reverse attacks can be lured into zako blasts to send a boss attack, do that (before charge shots and plans)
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
                # if the thinking code raises an exception, keep going (so the record is not interrupted). Exceptions are shown the 1st time and every 100th
                try:
                    if lb is None and charge is not None:
                        # charged shot: decide when to start charging / release, and set agent.charge_fire (before the plans; no plan starts while charging)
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
                        # orb formation: hold a level-1 charge and release it when it can detonate the orb (after ChargeEX, before the plan)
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
                        # charging for our boss's attack (after ChargeEX and OrbCharge, before the plan)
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
                        # Tinker & Linker: destroy reverse attacks with the charge shot (after the other charges, before the plan)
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
                        agent.charge_fire = "quit"      # charging has just been stopped: shoot without charging again (CHARGE_QUIT)
                    try:
                        pb = perfect.step(st) if perfect is not None and lb is None else None
                    finally:
                        if revs is not None:
                            revs.end_plan(st)
                    # when the game is stopped (e.g. the practice menu is open; the game logic count $10BB0A does not increase),
                    # return at once without lookahead (lookahead in a stopped state is slow, and late replies would overflow MAME's send queue)
                    # when the count from the Lua (st.ticks) is sent, use it (tells whether the game is stopped even after the 999.98 s cap)
                    lc = st.ticks if st.ticks is not None else (ram[0xBB0A:0xBB0C] if ram is not None else None)
                    # once the in-game time reaches its cap (59999 = 999.98 s) it no longer increases while the game runs: not a stop
                    still = still + 1 if (lc is not None and lc == last_lc and lc != LOGIC_CAP_B) else 0
                    last_lc = lc
                    if lb is not None or pb is not None:
                        agent.resume = getattr(agent, "RESUME_NOW", False)      # back in normal play, choose the move again at once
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
                            # after the plan's last shot, hold A and charge (release when the plan fires next)
                            bits = orbc.filter(bits, True)
                            if hint is not None and orbc.want is not None:
                                hint = (hint & ~FIRE) | (bits & FIRE)
                    elif still >= 3:              # not slowdown (1-2 frames) but stopped (e.g. menu open)
                        bits = 0                  # press nothing (the practice menu also responds to 2P's buttons, so do not keep them pressed)
                    else:
                        agent.goal = perfect.prep_goal(st) if hasattr(perfect, "prep_goal") else None
                        if ZAKO_CLEAR is not None:
                            cg = agent.clear_goal(st, perfect)   # clear the remaining zako (before the next formation's waiting position)
                            if cg is not None:
                                agent.goal = cg
                        if orbc is not None:
                            og = orbc.goal_for(st)      # a position where the charged shot detonates the orb (before clearing / waiting positions)
                            if og is not None:
                                agent.goal = og
                        if revs is not None:
                            rg = revs.goal_for(st, agent.goal)      # a place from which a reverse attack below the bottom edge can be hit
                            if rg is not None:
                                agent.goal = rg
                        g0 = agent.goal
                        n_quit = agent.charge_quits
                        bits = agent.decide(st)
                        if agent.charge_quits != n_quit:
                            for c in (charge, orbc, bossc, revs):     # charging was stopped (CHARGE_QUIT): tell the charging parts too
                                if c is not None:
                                    c.quit(st, agent.QUIT_FRAMES)
                        if getattr(perfect, "survey", None) is not None:
                            _survey_note(perfect, st, _survey_cat(agent, perfect, st, g0, bits), agent)
                        if NEXT_HINT and hasattr(agent, "next_hint"):
                            hint = _next_hint(agent, bits)
                        if agent.charge_fire in ("hold", "release"):
                            # charged shot: keep A pressed / release it (the normal fire pattern is not used)
                            bits = (bits & ~FIRE) | agent.fire_at(1)
                            if hint is not None:
                                hint = (hint & ~FIRE) | (FIRE if agent.charge_fire == "hold" else 0)
                        if orbc is not None:
                            bits = orbc.filter(bits, False)   # the plan ended this frame: keep the hold from the plan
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
                # stunned: only mash (alternate press/release even across frames skipped due to delay)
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
                        print("[agent] WARNING: --perfect-demo / --perfect-menu / --practice-1p work only on 2P"
                              " (on 1P the writes that spawn formations do not match)", file=sys.stderr)
                    if perfect is not None and perfect.demo and not lua_demo:
                        print("[agent] WARNING: --perfect-demo / --perfect-menu / --practice-1p is set but Lua's CONFIG.perfect_demo is false. "
                              "The writes that spawn formations will not be made", file=sys.stderr)
                    if rec:
                        rec.close(); rec = None
                elif line == "X":
                    nodecide = True           # the AI is not controlling 2P: only record without thinking (Lua does not wait for replies)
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
                        ram = swap_ram(ram)       # 1P: view with 1P and 2P swapped (the agent plays as if it were 2P)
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
                    # if received data was cut off midway (dropped on the MAME side), discard that state and resume from the next "S"
                    try:
                        st = parse_state(buf)
                    except Exception:
                        bad += 1
                        if bad == 1 or bad % 100 == 0:
                            print(f"[agent] WARNING: broken state message (#{bad}), skipped", file=sys.stderr, flush=True)
                        buf = []
                        if pipe:
                            f.write(b"A 0\n")         # FBNeo's Lua is waiting for a reply: answer with an A line without a frame number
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
                    if got == "mid":              # in the middle of the game's logic: keep the previous input; the prepared decision is used when it ends
                        mid_skips += 1
                        hint = None
                    elif got == "same":
                        bits, hint = ahead.out
                        ph = agent.prev_hurt_state
                        if ph is not None:        # the frame number of the built state is smaller by the number of mid-logic states
                            agent.prev_hurt_state = (ph[0], st.frame) + ph[2:]
                    else:
                        if got == "differ":       # think again with the state that arrived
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
                        # FBNeo's Lua cannot read without waiting, so also answer X states with an A line (Lua reads up to it and ignores the input).
                        # The third number is the input expected in the next frame (NEXT_HINT). MAME's Lua uses it instead of the
                        # previous input when the reply for the next frame does not arrive within py_timeout (older Lua ignores it)
                        f.write(b"A %d %d %d\n" % (bits, st.frame, bits if hint is None else hint))
                    idle = not nodecide and mode == "agent"
                    nodecide = False
                    if record_dir:
                        if rec is None:
                            rec = open_rec()
                        rec.write(st.frame, bits, st.regs, st.ram, st.ticks)
                        if rec.frames >= record_rotate:
                            rec.close(); rec = open_rec()
                    seen = st                     # the last state the agent thought about
                    if ahead is not None and ahead.st is not None:
                        seen = ahead.st           # it was a mid-logic state: the prepared decision is still waiting
                    elif ahead is not None and idle and not conn.pending():
                        # Thinking ahead: in the idle time until the next state arrives, build the next state and make the decision for it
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
                            agent.engulf_judge(seen, GAME_SIM)    # in the idle time after the reply (counting only)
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
        agent.end_hurt_round()                # also report the hits of a round cut off by disconnecting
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
                    help="for FBNeo (Windows): wait on named pipes \\\\.\\pipe\\NAME_up / NAME_down instead of a socket "
                         "(default NAME = tss_agent; the Lua side is tss_p2_agent_fbneo.lua)")
    ap.add_argument("--log", default=None)
    ap.add_argument("--rom", default=None, help="twinspri.zip (used for lookahead)")
    ap.add_argument("--bios", default=None, help="neogeo.zip (optional; reads the random and sin tables)")
    ap.add_argument("--sim", choices=("auto", "fast", "unicorn"), default="auto",
                    help="lookahead simulator. fast = C extension module (build with python3 setup_fastsim.py build_ext --inplace), "
                         "unicorn = tss_sim.py, auto = fast if built (default)")
    ap.add_argument("--lure-after-trigger", action="store_true",
                    help="after detonation, move to the position that diverts the aim of incoming attacks to the screen edge (bottom left, else top right), "
                         "if lookahead shows that moving there without firing keeps the perfect and avoids hits. "
                         "Off by default")
    ap.add_argument("--no-lure-after-trigger", action="store_true",
                    help="after detonation, do not move to the edge (now the default; kept for old command lines; overrides --lure-after-trigger)")
    ap.add_argument("--lure-fixed", action="store_true",
                    help="with --lure-after-trigger, choose the edge position to move to after detonation always in the order bottom left -> top right, without weighing the next formation's waiting position")
    ap.add_argument("--no-continue-margin", action="store_true",
                    help="when a dangerous object is near midway through a plan, continue the plan if lookahead shows no life loss (the old behaviour). "
                         "By default it also does not continue when the hitbox gap falls to 3 dots or less (a near graze)")
    ap.add_argument("--continue-gap", type=float, default=1.0,
                    help="when a dangerous object is near midway through a plan, the hitbox gap (dots) required to continue the plan (default 1). "
                         "Does not continue if it falls to this or less (unused with --no-continue-margin)")
    ap.add_argument("--workers", type=int, default=0,
                    help="number of processes that share the evaluation of the candidate moves (the agent itself included; 0 or 1 = not shared). "
                         "Same results; the evaluation takes about 1/1.6 of the time with 2 and about 1/2.1 with 3. MAME needs CPU time too, so "
                         "at most the number of CPU cores - 1. More than 4 makes little difference (tss_score_pool.py)")
    ap.add_argument("--record", default=None, metavar="DIR", help="record all received states to DIR (tss_record.py)")
    ap.add_argument("--no-log-file", action="store_true",
                    help="with --record: do not also write the console log (standard output and standard error) to "
                         "DIR/agent_log_<date>_<time>.txt")
    ap.add_argument("--value", default=None, metavar="FILE",
                    help="trained state evaluation (.npz made by tss_learn.py train). Used to measure how good the final lookahead state is (needs --rom)")
    ap.add_argument("--rotate", type=int, default=36000, help="split record files every this many frames (default 36000 = 10 minutes)")
    ap.add_argument("--perfect", default="auto", metavar="FILE",
                    help="formation perfect plans (tss_perfect_lib.json). Default auto = use "
                         "perfect/tss_perfect_lib.json in the same folder as this file if present. none disables")
    ap.add_argument("--perfect-demo", action="store_true",
                    help="demo: spawn formations that have plans on the 2P side in order and run the plans (also needs Lua's CONFIG.perfect_demo = true)")
    ap.add_argument("--perfect-keys", default=None,
                    help="formations spawned in the demo (e.g. \"0/0,3/1,27/0\"). If omitted, all that have plans, in order")
    ap.add_argument("--perfect-style", choices=("early", "standard"), default=None,
                    help="when a formation has several plans, early: try advanced ones (detonate early, a little risky) first, standard: later "
                         "(default: library order)")
    ap.add_argument("--perfect-even", action="store_true",
                    help="demo: put formations out as same-HP formations ($x512 = 1: no bubble zako, all zako of a group get the same HP)")
    ap.add_argument("--perfect-demo-side", default=None, metavar="SIDE[:DOTS[:Y]]",
                    help="demo: put the player DOTS dots (default 20) on that side of the center line (same: the same side as the "
                         "formation's direction, opp: the opposite side) at Y (default 0x7200) and spawn the formation. Plans are "
                         "chosen as in real matches: the main plan and the choice by the player's side")
    ap.add_argument("--perfect-demo-slow", nargs="?", const=299, type=lambda v: int(v, 0), default=None, metavar="TIMER",
                    help='demo: start formations with the player right after contact (movement and shots slow, +$78 = 1). TIMER is the time left on timer +$76 (default 299)')
    ap.add_argument("--no-wait-pos", action="store_true",
                    help='do not use the waiting positions by plan (library "waits"; tss_plan_faster.py waits); always wait at the plan\'s waiting position (PerfectPlayer.WAIT_SELECT)')
    ap.add_argument("--no-path-ctl", action="store_true",
                    help='do not use control by hit frames ("path" in "waits"; tss_perfect.PathController); move as the plan says (PerfectPlayer.PATH_SELECT)')
    ap.add_argument("--no-slow-pick", action="store_true",
                    help='do not choose plans by the successes right after contact (chars_side_slow) when a formation appears right after contact (PerfectPlayer.SLOW_SELECT; the normal successes are used)')
    ap.add_argument("--no-side-pick", action="store_true",
                    help="do not choose plans by the player's side when the formation appears (PerfectPlayer.SIDE_SELECT; main plans only)")
    ap.add_argument("--perfect-fever", action="store_true",
                    help="demo: put formations out in fever ($x251 = 1, timer $x252 = $300: bubble-marked zako become normal zako)")
    ap.add_argument("--perfect-menu", action="store_true",
                    help="in the practice MOD's practice menu (C+D), set ZAKO to BLOK, choose formation number, speed and direction and press C "
                         "to spawn that formation on the 2P side and demonstrate the plan (also needs Lua's CONFIG.perfect_demo = true)")
    ap.add_argument("--practice-1p", action="store_true",
                    help="practice: spawn the --perfect-keys formations on the 1P side in order (a human practices as 1P. Record with --record and "
                         "turn into plans with tss_human_ref.py. Also needs Lua's CONFIG.perfect_demo = true)")
    ap.add_argument("--plan-lead", type=int, default=1,
                    help="how many frames ahead the plan input is returned (tss_perfect_play.plan_bits). Default 1: the input takes effect "
                         "at the same time as when the plan was checked in the simulator. 0 is the behaviour up to 2026-12-04 (plans run "
                         "one or more frames late, and faster characters miss more)")
    ap.add_argument("--no-seq", action="store_true",
                    help="disable predicting the next formation from the record of formations that appeared (tss_formation_seq.py) "
                         "(disabled automatically in demo, practice menu and practice 1P, since formations are spawned by writing)")
    ap.add_argument("--no-lure", action="store_true",
                    help="disable moving to the edge when sent attacks (those flying in parabolas) launch, which diverts where they land to the edge")
    ap.add_argument("--engulf-count", action="store_true",
                    help="judge with the lookahead whether Normal Attacks we sent get caught in the opponent's chain, and count "
                         "whether the judgement was right (counting only; behavior does not change; looks ahead at most once per "
                         "frame, in the spare time after the reply is sent)")
    ap.add_argument("--no-fire-match", action="store_true",
                    help="keep the usual firing in the A of lookahead candidates (even when the actual A is overridden while clearing or at "
                         "the waiting position, the lookahead assumes firing; the behavior before 2026-12-18)")
    ap.add_argument("--no-freeze-look", action="store_true",
                    help="Do not look past the freeze at the start of a Fever (even if a hit right after the freeze is beyond the lookahead, "
                         "do not switch the move or bomb before the freeze; the behavior before 2026-12-18)")
    ap.add_argument("--no-attack-queue", action="store_true",
                    help="do not watch the queue of attacks sent by the opponent's chain explosions (attacks before they appear). "
                         "When watched, their launch times are also used when deciding to move to the edge")
    ap.add_argument("--no-chase", action="store_true",
                    help="when not running a plan, disable chasing and shooting remaining formation zako (previous version: just move below zako above)")
    ap.add_argument("--no-zako-clear", action="store_true",
                    help="disable clearing the remaining zako after missing a perfect, when a formation is broken, etc.: looking up their "
                         "future positions in the path table of the zako groups (perfect/tss_zako_paths.json.gz), moving to where they "
                         "can be shot and shooting them (to bring the next formation sooner)")
    ap.add_argument("--no-orb-first", action="store_true",
                    help="when clearing zako, stop picking a target whose chain also destroys the orb first "
                         "(the earlier version: only sees the formation end 60 frames sooner)")
    ap.add_argument("--prep", dest="prep", action="store_true", default=True,
                    help="move ahead to the waiting position of the next formation's plan (player position at plan start) (uses tss_formation_seq predictions). On by default. "
                         "MAME test 2026-12-02 (vs CPU, 3 runs each): median distance from the plan's starting waiting position 48 -> 21 dots, "
                         "perfects per 10 minutes 72.6 -> 77.7, hits 1.4 -> 1.4 (after adding safety checks for side-stepping and going for star coins)")
    ap.add_argument("--no-prep", dest="prep", action="store_false",
                    help="do not move ahead to the next formation's waiting position (the old default)")
    ap.add_argument("--prep-hold-fire", action="store_true",
                    help="stop firing once at the waiting position (if there are no zako on your field)")
    ap.add_argument("--no-bubble12", action="store_true",
                    help="formation 12: do not check for giving up the perfect when the red bubble remains")
    ap.add_argument("--no-det-deadline", action="store_true",
                    help="do not stop a plan when there is still no detonation past its planned detonation (the library's det_at; DET_DEADLINE)")
    ap.add_argument("--no-det-fever", action="store_true",
                    help="do not use the detonation deadline (DET_DEADLINE) in Fever formations (DET_FEVER)")
    ap.add_argument("--no-one-shot", action="store_true",
                    help="turn off the one-shot move (ONE_SHOT): when a chain or blast left on the field would take the whole formation before the plan's detonation, shoot just one zako")
    ap.add_argument("--no-fever-bridge", action="store_true",
                    help="turn off the fever chain bridge (FEVER_BRIDGE): in a fever, shoot one more zako of the formation into the 2P chain while it goes on")
    ap.add_argument("--no-fever-spawn", action="store_true",
                    help="turn off the spawn shot (FEVER_SPAWN): in a fever, when the chain bridge has no candidate, give up the perfect "
                         "and shoot zako coming out of a group's spawn point to extend the chain")
    ap.add_argument("--safe-spot", action="store_true",
                    help="turn on moving to a safer position (SAFE_SPOT; off by default): when no attack hits soon but continuing the current movement would come close to attacks, move to a safer nearby position")
    ap.add_argument("--no-death-run", action="store_true",
                    help="during a perfect plan, do not give up the plan even if a reaper is predicted to reach the player soon")
    ap.add_argument("--no-death-check", action="store_true",
                    help="before starting a perfect plan, do not check whether a reaper reaches the player during the plan (if it does, the plan is not started)")
    ap.add_argument("--death-log", action="store_true",
                    help="for each reaper, show whether it reaches the player if staying at the current position, and after how many frames ([death] ...)")
    ap.add_argument("--aim-dry", action="store_true", help=argparse.SUPPRESS)   # for testing: only predict, do not side-step
    ap.add_argument("--no-aim-prefilter", action="store_true",
                    help="before the lookahead for attacks launching midway through a plan, stop computing with formulas "
                         "(tss_attack_formula) the chance that they come near the plan's path and skipping the lookahead when it is small")
    ap.add_argument("--aim-pre-dry", action="store_true", help=argparse.SUPPRESS)   # for testing: only count the formula's chance, never skip the lookahead
    ap.add_argument("--no-aim-dodge", action="store_true",
                    help="disable side-stepping just before launch to divert the aim when attacks launching midway through a plan aim at the plan position")
    ap.add_argument("--no-move-recheck", action="store_true",
                    help="do not recheck dodges / side-steps / waits during a plan while they run (nor side-steps at the state where they start). When rechecking, the rest of the move is looked ahead every MOVE_RECHECK frames and chosen again if life drops")
    ap.add_argument("--no-dodge", action="store_true",
                    help="disable dodging and returning to the plan. On by default with --rom: when a dangerous object "
                         "approaches midway through a plan, look ahead whether continuing the plan gets hit; if so, dodge in a direction and length allowed by "
                         "the table in perfect/tss_dodge_profiles.json and return to the plan (perfect/README_dodge.md)")
    ap.add_argument("--no-start-check", action="store_true",
                    help="the behavior before 2026-12-26: do not check dangerous objects in the frame that starts a plan, and when a plan "
                         "ran for only 1-2 frames, keep the move chosen before it (by default, if one frame of the plan would leave no "
                         "way out, the judgement is made in the first frame, and the move is chosen again right after a plan)")
    ap.add_argument("--dodge", action="store_true",
                    help="use dodge-and-return even without --rom (simple judgement without lookahead; had no effect in MAME tests)")
    ap.add_argument("--zako-guard", default="all", metavar="LIST",
                    help="formations (comma-separated script numbers; all for all, none to disable) for which contact with formation zako midway through a plan is checked by lookahead. "
                         "Default all (2026-12-02: after fixing bugs in lookahead and plan timing, hits from zako contact in MAME tests dropped from 8 to 0 per 10 minutes). "
                         "The old default was 15,25,30")
    ap.add_argument("--side-rule", default="16", metavar="LIST",
                    help="formations (script numbers) whose zako positions depend on the player position at spawn. If the next formation is predicted to be one, place the player "
                         "on the side opposite the formation direction relative to 2P's center line (X=$B400), and give up the perfect if on the same side at spawn. "
                         "none disables (default 16)")
    ap.add_argument("--guard-in-demo", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--danger-path", action="store_true",
                    help="plan abort judgement: for sent attacks, abort only when, advancing 24 frames at their current movement, they come within 14 dots "
                         "(default is --danger both)")
    ap.add_argument("--danger", choices=("both", "dist", "path"), default="both",
                    help="judgement for noticing dangerous objects midway through a plan. dist: when within 40 dots (the old default). "
                         "both: additionally when a sent attack comes within 14 dots within 24 frames at its current movement (default. "
                         "Notices fast-falling attacks early. After noticing, lookahead checks whether continuing the plan gets hit)")
    ap.add_argument("--frame-budget", type=float, default=0.03, metavar="SEC",
                    help="time per frame allowed for plan lookahead (rescue) (seconds; default 0.03). MAME's Lua waits only until py_timeout (default 0.05 s) "
                         "for a reply and otherwise proceeds with the previous input. Rescue candidates not finished are continued on the next frame. "
                         "0 = no limit (for tests where the game waits for replies, with a large PY_TIMEOUT)")
    ap.add_argument("--bomb-frames", type=int, default=None, metavar="N",
                    help="use a bomb if every direction is predicted to get hit within N frames (default 10; previously 5, before that 3)")
    ap.add_argument("--no-skip-display", action="store_true",
                    help="in the lookahead (tss_fastsim), do not skip processing that is only for the screen display (skipping is about 2x faster)")
    ap.add_argument("--no-c-score", action="store_true",
                    help="evaluate candidates in Python (score_candidate) instead of inside C (same results; C is faster)")
    ap.add_argument("--eval-budget", type=float, default=None, metavar="MS",
                    help="time limit for evaluating candidates in one decision (milliseconds; default 10; 0 = no limit; C evaluation only)")
    ap.add_argument("--frame-eval", type=float, default=None, metavar="MS",
                    help="finish evaluating candidates within this many milliseconds of the state's arrival (default 13; 0 = off; "
                         "the earlier of this and --eval-budget applies; C evaluation only)")
    ap.add_argument("--no-hle", action="store_true",
                    help="do not fast-forward uneventful loop iterations in C during lookahead (tss_fastsim) (same results; fast-forwarding is faster)")
    ap.add_argument("--no-dec", action="store_true",
                    help="in the lookahead (tss_fastsim), do not run the 68000 instructions from the pre-decoded table (the results are the same; about 3 times as fast with the table)")
    ap.add_argument("--no-ahead", action="store_true",
                    help="do not think ahead (after sending a reply, build the next state with the lookahead and make the decision for it in the idle time); think only after the state arrives")
    ap.add_argument("--no-death-c", action="store_true",
                    help="compute the reaper prediction in Python instead of C (same results; C is faster)")
    ap.add_argument("--no-stop-on-hit", action="store_true",
                    help="do not cut off candidate lookahead at the frame 2P's life drops (cutting off is faster; tss_fastsim only)")
    ap.add_argument("--no-boss-check", action="store_true",
                    help="before starting a perfect plan, do not check whether the boss comes into the plan's path (if it does, the plan is not started)")
    ap.add_argument("--no-next-hint", action="store_true",
                    help="do not send the expected input for the next frame with the reply (send the current input; disables NEXT_HINT)")
    ap.add_argument("--no-mid-logic-skip", action="store_true",
                    help="also think on states that arrive in the middle of the game's logic (during slowdown; the behaviour up to 2026-12-04)")
    ap.add_argument("--no-death-escape", action="store_true",
                    help="while a reaper is on the field, do not pick the direction to flee by the time until it reaches the player "
                         "after the move and the room to the edges (pick only by hits within 24 frames)")
    ap.add_argument("--no-death-esc-cont", action="store_true",
                    help="compare the directions to flee from reapers by staying after the candidate move instead of moving on")
    ap.add_argument("--death-esc-cap", type=int, default=None,
                    help="with a reaper present, treat every move as equal once the frames until it reaches the player are at least this (default 120; 30 with --no-death-esc-cont)")
    ap.add_argument("--no-death-center", action="store_true",
                    help="do not add the move toward the reaper's turning-circle center to the candidates")
    ap.add_argument("--center-hold", type=int, default=40,
                    help="once the move toward the reaper's turning-circle center is chosen, keep it until reaching the center, at most this many frames (0 turns it off; default 40)")
    ap.add_argument("--no-rise-trap", action="store_true",
                    help="do not avoid being pinned between zako that turn around low and rise (formations 4, 25 etc.) and the top edge")
    ap.add_argument("--no-boss-prep", action="store_true",
                    help="do not go under a sent boss while it is still coming in (before it can be hit)")
    ap.add_argument("--no-boss-rush", action="store_true",
                    help="do not go under a sent boss and press/release the shot every other frame to destroy it quickly")
    ap.add_argument("--boss-dist", type=int, default=48,
                    help="when shooting the boss, stay this many dots below its center (default 48)")
    ap.add_argument("--no-stun-hit", action="store_true",
                    help="in the lookahead, do not count entering knock-back stiffness / stun ($105940 = 5, 6) as a hit (only life loss)")
    ap.add_argument("--no-inv-death", action="store_true",
                    help="do not reflect the invincibility after stun ($10597C) in the reaper arrival prediction")
    ap.add_argument("--no-orb-over-charge", action="store_true",
                    help="keep charging for a level-2 extra attack even when an orb comes on our own field (by default the orb comes first "
                         "and the charge is stopped; tss_charge.ChargeEX.ORB_FIRST)")
    ap.add_argument("--rescue-carry", type=int, default=None, metavar="N",
                    help="when the plan is predicted to be hit and the ways to dodge are not all checked yet, stop the plan N frames before the hit "
                         "and go back to normal dodging (default 16; 6 before 2026-12-26)")
    ap.add_argument("--no-collapse-check", action="store_true",
                    help="when going back to the plan after a dodge, do not look ahead whether the plan can still detonate and give it up if not (COLLAPSE_CHECK)")
    ap.add_argument("--no-charge-ex", action="store_true",
                    help="do not send extra attacks with a level-2 charged shot (by default, they are sent when the opponent "
                         "gets a formation in perfect/charge_ex.json (now formation 12 and the bubble formations 32-39). README_charge.md)")
    ap.add_argument("--no-boss-lure", action="store_true",
                    help="do not lure the opponent's returned reverse attacks into zako blasts to send a boss attack (on by default. "
                         "A perfect plan is given up if a boss attack can be sent. tss_boss_lure.py)")
    ap.add_argument("--no-orb-charge", action="store_true",
                    help="stop holding a level-1 charge in orb formations to shoot a zako near the orb and detonate it"
                         " (tss_orb_charge.py)")
    ap.add_argument("--no-boss-charge", action="store_true",
                    help="do not time level-2 charged extra attacks to the attack of the boss we sent (tss_boss_charge.py)")
    ap.add_argument("--boss-charge-plan-first", action="store_true",
                    help="when that charge conflicts with a perfect plan, keep the plan and give up the charge")
    ap.add_argument("--no-boss-charge-early", action="store_true",
                    help="do not start that charge before the attack of the boss is known (56 frames after sending it)")
    ap.add_argument("--no-boss-charge-exact", action="store_true",
                    help="do not time the arrival exactly to the flames of Realy Till's boss (time it like the other attacks)")
    ap.add_argument("--boss-charge-fever", action="store_true",
                    help="also use that charge during our own fever (more shots are timed, but the total number of attacks drops)")
    ap.add_argument("--no-reverse-shot", action="store_true",
                    help="turn off aiming Tinker & Linker's charge shot in 8 directions to destroy reverse attacks and send extra attacks "
                         "(tss_reverse_shot.py)")
    ap.add_argument("--no-orb-plan-hold", action="store_true",
                    help="in orb formations, do not hold during a plan (after its last shot); charge only in normal play")
    ap.add_argument("--no-orb-plan-stop", action="store_true",
                    help="in orb formations, do not stop a plan early even if the lookahead shows it is bound to fail "
                         "(by default it is stopped at once to detonate the orb)")
    ap.add_argument("--no-freeze-orb", action="store_true",
                    help="also while there is an orb, look past the freeze at the start of a Fever only when something seems to hit within 24 frames (the previous behavior; by default, always look past it while there is an orb)")
    ap.add_argument("--no-charge-quit", action="store_true",
                    help="keep charging even when every move is predicted to lose life within 24 frames (by default, charging stops if releasing and shooting avoids it)")
    ap.add_argument("--no-boss-pin", action="store_true",
                    help="aim at a zako that takes the orb before the boss also when the boss coming down would close the way out at the edge (by default, the boss comes first then)")
    ap.add_argument("--no-orb-aim-first", action="store_true",
                    help="the behavior before 2026-12-27: also while aiming at a zako whose chain takes the orb, use the usual firing when "
                         "a sent attack is above, and go under the boss when there is one (by default, shoot at the moment the shot is "
                         "known to hit that zako, and aim at it before the boss)")
    ap.add_argument("--no-charge-room", action="store_true",
                    help="also while charging, prefer widening the gap to objects up to 6 dots over staying away from the edges "
                         "(by default, while charging, it stays away from the edges as long as the gap is above 3 dots)")
    ap.add_argument("--charge-config", default=None, metavar="JSON",
                    help="settings file for the charged shot (default perfect/charge_ex.json: aimed frames, frames to reach per character, adjustment)")
    ap.add_argument("--no-stun-mash", action="store_true",
                    help="while stunned (player state 6), disable alternately pressing up/left/A and down/right every frame to recover faster")
    ap.add_argument("--prep-gap", type=float, default=None, metavar="DOTS",
                    help="while heading to the waiting position, prefer the desired direction if the gap to objects is this many dots or more (default 6)")
    ap.add_argument("--decoy", action="store_true",
                    help="use with --prep: while the opponent's chain continues, stay at a position to the side of the waiting position (decoy) "
                         "to divert the aim of sent attacks away from the waiting position. Had no effect in MAME tests")
    ap.add_argument("--perfect-any-speed", action="store_true",
                    help="use plans even when the formation speed differs from when the plan was made (normally only at the same speed)")
    a = ap.parse_args()
    import os
    if a.record and not a.no_log_file:
        tee_console(a.record)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, script_dir)          # tss_sim.py / tss_record.py go in the same folder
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
            # e.g. a different ROM version: use the ROM table
            print("[agent] WARNING: the speed tables in the ROM differ from tss_speeds.py; using the ROM's values", file=sys.stderr)
            SPD.MOVE.clear(); SPD.MOVE.update(m_); SPD.SHOT.clear(); SPD.SHOT.update(s_)
        value_path = os.path.abspath(a.value) if a.value else None
        if value_path:
            from tss_learn import ValueNet
            VALUE_NET = ValueNet.load(value_path)
            print(f"[agent] value net {value_path}", file=sys.stderr)
        shared = 1                               # number of processes that share the evaluation (the agent itself included)
        if a.workers > 1 and C_SCORE and VALUE_NET is None and getattr(GAME_SIM, "FAST_SCORE", False):
            # Share the C evaluation (score_plans) with helper processes (2026-12-26)
            if a.workers > (os.cpu_count() or a.workers):
                print(f"[agent] WARNING: --workers {a.workers} is more than the {os.cpu_count()} CPU cores of this PC", file=sys.stderr)
            from tss_score_pool import ScorePool
            GAME_SIM.pool = ScorePool(a.workers, os.path.abspath(a.rom), os.path.abspath(a.bios) if a.bios else None,
                                      log=lambda m: print(m, file=sys.stderr, flush=True),
                                      skip_display=SKIP_DISPLAY, hle=SIM_HLE, dec=SIM_DEC)
            shared = len(GAME_SIM.pool)
        elif a.workers > 1:
            # With the learned value (--value), unicorn or --no-c-score: the older way, where Python evaluates each candidate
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
            raise SystemExit("--practice-1p needs --perfect-keys (e.g. 21/0@15,13/0@20)")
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
                raise SystemExit("--perfect-demo-side takes same or opp (e.g. opp:20:0x7200)")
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
                  + ("" if GAME_SIM is not None else "  (no --rom, so simple judgement without lookahead)"), file=sys.stderr)
        if a.prep_gap is not None:
            Agent.GOAL_SAFE = int(a.prep_gap * DOT)
            Agent.GOAL_GAP = Agent.GOAL_SAFE
        PERFECT.PREP = a.prep
        PERFECT.DECOY = a.decoy
        print(f"[agent] perfect plans: {len(lib['plans'])} formations ({lib_path})"
              + ("  DEMO" if a.perfect_demo else "") + ("  MENU" if a.perfect_menu else ""), file=sys.stderr)
    elif a.perfect_demo:
        print("[agent] --perfect-demo needs a plan file", file=sys.stderr)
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
        OrbCharge.PLAN_STOP = not a.no_orb_plan_stop and hasattr(GAME_SIM, "core")   # only with the fast lookahead (_tss_fastsim)
        ORB_CHARGE = OrbCharge(GAME_SIM, log=lambda m: print(m, file=sys.stderr, flush=True))
        print(f"[agent] orb charge: hold a level-1 charge in orb formations"
              + (" (also after the plan's last shot)" if OrbCharge.PLAN_HOLD else ""), file=sys.stderr)
    global BOSS_CHARGE
    if not (a.no_boss_charge or a.practice_1p or a.perfect_demo or a.perfect_menu) and hasattr(GAME_SIM, "core"):   # only with the fast look-ahead (_tss_fastsim)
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
    if not (a.no_boss_lure or a.practice_1p or a.perfect_demo or a.perfect_menu) and hasattr(GAME_SIM, "core"):   # only with the fast simulator (_tss_fastsim)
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
    # Think ahead only with the C lookahead (tss_fastsim) and when mid-logic states are skipped.
    # Not in demo and practice modes (they write formations into RAM and must see the moment 1P presses C, so they need the real state)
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
