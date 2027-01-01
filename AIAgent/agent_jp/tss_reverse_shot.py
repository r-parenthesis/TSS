"""
Twinkle Star Sprites  ティンカー＆リンカー（キャラクター 6）: 自陣の下端からはみ出したリバースアタックを溜め撃ちで壊し、速いエキストラ
アタックを送る（REVERSE_SHOT。--no-reverse-shot で止める。2026-12-26 に作り直し）

ティンカー＆リンカーのエキストラアタックは、自陣の上端か下端の外（Y > $A800 / Y < $5000）で出ると、直進する型になり、到達フレーム数が
半分になる（docs/06_tinker_linker.md の 5 章）。リバースアタックをショットで壊すと、エキストラアタックは壊れた位置から出る。そこで、
リバースアタックが下端を通り過ぎてから消える（Y = $3800）までの間に、段階 1 の溜め撃ち（A を放したフレームの方向入力で 8 方向に
撃ち分けられる。威力 5 で貫通する）を当てる。

しくみ（ゲームの先読み = シミュレーターは使わない。どれも位置と移動量の足し算だけ）:
  - リバースの通り道（_path）: 動き方は 3 種類で、どれも式で書ける。放物線・垂直落下は落ちる加速度が一定、斜めは等速（上端で反射）。
    垂直落下は、狙う X（+$4A）と加速度（+$8E）が最初から入っている。下端を越えるまでの時間と、そのときの X を求める（_exit）。
  - 溜める: 下端を越えるリバースに溜め終わりが間に合うとき（出現中・送られてくる途中のものを含む）だけ、手が空いていれば A を押し続ける。
    手が空いているのは、手順（パーフェクト）の実行中なら、残りのショットがないときと、次のショットまで GAP フレーム以上あるとき。手順の間で
    なければ、自分のフィールドにザコがいないとき、残ったザコが連爆で倒れるのを待っているとき、パーフェクトがもう取れない編隊のとき（LOOSE）。
    溜めている途中でねらえるリバースがなくなったら、すぐふだんの撃ち方に戻る。
  - 放す: 段階 1 になっていて、今放すと、下端の外（Y < BELOW）で溜め撃ちが最初に当たるリバースがある方向があれば、そこへ放す。
    下端より上で先に当たる方向には放さない（遅いエキストラアタックになるため）。下端に着く前や溜め撃ちが当たる前に、画面の横の外
    （X >= $E800）で消えるリバースはねらわず、そのために溜めることもしない。
  - 動く: 手順の間でなければ、下端を越えるリバースがある間、下端の行へ動いておく（goal_for）。横や斜め下へ撃っても、下端の外に届く。
  - 捨てる: 段階 2 の手前（ゲージの上限が減る）か、手順の次のショットの前、ねらえるリバースがなくなったときは、放して捨てる。手順の
    実行中と連爆を待っている間はザコのいない方向（下を優先）、そのほかは真上（ザコやノーマルアタックを撃つ）。
  - パーフェクトを崩さないために、手順の実行中と連爆を待っている間は、今の移動量で進むとしたザコに当たりそうな方向へは放さず、押し始めの
    通常のショットがザコに当たりそうなときは押し始めない（_blocked。おおまかな見積もり）。
  - 優先: 自分のオーブ・編隊 12 などに合わせる溜め撃ち（ChargeEX）・ボスの攻撃に合わせる溜め撃ち（BossCharge）・オーブの溜め撃ち
    （OrbCharge）・ボスアタックを狙う動き（BossLure）が動いている間は、溜めない。それらが段階 1 以上で放すときも、下端の外の
    リバースに当たる方向、なければザコのいない方向にする（AIM_OTHERS）。
  - 手順の側の先読みには、ゲージを 0 にした局面を渡す（A を放しても溜め撃ちが出ないので、溜めていないときと同じ見込みになる）。

使い方: tss_p2_agent.py が既定で使う（自分がティンカー＆リンカーのときだけ動く。--no-reverse-shot で止める）。
記録: "[reverse-shot] ..."。対戦の終わりに "[agent] reverse shot: {...}"。
"""
import math
import time

import tss_perfect as P

