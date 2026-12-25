"""
Twinkle Star Sprites  Charge during the idle time of a warning and send extra attacks (level 2) or a boss attack (level 3)
(IDLE_CHARGE. --no-idle-charge turns it off. 2026-12-24)

If our formation ends while our warning counter ($10D250) is 0, a warning always comes next, and the next formation starts 121 frames after the
start of the warning (all 96 times in 3 records). No zako come on our field in between. Before, the agent only fired normal shots in that time.
The gauge maximum ($10D08A) grows with the chains, but it was full ($3000) 38% of the time, and what it would have gained then was wasted
(5 records from 12/21 and 12/24).

How it works:
  - Start: when we know that a warning comes next (or it has started) and there are no zako on our field. While a plan runs: after its last
    shot (keep holding A from that shot; pressing again would fire an extra shot and could break the perfect).
  - Do not start if level 2 would not be reached before the next formation starts.
  - Release: at level 2. If the gauge maximum is full, our own boss is not out, and level 3 can be reached in time, wait for level 3 (a boss
    attack; --no-idle-boss uses level 2 only). For level 3 only, and only if the next formation brings no orb, keep holding up to BOSS_EXT
    frames into the next formation (until just before the first shot of its plan; --no-idle-boss-ext).
  - The release also fires the charged shot (gone within 50 frames for every character). If the next formation is near or zako are out, first look
    ahead that it destroys no zako outside the plan (so that it does not break a perfect).
  - If level 2 is not reached END_MARGIN frames before the next formation, stop (release at level 1 or below; the maximum does not drop).
    So the plan of the next formation (orb formations too) starts as usual.
  - Other parts come first: not used while the charge timed to the opponent's formations (ChargeEX), the orb charge (OrbCharge) or the boss
    lure (BossLure) is acting, nor during a fever, while stunned, or while shooting the opponent's boss.
  - Dodging, moving to the waiting position of the next formation, and bombs work as usual while charging.

Log: "[idle-charge] ...". At the end of the match: "[agent] idle charge: {...}".
"""
import math

import tss_perfect as P
from tss_perfect_play import plan_shots

GAUGE, GAUGE_MAX = 0xD088, 0xD08A
SCRIPT, SCRIPT_STATE, WARN_COUNT = 0xD509, 0xD50A, 0xD250   # our script number, its state (1 = all came, 2 = next one chosen, 3 = warning), and the warning counter
FEVER_ON, FEVER = 0xD251, 0xD252
ORB = 0xD240                # orb ready (1 = comes in this formation; the next byte tells with which zako)
MY_CHAR, MY_STATE, MY_BOSS = 0xD007, 0x5940, 0xDC00
FIRE = 16
LEVEL = 0x1000
STEP_RATE = 0x40


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


