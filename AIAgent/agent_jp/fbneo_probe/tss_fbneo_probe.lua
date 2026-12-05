-- tss_fbneo_probe.lua: FBNeo（Windows 版）の Lua で、エージェントに要るもの（RAM・68000 のレジスタ・Python とのやり取り・入力）が
-- 使えるかを確かめる。twinspri を起動してから、メニューの Lua Scripting > New Lua Script Window でこのファイルを開いて Run。
-- 結果は Lua のコンソールと、FBNeo の作業フォルダ（ふつうは fbneo64.exe のあるフォルダ）の tss_fbneo_probe.txt に書く。
-- Python とのやり取り（名前付きパイプ）も確かめるときは、先に  python tss_fbneo_pipe_probe.py  を起動しておく。
-- Lua 5.1（FBNeo に組み込み）。ビット演算子（& | など）は使わない。

local OUT = "tss_fbneo_probe.txt"
local PIPE_UP, PIPE_DOWN = "\\\\.\\pipe\\tss_agent_up", "\\\\.\\pipe\\tss_agent_down"   -- Lua → Python / Python → Lua
local PIPE_FRAMES = 300            -- パイプで RAM を送って返事を待つのを何フレーム試すか
local INPUT_FRAMES = 120           -- 2P の右を押し続けて、入力のポートの値が変わるかを見るフレーム数

