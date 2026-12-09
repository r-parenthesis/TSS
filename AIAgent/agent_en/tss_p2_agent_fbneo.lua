-- ============================================================================
-- Twinkle Star Sprites (FBNeo: twinspri)  2P AI agent (FBNeo version)
--
-- Does the same as the MAME version tss_p2_agent.lua, in the Lua of FBNeo (Windows).
-- In 1P vs CPU, switches the 2P side (CPU) to "human" and drives 2P with the input chosen by Python (tss_p2_agent.py).
--
-- Usage:
--   1) Start Python first:   python tss_p2_agent.py --pipe   (other options are the same as with MAME)
--   2) Start twinspri in FBNeo, open this file from Game > Lua Scripting > New Lua Script Window
--      and press Run
--   When Python is not reachable, local_decide() in this file plays (reconnects every py_retry frames).
--
-- Differences from the MAME version:
--   - Talks to Python through named pipes (\\.\pipe\tss_agent_up / _down), not TCP,
--     because FBNeo's Lua has no sockets. The lines are the same as the MAME version (see "Talking to Python" below).
--   - A pipe cannot be read without waiting, so each frame waits until Python's reply arrives (there is no py_timeout).
--     If Python's look-ahead takes longer than a frame (about 16.7 ms), the game slows down by that much (input is never late).
--   - While the AI is not driving 2P, the 2P input is left alone (a person can play with the 2P pad).
--   - This script counts the frame numbers (frames since Run).
--   - Lua 5.1: no bit operators (& | etc.) and no //.
-- ============================================================================

