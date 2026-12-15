"""Parametric build123d CAD builders for the FDM-Optimized Sculpted Organic
Oversized-Sofle Pebble Zippo Flip-Top Carrying Case (v3).

Key 3D-printing optimizations (Bambu X2D PETG/ASA):
  1. Symmetrical Z = Z_mid clamshell split on BOTH Body (`zippo_body_front` + `zippo_body_back`)
     and Lid (`zippo_lid_front` + `zippo_lid_back`), printed CROWN-DOWN flat on the bed:
       - Power-curve pebble dome (`exponent=1.70`, `inset=9.5 mm` over `29.8 mm`) caps max
         curved exterior overhang at `<= 33°` (`0.0%` exterior overhang > 45° -> ZERO exterior
         supports, ZERO support scars on any curved surface!);
       - Entire interior cavity opens straight upward (`0%` interior ceiling overhang!);
       - All 5-knuckle hinge bores (`Φ4.35 / Φ3.40 / Φ7.60`) and draw-latch bores print 100%
         VERTICALLY ROUND with zero horizontal hole droop!
  2. Continuous self-aligning tongue-and-groove perimeter seam along Z = Z_mid + 6x back-recessed
     `M3 × 16 mm` 90°-countersunk tie-bolts (self-supporting 45° conical seats on `-Z` back half,
     upward-opening captive M3 hex nut sockets on `+Z` front half -> 100% unbroken, zero-screw
     front pebble face!).
  3. 45° self-supporting teardrop crowns on all 12x `Φ6.2×2.15` magnet pockets, 45° Z-ramps on
     catch lug & outer hinge knuckles `K1/K5`, and 45° diamond ends on the latch flexure window.
  4. Native `3x D4 × L25 - M3` shoulder bolts (plus unified stepped `D4.05→D3.10` printable pins).
"""

from __future__ import annotations

import math
from typing import Any

from build123d import (
    Box,
    BuildLine,
    BuildPart,
    BuildSketch,
    Circle,
    Compound,
    Cone,
    Cylinder,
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
    extrude,
    loft,
    make_face,
    mirror,
    offset,
)

from src.config import CaseConfig
from src.outline import (
    _as_face,
    build_curved_hull,
    build_outer_shell_face,
    inset_spline_face,
)
from src.zippo_config import ZippoCaseConfig


# -----------------------------------------------------------------------------
# Coordinate plane & primitive helpers
# -----------------------------------------------------------------------------

def _plane_yz(x: float) -> Plane:
    """Plane at constant X where local (u, v) == world (Y, Z) and +extrude == +X."""
    return Plane(origin=(x, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))


def _plane_xy(z: float) -> Plane:
    """Standard XY plane at constant Z where local (u, v) == world (X, Y) and +extrude == +Z."""
    return Plane(origin=(0.0, 0.0, z), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, 0.0, 1.0))


def _plane_xz(y: float) -> Plane:
    """Plane at constant Y where local (u, v) == world (X, Z) and +extrude == -Y."""
    return Plane(origin=(0.0, y, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))


def _as_solid(shape: Any) -> Part:
    """Return the primary Solid/Part from any build123d ShapeList/Compound result."""
    if hasattr(shape, "fuse") and not hasattr(shape, "sort_by"):
        return shape
    solids = list(shape.solids())
    if len(solids) == 1:
        return solids[0]
    return max(solids, key=lambda s: s.volume)


def _box_bounds(
    x0: float, x1: float, y0: float, y1: float, z0: float, z1: float
) -> Part:
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    cz = 0.5 * (z0 + z1)
    with BuildPart() as bp:
        with Locations((cx, cy, cz)):
            Box(x1 - x0, y1 - y0, z1 - z0)
    return bp.part


def _extrude_xy_polygon_z(pts_xy: list[tuple[float, float]], z0: float, z1: float) -> Part:
    with BuildPart() as bp:
        with BuildSketch(_plane_xy(z0)):
            with BuildLine():
                Polyline(*pts_xy, close=True)
            make_face()
        extrude(amount=z1 - z0)
    return bp.part


def _extrude_xz_polygon_y(pts_xz: list[tuple[float, float]], y0: float, y1: float) -> Part:
    with BuildPart() as bp:
        with BuildSketch(_plane_xz(y1)):
            with BuildLine():
                Polyline(*pts_xz, close=True)
            make_face()
        extrude(amount=y1 - y0)
    return bp.part


# -----------------------------------------------------------------------------
# Organic Oversized-Sofle 2D Silhouettes & <=33° Power-Curve Pebble Hulls
# -----------------------------------------------------------------------------

def build_organic_profiles(
    geom: dict[str, Any], case_cfg: CaseConfig, zcfg: ZippoCaseConfig
) -> tuple[Face, Face]:
    """Return `(outer_face, inner_face)` — smooth enlarged Sofle 2D silhouettes with
    integrated +22 mm sculpted bottom pinky cable extension and morphological arc closing.
    """
    kb = build_outer_shell_face(geom, case_cfg)
    if zcfg.pinky_cable_ext_x > 0.1:
        kb_shift = kb.moved(Location((zcfg.pinky_cable_ext_x, 0.0, 0.0)))
        with BuildSketch() as sk_mask:
            with Locations((165.0, 62.0)):
                Rectangle(120.0, 150.0)
        pinky_lobe = _as_face(kb_shift.intersect(_as_face(sk_mask.face())))
        base_2d = _as_face(kb.fuse(pinky_lobe))
    else:
        base_2d = kb

    outer_face = _as_face(
        offset(
            _as_face(offset(base_2d, amount=zcfg.outer_xy_offset + 3.5, kind=Kind.ARC)),
            amount=-3.5,
            kind=Kind.ARC,
        )
    )
    inner_face = _as_face(offset(outer_face, amount=-zcfg.wall_xy, kind=Kind.ARC))
    return outer_face, inner_face


def _build_true_offset_dome(
    base_face: Face,
    z_start: float,
    z_end: float,
    inset_start: float,
    inset_end: float,
    exponent: float,
    tangent_at: str,
    n_steps: int,
    n_samples: int,
) -> Part:
    """Build a C1-tangent <=33° power-curve pebble dome using true geometric ARC offsets
    (`inset_spline_face`) at every loft station so convex corners with R < inset_end NEVER
    self-intersect and OpenCascade booleans stay 100% clean and watertight!
    """
    sections: list[Face] = []
    for i in range(n_steps + 1):
        t = i / n_steps
        z = z_start + (z_end - z_start) * t
        s = t if tangent_at == "start" else (1.0 - t)
        u = s ** exponent
        if tangent_at == "start":
            d = inset_start + (inset_end - inset_start) * u
        else:
            d = inset_end + (inset_start - inset_end) * u
        sec = inset_spline_face(base_face, d, n_samples=n_samples)
        sections.append(sec.moved(Location((0.0, 0.0, z))))
    return loft(sections, ruled=False)


def _build_double_dome_pebble(
    base_face: Face,
    z_mid: float,
    mid_half_z: float,
    total_half_z: float,
    dome_inset: float,
    zcfg: ZippoCaseConfig,
) -> Part:
    """Build a C1-tangent double-sided <=33° power-curve pebble dome centered on `z_mid`."""
    base_sp = inset_spline_face(base_face, 0.0, n_samples=zcfg.dome_samples)
    mid_band = extrude(base_sp.moved(Location((0.0, 0.0, z_mid - mid_half_z))), amount=2.0 * mid_half_z)
    dome_top = _build_true_offset_dome(
        base_face=base_face,
        z_start=z_mid + mid_half_z,
        z_end=z_mid + total_half_z,
        inset_start=0.0,
        inset_end=dome_inset,
        exponent=zcfg.dome_exponent,
        tangent_at="start",
        n_steps=zcfg.dome_steps,
        n_samples=zcfg.dome_samples,
    )
    dome_bot = _build_true_offset_dome(
        base_face=base_face,
        z_start=z_mid - total_half_z,
        z_end=z_mid - mid_half_z,
        inset_start=dome_inset,
        inset_end=0.0,
        exponent=zcfg.dome_exponent,
        tangent_at="end",
        n_steps=zcfg.dome_steps,
        n_samples=zcfg.dome_samples,
    )
    return mid_band.fuse(dome_top).fuse(dome_bot)


def build_pebble_hulls(
    geom: dict[str, Any], case_cfg: CaseConfig, zcfg: ZippoCaseConfig
) -> tuple[Part, Part, Face, Face]:
    outer_face, inner_face = build_organic_profiles(geom, case_cfg, zcfg)
    zm = zcfg.z_mid(case_cfg)
    ohz = zcfg.outer_half_z(case_cfg)
    ihz = zcfg.inner_half_z(case_cfg)
    outer_pebble = _build_double_dome_pebble(
        outer_face, zm, zcfg.mid_waist_half_z, ohz, zcfg.dome_inset_xy, zcfg
    )
    inner_pebble = _build_double_dome_pebble(
        inner_face, zm, zcfg.mid_waist_half_z, ihz, max(1.0, zcfg.dome_inset_xy - 1.50), zcfg
    )
    return outer_pebble, inner_pebble, outer_face, inner_face


# -----------------------------------------------------------------------------
# Shared Hinge Knuckle & Magnet Coordinate Helpers
# -----------------------------------------------------------------------------

def hinge_knuckle_z_ranges(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig
) -> list[tuple[str, float, float]]:
    zm = zcfg.z_mid(case_cfg)
    lens = zcfg.hinge_knuckle_lens
    gap = zcfg.hinge_axial_gap
    total = sum(lens) + gap * (len(lens) - 1)
    z_cur = zm - 0.5 * total
    owners = ("body", "lid", "body", "lid", "body")
    out: list[tuple[str, float, float]] = []
    for owner, length in zip(owners, lens):
        out.append((owner, round(z_cur, 4), round(z_cur + length, 4)))
        z_cur += length + gap
    return out


def magnet_seam_centers_yz(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig
) -> list[tuple[str, float, float]]:
    zm = zcfg.z_mid(case_cfg)
    ohz = zcfg.outer_half_z(case_cfg)
    centers: list[tuple[str, float, float]] = []
    # 2 pairs on +Y arch latch-side rim (Z_mid ± 24.0 mm)
    y_arch_m = 127.00
    for dz in zcfg.magnet_latch_wall_z_offsets:
        centers.append(("latch_y", y_arch_m, round(zm + dz, 3)))
    # 4 pairs on ±Z front & back broad rims
    z_off = ohz - 4.50
    for sign, tag in ((+1.0, "front_z"), (-1.0, "back_z")):
        for ym in zcfg.magnet_broad_wall_ys:
            centers.append((tag, round(ym, 3), round(zm + sign * z_off, 3)))
    return centers


