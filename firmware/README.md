# Sofle RGB v2.1 改进版 — 本地 ZMK 固件工程

本目录是配套本仓库可逆改进版 PCB（[`pcb/DESIGN_SPEC.md`](../pcb/DESIGN_SPEC.md)）的 ZMK 无线固件工程，支持通过本地 Docker 一键编译左手、右手及配对重置 `.uf2` 文件，不需要依赖 GitHub Actions 排队构建。

---

## 1. 适配硬件基线

| 项目 | 硬件规格 | 固件映射与说明 |
| :--- | :--- | :--- |
| **主控板** | ProMicro nRF52840 / nice!nano v2 | ZMK board 目标：`nice_nano@2.0.0//zmk`（左手 Central，右手 Peripheral） |
| **RGB 灯链** | 每半手 36 颗 `SK6812MINI-E`（`P0.06` / `spi3`） | `[0]` 内侧 `D37`、`[1..6]` 底灯、`[7..35]` 轴灯（左手 `CAPS` 键 `SW18` = index 9） |
| **电源开关** | ALPS `SSSS811101`（额定 `300 mA`）+ `406080` 3500 mAh | 电池默认 ECO `≤ 20 mA`，按键解锁 `BST!` `≤ 140 mA`，双边 USB 自动解锁 `260 mA` |
| **OLED 屏幕** | 0.91 寸 SSD1306（128×32，I2C `P0.17 / P0.20`） | 竖屏 `32×128` 像素级绘制，8 套模式（含双屏联动大眼与跨屏小猫）+ 30 秒自动轮播 |
| **旋转编码器** | 双侧 `EC11E`（`P0.31 / P0.29` + `SW25` 下压） | 默认左旋钮调音量/静音，右旋钮翻页/切换 OLED 模式；`ADJUST` 层调 RGB 亮度与色相 |

> **电气说明**：这块 PCB 上 36 颗 `SK6812MINI-E` 与 OLED 共用主控 `Pin 21 (VCC)`。固件里关掉了 ZMK 原生 `CONFIG_ZMK_RGB_UNDERGLOW_EXT_POWER`，防止关灯时连带把 OLED 断电黑屏；改为只在进入 **5 分钟深度休眠** 时通过 `P0.13 (EXT_POWER)` 统一切断 `VCC` 轨，消除 36 颗灯珠的静态待机漏电。

---

## 2. 功能清单

### 2.1 独立 RGB 控制、三档电流限制与状态指示灯

- **开机默认关闭氛围灯**：防止重启或放包里白耗电，需要时在 `ADJUST` 层一键开关，左右手通过 BLE 同步。
- **13 种灯效**（按 `EFF+ / EFF-` 循环切换，左右手同步）：
  - **敲击互动**：`RIP` 单键涟漪余晖（默认）、`CRS` 十字激光、`SPL` 全盘彩虹冲击波；
  - **动态流光**：`RBM` 横向彩虹波、`PIN` 360° 彩虹风车、`BCN` 同心彩虹灯塔、`AUR` 双色极光波浪、`SWL` 蛇形流光、`RDR` 数字雨；
  - **常亮与低密氛围**：`STR` 萤火星空、`BRH` 缓慢呼吸、`SLD` 纯色（饱和度调到 0% 即纯白光）、`UDG` 仅底灯。
- **HSB 与动态调节**（左右手同步 + 断电记忆 + OLED 弹窗提示 + 支持 ZMK Studio 绑定）：
  - 色相 `HUE ±10°`（36 级）、饱和度 `SAT ±10%`、亮度 `BRT ±5%`（20 级）、速度 `SPD`（1–5 档）、敲击余晖衰减 `DECAY`（`SHRT / MID / LONG`）。
- **三档电源保护（`ECO` / `RGB_BST` / `USB+`）**：
  - **电池默认 `ECO`（`BAT!`）**：亮度上限 `55%`、总电流限幅 `20 mA` 并降低全板灯效密度，优先保无线续航（冷启动或深休眠唤醒自动回此档）；
  - **电池高亮度档（`ADJUST` 层 `RGB_BST` → `BST!`）**：按 `&sofle_rgb SRGB_BOOST` 放开 36 颗全密度，同时把上限锁在 `140 mA` / 亮度 `75%`，防止过载 ALPS `SSSS811101` 开关和电池（重启自动回 `ECO`）；
  - **双边 USB 供电自动解锁（`USB+`）**：只有**左右手同时插上 USB-C**（电脑、Hub 或 5V 充电头均可）时，左右手才通过 BLE 同步解锁到 `260 mA` / 亮度 `100%` / 36 颗全密度；只插单边时两边统一维持电池档，避免左右亮度不一致。
  - **硬件提醒**：装锂电池跑 ZMK 无线时**不要插 TRRS 线**（TRRS 不传 5V 充电电，还会把两颗主控的 3.3V LDO 输出直接短接）。
