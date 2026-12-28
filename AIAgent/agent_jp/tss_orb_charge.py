"""
Twinkle Star Sprites  オーブの編隊で溜め撃ち（段階 1）を溜めておき、オーブの近くのザコを撃って、その爆風でオーブを起爆する
（ORB_CHARGE。--no-orb-charge で止める。2026-12-20）

オーブはショットでは壊れず、爆風かボムでだけ壊れる。溜め撃ちの段階 1 はショットと同じ扱いで、当たったザコは爆風を出すので、
オーブの近くのザコを倒せば、その爆風でオーブが壊れてフィーバーが始まる。段階 1 で放せば、エキストラアタックは出ず、
ゲージの上限も減らない。ボムは使わない（ボムは今までどおり、危険のときだけ）。

記録 7 本の 2P のオーブ 40 個のうち、取り逃した 7 個は、どれも危険・リーパーで手順をやめた後に、残りの時間でオーブに
届かなかったもの。シミュレーターの総当たりでは、ふだんの動きに戻った時点で段階 1 が溜まっていれば、どのキャラクターでも
7 個のうち 3〜5 個を当たらずに起爆できた（通常ショットは 1 個。戻ってから溜め始めると、溜めが間に合わないことが多い）。

しくみ:
  - オーブの編隊: 次の編隊が選ばれたとき（$10D509 が変わったとき。警告が始まるとき）に、オーブの準備（$10D240 = 1）が
    あり、この編隊でオーブが出る（PerfectPlayer.orb_k が None でない）なら、オーブの編隊とする。オーブが出るのは、
    その 124〜320F 後（記録の 40 個。編隊が始まるのは約 175F 後）。
  - 使う間: オーブの編隊で、編隊のザコが出てからオーブが出るまでと、オーブがフィールドにいる間（フィーバーでない）。ゲージの上限が段階 1 に
    届かないとき、溜め撃ちのエキストラアタック（tss_charge.ChargeEX）が溜めている・溜め始める予定のときは使わない。
  - 手順の実行中: 手順に、これから撃つショットが残っていなければ（PerfectPlayer.plan_fire_done）、A を押し続ける
    （手順の最後のショットから、そのまま溜める。手順の動きは変えない）。手順が撃つ番になったら放す。
  - 失敗が決まった手順をやめる（PLAN_STOP。--no-orb-plan-stop で止める。2026-12-26）: 手順に撃つショットが残っておらず、
    オーブがフィールドにいるとき、STOP_EVERY フレームごとに、手順をこのまま続けた場合を先読みする。パーフェクトにならず、
    オーブも壊れない（連鎖が止まる）と分かったら、すぐに手順をやめて、下の「ふだんの動き」での起爆に移る（前は、手順の側が
    失敗と判断するまで待っていて、その間にオーブに届かなくなることがあった）。
  - ふだんの動き: ショットを撃たずに A を押し続ける（agent.charge_fire = "hold"。避ける動きはそのまま）。ただし、残った
    ザコの片付け（tss_zako_paths.ZakoClear）が、連爆でオーブも倒れるザコを狙っている（agent.clear_orb）間は、そちらに任せる。
    agent.clear_orb は、一度狙うと、その編隊が終わるまで続く。上の確かめで手順をやめた後は、今狙っている（agent.clear_orb_now）
    間だけ任せ、狙いが外れたら、また溜める。
  - 放す: オーブがフィールドにいて、ゲージが段階 1 以上なら、NOW_EVERY フレームごとに、今放したときを先読みし、
    KILL_WITHIN フレーム以内にオーブが壊れ、その後 SAFE_AFTER フレーム当たらなければ放す。待つ間の目標の位置は、
    (X, Y) の粗い格子の候補を 1 フレームに GOAL_PER_FRAME 個ずつ先読みし（その位置へ動き、そろったら放す）、
    いちばん早く壊せる位置にする（ふだんの動きの目標 agent.goal。危険を避けるのが先）。
  - 段階 2 の手前（GUARD）まで機会がなければ、段階 1 で放して溜め直す（上限を減らさない）。手順の実行中は、今放しても
    手順の外でザコが倒れない（パーフェクトを壊さない）と先読みで分かるまで待つ（GUARD まで）。
  - オーブが壊れた・逃げた・編隊が変わったなどで使わなくなったら放す。手順の実行中は、上と同じく、ザコが倒れない時刻を待つ。
  - ほかの爆風で壊れるなら放さない: 押し続けてその場にいた場合を BASE_H フレーム先読みし（BASE_EVERY フレームごと）、
    手順の連爆などでオーブが壊れる見込みなら、放さずに待つ（早く放すと、少ない Hit 数で起爆して、フィーバーが短くなる）。
    逃げる見込みまで待ってから放す案（LATE_WINDOW = 75）は、押し続ける間は通常ショットを撃たないので Hit 数が増えず、
    逃げるオーブが増えた（40 個のうち 31 個 → 使わない）。

試験（2026-12-20。記録 7 本の 2P のオーブ 40 個。警告の始まりから自由に動かし、オーブの結果の 1600F 後まで。1P は記録の入力）:
  ・オーブ: 壊した 33 個・逃げた 7 個（このしくみなし: 30 個・10 個）。フィーバーのフレーム数 36918（31826）。当たった 0 回（0 回）
  ・1P の K.O. が早くなった場面 12、遅くなった場面 5（合計 2440F 早い。K.O. できた場面が 1 つ増えた）
  ・パーフェクト 50 回（55 回）。通常ショットを撃たずに押し続ける分、Hit 数の合計は 1058（1238）
  ・--no-orb-plan-hold（手順の実行中は押し続けない）: オーブ 31 個・9 個、パーフェクト 54 回、K.O. は 780F 早い
  ・残る問題: 使わなくなった段階 1 を放すと、ヤンの溜め撃ちは放してから約 44F 後に出て、ゆっくり上がりながら 100F 以上
    残る。オーブが手順の連爆で壊れた・逃げた直後に放したものが、次の編隊のザコを倒して、パーフェクトを 2 回壊した
    （40 個のうち、段階 1 以上で放したのは 3 回）。放す位置・時刻を先読みで選ぶ案は、次の編隊がまだ決まっていない・
    その後の動きが先読みと違うため、うまくいかなかった。

失敗が決まった手順をやめる（PLAN_STOP）の試験（2026-12-26。直近 4 回のテストプレイで 2P にオーブが来た 71 編隊 × 始める
フレーム 3 通り = 211 回（動かせなかった 2 回を除く）。警告の始まりから 700F 自由に動かす。1P は記録の入力。かっこ内は PLAN_STOP のない版）:
  ・オーブ: 壊した 188・逃げた 17（175・27）。フィーバーのフレーム数 60690（56964）。1P の K.O. 114 回（109 回）
  ・パーフェクト 179 回（181 回）。当たった 0 回（0 回）。ボム 2 回（5 回）
  ・手順をやめたのは 44 回。やめずに続けて確かめると、「失敗が決まった」と判断した 32 回は、すべて実際に失敗した

使い方: tss_p2_agent.py が既定で使う（--no-orb-charge で止める。--no-orb-plan-hold で、手順の実行中は押し続けない。
--no-orb-plan-stop で、失敗が決まった手順を途中でやめない）。
記録: "[orb-charge] ..."。対戦の終わりに "[agent] orb charge: {...}"。
"""
import struct
import time