CHAR = 6
MY_CHAR = 0xD007
GAUGE, GAUGE_MAX = 0xD088, 0xD08A
Q2_WR, Q2_BUF = 0xDAF1, 0xDB00                    # 2P が送る攻撃の待ち行列
Q1_RD, Q1_WR, Q1_BUF = 0xCAF0, 0xCAF1, 0xCB00     # 1P が送る攻撃の待ち行列
FIRE = 16
LEVEL1 = 0x1000
RATE, STEP_RATE = 0x48, 0x40
KIND_REVERSE = 11
BOTTOM, GONE = 0x5000, 0x3800                     # 自陣の下端 / アタックが消える高さ
RIGHT_GONE = 0xE800                               # 画面の右の外で、アタックが消える X
CENTER = 0x9000                                   # 1P と 2P の境目
LEFT, RIGHT = 0x9800, 0xD000                      # 自機の動ける範囲の左右の端
REFLECT = 0xAC00                                  # 斜めのアタックが反射する高さ
DROP_Y = 0xA280                                   # 垂直落下のアタックが落ち始める高さ（およそ）
# 方向の入力 -> (1 フレームの移動量 X, Y, 箱の半分 X, Y)。docs/06_tinker_linker.md の 4 章
SHOTS = {1: (0, 0x300, 0x400, 0x800), 2: (0, -0x300, 0x400, 0x800), 4: (-0x300, 0, 0x800, 0x400), 8: (0x300, 0, 0x800, 0x400),
         5: (-543, 543, 0x600, 0x600), 9: (543, 543, 0x600, 0x600), 6: (-543, -543, 0x600, 0x600), 10: (543, -543, 0x600, 0x600)}
AIM_DIRS = (2, 6, 10, 4, 8)                       # ねらう方向（下端の外に届くもの）
DUMP_DIRS = (2, 6, 10, 4, 8, 5, 9, 1)             # 捨てる方向の順（下の方がザコに当たりにくい）
NAMES = {1: "up", 2: "down", 4: "left", 8: "right", 5: "up-left", 9: "up-right", 6: "down-left", 10: "down-right"}
REV_BOX = (0x200, 0x200, 0x280, 0x300, 0x380)     # レベル -> リバースの箱の半分
NORMAL_SHOT = (0, 0x2F0, 0x400, 0x400)


def _u16(ram, a):
    return (ram[a] << 8) | ram[a + 1]


def _s16(ram, a):
    v = (ram[a] << 8) | ram[a + 1]
    return v - 0x10000 if v & 0x8000 else v


