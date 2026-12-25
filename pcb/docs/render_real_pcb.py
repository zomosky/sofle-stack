#!/usr/bin/env python3
"""Photorealistic matte-black + HASL silver + white silkscreen renderer for v4 Gerbers.

Parses `pcb/manufacture/Sofle-RGB-v2.1-Improved_Gerber.zip` directly (RS-274X + Excellon)
and outputs pixel-exact millimeter-registered Top (F.Cu) and Bottom (B.Cu, physically
horizontally flipped) PNG/WebP renders for embedding in `soldering_guide.html`.
"""

from __future__ import annotations

import math
import re
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
GERBER_ZIP = ROOT / "pcb" / "manufacture" / "Sofle-RGB-v2.1-Improved_Gerber.zip"
OUT_DIR = ROOT / "pcb" / "docs"

BOARD_W_MM = 143.3702
BOARD_H_MM = 111.7500


def mm_to_px(x_mm: float, y_mm: float, ppm: float, img_h: int) -> tuple[float, float]:
    """Convert CAD mm (origin bottom-left, +Y up) to PIL px (origin top-left, +Y down)."""
    return x_mm * ppm, img_h - y_mm * ppm


def parse_apertures(text: str) -> dict[str, dict[str, Any]]:
    aps: dict[str, dict[str, Any]] = {}
    for m in re.finditer(r"%ADD(\d+)([A-Za-z]+),([^*%]+)\*%", text):
        code = f"D{m.group(1)}"
        kind = m.group(2)
        params = [float(p) for p in m.group(3).split("X")]
        aps[code] = {"kind": kind, "params": params}
    return aps


def draw_thick_segment(
    draw: ImageDraw.ImageDraw,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    w_px: float,
    val: int = 255,
) -> None:
    r = max(0.5, w_px / 2.0)
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 1e-4:
        draw.ellipse([x0 - r, y0 - r, x0 + r, y0 + r], fill=val)
        return
    # Round-capped thick stroke polygon + end circles
    nx, ny = -dy / dist * r, dx / dist * r
    draw.polygon([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], fill=val)
    draw.ellipse([x0 - r, y0 - r, x0 + r, y0 + r], fill=val)
    draw.ellipse([x1 - r, y1 - r, x1 + r, y1 + r], fill=val)


def draw_flash(
    draw: ImageDraw.ImageDraw,
    ap: dict[str, Any],
    x_mm: float,
    y_mm: float,
    ppm: float,
    img_h: int,
    val: int = 255,
) -> None:
    cx, cy = mm_to_px(x_mm, y_mm, ppm, img_h)
    kind = ap["kind"]
    p = ap["params"]

    if kind == "C":
        r = p[0] * ppm / 2.0
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=val)
    elif kind == "R":
        hw, hh = p[0] * ppm / 2.0, p[1] * ppm / 2.0
        draw.rectangle([cx - hw, cy - hh, cx + hw, cy + hh], fill=val)
    elif kind == "O":
        w, h = p[0] * ppm, p[1] * ppm
        if w >= h:
            r = h / 2.0
            span = (w - h) / 2.0
            draw.rectangle([cx - span, cy - r, cx + span, cy + r], fill=val)
            draw.ellipse([cx - span - r, cy - r, cx - span + r, cy + r], fill=val)
            draw.ellipse([cx + span - r, cy - r, cx + span + r, cy + r], fill=val)
        else:
            r = w / 2.0
            span = (h - w) / 2.0
            draw.rectangle([cx - r, cy - span, cx + r, cy + span], fill=val)
            draw.ellipse([cx - r, cy - span - r, cx + r, cy - span + r], fill=val)
            draw.ellipse([cx - r, cy + span - r, cx + r, cy + span + r], fill=val)
    elif kind == "Rect":
        # %AMRect*21,1,$1,$2,0,0,$3*%  (w, h, angle_deg CCW in CAD)
        w, h, ang_deg = p[0] * ppm, p[1] * ppm, p[2]
        ang = math.radians(ang_deg)
        ca, sa = math.cos(ang), math.sin(ang)
        hw, hh = w / 2.0, h / 2.0
        pts = []
        for lx, ly in [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]:
            rx = lx * ca - ly * sa
            ry = lx * sa + ly * ca
            # CAD +Y is image -Y
            pts.append((cx + rx, cy - ry))
        draw.polygon(pts, fill=val)
    elif kind == "RoundRect":
        # %AMRoundRect* diameter $1, corner1 ($2,$3), corner2 ($4,$5), mirrored to 4 corners
        d_px = p[0] * ppm
        r = d_px / 2.0
        c1 = (p[1] * ppm, -p[2] * ppm)
        c2 = (p[3] * ppm, -p[4] * ppm)
        c3 = (-p[1] * ppm, p[2] * ppm)
        c4 = (-p[3] * ppm, p[4] * ppm)
        corners = [(cx + dx, cy + dy) for dx, dy in (c1, c2, c3, c4)]
        draw.polygon(corners, fill=val)
        for i in range(4):
            ax, ay = corners[i]
            bx, by = corners[(i + 1) % 4]
            draw_thick_segment(draw, ax, ay, bx, by, d_px, val=val)