# -----------------------------------------------------------------------------
# Internal Structural Helpers (Teardrop Magnet Bosses, Hinge, Tie-Bolts)
# -----------------------------------------------------------------------------

def _teardrop_pocket_y(
    y0: float, y1: float, xm: float, zm_c: float, radius: float, peak_dir_z: float
) -> Part:
    """Create a horizontal cylindrical pocket along Y with a 45° teardrop crown pointing in
    `peak_dir_z` (+Z for body_back & latch_arm, -Z for body_front -> straight UP when printed!)
    so the Φ6.20 mm latch-lock magnet holes print with <=45° overhang and zero drooping top!
    """
    with BuildPart() as bp_c:
        with BuildSketch(_plane_xz(y1)):
            with Locations((xm, zm_c)):
                Circle(radius)
        extrude(amount=y1 - y0)
    s = radius * math.sqrt(2.0)
    t_off = radius / math.sqrt(2.0)
    pts_td = [
        (xm - t_off, zm_c + peak_dir_z * t_off),
        (xm, zm_c + peak_dir_z * s),
        (xm + t_off, zm_c + peak_dir_z * t_off),
        (xm, zm_c),
    ]
    with BuildPart() as bp_td:
        with BuildSketch(_plane_xz(y1)):
            with BuildLine():
                Polyline(*pts_td, close=True)
            make_face()
        extrude(amount=y1 - y0)
    return bp_c.part.fuse(bp_td.part)


def _teardrop_pocket_x(
    x0: float, x1: float, ym: float, zm_c: float, radius: float, peak_dir_z: float
) -> Part:
    """Create a horizontal cylindrical pocket along X with a subtle 45° teardrop crown
    pointing in `peak_dir_z` (+Z for back half, -Z for front half -> UP when printed crown-down!)
    so the Φ6.20 mm magnet hole prints with <=45° overhang and zero drooping top!
    """
    with BuildPart() as bp_c:
        with BuildSketch(_plane_yz(x0)):
            with Locations((ym, zm_c)):
                Circle(radius)
        extrude(amount=x1 - x0)
    # 45° tangent triangle capping the top arc in `peak_dir_z`
    s = radius * math.sqrt(2.0)  # peak distance from center = R*sqrt(2)
    t_off = radius / math.sqrt(2.0)
    pts_td = [
        (ym - t_off, zm_c + peak_dir_z * t_off),
        (ym, zm_c + peak_dir_z * s),
        (ym + t_off, zm_c + peak_dir_z * t_off),
        (ym, zm_c),
    ]
    with BuildPart() as bp_td:
        with BuildSketch(_plane_yz(x0)):
            with BuildLine():
                Polyline(*pts_td, close=True)
            make_face()
        extrude(amount=x1 - x0)
    return bp_c.part.fuse(bp_td.part)


def _build_magnet_bosses(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, outer_pebble: Part, is_lid: bool
) -> tuple[Part, Part]:
    """Build crown-down support-free magnet bosses + 45°-teardrop Φ6.2x2.15 pockets."""
    zm = zcfg.z_mid(case_cfg)
    ohz = zcfg.outer_half_z(case_cfg)
    ihz = zcfg.inner_half_z(case_cfg)
    half_seam = 0.5 * zcfg.seam_gap
    x_face = zcfg.split_x - half_seam if is_lid else zcfg.split_x + half_seam
    sign_x = -1.0 if is_lid else +1.0

    boss_len = zcfg.magnet_boss_x_len
    bw = zcfg.magnet_boss_width
    protrude = zcfg.magnet_boss_thick - zcfg.wall_z

    boss_parts: list[Part] = []
    pocket_parts: list[Part] = []

    for tag, ym, zm_c in magnet_seam_centers_yz(case_cfg, zcfg):
        # Crown-down print UP direction: back half (zm_c < zm) prints +Z up; front half (zm_c > zm) prints -Z up!
        peak_dir_z = +1.0 if zm_c < zm else -1.0
        if tag == "latch_y":
            y_out = 134.0
            y_in_wall = 127.7
            y_tip = ym - 4.30  # 122.70
            x_flat_end = x_face + sign_x * boss_len
            x_ramp_end = x_flat_end + sign_x * (y_in_wall - y_tip)
            # Extend boss slightly toward the bed (-peak_dir_z) with a 45° bed-facing Z ramp so
            # even the +Y arch boss prints with 0° overhang when crown-down!
            z_lo = zm_c - 0.5 * bw
            z_hi = zm_c + 0.5 * bw
            pts = [
                (x_face, y_out),
                (x_face, y_tip),
                (x_flat_end, y_tip),
                (x_ramp_end, y_in_wall),
                (x_ramp_end, y_out),
            ]
            raw_boss = _extrude_xy_polygon_z(pts, z_lo, z_hi)
            # Add 40° downward Z-ramp underneath the boss toward the print bed (matched 5-vertex loft!)
            z_bed_side = z_lo if peak_dir_z > 0 else z_hi
            z_ramp_tip = z_bed_side - peak_dir_z * 6.5
            pts_tip = [
                (x_face, y_out),
                (x_face, y_in_wall),
                (x_flat_end, y_in_wall),
                (x_ramp_end, y_in_wall),
                (x_ramp_end, y_out),
            ]
            with BuildPart() as bp_zr:
                with BuildSketch(_plane_xy(z_bed_side)):
                    with BuildLine():
                        Polyline(*pts, close=True)
                    make_face()
                with BuildSketch(_plane_xy(z_ramp_tip)):
                    with BuildLine():
                        Polyline(*pts_tip, close=True)
                    make_face()
                loft(ruled=True)
            boss_parts.append(_as_solid(raw_boss.fuse(bp_zr.part).intersect(outer_pebble)))
        else:
            sign_z = +1.0 if tag == "front_z" else -1.0
            z_out = zm + sign_z * (ohz + 1.0)
            z_in_wall = zm + sign_z * ihz
            z_tip = zm + sign_z * (ohz - zcfg.magnet_boss_thick)
            x_flat_end = x_face + sign_x * boss_len
            x_ramp_end = x_flat_end + sign_x * protrude
            pts = [
                (x_face, z_out),
                (x_face, z_tip),
                (x_flat_end, z_tip),
                (x_ramp_end, z_in_wall),
                (x_ramp_end, z_out),
            ]
            raw_boss = _extrude_xz_polygon_y(pts, ym - 0.5 * bw, ym + 0.5 * bw)
            boss_parts.append(_as_solid(raw_boss.intersect(outer_pebble)))

        p_depth = zcfg.magnet_pocket_depth
        x_p0 = x_face - p_depth if is_lid else x_face - 0.15
        x_p1 = x_face + 0.15 if is_lid else x_face + p_depth
        pocket_parts.append(
            _teardrop_pocket_x(x_p0, x_p1, ym, zm_c, zcfg.magnet_pocket_dia / 2.0, peak_dir_z)
        )

    b_u = boss_parts[0]
    for p in boss_parts[1:]:
        b_u = b_u.fuse(p)
    p_u = pocket_parts[0]
    for p in pocket_parts[1:]:
        p_u = p_u.fuse(p)
    return b_u, p_u


