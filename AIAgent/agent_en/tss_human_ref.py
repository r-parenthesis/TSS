#!/usr/bin/env python3
"""
Extract how formations were perfected from records of human play, and use them as hints for plan search

A record (*.tssrec, the tss_record.py format) contains the whole RAM for every frame, so when a human played a formation as 1P (or 2P)
we know the player's movement, the frames shots were fired, which zako were hit when, and which zako was used to detonate.
This is converted to 2P-side coordinates (1P X + $4800 = 2P X; Y is the same), the formation is spawned on 2P's side in the simulator,
played the same way to check it, and if it is a perfect it goes into the plan library. If it does not work as is,
a plan is made by search (tss_perfect.realize_planned) using the human's detonation timing, pre-shooting and waiting position as hints.

Usage:
  1. Make records (either)
     a) normal match: human as 1P, agent as 2P
          python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --record rec
     b) practice: spawn chosen formations on the 1P side in order (practice ROM. 2P does nothing. Lua CONFIG.perfect_demo = true)
          python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --record rec --practice-1p --perfect-keys 21/0@15,13/0@20
  2. List the formations in the records
          python3 tss_human_ref.py scan rec/*.tssrec
  3. Turn the human's play into plans and check them (only perfects. --keys limits the formations)
          python3 tss_human_ref.py replay rec/*.tssrec --rom twinspri.zip --bios neogeo.zip -o perfect/human_plans.json
     With --add-lib, checked plans are appended to each key of the library (perfect/tss_perfect_lib.json)
     (at the front with --first). With --mirror, the mirrored plan (the other direction) is also checked and added.

The human's play as is often succeeds only from the same position as the record (because the human adjusts while watching the formation).
replay checks it from 6 slightly shifted starts (same as tss_perfect's PERTURB) and writes the number of successes to robust.
If none succeed as is, a plan is remade with tss_perfect.realize_planned using the human's "zako used to detonate, detonation time,
pre-shot zako and shot counts, missed bubbles, positions passed" as hints (type "act", source "human+plan").
"""
import argparse
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from tss_record import read_records  # noqa: E402

LIB_PATH = os.path.join(HERE, "perfect", "tss_perfect_lib.json")
ZAKO_KINDS = (1, 2, 3)
# 1P / 2P addresses (offsets from RAM $100000). dx is the value added to X when converting to 2P coordinates
SIDES = {
    1: dict(S=0xC000, F=0x0000, me=0x2500, shots=0x2700, life=0xC014, dx=0x4800),
    2: dict(S=0xD000, F=0x3400, me=0x5900, shots=0x5B00, life=0xD014, dx=0),
}
PERTURB = [(0, 0), (0x400, 0), (-0x400, 0), (0, 0x400), (0x400, 0x400), (-0x400, 0x400)]
MAX_LEN = 1000           # maximum number of frames to follow one formation
LOGIC = 0xBB0A           # number of game logic runs (does not increase on slowed-down frames)
LOGIC_CAP = 59999        # cap of the in-game time (999.98 s). After it stops there, count frames instead


def key_of(sc, d, sp, base_speed=9):
    return f"{sc}/{d}" + ("" if sp == base_speed else f"@{sp}")


# ---------------------------------------------------------------------------------------------
# 1. Extract the human's play per formation from records

