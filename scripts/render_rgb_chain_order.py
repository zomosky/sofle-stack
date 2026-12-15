#!/usr/bin/env python3
"""Photorealistic 3D Blender Cycles renderer & engineering callout compositor for
BOTH Left (L-TOP) and Right (R-TOP) Sofle RGB v2.1 Improved 36-LED SK6812MINI-E chains (0 -> 35).

Usage:
  1. Render both 3D scenes in Blender (Metal GPU / CPU):
     /Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup \
       --python scripts/render_rgb_chain_order.py
  2. Composite high-DPI Left, Right, Dual-Hand poster & WebP assets for soldering_guide.html:
     .venv/bin/python scripts/render_rgb_chain_order.py --compose
"""

from __future__ import annotations

import colorsys
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC_JSON = ROOT / "pcb" / "spec" / "improved_sofle_v21_spec.json"
PCB_TEX_LEFT = ROOT / "pcb" / "docs" / "pcb_v4_bot_BCu.png"   # L-TOP
PCB_TEX_RIGHT = ROOT / "pcb" / "docs" / "pcb_v4_top_FCu.png"  # R-TOP

OUT_LEFT = ROOT / "renders" / "16_rgb_led_chain_order_left.png"
OUT_RIGHT = ROOT / "renders" / "17_rgb_led_chain_order_right.png"
OUT_DUAL = ROOT / "renders" / "16_rgb_led_chain_order.png"
WEBP_LEFT = ROOT / "pcb" / "docs" / "rgb_chain_left.webp"
WEBP_RIGHT = ROOT / "pcb" / "docs" / "rgb_chain_right.webp"

TMP_RAW = {
    "left": ROOT / "renders" / "_tmp_rgb_chain_left_cycles.png",
    "right": ROOT / "renders" / "_tmp_rgb_chain_right_cycles.png",
}
TMP_PROJ = {
    "left": ROOT / "renders" / "_tmp_rgb_chain_left_proj.json",
    "right": ROOT / "renders" / "_tmp_rgb_chain_right_proj.json",
}

BOARD_W_MM = 143.3702
BOARD_H_MM = 111.7500
PCB_THICK_MM = 1.60
SCALE = 0.001  # 1 mm -> 0.001 m

IMG_W = 2400
IMG_H = 1760

LANDMARK_KEYS_LEFT = {
    "D37": "状态灯",
    "D33": "底灯1",
    "D32": "底灯2",
    "D31": "底灯3",
    "D34": "底灯4",
    "D35": "底灯5",
    "D36": "底灯6",
    "SW6": "ESC",
    "SW5": "1",
    "SW4": "2",
    "SW3": "3",
    "SW2": "4",
    "SW1": "5",
    "SW18": "CAPS",
    "SW30": "CTRL",
    "SW29": "OPT",
    "SW28": "CMD",
    "SW27": "FUNC",
    "SW26": "SPC",
    "SW19": "END",
}

LANDMARK_KEYS_RIGHT = {
    "D37": "状态灯",
    "D33": "底灯1",
    "D32": "底灯2",
    "D31": "底灯3",
    "D34": "底灯4",
    "D35": "底灯5",
    "D36": "底灯6",
    "SW6": "BSPC",
    "SW5": "0",
    "SW4": "9",
    "SW3": "8",
    "SW2": "7",
    "SW1": "6",
    "SW18": "' (CAPS)",
    "SW30": "SHFT",
    "SW29": "OPT",
    "SW28": "CMD",
    "SW27": "RAISE",
    "SW26": "RET",
    "SW19": "END",
}


def chain_color_rgb(idx: int) -> tuple[float, float, float]:
    """Return vivid sRGB (0..1) color for LED index 0..35."""
    if idx == 0:
        return (0.0, 0.94, 1.0)  # Cyan-white: D37 Status Indicator
    if 1 <= idx <= 6:
        t = (idx - 1) / 5.0
        return (1.0, 0.72 - 0.18 * t, 0.06 + 0.06 * t)  # Warm Amber-Gold underglow loop
    t = (idx - 7) / 28.0
    hue = (0.02 + 0.84 * t) % 1.0
    r, g, b = colorsys.hsv_to_rgb(hue, 0.90, 1.0)
    return (r, g, b)