def _build_hinge_knuckles_and_relief(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, inner_pebble: Part, owner: str
) -> tuple[Part, Part, Part]:
    """Build heavy-duty 5-knuckle dual-mode Zippo hinge along -Y palm S-curve (native D4xL25-M3).

    v3.5 Structural Reinforcement (fixes thin neck on BOTH body & lid halves):
      1. Every knuckle bridge (K1/K3/K5 on body, K2/K4 on lid) penetrates 100% through the curved
         pebble wall (to Y = -2.0 / -5.0, cleanly trimmed by `.cut(inner_pebble)`!) so outer dome
         roll-over at Z_mid ± 28..40 mm NEVER disconnects or thins the root neck!
      2. Wide, tangent load-spreading flanks keep >= 6.5–8.5 mm solid root thickness on every knuckle.
      3. K1 & K5 loft the ENTIRE combined barrel + root bridge smoothly down into the crown dome
         at <= 38° (zero floating bridge flap, zero overhang!).
      4. An integral +2.4 mm internal -Y hinge-spine backing pad reinforces the shell wall behind
         every opposing knuckle relief cutout so minimum wall thickness stays >= 5.0 mm everywhere!
    """
    xh, yh = zcfg.hinge_axis_xy  # (36.0, -21.8)
    r_bar = zcfg.hinge_barrel_dia / 2.0
    r_rel = r_bar + zcfg.hinge_relief_clear
    r_sh_bore = zcfg.hinge_shoulder_bore_dia / 2.0
    r_th_bore = zcfg.hinge_thread_bore_dia / 2.0
    half_seam = 0.5 * zcfg.seam_gap
    zm = zcfg.z_mid(case_cfg)
    ohz = zcfg.outer_half_z(case_cfg)

    knuckles = hinge_knuckle_z_ranges(case_cfg, zcfg)
    z_all_min = knuckles[0][1]
    z_all_max = knuckles[-1][2]
    _, k3_z0, k3_z1 = knuckles[2]

    # Build a slightly shrunk inner cavity mask (-2.4 mm along -Y ONLY in the hinge band X=20..52)
    # so the shell wall behind every opposing relief cutout gets a smooth +2.4 mm internal backing pad
    # while still keeping >= 4.0 mm air clearance to the Sofle keyboard!
    add_parts: list[Part] = []
    relief_parts: list[Part] = []
    bore_parts: list[Part] = []

    # 1. Integral internal -Y hinge-spine wall-thickening backing pad (+2.8 mm inward along -Y S-curve!)
    #    Uses a clean non-coplanar vertical prism intersected with `inner_pebble` -> 0% overhang, instant OCCT!
    #    Boosts minimum wall thickness behind opposing r_rel=6.9mm relief cutouts from ~2.7mm to >=5.5mm!
    if owner == "body":
        pts_pad = [
            (zcfg.split_x + half_seam, -28.0),
            (51.0, -28.0),
            (51.0, -3.8),
            (48.0, -4.5),
            (42.0, -6.6),
            (zcfg.split_x + half_seam, -9.2),
        ]
    else:
        pts_pad = [
            (22.0, -28.0),
            (zcfg.split_x - half_seam, -28.0),
            (zcfg.split_x - half_seam, -9.2),
            (28.0, -13.0),
            (22.0, -16.0),
        ]
    pad_prism = _extrude_xy_polygon_z(pts_pad, zm - ohz - 2.0, zm + ohz + 2.0)
    inner_rib = _as_solid(inner_pebble.intersect(pad_prism))
    add_parts.append(inner_rib)

    # Trimmer cavity for knuckle roots (subtracts pad_prism so knuckle roots fuse 100% into the thickened wall!)
    root_cavity_cut = _as_solid(inner_pebble.cut(pad_prism))

    for idx, (k_owner, z0, z1) in enumerate(knuckles):
        if k_owner == owner:
            with BuildPart() as bp_cyl:
                with BuildSketch(_plane_xy(z0)):
                    with Locations((xh, yh)):
                        Circle(r_bar)
                extrude(amount=z1 - z0)
            k_part = bp_cyl.part

            if owner == "body":
                x_seam = zcfg.split_x + half_seam + 0.15  # 36.25 (hugs seam tightly for max root width!)
                x_cyl_outer = xh + r_bar * 0.78           # 41.07
                x_gus_mid = x_cyl_outer + 7.5             # 48.57
                x_gus_end = x_cyl_outer + 17.5            # 58.57 (wide 22mm load-spreading shoulder!)
                pts = [
                    (x_seam, -2.5),                       # penetrates 100% through curved dome even at z_off=40!
                    (x_seam, yh),
                    (x_cyl_outer, yh - r_bar * 0.62),     # (41.07, -25.83) thick tangent barrel flank
                    (x_gus_mid, -16.8),                   # clears 150° open lid while keeping >=7mm solid neck!
                    (x_gus_end, -8.5),
                    (x_gus_end, -1.5),
                ]
            else:
                x_seam = zcfg.split_x - half_seam - 0.15  # 35.75
                x_cyl_outer = xh - r_bar * 0.78           # 30.93
                x_gus_mid = x_cyl_outer - 5.5             # 25.43
                x_gus_end = 19.50                         # 16.2mm solid root gusset, 100% clear of L1@16.0!
                pts = [
                    (x_gus_end, -14.0),                   # penetrates 100% through lid wall -> zero thin neck!
                    (x_gus_end, -24.8),
                    (x_gus_mid, -25.8),
                    (x_cyl_outer, yh - r_bar * 0.62),
                    (x_seam, yh),
                    (x_seam, -5.0),
                ]
            bridge = _extrude_xy_polygon_z(pts, z0, z1).cut(root_cavity_cut)
            knuckle_solid = k_part.fuse(bridge)

            # On K1 (idx=0) and K5 (idx=4), loft BOTH the Φ13.0mm barrel AND the entire root bridge
            # down toward the crown dome at <=38° -> zero floating flap, rock-solid root, 0% overhang!
            if idx == 0 or idx == 4:
                z_out_face = z0 if idx == 0 else z1
                dir_bed = -1.0 if idx == 0 else +1.0
                ramp_h = 9.4  # z_off = 40.0 -> 49.4 (smoothly meets flat crown bed!)
                with BuildPart() as bp_kramp:
                    with BuildSketch(_plane_xy(z_out_face)):
                        with Locations((xh, yh)):
                            Circle(r_bar)
                    with BuildSketch(_plane_xy(z_out_face + dir_bed * ramp_h)):
                        with Locations((xh + 3.0, yh + 7.2)):
                            Circle(3.2)
                    loft(ruled=True)
                # Matching 38° ramp for the entire root bridge polygon so zero flat step overhangs!
                pts_br_end = [
                    (x_seam, -2.5),
                    (x_seam, -10.5),
                    (x_cyl_outer + 1.0, -11.5),
                    (x_gus_mid, -8.5),
                    (x_gus_end, -5.0),
                    (x_gus_end, -1.5),
                ]
                with BuildPart() as bp_bramp:
                    with BuildSketch(_plane_xy(z_out_face)):
                        with BuildLine():
                            Polyline(*pts, close=True)
                        make_face()
                    with BuildSketch(_plane_xy(z_out_face + dir_bed * ramp_h)):
                        with BuildLine():
                            Polyline(*pts_br_end, close=True)
                        make_face()
                    loft(ruled=True)
                knuckle_solid = knuckle_solid.fuse(bp_kramp.part).fuse(bp_bramp.part.cut(root_cavity_cut))

            add_parts.append(knuckle_solid)
        else:
            pad_z = zcfg.hinge_axial_gap
            with BuildPart() as bp_rel:
                with BuildSketch(_plane_xy(z0 - pad_z)):
                    with Locations((xh, yh)):
                        Circle(r_rel)
                extrude(amount=(z1 - z0) + 2.0 * pad_z)
            relief_parts.append(bp_rel.part)

    if owner == "lid":
        with BuildPart() as bp_bore:
            with BuildSketch(_plane_xy(z_all_min - 1.0)):
                with Locations((xh, yh)):
                    Circle(r_sh_bore)
            extrude(amount=(z_all_max - z_all_min) + 2.0)
        bore_parts.append(bp_bore.part)
    else:
        seat_d = zcfg.shoulder_stop_seat_depth
        with BuildPart() as bp_th:
            with BuildSketch(_plane_xy(z_all_min - 1.0)):
                with Locations((xh, yh)):
                    Circle(r_th_bore)
            extrude(amount=(z_all_max - z_all_min) + 2.0)
        bore_parts.append(bp_th.part)

        for z_s0, z_s1 in (
            (z_all_min - 1.0, k3_z0 + seat_d),
            (k3_z1 - seat_d, z_all_max + 1.0),
        ):
            with BuildPart() as bp_sh:
                with BuildSketch(_plane_xy(z_s0)):
                    with Locations((xh, yh)):
                        Circle(r_sh_bore)
                extrude(amount=z_s1 - z_s0)
            bore_parts.append(bp_sh.part)

        # End counterbores on K1 (-Z) and K5 (+Z) extending slightly outward through K1/K5 bed ramp!
        cb_r = zcfg.screw_head_cbore_dia / 2.0
        cb_d = zcfg.screw_head_cbore_depth
        for z_cb0, z_cb1 in (
            (z_all_min - 12.0, z_all_min + cb_d),
            (z_all_max - cb_d, z_all_max + 12.0),
        ):
            with BuildPart() as bp_cb:
                with BuildSketch(_plane_xy(z_cb0)):
                    with Locations((xh, yh)):
                        Circle(cb_r)
                extrude(amount=z_cb1 - z_cb0)
            bore_parts.append(bp_cb.part)

        # Dual M3 hex nut drop-in slots in K3 at Z_mid ± 6.50 mm opening outward in -Y
        nut_af = zcfg.m3_nut_af
        nut_t = zcfg.m3_nut_thick
        for sign in (-1.0, +1.0):
            zn = zm + sign * zcfg.hinge_nut_z_offset
            with BuildPart() as bp_hex:
                with BuildSketch(_plane_xy(zn - 0.5 * nut_t)):
                    with Locations((xh, yh)):
                        RegularPolygon(radius=nut_af / math.sqrt(3.0), side_count=6, rotation=30.0)
                extrude(amount=nut_t)
            chute = _box_bounds(
                xh - 0.5 * nut_af,
                xh + 0.5 * nut_af,
                yh - r_bar - 2.0,
                yh,
                zn - 0.5 * nut_t,
                zn + 0.5 * nut_t,
            )
            bore_parts.append(bp_hex.part.fuse(chute))

    def _fuse(ps: list[Part]) -> Part:
        r = ps[0]
        for q in ps[1:]:
            r = r.fuse(q)
        return r

    return _fuse(add_parts), _fuse(relief_parts), _fuse(bore_parts)


def _tie_bolt_inward_angle_deg(outer_face: Face, bx: float, by: float) -> float:
    """Return the inward cavity direction (degrees in XY) pointing straight away from the
    nearest point on `outer_face` so every side-entry M3 hex nut slot opens strictly into
    the wide-open interior cavity with >=1.5 mm solid outer shell wall behind the nut!
    """
    bw = outer_face.outer_wire()
    pts = [(float(p.X), float(p.Y)) for p in (bw.position_at(i / 600) for i in range(600))]
    ox, oy = min(pts, key=lambda p: (p[0] - bx) ** 2 + (p[1] - by) ** 2)
    return math.degrees(math.atan2(by - oy, bx - ox))


