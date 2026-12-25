"""
Twinkle Star Sprites  警告の間の空き時間に溜め撃ちを溜め、エキストラアタック（段階 2）・ボスアタック（段階 3）を送る
（IDLE_CHARGE。--no-idle-charge で止める。2026-12-24）

自分の警告のカウンタ（$10D250）が 0 のまま今の編隊が終わると、次は必ず警告になり、警告の始まりから 121 フレーム後に次の編隊が
始まる（記録 3 本の 96 回すべて）。その間、自分のフィールドにザコは出ない。以前は、この間も通常ショットを撃つだけだった。
溜めゲージの上限（$10D08A）は連爆で増えるが、38% の時間は満タン（$3000）で、増えた分が無駄になっていた（12/21・12/24 の記録 5 本）。

しくみ:
  - 溜め始める: 次が警告と分かっていて（または警告が始まっていて）、自分のフィールドにザコがいないとき。手順の実行中なら、手順の
    最後のショットの後（最後のショットからそのまま押し続ける。押し直すと余分なショットが出て、パーフェクトを壊すおそれがある）。
  - 次の編隊が始まるまでに段階 2 に届く見込みがなければ、溜め始めない。
  - 放す: 段階 2 に届いたら放す。上限が満タンで、自分のボスが出ていなくて、次の編隊が始まるまでに段階 3 にも届くなら、段階 3 まで
    待って放す（ボスアタック。--no-idle-boss で段階 2 だけにする）。段階 3 のときだけ、次の編隊でオーブが出なければ、編隊が始まってから
    BOSS_EXT フレームまで（手順の最初のショットの前まで）押し続けてよい（--no-idle-boss-ext で止める）。
  - 放すと、溜め撃ちのショット（どのキャラクターも 50 フレーム以内に消える）も出る。次の編隊の始まりが近いか、ザコがいるときは、
    手順の外でザコが倒れない（パーフェクトを壊さない）ことを先読みで確かめてから放す。
  - 次の編隊の始まりの END_MARGIN フレーム前までに段階 2 にならなければ、やめる（段階 1 以下で放す。上限は減らない）。次の編隊の
    手順（オーブの編隊も）は、いつもどおり始められる。
  - ほかのしくみが先: 相手の編隊に合わせる溜め撃ち（ChargeEX）・オーブの溜め撃ち（OrbCharge）・ボスアタックの誘い込み（BossLure）が
    動く間は使わない。フィーバー中・気絶中・相手のボスを撃っている間も使わない。
  - 溜めている間も、避ける動き・次の編隊の待つ位置へ向かう動き・ボムは、ふだんどおり。

記録: "[idle-charge] ..."。対戦の終わりに "[agent] idle charge: {...}"。
"""
import math

import tss_perfect as P
from tss_perfect_play import plan_shots

GAUGE, GAUGE_MAX = 0xD088, 0xD08A
SCRIPT, SCRIPT_STATE, WARN_COUNT = 0xD509, 0xD50A, 0xD250   # 自分の台本の番号・状態（1 = 出し終わり、2 = 次を選んだ、3 = 警告）・警告のカウンタ
FEVER_ON, FEVER = 0xD251, 0xD252
ORB = 0xD240                # オーブの準備（1 = この編隊で出る。次の 1 バイトが何匹目か）
MY_CHAR, MY_STATE, MY_BOSS = 0xD007, 0x5940, 0xDC00
FIRE = 16
LEVEL = 0x1000
STEP_RATE = 0x40


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


