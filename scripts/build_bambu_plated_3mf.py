#!/usr/bin/env python3
"""Generate a complete, ready-to-slice 4-plate pre-colored Bambu Studio (.3mf) project
(`bambu3mf/zippo_case_bambu_plated.3mf`) for the Bambu Lab X2D (256 x 256 mm) using
the printer/filament settings template in `reference/bambu_x2d_project_settings.json`.

Plates:
  Plate 1 (PETG Multi-Color, 2-layer flush): zippo_body_front + zippo_lid_front (1:1 Keycaps Line Art)
  Plate 2 (PETG Multi-Color, 2-layer flush): zippo_body_back  + zippo_lid_back  (1:1 Gold PCB X-Ray)
  Plate 3 (PETG Accessories, 0 supports):    zippo_cable_drawer (icon) + zippo_latch_arm + 3x axis_pin
  Plate 4 (TPU 95A Liners, 0% overhang):     all 6 soft TPU cushioning liners on one bed

Filament slots (extruder 1..6):
  1 (#2B323C) PETG Matte — Charcoal-Slate Shell Base & Optional Printed Pins
  2 (#F2F5F8) PETG Matte — Matte White Keycap Lines / PCB Silkscreen / Drawer Cable Lines
  3 (#E06024) PETG Matte — Engineering Orange Latch Arm / Knob Accent / USB-C Tips
  4 (#D4A44C) PETG Matte — Silk Gold / Copper PCB Traces & Footprints
  5 (#2E5462) PETG Matte — Slate-Teal Bottom Cable Drawer Body
  6 (#238E8A) TPU 95A    — Soft Waffle Cushioning Liners
"""

from __future__ import annotations

import copy
import json
import math
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_SETTINGS = ROOT / "reference" / "bambu_x2d_project_settings.json"
STL_DIR = ROOT / "out" / "zippo" / "stl"
STL_MC_DIR = STL_DIR / "multicolor"
OUT_3MF = ROOT / "bambu3mf" / "zippo_case_bambu_plated.3mf"
LAYOUT_PREVIEW = ROOT / "renders" / "zippo" / "10_bambu_4plate_layout.png"

BED_W, BED_H = 256.0, 256.0
PLATE_PITCH_X = 307.2
PLATE_PITCH_Y = -307.2

FILAMENTS = [
    {"slot": 1, "hex": "#2B323C", "name": "炭黑哑光 PETG（外壳主体/打印轴销）", "src_idx": 3},
    {"slot": 2, "hex": "#F2F5F8", "name": "哑光白 PETG（正面键帽线/背面丝印/数据线）", "src_idx": 3},
    {"slot": 3, "hex": "#E06024", "name": "工程橙 PETG（磁吸翻扣/旋钮点缀/接口闪电）", "src_idx": 3},
    {"slot": 4, "hex": "#D4A44C", "name": "丝绸金 PETG（背面 PCB 铜箔走线与焊盘）", "src_idx": 3},
    {"slot": 5, "hex": "#2E5462", "name": "岩青 PETG（底部磁吸线材抽屉主体）", "src_idx": 3},
    {"slot": 6, "hex": "#238E8A", "name": "深青 TPU 95A（全套 6 件缓冲内衬）", "src_idx": 4},
]


def _load_mesh(path: Path) -> trimesh.Trimesh:
    m = trimesh.load_mesh(str(path))
    if isinstance(m, trimesh.Scene):
        m = trimesh.util.concatenate(list(m.geometry.values()))
    return m


def _rot_z_mesh(mesh: trimesh.Trimesh, deg: float) -> trimesh.Trimesh:
    if abs(deg) < 1e-6:
        return mesh.copy()
    m = mesh.copy()
    rad = math.radians(deg)
    R = trimesh.transformations.rotation_matrix(rad, [0.0, 0.0, 1.0])
    m.apply_transform(R)
    return m