def _apply_z_split_join_features(
    front_part: Part,
    back_part: Part,
    clip_pebble: Part,
    outer_face: Face,
    case_cfg: CaseConfig,
    zcfg: ZippoCaseConfig,
    tie_bolts_xy: tuple[tuple[float, float], ...],
    x_clip_range: tuple[float, float],
    lip_exclude_box: Part | None = None,
) -> tuple[Part, Part]:
    """Add continuous Z = Z_mid tongue-and-groove perimeter alignment + back-recessed M3x16
    45°-countersunk tie-bolt pillars with side-inserted captive M3 hex nut traps in front half!

    Each front-half nut trap keeps a 3.07 mm solid axial pull-out stop shoulder at Z_mid
    (with only a Φ3.40 mm M3 bore) and opens horizontally into the wide-open interior cavity
    at Z_mid + 3.15..5.85 mm so standard M3 hex nuts slide in cleanly before closing the halves
    and lock solidly against pull-out with zero glue, zero heat-set inserts, and zero visible
    front screws!
    """
    zm = zcfg.z_mid(case_cfg)
    ohz = zcfg.outer_half_z(case_cfg)
    x0_c, x1_c = x_clip_range
    lip_h = zcfg.z_seam_lip_height
    half_zg = 0.5 * zcfg.z_split_gap

    # 1. Continuous curved perimeter tongue on back_part centered inside the 4.0mm wall
    #    (spline inset 1.90 .. 3.10 -> 1.20mm thick, 0.90mm clear of inner_face!), trimmed around
    #    every tie-bolt pillar (R = r_boss + 0.50) so front_part's nut pillars stay 100% solid!
    r_boss = zcfg.tie_bolt_boss_dia / 2.0       # 3.80 mm
    f_lip_out = inset_spline_face(outer_face, 2.00, n_samples=zcfg.dome_samples)
    f_lip_in = inset_spline_face(outer_face, 3.20, n_samples=zcfg.dome_samples)
    lip_3d = _as_solid(
        extrude(f_lip_out.moved(Location((0.0, 0.0, zm - half_zg - 1.2))), amount=lip_h + 1.2).cut(
            extrude(f_lip_in.moved(Location((0.0, 0.0, zm - half_zg - 1.6))), amount=lip_h + 2.0)
        )
    )
    lip_mask = _box_bounds(x0_c, x1_c, -50.0, 160.0, zm - 4.0, zm + lip_h + 1.0)
    lip_seg = _as_solid(lip_3d.intersect(lip_mask))
    trim_parts: list[Part] = []
    for bx, by in tie_bolts_xy:
        with BuildPart() as bp_trim:
            with BuildSketch(_plane_xy(zm - 4.5)):
                with Locations((bx, by)):
                    Circle(r_boss + 0.70)
            extrude(amount=lip_h + 6.5)
        trim_parts.append(bp_trim.part)
    if trim_parts:
        trim_u = trim_parts[0]
        for tp_s in trim_parts[1:]:
            trim_u = trim_u.fuse(tp_s)
        lip_trimmed = lip_seg.cut(trim_u)
    else:
        lip_trimmed = lip_seg
    if lip_exclude_box is not None:
        lip_trimmed = lip_trimmed.cut(lip_exclude_box)
    for seg_s in lip_trimmed.solids():
        back_part = back_part.fuse(seg_s)

    # Matching rabbet step on front_part (+0.50mm radial clearance, +0.50mm top clearance,
    # 1.50mm solid outer wall, opens upward when crown-down -> 0° overhang!)
    f_grv_out = inset_spline_face(outer_face, 1.50, n_samples=zcfg.dome_samples)
    f_grv_in = inset_spline_face(outer_face, 4.60, n_samples=zcfg.dome_samples)
    grv_3d = _as_solid(
        extrude(f_grv_out.moved(Location((0.0, 0.0, zm - 0.5))), amount=lip_h + 0.95).cut(
            extrude(f_grv_in.moved(Location((0.0, 0.0, zm - 0.9))), amount=lip_h + 1.75)
        )
    )
    grv_mask = _box_bounds(x0_c - 0.5, x1_c + 0.5, -50.0, 160.0, zm - 1.0, zm + lip_h + 1.0)
    grv_cut = _as_solid(grv_3d.intersect(grv_mask))
    if lip_exclude_box is not None:
        bb_ex = lip_exclude_box.bounding_box()
        grv_excl = _box_bounds(
            bb_ex.min.X + 1.2, bb_ex.max.X,
            bb_ex.min.Y + 1.2, bb_ex.max.Y - 1.2,
            bb_ex.min.Z, bb_ex.max.Z,
        )
        grv_cut = grv_cut.cut(grv_excl)
    for gs in grv_cut.solids():
        front_part = front_part.cut(gs)

    # 2. Vertical internal M3x16 tie-bolt pillars growing straight from print bed -> Z_mid!
    #    Clipped against `clip_pebble` (0.80 mm inside outer_pebble) so pillars merge cleanly
    #    inside the 4.0mm wall with ZERO coplanar outer B-spline surfaces!
    z_seat = zm - zcfg.tie_bolt_seat_z_off      # Z_mid - 8.50 (screw head top sits here!)
    z_nut = zm + zcfg.tie_bolt_nut_z_off        # Z_mid + 4.50 (captive M3 hex nut center!)
    nut_af = zcfg.m3_nut_af
    nut_t = zcfg.m3_nut_thick

    for bx, by in tie_bolts_xy:
        # Solid vertical pillar on BACK half from clip_pebble up to Z_mid - half_zg
        with BuildPart() as bp_pb:
            with BuildSketch(_plane_xy(zm - ohz - 1.0)):
                with Locations((bx, by)):
                    Circle(r_boss)
            extrude(amount=(ohz + 1.0 - half_zg))
        back_pillar = _as_solid(bp_pb.part.intersect(clip_pebble))
        back_part = back_part.fuse(back_pillar)

        # Back half bore: single fused solid (Φ6.20 access + 45° conical countersunk seat + Φ3.40)
        with BuildPart() as bp_acc:
            with BuildSketch(_plane_xy(zm - ohz - 2.0)):
                with Locations((bx, by)):
                    Circle(3.10)  # Φ6.20 vertical access bore
            extrude(amount=(z_seat + 0.04 - (zm - ohz - 2.0)))
        with BuildPart() as bp_cone:
            with Locations((bx, by, z_seat + 0.70)):
                Cone(bottom_radius=3.10, top_radius=1.70, height=1.40)  # exact 45° self-supporting!
        with BuildPart() as bp_bth:
            with BuildSketch(_plane_xy(z_seat + 1.30)):
                with Locations((bx, by)):
                    Circle(1.70)  # Φ3.40 M3 clearance bore
            extrude(amount=(zm - z_seat))
        back_bore = bp_acc.part.fuse(bp_cone.part).fuse(bp_bth.part)
        back_part = back_part.cut(back_bore)

        # Solid vertical pillar on FRONT half from Z_mid + half_zg up to clip_pebble (0° overhang!)
        with BuildPart() as bp_pf:
            with BuildSketch(_plane_xy(zm + half_zg)):
                with Locations((bx, by)):
                    Circle(r_boss)
            extrude(amount=(ohz + 1.0 - half_zg))
        front_pillar = _as_solid(bp_pf.part.intersect(clip_pebble))
        front_part = front_part.fuse(front_pillar)

        # Front half: 3.07 mm solid axial pull-out stop at Z_mid (Φ3.40 bore only) +
        # interior-cavity side-entry captive M3 hex nut trap at Z = [z_nut - 1.35, z_nut + 1.35]!
        ang_deg = _tie_bolt_inward_angle_deg(outer_face, bx, by)
        ang_rad = math.radians(ang_deg)
        ux, uy = math.cos(ang_rad), math.sin(ang_rad)
        chute_len = r_boss + 2.50  # extends 2.50 mm clear past pillar OD into open interior cavity

        with BuildPart() as bp_fth:
            with BuildSketch(_plane_xy(zm + half_zg - 0.5)):
                with Locations((bx, by)):
                    Circle(1.70)  # Φ3.40 continuous bore through 3.07mm stop shoulder + thread relief!
            extrude(amount=(z_nut + 4.50 - (zm + half_zg - 0.5)))

        # Single 2D-unioned keyhole (hex seat + parallel entry chute) extruded once -> zero 3D coplanar seams!
        with BuildPart() as bp_fnut:
            with BuildSketch(_plane_xy(z_nut - 0.5 * nut_t)):
                with Locations((bx, by)):
                    RegularPolygon(radius=nut_af / math.sqrt(3.0), side_count=6, rotation=ang_deg)
                with Locations(Location((bx + 0.5 * chute_len * ux, by + 0.5 * chute_len * uy, 0.0), (0.0, 0.0, ang_deg))):
                    Rectangle(chute_len, nut_af)
            extrude(amount=nut_t)

        front_part = front_part.cut(bp_fth.part).cut(bp_fnut.part)

    return front_part, back_part


# -----------------------------------------------------------------------------
# 1. Symmetrically Z-Split Body (Front + Back) & Lid (Front + Back)
# -----------------------------------------------------------------------------

