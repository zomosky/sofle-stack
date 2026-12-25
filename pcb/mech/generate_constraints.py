#!/usr/bin/env python3
"""Generate pcb/mech/shell_v4_constraints.json directly from frozen shell v4 CAD sources.

Reads:
  - src/config.py (CaseConfig & load_pcb_smd_components)
  - reference/sofle_rgb_v21_geometry.json
  - Exact cavity/pocket bounds from src/case_top.py & src/case_bottom.py

Outputs:
  - pcb/mech/shell_v4_constraints.json
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.config import CaseConfig, load_pcb_geometry, load_pcb_smd_components  # noqa: E402
from src.outline import pcb_outline_points  # noqa: E402

MM_TO_MIL = 1000.0 / 25.4  # 39.37007874015748


def to_mil(v: float) -> float:
    return round(v * MM_TO_MIL, 4)


def xy_mil(xy: tuple[float, float] | list[float]) -> list[float]:
    return [to_mil(float(xy[0])), to_mil(float(xy[1]))]


def rect_mil(x0: float, x1: float, y0: float, y1: float) -> dict[str, float]:
    return {
        "xmin": to_mil(x0),
        "xmax": to_mil(x1),
        "ymin": to_mil(y0),
        "ymax": to_mil(y1),
    }


def main() -> None:
    cfg = CaseConfig()
    geom = load_pcb_geometry()
    smd_legacy = load_pcb_smd_components()

    w_mm = float(geom["pcb_bbox_mm"]["width"])
    h_mm = float(geom["pcb_bbox_mm"]["height"])

    # Build Edge.Cuts polygon vertices & segments
    outline_pts = pcb_outline_points(geom)
    edge_segments = []
    for seg in geom["edge_cuts_cad"]:
        edge_segments.append({
            "type": seg["type"],
            "start_mm": [round(float(seg["start"][0]), 4), round(float(seg["start"][1]), 4)],
            "end_mm": [round(float(seg["end"][0]), 4), round(float(seg["end"][1]), 4)],
            "start_mil": xy_mil(seg["start"]),
            "end_mil": xy_mil(seg["end"]),
        })

    # 29 MX switches with exact plate cutouts, underside clip/LED pockets, LED & hotswap envelopes
    switches = []
    for sw in geom["switches"]:
        cx, cy = float(sw["cad_xy"][0]), float(sw["cad_xy"][1])
        rot = float(sw["cad_rot_deg"])
        rad = math.radians(rot)
        # Per-key SK6812MINI-E LED centroid (from components.py line 214-215)
        led_x = round(cx + 5.50 * math.sin(rad), 4)
        led_y = round(cy - 5.50 * math.cos(rad), 4)
        # Kailh MX hotswap socket centroid (from components.py line 67-68)
        hs_x = round(cx - 3.80 * math.sin(rad), 4)
        hs_y = round(cy + 3.80 * math.cos(rad), 4)
        switches.append({
            "ref": sw["ref"],
            "is_15u": sw["ref"] == "SW26",
            "cad_xy_mm": [round(cx, 4), round(cy, 4)],
            "easyeda_xy_mil": xy_mil((cx, cy)),
            "cad_rot_deg": rot,
            "plate_cutout_mm": [cfg.switch_cutout_size, cfg.switch_cutout_size],
            "plate_cutout_z_mm": [cfg.plate_bottom_z, cfg.plate_top_z],
            "underside_clip_led_pocket_mm": {
                "width": cfg.switch_clip_pocket_w,
                "height": cfg.switch_clip_pocket_h,
                "corner_r": cfg.switch_clip_pocket_r,
                "z_range_mm": [round(cfg.plate_foam_bottom_z - 0.25, 2), cfg.plate_bottom_z],
            },
            "per_key_led_xy_mm": [led_x, led_y],
            "per_key_led_xy_mil": xy_mil((led_x, led_y)),
            "hotswap_socket_xy_mm": [hs_x, hs_y],
            "hotswap_socket_xy_mil": xy_mil((hs_x, hs_y)),
            "hotswap_envelope_mm": {
                "width": 13.80,
                "height": 4.70,
                "max_protrusion_below_pcb_bottom": 2.35,
                "z_range_mm": [round(cfg.pcb_bottom_z - 2.35, 2), cfg.pcb_bottom_z],
            },
            "keycap_base_mm": [
                cfg.keycap_15u_length if sw["ref"] == "SW26" else cfg.keycap_1u_base,
                cfg.keycap_1u_base,
            ],
        })

    # Encoder SW25
    enc = geom["encoders"][0]
    enc_xy = [round(float(enc["cad_xy"][0]), 4), round(float(enc["cad_xy"][1]), 4)]
    encoder = {
        "ref": enc["ref"],
        "cad_xy_mm": enc_xy,
        "easyeda_xy_mil": xy_mil(enc_xy),
        "cad_rot_deg": 0.0,
        "pad_bbox_cad_mm": enc["pad_bbox_cad"],
        "body_envelope_mm": {
            "width": 12.00,
            "height": 12.50,
            "z_range_mm": [0.0, 6.50],
        },
        "shaft_clear_bore_dia_mm": cfg.encoder_shaft_clear_dia,
        "shaft_clear_bore_z_mm": [round(cfg.plate_foam_bottom_z - 0.20, 2), round(cfg.plate_top_z + 0.20, 2)],
        "knob_well_dia_mm": cfg.encoder_well_dia,
        "knob_well_z_mm": [cfg.plate_top_z, cfg.key_bezel_top_z],
        "reference_knob_dia_mm": cfg.encoder_knob_dia,
        "reversible_symmetry": "100% mirror-symmetric across Y-axis (A/B swap handled in QMK/ZMK firmware; mechanical center identical on Left & Right halves).",
    }

    # Mounting holes & standoffs (EXACT src/config.py centers!)
    standoff_refs = ["TH3", "TH4", "TH6", "TH7"]
    standoff_holes = []
    for ref, (sx, sy) in zip(standoff_refs, cfg.screw_positions_xy):
        standoff_holes.append({
            "ref": ref,
            "role": "M2x12_brass_standoff_pass_through",
            "cad_xy_mm": [sx, sy],
            "easyeda_xy_mil": xy_mil((sx, sy)),
            "pcb_drill_dia_mm": 4.10,
            "pcb_drill_dia_mil": to_mil(4.10),
            "pcb_keepout_dia_mm": 5.40,
            "pcb_keepout_radius_mm": 2.70,
            "pcb_keepout_dia_mil": to_mil(5.40),
            "standoff_od_mm": cfg.standoff_od,
            "standoff_z_range_mm": [cfg.standoff_bottom_z, cfg.plate_bottom_z],
            "top_foam_sleeve_dia_mm": cfg.standoff_sleeve_dia,
            "bottom_socket_bore_dia_mm": round(cfg.standoff_od + 1.00, 2),
            "bottom_seat_z_mm": cfg.standoff_bottom_z,
            "bottom_seat_pad_od_mm": cfg.standoff_seat_pad_od,
            "bottom_countersink_dia_mm": cfg.m2_countersink_dia,
            "note": "Drill center MUST match exact src/config.py coordinates (eliminates up to 0.355mm eccentricity present in legacy KiCad HOLE_M2_TH pad offset, e.g. TH4 pad at 123.9,85.25 vs origin 124.125,84.975).",
        })

    loc_x, loc_y = cfg.pcb_locating_pin_xy
    locating_pin_hole = {
        "ref": "TH5",
        "role": "top_shell_integrated_locating_pin",
        "cad_xy_mm": [loc_x, loc_y],
        "easyeda_xy_mil": xy_mil((loc_x, loc_y)),
        "pcb_drill_dia_mm": 4.10,
        "pcb_drill_dia_mil": to_mil(4.10),
        "pcb_keepout_dia_mm": 5.00,
        "pcb_keepout_radius_mm": 2.50,
        "pcb_keepout_dia_mil": to_mil(5.00),
        "pin_od_mm": 3.70,
        "pin_z_range_mm": [-1.35, 1.50],
        "note": "Top-only pin drops from integrated foam plate down to Z=-1.35mm (stops inside PCB thickness, 3.85mm above 406080 battery top at -5.20mm).",
    }

    legacy_unused_holes = [
        {
            "ref": "TH1",
            "cad_xy_mm": [9.40, 53.25],
            "easyeda_xy_mil": xy_mil((9.40, 53.25)),
            "legacy_drill_dia_mm": 2.20,
            "used_by_shell_v4": False,
            "note": "Legacy acrylic-guard hole; unused by shell v4. Optional to keep as Φ2.2mm NPTH or omit to free routing/placement space.",
        },
        {
            "ref": "TH2",
            "cad_xy_mm": [24.90, 53.25],
            "easyeda_xy_mil": xy_mil((24.90, 53.25)),
            "legacy_drill_dia_mm": 2.20,
            "used_by_shell_v4": False,
            "note": "Legacy acrylic-guard hole; unused by shell v4. Optional to keep as Φ2.2mm NPTH or omit to free routing/placement space.",
        },
    ]

    # Controller cavity & ProMicro reversible constraint (synced directly to cfg.ctrl_cav_x1_lower!)
    ctrl_cav_x = [8.55, cfg.ctrl_cav_x1_lower]
    ctrl_cav_y = [68.80, 110.50]
    ctrl_cav_cx = round((ctrl_cav_x[0] + ctrl_cav_x[1]) / 2.0, 4)  # 18.15

    # OLED / nice!view & acrylic alignment
    oled_hdr = geom["oled_headers"][0]["pad_bbox_cad"]
    oled_cx = round(float(oled_hdr["cx"]) + cfg.oled_center_offset_x, 4)  # 18.41
    oled_cy = round(float(oled_hdr["cy"]) + cfg.oled_center_offset_y, 4)  # 89.50
    oled_hy = round(float(oled_hdr["cy"]), 4)  # 72.15

    # Legacy 50 KiCad SMD cutouts (for exact audit of top-side foam relief)
    legacy_smd_pockets = []
    for c in smd_legacy:
        legacy_smd_pockets.append({
            "ref": c["ref"],
            "category": c["category"],
            "cad_xy_mm": [round(float(c["cad_xy"][0]), 4), round(float(c["cad_xy"][1]), 4)],
            "cad_rot_deg": float(c["cad_rot_deg"]),
            "relief_size_mm": [float(c["relief_size"][0]), float(c["relief_size"][1])],
            "z_range_mm": [0.0, cfg.smd_relief_top_z],
        })

    # 6 hidden magnets
    pry_dirs_deg = (0.0, 180.0, 180.0, 45.0, 135.0, 90.0)
    magnets = []
    for idx, (mx, my) in enumerate(cfg.magnet_positions_xy, start=1):
        magnets.append({
            "id": f"M{idx}",
            "cad_xy_mm": [mx, my],
            "easyeda_xy_mil": xy_mil((mx, my)),
            "pocket_dia_mm": cfg.magnet_dia,
            "magnet_dia_mm": 6.00,
            "magnet_height_mm": 2.00,
            "pocket_bottom_z_mm": round(cfg.magnet_bottom_z, 2),
            "magnet_z_range_mm": [round(cfg.magnet_bottom_z + 0.05, 2), round(cfg.magnet_bottom_z + 2.05, 2)],
            "exterior_closed_skin_mm": cfg.magnet_skin_thickness,
            "pry_notch_azimuth_deg": pry_dirs_deg[idx - 1],
            "pcb_underside_clearance_note": "Magnet top Z=-10.05mm is 4.85mm below hs_relief floor (-5.20mm); zero mechanical interference with PCB underside parts above Z=-4.70mm.",
        })

    # 4 corner silicone foot pairs (external bottom)
    feet_pairs = []
    for idx, (spot_a, spot_b) in enumerate(cfg.foot_pairs_xy, start=1):
        feet_pairs.append({
            "corner": idx,
            "right_mount_xy_mm": list(spot_a),
            "right_avoid_xy_mm": list(spot_b),
            "mount_dia_mm": cfg.foot_mount_dia,
            "mount_depth_mm": cfg.foot_mount_depth,
            "avoid_dia_mm": cfg.foot_avoid_dia,
            "avoid_depth_mm": cfg.foot_avoid_depth,
            "max_internal_z_mm": round(cfg.bottom_outer_z + cfg.foot_avoid_depth, 2),
        })

    data: dict[str, Any] = {
        "schema_version": "1.0.0",
        "source_shell": "Sofle RGB v2.1 Parametric Case (src/config.py, src/case_top.py, src/case_bottom.py)",
        "coordinate_system": {
            "native_hand": "right",
            "units_primary": "mm",
            "units_secondary": "mil (EasyEDA Pro)",
            "mm_to_mil": round(MM_TO_MIL, 10),
            "xy_origin": "Bottom-left corner of PCB Edge.Cuts bounding box (0.0, 0.0) in Right-Half CAD Y-up coordinates.",
            "z_datum": {
                "pcb_top_z_mm": 0.0,
                "pcb_bottom_z_mm": cfg.pcb_bottom_z,
                "pcb_thickness_mm": cfg.pcb_thickness,
                "positive_z": "Upward toward integrated sandwich-foam plate, switches, OLED, top bezel (max +13.40 mm).",
                "negative_z": "Downward toward hotswap sockets, underside SMDs, 406080 battery bay, bottom plate (min -12.80 mm).",
            },
            "left_half_mirror_rule": {
                "mirror_plane_x_mm": round(w_mm / 2.0, 4),
                "transform_formula": "x_left = 143.3702 - x_right, y_left = y_right, z_left = z_right; PCB F.Cu becomes installed bottom (-Z) and B.Cu becomes installed top (+Z).",
                "easyeda_mil_mirror_x": to_mil(w_mm),
            },
        },
        "z_stack_mm": {
            "key_bezel_top_z": cfg.key_bezel_top_z,
            "oled_acrylic_top_z": cfg.oled_acrylic_top_z,
            "oled_acrylic_bottom_z": cfg.oled_acrylic_bottom_z,
            "oled_pocket_bottom_z": cfg.oled_pocket_bottom_z,
            "usbc_cutout_top_z": cfg.usbc_cutout_top_z,
            "oled_bottom_z": cfg.oled_bottom_z,
            "mcu_top_z": round(cfg.controller_header_h + cfg.controller_pcb_thick, 2),
            "mcu_bottom_z": cfg.controller_header_h,
            "plate_top_z": cfg.plate_top_z,
            "usbc_center_z": cfg.usbc_center_z,
            "plate_bottom_z": cfg.plate_bottom_z,
            "trrs_center_z": cfg.trrs_center_z,
            "smd_relief_top_z": cfg.smd_relief_top_z,
            "plate_foam_bottom_z": cfg.plate_foam_bottom_z,
            "pcb_top_z": 0.0,
            "pcb_bottom_z": cfg.pcb_bottom_z,
            "th5_locating_pin_bottom_z": -1.35,
            "bottom_locating_lip_top_z": round(cfg.bottom_split_z + cfg.bottom_lip_height, 2),
            "hotswap_and_battery_bay_min_component_z": round(cfg.pcb_bottom_z - 2.35, 2),
            "bottom_split_z": cfg.bottom_split_z,
            "battery_top_safety_z": cfg.battery_top_z,
            "hs_relief_floor_z": cfg.battery_top_z,
            "battery_cell_nominal_top_z": round(cfg.battery_bottom_z + 0.40 + cfg.battery_nom_thick, 2),
            "standoff_bottom_seat_z": cfg.standoff_bottom_z,
            "mx125_pocket_bottom_z": cfg.mx125_pocket_bottom_z,
            "battery_bay_bottom_z": cfg.battery_bottom_z,
            "magnet_top_z": round(cfg.magnet_bottom_z + 0.05 + 2.00, 2),
            "magnet_pocket_bottom_z": round(cfg.magnet_bottom_z, 2),
            "bottom_outer_z": cfg.bottom_outer_z,
        },
        "board_outline": {
            "width_mm": w_mm,
            "height_mm": h_mm,
            "width_mil": to_mil(w_mm),
            "height_mil": to_mil(h_mm),
            "thickness_mm": cfg.pcb_thickness,
            "shell_xy_clearance_mm": cfg.pcb_xy_clearance,
            "vertex_count": len(outline_pts),
            "vertices_mm": [[round(p[0], 4), round(p[1], 4)] for p in outline_pts],
            "vertices_mil": [xy_mil(p) for p in outline_pts],
            "edge_cuts_segments": edge_segments,
        },
        "switches": switches,
        "encoder": encoder,
        "mounting_holes": {
            "standoffs": standoff_holes,
            "locating_pin": locating_pin_hole,
            "legacy_unused": legacy_unused_holes,
        },
        "top_side_constraints": {
            "integrated_sandwich_foam_plate": {
                "z_range_mm": [cfg.plate_foam_bottom_z, cfg.plate_bottom_z],
                "default_max_top_component_height_mm": 0.15,
                "clearance_above_pcb_top_mm": cfg.plate_foam_bottom_z,
                "hard_rule": "Shell v4 top foam plate covers the ENTIRE PCB top surface at Z=+0.30 mm outside the listed openings. ALL new/moved SMD parts (diodes, caps, resistors, SK6812MINI-E, USBLC6-2SC6, AO3401A, RSW1, CN1, ON/OFF) MUST be placed on the installed UNDERSIDE (-Z), unless explicitly inside the controller cavity or inner electronics bay!",
            },
            "controller_cavity": {
                "x_range_mm": ctrl_cav_x,
                "y_range_mm": ctrl_cav_y,
                "rect_mil": rect_mil(ctrl_cav_x[0], ctrl_cav_x[1], ctrl_cav_y[0], ctrl_cav_y[1]),
                "z_range_mm": [round(cfg.bottom_split_z - 0.50, 2), cfg.oled_pocket_bottom_z],
                "cavity_center_x_mm": ctrl_cav_cx,
                "cavity_width_mm": round(ctrl_cav_x[1] - ctrl_cav_x[0], 2),
                "safe_under_mcu_z_mm": [0.0, cfg.controller_header_h],
                "critical_promicro_reversible_rule": {
                    "mcu_pcb_width_mm": 18.00,
                    "mcu_pcb_length_mm": 33.30,
                    "header_body_width_mm": 17.78,
                    "header_height_mm": cfg.controller_header_h,
                    "mcu_z_range_mm": [cfg.controller_header_h, round(cfg.controller_header_h + cfg.controller_pcb_thick, 2)],
                    "allowed_cx_range_mm": [17.75, 18.65],
                    "allowed_cx_range_mil": [to_mil(17.75), to_mil(18.65)],
                    "recommended_reversible_stagger": {
                        "right_half_fcu_cx_mm": 17.75,
                        "right_half_fcu_pin_cols_x_mm": [10.13, 25.37],
                        "right_half_fcu_pin_y_range_mm": [77.65, 105.59],
                        "left_half_bcu_cx_mm": 18.65,
                        "left_half_bcu_pin_cols_x_mm": [11.03, 26.27],
                        "left_half_bcu_pin_y_range_mm": [76.38, 104.32],
                        "delta_x_mm": 0.90,
                        "delta_y_mm": 1.27,
                        "pad_center_dist_mm": round(math.hypot(0.90, 1.27), 4),
                        "recommended_drill_mm": 0.85,
                        "recommended_pad_od_mm": 1.35,
                        "pad_to_pad_clearance_mm": round(math.hypot(0.90, 1.27) - 1.35, 4),
                        "min_mcu_to_cavity_wall_gap_mm": 0.20,
                        "min_header_to_cavity_wall_gap_mm": 0.31,
                    },
                    "legacy_bug_warning": "Legacy KiCad ProMicro B.Cu center X=18.9988 mm puts nice!nano right edge at X=28.00 mm > cavity wall 27.85 mm (-0.15 mm collision on Left Half!). Tightening stagger to ΔX=0.90 mm centered at 18.20 mm eliminates the Left-Half collision completely!",
                },
            },
            "inner_electronics_bay": {
                "x_range_mm": [5.50, 28.80],
                "y_range_mm": [33.00, 73.00],
                "rect_mil": rect_mil(5.50, 28.80, 33.00, 73.00),
                "z_range_mm": [0.0, cfg.plate_bottom_z],
                "max_top_component_height_mm": 3.00,
            },
            "trrs_elevated_pocket": {
                "x_range_mm": [6.00, 22.00],
                "y_range_mm": [round(cfg.trrs_center_y + 3.0 - 11.0, 2), round(cfg.trrs_center_y + 3.0 + 11.0, 2)],
                "rect_mil": rect_mil(6.00, 22.00, cfg.trrs_center_y - 8.0, cfg.trrs_center_y + 14.0),
                "z_range_mm": [round(cfg.bottom_split_z - 0.50, 2), 6.60],
            },
            "legacy_kicad_smd_relief_pockets_reference_only": legacy_smd_pockets,
        },
        "oled_and_niceview_constraints": {
            "header_ref": "J3",
            "header_y_mm": oled_hy,
            "header_y_mil": to_mil(oled_hy),
            "oled_center_xy_mm": [oled_cx, oled_cy],
            "oled_center_xy_mil": xy_mil((oled_cx, oled_cy)),
            "original_4p_pins_x_mm": [14.60, 17.14, 19.68, 22.22],
            "original_4p_pins_x_mil": [to_mil(x) for x in (14.60, 17.14, 19.68, 22.22)],
            "reversible_6p_niceview_pins": {
                "all_6_pins_x_mm": [12.06, 14.60, 17.14, 19.68, 22.22, 24.76],
                "all_6_pins_x_mil": [to_mil(x) for x in (12.06, 14.60, 17.14, 19.68, 22.22, 24.76)],
                "right_half_fcu_top_5p_order_L_to_R": [
                    {"pin": 1, "x_mm": 14.60, "func": "MOSI_SDA"},
                    {"pin": 2, "x_mm": 17.14, "func": "SCK_SCL"},
                    {"pin": 3, "x_mm": 19.68, "func": "VCC"},
                    {"pin": 4, "x_mm": 22.22, "func": "GND"},
                    {"pin": 5, "x_mm": 24.76, "func": "CS_R (+X extension)"},
                ],
                "left_half_bcu_top_5p_order_L_to_R_on_flipped_board": [
                    {"pin": 1, "x_mm": 22.22, "func": "MOSI_SDA"},
                    {"pin": 2, "x_mm": 19.68, "func": "SCK_SCL"},
                    {"pin": 3, "x_mm": 17.14, "func": "VCC"},
                    {"pin": 4, "x_mm": 14.60, "func": "GND"},
                    {"pin": 5, "x_mm": 12.06, "func": "CS_L (-X extension in Right-Half CAD)"},
                ],
                "header_6p_body_x_mm": [10.79, 26.03],
                "header_6p_body_y_mm": [70.88, 73.42],
                "cavity_wall_margins_mm": {
                    "left_wall_at_8_55": round(10.79 - 8.55, 2),
                    "right_wall_at_27_85": round(27.85 - 26.03, 2),
                    "promicro_bottom_header_gap_mm": round(76.38 - 1.27 - 73.42, 2),
                },
                "legacy_w1_conflict_warning": "Legacy W1 jumper at (11.90, 71.75) directly overlaps CS_L pad at (12.06, 72.15)! Must relocate W1.",
            },
            "acrylic_internal_plate": {
                "size_mm": [cfg.oled_acrylic_w, cfg.oled_acrylic_h, cfg.oled_acrylic_thick],
                "corner_r_mm": cfg.oled_acrylic_corner_r,
                "z_range_mm": [cfg.oled_acrylic_bottom_z, cfg.oled_acrylic_top_z],
                "pocket_size_mm": [cfg.oled_cover_w, cfg.oled_cover_h, cfg.oled_cover_thick],
                "pocket_z_range_mm": [cfg.oled_pocket_bottom_z, cfg.oled_acrylic_top_z],
                "viewing_window_mm": [cfg.oled_window_w, cfg.oled_window_h],
                "viewing_window_x_mm": [round(oled_cx - cfg.oled_window_w / 2.0, 2), round(oled_cx + cfg.oled_window_w / 2.0, 2)],
                "viewing_window_y_mm": [round(oled_cy - cfg.oled_window_h / 2.0, 2), round(oled_cy + cfg.oled_window_h / 2.0, 2)],
                "top_roof_z_range_mm": [cfg.oled_acrylic_top_z, cfg.oled_deck_top_z],
            },
            "ssd1306_envelope": {
                "carrier_mm": [12.0, 38.0, 1.2],
                "active_glass_mm": [11.5, 29.0, 1.3],
                "z_range_mm": [cfg.oled_bottom_z, round(cfg.oled_bottom_z + 2.50, 2)],
                "clearance_to_acrylic_mm": round(cfg.oled_acrylic_bottom_z - (cfg.oled_bottom_z + 2.50), 2),
            },
            "niceview_envelope": {
                "module_size_mm": [14.0, 36.0, 2.9],
                "z_range_mm_at_7_70_base": [7.70, 10.60],
                "z_range_mm_recommended_7_50_base": [7.50, 10.40],
                "clearance_to_pocket_rim_mm": [0.10, 0.30],
                "clearance_to_acrylic_mm": [0.30, 0.50],
                "max_allowed_top_z_mm": 10.60,
                "horizontal_cavity_clearance_both_halves_mm": ">= 1.17 mm even under worst-case ±1.27mm center shift.",
            },
        },
        "ports_and_interfaces": {
            "usbc_arch": {
                "center_x_mm": cfg.usbc_center_x,
                "center_x_mil": to_mil(cfg.usbc_center_x),
                "center_z_mm": cfg.usbc_center_z,
                "receptacle_front_y_mm": cfg.usbc_receptacle_front_y,
                "arch_width_mm": cfg.usbc_cutout_w,
                "arch_x_range_mm": [round(cfg.usbc_center_x - cfg.usbc_cutout_w / 2.0, 2), round(cfg.usbc_center_x + cfg.usbc_cutout_w / 2.0, 2)],
                "arch_start_y_mm": cfg.usbc_cutout_start_y,
                "top_arch_z_range_mm": [cfg.bottom_split_z, cfg.usbc_cutout_top_z],
                "bottom_notch_z_range_mm": [round(cfg.bottom_split_z - cfg.usbc_bottom_notch_depth, 2), round(cfg.bottom_split_z + cfg.bottom_lip_height + 2.50, 2)],
                "cable_boot_envelope_mm": [cfg.usbc_cable_boot_w, cfg.usbc_cable_boot_h],
                "requires_low_profile_header_h_mm": cfg.controller_header_h,
                "requires_face_down_mcu": True,
            },
            "trrs_mj_4pp_9": {
                "ref": "J2",
                "barrel_center_y_mm": cfg.trrs_center_y,
                "barrel_center_y_mil": to_mil(cfg.trrs_center_y),
                "barrel_center_z_mm": cfg.trrs_center_z,
                "inner_face_x_mm": 5.90,
                "shell_bore_dia_mm": cfg.trrs_cutout_dia,
                "plug_barrel_dia_mm": cfg.trrs_plug_barrel_dia,
                "nominal_radial_clearance_mm": round((cfg.trrs_cutout_dia - cfg.trrs_plug_barrel_dia) / 2.0, 2),
                "max_allowed_barrel_y_deviation_mm": 0.40,
                "body_envelope_mm": {
                    "x_range_mm": [5.90, 17.90],
                    "y_range_mm": [round(cfg.trrs_center_y - 3.00, 2), round(cfg.trrs_center_y + 3.00, 2)],
                    "z_range_mm": [0.0, 5.00],
                },
                "critical_reversible_concentric_rule": {
                    "shared_npth_pegs_mm": [[7.40, 59.35], [14.40, 59.35]],
                    "shared_npth_peg_dia_mm": 1.20,
                    "pin_rows_y_mm": [57.25, 61.45],
                    "pin_x_mm": {"pin3_data": 9.20, "pin2_gnd": 12.20, "pin1_vcc": 16.20, "pin4_clk": 17.70},
                    "recommended_drill_mm": 1.00,
                    "recommended_pad_size_xy_mm": [1.30, 1.80],
                    "pin1_to_pin4_copper_clearance_mm": 0.20,
                    "legacy_bug_warning": "Legacy KiCad J2 shifted F.Cu barrel to Y=61.10 mm vs B.Cu Y=59.35 mm (+1.75 mm offset -> -0.95 mm hard plug collision on Right Half!). Using concentric shared pegs at Y=59.35 mm with Φ1.00 mm drills & 1.30(X)x1.80(Y) mm pads guarantees 0.80 mm radial clearance on BOTH halves!",
                },
            },
            "reset_switch_rsw1_underside": {
                "ref": "RSW1",
                "mounted_side": "installed_bottom (-Z)",
                "cad_xy_mm": list(cfg.reset_bottom_xy),
                "easyeda_xy_mil": xy_mil(cfg.reset_bottom_xy),
                "through_slot_mm": {
                    "width": cfg.reset_bottom_slot_w,
                    "height": cfg.reset_bottom_slot_h,
                    "corner_r": 0.80,
                    "x_range_mm": [round(cfg.reset_bottom_xy[0] - cfg.reset_bottom_slot_w / 2.0, 2), round(cfg.reset_bottom_xy[0] + cfg.reset_bottom_slot_w / 2.0, 2)],
                    "y_range_mm": [round(cfg.reset_bottom_xy[1] - cfg.reset_bottom_slot_h / 2.0, 2), round(cfg.reset_bottom_xy[1] + cfg.reset_bottom_slot_h / 2.0, 2)],
                },
                "outer_recess_mm": {
                    "width": cfg.reset_bottom_recess_w,
                    "height": cfg.reset_bottom_recess_h,
                    "depth": cfg.reset_bottom_recess_depth,
                    "corner_r": 1.20,
                },
                "locating_lip_relief_mm": {
                    "x_range_mm": [4.00, 12.00],
                    "y_range_mm": list(cfg.reset_lip_relief_y_range),
                    "z_range_mm": [cfg.battery_top_z, round(cfg.bottom_split_z + cfg.bottom_lip_height + 1.20, 2)],
                },
                "max_body_envelope_mm": {"width": 4.20, "height": 7.00, "protrusion_below_pcb_bottom": 3.40},
                "reference_envelope_mm": {"width": 3.50, "height": 6.00, "protrusion_below_pcb_bottom": 3.20, "z_range_mm": [-4.80, -1.60]},
            },
            "battery_connector_cn1_underside": {
                "ref": "CN1",
                "type": "MX1.25 2P",
                "mounted_side": "installed_bottom (-Z)",
                "cad_xy_mm": list(cfg.mx125_socket_xy),
                "easyeda_xy_mil": xy_mil(cfg.mx125_socket_xy),
                "reference_envelope_with_plug_mm": {"width": 6.00, "height": 5.20, "protrusion_below_pcb_bottom": 3.60, "z_range_mm": [-5.20, -1.60]},
                "max_protrusion_below_pcb_bottom_mm": 6.00,
                "clearance_to_pocket_floor_mm": 3.40,
            },
            "power_switch_onoff_underside": {
                "ref": "SW_PWR",
                "type": "3-pin SMD slide switch (ON/OFF in B+ path)",
                "mounted_side": "installed_bottom (-Z)",
                "cad_xy_mm": list(cfg.onoff_switch_xy),
                "easyeda_xy_mil": xy_mil(cfg.onoff_switch_xy),
                "reference_envelope_mm": {"width": 8.60, "height": 3.80, "protrusion_below_pcb_bottom": 2.60, "z_range_mm": [-4.20, -1.60]},
                "max_protrusion_below_pcb_bottom_mm": 3.80,
                "edge_clearance_note": "Top PCB Edge.Cuts at X=18.40 is Y=109.86 mm; body Y=[105.10, 108.90] clears Edge.Cuts by >=0.79 mm and opens directly into USB-C arch (Y>=108.50, Z=-6.00..+9.20).",
            },
        },
        "bottom_side_constraints": {
            "battery_bay_406080": {
                "x_range_mm": [round(cfg.battery_center_xy[0] - cfg.battery_bay_len / 2.0, 2), round(cfg.battery_center_xy[0] + cfg.battery_bay_len / 2.0, 2)],
                "y_range_mm": [round(cfg.battery_center_xy[1] - cfg.battery_bay_wid / 2.0, 2), round(cfg.battery_center_xy[1] + cfg.battery_bay_wid / 2.0, 2)],
                "rect_mil": rect_mil(28.0, 110.0, 21.5, 83.5),
                "center_xy_mm": list(cfg.battery_center_xy),
                "bay_size_mm": [cfg.battery_bay_len, cfg.battery_bay_wid, cfg.battery_bay_depth],
                "nominal_battery_mm": [cfg.battery_nom_len, cfg.battery_nom_wid, cfg.battery_nom_thick],
                "battery_top_safety_z_mm": cfg.battery_top_z,
                "battery_cell_nominal_top_z_mm": round(cfg.battery_bottom_z + 0.40 + cfg.battery_nom_thick, 2),
                "bay_bottom_z_mm": cfg.battery_bottom_z,
                "max_pcb_underside_protrusion_mm": 2.35,
                "min_allowed_component_z_mm": round(cfg.pcb_bottom_z - 2.35, 2),
                "min_puncture_clearance_to_safety_plane_mm": 1.25,
                "min_puncture_clearance_to_nominal_cell_mm": 2.05,
                "hard_rule": "ANY component or trimmed solder pin on PCB underside overlapping X=[28.0, 110.0], Y=[21.5, 83.5] MUST have height <= 2.35 mm below PCB bottom (Z >= -3.95 mm)!",
            },
            "mx125_and_onoff_deep_pocket": {
                "x_range_mm": list(cfg.mx125_pocket_x_range),
                "y_range_mm": list(cfg.mx125_pocket_y_range),
                "rect_mil": rect_mil(cfg.mx125_pocket_x_range[0], cfg.mx125_pocket_x_range[1], cfg.mx125_pocket_y_range[0], cfg.mx125_pocket_y_range[1]),
                "floor_z_mm": cfg.mx125_pocket_bottom_z,
                "max_component_protrusion_mm": 6.00,
                "min_allowed_component_z_mm": -7.60,
            },
            "battery_wire_channel": {
                "x_range_mm": list(cfg.battery_wire_channel_x_range),
                "y_range_mm": list(cfg.battery_wire_channel_y_range),
                "rect_mil": rect_mil(cfg.battery_wire_channel_x_range[0], cfg.battery_wire_channel_x_range[1], cfg.battery_wire_channel_y_range[0], cfg.battery_wire_channel_y_range[1]),
                "floor_z_mm": cfg.mx125_pocket_bottom_z,
                "recommended_max_smd_height_mm": 1.60,
                "note": "Keep tall parts (>1.60 mm) out of wire channel so 28AWG LiPo wires pass effortlessly from CN1 (18.4, 98.5) into 406080 bay (X>=28, Y<=83.5).",
            },
            "general_hotswap_relief_zone": {
                "inset_from_edge_cuts_mm": 2.05,
                "floor_z_mm": cfg.battery_top_z,
                "max_component_protrusion_mm": 3.10,
                "recommended_max_protrusion_mm": 2.35,
            },
            "perimeter_locating_lip_band": {
                "outer_band_inset_mm": [0.0, 1.25],
                "lip_top_z_mm": round(cfg.bottom_split_z + cfg.bottom_lip_height, 2),
                "max_component_protrusion_mm": 1.80,
                "min_allowed_component_z_mm": -3.40,
                "intermediate_step_inset_mm": [1.25, 2.05],
                "intermediate_floor_z_mm": cfg.bottom_split_z,
                "intermediate_max_protrusion_mm": 2.70,
                "recommended_bottom_smd_edge_keepout_mm": 1.50,
                "relieved_regions": [
                    {"name": "RSW1_lip_relief", "x_range_mm": [4.00, 12.00], "y_range_mm": [63.50, 75.50]},
                    {"name": "USBC_bottom_notch", "x_range_mm": [10.35, 26.35], "y_range_mm": [108.50, 112.00]},
                ],
            },
            "hidden_magnets": magnets,
            "silicone_feet_pairs_external": feet_pairs,
        },
        "recommended_safe_placement_zones_for_new_parts": {
            "USBLC6_2SC6_TRRS_ESD": {
                "side": "installed_bottom (-Z)",
                "safe_zone_mm": {"x_range": [18.50, 27.50], "y_range": [56.50, 65.50]},
                "max_height_mm": 2.00,
                "note": "Right beside J2 TRRS pads (X=9.2..17.7, Y=57.25..63.20), clear of RSW1, EC11, SW13, TH1/TH2 and battery bay.",
            },
            "AO3401A_RGB_PWR_CUT_AND_R_GATE_AND_JP_LED_PWR_AND_R330": {
                "side": "installed_bottom (-Z)",
                "safe_zone_primary_mm": {"x_range": [12.50, 24.00], "y_range": [78.50, 94.50]},
                "safe_zone_secondary_mm": {"x_range": [18.50, 27.50], "y_range": [65.50, 70.50]},
                "max_height_mm": 1.60,
                "note": "Under ProMicro inner corridor (X=12.3..24.4) between J3 jumpers (Y=77.5) and CN1 (Y=95.9..101.1), or inner electronics bay underside below J3.",
            },
            "MCU_DECOUPLING_10uF_100nF_AND_SPLIT_HAND_R_PU_PD": {
                "side": "installed_bottom (-Z)",
                "safe_zone_mm": {"x_range": [12.50, 24.00], "y_range": [84.00, 94.50]},
                "max_height_mm": 1.60,
                "note": "Directly between ProMicro Pin 7 (D4, Y~89-90), Pin 21 (VCC, Y~97), Pin 23 (GND, Y~102), clear of CN1 (Y>=95.9).",
            },
            "EC11_RC_DEBOUNCE_2x10k_2x100nF": {
                "side": "installed_bottom (-Z)",
                "safe_zone_north_mm": {"x_range": [11.50, 22.50], "y_range": [49.00, 55.50]},
                "safe_zone_south_mm": {"x_range": [8.50, 16.50], "y_range": [32.50, 35.50]},
                "max_height_mm": 1.60,
                "note": "Adjacent to SW25 A/B/C pads (10.4, 39.75..44.75); keep X >= 7.80 mm (>=1.6mm from inner Edge.Cuts at 6.17) and clear of TH7 keepout (r=2.70 at 20.9, 27.75).",
            },
            "RGB_DECOUPLING_100nF_6_TO_8x_AND_30x_SOD123_DIODES": {
                "side": "installed_bottom (-Z)",
                "max_height_mm": 2.00,
                "note": "Place on installed bottom (-Z) in inter-switch corridors; must clear 29x Kailh hotswap footprints, TH3/4/6/7 (Φ5.40mm), TH5 (Φ5.00mm), and stay >=1.50mm inside Edge.Cuts; height <= 2.35 mm (Z >= -3.95 mm) in battery bay.",
            },
            "J3_NICEVIEW_CS_PADS": {
                "side": "through_hole (top-mounted 5P/6P header)",
                "cs_right_xy_mm": [24.76, 72.15],
                "cs_left_xy_mm": [12.06, 72.15],
                "note": "Both inside controller cavity [8.55, 27.85] with >=1.82 mm wall margin; relocate legacy W1 away from (11.90, 71.75).",
            },
        },
    }

    out_path = Path(__file__).resolve().parent / "shell_v4_constraints.json"
    out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {out_path} ({out_path.stat().st_size} bytes)")
    print(f"  Board: {w_mm} x {h_mm} mm ({to_mil(w_mm)} x {to_mil(h_mm)} mil)")
    print(f"  Switches: {len(switches)}, Standoffs: {len(standoff_holes)}, Legacy SMDs: {len(legacy_smd_pockets)}, Magnets: {len(magnets)}")


if __name__ == "__main__":
    main()
