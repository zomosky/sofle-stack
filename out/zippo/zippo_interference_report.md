# Sofle 3D 打印优化版（Z 对称平卧分体）曲面鹅卵石 Zippo 收纳壳 BVH 验证报告

- **校验引擎**：Blender 5.2（`bmesh` + `BVHTree` 精确三角面穿透与最小净空扫描）+ `trimesh` FDM 悬垂角定量审计
- **总体结果**：**91 / 91 项通过**（失败 0 项）
- **外廓包络**：`212.68 × 157.42 × 99.6 mm`（前后 Z 对称分体 + `<=33°` 幂函数鹅卵石弧面 + 连续止口唇边 + 6 颗背部隐藏沉头 `M3×16` 紧固螺丝 + 3 颗 `D4×L25-M3` 塞打螺丝）
- **证据边界**：本报告为基于参数化 CAD 网格的离线几何、运动学与悬垂角审计，不等同于实物 FDM 打印公差、耗材收缩或真机装机手感验收。

## 一、FDM 打印悬垂审计（Bambu X2D 实测打印姿态）

| 零件 | 打印尺寸 (mm) | >45° 悬垂面积 (mm²) | 占表面积比 | >55° 悬垂面积 (mm²) | 备注 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `zippo_body_front` | `[160.39, 163.7, 49.72]` | 480.5 | 0.54% | 479.6 | Crown-down flat; 1:1 assembled keycaps line-art inlay (0.40mm 2-layer flush!) |
| `zippo_body_back` | `[160.39, 163.7, 51.72]` | 394.1 | 0.43% | 393.9 | Crown-down flat; 1:1 simplified PCB X-ray copper+silkscreen inlay (clears all M3x16 holes!) |
| `zippo_lid_front` | `[65.27, 171.8, 49.72]` | 331.4 | 0.86% | 331.4 | Crown-down flat; 1:1 OLED + orange EC11 knob + thumb keycaps inlay |
| `zippo_lid_back` | `[65.27, 171.8, 51.72]` | 294.8 | 0.74% | 294.8 | Crown-down flat; 1:1 MCU 24-pin + EC11 + TRRS PCB X-ray inlay |
| `zippo_latch_arm` | `[52.9, 10.4, 18.2]` | 0.0 | 0.00% | 0.0 | Side-lying; rigid 90° shear lock + 2x Φ6x2 45°-teardrop magnets (0% overhang, zero wear!) |
| `zippo_cable_drawer` | `[31.9, 71.74, 67.3]` | 66.1 | 0.22% | 63.6 | Flat on -Z floor; anti-drop detent + cable-retain lip + flush dual-head USB-C cable icon! |
| `zippo_liner_body_front` | `[98.0, 113.0, 8.0]` | 0.0 | 0.00% | 0.0 | Flat on bed (0% overhang) |
| `zippo_liner_body_back` | `[98.0, 113.0, 8.0]` | 0.0 | 0.00% | 0.0 | Flat on bed (0% overhang) |
| `zippo_liner_lid_front` | `[33.07, 127.87, 8.0]` | 0.0 | 0.00% | 0.0 | Flat on bed (0% overhang); Φ28mm tall-knob cutout |
| `zippo_liner_lid_back` | `[33.07, 127.87, 8.0]` | 0.0 | 0.00% | 0.0 | Flat on bed (0% overhang); Φ28mm tall-knob cutout |
| `zippo_top_pad` | `[50.0, 58.0, 3.6]` | 0.0 | 0.00% | 0.0 | Flat on bed (0% overhang) |
| `zippo_arch_rail` | `[82.0, 5.08, 35.0]` | 0.0 | 0.00% | 0.0 | Flat on bed (0% overhang); curved +Y arch waist guide |
| `zippo_axis_pin_printable` | `[33.4, 7.0, 4.83]` | 0.0 | 0.00% | 0.0 | Flat D-face on bed; replaces all 3x D4xL25-M3 shoulder bolts |

## 二、Blender 5.2 全量静态与运动学 BVH 校验明细

