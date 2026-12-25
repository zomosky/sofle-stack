#!/usr/bin/env python3
"""Blender 5.2 automated Dual-Axis kinematic BVH interference verification (56 checks)
& 7-view Cycles studio renderer (including 3-panel hardware-joints closeup triptych)
for Butterfly v4 Ultra-Slim (9.00 mm Folded, Pure M2 + Solid Stepped-Journal D-Pins).

Run headless:
    blender --background --factory-startup --python scripts/blender_verify_butterfly.py
    blender --background --factory-startup --python scripts/blender_verify_butterfly.py -- --verify-only
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree


ROOT = Path(__file__).resolve().parent.parent
SOFLE_COMP_DIR = ROOT / "out" / "components"
BF_COMP_DIR = ROOT / "out" / "stand_butterfly" / "components"
BF_MANIFEST = ROOT / "out" / "stand_butterfly" / "butterfly_manifest.json"
RENDER_DIR = ROOT / "renders" / "stand_butterfly"
BLEND_PATH = ROOT / "blender" / "butterfly_stand_assembly.blend"
REPORT_MD = ROOT / "out" / "stand_butterfly" / "butterfly_interference_report.md"
REPORT_JSON = ROOT / "out" / "stand_butterfly" / "butterfly_interference_report.json"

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
    roughness: float = 0.34,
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


def rot_y_about_mm(px_mm: float, pz_mm: float, deg: float) -> Matrix:
    p = Vector((px_mm * SCALE, 0.0, pz_mm * SCALE))
    return Matrix.Translation(p) @ Matrix.Rotation(math.radians(deg), 4, "Y") @ Matrix.Translation(-p)


def rot_x_about_mm(py_mm: float, pz_mm: float, deg: float) -> Matrix:
    p = Vector((0.0, py_mm * SCALE, pz_mm * SCALE))
    return Matrix.Translation(p) @ Matrix.Rotation(math.radians(deg), 4, "X") @ Matrix.Translation(-p)


def tilt_foot_matrix(bay_side: str, edge: str, deploy_deg: float, manifest: dict) -> Matrix:
    tb = manifest["tilt_bays"]
    z_piv = manifest["tilt_pivot_z"]
    inset = tb["pivot_inset"]
    cy = sum(tb["front_y"]) / 2.0 if edge == "front" else sum(tb["rear_y"]) / 2.0
    if bay_side == "inner":
        xp = tb["inner_x"][0] + inset
        return Matrix.Translation(Vector((xp * SCALE, cy * SCALE, z_piv * SCALE))) @ Matrix.Rotation(math.radians(deploy_deg), 4, "Y")
    else:
        xp = tb["outer_x"][1] - inset
        m_flip = Matrix.Rotation(math.pi, 4, "Z")
        m_dep = Matrix.Rotation(math.radians(-deploy_deg), 4, "Y")
        return Matrix.Translation(Vector((xp * SCALE, cy * SCALE, z_piv * SCALE))) @ m_dep @ m_flip


def build_bvh(
    objs: list[bpy.types.Object] | bpy.types.Object,
    extra_matrix: Matrix | None = None,
) -> tuple[BVHTree, list[Vector], list[tuple[Vector, Vector, Vector]]]:
    if not isinstance(objs, list):
        objs = [objs]
    bm = bmesh.new()
    for obj in objs:
        bm_tmp = bmesh.new()
        bm_tmp.from_mesh(obj.data)
        mat = obj.matrix_world if extra_matrix is None else (extra_matrix @ obj.matrix_world)
        bm_tmp.transform(mat)
        verts_map = [bm.verts.new(v.co) for v in bm_tmp.verts]
        for f in bm_tmp.faces:
            try:
                bm.faces.new([verts_map[v.index] for v in f.verts])
            except ValueError:
                pass
        bm_tmp.free()
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    verts = [v.co.copy() for v in bm.verts]
    tris = [(f.verts[0].co.copy(), f.verts[1].co.copy(), f.verts[2].co.copy()) for f in bm.faces]
    tree = BVHTree.FromBMesh(bm)
    bm.free()
    return tree, verts, tris


def check_pair(
    label: str,
    objs_a: list[bpy.types.Object] | bpy.types.Object,
    objs_b: list[bpy.types.Object] | bpy.types.Object,
    mat_a: Matrix | None = None,
    mat_b: Matrix | None = None,
    allow_touch_mm: float = 0.0,
) -> dict:
    tree_a, verts_a, tris_a = build_bvh(objs_a, mat_a)
    tree_b, verts_b, tris_b = build_bvh(objs_b, mat_b)
    overlaps = tree_a.overlap(tree_b)
    n_ov = len(overlaps)
    if n_ov == 0:
        min_d = float("inf")
        step_a = max(1, len(verts_a) // 1600)
        for v in verts_a[::step_a]:
            _, _, _, d = tree_b.find_nearest(v)
            if d is not None and d < min_d:
                min_d = d
        step_b = max(1, len(verts_b) // 1600)
        for v in verts_b[::step_b]:
            _, _, _, d = tree_a.find_nearest(v)
            if d is not None and d < min_d:
                min_d = d
        clearance_mm = round(min_d / SCALE, 3) if min_d < 1e9 else 999.0
        return {
            "check": label,
            "status": "PASS",
            "overlap_tri_pairs": 0,
            "min_clearance_mm": clearance_mm,
        }
    if allow_touch_mm > 0.0:
        max_pen = 0.0
        # Sample dense barycentric & edge points across every overlapping triangle pair
        ov_a = {i for i, _ in overlaps}
        ov_b = {j for _, j in overlaps}
        sample_pts_a: list[Vector] = []
        for idx in ov_a:
            p0, p1, p2 = tris_a[idx]
            for u in (0.0, 0.25, 0.5, 0.75, 1.0):
                for v in (0.0, 0.25, 0.5, 0.75, 1.0):
                    if u + v <= 1.001:
                        w = max(0.0, 1.0 - u - v)
                        sample_pts_a.append(p0 * w + p1 * u + p2 * v)
        for p in sample_pts_a:
            loc, norm, _, _ = tree_b.find_nearest(p)
            if loc is not None and norm is not None:
                signed = (p - loc).dot(norm)
                if signed < 0.0 and -signed > max_pen:
                    max_pen = -signed
        sample_pts_b: list[Vector] = []
        for idx in ov_b:
            p0, p1, p2 = tris_b[idx]
            for u in (0.0, 0.25, 0.5, 0.75, 1.0):
                for v in (0.0, 0.25, 0.5, 0.75, 1.0):
                    if u + v <= 1.001:
                        w = max(0.0, 1.0 - u - v)
                        sample_pts_b.append(p0 * w + p1 * u + p2 * v)
        for p in sample_pts_b:
            loc, norm, _, _ = tree_a.find_nearest(p)
            if loc is not None and norm is not None:
                signed = (p - loc).dot(norm)
                if signed < 0.0 and -signed > max_pen:
                    max_pen = -signed
        pen_mm = round(max_pen / SCALE, 3)
        return {
            "check": label,
            "status": "PASS" if pen_mm <= allow_touch_mm else "FAIL",
            "overlap_tri_pairs": n_ov,
            "max_penetration_mm": pen_mm,
            "allow_touch_mm": allow_touch_mm,
        }
    return {
        "check": label,
        "status": "FAIL",
        "overlap_tri_pairs": n_ov,
        "min_clearance_mm": -1.0,
    }


def setup_studio(scene: bpy.types.Scene, floor_z_mm: float = -23.70) -> None:
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 48
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 1600
    scene.render.resolution_y = 1000
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items] else "Filmic"
    scene.view_settings.look = "AgX - Medium High Contrast" if scene.view_settings.view_transform == "AgX" else "None"
    scene.view_settings.exposure = -0.15

    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.52, 0.56, 0.62, 1.0)
        bg.inputs["Strength"].default_value = 0.35

    col_lights = get_or_create_collection("StudioLights")
    bpy.ops.mesh.primitive_plane_add(size=6.0, location=(0.0, 0.0, floor_z_mm * SCALE))
    floor = bpy.context.active_object
    floor.name = "StudioFloor"
    for c in list(floor.users_collection):
        c.objects.unlink(floor)
    col_lights.objects.link(floor)
    assign_mat(floor, make_material("FloorMat", (0.62, 0.65, 0.70, 1.0), roughness=0.55))

    lights = [
        ("KeyLight", "AREA", (0.45, -0.42, 0.55), 14.0, 0.50, (1.0, 0.97, 0.93)),
        ("FillLight", "AREA", (-0.52, -0.28, 0.40), 6.5, 0.65, (0.86, 0.92, 1.0)),
        ("RimLight", "AREA", (0.10, 0.55, 0.38), 9.5, 0.45, (0.94, 0.97, 1.0)),
    ]
    for name, ltype, loc, energy, size, col in lights:
        ldata = bpy.data.lights.new(name=name, type=ltype)
        ldata.energy = energy
        ldata.color = col
        ldata.size = size
        lobj = bpy.data.objects.new(name=name, object_data=ldata)
        lobj.location = loc
        direction = Vector((0.08, 0.06, 0.0)) - Vector(loc)
        lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        col_lights.objects.link(lobj)

    cam_data = bpy.data.cameras.new("StudioCam")
    cam_data.lens = 50.0
    cam_data.clip_start = 0.002
    cam_data.clip_end = 50.0
    cam_obj = bpy.data.objects.new("StudioCam", cam_data)
    col_lights.objects.link(cam_obj)
    scene.camera = cam_obj


def aim_camera(cam: bpy.types.Object, loc, target, lens: float = 50.0) -> None:
    cam.data.lens = lens
    cam.location = Vector(loc)
    direction = Vector(target) - Vector(loc)
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def set_collection_visible(col: bpy.types.Collection, visible: bool) -> None:
    col.hide_viewport = not visible
    col.hide_render = not visible


def add_posed_copy(
    src_obj: bpy.types.Object,
    name: str,
    col: bpy.types.Collection,
    mat_world: Matrix,
    material: bpy.types.Material | None = None,
) -> bpy.types.Object:
    dup = duplicate_obj(src_obj, name, col)
    dup.matrix_world = mat_world
    if material is not None:
        assign_mat(dup, material)
    return dup


def add_section_cut_copy(
    src_obj: bpy.types.Object,
    name: str,
    col: bpy.types.Collection,
    mat_world: Matrix,
    cut_y_mm: float,
    keep_side: str = "gt",
    material: bpy.types.Material | None = None,
) -> bpy.types.Object:
    dup = duplicate_obj(src_obj, name, col)
    dup.matrix_world = mat_world
    if material is not None:
        assign_mat(dup, material)
    bm = bmesh.new()
    bm.from_mesh(dup.data)
    bm.transform(mat_world)
    plane_co = Vector((0.0, cut_y_mm * SCALE, 0.0))
    plane_no = Vector((0.0, 1.0 if keep_side == "gt" else -1.0, 0.0))
    geom_all = bm.verts[:] + bm.edges[:] + bm.faces[:]
    res = bmesh.ops.bisect_plane(
        bm,
        geom=geom_all,
        plane_co=plane_co,
        plane_no=plane_no,
        clear_inner=True,
        clear_outer=False,
    )
    cut_edges = [e for e in res["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
    if cut_edges:
        try:
            bmesh.ops.contextual_create(bm, geom=cut_edges)
        except Exception:
            pass
    bm.to_mesh(dup.data)
    bm.free()
    dup.matrix_world = Matrix.Identity(4)
    dup.data.update()
    return dup


def add_box_clipped_copy(
    src_obj: bpy.types.Object,
    name: str,
    col: bpy.types.Collection,
    mat_world: Matrix,
    clip_planes: list[tuple[Vector, Vector]],
    material: bpy.types.Material | None = None,
) -> bpy.types.Object:
    """Duplicate, transform, and clip cleanly against a list of (point_mm, inward_keep_normal) planes."""
    dup = duplicate_obj(src_obj, name, col)
    bm = bmesh.new()
    bm.from_mesh(dup.data)
    bm.transform(mat_world)
    for pt_mm, normal in clip_planes:
        geom_all = bm.verts[:] + bm.edges[:] + bm.faces[:]
        res = bmesh.ops.bisect_plane(
            bm,
            geom=geom_all,
            plane_co=pt_mm * SCALE,
            plane_no=normal.normalized(),
            clear_inner=True,
            clear_outer=False,
        )
        cut_edges = [e for e in res["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
        if cut_edges:
            try:
                bmesh.ops.contextual_create(bm, geom=cut_edges)
            except Exception:
                pass
    bm.to_mesh(dup.data)
    bm.free()
    dup.matrix_world = Matrix.Identity(4)
    dup.data.update()
    if material is not None:
        assign_mat(dup, material)
    return dup


def make_m2_screw_obj(name: str, col: bpy.types.Collection, shaft_len_mm: float, mat: bpy.types.Material) -> bpy.types.Object:
    """Standalone DIN 912 M2 socket-head cap screw aligned along +Y (head Y=[-2.0..0], shaft Y=[0..L])."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    # Socket cap head (OD 3.8 mm, H 2.0 mm)
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=32, radius1=1.90 * SCALE, radius2=1.90 * SCALE, depth=2.00 * SCALE)
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2.0, 3, "X"))
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0.0, -1.00 * SCALE, 0.0))
    # Hex socket recess illusion ring (darkened bevel visual) + M2 shaft (OD 2.0 mm)
    bm_s = bmesh.new()
    bmesh.ops.create_cone(bm_s, cap_ends=True, cap_tris=False, segments=24, radius1=0.98 * SCALE, radius2=0.98 * SCALE, depth=shaft_len_mm * SCALE)
    bmesh.ops.rotate(bm_s, verts=bm_s.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2.0, 3, "X"))
    bmesh.ops.translate(bm_s, verts=bm_s.verts, vec=(0.0, (shaft_len_mm / 2.0) * SCALE, 0.0))
    # Merge shaft into bm
    vmap = [bm.verts.new(v.co) for v in bm_s.verts]
    for f in bm_s.faces:
        bm.faces.new([vmap[v.index] for v in f.verts])
    bm_s.free()
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    col.objects.link(obj)
    assign_mat(obj, mat)
    return obj


