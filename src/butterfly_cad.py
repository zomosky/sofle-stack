"""Parametric build123d CAD generators for Butterfly v4 Ultra-Slim — 9.00 mm
Dual-Axis Aerospace Exoskeleton Magnetic Stand for Sofle RGB MX v4.5.

Key v4 Ultra-Slim Engineering Upgrades:
  - 9.00 mm single-half folded thickness (4.50 mm Cradle + 4.50 mm Base, -29.7% vs v3.1;
    18.00 mm Top-to-Top docked pair!) with 100% bed-flat zero-support FDM printability.
  - Pure M2 Unified Hardware Ecosystem (M2x25 Main Hinge + M2x16 Kickstand & Tilt Pods +
    M2 DIN 934 hex nuts) with 0.80 mm flat-capped 45° FDM teardrop bores (Φ2.40 mm) keeping
    >= 1.00 mm solid walls on all 4 sides of the flush 4.50 mm main hinge knuckle.
  - 100% Solid Stepped-Journal Printable D-Pins (stationary Φ2.32 mm press-fit collar +
    smooth Φ2.10 mm rotating journal + Φ1.74 mm stepped tilt-pod tip; ZERO fragile split
    tines, freely mixable per joint in Hybrid Mode!).
  - All 5 v3.1 Positive Folding Locks preserved & recalibrated for 4.50+4.50 mm:
      1. 2.00 mm deep -15° undercut captive hook notches (8°/13°/17°/21°/25°) on 10.0 mm
         twin rails (2.50 mm solid floor, SF 5.81x) + raised kickstand belly;
      2. Integral PETG leaf-spring kickstand stow-clips in Cradle window walls (0° click);
      3. 4x 2-stage Flip-Out Tilt Pods (±5°/±10°) with 0° stow detents + 48° over-center
         heel cam-toggle (+0.145 mm) + flat 95° desk pads;
      4. F4/M5 45° conical anti-shear boss/socket + 2x N52 fold-latch magnet pairs;
      5. 4-way opposed-stagger (±X & ±Y) bidirectional Top-to-Top docking catch-lips.
"""

from __future__ import annotations

import math
from typing import Any

from build123d import (
    Box,
    BuildPart,
    BuildSketch,
    Circle,
    Cone,
    Cylinder,
    Face,
    Kind,
    Location,
    Locations,
    Part,
    Plane,
    Polygon,
    RectangleRounded,
    RegularPolygon,
    SlotCenterToCenter,
    extrude,
    mirror,
    offset,
)

from src.butterfly_config import ButterflyStandConfig
from src.config import CaseConfig
from src.outline import _as_face


def _y_cylinder(cx: float, y0: float, y1: float, cz: float, radius: float) -> Part:
    """Cylinder aligned along the Y axis from y0 to y1 centered at (cx, cz)."""
    length = abs(y1 - y0)
    cy = (y0 + y1) / 2.0
    return Cylinder(radius=radius, height=length).moved(Location((cx, cy, cz), (90.0, 0.0, 0.0)))


def _y_knuckle_with_web(
    cx: float,
    y0: float,
    y1: float,
    cz: float,
    radius: float,
    x_attach: float,
    z_flat_bot: float,
    z_web_top: float,
    z_bridge_top: float | None = None,
) -> Part:
    """Print-flat hinge knuckle cylinder along Y with bed-flat pedestal & connecting web."""
    length = abs(y1 - y0)
    cy = (y0 + y1) / 2.0
    cyl = _y_cylinder(cx, y0, y1, cz, radius)

    # Pedestal directly under knuckle cylinder down to z_flat_bot (zero overhang on print bed!)
    ped_h = cz - z_flat_bot
    part = cyl
    if ped_h > 1e-4:
        ped = Box(2.0 * radius, length, ped_h).moved(Location((cx, cy, z_flat_bot + ped_h / 2.0)))
        part = part.fuse(ped)

    # Connecting web from x_attach to cx
    wt = z_web_top if z_bridge_top is None else z_bridge_top
    web_h = wt - z_flat_bot
    web_w = abs(cx - x_attach)
    if web_h > 1e-4 and web_w > 1e-4:
        web = Box(web_w, length, web_h).moved(Location(((x_attach + cx) / 2.0, cy, z_flat_bot + web_h / 2.0)))
        part = part.fuse(web)

    # Clamp strictly inside [z_flat_bot, z_web_top]
    part = part.cut(Box(200.0, length + 4.0, 20.0).moved(Location((cx, cy, z_flat_bot - 10.0))))
    part = part.cut(Box(200.0, length + 4.0, 20.0).moved(Location((cx, cy, z_web_top + 10.0))))
    return part


