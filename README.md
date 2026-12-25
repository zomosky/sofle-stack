# sofle-stack

基于 `josefadamcik/SofleKeyboard`（Sofle RGB v2.1）扩展的一整套无线分体键盘开源工程，把平时用分体键盘会碰到的硬件、外壳、支架、便携收纳和固件都放到同一个仓库里维护：

- **可逆改进版 PCB**（[`pcb/`](./pcb/)）：双面可逆单板，全 SMD 移到背面，支持 36 颗 `SK6812MINI-E`、ALPS `SSSS811101` 电源开关、超薄 `A1254WR-S-2P` 电池座，以及 4P `SSD1306` OLED / 5P `nice!view` 直插兼容。已导出嘉立创打样 Gerber、BOM、CPL 和浏览器可离线打开的[交互式焊接向导](./pcb/docs/soldering_guide.html)。
- **参数化 3D 打印外壳**（[`src/`](./src/)、[`out/`](./out/)）：用 `build123d` 写的参数化建模代码，针对 PETG / ASA 做了免外侧支撑的曲面过渡，包含一体化夹心棉定位板、406080（3500 mAh）电池仓、内缩防误触复位键、导轨电源拨杆、免螺丝自锁 EC11 旋钮、TPU TRRS 防尘塞，以及背靠背隐藏磁吸收纳与四角脚垫避让。
- **Butterfly v4 超薄磁吸双轴自锁折叠支架**（[`STAND_GUIDE.md`](./STAND_GUIDE.md)、[`out/stand_butterfly/`](./out/stand_butterfly/)、[`bambu3mf/butterfly_stand_plated.3mf`](./bambu3mf/butterfly_stand_plated.3mf)）：单半折平压至 **`9.0 mm`**（双半对吸 **`18.0 mm`**，较 v3.1 减薄 `29.7%`，一对约 `86 g` PETG），复用键盘底壳既有 6 颗 `Φ6×2 mm` N52 磁位无需改壳。全关节采用纯 **M2** 螺丝（`M2×25 / M2×16`，与外壳同螺系）与 **实心阶梯轴颈 D 型插销**双兼容设计（全螺丝 / 混合搭配 / 零螺丝自由切换），支持横滚 `8°–25°` 5 档 `-15°` 倒钩防脱、前后 `±5° / ±10°` `0°/95°` 双向自锁俯仰脚、撑杆弹性收纳卡扣、折平防扭锥销与四向互锁对吸收纳；附带零内置打印参数的 Bambu Studio 纯净三盘 `.3mf`。
- **Zippo 式翻盖便携收纳盒**（[`out/zippo/`](./out/zippo/)、[`bambu3mf/zippo_case_bambu_plated.3mf`](./bambu3mf/zippo_case_bambu_plated.3mf)）：适配双半键盘背靠背磁吸后的体积，外翻上盖、TPU 缓冲内衬和底部磁吸线材抽屉，附带面向 Bambu X2D 排好版的 4 盘多色 `.3mf`。
- **本地 ZMK 无线固件**（[`firmware/`](./firmware/)）：支持 ZMK Studio 实时改键、13 种灯效加三档电流保护（`ECO` / `BST!` / `USB+`）、两级休眠加防误触软关机，以及 12 套竖屏 OLED 模式（含双屏联动眼睛、跨屏巡游小猫、水族箱、激光对决等）。

![Sofle RGB v2.1 双半成品装配效果](./renders/01_hero_assembled.png)

---

## 文档导航

- 完整搭建、采购、焊接、组装与固件使用：[BUILD_GUIDE.md](./BUILD_GUIDE.md)
- Butterfly v4 超薄双轴支架手册（含纯 M2 螺丝 / 插销组合与分步图解）：[STAND_GUIDE.md](./STAND_GUIDE.md)
- PCB 设计规格、坐标系与 DFM 细节：[pcb/DESIGN_SPEC.md](./pcb/DESIGN_SPEC.md)
- 交互式分步焊接图（直接用浏览器打开）：[pcb/docs/soldering_guide.html](./pcb/docs/soldering_guide.html)
- ZMK 固件功能与本地 Docker 编译说明：[firmware/README.md](./firmware/README.md)