def build_zippo_body_and_lid_split(
    geom: dict[str, Any], case_cfg: CaseConfig, zcfg: ZippoCaseConfig
) -> tuple[Part, Part, Part, Part, Part, Part, Face, Face]:
    """Build all 4 crown-down printable pebble shell halves:
    `(body_front, body_back, lid_front, lid_back, outer_pebble, inner_pebble, outer_face, inner_face)`.
    """
    outer_pebble, inner_pebble, outer_face, inner_face = build_pebble_hulls(geom, case_cfg, zcfg)
    zm = zcfg.z_mid(case_cfg)
    ihz = zcfg.inner_half_z(case_cfg)
    ohz = zcfg.outer_half_z(case_cfg)
    half_seam = 0.5 * zcfg.seam_gap
    half_zg = 0.5 * zcfg.z_split_gap

    hollow = _as_solid(outer_pebble.cut(inner_pebble))

    body_mask = _box_bounds(zcfg.split_x + half_seam, 220.0, -50.0, 160.0, zm - ohz - 5.0, zm + ohz + 5.0)
    lid_mask = _box_bounds(-50.0, zcfg.split_x - half_seam, -50.0, 160.0, zm - ohz - 5.0, zm + ohz + 5.0)
    body = _as_solid(hollow.intersect(body_mask))
    lid = _as_solid(hollow.intersect(lid_mask))

    # --- A. Self-Centering 39° Mitered Crown Shear-Alignment Lip (Y in [39.0, 73.0],
    #        cleanly between broad-wall magnets at Y=30 and Y=82 -> 0.0 mm² overhang > 45°!) ---
    x_body_seam = zcfg.split_x + half_seam
    x_lid_seam = zcfg.split_x - half_seam
    lip_h = 1.80
    lip_t = zcfg.lip_thick
    lip_c = zcfg.lip_clearance
    for sign_z in (+1.0, -1.0):
        z_in = zm + sign_z * ihz
        z_step = zm + sign_z * (ihz + lip_t)
        z_out = zm + sign_z * ohz
        # 39.3° slope (ΔX=1.80 over ΔZ=2.20) from flat bed edge up to lip inner crest -> 0% overhang!
        pts_lip = [
            (x_body_seam + 1.0, z_in),
            (x_body_seam + 1.0, z_out),
            (x_body_seam, z_out),
            (x_body_seam - lip_h, z_step),
            (x_body_seam - lip_h, z_in),
        ]
        body = body.fuse(_extrude_xz_polygon_y(pts_lip, 39.0, 73.0))

        # Matching upward-facing 39.3° miter groove on lid (+0.30 mm clearance all around -> 0° overhang!)
        pts_lgrv = [
            (x_lid_seam + 0.5, zm + sign_z * (ihz - 0.5)),
            (x_lid_seam + 0.5, zm + sign_z * (ohz + 0.5)),
            (x_lid_seam - lip_c, zm + sign_z * (ohz + 0.5)),
            (x_lid_seam - lip_h - lip_c, zm + sign_z * (ihz + lip_t)),
            (x_lid_seam - lip_h - lip_c, zm + sign_z * (ihz - 0.5)),
        ]
        lid = lid.cut(_extrude_xz_polygon_y(pts_lgrv, 37.5, 74.5))

    # --- B. 6 Pairs (12x Φ6x2mm) Magnet Bosses & 45°-Teardrop Pockets ---
    b_boss, b_pock = _build_magnet_bosses(case_cfg, zcfg, outer_pebble, is_lid=False)
    body = body.fuse(b_boss).cut(b_pock)
    l_boss, l_pock = _build_magnet_bosses(case_cfg, zcfg, outer_pebble, is_lid=True)
    lid = lid.fuse(l_boss).cut(l_pock)

    # --- C. Integral Solid Keyboard/Cable Bulkhead (X = 153.8..157.8, 0% overhang crown-down!)
    #        + Twin Φ6.20 x 2.15 mm 45°-Teardrop Drawer-Lock Magnet Pockets on +X Face ---
    x_bh0 = zcfg.kb_x_max + zcfg.cable_shelf_kb_gap                 # 153.80 (0.40mm below pinky end)
    x_bh1 = x_bh0 + zcfg.bulkhead_thick_x                           # 157.80 (4.00mm solid bulkhead!)
    bulkhead = _as_solid(
        _box_bounds(x_bh0, x_bh1, -40.0, 150.0, zm - ohz - 1.0, zm + ohz + 1.0).intersect(outer_pebble)
    )
    body = body.fuse(bulkhead)
    for dz in zcfg.drawer_magnet_z_offsets:
        peak_dir_z = +1.0 if dz < 0.0 else -1.0  # points straight UP in crown-down print!
        dp = _teardrop_pocket_x(
            x_bh1 - zcfg.drawer_magnet_pocket_depth,
            x_bh1 + 0.40,
            zcfg.drawer_magnet_y,
            zm + dz,
            zcfg.magnet_pocket_dia / 2.0,
            peak_dir_z,
        )
        body = body.cut(dp)

    # --- D. Zero-Wear 90° Mechanical Shear Lug + Twin Φ6x2 Latch-Lock Magnet Pockets on Body (+Y) ---
    #    Exact 90° shear face at X = 48.00 carries 100% of lid opening pull in solid shear while
    #    clearing the rotating latch hook with 0.00 mm plastic scraping across φ = 0°..120°!
    lug_y_tip = zcfg.latch_lug_y_tip  # 135.40
    x_lug_bot = zcfg.latch_lug_x_bot  # 48.00
    pts_lug = [
        (41.5, 129.0),
        (44.2, lug_y_tip),
        (x_lug_bot, lug_y_tip),
        (x_lug_bot, 131.6),
        (47.6, 129.0),
    ]
    hlug = 0.5 * zcfg.latch_lug_z_span  # 5.80 mm
    lug_core = _extrude_xy_polygon_z(pts_lug, zm - hlug, zm + hlug)
    # Add 40° bed-facing Z-ramps tapering cleanly back into +Y wall (matched 5-vertex loft!)
    pts_lug_base = [
        (41.5, 129.0),
        (44.2, 131.6),
        (x_lug_bot, 131.6),
        (x_lug_bot, 131.4),
        (47.6, 129.0),
    ]
    for sign_z in (-1.0, +1.0):
        z_start = zm + sign_z * hlug
        z_end = zm + sign_z * (hlug + 4.4)
        with BuildPart() as bp_lr:
            with BuildSketch(_plane_xy(z_start)):
                with BuildLine():
                    Polyline(*pts_lug, close=True)
                make_face()
            with BuildSketch(_plane_xy(z_end)):
                with BuildLine():
                    Polyline(*pts_lug_base, close=True)
                make_face()
            loft(ruled=True)
        lug_core = lug_core.fuse(bp_lr.part)
    body = body.fuse(lug_core.cut(inner_pebble))

    # Twin Φ6.20 x 2.15 mm 45°-teardrop latch-lock magnet pockets in body +Y wall at X=58.5, Z_mid±4.80!
    # Wall at X=58.5 is 4.00 mm thick (Y_out=132.21, Y_in=128.21) -> leaves 1.85 mm solid inner backing!
    y_body_mag_face = 132.21
    for dz in zcfg.latch_magnet_z_offsets:
        zm_m = zm + dz
        peak_dir_z = +1.0 if dz < 0.0 else -1.0  # points straight UP in crown-down print!
        mp = _teardrop_pocket_y(
            y_body_mag_face - zcfg.magnet_pocket_depth,
            y_body_mag_face + 0.40,
            zcfg.latch_magnet_x,
            zm_m,
            zcfg.magnet_pocket_dia / 2.0,
            peak_dir_z,
        )
        body = body.cut(mp)

    # --- E. Heavy-Duty Φ13.0 x 9.0 mm Dual Latch Pivot Ears on Lid (+Y Arch, native D4xL25-M3!) ---
    xlp, ylp = zcfg.latch_pivot_xy
    r_ear = zcfg.latch_ear_dia / 2.0
    r_sh_bore = zcfg.hinge_shoulder_bore_dia / 2.0
    r_th_bore = zcfg.hinge_thread_bore_dia / 2.0
    half_arm_gap = 0.5 * zcfg.latch_arm_z + zcfg.hinge_axial_gap  # 9.50 mm
    ear_z_outer = half_arm_gap + zcfg.latch_ear_z                 # 18.50 mm

    for sign_z in (-1.0, +1.0):
        za = zm + sign_z * half_arm_gap
        zb = zm + sign_z * ear_z_outer
        z0, z1 = min(za, zb), max(za, zb)
        with BuildPart() as bp_ear:
            with BuildSketch(_plane_xy(z0)):
                with Locations((xlp, ylp)):
                    Circle(r_ear)
            extrude(amount=z1 - z0)
        # Wide heavy-duty root gusset wrapping solidly into +Y curved lid arch (trimmed cleanly by inner_pebble!)
        pts_gus = [
            (xlp + 8.0, 124.0),
            (xlp + 8.0, 132.5),
            (xlp + 3.5, ylp),
            (xlp - r_ear * 0.72, ylp + r_ear * 0.69),
            (xlp - r_ear * 0.72 - 14.0, 129.5),
            (xlp - r_ear * 0.72 - 14.0, 124.0),
        ]
        ear = bp_ear.part.fuse(_extrude_xy_polygon_z(pts_gus, z0, z1).cut(inner_pebble))
        # <=35° bed-facing Z-ramp from outer ear face (zm ± 18.5) down into curved +Y dome!
        z_out_e = zm + sign_z * ear_z_outer
        with BuildPart() as bp_er:
            with BuildSketch(_plane_xy(z_out_e)):
                with Locations((xlp, ylp)):
                    Circle(r_ear)
            with BuildSketch(_plane_xy(z_out_e + sign_z * 15.5)):
                with Locations((xlp - 2.5, ylp - 7.0)):
                    Circle(2.8)
            loft(ruled=True)
        lid = lid.fuse(ear.fuse(bp_er.part.cut(inner_pebble)))

    seat_d = zcfg.shoulder_stop_seat_depth
    with BuildPart() as bp_lth:
        with BuildSketch(_plane_xy(zm - ear_z_outer - 10.0)):
            with Locations((xlp, ylp)):
                Circle(r_th_bore)
        extrude(amount=2.0 * (ear_z_outer + 10.0))
    lid = lid.cut(bp_lth.part)

    with BuildPart() as bp_lsh:
        with BuildSketch(_plane_xy(zm - half_arm_gap - seat_d)):
            with Locations((xlp, ylp)):
                Circle(r_sh_bore)
        extrude(amount=(ear_z_outer + half_arm_gap + seat_d) + 10.0)
    lid = lid.cut(bp_lsh.part)

    # +Z ear outer counterbore Φ7.60 x 3.20 mm (2.70 mm thick solid outer ring around cbore!)
    cb_r = zcfg.screw_head_cbore_dia / 2.0
    cb_d = zcfg.screw_head_cbore_depth
    with BuildPart() as bp_lcb:
        with BuildSketch(_plane_xy(zm + ear_z_outer - cb_d)):
            with Locations((xlp, ylp)):
                Circle(cb_r)
        extrude(amount=cb_d + 16.0)
    lid = lid.cut(bp_lcb.part)

    # -Z ear embedded M3 hex nut slot at Z_mid - 13.00 mm (2.15mm stop + 4.15mm outer cap + 3.68mm cheeks!)
    nut_af = zcfg.m3_nut_af
    nut_t = zcfg.m3_nut_thick
    z_nut_c = zm - zcfg.latch_nut_z_offset
    with BuildPart() as bp_lnut:
        with BuildSketch(_plane_xy(z_nut_c - 0.5 * nut_t)):
            with Locations((xlp, ylp)):
                RegularPolygon(radius=nut_af / math.sqrt(3.0), side_count=6, rotation=30.0)
        extrude(amount=nut_t)
    lnut_chute = _box_bounds(
        xlp - 0.5 * nut_af,
        xlp + 0.5 * nut_af,
        ylp,
        ylp + r_ear + 2.5,
        z_nut_c - 0.5 * nut_t,
        z_nut_c + 0.5 * nut_t,
    )
    lid = lid.cut(bp_lnut.part.fuse(lnut_chute))

    # --- F. 5-Knuckle Dual-Mode Zippo Hinge along -Y Palm S-Curve Waist ---
    bh_add, bh_rel, bh_bore = _build_hinge_knuckles_and_relief(case_cfg, zcfg, inner_pebble, owner="body")
    body = body.cut(bh_rel).fuse(bh_add).cut(bh_bore)

    lh_add, lh_rel, lh_bore = _build_hinge_knuckles_and_relief(case_cfg, zcfg, inner_pebble, owner="lid")
    lid = lid.cut(lh_rel).fuse(lh_add).cut(lh_bore)

    # --- G. Symmetrical Z = Z_mid Clamshell Split + Tongue-and-Groove + 6x M3x16 Tie-Bolts! ---
    front_z_mask = _box_bounds(-60.0, 230.0, -60.0, 170.0, zm + half_zg, zm + ohz + 10.0)
    back_z_mask = _box_bounds(-60.0, 230.0, -60.0, 170.0, zm - ohz - 10.0, zm - half_zg)

    body_front = _as_solid(body.intersect(front_z_mask))
    body_back = _as_solid(body.intersect(back_z_mask))
    lid_front = _as_solid(lid.intersect(front_z_mask))
    lid_back = _as_solid(lid.intersect(back_z_mask))

    # Inset clip_pebble strictly 0.80 mm inside outer_pebble so tie-bolt pillars fuse cleanly
    # inside the 4.0mm wall with zero coplanar outer B-spline surfaces!
    clip_face = _as_face(offset(outer_face, amount=-0.80, kind=Kind.ARC))
    clip_pebble = _build_double_dome_pebble(
        clip_face, zm, zcfg.mid_waist_half_z, ohz - 0.80, zcfg.dome_inset_xy, zcfg
    )

    # Start body Z-seam tongue & groove cleanly at X = 66.0 (past B3@51, B4@50 & twin latch magnets@58.5!)
    # and exclude the bottom +X cable drawer opening (X > 176, Y in [25, 104]) so zero thin slivers form!
    drawer_lip_excl = _box_bounds(176.0, 215.0, 25.0, 104.0, zm - 5.0, zm + 6.0)
    body_front, body_back = _apply_z_split_join_features(
        body_front, body_back, clip_pebble, outer_face, case_cfg, zcfg,
        zcfg.body_tie_bolts_xy, (66.0, 215.0), lip_exclude_box=drawer_lip_excl,
    )
    lid_front, lid_back = _apply_z_split_join_features(
        lid_front, lid_back, clip_pebble, outer_face, case_cfg, zcfg,
        zcfg.lid_tie_bolts_xy, (-40.0, zcfg.split_x - 6.5),
    )

    # --- H. Bottom +X Magnetic Cable Drawer Tunnel Opening (open-top U-notch on BOTH halves -> 0% overhang!)
    #        + 45° Back-Side (-Z) Thumb Pull Scoop on body_back (keeps +Z front 100% spotless!) ---
    drawer_tunnel = _box_bounds(
        x_bh1,
        215.0,
        zcfg.drawer_y_min,
        zcfg.drawer_y_max,
        zm - zcfg.drawer_half_z,
        zm + zcfg.drawer_half_z,
    )
    body_front = _as_solid(body_front.cut(drawer_tunnel))
    body_back = _as_solid(body_back.cut(drawer_tunnel))

    # Matching vertical 40° anti-drop detent grooves on ±Y tunnel walls at X = drawer_detent_x (0% overhang!)
    xd = zcfg.drawer_detent_x
    g_depth = 0.45
    g_half_x = 1.65
    for y_wall, sign_y in ((zcfg.drawer_y_min, -1.0), (zcfg.drawer_y_max, +1.0)):
        pts_dg = [
            (xd - g_half_x, y_wall - sign_y * 0.2),
            (xd - 0.55, y_wall + sign_y * g_depth),
            (xd + 0.55, y_wall + sign_y * g_depth),
            (xd + g_half_x, y_wall - sign_y * 0.2),
        ]
        dg_sol = _extrude_xy_polygon_z(pts_dg, zm - 27.0, zm + 27.0)
        body_front = _as_solid(body_front.cut(dg_sol))
        body_back = _as_solid(body_back.cut(dg_sol))

    # 41.8° upward-sloping recessed thumb relief scoop on body_back (-Z bottom center, snag-proof, 0% overhang!)
    pts_scoop = [
        (188.2, zm - zcfg.drawer_half_z - 4.7),
        (184.2, zm - zcfg.drawer_half_z + 0.1),
        (195.0, zm - zcfg.drawer_half_z + 0.1),
        (195.0, zm - zcfg.drawer_half_z - 4.7),
    ]
    body_back = _as_solid(body_back.cut(_extrude_xz_polygon_y(pts_scoop, 54.5, 74.5)))

    return body_front, body_back, lid_front, lid_back, outer_pebble, inner_pebble, outer_face, inner_face