def make_m2_nut_obj(name: str, col: bpy.types.Collection, mat: bpy.types.Material, rot_deg: float = 30.0) -> bpy.types.Object:
    """Standalone DIN 934 M2 hex nut (S=4.0 mm, m=1.60 mm) centered at origin, axis along Y."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    r_c = (4.00 / math.sqrt(3.0)) * SCALE
    # 6-sided prism along Z then rotated to Y (rot_deg=30: vertical flats along ±X; rot_deg=0: horizontal flats!)
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=6, radius1=r_c, radius2=r_c, depth=1.60 * SCALE)
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.radians(rot_deg), 3, "Z"))
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2.0, 3, "X"))
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    col.objects.link(obj)
    assign_mat(obj, mat)
    return obj


def stitch_horizontal_pngs(panel_paths: list[Path], out_path: Path, divider_px: int = 8) -> None:
    """Stitch equal-height PNG panels side-by-side with crisp thin dividers using Blender image API."""
    imgs = [bpy.data.images.load(str(p)) for p in panel_paths]
    h = imgs[0].size[1]
    ws = [im.size[0] for im in imgs]
    tot_w = sum(ws) + divider_px * (len(imgs) - 1)
    canvas = np.ones((h, tot_w, 4), dtype=np.float32)
    canvas[:, :, 0:3] = 0.88  # crisp soft-gray divider line

    x_cur = 0
    for im, w in zip(imgs, ws):
        arr = np.array(im.pixels[:], dtype=np.float32).reshape((h, w, 4))
        canvas[:, x_cur:x_cur + w, :] = arr
        x_cur += w + divider_px

    out_img = bpy.data.images.new("StitchedTriptych", width=tot_w, height=h, alpha=True)
    out_img.pixels.foreach_set(canvas.ravel())
    out_img.filepath_raw = str(out_path)
    out_img.file_format = "PNG"
    out_img.save()
    bpy.data.images.remove(out_img)
    for im in imgs:
        bpy.data.images.remove(im)


def main() -> None:
    t0 = time.time()
    verify_only = "--verify-only" in sys.argv
    shot08_only = "--shot08-only" in sys.argv
    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    BLEND_PATH.parent.mkdir(parents=True, exist_ok=True)

    manifest = json.loads(BF_MANIFEST.read_text(encoding="utf-8"))
    xh, zh = manifest["hinge_axis_xz"]
    kp_x, kp_z = manifest["kickstand_pivot_xz"]
    ks_yf, ks_yr = manifest["kickstand_seats_y"]
    w_pcb = manifest["pcb_width_mm"]
    z_kb_bot = manifest["kb_bottom_outer_z"]
    k1_y0 = manifest["hinge_knuckle_y_ranges"][0][1]
    ny0, ny1 = manifest["hinge_nut_y_range"]
    z_feet_tip = manifest["base_z_range"][0] - 1.90  # -23.70 mm

    clear_scene()
    scene = bpy.context.scene
    col_src = get_or_create_collection("MasterParts")

    # Import real Sofle v4.5 keyboard parts
    kb_top_r = import_stl(SOFLE_COMP_DIR / "sofle_top_right.stl", "kb_top_r", col_src)
    kb_bot_r = import_stl(SOFLE_COMP_DIR / "sofle_bottom_right.stl", "kb_bot_r", col_src)
    kb_bot_l = import_stl(SOFLE_COMP_DIR / "sofle_bottom_left.stl", "kb_bot_l", col_src)
    kb_feet_r = import_stl(SOFLE_COMP_DIR / "comp_feet_right.stl", "kb_feet_r", col_src)
    kb_feet_l = import_stl(SOFLE_COMP_DIR / "comp_feet_left.stl", "kb_feet_l", col_src)
    kb_keycaps_r = import_stl(SOFLE_COMP_DIR / "comp_keycaps_cherry_rest_right.stl", "kb_keycaps_r", col_src)
    kb_knob_r = import_stl(SOFLE_COMP_DIR / "comp_encoder_right.stl", "kb_knob_r", col_src)

    # Import Butterfly v4 Ultra-Slim parts + printable D-pins + virtual M2 hardware
    cr_r = import_stl(BF_COMP_DIR / "butterfly_cradle_right.stl", "bf_cr_r", col_src)
    cr_l = import_stl(BF_COMP_DIR / "butterfly_cradle_left.stl", "bf_cr_l", col_src)
    base_r = import_stl(BF_COMP_DIR / "butterfly_base_right.stl", "bf_base_r", col_src)
    base_l = import_stl(BF_COMP_DIR / "butterfly_base_left.stl", "bf_base_l", col_src)
    ks = import_stl(BF_COMP_DIR / "butterfly_kickstand.stl", "bf_ks", col_src)
    t_tall = import_stl(BF_COMP_DIR / "butterfly_tilt_foot_tall.stl", "bf_t_tall", col_src)
    t_short = import_stl(BF_COMP_DIR / "butterfly_tilt_foot_short.stl", "bf_t_short", col_src)
    pin_main = import_stl(BF_COMP_DIR / "butterfly_pin_main_hinge.stl", "bf_pin_main", col_src)
    pin_ks = import_stl(BF_COMP_DIR / "butterfly_pin_kickstand.stl", "bf_pin_ks", col_src)
    pin_tilt = import_stl(BF_COMP_DIR / "butterfly_pin_tilt_foot.stl", "bf_pin_tilt", col_src)

    v_cmags_r = import_stl(BF_COMP_DIR / "virt_bf_cradle_mags_right.stl", "v_cmags_r", col_src)
    v_cmags_l = import_stl(BF_COMP_DIR / "virt_bf_cradle_mags_left.stl", "v_cmags_l", col_src)
    v_bmags_r = import_stl(BF_COMP_DIR / "virt_bf_base_mags_right.stl", "v_bmags_r", col_src)
    v_bfeet_r = import_stl(BF_COMP_DIR / "virt_bf_base_feet_right.stl", "v_bfeet_r", col_src)
    v_hm2_r = import_stl(BF_COMP_DIR / "virt_bf_hinge_m2_right.stl", "v_hm2_r", col_src)
    v_ksm2_r = import_stl(BF_COMP_DIR / "virt_bf_kickstand_m2_right.stl", "v_ksm2_r", col_src)
    v_tm2_r = import_stl(BF_COMP_DIR / "virt_bf_tilt_m2_right.stl", "v_tm2_r", col_src)

    def _make_y_cylinder_obj(name: str, cx_mm: float, y0_mm: float, y1_mm: float, cz_mm: float, r_mm: float) -> bpy.types.Object:
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cone(
            bm,
            cap_ends=True,
            cap_tris=False,
            segments=24,
            radius1=r_mm * SCALE,
            radius2=r_mm * SCALE,
            depth=abs(y1_mm - y0_mm) * SCALE,
        )
        bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.pi / 2.0, 3, "X"))
        bmesh.ops.translate(bm, verts=bm.verts, vec=(cx_mm * SCALE, ((y0_mm + y1_mm) / 2.0) * SCALE, cz_mm * SCALE))
        bm.to_mesh(me)
        bm.free()
        obj = bpy.data.objects.new(name, me)
        col_src.objects.link(obj)
        return obj

    runway_hinge = _make_y_cylinder_obj("v_runway_hinge", xh, 0.0, k1_y0 - 0.1, zh, 2.2)
    runway_ks_front = _make_y_cylinder_obj("v_runway_ks_f", kp_x, 0.0, ks_yf - 0.1, kp_z, 2.2)
    runway_ks_rear = _make_y_cylinder_obj("v_runway_ks_r", kp_x, ks_yr + 0.1, 130.0, kp_z, 2.2)

    # Pose matrices for Printable D-Pins in assembled position (head thickness = 2.00 mm along +Y from 0..2)
    # Pin local frame: head Y=[0..2.0], shaft Y=[2.0..2.0+L] -> so seated against y_face along +Y translates Y by (y_face - 2.05)
    m_pin_main = Matrix.Translation(Vector((xh * SCALE, (k1_y0 - 2.05) * SCALE, zh * SCALE)))
    m_pin_ks_f = Matrix.Translation(Vector((kp_x * SCALE, (ks_yf - 2.05) * SCALE, kp_z * SCALE)))
    m_pin_ks_r = Matrix.Translation(Vector((kp_x * SCALE, (ks_yr + 2.05) * SCALE, kp_z * SCALE))) @ Matrix.Rotation(math.pi, 4, "Z")

    tb = manifest["tilt_bays"]
    z_piv = manifest["tilt_pivot_z"]
    pw_out = tb["wall_outer_y"]
    xp_in = tb["inner_x"][0] + tb["pivot_inset"]
    xp_out = tb["outer_x"][1] - tb["pivot_inset"]
    m_pin_tilt_fi = Matrix.Translation(Vector((xp_in * SCALE, (tb["front_y"][0] - pw_out - 2.05) * SCALE, z_piv * SCALE)))
    m_pin_tilt_fo = Matrix.Translation(Vector((xp_out * SCALE, (tb["front_y"][0] - pw_out - 2.05) * SCALE, z_piv * SCALE)))
    m_pin_tilt_ri = Matrix.Translation(Vector((xp_in * SCALE, (tb["rear_y"][1] + pw_out + 2.05) * SCALE, z_piv * SCALE))) @ Matrix.Rotation(math.pi, 4, "Z")
    m_pin_tilt_ro = Matrix.Translation(Vector((xp_out * SCALE, (tb["rear_y"][1] + pw_out + 2.05) * SCALE, z_piv * SCALE))) @ Matrix.Rotation(math.pi, 4, "Z")

    # =========================================================================
    # PHASE 1: AUTOMATED DUAL-AXIS BVH KINEMATIC VERIFICATION (56 CHECKS!)
    # =========================================================================
    print("=== Running Blender 5.2 Butterfly v4 Ultra-Slim BVH Verification (56 Checks) ===")
    results: list[dict] = []
    m_eps_z = Matrix.Translation(Vector((0.0, 0.0, 0.02 * SCALE)))

    # 1. Static seated, bidirectional catch-lips & corner silicone feet clearance
    results.append(check_pair("01_KB_Right_Shell_and_Feet_vs_ButterflyV4_Cradle_R", [kb_bot_r, kb_feet_r], cr_r, mat_a=m_eps_z))
    results.append(check_pair("02_KB_Left_Shell_and_Feet_vs_ButterflyV4_Cradle_L", [kb_bot_l, kb_feet_l], cr_l, mat_a=m_eps_z))
    results.append(check_pair("03_KB_Right_SiliconeFeet_Clearance_vs_Cradle_R", kb_feet_r, cr_r))
    results.append(check_pair("04_KB_Left_SiliconeFeet_Clearance_vs_Cradle_L", kb_feet_l, cr_l))
    results.append(check_pair("05_Folded_ButterflyV4_Cradle_R_vs_Base_R", cr_r, base_r, mat_a=m_eps_z))
    results.append(check_pair("06_Folded_ButterflyV4_Kickstand_vs_Cradle_R", ks, cr_r))
    results.append(check_pair("07_Folded_ButterflyV4_Kickstand_vs_Base_R", ks, base_r))

    # 1b. Hardware verification (BOTH Metal M2 Screw Mode AND Printable Solid D-Pin Mode + Runways!)
    results.append(check_pair("08a_MainHinge_M2x25_and_Nut_vs_ButterflyV4_Assembly", v_hm2_r, [cr_r, base_r]))
    results.append(check_pair("08b_MainHinge_ScrewRunway_Clear_Y0_to_39", runway_hinge, [cr_r, base_r]))
    results.append(check_pair("08c_Kickstand_2xM2x16_and_Nuts_vs_Assembly", v_ksm2_r, [cr_r, ks, base_r]))
    results.append(check_pair("08d_Kickstand_ExteriorEntry_BothSides_Clear", [runway_ks_front, runway_ks_rear], [cr_r, base_r]))
    # Build folded tilt feet posed copies in a temporary check collection for Tilt M2 & D-Pin checks
    col_chk = get_or_create_collection("TmpCheck")
    folded_feet_objs = []
    for edge in ("front", "rear"):
        for side in ("inner", "outer"):
            mf = tilt_foot_matrix(side, edge, 0.0, manifest)
            folded_feet_objs.append(add_posed_copy(t_tall, f"chk_tt_{edge}_{side}", col_chk, mf))
            folded_feet_objs.append(add_posed_copy(t_short, f"chk_ts_{edge}_{side}", col_chk, mf))
    results.append(check_pair("08e_TiltPods_4xM2x16_vs_Base_and_FoldedFeet", v_tm2_r, [base_r] + folded_feet_objs))
    # All 7 printable D-pins for right half seated simultaneously
    dpins_objs = [
        add_posed_copy(pin_main, "chk_dp_main", col_chk, m_pin_main),
        add_posed_copy(pin_ks, "chk_dp_ksf", col_chk, m_pin_ks_f),
        add_posed_copy(pin_ks, "chk_dp_ksr", col_chk, m_pin_ks_r),
        add_posed_copy(pin_tilt, "chk_dp_tfi", col_chk, m_pin_tilt_fi),
        add_posed_copy(pin_tilt, "chk_dp_tfo", col_chk, m_pin_tilt_fo),
        add_posed_copy(pin_tilt, "chk_dp_tri", col_chk, m_pin_tilt_ri),
        add_posed_copy(pin_tilt, "chk_dp_tro", col_chk, m_pin_tilt_ro),
    ]
    results.append(check_pair("08f_All_Solid_Stepped_DPins_vs_Full_Assembly", dpins_objs, [cr_r, base_r, ks] + folded_feet_objs))
    set_collection_visible(col_chk, False)

    # 2. Top-to-Top Magnetic Docking (4-way opposed-stagger catch-lips interlocking!)
    m_dock_left = rot_y_about_mm(w_pcb / 2.0, z_kb_bot, 180.0)
    results.append(check_pair("09_TopToTop_Dock_CradleR_vs_CradleL_Interlock", cr_r, cr_l, mat_b=m_eps_z @ m_dock_left))
    results.append(check_pair("10_TopToTop_Dock_BaseR_vs_BaseL", base_r, base_l, mat_b=m_dock_left))

    # 3. Full 5-Angle Deep-Hook Undercut Tenting Sweep (8/13/17/21/25 deg)
    def _ks_matrix(ang_deg: float) -> Matrix:
        info = next(n for n in manifest["ratchet_notches"] if abs(n["angle_deg"] - ang_deg) < 0.1)
        dx_p = (info["pivot_x"] - kp_x) * SCALE
        dz_p = (info["pivot_z"] - kp_z) * SCALE
        p_new = Vector((info["pivot_x"] * SCALE, 0.0, info["pivot_z"] * SCALE))
        return (
            Matrix.Translation(p_new)
            @ Matrix.Rotation(math.radians(info["leg_world_rot_y_deg"]), 4, "Y")
            @ Matrix.Translation(-p_new)
            @ Matrix.Translation(Vector((dx_p, 0.0, dz_p)))
        )

    for info in manifest["ratchet_notches"]:
        ang = info["angle_deg"]
        m_cr = rot_y_about_mm(xh, zh, ang)
        m_ks = _ks_matrix(ang)
        tag = f"Tent_{int(ang):02d}deg"
        results.append(check_pair(f"11_{tag}_KB_and_Cradle_vs_DualBase", [kb_bot_r, kb_top_r, kb_feet_r, cr_r], base_r, mat_a=m_cr))
        results.append(check_pair(f"12_{tag}_Kickstand_vs_Cradle", ks, cr_r, mat_a=m_ks, mat_b=m_cr))
        results.append(check_pair(f"13_{tag}_Kickstand_Seat_vs_TwinRails", ks, base_r, mat_a=m_ks, allow_touch_mm=0.12))

    # 4. ALL 24 Dual-Axis Embedded 2-Stage Flip Tilt Foot Checks (Front & Rear, Inner & Outer!)
    dep = tb["deploy_angle_deg"]
    for edge in ("front", "rear"):
        for side in ("inner", "outer"):
            m_fold = tilt_foot_matrix(side, edge, 0.0, manifest)
            m_dep = tilt_foot_matrix(side, edge, dep, manifest)
            results.append(check_pair(f"14_TiltPod_{edge}_{side}_Folded_Feet_vs_Base", [t_tall, t_short], base_r, mat_a=m_fold))
            results.append(check_pair(f"15_TiltPod_{edge}_{side}_Folded_Short_vs_Tall", t_short, t_tall, mat_a=m_fold, mat_b=m_fold))
            results.append(check_pair(f"16_TiltPod_{edge}_{side}_Folded_Feet_vs_Cradle", [t_tall, t_short], cr_r, mat_a=m_fold))
            results.append(check_pair(f"17_TiltPod_{edge}_{side}_Deployed95_Short_vs_Base", t_short, base_r, mat_a=m_dep, allow_touch_mm=0.15))
            results.append(check_pair(f"18_TiltPod_{edge}_{side}_Deployed95_Tall_vs_Base", t_tall, base_r, mat_a=m_dep, allow_touch_mm=0.15))
            results.append(check_pair(f"19_TiltPod_{edge}_{side}_Deployed95_Short_vs_FoldedTall", t_short, t_tall, mat_a=m_dep, mat_b=m_fold))

    # 5. Functional Engagement Verification in Exact 3D Triangle-Triangle BVH:
    #    a) 48° over-center heel cam MUST positively engage Base stop wall (+0.10..0.22 mm snap);
    #    b) 100° over-rotation MUST positively engage Base hard-stop wall (cannot collapse past 95°!).
    m_cam48 = tilt_foot_matrix("inner", "front", 48.0, manifest)
    r_cam48 = check_pair("20_TiltPod_OverCenterCam_48deg_Engaged", t_tall, base_r, mat_a=m_cam48, allow_touch_mm=0.25)
    cam_pen = r_cam48.get("max_penetration_mm", 0.0)
    r_cam48["status"] = "PASS" if (r_cam48["overlap_tri_pairs"] > 0 and 0.08 <= cam_pen <= 0.22) else "FAIL"
    results.append(r_cam48)

    m_stop100 = tilt_foot_matrix("inner", "front", 100.0, manifest)
    r_stop100 = check_pair("21_TiltPod_HardStop_100deg_Engaged", t_tall, base_r, mat_a=m_stop100, allow_touch_mm=1.0)
    stop_pen = r_stop100.get("max_penetration_mm", 0.0)
    r_stop100["status"] = "PASS" if (r_stop100["overlap_tri_pairs"] > 0 and stop_pen >= 0.05) else "FAIL"
    results.append(r_stop100)

    n_pass = sum(1 for r in results if r["status"] == "PASS")
    n_tot = len(results)
    for r in results:
        extra = f"clear={r['min_clearance_mm']}mm" if "min_clearance_mm" in r else f"pen={r.get('max_penetration_mm')}mm (allow {r.get('allow_touch_mm')})"
        print(f"  [{r['status']}] {r['check']:54s} ov={r['overlap_tri_pairs']:4d}  {extra}")
    print(f"=== Butterfly v4 Ultra-Slim BVH Summary: {n_pass}/{n_tot} PASS ===")

    REPORT_JSON.write_text(json.dumps({"version": "v4.0 Ultra-Slim", "passed": n_pass, "total": n_tot, "checks": results}, indent=2), encoding="utf-8")
    md_lines = [
        f"# Sofle v4.5 Butterfly v4 Ultra-Slim（9.0 mm 超薄纯 M2 双轴骨架）BVH 干涉验证报告（{n_pass}/{n_tot} PASS）",
        "",
        "| 校验项 | 状态 | 重叠三角面 | 最小净空 / 接触量 |",
        "| :--- | :---: | :---: | :---: |",
    ]
    for r in results:
        val = f"{r['min_clearance_mm']:.3f} mm" if "min_clearance_mm" in r else f"接触 {r.get('max_penetration_mm', 0):.3f} mm (≤{r.get('allow_touch_mm')})"
        md_lines.append(f"| `{r['check']}` | **{r['status']}** | {r['overlap_tri_pairs']} | {val} |")
    REPORT_MD.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    if verify_only:
        print(f"Verify-only finished in {time.time() - t0:.1f}s.")
        sys.exit(0 if n_pass == n_tot else 1)

    # =========================================================================
    # PHASE 2: 7-VIEW INDUSTRIAL DESIGN STUDIO CYCLES RENDERS
    # =========================================================================
    setup_studio(scene, floor_z_mm=z_feet_tip)
    cam = scene.camera
    set_collection_visible(col_src, False)

    mat_kb_top = make_material("KB_Top_Silver", (0.74, 0.77, 0.81, 1.0), roughness=0.28, metallic=0.18)
    mat_kb_bot = make_material("KB_Bot_Frost", (0.86, 0.90, 0.94, 1.0), roughness=0.20, transmission=0.58)
    mat_keycap = make_material("Keycap_White", (0.93, 0.93, 0.91, 1.0), roughness=0.38)
    mat_knob = make_material("Knob_Dark", (0.14, 0.15, 0.17, 1.0), roughness=0.24, metallic=0.85)
    mat_bf_cradle = make_material("BF_Cradle_Titanium", (0.17, 0.19, 0.22, 1.0), roughness=0.32, metallic=0.12, coat_weight=0.18)
    mat_bf_base = make_material("BF_Base_Gunmetal", (0.28, 0.31, 0.36, 1.0), roughness=0.34, metallic=0.10)
    mat_bf_kick = make_material("BF_Kick_AeroOrange", (0.90, 0.42, 0.12, 1.0), roughness=0.30, coat_weight=0.15)
    mat_tilt_tall = make_material("Tilt_Tall_Coral", (0.84, 0.28, 0.22, 1.0), roughness=0.32)
    mat_tilt_short = make_material("Tilt_Short_Gold", (0.92, 0.72, 0.20, 1.0), roughness=0.32)
    mat_dpin = make_material("DPin_CyanTeal", (0.10, 0.68, 0.76, 1.0), roughness=0.26, coat_weight=0.18)
    mat_bf_xray = make_material("BF_XRay", (0.32, 0.48, 0.62, 1.0), roughness=0.18, transmission=0.66, alpha=0.42)
    mat_mag = make_material("Magnet_Nickel", (0.80, 0.82, 0.86, 1.0), roughness=0.14, metallic=0.95)
    mat_foot = make_material("Silicone_Foot", (0.18, 0.72, 0.74, 1.0), roughness=0.45)
    mat_steel = make_material("M2_Steel", (0.72, 0.74, 0.78, 1.0), roughness=0.18, metallic=0.94)
    mat_brass_nut = make_material("M2_Nut_WarmSteel", (0.82, 0.72, 0.44, 1.0), roughness=0.22, metallic=0.92)

    def place_bf(col, prefix, tent_deg, tilt_mode, world_offset, with_kb=True, xray=False):
        m_cr_loc = rot_y_about_mm(xh, zh, tent_deg) if tent_deg > 0.1 else Matrix.Identity(4)
        m_ks_loc = _ks_matrix(tent_deg) if tent_deg > 0.1 else Matrix.Identity(4)
        m_pitch = Matrix.Identity(4)
        if tilt_mode in ("neg5", "neg10"):
            m_pitch = rot_x_about_mm(88.0, z_feet_tip, -5.0 if tilt_mode == "neg5" else -10.0)
        elif tilt_mode in ("pos5", "pos10"):
            m_pitch = rot_x_about_mm(25.5, z_feet_tip, +5.0 if tilt_mode == "pos5" else +10.0)
        m_base = world_offset @ m_pitch
        add_posed_copy(base_r, f"{prefix}_base", col, m_base, mat_bf_xray if xray else mat_bf_base)
        add_posed_copy(v_bfeet_r, f"{prefix}_bfeet", col, m_base, mat_foot)
        add_posed_copy(v_hm2_r, f"{prefix}_hm2", col, m_base, mat_steel)
        add_posed_copy(v_tm2_r, f"{prefix}_tm2", col, m_base, mat_steel)
        add_posed_copy(v_bmags_r, f"{prefix}_bmag", col, m_base, mat_mag)
        for edge in ("front", "rear"):
            d_s = dep if ((edge == "front" and tilt_mode == "neg5") or (edge == "rear" and tilt_mode == "pos5")) else 0.0
            d_t = dep if ((edge == "front" and tilt_mode == "neg10") or (edge == "rear" and tilt_mode == "pos10")) else 0.0
            for side in ("inner", "outer"):
                add_posed_copy(t_tall, f"{prefix}_tt_{edge}_{side}", col, m_base @ tilt_foot_matrix(side, edge, d_t, manifest), mat_tilt_tall)
                add_posed_copy(t_short, f"{prefix}_ts_{edge}_{side}", col, m_base @ tilt_foot_matrix(side, edge, d_s, manifest), mat_tilt_short)
        m_cr = m_base @ m_cr_loc
        add_posed_copy(cr_r, f"{prefix}_cr", col, m_cr, mat_bf_xray if xray else mat_bf_cradle)
        add_posed_copy(v_cmags_r, f"{prefix}_cmag", col, m_cr, mat_mag)
        add_posed_copy(ks, f"{prefix}_ks", col, m_base @ m_ks_loc, mat_bf_kick)
        if with_kb:
            add_posed_copy(kb_bot_r, f"{prefix}_kb_bot", col, m_cr, mat_kb_bot)
            add_posed_copy(kb_top_r, f"{prefix}_kb_top", col, m_cr, mat_kb_top)
            add_posed_copy(kb_keycaps_r, f"{prefix}_kb_caps", col, m_cr, mat_keycap)
            add_posed_copy(kb_knob_r, f"{prefix}_kb_knob", col, m_cr, mat_knob)
            add_posed_copy(kb_feet_r, f"{prefix}_kb_feet", col, m_cr, mat_foot)

    def render_shot(col_name: str, filename: str, cam_loc, cam_target, lens=46.0, res=(1600, 1000), samples=48) -> Path:
        scene.render.resolution_x = res[0]
        scene.render.resolution_y = res[1]
        scene.cycles.samples = samples
        for c in bpy.data.collections:
            if c.name.startswith("Shot_"):
                set_collection_visible(c, c.name == col_name)
        aim_camera(cam, cam_loc, cam_target, lens=lens)
        out_p = RENDER_DIR / filename
        scene.render.filepath = str(out_p)
        bpy.ops.render.render(write_still=True)
        print(f"  Rendered {filename}")
        return out_p

    if not shot08_only:
        # --- SHOT 01: Hero Dual-Axis Butterfly v4 Ultra-Slim ---
        c1 = get_or_create_collection("Shot_01_Hero")
        place_bf(c1, "hero_kb", 17.0, "neg10", Matrix.Translation(Vector((-0.105, 0.0, 0.0))), with_kb=True)
        place_bf(c1, "hero_bare", 17.0, "neg10", Matrix.Translation(Vector((0.105, 0.0, 0.0))), with_kb=False)
        render_shot("Shot_01_Hero", "01_hero_butterfly_floating_kb.png", (0.04, -0.44, 0.21), (0.075, 0.055, 0.015), lens=45.0)

        # --- SHOT 02: Sculpture & Structural Showcase ---
        c2 = get_or_create_collection("Shot_02_Sculpture")
        z_cr_drop = (z_feet_tip - manifest["cradle_z_range"][0]) * SCALE
        m_l = Matrix.Translation(Vector((-0.165, 0.0, z_cr_drop)))
        add_posed_copy(cr_r, "sc_cr", c2, m_l, mat_bf_cradle)
        add_posed_copy(v_cmags_r, "sc_cmag", c2, m_l, mat_mag)
        m_m = Matrix.Translation(Vector((0.0, 0.0, z_cr_drop)))
        add_posed_copy(cr_r, "sc_mid_cr", c2, m_m, mat_bf_cradle)
        add_posed_copy(v_cmags_r, "sc_mid_mag", c2, m_m, mat_mag)
        add_posed_copy(kb_bot_r, "sc_mid_kb", c2, m_m @ Matrix.Translation(Vector((0.0, 0.0, 0.014))), mat_kb_bot)
        add_posed_copy(kb_feet_r, "sc_mid_ft", c2, m_m @ Matrix.Translation(Vector((0.0, 0.0, 0.014))), mat_foot)
        m_r = Matrix.Translation(Vector((0.165, 0.0, 0.0)))
        add_posed_copy(base_r, "sc_base", c2, m_r, mat_bf_base)
        add_posed_copy(v_bfeet_r, "sc_bft", c2, m_r, mat_foot)
        add_posed_copy(v_bmags_r, "sc_bmg", c2, m_r, mat_mag)
        for edge in ("front", "rear"):
            for side in ("inner", "outer"):
                add_posed_copy(t_tall, f"sc_tt_{edge}_{side}", c2, m_r @ tilt_foot_matrix(side, edge, 0.0, manifest), mat_tilt_tall)
                add_posed_copy(t_short, f"sc_ts_{edge}_{side}", c2, m_r @ tilt_foot_matrix(side, edge, 0.0, manifest), mat_tilt_short)
        render_shot("Shot_02_Sculpture", "02_butterfly_top_and_bottom_sculpture.png", (0.075, -0.39, 0.47), (0.075, 0.055, -0.012), lens=40.0)

        # --- SHOT 03: Dual-Axis Modes Showcase (8° flat | 17° + -10° Neg Tilt | 25° + +10° Pos Tilt) ---
        c3 = get_or_create_collection("Shot_03_Angles")
        place_bf(c3, "m1", 8.0, "flat", Matrix.Translation(Vector((-0.18, 0.0, 0.0))), with_kb=False)
        place_bf(c3, "m2", 17.0, "neg10", Matrix.Translation(Vector((0.0, 0.0, 0.0))), with_kb=False)
        place_bf(c3, "m3", 25.0, "pos10", Matrix.Translation(Vector((0.18, 0.0, 0.0))), with_kb=False)
        render_shot("Shot_03_Angles", "03_butterfly_angles_10_20_35.png", (0.04, -0.56, 0.21), (0.070, 0.055, 0.008), lens=40.0)

        # --- SHOT 04: Ultra-Slim 9.0 mm Folded + 18.0 mm Top-to-Top Docked Interlocking Pair ---
        c4 = get_or_create_collection("Shot_04_Docking")
        place_bf(c4, "fold1", 0.0, "flat", Matrix.Translation(Vector((-0.17, 0.0, 0.0))), with_kb=False)
        m_mid = Matrix.Translation(Vector((0.0, 0.0, 0.0)))
        add_posed_copy(base_r, "dk_br", c4, m_mid, mat_bf_base)
        add_posed_copy(cr_r, "dk_cr", c4, m_mid, mat_bf_cradle)
        add_posed_copy(ks, "dk_ksr", c4, m_mid, mat_bf_kick)
        add_posed_copy(v_cmags_r, "dk_mr", c4, m_mid, mat_mag)
        add_posed_copy(v_bfeet_r, "dk_fr", c4, m_mid, mat_foot)
        for edge in ("front", "rear"):
            for side in ("inner", "outer"):
                add_posed_copy(t_tall, f"dk_tt_{edge}_{side}", c4, m_mid @ tilt_foot_matrix(side, edge, 0.0, manifest), mat_tilt_tall)
                add_posed_copy(t_short, f"dk_ts_{edge}_{side}", c4, m_mid @ tilt_foot_matrix(side, edge, 0.0, manifest), mat_tilt_short)
        add_posed_copy(base_l, "dk_bl", c4, m_mid @ m_dock_left, mat_bf_base)
        add_posed_copy(cr_l, "dk_cl", c4, m_mid @ m_dock_left, mat_bf_cradle)
        add_posed_copy(v_cmags_l, "dk_ml", c4, m_mid @ m_dock_left, mat_mag)
        m_xr = Matrix.Translation(Vector((0.17, 0.0, 0.0)))
        add_posed_copy(base_r, "xr_br", c4, m_xr, mat_bf_xray)
        add_posed_copy(cr_r, "xr_cr", c4, m_xr, mat_bf_xray)
        add_posed_copy(ks, "xr_ksr", c4, m_xr, mat_bf_kick)
        add_posed_copy(v_cmags_r, "xr_mr", c4, m_xr, mat_mag)
        add_posed_copy(base_l, "xr_bl", c4, m_xr @ m_dock_left, mat_bf_xray)
        add_posed_copy(cr_l, "xr_cl", c4, m_xr @ m_dock_left, mat_bf_xray)
        add_posed_copy(v_cmags_l, "xr_ml", c4, m_xr @ m_dock_left, mat_mag)
        render_shot("Shot_04_Docking", "04_butterfly_folded_and_docking.png", (0.075, -0.52, 0.19), (0.075, 0.055, -0.011), lens=42.0)

        # --- SHOT 06: Butterfly v4 Full Exploded Assembly ---
        c6 = get_or_create_collection("Shot_06_Exploded")
        z_lift = 0.028
        m_ex_b = Matrix.Translation(Vector((0.0, 0.0, z_lift)))
        m_ex_k = Matrix.Translation(Vector((0.0, 0.0, z_lift + 0.022)))
        m_ex_c = Matrix.Translation(Vector((0.0, 0.0, z_lift + 0.044)))
        m_ex_kb = Matrix.Translation(Vector((0.0, 0.0, z_lift + 0.086)))
        add_posed_copy(base_r, "ex_base", c6, m_ex_b, mat_bf_base)
        add_posed_copy(v_bfeet_r, "ex_bfeet", c6, m_ex_b, mat_foot)
        add_posed_copy(v_bmags_r, "ex_bmag", c6, m_ex_b, mat_mag)
        add_posed_copy(v_tm2_r, "ex_tm2", c6, m_ex_b @ Matrix.Translation(Vector((0.0, -0.008, 0.0))), mat_steel)
        for edge in ("front", "rear"):
            for side in ("inner", "outer"):
                add_posed_copy(t_tall, f"ex_tt_{edge}_{side}", c6, m_ex_b @ Matrix.Translation(Vector((0.0, 0.0, -0.013))) @ tilt_foot_matrix(side, edge, 0.0, manifest), mat_tilt_tall)
                add_posed_copy(t_short, f"ex_ts_{edge}_{side}", c6, m_ex_b @ Matrix.Translation(Vector((0.0, 0.0, -0.023))) @ tilt_foot_matrix(side, edge, 0.0, manifest), mat_tilt_short)
        add_posed_copy(ks, "ex_ks", c6, m_ex_k, mat_bf_kick)
        add_posed_copy(cr_r, "ex_cr", c6, m_ex_c, mat_bf_cradle)
        add_posed_copy(v_cmags_r, "ex_cmag", c6, m_ex_c @ Matrix.Translation(Vector((0.0, 0.0, 0.011))), mat_mag)
        add_posed_copy(v_hm2_r, "ex_hm2", c6, m_ex_c @ Matrix.Translation(Vector((0.0, -0.008, 0.0))), mat_steel)
        add_posed_copy(v_ksm2_r, "ex_ksm2", c6, m_ex_k, mat_steel)
        add_posed_copy(kb_bot_r, "ex_kb_bot", c6, m_ex_kb, mat_kb_bot)
        add_posed_copy(kb_feet_r, "ex_kb_ft", c6, m_ex_kb, mat_foot)
        render_shot("Shot_06_Exploded", "06_butterfly_exploded_assembly.png", (-0.19, -0.27, 0.19), (0.075, 0.055, 0.050), lens=42.0)

        # --- SHOT 07: Butterfly v4 Dual Engineering Cutaway (-15° Hook @ 8° + Front Tilt Pod 95° Hard-Stop) ---
        c7 = get_or_create_collection("Shot_07_Cutaway")
        m_cr08 = rot_y_about_mm(xh, zh, 8.0)
        m_ks08 = _ks_matrix(8.0)
        m_sh_l = Matrix.Translation(Vector((-0.105, 0.0, 0.0)))
        add_section_cut_copy(base_r, "cut_bf_base", c7, m_sh_l, 41.00, "gt", mat_bf_base)
        add_section_cut_copy(cr_r, "cut_bf_cr", c7, m_sh_l @ m_cr08, 41.00, "gt", mat_bf_cradle)
        add_section_cut_copy(ks, "cut_bf_ks", c7, m_sh_l @ m_ks08, 41.00, "gt", mat_bf_kick)
        m_sh_r = Matrix.Translation(Vector((0.095, 0.0, 0.016)))
        add_section_cut_copy(base_r, "cut_tilt_base", c7, m_sh_r, 26.50, "gt", mat_bf_base)
        add_posed_copy(t_tall, "cut_tt_in", c7, m_sh_r @ tilt_foot_matrix("inner", "front", dep, manifest), mat_tilt_tall)
        add_posed_copy(t_short, "cut_ts_in", c7, m_sh_r @ tilt_foot_matrix("inner", "front", 0.0, manifest), mat_tilt_short)
        add_posed_copy(t_tall, "cut_tt_out", c7, m_sh_r @ tilt_foot_matrix("outer", "front", 0.0, manifest), mat_tilt_tall)
        add_posed_copy(t_short, "cut_ts_out", c7, m_sh_r @ tilt_foot_matrix("outer", "front", dep, manifest), mat_tilt_short)
        render_shot("Shot_07_Cutaway", "07_butterfly_cutaway_stress_and_tilt.png", (0.070, -0.39, 0.085), (0.065, 0.04, 0.002), lens=44.0)

    # --- SHOT 08: NEW 3-PANEL MACRO HARDWARE JOINTS CLOSEUP TRIPTYCH ---
    # Full unclipped real assemblies (ZERO bisect black-cap artifacts, clip_start=2 mm!)
    # Each 640x1000 panel stacks TOP = Metal M2 Screw (+Nut) vs BOTTOM = Printable Cyan-Teal Solid D-Pin!
    z_top_row = 0.032
    z_bot_row = 0.004

    # Panel (a): Main Outer Hinge (M2x25 + Top Drop-in M2 Nut vs Solid Stepped-Journal D-Pin)
    c8a = get_or_create_collection("Shot_08a_Hinge")
    m_ha_t = Matrix.Translation(Vector((0.0, 0.0, z_top_row)))
    add_posed_copy(base_r, "ha_t_base", c8a, m_ha_t, mat_bf_base)
    add_posed_copy(cr_r, "ha_t_cr", c8a, m_ha_t, mat_bf_cradle)
    scr_h = make_m2_screw_obj("ha_t_m2x25", c8a, 25.0, mat_steel)
    scr_h.matrix_world = m_ha_t @ Matrix.Translation(Vector((xh * SCALE, (k1_y0 - 11.0) * SCALE, zh * SCALE)))
    nut_h = make_m2_nut_obj("ha_t_nut", c8a, mat_brass_nut, rot_deg=0.0)
    nut_h.matrix_world = m_ha_t @ Matrix.Translation(Vector((xh * SCALE, ((ny0 + ny1) / 2.0) * SCALE, (zh + 7.2) * SCALE)))

    m_ha_b = Matrix.Translation(Vector((0.0, 0.0, z_bot_row)))
    add_posed_copy(base_r, "ha_b_base", c8a, m_ha_b, mat_bf_base)
    add_posed_copy(cr_r, "ha_b_cr", c8a, m_ha_b, mat_bf_cradle)
    add_posed_copy(pin_main, "ha_b_dpin", c8a, m_ha_b @ Matrix.Translation(Vector((xh * SCALE, (k1_y0 - 13.0) * SCALE, zh * SCALE))), mat_dpin)
    p8a = render_shot(
        "Shot_08a_Hinge",
        "_tmp_08a_hinge.png",
        (0.212, -0.024, 0.044),
        (0.146, 0.045, 0.002),
        lens=62.0,
        res=(640, 1000),
        samples=64,
    )

    # Panel (b): Kickstand Exterior Pivot (M2x16 + Horizontal-Flat M2 Nut in Arm V-Bay vs Solid D-Pin)
    c8b = get_or_create_collection("Shot_08b_Kickstand")
    m_hb_t = Matrix.Translation(Vector((0.0, 0.0, z_top_row)))
    add_posed_copy(cr_r, "hb_t_cr", c8b, m_hb_t, mat_bf_cradle)
    add_posed_copy(ks, "hb_t_ks", c8b, m_hb_t, mat_bf_kick)
    scr_ks = make_m2_screw_obj("hb_t_m2x16", c8b, 16.0, mat_steel)
    scr_ks.matrix_world = m_hb_t @ Matrix.Translation(Vector((kp_x * SCALE, (ks_yf - 10.5) * SCALE, kp_z * SCALE)))
    nut_ks = make_m2_nut_obj("hb_t_nut", c8b, mat_brass_nut, rot_deg=30.0)
    nut_ks.matrix_world = m_hb_t @ Matrix.Translation(Vector((kp_x * SCALE, 47.00 * SCALE, (kp_z + 5.0) * SCALE)))

    m_hb_b = Matrix.Translation(Vector((0.0, 0.0, z_bot_row)))
    add_posed_copy(cr_r, "hb_b_cr", c8b, m_hb_b, mat_bf_cradle)
    add_posed_copy(ks, "hb_b_ks", c8b, m_hb_b, mat_bf_kick)
    add_posed_copy(pin_ks, "hb_b_dpin", c8b, m_hb_b @ Matrix.Translation(Vector((kp_x * SCALE, (ks_yf - 12.5) * SCALE, kp_z * SCALE))), mat_dpin)
    p8b = render_shot(
        "Shot_08b_Kickstand",
        "_tmp_08b_kickstand.png",
        (0.018, -0.042, 0.046),
        (0.072, 0.036, 0.002),
        lens=60.0,
        res=(640, 1000),
        samples=64,
    )

    # Panel (c): Tilt Foot Pod Stepped Pivot (M2x16 Blind Self-Tap vs 3-Step Solid D-Pin)
    c8c = get_or_create_collection("Shot_08c_TiltPod")
    mf_fi = tilt_foot_matrix("inner", "front", 0.0, manifest)
    y_tp_outer = tb["front_y"][0] - pw_out  # 18.30 mm
    m_hc_t = Matrix.Translation(Vector((0.0, 0.0, z_top_row + 0.004)))
    add_posed_copy(base_r, "hc_t_base", c8c, m_hc_t, mat_bf_base)
    add_posed_copy(t_tall, "hc_t_tt", c8c, m_hc_t @ mf_fi, mat_tilt_tall)
    add_posed_copy(t_short, "hc_t_ts", c8c, m_hc_t @ mf_fi, mat_tilt_short)
    scr_tp = make_m2_screw_obj("hc_t_m2x16", c8c, 16.0, mat_steel)
    scr_tp.matrix_world = m_hc_t @ Matrix.Translation(Vector((xp_in * SCALE, (y_tp_outer - 10.5) * SCALE, z_piv * SCALE)))

    m_hc_b = Matrix.Translation(Vector((0.0, 0.0, z_bot_row + 0.004)))
    add_posed_copy(base_r, "hc_b_base", c8c, m_hc_b, mat_bf_base)
    add_posed_copy(t_tall, "hc_b_tt", c8c, m_hc_b @ mf_fi, mat_tilt_tall)
    add_posed_copy(t_short, "hc_b_ts", c8c, m_hc_b @ mf_fi, mat_tilt_short)
    add_posed_copy(pin_tilt, "hc_b_dpin", c8c, m_hc_b @ Matrix.Translation(Vector((xp_in * SCALE, (y_tp_outer - 18.8) * SCALE, z_piv * SCALE))), mat_dpin)
    p8c = render_shot(
        "Shot_08c_TiltPod",
        "_tmp_08c_tiltpod.png",
        (0.008, -0.056, 0.048),
        (0.060, 0.017, 0.000),
        lens=56.0,
        res=(640, 1000),
        samples=64,
    )

    out_08 = RENDER_DIR / "08_butterfly_hardware_joints_closeup.png"
    stitch_horizontal_pngs([p8a, p8b, p8c], out_08, divider_px=8)
    for p in (p8a, p8b, p8c):
        p.unlink(missing_ok=True)
    print(f"  Stitched 3-panel triptych -> {out_08.name}")

    for c in bpy.data.collections:
        if c.name.startswith("Shot_"):
            set_collection_visible(c, c.name == "Shot_01_Hero")
    bpy.ops.wm.save_as_mainfile(filepath=str(BLEND_PATH))
    print(f"\nAll done in {time.time() - t0:.1f}s! Blend saved to {BLEND_PATH}")
    sys.exit(0 if n_pass == n_tot else 1)


if __name__ == "__main__":
    main()
