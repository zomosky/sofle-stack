"""Multi-color flush inlay graphics & Bambu Studio multi-part .3mf exporter for the
Sofle Pebble Zippo Carrying Case (v3.4).

Design theme (requested by user):
  1. FRONT (+Z broad crown, screw-free):
     1:1 top-view simplified line art of the assembled Sofle keyboard WITH keycaps,
     coaxial EC11 rotary encoder knob, OLED/nice!view display, homing bars & bulkhead arrow.
  2. BACK (-Z broad crown):
     1:1 simplified X-ray PCB schematic (board outline, 29 MX hotswap switch footprints,
     45° matrix bus traces, 24-pin Pro Micro/nice!nano MCU footprint, EC11 5-pin footprint,
     TRRS/OLED headers & mounting-hole crosshairs), strictly avoiding all 6 M3x16 screw holes.
  3. BOTTOM CABLE DRAWER (+X flat bottom faceplate):
     Minimalist dual-head USB-C charging cable loop diagram + pull chevron.

All strokes are >= 0.90 mm wide (2+ wall loops on a 0.4 mm nozzle) and 0.48 mm deep
(2-3 layers on Z_print = 0.00 mm flat build plate -> near-zero filament purge waste!).
"""

from __future__ import annotations

import math
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from build123d import (
    BuildLine,
    BuildPart,
    BuildSketch,
    Circle,
    Compound,
    Face,
    Kind,
    Location,
    Locations,
    Mode,
    Part,
    Plane,
    Polyline,
    Rectangle,
    RectangleRounded,
    RegularPolygon,
    SlotOverall,
    Vector,
    extrude,
    make_face,
    offset,
)

from src.config import CaseConfig
from src.outline import build_outer_shell_face
from src.zippo_case import inset_spline_face
from src.zippo_config import ZippoCaseConfig


def _plane_xy(z: float) -> Plane:
    return Plane(origin=(0.0, 0.0, z), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, 0.0, 1.0))


def _plane_yz(x: float) -> Plane:
    return Plane(origin=(x, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))


def _as_face(shape) -> Face:
    if isinstance(shape, Face):
        return shape
    fs = shape.faces()
    if len(fs) == 1:
        return fs[0]
    return max(fs, key=lambda f: f.area)


def _trace_slot_2d(p0: tuple[float, float], p1: tuple[float, float], width: float):
    """Build a rounded-end PCB trace segment between two XY points."""
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    dist = math.hypot(dx, dy)
    if dist < 1e-3:
        with BuildSketch() as sk:
            with Locations(p0):
                Circle(width * 0.5)
        return sk.sketch
    ang = math.degrees(math.atan2(dy, dx))
    cx, cy = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])
    with BuildSketch() as sk:
        with Locations(Location((cx, cy, 0.0), (0.0, 0.0, ang))):
            SlotOverall(dist + width, width)
    return sk.sketch


def _ring_2d(cx: float, cy: float, r_out: float, r_in: float):
    with BuildSketch() as sk:
        with Locations((cx, cy)):
            Circle(r_out)
            if r_in > 0.05:
                Circle(r_in, mode=Mode.SUBTRACT)
    return sk.sketch


def _frame_rr_2d(cx: float, cy: float, w: float, h: float, r: float, stroke: float, rot_deg: float = 0.0):
    ri = max(0.25, r - stroke)
    with BuildSketch() as sk:
        with Locations(Location((cx, cy, 0.0), (0.0, 0.0, rot_deg))):
            RectangleRounded(w, h, r)
            RectangleRounded(max(0.5, w - 2.0 * stroke), max(0.5, h - 2.0 * stroke), ri, mode=Mode.SUBTRACT)
    return sk.sketch


def _fuse_2d_list(items: list) -> Compound:
    """Fuse a list of 2D faces/sketches in a single OpenCascade call (10x faster than loop)."""
    fs = []
    for it in items:
        if isinstance(it, Face):
            fs.append(it)
        else:
            fs.extend(it.faces())
    if not fs:
        return Compound()
    if len(fs) == 1:
        return Compound(children=fs)
    merged = fs[0].fuse(*fs[1:])
    return Compound(children=merged.faces())


