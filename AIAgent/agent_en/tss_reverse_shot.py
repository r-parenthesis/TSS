"""
Twinkle Star Sprites  As Tinker & Linker (character 6), destroy reverse attacks that went below the bottom edge of our field with the charge
shot, and send fast extra attacks (REVERSE_SHOT. --no-reverse-shot turns it off. Rewritten 2026-12-26)

An extra attack of Tinker & Linker that appears beyond the top or bottom edge of our field (Y > $A800 / Y < $5000) is the straight type, which
needs half the travel frames (docs/06_tinker_linker.md, chapter 5). When a shot destroys a reverse attack, the extra attack appears where it was
destroyed. So we hit the reverse attack with a level-1 charge shot (one of 8 directions, chosen by the direction input on the frame A is
released; power 5, goes through) after it passes the bottom edge and before it disappears (Y = $3800).

How it works (no look-ahead of the game = no simulator; only sums of positions and movements):
  - Path of a reverse attack (_path): there are 3 kinds of movement, and all of them are formulas. Parabola and vertical drop have a constant
    downward acceleration; diagonal has a constant speed (reflected at the top). A vertical drop holds its target X (+$4A) and its
    acceleration (+$8E) from the start. This gives the time until it crosses the bottom edge and the X there (_exit).
  - Charge: keep A held only when the charge can be ready in time for a reverse attack that crosses the bottom edge (those appearing or on the way
    included) and our hands are free. During a plan (perfect), that is when no shots are left, or when the next shot is at least GAP frames
    away. Outside a plan, it is when there are no zako on our field, when we wait for the chain to take the zako that are left, or when the
    perfect of the formation is already lost (LOOSE). If no reverse attack is left to aim at while charging, go back to normal shooting at once.
  - Release: at level 1, release in a direction in which the charge shot first touches a reverse attack below the bottom edge (Y < BELOW).
    Do not release in a direction that touches it above the edge first (that would send a slow extra attack). Reverse attacks that disappear
    beyond the side of the screen (X >= $E800) before the edge or before the hit are not aimed at, and we do not charge for them.
  - Move: outside a plan, while a reverse attack is about to cross the bottom edge, go to the bottom row (goal_for). From there, sideways and
    downward diagonal shots also reach below the edge.
  - Discard: just before level 2 (it lowers the gauge maximum), before the next shot of the plan, or when no reverse attack is left to aim at.
    During a plan or while waiting for a chain, in a direction without zako (downward first); otherwise straight up (at zako and normal attacks).
  - To keep the perfect: during a plan and while waiting for a chain, do not release in a direction that would hit zako moving on at their
    current speed, and do not press A if the normal shot it fires would hit zako (_blocked. A rough estimate).
  - Priority: do not charge while these are acting: our own orb, the charges for formation 12 and others (ChargeEX), the charge for our boss's
    attack (BossCharge), the orb charge (OrbCharge), and the moves for a boss attack (BossLure). When one of them releases at level 1 or more,
    also choose a direction that hits a reverse attack below the edge, else one without zako (AIM_OTHERS).
  - The look-aheads of the plan get a state with the gauge set to 0 (releasing A then fires no charge shot, so they give the same result as
    without charging).

Usage: tss_p2_agent.py uses it by default (only when our character is Tinker & Linker. --no-reverse-shot turns it off).
Log: "[reverse-shot] ...". At the end of the match: "[agent] reverse shot: {...}".
"""
import math
import time

import tss_perfect as P

