"""送られた攻撃（kind 10・11）の軌道を、シミュレーターを使わずに式で予測する（2026-12-18）。

手順の実行中、先読み（シミュレーター）の前のふるいに使う（tss_perfect_play.PerfectPlayer の AIM_PREFILTER）。
出る前の攻撃（送る攻撃の待ち行列）を読む queued も置く（tss_p2_agent.Agent の ATT_QUEUE。ファイルの終わりを参照）。

2P のフィールドの物体（$103400 + 枠 × $100）の中の値（記録 7 本から確かめた）:
  +$00 Y、+$02 X、+$0C 縦の速さ、+$0E 横の速さ、+$10 重力（毎フレーム 位置 += 速さ、縦の速さ += 重力）
  +$40 動きの段階、+$41 待っている間に増える数（飛び出すまでの残り = 2 ×（11 − この数）+ 5 フレーム）
  +$4A / +$4C 狙う X / Y（飛び出すときに決まる）
  +$8C 種類 2 が横の速さを落とし始める X（= 狙う X − 4 × 飛び出したときの横の速さ。飛び出すときに決まる）
  +$8E 種類 2 が真下へ落ちるときの重力（飛び出すときに決まる。−12・−22 が多い）
  +$A1 飛び方（0 = 放物線、1 = 天井ではね返る直線、2 = 垂直落下。待っている間から決まっている）
  +$A3 攻撃の強さのような数（待っている間から決まっている）。狙いのずれの幅と、飛ぶ時間ののびに効く
  +$A8 飛ぶ時間の組（待っている間から決まっている）

飛び出すときの決まり:
  飛ぶ時間 N: 基本は +$A8 で決まる（種類 0・2: 0→42, 1→32 / 種類 1: 0→52, 1→42）。
              +$A3 が 6 以下だと、まとめて送られた攻撃の着く時刻をそろえるために長くなることがある（割合は N_EXTRA_W）
  狙う Y: 飛び出す 1 フレーム前の自機の Y
  狙う X: 飛び出す 1 フレーム前の自機の X ＋ 一様な乱数 ±（+$A3 × 4 ドット）。$9800 より左にはならない
  横の速さ: (狙う X − 飛び出す X) ÷ N（0 の方へ切り捨て。以下の割り算も同じ）
  種類 0（放物線）: 縦の速さは飛び出す高さの表（para_vy）。重力 = 2 ×（狙う Y − 飛び出す Y − 縦の速さ × N）÷ N²
  種類 1（天井ではね返る直線）: 縦の速さ = ((CEIL − 飛び出す Y) + (CEIL − 狙う Y)) ÷ N、重力 0、CEIL ではね返る。
              天井より上から出るときは、はね返らずにまっすぐ狙う Y へ（縦の速さ = (狙う Y − 飛び出す Y) ÷ N）
  種類 2（垂直落下）: 縦の速さ = 2 ×（$A400 − 飛び出す Y）÷ (N − 4)、重力 = −縦の速さ ÷ (N − 5)。
              狙う X まで横の速さの 4 倍以内に来たら、重力を +$8E に変えて横の速さを毎フレーム 1/8 ずつ落とし、
              狙う X を越えたところで横に動かなくなり、真下へ落ちる
乱数で決まるのは「狙う X のずれ」「長くなる飛ぶ時間」「種類 2 の落ちるときの重力」の 3 つだけ。
"""
import struct
DOT = 128
NEAR = 20 * DOT        # これより近づいたら「当たりそう」とみなす（中心どうし、X・Y の大きい方）
CEIL = 0xAC00          # 種類 1 がはね返る高さ
DROP_TOP = 0xA400      # 種類 2 は N − 4 フレームでこの高さに上がる
FIELD_LEFT = 0x9800    # 狙う X はこれより左にならない
AIM_STEP = 4 * DOT     # 狙いのずれの幅: ±（+$A3 × 4 ドット）

def w(b, a): return struct.unpack(">H", b[a:a + 2])[0]
def s(b, a): v = w(b, a); return v - 0x10000 if v & 0x8000 else v

def _trunc(a, b):
    """0 の方へ切り捨てる割り算"""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q

