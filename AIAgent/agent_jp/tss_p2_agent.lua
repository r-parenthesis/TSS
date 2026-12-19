-- ============================================================================
-- Twinkle Star Sprites (MAME: twinspri)  2P AI agent template
--
-- 1P vs CPU の対戦で、2P側（CPU）を「人間扱い」に切り替え、
-- このスクリプトの decide() が作る入力で 2P を操作します。
-- 対戦モード（2P に人が参加した対戦）でも、CONFIG.versus = true なら 2P を AI が操作します。
-- CONFIG.side = 1 なら 1P 側を、"both" なら両方を AI が操作します（エージェント同士の対戦。1P と 2P に別の
-- Python（違う版でもよい）をつなぐ）。1P 側の状態は、2P 側と同じ座標（X + $4800）に直して送ります。
--
-- 使い方:
--   1) 先に Python 側を起動:   python3 tss_p2_agent.py
--   2) MAME を起動:            mame twinspri -autoboot_script tss_p2_agent.lua
--   （確認用に自動でコイン投入とスタートをする場合は CONFIG.autostart = true）
--   Python につながらないときは、このファイルの local_decide() で動く。
--
-- 仕組み:
--   自機の物体の +$7A が 1=人間 / 2=CPU を表す。2P の自機は $105900 なので
--   $10597A が 2 になったら 1 に書き換え、以後は 2P のパッド入力で動かす。
--   +$7A はラウンドごとに作り直されるので、毎フレーム監視して書き換える。
-- ============================================================================

local CONFIG = {
  -- 動かし方
  --   "agent"  : 2P（CPU）を人間扱いに切り替え、Python の decide() の入力で動かす（今までどおり）
  --   "record" : 何も操作しない。状態を毎フレーム Python に送るだけ（記録用。人が 1P で CPU と対戦するときなど）
  mode       = "agent",
  versus     = true,   -- true: 対戦モード（2P に人が参加している対戦）でも、2P を AI が操作する。
                       --       2P のパッドの入力は AI の入力で上書きされる（メニューやキャラ選びは 2P のボタンで操作できる）
                       --       false: 対戦モードでは何もしない（2P は人が操作する）
  -- AI が操作する側: 2 = 2P（今までどおり） / 1 = 1P（2P はゲームの CPU のまま） / "both" = 1P と 2P の両方（AI 同士の対戦）
  --   1P 側の Python には、2P 側と同じ形の状態を送る（座標は X + $4800 に直す）。RAM とレジスタはそのまま送り、
  --   最初の M の行で 1P 側だと知らせる（Python 側で 1P と 2P を入れ替えて見る。tss_side.py）
  side       = 2,
  p1_cpu     = false,  -- true: 1P もゲームの CPU に操作させる（AI 対 CPU を放っておいて集めるとき。side が 1 か "both" のときは使わない）
  randomize  = false,  -- true: ラウンドが始まるたびに乱数の位置を変える（記録を集めるとき用）。
                       --       ゲームは入力が同じなら毎回まったく同じに進むので、CPU 対 CPU や AI 対 CPU を
                       --       放っておくと、同じラウンドばかりがくり返し記録される
  autostart  = false,  -- true: コイン投入→1Pスタート→キャラ決定を自動で行う。ゲームオーバーや
                       --       コンティニューの画面でも同じ操作をくり返し、遊び続ける（無人で集めるとき）
  log_file   = nil,    -- 例 "agent_log.txt"。nil ならログを書かない
  log_every  = 60,     -- ログを書く間隔（フレーム）
  result_file = nil,   -- 例 "results.txt"。ラウンドが終わるたびに「フレーム 1P の体力 2P の体力 勝った側（1P / 2P / draw） 決着の種類 経過フレーム」を
                       -- 1 行足す（エージェント同士の対戦で、版を比べるとき用）。結果は MAME の画面の出力にも出す
  -- 止まったときの調べ用の記録（2026-12-13）。1 フレームの中の段階（状態を送る・返事を待つ・入力を出す）を、
  -- 1 フレーム 1 行でファイルに書く。MAME が止まったら、最後の行を見るとどこで止まったかが分かる（README_trace.md）。
  -- nil なら書かない。trace_rotate フレームごとに、それまでの分を「<名前>.old」に移して書き直す（ファイルが大きくならないように）
  trace_file   = "tss_trace.txt",
  trace_rotate = 18000,  -- 18000 フレーム = 約 5 分
  -- ボタンの割り当て（ゲーム側の意味は要確認。A=ショット、B=ボム を想定）
  btn_fire   = "P2 A",
  btn_bomb   = "P2 B",
  btn_fire1  = "P1 A",  -- 1P 側を AI が操作するとき
  btn_bomb1  = "P1 B",
  -- Python との連携
  py_host    = "127.0.0.1",
  py_port    = 5555,   -- AI が操作する側が 1 つ（side = 2 か 1）のときはこのポート。side = "both" のときは 2P 側
  py_port1   = 5556,   -- side = "both" のときの 1P 側のポート
  py_timeout = 0.05,   -- 1 フレームで返事を待つ上限（秒、CPU 時間）。超えたら前回の入力を使う
  py_retry   = 300,    -- つながらないとき、何フレームごとにつなぎ直すか
  -- RAM（$100000-$10FFFF の 64KB）を Python に送る条件。Python 側の先読み（tss_sim.py）に使う
  --   "always" = 毎フレーム（ザコの編隊の先読みに必要） / "boss" = ボス関係の物体がいるフレームだけ / "never"
  send_ram   = "always",
  send_always = true,   -- true: 2P を AI が操作していないとき（練習メニューで 2P を OFF にしたときなど）も、状態を送り続ける（記録用）
  -- パーフェクトのデモ（練習用 ROM で手順を見る）: true にすると、Python から届く「W <番地> <値>」の行で RAM を書き換える
  -- （Python 側は python3 tss_p2_agent.py --rom twinspri.zip --perfect-demo で起動）。
  -- Python が手順のある編隊を順番に 2P 側へ出し（台本の値・自機の位置などを書き換え）、手順どおりに動いて撃つ。
  -- Python は --perfect-demo / --perfect-menu / --practice-1p のときだけ W の行を送るので、ふだんの対戦でも true のままでよい
  -- （false なら W の行は無視する）
  perfect_demo = true,
}