---

## 仓库目录

```text
sofle-stack/
├── README.md
├── BUILD_GUIDE.md                  # 完整采购、打印、焊接、装机与刷机手册
├── STAND_GUIDE.md                  # Butterfly 磁吸双轴折叠支架手册
├── pyproject.toml / uv.lock        # Python CAD 环境配置（build123d / trimesh / numpy）
├── bambu3mf/                       # Bambu Studio 多盘排版工程（外壳、Zippo 4 盘多色与 Butterfly v4 纯净三盘）
├── reference/                      # 官方 KiCad PCB 基线、解析几何 JSON 与打印模板配置
├── src/                            # build123d 参数化 CAD 源码
│   ├── config.py                   # 键盘外壳核心参数表与 KiCad SMD 解析
│   ├── outline.py / case_top.py / case_bottom.py / components.py
│   ├── butterfly_config.py / butterfly_cad.py
│   └── zippo_config.py / zippo_case.py / zippo_graphics.py
├── scripts/                        # 模型导出、3MF 打包与 Blender BVH 校验渲染脚本
├── out/                            # 导出好的 STEP / STL 与校验报告
│   ├── step/ & stl/                # 键盘外壳与通用小件（12 件，含正/反面开关双版防脱电源拨杆）
│   ├── stand_butterfly/            # Butterfly v4 超薄双轴自锁支架（10 件，9.0 mm 折平）
│   └── zippo/                      # Zippo 便携盒与多色嵌件（含 TPU 内衬）
├── renders/                        # 外壳、支架与便携盒的工程剖视与装配渲染图
├── pcb/                            # EasyEDA Pro 工程、Gerber/BOM/CPL、规格与焊接向导
└── firmware/                       # ZMK 配置、自定义 OLED/RGB 模块、预编译 .uf2 与 Docker 构建脚本
```

---

## 键盘外壳结构要点

外壳围绕官方 `SofleKeyboard.kicad_pcb` 实测坐标建模，大部分常见尺寸调整都集中在 [`src/config.py`](./src/config.py) 里：

1. **曲面过渡与免外侧支撑**：上壳倒扣打印、底壳正放打印，外侧曲线用幂次剖面控制第 2 层（`0.20 mm` 层高）最大悬垂不超过 `41°`，外侧壁不需要加支撑。
2. **一体化夹心棉定位板**：定位板格栅向下加厚到距 PCB 顶面 `0.30 mm`（总厚 `4.70 mm`），29 个轴孔底部做了 `15.0 × 16.0 mm` 台阶槽避让轴体卡扣和轴灯，并按 KiCad 正面坐标留出 SMD 避让空间。
3. **大容量电池仓与热插拔净空**：底壳电池仓尺寸 `85.0 × 62.0 × 5.20 mm`，可以放下 `406080`（实测 `81 × 60 × 3.9 mm`，3500 mAh）锂电池并留出保护板与出线弯折余量，也兼容 `405080 / 304070`；热插拔轴座下方留有防穿刺间隙。
4. **顶部锁紧与无外露外观**：4 处固定位用 `M2 × 12 mm` 圆形铜柱配合 `M2 × 6 mm` 90° KM 沉头螺丝，其中 `TH3 / TH4 / TH6` 藏在键帽下方，旋钮旁的 `TH7` 顶面完全封闭，背面改用 `Φ3.25 mm` 导胶盲孔粘接铜柱。OLED 护屏（`40 × 16 × 1.5 mm` 亚克力）从上壳内侧装入沉台，顶面齐平无凸起。
5. **免支撑配套小件**：
   - `sofle_reset_button`：45° 限位台阶内缩复位顶杆，按键端面缩进底壳 `0.45 mm`，平放桌面或磁吸合拢不会误触。
   - `sofle_power_slider`（背面 ALPS 开关版，配套自研 PCB）/ `sofle_power_slider_panda`（正面 ALPS 开关版）：挂在 Type-C 拱槽底部的延长防脱导轨电源拨杆，带左右硬限位防止掰断 ALPS `SSSS811101`；尾端延伸 `12.75 mm` 防翻尾翼（穿过 `MX1.25` 下方保留 `1.10 mm` 净空）+ `2.45 mm` 深钩 + 距 PCB 底面仅 `0.25 mm` 的防抬锁块，彻底杜绝滑脱；前端纯平凹 V 槽贴床立打（总高 `23.3 mm`，零支撑，切片建议开 **`5 mm` Outer Brim** 防倾倒）。
   - `sofle_ec11_knob`：24 道螺旋竖纹的免螺丝 D 轴自锁旋钮，靠内部柔性悬臂和微压溃筋夹紧，不用机米螺丝。
   - `sofle_trrs_plug`：TPU 95A / 90A 打印的双唇中空 TRRS 防尘塞，跑无线模式时可以齐平封住 `Φ10.0 mm` 侧孔。
