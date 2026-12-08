# FBNeo で動かす（tss_p2_agent_fbneo.lua）

MAME の代わりに FBNeo（Windows 版）でエージェントを動かす方法です。Python 側（`tss_p2_agent.py`）は MAME のときと同じものを使い、
`--pipe` を付けて起動します。

## 使い方

1. Python 側を先に起動する（ほかのオプションは MAME のときと同じ）:

   ```
   python tss_p2_agent.py --pipe --rom twinspri.zip
   ```

   `[agent] waiting on named pipes \\.\pipe\tss_agent_up / \\.\pipe\tss_agent_down (FBNeo)` と出れば待っている状態です。
2. FBNeo で twinspri を起動し、Game > Lua Scripting > New Lua Script Window で `tss_p2_agent_fbneo.lua` を開いて Run。
   `[agent] connected to Python (named pipes)` と出ればつながっています。
3. 1P で CPU と対戦すると、2P を AI が操作します。

スクリプトを止めて（Stop）また Run すれば、Python を起動したままつなぎ直せます。
Python につながらないときは、Lua の中の簡単な判断（`local_decide`）で動き、`py_retry` フレームごとにつなぎ直します。

## 最初に: FBNeo の SOCD を切る（必ず）

FBNeo には、反対方向の同時押しを処理する「SOCD」という機能があり、既定で有効です（Last Input Priority 8 Way）。
これが有効だと、右から左のように向きをすぐ反対へ変えた入力の、その方向が 1 フレーム消えます（`src/burn/devices/joyprocess.h` の
`interp`）。エージェントは向きをよくすぐ反対へ変えるので、手順どおりに動けなくなります
（テストプレイの記録 `20261205_151618.tssrec` では、2P を AI が操作した 6674 フレームのうち 207 フレームで入力が変わっていました）。

メニューの **Input > SOCD Settings** で **「P2 Disable SOCD」** を選んでください（設定は FBNeo に保存されます）。
1P 側も AI やスクリプトで動かすときは「P1 Disable SOCD」も選びます。
SOCD が有効なまま動かすと、Lua のコンソールに「2P に渡した入力が、ゲームに届いた入力と … 回違いました」と出ます。

## 設定（Lua の CONFIG）

MAME 版（`tss_p2_agent.lua`）と同じ項目があります（`mode`、`versus`、`p1_cpu`、`randomize`、`autostart`、`log_file`、
`send_ram`、`send_always`、`perfect_demo`）。FBNeo 版だけの項目:

| 項目 | 既定 | 意味 |
|---|---|---|
| `pipe_name` | `"tss_agent"` | 名前付きパイプの名前。Python の `--pipe NAME` と同じにする（2 つ同時に動かすときに変える） |
| `btn_up` 〜 `btn_bomb` | `"P2 Up"` 〜 `"P2 Button B"` | 2P の入力の名前（FBNeo の名前） |
| `btn_coin` / `btn_start` / `btn_p1a` | `"P1 Coin"` / `"P1 Start"` / `"P1 Button A"` | 自動スタート（`autostart`）で押す入力 |

`py_host`、`py_port`、`py_timeout` はありません。

## MAME 版との違い

- **やり取り**: FBNeo の Lua にはソケットがないので、Python が作る名前付きパイプ `\\.\pipe\tss_agent_up`（Lua → Python）と
  `\\.\pipe\tss_agent_down`（Python → Lua）を Lua の `io.open` で開きます。送る行の並び（`S`/`O`/`K`/`R`/`C`/`E`、返事の `W`/`A`）は MAME 版と同じです。
  Python は `--pipe` のとき、記録だけの状態（`X`）にも `A` の行を返します。
- **返事を待つ**: パイプは待たずに読めないので、Lua は毎フレーム Python の返事が来るまで待ちます（MAME 版の `py_timeout` はありません）。
  Python の先読みが 1 フレーム（約 16.7 ms）より遅いフレームは、そのぶんゲームが遅くなります。入力が遅れることはありません。
  （MAME 版は待ちきれなければ前の入力のまま進みます。）
- **2P を AI が操作していないとき**は 2P の入力に何もしません（人が 2P のパッドで遊べます）。
- **フレームの番号**は Lua が数えます（Run してからのフレーム数）。記録（`--record`）のフレームの番号も、MAME とは数え方が違います。
- **レジスタ**は `memory.getregister("m68000.d0")` などで読みます。64 ビット版の FBNeo で確かめています
  （`fbneo_probe/` の確認スクリプト）。32 ビット版で 68000 を A68K で動かしていると値が正しくないことがあります。

## 確かめていること・いないこと

- FBNeo の Lua で RAM・レジスタ・名前付きパイプ・入力が使えることは、`fbneo_probe/tss_fbneo_probe.lua` で確かめました。
- エージェント本体（`tss_p2_agent_fbneo.lua` と `--pipe`）は、テストプレイ（`rec/20261205_151618.tssrec`、2P はヤン・ヤンヤン）で動き、
  2P の 28 編隊のうち 19 でパーフェクトでした。このときは SOCD が有効で、入力が変わっていました。
- その記録の局面から、記録に残った入力で先読みのシミュレーターを 1〜10 回のゲームの処理だけ進めて記録と比べると、SOCD で入力が
  変わらなかった場面では 403 回中 398 回が一致しました。合わなかった 5 回は、処理落ちの間に編隊が出始めた場面などで、
  MAME でも同じことが起きます。FBNeo でも MAME と同じように先読みが使えます。

- ゲーム内時間（S の行の最後のゲームの処理の回数。README_replay.md の「ゲーム内時間を 999.98 秒を超えて数える」）: 999.98 秒までは
  `$10BB0A` の差で数えます。その後は、FBNeo の Lua に書き込みの監視（`memory.registerwrite`）があれば、その回数から数え、
  なければフレーム数で数えます（処理落ちのフレームも数えるので、おおよそ。始めに `[time]` の行で知らせます）。
  FBNeo では、まだ確かめていません。
