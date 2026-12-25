#!/usr/bin/env python3
"""Render photorealistic real-Gerber top-side shorting guides for BOTH v5 and v4 PCBs.

Outputs:
  - pcb/docs/top_shorting_v5_jp_bat_raw.png (+ .webp)
      Real v5 Gerber renders (Right R-TOP F.Cu & Left L-TOP B.Cu) showing top-side
      JP_BAT_RAW (18.40, 88.20) zero-flywire solder-bridge alongside JP1..4 / JP5..8.
  - pcb/docs/top_shorting_v4_pad_bplus.png (+ .webp)
      Real v4 Gerber renders (from git HEAD or existing v4 PNG) showing top-side
      PAD_BPLUS -> U1 Pin 24 (RAW) shorting (Right 3.1mm, Left 11.6mm), Pin 23 GND
      clearance, mandatory Kapton insulation, and underside v4.5 slider keepout zone.
"""

from __future__ import annotations

import io
import json
import math
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / "pcb" / "docs"
SPEC_PATH = ROOT / "pcb" / "spec" / "improved_sofle_v21_spec.json"
V5_GERBER_ZIP = ROOT / "pcb" / "manufacture" / "Sofle-RGB-v2.1-Improved_Gerber.zip"

sys.path.insert(0, str(DOCS_DIR))
import render_real_pcb as rrp  # noqa: E402

BOARD_W_MM = rrp.BOARD_W_MM
BOARD_H_MM = rrp.BOARD_H_MM

# Controller bay crop window in native Right-Half CAD mm (+X right, +Y up)
CROP_X0 = 4.2
CROP_X1 = 31.8
CROP_Y0 = 68.8
CROP_Y1 = 111.75

FONT_REG_PATH = "/System/Library/Fonts/Hiragino Sans GB.ttc"
FONT_MONO_PATH = "/System/Library/Fonts/Menlo.ttc"


def load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    try:
        if mono:
            return ImageFont.truetype(FONT_MONO_PATH, size, index=1 if bold else 0)
        return ImageFont.truetype(FONT_REG_PATH, size, index=2 if bold else 0)
    except Exception:
        return ImageFont.load_default()


def composite_overlay(base: Image.Image, draw_fn) -> Image.Image:
    """Draw onto a transparent RGBA layer and Porter-Duff alpha-composite onto base."""
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer, "RGBA"))
    return Image.alpha_composite(base, layer)


def render_gerber_bytes(zip_bytes: bytes, ppm: float = 28.0) -> tuple[Image.Image, Image.Image]:
    """Rasterize F.Cu (top) and B.Cu (mirrored bottom) from raw Gerber zip bytes."""
    img_w = int(round(BOARD_W_MM * ppm))
    img_h = int(round(BOARD_H_MM * ppm))
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        gko_txt = z.read("Gerber_BoardOutlineLayer.GKO").decode("utf-8", errors="replace")
        gtl_txt = z.read("Gerber_TopLayer.GTL").decode("utf-8", errors="replace")
        gbl_txt = z.read("Gerber_BottomLayer.GBL").decode("utf-8", errors="replace")
        gts_txt = z.read("Gerber_TopSolderMaskLayer.GTS").decode("utf-8", errors="replace")
        gbs_txt = z.read("Gerber_BottomSolderMaskLayer.GBS").decode("utf-8", errors="replace")
        gto_txt = z.read("Gerber_TopSilkscreenLayer.GTO").decode("utf-8", errors="replace")
        gbo_txt = z.read("Gerber_BottomSilkscreenLayer.GBO").decode("utf-8", errors="replace")
        pth_txt = z.read("Drill_PTH_Through.DRL").decode("utf-8", errors="replace")
        npth_txt = z.read("Drill_NPTH_Through.DRL").decode("utf-8", errors="replace")
        via_txt = z.read("Drill_PTH_Through_Via.DRL").decode("utf-8", errors="replace")

    board, edge = rrp.rasterize_gko_board_mask(gko_txt, ppm, img_w, img_h)
    pth_hole, pth_rim = rrp.rasterize_excellon(pth_txt, ppm, img_w, img_h)
    npth_hole, _ = rrp.rasterize_excellon(npth_txt, ppm, img_w, img_h)
    via_hole, _ = rrp.rasterize_excellon(via_txt, ppm, img_w, img_h)
    pth_comp_hole = pth_hole & (~via_hole)
    pth_comp_rim = pth_rim & (~via_hole)

    gtl = rrp.rasterize_gerber(gtl_txt, ppm, img_w, img_h)
    gts = rrp.rasterize_gerber(gts_txt, ppm, img_w, img_h)
    gto = rrp.rasterize_gerber(gto_txt, ppm, img_w, img_h)
    top_img = rrp.composite_realistic_pcb(
        board, edge, gtl, gts, gto, pth_comp_hole, pth_comp_rim, npth_hole, via_hole, flip_x=False
    )

    gbl = rrp.rasterize_gerber(gbl_txt, ppm, img_w, img_h)
    gbs = rrp.rasterize_gerber(gbs_txt, ppm, img_w, img_h)
    gbo = rrp.rasterize_gerber(gbo_txt, ppm, img_w, img_h)
    bot_img = rrp.composite_realistic_pcb(
        board, edge, gbl, gbs, gbo, pth_comp_hole, pth_comp_rim, npth_hole, via_hole, flip_x=True
    )
    return top_img, bot_img


