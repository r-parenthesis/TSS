# 1P 側で動かす・エージェント同士で対戦させる（MAME）

エージェントは 2P 側の番地と座標で書いてありますが、MAME の Lua（`tss_p2_agent.lua`）の `CONFIG.side` で、
1P 側を操作させたり、1P と 2P の両方を別々のエージェントに操作させたりできます。

| `CONFIG.side` | AI が操作する側 | つなぐ Python |
|---|---|---|
| `2`（既定） | 2P（今までどおり） | `py_port`（既定 5555） |
| `1` | 1P（2P はゲームの CPU のまま） | `py_port`（既定 5555） |
| `"both"` | 1P と 2P（エージェント同士の対戦） | 1P は `py_port1`（既定 5556）、2P は `py_port`（既定 5555） |

## 仕組み

- Lua は、1P 側の状態（S・O・K の行）を 2P 側と同じ座標（X + $4800）に直して送り、最初の M の行の 5 つ目で
  1P 側だと知らせます。入力は 1P のパッド（`P1 Up` など、ボタンは `CONFIG.btn_fire1` / `btn_bomb1`）に出します。
- Python（`tss_p2_agent.py`）は、1P 側だと知らされたときだけ、届いた RAM とレジスタの 1P と 2P を入れ替えて見ます
  （`tss_side.py`）。エージェントは自分を 2P だと思ったまま動き、シミュレーターも入れ替えた RAM で先読みします。
  Python 側の引数は 2P 側のときと同じで、何も足す必要はありません。
- 記録（`--record`）には、入れ替えた見え方（2P 側の形）を書き、ヘッダーに `"side": 1` を入れます。

## 使い方

1P 側を AI、2P 側をゲームの CPU にする（`CONFIG.side = 1`）:

```
python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip
mame twinspri -autoboot_script tss_p2_agent.lua
```

エージェント同士の対戦（`CONFIG.side = "both"`）。Python を 2 つ起動します（違う版のフォルダーでもかまいません）:

```
python3 tss_p2_agent.py --port 5555 --rom twinspri.zip --bios neogeo.zip      # 2P 側
python3 ../agent_old/tss_p2_agent.py --port 5556 --rom twinspri.zip --bios neogeo.zip   # 1P 側
mame twinspri -autoboot_script tss_p2_agent.lua
```

### 古い版を 1P 側で動かす（`tss_side_proxy.py`）

この機能より前の版の `tss_p2_agent.py` は、M の行の side を読まないので、そのまま 1P 側につなぐと 1P と 2P を
入れ替えずに動いてしまいます。その場合は、間に中継（`tss_side_proxy.py`）を入れます。中継が RAM とレジスタを
入れ替え、W の行の番地を直します。今の版は中継なしで直接つないでください（中継を通しても二重には入れ替えません）。

```
python3 ../agent_old/tss_p2_agent.py --port 5566 --rom twinspri.zip --bios neogeo.zip
python3 tss_side_proxy.py --listen 5556 --agent 5566
python3 tss_p2_agent.py --port 5555 --rom twinspri.zip --bios neogeo.zip
mame twinspri -autoboot_script tss_p2_agent.lua      # CONFIG.side = "both"
```

## 勝ち負けの記録

ラウンドが終わるたびに、MAME の画面の出力に

```
[agent] round over at frame 7353: 1P life 0, 2P life 40 -> 2P, NORMAL ATTACK K.O., in-game time 2639 frames = 43.98 s  (1P 0 / 2P 1 / draw 0)
```

のように出します。決着の仕方は `$10BB04`、経過時間はゲーム内の時間（ゲームの処理の回数。処理落ちのフレームは
数えない。60 フレーム = 1 秒）で、ラウンドの始めから体力が 0 になるまでです。ゲームの時計（`$10BB0A`）は 999.98 秒で止まりますが、
Lua が `$10BB0A` への書き込みを数えるので、それを超えても数えます（このとき行の最後に
`[the game's clock stopped at 999.98 s]` と付きます。README_replay.md の「ゲーム内時間を 999.98 秒を超えて数える」）。`CONFIG.result_file = "results.txt"` にすると、
「フレーム 1P の体力 2P の体力 勝った側 決着の種類（0 NORMAL / 1 REVERSE / 2 EXTRA / 3 BOSS / 4 DEATH / 6 DOUBLE） 経過フレーム」を
1 行ずつファイルに足します。対戦をリプレイに残して見るには README_replay.md を見てください。
版を比べるときは、同じ版を 1P と 2P に入れ替えた対戦もして、側の差を打ち消してください
（ゲームはほぼ対称ですが、1P と 2P で乱数を引く順番などが違います）。無人で続けるときは `CONFIG.autostart = true` と、
ラウンドごとに乱数を変える `CONFIG.randomize = true` が便利です。

## 確かめたこと・注意

- 記録した対戦で、そのままの RAM と、入れ替えた RAM からシミュレーターを 30 フレーム進めて比べると、56 局面のうち
  ライフ 53、自機 49 の局面で一致しました。合わないのは、主に 1P と 2P で乱数を引く順番が違う局面です。
  飛んでくる途中のエキストラアタック（種類 12）だけは、1P と 2P で左右反転なので、目標の列を中心に折り返して見せます。
- MAME で 1P 側の AI とゲームの CPU（2P）を対戦させ、7 ラウンドすべて勝ち（被弾 0）、パーフェクトの手順も
  2P 側と同じように使えました（94 回のうち 66 回パーフェクト）。
- `--perfect-demo` / `--perfect-menu` / `--practice-1p`（練習用 ROM で編隊を出す書き換え）は、2P 側だけで使えます。
- FBNeo 版の Lua（`tss_p2_agent_fbneo.lua`）は、まだ 2P 側だけです。
