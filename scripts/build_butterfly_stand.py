#!/usr/bin/env python3
"""Build all Butterfly v4 Ultra-Slim (9.00 mm Folded, Pure M2 + Solid Stepped-Journal D-Pins)
Stand parts in STEP (`out/stand_butterfly/step/`), print-oriented flat-on-bed STL
(`out/stand_butterfly/stl/`), and assembly-coordinate STL (`out/stand_butterfly/components/`).
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np
import trimesh
from build123d import Location, export_step, export_stl

from src.butterfly_cad import (
    build_butterfly_base,
    build_butterfly_cradle,
    build_butterfly_kickstand,
    build_butterfly_tilt_foot_short,
    build_butterfly_tilt_foot_tall,
    build_printable_pin,
    build_virtual_butterfly_base_feet,
    build_virtual_butterfly_base_mags,
    build_virtual_butterfly_cradle_mags,
    build_virtual_butterfly_hinge_m2,
    build_virtual_butterfly_kickstand_m2,
    build_virtual_butterfly_tilt_m2,
)
from src.butterfly_config import ButterflyStandConfig
from src.config import CaseConfig, load_pcb_geometry


OUT_ROOT = ROOT / "out" / "stand_butterfly"
OUT_STEP = OUT_ROOT / "step"
OUT_STL = OUT_ROOT / "stl"
OUT_COMP = OUT_ROOT / "components"
X2D_BUILD_MM = (256.0, 256.0, 260.0)


def _orient_for_print(shape, rot_euler_deg: tuple[float, float, float]):
    rotated = shape.moved(Location((0.0, 0.0, 0.0), rot_euler_deg))
    bb = rotated.bounding_box()
    return rotated.moved(Location((-bb.min.X, -bb.min.Y, -bb.min.Z)))


def _overhang_stats(mesh: trimesh.Trimesh) -> dict:
    nz = mesh.face_normals[:, 2]
    cz = mesh.triangles_center[:, 2]
    areas = mesh.area_faces
    mask_down = (nz < -0.01) & (cz > 0.35)
    if not np.any(mask_down):
        return {"gt45_mm2": 0.0, "gt45_pct": 0.0, "gt55_mm2": 0.0, "gt55_pct": 0.0}
    ang = np.degrees(np.arcsin(np.clip(-nz[mask_down], 0.0, 1.0)))
    a_down = areas[mask_down]
    tot = float(mesh.area) if mesh.area > 0 else 1.0
    gt45 = float(a_down[ang > 45.5].sum())
    gt55 = float(a_down[ang > 55.0].sum())
    return {
        "gt45_mm2": round(gt45, 1),
        "gt45_pct": round(gt45 / tot * 100.0, 2),
        "gt55_mm2": round(gt55, 1),
        "gt55_pct": round(gt55 / tot * 100.0, 2),
    }


def export_printable(
    shape,
    name: str,
    rot_euler_deg: tuple[float, float, float],
    qty_pair: int,
    note: str = "",
) -> dict:
    step_path = OUT_STEP / f"{name}.step"
    stl_asm_path = OUT_COMP / f"{name}.stl"
    stl_print_path = OUT_STL / f"{name}.stl"

    export_step(shape, str(step_path))
    export_stl(shape, str(stl_asm_path), tolerance=0.05, angular_tolerance=0.10)

    placed = _orient_for_print(shape, rot_euler_deg)
    export_stl(placed, str(stl_print_path), tolerance=0.05, angular_tolerance=0.10)

    mesh = trimesh.load_mesh(str(stl_print_path))
    bb = mesh.bounds
    size = [round(float(x), 2) for x in (bb[1] - bb[0])]
    fits_x2d = (
        size[0] <= X2D_BUILD_MM[0]
        and size[1] <= X2D_BUILD_MM[1]
        and size[2] <= X2D_BUILD_MM[2]
    )
    ovh = _overhang_stats(mesh)
    info = {
        "name": name,
        "qty_pair": qty_pair,
        "watertight": bool(mesh.is_watertight),
        "fits_bambu_x2d": bool(fits_x2d),
        "volume_cm3": round(float(mesh.volume) / 1000.0, 2) if mesh.is_volume else None,
        "faces": int(len(mesh.faces)),
        "print_size_mm": size,
        "overhang_audit": ovh,
        "note": note,
    }
    status = "OK" if (info["watertight"] and info["fits_bambu_x2d"] and ovh["gt55_pct"] < 2.5) else "WARN"
    vol_str = f"{info['volume_cm3']:6.2f}" if info["volume_cm3"] is not None else "  None"
    print(
        f"  [{status}] {name:28s} x{qty_pair:<2d} "
        f"size={size[0]:6.1f}x{size[1]:5.1f}x{size[2]:4.1f}mm "
        f"vol={vol_str}cm3  >45°={ovh['gt45_pct']:4.2f}%  >55°={ovh['gt55_pct']:4.2f}%"
    )
    return info


def export_virtual(shape, name: str) -> None:
    export_stl(shape, str(OUT_COMP / f"{name}.stl"), tolerance=0.05, angular_tolerance=0.12)


def main() -> None:
    t0 = time.time()
    for d in (OUT_STEP, OUT_STL, OUT_COMP):
        d.mkdir(parents=True, exist_ok=True)

    kb = CaseConfig()
    cfg = ButterflyStandConfig()
    geom = load_pcb_geometry()

    folded_h = cfg.cradle_thickness + cfg.base_thickness
    rail_floor = cfg.base_thickness - cfg.ratchet_notch_depth
    rail_w = cfg.ratchet_rail_front_y[1] - cfg.ratchet_rail_front_y[0]
    sf_rail = 45.0 / ((7.5 * 43.0 / 4.0) / (rail_w * rail_floor * rail_floor / 6.0))

    print("=== Building Sofle v4.5 Butterfly v4 Ultra-Slim (9.00 mm Folded, Pure M2 + Solid D-Pins) ===")
    print(f"  Cradle Z : {cfg.cradle_bot_z(kb):.2f} .. {cfg.cradle_top_z(kb):.2f} mm ({cfg.cradle_thickness:.2f} mm)")
    print(f"  Base Z   : {cfg.base_bot_z(kb):.2f} .. {cfg.base_top_z(kb):.2f} mm ({cfg.base_thickness:.2f} mm -> folded {folded_h:.2f} mm, docked {2*folded_h:.2f} mm)")
    print(f"  Twin Rail: {rail_w:.1f} mm wide x {rail_floor:.2f} mm floor under {cfg.ratchet_notch_depth:.2f} mm -15° hook -> Bending SF = {sf_rail:.2f}x (15 N)")
    notches = cfg.all_notch_xs(kb)
    for n in notches:
        print(f"    {n['angle_deg']:4.0f}° -> X={n['notch_x']:6.2f} mm, phi={n['phi_deg']:5.1f}°, leg_rotY={n['leg_world_rot_y_deg']:6.2f}°")
    print()

    parts_meta: list[dict] = []

    cr_r = build_butterfly_cradle(geom, kb, cfg, "right")
    cr_l = build_butterfly_cradle(geom, kb, cfg, "left")
    parts_meta.append(export_printable(cr_r, "butterfly_cradle_right", (0, 0, 0), 1, "v4 超薄右手上托架（4.5 mm厚 + 2 mm平齐N52磁槽 + 四向互锁唇 + 撑杆弹性卡扣 + 齐平M2铰链）"))
    parts_meta.append(export_printable(cr_l, "butterfly_cradle_left", (0, 0, 0), 1, "v4 超薄左手上托架（4.5 mm厚，与右手±X/±Y四向全机械互锁）"))

    base_r = build_butterfly_base(geom, kb, cfg, "right")
    base_l = build_butterfly_base(geom, kb, cfg, "left")
    parts_meta.append(export_printable(base_r, "butterfly_base_right", (0, 0, 0), 1, "v4 超薄右手双轴底座（4.5 mm厚 + 10 mm双轨-15°倒钩齿槽 + M2自攻俯仰脚舱 + 防扭锥销）"))
    parts_meta.append(export_printable(base_l, "butterfly_base_left", (0, 0, 0), 1, "v4 超薄左手双轴底座（4.5 mm厚 + 10 mm双轨-15°倒钩齿槽 + M2自攻俯仰脚舱 + 防扭锥销）"))

    ks = build_butterfly_kickstand(kb, cfg)
    parts_meta.append(export_printable(ks, "butterfly_kickstand", (180, 0, 0), 2, "v4 超薄高避让撑杆（4.1 mm厚 + Φ2.5横杆 + 抬高底腹 + 臂内M2防转螺母槽，顶面贴床零支撑）"))

    t_tall = build_butterfly_tilt_foot_tall(cfg)
    t_short = build_butterfly_tilt_foot_short(cfg)
    parts_meta.append(export_printable(t_tall, "butterfly_tilt_foot_tall", (0, 0, 0), 8, "v4 二段自锁俯仰脚（±10° / 15.0 mm，0°收纳卡扣 + 48°过中心95°锁定凸轮 + 平底垫，平放零支撑）"))
    parts_meta.append(export_printable(t_short, "butterfly_tilt_foot_short", (0, 0, 0), 8, "v4 一段自锁俯仰脚（±5° / 9.54 mm，弹性开槽0°卡扣 + 48°过中心95°锁定凸轮 + 平底垫，平放零支撑）"))

    # 3 Solid Stepped-Journal D-Pins (ZERO fragile split tines, 100% solid PETG shear!)
    # 1) Main Hinge D-pin: K1 collar (5.0 @ Φ2.32) + K2 journal (12.4 @ Φ2.10) + K3 tail (6.1 @ Φ2.28) = 23.5 mm shaft (+2.0 head = 25.5 mm)
    pin_main = build_printable_pin(
        cfg,
        segments=(
            (5.00, cfg.pin_collar_dia),
            (12.40, cfg.pin_journal_dia),
            (6.10, cfg.pin_tail_dia),
        ),
        nose_taper_len=0.75,
    )
    # 2) Kickstand D-pin: Cradle wall collar (7.0 @ Φ2.32) + gap/arm journal (7.2 @ Φ2.10) = 14.2 mm shaft (+2.0 head = 16.2 mm)
    pin_ks = build_printable_pin(
        cfg,
        segments=(
            (7.00, cfg.pin_collar_dia),
            (7.20, cfg.pin_journal_dia),
        ),
        nose_taper_len=0.70,
    )
    # 3) Tilt Foot D-pin: outer wall collar (2.8 @ Φ2.32) + bay journal (10.8 @ Φ2.10) + inner blind tip (2.3 @ Φ1.74) = 15.9 mm shaft (+2.0 head = 17.9 mm)
    pin_tilt = build_printable_pin(
        cfg,
        segments=(
            (cfg.tilt_pod_wall_outer_y, cfg.pin_collar_dia),
            (cfg.tilt_front_bay_y_range[1] - cfg.tilt_front_bay_y_range[0], cfg.pin_journal_dia),
            (2.30, cfg.pin_stepped_tip_dia),
        ),
        nose_taper_len=0.55,
    )
    parts_meta.append(export_printable(pin_main, "butterfly_pin_main_hinge", (0, 0, 0), 2, "v4 实心阶梯轴颈主铰链 D 型插销（轴长 23.5 mm，双端Φ2.28/2.26定位+中段Φ2.10顺滑，替代 2x M2x25+螺母）"))
    parts_meta.append(export_printable(pin_ks, "butterfly_pin_kickstand", (0, 0, 0), 4, "v4 实心阶梯轴颈撑杆 D 型插销（轴长 14.2 mm，7 mm窗壁Φ2.28紧固+臂段Φ2.10顺滑，替代 4x M2x16+螺母）"))
    parts_meta.append(export_printable(pin_tilt, "butterfly_pin_tilt_foot", (0, 0, 0), 8, "v4 实心三段阶梯俯仰脚 D 型插销（轴长 15.9 mm，末端Φ1.74压入Φ1.80盲孔，替代 8x M2x16 螺丝）"))

    # Export virtual hardware meshes for Blender BVH verification & hardware-closeup render
    export_virtual(build_virtual_butterfly_cradle_mags(kb, cfg, "right"), "virt_bf_cradle_mags_right")
    export_virtual(build_virtual_butterfly_cradle_mags(kb, cfg, "left"), "virt_bf_cradle_mags_left")
    export_virtual(build_virtual_butterfly_base_mags(kb, cfg, "right"), "virt_bf_base_mags_right")
    export_virtual(build_virtual_butterfly_base_mags(kb, cfg, "left"), "virt_bf_base_mags_left")
    export_virtual(build_virtual_butterfly_base_feet(geom, kb, cfg, "right"), "virt_bf_base_feet_right")
    export_virtual(build_virtual_butterfly_base_feet(geom, kb, cfg, "left"), "virt_bf_base_feet_left")
    export_virtual(build_virtual_butterfly_hinge_m2(geom, kb, cfg, "right"), "virt_bf_hinge_m2_right")
    export_virtual(build_virtual_butterfly_hinge_m2(geom, kb, cfg, "left"), "virt_bf_hinge_m2_left")
    export_virtual(build_virtual_butterfly_kickstand_m2(geom, kb, cfg, "right"), "virt_bf_kickstand_m2_right")
    export_virtual(build_virtual_butterfly_kickstand_m2(geom, kb, cfg, "left"), "virt_bf_kickstand_m2_left")
    export_virtual(build_virtual_butterfly_tilt_m2(geom, kb, cfg, "right"), "virt_bf_tilt_m2_right")
    export_virtual(build_virtual_butterfly_tilt_m2(geom, kb, cfg, "left"), "virt_bf_tilt_m2_left")

    pair_vol = sum(
        (p["volume_cm3"] or 0.0) * p["qty_pair"]
        for p in parts_meta
        if "pin_" not in p["name"]
    )
    pins_vol = sum(
        (p["volume_cm3"] or 0.0) * p["qty_pair"]
        for p in parts_meta
        if "pin_" in p["name"]
    )
    dual_slab_vol = 359.7
    v31_vol = 151.65
    saved_slab_pct = (1.0 - pair_vol / dual_slab_vol) * 100.0
    saved_v31_pct = (1.0 - pair_vol / v31_vol) * 100.0
    est_weight_g = round(pair_vol * 0.62 * 1.27, 1)
    print(f"\n  Butterfly v4 Pair solid volume : {pair_vol:.2f} cm³ (vs v3.1 {v31_vol:.2f} cm³ -> -{saved_v31_pct:.1f}%, vs Full-Slab -{saved_slab_pct:.1f}%)")
    print(f"  Optional 14x D-Pins solid vol  : {pins_vol:.2f} cm³ (~{pins_vol * 1.27:.1f} g @ 100% solid PETG)")
    print(f"  Est. PETG print weight (pair)  : ~{est_weight_g:.0f} g (20% infill, 4 walls, ~0.62x solid)")

    manifest = {
        "version": "v4.0 Ultra-Slim",
        "kb_bottom_outer_z": cfg.cradle_top_z(kb),
        "pcb_width_mm": geom["pcb_bbox_mm"]["width"],
        "cradle_thickness_mm": cfg.cradle_thickness,
        "base_thickness_mm": cfg.base_thickness,
        "folded_thickness_mm": round(folded_h, 2),
        "docked_pair_thickness_mm": round(2.0 * folded_h, 2),
        "thickness_reduction_vs_v31_pct": round((1.0 - folded_h / 12.80) * 100.0, 1),
        "cradle_z_range": [round(cfg.cradle_bot_z(kb), 3), round(cfg.cradle_top_z(kb), 3)],
        "base_z_range": [round(cfg.base_bot_z(kb), 3), round(cfg.base_top_z(kb), 3)],
        "hinge_axis_xz": [cfg.hinge_x, round(cfg.hinge_z(kb), 3)],
        "hinge_knuckle_y_ranges": [list(x) for x in cfg.hinge_knuckle_y_ranges],
        "hinge_nut_y_range": list(cfg.hinge_nut_y_range),
        "kickstand_pivot_xz": [cfg.kickstand_pivot_x, round(cfg.kickstand_pivot_z(kb), 3)],
        "kickstand_seats_y": [cfg.kickstand_seat_front_y, cfg.kickstand_seat_rear_y],
        "tilt_pivot_z": round(cfg.tilt_pivot_z(kb), 3),
        "tilt_bays": {
            "front_y": list(cfg.tilt_front_bay_y_range),
            "rear_y": list(cfg.tilt_rear_bay_y_range),
            "wall_outer_y": cfg.tilt_pod_wall_outer_y,
            "wall_inner_y": cfg.tilt_pod_wall_inner_y,
            "inner_x": list(cfg.tilt_subbay_inner_x),
            "outer_x": list(cfg.tilt_subbay_outer_x),
            "pivot_inset": cfg.tilt_pivot_inset_from_stop,
            "deploy_angle_deg": cfg.tilt_deploy_angle_deg,
            "short_len_mm": cfg.tilt_short_foot_len,
            "tall_len_mm": cfg.tilt_tall_foot_len,
        },
        "hardware_spec": {
            "system": "Pure M2 Unified (same thread family as Sofle v4.5 KB) + Solid Stepped-Journal D-Pins",
            "bore_clearance_dia_mm": cfg.hinge_bore_dia,
            "bore_teardrop_cap_mm": cfg.teardrop_cap_width,
            "bore_tilt_self_tap_dia_mm": cfg.tilt_self_tap_dia,
            "m2_nut_spec": "DIN 934 M2 hex nut (S=4.0 mm, m=1.6 mm; pocket flats 4.25 mm)",
            "joints": {
                "main_hinge": {
                    "screw": "M2x25 DIN 912 SHCS",
                    "nut": "M2 DIN 934 hex nut (top drop-in bay behind K3)",
                    "qty_pair": 2,
                    "d_pin_file": "butterfly_pin_main_hinge.stl",
                    "d_pin_shaft_mm": 23.5,
                    "d_pin_profile": "5.0 mm @ Φ2.28 (K1 grip) + 12.4 mm @ Φ2.10 (K2 spin) + 6.1 mm @ Φ2.26 (K3 anchor)",
                },
                "kickstand": {
                    "screw": "M2x16 DIN 912 SHCS",
                    "nut": "M2 DIN 934 hex nut (horizontal-flat 60° V-cheek hex bay inside arms)",
                    "qty_pair": 4,
                    "d_pin_file": "butterfly_pin_kickstand.stl",
                    "d_pin_shaft_mm": 14.2,
                    "d_pin_profile": "7.0 mm @ Φ2.28 (Cradle wall grip) + 7.2 mm @ Φ2.10 (arm spin)",
                },
                "tilt_pods": {
                    "screw": "M2x16 DIN 912 SHCS (direct 6-thread self-tap into Φ1.80 blind inner wall)",
                    "nut": "None (blind self-tap)",
                    "qty_pair": 8,
                    "d_pin_file": "butterfly_pin_tilt_foot.stl",
                    "d_pin_shaft_mm": 15.9,
                    "d_pin_profile": "2.8 mm @ Φ2.28 (outer wall grip) + 10.8 mm @ Φ2.10 (feet spin) + 2.3 mm @ Φ1.74 (blind tip)",
                },
            },
            "magnets_pair": "20x N52 Φ6x2 mm (12x Cradle flush top + 8x Cradle/Base fold-latches)",
            "silicone_feet_pair": "8x Φ8x2.5 mm semicircular silicone feet (0.60 mm recess)",
        },
        "mechanics": {
            "twin_rail_floor_mm": round(rail_floor, 2),
            "twin_rail_width_mm": round(rail_w, 2),
            "twin_rail_bending_sf_15N": round(sf_rail, 2),
            "m2_steel_main_hinge_double_shear_sf": ">100x",
            "d_pin_petg_main_hinge_double_shear_sf": 18.0,
            "m5_conical_socket_bulkhead_mm": 1.50,
            "main_hinge_min_wall_mm": 1.00,
        },
        "pair_solid_volume_cm3": round(pair_vol, 2),
        "pins_solid_volume_cm3": round(pins_vol, 2),
        "est_pair_petg_weight_g": est_weight_g,
        "volume_reduction_vs_v31_pct": round(saved_v31_pct, 1),
        "volume_reduction_vs_dual_slab_pct": round(saved_slab_pct, 1),
        "ratchet_notches": notches,
        "parts": parts_meta,
    }
    (OUT_ROOT / "butterfly_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    bad = [p["name"] for p in parts_meta if not (p["watertight"] and p["fits_bambu_x2d"])]
    ovh_bad = [p["name"] for p in parts_meta if p["overhang_audit"]["gt55_pct"] >= 2.5]
    print(f"Done in {time.time() - t0:.1f}s. Exported {len(parts_meta)} printable parts. Watertight issues: {bad}, Overhang>=2.5%: {ovh_bad}")
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
