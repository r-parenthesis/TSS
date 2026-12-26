"""
Twinkle Star Sprites  Lure the reverse attacks returned by the opponent into zako blasts, destroy 3 of them, and send a boss attack
(BOSS_LURE; off with --no-boss-lure. 2026-12-22)

Destroying 3 reverse attacks by blasts within one chain turns the third one into a boss attack (while our boss is not out;
chapter 2 of docs/attacks.md. The count is $10D8F3; it returns to 0 when the chain ends, and those destroyed by shots do not
count). When the opponent destroys 3 or more of our normal attacks in a chain, 3 or more reverse attacks come back: a chance to
send a boss attack.

A reverse attack flies toward our position at the moment it leaves the opponent's field (X plus a random +-Hit count x 4 dots).
So we steer its path by our position, and choose where and when to shoot so that a zako chain happens on its way.

How it works:
  - When: our boss is not out, and the returned reverse attacks (on the field and in the queue of attacks the opponent sends)
    plus those already destroyed in the current chain ($10D8F3) are NEED (3) or more. While the opponent's chain is running,
    our normal attacks on the opponent's field are counted too (EARLY: they may come back). Not used while an extra attack is
    being charged (tss_charge.ChargeEX).
  - Search: random moves "go to (X1, Y1), from some time on to (X2, Y2), and from some time on shoot until a chain starts" are
    tried in the simulator (up to PER_FRAME per frame; after TIME_NEXT seconds the next one waits for the next frame). Moves
    that destroyed 1 or more reverse attacks are kept, and slightly changed copies are tried too. When a move sends a boss attack
    and is not hit for AFTER frames after it, it is also simulated with 1P holding its current input (CONFIRM), and then we make
    that move.
  - During a plan: first simulate continuing the plan (every BASE_EVERY frames); if the plan itself sends a boss attack, go on
    with it. Otherwise search, and when a move is found, give up the plan (losing the perfect is accepted).
  - While moving: every VERIFY_EVERY frames simulate the rest of the move again from the real state (the opponent's play changes
    it), and at once when things went differently from the prediction (the game went on to its next step before we could think,
    because of a slowdown; or the state prepared by the think-ahead was wrong). If no boss attack is predicted any more, or we
    would be hit, search again. If nothing is found, go back to the usual play: at once if the hit is predicted within HURT_NEAR
    frames (2026-12-26; before, the move went on for KEEP_LOST frames although it was known to be hit, which could close every way
    out and cost a bomb), otherwise after KEEP_LOST frames. No plan is started, and no charge shot is used, while moving.

Usage: used by tss_p2_agent.py by default (off with --no-boss-lure).
Log: "[boss-lure] ...", and "[agent] boss lure: {...}" at the end of a match.
"""
import random
import struct
import time

import tss_perfect as P

S2 = 0xD000                 # 2P's work area (offset from the start of RAM, $100000)
LIFE = 0xD014
CHAIN = 0xD8F1              # Hit count of 2P's chain
BROKEN = 0xD8F3             # reverse attacks destroyed by blasts in the current chain (the count for a boss attack)
MY_BOSS = 0xDC00            # 2P's boss is out
P1F = 0x0000                # objects on 1P's field
Q_RD, Q_WR, Q_BUF = 0xCAF0, 0xCAF1, 0xCB00        # queue of the attacks 1P sends
P1_CHAIN = 0xC8F1           # Hit count of 1P's chain
P1_PAD = 0xFD96             # 1P's input
FIRE = 16
FIELD = (0x9800, 0xD000, 0x5000, 0x9D00)


class _Stop(Exception):
    pass


class Move:
    """One move. Times are game ticks counted from the state the move was made in (from 1):
    go to g1 until ts, then to g2. From tf, shoot every FIRE_EVERY ticks until a chain starts"""
    FIRE_EVERY = 4

    def __init__(self, g1, ts, g2, tf, started=False):
        self.g1, self.ts, self.g2, self.tf, self.started = g1, ts, g2, tf, started

    def later(self, n):
        """the same move seen from the state n ticks later"""
        return Move(self.g1, self.ts - n, self.g2, self.tf - n, self.started)

    def bits(self, sim, i):
        y, x = struct.unpack(">HH", bytes(sim.u.mem_read(0x105900, 4)))
        gx, gy = self.g1 if i < self.ts else self.g2
        b = BossLure.steer(sim, x, y, gx, gy)
        if i >= self.tf and not self.started:
            if sim.u.mem_read(0x100000 + CHAIN, 1)[0]:
                self.started = True
            elif (i - self.tf) % self.FIRE_EVERY == 0:
                b |= FIRE
        return b


