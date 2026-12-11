"""Parametric Bottom Plate with FDM-safe curved lower hull (<=40.1 deg <= 45 deg),
roomy below-PCB hotswap relief (Z=-5.20), expanded 406080 (85x62x5.20mm) battery bay,
deep underside MX1.25 2P battery socket & top-edge ON/OFF switch pocket + wide wire channel,
45-deg support-free captive recessed RSW1 Reset plunger cavity & printable plunger
(`build_reset_button`), 4x M2x12mm brass standoff recessed seats + countersunk through-holes,
6x HIDDEN internal Φ6×2mm magnet pockets with smooth closed 0.70mm exterior skin & radial
pry-notches, matching USB-C lower rim notch, and 4x true-corner asymmetric displaced
semicircular silicone feet + avoidance dimples.
"""

from __future__ import annotations

import math
from typing import Any

from build123d import (
    Axis,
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
    RectangleRounded,
    chamfer,
    extrude,
    mirror,
    offset,
)

from src.config import CaseConfig
from src.outline import (
    build_curved_hull,
    build_outer_shell_face,
    build_pcb_pocket_face,
)


def _extrude_face_z(face: Face, z0: float, z1: float) -> Part:
    h = z1 - z0
    if h <= 0:
        raise ValueError(f"Invalid extrude height: z0={z0}, z1={z1}")
    return extrude(face.moved(Location((0.0, 0.0, z0))), amount=h)