def load_chain_data(hand: str) -> dict:
    assert hand in ("left", "right")
    spec = json.loads(SPEC_JSON.read_text(encoding="utf-8"))
    comp_by_ref = {c["ref"]: c for c in spec["components"]}
    refs = spec["topology"]["sk6812_led_chain"]["full_sequential_order_refs"]
    is_left = hand == "left"
    key_map = LANDMARK_KEYS_LEFT if is_left else LANDMARK_KEYS_RIGHT

    def tx(x_nat: float) -> float:
        return (BOARD_W_MM - x_nat) if is_left else x_nat

    items = []
    for idx, ref in enumerate(refs):
        c = comp_by_ref[ref]
        led_pads = [p for p in c["pads"] if "led" in p.get("role", "") and p.get("layer") == "B.Cu"]
        lx_nat = sum(p["world_cad_mm"][0] for p in led_pads) / len(led_pads)
        ly_nat = sum(p["world_cad_mm"][1] for p in led_pads) / len(led_pads)
        sx_nat, sy_nat = c["cad_xy_mm"]

        rot_deg = ((180.0 - float(c["cad_rot_deg"])) % 360.0) if is_left else (float(c["cad_rot_deg"]) % 360.0)
        items.append(
            {
                "idx": idx,
                "ref": ref,
                "category": c["category"],
                "led_xy_mm": [tx(lx_nat), ly_nat],
                "sw_xy_mm": [tx(sx_nat), sy_nat],
                "rot_deg": rot_deg,
                "color_srgb": list(chain_color_rgb(idx)),
                "key_hint": key_map.get(ref, ""),
            }
        )

    extras = {}
    for k in ("U1", "R_LED", "J6", "J4", "J5"):
        if k in comp_by_ref:
            nx, ny = comp_by_ref[k]["cad_xy_mm"]
            extras[k] = [tx(nx), ny]

    loop = []
    for seg in spec["board_outline"]["outer_loop_cad"]:
        x0, y0 = seg["start_cad_mm"]
        loop.append([tx(x0), y0])
    if is_left:
        loop.reverse()

    return {"hand": hand, "leds": items, "extras": extras, "outline": loop}


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


