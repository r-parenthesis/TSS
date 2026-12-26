/*
 * _tss_fastsim: Twinkle Star Sprites の先読み（tss_sim.GameSim）の C 版の中心部分。
 *
 * 68000 の実行には Musashi（MIT ライセンス、src/m68k*.c）を使う。
 * メモリの割り当て、フレームの区切り（$00492A）、入力の与え方、記録する値は tss_sim.GameSim と同じ。
 * Python 側の包み（tss_fastsim.py）が GameSim と同じ使い方にする。
 *
 * Musashi の CPU は 1 つしかないので、Core を複数作ったときは、呼び出しのたびに
 * その Core のメモリと CPU の状態に切り替える。
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <string.h>
#include <stdint.h>
#include "m68k.h"
#include "fs_hle.h"
#include "fs_dec.h"

#ifdef FS_PROFILE
/* 計測用のビルド（setup_fastsim.py で FS_PROFILE=1）: 先読み中の番地ごとの命令数と、C の中の時間 */
#include <time.h>
static uint32_t *g_hist = NULL;
static double t_rec = 0, t_run = 0;
static long long n_runs = 0, n_frames = 0;
static double now_s(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return ts.tv_sec + ts.tv_nsec * 1e-9; }
#endif

#define MEM_SIZE   0x1000000u        /* 24 ビットの番地 */
#define PAGE_SHIFT 12                /* 4KB ごとに「割り当てられているか」を持つ */
#define NPAGES     (MEM_SIZE >> PAGE_SHIFT)

#define FRAME_WAIT 0x00492Au         /* 主な流れが次のフレームを待つループ */
#define WAIT_CALL  0x0048EAu         /* 「次のフレームを待つ」処理（_call_addr の方式では止める） */
#define STOP_ADDR  0xF00000u         /* 呼び出しから戻ったことを知るための番地 */
#define P2_FIELD   0x103400u
#define P2_PLAYER  0x105900u

enum { MODE_IDLE = 0, MODE_RUN = 1, MODE_CALL = 2 };

typedef struct {
    PyObject_HEAD
    uint8_t *mem;
    uint8_t mapped[NPAGES];
    uint8_t readonly[NPAGES];        /* ROM の領域。実機と同じく、ゲームの書き込みは無視する */
    unsigned char *ctx;              /* Musashi の CPU の状態 */
    long faults, waits;
    int hle, hle_on;                 /* 小さいループの早送り（fs_hle.c）: 使う所（ビット。0 = 使わない）・今 ILLEGAL を置いてある所 */
    fs_dec *dec;                     /* 命令を解読済みの表（fs_dec.c）。使えないビルドなら NULL */
    int dec_on;                      /* 解読済みの表を使うか */
    long long rom_writes;            /* 無視した ROM への書き込みの回数（壊れた局面から先読みしたときなど） */
} Core;

/* ---- 実行中の状態（Musashi のコールバックから使う） ---- */
uint8_t *g_mem = NULL;
static const uint8_t *g_mapped = NULL;
const uint8_t *g_readonly = NULL;
long long *g_rom_writes = NULL;
static int g_fault = 0;
static int g_mode = MODE_IDLE;
static int g_stop = 0;
static long long g_cycles = 0;       /* 最後の run / call で使ったクロック数 */
static unsigned int g_ctx_size = 0;
static long *g_waits = NULL;

/* 止まる番地には ILLEGAL 命令（$4AFC）を置き、fs_illg で処理する（命令ごとの呼び出しをしないため）。
   元の命令は、RUN の方式では fs_illg がその働きを代わりに行う */
#define OP_ILLEGAL 0x4AFCu
#define CYC_PER_INSN 12               /* 命令数の上限をクロック数に直す目安（実際の平均は 1 命令 10 クロック前後） */

/* RUN の方式の状態 */
static int r_t, r_first, r_frames, r_record_boxes;
static PyObject *r_out, *r_ppos, *r_boxes;
static uint8_t r_kinds[256];
static int r_kinds_all;
static int r_prev[3];
static int r_pyerr;
static int r_stop_life;               /* 0 以上なら、2P の体力（$10D014）がこれより減ったフレームを記録したところで止める */
static int r_nrec;                    /* この run / 続きで記録したフレームの数 */
static int r_skip_rec;                /* 続きから始めるとき: 最初の区切りでは記録しない（止まる前に記録済み） */
static int r_score;                   /* 1: 記録の代わりに、候補の評価（score_frame）を行う */
/* 入力: 関数なら毎フレーム呼ぶ。整数の並びなら最初に配列に写す。整数ならずっと同じ値 */
typedef struct { PyObject *fn; int kind; int konst; int n; int *seq; } Input;   /* kind: 0 なし 1 関数 2 並び 3 定数 */
static Input r_in[3];

int g_fs_fast = 0;                       /* fs_mem.h の速い経路を使えるか（fast_check） */
uint8_t g_mapped_tab[NPAGES];            /* 今の Core の mapped の写し（fs_mem.h の読み書きが使う） */
static inline int mapped(unsigned int a) { return g_mapped_tab[(a & 0xFFFFFF) >> PAGE_SHIFT]; }
static inline void fault(void) { g_fault = 1; g_stop = 1; m68k_end_timeslice(); }
void fs_fault(void) { fault(); }   /* fs_mem.h（CPU の処理の中の読み書き）から */
/* ROM の領域への書き込みは捨てる（実機と同じ）。捨てたら 1 */
static inline int rom_write(unsigned int a) {
    if (!g_readonly[(a & 0xFFFFFF) >> PAGE_SHIFT]) return 0;
    (*g_rom_writes)++;
    return 1;
}

unsigned int m68k_read_memory_8(unsigned int a) {
    a &= 0xFFFFFF;
    if (!mapped(a)) { fault(); return 0; }
    return g_mem[a];
}
unsigned int m68k_read_memory_16(unsigned int a) {
    a &= 0xFFFFFF;
    if (!mapped(a) || ((a & 0xFFF) == 0xFFF && !mapped(a + 1))) { fault(); return 0; }
    return ((unsigned)g_mem[a] << 8) | g_mem[a + 1];
}
unsigned int m68k_read_memory_32(unsigned int a) {
    a &= 0xFFFFFF;
    if (!mapped(a) || ((a & 0xFFF) > 0xFFC && !mapped(a + 3))) { fault(); return 0; }
    return ((unsigned)g_mem[a] << 24) | ((unsigned)g_mem[a + 1] << 16) | ((unsigned)g_mem[a + 2] << 8) | g_mem[a + 3];
}
void m68k_write_memory_8(unsigned int a, unsigned int v) {
    a &= 0xFFFFFF;
    if (!mapped(a)) { fault(); return; }
    if (rom_write(a)) return;
    g_mem[a] = (uint8_t)v;
}
void m68k_write_memory_16(unsigned int a, unsigned int v) {
    a &= 0xFFFFFF;
    if (!mapped(a) || ((a & 0xFFF) == 0xFFF && !mapped(a + 1))) { fault(); return; }
    if (rom_write(a)) return;
    g_mem[a] = (uint8_t)(v >> 8); g_mem[a + 1] = (uint8_t)v;
}
void m68k_write_memory_32(unsigned int a, unsigned int v) {
    a &= 0xFFFFFF;
    if (!mapped(a) || ((a & 0xFFF) > 0xFFC && !mapped(a + 3))) { fault(); return; }
    if (rom_write(a)) return;
    g_mem[a] = (uint8_t)(v >> 24); g_mem[a + 1] = (uint8_t)(v >> 16);
    g_mem[a + 2] = (uint8_t)(v >> 8); g_mem[a + 3] = (uint8_t)v;
}
unsigned int m68k_read_disassembler_8(unsigned int a) { return g_mem[a & 0xFFFFFF]; }
unsigned int m68k_read_disassembler_16(unsigned int a) { a &= 0xFFFFFF; return ((unsigned)g_mem[a] << 8) | g_mem[a + 1]; }
unsigned int m68k_read_disassembler_32(unsigned int a) { a &= 0xFFFFFF; return ((unsigned)m68k_read_disassembler_16(a) << 16) | m68k_read_disassembler_16(a + 2); }

/* ---- メモリの読み書き（Python 側の記録用。割り当ての外は 0） ---- */
static inline unsigned rd8(const uint8_t *m, unsigned a) { return m[a & 0xFFFFFF]; }
static inline unsigned rd16(const uint8_t *m, unsigned a) { return (rd8(m, a) << 8) | rd8(m, a + 1); }
static inline unsigned rd32(const uint8_t *m, unsigned a) { return (rd16(m, a) << 16) | rd16(m, a + 2); }
static inline void wr8(uint8_t *m, unsigned a, unsigned v) { m[a & 0xFFFFFF] = (uint8_t)v; }
static inline void wr32(uint8_t *m, unsigned a, unsigned v) {
    wr8(m, a, v >> 24); wr8(m, a + 1, v >> 16); wr8(m, a + 2, v >> 8); wr8(m, a + 3, v);
}