def build_bottom_plate(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Build Right or Left bottom plate (v4) matching all real teardown & PCB underside photos.

    When `hand == 'left'`, the symmetric body, 406080 battery bay, MX1.25 pocket, inner-side
    RSW1 Reset cutout, hidden internal magnets, M2x12 brass standoff seats, and USB-C lower
    notch are mirrored across X = W/2, while the foot-mount (spot_A/spot_B) and mating
    avoidance dimple roles are SWAPPED so flipping Left upside-down back-to-back onto Right
    lands every protruding foot cleanly inside the opposite half's deep avoidance dimple!
    """
    if hand not in ("right", "left"):
        raise ValueError(f"hand must be 'right' or 'left', got {hand}")

    outer_face = build_outer_shell_face(geom, cfg)
    pcb_pocket = build_pcb_pocket_face(geom, cfg)

    z_bot = cfg.bottom_outer_z        # -12.80
    z_split = cfg.bottom_split_z      # -4.80
    z_bat_bot = cfg.battery_bottom_z  # -10.40
    z_bat_top = cfg.battery_top_z     # -5.20
    z_seat = cfg.standoff_bottom_z    # -8.50 (flat seat for M2x12 brass standoffs)

    # 1. Pronounced FDM-safe curved lower outer hull (z_bot .. z_split, ΔZ = 8.00 mm):
    #    Uses parameter-locked analytical inward normals (n_samples=180 matching top_shell's
    #    waist seam to 0.000 mm!), tapering 4.10 mm inward with p=1.45 so Layer 2 (0.20 mm)
    #    step-out on the build plate stays <= 0.168 mm (max overhang <= 40.1 deg <= 45 deg!).
    body = build_curved_hull(
        outer_face=outer_face,
        z_start=z_bot,
        z_end=z_split,
        inset_start=cfg.bottom_bevel_inset,
        inset_end=0.0,
        exponent=cfg.bottom_bevel_exponent,
        tangent_at="end",
        n_steps=10,
        n_samples=180,
        profile="power",
    )

    # Only apply bottom rim chamfer if explicitly > 0 (disabled in v4.1 so Layer 2 stays <= 40.1 deg!)
    if cfg.bottom_edge_chamfer > 1e-4:
        bot_edges = body.edges().filter_by_position(Axis.Z, z_bot - 0.05, z_bot + 0.05)
        try:
            body = chamfer(bot_edges, length=cfg.bottom_edge_chamfer)
        except Exception:
            pass

    # 2. Internal locating lip rising from z_split up to z_split + bottom_lip_height (-3.80 mm),
    # nesting neatly inside the top shell's PCB pocket (with 0.25mm clearance) without touching
    # PCB bottom (-1.60mm) or enlarged 2.35mm hotswap+solder pins (-3.95mm)!
    lip_outer = offset(pcb_pocket, amount=-cfg.bottom_lip_clearance, kind=Kind.ARC)
    lip_inner = offset(lip_outer, amount=-1.35, kind=Kind.ARC)
    lip_ring = _extrude_face_z(lip_outer, z_split - 0.5, z_split + cfg.bottom_lip_height).cut(
        _extrude_face_z(lip_inner, z_split - 1.0, z_split + cfg.bottom_lip_height + 1.0)
    )
    body = body.fuse(lip_ring)

    # 3. Cut upgraded 406080 (82x62x5.20 mm) battery bay, deep underside MX1.25 2P battery
    #    socket + top-edge ON/OFF switch pocket, and connecting battery wire channel!
    bx, by = cfg.battery_center_xy
    mx0, mx1 = cfg.mx125_pocket_x_range
    my0, my1 = cfg.mx125_pocket_y_range
    z_mx_bot = cfg.mx125_pocket_bottom_z  # -8.60 mm (1.80 mm solid wall above C1 dimple -10.40!)
    wx0, wx1 = cfg.battery_wire_channel_x_range
    wy0, wy1 = cfg.battery_wire_channel_y_range
    with BuildPart() as bp_bat:
        # 406080 / 405080 (2500-3000mAh) battery bay (Z = -10.40 .. z_split + 2.0)
        with Locations((bx, by, (z_bat_bot + z_split + 2.0) / 2.0)):
            Box(cfg.battery_bay_len, cfg.battery_bay_wid, z_split + 2.0 - z_bat_bot)
        # Deep underside MX1.25 2P socket (18.4, 98.5) + top-edge ON/OFF switch (18.4, 107.0) pocket
        with Locations(((mx0 + mx1) / 2.0, (my0 + my1) / 2.0, (z_mx_bot + z_split + 2.0) / 2.0)):
            Box(mx1 - mx0, my1 - my0, (z_split + 2.0) - z_mx_bot)
        # Generous wire channel linking MX1.25 pocket directly into 406080 battery bay
        with Locations(((wx0 + wx1) / 2.0, (wy0 + wy1) / 2.0, (z_mx_bot + z_split + 2.0) / 2.0)):
            Box(wx1 - wx0, wy1 - wy0, (z_split + 2.0) - z_mx_bot)
    body = body.cut(bp_bat.part)

    # Relieve the entire hotswap socket interior down to battery_top_z (-5.20 mm)
    # so realistic 2.35 mm Kailh hotswap + solder pins (-3.95 mm) have >= 1.25 mm clearance!
    hs_relief_face = offset(lip_inner, amount=-0.8, kind=Kind.ARC)
    hs_relief = _extrude_face_z(hs_relief_face, z_bat_top, z_split + 1.0)
    body = body.cut(hs_relief)

    # 4. Cut 4x M2x12mm brass standoff recessed sockets (down to flat seat Z = -8.50 mm)
    #    + bottom M2x6 countersunk screw through-holes at TH3, TH4, TH6, TH7!
    #    - Standoff OD 3.20 mm drops into Φ4.20 mm socket (+0.50 mm radial clearance)
    #    - 4.30 mm solid shelf (-12.80 .. -8.50) leaves 2.20 mm clamping wall above recessed countersink!
    standoff_socket_r = cfg.standoff_od / 2.0 + 0.50  # Φ4.20 mm socket for Φ3.20 mm brass standoff
    with BuildPart() as bp_standoffs_and_screws:
        for sx, sy in cfg.screw_positions_xy:
            # Upper cylindrical standoff drop-in socket (Z = z_seat .. z_split + 1.0)
            with Locations((sx, sy, (z_seat + z_split + 1.0) / 2.0)):
                Cylinder(radius=standoff_socket_r, height=(z_split + 1.0) - z_seat)
            # Through shank clearance (Φ2.30 mm) from z_bot up through flat seat
            with Locations((sx, sy, (z_bot - 1.0 + z_seat + 0.5) / 2.0)):
                Cylinder(radius=cfg.m2_screw_clearance_dia / 2.0, height=(z_seat + 0.5) - (z_bot - 1.0))
            # Cylindrical recessed head pocket + 90-deg countersink cone from z_bot upward
            with Locations((sx, sy, z_bot + 0.45)):
                Cylinder(radius=cfg.m2_countersink_dia / 2.0, height=1.10)
            with Locations((sx, sy, z_bot + 0.90 + 0.60)):
                Cone(
                    bottom_radius=cfg.m2_countersink_dia / 2.0,
                    top_radius=cfg.m2_screw_clearance_dia / 2.0,
                    height=1.20,
                )
    body = body.cut(bp_standoffs_and_screws.part)

    # 5. Cut 6x HIDDEN internal Φ6.2 × 2.15 mm magnet pockets from INSIDE bottom plate
    #    with a smooth, completely closed 0.70 mm exterior bottom skin + tiny side
    #    tweezer/fingernail removal pry-notch (matching Teardown Photo 4 `6681529b.jpg`!).
    if cfg.magnet_internal_hidden:
        z_mag_bot = cfg.magnet_bottom_z  # -12.10 mm (0.70 mm smooth closed skin below!)
        z_mag_open = z_split + 0.50      # opens cleanly upward into interior
        mag_h = z_mag_open - z_mag_bot
        # Verified optimal clear pry-notch azimuths (deg) for v4.2 M1..M6 (>=6.56 mm clear everywhere!)
        pry_dirs_deg = (0.0, 180.0, 180.0, 15.0, 135.0, 270.0)
        notch_len = cfg.magnet_pry_notch_len + cfg.magnet_dia / 2.0
        with BuildPart() as bp_mags:
            for idx, (mx, my) in enumerate(cfg.magnet_positions_xy):
                # Circular drop-in magnet pocket (opens upward, closed 0.70 mm skin underneath)
                with Locations((mx, my, (z_mag_bot + z_mag_open) / 2.0)):
                    Cylinder(radius=cfg.magnet_dia / 2.0, height=mag_h)
                # Tiny side removal pry-notch for tweezers/fingernail (Teardown Photo 4)
                deg = pry_dirs_deg[idx] if idx < len(pry_dirs_deg) else 0.0
                rad = math.radians(deg)
                r_mid = notch_len / 2.0
                nx = mx + r_mid * math.cos(rad)
                ny = my + r_mid * math.sin(rad)
                with Locations(Location((nx, ny, (z_mag_bot + z_mag_open) / 2.0), (0.0, 0.0, deg))):
                    Box(notch_len, cfg.magnet_pry_notch_w, mag_h)
        body = body.cut(bp_mags.part)
    else:
        with BuildPart() as bp_mags:
            for mx, my in cfg.magnet_positions_xy:
                with Locations((mx, my, z_bot + cfg.magnet_depth / 2.0 - 0.1)):
                    Cylinder(radius=cfg.magnet_dia / 2.0, height=cfg.magnet_depth + 0.2)
        body = body.cut(bp_mags.part)

    # 6. Cut 4 true-corner pairs of asymmetric displaced semicircular silicone foot recesses
    #    & mating avoidance dimples!
    with BuildPart() as bp_feet:
        for spot_a, spot_b in cfg.foot_pairs_xy:
            mount_xy, avoid_xy = (spot_a, spot_b) if hand == "right" else (spot_b, spot_a)
            # Shallow alignment recess for gluing the Φ8×2.5mm semicircular silicone foot
            with Locations((mount_xy[0], mount_xy[1], z_bot + cfg.foot_mount_depth / 2.0 - 0.1)):
                Cylinder(radius=cfg.foot_mount_dia / 2.0, height=cfg.foot_mount_depth + 0.2)
            # Deep mating avoidance dimple (with subtle lead-in cone at bottom face)
            with Locations((avoid_xy[0], avoid_xy[1], z_bot + cfg.foot_avoid_depth / 2.0 - 0.1)):
                Cylinder(radius=cfg.foot_avoid_dia / 2.0, height=cfg.foot_avoid_depth + 0.2)
            with Locations((avoid_xy[0], avoid_xy[1], z_bot + 0.25)):
                Cone(
                    bottom_radius=cfg.foot_avoid_dia / 2.0 + 0.50,
                    top_radius=cfg.foot_avoid_dia / 2.0,
                    height=0.50,
                )
    body = body.cut(bp_feet.part)

    # 7. v4.5 Support-free 45-deg stepped captive recessed RSW1 Reset plunger cavity
    #    at (7.90, 69.25) + inner-edge locating-lip relief (Y in [63.5, 75.5]):
    #      1) Z = -12.80 .. -11.90: 45-deg exterior finger-guide dish (Φ7.80 -> Φ6.00)
    #      2) Z = -11.90 .. -9.20 : Φ6.00 cylindrical guide bore (0.25 mm/side sliding fit)
    #      3) Z = -9.20  .. -7.60 : 45-deg internal captive retention cone (Φ6.00 -> Φ9.20)
    #      4) Z = -7.60  .. -4.80 : Φ9.20 upper flange chamber opening cleanly into interior
    rx, ry = cfg.reset_bottom_xy
    lip_ry0, lip_ry1 = cfg.reset_lip_relief_y_range
    z_dish_top = z_bot + cfg.reset_dish_depth         # -11.90 mm
    z_seat_bot = cfg.reset_seat_z_bot                 # -9.20 mm
    z_seat_top = cfg.reset_seat_z_top                 # -7.60 mm
    z_rsw_top = z_split + cfg.bottom_lip_height + 1.20  # -2.60 mm (cleanly relieves locating lip)
    r_dish = cfg.reset_dish_dia / 2.0                 # 3.90 mm
    r_bore = cfg.reset_bore_dia / 2.0                 # 3.00 mm
    r_cham = cfg.reset_chamber_dia / 2.0              # 4.60 mm
    with BuildPart() as bp_reset_bot:
        # 1) 45-deg exterior finger-guide dish (bleeds 0.10 mm below z_bot so z_bot rim is exact Φ7.80)
        dish_h = cfg.reset_dish_depth + 0.10
        with Locations((rx, ry, (z_bot - 0.10 + z_dish_top) / 2.0)):
            Cone(bottom_radius=r_dish + 0.10, top_radius=r_bore, height=dish_h)
        # 2) Φ6.00 cylindrical guide bore (Z = -11.90 .. -9.20, slight overlap to prevent coplanar seam)
        with Locations((rx, ry, (z_dish_top - 0.05 + z_seat_bot + 0.05) / 2.0)):
            Cylinder(radius=r_bore, height=(z_seat_bot - z_dish_top) + 0.10)
        # 3) 45-deg internal captive retention cone (Φ6.00 -> Φ9.20, Z = -9.20 .. -7.60)
        with Locations((rx, ry, (z_seat_bot + z_seat_top) / 2.0)):
            Cone(bottom_radius=r_bore, top_radius=r_cham, height=z_seat_top - z_seat_bot)
        # 4) Φ9.20 upper flange chamber opening cleanly into interior (Z = -7.60 .. z_split + 0.50)
        with Locations((rx, ry, (z_seat_top - 0.05 + z_split + 0.50) / 2.0)):
            Cylinder(radius=r_cham, height=(z_split + 0.50) - (z_seat_top - 0.05))
        # Inner-edge locating-lip relief so PCB + underside RSW1 drops straight down effortlessly
        with Locations((8.00, (lip_ry0 + lip_ry1) / 2.0, (z_bat_top + z_rsw_top) / 2.0)):
            Box(8.00, lip_ry1 - lip_ry0, z_rsw_top - z_bat_top)
    body = body.cut(bp_reset_bot.part)

    # 8. Matching USB-C cable-boot & top-edge ON/OFF lower rim clearance notch (Teardown Photo 4!)
    #    Right-handed Plane: z_dir=(0,-1,0) => y_dir=(0,0,+1) (+Z upward), extrude -26.0 goes +Y!
    usbc_x = cfg.usbc_center_x
    notch_z_lo = z_split - cfg.usbc_bottom_notch_depth           # -6.00 mm (4.40 mm above C1 dimple!)
    notch_z_hi = z_split + cfg.bottom_lip_height + 2.50          # -1.30 mm (clears locating lip too)
    notch_h = notch_z_hi - notch_z_lo
    usbc_plane = Plane(
        origin=(0.0, cfg.usbc_cutout_start_y, 0.0),
        x_dir=(1.0, 0.0, 0.0),
        z_dir=(0.0, -1.0, 0.0),
    )
    with BuildPart() as bp_usbc_bot:
        with BuildSketch(usbc_plane):
            with Locations((usbc_x, (notch_z_lo + notch_z_hi) / 2.0)):
                RectangleRounded(cfg.usbc_cutout_w, notch_h, 1.00)
        extrude(amount=-26.0)
    body = body.cut(bp_usbc_bot.part)

    # 9. Exact-aligned inner-wall TRRS relief bore (Y = 59.35 mm, Z = 2.50 mm, Φ10.00 mm)
    if cfg.enable_trrs_cutout:
        inner_wall_plane = Plane(origin=(2.0, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
        with BuildPart() as bp_trrs_bot:
            with BuildSketch(inner_wall_plane):
                with Locations((cfg.trrs_center_y, cfg.trrs_center_z)):
                    Circle(cfg.trrs_cutout_dia / 2.0)
            extrude(amount=14.0, both=True)
        body = body.cut(bp_trrs_bot.part)

    # 10. Mirror across X = W/2 if building Left Half
    if hand == "left":
        w = geom["pcb_bbox_mm"]["width"]
        body = mirror(body, about=Plane.YZ.offset(w / 2.0))

    return body


def build_reset_button(cfg: CaseConfig) -> Part:
    """Universal 100% support-free captive stepped Reset plunger (print 2x flat on bed Z = 0).

    Geometry (bottom-up from Z = 0.00 to Z = 7.95 mm, all slopes <= 45 deg):
      - Z = 0.00 .. 0.30 : 0.30 mm 45-deg elephant-foot bottom bevel (Φ4.90 -> Φ5.50)
      - Z = 0.30 .. 3.20 : Φ5.50 sliding shaft (0.25 mm/side clearance in Φ6.00 bore)
      - Z = 3.20 .. 4.70 : 45-deg captive flare bevel (Φ5.50 -> Φ8.50 over 1.50 mm)
      - Z = 4.70 .. 5.90 : Φ8.50 captive retention flange (1.20 mm thick)
      - Z = 5.90 .. 7.60 : Φ3.40 upper actuator stem
      - Z = 7.60 .. 7.95 : 0.35 mm 45-deg top tip bevel (Φ3.40 -> Φ2.70)

    When installed in the bottom shell at Z = -12.35 .. -4.40 mm:
      - Sits 0.45 mm recessed below bottom face (-12.80 mm) -> zero desk/dock accidental press!
      - Leaves 0.30 mm resting air gap below the 3x6x2.5 mm SMD tactile RSW1 (-4.10 mm).
    """
    r_shaft = cfg.reset_plunger_shaft_dia / 2.0    # 2.75 mm
    r_flange = cfg.reset_plunger_flange_dia / 2.0  # 4.25 mm
    r_stem = cfg.reset_plunger_stem_dia / 2.0      # 1.70 mm
    z_rest_bot = cfg.bottom_outer_z + cfg.reset_plunger_recess  # -12.35 mm
    total_h = cfg.reset_plunger_top_z - z_rest_bot              # 7.95 mm

    h_cham_bot = 0.30
    h_shaft_top = (cfg.reset_seat_z_bot + 0.05) - z_rest_bot    # 3.20 mm (-9.15 in asm)
    h_bevel = r_flange - r_shaft                                # 1.50 mm (exact 45 deg -> 4.70)
    z_flange_bot = h_shaft_top + h_bevel                        # 4.70 mm
    z_flange_top = z_flange_bot + cfg.reset_plunger_flange_h    # 5.90 mm
    h_cham_top = 0.35
    z_stem_cham_bot = total_h - h_cham_top                      # 7.60 mm

    with BuildPart() as bp:
        # 1. Bottom elephant-foot bevel (Z = 0.00 .. 0.30)
        with Locations((0.0, 0.0, h_cham_bot / 2.0)):
            Cone(bottom_radius=r_shaft - h_cham_bot, top_radius=r_shaft, height=h_cham_bot)
        # 2. Sliding shaft cylinder (Z = 0.30 .. 3.20)
        with Locations((0.0, 0.0, (h_cham_bot + h_shaft_top) / 2.0)):
            Cylinder(radius=r_shaft, height=h_shaft_top - h_cham_bot)
        # 3. 45-deg captive flare bevel (Z = 3.20 .. 4.70)
        with Locations((0.0, 0.0, (h_shaft_top + z_flange_bot) / 2.0)):
            Cone(bottom_radius=r_shaft, top_radius=r_flange, height=h_bevel)
        # 4. Captive flange cylinder (Z = 4.70 .. 5.90)
        with Locations((0.0, 0.0, (z_flange_bot + z_flange_top) / 2.0)):
            Cylinder(radius=r_flange, height=cfg.reset_plunger_flange_h)
        # 5. Upper actuator stem cylinder (Z = 5.90 .. 7.60)
        with Locations((0.0, 0.0, (z_flange_top + z_stem_cham_bot) / 2.0)):
            Cylinder(radius=r_stem, height=z_stem_cham_bot - z_flange_top)
        # 6. Top tip bevel (Z = 7.60 .. 7.95)
        with Locations((0.0, 0.0, (z_stem_cham_bot + total_h) / 2.0)):
            Cone(bottom_radius=r_stem, top_radius=r_stem - h_cham_top, height=h_cham_top)
    return bp.part
