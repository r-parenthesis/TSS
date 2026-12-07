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

--workers N: run the lookahead of the 9 candidates in N processes in parallel. With one, one run takes 40-100 ms,
    which does not fit in one frame (about 17 ms). Use about the number of CPU cores - 1 (max 9).

Protocol (one line at a time, newline separated, numbers in decimal):
    MAME -> Python
        S <frame> <x> <y> <slowed 0/1> <shots> <number of objects> <gauge> <gauge_max> <charging 0/1>
          <bombs> <bombing 0/1> <bomb_lock 0/1> <boss 0/1> <boss_x> <boss_y> <boss_hp> <boss_state>
          <death_next_hp> <death_turn> <death_speed>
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
        A <bits> <frame>   bits: 1=up 2=down 4=left 8=right 16=shot 32=bomb. frame: which S this replies to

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
from tss_side import swap_ram, swap_regs, swap_addr
import math
import tss_speeds as SPD
import socket
import sys
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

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
    preds = predict_deaths(s, frames, me_path=path, freeze=freeze)
    inv = 0
    if INV_DEATH and s.ram is not None:
        w = (s.ram[INV_ADDR] << 8) | s.ram[INV_ADDR + 1]
        inv = 0 if w == 0xFFFF else w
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
STUN_PATTERN = (0x15, 0x0A)     # up, left, A / down, right
STUN_STATE = 6
# Knocked-back stiffness ($105940 = 5) and stun (6): the player cannot move and cannot bomb. With low life (4 in the 2026-12-07
# test), touching a zako does not reduce life but puts the player in this state. In the lookahead, entering this state counts as
# a hit even if life does not drop (HIT_STATES_REAL; --no-stun-hit turns it off. 2026-12-07 test, round 3: at life 4 the player
# touched zako, stayed stiff/stunned and was caught by a reaper while holding 7 bombs. From frame 123070, every direction touched
# a zako within 8-23 frames; only a bomb prevented it)
HIT_STATES = (5, 6)
HIT_STATES_REAL = True
# Bomb while stiff/stunned (STUN_BOMB; --no-stun-bomb turns it off): if B is held at the moment the stiffness/stun ends, a bomb
# comes out. While stiff/stunned, every STUN_BOMB_EVERY frames, look ahead STUN_BOMB_LOOK frames with mashing only (no bomb) and
# with B mixed into every other frame of the mashing; mix in B only when life drops without a bomb and not with one (or the drop
# is delayed by STUN_BOMB_GAIN frames or more). (Same scene: mixing in B from frame 123100 made a bomb come out when the stun
# ended around 123130 and destroyed the reaper)
STUN_BOMB = True
STUN_BOMB_LOOK = 120
STUN_BOMB_EVERY = 4
STUN_BOMB_GAIN = 60


def stun_bomb_check(s: "State") -> Optional[bool]:
    """While stiff/stunned: True if B should be mixed in, False if not, None if the lookahead is unavailable"""
    if GAME_SIM is None or s.ram is None or s.regs is None or s.ram[0xD021] == 0:
        return None
    n, life0, held1 = STUN_BOMB_LOOK, s.ram[0xD014], s.ram[0xFD96]
    # Keep mashing (STUN_PATTERN) during the stiffness (5) too (the stun (6) that follows ends sooner. In the frame-123100 scene,
    # pressing only B every other frame was too late; mashing with B mixed in was in time)
    base = [STUN_PATTERN[t % 2] for t in range(n)]
    res = []
    old = getattr(GAME_SIM, "record_boxes", True)
    GAME_SIM.record_boxes = True
    try:
        for inp in (base, [b | (BOMB if t % 2 == 0 else 0) for t, b in enumerate(base)]):
            if getattr(GAME_SIM, "FAST_INPUTS", False):
                GAME_SIM.predict_run(s.ram, s.regs, n, kinds=(5,), p2_input=inp, p1_input=held1)
            else:
                GAME_SIM.predict_run(s.ram, s.regs, n, kinds=(5,), p2_input=lambda t, _i=inp: _i[t - 1],
                                     p1_input=lambda t: held1)
            lives = [bx.get("life", life0) for bx in GAME_SIM.last_boxes]
            res.append(next((t for t, l in enumerate(lives, 1) if l < life0), n + 1))
    finally:
        GAME_SIM.record_boxes = old
    no_bomb, with_bomb = res
    return no_bomb <= n and (with_bomb > n or with_bomb - no_bomb >= STUN_BOMB_GAIN)

PERFECT = None           # formation perfect plans (tss_perfect_play.PerfectPlayer). Loaded with --perfect in main()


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


# Evaluate candidates in parallel in separate processes (created with --workers in main()).
# The 9 lookaheads in one process take 40-100 ms each time and do not fit in one frame (about 17 ms).
EVAL_POOL = None
_W_SIM = None
VALUE_NET = None         # trained state evaluation (tss_learn.ValueNet). Loaded with --value in main()


# skip display processing in the lookahead (tss_fastsim) (disable with --no-skip-display)
SKIP_DISPLAY = True


