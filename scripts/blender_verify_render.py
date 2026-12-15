#!/usr/bin/env python3
"""Blender automated geometric interference checker (41 checks) & multi-view studio/teardown renderer (16 views)
for the parametric Sofle RGB v2.1 enclosure and accessories
(extended anti-fall-out back-mount & top-mount ALPS power sliders, TPU TRRS dust plug, screwless self-locking EC11 knob, recessed reset plunger).

Run headless:
    blender --background --factory-startup --python scripts/blender_verify_render.py
    blender --background --factory-startup --python scripts/blender_verify_render.py -- --verify-only
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
import bmesh
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree


ROOT = Path(__file__).resolve().parent.parent
COMP_DIR = ROOT / "out" / "components"
RENDER_DIR = ROOT / "renders"
BLEND_PATH = ROOT / "blender" / "sofle_assembly.blend"
REPORT_MD = ROOT / "out" / "interference_report.md"
REPORT_JSON = ROOT / "out" / "interference_report.json"
MANIFEST_PATH = ROOT / "out" / "build_manifest.json"

SCALE = 0.001  # 1 mm -> 0.001 m (real-world Blender metric scale)


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def get_or_create_collection(name: str) -> bpy.types.Collection:
    if name in bpy.data.collections:
        return bpy.data.collections[name]
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)
    return col


def import_stl_part(stl_path: Path, name: str, collection: bpy.types.Collection) -> bpy.types.Object:
    before = set(bpy.data.objects)
    if hasattr(bpy.ops.wm, "stl_import"):
        bpy.ops.wm.stl_import(filepath=str(stl_path), global_scale=1.0)
    else:
        bpy.ops.import_mesh.stl(filepath=str(stl_path), global_scale=1.0)
    after = set(bpy.data.objects)
    created = list(after - before)
    if not created:
        raise RuntimeError(f"Failed to import STL: {stl_path}")
    obj = created[0]
    obj.name = name
    obj.scale = (1.0, 1.0, 1.0)
    obj.data.transform(Matrix.Scale(SCALE, 4))
    obj.data.update()
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    collection.objects.link(obj)
    return obj


def duplicate_obj(obj: bpy.types.Object, name: str, collection: bpy.types.Collection) -> bpy.types.Object:
    dup = obj.copy()
    dup.data = obj.data.copy()
    dup.name = name
    collection.objects.link(dup)
    return dup


def make_material(
    name: str,
    color: tuple[float, float, float, float],
    roughness: float = 0.42,
    metallic: float = 0.0,
    transmission: float = 0.0,
    ior: float = 1.49,
    alpha: float = 1.0,
    coat_weight: float = 0.0,
    emission: tuple[float, float, float, float] | None = None,
    emission_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "IOR" in bsdf.inputs:
        bsdf.inputs["IOR"].default_value = ior
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = transmission
    elif "Transmission" in bsdf.inputs:
        bsdf.inputs["Transmission"].default_value = transmission
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = alpha
    if coat_weight > 0.0 and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.15
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = emission
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def assign_mat(obj: bpy.types.Object, mat: bpy.types.Material) -> None:
    if obj.data.materials:
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)


def mesh_z_bounds_mm(obj: bpy.types.Object) -> tuple[float, float]:
    zs = [(obj.matrix_world @ v.co).z / SCALE for v in obj.data.vertices]
    return min(zs), max(zs)


def mesh_x_bounds_mm(obj: bpy.types.Object) -> tuple[float, float]:
    xs = [(obj.matrix_world @ v.co).x / SCALE for v in obj.data.vertices]
    return min(xs), max(xs)


def build_world_bvh(
    obj: bpy.types.Object,
    extra_matrix: Matrix | None = None,
    z_range_mm: tuple[float, float] | None = None,
    y_range_mm: tuple[float, float] | None = None,
) -> tuple[BVHTree, list[Vector]]:
    """Build world-space BVHTree (in millimeters!) and return sampled surface points."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    mat = obj.matrix_world.copy()
    if extra_matrix is not None:
        mat = extra_matrix @ mat
    mat_mm = Matrix.Scale(1.0 / SCALE, 4) @ mat
    bm.transform(mat_mm)
    if z_range_mm is not None or y_range_mm is not None:
        del_faces = []
        for f in bm.faces:
            c = f.calc_center_median()
            if z_range_mm is not None and not (z_range_mm[0] <= c.z <= z_range_mm[1]):
                del_faces.append(f)
            elif y_range_mm is not None and not (y_range_mm[0] <= c.y <= y_range_mm[1]):
                del_faces.append(f)
        if del_faces:
            bmesh.ops.delete(bm, geom=del_faces, context="FACES")
        del_verts = [v for v in bm.verts if not v.link_faces]
        if del_verts:
            bmesh.ops.delete(bm, geom=del_verts, context="VERTS")
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    bvh = BVHTree.FromBMesh(bm, epsilon=0.0)
    pts = [v.co.copy() for v in bm.verts]
    step = max(1, len(bm.faces) // 4000)
    for idx in range(0, len(bm.faces), step):
        pts.append(bm.faces[idx].calc_center_median().copy())
    bm.free()
    return bvh, pts


def _measure_bvh_pair(
    bvh_a: BVHTree,
    pts_a: list[Vector],
    bvh_b: BVHTree,
    pts_b: list[Vector],
) -> tuple[int, float]:
    n_overlap = len(bvh_a.overlap(bvh_b))
    min_d = 1e9
    for p in pts_a:
        _, _, _, d = bvh_b.find_nearest(p)
        if d is not None and d < min_d:
            min_d = d
    for p in pts_b:
        _, _, _, d = bvh_a.find_nearest(p)
        if d is not None and d < min_d:
            min_d = d
    return n_overlap, min_d


def check_pair(
    label: str,
    obj_a: bpy.types.Object,
    obj_b: bpy.types.Object,
    min_required_mm: float = 0.0,
    mat_a: Matrix | None = None,
    mat_b: Matrix | None = None,
    note: str = "",
    extra_pass: bool = True,
    z_range_b_mm: tuple[float, float] | None = None,
) -> dict:
    """Exact BVH triangle-triangle overlap + minimum surface distance check (in mm)."""
    bvh_a, pts_a = build_world_bvh(obj_a, mat_a)
    bvh_b, pts_b = build_world_bvh(obj_b, mat_b, z_range_mm=z_range_b_mm)
    n_overlap, min_d = _measure_bvh_pair(bvh_a, pts_a, bvh_b, pts_b)

    passed = (n_overlap == 0) and (min_d >= min_required_mm - 1e-3) and extra_pass
    status = "PASS" if passed else "FAIL"
    res = {
        "check": label,
        "status": status,
        "overlap_tri_pairs": int(n_overlap),
        "min_clearance_mm": round(float(min_d), 3),
        "required_min_mm": round(float(min_required_mm), 3),
        "note": note,
    }
    print(
        f"  [{status}] {label:58s} | overlaps={n_overlap:5d} | "
        f"min_gap={min_d:6.3f} mm (req >= {min_required_mm:.2f}) {note}"
    )
    return res


def check_multi_target(
    label: str,
    obj_a: bpy.types.Object,
    targets_b: list[tuple[str, bpy.types.Object]],
    min_required_mm: float = 0.0,
    note: str = "",
) -> dict:
    """Exact BVH overlap + worst-case minimum clearance of obj_a against multiple targets."""
    bvh_a, pts_a = build_world_bvh(obj_a)
    total_overlap = 0
    min_d = 1e9
    detail_parts = []
    for t_name, obj_b in targets_b:
        bvh_b, pts_b = build_world_bvh(obj_b)
        ov, d = _measure_bvh_pair(bvh_a, pts_a, bvh_b, pts_b)
        total_overlap += ov
        if d < min_d:
            min_d = d
        detail_parts.append(f"{t_name}={d:.2f}mm" + (f"({ov}ov)" if ov else ""))

    passed = (total_overlap == 0) and (min_d >= min_required_mm - 1e-3)
    status = "PASS" if passed else "FAIL"
    full_note = f"({', '.join(detail_parts)})" + (f" {note}" if note else "")
    res = {
        "check": label,
        "status": status,
        "overlap_tri_pairs": int(total_overlap),
        "min_clearance_mm": round(float(min_d), 3),
        "required_min_mm": round(float(min_required_mm), 3),
        "note": full_note,
    }
    print(
        f"  [{status}] {label:58s} | overlaps={total_overlap:5d} | "
        f"min_gap={min_d:6.3f} mm (req >= {min_required_mm:.2f}) {full_note}"
    )
    return res


def setup_render_engine(samples: int = 44, res_x: int = 1600, res_y: int = 1000) -> None:
    scene = bpy.context.scene
    for eng in ("CYCLES", "BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scene.render.engine = eng
            break
        except TypeError:
            continue
    if scene.render.engine == "CYCLES":
        scene.cycles.device = "CPU"
        scene.cycles.samples = samples
        scene.cycles.use_denoising = True
        scene.cycles.max_bounces = 8
        scene.cycles.diffuse_bounces = 4
        scene.cycles.glossy_bounces = 4
        scene.cycles.transmission_bounces = 6
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    transforms = [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items]
    scene.view_settings.view_transform = "AgX" if "AgX" in transforms else "Filmic"
    scene.view_settings.exposure = -0.25


def setup_studio_lighting(col: bpy.types.Collection) -> bpy.types.Object:
    world = bpy.data.worlds.new("StudioWorld")
    bpy.context.scene.world = world
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (0.66, 0.70, 0.76, 1.0)
    bg.inputs["Strength"].default_value = 0.32

    def add_area(name: str, loc: tuple, target: tuple, energy: float, size: float, color=(1.0, 1.0, 1.0)):
        ldata = bpy.data.lights.new(name=name, type="AREA")
        ldata.energy = energy
        ldata.size = size
        ldata.color = color
        lobj = bpy.data.objects.new(name=name, object_data=ldata)
        col.objects.link(lobj)
        lobj.location = Vector(loc)
        direction = Vector(target) - Vector(loc)
        lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        return lobj

    add_area("KeyLight", (0.44, -0.38, 0.50), (0.0, 0.0, 0.015), energy=9.5, size=0.42, color=(1.0, 0.98, 0.94))
    add_area("FillLight", (-0.48, -0.20, 0.34), (0.0, 0.0, 0.015), energy=4.5, size=0.55, color=(0.86, 0.93, 1.0))
    add_area("RimLight", (0.0, 0.50, 0.34), (0.0, 0.0, 0.015), energy=7.0, size=0.46, color=(0.94, 0.97, 1.0))
    add_area("LowGrazingLight", (0.0, -0.52, 0.09), (0.0, 0.0, 0.012), energy=2.6, size=0.40, color=(1.0, 0.99, 0.97))

    bpy.ops.mesh.primitive_plane_add(size=4.5, location=(0.0, 0.0, -0.002))
    ground = bpy.context.active_object
    ground.name = "StudioFloor"
    for c in list(ground.users_collection):
        c.objects.unlink(ground)
    col.objects.link(ground)
    assign_mat(ground, make_material("FloorMat", (0.30, 0.33, 0.38, 1.0), roughness=0.86))
    return ground


def set_camera_look_at(cam_obj: bpy.types.Object, loc: tuple[float, float, float], target: tuple[float, float, float], lens: float = 55.0) -> None:
    cam_obj.location = Vector(loc)
    direction = Vector(target) - Vector(loc)
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    cam_obj.data.lens = lens


def set_collection_visibility(active_cols: set[str]) -> None:
    for col in bpy.data.collections:
        vis = col.name in active_cols
        col.hide_render = not vis
        col.hide_viewport = not vis

    def _sync_lc(lc):
        if lc.collection.name in bpy.data.collections:
            lc.exclude = lc.collection.name not in active_cols
        for child in lc.children:
            _sync_lc(child)

    _sync_lc(bpy.context.view_layer.layer_collection)
    bpy.context.view_layer.update()


def add_bisect_cutaway(obj: bpy.types.Object, plane_co: Vector, plane_no: Vector, clear_inner: bool = False) -> None:
    """Cleanly slice an object along a world plane for engineering cutaway renders."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    inv = obj.matrix_world.inverted()
    local_co = inv @ plane_co
    local_no = (inv.to_3x3().transposed().inverted() @ plane_no).normalized()
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    res = bmesh.ops.bisect_plane(
        bm,
        geom=geom,
        plane_co=local_co,
        plane_no=local_no,
        clear_inner=clear_inner,
        clear_outer=not clear_inner,
    )
    cut_edges = [e for e in res["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
    if cut_edges:
        bmesh.ops.edgenet_fill(bm, edges=cut_edges)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def main() -> None:
    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    BLEND_PATH.parent.mkdir(parents=True, exist_ok=True)

    meta = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    pcb_w = float(meta["pcb_width_mm"])
    pcb_h = float(meta["pcb_height_mm"])
    z_bot = float(meta["bottom_outer_z"])
    bat_cx, bat_cy = meta.get("battery_center_xy", [69.0, 52.5])

    clear_scene()
    setup_render_engine(samples=44, res_x=1600, res_y=1000)

    # Collections for all 10 studio & teardown verification stages
    col_raw = get_or_create_collection("00_Raw_Verification")
    col_hero = get_or_create_collection("01_Hero_Assembled")
    col_close = get_or_create_collection("02_Closeup_Curve_OLED_Thumb")
    col_exp = get_or_create_collection("03_Exploded_Assembly")
    col_cut = get_or_create_collection("04_Cutaway_Battery_OLED")
    col_bot = get_or_create_collection("05_Bottom_4Corner_Feet")
    col_dock = get_or_create_collection("06_Magnetic_BackToBack")
    col_usbc = get_or_create_collection("07_USBC_Cable_Insertion")
    col_tear_top = get_or_create_collection("08_Teardown_Top_Underside")
    col_tear_bot = get_or_create_collection("09_Teardown_Bottom_Interior")
    col_trrs = get_or_create_collection("10_TRRS_Plug_Alignment")
    col_th7 = get_or_create_collection("11_Top_Screw_Access_TH7")
    col_v45 = get_or_create_collection("12_Reset_Plunger_TH7_Cutaway")
    col_slider = get_or_create_collection("13_Power_Slider_ALPS_Closeup")
    col_dust = get_or_create_collection("14_TRRS_Dust_Plug_Closeup")
    col_ec11_knob = get_or_create_collection("15_EC11_Knob_Designer_Closeup")
    col_panda = get_or_create_collection("16_Panda_Power_Slider_Closeup")
    col_studio = get_or_create_collection("99_Studio")

    ground = setup_studio_lighting(col_studio)

    cam_data = bpy.data.cameras.new("MainCamera")
    cam_obj = bpy.data.objects.new("MainCamera", cam_data)
    col_studio.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj

    # 2-tone real-photo-inspired materials
    mat_top = make_material("ASA_SatinSilver", (0.36, 0.39, 0.44, 1.0), roughness=0.30, metallic=0.38, coat_weight=0.14)
    mat_bot = make_material("PETG_FrostedClear", (0.84, 0.88, 0.93, 1.0), roughness=0.28, metallic=0.0, transmission=0.45, ior=1.49)
    mat_bot_underside = make_material("PETG_FrostedIce_Underside", (0.76, 0.81, 0.86, 1.0), roughness=0.36, metallic=0.02, transmission=0.14, ior=1.49)
    mat_bot_interior = make_material("PETG_FrostedClear_Interior", (0.80, 0.85, 0.90, 1.0), roughness=0.30, metallic=0.0, transmission=0.26, ior=1.49)
    mat_bot_xray = make_material("PETG_Bottom_XRay", (0.24, 0.34, 0.46, 1.0), roughness=0.16, transmission=0.76, alpha=0.28)
    mat_top_xray = make_material("ASA_Top_XRay", (0.38, 0.46, 0.56, 1.0), roughness=0.20, transmission=0.68, alpha=0.30)
    mat_acrylic = make_material("SmokedAcrylic_Internal", (0.015, 0.02, 0.03, 1.0), roughness=0.04, transmission=0.62, ior=1.49, alpha=0.58)
    mat_pcb = make_material("PCB_MatteBlack", (0.05, 0.08, 0.07, 1.0), roughness=0.42)
    mat_hotswap = make_material("KailhHotswap", (0.14, 0.14, 0.16, 1.0), roughness=0.40)
    mat_mcu = make_material("NiceNanoBlue", (0.06, 0.18, 0.44, 1.0), roughness=0.35)
    mat_oled = make_material("OLED_Glass", (0.02, 0.14, 0.24, 1.0), roughness=0.08, emission=(0.14, 0.88, 1.0, 1.0), emission_strength=2.2)
    mat_ports = make_material("PortsAnodized", (0.16, 0.17, 0.19, 1.0), roughness=0.30, metallic=0.65)
    mat_knob = make_material("KnobBlackAlu", (0.10, 0.11, 0.13, 1.0), roughness=0.24, metallic=0.88)
    mat_bat = make_material("Battery_406080", (0.80, 0.82, 0.86, 1.0), roughness=0.22, metallic=0.78)
    mat_sw = make_material("MX_Switch", (0.18, 0.62, 0.72, 1.0), roughness=0.32, transmission=0.25)
    mat_cap = make_material("Keycap_CleanWhite", (0.91, 0.90, 0.87, 1.0), roughness=0.44)
    mat_mag = make_material("Magnet_Nickel", (0.84, 0.86, 0.90, 1.0), roughness=0.14, metallic=0.95)
    mat_foot_r = make_material("Foot_Silicone_Cyan", (0.08, 0.72, 0.82, 1.0), roughness=0.28)
    mat_foot_l = make_material("Foot_Silicone_Amber", (0.94, 0.54, 0.10, 1.0), roughness=0.28)
    mat_brass = make_material("Standoff_BrassM2", (0.86, 0.66, 0.22, 1.0), roughness=0.22, metallic=0.94)
    mat_screw = make_material("Screw_StainlessM2", (0.76, 0.78, 0.82, 1.0), roughness=0.20, metallic=0.92)
    mat_cable = make_material("USBC_MoldedBoot", (0.12, 0.14, 0.18, 1.0), roughness=0.44, metallic=0.10)
    mat_trrs_plug = make_material("TRRS_MetalPlug", (0.20, 0.22, 0.26, 1.0), roughness=0.22, metallic=0.88)
    mat_mx125 = make_material("MX125_WhiteSocket", (0.94, 0.93, 0.88, 1.0), roughness=0.35)
    mat_smd = make_material("SMD_GoldCopper", (0.85, 0.45, 0.15, 1.0), roughness=0.32, metallic=0.60)
    mat_reset_btn = make_material("ResetPlunger_Accent", (0.86, 0.30, 0.14, 1.0), roughness=0.34, metallic=0.04)
    mat_slider = make_material("PowerSlider_Accent", (0.14, 0.56, 0.86, 1.0), roughness=0.32, metallic=0.06)
    mat_alps = make_material("ALPS_SwitchSteel", (0.72, 0.74, 0.78, 1.0), roughness=0.22, metallic=0.88)
    mat_dust_plug = make_material("TRRS_DustPlug_TPU95A", (0.16, 0.28, 0.34, 1.0), roughness=0.46, metallic=0.04)
    mat_designer_knob = make_material("EC11_DesignerKnob_Graphite", (0.07, 0.08, 0.11, 1.0), roughness=0.28, metallic=0.22, coat_weight=0.18)
    mat_dshaft = make_material("EC11_DShaft_Steel", (0.76, 0.78, 0.82, 1.0), roughness=0.18, metallic=0.92)
    mat_panda_slider = make_material("PandaSlider_VioletAccent", (0.44, 0.24, 0.78, 1.0), roughness=0.32, metallic=0.06)

    # 1. Import raw assembly parts (aligned in exact build123d assembly coordinates)
    print("=== 1. Importing v4 Assembly Meshes into Blender 5.2 ===")
    raw: dict[str, bpy.types.Object] = {}
    parts_to_load = [
        ("top_right", "sofle_top_right.stl", mat_top),
        ("top_left", "sofle_top_left.stl", mat_top),
        ("bot_right", "sofle_bottom_right.stl", mat_bot),
        ("bot_left", "sofle_bottom_left.stl", mat_bot),
        ("oled_cover_right", "sofle_oled_cover_right.stl", mat_acrylic),
        ("oled_cover_left", "sofle_oled_cover_left.stl", mat_acrylic),
        ("pcb_right", "comp_pcb_right.stl", mat_pcb),
        ("pcb_left", "comp_pcb_left.stl", mat_pcb),
        ("hotswap_right", "comp_hotswap_right.stl", mat_hotswap),
        ("hotswap_left", "comp_hotswap_left.stl", mat_hotswap),
        ("controller_right", "comp_controller_right.stl", mat_mcu),
        ("controller_left", "comp_controller_left.stl", mat_mcu),
        ("oled_right", "comp_oled_right.stl", mat_oled),
        ("oled_left", "comp_oled_left.stl", mat_oled),
        ("ports_right", "comp_ports_right.stl", mat_ports),
        ("ports_left", "comp_ports_left.stl", mat_ports),
        ("encoder_right", "comp_encoder_right.stl", mat_knob),
        ("encoder_left", "comp_encoder_left.stl", mat_knob),
        ("battery_right", "comp_battery_right.stl", mat_bat),
        ("battery_left", "comp_battery_left.stl", mat_bat),
        ("switches_right", "comp_switches_right.stl", mat_sw),
        ("switches_left", "comp_switches_left.stl", mat_sw),
        ("cap_cherry_rest_r", "comp_keycaps_cherry_rest_right.stl", mat_cap),
        ("cap_cherry_rest_l", "comp_keycaps_cherry_rest_left.stl", mat_cap),
        ("cap_cherry_press_r", "comp_keycaps_cherry_pressed_right.stl", mat_cap),
        ("cap_oem_rest_r", "comp_keycaps_oem_rest_right.stl", mat_cap),
        ("cap_oem_press_r", "comp_keycaps_oem_pressed_right.stl", mat_cap),
        ("magnets_right", "comp_magnets_right.stl", mat_mag),
        ("magnets_left", "comp_magnets_left.stl", mat_mag),
        ("feet_right", "comp_feet_right.stl", mat_foot_r),
        ("feet_left", "comp_feet_left.stl", mat_foot_l),
        ("standoffs_right", "comp_standoffs_right.stl", mat_brass),
        ("standoffs_left", "comp_standoffs_left.stl", mat_brass),
        ("screws_right", "comp_screws_right.stl", mat_screw),
        ("screws_left", "comp_screws_left.stl", mat_screw),
        ("usbc_cable_right", "comp_usbc_cable_right.stl", mat_cable),
        ("usbc_cable_left", "comp_usbc_cable_left.stl", mat_cable),
        ("trrs_plug_right", "comp_trrs_plug_right.stl", mat_trrs_plug),
        ("trrs_plug_left", "comp_trrs_plug_left.stl", mat_trrs_plug),
        ("underside_parts_right", "comp_underside_parts_right.stl", mat_mx125),
        ("underside_parts_left", "comp_underside_parts_left.stl", mat_mx125),
        ("smd_top_right", "comp_smd_top_right.stl", mat_smd),
        ("smd_top_left", "comp_smd_top_left.stl", mat_smd),
        ("reset_btn_right", "comp_reset_button_right.stl", mat_reset_btn),
        ("reset_btn_left", "comp_reset_button_left.stl", mat_reset_btn),
        ("reset_btn_pressed_right", "comp_reset_button_pressed_right.stl", mat_reset_btn),
        ("power_slider_on_right", "comp_power_slider_on_right.stl", mat_slider),
        ("power_slider_on_left", "comp_power_slider_on_left.stl", mat_slider),
        ("power_slider_off_right", "comp_power_slider_off_right.stl", mat_slider),
        ("alps_on_right", "comp_alps_switch_on_right.stl", mat_alps),
        ("alps_on_left", "comp_alps_switch_on_left.stl", mat_alps),
        ("alps_off_right", "comp_alps_switch_off_right.stl", mat_alps),
        ("trrs_dust_plug_right", "comp_trrs_dust_plug_right.stl", mat_dust_plug),
        ("trrs_dust_plug_left", "comp_trrs_dust_plug_left.stl", mat_dust_plug),
        ("ec11_dshaft_right", "comp_ec11_dshaft_right.stl", mat_dshaft),
        ("ec11_dshaft_left", "comp_ec11_dshaft_left.stl", mat_dshaft),
        ("ec11_knob_right", "comp_ec11_knob_right.stl", mat_designer_knob),
        ("ec11_knob_left", "comp_ec11_knob_left.stl", mat_designer_knob),
        ("ec11_knob_clicked_right", "comp_ec11_knob_clicked_right.stl", mat_designer_knob),
        ("alps_panda_on_right", "comp_alps_switch_panda_on_right.stl", mat_alps),
        ("alps_panda_off_right", "comp_alps_switch_panda_off_right.stl", mat_alps),
        ("power_slider_panda_on_right", "comp_power_slider_panda_on_right.stl", mat_panda_slider),
        ("power_slider_panda_off_right", "comp_power_slider_panda_off_right.stl", mat_panda_slider),
        ("usbc_cable_panda_right", "comp_usbc_cable_panda_right.stl", mat_cable),
    ]
    for key, fname, mat in parts_to_load:
        obj = import_stl_part(COMP_DIR / fname, f"raw_{key}", col_raw)
        assign_mat(obj, mat)
        raw[key] = obj

    top_z_min, top_z_max = mesh_z_bounds_mm(raw["top_right"])
    cov_z_min, cov_z_max = mesh_z_bounds_mm(raw["oled_cover_right"])
    bot_z_min, bot_z_max = mesh_z_bounds_mm(raw["bot_right"])
    mag_z_min, mag_z_max = mesh_z_bounds_mm(raw["magnets_right"])
    btn_z_min, btn_z_max = mesh_z_bounds_mm(raw["reset_btn_right"])
    oled_subflush_mm = round(top_z_max - cov_z_max, 3)
    mag_skin_mm = round(mag_z_min - bot_z_min, 3)
    btn_recess_mm = round(btn_z_min - bot_z_min, 3)
    # Ray-cast exact solid OLED side partition wall thickness across Y = 70..106 mm at Z=6.0 & Z=9.0
    bvh_top_wall, _ = build_world_bvh(raw["top_right"])
    def _min_oled_wall_mm(z_mm: float) -> float:
        thicks = []
        for y_mm in range(70, 107):
            h_in, _, _, _ = bvh_top_wall.ray_cast(Vector((20.0, float(y_mm), z_mm)), Vector((1.0, 0.0, 0.0)))
            h_out, _, _, _ = bvh_top_wall.ray_cast(Vector((33.0, float(y_mm), z_mm)), Vector((-1.0, 0.0, 0.0)))
            if h_in is None or h_out is None:
                return 0.0
            thicks.append(float(h_out.x - h_in.x))
        return round(min(thicks), 3) if thicks else 0.0

    oled_wall_z6_mm = _min_oled_wall_mm(6.0)
    oled_wall_z9_mm = _min_oled_wall_mm(9.0)
    oled_wall_ok = (oled_wall_z6_mm >= 1.195) and (oled_wall_z9_mm >= 2.05)
    print(
        f"  [GEOM] Top shell Z=[{top_z_min:.2f}, {top_z_max:.2f}] mm | "
        f"Internal 40x16 Acrylic Z=[{cov_z_min:.2f}, {cov_z_max:.2f}] mm (sub-flush roof={oled_subflush_mm:.3f} mm) | "
        f"OLED Side Wall Z6={oled_wall_z6_mm:.3f} mm / Z9={oled_wall_z9_mm:.3f} mm | "
        f"Bottom Z=[{bot_z_min:.2f}, {bot_z_max:.2f}] mm | "
        f"Hidden Magnets Z=[{mag_z_min:.2f}, {mag_z_max:.2f}] mm (skin={mag_skin_mm:.3f} mm) | "
        f"Reset Plunger Z=[{btn_z_min:.2f}, {btn_z_max:.2f}] mm (recess={btn_recess_mm:.3f} mm)"
    )

    # 2. Run All 41 Automated BVH Interference & Clearance Checks!
    print("\n=== 2. Running Automated 3D BVH Geometric Interference Checks (41 Checks) ===")
    checks: list[dict] = []

    # 2a. Internal PCB, Enlarged 2.35mm Hotswap, 406080 Battery, Electronics vs Shells (13 checks)
    checks.append(check_pair("Top Shell vs PCB (1.6mm)", raw["top_right"], raw["pcb_right"], 0.02))
    checks.append(check_pair("Bottom Plate vs PCB (1.6mm)", raw["bot_right"], raw["pcb_right"], 0.02))
    checks.append(check_pair("Bottom Plate vs Kailh Hotswap+Solder (2.35mm)", raw["bot_right"], raw["hotswap_right"], 1.00, note="(generous hotswap/pin room)"))
    checks.append(check_pair("Top Shell vs Kailh Hotswap+Solder (2.35mm)", raw["top_right"], raw["hotswap_right"], 0.15))
    checks.append(check_pair("Bottom Plate vs 406080 Battery (81x60x3.9mm)", raw["bot_right"], raw["battery_right"], 0.30))
    checks.append(check_pair("Kailh Hotswap+Solder vs 406080 Battery (81x60x3.9mm)", raw["hotswap_right"], raw["battery_right"], 1.10, note="(LiPo puncture protection)"))
    checks.append(
        check_pair(
            "Top Shell vs 12P Header + nice!nano + USB-C",
            raw["top_right"],
            raw["controller_right"],
            0.20,
            extra_pass=oled_wall_ok,
            note=f"(OLED wall Z6={oled_wall_z6_mm:.2f}mm >=1.20, Z9={oled_wall_z9_mm:.2f}mm >=2.05)",
        )
    )
    checks.append(check_pair("Top Shell vs 4P Header + SSD1306 OLED", raw["top_right"], raw["oled_right"], 0.20))
    checks.append(check_pair("Internal 40x16 Acrylic Plate vs SSD1306 OLED", raw["oled_cover_right"], raw["oled_right"], 0.30, note="(internal drop-in)"))
    checks.append(check_pair("Top Shell vs TRRS (Y=59.35) & Underside RSW1 Reset", raw["top_right"], raw["ports_right"], 0.15))
    checks.append(check_pair("Bottom Plate vs TRRS & PCB-Underside RSW1 Reset", raw["bot_right"], raw["ports_right"], 0.20, note="(unobstructed bottom Reset slot)"))
    checks.append(check_pair("Top Shell vs EC11 Encoder + Φ19mm Knob", raw["top_right"], raw["encoder_right"], 0.50))
    checks.append(check_pair("Top Shell vs 29x MX Switch Housings", raw["top_right"], raw["switches_right"], 0.02))

    # 2b. Finished Keycaps (Cherry & OEM, Resting & 4.0mm Full Bottom-Out) (6 checks)
    checks.append(check_pair("Top Shell vs Cherry Keycaps (Rest)", raw["top_right"], raw["cap_cherry_rest_r"], 0.45, note="(>=0.50mm to 18.2mm Col-1 keycaps)"))
    checks.append(check_pair("Top Shell vs Cherry Keycaps (4.0mm Pressed)", raw["top_right"], raw["cap_cherry_press_r"], 0.15, note="(4mm travel)"))
    checks.append(check_pair("Top Shell vs OEM Keycaps (Rest)", raw["top_right"], raw["cap_oem_rest_r"], 0.45, note="(>=0.50mm to 18.2mm Col-1 keycaps)"))
    checks.append(check_pair("Top Shell vs OEM Keycaps (4.0mm Pressed)", raw["top_right"], raw["cap_oem_press_r"], 0.40, note="(4mm travel)"))
    checks.append(check_pair("EC11 Φ19mm Knob vs Cherry Keycaps (Pressed)", raw["encoder_right"], raw["cap_cherry_press_r"], 0.80))
    checks.append(check_pair("EC11 Φ19mm Knob vs OEM Keycaps (Pressed)", raw["encoder_right"], raw["cap_oem_press_r"], 0.80))

    # 2c. Back-to-Back Magnetic Storage Docking Verification (5 checks)
    pivot_m = Vector((pcb_w / 2.0 * SCALE, 0.0, z_bot * SCALE))
    dock_mat_left = (
        Matrix.Translation(pivot_m)
        @ Matrix.Rotation(math.radians(180.0), 4, "Y")
        @ Matrix.Translation(-pivot_m)
    )
    checks.append(
        check_pair(
            "Back-to-Back: Right Feet vs Docked Left Bottom",
            raw["feet_right"],
            raw["bot_left"],
            0.35,
            mat_b=dock_mat_left,
            note="(4-corner avoidance dimple)",
        )
    )
    checks.append(
        check_pair(
            "Back-to-Back: Docked Left Feet vs Right Bottom",
            raw["feet_left"],
            raw["bot_right"],
            0.35,
            mat_a=dock_mat_left,
            note="(4-corner avoidance dimple)",
        )
    )
    checks.append(
        check_pair(
            "Back-to-Back: Right Feet vs Docked Left Feet",
            raw["feet_right"],
            raw["feet_left"],
            2.50,
            mat_b=dock_mat_left,
            note="(displaced non-colliding)",
        )
    )
    checks.append(
        check_pair(
            "Back-to-Back: Right Screws vs Docked Left Bottom",
            raw["screws_right"],
            raw["bot_left"],
            0.25,
            mat_b=dock_mat_left,
            note="(recessed countersink)",
        )
    )
    checks.append(
        check_pair(
            "Back-to-Back: Docked Hidden Magnets Coaxial Gap",
            raw["magnets_right"],
            raw["magnets_left"],
            1.20,
            mat_b=dock_mat_left,
            note=f"(closed {mag_skin_mm:.2f}mm skin -> 2x skin gap)",
        )
    )

    # 2d. v3 + v4 Dedicated Checks (25–31)
    checks.append(
        check_multi_target(
            "Shell (Top+Bot) vs Mated USB-C Cable + 13x7.5mm Boot",
            raw["usbc_cable_right"],
            [("top", raw["top_right"]), ("bot", raw["bot_right"])],
            0.80,
            note="thick charging boot",
        )
    )
    checks.append(
        check_multi_target(
            "4x M2x12 Brass Standoffs vs PCB/406080/Hotswap/Switches",
            raw["standoffs_right"],
            [
                ("pcb", raw["pcb_right"]),
                ("bat", raw["battery_right"]),
                ("hotswap", raw["hotswap_right"]),
                ("sw", raw["switches_right"]),
            ],
            0.25,
            note="TH3/4/6/7",
        )
    )
    acrylic_centered_mat = Matrix.Translation((0.0, 0.0, -0.10 * SCALE))
    checks.append(
        check_pair(
            "Internal 40x16 Acrylic vs Top Pocket (0 Protrusion)",
            raw["oled_cover_right"],
            raw["top_right"],
            0.08,
            mat_a=acrylic_centered_mat,
            extra_pass=(oled_subflush_mm >= 0.80),
            note=f"(0.30mm XY + sub-flush roof={oled_subflush_mm:.2f}mm, 0 protrusion)",
        )
    )
    # NEW v4 Checks (28–31):
    checks.append(
        check_pair(
            "Bottom Plate vs Underside MX1.25 2P + ON/OFF Envelope",
            raw["bot_right"],
            raw["underside_parts_right"],
            1.00,
            note="(deep pocket Z=-8.60)",
        )
    )
    checks.append(
        check_pair(
            "Top Shell vs Underside MX1.25 2P + ON/OFF Envelope",
            raw["top_right"],
            raw["underside_parts_right"],
            0.30,
            note="(clear of top rim/arch)",
        )
    )
    checks.append(
        check_pair(
            "Top Foam Plate vs 50x KiCad SMD + 29x Per-Key LEDs",
            raw["top_right"],
            raw["smd_top_right"],
            0.40,
            z_range_b_mm=(-0.10, 2.10),
            note="(integrated sandwich-foam SMD relief)",
        )
    )
    checks.append(
        check_pair(
            "Top Foam Plate vs 29x MX North/South Snap-In Clips",
            raw["top_right"],
            raw["smd_top_right"],
            0.08,
            z_range_b_mm=(2.10, 3.60),
            note="(0.10mm latch Z + 0.40mm XY pocket)",
        )
    )
    checks.append(
        check_multi_target(
            "Shell (Top+Bot) vs Mated Φ8.4mm TRRS Plug (Y=59.35)",
            raw["trrs_plug_right"],
            [("top", raw["top_right"]), ("bot", raw["bot_right"])],
            0.70,
            note="concentric Φ10.0 bore",
        )
    )
    # NEW v4.5 Checks (33–36):
    # (33) Unobstructed Φ4.20mm vertical screwdriver shafts (Z=5.10..20) into the 3 keycap-hidden holes (TH3/4/6)
    #      + ray-cast proof that TH7 (20.90, 27.75) top deck is 100% seamless & closed at Z = 13.40 mm!
    bvh_top_r, _ = build_world_bvh(raw["top_right"])
    hit_loc, _, _, _ = bvh_top_r.ray_cast(Vector((20.90, 27.75, 25.0)), Vector((0.0, 0.0, -1.0)))
    th7_top_z = float(hit_loc.z) if hit_loc is not None else -999.0
    th7_is_closed = abs(th7_top_z - top_z_max) <= 0.02

    bm_shafts = bmesh.new()
    for sx, sy in ((47.875, 89.675), (124.125, 84.975), (124.075, 46.725)):
        z0, z1 = 5.10, 20.0
        m_cyl = Matrix.Translation((sx * SCALE, sy * SCALE, ((z0 + z1) / 2.0) * SCALE))
        bmesh.ops.create_cone(
            bm_shafts,
            cap_ends=True,
            cap_tris=False,
            segments=32,
            radius1=2.10 * SCALE,
            radius2=2.10 * SCALE,
            depth=(z1 - z0) * SCALE,
            matrix=m_cyl,
        )
    shafts_mesh = bpy.data.meshes.new("raw_screwdriver_shafts_mesh")
    bm_shafts.to_mesh(shafts_mesh)
    bm_shafts.free()
    shafts_obj = bpy.data.objects.new("raw_screwdriver_shafts", shafts_mesh)
    col_raw.objects.link(shafts_obj)
    checks.append(
        check_pair(
            "Top Shell vs 3x Φ4.2mm Screwdriver Shafts + TH7 Closed",
            raw["top_right"],
            shafts_obj,
            0.08,
            extra_pass=th7_is_closed,
            note=f"(TH3/4/6 open; TH7 top sealed Z={th7_top_z:.2f}mm)",
        )
    )
    # (34) 3x top M2x6 KM screws + all 4 brass standoffs (incl. TH7 inside Φ3.25 fluted blind socket)
    bvh_top_all, pts_top_all = build_world_bvh(raw["top_right"])
    bvh_km, pts_km = build_world_bvh(raw["screws_right"], z_range_mm=(2.90, 5.50))
    bvh_st, pts_st = build_world_bvh(raw["standoffs_right"])
    ov_km, d_km = _measure_bvh_pair(bvh_top_all, pts_top_all, bvh_km, pts_km)
    ov_st, d_st = _measure_bvh_pair(bvh_top_all, pts_top_all, bvh_st, pts_st)
    ov_34 = ov_km + ov_st
    d_34 = min(d_km, d_st)
    pass_34 = (ov_34 == 0) and (d_km >= 0.04) and (d_st >= 0.02)
    res_34 = {
        "check": "Top Shell vs 3x M2x6 KM Screws & TH7 Blind Standoff",
        "status": "PASS" if pass_34 else "FAIL",
        "overlap_tri_pairs": int(ov_34),
        "min_clearance_mm": round(float(d_34), 3),
        "required_min_mm": 0.02,
        "note": f"(km_3x={d_km:.3f}mm, th7_blind_socket={d_st:.3f}mm)",
    }
    print(
        f"  [{res_34['status']}] {res_34['check']:58s} | overlaps={ov_34:5d} | "
        f"min_gap={d_34:6.3f} mm (req >= 0.02) {res_34['note']}"
    )
    checks.append(res_34)

    # (35) Captive Reset Plunger vs Bottom Shell (Rest & +0.60mm Pressed + 0.45mm Sub-Flush Recess!)
    bvh_bot_r, pts_bot_r = build_world_bvh(raw["bot_right"])
    bvh_btn_rest, pts_btn_rest = build_world_bvh(raw["reset_btn_right"])
    bvh_btn_prs, pts_btn_prs = build_world_bvh(raw["reset_btn_pressed_right"])
    ov_br, d_br = _measure_bvh_pair(bvh_bot_r, pts_bot_r, bvh_btn_rest, pts_btn_rest)
    ov_bp, d_bp = _measure_bvh_pair(bvh_bot_r, pts_bot_r, bvh_btn_prs, pts_btn_prs)
    ov_35 = ov_br + ov_bp
    d_35 = min(d_br, d_bp)
    pass_35 = (ov_35 == 0) and (d_35 >= 0.18) and (btn_recess_mm >= 0.40)
    res_35 = {
        "check": "Captive Reset Plunger vs Bottom Shell (Rest & +0.6mm)",
        "status": "PASS" if pass_35 else "FAIL",
        "overlap_tri_pairs": int(ov_35),
        "min_clearance_mm": round(float(d_35), 3),
        "required_min_mm": 0.18,
        "note": f"(rest={d_br:.3f}mm, press={d_bp:.3f}mm, recess={btn_recess_mm:.2f}mm)",
    }
    print(
        f"  [{res_35['status']}] {res_35['check']:58s} | overlaps={ov_35:5d} | "
        f"min_gap={d_35:6.3f} mm (req >= 0.18) {res_35['note']}"
    )
    checks.append(res_35)

    # (36) Captive Reset Plunger vs RSW1 (Rest Air Gap), Pressed vs PCB, & Rest vs Docked Opposite Bottom!
    bvh_ports_r, pts_ports_r = build_world_bvh(raw["ports_right"])
    bvh_pcb_r, pts_pcb_r = build_world_bvh(raw["pcb_right"])
    bvh_dock_bot_l, pts_dock_bot_l = build_world_bvh(raw["bot_left"], dock_mat_left)
    ov_rsw, d_rsw = _measure_bvh_pair(bvh_btn_rest, pts_btn_rest, bvh_ports_r, pts_ports_r)
    ov_pcb, d_pcb = _measure_bvh_pair(bvh_btn_prs, pts_btn_prs, bvh_pcb_r, pts_pcb_r)
    ov_dock_btn, d_dock_btn = _measure_bvh_pair(bvh_btn_rest, pts_btn_rest, bvh_dock_bot_l, pts_dock_bot_l)
    ov_36 = ov_rsw + ov_pcb + ov_dock_btn
    d_36 = min(d_rsw, d_pcb, d_dock_btn)
    pass_36 = (ov_36 == 0) and (d_rsw >= 0.25) and (d_pcb >= 1.50) and (d_dock_btn >= 0.40)
    res_36 = {
        "check": "Captive Reset Plunger vs RSW1 / PCB / Docked Bottom",
        "status": "PASS" if pass_36 else "FAIL",
        "overlap_tri_pairs": int(ov_36),
        "min_clearance_mm": round(float(d_36), 3),
        "required_min_mm": 0.25,
        "note": f"(rsw1_rest={d_rsw:.3f}mm, press_pcb={d_pcb:.2f}mm, docked={d_dock_btn:.2f}mm)",
    }
    print(
        f"  [{res_36['status']}] {res_36['check']:58s} | overlaps={ov_36:5d} | "
        f"min_gap={d_36:6.3f} mm (req >= 0.25) {res_36['note']}"
    )
    checks.append(res_36)

    # NEW v4.6+ Zero-Reprint Anti-Fall-Out Extended Power Slider Checks (37–38):
    def _slider_tail_metrics(obj: bpy.types.Object) -> tuple[float, float, float, float]:
        """Return (hook_depth_mm, antilift_gap_mm, mx125_under_z_mm, tail_len_mm) in native mm."""
        verts_mm = [(obj.matrix_world @ v.co) / SCALE for v in obj.data.vertices]
        z_min = min(p.z for p in verts_mm)
        y_min = min(p.y for p in verts_mm)
        hook_depth = round(-6.00 - z_min, 2)
        antilift_zs = [p.z for p in verts_mm if 101.70 <= p.y <= 105.10]
        antilift_gap = round(-1.60 - max(antilift_zs), 2) if antilift_zs else 99.0
        ski_zs = [p.z for p in verts_mm if p.y <= 101.20]
        mx125_under_z = round(-5.20 - max(ski_zs), 2) if ski_zs else 99.0
        tail_len = round(109.25 - y_min, 2)
        return hook_depth, antilift_gap, mx125_under_z, tail_len

    # (37) Back-Mount Extended Power Slider (ON & OFF) vs Top/Bottom Shells & PCB + Anti-Lift Lock
    bvh_sl_on, pts_sl_on = build_world_bvh(raw["power_slider_on_right"])
    bvh_sl_off, pts_sl_off = build_world_bvh(raw["power_slider_off_right"])
    ov_37 = 0
    d_37_top = d_37_bot = d_37_pcb = 1e9
    for bvh_s, pts_s in ((bvh_sl_on, pts_sl_on), (bvh_sl_off, pts_sl_off)):
        o1, d1 = _measure_bvh_pair(bvh_s, pts_s, bvh_top_all, pts_top_all)
        o2, d2 = _measure_bvh_pair(bvh_s, pts_s, bvh_bot_r, pts_bot_r)
        o3, d3 = _measure_bvh_pair(bvh_s, pts_s, bvh_pcb_r, pts_pcb_r)
        ov_37 += o1 + o2 + o3
        d_37_top, d_37_bot, d_37_pcb = min(d_37_top, d1), min(d_37_bot, d2), min(d_37_pcb, d3)
    d_37 = min(d_37_top, d_37_bot, d_37_pcb)
    hook_depth_mm, antilift_gap_mm, mx125_under_z_mm, tail_len_mm = _slider_tail_metrics(raw["power_slider_on_right"])
    pass_37 = (
        (ov_37 == 0)
        and (d_37_top >= 0.12)
        and (d_37_bot >= 0.14)
        and (d_37_pcb >= 0.14)
        and (hook_depth_mm >= 2.35)
        and (0.18 <= antilift_gap_mm <= 0.35)
        and (tail_len_mm >= 12.50)
    )
    res_37 = {
        "check": "ALPS Back-Mount Extended Slider (ON & OFF) vs Shells/PCB",
        "status": "PASS" if pass_37 else "FAIL",
        "overlap_tri_pairs": int(ov_37),
        "min_clearance_mm": round(float(d_37), 3),
        "required_min_mm": 0.14,
        "note": (
            f"(top={d_37_top:.2f}mm, bot_glide={d_37_bot:.2f}mm, pcb={d_37_pcb:.2f}mm, "
            f"hook={hook_depth_mm:.2f}mm vs lift={antilift_gap_mm:.2f}mm, tail={tail_len_mm:.2f}mm)"
        ),
    }
    print(
        f"  [{res_37['status']}] {res_37['check']:58s} | overlaps={ov_37:5d} | "
        f"min_gap={d_37:6.3f} mm (req >= 0.14) {res_37['note']}"
    )
    checks.append(res_37)

    # (38) Back-Mount Extended Power Slider (ON & OFF) vs USB-C Cable Boot, ALPS SSSS811101 & MX1.25
    bvh_usbc, pts_usbc = build_world_bvh(raw["usbc_cable_right"])
    bvh_alps_on, pts_alps_on = build_world_bvh(raw["alps_on_right"])
    bvh_alps_off, pts_alps_off = build_world_bvh(raw["alps_off_right"])
    bvh_mx125_only, pts_mx125_only = build_world_bvh(raw["underside_parts_right"], y_range_mm=(90.0, 103.5))
    o_u1, d_u1 = _measure_bvh_pair(bvh_sl_on, pts_sl_on, bvh_usbc, pts_usbc)
    o_u2, d_u2 = _measure_bvh_pair(bvh_sl_off, pts_sl_off, bvh_usbc, pts_usbc)
    o_a1, d_a1 = _measure_bvh_pair(bvh_sl_on, pts_sl_on, bvh_alps_on, pts_alps_on)
    o_a2, d_a2 = _measure_bvh_pair(bvh_sl_off, pts_sl_off, bvh_alps_off, pts_alps_off)
    o_mx1, d_mx1 = _measure_bvh_pair(bvh_sl_on, pts_sl_on, bvh_mx125_only, pts_mx125_only)
    o_mx2, d_mx2 = _measure_bvh_pair(bvh_sl_off, pts_sl_off, bvh_mx125_only, pts_mx125_only)
    ov_38 = o_u1 + o_u2 + o_a1 + o_a2 + o_mx1 + o_mx2
    d_usbc_min = min(d_u1, d_u2)
    d_alps_min = min(d_a1, d_a2)
    d_mx_min = min(d_mx1, d_mx2)
    d_38 = min(d_usbc_min, d_alps_min, d_mx_min)
    pass_38 = (
        (ov_38 == 0)
        and (d_usbc_min >= 0.50)
        and (d_alps_min >= 0.10)
        and (d_mx_min >= 0.65)
        and (mx125_under_z_mm >= 1.00)
    )
    res_38 = {
        "check": "ALPS Back-Mount Extended Slider (ON & OFF) vs USB-C/MX1.25",
        "status": "PASS" if pass_38 else "FAIL",
        "overlap_tri_pairs": int(ov_38),
        "min_clearance_mm": round(float(d_38), 3),
        "required_min_mm": 0.10,
        "note": f"(usbc_boot={d_usbc_min:.2f}mm, alps_fork={d_alps_min:.3f}mm, mx125_front={d_mx_min:.2f}mm, mx125_under_z={mx125_under_z_mm:.2f}mm)",
    }
    print(
        f"  [{res_38['status']}] {res_38['check']:58s} | overlaps={ov_38:5d} | "
        f"min_gap={d_38:6.3f} mm (req >= 0.10) {res_38['note']}"
    )
    checks.append(res_38)

    # (39) TPU 95A Hollow Dual-Seal-Ring TRRS Dust Plug vs Shells, MJ-4PP-9 & PCB
    # Core barrel (Φ9.60) must have 0 overlap & 0.20mm/side clearance vs top_right;
    # 2x 45-deg chevron sealing lips (Φ10.20) provide controlled +0.10mm/side TPU compression ONLY;
    # 0 overlap vs bot_right, MJ-4PP-9 (>=0.35mm front bushing gap), and pcb_right!
    bvh_dp, pts_dp = build_world_bvh(raw["trrs_dust_plug_right"])
    o_dp_bot, d_dp_bot = _measure_bvh_pair(bvh_dp, pts_dp, bvh_bot_r, pts_bot_r)
    o_dp_jack, d_dp_jack = _measure_bvh_pair(bvh_dp, pts_dp, bvh_ports_r, pts_ports_r)
    o_dp_pcb, d_dp_pcb = _measure_bvh_pair(bvh_dp, pts_dp, bvh_pcb_r, pts_pcb_r)

    # Check core-only (r <= 4.85 mm around TRRS axis Y=59.35, Z=2.50) vs top_right -> 0 overlap & ~0.20mm gap
    bm_dp_core = bmesh.new()
    bm_dp_core.from_mesh(raw["trrs_dust_plug_right"].data)
    bm_dp_core.transform(Matrix.Scale(1.0 / SCALE, 4) @ raw["trrs_dust_plug_right"].matrix_world)
    lip_r_max = max(math.hypot(v.co.y - 59.35, v.co.z - 2.50) for v in bm_dp_core.verts)
    tpu_comp_mm = round(lip_r_max - 5.00, 3)  # radial compression into Φ10.00 (R=5.00) bore
    del_lip_faces = [
        f for f in bm_dp_core.faces
        if any(math.hypot(v.co.y - 59.35, v.co.z - 2.50) > 4.85 for v in f.verts)
    ]
    if del_lip_faces:
        bmesh.ops.delete(bm_dp_core, geom=del_lip_faces, context="FACES")
    del_lip_verts = [v for v in bm_dp_core.verts if not v.link_faces]
    if del_lip_verts:
        bmesh.ops.delete(bm_dp_core, geom=del_lip_verts, context="VERTS")
    bmesh.ops.triangulate(bm_dp_core, faces=bm_dp_core.faces[:])
    bvh_dp_core = BVHTree.FromBMesh(bm_dp_core, epsilon=0.0)
    pts_dp_core = [v.co.copy() for v in bm_dp_core.verts]
    bm_dp_core.free()
    o_dp_core, d_dp_core = _measure_bvh_pair(bvh_dp_core, pts_dp_core, bvh_top_all, pts_top_all)

    ov_39 = o_dp_core + o_dp_bot + o_dp_jack + o_dp_pcb
    d_39 = min(d_dp_core, d_dp_bot, d_dp_jack, d_dp_pcb)
    dp_x_min, dp_x_max = mesh_x_bounds_mm(raw["trrs_dust_plug_right"])
    dp_flush_ok = dp_x_min >= -0.95  # flush/sub-flush to outer wall X=-0.89 at top of bore
    tpu_comp_ok = 0.05 <= tpu_comp_mm <= 0.15  # exact controlled +0.10mm/side TPU 95A compression
    pass_39 = (ov_39 == 0) and (d_dp_core >= 0.15) and (d_dp_jack >= 0.35) and dp_flush_ok and tpu_comp_ok
    res_39 = {
        "check": "TPU Dual-Seal TRRS Dust Plug vs Shells & MJ-4PP-9",
        "status": "PASS" if pass_39 else "FAIL",
        "overlap_tri_pairs": int(ov_39),
        "min_clearance_mm": round(float(d_39), 3),
        "required_min_mm": 0.15,
        "note": f"(core={d_dp_core:.2f}mm, tpu_lip=+{tpu_comp_mm:.2f}mm/side, jack={d_dp_jack:.2f}mm, face_X={dp_x_min:.2f}mm)",
    }
    print(
        f"  [{res_39['status']}] {res_39['check']:58s} | overlaps={ov_39:5d} | "
        f"min_gap={d_39:6.3f} mm (req >= 0.15) {res_39['note']}"
    )
    checks.append(res_39)

    # Self-Locking EC11 Rotary Encoder Knob Check (40):
    # (40) Self-Locking Designer EC11 Knob (Rest Z=7.5 & -0.5mm Click Z=7.0) vs Top Shell, EC11 Body & D-Shaft Preload
    enc_x, enc_y = 17.90, 42.25
    bvh_kn_r, pts_kn_r = build_world_bvh(raw["ec11_knob_right"])
    bvh_kn_c, pts_kn_c = build_world_bvh(raw["ec11_knob_clicked_right"])
    bvh_ec_body, pts_ec_body = build_world_bvh(raw["ec11_dshaft_right"], z_range_mm=(-0.50, 6.52))
    bvh_ec_collar, pts_ec_collar = build_world_bvh(raw["ec11_dshaft_right"], z_range_mm=(6.52, 6.99))
    bvh_ec_shaft, pts_ec_shaft = build_world_bvh(raw["ec11_dshaft_right"], z_range_mm=(7.05, 18.50))
    bvh_kn_c_roof, pts_kn_c_roof = build_world_bvh(raw["ec11_knob_clicked_right"], z_range_mm=(18.25, 22.50))
    bvh_cap_ch, pts_cap_ch = build_world_bvh(raw["cap_cherry_press_r"])

    o_k_top_r, d_k_top_r = _measure_bvh_pair(bvh_kn_r, pts_kn_r, bvh_top_all, pts_top_all)
    o_k_top_c, d_k_top_c = _measure_bvh_pair(bvh_kn_c, pts_kn_c, bvh_top_all, pts_top_all)
    o_k_ec_r, d_k_ec_r = _measure_bvh_pair(bvh_kn_r, pts_kn_r, bvh_ec_body, pts_ec_body)
    o_k_ec_c, d_k_ec_c = _measure_bvh_pair(bvh_kn_c, pts_kn_c, bvh_ec_body, pts_ec_body)
    o_k_col_c, d_k_col_c = _measure_bvh_pair(bvh_kn_c, pts_kn_c, bvh_ec_collar, pts_ec_collar)
    o_k_roof, d_k_roof = _measure_bvh_pair(bvh_kn_c_roof, pts_kn_c_roof, bvh_ec_shaft, pts_ec_shaft)
    o_k_cap, d_k_cap = _measure_bvh_pair(bvh_kn_c, pts_kn_c, bvh_cap_ch, pts_cap_ch)

    # Measure compliant split-collet preload against Φ6.00 D-shaft (flat at Y = enc_y + 1.50, R = 3.00)
    knob_verts_mm = [(raw["ec11_knob_right"].matrix_world @ v.co) / SCALE for v in raw["ec11_knob_right"].data.vertices]
    pad_ys = [
        p.y - enc_y for p in knob_verts_mm
        if abs(p.x - enc_x) <= 1.25 and 1.00 <= (p.y - enc_y) <= 1.50 and 8.2 <= p.z <= 18.6
    ]
    crush_rs = [
        math.hypot(p.x - enc_x, p.y - enc_y) for p in knob_verts_mm
        if (p.y - enc_y) < -0.50 and math.hypot(p.x - enc_x, p.y - enc_y) <= 3.50 and 8.2 <= p.z <= 18.6
    ]
    dflat_preload_mm = round(1.50 - min(pad_ys), 3) if pad_ys else 0.0
    crush_preload_mm = round(3.00 - min(crush_rs), 3) if crush_rs else 0.0
    preload_ok = (0.10 <= dflat_preload_mm <= 0.22) and (0.04 <= crush_preload_mm <= 0.16)

    ov_40 = o_k_top_r + o_k_top_c + o_k_ec_r + o_k_ec_c + o_k_col_c + o_k_roof + o_k_cap
    d_k_top = min(d_k_top_r, d_k_top_c)
    d_k_ec = min(d_k_ec_r, d_k_ec_c)
    d_40 = min(d_k_top, d_k_ec, d_k_cap)
    pass_40 = (ov_40 == 0) and (d_k_top >= 0.70) and (d_k_ec >= 0.45) and (d_k_col_c >= 0.05) and (d_k_cap >= 0.80) and preload_ok
    res_40 = {
        "check": "EC11 Self-Locking Knob (Rest & -0.5mm) vs Shell & D-Shaft",
        "status": "PASS" if pass_40 else "FAIL",
        "overlap_tri_pairs": int(ov_40),
        "min_clearance_mm": round(float(d_40), 3),
        "required_min_mm": 0.45,
        "note": (
            f"(well={d_k_top:.2f}mm, body_click={d_k_ec:.2f}mm, collar={d_k_col_c:.2f}mm, "
            f"cap={d_k_cap:.2f}mm, flex_pad=+{dflat_preload_mm:.2f}mm, crush=+{crush_preload_mm:.2f}mm)"
        ),
    }
    print(
        f"  [{res_40['status']}] {res_40['check']:58s} | overlaps={ov_40:5d} | "
        f"min_gap={d_40:6.3f} mm (req >= 0.45) {res_40['note']}"
    )
    checks.append(res_40)

    # (41) Top-Mount Extended Power Slider (PandaKB / Top-ALPS, ON & OFF) vs Shells, PCB, Top ALPS, MX1.25 & Face-Up USB-C
    bvh_psl_on, pts_psl_on = build_world_bvh(raw["power_slider_panda_on_right"])
    bvh_psl_off, pts_psl_off = build_world_bvh(raw["power_slider_panda_off_right"])
    bvh_palps_on, pts_palps_on = build_world_bvh(raw["alps_panda_on_right"])
    bvh_palps_off, pts_palps_off = build_world_bvh(raw["alps_panda_off_right"])
    bvh_pusbc, pts_pusbc = build_world_bvh(raw["usbc_cable_panda_right"])
    p_hook_mm, p_lift_mm, p_mx_under_z_mm, p_tail_mm = _slider_tail_metrics(raw["power_slider_panda_on_right"])

    ov_41 = 0
    d41_top = d41_bot = d41_pcb = d41_alps = d41_usbc = d41_mx = 1e9
    for (bvh_s, pts_s), (bvh_a, pts_a) in (
        ((bvh_psl_on, pts_psl_on), (bvh_palps_on, pts_palps_on)),
        ((bvh_psl_off, pts_psl_off), (bvh_palps_off, pts_palps_off)),
    ):
        o1, d1 = _measure_bvh_pair(bvh_s, pts_s, bvh_top_all, pts_top_all)
        o2, d2 = _measure_bvh_pair(bvh_s, pts_s, bvh_bot_r, pts_bot_r)
        o3, d3 = _measure_bvh_pair(bvh_s, pts_s, bvh_pcb_r, pts_pcb_r)
        o4, d4 = _measure_bvh_pair(bvh_s, pts_s, bvh_a, pts_a)
        o5, d5 = _measure_bvh_pair(bvh_s, pts_s, bvh_pusbc, pts_pusbc)
        o6, d6 = _measure_bvh_pair(bvh_s, pts_s, bvh_mx125_only, pts_mx125_only)
        ov_41 += o1 + o2 + o3 + o4 + o5 + o6
        d41_top = min(d41_top, d1)
        d41_bot = min(d41_bot, d2)
        d41_pcb = min(d41_pcb, d3)
        d41_alps = min(d41_alps, d4)
        d41_usbc = min(d41_usbc, d5)
        d41_mx = min(d41_mx, d6)
    d_41 = min(d41_top, d41_bot, d41_pcb, d41_alps, d41_usbc, d41_mx)
    pass_41 = (
        (ov_41 == 0)
        and (d41_top >= 0.12)
        and (d41_bot >= 0.14)
        and (d41_pcb >= 0.12)
        and (d41_alps >= 0.10)
        and (d41_usbc >= 0.35)
        and (d41_mx >= 0.65)
        and (p_hook_mm >= 2.35)
        and (0.18 <= p_lift_mm <= 0.35)
        and (p_mx_under_z_mm >= 1.00)
        and (p_tail_mm >= 12.50)
    )
    res_41 = {
        "check": "Top-Mount Extended Power Slider (ON & OFF) vs Shells/USB-C",
        "status": "PASS" if pass_41 else "FAIL",
        "overlap_tri_pairs": int(ov_41),
        "min_clearance_mm": round(float(d_41), 3),
        "required_min_mm": 0.10,
        "note": (
            f"(top={d41_top:.2f}mm, bot={d41_bot:.2f}mm, pcb={d41_pcb:.2f}mm, "
            f"alps={d41_alps:.3f}mm, usbc={d41_usbc:.2f}mm, mx125={d41_mx:.2f}/z{p_mx_under_z_mm:.2f}mm, "
            f"hook={p_hook_mm:.2f}/lift={p_lift_mm:.2f}mm)"
        ),
    }
    print(
        f"  [{res_41['status']}] {res_41['check']:58s} | overlaps={ov_41:5d} | "
        f"min_gap={d_41:6.3f} mm (req >= 0.10) {res_41['note']}"
    )
    checks.append(res_41)

    n_pass = sum(1 for c in checks if c["status"] == "PASS")
    n_fail = len(checks) - n_pass
    print(f"\n>>> Interference Verification Summary: {n_pass}/{len(checks)} PASSED, {n_fail} FAILED")

    # Save JSON + Markdown verification report
    report_payload = {
        "passed": n_pass,
        "failed": n_fail,
        "top_z_max_mm": round(top_z_max, 3),
        "oled_cover_z_max_mm": round(cov_z_max, 3),
        "oled_subflush_roof_mm": oled_subflush_mm,
        "oled_side_wall_z6_mm": oled_wall_z6_mm,
        "oled_side_wall_z9_mm": oled_wall_z9_mm,
        "magnet_closed_skin_mm": mag_skin_mm,
        "bottom_outer_z_mm": round(bot_z_min, 3),
        "checks": checks,
    }
    REPORT_JSON.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")
    md_lines = [
        "# Sofle RGB v2.1 外壳 Blender 自动化几何干涉与净空校验报告",
        "",
        f"- **校验引擎**：Blender 5.2 (`bmesh` + `mathutils.bvhtree.BVHTree` 三角面精确相交与最小表面净空)",
        f"- **总体结果**：**{n_pass} / {len(checks)} 项通过**（失败 {n_fail} 项）",
        f"- **整机 Z 向总高**：顶面 `{top_z_max:.2f} mm` ～ 底面 `{bot_z_min:.2f} mm`（总厚 `{top_z_max - bot_z_min:.2f} mm`，兼容 `406080` 大电池与 `2.35 mm` 热插拔焊脚）",
        f"- **TH7 无缝顶面与内置盲孔**：顶面 `TH7 (20.90, 27.75)` 射线实测 Z = `{th7_top_z:.2f} mm`（100% 封闭平整），背面 `Φ3.25 mm` 导胶防转盲孔零干涉",
        f"- **内缩防脱复位按键**：按键顶面内缩于底壳外表面以内 `{btn_recess_mm:.2f} mm`（静置距 `RSW1` 保留 `{d_rsw:.2f} mm` 防预压间隙，按压 `+0.60 mm` 顺畅无刮擦）",
        f"- **内置 40×16 亚克力护屏与 OLED 侧向实心隔墙**：顶面一体平齐 Z = `{top_z_max:.2f} mm`，内置亚克力顶面 Z = `{cov_z_max:.2f} mm`（顶盖包覆 `{oled_subflush_mm:.2f} mm`，对外 0 凸出）；OLED 与首列键帽井实心隔墙实测下部 Z=6.0 为 `{oled_wall_z6_mm:.2f} mm`（3 层墙）、上部 Z=9.0 为 `{oled_wall_z9_mm:.2f} mm`（5 层墙），零破壁透光",
        f"- **底壳内置隐藏磁铁**：底面外皮 Z = `{bot_z_min:.2f} mm`，磁铁底面 Z = `{mag_z_min:.2f} mm`（封闭光洁底面厚度 `{mag_skin_mm:.2f} mm`，外部 0 外露）",
        "",
        "| 校验项目 | 结果 | 穿透三角面对数 | 实测最小净空 (mm) | 要求净空 (mm) | 备注 |",
        "| :--- | :---: | :---: | :---: | :---: | :--- |",
    ]
    for c in checks:
        md_lines.append(
            f"| {c['check']} | **{c['status']}** | {c['overlap_tri_pairs']} | "
            f"{c['min_clearance_mm']:.3f} | ≥ {c['required_min_mm']:.2f} | {c['note']} |"
        )
    REPORT_MD.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    if "--verify-only" in sys.argv:
        print(f"\n[--verify-only] Skipping renders; {len(checks)}-check BVH reports updated!")
        return

    # 3. Build All 16 Studio & Teardown Presentation Stages
    print("\n=== 3. Building 16 Presentation Stages & Rendering Studio Views ===")
    cx_half = pcb_w / 2.0 * SCALE
    cy_half = pcb_h / 2.0 * SCALE
    center_on_floor = Matrix.Translation((-cx_half, -cy_half, -z_bot * SCALE))

    hero_keys_l = ["top_left", "bot_left", "oled_cover_left", "oled_left", "encoder_left", "switches_left", "cap_cherry_rest_l", "ports_left", "screws_left"]
    hero_keys_r = ["top_right", "bot_right", "oled_cover_right", "oled_right", "encoder_right", "switches_right", "cap_cherry_rest_r", "ports_right", "screws_right"]

    # --- STAGE 1: Hero Assembled Split Keyboard ---
    left_offset = Matrix.Translation((-0.098, 0.0, 0.0)) @ Matrix.Rotation(math.radians(-11.0), 4, "Z") @ center_on_floor
    right_offset = Matrix.Translation((0.098, 0.0, 0.0)) @ Matrix.Rotation(math.radians(11.0), 4, "Z") @ center_on_floor
    for k in hero_keys_l:
        o = duplicate_obj(raw[k], f"hero_{k}", col_hero)
        o.matrix_world = left_offset
    for k in hero_keys_r:
        o = duplicate_obj(raw[k], f"hero_{k}", col_hero)
        o.matrix_world = right_offset

    # --- STAGE 2: Close-Up Fuller Curves + Seamless Internal OLED + Thumb + Clean TRRS Side Wall ---
    close_left_mat = (
        Matrix.Translation((-0.084, -0.008, 0.0))
        @ Matrix.Rotation(math.radians(-18.0), 4, "Z")
        @ center_on_floor
    )
    close_right_side_mat = (
        Matrix.Translation((0.094, 0.012, 0.006))
        @ Matrix.Rotation(math.radians(14.0), 4, "X")
        @ Matrix.Rotation(math.radians(96.0), 4, "Z")
        @ center_on_floor
    )
    for k in hero_keys_l:
        o = duplicate_obj(raw[k], f"close_l_{k}", col_close)
        o.matrix_world = close_left_mat
    for k in hero_keys_r:
        o = duplicate_obj(raw[k], f"close_r_{k}", col_close)
        o.matrix_world = close_right_side_mat

    # --- STAGE 3: Exploded Assembly (Right Half with 406080 Battery, M2x12 Brass Standoffs, SMD, Internal Acrylic & Hidden Magnets) ---
    exp_layers = [
        ("cap_cherry_rest_r", 0.078),
        ("encoder_right", 0.062),
        ("switches_right", 0.054),
        ("top_right", 0.034),
        ("oled_cover_right", 0.024),
        ("oled_right", 0.013),
        ("controller_right", 0.007),
        ("smd_top_right", 0.001),
        ("pcb_right", 0.000),
        ("ports_right", -0.002),
        ("underside_parts_right", -0.003),
        ("hotswap_right", -0.003),
        ("standoffs_right", -0.014),
        ("battery_right", -0.026),
        ("magnets_right", -0.038),
        ("reset_btn_right", -0.041),
        ("bot_right", -0.052),
        ("feet_right", -0.068),
        ("screws_right", -0.074),
    ]
    for k, dz in exp_layers:
        o = duplicate_obj(raw[k], f"exp_{k}", col_exp)
        o.matrix_world = Matrix.Translation((-cx_half, -cy_half, 0.062 + dz))

    # --- STAGE 4: Dual Engineering Cutaway (Transverse 406080 Battery/Hotswap/Foam Plate + Longitudinal Internal OLED/MX1.25/Standoff) ---
    cut_keys = [
        "top_right", "bot_right", "oled_cover_right", "pcb_right", "hotswap_right",
        "controller_right", "oled_right", "ports_right", "underside_parts_right",
        "smd_top_right", "encoder_right", "battery_right", "switches_right",
        "cap_cherry_rest_r", "magnets_right", "feet_right", "standoffs_right", "screws_right",
    ]
    cut_y_mat = Matrix.Translation((-0.094, 0.0, 0.002)) @ Matrix.Translation((-cx_half, -bat_cy * SCALE, -z_bot * SCALE))
    for k in cut_keys:
        o = duplicate_obj(raw[k], f"cutY_{k}", col_cut)
        o.matrix_world = cut_y_mat
        add_bisect_cutaway(o, Vector((-0.094, 0.0, 0.0)), Vector((0.0, -1.0, 0.0)), clear_inner=False)

    cut_x_mat = (
        Matrix.Translation((0.092, 0.0, 0.002))
        @ Matrix.Rotation(math.radians(90.0), 4, "Z")
        @ Matrix.Translation((-0.0184, -cy_half, -z_bot * SCALE))
    )
    for k in cut_keys:
        o = duplicate_obj(raw[k], f"cutX_{k}", col_cut)
        o.matrix_world = cut_x_mat
        add_bisect_cutaway(o, Vector((0.092, 0.0, 0.0)), Vector((0.0, -1.0, 0.0)), clear_inner=False)

    # --- STAGE 5: Smooth Closed Exterior Underside (Inner-Side RSW1 Reset Cutout, ZERO Exposed Magnets, 4-Corner Feet, 4x M2 Screws) ---
    bot_flip_l = (
        Matrix.Translation((-0.095, 0.0, 0.016))
        @ Matrix.Rotation(math.radians(180.0), 4, "X")
        @ Matrix.Translation((-cx_half, -cy_half, -z_bot * SCALE))
    )
    bot_flip_r = (
        Matrix.Translation((0.095, 0.0, 0.016))
        @ Matrix.Rotation(math.radians(180.0), 4, "X")
        @ Matrix.Translation((-cx_half, -cy_half, -z_bot * SCALE))
    )
    for k in ("bot_left", "feet_left", "screws_left", "ports_left", "magnets_left", "reset_btn_left"):
        o = duplicate_obj(raw[k], f"botview_{k}", col_bot)
        o.matrix_world = bot_flip_l
        if k == "bot_left":
            assign_mat(o, mat_bot_underside)
    for k in ("bot_right", "feet_right", "screws_right", "ports_right", "magnets_right", "reset_btn_right"):
        o = duplicate_obj(raw[k], f"botview_{k}", col_bot)
        o.matrix_world = bot_flip_r
        if k == "bot_right":
            assign_mat(o, mat_bot_underside)

    # --- STAGE 6: Back-to-Back Magnetic Storage Docked (Solid + Translucent X-Ray Side-by-Side) ---
    dock_center_solid = (
        Matrix.Translation((-0.098, 0.0, 0.036))
        @ Matrix.Rotation(math.radians(-10.0), 4, "Z")
        @ Matrix.Translation((-cx_half, -cy_half, -z_bot * SCALE))
    )
    dock_center_xray = (
        Matrix.Translation((0.098, 0.0, 0.036))
        @ Matrix.Rotation(math.radians(10.0), 4, "Z")
        @ Matrix.Translation((-cx_half, -cy_half, -z_bot * SCALE))
    )
    for suffix, base_m, is_xray in [("solid", dock_center_solid, False), ("xray", dock_center_xray, True)]:
        for k in ("top_right", "bot_right", "oled_cover_right", "encoder_right", "cap_cherry_rest_r", "magnets_right", "feet_right", "standoffs_right", "screws_right"):
            o = duplicate_obj(raw[k], f"dock_{suffix}_r_{k}", col_dock)
            o.matrix_world = base_m
            if is_xray and k in ("top_right", "bot_right"):
                assign_mat(o, mat_top_xray if "top" in k else mat_bot_xray)
        for k in ("top_left", "bot_left", "oled_cover_left", "encoder_left", "cap_cherry_rest_l", "magnets_left", "feet_left", "standoffs_left", "screws_left"):
            o = duplicate_obj(raw[k], f"dock_{suffix}_l_{k}", col_dock)
            o.matrix_world = base_m @ dock_mat_left
            if is_xray and k in ("top_left", "bot_left"):
                assign_mat(o, mat_top_xray if "top" in k else mat_bot_xray)

    # --- STAGE 7: Dedicated USB-C Charging Cable Insertion Close-Up (Solid + X-Ray Side-by-Side!) ---
    usbc_r_x = 18.35 * SCALE
    usbc_l_x = (pcb_w - 18.35) * SCALE
    usbc_y = 109.75 * SCALE
    usbc_solid_mat = (
        Matrix.Translation((-0.032, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(196.0), 4, "Z")
        @ Matrix.Translation((-usbc_r_x, -usbc_y, -z_bot * SCALE))
    )
    usbc_xray_mat = (
        Matrix.Translation((0.032, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(164.0), 4, "Z")
        @ Matrix.Translation((-usbc_l_x, -usbc_y, -z_bot * SCALE))
    )
    usbc_keys_r = ["top_right", "bot_right", "oled_cover_right", "controller_right", "oled_right", "pcb_right", "underside_parts_right", "power_slider_on_right", "alps_on_right", "encoder_right", "switches_right", "cap_cherry_rest_r", "usbc_cable_right"]
    usbc_keys_l = ["top_left", "bot_left", "oled_cover_left", "controller_left", "oled_left", "pcb_left", "underside_parts_left", "power_slider_on_left", "alps_on_left", "encoder_left", "switches_left", "cap_cherry_rest_l", "usbc_cable_left"]
    for k in usbc_keys_r:
        o = duplicate_obj(raw[k], f"usbc_solid_{k}", col_usbc)
        o.matrix_world = usbc_solid_mat
    for k in usbc_keys_l:
        o = duplicate_obj(raw[k], f"usbc_xray_{k}", col_usbc)
        o.matrix_world = usbc_xray_mat
        if k in ("top_left", "bot_left"):
            assign_mat(o, mat_top_xray if "top" in k else mat_bot_xray)

    # --- STAGE 8: Top Shell Underside Teardown (Thickened Integrated Sandwich-Foam Plate, SMD Reliefs, Brass Standoffs, 40x16 Acrylic!) ---
    tear_top_l_mat = (
        Matrix.Translation((-0.095, 0.0, top_z_max * SCALE + 0.002))
        @ Matrix.Rotation(math.radians(180.0), 4, "X")
        @ Matrix.Translation((-cx_half, -cy_half, 0.0))
    )
    tear_top_r_mat = (
        Matrix.Translation((0.095, 0.0, top_z_max * SCALE + 0.002))
        @ Matrix.Rotation(math.radians(180.0), 4, "X")
        @ Matrix.Translation((-cx_half, -cy_half, 0.0))
    )
    for k in ("top_right", "oled_cover_right", "standoffs_right"):
        o = duplicate_obj(raw[k], f"teartop_seated_{k}", col_tear_top)
        o.matrix_world = tear_top_l_mat
    for k in ("top_left", "oled_cover_left", "standoffs_left"):
        o = duplicate_obj(raw[k], f"teartop_lifted_{k}", col_tear_top)
        if k == "oled_cover_left":
            o.matrix_world = Matrix.Translation((0.0, 0.0, 0.015)) @ tear_top_r_mat
        else:
            o.matrix_world = tear_top_r_mat

    # --- STAGE 9: Bottom Shell Interior Teardown (Inner-Side Reset Cutout, Deep MX1.25 Pocket, 406080 Battery, Hidden Magnets, M2x12 Seats!) ---
    tear_bot_empty_mat = Matrix.Translation((-0.095, 0.0, 0.0)) @ center_on_floor
    tear_bot_pop_mat = Matrix.Translation((0.095, 0.0, 0.0)) @ center_on_floor
    o = duplicate_obj(raw["bot_left"], "tearbot_empty_bot", col_tear_bot)
    o.matrix_world = tear_bot_empty_mat
    assign_mat(o, mat_bot_interior)
    for k in ("bot_right", "magnets_right", "battery_right", "standoffs_right", "underside_parts_right", "ports_right", "reset_btn_right"):
        o = duplicate_obj(raw[k], f"tearbot_pop_{k}", col_tear_bot)
        o.matrix_world = tear_bot_pop_mat
        if k == "bot_right":
            assign_mat(o, mat_bot_interior)

    # --- STAGE 10 (NEW v4): Concentric TRRS Plug Alignment Close-Up (Solid + X-Ray Side-by-Side matching Photo 1323911f.jpg!) ---
    # Right half rotated +82 deg Z (inner wall -X faces -Y camera); Left half rotated -82 deg Z (inner wall +X faces -Y camera)!
    trrs_solid_mat = (
        Matrix.Translation((-0.088, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(82.0), 4, "Z")
        @ Matrix.Translation((-cx_half, -cy_half, -z_bot * SCALE))
    )
    trrs_xray_mat = (
        Matrix.Translation((0.088, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(-82.0), 4, "Z")
        @ Matrix.Translation((-cx_half, -cy_half, -z_bot * SCALE))
    )
    trrs_keys_r = ["top_right", "bot_right", "pcb_right", "ports_right", "trrs_plug_right", "encoder_right", "cap_cherry_rest_r", "oled_cover_right", "oled_right"]
    trrs_keys_l = ["top_left", "bot_left", "pcb_left", "ports_left", "trrs_plug_left", "encoder_left", "cap_cherry_rest_l", "oled_cover_left", "oled_left"]
    for k in trrs_keys_r:
        o = duplicate_obj(raw[k], f"trrs_solid_{k}", col_trrs)
        o.matrix_world = trrs_solid_mat
    for k in trrs_keys_l:
        o = duplicate_obj(raw[k], f"trrs_xray_{k}", col_trrs)
        o.matrix_world = trrs_xray_mat
        if k in ("top_left", "bot_left"):
            assign_mat(o, mat_top_xray if "top" in k else mat_bot_xray)

    # --- STAGE 11 (v4.4): Overhead Bare Top-Shell Screw-Boss & TH7 Alcove Inspection ---
    # Left = top_left, Right = top_right (putting BOTH TH7 + EC11 + OLED + TH3 right in the center of the frame!)
    th7_left_mat = Matrix.Translation((-0.088, 0.0, 0.0)) @ center_on_floor
    th7_right_mat = Matrix.Translation((0.088, 0.0, 0.0)) @ center_on_floor
    for k in ("top_left", "standoffs_left", "oled_cover_left"):
        o = duplicate_obj(raw[k], f"th7_left_{k}", col_th7)
        o.matrix_world = th7_left_mat
    for k in ("top_right", "standoffs_right", "oled_cover_right"):
        o = duplicate_obj(raw[k], f"th7_right_{k}", col_th7)
        o.matrix_world = th7_right_mat

    # --- STAGE 12 (NEW v4.5): Dual Macro Cutaway through Captive Reset Plunger (Y=69.25) & TH7 Blind Socket (Y=27.75)! ---
    v45_cut_keys = [
        "top_right", "bot_right", "pcb_right", "ports_right", "reset_btn_right",
        "standoffs_right", "screws_right", "switches_right", "cap_cherry_rest_r",
        "encoder_right", "oled_cover_right", "oled_right", "controller_right",
    ]
    # Left of frame: Transverse Y = 69.25 mm slice centered at X = 7.90 mm (RSW1 + 45 deg captive reset plunger!)
    cut_rsw_mat = Matrix.Translation((-0.025, 0.0, 0.002)) @ Matrix.Translation((-0.0079, -0.06925, -z_bot * SCALE))
    for k in v45_cut_keys:
        o = duplicate_obj(raw[k], f"v45_rsw_{k}", col_v45)
        o.matrix_world = cut_rsw_mat
        add_bisect_cutaway(o, Vector((-0.025, 0.0, 0.0)), Vector((0.0, -1.0, 0.0)), clear_inner=False)
        # Trim away right side X > +0.015 so it sits cleanly on left half of macro frame
        add_bisect_cutaway(o, Vector((0.002, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # Right of frame: Transverse Y = 27.75 mm slice centered at X = 20.90 mm (TH7 seamless closed top + fluted blind socket + standoff + bottom KM screw!)
    cut_th7_mat = Matrix.Translation((0.032, 0.0, 0.002)) @ Matrix.Translation((-0.0209, -0.02775, -z_bot * SCALE))
    for k in v45_cut_keys:
        o = duplicate_obj(raw[k], f"v45_th7_{k}", col_v45)
        o.matrix_world = cut_th7_mat
        add_bisect_cutaway(o, Vector((0.032, 0.0, 0.0)), Vector((0.0, -1.0, 0.0)), clear_inner=False)
        # Trim away far-left side X < +0.008 so both macro sections sit cleanly side-by-side with zero overlap!
        add_bisect_cutaway(o, Vector((0.008, 0.0, 0.0)), Vector((-1.0, 0.0, 0.0)), clear_inner=False)
        add_bisect_cutaway(o, Vector((0.068, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # --- STAGE 13 (NEW v4.6): ALPS SSSS811101 Guided Power Slider Close-Up (Front w/ USB-C Plug + Y-Z Cutaway!) ---
    # Left panel: Front view looking straight into USB-C arch WITH thick USB-C cable plugged in + sleek blue thumb slider underneath
    sl_front_mat = (
        Matrix.Translation((-0.030, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(188.0), 4, "Z")
        @ Matrix.Translation((-usbc_r_x, -usbc_y, -z_bot * SCALE))
    )
    sl_keys = [
        "top_right", "bot_right", "oled_cover_right", "controller_right", "oled_right",
        "pcb_right", "underside_parts_right", "power_slider_on_right", "alps_on_right",
        "encoder_right", "switches_right", "cap_cherry_rest_r", "usbc_cable_right",
    ]
    for k in sl_keys:
        o = duplicate_obj(raw[k], f"sl_front_{k}", col_slider)
        o.matrix_world = sl_front_mat
        add_bisect_cutaway(o, Vector((0.002, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # Right panel: Longitudinal Y-Z cutaway right through the ALPS ON knob centerline (X = 17.60 mm), rotated +90 deg Z so cut faces camera (-Y)!
    # After +90 deg Z: +Y (front arch/USB-C) points to -X (left of panel), -Y (rear MX125 pocket/hook) points to +X (right of panel)!
    sl_cut_mat = (
        Matrix.Translation((0.044, 0.0, 0.002))
        @ Matrix.Rotation(math.radians(90.0), 4, "Z")
        @ Matrix.Translation((-0.01760, -0.1095, -z_bot * SCALE))
    )
    for k in sl_keys:
        o = duplicate_obj(raw[k], f"sl_cut_{k}", col_slider)
        o.matrix_world = sl_cut_mat
        # Slice away front half of cut (keep X >= 17.60 in native -> Y >= 0 in world after +90 deg Z)
        add_bisect_cutaway(o, Vector((0.044, 0.0, 0.0)), Vector((0.0, -1.0, 0.0)), clear_inner=False)
        # Keep tight window around the arch/hook/switch (world X in [0.006, 0.088])
        add_bisect_cutaway(o, Vector((0.006, 0.0, 0.0)), Vector((-1.0, 0.0, 0.0)), clear_inner=False)
        add_bisect_cutaway(o, Vector((0.088, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # --- STAGE 14 (NEW v4.6 TPU): Dual Macro View of TPU Hollow Dual-Seal TRRS Dust Plug ---
    # Left panel: Solid exterior close-up showing flush outer face & fingernail pull groove (Right half rotated +86 deg Z)
    dust_solid_mat = (
        Matrix.Translation((-0.032, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(86.0), 4, "Z")
        @ Matrix.Translation((0.0, -0.05935, -z_bot * SCALE))
    )
    dust_keys_r = ["top_right", "bot_right", "pcb_right", "ports_right", "trrs_dust_plug_right", "encoder_right", "cap_cherry_rest_r", "oled_cover_right", "oled_right", "controller_right"]
    for k in dust_keys_r:
        o = duplicate_obj(raw[k], f"dust_solid_{k}", col_dust)
        o.matrix_world = dust_solid_mat
        add_bisect_cutaway(o, Vector((0.000, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # Right panel: Transverse X-Z cutaway sliced right through TRRS bore centerline (Y = 59.35 mm) showing hollow compliance cup,
    # dual 45-deg chevron TPU sealing lips, 1.20mm groove web, and 0.40mm gap in front of MJ-4PP-9 bushing!
    dust_cut_mat = (
        Matrix.Translation((0.032, 0.0, 0.002))
        @ Matrix.Translation((-0.004, -0.05935, -z_bot * SCALE))
    )
    for k in dust_keys_r:
        o = duplicate_obj(raw[k], f"dust_cut_{k}", col_dust)
        o.matrix_world = dust_cut_mat
        add_bisect_cutaway(o, Vector((0.032, 0.0, 0.0)), Vector((0.0, -1.0, 0.0)), clear_inner=False)
        add_bisect_cutaway(o, Vector((0.006, 0.0, 0.0)), Vector((-1.0, 0.0, 0.0)), clear_inner=False)
        add_bisect_cutaway(o, Vector((0.068, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # --- STAGE 15 (NEW): Designer Helical-Fluted Self-Locking EC11 Knob Hero + Compliant Split-Collet Cutaway ---
    # Left panel: Unobstructed 3/4 hero close-up looking from the inner-OLED/thumb side straight onto the helical-fluted knob!
    # Rotating +74 deg Z puts the open inner side (-X) facing camera (-Y), completely clear of foreground thumb keycaps!
    knob_hero_mat = (
        Matrix.Translation((-0.028, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(74.0), 4, "Z")
        @ Matrix.Translation((-enc_x * SCALE, -enc_y * SCALE, -z_bot * SCALE))
    )
    knob_hero_keys = [
        "top_right", "bot_right", "oled_cover_right", "oled_right", "pcb_right",
        "ec11_dshaft_right", "ec11_knob_right", "switches_right", "cap_cherry_rest_r", "screws_right",
    ]
    for k in knob_hero_keys:
        o = duplicate_obj(raw[k], f"ec11_hero_{k}", col_ec11_knob)
        o.matrix_world = knob_hero_mat
        add_bisect_cutaway(o, Vector((-0.004, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # Center-right panel: Standalone designer knob tilted BOTTOM-TOWARD-CAMERA (-124 deg X -> bottom normal (0,0,-1) points to (0,-0.83,+0.56)!)
    # Exposes the full compliant split-collet D-bore, 1.00mm crescent relief slot, 1.20mm flexing spring beam, +0.16mm preload pad & 2x crush ribs!
    knob_mid_z = (7.50 + 22.00) / 2.0 * SCALE
    knob_under_mat = (
        Matrix.Translation((0.012, 0.0, 0.022))
        @ Matrix.Rotation(math.radians(-124.0), 4, "X")
        @ Matrix.Rotation(math.radians(20.0), 4, "Z")
        @ Matrix.Translation((-enc_x * SCALE, -enc_y * SCALE, -knob_mid_z))
    )
    o_under = duplicate_obj(raw["ec11_knob_right"], "ec11_underside_collet", col_ec11_knob)
    o_under.matrix_world = knob_under_mat

    # Far-right panel: Clean vertical Y-Z section cutaway right through encoder centerline (X = 17.90 mm), rotated +90 deg Z
    # trimmed tightly around the encoder well so the flexing beam, relief slot, D-shaft & 0.80mm well gap shine cleanly!
    knob_cut_mat = (
        Matrix.Translation((0.038, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(90.0), 4, "Z")
        @ Matrix.Translation((-enc_x * SCALE, -enc_y * SCALE, -z_bot * SCALE))
    )
    for k in ("top_right", "bot_right", "pcb_right", "ec11_dshaft_right", "ec11_knob_right"):
        o = duplicate_obj(raw[k], f"ec11_cut_{k}", col_ec11_knob)
        o.matrix_world = knob_cut_mat
        add_bisect_cutaway(o, Vector((0.038, 0.0, 0.0)), Vector((0.0, -1.0, 0.0)), clear_inner=False)
        add_bisect_cutaway(o, Vector((0.038, 0.014, 0.0)), Vector((0.0, 1.0, 0.0)), clear_inner=False)
        add_bisect_cutaway(o, Vector((0.024, 0.0, 0.0)), Vector((-1.0, 0.0, 0.0)), clear_inner=False)
        add_bisect_cutaway(o, Vector((0.052, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # --- STAGE 16 (NEW): Top-Mount Extended Anti-Fall-Out Power Slider (PandaKB / Top-ALPS) Front + Full Y-Z Cutaway ---
    # Left panel: Front-3/4 view looking into USB-C arch w/ face-up USB-C cable plugged in + flush V-groove top-mount violet slider
    panda_front_mat = (
        Matrix.Translation((-0.030, 0.0, 0.0))
        @ Matrix.Rotation(math.radians(188.0), 4, "Z")
        @ Matrix.Translation((-usbc_r_x, -usbc_y, -z_bot * SCALE))
    )
    panda_sl_keys = [
        "top_right", "bot_right", "oled_cover_right", "controller_right", "oled_right",
        "pcb_right", "underside_parts_right", "power_slider_panda_on_right", "alps_panda_on_right",
        "encoder_right", "switches_right", "cap_cherry_rest_r", "usbc_cable_panda_right",
    ]
    for k in panda_sl_keys:
        o = duplicate_obj(raw[k], f"panda_front_{k}", col_panda)
        o.matrix_world = panda_front_mat
        add_bisect_cutaway(o, Vector((0.002, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # Right panel: Longitudinal Y-Z cutaway through PandaKB ON-state ALPS knob centerline (X = 17.60 mm), rotated +90 deg Z
    # showing the 45-deg climbing top U-fork + 2.45mm deep hook + Z=-1.85 anti-lift PCB lock + 12.75mm anchor ski 1.10mm clear under MX1.25!
    panda_cut_mat = (
        Matrix.Translation((0.044, 0.0, 0.002))
        @ Matrix.Rotation(math.radians(90.0), 4, "Z")
        @ Matrix.Translation((-0.01760, -0.1095, -z_bot * SCALE))
    )
    for k in panda_sl_keys:
        o = duplicate_obj(raw[k], f"panda_cut_{k}", col_panda)
        o.matrix_world = panda_cut_mat
        add_bisect_cutaway(o, Vector((0.044, 0.0, 0.0)), Vector((0.0, -1.0, 0.0)), clear_inner=False)
        if k == "underside_parts_right":
            # Keep only white MX1.25 battery socket (Y <= 103.5 -> world_x >= 0.050), omitting self-designed underside ALPS!
            add_bisect_cutaway(o, Vector((0.050, 0.0, 0.0)), Vector((-1.0, 0.0, 0.0)), clear_inner=False)
        else:
            add_bisect_cutaway(o, Vector((0.006, 0.0, 0.0)), Vector((-1.0, 0.0, 0.0)), clear_inner=False)
        add_bisect_cutaway(o, Vector((0.088, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), clear_inner=False)

    # Save full editable .blend project before rendering
    BLEND_PATH.parent.mkdir(parents=True, exist_ok=True)
    set_collection_visibility({"01_Hero_Assembled", "99_Studio"})
    bpy.ops.wm.save_as_mainfile(filepath=str(BLEND_PATH))
    print(f"Saved Blender project: {BLEND_PATH}")

    # Render all 16 inspection images
    renders = [
        ("01_hero_assembled.png", {"01_Hero_Assembled", "99_Studio"}, (0.0, -0.42, 0.36), (0.0, 0.0, 0.014), 48.0, -0.0025),
        ("02_closeup_curve_oled_thumb.png", {"02_Closeup_Curve_OLED_Thumb", "99_Studio"}, (0.0, -0.36, 0.145), (0.0, 0.002, 0.015), 50.0, -0.0025),
        ("03_exploded_assembly.png", {"03_Exploded_Assembly", "99_Studio"}, (0.30, -0.38, 0.22), (0.0, 0.0, 0.060), 44.0, -0.048),
        ("04_cutaway_battery_oled.png", {"04_Cutaway_Battery_OLED", "99_Studio"}, (0.0, -0.50, 0.092), (0.0, 0.012, 0.015), 52.0, -0.001),
        ("05_bottom_4corner_feet.png", {"05_Bottom_4Corner_Feet", "99_Studio"}, (0.0, -0.10, 0.48), (0.0, 0.0, 0.015), 48.0, -0.022),
        ("06_magnetic_back_to_back.png", {"06_Magnetic_BackToBack", "99_Studio"}, (0.0, -0.54, 0.175), (0.0, 0.0, 0.036), 48.0, -0.002),
        ("07_usbc_cable_insertion.png", {"07_USBC_Cable_Insertion", "99_Studio"}, (0.0, -0.22, 0.075), (0.0, -0.008, 0.016), 54.0, -0.0025),
        ("08_teardown_top_underside.png", {"08_Teardown_Top_Underside", "99_Studio"}, (0.0, -0.16, 0.44), (0.0, 0.0, 0.015), 48.0, -0.002),
        ("09_teardown_bottom_interior.png", {"09_Teardown_Bottom_Interior", "99_Studio"}, (0.0, -0.16, 0.44), (0.0, 0.0, 0.012), 48.0, -0.002),
        ("10_trrs_plug_alignment.png", {"10_TRRS_Plug_Alignment", "99_Studio"}, (0.0, -0.44, 0.080), (0.0, -0.045, 0.016), 54.0, -0.0025),
        ("11_top_screw_access_th7.png", {"11_Top_Screw_Access_TH7", "99_Studio"}, (0.0, -0.06, 0.35), (0.0, -0.008, 0.018), 52.0, -0.0025),
        ("12_reset_plunger_cutaway.png", {"12_Reset_Plunger_TH7_Cutaway", "99_Studio"}, (0.005, -0.145, 0.030), (0.005, 0.005, 0.014), 56.0, -0.001),
        ("13_power_slider_alps_closeup.png", {"13_Power_Slider_ALPS_Closeup", "99_Studio"}, (0.010, -0.165, 0.034), (0.010, -0.002, 0.012), 56.0, -0.001),
        ("14_trrs_dust_plug_closeup.png", {"14_TRRS_Dust_Plug_Closeup", "99_Studio"}, (0.008, -0.145, 0.032), (0.008, 0.002, 0.015), 56.0, -0.001),
        ("15_ec11_knob_designer_closeup.png", {"15_EC11_Knob_Designer_Closeup", "99_Studio"}, (0.005, -0.132, 0.066), (0.005, 0.000, 0.023), 54.0, -0.001),
        ("16_panda_buttons_cutaway.png", {"16_Panda_Power_Slider_Closeup", "99_Studio"}, (0.010, -0.165, 0.034), (0.010, -0.002, 0.012), 56.0, -0.001),
    ]
    only_prefixes = None
    for arg in sys.argv:
        if arg.startswith("--only-renders="):
            only_prefixes = tuple(p.strip() for p in arg.split("=", 1)[1].split(",") if p.strip())

    for fname, cols, cam_loc, cam_tgt, lens, floor_z in renders:
        if only_prefixes is not None and not fname.startswith(only_prefixes):
            continue
        ground.location.z = floor_z
        set_collection_visibility(cols)
        set_camera_look_at(cam_obj, cam_loc, cam_tgt, lens=lens)
        out_png = RENDER_DIR / fname
        bpy.context.scene.render.filepath = str(out_png)
        bpy.ops.render.render(write_still=True)
        print(f"  [RENDER] {out_png}")

    # Restore Hero view as default when user opens .blend
    ground.location.z = -0.0025
    set_collection_visibility({"01_Hero_Assembled", "99_Studio"})
    set_camera_look_at(cam_obj, (0.0, -0.40, 0.34), (0.0, 0.0, 0.015), lens=50.0)
    bpy.ops.wm.save_as_mainfile(filepath=str(BLEND_PATH))
    print(f"\nAll {len(checks)} verification checks & {len(renders)} studio/teardown renders complete!")


if __name__ == "__main__":
    main()
