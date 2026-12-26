"""
Twinkle Star Sprites  相手が返してきたリバースアタックを、ザコの爆風に誘い込んで 3 つ壊し、ボスアタックを送る
（BOSS_LURE。--no-boss-lure で止める。2026-12-22）

1 回の連爆の中で、爆風でリバースアタックを 3 つ壊すと、3 つ目でボスアタックになる（自分のボスが出ていないとき。
docs/attacks.md の 2 章。回数は $10D8F3 で、連爆が終わると 0 に戻る。ショットで壊した分は数えない）。相手が連爆で
こちらのノーマルアタックを 3 個以上壊すと、リバースアタックが 3 個以上返ってくるので、ボスアタックを送る機会になる。

リバースアタックは、相手のフィールドから出た時点の自機の位置（X は ±Hit 数 × 4 ドットの乱数）を狙って飛ぶ。そのため、
自機の位置で軌道を誘い、通り道で編隊ザコの連爆が起こるように、撃つ位置と時刻を選ぶ。

しくみ:
  - 使う間: 自分のボスが出ていなくて、返ってきたリバース（フィールドと、相手の送る攻撃の待ち行列）と、今の連爆で壊した数
    （$10D8F3）の合計が NEED（3）以上のとき。相手の連爆が続いている間は、相手のフィールドにあるこちらのノーマルアタックも
    数える（EARLY。これから返ってくる見込みのもの）。溜め撃ちのエキストラアタック（tss_charge.ChargeEX）を溜めている間は使わない。
  - 探す: 「(X1, Y1) へ動き、ある時刻から (X2, Y2) へ動いて、ある時刻から連爆が始まるまで撃つ」という動きを乱数で作り、
    シミュレーターで先読みする（1 フレームに PER_FRAME 個まで。TIME_NEXT 秒を過ぎたら次のフレームに回す）。リバースを 1 つ以上
    壊せた動きは覚えておき、少し変えた動きも試す。ボスアタックが出て、その後 AFTER フレーム当たらない動きが見つかったら、
    1P が今の入力を押し続けた場合でも先読みして確かめ（CONFIRM）、それで動く。
  - 手順の実行中: まず、手順を続けた場合を先読みし（BASE_EVERY フレームごと）、手順のままでボスアタックが出るなら、手順を続ける。
    出ないなら探し、見つかったら手順をやめて切り替える（パーフェクトは崩れてよい）。
  - 動いている間: VERIFY_EVERY フレームごとに、今の局面から残りの動きを先読みし直す（相手の動きで変わるため）。見込みと違う進み方を
    したとき（処理落ちで、考えられないまま次の処理に進んだ・先回りで作った局面と違った）は、すぐに先読みし直す。ボスアタックが
    出ない・当たる見込みになったら、探し直す。見つからないときは、当たる見込みが HURT_NEAR フレーム以内なら、その場で（2026-12-26。
    以前は、当たると分かっていても KEEP_LOST フレーム続けて、逃げ道がなくなりボムを使うことがあった）、そうでなければ KEEP_LOST
    フレームの後に、ふだんの動きに戻る。動いている間は、手順を始めず、溜め撃ち・オーブの溜め撃ちも使わない。

使い方: tss_p2_agent.py が既定で使う（--no-boss-lure で止める）。
記録: "[boss-lure] ..."。対戦の終わりに "[agent] boss lure: {...}"。
"""
import random
import struct
import time

import tss_perfect as P

S2 = 0xD000                 # 2P 側の作業領域（RAM の先頭 $100000 からの位置）
LIFE = 0xD014
CHAIN = 0xD8F1              # 2P の連爆の Hit 数
BROKEN = 0xD8F3             # 今の連爆で、爆風で壊したリバースの数（ボスアタックの回数）
MY_BOSS = 0xDC00            # 2P のボスが出ている
P1F = 0x0000                # 1P のフィールドの物体
Q_RD, Q_WR, Q_BUF = 0xCAF0, 0xCAF1, 0xCB00        # 1P が送る攻撃の待ち行列
P1_CHAIN = 0xC8F1           # 1P の連爆の Hit 数
P1_PAD = 0xFD96             # 1P の入力
FIRE = 16
FIELD = (0x9800, 0xD000, 0x5000, 0x9D00)


class _Stop(Exception):
    pass


