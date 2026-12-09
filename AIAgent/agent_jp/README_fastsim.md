# 先読みの高速版（tss_fastsim）

エージェントの先読み（`tss_sim.py`。unicorn で 68000 を動かす）を C の拡張モジュールにしたものです。
68000 の実行には Musashi（MIT ライセンス。`fastsim_src/MUSASHI_README.txt`）を使います。
使い方と結果は `tss_sim.GameSim` と同じで、先読み 1 回（24 フレーム）が約 4〜5 倍速くなります。

ROM は含まれていません。各自の `twinspri.zip`（と `neogeo.zip`）を使ってください。

## Windows（64 ビット）での使い方

`tss_agent_perfect.zip`（エージェントの一式）には、高速版がすでに入っています。展開したフォルダで、下の 2 と 3 を行ってください。
`tss_fastsim_win64.zip`（高速版だけ）は、今あるエージェントのフォルダに**上書きして**使うものです。これだけを別のフォルダに展開しても、
エージェントは起動できません（`tss_speeds.py` などがないため）。


1. お使いの Python のバージョンに合う `.pyd` を、`tss_p2_agent.py` と同じフォルダに置きます。

   | Python | ファイル |
   |---|---|
   | 3.10 | `_tss_fastsim.cp310-win_amd64.pyd` |
   | 3.11 | `_tss_fastsim.cp311-win_amd64.pyd` |
   | 3.12 | `_tss_fastsim.cp312-win_amd64.pyd` |
   | 3.13 | `_tss_fastsim.cp313-win_amd64.pyd` |
   | 3.14 | `_tss_fastsim.cp314-win_amd64.pyd` |
   | 3.15 | `_tss_fastsim.cp315-win_amd64.pyd` |

   python.org の 64 ビット版の Python 用です（フリースレッド版の Python には使えません）。
   バージョンは `python --version` で分かります。全部置いておいても、合うものだけが読み込まれます。

2. 動作を確かめます。

   ```
   python check_fastsim.py --rom twinspri.zip --bios neogeo.zip
   ```

   `reference: 96/96 match` と `OK` が出れば正しく動いています（Linux 版で求めた結果と同じ）。
   ほかに、表示の処理を飛ばす版（`skip display`）、エージェントと同じ入力の渡し方（`fast inputs`）、被弾で止める先読み
   （`stop on hit`）が、それぞれ同じ結果になるかも確かめます。正解と違ったときは、違った部分（`objects`（物体の一覧）・
   `path`（自機の位置）・`boxes`（当たり判定の箱などの記録）・`ram`・`regs`）を示します。記録する値を変えたときは
   `--make-reference` で正解のファイルを作り直してください（2026-12-08 に、記録に自機の状態 `pstate` を加えた後の内容で作り直しました）。
   unicorn も入っていれば、`--unicorn` を付けると unicorn 版とも比べます。

3. エージェントを起動すると、自動で高速版を使います（起動時に `[agent] lookahead: tss_fastsim.FastSim` と出ます）。

   ```
   python tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3
   ```

   `--sim unicorn` で今までの版、`--sim fast` で高速版だけ（なければエラー）を使います。
   高速版だけを使うなら、unicorn は入れなくても動きます。

## 自分でビルドする

- Linux / macOS: `python3 setup_fastsim.py build_ext --inplace`
- Windows（Visual Studio の C++ ビルドツールがある場合）: `python setup_fastsim.py build_ext --inplace`
  （MSVC でのビルドは試していません）
- Linux から Windows 用を作る（MinGW-w64）: `sh build_fastsim_win.sh <Windows 版 Python の展開先> <313 など> <出力先>`。
  Windows 版 Python のヘッダと DLL は、NuGet の `python` パッケージ（`tools/` の中）にあります。
  同梱の `.pyd` はこの方法で作りました。
- 実行の様子に合わせたビルド（PGO。Linux の gcc で約 5〜8% 速くなる）:
  1. `FS_PGO=gen FS_PGO_DIR=$PWD/fastsim_pgo python3 setup_fastsim.py build_ext --inplace --force` で記録する版を作る
  2. その版でエージェントか `check_fastsim.py` を動かす（`fastsim_pgo/` に実行の様子が記録される）
  3. `FS_PGO=use FS_PGO_DIR=$PWD/fastsim_pgo python3 setup_fastsim.py build_ext --inplace --force` で作り直す

  同梱の Windows 用の `.pyd` は PGO なしです（Linux で記録した実行の様子は、MinGW の gcc では、いちばん時間のかかる
  `m68k_execute` に使えなかったため）。
- 計測用の版: `FS_PROFILE=1 python3 setup_fastsim.py build_ext --inplace --force`。`_tss_fastsim.prof_enable()` の後、
  `prof_hist()`（先読み中の番地ごとの命令数。4 バイト × 8M、番地 ÷ 2 の順）と `prof_stats()`（C の中の時間）が使えます。
  命令ごとに数えるので遅くなります。

## 仕組みと注意