def _clip_and_extrude_xy(
    sketch_2d,
    safe_mask_2d,
    z0: float,
    thickness: float,
    x_min: float,
    x_max: float,
    keepout_circles: list[tuple[float, float, float]] | None = None,
) -> Part | None:
    """Intersect a 2D inlay compound with the flat crown boundary + split X band + screw keep-outs,
    then extrude cleanly along +Z by `thickness`.
    """
    if sketch_2d is None or not sketch_2d.faces():
        return None
    with BuildSketch() as sk_x:
        with Locations((0.5 * (x_min + x_max), 55.0)):
            Rectangle(x_max - x_min, 220.0)
    mask_raw = safe_mask_2d.intersect(sk_x.sketch)
    mask_c = Compound(children=mask_raw.faces())
    if keepout_circles:
        with BuildSketch() as sk_ko:
            for kx, ky, kr in keepout_circles:
                with Locations((kx, ky)):
                    Circle(kr)
        mask_c = Compound(children=mask_c.cut(Compound(children=sk_ko.sketch.faces())).faces())
    clipped = sketch_2d.intersect(mask_c)
    fs = [f for f in clipped.faces() if f.area > 0.12]
    if not fs:
        return None
    solids = [extrude(f.moved(Location((0.0, 0.0, z0))), amount=thickness) for f in fs]
    if len(solids) == 1:
        return solids[0]
    return Compound(children=solids)


# -----------------------------------------------------------------------------
# 1. FRONT (+Z): 1:1 Assembled Keyboard (Keycaps + Encoder Knob + OLED) Line Art
# -----------------------------------------------------------------------------

