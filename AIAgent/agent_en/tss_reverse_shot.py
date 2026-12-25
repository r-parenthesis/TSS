"""
Twinkle Star Sprites  As Tinker & Linker (character 6), destroy returned reverse attacks with the charge shot and send extra attacks
(REVERSE_SHOT. --no-reverse-shot turns it off. 2026-12-25)

The charge shot of Tinker & Linker (level 1) goes in one of 8 directions, chosen by the direction input on the frame A is released (straight up
without a direction; docs/06_tinker_linker.md, chapter 4). It has power 5 and goes through, so it destroys a reverse attack of any level in one
hit and turns it into an extra attack. If it goes where no zako are, the perfect is not broken. Level 1 does not lower the gauge maximum.

How it works:
  - Charge: keep A held while our hands are free. During a plan (perfect), that is when no shots are left, or when the next shot is at least GAP
    frames away. Outside a plan, it is when there are no zako on our field, when we wait for the chain to take the zako that are left (QUIET), or
    when the perfect of the formation is already lost and the look-ahead finds a reverse attack that can be destroyed about when level 1 is
    reached (LOOSE). Pressing A fires a normal shot, so during a plan we first check with a look-ahead that this does not break the perfect. If
    the gauge maximum is level 2 or more, charge only when reverse attacks are likely (our normal attacks are on the opponent's field, or some
    are already coming back).
  - Release: at level 1, if reverse attacks are on our field or on the way, look TRACK frames ahead with A held, and compute for every release
    time and each of the 8 directions whether the box of the charge shot meets the boxes of the reverse attacks. If no later release destroys
    more, look ahead with a release now (during a plan, with the rest of the plan until the formation is over). Release in that direction only if
    more extra attacks are sent than without the release, the perfect is kept, we are not hit, and no boss attack is lost.
    While the plan still has shots to fire, also check that the same zako are left when the charge shot is gone (MID).
  - Discard: just before level 2 (it lowers the gauge maximum) or before the next shot of the plan, release in a direction that keeps the perfect.
    Prefer a direction that destroys a normal attack (it goes back to the opponent as a reverse attack).
  - Priority: do not charge while these are acting: our own orb, the charges for formation 12 and others (ChargeEX), the charge for our boss's
    attack (BossCharge), the orb charge (OrbCharge), and the moves for a boss attack (BossLure). When one of them releases at level 1 or more,
    also choose a direction that keeps the perfect, if possible one that destroys reverse attacks (AIM_OTHERS).
  - The look-aheads of the plan get a state with the gauge set to 0 (releasing A then fires no charge shot, so they give the same result as
    without charging).

Usage: tss_p2_agent.py uses it by default (only when our character is Tinker & Linker. --no-reverse-shot turns it off).
Log: "[reverse-shot] ...". At the end of the match: "[agent] reverse shot: {...}".
"""
import struct
import time

import tss_perfect as P
from tss_dodge import clone_controller

S2 = 0xD000
CHAR = 6
MY_CHAR, LIFE = 0xD007, 0xD014
GAUGE, GAUGE_MAX = 0xD088, 0xD08A
FEVER = 0xD252
MY_BOSS = 0xDC00
CHAIN = 0xD8F1
Q2_WR, Q2_BUF = 0xDAF1, 0xDB00                    # queue of the attacks 2P sends
Q1_RD, Q1_WR, Q1_BUF = 0xCAF0, 0xCAF1, 0xCB00     # queue of the attacks 1P sends
FIRE = 16
LEVEL1 = 0x1000
RATE, STEP_RATE = 0x48, 0x40
KIND_NORMAL, KIND_REVERSE, KIND_BOSS = 10, 11, 20
# direction input -> (movement per frame X, Y, half of the box X, Y). docs/06_tinker_linker.md, chapter 4
SHOTS = {0: (0, 0x300, 0x400, 0x800), 1: (0, 0x300, 0x400, 0x800), 2: (0, -0x300, 0x400, 0x800),
         4: (-0x300, 0, 0x800, 0x400), 8: (0x300, 0, 0x800, 0x400), 5: (-543, 543, 0x600, 0x600), 9: (543, 543, 0x600, 0x600),
         6: (-543, -543, 0x600, 0x600), 10: (543, -543, 0x600, 0x600)}
