"""
Twinkle Star Sprites  Time level-2 charged extra attacks to the attack of the boss we sent
(BOSS_CHARGE. --no-boss-charge turns it off. 2026-12-25)

When a boss appears, the game picks one of its action lists in the ROM at random, and then follows it exactly (docs/boss_attacks.md, chapter 6).
The address of the list appears in +$BC of the boss body 56 frames after the body appears, and its first item starts 41 frames later. Each item is
"stage, frames": stage 10 is a wait, 11-15 are attacks. So we usually know more than 100 frames ahead when the attack starts.

How it works:
  - Once the list is known, decide when to release and when to start charging, so that the extra attacks reach the opponent's player when the
    boss's attack becomes dangerous (ATTACKS). The travel time comes from the table of ChargeEX (land in perfect/charge_ex.json).
  - If our hands are free, start charging before the list is known (EARLY_LIST), but only from a time at which level 3 would not be reached
    before the release, whichever attack comes. If the attack turns out to be one that cannot be reached, stop before level 2.
  - If the opponent staggers the boss, the rest of the wait is skipped and the attack comes earlier. The timing is checked again every frame, and
    the charge is released at once if it is at level 2.
  - Do not charge if the extra attacks cannot arrive within TAIL frames after the end of the attack.
  - Only the flames of Realy Till (stage 12) are timed exactly (EXACT): the first extra attack falls to the height of the opponent's player at the
    moment the boss reaches the position where it starts the flames. The fall time comes from a formula (_fall), and plans are stopped at once.
  - If our boss is returned or destroyed, release before level 2 (the gauge maximum does not drop). At level 2, release anyway.
  - Release before level 3 (level 3 costs $2000 of the maximum).

Priority of level-2 charges (highest first): for the opponent's formation 12 (ChargeEX), for our boss's attack (this file), others (ChargeEX, bubbles)
  - When formation 12 comes (_first), ChargeEX is not held back. If it starts charging while we charge, it gets our gauge as it is.
    If too little gauge maximum would be left for formation 12, we do not start.
  - If ChargeEX is already charging for a bubble formation, take its charge over, or release it and charge again (_take_over).

Conflicts with the plan of our own formation:
  - If the plan still has shots to fire and there is time to wait for the last one, wait, and keep holding from that shot.
  - If there is no time, stop the plan and charge (--boss-charge-plan-first keeps the plan and gives up the charge).
  - A plan that starts while we charge goes on if we can release before its first shot. If not, same as above.
  - Not used while an orb is on our own field, during a fever, while shooting the opponent's boss, or while another charge is acting.

Log: "[boss-charge] ...". At the end of the match: "[agent] boss charge: {...}".
"""
import math

import tss_perfect as P
from tss_charge import OPP_SCRIPT, opp_next
from tss_perfect_play import plan_shots

GAUGE, GAUGE_MAX = 0xD088, 0xD08A
MY_CHAR, MY_STATE, MY_L, MY_SPEED_CORR = 0xD007, 0x5940, 0xD212, 0xD22C
FEVER_ON, FEVER = 0xD251, 0xD252
MY_BOSS, MY_BOSS_RETURNED = 0xDC00, 0xDC03     # our boss is out / it was returned
BODY = 0x0B00                                  # body of our boss (on the opponent's field)
OPP_P1 = 0x2500                                # the opponent's player (Y, X)
FIRE = 16
LEVEL = 0x1000
STEP_RATE = 0x40
WAIT, STAGGER = 10, 1                          # boss stages: waiting, staggered
LIST_LEAD = 41                                 # from the list address appearing until the first item starts
STAGGER_LEN = 21
RAM_LEN = 100                                  # length of an attack that is not in the table

