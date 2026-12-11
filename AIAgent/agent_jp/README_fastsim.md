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
   （`stop on hit`）、候補をまとめた評価（`score`。`share`・`share = -1` も）、手順の操作のよける向き（`avoid`。C と Python の
   計算）が、それぞれ同じ結果になるかも確かめます。正解と違ったときは、違った部分（`objects`（物体の一覧）・
   `path`（自機の位置）・`boxes`（当たり判定の箱などの記録）・`ram`・`regs`）を示します。記録する値を変えたときは
   `--make-reference` で正解のファイルを作り直してください（2026-12-08 に、記録に自機の状態 `pstate` を加えた後の内容で作り直しました）。
   unicorn も入っていれば、`--unicorn` を付けると unicorn 版とも比べます。

3. エージェントを起動すると、自動で高速版を使います（起動時に `[agent] lookahead: tss_fastsim.FastSim` と出ます）。

   ```
   python tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3
   ```

   `--sim unicorn` で今までの版、`--sim fast` で高速版だけ（なければエラー）を使います。
   高速版だけを使うなら、unicorn は入れなくても動きます。

## Linux での使い方

エージェントの一式（zip）に入っている高速版は Windows 用の `.pyd` だけです。Linux では、同梱のソース（`fastsim_src`）から
一度ビルドしてください。高速版がなくてもエージェントは起動しますが、先読みに unicorn 版を使うので
（`pip install unicorn` が必要）、4〜5 倍遅くなります。

1. ビルドに使うものを入れます（gcc と、Python の開発用ヘッダ）。例: Debian・Ubuntu では
   `sudo apt install build-essential python3-dev`。

2. `tss_p2_agent.py` と同じフォルダでビルドします。

   ```
   python3 setup_fastsim.py build_ext --inplace
   ```

   `_tss_fastsim.cpython-313-x86_64-linux-gnu.so` のようなファイルができます（名前は Python のバージョンで変わります）。
   Python のバージョンを変えたときは、ビルドし直してください。

3. 動作を確かめます。

   ```
   python3 check_fastsim.py --rom twinspri.zip --bios neogeo.zip
   ```

   最後に `OK` が出れば正しく動いています（確かめる中身は Windows の 2 と同じ）。

4. エージェントを起動します。起動時に `[agent] lookahead: tss_fastsim.FastSim` と出れば、高速版を使っています。

   ```
   python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3
   ```

   `.bat` のファイル（`plan_tool.bat`・`search_failures.bat`・`search_faster.bat`）は Windows 用です。Linux では、中に書いてある
   `python` のコマンド（`python3 tss_plan_faster.py ...` など）を直接実行してください。

確かめたこと（2026-12-11、1.3.1 の zip を展開したフォルダ、Linux・Python 3.13）: ビルドでき、`check_fastsim.py` は `OK`
（先読み 1 回 0.65 ms）。MAME とつないで 150 秒動かし（キャラクター 4、8/0@19・8/1@19 のデモ）、高速版で動いて
パーフェクト 16/16、エラーなし。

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

  2026-12-09 に、次の処理を加えました（先読みの 1 フレームの命令が約 7,700 → 約 5,600。エージェントの局面からの 9 方向 ×
  24 フレームの先読みで、1 回が約 1.5 → 約 1.1 ms）。割合は、加える前の先読みの命令に対するものです。

  | 番地 | 処理 | 先読みの命令に占める割合 |
  |---|---|---|
  | `$01AB5C` | 各プレイヤーの状態の表示（表示用の欄 `$10C015`・`$10C060`〜 / `$10D015`・`$10D060`〜、`$10BB70`〜、文字の面） | 約 19% |
  | `$0051B6` | 背景の面のスクロールの値を映像の部品へ書く（`$0051A8`・`$0051AE`・`$0051B4` の共通の部分） | 約 4% |
  | `$00CDDC` | 文字の並びを文字の面へ書く | 約 3% |
  | `$01780A` | 背景のスクロールを進め、新しく見えた部分を描く（`$108200`〜 の表示の位置、`$004A3C`・`$004A30`） | 約 2% |
  | `$00C358`・`$00C48E` | クレジットの表示（「次のフレームを待つ」処理 `$0048EA` から呼ばれる） | 約 1% |

  確かめたこと:
  - 計測用のビルドで、これらの処理（呼ぶ先を含む）が書く RAM を調べ、ほかの処理がそれを読むかを、読んだ命令の番地ごとに
    数えました。読むのは、表示の処理（文字の面への転送の待ち行列 `$10A000`〜、色の表 `$109000`〜）、音の命令の送り出し
    （`$108084`）、文字の作業域（`$10B900`〜。読む前に自分で書く）、これらの処理どうし（`$108222` などを `$0051B6` が読む）
    だけでした。体力の表示用の値らしい `$10D015` などは、`$01AB5C` の中でだけ読まれます。
  - テストプレイと MAME の試験の記録 60 本から取った 1,475 局面で、7 通りの入力 × 24 フレームと、でたらめな入力の 600
    フレーム（3 局面に 1 回）・1,200 フレーム（4 局面に 1 回）の先読みの結果（物体の一覧・自機の位置・当たり判定の箱・コイン・
    ボムの数・体力・異常の回数）が、加える前とすべて同じでした（10,817 回と 10,694 回）。RAM で違ったのは、上の書く先だけでした。
  - `check_fastsim.py` はすべて通ります（`skip display: 96/96 same results` など）。
  - 記録 2 本の局面を順にエージェントに与えたときの判断 1 回の時間は、平均 2.24 → 1.92 ms・1.54 → 1.21 ms、16.7 ms を
    超えた回数は 99 → 82 回・28 → 10 回になりました（perfect/README_perfect.md の「1 フレームの返事を間に合わせる」）。