def _build_front_keycap_sketches(geom: dict[str, Any], case_cfg: CaseConfig):
    """Build 2D sketches `(line_2d, accent_2d)` for the front +Z crown face."""
    # A. Outer Sofle keyboard silhouette outline (1.10 mm sleek contour)
    kb_outer = _as_face(build_outer_shell_face(geom, case_cfg))
    kb_inner = _as_face(offset(kb_outer, amount=-1.15, kind=Kind.ARC))
    line_faces = [kb_outer.cut(kb_inner)]

    # B. All 29 OEM keycaps at exact 1:1 CAD positions & thumb-cluster rotations!
    #    17.0 x 17.0 mm outer rounded square (1.05mm stroke) + 10.6 x 10.6 mm inner dish (0.90mm stroke)
    accent_faces = []
    # Find index home-row key (col ~76.5, row ~58.6 -> SW15) for tactile homing bar accent!
    sw_list = geom["switches"]
    for sw in sw_list:
        sx, sy = sw["cad_xy"]
        rot = float(sw["cad_rot_deg"])
        line_faces.append(_frame_rr_2d(sx, sy, 17.0, 17.0, 2.0, 1.05, rot))
        line_faces.append(_frame_rr_2d(sx, sy, 10.6, 10.6, 1.5, 0.90, rot))
        # Tactile homing bar on right-hand index home-row key J (SW14 at X=57.4, Y=61.15)
        if 54.0 < sx < 61.0 and 58.0 < sy < 65.0:
            with BuildSketch() as sk_hb:
                with Locations(Location((sx, sy - 2.6, 0.0), (0.0, 0.0, rot))):
                    RectangleRounded(4.6, 1.15, 0.45)
            accent_faces.append(sk_hb.sketch)

    # C. OLED / nice!view screen window over U1 controller (100% on lid!)
    ucx, ucy = 18.35, 90.95
    line_faces.append(_frame_rr_2d(ucx, ucy, 16.6, 31.6, 1.8, 1.05))
    line_faces.append(_frame_rr_2d(ucx, ucy, 11.4, 22.4, 1.0, 0.90))
    # Minimalist OLED telemetry bars inside screen
    with BuildSketch() as sk_ui:
        for dy, bw in ((+5.5, 7.2), (+1.8, 5.4), (-1.9, 6.6)):
            with Locations((ucx - (7.2 - bw) * 0.5, ucy + dy)):
                RectangleRounded(bw, 1.05, 0.4)
    line_faces.append(sk_ui.sketch)
    # Orange status dot in bottom of OLED screen
    with BuildSketch() as sk_od:
        with Locations((ucx, ucy - 6.6)):
            RectangleRounded(6.6, 1.25, 0.45)
    accent_faces.append(sk_od.sketch)

    # D. Coaxial EC11 Rotary Encoder Knob in Accent Color (matches orange latch!)
    ex, ey = geom["encoders"][0]["cad_xy"]
    accent_faces.append(_ring_2d(ex, ey, 9.8, 8.3))   # Φ19.6mm outer knob ring (1.5mm stroke!)
    accent_faces.append(_ring_2d(ex, ey, 5.6, 4.5))   # Φ11.2mm inner stepped ring
    with BuildSketch() as sk_edot:
        with Locations((ex, ey)):
            Circle(1.85)
        for ang_deg in (0.0, 90.0, 180.0, 270.0):
            rad = math.radians(ang_deg)
            p0 = (ex + 6.4 * math.cos(rad), ey + 6.4 * math.sin(rad))
            p1 = (ex + 7.6 * math.cos(rad), ey + 7.6 * math.sin(rad))
            cx, cy = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])
            with Locations(Location((cx, cy, 0.0), (0.0, 0.0, ang_deg))):
                RectangleRounded(1.5, 1.0, 0.35)
    accent_faces.append(sk_edot.sketch)

    # E. Bottom pinky bulkhead graphic line (X = 156.0) + cable drawer direction chevron!
    line_faces.append(_trace_slot_2d((156.5, 22.0), (156.5, 107.0), 1.15))
    # Minimalist downward chevron pointing to bottom cable drawer (+X)
    accent_faces.append(_trace_slot_2d((162.5, 57.5), (168.0, 64.5), 1.35))
    accent_faces.append(_trace_slot_2d((168.0, 64.5), (162.5, 71.5), 1.35))
    # Subtle lid flip-open accent chevron near +Y latch side on lid
    accent_faces.append(_trace_slot_2d((29.5, 111.0), (24.5, 115.5), 1.25))
    accent_faces.append(_trace_slot_2d((24.5, 115.5), (29.5, 120.0), 1.25))

    line_u = _fuse_2d_list(line_faces)
    acc_u = _fuse_2d_list(accent_faces)
    # Guarantee strictly disjoint colors (0.00 mm overlap!)
    line_u = Compound(children=line_u.cut(acc_u).faces())
    return line_u, acc_u


# -----------------------------------------------------------------------------
# 2. BACK (-Z): 1:1 Simplified X-Ray PCB Schematic (Copper Traces + Silkscreen)
# -----------------------------------------------------------------------------