class Move:
    """動きの 1 つ。時刻は、動きを作った局面から数えたゲームの処理の回数（1 から）:
    ts まで g1 へ、その後 g2 へ動く。tf から、連爆が始まるまで FIRE_EVERY 回ごとに撃つ"""
    FIRE_EVERY = 4

    def __init__(self, g1, ts, g2, tf, started=False):
        self.g1, self.ts, self.g2, self.tf, self.started = g1, ts, g2, tf, started

    def later(self, n):
        """n 回進んだ局面から見た、同じ動き"""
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
    NEED = 3                  # ボスアタックになる、壊すリバースの数
    EARLY = True              # 相手の連爆が続いている間は、相手のフィールドにあるこちらのノーマルアタックも数える
    HORIZON = 170             # 先読みするフレーム数
    AFTER = 45                # ボスアタックが出た後、このフレーム数当たらないこと
    PER_FRAME = 2             # 1 フレームに先読みする候補の数（上限）
    TIME_NEXT = 0.004         # 先読みを始めてからこの秒数を過ぎていたら、次の候補は次のフレームにする
    BASE_EVERY = 10           # 手順を続けた場合の先読みを、このフレーム数ごとにし直す
    VERIFY_EVERY = 4          # 動いている間に、残りの動きを先読みし直す間隔
    KEEP_LOST = 6             # 見込みがなくなった後、探し直すフレーム数
    HURT_NEAR = 60            # このフレーム数以内に当たる見込みなら、探し直しを続けずに、その場でふだんの動き（回避）に戻る
    SAFE = 40                 # 動きを先読みし直すとき、連爆が終わっていても、少なくともこのフレーム数は当たらないかを見る
    AVOID_Z, AVOID_A = 0x600, 0x700       # ザコ・攻撃に近づかない距離（中心どうし。tss_perfect.PlanController.AVOID_R と同じ考え）
    TF_MAX = 95               # 撃ち始める時刻の上限
    CONFIRM = "all"           # 見つけた動きを、1P が今の入力を押し続けた場合でも先読みして確かめる: "all" / "plan"（手順をやめるときだけ）/ None
    PLAN_N = 0                # 手順をやめるのは、壊した数 + 返ってきたリバースの数がこれ以上のときだけ

    def __init__(self, sim, log=print, seed=1):
        self.sim, self.log = sim, log
        self.rng = random.Random(seed)
        self.move = None          # 今の動き（Move）。None なら使っていない
        self.t0 = None            # move の時刻 0 のゲームの処理の回数
        self.boss_at = None       # ボスアタックが出る見込みの時刻（ゲームの処理の回数）
        self.verified = -99
        self.lost_at = None       # 見込みがなくなった時刻
        self.hurt = None          # 最後に先読みし直したとき、今の動きのままだと当たるまでのフレーム数（当たらないなら None）
        self.pool = []            # (壊した数, 時刻, Move) 惜しかった動き
        self.base = None          # (時刻, 手順のままでボスアタックが出る見込みか)
        self.last_bits, self.last_now = 0, None
        self.prev_boss = 0
        self.errors = 0
        self.opp = False          # 今、機会があるか（ログ・集計用）
        # lost: 途中でやめた回数。hurt: そのうち、当たる見込みになって、すぐにやめた回数
        self.stats = {"chances": 0, "started": 0, "from_plan": 0, "boss": 0, "boss_other": 0, "lost": 0, "hurt": 0, "replanned": 0,
                      "plan_gives_boss": 0, "unconfirmed": 0, "sims": 0}

    @staticmethod
    def steer(sim, x, y, gx, gy):
        """(gx, gy) へ向かう方向の入力。ザコ・攻撃に近づきすぎる向きは避ける"""
        want = (8 if gx > x + 0x80 else 4 if gx < x - 0x80 else 0) | (1 if gy > y + 0x200 else 2 if gy < y - 0x200 else 0)
        core = getattr(sim, "core", None)
        if core is None or not hasattr(core, "avoid_pick"):
            return want
        return core.avoid_pick(1, x, y, gx, gy, want, P.PlanController.SPEED, P.PlanController.LOOK, BossLure.AVOID_Z,
                               BossLure.AVOID_A, FIELD, P.ZAKO_KINDS, (1, 2, 3, 5, 10, 11, 12))

    # --- 機会 ---------------------------------------------------------------------------------------------
    @classmethod
    def chance(cls, ram):
        """(壊した数 + 返ってきたリバースの数, これから返ってくる見込みのノーマルアタックの数)"""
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

    # --- 毎フレーム ---------------------------------------------------------------------------------------
    def step(self, st, agent, perfect=None, charge=None, orbc=None):
        """このフレームに押す入力を返す。このしくみで動かないときは None（ふだんどおり、溜め撃ち・手順・ふだんの動きに任せる）。
        動いている間は、手順の側（PerfectPlayer.step）も、編隊の始まりなどを見落とさないように、ここから呼ぶ"""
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
                return None                      # この先読みをしたフレームは、候補は次のフレームから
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
        """先回り（tss_p2_agent.Ahead）で作った局面と、届いた局面が違っていた: 届いた局面で、動きを確かめ直す"""
        self.last_now = None

    def _go_on(self, st, agent, perfect, orbc, now):
        k = now - self.t0
        if k < 0 or k > self.HORIZON + 60:
            self._drop()
            return None
        look = now != self.last_now and not self._stuck(st)     # 処理落ち・進まない局面では、先読みせずに今の動きを続ける
        # 見込みと違う進み方をした: 考えられないまま次の処理に進んだ（前の入力が繰り返された）か、先回りで作った局面と違った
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
        """今の動きの、このフレームの入力。手順の側も 1 フレーム進める（手順は始めない）"""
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
            return self.last_bits               # 処理落ちでゲームが進んでいない: 前の入力のまま
        self.sim.u.mem_write(0x100000, bytes(st.ram))
        self.last_bits, self.last_now = self.move.bits(self.sim, now - self.t0 + 1), now
        return self.last_bits

    # --- 先読み -------------------------------------------------------------------------------------------
    def _stuck(self, st):
        """最初のフレームの区切りまで進まない局面か（ゲームの処理の途中の局面。長い先読みは、命令数の上限まで空回りする）"""
        return not self.sim.predict_run(st.ram, st.regs, 1, kinds=())

    def _cands(self, st, now):
        """候補の動きを 1 つ作る"""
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
        if z and rng.random() < 0.7:            # ザコの下（撃つころの位置）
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
        """mv（fn があれば fn(i)）で動いたときの先読み。dict(boss=ボスアタックが出たフレーム, hurt=当たったフレーム,
        n=壊したリバースの数の最大, chain=Hit 数の最大)。p1: 1P が押し続ける入力（None なら何も押さない）。
        safe: ボスアタックが出ないと分かっても、このフレーム数までは、当たらないかを見る"""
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
        """手順を続けた場合に、当たらずにボスアタックが出る見込みか（PerfectPlayer._plan_chain_sim と同じ動かし方）"""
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
