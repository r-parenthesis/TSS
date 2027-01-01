#!/usr/bin/env python3
"""
Twinkle Star Sprites  survey of the player position when formations appear (a study for "choosing plans by the player
position". 2026-12-15)

Only records; the agent's behaviour does not change.

  - Each time a formation starts, makes one record: the player position (side of the 2P center line X = $B400 and the
    offset in dots), the distance from the plan's waiting position, and the formation's result (perfect, reason of a
    failure, reason for not starting the plan)
  - For the thought frames in the WINDOW frames before the formation starts, counts what the player was doing
    (the "categories" below), to see why the player did not reach the waiting position

Records go to the log (stderr) as "[survey] {JSON}" lines and, with --record, also to start_survey_<date>_<time>.jsonl
in the record folder (one record per line; upload it together with the record files).

Side ("side"): the side seen from the formation's direction. Formations with direction 0 come from the left of the
screen, so X < $B400 is the "same" side and X > $B400 the opposite side ("opp"). Direction 1 is the reverse. Within
CENTER_DOTS dots of the center line it is "center". "off": offset from the center line (dots), positive on the opposite side.

Categories (per frame; tss_p2_agent.py decides them and passes them with note):
  toward      moving to the waiting position     at        at the waiting position (within GOAL_DEAD)
  dodge       there is a waiting position, but moved in another direction (dodging danger etc.: the lookahead chose otherwise)
  plan        running the previous formation's plan       perfect   other moves of the plan side (star coin chase etc.)
  stun        stunned
  over:<goal> another goal of normal play replaced the waiting position (boss, lure, away, chase, safe etc.)
  noprep:<why> no waiting position (state: not the usual in-round state, no_pred: the next formation cannot be predicted,
              no_plan: no plan for the predicted formation, low_p: the prediction is too uncertain,
              off: not set to move ahead, active: running a plan)
  frames with "charge" (holding A for a charge shot) are also counted separately ("charge")

Summary:
  python tss_start_survey.py report start_survey_*.jsonl [p2.log ...]
  (from logs, reads the "[survey] " lines. --min-dots N also shows the reasons for formations started N dots or more
   away from the waiting position)
"""
import collections
import json
import re
import sys
import time

DOT = 128
CENTER_X = 0xB400          # 2P center line (same as tss_perfect_play.PerfectPlayer.CENTER_X)
CENTER_DOTS = 4            # within this of the center line: "center"
WINDOW = 180               # how many frames before the formation start are counted
NEAR = 60                  # of those, how many frames just before it are counted separately


def side_of(x, d):
    """The player's side seen from formation direction d ("same" / "opp" / "center") and the offset from the center line
    (dots, positive on the opposite side)"""
    off = (x - CENTER_X) // DOT if d == 0 else (CENTER_X - x) // DOT
    if abs(off) <= CENTER_DOTS:
        return "center", off
    return ("opp" if off > 0 else "same"), off


class StartSurvey:
    def __init__(self, log=None):
        self.log = log or (lambda m: None)
        self.hist = collections.deque(maxlen=WINDOW)   # (frame, category, charging)
        self.cur = None
        self.n = 0
        self.f = None
        self.path = None

    def open(self, path):
        """Open the record file (JSON Lines). If it cannot be opened, log only"""
        from tss_record import TextLog
        try:
            self.f = TextLog(path)
            self.path = path
            self.log(f"[survey] writing start positions to {path}")
        except OSError as e:
            self.log(f"[survey] cannot open {path}: {e}")

    def rest(self):
        """Keep the record file closed while waiting for MAME to connect (the next write opens it again)"""
        if self.f is not None:
            try:
                self.f.rest()
            except OSError:
                pass

    def note(self, frame, cat, charge=False):
        """Remember the category of a thought frame"""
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
        """A formation started (before deciding whether to start a plan). If the previous record has no result, write it without one"""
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
        """A plan started: its waiting position and the distance from it. picked: chosen instead of the main plan to suit the player's side (PerfectPlayer.side_pick)"""
        if self.cur is None:
            return
        gside, goff = side_of(gx, self.cur["dir"])
        self.cur.update({"key": key, "gx": gx, "gy": gy, "gside": gside, "goff": goff, "dist": dist,
                         "prepared": prepared, "picked": picked, "slow": slow})

    def end(self, outcome, why=""):
        """Result: "perfect" / "fail" / "round_over" / "skip" (reason in why) / "unknown". Writes and closes the record"""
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
# summary