# ==============================================================================
# Stage 1: Blender Cycles Photorealistic 3D Render (renders Left & Right)
# ==============================================================================
def render_single_hand_blender(hand: str) -> None:
    import bpy
    import bmesh
    from mathutils import Euler, Vector
    from bpy_extras.object_utils import world_to_camera_view

    data = load_chain_data(hand)
    tex_path = PCB_TEX_LEFT if hand == "left" else PCB_TEX_RIGHT
    is_left = hand == "left"

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    scene.render.engine = "CYCLES"
    scene.cycles.samples = 96
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.015
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3
    scene.cycles.transmission_bounces = 2
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "METAL"
        prefs.get_devices()
        gpu_found = any(d.type == "METAL" for d in prefs.devices)
        for d in prefs.devices:
            d.use = d.type == "METAL"
        scene.cycles.device = "GPU" if gpu_found else "CPU"
    except Exception:
        scene.cycles.device = "CPU"

    scene.render.resolution_x = IMG_W
    scene.render.resolution_y = IMG_H
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"

    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Punchy"
    except Exception:
        pass
    scene.view_settings.exposure = -0.35

    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.008, 0.011, 0.018, 1.0)
        bg.inputs["Strength"].default_value = 0.14

    col = bpy.data.collections.new(f"RGB_Chain_{hand}")
    scene.collection.children.link(col)

    cx_mm = BOARD_W_MM / 2.0
    cy_mm = BOARD_H_MM / 2.0

    def pt_world(x_mm: float, y_mm: float, z_mm: float) -> Vector:
        return Vector(((x_mm - cx_mm) * SCALE, (y_mm - cy_mm) * SCALE, z_mm * SCALE))

    # 1. Dark Matte Slate Studio Desk
    bpy.ops.mesh.primitive_plane_add(size=1.2, location=(0.0, 0.0, -2.4 * SCALE))
    desk = bpy.context.active_object
    mat_desk = bpy.data.materials.new("Mat_StudioDesk")
    bsdf_d = mat_desk.node_tree.nodes["Principled BSDF"]
    bsdf_d.inputs["Base Color"].default_value = (0.009, 0.011, 0.016, 1.0)
    bsdf_d.inputs["Roughness"].default_value = 0.44
    if "Specular IOR Level" in bsdf_d.inputs:
        bsdf_d.inputs["Specular IOR Level"].default_value = 0.45
    desk.data.materials.append(mat_desk)

    # 2. Real 1.6 mm FR4 3D PCB with 1:1 Gerber UV Texture
    mesh_pcb = bpy.data.meshes.new(f"SoflePCB_{hand}")
    obj_pcb = bpy.data.objects.new(f"SoflePCB_{hand}", mesh_pcb)
    col.objects.link(obj_pcb)

    bm = bmesh.new()
    top_verts = [bm.verts.new(pt_world(x, y, PCB_THICK_MM)) for x, y in data["outline"]]
    bot_verts = [bm.verts.new(pt_world(x, y, 0.0)) for x, y in data["outline"]]
    n_pts = len(top_verts)
    f_top = bm.faces.new(top_verts)
    f_bot = bm.faces.new(list(reversed(bot_verts)))
    side_faces = []
    for i in range(n_pts):
        j = (i + 1) % n_pts
        side_faces.append(bm.faces.new((bot_verts[i], bot_verts[j], top_verts[j], top_verts[i])))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for face in (f_top, f_bot):
        for loop in face.loops:
            vx_mm = loop.vert.co.x / SCALE + cx_mm
            vy_mm = loop.vert.co.y / SCALE + cy_mm
            loop[uv_layer].uv = (vx_mm / BOARD_W_MM, vy_mm / BOARD_H_MM)

    f_top.material_index = 0
    f_bot.material_index = 0
    for sf in side_faces:
        sf.material_index = 1
    bm.to_mesh(mesh_pcb)
    bm.free()

    mat_pcb_top = bpy.data.materials.new("Mat_PCB_Gerber")
    nt = mat_pcb_top.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    tex_node = nt.nodes.new("ShaderNodeTexImage")
    tex_node.image = bpy.data.images.load(str(tex_path))
    tex_node.extension = "CLIP"

    gam_node = nt.nodes.new("ShaderNodeGamma")
    gam_node.inputs["Gamma"].default_value = 1.85
    nt.links.new(tex_node.outputs["Color"], gam_node.inputs["Color"])
    nt.links.new(gam_node.outputs["Color"], bsdf.inputs["Base Color"])

    rgb2bw = nt.nodes.new("ShaderNodeRGBToBW")
    nt.links.new(tex_node.outputs["Color"], rgb2bw.inputs["Color"])

    ramp_met = nt.nodes.new("ShaderNodeValToRGB")
    ramp_met.color_ramp.elements[0].position = 0.38
    ramp_met.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    ramp_met.color_ramp.elements[1].position = 0.72
    ramp_met.color_ramp.elements[1].color = (0.72, 0.72, 0.72, 1.0)
    nt.links.new(rgb2bw.outputs["Val"], ramp_met.inputs["Fac"])
    nt.links.new(ramp_met.outputs["Color"], bsdf.inputs["Metallic"])

    ramp_rgh = nt.nodes.new("ShaderNodeValToRGB")
    ramp_rgh.color_ramp.elements[0].position = 0.25
    ramp_rgh.color_ramp.elements[0].color = (0.36, 0.36, 0.36, 1.0)
    ramp_rgh.color_ramp.elements[1].position = 0.72
    ramp_rgh.color_ramp.elements[1].color = (0.18, 0.18, 0.18, 1.0)
    nt.links.new(rgb2bw.outputs["Val"], ramp_rgh.inputs["Fac"])
    nt.links.new(ramp_rgh.outputs["Color"], bsdf.inputs["Roughness"])

    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.18
        bsdf.inputs["Coat Roughness"].default_value = 0.28

    mat_fr4_edge = bpy.data.materials.new("Mat_FR4_Edge")
    mat_fr4_edge.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.035, 0.038, 0.042, 1.0)
    mat_fr4_edge.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.65

    obj_pcb.data.materials.append(mat_pcb_top)
    obj_pcb.data.materials.append(mat_fr4_edge)

    # 3. Brass Standoffs
    mat_brass = bpy.data.materials.new("Mat_Brass")
    bsdf_b = mat_brass.node_tree.nodes["Principled BSDF"]
    bsdf_b.inputs["Base Color"].default_value = (0.78, 0.56, 0.20, 1.0)
    bsdf_b.inputs["Metallic"].default_value = 0.92
    bsdf_b.inputs["Roughness"].default_value = 0.25

    standoff_pts_nat = [(125.0, 96.0), (18.0, 100.0), (125.0, 32.0), (25.0, 18.0)]
    for i, (sx_n, sy_n) in enumerate(standoff_pts_nat):
        sx = (BOARD_W_MM - sx_n) if is_left else sx_n
        bpy.ops.mesh.primitive_cylinder_add(
            vertices=24, radius=2.2 * SCALE, depth=2.4 * SCALE, location=pt_world(sx, sy_n, -1.2)
        )
        bpy.context.active_object.data.materials.append(mat_brass)

    # 4. Shared SMD LED Body & Silver Lead Materials
    mat_led_body = bpy.data.materials.new("Mat_SK6812_Body")
    mat_led_body.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.86, 0.87, 0.88, 1.0)
    mat_led_body.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.30

    mat_solder = bpy.data.materials.new("Mat_HASL_Lead")
    bsdf_sl = mat_solder.node_tree.nodes["Principled BSDF"]
    bsdf_sl.inputs["Base Color"].default_value = (0.82, 0.84, 0.86, 1.0)
    bsdf_sl.inputs["Metallic"].default_value = 0.96
    bsdf_sl.inputs["Roughness"].default_value = 0.18

    def make_emissive_mat(name: str, rgb_srgb: list[float], strength: float) -> bpy.types.Material:
        mat = bpy.data.materials.new(name)
        b = mat.node_tree.nodes["Principled BSDF"]
        lin = (srgb_to_linear(rgb_srgb[0]), srgb_to_linear(rgb_srgb[1]), srgb_to_linear(rgb_srgb[2]), 1.0)
        b.inputs["Base Color"].default_value = lin
        b.inputs["Roughness"].default_value = 0.15
        b.inputs["Emission Color"].default_value = lin
        b.inputs["Emission Strength"].default_value = strength
        return mat

    # 5. Build All 36 3D SK6812MINI-E LEDs + Real Colored Spill Lights
    for item in data["leds"]:
        idx = item["idx"]
        lx, ly = item["led_xy_mm"]
        rot_rad = math.radians(item["rot_deg"])
        rgb = item["color_srgb"]
        is_ug = item["category"] == "underglow_led"

        mat_emit = make_emissive_mat(f"Mat_LED_Emit_{idx:02d}", rgb, 11.0 if not is_ug else 14.0)

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=pt_world(lx, ly, PCB_THICK_MM + 0.42))
        body = bpy.context.active_object
        body.scale = (3.4 * SCALE, 3.0 * SCALE, 0.85 * SCALE)
        body.rotation_euler = Euler((0.0, 0.0, rot_rad), "XYZ")
        body.data.materials.append(mat_led_body)

        for dx_l in (-2.2, 2.2):
            for dy_l in (-0.85, 0.85):
                rx = dx_l * math.cos(rot_rad) - dy_l * math.sin(rot_rad)
                ry = dx_l * math.sin(rot_rad) + dy_l * math.cos(rot_rad)
                bpy.ops.mesh.primitive_cube_add(
                    size=1.0, location=pt_world(lx + rx, ly + ry, PCB_THICK_MM + 0.18)
                )
                lead = bpy.context.active_object
                lead.scale = (1.1 * SCALE, 0.72 * SCALE, 0.34 * SCALE)
                lead.rotation_euler = Euler((0.0, 0.0, rot_rad), "XYZ")
                lead.data.materials.append(mat_solder)

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=pt_world(lx, ly, PCB_THICK_MM + 0.78))
        die = bpy.context.active_object
        die.scale = (2.2 * SCALE, 2.1 * SCALE, 0.34 * SCALE)
        die.rotation_euler = Euler((0.0, 0.0, rot_rad), "XYZ")
        die.data.materials.append(mat_emit)

        ldata = bpy.data.lights.new(name=f"Light_LED_{idx:02d}", type="POINT")
        ldata.energy = 0.008 if is_ug else 0.0048
        ldata.shadow_soft_size = 3.0 * SCALE
        ldata.color = (srgb_to_linear(rgb[0]), srgb_to_linear(rgb[1]), srgb_to_linear(rgb[2]))
        lobj = bpy.data.objects.new(name=f"Light_LED_{idx:02d}", object_data=ldata)
        lobj.location = pt_world(lx, ly, PCB_THICK_MM + 1.8)
        col.objects.link(lobj)

        if is_ug:
            udata = bpy.data.lights.new(name=f"Light_UG_{idx:02d}", type="POINT")
            udata.energy = 0.045
            udata.shadow_soft_size = 7.0 * SCALE
            udata.color = (srgb_to_linear(rgb[0]), srgb_to_linear(rgb[1]), srgb_to_linear(rgb[2]))
            uobj = bpy.data.objects.new(name=f"Light_UG_{idx:02d}", object_data=udata)
            uobj.location = pt_world(lx, ly, -0.7)
            col.objects.link(uobj)

    # 6. 3D Glowing Optical Data-Bus Curves + Arrows (0 -> 35)
    leds = data["leds"]

    def add_glow_segment(
        p0_mm: tuple[float, float],
        p1_mm: tuple[float, float],
        z_base: float,
        arch_z: float,
        radius_mm: float,
        rgb: list[float],
        name: str,
        dashed: bool = False,
        arrow: bool = True,
    ) -> None:
        mat_pipe = make_emissive_mat(f"Mat_Pipe_{name}", rgb, 4.2 if not dashed else 5.2)
        x0, y0 = p0_mm
        x1, y1 = p1_mm
        dist = math.hypot(x1 - x0, y1 - y0)
        if dist < 1e-3:
            return
        dx, dy = (x1 - x0) / dist, (y1 - y0) / dist
        trim = 2.1
        if dist > trim * 2.4:
            sx, sy = x0 + dx * trim, y0 + dy * trim
            ex, ey = x1 - dx * trim, y1 - dy * trim
        else:
            sx, sy, ex, ey = x0, y0, x1, y1

        if dashed:
            seg_len = math.hypot(ex - sx, ey - sy)
            n_dashes = max(3, int(seg_len / 4.2))
            for k in range(n_dashes):
                t0 = (k + 0.12) / n_dashes
                t1 = (k + 0.68) / n_dashes
                ax, ay = sx + (ex - sx) * t0, sy + (ey - sy) * t0
                bx, by = sx + (ex - sx) * t1, sy + (ey - sy) * t1
                za = z_base + arch_z * math.sin(math.pi * t0)
                zb = z_base + arch_z * math.sin(math.pi * t1)
                cdata = bpy.data.curves.new(f"Dash_{name}_{k}", type="CURVE")
                cdata.dimensions = "3D"
                cdata.bevel_depth = radius_mm * SCALE
                cdata.bevel_resolution = 4
                sp = cdata.splines.new("POLY")
                sp.points.add(1)
                p_a = pt_world(ax, ay, za)
                p_b = pt_world(bx, by, zb)
                sp.points[0].co = (p_a.x, p_a.y, p_a.z, 1.0)
                sp.points[1].co = (p_b.x, p_b.y, p_b.z, 1.0)
                cobj = bpy.data.objects.new(f"Dash_{name}_{k}", cdata)
                cobj.data.materials.append(mat_pipe)
                col.objects.link(cobj)
        else:
            cdata = bpy.data.curves.new(f"Pipe_{name}", type="CURVE")
            cdata.dimensions = "3D"
            cdata.bevel_depth = radius_mm * SCALE
            cdata.bevel_resolution = 5
            sp = cdata.splines.new("POLY")
            steps = 12
            sp.points.add(steps)
            for s in range(steps + 1):
                t = s / steps
                px = sx + (ex - sx) * t
                py = sy + (ey - sy) * t
                pz = z_base + arch_z * math.sin(math.pi * t)
                pw = pt_world(px, py, pz)
                sp.points[s].co = (pw.x, pw.y, pw.z, 1.0)
            cobj = bpy.data.objects.new(f"Pipe_{name}", cdata)
            cobj.data.materials.append(mat_pipe)
            col.objects.link(cobj)

        if arrow and dist >= 9.0:
            mx, my, mz = 0.5 * (sx + ex), 0.5 * (sy + ey), z_base + arch_z
            bpy.ops.mesh.primitive_cone_add(
                vertices=16, radius1=1.05 * SCALE, radius2=0.0, depth=2.8 * SCALE, location=pt_world(mx, my, mz)
            )
            cone = bpy.context.active_object
            direction = Vector((dx, dy, 0.0)).normalized()
            cone.rotation_mode = "QUATERNION"
            cone.rotation_quaternion = direction.to_track_quat("Z", "Y")
            cone.data.materials.append(mat_pipe)

    if "R_LED" in data["extras"]:
        add_glow_segment(
            tuple(data["extras"]["R_LED"]),
            tuple(leds[0]["led_xy_mm"]),
            z_base=PCB_THICK_MM + 1.2,
            arch_z=0.4,
            radius_mm=0.38,
            rgb=[0.0, 0.96, 1.0],
            name="IN_D37",
            dashed=False,
            arrow=False,
        )

    for i in range(len(leds) - 1):
        p0 = tuple(leds[i]["led_xy_mm"])
        p1 = tuple(leds[i + 1]["led_xy_mm"])
        dist = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        if i <= 5:
            z_base, arch_z, rad, dashed = PCB_THICK_MM + 1.8, (0.9 if dist > 35.0 else 0.45), 0.34, True
        elif i == 6:
            z_base, arch_z, rad, dashed = PCB_THICK_MM + 1.5, 0.6, 0.36, True
        else:
            z_base, arch_z, rad, dashed = PCB_THICK_MM + 1.05, (1.4 if dist > 26.0 else 0.32), 0.34, False
        c0, c1 = leds[i]["color_srgb"], leds[i + 1]["color_srgb"]
        cmid = [0.5 * (c0[k] + c1[k]) for k in range(3)]
        add_glow_segment(p0, p1, z_base=z_base, arch_z=arch_z, radius_mm=rad, rgb=cmid, name=f"{i:02d}_{i+1:02d}", dashed=dashed)

    # 7. Studio Three-Point Softbox Lighting (symmetric for Left / Right)
    def add_area_light(
        name: str, loc: tuple[float, float, float], target: tuple[float, float, float], energy: float, size: float, color: tuple[float, float, float]
    ) -> None:
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = color
        lo = bpy.data.objects.new(name=name, object_data=ld)
        lo.location = Vector(loc)
        lo.rotation_euler = (Vector(target) - lo.location).to_track_quat("-Z", "Y").to_euler()
        col.objects.link(lo)

    kx = -0.18 if is_left else 0.18
    add_area_light("KeyLight", (kx, 0.16, 0.22), (0.0, 0.0, 0.0), energy=1.65, size=0.26, color=(0.86, 0.92, 1.0))
    add_area_light("RimLight", (-kx, -0.18, 0.14), (0.0, 0.0, 0.0), energy=1.25, size=0.20, color=(1.0, 0.88, 0.76))
    add_area_light("FillLight", (0.0, 0.0, 0.35), (0.0, 0.0, 0.0), energy=0.38, size=0.36, color=(0.94, 0.96, 1.0))

    # 8. Overhead Telephoto Camera
    cam_data = bpy.data.cameras.new("MainCam")
    cam_data.lens = 115.0
    cam_data.sensor_width = 36.0
    cam_obj = bpy.data.objects.new("MainCam", cam_data)
    col.objects.link(cam_obj)
    scene.camera = cam_obj

    cam_loc = Vector((0.0, -0.036, 0.615))
    cam_tgt = Vector((0.0, -0.002, 0.001))
    cam_obj.location = cam_loc
    cam_obj.rotation_euler = (cam_tgt - cam_loc).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()

    def project_px(x_mm: float, y_mm: float, z_mm: float) -> list[float]:
        co_2d = world_to_camera_view(scene, cam_obj, pt_world(x_mm, y_mm, z_mm))
        return [round(float(co_2d.x * IMG_W), 2), round(float((1.0 - co_2d.y) * IMG_H), 2)]

    proj = {"hand": hand, "img_w": IMG_W, "img_h": IMG_H, "leds": [], "extras": {}}
    for item in leds:
        lx, ly = item["led_xy_mm"]
        sx, sy = item["sw_xy_mm"]
        proj["leds"].append(
            {
                **item,
                "led_px": project_px(lx, ly, PCB_THICK_MM + 0.95),
                "sw_px": project_px(sx, sy, PCB_THICK_MM + 0.4),
            }
        )
    for k, (ex, ey) in data["extras"].items():
        proj["extras"][k] = project_px(ex, ey, PCB_THICK_MM + 0.5)

    TMP_RAW[hand].parent.mkdir(parents=True, exist_ok=True)
    TMP_PROJ[hand].write_text(json.dumps(proj, indent=2, ensure_ascii=False), encoding="utf-8")
    scene.render.filepath = str(TMP_RAW[hand])
    bpy.ops.render.render(write_still=True)
    print(f"[Blender] Rendered {hand} -> {TMP_RAW[hand]}")