def _build_project_settings() -> str:
    ps = json.loads(TEMPLATE_SETTINGS.read_text(encoding="utf-8"))

    src_map = [f["src_idx"] for f in FILAMENTS]
    for k, v in list(ps.items()):
        if isinstance(v, list) and len(v) == 6:
            ps[k] = [copy.deepcopy(v[i]) for i in src_map]

    hexes = [f["hex"] for f in FILAMENTS]
    ps["filament_colour"] = hexes
    ps["filament_multi_colour"] = hexes
    ps["default_filament_colour"] = hexes
    ps["layer_height"] = "0.2"
    ps["initial_layer_print_height"] = "0.2"
    ps["enable_prime_tower"] = "1"
    return json.dumps(ps, indent=4, ensure_ascii=False)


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


def _plate_origin(plate_idx_1based: int) -> tuple[float, float]:
    idx0 = plate_idx_1based - 1
    col = idx0 % 3
    row = idx0 // 3
    return col * PLATE_PITCH_X, row * PLATE_PITCH_Y


def _render_plate_preview(plates_spec: list[dict], placed_records: list[dict]) -> None:
    W, H = 1800, 1260
    canvas = Image.new("RGB", (W, H), (244, 246, 249))
    draw = ImageDraw.Draw(canvas)
    font_path = "/System/Library/Fonts/Hiragino Sans GB.ttc"
    f_title = ImageFont.truetype(font_path, 32, index=2)
    f_sub = ImageFont.truetype(font_path, 18, index=0)
    f_p = ImageFont.truetype(font_path, 20, index=2)
    f_lbl = ImageFont.truetype(font_path, 15, index=0)

    draw.rectangle([(0, 0), (W, 100)], fill=(23, 32, 42))
    draw.text((34, 18), "Bambu Lab X2D（256×256 mm）— Sofle Zippo 收纳壳 v3.4 四盘上色摆盘总览", font=f_title, fill=(248, 250, 252))
    draw.text((34, 62), "交付文件：bambu3mf/zippo_case_bambu_plated.3mf（含 6 色耗材槽位、每件支撑预设与 0.20mm 首 2 层多色平贴配置，双击直接进 Bambu Studio 切片）", font=f_sub, fill=(186, 198, 212))

    # Color legend strip
    ly = 114
    lx = 34
    for f in FILAMENTS:
        hx = f["hex"].lstrip("#")
        rgb = tuple(int(hx[i:i+2], 16) for i in (0, 2, 4))
        draw.rounded_rectangle([(lx, ly), (lx + 20, ly + 20)], radius=4, fill=rgb, outline=(120, 130, 145), width=1)
        txt = f"槽{f['slot']} {f['name'].split('（')[0]}"
        draw.text((lx + 26, ly + 1), txt, font=f_lbl, fill=(40, 50, 62))
        lx += int(draw.textlength(txt, font=f_lbl)) + 52

    bed_px = 450
    scale = bed_px / BED_W
    card_w, card_h = 840, 515
    slots_xy = [(36, 152), (924, 152), (36, 695), (924, 695)]

    hex_to_rgb = {f["slot"]: tuple(int(f["hex"].lstrip("#")[i:i+2], 16) for i in (0, 2, 4)) for f in FILAMENTS}

    for p_info, (cx, cy) in zip(plates_spec, slots_xy):
        pid = p_info["id"]
        draw.rounded_rectangle([(cx, cy), (cx + card_w, cy + card_h)], radius=14, fill=(255, 255, 255), outline=(206, 214, 224), width=2)
        draw.text((cx + 22, cy + 14), f"第 {pid} 盘：{p_info['title']}", font=f_p, fill=(23, 32, 42))
        draw.text((cx + 22, cy + 44), p_info["subtitle"], font=f_lbl, fill=(90, 102, 118))

        bx0, by0 = cx + 24, cy + 74
        bed_sq = 420
        sc = bed_sq / BED_W
        draw.rectangle([(bx0, by0), (bx0 + bed_sq, by0 + bed_sq)], fill=(234, 238, 243), outline=(130, 142, 158), width=2)
        for g in range(32, 256, 32):
            gx = bx0 + g * sc
            gy = by0 + bed_sq - g * sc
            draw.line([(gx, by0), (gx, by0 + bed_sq)], fill=(218, 224, 232), width=1)
            draw.line([(bx0, gy), (bx0 + bed_sq, gy)], fill=(218, 224, 232), width=1)

        recs = [r for r in placed_records if r["plate_id"] == pid]
        info_y = by0 + 8
        for r in recs:
            x0 = bx0 + r["xmin"] * sc
            x1 = bx0 + r["xmax"] * sc
            y0 = by0 + bed_sq - r["ymax"] * sc
            y1 = by0 + bed_sq - r["ymin"] * sc
            col = hex_to_rgb[r["main_extruder"]]
            draw.rounded_rectangle([(x0, y0), (x1, y1)], radius=5, fill=col, outline=(255, 255, 255), width=2)
            if r["accent_extruders"]:
                # Small color pips inside rect showing multi-color inlays
                px_c = x0 + 6
                for ex in r["accent_extruders"]:
                    draw.ellipse([(px_c, y0 + 6), (px_c + 10, y0 + 16)], fill=hex_to_rgb[ex], outline=(30, 30, 30), width=1)
                    px_c += 14
            # Legend on right side of bed
            ix = bx0 + bed_sq + 22
            draw.rounded_rectangle([(ix, info_y + 2), (ix + 14, info_y + 16)], radius=3, fill=col)
            lbl = f"{r['short_name']} ({r['size_xy'][0]:.0f}×{r['size_xy'][1]:.0f}×{r['height_z']:.0f}mm)"
            draw.text((ix + 20, info_y), lbl, font=f_lbl, fill=(32, 42, 54))
            info_y += 28
            if r["note"]:
                draw.text((ix + 20, info_y - 6), r["note"], font=f_lbl, fill=(108, 120, 134))
                info_y += 22

    LAYOUT_PREVIEW.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(LAYOUT_PREVIEW, "PNG")
    print(f"Saved 4-plate layout verification diagram -> {LAYOUT_PREVIEW}")


