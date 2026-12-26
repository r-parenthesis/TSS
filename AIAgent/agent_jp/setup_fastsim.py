from setuptools import setup, Extension
import os
src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fastsim_src")
files = ["_tss_fastsim.c", "fs_hle.c", "fs_dec.c", "m68kcpu.c", "m68kops.c", "m68kdasm.c", os.path.join("softfloat", "softfloat.c")]
# 環境変数（Linux / MinGW の gcc のとき）:
#   FS_PGO=gen  実行の様子を記録する版を作る（FS_PGO_DIR に .gcda ができる）
#   FS_PGO=use  記録を使って最適化した版を作る（README_fastsim.md の「実行の様子に合わせたビルド」）
#   FS_PROFILE=1 計測用の版（番地ごとの命令数と C の中の時間を数える。遅い）
cargs = ["/O2"] if os.name == "nt" else ["-O3", "-g0", "-flto", "-fvisibility=hidden", "-Wno-unused-parameter", "-Wno-sign-compare"]
largs = [] if os.name == "nt" else ["-flto", "-O3"]
pgo, pgo_dir = os.environ.get("FS_PGO", ""), os.path.abspath(os.environ.get("FS_PGO_DIR", "fastsim_pgo"))
if pgo == "gen":
    cargs += ["-fprofile-generate", "-fprofile-dir=" + pgo_dir, "-fprofile-update=single"]; largs += ["-fprofile-generate"]
elif pgo == "use":
    cargs += ["-fprofile-use", "-fprofile-dir=" + pgo_dir, "-fprofile-partial-training", "-Wno-missing-profile"]; largs += ["-fprofile-use"]
macros = [("FS_PROFILE", "1")] if os.environ.get("FS_PROFILE") else []
ext = Extension("_tss_fastsim", sources=[os.path.join("fastsim_src", f) for f in files], include_dirs=[src],
                define_macros=macros, extra_compile_args=cargs, extra_link_args=largs)
setup(name="tss_fastsim", version="0.1", ext_modules=[ext], py_modules=["tss_fastsim"])