6. **隐藏磁吸收纳与脚垫避让**：底壳内部藏入 6 颗 `Φ6 × 2 mm` 钕磁铁（底面保留 `0.70 mm` 封闭表皮，内部带镊子撬槽），四角 `Φ8 × 2.5 mm` 半圆硅胶垫贴在浅槽，旁边留出对称深窝，两半背靠背吸合时不会顶起。

![饱满弧面、内置 OLED 护屏与拇指区特写](./renders/02_closeup_curve_oled_thumb.png)

![整机爆炸装配图](./renders/03_exploded_assembly.png)

---

## 支架与便携盒预览

| Butterfly v4 超薄双轴磁吸支架（折平 9.0 mm） | Zippo 翻盖便携收纳盒 |
| :---: | :---: |
| ![Butterfly 支架实景](./renders/stand_butterfly/01_hero_butterfly_floating_kb.png) | ![Zippo 便携盒实景](./renders/zippo/01_zippo_closed_hero.png) |

---

## 本地重编与校验

### 1. 环境准备

Python 侧使用 `uv` 管理依赖：

```bash
uv sync
```

### 2. 重新导出 CAD 模型

修改对应配置文件后重新生成 STEP 与 STL：

```bash
# 键盘外壳与通用小件（修改 src/config.py 后执行）
uv run python scripts/build_all.py

# Butterfly v4 超薄双轴磁吸支架 + 纯净三盘 Bambu 3MF + 装配速查总图（修改 src/butterfly_config.py 后执行）
uv run python scripts/build_butterfly_stand.py
uv run python scripts/build_butterfly_bambu_3mf.py
uv run python scripts/render_butterfly_assembly_guide.py

# Zippo 便携收纳盒 + Bambu 4 盘多色 3MF（修改 src/zippo_config.py 后执行）
uv run python scripts/build_zippo_case.py
uv run python scripts/build_bambu_plated_3mf.py
```

### 3. Blender BVH 干涉校验与渲染

如果需要复核装配间隙或重出渲染图，可调用本地 Blender（加上 `-- --verify-only` 可跳过渲染、仅更新干涉报告）：

```bash
blender --background --factory-startup --python scripts/blender_verify_render.py -- --verify-only
blender --background --factory-startup --python scripts/blender_verify_butterfly.py -- --verify-only
blender --background --factory-startup --python scripts/blender_verify_zippo.py -- --verify-only
```

说明：仓库中的干涉校验报告（[`out/interference_report.md`](./out/interference_report.md)、[`out/stand_butterfly/butterfly_interference_report.md`](./out/stand_butterfly/butterfly_interference_report.md)、[`out/zippo/zippo_interference_report.md`](./out/zippo/zippo_interference_report.md)）均来自离线 CAD / Blender BVH 几何检测；不同打印机和耗材收缩率有差异，正式打印大件前建议先打 `out/stl/fit_check_controller_corner.stl` 做试装核对。

### 4. 本地编译 ZMK 固件

```bash
cd firmware
./build_local.sh
```

编译结果输出到 `firmware/out/`，包含左手（启用 ZMK Studio）、右手及蓝牙重置三个 `.uf2` 文件。详细键位和屏幕模式说明见 [`firmware/README.md`](./firmware/README.md)。