- **候補をまとめて評価する**（`score_plans`。2026-12-08）: エージェントの候補の評価（`tss_p2_agent.score_candidate`）と同じ計算を、
  先読みの各フレームで C の中で行い、結果だけを返します（記録を Python の値にしない）。最初の何フレームかの入力が同じ候補は、
  そこまでを 1 回だけ進めて続けること（`share`）と、時間の上限（`budget`）もできます。結果が同じことは `check_fastsim.py` の
  `score` の行で確かめます（perfect/README_perfect.md の「候補の評価を C で行い、時間の上限を設ける」）。
  `share = -1`（2026-12-09）なら、候補を入力の並びの順に並べ、隣どうしで同じ入力が続く長さごとに、そこまで進めた状態を
  取っておいて続けます（共通の始まりを自動で見つける。最初の候補は先に評価する）。命令数の上限は、候補ごとに先読みの始めから
  数えます（1 つずつ先読みした場合と同じところで上限に達する）。
- **手順の操作のよける向き**（`Core.avoid_pick`。2026-12-09）: `tss_perfect.PlanController._move_bits` の avoid の部分と
  `tss_perfect_play.EvadeController` の計算を C で行います（`tss_perfect.AVOID_C`）。結果は Python の計算と同じで、
  `check_fastsim.py` の `avoid` の行で確かめます。
- **1 フレームも進まない局面**（2026-12-09）: 先読みが命令数の上限まで空回りして、最初のフレームの区切りに届かなかった局面
  （同じ ram・regs）から、同じかそれより小さい上限でもう一度先読みするときは、すぐに同じ結果（1 フレームも進まない）を返します
  （`predict_run`・`score_plans`。`FastSim.stuck_skips` に数える）。先読みの入力はフレームの区切りで入るので、区切りまでは
  どの入力でも同じ動きになるためです（perfect/README_perfect.md の「1 フレームの返事を間に合わせる」）。
- **メモリの読み書きの埋め込み**（2026-12-08）: CPU の処理の中のメモリの読み書きは `fastsim_src/fs_mem.h` のものを使います
  （割り当ての表を固定の配列に置き、2 / 4 バイトをまとめて読み書きし、番地の上位を切り捨てる値を定数にする）。
  ホストの命令数が約 11% 減り、先読み 1 回が約 7% 速くなりました（Linux の gcc。時間の揺れが大きいため、30 回ずつ交互に測った中央値）。
  結果は以前と同じです（67 局面の 9 方向 × 24 フレームの先読みと、400 フレームのでたらめな入力・1 フレームごとに処理を呼ぶ方式・
  壊れた局面からの先読みの計 969 件で、RAM 全体・レジスタ・fault の数を含めて一致）。
- Musashi の CPU は 1 つのプロセスに 1 つです。`FastSim` を 1 つのプロセスで複数作っても使えますが、並列には動きません
  （並列に動かすときは、今までどおり `--workers` で別のプロセスにします）。