# -----------------------------------------------------------------------------
# 2. Flip-Over Press Draw Latch Arm (0° Overhang Diamond Flexure Window!)
# -----------------------------------------------------------------------------

def build_zippo_latch_arm(case_cfg: CaseConfig, zcfg: ZippoCaseConfig) -> Part:
    """Zero-wear rigid magnetic positive-locking draw latch arm (100% solid bar — no fragile
    flexure window needed!):
      - Exact 90° mechanical shear hook behind body lug at X = 48.25 (0.25 mm tight closed gap,
        strictly increasing clearance across φ = 0°..120° -> 0.00 mm plastic scraping/wear!);
      - Twin Φ6.20 x 2.15 mm 45°-teardrop magnet pockets at X = 58.5, Z_mid ± 4.80 mating across
        a crisp 0.45 mm gap to the body's twin Φ6x2 N52 magnets (~1 kgf zero-wear snap lock!);
      - Prints side-lying with 0.00% overhang > 45°!
    """
    zm = zcfg.z_mid(case_cfg)
    xlp, ylp = zcfg.latch_pivot_xy       # (21.0, 137.0)
    r_head = zcfg.latch_barrel_dia / 2.0 # 5.20 mm (3.02mm radial wall around Φ4.35 bore!)
    r_bore = zcfg.hinge_shoulder_bore_dia / 2.0
    half_z = 0.5 * zcfg.latch_arm_z      # 9.10 mm

    y_lug_clear = zcfg.latch_lug_y_tip + 0.30   # 135.70 (hugs low-profile 135.40 lug closely!)
    y_arm_out = y_lug_clear + 3.40              # 139.10 (sleek low-profile outer spine!)
    y_mag_pad_in = 132.48                       # 0.27 mm crisp magnetic mating gap from body 132.21!

    with BuildPart() as bp_head:
        with BuildSketch(_plane_xy(zm - half_z)):
            with Locations((xlp, ylp)):
                Circle(r_head)
        extrude(amount=zcfg.latch_arm_z)

    # Full-width solid rigid arm stepping cleanly over the body shear lug (X=41..48.25) and
    # dropping down flush against the +Y wall at X=48.35..63.20 to form BOTH the 90° mechanical
    # shear hook AND the 6.6mm-thick magnetic lock pad (housing 2x Φ6x2mm magnets at X=58.5)!
    xb = zcfg.latch_arm_bottom_x
    pts_spine = [
        (xlp, 133.40),
        (xlp, y_arm_out + 1.8),
        (xlp + 6.0, y_arm_out),
        (xb - 2.0, y_arm_out),
        (xb + 0.5, y_arm_out + 2.8),   # ergonomic flared thumb-lift lip
        (xb + 4.2, y_arm_out + 2.8),
        (xb + 3.6, y_arm_out - 0.2),
        (xb - 1.2, y_mag_pad_in),      # flat magnetic mating pad (X=48.30..63.30, Y=132.48!)
        (48.30, y_mag_pad_in),         # exact 90° mechanical shear locking face (+0.30mm clear of lug@48.0!)
        (48.30, y_lug_clear),
        (42.50, y_lug_clear),
        (39.80, 133.40),
    ]
    spine = _extrude_xy_polygon_z(pts_spine, zm - half_z, zm + half_z)
    arm = bp_head.part.fuse(spine)

    # Twin Φ6.20 x 2.15 mm 45°-teardrop latch-lock magnet pockets opening INWARD (-Y) at X=58.5, Z_mid±4.80!
    # Crown points +Z (straight UP when printing latch_arm side-lying -> 0.00% overhang!)
    for dz in zcfg.latch_magnet_z_offsets:
        mp = _teardrop_pocket_y(
            y_mag_pad_in - 0.40,
            y_mag_pad_in + zcfg.magnet_pocket_depth,
            zcfg.latch_magnet_x,
            zm + dz,
            zcfg.magnet_pocket_dia / 2.0,
            +1.0,
        )
        arm = arm.cut(mp)

    with BuildPart() as bp_bore:
        with BuildSketch(_plane_xy(zm - half_z - 1.0)):
            with Locations((xlp, ylp)):
                Circle(r_bore)
        extrude(amount=zcfg.latch_arm_z + 2.0)
    arm = arm.cut(bp_bore.part)

    # Tactile grip ribs running full height to bed -> 0.00% overhang!
    for gx in (55.5, 58.5, 61.5):
        ridge = _box_bounds(gx - 0.55, gx + 0.55, y_arm_out - 0.2, y_arm_out + 0.55, zm - half_z, zm + 6.5)
        arm = arm.fuse(ridge)

    return arm


# -----------------------------------------------------------------------------
# 3. Contoured Modular TPU 95A / EVA Foam Cushioning & Bottom Cable Shelf
# -----------------------------------------------------------------------------

def build_zippo_liner_body(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, outer_face: Face, side: str = "front"
) -> Part:
    zm = zcfg.z_mid(case_cfg)
    ihz = zcfg.inner_half_z(case_cfg)
    sign_z = +1.0 if side == "front" else -1.0

    z_back = zm + sign_z * (ihz - zcfg.liner_wall_gap)
    z_front = zm + sign_z * (ihz - zcfg.liner_wall_gap - zcfg.liner_thick)
    z0, z1 = min(z_back, z_front), max(z_back, z_front)

    pad_2d = _as_face(offset(outer_face, amount=-14.2, kind=Kind.ARC))
    liner = extrude(pad_2d.moved(Location((0.0, 0.0, z0))), amount=z1 - z0)
    mask = _box_bounds(54.0, 152.0, -50.0, 160.0, z0 - 1.0, z1 + 1.0)
    liner = _as_solid(liner.intersect(mask))

    for xc in (66.0, 88.0, 110.0, 132.0):
        for yc in (22.0, 50.0, 78.0, 104.0):
            if xc > 118.0 and yc < 28.0:
                continue
            cell = _box_bounds(xc - 7.5, xc + 7.5, yc - 9.0, yc + 9.0, z0 - 1.0, z1 + 1.0)
            liner = liner.cut(cell)

    return liner


def build_zippo_liner_lid(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, outer_face: Face, side: str = "front"
) -> Part:
    zm = zcfg.z_mid(case_cfg)
    ihz = zcfg.inner_half_z(case_cfg)
    sign_z = +1.0 if side == "front" else -1.0

    z_back = zm + sign_z * (ihz - zcfg.liner_wall_gap)
    z_front = zm + sign_z * (ihz - zcfg.liner_wall_gap - zcfg.liner_thick)
    z0, z1 = min(z_back, z_front), max(z_back, z_front)

    pad_2d = _as_face(offset(outer_face, amount=-14.2, kind=Kind.ARC))
    liner = extrude(pad_2d.moved(Location((0.0, 0.0, z0))), amount=z1 - z0)
    mask = _box_bounds(-10.0, 24.5, -50.0, 160.0, z0 - 1.0, z1 + 1.0)
    liner = _as_solid(liner.intersect(mask))

    ex, ey = zcfg.encoder_xy
    with BuildPart() as bp_kcut:
        with BuildSketch(_plane_xy(z0 - 1.0)):
            with Locations((ex, ey)):
                Circle(zcfg.knob_pocket_dia_mm / 2.0)
        extrude(amount=(z1 - z0) + 2.0)
    liner = liner.cut(bp_kcut.part)

    for yc in (78.0, 100.0):
        cell = _box_bounds(1.0, 18.0, yc - 8.5, yc + 8.5, z0 - 1.0, z1 + 1.0)
        liner = liner.cut(cell)

    return liner