# ---------------------------------------------------------------- 飛んでいる攻撃
def fly(y, x, vy, vx, g, n, ceil=CEIL):
    """種類 0・1 を n フレーム進めた位置の並び（1 フレーム後から）。重力 0 のものは天井 ceil ではね返る"""
    out = []
    for _ in range(n):
        y += vy; x += vx
        if g == 0 and vy > 0 and y >= ceil:
            vy = -vy
        else:
            vy += g
        out.append((x, y))
    return out

def fly_drop(y, x, vy, vx, g, n, tx, g2, st=1, vx0=None):
    """種類 2（垂直落下）を n フレーム進めた位置の並び。st は物体の +$40（段階）:
      段階 1: 狙う X まで横の速さの 4 倍以内に来たら段階 2 へ（重力を g2 = +$8E に変える）
      段階 2: 毎フレーム横の速さを（飛び出したときの横の速さ vx0 ÷ 8）ずつ落とし、狙う X を越えたら段階 3 へ
      段階 3: 横に動かず、真下へ落ちる"""
    if vx0 is None: vx0 = vx
    dec = vx0 >> 3 if vx0 >= 0 else -((-vx0) >> 3)
    out = []
    for _ in range(n):
        x0 = x
        y += vy; x += vx
        if st == 2:
            if (vx > 0 and x0 < tx <= x) or (vx < 0 and x0 > tx >= x):
                vx = 0; st = 3
            else:
                vx -= dec
        vy += g
        if st == 1 and abs(tx - x) <= 4 * abs(vx):
            st = 2; g = g2
        out.append((x, y))
    return out

def predict(b, n=90):
    """飛んでいる攻撃（物体の RAM 256 バイト）の、1 フレーム後から n フレームの位置の並び。飛ぶ前なら None"""
    y, x, vy, vx, g = w(b, 0), w(b, 2), s(b, 0x0C), s(b, 0x0E), s(b, 0x10)
    if not (vy or vx or b[0x40] == 3):
        return None
    if b[0xA1] == 2:
        tx = w(b, 0x4A)
        vx0 = (tx - w(b, 0x8C)) // 4
        st = b[0x40] if b[0x40] in (1, 2, 3) else 1
        return fly_drop(y, x, vy, vx, g, n, tx, s(b, 0x8E), st=st, vx0=vx0)
    return fly(y, x, vy, vx, g, n)

def comes_near(traj, path, near=NEAR):
    """軌道 traj（1 フレーム後から）が自機の通り道 path に near より近づく最初の時刻（近づかなければ None）"""
    for t, (ax, ay) in enumerate(traj, 1):
        if t >= len(path): break
        mx, my = path[t]
        if abs(ax - mx) < near and abs(ay - my) < near:
            return t
    return None

def min_gap(traj, path):
    """自機の通り道 path[t]（t = 0 が今）との、いちばん近づいた距離（中心どうし、X・Y の大きい方）とその時刻"""
    best = (1 << 30, None)
    for t, (ax, ay) in enumerate(traj, 1):
        if t >= len(path): break
        mx, my = path[t]
        d = max(abs(ax - mx), abs(ay - my))
        if d < best[0]: best = (d, t)
    return best

# ---------------------------------------------------------------- 飛び出す前の攻撃
N_EXTRA_W = (   # +$A3 の組ごとの、基本の N に足される時間とその割合（記録から）
    ((0, .207), (4, .162), (8, .222), (12, .181), (16, .106), (20, .051), (24, .070)),   # +$A3 <= 4
    ((0, .697), (4, .171), (8, .058), (12, .028), (16, .029), (24, .017)),                # +$A3 5〜6
    ((0, 1.0),),                                                                          # +$A3 >= 7
)
G2_W = ((-22, .288), (-12, .478), (-8, .234))   # 種類 2 の落ちるときの重力とその割合（記録から）

def base_n(kind, a8):
    return ((42, 32), (52, 42), (42, 32))[kind][1 if a8 else 0]

def para_vy(yL):
    """種類 0 の縦の速さ（飛び出す高さの表）"""
    i = yL >> 11
    return 64 * (24 - i) if i <= 20 else (128 if i == 21 else 0)

