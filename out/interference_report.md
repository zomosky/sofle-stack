# Sofle RGB v2.1 外壳 Blender 自动化几何干涉与净空校验报告

- **校验引擎**：Blender 5.2 (`bmesh` + `mathutils.bvhtree.BVHTree` 三角面精确相交与最小表面净空)
- **总体结果**：**41 / 41 项通过**（失败 0 项）
- **整机 Z 向总高**：顶面 `13.40 mm` ～ 底面 `-12.80 mm`（总厚 `26.20 mm`，兼容 `406080` 大电池与 `2.35 mm` 热插拔焊脚）
- **TH7 无缝顶面与内置盲孔**：顶面 `TH7 (20.90, 27.75)` 射线实测 Z = `13.40 mm`（100% 封闭平整），背面 `Φ3.25 mm` 导胶防转盲孔零干涉
- **内缩防脱复位按键**：按键顶面内缩于底壳外表面以内 `0.45 mm`（静置距 `RSW1` 保留 `0.30 mm` 防预压间隙，按压 `+0.60 mm` 顺畅无刮擦）
- **内置 40×16 亚克力护屏与 OLED 侧向实心隔墙**：顶面一体平齐 Z = `13.40 mm`，内置亚克力顶面 Z = `12.40 mm`（顶盖包覆 `1.00 mm`，对外 0 凸出）；OLED 与首列键帽井实心隔墙实测下部 Z=6.0 为 `1.20 mm`（3 层墙）、上部 Z=9.0 为 `2.09 mm`（5 层墙），零破壁透光
- **底壳内置隐藏磁铁**：底面外皮 Z = `-12.80 mm`，磁铁底面 Z = `-12.05 mm`（封闭光洁底面厚度 `0.75 mm`，外部 0 外露）