def _build_back_pcb_sketches(geom: dict[str, Any], case_cfg: CaseConfig):
    """Build 2D sketches `(copper_2d, silk_2d)` for the back -Z crown face."""
    # A. 1:1 PCB Board Perimeter Frame (inset -2.2mm from outer shell -> aligns to real PCB edge!)
    kb_outer = _as_face(build_outer_shell_face(geom, case_cfg))
    pcb_out = _as_face(offset(kb_outer, amount=-2.20, kind=Kind.ARC))
    pcb_in = _as_face(offset(kb_outer, amount=-3.30, kind=Kind.ARC))
    silk_parts = [pcb_out.cut(pcb_in)]

    copper_parts = []

    # B. All 29 Simplified MX Switch PCB Footprints (center stem ring + hotswap pads + SMD diode)
    sw_pts: list[tuple[float, float, float]] = []
    for sw in geom["switches"]:
        sx, sy = sw["cad_xy"]
        rot = float(sw["cad_rot_deg"])
        sw_pts.append((sx, sy, rot))
        # Center MX stem mount ring (Φ4.8 OD / Φ2.6 ID -> 1.1mm ring)
        copper_parts.append(_ring_2d(sx, sy, 2.40, 1.30))
        # Stabilizer side guide holes + dual Kailh hotswap solder pads + diode bar (rotated w/ switch)
        rad = math.radians(rot)
        ca, sa = math.cos(rad), math.sin(rad)

        def _rot_pt(lx: float, ly: float) -> tuple[float, float]:
            return (sx + lx * ca - ly * sa, sy + lx * sa + ly * ca)

        with BuildSketch() as sk_sw:
            # Left/right switch alignment pins
            for lx in (-5.08, +5.08):
                with Locations(_rot_pt(lx, 0.0)):
                    Circle(0.95)
            # Dual Kailh hotswap solder pads
            for lx, ly in ((-3.8, -3.2), (+2.6, -5.2)):
                with Locations(Location((*_rot_pt(lx, ly), 0.0), (0.0, 0.0, rot))):
                    RectangleRounded(3.0, 2.0, 0.45)
            # Matrix diode pill cleanly above switch
            with Locations(Location((*_rot_pt(0.0, +5.4), 0.0), (0.0, 0.0, rot))):
                RectangleRounded(3.6, 1.25, 0.35)
        copper_parts.append(sk_sw.sketch)

    # C. Crisp 45° Simplified PCB Matrix Bus Traces (1.05 mm wide — ultra sharp on 0.4 mm nozzle!)
    # Group main matrix columns by X (columns at X ≈ 38.4, 57.4, 76.5, 95.5, 114.6, 133.7)
    cols: dict[int, list[tuple[float, float]]] = {}
    thumbs: list[tuple[float, float]] = []
    for sx, sy, _ in sw_pts:
        if sy < 30.0:
            thumbs.append((sx, sy))
        else:
            cid = round((sx - 38.4) / 19.05)
            cols.setdefault(cid, []).append((sx, sy))

    # Vertical column bus lines + clean 45° trunk routing toward MCU (X ≈ 26, Y ≈ 80..104)
    col_sorted = sorted(cols.items())
    for idx, (cid, pts) in enumerate(col_sorted):
        pts.sort(key=lambda p: p[1])
        # Offset column trace neatly between switch centers (+6.8 mm in X or -7.2 mm)
        x_bus = pts[0][0] - 7.6
        copper_parts.append(_trace_slot_2d((x_bus, pts[0][1]), (x_bus, pts[-1][1]), 1.00))
        # Short tap from each switch pad to column bus
        for px, py in pts:
            copper_parts.append(_trace_slot_2d((x_bus, py), (px - 5.2, py), 0.95))
        # Upper trunk routing horizontally toward MCU on lid (staggered Y bands near top edge!)
        y_top = pts[-1][1] + 7.2
        y_trunk = 104.5 - idx * 2.6
        if idx < 4:
            copper_parts.append(_trace_slot_2d((x_bus, pts[-1][1]), (x_bus, y_top), 1.00))
            copper_parts.append(_trace_slot_2d((x_bus, y_top), (27.5, y_trunk), 1.00))

    # Horizontal row bus lines tying columns together cleanly across the matrix!
    for r_idx in range(4):
        row_pts = []
        for _, pts in col_sorted:
            if r_idx < len(pts):
                row_pts.append(pts[r_idx])
        row_pts.sort(key=lambda p: p[0])
        for a, b in zip(row_pts, row_pts[1:]):
            # Route cleanly along y_mid - 7.8 mm with 45° dogleg if staggered!
            ya = a[1] - 7.6
            yb = b[1] - 7.6
            xm = 0.5 * (a[0] + b[0])
            if abs(ya - yb) < 0.6:
                copper_parts.append(_trace_slot_2d((a[0], ya), (b[0], yb), 0.95))
            else:
                dx_jog = abs(yb - ya)
                copper_parts.append(_trace_slot_2d((a[0], ya), (xm - 0.5 * dx_jog, ya), 0.95))
                copper_parts.append(_trace_slot_2d((xm - 0.5 * dx_jog, ya), (xm + 0.5 * dx_jog, yb), 0.95))
                copper_parts.append(_trace_slot_2d((xm + 0.5 * dx_jog, yb), (b[0], yb), 0.95))

    # Thumb-cluster fan bus trace linking all 5 thumb switches!
    thumbs.sort(key=lambda p: p[0])
    for a, b in zip(thumbs, thumbs[1:]):
        copper_parts.append(_trace_slot_2d((a[0], a[1] - 7.2), (b[0], b[1] - 7.2), 1.00))

    # D. Pro Micro / nice!nano 24-Pin MCU Footprint on Lid (U1: cx=18.35, cy=90.95)
    ucx, ucy = 18.35, 90.95
    with BuildSketch() as sk_mcu:
        for row_i in range(12):
            py = 77.0 + row_i * 2.54
            for px in (10.75, 25.95):
                with Locations((px, py)):
                    Circle(0.90)  # Φ1.80 mm crisp gold header pads!
    copper_parts.append(sk_mcu.sketch)
    # MCU center silicon package outline & USB-C port silkscreen on lid!
    silk_parts.append(_frame_rr_2d(ucx, ucy, 18.4, 31.8, 1.2, 1.00))
    copper_parts.append(_frame_rr_2d(ucx, ucy - 1.0, 8.2, 11.4, 0.8, 1.00))
    silk_parts.append(_frame_rr_2d(ucx, 105.0, 8.8, 5.2, 0.8, 0.95))  # USB-C port outline

    # E. EC11 Encoder 5-Pin PCB Footprint at (17.90, 42.25)
    ex, ey = geom["encoders"][0]["cad_xy"]
    silk_parts.append(_frame_rr_2d(ex, ey, 13.6, 13.6, 1.5, 1.00))
    with BuildSketch() as sk_enc:
        for dy in (-2.54, 0.0, +2.54):
            with Locations((ex - 5.2, ey + dy)):
                Circle(1.00)
        for dy in (-2.50, +2.50):
            with Locations((ex + 5.2, ey + dy)):
                Circle(1.00)
        for dy in (-6.2, +6.2):
            with Locations((ex, ey + dy)):
                RectangleRounded(2.8, 1.4, 0.4)
    copper_parts.append(sk_enc.sketch)

    # F. TRRS Jack (J2) & OLED 4-Pin Header (J3) Footprints
    j2x, j2y = 12.55, 60.22
    silk_parts.append(_frame_rr_2d(j2x, j2y, 12.4, 6.8, 0.8, 0.95))
    with BuildSketch() as sk_io:
        for dx in (-3.6, -1.2, +1.2, +3.6):
            with Locations((j2x + dx, j2y)):
                Circle(0.85)
        for dx in (-3.81, -1.27, +1.27, +3.81):
            with Locations((18.41 + dx, 72.15)):
                Circle(0.85)
    copper_parts.append(sk_io.sketch)

    # G. PCB Mounting Hole Silkscreen Crosshair Rings (TH1..TH7)
    for mh in geom["mounting_holes"]:
        mx, my = mh["cad_xy"]
        silk_parts.append(_ring_2d(mx, my, 2.7, 1.65))

    # H. Bottom Bulkhead Dashed Technical Line (X = 156.5) + PCB Cable Bay Indicator
    for y_seg in (26.0, 42.0, 58.0, 74.0, 90.0):
        silk_parts.append(_trace_slot_2d((156.5, y_seg), (156.5, y_seg + 9.5), 1.05))

    copper_u = _fuse_2d_list(copper_parts)
    silk_u = _fuse_2d_list(silk_parts)
    silk_u = Compound(children=silk_u.cut(copper_u).faces())
    return copper_u, silk_u