def run_blender_render() -> None:
    render_single_hand_blender("left")
    render_single_hand_blender("right")


# ==============================================================================
# Stage 2: Crisp Engineering Callout Badges, Dual-Hand Poster & WebP Assets
# ==============================================================================
def _load_fonts():
    from PIL import ImageFont

    font_cjk_path = "/System/Library/Fonts/Hiragino Sans GB.ttc"
    font_lat_bold = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
    if not Path(font_cjk_path).exists():
        font_cjk_path = "/System/Library/Fonts/STHeiti Medium.ttc"

    def f_cjk(sz: int) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(font_cjk_path, sz)

    def f_num(sz: int) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(font_lat_bold, sz) if Path(font_lat_bold).exists() else f_cjk(sz)

    return f_cjk, f_num


def compose_board_overlay(hand: str):
    """Return RGBA image with crisp LED badges & jumper callouts composited onto the raw Cycles render."""
    from PIL import Image, ImageDraw

    f_cjk, f_num = _load_fonts()
    im = Image.open(TMP_RAW[hand]).convert("RGBA")
    proj = json.loads(TMP_PROJ[hand].read_text(encoding="utf-8"))
    w, h = im.size
    is_left = hand == "left"
    sgn = 1 if is_left else -1

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    extra_style = {
        "J6": ("DATA IN (J6)", (58 * sgn, -42), (0, 240, 255)),
        "J4": ("J4→底灯", (-52 * sgn, -32), (255, 180, 30)),
        "J5": ("J5→轴灯", (-82 * sgn, 22), (255, 120, 90)),
    }
    for k, (label, (ox, oy), col_rgb) in extra_style.items():
        if k not in proj["extras"]:
            continue
        ex, ey = proj["extras"][k]
        tx, ty = ex + ox, ey + oy
        draw.line([ex, ey, tx, ty], fill=(*col_rgb, 210), width=2)
        draw.ellipse([ex - 5, ey - 5, ex + 5, ey + 5], fill=(*col_rgb, 255))
        bb = draw.textbbox((0, 0), label, font=f_cjk(16))
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        pad_x, pad_y = 8, 4
        rx0 = tx - tw / 2 - pad_x
        ry0 = ty - th / 2 - pad_y
        draw.rounded_rectangle(
            [rx0, ry0, rx0 + tw + pad_x * 2, ry0 + th + pad_y * 2],
            radius=8,
            fill=(10, 14, 22, 230),
            outline=(*col_rgb, 220),
            width=2,
        )
        draw.text((rx0 + pad_x - bb[0], ry0 + pad_y - bb[1]), label, font=f_cjk(16), fill=(*col_rgb, 255))

    ug_offsets = {
        "D37": (58 * sgn, -10),
        "D33": (62 * sgn, -16),
        "D32": (64 * sgn, -12),
        "D31": (-62 * sgn, -16),
        "D34": (66 * sgn, -16),
        "D35": (6 * sgn, 48),
        "D36": (-46 * sgn, 44),
    }

    for item in proj["leds"]:
        idx = item["idx"]
        ref = item["ref"]
        is_ug = item["category"] == "underglow_led"
        lx, ly = item["led_px"]
        sx, sy = item["sw_px"]
        rgb_255 = tuple(int(round(c * 255)) for c in item["color_srgb"])

        if is_ug:
            dx, dy = ug_offsets.get(ref, (0, -44))
            bx, by = lx + dx, ly + dy
        else:
            if ref == "SW27":
                bx, by = sx - 12 * sgn, sy + 20
            elif ref == "SW26":
                bx, by = sx + 14 * sgn, sy + 18
            else:
                bx, by = sx, sy + 6

        draw.line([bx, by, lx, ly], fill=(*rgb_255, 195), width=2)
        draw.ellipse([lx - 4, ly - 4, lx + 4, ly + 4], fill=(255, 255, 255, 220), outline=(*rgb_255, 255), width=2)

        rad = 22 if is_ug or idx in (0, 7, 9, 35) else 20
        draw.ellipse([bx - rad - 3, by - rad - 3, bx + rad + 3, by + rad + 3], fill=(*rgb_255, 58))
        draw.ellipse(
            [bx - rad, by - rad, bx + rad, by + rad],
            fill=(11, 15, 23, 240),
            outline=(*rgb_255, 255),
            width=3,
        )

        num_str = str(idx)
        nf = f_num(22 if len(num_str) == 1 else 20)
        bb = draw.textbbox((0, 0), num_str, font=nf)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        draw.text((bx - tw / 2 - bb[0], by - th / 2 - bb[1] - 1), num_str, font=nf, fill=(255, 255, 255, 255))

        hint = item["key_hint"]
        tag = f"{ref} {hint}".strip() if hint else ref
        tf = f_cjk(14) if any(ord(ch) > 127 for ch in tag) else f_num(14)
        tbb = draw.textbbox((0, 0), tag, font=tf)
        ttw, tth = tbb[2] - tbb[0], tbb[3] - tbb[1]
        ty = by + rad + 4
        px_pad, py_pad = 6, 3
        tx0 = bx - ttw / 2 - px_pad
        draw.rounded_rectangle(
            [tx0, ty, tx0 + ttw + px_pad * 2, ty + tth + py_pad * 2],
            radius=6,
            fill=(10, 14, 21, 225),
            outline=(*rgb_255, 165),
            width=1,
        )
        draw.text(
            (tx0 + px_pad - tbb[0], ty + py_pad - tbb[1]),
            tag,
            font=tf,
            fill=(235, 242, 255, 255) if not is_ug else (255, 222, 138, 255),
        )

    return Image.alpha_composite(im, overlay)