# boss character -> attack stage -> (frame its bullets etc. become dangerous, length of the attack), counted from the start of the attack (measured, docs/boss_attacks.md, chapter 9)
_RABICAT = {11: (32, 84), 12: (66, 112), 13: (30, 275), 14: (33, 150)}
ATTACKS = {
    0: _RABICAT, 10: _RABICAT,
    1: {12: (82, 173), 13: (30, 315), 14: (36, 93)},
    2: {11: (26, 170), 12: (84, 244), 13: (40, 160)},
    3: {11: (10, 158), 12: (69, 106), 13: (62, 122)},
    4: {11: (57, 135), 12: (33, 120), 13: (30, 263), 14: (52, 192)},
    5: {11: (35, 89), 12: (36, 98), 13: (30, 96)},
    6: {12: (72, 152), 13: (131, 369), 14: (10, 140)},
    7: {11: (107, 169), 12: (87, 169), 13: (30, 148)},
    8: {11: (38, 118), 12: (61, 166), 13: (32, 388), 14: (40, 90)},
    9: {11: (32, 84), 12: (66, 112), 13: (30, 275), 14: (30, 105), 15: (40, 152)},
    11: {11: (30, 61), 12: (10, 121), 13: (30, 214)},
    12: {11: (44, 219), 12: (30, 187), 13: (24, 120)},
}

# boss character -> for each action list, its first attack (stage, frames of the wait before it) (docs/boss_attacks.md, chapter 6). Used while the list is not known yet
_RAB = [(11, 90), (13, 0), (12, 240), (14, 180)]
LISTS = {
    0: _RAB, 10: _RAB, 1: [(12, 180), (13, 0), (14, 180)], 2: [(11, 180), (12, 180), (13, 180)],
    3: [(11, 180), (12, 120), (13, 60)], 4: [(11, 180), (13, 0), (12, 180), (14, 120)], 5: [(12, 180), (11, 180), (13, 0)],
    6: [(13, 60), (12, 180), (14, 150)], 7: [(11, 180), (13, 0), (12, 180)], 8: [(11, 60), (13, 60), (12, 180), (14, 90)],
    9: _RAB + [(15, 180)], 11: [(13, 0), (12, 120), (11, 120)], 12: [(11, 180), (12, 120), (13, 120)],
}


# the boss's character -> stage of the attack -> frame to hit exactly (0 = the frame in which the attack starts).
# The flames of Realy Till: in frame 32 the boss reaches the position where it starts the flames (the edge of the field); from frame 36 it makes 8 flames, one every 4 frames
EXACT = {5: {12: 32}}
FIRST = (12,)                                  # opponent's formations that get the charge before our boss's attack


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