def rasterize_gerber(text: str, ppm: float, img_w: int, img_h: int) -> np.ndarray:
    """Rasterize an EasyEDA Pro RS-274X Gerber layer to a uint8 binary mask."""
    aps = parse_apertures(text)
    img = Image.new("L", (img_w, img_h), 0)
    draw = ImageDraw.Draw(img)

    cur_ap: dict[str, Any] | None = None
    cur_x, cur_y = 0.0, 0.0
    in_region = False
    region_pts: list[tuple[float, float]] = []
    interp = "G01"

    token_re = re.compile(r"([XYIJ])(-?\d+)")

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("G04") or line.startswith("%"):
            continue
        for cmd in line.split("*"):
            cmd = cmd.strip()
            if not cmd:
                continue
            if cmd == "G36":
                in_region = True
                region_pts = []
                continue
            if cmd == "G37":
                if len(region_pts) >= 3:
                    draw.polygon(region_pts, fill=255)
                in_region = False
                region_pts = []
                continue
            if cmd.startswith("G54D"):
                cur_ap = aps.get(cmd[3:])
                continue
            if re.fullmatch(r"D\d{2,}", cmd):
                cur_ap = aps.get(cmd)
                continue
            if cmd in ("G75", "G74", "M02"):
                continue

            if cmd.startswith("G01"):
                interp = "G01"
                cmd = cmd[3:]
            elif cmd.startswith("G02"):
                interp = "G02"
                cmd = cmd[3:]
            elif cmd.startswith("G03"):
                interp = "G03"
                cmd = cmd[3:]

            d_match = re.search(r"D0([123])$", cmd)
            if not d_match:
                continue
            d_op = int(d_match.group(1))
            coord_part = cmd[: d_match.start()]
            vals = {k: int(v) / 1e5 for k, v in token_re.findall(coord_part)}
            nx = vals.get("X", cur_x)
            ny = vals.get("Y", cur_y)
            ci = vals.get("I", 0.0)
            cj = vals.get("J", 0.0)

            if in_region:
                if d_op == 2:
                    if len(region_pts) >= 3:
                        draw.polygon(region_pts, fill=255)
                    region_pts = [mm_to_px(nx, ny, ppm, img_h)]
                elif d_op == 1:
                    if interp in ("G02", "G03") and (ci != 0.0 or cj != 0.0):
                        cx_arc, cy_arc = cur_x + ci, cur_y + cj
                        rad = math.hypot(cur_x - cx_arc, cur_y - cy_arc)
                        a0 = math.atan2(cur_y - cy_arc, cur_x - cx_arc)
                        a1 = math.atan2(ny - cy_arc, nx - cx_arc)
                        da = a1 - a0
                        if interp == "G03":
                            if da <= 0:
                                da += 2 * math.pi
                        else:
                            if da >= 0:
                                da -= 2 * math.pi
                        steps = max(8, int(abs(da) * rad * ppm / 2.0))
                        for s in range(1, steps + 1):
                            a = a0 + da * (s / steps)
                            region_pts.append(mm_to_px(cx_arc + rad * math.cos(a), cy_arc + rad * math.sin(a), ppm, img_h))
                    else:
                        region_pts.append(mm_to_px(nx, ny, ppm, img_h))
            else:
                if d_op == 3 and cur_ap is not None:
                    draw_flash(draw, cur_ap, nx, ny, ppm, img_h, val=255)
                elif d_op == 1 and cur_ap is not None:
                    w_px = cur_ap["params"][0] * ppm
                    if interp in ("G02", "G03") and (ci != 0.0 or cj != 0.0):
                        cx_arc, cy_arc = cur_x + ci, cur_y + cj
                        rad = math.hypot(cur_x - cx_arc, cur_y - cy_arc)
                        a0 = math.atan2(cur_y - cy_arc, cur_x - cx_arc)
                        a1 = math.atan2(ny - cy_arc, nx - cx_arc)
                        da = a1 - a0
                        if interp == "G03":
                            if da <= 0:
                                da += 2 * math.pi
                        else:
                            if da >= 0:
                                da -= 2 * math.pi
                        steps = max(12, int(abs(da) * rad * ppm / 1.5))
                        px0, py0 = mm_to_px(cur_x, cur_y, ppm, img_h)
                        for s in range(1, steps + 1):
                            a = a0 + da * (s / steps)
                            px1, py1 = mm_to_px(cx_arc + rad * math.cos(a), cy_arc + rad * math.sin(a), ppm, img_h)
                            draw_thick_segment(draw, px0, py0, px1, py1, w_px)
                            px0, py0 = px1, py1
                    else:
                        px0, py0 = mm_to_px(cur_x, cur_y, ppm, img_h)
                        px1, py1 = mm_to_px(nx, ny, ppm, img_h)
                        draw_thick_segment(draw, px0, py0, px1, py1, w_px)

            cur_x, cur_y = nx, ny

    return np.array(img, dtype=np.uint8) > 127