DIRS = (2, 6, 10, 4, 8, 5, 9, 1)                  # with equal results the first one is used (downward is less likely to hit zako)
NAMES = {0: "up", 1: "up", 2: "down", 4: "left", 8: "right", 5: "up-left", 9: "up-right", 6: "down-left", 10: "down-right"}


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


class _Stop(Exception):
    pass


class ReverseShot:
    GUARD = 0x1F80            # just before level 2 ($2000). Release by then
    DUMP_REV = 10             # while reverse attacks are coming, wait until this many frames before the limit
    DUMP_LEAD = 24            # look for a direction to discard from this many frames before GUARD or the plan's next shot
    GAP = 64                  # charge between shots of a plan if the next one is this far away (0: never)
    SHOT_MARGIN = 3           # release this many frames before a shot of the plan
    TIMED_LEAD = 45           # plans timed by the hit: the shot is fired later than this many frames before the hit
    TRACK = 46                # length of the look-ahead with A held (frames)
    WAIT_MAX = 18             # candidate release times: up to this many frames from now
    TRACK_EVERY = 2
    VERIFY = 2                # directions checked per frame (at most)
    MID = 52                  # while the plan has shots left: when the charge shot is gone (frames after the release), the zako must be the
                              # same as without it (if the charge shot detonates, the plan is stopped even if all zako would fall)
    PLAN_H = 300              # check during a plan: until the formation is over, at most this many frames
    TAIL = 75                 # after that, look at least up to this frame (does it hit zako of the next formation?)
    FREE_H = 75               # length of the check outside a plan (frames)
    RETRY = 3                 # a direction that failed is not tried again for this many frames
    BUDGET = 0.008            # if this much time has passed in this frame, do the next check in the next frame (seconds)
    PRESS_EVERY = 4           # interval of the look-ahead before pressing A
    RELEASE_FRAMES = 1
    COOLDOWN = 3
    AIM_OTHERS = True
    LOOSE = True              # outside a plan, with zako of a formation whose perfect is lost: charge if the look-ahead finds a reverse attack
                              # that can be destroyed about when level 1 is reached (always charging when one comes lowered the total attacks)
    LOOSE_EVERY = 4
    QUIET = True              # also charge while waiting for the chain to take the zako that are left
    LOOSE_KEEP = 24           # in that look-ahead: destroyed within this many frames after level 1
    GRACE = 10                # after zako appear, wait this many frames for a plan to start (do not release meanwhile)

    def __init__(self, sim, log=print):
        self.sim, self.log = sim, log
        self.want = None              # A in this frame: None (leave it) / "hold" / "release"
        self.dir = None               # direction to press on the release frame
        self.holding = False
        self.last_fire = False
        self.owed = False             # a shot of the plan that could not be fired because A was held: fire it in the next frame
        self.now, self.cool = 0, 0
        self.t0 = 0.0
        self.rejected = {}            # direction -> time it was tried
        self.last_track = self.last_press = -99
        self.track = None
        self.base = None
        self.saved_ram = None
        self.ctx = None
        self.watch = None
        self.stuck = (None, False)
        self.note, self.blind, self.tried = "", False, None
        self.worth = (-99, False)
        self.zako_at = None           # time zako appeared on our field (None if there are none)
        self.why = None               # why we are not charged in this frame (for the summary)
        self.not_ready = {}           # reason -> frames we could not shoot while a reverse attack was on our field
        self.own_ms = 0.0
        self.seen = {}                # slot of a reverse attack on our field -> [frames at level 1, frames in which a charge shot would meet it]
        self.stats = {"reverses": 0, "rev_ready": 0, "rev_crossed": 0,
                      "charged": 0, "aimed": 0, "predicted": 0, "sent": 0, "dumped": 0, "dumped_blind": 0, "aim_others": 0,
                      "delayed_shots": 0, "press_ng": 0, "rejected": 0, "hold_frames": 0, "ready_frames": 0, "sims": 0, "ms_max": 0}

    # --- look at the state -------------------------------------------------------------------------------------------
    @staticmethod
    def _field(ram, kinds, base=P.P2F):
        return [o for o in range(base, base + 30 * 0x100, 0x100) if ram[o + 0x28] and ram[o + 0x7B] in kinds]

    @classmethod
    def reverses(cls, ram):
        """number of reverse attacks on our field + those in the opponent's queue"""
        n = len(cls._field(ram, (KIND_REVERSE,)))
        rd, wr = ram[Q1_RD] & 31, ram[Q1_WR] & 31
        while rd != wr:
            n += ram[Q1_BUF + 8 * rd + 6] == 2
            rd = (rd + 1) & 31
        return n

    def _plan(self, perfect):
        """(controller, frames until the next shot, None if no shots are left) of the running plan. (None, 0) if unknown"""
        act = perfect.active
        ctl = act[2]
        for c in (getattr(perfect, "lure", None), getattr(perfect, "oneshot", None)):
            if c is not None and not getattr(c, "done", False):
                return None, 0
        if perfect.plan_fire_done():
            return ctl, None
        from tss_perfect_play import plan_shots
        t = getattr(ctl, "frame", None)
        sh = plan_shots(ctl, t) if t is not None else []
        if not sh:
            return None, 0
        return ctl, min(f for _i, f in sh) - t - (self.TIMED_LEAD if isinstance(ctl, P.TimedController) else 0)

    # --- every frame: called after the other charges and before the plan (PerfectPlayer.step) ---------------------------------------
    def update(self, st, agent, perfect=None, others=False, lure=None):
        """others: another charge uses A or is about to. lure: BossLure (to see if a boss attack is expected)"""
        self.why = "off"
        self._update(st, agent, perfect, others, lure)
        if self.seen and self.why:
            self.not_ready[self.why] = self.not_ready.get(self.why, 0) + 1
        self.own_ms = (time.perf_counter() - self.t0) * 1e3

    def _update(self, st, agent, perfect, others, lure):
        self.want = self.dir = self.ctx = None
        ram = st.ram
        self.t0 = time.perf_counter()
        if ram is None or st.regs is None or ram[MY_CHAR] != CHAR:
            self.holding = False
            return
        now = self.now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        self._watch(st, now)
        self._count(ram)
        if not (ram[0x5928] and ram[0x2528] and ram[0x597A] == 1) or ram[0x5940] in (5, 6):
            self.holding = False
            return
        plan = perfect is not None and getattr(perfect, "active", None)
        self.ctx = (st, agent, perfect, plan)
        if others:
            self.holding = False                  # hand over the current charge as it is
            self.why = "another charge"
            return
        gauge, gmax = _u16(ram, GAUGE), _u16(ram, GAUGE_MAX)
        zako = bool(self._field(ram, (1, 2, 3)))
        self.zako_at = None if not zako else now if self.zako_at is None else self.zako_at
        rev = self.reverses(ram)
        ctl, left = self._plan(perfect) if plan else (None, None)
        expect = rev > 0 or bool(self._field(ram, (KIND_NORMAL,), 0))
        loose = bool(not plan and zako and rev and self.LOOSE and not self._at_stake(ram)
                     and self._worth(st, gauge if self.holding else 0))
        # also free while waiting without shooting for the chain to take the zako that are left (Agent.clear_goal)
        quiet = bool(not plan and zako and self.QUIET and getattr(agent, "clear_hold", False))
        if self.holding and gauge >= LEVEL1:
            self.stats["ready_frames"] += 1
        # --- while holding ---
        if self.holding:
            limit = 999
            if gmax >= 2 * LEVEL1:
                limit = (self.GUARD - gauge) // STEP_RATE if gauge >= LEVEL1 else 999
            why = "level 2 is near"
            if plan and ctl is None:
                limit, why = 0, "the plan's shots are not known"
            elif plan and left is not None and left - self.SHOT_MARGIN < limit:
                limit, why = left - self.SHOT_MARGIN, "the plan shoots next"
            if not plan and zako and not loose and not quiet and now - self.zako_at > self.GRACE:
                limit, why = 0, "zako are on our field"
            if getattr(agent, "boss_mode", False):
                limit, why = 0, "shooting the opponent's boss"
            self.why = "charging" if gauge < LEVEL1 else None
            if gauge < LEVEL1:
                left1 = -(-(LEVEL1 - gauge) // RATE)
                # while the plan has shots left, go on only if reverse attacks are likely and there is time left after level 1
                if limit <= 0 or limit < 999 and limit < left1 + self.DUMP_LEAD or left is not None and left1 <= 2 and not expect:
                    self._press(agent, plan, "release")            # before level 1 nothing is fired
                    self.holding = False
                    return
                self._hold(agent, plan)
                return
            if rev and not self._leave_to_lure(lure) and self._try_aim(st, plan, limit):
                self._fire(st, agent, plan, "aimed", gauge)
                return
            if limit <= (self.DUMP_LEAD if not rev else self.DUMP_REV):
                d = self._dump_dir(st, plan) if plan or self._at_stake(ram) else 1    # if the perfect is lost, shoot the zako
                if d is None and (limit > 0 or why == "zako are on our field" and now - self.zako_at <= self.GRACE + self.DUMP_LEAD):
                    self._hold(agent, plan)
                    return
                self.blind = d is None                      # the perfect would break, but we must release: the direction least likely to hit zako
                self.dir = d or self.tried or 2
                self.stats["dumped_blind"] += self.blind
                self._fire(st, agent, plan, why, gauge)
                return
            self._hold(agent, plan)
            return
        # --- start charging? ---
        self.why = "just released" if now < self.cool else "opponent's boss"
        if now < self.cool or gmax < LEVEL1 or getattr(agent, "boss_mode", False):
            return
        if plan:
            if ctl is None or left is not None and (not self.GAP or left < self.GAP):
                self.why = "plan unknown" if ctl is None else "plan shots"
                return
        elif zako and not loose and not quiet:
            self.why = "zako, no plan"
            return
        if gmax >= 2 * LEVEL1 and not expect:
            return
        self.why = "press"
        if not self.last_fire and (plan or quiet):
            if now - self.last_press < self.PRESS_EVERY:
                return
            self.last_press = now
            if not self._press_ok(st):
                self.stats["press_ng"] += 1
                return
        self.why = "charging"
        self.stats["charged"] += 1
        self.holding = True
        self._hold(agent, plan)

    def _count(self, ram):
        """count for each reverse attack whether we were charged (for the summary)"""
        cur = {o for o in self._field(ram, (KIND_REVERSE,)) if ram[o + 0x95]}
        for o in [o for o in self.seen if o not in cur]:
            a, b = self.seen.pop(o)
            self.stats["reverses"] += 1
            self.stats["rev_ready"] += a > 0
            self.stats["rev_crossed"] += b > 0
        ready = self.holding and _u16(ram, GAUGE) >= LEVEL1
        for o in cur:
            self.seen.setdefault(o, [0, 0])[0] += ready

    def _leave_to_lure(self, lure):
        """is a boss attack expected if we just continue the plan (look-ahead of BossLure)?"""
        b = getattr(lure, "base", None) if lure is not None else None
        return bool(b and b[1] and 0 <= self.now - b[0] < 20 and getattr(lure, "opp", False))

    def _press(self, agent, plan, w):
        self.want = w
        if not plan:
            agent.charge_fire = w

    def _hold(self, agent, plan):
        self.stats["hold_frames"] += 1
        self._press(agent, plan, "hold")

    def _fire(self, st, agent, plan, why, gauge):
        n = self.pred if why == "aimed" else 0
        blind = self.blind
        self.blind = False
        self.stats["aimed" if why == "aimed" else "dumped"] += 1
        self.stats["predicted"] += n
        self.log(f"[reverse-shot] f{st.frame}: release {NAMES[self.dir]} (gauge {gauge:#06x}): "
                 + (f"{n} more extra attack(s) predicted" if why == "aimed" else why) + (self.note if blind is False else ", no harmless direction was found"))
        if why == "aimed":
            self.watch = {"until": self.now + 60, "wr": st.ram[Q2_WR] & 31, "n": 0, "chain": 0}
        self.holding = False
        self.cool = self.now + self.COOLDOWN
        self.rejected = {}
        self._press(agent, plan, "release")

    def _watch(self, st, now):
        """after an aimed release: count the extra attacks sent (stage 3 entries of the queue)"""
        w, ram = self.watch, st.ram
        if w is None:
            return
        wr = ram[Q2_WR] & 31
        while w["wr"] != wr:
            w["n"] += ram[Q2_BUF + 8 * w["wr"] + 6] == 3
            w["wr"] = (w["wr"] + 1) & 31
        if now >= w["until"]:
            self.stats["sent"] += w["n"]
            self.watch = None

    # --- aim ---------------------------------------------------------------------------------------------
    def _over(self):
        return time.perf_counter() - self.t0 > self.BUDGET

    def _try_aim(self, st, plan, limit):
        """if releasing now in some direction sends more extra attacks, put it in self.dir and return True"""
        now = self.now
        if now - self.last_track < self.TRACK_EVERY:
            return False
        self.last_track = now
        tr = self._track(st)
        if tr is None:
            return False
        here, later = [], 0
        for d in DIRS:
            for r in range(1, min(self.WAIT_MAX, max(1, limit)) + 1):
                n, z = self._cross(tr, d, r)
                if not n:
                    continue
                for o in self.hits:
                    if P.P2F + o in self.seen:
                        self.seen[P.P2F + o][1] += 1
                if r == 1:
                    here.append((-n, z, d))
                elif not z and r > 2:
                    later = max(later, n)
        here = [c for c in sorted(here, key=lambda c: c[:2]) if now - self.rejected.get(c[2], -99) >= self.RETRY]
        if not here or later > max(-c[0] for c in here):
            return False
        for n, z, d in here[:self.VERIFY]:
            if self._over():
                return False
            got = self._verify(st, d)
            if got is not None and got >= 1:
                self.dir, self.pred = d, got
                return True
            self.rejected[d] = now
            self.stats["rejected"] += 1
        return False

    def _is_stuck(self, st):
        """does this state never reach the first frame boundary (a long look-ahead would run to the instruction limit)?"""
        if self.stuck[0] != self.now:
            self.stuck = (self.now, not self.sim.predict_run(st.ram, st.regs, 1, kinds=()))
        return self.stuck[1]

    def _track(self, st, n=None):
        """look-ahead with A held: our positions and, per frame, (positions and boxes of reverse attacks, normal attacks, zako). None if stuck"""
        if self._is_stuck(st):
            return None
        pos, objs = [], []
        sim = self.sim
        inp0 = self._inputs(st, None, hold=True)

        def inp(i):
            m = sim.u.mem_read
            pos.append(struct.unpack(">HH", bytes(m(0x105900, 4)))[::-1])
            blk = bytes(m(0x100000 + P.P2F, 30 * 0x100))
            row = []
            for o in range(0, 30 * 0x100, 0x100):
                k = blk[o + 0x7B]
                if blk[o + 0x28] and k in (1, 2, 3, KIND_NORMAL, KIND_REVERSE):
                    y, x = struct.unpack(">HH", blk[o:o + 4])
                    if k >= KIND_NORMAL:
                        if blk[o + 0x95]:
                            row.append((o, k, x, y, 0x180 + 0x80 * min(4, max(1, blk[o + 0x7A]))))
                    else:
                        row.append((o, 0, x, y, 0x200))
            objs.append(row)
            return inp0(i)
        self.stats["sims"] += 1
        if not sim.predict_run(st.ram, st.regs, n or self.TRACK, kinds=(), p2_input=inp):
            return None
        return pos, objs

    def _cross(self, tr, d, r):
        """(number of reverse attacks the charge shot meets, does it meet a zako) for a release in direction d at frame r.
        self.hits: slots of the reverse attacks, self.normals: slots of the normal attacks"""
        pos, objs = tr
        self.hits, self.normals = hit, norm = set(), set()
        if r > len(pos):
            return 0, False
        x, y = pos[r - 1]
        vx, vy, hx, hy = SHOTS[d]
        z = False
        for i in range(r, len(objs)):              # objs[i]: after the processing of frame i
            x += vx
            y += vy
            if not (0x8C00 < x < 0xDC00 and 0x3C00 < y < 0xB400):
                break
            for o, k, ox, oy, h in objs[i]:
                if abs(ox - x) <= hx + h and abs(oy - y) <= hy + h:
                    if k == KIND_REVERSE:
                        hit.add(o)
                    elif k == KIND_NORMAL:
                        norm.add(o)
                    else:
                        z = True
        return len(hit), z

    # --- check -------------------------------------------------------------------------------------------
    def _inputs(self, st, first, hold=False, press=0):
        """inputs of a look-ahead. first: input of frame 1 (None: follow the plan). hold: keep A held. press: hold A for this many frames"""
        _st, _agent, perfect, plan = self.ctx
        if not plan:
            def fn(i):
                if i == 1 and first is not None:
                    return first
                return FIRE if hold or i <= press else 0
            return fn
        from tss_perfect_play import PerfectPlayer, plan_bits
        key, entry, ctl = perfect.active[:3]
        for c_ in (getattr(perfect, "lure", None), getattr(perfect, "oneshot", None)):
            if c_ is not None and not getattr(c_, "done", False):
                ctl = c_
                break
        t = (perfect._logic(st.ram, st.frame) - perfect.lc0) & 0xFFFF
        c = clone_controller(ctl)
        c.sim = self.sim
        fp = perfect._fire_ns()
        dg = getattr(perfect, "dodging", None)

        def fn(i):
            tt = t + i - 1
            if dg is not None and tt < dg[2]:
                b = dg[0] if tt < dg[1] else 0
            else:
                b_, u_ = plan_bits(c, tt)
                b = b_ if not b_ & FIRE else PerfectPlayer._filter_fire(fp, b_, u_, key, entry,
                                                                        bytes(self.sim.u.mem_read(0x100000, 0x6000)))
            if i == 1 and first is not None:
                return first
            return b | FIRE if hold or i <= press else b
        return fn

    def _outcome(self, st, fn, gauge0=False):
        """result of moving with the inputs fn. dict(over, hurt, came, chain, lost, s3=extra attacks sent, sent=attacks sent, boss).
        zako: (zako left, sum of their health) if the formation is not over at the end, tail: at frame TAIL after the formation is over,
        (came, by explosion, lost outside the chain) of the next formation. gauge0: set the gauge to 0 (no charge shot comes out)"""
        if self._is_stuck(st):
            return None
        plan = self.ctx[3]
        sim, ram = self.sim, st.ram
        if gauge0:
            ram = bytearray(ram)
            ram[GAUGE] = ram[GAUGE + 1] = 0
            ram = bytes(ram)
        life0 = ram[LIFE]
        res = dict(over=None, hurt=None, came=0, chain=0, lost=0, s3=0, sent=0, boss=False, zako=None, tail=None, mid=None)
        s = {"wr": ram[Q2_WR] & 31}
        end = self.PLAN_H if plan else self.FREE_H

        def field(m, q):
            blk = bytes(m(0x100000 + P.P2F, 30 * 0x100))
            z = [blk[o + 0x90] for o in range(0, 30 * 0x100, 0x100) if blk[o + 0x28] and blk[o + 0x7B] in P.ZAKO_KINDS]
            return (len(z), sum(z)), q[0xE] - q[0xF] - len(z)

        def look(i):
            m = sim.u.mem_read
            q = bytes(m(0x100000 + S2 + 0x500, 0x10))
            wr = m(0x100000 + Q2_WR, 1)[0] & 31
            while s["wr"] != wr:
                res["s3"] += m(0x100000 + Q2_BUF + 8 * s["wr"] + 6, 1)[0] == 3
                res["sent"] += 1
                s["wr"] = (s["wr"] + 1) & 31
            res["boss"] = res["boss"] or bool(m(0x100000 + MY_BOSS, 1)[0])
            if m(0x100000 + LIFE, 1)[0] < life0:
                res["hurt"] = i
                raise _Stop()
            if i == self.MID and plan and res["over"] is None:
                res["mid"] = (q[0xE], q[0xF]) + field(m, q)
            if plan:
                if res["over"] is None:
                    res["came"], res["chain"] = q[0xE], q[0xF]
                    if q[0xA] != 0:
                        blk = bytes(m(0x100000 + P.P2F, 30 * 0x100))
                        if not any(blk[o + 0x28] and blk[o + 0x7B] in P.ZAKO_KINDS for o in range(0, 30 * 0x100, 0x100)):
                            res["over"] = i
                    if i == end:
                        res["zako"], res["lost"] = field(m, q)
                elif i >= max(res["over"] + 3, self.TAIL):    # after the formation is over, look on until the charge shot and the blasts are gone
                    res["tail"] = (q[0xE], q[0xF], field(m, q)[1])
                    raise _Stop()
            elif i == end:
                res["came"], res["chain"], res["lost"] = q[0xE], q[0xF], field(m, q)[1]

        def inp(i):
            look(i)
            return fn(i)
        self.stats["sims"] += 1
        try:
            if not sim.predict_run(ram, st.regs, end, kinds=(), p2_input=inp):
                return None
        except _Stop:
            pass
        return res

    def _base(self, st):
        """result without a charge shot (looked ahead only once per frame)"""
        if self.base is None or self.base[0] != self.now:
            self.base = (self.now, self._outcome(st, self._inputs(st, None), gauge0=True))
        return self.base[1]

    @staticmethod
    def _perfect(r):
        return r["over"] is not None and r["came"] == r["chain"] + 1

    def _keeps(self, a, b):
        """compared with b (no release), does a (release) keep the perfect, avoid hits and not lose a boss attack?"""
        if a is None or b is None or a["hurt"] is not None and b["hurt"] is None or b["boss"] and not a["boss"]:
            return False
        if self.ctx[3]:
            if a["tail"] is not None and b["tail"] is not None and max(a["over"], b["over"]) + 3 <= self.TAIL and a["tail"] != b["tail"]:
                return False                       # it hits zako of the next formation
            if not self.ctx[2].plan_fire_done() and a["mid"] != b["mid"]:
                return False
            if self._perfect(b):
                return self._perfect(a)
            if b["over"] is None:                  # a long plan whose end is not seen: the same zako must be left
                return a["over"] is None and all(a[k] == b[k] for k in ("came", "chain", "lost", "zako"))
            return a["came"] - a["chain"] <= b["came"] - b["chain"]
        if not self._at_stake(self.ctx[0].ram):
            return True
        if self.zako_at is not None:
            return a["chain"] >= b["chain"] and a["lost"] <= b["lost"]
        return (a["came"], a["chain"], a["lost"]) == (b["came"], b["chain"], b["lost"])

    def _worth(self, st, gauge):
        """if we keep charging, can a reverse attack be destroyed within LOOSE_KEEP frames after level 1?"""
        if 0 <= self.now - self.worth[0] < self.LOOSE_EVERY:
            return self.worth[1]
        n = max(1, -(-(LEVEL1 - gauge) // RATE))
        tr = self._track(st, n + self.LOOSE_KEEP + 25)
        ok = tr is not None and any(self._cross(tr, d, k)[0] for k in range(n, n + self.LOOSE_KEEP, 3) for d in DIRS)
        self.worth = (self.now, ok)
        return ok

    def _at_stake(self, ram):
        """outside a plan: can the perfect of this formation (or the next one) still be made?"""
        z = self._field(ram, P.ZAKO_KINDS)
        lost = ram[S2 + 0x50E] - ram[S2 + 0x50F] - len(z)
        return not z or not (lost >= 2 or lost >= 1 and not ram[CHAIN])

    def _verify(self, st, d, need=True):
        """check a release now in direction d. The number of additional extra attacks if it is fine, otherwise None"""
        b = self._base(st)
        a = self._outcome(st, self._inputs(st, d))
        self.note = "" if not self.ctx[3] or a is None or b is None else (
            ", the plan stays perfect" if self._perfect(b) else ", the plan is not over in the look-ahead" if b["over"] is None
            else ", no perfect is predicted without it either")
        if not self._keeps(a, b):
            return None
        if need and a["sent"] < b["sent"]:
            return None
        return a["s3"] - b["s3"]

    def _order(self, tr, own=None):
        """order of directions to discard: meets no zako, more reverse attacks, more normal attacks (they go back as reverse attacks), own, DIRS"""
        def key(d):
            n, z = self._cross(tr, d, 1)
            return z, -n, -len(self.normals), d != own, DIRS.index(d)
        return sorted(DIRS, key=key)

    def _dump_dir(self, st, plan):
        """a direction that keeps the perfect (None if there is none)"""
        self.tried = None
        tr = self._track(st)
        if tr is None:
            return None
        order = self._order(tr)
        self.tried = order[0]
        for d in [d for d in order if self.now - self.rejected.get(d, -99) >= self.RETRY][:self.VERIFY]:
            if self._verify(st, d, need=False) is not None:
                return d
            self.rejected[d] = self.now
        return None

    def _press_ok(self, st):
        """is the perfect kept if we press A now (a normal shot comes out)?"""
        return self._keeps(self._outcome(st, self._inputs(st, None, press=40), gauge0=True), self._base(st))

    # --- the state given to the plan -----------------------------------------------------------------------------------
    def begin_plan(self, st):
        """before PerfectPlayer.step: while charging, give it a state with the gauge set to 0"""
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
        """decide the input we send (called after the filters of the other charges)"""
        ram = st.ram
        if ram is None or ram[MY_CHAR] != CHAR:
            self.last_fire = bool(bits & FIRE)
            return bits
        gauge = _u16(ram, GAUGE)
        if self.want == "hold":
            if plan_mode and bits & FIRE:
                self.stats["delayed_shots"] += 1      # the plan shoots: release once and shoot in the next frame
                self.owed, self.holding = True, False
                self.cool = self.now + self.COOLDOWN
                bits = bits & ~FIRE if gauge < LEVEL1 else bits & 0xE0 | 2
            else:
                bits |= FIRE
        elif self.want == "release":
            bits = (bits & ~FIRE & 0xF0) | self.dir if self.dir is not None else bits & ~FIRE
        elif self.owed:
            self.owed = False
            if plan_mode:
                bits |= FIRE
        elif self.AIM_OTHERS and self.last_fire and not bits & FIRE and gauge >= LEVEL1 and self.ctx is not None:
            d = self._aim_other(st, bits)
            if d is not None and d != bits & 15:
                self.stats["aim_others"] += 1
                self.log(f"[reverse-shot] f{st.frame}: aim the charge shot released by another part {NAMES[d]} "
                         f"(gauge {gauge:#06x})")
                bits = (bits & 0xF0) | d
        self.last_fire = bool(bits & FIRE)
        if self.own_ms:
            self.stats["frames"] = self.stats.get("frames", 0) + 1
            self.stats["ms_sum"] = round(self.stats.get("ms_sum", 0) + self.own_ms, 1)
            self.stats["ms_max"] = max(self.stats["ms_max"], round(self.own_ms, 1))
            self.stats["over_10ms"] = self.stats.get("over_10ms", 0) + (self.own_ms > 10)
        return bits

    def _aim_other(self, st, bits):
        """when another part releases: a direction that keeps the perfect, if possible the one that destroys the most reverse attacks"""
        p = self.ctx[2]
        self.ctx = self.ctx[:3] + (p is not None and getattr(p, "active", None),)
        self.t0 = time.perf_counter()
        tr = self._track(st)
        if tr is None:
            return None
        for d in self._order(tr, bits & 15)[:4]:
            if self._over():
                return None
            if self._verify(st, d, need=False) is not None:
                return d
        return None

    def interrupted(self):
        """another part (BossLure) decided the input of this frame"""
        self.want = self.dir = self.ctx = None
        self.holding = self.owed = False

    def summary(self):
        return dict(self.stats, not_ready=dict(sorted(self.not_ready.items(), key=lambda v: -v[1])))
