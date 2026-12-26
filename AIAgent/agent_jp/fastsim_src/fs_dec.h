/* tss_fastsim: 命令を、先に解読しておいた表から実行する CPU の処理（fs_dec.c）。結果は m68k_execute と同じ */
#ifndef FS_DEC_H
#define FS_DEC_H
typedef struct fs_dec fs_dec;            /* 表（Core ごとに 1 つ。約 8 MB） */
fs_dec *fs_dec_new(void);                /* m68k_set_cpu_type の後に呼ぶ。使えないビルドなら NULL */
void fs_dec_free(fs_dec *t);
void fs_dec_reset(fs_dec *t);            /* P ROM の固定の領域を書き換えた: 次に使うときに作り直す */
void fs_dec_build(fs_dec *t, const unsigned char *rom);   /* 作り直しが要るなら、今作る（要らなければ何もしない） */
int fs_dec_execute(fs_dec *t, int num_cycles);            /* m68k_execute と同じ */
#endif