class IdleCharge:
    BOSS = True              # 段階 3（ボスアタック）も使う（--no-idle-boss で止める）
    RESERVE = 0              # 段階 2 を使った後に残しておくゲージの上限（ChargeEX の分。0 なら残さない）
    WARN_LEN = 121           # 警告の始まりから次の編隊の始まりまで
    GAP = 20                 # 編隊が終わってから警告の始まりまで
    NO_REAPER = False        # 死神がいる間は使わない
    NO_BOSS = False          # 相手のボスが自分のフィールドにいる間は（撃ち始める前でも）使わない
    BOSS_EXT = 45            # 段階 3 まで溜めるときは、次の編隊が始まってからこのフレーム数まで（手順の最初のショットの前まで）押し続けてよい。
                             # オーブの編隊では使わない（0 なら、いつも編隊が始まる前に終える。--no-idle-boss-ext）
    SHOT_MARGIN = 4          # 手順のショットの、これだけ前までに放す
    END_MARGIN = 2           # 次の編隊の始まりの、これだけ前までに放し終える
    CLEAR_T = 50             # 次の編隊の始まりまでこれより長く、ザコがいなければ、先読みせずに放す（溜め撃ちのショットが消える）
    CHECK_T = 60             # 放してよいかの先読みのフレーム数
    CHECK_EVERY = 3
    RELEASE_FRAMES = 2
    COOLDOWN = 20            # やめた後、次に溜め始めるまで

    def __init__(self, sim, rates=None, log=print):
        self.sim, self.log = sim, log
        self.rates = rates or {}          # キャラクターごとの、段階 1 までのゲージの増え方（perfect/charge_ex.json の "rate"）
        self.state = "idle"               # idle / hold / release
        self.want = None                  # このフレームの A: None（触らない）/ "hold" / "release"
        self.plan_mode = False
        self.last_fire = False            # 前のフレームに A を押したか
        self.warn_at = None               # 警告が始まった時刻
        self.prev_st = None
        self.start_at = None              # 警告の後の編隊が始まった時刻（段階 3 まで溜め続けている間だけ）
        self.prev_gauge = 0
        self.rel_left = 0
        self.cool = 0
        self.last_check = -99
        self.t0 = 0
        self.now = 0
        self.stats = {"warnings": 0, "started": 0, "from_plan": 0, "level2": 0, "boss": 0, "short": 0, "lost": 0, "yielded": 0,
                      "waits": 0, "sims": 0}

    # --- 時刻 ---------------------------------------------------------------------------------------------
    def frames_to(self, gauge, ch, level):
        """今のゲージから、押し続けて段階 level に届くまでのフレーム数"""
        r = self.rates.get(ch, STEP_RATE) or STEP_RATE
        n = 0
        if gauge < LEVEL:
            n = math.ceil((LEVEL - gauge) / r)
            gauge += n * r
        return n + max(0, math.ceil((level * LEVEL - gauge) / STEP_RATE))

    def _left(self, ram, now, zako):
        """次の編隊が始まるまでの、少なくともこれだけあるフレーム数。次が警告でなければ None"""
        if ram[SCRIPT_STATE] == 3:
            return None if self.warn_at is None else max(0, self.WARN_LEN - (now - self.warn_at))
        if ram[SCRIPT_STATE] == 2 and self.state == "hold":
            return 1
        if ram[SCRIPT_STATE] == 1 and ram[WARN_COUNT] == 0 and self.start_at is None:
            return self.WARN_LEN + (self.GAP if zako else 0)
        return None

    def _ext_left(self, ram, perfect, plan, now):
        """次の編隊が始まった後: まだ押し続けてよいフレーム数（手順の次のショットの SHOT_MARGIN フレーム前まで）"""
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
                return 0                      # 撃つ時刻が分からない手順
        return max(0, n)

    @staticmethod
    def _orb_next(ram, perfect):
        """警告の後の編隊でオーブが出るか（警告の間は、台本もオーブの準備ももう決まっている）"""
        orb = (ram[ORB], ram[ORB + 1])
        if orb[0] != 1:
            return False
        return perfect.orb_k(ram[SCRIPT], orb) is not None if hasattr(perfect, "orb_k") else True

    # --- 毎フレーム: ChargeEX・OrbCharge の後、手順（PerfectPlayer.step）より先に呼ぶ ---------------------------------
    def update(self, st, agent, perfect=None, charge=None, orbc=None):
        """このフレームの A の押し方（self.want）を決める。ふだんの動きなら agent.charge_fire も決める"""
        self.want = None
        if charge is None and orbc is None:
            agent.charge_fire = None
            agent.fire_hold = False
            if self.sim is not None:
                self.sim.p2_or = 0
        self._update(st, agent, perfect, charge, orbc)
        if self.want == "hold" and self.plan_mode and self.sim is not None:
            self.sim.p2_or = FIRE              # 手順の側の先読みも、押し続けたことにする
            agent.fire_hold = True

    def interrupted(self):
        """ほかのしくみ（BossLure）が、このフレームの入力を決めた"""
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
            # 途中から見え始めた（接続した）ときは、始まりが分からないので使わない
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
                # 手順の最後のショットから、そのまま押し続ける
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
        # --- 溜めている ---
        if other or (gauge < self.prev_gauge and now - self.t0 > 2):
            w = "another charge takes over" if other else "the charge was lost"
            self.stats["yielded" if other else "lost"] += 1
            self.log(f"[idle-charge] f{st.frame}: {w} (gauge {self.prev_gauge:#06x} -> {gauge:#06x}): stop")
            self.state, self.cool = "idle", now + self.COOLDOWN
            return
        self.prev_gauge = gauge
        lv = gauge // LEVEL
        if why or (not plan and zako and lv < 2) or (ext and lv < 2):
            # 編隊が始まってしまった・相手のボスを撃つ・気絶など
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
                self._hold(agent)                    # 段階 3 まで待つ
                return
            self._try_release(st, agent, now, gauge, left, zako)
            return
        if self.frames_to(gauge, ch, 2) > left:
            self._release(st, agent, gauge, "level 2 would not be reached before the next formation")
            return
        self._hold(agent)

    # --- 内部 ---------------------------------------------------------------------------------------------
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
        """段階 2 以上: 溜め撃ちのショットが手順の外でザコを倒さないなら放す。left フレーム後には必ず放す"""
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
        """今放しても、押し続けたときと比べて、爆発の外で倒れるザコ（出た数 - 爆発で倒れた数 - 残っている数）が増えないか"""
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
        """送る A を決める（手順・ふだんの動きの後に呼ぶ）"""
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
