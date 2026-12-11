#!/usr/bin/env python3
"""Blender 5.2 automated static + Z-split seam + kinematic open/close + linear keyboard
extraction BVH verification & 6-view studio Cycles renderer for the FDM-Optimized
Crown-Down Z-Split Pebble Sofle Zippo Carrying Case (v3).

Run headless:
    /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python scripts/blender_verify_zippo.py
    /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python scripts/blender_verify_zippo.py -- --verify-only
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree


ROOT = Path(__file__).resolve().parent.parent
SOFLE_COMP_DIR = ROOT / "out" / "components"
ZIPPO_COMP_DIR = ROOT / "out" / "zippo" / "components"
ZIPPO_MANIFEST = ROOT / "out" / "zippo" / "zippo_manifest.json"
RENDER_DIR = ROOT / "renders" / "zippo"
BLEND_PATH = ROOT / "blender" / "zippo_assembly.blend"
REPORT_MD = ROOT / "out" / "zippo" / "zippo_interference_report.md"
REPORT_JSON = ROOT / "out" / "zippo" / "zippo_interference_report.json"

SCALE = 0.001


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def get_or_create_collection(name: str) -> bpy.types.Collection:
    if name in bpy.data.collections:
        return bpy.data.collections[name]
    col = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(col)
    return col


def import_stl(stl_path: Path, name: str, collection: bpy.types.Collection) -> bpy.types.Object:
    before = set(bpy.data.objects)
    if hasattr(bpy.ops.wm, "stl_import"):
        bpy.ops.wm.stl_import(filepath=str(stl_path), global_scale=1.0)
    else:
        bpy.ops.import_mesh.stl(filepath=str(stl_path), global_scale=1.0)
    created = list(set(bpy.data.objects) - before)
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
    roughness: float = 0.36,
    metallic: float = 0.0,
    transmission: float = 0.0,
    alpha: float = 1.0,
    coat_weight: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = transmission
    elif "Transmission" in bsdf.inputs:
        bsdf.inputs["Transmission"].default_value = transmission
    if "Alpha" in bsdf.inputs:
        bsdf.inputs["Alpha"].default_value = alpha
    if coat_weight > 0.0 and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat_weight
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.14
    return mat


def assign_mat(obj: bpy.types.Object, mat: bpy.types.Material) -> None:
    if obj.data.materials:
        obj.data.materials[0] = mat
    else:
        obj.data.materials.append(mat)


def build_world_bvh(
    objs: list[bpy.types.Object] | bpy.types.Object,
    extra_matrix: Matrix | None = None,
) -> tuple[BVHTree, list[Vector]]:
    if not isinstance(objs, list):
        objs = [objs]
    bm = bmesh.new()
    for obj in objs:
        bm_tmp = bmesh.new()
        bm_tmp.from_mesh(obj.data)
        mat = obj.matrix_world.copy()
        if extra_matrix is not None:
            mat = extra_matrix @ mat
        mat_mm = Matrix.Scale(1.0 / SCALE, 4) @ mat
        bm_tmp.transform(mat_mm)
        bmesh.ops.triangulate(bm_tmp, faces=bm_tmp.faces[:])
        me_tmp = bpy.data.meshes.new("_bvh_tmp")
        bm_tmp.to_mesh(me_tmp)
        bm_tmp.free()
        bm.from_mesh(me_tmp)
        bpy.data.meshes.remove(me_tmp)

    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bvh = BVHTree.FromBMesh(bm, epsilon=0.0)
    v_step = max(1, len(bm.verts) // 5000)
    pts = [bm.verts[i].co.copy() for i in range(0, len(bm.verts), v_step)]
    f_step = max(1, len(bm.faces) // 3000)
    for i in range(0, len(bm.faces), f_step):
        pts.append(bm.faces[i].calc_center_median().copy())
    bm.free()
    return bvh, pts


def measure_bvh_pair(
    bvh_a: BVHTree, pts_a: list[Vector], bvh_b: BVHTree, pts_b: list[Vector]
) -> tuple[int, float]:
    n_ov = len(bvh_a.overlap(bvh_b))
    min_d = 1e9
    for p in pts_a:
        _, _, _, d = bvh_b.find_nearest(p)
        if d is not None and d < min_d:
            min_d = d
    for p in pts_b:
        _, _, _, d = bvh_a.find_nearest(p)
        if d is not None and d < min_d:
            min_d = d
    return n_ov, min_d


def run_check(
    label: str,
    group: str,
    bvh_a_tuple: tuple[BVHTree, list[Vector]],
    bvh_b_tuple: tuple[BVHTree, list[Vector]],
    req_min_mm: float = 0.0,
    note: str = "",
) -> dict:
    n_ov, min_d = measure_bvh_pair(bvh_a_tuple[0], bvh_a_tuple[1], bvh_b_tuple[0], bvh_b_tuple[1])
    passed = (n_ov == 0) and (min_d >= req_min_mm - 1e-3)
    status = "PASS" if passed else "FAIL"
    print(
        f"  [{status}] [{group:10s}] {label:54s} | ov={n_ov:5d} | "
        f"gap={min_d:6.3f} mm (req>={req_min_mm:.2f}) {note}"
    )
    return {
        "group": group,
        "check": label,
        "status": status,
        "overlap_tri_pairs": int(n_ov),
        "min_clearance_mm": round(float(min_d), 3),
        "required_min_mm": round(float(req_min_mm), 3),
        "note": note,
    }


def rot_z_about_mm(pivot_xy_mm: tuple[float, float], angle_deg: float) -> Matrix:
    p = Vector((pivot_xy_mm[0] * SCALE, pivot_xy_mm[1] * SCALE, 0.0))
    return Matrix.Translation(p) @ Matrix.Rotation(math.radians(angle_deg), 4, "Z") @ Matrix.Translation(-p)


def translate_mm(dx: float, dy: float, dz: float) -> Matrix:
    return Matrix.Translation(Vector((dx * SCALE, dy * SCALE, dz * SCALE)))


def add_bisect_cutaway(obj: bpy.types.Object, plane_co: Vector, plane_no: Vector, clear_inner: bool = False) -> None:
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    inv = obj.matrix_world.inverted()
    local_co = inv @ plane_co
    local_no = (inv.to_3x3().transposed().inverted() @ plane_no).normalized()
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    bmesh.ops.bisect_plane(
        bm,
        geom=geom,
        plane_co=local_co,
        plane_no=local_no,
        clear_inner=clear_inner,
        clear_outer=not clear_inner,
    )
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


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
    scene.view_settings.exposure = -0.15


def setup_studio(col: bpy.types.Collection) -> bpy.types.Object:
    world = bpy.data.worlds.new("StudioWorld")
    bpy.context.scene.world = world
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (0.72, 0.75, 0.80, 1.0)
    bg.inputs["Strength"].default_value = 0.38

    def add_area(name: str, loc: tuple, target: tuple, energy: float, size: float, color=(1.0, 1.0, 1.0)):
        ldata = bpy.data.lights.new(name=name, type="AREA")
        ldata.energy = energy
        ldata.size = size
        ldata.color = color
        lobj = bpy.data.objects.new(name=name, object_data=ldata)
        col.objects.link(lobj)
        lobj.location = Vector(loc)
        lobj.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()

    add_area("KeyLight", (0.55, -0.50, 0.68), (0.0, 0.0, 0.11), 17.0, 0.55, (1.0, 0.98, 0.95))
    add_area("FillLight", (-0.62, -0.35, 0.45), (0.0, 0.0, 0.11), 8.5, 0.65, (0.88, 0.94, 1.0))
    add_area("RimLight", (0.05, 0.65, 0.52), (0.0, 0.0, 0.11), 12.0, 0.55, (0.95, 0.97, 1.0))
    add_area("LowFill", (0.0, -0.68, 0.16), (0.0, 0.0, 0.10), 4.2, 0.50, (1.0, 0.99, 0.97))

    bpy.ops.mesh.primitive_plane_add(size=6.0, location=(0.0, 0.0, 0.0))
    floor = bpy.context.active_object
    floor.name = "StudioFloor"
    for c in list(floor.users_collection):
        c.objects.unlink(floor)
    col.objects.link(floor)
    assign_mat(floor, make_material("FloorMat", (0.34, 0.37, 0.42, 1.0), roughness=0.84))
    return floor


def set_camera_look_at(cam: bpy.types.Object, loc: tuple, target: tuple, lens: float = 52.0) -> None:
    cam.location = Vector(loc)
    cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = lens


def set_collection_visibility(active_cols: set[str]) -> None:
    for col in bpy.data.collections:
        vis = col.name in active_cols
        col.hide_render = not vis
        col.hide_viewport = not vis

    def _sync(lc):
        if lc.collection.name in bpy.data.collections:
            lc.exclude = lc.collection.name not in active_cols
        for ch in lc.children:
            _sync(ch)

    _sync(bpy.context.view_layer.layer_collection)
    bpy.context.view_layer.update()


def main() -> None:
    t0 = time.time()
    verify_only = "--verify-only" in sys.argv
    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    BLEND_PATH.parent.mkdir(parents=True, exist_ok=True)

    zmeta = json.loads(ZIPPO_MANIFEST.read_text(encoding="utf-8"))
    cs = zmeta["config_summary"]
    pcb_w = float(zmeta["pcb_width_mm"])
    z_mid = float(cs["bounds_mm"]["z_mid"])
    x_outer_min, x_outer_max = cs["bounds_mm"]["x_outer"]
    y_outer_min, y_outer_max = cs["bounds_mm"]["y_outer"]
    hinge_xy = tuple(cs["hinge_axis_xy"])
    latch_xy = tuple(cs["latch_pivot_xy"])

    clear_scene()
    col_raw = get_or_create_collection("RawAssembly")

    # --- 1. Import Z-Split Crown-Down Pebble Zippo & Hardware Parts ---
    z_names = [
        "zippo_body_front",
        "zippo_body_back",
        "zippo_lid_front",
        "zippo_lid_back",
        "zippo_latch_arm",
        "zippo_cable_drawer",
        "zippo_liner_body_front",
        "zippo_liner_body_back",
        "zippo_liner_lid_front",
        "zippo_liner_lid_back",
        "zippo_top_pad",
        "zippo_arch_rail",
        "comp_zippo_magnets_body",
        "comp_zippo_magnets_lid",
        "comp_zippo_magnets_latch",
        "comp_zippo_magnets_drawer",
        "comp_zippo_m3_hinge_hw",
        "comp_zippo_m3_latch_hw",
        "comp_zippo_tie_bolts_body",
        "comp_zippo_tie_bolts_lid",
        "comp_zippo_cables",
        "comp_zippo_hinge_pin_bot_asm",
        "comp_zippo_hinge_pin_top_asm",
        "comp_zippo_latch_pin_asm",
        "comp_encoder_tall_right",
        "comp_encoder_tall_left",
    ]
    inlay_names = [
        "zippo_body_front_inlay_c1",
        "zippo_body_front_inlay_c2",
        "zippo_lid_front_inlay_c1",
        "zippo_lid_front_inlay_c2",
        "zippo_body_back_inlay_c1",
        "zippo_body_back_inlay_c2",
        "zippo_lid_back_inlay_c1",
        "zippo_lid_back_inlay_c2",
        "zippo_cable_drawer_inlay_c1",
        "zippo_cable_drawer_inlay_c2",
    ]
    zraw: dict[str, bpy.types.Object] = {}
    for n in z_names:
        zraw[n] = import_stl(ZIPPO_COMP_DIR / f"{n}.stl", n, col_raw)
    for n in inlay_names:
        p_in = ZIPPO_COMP_DIR / f"{n}.stl"
        if p_in.exists():
            zraw[n] = import_stl(p_in, n, col_raw)

    # --- 2. Import Back-to-Back Stacked Sofle Keyboard Assembly ---
    s_files = {
        "top_r": "sofle_top_right.stl",
        "bot_r": "sofle_bottom_right.stl",
        "oem_r": "comp_keycaps_oem_rest_right.stl",
        "oled_r": "sofle_oled_cover_right.stl",
        "top_l": "sofle_top_left.stl",
        "bot_l": "sofle_bottom_left.stl",
        "oem_l": "comp_keycaps_oem_rest_left.stl",
        "oled_l": "sofle_oled_cover_left.stl",
    }
    sraw: dict[str, bpy.types.Object] = {}
    for k, fn in s_files.items():
        sraw[k] = import_stl(SOFLE_COMP_DIR / fn, f"sofle_{k}", col_raw)

    pivot_dock = Vector((pcb_w / 2.0 * SCALE, 0.0, z_mid * SCALE))
    dock_mat_left = (
        Matrix.Translation(pivot_dock)
        @ Matrix.Rotation(math.radians(180.0), 4, "Y")
        @ Matrix.Translation(-pivot_dock)
    )
    for k in ("top_l", "bot_l", "oem_l", "oled_l"):
        sraw[k].matrix_world = dock_mat_left @ sraw[k].matrix_world
    zraw["comp_encoder_tall_left"].matrix_world = dock_mat_left @ zraw["comp_encoder_tall_left"].matrix_world
    bpy.context.view_layer.update()

    body_shells = [zraw["zippo_body_front"], zraw["zippo_body_back"]]
    lid_shells = [zraw["zippo_lid_front"], zraw["zippo_lid_back"]]

    kb_shells_and_oem = [
        sraw["top_r"], sraw["bot_r"], sraw["oem_r"], sraw["oled_r"],
        sraw["top_l"], sraw["bot_l"], sraw["oem_l"], sraw["oled_l"],
    ]
    kb_oem_only = [sraw["oem_r"], sraw["oem_l"]]
    kb_tall_knobs = [zraw["comp_encoder_tall_right"], zraw["comp_encoder_tall_left"]]
    kb_all = kb_shells_and_oem + kb_tall_knobs

    body_liners_rail = [
        zraw["zippo_liner_body_front"],
        zraw["zippo_liner_body_back"],
        zraw["zippo_arch_rail"],
    ]
    lid_liners = [
        zraw["zippo_liner_lid_front"],
        zraw["zippo_liner_lid_back"],
        zraw["zippo_top_pad"],
    ]
    lid_rigid_and_liners = lid_shells + lid_liners + [
        zraw["comp_zippo_magnets_lid"],
        zraw["comp_zippo_m3_latch_hw"],
        zraw["comp_zippo_tie_bolts_lid"],
    ]
    body_static_all = body_shells + body_liners_rail

    print("\n======== BLENDER 5.2 FDM-OPTIMIZED Z-SPLIT PEBBLE ZIPPO (v3.3) VERIFICATION ========")
    checks: list[dict] = []

    bvh_body_f = build_world_bvh(zraw["zippo_body_front"])
    bvh_body_b = build_world_bvh(zraw["zippo_body_back"])
    bvh_lid_f = build_world_bvh(zraw["zippo_lid_front"])
    bvh_lid_b = build_world_bvh(zraw["zippo_lid_back"])
    bvh_body = build_world_bvh(body_shells)
    bvh_lid = build_world_bvh(lid_shells)
    bvh_latch = build_world_bvh(zraw["zippo_latch_arm"])
    bvh_drawer = build_world_bvh(zraw["zippo_cable_drawer"])
    bvh_body_liners = build_world_bvh([zraw["zippo_liner_body_front"], zraw["zippo_liner_body_back"]])
    bvh_lid_liners_all = build_world_bvh(lid_liners)
    bvh_body_static_all = build_world_bvh(body_static_all)
    bvh_lid_all = build_world_bvh(lid_rigid_and_liners)
    bvh_kb_shells_oem = build_world_bvh(kb_shells_and_oem)
    bvh_kb_oem = build_world_bvh(kb_oem_only)
    bvh_kb_knobs = build_world_bvh(kb_tall_knobs)
    bvh_kb_all = build_world_bvh(kb_all)

    # -------------------------------------------------------------------------
    # GROUP A: Z-Split Seam, Closed Static Fit & Future +2mm/half Thickening
    # -------------------------------------------------------------------------
    checks.append(run_check("Z-Split Body Join: Front vs Back (Tongue & Groove)", "A-ZSplit", bvh_body_f, bvh_body_b, 0.10))
    checks.append(run_check("Z-Split Lid Join: Front vs Back (Tongue & Groove)", "A-ZSplit", bvh_lid_f, bvh_lid_b, 0.10))
    checks.append(run_check("4x Body M3x16 Tie-Bolts+Nuts vs Body Front+Back", "A-ZSplit", build_world_bvh(zraw["comp_zippo_tie_bolts_body"]), bvh_body, 0.04))
    checks.append(run_check("2x Lid M3x16 Tie-Bolts+Nuts vs Lid Front+Back", "A-ZSplit", build_world_bvh(zraw["comp_zippo_tie_bolts_lid"]), bvh_lid, 0.04))

    checks.append(run_check("Closed Pebble Shell: Body vs Lid (Seam, Hinge & Lip)", "A-Closed", bvh_body, bvh_lid, 0.15))
    checks.append(run_check("Closed Latch: 90° Rigid Shear Hook vs Body Catch Lug", "A-Closed", bvh_latch, bvh_body, 0.20, "(zero-wear + mag lock)"))
    checks.append(run_check("Closed Latch: Latch Arm vs Lid Pivot Ears", "A-Closed", bvh_latch, bvh_lid, 0.30))
    checks.append(run_check("Closed Magnetic Cable Drawer vs Body Tunnel & Bulkhead", "A-Closed", bvh_drawer, bvh_body, 0.15, "(bottom +X slide + detent)"))
    checks.append(run_check("Body Full-Coverage TPU Liners vs Body Cavity", "A-Closed", bvh_body_liners, bvh_body, 0.05))
    checks.append(run_check("Lid TPU Liners & Top Pad vs Lid Cavity", "A-Closed", bvh_lid_liners_all, bvh_lid, 0.05))
    checks.append(run_check("Curved Top-Arch Guide Rail vs Body Cavity", "A-Closed", build_world_bvh(zraw["zippo_arch_rail"]), bvh_body, 0.05))

    checks.append(run_check("Stacked Sofle (Shells+OEM) vs Body+Bulkhead+Liners", "A-Fit", bvh_kb_shells_oem, bvh_body_static_all, 0.30))
    checks.append(run_check("Stacked Sofle (Shells+OEM) vs Closed Lid+Liners", "A-Fit", bvh_kb_shells_oem, bvh_lid_all, 1.00))
    checks.append(run_check("OEM Keycaps vs Body+Lid 8mm TPU Liners", "A-Fit", bvh_kb_oem, build_world_bvh([zraw["zippo_liner_body_front"], zraw["zippo_liner_body_back"], zraw["zippo_liner_lid_front"], zraw["zippo_liner_lid_back"]]), 1.50))
    checks.append(run_check("+8mm Tall Coaxial Knobs vs Closed Lid (Φ28 Pocket)", "A-Knobs", bvh_kb_knobs, bvh_lid_all, 1.50))
    checks.append(run_check("+8mm Tall Coaxial Knobs Clear of Lower Body", "A-Knobs", bvh_kb_knobs, bvh_body_static_all, 5.00, "(knobs stay in lid!)"))

    mat_fut_r = translate_mm(0.0, 0.0, +2.0)
    mat_fut_l = translate_mm(0.0, 0.0, -2.0)
    checks.append(run_check("Future +2mm/half OEM Keycaps (R) vs Liners", "A-Future", build_world_bvh(sraw["oem_r"], mat_fut_r), build_world_bvh([zraw["zippo_liner_body_front"], zraw["zippo_liner_lid_front"]]), 1.00, "(+4mm total shell)"))
    checks.append(run_check("Future +2mm/half OEM Keycaps (L) vs Liners", "A-Future", build_world_bvh(sraw["oem_l"], mat_fut_l), build_world_bvh([zraw["zippo_liner_body_back"], zraw["zippo_liner_lid_back"]]), 1.00, "(+4mm total shell)"))
    checks.append(run_check("Future +2mm/half +8mm Knob (R) vs Lid+Liners", "A-Future", build_world_bvh(zraw["comp_encoder_tall_right"], mat_fut_r), bvh_lid_all, 1.50, "(+4mm total shell)"))
    checks.append(run_check("Future +2mm/half +8mm Knob (L) vs Lid+Liners", "A-Future", build_world_bvh(zraw["comp_encoder_tall_left"], mat_fut_l), bvh_lid_all, 1.50, "(+4mm total shell)"))

    checks.append(run_check("10x Φ6x2 Body Magnets (6 Seam+2 Latch+2 Drawer) vs Body", "A-HW", build_world_bvh(zraw["comp_zippo_magnets_body"]), bvh_body, 0.05))
    checks.append(run_check("6x Φ6x2 Lid Magnets vs Lid Teardrop Pockets", "A-HW", build_world_bvh(zraw["comp_zippo_magnets_lid"]), bvh_lid, 0.05))
    checks.append(run_check("2x Φ6x2 Latch Arm Magnets vs Latch Teardrop Pockets", "A-HW", build_world_bvh(zraw["comp_zippo_magnets_latch"]), bvh_latch, 0.05))
    checks.append(run_check("2x Φ6x2 Cable Drawer Magnets vs Drawer Teardrop Pockets", "A-HW", build_world_bvh(zraw["comp_zippo_magnets_drawer"]), bvh_drawer, 0.05))
    checks.append(run_check("3x D4xL25-M3 Shoulder Bolts+Nuts vs Body+Lid+Latch", "A-HW", build_world_bvh([zraw["comp_zippo_m3_hinge_hw"], zraw["comp_zippo_m3_latch_hw"]]), build_world_bvh(body_shells + lid_shells + [zraw["zippo_latch_arm"]]), 0.04))
    checks.append(run_check("Printable D4->D3 Hinge Pins vs Lid K2/K4 Bores", "A-HW", build_world_bvh([zraw["comp_zippo_hinge_pin_bot_asm"], zraw["comp_zippo_hinge_pin_top_asm"]]), bvh_lid, 0.05, "(free pivot)"))
    checks.append(run_check("Printable D4->D3 Latch Pin vs Latch Arm Bore", "A-HW", build_world_bvh(zraw["comp_zippo_latch_pin_asm"]), bvh_latch, 0.05, "(free pivot)"))
    checks.append(run_check("Coiled Dual-Head USB-C Cable inside Magnetic Drawer", "A-Cables", build_world_bvh(zraw["comp_zippo_cables"]), bvh_drawer, 1.00))
    checks.append(run_check("Coiled Dual-Head USB-C Cable vs Closed Body Walls", "A-Cables", build_world_bvh(zraw["comp_zippo_cables"]), bvh_body, 1.00))

    # -------------------------------------------------------------------------
    # GROUP B: Zero-Wear Magnetic Draw Latch Full Opening Sweep (φ = 2°..120°!)
    #   Proves ZERO plastic scraping/wear from the very first degree of opening!
    # -------------------------------------------------------------------------
    for phi in (2.0, 5.0, 10.0, 15.0, 30.0, 60.0, 90.0, 120.0):
        mat_phi = rot_z_about_mm(latch_xy, phi)
        bvh_latch_rot = build_world_bvh(zraw["zippo_latch_arm"], mat_phi)
        checks.append(run_check(f"Zero-Wear Latch Open φ={phi:5.1f}° vs Lid Ears & Arch", "B-Latch", bvh_latch_rot, bvh_lid, 0.30))
        checks.append(run_check(f"Zero-Wear Latch Open φ={phi:5.1f}° vs Body Shear Lug", "B-Latch", bvh_latch_rot, bvh_body, 0.25))

    # -------------------------------------------------------------------------
    # GROUP C: Organic Pebble Zippo Lid Opening Sweep (θ = 2°..150°)
    # -------------------------------------------------------------------------
    mat_latch_open_rel = rot_z_about_mm(latch_xy, 110.0)
    for theta in (2.0, 5.0, 15.0, 30.0, 60.0, 90.0, 120.0, 150.0):
        mat_th = rot_z_about_mm(hinge_xy, theta)
        bvh_lid_rot = build_world_bvh(lid_rigid_and_liners, mat_th)
        checks.append(run_check(f"Lid Swing θ={theta:5.1f}° vs Body (Hinge/Lip/Curve)", "C-LidOpen", bvh_lid_rot, bvh_body, 0.15))
        checks.append(run_check(f"Lid Swing θ={theta:5.1f}° vs Stacked Sofle (+8mm Knobs)", "C-LidOpen", bvh_lid_rot, bvh_kb_all, 1.00))
        bvh_latch_ride = build_world_bvh(zraw["zippo_latch_arm"], mat_th @ mat_latch_open_rel)
        checks.append(run_check(f"Lid+OpenLatch θ={theta:5.1f}° vs Body", "C-LidOpen", bvh_latch_ride, bvh_body, 0.50))

    # -------------------------------------------------------------------------
    # GROUP D: Sword-in-Scabbard Linear Extraction along -X (Lid Open 140°)
    # -------------------------------------------------------------------------
    mat_lid_140 = rot_z_about_mm(hinge_xy, 140.0)
    bvh_open_lid_140 = build_world_bvh(lid_rigid_and_liners, mat_lid_140)
    for dx in (-25.0, -50.0, -75.0, -100.0, -130.0, -165.0):
        mat_dx = translate_mm(dx, 0.0, 0.0)
        bvh_kb_move = build_world_bvh(kb_shells_and_oem, mat_dx)
        bvh_knobs_move = build_world_bvh(kb_tall_knobs, mat_dx)
        checks.append(run_check(f"Extraction ΔX={dx:6.1f}mm: Sofle vs Curvy Body+Liners", "D-Extract", bvh_kb_move, bvh_body_static_all, 0.30))
        checks.append(run_check(f"Extraction ΔX={dx:6.1f}mm: +8mm Knobs Free in Air", "D-Extract", bvh_knobs_move, bvh_body_static_all, 5.00))
        checks.append(run_check(f"Extraction ΔX={dx:6.1f}mm: Full Sofle vs Open Lid 140°", "D-Extract", build_world_bvh(kb_all, mat_dx), bvh_open_lid_140, 2.00))

    # -------------------------------------------------------------------------
    # GROUP E: Bottom Independent Magnetic Cable Drawer Pull-Out Sweep (+X)
    #   Proves zero-wear drawer + coiled dual-head cable slide straight out
    #   while the case stays CLOSED with the keyboard inside!
    # -------------------------------------------------------------------------
    drawer_unit = [zraw["zippo_cable_drawer"], zraw["comp_zippo_magnets_drawer"], zraw["comp_zippo_cables"]]
    for ddx in (5.0, 15.0, 30.0, 45.0):
        bvh_dr_move = build_world_bvh(drawer_unit, translate_mm(+ddx, 0.0, 0.0))
        checks.append(run_check(f"Cable Drawer Pull-Out ΔX=+{ddx:4.1f}mm vs Closed Body", "E-Drawer", bvh_dr_move, bvh_body, 0.10, "(+X slide + detent)"))

    n_pass = sum(1 for c in checks if c["status"] == "PASS")
    n_fail = len(checks) - n_pass
    print(f"\n>>> FDM-OPTIMIZED Z-SPLIT PEBBLE ZIPPO SUMMARY: {n_pass}/{len(checks)} PASSED, {n_fail} FAILED ({time.time() - t0:.1f}s)")

    report_payload = {
        "passed": n_pass,
        "failed": n_fail,
        "total": len(checks),
        "config_summary": cs,
        "parts_overhang_audit": [
            {"name": p["name"], **p["overhang_audit"]} for p in zmeta["parts"]
        ],
        "checks": checks,
    }
    REPORT_JSON.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")

    md = [
        "# Sofle 3D 打印优化版（Z 对称平卧分体）曲面鹅卵石 Zippo 收纳壳 BVH 验证报告",
        "",
        "- **校验引擎**：Blender 5.2（`bmesh` + `BVHTree` 精确三角面穿透与最小净空扫描）+ `trimesh` FDM 悬垂角定量审计",
        f"- **总体结果**：**{n_pass} / {len(checks)} 项通过**（失败 {n_fail} 项）",
        f"- **外廓包络**：`{cs['outer_size_mm']['height_x']} × {cs['outer_size_mm']['width_y']} × {cs['outer_size_mm']['thick_z']} mm`（前后 Z 对称分体 + `<=33°` 幂函数鹅卵石弧面 + 连续止口唇边 + 6 颗背部隐藏沉头 `M3×16` 紧固螺丝 + 3 颗 `D4×L25-M3` 塞打螺丝）",
        "- **证据边界**：本报告为基于参数化 CAD 网格的离线几何、运动学与悬垂角审计，不等同于实物 FDM 打印公差、耗材收缩或真机装机手感验收。",
        "",
        "## 一、FDM 打印悬垂审计（Bambu X2D 实测打印姿态）",
        "",
        "| 零件 | 打印尺寸 (mm) | >45° 悬垂面积 (mm²) | 占表面积比 | >55° 悬垂面积 (mm²) | 备注 |",
        "| :--- | :--- | :---: | :---: | :---: | :--- |",
    ]
    for p in zmeta["parts"]:
        ov = p["overhang_audit"]
        md.append(
            f"| `{p['name']}` | `{p['print_size_mm']}` | {ov['gt45_mm2']:.1f} | {ov['gt45_pct']:.2f}% | {ov['gt55_mm2']:.1f} | {p['note']} |"
        )
    md.extend([
        "",
        "## 二、Blender 5.2 全量静态与运动学 BVH 校验明细",
        "",
        "| 分组 | 校验项 | 状态 | 穿透三角对 | 实测最小净空 (mm) | 要求下限 (mm) | 备注 |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :--- |",
    ])
    for c in checks:
        md.append(
            f"| {c['group']} | {c['check']} | **{c['status']}** | {c['overlap_tri_pairs']} | "
            f"{c['min_clearance_mm']:.3f} | {c['required_min_mm']:.2f} | {c['note']} |"
        )
    REPORT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")

    if verify_only:
        return

    # =========================================================================
    # STUDIO CYCLES MULTI-VIEW ENGINEERING & KINEMATIC RENDERING (6 VIEWS)
    # =========================================================================
    print("\n================ RENDERING 6 FDM-OPTIMIZED CURVY PEBBLE VIEWS ================")
    setup_render_engine(samples=44, res_x=1600, res_y=1000)
    col_studio = get_or_create_collection("Studio")
    setup_studio(col_studio)

    cam_data = bpy.data.cameras.new("MainCam")
    cam_obj = bpy.data.objects.new("MainCam", cam_data)
    col_studio.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj

    # Deep matte charcoal-slate shell so multi-color white keycaps, silk-gold PCB traces & orange accents POP!
    mat_body_f = make_material("PebbleBodyFront", (0.10, 0.12, 0.15, 1.0), roughness=0.34, metallic=0.14, coat_weight=0.22)
    mat_body_b = make_material("PebbleBodyBack", (0.08, 0.10, 0.13, 1.0), roughness=0.36, metallic=0.14, coat_weight=0.20)
    mat_lid_f = make_material("PebbleLidFront", (0.14, 0.17, 0.21, 1.0), roughness=0.30, metallic=0.18, coat_weight=0.26)
    mat_lid_b = make_material("PebbleLidBack", (0.11, 0.14, 0.18, 1.0), roughness=0.32, metallic=0.16, coat_weight=0.24)
    mat_xray = make_material("PebbleXrayMat", (0.76, 0.84, 0.92, 1.0), roughness=0.14, transmission=0.72, alpha=0.32)
    mat_latch = make_material("LatchAccentMat", (0.88, 0.34, 0.10, 1.0), roughness=0.28, metallic=0.08, coat_weight=0.32)
    mat_tpu = make_material("TpuLinerMat", (0.14, 0.56, 0.54, 1.0), roughness=0.60)
    mat_drawer = make_material("CableDrawerMat", (0.13, 0.25, 0.31, 1.0), roughness=0.32, metallic=0.16, coat_weight=0.28)
    mat_inlay_white = make_material("InlayWhiteMat", (0.93, 0.95, 0.97, 1.0), roughness=0.30, metallic=0.02, coat_weight=0.15)
    mat_inlay_copper = make_material("InlayCopperMat", (0.88, 0.66, 0.22, 1.0), roughness=0.20, metallic=0.88, coat_weight=0.20)
    mat_inlay_orange = make_material("InlayOrangeMat", (0.92, 0.35, 0.09, 1.0), roughness=0.28, metallic=0.05, coat_weight=0.25)
    mat_kb_top = make_material("KbShellMat", (0.70, 0.74, 0.78, 1.0), roughness=0.32, metallic=0.18)
    mat_kb_bot = make_material("KbBotMat", (0.88, 0.90, 0.94, 1.0), roughness=0.26)
    mat_keycap = make_material("KeycapMat", (0.95, 0.94, 0.91, 1.0), roughness=0.40)
    mat_knob = make_material("TallKnobMat", (0.84, 0.86, 0.90, 1.0), roughness=0.20, metallic=0.90)
    mat_mag = make_material("MagnetMat", (0.84, 0.86, 0.90, 1.0), roughness=0.16, metallic=0.95)
    mat_steel = make_material("SteelScrewMat", (0.78, 0.80, 0.84, 1.0), roughness=0.18, metallic=0.92)
    mat_cable = make_material("CableMat", (0.14, 0.16, 0.20, 1.0), roughness=0.62)
    mat_pin_print = make_material("PrintedPinMat", (0.90, 0.64, 0.16, 1.0), roughness=0.36)

    yc_box = 0.5 * (y_outer_min + y_outer_max)
    M_upright = Matrix((
        (0.0, -1.0, 0.0, yc_box * SCALE),
        (0.0, 0.0, 1.0, -z_mid * SCALE),
        (-1.0, 0.0, 0.0, x_outer_max * SCALE),
        (0.0, 0.0, 0.0, 1.0),
    ))

    def spawn_zippo_instance(
        col: bpy.types.Collection,
        prefix: str,
        world_offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
        world_rot_z_deg: float = 0.0,
        lid_angle_deg: float = 0.0,
        latch_angle_deg: float = 0.0,
        kb_extract_mm: float = 0.0,
        drawer_extract_mm: float = 0.0,
        xray_shell: bool = False,
        include_kb: bool = True,
        include_cables: bool = True,
        include_hw: bool = True,
        show_printed_pins: bool = False,
    ) -> dict[str, bpy.types.Object]:
        M_world = (
            Matrix.Translation(Vector(world_offset))
            @ Matrix.Rotation(math.radians(world_rot_z_deg), 4, "Z")
            @ M_upright
        )
        M_lid_asm = rot_z_about_mm(hinge_xy, lid_angle_deg)
        M_latch_asm = M_lid_asm @ rot_z_about_mm(latch_xy, latch_angle_deg)
        M_kb_asm = translate_mm(kb_extract_mm, 0.0, 0.0)
        M_drawer_asm = translate_mm(drawer_extract_mm, 0.0, 0.0)

        out_objs: dict[str, bpy.types.Object] = {}

        def _add(src_obj: bpy.types.Object, key: str, mat: bpy.types.Material, asm_m: Matrix | None = None, smooth: bool = False):
            d = duplicate_obj(src_obj, f"{prefix}_{key}", col)
            m = M_world @ (asm_m if asm_m is not None else Matrix.Identity(4))
            d.matrix_world = m @ src_obj.matrix_world
            assign_mat(d, mat)
            if smooth:
                for p in d.data.polygons:
                    p.use_smooth = True
                mod = d.modifiers.new(name="EdgeSplitSmooth", type="EDGE_SPLIT")
                mod.split_angle = math.radians(34.0)
            out_objs[key] = d

        _add(zraw["zippo_body_front"], "body_front", mat_xray if xray_shell else mat_body_f, smooth=True)
        _add(zraw["zippo_body_back"], "body_back", mat_xray if xray_shell else mat_body_b, smooth=True)
        _add(zraw["zippo_lid_front"], "lid_front", mat_xray if xray_shell else mat_lid_f, M_lid_asm, smooth=True)
        _add(zraw["zippo_lid_back"], "lid_back", mat_xray if xray_shell else mat_lid_b, M_lid_asm, smooth=True)
        _add(zraw["zippo_latch_arm"], "latch", mat_latch, M_latch_asm)
        _add(zraw["zippo_cable_drawer"], "drawer", mat_drawer, M_drawer_asm, smooth=True)
        if not xray_shell:
            for k_in, mat_in, asm_in in (
                ("zippo_body_front_inlay_c1", mat_inlay_white, None),
                ("zippo_body_front_inlay_c2", mat_inlay_orange, None),
                ("zippo_lid_front_inlay_c1", mat_inlay_white, M_lid_asm),
                ("zippo_lid_front_inlay_c2", mat_inlay_orange, M_lid_asm),
                ("zippo_body_back_inlay_c1", mat_inlay_copper, None),
                ("zippo_body_back_inlay_c2", mat_inlay_white, None),
                ("zippo_lid_back_inlay_c1", mat_inlay_copper, M_lid_asm),
                ("zippo_lid_back_inlay_c2", mat_inlay_white, M_lid_asm),
                ("zippo_cable_drawer_inlay_c1", mat_inlay_white, M_drawer_asm),
                ("zippo_cable_drawer_inlay_c2", mat_inlay_orange, M_drawer_asm),
            ):
                if k_in in zraw:
                    _add(zraw[k_in], k_in, mat_in, asm_in)
        for k in ("zippo_liner_body_front", "zippo_liner_body_back", "zippo_arch_rail"):
            _add(zraw[k], k, mat_tpu)
        for k in ("zippo_liner_lid_front", "zippo_liner_lid_back", "zippo_top_pad"):
            _add(zraw[k], k, mat_tpu, M_lid_asm)
        if include_hw:
            _add(zraw["comp_zippo_magnets_body"], "mag_body", mat_mag)
            _add(zraw["comp_zippo_magnets_lid"], "mag_lid", mat_mag, M_lid_asm)
            _add(zraw["comp_zippo_magnets_latch"], "mag_latch", mat_mag, M_latch_asm)
            _add(zraw["comp_zippo_magnets_drawer"], "mag_drawer", mat_mag, M_drawer_asm)
            _add(zraw["comp_zippo_tie_bolts_body"], "tie_body", mat_steel)
            _add(zraw["comp_zippo_tie_bolts_lid"], "tie_lid", mat_steel, M_lid_asm)
            if show_printed_pins:
                _add(zraw["comp_zippo_hinge_pin_bot_asm"], "pin_hb", mat_pin_print)
                _add(zraw["comp_zippo_hinge_pin_top_asm"], "pin_ht", mat_pin_print)
                _add(zraw["comp_zippo_latch_pin_asm"], "pin_l", mat_pin_print, M_lid_asm)
            else:
                _add(zraw["comp_zippo_m3_hinge_hw"], "m3_hinge", mat_steel)
                _add(zraw["comp_zippo_m3_latch_hw"], "m3_latch", mat_steel, M_lid_asm)
        if include_cables:
            _add(zraw["comp_zippo_cables"], "cables", mat_cable, M_drawer_asm)
        if include_kb:
            for k in ("top_r", "top_l"):
                _add(sraw[k], k, mat_kb_top, M_kb_asm)
            for k in ("bot_r", "bot_l"):
                _add(sraw[k], k, mat_kb_bot, M_kb_asm)
            for k in ("oem_r", "oem_l"):
                _add(sraw[k], k, mat_keycap, M_kb_asm)
            _add(zraw["comp_encoder_tall_right"], "knob_r", mat_knob, M_kb_asm)
            _add(zraw["comp_encoder_tall_left"], "knob_l", mat_knob, M_kb_asm)
        return out_objs

    def render_view(col_name: str, filename: str, cam_loc: tuple, cam_target: tuple, lens: float = 52.0) -> None:
        set_collection_visibility({"Studio", col_name})
        set_camera_look_at(cam_obj, cam_loc, cam_target, lens=lens)
        out_path = RENDER_DIR / filename
        bpy.context.scene.render.filepath = str(out_path)
        bpy.ops.render.render(write_still=True)
        print(f"  [RENDER] Saved {out_path.name}")

    # View 1: Closed Multi-Color Hero (Left: Front +Z 1:1 Keycaps Line Art | Right: Back -Z 1:1 Silk-Gold PCB X-Ray!)
    col_v1 = get_or_create_collection("V1_ClosedHero")
    spawn_zippo_instance(col_v1, "v1_latch", (-0.125, 0.0, 0.0), world_rot_z_deg=156.0)  # +Z front 1:1 keycap lines!
    spawn_zippo_instance(col_v1, "v1_hinge", (+0.125, 0.0, 0.0), world_rot_z_deg=-24.0)  # -Z back 1:1 gold PCB X-ray!
    render_view("V1_ClosedHero", "01_zippo_closed_hero.png", (0.0, -0.74, 0.24), (0.0, 0.0, 0.106), lens=54.0)

    # View 2: 3-State Open Kinematics Sequence (0° Closed | 50° Opening | 140° Full Open)
    col_v2 = get_or_create_collection("V2_OpenKinematics")
    spawn_zippo_instance(col_v2, "v2_0", (-0.25, 0.0, 0.0), world_rot_z_deg=16.0, lid_angle_deg=0.0, latch_angle_deg=0.0)
    spawn_zippo_instance(col_v2, "v2_50", (-0.01, 0.0, 0.0), world_rot_z_deg=12.0, lid_angle_deg=50.0, latch_angle_deg=110.0)
    spawn_zippo_instance(col_v2, "v2_140", (+0.23, 0.0, 0.0), world_rot_z_deg=12.0, lid_angle_deg=140.0, latch_angle_deg=110.0)
    render_view("V2_OpenKinematics", "02_zippo_open_kinematics.png", (0.02, -1.14, 0.42), (0.02, 0.0, 0.135), lens=46.0)

    # View 3: Extraction X-Ray (ΔX = -75 mm, Lid 140°)
    col_v3 = get_or_create_collection("V3_ExtractionXray")
    spawn_zippo_instance(col_v3, "v3_solid", (-0.17, 0.0, 0.0), world_rot_z_deg=16.0, lid_angle_deg=140.0, latch_angle_deg=110.0, kb_extract_mm=-75.0, xray_shell=False)
    spawn_zippo_instance(col_v3, "v3_xray", (+0.15, 0.0, 0.0), world_rot_z_deg=16.0, lid_angle_deg=140.0, latch_angle_deg=110.0, kb_extract_mm=-75.0, xray_shell=True)
    render_view("V3_ExtractionXray", "03_zippo_extraction_xray.png", (0.03, -1.04, 0.38), (0.03, 0.0, 0.155), lens=48.0)

    # View 4: Dual Cutaway (Vertical Knob/Cable Slice + Horizontal Dome/Seam Slice)
    col_v4 = get_or_create_collection("V4_Cutaway")
    objs_v4a = spawn_zippo_instance(col_v4, "v4_vert", (-0.125, 0.0, 0.0), world_rot_z_deg=-90.0)
    bpy.context.view_layer.update()
    cut_y_knob = -(yc_box - 42.25) * SCALE
    for k, o in objs_v4a.items():
        if k not in ("knob_r", "knob_l"):
            add_bisect_cutaway(o, Vector((-0.125, cut_y_knob, 0.0)), Vector((0.0, 1.0, 0.0)), clear_inner=True)
    objs_v4b = spawn_zippo_instance(col_v4, "v4_horiz", (+0.125, 0.0, 0.0), world_rot_z_deg=12.0)
    bpy.context.view_layer.update()
    cut_z_mid = (x_outer_max - 95.0) * SCALE
    for k, o in objs_v4b.items():
        add_bisect_cutaway(o, Vector((0.125, 0.0, cut_z_mid)), Vector((0.0, 0.0, 1.0)), clear_inner=False)
    render_view("V4_Cutaway", "04_zippo_cutaway_knobs_cables.png", (0.0, -0.62, 0.36), (0.0, 0.0, 0.098), lens=52.0)

    # View 5: Hinge & Latch Detail Close-Up (D4xL25-M3 Shoulder Bolts + Z-Split Seam + Ramps)
    col_v5 = get_or_create_collection("V5_HingeLatchDetail")
    spawn_zippo_instance(col_v5, "v5_hinge", (-0.115, 0.0, 0.0), world_rot_z_deg=-44.0, lid_angle_deg=25.0, xray_shell=True, include_kb=False, include_cables=False, show_printed_pins=False)
    spawn_zippo_instance(col_v5, "v5_latch", (+0.115, 0.0, 0.0), world_rot_z_deg=44.0, lid_angle_deg=0.0, xray_shell=False, include_kb=False, include_cables=False, show_printed_pins=False)
    g_latch = duplicate_obj(zraw["zippo_latch_arm"], "v5_latch_ghost_115", col_v5)
    M_v5_r = Matrix.Translation(Vector((0.115, 0.0, 0.0))) @ Matrix.Rotation(math.radians(44.0), 4, "Z") @ M_upright
    g_latch.matrix_world = M_v5_r @ rot_z_about_mm(latch_xy, 115.0) @ zraw["zippo_latch_arm"].matrix_world
    assign_mat(g_latch, make_material("GhostLatchMat", (0.95, 0.55, 0.20, 1.0), roughness=0.2, transmission=0.65, alpha=0.45))
    render_view("V5_HingeLatchDetail", "05_zippo_hinge_latch_detail.png", (0.0, -0.50, 0.25), (0.0, 0.0, 0.145), lens=60.0)

    # View 6: Full Exploded 3/4 Z-Split Clamshell BOM Assembly (shows all 4 crown-down halves!)
    col_v6 = get_or_create_collection("V6_Exploded")
    ex = spawn_zippo_instance(col_v6, "v6", (0.0, 0.0, 0.0), world_rot_z_deg=26.0, include_kb=True, include_cables=True, show_printed_pins=False)
    offsets = {
        "body_front": (-0.032, +0.070, 0.0),
        "zippo_body_front_inlay_c1": (-0.032, +0.070, 0.0),
        "zippo_body_front_inlay_c2": (-0.032, +0.070, 0.0),
        "body_back": (+0.032, -0.070, 0.0),
        "zippo_body_back_inlay_c1": (+0.032, -0.070, 0.0),
        "zippo_body_back_inlay_c2": (+0.032, -0.070, 0.0),
        "tie_body": (+0.056, -0.122, 0.0),
        "lid_front": (-0.032, +0.070, +0.125),
        "zippo_lid_front_inlay_c1": (-0.032, +0.070, +0.125),
        "zippo_lid_front_inlay_c2": (-0.032, +0.070, +0.125),
        "lid_back": (+0.032, -0.070, +0.125),
        "zippo_lid_back_inlay_c1": (+0.032, -0.070, +0.125),
        "zippo_lid_back_inlay_c2": (+0.032, -0.070, +0.125),
        "tie_lid": (+0.056, -0.122, +0.125),
        "zippo_liner_lid_front": (-0.062, +0.135, +0.125),
        "zippo_liner_lid_back": (+0.062, -0.135, +0.125),
        "zippo_top_pad": (0.0, 0.0, +0.195),
        "mag_lid": (0.0, 0.0, +0.088),
        "latch": (-0.115, 0.0, +0.125),
        "mag_latch": (-0.100, 0.0, +0.125),
        "m3_latch": (-0.140, -0.045, +0.125),
        "zippo_liner_body_front": (-0.062, +0.135, 0.0),
        "zippo_liner_body_back": (+0.062, -0.135, 0.0),
        "zippo_arch_rail": (-0.105, 0.0, +0.062),
        "drawer": (-0.165, 0.0, +0.015),
        "zippo_cable_drawer_inlay_c1": (-0.165, 0.0, +0.015),
        "zippo_cable_drawer_inlay_c2": (-0.165, 0.0, +0.015),
        "mag_drawer": (-0.135, 0.0, +0.032),
        "cables": (-0.165, +0.055, +0.025),
        "m3_hinge": (+0.110, 0.0, +0.015),
        "mag_body": (0.0, 0.0, +0.025),
        "top_r": (+0.235, -0.020, +0.120),
        "bot_r": (+0.235, -0.020, +0.120),
        "oem_r": (+0.235, -0.020, +0.120),
        "knob_r": (+0.235, -0.020, +0.120),
        "top_l": (+0.235, -0.020, +0.120),
        "bot_l": (+0.235, -0.020, +0.120),
        "oem_l": (+0.235, -0.020, +0.120),
        "knob_l": (+0.235, -0.020, +0.120),
    }
    for k, dv in offsets.items():
        if k in ex:
            ex[k].matrix_world = Matrix.Translation(Vector(dv)) @ ex[k].matrix_world
    render_view("V6_Exploded", "06_zippo_exploded_bom.png", (+0.38, -1.16, 0.48), (0.02, 0.0, 0.165), lens=44.0)

    # View 7: Interior Bowl Close-Up Showing All 6 Side-Inserted Captive M3 Hex Nut Traps!
    col_v7 = get_or_create_collection("V7_CaptiveNutTraps")
    # Place body_front (left) and lid_front (right) flat crown-down (open interior bowl facing +Z up!)
    # Mirror-flip world_Z so Z_mid (-12.80) faces straight UP (+Z_world = +49.7mm above bed!)
    def _spawn_bowl(key_shell: str, key_bolts: str, shift_x: float, cx_ref: float, cy_ref: float):
        # Crown-down: rotate 180° around X so +Z_cad (outer crown) rests on floor Z=0, Z_mid faces UP!
        M_cd = (
            Matrix.Translation(Vector((shift_x, 0.0, 0.0)))
            @ Matrix.Translation(Vector((-cx_ref * SCALE, cy_ref * SCALE, (z_mid + cs["outer_size_mm"]["thick_z"] * 0.5) * SCALE)))
            @ Matrix.Rotation(math.radians(180.0), 4, "X")
        )
        sh_obj = duplicate_obj(zraw[key_shell], f"v7_{key_shell}", col_v7)
        sh_obj.matrix_world = M_cd @ zraw[key_shell].matrix_world
        assign_mat(sh_obj, mat_body_f if "body" in key_shell else mat_lid_f)
        for p in sh_obj.data.polygons:
            p.use_smooth = True
        mod = sh_obj.modifiers.new(name="EdgeSplitSmooth", type="EDGE_SPLIT")
        mod.split_angle = math.radians(34.0)

        # Show only the captive M3 hex nuts seated inside the 6 side-entry slots (clip away back screw shafts!)
        hw_obj = duplicate_obj(zraw[key_bolts], f"v7_{key_bolts}", col_v7)
        hw_obj.matrix_world = M_cd @ zraw[key_bolts].matrix_world
        assign_mat(hw_obj, mat_latch)  # warm gold/copper contrast so nuts pop inside slate shell!
        bpy.context.view_layer.update()
        # Keep only geometry inside front half (below Z_mid plane -> Z_world < 49.7mm)
        z_cut_world = (cs["outer_size_mm"]["thick_z"] * 0.5 - 0.15) * SCALE
        add_bisect_cutaway(hw_obj, Vector((shift_x, 0.0, z_cut_world)), Vector((0.0, 0.0, 1.0)), clear_inner=False)

    _spawn_bowl("zippo_body_front", "comp_zippo_tie_bolts_body", -0.070, 108.0, 56.0)
    _spawn_bowl("zippo_lid_front", "comp_zippo_tie_bolts_lid", +0.095, 10.0, 56.0)
    render_view("V7_CaptiveNutTraps", "07_zippo_captive_nut_traps.png", (0.01, -0.26, 0.36), (0.01, 0.0, 0.025), lens=50.0)

    # View 9: Bottom Independent Magnetic Cable Drawer Detail (Left: Closed Flush + Thumb Scoop | Right: Pulled Out +34mm w/ Dual-Head Cable!)
    col_v9 = get_or_create_collection("V9_CableDrawerDetail")
    M_tilt_bottom = (
        Matrix.Translation(Vector((0.0, 0.0, 0.088)))
        @ Matrix.Rotation(math.radians(-62.0), 4, "X")
    )
    objs_v9_l = spawn_zippo_instance(col_v9, "v9_closed", (0.0, 0.0, 0.0), world_rot_z_deg=20.0, drawer_extract_mm=0.0, include_kb=False)
    for o in objs_v9_l.values():
        o.matrix_world = Matrix.Translation(Vector((-0.115, 0.0, 0.0))) @ M_tilt_bottom @ o.matrix_world
    objs_v9_r = spawn_zippo_instance(col_v9, "v9_open", (0.0, 0.0, 0.0), world_rot_z_deg=165.0, drawer_extract_mm=34.0, include_kb=False)
    for o in objs_v9_r.values():
        o.matrix_world = Matrix.Translation(Vector((+0.115, 0.0, 0.0))) @ M_tilt_bottom @ o.matrix_world
    render_view("V9_CableDrawerDetail", "09_zippo_cable_drawer_detail.png", (0.0, -0.54, 0.24), (0.0, 0.0, 0.078), lens=54.0)

    set_collection_visibility({"Studio", "V2_OpenKinematics"})
    bpy.ops.wm.save_as_mainfile(filepath=str(BLEND_PATH))
    print(f"\nSaved FDM-optimized Z-split Blender project to {BLEND_PATH} (total {time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()