# -----------------------------------------------------------------------------
# 3. BOTTOM CABLE DRAWER (+X Faceplate): Dual-Head USB-C Charging Cable Icon
# -----------------------------------------------------------------------------

def build_drawer_cable_icon_inlays(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig
) -> tuple[Part, Part, Part]:
    """Build flush multi-color dual-head USB-C charging cable graphic on the flat +X bottom
    faceplate of `zippo_cable_drawer` (`X = x_outer_max`, `Y = 28.85..100.15`, `Z = Z_mid±20`).

    Returns `(cut_tool, line_inlay, accent_inlay)`:
      - `cut_tool`: extends +0.25 mm past `x_outer_max` for clean boolean pocket subtraction;
      - `line_inlay`: flush cable cord + dual USB-C plug housings (Color 1);
      - `accent_inlay`: flush USB-C metallic tips + charge bolt + pull chevron (Color 2).
    """
    zm = zcfg.z_mid(case_cfg)
    yc = zcfg.drawer_magnet_y  # 64.50
    x_face = zcfg.x_outer_max  # 189.90
    d = zcfg.inlay_depth       # 0.48 mm

    # Build 2D graphic in YZ plane (sketch X -> CAD Y, sketch Y -> CAD Z)
    line_parts = []
    accent_parts = []

    # 1. Coiled charging cable racetrack loop in center (32 x 16 mm, 1.50 mm crisp stroke!)
    line_parts.append(_frame_rr_2d(yc, zm + 1.0, 32.0, 15.0, 7.4, 1.50))
    # Horizontal lead-out cords connecting loop cleanly to LEFT & RIGHT USB-C plugs!
    line_parts.append(_trace_slot_2d((yc - 15.2, zm + 1.0), (yc - 20.0, zm + 1.0), 1.55))
    line_parts.append(_trace_slot_2d((yc + 15.2, zm + 1.0), (yc + 20.0, zm + 1.0), 1.55))

    # 2. Symmetrical Dual USB-C Connector Plugs (Left & Right ends!)
    for sign_y in (-1.0, +1.0):
        # Strain-relief boot
        with BuildSketch() as sk_boot:
            with Locations((yc + sign_y * 20.8, zm + 1.0)):
                RectangleRounded(3.0, 3.6, 0.7)
        line_parts.append(sk_boot.sketch)
        # Main USB-C plug housing (rounded rectangle outline + solid grip!)
        line_parts.append(_frame_rr_2d(yc + sign_y * 25.4, zm + 1.0, 7.6, 5.6, 1.3, 1.35))
        # Accent metallic USB-C tip extending outward!
        with BuildSketch() as sk_tip:
            with Locations((yc + sign_y * 30.8, zm + 1.0)):
                RectangleRounded(4.2, 3.2, 0.9)
        accent_parts.append(sk_tip.sketch)

    # 3. Minimalist Lightning Charge Bolt inside center of loop (Accent Color!)
    pts_bolt = [
        (yc + 1.4, zm + 6.0),
        (yc - 3.6, zm + 0.6),
        (yc - 0.3, zm + 0.6),
        (yc - 1.6, zm - 4.0),
        (yc + 3.6, zm + 1.4),
        (yc + 0.3, zm + 1.4),
    ]
    with BuildSketch() as sk_bolt:
        with BuildLine():
            Polyline(*pts_bolt, close=True)
        make_face()
    accent_parts.append(sk_bolt.sketch)

    # 4. Crisp pull-direction chevron near the -Z thumb-scoop side (Z ≈ Z_mid - 13.5)
    accent_parts.append(_trace_slot_2d((yc - 5.2, zm - 12.2), (yc, zm - 15.4), 1.45))
    accent_parts.append(_trace_slot_2d((yc, zm - 15.4), (yc + 5.2, zm - 12.2), 1.45))

    line_u = _fuse_2d_list(line_parts)
    acc_u = _fuse_2d_list(accent_parts)
    line_u = Compound(children=line_u.cut(acc_u).faces())

    def _ext_yz(shape_2d, x0: float, thick: float) -> Part:
        sols = []
        loc_yz = Location(_plane_yz(x0))
        for f in shape_2d.faces():
            if f.area < 0.12:
                continue
            sols.append(extrude(f.moved(loc_yz), amount=thick))
        return sols[0] if len(sols) == 1 else Compound(children=sols)

    line_inlay = _ext_yz(line_u, x_face - d, d)
    acc_inlay = _ext_yz(acc_u, x_face - d, d)
    cut_all = _ext_yz(_fuse_2d_list([line_u, acc_u]), x_face - d, d + 0.25)
    return cut_all, line_inlay, acc_inlay


