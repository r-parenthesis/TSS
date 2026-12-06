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

-- ラウンドの結果（tss_p2_agent.lua と同じ。決着の種類 $10BB04、経過時間はゲーム内の時間 $10BB0A）
local KO_NAMES = { [0] = "NORMAL ATTACK K.O.", [1] = "REVERSE ATTACK K.O.", [2] = "EXTRA ATTACK K.O.", [3] = "BOSS ATTACK K.O.",
                   [4] = "DEATH K.O.", [6] = "DOUBLE K.O." }
local res = { inr = false, t = 0, c0 = 0, tko = nil, l1 = 0, l2 = 0, n = { ["1P"] = 0, ["2P"] = 0, draw = 0 } }
local function track_round()
  local inr = mem:read_u8(0x102528) ~= 0 and mem:read_u8(0x105928) ~= 0
  if inr then
    res.l1, res.l2 = mem:read_u8(0x10C014), mem:read_u8(0x10D014)
    res.t = res.t + 1
    local c = mem:read_u16(0x10BB0A)
    if res.t == 1 then res.c0 = c end
    if not res.tko and (res.l1 == 0 or res.l2 == 0) then res.tko = (c - res.c0) & 0xFFFF end
  elseif res.inr and res.t >= 600 then
    local w = (res.l1 == 0 and res.l2 > 0) and "2P" or ((res.l2 == 0 and res.l1 > 0) and "1P" or "draw")
    res.n[w] = res.n[w] + 1
    local ko = mem:read_u8(0x10BB04) & 0x7F
    local t = res.tko or ((mem:read_u16(0x10BB0A) - res.c0) & 0xFFFF)
    print(string.format("[replay] round over at frame %d: 1P life %d, 2P life %d -> %s, %s, in-game time %d frames = %.2f s  (1P %d / 2P %d / draw %d)",
                        machine.screens[":screen"]:frame_number(), res.l1, res.l2, w, KO_NAMES[ko] or ("K.O. type " .. ko),
                        t, t / 60, res.n["1P"], res.n["2P"], res.n.draw))
  end
  if not inr then res.t, res.tko = 0, nil end
  res.inr = inr
end

-- 記録したときと同じく、フレームの終わりに書く（tss_p2_agent.lua も emu.register_frame_done の中で書いている）
emu.register_frame_done(function()
  local fr = machine.screens[":screen"]:frame_number()
  local w = writes[fr]
  if w then
    for _, aw in ipairs(w) do mem:write_u8(aw[1], aw[2]) end
  end
  track_round()
end)
