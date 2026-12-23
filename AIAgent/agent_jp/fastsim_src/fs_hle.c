/*
 * tss_fastsim: 先読みの命令の多くを占める小さいループの、「何も起きない回」だけを C でまとめて進める（2026-12-23）。
 *
 * ループの入口に ILLEGAL 命令（$4AFC）を置き、そこへ来たら（_tss_fastsim.c の fs_illg から fs_hle_run）、
 *   1. 何も起きない回（空の枠・当たらない相手など。RAM を書かない）を C でまとめて進め、
 *   2. 何か起きる回に来たら、入口の命令 1 つの働きだけをここで行い、その次の命令から 68000 の処理を続ける。
 * レジスタ・X フラグ・クロック数は、68000 で実行した場合と同じ値にする（N Z V C も、後の命令が読む前に書き換えない所は同じ）。
 * 番地が作業用 RAM / 割り当ての外なら、進めずに 68000 の処理に任せる（壊れた局面での動きも変えない）。
 * P ROM のその部分が元のもの（TSS の 224-p1）と違うときは、置き換えない（fs_hle_patch が中身を確かめる）。
 */
#include "m68kcpu.h"
#include "fs_hle.h"

#define N_SITE 8
static const struct { unsigned at, end, sum; unsigned op; } site[N_SITE] = {
    {0x002244, 0x002262, 0x88BF40B5, 0x4A28},   /* 物体を順に呼ぶ: 空の枠を飛ばす */
    {0x007EFE, 0x007F98, 0x2B537035, 0x4A28},   /* 当たりを調べる（+$96 の相手） */
    {0x007FEC, 0x00806E, 0x18C59B52, 0x3019},   /* 32 個の一覧（$4900(A4)）: 空の所を飛ばす */
    {0x00741C, 0x0074AE, 0xD8550C56, 0x4A28},   /* 当たりを調べる */
    {0x007A16, 0x007AC4, 0x4A48B2CB, 0x4A28},   /* 当たりを調べる（+$95 の相手。すでに当たった組を除く） */
    {0x02A5EC, 0x02A5F6, 0x710A5A61, 0x32D8},   /* 32 個の一覧の写し */
    {0x00D9A6, 0x00D9B6, 0xCECC48DC, 0x3400},   /* 向きの表（$01139C）を探す */
    {0x0297A6, 0x0297B6, 0xEEDCC738, 0x3401},   /* 同上 */
};

static unsigned sum_of(const uint8_t *m, unsigned a, unsigned e) {
    unsigned h = 0x811C9DC5u;
    for (; a < e; a++) h = (h ^ m[a]) * 0x01000193u;
    return h;
}

/* m（P ROM）のループの入口に ILLEGAL を置く。中身が元のものと違う所はそのまま。置いた数を返す
   mask: ビット i が 1 の所だけ置く（確かめる用。ふだんはすべて） */
int fs_hle_patch(uint8_t *m, unsigned mask) {
    int n = 0;
    for (int i = 0; i < N_SITE; i++)
        if ((mask >> i & 1) && sum_of(m, site[i].at, site[i].end) == site[i].sum) { m[site[i].at] = 0x4A; m[site[i].at + 1] = 0xFC; n++; }
    return n;
}
/* 元の命令に戻す（fs_hle_patch の後にだけ呼ぶ） */
void fs_hle_unpatch(uint8_t *m) {
    for (int i = 0; i < N_SITE; i++)
        if (m[site[i].at] == 0x4A && m[site[i].at + 1] == 0xFC) {
            m[site[i].at] = (uint8_t)(site[i].op >> 8); m[site[i].at + 1] = (uint8_t)site[i].op;
        }
}

static inline int in_ram(unsigned a, unsigned n) { a &= 0xFFFFFF; return a >= 0x100000u && a + n <= 0x110000u; }
static inline int sx16(unsigned v) { return (int16_t)v; }
#define CY(op) CYC_INSTRUCTION[op]

static inline void flags_b(unsigned v) { FLAG_N = NFLAG_8(v); FLAG_Z = v; FLAG_V = VFLAG_CLEAR; FLAG_C = CFLAG_CLEAR; }
static inline void flags_w(unsigned v) { FLAG_N = NFLAG_16(v); FLAG_Z = v; FLAG_V = VFLAG_CLEAR; FLAG_C = CFLAG_CLEAR; }
/* 32 ビットの足し算・引き算の X（繰り上がり・借り）。値は 0 か 0x100 */
#define X_SUB(d, s) (((unsigned)(d) < (unsigned)(s)) ? 0x100u : 0u)
#define X_ADD(d, s) (((unsigned)((unsigned)(d) + (unsigned)(s)) < (unsigned)(s)) ? 0x100u : 0u)

