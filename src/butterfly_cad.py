"""Parametric build123d CAD generators for the Butterfly Dual-Axis Exoskeleton
Magnetic Foldable Stand for the Sofle RGB v2.1 enclosure.

Features:
  - Reinforced 7.00 mm Top Spider Cradle (zero-counterbore OD 6.80 mm hinge knuckles,
    7-layer solid nut roof, gusseted 7.5 x 2.6 mm staggered pinky catch-lips, 4-wall 7.5 mm
    closed-triangle aerospace struts, all 6 Φ6x2 magnets clearing 4 corner silicone feet).
  - Reinforced 5.80 mm Dual-Axis Twin-Rail Skeleton Base (18x stiffer under ratchet notches,
    4 clean through-bay Tilt Foot Pods embedded directly in front & rear wing booms).
  - Universal compact 2-stage nested flip-out Tilt Feet (15.56 mm ±10° tall U-yoke +
    10.14 mm ±5° short nested leg, locking at 95° outward-splayed positive hard stop).
"""

from __future__ import annotations

import math
from typing import Any

from build123d import (
    Box,
    BuildPart,
    BuildSketch,
    Circle,
    Cylinder,
    Face,
    Kind,
    Location,
    Locations,
    Part,
    Plane,
    Polygon,
    RectangleRounded,
    SlotCenterToCenter,
    extrude,
    mirror,
    offset,
)