class IdleCharge:
    BOSS = True              # use level 3 (a boss attack) too (--no-idle-boss turns it off)
    RESERVE = 0              # gauge maximum to keep after a level-2 shot (for ChargeEX; 0 keeps nothing)
    WARN_LEN = 121           # from the start of the warning to the start of the next formation
    GAP = 20                 # from the end of a formation to the start of the warning
    NO_REAPER = False        # do not use it while a reaper is out
    NO_BOSS = False          # do not use it while the opponent's boss is on our field (even before we start shooting it)
    BOSS_EXT = 45            # for level 3, holding may go on up to this many frames into the next formation (until before the first shot of its plan).
                             # Not used for orb formations (0: always finish before the formation starts; --no-idle-boss-ext)
    SHOT_MARGIN = 4          # release at least this many frames before a shot of the plan
    END_MARGIN = 2           # finish releasing at least this many frames before the next formation starts
    CLEAR_T = 50             # with no zako and more than this until the next formation, release without a look-ahead (the charged shot will be gone)
    CHECK_T = 60             # length of the look-ahead that checks whether releasing is safe
    CHECK_EVERY = 3
    RELEASE_FRAMES = 2
    COOLDOWN = 20            # after stopping, before charging again

    def __init__(self, sim, rates=None, log=print):
        self.sim, self.log = sim, log
        self.rates = rates or {}          # per character: gauge gain up to level 1 ("rate" in perfect/charge_ex.json)
        self.state = "idle"               # idle / hold / release
        self.want = None                  # A in this frame: None (leave it) / "hold" / "release"
        self.plan_mode = False
        self.last_fire = False            # whether A was pressed in the previous frame
        self.warn_at = None               # when the warning started
        self.prev_st = None
        self.start_at = None              # when the formation after the warning started (only while still holding for level 3)
        self.prev_gauge = 0
        self.rel_left = 0
        self.cool = 0
        self.last_check = -99
        self.t0 = 0
        self.now = 0
        self.stats = {"warnings": 0, "started": 0, "from_plan": 0, "level2": 0, "boss": 0, "short": 0, "lost": 0, "yielded": 0,
                      "waits": 0, "sims": 0}

    # --- timing ---------------------------------------------------------------------------------------------
    def frames_to(self, gauge, ch, level):
        """Frames of holding from the current gauge until level is reached"""
        r = self.rates.get(ch, STEP_RATE) or STEP_RATE
        n = 0
        if gauge < LEVEL:
            n = math.ceil((LEVEL - gauge) / r)
            gauge += n * r
        return n + max(0, math.ceil((level * LEVEL - gauge) / STEP_RATE))

    def _left(self, ram, now, zako):
        """At least this many frames until the next formation starts. None if no warning comes next"""
        if ram[SCRIPT_STATE] == 3:
            return None if self.warn_at is None else max(0, self.WARN_LEN - (now - self.warn_at))
        if ram[SCRIPT_STATE] == 2 and self.state == "hold":
            return 1
        if ram[SCRIPT_STATE] == 1 and ram[WARN_COUNT] == 0 and self.start_at is None:
            return self.WARN_LEN + (self.GAP if zako else 0)
        return None

    def _ext_left(self, ram, perfect, plan, now):
        """After the next formation started: how many more frames we may hold (until SHOT_MARGIN frames before the plan's next shot)"""
        n = self.BOSS_EXT - (now - self.start_at)
        if plan:
            ctl = perfect.active[2]
            t = getattr(ctl, "frame", None)
            if t is None:
                return 0
            sh = plan_shots(ctl, t)
            if sh:
                first = min(f for _i, f in sh) - (45 if isinstance(ctl, P.TimedController) else 0)
                n = min(n, first - t - self.SHOT_MARGIN)
            elif not perfect.plan_fire_done():
                return 0                      # a plan whose shot times are not known
        return max(0, n)

    @staticmethod
    def _orb_next(ram, perfect):
        """Whether the formation after the warning brings an orb (script and orb are already decided during the warning)"""
        orb = (ram[ORB], ram[ORB + 1])
        if orb[0] != 1:
            return False
        return perfect.orb_k(ram[SCRIPT], orb) is not None if hasattr(perfect, "orb_k") else True

    # --- every frame: called after ChargeEX and OrbCharge, before the plan (PerfectPlayer.step) ---------------------------------
    def update(self, st, agent, perfect=None, charge=None, orbc=None):
        """Decide how to press A in this frame (self.want). In normal play, also agent.charge_fire"""
        self.want = None
        if charge is None and orbc is None:
            agent.charge_fire = None
            agent.fire_hold = False
            if self.sim is not None:
                self.sim.p2_or = 0
        self._update(st, agent, perfect, charge, orbc)
        if self.want == "hold" and self.plan_mode and self.sim is not None:
            self.sim.p2_or = FIRE              # the plan's look-aheads must hold A too
            agent.fire_hold = True

    def interrupted(self):
        """Another part (BossLure) decided the input of this frame"""
        if self.state != "idle":
            self.stats["yielded"] += 1
        self.state, self.want = "idle", None

    def _update(self, st, agent, perfect, charge, orbc):
        ram = st.ram
        if ram is None or self.sim is None or st.regs is None:
            return
        now = self.now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        s = ram[SCRIPT_STATE]
        if s == 3 and self.prev_st != 3:
            # seen from the middle (just connected): the start is unknown, so do not use it
            self.warn_at = now if self.prev_st is not None else None
            self.stats["warnings"] += 1
        elif s not in (2, 3):
            if self.prev_st in (2, 3) and self.warn_at is not None and self.state == "hold":
                self.start_at = now
            self.warn_at = None
        self.prev_st = s
        if not (ram[0x5928] and ram[0x2528] and ram[0x597A] == 1):
            self.state, self.prev_st = "idle", None
            return
        if self.state == "release":
            self.rel_left -= 1
            self.want = "release"
            self.plan_mode = bool(perfect is not None and getattr(perfect, "active", None))
            if not self.plan_mode:
                agent.charge_fire = "release"
            if self.rel_left <= 0:
                self.state, self.cool = "idle", now + self.COOLDOWN
            return
        gauge, gmax, ch = _u16(ram, GAUGE), _u16(ram, GAUGE_MAX), ram[MY_CHAR]
        kinds = [ram[P.P2F + k * 0x100 + 0x7B] for k in range(30) if ram[P.P2F + k * 0x100 + 0x28]]
        zako = any(k in (1, 2, 3) for k in kinds)
        plan = perfect is not None and getattr(perfect, "active", None)
        left = self._left(ram, now, zako)
        if self.state != "hold":
            self.start_at = None
        ext = self.start_at is not None
        if ext:
            left = self._ext_left(ram, perfect, plan, now) + self.END_MARGIN
        other = ((charge is not None and charge.busy()) or (orbc is not None and orbc.want is not None)
                 or agent.charge_fire is not None)
        why = ("stunned" if ram[MY_STATE] in (5, 6) else "fever" if ram[FEVER_ON] or _u16(ram, FEVER) else
               "shooting the opponent's boss" if getattr(agent, "boss_mode", False) else
               "a reaper is out" if self.NO_REAPER and 5 in kinds else
               "the opponent's boss is out" if self.NO_BOSS and any(k >= 20 for k in kinds) else
               "no warning any more" if left is None else None)
        self.plan_mode = bool(plan)
        if self.state == "idle":
            if other or why or now < self.cool or gmax < 2 * LEVEL + self.RESERVE:
                return
            if plan:
                # keep holding from the last shot of the plan
                if not (self.last_fire and perfect.plan_fire_done()):
                    return
            elif zako:
                return
            n = self.frames_to(gauge if self.last_fire and plan else 0, ch, 2) + 2
            if n > left - self.END_MARGIN:
                return
            self.state, self.t0, self.prev_gauge = "hold", now, 0
            self.stats["started"] += 1
            self.stats["from_plan"] += bool(plan)
            self.log(f"[idle-charge] f{st.frame}: a warning {'is on' if ram[SCRIPT_STATE] == 3 else 'comes next'} (at least {left} "
                     f"frames before the next formation): start charging{' after the last shot of the plan' if plan else ''} "
                     f"(character {ch}, gauge max {gmax:#06x}, level 2 in {n} frames)")
            self._hold(agent)
            return
        # --- charging ---
        if other or (gauge < self.prev_gauge and now - self.t0 > 2):
            w = "another charge takes over" if other else "the charge was lost"
            self.stats["yielded" if other else "lost"] += 1
            self.log(f"[idle-charge] f{st.frame}: {w} (gauge {self.prev_gauge:#06x} -> {gauge:#06x}): stop")
            self.state, self.cool = "idle", now + self.COOLDOWN
            return
        self.prev_gauge = gauge
        lv = gauge // LEVEL
        if why or (not plan and zako and lv < 2) or (ext and lv < 2):
            # the formation started, shooting the opponent's boss, stunned, etc.
            self._release(st, agent, gauge, why or "zako are on our field")
            return
        left -= self.END_MARGIN
        if lv >= 3:
            self._try_release(st, agent, now, gauge, left, zako)
            return
        boss_ok = self.BOSS and gmax >= 3 * LEVEL and not ram[MY_BOSS]
        if lv >= 2:
            more = self.BOSS_EXT if not ext and ram[SCRIPT_STATE] in (2, 3) and not self._orb_next(ram, perfect) else 0
            if boss_ok and self.frames_to(gauge, ch, 3) + 1 <= left + more:
                self._hold(agent)                    # wait for level 3
                return
            self._try_release(st, agent, now, gauge, left, zako)
            return
        if self.frames_to(gauge, ch, 2) > left:
            self._release(st, agent, gauge, "level 2 would not be reached before the next formation")
            return
        self._hold(agent)

    # --- internal ---------------------------------------------------------------------------------------------
    def _hold(self, agent):
        self.want = "hold"
        if not self.plan_mode:
            agent.charge_fire = "hold"

    def _release(self, st, agent, gauge, why):
        lv = gauge // LEVEL
        self.stats["boss" if lv >= 3 and not st.ram[MY_BOSS] else "level2" if lv >= 2 else "short"] += 1
        self.log(f"[idle-charge] f{st.frame}: release at level {lv} (gauge {gauge:#06x}): {why}")
        self.state, self.rel_left, self.want = "release", self.RELEASE_FRAMES - 1, "release"
        if not self.plan_mode:
            agent.charge_fire = "release"

    def _try_release(self, st, agent, now, gauge, left, zako):
        """Level 2 or more: release if the charged shot destroys no zako outside the plan. Always release after left frames"""
        what = "a boss attack" if gauge >= 3 * LEVEL and not st.ram[MY_BOSS] else "extra attacks"
        if left <= 1 or (self.start_at is None and not zako and left > self.CLEAR_T):
            self._release(st, agent, gauge, f"send {what} ({left + self.END_MARGIN} frames before {'the next formation' if self.start_at is None else 'the limit'})")
            return
        if now - self.last_check >= self.CHECK_EVERY:
            self.last_check = now
            if self._harmless(st):
                self._release(st, agent, gauge, f"send {what} (no zako is shot by it)")
                return
        self.stats["waits"] += 1
        self._hold(agent)

    def _harmless(self, st):
        """Whether releasing now adds no zako lost outside the blasts (came - destroyed by blasts - left), compared with holding on"""
        def lost(bits):
            self.stats["sims"] += 1
            if not self.sim.predict_run(st.ram, st.regs, self.CHECK_T, kinds=(), p2_input=[bits] * self.CHECK_T):
                return None
            m = bytes(self.sim.u.mem_read(0x100000 + SCRIPT, 7))
            blk = bytes(self.sim.u.mem_read(0x100000 + P.P2F, 30 * 0x100))
            alive = sum(1 for o in range(0, 30 * 0x100, 0x100) if blk[o + 0x28] and blk[o + 0x7B] in P.ZAKO_KINDS)
            return m[0], m[5] - m[6] - alive
        por, self.sim.p2_or = self.sim.p2_or, 0
        try:
            a = lost(0)
            b = lost(FIRE)
        finally:
            self.sim.p2_or = por
        return a is not None and a == b

    def filter(self, bits, plan_mode):
        """Decide the A to send (called after the plan / normal play)"""
        if self.want is not None and self.sim is not None:
            self.sim.p2_or = 0
        if self.want == "hold":
            bits |= FIRE
        elif self.want == "release":
            bits &= ~FIRE
        self.last_fire = bool(bits & FIRE)
        return bits

    def summary(self):
        return dict(self.stats)