def main() -> None:
    plates_spec = [
        {
            "id": 1,
            "name": "P1_FrontShell_Keycaps_3Color",
            "title": "正面多色壳（1:1 装键帽简化线图）",
            "subtitle": "PETG 3 色（炭黑+哑白+橙）｜仅首 2 层换色｜树状支撑仅接触打印板 48°",
            "objects": [
                {
                    "name": "zippo_body_front",
                    "short": "主体前壳",
                    "pos": (90.0, 108.0),
                    "rot_z": 0.0,
                    "support": True,
                    "note": "含白色键帽线 + 橙色定位/箭头",
                    "parts": [
                        ("zippo_body_front_base", STL_DIR / "zippo_body_front.stl", 1),
                        ("zippo_body_front_keycap_lines", STL_MC_DIR / "zippo_body_front_inlay_keycap_lines.stl", 2),
                        ("zippo_body_front_accent_orange", STL_MC_DIR / "zippo_body_front_inlay_accent_orange.stl", 3),
                    ],
                },
                {
                    "name": "zippo_lid_front",
                    "short": "翻盖前壳",
                    "pos": (213.0, 108.0),
                    "rot_z": 0.0,
                    "support": True,
                    "note": "含 OLED 框 + 橙色 EC11 旋钮环",
                    "parts": [
                        ("zippo_lid_front_base", STL_DIR / "zippo_lid_front.stl", 1),
                        ("zippo_lid_front_keycap_lines", STL_MC_DIR / "zippo_lid_front_inlay_keycap_lines.stl", 2),
                        ("zippo_lid_front_accent_orange", STL_MC_DIR / "zippo_lid_front_inlay_accent_orange.stl", 3),
                    ],
                },
            ],
        },
        {
            "id": 2,
            "name": "P2_BackShell_PCB_XRay_3Color",
            "title": "背面多色壳（1:1 丝绸金 PCB 透视）",
            "subtitle": "PETG 3 色（炭黑+丝绸金+哑白）｜仅首 2 层换色｜树状支撑仅接触打印板 48°",
            "objects": [
                {
                    "name": "zippo_body_back",
                    "short": "主体后壳",
                    "pos": (90.0, 108.0),
                    "rot_z": 0.0,
                    "support": True,
                    "note": "含金色 29 轴座总线 + 白色丝印",
                    "parts": [
                        ("zippo_body_back_base", STL_DIR / "zippo_body_back.stl", 1),
                        ("zippo_body_back_pcb_copper", STL_MC_DIR / "zippo_body_back_inlay_pcb_copper.stl", 4),
                        ("zippo_body_back_pcb_silk", STL_MC_DIR / "zippo_body_back_inlay_pcb_silk.stl", 2),
                    ],
                },
                {
                    "name": "zippo_lid_back",
                    "short": "翻盖后壳",
                    "pos": (213.0, 108.0),
                    "rot_z": 0.0,
                    "support": True,
                    "note": "含 24-pin 主控/EC11/TRRS 焊盘",
                    "parts": [
                        ("zippo_lid_back_base", STL_DIR / "zippo_lid_back.stl", 1),
                        ("zippo_lid_back_pcb_copper", STL_MC_DIR / "zippo_lid_back_inlay_pcb_copper.stl", 4),
                        ("zippo_lid_back_pcb_silk", STL_MC_DIR / "zippo_lid_back_inlay_pcb_silk.stl", 2),
                    ],
                },
            ],
        },
        {
            "id": 3,
            "name": "P3_Drawer_Latch_Pins_PETG",
            "title": "底部磁吸抽屉 + 橙色翻扣 + 打印轴销",
            "subtitle": "PETG 免支撑｜轴销 ×3 为塞打螺丝可选替代，若用金属塞打可隐藏删除",
            "objects": [
                {
                    "name": "zippo_cable_drawer",
                    "short": "底磁吸抽屉",
                    "pos": (92.0, 128.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "岩青主体 + 白/橙双头数据线图标",
                    "parts": [
                        ("zippo_cable_drawer_base", STL_DIR / "zippo_cable_drawer.stl", 5),
                        ("zippo_cable_drawer_cable_lines", STL_MC_DIR / "zippo_cable_drawer_inlay_cable_lines.stl", 2),
                        ("zippo_cable_drawer_accent_orange", STL_MC_DIR / "zippo_cable_drawer_inlay_accent_orange.stl", 3),
                    ],
                },
                {
                    "name": "zippo_latch_arm",
                    "short": "橙色磁吸翻扣",
                    "pos": (158.0, 152.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "0.00% 悬垂免支撑",
                    "parts": [("zippo_latch_arm", STL_DIR / "zippo_latch_arm.stl", 3)],
                },
                {
                    "name": "zippo_axis_pin_1",
                    "short": "打印轴销 #1",
                    "pos": (158.0, 128.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "平 D 面免支撑（塞打平替）",
                    "parts": [("zippo_axis_pin_1", STL_DIR / "zippo_axis_pin_printable.stl", 1)],
                },
                {
                    "name": "zippo_axis_pin_2",
                    "short": "打印轴销 #2",
                    "pos": (158.0, 112.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "",
                    "parts": [("zippo_axis_pin_2", STL_DIR / "zippo_axis_pin_printable.stl", 1)],
                },
                {
                    "name": "zippo_axis_pin_3",
                    "short": "打印轴销 #3",
                    "pos": (158.0, 96.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "",
                    "parts": [("zippo_axis_pin_3", STL_DIR / "zippo_axis_pin_printable.stl", 1)],
                },
            ],
        },
        {
            "id": 4,
            "name": "P4_TPU95A_Liners_All6",
            "title": "全套 TPU 95A 缓冲内衬（6 件一盘出齐）",
            "subtitle": "TPU 95A 单色｜全部 0.00% 悬垂免支撑｜亦可用 8mm EVA 泡棉替代",
            "objects": [
                {
                    "name": "zippo_liner_body_front",
                    "short": "主体前内衬",
                    "pos": (64.0, 186.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "8mm 华夫格",
                    "parts": [("zippo_liner_body_front", STL_DIR / "zippo_liner_body_front.stl", 6)],
                },
                {
                    "name": "zippo_liner_body_back",
                    "short": "主体后内衬",
                    "pos": (176.0, 186.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "8mm 华夫格",
                    "parts": [("zippo_liner_body_back", STL_DIR / "zippo_liner_body_back.stl", 6)],
                },
                {
                    "name": "zippo_liner_lid_front",
                    "short": "翻盖前内衬",
                    "pos": (79.0, 96.0),
                    "rot_z": 90.0,
                    "support": False,
                    "note": "带 Φ28mm 旋钮避让孔",
                    "parts": [("zippo_liner_lid_front", STL_DIR / "zippo_liner_lid_front.stl", 6)],
                },
                {
                    "name": "zippo_liner_lid_back",
                    "short": "翻盖后内衬",
                    "pos": (79.0, 50.0),
                    "rot_z": 90.0,
                    "support": False,
                    "note": "带 Φ28mm 旋钮避让孔",
                    "parts": [("zippo_liner_lid_back", STL_DIR / "zippo_liner_lid_back.stl", 6)],
                },
                {
                    "name": "zippo_top_pad",
                    "short": "顶盖缓冲垫",
                    "pos": (188.0, 82.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "3.6mm 顶垫",
                    "parts": [("zippo_top_pad", STL_DIR / "zippo_top_pad.stl", 6)],
                },
                {
                    "name": "zippo_arch_rail",
                    "short": "拱腰导轨条",
                    "pos": (188.0, 32.0),
                    "rot_z": 0.0,
                    "support": False,
                    "note": "弧形内侧防晃导轨",
                    "parts": [("zippo_arch_rail", STL_DIR / "zippo_arch_rail.stl", 6)],
                },
            ],
        },
    ]

    # Build internal 3D/Objects/object_*.model files, 3D/3dmodel.model, and Metadata/model_settings.config
    obj_files: dict[str, str] = {}
    rels_entries: list[str] = []
    root_objects_xml: list[str] = []
    build_items_xml: list[str] = []
    ms_objects_xml: list[str] = []
    ms_plates_xml: list[str] = []
    ms_assemble_xml: list[str] = []

    placed_records: list[dict] = []
    next_id = 1
    identify_id = 100

    for p_spec in plates_spec:
        pid = p_spec["id"]
        pox, poy = _plate_origin(pid)
        plate_instances_xml: list[str] = []
        plate_boxes: list[tuple[str, float, float, float, float]] = []

        for o_spec in p_spec["objects"]:
            rot_z = float(o_spec["rot_z"])
            loaded_parts: list[tuple[str, trimesh.Trimesh, int]] = []
            for pname, ppath, ext_id in o_spec["parts"]:
                m = _rot_z_mesh(_load_mesh(ppath), rot_z)
                loaded_parts.append((pname, m, ext_id))

            # Combined bounding box of the whole multi-color assembly -> center at (0,0,0)!
            all_verts = np.vstack([m.vertices for _, m, _ in loaded_parts])
            bb_min = all_verts.min(axis=0)
            bb_max = all_verts.max(axis=0)
            center = 0.5 * (bb_min + bb_max)
            size = bb_max - bb_min
            half_z = float(size[2]) * 0.5

            lx, ly = o_spec["pos"]
            xmin, xmax = lx - size[0] * 0.5, lx + size[0] * 0.5
            ymin, ymax = ly - size[1] * 0.5, ly + size[1] * 0.5
            if xmin < 2.0 or xmax > BED_W - 2.0 or ymin < 2.0 or ymax > BED_H - 2.0:
                raise RuntimeError(
                    f"Plate {pid} object {o_spec['name']} exceeds 256x256 bed: "
                    f"X=[{xmin:.1f},{xmax:.1f}] Y=[{ymin:.1f},{ymax:.1f}]"
                )
            for oname, ox0, ox1, oy0, oy1 in plate_boxes:
                if not (xmax + 4.0 < ox0 or ox1 + 4.0 < xmin or ymax + 4.0 < oy0 or oy1 + 4.0 < ymin):
                    raise RuntimeError(f"Plate {pid} collision/tight gap between {o_spec['name']} and {oname}!")
            plate_boxes.append((o_spec["name"], xmin, xmax, ymin, ymax))

            asm_id = next_id
            next_id += 1
            sub_file_rel = f"/3D/Objects/object_{asm_id}.model"
            sub_file_zip = f"3D/Objects/object_{asm_id}.model"

            sub_objs_xml: list[str] = []
            comp_refs_xml: list[str] = []
            ms_parts_xml: list[str] = []
            total_faces = 0

            for v_idx, (pname, m, ext_id) in enumerate(loaded_parts):
                sub_id = next_id
                next_id += 1
                verts_c = m.vertices - center
                faces = np.asarray(m.faces, dtype=np.int64)
                total_faces += len(faces)
                suuid = str(uuid.uuid4())
                sub_objs_xml.append(_mesh_xml_object(sub_id, verts_c, faces, suuid))
                comp_refs_xml.append(
                    f'    <component p:path="{sub_file_rel}" objectid="{sub_id}" '
                    f'p:UUID="{uuid.uuid4()}" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
                )
                ms_parts_xml.append(
                    f'    <part id="{sub_id}" subtype="normal_part" uuid="{uuid.uuid4()}">\n'
                    f'      <metadata key="name" value="{pname}"/>\n'
                    f'      <metadata key="extruder" value="{ext_id}"/>\n'
                    f'      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
                    f'      <metadata key="source_file" value="{pname}.stl"/>\n'
                    f'      <metadata key="source_object_id" value="0"/>\n'
                    f'      <metadata key="source_volume_id" value="{v_idx}"/>\n'
                    f'      <metadata key="source_offset_x" value="{center[0]:.6f}"/>\n'
                    f'      <metadata key="source_offset_y" value="{center[1]:.6f}"/>\n'
                    f'      <metadata key="source_offset_z" value="{center[2]:.6f}"/>\n'
                    f'      <mesh_stat face_count="{len(faces)}" edges_fixed="0" degenerate_facets="0" '
                    f'facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n'
                    f'    </part>'
                )

            obj_files[sub_file_zip] = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<model unit="millimeter" xml:lang="en-US" '
                'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
                'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021" '
                'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
                'requiredextensions="p">\n'
                ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
                ' <resources>\n'
                + "\n".join(sub_objs_xml)
                + '\n </resources>\n <build/>\n</model>\n'
            )
            rels_entries.append(
                f' <Relationship Target="{sub_file_rel}" Id="rel-{asm_id}" '
                f'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            )

            root_objects_xml.append(
                f'  <object id="{asm_id}" p:UUID="{uuid.uuid4()}" type="model">\n'
                '   <components>\n'
                + "\n".join(comp_refs_xml)
                + '\n   </components>\n'
                '  </object>'
            )

            wx, wy, wz = pox + lx, poy + ly, half_z
            build_items_xml.append(
                f'  <item objectid="{asm_id}" p:UUID="{uuid.uuid4()}" '
                f'transform="1 0 0 0 1 0 0 0 1 {wx:.5f} {wy:.5f} {wz:.5f}" printable="1"/>'
            )

            main_ext = loaded_parts[0][2]
            sup_meta = (
                '    <metadata key="enable_support" value="1"/>\n'
                '    <metadata key="support_type" value="tree(auto)"/>\n'
                '    <metadata key="support_on_build_plate_only" value="1"/>\n'
                '    <metadata key="support_threshold_angle" value="48"/>\n'
                if o_spec["support"]
                else '    <metadata key="enable_support" value="0"/>\n'
            )
            ms_objects_xml.append(
                f'  <object id="{asm_id}">\n'
                f'    <metadata key="name" value="{o_spec["name"]}"/>\n'
                f'    <metadata key="extruder" value="{main_ext}"/>\n'
                f'{sup_meta}'
                f'    <metadata face_count="{total_faces}"/>\n'
                + "\n".join(ms_parts_xml)
                + '\n  </object>'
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

            placed_records.append({
                "plate_id": pid,
                "name": o_spec["name"],
                "short_name": o_spec["short"],
                "xmin": xmin, "xmax": xmax, "ymin": ymin, "ymax": ymax,
                "size_xy": (float(size[0]), float(size[1])),
                "height_z": float(size[2]),
                "main_extruder": main_ext,
                "accent_extruders": [p[2] for p in loaded_parts[1:]],
                "note": o_spec["note"],
            })

        ms_plates_xml.append(
            '  <plate>\n'
            f'    <metadata key="plater_id" value="{pid}"/>\n'
            f'    <metadata key="plater_name" value="{p_spec["name"]}"/>\n'
            '    <metadata key="locked" value="false"/>\n'
            '    <metadata key="filament_map_mode" value="Auto For Flush"/>\n'
            '    <metadata key="filament_maps" value="1 1 1 1 1 2"/>\n'
            '    <metadata key="filament_volume_maps" value="0 0 0 0 0 0"/>\n'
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
        ' <metadata name="Application">BambuStudio-02.09.02.65</metadata>\n'
        ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
        ' <metadata name="Title">Sofle Zippo Carrying Case (4-Plate Multi-Color)</metadata>\n'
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

    project_settings_str = _build_project_settings()

    OUT_3MF.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUT_3MF, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("3D/3dmodel.model", root_model_xml)
        zf.writestr("3D/_rels/3dmodel.model.rels", model_rels_xml)
        for path_zip, xml_str in obj_files.items():
            zf.writestr(path_zip, xml_str)
        zf.writestr("Metadata/model_settings.config", model_settings_xml)
        zf.writestr("Metadata/project_settings.config", project_settings_str)

    # Validate XML well-formedness & report summary
    with zipfile.ZipFile(OUT_3MF) as zf:
        for nm in zf.namelist():
            if nm.endswith((".xml", ".model", ".rels", "model_settings.config")):
                ET.fromstring(zf.read(nm))
        json.loads(zf.read("Metadata/project_settings.config"))

    sz_mb = OUT_3MF.stat().st_size / (1024 * 1024)
    print(f"\n[OK] Built & XML-validated Bambu Studio 4-plate pre-colored project: {OUT_3MF} ({sz_mb:.2f} MB)")
    for p in plates_spec:
        recs = [r for r in placed_records if r["plate_id"] == p["id"]]
        print(f"  Plate {p['id']} ({p['name']}): {len(recs)} objects")
        for r in recs:
            print(
                f"    - {r['name']:24s} | bed X=[{r['xmin']:5.1f},{r['xmax']:5.1f}] "
                f"Y=[{r['ymin']:5.1f},{r['ymax']:5.1f}] H={r['height_z']:5.1f}mm | slots={[r['main_extruder']] + r['accent_extruders']}"
            )

    _render_plate_preview(plates_spec, placed_records)


if __name__ == "__main__":
    main()
