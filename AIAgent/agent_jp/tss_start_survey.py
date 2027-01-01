#!/usr/bin/env python3
"""
Twinkle Star Sprites  編隊が出たときの自機の位置の調べ（「自機の位置に合わせて手順を変える」ための調査。2026-12-15）

エージェントの動きは変えず、記録だけをとる。

  - 編隊が始まるたびに、自機の位置（2P の正中線 X = $B400 から見た側と、ずれのドット数）、手順の待つ位置からの距離、
    その編隊の結果（パーフェクト・失敗の理由・手順を始めなかった理由）を 1 件の記録にする
  - 編隊が始まる前の WINDOW フレームのうち、考えたフレームごとに、自機が何をしていたか（下の「分類」）を数え、
    待つ位置に着けなかった理由を見られるようにする

記録は、ログ（標準エラー）に「[survey] {JSON}」の行として出し、--record があれば、その記録のフォルダに
start_survey_<日付>_<時刻>.jsonl としても書く（1 行 1 件。記録ファイルと一緒にアップロードしてもらう）。

側（"side"）: 編隊の向きから見た側。向き 0 の編隊は画面の左から来るので、X < $B400 が「同じ側」（"same"）、
X > $B400 が「反対側」（"opp"）。向き 1 はその逆。正中線から CENTER_DOTS ドット以内は "center"。
"off": 正中線からのずれ（ドット）。反対側を正にする。

分類（フレームごと。tss_p2_agent.py が決めて note で渡す）:
  toward      待つ位置へ動いている          at        待つ位置にいる（GOAL_DEAD 以内）
  dodge       待つ位置があるのに、ほかの向きへ動いた（危険をかわすなど、先読みで選んだ動きが違う）
  plan        前の編隊の手順を実行中         perfect   手順のほかの動き（星コインを取りに行くなど）
  stun        気絶中
  over:<目標> ふだんの動きの別の目標が待つ位置を上書きした（boss・lure・away・chase・safe など）
  noprep:<理由> 待つ位置がない（state: ラウンド中の普通の状態でない、no_pred: 次の編隊が予測できない、
              no_plan: 予測した編隊に手順がない、low_p: 予測が不確か、off: 先に動く設定でない、active: 手順の実行中）
  charge が付くフレーム（溜め撃ちで A を押している）は、別に数える（"charge"）

集計:
  python tss_start_survey.py report start_survey_*.jsonl [p2.log …]
  （ログからは「[survey] 」の行を読む。--min-dots N で、待つ位置から N ドット以上離れて始まった編隊の理由の内訳も出す）
"""
import collections
import json
import re
import sys
import time

DOT = 128
CENTER_X = 0xB400          # 2P の正中線（tss_perfect_play.PerfectPlayer.CENTER_X と同じ）
CENTER_DOTS = 4            # 正中線からこれ以内は "center"
WINDOW = 180               # 編隊が始まる前の、何フレームを数えるか
NEAR = 60                  # そのうち、直前の何フレームを別に数えるか


def side_of(x, d):
    """編隊の向き d から見た自機の側 ("same" / "opp" / "center") と、正中線からのずれ（ドット。反対側が正）"""
    off = (x - CENTER_X) // DOT if d == 0 else (CENTER_X - x) // DOT
    if abs(off) <= CENTER_DOTS:
        return "center", off
    return ("opp" if off > 0 else "same"), off