/* 物体の当たり判定の箱（tss_sim.GameSim.hitbox と同じ計算）を b に入れる（ylo, yhi, xlo, xhi）。なければ 0 を返す */
static int hitbox_vals(const uint8_t *m, const uint8_t *mp, unsigned obj, int b[4]) {
    unsigned fid = rd16(m, obj + 0x08);
    unsigned p = rd32(m, 0x040000 + fid);
    if (p < 8 || p >= 0x300000) return 0;
    unsigned q = p - 8;
    if (!mp[(q & 0xFFFFFF) >> PAGE_SHIFT] || !mp[((q + 7) & 0xFFFFFF) >> PAGE_SHIFT]) return 0;
    int f8 = (int16_t)rd16(m, q), f6 = (int16_t)rd16(m, q + 2), f4 = (int16_t)rd16(m, q + 4), f2 = (int16_t)rd16(m, q + 6);
    if (!f2 && !f4 && !f6 && !f8) return 0;
    int y1 = -f2, y2 = -f6, x1, x2;
    if (rd8(m, obj + 0x21) >= 0x80) { x1 = -f8; x2 = -f4; } else { x1 = f4; x2 = f8; }
    b[0] = y1 < y2 ? y1 : y2; b[1] = y1 < y2 ? y2 : y1; b[2] = x1 < x2 ? x1 : x2; b[3] = x1 < x2 ? x2 : x1;
    return 1;
}

/* 物体の当たり判定の箱。なければ Py_None */
static PyObject *hitbox_obj(const uint8_t *m, const uint8_t *mp, unsigned obj) {
    int b[4];
    if (!hitbox_vals(m, mp, obj, b)) Py_RETURN_NONE;
    return Py_BuildValue("(iiii)", b[0], b[1], b[2], b[3]);
}

/* 2P 側のフィールドの物体 [(slot, kind, x, y, hp), ...] */
static PyObject *field_list(const uint8_t *m, const uint8_t *kinds, int all) {
    PyObject *lst = PyList_New(0);
    if (!lst) return NULL;
    for (int i = 0; i < 30; i++) {
        unsigned o = P2_FIELD + i * 0x100;
        unsigned k = m[o + 0x7B];
        if (m[o + 0x28] && (all || kinds[k])) {
            PyObject *t = Py_BuildValue("(iiiii)", i, (int)k, (int)rd16(m, o + 2), (int)rd16(m, o), (int)m[o + 0x90]);
            if (!t || PyList_Append(lst, t) < 0) { Py_XDECREF(t); Py_DECREF(lst); return NULL; }
            Py_DECREF(t);
        }
    }
    return lst;
}

static PyObject *coin_obj(const uint8_t *m) {
    unsigned o = P2_FIELD + 31 * 0x100;
    if (!m[o + 0x28]) Py_RETURN_NONE;
    return Py_BuildValue("(iiiii)", (int)rd16(m, o + 2), (int)rd16(m, o), (int)m[o + 0x40], (int)m[o + 0x65], (int)m[o + 0x63]);
}

static int set_item_str(PyObject *d, const char *k, PyObject *v) {
    if (!v) return -1;
    int r = PyDict_SetItemString(d, k, v);
    Py_DECREF(v);
    return r;
}

/* 1 フレーム分の記録（tss_sim の _frame_hook の記録の部分） */
static int record_frame(void) {
    PyObject *objs = field_list(g_mem, r_kinds, r_kinds_all);
    if (!objs) return -1;
    if (PyList_Append(r_out, objs) < 0) { Py_DECREF(objs); return -1; }
    PyObject *pp = Py_BuildValue("(ii)", (int)rd16(g_mem, P2_PLAYER + 2), (int)rd16(g_mem, P2_PLAYER));
    if (!pp || PyList_Append(r_ppos, pp) < 0) { Py_XDECREF(pp); Py_DECREF(objs); return -1; }
    Py_DECREF(pp);
    if (r_record_boxes) {
        PyObject *d = PyDict_New();
        if (!d) { Py_DECREF(objs); return -1; }
        Py_ssize_t n = PyList_GET_SIZE(objs);
        for (Py_ssize_t i = 0; i < n; i++) {
            PyObject *slot = PyTuple_GET_ITEM(PyList_GET_ITEM(objs, i), 0);
            long s = PyLong_AsLong(slot);
            PyObject *hb = hitbox_obj(g_mem, g_mapped, P2_FIELD + (unsigned)s * 0x100);
            if (!hb || PyDict_SetItem(d, slot, hb) < 0) { Py_XDECREF(hb); Py_DECREF(d); Py_DECREF(objs); return -1; }
            Py_DECREF(hb);
        }
        if (set_item_str(d, "me", hitbox_obj(g_mem, g_mapped, P2_PLAYER)) < 0 ||
            set_item_str(d, "coin", coin_obj(g_mem)) < 0 ||
            set_item_str(d, "bombs", PyLong_FromLong(g_mem[0x10D021])) < 0 ||
            set_item_str(d, "life", PyLong_FromLong(g_mem[0x10D014])) < 0 ||
            set_item_str(d, "pstate", PyLong_FromLong(g_mem[0x105940])) < 0 ||
            PyList_Append(r_boxes, d) < 0) { Py_DECREF(d); Py_DECREF(objs); return -1; }
        Py_DECREF(d);
    }
    Py_DECREF(objs);
    return 0;
}

/* ---- 候補の評価（tss_p2_agent.score_candidate と同じ計算を、フレームごとに C で行う。2026-12-08） ----
   記録（物体の一覧・自機の位置・箱など）を Python の値として作らずに、最初に当たるフレーム・最小のすき間・
   ボムコイン・本当に体力が減るフレーム・最後の位置を、フレームごとにまとめていく */
typedef struct {
    int frames;                       /* 評価したフレームの数（score_candidate の t + 1） */
    int first_hit, min_gap, real_hit;
    int bomb_gain, wasted, has_coin_dist, coin_dist;
    int prev_coin, pcx, pcy, pcs;     /* 前のフレームのボムコイン（ボムの面のときだけ。位置と状態） */
    int lastx, lasty;
} Score;
static Score r_sc;
static struct {
    int n, margin, safe_gap, me_box[4], obj_box[4], st_hit, nhit, hit[16], field[4], wasted_dist, bombs0, life0;
} r_sp;

static inline int imax(int a, int b) { return a > b ? a : b; }
static inline int iabs(int a) { return a < 0 ? -a : a; }
/* 2 つの箱のすき間（tss_p2_agent._gap と同じ） */
static inline int box_gap(int ax, int ay, const int *ab, int bx, int by, const int *bb) {
    int gx = imax(bx + bb[2] - (ax + ab[3]), ax + ab[2] - (bx + bb[3]));
    int gy = imax(by + bb[0] - (ay + ab[1]), ay + ab[0] - (by + bb[1]));
    return imax(gx, gy);
}

static void score_reset(void) {
    memset(&r_sc, 0, sizeof(r_sc));
    r_sc.first_hit = r_sp.n + 1; r_sc.real_hit = r_sp.n + 1; r_sc.min_gap = r_sp.safe_gap;
}

/* 1 フレーム分の評価（score_candidate の 3 つのループの、そのフレームの分） */
static void score_frame(void) {
    const uint8_t *m = g_mem;
    int t = r_sc.frames;
    int mx = (int)rd16(m, P2_PLAYER + 2), my = (int)rd16(m, P2_PLAYER);
    int mb[4], ob[4];
    if (!hitbox_vals(m, g_mapped, P2_PLAYER, mb)) memcpy(mb, r_sp.me_box, sizeof(mb));
    for (int i = 0; i < 30; i++) {
        unsigned o = P2_FIELD + i * 0x100;
        if (!m[o + 0x28] || !(r_kinds_all || r_kinds[m[o + 0x7B]])) continue;
        if (!hitbox_vals(m, g_mapped, o, ob)) memcpy(ob, r_sp.obj_box, sizeof(ob));
        int g = box_gap(mx, my, mb, (int)rd16(m, o + 2), (int)rd16(m, o), ob);
        if (g < r_sc.min_gap) r_sc.min_gap = g;
        if (g <= r_sp.margin && r_sc.first_hit > t + 1) r_sc.first_hit = t + 1;
    }
    if (r_sp.bombs0 < 8) {            /* ボムコイン */
        if (m[0x10D021] > r_sp.bombs0) r_sc.bomb_gain = 1;
        unsigned o = P2_FIELD + 31 * 0x100;
        int bomb_face = m[o + 0x28] && m[o + 0x63] == 1;
        int cx = (int)rd16(m, o + 2), cy = (int)rd16(m, o);
        if (bomb_face) {
            int d = imax(iabs(cx - mx), iabs(cy - my));
            if (!r_sc.has_coin_dist || d < r_sc.coin_dist) r_sc.coin_dist = d;
            r_sc.has_coin_dist = 1;
        } else if (r_sc.prev_coin && r_sc.pcs == 1 && !r_sc.bomb_gain) {
            if (imax(iabs(r_sc.pcx - mx), iabs(r_sc.pcy - my)) < r_sp.wasted_dist) r_sc.wasted = 1;
        }
        r_sc.prev_coin = bomb_face;
        if (bomb_face) { r_sc.pcx = cx; r_sc.pcy = cy; r_sc.pcs = m[o + 0x40]; }
    }
    if (r_sc.real_hit == r_sp.n + 1) {
        int hit = m[0x10D014] < r_sp.life0;
        if (!hit && r_sp.st_hit)
            for (int i = 0; i < r_sp.nhit; i++) if (m[0x105940] == r_sp.hit[i]) { hit = 1; break; }
        if (hit) r_sc.real_hit = t + 1;
    }
    r_sc.lastx = mx; r_sc.lasty = my;
    r_sc.frames++;
}

