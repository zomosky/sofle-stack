#!/usr/bin/env python3
"""Build all Butterfly v2 (Dual-Axis Structurally Reinforced Aerospace Exoskeleton)
Stand parts in STEP (`out/stand_butterfly/step/`), print-oriented flat-on-bed STL
(`out/stand_butterfly/stl/`), and assembly-coordinate STL (`out/stand_butterfly/components/`),
with watertight & overhang audits.
"""

from __future__ import annotations

import json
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
    build_virtual_butterfly_base_feet,
    build_virtual_butterfly_base_mags,
    build_virtual_butterfly_cradle_mags,
    build_virtual_butterfly_hinge_m3,
)
from src.butterfly_config import ButterflyStandConfig
from src.config import CaseConfig, load_pcb_geometry
from src.stand_cad import build_printable_pin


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
    status = "OK" if (info["watertight"] and info["fits_bambu_x2d"]) else "WARN"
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

    print("=== Building Sofle Butterfly Dual-Axis Exoskeleton Stand ===")
    print(f"  Cradle Z : {cfg.cradle_bot_z(kb):.2f} .. {cfg.cradle_top_z(kb):.2f} mm ({cfg.cradle_thickness:.2f} mm)")
    print(f"  Base Z   : {cfg.base_bot_z(kb):.2f} .. {cfg.base_top_z(kb):.2f} mm ({cfg.base_thickness:.2f} mm -> folded {cfg.cradle_thickness + cfg.base_thickness:.2f} mm)")
    notches = cfg.all_notch_xs(kb)
    for n in notches:
        print(f"    {n['angle_deg']:4.0f}° -> X={n['notch_x']:6.2f} mm, phi={n['phi_deg']:5.1f}°, leg_rotY={n['leg_world_rot_y_deg']:6.2f}°")
    print()

    parts_meta: list[dict] = []

    cr_r = build_butterfly_cradle(geom, kb, cfg, "right")
    cr_l = build_butterfly_cradle(geom, kb, cfg, "left")
    parts_meta.append(export_printable(cr_r, "butterfly_cradle_right", (0, 0, 0), 1, "右手强化悬浮蛛翼上托架（OD6.8 全壁主铰链 + 7 层螺母顶壁 + 错位加强唇）"))
    parts_meta.append(export_printable(cr_l, "butterfly_cradle_left", (0, 0, 0), 1, "左手强化悬浮蛛翼上托架（错位防滑唇顶面对吸互锁）"))

    base_r = build_butterfly_base(geom, kb, cfg, "right")
    base_l = build_butterfly_base(geom, kb, cfg, "left")
    parts_meta.append(export_printable(base_r, "butterfly_base_right", (0, 0, 0), 1, "右手双轴加厚镂空底座（5.8 mm 高刚度双轨 + 4 处内嵌俯仰脚仓）"))
    parts_meta.append(export_printable(base_l, "butterfly_base_left", (0, 0, 0), 1, "左手双轴加厚镂空底座（5.8 mm 高刚度双轨 + 4 处内嵌俯仰脚仓）"))

    ks = build_butterfly_kickstand(kb, cfg)
    parts_meta.append(export_printable(ks, "butterfly_kickstand", (180, 0, 0), 2, "舒适区 42 mm U 撑杆（左右通用，顶面贴床零支撑直打）"))

    t_tall = build_butterfly_tilt_foot_tall(cfg)
    t_short = build_butterfly_tilt_foot_short(cfg)
    parts_meta.append(export_printable(t_tall, "butterfly_tilt_foot_tall", (0, 0, 0), 8, "短粗二段翻折俯仰脚（±10° U 型框，每半 4 件，平放零支撑）"))
    parts_meta.append(export_printable(t_short, "butterfly_tilt_foot_short", (90, 0, 0), 8, "短粗一段翻折俯仰脚（±5° 内嵌脚，每半 4 件，轴孔竖直零支撑）"))

    pin_main = build_printable_pin(cfg, shaft_len=16.5, with_split_barb=True)
    pin_ks = build_printable_pin(cfg, shaft_len=12.5, with_split_barb=True)
    pin_tilt = build_printable_pin(cfg, shaft_len=17.5, with_split_barb=False)
    parts_meta.append(export_printable(pin_main, "butterfly_pin_main_hinge", (0, 0, 0), 4, "主铰链 D 型打印插销（可替代 4x M3x16 + M3 螺母）"))
    parts_meta.append(export_printable(pin_ks, "butterfly_pin_kickstand", (0, 0, 0), 4, "撑杆 D 型打印插销（可替代 4x M3x12/14 + M3 螺母）"))
    parts_meta.append(export_printable(pin_tilt, "butterfly_pin_tilt_foot", (0, 0, 0), 8, "俯仰脚 D 型打印插销（可替代 8x M3x16/18 螺丝）"))

    export_virtual(build_virtual_butterfly_cradle_mags(kb, cfg, "right"), "virt_bf_cradle_mags_right")
    export_virtual(build_virtual_butterfly_cradle_mags(kb, cfg, "left"), "virt_bf_cradle_mags_left")
    export_virtual(build_virtual_butterfly_base_mags(kb, cfg, "right"), "virt_bf_base_mags_right")
    export_virtual(build_virtual_butterfly_base_mags(kb, cfg, "left"), "virt_bf_base_mags_left")
    export_virtual(build_virtual_butterfly_base_feet(geom, kb, cfg, "right"), "virt_bf_base_feet_right")
    export_virtual(build_virtual_butterfly_base_feet(geom, kb, cfg, "left"), "virt_bf_base_feet_left")
    export_virtual(build_virtual_butterfly_hinge_m3(geom, kb, cfg, "right"), "virt_bf_hinge_m3_right")
    export_virtual(build_virtual_butterfly_hinge_m3(geom, kb, cfg, "left"), "virt_bf_hinge_m3_left")

    pair_vol = sum((p["volume_cm3"] or 0.0) * p["qty_pair"] for p in parts_meta if "pin_" not in p["name"])
    print(f"\n  Dual-Axis Pair solid volume : {pair_vol:.1f} cm³")
    print(f"  Est. PETG print weight (20% infill, 4 walls, ~0.62x solid): ~{pair_vol * 0.62 * 1.27:.0f} g for BOTH dual-axis halves!")

    manifest = {
        "kb_bottom_outer_z": cfg.cradle_top_z(kb),
        "pcb_width_mm": geom["pcb_bbox_mm"]["width"],
        "cradle_z_range": [cfg.cradle_bot_z(kb), cfg.cradle_top_z(kb)],
        "base_z_range": [cfg.base_bot_z(kb), cfg.base_top_z(kb)],
        "hinge_axis_xz": [cfg.hinge_x, cfg.hinge_z(kb)],
        "kickstand_pivot_xz": [cfg.kickstand_pivot_x, cfg.kickstand_pivot_z(kb)],
        "tilt_pivot_z": cfg.tilt_pivot_z(kb),
        "tilt_bays": {
            "front_y": list(cfg.tilt_front_bay_y_range),
            "rear_y": list(cfg.tilt_rear_bay_y_range),
            "inner_x": list(cfg.tilt_subbay_inner_x),
            "outer_x": list(cfg.tilt_subbay_outer_x),
            "pivot_inset": cfg.tilt_pivot_inset_from_stop,
            "deploy_angle_deg": cfg.tilt_deploy_angle_deg,
        },
        "pair_solid_volume_cm3": round(pair_vol, 2),
        "ratchet_notches": notches,
        "parts": parts_meta,
    }
    (OUT_ROOT / "butterfly_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    bad = [p["name"] for p in parts_meta if not (p["watertight"] and p["fits_bambu_x2d"])]
    print(f"Done in {time.time() - t0:.1f}s. Exported {len(parts_meta)} printable parts. Watertight issues: {bad}")
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