import tss_perfect as P

S2 = 0xD000                 # 2P 側の作業領域（RAM の先頭 $100000 からの位置）
GAUGE, GAUGE_MAX = 0xD088, 0xD08A
LIFE, LIFE1 = 0xD014, 0xC014    # 2P・1P の体力
FEVER = 0xD252              # フィーバーの残り（0 でなければフィーバー中）
FIRE = 16
OWN_SHOTS = P.SHOT_OBJS + (0x105D00,)      # 2P の通常のショットと、段階 1 の溜め撃ちの物体


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


class _Stop(Exception):
    pass


class _Probe(P.PlanController):
    """先読みの操作。now なら 1 フレーム目に A を放し、hold なら放さずにその場にとどまり、どちらでもなければ (gx, gy) へ
    動きながら A を押し続け、ゲージが段階 1 以上で位置がそろったら放す（GUARD に届いたら、そろっていなくても放す）。
    放した後は、その場にとどまる（ザコは避ける）"""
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
    LEVEL1 = 0x1000           # 段階 1
    GUARD = 0x1F80            # 段階 2（$2000）の手前。ここまでに放す
    KILL_WITHIN = 100         # 放してからこのフレーム数以内にオーブが壊れること
    SAFE_AFTER = 60           # 壊れた後、このフレーム数当たらないこと
    NOW_EVERY = 3             # 今放すかを確かめる間隔（フレーム）
    GOAL_PER_FRAME = 1        # 目標の位置の候補を、1 フレームにいくつ先読みするか
    GOAL_KEEP = 45            # 選んだ目標の位置を使うフレーム数（その間に候補を調べ直す）
    BASE_EVERY = 12           # 押し続けてその場にいた場合の先読み（オーブが壊れるか・逃げるか）を、これだけのフレームごとにし直す
    BASE_H = 360              # その先読みのフレーム数
    LATE_WINDOW = None        # オーブが逃げる見込みまで、これより長くあれば、まだ放さない（None: 待たない。75 で試したところ、
                              # 押し続けて待つ間は通常ショットを撃たないので、待っても Hit 数は増えず、逃げるオーブが増えた）
    AFTER_RELEASE = 30        # 起爆をねらって放した後、このフレーム数は溜め直さない（オーブが壊れるのを待つ）
    HARMLESS_T = 40           # 手順の実行中に放してよいか（ザコが倒れないか）を見るフレーム数
    BUDGET = 0.010            # このフレームで（update を呼んでから）これだけ過ぎていたら、目標の位置の先読みは次のフレームにする（秒）
    XS = tuple(range(0x9800, 0xD001, 0x800))
    YS = (None, 0x7000)
    PLAN_HOLD = True          # 手順の実行中も、最後のショットの後は押し続ける（--no-orb-plan-hold で止める）
    PLAN_STOP = True          # その間に、手順の失敗が決まったと先読みで分かったら、手順をやめて起爆する（--no-orb-plan-stop で止める）
    STOP_EVERY = 6            # それを確かめる間隔（フレーム）
    STOP_H = 240              # その先読みのフレーム数（多くは、ずっと早く決まって終わる）
    STOP_QUIET = 10           # 爆風も自分のショットもないフレームがこれだけ続いたら、連鎖は終わったとみなす（撃った直後のショットは、
                              # まだ物体になっていないことがある）

    def __init__(self, sim, log=print):
        self.sim, self.log = sim, log
        self.sc = None            # 今の編隊の番号（$10D509）
        self.orb_form = False     # 今の編隊でオーブが出る
        self.orb_slot = None      # フィールドにいるオーブの枠
        self.holding = False      # 前のフレームに、このしくみで A を押し続けたか
        self.mode = None          # 押し続けている間: "plan"（手順の実行中）/ "play"（ふだんの動き）
        self.want = None          # このフレームの A: None（触らない）/ "hold" / "release"
        self.goal = None          # (X, Y, まで) ふだんの動きの目標の位置
        self.cands, self.cres = [], []
        self.last_now = -99
        self.quit_until = 0       # 避けるために溜めるのをやめた後（quit）、溜めない終わりの時刻
        self.released_at = None   # 起爆をねらって放したフレーム
        self.agent = None
        self.base = None          # (調べたフレーム, ほかの爆風で壊れる見込みのフレーム, 逃げる見込みのフレーム, オーブの枠)
        self.stop_at = None       # (手順, 手順の続きを最後に確かめたフレーム)
        self.stopped = False      # 失敗が決まった手順をやめて、オーブを起爆しようとしている（オーブがいなくなるまで）
        self.stats = {"formations": 0, "hold_frames": 0, "plan_hold_frames": 0, "aimed_releases": 0, "orb_by_release": 0,
                      "orb_killed": 0, "orb_escaped": 0, "guard_releases": 0, "plan_waits": 0, "natural_waits": 0, "late_waits": 0,
                      "plans_checked": 0, "plans_stopped": 0, "sims": 0}

    # --- 毎フレーム: ChargeEX の後、手順（PerfectPlayer.step）より先に呼ぶ ---------------------------------------
    def update(self, st, agent, perfect=None, charge=None):
        """このフレームの A の押し方（self.want）を決める。ふだんの動きなら agent.charge_fire も決める。
        手順の実行中に押し続けるなら、手順の側の先読みも押し続けたことにする（シミュレーターの p2_or と agent.fire_hold。
        filter で戻す）"""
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
            agent.charge_fire = None      # ChargeEX がないとき（ChargeEX があれば、その update が毎フレーム決め直す）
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
            # オーブが壊れた（フィーバーが始まった）か、逃げた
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
        # オーブがまだ出ていない: 準備（$10D240）は警告が始まるときに立ち、編隊が始まるのはその後（記録では約 175F 後）。
        # 編隊のザコが出るまでは溜めない（溜めても段階 2 の手前で放すことになり、手順が始まるときに放すと、出たばかりの
        # ザコに当たってパーフェクトを壊すおそれがある）
        zako = any(ram[P.P2F + k * 0x100 + 0x28] and ram[P.P2F + k * 0x100 + 0x7B] in (1, 2) for k in range(30))
        pending = self.orb_form and ram[S2 + 0x240] == 1 and zako
        use = (in_round and not fever and (self.orb_slot is not None or pending) and gmax >= self.LEVEL1
               and ram[0x5940] not in (5, 6) and not (charge is not None and charge.busy()))
        plan = perfect is not None and getattr(perfect, "active", None)
        if now < self.quit_until:
            self.holding, self.mode = False, None      # 避けるために溜めるのをやめた直後（quit）
            return
        if charge is not None and charge.busy():
            self.holding = False          # ChargeEX が A を決める（押し続けていたなら、その溜めをそのまま使う）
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
            plan = None                   # 失敗が決まった手順をやめた: このフレームから、ふだんの動きでの起爆に移る
            agent.clear_orb_now = False   # （片付けは、まだこの編隊の相手を選んでいない）
        if getattr(agent, "clear_orb_now" if self.stopped else "clear_orb", False):
            # 片付けが、連爆でオーブも倒れるザコを狙っている: そちらに任せる（押し続けていたら放す）
            if self.holding:
                self._stop(st, agent, plan, gauge, "zako clearing aims at a zako whose chain takes the orb")
            return
        if self.released_at is not None and 0 <= now - self.released_at < self.AFTER_RELEASE:
            self.mode = None              # 起爆をねらって放した直後: オーブが壊れるのを待つ（ふだんの撃ち方）
            return
        self.mode = "play"
        if gauge >= self.GUARD:
            self.stats["guard_releases"] += 1
            self.log(f"[orb-charge] f{st.frame}: gauge {gauge:#06x}: release at level 1 before level 2 and charge again")
            self._release(agent)
            return
        if self.orb_slot is not None and gauge >= self.LEVEL1 and now - self.last_now >= self.NOW_EVERY:
            self.last_now = now
            # 押し続けてその場にいた場合（BASE_EVERY フレームごとに先読みし直す）: ほかの爆風でオーブが壊れるなら放さない
            # （連爆の Hit 数が多いほどフィーバーが長い。早く放すと、少ない Hit 数で起爆してしまう）。逃げるまで LATE_WINDOW
            # フレームより長くあれば、まだ放さない（できるだけ遅く、Hit 数が増えてから放す）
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
        """避けるために、溜めるのをやめて撃つことにした（Agent.CHARGE_QUIT）: frames フレームの間は溜めない"""
        if self.want == "hold" and st.ram is not None and _u16(st.ram, GAUGE) >= self.LEVEL1:
            self.released_at = self.now
        self.quit_until = self.now + frames
        self.want, self.mode, self.holding = None, None, False

    def goal_for(self, st):
        """ふだんの動きの目標の位置 (X, Y, "orb")。なければ None。目標を選ぶ先読みも、ここで少しずつ進める"""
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
        """送る A を決める。plan_mode: このフレームの入力が手順のもの（PerfectPlayer.step が返した）か。
        ふだんの動きで押し続けるときは agent.charge_fire で決まっているので、そのまま。update の後に、手順が終わった
        （"plan" で押し続けると決めたのに、ふだんの動きになった）なら押し続け、手順が始まった（"play" なのに手順になった）なら放す"""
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

    # --- 内部 -------------------------------------------------------------------------------------------
    def _plan_lost(self, st, perfect, now):
        """失敗が決まった手順をやめる（やめたら True）。手順に撃つショットが残っていないときに呼ぶ。オーブがフィールドにいれば、
        STOP_EVERY フレームごとに、このまま続けた場合を先読みし、パーフェクトにならず、オーブも壊れないと分かったらやめる"""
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
        """手順をこのまま続けた（A は押し続ける）場合の先読み。(結果, そのフレーム)。結果: "orb"（オーブが壊れる）/ "perfect" /
        "lost"（どちらにもならずに、編隊か連鎖が終わる）/ "hit"（当たる）/ "ko"（1P が K.O. される。1P の入力は分からず、
        実際には避けることが多いので、その先は決めない）/ None（STOP_H フレームでは決まらない）"""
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
        """押し続けるのをやめる。手順の実行中で段階 1 以上なら、今放してもザコが手順の外で倒れない時刻まで待つ（GUARD まで）"""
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
        """今放しても、押し続けたときと比べて、爆発の外で倒れるザコ（出た数 - 爆発で倒れた数 - 残っている数）が増えないか"""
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
        """ctl で先読みし、オーブが壊れたフレーム（kill）と、当たったフレーム（hurt）を返す（どちらも ctl の 1 フレーム目から）"""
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
            res["kill"] = None            # 放す前に壊れた（ほかの爆風）: 放したおかげではない
        return res

    def _baseline(self, st, now):
        """押し続けてその場にいた場合に、オーブが壊れる（kill）・逃げる（esc）見込みのフレーム（どちらも、now からの絶対の値。
        BASE_H フレーム以内になければ None）"""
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