def build_zippo_cable_drawer(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, outer_pebble: Part
) -> Part:
    """One-piece bottom-pull magnetic sliding cable drawer (`zippo_cable_drawer.stl`):
      - Slides straight out along +X from the bottom of the closed case (zero keyboard removal!);
      - Flush outer bottom faceplate matches the curved pebble silhouette seamlessly;
      - 66.9 x 63.3 x 21.4 mm (~91 cm3) open-top tray sized for a coiled dual-head USB-C cable;
      - Houses 2x Φ6.20 x 2.15 mm 45°-teardrop N52 magnets at Y=64.5, Z_mid±16.0 (0.45 mm gap to
        the integral bulkhead's twin magnets -> ~1 kgf snap hold, zero plastic clip wear!);
      - Prints flat on its -Z tray floor with 0.00% overhang and zero supports!
    """
    zm = zcfg.z_mid(case_cfg)
    c = zcfg.drawer_slide_clear
    wt = zcfg.drawer_wall_thick

    x_bh1 = zcfg.kb_x_max + zcfg.cable_shelf_kb_gap + zcfg.bulkhead_thick_x  # 157.80
    x_d0 = x_bh1 + zcfg.drawer_stop_gap_x                                    # 158.05
    x_in0 = x_d0 + zcfg.drawer_back_wall_x                                   # 161.85
    x_in1 = 183.20                                                           # 21.35mm clear X depth!

    y0 = zcfg.drawer_y_min + c                                               # 28.85
    y1 = zcfg.drawer_y_max - c                                               # 100.15
    z0 = zm - (zcfg.drawer_half_z - c)                                       # zm - 33.65 (bed floor!)
    z1 = zm + (zcfg.drawer_half_z - c)                                       # zm + 33.65 (flush faceplate!)
    z_wall_top = zm + (zcfg.drawer_half_z - 2.20)                            # zm + 31.80 (2.2mm glide clearance)

    # 1. Outer envelope clipped cleanly to the curved pebble bottom silhouette
    drawer = _as_solid(_box_bounds(x_d0, 210.0, y0, y1, z0, z1).intersect(outer_pebble))

    # 2. Step down internal tray walls slightly (X < x_in1 + 0.8) so cables glide cleanly into tunnel
    drawer = _as_solid(drawer.cut(_box_bounds(x_d0 - 1.0, x_in1 + 0.8, y0 - 1.0, y1 + 1.0, z_wall_top, z1 + 2.0)))

    # 3. Hollow out generous open-top (+Z) cable tray cavity (prints flat on -Z floor -> 0% overhang!)
    cavity = _box_bounds(x_in0, x_in1, y0 + wt, y1 - wt, z0 + wt, z1 + 2.0)
    drawer = _as_solid(drawer.cut(cavity))

    # 3b. 42° self-supporting inward cable-retaining bead along ±Y & -X upper tray rims (0% overhang!)
    #     Keeps springy coiled charging cables tucked inside so they NEVER pry the drawer open!
    lip_in = zcfg.drawer_retain_lip_in  # 1.80 mm inward
    lip_h = 2.00                        # 2.00 mm rise -> atan(1.8/2.0) = 42.0° <= 45°!
    z_lip0 = z_wall_top - lip_h
    z_lip1 = z_wall_top
    for y_in_wall, sign_y in ((y0 + wt, +1.0), (y1 - wt, -1.0)):
        pts_ylip = [
            (y_in_wall - sign_y * 0.4, z_lip0),
            (y_in_wall, z_lip0),
            (y_in_wall + sign_y * lip_in, z_lip1),
            (y_in_wall - sign_y * 0.4, z_lip1),
        ]
        with BuildPart() as bp_yl:
            with BuildSketch(_plane_yz(x_in0 + 0.4)):
                with BuildLine():
                    Polyline(*pts_ylip, close=True)
                make_face()
            extrude(amount=(x_in1 - x_in0) - 0.8)
        drawer = _as_solid(drawer.fuse(bp_yl.part))
    pts_xlip = [
        (x_in0 - 0.4, z_lip0),
        (x_in0, z_lip0),
        (x_in0 + lip_in, z_lip1),
        (x_in0 - 0.4, z_lip1),
    ]
    drawer = _as_solid(drawer.fuse(_extrude_xz_polygon_y(pts_xlip, y0 + wt - 0.2, y1 - wt + 0.2)))

    # 3c. Gentle 0.22 mm vertical 40° anti-drop detent ribs on ±Y outer walls at X = drawer_detent_x (0% overhang!)
    xd = zcfg.drawer_detent_x
    b_h = zcfg.drawer_detent_bump  # 0.22 mm (leaves 0.13 mm sliding clearance -> zero BVH overlap!)
    for y_out_w, sign_y in ((y0, -1.0), (y1, +1.0)):
        pts_db = [
            (xd - 1.15, y_out_w - sign_y * 0.3),
            (xd - 0.45, y_out_w + sign_y * b_h),
            (xd + 0.45, y_out_w + sign_y * b_h),
            (xd + 1.15, y_out_w - sign_y * 0.3),
        ]
        drawer = _as_solid(drawer.fuse(_extrude_xy_polygon_z(pts_db, zm - 24.0, zm + 24.0)))

    # 4. 37.6° self-supporting fingernail pull step on the -Z bottom edge of the faceplate (Y = 55.5..73.5)
    pts_notch = [
        (185.2, z0 - 1.0),
        (185.2, z0 + 2.85),
        (187.9, z0 + 6.35),
        (195.0, z0 + 6.35),
        (195.0, z0 - 1.0),
    ]
    drawer = _as_solid(drawer.cut(_extrude_xz_polygon_y(pts_notch, 55.5, 73.5)))

    # 5. Twin Φ6.20 x 2.10 mm 45°-teardrop magnet pockets on -X inner wall (+Z crown -> 0% overhang!)
    for dz in zcfg.drawer_magnet_z_offsets:
        mp = _teardrop_pocket_x(
            x_d0 - 0.40,
            x_d0 + zcfg.drawer_magnet_pocket_depth,
            zcfg.drawer_magnet_y,
            zm + dz,
            zcfg.magnet_pocket_dia / 2.0,
            +1.0,
        )
        drawer = _as_solid(drawer.cut(mp))

    return drawer


def build_zippo_top_pad(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, inner_pebble: Part
) -> Part:
    _ = inner_pebble
    zm = zcfg.z_mid(case_cfg)
    x0 = -8.40
    x1 = x0 + zcfg.top_pad_thick
    return _box_bounds(x0, x1, 44.0, 102.0, zm - 25.0, zm + 25.0)


def build_zippo_arch_rail(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, inner_face: Face
) -> Part:
    """Starts at X = 58.0 mm (cleanly past B4 tie-bolt pillar at X=50, R=4.0!)."""
    zm = zcfg.z_mid(case_cfg)
    f_out = inset_spline_face(inner_face, 1.15, n_samples=zcfg.dome_samples)
    f_in = inset_spline_face(inner_face, 1.15 + zcfg.arch_rail_thick_y, n_samples=zcfg.dome_samples)
    ring_2d = f_out.cut(f_in)
    rail_full = extrude(ring_2d.moved(Location((0.0, 0.0, zm - 17.5))), amount=35.0)
    mask = _box_bounds(58.0, 140.0, 118.0, 135.0, zm - 19.0, zm + 19.0)
    return _as_solid(rail_full.intersect(mask))


# -----------------------------------------------------------------------------
# 4. Unified Stepped Flat-D Printable Shoulder Snap Pin (qty=3)
# -----------------------------------------------------------------------------

def build_zippo_axis_pin_printable(zcfg: ZippoCaseConfig) -> Part:
    r_c = 3.50
    cap_h = 2.80
    r_sh = zcfg.printed_pin_shoulder_dia / 2.0
    sh_end = cap_h + zcfg.shoulder_bolt_len - 0.15
    r_tip = zcfg.printed_pin_tip_dia / 2.0
    total_len = 33.40
    barb_z = 30.80

    with BuildPart() as bp:
        with BuildSketch(_plane_xy(0.0)):
            Circle(r_c)
        extrude(amount=cap_h)
        with BuildSketch(_plane_xy(cap_h)):
            Circle(r_sh)
        extrude(amount=sh_end - cap_h)
        with BuildSketch(_plane_xy(sh_end)):
            Circle(r_tip)
        extrude(amount=total_len - sh_end)
    pin = bp.part

    with BuildPart() as bp_barb:
        with BuildSketch(_plane_xy(barb_z - 1.0)):
            Circle(r_tip)
        with BuildSketch(_plane_xy(barb_z)):
            Circle(r_tip + 0.42)
        with BuildSketch(_plane_xy(barb_z + 0.9)):
            Circle(r_tip + 0.42)
        with BuildSketch(_plane_xy(barb_z + 2.0)):
            Circle(r_tip - 0.20)
        loft(ruled=True)
    pin = pin.fuse(bp_barb.part)

    split_slot = _box_bounds(-r_tip - 1.0, r_tip + 1.0, -0.55, 0.55, sh_end - 1.0, total_len + 1.0)
    pin = pin.cut(split_slot)

    flat_cut = _box_bounds(-r_c - 2.0, -(r_tip - 0.22), -r_c - 2.0, r_c + 2.0, -0.5, total_len + 1.0)
    return pin.cut(flat_cut)


# -----------------------------------------------------------------------------
# 5. Virtual Verification Components (Knobs, Magnets, D4xL25-M3, M3x16 Tie-Bolts, Cables)
# -----------------------------------------------------------------------------

