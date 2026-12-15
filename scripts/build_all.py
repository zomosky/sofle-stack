#!/usr/bin/env python3
"""Build all Sofle RGB MX parametric case parts (STEP + print-ready STL) and virtual
reference components for Blender 5.2 verification & rendering.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import trimesh
from build123d import Location, export_step, export_stl, mirror, Plane

from src.case_bottom import build_bottom_plate, build_reset_button
from src.case_top import (
    build_fit_check_controller_corner,
    build_oled_acrylic_cover,
    build_top_shell_left,
    build_top_shell_right,
)
from src.components import (
    build_alps_switch,
    build_alps_switch_panda,
    build_battery_304070,
    build_brass_standoffs,
    build_controller_assembly,
    build_ec11_dshaft,
    build_ec11_knob_assembled,
    build_ec11_knob_printable,
    build_encoder_and_knob,
    build_hotswap_sockets,
    build_keycaps,
    build_m2_screws,
    build_magnets,
    build_mx_switches,
    build_oled_module,
    build_pcb_solid,
    build_ports_and_switches,
    build_power_slider_assembled,
    build_power_slider_panda_assembled,
    build_power_slider_panda_printable,
    build_power_slider_printable,
    build_reset_button_assembled,
    build_silicone_feet,
    build_top_smd_and_clips,
    build_trrs_dust_plug_assembled,
    build_trrs_dust_plug_printable,
    build_trrs_plug,
    build_underside_parts,
    build_usbc_cable,
    build_usbc_cable_panda,
)
from src.config import CaseConfig, load_pcb_geometry


OUT_STEP = ROOT / "out" / "step"
OUT_STL = ROOT / "out" / "stl"
OUT_COMP = ROOT / "out" / "components"


def export_pair(shape, name: str, print_flip_x: bool = False) -> dict:
    """Export both STEP (assembly coords) and high-res STL (assembly + optional print-oriented)."""
    step_path = OUT_STEP / f"{name}.step"
    stl_asm_path = OUT_COMP / f"{name}.stl"
    stl_print_path = OUT_STL / f"{name}.stl"

    export_step(shape, str(step_path))
    export_stl(shape, str(stl_asm_path), tolerance=0.05, angular_tolerance=0.1)

    if print_flip_x:
        # Rotate 180 deg around X so top flat surface rests on build plate (if desired)
        # Note: for our sculpted top shell with raised OLED island + integrated plate,
        # printing RIGHT-SIDE-UP with tree support ONLY under plate or flat on split seam
        # gives the best top chamfer/bevel finish on Bambu X2D! So we place z_min = 0.
        bb = shape.bounding_box()
        placed = shape.moved(Location((0, 0, -bb.min.Z)))
    else:
        bb = shape.bounding_box()
        placed = shape.moved(Location((0, 0, -bb.min.Z)))
    export_stl(placed, str(stl_print_path), tolerance=0.05, angular_tolerance=0.1)

    mesh = trimesh.load_mesh(str(stl_print_path))
    bb_m = mesh.bounds
    size = bb_m[1] - bb_m[0]
    info = {
        "name": name,
        "watertight": bool(mesh.is_watertight),
        "volume_cm3": round(float(mesh.volume) / 1000.0, 2) if mesh.is_volume else None,
        "faces": int(len(mesh.faces)),
        "size_mm": [round(float(x), 2) for x in size],
    }
    print(
        f"  [OK] {name:30s} | watertight={info['watertight']} | "
        f"vol={info['volume_cm3']} cm3 | size={info['size_mm']} mm | faces={info['faces']}"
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

    cfg = CaseConfig()
    geom = load_pcb_geometry()
    pcb_w = geom["pcb_bbox_mm"]["width"]

    print("=== 1. Building Case Shells (Right & Left) ===")
    top_right = build_top_shell_right(geom, cfg)
    top_left = build_top_shell_left(top_right, geom)
    bot_right = build_bottom_plate(geom, cfg, hand="right")
    bot_left = build_bottom_plate(geom, cfg, hand="left")
    oled_cover_right = build_oled_acrylic_cover(geom, cfg)
    oled_cover_left = mirror(oled_cover_right, about=Plane.YZ.offset(pcb_w / 2.0))
    reset_button = build_reset_button(cfg)
    power_slider = build_power_slider_printable(cfg)
    power_slider_panda = build_power_slider_panda_printable(cfg)
    trrs_dust_plug = build_trrs_dust_plug_printable(cfg)
    ec11_knob = build_ec11_knob_printable(cfg)
    fit_check = build_fit_check_controller_corner(top_right)

    print("=== 2. Exporting STEP & Print-Ready STL ===")
    manifest = []
    manifest.append(export_pair(top_right, "sofle_top_right"))
    manifest.append(export_pair(top_left, "sofle_top_left"))
    manifest.append(export_pair(bot_right, "sofle_bottom_right"))
    manifest.append(export_pair(bot_left, "sofle_bottom_left"))
    manifest.append(export_pair(oled_cover_right, "sofle_oled_cover_right"))
    manifest.append(export_pair(oled_cover_left, "sofle_oled_cover_left"))
    manifest.append(export_pair(reset_button, "sofle_reset_button"))
    manifest.append(export_pair(power_slider, "sofle_power_slider"))
    manifest.append(export_pair(power_slider_panda, "sofle_power_slider_panda"))
    manifest.append(export_pair(trrs_dust_plug, "sofle_trrs_plug"))
    manifest.append(export_pair(ec11_knob, "sofle_ec11_knob"))
    manifest.append(export_pair(fit_check, "fit_check_controller_corner"))

    print("=== 3. Building & Exporting Virtual Assembly Reference Components ===")
    for hand in ("right", "left"):
        export_comp(build_pcb_solid(geom, cfg, hand), f"comp_pcb_{hand}")
        export_comp(build_hotswap_sockets(geom, cfg, hand), f"comp_hotswap_{hand}")
        export_comp(build_controller_assembly(geom, cfg, hand), f"comp_controller_{hand}")
        export_comp(build_oled_module(geom, cfg, hand), f"comp_oled_{hand}")
        export_comp(build_ports_and_switches(geom, cfg, hand), f"comp_ports_{hand}")
        export_comp(build_reset_button_assembled(geom, cfg, hand, 0.0), f"comp_reset_button_{hand}")
        export_comp(build_reset_button_assembled(geom, cfg, hand, 0.60), f"comp_reset_button_pressed_{hand}")
        export_comp(build_trrs_plug(geom, cfg, hand), f"comp_trrs_plug_{hand}")
        export_comp(build_trrs_dust_plug_assembled(geom, cfg, hand), f"comp_trrs_dust_plug_{hand}")
        export_comp(build_underside_parts(geom, cfg, hand, "on"), f"comp_underside_parts_{hand}")
        export_comp(build_alps_switch(geom, cfg, hand, "on"), f"comp_alps_switch_on_{hand}")
        export_comp(build_alps_switch(geom, cfg, hand, "off"), f"comp_alps_switch_off_{hand}")
        export_comp(build_power_slider_assembled(geom, cfg, hand, "on"), f"comp_power_slider_on_{hand}")
        export_comp(build_power_slider_assembled(geom, cfg, hand, "off"), f"comp_power_slider_off_{hand}")
        export_comp(build_alps_switch_panda(geom, cfg, hand, "on"), f"comp_alps_switch_panda_on_{hand}")
        export_comp(build_alps_switch_panda(geom, cfg, hand, "off"), f"comp_alps_switch_panda_off_{hand}")
        export_comp(build_power_slider_panda_assembled(geom, cfg, hand, "on"), f"comp_power_slider_panda_on_{hand}")
        export_comp(build_power_slider_panda_assembled(geom, cfg, hand, "off"), f"comp_power_slider_panda_off_{hand}")
        export_comp(build_usbc_cable_panda(geom, cfg, hand), f"comp_usbc_cable_panda_{hand}")
        export_comp(build_ec11_dshaft(geom, cfg, hand), f"comp_ec11_dshaft_{hand}")
        export_comp(build_ec11_knob_assembled(geom, cfg, hand, 0.0), f"comp_ec11_knob_{hand}")
        export_comp(build_ec11_knob_assembled(geom, cfg, hand, 0.50), f"comp_ec11_knob_clicked_{hand}")
        export_comp(build_top_smd_and_clips(geom, cfg, hand), f"comp_smd_top_{hand}")
        export_comp(build_encoder_and_knob(geom, cfg, hand), f"comp_encoder_{hand}")
        export_comp(build_battery_304070(geom, cfg, hand), f"comp_battery_{hand}")
        export_comp(build_mx_switches(geom, cfg, hand), f"comp_switches_{hand}")
        export_comp(build_keycaps(geom, cfg, "cherry", 0.0, hand), f"comp_keycaps_cherry_rest_{hand}")
        export_comp(build_keycaps(geom, cfg, "cherry", 4.0, hand), f"comp_keycaps_cherry_pressed_{hand}")
        export_comp(build_keycaps(geom, cfg, "oem", 0.0, hand), f"comp_keycaps_oem_rest_{hand}")
        export_comp(build_keycaps(geom, cfg, "oem", 4.0, hand), f"comp_keycaps_oem_pressed_{hand}")
        export_comp(build_magnets(geom, cfg, hand), f"comp_magnets_{hand}")
        export_comp(build_silicone_feet(geom, cfg, hand), f"comp_feet_{hand}")
        export_comp(build_brass_standoffs(geom, cfg, hand), f"comp_standoffs_{hand}")
        export_comp(build_m2_screws(geom, cfg, hand), f"comp_screws_{hand}")
        export_comp(build_usbc_cable(geom, cfg, hand), f"comp_usbc_cable_{hand}")

    meta = {
        "pcb_width_mm": pcb_w,
        "pcb_height_mm": geom["pcb_bbox_mm"]["height"],
        "bottom_outer_z": cfg.bottom_outer_z,
        "bottom_split_z": cfg.bottom_split_z,
        "plate_top_z": cfg.plate_top_z,
        "key_bezel_top_z": cfg.key_bezel_top_z,
        "oled_deck_top_z": cfg.oled_deck_top_z,
        "battery_center_xy": list(cfg.battery_center_xy),
        "parts": manifest,
    }
    (ROOT / "out" / "build_manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"\nDone in {time.time() - t0:.1f}s! Manifest saved to out/build_manifest.json")


if __name__ == "__main__":
    main()
