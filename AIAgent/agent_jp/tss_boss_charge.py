"""
Twinkle Star Sprites  自分が送ったボスの攻撃に合わせて、溜め撃ち（段階 2）のエキストラアタックを届かせる
（BOSS_CHARGE。--no-boss-charge で止める。2026-12-25）

ボスの行動は、出たときに ROM の一覧から乱数で 1 つ選ばれ、その後は決まったとおりに進む（docs/boss_attacks.md の 6 章）。
一覧の番地は、ボスの本体が出てから 56 フレーム目に本体の +$BC に入り、その 41 フレーム後に最初の項目が始まる。項目は「段階、フレーム数」の
組で、段階 10 が待機、11〜15 が攻撃。だから、攻撃が始まる時刻は、ふつう 100 フレーム以上前に分かる。

しくみ:
  - 一覧が分かったら、攻撃の始まり + 弾などが危なくなるまで（ATTACKS）に、エキストラアタックが相手の自機の所に届くよう、放す時刻と
    溜め始める時刻を決める。届くまでのフレーム数は、相手の編隊に合わせる溜め撃ち（ChargeEX）の表（perfect/charge_ex.json の land）を使う。
  - 手が空いていれば、一覧が分かる前から溜め始める（EARLY_LIST）。ただし、どの攻撃になっても、段階 3 になる前に放せる時刻からだけ。
    間に合わない攻撃だと分かったら、段階 2 の前にやめる。
  - 相手がボスをひるませると、残りの待機が飛ばされて攻撃が早まる。毎フレーム見直して、段階 2 になっていればすぐ放す。
  - 攻撃の終わり + TAIL までに届かないなら、溜めない。
  - リアリーの炎（段階 12）だけは、ボスが炎を出し始める位置に着いた瞬間（EXACT）に、最初のエキストラアタックが相手の自機の高さまで
    落ちてくるように、ぴったり合わせる。落ちてくるまでは式で計算し（_fall）、手順は待たずにやめる。

段階 2 の溜め撃ちの優先順位（高い順）: 相手の編隊 12 に合わせるもの（ChargeEX）、ボスの攻撃に合わせるもの（ここ）、そのほか（ChargeEX の泡の編隊）
  - 編隊 12 が来るとき（_first）は、ChargeEX を止めない。溜めている途中で ChargeEX が溜め始めたら、溜めたゲージごと渡す。
    編隊 12 の分のゲージの上限が残らないなら、溜め始めない。
  - 泡の編隊のために ChargeEX が先に溜めていれば、引き継ぐか、放して溜め直す（_take_over）。
  - ボスが返された・倒されたら、段階 2 になる前なら放してやめる（ゲージの上限は減らない）。段階 2 になっていれば放す。
  - 段階 3 になる前に放す（段階 3 は、上限を $2000 使う）。

自分の編隊の手順とのぶつかり方:
  - 手順のショットが残っているときは、最後のショットまで待っても間に合うなら待ち、最後のショットからそのまま押し続ける。
  - 待つと間に合わないなら、手順をやめて溜める（--boss-charge-plan-first なら、溜めずに手順を続ける）。
  - 溜めている間に始まった手順は、最初のショットの前に放せるなら、そのまま続ける。放せないなら、上と同じ。
  - 自分のフィールドのオーブ・フィーバー中・相手のボスを撃っている間・ほかの溜め撃ちが動く間は使わない。

記録: "[boss-charge] ..."。対戦の終わりに "[agent] boss charge: {...}"。
"""
import math

import tss_perfect as P
from tss_charge import OPP_SCRIPT, opp_next
from tss_perfect_play import plan_shots

GAUGE, GAUGE_MAX = 0xD088, 0xD08A
MY_CHAR, MY_STATE, MY_L, MY_SPEED_CORR = 0xD007, 0x5940, 0xD212, 0xD22C
FEVER_ON, FEVER = 0xD251, 0xD252
MY_BOSS, MY_BOSS_RETURNED = 0xDC00, 0xDC03     # 自分のボスが出ている / 返された
BODY = 0x0B00                                  # 自分のボスの本体（相手のフィールド）
OPP_P1 = 0x2500                                # 相手の自機（Y・X）
FIRE = 16
LEVEL = 0x1000
STEP_RATE = 0x40
WAIT, STAGGER = 10, 1                          # ボスの段階: 待機・ひるみ
LIST_LEAD = 41                                 # 一覧の番地が入ってから、最初の項目が始まるまで
STAGGER_LEN = 21
RAM_LEN = 100                                  # 表にない攻撃の長さ

