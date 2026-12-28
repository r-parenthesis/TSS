"""
Twinkle Star Sprites  Hold a level-1 charge in orb formations, shoot a zako near the orb, and detonate the orb with its blast
(ORB_CHARGE. Off with --no-orb-charge. 2026-12-20)

The orb is not destroyed by shots, only by blasts or bombs. A level-1 charged shot counts as a shot, and a zako it hits
gives a blast, so destroying a zako near the orb detonates the orb with that blast and the fever starts. Released at level 1,
it sends no extra attack and does not lower the gauge's maximum. Bombs are not used (as before, only in danger).

Of the 40 orbs on 2P's side in 7 records, the 7 missed were all ones where the plan was stopped for danger or the reaper and
the rest of the time was not enough to reach the orb. In a brute-force search with the simulator, with a level-1 charge ready
when normal play resumed, every character detonated 3 to 5 of the 7 without being hit (normal shots: 1. Starting to charge
after resuming is often too late).

How it works:
  - Orb formation: when the next formation is chosen ($10D509 changes; the warning starts), if the orb preparation
    ($10D240 = 1) is set and an orb comes in this formation (PerfectPlayer.orb_k is not None), it is an orb formation. The orb
    comes 124 to 320F after that (40 in the records. The formation starts about 175F later).
  - When used: in an orb formation, from when its zako come until the orb comes, and while the orb is on the field (not in
    fever). Not used when the gauge's maximum does not reach level 1, or when the charged extra attack (tss_charge.ChargeEX)
    is charging or about to.
  - During a plan: if the plan has no shots left (PerfectPlayer.plan_fire_done), hold A (charge from the plan's last shot;
    the plan's moves do not change). Release when the plan fires next.
  - Stop a plan that is bound to fail (PLAN_STOP. Off with --no-orb-plan-stop. 2026-12-26): with no shots left in the plan and
    the orb on the field, look ahead every STOP_EVERY frames what happens if the plan just goes on. If neither the perfect nor
    the orb is reached (the chain ends), stop the plan at once and go on to detonating the orb as in "normal play" below
    (before, this waited until the plan itself judged that it had failed, and by then the orb could be out of reach).
  - Normal play: hold A without firing shots (agent.charge_fire = "hold"; dodging stays as it is). But while zako clearing
    (tss_zako_paths.ZakoClear) aims at a zako whose chain also takes the orb (agent.clear_orb), leave it to that.
    Once it has aimed at one, agent.clear_orb stays on until the formation is over. After a plan was stopped by the check above,
    leave it to clearing only while it aims at one now (agent.clear_orb_now), and charge again when it no longer does.
  - Release: with the orb on the field and the gauge at level 1 or more, every NOW_EVERY frames, look ahead a release now and
    release if the orb is destroyed within KILL_WITHIN frames with no hit for SAFE_AFTER frames after that. While waiting, the
    goal position is the one that destroys it soonest among a coarse (X, Y) grid of candidates, GOAL_PER_FRAME looked ahead
    per frame (move there and release when aligned) (the normal-play goal agent.goal; dodging comes first).
  - With no chance before just below level 2 (GUARD), release at level 1 and charge again (the maximum is not lowered).
    During a plan, wait until the lookahead shows a release now loses no zako outside the plan (does not break the perfect)
    (up to GUARD).
  - When no longer needed (the orb was destroyed or escaped, the formation changed, etc.), release. During a plan, wait for a
    time when no zako is lost, as above.
  - Do not release if other blasts destroy it: look ahead holding and staying for BASE_H frames (every BASE_EVERY frames), and
    if the orb is expected to go by the plan's chain etc., wait without releasing (an early release detonates it with fewer
    hits and the fever is shorter). Waiting until the expected escape before releasing (LATE_WINDOW = 75) did not raise the
    hits, as no normal shots are fired while holding, and more orbs escaped (31 of 40 -> not used).

Test (2026-12-20. 40 orbs on 2P's side in 7 records. Free play from the start of the warning to 1600F after the orb's outcome.
1P uses the recorded input):
  - Orbs: 33 destroyed, 7 escaped (without this: 30, 10). Fever frames 36918 (31826). Hits taken 0 (0)
  - 1P's K.O. came earlier in 12 scenes and later in 5 (2440F earlier in total; one more scene reached a K.O.)
  - Perfects 50 (55). Since it holds without firing normal shots, the total hits were 1058 (1238)
  - --no-orb-plan-hold (do not hold during a plan): orbs 31 / 9, perfects 54, K.O. 780F earlier
  - Remaining issue: when a level-1 charge that is no longer needed is released, Yan's charged shot comes out about 44F after
    the release and stays for 100F or more, rising slowly. Released right after the orb went by the plan's chain or escaped,
    it destroyed zako of the next formation and broke the perfect twice (of the 40, 3 releases were at level 1 or more).
    Choosing the release position and time by lookahead did not work, because the next formation is not decided yet and the
    later moves differ from the lookahead.

Test of stopping a plan bound to fail (PLAN_STOP) (2026-12-26. All 71 formations in which an orb came to 2P in the last 4 test
plays x 3 start frames = 211 runs (2 could not run). Free play for 700F from the start of the warning. 1P uses the recorded
input. In brackets: the version without PLAN_STOP):
  - Orbs: 188 destroyed, 17 escaped (175, 27). Fever frames 60690 (56964). 1P's K.O. 114 (109)
  - Perfects 179 (181). Hits taken 0 (0). Bombs 2 (5)
  - Plans were stopped 44 times. In a check that let the plans go on instead, all 32 judged as bound to fail did fail

Usage: tss_p2_agent.py uses it by default (--no-orb-charge stops it. --no-orb-plan-hold: do not hold during a plan.
--no-orb-plan-stop: do not stop a plan bound to fail).
Log: "[orb-charge] ...". At the end of a match, "[agent] orb charge: {...}".
"""
import struct
import time

