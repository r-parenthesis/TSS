# 対戦をリプレイに記録して、あとで見る（MAME）

エージェントの対戦（AI 対 CPU、エージェント同士など）や、エージェントを使わない通常のプレイを、MAME の入力の記録
（`.inp`）に残し、あとから再生して見られます。再生には Python（エージェント）はいりません。

## 記録する（通常のプレイ）

エージェントを使わずに人が遊ぶときは、MAME の `-record` だけで記録できます（Lua はいりません）。

```
mame twinspri -record play1.inp
```

MAME の inp フォルダーに `play1.inp` ができます。

## 記録する（エージェントの対戦）

ふだんの起動に `-record <名前>.inp` を足すだけです（`tss_p2_agent.lua` の設定はそのまま）。

```
mame twinspri -record match1.inp -autoboot_script tss_p2_agent.lua
```

MAME の inp フォルダー（`input_directory`。Linux の既定は `~/.mame/inp`、Windows は MAME のフォルダーの `inp`）に、
次の 2 つができます。2 つ一緒に保存・コピーしてください。

| ファイル | 中身 |
|---|---|
| `match1.inp` | MAME の入力の記録（パッドの入力。`tss_p2_agent.lua` が出した入力も入る） |
| `match1.inp.ram` | `tss_p2_agent.lua` が RAM に書いた値（「フレーム 番地 値」の行） |

`.inp` には、`tss_p2_agent.lua` が RAM に書いた値（CPU から人間扱いへの切り替え、`randomize` の乱数の位置、
パーフェクトのデモの W の行）が入りません。それがないと再生がずれるので、`-record` で記録しているときだけ、
Lua が書いた値を `.inp.ram` にも書きます。

## 再生する

```
mame twinspri -playback match1.inp -autoboot_script tss_replay.lua
```

通常のプレイの記録も同じです（`mame twinspri -playback play1.inp -autoboot_script tss_replay.lua`）。`.inp.ram` が
ないときは、通常のプレイの記録としてそのまま再生します。通常のプレイの記録は `-autoboot_script` なしでも再生できますが、
`tss_replay.lua` を使うと、ラウンドごとの決着の仕方と経過時間が出ます。

- ふつうの速さで再生されます。早送りは MAME の操作（F10 で速さの制限を外す など）で。
- `tss_replay.lua` が `match1.inp.ram` を読み、記録したときと同じフレームに同じ値を書きます。
- ラウンドが終わるたびに、決着の仕方とゲーム内の経過時間を MAME の画面の出力に出します（`tss_p2_agent.lua` と同じ形）。
- 再生が終わったら閉じるには `-exit_after_playback`、動画に残すには `-aviwrite match1.avi` を足します。

## 注意

- 記録したときと同じ MAME の版と ROM で再生してください。
- 記録と再生の間に、ゲームの設定（サービスモードの難しさなど）を変えないでください。MAME は Neo Geo のバックアップの RAM
  （`nvram/twinspri/saveram`）を終わるときに保存し、次の起動で読みます。試験では、記録と再生の間に別の MAME が
  終わってこれが変わっても、ラウンドの勝敗・決着の仕方・時間はすべて同じでしたが、RAM には差が出ました。
- 記録中に、ステートのセーブ・ロードはしないでください。
- FBNeo 版の Lua（`tss_p2_agent_fbneo.lua`）には、まだありません。

## 確かめたこと

- 通常のプレイ: 1P をパッドの入力だけで動かし（試験用の Lua で、人の代わりにパッドを押す。RAM には書かない）、2P はゲームの CPU、
  `-record` だけで記録して再生。600 フレームごとの RAM 全体のチェックサム 20 回がすべて一致し、3 ラウンドの結果も出た。
- 2P 側の AI 対 CPU（`randomize = true`。ラウンドの始めに乱数の位置を書き換える）を記録して再生し、
  - 1 回目: 3 ラウンドとも、終わったフレーム・勝敗・決着の仕方・ゲーム内の時間が記録と同じ。
  - 2 回目: 600 フレームごとの RAM 全体のチェックサム 27 回と、3000・9000・15000 フレームの RAM（64KB）が、記録と再生ですべて一致。