def load_v4_gerber_bytes() -> bytes | None:
    """Read frozen v4 Gerber zip from git HEAD so v4 renders are native 28 px/mm."""
    try:
        res = subprocess.run(
            ["git", "show", "HEAD:pcb/manufacture/Sofle-RGB-v2.1-Improved_Gerber.zip"],
            cwd=str(ROOT),
            check=True,
            capture_output=True,
        )
        return res.stdout
    except Exception:
        return None


def crop_controller_bay(full_img: Image.Image, face: str, ppm: float) -> tuple[Image.Image, tuple[float, float, float, float]]:
    """Crop controller bay in view mm coords; returns (crop_img, (vx0, vx1, vy0, vy1))."""
    if face == "F.Cu":
        vx0, vx1 = CROP_X0, CROP_X1
    else:
        vx0, vx1 = BOARD_W_MM - CROP_X1, BOARD_W_MM - CROP_X0
    vy0 = BOARD_H_MM - CROP_Y1
    vy1 = BOARD_H_MM - CROP_Y0

    px0 = int(round(vx0 * ppm))
    px1 = int(round(vx1 * ppm))
    py0 = int(round(vy0 * ppm))
    py1 = int(round(vy1 * ppm))
    return full_img.crop((px0, py0, px1, py1)), (vx0, vx1, vy0, vy1)


def draw_dashed_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    color: tuple[int, int, int, int],
    width: int = 2,
    dash: int = 8,
    gap: int = 5,
) -> None:
    x0, y0, x1, y1 = box
    edges = [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]
    for (ax, ay), (bx, by) in edges:
        dist = math.hypot(bx - ax, by - ay)
        if dist < 1:
            continue
        ux, uy = (bx - ax) / dist, (by - ay) / dist
        pos = 0.0
        while pos < dist:
            end = min(dist, pos + dash)
            draw.line([(ax + ux * pos, ay + uy * pos), (ax + ux * end, ay + uy * end)], fill=color, width=width)
            pos += dash + gap


def draw_callout_pill(
    draw: ImageDraw.ImageDraw,
    anchor_xy: tuple[float, float],
    box_x: float,
    box_y: float,
    title: str,
    subtitle: str | None,
    accent: tuple[int, int, int],
    align: str = "left",
    max_w: int = 224,
) -> tuple[float, float, float, float]:
    """Draw a sleek dark callout badge with leader line to anchor_xy (never overflows)."""
    pad_x, pad_y = 11, 8
    inner_max = max_w - pad_x * 2 - 4

    # Auto-fit font size so text NEVER overflows pill border
    title_sz = 15
    while title_sz > 11:
        f_title = load_font(title_sz, bold=True)
        tb = draw.textbbox((0, 0), title, font=f_title)
        if (tb[2] - tb[0]) <= inner_max:
            break
        title_sz -= 1
    tw, th = tb[2] - tb[0], tb[3] - tb[1]

    f_sub = load_font(12, bold=False)
    sw, sh = 0, 0
    if subtitle:
        sub_sz = 12
        while sub_sz > 9:
            f_sub = load_font(sub_sz, bold=False)
            sb = draw.textbbox((0, 0), subtitle, font=f_sub)
            if (sb[2] - sb[0]) <= inner_max:
                break
            sub_sz -= 1
        sw, sh = sb[2] - sb[0], sb[3] - sb[1]

    bw = min(max_w, max(tw, sw) + pad_x * 2 + 4)
    bh = th + (sh + 6 if subtitle else 0) + pad_y * 2

    if align == "right":
        x0 = box_x - bw
        x1 = box_x
        lead_start = (x1, box_y + bh / 2)
    else:
        x0 = box_x
        x1 = box_x + bw
        lead_start = (x0, box_y + bh / 2)
    y0, y1 = box_y, box_y + bh

    # Elbow leader line
    ax, ay = anchor_xy
    mid_x = lead_start[0] + (16 if align == "right" else -16)
    draw.line([lead_start, (mid_x, lead_start[1]), (ax, ay)], fill=(*accent, 235), width=2)
    draw.ellipse([ax - 4, ay - 4, ax + 4, ay + 4], fill=(*accent, 255), outline=(12, 15, 20, 255), width=1)

    # Pill background + accent left bar
    draw.rounded_rectangle([x0, y0, x1, y1], radius=8, fill=(18, 22, 30, 245), outline=(*accent, 225), width=2)
    draw.rounded_rectangle([x0 + 2, y0 + 2, x0 + 6, y1 - 2], radius=2, fill=(*accent, 255))

    tx = x0 + pad_x + 3
    ty = y0 + pad_y - 1
    draw.text((tx, ty), title, font=f_title, fill=(246, 244, 238, 255))
    if subtitle:
        draw.text((tx, ty + th + 6), subtitle, font=f_sub, fill=(176, 188, 204, 255))
    return (x0, y0, x1, y1)