/* クロック数（表の値から 1 回だけ計算する） */
static int cy_ready = 0;
static int c_tst, c_beqw_t, c_beqw_n, c_b_t, c_b_n, c_cmpa, c_ptr, c_tstl, c_xy2, c_xy1, c_sub, c_sub2, c_cmp, c_side, c_subw,
           c_next, c_next4, c_loop, c_loop_end, c_btst;
static void cy_init(void) {
    c_tst = CY(0x4A28); c_beqw_t = CY(0x6700); c_beqw_n = CY(0x6700) + CYC_BCC_NOTAKE_W;
    c_b_t = CY(0x6706); c_b_n = CY(0x6706) + CYC_BCC_NOTAKE_B;
    c_cmpa = CY(0xB1CD);
    c_ptr = CY(0x7200) + CY(0x3228) + CY(0x45F9) + CY(0x2472);
    c_tstl = CY(0x4AAA);
    c_xy1 = CY(0x7400) + CY(0x3410);                    /* moveq / move.w (A0),D2 */
    c_xy2 = CY(0x7400) + CY(0x3428);                    /* moveq / move.w 2(A0),D2 */
    c_cmp = CY(0xB485);
    c_sub = CY(0x322A) + CY(0x48C1) + CY(0x9481);       /* move.w d(A2),D1 / ext.l / sub.l（add.l も同じ） */
    c_subw = CY(0x926A) + CY(0x48C1) + CY(0x9681);
    c_sub2 = CY(0x2602);                                /* move.l D2,D3 */
    c_side = CY(0x4A28);
    c_next = CY(0x41E8); c_next4 = CY(0x528C);
    c_loop = CY(0x51C8) + CYC_DBCC_F_NOEXP; c_loop_end = CY(0x51C8) + CYC_DBCC_F_EXP;
    c_btst = CY(0x0714);
    cy_ready = 1;
}

