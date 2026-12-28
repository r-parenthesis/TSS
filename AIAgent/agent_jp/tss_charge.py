#!/usr/bin/env python3
"""
Twinkle Star Sprites  溜め撃ち（段階 2）で、相手の編隊に合わせてエキストラアタックを送る（2026-12-14）

相手（1P）側に、パーフェクトに時間がかかる・接触の危険が大きい編隊（perfect/charge_ex.json の "targets"。今は編隊 12 と、
泡の編隊 32〜39）が出るときに、A を押し続けて溜め、段階 2 で放して、エキストラアタックを送る。

狙い（編隊 12）:
  最初の 4 匹は画面の下で一度止まり、相手の自機の位置へ向かって再び動き出す。その 4 匹目が動き出すフレーム（"aim"。速さ
  ごと。ザコが出たフレームを 0 とする）に、パーフェクトの手順でそのときに相手の自機がいる位置（"where"。速さ・向き・
  相手のキャラクターごと）へ、エキストラアタックが届くようにする。間に合わなければ、再び動き出した 4 匹目が消える
  フレーム（"where" の 2 つ目の値）までに届けばよい（その間で、できるだけ早く）。
  手順の位置は、ライブラリ（tss_perfect_lib.json）で相手のキャラクターに使う最初の手順の、自機の通り道
  （tss_plan_paths.json）から取った。4 匹目が消えるフレームは、相手の自機がその位置にいるものとしてシミュレーターで測った。

狙い（泡の編隊 32〜35。36〜39 は同じ台本）:
  手順は、編隊と同時に出る星コインを取ることが前提。コインは編隊が出たフレームを 0 として 40 で星の面になる。運ばれている
  間は取れず、撃たなければ 49 で放される（速さ・台本・向きによらない）が、手順は運ぶザコを撃つので 21〜48 で放される。
  そこで、相手が星コインを取れるようになる最初のフレーム（40 と、手順でコインが放されるフレームの遅い方。where の
  4 つ目）に、パーフェクトの手順でそのときに相手の自機がいる位置へ届くようにする。"reach": "y" のキャラクター（ヤン・
  グリフォン・ド・ケスベイ）は、当たり判定が出た後に、そのときの星コインの Y（where の 5 つ目。手順をシミュレーターで
  動かして測った）の高さに来る時刻を合わせる。間に合わなければ、星の面が終わる 79 までに届けばよい。
  この編隊は警告の後に来るので、警告の始まり（$C50A が 3 になったフレーム。$C509・$C50B・$C50C はもう次の編隊のもの）で
  決める（"cue": "warning"）。始まりは警告の始まりから "warning_to_start" の predict（121）フレーム後と見込み（記録では
  121〜154。自分のエキストラアタックが相手のフィールドにあっても変わらない）、放す時刻と溜め始める時刻を決める。届くまでが
  狙うフレームより長いキャラクターは、始まる前に放す。見込んだ始まりより後に放すときは、実際に始まるのを見てから決め直す。
  溜め始めるのが間に合わなければ（溜めて届くまでが長いキャラクター・位置）、送らない。
  警告の前から溜め始めるしくみもある（"pre_warning" の "enabled"。"chars" で自分のキャラクターを絞れる）: 警告のカウンタが
  0 のとき（フィールドが片付くと、たいてい警告になる）、警告の始まりからでは間に合わないキャラクターは、残りのザコの数から
  警告の始まりを見込んで溜め始める（"warning_after_n"。見込みの真ん中の値が、時刻どおりに放せる範囲の真ん中に来たとき）。泡の編隊になるのは
  警告の 1/3 ほどで、前もっては分からないので、ならなければ、段階 2 になる前なら段階 1 で放してやめる（エキストラアタックを
  出さない）。

シミュレーターの先読みはしない（1 回に数ミリ秒〜十数ミリ秒かかり、ほかの処理と合わせると長すぎる）。代わりに、毎フレーム
RAM を少し読むだけで決める:
  1. 相手の次の編隊: ゲームは、グループの順番（$C530〜。次の位置 $C508）、グループごとの台本の並び（$C560〜、4 つずつ）と
     使った数（$C550〜）を RAM に持っている。相手の編隊の最中（$C50A が 0 か 1）に読めば、次の通常の編隊が分かる
     （記録で、警告にならないとき、台本と向きはすべて当たった）。向きは編隊ごとに交互、速さは $C212 + $C228
     （フィーバー中は +3、上限 20）。警告のカウンタ（$C250）が 0 のときは、警告になることがあるので、
     警告の始まりで決める（警告にならなければ、始まるのを見てから決める）。
  2. 次の編隊が始まる時刻: 相手の編隊が出し終わった（$C50A = 1）後、相手のフィールドに残っているザコの数 n から
     見込む（"start_after_n"。記録の 10%・50%・90%）。
  3. 溜め始める時刻: 段階 2 で放せる間（ゲージの上限が満タン $3000 なら、段階 2 になってから段階 3 になるまでの 64 フレーム
     のうち HOLD_FULL フレーム。満タンでなければ、段階 2 のまま HOLD_EXTRA フレームまで待つ）に、狙いのフレームが入るよう
     にする。残り n 匹で、始まるまでの 50% の値が、「段階 2 になるまで + 届くまで − aim」と「それ + 段階 2 で待てる分」の
     真ん中以下になったら溜め始める（始まりが見込みより早くても遅くても、ずれにくい）。
  4. 相手の編隊が実際に始まったら（向き $C50C が変わり、$C50A が 2 でも 3 でもなくなったフレーム。警告のときは、向きは
     警告の始まりで変わる）、放す時刻を決め直す:
     放す時刻 = 始まり + aim − 届くまでのフレーム数 + adjust。もう過ぎていれば、段階 2 になったらすぐ放す。
     溜めていなかった（警告の後など）ときは、今から溜めて 4 匹目が消えるまでに届くなら、溜め始める。
  5. 届くまでのフレーム数: "chars" の land（自分のキャラクター・相手の自機の位置ごと。基本の速さ L = 8・14・20 と、
     自分の側の速度補正値 $D22C（0〜24。パーフェクトと時間の経過で増減し、大きいほどエキストラアタックが当たり判定の出た後に
     速く動く）= 0・24 の
     ときの値。間は直線で補う）。$D22C は決めるときの値を使い、相手の編隊が始まったときに決め直す。
     溜めて段階 2 になるまでのフレーム数は、"rate"（P ROM の表の値）から求める。
     ヤン・グリフォン・ド・ケスベイ（"reach": "y"）は、狙った位置に届いたかを Y（フィールドの中の高さ）だけで見る
     （エキストラアタックが乱数で横に大きく動くため。land もそう測った）。
     エキストラアタックは、出てからしばらくは当たり判定がない（多くのキャラクターは、相手のフィールドの下から上の端まで
     上がって一度止まり、そこから下りてくる）。当たり判定が出るのは、物体の +$34 が 0 でなくなってから（放してから
     60〜100 フレームほど）なので、届いたかは、+$96 と +$34 がどちらも 0 でないものだけで見る（land もそう測った）。

溜めている間:
  - パーフェクトの手順は使わない（実行中の手順はやめ、その間に始まった自分の編隊の手順も始めない。溜め始めるのが
    PLAN_GUARD フレーム以内になりそうなら、新しい手順を始めない）。
  - 動きは、ふだんの動き（Agent.decide。危ないものを避ける）で決め、A だけ押し続ける。
  - 放す時刻になったら、RELEASE_FRAMES フレーム A を放す。段階 3 になりそうなら、時刻の前でも放す。
  - 段階 2 の手前で、このまま段階 2 になると放す時刻より前に放すことになる（段階 3 になる・待ちきれない）なら、段階 1 で
    放して（エキストラアタックは出ず、上限も減らない）溜め直す（_too_early。遅れが大きすぎるときは溜め直さない）。
  - 気絶などで溜めが消えたら（ゲージが減ったら）、やめる。始まった編隊が狙った編隊でなければ、段階 2 になる前なら
    段階 1 で放してやめ、段階 2 になっていればすぐ放す
    （編隊 12 のために溜めている間に警告が始まり、泡の編隊になるときは、泡の編隊に合わせて放す）。

放した後は、当たり判定の出たエキストラアタックが狙った位置（手順の自機の位置。"reach": "y" のキャラクターは、その高さ）に届いた時刻を見て、狙ったフレームとのずれをログに書く
（"[charge] ... reached the plan position"。相手の自機の近くに来た時刻も、参考に書く。対戦の終わりの
"[agent] charge attacks:" に、ずれの一覧も出す）。

使い方: tss_p2_agent.py が既定で使う（--no-charge-ex で止める。--charge-config で設定のファイルを変える）。
"""
import json
import math
import os
import statistics
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "perfect", "charge_ex.json")