def scan_file(path, ptrs, sides=(1, 2)):
    """Extract the formations (script start to end) in one record. Returns: [instance dict]"""
    out = []
    cur = {s: None for s in sides}
    prev_ptr = {s: None for s in sides}

    def finish(side):
        inst = cur[side]
        cur[side] = None
        if inst and inst["n"] > 0:
            inst["perfect"] = inst["c"] + 1 == inst["n"] and not inst["hurt"]
            out.append(_summarize(inst))

    for r in read_records(path):
        ram = r.ram
        if ram is None:
            continue
        for side in sides:
            A = SIDES[side]
            S, F = A["S"], A["F"]
            sc = ram[S + 0x509]
            st0 = ram[S + 0x50A]
            ptr = struct.unpack(">I", ram[S + 0x504:S + 0x508])[0]
            # Formation start: the frame where the script state changes from 2 (end) (= the frame where the script position becomes first + 2),
            # or where the script position returns to first + 2 (when a formation is replaced midway in practice)
            pst, pptr = prev_ptr[side] or (None, None)
            # formations spawned with BLOK in the practice menu start from waiting (4)
            started = sc < len(ptrs) and ((pst in (2, 4) and st0 not in (2, 4)) or (ptr == ptrs[sc] + 2 and pptr != ptr and pst not in (2, 4)))
            prev_ptr[side] = (st0, ptr)
            if started:
                finish(side)
                cur[side] = dict(file=os.path.basename(path), path=path, side=side, start=r.frame, sc=sc,
                                 d=ram[S + 0x50C], speed=ram[S + 0x50B], n=0, c=0, hurt=False,
                                 life0=ram[A["life"]], track={}, shots=[], events=[], seen={}, bubbles=set(),
                                 popped={}, prev={}, prev_shot=[None] * 4, last_c=0, lc0=None, lc_prev=None)
            inst = cur[side]
            if inst is None:
                continue
            # Slowdown: in matches, with many objects, game processing drops to once every 2 frames etc. Frames are counted by the number of
            # game logic runs ($10BB0A, +1 each time processing advances) (the simulator has no slowdown)
            lc = struct.unpack(">H", ram[LOGIC:LOGIC + 2])[0]
            # After the in-game time stops at its cap (LOGIC_CAP), it no longer increases even though processing goes on, so advance by 1 per frame
            # (formations after the stop ended after their first frame and looked like 3 zako with no perfect. 2026-12-12)
            if inst.get("lc0") is None:
                inst["lc0"] = lc
                inst["t"] = 0
            elif lc == inst["lc_prev"] and lc < LOGIC_CAP:
                continue
            else:
                inst["t"] += ((lc - inst["lc_prev"]) & 0xFFFF) or 1
            inst["lc_prev"] = lc
            t = inst["t"]
            if t > MAX_LEN:
                finish(side)
                continue
            y, x = struct.unpack(">HH", ram[A["me"]:A["me"] + 4])
            inst["track"][t] = (x + A["dx"], y)
            if ram[A["life"]] < inst["life0"]:
                inst["hurt"] = True
            # fired (shot slot empty -> in use, or the shot in the same slot moved back down = fired again on the frame after
            # the previous shot hit and vanished; the slot never becomes empty, so the in-use flag alone misses it. 2026-12-06)
            for i in range(4):
                o = A["shots"] + i * 0x100
                act = ram[o + 0x28]
                sy = struct.unpack(">H", ram[o:o + 2])[0] if act else None
                ps = inst["prev_shot"][i]
                if act and (ps is None or sy < ps - 0x200):
                    inst["shots"].append((t, x + A["dx"], y))
                inst["prev_shot"][i] = sy
                if act:
                    inst["last_shot_t"] = t
            # zako
            zs = {}
            for i in range(30):
                o = F + i * 0x100
                if ram[o + 0x28] and ram[o + 0x7B] in ZAKO_KINDS:
                    zy, zx = struct.unpack(">HH", ram[o:o + 4])
                    zs[i] = (zx + A["dx"], zy, ram[o + 0x90], ram[o + 0x7C])
                    if i not in inst["seen"]:
                        inst["seen"][i] = t
                        if ram[o + 0x7C] == 1:
                            inst["bubbles"].add(i)
            c = ram[S + 0x50F]
            dc = (c - inst["last_c"]) % 256
            died = [i for i in inst["prev"] if i not in zs]
            # shots vanish when they hit, so check whether a shot was in flight over the last few frames
            shots_live = t - inst.get("last_shot_t", -99) <= 3
            for i in died:
                # If more were destroyed than by explosions (increase of $50F), the rest were destroyed by shots (= detonation).
                # Ones that vanished with no shot in flight went off screen
                by = "blast" if dc > 0 else ("shot" if shots_live and inst["prev"][i][2] <= 5 else "gone")
                if dc > 0:
                    dc -= 1
                inst["events"].append((t, i, "kill", by, inst["prev"][i][:2]))
            for i, z in zs.items():
                p = inst["prev"].get(i)
                if p and z[2] < p[2]:
                    inst["events"].append((t, i, "dmg", p[2] - z[2], z[:2]))
                if p and p[3] == 1 and z[3] != 1 and i not in inst["popped"]:
                    inst["popped"][i] = t
                    inst["events"].append((t, i, "pop", 0, z[:2]))
            inst["prev"] = zs
            inst["last_c"] = c
            if ram[S + 0x510]:
                inst["star"] = True              # the star coin was taken (bubble zako lose their bubbles; not used as a model except in formations 32-35: tss_plan_faster.py)
            inst["n"], inst["c"] = ram[S + 0x50E], c
            st = ram[S + 0x50A]
            if st != 0 and not zs and t > 30 and inst["n"] > 0:
                finish(side)
    for side in sides:
        finish(side)
    return out


