-- ============================================================================
-- Twinkle Star Sprites (MAME: twinspri)  replay playback
--
-- Script to play back and watch a match recorded with MAME's -record.
--   agent match: mame twinspri -record match1.inp -autoboot_script tss_p2_agent.lua
--             (MAME's inp folder gets match1.inp and match1.inp.ram, the RAM values written by tss_p2_agent.lua)
--   normal play (no agent): mame twinspri -record match1.inp (only match1.inp is made)
--   playback: mame twinspri -playback match1.inp -autoboot_script tss_replay.lua
--
-- MAME's .inp holds the pad input (including the input given by tss_p2_agent.lua), so on playback the game proceeds the same
-- way with the same input. The values tss_p2_agent.lua wrote to RAM (switching CPU to human, random positions, W lines of the
-- perfect demo) are not in the .inp, so this script reads <name>.inp.ram and writes them on the same frames.
-- No Python (agent) is needed. At the end of every round, the K.O. type and elapsed time are printed (README_replay.md).
-- ============================================================================

local machine = manager.machine
local cpu     = machine.devices[":maincpu"]
local mem     = cpu.spaces["program"]

local function opt(name)
  local ok, v = pcall(function() return manager.options.entries[name]:value() end)
  return ok and v or ""
end

-- read <name>.inp.ram ("frame address value"; lines starting with # are comments)
local writes, nwrites = {}, 0
local name = opt("playback")
if name == "" then
  print("[replay] -playback is not given (mame twinspri -playback <name>.inp -autoboot_script tss_replay.lua)")
else
  local path = opt("input_directory") .. "/" .. name .. ".ram"
  local f = io.open(path, "r")
  if not f then
    -- normal play without the agent (recorded with just mame twinspri -record <name>.inp) has no .ram. Play back as is
    print("[replay] " .. path .. " not found: playing back as a recording of normal play (for a match recorded with "
          .. "tss_p2_agent.lua, put the .inp.ram in the same folder as the .inp)")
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
    print(string.format("[replay] %s: %d RAM writes", path, nwrites))
  end
end

-- round results (same as tss_p2_agent.lua. K.O. type $10BB04, elapsed time is in-game time $10BB0A)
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

-- write at the end of the frame, as when recording (tss_p2_agent.lua also writes inside emu.register_frame_done)
emu.register_frame_done(function()
  local fr = machine.screens[":screen"]:frame_number()
  local w = writes[fr]
  if w then
    for _, aw in ipairs(w) do mem:write_u8(aw[1], aw[2]) end
  end
  track_round()
end)
