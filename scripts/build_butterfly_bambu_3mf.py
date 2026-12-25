#!/usr/bin/env python3
"""Generate a clean, settings-free 3-plate Bambu Studio (.3mf) layout
(`bambu3mf/butterfly_stand_plated.3mf`) and a 2D build-plate preview
(`renders/stand_butterfly/09_butterfly_bambu_plate_layout.png`) for the
Sofle Butterfly Stand.

STRICT SETTINGS-FREE DESIGN ("不要做打印方面的设置 我自己来"):
  - Contains ONLY 3D mesh geometry, human-readable object/plate names,
    multi-plate assignments, and exact flat-on-bed coordinates (Z_min = 0.000 mm).
  - Contains ZERO printer profiles, ZERO filament/AMS/extruder mappings,
    ZERO slice/process overrides (no project_settings.config, no
    filament_settings_*.config, no slice_info.config, no support/infill/wall/
    layer_height/extruder keys in model_settings.config).

3-Plate Layout (256 x 256 mm standard Bambu X2D / X1 / P1 / A1 build plate):
  Plate 1 (P1_RightHand_Main_11pcs):
    Full Right-hand structural set (11 parts) — ideal for a single-plate test print:
      1x butterfly_cradle_right, 1x butterfly_base_right, 1x butterfly_kickstand,
      4x butterfly_tilt_foot_tall, 4x butterfly_tilt_foot_short
  Plate 2 (P2_LeftHand_Main_11pcs):
    Full Left-hand structural set (11 parts):
      1x butterfly_cradle_left, 1x butterfly_base_left, 1x butterfly_kickstand,
      4x butterfly_tilt_foot_tall, 4x butterfly_tilt_foot_short
  Plate 3 (P3_Optional_DPins_14pcs):
    Optional printable D-pins grouped by joint row & R/L side (14 parts):
      Row 1: 2x butterfly_pin_main_hinge (R | L)
      Row 2: 4x butterfly_pin_kickstand  (R1,R2 | L1,L2)
      Row 3: 8x butterfly_pin_tilt_foot  (R1..R4 | L1..L4)
    Users using full metal screws can skip Plate 3; hybrid users can delete
    individual rows/sides directly in Bambu Studio.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
STL_DIR = ROOT / "out" / "stand_butterfly" / "stl"
MANIFEST_PATH = ROOT / "out" / "stand_butterfly" / "butterfly_manifest.json"
OUT_3MF = ROOT / "bambu3mf" / "butterfly_stand_plated.3mf"
LAYOUT_PREVIEW = ROOT / "renders" / "stand_butterfly" / "09_butterfly_bambu_plate_layout.png"

BED_W, BED_H = 256.0, 256.0
SAFE_MARGIN_MM = 10.0
MIN_PART_GAP_MM = 6.0
PLATE_PITCH_X = 307.2  # Native Bambu Studio 256mm bed pitch (256 * 1.2)
PLATE_PITCH_Y = -307.2

# Strict whitelist of metadata keys permitted in Metadata/model_settings.config
ALLOWED_MODEL_SETTINGS_KEYS = frozenset(
    {
        "name",
        "matrix",
        "source_file",
        "source_object_id",
        "source_volume_id",
        "source_offset_x",
        "source_offset_y",
        "source_offset_z",
        "plater_id",
        "plater_name",
        "locked",
        "object_id",
        "instance_id",
        "identify_id",
    }
)

FORBIDDEN_ARCHIVE_PATTERNS = (
    "project_settings",
    "filament_settings",
    "slice_info",
    "filament_sequence",
    "layer_heights_profile",
    "process_settings",
    "machine_settings",
)

# Visual role colors for the 2D layout preview ONLY (never written into 3MF)
ROLE_COLORS = {
    "cradle": ((52, 101, 148), (33, 66, 98)),
    "base": ((44, 128, 124), (27, 84, 81)),
    "kickstand": ((196, 124, 52), (132, 79, 26)),
    "tilt_tall": ((94, 148, 86), (56, 96, 50)),
    "tilt_short": ((142, 174, 92), (88, 114, 52)),
    "pin_hinge": ((112, 86, 152), (72, 52, 104)),
    "pin_kick": ((166, 92, 118), (112, 56, 76)),
    "pin_tilt": ((88, 116, 138), (52, 74, 92)),
}


@dataclass
class PlacedObject:
    plate_id: int
    name: str
    stl_name: str
    role: str
    group_label: str
    center_xy: tuple[float, float]
    rot_z_deg: float
    mesh: trimesh.Trimesh  # already rotated in Z, NOT yet centered
    size_xyz: tuple[float, float, float]
    xmin: float
    xmax: float
    ymin: float
    ymax: float


def _load_mesh(path: Path) -> trimesh.Trimesh:
    if not path.exists():
        raise FileNotFoundError(f"Required Butterfly STL missing: {path}")
    m = trimesh.load_mesh(str(path))
    if isinstance(m, trimesh.Scene):
        m = trimesh.util.concatenate(list(m.geometry.values()))
    if not m.is_watertight:
        raise RuntimeError(f"STL is not watertight: {path.name}")
    return m


def _rot_z_mesh(mesh: trimesh.Trimesh, deg: float) -> trimesh.Trimesh:
    if abs(deg) < 1e-6:
        return mesh.copy()
    m = mesh.copy()
    rad = math.radians(deg)
    R = trimesh.transformations.rotation_matrix(rad, [0.0, 0.0, 1.0])
    m.apply_transform(R)
    return m


def _detect_version_label() -> tuple[str, dict | None]:
    """Read butterfly_manifest.json if present to extract version tag & metadata."""
    if not MANIFEST_PATH.exists():
        return "Butterfly", None
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    ver = manifest.get("version")
    if isinstance(ver, str) and ver.strip():
        return ver.strip(), manifest
    # Fallback: look for v4 / v3.1 etc. in part notes
    for p in manifest.get("parts", []):
        m = re.search(r"\b(v\d+(?:\.\d+)?)\b", str(p.get("note", "")))
        if m:
            return m.group(1), manifest
    return "Butterfly", manifest


def _plate_origin(plate_idx_1based: int, total_plates: int = 3) -> tuple[float, float]:
    """Match Bambu Studio's native PartPlate grid layout: cols = ceil(sqrt(N)).
    For N=3 plates: cols=2 -> P1=(0,0), P2=(307.2,0), P3=(0,-307.2).
    """
    cols = max(1, math.ceil(math.sqrt(total_plates)))
    idx0 = plate_idx_1based - 1
    col = idx0 % cols
    row = idx0 // cols
    return col * PLATE_PITCH_X, row * PLATE_PITCH_Y


def _mesh_xml_object(obj_id: int, verts: np.ndarray, faces: np.ndarray, obj_uuid: str) -> str:
    lines = [
        f'  <object id="{obj_id}" p:UUID="{obj_uuid}" type="model">',
        "   <mesh>",
        "    <vertices>",
    ]
    lines.extend(f'     <vertex x="{v[0]:.5f}" y="{v[1]:.5f}" z="{v[2]:.5f}"/>' for v in verts)
    lines.append("    </vertices>")
    lines.append("    <triangles>")
    lines.extend(f'     <triangle v1="{f[0]}" v2="{f[1]}" v3="{f[2]}"/>' for f in faces)
    lines.append("    </triangles>")
    lines.append("   </mesh>")
    lines.append("  </object>")
    return "\n".join(lines)


def _make_placed(
    plate_id: int,
    name: str,
    stl_name: str,
    role: str,
    group_label: str,
    cx: float,
    cy: float,
    base_mesh: trimesh.Trimesh,
    rot_z_deg: float = 0.0,
) -> PlacedObject:
    m = _rot_z_mesh(base_mesh, rot_z_deg)
    bb_min, bb_max = m.bounds
    sz = bb_max - bb_min
    w, h, d = float(sz[0]), float(sz[1]), float(sz[2])
    return PlacedObject(
        plate_id=plate_id,
        name=name,
        stl_name=stl_name,
        role=role,
        group_label=group_label,
        center_xy=(cx, cy),
        rot_z_deg=rot_z_deg,
        mesh=m,
        size_xyz=(w, h, d),
        xmin=cx - w * 0.5,
        xmax=cx + w * 0.5,
        ymin=cy - h * 0.5,
        ymax=cy + h * 0.5,
    )


def _plan_hand_plate(
    plate_id: int,
    side_tag: str,  # "R" or "L"
    side_word: str,  # "right" or "left"
    meshes: dict[str, trimesh.Trimesh],
) -> list[PlacedObject]:
    """Parametrically pack one complete hand (11 parts) centered on 256x256 mm."""
    cradle_stl = f"butterfly_cradle_{side_word}.stl"
    base_stl = f"butterfly_base_{side_word}.stl"
    kick_stl = "butterfly_kickstand.stl"
    tall_stl = "butterfly_tilt_foot_tall.stl"
    short_stl = "butterfly_tilt_foot_short.stl"

    m_cradle = meshes[cradle_stl]
    m_base = meshes[base_stl]
    m_kick = meshes[kick_stl]
    m_tall = meshes[tall_stl]
    m_short = meshes[short_stl]

    wc, hc = float(m_cradle.extents[0]), float(m_cradle.extents[1])
    wb, hb = float(m_base.extents[0]), float(m_base.extents[1])
    wk, hk = float(m_kick.extents[0]), float(m_kick.extents[1])
    wt, ht = float(m_tall.extents[0]), float(m_tall.extents[1])
    ws, hs = float(m_short.extents[0]), float(m_short.extents[1])

    gap_frame_y = 16.0
    gap_col_x = 16.0
    gap_small = 10.0
    gap_rblock_y = 22.0

    tall_grid_w = 2.0 * wt + gap_small
    tall_grid_h = 2.0 * ht + gap_small
    short_grid_w = 2.0 * ws + gap_small
    short_grid_h = 2.0 * hs + gap_small

    col_l_w = max(wc, wb)
    col_l_h = hc + gap_frame_y + hb
    col_r_w = max(wk, tall_grid_w, short_grid_w)
    col_r_h = hk + gap_rblock_y + tall_grid_h + gap_rblock_y + short_grid_h

    tot_w = col_l_w + gap_col_x + col_r_w
    if tot_w > BED_W - 2.0 * SAFE_MARGIN_MM:
        # Tighten column gap gracefully if future geometry widens slightly
        gap_col_x = max(MIN_PART_GAP_MM + 2.0, (BED_W - 2.0 * SAFE_MARGIN_MM) - col_l_w - col_r_w)
        tot_w = col_l_w + gap_col_x + col_r_w

    x0 = (BED_W - tot_w) * 0.5
    cx_left = x0 + col_l_w * 0.5
    cx_right = x0 + col_l_w + gap_col_x + col_r_w * 0.5

    # Left column centered vertically around BED_H/2: Cradle on top, Base on bottom
    y_left_bot = (BED_H - col_l_h) * 0.5
    cy_base = y_left_bot + hb * 0.5
    cy_cradle = y_left_bot + hb + gap_frame_y + hc * 0.5

    # Right column centered vertically around BED_H/2: Kickstand (top) -> Tall 2x2 (mid) -> Short 2x2 (bot)
    y_right_bot = (BED_H - col_r_h) * 0.5
    short_bot_y = y_right_bot
    tall_bot_y = short_bot_y + short_grid_h + gap_rblock_y
    kick_cy = tall_bot_y + tall_grid_h + gap_rblock_y + hk * 0.5

    items: list[PlacedObject] = [
        _make_placed(
            plate_id,
            f"butterfly_cradle_{side_word}",
            cradle_stl,
            "cradle",
            f"上托架（{'右手' if side_tag == 'R' else '左手'}）",
            cx_left,
            cy_cradle,
            m_cradle,
        ),
        _make_placed(
            plate_id,
            f"butterfly_base_{side_word}",
            base_stl,
            "base",
            f"双轴底座（{'右手' if side_tag == 'R' else '左手'}）",
            cx_left,
            cy_base,
            m_base,
        ),
        _make_placed(
            plate_id,
            f"butterfly_kickstand_{side_tag}",
            kick_stl,
            "kickstand",
            "自锁撑杆",
            cx_right,
            kick_cy,
            m_kick,
        ),
    ]

    # 2x2 Tall tilt feet
    t_idx = 1
    for r in (1, 0):  # top row first
        for c in (0, 1):
            tx = cx_right - tall_grid_w * 0.5 + wt * 0.5 + c * (wt + gap_small)
            ty = tall_bot_y + ht * 0.5 + r * (ht + gap_small)
            items.append(
                _make_placed(
                    plate_id,
                    f"butterfly_tilt_foot_tall_{side_tag}{t_idx}",
                    tall_stl,
                    "tilt_tall",
                    "二段长俯仰脚 (±10°)",
                    tx,
                    ty,
                    m_tall,
                )
            )
            t_idx += 1

    # 2x2 Short tilt feet
    s_idx = 1
    for r in (1, 0):
        for c in (0, 1):
            sx = cx_right - short_grid_w * 0.5 + ws * 0.5 + c * (ws + gap_small)
            sy = short_bot_y + hs * 0.5 + r * (hs + gap_small)
            items.append(
                _make_placed(
                    plate_id,
                    f"butterfly_tilt_foot_short_{side_tag}{s_idx}",
                    short_stl,
                    "tilt_short",
                    "一段短俯仰脚 (±5°)",
                    sx,
                    sy,
                    m_short,
                )
            )
            s_idx += 1

    return items


def _plan_pins_plate(plate_id: int, meshes: dict[str, trimesh.Trimesh]) -> list[PlacedObject]:
    """Pack all 14 optional printable D-pins into 3 joint rows split cleanly into R (left) | L (right)."""
    pin_specs = [
        # (stl_name, base_name, role, label, count_per_hand)
        ("butterfly_pin_main_hinge.stl", "butterfly_pin_main_hinge", "pin_hinge", "主铰链 D 型插销", 1),
        ("butterfly_pin_kickstand.stl", "butterfly_pin_kickstand", "pin_kick", "撑杆 D 型插销", 2),
        ("butterfly_pin_tilt_foot.stl", "butterfly_pin_tilt_foot", "pin_tilt", "俯仰脚阶梯 D 型插销", 4),
    ]

    # Normalize each pin so its long axis lies along Y for uniform vertical rows
    prepared = []
    for stl_name, base_name, role, label, per_hand in pin_specs:
        m = meshes[stl_name]
        rot_z = 90.0 if m.extents[0] > m.extents[1] else 0.0
        m_rot = _rot_z_mesh(m, rot_z)
        prepared.append((stl_name, base_name, role, label, per_hand, rot_z, float(m_rot.extents[0]), float(m_rot.extents[1])))

    pin_gap_x = 12.0
    center_split_x = 28.0
    row_gap_y = 26.0

    row_heights = [p[7] for p in prepared]
    tot_h = sum(row_heights) + row_gap_y * (len(prepared) - 1)
    y_cursor_top = (BED_H + tot_h) * 0.5

    items: list[PlacedObject] = []
    for stl_name, base_name, role, label, per_hand, rot_z, pw, ph in prepared:
        cy = y_cursor_top - ph * 0.5
        y_cursor_top -= ph + row_gap_y

        # Left side of center = Right hand (R); Right side of center = Left hand (L)
        # Innermost edge of each half sits at BED_W/2 +/- center_split_x/2
        half_cx_r_end = BED_W * 0.5 - center_split_x * 0.5 - pw * 0.5
        half_cx_l_start = BED_W * 0.5 + center_split_x * 0.5 + pw * 0.5
        step = pw + pin_gap_x

        for i in range(per_hand):
            # Right hand placed left-to-right ending at half_cx_r_end
            cx_r = half_cx_r_end - (per_hand - 1 - i) * step
            suffix_r = "R" if per_hand == 1 else f"R{i + 1}"
            items.append(
                _make_placed(
                    plate_id,
                    f"{base_name}_{suffix_r}",
                    stl_name,
                    role,
                    label,
                    cx_r,
                    cy,
                    meshes[stl_name],
                    rot_z_deg=rot_z,
                )
            )
        for i in range(per_hand):
            cx_l = half_cx_l_start + i * step
            suffix_l = "L" if per_hand == 1 else f"L{i + 1}"
            items.append(
                _make_placed(
                    plate_id,
                    f"{base_name}_{suffix_l}",
                    stl_name,
                    role,
                    label,
                    cx_l,
                    cy,
                    meshes[stl_name],
                    rot_z_deg=rot_z,
                )
            )

    return items


def _audit_plate_placements(plates_meta: list[dict], placed: list[PlacedObject]) -> dict:
    """Verify margins >= SAFE_MARGIN_MM and pairwise gaps >= MIN_PART_GAP_MM."""
    summary: dict[int, dict] = {}
    for pm in plates_meta:
        pid = pm["id"]
        objs = [o for o in placed if o.plate_id == pid]
        min_edge = float("inf")
        min_gap = float("inf")
        for o in objs:
            edge_d = min(o.xmin, BED_W - o.xmax, o.ymin, BED_H - o.ymax)
            min_edge = min(min_edge, edge_d)
            if edge_d < SAFE_MARGIN_MM - 1e-6:
                raise RuntimeError(
                    f"Plate {pid} object {o.name} violates {SAFE_MARGIN_MM}mm safe margin: "
                    f"X=[{o.xmin:.2f},{o.xmax:.2f}] Y=[{o.ymin:.2f},{o.ymax:.2f}] (min edge={edge_d:.2f}mm)"
                )
        for i in range(len(objs)):
            a = objs[i]
            for j in range(i + 1, len(objs)):
                b = objs[j]
                dx = max(0.0, max(a.xmin - b.xmax, b.xmin - a.xmax))
                dy = max(0.0, max(a.ymin - b.ymax, b.ymin - a.ymax))
                # Chebyshev clearance between axis-aligned 2D boxes (exact separation along separating axis)
                if a.xmax <= b.xmin or b.xmax <= a.xmin or a.ymax <= b.ymin or b.ymax <= a.ymin:
                    sep = math.hypot(dx, dy) if (dx > 0.0 and dy > 0.0) else max(dx, dy)
                else:
                    raise RuntimeError(f"Plate {pid} OVERLAP detected between {a.name} and {b.name}!")
                min_gap = min(min_gap, sep)
                if sep < MIN_PART_GAP_MM - 1e-6:
                    raise RuntimeError(
                        f"Plate {pid} gap too tight ({sep:.2f}mm < {MIN_PART_GAP_MM}mm) between {a.name} and {b.name}!"
                    )
        summary[pid] = {
            "count": len(objs),
            "min_edge_mm": round(min_edge, 2),
            "min_gap_mm": round(min_gap, 2),
            "x_span_mm": (round(min(o.xmin for o in objs), 2), round(max(o.xmax for o in objs), 2)),
            "y_span_mm": (round(min(o.ymin for o in objs), 2), round(max(o.ymax for o in objs), 2)),
            "max_z_mm": round(max(o.size_xyz[2] for o in objs), 2),
        }
    return summary


def _write_clean_3mf(
    out_path: Path,
    version_tag: str,
    plates_meta: list[dict],
    placed: list[PlacedObject],
) -> None:
    obj_files: dict[str, str] = {}
    rels_entries: list[str] = []
    root_objects_xml: list[str] = []
    build_items_xml: list[str] = []
    ms_objects_xml: list[str] = []
    ms_plates_xml: list[str] = []
    ms_assemble_xml: list[str] = []

    next_id = 1
    identify_id = 100

    total_plates = len(plates_meta)
    for pm in plates_meta:
        pid = pm["id"]
        pox, poy = _plate_origin(pid, total_plates)
        plate_instances_xml: list[str] = []

        for o in [x for x in placed if x.plate_id == pid]:
            bb_min, bb_max = o.mesh.bounds
            center = 0.5 * (bb_min + bb_max)
            half_z = float(bb_max[2] - bb_min[2]) * 0.5

            asm_id = next_id
            next_id += 1
            sub_id = next_id
            next_id += 1

            sub_file_rel = f"/3D/Objects/object_{asm_id}.model"
            sub_file_zip = f"3D/Objects/object_{asm_id}.model"

            verts_c = o.mesh.vertices - center
            faces = np.asarray(o.mesh.faces, dtype=np.int64)
            n_faces = int(len(faces))

            obj_files[sub_file_zip] = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<model unit="millimeter" xml:lang="en-US" '
                'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
                'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
                'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
                'requiredextensions="p">\n'
                ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
                ' <resources>\n'
                + _mesh_xml_object(sub_id, verts_c, faces, str(uuid.uuid4()))
                + '\n </resources>\n <build/>\n</model>\n'
            )
            rels_entries.append(
                f' <Relationship Target="{sub_file_rel}" Id="rel-{asm_id}" '
                f'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            )

            root_objects_xml.append(
                f'  <object id="{asm_id}" p:UUID="{uuid.uuid4()}" type="model">\n'
                '   <components>\n'
                f'    <component p:path="{sub_file_rel}" objectid="{sub_id}" '
                f'p:UUID="{uuid.uuid4()}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>\n'
                '   </components>\n'
                '  </object>'
            )

            wx = pox + o.center_xy[0]
            wy = poy + o.center_xy[1]
            wz = half_z

            build_items_xml.append(
                f'  <item objectid="{asm_id}" p:UUID="{uuid.uuid4()}" '
                f'transform="1 0 0 0 1 0 0 0 1 {wx:.5f} {wy:.5f} {wz:.5f}" printable="1"/>'
            )

            # STRICTLY ZERO print/process/extruder metadata keys!
            ms_objects_xml.append(
                f'  <object id="{asm_id}">\n'
                f'    <metadata key="name" value="{o.name}"/>\n'
                f'    <metadata face_count="{n_faces}"/>\n'
                f'    <part id="{sub_id}" subtype="normal_part" uuid="{uuid.uuid4()}">\n'
                f'      <metadata key="name" value="{o.name}"/>\n'
                f'      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
                f'      <metadata key="source_file" value="{o.stl_name}"/>\n'
                f'      <metadata key="source_object_id" value="0"/>\n'
                f'      <metadata key="source_volume_id" value="0"/>\n'
                f'      <metadata key="source_offset_x" value="{center[0]:.6f}"/>\n'
                f'      <metadata key="source_offset_y" value="{center[1]:.6f}"/>\n'
                f'      <metadata key="source_offset_z" value="{center[2]:.6f}"/>\n'
                f'      <mesh_stat face_count="{n_faces}" edges_fixed="0" degenerate_facets="0" '
                f'facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n'
                f'    </part>\n'
                f'  </object>'
            )

            identify_id += 17
            plate_instances_xml.append(
                '    <model_instance>\n'
                f'      <metadata key="object_id" value="{asm_id}"/>\n'
                '      <metadata key="instance_id" value="0"/>\n'
                f'      <metadata key="identify_id" value="{identify_id}"/>\n'
                '    </model_instance>'
            )
            ms_assemble_xml.append(
                f'   <assemble_item object_id="{asm_id}" instance_id="0" '
                f'transform="1 0 0 0 1 0 0 0 1 {wx:.5f} {wy:.5f} {wz:.5f}" offset="0 0 0" />'
            )

        # STRICTLY ZERO filament_map_mode / filament_maps / print_sequence keys!
        ms_plates_xml.append(
            '  <plate>\n'
            f'    <metadata key="plater_id" value="{pid}"/>\n'
            f'    <metadata key="plater_name" value="{pm["plater_name"]}"/>\n'
            '    <metadata key="locked" value="false"/>\n'
            + "\n".join(plate_instances_xml)
            + '\n  </plate>'
        )

    root_model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
        'requiredextensions="p">\n'
        # Non-BambuStudio Application tag avoids Bambu Studio CLI/GUI assuming a
        # mandatory Metadata/project_settings.config while still importing all
        # <plate> assignments and coordinates from Metadata/model_settings.config.
        ' <metadata name="Application">SofleButterfly3MF</metadata>\n'
        ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
        f' <metadata name="Title">Sofle Butterfly Stand {version_tag} (3-Plate Geometry Only)</metadata>\n'
        ' <metadata name="Description">Settings-free 3-plate Bambu Studio layout (geometry and bed coordinates only; no printer, filament, or slicing overrides).</metadata>\n'
        ' <metadata name="Designer">zomosky</metadata>\n'
        ' <resources>\n'
        + "\n".join(root_objects_xml)
        + '\n </resources>\n'
        f' <build p:UUID="{uuid.uuid4()}">\n'
        + "\n".join(build_items_xml)
        + '\n </build>\n'
        '</model>\n'
    )

    model_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        + "\n".join(rels_entries)
        + '\n</Relationships>\n'
    )

    model_settings_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<config>\n'
        + "\n".join(ms_objects_xml)
        + "\n"
        + "\n".join(ms_plates_xml)
        + '\n  <assemble>\n'
        + "\n".join(ms_assemble_xml)
        + '\n  </assemble>\n'
        '</config>\n'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
        ' <Default Extension="config" ContentType="text/plain"/>\n'
        '</Types>\n'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
        '</Relationships>\n'
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("3D/3dmodel.model", root_model_xml)
        zf.writestr("3D/_rels/3dmodel.model.rels", model_rels_xml)
        for path_zip, xml_str in obj_files.items():
            zf.writestr(path_zip, xml_str)
        zf.writestr("Metadata/model_settings.config", model_settings_xml)


def _verify_generated_3mf(path: Path, expected_count: int) -> dict:
    """Round-trip verify the generated .3mf archive: XML validity, settings-free
    purity, UUID uniqueness, exact world Z_min == 0.000 mm, and zero 2D/3D overlaps."""
    ns = {
        "m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02",
        "p": "http://schemas.microsoft.com/3dmanufacturing/production/2015/06",
    }
    p_uuid_attr = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}UUID"
    p_path_attr = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"

    with zipfile.ZipFile(path, "r") as zf:
        names = zf.namelist()

        # 1. Settings-free archive file check
        for nm in names:
            low = nm.lower()
            for bad in FORBIDDEN_ARCHIVE_PATTERNS:
                if bad in low:
                    raise AssertionError(f"Forbidden settings file found in 3MF: {nm}")
            if not (
                nm in ("[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model", "3D/_rels/3dmodel.model.rels", "Metadata/model_settings.config")
                or (nm.startswith("3D/Objects/object_") and nm.endswith(".model"))
            ):
                raise AssertionError(f"Unexpected extra file in 3MF: {nm}")

        # 2. Parse every XML file
        parsed = {}
        for nm in names:
            parsed[nm] = ET.fromstring(zf.read(nm))

        # 3. Audit Metadata/model_settings.config keys strictly against whitelist
        ms = parsed["Metadata/model_settings.config"]
        seen_keys: set[str] = set()
        for md in ms.iter("metadata"):
            if "key" in md.attrib:
                k = md.attrib["key"]
                seen_keys.add(k)
                if k not in ALLOWED_MODEL_SETTINGS_KEYS:
                    raise AssertionError(f"Forbidden print/process metadata key in model_settings.config: key={k!r}")

        # 4. Validate UUIDs, unit="millimeter", component paths, and round-trip Z_min = 0.000 mm
        m3 = parsed["3D/3dmodel.model"]
        assert m3.attrib.get("unit") == "millimeter", "Root model unit must be millimeter"

        seen_uuids: set[str] = set()
        for elem in m3.iter():
            if p_uuid_attr in elem.attrib:
                u = elem.attrib[p_uuid_attr]
                uuid.UUID(u)  # raises ValueError if invalid
                assert u not in seen_uuids, f"Duplicate UUID in 3dmodel.model: {u}"
                seen_uuids.add(u)

        # Map object_id -> (sub_file_zip, sub_obj_id)
        obj_comp_map: dict[str, tuple[str, str]] = {}
        for obj in m3.findall("./m:resources/m:object", ns):
            oid = obj.attrib["id"]
            comps = obj.findall("./m:components/m:component", ns)
            assert len(comps) == 1, f"Expected 1 component for object {oid}"
            c_path = comps[0].attrib[p_path_attr].lstrip("/")
            assert c_path in names, f"Missing referenced object file {c_path}"
            obj_comp_map[oid] = (c_path, comps[0].attrib["objectid"])

        # Map object_id -> plate_id from model_settings.config
        obj_to_plate: dict[str, int] = {}
        for pl in ms.findall("./plate"):
            pid = int(next(md.attrib["value"] for md in pl.findall("metadata") if md.attrib.get("key") == "plater_id"))
            for mi in pl.findall("./model_instance"):
                oid = next(md.attrib["value"] for md in mi.findall("metadata") if md.attrib.get("key") == "object_id")
                obj_to_plate[oid] = pid

        # Map object_id -> assemble transform
        asm_tx: dict[str, str] = {}
        for ai in ms.findall("./assemble/assemble_item"):
            asm_tx[ai.attrib["object_id"]] = ai.attrib["transform"]

        items = m3.findall("./m:build/m:item", ns)
        assert len(items) == expected_count, f"Expected {expected_count} build items, got {len(items)}"
        assert len(obj_to_plate) == expected_count, f"Expected {expected_count} plated instances, got {len(obj_to_plate)}"

        max_abs_zmin = 0.0
        plate_world_boxes: dict[int, list[tuple[str, float, float, float, float]]] = {}

        for it in items:
            oid = it.attrib["objectid"]
            tx_str = it.attrib["transform"]
            assert asm_tx.get(oid) == tx_str, f"Transform mismatch between <item> and <assemble_item> for object {oid}"
            t = [float(x) for x in tx_str.split()]
            assert len(t) == 12
            c_path, sub_id = obj_comp_map[oid]
            sub_root = parsed[c_path]
            assert sub_root.attrib.get("unit") == "millimeter"
            sub_obj = sub_root.find(f"./m:resources/m:object[@id='{sub_id}']", ns)
            assert sub_obj is not None
            verts = np.array(
                [
                    (float(v.attrib["x"]), float(v.attrib["y"]), float(v.attrib["z"]))
                    for v in sub_obj.findall("./m:mesh/m:vertices/m:vertex", ns)
                ],
                dtype=np.float64,
            )
            # Apply 3MF 3x4 affine transform (row-major 3x3 linear + tx, ty, tz)
            # Standard 3MF: x' = m00*x + m10*y + m20*z + m30
            wx = t[0] * verts[:, 0] + t[3] * verts[:, 1] + t[6] * verts[:, 2] + t[9]
            wy = t[1] * verts[:, 0] + t[4] * verts[:, 1] + t[7] * verts[:, 2] + t[10]
            wz = t[2] * verts[:, 0] + t[5] * verts[:, 1] + t[8] * verts[:, 2] + t[11]

            z_min = float(wz.min())
            max_abs_zmin = max(max_abs_zmin, abs(z_min))
            assert abs(z_min) < 1e-3, f"Object {oid} not flat on bed: world Z_min={z_min:.5f} mm"

            pid = obj_to_plate[oid]
            pox, poy = _plate_origin(pid, len(ms.findall("./plate")))
            bx0, bx1 = float(wx.min() - pox), float(wx.max() - pox)
            by0, by1 = float(wy.min() - poy), float(wy.max() - poy)
            assert bx0 >= SAFE_MARGIN_MM - 0.05 and bx1 <= BED_W - SAFE_MARGIN_MM + 0.05, (
                f"Plate {pid} object {oid} outside X safe margin: [{bx0:.2f}, {bx1:.2f}]"
            )
            assert by0 >= SAFE_MARGIN_MM - 0.05 and by1 <= BED_H - SAFE_MARGIN_MM + 0.05, (
                f"Plate {pid} object {oid} outside Y safe margin: [{by0:.2f}, {by1:.2f}]"
            )
            plate_world_boxes.setdefault(pid, []).append((oid, bx0, bx1, by0, by1))

        # Verify zero 2D bbox overlaps directly from parsed 3MF world coordinates
        for pid, boxes in plate_world_boxes.items():
            for i in range(len(boxes)):
                o1, x0a, x1a, y0a, y1a = boxes[i]
                for j in range(i + 1, len(boxes)):
                    o2, x0b, x1b, y0b, y1b = boxes[j]
                    if not (x1a < x0b or x1b < x0a or y1a < y0b or y1b < y0a):
                        raise AssertionError(f"Round-trip 3MF overlap on Plate {pid}: object {o1} vs {o2}")

    return {
        "files_in_zip": len(names),
        "model_settings_keys": sorted(seen_keys),
        "max_abs_z_min_mm": round(max_abs_zmin, 6),
        "plates_verified": len(plate_world_boxes),
        "objects_verified": expected_count,
    }


def _resolve_bambu_preset(folder: Path, filename: str) -> dict:
    d = json.loads((folder / filename).read_text(encoding="utf-8"))
    chain = [d]
    while "inherits" in d:
        parent = folder / f"{d['inherits']}.json"
        if not parent.exists():
            break
        d = json.loads(parent.read_text(encoding="utf-8"))
        chain.append(d)
    merged: dict = {}
    for c in reversed(chain):
        merged.update(c)
    merged.pop("inherits", None)
    merged["from"] = "system"
    return merged


def _verify_with_bambu_studio_cli(
    path_3mf: Path,
    plates_meta: list[dict],
    placed: list[PlacedObject],
) -> dict | None:
    """When Bambu Studio is installed locally on macOS, verify the settings-free
    3MF imports cleanly with zero crashes, 36/36 manifold parts, and exact
    per-plate instance counts under a standard 256x256 mm user printer profile."""
    bs_bin = Path("/Applications/BambuStudio.app/Contents/MacOS/BambuStudio")
    res_bbl = Path("/Applications/BambuStudio.app/Contents/Resources/profiles/BBL")
    if not bs_bin.exists() or not res_bbl.exists():
        return None

    with tempfile.TemporaryDirectory(prefix="butterfly_bambu_audit_") as tmp_s:
        tmp = Path(tmp_s)
        datadir = tmp / "datadir"
        datadir.mkdir()

        # 1. Pure --info check (zero settings supplied)
        r_info = subprocess.run(
            [str(bs_bin), "--datadir", str(datadir), "--info", str(path_3mf)],
            capture_output=True,
            text=True,
        )
        if r_info.returncode != 0:
            raise RuntimeError(
                f"BambuStudio --info failed (exit={r_info.returncode}):\n{r_info.stderr[-1000:]}"
            )
        manifold_yes = (r_info.stdout + r_info.stderr).count("manifold = yes")
        if manifold_yes != len(placed):
            raise RuntimeError(
                f"BambuStudio --info reported {manifold_yes}/{len(placed)} manifold parts"
            )

        # 2. Multi-plate coordinate round-trip under a standard 256x256 machine preset
        m_json = tmp / "x1c_machine.json"
        p_json = tmp / "x1c_proc.json"
        m_json.write_text(
            json.dumps(_resolve_bambu_preset(res_bbl / "machine", "Bambu Lab X1 Carbon 0.4 nozzle.json")),
            encoding="utf-8",
        )
        p_json.write_text(
            json.dumps(_resolve_bambu_preset(res_bbl / "process", "0.20mm Standard @BBL X1C.json")),
            encoding="utf-8",
        )
        rt_3mf = tmp / "roundtrip.3mf"
        r_rt = subprocess.run(
            [
                str(bs_bin),
                "--datadir",
                str(datadir),
                "--arrange",
                "0",
                "--load-settings",
                f"{m_json};{p_json}",
                "--export-3mf",
                str(rt_3mf),
                str(path_3mf),
            ],
            capture_output=True,
            text=True,
        )
        if r_rt.returncode != 0 or not rt_3mf.exists():
            raise RuntimeError(
                f"BambuStudio multi-plate import check failed (exit={r_rt.returncode}):\n{r_rt.stderr[-1000:]}"
            )
        with zipfile.ZipFile(rt_3mf, "r") as zf:
            ms = ET.fromstring(zf.read("Metadata/model_settings.config"))
            plate_counts: dict[int, int] = {}
            for pl in ms.findall("plate"):
                pid = int(
                    next(
                        md.attrib["value"]
                        for md in pl.findall("metadata")
                        if md.attrib.get("key") == "plater_id"
                    )
                )
                plate_counts[pid] = len(pl.findall("model_instance"))

        expected_plate_counts = {
            pm["id"]: sum(1 for o in placed if o.plate_id == pm["id"]) for pm in plates_meta
        }
        if plate_counts != expected_plate_counts:
            raise RuntimeError(
                f"BambuStudio plate assignment mismatch: got {plate_counts}, expected {expected_plate_counts}"
            )

        return {"manifold_yes": manifold_yes, "plate_counts": plate_counts}


def _draw_mesh_xy_footprint(
    draw: ImageDraw.ImageDraw,
    o: PlacedObject,
    bx0: float,
    by0: float,
    bed_px: float,
    fill_rgb: tuple[int, int, int],
    outline_rgb: tuple[int, int, int],
) -> None:
    """Rasterize the actual 2D XY mesh silhouette of a placed part onto the bed canvas."""
    sc = bed_px / BED_W
    bb_min, bb_max = o.mesh.bounds
    center_xy = 0.5 * (bb_min[:2] + bb_max[:2])

    # Project upward-facing + horizontal-bottom triangles so hollow frames stay truly hollow!
    nz = o.mesh.face_normals[:, 2]
    mask = np.abs(nz) > 0.15
    tris_xy = o.mesh.triangles[mask, :, :2] - center_xy + np.array(o.center_xy)

    # Convert mm -> pixel coordinates (Y grows upward on bed, downward on image)
    px = bx0 + tris_xy[:, :, 0] * sc
    py = by0 + bed_px - tris_xy[:, :, 1] * sc

    for i in range(len(px)):
        pts = [(float(px[i, 0]), float(py[i, 0])), (float(px[i, 1]), float(py[i, 1])), (float(px[i, 2]), float(py[i, 2]))]
        draw.polygon(pts, fill=fill_rgb)

    # Crisp subtle bounding outline for exact clearance readability
    rx0 = bx0 + o.xmin * sc
    rx1 = bx0 + o.xmax * sc
    ry0 = by0 + bed_px - o.ymax * sc
    ry1 = by0 + bed_px - o.ymin * sc
    draw.rectangle([(rx0, ry0), (rx1, ry1)], outline=outline_rgb, width=1)


def _draw_pill_label(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    text: str,
    font: ImageFont.FreeTypeFont,
    bg=(255, 255, 255),
    fg=(24, 34, 46),
    border=(150, 162, 178),
    pad_x: int = 8,
    pad_y: int = 4,
) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x0 = cx - tw * 0.5 - pad_x
    y0 = cy - th * 0.5 - pad_y
    x1 = cx + tw * 0.5 + pad_x
    y1 = cy + th * 0.5 + pad_y
    draw.rounded_rectangle([(x0, y0), (x1, y1)], radius=6, fill=bg, outline=border, width=1)
    draw.text((cx - tw * 0.5 - bbox[0], cy - th * 0.5 - bbox[1]), text, font=font, fill=fg)


def _render_layout_preview(
    version_tag: str,
    plates_meta: list[dict],
    placed: list[PlacedObject],
    audit_plates: dict,
) -> None:
    W, H = 2280, 1180
    canvas = Image.new("RGB", (W, H), (244, 246, 249))
    draw = ImageDraw.Draw(canvas)

    font_path = "/System/Library/Fonts/Hiragino Sans GB.ttc"
    f_title = ImageFont.truetype(font_path, 34, index=2)
    f_sub = ImageFont.truetype(font_path, 18, index=0)
    f_badge = ImageFont.truetype(font_path, 16, index=2)
    f_card_t = ImageFont.truetype(font_path, 22, index=2)
    f_card_s = ImageFont.truetype(font_path, 15, index=0)
    f_axis = ImageFont.truetype(font_path, 13, index=0)
    f_tag = ImageFont.truetype(font_path, 14, index=2)
    f_tbl_h = ImageFont.truetype(font_path, 14, index=2)
    f_tbl = ImageFont.truetype(font_path, 14, index=0)

    # Top header banner
    draw.rectangle([(0, 0), (W, 114)], fill=(22, 31, 42))
    draw.text(
        (36, 18),
        f"Bambu Studio 纯净三盘摆盘预览（256 × 256 mm）— Sofle Butterfly {version_tag} 支架",
        font=f_title,
        fill=(248, 250, 252),
    )
    draw.text(
        (36, 68),
        "输出文件：bambu3mf/butterfly_stand_plated.3mf ｜ 仅含纯 3D 模型与平放摆盘坐标（Z_min = 0.000 mm），零内置打印/耗材/切片预设，打开后直接沿用你的个人配置",
        font=f_sub,
        fill=(186, 198, 212),
    )

    # Right header pill badge highlighting zero baked print settings
    badge_txt = "纯几何分盘 · 零内置打印参数"
    bb = draw.textbbox((0, 0), badge_txt, font=f_badge)
    bw = bb[2] - bb[0] + 28
    bh = bb[3] - bb[1] + 16
    bx_r = W - 36
    draw.rounded_rectangle(
        [(bx_r - bw, 22), (bx_r, 22 + bh)],
        radius=8,
        fill=(38, 120, 112),
        outline=(92, 194, 182),
        width=2,
    )
    draw.text((bx_r - bw + 14 - bb[0], 22 + 8 - bb[1]), badge_txt, font=f_badge, fill=(255, 255, 255))

    # Three equal side-by-side plate cards
    margin_x = 34
    card_gap = 26
    card_w = (W - 2 * margin_x - 2 * card_gap) // 3  # 720 px
    card_y = 136
    card_h = 988
    bed_px = 560.0  # 2.1875 px / mm

    for idx, pm in enumerate(plates_meta):
        pid = pm["id"]
        cx = margin_x + idx * (card_w + card_gap)
        cy = card_y

        draw.rounded_rectangle(
            [(cx, cy), (cx + card_w, cy + card_h)],
            radius=16,
            fill=(255, 255, 255),
            outline=(205, 213, 224),
            width=2,
        )

        # Card header strip
        accent_bar = (48, 102, 148) if pid == 1 else ((42, 126, 122) if pid == 2 else (112, 86, 152))
        draw.rounded_rectangle([(cx + 16, cy + 16), (cx + 24, cy + 72)], radius=4, fill=accent_bar)
        draw.text((cx + 36, cy + 16), pm["title_zh"], font=f_card_t, fill=(22, 31, 42))
        draw.text((cx + 36, cy + 48), pm["subtitle_zh"], font=f_card_s, fill=(92, 104, 120))

        # Bed square centered horizontally inside card
        bx0 = cx + (card_w - bed_px) * 0.5 + 10
        by0 = cy + 92
        sc = bed_px / BED_W

        # Bed background
        draw.rectangle([(bx0, by0), (bx0 + bed_px, by0 + bed_px)], fill=(236, 240, 245), outline=(120, 134, 150), width=2)

        # 32 mm gridlines & axis labels
        for g in range(32, 256, 32):
            gx = bx0 + g * sc
            gy = by0 + bed_px - g * sc
            draw.line([(gx, by0), (gx, by0 + bed_px)], fill=(219, 226, 234), width=1)
            draw.line([(bx0, gy), (bx0 + bed_px, gy)], fill=(219, 226, 234), width=1)

        for tick in (0, 64, 128, 192, 256):
            tx = bx0 + tick * sc
            ty = by0 + bed_px - tick * sc
            t_s = str(tick)
            tb = draw.textbbox((0, 0), t_s, font=f_axis)
            draw.text((tx - (tb[2] - tb[0]) * 0.5, by0 + bed_px + 5), t_s, font=f_axis, fill=(104, 116, 130))
            draw.text((bx0 - (tb[2] - tb[0]) - 8, ty - (tb[3] - tb[1]) * 0.5), t_s, font=f_axis, fill=(104, 116, 130))

        # Dashed 10 mm safe margin outline
        m_px = SAFE_MARGIN_MM * sc
        sx0, sy0 = bx0 + m_px, by0 + m_px
        sx1, sy1 = bx0 + bed_px - m_px, by0 + bed_px - m_px
        dash = 8
        for x in np.arange(sx0, sx1, dash * 2):
            draw.line([(x, sy0), (min(x + dash, sx1), sy0)], fill=(168, 178, 192), width=1)
            draw.line([(x, sy1), (min(x + dash, sx1), sy1)], fill=(168, 178, 192), width=1)
        for y in np.arange(sy0, sy1, dash * 2):
            draw.line([(sx0, y), (sx0, min(y + dash, sy1))], fill=(168, 178, 192), width=1)
            draw.line([(sx1, y), (sx1, min(y + dash, sy1))], fill=(168, 178, 192), width=1)

        # Draw actual 2D mesh footprints
        p_objs = [o for o in placed if o.plate_id == pid]
        for o in p_objs:
            fill_rgb, out_rgb = ROLE_COLORS[o.role]
            _draw_mesh_xy_footprint(draw, o, bx0, by0, bed_px, fill_rgb, out_rgb)

        # Crisp group callout pills inside the bed plot
        if pid in (1, 2):
            hand_ch = "右" if pid == 1 else "左"
            cradle = next(o for o in p_objs if o.role == "cradle")
            base = next(o for o in p_objs if o.role == "base")
            kick = next(o for o in p_objs if o.role == "kickstand")
            talls = [o for o in p_objs if o.role == "tilt_tall"]
            shorts = [o for o in p_objs if o.role == "tilt_short"]

            _draw_pill_label(
                draw,
                bx0 + cradle.center_xy[0] * sc,
                by0 + bed_px - cradle.center_xy[1] * sc,
                f"上托架（{hand_ch}）",
                f_tag,
                border=ROLE_COLORS["cradle"][1],
            )
            _draw_pill_label(
                draw,
                bx0 + base.center_xy[0] * sc,
                by0 + bed_px - base.center_xy[1] * sc,
                f"双轴底座（{hand_ch}）",
                f_tag,
                border=ROLE_COLORS["base"][1],
            )
            _draw_pill_label(
                draw,
                bx0 + kick.center_xy[0] * sc,
                by0 + bed_px - (kick.ymax + 8.5) * sc,
                "撑杆 ×1",
                f_tag,
                border=ROLE_COLORS["kickstand"][1],
            )
            tall_cx = 0.5 * (min(o.xmin for o in talls) + max(o.xmax for o in talls))
            tall_top = max(o.ymax for o in talls)
            _draw_pill_label(
                draw,
                bx0 + tall_cx * sc,
                by0 + bed_px - (tall_top + 8.5) * sc,
                "长脚 ×4",
                f_tag,
                border=ROLE_COLORS["tilt_tall"][1],
            )
            short_cx = 0.5 * (min(o.xmin for o in shorts) + max(o.xmax for o in shorts))
            short_top = max(o.ymax for o in shorts)
            _draw_pill_label(
                draw,
                bx0 + short_cx * sc,
                by0 + bed_px - (short_top + 8.5) * sc,
                "短脚 ×4",
                f_tag,
                border=ROLE_COLORS["tilt_short"][1],
            )
        else:
            # Plate 3: R/L center divider + 3 clean row labels
            mid_x = bx0 + 128.0 * sc
            for y in np.arange(by0 + 26, by0 + bed_px - 26, 12):
                draw.line([(mid_x, y), (mid_x, min(y + 6, by0 + bed_px - 26))], fill=(148, 158, 174), width=1)
            _draw_pill_label(draw, bx0 + 68.0 * sc, by0 + 26, "左侧：右手用（7 件）", f_tag, bg=(247, 249, 252))
            _draw_pill_label(draw, bx0 + 188.0 * sc, by0 + 26, "右侧：左手用（7 件）", f_tag, bg=(247, 249, 252))

            for role, lbl in (
                ("pin_hinge", "Row 1 · 主铰链插销 ×2"),
                ("pin_kick", "Row 2 · 撑杆插销 ×4"),
                ("pin_tilt", "Row 3 · 俯仰脚插销 ×8"),
            ):
                grp = [o for o in p_objs if o.role == role]
                top_y = max(o.ymax for o in grp)
                _draw_pill_label(
                    draw,
                    bx0 + 128.0 * sc,
                    by0 + bed_px - (top_y + 11.0) * sc,
                    lbl,
                    f_tag,
                    border=ROLE_COLORS[role][1],
                )

        # Compact structured manifest table under the bed
        ty = by0 + bed_px + 34
        tx = cx + 28
        ap = audit_plates[pid]
        fmt_mm = lambda v: f"{round(v, 2):.2f}" if abs(round(v, 2) - round(v, 1)) > 1e-4 else f"{round(v, 1):.1f}"
        meta_line = (
            f"盘名：{pm['plater_name']} ｜ 边距 ≥ {ap['min_edge_mm']:.1f} mm ｜ 零件间距 ≥ {ap['min_gap_mm']:.1f} mm ｜ 最高 {fmt_mm(ap['max_z_mm'])} mm"
        )
        draw.text((tx, ty), meta_line, font=f_tbl_h, fill=(52, 66, 82))
        ty += 28
        draw.line([(tx, ty), (cx + card_w - 28, ty)], fill=(220, 226, 234), width=1)
        ty += 10

        # Group by stl_name preserving display order
        groups: list[tuple[str, str, str, int, tuple[float, float, float]]] = []
        seen_stl: set[str] = set()
        for o in p_objs:
            if o.stl_name in seen_stl:
                continue
            seen_stl.add(o.stl_name)
            cnt = sum(1 for x in p_objs if x.stl_name == o.stl_name)
            groups.append((o.role, o.stl_name.replace(".stl", ""), o.group_label, cnt, o.size_xyz))

        for role, stem, g_lbl, cnt, sz in groups:
            col = ROLE_COLORS[role][0]
            draw.rounded_rectangle([(tx, ty + 3), (tx + 14, ty + 17)], radius=3, fill=col)
            draw.text((tx + 22, ty), f"{g_lbl} ×{cnt}", font=f_tbl_h, fill=(28, 38, 50))
            dim_txt = f"{sz[0]:.1f}×{sz[1]:.1f}×{fmt_mm(sz[2])} mm"
            db = draw.textbbox((0, 0), dim_txt, font=f_tbl)
            draw.text((cx + card_w - 28 - (db[2] - db[0]), ty), dim_txt, font=f_tbl, fill=(76, 88, 104))
            ty += 22
            draw.text((tx + 22, ty), stem, font=f_axis, fill=(116, 128, 144))
            ty += 22

        if pid == 3:
            # Helpful part-selection callout in Plate 3's open footer area (zero print settings)
            box_y0 = ty + 6
            box_y1 = cy + card_h - 18
            draw.rounded_rectangle(
                [(tx, box_y0), (cx + card_w - 28, box_y1)],
                radius=10,
                fill=(246, 248, 252),
                outline=(210, 218, 230),
                width=1,
            )
            ny = box_y0 + 10
            draw.text((tx + 14, ny), "第 3 盘按需选打指南（零件层面）", font=f_tbl_h, fill=(52, 66, 82))
            ny += 22
            draw.text((tx + 14, ny), "• 全金属螺丝装机：直接取消勾选/跳过第 3 盘", font=f_axis, fill=(74, 86, 102))
            ny += 19
            draw.text((tx + 14, ny), "• 混合模式：按 Row 1 / Row 2 / Row 3 框选删除对应插销", font=f_axis, fill=(74, 86, 102))
            ny += 19
            draw.text((tx + 14, ny), "• 单手试打：仅保留左侧 7 件（右手用）配合第 1 盘打印", font=f_axis, fill=(74, 86, 102))

    # Bottom footer strip
    fy = H - 40
    draw.text(
        (36, fy),
        "说明：① 颜色仅用于区分零件分组，3MF 内不含耗材 / AMS / 支撑 / 填充 / 层高等任何打印设置；② 所有零件平放贴床（Z_min = 0.000 mm），留足 ≥10 mm 边距与 ≥10 mm 小件间距；③ 请在 Bambu Studio 中自行套用你的机型、耗材与工艺预设。",
        font=f_tbl,
        fill=(84, 96, 112),
    )

    LAYOUT_PREVIEW.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(LAYOUT_PREVIEW, "PNG")
    print(f"Saved 3-plate layout preview -> {LAYOUT_PREVIEW}")


def main() -> None:
    version_tag, manifest = _detect_version_label()

    required_stls = [
        "butterfly_cradle_right.stl",
        "butterfly_cradle_left.stl",
        "butterfly_base_right.stl",
        "butterfly_base_left.stl",
        "butterfly_kickstand.stl",
        "butterfly_tilt_foot_tall.stl",
        "butterfly_tilt_foot_short.stl",
        "butterfly_pin_main_hinge.stl",
        "butterfly_pin_kickstand.stl",
        "butterfly_pin_tilt_foot.stl",
    ]
    meshes = {name: _load_mesh(STL_DIR / name) for name in required_stls}

    # Cross-check quantities against butterfly_manifest.json if available
    expected_qty = {
        "butterfly_cradle_right": 1,
        "butterfly_cradle_left": 1,
        "butterfly_base_right": 1,
        "butterfly_base_left": 1,
        "butterfly_kickstand": 2,
        "butterfly_tilt_foot_tall": 8,
        "butterfly_tilt_foot_short": 8,
        "butterfly_pin_main_hinge": 2,
        "butterfly_pin_kickstand": 4,
        "butterfly_pin_tilt_foot": 8,
    }
    if manifest is not None:
        for p in manifest.get("parts", []):
            pname = p.get("name")
            if pname in expected_qty and p.get("qty_pair") != expected_qty[pname]:
                raise RuntimeError(
                    f"Manifest qty mismatch for {pname}: manifest={p.get('qty_pair')} vs packer={expected_qty[pname]}"
                )

    plates_meta = [
        {
            "id": 1,
            "plater_name": "P1_RightHand_Main_11pcs",
            "title_zh": "第 1 盘：右手整套主体（11 件）",
            "subtitle_zh": "含右手托架+底座+撑杆+8 俯仰脚 · 推荐先单盘试打验证手感",
        },
        {
            "id": 2,
            "plater_name": "P2_LeftHand_Main_11pcs",
            "title_zh": "第 2 盘：左手整套主体（11 件）",
            "subtitle_zh": "含左手托架+底座+撑杆+8 俯仰脚 · 与第 1 盘配成完整一对",
        },
        {
            "id": 3,
            "plater_name": "P3_Optional_DPins_14pcs",
            "title_zh": "第 3 盘：可选 D 型打印插销（14 件）",
            "subtitle_zh": "按关节分行、左右分侧 · 全螺丝可跳过，混合模式可按行删减",
        },
    ]

    placed: list[PlacedObject] = []
    placed.extend(_plan_hand_plate(1, "R", "right", meshes))
    placed.extend(_plan_hand_plate(2, "L", "left", meshes))
    placed.extend(_plan_pins_plate(3, meshes))

    audit_plates = _audit_plate_placements(plates_meta, placed)
    _write_clean_3mf(OUT_3MF, version_tag, plates_meta, placed)
    verify = _verify_generated_3mf(OUT_3MF, expected_count=len(placed))
    bambu_cli_audit = _verify_with_bambu_studio_cli(OUT_3MF, plates_meta, placed)
    _render_layout_preview(version_tag, plates_meta, placed, audit_plates)

    sz_mb = OUT_3MF.stat().st_size / (1024 * 1024)
    print(f"\n[OK] Built & verified settings-free Bambu 3MF ({version_tag}): {OUT_3MF} ({sz_mb:.2f} MB)")
    print(
        f"     Archive audit: {verify['files_in_zip']} files | {verify['plates_verified']} plates | "
        f"{verify['objects_verified']} objects | max |Z_min| = {verify['max_abs_z_min_mm']:.6f} mm"
    )
    print(f"     model_settings.config keys (strictly geometry/layout): {verify['model_settings_keys']}")
    if bambu_cli_audit is not None:
        print(
            f"     Bambu Studio CLI check: exit=0 | manifold={bambu_cli_audit['manifold_yes']}/{len(placed)} | "
            f"plate_instances={bambu_cli_audit['plate_counts']}"
        )
    for pm in plates_meta:
        pid = pm["id"]
        ap = audit_plates[pid]
        print(
            f"  Plate {pid} ({pm['plater_name']}): {ap['count']} parts | "
            f"X=[{ap['x_span_mm'][0]:.1f},{ap['x_span_mm'][1]:.1f}] "
            f"Y=[{ap['y_span_mm'][0]:.1f},{ap['y_span_mm'][1]:.1f}] "
            f"H_max={ap['max_z_mm']:.2f}mm | min_edge={ap['min_edge_mm']:.1f}mm | min_gap={ap['min_gap_mm']:.1f}mm"
        )


if __name__ == "__main__":
    main()