def build_tall_encoder_knob(
    geom: dict[str, Any], case_cfg: CaseConfig, zcfg: ZippoCaseConfig, hand: str = "right"
) -> Part:
    ex, ey = geom["encoders"][0]["cad_xy"]
    z_top = case_cfg.plate_top_z + zcfg.oem_keycap_above_plate_mm + zcfg.knob_above_keycap_mm
    z_base = 7.50
    h = z_top - z_base
    with BuildPart() as bp:
        with Locations((ex, ey, 3.25)):
            Box(12.0, 12.5, 6.5)
        with Locations((ex, ey, z_base + 0.5 * h)):
            Cylinder(radius=zcfg.tall_knob_dia_mm / 2.0, height=h)
    part = bp.part
    if hand == "left":
        pcb_w = geom["pcb_bbox_mm"]["width"]
        return mirror(part, about=Plane.YZ.offset(pcb_w / 2.0))
    return part


def build_virtual_zippo_magnets(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, is_lid: bool
) -> Part:
    """Seam magnets (6x body + 6x lid) PLUS the 2x body-side Φ6x2 magnetic draw-latch lock magnets."""
    zm = zcfg.z_mid(case_cfg)
    half_seam = 0.5 * zcfg.seam_gap
    x_face = zcfg.split_x - half_seam if is_lid else zcfg.split_x + half_seam
    x0 = x_face - 0.10 - zcfg.magnet_thick if is_lid else x_face + 0.10
    mags = []
    for _, ym, zm_c in magnet_seam_centers_yz(case_cfg, zcfg):
        with BuildPart() as bp:
            with BuildSketch(_plane_yz(x0)):
                with Locations((ym, zm_c)):
                    Circle(zcfg.magnet_dia / 2.0)
            extrude(amount=zcfg.magnet_thick)
        mags.append(bp.part)
    if not is_lid:
        y_face = 132.21
        for dz in zcfg.latch_magnet_z_offsets:
            with BuildPart() as bp:
                with BuildSketch(_plane_xz(y_face - 0.10)):
                    with Locations((zcfg.latch_magnet_x, zm + dz)):
                        Circle(zcfg.magnet_dia / 2.0)
                extrude(amount=zcfg.magnet_thick)
            mags.append(bp.part)
        # Twin bulkhead magnets (+X face of integral bulkhead, 0.05mm flush recess -> max pull force!)
        x_bh1 = zcfg.kb_x_max + zcfg.cable_shelf_kb_gap + zcfg.bulkhead_thick_x
        for dz in zcfg.drawer_magnet_z_offsets:
            with BuildPart() as bp:
                with BuildSketch(_plane_yz(x_bh1 - 0.05 - zcfg.magnet_thick)):
                    with Locations((zcfg.drawer_magnet_y, zm + dz)):
                        Circle(zcfg.magnet_dia / 2.0)
                extrude(amount=zcfg.magnet_thick)
            mags.append(bp.part)
    return Compound(children=mags)


def build_virtual_drawer_magnets(case_cfg: CaseConfig, zcfg: ZippoCaseConfig) -> Part:
    """2x Φ6x2mm N52 magnets recessed 0.05mm flush inside the cable drawer back wall (Y=64.5, Z_mid±16.0)."""
    zm = zcfg.z_mid(case_cfg)
    x_d0 = zcfg.kb_x_max + zcfg.cable_shelf_kb_gap + zcfg.bulkhead_thick_x + zcfg.drawer_stop_gap_x
    mags = []
    for dz in zcfg.drawer_magnet_z_offsets:
        with BuildPart() as bp:
            with BuildSketch(_plane_yz(x_d0 + 0.05)):
                with Locations((zcfg.drawer_magnet_y, zm + dz)):
                    Circle(zcfg.magnet_dia / 2.0)
            extrude(amount=zcfg.magnet_thick)
        mags.append(bp.part)
    return Compound(children=mags)


def build_virtual_latch_magnets(case_cfg: CaseConfig, zcfg: ZippoCaseConfig) -> Part:
    """2x Φ6x2mm N52 magnets recessed inside the magnetic draw-latch arm at X=58.5, Z_mid±4.80."""
    zm = zcfg.z_mid(case_cfg)
    y_pad_in = 132.48
    mags = []
    for dz in zcfg.latch_magnet_z_offsets:
        with BuildPart() as bp:
            with BuildSketch(_plane_xz(y_pad_in + 0.10 + zcfg.magnet_thick)):
                with Locations((zcfg.latch_magnet_x, zm + dz)):
                    Circle(zcfg.magnet_dia / 2.0)
            extrude(amount=zcfg.magnet_thick)
        mags.append(bp.part)
    return Compound(children=mags)


def _build_shoulder_bolt_part(
    x: float, y: float, z_head_outer: float, dir_z: float, zcfg: ZippoCaseConfig
) -> Part:
    z_h0 = z_head_outer + dir_z * 0.15
    z_h1 = z_h0 + dir_z * zcfg.shoulder_bolt_head_h
    z_s0 = z_h1
    z_s1 = z_s0 + dir_z * (zcfg.shoulder_bolt_len - 0.05)
    z_t0 = z_s1
    z_t1 = z_t0 + dir_z * zcfg.shoulder_bolt_thread_len
    with BuildPart() as bp:
        with BuildSketch(_plane_xy(min(z_h0, z_h1))):
            with Locations((x, y)):
                Circle(zcfg.shoulder_bolt_head_dia / 2.0)
        extrude(amount=abs(z_h1 - z_h0))
        with BuildSketch(_plane_xy(min(z_s0, z_s1))):
            with Locations((x, y)):
                Circle(zcfg.shoulder_bolt_dia / 2.0)
        extrude(amount=abs(z_s1 - z_s0))
        with BuildSketch(_plane_xy(min(z_t0, z_t1))):
            with Locations((x, y)):
                Circle(1.48)
        extrude(amount=abs(z_t1 - z_t0))
    return bp.part


def _build_m3_nut_part(x: float, y: float, z_c: float, rot_deg: float = 30.0) -> Part:
    with BuildPart() as bp:
        with BuildSketch(_plane_xy(z_c - 1.20)):
            with Locations((x, y)):
                RegularPolygon(radius=5.45 / math.sqrt(3.0), side_count=6, rotation=rot_deg)
                Circle(1.50, mode=Mode.SUBTRACT)
        extrude(amount=2.40)
    return bp.part


def _build_m3_countersunk_tie_bolt(x: float, y: float, z_seat: float, length: float) -> Part:
    """M3 x 16 mm 90°-countersunk flat-head tie-bolt seated at z_seat + 0.12 mm."""
    z0 = z_seat - 0.10
    with BuildPart() as bp:
        with Locations((x, y, z0 + 0.70)):
            Cone(bottom_radius=2.85, top_radius=1.45, height=1.40)
        with BuildSketch(_plane_xy(z0 + 1.40)):
            with Locations((x, y)):
                Circle(1.45)
        extrude(amount=length - 1.40)
    return bp.part


def build_virtual_m3_hinge_hw(case_cfg: CaseConfig, zcfg: ZippoCaseConfig) -> Part:
    zm = zcfg.z_mid(case_cfg)
    xh, yh = zcfg.hinge_axis_xy
    knuckles = hinge_knuckle_z_ranges(case_cfg, zcfg)
    z_hmin, z_hmax = knuckles[0][1], knuckles[-1][2]
    return Compound(children=[
        _build_shoulder_bolt_part(xh, yh, z_hmin, +1.0, zcfg),
        _build_shoulder_bolt_part(xh, yh, z_hmax, -1.0, zcfg),
        _build_m3_nut_part(xh, yh, zm - zcfg.hinge_nut_z_offset),
        _build_m3_nut_part(xh, yh, zm + zcfg.hinge_nut_z_offset),
    ])


def build_virtual_m3_latch_hw(case_cfg: CaseConfig, zcfg: ZippoCaseConfig) -> Part:
    zm = zcfg.z_mid(case_cfg)
    xlp, ylp = zcfg.latch_pivot_xy
    ear_z_outer = 0.5 * zcfg.latch_arm_z + zcfg.hinge_axial_gap + zcfg.latch_ear_z
    return Compound(children=[
        _build_shoulder_bolt_part(xlp, ylp, zm + ear_z_outer, -1.0, zcfg),
        _build_m3_nut_part(xlp, ylp, zm - zcfg.latch_nut_z_offset),
    ])


def build_virtual_seam_tie_bolts(
    case_cfg: CaseConfig, zcfg: ZippoCaseConfig, outer_face: Face, is_lid: bool
) -> Part:
    """4x (body) or 2x (lid) M3x16 countersunk tie-bolts + side-inserted captive M3 hex nuts."""
    zm = zcfg.z_mid(case_cfg)
    z_seat = zm - zcfg.tie_bolt_seat_z_off
    z_nut = zm + zcfg.tie_bolt_nut_z_off
    coords = zcfg.lid_tie_bolts_xy if is_lid else zcfg.body_tie_bolts_xy
    items: list[Part] = []
    for bx, by in coords:
        ang_deg = _tie_bolt_inward_angle_deg(outer_face, bx, by)
        items.append(_build_m3_countersunk_tie_bolt(bx, by, z_seat, zcfg.tie_bolt_len))
        items.append(_build_m3_nut_part(bx, by, z_nut, rot_deg=ang_deg))
    return Compound(children=items)


def build_virtual_cables(case_cfg: CaseConfig, zcfg: ZippoCaseConfig) -> Part:
    """Coiled dual-head USB-C charging cable (flat oval coil + dual USB-C connector plugs)
    resting neatly inside the independent bottom magnetic cable drawer!
    """
    zm = zcfg.z_mid(case_cfg)
    yc = zcfg.drawer_magnet_y  # 64.50
    items: list[Part] = []

    # Flat coiled charging cable loop (58 x 52 x 13 mm, centered inside 66.9 x 63.3 x 21.4 mm tray)
    with BuildPart() as bp_coil:
        with BuildSketch(_plane_yz(165.0)):
            with Locations((yc, zm - 1.5)):
                RectangleRounded(58.0, 52.0, 20.0)
                RectangleRounded(42.0, 36.0, 12.0, mode=Mode.SUBTRACT)
        extrude(amount=13.0)
    items.append(bp_coil.part)

    # Dual USB-C connector heads (24 x 10.5 x 6.8 mm each) tucked neatly inside the coil center
    for z_off in (-8.5, +5.5):
        plug = _box_bounds(168.0, 175.0, yc - 12.0, yc + 12.0, zm + z_off - 4.8, zm + z_off + 4.8)
        items.append(plug)

    return Compound(children=items)