| 分组 | 校验项 | 状态 | 穿透三角对 | 实测最小净空 (mm) | 要求下限 (mm) | 备注 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| A-ZSplit | Z-Split Body Join: Front vs Back (Tongue & Groove) | **PASS** | 0 | 0.160 | 0.10 |  |
| A-ZSplit | Z-Split Lid Join: Front vs Back (Tongue & Groove) | **PASS** | 0 | 0.160 | 0.10 |  |
| A-ZSplit | 4x Body M3x16 Tie-Bolts+Nuts vs Body Front+Back | **PASS** | 0 | 0.100 | 0.04 |  |
| A-ZSplit | 2x Lid M3x16 Tie-Bolts+Nuts vs Lid Front+Back | **PASS** | 0 | 0.100 | 0.04 |  |
| A-Closed | Closed Pebble Shell: Body vs Lid (Seam, Hinge & Lip) | **PASS** | 0 | 0.200 | 0.15 |  |
| A-Closed | Closed Latch: 90° Rigid Shear Hook vs Body Catch Lug | **PASS** | 0 | 0.258 | 0.20 | (zero-wear + mag lock) |
| A-Closed | Closed Latch: Latch Arm vs Lid Pivot Ears | **PASS** | 0 | 0.400 | 0.30 |  |
| A-Closed | Closed Magnetic Cable Drawer vs Body Tunnel & Bulkhead | **PASS** | 0 | 0.200 | 0.15 | (bottom +X slide + detent) |
| A-Closed | Body Full-Coverage TPU Liners vs Body Cavity | **PASS** | 0 | 0.080 | 0.05 |  |
| A-Closed | Lid TPU Liners & Top Pad vs Lid Cavity | **PASS** | 0 | 0.080 | 0.05 |  |
| A-Closed | Curved Top-Arch Guide Rail vs Body Cavity | **PASS** | 0 | 0.952 | 0.05 |  |
| A-Fit | Stacked Sofle (Shells+OEM) vs Body+Bulkhead+Liners | **PASS** | 0 | 0.395 | 0.30 |  |
| A-Fit | Stacked Sofle (Shells+OEM) vs Closed Lid+Liners | **PASS** | 0 | 1.340 | 1.00 |  |
| A-Fit | OEM Keycaps vs Body+Lid 8mm TPU Liners | **PASS** | 0 | 3.720 | 1.50 |  |
| A-Knobs | +8mm Tall Coaxial Knobs vs Closed Lid (Φ28 Pocket) | **PASS** | 0 | 3.800 | 1.50 |  |
| A-Knobs | +8mm Tall Coaxial Knobs Clear of Lower Body | **PASS** | 0 | 7.443 | 5.00 | (knobs stay in lid!) |
| A-Future | Future +2mm/half OEM Keycaps (R) vs Liners | **PASS** | 0 | 1.720 | 1.00 | (+4mm total shell) |
| A-Future | Future +2mm/half OEM Keycaps (L) vs Liners | **PASS** | 0 | 1.720 | 1.00 | (+4mm total shell) |
| A-Future | Future +2mm/half +8mm Knob (R) vs Lid+Liners | **PASS** | 0 | 1.800 | 1.50 | (+4mm total shell) |
| A-Future | Future +2mm/half +8mm Knob (L) vs Lid+Liners | **PASS** | 0 | 1.800 | 1.50 | (+4mm total shell) |
| A-HW | 10x Φ6x2 Body Magnets (6 Seam+2 Latch+2 Drawer) vs Body | **PASS** | 0 | 0.050 | 0.05 |  |
| A-HW | 6x Φ6x2 Lid Magnets vs Lid Teardrop Pockets | **PASS** | 0 | 0.050 | 0.05 |  |
| A-HW | 2x Φ6x2 Latch Arm Magnets vs Latch Teardrop Pockets | **PASS** | 0 | 0.050 | 0.05 |  |
| A-HW | 2x Φ6x2 Cable Drawer Magnets vs Drawer Teardrop Pockets | **PASS** | 0 | 0.050 | 0.05 |  |
| A-HW | 3x D4xL25-M3 Shoulder Bolts+Nuts vs Body+Lid+Latch | **PASS** | 0 | 0.100 | 0.04 |  |
| A-HW | Printable D4->D3 Hinge Pins vs Lid K2/K4 Bores | **PASS** | 0 | 0.149 | 0.05 | (free pivot) |
| A-HW | Printable D4->D3 Latch Pin vs Latch Arm Bore | **PASS** | 0 | 0.149 | 0.05 | (free pivot) |
| A-Cables | Coiled Dual-Head USB-C Cable inside Magnetic Drawer | **PASS** | 0 | 3.200 | 1.00 |  |
| A-Cables | Coiled Dual-Head USB-C Cable vs Closed Body Walls | **PASS** | 0 | 7.200 | 1.00 |  |
| B-Latch | Zero-Wear Latch Open φ=  2.0° vs Lid Ears & Arch | **PASS** | 0 | 0.400 | 0.30 |  |
| B-Latch | Zero-Wear Latch Open φ=  2.0° vs Body Shear Lug | **PASS** | 0 | 0.404 | 0.25 |  |
| B-Latch | Zero-Wear Latch Open φ=  5.0° vs Lid Ears & Arch | **PASS** | 0 | 0.400 | 0.30 |  |
| B-Latch | Zero-Wear Latch Open φ=  5.0° vs Body Shear Lug | **PASS** | 0 | 0.738 | 0.25 |  |
| B-Latch | Zero-Wear Latch Open φ= 10.0° vs Lid Ears & Arch | **PASS** | 0 | 0.400 | 0.30 |  |
| B-Latch | Zero-Wear Latch Open φ= 10.0° vs Body Shear Lug | **PASS** | 0 | 2.986 | 0.25 |  |
| B-Latch | Zero-Wear Latch Open φ= 15.0° vs Lid Ears & Arch | **PASS** | 0 | 0.400 | 0.30 |  |
| B-Latch | Zero-Wear Latch Open φ= 15.0° vs Body Shear Lug | **PASS** | 0 | 5.246 | 0.25 |  |
| B-Latch | Zero-Wear Latch Open φ= 30.0° vs Lid Ears & Arch | **PASS** | 0 | 0.400 | 0.30 |  |
| B-Latch | Zero-Wear Latch Open φ= 30.0° vs Body Shear Lug | **PASS** | 0 | 8.754 | 0.25 |  |
| B-Latch | Zero-Wear Latch Open φ= 60.0° vs Lid Ears & Arch | **PASS** | 0 | 0.400 | 0.30 |  |
| B-Latch | Zero-Wear Latch Open φ= 60.0° vs Body Shear Lug | **PASS** | 0 | 10.830 | 0.25 |  |
| B-Latch | Zero-Wear Latch Open φ= 90.0° vs Lid Ears & Arch | **PASS** | 0 | 0.400 | 0.30 |  |
| B-Latch | Zero-Wear Latch Open φ= 90.0° vs Body Shear Lug | **PASS** | 0 | 10.828 | 0.25 |  |
| B-Latch | Zero-Wear Latch Open φ=120.0° vs Lid Ears & Arch | **PASS** | 0 | 0.400 | 0.30 |  |
| B-Latch | Zero-Wear Latch Open φ=120.0° vs Body Shear Lug | **PASS** | 0 | 10.827 | 0.25 |  |
| C-LidOpen | Lid Swing θ=  2.0° vs Body (Hinge/Lip/Curve) | **PASS** | 0 | 0.397 | 0.15 |  |
| C-LidOpen | Lid Swing θ=  2.0° vs Stacked Sofle (+8mm Knobs) | **PASS** | 0 | 1.984 | 1.00 |  |
| C-LidOpen | Lid+OpenLatch θ=  2.0° vs Body | **PASS** | 0 | 15.974 | 0.50 |  |
| C-LidOpen | Lid Swing θ=  5.0° vs Body (Hinge/Lip/Curve) | **PASS** | 0 | 0.397 | 0.15 |  |
| C-LidOpen | Lid Swing θ=  5.0° vs Stacked Sofle (+8mm Knobs) | **PASS** | 0 | 2.075 | 1.00 |  |
| C-LidOpen | Lid+OpenLatch θ=  5.0° vs Body | **PASS** | 0 | 23.890 | 0.50 |  |
| C-LidOpen | Lid Swing θ= 15.0° vs Body (Hinge/Lip/Curve) | **PASS** | 0 | 0.397 | 0.15 |  |
| C-LidOpen | Lid Swing θ= 15.0° vs Stacked Sofle (+8mm Knobs) | **PASS** | 0 | 3.300 | 1.00 |  |
| C-LidOpen | Lid+OpenLatch θ= 15.0° vs Body | **PASS** | 0 | 50.490 | 0.50 |  |
| C-LidOpen | Lid Swing θ= 30.0° vs Body (Hinge/Lip/Curve) | **PASS** | 0 | 0.398 | 0.15 |  |
| C-LidOpen | Lid Swing θ= 30.0° vs Stacked Sofle (+8mm Knobs) | **PASS** | 0 | 5.806 | 1.00 |  |
| C-LidOpen | Lid+OpenLatch θ= 30.0° vs Body | **PASS** | 0 | 88.949 | 0.50 |  |
| C-LidOpen | Lid Swing θ= 60.0° vs Body (Hinge/Lip/Curve) | **PASS** | 0 | 0.397 | 0.15 |  |
| C-LidOpen | Lid Swing θ= 60.0° vs Stacked Sofle (+8mm Knobs) | **PASS** | 0 | 7.591 | 1.00 |  |
| C-LidOpen | Lid+OpenLatch θ= 60.0° vs Body | **PASS** | 0 | 142.969 | 0.50 |  |
| C-LidOpen | Lid Swing θ= 90.0° vs Body (Hinge/Lip/Curve) | **PASS** | 0 | 0.397 | 0.15 |  |
| C-LidOpen | Lid Swing θ= 90.0° vs Stacked Sofle (+8mm Knobs) | **PASS** | 0 | 9.960 | 1.00 |  |
| C-LidOpen | Lid+OpenLatch θ= 90.0° vs Body | **PASS** | 0 | 147.807 | 0.50 |  |
| C-LidOpen | Lid Swing θ=120.0° vs Body (Hinge/Lip/Curve) | **PASS** | 0 | 0.397 | 0.15 |  |
| C-LidOpen | Lid Swing θ=120.0° vs Stacked Sofle (+8mm Knobs) | **PASS** | 0 | 9.575 | 1.00 |  |
| C-LidOpen | Lid+OpenLatch θ=120.0° vs Body | **PASS** | 0 | 147.808 | 0.50 |  |
| C-LidOpen | Lid Swing θ=150.0° vs Body (Hinge/Lip/Curve) | **PASS** | 0 | 0.398 | 0.15 |  |
| C-LidOpen | Lid Swing θ=150.0° vs Stacked Sofle (+8mm Knobs) | **PASS** | 0 | 9.565 | 1.00 |  |
| C-LidOpen | Lid+OpenLatch θ=150.0° vs Body | **PASS** | 0 | 147.808 | 0.50 |  |
| D-Extract | Extraction ΔX= -25.0mm: Sofle vs Curvy Body+Liners | **PASS** | 0 | 1.410 | 0.30 |  |
| D-Extract | Extraction ΔX= -25.0mm: +8mm Knobs Free in Air | **PASS** | 0 | 31.629 | 5.00 |  |
| D-Extract | Extraction ΔX= -25.0mm: Full Sofle vs Open Lid 140° | **PASS** | 0 | 17.543 | 2.00 |  |
| D-Extract | Extraction ΔX= -50.0mm: Sofle vs Curvy Body+Liners | **PASS** | 0 | 2.639 | 0.30 |  |
| D-Extract | Extraction ΔX= -50.0mm: +8mm Knobs Free in Air | **PASS** | 0 | 56.528 | 5.00 |  |
| D-Extract | Extraction ΔX= -50.0mm: Full Sofle vs Open Lid 140° | **PASS** | 0 | 18.167 | 2.00 |  |
| D-Extract | Extraction ΔX= -75.0mm: Sofle vs Curvy Body+Liners | **PASS** | 0 | 3.720 | 0.30 |  |
| D-Extract | Extraction ΔX= -75.0mm: +8mm Knobs Free in Air | **PASS** | 0 | 81.489 | 5.00 |  |
| D-Extract | Extraction ΔX= -75.0mm: Full Sofle vs Open Lid 140° | **PASS** | 0 | 19.586 | 2.00 |  |
| D-Extract | Extraction ΔX=-100.0mm: Sofle vs Curvy Body+Liners | **PASS** | 0 | 6.600 | 0.30 |  |
| D-Extract | Extraction ΔX=-100.0mm: +8mm Knobs Free in Air | **PASS** | 0 | 106.468 | 5.00 |  |
| D-Extract | Extraction ΔX=-100.0mm: Full Sofle vs Open Lid 140° | **PASS** | 0 | 25.275 | 2.00 |  |
| D-Extract | Extraction ΔX=-130.0mm: Sofle vs Curvy Body+Liners | **PASS** | 0 | 20.166 | 0.30 |  |
| D-Extract | Extraction ΔX=-130.0mm: +8mm Knobs Free in Air | **PASS** | 0 | 136.453 | 5.00 |  |
| D-Extract | Extraction ΔX=-130.0mm: Full Sofle vs Open Lid 140° | **PASS** | 0 | 36.529 | 2.00 |  |
| D-Extract | Extraction ΔX=-165.0mm: Sofle vs Curvy Body+Liners | **PASS** | 0 | 51.844 | 0.30 |  |
| D-Extract | Extraction ΔX=-165.0mm: +8mm Knobs Free in Air | **PASS** | 0 | 171.442 | 5.00 |  |
| D-Extract | Extraction ΔX=-165.0mm: Full Sofle vs Open Lid 140° | **PASS** | 0 | 59.101 | 2.00 |  |
| E-Drawer | Cable Drawer Pull-Out ΔX=+ 5.0mm vs Closed Body | **PASS** | 0 | 0.350 | 0.10 | (+X slide + detent) |
| E-Drawer | Cable Drawer Pull-Out ΔX=+15.0mm vs Closed Body | **PASS** | 0 | 0.350 | 0.10 | (+X slide + detent) |
| E-Drawer | Cable Drawer Pull-Out ΔX=+30.0mm vs Closed Body | **PASS** | 0 | 0.350 | 0.10 | (+X slide + detent) |
| E-Drawer | Cable Drawer Pull-Out ΔX=+45.0mm vs Closed Body | **PASS** | 0 | 13.109 | 0.10 | (+X slide + detent) |
