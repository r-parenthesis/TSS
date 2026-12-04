-- ============================================================================
-- Twinkle Star Sprites (MAME: twinspri)  2P AI agent template
--
-- 1P vs CPU の対戦で、2P側（CPU）を「人間扱い」に切り替え、
-- このスクリプトの decide() が作る入力で 2P を操作します。
-- 対戦モード（2P に人が参加した対戦）でも、CONFIG.versus = true なら 2P を AI が操作します。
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
  p1_cpu     = false,  -- true: 1P もゲームの CPU に操作させる（AI 対 CPU を放っておいて集めるとき）
  randomize  = false,  -- true: ラウンドが始まるたびに乱数の位置を変える（記録を集めるとき用）。
                       --       ゲームは入力が同じなら毎回まったく同じに進むので、CPU 対 CPU や AI 対 CPU を
                       --       放っておくと、同じラウンドばかりがくり返し記録される
  autostart  = false,  -- true: コイン投入→1Pスタート→キャラ決定を自動で行う。ゲームオーバーや
                       --       コンティニューの画面でも同じ操作をくり返し、遊び続ける（無人で集めるとき）
  log_file   = nil,    -- 例 "agent_log.txt"。nil ならログを書かない
  log_every  = 60,     -- ログを書く間隔（フレーム）
  -- ボタンの割り当て（ゲーム側の意味は要確認。A=ショット、B=ボム を想定）
  btn_fire   = "P2 A",
  btn_bomb   = "P2 B",
  -- Python との連携
  py_host    = "127.0.0.1",
  py_port    = 5555,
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
-- 座標: 128 = 1 ドット。Y は上が大きい。

-- ---------------------------------------------------------------------------
-- 読み書きの小道具
-- ---------------------------------------------------------------------------
local function u8(a)  return mem:read_u8(a)  end
local function u16(a) return mem:read_u16(a) end
local function s16(a) local v = mem:read_u16(a); if v >= 0x8000 then v = v - 0x10000 end; return v end
local function u32(a) return mem:read_u32(a) end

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
local prev_pos = {}   -- 枠の番号 -> { x, y, kind }
local prev_frame = -1

