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
- エージェント本体（`tss_p2_agent_fbneo.lua` と `--pipe`）は、FBNeo ではまだ動かしていません。Python 側は、パイプの部分を差し替えて、
  状態を受け取って返事をすることだけ確かめています。
