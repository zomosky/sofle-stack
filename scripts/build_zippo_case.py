#!/usr/bin/env python3
"""Build all FDM-Optimized Z-Split Oversized-Sofle Pebble Zippo Case parts (v3) in STEP +
crown-down print-oriented STL (ready for Bambu X2D 256x256x260 mm), run automated
watertightness, build-plate fit AND quantitative per-triangle FDM overhang audits via
trimesh, and export virtual verification components for Blender 5.2.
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

from src.config import CaseConfig, load_pcb_geometry
from src.zippo_case import (
    build_tall_encoder_knob,
    build_virtual_cables,
    build_virtual_drawer_magnets,
    build_virtual_latch_magnets,
    build_virtual_m3_hinge_hw,
    build_virtual_m3_latch_hw,
    build_virtual_seam_tie_bolts,
    build_virtual_zippo_magnets,
    build_zippo_arch_rail,
    build_zippo_axis_pin_printable,
    build_zippo_body_and_lid_split,
    build_zippo_cable_drawer,
    build_zippo_latch_arm,
    build_zippo_liner_body,
    build_zippo_liner_lid,
    build_zippo_top_pad,
    hinge_knuckle_z_ranges,
    magnet_seam_centers_yz,
)
from src.zippo_config import ZippoCaseConfig
from src.zippo_graphics import build_shell_graphics_inlays, export_bambu_multipart_3mf


OUT_ROOT = ROOT / "out" / "zippo"
OUT_STEP = OUT_ROOT / "step"
OUT_STL = OUT_ROOT / "stl"
OUT_STL_MC = OUT_STL / "multicolor"
OUT_3MF = OUT_ROOT / "3mf"
OUT_COMP = OUT_ROOT / "components"
X2D_BUILD_MM = (256.0, 256.0, 260.0)


def _orient_for_print_with_offset(shape, rot_euler_deg: tuple[float, float, float]):
    rotated = shape.moved(Location((0.0, 0.0, 0.0), rot_euler_deg))
    bb = rotated.bounding_box()
    shift = (-bb.min.X, -bb.min.Y, -bb.min.Z)
    return rotated.moved(Location(shift)), shift


def _apply_parent_print_transform(shape, rot_euler_deg: tuple[float, float, float], shift: tuple[float, float, float]):
    return shape.moved(Location((0.0, 0.0, 0.0), rot_euler_deg)).moved(Location(shift))


def _overhang_stats(mesh: trimesh.Trimesh, z_min_check: float = 0.45) -> dict:
    """Measure downward-facing surface area above `z_min_check` (excludes flush 0.40 mm bed-layer
    multi-color inlay ceilings that sit directly on top of the solid inlay filament!).
    """
    nz = mesh.face_normals[:, 2]
    cz = mesh.triangles_center[:, 2]
    areas = mesh.area_faces
    mask_down = (nz < -0.01) & (cz > z_min_check)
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
    qty: int = 1,
    material: str = "PETG / ASA",
    note: str = "",
    inlays: dict | None = None,
    threemf_spec: tuple[str, str, tuple[str, str], tuple[str, str]] | None = None,
) -> dict:
    """Export printable part (STEP + assembly STL + bed-oriented STL), plus aligned flush
    multi-color inlay STLs & a single Bambu Studio multi-part `.3mf` when `inlays` is given.
    """
    step_path = OUT_STEP / f"{name}.step"
    stl_asm_path = OUT_COMP / f"{name}.stl"
    stl_print_path = OUT_STL / f"{name}.stl"

    export_step(shape, str(step_path))
    export_stl(shape, str(stl_asm_path), tolerance=0.06, angular_tolerance=0.12)

    placed, shift = _orient_for_print_with_offset(shape, rot_euler_deg)
    export_stl(placed, str(stl_print_path), tolerance=0.06, angular_tolerance=0.12)

    mesh = trimesh.load_mesh(str(stl_print_path))
    bb = mesh.bounds
    size = [round(float(x), 2) for x in (bb[1] - bb[0])]
    fits_x2d = (
        size[0] <= X2D_BUILD_MM[0]
        and size[1] <= X2D_BUILD_MM[1]
        and size[2] <= X2D_BUILD_MM[2]
    )
    ovh = _overhang_stats(mesh)

    mc_info = None
    if inlays is not None and threemf_spec is not None:
        OUT_STL_MC.mkdir(parents=True, exist_ok=True)
        OUT_3MF.mkdir(parents=True, exist_ok=True)
        mf_name, base_hex, (c1_label, c1_hex), (c2_label, c2_hex) = threemf_spec
        mf_parts: list[tuple[str, Path, str]] = [(f"{name}_base", stl_print_path, base_hex)]
        inlay_wt_ok = True
        for key, label, hx in (("c1", c1_label, c1_hex), ("c2", c2_label, c2_hex)):
            in_shape = inlays.get(key)
            if in_shape is None:
                continue
            asm_in = OUT_COMP / f"{name}_inlay_{key}.stl"
            prt_in = OUT_STL_MC / f"{name}_inlay_{label}.stl"
            export_stl(in_shape, str(asm_in), tolerance=0.05, angular_tolerance=0.12)
            in_placed = _apply_parent_print_transform(in_shape, rot_euler_deg, shift)
            export_stl(in_placed, str(prt_in), tolerance=0.05, angular_tolerance=0.12)
            m_in = trimesh.load_mesh(str(prt_in))
            if not bool(m_in.is_watertight):
                inlay_wt_ok = False
            mf_parts.append((f"{name}_{label}", prt_in, hx))
        mf_path = OUT_3MF / f"{mf_name}.3mf"
        export_bambu_multipart_3mf(mf_path, mf_name, mf_parts)
        mc_info = {
            "3mf": str(mf_path.relative_to(ROOT)),
            "inlays_watertight": inlay_wt_ok,
            "bodies": [p[0] for p in mf_parts],
        }

    info = {
        "name": name,
        "qty": qty,
        "material": material,
        "watertight": bool(mesh.is_watertight),
        "fits_bambu_x2d": bool(fits_x2d),
        "volume_cm3": round(float(mesh.volume) / 1000.0, 2) if mesh.is_volume else None,
        "faces": int(len(mesh.faces)),
        "print_size_mm": size,
        "overhang_audit": ovh,
        "multicolor": mc_info,
        "note": note,
    }
    status = "OK" if (info["watertight"] and info["fits_bambu_x2d"] and (mc_info is None or mc_info["inlays_watertight"])) else "WARN"
    vol_str = f"{info['volume_cm3']:6.2f}" if info["volume_cm3"] is not None else "  None"
    mc_str = f" | 3MF={len(mc_info['bodies'])}c wt={mc_info['inlays_watertight']}" if mc_info else ""
    print(
        f"  [{status}] {name:26s} | qty={qty} | wt={str(info['watertight']):5s} | "
        f">45°={ovh['gt45_mm2']:5.1f}mm2 ({ovh['gt45_pct']:4.2f}%) | vol={vol_str} cm3 | print={size}{mc_str}"
    )
    return info


def export_comp(shape, name: str) -> None:
    stl_path = OUT_COMP / f"{name}.stl"
    export_stl(shape, str(stl_path), tolerance=0.08, angular_tolerance=0.15)


def main() -> None:
    t0 = time.time()
    OUT_STEP.mkdir(parents=True, exist_ok=True)
    OUT_STL.mkdir(parents=True, exist_ok=True)
    OUT_COMP.mkdir(parents=True, exist_ok=True)

    # Clean stale replaced parts
    for stale in (
        "zippo_body", "zippo_lid", "zippo_divider", "zippo_cradle_bottom",
        "zippo_hinge_rail", "zippo_hinge_pin_printable", "zippo_latch_pin_printable",
        "zippo_cable_shelf",
    ):
        for d, ext in ((OUT_STEP, ".step"), (OUT_STL, ".stl"), (OUT_COMP, ".stl")):
            p = d / f"{stale}{ext}"
            if p.exists():
                p.unlink()

    case_cfg = CaseConfig()
    zcfg = ZippoCaseConfig()
    geom = load_pcb_geometry()

    print("=== 1. Building FDM-Optimized Z-Split Crown-Down Pebble Zippo (v3) ===")
    (
        body_front,
        body_back,
        lid_front,
        lid_back,
        outer_peb,
        inner_peb,
        outer_face,
        inner_face,
    ) = build_zippo_body_and_lid_split(geom, case_cfg, zcfg)

    latch_arm = build_zippo_latch_arm(case_cfg, zcfg)
    liner_body_front = build_zippo_liner_body(case_cfg, zcfg, outer_face, side="front")
    liner_body_back = build_zippo_liner_body(case_cfg, zcfg, outer_face, side="back")
    liner_lid_front = build_zippo_liner_lid(case_cfg, zcfg, outer_face, side="front")
    liner_lid_back = build_zippo_liner_lid(case_cfg, zcfg, outer_face, side="back")
    cable_drawer = build_zippo_cable_drawer(case_cfg, zcfg, outer_peb)
    top_pad = build_zippo_top_pad(case_cfg, zcfg, inner_peb)
    arch_rail = build_zippo_arch_rail(case_cfg, zcfg, inner_face)
    axis_pin = build_zippo_axis_pin_printable(zcfg)

    print("=== 1b. Building Flush Multi-Color Inlays (Keycaps Front | PCB X-Ray Back | Cable Icon Drawer) ===")
    inlays = build_shell_graphics_inlays(geom, case_cfg, zcfg, outer_face)
    if inlays["zippo_body_front"]["cut"] is not None:
        body_front = body_front.cut(inlays["zippo_body_front"]["cut"])
    if inlays["zippo_lid_front"]["cut"] is not None:
        lid_front = lid_front.cut(inlays["zippo_lid_front"]["cut"])
    if inlays["zippo_body_back"]["cut"] is not None:
        body_back = body_back.cut(inlays["zippo_body_back"]["cut"])
    if inlays["zippo_lid_back"]["cut"] is not None:
        lid_back = lid_back.cut(inlays["zippo_lid_back"]["cut"])
    if inlays["zippo_cable_drawer"]["cut"] is not None:
        cable_drawer = cable_drawer.cut(inlays["zippo_cable_drawer"]["cut"])

    print("=== 2. Exporting STEP, Print STLs, Bambu Multi-Part .3mf & Running Overhang Audit ===")
    parts_manifest = [
        export_printable(
            body_front, "zippo_body_front", (180.0, 0.0, 0.0), qty=1, material="PETG / ASA (Multi-Color)",
            note="Crown-down flat; 1:1 assembled keycaps line-art inlay (0.40mm 2-layer flush!)",
            inlays=inlays["zippo_body_front"],
            threemf_spec=("zippo_body_front_keycaps_multicolor", "#2B323C", ("keycap_lines", "#EDF2F7"), ("accent_orange", "#E06024")),
        ),
        export_printable(
            body_back, "zippo_body_back", (0.0, 0.0, 0.0), qty=1, material="PETG / ASA (Multi-Color)",
            note="Crown-down flat; 1:1 simplified PCB X-ray copper+silkscreen inlay (clears all M3x16 holes!)",
            inlays=inlays["zippo_body_back"],
            threemf_spec=("zippo_body_back_pcb_multicolor", "#242A33", ("pcb_copper", "#D4A44C"), ("pcb_silk", "#E2E8F0")),
        ),
        export_printable(
            lid_front, "zippo_lid_front", (180.0, 0.0, 0.0), qty=1, material="PETG / ASA (Multi-Color)",
            note="Crown-down flat; 1:1 OLED + orange EC11 knob + thumb keycaps inlay",
            inlays=inlays["zippo_lid_front"],
            threemf_spec=("zippo_lid_front_keycaps_multicolor", "#36404D", ("keycap_lines", "#EDF2F7"), ("accent_orange", "#E06024")),
        ),
        export_printable(
            lid_back, "zippo_lid_back", (0.0, 0.0, 0.0), qty=1, material="PETG / ASA (Multi-Color)",
            note="Crown-down flat; 1:1 MCU 24-pin + EC11 + TRRS PCB X-ray inlay",
            inlays=inlays["zippo_lid_back"],
            threemf_spec=("zippo_lid_back_pcb_multicolor", "#2C3540", ("pcb_copper", "#D4A44C"), ("pcb_silk", "#E2E8F0")),
        ),
        export_printable(
            latch_arm, "zippo_latch_arm", (0.0, 0.0, 0.0), qty=1, material="PETG / ASA",
            note="Side-lying; rigid 90° shear lock + 2x Φ6x2 45°-teardrop magnets (0% overhang, zero wear!)",
        ),
        export_printable(
            cable_drawer, "zippo_cable_drawer", (0.0, 0.0, 0.0), qty=1, material="PETG / ASA (Multi-Color)",
            note="Flat on -Z floor; anti-drop detent + cable-retain lip + flush dual-head USB-C cable icon!",
            inlays=inlays["zippo_cable_drawer"],
            threemf_spec=("zippo_cable_drawer_icon_multicolor", "#2E5462", ("cable_lines", "#EDF2F7"), ("accent_orange", "#E06024")),
        ),
        export_printable(
            liner_body_front, "zippo_liner_body_front", (180.0, 0.0, 0.0), qty=1,
            material="TPU 95A (or 8mm EVA foam)", note="Flat on bed (0% overhang)",
        ),
        export_printable(
            liner_body_back, "zippo_liner_body_back", (0.0, 0.0, 0.0), qty=1,
            material="TPU 95A (or 8mm EVA foam)", note="Flat on bed (0% overhang)",
        ),
        export_printable(
            liner_lid_front, "zippo_liner_lid_front", (180.0, 0.0, 0.0), qty=1,
            material="TPU 95A (or 8mm EVA foam)", note="Flat on bed (0% overhang); Φ28mm tall-knob cutout",
        ),
        export_printable(
            liner_lid_back, "zippo_liner_lid_back", (0.0, 0.0, 0.0), qty=1,
            material="TPU 95A (or 8mm EVA foam)", note="Flat on bed (0% overhang); Φ28mm tall-knob cutout",
        ),
        export_printable(
            top_pad, "zippo_top_pad", (0.0, -90.0, 0.0), qty=1,
            material="TPU 95A (or 3.6mm EVA foam)", note="Flat on bed (0% overhang)",
        ),
        export_printable(
            arch_rail, "zippo_arch_rail", (0.0, 0.0, 0.0), qty=1,
            material="TPU 95A", note="Flat on bed (0% overhang); curved +Y arch waist guide",
        ),
        export_printable(
            axis_pin, "zippo_axis_pin_printable", (0.0, -90.0, 0.0), qty=3,
            material="PETG / ASA (optional)", note="Flat D-face on bed; replaces all 3x D4xL25-M3 shoulder bolts",
        ),
    ]

    print("=== 3. Exporting Virtual Verification Components ===")
    export_comp(build_tall_encoder_knob(geom, case_cfg, zcfg, "right"), "comp_encoder_tall_right")
    export_comp(build_tall_encoder_knob(geom, case_cfg, zcfg, "left"), "comp_encoder_tall_left")
    export_comp(build_virtual_zippo_magnets(case_cfg, zcfg, is_lid=False), "comp_zippo_magnets_body")
    export_comp(build_virtual_zippo_magnets(case_cfg, zcfg, is_lid=True), "comp_zippo_magnets_lid")
    export_comp(build_virtual_latch_magnets(case_cfg, zcfg), "comp_zippo_magnets_latch")
    export_comp(build_virtual_drawer_magnets(case_cfg, zcfg), "comp_zippo_magnets_drawer")
    export_comp(build_virtual_m3_hinge_hw(case_cfg, zcfg), "comp_zippo_m3_hinge_hw")
    export_comp(build_virtual_m3_latch_hw(case_cfg, zcfg), "comp_zippo_m3_latch_hw")
    export_comp(build_virtual_seam_tie_bolts(case_cfg, zcfg, outer_face, is_lid=False), "comp_zippo_tie_bolts_body")
    export_comp(build_virtual_seam_tie_bolts(case_cfg, zcfg, outer_face, is_lid=True), "comp_zippo_tie_bolts_lid")
    export_comp(build_virtual_cables(case_cfg, zcfg), "comp_zippo_cables")

    zm = zcfg.z_mid(case_cfg)
    xh, yh = zcfg.hinge_axis_xy
    xlp, ylp = zcfg.latch_pivot_xy
    knuckles = hinge_knuckle_z_ranges(case_cfg, zcfg)
    z_hmin, z_hmax = knuckles[0][1], knuckles[-1][2]
    ear_z_outer = 0.5 * zcfg.latch_arm_z + zcfg.hinge_axial_gap + zcfg.latch_ear_z
    pin_h_bot = axis_pin.moved(Location((xh, yh, z_hmin + 0.15)))
    pin_h_top = axis_pin.moved(Location((0.0, 0.0, 0.0), (180.0, 0.0, 0.0))).moved(
        Location((xh, yh, z_hmax - 0.15))
    )
    pin_l_asm = axis_pin.moved(Location((0.0, 0.0, 0.0), (180.0, 0.0, 0.0))).moved(
        Location((xlp, ylp, zm + ear_z_outer - 0.15))
    )
    export_comp(pin_h_bot, "comp_zippo_hinge_pin_bot_asm")
    export_comp(pin_h_top, "comp_zippo_hinge_pin_top_asm")
    export_comp(pin_l_asm, "comp_zippo_latch_pin_asm")

    manifest = {
        "config_summary": zcfg.summary(case_cfg),
        "pcb_width_mm": geom["pcb_bbox_mm"]["width"],
        "knuckles_z": [
            {"index": i + 1, "owner": o, "z0": z0, "z1": z1}
            for i, (o, z0, z1) in enumerate(knuckles)
        ],
        "magnet_centers_yz": [
            {"wall": w, "y": ym, "z": zm_c}
            for w, ym, zm_c in magnet_seam_centers_yz(case_cfg, zcfg)
        ],
        "tie_bolts_xy": {
            "body": [list(p) for p in zcfg.body_tie_bolts_xy],
            "lid": [list(p) for p in zcfg.lid_tie_bolts_xy],
        },
        "parts": parts_manifest,
    }
    (OUT_ROOT / "zippo_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    bad = [p["name"] for p in parts_manifest if not (p["watertight"] and p["fits_bambu_x2d"])]
    if bad:
        raise RuntimeError(f"Parts failed watertight/X2D check: {bad}")
    print(f"\nAll {len(parts_manifest)} FDM-optimized parts WATERTIGHT & FIT Bambu X2D in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