/* 評価の結果（score_candidate と同じ形。評価（学習済み）は 0.0） */
static PyObject *score_result(void) {
    int room = 0;
    if (r_sc.frames) {
        int x = r_sc.lastx, y = r_sc.lasty;
        room = x - r_sp.field[0];
        if (r_sp.field[1] - x < room) room = r_sp.field[1] - x;
        if (y - r_sp.field[2] < room) room = y - r_sp.field[2];
        if (r_sp.field[3] - y < room) room = r_sp.field[3] - y;
    }
    int coin_dist = (r_sp.bombs0 < 8 && r_sc.has_coin_dist) ? r_sc.coin_dist : 0;
    return Py_BuildValue("(iiNNidii)", r_sc.first_hit, r_sc.min_gap, PyBool_FromLong(r_sc.bomb_gain),
                         PyBool_FromLong(r_sc.wasted), coin_dist, 0.0, r_sc.real_hit, room);
}

/* 入力の関数を呼ぶ（None なら 0。整数の並びなら t-1 番目） */
static int input_prepare(Input *in, PyObject *fn) {
    in->fn = fn; in->kind = 0; in->konst = 0; in->n = 0; in->seq = NULL;
    if (fn == NULL || fn == Py_None) return 0;
    if (PyLong_Check(fn)) {
        long x = PyLong_AsLong(fn);
        if (x == -1 && PyErr_Occurred()) return -1;
        in->kind = 3; in->konst = (int)(x & 0xFF);
        return 0;
    }
    if (PyCallable_Check(fn)) { in->kind = 1; return 0; }
    PyObject *fast = PySequence_Fast(fn, "input must be a function, a sequence or an int");
    if (!fast) return -1;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(fast);
    in->seq = PyMem_Malloc(sizeof(int) * (n > 0 ? n : 1));
    if (!in->seq) { Py_DECREF(fast); PyErr_NoMemory(); return -1; }
    for (Py_ssize_t i = 0; i < n; i++) {
        long x = PyLong_AsLong(PySequence_Fast_GET_ITEM(fast, i));
        if (x == -1 && PyErr_Occurred()) { Py_DECREF(fast); PyMem_Free(in->seq); in->seq = NULL; return -1; }
        in->seq[i] = (int)(x & 0xFF);
    }
    Py_DECREF(fast);
    in->kind = 2; in->n = (int)n;
    return 0;
}

static void input_release(Input *in) { PyMem_Free(in->seq); in->seq = NULL; in->kind = 0; }

/* 入力（t = 1..） */
static int input_at(Input *in, int t, int *out) {
    switch (in->kind) {
    case 0: *out = 0; return 0;
    case 3: *out = in->konst; return 0;
    case 2:
        if (t - 1 < 0 || t - 1 >= in->n) { PyErr_SetString(PyExc_IndexError, "input sequence too short"); return -1; }
        *out = in->seq[t - 1]; return 0;
    default: {
        PyObject *v = PyObject_CallFunction(in->fn, "i", t);
        if (!v) return -1;
        long x = PyLong_AsLong(v);
        Py_DECREF(v);
        if (x == -1 && PyErr_Occurred()) return -1;
        *out = (int)(x & 0xFF);
        return 0;
    }
    }
}

/* 垂直帰線の割り込みの働き（tss_sim の _next_frame） */
static int next_frame(int t) {
    wr32(g_mem, 0x108204, rd32(g_mem, 0x108204) + 1);
    static const unsigned base[3] = {0, 0x10FD94, 0x10FD9A};
    for (int side = 1; side <= 2; side++) {
        int cur;
        if (input_at(&r_in[side], t, &cur) < 0) return -1;
        wr8(g_mem, base[side] + 1, r_prev[side]);
        wr8(g_mem, base[side] + 2, cur);
        wr8(g_mem, base[side] + 3, cur & ~r_prev[side] & 0xFF);
        r_prev[side] = cur;
    }
    return 0;
}

/* pc の命令を実行する前の状態で止める（unicorn の emu_stop と同じ止まり方） */
static void stop_at(unsigned pc) {
    m68k_set_reg(M68K_REG_PC, pc);
    g_stop = 1;
    m68k_end_timeslice();
}

/* ILLEGAL 命令（$4AFC）の処理。1 を返すと、例外にせずに続ける（PC は命令の次を指している） */
int fs_illg(int opcode) {
    unsigned pc = (m68k_get_reg(NULL, M68K_REG_PC) - 2) & 0xFFFFFF;
    if (g_mode != MODE_IDLE && fs_hle_run(pc)) return 1;
    if (g_mode == MODE_CALL) {
        if (pc == STOP_ADDR) { stop_at(pc); return 1; }
        if (pc == WAIT_CALL) { (*g_waits)++; stop_at(pc); return 1; }
        if (pc == FRAME_WAIT) { fault(); stop_at(pc); return 1; }    /* WAIT_CALL を通らずに来ることはない */
        return 0;
    }
    if (g_mode == MODE_RUN) {
        if (pc == FRAME_WAIT) {
            /* 元の命令: $492A cmp.w $206(a6),d0 / $492E beq.b $492A。フレームの数（$108204）を進めると必ず抜けるので、
               フレームの処理をしてから $4930 へ進む（次の addq.b が条件コードをすべて書き換えるので、cmp を省いても同じ） */
            if (r_skip_rec) {
                r_skip_rec = 0;             /* 続きから: このフレームは止まる前に記録した */
            } else if (r_t > 0 || !r_first) {
                if (r_score) {
                    score_frame();
                } else {
#ifdef FS_PROFILE
                    double t0 = now_s(); int rr = record_frame(); t_rec += now_s() - t0; n_frames++;
#else
                    int rr = record_frame();
#endif
                    if (rr < 0) { r_pyerr = 1; stop_at(pc); return 1; }
                }
                r_nrec++;
                if (r_nrec >= r_frames) { stop_at(pc); return 1; }
                if (r_stop_life >= 0 && g_mem[0x10D014] < r_stop_life) { stop_at(pc); return 1; }
            }
            r_first = 0;
            r_t++;
            if (next_frame(r_t) < 0) { r_pyerr = 1; stop_at(pc); return 1; }
            m68k_set_reg(M68K_REG_PC, FRAME_WAIT + 6);
            return 1;
        }
        if (pc == WAIT_CALL) {          /* 元の命令: moveq #0,d0（次の move.w d0,-(a7) までに条件コードは使われない） */
            m68k_set_reg(M68K_REG_D0, 0);
            return 1;
        }
        if (pc == STOP_ADDR) return 1;  /* 元は NOP */
    }
    return 0;
}

#ifdef FS_PROFILE
void fs_instr_hook(unsigned int pc) {
    if (g_mode == MODE_RUN && g_hist) g_hist[(pc & 0xFFFFFF) >> 1]++;
}
#endif

/* 止まる番地に ILLEGAL 命令を置く（ROM を書き込んだ後に、run / call のたびに確かめる） */
static void patch_stops(Core *self) {
    uint8_t *m = self->mem;
    static const unsigned at[3] = {FRAME_WAIT, WAIT_CALL, STOP_ADDR};
    for (int i = 0; i < 3; i++) {
        if (m[at[i]] != (OP_ILLEGAL >> 8) || m[at[i] + 1] != (OP_ILLEGAL & 0xFF)) {
            m[at[i]] = OP_ILLEGAL >> 8; m[at[i] + 1] = OP_ILLEGAL & 0xFF;
            fs_dec_reset(self->dec);
        }
    }
}

/* ---- Core ---- */
static Core *g_cur = NULL;

/* 小さいループの早送り（fs_hle.c）の ILLEGAL 命令を、設定に合わせて置く・元に戻す（run / call / score のたびに確かめる） */
static void hle_sync(Core *self) {
    if (self->hle == self->hle_on) return;
    if (self->hle_on) fs_hle_unpatch(self->mem);
    if (self->hle) fs_hle_patch(self->mem, (unsigned)self->hle);
    self->hle_on = self->hle;
    fs_dec_reset(self->dec);
}