local machine = manager.machine
local cpu     = machine.devices[":maincpu"]
local mem     = cpu.spaces["program"]
local ports   = machine.ioport.ports

-- ---------------------------------------------------------------------------
-- RAM の場所（解析結果）
-- ---------------------------------------------------------------------------
local ADR = {
  p1_obj      = 0x102500,   -- 1P 自機
  p2_obj      = 0x105900,   -- 2P 自機
  p2_shots    = 0x105B00,   -- 2P のショット 4 枠（$100 間隔）
  p2_field    = 0x103400,   -- 2P フィールドの物体 30 枠（$100 間隔）
  p2_side     = 0x109000,   -- 2P 側の構造体（$1000(a6)）
  p2_gauge    = 0x10D088,   -- 溜めゲージ（word。$1000 で 1 段階。A を押している間に増える）
  p2_gaugemax = 0x10D08A,   -- 溜めゲージの上限（word。$1000〜$3000。段階 2/3 を撃つと減る）
  p2_charging = 0x10D084,   -- 溜め撃ちを撃っている最中（byte。0 以外の間は通常ショットも出ない）
  p2_bombs    = 0x10D021,   -- ボムの残り数（byte。ラウンド開始時 2、拾うと増える、最大 8）
  p2_bombing  = 0x10D030,   -- ボムの効果中（byte。0 以外の間はショットも溜め撃ちも出ない）
  p2_bomblock = 0x10D031,   -- ボムを使えない間（byte。0 以外ならボタンを押しても出ない）
  p2_deathhp  = 0x10D288,   -- 次に出る死神の体力（byte。出るたびに +3、上限 100）
  p2_deathtrn = 0x10D28C,   -- 死神の旋回速度（word。1 フレームに回る角度、1 周 = $8000。初期 $40、上限 $180）
  p2_deathspd = 0x10D28E,   -- 死神の移動速度（word。1 フレームに進む量、内部単位。初期 $60、上限 $100）
  -- 死神の速さは 120 フレームごとに 旋回 +6 / 移動 +4、死神が 1 体消えるたびに +12 / +8。
  -- ラウンド開始時にしか戻らないので、次の死神に引き継がれる。
  p2_coin     = 0x105300,   -- 2P 側のコイン（フィールドの枠 31。枠 30 はコインを運んでくる物体）
  -- コイン: +$28 有効 / +$40 状態（2 = 運ばれている、1 = 放されて斜めに動き、壁で跳ね返る。この間だけ取れる。
  --         ほかの値は出てくる途中・消える途中）/ +$65 今の面（0 = 点数、1 = ボム、2 = 星）/
  --         +$63 種類（1 = ボムコイン: 面が 0 と 1 で入れ替わる、0 = 星コイン: 0 と 2）/ +$62 跳ね返った回数
  --         （5 回を超えると跳ね返らずにフィールドの外へ出て消える）/ +$0C, +$0E 1 フレームの移動量（Y, X）
  -- 取ったときの面の効果が出る: ボムの面ならボム +1（最大 8。8 個のときは増えない）、星の面なら泡が外れる。
  p1_joined   = 0x10C0D1,   -- 1P 参加中
  p2_joined   = 0x10D0D1,   -- 2P 参加中
  frame_tab   = 0x040000,   -- 絵の一覧表（当たり判定は各絵の直前 8 バイト）
}
-- 物体の中の値（オフセット）
local OBJ = {
  y = 0x00, x = 0x02, frame = 0x08, flip = 0x21, active = 0x28,
  dx = 0x68, dy = 0x6A,        -- 1 フレームの移動量（ザコ・送られた攻撃）
  ctrl = 0x7A,                 -- 自機: 0=なし 1=人間 2=CPU
  kind = 0x7B,                 -- 1 ザコ 2 泡ザコ 3 オーブ 5 死神 9-12 攻撃 20-23 ボス
  hp = 0x90, harmful = 0x96,   -- harmful: 自機に当たる物体
  slowed = 0x78,               -- 自機: 気絶後で遅くなっている
}
local P2_XOFS   = 0x4800        -- 2P フィールドの X のずれ
local FIELD = { xmin = 0x5000 + P2_XOFS, xmax = 0x8800 + P2_XOFS, ymin = 0x5000, ymax = 0xA000 }

-- 側ごとの場所。1P 側の物体の枠 = 2P − $3400、1P 側の値 = 2P − $1000。
-- xadd: Python へ送る X に足す値（1P 側の X を 2P 側の座標に直す）
local SIDES = {
  [2] = { n = 2, obj = 0x105900, shots = 0x105B00, field = 0x103400, coin = 0x105300, v = 0x10D000,
          joined = 0x10D0D1, xadd = 0, joy = ":edge:joy:JOY2", pre = "P2 " },
  [1] = { n = 1, obj = 0x102500, shots = 0x102700, field = 0x100000, coin = 0x101F00, v = 0x10C000,
          joined = 0x10C0D1, xadd = P2_XOFS, joy = ":edge:joy:JOY1", pre = "P1 " },
}
-- 側ごとの値の中の場所（ADR の p2_* − $10D000）
local SV = { gauge = 0x088, gaugemax = 0x08A, charging = 0x084, bombs = 0x021, bombing = 0x030, bomblock = 0x031,
             deathhp = 0x288, deathtrn = 0x28C, deathspd = 0x28E }
-- 座標: 128 = 1 ドット。Y は上が大きい。

-- ---------------------------------------------------------------------------
-- 読み書きの小道具
-- ---------------------------------------------------------------------------
local function u8(a)  return mem:read_u8(a)  end
local function u16(a) return mem:read_u16(a) end