- メモリの割り当て、フレームの区切り（主な流れが次のフレームを待つ `$00492A`）、入力の与え方、
  記録する値（物体・自機の位置・当たり判定の箱・コイン・ボムの数・体力）は `tss_sim.py` と同じです。
- 結果が unicorn 版と違うのは、SR の V フラグだけです（unicorn の誤り。直後の命令が上書きするので動きには影響しない）。
  また、unicorn の命令の誤りを補う処理（`tss_sim.py` の `_MEMSHIFT_SITES`）は要りません。
- フレームの区切り（`$00492A`）、「次のフレームを待つ」処理（`$0048EA`）、呼び出しから戻る番地（`$F00000`）には、
  先読みの CPU のメモリの中でだけ ILLEGAL 命令（`$4AFC`）を置き、そこで止まります（2026-12-04 から。以前は 1 命令ごとに
  番地を調べていた）。元の命令の働き（`cmp.w`/`beq` の待ちのループを抜ける、`moveq #0,d0`）は、止まったときの処理が
  代わりに行います。結果は以前と同じです（`check_fastsim.py` の 96 件と、エージェントの評価 1080 件で確かめた）。
  命令数の上限（`max_insn_per_frame`）は、クロック数（1 命令 12 クロックとみなす）で数えます。
- `predict_run` の入力（`p2_input` / `p1_input`）は、関数のほか、整数の並び（t = 1.. の順）と整数（ずっと同じ値）も
  受け付けます。並びや整数なら、先読みの途中で Python を呼びません。
- `predict_run(..., stop_on_hit=True)` で、2P の体力（`$10D014`）が減ったフレームまでで先読みを止めます。
- **表示の処理を飛ばす**（`FastSim(..., skip_display=True)`。既定。エージェントでは `--no-skip-display` で止める）:
  先読みの CPU のメモリの中でだけ、画面の表示のためだけの処理の入口に RTS を置きます（`tss_fastsim.SKIP_DISPLAY`）。

  | 番地 | 処理 | 先読みの命令に占める割合 |
  |---|---|---|
  | `$0021B0` | 物体を表示の順に並べ替える（`$108500` の一覧） | 約 12% |
  | `$00307A` | スプライトの表示（映像の部品 `$3C0000` へ書く） | 約 40%（呼ぶ先を含む） |
  | `$002FE8` | 文字の面（FIX）への転送 | 約 5% |
  | `$004744` | 色の計算（`$109000`〜 の色の表） | 約 7% |

  先読み 1 回が約 2 倍速くなります（`check_fastsim.py` の場合で 2.29 → 1.16 ms）。
  確かめたこと:
  - テストプレイと MAME の試験の記録 4 本の 814 局面で、9 方向 × 24 フレームと、でたらめな入力の 400 フレームの先読みの
    結果（物体の一覧・自機の位置・当たり判定の箱・コイン・ボムの数・体力）が、飛ばさない場合とすべて同じでした。
  - RAM で違ったのは、物体の表示用の欄（各物体の `+$14`〜`+$35`）、表示の並びの一覧（`$108500`〜、`$1082E8`）、
    スプライトの表示の作業域（`$108290`〜`$10829D`）、文字の面と色の表（`$10A000`〜、`$109000`〜）、スタックだけでした。
    ROM の中で `$108290`〜`$10829D` を読むのは表示の処理とデバッグ用の表示だけです。
  - `check_fastsim.py` は、正解のファイル（RAM 全体を含む）とは飛ばさない版で比べ、飛ばす版は先読みの結果が飛ばさない版と
    同じかを比べます（`skip display: 96/96 same results`）。
- **候補をまとめて評価する**（`score_plans`。2026-12-08）: エージェントの候補の評価（`tss_p2_agent.score_candidate`）と同じ計算を、
  先読みの各フレームで C の中で行い、結果だけを返します（記録を Python の値にしない）。最初の何フレームかの入力が同じ候補は、
  そこまでを 1 回だけ進めて続けること（`share`）と、時間の上限（`budget`）もできます。結果が同じことは `check_fastsim.py` の
  `score` の行で確かめます（perfect/README_perfect.md の「候補の評価を C で行い、時間の上限を設ける」）。
- **メモリの読み書きの埋め込み**（2026-12-08）: CPU の処理の中のメモリの読み書きは `fastsim_src/fs_mem.h` のものを使います
  （割り当ての表を固定の配列に置き、2 / 4 バイトをまとめて読み書きし、番地の上位を切り捨てる値を定数にする）。
  ホストの命令数が約 11% 減り、先読み 1 回が約 7% 速くなりました（Linux の gcc。時間の揺れが大きいため、30 回ずつ交互に測った中央値）。
  結果は以前と同じです（67 局面の 9 方向 × 24 フレームの先読みと、400 フレームのでたらめな入力・1 フレームごとに処理を呼ぶ方式・
  壊れた局面からの先読みの計 969 件で、RAM 全体・レジスタ・fault の数を含めて一致）。
- Musashi の CPU は 1 つのプロセスに 1 つです。`FastSim` を 1 つのプロセスで複数作っても使えますが、並列には動きません
  （並列に動かすときは、今までどおり `--workers` で別のプロセスにします）。