local logf = io.open(OUT, "w")
local function log(...)
  local t = {}
  local args = { ... }   -- FBNeo の tostring は引数をすべてつなぐので、1 つずつ渡す
  for i = 1, select("#", ...) do t[#t + 1] = tostring(args[i]) end
  local s = table.concat(t, " ")
  print(s)
  if logf then logf:write(s, "\n"); logf:flush() end
end
local function clock_ms() return os.clock() * 1000 end
-- Lua 5.1 の string.format("%X") は 32 ビットの long に変えるので、$80000000 以上は上下 16 ビットに分けて書く
local function hex(v, n)
  if v == nil then return "nil" end
  n = n or 2
  if v >= 65536 then
    local hi, lo = math.floor(v / 65536), v % 65536
    return string.format("%0" .. math.max(n - 4, 1) .. "X%04X", hi, lo)
  end
  return string.format("%0" .. n .. "X", v)
end
local function dec(v) return string.format("%.0f", v or 0) end

local results = {}
local function result(name, ok, detail)
  results[#results + 1] = { name, ok, detail }
  log(string.format("[%s] %s  %s", ok == true and "OK" or (ok == false and "NG" or "--"), name, detail or ""))
end

log("== tss_fbneo_probe ==  " .. os.date())
log("Lua", _VERSION, " romname", fba and fba.romname and fba.romname() or "?", " gamename", fba and fba.gamename and fba.gamename() or "?")
if not (fba and memory and joypad) then
  log("fba / memory / joypad のライブラリがない。FBNeo の Lua で動かしているか確かめてください。")
  return
end
if fba.romname() ~= "twinspri" then
  log("注意: 今のゲームは twinspri ではない（" .. tostring(fba.romname()) .. "）。RAM の確認の値は意味を持たない。")
end

-- ゲームが動き始めるまで少し待つ
for i = 1, 60 do fba.frameadvance() end

----------------------------------------------------------------------------------------------------
-- 1. RAM（$100000〜$10FFFF）
----------------------------------------------------------------------------------------------------
do
  local b0, b1 = memory.readbyte(0x10D000), memory.readbyte(0x10D001)
  local w = memory.readword(0x10D000)
  result("RAM: readword が big endian", w == b0 * 256 + b1, string.format("readword(0x10D000)=%04X, bytes %02X %02X", w, b0, b1))
  local d = memory.readdword(0x10D000)
  local d2 = ((b0 * 256 + b1) * 256 + memory.readbyte(0x10D002)) * 256 + memory.readbyte(0x10D003)
  result("RAM: readdword が big endian", d == d2, "readdword(0x10D000)=" .. hex(d, 8))
  -- 書き込み: 使われていない場所ではなく、ゲームの値を一時的に変えてすぐ戻す（同じフレームの中）
  local a = 0x10FFF0
  local v = memory.readbyte(a)
  memory.writebyte(a, 255 - v)
  local v2 = memory.readbyte(a)
  memory.writebyte(a, v)
  result("RAM: writebyte", v2 == 255 - v and memory.readbyte(a) == v, string.format("$%06X: %02X → %02X → %02X", a, v, v2, memory.readbyte(a)))
  -- 主な値（MAME の tss_p2_agent.lua と同じ番地）
  log(string.format("  2P キャラクター $10D007=%d  1P $10C007=%d  2P 自機 $105900 Y=%04X X=%04X  処理の回数 $10BB0A=%04X",
    memory.readbyte(0x10D007), memory.readbyte(0x10C007), memory.readword(0x105900), memory.readword(0x105902), memory.readword(0x10BB0A)))
  local lc0 = memory.readword(0x10BB0A)
  fba.frameadvance()
  local lc1 = memory.readword(0x10BB0A)
  result("RAM: 1 フレーム進めると $10BB0A（ゲームの処理の回数）が増える", lc1 ~= lc0, string.format("%04X → %04X", lc0, lc1))
end

-- 64KB を読む時間（毎フレーム Python へ送るため）
local function read64k_dword()
  local parts, chunk = {}, {}
  for a = 0x100000, 0x10FFFF, 4 do
    local v = memory.readdword(a)
    local b3 = v % 256; v = (v - b3) / 256
    local b2 = v % 256; v = (v - b2) / 256
    local b1 = v % 256; local b0 = (v - b1) / 256
    chunk[#chunk + 1] = b0; chunk[#chunk + 1] = b1; chunk[#chunk + 1] = b2; chunk[#chunk + 1] = b3
    if #chunk >= 4096 then parts[#parts + 1] = string.char(unpack(chunk)); chunk = {} end
  end
  if #chunk > 0 then parts[#parts + 1] = string.char(unpack(chunk)) end
  return table.concat(parts)
end
local function read64k_range()
  local t = memory.readbyterange(0x100000, 0x10000)
  local parts = {}
  for i = 1, #t, 4096 do parts[#parts + 1] = string.char(unpack(t, i, math.min(i + 4095, #t))) end
  return table.concat(parts)
end
do
  local t0 = clock_ms(); local s1 = read64k_dword(); local t1 = clock_ms()
  local s2 = memory.readbyterange and read64k_range() or nil; local t2 = clock_ms()
  result("RAM: 64KB を readdword で読む", #s1 == 65536, string.format("%.1f ms", t1 - t0))
  if s2 then
    result("RAM: 64KB を readbyterange で読む", #s2 == 65536 and s2 == s1, string.format("%.1f ms（readdword と%s）", t2 - t1, s2 == s1 and "同じ" or "違う"))
  end
  log("  1 フレームは約 16.7 ms。読むのに 5 ms を超えるなら、送る範囲を絞る工夫が要る")
end

----------------------------------------------------------------------------------------------------
-- 2. 68000 のレジスタ（memory.getregister "m68000.d0" など）
----------------------------------------------------------------------------------------------------
local REG = { "d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "a0", "a1", "a2", "a3", "a4", "a5", "a6", "sp", "sr", "pc" }
local function regs()
  local r = {}
  for i, n in ipairs(REG) do r[i] = memory.getregister and memory.getregister("m68000." .. n) or nil end
  return r
end
do
  if not memory.getregister then
    result("レジスタ: memory.getregister がある", false, "")
  else
    local pcs, sps, ok_all, line = {}, {}, true, ""
    for f = 1, 10 do
      local r = regs()
      for i = 1, #REG do if r[i] == nil then ok_all = false end end
      pcs[#pcs + 1] = r[18]; sps[#sps + 1] = r[16]
      if f == 1 then
        local t = {}
        for i, n in ipairs(REG) do t[#t + 1] = n .. "=" .. hex(r[i], 8) end
        line = table.concat(t, " ")
      end
      fba.frameadvance()
    end
    result("レジスタ: 18 個とも値が返る", ok_all, line)
    local pc_ok, sp_ok, pc_var = true, true, false
    for i = 1, #pcs do
      local p = pcs[i]                                                     -- P ROM（$000000〜$1FFFFF）か BIOS（$C00000〜$C1FFFF）の中か
      if not p or not (p < 0x200000 or (p >= 0xC00000 and p < 0xC20000)) then pc_ok = false end
      if not sps[i] or sps[i] < 0x100000 or sps[i] > 0x10FFFF then sp_ok = false end   -- スタックは RAM の中か
      if i > 1 and pcs[i] ~= pcs[1] then pc_var = true end
    end
    local t = {}
    for i = 1, #pcs do t[#t + 1] = hex(pcs[i], 6) end
    result("レジスタ: PC が P ROM か BIOS の中", pc_ok, "PC: " .. table.concat(t, " "))
    t = {}
    for i = 1, #sps do t[#t + 1] = hex(sps[i], 6) end
    result("レジスタ: SP が RAM の中", sp_ok, "SP: " .. table.concat(t, " "))
    log("  （32 ビット版の FBNeo で 68000 を A68K で動かしていると、getregister は Musashi の値を返すので、"
        .. "値が変わらないか、でたらめになる。64 ビット版を使ってください）  PC がフレームごとに変わる: " .. tostring(pc_var))
  end
end

----------------------------------------------------------------------------------------------------
-- 3. Python とのやり取り
----------------------------------------------------------------------------------------------------
do
  local ok, sock = pcall(require, "socket")
  result("やり取り: LuaSocket（require \"socket\"）", ok, ok and "使える" or ("使えない: " .. tostring(sock):sub(1, 160)))
  log("  package.cpath = " .. tostring(package and package.cpath))
end
do
  local up = io.open(PIPE_UP, "wb")
  local down = up and io.open(PIPE_DOWN, "rb") or nil
  if not (up and down) then
    result("やり取り: 名前付きパイプ（io.open）", nil, "開けない（python tss_fbneo_pipe_probe.py を先に起動すると確かめられる）")
    if up then up:close() end
  else
    local times, late, n = {}, 0, 0
    for f = 1, PIPE_FRAMES do
      local t0 = clock_ms()
      local ram = read64k_dword()
      local r = regs()
      local c = {}
      for i = 1, #REG do c[i] = dec(r[i]) end
      up:write(string.format("S %d\nR 65536\n", f), ram, "C ", table.concat(c, " "), "\nE\n")
      up:flush()
      local line = down:read("*l")
      local t1 = clock_ms()
      if line and line:match("^A %d+ " .. f .. "$") then n = n + 1 end
      times[#times + 1] = t1 - t0
      if t1 - t0 > 16 then late = late + 1 end
      fba.frameadvance()
    end
    up:write("Q\n"); up:flush(); up:close(); down:close()
    table.sort(times)
    result("やり取り: 名前付きパイプで RAM とレジスタを送って返事を受け取る", n == PIPE_FRAMES,
      string.format("%d/%d 回、1 回の時間（ms） 中央 %.1f・90%% %.1f・最大 %.1f、16 ms を超えた %d 回", n, PIPE_FRAMES,
        times[math.floor(#times / 2) + 1], times[math.floor(#times * 0.9)], times[#times], late))
  end
end

----------------------------------------------------------------------------------------------------
-- 4. 入力（joypad）
----------------------------------------------------------------------------------------------------
do
  local names = {}
  local j = joypad.get() or {}
  for k, _ in pairs(j) do names[#names + 1] = k end
  table.sort(names)
  log("  joypad.get() の名前: " .. table.concat(names, ", "))
  local need = { "P2 Up", "P2 Down", "P2 Left", "P2 Right", "P2 Button A", "P2 Button B", "P1 Coin", "P1 Start" }
  local miss = {}
  for _, n in ipairs(need) do if j[n] == nil then miss[#miss + 1] = n end end
  result("入力: 必要な名前がそろっている", #miss == 0, #miss == 0 and table.concat(need, ", ") or ("ない: " .. table.concat(miss, ", ")))
  -- 2P の右を押し続け、BIOS が読んだ 2P の入力（$10FD9C: 押されているボタン、$10FD96 は 1P）が変わるか
  local seen = 0
  for f = 1, INPUT_FRAMES do
    joypad.set({ ["P2 Right"] = true })
    fba.frameadvance()
    local v = memory.readbyte(0x10FD9C)
    if v ~= 0 then seen = seen + 1 end
  end
  joypad.set({})
  fba.frameadvance()
  result("入力: joypad.set で 2P の右が効く（$10FD9C ≠ 0 のフレーム）", seen > INPUT_FRAMES / 2, string.format("%d/%d フレーム", seen, INPUT_FRAMES))
end

log("== まとめ ==")
for _, r in ipairs(results) do
  log(string.format("  %s  %s", r[2] == true and "OK" or (r[2] == false and "NG" or "--"), r[1]))
end
log("結果: " .. OUT)
if logf then logf:close() end