class StartSurvey:
    def __init__(self, log=None):
        self.log = log or (lambda m: None)
        self.hist = collections.deque(maxlen=WINDOW)   # (フレーム, 分類, 溜め撃ち中か)
        self.cur = None
        self.n = 0
        self.f = None
        self.path = None

    def open(self, path):
        """記録のファイル（JSON Lines）を開く。開けなければログだけにする"""
        from tss_record import TextLog
        try:
            self.f = TextLog(path)
            self.path = path
            self.log(f"[survey] writing start positions to {path}")
        except OSError as e:
            self.log(f"[survey] cannot open {path}: {e}")

    def rest(self):
        """MAME の接続を待つ間、記録のファイルを閉じておく（次に書くときに、続きから開き直す）"""
        if self.f is not None:
            try:
                self.f.rest()
            except OSError:
                pass

    def note(self, frame, cat, charge=False):
        """考えたフレームの分類を覚える"""
        self.hist.append((frame, cat, bool(charge)))

    def _counts(self, frame, n):
        c = collections.Counter()
        for f, cat, ch in self.hist:
            if frame - f <= n:
                c[cat] += 1
                if ch:
                    c["charge"] += 1
        return dict(c)

    def start(self, frame, sc, d, speed, x, y):
        """編隊が始まった（手順を始めるかどうかを決める前）。前の記録が終わっていなければ、結果なしで書く"""
        if self.cur is not None:
            self.end("unknown", "no result logged")
        side, off = side_of(x, d)
        self.n += 1
        last = next((cat for f, cat, ch in reversed(self.hist)), None)
        self.cur = {"id": self.n, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "frame": frame, "sc": sc, "dir": d,
                    "speed": speed, "x": x, "y": y, "side": side, "off": off,
                    "near": self._counts(frame, NEAR), "window": self._counts(frame, WINDOW), "last": last}
        self.log(f"[survey] f={frame} formation {sc}/{d}@{speed}: player at ({x:#06x}, {y:#06x}), {side} side "
                 f"({off:+d} dots from the center; + = opposite to the formation), last {NEAR} frames {self.cur['near']}")
        return self.cur

    def plan(self, key, gx, gy, dist, prepared, picked=False, slow=False):
        """手順を始めた: 待つ位置と、そこからの距離。picked: 自機の側に合わせて、主な手順の代わりに選んだ手順（PerfectPlayer.side_pick）"""
        if self.cur is None:
            return
        gside, goff = side_of(gx, self.cur["dir"])
        self.cur.update({"key": key, "gx": gx, "gy": gy, "gside": gside, "goff": goff, "dist": dist,
                         "prepared": prepared, "picked": picked, "slow": slow})

    def end(self, outcome, why=""):
        """結果: "perfect" / "fail" / "round_over" / "skip"（why に理由）/ "unknown"。記録を書いて閉じる"""
        if self.cur is None:
            return
        r = self.cur
        self.cur = None
        r["outcome"] = outcome
        r["why"] = why
        line = json.dumps(r, ensure_ascii=False)
        self.log(f"[survey] {line}")
        if self.f is not None:
            try:
                self.f.write(line + "\n")
                self.f.flush()
            except OSError:
                pass


# ---------------------------------------------------------------------------------------------
# 集計

def norm_why(w):
    """失敗・見送りの理由を、数字を除いた短い形にする"""
    w = re.sub(r"\d+", "N", w or "")
    return re.split(r"[:(—]", w)[0].strip()[:40]


def load(paths):
    out = []
    for p in paths:
        for line in open(p, encoding="utf-8", errors="replace"):
            i = line.find("[survey] {")
            s = line[i + 9:] if i >= 0 else (line if line.startswith("{") else None)
            if not s:
                continue
            try:
                out.append(json.loads(s))
            except ValueError:
                pass
    return out


def bucket(dist):
    if dist is None:
        return "-"
    for lim, name in ((4, "0-4"), (16, "5-16"), (32, "17-32")):
        if dist <= lim:
            return name
    return "33+"


def main_cause(r, key="near"):
    """待つ位置に着けなかったおもな理由: 直前のフレームで、toward・at を除いていちばん多い分類"""
    c = {k: v for k, v in (r.get(key) or {}).items() if k not in ("toward", "at", "charge")}
    return max(c, key=c.get) if c else "toward"