CHAR = 6
MY_CHAR = 0xD007
GAUGE, GAUGE_MAX = 0xD088, 0xD08A
Q2_WR, Q2_BUF = 0xDAF1, 0xDB00                    # queue of the attacks 2P sends
Q1_RD, Q1_WR, Q1_BUF = 0xCAF0, 0xCAF1, 0xCB00     # queue of the attacks 1P sends
FIRE = 16
LEVEL1 = 0x1000
RATE, STEP_RATE = 0x48, 0x40
KIND_REVERSE = 11
BOTTOM, GONE = 0x5000, 0x3800                     # bottom edge of our field / height where attacks disappear
RIGHT_GONE = 0xE800                               # X right of the screen where attacks disappear
CENTER = 0x9000                                   # border between 1P and 2P
LEFT, RIGHT = 0x9800, 0xD000                      # left and right ends of the area our ship can move in
REFLECT = 0xAC00                                  # height where diagonal attacks are reflected
DROP_Y = 0xA280                                   # height where vertical-drop attacks start to fall (roughly)
# direction input -> (movement per frame X, Y, half of the box X, Y). docs/06_tinker_linker.md, chapter 4
SHOTS = {1: (0, 0x300, 0x400, 0x800), 2: (0, -0x300, 0x400, 0x800), 4: (-0x300, 0, 0x800, 0x400), 8: (0x300, 0, 0x800, 0x400),
         5: (-543, 543, 0x600, 0x600), 9: (543, 543, 0x600, 0x600), 6: (-543, -543, 0x600, 0x600), 10: (543, -543, 0x600, 0x600)}
AIM_DIRS = (2, 6, 10, 4, 8)                       # directions to aim in (those that reach below the bottom edge)
DUMP_DIRS = (2, 6, 10, 4, 8, 5, 9, 1)             # order of the directions to discard in (downward is less likely to hit zako)
NAMES = {1: "up", 2: "down", 4: "left", 8: "right", 5: "up-left", 9: "up-right", 6: "down-left", 10: "down-right"}
REV_BOX = (0x200, 0x200, 0x280, 0x300, 0x380)     # level -> half of the box of a reverse attack
NORMAL_SHOT = (0, 0x2F0, 0x400, 0x400)


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


def _s16(ram, a):
    v = (ram[a] << 8) | ram[a + 1]
    return v - 0x10000 if v & 0x8000 else v


