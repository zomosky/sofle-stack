"""Centralized parametric configuration for the Sofle RGB v2.1 case.

All user-editable dimensions are defined in `CaseConfig` (millimeters).
Modify values here and re-run `scripts/build_all.py` to regenerate STEP, STL, and
Blender verification assemblies automatically.

Z-datum convention:
    Z = 0.0 mm  -> Top surface of the 1.6 mm Sofle RGB v2.1 PCB.
    Z < 0.0 mm  -> Below PCB (PCB body, hotswap sockets, 406080 battery bay, bottom plate).
    Z > 0.0 mm  -> Above PCB (integrated sandwich-foam plate, bezel, internal OLED acrylic, keycaps).
"""

from __future__ import annotations

import functools
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
GEOMETRY_JSON = ROOT / "reference" / "sofle_rgb_v21_geometry.json"
KICAD_PCB_PATH = ROOT / "reference" / "SofleKeyboard.kicad_pcb"


@dataclass
class CaseConfig:
    # -------------------------------------------------------------------------
    # 1. Printing tolerances & integrated sandwich-foam plate (Bambu X2D + PETG / ASA)
    # -------------------------------------------------------------------------
    pcb_thickness: float = 1.6
    pcb_xy_clearance: float = 0.35          # radial clearance around PCB Edge.Cuts
    switch_cutout_size: float = 14.10       # 14.0 mm nominal + 0.10 mm PETG/ASA compensation
    plate_thickness: float = 1.50           # standard MX snap-in thickness (Z = 3.50..5.00)
    plate_top_z: float = 5.00               # standard MX PCB-top to plate-top height
    # Integrated sandwich-foam plate:
    # Thickens the plate grid downward from Z=3.50 to Z=0.30 (4.70 mm total rigid grid),
    # with stepped underside switch-clip/LED pockets and exact KiCad SMD relief cutouts.
    plate_foam_bottom_z: float = 0.30       # 0.30 mm clearance above PCB top surface
    switch_clip_pocket_w: float = 15.00     # underside pocket local-X width (clears 13.9 MX body)
    switch_clip_pocket_h: float = 16.00     # underside pocket local-Y span (clears 15.2 clips + per-key LED)
    switch_clip_pocket_r: float = 1.20      # corner radius (leaves >=0.63 mm solid wall at TH3 sleeve)
    smd_relief_top_z: float = 2.50          # top Z of underside PCB SMD relief cutouts (Z=0.0..2.5)

    # -------------------------------------------------------------------------
    # 2. Outer shell sculpting & FDM-safe continuous curved transitions
    # -------------------------------------------------------------------------
    # Both top (printed upside-down) and bottom (printed bottom-down) use smooth convex power
    # curves built via parameter-locked analytical inward normals with ZERO extra bed-edge chamfer
    # so Layer 2 (0.20 mm) step-out stays strictly <= 0.17 mm (max overhang <= 40.5 deg on 0.4 mm
    # nozzle — solid layer adhesion, zero detachment, zero outer-wall support).
    top_bevel_inset: float = 5.40           # visibly full convex upper curve horizontal inset
    top_bevel_profile: str = "power"        # FDM-safe convex power curve (<=40 deg everywhere)
    top_bevel_ellipse_k: float = 0.94       # unused when profile="power"
    top_bevel_exponent: float = 2.40        # tan(theta_nom) = 2.40*5.40/18.20 = 0.712 -> ~35.5-39.5 deg
    top_edge_chamfer: float = 0.00          # ZERO extra top chamfer so Layer 2 stays <= 40 deg
    bottom_bevel_inset: float = 4.10        # fuller curved lower hull (max overhang <= 40.5 deg)
    bottom_bevel_exponent: float = 1.45     # smooth pillowed lower curve (vertical tangent at seam)
    bottom_edge_chamfer: float = 0.00       # ZERO extra bottom chamfer so Layer 2 stays <= 40.5 deg!
    key_bezel_top_z: float = 13.40          # ONE seamless flat top plane across keys, OLED & encoder!
    keycap_well_clearance: float = 1.35     # horizontal clearance from keycap skirt to bezel inner wall
    keycap_1u_base: float = 18.20           # Cherry/OEM 1U base width
    keycap_15u_length: float = 27.60        # SW26 1.5U thumb keycap base length

    # -------------------------------------------------------------------------
    # 3. Roomy below-PCB hotswap clearance & 406080 / 405080 (2500-3000mAh) battery bay
    # -------------------------------------------------------------------------
    hotswap_protrusion: float = 2.50        # generous Kailh MX hotswap + solder pins/tape (Z=-1.6..-4.1)
    battery_top_gap: float = 1.10           # protective Poron/air gap above LiPo -> battery_top_z = -5.20
    # Target battery: 406080 3500mAh LiPo (actual cell 81.0 x 60.0 x 3.9 mm + Kapton tape + wire bend)
    battery_nom_len: float = 81.0
    battery_nom_wid: float = 60.0
    battery_nom_thick: float = 3.9
    battery_bay_len: float = 85.0           # +4.0 mm length margin for 81mm cell + Kapton + short-edge wire bend
    battery_bay_wid: float = 62.0           # +2.0 mm width margin
    battery_bay_depth: float = 5.20         # 3.9 mm cell + 1.3 mm EVA foam/swelling -> bottom_z = -10.40
    # Centered at (70.0, 52.5) -> X in [27.5, 112.5], Y in [21.5, 83.5]:
    # Clears TH3/TH4/TH6/TH7 centers by >=6.17 mm (pad gap >=3.57 mm), inside lip by >=4.41 mm!
    battery_center_xy: tuple[float, float] = (70.0, 52.5)
    bottom_floor_under_battery: float = 2.40  # -> bottom_outer_z = -12.80 (total height 26.20 mm)
    bottom_split_z: float = -4.80           # clean seam below hotswap sockets (lower hull H = 8.00 mm)
    bottom_lip_height: float = 1.00         # internal locating step on bottom plate (-4.80..-3.80)
    bottom_lip_clearance: float = 0.25      # radial fit clearance for bottom lip

    # -------------------------------------------------------------------------
    # 4. Controller (low-profile 12P), OLED & INTERNAL drop-in 40x16x1.5mm acrylic plate
    # -------------------------------------------------------------------------
    controller_header_h: float = 5.60       # low-profile/trimmed 12P socket height
    controller_pcb_thick: float = 1.60
    oled_pcb_gap_above_mcu: float = 0.50    # air gap between nice!nano top and OLED carrier PCB
    oled_deck_top_z: float = 13.40          # FLUSH & SEAMLESS with key_bezel_top_z (ZERO tower!)
    oled_roof_thick: float = 1.00           # solid seamless top bezel roof over internal acrylic
    oled_window_w: float = 12.60            # crisp viewing window punched through top roof
    oled_window_h: float = 31.50            # covers 29.0mm OLED active glass (+1.25mm top/bot)
    oled_window_corner_r: float = 0.80      # subtle rounded corners on viewing window
    oled_acrylic_w: float = 16.00           # user's exact 40.0 x 16.0 x 1.50 mm acrylic plate
    oled_acrylic_h: float = 40.00
    oled_acrylic_thick: float = 1.50
    oled_acrylic_corner_r: float = 2.00
    oled_cover_w: float = 16.60             # internal drop-in pocket width (+0.30 mm/side clearance)
    oled_cover_h: float = 40.60             # internal drop-in pocket length (+0.30 mm/side clearance)
    oled_cover_corner_r: float = 2.20       # internal drop-in pocket corner radius
    oled_cover_thick: float = 1.70          # internal pocket depth (Z = 10.70 .. 12.40 mm)
    oled_center_offset_y: float = 17.35     # J3(72.15) + 17.35 -> oled_cy = 89.50 (clears USB-C!)
    oled_center_offset_x: float = 0.00      # aligned dead-center with J3 (18.41 mm)
    # Closed solid OLED side partition wall (Scheme 1: 1.20 mm lower = 3 perims / 2.09 mm upper = 5 perims!)
    oled_side_kc_well_xmin: float = 28.80   # Column-1 inner keycap-well edge (+0.50 mm to 18.2 mm keycaps)
    ctrl_cav_x1_lower: float = 27.60        # nice!nano zone Z<=7.70 (+0.25 mm past 27.35 -> 1.20 mm solid wall!)
    ctrl_cav_x1_upper: float = 26.71        # OLED zone Z=7.70..10.70 (flush w/ 40.6x16.6 pocket -> 2.09 mm wall!)

    # -------------------------------------------------------------------------
    # 5. EC11 rotary encoder cutout
    # -------------------------------------------------------------------------
    encoder_well_dia: float = 20.60         # fits Φ18-19mm knob with >=0.8mm radial gap, clears SW19
    encoder_shaft_clear_dia: float = 18.60  # clears EC11 12.0x12.5mm body diagonal (17.33mm)
    encoder_knob_dia: float = 19.00         # reference knob diameter for Blender check
    encoder_knob_h: float = 14.50

    # -------------------------------------------------------------------------
    # 6. Wired TRRS (aligned to MJ-4PP-9 barrel Y=59.35!), USB-C arch & PCB-underside RSW1/MX1.25/ON-OFF
    # -------------------------------------------------------------------------
    enable_trrs_cutout: bool = True         # wired TRRS support on inner wall
    # Exact MJ-4PP-9 TRRS barrel centerline verified from SofleKeyboard.kicad_pcb & brown test-fit photo:
    # Local pegs at x = -1.75 mm -> after +90 deg rot: Y_cad = 61.10 - 1.75 = 59.35 mm!
    trrs_center_y: float = 59.35
    trrs_center_z: float = 2.50             # MJ-4PP-9 barrel center above PCB top
    trrs_cutout_dia: float = 10.00          # concentric 0.80 mm radial clearance around Φ8.4 plug barrel
    trrs_plug_barrel_dia: float = 8.40      # reference molded 3.5mm TRRS plug barrel for BVH check

    # Exact nice!nano USB-C receptacle & thick charging cable boot geometry
    usbc_center_x: float = 18.35            # matches U1 pad_bbox_cad cx (18.3494 mm)
    usbc_center_z: float = 4.00             # face-down nice!nano USB-C center on 5.6mm header
    usbc_receptacle_front_y: float = 109.75 # USB-C metal shell front opening face Y
    usbc_cable_boot_w: float = 13.00        # realistic thick molded USB-C charging cable boot width
    usbc_cable_boot_h: float = 7.50         # realistic thick molded USB-C charging cable boot height
    usbc_cable_boot_len: float = 22.00      # boot length extending outward from receptacle front face
    usbc_cutout_w: float = 16.00            # wide open-bottom arch (>=1.50 mm/side clearance to 13mm boot)
    usbc_cutout_top_z: float = 9.20         # arch ceiling (>=1.45 mm above 7.75mm boot, 1.5mm below acrylic!)
    usbc_cutout_corner_r: float = 3.00      # smooth top arch corner radius
    usbc_cutout_start_y: float = 108.50     # cuts flat-backed straight to receptacle front face
    usbc_bottom_notch_depth: float = 1.20   # matching relief notch on bottom shell top rim

    # Optional side-wall cutouts (disabled by default; reset & power switch live on PCB underside)
    enable_side_reset_pinhole: bool = False
    reset_pinhole_dia: float = 3.20
    reset_center_z: float = 2.20
    enable_side_power_switch: bool = False
    power_switch_y: float = 78.50
    power_switch_slot_len: float = 10.50
    power_switch_slot_h: float = 4.20
    power_switch_center_z: float = 1.40

    # PCB-underside RSW1 Reset button (7.90, 69.25) facing -Z -> Captive Recessed Plunger
    # All angles are 45-deg self-supporting FDM geometry; button face sits 0.45 mm recessed below
    # Z = -12.80 (no desk/magnetic-dock accidental presses), clicks RSW1 cleanly with a fingertip.
    reset_bottom_xy: tuple[float, float] = (7.90, 69.25)
    rsw1_actual_height: float = 2.50        # 3x6x2.5mm SMD tact switch (tip Z = -4.10)
    reset_dish_dia: float = 7.80            # 45-deg exterior finger-guide dish (Z=-12.80..-11.90, >=2.9mm rim)
    reset_dish_depth: float = 0.90          # (7.80 - 6.00)/2 = 0.90 mm exact 45-deg chamfer
    reset_bore_dia: float = 6.00            # cylindrical guide bore (Z = -11.90..-9.20)
    reset_seat_z_bot: float = -9.20         # 45-deg internal captive retention cone bottom
    reset_seat_z_top: float = -7.60         # 45-deg internal captive retention cone top (Φ6.00 -> Φ9.20)
    reset_chamber_dia: float = 9.20         # upper flange chamber (Z = -7.60..-4.80)
    reset_plunger_recess: float = 0.45      # button face rests at Z = -12.35 mm (0.45 mm sub-flush!)
    reset_plunger_shaft_dia: float = 5.50   # 0.25 mm/side smooth sliding clearance in Φ6.00 bore
    reset_plunger_flange_dia: float = 8.50  # captive retention flange (45-deg bevel Φ5.50->Φ8.50 over 1.50mm)
    reset_plunger_flange_h: float = 1.20    # cylindrical flange thickness (Z = -7.65..-6.45)
    reset_plunger_stem_dia: float = 3.40    # upper actuator stem contacting RSW1 tact button
    reset_plunger_top_z: float = -4.40      # 0.30 mm resting air gap below -4.10 RSW1 tip (crisp ~0.6mm click!)
    reset_lip_relief_y_range: tuple[float, float] = (63.50, 75.50)  # inner-edge locating lip relief
    # Legacy slot aliases kept for compatibility
    reset_bottom_slot_w: float = 5.20
    reset_bottom_slot_h: float = 8.20
    reset_bottom_recess_w: float = 7.80
    reset_bottom_recess_h: float = 10.80
    reset_bottom_recess_depth: float = 2.20

    # Real PCB-underside white MX1.25 2P battery socket (18.4, 98.5) + top-edge ON/OFF switch (18.4, 107.0)
    mx125_socket_xy: tuple[float, float] = (18.40, 98.50)
    onoff_switch_xy: tuple[float, float] = (18.40, 107.00)
    mx125_pocket_x_range: tuple[float, float] = (10.50, 26.50)
    mx125_pocket_y_range: tuple[float, float] = (86.00, 109.50)
    mx125_pocket_bottom_z: float = -8.60    # generous depth below MX1.25 socket+plug (-5.20) & ON/OFF (-4.20)
    battery_wire_channel_x_range: tuple[float, float] = (19.00, 29.00)  # wide short-edge exit (>=7.2mm clear of RSW1)
    battery_wire_channel_y_range: tuple[float, float] = (60.00, 88.00)  # opens across upper-mid 60mm edge (>=8.9mm clear of M6)

    # ALPS Alpine SSSS811101 SMD slide power switch & ZERO-REPRINT add-on guided slider (v4.5 add-on)
    # Mounted on PCB underside (Z = -1.60..-3.00), front face flush with PCB edge Y = 109.425 mm.
    alps_center_x: float = 18.35            # centered with U1/USB-C arch (X = 18.35 mm)
    alps_pcb_front_y: float = 109.425       # rigid FR-4 PCB front edge Y (body Y = 106.825..109.425)
    alps_body_w: float = 6.70               # ALPS SSSS811101 body X width
    alps_body_d: float = 2.60               # ALPS SSSS811101 body Y depth
    alps_body_h: float = 1.40               # ALPS SSSS811101 body Z height (Z = -1.60..-3.00)
    alps_knob_w: float = 1.10               # actuator knob X width
    alps_knob_h: float = 1.10               # actuator knob Z height (Z = -2.85..-1.75, center -2.30)
    alps_knob_len: float = 1.50             # actuator knob +Y protrusion (Y = 109.425..110.925)
    alps_travel: float = 1.50               # total stroke: ON = 17.60 mm, OFF = 19.10 mm (±0.75 mm)

    # Zero-reprint guided power slider (drops into ALREADY-PRINTING v4.5 USB-C arch & MX1.25 step!)
    power_slider_sled_w: float = 13.00      # ~0.37 mm smooth lateral stop clearance vs top arch R3.0 fillet at ON/OFF!
    power_slider_z_bot: float = -5.85       # 0.15 mm smooth glide on -6.00 arch floor (1.10mm side chamfers)
    power_slider_z_sled_top: float = -3.40  # 0.40 mm clearance below ALPS body (-3.00)
    power_slider_hook_z_bot: float = -8.45  # 2.45 mm deep rear captive hook behind Y=109.50 step (0.15mm on -8.60 floor!)
    power_slider_hook_w: float = 12.00      # rear hook X width (Y = 107.00..109.25, prevents +Y pull-out!)
    power_slider_hook_y_range: tuple[float, float] = (107.00, 109.25)
    power_slider_antilift_w: float = 9.60   # anti-lift PCB lock block width (clears 12P solder pins by >=1.40 mm!)
    power_slider_antilift_y_front: float = 106.50  # 45-deg ramp start (clears back-mount ALPS body >=0.32 mm)
    power_slider_antilift_y_back: float = 101.80   # 0.70 mm ahead of MX1.25 2P (101.10)
    power_slider_antilift_z_top: float = -1.85     # 0.25 mm below rigid PCB (-1.60) -> 10x anti-cam-out safety!
    power_slider_ski_z_top: float = -6.30          # 1.10 mm clear below MX1.25 2P plug (-5.20), 2.15 mm thick ski
    power_slider_ski_y_back: float = 96.50         # 12.75 mm extended rear anchor tail (prevents front tipping!)
    power_slider_fork_slot_w: float = 1.35  # +0.125 mm/side snug U-fork on 1.10 ALPS knob (Z=-3.40..-1.80)
    power_slider_fork_z_top: float = -1.80  # 0.20 mm clearance below PCB bottom (-1.60)
    power_slider_bumper_x_offset: float = 4.75  # dual front-of-PCB bumpers flanking switch body (X_local = ±4.75)
    power_slider_bumper_y_back: float = 109.75  # 0.325 mm in front of rigid PCB edge (109.425)
    power_slider_bumper_z_top: float = -0.35    # 0.60 mm clearance below thick USB-C boot (+0.25)
    power_slider_tab_w: float = 5.40        # sleek recessed thumb tab width with 3 recessed V-grooves
    power_slider_tab_z_top: float = -2.00   # 2.25 mm clearance below thick USB-C boot (+0.25)!
    power_slider_front_y: float = 119.80    # snag-free flush front face inside curved outer wall (~120.3 mm)

    # Purpose-built TPU (95A/90A) Hollow Elastomeric Dual-Seal-Ring TRRS Dust Plug (zero-reprint add-on #2)
    # Universal — print 2x upright flat on Z=0 in TPU (5.40 mm tall, max 45 deg overhang, 0 supports!).
    # Stops 0.40 mm clear in front of MJ-4PP-9 bushing (X=+4.90) with NO fragile dummy pin!
    trrs_dust_plug_barrel_dia: float = 9.60       # 0.20 mm/side compliance clearance inside Φ10.00 shell bore
    trrs_dust_plug_lip_od: float = 10.20          # 2x 45-deg chevron sealing lips (+0.10 mm/side TPU compression)
    trrs_dust_plug_lip_crest_w: float = 0.40      # flat crest width per chevron lip (1.00 mm total width w/ ramps)
    trrs_dust_plug_lip_xs: tuple[float, float] = (1.00, 3.00)  # X centers of the 2 circumferential sealing lips
    trrs_dust_plug_outer_x: float = -0.90         # flush/sub-flush to outer curved wall at top of bore (-0.89)
    trrs_dust_plug_inner_x: float = 4.50          # 5.40 mm total length, 0.40 mm clear of MJ-4PP-9 bushing (4.90)
    trrs_dust_plug_nose_chamfer: float = 0.60     # 45-deg insertion lead-in chamfer (Φ9.60 -> Φ8.40, X=3.90..4.50)
    trrs_dust_plug_cup_dia: float = 5.20          # hollow back compliance cup bore (2.20 mm supple elastomeric wall)
    trrs_dust_plug_cup_start_x: float = 1.30      # cup depth 3.20 mm (X=1.30..4.50, 1.20 mm web behind pull groove)
    trrs_dust_plug_slot_w: float = 1.50           # fingernail pull groove width on outer face (-0.90)
    trrs_dust_plug_slot_depth: float = 1.00       # pull groove depth (X = -0.90 .. +0.10)
    trrs_dust_plug_slot_len: float = 6.40         # pull groove length
    trrs_dust_plug_outer_chamfer: float = 0.40    # 45-deg outer rim bevel (Φ8.80 -> Φ9.60, zero elephant's foot)
    trrs_jack_bore_dia: float = 3.50              # real hollow MJ-4PP-9 female 3.5 mm bore diameter
    trrs_jack_bore_depth: float = 11.50           # female jack bore X = +4.90 .. +16.40 mm

    # -------------------------------------------------------------------------
    # 6b. Screwless Self-Locking EC11 Rotary Encoder Knob
    # -------------------------------------------------------------------------
    # Self-Locking EC11 Rotary Encoder Knob (screwless compliant split-collet D-bore, 0 supports)
    ec11_knob_od: float = 19.00                   # 0.80 mm/side radial gap inside Φ20.60 encoder well
    ec11_knob_h: float = 14.50                    # Z = 7.50 .. 22.00 mm (1.00 mm click travel above Z=6.50 body)
    ec11_knob_z_bot: float = 7.50                 # resting skirt bottom Z (clicks down to Z=7.00 mm)
    ec11_shaft_dia: float = 6.00                  # standard EC11 Φ6.0 mm D-shaft
    ec11_shaft_flat_dist: float = 4.50            # standard EC11 4.5 mm across flat
    ec11_knob_bore_dia: float = 6.08              # compliant split-collet nominal D-bore diameter
    ec11_knob_bore_flat_dist: float = 4.56        # compliant split-collet across-flat distance
    ec11_knob_bore_depth: float = 11.20           # 3.30 mm solid roof under top finger-spin dish
    ec11_knob_leadin_chamfer: float = 0.60        # bottom D-bore insertion lead-in chamfer
    ec11_knob_flex_beam_thick: float = 1.20       # elastic flexing spring beam behind flat wall
    ec11_knob_flex_slot_w: float = 1.00           # crescent relief slot width behind flexing beam
    ec11_knob_flex_preload: float = 0.16          # inward elastic preload contact pad on D-flat
    ec11_knob_crush_rib_protrusion: float = 0.12  # 2x axial micro-crush ribs on opposite cylindrical wall
    ec11_knob_flute_count: int = 24               # 24 sculpted helical/chevron architectural flutes
    ec11_knob_flute_depth: float = 0.65           # tactile flute radial depth
    ec11_knob_twist_deg: float = 22.0             # helical/chevron flute twist angle (<=42 deg overhang)
    ec11_knob_crown_chamfer: float = 1.40         # crisp 45-deg stepped upper crown bevel
    ec11_knob_top_dish_depth: float = 0.80        # ergonomic shallow concave finger-spin top dish

    # -------------------------------------------------------------------------
    # 7. HIDDEN internal back-to-back magnets (Φ6×2) & 4-corner displaced silicone feet
    # -------------------------------------------------------------------------
    magnet_internal_hidden: bool = True     # upward-opening internal pockets; smooth closed exterior!
    magnet_skin_thickness: float = 0.70     # closed bottom exterior skin below magnets (Z=-12.8..-12.1)
    magnet_dia: float = 6.20                # Φ6.0 mm nominal + 0.20 mm drop-in clearance
    magnet_depth: float = 2.15              # 2.0 mm magnet height (+0.15 mm retention margin)
    magnet_pry_notch_w: float = 2.50        # tiny side removal notch (like Teardown Photo 4)
    magnet_pry_notch_len: float = 3.00      # radial notch extension from pocket rim for tweezers
    # 6 balanced internal magnets wrapping the 406080 (85x62) battery bay:
    # ALL 6 verified >=7.0 mm inside lip_inner & >=4.91 mm clear of battery/MX1.25/wire/RSW1/standoffs/feet!
    magnet_positions_xy: tuple[tuple[float, float], ...] = (
        (66.0, 97.5),    # M1: top-inner-mid (above battery, clear of TH3)
        (106.0, 96.5),   # M2: top-outer-mid (above battery, clear of TH4)
        (132.0, 66.0),   # M3: outer-mid pinky (right of battery, between TH4 & TH6)
        (122.0, 36.0),   # M4: bottom-outer (6.4mm clear of 85mm bay, 5.2mm clear of TH6, 4.9mm clear of Corner 3)
        (20.0, 15.0),    # M5: bottom-inner thumb (clear of TH7 & Corner 4)
        (18.0, 48.0),    # M6: inner-mid (6.4mm clear of bay, 8.9mm clear of wire channel, 13.9mm clear of RSW1)
    )

    foot_dia: float = 8.00                  # nominal Φ8×2.5 mm semicircular silicone foot
    foot_mount_dia: float = 8.40            # shallow alignment recess to stick the foot
    foot_mount_depth: float = 0.60          # foot protrudes 1.90 mm below bottom face
    foot_avoid_dia: float = 9.40            # mating avoidance dimple on opposite half (+0.7mm radial)
    foot_avoid_depth: float = 2.40          # > 1.90 mm protrusion -> 0.50 mm clearance when docked!
    # 4 TRUE OUTER CORNER pairs: (spot_A, spot_B) matching Photo 2!
    foot_pairs_xy: tuple[tuple[tuple[float, float], tuple[float, float]], ...] = (
        ((11.5, 105.5), (24.0, 106.5)),     # Corner 1: top-inner OLED corner (spacing 12.54 mm)
        ((139.5, 100.0), (127.5, 103.0)),   # Corner 2: top-outer pinky corner (spacing 12.37 mm)
        ((140.0, 31.0), (128.5, 24.5)),     # Corner 3: bottom-outer pinky corner (spacing 13.21 mm)
        ((12.5, 0.0),   (5.5, 12.0)),       # Corner 4: bottom-inner thumb tip corner (spacing 13.89 mm)
    )

    # -------------------------------------------------------------------------
    # 8. Fasteners: 4x M2 x 12.0 mm round brass standoffs + top/bottom M2x6 KM countersunk screws
    # -------------------------------------------------------------------------
    # Standard M2 female-female round brass standoffs (OD 3.2 mm, L = 12.0 mm) passing cleanly
    # through the 4 official Φ4.1 mm Sofle PCB holes (TH3, TH4, TH6, TH7) and reinforced Φ3.50
    # integrated-foam sleeve bosses (Z = -9.15 .. +2.85 mm):
    #   - Top clamping shelf Z = +2.85..+5.00 (2.15 mm thick) with true 90-deg KM countersink
    #     (Φ4.20 -> Φ2.30, Z = 4.05..5.00) -> 1.20 mm solid vertical web at inner bore, 2.15 mm
    #     at outer rim, >= 1.28 mm radial plate wall to all 14.1 switch cutouts, 3.90 mm M2x6 engagement!
    #   - Bottom clamping shelf Z = -12.80..-9.15 (3.65 mm thick, 1.55..2.75 mm solid web above c-sink).
    standoff_od: float = 3.20               # standard round M2 brass standoff OD (passes Φ4.1 PCB hole)
    standoff_sleeve_dia: float = 3.50       # snug +0.15 mm/side slip bore through reinforced foam boss
    standoff_boss_od: float = 6.20          # protective solid circular boss OD in foam layer (Z=0.30..3.50)
    standoff_top_z: float = 2.85            # flat top seat Z inside thickened plate (2.15 mm clamping shelf)
    standoff_bottom_z: float = -9.15        # flat seat Z in bottom plate (= standoff_top_z - 12.00)
    standoff_seat_pad_od: float = 5.20      # flat boss/seat diameter on bottom plate interior
    m2_screw_clearance_dia: float = 2.30    # M2 through-hole in clamping shelf & bottom seat
    m2_top_countersink_dia: float = 4.20    # 90-deg KM conical countersink top rim at Z = 5.00
    m2_top_countersink_depth: float = 0.95  # (4.20 - 2.30)/2 = 0.95 mm exact 45-deg cone (Z = 4.05..5.00)
    m2_top_driver_dia: float = 4.40         # screwdriver access bore STRICTLY above Z = 5.00 (clears Φ4.2)
    m2_countersink_dia: float = 4.50        # bottom M2x6 countersunk screw pocket diameter
    # 4 official Φ4.1 mm PCB mounting holes (all 4 used for bottom shell & M2x12 brass standoffs)
    screw_positions_xy: tuple[tuple[float, float], ...] = (
        (47.875, 89.675),  # TH3 (Φ4.1 PCB hole — top M2x6 KM screw hidden under keycaps)
        (124.125, 84.975), # TH4 (Φ4.1 PCB hole — top M2x6 KM screw hidden under keycaps)
        (124.075, 46.725), # TH6 (Φ4.1 PCB hole — top M2x6 KM screw hidden under keycaps)
        (20.90, 27.75),    # TH7 (Φ4.1 PCB hole — seamless closed top + blind glue socket)
    )
    # Mounting split:
    # - TH3, TH4, TH6: top through-holes + 90-deg KM countersinks (hidden under keycaps)
    # - TH7: seamless closed top deck + snug Φ3.25 underside blind socket w/ 3 glue flutes
    top_through_screw_positions_xy: tuple[tuple[float, float], ...] = (
        (47.875, 89.675),  # TH3
        (124.125, 84.975), # TH4
        (124.075, 46.725), # TH6
    )
    top_blind_standoff_positions_xy: tuple[tuple[float, float], ...] = (
        (20.90, 27.75),    # TH7
    )
    th7_blind_socket_dia: float = 3.25      # snug fit on OD 3.20 brass standoff for 401/epoxy bonding
    th7_blind_flute_count: int = 3          # 3 axial glue/anti-rotation flutes at 0 / 120 / 240 deg
    th7_blind_flute_dia: float = 0.65       # flute diameter centered on bore circumference r = 1.625 mm
    # Top-only PCB locating pin at TH5 (drops from integrated foam plate Z=0.30 to Z=-1.35 above battery!)
    pcb_locating_pin_xy: tuple[float, float] = (47.925, 49.175)

    # Computed Z levels
    @property
    def pcb_bottom_z(self) -> float:
        return -self.pcb_thickness

    @property
    def plate_bottom_z(self) -> float:
        return self.plate_top_z - self.plate_thickness

    @property
    def oled_bottom_z(self) -> float:
        return self.controller_header_h + self.controller_pcb_thick + self.oled_pcb_gap_above_mcu

    @property
    def oled_acrylic_top_z(self) -> float:
        return self.oled_deck_top_z - self.oled_roof_thick

    @property
    def oled_acrylic_bottom_z(self) -> float:
        return self.oled_acrylic_top_z - self.oled_acrylic_thick

    @property
    def oled_pocket_bottom_z(self) -> float:
        return self.oled_acrylic_top_z - self.oled_cover_thick

    @property
    def battery_top_z(self) -> float:
        return self.pcb_bottom_z - self.hotswap_protrusion - self.battery_top_gap

    @property
    def battery_bottom_z(self) -> float:
        return self.battery_top_z - self.battery_bay_depth

    @property
    def bottom_outer_z(self) -> float:
        return self.battery_bottom_z - self.bottom_floor_under_battery

    @property
    def magnet_bottom_z(self) -> float:
        return self.bottom_outer_z + self.magnet_skin_thickness


