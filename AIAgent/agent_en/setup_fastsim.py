from setuptools import setup, Extension
import os
src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fastsim_src")
files = ["_tss_fastsim.c", "fs_hle.c", "fs_dec.c", "m68kcpu.c", "m68kops.c", "m68kdasm.c", os.path.join("softfloat", "softfloat.c")]
# Environment variables (with gcc on Linux / MinGW):
#   FS_PGO=gen  build a version that records how it runs (writes .gcda files to FS_PGO_DIR)
#   FS_PGO=use  build a version optimized with that record (README_fastsim.md, "profile-guided build")
#   FS_PROFILE=1 measuring build (counts instructions per address and time inside C; slow)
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