class ReverseShot:
    BELOW = BOTTOM - 0x40     # the reverse attack must be below this when the charge shot first touches it
    MARGIN = 0x80             # margin for the overlap of the boxes
    LOOK = 34                 # frames of the charge shot's path we look at
    GUARD = 0x1F80            # just before level 2 ($2000). Release by then
    DUMP_LEAD = 12            # look for a direction to discard in from this many frames before GUARD or the plan's next shot
    GAP = 64                  # charge between shots of a plan if the next one is this far away (0: never)
    SHOT_MARGIN = 3           # release this many frames before a shot of the plan
    TIMED_LEAD = 45           # plans timed by the hit: the shot is fired later than this many frames before the hit
    ZAKO_BOX = 0x500          # half of the box of a zako (with a margin)
    ZAKO_LOOK = 24            # frames in which we check for contact with zako
    COOLDOWN = 3
    AIM_OTHERS = True
    EARLY = 4                 # the charge is in time if it is ready up to this many frames after the crossing
    LOOSE = True              # outside a plan, with zako on our field: charge if a reverse attack crosses the bottom edge
    LOOSE_KEEP = 20           # within LOOSE_KEEP frames after level 1
    MOVE = 50                 # with free hands and a reverse attack that crosses within this many frames, move to where we can hit it (0: do not move)
    MOVE_Y = 0x5100           # height of that place (the bottom row: even a sideways shot reaches reverse attacks below the edge)
    MOVE_GAP = 0x900          # sideways distance to keep from the X where the reverse attack comes down
    LOOSE_NEW = True          # likewise, charge if a reverse attack is appearing (not moving yet); once it moves it is often too late
    GRACE = 10                # after zako appear, wait this many frames for a plan to start (do not discard meanwhile)

    def __init__(self, log=print):
        self.log = log
        self.want = None              # A in this frame: None (leave it) / "hold" / "release"
        self.dir = None               # direction to press on the release frame
        self.holding = False
        self.last_fire = False
        self.owed = False             # a shot of the plan that could not be fired because A was held: fire it in the next frame
        self.now, self.cool = 0, 0
        self.saved_ram = None
        self.ctx = None               # (is a plan running or are we waiting for a chain) in this frame. None in frames we do not use
        self.vel = {}                 # slot of a reverse attack -> (time, vertical movement, vertical acceleration)
        self.zako_at = None           # time zako appeared on our field (None if there are none)
        self.wr = None
        self.paths = []               # (path, frames until it crosses the bottom edge and the X there)
        self.below = set()            # slots of reverse attacks that crossed the bottom edge (for the counts)
        self.stats = {"reverses": 0, "below": 0, "below_ready": 0, "aimed": 0, "targets": 0, "fast": 0, "slow": 0, "charged": 0, "dumped": 0, "aim_others": 0,
                      "delayed_shots": 0, "press_ng": 0, "move_frames": 0, "hold_frames": 0, "ready_frames": 0, "frames": 0, "ms_sum": 0.0, "ms_max": 0.0}

    # --- reading the state -------------------------------------------------------------------------------------------
    @staticmethod
    def _field(ram, kinds, base=P.P2F):
        return [o for o in range(base, base + 30 * 0x100, 0x100) if ram[o + 0x28] and ram[o + 0x7B] in kinds]

    @staticmethod
    def _queued(ram):
        """Number of reverse attacks in the queue of attacks the opponent sends"""
        n, rd, wr = 0, ram[Q1_RD] & 31, ram[Q1_WR] & 31
        while rd != wr:
            n += ram[Q1_BUF + 8 * rd + 6] == 2
            rd = (rd + 1) & 31
        return n

    def _path(self, ram, o):
        """Path of a reverse attack: (frames until it starts, X, Y, horizontal movement, vertical movement, vertical acceleration, half box). None if not known yet.
        k frames after the start it is at (X + horizontal k, Y + vertical k + acceleration k (k + 1) / 2)"""
        x, y, vx, vy = _u16(ram, o + 2), _u16(ram, o), _s16(ram, o + 0x68), _s16(ram, o + 0x6A)
        t, v0, a = self.vel.get(o, (None, 0, 0))
        if t != self.now:
            a = (vy - v0) // (self.now - t) if t is not None and 0 < self.now - t <= 3 else a
            self.vel[o] = (self.now, vy, a)
        if not (vx or vy):
            return None                                       # appearing
        b = REV_BOX[min(ram[o + 0x7A], 4)]
        kind = ram[o + 0xA1]
        if kind == 1:                                         # diagonal: constant speed, reflected at the top
            if vy > 0:
                k = max(0, (REFLECT - y) // vy)
                return k, x + vx * k, REFLECT, vx, -vy, 0, b
            return 0, x, y, vx, vy, 0, b
        if kind == 2 and ram[o + 0x40] < 3:                   # vertical drop: moves sideways to its target X, then falls
            gx, g = _u16(ram, o + 0x4A), abs(_s16(ram, o + 0x8E))
            if not g:
                return None
            k = abs(gx - x) // abs(vx) if vx else 0
            return k, gx, min(y, DROP_Y) if ram[o + 0x40] == 2 else DROP_Y, 0, -2 * g, -g, b
        if a > 0:
            a = 0
        return 0, x, y, vx, vy, a, b

    @staticmethod
    def _exit(p):
        """From a path: frames until it crosses the bottom edge of our field, and the X there. None if it does not cross, disappears beyond the
        side of the screen before that, or is still on the opponent's side and cannot be destroyed (we do not aim at it or charge for it)"""
        k0, x, y, vx, vy, a, b = p
        h = y - BOTTOM
        if h <= 0:
            return (k0, x) if x < RIGHT_GONE else None
        if a:
            q = vy + a / 2
            k = (-q - math.sqrt(q * q - 2 * a * h)) / a       # y + q k + a k^2 / 2 = bottom edge (a < 0)
        elif vy < 0:
            k = -h / vy
        else:
            return None
        k = int(k) + 1
        gx = x + vx * k
        left = LEFT if vx == 0 else CENTER + 0x800 + 4 * (b - 0x180)      # cannot be destroyed left of this (a vertical drop can be, once it falls)
        return (k0 + k, gx) if left <= gx < RIGHT_GONE else None

    def _hits_below(self, mx, my, d, p):
        """If we release now in direction d: does the charge shot first touch this reverse attack below the bottom edge?"""
        k0, x, y, vx, vy, a, b = p
        sx, sy, hx, hy = SHOTS[d]
        hx += b - self.MARGIN
        hy += b - self.MARGIN
        for k in range(1, self.LOOK):
            j = k - k0
            if j < 0:
                continue
            ry = y + vy * j + a * j * (j + 1) // 2
            rx = x + vx * j
            if ry + vy + a * (j + 1) <= GONE or rx + vx >= RIGHT_GONE:      # disappears off the screen before the hit
                return False
            if abs(my + sy * k - ry) < hy and abs(mx + sx * k - rx) < hx:
                return ry < self.BELOW
        return False

    def _aim(self, ram, paths, protect):
        """(number of reverse attacks we can destroy below the bottom edge, direction), or (0, None)"""
        mx, my = _u16(ram, 0x5902), _u16(ram, 0x5900)
        near = [p for p, e in paths if e is not None and e[0] < self.LOOK - 4]
        best = (0, None)
        if near:
            for d in AIM_DIRS:
                n = sum(self._hits_below(mx, my, d, p) for p in near)
                if n > best[0] and not (protect and self._blocked(ram, mx, my, SHOTS[d])):
                    best = (n, d)
        return best

    def goal_for(self, st, goal):
        """Target place (X, Y, "reverse") for normal play, or None. goal: the target set by other parts (it comes first unless it is a waiting place)"""
        ram = st.ram
        if not self.MOVE or self.want != "hold" or ram is None or goal is not None and goal[2] != "wait":
            return None
        left1 = (LEVEL1 - _u16(ram, GAUGE)) // RATE
        es = [e for _p, e in self.paths if e is not None and left1 - 4 <= e[0] <= self.MOVE]
        if not es:
            return None
        gx, x = min(es)[1], _u16(ram, 0x5902)
        if abs(x - gx) < self.MOVE_GAP:
            c = [c for c in (gx - self.MOVE_GAP, gx + self.MOVE_GAP) if LEFT <= c <= RIGHT]
            if c:
                x = min(c, key=lambda v: abs(v - x))
        self.stats["move_frames"] += 1
        return (x, self.MOVE_Y, "reverse")

    def _blocked(self, ram, mx, my, shot):
        """Do zako, moving on at their current speed, come into the path of the shot? (rough estimate)"""
        sx, sy, hx, hy = shot
        hx += self.ZAKO_BOX
        hy += self.ZAKO_BOX
        for o in self._field(ram, (1, 2, 3)):
            dx, dy = _u16(ram, o + 2) - mx, _u16(ram, o) - my
            vx, vy = _s16(ram, o + 0x68) - sx, _s16(ram, o + 0x6A) - sy
            for k in range(1, self.ZAKO_LOOK, 2):
                if abs(dx + vx * k) < hx and abs(dy + vy * k) < hy:
                    return True
        return False

    def _clear_dir(self, ram, first=None):
        """A direction without zako (or None)"""
        mx, my = _u16(ram, 0x5902), _u16(ram, 0x5900)
        for d in ((first,) if first in SHOTS else ()) + DUMP_DIRS:
            if not self._blocked(ram, mx, my, SHOTS[d]):
                return d
        return None

    def _plan(self, perfect):
        """For the running plan: (is it known, frames until its next shot or None if there are no more)"""
        ctl = perfect.active[2]
        for c in (getattr(perfect, "lure", None), getattr(perfect, "oneshot", None)):
            if c is not None and not getattr(c, "done", False):
                return False, 0
        if perfect.plan_fire_done():
            return True, None
        from tss_perfect_play import plan_shots
        t = getattr(ctl, "frame", None)
        sh = plan_shots(ctl, t) if t is not None else []
        if not sh:
            return False, 0
        return True, min(f for _i, f in sh) - t - (self.TIMED_LEAD if isinstance(ctl, P.TimedController) else 0)

    # --- every frame: called after the other charges and before the plan (PerfectPlayer.step) ---------------------------------------
    def update(self, st, agent, perfect=None, others=False):
        """others: is another charge part using A, or going to use it?"""
        t0 = time.perf_counter()
        self.want = self.dir = self.ctx = None
        ram = st.ram
        if ram is None or ram[MY_CHAR] != CHAR:
            self.holding = False
            return
        self._update(st, ram, agent, perfect, others)
        ms = (time.perf_counter() - t0) * 1e3
        self.stats["frames"] += 1
        self.stats["ms_sum"] += ms
        self.stats["ms_max"] = max(self.stats["ms_max"], ms)

    def _update(self, st, ram, agent, perfect, others):
        now = self.now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        self._count(ram)
        revs = self._field(ram, (KIND_REVERSE,))
        for o in [o for o in self.vel if o not in revs]:
            del self.vel[o]
            self.below.discard(o)
            self.stats["reverses"] += 1
        for o in revs:
            if o not in self.below and _u16(ram, o) < BOTTOM:
                self.below.add(o)
                self.stats["below"] += 1
                self.stats["below_ready"] += self.holding and _u16(ram, GAUGE) >= LEVEL1
        paths = []
        for o in revs:
            p = self._path(ram, o)
            if p is not None:
                paths.append((p, self._exit(p)))
        self.paths = paths
        if not (ram[0x5928] and ram[0x2528] and ram[0x597A] == 1) or ram[0x5940] in (5, 6):
            self.holding = False
            return
        plan = bool(perfect is not None and getattr(perfect, "active", None))
        zako = bool(self._field(ram, (1, 2, 3)))
        self.zako_at = None if not zako else now if self.zako_at is None else self.zako_at
        # we may also charge while waiting, without shooting, for the chain to take the zako that are left (Agent.clear_goal)
        quiet = bool(not plan and zako and getattr(agent, "clear_hold", False))
        protect = plan or quiet
        self.ctx = (protect,)
        if others:
            self.holding = False                  # hand over the current charge as it is
            return
        gauge, gmax = _u16(ram, GAUGE), _u16(ram, GAUGE_MAX)
        known, left = self._plan(perfect) if plan else (True, None)
        boss = getattr(agent, "boss_mode", False)
        left1 = max(0, -(-(LEVEL1 - (gauge if self.holding else 0)) // RATE))       # frames until level 1
        # is there a reverse attack that crosses the bottom edge after we are charged? (those appearing or on the way count: there is time to charge)
        keep = 200 if gmax < 2 * LEVEL1 else (self.GUARD - max(gauge, LEVEL1)) // STEP_RATE
        due = [e[0] - left1 for _p, e in paths if e is not None and -self.EARLY <= e[0] - left1 <= keep]
        coming = bool(due) or len(paths) < len(revs) or self._queued(ram) > 0
        loose = bool(self.LOOSE and not plan and zako and not quiet
                     and (due and min(due) <= self.LOOSE_KEEP or self.LOOSE_NEW and len(paths) < len(revs)))
        # --- while holding ---
        if self.holding:
            limit, why = 999, "level 2 is near"
            if gmax >= 2 * LEVEL1 and gauge >= LEVEL1:
                limit = (self.GUARD - gauge) // STEP_RATE
            if not known:
                limit, why = 0, "the plan's shots are not known"
            elif left is not None and left - self.SHOT_MARGIN < limit:
                limit, why = left - self.SHOT_MARGIN, "the plan shoots next"
            if boss:
                limit, why = 0, "shooting the opponent's boss"
            elif not plan and zako and not loose and not quiet and now - self.zako_at > self.GRACE:
                limit, why = 0, "zako are on our field"
            if gauge < LEVEL1:
                if not coming or limit <= 0 or limit < left1 + self.DUMP_LEAD:
                    self._press(agent, plan, "release")            # before level 1 nothing is fired
                    self.holding = False
                else:
                    self._hold(agent, plan)
                return
            self.stats["ready_frames"] += 1
            n, d = self._aim(ram, paths, protect)
            if n:
                self.stats["aimed"] += 1
                self.stats["targets"] += n
                self._fire(st, agent, plan, d, f"{n} reverse attack(s) below the bottom edge")
                return
            if not coming and not plan:
                limit, why = min(limit, 0), "no reverse attack to wait for"
            if limit <= self.DUMP_LEAD:
                d = self._clear_dir(ram) if protect else 1       # outside a plan, shoot at the zako and normal attacks above
                if d is not None or limit <= 0:
                    self.stats["dumped"] += 1
                    self._fire(st, agent, plan, d or 2, why + ("" if d else ", zako are in every direction"))
                    return
            self._hold(agent, plan)
            return
        # --- start to charge? ---
        if now < self.cool or gmax < LEVEL1 or boss or not known or left is not None and (not self.GAP or left < self.GAP):
            return
        if not coming or not plan and zako and not loose and not quiet:
            return                                # without a reverse attack to aim at, shoot as usual
        if protect and not self.last_fire and self._blocked(ram, _u16(ram, 0x5902), _u16(ram, 0x5900), NORMAL_SHOT):
            self.stats["press_ng"] += 1
            return
        self.stats["charged"] += 1
        self.holding = True
        self._hold(agent, plan)

    def _count(self, ram):
        """Count the extra attacks sent by shooting reverse attacks (stage-3 entries: destroyed below the bottom edge / elsewhere)"""
        wr = ram[Q2_WR] & 31
        while self.wr is not None and self.wr != wr:
            e = Q2_BUF + 8 * self.wr
            if ram[e + 6] == 3:
                self.stats["fast" if _u16(ram, e + 2) < BOTTOM or _u16(ram, e + 2) > 0xA800 else "slow"] += 1
            self.wr = (self.wr + 1) & 31
        self.wr = wr

    def _press(self, agent, plan, w):
        self.want = w
        if not plan:
            agent.charge_fire = w

    def _hold(self, agent, plan):
        self.stats["hold_frames"] += 1
        self._press(agent, plan, "hold")

    def _fire(self, st, agent, plan, d, why):
        self.dir = d
        self.log(f"[reverse-shot] f{st.frame}: release {NAMES[d]} (gauge {_u16(st.ram, GAUGE):#06x}): {why}")
        self.holding = False
        self.cool = self.now + self.COOLDOWN
        self._press(agent, plan, "release")

    # --- the state given to the plan -----------------------------------------------------------------------------------
    def begin_plan(self, st):
        """Before PerfectPlayer.step: while charging, give it a state with the gauge set to 0"""
        self.saved_ram = None
        if self.want is not None and st.ram is not None and _u16(st.ram, GAUGE):
            self.saved_ram = st.ram
            r = bytearray(st.ram)
            r[GAUGE] = r[GAUGE + 1] = 0
            st.ram = bytes(r)

    def end_plan(self, st):
        if self.saved_ram is not None:
            st.ram, self.saved_ram = self.saved_ram, None

    # --- the input we send ---------------------------------------------------------------------------------------------
    def filter(self, st, bits, plan_mode):
        """Decide the input to send (called after the filter of the other charges)"""
        ram = st.ram
        if ram is None or ram[MY_CHAR] != CHAR:
            self.last_fire = bool(bits & FIRE)
            return bits
        gauge = _u16(ram, GAUGE)
        if self.want == "hold":
            if plan_mode and bits & FIRE:
                self.stats["delayed_shots"] += 1      # the plan shoots: release first, fire in the next frame
                self.owed, self.holding = True, False
                self.cool = self.now + self.COOLDOWN
                bits = bits & ~FIRE if gauge < LEVEL1 else bits & 0xE0 | (self._clear_dir(ram) or 2)
            else:
                bits |= FIRE
        elif self.want == "release":
            bits = (bits & ~FIRE & 0xF0) | self.dir if self.dir is not None else bits & ~FIRE
        elif self.owed:
            self.owed = False
            if plan_mode:
                bits |= FIRE
        elif self.AIM_OTHERS and self.last_fire and not bits & FIRE and gauge >= LEVEL1 and self.ctx is not None:
            # another part releases: a direction that hits a reverse attack below the edge, else one without zako
            n, d = self._aim(ram, self.paths, self.ctx[0])
            if d is None and self.ctx[0]:
                d = self._clear_dir(ram, bits & 15)
            if d is not None and d != bits & 15:
                self.stats["aim_others"] += 1
                self.log(f"[reverse-shot] f{st.frame}: aim the charge shot released by another part {NAMES[d]} (gauge {gauge:#06x})"
                         + (f": {n} reverse attack(s) below the bottom edge" if n else ""))
                bits = (bits & 0xF0) | d
        self.last_fire = bool(bits & FIRE)
        return bits

    def quit(self, st, frames):
        """Charging was stopped to dodge while shooting (Agent.CHARGE_QUIT): do not start charging for frames frames"""
        self.interrupted()
        self.cool = max(self.cool, self.now + frames)

    def interrupted(self):
        """Another part (BossLure) decided the input of this frame"""
        self.want = self.dir = self.ctx = None
        self.holding = self.owed = False

    def summary(self):
        s = dict(self.stats)
        s["ms_sum"], s["ms_max"] = round(s["ms_sum"], 1), round(s["ms_max"], 2)
        return s