class BossCharge:
    EXACT_ON = True          # time the attacks in EXACT exactly (--no-boss-charge-exact times them like the others)
    EXACT_TOL = 4            # EXACT: how many frames we may be late when waiting for a plan or a blast (also how early we may release)
    OPP_Y = 0x6400           # EXACT: take the opponent's height as halfway between the current one and this one (the player keeps moving after the release. With the
                             # recorded human play, the mean error of the fall time drops from 9.3 to 7.6 frames)
    FEVER_OK = False         # also charge during a fever (--boss-charge-fever. More shots are timed, but the total number of attacks drops)
    PLAN_FIRST = False       # on a conflict with a plan, keep the plan (--boss-charge-plan-first)
    TAIL = 20                # arriving this long after the end of the attack stage is still fine (its bullets are still there)
    EARLY = 40               # with free hands, charging may start this much earlier (and wait at level 2)
    EARLY_LIST = True        # with free hands, start even before the list is known (--no-boss-charge-early)
    LIST_AT = 97             # from sending the boss until its first item starts
    HOLD_FULL, HOLD_EXTRA = 56, 100   # frames we can wait at level 2 (gauge maximum full = before level 3 / not full)
    START_PAD = 2
    NEAR_LEVEL3 = 3 * STEP_RATE
    SHOT_MARGIN = 4          # release at least this many frames before a shot of the plan
    CHECK_T = 60             # length of the look-ahead that checks whether releasing is safe
    CHECK_EVERY = 3
    CHECK_WAIT = 15          # if releasing would break the perfect, wait up to this long
    RELEASE_FRAMES = 2
    COOLDOWN = 20

    def __init__(self, sim, charge, log=print):
        """charge: a ChargeEX (its per-character tables are used; also made just for the tables with --no-charge-ex)"""
        self.sim, self.tab, self.log = sim, charge, log
        self.state = "idle"               # idle / hold / release
        self.want = None                  # A in this frame: None (leave it) / "hold" / "release"
        self.plan_mode = False
        self.skip_plan = False            # start no new plan (we stopped a plan for the charge)
        self.last_fire = False
        self.boss = None                  # the current boss: dict(items, at (start of the attack), stage, hit, len, done, returned)
        self.watch = None
        self.prev_gauge = 0
        self.rel_left = self.cool = 0
        self.last_check = -99
        self.t0 = self.now = 0
        self.items = {}
        self.reach = []                   # time of arrival - start of the attack
        self.exact = []                   # EXACT attacks: when it fell to the opponent's height - the time we aimed at
        self.stats = {"bosses": 0, "attacks": 0, "started": 0, "early": 0, "fired": 0, "in_attack": 0, "too_late": 0, "orb": 0, "plan": 0,
                      "plans_stopped": 0, "returned": 0, "cancelled": 0, "lost": 0, "sims": 0, "taken": 0, "given": 0}

    # --- actions of the boss ----------------------------------------------------------------------------------------
    def _list(self, addr):
        """The action list [(stage, frames), ...]"""
        if addr not in self.items:
            b = bytes(self.sim.core.mem_read(addr, 32))
            out = []
            for i in range(0, 32, 4):
                s, n = _u16(b, i), _u16(b, i + 2)
                if s == 0xFFFF or not (s == 3 or 10 <= s <= 15):
                    break
                out.append((s, n))
            self.items[addr] = out
        return self.items[addr]

    def _track(self, st, now):
        """Update the start time of our boss's next (or current) attack"""
        ram = st.ram
        if not ram[MY_BOSS]:
            self.boss = None
            return
        b = self.boss
        if b is None:
            b = self.boss = {"items": None, "at": None, "stage": None, "done": False, "returned": False, "t0": now}
            self.stats["bosses"] += 1
        if ram[MY_BOSS_RETURNED] and not b["returned"]:
            b["returned"] = True
            self.stats["returned"] += 1
        if not (ram[BODY + 0x28] and ram[BODY + 0x7B] == 20):
            return
        s, i = ram[BODY + 0xB2], ram[BODY + 0xB1]
        addr = (_u16(ram, BODY + 0xBC) << 16) | _u16(ram, BODY + 0xBE)
        if b["items"] is None:
            if not 0x30000 <= addr < 0x50000 or s != 0:
                return
            b["items"] = it = self._list(addr)
            b["i"] = next((k for k, v in enumerate(it) if v[0] >= 11), None)
            if b["i"] is None:
                b["done"] = True
                return
            b["stage"] = it[b["i"]][0]
            b["hit"], b["len"] = ATTACKS.get(ram[MY_CHAR], {}).get(b["stage"], (30, RAM_LEN))
            b["exact"] = self._exact(ram[MY_CHAR], b["stage"])
            if b["exact"] is not None:
                b["hit"] = b["exact"]
            b["at"] = now + LIST_LEAD + sum(v[1] + 1 for v in it[:b["i"]])
            self.stats["attacks"] += 1
            self.log(f"[boss-charge] f{st.frame}: our boss will attack (stage {b['stage']}) in {b['at'] - now} frames")
            return
        if b["i"] is None:
            return
        if s >= 11:
            if not b.get("seen"):
                b["seen"], b["at"] = True, now
        elif not b.get("seen"):
            if s == WAIT:
                b["at"] = now + _u16(ram, BODY + 0x6C) + 1
                b["stag"] = None
            elif s == STAGGER:
                b["stag"] = b.get("stag") or now
                b["at"] = b["stag"] + STAGGER_LEN
            elif s in (2, 3, 4):
                b["returned"] = True

    def _exact(self, ch, stage):
        return EXACT.get(ch, {}).get(stage) if self.EXACT_ON else None

    def _fall(self, ram):
        """Realy Till: frames from the release until one of the 3 extra attacks falls to the height of the opponent's player ($1000 above it).
        One comes every 9 frames. 63 frames later it falls from the top ($A800) with a constant acceleration (2 * $3000 / T / T).
        T is the formula in docs/05_realy_till.md, chapter 5 (hits 4, 6, 8). Within 2 frames of 10,000 simulated shots"""
        d = math.sqrt(max(0, 0xA800 - 0x1000 - (_u16(ram, OPP_P1) + self.OPP_Y) / 2) / 0x3000)
        lp = ram[MY_L] + ram[MY_SPEED_CORR]
        return round(min(9 * k + 63 + d * max(42, 90 - 4 * (4 + 2 * k) - lp) for k in range(3)))

    @staticmethod
    def _first(ram, charge):
        """Whether a charge for the opponent's formation 12 (ChargeEX) is planned or acting, or the opponent's next formation is 12"""
        if charge is None:
            return False
        if charge.plan is not None and charge.state in ("planned", "hold"):
            return charge.plan.get("script") in FIRST
        nx = opp_next(ram)
        return ram[OPP_SCRIPT] in FIRST or (nx is not None and nx[0] in FIRST and nx[3] != 0)

    def _take_over(self, st, agent, perfect, charge, b, now, gauge, gmax, n, fever):
        """Comes before the charge for the opponent's bubble formations (ChargeEX). If that is only planned, drop it. If it is charging, take it over
        when we can release in time for our boss's attack, or release it before level 2 and charge again if it is too early. True if A is decided"""
        ram = st.ram
        exact = b.get("exact") is not None
        land = self._land(ram, exact)
        if land is None or self.tab._own_orb(ram, perfect):
            return False
        rel = b["at"] + b["hit"] - land
        last = rel + self.EXACT_TOL if exact else b["at"] + b["len"] + self.TAIL - land
        if now + n > last and charge.state != "hold":
            return False
        p = charge.plan or {}
        if charge.state == "hold" and not p.get("recharge_left"):
            m = self.frames_to(gauge, ram[MY_CHAR])
            keep = self.HOLD_FULL if gmax >= 3 * LEVEL else self.HOLD_EXTRA
            if now + m <= last and rel <= now + m + keep:
                charge.state, charge.plan = "idle", None
                charge.cool_until = max(charge.cool_until, now + self.COOLDOWN)
                self.state, self.t0, self.prev_gauge = "hold", now, gauge
                self.stats["started"] += 1
                self.stats["taken"] += 1
                self.log(f"[boss-charge] f{st.frame}: take over the charge for the opponent's formation (gauge {gauge:#06x}): our boss "
                         f"attacks (stage {b['stage']}) in {b['at'] - now} frames, release at +{max(m, rel - now)}")
                self._press(agent, "hold")
                return True
            if fever or gauge >= 2 * LEVEL or now + n + self.RELEASE_FRAMES + 1 > last:
                return False
            charge.state, charge.plan, charge.rel_left = "release", None, self.RELEASE_FRAMES - 1
            agent.charge_fire = "release"
            self.stats["taken"] += 1
            self.log(f"[boss-charge] f{st.frame}: release the charge for the opponent's formation (gauge {gauge:#06x}) and charge again: "
                     f"our boss attacks (stage {b['stage']}) in {b['at'] - now} frames")
            return True
        if charge.state == "planned":
            charge.state, charge.plan = "idle", None
        if charge.state == "idle":
            charge.cool_until = max(charge.cool_until, now + 2)
        return False

    def _land(self, ram, exact=False):
        """Frames from the release until the attacks reach the current position of the opponent's player"""
        if exact:
            return self._fall(ram)
        ch = ram[MY_CHAR]
        c = self.tab._char(ch)
        if not c or not c.get("land"):
            return None
        y, x = _u16(ram, OPP_P1), _u16(ram, OPP_P1 + 2)
        key = min((k for k in c["land"] if "|" not in k),
                  key=lambda k: abs(int(k[:4], 16) - x) + abs(int(k[5:], 16) - y))
        return self.tab.land(ch, ram[MY_L], key, ram[MY_SPEED_CORR])[0]

    def frames_to(self, gauge, ch):
        """Frames of holding from the current gauge until level 2"""
        r = int((self.tab._char(ch) or {}).get("rate", STEP_RATE)) or STEP_RATE
        n = 0
        if gauge < LEVEL:
            n = math.ceil((LEVEL - gauge) / r)
            gauge = LEVEL
        return n + max(0, math.ceil((2 * LEVEL - gauge) / STEP_RATE))

    # --- every frame: called after ChargeEX and OrbCharge, before the plan (PerfectPlayer.step) ------------------------------------
    def update(self, st, agent, perfect=None, charge=None, orbc=None):
        """Decide how to press A in this frame (self.want). In normal play, also agent.charge_fire"""
        self.want = None
        if charge is None and orbc is None:
            agent.charge_fire = None
            agent.fire_hold = False
            self.sim.p2_or = 0
        self._update(st, agent, perfect, charge, orbc)
        if self.want == "hold" and self.plan_mode:
            self.sim.p2_or = FIRE              # the plan's look-aheads must hold A too
            agent.fire_hold = True
        if self.state == "idle":
            self.skip_plan = False
        elif self.skip_plan and perfect is not None:
            perfect.charge_hold = True

    def quit(self, st, frames):
        """Charging was stopped to dodge while shooting (Agent.CHARGE_QUIT): do not start charging for frames frames.
        If it was released at level 2, this attack counts as done"""
        if self.state == "hold":
            self.stats["lost"] += 1
            self.log(f"[boss-charge] f{st.frame}: stop charging to dodge (gauge {self.prev_gauge:#06x})")
            if self.boss is not None and self.prev_gauge >= 2 * LEVEL:
                self.boss["done"] = True
            self.state = "idle"
        self.want = None
        self.cool = max(self.cool, self.now + frames)

    def interrupted(self):
        """Another part (BossLure) decided the input of this frame"""
        if self.state != "idle":
            self.stats["lost"] += 1
        self.state, self.want, self.skip_plan = "idle", None, False

    def _update(self, st, agent, perfect, charge, orbc):
        ram = st.ram
        if ram is None or st.regs is None:
            return
        now = self.now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        if not (ram[0x5928] and ram[0x2528] and ram[0x597A] == 1):
            self.state, self.boss, self.watch = "idle", None, None
            return
        self._track(st, now)
        if self.watch is not None:
            self._watch(st, now)
        plan = perfect is not None and getattr(perfect, "active", None)
        self.plan_mode = bool(plan)
        if self.state == "release":
            self.rel_left -= 1
            self._press(agent, "release")
            if self.rel_left <= 0:
                self.state, self.cool = "idle", now + self.COOLDOWN
            return
        b = self.boss
        gauge, gmax = _u16(ram, GAUGE), _u16(ram, GAUGE_MAX)
        first = self._first(ram, charge)
        fever = not self.FEVER_OK and bool(ram[FEVER_ON] or _u16(ram, FEVER))
        b_ = b if self.state == "idle" and b is not None and not b["done"] and not b["returned"] and b["at"] is not None and not first else None
        if (b_ is not None and not b_.get("seen") and charge is not None and (orbc is None or orbc.want is None) and gmax >= 2 * LEVEL
                and (not fever or charge.state == "hold") and ram[MY_STATE] not in (5, 6)
                and self._take_over(st, agent, perfect, charge, b_, now, gauge, gmax, self.frames_to(0, ram[MY_CHAR]) + self.START_PAD, fever)):
            return
        other = ((charge is not None and (charge.busy() if self.state == "idle" else charge.state in ("hold", "release")))
                 or (orbc is not None and orbc.want is not None) or agent.charge_fire is not None)
        if self.state == "hold":
            self._hold(st, agent, perfect, charge, plan, b, now, gauge, gmax, other, first)
            return
        # --- start charging? ---
        if b is None or b["done"] or gmax < 2 * LEVEL:
            return
        if first and gmax < 3 * LEVEL:
            b["why"] = "the opponent's formation 12"       # firing would leave too little gauge maximum for formation 12
            if b["at"] is not None and now > b["at"] + b["len"]:
                b["done"] = True
                self.stats["too_late"] += 1
            return
        if b["at"] is None and not self.EARLY_LIST:
            return
        if b["returned"]:
            b["done"] = True
            return
        exact = b.get("exact") is not None
        land = self._land(ram, exact)
        if land is None:
            b["done"] = True
            return
        n = self.frames_to(0, ram[MY_CHAR]) + self.START_PAD
        blocked = ("another charge" if other or now < self.cool else "stunned" if ram[MY_STATE] in (5, 6) else
                   "a fever" if fever else
                   "shooting the opponent's boss" if getattr(agent, "boss_mode", False) else None)
        zako = any(ram[P.P2F + k * 0x100 + 0x28] and ram[P.P2F + k * 0x100 + 0x7B] in (1, 2, 3) for k in range(30))
        free = self.last_fire and perfect.plan_fire_done() if plan else not zako
        if b["at"] is None:
            # the list is not known yet: with free hands, start from the time at which we can release before level 3 whichever reachable attack comes
            if blocked or (plan and not free) or self.tab._own_orb(ram, perfect):
                return
            rels, need = [], []
            for s, w in LISTS.get(ram[MY_CHAR], ()):
                at = b["t0"] + self.LIST_AT + (w + 1 if w else 0)
                hit, ln = ATTACKS[ram[MY_CHAR]][s]
                ex = self._exact(ram[MY_CHAR], s)
                if ex is not None:
                    rels.append(at + ex - self._fall(ram))
                    need.append(rels[-1] - n)
                elif now + n <= at + ln + self.TAIL - land:
                    rels.append(at + hit - land)
            if not free and not (need and now >= min(need)):
                return                             # with zako on the field, only when waiting would be too late for an EXACT attack
            if not rels or now < max(rels) - n - (self.HOLD_FULL if gmax >= 3 * LEVEL else self.HOLD_EXTRA):
                return
            self.state, self.t0, self.prev_gauge = "hold", now, 0
            self.stats["started"] += 1
            self.stats["early"] += 1
            self.log(f"[boss-charge] f{st.frame}: start charging (character {ram[MY_CHAR]}, gauge max {gmax:#06x}) {now - b['t0']} "
                     f"frames after we sent the boss, before its attack is known; level 2 in {n}")
            self._press(agent, "hold")
            if charge is not None and not first:
                charge.cool_until = max(charge.cool_until, now + self.COOLDOWN)
            return
        rel = b["at"] + b["hit"] - land
        last = b["at"] + b["len"] + self.TAIL - land
        if now + n > last:
            b["done"] = True
            self.stats["plan" if b.get("why") == "plan" else "orb" if b.get("why") == "orb" else "too_late"] += 1
            self.log(f"[boss-charge] f{st.frame}: not used for this attack (stage {b['stage']}): the extra attacks would arrive "
                     f"{now + n + land - b['at']} frames into it, it lasts {b['len']}"
                     + (f"; blocked by {b['why']}" if b.get("why") else ""))
            return
        if now < rel - n - self.EARLY:
            return
        if now < rel - n and not free:
            return
        if blocked:
            b["why"] = blocked
            return
        if self.tab._own_orb(ram, perfect):
            b["why"] = "orb"
            return
        if plan and not perfect.plan_fire_done():
            t = getattr(perfect.active[2], "frame", None)
            sh = plan_shots(perfect.active[2], t) if t is not None else []
            wait = max(f for _i, f in sh) - t if sh else 0
            b["why"] = "plan"
            if self.PLAN_FIRST or (sh and now + wait + n <= (rel + self.EXACT_TOL if exact else last)):
                return                             # wait for the last shot
            self._stop_plan(st, perfect)
        self.state, self.t0, self.prev_gauge = "hold", now, 0
        b["why"] = None
        self.stats["started"] += 1
        self.log(f"[boss-charge] f{st.frame}: start charging (character {ram[MY_CHAR]}, gauge max {gmax:#06x}): our boss attacks "
                 f"(stage {b['stage']}) in {b['at'] - now} frames; level 2 in {n}, release at +{max(n, rel - now)}, land {land}")
        self._press(agent, "hold")
        if charge is not None and not first:
            charge.cool_until = max(charge.cool_until, now + self.COOLDOWN)

    # --- internal ---------------------------------------------------------------------------------------------
    def _press(self, agent, w):
        self.want = w
        if not self.plan_mode:
            agent.charge_fire = w

    def _stop_plan(self, st, perfect):
        self.stats["plans_stopped"] += 1
        try:
            perfect._finish(False, "boss charge: stop the plan to charge a level-2 shot for our boss's attack")
        except Exception:
            perfect.active = None
        self.plan_mode, self.skip_plan = False, True

    def _release(self, st, agent, gauge, why):
        lv = gauge // LEVEL
        self.log(f"[boss-charge] f{st.frame}: release at level {lv} (gauge {gauge:#06x}): {why}")
        if self.boss is not None:
            self.boss["done"] = True
        if lv >= 2:
            self.stats["fired"] += 1
            ram = st.ram
            # when released before the attack is known, "at" is None and there is no "len" yet (_watch fills them in once it is known)
            self.watch = {"rel": self.now, "at": self.boss["at"] if self.boss else None, "len": self.boss.get("len", 0) if self.boss else 0,
                          "exact": self.boss.get("exact") if self.boss and not self.boss["returned"] else None,
                          "old": {i for i in range(30) if ram[i * 0x100 + 0x28] and ram[i * 0x100 + 0x7B] == 12}}
        else:
            self.stats["cancelled"] += 1
        self.state, self.rel_left = "release", self.RELEASE_FRAMES - 1
        self._press(agent, "release")

    def _hold(self, st, agent, perfect, charge, plan, b, now, gauge, gmax, other, first=False):
        ram = st.ram
        if other or (gauge < self.prev_gauge and now - self.t0 > 2):
            self.stats["lost"] += 1
            self.stats["given"] += bool(other and first)
            self.log(f"[boss-charge] f{st.frame}: "
                     f"{'the charge for formation 12 takes over' if other and first else 'another charge takes over' if other else 'the charge was lost'} "
                     f"(gauge {self.prev_gauge:#06x} -> {gauge:#06x}): stop")
            self.state, self.cool = "idle", now + self.COOLDOWN
            if b is not None:
                b["done"] = True
            return
        self.prev_gauge = gauge
        if charge is not None and not first:
            charge.cool_until = max(charge.cool_until, now + self.COOLDOWN)     # ChargeEX does not start while we charge
        lv = gauge // LEVEL
        if b is None or b["returned"]:
            self._release(st, agent, gauge, "our boss was returned or is gone")
            return
        if self.tab._own_orb(ram, perfect) and lv < 2:
            self._release(st, agent, gauge, "an orb comes on our own field, and it comes first")
            return
        if first and gmax < 3 * LEVEL and not plan:
            # while charging, we learned that formation 12 comes next: firing would leave too little gauge maximum for it
            if lv < 2:
                self._release(st, agent, gauge, "keep the gauge maximum for the opponent's formation 12")
                return
            if now - b.setdefault("ready12", now) < self.HOLD_EXTRA:
                self._press(agent, "hold")             # ChargeEX gets this gauge when it starts charging
                return
        n = self.frames_to(gauge, ram[MY_CHAR])
        exact = b.get("exact") is not None
        land = self._land(ram, exact) or 0
        if b["at"] is None:
            rel = now + 999                    # the list is not known yet
        else:
            rel = b["at"] + b["hit"] - land
            if lv < 2 and not b.get("ok"):
                if now + n + 1 > b["at"] + b["len"] + self.TAIL - land:
                    self.stats["too_late"] += 1
                    self._release(st, agent, gauge, f"cannot reach this attack (stage {b['stage']})")
                    return
                b["ok"] = True                 # keep the charge even if a stagger brings the attack forward later
        early = "before our boss's attack is known" if b["at"] is None else f"{rel - now} frames early"
        if plan:
            # can we release before the next shot of the plan?
            ctl = perfect.active[2]
            t = getattr(ctl, "frame", None)
            sh = plan_shots(ctl, t) if t is not None else []
            if sh:
                left = min(f for _i, f in sh) - t - (45 if isinstance(ctl, P.TimedController) else 0) - self.SHOT_MARGIN
                if lv >= 2 and left <= 1 and exact and rel - now > self.EXACT_TOL and not self.PLAN_FIRST:
                    self._stop_plan(st, perfect)
                elif lv >= 2 and left <= 1:
                    self._release(st, agent, gauge, f"the plan shoots next ({early})")
                    return
                if lv < 2 and n + 1 > left:
                    if self.PLAN_FIRST:
                        self._release(st, agent, gauge, "the plan shoots before level 2")
                        return
                    self._stop_plan(st, perfect)
        if lv >= 2:
            if gmax >= 3 * LEVEL and gauge >= 3 * LEVEL - self.NEAR_LEVEL3:
                self._release(st, agent, gauge, f"level 3 is near ({early})")
                return
            if now >= rel:
                zako = any(ram[P.P2F + k * 0x100 + 0x28] and ram[P.P2F + k * 0x100 + 0x7B] in (1, 2, 3) for k in range(30))
                ok = not (self.plan_mode and zako)
                b.setdefault("ready", now)
                if not ok and now - b["ready"] < (self.EXACT_TOL if exact else self.CHECK_WAIT):
                    if now - self.last_check >= self.CHECK_EVERY:
                        self.last_check = now
                        ok = self._harmless(st)
                else:
                    ok = True
                if ok:
                    self._release(st, agent, gauge, f"arrives about {now + land - b['at']} frames into our boss's attack (stage {b['stage']})")
                    return
        self._press(agent, "hold")

    def _harmless(self, st):
        """Whether releasing now adds no zako lost outside the blasts (came - destroyed by blasts - left), compared with holding on"""
        def lost(bits):
            self.stats["sims"] += 1
            if not self.sim.predict_run(st.ram, st.regs, self.CHECK_T, kinds=(), p2_input=[bits] * self.CHECK_T):
                return None
            m = bytes(self.sim.u.mem_read(0x10D509, 7))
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

    def _watch(self, st, now):
        """After the release: watch when an extra attack with hit detection comes near the opponent's player"""
        w, ram = self.watch, st.ram
        py, px = _u16(ram, OPP_P1), _u16(ram, OPP_P1 + 2)
        if self.boss is not None and self.boss.get("seen"):
            w["at"], w["len"] = self.boss["at"], self.boss["len"]
        t = fell = None
        for i in range(30):
            o = i * 0x100
            ex = ram[o + 0x28] and ram[o + 0x7B] == 12
            if i in w["old"]:
                if not ex:
                    w["old"].discard(i)
            elif ex and ram[o + 0x96] and ram[o + 0x34]:
                if _u16(ram, o) <= py + 0x1000:
                    fell = now
                if abs(_u16(ram, o) - py) <= 0x1000 and abs(_u16(ram, o + 2) - px) <= 0x1800:
                    t = now
        if fell is not None and w["exact"] is not None and w["at"] is not None:
            d = fell - w["at"]
            self.exact.append(d - w["exact"])
            self.log(f"[boss-charge] f{st.frame}: the first extra attack fell to the height of the opponent's player {fell - w['rel']} frames "
                     f"after the release, {d:+d} frames into our boss's attack (aimed at {w['exact']:+d})")
            w["exact"] = None
        if t is None and now - w["rel"] < 260:
            return
        self.watch = None
        d = None if t is None or w["at"] is None else t - w["at"]
        self.reach.append(d)
        self.stats["in_attack"] += d is not None and 0 <= d <= w["len"] + self.TAIL
        self.log(f"[boss-charge] f{st.frame}: the extra attacks " + ("did not come near the opponent's player" if t is None else
                 f"came near the opponent's player {t - w['rel']} frames after the release"
                 + ("" if d is None else f", {d:+d} frames into our boss's attack (it lasts {w['len']})")))

    def filter(self, bits, plan_mode):
        """Decide the A to send (called after the plan / normal play)"""
        if self.want is not None:
            self.sim.p2_or = 0
        if self.want == "hold":
            bits |= FIRE
        elif self.want == "release":
            bits &= ~FIRE
        self.last_fire = bool(bits & FIRE)
        return bits

    def summary(self):
        return dict(self.stats, reach=self.reach, exact=self.exact)