class ReverseShot:
    BELOW = BOTTOM - 0x40     # 溜め撃ちが最初に当たるとき、リバースがこれより下にいること
    MARGIN = 0x80             # 箱の重なりの余裕
    LOOK = 34                 # 溜め撃ちの通り道を見るフレーム数
    GUARD = 0x1F80            # 段階 2（$2000）の手前。ここまでに放す
    DUMP_LEAD = 12            # GUARD・手順の次のショットの、これだけ前から、捨てる方向を探す
    GAP = 64                  # 手順の次のショットまでこれだけあれば、間に溜める（0 なら使わない）
    SHOT_MARGIN = 3           # 手順のショットの、これだけ前までに放す
    TIMED_LEAD = 45           # 当たる時刻で決まる手順: 撃つのは、当たる時刻のこれだけ前より後
    ZAKO_BOX = 0x500          # ザコの箱の半分（余裕を含む）
    ZAKO_LOOK = 24            # ザコに当たらないかを見るフレーム数
    COOLDOWN = 3
    AIM_OTHERS = True
    EARLY = 4                 # 溜め終わるのが、リバースが下端を越えてからこのフレーム数までなら間に合う
    LOOSE = True              # 手順の間でなく、ザコがいるとき: 段階 1 になってから LOOSE_KEEP フレームの間に、下端を越えるリバースが
    LOOSE_KEEP = 20           # あれば溜める
    MOVE = 50                 # 手が空いていて、このフレーム数の間に下端を越えるリバースがあれば、ねらえる位置へ動く（0 なら動かない）
    MOVE_Y = 0x5100           # その位置の高さ（下端の行。横へ撃っても、下端の外のリバースに届く）
    MOVE_GAP = 0x900          # リバースの落ちてくる X から横に離れる幅
    LOOSE_NEW = True          # 同じく、出現中（まだ動き出していない）のリバースがあれば溜める（動き出してからでは間に合わないことが多い）
    GRACE = 10                # ザコが出てから、手順が始まるのを待つフレーム数（この間は捨てない）

    def __init__(self, log=print):
        self.log = log
        self.want = None              # このフレームの A: None（触らない）/ "hold" / "release"
        self.dir = None               # 放すフレームに押す方向
        self.holding = False
        self.last_fire = False
        self.owed = False             # 押し続けていて撃てなかった手順のショットを、次のフレームに撃つ
        self.now, self.cool = 0, 0
        self.saved_ram = None
        self.ctx = None               # このフレームの (手順の実行中か連爆を待っている間か)。使わないフレームは None
        self.vel = {}                 # リバースの枠 -> (時刻, 縦の移動量, 縦の加速度)
        self.zako_at = None           # 自分のフィールドにザコが出た時刻（いなければ None）
        self.wr = None
        self.paths = []               # (通り道, 下端を越えるまでのフレーム数と X)
        self.below = set()            # 下端を越えたリバースの枠（集計用）
        self.stats = {"reverses": 0, "below": 0, "below_ready": 0, "aimed": 0, "targets": 0, "fast": 0, "slow": 0, "charged": 0, "dumped": 0, "aim_others": 0,
                      "delayed_shots": 0, "press_ng": 0, "move_frames": 0, "hold_frames": 0, "ready_frames": 0, "frames": 0, "ms_sum": 0.0, "ms_max": 0.0}

    # --- 局面を見る -------------------------------------------------------------------------------------------
    @staticmethod
    def _field(ram, kinds, base=P.P2F):
        return [o for o in range(base, base + 30 * 0x100, 0x100) if ram[o + 0x28] and ram[o + 0x7B] in kinds]

    @staticmethod
    def _queued(ram):
        """相手の送る攻撃の待ち行列にあるリバースアタックの数"""
        n, rd, wr = 0, ram[Q1_RD] & 31, ram[Q1_WR] & 31
        while rd != wr:
            n += ram[Q1_BUF + 8 * rd + 6] == 2
            rd = (rd + 1) & 31
        return n

    def _path(self, ram, o):
        """リバースの通り道: (始まるまでのフレーム数, X, Y, 横の移動量, 縦の移動量, 縦の加速度, 箱の半分)。まだ分からなければ None。
        k フレーム後（始まってから）の位置は (X + 横 k, Y + 縦 k + 加速度 k (k + 1) / 2)"""
        x, y, vx, vy = _u16(ram, o + 2), _u16(ram, o), _s16(ram, o + 0x68), _s16(ram, o + 0x6A)
        t, v0, a = self.vel.get(o, (None, 0, 0))
        if t != self.now:
            a = (vy - v0) // (self.now - t) if t is not None and 0 < self.now - t <= 3 else a
            self.vel[o] = (self.now, vy, a)
        if not (vx or vy):
            return None                                       # 出現のアニメーション
        b = REV_BOX[min(ram[o + 0x7A], 4)]
        kind = ram[o + 0xA1]
        if kind == 1:                                         # 斜め: 等速。上端で反射する
            if vy > 0:
                k = max(0, (REFLECT - y) // vy)
                return k, x + vx * k, REFLECT, vx, -vy, 0, b
            return 0, x, y, vx, vy, 0, b
        if kind == 2 and ram[o + 0x40] < 3:                   # 垂直落下: 狙う X まで横に動いてから落ちる
            gx, g = _u16(ram, o + 0x4A), abs(_s16(ram, o + 0x8E))
            if not g:
                return None
            k = abs(gx - x) // abs(vx) if vx else 0
            return k, gx, min(y, DROP_Y) if ram[o + 0x40] == 2 else DROP_Y, 0, -2 * g, -g, b
        if a > 0:
            a = 0
        return 0, x, y, vx, vy, a, b

    @staticmethod
    def _exit(p):
        """通り道から: 自陣の下端を越えるまでのフレーム数と、そのときの X。越えない・その前に画面の横の外で消える・まだ相手の側に
        いて壊せないなら None（ねらわない・そのために溜めない）"""
        k0, x, y, vx, vy, a, b = p
        h = y - BOTTOM
        if h <= 0:
            return (k0, x) if x < RIGHT_GONE else None
        if a:
            q = vy + a / 2
            k = (-q - math.sqrt(q * q - 2 * a * h)) / a       # y + q k + a k^2 / 2 = 下端（a < 0）
        elif vy < 0:
            k = -h / vy
        else:
            return None
        k = int(k) + 1
        gx = x + vx * k
        left = LEFT if vx == 0 else CENTER + 0x800 + 4 * (b - 0x180)      # これより左では壊せない（垂直落下は落ち始めれば壊せる）
        return (k0 + k, gx) if left <= gx < RIGHT_GONE else None

    def _hits_below(self, mx, my, d, p):
        """今 d の方向へ放すと、溜め撃ちがこのリバースに最初に当たるのは、下端の外か"""
        k0, x, y, vx, vy, a, b = p
        sx, sy, hx, hy = SHOTS[d]
        hx += b - self.MARGIN
        hy += b - self.MARGIN
        for k in range(1, self.LOOK):
            j = k - k0
            if j < 0:
                continue
            ry = y + vy * j + a * j * (j + 1) // 2
            rx = x + vx * j
            if ry + vy + a * (j + 1) <= GONE or rx + vx >= RIGHT_GONE:      # 当たる前に、画面の外で消える
                return False
            if abs(my + sy * k - ry) < hy and abs(mx + sx * k - rx) < hx:
                return ry < self.BELOW
        return False

    def _aim(self, ram, paths, protect):
        """(下端の外で壊せるリバースの数, 方向)。なければ (0, None)"""
        mx, my = _u16(ram, 0x5902), _u16(ram, 0x5900)
        near = [p for p, e in paths if e is not None and e[0] < self.LOOK - 4]
        best = (0, None)
        if near:
            for d in AIM_DIRS:
                n = sum(self._hits_below(mx, my, d, p) for p in near)
                if n > best[0] and not (protect and self._blocked(ram, mx, my, SHOTS[d])):
                    best = (n, d)
        return best

    def goal_for(self, st, goal):
        """ふだんの動きの目標の位置 (X, Y, "reverse")。なければ None。goal: ほかのしくみが決めた目標（待つ位置のほかは、そちらが先）"""
        ram = st.ram
        if not self.MOVE or self.want != "hold" or ram is None or goal is not None and goal[2] != "wait":
            return None
        left1 = (LEVEL1 - _u16(ram, GAUGE)) // RATE
        es = [e for _p, e in self.paths if e is not None and left1 - 4 <= e[0] <= self.MOVE]
        if not es:
            return None
        gx, x = min(es)[1], _u16(ram, 0x5902)
        if abs(x - gx) < self.MOVE_GAP:
            c = [c for c in (gx - self.MOVE_GAP, gx + self.MOVE_GAP) if LEFT <= c <= RIGHT]
            if c:
                x = min(c, key=lambda v: abs(v - x))
        self.stats["move_frames"] += 1
        return (x, self.MOVE_Y, "reverse")

    def _blocked(self, ram, mx, my, shot):
        """ショットの通り道に、今の移動量で進むとしたザコが入るか（おおまかな見積もり）"""
        sx, sy, hx, hy = shot
        hx += self.ZAKO_BOX
        hy += self.ZAKO_BOX
        for o in self._field(ram, (1, 2, 3)):
            dx, dy = _u16(ram, o + 2) - mx, _u16(ram, o) - my
            vx, vy = _s16(ram, o + 0x68) - sx, _s16(ram, o + 0x6A) - sy
            for k in range(1, self.ZAKO_LOOK, 2):
                if abs(dx + vx * k) < hx and abs(dy + vy * k) < hy:
                    return True
        return False

    def _clear_dir(self, ram, first=None):
        """ザコのいない方向（なければ None）"""
        mx, my = _u16(ram, 0x5902), _u16(ram, 0x5900)
        for d in ((first,) if first in SHOTS else ()) + DUMP_DIRS:
            if not self._blocked(ram, mx, my, SHOTS[d]):
                return d
        return None

    def _plan(self, perfect):
        """実行中の手順の (分かるか, 次のショットまでのフレーム数。もうなければ None)"""
        ctl = perfect.active[2]
        for c in (getattr(perfect, "lure", None), getattr(perfect, "oneshot", None)):
            if c is not None and not getattr(c, "done", False):
                return False, 0
        if perfect.plan_fire_done():
            return True, None
        from tss_perfect_play import plan_shots
        t = getattr(ctl, "frame", None)
        sh = plan_shots(ctl, t) if t is not None else []
        if not sh:
            return False, 0
        return True, min(f for _i, f in sh) - t - (self.TIMED_LEAD if isinstance(ctl, P.TimedController) else 0)

    # --- 毎フレーム: ほかの溜め撃ちの後、手順（PerfectPlayer.step）より先に呼ぶ ---------------------------------------
    def update(self, st, agent, perfect=None, others=False):
        """others: ほかの溜め撃ちのしくみが、A を使っている・使う予定か"""
        t0 = time.perf_counter()
        self.want = self.dir = self.ctx = None
        ram = st.ram
        if ram is None or ram[MY_CHAR] != CHAR:
            self.holding = False
            return
        self._update(st, ram, agent, perfect, others)
        ms = (time.perf_counter() - t0) * 1e3
        self.stats["frames"] += 1
        self.stats["ms_sum"] += ms
        self.stats["ms_max"] = max(self.stats["ms_max"], ms)

    def _update(self, st, ram, agent, perfect, others):
        now = self.now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        self._count(ram)
        revs = self._field(ram, (KIND_REVERSE,))
        for o in [o for o in self.vel if o not in revs]:
            del self.vel[o]
            self.below.discard(o)
            self.stats["reverses"] += 1
        for o in revs:
            if o not in self.below and _u16(ram, o) < BOTTOM:
                self.below.add(o)
                self.stats["below"] += 1
                self.stats["below_ready"] += self.holding and _u16(ram, GAUGE) >= LEVEL1
        paths = []
        for o in revs:
            p = self._path(ram, o)
            if p is not None:
                paths.append((p, self._exit(p)))
        self.paths = paths
        if not (ram[0x5928] and ram[0x2528] and ram[0x597A] == 1) or ram[0x5940] in (5, 6):
            self.holding = False
            return
        plan = bool(perfect is not None and getattr(perfect, "active", None))
        zako = bool(self._field(ram, (1, 2, 3)))
        self.zako_at = None if not zako else now if self.zako_at is None else self.zako_at
        # 残ったザコが連爆で倒れるのを待っていて、撃たない間（Agent.clear_goal）も、溜めてよい
        quiet = bool(not plan and zako and getattr(agent, "clear_hold", False))
        protect = plan or quiet
        self.ctx = (protect,)
        if others:
            self.holding = False                  # 今の溜めは、そのまま渡す
            return
        gauge, gmax = _u16(ram, GAUGE), _u16(ram, GAUGE_MAX)
        known, left = self._plan(perfect) if plan else (True, None)
        boss = getattr(agent, "boss_mode", False)
        left1 = max(0, -(-(LEVEL1 - (gauge if self.holding else 0)) // RATE))       # 段階 1 までのフレーム数
        # 溜め終わってから下端を越えるリバースがあるか（出現中・送られてくる途中のものは、出てから溜め終わる時間があるので数える）
        keep = 200 if gmax < 2 * LEVEL1 else (self.GUARD - max(gauge, LEVEL1)) // STEP_RATE
        due = [e[0] - left1 for _p, e in paths if e is not None and -self.EARLY <= e[0] - left1 <= keep]
        coming = bool(due) or len(paths) < len(revs) or self._queued(ram) > 0
        loose = bool(self.LOOSE and not plan and zako and not quiet
                     and (due and min(due) <= self.LOOSE_KEEP or self.LOOSE_NEW and len(paths) < len(revs)))
        # --- 押し続けているとき ---
        if self.holding:
            limit, why = 999, "level 2 is near"
            if gmax >= 2 * LEVEL1 and gauge >= LEVEL1:
                limit = (self.GUARD - gauge) // STEP_RATE
            if not known:
                limit, why = 0, "the plan's shots are not known"
            elif left is not None and left - self.SHOT_MARGIN < limit:
                limit, why = left - self.SHOT_MARGIN, "the plan shoots next"
            if boss:
                limit, why = 0, "shooting the opponent's boss"
            elif not plan and zako and not loose and not quiet and now - self.zako_at > self.GRACE:
                limit, why = 0, "zako are on our field"
            if gauge < LEVEL1:
                if not coming or limit <= 0 or limit < left1 + self.DUMP_LEAD:
                    self._press(agent, plan, "release")            # 段階 1 になる前なら、何も出ない
                    self.holding = False
                else:
                    self._hold(agent, plan)
                return
            self.stats["ready_frames"] += 1
            n, d = self._aim(ram, paths, protect)
            if n:
                self.stats["aimed"] += 1
                self.stats["targets"] += n
                self._fire(st, agent, plan, d, f"{n} reverse attack(s) below the bottom edge")
                return
            if not coming and not plan:
                limit, why = min(limit, 0), "no reverse attack to wait for"
            if limit <= self.DUMP_LEAD:
                d = self._clear_dir(ram) if protect else 1       # 手順の間でなければ、上のザコやノーマルアタックを撃つ
                if d is not None or limit <= 0:
                    self.stats["dumped"] += 1
                    self._fire(st, agent, plan, d or 2, why + ("" if d else ", zako are in every direction"))
                    return
            self._hold(agent, plan)
            return
        # --- 溜め始めるか ---
        if now < self.cool or gmax < LEVEL1 or boss or not known or left is not None and (not self.GAP or left < self.GAP):
            return
        if not coming or not plan and zako and not loose and not quiet:
            return                                # ねらえるリバースがない間は、ふだんどおり撃つ
        if protect and not self.last_fire and self._blocked(ram, _u16(ram, 0x5902), _u16(ram, 0x5900), NORMAL_SHOT):
            self.stats["press_ng"] += 1
            return
        self.stats["charged"] += 1
        self.holding = True
        self._hold(agent, plan)

    def _count(self, ram):
        """リバースをショットで壊して送ったエキストラアタックの数（段階 3 の記録。下端の外で壊したもの / そうでないもの）"""
        wr = ram[Q2_WR] & 31
        while self.wr is not None and self.wr != wr:
            e = Q2_BUF + 8 * self.wr
            if ram[e + 6] == 3:
                self.stats["fast" if _u16(ram, e + 2) < BOTTOM or _u16(ram, e + 2) > 0xA800 else "slow"] += 1
            self.wr = (self.wr + 1) & 31
        self.wr = wr

    def _press(self, agent, plan, w):
        self.want = w
        if not plan:
            agent.charge_fire = w

    def _hold(self, agent, plan):
        self.stats["hold_frames"] += 1
        self._press(agent, plan, "hold")

    def _fire(self, st, agent, plan, d, why):
        self.dir = d
        self.log(f"[reverse-shot] f{st.frame}: release {NAMES[d]} (gauge {_u16(st.ram, GAUGE):#06x}): {why}")
        self.holding = False
        self.cool = self.now + self.COOLDOWN
        self._press(agent, plan, "release")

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
                bits = bits & ~FIRE if gauge < LEVEL1 else bits & 0xE0 | (self._clear_dir(ram) or 2)
            else:
                bits |= FIRE
        elif self.want == "release":
            bits = (bits & ~FIRE & 0xF0) | self.dir if self.dir is not None else bits & ~FIRE
        elif self.owed:
            self.owed = False
            if plan_mode:
                bits |= FIRE
        elif self.AIM_OTHERS and self.last_fire and not bits & FIRE and gauge >= LEVEL1 and self.ctx is not None:
            # ほかのしくみが放すとき: 下端の外のリバースに当たる方向、なければザコのいない方向
            n, d = self._aim(ram, self.paths, self.ctx[0])
            if d is None and self.ctx[0]:
                d = self._clear_dir(ram, bits & 15)
            if d is not None and d != bits & 15:
                self.stats["aim_others"] += 1
                self.log(f"[reverse-shot] f{st.frame}: aim the charge shot released by another part {NAMES[d]} (gauge {gauge:#06x})"
                         + (f": {n} reverse attack(s) below the bottom edge" if n else ""))
                bits = (bits & 0xF0) | d
        self.last_fire = bool(bits & FIRE)
        return bits

    def quit(self, st, frames):
        """避けるために、溜めるのをやめて撃つことにした（Agent.CHARGE_QUIT）: frames フレームの間は溜め始めない"""
        self.interrupted()
        self.cool = max(self.cool, self.now + frames)

    def interrupted(self):
        """ほかのしくみ（BossLure）が、このフレームの入力を決めた"""
        self.want = self.dir = self.ctx = None
        self.holding = self.owed = False

    def summary(self):
        s = dict(self.stats)
        s["ms_sum"], s["ms_max"] = round(s["ms_sum"], 1), round(s["ms_max"], 2)
        return s