def load_pcb_geometry(path: Path = GEOMETRY_JSON) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_kicad_sexpr(text: str) -> list[Any]:
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c in "()":
            tokens.append(c)
            i += 1
        elif c == '"':
            j = i + 1
            buf: list[str] = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    break
                else:
                    buf.append(text[j])
                    j += 1
            tokens.append('"' + "".join(buf) + '"')
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in " \t\r\n()":
                j += 1
            tokens.append(text[i:j])
            i = j
    stack: list[list[Any]] = [[]]
    for tok in tokens:
        if tok == "(":
            new_list: list[Any] = []
            stack[-1].append(new_list)
            stack.append(new_list)
        elif tok == ")":
            stack.pop()
        else:
            stack[-1].append(tok[1:-1] if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"' else tok)
    return stack[0][0]


def _kicad_child(node: list[Any], tag: str) -> list[Any] | None:
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == tag:
            return item
    return None


@functools.lru_cache(maxsize=1)
def load_pcb_smd_components(kicad_path: Path = KICAD_PCB_PATH) -> tuple[dict[str, Any], ...]:
    """Extract all top-side (F.Cu) SMD diodes, underglow LEDs, headers, resistors & misc pads
    directly from `SofleKeyboard.kicad_pcb` in exact native Right-Half CAD coordinates.

    Used by BOTH `case_top.py` (underside relief cutouts in the integrated sandwich-foam plate)
    and `components.py` (virtual top-side SMD mesh for Blender BVH clearance verification).
    """
    tree = _parse_kicad_sexpr(kicad_path.read_text(encoding="utf-8"))

    # Match parse_sofle_pcb.py Edge.Cuts bounding box exactly
    xs: list[float] = []
    ys: list[float] = []
    for item in tree[1:]:
        if not isinstance(item, list) or not item:
            continue
        ln = _kicad_child(item, "layer")
        if not ln or ln[1] != "Edge.Cuts":
            continue
        if item[0] == "gr_line":
            s = _kicad_child(item, "start")
            e = _kicad_child(item, "end")
            if s and e:
                xs.extend([float(s[1]), float(e[1])])
                ys.extend([float(s[2]), float(e[2])])
    x_min = min(xs)
    y_max = max(ys)

    def to_cad(kx: float, ky: float) -> tuple[float, float]:
        return (round(kx - x_min, 4), round(y_max - ky, 4))

    skip_tokens = (
        "sk6812mini_and_cherry",
        "hole_m2",
        "m2_hole",
        "promicro",
        "oled_4pin",
        "mj-4pp-9",
        "tact_switch",
        "rotaryencoder",
        "gecko-logo",
    )

    items: list[dict[str, Any]] = []
    for node in tree[1:]:
        if not isinstance(node, list) or not node or node[0] not in ("module", "footprint"):
            continue
        fp = str(node[1])
        fp_l = fp.lower()
        if any(tok in fp_l for tok in skip_tokens):
            continue
        ln = _kicad_child(node, "layer")
        layer = str(ln[1]) if ln else ""
        if layer != "F.Cu":
            continue
        at = _kicad_child(node, "at")
        if not at:
            continue
        kx0 = float(at[1])
        ky0 = float(at[2])
        frot = float(at[3]) if len(at) > 3 else 0.0
        a = math.radians(frot)

        ref = ""
        for sub in node[1:]:
            if isinstance(sub, list) and len(sub) >= 3 and sub[0] == "fp_text" and sub[1] == "reference":
                ref = str(sub[2])
                break

        # Compute exact pad centroid in CAD coords (critical for asymmetric footprints like 3x1header!)
        pad_pts: list[tuple[float, float]] = []
        for sub in node[1:]:
            if isinstance(sub, list) and sub and sub[0] == "pad":
                p_at = _kicad_child(sub, "at")
                if p_at:
                    px, py = float(p_at[1]), float(p_at[2])
                    wx = kx0 + px * math.cos(a) + py * math.sin(a)
                    wy = ky0 - px * math.sin(a) + py * math.cos(a)
                    pad_pts.append(to_cad(wx, wy))
        if pad_pts:
            cx = round((min(p[0] for p in pad_pts) + max(p[0] for p in pad_pts)) / 2.0, 4)
            cy = round((min(p[1] for p in pad_pts) + max(p[1] for p in pad_pts)) / 2.0, 4)
        else:
            cx, cy = to_cad(kx0, ky0)

        rot_cad = frot % 360.0
        if "crkbd-diode" in fp_l:
            cat = "diode"
            body_size = (4.20, 2.20, 1.50)
            relief_size = (6.80, 4.60)
        elif "sk6812mini_underglow" in fp_l:
            cat = "underglow_led"
            body_size = (5.40, 3.50, 1.60)
            relief_size = (7.20, 5.80)
        elif "3x1header" in fp_l:
            cat = "header_3x1"
            body_size = (2.60, 7.20, 1.80)
            relief_size = (4.60, 9.20)
        elif "resistor_mini" in fp_l:
            cat = "resistor"
            body_size = (6.20, 2.20, 1.40)
            relief_size = (8.00, 4.40)
        elif fp_l.endswith(":led"):
            cat = "led_header"
            body_size = (2.60, 7.20, 1.80)
            relief_size = (4.60, 9.20)
        else:
            cat = "misc_smd"
            body_size = (3.40, 2.60, 1.40)
            relief_size = (6.00, 5.20)

        items.append({
            "ref": ref,
            "footprint": fp,
            "category": cat,
            "layer": layer,
            "cad_xy": (cx, cy),
            "cad_rot_deg": rot_cad,
            "body_size": body_size,
            "relief_size": relief_size,
        })

    return tuple(sorted(items, key=lambda d: (d["category"], d["cad_xy"][0], d["cad_xy"][1])))