- **一键查电底灯进度条（`BATTBG`）**：在 `ADJUST` 层按 `BATTBG`（`&sofle_rgb SRGB_BATT`），左右手各自用底部 6 颗底灯 `D31..D36` 显示 1–6 格电量（绿 >60% / 琥珀 26–60% / 红 ≤25%），亮 2.2 秒自动熄灭并同步在 OLED 弹出精确百分比。
- **独立状态指示灯（氛围灯关闭时照常工作）**：
  - **Caps Lock**（同步系统真实 HID 状态）：点亮左手 `SW18`（Caps 轴灯，index 9）和左右手 `D37`（index 0）为珊瑚红，关闭即灭；
  - **切层提示**：`LOWER` 青色、`RAISE` 琥珀金、`ADJUST` 紫罗兰（显示在 `D37`，不遮挡 Caps 警示）；
  - **蓝牙/USB 切换脉冲**：切输出通道时在 `D37` 短闪 1.2 秒（翠绿=已连、冰蓝=配对/未连、暖白=USB）；
  - **低电量提醒**：电量 `≤ 15%` 且未插 USB 时每 6 秒轻闪暗红。

### 2.2 两级休眠、自适应降帧与便携盒软关机

- **OLED 动态降帧**：操作时 8 FPS 渲染；无按键超过 5 秒且停在非持续动画页（Bongo 静止/打盹、WPM 静态、Luna 坐姿）时自动降到约 `1.6 FPS` 省电，任意按键、旋钮或弹窗立刻切回 8 FPS。
- **浅休眠（2 分钟）**：关闭 OLED 与 RGB 氛围灯，任意按键唤醒。
- **深休眠（5 分钟）**：进入 nRF52840 System OFF，自动关断 `EXT_POWER`（`VCC` 断电，消除静态漏电），任意按键 0.3 秒内唤醒。
- **软关机（Soft Off，装包防误触）**：在 `ADJUST` 层长按 1 秒 `SOFTOF`，左右手同步切断 `VCC` 进入微安级掉电。软关机已关闭键帽唤醒，装进便携盒压到键帽也不会误开机；下次使用时**轻按底壳背面 `RSW1` 复位微动**（或插一下 USB）即可唤醒。

### 2.3 ZMK Studio 图形化改键