/* 当たりを調べる 3 つのループ。v: 0 = $741C、1 = $7EFE（+$96 を見る）、2 = $7A16（+$95 と、(A4) のビット D3 を見る） */
static void collide(int v, unsigned exit_pc) {
    const uint8_t *m = g_mem;
    unsigned a0 = REG_A[0], a2 = REG_A[2], a4 = REG_A[4], a5 = REG_A[5];
    unsigned d0 = REG_D[0], d1 = REG_D[1], d2 = REG_D[2], d3 = REG_D[3], x = FLAG_X;
    const int d4 = (int)REG_D[4], d5 = (int)REG_D[5], d6 = (int)REG_D[6], d7 = (int)REG_D[7];
    int cyc = 0;
    for (;;) {
        unsigned n1 = d1, n2 = d2, n3 = d3, na2 = a2, nx = x;
        int c;
        if (!in_ram(a0, 0x100) || (v == 2 && !in_ram(a4, 1))) break;
        const uint8_t *o = m + (a0 & 0xFFFFFF);
        do {
            c = c_tst;
            if (!o[0x28]) { c += c_beqw_t; break; }
            c += c_beqw_n;
            if (v) {
                c += c_tst;
                if (!o[v == 1 ? 0x96 : 0x95]) { c += c_beqw_t; break; }
                c += c_beqw_n;
            }
            if (v == 2) {
                c += c_btst;
                if (m[a4 & 0xFFFFFF] & (1u << (d3 & 7))) { c += c_beqw_t; break; }
                c += c_beqw_n;
            }
            c += c_cmpa;
            if (a0 == a5) { c += c_beqw_t; break; }
            c += c_beqw_n + c_ptr;
            n1 = fs_ld16(o + 8);
            na2 = fs_ld32(m + 0x40000 + n1);
            unsigned p = (na2 - 8) & 0xFFFFFF;
            if (p >= 0x300000u || !fs_mapped(p) || !fs_mapped(p + 7)) goto native;
            const uint8_t *q = m + p;                    /* -8(A2) から */
            c += c_tstl;
            if (fs_ld32(q + 4)) c += c_b_t;
            else {
                c += c_b_n + c_tstl;
                if (!fs_ld32(q)) { c += c_b_t; break; }
                c += c_b_n;
            }
            unsigned t = fs_ld16(o);
            c += c_xy1 + c_sub + c_cmp;
            if (v != 2) { c += c_sub2; n3 = t; }
            n1 = (unsigned)sx16(fs_ld16(q + 6)); nx = X_SUB(t, n1); n2 = t - n1;
            if ((int)n2 < d5) { c += c_b_t; break; }
            c += c_b_n + c_sub + c_cmp;
            if (v == 2) c += c_xy1;
            n1 = (unsigned)sx16(fs_ld16(q + 2)); nx = X_SUB(t, n1);
            if (v == 2) n2 = t - n1; else n3 = t - n1;
            if ((int)(t - n1) > d4) { c += c_b_t; break; }
            t = fs_ld16(o + 2);
            c += c_b_n + c_xy2 + c_side;
            n2 = t;
            if (v != 2) { c += c_sub2; n3 = t; }
            if (o[0x21] & 0x80) {
                c += c_b_t + c_sub + c_cmp;
                n1 = (unsigned)sx16(fs_ld16(q)); nx = X_SUB(t, n1); n2 = t - n1;
                if ((int)n2 > d7) { c += c_b_t; break; }
                c += c_b_n + c_subw + c_cmp;
                if (v == 2) c += c_xy2;
                n1 = (unsigned)sx16((n1 - fs_ld16(q + 4)) & 0xFFFF); nx = X_SUB(t, n1);
                if (v == 2) n2 = t - n1; else n3 = t - n1;
                if ((int)(t - n1) < d6) { c += c_b_t; break; }
            } else {
                c += c_b_n + c_sub + c_cmp;
                n1 = (unsigned)sx16(fs_ld16(q + 4)); nx = X_ADD(t, n1); n2 = t + n1;
                if ((int)n2 > d7) { c += c_b_t; break; }
                c += c_b_n + c_sub + c_cmp;
                if (v == 2) c += c_xy2;
                n1 = (unsigned)sx16(fs_ld16(q)); nx = X_ADD(t, n1);
                if (v == 2) n2 = t + n1; else n3 = t + n1;
                if ((int)(t + n1) < d6) { c += c_b_t; break; }
            }
            goto native;                                 /* 当たる: この回は 68000 の処理で行う */
        } while (0);
        /* 当たらない: 次の枠へ */
        d1 = n1; d2 = n2; d3 = n3; a2 = na2; x = nx;
        a0 += 0x100; cyc += c + c_next;
        if (v == 2) { a4 += 1; cyc += c_next4; }
        unsigned r = (d0 - 1) & 0xFFFF;
        d0 = (d0 & 0xFFFF0000u) | r;
        if (r == 0xFFFF) {
            REG_D[0] = d0; REG_D[1] = d1; REG_D[2] = d2; REG_D[3] = d3; REG_A[0] = a0; REG_A[2] = a2; REG_A[4] = a4; FLAG_X = x;
            USE_CYCLES(cyc + c_loop_end - CY(0x4AFC) + (v ? CY(0x6000) : 0));   /* $7EFE・$7A16 は、ループの後に bra が 1 つある */
            REG_PC = exit_pc;                            /* 次は clr.w（N Z V C を書き換える） */
            return;
        }
        cyc += c_loop;
    }
native:
    REG_D[0] = d0; REG_D[1] = d1; REG_D[2] = d2; REG_D[3] = d3; REG_A[0] = a0; REG_A[2] = a2; REG_A[4] = a4; FLAG_X = x;
    USE_CYCLES(cyc + c_tst - CY(0x4AFC));
    flags_b(fs_read_8(a0 + 0x28));                       /* 入口の命令: tst.b $28(A0) */
    REG_PC += 2;
}

/* 向きの表を探すループ。cnt: 数えるレジスタ（D0 か D1）。割り算の結果 D3 が表の値以上になるところまで */
static void dir_table(unsigned *cnt, unsigned exit_pc) {
    unsigned a = REG_A[0], d2 = REG_D[2], d3 = REG_D[3], k = *cnt;
    int cyc = -CY(0x4AFC);
    const int c1 = CY(0x3400) + 2 * CY(0xD442) + CY(0x2430) + CY(0xB682);
    if (a != 0x01139Cu || (k & 0xFFFF) > 7) {            /* 思った使い方でない: 入口の命令（move.w Dn,D2）だけ */
        REG_D[2] = (d2 & 0xFFFF0000u) | (k & 0xFFFF);
        flags_w(k & 0xFFFF);
        USE_CYCLES(cyc + CY(0x3400));
        return;
    }
    for (;;) {
        d2 = fs_ld32(g_mem + a + (k & 0xFFFF) * 4);
        cyc += c1;
        if (d3 >= d2) { cyc += CY(0x54C8); break; }
        unsigned r = (k - 1) & 0xFFFF;
        k = (k & 0xFFFF0000u) | r;
        if (r == 0xFFFF) { cyc += CY(0x54C8) + CYC_DBCC_F_EXP; break; }
        cyc += CY(0x54C8) + CYC_DBCC_F_NOEXP;
    }
    REG_D[2] = d2; *cnt = k;
    FLAG_X = 0;
    USE_CYCLES(cyc);
    REG_PC = exit_pc;                                    /* 次は addq.w（X N Z V C をすべて書き換える） */
}