def straight_vy(yL, ty, N):
    """種類 1 の縦の速さ"""
    if yL >= CEIL:
        return _trunc(ty - yL, N)
    return max(1, ((CEIL - yL) + (CEIL - ty)) // N)

def drop_launch(yL, N):
    """種類 2 の飛び出すときの (縦の速さ, 重力)"""
    vy = _trunc(2 * (DROP_TOP - yL), N - 4)
    return vy, _trunc(-vy, N - 5)

def aim_cdf_for(a3, px0):
    """狙いのずれ（狙う X − 自機の X）が o 以下になる割合を返す関数"""
    R = AIM_STEP * max(1, a3)
    c = FIELD_LEFT - px0
    def cdf(o):
        if o < c: return 0.0
        f = (o + R) / (2 * R)
        return 0.0 if f < 0 else (1.0 if f > 1 else f)
    return cdf

def _mass(iv, cdf):
    """区間の並びを合わせた範囲に、狙いのずれが入る割合"""
    iv.sort(); tot = 0.0; cl = ch = None
    for lo, hi in iv:
        if cl is None or lo > ch:
            if cl is not None: tot += cdf(ch) - cdf(cl)
            cl, ch = lo, hi
        elif hi > ch:
            ch = hi
    if cl is not None: tot += cdf(ch) - cdf(cl)
    return tot

def hit_chance(b, path, near=NEAR, n=90, rem=None):
    """飛び出す前の攻撃（物体の RAM 256 バイト）が、自機の通り道 path[t]（t = 0 が今）に near 以内まで近づく見込み（0〜1）と、
    近づくことがあるいちばん早い時刻 を返す。rem: 飛び出すフレーム（今から。分かっていれば。なければ +$41 から求める）。
    縦の動きは狙う X によらず、横の位置は「飛び出す X ＋ 横の速さ × s(t)」と書けるので、
    フレームごとに『近づく狙いのずれの区間』を求め、その区間に入る割合を足し合わせる（届く前に壊される分は数えない）"""
    kind = b[0xA1]
    if kind > 2: return (None, None)
    if rem is None:
        rem = max(1, 2 * (11 - b[0x41]) + 5) if b[0x41] <= 11 else 1   # 飛び出すフレーム（止まったまま。次から動く）
    rem = max(1, rem)
    last = min(n, len(path) - 1)
    if rem >= last: return (0.0, None)
    m = last - rem
    yL, xL = w(b, 0), w(b, 2)
    px0, ty = path[rem - 1]
    a3 = b[0xA3]
    nw = N_EXTRA_W[0 if a3 <= 4 else (1 if a3 <= 6 else 2)]
    N0 = base_n(kind, b[0xA8])
    cdf = aim_cdf_for(a3, px0)
    p = 0.0; first = None
    for ex, wn in nw:
        N = N0 + ex
        if kind == 0:
            vy = para_vy(yL)
            g = _trunc(2 * (ty - yL - vy * N), N * N)
            ys = []; y = yL; v = vy
            for _ in range(m):
                y += v; v += g; ys.append(y)
            runs = ((range(1, m + 1), ys, 1.0),)
        elif kind == 1:
            ys = [q[1] for q in fly(yL, xL, straight_vy(yL, ty, N), 0, 0, m)]
            runs = ((range(1, m + 1), ys, 1.0),)
        else:
            vy, g = drop_launch(yL, N)
            vref = 1 << 10     # 横の進み方 s(t) を調べるための仮の横の速さ（狙う X は N フレーム先）
            runs = []
            for g2, wg in G2_W:
                tr = fly_drop(yL, 0, vy, vref, g, m, vref * N, g2, vx0=vref)
                runs.append(([q[0] / vref for q in tr], [q[1] for q in tr], wg))
        for ss, ys, wg in runs:
            iv = []; tfirst = None
            for i in range(m):
                mx, my = path[rem + 1 + i]
                if abs(ys[i] - my) >= near: continue
                sv = ss[i]
                if sv <= 0:
                    if abs(xL - mx) < near:
                        iv.append((-1 << 20, 1 << 20))
                        if tfirst is None: tfirst = rem + 1 + i
                    continue
                # 横の速さ = (自機の X + ずれ − 飛び出す X) ÷ N のとき、X = 飛び出す X + 横の速さ × s。近づくずれの区間
                lo = (mx - near - xL) * N / sv - (px0 - xL)
                hi = (mx + near - xL) * N / sv - (px0 - xL)
                if tfirst is None and cdf(hi) - cdf(lo) > 0.005: tfirst = rem + 1 + i
                iv.append((lo, hi))
            if iv:
                p += wn * wg * _mass(iv, cdf)
                if tfirst is not None and (first is None or tfirst < first): first = tfirst
    return (min(1.0, p), first)

# ---------------------------------------------------------------- 出る前の攻撃（送る攻撃の待ち行列）
# 1P の連爆から 2P へ送る攻撃は、いったん待ち行列に積まれ、1 個ずつ 2P のフィールドへ出る（P ROM を読み、記録 2 本で確かめた。2026-12-18）。
#   積む（P ROM $02A31E → $0335E4）: 1P のフィールドの物体が 1 つ爆発するごとに連爆数（$10C8F1。上限 99）が 1 増え、
#     次のときに積む（記録 2 本で確かめた）:
#       ・編隊ザコの爆発で、連爆数が 4 以上の偶数のとき（ノーマルアタック）
#       ・送られた攻撃を壊したとき（+$A2 が 0 でない）。ノーマルアタックを壊すとリバースアタック、
#         リバースアタックを壊すとエキストラアタック（キャラクター固有の攻撃。壊せない）になって送り返される
#       ・フィーバー（$10C251 が 0 でない）の間は、最初の 1 Hit を除き、Hit 数が増えるたびに積む
#     中身（8 バイト）: X（1P のフィールドの X。$5000〜$8800 に収める）、Y、強さ（連爆数。上限 32。フィーバーなら +$80 = +$A8 が 1）、
#     0、種類（+$A2。1 = kind 10 ノーマルアタック、2 = kind 11 リバースアタック、3 = kind 12 エキストラアタック。
#     編隊ザコからは、乱数による例外を除いてノーマルアタック。記録では 0（kind 9）と 4（kind 12 として出る）もまれにあった）、使用中の印
#   出す（P ROM $0333E8。ゲームの処理ごと）: 読む位置 $10CAF0 と書く位置 $10CAF1 が違い、間隔 $10CAF2 が 0 で、
#     2P のフィールドの枠 2〜17（$10CC00 が 0 でなければ 2〜9）に空きがあれば 1 個出す。まだ残っていれば間隔を 8 にする
#     （次は 9 回後）。間隔が 0 でなければ 1 減らすだけ。出た攻撃の +$A1（飛び方）は $10CAF4。
#   積んだ回にそのまま出ることも多い（記録 2 本で、出た攻撃の約 4 割。この分は前もって分からない）。
#   1 回前の局面からの予測は、出た攻撃の 95% で出る回まで合った（枠が空いていないと遅れる。早くはならない）
Q_RD, Q_WR, Q_GAP, Q_TYPE, Q_BUF = 0xCAF0, 0xCAF1, 0xCAF2, 0xCAF4, 0xCB00
CHAIN = 0xC8F1         # 1P の連爆数
Q_EVERY = 9            # 続けて出るときの間隔（ゲームの処理の回数）

Q_SLOTS = 0xCC00       # 0 でなければ、出せる枠が 2〜9 に狭まる（0 なら 2〜17）
P2F = 0x3400

def queued(ram):
    """待ち行列の攻撃（出る順）。ram は $100000 からの 64KB。それぞれ
    dict(eta=出るまでのゲームの処理の回数（いちばん早い場合）, x, y, a3, a8, kind, a1, idx=待ち行列の中の位置,
         blocked=今は出せる枠に空きがない（枠が空くまで出ない。eta より遅れる）)"""
    rd, wr, gap = ram[Q_RD] & 31, ram[Q_WR] & 31, w(ram, Q_GAP)
    out = []
    if rd == wr:
        return out
    hi = 10 if ram[Q_SLOTS] else 18
    blocked = all(ram[P2F + i * 0x100 + 0x28] for i in range(2, hi))
    while rd != wr and len(out) < 32:
        e = bytes(ram[Q_BUF + 8 * rd:Q_BUF + 8 * rd + 8])
        out.append(dict(eta=gap + 1 + Q_EVERY * len(out), x=w(e, 0), y=w(e, 2), a3=e[4] & 0x7F, a8=e[4] >> 7,
                        kind=9 + min(e[6], 3), a1=ram[Q_TYPE], idx=rd, blocked=blocked))
        rd = (rd + 1) & 31
    return out