def report(a):
    rs = [r for r in load(a.files) if r.get("outcome") not in (None, "round_over", "unknown")]
    if not rs:
        print("記録がありません")
        return
    print(f"編隊 {len(rs)} 件（ラウンドの終わりで途切れたものを除く）\n")

    def line(name, xs):
        n = len(xs)
        tried = [r for r in xs if r["outcome"] in ("perfect", "fail")]
        ok = sum(r["outcome"] == "perfect" for r in xs)
        rate = f"{ok / len(tried):.0%}" if tried else "-"
        print(f"  {name:22s} {n:5d} 件  手順を始めた {len(tried):4d}  パーフェクト {ok:4d}（始めたうち {rate}）")

    print("■ 自機の側（編隊の向きから見て）")
    for sd in ("same", "center", "opp"):
        line(sd, [r for r in rs if r["side"] == sd])
    print("\n■ 待つ位置からの距離（手順を始めた編隊）")
    for b in ("0-4", "5-16", "17-32", "33+"):
        for sd in ("same", "center", "opp"):
            xs = [r for r in rs if r.get("dist") is not None and bucket(r["dist"]) == b and r["side"] == sd]
            if xs:
                line(f"{b} ドット / {sd}", xs)
    print("\n■ 待つ位置の側 → 自機の側（手順を始めた編隊）")
    for gs in ("same", "center", "opp"):
        for sd in ("same", "center", "opp"):
            xs = [r for r in rs if r.get("gside") == gs and r["side"] == sd]
            if xs:
                line(f"待つ {gs} / 自機 {sd}", xs)
    print("\n■ 自機の側に合わせて選んだ手順（side_pick）と主な手順")
    for pk, name in ((True, "側で選んだ手順"), (False, "主な手順")):
        for sd in ("same", "opp"):
            xs = [r for r in rs if r.get("dist") is not None and bool(r.get("picked")) == pk and r["side"] == sd]
            if xs:
                line(f"{name} / {sd}", xs)
    print("\n■ 手順を始めなかった理由")
    c = collections.Counter((r["side"], norm_why(r["why"])) for r in rs if r["outcome"] == "skip")
    for (sd, w), n in c.most_common():
        print(f"  {sd:6s} {w:40s} {n}")
    print("\n■ 失敗の理由（側ごと）")
    c = collections.Counter((r["side"], norm_why(r["why"])) for r in rs if r["outcome"] == "fail")
    for (sd, w), n in c.most_common():
        print(f"  {sd:6s} {w:40s} {n}")
    far = [r for r in rs if r.get("dist") is not None and r["dist"] >= a.min_dots]
    print(f"\n■ 待つ位置から {a.min_dots} ドット以上離れて始まった編隊 {len(far)} 件: 直前 {NEAR} フレームのおもな理由")
    c = collections.defaultdict(list)
    for r in far:
        c[main_cause(r)].append(r)
    for k, xs in sorted(c.items(), key=lambda kv: -len(kv[1])):
        line(k, xs)
    tot = collections.Counter()
    for r in far:
        for k, v in (r.get("near") or {}).items():
            tot[k] += v
    if tot:
        s = sum(v for k, v in tot.items() if k != "charge")
        print("  （フレーム数の合計: " + "、".join(f"{k} {v}（{v / s:.0%}）" for k, v in tot.most_common() if k != "charge")
              + f"。うち溜め撃ち中 {tot.get('charge', 0)}）")


def main():
    import argparse
    ap = argparse.ArgumentParser(description="編隊が出たときの自機の位置の調べ（start_survey_*.jsonl・ログの [survey] 行）の集計")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("report", help="集計を表示する")
    p.add_argument("files", nargs="+")
    p.add_argument("--min-dots", type=int, default=33, help="理由の内訳を出す、待つ位置からの距離（ドット。既定 33）")
    a = ap.parse_args()
    if a.cmd == "report":
        report(a)


if __name__ == "__main__":
    main()