-- ---------------------------------------------------------------------------
-- ゲーム内時間（ゲームの処理の回数）を、999.98 秒を超えても数える
--   ゲームは対戦中、処理のたびに $10BB0A に 1 を足し（P ROM $017912 の addq.w）、59999（999.98 秒）を超えたら 59999 に
--   戻す（$01791E）。上限の後も「60000 を書く → 59999 に戻す」の書き込みは処理のたびに続くので、$10BB0A への書き込みのうち
--   「前の値 + 1」になったものを数えれば、処理の回数を上限なしで数えられる（ラウンドの始めの 0 クリア $016E2A や、59999 に
--   戻す書き込みは数えない）。処理落ちのフレームや止まっている間は書き込みがないので、数えない。
--   TICK.n は Lua を動かしてからの通算（ラウンドの始めに戻らない）。Python へは S の行の最後（22 番目）で送る。
--   書き込みの監視（install_write_tap）が使えない MAME では、上限までは $10BB0A の差、上限の後はフレーム数で数える（おおよそ）
-- ---------------------------------------------------------------------------
local TIMER, TIMER_CAP = 0x10BB0A, 59999
local TICK = { n = 0, last = nil, tap = nil, prev_c = nil, prev_n = 0, checked = 0, mismatch = 0, approx = false }
do
  TICK.last = mem:read_u16(TIMER)
  local ok, h = pcall(function()
    return mem:install_write_tap(TIMER, TIMER + 1, "tss_ticks", function(offset, data, mask)
      if (mask & 0xFFFF) ~= 0xFFFF then return end            -- ワードの書き込みだけを見る（ゲームはワードで書く）
      local v = data & 0xFFFF
      if TICK.last ~= nil and v == ((TICK.last + 1) & 0xFFFF) then TICK.n = TICK.n + 1 end
      TICK.last = v
    end)
  end)
  if ok and h then
    TICK.tap = h                                                 -- 参照を持っていないと監視が外れる
  else
    TICK.approx = true
    print("[time] この MAME では $10BB0A への書き込みを監視できません。ゲーム内時間は、999.98 秒の後はフレーム数で数えます（おおよそ）")
  end
end
-- 毎フレームの始めに呼ぶ。監視できないときはここで数える。監視しているときは、上限の前のフレームで、数えた数が
-- $10BB0A の差と同じかを確かめる（違ったフレームの数を TICK.mismatch に数え、ラウンドの終わりに出す）
local function tick_frame()
  local c, p = mem:read_u16(TIMER), TICK.prev_c
  if p ~= nil then
    local d = (c - p) & 0xFFFF
    if TICK.tap then
      if c < TIMER_CAP and p < TIMER_CAP and d <= 8 then
        TICK.checked = TICK.checked + 1
        if TICK.n - TICK.prev_n ~= d then TICK.mismatch = TICK.mismatch + 1 end
      end
    elseif c == TIMER_CAP and p == TIMER_CAP then
      TICK.n = TICK.n + 1
    elseif d <= 8 then
      TICK.n = TICK.n + d
    end
  end
  TICK.prev_c, TICK.prev_n = c, TICK.n
