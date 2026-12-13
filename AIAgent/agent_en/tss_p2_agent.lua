-- ============================================================================
-- Twinkle Star Sprites (MAME: twinspri)  2P AI agent template
--
-- In a 1P vs CPU match, switch the 2P side (CPU) to "human"
-- and control 2P with the input made by this script's decide().
-- In versus mode (a match with a human on 2P), the AI also controls 2P if CONFIG.versus = true.
-- With CONFIG.side = 1 the AI controls 1P, with "both" both sides (agent vs agent: connect a separate Python,
-- possibly a different version, to 1P and 2P). 1P's state is sent in 2P's coordinates (X + $4800).
--
-- Usage:
--   1) Start the Python side first:   python3 tss_p2_agent.py
--   2) Start MAME:                    mame twinspri -autoboot_script tss_p2_agent.lua
--   (for testing, CONFIG.autostart = true inserts a coin and starts automatically)
--   If Python cannot be reached, local_decide() in this file is used.
--
-- How it works:
--   +$7A of the player object is 1=human / 2=CPU. 2P's player is at $105900, so
--   when $10597A becomes 2 it is rewritten to 1, and from then on it moves by 2P's pad input.
--   +$7A is recreated every round, so it is watched and rewritten every frame.
-- ============================================================================

local CONFIG = {
  -- how to drive
  --   "agent"  : switch 2P (CPU) to human and drive it with the input from Python's decide() (as before)
  --   "record" : no control. Only send the state to Python every frame (for recording, e.g. when a human plays 1P against the CPU)
  mode       = "agent",
  versus     = true,   -- true: in versus mode (a match with a human on 2P) too, the AI controls 2P.
                       --       2P's pad input is overwritten by the AI's input (menus and character select can be operated with 2P's buttons)
                       --       false: do nothing in versus mode (a human controls 2P)
  -- side controlled by the AI: 2 = 2P (as before) / 1 = 1P (2P stays the game's CPU) / "both" = 1P and 2P (AI vs AI)
  --   The Python for 1P receives the state in the same form as 2P (X converted to X + $4800). RAM and registers are sent as is,
  --   and the first M line tells it that it is on 1P (Python swaps 1P and 2P in its view. tss_side.py)
  side       = 2,
  p1_cpu     = false,  -- true: let the game's CPU control 1P too (when collecting AI vs CPU unattended. Not used when side is 1 or "both")
  randomize  = false,  -- true: change the random position at the start of every round (for collecting records).
                       --       With the same input the game proceeds exactly the same every time, so leaving CPU vs CPU or AI vs CPU
                       --       unattended records the same rounds over and over
  autostart  = false,  -- true: insert coin -> 1P start -> character select automatically. The same is repeated on game over and
                       --       continue screens, to keep playing (when collecting unattended)
  log_file   = nil,    -- e.g. "agent_log.txt". nil: no log
  log_every  = 60,     -- log interval (frames)
  result_file = nil,   -- e.g. "results.txt". At the end of every round, appends a line "frame 1P-life 2P-life winner (1P / 2P / draw) K.O.-type elapsed-frames"
                       -- (for comparing versions in agent vs agent matches). Results are also printed to MAME's console
  -- record for finding where things stop (2026-12-13). Writes the stages within each frame (send the state, wait for
  -- the reply, output the input) to a file, one line per frame. If MAME freezes, the last line shows where (README_trace.md).
  -- nil: not written. Every trace_rotate frames, what was written so far is moved to "<name>.old" and the file starts over
  -- (so it does not grow large)
  trace_file   = "tss_trace.txt",
  trace_rotate = 18000,  -- 18000 frames = about 5 minutes
  -- button assignment (game-side meaning to be confirmed; assumes A=shot, B=bomb)
  btn_fire   = "P2 A",
  btn_bomb   = "P2 B",
  btn_fire1  = "P1 A",  -- when the AI controls 1P
  btn_bomb1  = "P1 B",
  -- connection with Python
  py_host    = "127.0.0.1",
  py_port    = 5555,   -- port when the AI controls one side (side = 2 or 1). With side = "both", the port for 2P
  py_port1   = 5556,   -- port for 1P with side = "both"
  py_timeout = 0.05,   -- maximum wait for a reply per frame (seconds, CPU time). If exceeded, the previous input is used
  py_retry   = 300,    -- when not connected, how many frames between reconnect attempts
  -- when to send RAM (the 64KB of $100000-$10FFFF) to Python. Used by Python's lookahead (tss_sim.py)
  --   "always" = every frame (needed for zako formation lookahead) / "boss" = only frames with boss-related objects / "never"
  send_ram   = "always",
  send_always = true,   -- true: keep sending the state even when the AI is not controlling 2P (e.g. 2P set to OFF in the practice menu) (for recording)
  -- perfect demo (watch plans on the practice ROM): if true, RAM is rewritten by "W <address> <value>" lines from Python
  -- (start the Python side with python3 tss_p2_agent.py --rom twinspri.zip --perfect-demo).
  -- Python spawns formations that have plans on 2P's side in order (rewriting script values, player position, etc.), and moves and fires as planned.
  -- Python sends W lines only with --perfect-demo / --perfect-menu / --practice-1p, so leaving this true is fine for normal matches
  -- (if false, W lines are ignored)
  perfect_demo = true,
}

local machine = manager.machine
local cpu     = machine.devices[":maincpu"]
local mem     = cpu.spaces["program"]
local ports   = machine.ioport.ports

-- ---------------------------------------------------------------------------
-- RAM locations (analysis results)
-- ---------------------------------------------------------------------------
local ADR = {
  p1_obj      = 0x102500,   -- 1P player
  p2_obj      = 0x105900,   -- 2P player
  p2_shots    = 0x105B00,   -- 2P's 4 shot slots ($100 apart)
  p2_field    = 0x103400,   -- 30 object slots on 2P's field ($100 apart)
  p2_side     = 0x109000,   -- 2P-side structure ($1000(a6))
  p2_gauge    = 0x10D088,   -- charge gauge (word. $1000 per level. Increases while A is held)
  p2_gaugemax = 0x10D08A,   -- charge gauge maximum (word. $1000-$3000. Decreases when level 2/3 is fired)
  p2_charging = 0x10D084,   -- firing a charged shot (byte. While nonzero, normal shots do not come out either)
  p2_bombs    = 0x10D021,   -- bombs left (byte. 2 at round start, increases when picked up, max 8)
  p2_bombing  = 0x10D030,   -- bomb in effect (byte. While nonzero, neither shots nor charged shots come out)
  p2_bomblock = 0x10D031,   -- bombs unusable (byte. If nonzero, pressing the button does nothing)
  p2_deathhp  = 0x10D288,   -- HP of the next reaper (byte. +3 each time one appears, max 100)
  p2_deathtrn = 0x10D28C,   -- reaper turn speed (word. Angle turned per frame, one turn = $8000. Initial $40, max $180)
  p2_deathspd = 0x10D28E,   -- reaper movement speed (word. Distance per frame, internal units. Initial $60, max $100)
  -- Reaper speed increases every 120 frames by turn +6 / move +4, and by +12 / +8 each time a reaper disappears.
  -- It is only reset at round start, so it carries over to the next reaper.
  p2_coin     = 0x105300,   -- 2P-side coin (field slot 31. Slot 30 is the object that carries the coin)
  -- coin: +$28 valid / +$40 state (2 = being carried, 1 = released, moves diagonally and bounces off walls; only collectable then.
  --         Other values: appearing or disappearing) / +$65 current face (0 = points, 1 = bomb, 2 = star) /
  --         +$63 type (1 = bomb coin: face alternates 0 and 1, 0 = star coin: 0 and 2) / +$62 bounce count
  --         (after more than 5 it no longer bounces, leaves the field and disappears) / +$0C, +$0E movement per frame (Y, X)
  -- Effect of the face when collected: bomb face gives bomb +1 (max 8; no increase at 8), star face pops the bubbles.
  p1_joined   = 0x10C0D1,   -- 1P joined
  p2_joined   = 0x10D0D1,   -- 2P joined
  frame_tab   = 0x040000,   -- sprite list table (hitbox is the 8 bytes just before each sprite)
}
-- values inside objects (offsets)
local OBJ = {
  y = 0x00, x = 0x02, frame = 0x08, flip = 0x21, active = 0x28,
  dx = 0x68, dy = 0x6A,        -- movement per frame (zako, sent attacks)
  ctrl = 0x7A,                 -- player: 0=none 1=human 2=CPU
  kind = 0x7B,                 -- 1 zako 2 bubble zako 3 orb 5 reaper 9-12 attacks 20-23 boss
  hp = 0x90, harmful = 0x96,   -- harmful: object that hurts the player
  slowed = 0x78,               -- player: slowed after being stunned
}
local P2_XOFS   = 0x4800        -- X offset of 2P's field
local FIELD = { xmin = 0x5000 + P2_XOFS, xmax = 0x8800 + P2_XOFS, ymin = 0x5000, ymax = 0xA000 }

-- per-side locations. 1P's object slots = 2P - $3400, 1P's per-player values = 2P - $1000.
-- xadd: value added to X sent to Python (converts 1P's X to 2P's coordinates)
local SIDES = {
  [2] = { n = 2, obj = 0x105900, shots = 0x105B00, field = 0x103400, coin = 0x105300, v = 0x10D000,
          joined = 0x10D0D1, xadd = 0, joy = ":edge:joy:JOY2", pre = "P2 " },
  [1] = { n = 1, obj = 0x102500, shots = 0x102700, field = 0x100000, coin = 0x101F00, v = 0x10C000,
          joined = 0x10C0D1, xadd = P2_XOFS, joy = ":edge:joy:JOY1", pre = "P1 " },
}
-- offsets inside the per-player values (ADR's p2_* - $10D000)
local SV = { gauge = 0x088, gaugemax = 0x08A, charging = 0x084, bombs = 0x021, bombing = 0x030, bomblock = 0x031,
             deathhp = 0x288, deathtrn = 0x28C, deathspd = 0x28E }
-- coordinates: 128 = 1 dot. Y is larger toward the top.

-- ---------------------------------------------------------------------------
-- read/write helpers
-- ---------------------------------------------------------------------------
local function u8(a)  return mem:read_u8(a)  end
local function u16(a) return mem:read_u16(a) end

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
    print("[time] this MAME cannot watch writes to $10BB0A. In-game time after 999.98 s is counted in frames (approx.)")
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
local function s16(a) local v = mem:read_u16(a); if v >= 0x8000 then v = v - 0x10000 end; return v end
local function u32(a) return mem:read_u32(a) end

-- replay (when recording with MAME's -record): MAME's .inp holds pad input (including the input this Lua gives), but not the
-- values this Lua writes to RAM (switching CPU to human, random positions, W lines). Without them the playback goes out of sync,
-- so the writes are logged as "frame address value" lines to "<name>.inp.ram" in the same folder as the .inp.
-- Playback: tss_replay.lua (README_replay.md)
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

-- hitbox of a sprite (relative to the object's position; nil if none)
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
-- reading the state
-- ---------------------------------------------------------------------------
-- For boss-related objects (kinds 20-23), the recorded movement (+$68 / +$6A) sometimes does not match the actual movement
-- (e.g. objects attached to the boss), so the movement is computed from the difference to the previous frame's position.
-- each side keeps sd.prev_pos (slot number -> { x, y, kind }) and sd.prev_frame

local function read_state(sd)
  sd = sd or SIDES[2]
  local me, v = sd.obj, sd.v
  local function vx(x) return (x + sd.xadd) & 0xFFFF end     -- convert to 2P's coordinates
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
  s.level     = s.gauge // 0x1000       -- level if A is released now (0-3; 0 means no charged shot)
  s.level_max = s.gauge_max // 0x1000   -- maximum level that can be charged now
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
      -- an extra attack flying toward 1P (kind 12, +$90 = 1) is mirrored about its target X +$4A
      -- (attacks enter 1P from the right and 2P from the left. Same as tss_side.py on the Python side)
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
        -- reaper: compute movement per frame from heading +$D4 (one turn = $8000, 0 = right, counterclockwise) and speed
        heading = u16(o + 0xD4)
        dtimer  = u16(o + 0x6C)   -- 120-frame clock (when it reaches 0, speed increases and it returns to 119)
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
  -- remember positions of boss-related objects for the next frame
  prev_pos = {}
  sd.prev_pos, sd.prev_frame = prev_pos, s.frame
  for _, o in ipairs(s.objects) do
    if o.kind >= 20 and o.kind <= 23 then prev_pos[o.slot] = { x = o.x, y = o.y, kind = o.kind } end
  end
  -- boss (the kind-20 object on 2P's field is the body. HP at +$90)
  --   HP 0 while being sent, HP set when it arrives on 2P's side, back to 0 and falling when defeated.
  s.boss = nil
  for _, o in ipairs(s.objects) do
    if o.kind == 20 then
      s.boss = { x = o.x, y = o.y, dx = o.dx, dy = o.dy, hp = o.hp, state = u8(o.addr + 0x40), box = o.box }
      break
    end
  end
  -- boss bullets (kind 22 = erased by bombs, kind 23 = not erased by bombs)
  s.boss_shots = {}
  for _, o in ipairs(s.objects) do
    if o.kind == 22 or o.kind == 23 then
      table.insert(s.boss_shots, { x = o.x, y = o.y, dx = o.dx, dy = o.dy, bombable = (o.kind == 22), box = o.box })
    end
  end
  -- reaper (kind-5 object on 2P's field. HP at +$90)
  --   Enters from the top of the screen and moves around, even outside the field. There can be several, so make a list.
  --   Moves toward 2P's player (heading rounded to 32 directions), turning by death_turn each frame.
  s.deaths = {}
  for _, o in ipairs(s.objects) do
    if o.kind == 5 then
      table.insert(s.deaths, { x = o.x, y = o.y, hp = o.hp, dx = o.dx, dy = o.dy, heading = o.heading, box = o.box })
    end
  end
  s.death_next_hp = u8(v + SV.deathhp)
  -- coin
  local c = sd.coin
  if u8(c + OBJ.active) ~= 0 then
    s.coin = { x = vx(u16(c + OBJ.x)), y = u16(c + OBJ.y), dy = s16(c + 0x0C), dx = s16(c + 0x0E),
               state = u8(c + 0x40), face = u8(c + 0x65), type = u8(c + 0x63), bounces = u8(c + 0x62) }
  end
  return s
end

-- ---------------------------------------------------------------------------
-- decision (rewrite this to make an agent)
--   returns: { up=, down=, left=, right=, fire=, bomb= } (true/false)
-- ---------------------------------------------------------------------------
local fire_timer = 0
local function local_decide(s)
  local a = { up = false, down = false, left = false, right = false, fire = false, bomb = false }

  -- Example 1: move away from nearby dangerous objects (judged at the position 8 frames ahead)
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
    -- Example 2: go directly below the nearest zako above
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

  -- Example 3: fire at fixed intervals (holding charges a shot, so press and release)
  fire_timer = fire_timer + 1
  a.fire = (fire_timer % 6) < 3
  return a
end

-- ---------------------------------------------------------------------------
-- connection with Python
--   sent (once per frame, a sequence of lines):
--     S <frame> <x> <y> <slowed 0/1> <shots> <number of objects> <gauge> <gauge_max> <charging 0/1>
--       <bombs> <bombing 0/1> <bomb_lock 0/1> <boss 0/1> <boss_x> <boss_y> <boss_hp> <boss_state>
--       (when there is no boss, boss=0 and the remaining 4 are 0)
--       <death_next_hp> <death_turn> <death_speed>
--     The reaper itself is in an O line as kind=5 (position and HP hp).
--     O <kind> <x> <y> <dx> <dy> <hp> <harmful 0/1> <ylo> <yhi> <xlo> <xhi> <heading> <dtimer> <slot>
--       (one per object. If there is no box, all 4 are -. heading and dtimer are the reaper's (kind 5) heading and
--        120-frame clock, 0 otherwise)
--       slot: slot number on 2P's field (0-29)
--       dx, dy: for zako and attacks the movement recorded in the object, for the reaper computed from heading and speed,
--               for boss-related (kinds 20-23) the position difference from the previous frame (0 on the first frame)
--     K <x> <y> <dx> <dy> <state> <face> <type> <bounces>
--                (only when there is a coin. state 1 = collectable (moves diagonally and bounces), 2 = being carried.
--                 face 0 points / 1 bomb / 2 star. type 1 = bomb coin (faces 0 and 1 alternate), 0 = star coin (0 and 2))
--     R 65536    (when CONFIG.send_ram's condition holds. Right after this line, the 64KB of RAM $100000-$10FFFF is sent as is)
--     C <d0> .. <d7> <a0> .. <a6> <sp> <sr> <pc>
--                (same time as R. The 18 68000 registers at that moment. Python's GameSim.predict_run uses them to
--                 continue the game's main flow from where it stopped)
--     E
--   received: A <bits> <frame>   bits: 1=up 2=down 4=left 8=right 16=shot 32=bomb
--         W <address> <value>  only when CONFIG.perfect_demo is true, write 1 byte to that address (comes before the A line)
--         frame: which S line (frame number) this replies to. If omitted, treated as a reply to the current frame
--         a third number on the A line (optional): the input expected to be pressed in the next frame. Used instead of
--         the previous input when the reply for the next frame does not arrive within py_timeout (2026-12-09)
--   All numbers are decimal. Coordinates are internal units (128 = 1 dot, Y larger toward the top).
-- ---------------------------------------------------------------------------
-- ---------------------------------------------------------------------------
-- record for finding where things stop (CONFIG.trace_file. README_trace.md)
--   One line per frame. A line starts with "<frame> +<ms since the previous frame>"; every 600 frames "@<time>" is added.
--   Then a mark is added for each stage, in order:
--     c / c+ / c-  going to connect to Python / connected / could not connect
--     s            finished reading the state and putting it in the form to send
--     w            starting to send (if it stopped here, the socket write did not return)
--     W<ms> / Wx   finished sending (ms taken) / could not send
--     r<ms>        the reply came (ms waited)
--     t<ms> / th   the reply did not come within py_timeout / then the "input for the next frame" was used
--     x            record only (does not wait for a reply)
--     a            finished outputting the input
--     e<ms>        this frame's Lua work finished (ms taken)
--   With side = "both", each side's marks are preceded by 1P / 2P.
--   If the last line ends with "e", the Lua work had finished and MAME stopped after that (in emulation or drawing).
--   The file is written without a buffer (so what was written remains even if MAME is closed by force).
--   ms are differences of os.clock (elapsed time on Windows, CPU time on Linux)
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

-- One connection to Python per side controlled by the AI (new_conn).
--   First sends "M <mode> <p1_cpu 0/1> <perfect_demo 0/1> <side>". With side = 1, Python swaps 1P and 2P in the received
--   RAM and registers (older Python versions do not read side, so put tss_side_proxy.py in between for 1P)
local function new_conn(port, sd)
  return { port = port, sd = sd, sock = nil, ok = false, retry = 0, rbuf = "", last = {}, nxt = nil,
           -- late: number of times the reply for this frame did not arrive within py_timeout.
           -- hinted: of those, the times the "input for the next frame" sent with the previous frame's reply was used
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
    -- right after the R <bytes> line, the RAM follows as raw bytes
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

-- Read the received lines. W lines are applied, A lines go to c.last. Returns true if there is a reply to the current frame (frame).
-- The third number of an A line (if any) is the input Python expects for the next frame. It goes to c.nxt and is used when
-- the reply for the next frame is late
local function read_replies(c, frame)
  local got_now = false
  while true do
    local nl = c.rbuf:find("\n")
    if not nl then break end
    local line = c.rbuf:sub(1, nl - 1); c.rbuf = c.rbuf:sub(nl + 1)
    local wa, wv = line:match("^W%s+(%d+)%s+(%d+)")
    if wa and CONFIG.perfect_demo then
      wr8(tonumber(wa), tonumber(wv))      -- perfect demo: rewrites to spawn formations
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

-- send (writes marks before and after sending to the record for finding where things stop)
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
  -- Replies are "A <bits> <frame> [<bits for the next frame>]". Read all replies that have arrived, including late old
  -- ones, and use the newest. Return as soon as the reply for this frame arrives. After py_timeout, if the newest reply is
  -- for the previous frame and carries the input for the next frame, use that; otherwise continue with the newest reply
  -- (using late replies one per frame would keep the delay forever).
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

-- When the AI is not controlling the side (for recording): only send the state, do not wait for a reply (waiting while Python looks ahead
-- would slow the game). Prefix an "X" line to tell Python to only record without deciding. W lines that have arrived are applied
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
-- input output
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
-- auto start (1P side)
--   Count frames while no match is in progress (no 1P player); coin at frame 600, start at frame 700,
--   then press A now and then (character select, skipping dialogue, continue). Count again when a match starts.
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
  if f > 3000 then idle_f = 500 end     -- if it does not start for a long time, start again from the coin
end

-- ---------------------------------------------------------------------------
-- per-frame processing
-- ---------------------------------------------------------------------------
local log = CONFIG.log_file and io.open(CONFIG.log_file, "w") or nil
local taken = 0

-- change the random position at round start (CONFIG.randomize)
--   $10B924: random position advanced by 1 every frame. $10C012/$10D012, $10C013/$10D013: random positions for formations and warnings
--   (the game writes the same value for 1P and 2P at round start, so write the same value to both)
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

-- sides controlled by the AI, and the connection to each Python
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
if CONFIG.p1_cpu and not p1_cpu then print("[agent] CONFIG.p1_cpu is not used because the AI controls 1P") end

-- round results (life at $10C014 / $10D014: the side whose life became 0 at the end of the round lost)
-- K.O. type ($10BB04: 0 NORMAL / 1 REVERSE / 2 EXTRA / 3 BOSS / 4 DEATH / 6 DOUBLE K.O. The top bit marks that +$6A of the
-- object that hit was nonzero). Written on the frame a life becomes 0 and kept until the next K.O. (not reset at round start),
-- so it is read at the end of the round. Elapsed time is in-game time from the start of the round (both players appeared) to
-- the moment a life became 0 (difference of the logic run count TICK.n: slowdown frames and pauses are not counted; counted beyond 999.98 s).
-- Seconds: 60 frames = 1 second
local KO_NAMES = { [0] = "NORMAL ATTACK K.O.", [1] = "REVERSE ATTACK K.O.", [2] = "EXTRA ATTACK K.O.", [3] = "BOSS ATTACK K.O.",
                   [4] = "DEATH K.O.", [6] = "DOUBLE K.O." }
local res = { inr = false, t = 0, c0 = 0, tko = nil, l1 = 0, l2 = 0, n = { ["1P"] = 0, ["2P"] = 0, draw = 0 } }
local function track_round()
  local inr = u8(ADR.p1_obj + OBJ.active) ~= 0 and u8(ADR.p2_obj + OBJ.active) ~= 0
  if inr then
    res.l1, res.l2 = u8(0x10C014), u8(0x10D014)
    res.t = res.t + 1
    local c = TICK.n                         -- the game's logic step counter
    if res.t == 1 then res.c0 = c end
    if not res.tko and (res.l1 == 0 or res.l2 == 0) then res.tko = c - res.c0 end
  elseif res.inr and res.t >= 600 then     -- the RAM test at boot (short) is not counted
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

  -- let the game's CPU control 1P (rewrite only when the player is valid, so as not to break the RAM test at boot)
  if p1_cpu and in_game and u8(p1 + OBJ.ctrl) == 1 then
    wr8(p1 + OBJ.ctrl, 2)
  end

  for _, act in ipairs(ACTIVE) do
    local sd, c = act.sd, act.conn
    local me = sd.obj
    if #ACTIVE > 1 then tr(" " .. sd.n .. "P") end
    if CONFIG.mode == "record" then
      -- record only: send the state every frame during a match (replies are not used)
      if in_game and u8(me + OBJ.active) ~= 0 then remote_decide(c, read_state(sd)) end
    else
      -- rewrite only when the player is valid and CPU, so as not to break the RAM test at boot
      if u8(me + OBJ.active) ~= 0 and u8(me + OBJ.ctrl) == 2 then
        wr8(me + OBJ.ctrl, 1)          -- CPU -> human
        taken = taken + 1
      end

      -- The AI controls the side when it is human (switched from CPU, or a human joined).
      -- For 2P in versus mode ($10D0D1 nonzero), only when CONFIG.versus is true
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
        -- Even when the AI is not controlling the side (set to OFF via CTRL in the practice menu, a human joined, etc.),
        -- keep sending the state during a match (so the record is not interrupted; reply input is not used)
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
TRACE.stop_sub = stop_sub   -- without a reference the notifier can be dropped (TRACE stays, as the per-frame work refers to it)