- 左手固件内置 `CONFIG_ZMK_STUDIO=y` 且关闭了锁定（`CONFIG_ZMK_STUDIO_LOCKING=n`），同时注册了 60 键物理布局及 `&sofle_rgb`、`&sofle_oled` 行为菜单。
- **使用方法**：用 USB-C 或蓝牙把**左手**连上电脑，打开 [https://zmk.studio](https://zmk.studio)（或桌面版 ZMK Studio）直接连接即可改键并保存，无需在键盘上额外按解锁组合键。

### 2.4 竖屏 OLED 8 套模式与双屏联动

![OLED 8 套页面预览](./oled_preview.png)

- **顶部常驻状态栏**：输出通道（`USB` / `BT1..5` 与连接态）、左右手电量（`L / R`）、当前层反白块、`CAPS` 指示块和 RGB 状态点。
- **自动轮播与双进度条**：
  - 底部进度条（`Y=126`）：开启自动轮播时推进至满格同步切换下一页，可在 `ADJUST` 层用 `O_SPD- / O_SPD+` 在 `10S / 20S / 30S / 1MIN / 2MIN / 5MIN` 6 档间切换并记忆；
  - 顶部进度条（`Y=38`）：2 分钟浅休眠倒计时条，最后 15 秒轻闪提示；
  - 按 `O_AUTO` 开关轮播，按 `P1..P8` 或 `OLED_L / OLED_R` 固定单页，按右旋钮（`OLED_NEXT`）手动翻页并重置轮播计时。
- **8 个页面**：
  1. `PET`（Bongo Cat）：打字时左右爪交替拍桌，高速输入显示 `FAST!`，闲置 10 秒趴桌打盹。
  2. `WPM`（速度波形与里程表）：28 列滚动 WPM 波形、当前 WPM 与本次峰值 `P`，以及本次开机累计按键数 `KEYS`（每满 1000 键弹窗）。
  3. `DASH`（仪表盘）：显示 RGB 模式、估算电流（`mA`）、供电保护档（`BAT! / BST! / USB+`）和开机时长，带星空防烧屏微动画（整屏每 30 秒自动 `±1 px` 偏移）。
  4. `LUNA`（像素小狗）：随输入状态在坐姿（`SIT`）、散步（`WALK`）、奔跑（`RUN!`）间切换，开 Caps Lock 时进入狂吠模式。
  5. `MTRX`（数字雨）：6 列像素数字雨，敲键注入加速亮滴，底部显示十六进制实时按键计数。
  6. `RADR`（多普勒雷达与天气）：圆形雷达扫描回波，下方天气随输入强度在晴天（`CLEAR`）、多云细雨（`CLOUD`）、雷暴（`STORM`）间切换。
  7. `EYES`（双屏联动大眼）：左右屏各画一只眼睛，通过 BLE 同步相位——按左手键双眼向左瞄、按右手键向右瞄、同步眨眼、切层笑眼、Caps Lock 怒眉、高速输入星星眼、闲置闭眼打盹，偶尔触发单眼 Wink 和斗鸡眼。
  8. `WALK`（双屏跨屏小猫）：把两块 OLED 拼成跨越中缝的 68 px 连续舞台，小猫和云朵可以从左屏走出中缝再进入右屏；小猫在左屏时右屏飘出小鱼干诱饵，敲哪半键盘就朝哪边加速跑，闲置 14 秒后原地蜷缩，另一屏切弯月。
- **操作弹窗**：拧旋钮、调 RGB、切 OLED 页面、切换 Caps Lock 或连接通道时，屏幕中央会弹出 1.4 秒提示框。

---

## 3. 默认键位速查

### Layer 0 (`BASE`)

```text
|  ESC  |  1  |  2  |  3   |  4    |  5    |               |  6    |  7    |  8    |  9   |  0   | BSPC |
|  TAB  |  Q  |  W  |  E   |  R    |  T    |               |  Y    |  U    |  I    |  O   |  P   |  \   |
| CAPS* |  A  |  S  |  D   |  F    |  G    |               |  H    |  J    |  K    |  L   |  ;   |  '   |
| SHIFT |  Z  |  X  |  C   |  V    |  B    | MUTE | | OLED |  N    |  M    |  ,    |  .   |  /   | RET  |
              | CTL | OPT  | CMD   | FUNC  | SPC  | | RET  | RAISE | CMD   | OPT   | SHFT |
```

- 左旋钮：音量加/减，下压静音；右旋钮：上下翻页，下压循环切换 OLED 页面。

### Layer 3 (`ADJUST` — 同时按住 `FUNC + RAISE`)

```text
| BTCLR | BT1 | BT2 | BT3  |  BT4  |  BT5  |               |OUT_TOG|       |       |RESET |      | BOOT |
|RGB_TOG| EFF+| HUI+| SAI+ | BRI+  | SPD+  |               | P1:PET| P2:WPM| P3:DSH|P4:LUN|P5:MTX|P6:RDR|
|RGB_BST| EFF-| HUD-| SAD- | BRD-  | SPD-  |               |OLED_L |OLED_R |OLED_NX|P7:EYE|P8:WLK|SOFTOF|
|RGB_IND|DECAY|BATT |      |       |       |RGBTOG| |OLEDNX|O_AUTO |O_SPD- |O_SPD+ |      |      |      |
```

- `ADJUST` 层旋钮：左旋钮调 RGB 亮度，右旋钮调 RGB 色相。

---

## 4. 本地 Docker 编译

确认 Docker Desktop 运行后，在 `firmware/` 目录执行：

```bash
cd firmware

# 一键编译全部 3 个固件（左手 Studio + 右手 + settings_reset）
./build_local.sh

# 修改 config/sofle.keymap 或 config/sofle.conf 后按需增量编译
./build_local.sh left
./build_local.sh right
```

编译产物输出至 [`out/`](./out/)：

- `sofle_v21_left_studio.uf2`：刷入**左手**（主手 Central，带 ZMK Studio）
- `sofle_v21_right.uf2`：刷入**右手**（副手 Peripheral）
- `sofle_v21_settings_reset.uf2`：首次配对异常或需要清蓝牙绑定时刷入

> 需要走代理拉取依赖时，可传入环境变量：`ZMK_DOCKER_PROXY=http://host.docker.internal:7890 ./build_local.sh update`。

---

## 5. 刷机与左右手首次配对

1. **进入 Bootloader**：用 USB-C 线连接单侧主控，快速双击 PCB 背面 `RSW1` 复位微动（或触发 `&bootloader`），电脑弹出名为 `NICENANO` 的虚拟 U 盘。
2. **先清空旧配对**（首次装机建议）：分别把 `sofle_v21_settings_reset.uf2` 拖进左右手的 `NICENANO` 盘，等待自动重启。
3. **刷入正式固件**：再次双击进入 Bootloader，分别把 `sofle_v21_left_studio.uf2` 拖进左手、`sofle_v21_right.uf2` 拖进右手。
4. **左右手自动配对**：同时打开两边电源开关（或都通电），等 3–5 秒，右手 OLED 顶部由 `R-SRC` 变为 `R-LNK` 即配对成功。
5. **屏幕方向调整**：如果装好后 OLED 画面倒置 180°，把 [`config/sofle.conf`](./config/sofle.conf) 里的 `CONFIG_SOFLE_OLED_ROTATE_270=y` 改成 `=n`，重新运行 `./build_local.sh` 再刷即可。