local function read_state()
  local me = ADR.p2_obj
  local s = {
    frame   = machine.screens[":screen"]:frame_number(),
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
  s.level     = s.gauge // 0x1000       -- 今 A を放したときの段階（0〜3。0 なら溜め撃ちは出ない）
  s.level_max = s.gauge_max // 0x1000   -- 今溜められる最大の段階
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
          dx = ((x - p.x + 0x8000) & 0xFFFF) - 0x8000
          dy = ((y - p.y + 0x8000) & 0xFFFF) - 0x8000
        end
      elseif has_vel then
        dx, dy = s16(o + OBJ.dx), s16(o + OBJ.dy)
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
  prev_pos, prev_frame = {}, s.frame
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
  s.death_next_hp = u8(ADR.p2_deathhp)
  -- コイン
  local c = ADR.p2_coin
  if u8(c + OBJ.active) ~= 0 then
    s.coin = { x = u16(c + OBJ.x), y = u16(c + OBJ.y), dy = s16(c + 0x0C), dx = s16(c + 0x0E),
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
--   数値はすべて 10 進。座標は内部単位（128 = 1 ドット、Y は上が大きい）。
-- ---------------------------------------------------------------------------
local sock, sock_ok, retry_wait = nil, false, 0
local stats = { replies = 0, late = 0 }   -- late: このフレームへの返事が py_timeout までに来なかった回数
local rbuf = ""
local last_action = {}

local function connect()
  sock = emu.file("rw")
  local err = sock:open("socket." .. CONFIG.py_host .. ":" .. CONFIG.py_port)
  sock_ok = (err == nil)
  if sock_ok then
    rbuf = ""; print("[agent] connected to Python")
    -- 最初に動かし方を知らせる: M <mode> <p1_cpu 0/1>
    pcall(function() sock:write(string.format("M %s %d %d\n", CONFIG.mode, CONFIG.p1_cpu and 1 or 0,
                                                CONFIG.perfect_demo and 1 or 0)) end)
  else
    sock = nil
  end
end

local REG_NAMES = { "D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7",
                    "A0", "A1", "A2", "A3", "A4", "A5", "A6", "SP", "SR", "CURPC" }

local function encode(s)
  local b = s.boss
  local t = { string.format("S %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d %d", s.frame, s.x, s.y, s.slowed and 1 or 0, s.shots, #s.objects,
                            s.gauge, s.gauge_max, s.charging and 1 or 0,
                            s.bombs, s.bombing and 1 or 0, s.bomb_lock and 1 or 0,
                            b and 1 or 0, b and b.x or 0, b and b.y or 0, b and b.hp or 0, b and b.state or 0,
                            s.death_next_hp, s.death_turn, s.death_speed) }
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

local function remote_decide(s)
  if not sock_ok then
    retry_wait = retry_wait - 1
    if retry_wait <= 0 then retry_wait = CONFIG.py_retry; connect() end
    if not sock_ok then return local_decide(s) end
  end
  local ok = pcall(function() sock:write(encode(s)) end)
  if not ok then sock_ok = false; return local_decide(s) end
  -- 返事は「A <bits> <frame>」。遅れて届いた古い返事も含め、届いている返事をすべて読み、いちばん新しいものを使う。
  -- このフレームへの返事が来たらすぐ戻る。py_timeout を過ぎたら、それまでで一番新しい返事のまま進む
  -- （遅れた返事を 1 フレームに 1 つずつ使うと、遅れがずっと残るため）。
  local t0 = os.clock()
  while true do
    local d = sock:read(4096)
    if d and #d > 0 then rbuf = rbuf .. d end
    local got_now = false
    while true do
      local nl = rbuf:find("\n")
      if not nl then break end
      local line = rbuf:sub(1, nl - 1); rbuf = rbuf:sub(nl + 1)
      local wa, wv = line:match("^W%s+(%d+)%s+(%d+)")
      if wa and CONFIG.perfect_demo then
        mem:write_u8(tonumber(wa), tonumber(wv))      -- パーフェクトのデモ: 編隊を出すための書き換え
      end
      local bits, fr = line:match("^A%s+(%d+)%s*(%d*)")
      bits, fr = tonumber(bits), tonumber(fr)
      if bits then
        last_action = decode(bits)
        stats.replies = stats.replies + 1
        if fr == nil or fr == s.frame then got_now = true end
      end
    end
    if got_now then return last_action end
    if os.clock() - t0 > CONFIG.py_timeout then stats.late = stats.late + 1; return last_action end
  end
end

local decide = remote_decide

-- 2P を AI が操作していないとき（記録用）: 状態を送るだけで、返事は待たない（返事を待つと、Python が先読みする間
-- ゲームが遅くなるため）。先頭に「X」の行を付け、Python には考えずに記録だけするよう知らせる。届いている W の行は書き換える
local function send_only(s)
  if not sock_ok then
    retry_wait = retry_wait - 1
    if retry_wait <= 0 then retry_wait = CONFIG.py_retry; connect() end
    if not sock_ok then return end
  end
  local ok = pcall(function() sock:write("X\n" .. encode(s)) end)
  if not ok then sock_ok = false; return end
  local d = sock:read(4096)
  if d and #d > 0 then rbuf = rbuf .. d end
  while true do
    local nl = rbuf:find("\n")
    if not nl then break end
    local line = rbuf:sub(1, nl - 1); rbuf = rbuf:sub(nl + 1)
    local wa, wv = line:match("^W%s+(%d+)%s+(%d+)")
    if wa and CONFIG.perfect_demo then mem:write_u8(tonumber(wa), tonumber(wv)) end
  end
end

-- ---------------------------------------------------------------------------
-- 入力の出力
-- ---------------------------------------------------------------------------
local JOY2 = ports[":edge:joy:JOY2"]
local function set(field, v)
  local f = JOY2.fields[field]
  if f then f:set_value(v and 1 or 0) end
end
local function apply(a)
  set("P2 Up", a.up); set("P2 Down", a.down); set("P2 Left", a.left); set("P2 Right", a.right)
  set(CONFIG.btn_fire, a.fire); set(CONFIG.btn_bomb, a.bomb)
end
local function release_all() apply({}) end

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
    mem:write_u8(0x10B924, math.random(0, 255))
    local a, b = math.random(0, 255), math.random(0, 255)
    mem:write_u8(0x10C012, a); mem:write_u8(0x10D012, a)
    mem:write_u8(0x10C013, b); mem:write_u8(0x10D013, b)
  end
  was_in_round = in_round
end

emu.register_frame_done(function()
  local p1 = ADR.p1_obj
  local in_game = u8(p1 + OBJ.active) ~= 0
  if CONFIG.randomize then randomize_round() end
  if CONFIG.autostart then autostart(in_game) end

  -- 1P をゲームの CPU に操作させる（起動時の RAM 検査を壊さないよう、自機が有効なときだけ書き換える）
  if CONFIG.p1_cpu and in_game and u8(p1 + OBJ.ctrl) == 1 then
    mem:write_u8(p1 + OBJ.ctrl, 2)
  end

  local me = ADR.p2_obj
  if CONFIG.mode == "record" then
    -- 記録だけ: 対戦中は毎フレーム状態を送る（返事は使わない）
    if in_game and u8(me + OBJ.active) ~= 0 then decide(read_state()) end
    return
  end

  -- 起動時の RAM 検査を壊さないよう、2P の自機が有効で CPU のときだけ書き換える
  if u8(me + OBJ.active) ~= 0 and u8(me + OBJ.ctrl) == 2 then
    mem:write_u8(me + OBJ.ctrl, 1)          -- CPU → 人間扱い
    taken = taken + 1
  end

  -- 2P が人間扱い（CPU から切り替えた、または対戦モードで人が参加している）のとき AI が操作する。
  -- 対戦モード（$10D0D1 が 0 以外）は CONFIG.versus が true のときだけ
  if u8(me + OBJ.active) ~= 0 and u8(me + OBJ.ctrl) == 1 and (u8(ADR.p2_joined) == 0 or CONFIG.versus) then
    local s = read_state()
    local a = decide(s)
    apply(a)
    if log and s.frame % CONFIG.log_every == 0 then
      log:write(string.format("f=%d x=%04x y=%04x slowed=%s shots=%d gauge=%04x/%04x charging=%s bombs=%d bombing=%s boss=%s bshots=%d deaths=%d objs=%d in=%s%s%s%s%s%s late=%d\n",
        s.frame, s.x, s.y, tostring(s.slowed), s.shots, s.gauge, s.gauge_max, tostring(s.charging), s.bombs, tostring(s.bombing),
        s.boss and string.format("%04x,%04x,hp%d", s.boss.x, s.boss.y, s.boss.hp) or "-", #s.boss_shots, #s.deaths, #s.objects,
        a.up and "U" or "-", a.down and "D" or "-", a.left and "L" or "-", a.right and "R" or "-",
        a.fire and "F" or "-", a.bomb and "B" or "-", stats.late))
      log:flush()
    end
  else
    release_all()
    -- 2P を AI が操作していないとき（練習メニューの CTRL で 2P を OFF にした、2P に人が参加している など）も、
    -- 対戦中は状態を送り続ける（記録が途切れないように。返事の入力は使わない）
    if CONFIG.send_always and in_game then
      send_only(read_state())
    end
  end
end)

local stop_sub = emu.add_machine_stop_notifier(function()
  if log then log:close() end
end)