/* P ROM の固定の領域と作業用 RAM がすべて割り当て済みで、RAM に書けるか（fs_mem.h の速い経路の条件） */
static void fast_check(Core *self) {
    int ok = 1;
    for (unsigned a = 0; a < 0x110000u; a += 1u << PAGE_SHIFT)
        if (!self->mapped[a >> PAGE_SHIFT] || (a >= 0x100000u && self->readonly[a >> PAGE_SHIFT])) { ok = 0; break; }
    g_fs_fast = ok;
}

static void activate(Core *self) {
    if (g_cur == self) return;
    if (g_cur) m68k_get_context(g_cur->ctx);
    g_mem = self->mem; g_mapped = self->mapped; g_readonly = self->readonly; g_rom_writes = &self->rom_writes;
    memcpy(g_mapped_tab, self->mapped, NPAGES);
    fast_check(self);
    m68k_set_context(self->ctx);
    g_cur = self;
}

static int Core_init(Core *self, PyObject *args, PyObject *kw) {
    static int inited = 0;
    if (!inited) {
        m68k_init();
        m68k_set_cpu_type(M68K_CPU_TYPE_68000);
        g_ctx_size = m68k_context_size();
        inited = 1;
    }
    self->mem = PyMem_Calloc(MEM_SIZE, 1);
    self->ctx = PyMem_Calloc(g_ctx_size, 1);
    if (!self->mem || !self->ctx) { PyErr_NoMemory(); return -1; }
    memset(self->mapped, 0, sizeof(self->mapped));
    memset(self->readonly, 0, sizeof(self->readonly));
    self->rom_writes = 0;
    self->hle = self->hle_on = 0;
    self->dec = fs_dec_new();
    self->dec_on = self->dec != NULL;
    if (g_cur) m68k_get_context(g_cur->ctx);
    m68k_get_context(self->ctx);        /* 初期状態（すぐ後に set_regs で上書きされる） */
    if (g_cur) m68k_set_context(g_cur->ctx);
    return 0;
}

static void Core_dealloc(Core *self) {
    if (g_cur == self) { g_cur = NULL; g_mem = NULL; g_mapped = NULL; g_readonly = NULL; g_rom_writes = NULL; }
    PyMem_Free(self->mem); PyMem_Free(self->ctx); fs_dec_free(self->dec);
    Py_TYPE(self)->tp_free((PyObject *)self);
}

static PyObject *Core_map(Core *self, PyObject *args) {
    unsigned int addr, size;
    if (!PyArg_ParseTuple(args, "II", &addr, &size)) return NULL;
    for (unsigned a = addr; a < addr + size && a < MEM_SIZE; a += (1u << PAGE_SHIFT)) self->mapped[a >> PAGE_SHIFT] = 1;
    if (g_cur == self) { memcpy(g_mapped_tab, self->mapped, NPAGES); fast_check(self); }
    Py_RETURN_NONE;
}

/* map_readonly(addr, size): ゲームの書き込みを無視する領域にする（mem_write からは書ける） */
static PyObject *Core_map_readonly(Core *self, PyObject *args) {
    unsigned int addr, size;
    if (!PyArg_ParseTuple(args, "II", &addr, &size)) return NULL;
    for (unsigned a = addr; a < addr + size && a < MEM_SIZE; a += (1u << PAGE_SHIFT)) self->readonly[a >> PAGE_SHIFT] = 1;
    if (g_cur == self) fast_check(self);
    Py_RETURN_NONE;
}

static PyObject *Core_mem_write(Core *self, PyObject *args) {
    unsigned int addr; Py_buffer b;
    if (!PyArg_ParseTuple(args, "Iy*", &addr, &b)) return NULL;
    if (addr + (unsigned)b.len > MEM_SIZE) { PyBuffer_Release(&b); PyErr_SetString(PyExc_ValueError, "out of range"); return NULL; }
    if (addr < 0x100000u) {               /* P ROM が変わる: 早送りの印は次に確かめ直し、解読済みの表は作り直す */
        if (self->hle_on) { fs_hle_unpatch(self->mem); self->hle_on = 0; }
        fs_dec_reset(self->dec);
    }
    memcpy(self->mem + addr, b.buf, b.len);
    PyBuffer_Release(&b);
    Py_RETURN_NONE;
}

static PyObject *Core_mem_read(Core *self, PyObject *args) {
    unsigned int addr, n;
    if (!PyArg_ParseTuple(args, "II", &addr, &n)) return NULL;
    if (addr + n > MEM_SIZE) { PyErr_SetString(PyExc_ValueError, "out of range"); return NULL; }
    return PyByteArray_FromStringAndSize((const char *)self->mem + addr, n);
}

/* prepare(): 止まる番地と早送りの印を置き、命令を解読済みの表（fs_dec.c）を今作る（しなければ、最初の先読みのときに行う） */
static PyObject *Core_prepare(Core *self, PyObject *noargs) {
    patch_stops(self);
    hle_sync(self);
    if (self->dec_on) fs_dec_build(self->dec, self->mem);
    Py_RETURN_NONE;
}

static const m68k_register_t REGS18[18] = {
    M68K_REG_D0, M68K_REG_D1, M68K_REG_D2, M68K_REG_D3, M68K_REG_D4, M68K_REG_D5, M68K_REG_D6, M68K_REG_D7,
    M68K_REG_A0, M68K_REG_A1, M68K_REG_A2, M68K_REG_A3, M68K_REG_A4, M68K_REG_A5, M68K_REG_A6,
    M68K_REG_A7, M68K_REG_SR, M68K_REG_PC};

/* get_regs() -> (d0..d7, a0..a6, sp, sr, pc) */
static PyObject *Core_get_regs(Core *self, PyObject *noargs) {
    activate(self);
    PyObject *t = PyTuple_New(18);
    for (int i = 0; i < 18; i++) PyTuple_SET_ITEM(t, i, PyLong_FromUnsignedLong(m68k_get_reg(NULL, REGS18[i])));
    return t;
}

/* set_reg(index, value)。index は get_regs の並び（0..17） */
static PyObject *Core_set_reg(Core *self, PyObject *args) {
    int i; unsigned long v;
    if (!PyArg_ParseTuple(args, "ik", &i, &v)) return NULL;
    if (i < 0 || i >= 18) { PyErr_SetString(PyExc_IndexError, "reg"); return NULL; }
    activate(self);
    m68k_set_reg(REGS18[i], (unsigned)v);
    m68k_get_context(self->ctx);
    Py_RETURN_NONE;
}

/* get_regs の並び（d0..d7, a0..a6, sp, sr, pc）の値を CPU に入れる（run の始め） */
static void set_regs18(const unsigned *v) {
    m68k_set_reg(M68K_REG_SR, v[16] | 0x2000);
    m68k_set_reg(M68K_REG_A7, v[15]);
    for (int i = 0; i < 15; i++) m68k_set_reg(REGS18[i], v[i]);
    m68k_set_reg(M68K_REG_PC, v[17]);
}

/* 18 個のレジスタの値の並びを読む */
static int parse_regs(PyObject *regs, unsigned v[18]) {
    PyObject *fast = PySequence_Fast(regs, "regs must be a sequence");
    if (!fast) return -1;
    if (PySequence_Fast_GET_SIZE(fast) != 18) { Py_DECREF(fast); PyErr_SetString(PyExc_ValueError, "regs must have 18 values"); return -1; }
    for (int i = 0; i < 18; i++) v[i] = (unsigned)(PyLong_AsUnsignedLongLongMask(PySequence_Fast_GET_ITEM(fast, i)) & 0xFFFFFFFFu);
    Py_DECREF(fast);
    return PyErr_Occurred() ? -1 : 0;
}

/* 止まるまで（または max_insn 命令の目安のクロック数を使い切るまで）実行する */
static int exec_until_stop_cyc(long long left);
static int exec_until_stop(long long max_insn) { return exec_until_stop_cyc(max_insn * CYC_PER_INSN); }
/* クロック数 left まで実行する（止まる場所に来たら止まる）。使ったクロック数は g_cycles */
static int exec_until_stop_cyc(long long left) {
    g_stop = 0; g_fault = 0; g_cycles = 0;
    while (left > 0) {
        int chunk = left > (1 << 28) ? (1 << 28) : (int)left;
        int used = g_cur->dec_on && g_fs_fast ? fs_dec_execute(g_cur->dec, chunk) : m68k_execute(chunk);
        g_cycles += used; left -= used;
        if (g_stop) break;
        if (used <= 0) break;              /* STOP 命令などで止まっている */
    }
    return g_fault;
}

static int parse_kinds(PyObject *kinds) {
    memset(r_kinds, 0, sizeof(r_kinds));
    r_kinds_all = (kinds == NULL || kinds == Py_None);
    if (r_kinds_all) return 0;
    PyObject *it = PyObject_GetIter(kinds);
    if (!it) return -1;
    PyObject *x;
    while ((x = PyIter_Next(it))) {
        long k = PyLong_AsLong(x);
        Py_DECREF(x);
        if (k >= 0 && k < 256) r_kinds[k] = 1;
    }
    Py_DECREF(it);
    return PyErr_Occurred() ? -1 : 0;
}