| 校验项目 | 结果 | 穿透三角面对数 | 实测最小净空 (mm) | 要求净空 (mm) | 备注 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| Top Shell vs PCB (1.6mm) | **PASS** | 0 | 0.199 | ≥ 0.02 |  |
| Bottom Plate vs PCB (1.6mm) | **PASS** | 0 | 2.200 | ≥ 0.02 |  |
| Bottom Plate vs Kailh Hotswap+Solder (2.35mm) | **PASS** | 0 | 1.099 | ≥ 1.00 | (generous hotswap/pin room) |
| Top Shell vs Kailh Hotswap+Solder (2.35mm) | **PASS** | 0 | 1.906 | ≥ 0.15 |  |
| Bottom Plate vs 406080 Battery (81x60x3.9mm) | **PASS** | 0 | 0.400 | ≥ 0.30 |  |
| Kailh Hotswap+Solder vs 406080 Battery (81x60x3.9mm) | **PASS** | 0 | 2.150 | ≥ 1.10 | (LiPo puncture protection) |
| Top Shell vs 12P Header + nice!nano + USB-C | **PASS** | 0 | 0.251 | ≥ 0.20 | (OLED wall Z6=1.20mm >=1.20, Z9=2.09mm >=2.05) |
| Top Shell vs 4P Header + SSD1306 OLED | **PASS** | 0 | 0.700 | ≥ 0.20 |  |
| Internal 40x16 Acrylic Plate vs SSD1306 OLED | **PASS** | 0 | 0.700 | ≥ 0.30 | (internal drop-in) |
| Top Shell vs TRRS (Y=59.35) & Underside RSW1 Reset | **PASS** | 0 | 0.575 | ≥ 0.15 |  |
| Bottom Plate vs TRRS & PCB-Underside RSW1 Reset | **PASS** | 0 | 2.188 | ≥ 0.20 | (unobstructed bottom Reset slot) |
| Top Shell vs EC11 Encoder + Φ19mm Knob | **PASS** | 0 | 0.643 | ≥ 0.50 |  |
| Top Shell vs 29x MX Switch Housings | **PASS** | 0 | 0.050 | ≥ 0.02 |  |
| Top Shell vs Cherry Keycaps (Rest) | **PASS** | 0 | 0.500 | ≥ 0.45 | (>=0.50mm to 18.2mm Col-1 keycaps) |
| Top Shell vs Cherry Keycaps (4.0mm Pressed) | **PASS** | 0 | 0.200 | ≥ 0.15 | (4mm travel) |
| Top Shell vs OEM Keycaps (Rest) | **PASS** | 0 | 0.500 | ≥ 0.45 | (>=0.50mm to 18.2mm Col-1 keycaps) |
| Top Shell vs OEM Keycaps (4.0mm Pressed) | **PASS** | 0 | 0.500 | ≥ 0.40 | (4mm travel) |
| EC11 Φ19mm Knob vs Cherry Keycaps (Pressed) | **PASS** | 0 | 2.431 | ≥ 0.80 |  |
| EC11 Φ19mm Knob vs OEM Keycaps (Pressed) | **PASS** | 0 | 2.285 | ≥ 0.80 |  |
| Back-to-Back: Right Feet vs Docked Left Bottom | **PASS** | 0 | 0.500 | ≥ 0.35 | (4-corner avoidance dimple) |
| Back-to-Back: Docked Left Feet vs Right Bottom | **PASS** | 0 | 0.500 | ≥ 0.35 | (4-corner avoidance dimple) |
| Back-to-Back: Right Feet vs Docked Left Feet | **PASS** | 0 | 4.373 | ≥ 2.50 | (displaced non-colliding) |
| Back-to-Back: Right Screws vs Docked Left Bottom | **PASS** | 0 | 0.500 | ≥ 0.25 | (recessed countersink) |
| Back-to-Back: Docked Hidden Magnets Coaxial Gap | **PASS** | 0 | 1.500 | ≥ 1.20 | (closed 0.75mm skin -> 2x skin gap) |
| Shell (Top+Bot) vs Mated USB-C Cable + 13x7.5mm Boot | **PASS** | 0 | 1.450 | ≥ 0.80 | (top=1.45mm, bot=5.06mm) thick charging boot |
| 4x M2x12 Brass Standoffs vs PCB/406080/Hotswap/Switches | **PASS** | 0 | 0.450 | ≥ 0.25 | (pcb=0.45mm, bat=5.58mm, hotswap=1.14mm, sw=0.98mm) TH3/4/6/7 |
| Internal 40x16 Acrylic vs Top Pocket (0 Protrusion) | **PASS** | 0 | 0.100 | ≥ 0.08 | (0.30mm XY + sub-flush roof=1.00mm, 0 protrusion) |
| Bottom Plate vs Underside MX1.25 2P + ON/OFF Envelope | **PASS** | 0 | 3.001 | ≥ 1.00 | (deep pocket Z=-8.60) |
| Top Shell vs Underside MX1.25 2P + ON/OFF Envelope | **PASS** | 0 | 4.737 | ≥ 0.30 | (clear of top rim/arch) |
| Top Foam Plate vs 50x KiCad SMD + 29x Per-Key LEDs | **PASS** | 0 | 0.450 | ≥ 0.40 | (integrated sandwich-foam SMD relief) |
| Top Foam Plate vs 29x MX North/South Snap-In Clips | **PASS** | 0 | 0.100 | ≥ 0.08 | (0.10mm latch Z + 0.40mm XY pocket) |
| Shell (Top+Bot) vs Mated Φ8.4mm TRRS Plug (Y=59.35) | **PASS** | 0 | 0.799 | ≥ 0.70 | (top=0.80mm, bot=2.32mm) concentric Φ10.0 bore |
| Top Shell vs 3x Φ4.2mm Screwdriver Shafts + TH7 Closed | **PASS** | 0 | 0.100 | ≥ 0.08 | (TH3/4/6 open; TH7 top sealed Z=13.40mm) |
| Top Shell vs 3x M2x6 KM Screws & TH7 Blind Standoff | **PASS** | 0 | 0.024 | ≥ 0.02 | (km_3x=0.140mm, th7_blind_socket=0.024mm) |
| Captive Reset Plunger vs Bottom Shell (Rest & +0.6mm) | **PASS** | 0 | 0.209 | ≥ 0.18 | (rest=0.209mm, press=0.249mm, recess=0.45mm) |
| Captive Reset Plunger vs RSW1 / PCB / Docked Bottom | **PASS** | 0 | 0.300 | ≥ 0.25 | (rsw1_rest=0.300mm, press_pcb=2.20mm, docked=1.34mm) |
| ALPS Back-Mount Extended Slider (ON & OFF) vs Shells/PCB | **PASS** | 0 | 0.150 | ≥ 0.14 | (top=0.35mm, bot_glide=0.15mm, pcb=0.20mm, hook=2.45mm vs lift=0.25mm, tail=12.75mm) |
| ALPS Back-Mount Extended Slider (ON & OFF) vs USB-C/MX1.25 | **PASS** | 0 | 0.125 | ≥ 0.10 | (usbc_boot=0.60mm, alps_fork=0.125mm, mx125_front=0.70mm, mx125_under_z=1.10mm) |
| TPU Dual-Seal TRRS Dust Plug vs Shells & MJ-4PP-9 | **PASS** | 0 | 0.199 | ≥ 0.15 | (core=0.20mm, tpu_lip=+0.10mm/side, jack=0.41mm, face_X=-0.90mm) |
| EC11 Self-Locking Knob (Rest & -0.5mm) vs Shell & D-Shaft | **PASS** | 0 | 0.500 | ≥ 0.45 | (well=0.80mm, body_click=0.50mm, collar=0.07mm, cap=2.51mm, flex_pad=+0.14mm, crush=+0.08mm) |
| Top-Mount Extended Power Slider (ON & OFF) vs Shells/USB-C | **PASS** | 0 | 0.100 | ≥ 0.10 | (top=0.35mm, bot=0.15mm, pcb=0.15mm, alps=0.100mm, usbc=0.40mm, mx125=0.70/z1.10mm, hook=2.45/lift=0.25mm) |
