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

-- ---------------------------------------------------------------------------
-- counting in-game time (the number of game logic runs) beyond 999.98 s
--   During a match, the game adds 1 to $10BB0A every logic run (P ROM $017912 addq.w), and sets it back to 59999 (999.98 s) when
--   it goes over ($01791E). After the cap, the writes "60000, then back to 59999" continue every logic run, so counting the writes
--   to $10BB0A whose value is "previous value + 1" counts logic runs without a cap (the clear to 0 at the start of a round,
--   $016E2A, and the writes back to 59999 are not counted). Slowdown frames and stopped periods have no writes and are not counted.
--   TICK.n is the total since the Lua started (not reset at the start of a round). Sent to Python as the last (22nd) field of S.
--   On a MAME where writes cannot be watched (install_write_tap), count the difference of $10BB0A up to the cap and frames after (approx.)
-- ---------------------------------------------------------------------------
local TIMER, TIMER_CAP = 0x10BB0A, 59999
local TICK = { n = 0, last = nil, tap = nil, prev_c = nil, prev_n = 0, checked = 0, mismatch = 0, approx = false }
do
  TICK.last = mem:read_u16(TIMER)
  local ok, h = pcall(function()
    return mem:install_write_tap(TIMER, TIMER + 1, "tss_ticks", function(offset, data, mask)
      if (mask & 0xFFFF) ~= 0xFFFF then return end            -- word writes only (the game writes words)
      local v = data & 0xFFFF
      if TICK.last ~= nil and v == ((TICK.last + 1) & 0xFFFF) then TICK.n = TICK.n + 1 end
      TICK.last = v
    end)
  end)
  if ok and h then
    TICK.tap = h                                                 -- the watch is removed unless a reference is kept
  else
    TICK.approx = true
    print("[replay] this MAME cannot watch writes to $10BB0A. In-game time after 999.98 s is counted in frames (approx.)")
  end
end
-- call at the start of every frame. Counts here when writes cannot be watched. When watching, checks on frames before the cap that
-- the count equals the difference of $10BB0A (frames that differ are counted in TICK.mismatch, shown at the end of a round)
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
-- notes added to the result line (the game's clock stopped at the cap / approximate counting / the check found differences)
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

-- round results (same as tss_p2_agent.lua. K.O. type $10BB04, elapsed time is in-game time, counted beyond 999.98 s)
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

-- write at the end of the frame, as when recording (tss_p2_agent.lua also writes inside emu.register_frame_done)
emu.register_frame_done(function()
  tick_frame()
  local fr = machine.screens[":screen"]:frame_number()
  local w = writes[fr]
  if w then
    for _, aw in ipairs(w) do mem:write_u8(aw[1], aw[2]) end
  end
  track_round()
end)