def rasterize_gko_board_mask(text: str, ppm: float, img_w: int, img_h: int) -> tuple[np.ndarray, np.ndarray]:
    """Parse closed loops in GKO: largest area = board outer contour, rest = milled cutouts."""
    loops: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    token_re = re.compile(r"([XY])(-?\d+)")
    cx, cy = 0.0, 0.0

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("G04") or line.startswith("%"):
            continue
        for cmd in line.split("*"):
            cmd = cmd.strip()
            d_match = re.search(r"D0([12])$", cmd)
            if not d_match:
                continue
            d_op = int(d_match.group(1))
            vals = {k: int(v) / 1e5 for k, v in token_re.findall(cmd[: d_match.start()])}
            nx = vals.get("X", cx)
            ny = vals.get("Y", cy)
            if d_op == 2:
                if len(cur) >= 3:
                    loops.append(cur)
                cur = [(nx, ny)]
            else:
                cur.append((nx, ny))
            cx, cy = nx, ny
    if len(cur) >= 3:
        loops.append(cur)

    def poly_area(pts: list[tuple[float, float]]) -> float:
        a = 0.0
        n = len(pts)
        for i in range(n):
            x0, y0 = pts[i]
            x1, y1 = pts[(i + 1) % n]
            a += x0 * y1 - x1 * y0
        return abs(a) * 0.5

    loops.sort(key=poly_area, reverse=True)
    board_img = Image.new("L", (img_w, img_h), 0)
    bdraw = ImageDraw.Draw(board_img)
    edge_img = Image.new("L", (img_w, img_h), 0)
    edraw = ImageDraw.Draw(edge_img)

    # Largest loop = outer board silhouette
    outer_px = [mm_to_px(x, y, ppm, img_h) for x, y in loops[0]]
    bdraw.polygon(outer_px, fill=255)
    for i in range(len(outer_px)):
        p0, p1 = outer_px[i], outer_px[(i + 1) % len(outer_px)]
        draw_thick_segment(edraw, p0[0], p0[1], p1[0], p1[1], max(1.5, 0.22 * ppm))

    # All smaller closed loops = milled interior cutouts (36 LED windows + hotswap peanuts)
    for loop in loops[1:]:
        lpx = [mm_to_px(x, y, ppm, img_h) for x, y in loop]
        bdraw.polygon(lpx, fill=0)
        for i in range(len(lpx)):
            p0, p1 = lpx[i], lpx[(i + 1) % len(lpx)]
            draw_thick_segment(edraw, p0[0], p0[1], p1[0], p1[1], max(1.2, 0.16 * ppm))

    return np.array(board_img, dtype=np.uint8) > 127, np.array(edge_img, dtype=np.uint8) > 127