def _summarize(inst):
    order = sorted(inst["seen"], key=lambda s: inst["seen"][s])
    idx = {s: i for i, s in enumerate(order)}
    ev = inst["events"]
    trig = next(((t, i) for t, i, k, by, _ in ev if k == "kill" and by == "shot"), None)
    t_trig = trig[0] if trig else None
    # If a zako was destroyed by a blast before the detonation shot, the previous formation's blast set it off (an invalid perfect; not used as a model)
    early_blast = [(t, i) for t, i, k, by, _ in ev if k == "kill" and by == "blast" and (t_trig is None or t < t_trig)]
    pre = {}
    for t, i, k, a, _ in ev:
        if k == "dmg" and (t_trig is None or t < t_trig) and (trig is None or i != trig[1]):
            pre[idx[i]] = pre.get(idx[i], 0) + a
    return dict(
        file=inst["file"], path=inst["path"], side=inst["side"], start=inst["start"], sc=inst["sc"], d=inst["d"],
        speed=inst["speed"], n=inst["n"], c=inst["c"], perfect=inst["perfect"] and not early_blast, hurt=inst["hurt"],
        contaminated=bool(early_blast), raw_perfect=inst["perfect"], star=bool(inst.get("star")),
        order=order, bubbles=[idx[s] for s in sorted(inst["bubbles"])],
        trigger=(None if trig is None else {"t": trig[0], "k": idx[trig[1]]}),
        pre={str(k): v for k, v in sorted(pre.items())},
        pops={str(idx[s]): t for s, t in inst["popped"].items()},
        shots=[list(s) for s in inst["shots"]],
        track=[[t, x, y] for t, (x, y) in sorted(inst["track"].items())],
        events=[[t, idx.get(i, -1), k, a, list(p)] for t, i, k, a, p in ev],
    )


def describe(ref):
    """The human's play in one line"""
    side = f"{ref['side']}P"
    res = "perfect" if ref["perfect"] else f"{ref['c']}/{ref['n'] - 1} chained"
    if ref.get("contaminated"):
        res = ("counted as perfect but set off by the previous formation's blast (excluded)" if ref.get("raw_perfect")
               else res + " (set off by the previous formation's blast)")
    tr = ref["trigger"]
    pre = ", ".join(f"zako #{int(k) + 1} x{v}" for k, v in ref["pre"].items()) or "none"
    pops = ", ".join(f"zako #{int(k) + 1}" for k in ref["pops"]) or "none"
    trs = f"detonate by destroying zako #{tr['k'] + 1} at {tr['t']} F" if tr else "no detonation"
    return f"{res} ({side}): pre-shooting {pre}, bubbles popped {pops}, {trs}, shots fired {len(ref['shots'])}"