FIRE = 16
# RAM（$100000 からのずれ）。自分 = 2P（1P 側を操作するときは、tss_side が入れ替えた後の RAM）
GAUGE, GAUGE_MAX = 0xD088, 0xD08A      # 溜めゲージ / その上限（$1000 で 1 段階）
MY_CHAR, MY_L = 0xD007, 0xD212         # 自分のキャラクター / 基本の速さ L
MY_SPEED_CORR = 0xD22C                 # 自分の側の速度補正値（0〜24。パーフェクトと時間の経過で増減する）。大きいほど、放したエキストラアタックが当たり判定の出た後に速く動く
MY_FIELD, MY_FEVER = 0x3400, 0xD252     # 自分のフィールドの物体 / フィーバーの残り（0 でなければフィーバー中）
MY_SCRIPT, MY_SCRIPT_STATE, MY_ORB = 0xD509, 0xD50A, 0xD240   # 自分の台本の番号・状態（3 = 警告）・オーブの準備（1 = この編隊で出る。次の 1 バイトが何匹目か）
MY_STATE = 0x5940                      # 自機の状態（5 はじかれた硬直、6 気絶）
OPP_CHAR = 0xC007                      # 相手のキャラクター
# 相手の台本の状態（0 = 出している最中、1 = 出し終わり、2 = 次を選んだ、3 = 警告）・番号・速さ・向き
OPP_STATE, OPP_SCRIPT, OPP_SPEED, OPP_DIR = 0xC50A, 0xC509, 0xC50B, 0xC50C
# グループの順番の次の位置・順番・グループごとに使った数・グループごとの台本の並び
OPP_GRP_POS, OPP_GRP_LIST, OPP_GRP_USED, OPP_GRP_PERM = 0xC508, 0xC530, 0xC550, 0xC560
OPP_WARN = 0xC250                      # 警告までのカウンタ（0 から減らそうとすると警告）
OPP_L, OPP_LADD, OPP_FEVER = 0xC212, 0xC228, 0xC251   # 次の編隊の速さ = $C212 + $C228（フィーバー中は +3、上限 20）
OPP_P1 = 0x2500                        # 相手の自機（Y・X。$1025xx）
WARN_STATE = 3                         # $C50A = 3: 警告（$C509・$C50B・$C50C は、もう次の編隊のもの）
STEP_RATE = 0x40                       # 段階 1 より先の 1 フレームの増え方（全キャラクター共通）
LEVEL = 0x1000
EX_HIT = 0x34                          # エキストラアタックの物体: 0 でなければ当たり判定がある（出てすぐの登場の動きの間は 0）
COIN_BAND = 0x400                      # コインの高さに来た: エキストラアタックの Y が、コインの Y からこれ以内
CHAR_ALIAS = {0: 10}                   # 相手のキャラクター 0 は、手順の位置を 10 のものとする


def _u16(m, a):
    return struct.unpack(">H", bytes(m[a:a + 2]))[0]


def _monotone(tab):
    """残り n 匹の表 [10%, 50%, 90%] を、n について減らないようにする（n が小さい方からの最大。数の少ない n の
    ばらつきで、多く残っているのに早く始まる見込みにならないように）"""
    out, m = {}, None
    for n in sorted(tab):
        m = list(tab[n]) if m is None else [max(a, b) for a, b in zip(m, tab[n])]
        out[n] = m
    return out


def opp_next(ram):
    """相手の次の通常の編隊 (台本, 向き, 速さ, 警告のカウンタ)。相手の編隊の最中（$C50A が 0 か 1）に読む。読めなければ None"""
    i = ram[OPP_GRP_POS]
    if i >= 8:
        return None
    g = ram[OPP_GRP_LIST + i]
    if g >= 8:
        return None
    k = ram[OPP_GRP_USED + g]
    if k >= 4:
        return None
    sp = min(ram[OPP_L] + ram[OPP_LADD] + (3 if ram[OPP_FEVER] else 0), 20)
    return ram[OPP_GRP_PERM + 4 * g + k], 1 - ram[OPP_DIR], sp, ram[OPP_WARN]


def coin_key(y):
    """land の、星コインの Y の欄（$400 ごとに丸める）"""
    return f"{int(round(y / 0x400)) * 0x400:04x}"


def _where(t):
    """ログ: 狙う位置"""
    return f"(star coin height Y {t['ty']:04x})" if t.get("ty") is not None else f"({t['pos']})"


def opp_zako(ram):
    """相手のフィールドのザコの数"""
    return sum(1 for i in range(30) if ram[i * 0x100 + 0x28] and ram[i * 0x100 + 0x7B] in (1, 2, 3))