# -----------------------------------------------------------------------------
# 4. Unified Builder: Cut Pockets & Return All Flush Multi-Color Inlay Parts
# -----------------------------------------------------------------------------

def build_shell_graphics_inlays(
    geom: dict[str, Any],
    case_cfg: CaseConfig,
    zcfg: ZippoCaseConfig,
    outer_face: Face,
) -> dict[str, dict[str, Part | None]]:
    """Build flush 0.48 mm multi-color inlay bodies & boolean pocket-cut tools for:
      - `zippo_body_front` & `zippo_lid_front` (1:1 Assembled Keycap Top-View Line Art)
      - `zippo_body_back`  & `zippo_lid_back`  (1:1 Simplified X-Ray PCB Schematic)
      - `zippo_cable_drawer`                   (Dual-Head USB-C Charging Cable Icon)

    Returns mapping `{part_name: {"cut": Part, "c1": Part, "c2": Part}}`.
    """
    zm = zcfg.z_mid(case_cfg)
    ohz = zcfg.outer_half_z(case_cfg)
    d = zcfg.inlay_depth
    z_front_crown = zm + ohz
    z_back_crown = zm - ohz

    # Strictly inside the flat crown plateau (1.0 mm clear of <=33° dome roll-over -> 0% overhang!)
    crown_safe_2d = inset_spline_face(outer_face, zcfg.dome_inset_xy + 1.00, n_samples=zcfg.dome_samples)

    # Front (+Z): 1:1 assembled keycaps + OLED + orange encoder knob
    f_line_2d, f_acc_2d = _build_front_keycap_sketches(geom, case_cfg)
    f_both_2d = _fuse_2d_list([f_line_2d, f_acc_2d])

    # Back (-Z): 1:1 simplified PCB X-ray (strictly avoiding all 6 recessed M3x16 screw holes!)
    b_cop_2d, b_silk_2d = _build_back_pcb_sketches(geom, case_cfg)
    b_both_2d = _fuse_2d_list([b_cop_2d, b_silk_2d])
    back_keepouts = [(bx, by, 5.20) for bx, by in (zcfg.body_tie_bolts_xy + zcfg.lid_tie_bolts_xy)]

    x_lid_max = zcfg.split_x - 0.65   # 35.35 mm (0.55 mm solid margin from lid seam!)
    x_body_min = zcfg.split_x + 0.65  # 36.65 mm (0.55 mm solid margin from body seam!)

    dr_cut, dr_line, dr_acc = build_drawer_cable_icon_inlays(case_cfg, zcfg)

    return {
        "zippo_body_front": {
            "cut": _clip_and_extrude_xy(f_both_2d, crown_safe_2d, z_front_crown - d, d + 0.25, x_body_min, 200.0),
            "c1": _clip_and_extrude_xy(f_line_2d, crown_safe_2d, z_front_crown - d, d, x_body_min, 200.0),
            "c2": _clip_and_extrude_xy(f_acc_2d, crown_safe_2d, z_front_crown - d, d, x_body_min, 200.0),
        },
        "zippo_lid_front": {
            "cut": _clip_and_extrude_xy(f_both_2d, crown_safe_2d, z_front_crown - d, d + 0.25, -40.0, x_lid_max),
            "c1": _clip_and_extrude_xy(f_line_2d, crown_safe_2d, z_front_crown - d, d, -40.0, x_lid_max),
            "c2": _clip_and_extrude_xy(f_acc_2d, crown_safe_2d, z_front_crown - d, d, -40.0, x_lid_max),
        },
        "zippo_body_back": {
            "cut": _clip_and_extrude_xy(b_both_2d, crown_safe_2d, z_back_crown - 0.25, d + 0.25, x_body_min, 200.0, back_keepouts),
            "c1": _clip_and_extrude_xy(b_cop_2d, crown_safe_2d, z_back_crown, d, x_body_min, 200.0, back_keepouts),
            "c2": _clip_and_extrude_xy(b_silk_2d, crown_safe_2d, z_back_crown, d, x_body_min, 200.0, back_keepouts),
        },
        "zippo_lid_back": {
            "cut": _clip_and_extrude_xy(b_both_2d, crown_safe_2d, z_back_crown - 0.25, d + 0.25, -40.0, x_lid_max, back_keepouts),
            "c1": _clip_and_extrude_xy(b_cop_2d, crown_safe_2d, z_back_crown, d, -40.0, x_lid_max, back_keepouts),
            "c2": _clip_and_extrude_xy(b_silk_2d, crown_safe_2d, z_back_crown, d, -40.0, x_lid_max, back_keepouts),
        },
        "zippo_cable_drawer": {
            "cut": dr_cut,
            "c1": dr_line,
            "c2": dr_acc,
        },
    }


