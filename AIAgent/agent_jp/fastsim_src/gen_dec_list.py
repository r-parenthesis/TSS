#!/usr/bin/env python3
"""
fs_dec_list.h（fs_dec.c が作る処理の一覧）を書き直す。m68kops.c の命令の処理を変えたときに使う。

    python3 gen_dec_list.py

どの命令の語・どの 2 命令の組について専用の処理を作るかは、今の fs_dec_list.h と同じにする（先読みで実行された回数の多い順に
選んだもの。README_fastsim.md の「命令を先に解読しておく」）。そのほか（種類・フラグの分類・長さ・クロック数）は m68kops.c から求め直す。

  H(処理の名前, 種類, 分類, 長さ)                             命令の種類ごとの処理
  S(命令の語, 処理の名前, 種類, 分類, クロック数)             命令の語ごとの処理
  P(命令の語, 名前, 分類, 長さ, クロック数, 命令の語, 名前, 種類, q, クロック数)   2 命令の組の処理
種類: S 続きの命令へ進む、F すぐ先への 8 ビットの分岐、C そのほかの分岐。
分類: W N Z V C を読まずにすべて書く、T N Z V C もメモリも扱わない、M メモリだけを扱う、N そのほか（組の 1 つ目では M も T とする）。
長さ: 語の数。q: 組の後で N Z V C が要らないときの版も作るなら 1。
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
# fs_dec.c のマクロで扱えるもの・扱えないもの
ALLOW = set("""m68ki_read_8 m68ki_read_16 m68ki_read_32 m68ki_write_8 m68ki_write_16 m68ki_write_32 m68ki_push_16 m68ki_push_32
 m68ki_pull_32 m68ki_branch_8 m68ki_branch_16 m68ki_jump m68ki_trace_t0 m68ki_cmpild_callback
 m68ki_shift_8_table m68ki_shift_16_table m68ki_shift_32_table""".split())
BAD = re.compile(r"\b(REG_SP_BASE|FLAG_[STM]|FLAG_INT_MASK|CPU_STOPPED|REG_VBR|REG_USP|REG_ISP|REG_MSP|REG_SFC|REG_DFC|REG_FP\w*"
                 r"|fs_illg|M68K_\w+|m68ki_set_\w+|m68ki_get_sr|m68ki_get_ccr|m68ki_exception_\w+)\b")
ACC = re.compile(r"m68ki_(?:read|write|push|pull)_(?:8|16|32)\b|\bOPER_(?!I_)\w+|\bFS_WRITE_32_PD\b")


def words(b):
    n = 1 + len(re.findall(r"\bOPER_I_(?:8|16)\(\)", b)) + 2 * len(re.findall(r"\bOPER_I_32\(\)", b))
    n += len(re.findall(r"\b(?:EA|OPER)_(?:AY_DI|AX_DI|AY_IX|AX_IX|AW|PCDI|PCIX)_(?:8|16|32)\(\)", b))
    return n + 2 * len(re.findall(r"\b(?:EA|OPER)_AL_(?:8|16|32)\(\)", b))


def writes_all(n, b):
    """N Z V C をすべて書き、前の値を読まない処理か"""
    if re.match(r"(asl|asr|lsl|lsr|rol|ror)_(8|16|32)_r$", n):
        return True
    if re.search(r"COND_|XFLAG_AS_1|FLAG_[NZVC]\s*(\||&|\^)=|\bif\s*\(", b):
        return False
    return all((m := re.search(r"\bFLAG_%s\b" % f, b)) and re.match(r"FLAG_%s\s*=[^=]" % f, b[m.start():]) for f in "NZVC")


def safe(n, b):
    """途中でやめて、An だけを戻せば、元の処理で始めからやり直せるか（やめるのは、作業用 RAM などの外を読み書きする前）"""
    a = [re.sub(r"OPER_\w+", "OPER", x) for x in ACC.findall(b)]
    k = " ".join(re.sub(r"m68ki_(\w+)_\d+", r"\1", x) for x in a)
    if k in ("", "OPER", "write", "push", "read write"):          # read write は同じ番地（読むときに、書けるかも確かめる）
        return True
    if k == "pull":
        return n == "rts_32"
    if k in ("OPER write", "OPER FS_WRITE_32_PD", "FS_WRITE_32_PD"):
        return n.startswith("move_")                                # 書いた後でフラグを変える
    if k == "OPER OPER":
        return n.startswith("cmpm_")
    if k == "OPER read write":
        return bool(re.match(r"(addx|subx|abcd|sbcd)_", n))
    return n in ("movem_32_re_pd", "movem_32_er_pi")               # fs_dec.c に専用のものがある


class Ops:
    """m68kops.c の処理（info: 名前 → (種類 S / C, 分類, 長さ)）と、命令の語 → (名前, クロック数)"""

    def __init__(self, src=HERE):
        t = open(os.path.join(src, "m68kops.c"), encoding="utf-8").read()
        body = {m[1]: m[2] for m in re.finditer(r"^FS_OP\(m68k_op_(\w+)\)\n\{\n(.*?)^\}\n", t, re.S | re.M)}
        self.rows = [(n, int(m, 16), int(k, 16), int(c)) for n, m, k, c in
                     re.findall(r"\{m68k_op_(\w+)\s*,\s*(0x[0-9a-f]+),\s*(0x[0-9a-f]+),\s*\{\s*(\d+)", t)]
        self.memo, self.info = {}, {}
        for n, _, _, c in self.rows:
            if c <= 0 or n in self.info or n not in body:
                continue
            b = body[n].replace("if(CPU_TYPE_IS_010_LESS(CPU_TYPE))", "")
            div = bool(re.match(r"div[us]_16_d$", n))
            if div:
                b = b.replace("m68ki_exception_trap(EXCEPTION_ZERO_DIVIDE);", "")
            if BAD.search(b) or not set(re.findall(r"\bm68ki_\w+", b)) <= ALLOW or not safe(n, b):
                continue
            ctl = "m68ki_branch" in b or "m68ki_jump" in b
            cls = "W" if not ctl and not div and writes_all(n, b) else "N"
            if cls == "N" and not re.search(r"FLAG_[NZVC]\b|COND_", b) and not ctl:
                cls = "M" if ACC.search(b) else "T"
            self.info[n] = ("C" if ctl else "S", cls, words(b))

    def of(self, op):
        if op not in self.memo:
            r = None
            for n, m, k, c in self.rows:
                if op & m == k:
                    r = (n, c)
            self.memo[op] = r
        return self.memo[op]

    def kind(self, op):
        k = self.info[self.of(op)[0]][0]
        return "F" if k == "C" and op & 0xF000 == 0x6000 and 0 < op & 0xFF < 0x80 else k

    def can_pair(self, a, b):
        (n1, _), (n2, _) = self.of(a), self.of(b)
        return n1 in self.info and n2 in self.info and self.info[n1][0] == "S" and not re.match(r"div[us]_", n1)

    def write(self, path, names, singles, pairs):
        out = ["/* gen_dec_list.py が m68kops.c から作る。手で書き換えない */", "#ifdef H"]
        for n in dict.fromkeys(r[0] for r in self.rows):
            if n in names and n in self.info:
                out.append("H(%s, %s, %s, %d)" % ((n,) + self.info[n]))
        out += ["#endif", "#ifdef S"]
        for op in sorted(singles):
            n, c = self.of(op)
            if n in self.info:
                out.append(f"S(0x{op:04X}, {n}, {self.kind(op)}, {self.info[n][1]}, {c})")
        out += ["#endif", "#ifdef P"]
        for a, b in sorted(pairs):
            if not self.can_pair(a, b):
                continue
            (n1, c1), (n2, c2) = self.of(a), self.of(b)
            (_, l1, w1), (_, l2, _) = self.info[n1], self.info[n2]
            # 組の後のフラグ: 2 つ目が W ならその値、1 つ目が W ならその値（行き先の分からない分岐・dbf の後は、いつも要るとする）
            q = l2 == "W" or (l1 == "W" and not re.match(r"rts_|(jsr|jmp)_32_(?!al)|dbf_", n2))
            out.append(f"P(0x{a:04X}, {n1}, {l1 if l1 in 'WN' else 'T'}, {w1}, {c1}, 0x{b:04X}, {n2}, {self.kind(b)}, {int(q)}, {c2})")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out + ["#endif"]) + "\n")
        return len(out)


if __name__ == "__main__":
    path = os.path.join(HERE, "fs_dec_list.h")
    t = open(path, encoding="utf-8").read()
    ops = Ops()
    ops.write(path, set(re.findall(r"^H\((\w+)", t, re.M)), {int(x, 16) for x in re.findall(r"^S\((0x\w+)", t, re.M)},
              {(int(a, 16), int(b, 16)) for a, b in re.findall(r"^P\((0x\w+), \w+, \w, \d+, \d+, (0x\w+)", t, re.M)})
    n = open(path, encoding="utf-8").read()
    print("fs_dec_list.h:", *(f"{k} {len(re.findall('^' + k + chr(92) + '(', n, re.M))}" for k in "HSP"),
          "変更なし" if n == t else "書き直しました")