def make_figure(
    version_tag: str,
    title: str,
    subtitle: str,
    footer: str,
    top_fcu: Image.Image,
    bot_bcu: Image.Image,
    ppm_src: float,
    spec: dict[str, Any],
    mode: str,
    out_png: Path,
    out_webp: Path,
) -> None:
    W, H = 2080, 1140
    canvas = Image.new("RGBA", (W, H), (15, 18, 23, 255))
    draw = ImageDraw.Draw(canvas, "RGBA")

    # Header bar
    draw.rectangle([0, 0, W, 94], fill=(22, 26, 34, 255))
    draw.line([(0, 94), (W, 94)], fill=(48, 56, 70, 255), width=2)

    badge_col = (34, 197, 94) if mode == "v5" else (245, 158, 11)
    badge_bg = (20, 48, 34, 255) if mode == "v5" else (54, 38, 16, 255)
    draw.rounded_rectangle([28, 20, 134, 72], radius=10, fill=badge_bg, outline=(*badge_col, 240), width=2)
    f_badge = load_font(21, bold=True, mono=True)
    bb = draw.textbbox((0, 0), version_tag, font=f_badge)
    draw.text(
        (81 - (bb[2] - bb[0]) / 2, 46 - (bb[3] - bb[1]) / 2 - 2),
        version_tag,
        font=f_badge,
        fill=(*badge_col, 255),
    )

    draw.text((152, 19), title, font=load_font(26, bold=True), fill=(242, 239, 232, 255))
    draw.text((152, 56), subtitle, font=load_font(15, bold=False), fill=(154, 165, 182, 255))

    # Lookup spec helpers
    comp_by_ref = {c["ref"]: c for c in spec["components"]}
    u1 = comp_by_ref["U1"]
    jp_bat = comp_by_ref["JP_BAT_RAW"]
    pad_bp = comp_by_ref["PAD_BPLUS"]

    # Two side-by-side cards (1000px each -> ~249px side margins around 502px PCB crop!)
    card_w = 1000
    card_h = 944
    card_y = 114
    card_xs = [28, 1052]

    panels = [
        ("R", "F.Cu", top_fcu, "右手顶面 · R-TOP (F.Cu 朝上)", "主控插 B 组 · 顶面焊 JP1–JP4" + (" + JP_BAT_RAW" if mode == "v5" else " + 顶面短接 3.1 mm")),
        ("L", "B.Cu", bot_bcu, "左手顶面 · L-TOP (B.Cu 朝上)", "主控插 A 组 · 顶面焊 JP5–JP8" + (" + JP_BAT_RAW" if mode == "v5" else " + 顶面短接 11.6 mm")),
    ]

    pcb_target_h = 784
    crop_w_mm = CROP_X1 - CROP_X0
    crop_h_mm = CROP_Y1 - CROP_Y0
    scale_px_per_mm = pcb_target_h / crop_h_mm
    pcb_target_w = int(round(crop_w_mm * scale_px_per_mm))  # ~504 px inside 1000 px card -> ~248 px margin each side

    for idx, (hand, face, full_img, card_title, card_sub) in enumerate(panels):
        cx0 = card_xs[idx]
        cx1 = cx0 + card_w
        cy0 = card_y
        cy1 = card_y + card_h

        # Card surface
        draw = ImageDraw.Draw(canvas, "RGBA")
        draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=14, fill=(21, 25, 32, 255), outline=(46, 54, 68, 255), width=2)
        draw.text((cx0 + 24, cy0 + 16), card_title, font=load_font(20, bold=True), fill=(244, 214, 134, 255))
        draw.text((cx0 + 24, cy0 + 46), card_sub, font=load_font(14, bold=False), fill=(154, 165, 182, 255))

        # Place crisp PCB crop centered horizontally
        crop_raw, (vx0, vx1, vy0, vy1) = crop_controller_bay(full_img, face, ppm_src)
        crop_resized = crop_raw.resize((pcb_target_w, pcb_target_h), Image.Resampling.LANCZOS)

        pcb_x0 = cx0 + (card_w - pcb_target_w) // 2
        pcb_y0 = cy0 + 106

        # Subtle drop frame around PCB viewport
        draw.rounded_rectangle(
            [pcb_x0 - 8, pcb_y0 - 8, pcb_x0 + pcb_target_w + 8, pcb_y0 + pcb_target_h + 8],
            radius=10,
            fill=(11, 13, 17, 255),
            outline=(42, 49, 62, 255),
            width=1,
        )
        canvas.alpha_composite(crop_resized, (pcb_x0, pcb_y0))

        # USB-C edge indicator above PCB
        draw = ImageDraw.Draw(canvas, "RGBA")
        f_usb = load_font(14, bold=True)
        usb_txt = "▲ USB-C 顶边 (Y = 111.75 mm)"
        ub = draw.textbbox((0, 0), usb_txt, font=f_usb)
        draw.text((pcb_x0 + pcb_target_w / 2 - (ub[2] - ub[0]) / 2, pcb_y0 - 30), usb_txt, font=f_usb, fill=(125, 211, 252, 255))

        def cad_to_px(x_cad: float, y_cad: float) -> tuple[float, float]:
            vx = x_cad if face == "F.Cu" else (BOARD_W_MM - x_cad)
            vy = BOARD_H_MM - y_cad
            px = pcb_x0 + (vx - vx0) * scale_px_per_mm
            py = pcb_y0 + (vy - vy0) * scale_px_per_mm
            return px, py

        # Active U1 header rails (dashed cyan outline)
        target_set = "set_B" if hand == "R" else "set_A"
        u1_pads = [p for p in u1["pads"] if str(p.get("set", "")).startswith(target_set)]
        u1_pts = [cad_to_px(p["world_cad_mm"][0], p["world_cad_mm"][1]) for p in u1_pads]
        u1_xs = [pt[0] for pt in u1_pts]
        u1_ys = [pt[1] for pt in u1_pts]
        rail_half_w = 1.35 * scale_px_per_mm
        rail_pad_y = 1.45 * scale_px_per_mm
        left_rail_x = min(u1_xs)
        right_rail_x = max(u1_xs)

        def draw_rails(d: ImageDraw.ImageDraw) -> None:
            draw_dashed_rect(
                d,
                (left_rail_x - rail_half_w, min(u1_ys) - rail_pad_y, left_rail_x + rail_half_w, max(u1_ys) + rail_pad_y),
                (56, 189, 248, 175),
                width=2,
            )
            draw_dashed_rect(
                d,
                (right_rail_x - rail_half_w, min(u1_ys) - rail_pad_y, right_rail_x + rail_half_w, max(u1_ys) + rail_pad_y),
                (56, 189, 248, 175),
                width=2,
            )

        canvas = composite_overlay(canvas, draw_rails)

        # Active top OLED jumpers (JP1..4 on R, JP5..8 on L)
        jp_refs = ["JP1", "JP2", "JP3", "JP4"] if hand == "R" else ["JP5", "JP6", "JP7", "JP8"]
        jp_pts = [cad_to_px(comp_by_ref[r]["cad_xy_mm"][0], comp_by_ref[r]["cad_xy_mm"][1]) for r in jp_refs]
        jpx0 = min(pt[0] for pt in jp_pts) - 1.3 * scale_px_per_mm
        jpx1 = max(pt[0] for pt in jp_pts) + 1.3 * scale_px_per_mm
        jpy0 = min(pt[1] for pt in jp_pts) - 1.9 * scale_px_per_mm
        jpy1 = max(pt[1] for pt in jp_pts) + 1.9 * scale_px_per_mm

        left_col_x = cx0 + 236
        right_col_x = cx0 + card_w - 236
        pill_max_w = 220

        if mode == "v5":
            bx, by = cad_to_px(jp_bat["cad_xy_mm"][0], jp_bat["cad_xy_mm"][1])
            p1x, p1y = cad_to_px(17.60, 88.20)
            p2x, p2y = cad_to_px(19.20, 88.20)
            pad_hw = 0.65 * scale_px_per_mm
            pad_hh = 0.80 * scale_px_per_mm
            sl_pts = [cad_to_px(12.80, 104.95), cad_to_px(23.90, 101.80)]
            sx0, sx1 = min(sl_pts[0][0], sl_pts[1][0]), max(sl_pts[0][0], sl_pts[1][0])
            sy0, sy1 = min(sl_pts[0][1], sl_pts[1][1]), max(sl_pts[0][1], sl_pts[1][1])

            # 1. Translucent focus overlays (properly alpha-composited so real pads & silkscreen stay crystal-clear!)
            def draw_v5_overlays(d: ImageDraw.ImageDraw) -> None:
                # Subtle amber dashed box around JP1..4 / JP5..8
                draw_dashed_rect(d, (jpx0, jpy0, jpx1, jpy1), (245, 158, 11, 220), width=2)
                # Underside slider safe zone reference at top (clearly far away!)
                d.rectangle([sx0, sy0, sx1, sy1], fill=(168, 85, 247, 26))
                draw_dashed_rect(d, (sx0, sy0, sx1, sy1), (192, 132, 252, 185), width=2, dash=6, gap=4)
                # Subtle emerald outer frame around JP_BAT_RAW + its silkscreen (real silver pads fully visible!)
                d.rounded_rectangle(
                    [bx - 3.6 * scale_px_per_mm, by - 2.6 * scale_px_per_mm, bx + 3.6 * scale_px_per_mm, by + 2.6 * scale_px_per_mm],
                    radius=8,
                    fill=(34, 197, 94, 30),
                    outline=(34, 197, 94, 245),
                    width=3,
                )

            canvas = composite_overlay(canvas, draw_v5_overlays)

            # 2. Translucent molten-solder bridge hint connecting Pad 1 <-> Pad 2 across the 0.30mm gap
            def draw_solder_bridge(d: ImageDraw.ImageDraw) -> None:
                arch_x0 = min(p1x, p2x) - pad_hw * 0.45
                arch_x1 = max(p1x, p2x) + pad_hw * 0.45
                d.rounded_rectangle(
                    [arch_x0, by - pad_hh * 0.62, arch_x1, by + pad_hh * 0.62],
                    radius=int(pad_hh * 0.58),
                    fill=(241, 245, 249, 135),
                    outline=(74, 222, 128, 250),
                    width=2,
                )
                # Crisp bridge arrow / center specular highlight showing the 0.30 mm bridge
                d.rounded_rectangle(
                    [arch_x0 + 7, by - pad_hh * 0.34, arch_x1 - 7, by - pad_hh * 0.04],
                    radius=3,
                    fill=(255, 255, 255, 190),
                )

            canvas = composite_overlay(canvas, draw_solder_bridge)

            # 3. Callouts neatly positioned in Left & Right dark margins
            u1_raw = next(p for p in u1_pads if p["pad_num"] == "24")
            rx, ry = cad_to_px(u1_raw["world_cad_mm"][0], u1_raw["world_cad_mm"][1])
            bpx, bpy = cad_to_px(pad_bp["cad_xy_mm"][0], pad_bp["cad_xy_mm"][1])

            def draw_v5_callouts(d: ImageDraw.ImageDraw) -> None:
                # Top-left: U1 active set
                draw_callout_pill(
                    d,
                    (rx, ry),
                    left_col_x,
                    pcb_y0 + 52,
                    f"U1 {'B 组' if hand == 'R' else 'A 组'} Pin 24",
                    "0.65mm 铜线已连 JP_BAT_RAW",
                    (56, 189, 248),
                    align="right",
                    max_w=pill_max_w,
                )
                # Mid-left: JP_BAT_RAW bridge instruction (HERO!)
                draw_callout_pill(
                    d,
                    (bx - 3.6 * scale_px_per_mm, by),
                    left_col_x,
                    by - 32,
                    "★ 顶面桥接 JP_BAT_RAW",
                    "一滴焊锡连通 · 零飞线",
                    (34, 197, 94),
                    align="right",
                    max_w=pill_max_w,
                )
                # Bottom-left: JP1-4 / JP5-8
                draw_callout_pill(
                    d,
                    (jpx0, (jpy0 + jpy1) / 2),
                    left_col_x,
                    (jpy0 + jpy1) / 2 - 26,
                    f"同步焊 {'JP1–JP4' if hand == 'R' else 'JP5–JP8'}",
                    "仅焊顶面 · 严禁双面同焊",
                    (245, 158, 11),
                    align="right",
                    max_w=pill_max_w,
                )
                # Top-right: Underside slider keepout
                draw_callout_pill(
                    d,
                    (sx1, (sy0 + sy1) / 2),
                    right_col_x,
                    pcb_y0 + 70,
                    "背面滑块防抬锁块区",
                    "Y=101.8–105.0mm 零干扰",
                    (192, 132, 252),
                    align="left",
                    max_w=pill_max_w,
                )
                # Mid-right: PAD_B+ / B- test points only
                draw_callout_pill(
                    d,
                    (bpx, bpy),
                    right_col_x,
                    pcb_y0 + 210,
                    "PAD_B+ / B- 留空",
                    "v5 仅作测试点 · 免焊线",
                    (148, 163, 184),
                    align="left",
                    max_w=pill_max_w,
                )
                # Lower-right: Safety + Z clearance
                draw_callout_pill(
                    d,
                    (bx + 3.6 * scale_px_per_mm, by),
                    right_col_x,
                    by - 32,
                    "nRF52840 专用",
                    "距主控 >4.5mm · 5V 勿桥",
                    (239, 68, 68),
                    align="left",
                    max_w=pill_max_w,
                )

            canvas = composite_overlay(canvas, draw_v5_callouts)

        else:
            # === v4 OLD BOARD TOP-SIDE SHORTING GUIDE ===
            u1_raw = next(p for p in u1_pads if p["pad_num"] == "24")
            u1_gnd = next(p for p in u1_pads if p["pad_num"] == "23")
            bpx, bpy = cad_to_px(pad_bp["cad_xy_mm"][0], pad_bp["cad_xy_mm"][1])
            rx, ry = cad_to_px(u1_raw["world_cad_mm"][0], u1_raw["world_cad_mm"][1])
            gx, gy = cad_to_px(u1_gnd["world_cad_mm"][0], u1_gnd["world_cad_mm"][1])

            sl_pts = [cad_to_px(12.80, 104.95), cad_to_px(23.90, 101.80)]
            sx0, sx1 = min(sl_pts[0][0], sl_pts[1][0]), max(sl_pts[0][0], sl_pts[1][0])
            sy0, sy1 = min(sl_pts[0][1], sl_pts[1][1]), max(sl_pts[0][1], sl_pts[1][1])

            # Kapton strip centered over the jumper path + upper Type-C iron-shell clearance zone
            kap_x0 = min(rx, bpx) - 2.0 * scale_px_per_mm
            kap_x1 = max(rx, bpx) + 2.2 * scale_px_per_mm
            if hand == "R":
                # Extend gently over USB-C underside zone so user sees insulation boundary
                kap_x1 = max(kap_x1, cad_to_px(22.5, 104.5)[0])
            kap_y0 = min(ry, bpy) - 2.6 * scale_px_per_mm
            kap_y1 = max(ry, bpy) + 2.0 * scale_px_per_mm

            # 1. Translucent slider projection (layer 1)
            def draw_v4_slider(d: ImageDraw.ImageDraw) -> None:
                d.rectangle([sx0, sy0, sx1, sy1], fill=(168, 85, 247, 30))
                draw_dashed_rect(d, (sx0, sy0, sx1, sy1), (192, 132, 252, 225), width=2, dash=6, gap=4)
                draw_dashed_rect(d, (jpx0, jpy0, jpx1, jpy1), (245, 158, 11, 165), width=2)

            canvas = composite_overlay(canvas, draw_v4_slider)

            # 2. Translucent amber Kapton tape film (layer 2 - real pads & silkscreen clearly show through!)
            def draw_v4_kapton(d: ImageDraw.ImageDraw) -> None:
                d.rounded_rectangle(
                    [kap_x0, kap_y0, kap_x1, kap_y1],
                    radius=6,
                    fill=(245, 158, 11, 52),
                    outline=(251, 191, 36, 215),
                    width=2,
                )

            canvas = composite_overlay(canvas, draw_v4_kapton)

            # 3. Crisp top-side insulated red jumper wire + pad target rings (layer 3)
            mx = (bpx + rx) / 2.0
            ctrl_y = min(bpy, ry) - (1.4 if hand == "R" else 2.2) * scale_px_per_mm
            wire_pts = []
            for t_i in range(25):
                t = t_i / 24.0
                wx = (1 - t) ** 2 * bpx + 2 * (1 - t) * t * mx + t**2 * rx
                wy = (1 - t) ** 2 * bpy + 2 * (1 - t) * t * ctrl_y + t**2 * ry
                wire_pts.append((wx, wy))

            r_bp = 1.45 * scale_px_per_mm
            r_raw = 1.30 * scale_px_per_mm
            r_gnd = 1.15 * scale_px_per_mm

            def draw_v4_wire(d: ImageDraw.ImageDraw) -> None:
                d.line([(x + 2, y + 3) for x, y in wire_pts], fill=(0, 0, 0, 145), width=10, joint="curve")
                d.line(wire_pts, fill=(220, 38, 38, 255), width=8, joint="curve")
                d.line(wire_pts, fill=(252, 165, 165, 225), width=3, joint="curve")
                d.ellipse([bpx - r_bp, bpy - r_bp, bpx + r_bp, bpy + r_bp], outline=(251, 191, 36, 255), width=3)
                d.ellipse([rx - r_raw, ry - r_raw, rx + r_raw, ry + r_raw], outline=(239, 68, 68, 255), width=3)
                d.ellipse([gx - r_gnd, gy - r_gnd, gx + r_gnd, gy + r_gnd], outline=(56, 189, 248, 255), width=3)

            canvas = composite_overlay(canvas, draw_v4_wire)

            cn_x, cn_y = cad_to_px(18.40, 101.05)

            # 4. Callouts neatly positioned in Left & Right margins (layer 4)
            def draw_v4_callouts(d: ImageDraw.ImageDraw) -> None:
                # Left 1: Pin 24 RAW
                draw_callout_pill(
                    d,
                    (rx, ry),
                    left_col_x,
                    pcb_y0 + 30,
                    f"② U1 {'B 组' if hand == 'R' else 'A 组'} Pin 24",
                    "顶面焊盘 / 排母根部 (RAW)",
                    (239, 68, 68),
                    align="right",
                    max_w=pill_max_w,
                )
                # Left 2: Pin 23 GND warning
                draw_callout_pill(
                    d,
                    (gx, gy),
                    left_col_x,
                    pcb_y0 + 126,
                    "Pin 23 GND 勿连锡",
                    "距 Pin 24 仅 2.54 mm",
                    (56, 189, 248),
                    align="right",
                    max_w=pill_max_w,
                )
                # Left 3: Top-side Kapton mandatory insulation
                draw_callout_pill(
                    d,
                    (kap_x0, (kap_y0 + kap_y1) / 2),
                    left_col_x,
                    pcb_y0 + 236,
                    "★ 必贴 Kapton 胶带",
                    "距 Type-C 铁壳 +1.2~1.8mm",
                    (245, 158, 11),
                    align="right",
                    max_w=pill_max_w,
                )
                # Left 4: Bottom OLED jumpers reference
                draw_callout_pill(
                    d,
                    (jpx0, (jpy0 + jpy1) / 2),
                    left_col_x,
                    (jpy0 + jpy1) / 2 - 26,
                    f"顶面焊 {'JP1–JP4' if hand == 'R' else 'JP5–JP8'}",
                    "仅焊顶面 · 严禁双面同焊",
                    (245, 158, 11),
                    align="right",
                    max_w=pill_max_w,
                )

                # Right 1: PAD_BPLUS + wire length!
                dist_str = "顶面仅 3.1 mm 细线短接" if hand == "R" else "顶面 ~11.6 mm 贴板短接"
                draw_callout_pill(
                    d,
                    (bpx, bpy),
                    right_col_x,
                    pcb_y0 + 30,
                    "① PAD_B+ 顶盘 (PTH)",
                    dist_str,
                    (245, 158, 11),
                    align="left",
                    max_w=pill_max_w,
                )
                # Right 2: Underside slider keepout explanation!
                draw_callout_pill(
                    d,
                    (sx1, (sy0 + sy1) / 2),
                    right_col_x,
                    pcb_y0 + 132,
                    "为何改走顶面？",
                    "背面此区距滑块仅 0.25mm",
                    (192, 132, 252),
                    align="left",
                    max_w=pill_max_w,
                )
                # Right 3: CN1 north pad thin solder + fallback
                draw_callout_pill(
                    d,
                    (cn_x, cn_y),
                    right_col_x,
                    pcb_y0 + 240,
                    "背面 CN1 北端薄平吃锡",
                    "背面备选: 漆包线绕 Y<101.5",
                    (148, 163, 184),
                    align="left",
                    max_w=pill_max_w,
                )
                # Right 4: Method B note
                draw_callout_pill(
                    d,
                    (bpx + r_bp * 0.7, bpy + r_bp * 0.7),
                    right_col_x,
                    pcb_y0 + 350,
                    "方案 B: 直连主控 B+",
                    "冷门板 RAW 不通 B+ 时引线",
                    (34, 197, 94),
                    align="left",
                    max_w=pill_max_w,
                )

            canvas = composite_overlay(canvas, draw_v4_callouts)

    # Bottom footer strip
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.rectangle([0, H - 56, W, H], fill=(20, 24, 31, 255))
    draw.line([(0, H - 56), (W, H - 56)], fill=(48, 56, 70, 255), width=2)
    f_foot = load_font(15, bold=True)
    fb = draw.textbbox((0, 0), footer, font=f_foot)
    draw.text((W / 2 - (fb[2] - fb[0]) / 2, H - 38), footer, font=f_foot, fill=(230, 234, 242, 255))

    rgb = canvas.convert("RGB")
    rgb.save(out_png, optimize=True)
    rgb.save(out_webp, format="WEBP", quality=92, method=5)
    print(f"Saved {out_png.name} ({out_png.stat().st_size:,} B) & {out_webp.name} ({out_webp.stat().st_size:,} B)")


