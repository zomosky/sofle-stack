# 改进版 Sofle RGB v2.1 PCB × 外壳 v4 自动化三维机械兼容性核验报告

- **外壳约束真源**：`pcb/mech/shell_v4_constraints.json`
- **PCB 规格输入**：`pcb/spec/improved_sofle_v21_spec.json`（共解析 `123` 个器件/安装孔）
- **核验范围**：右手装配（`F.Cu` 顶 / `B.Cu` 底）+ 左手翻面镜像装配（沿 `X=71.6851 mm` 镜像，`B.Cu` 顶 / `F.Cu` 底）
- **总体结论**：**ALL PASS** — 通过 `45` 项 / 失败 `0` 项 / 告警 `0` 项（总计 `45` 项）

| 分组 | 核验项目 | 左右手 | 结果 | 实测值 | 要求边界 | 详情 / 定位 |
| :--- | :--- | :---: | :---: | :--- | :--- | :--- |
| A. Board Outline | PCB Edge.Cuts bounding box | both | **PASS** | 143.3702 x 111.7500 mm (Δ=0.0000, 0.0000) | 143.3702 x 111.7500 mm (±0.05) |  |
| A. Board Outline | PCB thickness | both | **PASS** | 1.60 mm | 1.60 mm (±0.05) |  |
| A. Board Outline | Edge.Cuts contour deviation vs v4 | both | **PASS** | max_dev=0.0000 mm (35 pts) | <= 0.05 mm |  |
| A. Board Outline | 36x SK6812MINI-E cutouts vs Edge.Cuts & TH3-7 | both | **PASS** | count=36, issues=0 | 36 cutouts, >=0.80mm from edge, clear of TH3-7 |  |
| B. Switches & EC11 | All 29 MX switches present & aligned (incl. SW26 1.5U) | both | **PASS** | found=29/29, max_xy_err=0.0000mm (0.000mm), max_rot_err=0.00° | 29/29, XY <= 0.05mm, rot <= 0.15° |  |
| B. Switches & EC11 | EC11 Rotary Encoder (SW25) alignment | both | **PASS** | SW25 at (17.900, 42.250), err=0.0000mm | (17.90, 42.25) ±0.05mm |  |
| C. Mounting Holes | TH3 center & Φ4.1mm drill | both | **PASS** | (47.875, 89.675) err=0.0000mm, drill=Φ4.10mm | (47.875, 89.675) ±0.05mm, Φ4.10mm |  |
| C. Mounting Holes | TH4 center & Φ4.1mm drill | both | **PASS** | (124.125, 84.975) err=0.0000mm, drill=Φ4.10mm | (124.125, 84.975) ±0.05mm, Φ4.10mm |  |
| C. Mounting Holes | TH6 center & Φ4.1mm drill | both | **PASS** | (124.075, 46.725) err=0.0000mm, drill=Φ4.10mm | (124.075, 46.725) ±0.05mm, Φ4.10mm |  |
| C. Mounting Holes | TH7 center & Φ4.1mm drill | both | **PASS** | (20.900, 27.750) err=0.0000mm, drill=Φ4.10mm | (20.900, 27.750) ±0.05mm, Φ4.10mm |  |
| C. Mounting Holes | TH5 center & Φ4.1mm drill | both | **PASS** | (47.925, 49.175) err=0.0000mm, drill=Φ4.10mm | (47.925, 49.175) ±0.05mm, Φ4.10mm |  |
| C. Mounting Holes | TH3/4/6/7 (Φ5.4) & TH5 (Φ5.0) body keepout (right) | right | **PASS** | 0 intrusion(s) | 0 intrusions |  |
| C. Mounting Holes | TH3/4/6/7 (Φ5.4) & TH5 (Φ5.0) copper pad keepout (right) | right | **PASS** | 0 pad intrusion(s) | 0 pad intrusions |  |
| C. Mounting Holes | TH3/4/6/7 (Φ5.4) & TH5 (Φ5.0) body keepout (left) | left | **PASS** | 0 intrusion(s) | 0 intrusions |  |
| C. Mounting Holes | TH3/4/6/7 (Φ5.4) & TH5 (Φ5.0) copper pad keepout (left) | left | **PASS** | 0 pad intrusion(s) | 0 pad intrusions |  |
| D. Ports & Alignment | ProMicro U1 cavity & USB-C boot clearance (right) | right | **PASS** | cx=18.65, cav_gap=(+1.21, +0.21)mm (18mm_clone=+0.10mm), boot_gap=(+1.80, +1.20)mm, Z_top=7.20 | cav_gap >= 0.15mm (clone >= 0.08mm), boot_gap >= 0.80mm, Z_top <= 7.40mm |  |
| D. Ports & Alignment | ProMicro U1 cavity & USB-C boot clearance (left) | left | **PASS** | cx=17.75, cav_gap=(+0.31, +1.11)mm (18mm_clone=+0.20mm), boot_gap=(+0.90, +2.10)mm, Z_top=7.20 | cav_gap >= 0.15mm (clone >= 0.08mm), boot_gap >= 0.80mm, Z_top <= 7.40mm |  |
| D. Ports & Alignment | TRRS J2 barrel alignment & Φ8.4 plug clearance (right) | right | **PASS** | barrel_Y=59.35 (Δ=0.00mm), plug_radial_gap=0.80mm, Z_top=5.00 | |Y - 59.35| <= 0.40mm (plug_gap >= 0.40mm), Z <= 6.20mm |  |
| D. Ports & Alignment | TRRS J2 barrel alignment & Φ8.4 plug clearance (left) | left | **PASS** | barrel_Y=59.35 (Δ=0.00mm), plug_radial_gap=0.80mm, Z_top=5.00 | |Y - 59.35| <= 0.40mm (plug_gap >= 0.40mm), Z <= 6.20mm |  |
| D. Ports & Alignment | OLED/nice!view J3 (6P CS) cavity & acrylic Z (right) | right | **PASS** | Y=72.15, 6P_hdr_X=[10.79,26.03], hdr_gap=(2.24,1.72), nv14_gap=(4.13,1.07), nv_Z=10.60 | Y=72.15±0.15, hdr_gap>=1.50, nv14_gap>=1.00, Z<=10.65 (<10.70) |  |
| D. Ports & Alignment | OLED/nice!view J3 (6P CS) cavity & acrylic Z (left) | left | **PASS** | Y=72.15, 6P_hdr_X=[10.79,26.03], hdr_gap=(2.24,1.72), nv14_gap=(1.59,3.61), nv_Z=10.60 | Y=72.15±0.15, hdr_gap>=1.50, nv14_gap>=1.00, Z<=10.65 (<10.70) |  |
| D. Ports & Alignment | RSW1 underside Reset window & edge margin (right) | right | **PASS** | (7.90, 69.25) err=0.00mm, body=3.0x5.2, bot=2.00mm, edge_gap=+0.23mm, in_slot=True | (7.90, 69.25) ±0.30, bot<=3.40, edge>=0.15, inside 5.2x8.2 slot |  |
| D. Ports & Alignment | RSW1 underside Reset window & edge margin (left) | left | **PASS** | (7.90, 69.25) err=0.00mm, body=3.0x5.2, bot=2.00mm, edge_gap=+0.23mm, in_slot=True | (7.90, 69.25) ±0.30, bot<=3.40, edge>=0.15, inside 5.2x8.2 slot |  |
| D. Ports & Alignment | CN1 MX1.25 2P alignment & deep pocket (right) | right | **PASS** | CN1_R at (18.40, 98.50) err=0.00mm, Z_min=-3.45mm, in_pocket=True | (18.40, 98.50) ±0.60mm, installed_bottom, Z>=-7.60mm inside pocket |  |
| D. Ports & Alignment | CN1 MX1.25 2P alignment & deep pocket (left) | left | **PASS** | CN1_L at (18.40, 98.50) err=0.00mm, Z_min=-3.45mm, in_pocket=True | (18.40, 98.50) ±0.60mm, installed_bottom, Z>=-7.60mm inside pocket |  |
| D. Ports & Alignment | ON/OFF Power Switch alignment & pocket (right) | right | **PASS** | SW_PWR_R at (18.40, 107.30) err=0.30mm, Z_min=-3.00mm, in_pocket=True | (18.40, 107.00) ±0.60mm, installed_bottom, Z>=-5.40mm inside pocket |  |
| D. Ports & Alignment | ON/OFF Power Switch alignment & pocket (left) | left | **PASS** | SW_PWR_L at (18.40, 107.30) err=0.30mm, Z_min=-3.00mm, in_pocket=True | (18.40, 107.00) ±0.60mm, installed_bottom, Z>=-5.40mm inside pocket |  |
| E. 3D Envelopes & Zones | All components inside PCB Edge.Cuts (right) | right | **PASS** | 0 outside | 0 outside |  |
| E. 3D Envelopes & Zones | Top-side (+Z) integrated sandwich-foam clearance (right) | right | **PASS** | 0 clash(es) (checked 40 top parts) | 0 clashes with Z=0.30mm foam |  |
| E. 3D Envelopes & Zones | 406080 Battery Bay underside Z >= -3.95mm (right) | right | **PASS** | 0 violation(s) | all <= 2.35mm (>=1.25mm LiPo safety gap) |  |
| E. 3D Envelopes & Zones | Bottom perimeter locating lip clearance (right) | right | **PASS** | 0 clash(es) | 0 clashes with Z=-3.80mm edge lip |  |
| E. 3D Envelopes & Zones | Bottom shell floor clearance (right) | right | **PASS** | 0 clash(es) | 0 clashes with bottom interior floor |  |
| E. 3D Envelopes & Zones | Underside component-to-component overlap (right) | right | **PASS** | 0 overlap(s) (checked 134 underside items) | 0 overlaps |  |
| E. 3D Envelopes & Zones | All 48 U1 pads (Set A+B) clearance to underside SMDs (right) | right | **PASS** | 0 clash(es) | >= 0.20mm to all 48 U1 pads |  |
| E. 3D Envelopes & Zones | All copper pads >= 0.25mm inside Edge.Cuts (right) | right | **PASS** | 0 violation(s) (min=+0.795mm at RSW1.pad1) | >= 0.25mm JLCPCB copper-to-edge |  |
| E. 3D Envelopes & Zones | All components inside PCB Edge.Cuts (left) | left | **PASS** | 0 outside | 0 outside |  |
| E. 3D Envelopes & Zones | Top-side (+Z) integrated sandwich-foam clearance (left) | left | **PASS** | 0 clash(es) (checked 40 top parts) | 0 clashes with Z=0.30mm foam |  |
| E. 3D Envelopes & Zones | 406080 Battery Bay underside Z >= -3.95mm (left) | left | **PASS** | 0 violation(s) | all <= 2.35mm (>=1.25mm LiPo safety gap) |  |
| E. 3D Envelopes & Zones | Bottom perimeter locating lip clearance (left) | left | **PASS** | 0 clash(es) | 0 clashes with Z=-3.80mm edge lip |  |
| E. 3D Envelopes & Zones | Bottom shell floor clearance (left) | left | **PASS** | 0 clash(es) | 0 clashes with bottom interior floor |  |
| E. 3D Envelopes & Zones | Underside component-to-component overlap (left) | left | **PASS** | 0 overlap(s) (checked 134 underside items) | 0 overlaps |  |
| E. 3D Envelopes & Zones | All 48 U1 pads (Set A+B) clearance to underside SMDs (left) | left | **PASS** | 0 clash(es) | >= 0.20mm to all 48 U1 pads |  |
| E. 3D Envelopes & Zones | All copper pads >= 0.25mm inside Edge.Cuts (left) | left | **PASS** | 0 violation(s) (min=+0.795mm at RSW1.pad1) | >= 0.25mm JLCPCB copper-to-edge |  |
| F. Magnets & Standoff Seats | 6x hidden magnets M1..M6 Z clearance (right) | right | **PASS** | 0 clash(es) | gap >= 1.00mm above magnet top Z=-10.05mm |  |
| F. Magnets & Standoff Seats | 6x hidden magnets M1..M6 Z clearance (left) | left | **PASS** | 0 clash(es) | gap >= 1.00mm above magnet top Z=-10.05mm |  |