end
-- 結果の行に添える説明（ゲームの時計が上限で止まった・数え方がおおよそ・確かめで合わなかった）
local function tick_note()
  local t = {}
  if mem:read_u16(TIMER) == TIMER_CAP then t[#t + 1] = "the game's clock stopped at 999.98 s" end
  if TICK.approx then t[#t + 1] = "approx.: frames counted after 999.98 s" end
  if TICK.mismatch > 0 then t[#t + 1] = string.format("tick check: %d of %d frames differ", TICK.mismatch, TICK.checked) end
  return #t > 0 and ("  [" .. table.concat(t, "; ") .. "]") or ""
end
local function s16(a) local v = mem:read_u16(a); if v >= 0x8000 then v = v - 0x10000 end; return v end
local function u32(a) return mem:read_u32(a) end

-- リプレイ（MAME の -record で記録するとき）: MAME の .inp には、パッドの入力（この Lua が出した入力も）が入るが、
-- この Lua が RAM に書いた値（CPU から人間扱いへの切り替え、乱数の位置、W の行）は入らない。それがないと再生が
-- ずれるので、書いた値を「フレーム 番地 値」の行で、.inp と同じフォルダーの「<名前>.inp.ram」に書く。
-- 再生は tss_replay.lua（README_replay.md）
local replay_log = nil
do
  local ok, rec = pcall(function() return manager.options.entries["record"]:value() end)
  if ok and rec and rec ~= "" then
    local dir = manager.options.entries["input_directory"]:value()
    local path = dir .. "/" .. rec .. ".ram"
    replay_log = io.open(path, "w")
    if replay_log then
      replay_log:write("# tss_p2_agent.lua RAM writes for " .. rec .. " (frame address value)\n")
      replay_log:flush()
      print("[agent] replay: recording RAM writes to " .. path)
    else
      print("[agent] replay: WARNING: cannot open " .. path)
    end
  end
end
local function wr8(a, v)
  mem:write_u8(a, v)
  if replay_log then
    replay_log:write(string.format("%d %d %d\n", machine.screens[":screen"]:frame_number(), a, v))
    replay_log:flush()
  end
end

-- 絵の当たり判定の箱（物体の位置からの相対値。なければ nil）
local function hitbox(obj)
  local fid = u16(obj + OBJ.frame)
  local p = u32(ADR.frame_tab + fid)
  if p == 0 then return nil end
  local f2, f4, f6, f8 = s16(p - 2), s16(p - 4), s16(p - 6), s16(p - 8)
  if f2 == 0 and f4 == 0 and f6 == 0 and f8 == 0 then return nil end
  local y1, y2 = -f2, -f6
  local x1, x2
  if u8(obj + OBJ.flip) >= 0x80 then x1, x2 = -f8, -f4 else x1, x2 = f4, f8 end
  return { ylo = math.min(y1, y2), yhi = math.max(y1, y2), xlo = math.min(x1, x2), xhi = math.max(x1, x2) }
end

-- ---------------------------------------------------------------------------
-- 状態の読み取り
-- ---------------------------------------------------------------------------
-- ボス関係の物体（種類 20〜23）は、記録された移動量（+$68 / +$6A）が実際の動きと合わないことがある
-- （ボスに付いて動く物体など）ので、前のフレームの位置との差から移動量を求める。
-- 側ごとに sd.prev_pos（枠の番号 -> { x, y, kind }）と sd.prev_frame を持つ

local function read_state(sd)
  sd = sd or SIDES[2]
  local me, v = sd.obj, sd.v
  local function vx(x) return (x + sd.xadd) & 0xFFFF end     -- 2P 側の座標に直す
  local s = {
    frame   = machine.screens[":screen"]:frame_number(),
    active  = u8(me + OBJ.active) ~= 0,
    ctrl    = u8(me + OBJ.ctrl),
    x       = vx(u16(me + OBJ.x)),
    y       = u16(me + OBJ.y),
    slowed  = u8(me + OBJ.slowed) ~= 0,
    shots   = 0,
    gauge     = u16(v + SV.gauge),
    gauge_max = u16(v + SV.gaugemax),
    charging  = u8(v + SV.charging) ~= 0,
    bombs     = u8(v + SV.bombs),
    bombing   = u8(v + SV.bombing) ~= 0,
    bomb_lock = u8(v + SV.bomblock) ~= 0,
    objects = {},
  }
  s.level     = s.gauge // 0x1000       -- 今 A を放したときの段階（0〜3。0 なら溜め撃ちは出ない）
  s.level_max = s.gauge_max // 0x1000   -- 今溜められる最大の段階
  for i = 0, 3 do
    local o = sd.shots + i * 0x100
    if u8(o + OBJ.active) ~= 0 and u8(o + 0x68) ~= 0 then s.shots = s.shots + 1 end
  end
  s.death_turn  = u16(v + SV.deathtrn)
  s.death_speed = u16(v + SV.deathspd)
  local prev_pos, prev_frame = sd.prev_pos or {}, sd.prev_frame or -1
  for i = 0, 29 do
    local o = sd.field + i * 0x100
    if u8(o + OBJ.active) ~= 0 then
      local kind = u8(o + OBJ.kind)
      local has_vel = (kind >= 1 and kind <= 3) or (kind >= 9 and kind <= 12)
      local dx, dy, heading, dtimer = 0, 0, 0, 0
      local x, y = vx(u16(o + OBJ.x)), u16(o + OBJ.y)
      -- 1P 側へ飛んでくる途中のエキストラアタック（種類 12、+$90 = 1）は、目標の X +$4A を中心に折り返す
      -- （1P へは右から、2P へは左から入ってくるため。Python 側の tss_side.py と同じ）
      local mirror = sd.xadd ~= 0 and kind == 12 and u8(o + 0x90) == 1 and u16(o + 0x4A) ~= 0
      if mirror then x = (2 * u16(o + 0x4A) + sd.xadd - u16(o + OBJ.x)) & 0xFFFF end
      if kind >= 20 and kind <= 23 then
        local p = (s.frame == prev_frame + 1) and prev_pos[i] or nil
        if p and p.kind == kind then
          dx = ((x - p.x + 0x8000) & 0xFFFF) - 0x8000
          dy = ((y - p.y + 0x8000) & 0xFFFF) - 0x8000
        end
      elseif has_vel then
        dx, dy = s16(o + OBJ.dx), s16(o + OBJ.dy)
        if mirror then dx = -dx end
      elseif kind == 5 then
        -- 死神: 向き +$D4（1 周 = $8000、0 = 右、反時計回り）と移動速度から 1 フレームの移動量を計算
        heading = u16(o + 0xD4)
        dtimer  = u16(o + 0x6C)   -- 120 フレームの時計（0 になると速さが上がり、119 に戻る）
        local a = heading * 2 * math.pi / 0x8000
        dx = math.floor(s.death_speed * math.cos(a) + 0.5)
        dy = math.floor(s.death_speed * math.sin(a) + 0.5)
      end
      table.insert(s.objects, {
        addr    = o,
        slot    = i,
        kind    = kind,
        x       = x,
        y       = y,
        dx      = dx,
        dy      = dy,
        heading = heading,
        dtimer  = dtimer,
        hp      = u8(o + OBJ.hp),
        harmful = u8(o + OBJ.harmful) ~= 0,
        box     = hitbox(o),
      })
    end
  end
  -- 次のフレームのために、ボス関係の物体の位置を覚えておく
  prev_pos = {}
  sd.prev_pos, sd.prev_frame = prev_pos, s.frame
  for _, o in ipairs(s.objects) do
    if o.kind >= 20 and o.kind <= 23 then prev_pos[o.slot] = { x = o.x, y = o.y, kind = o.kind } end
  end
  -- ボス（2P 側のフィールドの種類 20 の物体が本体。体力は +$90）
  --   送られてくる途中は体力 0、2P 側に着くと体力が入り、倒されると 0 に戻って落ちていく。
  s.boss = nil
  for _, o in ipairs(s.objects) do
    if o.kind == 20 then
      s.boss = { x = o.x, y = o.y, dx = o.dx, dy = o.dy, hp = o.hp, state = u8(o.addr + 0x40), box = o.box }
      break
    end
  end
  -- ボスの弾（種類 22 = ボムで消える、種類 23 = ボムで消えない）
  s.boss_shots = {}
  for _, o in ipairs(s.objects) do
    if o.kind == 22 or o.kind == 23 then
      table.insert(s.boss_shots, { x = o.x, y = o.y, dx = o.dx, dy = o.dy, bombable = (o.kind == 22), box = o.box })
    end
  end
  -- 死神（2P 側のフィールドの種類 5 の物体。体力は +$90）
  --   画面の上から入ってきて、フィールドの外まで動き回る。複数いることもあるので一覧にする。
  --   2P の自機の方向（32 方向に丸めた向き）へ、毎フレーム death_turn ずつ向きを変えながら進む。
  s.deaths = {}
  for _, o in ipairs(s.objects) do
    if o.kind == 5 then
      table.insert(s.deaths, { x = o.x, y = o.y, hp = o.hp, dx = o.dx, dy = o.dy, heading = o.heading, box = o.box })
    end
  end
  s.death_next_hp = u8(v + SV.deathhp)
  -- コイン
  local c = sd.coin
  if u8(c + OBJ.active) ~= 0 then
    s.coin = { x = vx(u16(c + OBJ.x)), y = u16(c + OBJ.y), dy = s16(c + 0x0C), dx = s16(c + 0x0E),
               state = u8(c + 0x40), face = u8(c + 0x65), type = u8(c + 0x63), bounces = u8(c + 0x62) }
  end
  return s
end

-- ---------------------------------------------------------------------------
-- 判断（ここを書き換えてエージェントを作る）
--   戻り値: { up=, down=, left=, right=, fire=, bomb= }（true/false）
-- ---------------------------------------------------------------------------
local fire_timer = 0
local function local_decide(s)
  local a = { up = false, down = false, left = false, right = false, fire = false, bomb = false }

  -- 例1: 近くの危険な物体から離れる（8 フレーム先の位置で判定）
  local danger_r = 24 * 128
  local px, py = s.x, s.y
  local ax, ay = 0, 0
  for _, o in ipairs(s.objects) do
    if o.harmful then
      local fx, fy = o.x + o.dx * 8, o.y + o.dy * 8
      local ddx, ddy = px - fx, py - fy
      if math.abs(ddx) < danger_r and math.abs(ddy) < danger_r then
        ax = ax + (ddx >= 0 and 1 or -1)
        ay = ay + (ddy >= 0 and 1 or -1)
      end
    end
  end
  if ax ~= 0 or ay ~= 0 then
    a.right, a.left = ax > 0, ax < 0
    a.up,    a.down = ay > 0, ay < 0
  else
    -- 例2: 自分より上にいる一番近いザコの真下へ行く
    local best, bd = nil, nil
    for _, o in ipairs(s.objects) do
      if (o.kind == 1 or o.kind == 2) and o.y > py and o.hp > 0 then
        local d = math.abs(o.x - px)
        if not bd or d < bd then best, bd = o, d end
      end
    end
    if best then
      local tx = best.x
      if tx > px + 256 then a.right = true elseif tx < px - 256 then a.left = true end
    end
  end

  -- 例3: 一定間隔で撃つ（押しっぱなしにすると溜め撃ちになるので、押して離す）
  fire_timer = fire_timer + 1
  a.fire = (fire_timer % 6) < 3
  return a
end

-- ---------------------------------------------------------------------------
-- Python との連携
--   送信（1 フレームに 1 回、行の並び）:
--     S <frame> <x> <y> <slowed 0/1> <shots> <物体の数> <gauge> <gauge_max> <charging 0/1>
--       <bombs> <bombing 0/1> <bomb_lock 0/1> <boss 0/1> <boss_x> <boss_y> <boss_hp> <boss_state>
--       （ボスがいないときは boss=0、残りの 4 つは 0）
--       <death_next_hp> <death_turn> <death_speed>
--     死神そのものは O 行に kind=5 として入る（位置と体力 hp）。
--     O <kind> <x> <y> <dx> <dy> <hp> <harmful 0/1> <ylo> <yhi> <xlo> <xhi> <heading> <dtimer> <slot>
--       （物体の数だけ。箱がなければ 4 つとも -。heading と dtimer は死神（kind 5）の向きと
--        120 フレームの時計、それ以外は 0）
--       slot: 2P 側のフィールドの枠の番号（0〜29）
--       dx, dy: ザコ・攻撃は物体に記録された移動量、死神は向きと速さから計算した値、
--               ボス関係（kind 20〜23）は前のフレームとの位置の差（出た最初のフレームは 0）
--     K <x> <y> <dx> <dy> <state> <face> <type> <bounces>
--                （コインがあるときだけ。state 1 = 取れる（斜めに動いて跳ね返る）、2 = 運ばれている。
--                 face 0 点数 / 1 ボム / 2 星。type 1 = ボムコイン（面 0 と 1 が入れ替わる）、0 = 星コイン（0 と 2））
--     R 65536    （CONFIG.send_ram の条件のとき。この行の直後に RAM $100000-$10FFFF の 64KB をそのまま送る）
--     C <d0> .. <d7> <a0> .. <a6> <sp> <sr> <pc>
--                （R と同じとき。その瞬間の 68000 のレジスタ 18 個。Python の GameSim.predict_run が
--                 ゲームの主な流れを、止まった場所からそのまま続けるのに使う）
--     E
--   受信: A <bits> <frame>   bits: 1=上 2=下 4=左 8=右 16=ショット 32=ボム
--         W <番地> <値>       CONFIG.perfect_demo が true のときだけ、その番地に 1 バイト書く（A の行より前に来る）
--         frame: どの S の行（そのフレームの番号）への返事か。省略すると今のフレームへの返事とみなす
--         A の行の 3 つ目の数（省略できる）: 次のフレームに押すと見込む入力。次のフレームへの返事が py_timeout までに
--         来なかったとき、前の入力の代わりに使う（2026-12-09）
--   数値はすべて 10 進。座標は内部単位（128 = 1 ドット、Y は上が大きい）。
-- ---------------------------------------------------------------------------
-- ---------------------------------------------------------------------------
-- 止まったときの調べ用の記録（CONFIG.trace_file。README_trace.md）
--   1 フレーム 1 行。行の始めは「<フレーム> +<前のフレームからの ms>」、600 フレームごとに「@<時刻>」を添える。
--   そのあとに、段階ごとの印を順に足す:
--     c / c+ / c-  Python につなぎに行く / つながった / つながらなかった
--     s            状態を読んで、送る形にし終えた
--     w            送り始める（ここで止まっていれば、ソケットへの書き込みが返ってこなかった）
--     W<ms> / Wx   送り終えた（かかった ms）/ 送れなかった
--     r<ms>        返事が来た（待った ms）
--     t<ms> / th   返事が py_timeout までに来なかった / そのとき「次のフレームの入力」を使った
--     x            記録だけのとき（返事を待たない）
--     a            入力を出し終えた
--     e<ms>        このフレームの Lua の処理が終わった（かかった ms）
--   side = "both" のときは、側ごとの印の前に 1P / 2P を付ける。
--   「e」で終わった行が最後なら、Lua の処理は終わっていて、その後の MAME の中（エミュレーションや描画）で止まった。
--   ファイルはバッファーを使わずに書く（MAME を強制的に閉じても、書いた分が残るように）。
--   ms は os.clock の差（Windows では経過時間、Linux では CPU 時間）
-- ---------------------------------------------------------------------------
local TRACE = { f = nil, n = 0, t_prev = nil, t_begin = 0 }
local function trace_open()
  if not CONFIG.trace_file then return end
  TRACE.f = io.open(CONFIG.trace_file, "w")
  if TRACE.f then
    TRACE.f:setvbuf("no")
    TRACE.f:write("# tss_p2_agent.lua trace, started " .. os.date("%Y-%m-%d %H:%M:%S"))
  else
    print("[agent] trace: WARNING: cannot open " .. CONFIG.trace_file)
  end
end
trace_open()
if TRACE.f then print("[agent] trace: writing to " .. CONFIG.trace_file) end
local function tr(s) if TRACE.f then TRACE.f:write(s) end end
local function ms_since(t0) return math.floor((os.clock() - t0) * 1000 + 0.5) end
local function trace_begin(frame)
  if not TRACE.f then return end
  TRACE.n = TRACE.n + 1
  if CONFIG.trace_rotate and TRACE.n % CONFIG.trace_rotate == 0 then
    local old = CONFIG.trace_file .. ".old"
    TRACE.f:close(); TRACE.f = nil
    os.remove(old); os.rename(CONFIG.trace_file, old)
    trace_open()
    if not TRACE.f then return end
  end
  local now = os.clock()
  local dt = TRACE.t_prev and math.floor((now - TRACE.t_prev) * 1000 + 0.5) or 0
  TRACE.t_prev, TRACE.t_begin = now, now
  TRACE.f:write(string.format("\n%d +%d%s", frame, dt, (TRACE.n % 600 == 1) and (" @" .. os.date("%H:%M:%S")) or ""))
end
local function trace_end() tr(" e" .. ms_since(TRACE.t_begin)) end

-- Python とのつながりは、AI が操作する側ごとに 1 つ（new_conn）。
--   最初に「M <mode> <p1_cpu 0/1> <perfect_demo 0/1> <side>」を送る。side = 1 なら、Python は届いた RAM とレジスタの
--   1P と 2P を入れ替えて見る（古い版の Python は side を読まないので、1P 側には tss_side_proxy.py を間に入れる）
local function new_conn(port, sd)
  return { port = port, sd = sd, sock = nil, ok = false, retry = 0, rbuf = "", last = {}, nxt = nil,
           -- late: このフレームへの返事が py_timeout までに来なかった回数。
           -- hinted: そのうち、前のフレームへの返事に付いていた「次のフレームの入力」を使った回数
           stats = { replies = 0, late = 0, hinted = 0 } }
end

local function connect(c)
  tr(" c")
  c.sock = emu.file("rw")
  local err = c.sock:open("socket." .. CONFIG.py_host .. ":" .. c.port)
  c.ok = (err == nil)
  tr(c.ok and "+" or "-")
  if c.ok then
    c.rbuf = ""; print(string.format("[agent] %dP: connected to Python (port %d)", c.sd.n, c.port))
    pcall(function() c.sock:write(string.format("M %s %d %d %d\n", CONFIG.mode,
                                                  (CONFIG.p1_cpu and c.sd.n == 2) and 1 or 0,
                                                  CONFIG.perfect_demo and 1 or 0, c.sd.n)) end)
  else
    c.sock = nil
  end
end

local REG_NAMES = { "D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7",
                    "A0", "A1", "A2", "A3", "A4", "A5", "A6", "SP", "SR", "CURPC" }

local function encode(s)
  local b = s.boss
  local t = { string.format("S %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d", s.frame, s.x, s.y, s.slowed and 1 or 0, s.shots, #s.objects,
                            s.gauge, s.gauge_max, s.charging and 1 or 0,
                            s.bombs, s.bombing and 1 or 0, s.bomb_lock and 1 or 0,
                            b and 1 or 0, b and b.x or 0, b and b.y or 0, b and b.hp or 0, b and b.state or 0,
                            s.death_next_hp, s.death_turn, s.death_speed, TICK.n) }
  for _, o in ipairs(s.objects) do
    local b = o.box
    t[#t + 1] = string.format("O %d %d %d %d %d %d %d %s %s %s %s %d %d %d", o.kind, o.x, o.y, o.dx, o.dy, o.hp, o.harmful and 1 or 0,
      b and b.ylo or "-", b and b.yhi or "-", b and b.xlo or "-", b and b.xhi or "-", o.heading, o.dtimer, o.slot)
  end
  local c = s.coin
  if c then
    t[#t + 1] = string.format("K %d %d %d %d %d %d %d %d", c.x, c.y, c.dx, c.dy, c.state, c.face, c.type, c.bounces)
  end
  local send = CONFIG.send_ram == "always"
  if CONFIG.send_ram == "boss" then
    for _, o in ipairs(s.objects) do
      if o.kind >= 20 and o.kind <= 23 then send = true; break end
    end
  end
  local msg = table.concat(t, "\n") .. "\n"
  if send then
    -- R <バイト数> の行の直後に、RAM をそのままのバイト列で続ける
    msg = msg .. "R 65536\n" .. mem:read_range(0x100000, 0x10FFFF, 8)
    local st, r = cpu.state, {}
    for i, n in ipairs(REG_NAMES) do r[i] = string.format("%d", st[n].value & 0xFFFFFFFF) end
    msg = msg .. "C " .. table.concat(r, " ") .. "\n"
  end
  return msg .. "E\n"
end

local function decode(bits)
  return { up = bits & 1 ~= 0, down = bits & 2 ~= 0, left = bits & 4 ~= 0, right = bits & 8 ~= 0,
           fire = bits & 16 ~= 0, bomb = bits & 32 ~= 0 }
end

-- 届いた行を読む。W の行は書き換え、A の行は c.last に入れる。今のフレーム（frame）への返事があれば true。
-- A の行の 3 つ目の数（あれば）は、Python が見込む次のフレームの入力。c.nxt に入れ、次のフレームへの返事が遅れたときに使う
local function read_replies(c, frame)
  local got_now = false
  while true do
    local nl = c.rbuf:find("\n")
    if not nl then break end
    local line = c.rbuf:sub(1, nl - 1); c.rbuf = c.rbuf:sub(nl + 1)
    local wa, wv = line:match("^W%s+(%d+)%s+(%d+)")
    if wa and CONFIG.perfect_demo then
      wr8(tonumber(wa), tonumber(wv))      -- パーフェクトのデモ: 編隊を出すための書き換え
    end
    local bits, fr, nx = line:match("^A%s+(%d+)%s*(%d*)%s*(%d*)")
    bits, fr, nx = tonumber(bits), tonumber(fr), tonumber(nx)
    if bits and frame then
      c.last = decode(bits)
      c.nxt = (fr and nx) and { frame = fr + 1, a = decode(nx) } or nil
      c.stats.replies = c.stats.replies + 1
      if fr == nil or fr == frame then got_now = true end
    end
  end
  return got_now
end

local function ensure_conn(c)
  if not c.ok then
    c.retry = c.retry - 1
    if c.retry <= 0 then c.retry = CONFIG.py_retry; connect(c) end
  end
  return c.ok
end

-- 送る（止まったときの調べ用の記録に、送る前と後の印を書く）
local function sock_send(c, msg)
  tr(" s w")
  local t0 = os.clock()
  local ok = pcall(function() c.sock:write(msg) end)
  tr(ok and (" W" .. ms_since(t0)) or " Wx")
  return ok
end

local function remote_decide(c, s)
  if not ensure_conn(c) then return local_decide(s) end
  local ok = sock_send(c, encode(s))
  if not ok then c.ok = false; return local_decide(s) end
  -- 返事は「A <bits> <frame> [<次のフレームの bits>]」。遅れて届いた古い返事も含め、届いている返事をすべて読み、
  -- いちばん新しいものを使う。このフレームへの返事が来たらすぐ戻る。py_timeout を過ぎたら、いちばん新しい返事が
  -- 前のフレームへのもので、次のフレームの入力が付いていればそれを、なければいちばん新しい返事のまま進む
  -- （遅れた返事を 1 フレームに 1 つずつ使うと、遅れがずっと残るため）。
  local t0 = os.clock()
  while true do
    local d = c.sock:read(4096)
    if d and #d > 0 then c.rbuf = c.rbuf .. d end
    if read_replies(c, s.frame) then tr(" r" .. ms_since(t0)); return c.last end
    if os.clock() - t0 > CONFIG.py_timeout then
      c.stats.late = c.stats.late + 1
      tr(" t" .. ms_since(t0))
      if c.nxt and c.nxt.frame == s.frame then
        c.stats.hinted = c.stats.hinted + 1
        tr(" th")
        return c.nxt.a
      end
      return c.last
    end
  end
end

-- AI が操作していないとき（記録用）: 状態を送るだけで、返事は待たない（返事を待つと、Python が先読みする間
-- ゲームが遅くなるため）。先頭に「X」の行を付け、Python には考えずに記録だけするよう知らせる。届いている W の行は書き換える
local function send_only(c, s)
  if not ensure_conn(c) then return end
  local ok = sock_send(c, "X\n" .. encode(s))
  if not ok then c.ok = false; return end
  tr(" x")
  local d = c.sock:read(4096)
  if d and #d > 0 then c.rbuf = c.rbuf .. d end
  read_replies(c, nil)
end

-- ---------------------------------------------------------------------------
-- 入力の出力
-- ---------------------------------------------------------------------------
local function apply(sd, a)
  local port = ports[sd.joy]
  local function set(field, v)
    local f = port and port.fields[field]
    if f then f:set_value(v and 1 or 0) end
  end
  set(sd.pre .. "Up", a.up); set(sd.pre .. "Down", a.down); set(sd.pre .. "Left", a.left); set(sd.pre .. "Right", a.right)
  if sd.n == 2 then
    set(CONFIG.btn_fire, a.fire); set(CONFIG.btn_bomb, a.bomb)
  else
    set(CONFIG.btn_fire1, a.fire); set(CONFIG.btn_bomb1, a.bomb)
  end
end
local function release_all(sd) apply(sd, {}) end

-- ---------------------------------------------------------------------------
-- 自動スタート（1P 側）
--   対戦していない間（1P の自機がいない間）のフレームを数え、600 フレーム目にコイン、700 フレーム目にスタート、
--   その後 A を時々押す（キャラ決定・会話の早送り・コンティニュー）。対戦が始まると数え直す。
-- ---------------------------------------------------------------------------
local idle_f = 0
local function autostart(in_game)
  if in_game then idle_f = 0 else idle_f = idle_f + 1 end
  local f = idle_f
  ports[":AUDIO_COIN"].fields["Coin 1"]:set_value((f >= 600 and f < 606) and 1 or 0)
  ports[":edge:joy:START"].fields["1 Player Start"]:set_value((f >= 700 and f < 706) and 1 or 0)
  if not (in_game and not CONFIG.p1_cpu) then
    ports[":edge:joy:JOY1"].fields["P1 A"]:set_value((f > 760 and (f % 40) < 4) and 1 or 0)
  end
  if f > 3000 then idle_f = 500 end     -- 長く始まらないときは、もう一度コインから
end

-- ---------------------------------------------------------------------------
-- 毎フレームの処理
-- ---------------------------------------------------------------------------
local log = CONFIG.log_file and io.open(CONFIG.log_file, "w") or nil
local taken = 0

-- ラウンドの始めに乱数の位置を変える（CONFIG.randomize）
--   $10B924: 毎フレーム 1 つ進む乱数の位置。$10C012/$10D012・$10C013/$10D013: 編隊・警告の乱数の位置
--   （ゲームはラウンドの始めに 1P と 2P に同じ値を入れるので、両方に同じ値を書く）
math.randomseed(os.time() + CONFIG.py_port)
local was_in_round = false
local function randomize_round()
  local in_round = u8(ADR.p1_obj + OBJ.active) ~= 0 and u8(ADR.p2_obj + OBJ.active) ~= 0
  if in_round and not was_in_round then
    wr8(0x10B924, math.random(0, 255))
    local a, b = math.random(0, 255), math.random(0, 255)
    wr8(0x10C012, a); wr8(0x10D012, a)
    wr8(0x10C013, b); wr8(0x10D013, b)
  end
  was_in_round = in_round
end

-- AI が操作する側と、それぞれの Python へのつながり
local ACTIVE = {}
if CONFIG.side == "both" then
  ACTIVE = { { sd = SIDES[1], conn = new_conn(CONFIG.py_port1, SIDES[1]) },
             { sd = SIDES[2], conn = new_conn(CONFIG.py_port, SIDES[2]) } }
elseif CONFIG.side == 1 then
  ACTIVE = { { sd = SIDES[1], conn = new_conn(CONFIG.py_port, SIDES[1]) } }
else
  ACTIVE = { { sd = SIDES[2], conn = new_conn(CONFIG.py_port, SIDES[2]) } }
end
local p1_cpu = CONFIG.p1_cpu and CONFIG.side ~= 1 and CONFIG.side ~= "both"
if CONFIG.p1_cpu and not p1_cpu then print("[agent] CONFIG.p1_cpu は、1P 側を AI が操作するので使いません") end

-- ラウンドの結果（体力 $10C014 / $10D014 は、ラウンドの終わりに 0 になった側の負け）
-- 決着の種類（$10BB04: 0 NORMAL / 1 REVERSE / 2 EXTRA / 3 BOSS / 4 DEATH / 6 DOUBLE K.O.。最上位ビットは、当たった物体の
-- +$6A が 0 以外の印）。体力が 0 になったフレームに書かれ、次の決着まで残る（ラウンドの始めには戻らない）ので、
-- ラウンドの終わりに読む。経過時間は、ラウンドの始め（両方の自機が出たとき）から体力が 0 になったときまでの、ゲーム内の時間
-- （ゲームの処理の回数 TICK.n の差。処理落ちのフレームや、止まっている間は数えない。999.98 秒を超えても数える）。秒は 60 フレーム = 1 秒
local KO_NAMES = { [0] = "NORMAL ATTACK K.O.", [1] = "REVERSE ATTACK K.O.", [2] = "EXTRA ATTACK K.O.", [3] = "BOSS ATTACK K.O.",
                   [4] = "DEATH K.O.", [6] = "DOUBLE K.O." }
local res = { inr = false, t = 0, c0 = 0, tko = nil, l1 = 0, l2 = 0, n = { ["1P"] = 0, ["2P"] = 0, draw = 0 } }
local function track_round()
  local inr = u8(ADR.p1_obj + OBJ.active) ~= 0 and u8(ADR.p2_obj + OBJ.active) ~= 0
  if inr then
    res.l1, res.l2 = u8(0x10C014), u8(0x10D014)
    res.t = res.t + 1
    local c = TICK.n                         -- ゲームの処理の回数
    if res.t == 1 then res.c0 = c end
    if not res.tko and (res.l1 == 0 or res.l2 == 0) then res.tko = c - res.c0 end
  elseif res.inr and res.t >= 600 then     -- 起動時の RAM の検査（短い）は数えない
    local w = (res.l1 == 0 and res.l2 > 0) and "2P" or ((res.l2 == 0 and res.l1 > 0) and "1P" or "draw")
    res.n[w] = res.n[w] + 1
    local fr = machine.screens[":screen"]:frame_number()
    local ko = u8(0x10BB04) & 0x7F
    local kname = KO_NAMES[ko] or string.format("K.O. type %d", ko)
    local t = res.tko or (TICK.n - res.c0)
    print(string.format("[agent] round over at frame %d: 1P life %d, 2P life %d -> %s, %s, in-game time %d frames = %.2f s  (1P %d / 2P %d / draw %d)%s",
                        fr, res.l1, res.l2, w, kname, t, t / 60, res.n["1P"], res.n["2P"], res.n.draw, tick_note()))
    if CONFIG.result_file then
      local f = io.open(CONFIG.result_file, "a")
      if f then f:write(string.format("%d %d %d %s %d %d\n", fr, res.l1, res.l2, w, ko, t)); f:close() end
    end
  end
  if not inr then res.t, res.tko = 0, nil end
  res.inr = inr
end

emu.register_frame_done(function()
  trace_begin(machine.screens[":screen"]:frame_number())
  tick_frame()
  local p1 = ADR.p1_obj
  local in_game = u8(p1 + OBJ.active) ~= 0
  track_round()
  if CONFIG.randomize then randomize_round() end
  if CONFIG.autostart then autostart(in_game) end

  -- 1P をゲームの CPU に操作させる（起動時の RAM 検査を壊さないよう、自機が有効なときだけ書き換える）
  if p1_cpu and in_game and u8(p1 + OBJ.ctrl) == 1 then
    wr8(p1 + OBJ.ctrl, 2)
  end

  for _, act in ipairs(ACTIVE) do
    local sd, c = act.sd, act.conn
    local me = sd.obj
    if #ACTIVE > 1 then tr(" " .. sd.n .. "P") end
    if CONFIG.mode == "record" then
      -- 記録だけ: 対戦中は毎フレーム状態を送る（返事は使わない）
      if in_game and u8(me + OBJ.active) ~= 0 then remote_decide(c, read_state(sd)) end
    else
      -- 起動時の RAM 検査を壊さないよう、自機が有効で CPU のときだけ書き換える
      if u8(me + OBJ.active) ~= 0 and u8(me + OBJ.ctrl) == 2 then
        wr8(me + OBJ.ctrl, 1)          -- CPU → 人間扱い
        taken = taken + 1
      end

      -- 人間扱い（CPU から切り替えた、または人が参加している）のとき AI が操作する。
      -- 2P に人が参加している対戦モード（$10D0D1 が 0 以外）は、2P 側は CONFIG.versus が true のときだけ
      if u8(me + OBJ.active) ~= 0 and u8(me + OBJ.ctrl) == 1 and (sd.n == 1 or u8(sd.joined) == 0 or CONFIG.versus) then
        local s = read_state(sd)
        local a = remote_decide(c, s)
        apply(sd, a)
        tr(" a")
        if log and s.frame % CONFIG.log_every == 0 then
          log:write(string.format("%dP f=%d x=%04x y=%04x slowed=%s shots=%d gauge=%04x/%04x charging=%s bombs=%d bombing=%s boss=%s bshots=%d deaths=%d objs=%d in=%s%s%s%s%s%s late=%d hinted=%d\n",
            sd.n, s.frame, s.x, s.y, tostring(s.slowed), s.shots, s.gauge, s.gauge_max, tostring(s.charging), s.bombs, tostring(s.bombing),
            s.boss and string.format("%04x,%04x,hp%d", s.boss.x, s.boss.y, s.boss.hp) or "-", #s.boss_shots, #s.deaths, #s.objects,
            a.up and "U" or "-", a.down and "D" or "-", a.left and "L" or "-", a.right and "R" or "-",
            a.fire and "F" or "-", a.bomb and "B" or "-", c.stats.late, c.stats.hinted))
          log:flush()
        end
      else
        release_all(sd)
        -- AI が操作していないとき（練習メニューの CTRL で OFF にした、人が参加している など）も、
        -- 対戦中は状態を送り続ける（記録が途切れないように。返事の入力は使わない）
        if CONFIG.send_always and in_game then
          send_only(c, read_state(sd))
        end
      end
    end
  end
  trace_end()
end)

local stop_sub = emu.add_machine_stop_notifier(function()
  if log then log:close() end
  tr("\n# stop " .. os.date("%Y-%m-%d %H:%M:%S") .. "\n")
  if TRACE.f then TRACE.f:close(); TRACE.f = nil end
end)
TRACE.stop_sub = stop_sub   -- 参照を持っていないと、通知が外れることがある（TRACE はフレームごとの処理から参照されているので残る）