def main() -> None:
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    ppm = 28.0

    print("1. Rendering native 28 px/mm v5 Gerbers...")
    v5_top, v5_bot = render_gerber_bytes(V5_GERBER_ZIP.read_bytes(), ppm=ppm)
    make_figure(
        version_tag="v5 PCB",
        title="Sofle RGB v2.1+ (v5 新板) · 顶面一滴锡桥接 JP_BAT_RAW 实景对照图（免飞线）",
        subtitle="基于最新导出 v5 生产 Gerber 1:1 渲染（28 px/mm） · Step 07 顶面与 JP1–4 / JP5–8 一并完成 · 背面零凸起、距滑块锁块 +12.80 mm",
        footer="v5 新板操作铁律：仅限 ProMicro nRF52840 / nice!nano v2（RAW 与 B+ 直通）在顶面桥接 JP_BAT_RAW（二选一焊一面即可）；有线 5V ATmega32U4 / RP2040 严禁桥接！",
        top_fcu=v5_top,
        bot_bcu=v5_bot,
        ppm_src=ppm,
        spec=spec,
        mode="v5",
        out_png=DOCS_DIR / "top_shorting_v5_jp_bat_raw.png",
        out_webp=DOCS_DIR / "top_shorting_v5_jp_bat_raw.webp",
    )

    print("2. Rendering native 28 px/mm v4 Gerbers (from git HEAD)...")
    v4_bytes = load_v4_gerber_bytes()
    if v4_bytes is not None:
        v4_top, v4_bot = render_gerber_bytes(v4_bytes, ppm=ppm)
        v4_ppm = ppm
    else:
        v4_top = Image.open(DOCS_DIR / "pcb_v4_top_FCu.png").convert("RGBA")
        v4_bot = Image.open(DOCS_DIR / "pcb_v4_bot_BCu.png").convert("RGBA")
        v4_ppm = v4_top.width / BOARD_W_MM

    make_figure(
        version_tag="v4 PCB",
        title="Sofle RGB v2.1+ (已打样 v4 旧板) · 顶面短接 PAD_BPLUS → U1 Pin 24 (RAW) 实景对照图",
        subtitle="基于已打样 v4 生产 Gerber 1:1 渲染（28 px/mm） · 利用 PTH 通孔改在顶面短接，彻底避开背面 v4.5 电源拨杆防抬锁块",
        footer="v4 旧板操作铁律：顶面短接右手 3.1 mm / 左手 11.6 mm（严防连锡 Pin 23 GND），必在线面与 Type-C 铁壳双贴 Kapton 胶带；背面 CN1 北端焊盘吃锡务必薄平！",
        top_fcu=v4_top,
        bot_bcu=v4_bot,
        ppm_src=v4_ppm,
        spec=spec,
        mode="v4",
        out_png=DOCS_DIR / "top_shorting_v4_pad_bplus.png",
        out_webp=DOCS_DIR / "top_shorting_v4_pad_bplus.webp",
    )


if __name__ == "__main__":
    main()