def rasterize_excellon(
    text: str, ppm: float, img_w: int, img_h: int
) -> tuple[np.ndarray, np.ndarray]:
    """Parse Excellon drill file (round drills + G85 oval slots), returning (hole_mask, rim_mask)."""
    tools: dict[str, float] = {}
    for m in re.finditer(r"(T\d+)C([\d.]+)", text):
        tools[m.group(1)] = float(m.group(2))

    hole_img = Image.new("L", (img_w, img_h), 0)
    hdraw = ImageDraw.Draw(hole_img)
    rim_img = Image.new("L", (img_w, img_h), 0)
    rdraw = ImageDraw.Draw(rim_img)

    cur_d = 0.3
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith(";"):
            continue
        tm = re.fullmatch(r"(T\d+)", ln)
        if tm and tm.group(1) in tools:
            cur_d = tools[tm.group(1)]
            continue
        if "G85" in ln:
            parts = ln.split("G85")
            m0 = re.search(r"X(-?[\d.]+)Y(-?[\d.]+)", parts[0])
            m1 = re.search(r"X(-?[\d.]+)Y(-?[\d.]+)", parts[1])
            if m0 and m1:
                x0, y0 = mm_to_px(float(m0.group(1)), float(m0.group(2)), ppm, img_h)
                x1, y1 = mm_to_px(float(m1.group(1)), float(m1.group(2)), ppm, img_h)
                draw_thick_segment(hdraw, x0, y0, x1, y1, cur_d * ppm)
                draw_thick_segment(rdraw, x0, y0, x1, y1, (cur_d + 0.16) * ppm)
        else:
            m = re.fullmatch(r"X(-?[\d.]+)Y(-?[\d.]+)", ln)
            if m:
                px, py = mm_to_px(float(m.group(1)), float(m.group(2)), ppm, img_h)
                r = (cur_d * ppm) / 2.0
                rr = ((cur_d + 0.16) * ppm) / 2.0
                hdraw.ellipse([px - r, py - r, px + r, py + r], fill=255)
                rdraw.ellipse([px - rr, py - rr, px + rr, py + rr], fill=255)

    hole = np.array(hole_img, dtype=np.uint8) > 127
    rim = (np.array(rim_img, dtype=np.uint8) > 127) & (~hole)
    return hole, rim