/*
 * run(regs18, frames, kinds, p2_input, p1_input, prev1, prev2, max_insn, record_boxes[, stop_life])
 *   -> (out, ppos, boxes or None, fault)
 *   RAM は先に mem_write で入れておく。tss_sim.GameSim.predict_run と同じ。
 *   p2_input / p1_input: 関数（t -> 入力）、整数の並び（t = 1.. の順）、整数（ずっと同じ値）、None（0）。
 *   stop_life: 0 以上なら、2P の体力（$10D014）がこの値より減ったフレームを記録したところで止める
 *              （out はそのフレームまで。被弾した先の計算を省く）。
 */
static PyObject *Core_run(Core *self, PyObject *args) {
    PyObject *regs, *kinds, *p2, *p1;
    int frames, prev1, prev2, rec, stop_life = -1;
    long long max_insn;
    if (!PyArg_ParseTuple(args, "OiOOOiiLp|i", &regs, &frames, &kinds, &p2, &p1, &prev1, &prev2, &max_insn, &rec, &stop_life)) return NULL;
    unsigned v[18];
    if (parse_regs(regs, v) < 0) return NULL;
    if (parse_kinds(kinds) < 0) return NULL;
    if (input_prepare(&r_in[1], p1) < 0) return NULL;
    if (input_prepare(&r_in[2], p2) < 0) { input_release(&r_in[1]); return NULL; }

    activate(self);
    patch_stops(self);
    hle_sync(self);
    set_regs18(v);

    r_out = PyList_New(0); r_ppos = PyList_New(0); r_boxes = rec ? PyList_New(0) : NULL;
    r_t = 0; r_first = (v[17] == FRAME_WAIT || v[17] == FRAME_WAIT + 4); r_frames = frames;
    r_record_boxes = rec; r_prev[1] = prev1 & 0xFF; r_prev[2] = prev2 & 0xFF; r_pyerr = 0; r_stop_life = stop_life;
    r_nrec = 0; r_skip_rec = 0; r_score = 0;
    g_mode = MODE_RUN; g_waits = &self->waits;
#ifdef FS_PROFILE
    double t0 = now_s();
#endif
    int f = exec_until_stop(max_insn);
#ifdef FS_PROFILE
    t_run += now_s() - t0; n_runs++;
#endif
    g_mode = MODE_IDLE;
    input_release(&r_in[1]); input_release(&r_in[2]);
    m68k_get_context(self->ctx);
    if (f) self->faults++;
    if (r_pyerr) {
        Py_DECREF(r_out); Py_DECREF(r_ppos); Py_XDECREF(r_boxes);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_RuntimeError, "callback failed");
        return NULL;
    }
    PyObject *res = Py_BuildValue("(NNNi)", r_out, r_ppos, r_boxes ? r_boxes : (Py_INCREF(Py_None), Py_None), f);
    r_out = r_ppos = r_boxes = NULL;
    return res;
}

/* ---- 候補をまとめて評価する（2026-12-08） ---- */
#ifdef _WIN32
#include <windows.h>
static double fs_now(void) {
    LARGE_INTEGER f, c; QueryPerformanceFrequency(&f); QueryPerformanceCounter(&c);
    return (double)c.QuadPart / (double)f.QuadPart;
}
#else
#include <time.h>
static double fs_now(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return ts.tv_sec + ts.tv_nsec * 1e-9; }
#endif

#define RAM_BASE_ADDR 0x100000u
#define RAM_BYTES     0x10000u

/* 先読み 1 回分（または続き）を、評価しながら実行する。frames: このうちに評価するフレームの数 */
static int score_exec(int frames, long long max_insn_per_frame) {
    r_frames = frames; r_nrec = 0; r_pyerr = 0; r_score = 1;
    g_mode = MODE_RUN;
    int f = exec_until_stop(max_insn_per_frame * (frames > 1 ? frames : 1));
    g_mode = MODE_IDLE;
    r_score = 0;
    return f;
}

/*
 * score(regs18, n, kinds, plans, p1_input, prev1, prev2, max_insn_per_frame, stop_life, params, share, budget)
 *   -> [score_candidate と同じ形の結果 または None, ...]（plans と同じ順）
 *   RAM は先に mem_write で入れておく（各候補はその RAM から始める。終わった後の RAM は最後に評価した候補のもの）。
 *   plans: 2P の入力の並び（t = 1.. の順。長さ n）の並び。p1_input: 整数（ずっと同じ値）か None。
 *   params: (margin, safe_gap, me_box(4), obj_box(4), hit_states, st_hit, field(xlo, xhi, ylo, yhi), wasted_dist)
 *   share: 0 より大きければ、最初の share フレームの入力が同じ候補は、そこまでを 1 回だけ進め、その状態から続ける
 *          （結果は 1 つずつ先読みした場合と同じ）。
 *          -1 なら、最初の候補を先に評価し、残りを入力の並びの辞書順に並べ、隣どうしのいちばん長い共通の始まりごとに
 *          そこまで進めた状態を取っておいて続ける（2026-12-09。結果は同じ。命令数の上限は候補ごとに先読みの始めから数える）。
 *   budget: 0 より大きければ、評価を始めてからこの秒数を過ぎたら、残りの候補を評価しない（結果は None）。
 *           最初の候補は必ず評価する。候補は plans の順に評価する（同じ始まりの候補はまとめて続けて評価する）。
 */
/* score_exec と同じだが、命令数の上限をクロック数 cyc で与える（share = -1 で、1 回の先読みを区切って進めるとき、
   区切りごとではなく、先読み全体の上限の残りを渡すため。区切らない場合と同じところで上限に達する） */
static int score_exec_cyc(int frames, long long cyc) {
    r_frames = frames; r_nrec = 0; r_pyerr = 0; r_score = 1;
    g_mode = MODE_RUN;
    int f = exec_until_stop_cyc(cyc);
    g_mode = MODE_IDLE;
    r_score = 0;
    return f;
}

/* score の share = -1（共通の始まりを自動で使う）のための、候補の並べ替え（入力の並びの辞書順） */
static const int *g_sort_seqs; static int g_sort_n;
static int cmp_seq(const void *a, const void *b) {
    int i = *(const int *)a, j = *(const int *)b;
    int c = memcmp(g_sort_seqs + (size_t)i * g_sort_n, g_sort_seqs + (size_t)j * g_sort_n, sizeof(int) * (size_t)g_sort_n);
    return c ? c : (i < j ? -1 : (i > j));
}
static int seq_lcp(const int *a, const int *b, int n) { int k = 0; while (k < n && a[k] == b[k]) k++; return k; }

