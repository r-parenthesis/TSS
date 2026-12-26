/* tss_fastsim: CPU code that runs the instructions from a table decoded beforehand (fs_dec.c). The results are the same as with m68k_execute */
#ifndef FS_DEC_H
#define FS_DEC_H
typedef struct fs_dec fs_dec;            /* the table (one per Core, about 8 MB) */
fs_dec *fs_dec_new(void);                /* call it after m68k_set_cpu_type; NULL in builds that cannot use it */
void fs_dec_free(fs_dec *t);
void fs_dec_reset(fs_dec *t);            /* the fixed P ROM area was changed: rebuild it at the next use */
void fs_dec_build(fs_dec *t, const unsigned char *rom);   /* rebuild it now if needed (otherwise do nothing) */
int fs_dec_execute(fs_dec *t, int num_cycles);            /* the same as m68k_execute */
#endif