def add_header_footer(base_im, title: str, subtitle: str):
    from PIL import Image, ImageDraw

    f_cjk, f_num = _load_fonts()
    w, h = base_im.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    header_h = 132
    draw.rectangle([0, 0, w, header_h], fill=(9, 12, 18, 226))
    draw.line([0, header_h, w, header_h], fill=(48, 62, 86, 255), width=2)
    draw.text((52, 22), title, font=f_cjk(36), fill=(242, 246, 255, 255))
    draw.text((52, 78), subtitle, font=f_cjk(21), fill=(158, 174, 198, 255))

    footer_y = h - 126
    draw.rectangle([0, footer_y, w, h], fill=(9, 12, 18, 230))
    draw.line([0, footer_y, w, footer_y], fill=(48, 62, 86, 255), width=2)

    legend_items = [
        ((0, 240, 255), "0", "内侧状态灯 D37（Caps / 切层 / 配对 / 低电）"),
        ((255, 176, 18), "1–6", "6 颗底部底灯环路（D33→D32→D31→D34→D35→D36，底面发光）"),
        ((255, 92, 118), "7–35", "29 颗热插拔轴灯蛇形链（SW30 起步 → 逐列折返 → SW19 终点）"),
    ]
    lx_cur = 52
    for rgb_c, badge_txt, desc in legend_items:
        bw = 56 if len(badge_txt) <= 2 else 74
        draw.rounded_rectangle(
            [lx_cur, footer_y + 20, lx_cur + bw, footer_y + 54],
            radius=17,
            fill=(16, 22, 32, 240),
            outline=(*rgb_c, 255),
            width=3,
        )
        bb = draw.textbbox((0, 0), badge_txt, font=f_num(20))
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        draw.text(
            (lx_cur + (bw - tw) / 2 - bb[0], footer_y + 20 + (34 - th) / 2 - bb[1]),
            badge_txt,
            font=f_num(20),
            fill=(255, 255, 255, 255),
        )
        draw.text((lx_cur + bw + 12, footer_y + 25), desc, font=f_cjk(20), fill=(224, 232, 246, 255))
        lx_cur += bw + 12 + int(draw.textlength(desc, font=f_cjk(20))) + 38

    draw.text(
        (52, footer_y + 74),
        "焊接排错速查：若从第 N 颗开始往后全部不亮 → 优先检查第 N-1 颗灯珠的 DOUT 脚与第 N 颗的 DIN 脚虚焊/连锡，以及 J6(0前) / J4(1前) / J5(7前) 默认铜桥。",
        font=f_cjk(20),
        fill=(148, 206, 255, 255),
    )

    return Image.alpha_composite(base_im.convert("RGBA"), overlay).convert("RGB")