# -----------------------------------------------------------------------------
# 5. Pure-Python Bambu Studio Multi-Part .3mf Exporter (Zero Extra Dependencies!)
# -----------------------------------------------------------------------------

def export_bambu_multipart_3mf(
    out_3mf: Path,
    assembly_name: str,
    parts: list[tuple[str, Path, str]],
) -> None:
    """Package aligned print-oriented STL meshes as a single Bambu Studio multi-part `.3mf`
    assembly with pre-assigned display colors (`parts = [(part_name, stl_path, "#RRGGBB"), ...]`).
    """
    out_3mf.parent.mkdir(parents=True, exist_ok=True)

    mat_xml = ['  <basematerials id="1">']
    obj_xml: list[str] = []
    comp_xml: list[str] = []

    next_id = 2
    for p_idx, (pname, stl_path, hex_col) in enumerate(parts):
        mesh = trimesh.load_mesh(str(stl_path))
        if isinstance(mesh, trimesh.Scene):
            mesh = trimesh.util.concatenate(list(mesh.geometry.values()))
        verts = np.asarray(mesh.vertices, dtype=np.float64)
        faces = np.asarray(mesh.faces, dtype=np.int64)
        if len(faces) == 0:
            continue

        mat_xml.append(f'   <base name="{pname}" displaycolor="{hex_col}"/>')
        oid = next_id
        next_id += 1
        comp_xml.append(f'    <component objectid="{oid}"/>')

        lines = [
            f'  <object id="{oid}" name="{pname}" type="model" pid="1" pindex="{p_idx}">',
            '   <mesh>',
            '    <vertices>',
        ]
        lines.extend(f'     <vertex x="{v[0]:.4f}" y="{v[1]:.4f}" z="{v[2]:.4f}"/>' for v in verts)
        lines.append('    </vertices>')
        lines.append('    <triangles>')
        lines.extend(f'     <triangle v1="{f[0]}" v2="{f[1]}" v3="{f[2]}"/>' for f in faces)
        lines.append('    </triangles>')
        lines.append('   </mesh>')
        lines.append('  </object>')
        obj_xml.append("\n".join(lines))

    mat_xml.append('  </basematerials>')
    asm_id = next_id
    asm_xml = (
        f'  <object id="{asm_id}" name="{assembly_name}" type="model">\n'
        '   <components>\n'
        + "\n".join(comp_xml)
        + '\n   </components>\n'
        '  </object>'
    )

    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        ' <resources>\n'
        + "\n".join(mat_xml)
        + "\n"
        + "\n".join(obj_xml)
        + "\n"
        + asm_xml
        + '\n </resources>\n'
        ' <build>\n'
        f'  <item objectid="{asm_id}"/>\n'
        ' </build>\n'
        '</model>\n'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
        '</Types>\n'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        ' <Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
        '</Relationships>\n'
    )

    with zipfile.ZipFile(out_3mf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("3D/3dmodel.model", model_xml)