def norm_why(w):
    """Short form of a failure or skip reason, without numbers"""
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
    """Main reason for not reaching the waiting position: the most frequent category just before, except toward and at"""
    c = {k: v for k, v in (r.get(key) or {}).items() if k not in ("toward", "at", "charge")}
    return max(c, key=c.get) if c else "toward"


def report(a):
    rs = [r for r in load(a.files) if r.get("outcome") not in (None, "round_over", "unknown")]
    if not rs:
        print("no records")
        return
    print(f"{len(rs)} formations (except those cut by the end of a round)\n")

    def line(name, xs):
        n = len(xs)
        tried = [r for r in xs if r["outcome"] in ("perfect", "fail")]
        ok = sum(r["outcome"] == "perfect" for r in xs)
        rate = f"{ok / len(tried):.0%}" if tried else "-"
        print(f"  {name:22s} {n:5d}  plan started {len(tried):4d}  perfect {ok:4d} ({rate} of started)")

    print("# Player side (seen from the formation's direction)")
    for sd in ("same", "center", "opp"):
        line(sd, [r for r in rs if r["side"] == sd])
    print("\n# Distance from the waiting position (formations with a started plan)")
    for b in ("0-4", "5-16", "17-32", "33+"):
        for sd in ("same", "center", "opp"):
            xs = [r for r in rs if r.get("dist") is not None and bucket(r["dist"]) == b and r["side"] == sd]
            if xs:
                line(f"{b} dots / {sd}", xs)
    print("\n# Side of the waiting position -> side of the player (formations with a started plan)")
    for gs in ("same", "center", "opp"):
        for sd in ("same", "center", "opp"):
            xs = [r for r in rs if r.get("gside") == gs and r["side"] == sd]
            if xs:
                line(f"wait {gs} / player {sd}", xs)
    print("\n# Plans chosen for the player's side (side_pick) and main plans")
    for pk, name in ((True, "side pick"), (False, "main plan")):
        for sd in ("same", "opp"):
            xs = [r for r in rs if r.get("dist") is not None and bool(r.get("picked")) == pk and r["side"] == sd]
            if xs:
                line(f"{name} / {sd}", xs)
    print("\n# Reasons for not starting the plan")
    c = collections.Counter((r["side"], norm_why(r["why"])) for r in rs if r["outcome"] == "skip")
    for (sd, w), n in c.most_common():
        print(f"  {sd:6s} {w:40s} {n}")
    print("\n# Reasons for failures (by side)")
    c = collections.Counter((r["side"], norm_why(r["why"])) for r in rs if r["outcome"] == "fail")
    for (sd, w), n in c.most_common():
        print(f"  {sd:6s} {w:40s} {n}")
    far = [r for r in rs if r.get("dist") is not None and r["dist"] >= a.min_dots]
    print(f"\n# {len(far)} formations started {a.min_dots} dots or more from the waiting position: main reason in the last {NEAR} frames")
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
        print("  (total frames: " + ", ".join(f"{k} {v} ({v / s:.0%})" for k, v in tot.most_common() if k != "charge")
              + f"; of them charging {tot.get('charge', 0)})")


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Summary of the survey of the player position when formations appear "
                                             "(start_survey_*.jsonl, [survey] lines of logs)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("report", help="show the summary")
    p.add_argument("files", nargs="+")
    p.add_argument("--min-dots", type=int, default=33, help="distance from the waiting position (dots) for the breakdown of reasons (default 33)")
    a = ap.parse_args()
    if a.cmd == "report":
        report(a)


if __name__ == "__main__":
    main()