# ---------------------------------------------------------------------------------------------
# 2. Check in the 2P-side simulator and turn into plans

class Sim:
    def __init__(self, rom, bios, base_paths):
        import tss_perfect as P
        self.P = P
        try:
            from tss_fastsim import FastSim as GameSim       # fast lookahead (if built; same results as tss_sim)
        except ImportError:
            from tss_sim import GameSim
        self.sim = GameSim(rom, bios)
        self.env = P.Env(self.sim)
        self.base = None
        for path in base_paths:
            for r in read_records(path):
                ram = r.ram
                if ram is not None and r.regs is not None and ram[0x2528] and ram[0x5928] and ram[0xBB31] & 0x80 \
                        and ram[0xD50B] > 0:
                    self.base = r
                    break
            if self.base:
                break
        if self.base is None:
            raise SystemExit("no frame in the record where a match is in progress (both players present) (give another record with --base)")

    def run(self, sc, d, sp, entry, dx=0, dy=0, max_frames=900):
        import tss_perfect_play as PP
        P, env = self.P, self.env
        ram = env.start_script(self.base.ram, sc, d, px=P.start_x(sc, d, entry["px"], dx), py=max(0x5000, entry["py"] + dy), speed=sp)
        ctl = PP.make_controller(entry, self.sim, demo=True, robust=True)
        perfect, n, c, t = env.run_to_end(ram, self.base.regs, max_frames=max_frames, chunk=3, p2_input=ctl)
        hurt = bytes(self.sim.u.mem_read(0x10D014, 1))[0] < ram[0xD014]
        return perfect and not hurt, c, n, t

    def robust(self, sc, d, sp, entry):
        n_ok, at = 0, None
        for dx, dy in PERTURB:
            ok, c, n, t = self.run(sc, d, sp, entry, dx, dy)
            n_ok += ok
            if (dx, dy) == (0, 0) and ok:
                at = t
        return n_ok, at


    def miss_safety(self, sc, d, sp, entry, after=120):
        """Safety of the detonation position: if the detonation shot (the last shot of the plan) is not fired and the player stays at the detonation position,
        is it hit by a zako within after frames? Returns whether it was hit and the distance to the closest zako (dots)"""
        import copy
        import tss_perfect_play as PP
        P, env = self.P, self.env
        e = copy.deepcopy(entry)
        fires = sorted(a for a in e.get("actions", []) if a[3])
        if not fires:
            return None
        t_trig = fires[-1][0]
        e["actions"] = [a for a in e["actions"] if a != fires[-1]]
        ram = env.start_script(self.base.ram, sc, d, px=e["px"], py=max(0x5000, e["py"]), speed=sp)
        ctl = PP.make_controller(e, self.sim, demo=True, robust=True)
        life0 = ram[0xD014]
        r, g = env.step(ram, self.base.regs, t_trig, ctl)
        dmin, hurt = 9999, False
        for _ in range(after):
            r, g = env.step(r, g, 1, lambda _t: 0)          # stay at the detonation position
            if r[0xD014] < life0:
                hurt = True
                break
            py, px = struct.unpack(">HH", r[0x5900:0x5904])
            for _s, x, y, _hp, _b in env.zako(r):
                dmin = min(dmin, max(abs(x - px), abs(y - py)) >> 8)
            if not env.zako(r):
                break
        return {"hurt": hurt, "min_dist": dmin, "trigger_at": t_trig}


REPLAY_YTOL = 0x80