static PyObject *Core_score(Core *self, PyObject *args) {
    PyObject *regs, *kinds, *plans, *p1, *params;
    int n, prev1, prev2, stop_life, share;
    long long mipf;
    double budget;
    if (!PyArg_ParseTuple(args, "OiOOOiiLiOid", &regs, &n, &kinds, &plans, &p1, &prev1, &prev2, &mipf, &stop_life,
                          &params, &share, &budget)) return NULL;
    unsigned v[18];
    if (parse_regs(regs, v) < 0) return NULL;
    if (parse_kinds(kinds) < 0) return NULL;
    PyObject *mbox, *obox, *hits, *field;
    memset(&r_sp, 0, sizeof(r_sp));
    if (!PyArg_ParseTuple(params, "iiOOOpOi", &r_sp.margin, &r_sp.safe_gap, &mbox, &obox, &hits, &r_sp.st_hit, &field,
                          &r_sp.wasted_dist)) return NULL;
    if (!PyArg_ParseTuple(mbox, "iiii", &r_sp.me_box[0], &r_sp.me_box[1], &r_sp.me_box[2], &r_sp.me_box[3]) ||
        !PyArg_ParseTuple(obox, "iiii", &r_sp.obj_box[0], &r_sp.obj_box[1], &r_sp.obj_box[2], &r_sp.obj_box[3]) ||
        !PyArg_ParseTuple(field, "iiii", &r_sp.field[0], &r_sp.field[1], &r_sp.field[2], &r_sp.field[3])) return NULL;
    PyObject *hf = PySequence_Fast(hits, "hit_states must be a sequence");
    if (!hf) return NULL;
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(hf) && r_sp.nhit < 16; i++)
        r_sp.hit[r_sp.nhit++] = (int)PyLong_AsLong(PySequence_Fast_GET_ITEM(hf, i));
    Py_DECREF(hf);
    if (PyErr_Occurred()) return NULL;
    r_sp.n = n;
    r_sp.bombs0 = self->mem[0x10D021]; r_sp.life0 = self->mem[0x10D014];
    if (n < 1) { PyErr_SetString(PyExc_ValueError, "n must be 1 or more"); return NULL; }
    if (share >= n) share = 0;
    int autoshare = share < 0;
    if (autoshare) share = 0;

    PyObject *pf = PySequence_Fast(plans, "plans must be a sequence");
    if (!pf) return NULL;
    Py_ssize_t np = PySequence_Fast_GET_SIZE(pf);
    int *seqs = PyMem_Malloc(sizeof(int) * (size_t)n * (size_t)(np > 0 ? np : 1));
    char *done = PyMem_Calloc(np > 0 ? np : 1, 1);
    uint8_t *ram0 = PyMem_Malloc(RAM_BYTES), *ramk = PyMem_Malloc(RAM_BYTES);
    unsigned char *ctxk = PyMem_Malloc(g_ctx_size);
    PyObject *res = PyList_New(np);
    if (!seqs || !done || !ram0 || !ramk || !ctxk || !res) { PyErr_NoMemory(); goto fail; }
    for (Py_ssize_t i = 0; i < np; i++) {
        PyObject *s = PySequence_Fast(PySequence_Fast_GET_ITEM(pf, i), "each plan must be a sequence");
        if (!s) goto fail;
        if (PySequence_Fast_GET_SIZE(s) < n) { Py_DECREF(s); PyErr_SetString(PyExc_ValueError, "plan shorter than n"); goto fail; }
        for (int t = 0; t < n; t++) seqs[i * n + t] = (int)(PyLong_AsLong(PySequence_Fast_GET_ITEM(s, t)) & 0xFF);
        Py_DECREF(s);
        if (PyErr_Occurred()) goto fail;
        Py_INCREF(Py_None); PyList_SET_ITEM(res, i, Py_None);
    }
    if (input_prepare(&r_in[1], p1) < 0) goto fail;
    if (r_in[1].kind == 1) { input_release(&r_in[1]); PyErr_SetString(PyExc_TypeError, "p1_input must be an int or None"); goto fail; }

    activate(self);
    patch_stops(self);
    hle_sync(self);
    memcpy(ram0, self->mem + RAM_BASE_ADDR, RAM_BYTES);
    g_waits = &self->waits;
    double t_start = fs_now();
    int evaluated = 0;
    if (autoshare && np > 0) {
        /* 共通の始まりを自動で使う（2026-12-09）: 最初の候補を先に評価し、残りは入力の並びの辞書順に評価する。
           並びが同じ始まりを持つ候補は、分かれる手前までの状態（RAM・CPU・評価の途中の値）を取っておいて、そこから続ける。
           結果は 1 つずつ先読みした場合と同じ */
        int *ord = PyMem_Malloc(sizeof(int) * (size_t)np), *lcp = PyMem_Malloc(sizeof(int) * (size_t)np);
        int *need = PyMem_Malloc(sizeof(int) * (size_t)(n + 1));
        int cap = n + 1;
        uint8_t *sram = PyMem_Malloc((size_t)RAM_BYTES * (size_t)cap);
        unsigned char *sctx = PyMem_Malloc((size_t)g_ctx_size * (size_t)cap);
        Score *ssc = PyMem_Malloc(sizeof(Score) * (size_t)cap);
        int *sdep = PyMem_Malloc(sizeof(int) * (size_t)cap * 5);
        long long *st_cyc = PyMem_Malloc(sizeof(long long) * (size_t)cap);
        const long long cyc_all = mipf * (long long)n * CYC_PER_INSN;   /* 1 つの先読み全体の上限（区切らない場合と同じ） */
        if (!ord || !lcp || !need || !sram || !sctx || !ssc || !sdep || !st_cyc) {
            PyMem_Free(ord); PyMem_Free(lcp); PyMem_Free(need); PyMem_Free(sram); PyMem_Free(sctx); PyMem_Free(ssc); PyMem_Free(sdep);
            PyMem_Free(st_cyc);
            PyErr_NoMemory(); goto fail_run;
        }
        int *st_t = sdep + cap, *st_p1 = sdep + 2 * cap, *st_p2 = sdep + 3 * cap, *st_end = sdep + 4 * cap;
        for (Py_ssize_t i = 0; i < np; i++) ord[i] = (int)i;
        g_sort_seqs = seqs; g_sort_n = n;
        if (np > 2) qsort(ord + 1, (size_t)(np - 1), sizeof(int), cmp_seq);
        lcp[0] = 0;
        for (Py_ssize_t q = 1; q < np; q++) lcp[q] = seq_lcp(seqs + (size_t)ord[q - 1] * n, seqs + (size_t)ord[q] * n, n);
        int sp = 0;                       /* 取っておいた状態の数（深さの浅い順） */
        int err = 0;
        for (Py_ssize_t q = 0; q < np; q++) {
            if (evaluated > 0 && budget > 0 && fs_now() - t_start > budget) break;
            int c = ord[q];
            if (q > 0) while (sp > 0 && sdep[sp - 1] > lcp[q]) sp--;
            r_in[2].kind = 2; r_in[2].n = n; r_in[2].seq = seqs + (size_t)c * n; r_in[2].fn = NULL;
            r_stop_life = stop_life;
            int a = 0, ended = 0;
            long long used = 0;               /* この候補の先読みで使ったクロック数 */
            if (sp == 0) {
                memcpy(self->mem + RAM_BASE_ADDR, ram0, RAM_BYTES);
                set_regs18(v);
                r_t = 0; r_first = (v[17] == FRAME_WAIT || v[17] == FRAME_WAIT + 4); r_skip_rec = 0;
                r_prev[1] = prev1 & 0xFF; r_prev[2] = prev2 & 0xFF;
                score_reset();
            } else {
                int k = sp - 1;
                a = sdep[k]; ended = st_end[k]; used = st_cyc[k];
                r_sc = ssc[k];
                if (!ended) {
                    memcpy(self->mem + RAM_BASE_ADDR, sram + (size_t)k * RAM_BYTES, RAM_BYTES);
                    m68k_set_context(sctx + (size_t)k * g_ctx_size);
                    r_t = st_t[k]; r_prev[1] = st_p1[k]; r_prev[2] = st_p2[k]; r_first = 0; r_skip_rec = 1;
                }
            }
            if (!ended) {
                /* この候補の後に、ここより深いところで分かれる候補がある深さ（浅い順） */
                int nn = 0, m = n;
                for (Py_ssize_t j = q + 1; j < np; j++) {
                    if (lcp[j] < m) m = lcp[j];
                    if (m <= a) break;
                    if (m < n && (nn == 0 || need[nn - 1] != m)) need[nn++] = m;
                }
                for (int x = 0; x < nn / 2; x++) { int tmp = need[x]; need[x] = need[nn - 1 - x]; need[nn - 1 - x] = tmp; }
                for (int x = 0; x <= nn && !ended; x++) {
                    int d = x < nn ? need[x] : n;
                    if (d <= a) continue;
                    int f = score_exec_cyc(d - a, cyc_all - used);
                    used += g_cycles;
                    if (f) self->faults++;
                    ended = f || r_nrec < d - a || used >= cyc_all || (stop_life >= 0 && self->mem[0x10D014] < stop_life);
                    if (x < nn && sp < cap) {
                        int k = sp++;
                        sdep[k] = d; st_end[k] = ended; ssc[k] = r_sc; st_cyc[k] = used;
                        if (!ended) {
                            memcpy(sram + (size_t)k * RAM_BYTES, self->mem + RAM_BASE_ADDR, RAM_BYTES);
                            m68k_get_context(sctx + (size_t)k * g_ctx_size);
                            st_t[k] = r_t; st_p1[k] = r_prev[1]; st_p2[k] = r_prev[2];
                        }
                    }
                    a = d;
                    r_first = 0; r_skip_rec = 1;           /* 続きから */
                }
            }
            PyObject *r = score_result();
            if (!r) { err = 1; break; }
            PyList_SetItem(res, c, r);
            done[c] = 1; evaluated++;
        }
        PyMem_Free(ord); PyMem_Free(lcp); PyMem_Free(need); PyMem_Free(sram); PyMem_Free(sctx); PyMem_Free(ssc); PyMem_Free(sdep);
        PyMem_Free(st_cyc);
        if (err) goto fail_run;
        np = 0;                           /* 下のふつうの評価はしない */
    }
    for (Py_ssize_t i = 0; i < np; i++) {
        if (done[i]) continue;
        if (evaluated > 0 && budget > 0 && fs_now() - t_start > budget) break;
        /* 同じ始まり（最初の share フレームの入力が同じ）の、まだ評価していない候補 */
        int group = 1;
        if (share > 0)
            for (Py_ssize_t j = i + 1; j < np; j++)
                if (!done[j] && !memcmp(seqs + j * n, seqs + i * n, sizeof(int) * share)) group++;
        memcpy(self->mem + RAM_BASE_ADDR, ram0, RAM_BYTES);
        set_regs18(v);
        r_t = 0; r_first = (v[17] == FRAME_WAIT || v[17] == FRAME_WAIT + 4); r_skip_rec = 0;
        r_prev[1] = prev1 & 0xFF; r_prev[2] = prev2 & 0xFF; r_stop_life = stop_life;
        r_in[2].kind = 2; r_in[2].n = n; r_in[2].seq = seqs + i * n; r_in[2].fn = NULL;
        score_reset();
        if (group == 1) {
            int f = score_exec(n, mipf);
            if (f) self->faults++;
            PyObject *r = score_result();
            if (!r) goto fail_run;
            PyList_SetItem(res, i, r);
            done[i] = 1; evaluated++;
            continue;
        }
        /* 始まりを 1 回だけ進める */
        int f = score_exec(share, mipf);
        if (f) self->faults++;
        int ended = f || r_nrec < share || (stop_life >= 0 && self->mem[0x10D014] < stop_life);
        Score sck = r_sc;
        int tk = r_t, pk1 = r_prev[1], pk2 = r_prev[2];
        if (!ended) { memcpy(ramk, self->mem + RAM_BASE_ADDR, RAM_BYTES); m68k_get_context(ctxk); }
        int first_member = 1;
        for (Py_ssize_t j = i; j < np; j++) {
            if (done[j] || memcmp(seqs + j * n, seqs + i * n, sizeof(int) * share)) continue;
            if (!first_member && budget > 0 && fs_now() - t_start > budget) break;
            first_member = 0;
            if (!ended) {
                /* 始まりの後の状態から続ける */
                memcpy(self->mem + RAM_BASE_ADDR, ramk, RAM_BYTES);
                m68k_set_context(ctxk);
                r_sc = sck; r_t = tk; r_prev[1] = pk1; r_prev[2] = pk2; r_first = 0; r_skip_rec = 1;
                r_stop_life = stop_life;
                r_in[2].seq = seqs + j * n;
                int f2 = score_exec(n - share, mipf);
                if (f2) self->faults++;
            } else {
                r_sc = sck;                 /* 始まりの中で終わった（被弾・異常）: どの候補も同じ結果 */
            }
            PyObject *r = score_result();
            if (!r) goto fail_run;
            PyList_SetItem(res, j, r);
            done[j] = 1; evaluated++;
        }
    }
    r_in[2].kind = 0; r_in[2].seq = NULL;
    input_release(&r_in[1]);
    m68k_get_context(self->ctx);
    Py_DECREF(pf); PyMem_Free(seqs); PyMem_Free(done); PyMem_Free(ram0); PyMem_Free(ramk); PyMem_Free(ctxk);
    return res;
