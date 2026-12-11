#!/usr/bin/env python3
"""Render a 4-stage 3D Assembly & Installation Preview Storyboard (`08_zippo_assembly_sequence.png`)
for the FDM-Optimized Z-Split Curvy Pebble Sofle Zippo Carrying Case (v3.2) in Blender 5.2 Cycles.

Generates 4 dedicated tightly-framed studio Cycles panels (960x540 each):
  Step 1: Front-half open bowls — slide 6x M3 hex nuts into side-entry traps + 16x Φ6x2 magnets
  Step 2: Mate front & back clamshells along Z-seam lip + tighten 6x M3x16 countersunk back bolts
  Step 3: Align Φ13mm hinge & zero-wear magnetic draw latch + 3x D4xL25-M3 shoulder bolts + twin latch magnets
  Step 4: Seat bottom cables, lift-out shelf & TPU liners + slide in stacked Sofle keyboard

Usage:
    /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup \\
        --python scripts/render_zippo_assembly_preview.py -- --out-dir <tmp_dir>
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

ROOT = Path(__file__).resolve().parent.parent
OUT_STL = ROOT / "out" / "stl"
OUT_COMP = ROOT / "out" / "components"
ZIPPO_COMP = ROOT / "out" / "zippo" / "components"
ZIPPO_MANIFEST = ROOT / "out" / "zippo" / "zippo_manifest.json"
SOFLE_MANIFEST = ROOT / "out" / "build_manifest.json"

SCALE = 0.001


def parse_out_dir() -> Path:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    for i, a in enumerate(argv):
        if a == "--out-dir" and i + 1 < len(argv):
            p = Path(argv[i + 1])
            p.mkdir(parents=True, exist_ok=True)
            return p
    p = ROOT / "renders" / "zippo" / "_steps_tmp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def get_col(name: str) -> bpy.types.Collection:
    if name in bpy.data.collections:
        return bpy.data.collections[name]
    c = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(c)
    return c


def set_vis(visible: set[str]) -> None:
    for c in bpy.data.collections:
        hide = c.name not in visible
        c.hide_viewport = hide
        c.hide_render = hide
        for o in c.objects:
            o.hide_viewport = hide
            o.hide_render = hide


def import_stl(path: Path, name: str, col: bpy.types.Collection) -> bpy.types.Object:
    bpy.ops.wm.stl_import(filepath=str(path), global_scale=SCALE)
    obj = bpy.context.active_object
    obj.name = name
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)
    return obj


def dup(src: bpy.types.Object, name: str, col: bpy.types.Collection) -> bpy.types.Object:
    d = src.copy()
    d.data = src.data.copy()
    d.name = name
    col.objects.link(d)
    return d


def make_mat(
    name: str,
    rgba: tuple[float, float, float, float],
    roughness: float = 0.35,
    metallic: float = 0.0,
    coat: float = 0.0,
    transmission: float = 0.0,
    alpha: float = 1.0,
    emission: tuple[float, float, float] | None = None,
    emission_strength: float = 0.0,
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = transmission
    bsdf.inputs["Alpha"].default_value = alpha
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    return mat


def assign_mat(obj: bpy.types.Object, mat: bpy.types.Material, smooth: bool = False) -> None:
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    if smooth:
        for p in obj.data.polygons:
            p.use_smooth = True
        mod = obj.modifiers.new(name="EdgeSplitSmooth", type="EDGE_SPLIT")
        mod.split_angle = math.radians(34.0)


def bisect_obj(obj: bpy.types.Object, p_co: Vector, p_no: Vector, clear_inner: bool) -> None:
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    mw = obj.matrix_world
    mwi = mw.inverted()
    lp = mwi @ p_co
    ln = (mwi.to_3x3().transposed().inverted() @ p_no).normalized()
    bmesh.ops.bisect_plane(
        bm,
        geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
        plane_co=lp,
        plane_no=ln,
        clear_inner=clear_inner,
        clear_outer=not clear_inner,
    )
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def add_guide_rod(
    col: bpy.types.Collection,
    name: str,
    p0: Vector,
    p1: Vector,
    mat: bpy.types.Material,
    radius: float = 0.00055,
) -> None:
    dv = p1 - p0
    length = dv.length
    if length < 1e-5:
        return
    bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=radius, depth=length, location=(p0 + p1) * 0.5)
    obj = bpy.context.active_object
    obj.name = name
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = Vector((0.0, 0.0, 1.0)).rotation_difference(dv.normalized())
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)
    assign_mat(obj, mat)


def rot_z_about_mm(pivot_xy: tuple[float, float], deg: float) -> Matrix:
    px, py = pivot_xy[0] * SCALE, pivot_xy[1] * SCALE
    return (
        Matrix.Translation(Vector((px, py, 0.0)))
        @ Matrix.Rotation(math.radians(deg), 4, "Z")
        @ Matrix.Translation(Vector((-px, -py, 0.0)))
    )


def translate_mm(dx: float, dy: float, dz: float) -> Matrix:
    return Matrix.Translation(Vector((dx * SCALE, dy * SCALE, dz * SCALE)))


def setup_engine(samples: int = 40, res_x: int = 960, res_y: int = 540) -> None:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "METAL"
        prefs.get_devices()
        if any(d.type == "METAL" for d in prefs.devices):
            for d in prefs.devices:
                d.use = d.type == "METAL"
            scene.cycles.device = "GPU"
        else:
            scene.cycles.device = "CPU"
    except Exception:
        scene.cycles.device = "CPU"
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = 0.15


def setup_studio(col: bpy.types.Collection) -> None:
    world = bpy.data.worlds.new("PreviewWorld")
    bpy.context.scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.90, 0.92, 0.95, 1.0)
    bg.inputs["Strength"].default_value = 0.85

    bpy.ops.mesh.primitive_plane_add(size=4.0, location=(0.0, 0.0, -0.0004))
    fl = bpy.context.active_object
    fl.name = "StudioFloor"
    for c in list(fl.users_collection):
        c.objects.unlink(fl)
    col.objects.link(fl)
    assign_mat(fl, make_mat("FloorMat", (0.92, 0.93, 0.95, 1.0), roughness=0.55))

    def _light(name: str, loc, tgt, energy: float, size: float, color=(1.0, 1.0, 1.0)):
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = color
        lo = bpy.data.objects.new(name=name, object_data=ld)
        lo.location = Vector(loc)
        lo.rotation_euler = (Vector(tgt) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        col.objects.link(lo)

    _light("Key", (0.55, -0.70, 0.85), (0.0, 0.0, 0.08), 58.0, 0.75, (1.0, 0.98, 0.95))
    _light("Fill", (-0.75, -0.45, 0.55), (0.0, 0.0, 0.08), 28.0, 0.95, (0.88, 0.94, 1.0))
    _light("Rim", (0.0, 0.85, 0.65), (0.0, 0.0, 0.08), 32.0, 0.80, (0.96, 0.98, 1.0))


def aim_cam(cam_obj, loc, target, lens: float = 50.0) -> None:
    cam_obj.location = Vector(loc)
    cam_obj.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    cam_obj.data.lens = lens


def main() -> None:
    out_dir = parse_out_dir()
    clear_scene()
    setup_engine(samples=40, res_x=960, res_y=540)

    zmeta = json.loads(ZIPPO_MANIFEST.read_text(encoding="utf-8"))
    cs = zmeta["config_summary"]
    bm = cs["bounds_mm"]
    z_mid = float(bm["z_mid"])
    ohz = float(cs["outer_size_mm"]["thick_z"]) * 0.5
    hinge_xy = tuple(cs["hinge_axis_xy"])
    latch_xy = tuple(cs["latch_pivot_xy"])
    x_outer_max = float(bm["x_outer"][1])
    y_outer_min, y_outer_max = bm["y_outer"]
    yc_box = 0.5 * (y_outer_min + y_outer_max)
    pcb_w = float(zmeta["pcb_width_mm"])

    col_raw = get_col("_Raw")
    col_studio = get_col("Studio")
    setup_studio(col_studio)

    cam_d = bpy.data.cameras.new("PreviewCam")
    cam_o = bpy.data.objects.new("PreviewCam", cam_d)
    col_studio.objects.link(cam_o)
    bpy.context.scene.camera = cam_o

    # Import base meshes
    raw: dict[str, bpy.types.Object] = {}
    for k in (
        "zippo_body_front", "zippo_body_back", "zippo_lid_front", "zippo_lid_back",
        "zippo_latch_arm", "zippo_cable_drawer", "zippo_top_pad", "zippo_arch_rail",
        "zippo_liner_body_front", "zippo_liner_body_back", "zippo_liner_lid_front", "zippo_liner_lid_back",
        "comp_zippo_magnets_body", "comp_zippo_magnets_lid", "comp_zippo_magnets_latch", "comp_zippo_magnets_drawer",
        "comp_zippo_m3_hinge_hw", "comp_zippo_m3_latch_hw",
        "comp_zippo_tie_bolts_body", "comp_zippo_tie_bolts_lid",
        "comp_zippo_cables", "comp_encoder_tall_right", "comp_encoder_tall_left",
    ):
        raw[k] = import_stl(ZIPPO_COMP / f"{k}.stl", f"raw_{k}", col_raw)
    for k in (
        "zippo_body_front_inlay_c1", "zippo_body_front_inlay_c2",
        "zippo_lid_front_inlay_c1", "zippo_lid_front_inlay_c2",
        "zippo_body_back_inlay_c1", "zippo_body_back_inlay_c2",
        "zippo_lid_back_inlay_c1", "zippo_lid_back_inlay_c2",
        "zippo_cable_drawer_inlay_c1", "zippo_cable_drawer_inlay_c2",
    ):
        p_in = ZIPPO_COMP / f"{k}.stl"
        if p_in.exists():
            raw[k] = import_stl(p_in, f"raw_{k}", col_raw)

    M_dock_l = (
        Matrix.Translation(Vector((pcb_w * 0.5 * SCALE, 0.0, z_mid * SCALE)))
        @ Matrix.Rotation(math.pi, 4, "Y")
        @ Matrix.Translation(Vector((-pcb_w * 0.5 * SCALE, 0.0, -z_mid * SCALE)))
    )
    for k, p in (
        ("top_r", OUT_COMP / "sofle_top_right.stl"),
        ("bot_r", OUT_COMP / "sofle_bottom_right.stl"),
        ("oem_r", OUT_COMP / "comp_keycaps_oem_rest_right.stl"),
        ("top_l", OUT_COMP / "sofle_top_left.stl"),
        ("bot_l", OUT_COMP / "sofle_bottom_left.stl"),
        ("oem_l", OUT_COMP / "comp_keycaps_oem_rest_left.stl"),
    ):
        obj = import_stl(p, f"raw_{k}", col_raw)
        if k.endswith("_l"):
            obj.matrix_world = M_dock_l @ obj.matrix_world
        raw[k] = obj
    raw["comp_encoder_tall_left"].matrix_world = M_dock_l @ raw["comp_encoder_tall_left"].matrix_world

    # Materials (Charcoal-slate multi-color shell matching v3.4 3MF palette!)
    mat_bf = make_mat("BodyF", (0.11, 0.14, 0.18, 1.0), roughness=0.34, metallic=0.14, coat=0.22)
    mat_bb = make_mat("BodyB", (0.09, 0.11, 0.15, 1.0), roughness=0.36, metallic=0.14, coat=0.20)
    mat_lf = make_mat("LidF", (0.15, 0.19, 0.24, 1.0), roughness=0.30, metallic=0.18, coat=0.26)
    mat_lb = make_mat("LidB", (0.12, 0.15, 0.20, 1.0), roughness=0.32, metallic=0.16, coat=0.24)
    mat_in_w = make_mat("InlayW", (0.93, 0.95, 0.97, 1.0), roughness=0.30)
    mat_in_g = make_mat("InlayGold", (0.88, 0.66, 0.22, 1.0), roughness=0.20, metallic=0.88)
    mat_in_o = make_mat("InlayOrange", (0.92, 0.35, 0.09, 1.0), roughness=0.28)
    mat_xray = make_mat("Xray", (0.76, 0.84, 0.92, 1.0), roughness=0.14, transmission=0.72, alpha=0.30)
    mat_latch = make_mat("Latch", (0.88, 0.38, 0.14, 1.0), roughness=0.26, metallic=0.12, coat=0.36)
    mat_gold = make_mat("GoldNut", (0.94, 0.62, 0.14, 1.0), roughness=0.20, metallic=0.88)
    mat_steel = make_mat("Steel", (0.80, 0.83, 0.87, 1.0), roughness=0.16, metallic=0.94)
    mat_mag = make_mat("Magnet", (0.38, 0.48, 0.62, 1.0), roughness=0.14, metallic=0.96)
    mat_tpu = make_mat("TPU", (0.14, 0.58, 0.55, 1.0), roughness=0.58)
    mat_shelf = make_mat("Shelf", (0.18, 0.48, 0.58, 1.0), roughness=0.50)
    mat_cable = make_mat("Cable", (0.14, 0.16, 0.20, 1.0), roughness=0.60)
    mat_kb = make_mat("KbShell", (0.74, 0.78, 0.82, 1.0), roughness=0.30, metallic=0.16)
    mat_key = make_mat("Keycap", (0.95, 0.94, 0.91, 1.0), roughness=0.40)
    mat_knob = make_mat("Knob", (0.86, 0.88, 0.92, 1.0), roughness=0.18, metallic=0.92)
    mat_guide = make_mat("Guide", (0.95, 0.46, 0.10, 1.0), roughness=0.30, emission=(0.95, 0.46, 0.10), emission_strength=0.45)

    M_upright = Matrix((
        (0.0, -1.0, 0.0, yc_box * SCALE),
        (0.0, 0.0, 1.0, -z_mid * SCALE),
        (-1.0, 0.0, 0.0, x_outer_max * SCALE),
        (0.0, 0.0, 0.0, 1.0),
    ))

    def _put(col, key: str, name: str, mat, M: Matrix, smooth: bool = False):
        o = dup(raw[key], name, col)
        o.matrix_world = M @ raw[key].matrix_world
        assign_mat(o, mat, smooth=smooth)
        if not name.startswith("s4l_"):
            in_map = {
                "zippo_body_front": (("c1", mat_in_w), ("c2", mat_in_o)),
                "zippo_lid_front": (("c1", mat_in_w), ("c2", mat_in_o)),
                "zippo_body_back": (("c1", mat_in_g), ("c2", mat_in_w)),
                "zippo_lid_back": (("c1", mat_in_g), ("c2", mat_in_w)),
                "zippo_cable_drawer": (("c1", mat_in_w), ("c2", mat_in_o)),
            }
            if key in in_map:
                for suf, imat in in_map[key]:
                    ik = f"{key}_inlay_{suf}"
                    if ik in raw:
                        io = dup(raw[ik], f"{name}_{suf}", col)
                        io.matrix_world = M @ raw[ik].matrix_world
                        assign_mat(io, imat)
        return o

    # =========================================================================
    # PANEL 1: Front Halves Open Bowl — 6x Captive M3 Nuts + 12x Φ6x2 Magnets
    # =========================================================================
    col1 = get_col("Step1")
    for key_sh, key_tb, key_mag, sx, cx, mag_dx in (
        ("zippo_body_front", "comp_zippo_tie_bolts_body", "comp_zippo_magnets_body", -0.072, 108.0, -9.0),
        ("zippo_lid_front", "comp_zippo_tie_bolts_lid", "comp_zippo_magnets_lid", +0.095, 10.0, +9.0),
    ):
        M_cd = (
            Matrix.Translation(Vector((sx, 0.0, 0.0)))
            @ Matrix.Translation(Vector((-cx * SCALE, 56.0 * SCALE, (z_mid + ohz) * SCALE)))
            @ Matrix.Rotation(math.pi, 4, "X")
        )
        _put(col1, key_sh, f"s1_{key_sh}", mat_bf if "body" in key_sh else mat_lf, M_cd, smooth=True)
        # Show ONLY the captive M3 hex nuts inside Z_cad in [z_mid+3.1, z_mid+5.9] -> Z_world in [43.9, 46.7] mm
        nut_o = _put(col1, key_tb, f"s1_nuts_{key_sh}", mat_gold, M_cd)
        bpy.context.view_layer.update()
        bisect_obj(nut_o, Vector((sx, 0.0, (ohz - 3.0) * SCALE)), Vector((0.0, 0.0, 1.0)), clear_inner=False)
        bisect_obj(nut_o, Vector((sx, 0.0, (ohz - 6.0) * SCALE)), Vector((0.0, 0.0, 1.0)), clear_inner=True)
        # Front-half seam magnets hovered out along X seam so user sees teardrop magnet pockets!
        mag_o = _put(col1, key_mag, f"s1_mags_{key_sh}", mat_mag, M_cd @ translate_mm(mag_dx, 0.0, 0.0))
        bpy.context.view_layer.update()
        bisect_obj(mag_o, Vector((sx, 0.0, (ohz - 0.5) * SCALE)), Vector((0.0, 0.0, 1.0)), clear_inner=False)
        if "body" in key_sh:
            # Keep only X_cad < 50 (seam magnets) on mag_o; pop latch magnet (+Y) & bulkhead drawer magnet (+X)!
            p_x50 = M_cd @ Vector(((50.0 + mag_dx) * SCALE, 60.0 * SCALE, z_mid * SCALE))
            n_x = (M_cd.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
            bisect_obj(mag_o, p_x50, n_x, clear_inner=False)
            lmag_o = _put(col1, key_mag, f"s1_latch_mag_{key_sh}", mat_mag, M_cd @ translate_mm(0.0, +7.0, 0.0))
            bpy.context.view_layer.update()
            bisect_obj(lmag_o, Vector((sx, 0.0, (ohz - 0.5) * SCALE)), Vector((0.0, 0.0, 1.0)), clear_inner=False)
            bisect_obj(lmag_o, M_cd @ Vector((50.0 * SCALE, 60.0 * SCALE, z_mid * SCALE)), n_x, clear_inner=True)
            bisect_obj(lmag_o, M_cd @ Vector((100.0 * SCALE, 60.0 * SCALE, z_mid * SCALE)), n_x, clear_inner=False)
            dmag_o = _put(col1, key_mag, f"s1_drawer_mag_{key_sh}", mat_mag, M_cd @ translate_mm(+7.0, 0.0, 0.0))
            bpy.context.view_layer.update()
            bisect_obj(dmag_o, Vector((sx, 0.0, (ohz - 0.5) * SCALE)), Vector((0.0, 0.0, 1.0)), clear_inner=False)
            bisect_obj(dmag_o, M_cd @ Vector((120.0 * SCALE, 60.0 * SCALE, z_mid * SCALE)), n_x, clear_inner=True)

    set_vis({"Studio", "Step1"})
    aim_cam(cam_o, (0.01, -0.30, 0.38), (0.01, 0.0, 0.025), lens=42.0)
    bpy.context.scene.render.filepath = str(out_dir / "step1.png")
    bpy.ops.render.render(write_still=True)

    # =========================================================================
    # PANEL 2: Mate Front + Back Clamshells & Tighten 6x M3x16 Back Screws
    # =========================================================================
    col2 = get_col("Step2")
    # +32° Z-rot aims the -Z BACK face (with all 6 countersunk tie-bolt holes & golden M3x16 bolts!)
    # directly toward the -Y camera while revealing the continuous U-shaped Z_mid tongue-and-groove!
    M2_body = Matrix.Translation(Vector((-0.095, 0.0, 0.0))) @ Matrix.Rotation(math.radians(+34.0), 4, "Z") @ M_upright
    M2_lid = Matrix.Translation(Vector((+0.115, 0.0, -0.125))) @ Matrix.Rotation(math.radians(+34.0), 4, "Z") @ M_upright

    _put(col2, "zippo_body_front", "s2_bf", mat_bf, M2_body, smooth=True)
    _put(col2, "zippo_body_back", "s2_bb", mat_bb, M2_body @ translate_mm(0.0, 0.0, -24.0), smooth=True)
    b_bolts = _put(col2, "comp_zippo_tie_bolts_body", "s2_bbolts", mat_gold, M2_body @ translate_mm(0.0, 0.0, -58.0))
    bpy.context.view_layer.update()
    p_cut_b = M2_body @ Vector((100.0 * SCALE, 60.0 * SCALE, (z_mid - 58.0 + 3.0) * SCALE))
    n_cut_b = (M2_body.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    bisect_obj(b_bolts, p_cut_b, n_cut_b, clear_inner=False)
    for bx, by in zmeta["tie_bolts_xy"]["body"]:
        p0 = M2_body @ Vector((bx * SCALE, by * SCALE, (z_mid + 2.0) * SCALE))
        p1 = M2_body @ Vector((bx * SCALE, by * SCALE, (z_mid - 65.0) * SCALE))
        add_guide_rod(col2, f"s2_gb_{bx}", p0, p1, mat_guide)

    _put(col2, "zippo_lid_front", "s2_lf", mat_lf, M2_lid, smooth=True)
    _put(col2, "zippo_lid_back", "s2_lb", mat_lb, M2_lid @ translate_mm(0.0, 0.0, -24.0), smooth=True)
    l_bolts = _put(col2, "comp_zippo_tie_bolts_lid", "s2_lbolts", mat_gold, M2_lid @ translate_mm(0.0, 0.0, -58.0))
    bpy.context.view_layer.update()
    p_cut_l = M2_lid @ Vector((10.0 * SCALE, 60.0 * SCALE, (z_mid - 58.0 + 3.0) * SCALE))
    n_cut_l = (M2_lid.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    bisect_obj(l_bolts, p_cut_l, n_cut_l, clear_inner=False)
    for bx, by in zmeta["tie_bolts_xy"]["lid"]:
        p0 = M2_lid @ Vector((bx * SCALE, by * SCALE, (z_mid + 2.0) * SCALE))
        p1 = M2_lid @ Vector((bx * SCALE, by * SCALE, (z_mid - 65.0) * SCALE))
        add_guide_rod(col2, f"s2_gl_{bx}", p0, p1, mat_guide)

    set_vis({"Studio", "Step2"})
    aim_cam(cam_o, (0.01, -0.60, 0.24), (0.01, 0.0, 0.075), lens=46.0)
    bpy.context.scene.render.filepath = str(out_dir / "step2.png")
    bpy.ops.render.render(write_still=True)

    # =========================================================================
    # PANEL 3: Hinge (2x D4xL25-M3) & Draw Latch (1x D4xL25-M3) Side-by-Side
    # =========================================================================
    col3 = get_col("Step3")
    # Left: 5-knuckle -Y hinge with 2x D4xL25-M3 shoulder bolts + 2x M3 nuts pulled out cleanly
    M3_l = Matrix.Translation(Vector((-0.105, 0.0, 0.0))) @ Matrix.Rotation(math.radians(-42.0), 4, "Z") @ M_upright
    M_lid_20 = rot_z_about_mm(hinge_xy, 20.0)
    _put(col3, "zippo_body_front", "s3_lbf", mat_bf, M3_l, smooth=True)
    _put(col3, "zippo_body_back", "s3_lbb", mat_bb, M3_l, smooth=True)
    _put(col3, "zippo_lid_front", "s3_llf", mat_lf, M3_l @ M_lid_20, smooth=True)
    _put(col3, "zippo_lid_back", "s3_llb", mat_lb, M3_l @ M_lid_20, smooth=True)
    # Split hinge shoulder bolts: top bolt (+Z) pulled +26mm, bottom bolt (-Z) pulled -26mm!
    hb_top = _put(col3, "comp_zippo_m3_hinge_hw", "s3_hbt", mat_gold, M3_l @ translate_mm(0.0, 0.0, +24.0))
    hb_bot = _put(col3, "comp_zippo_m3_hinge_hw", "s3_hbb", mat_gold, M3_l @ translate_mm(0.0, 0.0, -24.0))
    bpy.context.view_layer.update()
    n_zh = (M3_l.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    bisect_obj(hb_top, M3_l @ Vector((hinge_xy[0] * SCALE, hinge_xy[1] * SCALE, (z_mid + 24.0 + 7.8) * SCALE)), n_zh, clear_inner=True)
    bisect_obj(hb_bot, M3_l @ Vector((hinge_xy[0] * SCALE, hinge_xy[1] * SCALE, (z_mid - 24.0 - 7.8) * SCALE)), n_zh, clear_inner=False)
    add_guide_rod(
        col3, "s3_gh",
        M3_l @ Vector((hinge_xy[0] * SCALE, hinge_xy[1] * SCALE, (z_mid - 62.0) * SCALE)),
        M3_l @ Vector((hinge_xy[0] * SCALE, hinge_xy[1] * SCALE, (z_mid + 62.0) * SCALE)),
        mat_guide,
    )

    # Right: +Y Zero-Wear Magnetic Draw Latch with rigid orange arm + twin Φ6x2 magnet pairs + 1x D4xL25-M3 bolt!
    M3_r = Matrix.Translation(Vector((+0.105, 0.0, 0.0))) @ Matrix.Rotation(math.radians(+42.0), 4, "Z") @ M_upright
    M_arm_open = rot_z_about_mm(latch_xy, 24.0)
    _put(col3, "zippo_body_front", "s3_rbf", mat_bf, M3_r, smooth=True)
    _put(col3, "zippo_body_back", "s3_rbb", mat_bb, M3_r, smooth=True)
    _put(col3, "zippo_lid_front", "s3_rlf", mat_lf, M3_r, smooth=True)
    _put(col3, "zippo_lid_back", "s3_rlb", mat_lb, M3_r, smooth=True)
    _put(col3, "zippo_latch_arm", "s3_larm", mat_latch, M3_r @ M_arm_open, smooth=True)
    _put(col3, "comp_zippo_magnets_latch", "s3_lmags_arm", mat_mag, M3_r @ M_arm_open)
    bm_latch = _put(col3, "comp_zippo_magnets_body", "s3_lmags_body", mat_mag, M3_r)
    bpy.context.view_layer.update()
    p_x50_r = M3_r @ Vector((50.0 * SCALE, 130.0 * SCALE, z_mid * SCALE))
    p_x100_r = M3_r @ Vector((100.0 * SCALE, 130.0 * SCALE, z_mid * SCALE))
    n_xr = (M3_r.to_3x3() @ Vector((1.0, 0.0, 0.0))).normalized()
    bisect_obj(bm_latch, p_x50_r, n_xr, clear_inner=True)
    bisect_obj(bm_latch, p_x100_r, n_xr, clear_inner=False)
    _put(col3, "comp_zippo_m3_latch_hw", "s3_lhw", mat_gold, M3_r @ translate_mm(0.0, 0.0, +24.0))
    add_guide_rod(
        col3, "s3_gl",
        M3_r @ Vector((latch_xy[0] * SCALE, latch_xy[1] * SCALE, (z_mid - 20.0) * SCALE)),
        M3_r @ Vector((latch_xy[0] * SCALE, latch_xy[1] * SCALE, (z_mid + 44.0) * SCALE)),
        mat_guide,
    )

    set_vis({"Studio", "Step3"})
    aim_cam(cam_o, (0.0, -0.44, 0.22), (0.0, 0.0, 0.145), lens=54.0)
    bpy.context.scene.render.filepath = str(out_dir / "step3.png")
    bpy.ops.render.render(write_still=True)

    # =========================================================================
    # PANEL 4: Cables + Shelf + TPU Liners + Sliding Stacked Sofle Keyboard In
    # =========================================================================
    col4 = get_col("Step4")
    M_lid_138 = rot_z_about_mm(hinge_xy, 138.0)
    M_latch_open = M_lid_138 @ rot_z_about_mm(latch_xy, 100.0)

    # Left: Elevated X-ray shell showing bottom independent magnetic cable drawer sliding straight out (+32 mm) w/ dual-head cable!
    M4_l = Matrix.Translation(Vector((-0.205, 0.0, 0.042))) @ Matrix.Rotation(math.radians(-14.0), 4, "Z") @ M_upright
    for k in ("zippo_body_front", "zippo_body_back"):
        _put(col4, k, f"s4l_{k}", mat_xray, M4_l, smooth=True)
    for k in ("zippo_lid_front", "zippo_lid_back"):
        _put(col4, k, f"s4l_{k}", mat_xray, M4_l @ M_lid_138, smooth=True)
    _put(col4, "zippo_latch_arm", "s4l_arm", mat_latch, M4_l @ M_latch_open, smooth=True)
    _put(col4, "comp_zippo_magnets_latch", "s4l_lmag", mat_mag, M4_l @ M_latch_open)
    for k in ("zippo_liner_body_front", "zippo_liner_body_back", "zippo_arch_rail"):
        _put(col4, k, f"s4l_{k}", mat_tpu, M4_l)
    for k in ("zippo_liner_lid_front", "zippo_liner_lid_back", "zippo_top_pad"):
        _put(col4, k, f"s4l_{k}", mat_tpu, M4_l @ M_lid_138)
    M_dr_out = M4_l @ translate_mm(+32.0, 0.0, 0.0)
    _put(col4, "zippo_cable_drawer", "s4l_drawer", mat_shelf, M_dr_out, smooth=True)
    _put(col4, "comp_zippo_magnets_drawer", "s4l_dmag", mat_mag, M_dr_out)
    _put(col4, "comp_zippo_cables", "s4l_cables", mat_cable, M_dr_out)

    # Right: Finished shell with closed bottom drawer + stacked Sofle keyboard (+8mm knobs) sliding straight in (-65 mm)!
    M4_r = Matrix.Translation(Vector((+0.135, 0.0, 0.0))) @ Matrix.Rotation(math.radians(-14.0), 4, "Z") @ M_upright
    _put(col4, "zippo_body_front", "s4r_bf", mat_bf, M4_r, smooth=True)
    _put(col4, "zippo_body_back", "s4r_bb", mat_bb, M4_r, smooth=True)
    _put(col4, "zippo_cable_drawer", "s4r_drawer", mat_shelf, M4_r, smooth=True)
    _put(col4, "zippo_lid_front", "s4r_lf", mat_lf, M4_r @ M_lid_138, smooth=True)
    _put(col4, "zippo_lid_back", "s4r_lb", mat_lb, M4_r @ M_lid_138, smooth=True)
    _put(col4, "zippo_latch_arm", "s4r_arm", mat_latch, M4_r @ M_latch_open, smooth=True)
    _put(col4, "comp_zippo_magnets_latch", "s4r_lmag", mat_mag, M4_r @ M_latch_open)
    for k in ("zippo_liner_lid_front", "zippo_liner_lid_back", "zippo_top_pad"):
        _put(col4, k, f"s4r_{k}", mat_tpu, M4_r @ M_lid_138)
    M_kb = M4_r @ translate_mm(-65.0, 0.0, 0.0)
    for k, m in (
        ("top_r", mat_kb), ("bot_r", mat_kb), ("oem_r", mat_key), ("comp_encoder_tall_right", mat_knob),
        ("top_l", mat_kb), ("bot_l", mat_kb), ("oem_l", mat_key), ("comp_encoder_tall_left", mat_knob),
    ):
        _put(col4, k, f"s4r_{k}", m, M_kb, smooth=(k.startswith("top_") or k.startswith("bot_")))

    set_vis({"Studio", "Step4"})
    aim_cam(cam_o, (0.01, -0.96, 0.34), (0.01, 0.0, 0.135), lens=45.0)
    bpy.context.scene.render.filepath = str(out_dir / "step4.png")
    bpy.ops.render.render(write_still=True)

    print(f"Rendered all 4 installation preview panels to {out_dir}")


if __name__ == "__main__":
    main()