from src.butterfly_config import ButterflyStandConfig
from src.config import CaseConfig
from src.outline import _as_face
from src.stand_cad import _build_tilt_foot_profile, _y_cylinder, _y_knuckle_with_web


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
# 1. REINFORCED AEROSPACE SPIDER CRADLE (7.00 mm thick, hits ALL 6 magnets!)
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
    z_bot = cfg.cradle_bot_z(kb)     # -19.80
    xh = cfg.hinge_x                 # 151.00
    zh = cfg.hinge_z(kb)             # -16.40
    r_k = cfg.hinge_knuckle_od / 2.0 # 3.40 (Z = -19.80..-13.00, 100% flush with bed!)

    m1, m2, m3, m4, m5, m6 = kb.magnet_positions_xy
    fl = cfg.fold_latch_xy           # (19.0, 31.5)
    w = cfg.truss_arm_width          # 7.50 (4 full perimeters solid core!)
    rb = cfg.magnet_boss_radius      # 5.10

    hub_fr = (81.0, 32.2)
    hub_rr = (81.0, 80.8)
    sp_top = (142.8, 90.0)           # X_max = 146.4 < 147.6 -> 1.20 mm clear of Base OD 6.8 pedestals!
    sp_mid = (142.8, 65.0)
    sp_bot = (142.8, 40.0)

    pieces: list[Face] = [
        *[_circle_face(m, rb) for m in (m1, m2, m3, m4, m5, m6)],
        _circle_face(fl, 5.00),
        # Central kickstand window collar (window X=[27,80], Y=[36,77])
        _capsule_face((25.0, 32.2), hub_fr, 8.0),
        _capsule_face((25.0, 80.8), hub_rr, 8.0),
        _capsule_face((23.8, 32.2), (23.8, 80.8), 6.8),
        _capsule_face((83.2, 32.2), (83.2, 80.8), 7.2),
        # Outer pinky spine (X_max = 142.8 + 3.6 = 146.4 < 151.0 - 3.4 = 147.6!)
        _capsule_face((142.8, 40.5), (142.8, 90.5), 7.2),
        # Fully triangulated closed-truss swept wings (zero lone cantilevers!)
        _capsule_face(m6, m1, w),
        _capsule_face(m1, m2, w),
        _capsule_face(m2, sp_top, w),
        _capsule_face(m2, m3, w * 0.94),
        _capsule_face(m3, sp_mid, w),
        _capsule_face(m3, m4, w * 0.94),
        _capsule_face(m4, sp_bot, w),
        _capsule_face(m5, m6, w * 1.05),
        _capsule_face(m5, (64.0, 32.2), w),         # closed lower triangle chord!
        _capsule_face(hub_fr, m4, w),
        _capsule_face(hub_rr, m1, w * 0.94),
        _capsule_face(hub_rr, m2, w * 0.90),
        _capsule_face((83.2, 58.0), m3, w * 0.94),
    ]

    truss_face = _organic_blend(pieces, cfg.truss_blend_radius)
    body = extrude(truss_face.moved(Location((0.0, 0.0, z_bot))), amount=z_top - z_bot)

    # 2. Cut crisp kickstand through-window (X=[27.0, 80.0], Y=[36.0, 77.0])
    wx0, wx1 = cfg.window_x_range
    wy0, wy1 = cfg.window_y_range
    with BuildPart() as bp_win:
        with BuildSketch(Plane.XY.offset(z_bot - 1.0)):
            with Locations(((wx0 + wx1) / 2.0, (wy0 + wy1) / 2.0)):
                RectangleRounded(wx1 - wx0, wy1 - wy0, cfg.window_corner_r)
        extrude(amount=(z_top - z_bot) + 2.0)
    body = body.cut(bp_win.part)

    # 3. Fuse Cradle's beefy OD 6.80 mm outer hinge knuckles K2 & K4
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
                z_web_top=zh + r_k,  # -13.00 (0.20 mm clear below KB & top-to-top dock!)
            )
            body = body.fuse(kn)

    # Clear Base's K1, K3, K5 knuckles + outer M3 screw heads (Y=43.5..52.0 & 78.0..86.5)!
    r_clear = r_k + cfg.hinge_radial_clearance
    gap = cfg.hinge_axial_gap
    clear_ranges = [
        (43.50, 52.00 + gap),       # K1 + external M3 head clearance
        (59.00 - gap, 71.00 + gap), # K3 reinforced nut housing
        (78.00 - gap, 86.50),       # K5 + external M3 head clearance
    ]
    for y0, y1 in clear_ranges:
        body = body.cut(_y_cylinder(xh, y0, y1, zh, r_clear))
        ped_c = Box(2.0 * r_clear, y1 - y0, (zh - z_bot) + 2.0).moved(
            Location((xh, (y0 + y1) / 2.0, (z_bot - 1.0 + zh) / 2.0))
        )
        body = body.cut(ped_c)

    # Drill continuous coaxial Φ3.35 mm hinge bore through K2 & K4
    body = body.cut(_y_cylinder(xh, 42.0, 88.0, zh, cfg.hinge_bore_dia / 2.0))

    # 4. Fuse Reinforced Gusseted Staggered Outer Pinky Anti-Slip Catch-Lips
    lip_ranges = cfg.catch_lip_right_y_ranges if hand == "right" else cfg.catch_lip_left_y_ranges
    x_ib = cfg.catch_lip_x_inner_bot   # 149.80
    x_it = cfg.catch_lip_x_inner_top   # 151.50
    x_out = cfg.catch_lip_x_outer      # 154.00
    z_lip_top = z_top + cfg.catch_lip_height  # -10.60
    if hand == "left":
        tab_f = extrude(_capsule_face((142.8, 41.0), (148.5, 31.8), 6.2).moved(Location((0, 0, z_bot))), amount=z_top - z_bot)
        tab_r = extrude(_capsule_face((142.8, 90.0), (148.5, 98.2), 6.2).moved(Location((0, 0, z_bot))), amount=z_top - z_bot)
        body = body.fuse(tab_f).fuse(tab_r)
    for ly0, ly1 in lip_ranges:
        pl_lip = Plane(origin=(0.0, ly0, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        x_root = 142.8 if hand == "right" else 147.0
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

    # 5. Kickstand internal coaxial pivot sockets + underside M3 nut traps (7-layer 1.38 mm roof!)
    xkp = cfg.kickstand_pivot_x
    zkp = cfg.kickstand_pivot_z(kb)  # -17.00
    sock_d = cfg.kickstand_wall_socket_depth
    r_kp = cfg.kickstand_pin_bore_dia / 2.0
    body = body.cut(_y_cylinder(xkp, wy0 - sock_d, wy0 + 1.0, zkp, r_kp))
    body = body.cut(_y_cylinder(xkp, wy1 - 1.0, wy1 + sock_d, zkp, r_kp))

    nut_w = cfg.m3_nut_flats
    nut_t = cfg.m3_nut_thick
    nut_top_z = zkp + nut_w / 2.0  # -17.00 + 2.825 = -14.175 -> 1.375 mm solid roof!
    nut_h = nut_top_z - (z_bot - 0.5)
    nut_mid_z = (z_bot - 0.5 + nut_top_z) / 2.0
    with BuildPart() as bp_knuts:
        for ny in (wy0 - cfg.kickstand_nut_offset_y, wy1 + cfg.kickstand_nut_offset_y):
            with Locations((xkp, ny, nut_mid_z)):
                Box(nut_w, nut_t, nut_h)
    body = body.cut(bp_knuts.part)

    # 6. Top-opening 6x Φ6.2x2.15 mm magnet pockets + Φ2.2 underside knockout holes
    with BuildPart() as bp_mags:
        for mx, my in kb.magnet_positions_xy:
            with Locations((mx, my, z_top - cfg.magnet_pocket_depth / 2.0 + 0.1)):
                Cylinder(radius=cfg.magnet_pocket_dia / 2.0, height=cfg.magnet_pocket_depth + 0.2)
            with Locations((mx, my, (z_bot + z_top) / 2.0)):
                Cylinder(radius=cfg.magnet_knockout_dia / 2.0, height=(z_top - z_bot) + 1.0)
    body = body.cut(bp_mags.part)

    # 7. Underside fold-retention magnet pocket at (19.0, 31.5)
    with BuildPart() as bp_latch:
        with Locations((fl[0], fl[1], z_bot + cfg.fold_latch_pocket_depth / 2.0 - 0.1)):
            Cylinder(radius=cfg.magnet_pocket_dia / 2.0, height=cfg.fold_latch_pocket_depth + 0.2)
    body = body.cut(bp_latch.part)

    return _mirror_if_left(body, geom, hand)


# =============================================================================
# 2. REINFORCED DUAL-AXIS TWIN-RAIL SKELETON BASE (5.80 mm thick + 4 Tilt Pods!)
# =============================================================================
def build_butterfly_base(
    geom: dict[str, Any],
    kb: CaseConfig,
    cfg: ButterflyStandConfig,
    hand: str = "right",
) -> Part:
    """Reinforced 5.80 mm Dual-Axis Butterfly Skeleton Base (Z = -25.60 .. -19.80 mm).

    Combines:
      - 18x stiffer twin narrow ratchet rails (4.20 mm solid floor below every notch!).
      - 4 embedded clean through-bay Tilt Foot Pods integrated directly into the front
        (Negative Tilt -5/-10°) and rear (Positive Tilt +5/+10°) structural wing booms.
      - Zero-counterbore beefy OD 6.80 mm hinge knuckles (1.73 mm solid radial wall).
      - Fully closed triangulated aerospace silhouette with ZERO lone cantilevered arms.
    """
    if hand not in ("right", "left"):
        raise ValueError(f"hand must be 'right' or 'left', got {hand!r}")

    z_top = cfg.base_top_z(kb)       # -19.80
    z_bot = cfg.base_bot_z(kb)       # -25.60
    z_piv = cfg.tilt_pivot_z(kb)     # -22.70
    xh = cfg.hinge_x                 # 151.00
    zh = cfg.hinge_z(kb)             # -16.40
    r_k = cfg.hinge_knuckle_od / 2.0 # 3.40

    f1, f2, f3, f4 = cfg.base_foot_positions_xy  # (42,88), (135,88), (135,36), (20,15)
    fl = cfg.fold_latch_xy           # (19.0, 31.5)
    rf0, rf1 = cfg.ratchet_rail_front_y  # (36.0, 45.5) -> cy=40.75, w=9.5
    rr0, rr1 = cfg.ratchet_rail_rear_y   # (67.5, 77.0) -> cy=72.25, w=9.5
    rf_cy = (rf0 + rf1) / 2.0
    rr_cy = (rr0 + rr1) / 2.0
    rail_w = rf1 - rf0

    fy0, fy1 = cfg.tilt_front_bay_y_range   # (20.5, 32.5)
    ry0, ry1 = cfg.tilt_rear_bay_y_range    # (80.5, 92.5)
    pw = cfg.tilt_pod_wall_y                # 3.50 -> front pod Y=[17.0, 36.0], rear pod Y=[77.0, 96.0]
    in_x0, in_x1 = cfg.tilt_subbay_inner_x  # (54.0, 76.0)
    out_x0, out_x1 = cfg.tilt_subbay_outer_x # (98.0, 120.0)
    arm_w = 7.20

    pieces: list[Face] = [
        # 4 desk silicone-foot pads
        *[_circle_face(f, 5.80) for f in (f1, f2, f3, f4)],
        _circle_face(fl, 5.00),
        # Twin parallel deep-section ratchet rails (open center Y=[45.5, 67.5]!)
        _capsule_face((31.0, rf_cy), (74.0, rf_cy), rail_w),
        _capsule_face((31.0, rr_cy), (74.0, rr_cy), rail_w),
        # Front & Rear Structural Tilt Pod Booms (housing the 4 clean through-bays!)
        _rect_face(in_x0 - 4.0, in_x1 + 4.0, fy0 - pw, fy1 + pw, 3.0),   # Front-Inner Pod
        _rect_face(out_x0 - 4.0, out_x1 + 4.0, fy0 - pw, fy1 + pw, 3.0), # Front-Outer Pod
        _rect_face(in_x0 - 4.0, in_x1 + 4.0, ry0 - pw, ry1 + pw, 3.0),   # Rear-Inner Pod
        _rect_face(out_x0 - 4.0, out_x1 + 4.0, ry0 - pw, ry1 + pw, 3.0), # Rear-Outer Pod
        # Sweeping boom bridges linking Inner & Outer Tilt Pods!
        _capsule_face((in_x1 + 2.0, (fy0 + fy1) / 2.0), (out_x0 - 2.0, (fy0 + fy1) / 2.0), 8.0),
        _capsule_face((in_x1 + 2.0, (ry0 + ry1) / 2.0), (out_x0 - 2.0, (ry0 + ry1) / 2.0), 8.0),
        # Outer pinky hinge spine
        _capsule_face((143.5, 42.0), (143.5, 86.0), 9.0),
        # Triangulated aerospace wing struts connecting all pods, feet, rails & hinge spine!
        _capsule_face((out_x1 + 1.0, (fy0 + fy1) / 2.0), f3, arm_w),
        _capsule_face((out_x1 + 1.0, (ry0 + ry1) / 2.0), f2, arm_w),
        _capsule_face(f3, (143.5, 46.0), arm_w),
        _capsule_face(f2, (143.5, 82.0), arm_w),
        _capsule_face((74.0, rf_cy), (143.5, 65.0), arm_w * 0.90),       # diagonal to K3!
        _capsule_face((74.0, rr_cy), (143.5, 65.0), arm_w * 0.90),       # diagonal to K3!
        _capsule_face((31.0, rf_cy), fl, arm_w * 1.05),
        _capsule_face(fl, f4, arm_w * 1.10),
        _capsule_face(f4, (in_x0, (fy0 + fy1) / 2.0), arm_w * 1.10),     # CLOSED lower boom F4 -> Front-Inner Pod!
        _capsule_face((31.0, rr_cy), f1, arm_w),
        _capsule_face(f1, (in_x0, (ry0 + ry1) / 2.0), arm_w),            # CLOSED upper boom F1 -> Rear-Inner Pod!
        _capsule_face((31.0, rf_cy), (31.0, rr_cy), arm_w),              # inner rail tie bar!
    ]

    base_face = _organic_blend(pieces, cfg.truss_blend_radius)
    body = extrude(base_face.moved(Location((0.0, 0.0, z_bot))), amount=z_top - z_bot)

    # 2. Fuse Base's zero-counterbore beefy OD 6.80 mm outer hinge knuckles K1, K3, K5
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
                z_web_top=zh + r_k,   # -13.00
                z_bridge_top=z_top,   # -19.80 (strictly inside Base!)
            )
            body = body.fuse(kn)

    # Clear Cradle's K2 & K4 knuckles cleanly
    r_clear = r_k + cfg.hinge_radial_clearance
    gap = cfg.hinge_axial_gap
    for owner, y0, y1 in cfg.hinge_knuckle_y_ranges:
        if owner == "cradle":
            body = body.cut(_y_cylinder(xh, y0 - gap, y1 + gap, zh, r_clear))

    # Continuous Φ3.35 mm bore (NO thin-walled counterbore on K1/K5!) + 2x M3 nut traps in K3
    body = body.cut(_y_cylinder(xh, 42.0, 88.0, zh, cfg.hinge_bore_dia / 2.0))
    nut_w = cfg.m3_nut_flats
    nut_t = cfg.m3_nut_thick
    slot_x0 = xh - nut_w / 2.0
    slot_x1 = xh + r_k + 2.0
    with BuildPart() as bp_k3_nuts:
        for ny in cfg.hinge_nut_ys:
            with Locations(((slot_x0 + slot_x1) / 2.0, ny, zh)):
                Box(slot_x1 - slot_x0, nut_t, nut_w)
    body = body.cut(bp_k3_nuts.part)

    # 3. Cut 6 ergonomic comfort-zone ratchet notches (7°..25°) into BOTH deep rails!
    z_nb = cfg.ratchet_notch_bot_z(kb)  # -21.40 (leaves 4.20 mm solid floor!)
    d_n = cfg.ratchet_notch_depth       # 1.60
    notches = cfg.all_notch_xs(kb)
    for ry_a, ry_b in ((rf0, rf1 + 0.5), (rr0 - 0.5, rr1)):
        pl_xz = Plane(origin=(0.0, ry_a, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        for info in notches:
            nx = info["notch_x"]
            x_back = nx - cfg.ratchet_tooth_back_clear
            x_seat_end = nx + 0.75
            x_ramp_top = x_seat_end + d_n * 0.70
            with BuildPart() as bp_n:
                with BuildSketch(pl_xz):
                    Polygon(
                        (x_back, z_top + 0.40),
                        (x_back, z_nb),
                        (x_seat_end, z_nb),
                        (x_ramp_top + 0.28, z_top + 0.40),
                        align=None,
                    )
                extrude(amount=-(ry_b - ry_a))
            body = body.cut(bp_n.part)

    # 4. Cut the 4 clean through-bay Tilt Foot Pods + coaxial Φ3.35 mm pin bores!
    h_tot = (z_top - z_bot) + 2.0
    z_mid = (z_top + z_bot) / 2.0
    xp_in = in_x0 + cfg.tilt_pivot_inset_from_stop    # 56.80
    xp_out = out_x1 - cfg.tilt_pivot_inset_from_stop  # 117.20
    with BuildPart() as bp_bays:
        for y0, y1 in ((fy0, fy1), (ry0, ry1)):
            cy = (y0 + y1) / 2.0
            hy = y1 - y0
            for x0, x1 in ((in_x0, in_x1), (out_x0, out_x1)):
                with Locations(((x0 + x1) / 2.0, cy, z_mid)):
                    Box(x1 - x0, hy, h_tot)
                # Fingernail deploy notch at the free tip end of each bay
                tip_x = x1 if x0 == in_x0 else x0
                with Locations((tip_x, cy, z_bot + 1.0)):
                    Cylinder(radius=3.00, height=2.20)
    body = body.cut(bp_bays.part)

    # Uniform 18.0 mm coaxial pivot bores entering cleanly from outer front (Y=17.0) & outer rear (Y=96.0),
    # stopping 1.0 mm clear of the twin ratchet rails!
    r_tp = cfg.tilt_pin_bore_dia / 2.0
    for xp in (xp_in, xp_out):
        body = body.cut(_y_cylinder(xp, fy0 - pw - 2.0, fy1 + pw - 1.0, z_piv, r_tp))  # Y = 15.0 .. 35.0
        body = body.cut(_y_cylinder(xp, ry0 - pw + 1.0, ry1 + pw + 2.0, z_piv, r_tp))  # Y = 78.0 .. 98.0

    # 5. Fold-retention magnet pocket & 4x desk silicone foot recesses
    with BuildPart() as bp_misc:
        with Locations((fl[0], fl[1], z_top - cfg.fold_latch_pocket_depth / 2.0 + 0.1)):
            Cylinder(radius=cfg.magnet_pocket_dia / 2.0, height=cfg.fold_latch_pocket_depth + 0.2)
        for fx, fy in cfg.base_foot_positions_xy:
            with Locations((fx, fy, z_bot + cfg.base_foot_mount_depth / 2.0 - 0.1)):
                Cylinder(radius=cfg.base_foot_mount_dia / 2.0, height=cfg.base_foot_mount_depth + 0.2)
    body = body.cut(bp_misc.part)

    return _mirror_if_left(body, geom, hand)


# =============================================================================
# 3. COMPACT REINFORCED U-KICKSTAND & 2-STAGE TILT FEET (Universal parts!)
# =============================================================================
def build_butterfly_kickstand(kb: CaseConfig, cfg: ButterflyStandConfig) -> Part:
    wy0, wy1 = cfg.window_y_range
    y_lo = wy0 + cfg.kickstand_side_clear_y     # 36.70
    y_hi = wy1 - cfg.kickstand_side_clear_y     # 76.30
    arm_w = cfg.kickstand_arm_w                 # 7.40
    xkp = cfg.kickstand_pivot_x                 # 72.00
    zkp = cfg.kickstand_pivot_z(kb)             # -17.00
    z_bot = cfg.cradle_bot_z(kb) + 0.20         # -19.60
    z_top = z_bot + cfg.kickstand_thick_z       # -14.40
    x_tip = xkp - cfg.kickstand_length_x        # 30.00
    z_tip = cfg.kickstand_tip_local_z(kb)       # -18.10
    r_tip = cfg.kickstand_tip_radius            # 1.50
    r_piv_od = cfg.kickstand_thick_z / 2.0      # 2.60
    z_relief = z_bot + 2.00                     # -17.60 (clears all adjacent ratchet tooth crests!)

    def _build_arm(y0: float, y1: float) -> Part:
        pl = Plane(origin=(0.0, y0, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        with BuildPart() as bp:
            with BuildSketch(pl):
                Polygon(
                    (x_tip, z_tip),
                    (x_tip + 1.5, z_relief),
                    (xkp - 7.5, z_relief),
                    (xkp - 4.5, z_bot),
                    (xkp, z_bot),
                    (xkp, z_top),
                    (x_tip + 2.5, z_top),
                    (x_tip, z_tip + r_tip),
                    align=None,
                )
            extrude(amount=-(y1 - y0))
        arm = bp.part
        arm = arm.fuse(_y_cylinder(xkp, y0, y1, zkp, r_piv_od))
        arm = arm.fuse(_y_cylinder(x_tip, y0, y1, z_tip, r_tip))
        arm = arm.cut(Box(80.0, (y1 - y0) + 4.0, 4.0).moved(Location((52.0, (y0 + y1) / 2.0, z_bot - 2.0))))
        arm = arm.cut(Box(80.0, (y1 - y0) + 4.0, 4.0).moved(Location((52.0, (y0 + y1) / 2.0, z_top + 2.0))))
        return arm

    arm_front = _build_arm(y_lo, y_lo + arm_w)
    arm_rear = _build_arm(y_hi - arm_w, y_hi)

    tip_bar = _y_cylinder(x_tip, y_lo, y_hi, z_tip, r_tip)
    beam_h = z_top - z_relief  # 3.20 mm solid beam flush with flat print top z_top!
    with BuildPart() as bp_cross:
        with Locations((x_tip + 3.0, (y_lo + y_hi) / 2.0, z_relief + beam_h / 2.0)):
            Box(4.8, y_hi - y_lo, beam_h)
        with Locations((46.0, (y_lo + y_hi) / 2.0, z_relief + beam_h / 2.0)):
            Box(5.8, y_hi - y_lo, beam_h)
    part = arm_front.fuse(arm_rear).fuse(tip_bar).fuse(bp_cross.part)
    part = part.cut(_y_cylinder(xkp, y_lo - 1.0, y_hi + 1.0, zkp, cfg.kickstand_pin_bore_dia / 2.0))
    return part


def build_butterfly_tilt_foot_tall(cfg: ButterflyStandConfig) -> Part:
    """Compact stout Stage-2 (±10 deg) U-Yoke Tilt Foot (L = 15.56 mm, nested slot for Stage-1)."""
    outer_y = cfg.tilt_tall_outer_y   # 11.20
    cheek_y = cfg.tilt_tall_cheek_y   # 2.80
    slot_y = outer_y - 2.0 * cheek_y  # 5.60
    thick_z = cfg.tilt_foot_thick_z   # 5.00
    part = _build_tilt_foot_profile(
        length=cfg.tilt_tall_foot_len,
        thick_z=thick_z,
        width_y=outer_y,
        bore_dia=cfg.tilt_pin_bore_dia,
        stop_angle_deg=cfg.tilt_deploy_angle_deg,
    )
    slot_x0 = -4.0
    slot_x1 = cfg.tilt_short_foot_len + 1.15  # 11.29 -> leaves 4.27 mm full-width sturdy tip pad!
    with BuildPart() as bp_slot:
        with Locations(((slot_x0 + slot_x1) / 2.0, 0.0, 0.0)):
            Box(slot_x1 - slot_x0, slot_y, thick_z + 2.0)
    return part.cut(bp_slot.part)


def build_butterfly_tilt_foot_short(cfg: ButterflyStandConfig) -> Part:
    """Compact stout Stage-1 (±5 deg) Nested Tilt Foot (L = 10.14 mm)."""
    return _build_tilt_foot_profile(
        length=cfg.tilt_short_foot_len,
        thick_z=cfg.tilt_foot_thick_z,
        width_y=cfg.tilt_short_width_y,
        bore_dia=cfg.tilt_pin_bore_dia,
        stop_angle_deg=cfg.tilt_deploy_angle_deg,
    )


# =============================================================================
# 4. VIRTUAL REFERENCE HARDWARE FOR BLENDER VERIFICATION & RENDERING
# =============================================================================
def build_virtual_butterfly_cradle_mags(kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right") -> Part:
    z_top = cfg.cradle_top_z(kb)
    z_seam = cfg.cradle_bot_z(kb)
    flx, fly = cfg.fold_latch_xy
    with BuildPart() as bp:
        for mx, my in kb.magnet_positions_xy:
            with Locations((mx, my, z_top - 0.15 - 1.0)):
                Cylinder(radius=3.0, height=2.0)
        with Locations((flx, fly, z_seam + 1.05)):
            Cylinder(radius=3.0, height=2.0)
    return _mirror_if_left(bp.part, {"pcb_bbox_mm": {"width": 143.3702}}, hand)


def build_virtual_butterfly_base_mags(kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right") -> Part:
    z_seam = cfg.base_top_z(kb)
    flx, fly = cfg.fold_latch_xy
    with BuildPart() as bp:
        with Locations((flx, fly, z_seam - 1.05)):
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


def build_virtual_butterfly_hinge_m3(
    geom: dict[str, Any], kb: CaseConfig, cfg: ButterflyStandConfig, hand: str = "right"
) -> Part:
    """2x M3x16 socket-head cap screws seated on K1/K5 flat outer faces + 2x M3 hex nuts in K3."""
    xh = cfg.hinge_x
    zh = cfg.hinge_z(kb)
    y_k1 = cfg.hinge_knuckle_y_ranges[0][1]   # 46.80
    y_k5 = cfg.hinge_knuckle_y_ranges[-1][2]  # 83.20
    # Heads sit cleanly outside K1 & K5 (0.08 mm clearance from flat knuckle face!)
    s1_head = _y_cylinder(xh, y_k1 - 2.60, y_k1 - 0.08, zh, 2.70)
    s1_shaft = _y_cylinder(xh, y_k1 - 0.15, y_k1 + 16.0, zh, 1.48)
    s2_head = _y_cylinder(xh, y_k5 + 0.08, y_k5 + 2.60, zh, 2.70)
    s2_shaft = _y_cylinder(xh, y_k5 - 16.0, y_k5 + 0.15, zh, 1.48)
    part = s1_head.fuse(s1_shaft).fuse(s2_head).fuse(s2_shaft)
    for ny in cfg.hinge_nut_ys:
        part = part.fuse(Box(5.40, 2.35, 5.40).moved(Location((xh, ny, zh))))
    return _mirror_if_left(part, geom, hand)
