"""Parametric Top Shell (v4) with integrated sandwich-foam MX plate (Z=0.30..5.00),
stepped switch-clip & per-key LED pockets, exact KiCad PCB top-side SMD relief cutouts,
fuller 5.80mm curved dome roll-over, seamless flat top bezel, internal drop-in 40x16x1.5mm
OLED acrylic pocket, deep open-bottom USB-C arch, exact-aligned MJ-4PP-9 TRRS (Y=59.35),
EC11 knob well, TH5 PCB locating pin, and 4x M2x12 brass standoff sleeves + counterbores.
"""

from __future__ import annotations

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
    Location,
    Locations,
    Part,
    Plane,
    RectangleRounded,
    SlotOverall,
    chamfer,
    extrude,
    mirror,
)

from src.config import CaseConfig, load_pcb_smd_components
from src.outline import (
    build_curved_hull,
    build_keycap_well_face,
    build_outer_shell_face,
    build_pcb_pocket_face,
)


def _extrude_face_z(face: Face, z0: float, z1: float) -> Part:
    h = z1 - z0
    if h <= 0:
        raise ValueError(f"Invalid extrude height: z0={z0}, z1={z1}")
    moved = face.moved(Location((0.0, 0.0, z0)))
    return extrude(moved, amount=h)


def build_top_shell_right(geom: dict[str, Any], cfg: CaseConfig) -> Part:
    """Build native Right-Half top shell (Z = bottom_split_z .. key_bezel_top_z).

    Key v4 upgrades from real 3D-printed test-fit & PCB underside photos:
      - Exact MJ-4PP-9 TRRS barrel alignment (Y = 59.35 mm, Z = 2.50 mm, Φ10.00 mm)
      - Obsolete side-wall Reset pinhole removed (RSW1 is on PCB underside facing -Z!)
      - Integrated sandwich-foam plate ("一体化夹心棉", Z = 0.30 .. 5.00 mm = 1.50 mm MX plate
        + 3.20 mm rigid grid down to 0.30 mm above PCB top)
      - 29x stepped-wider 15.0x16.0 mm (R1.2) underside switch-clip & per-key LED pockets (Z=0.1..3.5)
      - Exact KiCad PCB top-side SMD component relief cutouts (all 30 diodes, 7 underglow LEDs,
        headers, resistors & inner electronics bay cleared at Z=0.0..2.50 mm)
      - 4x Φ3.70 mm brass standoff sleeve bores (Z=0.1..3.5) + Φ2.30 through-holes & Φ4.20x0.80 top
        counterbores at TH3, TH4, TH6, TH7 for standard M2x12.0 mm round brass standoffs!
    """
    outer_face = build_outer_shell_face(geom, cfg)
    pcb_pocket = build_pcb_pocket_face(geom, cfg)
    kc_well = build_keycap_well_face(geom, cfg)

    z_split = cfg.bottom_split_z          # -4.80
    z_foam_bot = cfg.plate_foam_bottom_z  # +0.30 (integrated sandwich-foam plate bottom!)
    z_plate_bot = cfg.plate_bottom_z      # +3.50 (1.50 mm MX snap-in plate bottom)
    z_plate_top = cfg.plate_top_z         # +5.00
    z_top = cfg.key_bezel_top_z           # +13.40 (unified seamless flat top deck!)

    # 1. Single continuous multi-station NURBS FDM-safe curved upper hull (z_split .. z_top):
    #    Uses 14 stations along parameter-locked convex power curve (D=5.40, p=2.40 -> C1 vertical
    #    tangent at waist seam, max <= 40 deg overhang / <= 0.17 mm Layer-2 step-out upside-down!).
    body = build_curved_hull(
        outer_face=outer_face,
        z_start=z_split,
        z_end=z_top,
        inset_start=0.0,
        inset_end=cfg.top_bevel_inset,
        exponent=cfg.top_bevel_exponent,
        tangent_at="start",
        n_steps=14,
        n_samples=180,
        profile=cfg.top_bevel_profile,
        ellipse_k=cfg.top_bevel_ellipse_k,
    )

    #    1b. Only apply top rim chamfer if explicitly > 0 (disabled in v4.1 so Layer 2 stays <= 38.2 deg!)
    if cfg.top_edge_chamfer > 1e-4:
        top_edges = body.edges().filter_by_position(Axis.Z, z_top - 0.05, z_top + 0.05)
        try:
            body = chamfer(top_edges, length=cfg.top_edge_chamfer)
        except Exception:
            pass

    # 2. Cut keycap well above the integrated switch plate (z_plate_top .. z_top + 4)
    kc_cut = _extrude_face_z(kc_well, z_plate_top, z_top + 4.0)
    body = body.cut(kc_cut)

    # 3. Hollow out internal PCB cavity from z_split up to z_foam_bot (+0.30 mm),
    #    leaving the 3.20 mm integrated sandwich-foam grid (Z = 0.30 .. 3.50) directly
    #    continuous with the 1.50 mm MX plate (Z = 3.50 .. 5.00)!
    pcb_cav = _extrude_face_z(pcb_pocket, z_split - 1.0, z_foam_bot)
    body = body.cut(pcb_cav)

    # 4. Hollow out internal controller, OLED, TRRS & inner electronics bay!
    ctrl_bbox = geom["controllers"][0]["pad_bbox_cad"]
    oled_hdr = geom["oled_headers"][0]["pad_bbox_cad"]
    oled_cx = oled_hdr["cx"] + cfg.oled_center_offset_x  # 18.41
    oled_cy = oled_hdr["cy"] + cfg.oled_center_offset_y  # 89.50

    z_acrylic_top = cfg.oled_acrylic_top_z        # 12.40 (underside of 1.00 mm top roof)
    z_pocket_bot = cfg.oled_pocket_bottom_z       # 10.70 (bottom rim of 1.70 mm internal acrylic pocket)
    z_oled_bot = cfg.oled_bottom_z                # 7.70 (split between lower MCU & upper OLED cavity!)

    # Scheme 1 stepped controller/OLED cavity (0 deg overhang when printed upside-down!):
    #   - Lower nice!nano zone (Z = z_split-0.5 .. 7.70): X = 8.55 .. 27.60 -> 1.20 mm solid wall to 28.80!
    #   - Upper OLED zone      (Z = 7.70 .. 10.70):       X = 8.55 .. 26.71 -> 2.09 mm solid wall to 28.80!
    ctrl_cav_x0 = 8.55
    ctrl_cav_x1_lo = cfg.ctrl_cav_x1_lower        # 27.60 (+0.25 mm clear past nice!nano 27.35)
    ctrl_cav_x1_hi = cfg.ctrl_cav_x1_upper        # 26.71 (flush with 40.6x16.6 OLED pocket right wall)
    ctrl_cav_y0 = 68.80
    ctrl_cav_y1 = 110.50  # merges cleanly with USB-C cable-boot arch at Y=108.50!
    with BuildPart() as bp_ctrl:
        # Lower nice!nano cavity (Z = z_split - 0.5 .. 7.70)
        with Locations((
            (ctrl_cav_x0 + ctrl_cav_x1_lo) / 2.0,
            (ctrl_cav_y0 + ctrl_cav_y1) / 2.0,
            (z_split - 0.5 + z_oled_bot) / 2.0,
        )):
            Box(
                ctrl_cav_x1_lo - ctrl_cav_x0,
                ctrl_cav_y1 - ctrl_cav_y0,
                z_oled_bot - (z_split - 0.5),
            )
        # Upper OLED cavity (Z = 7.65 .. 10.70, slight 0.05 mm overlap for clean boolean union)
        with Locations((
            (ctrl_cav_x0 + ctrl_cav_x1_hi) / 2.0,
            (ctrl_cav_y0 + ctrl_cav_y1) / 2.0,
            (z_oled_bot - 0.05 + z_pocket_bot) / 2.0,
        )):
            Box(
                ctrl_cav_x1_hi - ctrl_cav_x0,
                ctrl_cav_y1 - ctrl_cav_y0,
                z_pocket_bot - (z_oled_bot - 0.05),
            )
    body = body.cut(bp_ctrl.part)

    # 4b. Inner electronics clearance bay (Z = 0.00 .. 3.50 across X=5.5..28.8, Y=33.0..73.0)
    #     plus elevated TRRS jack pocket (Z = z_split .. 6.60 around MJ-4PP-9 at Y=59.35)!
    with BuildPart() as bp_inner_bay:
        # Clears EC11 body, D25, D37, R1/R2, P1/P2, J1, W1, TH1/TH2 below plate (Z = 0.0..3.50)
        with Locations(((5.50 + 28.80) / 2.0, (33.00 + 73.00) / 2.0, (0.0 + z_plate_bot) / 2.0)):
            Box(28.80 - 5.50, 73.00 - 33.00, z_plate_bot + 0.20)
        # Elevated clearance for 5.0 mm tall MJ-4PP-9 TRRS jack body centered at Y = 59.35
        with Locations((14.0, cfg.trrs_center_y + 3.0, (z_split - 0.5 + 6.6) / 2.0)):
            Box(16.0, 22.0, 6.6 - (z_split - 0.5))
    body = body.cut(bp_inner_bay.part)

    # 5. Internal drop-in 40.6 x 16.6 x 1.70 mm OLED acrylic pocket (from underside)
    #    + clean 12.6 x 31.5 mm viewing window punched through the 1.00 mm seamless top roof!
    with BuildPart() as bp_oled_pocket:
        with BuildSketch(Plane.XY.offset(z_pocket_bot - 0.20)):
            with Locations((oled_cx, oled_cy)):
                RectangleRounded(cfg.oled_cover_w, cfg.oled_cover_h, cfg.oled_cover_corner_r)
        extrude(amount=cfg.oled_cover_thick + 0.20)
    body = body.cut(bp_oled_pocket.part)

    with BuildPart() as bp_oled_win:
        with BuildSketch(Plane.XY.offset(z_acrylic_top - 0.50)):
            with Locations((oled_cx, oled_cy)):
                RectangleRounded(cfg.oled_window_w, cfg.oled_window_h, cfg.oled_window_corner_r)
        extrude(amount=cfg.oled_roof_thick + 2.50)
    body = body.cut(bp_oled_win.part)

    # 6. Top-only PCB locating pin at TH5 (47.925, 49.175) dropping cleanly out of the integrated
    #    foam plate (Z = +1.50 down to -1.35 mm, well above 406080 battery top at -5.20 mm!)
    loc_x, loc_y = cfg.pcb_locating_pin_xy
    with BuildPart() as bp_loc:
        with Locations((loc_x, loc_y, (-1.35 + 1.50) / 2.0)):
            Cylinder(radius=1.85, height=2.85)  # Φ3.7 mm pin into Φ4.1 mm TH5 PCB hole
    body = body.fuse(bp_loc.part)

    # 7. Cut 29 exact MX switch plate cutouts (14.1 x 14.1 mm through Z = 3.50 .. 5.00)
    #    AND 29 stepped-wider underside pockets (15.0 x 16.0 mm, R1.2 through Z = 0.10 .. 3.50)
    #    clearing MX bottom housings, North/South snap-in clips (15.2 mm), & per-key SK6812 LEDs!
    with BuildPart() as bp_sw:
        for sw in geom["switches"]:
            cx, cy = sw["cad_xy"]
            rot = sw["cad_rot_deg"]
            # Upper 1.50 mm snap-in plate opening (14.10 x 14.10 mm)
            with Locations(Location((cx, cy, (z_plate_bot + z_plate_top) / 2.0), (0, 0, rot))):
                Box(cfg.switch_cutout_size, cfg.switch_cutout_size, cfg.plate_thickness + 1.2)
    body = body.cut(bp_sw.part)

    with BuildPart() as bp_sw_under:
        for sw in geom["switches"]:
            cx, cy = sw["cad_xy"]
            rot = sw["cad_rot_deg"]
            p = Plane(origin=(cx, cy, z_foam_bot - 0.25), z_dir=(0, 0, 1)).rotated((0, 0, rot))
            with BuildSketch(p):
                RectangleRounded(
                    cfg.switch_clip_pocket_w,
                    cfg.switch_clip_pocket_h,
                    cfg.switch_clip_pocket_r,
                )
            extrude(amount=(z_plate_bot - (z_foam_bot - 0.25)))
    body = body.cut(bp_sw_under.part)

    # 7b. Cut exact PCB top-side SMD component relief pockets (Z = 0.00 .. 2.50 mm) into the
    #     integrated sandwich-foam plate underside (all 30 diodes, 7 underglow LEDs, headers, etc.)!
    smd_comps = load_pcb_smd_components()
    with BuildPart() as bp_smd:
        for comp in smd_comps:
            cx, cy = comp["cad_xy"]
            rot = comp["cad_rot_deg"]
            rw, rh = comp["relief_size"]
            with Locations(Location((cx, cy, (0.0 + cfg.smd_relief_top_z) / 2.0), (0, 0, rot))):
                Box(rw, rh, cfg.smd_relief_top_z + 0.20)
    body = body.cut(bp_smd.part)

    # 7c. Reinforce Band 1 (Z = 0.30 .. 3.50) around all 4 brass standoff sleeves (TH3, TH4, TH6, TH7):
    #     Fuse solid OD 6.20 mm circular sleeve bosses AFTER cutting the generous bp_sw_under & bp_smd
    #     pockets, then re-trim ONLY exact functional hardware keep-out zones (14.1 switch bodies,
    #     5.8x16.0 N/S clips, 4.2x3.8 per-key LEDs, and SMD body+0.90 mm keep-outs) so every brass
    #     standoff sleeve has thick, unbroken walls while keeping >= 0.40 mm clearance to all hardware!
    boss_r = cfg.standoff_boss_od / 2.0
    with BuildPart() as bp_st_boss:
        for sx, sy in cfg.screw_positions_xy:
            with Locations((sx, sy, (z_foam_bot + z_plate_bot) / 2.0)):
                Cylinder(radius=boss_r, height=z_plate_bot - z_foam_bot)
    body = body.fuse(bp_st_boss.part)

    # Re-trim exact functional switch-body, snap-in clip, per-key LED, and SMD keep-outs
    import math as _math

    with BuildPart() as bp_hw_keepout:
        for sw in geom["switches"]:
            cx, cy = sw["cad_xy"]
            rot = sw["cad_rot_deg"]
            rad = _math.radians(rot)
            # 14.10x14.10 MX lower housing clearance through foam layer (Z = 0.10 .. 5.20)
            with Locations(Location((cx, cy, (0.10 + z_plate_top + 0.20) / 2.0), (0, 0, rot))):
                Box(cfg.switch_cutout_size, cfg.switch_cutout_size, (z_plate_top + 0.20) - 0.10)
            # MX North/South snap-in retention clips (5.80 x 16.00 mm, Z = 2.00 .. 3.50 -> +0.40 mm margin)
            with Locations(Location((cx, cy, (2.00 + z_plate_bot) / 2.0), (0, 0, rot))):
                Box(5.80, 16.00, z_plate_bot - 2.00)
            # Per-key SK6812MINI-E LED keep-out (+0.50 mm margin around 3.2x2.8x1.4)
            lx = cx + 5.50 * _math.sin(rad)
            ly = cy - 5.50 * _math.cos(rad)
            with Locations(Location((lx, ly, 1.00), (0, 0, rot))):
                Box(4.20, 3.80, 2.00)
        # All 50 F.Cu SMD components tight keep-out (+0.45 mm XY, +0.50 mm Z above body_z)
        for comp in smd_comps:
            cx, cy = comp["cad_xy"]
            rot = comp["cad_rot_deg"]
            bw, bh, bz = comp["body_size"]
            kz = bz + 0.50
            with Locations(Location((cx, cy, kz / 2.0), (0, 0, rot))):
                Box(bw + 0.90, bh + 0.90, kz)
    body = body.cut(bp_hw_keepout.part)

    # 8. EC11 rotary encoder circular well (top) + through-plate body opening (Z = 0.10 .. 5.20)
    enc_x, enc_y = geom["encoders"][0]["cad_xy"]
    with BuildPart() as bp_enc:
        with Locations((enc_x, enc_y, (z_plate_top + z_top + 4.0) / 2.0)):
            Cylinder(radius=cfg.encoder_well_dia / 2.0, height=(z_top + 4.0 - z_plate_top))
        with Locations((enc_x, enc_y, (z_foam_bot - 0.20 + z_plate_top + 0.20) / 2.0)):
            Cylinder(
                radius=cfg.encoder_shaft_clear_dia / 2.0,
                height=(z_plate_top + 0.20) - (z_foam_bot - 0.20),
            )
    body = body.cut(bp_enc.part)

    # 9. Drill reinforced brass standoff sleeves & screw holes (v4.5 Scheme A1):
    #    - TH3, TH4, TH6 (`top_through_screw_positions_xy`, hidden under keycaps):
    #        Z = 0.10..2.85: Φ3.50 mm snug standoff sleeve (+0.15 mm/side on OD 3.20 brass)
    #        Z = 2.85..4.05: Φ2.30 mm M2 shank through-hole (1.20 mm solid vertical web!)
    #        Z = 4.05..5.00: true 90-deg conical countersink (Φ2.30 -> Φ4.20) for M2x6 KM screws
    #        Z = 5.00..15.40: Φ4.40 mm vertical screwdriver bore STRICTLY above Z = 5.00
    #    - TH7 (`top_blind_standoff_positions_xy`, exposed area below EC11 knob):
    #        100% SEAMLESS CLOSED TOP DECK (NOTHING drilled above Z = +2.85 mm!)
    #        Z = 0.10..2.85: underside blind socket Φ3.25 mm + 3 axial glue/anti-rotation flutes
    #                        (Φ0.65 mm centered on bore circumference r = 1.625 mm at 0°/120°/240°)!
    z_st_top = cfg.standoff_top_z                        # +2.85 mm
    z_cs_bot = z_plate_top - cfg.m2_top_countersink_depth  # +4.05 mm
    with BuildPart() as bp_standoff_holes:
        # 9a. 3x through-screw holes (TH3, TH4, TH6 — hidden under keycaps)
        for sx, sy in cfg.top_through_screw_positions_xy:
            with Locations((sx, sy, (z_foam_bot - 0.20 + z_st_top) / 2.0)):
                Cylinder(
                    radius=cfg.standoff_sleeve_dia / 2.0,
                    height=z_st_top - (z_foam_bot - 0.20),
                )
            with Locations((sx, sy, (z_st_top - 0.25 + z_plate_top + 0.10) / 2.0)):
                Cylinder(
                    radius=cfg.m2_screw_clearance_dia / 2.0,
                    height=(z_plate_top + 0.10) - (z_st_top - 0.25),
                )
            with Locations((sx, sy, (z_cs_bot + z_plate_top) / 2.0)):
                Cone(
                    bottom_radius=cfg.m2_screw_clearance_dia / 2.0,
                    top_radius=cfg.m2_top_countersink_dia / 2.0,
                    height=cfg.m2_top_countersink_depth,
                )
            drv_z_top = z_top + 2.00
            with Locations((sx, sy, (z_plate_top + drv_z_top) / 2.0)):
                Cylinder(
                    radius=cfg.m2_top_driver_dia / 2.0,
                    height=drv_z_top - z_plate_top,
                )

        # 9b. TH7 underside blind glue-keyed standoff socket (Z = 0.10 .. +2.85 ONLY!)
        blind_r = cfg.th7_blind_socket_dia / 2.0         # 1.625 mm (Φ3.25 mm)
        flute_r = cfg.th7_blind_flute_dia / 2.0          # 0.325 mm (Φ0.65 mm)
        blind_z0 = z_foam_bot - 0.20                     # 0.10 mm
        blind_h = z_st_top - blind_z0                    # 2.75 mm
        blind_zc = (blind_z0 + z_st_top) / 2.0
        for bx, by in cfg.top_blind_standoff_positions_xy:
            with Locations((bx, by, blind_zc)):
                Cylinder(radius=blind_r, height=blind_h)
            for k in range(cfg.th7_blind_flute_count):
                ang = _math.radians(k * (360.0 / cfg.th7_blind_flute_count))
                fx = bx + blind_r * _math.cos(ang)
                fy = by + blind_r * _math.sin(ang)
                with Locations((fx, fy, blind_zc)):
                    Cylinder(radius=flute_r, height=blind_h)
    body = body.cut(bp_standoff_holes.part)

    # 10. Sculpted port cutouts on curved outer/inner walls
    # 10a. Deep flat-backed open-bottom USB-C cable-boot arch (also exposes top-edge ON/OFF switch!)
    #      Right-handed Plane: x_dir=(1,0,0), z_dir=(0,-1,0) => y_dir=(0,0,+1); extrude(-26) goes +Y!
    usbc_x = ctrl_bbox["cx"]
    usbc_z_lo = z_split - 1.50
    usbc_z_hi = cfg.usbc_cutout_top_z
    usbc_arch_h = usbc_z_hi - usbc_z_lo
    usbc_plane = Plane(
        origin=(0.0, cfg.usbc_cutout_start_y, 0.0),
        x_dir=(1.0, 0.0, 0.0),
        z_dir=(0.0, -1.0, 0.0),
    )
    with BuildPart() as bp_usbc:
        with BuildSketch(usbc_plane):
            with Locations((usbc_x, (usbc_z_lo + usbc_z_hi) / 2.0)):
                RectangleRounded(cfg.usbc_cutout_w, usbc_arch_h, cfg.usbc_cutout_corner_r)
        extrude(amount=-26.0)
    body = body.cut(bp_usbc.part)

    # 10b. Exact-aligned wired 3.5mm TRRS barrel bore on inner wall (Y = 59.35 mm, Z = 2.50 mm!)
    inner_wall_plane = Plane(origin=(2.0, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
    if cfg.enable_trrs_cutout:
        with BuildPart() as bp_trrs:
            with BuildSketch(inner_wall_plane):
                with Locations((cfg.trrs_center_y, cfg.trrs_center_z)):
                    Circle(cfg.trrs_cutout_dia / 2.0)
            extrude(amount=14.0, both=True)
        body = body.cut(bp_trrs.part)

    # 10c. Optional legacy side-wall Reset pinhole (disabled: RSW1 is on PCB underside facing -Z!)
    if cfg.enable_side_reset_pinhole:
        rsw_y = geom["resets"][0]["cad_xy"][1]
        with BuildPart() as bp_rsw:
            with BuildSketch(inner_wall_plane):
                with Locations((rsw_y, cfg.reset_center_z)):
                    Circle(cfg.reset_pinhole_dia / 2.0)
            extrude(amount=14.0, both=True)
        body = body.cut(bp_rsw.part)

    # 10d. Optional legacy side-wall power switch slot (disabled)
    if cfg.enable_side_power_switch:
        with BuildPart() as bp_pwr:
            with BuildSketch(inner_wall_plane):
                with Locations((cfg.power_switch_y, cfg.power_switch_center_z)):
                    SlotOverall(cfg.power_switch_slot_len, cfg.power_switch_slot_h)
            extrude(amount=14.0, both=True)
        body = body.cut(bp_pwr.part)

    return body


def build_top_shell_left(top_right: Part, geom: dict[str, Any]) -> Part:
    """Mirror Right-Half top shell across X = W/2 to produce Left-Half top shell."""
    w = geom["pcb_bbox_mm"]["width"]
    return mirror(top_right, about=Plane.YZ.offset(w / 2.0))


def build_oled_acrylic_cover(geom: dict[str, Any], cfg: CaseConfig) -> Part:
    """Internal drop-in smoked acrylic OLED protection plate (40.0 x 16.0 x 1.50 mm, R2.0 corners)."""
    oled_hdr = geom["oled_headers"][0]["pad_bbox_cad"]
    oled_cx = oled_hdr["cx"] + cfg.oled_center_offset_x
    oled_cy = oled_hdr["cy"] + cfg.oled_center_offset_y
    z_bot = cfg.oled_acrylic_bottom_z  # 10.90 mm
    with BuildPart() as bp:
        with BuildSketch(Plane.XY.offset(z_bot)):
            with Locations((oled_cx, oled_cy)):
                RectangleRounded(cfg.oled_acrylic_w, cfg.oled_acrylic_h, cfg.oled_acrylic_corner_r)
        extrude(amount=cfg.oled_acrylic_thick)
    return bp.part


def build_fit_check_controller_corner(top_right: Part) -> Part:
    """Quick 15-minute print test slice of the upper-inner corner (internal 40x16 OLED pocket +
    deep USB-C arch + exact Y=59.35 TRRS + EC11 + integrated foam plate + TH3/TH7 standoff sleeves).
    """
    with BuildPart() as bp_crop:
        with Locations((18.0, 78.0, 4.5)):
            Box(58.0, 100.0, 40.0)
    res = top_right.intersect(bp_crop.part)
    if hasattr(res, "solids"):
        sols = res.solids()
        if sols:
            return max(sols, key=lambda s: s.volume)
    return res
