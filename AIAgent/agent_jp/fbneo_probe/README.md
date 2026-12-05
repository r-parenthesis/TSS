# FBNeo で動くかの確認（tss_fbneo_probe）

FBNeo（Windows 版。Lua スクリプトがあるのは Windows 版だけ）の Lua で、P2 エージェントに要るものが使えるかを確かめます。

1. （Python とのやり取りも確かめるとき）コマンドプロンプトで `python tss_fbneo_pipe_probe.py` を起動しておく。
2. FBNeo（64 ビット版 `fbneo64.exe` を推奨）で twinspri を起動し、デモ画面か対戦が動いている状態にする。
3. メニューの Lua Scripting → New Lua Script Window（版によってメニューの場所が違うことがある）で `tss_fbneo_probe.lua` を開いて Run。
4. 1 分ほどで終わる。結果は Lua のコンソールと `tss_fbneo_probe.txt`（FBNeo の作業フォルダ）に出る。

確かめること:

| 項目 | 内容 |
|---|---|
| RAM | `memory.readword` などが big endian で `$100000`〜を読めるか、`writebyte` が効くか、1 フレームで `$10BB0A`（ゲームの処理の回数）が増えるか、64KB を読むのにかかる時間 |
| レジスタ | `memory.getregister("m68000.d0")` 〜 `pc`・`sr`・`sp` の 18 個が返るか、PC が P ROM か BIOS の中、SP が RAM の中か（32 ビット版で 68000 を A68K で動かしていると、getregister が正しい値を返さないことがある） |
| やり取り | LuaSocket（`require "socket"`）が使えるか。名前付きパイプ（`io.open("\\\\.\\pipe\\…")`）で 64KB の RAM とレジスタを送り、返事を受け取るまでの時間（300 フレーム） |
| 入力 | `joypad.get()` の名前（`P2 Up`・`P2 Button A`・`P1 Coin` など）、`joypad.set` で 2P の右が `$10FD9C` に届くか |

FBNeo のソース（luaengine.cpp、cheat.cpp）から分かっていること（2026-12-05 の master）:

- `memory.readbyte` などは 1 つ目の CPU（68000）の番地をそのまま読む（`ReadValueAtHardwareAddress`）。`readword`・`readdword` は 2 つ目の引数を省くと big endian。
- `memory.getregister` は `m68000.d0`〜`d7`・`a0`〜`a7`・`pc`・`sr`・`sp` などを Musashi（`m68k_get_reg`）から読む。
- ソケットは入っていない。Lua（5.1）は FBNeo に組み込まれていて、`require` で C の DLL を読む仕組み（LUA_DL_DLL）はあるが、
  LuaSocket の DLL は別の Lua（lua51.dll）につながるので、ふつうは読めない。そのため名前付きパイプも試す。
- `joypad.set` は呼ぶたびに前の指定を消すので、押すボタンを 1 つの表にまとめて渡す。