def entry_from_ref(ref, shift=0, step=1, approach=4, avoid=False, ytol=REPLAY_YTOL):
    """act plan that traces the human's movement as is (shift: frames subtracted from the record's frames = start alignment offset).
    Waiting positions every step frames (default: every frame), and the vertical dead zone ytol (default $80 = 0.5 dot) is
    put in the plan. With every 4 frames and a 2-dot dead zone (PlanController's default), the player ended up 1-2 dots below
    the human, so shots arrived a frame off and could hit another zako (2026-12-06)"""
    tr = [(t - shift, x, y) for t, x, y in ref["track"] if t - shift >= 0]
    if not tr:
        return None
    hold = [[t, x, y] for t, x, y in tr if t % step == 0]
    if not hold or hold[0][0] != 0:
        hold.insert(0, [0, tr[0][1], tr[0][2]])
    acts = [[t - shift, x, y, True] for t, x, y in ref["shots"] if t - shift >= 1]
    e = {"type": "act", "actions": acts, "hold": hold, "avoid": avoid, "approach": approach,
         "px": tr[0][1], "py": tr[0][2]}
    if ytol is not None:
        e["ytol"] = ytol
    return e


def plan_from_ref(S, ref, shift, wide=4, hold_step=8):
    """Remake the shot plan using the human's play as a hint. The zako and frames the human's shots hit (pre-shooting, popping bubbles, detonation)
    are used as targets as is, and tss_perfect.plan_shots decides our shots (if the human and we use different characters,
    shot speed and player speed differ, so align on hit frames, not fire frames). Waiting positions are where the human passed"""
    P, env = S.P, S.env
    tr = ref["trigger"]
    if not tr:
        return None
    sc, d, sp = ref["sc"], ref["d"], ref["speed"]
    ram = env.start_script(S.base.ram, sc, d, px=0xB400, py=0x5800, speed=sp)
    mon = P.Monitor(S.sim, None, None)
    env.step(ram, S.base.regs, 500, mon)
    order = sorted(mon.seen, key=lambda s_: mon.seen[s_])
    goals = []
    for t, k, kind, a, _pos in ref["events"]:
        if t > tr["t"] or k < 0 or k >= len(order):
            continue
        hit = t - shift - 1                      # hit one frame before the frame life dropped
        if kind == "dmg":
            for _ in range(a):
                goals.append((k, "dmg", max(1, hit - 40), (hit - wide, hit + wide), len(goals)))
        elif kind == "pop":
            goals.append((k, "pop", max(1, hit - 40), (hit - wide, hit + wide), len(goals)))
        elif kind == "kill" and a == "shot":
            goals.append((k, "dmg", max(1, hit - 40), (hit - 3, hit + 3), len(goals)))
    if not goals:
        return None
    hold = [[t - shift, x, y] for t, x, y in ref["track"] if t - shift >= 0 and (t - shift) % hold_step == 0]
    if not hold:
        return None
    hold[0][0] = 0
    ram = env.start_script(S.base.ram, sc, d, px=hold[0][1], py=hold[0][2], speed=sp)
    P.AVOID = True
    try:
        acts = P.plan_shots(env, ram, S.base.regs, goals, order, hold=[tuple(h) for h in hold],
                            steer=[(t, x, y, False) for t, x, y in hold])
    except Exception:
        return None
    if not acts:
        return None
    return {"type": "act", "actions": [list(a) for a in acts if a[3]], "hold": hold, "avoid": True,
            "approach": 12, "px": hold[0][1], "py": hold[0][2]}