def new_game_sim(rom, bios, kind: str = "auto"):
    """Create the lookahead simulator.
    kind: "fast" = C extension module (tss_fastsim; 68000 execution by Musashi; about 4-5 times faster than the unicorn version),
          "unicorn" = tss_sim (unicorn), "auto" = tss_fastsim if built, else unicorn.
    Both are used the same way and give the same results (see tss_fastsim.py)."""
    if kind in ("auto", "fast"):
        try:
            from tss_fastsim import FastSim
            return FastSim(rom, bios, skip_display=SKIP_DISPLAY)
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
                 skip_display=True):
    global _W_SIM, VALUE_NET, _W_SHM, STOP_ON_HIT, SKIP_DISPLAY
    STOP_ON_HIT = stop_on_hit
    SKIP_DISPLAY = skip_display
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
    REPLAN = 3           # how often (frames) to choose again (the 9 lookaheads take about 100-200 ms in one process.
                         # Parallelize with --workers. Frames that miss the deadline keep the previous input)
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
    DANGER_BOMB = 5      # bomb if every direction hits within this many frames (2026-12-04: 3 -> 5. With replies 2-3 frames late,
                         # a bomb decided 3 frames ahead was too late for the hit. Changeable with --bomb-frames)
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
    GOAL_HOLD_FIRE = 6 * DOT   # within this of the waiting position and with no zako on your field, do not fire
                               # (plans are made in the state "no shots out when the formation starts")

    # fire only when there is a target (prevents shots fired between formations from hitting the next formation)
    SHOOT_KINDS = (1, 2, 3, 5, 9, 10, 11, 12, 20, 21)   # objects that can be shot (zako, bubbles, orbs, reapers, sent attacks, bosses)
    SHOT_RANGE = 0x3400       # height shots reach (above the player; normal shots vanish after about 50 x $100)
    SHOT_LOOK = 12            # how many frames ahead to look to see whether something enters the shot's path
    SHOT_HALF = 6 * DOT       # half width of the shot's path (includes the object's half width when its box is unknown)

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
    CHASE = True
    RESUME_GAP = 3            # if decide was not called for longer than this (e.g. running a plan), choose the move again
    HURT_LOG = True           # on a hit, show the last 30 frames (frames that were thought about)
    CHASE_BELOW = 0x1C00      # fire from this far below the targeted zako (inside the shot's reach SHOT_RANGE)
    CHASE_MIN_UP = 0x0C00     # if the zako is lower than this above the player's lowest position ($5000), it cannot be shot, so do not target it
    CHASE_THREAT = 24 * DOT   # target first zako that come closer than this within the next 40 frames
    CHASE_DIVE = 0x40         # do not chase zako that come down toward the player faster than this
    SHOT_VY = 0x2C0           # upward shot speed per frame (substitute when there is no RAM; character 3; tss_speeds.SHOT)

    def _plan_path(self, s: State, plan, then=None, frames=0):
        """Player position f(t) after the candidate move (one direction or a per-frame sequence) (t = 0 is now; stays after H frames)
        If then is given, keep moving in that direction after H frames (stopping at the edges))"""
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
        if then:
            for _ in range(max(0, frames - len(pts))):
                if then & RIGHT:
                    x = min(x + sp, FIELD_X[1])
                elif then & LEFT:
                    x = max(x - sp, FIELD_X[0])
                if then & UP:
                    y = min(y + sp, FIELD_Y[1])
                elif then & DOWN:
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

    def death_first(self, s: State, plan) -> int:
        """Frames until a reaper reaches the player if it stays after the move (stage 1 only; DEATH_ESC_LOOK + 1 if none)"""
        L = self.DEATH_ESC_LOOK
        res = death_arrival(s, L, me_path=self._plan_path(s, plan), freeze=self.freeze_left)
        return min((r["hit_t"] for r in res if r["hit_t"] is not None), default=L + 1)

    def death_escape(self, s: State, plan) -> int:
        """Frames until a reaper reaches the player after the candidate move (DEATH_ESC_LOOK + 1 if none does).
        Stage 1: staying after the candidate move. With DEATH_ESC_TWO (two-stage lookahead), if stage 1 is earlier than DEATH_ESC_CAP,
        use the latest arrival over continuing in any of the 9 directions (staying included) after the candidate move.
        A reaper always reaches a player that stays, so stage 1 alone picked "run straight away" and ended in corners (where there is
        no further direction to escape). Stage 2 lets moves that keep escaping (e.g. slipping past the reaper's side) be chosen"""
        L = self.DEATH_ESC_LOOK

        def first(path):
            res = death_arrival(s, L, me_path=path, freeze=self.freeze_left)
            return min((r["hit_t"] for r in res if r["hit_t"] is not None), default=L + 1)
        t1 = first(self._plan_path(s, plan))
        if not self.DEATH_ESC_TWO or t1 >= self.DEATH_ESC_CAP:
            return t1
        best = t1
        for d in MOVES:
            if d == STAY:
                continue
            best = max(best, first(self._plan_path(s, plan, then=d, frames=L)))
            if best > L:
                break
        self.death_two += 1
        return best

    def chase_goal(self, s: State):
        """Firing position (x, y, "chase", None) or None. Target order: approaching zako -> low zako -> zako with little HP"""
        c = next(self._chase_cands(s), None)
        return None if c is None else c[0]

    def _chase_cands(self, s: State):
        """Yield firing position candidates ((x, y, "chase", None), target zako) in target order (see chase_goal)"""
        zs = [o for o in s.objects if o.kind in (1, 2, 3) and o.hp > 0]
        if not zs:
            return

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
            yield (gx, gy, "chase", None), o

    # Clear what is left of an incomplete formation (found by track_formation; decide chases the zako left
    # before going to the next formation's waiting position)
    CLEAR = True
    CLEAR_GAP = 45            # after a formation zako falls (or leaves), if no other one falls for this many frames the
                              # formation counts as incomplete (same as tss_perfect_play.PerfectPlayer.CHAIN_GAP: wait while the chain runs)

    def track_formation(self, s: State, in_plan: bool):
        """Call every frame (also while a plan runs). Checks whether the current formation is incomplete (the perfect plan
        was given up, or some zako fell (blast, shot, left the screen) and then the chain stopped with zako left) and puts
        the reason in self.form["broken"]. The zako left of an incomplete formation cannot give a perfect, so decide shoots
        them instead of waiting at the waiting position. A new formation (the spawned count $10D50E went down) or being
        outside a round starts over"""
        r = s.ram
        if r is None:
            return
        in_round = r[0x5928] != 0 and r[0x597A] == 1
        n = r[0xD50E]
        alive = {o.slot for o in s.objects if o.kind in (1, 2, 3)}
        f = self.form
        if not in_round or f is None or n < f["n"]:
            if f is not None and f["broken"]:
                self._clear_end(s, f, "left" if f["alive"] else "cleared")
            self.form = None if not in_round else \
                {"n": n, "alive": alive, "kills": 0, "last_kill": None, "plan": False, "broken": None, "since": None}
            return
        died = f["alive"] - alive
        if died:
            f["kills"] += len(died)
            f["last_kill"] = s.frame
        f["n"], f["alive"] = n, alive
        if in_plan:
            f["plan"] = True
        if f["broken"] is None and alive and not in_plan:
            why = None
            if f["plan"]:
                why = "the perfect plan was given up"
            elif f["kills"] and s.frame - f["last_kill"] > self.CLEAR_GAP:
                why = f"{f['kills']} zako were destroyed and no more fell for {s.frame - f['last_kill']} frames"
            if why:
                f["broken"], f["since"] = why, s.frame
                self.clear_stats["formations"] += 1
                if self.HURT_LOG:
                    print(f"[clear] f{s.frame} formation incomplete ({why}): shoot the {len(alive)} zako left "
                          f"before going to the next waiting position", file=sys.stderr, flush=True)
        elif f["broken"] and not alive and r[0xD50A] != 0:
            self._clear_end(s, f, "cleared")
            f["broken"] = ""                      # done (count it only once)

    def _clear_end(self, s: State, f, how):
        self.clear_stats[how] += 1
        self.clear_stats["frames"] += s.frame - f["since"]
        if self.HURT_LOG:
            print(f"[clear] f{s.frame} {'all zako left are gone' if how == 'cleared' else 'formation ended with zako left'} "
                  f"({s.frame - f['since']} frames)", file=sys.stderr, flush=True)

    # Go to shoot the zako left only when it is safe (2026-12-06 MAME test: always chasing them, all 13 hits outside plans
    # happened while chasing (6 zako contacts, 6 attacks)). Predict going straight to the firing position and staying
    # there for SAFE_LOOK frames (_safe_tracks, _safe_gap); if the gap to attacks or zako is too small, do not go there
    CLEAR_ATT = 10 * DOT      # gap to attacks (reaper, sent attacks, boss parts) must be at least this
    CLEAR_ZAKO = 6 * DOT      # gap to formation zako must be at least this
    CLEAR_NEAR = 16 * DOT     # do not chase zako closer than this to the player (leave them to dodging)
    CLEAR_TRIES = 3           # number of firing position candidates to check
    CLEAR_EVERY = 6           # check again every this many frames

    def clear_goal(self, s: State):
        """Firing position (x, y, "chase", None) for the zako left of an incomplete formation, or None (no safe one)"""
        c = self.clear_cache
        if c is not None and 0 <= s.frame - c[0] < self.CLEAR_EVERY:
            return self._chase_lead(s, c[1])
        tracks = None
        res = None
        tried = 0
        for g, z in self._chase_cands(s):
            if max(abs(z.x - s.x), abs(z.y - s.y)) < self.CLEAR_NEAR:
                continue
            if tracks is None:
                tracks = self._safe_tracks(s)
            ga, gz = self._safe_gap(s, tracks[0], tracks[1], g[0], g[1])
            tried += 1
            if ga >= self.CLEAR_ATT and gz >= self.CLEAR_ZAKO:
                res = (g, z.slot)
                break
            if tried >= self.CLEAR_TRIES:
                break
        if res is None:
            self.clear_stats["unsafe"] += 1
        self.clear_cache = (s.frame, res)
        return None if res is None else res[0]

    def _chase_lead(self, s: State, res):
        """Current firing position for the remembered target zako (slot)"""
        if res is None:
            return None
        g, slot = res
        o = next((o for o in s.objects if o.slot == slot and o.kind in (1, 2, 3)), None)
        if o is None or max(abs(o.x - s.x), abs(o.y - s.y)) < self.CLEAR_NEAR:
            self.clear_cache = None               # the target is gone or came close: check again next frame
            return None
        k = max(1, self.CHASE_BELOW // (self.shot_vy or self.SHOT_VY))
        gx = min(max(o.x + o.dx * k, FIELD_X[0]), FIELD_X[1])
        gy = max(FIELD_Y[0], min(o.y + o.dy * k - self.CHASE_BELOW, FIELD_Y[1]))
        return (gx, gy, "chase", None)

    def clearing(self) -> bool:
        """zako of an incomplete formation are left"""
        return bool(self.CLEAR and self.form and self.form["broken"] and self.form["alive"])

    # lure sent attacks (those flying in parabolas) to the screen edge (when not running a plan; see lure_goal)
    LURE = True
    LURE_IN = 10 * DOT        # wait this far inside the edge (touching the edge leaves no room to dodge)
    LURE_LOW = 0x1800         # upper limit of the waiting height (up to this far above the bottom)
    # With a reaper present (DEATH_LURE_IN; --death-lure-in 0 turns it off): keep the position for luring attacks and the position
    # away from the landing columns this far inside the left/right and top/bottom edges (in a corner there is no room to escape
    # the reaper. 2026-12-07 test, round 2: with no bombs, the away goal was right next to the bottom-left corner ($9D00, $5000);
    # the player stayed there and was caught by a reaper)
    DEATH_LURE_IN = 24 * DOT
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
    # every move counts as equal. Without the cap, the place farthest from the reaper (the opposite corner) always looked best, and
    # "run into the corner" won over the corner-avoidance item (NOBOMB_CORNER) (2026-12-07 test: with no bombs the player ran into
    # the bottom-right corner, stayed there and was caught by a reaper coming from the top left)
    DEATH_ESC_CAP = 60
    # Two-stage lookahead (DEATH_ESC_TWO; --no-death-esc-two turns it off): see death_escape (2026-12-07 test: when a reaper came
    # close the player ran into the bottom-right corner and was caught)
    DEATH_ESC_TWO = True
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
    # Bomb against reapers (DEATH_BOMB; --death-bomb-frames 0 turns it off): if a reaper is present and reaches the player within
    # DEATH_BOMB frames whatever candidate move is taken (death_escape), bomb without waiting for the real-hit prediction (DANGER_BOMB).
    # A reaper is destroyed about 17 frames after the bomb is pressed, and pressing at least 2 frames before contact prevents the hit,
    # but replies can also lag 2-3 frames (2026-12-07 test, rounds 1 and 3: against fast-turning reapers the DANGER_BOMB = 5 decision
    # came 1 frame before the hit, and the player was caught while holding 2-3 bombs)
    DEATH_BOMB = 12
    # Also bomb on the arrival predicted for the chosen move (DEATH_BOMB_CHOSEN; --no-death-bomb-chosen turns it off) (2026-12-07 test,
    # round 3: some candidate was predicted "never reached", so no bomb was used; the player did not keep to that candidate and was
    # caught while holding 3 bombs)
    DEATH_BOMB_CHOSEN = True
    # Avoid corners with no bombs (NOBOMB_CORNER; --nobomb-corner 0 turns it off): with no bombs, even without a reaper (a reaper can
    # appear at any time from the opponent's chains), the farther the position after the candidate move is from a corner, the better.
    # Distance from a corner = the larger of the distance to the nearer left/right edge and to the nearer top/bottom edge (merely
    # running along an edge is not a corner). NOBOMB_CORNER or more counts as equal; compared after the real-hit and reaper items and
    # before the box-hit time (2026-12-07 test, round 5: with no bombs the player stayed in the bottom-left corner while dodging sent
    # attacks, and could not escape when a reaper came)
    NOBOMB_CORNER = 32 * DOT
    DEATH_ROOM = 32 * DOT     # while a reaper is on the field, this much room to the edges counts as enough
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
                hr = self.start_hurt_round(clock, partial=False)
            elif self.hurt_seen == 0:                    # the first frame seen after connecting is already mid-round
                hr = self.start_hurt_round(clock, partial=True)
        if hr is not None:
            hr["clk"] = clock
        self.hurt_seen += 1
        if (hr is not None and not hr["over"] and p is not None and p[2] and in_round
                and life < p[0] and s.frame <= p[1] + 2):
            t = (clock - hr["c0"]) & 0xFFFF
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
            hr["t"] = (clock - hr["c0"]) & 0xFFFF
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

    def start_hurt_round(self, clock: int, partial: bool) -> dict:
        self.hurt_rounds_n += 1
        # the in-game time is reset to 0 at round start, so when joined mid-round, count from 0 (matches the Lua elapsed time)
        self.hurt_round = {"n": self.hurt_rounds_n, "c0": 0 if partial else clock, "partial": partial, "hurt": 0, "life": 0, "plan": 0,
                           "over": False, "t": None, "result": None}
        if self.HURT_LOG:
            print(f"[hurt] round {self.hurt_rounds_n} start" + (" (joined mid-round: counting from here)" if partial else ""),
                  file=sys.stderr, flush=True)
        return self.hurt_round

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
        if s.ram is not None:
            lc = (s.ram[0xBB0A] << 8) | s.ram[0xBB0B]
            if self.logic_prev is not None:
                self.logic_t += (lc - self.logic_prev) & 0xFFFF if lc != LOGIC_CAP else 1
            self.logic_prev = lc
        else:
            self.logic_t += 1
        now = self.logic_t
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
        inner = self.LURE_IN
        ylo, yhi = FIELD_Y
        if self.DEATH_LURE_IN and s.deaths:
            inner = max(inner, self.DEATH_LURE_IN)
            ylo, yhi = FIELD_Y[0] + self.DEATH_LURE_IN, FIELD_Y[1] - self.DEATH_LURE_IN
        lx = FIELD_X[0] + inner if side < 0 else FIELD_X[1] - inner
        pend = [a["appear"] + self.LAUNCH_WAIT - self.logic_t for a in self.att_track.values()
                if a["launch"] is None and a["appear"] is not None]
        pend = [t for t in pend if t >= -2]
        need = abs(s.x - lx) // speed + self.LURE_LEAD
        if pend and min(pend) <= need:
            self.lure_side = side
            y = max(ylo, min(s.y, FIELD_Y[0] + self.LURE_LOW, yhi))
            return (lx, y, "lure", None)
        if not pend:
            self.lure_side = None
        # move away from the landing column of launched attacks
        cols = [a["land_x"] for a in self.att_track.values() if a["land_x"] is not None
                and self.logic_t - a["launch"] <= self.LAND_WITHIN]
        if cols:
            best = max(range(FIELD_X[0] + inner, FIELD_X[1] - inner + 1, 2 * DOT),
                       key=lambda x: (min(abs(x - c) for c in cols), -abs(x - s.x)))
            y = max(ylo, min(s.y, yhi))
            if min(abs(s.x - c) for c in cols) < self.AWAY_DX or abs(best - s.x) > 4 * DOT or y != s.y:
                return (best, y, "away", None)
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
        self.form = None          # state of the current formation (track_formation)
        self.clear_stats = {"formations": 0, "cleared": 0, "left": 0, "frames": 0, "unsafe": 0}
        self.clear_cache = None   # (frame checked, (firing position, target zako slot) or None)
        self.att_track = {}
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
        self.plan = STAY          # direction currently being held
        self.plan_age = 0
        self.speed = 2 * DOT      # player movement per frame (from the P ROM table if RAM is available; otherwise learned from movement)
        self.shot_vy = None       # upward shot speed per frame (P ROM table)
        self.prev = None          # previous frame's (x, y, direction pressed)
        self.round_t = 0          # frames since the start of the round
        self.plan_seq = []        # sequence of directions to press (for moves that change direction midway)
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
        self.death_bombs = 0      # DEATH_BOMB: reaper bombs used before the real-hit prediction
        self.death_two = 0        # DEATH_ESC_TWO: two-stage escape lookaheads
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
        """A to press t frames later (t = 1 is the next frame)"""
        return FIRE if (self.fire_timer + t - 1) % 6 < 3 else 0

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
    def _cand_args(self, s: State, plan, fire=True):
        """plan: a direction (same for all frames) or a sequence of directions per frame (length H).
        fire: add the usual firing (press and release) (False: plan input as is; for looking ahead the rest of a plan)"""
        seq = plan if isinstance(plan, (list, tuple)) else [plan] * self.H
        inputs = [seq[t - 1] | (self.fire_at(t) if fire else 0) for t in range(1, self.H + 1)]
        return (s.ram, s.regs, inputs, DODGE_KINDS, self.MARGIN, self.SAFE_GAP, self.ME_BOX, self.OBJ_BOX,
                self.round_t + self.H)

    def evaluate_sim(self, s: State, plan):
        return score_candidate(GAME_SIM, *self._cand_args(s, plan))

    def evaluate_plans(self, s: State, plans, fire=True):
        """Evaluate each candidate in plans (direction, or per-frame direction sequence). Sequence of results in the same form as score_candidate"""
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
        lc = int.from_bytes(s.ram[0xBB0A:0xBB0C], "big") if s.ram is not None else None
        if lc == LOGIC_CAP:
            lc = None                                      # stuck at the cap: count one step per frame
        ticks = 1
        if lc is not None and self.prev_lc is not None:
            ticks = (lc - self.prev_lc) & 0xFFFF
            if ticks > self.RESUME_GAP + 2:
                ticks = 1                                  # e.g. the round changed
        self.prev_lc = lc
        if (self.FREEZE_KEEP and sig == self.prev_sig and self.prev is not None and self.last_frame is not None
                and 0 < s.frame - self.last_frame <= self.RESUME_GAP):
            self.frozen += 1
            if self.freeze_planned and len(self.plan_seq) >= self.FREEZE_KEEP + ticks:
                self.last_frame = s.frame
                self.round_t += 1
                for _ in range(ticks):
                    self.plan = self.plan_seq.pop(0)
                    self.plan_age += 1
                bits = self.plan | (self.prev[2] & FIRE)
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
        if self.last_frame is None or not (0 < s.frame - self.last_frame <= self.RESUME_GAP):
            # decide is not called while running a plan (etc.). On the first frame back, do not use the remainder of the move chosen before the plan;
            # choose again at once (previously it kept the old move for up to 2 frames after returning and was hit)
            self.plan_seq = []
            self.plan_age = 0
            self.plan = STAY
            self.last_first_hit = 0
        self.last_frame = s.frame
        clearing = self.clearing()
        if self.goal is None or self.goal[2] in ("chase", "lure", "away", "safe") \
                or (clearing and self.goal[2] in ("wait", "decoy")):
            # while zako of an incomplete formation are left, shoot them before going to the next formation's waiting
            # (decoy) position (if none can be shot (too low / coming down), go to the waiting position)
            keep = self.goal if (self.goal is not None and self.goal[2] in ("wait", "decoy")) else None
            self.goal = None
            if self.LURE:
                self.goal = self.lure_goal(s)         # position to lure sent attacks to the edge / position to leave the lured edge
            if self.goal is None and clearing:
                self.goal = self.clear_goal(s)        # position to shoot the zako left of an incomplete formation (only when safe)
            elif self.goal is None and self.CHASE:
                self.goal = self.chase_goal(s)        # position to chase and shoot remaining formation zako
            if self.goal is None:
                self.goal = keep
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

            def corner_key(plan):
                """With no bombs: distance of the position after the move from a corner (up to NOBOMB_CORNER)"""
                if not (self.NOBOMB_CORNER and s.bombs == 0):
                    return 0
                x, y = self._plan_path(s, plan)(self.H)
                cr = max(min(x - FIELD_X[0], FIELD_X[1] - x), min(y - FIELD_Y[0], FIELD_Y[1] - y))
                return min(cr, self.NOBOMB_CORNER)

            def key(plan, ev):
                first_hit, gap, bomb_gain, wasted, coin_dist, value, real_hit, room = ev
                first = plan[0] if isinstance(plan, (list, tuple)) else plan
                dk = death_key(plan, room)
                ck = corner_key(plan)
                # with no bombs (a reaper catch cannot be prevented), compare the reaper terms before "boxes get close later"
                # (2026-12-07 MAME test: comparing the box check first kept the player in a corner while dodging a nearby attack,
                # and a reaper caught it)
                dk_first = dk if s.bombs == 0 else (0, 0)
                # 1) the later life really drops the better (not dropping is best)
                # 1.5) with no bombs: the farther (up to NOBOMB_CORNER) the position after the move is from a corner, the better
                # 2) the later the boxes get close (hit with the margin judgement) the better
                # 2.5) while a reaper is on the field: the later it reaches the player after the move the better, and DEATH_ROOM or more
                #      room to the edges (DEATH_ESCAPE)
                # 3) gaps of COIN_GAP or more count as equal (within that, prefer the coin)
                # 4) bombs increase 5) do not collect the coin on the points face 6) approach the bomb coin
                # 7) ROOM or more room to the edges (not cornered at edges or corners)
                # 8) trained evaluation (--value) 9) larger gap 10) desired direction 11) current direction (avoids wobbling)
                if self.goal is not None:
                    # while heading to the next formation's waiting position, if the gap is GOAL_GAP or more, prefer the desired direction over gap size
                    # if the waiting position is near the edge, relax the room-to-edge condition to that position's room
                    # directions toward the goal stop at the goal, so compare the goal's room, not the room after holding 24 frames (at the wall)
                    room_cap = max(0, min(self.ROOM, edge_room(self.goal[0], self.goal[1])))
                    r_ = room_cap if first == want else min(room, room_cap)
                    return (real_hit, dk_first, ck, first_hit, dk, min(gap, self.GOAL_SAFE), bomb_gain, not wasted, -coin_dist,
                            r_, round(value / self.VALUE_STEP), min(gap, self.GOAL_GAP),
                            first == want, gap, first == self.plan)
                return (real_hit, dk_first, ck, first_hit, dk, min(gap, self.COIN_GAP), bomb_gain, not wasted, -coin_dist,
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
            evs = self.evaluate_all(s) if len(plans) == len(MOVES) else (
                self.evaluate_plans(s, plans) if use_sim else self.evaluate_all(s))
            scored = [(key(m, ev), m, ev) for m, ev in zip(plans, evs)]
            scored.sort(key=lambda x: x[0], reverse=True)
            # if holding any direction makes life drop within H frames, also examine moves that change direction midway:
            # press each of the EMERGENCY_FIRST best directions for EMERGENCY_SWITCH frames, then hold another direction
            if use_sim and self.EMERGENCY_FIRST > 0 and scored[0][2][6] <= self.H:
                firsts = []
                for _, m, _ in scored:            # if continuing a move that changes direction midway, use its first direction
                    m0 = m[0] if isinstance(m, (list, tuple)) else m
                    if m0 not in firsts:
                        firsts.append(m0)
                    if len(firsts) >= self.EMERGENCY_FIRST:
                        break
                k = self.EMERGENCY_SWITCH
                plans = [[a] * k + [b] * (self.H - k) for a in firsts for b in MOVES if b != a]
                scored += [(key(p, ev), p, ev) for p, ev in zip(plans, self.evaluate_plans(s, plans))]
                scored.sort(key=lambda x: x[0], reverse=True)
                self.emergencies += 1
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
            # reaper: if a reaper reaches the player within DEATH_BOMB frames for every candidate, bomb early
            reaper_bomb = False
            if self.DEATH_BOMB and s.deaths and s.bombs > 0 and not s.bomb_lock and not s.bombing:
                best = max(death_cache.values()) if death_cache else max(self.death_escape(s, m) for m in MOVES)
                # also bomb when the chosen move itself (then staying) is reached within DEATH_BOMB frames (the chosen move lasts H frames, so a hit within it does not depend on the second stage)
                if best > self.DEATH_BOMB and self.DEATH_BOMB_CHOSEN:
                    best = min(best, self.death_first(s, plan))
                if best <= self.DEATH_BOMB:
                    reaper_bomb = True
                    if danger > self.DANGER_BOMB:
                        self.death_bombs += 1
                        print(f"[bomb] f{s.frame}: a reaper reaches the player within {best} frames for the chosen move or whatever the move — bomb early", file=sys.stderr, flush=True)
            if (danger <= self.DANGER_BOMB or reaper_bomb) and s.bombs > 0 and not s.bomb_lock and not s.bombing:
                bits |= BOMB
        # advance the chosen move sequence by the number of game logic runs (from its start if chosen again this frame)
        n_pop = 1 if self.plan_age == 0 else ticks
        for _ in range(n_pop):
            if self.plan_seq:
                self.plan = self.plan_seq.pop(0)
            self.plan_age += 1
        fire = self.fire_at(1) if self.has_target(s) else 0
        if (self.goal is not None and self.goal[2] == "wait"
                and max(abs(s.x - self.goal[0]), abs(s.y - self.goal[1])) <= self.GOAL_HOLD_FIRE
                and not any(o.kind in (1, 2, 3) for o in s.objects)):
            fire = 0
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

    last_first_hit = H + 1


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


def serve(host: str, port: int, log_path: Optional[str], record_dir: Optional[str] = None,
          record_rotate: int = 36000, pipe: Optional[str] = None):
    """Wait for a connection from MAME and return input for each frame's state.

    record_dir: if given, record all received states (tss_record.py format; a new file per connection
                and every record_rotate frames).
    The reply is "A <bits> <frame>". If thinking is late and the next state has already arrived, do not think about that state;
    return the previous input at once to catch up (prevents MAME from using late replies one per frame and keeping the delay).
    """
    import select
    agent = Agent()
    perfect = PERFECT
    if perfect is not None and hasattr(perfect, "evaluator"):
        # dodge and return to the plan (--dodge): used to look ahead the rest of the plan and the dodging move
        perfect.evaluator = ((lambda st_, plans_: agent.evaluate_plans(st_, plans_, fire=False))
                             if GAME_SIM is not None else None)
        perfect.plan_sim = GAME_SIM
        perfect.path_gap = path_min_gap       # measures the boxes' gap to attacks etc. when looking ahead the move back to the plan
        perfect.gap_kinds = DODGE_KINDS
        perfect.agent = agent
        perfect.death_arrival = death_arrival
    seq = None
    if SEQ_PREDICT:
        from tss_formation_seq import SeqTracker
        seq = SeqTracker()
        if perfect is not None:
            perfect.seq = seq             # prediction of the next formation (so the plan side can use it)
    log = open(log_path, "w") if log_path else None
    if pipe:
        # Talk to FBNeo's (Windows) Lua through named pipes (tss_p2_agent_fbneo.lua; the lines are the same as over the socket)
        from tss_pipe import PipeServer
        psrv = PipeServer(pipe)
        print(f"[agent] waiting on named pipes {psrv.path_up} / {psrv.path_down} (FBNeo)", file=sys.stderr)
    else:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((host, port))
        srv.listen(1)
        print(f"[agent] listening on {host}:{port}", file=sys.stderr)
    while True:
        if pipe:
            conn = f = psrv.accept()
            print("[agent] FBNeo connected (named pipes)", file=sys.stderr)
        else:
            conn, addr = srv.accept()
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            print(f"[agent] MAME connected from {addr}", file=sys.stderr)
            f = conn.makefile("rwb", buffering=0)
        buf: List[str] = []
        ram = None
        regs = None
        mode, p1_cpu = "agent", False
        side = 2                  # side driven by the Lua (5th field of the M line). With 1, 1P and 2P of RAM and registers are swapped
        rec = None
        bits = 0
        skipped = decided = errors = bad = mid_skips = 0
        stun_bomb_on, stun_bomb_at, stun_bombs = False, None, 0
        last_lc = None
        still = last_bits = 0
        nodecide = False

        def open_rec():
            from tss_record import RecordWriter, new_path
            path = new_path(record_dir)
            print(f"[agent] recording to {path}", file=sys.stderr)
            # with side = 1 too, the swapped view (2P's form) is recorded. Swapping twice gives the original (tss_side.swap_ram)
            return RecordWriter(path, {"mode": mode, "p1_cpu": p1_cpu, "start": time.strftime("%Y-%m-%d %H:%M:%S"),
                                       "agent": type(agent).__name__, "side": side})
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
                        agent.track_formation(st, perfect is not None and getattr(perfect, "active", None) is not None)
                    except Exception:
                        pass
                    try:
                        agent.observe(st)             # appearance and launch of sent attacks (every frame, also while running plans)
                    except Exception:
                        pass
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
                    elif (conn.pending() if pipe else select.select([conn], [], [], 0)[0]):
                        skipped += 1          # the next state has already arrived: catch up with the previous input without thinking
                        if perfect is not None and hasattr(perfect, "latch_menu_c") and perfect.latch_menu_c(ram):
                            try:
                                pb = perfect.step(st)        # practice-menu C frame: re-write the formation here even on a frame that is not decided
                                if pb is not None:
                                    bits = pb
                            except Exception:
                                pass
                    else:
                        # if the thinking code raises an exception, keep going (so the record is not interrupted). Exceptions are shown the 1st time and every 100th
                        try:
                            pb = perfect.step(st) if perfect is not None else None
                            # when the game is stopped (e.g. the practice menu is open; the game logic count $10BB0A does not increase),
                            # return at once without lookahead (lookahead in a stopped state is slow, and late replies would overflow MAME's send queue)
                            lc = ram[0xBB0A:0xBB0C] if ram is not None else None
                            # once the in-game time reaches its cap (59999 = 999.98 s) it no longer increases while the game runs: not a stop
                            still = still + 1 if (lc is not None and lc == last_lc and lc != LOGIC_CAP_B) else 0
                            last_lc = lc
                            if pb is not None:
                                bits = pb
                            elif still >= 3:              # not slowdown (1-2 frames) but stopped (e.g. menu open)
                                bits = 0                  # press nothing (the practice menu also responds to 2P's buttons, so do not keep them pressed)
                            else:
                                agent.goal = perfect.prep_goal(st) if hasattr(perfect, "prep_goal") else None
                                bits = agent.decide(st)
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
                        bits = STUN_PATTERN[0] if (last_bits & ~BOMB) != STUN_PATTERN[0] else STUN_PATTERN[1]
                        last_bits = bits
                    if STUN_BOMB and mode != "record" and not nodecide and ram is not None and ram[0x5940] in HIT_STATES:
                        # stiff/stunned: if a hit follows when it ends, mix B into the mashing so a bomb comes out at that moment
                        if stun_bomb_at is None or st.frame - stun_bomb_at >= STUN_BOMB_EVERY or st.frame < stun_bomb_at:
                            try:
                                sb = stun_bomb_check(st)
                            except Exception:
                                sb = None
                            if sb and not stun_bomb_on:
                                print(f"[stun] f{st.frame} state {ram[0x5940]}: a hit is predicted after it ends — "
                                      f"mix B in to bomb at the moment it ends", file=sys.stderr, flush=True)
                                stun_bombs += 1
                            stun_bomb_on, stun_bomb_at = bool(sb), st.frame
                        if stun_bomb_on:
                            # mash with B mixed in (B on the STUN_PATTERN[0] frames, as in stun_bomb_check)
                            bits = STUN_PATTERN[0] | BOMB if (last_bits & ~BOMB) != STUN_PATTERN[0] else STUN_PATTERN[1]
                            last_bits = bits
                    else:
                        stun_bomb_on, stun_bomb_at = False, None
                    if perfect is not None:
                        for addr, data in perfect.pop_writes():
                            for i, v in enumerate(data):
                                a = addr + i if side == 2 else swap_addr(addr + i)
                                f.write(b"W %d %d\n" % (a, v))
                    if not nodecide or pipe:
                        # FBNeo's Lua cannot read without waiting, so also answer X states with an A line (Lua reads up to it and ignores the input)
                        f.write(b"A %d %d\n" % (bits, st.frame))
                    nodecide = False
                    if record_dir:
                        if rec is None:
                            rec = open_rec()
                        rec.write(st.frame, bits, st.regs, st.ram)
                        if rec.frames >= record_rotate:
                            rec.close(); rec = open_rec()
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
        print(f"[agent] incomplete formations: {agent.clear_stats}", file=sys.stderr)
        if perfect is not None and hasattr(perfect, "aim_stats"):
            print(f"[agent] aim shift: {perfect.aim_stats}", file=sys.stderr)
            print(f"[agent] dodges: {perfect.dodge_stats}, return check: {getattr(perfect, 'return_stats', {})}",
                  file=sys.stderr)
            print(f"[agent] boss check before plans: checked {getattr(perfect, 'boss_checks', 0)}, "
                  f"did not start {getattr(perfect, 'boss_skips', 0)}", file=sys.stderr)
            print(f"[agent] reaper check before plans: checked {perfect.death_checks}, did not start {perfect.death_skips}; "
                  f"gave up during plans {getattr(perfect, 'death_aborts', 0)}", file=sys.stderr)
        print(f"[agent] MAME disconnected (decided {decided}, skipped {skipped}, mid-logic {mid_skips}, errors {errors}, broken {bad}, stun bombs {stun_bombs}, early reaper bombs {agent.death_bombs}, two-stage escapes {agent.death_two}, reaper-center moves {agent.death_center_n}, center holds {agent.center_holds})", file=sys.stderr)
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
    ap.add_argument("--no-lure-after-trigger", action="store_true",
                    help="after detonation, do not move to the position that diverts the aim of incoming attacks to the screen edge (bottom left, else top right). "
                         "By default it moves there if lookahead shows that moving there without firing keeps the perfect and avoids hits")
    ap.add_argument("--lure-fixed", action="store_true",
                    help="choose the edge position to move to after detonation always in the order bottom left -> top right, without weighing the next formation's waiting position")
    ap.add_argument("--no-continue-margin", action="store_true",
                    help="when a dangerous object is near midway through a plan, continue the plan if lookahead shows no life loss (the old behaviour). "
                         "By default it also does not continue when the hitbox gap falls to 3 dots or less (a near graze)")
    ap.add_argument("--continue-gap", type=float, default=1.0,
                    help="when a dangerous object is near midway through a plan, the hitbox gap (dots) required to continue the plan (default 1). "
                         "Does not continue if it falls to this or less (unused with --no-continue-margin)")
    ap.add_argument("--workers", type=int, default=0,
                    help="number of processes looking ahead candidates in parallel (0 = none. About the number of CPU cores - 1; max 9 is enough. "
                         "1 cannot parallelize and is only slower due to handoff, so it is treated as 0)")
    ap.add_argument("--record", default=None, metavar="DIR", help="record all received states to DIR (tss_record.py)")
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
    ap.add_argument("--no-chase", action="store_true",
                    help="when not running a plan, disable chasing and shooting remaining formation zako (previous version: just move below zako above)")
    ap.add_argument("--no-death-escape", action="store_true",
                    help="while a reaper is on the field, do not pick the direction to flee by the time until it reaches the player "
                         "after the move and the room to the edges (pick only by hits within 24 frames)")
    ap.add_argument("--no-clear", action="store_true",
                    help="when a formation is incomplete (plan given up, or the chain stopped after some zako fell), do not "
                         "shoot the zako left before going to the next waiting position")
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
    ap.add_argument("--no-death-run", action="store_true",
                    help="during a perfect plan, do not give up the plan even if a reaper is predicted to reach the player soon")
    ap.add_argument("--no-death-check", action="store_true",
                    help="before starting a perfect plan, do not check whether a reaper reaches the player during the plan (if it does, the plan is not started)")
    ap.add_argument("--death-log", action="store_true",
                    help="for each reaper, show whether it reaches the player if staying at the current position, and after how many frames ([death] ...)")
    ap.add_argument("--aim-dry", action="store_true", help=argparse.SUPPRESS)   # for testing: only predict, do not side-step
    ap.add_argument("--no-aim-dodge", action="store_true",
                    help="disable side-stepping just before launch to divert the aim when attacks launching midway through a plan aim at the plan position")
    ap.add_argument("--no-dodge", action="store_true",
                    help="disable dodging and returning to the plan. On by default with --rom: when a dangerous object "
                         "approaches midway through a plan, look ahead whether continuing the plan gets hit; if so, dodge in a direction and length allowed by "
                         "the table in perfect/tss_dodge_profiles.json and return to the plan (perfect/README_dodge.md)")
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
                    help="use a bomb if every direction is predicted to get hit within N frames (default 5; previously 3)")
    ap.add_argument("--no-skip-display", action="store_true",
                    help="in the lookahead (tss_fastsim), do not skip processing that is only for the screen display (skipping is about 2x faster)")
    ap.add_argument("--no-stop-on-hit", action="store_true",
                    help="do not cut off candidate lookahead at the frame 2P's life drops (cutting off is faster; tss_fastsim only)")
    ap.add_argument("--no-boss-check", action="store_true",
                    help="before starting a perfect plan, do not check whether the boss comes into the plan's path (if it does, the plan is not started)")
    ap.add_argument("--no-mid-logic-skip", action="store_true",
                    help="also think on states that arrive in the middle of the game's logic (during slowdown; the behaviour up to 2026-12-04)")
    ap.add_argument("--center-hold", type=int, default=40,
                    help="once the move toward the reaper's turning-circle center is chosen, keep it until reaching the center, at most this many frames (0 turns it off; default 40)")
    ap.add_argument("--no-death-bomb-chosen", action="store_true",
                    help="do not bomb just because a reaper is predicted to reach the player soon on the chosen move")
    ap.add_argument("--no-death-center", action="store_true",
                    help="do not add the move toward the reaper's turning-circle center to the candidates")
    ap.add_argument("--no-death-esc-two", action="store_true",
                    help="when choosing the direction to escape a reaper, do not check whether the player can keep escaping after the move (two-stage lookahead)")
    ap.add_argument("--death-esc-cap", type=int, default=60,
                    help="with a reaper present, treat every move as equal once the frames until it reaches the player are at least this (default 60)")
    ap.add_argument("--nobomb-corner", type=int, default=32,
                    help="with no bombs, prefer positions up to this many dots away from the corners (0 turns it off; default 32)")
    ap.add_argument("--death-lure-in", type=int, default=24,
                    help="with a reaper present, keep the lure / away positions this many dots inside the edges (0 turns it off; default 24)")
    ap.add_argument("--death-bomb-frames", type=int, default=12,
                    help="bomb when a reaper is predicted to reach the player within this many frames whatever the move (0 turns it off; default 12)")
    ap.add_argument("--no-stun-hit", action="store_true",
                    help="in the lookahead, do not count entering knock-back stiffness / stun ($105940 = 5, 6) as a hit (only life loss)")
    ap.add_argument("--no-inv-death", action="store_true",
                    help="do not reflect the invincibility after stun ($10597C) in the reaper arrival prediction")
    ap.add_argument("--no-stun-bomb", action="store_true",
                    help="while stiff/stunned, do not mix in B to prevent a hit after it ends")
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
    script_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, script_dir)          # tss_sim.py / tss_record.py go in the same folder
    global STOP_ON_HIT, SKIP_DISPLAY
    STOP_ON_HIT = not a.no_stop_on_hit
    SKIP_DISPLAY = not a.no_skip_display
    if a.rom:
        global GAME_SIM, EVAL_POOL, VALUE_NET, EVAL_SHM
        GAME_SIM = new_game_sim(a.rom, a.bios, a.sim)
        print(f"[agent] lookahead: {type(GAME_SIM).__module__}.{type(GAME_SIM).__name__}"
              + (f" (skip display: {'on' if GAME_SIM.skip_display else 'off'})" if hasattr(GAME_SIM, "skip_display") else ""),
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
        if a.workers == 1:
            # with one worker process nothing runs in parallel and the handoff only slows it down (measured 2026-12-03: 35 ms for 9 candidates,
            # 29.5 ms without). Treat it the same as none
            print("[agent] --workers 1 is slower than no workers (no parallelism, only overhead); using no workers",
                  file=sys.stderr)
        if a.workers > 1:
            import multiprocessing as mp
            from multiprocessing import shared_memory
            EVAL_SHM = shared_memory.SharedMemory(create=True, size=RAM_SIZE)
            EVAL_POOL = mp.Pool(min(a.workers, len(MOVES)), initializer=_worker_init,
                                initargs=(script_dir, os.path.abspath(a.rom), os.path.abspath(a.bios) if a.bios else None,
                                          value_path, a.sim, EVAL_SHM.name, not a.no_stop_on_hit,
                                          not a.no_skip_display))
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
        print(f"[agent] predictor ready (workers {a.workers})", file=sys.stderr)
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
        PERFECT.FRAME_BUDGET = a.frame_budget if a.frame_budget > 0 else None
        PERFECT.BOSS_CHECK = not a.no_boss_check
        PerfectPlayer.PLAN_LEAD = a.plan_lead
        PERFECT.CONTINUE_MARGIN = not a.no_continue_margin
        PERFECT.CONTINUE_GAP = int(a.continue_gap * 128)
        PERFECT.LURE = not a.no_lure_after_trigger
        PERFECT.LURE_NEXT = not a.lure_fixed
        PERFECT.AIM_DODGE = not a.no_aim_dodge
        PERFECT.AIM_DRY = a.aim_dry
        PERFECT.DEATH_CHECK = not a.no_death_check
        PERFECT.DEATH_RUN = not a.no_death_run
        PERFECT.BUBBLE12 = not a.no_bubble12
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
    Agent.CHASE = not a.no_chase
    Agent.CLEAR = not a.no_clear
    Agent.DEATH_ESCAPE = not a.no_death_escape
    Agent.DEATH_BOMB = a.death_bomb_frames
    Agent.DEATH_LURE_IN = a.death_lure_in * DOT
    Agent.NOBOMB_CORNER = a.nobomb_corner * DOT
    Agent.DEATH_ESC_CAP = a.death_esc_cap
    Agent.DEATH_ESC_TWO = not a.no_death_esc_two
    Agent.DEATH_CENTER = not a.no_death_center
    Agent.CENTER_HOLD = a.center_hold
    Agent.DEATH_BOMB_CHOSEN = not a.no_death_bomb_chosen
    if a.bomb_frames is not None:
        Agent.DANGER_BOMB = a.bomb_frames
    global STUN_MASH, MID_LOGIC_SKIP, HIT_STATES_REAL, STUN_BOMB, INV_DEATH
    INV_DEATH = not a.no_inv_death
    STUN_MASH = not a.no_stun_mash
    HIT_STATES_REAL = not a.no_stun_hit
    STUN_BOMB = not a.no_stun_bomb
    MID_LOGIC_SKIP = not a.no_mid_logic_skip
    Agent.LURE = not a.no_lure
    Agent.DEATH_LOG = a.death_log
    global SEQ_PREDICT
    SEQ_PREDICT = not (a.no_seq or a.perfect_demo or a.perfect_menu or a.practice_1p)
    serve(a.host, a.port, a.log, a.record, a.rotate, a.pipe)


if __name__ == "__main__":
    main()