def composite_realistic_pcb(
    board: np.ndarray,
    edge: np.ndarray,
    copper: np.ndarray,
    mask_open: np.ndarray,
    silk: np.ndarray,
    pth_hole: np.ndarray,
    pth_rim: np.ndarray,
    npth_hole: np.ndarray,
    via_hole: np.ndarray,
    flip_x: bool = False,
) -> Image.Image:
    """Composite realistic JPX Matte-Black soldermask + HASL silver + white silkscreen."""
    h, w = board.shape
    rgba = np.zeros((h, w, 4), dtype=np.uint8)

    # Subtle directional bump lighting on copper traces under matte-black soldermask
    cop_f = copper.astype(np.float32)
    gx = np.zeros_like(cop_f)
    gy = np.zeros_like(cop_f)
    gx[:, 1:-1] = cop_f[:, 2:] - cop_f[:, :-2]
    gy[1:-1, :] = cop_f[2:, :] - cop_f[:-2, :]
    # Light from top-left (-1, -1)
    bump = (-gx - gy) * 0.5  # positive on top-left edge, negative on bottom-right edge

    # 1. Bare FR-4 covered by matte-black soldermask (#12151b)
    r = np.full((h, w), 18.0, dtype=np.float32)
    g = np.full((h, w), 21.0, dtype=np.float32)
    b = np.full((h, w), 27.0, dtype=np.float32)

    # Subtle woven fiberglass sheen
    yy, xx = np.indices((h, w))
    weave = ((xx // 3 + yy // 3) & 1).astype(np.float32) * 1.8 - 0.9
    r += weave
    g += weave
    b += weave

    # 2. Copper traces & ground pours under matte-black soldermask (satin dark charcoal relief)
    under_mask_cu = copper & (~mask_open)
    r[under_mask_cu] = 33.0 + bump[under_mask_cu] * 14.0
    g[under_mask_cu] = 39.0 + bump[under_mask_cu] * 15.0
    b[under_mask_cu] = 49.0 + bump[under_mask_cu] * 17.0

    # 3. Exposed FR-4 in soldermask clearance ring around pads (no copper, open mask)
    bare_fr4 = (~copper) & mask_open
    r[bare_fr4] = 36.0
    g[bare_fr4] = 40.0
    b[bare_fr4] = 35.0

    # 4. Exposed HASL Tin-Silver pads (JPX 有铅喷锡 realistic metallic look!)
    exposed_pad = copper & mask_open
    # Brushed subtle vertical/diagonal metallic sheen
    sheen = np.sin((xx * 0.04 + yy * 0.02)) * 6.0
    pad_bump = bump * 24.0
    r[exposed_pad] = 204.0 + sheen[exposed_pad] + pad_bump[exposed_pad]
    g[exposed_pad] = 212.0 + sheen[exposed_pad] + pad_bump[exposed_pad]
    b[exposed_pad] = 223.0 + sheen[exposed_pad] + pad_bump[exposed_pad]

    # 5. Via drills (0.30mm tented dimple under black mask — subtle realistic dark dot)
    tented_via = via_hole & (~mask_open)
    r[tented_via] = 10.0
    g[tented_via] = 12.0
    b[tented_via] = 16.0

    # 6. White Silkscreen (clipped cleanly outside soldermask openings just like real fab)
    real_silk = silk & (~mask_open) & board & (~pth_hole) & (~npth_hole)
    r[real_silk] = 238.0
    g[real_silk] = 242.0
    b[real_silk] = 247.0

    # 7. Crisp beveled FR-4 perimeter & cutout rim + silver plated hole inner wall
    rim_edge = edge & board & (~exposed_pad)
    r[rim_edge] = np.maximum(r[rim_edge], 56.0)
    g[rim_edge] = np.maximum(g[rim_edge], 64.0)
    b[rim_edge] = np.maximum(b[rim_edge], 77.0)

    pth_inner = pth_rim & board & (~pth_hole) & (~npth_hole)
    r[pth_inner] = 178.0
    g[pth_inner] = 188.0
    b[pth_inner] = 202.0

    # Final alpha: board minus all through-drills (PTH, NPTH, untented via)
    solid = board & (~pth_hole) & (~npth_hole) & (~(via_hole & mask_open))
    alpha = np.where(solid, 255, 0).astype(np.uint8)

    rgba[:, :, 0] = np.clip(r, 0, 255).astype(np.uint8)
    rgba[:, :, 1] = np.clip(g, 0, 255).astype(np.uint8)
    rgba[:, :, 2] = np.clip(b, 0, 255).astype(np.uint8)
    rgba[:, :, 3] = alpha

    if flip_x:
        rgba = rgba[:, ::-1, :]

    return Image.fromarray(rgba, mode="RGBA")


def render_both_faces(render_ppm: float = 20.0, out_ppm: float = 14.0, prefix: str = "pcb_v5") -> tuple[Path, Path, Path, Path]:
    img_w = int(round(BOARD_W_MM * render_ppm))
    img_h = int(round(BOARD_H_MM * render_ppm))
    out_w = int(round(BOARD_W_MM * out_ppm))
    out_h = int(round(BOARD_H_MM * out_ppm))

    print(f"Rasterizing {prefix} Gerbers at {render_ppm} px/mm ({img_w}x{img_h}) -> {out_ppm} px/mm ({out_w}x{out_h})...")
    with zipfile.ZipFile(GERBER_ZIP) as z:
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

    board, edge = rasterize_gko_board_mask(gko_txt, render_ppm, img_w, img_h)
    pth_hole, pth_rim = rasterize_excellon(pth_txt, render_ppm, img_w, img_h)
    npth_hole, _ = rasterize_excellon(npth_txt, render_ppm, img_w, img_h)
    via_hole, _ = rasterize_excellon(via_txt, render_ppm, img_w, img_h)
    # Remove via drills from pth_hole so tented vias stay matte-black instead of punched out
    # Note: Drill_PTH_Through.DRL contains T01 (0.30mm vias) as well! Keep only >=0.5mm in pth_hole
    pth_nontented_txt = "\n".join(
        ln for ln in pth_txt.splitlines()
        if not ln.startswith("T01C0.30")
    )
    # Better: explicitly exclude via_hole from pth_hole!
    pth_component_hole = pth_hole & (~via_hole)
    pth_component_rim = pth_rim & (~via_hole)

    print("  Rendering F.Cu (Top: R-TOP / Left soldering back)...")
    gtl = rasterize_gerber(gtl_txt, render_ppm, img_w, img_h)
    gts = rasterize_gerber(gts_txt, render_ppm, img_w, img_h)
    gto = rasterize_gerber(gto_txt, render_ppm, img_w, img_h)
    top_hi = composite_realistic_pcb(
        board, edge, gtl, gts, gto, pth_component_hole, pth_component_rim, npth_hole, via_hole, flip_x=False
    )
    top_out = top_hi.resize((out_w, out_h), Image.Resampling.LANCZOS)

    print("  Rendering B.Cu (Bottom, horizontally mirrored: L-TOP / Right soldering back)...")
    gbl = rasterize_gerber(gbl_txt, render_ppm, img_w, img_h)
    gbs = rasterize_gerber(gbs_txt, render_ppm, img_w, img_h)
    gbo = rasterize_gerber(gbo_txt, render_ppm, img_w, img_h)
    bot_hi = composite_realistic_pcb(
        board, edge, gbl, gbs, gbo, pth_component_hole, pth_component_rim, npth_hole, via_hole, flip_x=True
    )
    bot_out = bot_hi.resize((out_w, out_h), Image.Resampling.LANCZOS)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    top_png = OUT_DIR / f"{prefix}_top_FCu.png"
    bot_png = OUT_DIR / f"{prefix}_bot_BCu.png"
    top_webp = OUT_DIR / f"{prefix}_top_FCu.webp"
    bot_webp = OUT_DIR / f"{prefix}_bot_BCu.webp"

    top_out.save(top_png, optimize=True)
    bot_out.save(bot_png, optimize=True)
    top_out.save(top_webp, format="WEBP", quality=92, method=5)
    bot_out.save(bot_webp, format="WEBP", quality=92, method=5)

    for p in (top_png, bot_png, top_webp, bot_webp):
        print(f"  Saved {p.name}: {p.stat().st_size:,} bytes")
    return top_png, bot_png, top_webp, bot_webp


if __name__ == "__main__":
    render_both_faces()