class ChargeEX:
    START_PAD = 2         # 放す時刻より、段階 2 になるのをこれだけ早くする
    HOLD_FULL = 60        # ゲージの上限が満タンのとき、段階 2 になってから放せるフレーム数（64 フレームで段階 3）
    HOLD_EXTRA = 120      # 上限が満タンでないとき、段階 2 のまま待つ最大のフレーム数（溜めている間はふだんのショットを撃てない）
    END_MARGIN = 4        # 4 匹目が消えるフレームの、これだけ前までに届かせる
    WAIT_OVER = 90        # 段階 2 で待てる時間をこれだけ過ぎても相手の編隊が始まらなければ、放す
    RELEASE_FRAMES = 2    # 放すときに A を放しておくフレーム数
    NEAR_LEVEL3 = 3 * STEP_RATE   # 上限が満タンで、ゲージがこれだけ $3000 に近づいたら、時刻の前でも放す
    AIM_TOL = 3           # 届いた時刻の集計: 狙いのこれだけ前までは幅の中とする（コインの高さは $400 の幅で見るので、少し前に入る）
    RECHARGE_NEAR = 4 * STEP_RATE   # 段階 2 のこれだけ手前で、このまま段階 2 になると早すぎるかを見る（早すぎれば段階 1 で放して溜め直す）
    COOLDOWN = 30         # 放した後、次を考え始めるまで
    WARN_BIAS_N = 8       # 警告の前の見込みに足すずれ: この対戦の、最近のこれだけの警告の真ん中の値
    ORB_FIRST = True      # 自分のフィールドのオーブを優先する（--no-orb-over-charge で止める。2026-12-24）: 自分の次の編隊でオーブが出ると分かって
                          # から（警告の始まり。$10D240 = 1）オーブが壊れる・逃げるまで、溜め始めない。溜めている途中なら、段階 2 になる前なら
                          # 段階 1 で放してやめ、段階 2 になっていれば、自分の編隊が始まる前に放す。溜めている間は手順を始められず、
                          # ショットも撃てないので、オーブを取り逃した（12/24 のテストプレイ、編隊 25）
    PLAN_GUARD = 120      # 溜め始めるのがこれ以内になりそうなら、自分の編隊のパーフェクトの手順を始めない（途中でやめることになる）

    def __init__(self, path=CONFIG_PATH, log=None):
        self.path = path
        self.log = log or (lambda m: print(m, file=sys.stderr, flush=True))
        self.cfg = json.load(open(path, encoding="utf-8"))
        self.targets = {int(k): v for k, v in self.cfg.get("targets", {}).items()}
        self.chars = {int(k): v for k, v in self.cfg.get("chars", {}).items()}
        self.level = int(self.cfg.get("level", 2))
        self.start_n = {int(k): v for k, v in self.cfg.get("start_after_n", {}).items() if not k.startswith("_")}
        self.warn_n = _monotone({int(k): v for k, v in self.cfg.get("warning_after_n", {}).items() if not k.startswith("_")})
        self.warn_start = int(self.cfg.get("warning_to_start", {}).get("predict", 121))
        # 警告の前から溜め始める（"pre_warning" の "enabled"）
        self.pre_warn = bool(self.cfg.get("pre_warning", {}).get("enabled", False))
        self.pre_warn_chars = self.cfg.get("pre_warning", {}).get("chars")     # 使う自分のキャラクター（null ならすべて）
        self.warn_scripts = sorted(k for k, v in self.targets.items()
                                   if self.targets.get(int(v.get("same_as", k)), {}).get("cue") == "warning"
                                   and "same_as" not in v)
        self.state = "idle"       # idle / planned（溜め始めるのを待つ）/ hold / release
        self.plan = None          # dict: script, speed, dir, pos, aim, end, land, adjust, cf, f0（始まり。見えるまで None）, release, start
        self.cool_until = 0
        self.prev_gauge = 0
        self.rel_left = 0
        self.stats = {"planned": 0, "fired": 0, "late": 0, "skipped_late": 0, "broken": 0, "early_l3": 0, "timeout": 0,
                      "not_target": 0, "pre_warning": 0, "recharge": 0, "cancelled": 0, "orb_first": 0, "quit": 0}
        self.errors = 0
        self.now = 0
        self.prev_dir = None      # 相手の向き（変わったら、次の編隊を選んだ）
        self.pending = False      # 相手の向きが変わり、$C50A が 2・3 でなくなるのを待っている
        self.prev_ost = None      # 相手の $C50A（警告の始まりを見る）
        self.warn_skip = None     # 警告の始まりで、間に合わないので送らないと決めた台本（始まったときに、もう一度考えない）
        self.cur = None           # 相手の今の編隊: (始まりのフレーム, 台本, 速さ, 向き)
        self.watch = None         # 放した後、着弾を見る
        self.land_log = []        # 狙った位置に届いた時刻と、狙ったフレームの差（フレーム。正なら遅い。届かなければ None）
        self.in_window = 0        # そのうち、狙ったフレームから 4 匹目が消えるまでに入った数
        self.near_log = []        # 相手の自機の近くに来た時刻と、狙ったフレームの差（参考）
        self.note_key = None      # 同じことをログに繰り返し書かない
        self.warn_track = None    # 警告のカウンタが 0 で相手の編隊が出し終わってから: 毎フレームの始まりの見込み（50%）
        self.warn_bias_log = []   # 警告の後の編隊ごとの、実際の始まり − 見込み（この対戦の相手の片付ける速さ）

    # ---- キャラクターごとの値 -------------------------------------------------------------
    def _char(self, ch):
        c = self.chars.get(ch)
        if c is not None and "same_as" in c:
            base = self.chars.get(int(c["same_as"]), {})
            c = dict(base, **{k: v for k, v in c.items() if k != "same_as"})
            c["land"] = base.get("land")
        return c

    def charge_frames(self, ch: int) -> int:
        """押し始め（ショットが出てゲージが 0 になるフレーム）から、段階 self.level に届くまでのフレーム数"""
        rate = int((self._char(ch) or {}).get("rate", STEP_RATE)) or STEP_RATE
        return 1 + math.ceil(LEVEL / rate) + (LEVEL // STEP_RATE) * (self.level - 1)

    @staticmethod
    def _interp(xs, vs, x):
        """xs の点の値 vs（None は除く）を直線で補った、x での値。範囲の外は端の値。点がなければ None"""
        pts = [(a, v) for a, v in zip(xs, vs) if v is not None]
        if not pts:
            return None
        if x <= pts[0][0]:
            return pts[0][1]
        if x >= pts[-1][0]:
            return pts[-1][1]
        for (a0, v0), (a1, v1) in zip(pts, pts[1:]):
            if a0 <= x <= a1:
                return v0 + (v1 - v0) * (x - a0) / (a1 - a0)
        return pts[-1][1]

    def land(self, ch: int, L: int, pos: str, corr: int = 0):
        """放してから相手の自機の位置 pos（"X,Y"）に届くまでのフレーム数（L と速度補正値 $D22C の値 corr で補う）と、調整（adjust）。
        分からなければ (None, 0)。land の値は、land_P（$D22C）ごとの [land_L ごとの値] の並び（古い形の [land_L ごとの値]
        だけなら $D22C = 0 のもの）"""
        c = self._char(ch)
        if c is None or not c.get("land") or c["land"].get(pos) is None:
            return None, 0
        rows = c["land"][pos]
        if not rows or not isinstance(rows[0], list):
            rows = [rows]
        lx = self.cfg.get("land_L", [8, 14, 20])
        px = self.cfg.get("land_P", [0])[:len(rows)]
        v = self._interp(px, [self._interp(lx, r, L) for r in rows], corr)
        if v is None:
            return None, 0
        return int(round(v)), int(c.get("adjust", 0))

    def y_only(self, ch: int) -> bool:
        """狙った位置に届いたかを、Y（フィールドの中の高さ）だけで見るキャラクター（"reach": "y"）"""
        return (self._char(ch) or {}).get("reach") == "y"

    def target(self, sc, sp, d, opp_ch, ch, L, corr=0):
        """狙い: dict(aim, end, pos, land, adjust, cue, ty, corr)。設定がなければ None。corr: 自分の速度補正値 $D22C（届くまでを補う）。
        ty: "reach": "y" のキャラクターで、where に星コインの Y があるとき（泡の編隊）、その Y（エキストラアタックがその高さに
        来る時刻を狙う）。ほかは None（手順の自機の位置）"""
        t = self.targets.get(sc)
        if t is None:
            return None
        base = self.targets.get(int(t["same_as"]), {}) if "same_as" in t else t
        oc, key = str(CHAR_ALIAS.get(opp_ch, opp_ch)), f"{sp}/{d}"
        w = t.get("where", {}).get(key, {}).get(oc) or base.get("where", {}).get(key, {}).get(oc)
        if w is None:
            return None
        aim = w[3] if len(w) > 3 else base.get("aim", {}).get(str(sp))     # 4 つ目: 狙うフレーム（泡の編隊）
        if aim is None:
            return None
        ty = None
        lkey = w[2] if len(w) > 2 else w[0]                                # 3 つ目: 届くまでを測った位置（近いもの）
        if len(w) > 4 and self.y_only(ch):                                 # 5 つ目: そのときの星コインの Y
            ty = int(w[4], 16)
            lkey = f"{lkey}|{coin_key(ty)}"
        land, adj = self.land(ch, L, lkey, corr)
        if land is None:
            return None
        return {"aim": int(aim), "end": int(w[1]), "pos": w[0], "land": land, "adjust": adj,
                "cue": base.get("cue", "zako"), "ty": ty, "corr": corr}

    def hold_max(self, gmax):
        """段階 2 になってから放せるまでのフレーム数"""
        return self.HOLD_FULL if gmax >= (self.level + 1) * LEVEL else self.HOLD_EXTRA

    def start_after(self, n):
        """残り n 匹から、次の編隊が始まるまで [10%, 50%, 90%]。表にないほど多ければ None"""
        return self.start_n.get(n)

    # ---- 毎フレーム ---------------------------------------------------------------------------
    def busy(self) -> bool:
        """溜めている・放している、または溜め始めるのが近い（自分の編隊のパーフェクトの手順を始めない）"""
        if self.state in ("hold", "release"):
            return True
        p = self.plan
        if self.state != "planned" or p is None:
            return False
        if p.get("start") is not None:
            return p["start"] - self.now <= self.PLAN_GUARD
        q = p.get("eta")
        return q is not None and q[1] - p["lead_hi"] <= self.PLAN_GUARD

    def quit(self, st, frames):
        """避けるために、溜めるのをやめて撃つことにした（Agent.CHARGE_QUIT）: 予定をやめ、frames フレームの間は溜め始めない"""
        if self.state == "hold":
            self.stats["quit"] += 1
            self.log(f"[charge] f{st.frame}: stop charging to dodge (gauge {self.prev_gauge:#06x})")
            self.state, self.plan = "idle", None
        self.cool_until = max(self.cool_until, self.now + frames)

    def update(self, st, agent, perfect=None):
        """考えるフレームごとに、パーフェクトの手順・ふだんの動きより先に呼ぶ。agent.charge_fire を決める
        （None: ふだんどおり / "hold": A を押し続ける / "release": A を放す）"""
        ram = st.ram
        agent.charge_fire = None
        if ram is None:
            return
        now = st.ticks if getattr(st, "ticks", None) is not None else st.frame
        self.now = now
        in_round = ram[0x5928] != 0 and ram[0x2528] != 0 and ram[0x597A] == 1
        gauge, gmax = _u16(ram, GAUGE), _u16(ram, GAUGE_MAX)
        ch = ram[MY_CHAR]
        if not in_round:
            if self.state != "idle":
                self.log(f"[charge] round over: stop ({self.state})")
            self.state, self.plan, self.prev_dir, self.pending, self.cur, self.watch = "idle", None, None, False, None, None
            self.prev_ost = self.warn_skip = self.warn_track = None
            return
        # 相手の編隊の始まり: 向きが変わり（次を選んだ。警告のときは、警告の始まりで変わる）、$C50A が 2・3 でなくなったフレーム
        ost, odir = ram[OPP_STATE], ram[OPP_DIR]
        prev_ost = self.prev_ost
        warned = ost == WARN_STATE and prev_ost is not None and prev_ost != WARN_STATE
        self.prev_ost = ost
        self._track_warning(ram, now, ost, prev_ost)
        if self.prev_dir is not None and odir != self.prev_dir:
            self.pending = True
        self.prev_dir = odir
        started = False
        if self.pending and ost not in (2, WARN_STATE):
            self.pending = False
            started = True
            self.cur = (now, ram[OPP_SCRIPT], ram[OPP_SPEED], odir)
        if self.watch is not None:
            self._watch_landing(st, now)

        if self.state == "release":
            agent.charge_fire = "release"
            self.rel_left -= 1
            if self.rel_left <= 0:
                self.state, self.plan = "idle", None
                self.cool_until = now + self.COOLDOWN
            return

        if warned:
            self._on_warning(st, now, ch, gmax)
        if started:
            if self.plan is not None:
                self._on_start(st, now, ch, gmax)
            elif self.state == "idle" and now >= self.cool_until and (self.watch is None or self.watch["f0"] not in (None, now)):
                self._react(st, now, ch, gmax)          # 始まる前に放したもの（watch の f0 が None か、今始まった）があれば、溜め直さない

        if self.ORB_FIRST and self._own_orb(ram, perfect):
            if self.state == "idle" or self._yield_to_orb(st, agent, now, gauge):
                return
        if self.state == "hold":
            self._hold(st, agent, now, gauge, gmax)
            return

        if now < self.cool_until or self._char(ch) is None or gmax < self.level * LEVEL or ram[MY_STATE] in (5, 6):
            if self.state == "planned" and gmax < self.level * LEVEL:
                self.state, self.plan = "idle", None
            return
        if self.state == "idle" and ost in (0, 1) and not started:
            self._arm(st, ch, gmax)
        p = self.plan
        if self.state != "planned" or p is None:
            return
        if p.get("start") is None:
            # 始まりがまだ見えない: 相手の残りのザコの数で、溜め始めるかを決める
            q = p["eta"] = self._eta(ram, now, p)
            if q is None or q[1] > p["lead_mid"]:
                return
        else:
            if now < p["start"]:
                return
            if now + p["cf"] + p["land"] > (p["f0"] if p.get("f0") is not None else p["f0_pred"]) + p["end"] - self.END_MARGIN:
                self.stats["skipped_late"] += 1
                self.log(f"[charge] f{st.frame}: could not start charging in time for the opponent's formation "
                         f"{p['script']}: skip")
                self.state, self.plan = "idle", None
                return
        if getattr(agent, "boss_mode", False):
            return                               # 自分のボスを撃っている間は溜めない（待つ）
        self._begin(st, agent, perfect, now, gauge, gmax)

    # ---- 決め方 -------------------------------------------------------------------------------
    def _eta(self, ram, now, p):
        """始まりがまだ見えない編隊の、始まりまでの見込み [10%, 50%, 90%]（フレーム）。相手の編隊が出し終わった後
        （$C50A = 1）だけ（ほかは None）。残りのザコの数 n から見込む"""
        if ram[OPP_STATE] != 1:
            return None
        n = p["n"] = opp_zako(ram)
        q = self.start_after(n)
        if p.get("pre_warning"):
            # 次は警告: 残り n 匹から警告の始まりまで（warning_after_n。残り 0 匹になってからは、その時間を引く）に、
            # 警告から始まるまでと、この対戦のずれを足す
            q = self.warn_n.get(n, q) if self.warn_n else q
            if q is not None:
                if n == 0:
                    el = now - p.setdefault("clear_at", now)
                else:
                    p.pop("clear_at", None)
                    el = 0
                q = [max(0, v - el) + self.warn_start + self.warn_bias() for v in q]
        return q

    def _too_early(self, ram, now, gauge, gmax):
        """段階 2 の手前で: このまま段階 2 になると、放す時刻より前に放すことになる（段階 3 になる・待ちきれない）なら、
        その理由（溜め直す）。放す時刻が決まっていなければ、始まりの見込みの真ん中（50%）で考える。溜め直すと遅れるので、
        遅れても届けばよい最後のフレームまでに届くか、遅れが早すぎる分の 4 倍より小さいときだけ（早すぎると、相手の編隊が
        始まる前に届きやすいので、遅れるより重く見る）"""
        p = self.plan
        late_ok = (self.level * LEVEL - gauge + STEP_RATE - 1) // STEP_RATE + self.hold_max(gmax)
        if p.get("release") is not None:
            rel = p["release"] - now
            why = f"the release time is +{rel}"
        else:
            q = self._eta(ram, now, p)
            if q is None:
                return None
            rel = q[1] + p["aim"] - p["land"] + p["adjust"]
            why = (f"{p['n']} zako left on the opponent's field, its next formation "
                   + ("(if a bubble formation comes) " if p.get("pre_warning") else f"{p['script']} ")
                   + f"likely starts in {q[0]}..{q[2]} frames (median {q[1]}): the release would be at about +{rel}")
        early = rel - late_ok
        late = self.RELEASE_FRAMES + 1 + p["cf"] + self.START_PAD - rel
        if early <= self.AIM_TOL or (late > p["end"] - self.END_MARGIN - p["aim"] and late >= 4 * early):
            return None
        return why + (f"; charging again reaches level {self.level} {late} frames late" if late > 0 else "")

    def warn_bias(self):
        """警告の前の見込みに足すずれ（この対戦の、最近の WARN_BIAS_N 回の真ん中の値。まだなければ 0）"""
        d = self.warn_bias_log[-self.WARN_BIAS_N:]
        return int(statistics.median(d)) if d else 0

    def _track_warning(self, ram, now, ost, prev_ost):
        """警告のカウンタが 0 で相手の編隊が出し終わったら、毎フレーム、残り n 匹からの始まりの見込み（warning_after_n の
        50% + 警告から始まるまで）を覚えておき、警告の後の編隊が始まったら、実際の始まりとの差の真ん中を warn_bias_log に足す。
        この対戦の相手が、記録より遅く（早く）片付けるなら、その分だけ見込みをずらす（溜めているかによらず見る）"""
        tr = self.warn_track
        if ost == 1 and prev_ost == 0:
            tr = self.warn_track = {"pred": [], "warn": None, "clear": None} if ram[OPP_WARN] == 0 else None
        if tr is None:
            return
        if ost == 1 and tr["warn"] is None:
            n = opp_zako(ram)
            if n == 0:
                tr["clear"] = now if tr["clear"] is None else tr["clear"]
            else:
                tr["clear"] = None
            q = self.warn_n.get(n)
            if q is not None:
                el = 0 if tr["clear"] is None else now - tr["clear"]
                tr["pred"].append(now + max(0, q[1] - el) + self.warn_start)
        elif ost == WARN_STATE and prev_ost != WARN_STATE:
            tr["warn"] = now
        elif tr["warn"] is not None and ost not in (2, WARN_STATE):
            if tr["pred"]:
                self.warn_bias_log.append(int(statistics.median(now - t for t in tr["pred"])))
            self.warn_track = None
        elif ost in (0, 2) and prev_ost == 1 and tr["warn"] is None:
            self.warn_track = None               # 警告にならなかった

    def _lead_mid(self, cf, tg, lead_hi):
        """溜め始めから相手の編隊の始まりまでの、狙うフレーム数: 始まりの見込みの真ん中（50%）がここに来たら溜め始める。
        時刻どおりに放せる範囲（放す時刻にちょうど段階 2 になる〜段階 2 で待てる分の終わり）の真ん中（始まりが見込みより早くても
        遅くても、ずれにくい）"""
        return (cf + self.START_PAD + tg["land"] - tg["aim"] - tg["adjust"] + lead_hi) // 2

    def _arm(self, st, ch, gmax):
        """相手の編隊の最中に、次の編隊が送る編隊なら、溜め始める条件を決めておく（始まりはまだ分からない）"""
        ram = st.ram
        nx = opp_next(ram)
        if nx is None:
            return
        sc, d, sp, warn = nx
        if warn == 0 and self.pre_warn and (self.pre_warn_chars is None or ch in self.pre_warn_chars):
            self._arm_pre_warning(st, ch, gmax, d, sp)
            if self.plan is not None:
                return
        if sc not in self.targets:
            return
        if warn == 0:
            key = ("warn", self.cur[0] if self.cur else None)
            if self.note_key != key:
                self.note_key = key
                self.log(f"[charge] f{st.frame}: the opponent's next formation is {sc} unless a warning comes "
                         f"(counter 0): decide when it starts")
            return
        tg = self.target(sc, sp, d, ram[OPP_CHAR], ch, ram[MY_L], ram[MY_SPEED_CORR])
        if tg is None:
            return
        cf = self.charge_frames(ch)
        # 溜め始めから相手の編隊の始まりまでのフレーム数の範囲: 短すぎると 4 匹目が消えるまでに届かず、長すぎると始まる前に放す
        lead_lo = cf + 1 + tg["land"] - (tg["end"] - self.END_MARGIN)
        lead_hi = cf + self.hold_max(gmax) + tg["land"] - tg["aim"] - tg["adjust"]
        lead_mid = self._lead_mid(cf, tg, lead_hi)
        self.plan = dict(tg, script=sc, speed=sp, dir=d, f0=None, start=None, release=None, lead_lo=lead_lo,
                         lead_hi=lead_hi, lead_mid=lead_mid, eta=None, cf=cf)
        self.state = "planned"
        self.stats["planned"] += 1
        self.log(f"[charge] f{st.frame}: the opponent's next formation is {sc}/{d} (speed {sp}): aim to reach "
                 f"{_where(tg)} at +{tg['aim']} into it (by +{tg['end'] - self.END_MARGIN} at the latest; "
                 f"land {tg['land']} at $D22C {tg['corr']}, adjust {tg['adjust']:+d}, charge {cf}); start charging about "
                 f"{lead_mid} ({lead_lo}..{lead_hi}) frames before it starts")

    def _arm_pre_warning(self, st, ch, gmax, d, sp):
        """警告のカウンタが 0（フィールドが片付くと、たいてい警告になる）: 警告の始まりから溜めたのでは泡の編隊に間に合わない
        なら、警告の前から溜め始める条件を決めておく（"pre_warning" の "enabled" が true のときだけ）。
        台本はまだ分からない（泡の編隊になるのは警告の 1/3 ほど）ので、泡の編隊 32〜35 の届くまでの真ん中の値で見込む。
        警告が始まったら、その台本で放す時刻を決め直す（泡の編隊でなければ、段階 2 になったらすぐ放す）"""
        ram = st.ram
        tgs = [t for t in (self.target(s, sp, d, ram[OPP_CHAR], ch, ram[MY_L], ram[MY_SPEED_CORR]) for s in self.warn_scripts)
               if t is not None]
        if not tgs:
            return
        tg = sorted(tgs, key=lambda t: t["land"])[len(tgs) // 2]
        cf = self.charge_frames(ch)
        if cf + self.START_PAD + tg["land"] - tg["aim"] - tg["adjust"] <= self.warn_start:
            return                               # 警告の始まりから溜めて間に合う
        lead_lo = cf + 1 + tg["land"] - (tg["end"] - self.END_MARGIN)
        lead_hi = cf + self.hold_max(gmax) + tg["land"] - tg["aim"] - tg["adjust"]
        lead_mid = self._lead_mid(cf, tg, lead_hi)
        self.plan = dict(tg, script="bubble", speed=sp, dir=d, f0=None, start=None, release=None, lead_lo=lead_lo,
                         lead_hi=lead_hi, lead_mid=lead_mid, eta=None, cf=cf, pre_warning=True)
        self.state = "planned"
        self.stats["planned"] += 1
        self.log(f"[charge] f{st.frame}: the opponent's warning counter is 0: if a warning brings a bubble formation "
                 f"(direction {d}, speed {sp}), aim to reach about {_where(tg)} at +{tg['aim']} into it "
                 f"(land {tg['land']} at $D22C {tg['corr']}, charge {cf}); start charging about {lead_mid} ({lead_lo}..{lead_hi}) "
                 f"frames before it starts (it starts about {self.warn_start} frames after the warning)")

    def _on_warning(self, st, now, ch, gmax):
        """相手の警告が始まった: 次の編隊（$C509）が警告で送る編隊（"cue": "warning"。泡の編隊）なら、始まりを
        警告の始まり + warning_to_start の predict と見込んで、放す時刻と溜め始める時刻を決める"""
        ram = st.ram
        sc, sp, d = ram[OPP_SCRIPT], ram[OPP_SPEED], ram[OPP_DIR]
        if self.state not in ("idle", "planned", "hold") or self._char(ch) is None or gmax < self.level * LEVEL:
            return
        tg = self.target(sc, sp, d, ram[OPP_CHAR], ch, ram[MY_L], ram[MY_SPEED_CORR])
        if tg is None or tg["cue"] != "warning":
            p = self.plan
            if self.state == "hold" and p.get("pre_warning") and p.get("release") is None:
                # 警告の前から溜めていたが、泡の編隊ではない: 段階 2 になったらすぐ放す
                self.stats["not_target"] += 1
                self.log(f"[charge] f{st.frame}: the opponent's warning brings formation {sc}, not a bubble formation: "
                         f"release it (an extra attack only if already at level {self.level})")
                p.update(release=now, script=sc, aim=None)
            return
        f0p = now + self.warn_start
        release = f0p + tg["aim"] - tg["land"] + tg["adjust"]
        cf = self.charge_frames(ch)
        if self.state == "hold":
            # 別の編隊のために溜めていた: 段階 2 を、この編隊に合わせて放す
            p = self.plan
            p.update(tg, script=sc, speed=sp, dir=d, f0=None, f0_pred=f0p, release=release)
            self.log(f"[charge] f{st.frame}: the opponent's warning started: its next formation is {sc}/{d} (speed {sp}), "
                     f"likely starting at +{self.warn_start}: release the charge at +{max(release, p['began'] + cf) - now} "
                     f"(aim +{tg['aim']}, {_where(tg)}, land {tg['land']} at $D22C {tg['corr']})")
            return
        start = release - cf - self.START_PAD
        if max(now, start) + cf + tg["land"] > f0p + tg["end"] - self.END_MARGIN:
            self.stats["skipped_late"] += 1
            self.log(f"[charge] f{st.frame}: the opponent's warning started: its next formation is {sc}/{d} (speed {sp}): "
                     f"too late to charge (the attack would reach at +{now + cf + tg['land'] - f0p} if it starts at "
                     f"+{self.warn_start}, the window ends at +{tg['end'] - self.END_MARGIN}): skip")
            self.state, self.plan = "idle", None
            self.warn_skip = sc
            return
        self.plan = dict(tg, script=sc, speed=sp, dir=d, f0=None, f0_pred=f0p, start=max(now, start), release=release,
                         lead_lo=None, lead_hi=None, eta=None, cf=cf)
        self.state = "planned"
        self.stats["planned"] += 1
        self.log(f"[charge] f{st.frame}: the opponent's warning started: its next formation is {sc}/{d} (speed {sp}), "
                 f"likely starting at +{self.warn_start}: aim to reach {_where(tg)} at +{tg['aim']} into it (by "
                 f"+{tg['end'] - self.END_MARGIN} at the latest; land {tg['land']} at $D22C {tg['corr']}, adjust {tg['adjust']:+d}, charge {cf}); "
                 f"start charging at +{max(now, start) - now}, release at +{max(release, max(now, start) + cf) - now}")

    def _react(self, st, now, ch, gmax):
        """溜める準備をしていなかったのに、送る編隊が始まった（警告の後など）: 今から溜めて間に合うなら溜める"""
        ram = st.ram
        f0, sc, sp, d = self.cur
        skip, self.warn_skip = self.warn_skip, None
        if sc == skip:
            return
        if sc not in self.targets or self._char(ch) is None or gmax < self.level * LEVEL or ram[MY_STATE] in (5, 6):
            return
        tg = self.target(sc, sp, d, ram[OPP_CHAR], ch, ram[MY_L], ram[MY_SPEED_CORR])
        if tg is None:
            return
        self.plan = dict(tg, script=sc, speed=sp, dir=d, f0=None, start=None, release=None, lead_lo=None,
                         lead_hi=None, eta=None, cf=self.charge_frames(ch))
        self.state = "planned"
        self.stats["planned"] += 1
        self._on_start(st, now, ch, gmax)

    def _on_start(self, st, now, ch, gmax):
        """相手の編隊が始まった: 放す時刻を決める"""
        p = self.plan
        f0, sc, sp, d = self.cur
        if sc != p["script"]:
            if self.state == "hold":
                self.stats["not_target"] += 1
                self.log(f"[charge] f{st.frame}: the opponent's formation is {sc}, not {p['script']}: "
                         f"release it (an extra attack only if already at level {self.level})")
                p.update(f0=f0, release=now, script=sc, aim=None)
            else:
                self.state, self.plan = "idle", None
                self._react(st, now, ch, gmax)
            return
        tg = self.target(sc, sp, d, st.ram[OPP_CHAR], ch, st.ram[MY_L], st.ram[MY_SPEED_CORR])
        if tg is not None:
            p.update(tg, speed=sp, dir=d)                # 速さ・向き・$D22C が変わっていれば、届くまでも変わる
        release = f0 + p["aim"] - p["land"] + p["adjust"]
        p.update(f0=f0, release=release)
        if self.state == "hold":
            lv2 = p["began"] + p["cf"]
            self.log(f"[charge] f{st.frame}: the opponent's formation {sc}/{d} (speed {sp}) started "
                     f"{now - p['began']} frames after charging began: release at +{max(release, lv2) - now}"
                     + (f" ({lv2 - release} frames late)" if lv2 > release else ""))
            return
        if now + p["cf"] + p["land"] > f0 + p["end"] - self.END_MARGIN:
            self.stats["skipped_late"] += 1
            self.log(f"[charge] f{st.frame}: the opponent's formation {sc}/{d} (speed {sp}) started: too late to charge "
                     f"(the attack would reach at +{now + p['cf'] + p['land'] - f0}, the window ends at "
                     f"+{p['end'] - self.END_MARGIN}): skip")
            self.state, self.plan = "idle", None
            return
        p["start"] = max(now, release - p["cf"] - self.START_PAD)
        self.log(f"[charge] f{st.frame}: the opponent's formation {sc}/{d} (speed {sp}) started: start charging at "
                 f"+{p['start'] - now}, release at +{max(release, now + p['cf']) - now} (aim +{p['aim']}, "
                 f"{_where(p)}, land {p['land']} at $D22C {p['corr']})")

    def _begin(self, st, agent, perfect, now, gauge, gmax):
        """溜め始める"""
        p = self.plan
        self.state = "hold"
        p["began"] = now
        self.prev_gauge = gauge
        if perfect is not None and getattr(perfect, "active", None) is not None:
            try:
                perfect._finish(False, "charge attack: stop the plan to charge a level-2 shot")
            except Exception:
                perfect.active = None
        if p.get("f0") is None and p.get("f0_pred") is not None:
            self.log(f"[charge] f{st.frame}: start charging (character {st.ram[MY_CHAR]}, gauge max {gmax:#06x}): "
                     f"release at +{max(p['release'], now + p['cf']) - now} (the opponent's formation {p['script']} likely "
                     f"starts at +{p['f0_pred'] - now})")
        elif p.get("pre_warning"):
            q = p["eta"]
            self.stats["pre_warning"] += 1
            self.log(f"[charge] f{st.frame}: start charging (character {st.ram[MY_CHAR]}, gauge max {gmax:#06x}) before "
                     f"the opponent's warning: {p['n']} zako left on the opponent's field; if a bubble formation comes, "
                     f"it likely starts in {q[0]}..{q[2]} frames (median {q[1]}; ok {p['lead_lo']}..{p['lead_hi']}, aim {p['lead_mid']}; "
                     f"{self.warn_bias():+d} from this match's warnings)")
        elif p.get("f0") is None:
            q = p["eta"]
            self.log(f"[charge] f{st.frame}: start charging (character {st.ram[MY_CHAR]}, gauge max {gmax:#06x}): "
                     f"{p['n']} zako left on the opponent's field, its next formation {p['script']} likely starts in "
                     f"{q[0]}..{q[2]} frames (median {q[1]}; ok {p['lead_lo']}..{p['lead_hi']}, aim {p['lead_mid']})")
        else:
            self.log(f"[charge] f{st.frame}: start charging (character {st.ram[MY_CHAR]}, gauge max {gmax:#06x}): "
                     f"release at +{max(p['release'], now + p['cf']) - now}")
        agent.charge_fire = "hold"

    def _own_orb(self, ram, perfect):
        """自分のフィールドにオーブがいるか、今の（警告の）編隊でこれから出るか。フィーバー中は False"""
        if _u16(ram, MY_FEVER):
            return False
        if any(ram[MY_FIELD + i * 0x100 + 0x28] and ram[MY_FIELD + i * 0x100 + 0x7B] == 3 for i in range(30)):
            return True
        sc, orb = ram[MY_SCRIPT], (ram[MY_ORB], ram[MY_ORB + 1])
        if sc == 0xFF or orb[0] != 1:
            return False
        return perfect.orb_k(sc, orb) is not None if hasattr(perfect, "orb_k") else True

    def _yield_to_orb(self, st, agent, now, gauge):
        """自分のオーブの編隊が来た: 溜める予定をやめる。溜めている途中なら、段階 2 の手前では段階 1 以下で放してやめる。
        段階 2 なら、自分の編隊が始まる直前（警告の状態が終わる）までは、狙った時刻を待つ。放した・やめたら True"""
        if self.state == "planned":
            self.state, self.plan = "idle", None
            return True
        lv = gauge // LEVEL
        if lv >= self.level and st.ram[MY_SCRIPT_STATE] == WARN_STATE:
            return False
        self.stats["orb_first"] += 1
        self.log(f"[charge] f{st.frame}: release at level {lv} (gauge {gauge:#06x}): an orb comes on our own field, and it comes first")
        self.state, self.plan = "release", None
        self.rel_left = self.RELEASE_FRAMES - 1
        agent.charge_fire = "release"
        return True

    def _hold(self, st, agent, now, gauge, gmax):
        """溜めている間: 放すかどうか"""
        ram, p = st.ram, self.plan
        if gauge < self.prev_gauge and now - p["began"] > 2:
            self.stats["broken"] += 1
            self.log(f"[charge] f{st.frame}: the charge was lost (gauge {self.prev_gauge:#06x} -> {gauge:#06x}, "
                     f"state {ram[MY_STATE]}): stop")
            self.state, self.plan = "idle", None
            self.cool_until = now + self.COOLDOWN
            return
        if p.get("recharge_left"):
            # 段階 1 で放している（エキストラアタックは出ず、上限も減らない）: 終わったら押し直す
            p["recharge_left"] -= 1
            if not p["recharge_left"]:
                p["began"] = now + 1
            self.prev_gauge = 0
            agent.charge_fire = "release"
            return
        self.prev_gauge = gauge
        lv = gauge // LEVEL
        if lv < self.level and p.get("aim") is None:
            # 送る編隊ではなかった: 段階 2 になる前なら、段階 1 で放してやめる（エキストラアタックを出さない）
            self.stats["cancelled"] += 1
            self.log(f"[charge] f{st.frame}: release at level {lv} (gauge {gauge:#06x}) without an extra attack: "
                     f"the opponent's formation {p['script']} is not a target")
            self.state, self.plan = "release", None
            self.rel_left = self.RELEASE_FRAMES - 1
            agent.charge_fire = "release"
            return
        if lv < self.level and gauge >= self.level * LEVEL - self.RECHARGE_NEAR:
            why = self._too_early(ram, now, gauge, gmax)
            if why:
                # このまま段階 2 になると早すぎる: 段階 1 で放して、溜め直す
                self.stats["recharge"] += 1
                self.log(f"[charge] f{st.frame}: release at level {lv} (gauge {gauge:#06x}) without an extra attack and "
                         f"charge again: level {self.level} now would be too early ({why}; level {self.level} can be held "
                         f"up to +{(self.level * LEVEL - gauge + STEP_RATE - 1) // STEP_RATE + self.hold_max(gmax)})")
                p["recharge_left"] = self.RELEASE_FRAMES
                self._hold(st, agent, now, gauge, gmax)
                return
        why = None
        # 警告から見込んだ始まりより後に放すなら、実際に始まるのを見てから（_on_start で放す時刻を決め直す）
        wait_f0 = p.get("f0") is None and p.get("f0_pred") is not None and p["release"] >= p["f0_pred"]
        if lv >= self.level and p.get("release") is not None and now >= p["release"] and not wait_f0:
            late = now - p["release"]
            why = "on time" if late <= 2 else f"{late} frames late"
            if late > 2 and p["aim"] is not None:
                self.stats["late"] += 1
        elif lv >= self.level and gmax >= (self.level + 1) * LEVEL and gauge >= (self.level + 1) * LEVEL - self.NEAR_LEVEL3:
            why = ("before the opponent's formation started" if p.get("f0") is None else
                   f"{p['release'] - now} frames early") + f" (the gauge was about to reach level {self.level + 1})"
            self.stats["early_l3"] += 1
        elif lv >= self.level and p.get("f0") is None and now >= p["began"] + p["cf"] + self.hold_max(gmax) + self.WAIT_OVER:
            why = "time out (the opponent's formation did not start)"
            self.stats["timeout"] += 1
        if why:
            self.stats["fired"] += 1
            self.log(f"[charge] f{st.frame}: release at level {lv} (gauge {gauge:#06x}), {why}"
                     + (f"; +{now - p['f0']} into the opponent's formation {p['script']}" if p.get("f0") is not None else
                        f"; the opponent's formation {p['script']} likely starts at +{p['f0_pred'] - now}"
                        if p.get("f0_pred") is not None else ""))
            self.state = "release"
            self.rel_left = self.RELEASE_FRAMES
            if self.watch is not None:
                self._watch_done(st)
            xy = [int(v, 16) for v in p["pos"].split(",")]
            self.watch = {"rel": now, "f0": p.get("f0"), "aim": p["aim"], "end": p["end"], "script": p["script"],
                          "target": p["script"], "until": now + 400, "pos": xy, "t_pos": None, "t_pl": None,
                          "y_only": self.y_only(ram[MY_CHAR]), "ty": p.get("ty"),
                          "old": {i for i in range(30) if ram[i * 0x100 + 0x28] and ram[i * 0x100 + 0x7B] == 12}}
            agent.charge_fire = "release"
            self.rel_left -= 1
            return
        agent.charge_fire = "hold"

    def _watch_landing(self, st, now):
        """放した後: エキストラアタックが、狙った位置（手順の自機の位置）に届いた時刻と、相手の自機の近くに来た（着弾した）
        時刻を見て、狙ったフレームとのずれを記録する"""
        w, ram = self.watch, st.ram
        if w["f0"] is None and self.cur is not None and self.cur[0] > w["rel"]:
            w["f0"], w["script"] = self.cur[0], self.cur[1]     # 放した後に、相手の編隊が始まった
            if self.cur[1] != w["target"]:
                w["aim"] = None
        py, px = struct.unpack(">HH", bytes(ram[OPP_P1:OPP_P1 + 4]))
        for i in range(30):
            o = i * 0x100
            ex = ram[o + 0x28] and ram[o + 0x7B] == 12
            if i in w["old"]:                  # 放す前からあったエキストラアタック（前のもの・返されたもの）は見ない
                if not ex:
                    w["old"].discard(i)
                continue
            if ex and ram[o + 0x96] and ram[o + EX_HIT]:
                y, x = struct.unpack(">HH", bytes(ram[o:o + 4]))
                if w["t_pos"] is None and w["ty"] is not None:
                    if abs(y - w["ty"]) <= COIN_BAND:
                        w["t_pos"] = now                         # 星コインの高さに来た
                elif (w["t_pos"] is None and w["pos"] is not None and abs(y - w["pos"][1]) <= 0x1000
                        and (w["y_only"] or abs(x - w["pos"][0]) <= 0x1000)):
                    w["t_pos"] = now
                if w["t_pl"] is None and abs(y - py) <= 0x1000 and abs(x - px) <= 0x1000:
                    w["t_pl"], w["pl"] = now, (px, py)
        if (w["t_pos"] is not None and w["t_pl"] is not None) or now >= w["until"]:
            self._watch_done(st)

    def _watch_done(self, st):
        """着弾を見終わった: ログと集計"""
        w = self.watch
        self.watch = None
        f0 = w["f0"]

        def at(t):
            return "-" if t is None else (f"{t - w['rel']} frames after the release" + ("" if f0 is None else f", +{t - f0}"))
        pl = "" if w["t_pl"] is None else f" (X {w['pl'][0]:#06x}, Y {w['pl'][1]:#06x})"
        if f0 is None or w["aim"] is None:
            self.log(f"[charge] f{st.frame}: the extra attack reached the plan position: {at(w['t_pos'])}; "
                     f"came near the opponent's player: {at(w['t_pl'])}{pl} "
                     + ("(the opponent's formation had not started)" if f0 is None else
                        f"(the opponent's formation {w['script']} is not a target)"))
            if w["aim"] is not None:
                self.land_log.append(None)
            return
        if w["t_pos"] is None:
            self.land_log.append(None)
            res = "did not reach the " + ("star coin height" if w["ty"] is not None else "plan position")
        else:
            t = w["t_pos"] - f0
            d = t - w["aim"]
            ok = w["aim"] - self.AIM_TOL <= t <= w["end"]
            self.land_log.append(d)
            self.in_window += ok
            res = ((f"reached the star coin height (Y {w['ty']:04x})" if w["ty"] is not None else
                    f"reached the plan position ({w['pos'][0]:04x},{w['pos'][1]:04x})" + (" (Y only)" if w["y_only"] else ""))
                   + f" {at(w['t_pos'])} into the opponent's "
                   f"formation {w['script']} (aim +{w['aim']}, {d:+d}; {'in' if ok else 'out of'} the window up to +{w['end']})")
        if w["t_pl"] is not None:
            self.near_log.append(w["t_pl"] - f0 - w["aim"])
        self.log(f"[charge] f{st.frame}: the extra attack {res}; came near the opponent's player: {at(w['t_pl'])}{pl}")

    def summary(self) -> str:
        d = sorted(x for x in self.land_log if x is not None)
        n = sorted(self.near_log)
        return (f"{self.stats}, reaching the plan position vs aim (frames): " + (" ".join(f"{x:+d}" for x in d) if d else "-")
                + f", in the window {self.in_window}/{len(d)}, not reached {self.land_log.count(None)}; "
                  f"near the opponent's player vs aim: " + (" ".join(f"{x:+d}" for x in n) if n else "-")
                + f"; the opponent's warnings vs the estimate (frames): "
                + (" ".join(f"{x:+d}" for x in self.warn_bias_log) if self.warn_bias_log else "-"))