# ボスのキャラクター → 攻撃の段階 → (弾などが危なくなるフレーム, 攻撃の長さ)。攻撃が始まったフレームを 0 とする（docs/boss_attacks.md の 9 章の実測）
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

# ボスのキャラクター → 行動の一覧ごとの、最初の攻撃 (段階, その前の待機のフレーム数)（docs/boss_attacks.md の 6 章）。一覧がまだ分からない間に使う
_RAB = [(11, 90), (13, 0), (12, 240), (14, 180)]
LISTS = {
    0: _RAB, 10: _RAB, 1: [(12, 180), (13, 0), (14, 180)], 2: [(11, 180), (12, 180), (13, 180)],
    3: [(11, 180), (12, 120), (13, 60)], 4: [(11, 180), (13, 0), (12, 180), (14, 120)], 5: [(12, 180), (11, 180), (13, 0)],
    6: [(13, 60), (12, 180), (14, 150)], 7: [(11, 180), (13, 0), (12, 180)], 8: [(11, 60), (13, 60), (12, 180), (14, 90)],
    9: _RAB + [(15, 180)], 11: [(13, 0), (12, 120), (11, 120)], 12: [(11, 180), (12, 120), (13, 120)],
}


# ボスのキャラクター → 攻撃の段階 → ぴったり合わせるフレーム（攻撃が始まったフレームを 0 とする）。
# リアリーの炎: ボスは 32 フレーム目に、炎を出し始める位置（画面の端）に着き、36 フレーム目から 4 フレームごとに 8 つの炎を出す
EXACT = {5: {12: 32}}
FIRST = (12,)                                  # ボスの攻撃より先に溜め撃ちを使う、相手の編隊


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