def run_compose() -> None:
    from PIL import Image, ImageDraw

    f_cjk, _ = _load_fonts()

    board_l = compose_board_overlay("left")
    board_r = compose_board_overlay("right")

    # 1. Individual Full-Res Left & Right Renders
    final_l = add_header_footer(
        board_l,
        "Sofle RGB v2.1 改进版 — 左手 (L-TOP) 36 颗 SK6812MINI-E 灯链顺序图 (0 → 35)",
        "左手主手 Central 顶视图 · 数据流：U1.P0.06 → R_LED(330Ω) → J6 → [0]D37 → J4 → [1..6]底灯 → J5 → [7..35]轴灯",
    )
    final_r = add_header_footer(
        board_r,
        "Sofle RGB v2.1 改进版 — 右手 (R-TOP) 36 颗 SK6812MINI-E 灯链顺序图 (0 → 35)",
        "右手副手 Peripheral 顶视图 · 与左手水平镜像且序号 0→35 完全一致（BATT 查电时 1–5 在左手，6–0 在右手）",
    )
    final_l.save(OUT_LEFT, quality=95)
    final_r.save(OUT_RIGHT, quality=95)
    print(f"[Compose] Saved Left -> {OUT_LEFT}")
    print(f"[Compose] Saved Right -> {OUT_RIGHT}")

    # 2. Compact WebP copies for offline embedding into soldering_guide.html
    for src_im, wp in ((final_l, WEBP_LEFT), (final_r, WEBP_RIGHT)):
        resized = src_im.resize((1600, int(1600 * IMG_H / IMG_W)), Image.Resampling.LANCZOS)
        resized.save(wp, format="WEBP", quality=88, method=6)
        print(f"[Compose] Saved WebP -> {wp} ({wp.stat().st_size // 1024} KB)")

    # 3. Side-by-Side Dual-Hand Split Poster (2880 x 1380)
    # Crop tight around the PCB area from each 2400x1760 board render
    crop_box = (200, 140, 2200, 1610)  # 2000 x 1470 per half
    cl = board_l.crop(crop_box).resize((1380, 1014), Image.Resampling.LANCZOS)
    cr = board_r.crop(crop_box).resize((1380, 1014), Image.Resampling.LANCZOS)

    dual_w, dual_h = 2880, 1340
    canvas = Image.new("RGBA", (dual_w, dual_h), (12, 15, 22, 255))
    canvas.paste(cl, (36, 166))
    canvas.paste(cr, (dual_w - 36 - 1380, 166))

    d = ImageDraw.Draw(canvas)
    # Subtle center split divider + Left/Right pill headers
    d.line([dual_w // 2, 156, dual_w // 2, dual_h - 140], fill=(42, 54, 74, 180), width=2)
    for cx, txt, col in (
        (36 + 690, "左手主手 · LEFT (L-TOP) · ESC 1 2 3 4 5 / CAPS", (56, 189, 248)),
        (dual_w - 36 - 690, "右手副手 · RIGHT (R-TOP) · 6 7 8 9 0 BSPC / '", (251, 191, 36)),
    ):
        bb = d.textbbox((0, 0), txt, font=f_cjk(22))
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        d.rounded_rectangle(
            [cx - tw / 2 - 18, 146, cx + tw / 2 + 18, 184],
            radius=12,
            fill=(14, 19, 29, 235),
            outline=(*col, 210),
            width=2,
        )
        d.text((cx - tw / 2 - bb[0], 146 + (38 - th) / 2 - bb[1]), txt, font=f_cjk(22), fill=(*col, 255))

    final_dual = add_header_footer(
        canvas,
        "Sofle RGB v2.1 改进版 — 左/右手双半 36 颗 SK6812MINI-E 灯链真实渲染顺序图 (0 → 35)",
        "左右手可逆单板对称布局 · 数据链均为：U1.P0.06 → R_LED(330Ω) → J6 → [0]D37 → J4 → [1..6]底灯 → J5 → [7..35]轴灯",
    )
    final_dual.save(OUT_DUAL, quality=95)
    print(f"[Compose] Saved Dual-Hand Poster -> {OUT_DUAL}")


if __name__ == "__main__":
    if "--compose" in sys.argv:
        run_compose()
    else:
        run_blender_render()