def replay(args):
    lib = json.load(open(args.lib, encoding="utf-8"))
    refs = []
    for p in args.records:
        refs += scan_file(p, lib["script_ptrs"], sides=tuple(args.sides))
    keys = set(args.keys.split(",")) if args.keys else None
    S = Sim(args.rom, args.bios, [args.base] if args.base and os.path.exists(args.base) else args.records)
    import tss_perfect_play as PP
    out = {}
    for ref in refs:
        key = key_of(ref["sc"], ref["d"], ref["speed"], lib["speed"])
        if keys and key not in keys:
            continue
        if not ref["perfect"] and not args.all:
            continue
        print(f"{key}  {ref['file']} F{ref['start']}: {describe(ref)}", flush=True)
        best = None
        for shift in args.shifts:
            for avoid in (False, True):
                e = entry_from_ref(ref, shift=shift, avoid=avoid)
                if e is None:
                    continue
                ok, c, n, t = S.run(ref["sc"], ref["d"], ref["speed"], e)
                if not ok:
                    continue
                r_ok, at = S.robust(ref["sc"], ref["d"], ref["speed"], e)
                if best is None or r_ok > best[0]:
                    best = (r_ok, at, e, "human", shift)
            if best and best[0] == len(PERTURB):
                break
        print(f"    tracing the human: " + (f"success (shifted starts {best[0]}/{len(PERTURB)}, offset {best[4]} F)" if best else "failed"), flush=True)
        if (best is None or best[0] < len(PERTURB)) and args.plan:
            for shift in args.shifts[:3]:
                e = plan_from_ref(S, ref, shift)
                if e is None:
                    continue
                ok, c, n, t = S.run(ref["sc"], ref["d"], ref["speed"], e)
                if ok:
                    r_ok, at = S.robust(ref["sc"], ref["d"], ref["speed"], e)
                    print(f"    search with the human's play as hint: success (shifted starts {r_ok}/{len(PERTURB)})", flush=True)
                    if best is None or r_ok > best[0]:
                        best = (r_ok, at, e, "human+plan", shift)
                    break
            else:
                print("    search with the human's play as hint: not found", flush=True)
        if best is None:
            continue
        r_ok, at, e, src, shift = best
        e = dict(e)
        e.update({"note": f"from human play ({src}): " + describe(ref), "source": src, "robust": f"{r_ok}/{len(PERTURB)}",
                  "human": {"file": ref["file"], "start": ref["start"], "side": ref["side"], "shift": shift}})
        ms = S.miss_safety(ref["sc"], ref["d"], ref["speed"], e)
        if ms:
            e["miss_safe"] = not ms["hurt"]
            e["miss_min_dist"] = ms["min_dist"]
            print(f"    missing the detonation and staying there: " + ("hit" if ms["hurt"] else f"not hit (closest zako {ms['min_dist']} dots)"), flush=True)
        if at:
            e["perfect_at"] = at
        out.setdefault(key, []).append(e)
        if args.mirror:
            m = PP.mirror_entry(e)
            k2 = key_of(ref["sc"], 1 - ref["d"], ref["speed"], lib["speed"])
            ok = S.robust(ref["sc"], 1 - ref["d"], ref["speed"], m)
            if ok[0]:
                m["robust"] = f"{ok[0]}/{len(PERTURB)}"
                if ok[1]:
                    m["perfect_at"] = ok[1]
                out.setdefault(k2, []).append(m)
                print(f"    mirrored ({k2}): success ({ok[0]}/{len(PERTURB)})", flush=True)
    if args.out:
        json.dump(out, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"-> {args.out}: {sum(len(v) for v in out.values())} plans / {len(out)} keys")
    if args.add_lib:
        lib = json.load(open(args.lib, encoding="utf-8"))
        for k, es in out.items():
            cur = lib["plans"].setdefault(k, [])
            have = {json.dumps(x.get("human")) for x in cur}
            es = [e for e in es if json.dumps(e.get("human")) not in have]
            lib["plans"][k] = (es + cur) if args.first else (cur + es)
        json.dump(lib, open(args.lib, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
        print(f"-> added to the library: {args.lib}")


def cmd_safety(args):
    """For library plans, check and show safety when the detonation is missed (--write writes miss_safe / miss_min_dist)"""
    lib = json.load(open(args.lib, encoding="utf-8"))
    S = Sim(args.rom, args.bios, [args.base])
    keys = args.keys.split(",") if args.keys else list(lib["plans"])
    for k in keys:
        kk, _, sp = k.partition("@")
        sc, d = map(int, kk.split("/"))
        sp = int(sp) if sp else lib["speed"]
        for i, e in enumerate(lib["plans"].get(k, [])):
            if e.get("type") != "act":
                continue
            ms = S.miss_safety(sc, d, sp, e)
            if not ms:
                continue
            e["miss_safe"], e["miss_min_dist"] = not ms["hurt"], ms["min_dist"]
            print(f"{k:9s} #{i} {e.get('source', 'search'):10s} mame {e.get('mame', '-'):6s} detonate {ms['trigger_at']:4d} F: "
                  + ("hit if missed" if ms["hurt"] else f"not hit if missed (closest {ms['min_dist']} dots)"), flush=True)
    if args.write:
        json.dump(lib, open(args.lib, "w", encoding="utf-8"), ensure_ascii=False, indent=0)


def cmd_scan(args):
    lib = json.load(open(args.lib, encoding="utf-8"))
    refs = []
    for p in args.records:
        refs += scan_file(p, lib["script_ptrs"], sides=tuple(args.sides))
    for ref in refs:
        key = key_of(ref["sc"], ref["d"], ref["speed"], lib["speed"])
        have = "has plan" if lib["plans"].get(key) else "no plan"
        print(f"{key:9s} {ref['file']} F{ref['start']:<7d} [{have}] {describe(ref)}")
    if args.out:
        json.dump(refs, open(args.out, "w", encoding="utf-8"), ensure_ascii=False)
        print(f"-> {args.out}: {len(refs)} formations")
    n_p = sum(r["perfect"] for r in refs)
    print(f"formations {len(refs)}, of which perfect {n_p}")


def main():
    ap = argparse.ArgumentParser(description="Extract how formations were played from records of human play and turn them into perfect plans")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("scan", "replay"):
        p = sub.add_parser(name)
        p.add_argument("records", nargs="+", help="*.tssrec")
        p.add_argument("--lib", default=LIB_PATH)
        p.add_argument("--sides", type=int, nargs="+", default=[1, 2], help="sides to check (1P / 2P)")
        p.add_argument("-o", "--out", default=None)
    p = sub.choices["replay"]
    p.add_argument("--rom", required=True)
    p.add_argument("--bios", required=True)
    p.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"),
                   help="record that gives the simulator's starting state (default perfect/base_state.tssrec)")
    p.add_argument("--keys", default=None, help="formations to check (e.g. 21/0@15,13/0)")
    p.add_argument("--all", action="store_true", help="also try formations that were not perfects")
    p.add_argument("--no-plan", dest="plan", action="store_false", help="do not search when tracing fails")
    p.add_argument("--shifts", type=int, nargs="+", default=[0, 1, -1, 2, -2, 3], help="candidate start alignment offsets (frames)")
    p.add_argument("--mirror", action="store_true", help="also check the mirrored plan (the other direction)")
    p.add_argument("--add-lib", action="store_true", help="add checked plans to the library")
    p.add_argument("--first", action="store_true", help="add at the front of the library (default: at the end)")
    p = sub.add_parser("safety", help="check safety of library plans when the detonation is missed")
    p.add_argument("--lib", default=LIB_PATH)
    p.add_argument("--rom", required=True)
    p.add_argument("--bios", required=True)
    p.add_argument("--base", default=os.path.join(HERE, "perfect", "base_state.tssrec"),
                   help="record that gives the simulator's starting state (default perfect/base_state.tssrec)")
    p.add_argument("--keys", default=None)
    p.add_argument("--write", action="store_true", help="write the results to the library")
    a = ap.parse_args()
    if a.cmd == "scan":
        cmd_scan(a)
    elif a.cmd == "safety":
        cmd_safety(a)
    else:
        replay(a)


if __name__ == "__main__":
    main()