import tss_perfect as P

S2 = 0xD000                 # 2P's work area (offset from the start of RAM $100000)
GAUGE, GAUGE_MAX = 0xD088, 0xD08A
LIFE, LIFE1 = 0xD014, 0xC014    # 2P's and 1P's life
FEVER = 0xD252              # fever time left (non-zero: in fever)
FIRE = 16
OWN_SHOTS = P.SHOT_OBJS + (0x105D00,)      # 2P's normal shots and the level-1 charged shot


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


class _Stop(Exception):
    pass


class _Probe(P.PlanController):
    """Lookahead control. now: release A on the first frame; hold: never release and stay; otherwise move to (gx, gy)
    holding A and release when the gauge is at level 1 or more and the position matches (at GUARD, release even if it
    does not). After the release, stay (dodging zako)"""
    TOL = 0x180

    def __init__(self, sim, gx=None, gy=None, now=False, hold=False):
        super().__init__(sim, [], None, avoid=True)
        self.gx, self.gy, self.now, self.hold_only, self.rel = gx, gy, now, hold, None

    def __call__(self, _t):
        self.frame += 1
        t = self.frame
        py, px = struct.unpack(">HH", bytes(self.sim.u.mem_read(0x105900, 4)))
        if self.hold_only:
            return self._move_bits(t, px, py, px, py) | FIRE
        if self.rel is not None or self.now:
            if self.rel is None:
                self.rel = t
            return self._move_bits(t, px, py, px, py)
        bits = self._move_bits(t, px, py, self.gx, self.gy)
        g = struct.unpack(">H", bytes(self.sim.u.mem_read(0x100000 + GAUGE, 2)))[0]
        near = abs(px - self.gx) <= self.TOL and (self.gy is None or abs(py - self.gy) <= self.TOL)
        if (g >= OrbCharge.LEVEL1 and near) or g >= OrbCharge.GUARD:
            self.rel = t
            return bits
        return bits | FIRE


