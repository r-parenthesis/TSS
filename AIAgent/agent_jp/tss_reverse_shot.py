"""
Twinkle Star Sprites  ティンカー＆リンカー（キャラクター 6）の溜め撃ちで、返ってきたリバースアタックを壊し、エキストラアタックを送る
（REVERSE_SHOT。--no-reverse-shot で止める。2026-12-25）

ティンカー＆リンカーの溜め撃ち（段階 1）は、A を放したフレームの方向入力で、8 方向に撃ち分けられる（方向を押していなければ真上。
docs/06_tinker_linker.md の 4 章）。威力 5 で貫通するので、どのレベルのリバースアタックも 1 発で壊れ、エキストラアタックになる。
編隊ザコのいない方向へ撃てば、パーフェクトは崩れない。段階 1 なら、ゲージの上限も減らない。

しくみ:
  - 溜める: 手が空いている間、A を押し続ける。手が空いているのは、手順（パーフェクト）の実行中なら、残りのショットがないときと、
    次のショットまで GAP フレーム以上あるとき。手順の間でなければ、自分のフィールドにザコがいないとき、残ったザコが連爆で
    倒れるのを待っているとき（QUIET）、パーフェクトがもう取れない編隊で、段階 1 になるころに壊せるリバースアタックがあると
    先読みで分かるとき（LOOSE）。押し始めに通常のショットが出るので、手順の実行中は、それでパーフェクトが崩れないことを
    先読みで確かめてから押す。ゲージの上限が段階 2 以上のときは、リバースアタックが来そうなとき（相手のフィールドにこちらの
    ノーマルアタックがある・もう返ってきている）だけ溜める。
  - 放す: 段階 1 になっていて、リバースアタックが自分のフィールドにあるか、来る途中なら、このまま押し続けた場合を TRACK
    フレーム先読みし、放す時刻と 8 方向のそれぞれで、溜め撃ちが通る箱とリバースアタックの箱が重なるかを計算する。
    今がいちばん多く壊せるなら、今放した場合を先読みして確かめる（手順の実行中なら、手順を続けて編隊が終わるまで）。
    放さない場合よりエキストラアタックが増え、パーフェクトが崩れず、当たらず、ボスアタックを逃さなければ、その方向を押して放す。
    手順のショットが残っているときは、溜め撃ちが消えるころのザコの残り方が、放さない場合と同じであることも確かめる（MID）。
  - 捨てる: 段階 2 の手前（ゲージの上限が減る）か、手順の次のショットの前には、パーフェクトの崩れない方向へ放す。
    ノーマルアタックを壊せる方向があれば、それを選ぶ（リバースアタックになって相手に行く）。
  - 優先: 自分のオーブ・編隊 12 などに合わせる溜め撃ち（ChargeEX）・ボスの攻撃に合わせる溜め撃ち（BossCharge）・オーブの溜め撃ち
    （OrbCharge）・ボスアタックを狙う動き（BossLure）が動いている間は、溜めない。それらが段階 1 以上で放すときも、
    パーフェクトの崩れない方向を選び、壊せるリバースアタックがあれば、その方向にする（AIM_OTHERS）。
  - 手順の側の先読みには、ゲージを 0 にした局面を渡す（A を放しても溜め撃ちが出ないので、溜めていないときと同じ見込みになる）。

使い方: tss_p2_agent.py が既定で使う（自分がティンカー＆リンカーのときだけ動く。--no-reverse-shot で止める）。
記録: "[reverse-shot] ..."。対戦の終わりに "[agent] reverse shot: {...}"。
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
Q2_WR, Q2_BUF = 0xDAF1, 0xDB00                    # 2P が送る攻撃の待ち行列
Q1_RD, Q1_WR, Q1_BUF = 0xCAF0, 0xCAF1, 0xCB00     # 1P が送る攻撃の待ち行列
FIRE = 16
LEVEL1 = 0x1000
RATE, STEP_RATE = 0x48, 0x40
KIND_NORMAL, KIND_REVERSE, KIND_BOSS = 10, 11, 20
# 方向の入力 -> (1 フレームの移動量 X, Y, 箱の半分 X, Y)。docs/06_tinker_linker.md の 4 章
SHOTS = {0: (0, 0x300, 0x400, 0x800), 1: (0, 0x300, 0x400, 0x800), 2: (0, -0x300, 0x400, 0x800),
         4: (-0x300, 0, 0x800, 0x400), 8: (0x300, 0, 0x800, 0x400), 5: (-543, 543, 0x600, 0x600), 9: (543, 543, 0x600, 0x600),
         6: (-543, -543, 0x600, 0x600), 10: (543, -543, 0x600, 0x600)}
DIRS = (2, 6, 10, 4, 8, 5, 9, 1)                  # 同じ条件なら、先に書いた方を選ぶ（下の方がザコに当たりにくい）
NAMES = {0: "up", 1: "up", 2: "down", 4: "left", 8: "right", 5: "up-left", 9: "up-right", 6: "down-left", 10: "down-right"}


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


class _Stop(Exception):
    pass


class ReverseShot:
    GUARD = 0x1F80            # 段階 2（$2000）の手前。ここまでに放す
    DUMP_REV = 10             # リバースが来ているときは、これだけ前まで待つ
    DUMP_LEAD = 24            # GUARD・手順の次のショットの、これだけ前から、放す方向を探す
    GAP = 64                  # 手順の次のショットまでこれだけあれば、間に溜める（0 なら使わない）
    SHOT_MARGIN = 3           # 手順のショットの、これだけ前までに放す
    TIMED_LEAD = 45           # 当たる時刻で決まる手順: 撃つのは、当たる時刻のこれだけ前より後
    TRACK = 46                # 押し続けた場合の先読みのフレーム数
    WAIT_MAX = 18             # 放す時刻の候補: 今からこれだけ後まで
    TRACK_EVERY = 2
    VERIFY = 2                # 1 フレームに確かめる方向の数（上限）
    MID = 52                  # 手順のショットが残っているとき: 溜め撃ちが消えるころ（放してからのフレーム数）に、ザコが放さない場合と
                              # 同じに残っていること（溜め撃ちが起爆すると、最後まで倒れる見込みでも、手順が途中で打ち切られる）
    PLAN_H = 300              # 手順の実行中の確かめ: 編隊が終わるまで。長くてもこれだけ
    TAIL = 75                 # その後も、これだけのフレームまでは見る（次の編隊のザコに当たらないか）
    FREE_H = 75               # 手順の間でないときの確かめのフレーム数
    RETRY = 3                 # 確かめて駄目だった方向は、これだけの間は試さない
    BUDGET = 0.008            # このフレームでこれだけ過ぎていたら、次の確かめは次のフレームにする（秒）
    PRESS_EVERY = 4           # 押し始めてよいかの先読みの間隔
    RELEASE_FRAMES = 1
    COOLDOWN = 3
    AIM_OTHERS = True
    LOOSE = True              # 手順の間でなく、パーフェクトがもう取れない編隊のザコがいるとき: 段階 1 になるころに壊せるリバースが
                              # あると先読みで分かれば溜める（リバースが来ている間はいつも溜める版は、攻撃の合計が減った）
    LOOSE_EVERY = 4
    QUIET = True              # 残ったザコが連爆で倒れるのを待っている間も溜める
    LOOSE_KEEP = 24           # その先読みで、段階 1 になってからこれだけの間に壊せればよい
    GRACE = 10                # ザコが出てから、手順が始まるのを待つフレーム数（この間は放さない）

    def __init__(self, sim, log=print):
        self.sim, self.log = sim, log
        self.want = None              # このフレームの A: None（触らない）/ "hold" / "release"
        self.dir = None               # 放すフレームに押す方向
        self.holding = False
        self.last_fire = False
        self.owed = False             # 押し続けていて撃てなかった手順のショットを、次のフレームに撃つ
        self.now, self.cool = 0, 0
        self.t0 = 0.0
        self.rejected = {}            # 方向 -> 試した時刻
        self.last_track = self.last_press = -99
        self.track = None
        self.base = None
        self.saved_ram = None
        self.ctx = None
        self.watch = None
        self.stuck = (None, False)
        self.note, self.blind, self.tried = "", False, None
        self.worth = (-99, False)
        self.zako_at = None           # 自分のフィールドにザコが出た時刻（いなければ None）
        self.why = None               # このフレームに溜めていない・撃てない理由（集計用）
        self.not_ready = {}           # 理由 -> リバースがフィールドにある間の、撃てなかったフレーム数
        self.own_ms = 0.0
        self.seen = {}                # 自分のフィールドのリバースの枠 -> [段階 1 だったフレーム数, 溜め撃ちが通るフレーム数]
        self.stats = {"reverses": 0, "rev_ready": 0, "rev_crossed": 0,
                      "charged": 0, "aimed": 0, "predicted": 0, "sent": 0, "dumped": 0, "dumped_blind": 0, "aim_others": 0,
                      "delayed_shots": 0, "press_ng": 0, "rejected": 0, "hold_frames": 0, "ready_frames": 0, "sims": 0, "ms_max": 0}

    # --- 局面を見る -------------------------------------------------------------------------------------------
    @staticmethod
    def _field(ram, kinds, base=P.P2F):
        return [o for o in range(base, base + 30 * 0x100, 0x100) if ram[o + 0x28] and ram[o + 0x7B] in kinds]

    @classmethod
    def reverses(cls, ram):
        """自分のフィールドのリバースアタックの数 + 相手の送る攻撃の待ち行列の分"""
        n = len(cls._field(ram, (KIND_REVERSE,)))
        rd, wr = ram[Q1_RD] & 31, ram[Q1_WR] & 31
        while rd != wr:
            n += ram[Q1_BUF + 8 * rd + 6] == 2
            rd = (rd + 1) & 31
        return n

    def _plan(self, perfect):
        """実行中の手順の (コントローラー, 次のショットまでのフレーム数。もうなければ None)。分からなければ (None, 0)"""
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

    # --- 毎フレーム: ほかの溜め撃ちの後、手順（PerfectPlayer.step）より先に呼ぶ ---------------------------------------
    def update(self, st, agent, perfect=None, others=False, lure=None):
        """others: ほかの溜め撃ちのしくみが、A を使っている・使う予定か。lure: BossLure（ボスアタックの見込みを見る）"""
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
            self.holding = False                  # 今の溜めは、そのまま渡す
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
        # 残ったザコが連爆で倒れるのを待っていて、撃たない間（Agent.clear_goal）も、溜めてよい
        quiet = bool(not plan and zako and self.QUIET and getattr(agent, "clear_hold", False))
        if self.holding and gauge >= LEVEL1:
            self.stats["ready_frames"] += 1
        # --- 押し続けているとき ---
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
                # 手順のショットが残っているときは、リバースが来そうで、段階 1 になってからも余裕があるときだけ続ける
                if limit <= 0 or limit < 999 and limit < left1 + self.DUMP_LEAD or left is not None and left1 <= 2 and not expect:
                    self._press(agent, plan, "release")            # 段階 1 になる前なら、何も出ない
                    self.holding = False
                    return
                self._hold(agent, plan)
                return
            if rev and not self._leave_to_lure(lure) and self._try_aim(st, plan, limit):
                self._fire(st, agent, plan, "aimed", gauge)
                return
            if limit <= (self.DUMP_LEAD if not rev else self.DUMP_REV):
                d = self._dump_dir(st, plan) if plan or self._at_stake(ram) else 1    # パーフェクトが取れない編隊なら、ザコを撃つ
                if d is None and (limit > 0 or why == "zako are on our field" and now - self.zako_at <= self.GRACE + self.DUMP_LEAD):
                    self._hold(agent, plan)
                    return
                self.blind = d is None                      # 先読みでは崩れるが、もう放すしかない: ザコに当たりにくい方向
                self.dir = d or self.tried or 2
                self.stats["dumped_blind"] += self.blind
                self._fire(st, agent, plan, why, gauge)
                return
            self._hold(agent, plan)
            return
        # --- 溜め始めるか ---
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
        """リバースごとに、溜め撃ちを撃てる状態だったかを数える（集計用）"""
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
        """手順のままでボスアタックが出る見込みか（BossLure の先読み）"""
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
        """ねらって放した後: ショットで壊したリバースが送ったエキストラアタックを数える（段階 3 の記録）"""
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

    # --- ねらう ---------------------------------------------------------------------------------------------
    def _over(self):
        return time.perf_counter() - self.t0 > self.BUDGET

    def _try_aim(self, st, plan, limit):
        """今放して、エキストラアタックを増やせる方向があれば self.dir に入れて True"""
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
        """最初のフレームの区切りまで進まない局面か（長い先読みは、命令数の上限まで空回りする）"""
        if self.stuck[0] != self.now:
            self.stuck = (self.now, not self.sim.predict_run(st.ram, st.regs, 1, kinds=()))
        return self.stuck[1]

    def _track(self, st, n=None):
        """押し続けた場合の先読み: 自機の位置と、フレームごとの (リバース・ノーマル・ザコの位置と箱)。進まない局面なら None"""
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
        """r フレーム目に方向 d へ放したときに、溜め撃ちの通る (リバースの数, ザコに当たるか)。
        self.hits: リバースの枠、self.normals: ノーマルアタックの枠"""
        pos, objs = tr
        self.hits, self.normals = hit, norm = set(), set()
        if r > len(pos):
            return 0, False
        x, y = pos[r - 1]
        vx, vy, hx, hy = SHOTS[d]
        z = False
        for i in range(r, len(objs)):              # objs[i]: i フレーム目の処理の後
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

    # --- 確かめる -------------------------------------------------------------------------------------------
    def _inputs(self, st, first, hold=False, press=0):
        """先読みの入力。first: 1 フレーム目の入力（None なら手順のまま）。hold: 押し続ける。press: このフレーム数だけ押す"""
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
        """fn の入力で動いた結果。dict(over, hurt, came, chain, lost, s3=送ったエキストラの数, sent=送った数, boss)。
        zako: 終わりまでに編隊が終わらなかったときの (残ったザコの数, 体力の合計), tail: 編隊が終わった後、TAIL フレーム目の
        次の編隊の (出た数, 爆発で倒れた数, 爆発の外で倒れた数)。gauge0: ゲージを 0 にしておく（放しても溜め撃ちが出ない）"""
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
                elif i >= max(res["over"] + 3, self.TAIL):    # 編隊が終わった後も、溜め撃ちと爆風が消えるころまでは見る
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
        """溜め撃ちを出さない場合の結果（同じフレームでは 1 回だけ先読みする）"""
        if self.base is None or self.base[0] != self.now:
            self.base = (self.now, self._outcome(st, self._inputs(st, None), gauge0=True))
        return self.base[1]

    @staticmethod
    def _perfect(r):
        return r["over"] is not None and r["came"] == r["chain"] + 1

    def _keeps(self, a, b):
        """a（放した場合）が、b（放さない場合）と比べて、パーフェクトを崩さず、当たらず、ボスアタックを逃さないか"""
        if a is None or b is None or a["hurt"] is not None and b["hurt"] is None or b["boss"] and not a["boss"]:
            return False
        if self.ctx[3]:
            if a["tail"] is not None and b["tail"] is not None and max(a["over"], b["over"]) + 3 <= self.TAIL and a["tail"] != b["tail"]:
                return False                       # 次の編隊のザコに当たる
            if not self.ctx[2].plan_fire_done() and a["mid"] != b["mid"]:
                return False
            if self._perfect(b):
                return self._perfect(a)
            if b["over"] is None:                  # 長い手順で、終わりまで見えない: ザコの残り方が同じこと
                return a["over"] is None and all(a[k] == b[k] for k in ("came", "chain", "lost", "zako"))
            return a["came"] - a["chain"] <= b["came"] - b["chain"]
        if not self._at_stake(self.ctx[0].ram):
            return True
        if self.zako_at is not None:
            return a["chain"] >= b["chain"] and a["lost"] <= b["lost"]
        return (a["came"], a["chain"], a["lost"]) == (b["came"], b["chain"], b["lost"])

    def _worth(self, st, gauge):
        """溜め続けて、段階 1 になってから LOOSE_KEEP フレームの間に、壊せるリバースがある見込みか"""
        if 0 <= self.now - self.worth[0] < self.LOOSE_EVERY:
            return self.worth[1]
        n = max(1, -(-(LEVEL1 - gauge) // RATE))
        tr = self._track(st, n + self.LOOSE_KEEP + 25)
        ok = tr is not None and any(self._cross(tr, d, k)[0] for k in range(n, n + self.LOOSE_KEEP, 3) for d in DIRS)
        self.worth = (self.now, ok)
        return ok

    def _at_stake(self, ram):
        """手順の間でないとき: 今の編隊（または次の編隊）のパーフェクトが、まだ取れる見込みか"""
        z = self._field(ram, P.ZAKO_KINDS)
        lost = ram[S2 + 0x50E] - ram[S2 + 0x50F] - len(z)
        return not z or not (lost >= 2 or lost >= 1 and not ram[CHAIN])

    def _verify(self, st, d, need=True):
        """方向 d へ今放した場合を確かめる。よければ、増えるエキストラアタックの数。だめなら None"""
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
        """捨てる方向の順: ザコに当たらない、リバースを多く壊す、ノーマルアタックを多く壊す（リバースになって相手に行く）、own、DIRS の順"""
        def key(d):
            n, z = self._cross(tr, d, 1)
            return z, -n, -len(self.normals), d != own, DIRS.index(d)
        return sorted(DIRS, key=key)

    def _dump_dir(self, st, plan):
        """パーフェクトの崩れない方向（なければ None）"""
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
        """今押し始めて（通常のショットが出て）も、パーフェクトが崩れないか"""
        return self._keeps(self._outcome(st, self._inputs(st, None, press=40), gauge0=True), self._base(st))

    # --- 手順の側に渡す局面 -----------------------------------------------------------------------------------
    def begin_plan(self, st):
        """PerfectPlayer.step の前: 溜めている間は、ゲージを 0 にした局面を渡す"""
        self.saved_ram = None
        if self.want is not None and st.ram is not None and _u16(st.ram, GAUGE):
            self.saved_ram = st.ram
            r = bytearray(st.ram)
            r[GAUGE] = r[GAUGE + 1] = 0
            st.ram = bytes(r)

    def end_plan(self, st):
        if self.saved_ram is not None:
            st.ram, self.saved_ram = self.saved_ram, None

    # --- 送る入力 ---------------------------------------------------------------------------------------------
    def filter(self, st, bits, plan_mode):
        """送る入力を決める（ほかの溜め撃ちの filter の後に呼ぶ）"""
        ram = st.ram
        if ram is None or ram[MY_CHAR] != CHAR:
            self.last_fire = bool(bits & FIRE)
            return bits
        gauge = _u16(ram, GAUGE)
        if self.want == "hold":
            if plan_mode and bits & FIRE:
                self.stats["delayed_shots"] += 1      # 手順が撃つ: いったん放し、次のフレームに撃つ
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
        """ほかのしくみが放すとき: リバースアタックをいちばん多く壊す、なければパーフェクトの崩れない方向"""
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
        """ほかのしくみ（BossLure）が、このフレームの入力を決めた"""
        self.want = self.dir = self.ctx = None
        self.holding = self.owed = False

    def summary(self):
        return dict(self.stats, not_ready=dict(sorted(self.not_ready.items(), key=lambda v: -v[1])))
