/*
 * tss_fastsim: 68000 のメモリの読み書き（_tss_fastsim.c の m68k_read_memory_* などと同じ働き）を、
 * Musashi の CPU の処理（m68kcpu.h を読み込む m68kops.c / m68kcpu.c）から直接使う版（2026-12-08）。
 * 割り当ての表を固定の配列に置き（ポインタを読む手間を省く）、2 / 4 バイトをまとめて読み書きする。
 * 結果は同じ（割り当ての外は fault、ROM の領域への書き込みは捨てる）。
 */
#ifndef FS_MEM_H
#define FS_MEM_H
#include <stdint.h>
#include <string.h>

#define FS_PAGE_SHIFT 12
extern uint8_t *g_mem;
extern uint8_t g_mapped_tab[1u << (24 - FS_PAGE_SHIFT)];   /* 今の Core の割り当て（_tss_fastsim.c の activate / map で写す） */
extern const uint8_t *g_readonly;
extern long long *g_rom_writes;
void fs_fault(void);
/* 1 のビットの数（mulu / muls のクロック数） */
static inline unsigned fs_popcount(unsigned x) {
    x -= x >> 1 & 0x55555555u; x = (x & 0x33333333u) + (x >> 2 & 0x33333333u);
    return ((x + (x >> 4)) & 0x0F0F0F0Fu) * 0x01010101u >> 24;
}

#if defined(_MSC_VER)
#include <stdlib.h>
#define FS_UNLIKELY(x) (x)
#define FS_INLINE __forceinline
#define FS_SLOW __declspec(noinline)
#define FS_BSWAP16(x) _byteswap_ushort(x)
#define FS_BSWAP32(x) _byteswap_ulong(x)
#else
#define FS_UNLIKELY(x) __builtin_expect(!!(x), 0)
#define FS_INLINE inline __attribute__((always_inline))
#define FS_SLOW __attribute__((noinline, unused))
#define FS_BSWAP16(x) __builtin_bswap16(x)
#define FS_BSWAP32(x) __builtin_bswap32(x)
#endif

/* 大きい方を先に置く並び（68000）の 2 / 4 バイト */
static inline unsigned fs_ld16(const uint8_t *p) { uint16_t w; memcpy(&w, p, 2); return FS_BSWAP16(w); }
static inline unsigned fs_ld32(const uint8_t *p) { uint32_t w; memcpy(&w, p, 4); return FS_BSWAP32(w); }
static inline void fs_st16(uint8_t *p, unsigned v) { uint16_t w = FS_BSWAP16((uint16_t)v); memcpy(p, &w, 2); }
static inline void fs_st32(uint8_t *p, unsigned v) { uint32_t w = FS_BSWAP32((uint32_t)v); memcpy(p, &w, 4); }

static inline int fs_mapped(unsigned a) { return g_mapped_tab[(a & 0xFFFFFF) >> FS_PAGE_SHIFT]; }
static inline int fs_rom_write(unsigned a) {
    if (!FS_UNLIKELY(g_readonly[(a & 0xFFFFFF) >> FS_PAGE_SHIFT])) return 0;
    (*g_rom_writes)++;
    return 1;
}
/* 割り当ての表を引く読み書き（下の速い経路に当てはまらない番地のとき） */
static FS_SLOW unsigned fs_read_8_slow(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a))) { fs_fault(); return 0; }
    return g_mem[a];
}
static FS_SLOW unsigned fs_read_16_slow(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a) || ((a & 0xFFF) == 0xFFF && !fs_mapped(a + 1)))) { fs_fault(); return 0; }
    return fs_ld16(g_mem + a);
}
static FS_SLOW unsigned fs_read_32_slow(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a) || ((a & 0xFFF) > 0xFFC && !fs_mapped(a + 3)))) { fs_fault(); return 0; }
    return fs_ld32(g_mem + a);
}
static FS_SLOW void fs_write_8_slow(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a))) { fs_fault(); return; }
    if (fs_rom_write(a)) return;
    g_mem[a] = (uint8_t)v;
}
static FS_SLOW void fs_write_16_slow(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a) || ((a & 0xFFF) == 0xFFF && !fs_mapped(a + 1)))) { fs_fault(); return; }
    if (fs_rom_write(a)) return;
    fs_st16(g_mem + a, v);
}
static FS_SLOW void fs_write_32_slow(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_UNLIKELY(!fs_mapped(a) || ((a & 0xFFF) > 0xFFC && !fs_mapped(a + 3)))) { fs_fault(); return; }
    if (fs_rom_write(a)) return;
    fs_st32(g_mem + a, v);
}

/* 速い経路（2026-12-23）: 作業用 RAM（$100000〜$10FFFF）と P ROM の固定の領域（$000000〜$0FFFFF。読むだけ）は、番地の範囲だけを
   調べて読み書きする。g_fs_fast は、どちらもすべて割り当て済みで、RAM に書けるときに 1（_tss_fastsim.c の fast_check） */
extern int g_fs_fast;
#define FS_LIKELY(x) (!FS_UNLIKELY(!(x)))
#define FS_IN_RAM(a, n) FS_LIKELY((a) - 0x100000u <= 0x10000u - (n) && g_fs_fast)
#define FS_IN_ROM(a, n) FS_LIKELY((a) <= 0x100000u - (n) && g_fs_fast)
static FS_INLINE unsigned fs_read_8(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 1u)) return g_mem[a];
    if (FS_IN_ROM(a, 1u)) return g_mem[a];
    return fs_read_8_slow(a);
}
static FS_INLINE unsigned fs_read_16(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 2u)) return fs_ld16(g_mem + a);
    if (FS_IN_ROM(a, 2u)) return fs_ld16(g_mem + a);
    return fs_read_16_slow(a);
}
static FS_INLINE unsigned fs_read_32(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 4u)) return fs_ld32(g_mem + a);
    if (FS_IN_ROM(a, 4u)) return fs_ld32(g_mem + a);
    return fs_read_32_slow(a);
}
static FS_INLINE void fs_write_8(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 1u)) { g_mem[a] = (uint8_t)v; return; }
    fs_write_8_slow(a, v);
}
static FS_INLINE void fs_write_16(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 2u)) { fs_st16(g_mem + a, v); return; }
    fs_write_16_slow(a, v);
}
static FS_INLINE void fs_write_32(unsigned a, unsigned v) {
    a &= 0xFFFFFF;
    if (FS_IN_RAM(a, 4u)) { fs_st32(g_mem + a, v); return; }
    fs_write_32_slow(a, v);
}
/* 命令の読み込み（ほとんどが P ROM の固定の領域） */
static FS_INLINE unsigned fs_fetch_16(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_ROM(a, 2u)) return fs_ld16(g_mem + a);
    return fs_read_16_slow(a);
}
/* 命令の読み込み（ほとんどが P ROM の固定の領域） */
static FS_INLINE unsigned fs_fetch_32(unsigned a) {
    a &= 0xFFFFFF;
    if (FS_IN_ROM(a, 4u)) return fs_ld32(g_mem + a);
    return fs_read_32_slow(a);
}
#endif
