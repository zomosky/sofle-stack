#!/usr/bin/env python3
"""Blender automated Dual-Axis kinematic BVH interference verification (52 checks)
& 6-view Cycles renderer for the Butterfly Dual-Axis Exoskeleton Magnetic Stand.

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
) -> tuple[BVHTree, list[Vector]]:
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
    verts = [v.co.copy() for v in bm.verts]
    tree = BVHTree.FromBMesh(bm)
    bm.free()
    return tree, verts


def check_pair(
    label: str,
    objs_a: list[bpy.types.Object] | bpy.types.Object,
    objs_b: list[bpy.types.Object] | bpy.types.Object,
    mat_a: Matrix | None = None,
    mat_b: Matrix | None = None,
    allow_touch_mm: float = 0.0,
) -> dict:
    tree_a, verts_a = build_bvh(objs_a, mat_a)
    tree_b, verts_b = build_bvh(objs_b, mat_b)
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
        for v in verts_a[::max(1, len(verts_a) // 2000)]:
            loc, norm, _, _ = tree_b.find_nearest(v)
            if loc is not None and norm is not None:
                signed = (v - loc).dot(norm)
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


def setup_studio(scene: bpy.types.Scene) -> None:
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
    bpy.ops.mesh.primitive_plane_add(size=6.0, location=(0.0, 0.0, -0.0275))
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


def main() -> None:
    t0 = time.time()
    verify_only = "--verify-only" in sys.argv
    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    BLEND_PATH.parent.mkdir(parents=True, exist_ok=True)

    manifest = json.loads(BF_MANIFEST.read_text(encoding="utf-8"))
    xh, zh = manifest["hinge_axis_xz"]
    kp_x, kp_z = manifest["kickstand_pivot_xz"]
    w_pcb = manifest["pcb_width_mm"]
    z_kb_bot = manifest["kb_bottom_outer_z"]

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

    # Import Butterfly v2 Dual-Axis parts
    cr_r = import_stl(BF_COMP_DIR / "butterfly_cradle_right.stl", "bf_cr_r", col_src)
    cr_l = import_stl(BF_COMP_DIR / "butterfly_cradle_left.stl", "bf_cr_l", col_src)
    base_r = import_stl(BF_COMP_DIR / "butterfly_base_right.stl", "bf_base_r", col_src)
    base_l = import_stl(BF_COMP_DIR / "butterfly_base_left.stl", "bf_base_l", col_src)
    ks = import_stl(BF_COMP_DIR / "butterfly_kickstand.stl", "bf_ks", col_src)
    t_tall = import_stl(BF_COMP_DIR / "butterfly_tilt_foot_tall.stl", "bf_t_tall", col_src)
    t_short = import_stl(BF_COMP_DIR / "butterfly_tilt_foot_short.stl", "bf_t_short", col_src)
    v_cmags_r = import_stl(BF_COMP_DIR / "virt_bf_cradle_mags_right.stl", "v_cmags_r", col_src)
    v_cmags_l = import_stl(BF_COMP_DIR / "virt_bf_cradle_mags_left.stl", "v_cmags_l", col_src)
    v_bmags_r = import_stl(BF_COMP_DIR / "virt_bf_base_mags_right.stl", "v_bmags_r", col_src)
    v_bfeet_r = import_stl(BF_COMP_DIR / "virt_bf_base_feet_right.stl", "v_bfeet_r", col_src)
    v_hm3_r = import_stl(BF_COMP_DIR / "virt_bf_hinge_m3_right.stl", "v_hm3_r", col_src)

    # =========================================================================
    # PHASE 1: AUTOMATED DUAL-AXIS BVH KINEMATIC VERIFICATION (52 CHECKS!)
    # =========================================================================
    print("=== Running Blender 5.2 Butterfly v2 Dual-Axis BVH Verification ===")
    results: list[dict] = []
    m_eps_z = Matrix.Translation(Vector((0.0, 0.0, 0.02 * SCALE)))

    # 1. Static seated & corner silicone feet steering clearance
    results.append(check_pair("01_KB_Right_Shell_and_Feet_vs_ButterflyV2_Cradle_R", [kb_bot_r, kb_feet_r], cr_r, mat_a=m_eps_z))
    results.append(check_pair("02_KB_Left_Shell_and_Feet_vs_ButterflyV2_Cradle_L", [kb_bot_l, kb_feet_l], cr_l, mat_a=m_eps_z))
    results.append(check_pair("03_KB_Right_SiliconeFeet_Clearance_vs_Cradle_R", kb_feet_r, cr_r))
    results.append(check_pair("04_KB_Left_SiliconeFeet_Clearance_vs_Cradle_L", kb_feet_l, cr_l))
    results.append(check_pair("05_Folded_ButterflyV2_Cradle_R_vs_Base_R", cr_r, base_r, mat_a=m_eps_z))
    results.append(check_pair("06_Folded_ButterflyV2_Kickstand_vs_Cradle_R", ks, cr_r))
    results.append(check_pair("07_Folded_ButterflyV2_Kickstand_vs_Base_R", ks, base_r))
    results.append(check_pair("08_MainHinge_M3x16_vs_ButterflyV2_Cradle_and_Base", v_hm3_r, [cr_r, base_r]))

    # 2. Top-to-Top Magnetic Docking (with staggered catch-lips interlocking!)
    m_dock_left = rot_y_about_mm(w_pcb / 2.0, z_kb_bot, 180.0)
    results.append(check_pair("09_TopToTop_Dock_CradleR_vs_CradleL_Interlock", cr_r, cr_l, mat_b=m_eps_z @ m_dock_left))
    results.append(check_pair("10_TopToTop_Dock_BaseR_vs_BaseL", base_r, base_l, mat_b=m_dock_left))

    # 3. Full 6-Angle Comfort-Zone Tenting Sweep (7..25 deg)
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
    dep = manifest["tilt_bays"]["deploy_angle_deg"]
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

    n_pass = sum(1 for r in results if r["status"] == "PASS")
    n_tot = len(results)
    for r in results:
        extra = f"clear={r['min_clearance_mm']}mm" if "min_clearance_mm" in r else f"pen={r.get('max_penetration_mm')}mm (allow {r.get('allow_touch_mm')})"
        print(f"  [{r['status']}] {r['check']:54s} ov={r['overlap_tri_pairs']:4d}  {extra}")
    print(f"=== Butterfly v2 Dual-Axis BVH Summary: {n_pass}/{n_tot} PASS ===")

    REPORT_JSON.write_text(json.dumps({"passed": n_pass, "total": n_tot, "checks": results}, indent=2), encoding="utf-8")
    md_lines = [
        f"# Sofle v4.5 Butterfly v2 双轴强化悬浮蛛翼骨架 BVH 干涉验证报告（{n_pass}/{n_tot} PASS）",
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
    # PHASE 2: 5-VIEW INDUSTRIAL DESIGN STUDIO CYCLES RENDERS
    # =========================================================================
    setup_studio(scene)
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
    mat_bf_xray = make_material("BF_XRay", (0.32, 0.48, 0.62, 1.0), roughness=0.18, transmission=0.66, alpha=0.42)
    mat_mag = make_material("Magnet_Nickel", (0.80, 0.82, 0.86, 1.0), roughness=0.14, metallic=0.95)
    mat_foot = make_material("Silicone_Foot", (0.18, 0.72, 0.74, 1.0), roughness=0.45)
    mat_steel = make_material("M3_Steel", (0.64, 0.66, 0.70, 1.0), roughness=0.22, metallic=0.90)

    def place_bf(col, prefix, tent_deg, tilt_mode, world_offset, with_kb=True, xray=False):
        m_cr_loc = rot_y_about_mm(xh, zh, tent_deg) if tent_deg > 0.1 else Matrix.Identity(4)
        m_ks_loc = _ks_matrix(tent_deg) if tent_deg > 0.1 else Matrix.Identity(4)
        z_feet_tip = manifest["base_z_range"][0] - 1.90  # -27.50 mm
        m_pitch = Matrix.Identity(4)
        if tilt_mode in ("neg5", "neg10"):
            m_pitch = rot_x_about_mm(88.0, z_feet_tip, -5.0 if tilt_mode == "neg5" else -10.0)
        elif tilt_mode in ("pos5", "pos10"):
            m_pitch = rot_x_about_mm(25.5, z_feet_tip, +5.0 if tilt_mode == "pos5" else +10.0)
        m_base = world_offset @ m_pitch
        add_posed_copy(base_r, f"{prefix}_base", col, m_base, mat_bf_xray if xray else mat_bf_base)
        add_posed_copy(v_bfeet_r, f"{prefix}_bfeet", col, m_base, mat_foot)
        add_posed_copy(v_hm3_r, f"{prefix}_hm3", col, m_base, mat_steel)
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

    def render_shot(col_name: str, filename: str, cam_loc, cam_target, lens=46.0) -> None:
        for c in bpy.data.collections:
            if c.name.startswith("Shot_"):
                set_collection_visible(c, c.name == col_name)
        aim_camera(cam, cam_loc, cam_target, lens=lens)
        scene.render.filepath = str(RENDER_DIR / filename)
        bpy.ops.render.render(write_still=True)
        print(f"  Rendered {filename}")

    # --- SHOT 01: Hero Dual-Axis Butterfly v2 — Left: 19° Tenting + -10° Neg Tilt w/ KB; Right: Bare Dual-Axis 19° + -10° ---
    c1 = get_or_create_collection("Shot_01_Hero")
    place_bf(c1, "hero_kb", 19.0, "neg10", Matrix.Translation(Vector((-0.105, 0.0, 0.0))), with_kb=True)
    place_bf(c1, "hero_bare", 19.0, "neg10", Matrix.Translation(Vector((0.105, 0.0, 0.0))), with_kb=False)
    render_shot("Shot_01_Hero", "01_hero_butterfly_floating_kb.png", (0.04, -0.44, 0.21), (0.075, 0.055, 0.015), lens=45.0)

    # --- SHOT 02: Sculpture & Structural Showcase (Cradle + Translucent KB Feet Proof + Reinforced Dual-Axis Base) ---
    c2 = get_or_create_collection("Shot_02_Sculpture")
    m_l = Matrix.Translation(Vector((-0.165, 0.0, (-27.5 - (-19.8)) * SCALE)))
    add_posed_copy(cr_r, "sc_cr", c2, m_l, mat_bf_cradle)
    add_posed_copy(v_cmags_r, "sc_cmag", c2, m_l, mat_mag)
    m_m = Matrix.Translation(Vector((0.0, 0.0, (-27.5 - (-19.8)) * SCALE)))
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
    render_shot("Shot_02_Sculpture", "02_butterfly_top_and_bottom_sculpture.png", (0.075, -0.34, 0.42), (0.075, 0.055, -0.015), lens=44.0)

    # --- SHOT 03: Dual-Axis Modes Showcase — Left: 7° flat | Center: 16° + -10° Neg Tilt | Right: 25° + +10° Pos Tilt ---
    c3 = get_or_create_collection("Shot_03_Angles")
    place_bf(c3, "m1", 7.0, "flat", Matrix.Translation(Vector((-0.18, 0.0, 0.0))), with_kb=False)
    place_bf(c3, "m2", 16.0, "neg10", Matrix.Translation(Vector((0.0, 0.0, 0.0))), with_kb=False)
    place_bf(c3, "m3", 25.0, "pos10", Matrix.Translation(Vector((0.18, 0.0, 0.0))), with_kb=False)
    render_shot("Shot_03_Angles", "03_butterfly_angles_10_20_35.png", (-0.05, -0.48, 0.19), (0.075, 0.055, 0.010), lens=43.0)

    # --- SHOT 04: Folded Flat (12.8 mm) + Top-to-Top Docked Interlocking Pair (25.6 mm, Solid & X-Ray) ---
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
    render_shot("Shot_04_Docking", "04_butterfly_folded_and_docking.png", (0.07, -0.45, 0.19), (0.075, 0.055, -0.012), lens=44.0)

    # --- SHOT 06: Butterfly Full Exploded Assembly (KB + 6 Magnets + Cradle + Kickstand + Base + 2-Stage Tilt Feet) ---
    c6 = get_or_create_collection("Shot_06_Exploded")
    m_ex_b = Matrix.Translation(Vector((0.0, 0.0, 0.0)))
    m_ex_k = Matrix.Translation(Vector((0.0, 0.0, 0.022)))
    m_ex_c = Matrix.Translation(Vector((0.0, 0.0, 0.044)))
    m_ex_kb = Matrix.Translation(Vector((0.0, 0.0, 0.088)))
    add_posed_copy(base_r, "ex_base", c6, m_ex_b, mat_bf_base)
    add_posed_copy(v_bfeet_r, "ex_bfeet", c6, m_ex_b, mat_foot)
    add_posed_copy(v_bmags_r, "ex_bmag", c6, m_ex_b, mat_mag)
    for edge in ("front", "rear"):
        for side in ("inner", "outer"):
            add_posed_copy(t_tall, f"ex_tt_{edge}_{side}", c6, m_ex_b @ Matrix.Translation(Vector((0.0, 0.0, -0.014))) @ tilt_foot_matrix(side, edge, 0.0, manifest), mat_tilt_tall)
            add_posed_copy(t_short, f"ex_ts_{edge}_{side}", c6, m_ex_b @ Matrix.Translation(Vector((0.0, 0.0, -0.026))) @ tilt_foot_matrix(side, edge, 0.0, manifest), mat_tilt_short)
    add_posed_copy(ks, "ex_ks", c6, m_ex_k, mat_bf_kick)
    add_posed_copy(cr_r, "ex_cr", c6, m_ex_c, mat_bf_cradle)
    add_posed_copy(v_cmags_r, "ex_cmag", c6, m_ex_c @ Matrix.Translation(Vector((0.0, 0.0, 0.009))), mat_mag)
    add_posed_copy(v_hm3_r, "ex_hm3", c6, m_ex_c, mat_steel)
    add_posed_copy(kb_bot_r, "ex_kb_bot", c6, m_ex_kb, mat_kb_bot)
    add_posed_copy(kb_feet_r, "ex_kb_ft", c6, m_ex_kb, mat_foot)
    render_shot("Shot_06_Exploded", "06_butterfly_exploded_assembly.png", (-0.18, -0.25, 0.17), (0.075, 0.055, 0.030), lens=44.0)

    # --- SHOT 07: Butterfly v2 Dual Engineering Cutaway (Left: 4.2mm Reinforced Ratchet Rail @ 19°; Right: Front Tilt Pod 95° Hard-Stop) ---
    c7 = get_or_create_collection("Shot_07_Cutaway")
    m_cr19 = rot_y_about_mm(xh, zh, 19.0)
    m_ks19 = _ks_matrix(19.0)
    m_sh_l = Matrix.Translation(Vector((-0.105, 0.0, 0.0)))
    add_section_cut_copy(base_r, "cut_bf_base", c7, m_sh_l, 40.75, "gt", mat_bf_base)
    add_section_cut_copy(cr_r, "cut_bf_cr", c7, m_sh_l @ m_cr19, 40.75, "gt", mat_bf_cradle)
    add_section_cut_copy(ks, "cut_bf_ks", c7, m_sh_l @ m_ks19, 40.75, "gt", mat_bf_kick)
    m_sh_r = Matrix.Translation(Vector((0.095, 0.0, 0.018)))
    add_section_cut_copy(base_r, "cut_tilt_base", c7, m_sh_r, 26.50, "gt", mat_bf_base)
    add_posed_copy(t_tall, "cut_tt_in", c7, m_sh_r @ tilt_foot_matrix("inner", "front", dep, manifest), mat_tilt_tall)
    add_posed_copy(t_short, "cut_ts_in", c7, m_sh_r @ tilt_foot_matrix("inner", "front", 0.0, manifest), mat_tilt_short)
    add_posed_copy(t_tall, "cut_tt_out", c7, m_sh_r @ tilt_foot_matrix("outer", "front", 0.0, manifest), mat_tilt_tall)
    add_posed_copy(t_short, "cut_ts_out", c7, m_sh_r @ tilt_foot_matrix("outer", "front", dep, manifest), mat_tilt_short)
    render_shot("Shot_07_Cutaway", "07_butterfly_cutaway_stress_and_tilt.png", (0.075, -0.36, 0.085), (0.075, 0.04, 0.000), lens=46.0)

    for c in bpy.data.collections:
        if c.name.startswith("Shot_"):
            set_collection_visible(c, c.name == "Shot_01_Hero")
    bpy.ops.wm.save_as_mainfile(filepath=str(BLEND_PATH))
    print(f"\nAll done in {time.time() - t0:.1f}s! Blend saved to {BLEND_PATH}")
    sys.exit(0 if n_pass == n_tot else 1)


if __name__ == "__main__":
    main()
