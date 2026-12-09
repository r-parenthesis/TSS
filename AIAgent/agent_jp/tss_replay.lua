-- ============================================================================
-- Twinkle Star Sprites (MAME: twinspri)  リプレイの再生
--
-- MAME の -record で記録した対戦を、あとから再生して見るためのスクリプト。
--   エージェントの対戦: mame twinspri -record match1.inp -autoboot_script tss_p2_agent.lua
--         （MAME の inp フォルダーに match1.inp と、tss_p2_agent.lua が書いた RAM の値の match1.inp.ram ができる）
--   通常のプレイ（エージェントなし）: mame twinspri -record match1.inp （match1.inp だけができる）
--   再生: mame twinspri -playback match1.inp -autoboot_script tss_replay.lua
--
-- MAME の .inp には、パッドの入力（tss_p2_agent.lua が出した入力も）が入っているので、再生では同じ入力で
-- ゲームが同じように進む。tss_p2_agent.lua が RAM に書いた値（CPU から人間扱いへの切り替え、乱数の位置、
-- パーフェクトのデモの W の行）は .inp に入らないので、このスクリプトが <名前>.inp.ram を読み、同じフレームに書く。
-- Python（エージェント）はいらない。ラウンドが終わるたびに、決着の仕方と経過時間を出す（README_replay.md）。
-- ============================================================================

local machine = manager.machine
local cpu     = machine.devices[":maincpu"]
local mem     = cpu.spaces["program"]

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
    print("[replay] この MAME では $10BB0A への書き込みを監視できません。ゲーム内時間は、999.98 秒の後はフレーム数で数えます（おおよそ）")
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

local function opt(name)
  local ok, v = pcall(function() return manager.options.entries[name]:value() end)
  return ok and v or ""
end

-- <名前>.inp.ram を読む（「フレーム 番地 値」。# で始まる行は説明）
local writes, nwrites = {}, 0
local name = opt("playback")
if name == "" then
  print("[replay] -playback が指定されていません（mame twinspri -playback <名前>.inp -autoboot_script tss_replay.lua）")
else
  local path = opt("input_directory") .. "/" .. name .. ".ram"
  local f = io.open(path, "r")
  if not f then
    -- エージェントなしの通常のプレイ（mame twinspri -record <名前>.inp だけで記録したもの）には .ram がない。そのまま再生する
    print("[replay] " .. path .. " はありません: 通常のプレイの記録として再生します（tss_p2_agent.lua で記録した対戦なら、"
          .. ".inp と同じフォルダーに .inp.ram を置いてください）")
  else
    for line in f:lines() do
      local fr, a, v = line:match("^(%d+)%s+(%d+)%s+(%d+)")
      if fr then
        fr = tonumber(fr)
        writes[fr] = writes[fr] or {}
        table.insert(writes[fr], { tonumber(a), tonumber(v) })
        nwrites = nwrites + 1
      end
    end
    f:close()
    print(string.format("[replay] %s: RAM の書き換え %d 個", path, nwrites))
  end
end

-- ラウンドの結果（tss_p2_agent.lua と同じ。決着の種類 $10BB04、経過時間はゲーム内の時間。999.98 秒を超えても数える）
local KO_NAMES = { [0] = "NORMAL ATTACK K.O.", [1] = "REVERSE ATTACK K.O.", [2] = "EXTRA ATTACK K.O.", [3] = "BOSS ATTACK K.O.",
                   [4] = "DEATH K.O.", [6] = "DOUBLE K.O." }
local res = { inr = false, t = 0, c0 = 0, tko = nil, l1 = 0, l2 = 0, n = { ["1P"] = 0, ["2P"] = 0, draw = 0 } }
local function track_round()
  local inr = mem:read_u8(0x102528) ~= 0 and mem:read_u8(0x105928) ~= 0
  if inr then
    res.l1, res.l2 = mem:read_u8(0x10C014), mem:read_u8(0x10D014)
    res.t = res.t + 1
    local c = TICK.n
    if res.t == 1 then res.c0 = c end
    if not res.tko and (res.l1 == 0 or res.l2 == 0) then res.tko = c - res.c0 end
  elseif res.inr and res.t >= 600 then
    local w = (res.l1 == 0 and res.l2 > 0) and "2P" or ((res.l2 == 0 and res.l1 > 0) and "1P" or "draw")
    res.n[w] = res.n[w] + 1
    local ko = mem:read_u8(0x10BB04) & 0x7F
    local t = res.tko or (TICK.n - res.c0)
    print(string.format("[replay] round over at frame %d: 1P life %d, 2P life %d -> %s, %s, in-game time %d frames = %.2f s  (1P %d / 2P %d / draw %d)%s",
                        machine.screens[":screen"]:frame_number(), res.l1, res.l2, w, KO_NAMES[ko] or ("K.O. type " .. ko),
                        t, t / 60, res.n["1P"], res.n["2P"], res.n.draw, tick_note()))
  end
  if not inr then res.t, res.tko = 0, nil end
  res.inr = inr
end

-- 記録したときと同じく、フレームの終わりに書く（tss_p2_agent.lua も emu.register_frame_done の中で書いている）
emu.register_frame_done(function()
  tick_frame()
  local fr = machine.screens[":screen"]:frame_number()
  local w = writes[fr]
  if w then
    for _, aw in ipairs(w) do mem:write_u8(aw[1], aw[2]) end
  end
  track_round()
end)