class BossLure:
    NEED = 3                  # reverse attacks to destroy for a boss attack
    EARLY = True              # while the opponent's chain is running, also count our normal attacks on the opponent's field
    HORIZON = 170             # frames to look ahead
    AFTER = 45                # must not be hit for this many frames after the boss attack
    PER_FRAME = 2             # moves to simulate per frame (at most)
    TIME_NEXT = 0.004         # after this many seconds, leave the next move to the next frame
    BASE_EVERY = 10           # repeat the simulation of continuing the plan every this many frames
    VERIFY_EVERY = 4          # while moving, interval of simulating the rest of the move again
    KEEP_LOST = 6             # frames to search again after the boss attack is not predicted any more
    HURT_NEAR = 60            # if we would be hit within this many frames, do not go on searching: back to the usual play (dodging) at once
    SAFE = 40                 # when simulating the rest of a move again, look for a hit for at least this many frames, even after the chain is over
    AVOID_Z, AVOID_A = 0x600, 0x700       # distance to keep from zako / attacks (between centers; same idea as tss_perfect.PlanController.AVOID_R)
    TF_MAX = 95               # latest time to start shooting
    CONFIRM = "all"           # also simulate a found move with 1P holding its current input: "all" / "plan" (only when giving up a plan) / None
    PLAN_N = 0                # give up a plan only when destroyed + returned reverse attacks are this many or more

    def __init__(self, sim, log=print, seed=1):
        self.sim, self.log = sim, log
        self.rng = random.Random(seed)
        self.move = None          # the current move (Move); None = not in use
        self.t0 = None            # game tick of time 0 of the move
        self.boss_at = None       # predicted time of the boss attack (game tick)
        self.verified = -99
        self.lost_at = None       # time the prediction was lost
        self.hurt = None          # frames until the current move is hit, as last simulated (None = it is not hit)
        self.pool = []            # (number destroyed, time, Move) moves that came close
        self.base = None          # (time, does the plan itself send a boss attack, the plan)
        self.last_bits, self.last_now = 0, None
        self.prev_boss = 0
        self.errors = 0
        self.opp = False          # is there a chance now (for the log / counts)
        # lost: moves given up. hurt: those given up at once because we would be hit
        self.stats = {"chances": 0, "started": 0, "from_plan": 0, "boss": 0, "boss_other": 0, "lost": 0, "hurt": 0, "replanned": 0,
                      "plan_gives_boss": 0, "unconfirmed": 0, "sims": 0}

    @staticmethod
    def steer(sim, x, y, gx, gy):
        """Direction input toward (gx, gy), avoiding directions that come too close to zako / attacks"""
        want = (8 if gx > x + 0x80 else 4 if gx < x - 0x80 else 0) | (1 if gy > y + 0x200 else 2 if gy < y - 0x200 else 0)
        core = getattr(sim, "core", None)
        if core is None or not hasattr(core, "avoid_pick"):
            return want
        return core.avoid_pick(1, x, y, gx, gy, want, P.PlanController.SPEED, P.PlanController.LOOK, BossLure.AVOID_Z,
                               BossLure.AVOID_A, FIELD, P.ZAKO_KINDS, (1, 2, 3, 5, 10, 11, 12))

    # --- chance ---------------------------------------------------------------------------------------------
    @classmethod
    def chance(cls, ram):
        """(destroyed + returned reverse attacks, our normal attacks that may come back)"""
        n = sum(1 for o in range(P.P2F, P.P2F + 30 * 0x100, 0x100) if ram[o + 0x28] and ram[o + 0x7B] == 11)
        rd, wr = ram[Q_RD] & 31, ram[Q_WR] & 31
        while rd != wr:
            n += ram[Q_BUF + 8 * rd + 6] == 2
            rd = (rd + 1) & 31
        if ram[CHAIN]:
            n += ram[BROKEN]
        m = 0
        if ram[P1_CHAIN]:
            m = sum(1 for o in range(P1F, P1F + 30 * 0x100, 0x100) if ram[o + 0x28] and ram[o + 0x7B] == 10)
        return n, m

    def _usable(self, ram, charge):
        return (ram[0x5928] != 0 and ram[0x597A] == 1 and not ram[MY_BOSS] and ram[0x5940] not in (5, 6)
                and not (charge is not None and charge.busy()))

    # --- every frame ---------------------------------------------------------------------------------------
    def step(self, st, agent, perfect=None, charge=None, orbc=None):
        """Returns the input for this frame, or None when this is not in use (charge shots, plans and the usual play go on as usual).
        While moving, PerfectPlayer.step is called from here too, so that it does not miss the start of formations etc."""
        ram = st.ram
        if ram is None or st.regs is None or self.sim is None:
            self.move = None
            return None
        now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        boss, self.prev_boss = ram[MY_BOSS] and not self.prev_boss, ram[MY_BOSS]
        if boss and ram[BROKEN] >= self.NEED and ram[CHAIN]:
            if self.move is not None:
                self.stats["boss"] += 1
                self.log(f"[boss-lure] f{st.frame}: boss attack sent ({ram[BROKEN]} reverse attacks broken by blasts, "
                         f"{ram[CHAIN]} hits)")
            else:
                self.stats["boss_other"] += 1
                self.log(f"[boss-lure] f{st.frame}: boss attack sent by the usual play ({ram[CHAIN]} hits)")
        if not self._usable(ram, charge):
            self._drop()
            self.opp = False
            return None
        n, m = self.chance(ram)
        opp = n + (m if self.EARLY else 0) >= self.NEED and (n > 0 or self.EARLY)
        if opp and not self.opp:
            self.stats["chances"] += 1
            self.pool = []
        self.opp = opp
        if self.move is not None:
            return self._go_on(st, agent, perfect, orbc, now)
        if not opp or self._stuck(st):
            return None
        if perfect is not None and getattr(perfect, "active", None):
            if self.base is None or not 0 <= now - self.base[0] < self.BASE_EVERY or self.base[2] is not perfect.active:
                self.base = (now, self._plan_boss(st, perfect, orbc), perfect.active)
                self.stats["plan_gives_boss"] += bool(self.base[1])
                return None                      # after this simulation, try moves from the next frame on
            if self.base[1] or n < self.PLAN_N:
                return None
        plan = perfect is not None and getattr(perfect, "active", None)
        got = self._search(st, now, self.CONFIRM == "all" or (self.CONFIRM == "plan" and bool(plan)))
        if got is None:
            return None
        mv, r = got
        self.stats["started"] += 1
        why = ""
        if perfect is not None and getattr(perfect, "active", None):
            self.stats["from_plan"] += 1
            why = f", gave up the perfect of {perfect.active[0]}"
            perfect._finish(False, "boss lure: gave up the perfect to send a boss attack")
        self._set(mv, r, now)
        self.log(f"[boss-lure] f{st.frame}: {n} reverse attacks (+{m} normal attacks in the 1P chain): go to "
                 f"({mv.g2[0]:#06x},{mv.g2[1]:#06x}), shoot from {mv.tf} frames later: a boss attack is predicted "
                 f"{r['boss']} frames later ({r['chain']} hits){why}")
        return self._act(st, agent, perfect, orbc, now)

    def _set(self, mv, r, now):
        self.move, self.t0, self.boss_at = mv, now, now + r["boss"]
        self.verified, self.lost_at, self.hurt = now, None, None

    def _drop(self):
        self.move, self.lost_at, self.hurt, self.base = None, None, None, None

    def redo(self):
        """The state prepared by the think-ahead (tss_p2_agent.Ahead) was different from the state that arrived: check the move again
        with the state that arrived"""
        self.last_now = None

    def _go_on(self, st, agent, perfect, orbc, now):
        k = now - self.t0
        if k < 0 or k > self.HORIZON + 60:
            self._drop()
            return None
        look = now != self.last_now and not self._stuck(st)     # on slowdown / a state that does not advance, keep the move without simulating
        # Things went differently from the prediction: the game went on to its next step before we could think (the previous input was
        # repeated), or the state prepared by the think-ahead was wrong
        off = self.last_now is None or now - self.last_now > 1
        if look and (off or self.lost_at is not None or now - self.verified >= self.VERIFY_EVERY):
            self.verified = now
            r = self._run(st, self.move.later(k), safe=self.SAFE)
            if r["boss"] is not None and r["hurt"] is None:
                self.boss_at, self.lost_at, self.hurt = now + r["boss"], None, None
            else:
                if self.lost_at is None:
                    self.lost_at = now
                    self.pool.insert(0, (9, now, self.move.later(k)))
                self.hurt = r["hurt"]
        if look and self.lost_at is not None:
            got = self._search(st, now)
            if got is not None:
                self.stats["replanned"] += 1
                self._set(got[0], got[1], now)
                self.log(f"[boss-lure] f{st.frame}: changed the move: shoot from {got[0].tf} frames later, a boss attack is "
                         f"predicted {got[1]['boss']} frames later")
            elif self.hurt is not None and self.hurt <= self.HURT_NEAR:
                self.stats["lost"] += 1
                self.stats["hurt"] += 1
                self.log(f"[boss-lure] f{st.frame}: the move would be hit in {self.hurt} frames: back to the usual play")
                self._drop()
                return None
            elif now - self.lost_at >= self.KEEP_LOST:
                self.stats["lost"] += 1
                self.log(f"[boss-lure] f{st.frame}: the boss attack is not predicted any more: back to the usual play")
                self._drop()
                return None
        return self._act(st, agent, perfect, orbc, now)

    def _act(self, st, agent, perfect, orbc, now):
        """The current move's input for this frame. Also advances the plan side by one frame (without starting a plan)"""
        if orbc is not None:
            orbc.want, orbc.mode, orbc.holding = None, None, False
        self.sim.p2_or = 0
        agent.fire_hold = False
        agent.charge_fire = None
        if perfect is not None:
            hold, perfect.charge_hold = getattr(perfect, "charge_hold", False), True
            perfect.hold_why = "luring reverse attacks into blasts for a boss attack"
            try:
                perfect.step(st)
            finally:
                perfect.charge_hold, perfect.hold_why = hold, None
        if now == self.last_now:
            return self.last_bits               # the game did not advance (slowdown): same input
        self.sim.u.mem_write(0x100000, bytes(st.ram))
        self.last_bits, self.last_now = self.move.bits(self.sim, now - self.t0 + 1), now
        return self.last_bits

    # --- simulation -------------------------------------------------------------------------------------------
    def _stuck(self, st):
        """Does this state never reach the first frame boundary (a state in the middle of the game logic)? A long simulation would spin up to the instruction limit"""
        return not self.sim.predict_run(st.ram, st.regs, 1, kinds=())

    def _cands(self, st, now):
        """Make one candidate move"""
        rng, ram = self.rng, st.ram
        self.pool = [p for p in self.pool if now - p[1] < 40][:6]
        if self.pool and rng.random() < 0.5:
            _, t, mv = rng.choice(self.pool)
            mv = mv.later(now - t)
            j = lambda g, a: (min(FIELD[1], max(FIELD[0], g[0] + rng.randrange(-a, a + 1))),
                              min(0x9000, max(FIELD[2], g[1] + rng.randrange(-2 * a, 2 * a + 1))))
            return Move(j(mv.g1, 0x300), mv.ts, j(mv.g2, 0x300), max(1, mv.tf + rng.randrange(-8, 9)))
        z = []
        for o in range(P.P2F, P.P2F + 30 * 0x100, 0x100):
            if ram[o + 0x28] and ram[o + 0x7B] in (1, 2):
                z.append((ram[o + 2] << 8 | ram[o + 3], struct.unpack(">h", bytes(ram[o + 0x68:o + 0x6A]))[0]))
        tf = rng.randrange(1, self.TF_MAX)
        if z and rng.random() < 0.7:            # under a zako (where it will be at the time of the shot)
            zx, vx = rng.choice(z)
            gx = min(FIELD[1], max(FIELD[0], zx + vx * min(tf, 30) + rng.randrange(-0x200, 0x201)))
        else:
            gx = rng.randrange(FIELD[0], FIELD[1] + 1)
        g2 = (gx, rng.randrange(FIELD[2], 0x9000))
        if rng.random() < 0.5:
            return Move(g2, 0, g2, tf)
        return Move((rng.randrange(FIELD[0], FIELD[1] + 1), rng.randrange(FIELD[2], 0x9000)), rng.randrange(0, tf + 1), g2, tf)

    def _search(self, st, now, confirm=False):
        t0 = time.time()
        for k in range(self.PER_FRAME):
            if k and time.time() - t0 > self.TIME_NEXT:
                break
            mv = self._cands(st, now)
            r = self._run(st, mv.later(0))
            if r["boss"] is not None and r["hurt"] is None:
                if confirm and st.ram[P1_PAD]:
                    r2 = self._run(st, mv.later(0), p1=st.ram[P1_PAD])
                    if r2["boss"] is None or r2["hurt"] is not None:
                        self.stats["unconfirmed"] += 1
                        self.pool.insert(0, (3, now, mv))
                        break
                return mv, r
            if r["n"] >= 1:
                self.pool.append((r["n"], now, mv))
                self.pool.sort(key=lambda p: -p[0])
        return None

    def _run(self, st, mv, fn=None, p1=None, safe=0):
        """Simulate the move mv (or fn(i) if given). dict(boss=frame of the boss attack, hurt=frame we are hit,
        n=most reverse attacks destroyed, chain=highest Hit count). p1: input 1P holds (None = nothing).
        safe: even when no boss attack can come any more, look for a hit up to this many frames"""
        sim, ram = self.sim, st.ram
        life0 = ram[LIFE]
        res = {"boss": None, "hurt": None, "n": 0, "chain": 0}

        def inp(i):
            m = sim.u.mem_read
            if m(0x100000 + LIFE, 1)[0] < life0:
                res["hurt"] = i
                raise _Stop()
            d = m(0x100000 + CHAIN, 3)
            res["n"], res["chain"] = max(res["n"], d[2] if d[0] else 0), max(res["chain"], d[0])
            if res["boss"] is None:
                if m(0x100000 + MY_BOSS, 1)[0]:
                    res["boss"] = i
                elif i > safe and (i > self.HORIZON - self.AFTER or (mv is not None and mv.started and d[0] == 0)):
                    raise _Stop()
            elif i >= res["boss"] + self.AFTER:
                raise _Stop()
            return mv.bits(sim, i) if fn is None else fn(i)
        self.stats["sims"] += 1
        try:
            sim.predict_run(ram, st.regs, self.HORIZON, kinds=(), p2_input=inp, p1_input=p1)
        except _Stop:
            pass
        return res

    def _plan_boss(self, st, perfect, orbc):
        """Does continuing the plan send a boss attack without being hit (run in the same way as PerfectPlayer._plan_chain_sim)?"""
        from tss_dodge import clone_controller
        from tss_perfect_play import PerfectPlayer, plan_bits
        key, entry, ctl = perfect.active[:3]
        for c in (getattr(perfect, "lure", None), getattr(perfect, "oneshot", None)):
            if c is not None and not getattr(c, "done", False):
                ctl = c
                break
        t = (perfect._logic(st.ram, st.frame) - perfect.lc0) & 0xFFFF
        c = clone_controller(ctl)
        c.sim = self.sim
        fp = perfect._fire_ns()
        dg = getattr(perfect, "dodging", None)
        hold = FIRE if orbc is not None and orbc.holding else 0
        rd = self.sim.u.mem_read

        def fn(i):
            tt = t + i - 1
            if dg is not None and tt < dg[2]:
                return dg[0] if tt < dg[1] else 0
            b_, u_ = plan_bits(c, tt)
            return PerfectPlayer._filter_fire(fp, b_, u_, key, entry, rd(0x100000 + P.P2F, 30 * 0x100), P.P2F) | hold
        r = self._run(st, None, fn)
        return r["boss"] is not None and r["hurt"] is None

    def summary(self):
        return dict(self.stats)