fail_run:
    r_in[2].kind = 0; r_in[2].seq = NULL;
    input_release(&r_in[1]);
    m68k_get_context(self->ctx);
fail:
    Py_DECREF(pf); PyMem_Free(seqs); PyMem_Free(done); PyMem_Free(ram0); PyMem_Free(ramk); PyMem_Free(ctxk);
    Py_XDECREF(res);
    return NULL;
}

/* call(addr, a5, max_insn) -> fault。番地 addr の処理を呼ぶ（tss_sim の _call_addr） */
static PyObject *Core_call(Core *self, PyObject *args) {
    unsigned int addr, a5; long long max_insn;
    if (!PyArg_ParseTuple(args, "IIL", &addr, &a5, &max_insn)) return NULL;
    activate(self);
    patch_stops(self);
    hle_sync(self);
    unsigned sp = STOP_ADDR + 0xFF00;
    wr32(self->mem, sp, STOP_ADDR);
    m68k_set_reg(M68K_REG_SR, 0x2700);
    m68k_set_reg(M68K_REG_A7, sp);
    m68k_set_reg(M68K_REG_A6, 0x108000);
    m68k_set_reg(M68K_REG_A5, a5);
    m68k_set_reg(M68K_REG_PC, addr);
    g_mode = MODE_CALL; g_waits = &self->waits;
    int f = exec_until_stop(max_insn);
    g_mode = MODE_IDLE;
    m68k_get_context(self->ctx);
    if (f) self->faults++;
    return PyLong_FromLong(f);
}

static PyObject *Core_hitbox(Core *self, PyObject *args) {
    unsigned int obj;
    if (!PyArg_ParseTuple(args, "I", &obj)) return NULL;
    return hitbox_obj(self->mem, self->mapped, obj);
}

static PyObject *Core_field_objects(Core *self, PyObject *args) {
    PyObject *kinds = Py_None;
    if (!PyArg_ParseTuple(args, "|O", &kinds)) return NULL;
    if (parse_kinds(kinds) < 0) return NULL;
    return field_list(self->mem, r_kinds, r_kinds_all);
}

/*
 * 手順の操作が毎フレーム選ぶ、よける向き（2026-12-09）。Python の計算と同じ結果を返す（先読みの途中で Python の
 * 計算を何千回も呼ぶと遅いため）。
 * avoid_pick(mode, px, py, gx, gy, want, speed, look, avoid_r, avoid_att, field(x0, x1, y0, y1), zako_kinds, kinds)
 *   mode 0: tss_perfect.PlanController._move_bits の avoid の部分。gx / gy は None なら -1。want: 行きたい向き。
 *           編隊ザコ（zako_kinds）だけを見る。近くにいなければ、または want で avoid_r より近づかなければ want。
 *   mode 1: tss_perfect_play.EvadeController.__call__。gx / gy は目標（None なら今の位置）。kinds の物体を見る
 *           （死神 kind 5 は動かないとみなす。半径は編隊ザコなら avoid_r、そのほかは avoid_att）。want は使わない。
 *   物体はフィールドの 30 枠（$103400 から $100 ごと）。+$28 が 0 でなく、+$7B（種類）が対象のもの。
 */
#define AV_OBJ 0x103400u
static const int av_order[9] = {0, 1, 2, 4, 8, 5, 9, 6, 10};
static inline long long av_clamp(long long v, long long lo, long long hi) { return v < lo ? lo : (v > hi ? hi : v); }
static inline long long av_abs(long long v) { return v < 0 ? -v : v; }
static inline long long av_max(long long a, long long b) { return a > b ? a : b; }
static int av_kinds(PyObject *seq, unsigned char *mask) {
    memset(mask, 0, 256);
    PyObject *f = PySequence_Fast(seq, "kinds must be a sequence");
    if (!f) return -1;
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(f); i++) {
        long k = PyLong_AsLong(PySequence_Fast_GET_ITEM(f, i));
        if (k == -1 && PyErr_Occurred()) { Py_DECREF(f); return -1; }
        if (k >= 0 && k < 256) mask[k] = 1;
    }
    Py_DECREF(f);
    return 0;
}

static PyObject *Core_avoid_pick(Core *self, PyObject *args) {
    int mode, look;
    long long px, py, gx, gy, want, speed, avoid_r, avoid_att, x0, x1, y0, y1;
    PyObject *zk, *ok;
    if (!PyArg_ParseTuple(args, "iLLLLLLiLL(LLLL)OO", &mode, &px, &py, &gx, &gy, &want, &speed, &look,
                          &avoid_r, &avoid_att, &x0, &x1, &y0, &y1, &zk, &ok)) return NULL;
    unsigned char zmask[256], omask[256];
    if (av_kinds(zk, zmask) < 0 || av_kinds(ok, omask) < 0) return NULL;
    const uint8_t *m = self->mem;
    long long ox[30], oy[30], ovx[30], ovy[30], orad[30];
    int n = 0;
    for (int i = 0; i < 30; i++) {
        unsigned o = AV_OBJ + (unsigned)i * 0x100u;
        unsigned k = rd8(m, o + 0x7B);
        if (!rd8(m, o + 0x28)) continue;
        if (mode == 0 ? !zmask[k] : !omask[k]) continue;
        long long y = rd16(m, o), x = rd16(m, o + 2);
        long long vx = (int16_t)rd16(m, o + 0x68), vy = (int16_t)rd16(m, o + 0x6A);
        if (mode == 1 && k == 5) vx = vy = 0;
        if (mode == 0) {
            long long reach = avoid_r + (speed + 0x300) * look;
            if (!(av_abs(x - px) < reach + av_abs(vx) * look && av_abs(y - py) < reach + av_abs(vy) * look)) continue;
        }
        ox[n] = x; oy[n] = y; ovx[n] = vx; ovy[n] = vy; orad[n] = zmask[k] ? avoid_r : avoid_att; n++;
    }
    if (mode == 0) {
        if (n == 0) return PyLong_FromLongLong(want);
        long long bd = 0; int best = -1, bcls = 0;
        for (int j = -1; j < 9; j++) {
            int b = j < 0 ? (int)want : av_order[j];
            long long vx = ((b & 8) ? speed : 0) - ((b & 4) ? speed : 0);
            long long vy = ((b & 1) ? speed : 0) - ((b & 2) ? speed : 0);
            long long dmin = 1LL << 30, mx = px, my = py;
            for (int kk = 1; kk <= look; kk++) {
                mx = av_clamp(px + vx * kk, x0, x1); my = av_clamp(py + vy * kk, y0, y1);
                for (int i = 0; i < n; i++) {
                    long long d = av_max(av_abs(ox[i] + ovx[i] * kk - mx), av_abs(oy[i] + ovy[i] * kk - my));
                    if (d < dmin) dmin = d;
                }
            }
            if (j < 0) { if (dmin >= avoid_r) return PyLong_FromLongLong(want); continue; }
            long long gd = av_max(av_abs((gx >= 0 ? gx : mx) - mx), av_abs((gy >= 0 ? gy : my) - my));
            int cls = dmin >= avoid_r ? 0 : 1;
            long long v = cls == 0 ? gd : -dmin;
            if (best < 0 || cls < bcls || (cls == bcls && v < bd)) { best = b; bcls = cls; bd = v; }
        }
        return PyLong_FromLong(best);
    }
    /* mode 1 */
    if (gx < 0) gx = px;
    if (gy < 0) gy = py;
    int best = -1, bcls = 0; long long b1 = 0, b2 = 0;
    for (int j = 0; j < 9; j++) {
        int b = av_order[j];
        long long vx = ((b & 8) ? speed : 0) - ((b & 4) ? speed : 0);
        long long vy = ((b & 1) ? speed : 0) - ((b & 2) ? speed : 0);
        long long margin = 1LL << 30;
        for (int kk = 1; kk <= look; kk++) {
            long long mx = av_clamp(px + vx * kk, x0, x1), my = av_clamp(py + vy * kk, y0, y1);
            for (int i = 0; i < n; i++) {
                long long d = av_max(av_abs(ox[i] + ovx[i] * kk - mx), av_abs(oy[i] + ovy[i] * kk - my)) - orad[i];
                if (d < margin) margin = d;
            }
        }
        long long mx = av_clamp(px + vx * look, x0, x1), my = av_clamp(py + vy * look, y0, y1);
        long long gd = av_max(av_abs(gx - mx), av_abs(gy - my));
        int cls; long long k1, k2;
        if (margin >= 0) { cls = 0; k1 = gd; k2 = -margin; } else { cls = 1; k1 = -margin; k2 = gd; }
        if (best < 0 || cls < bcls || (cls == bcls && (k1 < b1 || (k1 == b1 && k2 < b2)))) {
            best = b; bcls = cls; b1 = k1; b2 = k2;
        }
    }
    return PyLong_FromLong(best);
}