class BossCharge:
    EXACT_ON = True          # EXACT の攻撃は、ぴったり合わせる（--no-boss-charge-exact で、ほかの攻撃と同じにする）
    EXACT_TOL = 4            # EXACT のとき、手順や爆発を待って遅れてよいフレーム数（早く放してよいフレーム数も同じ）
    OPP_Y = 0x6400           # EXACT のとき、相手の高さは、今の高さとこの高さの真ん中とみる（放した後も上下に動くので。記録の人間の動きで、
                             # 落ちてくるまでの見込みの誤差が平均 9.3 → 7.6 フレーム）
    FEVER_OK = False         # フィーバー中も溜める（--boss-charge-fever。合う回数は増えるが、攻撃の合計は減る）
    PLAN_FIRST = False       # 手順とぶつかったら、手順を続ける（--boss-charge-plan-first）
    TAIL = 20                # 攻撃の段階が終わってから、これだけ後までに届けばよい（弾がまだ残っている）
    EARLY = 40               # 自分のフィールドが空いていれば、これだけ早く溜め始めてよい（段階 2 のまま待つ）
    EARLY_LIST = True        # 一覧が分かる前でも、手が空いていれば溜め始める（--no-boss-charge-early）
    LIST_AT = 97             # ボスを送ってから、最初の項目が始まるまで
    HOLD_FULL, HOLD_EXTRA = 56, 100   # 段階 2 のまま待てるフレーム数（ゲージの上限が満タンのとき = 段階 3 になる前 / そうでないとき）
    START_PAD = 2
    NEAR_LEVEL3 = 3 * STEP_RATE
    SHOT_MARGIN = 4          # 手順のショットの、これだけ前までに放す
    CHECK_T = 60             # 放してよいかの先読みのフレーム数
    CHECK_EVERY = 3
    CHECK_WAIT = 15          # 放すとパーフェクトを壊すとき、これだけまで待つ
    RELEASE_FRAMES = 2
    COOLDOWN = 20

    def __init__(self, sim, charge, log=print):
        """charge: ChargeEX（キャラクターごとの値の表を使う。--no-charge-ex のときも、表だけのために作ったものを渡す）"""
        self.sim, self.tab, self.log = sim, charge, log
        self.state = "idle"               # idle / hold / release
        self.want = None                  # このフレームの A: None（触らない）/ "hold" / "release"
        self.plan_mode = False
        self.skip_plan = False            # 新しい手順を始めない（溜め撃ちを優先して手順をやめた）
        self.last_fire = False
        self.boss = None                  # 今のボス: dict(items, at（攻撃の始まり）, stage, hit, end, done, returned)
        self.watch = None
        self.prev_gauge = 0
        self.rel_left = self.cool = 0
        self.last_check = -99
        self.t0 = self.now = 0
        self.items = {}
        self.reach = []                   # 届いた時刻 − 攻撃の始まり
        self.exact = []                   # EXACT の攻撃: 相手の高さまで落ちてきた時刻 − 狙った時刻
        self.stats = {"bosses": 0, "attacks": 0, "started": 0, "early": 0, "fired": 0, "in_attack": 0, "too_late": 0, "orb": 0, "plan": 0,
                      "plans_stopped": 0, "returned": 0, "cancelled": 0, "lost": 0, "sims": 0, "taken": 0, "given": 0}

    # --- ボスの行動 ----------------------------------------------------------------------------------------
    def _list(self, addr):
        """行動の一覧 [(段階, フレーム数), ...]"""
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
        """自分のボスの、次の（今の）攻撃の始まりの時刻を見直す"""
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
        """リアリー: 放してから、3 発のどれかが、相手の自機の高さ（$1000 上）まで落ちてくるまでのフレーム数。
        9 フレームごとに 1 発出て、63 フレーム後から、画面の上端（$A800）から一定の加速度（2 * $3000 / T / T）で落ちる。
        T は docs/05_realy_till.md の 5 章の式（Hit 数 4・6・8）。シミュレーターの 1 万回の実測との差は 2 フレーム以内"""
        d = math.sqrt(max(0, 0xA800 - 0x1000 - (_u16(ram, OPP_P1) + self.OPP_Y) / 2) / 0x3000)
        lp = ram[MY_L] + ram[MY_SPEED_CORR]
        return round(min(9 * k + 63 + d * max(42, 90 - 4 * (4 + 2 * k) - lp) for k in range(3)))

    @staticmethod
    def _first(ram, charge):
        """相手の編隊 12 に合わせる溜め撃ち（ChargeEX）が、予定されている・動いている、または相手の次の編隊が 12 か"""
        if charge is None:
            return False
        if charge.plan is not None and charge.state in ("planned", "hold"):
            return charge.plan.get("script") in FIRST
        nx = opp_next(ram)
        return ram[OPP_SCRIPT] in FIRST or (nx is not None and nx[0] in FIRST and nx[3] != 0)

    def _take_over(self, st, agent, perfect, charge, b, now, gauge, gmax, n, fever):
        """相手の泡の編隊に合わせる溜め撃ち（ChargeEX）より優先する。溜め始める前ならやめさせ、溜めている途中なら、
        ボスの攻撃に合わせて放せるなら引き継ぎ、早すぎるなら段階 2 の前に放して溜め直す。このフレームの A を決めたら True"""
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
        """放してから、相手の自機の今の位置に届くまでのフレーム数"""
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
        """今のゲージから、押し続けて段階 2 に届くまでのフレーム数"""
        r = int((self.tab._char(ch) or {}).get("rate", STEP_RATE)) or STEP_RATE
        n = 0
        if gauge < LEVEL:
            n = math.ceil((LEVEL - gauge) / r)
            gauge = LEVEL
        return n + max(0, math.ceil((2 * LEVEL - gauge) / STEP_RATE))

    # --- 毎フレーム: ChargeEX・OrbCharge の後、手順（PerfectPlayer.step）より先に呼ぶ ------------------------------------
    def update(self, st, agent, perfect=None, charge=None, orbc=None):
        """このフレームの A の押し方（self.want）を決める。ふだんの動きなら agent.charge_fire も決める"""
        self.want = None
        if charge is None and orbc is None:
            agent.charge_fire = None
            agent.fire_hold = False
            self.sim.p2_or = 0
        self._update(st, agent, perfect, charge, orbc)
        if self.want == "hold" and self.plan_mode:
            self.sim.p2_or = FIRE              # 手順の側の先読みも、押し続けたことにする
            agent.fire_hold = True
        if self.state == "idle":
            self.skip_plan = False
        elif self.skip_plan and perfect is not None:
            perfect.charge_hold = True

    def quit(self, st, frames):
        """避けるために、溜めるのをやめて撃つことにした（Agent.CHARGE_QUIT）: frames フレームの間は溜め始めない。
        段階 2 で放したなら、この攻撃には使い終わったことにする"""
        if self.state == "hold":
            self.stats["lost"] += 1
            self.log(f"[boss-charge] f{st.frame}: stop charging to dodge (gauge {self.prev_gauge:#06x})")
            if self.boss is not None and self.prev_gauge >= 2 * LEVEL:
                self.boss["done"] = True
            self.state = "idle"
        self.want = None
        self.cool = max(self.cool, self.now + frames)

    def interrupted(self):
        """ほかのしくみ（BossLure）が、このフレームの入力を決めた"""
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
        # --- 溜め始めるか ---
        if b is None or b["done"] or gmax < 2 * LEVEL:
            return
        if first and gmax < 3 * LEVEL:
            b["why"] = "the opponent's formation 12"       # 撃つと、編隊 12 に合わせる分のゲージの上限が残らない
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
            # 一覧はまだ分からない: 間に合う攻撃のどれになっても、段階 3 になる前に放せる時刻から、手が空いていれば溜め始める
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
                return                             # ザコがいる間は、待つと EXACT の攻撃に間に合わなくなるときだけ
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
                return                             # 最後のショットまで待つ
            self._stop_plan(st, perfect)
        self.state, self.t0, self.prev_gauge = "hold", now, 0
        b["why"] = None
        self.stats["started"] += 1
        self.log(f"[boss-charge] f{st.frame}: start charging (character {ram[MY_CHAR]}, gauge max {gmax:#06x}): our boss attacks "
                 f"(stage {b['stage']}) in {b['at'] - now} frames; level 2 in {n}, release at +{max(n, rel - now)}, land {land}")
        self._press(agent, "hold")
        if charge is not None and not first:
            charge.cool_until = max(charge.cool_until, now + self.COOLDOWN)

    # --- 内部 ---------------------------------------------------------------------------------------------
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
            # 攻撃がまだ分からないうちに放したときは、"at" は None で "len" はない（分かったら _watch で入れる）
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
            charge.cool_until = max(charge.cool_until, now + self.COOLDOWN)     # 溜めている間、ChargeEX は溜め始めない
        lv = gauge // LEVEL
        if b is None or b["returned"]:
            self._release(st, agent, gauge, "our boss was returned or is gone")
            return
        if self.tab._own_orb(ram, perfect) and lv < 2:
            self._release(st, agent, gauge, "an orb comes on our own field, and it comes first")
            return
        if first and gmax < 3 * LEVEL and not plan:
            # 溜めている間に、次が編隊 12 だと分かった: 撃つと、編隊 12 の分のゲージの上限が残らない
            if lv < 2:
                self._release(st, agent, gauge, "keep the gauge maximum for the opponent's formation 12")
                return
            if now - b.setdefault("ready12", now) < self.HOLD_EXTRA:
                self._press(agent, "hold")             # ChargeEX が溜め始めたら、このゲージを渡す
                return
        n = self.frames_to(gauge, ram[MY_CHAR])
        exact = b.get("exact") is not None
        land = self._land(ram, exact) or 0
        if b["at"] is None:
            rel = now + 999                    # 一覧がまだ分からない
        else:
            rel = b["at"] + b["hit"] - land
            if lv < 2 and not b.get("ok"):
                if now + n + 1 > b["at"] + b["len"] + self.TAIL - land:
                    self.stats["too_late"] += 1
                    self._release(st, agent, gauge, f"cannot reach this attack (stage {b['stage']})")
                    return
                b["ok"] = True                 # 後でひるんで攻撃が早まっても、溜めたものは使う
        early = "before our boss's attack is known" if b["at"] is None else f"{rel - now} frames early"
        if plan:
            # 手順の次のショットの前に放せるか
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
        """今放しても、押し続けたときと比べて、爆発の外で倒れるザコ（出た数 - 爆発で倒れた数 - 残っている数）が増えないか"""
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
        """放した後: 当たり判定の出たエキストラアタックが、相手の自機の近くに来た時刻を見る"""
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
        """送る A を決める（手順・ふだんの動きの後に呼ぶ）"""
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