/* pc: ILLEGAL の番地。ここで扱う番地なら 1 */
int fs_hle_run(unsigned pc) {
    if (!cy_ready) cy_init();
    switch (pc) {
    case 0x002244: {
        unsigned a0 = REG_A[0], d1 = REG_D[1];
        const int c1 = c_tst + c_b_t + CY(0x41E8);
        int cyc = -CY(0x4AFC);
        while (in_ram(a0, 0x100) && !g_mem[(a0 & 0xFFFFFF) + 0x28]) {
            unsigned r = (d1 - 1) & 0xFFFF;
            a0 += 0x100; d1 = (d1 & 0xFFFF0000u) | r; cyc += c1;
            if (r == 0xFFFF) {
                REG_A[0] = a0; REG_D[1] = d1; flags_b(0);
                USE_CYCLES(cyc + c_loop_end);
                REG_PC = 0x002262;
                return 1;
            }
            cyc += c_loop;
        }
        REG_A[0] = a0; REG_D[1] = d1;
        USE_CYCLES(cyc + c_tst);
        flags_b(fs_read_8(a0 + 0x28));
        REG_PC += 2;
        return 1;
    }
    case 0x007EFE: collide(1, 0x007EF4); return 1;
    case 0x00741C: collide(0, 0x0074AE); return 1;
    case 0x007A16: collide(2, 0x007A08); return 1;
    case 0x007FEC: {
        unsigned a1 = REG_A[1], d1 = REG_D[1], d2 = REG_D[2], d3 = REG_D[3], d0 = REG_D[0], x = FLAG_X;
        const int cm = CY(0x3019), cb = CY(0x0702), cn = CY(0x5243);
        int cyc = -CY(0x4AFC);
        while (in_ram(a1, 2)) {
            unsigned w = fs_ld16(g_mem + (a1 & 0xFFFFFF));
            if (w && !(d2 & (1u << (d3 & 31)))) break;   /* 調べる相手: 68000 の処理で行う */
            cyc += cm + (w ? c_b_n + cb + c_b_t : c_b_t) + cn;
            d0 = (d0 & 0xFFFF0000u) | w; a1 += 2;
            x = (d3 & 0xFFFF) == 0xFFFF ? 0x100u : 0u;
            d3 = (d3 & 0xFFFF0000u) | ((d3 + 1) & 0xFFFF);
            unsigned r = (d1 - 1) & 0xFFFF;
            d1 = (d1 & 0xFFFF0000u) | r;
            if (r == 0xFFFF) {
                REG_D[0] = d0; REG_D[1] = d1; REG_D[3] = d3; REG_A[1] = a1; FLAG_X = x;
                USE_CYCLES(cyc + c_loop_end);
                REG_PC = 0x00806E;                       /* 次は move.l（N Z V C を書き換える） */
                return 1;
            }
            cyc += c_loop;
        }
        REG_D[1] = d1; REG_D[3] = d3; FLAG_X = x;
        USE_CYCLES(cyc + cm);
        REG_A[1] = a1 + 2;
        unsigned w = fs_read_16(a1);                     /* 入口の命令: move.w (A1)+,D0 */
        REG_D[0] = (d0 & 0xFFFF0000u) | w; flags_w(w);
        return 1;
    }
    case 0x02A5EC: {
        unsigned a0 = REG_A[0], a1 = REG_A[1], d0 = REG_D[0], d1 = REG_D[1];
        const int cm = CY(0x32D8), cq = CY(0x7201);
        int cyc = -CY(0x4AFC);
        unsigned n = (d0 & 0xFFFF) + 1;
        if (n <= 64 && in_ram(a0, n * 2) && in_ram(a1, n * 2)) {
            for (unsigned i = 0; i < n; i++) {
                unsigned w = fs_ld16(g_mem + ((a0 + 2 * i) & 0xFFFFFF));
                fs_st16(g_mem + ((a1 + 2 * i) & 0xFFFFFF), w);
                cyc += cm + (w ? c_b_n + cq : c_b_t) + (i + 1 < n ? c_loop : c_loop_end);
                if (w) d1 = 1;
            }
            REG_A[0] = a0 + 2 * n; REG_A[1] = a1 + 2 * n; REG_D[0] = d0 | 0xFFFF; REG_D[1] = d1;
            USE_CYCLES(cyc);
            REG_PC = 0x02A5F6;                           /* 次は tst.b（N Z V C を書き換える） */
            return 1;
        }
        REG_A[0] = a0 + 2; REG_A[1] = a1 + 2;
        USE_CYCLES(cyc + cm);
        unsigned w = fs_read_16(a0);
        fs_write_16(a1, w); flags_w(w);
        return 1;
    }
    case 0x00D9A6: dir_table(&REG_D[0], 0x00D9B6); return 1;
    case 0x0297A6: dir_table(&REG_D[1], 0x0297B6); return 1;
    }
    return 0;
}