static PyObject *Core_coin(Core *self, PyObject *noargs) { return coin_obj(self->mem); }

static PyObject *Core_get_insn(Core *self, void *c) { return PyLong_FromLongLong(g_cycles / CYC_PER_INSN); }
static PyObject *Core_get_cycles(Core *self, void *c) { return PyLong_FromLongLong(g_cycles); }
static PyObject *Core_get_rom_writes(Core *self, void *c) { return PyLong_FromLongLong(self->rom_writes); }
static PyObject *Core_get_faults(Core *self, void *c) { return PyLong_FromLong(c ? self->waits : self->faults); }
static int Core_set_faults(Core *self, PyObject *v, void *c) {
    long x = PyLong_AsLong(v);
    if (x == -1 && PyErr_Occurred()) return -1;
    if (c) self->waits = x; else self->faults = x;
    return 0;
}

static PyMethodDef Core_methods[] = {
    {"map", (PyCFunction)Core_map, METH_VARARGS, "map(addr, size)"},
    {"map_readonly", (PyCFunction)Core_map_readonly, METH_VARARGS, "map_readonly(addr, size)"},
    {"mem_write", (PyCFunction)Core_mem_write, METH_VARARGS, "mem_write(addr, data)"},
    {"mem_read", (PyCFunction)Core_mem_read, METH_VARARGS, "mem_read(addr, n) -> bytearray"},
    {"prepare", (PyCFunction)Core_prepare, METH_NOARGS, "prepare(): build the table of pre-decoded instructions now"},
    {"get_regs", (PyCFunction)Core_get_regs, METH_NOARGS, "(d0..d7, a0..a6, sp, sr, pc)"},
    {"set_reg", (PyCFunction)Core_set_reg, METH_VARARGS, "set_reg(index, value)"},
    {"run", (PyCFunction)Core_run, METH_VARARGS, "predict_run の本体"},
    {"call", (PyCFunction)Core_call, METH_VARARGS, "call(addr, a5, max_insn) -> fault"},
    {"score", (PyCFunction)Core_score, METH_VARARGS, "候補をまとめて評価する（score_candidate と同じ結果）"},
    {"hitbox", (PyCFunction)Core_hitbox, METH_VARARGS, "hitbox(obj)"},
    {"field_objects", (PyCFunction)Core_field_objects, METH_VARARGS, "field_objects(kinds=None)"},
    {"coin", (PyCFunction)Core_coin, METH_NOARGS, "coin()"},
    {"avoid_pick", (PyCFunction)Core_avoid_pick, METH_VARARGS, "手順の操作のよける向き（PlanController / EvadeController と同じ計算）"},
    {NULL}
};

static PyObject *Core_get_hle(Core *self, void *c) { return PyLong_FromLong(self->hle); }
static int Core_set_hle(Core *self, PyObject *v, void *c) {
    if (!v || PyBool_Check(v)) { self->hle = v == Py_True ? 0xFFFF : 0; return 0; }
    long x = PyLong_AsLong(v);
    if (x == -1 && PyErr_Occurred()) return -1;
    self->hle = (int)(x & 0xFFFF);
    return 0;
}

/* dec: 命令を解読済みの表にしておいて実行する（fs_dec.c）か、今までの処理（m68k_execute）で実行するか。結果は同じ */
static PyObject *Core_get_dec(Core *self, void *c) { return PyBool_FromLong(self->dec_on); }
static int Core_set_dec(Core *self, PyObject *v, void *c) {
    int x = v ? PyObject_IsTrue(v) : 0;
    if (x < 0) return -1;
    self->dec_on = x && self->dec;       /* 使えないビルドでは、いつも 0 */
    return 0;
}

static PyGetSetDef Core_getset[] = {
    {"dec", (getter)Core_get_dec, (setter)Core_set_dec, "run the CPU from the table of pre-decoded instructions (fs_dec.c)", NULL},
    {"hle", (getter)Core_get_hle, (setter)Core_set_hle, "fast-forward the small hot loops (fs_hle.c)", NULL},
    {"faults", (getter)Core_get_faults, (setter)Core_set_faults, "faults", NULL},
    {"waits", (getter)Core_get_faults, (setter)Core_set_faults, "waits", (void *)1},
    {"last_insn", (getter)Core_get_insn, NULL, "rough number of instructions of the last call (clock cycles / 12)", NULL},
    {"last_cycles", (getter)Core_get_cycles, NULL, "clock cycles of the last call", NULL},
    {"rom_writes", (getter)Core_get_rom_writes, NULL, "ignored writes to the ROM area", NULL},
    {NULL}
};

#include "fs_death.h"

static PyTypeObject CoreType = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "_tss_fastsim.Core",
    .tp_basicsize = sizeof(Core),
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_new = PyType_GenericNew,
    .tp_init = (initproc)Core_init,
    .tp_dealloc = (destructor)Core_dealloc,
    .tp_methods = Core_methods,
    .tp_getset = Core_getset,
};

#define DEATH_METHODS \
    {"death_arrival", py_death_arrival, METH_VARARGS, "tss_p2_agent.death_arrival と同じ計算"}, \
    {"death_escape", py_death_escape, METH_VARARGS, "tss_p2_agent.Agent.death_escape_cont と同じ計算"},
#ifdef FS_PROFILE
static PyObject *prof_enable(PyObject *m, PyObject *a) {
    if (!g_hist) g_hist = calloc(MEM_SIZE / 2, 4);
    if (!g_hist) return PyErr_NoMemory();
    memset(g_hist, 0, MEM_SIZE / 2 * 4);
    t_rec = t_run = 0; n_runs = n_frames = 0;
    Py_RETURN_NONE;
}
static PyObject *prof_stats(PyObject *m, PyObject *a) {
    return Py_BuildValue("{s:d,s:d,s:L,s:L}", "t_run", t_run, "t_rec", t_rec, "n_runs", n_runs, "n_frames", n_frames);
}
static PyObject *prof_hist(PyObject *m, PyObject *a) {
    if (!g_hist) Py_RETURN_NONE;
    return PyBytes_FromStringAndSize((const char *)g_hist, MEM_SIZE / 2 * 4);
}
static PyMethodDef mod_methods[] = {
    DEATH_METHODS
    {"prof_enable", prof_enable, METH_NOARGS, ""}, {"prof_stats", prof_stats, METH_NOARGS, ""},
    {"prof_hist", prof_hist, METH_NOARGS, ""}, {NULL, NULL, 0, NULL}};
#else
static PyMethodDef mod_methods[] = {DEATH_METHODS {NULL, NULL, 0, NULL}};
#endif
static struct PyModuleDef moddef = {PyModuleDef_HEAD_INIT, "_tss_fastsim", "TSS fast lookahead core (Musashi)", -1, mod_methods};

PyMODINIT_FUNC PyInit__tss_fastsim(void) {
    if (PyType_Ready(&CoreType) < 0) return NULL;
    PyObject *m = PyModule_Create(&moddef);
    if (!m) return NULL;
    Py_INCREF(&CoreType);
    if (PyModule_AddObject(m, "Core", (PyObject *)&CoreType) < 0) { Py_DECREF(&CoreType); Py_DECREF(m); return NULL; }
    return m;
}