local CONFIG = {
  -- How to run
  --   "agent"  : switch 2P (CPU) to human and drive it with the input of Python's decide()
  --   "record" : control nothing; only send the state to Python every frame (for recording)
  mode       = "agent",
  versus     = true,   -- true: the AI drives 2P even in versus mode (a person has joined as 2P)
  p1_cpu     = false,  -- true: let the game's CPU drive 1P too
  randomize  = false,  -- true: change the random position at each round start (for collecting records)
  autostart  = false,  -- true: insert coin -> 1P start -> pick character automatically (unattended collection)
  log_file   = nil,    -- e.g. "agent_log.txt" (written in FBNeo's working folder). nil = no log
  log_every  = 60,     -- log interval (frames)
  -- button names (FBNeo input names; A = shot, B = bomb)
  btn_up     = "P2 Up",
  btn_down   = "P2 Down",
  btn_left   = "P2 Left",
  btn_right  = "P2 Right",
  btn_fire   = "P2 Button A",
  btn_bomb   = "P2 Button B",
  btn_coin   = "P1 Coin",
  btn_start  = "P1 Start",
  btn_p1a    = "P1 Button A",
  -- Talking to Python (named pipes; use the same name as Python's --pipe NAME)
  pipe_name  = "tss_agent",
  py_retry   = 300,    -- when not connected, reconnect every this many frames
  -- when to send RAM ($100000-$10FFFF, 64KB) to Python: "always" / "boss" / "never"
  send_ram   = "always",
  send_always = true,  -- true: keep sending the state while the AI is not driving 2P (for recording)
  -- perfect demo: when true, write RAM from "W <addr> <value>" lines sent by Python
  perfect_demo = true,
}

-- ---------------------------------------------------------------------------
-- RAM addresses (same as the MAME version)
-- ---------------------------------------------------------------------------
local ADR = {
  p1_obj      = 0x102500,
  p2_obj      = 0x105900,
  p2_shots    = 0x105B00,
  p2_field    = 0x103400,
  p2_side     = 0x109000,
  p2_gauge    = 0x10D088,
  p2_gaugemax = 0x10D08A,
  p2_charging = 0x10D084,
  p2_bombs    = 0x10D021,
  p2_bombing  = 0x10D030,
  p2_bomblock = 0x10D031,
  p2_deathhp  = 0x10D288,
  p2_deathtrn = 0x10D28C,
  p2_deathspd = 0x10D28E,
  p2_coin     = 0x105300,
  p1_joined   = 0x10C0D1,
  p2_joined   = 0x10D0D1,
  frame_tab   = 0x040000,
}
local OBJ = {
  y = 0x00, x = 0x02, frame = 0x08, flip = 0x21, active = 0x28,
  dx = 0x68, dy = 0x6A,
  ctrl = 0x7A,                 -- player: 0 = none, 1 = human, 2 = CPU
  kind = 0x7B,                 -- 1 zako, 2 bubble zako, 3 orb, 5 reaper, 9-12 attacks, 20-23 boss
  hp = 0x90, harmful = 0x96,
  slowed = 0x78,
}

-- ---------------------------------------------------------------------------
-- read/write helpers (FBNeo's memory.* take 68000 addresses, big endian)
-- ---------------------------------------------------------------------------
local u8, u16, u32 = memory.readbyte, memory.readword, memory.readdword

-- ---------------------------------------------------------------------------
-- counting in-game time (the number of game logic runs) beyond 999.98 s (the same count as TICK in the MAME tss_p2_agent.lua;
-- sent as the last field of S)
--   The game adds 1 to $10BB0A every logic run and sets it back to 59999 (999.98 s) when it goes over. Up to the cap, count the
--   difference of $10BB0A. After the cap, if writes to $10BB0A can be watched (memory.registerwrite), count from the number of
--   writes (after the cap, each logic run writes twice; how many calls one write makes is measured on frames before the cap).
--   Otherwise count frames (approx.)
-- ---------------------------------------------------------------------------
local TIMER, TIMER_CAP = 0x10BB0A, 59999
local TICK = { n = 0, prev_c = nil, calls = 0, per = nil, hooked = false, approx = false }
local function tick_hook() TICK.calls = TICK.calls + 1 end
if memory.registerwrite then
  TICK.hooked = pcall(memory.registerwrite, TIMER, 2, tick_hook) or pcall(memory.registerwrite, TIMER, tick_hook)
end
if not TICK.hooked then
  print("[time] cannot watch writes to $10BB0A. In-game time after 999.98 s is counted in frames (approx.)")
end
local function tick_frame()
  local c, p = u16(TIMER), TICK.prev_c
  local calls = TICK.calls
  TICK.calls = 0
  if p ~= nil then
    local d = (c - p) % 65536
    if c < TIMER_CAP or p < TIMER_CAP then
      if d <= 8 then
        TICK.n = TICK.n + d
        if d > 0 and calls > 0 and c < TIMER_CAP then TICK.per = calls / d end
      end
    elseif TICK.hooked and TICK.per then
      TICK.n = TICK.n + math.floor(calls / (2 * TICK.per) + 0.5)
    else
      TICK.n = TICK.n + 1
      TICK.approx = true
    end
  end
  TICK.prev_c = c
end
local function s16(a) local v = u16(a); if v >= 0x8000 then v = v - 0x10000 end; return v end
local function w8(a, v) memory.writebyte(a, v) end
local function dec(v) return string.format("%.0f", v or 0) end   -- %d breaks above 32 bits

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
-- reading the state (same as the MAME version)
-- ---------------------------------------------------------------------------
local frame = 0          -- frames since Run
local prev_pos = {}
local prev_frame = -1

local function wrap16(v) return ((v + 0x8000) % 0x10000) - 0x8000 end

local function read_state()
  local me = ADR.p2_obj
  local s = {
    frame   = frame,
    active  = u8(me + OBJ.active) ~= 0,
    ctrl    = u8(me + OBJ.ctrl),
    x       = u16(me + OBJ.x),
    y       = u16(me + OBJ.y),
    slowed  = u8(me + OBJ.slowed) ~= 0,
    shots   = 0,
    gauge     = u16(ADR.p2_gauge),
    gauge_max = u16(ADR.p2_gaugemax),
    charging  = u8(ADR.p2_charging) ~= 0,
    bombs     = u8(ADR.p2_bombs),
    bombing   = u8(ADR.p2_bombing) ~= 0,
    bomb_lock = u8(ADR.p2_bomblock) ~= 0,
    objects = {},
  }
  for i = 0, 3 do
    local o = ADR.p2_shots + i * 0x100
    if u8(o + OBJ.active) ~= 0 and u8(o + 0x68) ~= 0 then s.shots = s.shots + 1 end
  end
  s.death_turn  = u16(ADR.p2_deathtrn)
  s.death_speed = u16(ADR.p2_deathspd)
  for i = 0, 29 do
    local o = ADR.p2_field + i * 0x100
    if u8(o + OBJ.active) ~= 0 then
      local kind = u8(o + OBJ.kind)
      local has_vel = (kind >= 1 and kind <= 3) or (kind >= 9 and kind <= 12)
      local dx, dy, heading, dtimer = 0, 0, 0, 0
      local x, y = u16(o + OBJ.x), u16(o + OBJ.y)
      if kind >= 20 and kind <= 23 then
        local p = (s.frame == prev_frame + 1) and prev_pos[i] or nil
        if p and p.kind == kind then
          dx = wrap16(x - p.x)
          dy = wrap16(y - p.y)
        end
      elseif has_vel then
        dx, dy = s16(o + OBJ.dx), s16(o + OBJ.dy)
      elseif kind == 5 then
        heading = u16(o + 0xD4)
        dtimer  = u16(o + 0x6C)
        local a = heading * 2 * math.pi / 0x8000
        dx = math.floor(s.death_speed * math.cos(a) + 0.5)
        dy = math.floor(s.death_speed * math.sin(a) + 0.5)
      end
      s.objects[#s.objects + 1] = {
        addr = o, slot = i, kind = kind, x = x, y = y, dx = dx, dy = dy, heading = heading, dtimer = dtimer,
        hp = u8(o + OBJ.hp), harmful = u8(o + OBJ.harmful) ~= 0, box = hitbox(o),
      }
    end
  end
  prev_pos, prev_frame = {}, s.frame
  for _, o in ipairs(s.objects) do
    if o.kind >= 20 and o.kind <= 23 then prev_pos[o.slot] = { x = o.x, y = o.y, kind = o.kind } end
  end
  s.boss = nil
  for _, o in ipairs(s.objects) do
    if o.kind == 20 then
      s.boss = { x = o.x, y = o.y, dx = o.dx, dy = o.dy, hp = o.hp, state = u8(o.addr + 0x40), box = o.box }
      break
    end
  end
  s.boss_shots, s.deaths = {}, {}
  for _, o in ipairs(s.objects) do
    if o.kind == 22 or o.kind == 23 then s.boss_shots[#s.boss_shots + 1] = o end
    if o.kind == 5 then s.deaths[#s.deaths + 1] = o end
  end
  s.death_next_hp = u8(ADR.p2_deathhp)
  local c = ADR.p2_coin
  if u8(c + OBJ.active) ~= 0 then
    s.coin = { x = u16(c + OBJ.x), y = u16(c + OBJ.y), dy = s16(c + 0x0C), dx = s16(c + 0x0E),
               state = u8(c + 0x40), face = u8(c + 0x65), type = u8(c + 0x63), bounces = u8(c + 0x62) }
  end
  return s
end

-- ---------------------------------------------------------------------------
-- decisions when Python is not connected (the same simple example as the MAME version)
-- ---------------------------------------------------------------------------
local fire_timer = 0
local function local_decide(s)
  local a = { up = false, down = false, left = false, right = false, fire = false, bomb = false }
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
    local best, bd = nil, nil
    for _, o in ipairs(s.objects) do
      if (o.kind == 1 or o.kind == 2) and o.y > py and o.hp > 0 then
        local d = math.abs(o.x - px)
        if not bd or d < bd then best, bd = o, d end
      end
    end
    if best then
      if best.x > px + 256 then a.right = true elseif best.x < px - 256 then a.left = true end
    end
  end
  fire_timer = fire_timer + 1
  a.fire = (fire_timer % 6) < 3
  return a
end

-- ---------------------------------------------------------------------------
-- Talking to Python (the lines are the same as the MAME version)
--   send: M <mode> <p1_cpu> <perfect_demo> (once, after connecting)
--         [X] (while the AI is not driving 2P) S ... / O ... / K ... / R 65536 + 64KB / C <18 registers> / E
--   receive: W <addr> <value> (written only with perfect_demo) ... A <bits> <frame>
--         For FBNeo, Python also answers X states with A, so this always reads up to the A line.
-- ---------------------------------------------------------------------------
local PIPE_UP   = "\\\\.\\pipe\\" .. CONFIG.pipe_name .. "_up"     -- Lua → Python
local PIPE_DOWN = "\\\\.\\pipe\\" .. CONFIG.pipe_name .. "_down"   -- Python → Lua
local up, down = nil, nil
local retry_wait = 0
local stats = { replies = 0 }
local last_action = {}

local function disconnect(why)
  if up then pcall(function() up:close() end) end
  if down then pcall(function() down:close() end) end
  up, down = nil, nil
  retry_wait = CONFIG.py_retry
  if why then print("[agent] disconnected from Python: " .. why) end
end

local function connect()
  up = io.open(PIPE_UP, "wb")
  if not up then return false end
  down = io.open(PIPE_DOWN, "rb")
  if not down then disconnect(); return false end
  up:setvbuf("full")
  local ok = up:write(string.format("M %s %d %d\n", CONFIG.mode, CONFIG.p1_cpu and 1 or 0, CONFIG.perfect_demo and 1 or 0))
  if not ok or not up:flush() then disconnect("write failed"); return false end
  print("[agent] connected to Python (named pipes)")
  return true
end

local function connected()
  if up then return true end
  retry_wait = retry_wait - 1
  if retry_wait > 0 then return false end
  retry_wait = CONFIG.py_retry
  return connect()
end

local REG_NAMES = { "d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7",
                    "a0", "a1", "a2", "a3", "a4", "a5", "a6", "sp", "sr", "pc" }

-- RAM $100000-$10FFFF (64KB) as a byte string (readbyterange returns a table, so convert 4KB at a time)
local function read_ram()
  local t = memory.readbyterange(0x100000, 0x10000)
  local parts = {}
  for i = 1, 0x10000, 4096 do parts[#parts + 1] = string.char(unpack(t, i, i + 4095)) end
  return table.concat(parts)
end

local function read_regs()
  local r = {}
  for i, n in ipairs(REG_NAMES) do
    local v = memory.getregister("m68000." .. n) or 0
    if v < 0 then v = v + 4294967296 end
    r[i] = dec(v % 4294967296)
  end
  return table.concat(r, " ")
end

local function encode(s)
  local b = s.boss
  local t = { string.format("S %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d", s.frame, s.x, s.y, s.slowed and 1 or 0, s.shots, #s.objects,
                            s.gauge, s.gauge_max, s.charging and 1 or 0,
                            s.bombs, s.bombing and 1 or 0, s.bomb_lock and 1 or 0,
                            b and 1 or 0, b and b.x or 0, b and b.y or 0, b and b.hp or 0, b and b.state or 0,
                            s.death_next_hp, s.death_turn, s.death_speed, TICK.n) }
  for _, o in ipairs(s.objects) do
    local bx = o.box
    t[#t + 1] = string.format("O %d %d %d %d %d %d %d %s %s %s %s %d %d %d", o.kind, o.x, o.y, o.dx, o.dy, o.hp, o.harmful and 1 or 0,
      bx and tostring(bx.ylo) or "-", bx and tostring(bx.yhi) or "-", bx and tostring(bx.xlo) or "-", bx and tostring(bx.xhi) or "-",
      o.heading, o.dtimer, o.slot)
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
  t[#t + 1] = ""
  local msg = table.concat(t, "\n")
  if send then
    msg = msg .. "R 65536\n" .. read_ram() .. "C " .. read_regs() .. "\n"
  end
  return msg .. "E\n"
end

-- bits: 1 up, 2 down, 4 left, 8 right, 16 shot, 32 bomb (split without bit operators)
local function decode(bits)
  local function bit(n) return math.floor(bits / n) % 2 == 1 end
  return { up = bit(1), down = bit(2), left = bit(4), right = bit(8), fire = bit(16), bomb = bit(32) }
end

-- send the state and read until the "A" line for this frame; W lines are written as they arrive. nil when disconnected
local function exchange(s, prefix)
  local ok = up:write(prefix .. encode(s))
  if not ok or not up:flush() then disconnect("write failed"); return nil end
  while true do
    local line = down:read("*l")
    if not line then disconnect("closed"); return nil end
    local wa, wv = line:match("^W%s+(%d+)%s+(%d+)")
    if wa then
      if CONFIG.perfect_demo then w8(tonumber(wa), tonumber(wv)) end
    else
      local bits, fr = line:match("^A%s+(%d+)%s*(%d*)")
      bits, fr = tonumber(bits), tonumber(fr)
      if bits and (fr == nil or fr == s.frame) then
        stats.replies = stats.replies + 1
        return bits
      end
    end
  end
end

local function remote_decide(s)
  if not connected() then return local_decide(s) end
  local bits = exchange(s, "")
  if not bits then return local_decide(s) end
  last_action = decode(bits)
  return last_action
end

-- while the AI is not driving 2P (for recording): send with an "X" first (Python only records, without thinking, and returns A 0)
local function send_only(s)
  if connected() then exchange(s, "X\n") end
end

-- ---------------------------------------------------------------------------
-- input (each joypad.set call clears the previous one, so pass everything once per frame;
--       inputs not passed come from the person's pad as usual)
-- ---------------------------------------------------------------------------
local sent_bits = nil      -- input given to 2P on the previous frame (as bits); used for the SOCD check
local socd_bad, socd_warned = 0, false

local function put_action(inp, a)
  sent_bits = (a.up and 1 or 0) + (a.down and 2 or 0) + (a.left and 4 or 0) + (a.right and 8 or 0)
            + (a.fire and 16 or 0) + (a.bomb and 32 or 0)
  inp[CONFIG.btn_up] = a.up and true or false
  inp[CONFIG.btn_down] = a.down and true or false
  inp[CONFIG.btn_left] = a.left and true or false
  inp[CONFIG.btn_right] = a.right and true or false
  inp[CONFIG.btn_fire] = a.fire and true or false
  inp[CONFIG.btn_bomb] = a.bomb and true or false
end

-- autostart (1P side): count frames while not in a match; coin at frame 600, start at frame 700,
-- then press A now and then
local idle_f = 0
local function autostart(inp, in_game)
  if in_game then idle_f = 0 else idle_f = idle_f + 1 end
  local f = idle_f
  if f >= 600 and f < 606 then inp[CONFIG.btn_coin] = true end
  if f >= 700 and f < 706 then inp[CONFIG.btn_start] = true end
  if not (in_game and not CONFIG.p1_cpu) and f > 760 and (f % 40) < 4 then inp[CONFIG.btn_p1a] = true end
  if f > 3000 then idle_f = 500 end
end

local was_in_round = false
math.randomseed(os.time())
local function randomize_round()
  local in_round = u8(ADR.p1_obj + OBJ.active) ~= 0 and u8(ADR.p2_obj + OBJ.active) ~= 0
  if in_round and not was_in_round then
    w8(0x10B924, math.random(0, 255))
    local a, b = math.random(0, 255), math.random(0, 255)
    w8(0x10C012, a); w8(0x10D012, a)
    w8(0x10C013, b); w8(0x10D013, b)
  end
  was_in_round = in_round
end

-- ---------------------------------------------------------------------------
-- per-frame work (the body of the MAME version's register_frame_done; called after each frame)
-- ---------------------------------------------------------------------------
local log = CONFIG.log_file and io.open(CONFIG.log_file, "w") or nil

-- FBNeo's SOCD handling (opposite directions held together; on by default) drops a direction for one frame when the input
-- reverses at once, e.g. right to left. That changes the agent's input, so compare the 2P input the game received (BIOS $10FD9C)
-- with the input given on the previous frame, and warn when they differ several times
local function check_socd()
  if sent_bits == nil then return end
  local got = memory.readbyte(0x10FD9C) % 64
  if got ~= sent_bits then
    socd_bad = socd_bad + 1
    if socd_bad >= 5 and not socd_warned then
      socd_warned = true
      print("[agent] warning: the input given to 2P differed from the input the game received " .. socd_bad .. " times.")
      print("[agent] With FBNeo's SOCD on, an input that reverses direction at once is dropped.")
      print("[agent] Choose \"P2 Disable SOCD\" in the menu Input > SOCD Settings (README_fbneo.md).")
    end
  end
end

local function on_frame()
  check_socd()
  sent_bits = nil
  local inp = {}
  local p1 = ADR.p1_obj
  local in_game = u8(p1 + OBJ.active) ~= 0
  if CONFIG.randomize then randomize_round() end
  if CONFIG.autostart then autostart(inp, in_game) end

  if CONFIG.p1_cpu and in_game and u8(p1 + OBJ.ctrl) == 1 then
    w8(p1 + OBJ.ctrl, 2)
  end

  local me = ADR.p2_obj
  if CONFIG.mode == "record" then
    if in_game and u8(me + OBJ.active) ~= 0 then remote_decide(read_state()) end
    return inp
  end

  if u8(me + OBJ.active) ~= 0 and u8(me + OBJ.ctrl) == 2 then
    w8(me + OBJ.ctrl, 1)          -- CPU -> human
  end

  if u8(me + OBJ.active) ~= 0 and u8(me + OBJ.ctrl) == 1 and (u8(ADR.p2_joined) == 0 or CONFIG.versus) then
    local s = read_state()
    local a = remote_decide(s)
    put_action(inp, a)
    if log and s.frame % CONFIG.log_every == 0 then
      log:write(string.format("f=%d x=%04x y=%04x slowed=%s shots=%d gauge=%04x/%04x charging=%s bombs=%d bombing=%s boss=%s bshots=%d deaths=%d objs=%d in=%s%s%s%s%s%s py=%s\n",
        s.frame, s.x, s.y, tostring(s.slowed), s.shots, s.gauge, s.gauge_max, tostring(s.charging), s.bombs, tostring(s.bombing),
        s.boss and string.format("%04x,%04x,hp%d", s.boss.x, s.boss.y, s.boss.hp) or "-", #s.boss_shots, #s.deaths, #s.objects,
        a.up and "U" or "-", a.down and "D" or "-", a.left and "L" or "-", a.right and "R" or "-",
        a.fire and "F" or "-", a.bomb and "B" or "-", up and "on" or "off"))
      log:flush()
    end
  elseif CONFIG.send_always and in_game then
    send_only(read_state())
  end
  return inp
end

if fba.registerexit then
  fba.registerexit(function()
    disconnect()
    if log then log:close() end
  end)
end

print("[agent] tss_p2_agent_fbneo.lua: rom=" .. tostring(fba.romname()) .. "  pipes " .. PIPE_UP .. " / " .. PIPE_DOWN)
if fba.romname() ~= "twinspri" then
  print("[agent] warning: the running game is not twinspri")
end
connect()

while true do
  fba.frameadvance()
  frame = frame + 1
  tick_frame()
  local inp = on_frame()
  if next(inp) then joypad.set(inp) end
end
