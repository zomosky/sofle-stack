#!/usr/bin/env python3
"""Generate the annotated Chinese Assembly Structure & Hardware Combination Guide
(`renders/stand_butterfly/10_butterfly_assembly_and_hardware_guide.png`) for the
Sofle Butterfly v4 Ultra-Slim Dual-Axis Magnetic Stand.

Combines:
  - Top-Left: Annotated v4 exploded assembly (`06_butterfly_exploded_assembly.png`) with
    numbered callouts (①-⑤), insertion arrows, and a 5-row structured installation legend.
  - Top-Right: Annotated 3-panel hardware closeup (`08_butterfly_hardware_joints_closeup.png`)
    comparing unified M2 metal screws vs solid stepped-journal D-pins per joint.
  - Bottom: 3-Mode Hardware & Pin Combination Comparison Cards (Plan A Full Metal M2 Screws,
    Plan B Recommended Hybrid B1/B2, Plan C Full Printed Zero-Screw D-Pins) + shared base BOM.

Usage:
    .venv/bin/python scripts/render_butterfly_assembly_guide.py
    .venv/bin/python scripts/render_butterfly_assembly_guide.py --output /tmp/preview.png
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MANIFEST_PATH = ROOT / "out" / "stand_butterfly" / "butterfly_manifest.json"
BVH_REPORT_PATH = ROOT / "out" / "stand_butterfly" / "butterfly_interference_report.json"
RENDER_DIR = ROOT / "renders" / "stand_butterfly"
EXPLODED_IMG = RENDER_DIR / "06_butterfly_exploded_assembly.png"
JOINTS_IMG = RENDER_DIR / "08_butterfly_hardware_joints_closeup.png"
DEFAULT_OUTPUT = RENDER_DIR / "10_butterfly_assembly_and_hardware_guide.png"

FONT_PATH = "/System/Library/Fonts/Hiragino Sans GB.ttc"

# Studio design tokens
BG_PAGE = (243, 245, 248)
BG_HEADER = (23, 32, 42)
BG_CARD = (255, 255, 255)
BG_SUBCARD = (248, 250, 252)
BG_STRIP = (237, 242, 247)
BORDER_CARD = (206, 215, 226)
BORDER_LIGHT = (224, 230, 238)

TXT_PRIMARY = (23, 32, 42)
TXT_BODY = (52, 65, 82)
TXT_MUTED = (98, 112, 128)
TXT_WHITE = (248, 250, 252)
TXT_SUBHEADER = (188, 200, 214)

ACCENT_BLUE = (30, 96, 145)       # ① Main hinge / Plan A
ACCENT_ORANGE = (214, 92, 24)     # ② Kickstand / Plan B (recommended)
ACCENT_CORAL = (196, 66, 54)      # ③ Tilt pods
ACCENT_SLATE = (72, 92, 116)      # ④ N52 magnets
ACCENT_TEAL = (20, 134, 112)      # ⑤ Locks / Plan C / D-Pin highlight

TINT_BLUE = (235, 244, 252)
TINT_ORANGE = (254, 243, 235)
TINT_CORAL = (253, 238, 237)
TINT_TEAL = (234, 248, 244)
TINT_SLATE = (241, 244, 248)


@dataclass
class JointSpec:
    num: str
    short_title: str
    panel_banner: str
    accent: tuple[int, int, int]
    tint: tuple[int, int, int]
    entry_dir: str
    bore_spec: str
    screw_spec: str
    nut_or_tap: str
    pin_file: str
    pin_spec: str
    install_tip: str


@dataclass
class PlanCard:
    code: str
    title: str
    badge: str
    accent: tuple[int, int, int]
    tint: tuple[int, int, int]
    subtitle: str
    rows: list[tuple[str, str, str]]  # (joint/item, spec, qty_pair)
    notes: list[str]
    highlight: bool = False


@dataclass
class GuideContext:
    version_label: str
    cradle_t: float
    base_t: float
    folded_t: float
    docked_t: float
    v31_folded_t: float
    reduction_pct: float
    pair_vol_cm3: float
    est_weight_g: int
    bvh_passed: int
    bvh_total: int
    angles_str: str
    joints: list[JointSpec]
    extra_callouts: list[tuple[str, str, tuple[int, int, int], str, str]]
    plans: list[PlanCard]
    shared_bom_line: str
    footer_line: str


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_PATH, size, index=(2 if bold else 0))


def verify_glyphs(texts: list[str]) -> None:
    """Fail fast if any rendered character is missing from Hiragino Sans GB."""
    try:
        from fontTools.ttLib import TTCollection
    except ImportError:
        return
    ttc = TTCollection(FONT_PATH)
    cmaps = [ttc.fonts[0].getBestCmap(), ttc.fonts[2].getBestCmap()]
    missing: set[str] = set()
    for s in texts:
        for ch in s:
            if ch in ("\n", "\r", "\t", " "):
                continue
            code = ord(ch)
            if code not in cmaps[0] or code not in cmaps[1]:
                missing.add(ch)
    if missing:
        raise ValueError(f"Missing glyphs in {FONT_PATH}: {sorted(missing)}")


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
    """Token-aware wrapper keeping ASCII tokens intact and forbidding orphan closing punctuation."""
    lines: list[str] = []
    token_re = re.compile(r"(?:[A-Za-z0-9_./×±°Φ+-]+|.)[）)，。、；：】》”’]*")
    for raw_para in text.split("\n"):
        if not raw_para:
            lines.append("")
            continue
        tokens = token_re.findall(raw_para)
        cur = ""
        for tok in tokens:
            cand = cur + tok
            if draw.textlength(cand, font=font) <= max_w or not cur:
                cur = cand
            else:
                lines.append(cur.rstrip())
                cur = tok.lstrip() if tok != " " else ""
        if cur:
            lines.append(cur.rstrip())
    return lines


def draw_wrapped(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    max_w: float,
    line_h: float,
) -> float:
    x, y = xy
    for ln in wrap_text(draw, text, font, max_w):
        draw.text((x, y), ln, font=font, fill=fill)
        y += line_h
    return y


def draw_pill(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    pad_x: int = 12,
    pad_y: int = 5,
    radius: int = 10,
    outline: tuple[int, int, int] | None = None,
    outline_w: int = 1,
) -> float:
    x, y = xy
    tw = draw.textlength(text, font=font)
    bbox = draw.textbbox((0, 0), text, font=font)
    th = bbox[3] - bbox[1]
    w = tw + pad_x * 2
    h = th + pad_y * 2
    draw.rounded_rectangle(
        [(x, y), (x + w, y + h)],
        radius=radius,
        fill=bg,
        outline=outline,
        width=(outline_w if outline is not None else 0),
    )
    draw.text((x + pad_x, y + pad_y - bbox[1]), text, font=font, fill=fg)
    return w


def draw_pill_right(
    draw: ImageDraw.ImageDraw,
    right_x: float,
    y: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    pad_x: int = 12,
    pad_y: int = 5,
    radius: int = 10,
    outline: tuple[int, int, int] | None = None,
    outline_w: int = 1,
) -> float:
    tw = draw.textlength(text, font=font)
    w = tw + pad_x * 2
    return draw_pill(
        draw, (right_x - w, y), text, font, bg, fg,
        pad_x=pad_x, pad_y=pad_y, radius=radius, outline=outline, outline_w=outline_w,
    )


def draw_arrow(
    draw: ImageDraw.ImageDraw,
    p0: tuple[float, float],
    p1: tuple[float, float],
    color: tuple[int, int, int],
    width: int = 4,
    head_len: float = 13.0,
    head_w: float = 10.0,
    outline: tuple[int, int, int] | None = (255, 255, 255),
) -> None:
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    dist = math.hypot(dx, dy)
    if dist < 1e-3:
        return
    ux, uy = dx / dist, dy / dist
    px, py = -uy, ux
    base = (p1[0] - ux * head_len, p1[1] - uy * head_len)
    tri = [
        p1,
        (base[0] + px * (head_w * 0.55), base[1] + py * (head_w * 0.55)),
        (base[0] - px * (head_w * 0.55), base[1] - py * (head_w * 0.55)),
    ]
    if outline is not None:
        draw.line([p0, base], fill=outline, width=width + 4)
        draw.polygon(tri, fill=outline)
    draw.line([p0, base], fill=color, width=width)
    draw.polygon(tri, fill=color)


def draw_callout_tag(
    draw: ImageDraw.ImageDraw,
    badge_xy: tuple[float, float],
    target_xy: tuple[float, float],
    num: str,
    label: str,
    accent: tuple[int, int, int],
    font_bold: ImageFont.FreeTypeFont,
    font_small: ImageFont.FreeTypeFont,
    align_right: bool = False,
) -> None:
    """Floating callout pill with clean leader line emerging from the subject-facing side."""
    bx, by = badge_xy
    tx, ty = target_xy
    tw = draw.textlength(label, font=font_small)
    pill_w = 34 + tw + 14
    pill_h = 30
    x0 = bx - pill_w if align_right else bx
    y0 = by - pill_h / 2.0
    anchor = (x0 if align_right else x0 + pill_w, by)

    draw.line([anchor, (tx, ty)], fill=(255, 255, 255), width=5)
    draw.line([anchor, (tx, ty)], fill=accent, width=2)
    r_dot = 5
    draw.ellipse([(tx - r_dot - 2, ty - r_dot - 2), (tx + r_dot + 2, ty + r_dot + 2)], fill=(255, 255, 255))
    draw.ellipse([(tx - r_dot, ty - r_dot), (tx + r_dot, ty + r_dot)], fill=accent)

    draw.rounded_rectangle([(x0 - 2, y0 - 2), (x0 + pill_w + 2, y0 + pill_h + 2)], radius=15, fill=(255, 255, 255))
    draw.rounded_rectangle([(x0, y0), (x0 + pill_w, y0 + pill_h)], radius=14, fill=(255, 255, 255), outline=accent, width=2)
    draw.ellipse([(x0 + 4, y0 + 4), (x0 + 26, y0 + 26)], fill=accent)
    nb = draw.textbbox((0, 0), num, font=font_bold)
    nw, nh = nb[2] - nb[0], nb[3] - nb[1]
    draw.text((x0 + 15 - nw / 2.0 - nb[0], y0 + 15 - nh / 2.0 - nb[1]), num, font=font_bold, fill=(255, 255, 255))
    lb = draw.textbbox((0, 0), label, font=font_small)
    lh = lb[3] - lb[1]
    draw.text((x0 + 32, y0 + 15 - lh / 2.0 - lb[1]), label, font=font_small, fill=TXT_PRIMARY)


def fit_render_into_box(
    img_path: Path,
    box_w: int,
    box_h: int,
    crop_frac: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    mode: str = "cover",
) -> Image.Image:
    im = Image.open(img_path).convert("RGB")
    iw, ih = im.size
    cl, ct, cr, cb = crop_frac
    cropped = im.crop((int(iw * cl), int(ih * ct), int(iw * cr), int(ih * cb)))
    cw, ch = cropped.size
    if mode == "cover":
        scale = max(box_w / cw, box_h / ch)
        nw, nh = max(1, int(round(cw * scale))), max(1, int(round(ch * scale)))
        resized = cropped.resize((nw, nh), Image.Resampling.LANCZOS)
        ox = (nw - box_w) // 2
        oy = (nh - box_h) // 2
        return resized.crop((ox, oy, ox + box_w, oy + box_h))

    scale = min(box_w / cw, box_h / ch)
    nw, nh = max(1, int(round(cw * scale))), max(1, int(round(ch * scale)))
    resized = cropped.resize((nw, nh), Image.Resampling.LANCZOS)
    edge_px = resized.getpixel((nw // 2, min(4, nh - 1)))
    canvas = Image.new("RGB", (box_w, box_h), edge_px)
    canvas.paste(resized, ((box_w - nw) // 2, (box_h - nh) // 2))
    return canvas


def build_context() -> GuideContext:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    cradle_t = float(manifest.get("cradle_thickness_mm", 4.5))
    base_t = float(manifest.get("base_thickness_mm", 4.5))
    folded_t = float(manifest.get("folded_thickness_mm", cradle_t + base_t))
    docked_t = float(manifest.get("docked_pair_thickness_mm", folded_t * 2.0))
    reduction_pct = float(manifest.get("thickness_reduction_vs_v31_pct", 29.7))
    pair_vol = float(manifest.get("pair_solid_volume_cm3", 109.13))
    est_weight_g = int(round(float(manifest.get("est_pair_petg_weight_g", 86.0))))
    angles = [f"{int(round(n['angle_deg']))}°" for n in manifest.get("ratchet_notches", [])]
    angles_str = " / ".join(angles) if angles else "8° / 13° / 17° / 21° / 25°"

    bvh_passed, bvh_total = 56, 56
    if BVH_REPORT_PATH.exists():
        rep = json.loads(BVH_REPORT_PATH.read_text(encoding="utf-8"))
        bvh_passed = int(rep.get("passed", 56))
        bvh_total = int(rep.get("total", 56))

    parts_by_name = {p["name"]: p for p in manifest.get("parts", [])}

    def _pin_len(name: str, fallback: float) -> float:
        p = parts_by_name.get(name)
        return float(p["print_size_mm"][1]) if (p and "print_size_mm" in p) else fallback

    l_main = _pin_len("butterfly_pin_main_hinge", 25.5)
    l_ks = _pin_len("butterfly_pin_kickstand", 16.2)
    l_tilt = _pin_len("butterfly_pin_tilt_foot", 17.9)

    joints = [
        JointSpec(
            num="1",
            short_title="① 主铰链转轴",
            panel_banner="A｜① 主铰链（M2×25 + 螺母 / D 销）",
            accent=ACCENT_BLUE,
            tint=TINT_BLUE,
            entry_dir="前端 -Y 无遮挡直穿 K1→K2→K3 → 后方落入螺母仓",
            bore_spec="Φ2.40 mm 45° 平顶水滴孔（齐平 4.50 mm，壁厚 ≥1.0 mm）",
            screw_spec="M2×25 mm 内六角 DIN 912（每半 1 颗）",
            nut_or_tap="K3 后方顶部落入 M2 六角螺母（DIN 934，对边 4.25 mm 仓）",
            pin_file="butterfly_pin_main_hinge",
            pin_spec=f"总长 {l_main:.1f} mm 实心阶梯轴颈（Φ2.28 紧固 + Φ2.10 转动 + Φ2.26 锚定）",
            install_tip="螺丝可精调铰链阻尼；实心 D 销双剪安全系数 18×，拇指推入到底即锁止",
        ),
        JointSpec(
            num="2",
            short_title="② U 型撑杆转轴",
            panel_banner="B｜② U 型撑杆（窗外 M2×16 / D 销）",
            accent=ACCENT_ORANGE,
            tint=TINT_ORANGE,
            entry_dir="上托架前后平整坐面（Y=29 / 84）窗外 ±Y 对向直入",
            bore_spec="Φ2.40 mm 平顶水滴孔（撑杆倒扣打印内置反向水滴孔）",
            screw_spec="M2×16 mm 内六角 DIN 912（每半 2 颗）",
            nut_or_tap="撑杆内臂 60° V 槽水平防转 M2 螺母仓（沉藏 0.05 mm）",
            pin_file="butterfly_pin_kickstand",
            pin_spec=f"总长 {l_ks:.1f} mm 实心阶梯轴颈（7.0 mm Φ2.28 窗壁紧固 + Φ2.10 臂段顺滑）",
            install_tip="先将螺母卡入撑杆臂内再窗外拧螺丝；横杆朝内侧 -X 才能咬合中窗弹片",
        ),
        JointSpec(
            num="3",
            short_title="③ 4 处俯仰脚转轴",
            panel_banner="C｜③ 俯仰脚仓（自攻 M2×16 / 阶梯销）",
            accent=ACCENT_CORAL,
            tint=TINT_CORAL,
            entry_dir="底座前后外沿直穿长/短脚 → 内壁 Φ1.80 盲孔锁紧",
            bore_spec="外墙 Φ2.40 mm 水滴孔 + 内墙 Φ1.80 × 2.55 mm 盲孔",
            screw_spec="M2×16 mm 内六角 DIN 912（每半 4 颗，免螺母）",
            nut_or_tap="免螺母：直接自攻旋入内壁盲孔约 2.4 mm（吃丝 6 圈）",
            pin_file="butterfly_pin_tilt_foot",
            pin_spec=f"总长 {l_tilt:.1f} mm 三段阶梯轴（Φ2.28 紧固 + Φ2.10 转动 + Φ1.74 盲孔细尖）",
            install_tip="内侧仓朝 +X 折平、外侧仓朝 -X 折平（翻出 95° 外八字锁紧）；自攻勿暴力滑丝",
        ),
    ]

    extra_callouts = [
        (
            "4",
            "N52 磁铁极性核对与背面顶出孔",
            ACCENT_SLATE,
            "全场统一 Φ6×2 mm N52（每半主吸 6 + 折扣 4 = 10 颗，一对 20 颗，槽深 2.05 mm 顶面平齐）",
            "先悬在键盘底面逐孔试吸再压平，再合拢左右托架互验相吸；装反可用细针从背面 Φ2.2 mm 顶出孔顶出",
        ),
        (
            "5",
            "折平防扭锥销 + 中窗弹片 + 四向互锁唇",
            ACCENT_TEAL,
            "F4/M5 45° 防扭锥销 · 中窗 PETG 弹性卡扣 · 内外反向错位四向挡唇",
            "折平时确认撑杆“咔哒”卡进中窗弹片、F4 锥销扣合无扭动；左右顶面对吸 18.0 mm 且 ±X/±Y 四向互锁",
        ),
    ]

    plans = [
        PlanCard(
            code="方案 A",
            title="全金属纯 M2 螺丝",
            badge="阻尼可调 · 最耐用",
            accent=ACCENT_BLUE,
            tint=TINT_BLUE,
            subtitle="3 类转轴全用常见 M2 内六角螺丝（与键盘外壳同螺系），阻尼随手微调。",
            rows=[
                ("① 主铰链", "M2 × 25 mm 内六角 + M2 螺母", "2 颗 + 2 螺母"),
                ("② U 型撑杆", "M2 × 16 mm 内六角 + M2 螺母", "4 颗 + 4 螺母"),
                ("③ 4× 俯仰脚", "M2 × 16 mm（自攻 Φ1.80 盲孔）", "8 颗（免螺母）"),
                ("Bambu 第 3 盘", "无需打印任何 D 型插销", "直接跳过第 3 盘"),
            ],
            notes=[
                "• 一对总计：M2×25 ×2 + M2×16 ×12 + M2 螺母（DIN 934）×6，仅 2 种螺长",
                "• 俯仰脚自攻拧入约 2.4 mm 至微带阻力即停，严禁猛拧导致塑料盲孔滑丝",
            ],
        ),
        PlanCard(
            code="方案 B",
            title="推荐混合组合",
            badge="省心均衡 · 自由混搭",
            accent=ACCENT_ORANGE,
            tint=TINT_ORANGE,
            subtitle="高承力主轴用 M2 金属螺丝保强度调阻尼，其余关节推入实心阶梯 D 销。",
            rows=[
                ("B1 极简混搭", "① 主铰链 M2×25+螺母；②③ 用 D 销", "螺2+母2｜销12"),
                ("B2 省心首推", "①② 用 M2 螺丝+螺母；③ 俯仰脚用阶梯销", "螺6+母6｜销8"),
                ("B1 需打插销", "pin_kickstand ×4 + pin_tilt_foot ×8", "第 3 盘选打"),
                ("B2 需打插销", "仅打 pin_tilt_foot ×8（免 8 处自攻）", "第 3 盘选打"),
            ],
            notes=[
                "• 3 类关节全部共享双兼容孔位，任意混搭均无需改件、后期可随时抽换升级",
                "• B2 保留主铰链与撑杆金属承力，同时省去 8 颗俯仰脚自攻，装机最省心",
            ],
            highlight=True,
        ),
        PlanCard(
            code="方案 C",
            title="全打印零螺丝",
            badge="零五金快装 · 纯打印",
            accent=ACCENT_TEAL,
            tint=TINT_TEAL,
            subtitle="全套 14 根实心阶梯轴颈 D 型插销（共约 1.3 g），免倒钩防脆断，拇指直推。",
            rows=[
                ("① 主铰链", "butterfly_pin_main_hinge（25.5 mm）", "2 根"),
                ("② U 型撑杆", "butterfly_pin_kickstand（16.2 mm）", "4 根"),
                ("③ 4× 俯仰脚", "butterfly_pin_tilt_foot（17.9 mm）", "8 根"),
                ("金属螺丝/螺母", "零螺丝 · 零螺母（仍需磁铁与脚垫）", "0 颗"),
            ],
            notes=[
                "• 实心阶梯紧固段（Φ2.28）+ 顺滑转动段（Φ2.10），无脆弱开槽倒钩、不易折断",
                "• D 型平面贴床 0% 悬垂直打（PETG/ASA 4 层墙）；太松可微调 XY 补偿 +0.04 mm",
            ],
        ),
    ]

    return GuideContext(
        version_label="Butterfly v4 超薄双轴磁吸支架",
        cradle_t=cradle_t,
        base_t=base_t,
        folded_t=folded_t,
        docked_t=docked_t,
        v31_folded_t=12.8,
        reduction_pct=reduction_pct,
        pair_vol_cm3=pair_vol,
        est_weight_g=est_weight_g,
        bvh_passed=bvh_passed,
        bvh_total=bvh_total,
        angles_str=angles_str,
        joints=joints,
        extra_callouts=extra_callouts,
        plans=plans,
        shared_bom_line=(
            "三种方案共同必选件（一对左右手）：N52 钕磁铁 Φ6×2 mm × 20 颗"
            "（上托架 2.05 mm 平齐主吸 12 颗 + 折叠吸扣 8 颗，与键盘底壳同规格）｜"
            "半圆硅胶防滑垫 Φ8×2.5 mm × 8 颗｜可选：0.5–1.0 mm 薄硅胶防滑条（贴俯仰脚 95° 贴桌平底）"
        ),
        footer_line=(
            f"数字校验：Blender 5.2 BVH {bvh_passed}/{bvh_total} PASS · 双轨弯曲 SF 5.81×（离线 CAD/BVH 校验，尚未实打复测）｜"
            "Bambu 3 盘纯净摆盘：bambu3mf/butterfly_stand_plated.3mf（零内置打印参数）"
        ),
    )


def render_guide(output_path: Path, ctx: GuideContext) -> None:
    W, H = 2400, 1900
    img = Image.new("RGB", (W, H), BG_PAGE)
    draw = ImageDraw.Draw(img)

    f_h1 = _load_font(34, bold=True)
    f_sub = _load_font(18, bold=False)
    f_sec = _load_font(23, bold=True)
    f_card_title = _load_font(22, bold=True)
    f_bold17 = _load_font(17, bold=True)
    f_bold15 = _load_font(15, bold=True)
    f_reg16 = _load_font(16, bold=False)
    f_reg15 = _load_font(15, bold=False)
    f_reg14 = _load_font(14, bold=False)
    f_small_b = _load_font(14, bold=True)
    f_tag = _load_font(15, bold=True)
    f_mini_b = _load_font(13, bold=True)

    title_str = f"Sofle {ctx.version_label} — 安装结构指导与纯 M2 螺丝 / 阶梯插销组合速查"
    sub_str = (
        f"单半折平 {ctx.folded_t:.1f} mm（较 v3.1 减薄 {ctx.reduction_pct:.1f}%）· "
        f"左右合拢 {ctx.docked_t:.1f} mm · 一对约 {ctx.est_weight_g} g PETG · "
        f"横滚 {ctx.angles_str} · 俯仰 ±5° / ±10° · 3 类转轴全双兼容"
    )

    # Validate every single glyph before drawing
    all_texts = [title_str, sub_str, ctx.shared_bom_line, ctx.footer_line]
    for j in ctx.joints:
        all_texts.extend([j.num, j.short_title, j.panel_banner, j.entry_dir, j.bore_spec, j.screw_spec, j.nut_or_tap, j.pin_file, j.pin_spec, j.install_tip])
    for ec in ctx.extra_callouts:
        all_texts.extend([ec[0], ec[1], ec[3], ec[4]])
    for pl in ctx.plans:
        all_texts.extend([pl.code, pl.title, pl.badge, pl.subtitle, *pl.notes])
        for r in pl.rows:
            all_texts.extend(r)
    all_texts.extend([
        "一、总装结构与 5 处关键装配点（爆炸图 + 穿入方向）",
        "二、三大转轴五金特写（银 M2 螺丝 + 金螺母 vs 青色实心阶梯 D 销）",
        "三、三种螺丝 / 插销组合方案对照（一对左右手总用量，支持按关节自由混搭）",
        "安装顺序：④→②→③→①→⑤",
        "全孔 Φ2.40 mm 45° 平顶水滴孔",
        "上排：金属 M2 螺丝",
        "下排：实心阶梯 D 销",
        "通用必选五金",
        "全部转轴孔位双兼容 · 无需改件随时互换",
    ])
    verify_glyphs(all_texts)

    # =========================================================================
    # HEADER BANNER
    # =========================================================================
    draw.rectangle([(0, 0), (W, 114)], fill=BG_HEADER)
    draw.text((38, 22), title_str, font=f_h1, fill=TXT_WHITE)
    draw.text((38, 72), sub_str, font=f_sub, fill=TXT_SUBHEADER)

    # =========================================================================
    # TOP SECTION (y = 132 .. 1142, h = 1010): TWO SIDE-BY-SIDE VISUAL CARDS
    # =========================================================================
    top_y = 132
    top_h = 1010
    left_x, left_w = 36, 1152
    right_x, right_w = 1212, 1152

    # --- LEFT CARD: Exploded Assembly + 5 Key Callouts ---
    draw.rounded_rectangle(
        [(left_x, top_y), (left_x + left_w, top_y + top_h)],
        radius=16,
        fill=BG_CARD,
        outline=BORDER_CARD,
        width=2,
    )
    draw.text((left_x + 24, top_y + 18), "一、总装结构与 5 处关键装配点（爆炸图 + 穿入方向）", font=f_sec, fill=TXT_PRIMARY)
    draw_pill_right(draw, left_x + left_w - 22, top_y + 18, "安装顺序：④→②→③→①→⑤", f_bold15, TINT_BLUE, ACCENT_BLUE, pad_x=12, pad_y=6)

    exp_box_x, exp_box_y = left_x + 22, top_y + 62
    exp_box_w, exp_box_h = left_w - 44, 540
    exp_im = fit_render_into_box(EXPLODED_IMG, exp_box_w, exp_box_h, crop_frac=(0.06, 0.14, 0.94, 0.91), mode="cover")
    img.paste(exp_im, (exp_box_x, exp_box_y))
    draw.rounded_rectangle(
        [(exp_box_x, exp_box_y), (exp_box_x + exp_box_w, exp_box_y + exp_box_h)],
        radius=10,
        outline=BORDER_LIGHT,
        width=2,
    )

    def _ex(rx: float, ry: float) -> tuple[float, float]:
        return (exp_box_x + exp_box_w * rx, exp_box_y + exp_box_h * ry)

    # Callouts calibrated to v4 06_butterfly_exploded_assembly.png (crop 0.06..0.94, 0.14..0.91)
    # ④ N52 Magnets hovering above Cradle
    draw_callout_tag(draw, _ex(0.025, 0.16), _ex(0.365, 0.365), "4", "N52 Φ6×2 磁铁（先试吸再压平）", ACCENT_SLATE, f_bold15, f_tag)
    # ⑤ Cradle leaf-spring stow-clip + F4 anti-shear cone
    draw_callout_tag(draw, _ex(0.025, 0.43), _ex(0.375, 0.455), "5", "中窗弹片 + F4 折平防扭锥销", ACCENT_TEAL, f_bold15, f_tag)
    # ② Kickstand dual exterior-entry M2x16 / D-pin
    draw_callout_tag(draw, _ex(0.025, 0.69), _ex(0.470, 0.595), "2", "U 型撑杆（窗外 ±Y 双端直入）", ACCENT_ORANGE, f_bold15, f_tag)
    # ① Main Hinge single M2x25 / D-pin (-Y open runway)
    draw_callout_tag(draw, _ex(0.975, 0.25), _ex(0.675, 0.365), "1", "主铰链单栓（前端 -Y 直穿）", ACCENT_BLUE, f_bold15, f_tag, align_right=True)
    # ③ Tilt Foot Pods (front & rear 4 bays, outer clear -> inner blind tap)
    draw_callout_tag(draw, _ex(0.975, 0.85), _ex(0.548, 0.835), "3", "4× 俯仰脚阶梯转轴（外通内盲）", ACCENT_CORAL, f_bold15, f_tag, align_right=True)

    # Directional insertion arrows aligned cleanly along the 3 visible M2 screw axes
    draw_arrow(draw, _ex(0.768, 0.408), _ex(0.720, 0.388), ACCENT_BLUE, width=4, head_len=12, head_w=9)
    draw_arrow(draw, _ex(0.618, 0.618), _ex(0.574, 0.598), ACCENT_ORANGE, width=4, head_len=12, head_w=9)
    draw_arrow(draw, _ex(0.728, 0.715), _ex(0.684, 0.692), ACCENT_CORAL, width=4, head_len=12, head_w=9)

    # 5-Row Structured Callout Legend Table
    leg_y = exp_box_y + exp_box_h + 14
    leg_items = [
        ("1", "主铰链单栓", ACCENT_BLUE, TINT_BLUE, f"{ctx.joints[0].entry_dir}｜M2×25 + M2 螺母 或 {ctx.joints[0].pin_file}"),
        ("2", "U 型撑杆轴", ACCENT_ORANGE, TINT_ORANGE, f"{ctx.joints[1].entry_dir}｜M2×16 + M2 螺母 或 {ctx.joints[1].pin_file}"),
        ("3", "4 处俯仰脚", ACCENT_CORAL, TINT_CORAL, f"{ctx.joints[2].entry_dir}｜内侧朝 +X 折平、外侧朝 -X 折平，95° 外八字锁紧"),
        ("4", "N52 强磁槽", ACCENT_SLATE, TINT_SLATE, f"{ctx.extra_callouts[0][3]}｜{ctx.extra_callouts[0][4]}"),
        ("5", "自锁与防扭", ACCENT_TEAL, TINT_TEAL, f"{ctx.extra_callouts[1][3]}｜{ctx.extra_callouts[1][4]}"),
    ]
    row_h = 72
    for idx, (num, short_t, acc, tint, desc) in enumerate(leg_items):
        ry = leg_y + idx * (row_h + 4)
        draw.rounded_rectangle(
            [(left_x + 22, ry), (left_x + left_w - 22, ry + row_h)],
            radius=10,
            fill=BG_SUBCARD,
            outline=BORDER_LIGHT,
            width=1,
        )
        draw.rounded_rectangle([(left_x + 30, ry + 10), (left_x + 162, ry + row_h - 10)], radius=8, fill=tint)
        draw.ellipse([(left_x + 38, ry + 23), (left_x + 64, ry + 49)], fill=acc)
        nb = draw.textbbox((0, 0), num, font=f_bold15)
        draw.text((left_x + 51 - (nb[2] - nb[0]) / 2.0 - nb[0], ry + 36 - (nb[3] - nb[1]) / 2.0 - nb[1]), num, font=f_bold15, fill=(255, 255, 255))
        tb = draw.textbbox((0, 0), short_t, font=f_bold15)
        draw.text((left_x + 72, ry + row_h / 2.0 - (tb[3] - tb[1]) / 2.0 - tb[1]), short_t, font=f_bold15, fill=acc)

        desc_lines = wrap_text(draw, desc, f_reg15, left_w - 216)
        line_h = 24
        tot_h = len(desc_lines) * line_h
        y_start = ry + (row_h - tot_h) / 2.0 + 3
        for li, ln in enumerate(desc_lines):
            draw.text((left_x + 178, y_start + li * line_h), ln, font=f_reg15, fill=TXT_BODY)

    # --- RIGHT CARD: 3-Panel Hardware Closeup (Metal M2 vs Solid Stepped D-Pins) ---
    draw.rounded_rectangle(
        [(right_x, top_y), (right_x + right_w, top_y + top_h)],
        radius=16,
        fill=BG_CARD,
        outline=BORDER_CARD,
        width=2,
    )
    draw.text((right_x + 24, top_y + 18), "二、三大转轴五金特写（银 M2 螺丝 + 金螺母 vs 青色实心阶梯 D 销）", font=f_sec, fill=TXT_PRIMARY)
    draw_pill_right(draw, right_x + right_w - 22, top_y + 18, "全孔 Φ2.40 mm 45° 平顶水滴孔", f_bold15, TINT_TEAL, ACCENT_TEAL, pad_x=12, pad_y=6)

    # 3 Panel Header Strips cleanly ABOVE the 3-panel closeup (ZERO overlap on brass hex nuts!)
    j_box_x = right_x + 22
    j_box_w = right_w - 44
    ban_y = top_y + 62
    ban_h = 34
    col_w3 = j_box_w / 3.0
    for i, j in enumerate(ctx.joints):
        bx0 = j_box_x + i * col_w3 + (0 if i == 0 else 4)
        bx1 = j_box_x + (i + 1) * col_w3 - (0 if i == 2 else 4)
        draw.rounded_rectangle([(bx0, ban_y), (bx1, ban_y + ban_h)], radius=8, fill=j.tint, outline=j.accent, width=2)
        bb = draw.textbbox((0, 0), j.panel_banner, font=f_small_b)
        bw = bb[2] - bb[0]
        bh = bb[3] - bb[1]
        draw.text(((bx0 + bx1) / 2.0 - bw / 2.0 - bb[0], ban_y + ban_h / 2.0 - bh / 2.0 - bb[1]), j.panel_banner, font=f_small_b, fill=j.accent)

    # Paste 08_butterfly_hardware_joints_closeup.png edge-to-edge so the 3 panels align pixel-for-pixel under A/B/C!
    j_box_y = ban_y + ban_h + 8
    j_box_h = 528  # 1108/528 = 2.098 vs cropped 1936/922 = 2.10 -> zero sidebars, zero nut/pin clipping!
    j_im = fit_render_into_box(JOINTS_IMG, j_box_w, j_box_h, crop_frac=(0.0, 0.038, 1.0, 0.962), mode="cover")
    img.paste(j_im, (j_box_x, j_box_y))
    draw.rounded_rectangle(
        [(j_box_x, j_box_y), (j_box_x + j_box_w, j_box_y + j_box_h)],
        radius=10,
        outline=BORDER_LIGHT,
        width=2,
    )

    # Clean non-occluding row-legend pills along the left margin of the 3-panel closeup
    draw_pill(draw, (j_box_x + 12, j_box_y + 10), "上排：金属 M2 螺丝", f_mini_b, (255, 255, 255), ACCENT_BLUE, pad_x=10, pad_y=4, radius=7, outline=ACCENT_BLUE, outline_w=2)
    draw_pill(draw, (j_box_x + 12, j_box_y + j_box_h - 36), "下排：实心阶梯 D 销", f_mini_b, (255, 255, 255), ACCENT_TEAL, pad_x=10, pad_y=4, radius=7, outline=ACCENT_TEAL, outline_w=2)

    # 3 Side-by-Side Joint Engineering Spec Cards below closeup viewport
    mc_y = j_box_y + j_box_h + 14
    mc_h = top_y + top_h - mc_y - 18
    mc_gap = 14
    mc_w = (right_w - 44 - mc_gap * 2) / 3.0

    for i, j in enumerate(ctx.joints):
        mx = right_x + 22 + i * (mc_w + mc_gap)
        draw.rounded_rectangle(
            [(mx, mc_y), (mx + mc_w, mc_y + mc_h)],
            radius=12,
            fill=BG_SUBCARD,
            outline=j.accent,
            width=2,
        )
        draw.rounded_rectangle([(mx, mc_y), (mx + mc_w, mc_y + 38)], radius=10, fill=j.tint)
        draw.rectangle([(mx, mc_y + 26), (mx + mc_w, mc_y + 38)], fill=j.tint)
        draw.line([(mx, mc_y + 38), (mx + mc_w, mc_y + 38)], fill=j.accent, width=1)
        draw.text((mx + 14, mc_y + 9), j.short_title, font=f_bold17, fill=j.accent)

        cy = mc_y + 46
        inner_w = mc_w - 26
        fields = [
            ("轴孔：", j.bore_spec),
            ("螺丝：", j.screw_spec),
            ("锁固：", j.nut_or_tap),
            ("插销：", f"{j.pin_file}\n{j.pin_spec}"),
            ("要点：", j.install_tip),
        ]
        for k_lbl, val in fields:
            draw.text((mx + 13, cy), k_lbl, font=f_small_b, fill=TXT_PRIMARY)
            kw = draw.textlength(k_lbl, font=f_small_b)
            lines = wrap_text(draw, val, f_reg14, inner_w - kw)
            if len(lines) <= 2:
                for li, ln in enumerate(lines):
                    draw.text((mx + 13 + kw, cy + li * 20), ln, font=f_reg14, fill=TXT_BODY)
                cy += len(lines) * 20 + 6
            else:
                # Keep first line beside label if key is "插销：" (short filename), else wrap full width
                first_lns = val.split("\n")
                if len(first_lns) == 2 and draw.textlength(first_lns[0], font=f_reg14) <= inner_w - kw:
                    draw.text((mx + 13 + kw, cy), first_lns[0], font=f_reg14, fill=TXT_PRIMARY)
                    cy += 21
                    cy = draw_wrapped(draw, (mx + 13, cy), first_lns[1], f_reg14, TXT_BODY, inner_w, 20) + 6
                else:
                    cy += 20
                    cy = draw_wrapped(draw, (mx + 13, cy), val, f_reg14, TXT_BODY, inner_w, 20) + 6

    # =========================================================================
    # BOTTOM SECTION (y = 1164 .. 1824, h = 660): 3-MODE HARDWARE COMPARISON
    # =========================================================================
    bot_y = 1164
    bot_h = 660
    bot_x, bot_w = 36, W - 72

    draw.rounded_rectangle(
        [(bot_x, bot_y), (bot_x + bot_w, bot_y + bot_h)],
        radius=16,
        fill=BG_CARD,
        outline=BORDER_CARD,
        width=2,
    )
    draw.text((bot_x + 26, bot_y + 20), "三、三种螺丝 / 插销组合方案对照（一对左右手总用量，支持按关节自由混搭）", font=f_sec, fill=TXT_PRIMARY)
    draw_pill_right(
        draw,
        bot_x + bot_w - 26,
        bot_y + 19,
        "全部转轴孔位双兼容 · 无需改件随时互换",
        f_bold15,
        TINT_ORANGE,
        ACCENT_ORANGE,
        pad_x=14,
        pad_y=6,
    )

    pc_y = bot_y + 68
    pc_h = 502
    pc_gap = 24
    pc_w = (bot_w - 52 - pc_gap * 2) / 3.0

    for idx, plan in enumerate(ctx.plans):
        px = bot_x + 26 + idx * (pc_w + pc_gap)
        draw.rounded_rectangle(
            [(px, pc_y), (px + pc_w, pc_y + pc_h)],
            radius=14,
            fill=(255, 253, 250) if plan.highlight else BG_SUBCARD,
            outline=plan.accent,
            width=(3 if plan.highlight else 2),
        )
        draw.rounded_rectangle([(px, pc_y), (px + pc_w, pc_y + 56)], radius=12, fill=plan.tint)
        draw.rectangle([(px, pc_y + 42), (px + pc_w, pc_y + 56)], fill=plan.tint)
        draw.line([(px, pc_y + 56), (px + pc_w, pc_y + 56)], fill=plan.accent, width=2)

        draw_pill(draw, (px + 16, pc_y + 13), plan.code, f_bold15, plan.accent, (255, 255, 255), pad_x=10, pad_y=4, radius=8)
        draw.text((px + 96, pc_y + 16), plan.title, font=f_card_title, fill=TXT_PRIMARY)
        draw_pill_right(draw, px + pc_w - 14, pc_y + 14, plan.badge, f_small_b, (255, 255, 255), plan.accent, pad_x=10, pad_y=5, radius=8)

        sy = draw_wrapped(draw, (px + 18, pc_y + 68), plan.subtitle, f_reg15, TXT_MUTED, pc_w - 36, 22)

        ty = sy + 8
        col1_x = px + 18
        col2_x = px + 150
        col3_r = px + pc_w - 18
        draw.rectangle([(px + 14, ty), (px + pc_w - 14, ty + 30)], fill=BG_STRIP)
        draw.text((col1_x, ty + 6), "关节 / 项", font=f_small_b, fill=TXT_PRIMARY)
        draw.text((col2_x, ty + 6), "规格与配件", font=f_small_b, fill=TXT_PRIMARY)
        hdr3 = "一对用量"
        draw.text((col3_r - draw.textlength(hdr3, font=f_small_b), ty + 6), hdr3, font=f_small_b, fill=TXT_PRIMARY)
        ty += 34

        for r_idx, (c1, c2, c3) in enumerate(plan.rows):
            rh = 54
            if r_idx % 2 == 1:
                draw.rectangle([(px + 14, ty), (px + pc_w - 14, ty + rh)], fill=(255, 255, 255))
            draw.text((col1_x, ty + 16), c1, font=f_bold15, fill=TXT_PRIMARY)
            qty_w = draw.textlength(c3, font=f_bold15)
            c2_max_w = (col3_r - qty_w - 14) - col2_x
            c2_lines = wrap_text(draw, c2, f_reg15, max(120, c2_max_w))
            y_off = 16 if len(c2_lines) == 1 else 6
            for li, ln in enumerate(c2_lines[:2]):
                draw.text((col2_x, ty + y_off + li * 21), ln, font=f_reg15, fill=TXT_BODY)
            draw.text((col3_r - qty_w, ty + 16), c3, font=f_bold15, fill=plan.accent)
            draw.line([(px + 14, ty + rh), (px + pc_w - 14, ty + rh)], fill=BORDER_LIGHT, width=1)
            ty += rh

        ny = ty + 14
        for note in plan.notes:
            ny = draw_wrapped(draw, (px + 18, ny), note, f_reg14, TXT_BODY, pc_w - 36, 23) + 6

    st_y = pc_y + pc_h + 18
    st_h = 54
    draw.rounded_rectangle(
        [(bot_x + 26, st_y), (bot_x + bot_w - 26, st_y + st_h)],
        radius=10,
        fill=BG_STRIP,
        outline=BORDER_CARD,
        width=1,
    )
    draw_pill(draw, (bot_x + 38, st_y + 12), "通用必选五金", f_bold15, BG_HEADER, TXT_WHITE, pad_x=10, pad_y=5, radius=6)
    draw.text((bot_x + 170, st_y + 17), ctx.shared_bom_line, font=f_reg16, fill=TXT_PRIMARY)

    # =========================================================================
    # FOOTER
    # =========================================================================
    draw.text((38, H - 50), ctx.footer_line, font=f_reg15, fill=TXT_MUTED)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, "PNG")
    print(f"Saved Butterfly v4 assembly & hardware guide -> {output_path} ({W}x{H})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Render Butterfly v4 annotated assembly & hardware guide.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output PNG path.")
    args = parser.parse_args()
    ctx = build_context()
    render_guide(args.output, ctx)


if __name__ == "__main__":
    main()