class OrbCharge:
    LEVEL1 = 0x1000           # level 1
    GUARD = 0x1F80            # just below level 2 ($2000). Release by here
    KILL_WITHIN = 100         # the orb must be destroyed within this many frames after the release
    SAFE_AFTER = 60           # and no hit for this many frames after that
    NOW_EVERY = 3             # interval (frames) for checking whether to release now
    GOAL_PER_FRAME = 1        # goal-position candidates looked ahead per frame
    GOAL_KEEP = 45            # frames a chosen goal position is used (candidates are rechecked meanwhile)
    BASE_EVERY = 12           # redo the lookahead of holding and staying (orb destroyed or escaping) every this many frames
    BASE_H = 360              # frames of that lookahead
    LATE_WINDOW = None        # do not release yet while the orb's expected escape is further than this (None: do not wait. With 75,
                              # no normal shots are fired while holding, so the hits did not grow and more orbs escaped)
    AFTER_RELEASE = 30        # after an aimed release, do not charge again for this many frames (wait for the orb to go)
    HARMLESS_T = 40           # frames looked ahead to see if a release during a plan is harmless (no zako lost)
    BUDGET = 0.010            # if this much time (s) has passed this frame (since update), leave the goal lookahead to the next frame
    XS = tuple(range(0x9800, 0xD001, 0x800))
    YS = (None, 0x7000)
    PLAN_HOLD = True          # keep holding after the plan's last shot during a plan too (off with --no-orb-plan-hold)
    PLAN_STOP = True          # meanwhile, if the lookahead shows the plan is bound to fail, stop it and detonate (off with --no-orb-plan-stop)
    STOP_EVERY = 6            # interval (frames) for checking that
    STOP_H = 240              # frames of that lookahead (it is mostly decided, and ends, much earlier)
    STOP_QUIET = 10           # with neither blasts nor our own shots for this many frames, the chain is over (a shot just fired may
                              # not be an object yet)

    def __init__(self, sim, log=print):
        self.sim, self.log = sim, log
        self.sc = None            # current formation number ($10D509)
        self.orb_form = False     # an orb comes in the current formation
        self.orb_slot = None      # slot of the orb on the field
        self.holding = False      # whether this held A on the previous frame
        self.mode = None          # while holding: "plan" (during a plan) / "play" (normal play)
        self.want = None          # A on this frame: None (untouched) / "hold" / "release"
        self.goal = None          # (X, Y, until) goal position in normal play
        self.cands, self.cres = [], []
        self.last_now = -99
        self.quit_until = 0       # until when not to charge after it was stopped to dodge (quit)
        self.released_at = None   # frame of the aimed release
        self.agent = None
        self.base = None          # (frame checked, expected frame destroyed by other blasts, expected escape frame, orb slot)
        self.stop_at = None       # (plan, last frame its outcome was checked)
        self.stopped = False      # stopped a plan bound to fail and is trying to detonate the orb (until the orb is gone)
        self.stats = {"formations": 0, "hold_frames": 0, "plan_hold_frames": 0, "aimed_releases": 0, "orb_by_release": 0,
                      "orb_killed": 0, "orb_escaped": 0, "guard_releases": 0, "plan_waits": 0, "natural_waits": 0, "late_waits": 0,
                      "plans_checked": 0, "plans_stopped": 0, "sims": 0}

    # --- every frame: call after ChargeEX and before the plan (PerfectPlayer.step) ------------------------------
    def update(self, st, agent, perfect=None, charge=None):
        """Decide A on this frame (self.want). In normal play, also set agent.charge_fire.
        When holding during a plan, the plan's lookahead holds too (the simulator's p2_or and agent.fire_hold;
        filter resets them)"""
        self.agent = agent
        if self.sim is not None:
            self.sim.p2_or = 0
        agent.fire_hold = False
        self._update(st, agent, perfect, charge)
        if self.want == "hold" and self.mode == "plan" and self.sim is not None:
            self.sim.p2_or = FIRE
            agent.fire_hold = True

    def _update(self, st, agent, perfect, charge):
        ram = st.ram
        self.want = None
        self.t0 = time.time()
        if charge is None:
            agent.charge_fire = None      # without ChargeEX (with it, its update decides this every frame)
        if ram is None or self.sim is None:
            return
        now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        self.now = now
        in_round = ram[0x5928] != 0 and ram[0x597A] == 1
        sc = ram[S2 + 0x509]
        if sc != self.sc:
            self.sc = sc
            if sc != 0xFF:
                orb = (ram[S2 + 0x240], ram[S2 + 0x241])
                if perfect is not None and hasattr(perfect, "orb_k"):
                    k = perfect.orb_k(sc, orb)
                else:
                    k = orb[1] if orb[0] == 1 else None
                self.orb_form = k is not None
                self.goal = None
                if self.orb_form:
                    self.stats["formations"] += 1
                    self.log(f"[orb-charge] f{st.frame}: formation {sc}: an orb comes (orb-marked zako #{k + 1}) — "
                             f"hold a level-1 charge after the plan's last shot / in normal play")
        slots = [k for k in range(30) if ram[P.P2F + k * 0x100 + 0x28] and ram[P.P2F + k * 0x100 + 0x7B] == 3]
        prev_slot, self.orb_slot = self.orb_slot, (slots[0] if slots else None)
        fever = _u16(ram, FEVER) != 0
        if prev_slot is not None and self.orb_slot is None:
            # the orb was destroyed (the fever started) or escaped
            if fever or (ram[P.P2F + prev_slot * 0x100 + 0x28] and ram[P.P2F + prev_slot * 0x100 + 0x7B] == 4):
                self.stats["orb_killed"] += 1
                ours = self.released_at is not None and 0 <= now - self.released_at <= self.KILL_WITHIN
                if ours:
                    self.stats["orb_by_release"] += 1
                self.log(f"[orb-charge] f{st.frame}: the orb was destroyed (the fever starts)"
                         + (f" {now - self.released_at} frames after the level-1 release" if ours else ""))
            else:
                self.stats["orb_escaped"] += 1
                self.log(f"[orb-charge] f{st.frame}: the orb escaped")
            self.released_at = None
            self.stopped = False
        gauge, gmax = _u16(ram, GAUGE), _u16(ram, GAUGE_MAX)
        # the orb has not come yet: its preparation ($10D240) is set when the warning starts, and the formation starts later
        # (about 175F later in the records). Do not charge before the formation's zako come (the charge would be released
        # just below level 2, and a release when the plan starts may hit a zako that just came and break the perfect)
        zako = any(ram[P.P2F + k * 0x100 + 0x28] and ram[P.P2F + k * 0x100 + 0x7B] in (1, 2) for k in range(30))
        pending = self.orb_form and ram[S2 + 0x240] == 1 and zako
        use = (in_round and not fever and (self.orb_slot is not None or pending) and gmax >= self.LEVEL1
               and ram[0x5940] not in (5, 6) and not (charge is not None and charge.busy()))
        plan = perfect is not None and getattr(perfect, "active", None)
        if now < self.quit_until:
            self.holding, self.mode = False, None      # charging has just been stopped to dodge (quit)
            return
        if charge is not None and charge.busy():
            self.holding = False          # ChargeEX decides A (if we were holding, it uses that charge as it is)
            return
        if not use:
            if self.holding:
                self._stop(st, agent, plan, gauge, "not needed any more")
            return
        if plan:
            if not (self.PLAN_HOLD and hasattr(perfect, "plan_fire_done") and perfect.plan_fire_done()):
                if self.holding:
                    self._stop(st, agent, plan, gauge, "the plan shoots again", force=True)
                return
            if not self._plan_lost(st, perfect, now):
                self._hold("plan")
                self.stats["plan_hold_frames"] += 1
                return
            plan = None                   # stopped the plan bound to fail: from this frame on, detonate as in normal play
            agent.clear_orb_now = False   # (clearing has not picked a target in this formation yet)
        if getattr(agent, "clear_orb_now" if self.stopped else "clear_orb", False):
            # zako clearing aims at a zako whose chain also takes the orb: leave it to that (release if holding)
            if self.holding:
                self._stop(st, agent, plan, gauge, "zako clearing aims at a zako whose chain takes the orb")
            return
        if self.released_at is not None and 0 <= now - self.released_at < self.AFTER_RELEASE:
            self.mode = None              # right after an aimed release: wait for the orb to go (normal firing)
            return
        self.mode = "play"
        if gauge >= self.GUARD:
            self.stats["guard_releases"] += 1
            self.log(f"[orb-charge] f{st.frame}: gauge {gauge:#06x}: release at level 1 before level 2 and charge again")
            self._release(agent)
            return
        if self.orb_slot is not None and gauge >= self.LEVEL1 and now - self.last_now >= self.NOW_EVERY:
            self.last_now = now
            # holding and staying (looked ahead again every BASE_EVERY frames): if other blasts destroy the orb, do not release
            # (the more chain hits, the longer the fever; an early release detonates it with fewer hits). If the escape is
            # more than LATE_WINDOW frames away, do not release yet (release as late as possible, after the hits grow)
            if self.base is None or now - self.base[0] >= self.BASE_EVERY or self.base[3] != self.orb_slot:
                self.base = self._baseline(st, now)
            _, bk, be, _ = self.base
            if bk is not None:
                self.stats["natural_waits"] += 1
                self._hold("play")
                agent.charge_fire = "hold"
                self.stats["hold_frames"] += 1
                return
            if self.LATE_WINDOW is not None and be is not None and be - now > self.LATE_WINDOW:
                self.stats["late_waits"] += 1
                self._hold("play")
                agent.charge_fire = "hold"
                self.stats["hold_frames"] += 1
                return
            r = self._run(st, _Probe(self.sim, now=True))
            if r["kill"] is not None and r["hurt"] is None:
                self.stats["aimed_releases"] += 1
                self.released_at = now
                self.log(f"[orb-charge] f{st.frame}: release now (gauge {gauge:#06x}): the orb is predicted to be destroyed "
                         f"{r['kill']} frames later, no hit for {self.SAFE_AFTER} frames after that")
                self._release(agent)
                return
        self._hold("play")
        agent.charge_fire = "hold"
        self.stats["hold_frames"] += 1

    def quit(self, st, frames):
        """Charging was stopped to dodge while shooting (Agent.CHARGE_QUIT): do not charge for frames frames"""
        if self.want == "hold" and st.ram is not None and _u16(st.ram, GAUGE) >= self.LEVEL1:
            self.released_at = self.now
        self.quit_until = self.now + frames
        self.want, self.mode, self.holding = None, None, False

    def goal_for(self, st):
        """Goal position (X, Y, "orb") in normal play, or None. The lookahead that picks it also advances here, a little at a time"""
        if self.mode != "play" or self.want != "hold" or self.orb_slot is None or st.ram is None:
            self.cands, self.cres = [], []
            return None
        if not self.cands:
            self.cands = [(x, y) for x in self.XS for y in self.YS]
            self.cres = []
        n = 0
        while self.cands and n < self.GOAL_PER_FRAME and time.time() - self.t0 < self.BUDGET:
            gx, gy = self.cands.pop(0)
            r = self._run(st, _Probe(self.sim, gx, gy))
            n += 1
            if r["kill"] is not None and r["hurt"] is None:
                self.cres.append((r["kill"], gx, gy))
            if not self.cands:
                if self.cres:
                    k, gx_, gy_ = min(self.cres, key=lambda c: c[0])
                    self.goal = (gx_, gy_, self.now + self.GOAL_KEEP)
                elif self.goal is not None and self.goal[2] < self.now:
                    self.goal = None
        if self.goal is None or self.goal[2] < self.now:
            return None
        return (self.goal[0], st.y if self.goal[1] is None else self.goal[1], "orb")

    def filter(self, bits, plan_mode):
        """Decide the A to send. plan_mode: whether this frame's input is the plan's (returned by PerfectPlayer.step).
        Holding in normal play is already set by agent.charge_fire, so leave it. If the plan ended after update (decided
        to hold as "plan" but normal play ran), keep holding; if a plan started ("play" but a plan ran), release"""
        if self.sim is not None:
            self.sim.p2_or = 0
        if getattr(self, "agent", None) is not None:
            self.agent.fire_hold = False
        if self.want == "hold":
            if plan_mode and self.mode == "play":
                self.holding = False
                return bits & ~FIRE
            self.holding = True
            return bits | FIRE if (plan_mode or self.mode == "plan") else bits
        if self.want == "release":
            self.holding = False
            return bits & ~FIRE
        return bits

    # --- internals ---------------------------------------------------------------------------------------
    def _plan_lost(self, st, perfect, now):
        """Stop a plan that is bound to fail (True if stopped). Called when the plan has no shots left. With the orb on the field,
        look ahead every STOP_EVERY frames what happens if it just goes on, and stop if neither the perfect nor the orb is reached"""
        if not self.PLAN_STOP or self.orb_slot is None:
            return False
        if self.stop_at is not None and self.stop_at[0] is perfect.active and 0 <= now - self.stop_at[1] < self.STOP_EVERY:
            return False
        self.stop_at = (perfect.active, now)
        self.stats["plans_checked"] += 1
        res, n = self._plan_result(st, perfect)
        if res != "lost":
            return False
        self.stats["plans_stopped"] += 1
        self.stopped = True
        perfect._finish(False, f"orb check at f{st.frame}: no shots left in the plan, and neither the perfect nor the orb is "
                               f"predicted (the chain ends within {n} frames): stop the plan and detonate the orb")
        return True

    def _plan_result(self, st, perfect):
        """Look ahead the plan just going on (holding A). (result, its frame). Results: "orb" (the orb is destroyed) / "perfect" /
        "lost" (the formation or the chain ends with neither) / "hit" (hit) / "ko" (1P is K.O.'d. 1P's input is unknown, and 1P
        mostly dodges in reality, so nothing is decided from there) / None (undecided within STOP_H frames)"""
        slot, life0 = self.orb_slot, st.ram[LIFE]
        fn = perfect.rest_inputs(st, self.sim, FIRE)
        res, quiet = [None, 0], [0]

        def end(what, i):
            res[:] = what, i
            raise _Stop()

        def inp(i):
            m = self.sim.u.mem_read
            w = m(0x100000 + S2, 0x510)
            blk = m(0x100000 + P.P2F, 30 * 0x100)
            if w[0x14] < life0:
                end("hit", i)
            if w[0x252] or w[0x253] or (blk[slot * 0x100 + 0x28] and blk[slot * 0x100 + 0x7B] == 4):
                end("orb", i)
            if m(0x100000 + LIFE1, 1)[0] == 0:
                end("ko", i)
            if w[0x50A] != 0 and not P.zako_mask(blk, 0):
                end("perfect" if w[0x50E] and w[0x50F] + 1 == w[0x50E] else "lost", i)
            if (any(blk[k + 0x28] and blk[k + 0x7B] == 0 for k in range(0, 30 * 0x100, 0x100))
                    or any(m(a + 0x28, 1)[0] for a in OWN_SHOTS)):
                quiet[0] = 0
            else:
                quiet[0] += 1
                if quiet[0] >= self.STOP_QUIET:
                    end("lost", i)
            return fn(i)
        self.stats["sims"] += 1
        try:
            P.run_quiet(self.sim, st.ram, st.regs, self.STOP_H, inp)
        except _Stop:
            pass
        return res

    def _hold(self, mode):
        self.mode = mode
        self.want = "hold"

    def _release(self, agent):
        self.want = "release"
        self.mode = None
        agent.charge_fire = "release"

    def _stop(self, st, agent, plan, gauge, why, force=False):
        """Stop holding. During a plan at level 1 or more, wait until a release now loses no zako outside the plan (up to GUARD)"""
        if plan and gauge >= self.LEVEL1 and not force and gauge < self.GUARD and not self._harmless(st):
            self.stats["plan_waits"] += 1
            self._hold("plan")
            return
        self.log(f"[orb-charge] f{st.frame}: release (gauge {gauge:#06x}): {why}")
        self.want = "release"
        self.mode = None
        if not plan:
            agent.charge_fire = "release"

    def _harmless(self, st):
        """Whether releasing now, compared with holding, loses no more zako outside the explosions (came - by explosion - alive)"""
        def lost(p2):
            out = {}

            def inp(i):
                if i == self.HARMLESS_T:
                    rd = self.sim.u.mem_read
                    came, chain = rd(0x100000 + S2 + 0x50E, 2)
                    out["lost"] = came - chain - len(P.mask_slots(P.zako_mask(rd(0x100000 + P.P2F, 30 * 0x100), 0)))
                    raise _Stop()
                return p2(i)
            self.stats["sims"] += 1
            try:
                P.run_quiet(self.sim, st.ram, st.regs, self.HARMLESS_T + 1, inp)
            except _Stop:
                pass
            return out.get("lost")
        a = lost(lambda i: 0)
        b = lost(lambda i: FIRE)
        return a is not None and a == b

    def _run(self, st, ctl):
        """Look ahead with ctl and return the frame the orb was destroyed (kill) and the frame of a hit (hurt) (both from ctl's frame 1)"""
        life0 = st.ram[LIFE]
        slot = self.orb_slot
        res = {"kill": None, "hurt": None}
        horizon = self.KILL_WITHIN + self.SAFE_AFTER + 60

        def inp(i):
            m = self.sim.u.mem_read
            if res["hurt"] is None and m(0x100000 + LIFE, 1)[0] < life0:
                res["hurt"] = i
                raise _Stop()
            if res["kill"] is None:
                if (m(0x100000 + FEVER, 2) != b"\0\0"
                        or (slot is not None and m(0x100000 + P.P2F + slot * 0x100 + 0x7B, 1)[0] == 4)):
                    res["kill"] = i
                elif (i - ctl.rel > self.KILL_WITHIN) if ctl.rel is not None else (i > self.KILL_WITHIN + 40):
                    raise _Stop()
            elif i >= res["kill"] + self.SAFE_AFTER:
                raise _Stop()
            return ctl(i)
        self.stats["sims"] += 1
        try:
            P.run_quiet(self.sim, st.ram, st.regs, horizon, inp)
        except _Stop:
            pass
        if res["kill"] is not None and (ctl.rel is None or res["kill"] < ctl.rel):
            res["kill"] = None            # destroyed before the release (other blasts): not thanks to the release
        return res

    def _baseline(self, st, now):
        """Expected frames the orb is destroyed (kill) / escapes (esc) when holding and staying (both absolute, from now;
        None if not within BASE_H frames)"""
        slot = self.orb_slot
        ctl = _Probe(self.sim, hold=True)
        res = {"kill": None, "esc": None}

        def inp(i):
            m = self.sim.u.mem_read
            o = 0x100000 + P.P2F + slot * 0x100
            act, kind = m(o + 0x28, 1)[0], m(o + 0x7B, 1)[0]
            if m(0x100000 + FEVER, 2) != b"\0\0" or (act and kind == 4):
                res["kill"] = now + i - 1
                raise _Stop()
            if not act or kind != 3:
                res["esc"] = now + i - 1
                raise _Stop()
            return ctl(i)
        self.stats["sims"] += 1
        try:
            P.run_quiet(self.sim, st.ram, st.regs, self.BASE_H, inp)
        except _Stop:
            pass
        return (now, res["kill"], res["esc"], slot)

    def summary(self):
        return dict(self.stats)