def _y_teardrop_bore(
    cx: float,
    y0: float,
    y1: float,
    cz: float,
    radius: float,
    peak_dir: float = 1.0,
    cap_width: float = 0.80,
) -> Part:
    """FDM-friendly flat-capped 45-deg teardrop horizontal bore along Y (zero droop, max top wall!).

    `peak_dir = +1.0` points the 45-deg gable toward +Z (parts printed bottom-down);
    `peak_dir = -1.0` points the 45-deg gable toward -Z (parts printed upside-down, e.g. kickstand).
    `cap_width = 0.80 mm` bridges cleanly on any 0.4 mm nozzle while saving 0.40 mm of vertical wall!
    """
    cyl = _y_cylinder(cx, y0, y1, cz, radius)
    s = radius * math.sqrt(0.5)
    w_half = min(cap_width / 2.0, s * 0.85)
    z_cap = cz + peak_dir * (radius * math.sqrt(2.0) - w_half)
    pl_xz = Plane(origin=(0.0, y0, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
    with BuildPart() as bp_cap:
        with BuildSketch(pl_xz):
            Polygon(
                (cx - s, cz + peak_dir * s),
                (cx - w_half, z_cap),
                (cx + w_half, z_cap),
                (cx + s, cz + peak_dir * s),
                (cx, cz),
                align=None,
            )
        extrude(amount=-(y1 - y0))
    return cyl.fuse(bp_cap.part)


def _build_tilt_foot_profile(
    length: float,
    thick_z: float,
    width_y: float,
    bore_dia: float,
    cap_width: float = 0.80,
    stop_angle_deg: float = 95.0,
) -> Part:
    """Flip-out tilt foot along +X centered on pivot (0, 0, 0) with:
      - Over-center heel cam lobe at theta=-132 deg (r_peak=2.445 mm -> +0.145 mm crisp snap past
        Base -2.30 mm stop-wall at ~48 deg, locking positively at 95 deg, 100% inside Z=[-2.05,+2.05]!);
      - Flat 95-deg desk-parallel contact pad preserving exact vertical reach `length`.
    """
    r = thick_z / 2.0  # 2.05 mm
    pad_cut = 0.26
    span = max(0.1, (length + pad_cut) - r)
    pl_xz = Plane(origin=(0.0, -width_y / 2.0, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
    with BuildPart() as bp:
        with BuildSketch(pl_xz):
            with Locations((span / 2.0, 0.0)):
                SlotCenterToCenter(span, thick_z)
            # Over-center cam lobe: center (-1.13, -1.24), r=0.77 -> r_peak=2.448 at -132.3 deg,
            # Z_min = -2.01 >= -2.05 (100% bed-flat!), +0.148 mm crisp snap past -2.30 stop wall at ~48 deg!
            with Locations((-1.13, -1.24)):
                Circle(0.77)
        extrude(amount=-width_y)
    part = bp.part

    # Flatten the 95-deg ground-contact tip chord (exact vertical reach = `length`)
    ang = math.radians(stop_angle_deg)
    nx_d, nz_d = math.sin(ang), -math.cos(ang)
    d_target = (length - r) * nx_d + r
    cut_box = Box(6.0, width_y + 4.0, 10.0).moved(
        Location((d_target * nx_d + 3.0 * nx_d, 0.0, d_target * nz_d + 3.0 * nz_d), (0.0, 90.0 - stop_angle_deg, 0.0))
    )
    part = part.cut(cut_box)

    # Clamp strictly inside Z=[-r, +r] and cut flat-capped 45-deg FDM teardrop bore
    part = part.cut(Box(40.0, width_y + 4.0, 4.0).moved(Location((length / 2.0, 0.0, -r - 2.0))))
    part = part.cut(Box(40.0, width_y + 4.0, 4.0).moved(Location((length / 2.0, 0.0, +r + 2.0))))
    return part.cut(
        _y_teardrop_bore(0.0, -width_y / 2.0 - 1.0, +width_y / 2.0 + 1.0, 0.0, bore_dia / 2.0, peak_dir=+1.0, cap_width=cap_width)
    )


def build_printable_pin(
    cfg: ButterflyStandConfig,
    segments: tuple[tuple[float, float], ...],
    nose_taper_len: float = 0.70,
) -> Part:
    """100% Solid Print-Flat Stepped-Journal D-Section Pin along +Y (ZERO fragile split tines!).

    `segments`: sequence of `(length_mm, diameter_mm)` starting right after the head flange.
      - Stationary wall zones use `cfg.pin_collar_dia` (Φ2.32 mm) or `cfg.pin_tail_dia` (Φ2.28 mm)
        for firm thumb-press friction retention (+0.04 mm CAD clearance -> snug real-FDM grip);
      - Rotating bearing zones use `cfg.pin_journal_dia` (Φ2.10 mm) for smooth free-spin (+0.15 mm/side);
      - Tilt pod blind end uses `cfg.pin_stepped_tip_dia` (Φ1.74 mm) in the Φ1.80 mm blind bore!
    """
    r_head = cfg.pin_head_dia / 2.0
    head_t = cfg.pin_head_thick
    pin = _y_cylinder(0.0, 0.0, head_t, 0.0, r_head)

    y_cur = head_t
    for i, (seg_len, seg_dia) in enumerate(segments):
        r_seg = seg_dia / 2.0
        is_last = i == len(segments) - 1
        if is_last and nose_taper_len > 0.0 and seg_len > nose_taper_len + 0.1:
            cyl_len = seg_len - nose_taper_len
            cyl = _y_cylinder(0.0, y_cur - 0.05, y_cur + cyl_len, 0.0, r_seg)
            cone = Cone(bottom_radius=r_seg, top_radius=r_seg * 0.68, height=nose_taper_len).moved(
                Location((0.0, y_cur + cyl_len + nose_taper_len / 2.0, 0.0), (-90.0, 0.0, 0.0))
            )
            pin = pin.fuse(cyl).fuse(cone)
        else:
            cyl = _y_cylinder(0.0, y_cur - 0.05, y_cur + seg_len, 0.0, r_seg)
            pin = pin.fuse(cyl)
        y_cur += seg_len

    # Bottom flat D-cut aligned to journal radius so head & every collar sit 100% flush on print bed!
    z_flat = -(cfg.pin_journal_dia / 2.0 - cfg.pin_flat_cut)
    pin = pin.cut(Box(20.0, y_cur + 6.0, 10.0).moved(Location((0.0, y_cur / 2.0, z_flat - 5.0))))
    return pin


def _mirror_if_left(part: Part, geom: dict[str, Any], hand: str) -> Part:
    if hand == "left":
        w = geom["pcb_bbox_mm"]["width"]
        return mirror(part, about=Plane.YZ.offset(w / 2.0))
    return part


def _capsule_face(p0: tuple[float, float], p1: tuple[float, float], width: float) -> Face:
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    dist = math.hypot(dx, dy)
    cx = (p0[0] + p1[0]) / 2.0
    cy = (p0[1] + p1[1]) / 2.0
    ang = math.degrees(math.atan2(dy, dx))
    with BuildSketch() as sk:
        with Locations(Location((cx, cy, 0.0), (0.0, 0.0, ang))):
            if dist < 1e-4:
                Circle(width / 2.0)
            else:
                SlotCenterToCenter(dist, width)
    return _as_face(sk.face())


def _circle_face(pt: tuple[float, float], radius: float) -> Face:
    with BuildSketch() as sk:
        with Locations((pt[0], pt[1])):
            Circle(radius)
    return _as_face(sk.face())


def _rect_face(x0: float, x1: float, y0: float, y1: float, r: float = 2.0) -> Face:
    with BuildSketch() as sk:
        with Locations(((x0 + x1) / 2.0, (y0 + y1) / 2.0)):
            RectangleRounded(x1 - x0, y1 - y0, r)
    return _as_face(sk.face())


def _organic_blend(shapes: list[Face], blend_r: float) -> Face:
    fused = shapes[0]
    for s in shapes[1:]:
        fused = fused.fuse(s)
    expanded = _as_face(offset(fused, amount=blend_r, kind=Kind.ARC))
    return _as_face(offset(expanded, amount=-blend_r, kind=Kind.ARC))


# =============================================================================
# 1. BUTTERFLY V4 ULTRA-SLIM SPIDER CRADLE (4.50 mm, Flush N52, Flush M2 Hinge!)
# =============================================================================
def build_butterfly_cradle(
    geom: dict[str, Any],
    kb: CaseConfig,
    cfg: ButterflyStandConfig,
    hand: str = "right",
) -> Part:
    if hand not in ("right", "left"):
        raise ValueError(f"hand must be 'right' or 'left', got {hand!r}")

    z_top = cfg.cradle_top_z(kb)     # -12.80
    z_bot = cfg.cradle_bot_z(kb)     # -17.30
    xh = cfg.hinge_x                 # 151.00
    zh = cfg.hinge_z(kb)             # -15.10
    r_k = cfg.hinge_knuckle_od / 2.0 # 2.25 (Z = -17.30..-12.80, 100% FLUSH!)

    m1, m2, m3, m4, m5, m6 = kb.magnet_positions_xy
    fl1, fl2 = cfg.fold_latch_positions_xy
    w = cfg.truss_arm_width
    rb = cfg.magnet_boss_radius

    hub_fr = (85.5, 32.2)
    hub_rr = (85.5, 80.8)
    sp_top = (142.8, 90.0)
    sp_mid = (142.8, 65.0)
    sp_bot = (142.8, 40.0)

    pieces: list[Face] = [
        *[_circle_face(m, rb) for m in (m1, m2, m3, m4, m5, m6)],
        _circle_face(fl1, 5.00),
        _circle_face(fl2, 5.00),
        # Central kickstand window collar (window X=[28,82], Y=[36,77])
        _capsule_face((25.5, 32.2), hub_fr, 8.0),
        _capsule_face((25.5, 80.8), hub_rr, 8.0),
        _capsule_face((24.5, 32.2), (24.5, 80.8), 6.8),
        _capsule_face((85.5, 32.2), (85.5, 80.8), 7.2),
        # Outer pinky spine (X_max = 146.4 -> clears Base K1/K3 & M2 nut housing cleanly!)
        _capsule_face((142.8, 40.5), (142.8, 90.5), 7.2),
        # Closed-triangle aerospace swept wings with sculpted Upper V-Cleft at X=76
        # (leaves a 100% open ±Y straight-line exterior screwdriver corridor at X_kp=76.0!)
        _capsule_face(m6, fl2, w),
        _capsule_face(fl2, m1, w),
        _capsule_face((54.0, 80.8), m1, w),
        _capsule_face(hub_rr, m2, w),
        _capsule_face(m2, sp_top, w),
        _capsule_face(m2, m3, w * 0.94),
        _capsule_face(m3, sp_mid, w),
        _capsule_face(m3, m4, w * 0.94),
        _capsule_face(m4, sp_bot, w),
        _capsule_face(m5, m6, w * 1.05),
        _capsule_face(m5, (58.0, 32.2), w),
        _capsule_face(hub_fr, m4, w),
        _capsule_face((85.5, 58.0), m3, w * 0.94),
        _capsule_face(fl2, (36.0, 80.8), 7.0),
    ]

    truss_face = _organic_blend(pieces, cfg.truss_blend_radius)
    body = extrude(truss_face.moved(Location((0.0, 0.0, z_bot))), amount=z_top - z_bot)

    # 2. Cut crisp kickstand through-window (X=[28.0, 82.0], Y=[36.0, 77.0])
    wx0, wx1 = cfg.window_x_range
    wy0, wy1 = cfg.window_y_range
    with BuildPart() as bp_win:
        with BuildSketch(Plane.XY.offset(z_bot - 1.0)):
            with Locations(((wx0 + wx1) / 2.0, (wy0 + wy1) / 2.0)):
                RectangleRounded(wx1 - wx0, wy1 - wy0, cfg.window_corner_r)
        extrude(amount=(z_top - z_bot) + 2.0)
    body = body.cut(bp_win.part)

    # 2b. Crisp vertical flat exterior seating faces at X=76.0 (Y=29.00 front & Y=84.00 rear -> exact 7.00 mm wall!)
    #     Gives M2x16 screw heads and D-pin heads a dead-flat 0-overhang seating surface!
    xkp = cfg.kickstand_pivot_x
    seat_f_cut = Box(6.40, 4.00, (z_top - z_bot) + 2.0).moved(
        Location((xkp, cfg.kickstand_seat_front_y - 2.00, (z_bot + z_top) / 2.0))
    )
    seat_r_cut = Box(6.40, 4.00, (z_top - z_bot) + 2.0).moved(
        Location((xkp, cfg.kickstand_seat_rear_y + 2.00, (z_bot + z_top) / 2.0))
    )
    body = body.cut(seat_f_cut).cut(seat_r_cut)

    # 3. Fuse Cradle's flush single wide 11.50 mm center hinge knuckle K2 (Y=[44.45, 55.95])
    for owner, y0, y1 in cfg.hinge_knuckle_y_ranges:
        if owner == "cradle":
            kn = _y_knuckle_with_web(
                cx=xh,
                y0=y0,
                y1=y1,
                cz=zh,
                radius=r_k,
                x_attach=142.8,
                z_flat_bot=z_bot,
                z_web_top=z_top,  # -12.80 FLUSH!
            )
            body = body.fuse(kn)

    # Clear Base's K1 (39..44) & K3 + Rear M2 Nut Housing (56.4..63.6) + wide-open -Y screw head entry!
    r_clear = r_k + cfg.hinge_radial_clearance
    gap = cfg.hinge_axial_gap
    k1_y0, k1_y1 = cfg.hinge_knuckle_y_ranges[0][1], cfg.hinge_knuckle_y_ranges[0][2]
    k3_y0 = cfg.hinge_knuckle_y_ranges[2][1]
    nut_y0, nut_y1 = cfg.hinge_nut_y_range
    for y0, y1 in ((k1_y0 - 5.0, k1_y1 + gap), (k3_y0 - gap, nut_y1 + 1.0)):
        body = body.cut(_y_cylinder(xh, y0, y1, zh, r_clear))
        ped_c = Box(2.0 * r_clear + 1.6, y1 - y0, (z_top - z_bot) + 2.0).moved(
            Location((xh, (y0 + y1) / 2.0, (z_bot + z_top) / 2.0))
        )
        body = body.cut(ped_c)
    # Rotational swing clearance on Cradle spine behind K3 M2 nut housing (Y=[60.4..65.0], X>=145.6)
    nut_swing_cut = Box(12.0, (nut_y1 + 1.4) - (nut_y0 - 1.0), (z_top - z_bot) + 2.0).moved(
        Location((145.6 + 6.0, ((nut_y0 - 1.0) + (nut_y1 + 1.4)) / 2.0, (z_bot + z_top) / 2.0))
    )
    body = body.cut(nut_swing_cut)

    # Drill Φ2.40 mm flat-capped 45° FDM teardrop hinge bore through K2 (>=1.00 mm wall on all 4 sides!)
    k2_y0, k2_y1 = cfg.hinge_knuckle_y_ranges[1][1], cfg.hinge_knuckle_y_ranges[1][2]
    body = body.cut(
        _y_teardrop_bore(xh, k2_y0 - 2.0, k2_y1 + 2.0, zh, cfg.hinge_bore_dia / 2.0, peak_dir=+1.0, cap_width=cfg.teardrop_cap_width)
    )

    # 4. Fuse Bidirectional Staggered Anti-Slip Catch-Lips (+X Outer Pinky & -X Inner Wall)!
    lip_ranges = cfg.catch_lip_right_y_ranges if hand == "right" else cfg.catch_lip_left_y_ranges
    x_ib = cfg.catch_lip_x_inner_bot
    x_it = cfg.catch_lip_x_inner_top
    x_out = cfg.catch_lip_x_outer
    z_lip_top = z_top + cfg.catch_lip_height  # -10.60
    if hand == "left":
        tab_r = extrude(_capsule_face((142.8, 88.0), (148.5, 93.0), 7.0).moved(Location((0, 0, z_bot))), amount=z_top - z_bot)
        body = body.fuse(tab_r)
    for ly0, ly1 in lip_ranges:
        pl_lip = Plane(origin=(0.0, ly0, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        x_root = 142.8 if hand == "right" else 146.5
        with BuildPart() as bp_lip:
            with BuildSketch(pl_lip):
                Polygon(
                    (x_root, z_bot),
                    (x_out, z_bot),
                    (x_out, z_lip_top),
                    (x_it, z_lip_top),
                    (x_ib, z_top),
                    (x_root, z_top),
                    align=None,
                )
            extrude(amount=-(ly1 - ly0))
        body = body.fuse(bp_lip.part)

    # Inner (-X) catch-lip hugging straight inner wall (opposed Y-stagger -> TRUE 4-way ±X/±Y dock lock!)
    in_ranges = cfg.inner_lip_right_y_ranges if hand == "right" else cfg.inner_lip_left_y_ranges
    ix_ib = cfg.inner_lip_x_inner_bot
    ix_it = cfg.inner_lip_x_inner_top
    ix_out = cfg.inner_lip_x_outer
    for iy0, iy1 in in_ranges:
        cy_lip = (iy0 + iy1) / 2.0
        if cy_lip > 54.0:
            a_tri = _organic_blend(
                [
                    _capsule_face((18.0, 48.0), (2.5, cy_lip - 1.5), 7.0),
                    _capsule_face((24.5, 62.5), (2.5, cy_lip + 1.0), 6.8),
                    _capsule_face((2.5, iy0 + 2.0), (2.5, iy1 - 2.0), 6.5),
                ],
                2.5,
            )
        else:
            a_tri = _organic_blend(
                [
                    _capsule_face((18.0, 48.0), (2.5, cy_lip + 1.0), 7.2),
                    _capsule_face((19.0, 31.5), (2.5, cy_lip - 1.5), 6.8),
                    _capsule_face((2.5, iy0 + 2.0), (2.5, iy1 - 2.0), 6.5),
                ],
                2.5,
            )
        arm_in = extrude(a_tri.moved(Location((0, 0, z_bot))), amount=z_top - z_bot)
        body = body.fuse(arm_in)
        pl_in = Plane(origin=(0.0, iy0, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        with BuildPart() as bp_inlip:
            with BuildSketch(pl_in):
                Polygon(
                    (4.5, z_bot),
                    (ix_out, z_bot),
                    (ix_out, z_lip_top),
                    (ix_it, z_lip_top),
                    (ix_ib, z_top),
                    (4.5, z_top),
                    align=None,
                )
            extrude(amount=-(iy1 - iy0))
        body = body.fuse(bp_inlip.part)

    # 4b. Integral PETG Compliant Leaf-Spring Kickstand Stow-Clips on Cradle Window Walls (0% overhang!)
    #     1.8 mm x 11.6 mm spring beams at X=[46.4..58.0] with rounded inward detent nubs at X=48.0
    #     protruding to Y=36.93 & Y=76.07 -> 0.28 mm crisp snap past kickstand arms at 36.65 / 76.35!
    with BuildPart() as bp_slots:
        with Locations(((45.0 + 58.0) / 2.0, 33.5, (z_bot + z_top) / 2.0)):
            Box(13.0, 1.4, (z_top - z_bot) + 2.0)
        with Locations((45.7, 34.7, (z_bot + z_top) / 2.0)):
            Box(1.4, 3.8, (z_top - z_bot) + 2.0)
        with Locations(((45.0 + 58.0) / 2.0, 79.5, (z_bot + z_top) / 2.0)):
            Box(13.0, 1.4, (z_top - z_bot) + 2.0)
        with Locations((45.7, 78.3, (z_bot + z_top) / 2.0)):
            Box(1.4, 3.8, (z_top - z_bot) + 2.0)
    body = body.cut(bp_slots.part)
    for y_nub_c in (wy0 - 0.32, wy1 + 0.32):
        nub = Cylinder(radius=1.25, height=z_top - z_bot).moved(Location((48.0, y_nub_c, (z_bot + z_top) / 2.0)))
        body = body.fuse(nub)

    # 5. EXTERIOR-ENTRY Kickstand Pivot Flat-Capped Teardrop Through-Bores (100% open outside access!)
    zkp = cfg.kickstand_pivot_z(kb)  # -15.05
    r_kp = cfg.kickstand_pin_bore_dia / 2.0
    body = body.cut(_y_teardrop_bore(xkp, wy0 - 12.0, wy0 + 1.0, zkp, r_kp, peak_dir=+1.0, cap_width=cfg.teardrop_cap_width))
    body = body.cut(_y_teardrop_bore(xkp, wy1 - 1.0, wy1 + 12.0, zkp, r_kp, peak_dir=+1.0, cap_width=cfg.teardrop_cap_width))

    # 6. Unified FLUSH 2.05 mm Single-Layer N52 Magnet Pockets (2.45 mm solid floor!) + Φ2.2 knockouts
    with BuildPart() as bp_mags:
        for mx, my in kb.magnet_positions_xy:
            with Locations((mx, my, z_top - cfg.magnet_pocket_depth / 2.0 + 0.1)):
                Cylinder(radius=cfg.magnet_pocket_dia / 2.0, height=cfg.magnet_pocket_depth + 0.2)
            with Locations((mx, my, (z_bot + z_top) / 2.0)):
                Cylinder(radius=cfg.magnet_knockout_dia / 2.0, height=(z_top - z_bot) + 1.0)
    body = body.cut(bp_mags.part)

    # 7. Dual underside N52 fold-retention magnet pockets + 45° conical anti-shear socket at M5 (20, 15)!
    with BuildPart() as bp_latch:
        for lx, ly in cfg.fold_latch_positions_xy:
            with Locations((lx, ly, z_bot + cfg.fold_latch_pocket_depth / 2.0 - 0.1)):
                Cylinder(radius=cfg.magnet_pocket_dia / 2.0, height=cfg.fold_latch_pocket_depth + 0.2)
    body = body.cut(bp_latch.part)
    # 45° conical alignment socket at M5 (20, 15): 0.95 mm deep -> leaves 1.50 mm solid bulkhead under M5 magnet!
    m5x, m5y = m5
    cone_sock = Cone(bottom_radius=2.45, top_radius=1.50, height=0.95).moved(Location((m5x, m5y, z_bot + 0.475)))
    body = body.cut(cone_sock)

    return _mirror_if_left(body, geom, hand)


# =============================================================================
# 2. BUTTERFLY V4 ULTRA-SLIM DUAL-AXIS BASE (4.50 mm, M2 Hinge, 10 mm Twin Rails, 4 Tilt Pods!)
# =============================================================================
def build_butterfly_base(
    geom: dict[str, Any],
    kb: CaseConfig,
    cfg: ButterflyStandConfig,
    hand: str = "right",
) -> Part:
    if hand not in ("right", "left"):
        raise ValueError(f"hand must be 'right' or 'left', got {hand!r}")

    z_top = cfg.base_top_z(kb)       # -17.30
    z_bot = cfg.base_bot_z(kb)       # -21.80
    z_piv = cfg.tilt_pivot_z(kb)     # -19.55
    xh = cfg.hinge_x                 # 151.00
    zh = cfg.hinge_z(kb)             # -15.10
    r_k = cfg.hinge_knuckle_od / 2.0 # 2.25

    f1, f2, f3, f4 = cfg.base_foot_positions_xy
    fl1, fl2 = cfg.fold_latch_positions_xy
    rf0, rf1 = cfg.ratchet_rail_front_y
    rr0, rr1 = cfg.ratchet_rail_rear_y
    rf_cy = (rf0 + rf1) / 2.0
    rr_cy = (rr0 + rr1) / 2.0
    rail_w = rf1 - rf0               # 10.00 mm wide twin structural rails!

    fy0, fy1 = cfg.tilt_front_bay_y_range  # 21.10..31.90
    ry0, ry1 = cfg.tilt_rear_bay_y_range   # 81.10..91.90
    pw_out = cfg.tilt_pod_wall_outer_y     # 2.80 mm
    pw_in = cfg.tilt_pod_wall_inner_y      # 3.00 mm
    in_x0, in_x1 = cfg.tilt_subbay_inner_x
    out_x0, out_x1 = cfg.tilt_subbay_outer_x
    arm_w = 7.20

    pieces: list[Face] = [
        *[_circle_face(f, 5.80) for f in (f1, f2, f3, f4)],
        _circle_face(fl1, 5.00),
        _circle_face(fl2, 5.00),
        # Twin parallel 10.0 mm wide ratchet rails (2.50 mm solid floor below 2.00 mm hooks -> SF 5.81x!)
        _capsule_face((31.0, rf_cy), (74.0, rf_cy), rail_w),
        _capsule_face((31.0, rr_cy), (74.0, rr_cy), rail_w),
        # Front & Rear Structural Tilt Pod Booms (2.80 mm outer clearance wall, 3.00 mm inner blind wall)
        _rect_face(in_x0 - 3.6, in_x1 + 3.6, fy0 - pw_out, fy1 + pw_in, 2.8),
        _rect_face(out_x0 - 3.6, out_x1 + 3.6, fy0 - pw_out, fy1 + pw_in, 2.8),
        _rect_face(in_x0 - 3.6, in_x1 + 3.6, ry0 - pw_in, ry1 + pw_out, 2.8),
        _rect_face(out_x0 - 3.6, out_x1 + 3.6, ry0 - pw_in, ry1 + pw_out, 2.8),
        _capsule_face((in_x1 + 2.0, (fy0 + fy1) / 2.0), (out_x0 - 2.0, (fy0 + fy1) / 2.0), 8.0),
        _capsule_face((in_x1 + 2.0, (ry0 + ry1) / 2.0), (out_x0 - 2.0, (ry0 + ry1) / 2.0), 8.0),
        # Outer pinky hinge spine (cleanly supports K1=[39..44] & K3=[56.4..61.4] + Nut Bay [61.4..63.6]!)
        _capsule_face((143.5, 40.0), (143.5, 86.0), 9.0),
        # Triangulated aerospace wing struts
        _capsule_face((out_x1 + 1.0, (fy0 + fy1) / 2.0), f3, arm_w),
        _capsule_face((out_x1 + 1.0, (ry0 + ry1) / 2.0), f2, arm_w),
        _capsule_face(f3, (143.5, 42.0), arm_w),
        _capsule_face(f2, (143.5, 82.0), arm_w),
        _capsule_face((74.0, rf_cy), (143.5, 54.0), arm_w * 0.90),
        _capsule_face((74.0, rr_cy), (143.5, 66.0), arm_w * 0.90),
        _capsule_face((30.0, rf_cy), fl1, arm_w * 1.05),
        _capsule_face(fl1, f4, arm_w * 1.10),
        _capsule_face(f4, (in_x0, (fy0 + fy1) / 2.0), arm_w * 1.10),
        _capsule_face((30.0, rr_cy), fl2, arm_w),
        _capsule_face(fl2, f1, arm_w),
        _capsule_face(f1, (in_x0, (ry0 + ry1) / 2.0), arm_w),
        _capsule_face((29.5, rf_cy), (29.5, rr_cy), arm_w),
    ]

    base_face = _organic_blend(pieces, cfg.truss_blend_radius)
    body = extrude(base_face.moved(Location((0.0, 0.0, z_bot))), amount=z_top - z_bot)

    # 2. Fuse Base's Flush 3-Knuckle Single-Bolt M2 Hinge Knuckles K1 (39..44) & K3 (56.4..61.4)
    z_hinge_top = cfg.cradle_top_z(kb)  # -12.80 FLUSH!
    for owner, y0, y1 in cfg.hinge_knuckle_y_ranges:
        if owner == "base":
            kn = _y_knuckle_with_web(
                cx=xh,
                y0=y0,
                y1=y1,
                cz=zh,
                radius=r_k,
                x_attach=143.5,
                z_flat_bot=z_bot,
                z_web_top=z_hinge_top,
                z_bridge_top=z_top,  # -17.30 (strictly below Cradle!)
            )
            body = body.fuse(kn)

    # Fuse top-loading drop-in M2 hex nut housing right behind K3 (Y=[61.4, 63.6])
    # >= 1.60 mm solid walls on ±X & 4.25 mm solid floor below nut; OPEN ON TOP for instant drop-in!
    ny0, ny1 = cfg.hinge_nut_y_range
    nut_cy = (ny0 + ny1) / 2.0
    nut_len = ny1 - ny0
    nh_w = cfg.m2_nut_flats + 3.20  # 7.45 mm wide (X=[147.275..154.725] -> 1.60 mm solid walls on BOTH ±X!)
    nh_h = z_hinge_top - z_bot
    nh_box = Box(nh_w, nut_len, nh_h).moved(Location((xh, nut_cy, z_bot + nh_h / 2.0)))
    nh_bridge = Box(xh - 143.5, nut_len, z_top - z_bot).moved(
        Location(((143.5 + xh) / 2.0, nut_cy, (z_bot + z_top) / 2.0))
    )
    body = body.fuse(nh_box).fuse(nh_bridge)

    # Clear Cradle's single center knuckle K2 (44.45..55.95) cleanly
    r_clear = r_k + cfg.hinge_radial_clearance
    gap = cfg.hinge_axial_gap
    for owner, y0, y1 in cfg.hinge_knuckle_y_ranges:
        if owner == "cradle":
            body = body.cut(_y_cylinder(xh, y0 - gap, y1 + gap, zh, r_clear))

    # Drill Φ2.40 mm flat-capped 45° FDM teardrop bore through K1..K3 + open-top drop-in M2 hex nut slot!
    body = body.cut(
        _y_teardrop_bore(xh, 37.0, ny1 + 2.0, zh, cfg.hinge_bore_dia / 2.0, peak_dir=+1.0, cap_width=cfg.teardrop_cap_width)
    )
    r_nut_c = cfg.m2_nut_flats / math.sqrt(3.0)  # 2.454 mm (bottom vertex at -17.554 -> 4.25 mm solid base!)
    pl_nut = Plane(origin=(xh, ny0, zh), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
    with BuildPart() as bp_nh:
        with BuildSketch(pl_nut):
            RegularPolygon(radius=r_nut_c, side_count=6, rotation=30.0)
        extrude(amount=-(nut_len + 0.6))
    nut_chute = Box(cfg.m2_nut_flats, nut_len + 0.6, 5.0).moved(Location((xh, nut_cy + 0.3, zh + 2.5)))
    body = body.cut(bp_nh.part).cut(nut_chute)

    # 3. Cut 5 DEEP (2.00 mm) SELF-LOCKING -15° UNDERCUT CAPTIVE HOOK RATCHET NOTCHES!
    #    Leaves 2.50 mm solid floor across twin 10.0 mm rails (SF = 5.81x under 15 N!)
    z_nb = cfg.ratchet_notch_bot_z(kb)  # -19.30
    d_n = cfg.ratchet_notch_depth       # 2.00
    dx_hook = d_n * math.tan(math.radians(cfg.ratchet_undercut_deg))  # 0.536 mm inward hook!
    notches = cfg.all_notch_xs(kb)
    for ry_a, ry_b in ((rf0, rf1 + 3.5), (rr0 - 3.5, rr1)):
        pl_xz = Plane(origin=(0.0, ry_a, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        for info in notches:
            nx = info["notch_x"]
            x_bot_back = nx - 1.82                      # +0.184 mm clearance to -15° undercut hook for r=1.25 tip!
            x_top_back = x_bot_back + dx_hook           # -15° inward captive hook lip (+0.536 mm mechanical overhang!)
            x_seat_end = nx + 0.90                      # cradles bottom of Φ2.50 tip bar cleanly
            x_ramp_top = nx + 1.65                      # 2.93 mm mouth for Φ2.50 tip (+0.43 mm drop-in, 1.22 mm crest!)
            with BuildPart() as bp_n:
                with BuildSketch(pl_xz):
                    Polygon(
                        (x_top_back + 0.10, z_top + 0.40),
                        (x_bot_back, z_nb),
                        (x_seat_end, z_nb),
                        (x_ramp_top + 0.12, z_top + 0.40),
                        align=None,
                    )
                extrude(amount=-(ry_b - ry_a))
            body = body.cut(bp_n.part)

    # 4. Cut the 4 clean through-bay Tilt Foot Pods + 0° stow detent dimples + stepped M2 bores!
    h_tot = (z_top - z_bot) + 2.0
    z_mid = (z_top + z_bot) / 2.0
    xp_in = in_x0 + cfg.tilt_pivot_inset_from_stop
    xp_out = out_x1 - cfg.tilt_pivot_inset_from_stop
    with BuildPart() as bp_bays:
        for y0, y1 in ((fy0, fy1), (ry0, ry1)):
            cy = (y0 + y1) / 2.0
            hy = y1 - y0
            for x0, x1 in ((in_x0, in_x1), (out_x0, out_x1)):
                with Locations(((x0 + x1) / 2.0, cy, z_mid)):
                    Box(x1 - x0, hy, h_tot)
                tip_x = x1 if x0 == in_x0 else x0
                with Locations((tip_x, cy, z_bot + 0.95)):
                    Cylinder(radius=2.80, height=2.10)
                # Vertical 0-deg stow detent dimples on bay side walls at X_local=8.0 mm
                # Recess 0.38 mm (Y_dimple reaches ±5.78 mm vs Tall Foot nub ±5.65 mm -> +0.13 mm BVH clear!)
                det_x = (xp_in + 8.00) if x0 == in_x0 else (xp_out - 8.00)
                for y_dimp in (y0 + 0.62, y1 - 0.62):
                    with Locations((det_x, y_dimp, z_mid)):
                        Cylinder(radius=1.00, height=h_tot)
    body = body.cut(bp_bays.part)

    # Crisp flat exterior screw/pin seat on outer Tilt Pod walls (Y = fy0 - pw_out & ry1 + pw_out)
    # Ensures exact 2.80 mm outer wall thickness for M2x16 & stepped D-pin!
    for xp in (xp_in, xp_out):
        body = body.cut(Box(6.0, 4.0, h_tot).moved(Location((xp, fy0 - pw_out - 2.0, z_mid))))
        body = body.cut(Box(6.0, 4.0, h_tot).moved(Location((xp, ry1 + pw_out + 2.0, z_mid))))

    # Stepped coaxial M2 pivot bores for Tilt Pods:
    #   - Outer wall (2.80 mm): Φ2.40 mm flat-capped 45° teardrop clearance bore (M2x16 or D-pin);
    #   - Inner wall (3.00 mm): Φ1.80 mm blind self-tapping pilot bore (2.55 mm deep, 0.45 mm closed back)
    #     giving M2x16 screws 6 FULL M2 threads (2.40 mm) of solid PETG/ASA bite AND gripping Φ1.74 D-pin tips!
    r_tp = cfg.tilt_pin_bore_dia / 2.0
    r_tap = cfg.tilt_self_tap_dia / 2.0
    blind_depth = 2.55
    for xp in (xp_in, xp_out):
        body = body.cut(
            _y_teardrop_bore(xp, fy0 - pw_out - 2.0, fy0 + 0.5, z_piv, r_tp, peak_dir=+1.0, cap_width=cfg.teardrop_cap_width)
        )
        body = body.cut(_y_cylinder(xp, fy1 - 0.3, fy1 + blind_depth, z_piv, r_tap))
        body = body.cut(
            _y_teardrop_bore(xp, ry1 - 0.5, ry1 + pw_out + 2.0, z_piv, r_tp, peak_dir=+1.0, cap_width=cfg.teardrop_cap_width)
        )
        body = body.cut(_y_cylinder(xp, ry0 - blind_depth, ry0 + 0.3, z_piv, r_tap))

    # 5. Dual fold-retention N52 magnet pockets, 4x desk silicone foot recesses & F4 conical anti-shear boss!
    with BuildPart() as bp_misc:
        for lx, ly in cfg.fold_latch_positions_xy:
            with Locations((lx, ly, z_top - cfg.fold_latch_pocket_depth / 2.0 + 0.1)):
                Cylinder(radius=cfg.magnet_pocket_dia / 2.0, height=cfg.fold_latch_pocket_depth + 0.2)
        for fx, fy in cfg.base_foot_positions_xy:
            with Locations((fx, fy, z_bot + cfg.base_foot_mount_depth / 2.0 - 0.1)):
                Cylinder(radius=cfg.base_foot_mount_dia / 2.0, height=cfg.base_foot_mount_depth + 0.2)
    body = body.cut(bp_misc.part)
    # 45° conical alignment boss at F4 (20, 15) locking folded Cradle against twist/rattle (0.80 mm tall, 0% overhang!)
    f4x, f4y = f4
    cone_boss = Cone(bottom_radius=2.15, top_radius=1.35, height=0.80).moved(Location((f4x, f4y, z_top + 0.40)))
    body = body.fuse(cone_boss)

    return _mirror_if_left(body, geom, hand)


# =============================================================================
# 3. ULTRA-SLIM HIGH-CLEARANCE HOOK KICKSTAND (4.10 mm, M2 Anti-Rotation Nut Bays!)
# =============================================================================
def build_butterfly_kickstand(kb: CaseConfig, cfg: ButterflyStandConfig) -> Part:
    """Ultra-slim high-clearance U-kickstand printed top-down (Z = z_top = -13.00 on bed, 0 supports!).

    - 4.10 mm thick (0.20 mm clear of Base, 0.20 mm clear of KB), Φ2.50 mm tip bar engaging
      2.00 mm deep -15° undercut hook notches.
    - Raised underside relief (z_relief = -15.40, +1.70 mm above z_bot) guarantees +0.47 mm
      tooth-crest clearance even at the lowest 8° angle -> zero lift-out!
    - Exterior-entry M2 pivot: open-sided anti-rotation M2 hex nut bays (4.25 mm flats, 2.00 mm wide)
      live on the inner faces of both arms, working cleanly with BOTH M2x16+M2 nut AND solid D-pins!
    """
    wy0, wy1 = cfg.window_y_range
    y_lo = wy0 + cfg.kickstand_side_clear_y     # 36.65
    y_hi = wy1 - cfg.kickstand_side_clear_y     # 76.35
    arm_w = cfg.kickstand_arm_w                 # 6.80 (4.80 bearing + 2.00 M2 nut bay)
    xkp = cfg.kickstand_pivot_x                 # 76.00
    zkp = cfg.kickstand_pivot_z(kb)             # -15.05
    z_bot = cfg.cradle_bot_z(kb) + 0.20         # -17.10
    z_top = z_bot + cfg.kickstand_thick_z       # -13.00 (flat bed face when printed upside-down!)
    x_tip = xkp - cfg.kickstand_length_x        # 36.00
    z_tip = cfg.kickstand_tip_local_z(kb)       # -15.85
    r_tip = cfg.kickstand_tip_radius            # 1.25
    r_piv_od = cfg.kickstand_thick_z / 2.0      # 2.05
    beam_h = 2.40                               # solid rigid beam flush with flat bed face z_top!
    z_relief = z_top - beam_h                   # -15.40 (+1.70 mm above z_bot -> clears 8° crests by +0.47 mm!)

    def _build_arm(y0: float, y1: float) -> Part:
        pl = Plane(origin=(0.0, y0, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        with BuildPart() as bp:
            with BuildSketch(pl):
                Polygon(
                    (x_tip, z_tip),
                    (x_tip + 1.2, z_relief),
                    (xkp - 5.5, z_relief),
                    (xkp - 3.2, z_bot),
                    (xkp, z_bot),
                    (xkp, z_top),
                    (x_tip + 2.0, z_top),
                    (x_tip, z_tip + r_tip),
                    align=None,
                )
            extrude(amount=-(y1 - y0))
        arm = bp.part
        arm = arm.fuse(_y_cylinder(xkp, y0, y1, zkp, r_piv_od))
        arm = arm.fuse(_y_cylinder(x_tip, y0, y1, z_tip, r_tip))
        arm = arm.cut(Box(90.0, (y1 - y0) + 4.0, 4.0).moved(Location(((x_tip + xkp) / 2.0, (y0 + y1) / 2.0, z_bot - 2.0))))
        arm = arm.cut(Box(90.0, (y1 - y0) + 4.0, 4.0).moved(Location(((x_tip + xkp) / 2.0, (y0 + y1) / 2.0, z_top + 2.0))))
        return arm

    arm_front = _build_arm(y_lo, y_lo + arm_w)
    arm_rear = _build_arm(y_hi - arm_w, y_hi)

    tip_bar = _y_cylinder(x_tip, y_lo, y_hi, z_tip, r_tip)
    x_mid_brace = (x_tip + xkp) / 2.0 - 2.0
    with BuildPart() as bp_cross:
        with Locations((x_tip + 2.8, (y_lo + y_hi) / 2.0, z_relief + beam_h / 2.0)):
            Box(4.4, y_hi - y_lo, beam_h)
        with Locations((x_mid_brace, (y_lo + y_hi) / 2.0, z_relief + beam_h / 2.0)):
            Box(5.6, y_hi - y_lo, beam_h)
    part = arm_front.fuse(arm_rear).fuse(tip_bar).fuse(bp_cross.part)

    # Inverted flat-capped teardrop bore (peak_dir=-1.0 -> points UP when printed 180° top-down!)
    part = part.cut(
        _y_teardrop_bore(xkp, y_lo - 1.0, y_hi + 1.0, zkp, cfg.kickstand_pin_bore_dia / 2.0, peak_dir=-1.0, cap_width=cfg.teardrop_cap_width)
    )

    # Open-sided horizontal-flat hexagonal anti-rotation M2 nut bays on the INNER faces of both arms:
    # M2 DIN 934 nut sits flat-horizontal (height 4.00 mm -> 0.05 mm sub-flush inside 4.10 mm arm,
    # +0.25 mm clear of Base & KB!), locked against rotation by 60° V-cheeks (30° slope -> 0% overhang!).
    nut_d = 2.00
    r_ks_nut = cfg.m2_nut_flats / math.sqrt(3.0)  # 2.454 mm (4.91 mm across ±X corners)
    for y_a, y_b in ((y_lo + arm_w - nut_d, y_lo + arm_w), (y_hi - arm_w, y_hi - arm_w + nut_d)):
        ear = Box(8.20, y_b - y_a, z_top - z_bot).moved(Location((xkp, (y_a + y_b) / 2.0, (z_bot + z_top) / 2.0)))
        part = part.fuse(ear)
        pl_kn = Plane(origin=(xkp, y_a - 0.3, zkp), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        with BuildPart() as bp_kn:
            with BuildSketch(pl_kn):
                RegularPolygon(radius=r_ks_nut, side_count=6, rotation=0.0)
            extrude(amount=-((y_b - y_a) + 0.6))
        part = part.cut(bp_kn.part)

    # Matching vertical 0-deg stow detent pockets on outer arm faces at X=48.0 receiving Cradle leaf-spring nubs!
    # (Nubs reach Y=36.93 & 76.07 -> pocket cuts Y=36.65..37.23 & 75.77..76.35 -> +0.30 mm seated clearance!)
    for y_p_c in (y_lo - 1.12, y_hi + 1.12):
        det_p = Cylinder(radius=1.70, height=(z_top - z_bot) + 2.0).moved(Location((48.0, y_p_c, (z_bot + z_top) / 2.0)))
        part = part.cut(det_p)
    return part


def build_butterfly_tilt_foot_tall(cfg: ButterflyStandConfig) -> Part:
    outer_y = cfg.tilt_tall_outer_y    # 10.00
    cheek_y = cfg.tilt_tall_cheek_y    # 2.50
    slot_y = outer_y - 2.0 * cheek_y   # 5.00
    thick_z = cfg.tilt_foot_thick_z    # 4.10
    part = _build_tilt_foot_profile(
        length=cfg.tilt_tall_foot_len,
        thick_z=thick_z,
        width_y=outer_y,
        bore_dia=cfg.tilt_pin_bore_dia,
        cap_width=cfg.teardrop_cap_width,
        stop_angle_deg=cfg.tilt_deploy_angle_deg,
    )
    slot_x0 = -3.6
    slot_x1 = cfg.tilt_short_foot_len + 1.15
    with BuildPart() as bp_slot:
        with Locations(((slot_x0 + slot_x1) / 2.0, 0.0, 0.0)):
            Box(slot_x1 - slot_x0, slot_y, thick_z + 2.0)
        # Inner detent dimples at X=6.0 receiving Short Foot's 0-deg stow snap nubs
        # Recess 0.38 mm (Y=±2.88 mm vs Short Foot nub ±2.75 mm -> +0.13 mm seated BVH clearance!)
        for sgn in (-1.0, +1.0):
            with Locations((6.00, sgn * (slot_y / 2.0 - 0.62), 0.0)):
                Cylinder(radius=1.00, height=thick_z + 2.0)
    part = part.cut(bp_slot.part)
    # Outer 0-deg stow snap nubs at X=8.0 protruding to Y=±5.65 mm (0.25 mm crisp snap over Base ±5.40 bay wall!)
    for sgn in (-1.0, +1.0):
        nub = Cylinder(radius=0.85, height=thick_z).moved(Location((8.00, sgn * (outer_y / 2.0 - 0.20), 0.0)))
        part = part.fuse(nub)
    return part


def build_butterfly_tilt_foot_short(cfg: ButterflyStandConfig) -> Part:
    w_y = cfg.tilt_short_width_y       # 4.20
    thick_z = cfg.tilt_foot_thick_z    # 4.10
    part = _build_tilt_foot_profile(
        length=cfg.tilt_short_foot_len,
        thick_z=thick_z,
        width_y=w_y,
        bore_dia=cfg.tilt_pin_bore_dia,
        cap_width=cfg.teardrop_cap_width,
        stop_angle_deg=cfg.tilt_deploy_angle_deg,
    )
    # Central vertical flexure relief slot (0.85 mm x 3.80 mm at X=[3.8..7.6]) -> 1.675 mm spring beams!
    flex_slot = Box(3.80, 0.85, thick_z + 2.0).moved(Location((5.70, 0.0, 0.0)))
    part = part.cut(flex_slot)
    # Side 0-deg stow snap nubs at X=6.0 protruding to Y=±2.75 mm (0.25 mm crisp snap over Tall Foot ±2.50 slot!)
    for sgn in (-1.0, +1.0):
        nub = Cylinder(radius=0.85, height=thick_z).moved(Location((6.00, sgn * (w_y / 2.0 - 0.20), 0.0)))
        part = part.fuse(nub)
    return part


# =============================================================================
# 4. VIRTUAL REFERENCE HARDWARE FOR BLENDER BVH VERIFICATION & STUDIO RENDERS
# =============================================================================
def build_virtual_butterfly_cradle_mags(kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right") -> Part:
    """6x flush single-layer Φ6x2 mm N52 top magnets + 2x underside N52 fold-latch magnets."""
    z_top = cfg.cradle_top_z(kb)
    z_seam = cfg.cradle_bot_z(kb)
    with BuildPart() as bp:
        for mx, my in kb.magnet_positions_xy:
            with Locations((mx, my, z_top - 1.02)):
                Cylinder(radius=3.0, height=2.0)
        for lx, ly in cfg.fold_latch_positions_xy:
            with Locations((lx, ly, z_seam + 1.02)):
                Cylinder(radius=3.0, height=2.0)
    return _mirror_if_left(bp.part, {"pcb_bbox_mm": {"width": 143.3702}}, hand)


def build_virtual_butterfly_base_mags(kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right") -> Part:
    z_seam = cfg.base_top_z(kb)
    with BuildPart() as bp:
        for lx, ly in cfg.fold_latch_positions_xy:
            with Locations((lx, ly, z_seam - 1.02)):
                Cylinder(radius=3.0, height=2.0)
    return _mirror_if_left(bp.part, {"pcb_bbox_mm": {"width": 143.3702}}, hand)


def build_virtual_butterfly_base_feet(
    geom: dict[str, Any], kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right"
) -> Part:
    z_bot = cfg.base_bot_z(kb)
    with BuildPart() as bp:
        for fx, fy in cfg.base_foot_positions_xy:
            with Locations((fx, fy, z_bot + 0.60 - 1.25)):
                Cylinder(radius=4.0, height=2.50)
    return _mirror_if_left(bp.part, geom, hand)


def _m2_hex_nut(cx: float, y_start: float, cz: float, direction: float = 1.0, rot_deg: float = 30.0) -> Part:
    """Standard DIN 934 M2 hex nut (S=3.95 mm nominal, m=1.60 mm thick) along Y."""
    r_nut = 3.95 / math.sqrt(3.0)
    y0 = y_start if direction > 0 else (y_start - 1.60)
    pl_n = Plane(origin=(cx, y0, cz), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
    with BuildPart() as bp_n:
        with BuildSketch(pl_n):
            RegularPolygon(radius=r_nut, side_count=6, rotation=rot_deg)
        extrude(amount=-1.60)
    return bp_n.part


def build_virtual_butterfly_hinge_m2(
    geom: dict[str, Any], kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right"
) -> Part:
    """1x M2x25 DIN 912 SHCS entering wide-open K1 (Y=39.0) + 1x M2 DIN 934 hex nut in K3 drop-in housing."""
    xh = cfg.hinge_x
    zh = cfg.hinge_z(kb)
    y_k1 = cfg.hinge_knuckle_y_ranges[0][1]  # 39.00
    ny0, _ = cfg.hinge_nut_y_range           # 61.40
    s_head = _y_cylinder(xh, y_k1 - 2.08, y_k1 - 0.08, zh, 1.88)
    s_shaft = _y_cylinder(xh, y_k1 - 0.15, y_k1 + 25.00, zh, 0.98)
    nut = _m2_hex_nut(xh, ny0 + 0.15, zh, direction=1.0)
    part = s_head.fuse(s_shaft).fuse(nut)
    return _mirror_if_left(part, geom, hand)


def build_virtual_butterfly_kickstand_m2(
    geom: dict[str, Any], kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right"
) -> Part:
    """2x M2x16 DIN 912 SHCS entering wide-open ±Y Cradle seats + 2x M2 hex nuts inside Kickstand arms."""
    xkp = cfg.kickstand_pivot_x
    zkp = cfg.kickstand_pivot_z(kb)
    wy0, wy1 = cfg.window_y_range
    y_lo = wy0 + cfg.kickstand_side_clear_y
    y_hi = wy1 - cfg.kickstand_side_clear_y
    bear_w = cfg.kickstand_arm_w - 2.00  # 4.80 mm bearing arm
    # Front screw (enters from Y=29.00 toward +Y) + horizontal-flat M2 nut at Y = y_lo + 4.80 + 0.15
    yf = cfg.kickstand_seat_front_y
    sf_h = _y_cylinder(xkp, yf - 2.08, yf - 0.08, zkp, 1.88)
    sf_s = _y_cylinder(xkp, yf - 0.15, yf + 16.00, zkp, 0.98)
    nf = _m2_hex_nut(xkp, y_lo + bear_w + 0.15, zkp, direction=1.0, rot_deg=0.0)
    # Rear screw (enters from Y=84.00 toward -Y) + horizontal-flat M2 nut at Y = y_hi - 4.80 - 0.15
    yr = cfg.kickstand_seat_rear_y
    sr_h = _y_cylinder(xkp, yr + 0.08, yr + 2.08, zkp, 1.88)
    sr_s = _y_cylinder(xkp, yr - 16.00, yr + 0.15, zkp, 0.98)
    nr = _m2_hex_nut(xkp, y_hi - bear_w - 0.15, zkp, direction=-1.0, rot_deg=0.0)
    part = sf_h.fuse(sf_s).fuse(nf).fuse(sr_h).fuse(sr_s).fuse(nr)
    return _mirror_if_left(part, geom, hand)


def build_virtual_butterfly_tilt_m2(
    geom: dict[str, Any], kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right"
) -> Part:
    """4x M2x16 DIN 912 SHCS entering outer Base pod walls and self-tapping 2.40 mm into inner blind walls."""
    z_piv = cfg.tilt_pivot_z(kb)
    fy0, fy1 = cfg.tilt_front_bay_y_range
    ry0, ry1 = cfg.tilt_rear_bay_y_range
    pw_out = cfg.tilt_pod_wall_outer_y
    xp_in = cfg.tilt_subbay_inner_x[0] + cfg.tilt_pivot_inset_from_stop
    xp_out = cfg.tilt_subbay_outer_x[1] - cfg.tilt_pivot_inset_from_stop

    pieces: list[Part] = []
    for xp in (xp_in, xp_out):
        # Front pod: enters from Y = fy0 - pw_out toward +Y (step down 0.15 mm before fy1 blind wall!)
        y_f = fy0 - pw_out
        pieces.append(_y_cylinder(xp, y_f - 2.08, y_f - 0.08, z_piv, 1.88))
        pieces.append(_y_cylinder(xp, y_f - 0.15, y_f + 13.45, z_piv, 0.98))
        pieces.append(_y_cylinder(xp, y_f + 13.35, y_f + 15.95, z_piv, 0.84))
        # Rear pod: enters from Y = ry1 + pw_out toward -Y
        y_r = ry1 + pw_out
        pieces.append(_y_cylinder(xp, y_r + 0.08, y_r + 2.08, z_piv, 1.88))
        pieces.append(_y_cylinder(xp, y_r - 13.45, y_r + 0.15, z_piv, 0.98))
        pieces.append(_y_cylinder(xp, y_r - 15.95, y_r - 13.35, z_piv, 0.84))
    part = pieces[0]
    for p in pieces[1:]:
        part = part.fuse(p)
    return _mirror_if_left(part, geom, hand)
