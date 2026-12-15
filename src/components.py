"""Dimensionally accurate virtual electronic components, switches, Cherry/OEM keycaps,
magnets, semicircular silicone feet, and M2 fasteners for Blender rendering and
automated BVH interference verification.
"""

from __future__ import annotations

import math
from typing import Any

from build123d import (
    Axis,
    Box,
    BuildLine,
    BuildPart,
    BuildSketch,
    Circle,
    Cone,
    Compound,
    Cylinder,
    Location,
    Locations,
    Mode,
    Part,
    Plane,
    Polyline,
    Rectangle,
    RectangleRounded,
    Sphere,
    Spline,
    extrude,
    loft,
    make_face,
    mirror,
)

from src.case_bottom import build_reset_button
from src.config import CaseConfig, load_pcb_smd_components
from src.outline import build_pcb_face


def _mirror_if_left(part: Part, geom: dict[str, Any], hand: str) -> Part:
    if hand == "left":
        w = geom["pcb_bbox_mm"]["width"]
        return mirror(part, about=Plane.YZ.offset(w / 2.0))
    return part


def build_pcb_solid(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Exact 1.6mm Sofle RGB v2.1 PCB with all 7 official mounting holes drilled."""
    face = build_pcb_face(geom)
    pcb = extrude(face.moved(Location((0.0, 0.0, -cfg.pcb_thickness))), amount=cfg.pcb_thickness)
    with BuildPart() as bp_holes:
        for h in geom["mounting_holes"]:
            hx, hy = h["cad_xy"]
            dia = h.get("drill_diameter") or 2.2
            with Locations((hx, hy, -cfg.pcb_thickness / 2.0)):
                Cylinder(radius=dia / 2.0, height=cfg.pcb_thickness + 2.0)
    pcb = pcb.cut(bp_holes.part)
    return _mirror_if_left(pcb, geom, hand)


def build_hotswap_sockets(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """29 Kailh MX hotswap sockets + solder pins/legs on PCB underside (Z = -1.60 .. -3.95 mm)."""
    hs_h = 2.35  # generous real envelope including solder legs/pins below 1.60 mm PCB
    with BuildPart() as bp:
        for sw in geom["switches"]:
            cx, cy = sw["cad_xy"]
            rot = sw["cad_rot_deg"]
            # Kailh MX hotswap envelope: ~13.8 x 4.7 mm offset ~3.8 mm from switch center
            rad = math.radians(rot)
            ox = -3.8 * math.sin(rad)
            oy = 3.8 * math.cos(rad)
            with Locations(Location((cx + ox, cy + oy, -cfg.pcb_thickness - hs_h / 2.0), (0, 0, rot))):
                Box(13.8, 4.7, hs_h)
    return _mirror_if_left(bp.part, geom, hand)


def build_controller_assembly(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Low-profile/trimmed 12P female pin headers (x2) + face-down nice!nano v2 / nRF52840 + USB-C."""
    ctrl = geom["controllers"][0]["pad_bbox_cad"]
    cx = ctrl["cx"]
    cy = ctrl["cy"]
    h_hdr = cfg.controller_header_h   # 5.60 mm low-profile/trimmed 12P socket
    t_mcu = cfg.controller_pcb_thick  # 1.60 mm -> MCU sits Z = 5.60 .. 7.20 mm

    with BuildPart() as bp:
        # Two 12P female pin header strips (2.54 x 30.5 x h_hdr mm, spaced 15.24 mm apart)
        for dx in (-7.62, 7.62):
            with Locations((cx + dx, cy, h_hdr / 2.0)):
                Box(2.54, 30.5, h_hdr)
        # nice!nano v2 PCB (18.0 x 33.3 x 1.6 mm) seated on top of headers (Z = 5.60 .. 7.20)
        with Locations((cx, cy + 1.0, h_hdr + t_mcu / 2.0)):
            Box(18.0, 33.3, t_mcu)
        # Face-down USB-C metal shell (9.0 x 7.5 x 3.2 mm) hanging below MCU PCB at top edge
        # Center Z = 5.60 - 1.60 = 4.00 mm (== cfg.usbc_center_z), front face at Y = 109.75 mm
        with Locations((cx, cy + 1.0 + 33.3 / 2.0 - 2.6, h_hdr - 1.6)):
            Box(9.0, 7.5, 3.2)
    return _mirror_if_left(bp.part, geom, hand)


def build_oled_module(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """4P female header + 0.91" SSD1306 OLED PCB + active display glass under internal 40x16 acrylic."""
    oled_hdr = geom["oled_headers"][0]["pad_bbox_cad"]
    cx = oled_hdr["cx"] + cfg.oled_center_offset_x
    hy = oled_hdr["cy"]  # 72.15
    cy = hy + cfg.oled_center_offset_y  # 89.50
    # OLED carrier sits cleanly above nice!nano (Z = 5.60 + 1.60 + 0.50 = 7.70 mm):
    #   Carrier PCB:  Z = 7.70 .. 8.90 mm
    #   Active glass: Z = 8.90 .. 10.20 mm (clears internal 40x16x1.5 acrylic at 10.90 by 0.70 mm!)
    z_oled_bot = cfg.oled_bottom_z  # 7.70 mm
    with BuildPart() as bp:
        # 4P female header + pin stack (10.2 x 2.54 mm, Z = 0 .. z_oled_bot)
        with Locations((cx, hy, z_oled_bot / 2.0)):
            Box(10.2, 2.54, z_oled_bot)
        # SSD1306 carrier PCB (12.0 x 38.0 x 1.2 mm, Z = 7.70 .. 8.90 mm)
        with Locations((cx, cy - 1.0, z_oled_bot + 0.60)):
            Box(12.0, 38.0, 1.2)
        # Active OLED glass panel (11.5 x 29.0 x 1.3 mm, Z = 8.90 .. 10.20 mm)
        with Locations((cx, cy, z_oled_bot + 1.20 + 0.65)):
            Box(11.5, 29.0, 1.3)
    return _mirror_if_left(bp.part, geom, hand)


def build_ports_and_switches(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Exact-aligned hollow TRRS jack (MJ-4PP-9 at Y=59.35, Z=2.50 with Φ3.50x11.5 female bore)
    + PCB-underside 3x6x2.5 mm SMD tactile Reset button RSW1.
    """
    trrs_x = geom["trrs"][0]["cad_xy"][0]
    trrs_y = cfg.trrs_center_y  # 59.35 mm (exact MJ-4PP-9 barrel centerline from KiCad!)
    trrs_z = cfg.trrs_center_z  # 2.50 mm
    rx, ry = cfg.reset_bottom_xy  # (7.90, 69.25) on PCB underside facing -Z!
    with BuildPart() as bp:
        # TRRS jack body (12.0 along X x 6.0 along Y x 5.0 tall, centered at Y=59.35, Z=2.50)
        with Locations((trrs_x + 6.0, trrs_y, trrs_z)):
            Box(12.0, 6.0, 5.0)
        # TRRS cylindrical bushing poking to inner PCB edge (X = 4.90 .. 7.90)
        with Locations(Location((trrs_x + 0.5, trrs_y, trrs_z), (0, 90, 0))):
            Cylinder(radius=2.5, height=3.0)
        # Real hollow Φ3.50 x 11.50 mm female 3.5 mm jack bore (X = 4.90 .. 16.40 mm)
        bore_x0 = trrs_x - 1.00  # 4.90 mm front bushing face
        bore_len = cfg.trrs_jack_bore_depth + 0.20
        with Locations(Location((bore_x0 - 0.20 + bore_len / 2.0, trrs_y, trrs_z), (0, 90, 0))):
            Cylinder(radius=cfg.trrs_jack_bore_dia / 2.0, height=bore_len, mode=Mode.SUBTRACT)
        # 3x6x2.5 mm SMD tactile switch RSW1 on PCB underside facing -Z:
        #   Switch body (3.0 x 6.0 x 1.8 mm): Z = -1.60 .. -3.40 mm
        #   Actuator button (1.6 x 3.2 x 0.7 mm): Z = -3.40 .. -4.10 mm
        z_pcb = -cfg.pcb_thickness  # -1.60 mm
        body_h = 1.80
        btn_h = cfg.rsw1_actual_height - body_h  # 0.70 mm (tip at Z = -4.10 mm)
        with Locations((rx, ry, z_pcb - body_h / 2.0)):
            Box(3.0, 6.0, body_h)
        with Locations((rx, ry, z_pcb - body_h - btn_h / 2.0)):
            Box(1.6, 3.2, btn_h)
    return _mirror_if_left(bp.part, geom, hand)


def build_reset_button_assembled(
    geom: dict[str, Any],
    cfg: CaseConfig,
    hand: str = "right",
    pressed_mm: float = 0.0,
) -> Part:
    """Captive recessed Reset plunger seated inside the bottom shell at RSW1 (7.90, 69.25).

    At rest (`pressed_mm = 0.0`), button face sits at Z = -12.35 mm (0.45 mm sub-flush)
    and upper stem sits at Z = -4.40 mm (0.30 mm resting air gap below RSW1 tip at -4.10 mm).
    """
    rx, ry = cfg.reset_bottom_xy
    z_base = cfg.bottom_outer_z + cfg.reset_plunger_recess + pressed_mm
    plunger = build_reset_button(cfg).moved(Location((rx, ry, z_base)))
    return _mirror_if_left(plunger, geom, hand)


def build_trrs_plug(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Mated 3.5 mm TRRS plug barrel (Φ8.40 mm) extending outward along -X at Y=59.35, Z=2.50
    for concentric BVH clearance verification through the curved inner wall.
    """
    trrs_x = geom["trrs"][0]["cad_xy"][0]  # 5.90 mm
    trrs_y = cfg.trrs_center_y             # 59.35 mm
    trrs_z = cfg.trrs_center_z             # 2.50 mm
    r_barrel = cfg.trrs_plug_barrel_dia / 2.0  # 4.20 mm (Φ8.40 mm molded plug barrel)
    # Plane with z_dir = (-1, 0, 0) so positive extrude goes -X (outward away from PCB)
    plug_plane = Plane(origin=(trrs_x - 0.8, 0.0, 0.0), x_dir=(0.0, -1.0, 0.0), z_dir=(-1.0, 0.0, 0.0))
    with BuildPart() as bp:
        # 3.5 mm metal TRRS shaft seated inside MJ-4PP-9 jack (X = 5.1 .. 16.1 mm)
        with BuildSketch(plug_plane):
            with Locations((-trrs_y, trrs_z)):
                Circle(1.75)
        extrude(amount=-11.0)
        # Thick molded Φ8.40 mm TRRS plug barrel extending outward (X = 5.1 -> -16.9 mm)
        with BuildSketch(plug_plane):
            with Locations((-trrs_y, trrs_z)):
                Circle(r_barrel)
        extrude(amount=22.0)
        # Cable strain relief tail (Φ4.60 mm, X = -16.9 -> -26.9 mm)
        sr_plane = Plane(origin=(trrs_x - 22.8, 0.0, 0.0), x_dir=(0.0, -1.0, 0.0), z_dir=(-1.0, 0.0, 0.0))
        with BuildSketch(sr_plane):
            with Locations((-trrs_y, trrs_z)):
                Circle(2.30)
        extrude(amount=10.0)
    return _mirror_if_left(bp.part, geom, hand)


def build_alps_switch(
    geom: dict[str, Any],
    cfg: CaseConfig,
    hand: str = "right",
    state: str = "on",
) -> Part:
    """Exact official ALPS Alpine SSSS811101 SMD slide power switch mounted on PCB underside.

    - Body: 6.70 (X) x 2.60 (Y) x 1.40 (Z) mm at Z = -1.60 .. -3.00 mm, front flush at Y = 109.425 mm
    - Actuator knob: 1.10 (X) x 1.50 (Y) x 1.10 (Z) mm at Z = -2.85 .. -1.75 mm, Y = 109.425 .. 110.925 mm
    - Stroke: 1.50 mm -> ON = 17.60 mm, OFF = 19.10 mm
    """
    if state not in ("on", "off"):
        raise ValueError(f"state must be 'on' or 'off', got {state!r}")
    cx = cfg.alps_center_x               # 18.35 mm
    y_front = cfg.alps_pcb_front_y       # 109.425 mm
    z_pcb = -cfg.pcb_thickness           # -1.60 mm
    dx_knob = (-cfg.alps_travel / 2.0) if state == "on" else (cfg.alps_travel / 2.0)

    with BuildPart() as bp:
        # Switch body (Y = 106.825 .. 109.425, Z = -3.00 .. -1.60)
        with Locations((cx, y_front - cfg.alps_body_d / 2.0, z_pcb - cfg.alps_body_h / 2.0)):
            Box(cfg.alps_body_w, cfg.alps_body_d, cfg.alps_body_h)
        # Actuator knob protruding +Y (Y = 109.425 .. 110.925, Z = -2.85 .. -1.75)
        knob_cz = z_pcb - cfg.alps_body_h / 2.0  # -2.30 mm
        with Locations((cx + dx_knob, y_front + cfg.alps_knob_len / 2.0, knob_cz)):
            Box(cfg.alps_knob_w, cfg.alps_knob_len, cfg.alps_knob_h)
    return _mirror_if_left(bp.part, geom, hand)


def build_underside_parts(
    geom: dict[str, Any],
    cfg: CaseConfig,
    hand: str = "right",
    switch_state: str = "on",
) -> Part:
    """Real PCB-underside white MX1.25 2P battery socket + mated plug (18.4, 98.5, Z=-1.6..-5.2)
    and exact ALPS Alpine SSSS811101 SMD slide power switch (body Z=-1.6..-3.0, front Y=109.425).
    """
    mx, my = cfg.mx125_socket_xy  # (18.40, 98.50)
    z_pcb = -cfg.pcb_thickness    # -1.60 mm
    with BuildPart() as bp:
        # White MX1.25 2P vertical battery socket + mated JST plug (6.0 x 5.2 x 3.6 mm -> Z = -1.60 .. -5.20)
        mx_h = 3.60
        with Locations((mx, my, z_pcb - mx_h / 2.0)):
            Box(6.0, 5.2, mx_h)
    mx125_part = _mirror_if_left(bp.part, geom, hand)
    alps_part = build_alps_switch(geom, cfg, hand, state=switch_state)
    return Compound(children=[mx125_part, alps_part])


def _build_power_slider_base(cfg: CaseConfig) -> tuple[Part, float, float]:
    """Shared anti-fall-out power slider chassis (front-face-down on Z = 0, H = 23.30 mm, 0 supports!):
      1. Snag-free dead-flat Layer-1 front thumb tab (Y = 119.80..117.20, 5.40 x 3.85 mm)
         with 3 crisp 0.25 mm 90-deg recessed V-grooves for rock-solid first-layer bed adhesion.
      2. 45-deg wing flare (Y = 117.20..113.40) -> 13.00 mm guided sled (Y = 113.40..109.25).
      3. Deep 45-deg rear locking hook (Z = -8.45, 2.45 mm deep behind Y = 109.50 step, 0.15 mm
         glide on -8.60 floor) + extended 12.75 mm rear anti-tipping anchor ski (Y = 106.50..96.50,
         Z = -8.45..-6.30 -> 1.10 mm clear under MX1.25 2P plug, CG firmly inside bottom shell!).
      4. Full-height 45-deg anti-lift PCB lock block (W = 9.60, Y = 106.50..101.80, Z_top = -1.85 ->
         0.25 mm below rigid PCB -1.60, capping lift to 0.25 mm vs 2.45 mm hook = 10x safety!).
      5. Dual 45-deg front-of-PCB bumpers (X = ±4.75, Y_back = 110.35, Z_top = -0.35).
    Returns (body, y_front, z_sled).
    """
    z_bot = cfg.power_slider_z_bot                       # -5.85
    z_sled = cfg.power_slider_z_sled_top                 # -3.40
    z_tab_top = cfg.power_slider_tab_z_top               # -2.00
    z_bump_top = cfg.power_slider_bumper_z_top           # -0.35
    z_hook_bot = cfg.power_slider_hook_z_bot             # -8.45
    z_al_top = cfg.power_slider_antilift_z_top           # -1.85
    z_ski_top = cfg.power_slider_ski_z_top               # -6.30

    hw_tab = cfg.power_slider_tab_w / 2.0                # 2.70
    hw_sled = cfg.power_slider_sled_w / 2.0              # 6.50 (13.00 mm sled)
    cham_side = 1.10
    hw_hook = min(cfg.power_slider_hook_w / 2.0, hw_sled - cham_side)  # 5.40 (10.80 mm hook & ski)
    hw_al = cfg.power_slider_antilift_w / 2.0            # 4.80 (9.60 mm anti-lift block)

    y_front = cfg.power_slider_front_y                   # 119.80
    y_tab_back = 117.20                                  # preserves exact 113.40 flare & arch fit!
    y_flare_back = y_tab_back - (hw_sled - hw_tab)       # 113.40 (exact 45-deg wing flare!)
    y_hook_front = cfg.power_slider_hook_y_range[1]      # 109.25 (0.25 mm behind Y=109.50 step)
    y_hook_ramp_end = y_hook_front - (z_bot - z_hook_bot)  # 106.65 (exact 45-deg hook ramp!)
    y_al_front = cfg.power_slider_antilift_y_front       # 106.50 (>=0.32 mm behind back-mount ALPS)
    y_al_ramp_end = y_al_front - (z_al_top - z_sled)     # 104.95 (exact 45-deg anti-lift ramp!)
    y_al_back = cfg.power_slider_antilift_y_back         # 101.80 (0.70 mm ahead of MX1.25 101.10)
    y_ski_back = cfg.power_slider_ski_y_back             # 96.50 (12.75 mm extended tail!)

    def xz_plane(y_val: float) -> Plane:
        return Plane(origin=(0.0, y_val, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))

    c_tab = 0.35
    tab_pts = [
        (-hw_tab + c_tab, z_bot),
        (hw_tab - c_tab, z_bot),
        (hw_tab, z_bot + c_tab),
        (hw_tab, z_tab_top),
        (-hw_tab, z_tab_top),
        (-hw_tab, z_bot + c_tab),
    ]
    sled_pts = [
        (-hw_sled + cham_side, z_bot),
        (hw_sled - cham_side, z_bot),
        (hw_sled, z_bot + cham_side),
        (hw_sled, z_sled),
        (-hw_sled, z_sled),
        (-hw_sled, z_bot + cham_side),
    ]

    # 1. Dead-flat snag-free front thumb tab (Y = 119.80 -> 117.20)
    with BuildPart() as bp_tab:
        with BuildSketch(xz_plane(y_front)):
            with BuildLine():
                Polyline(*tab_pts, close=True)
            make_face()
        extrude(amount=(y_front - y_tab_back))
    body = bp_tab.part

    # 2. 45-deg self-supporting wing flare (Y = 117.20 -> 113.40)
    with BuildPart() as bp_flare:
        with BuildSketch(xz_plane(y_tab_back)):
            with BuildLine():
                Polyline(*tab_pts, close=True)
            make_face()
        with BuildSketch(xz_plane(y_flare_back)):
            with BuildLine():
                Polyline(*sled_pts, close=True)
            make_face()
        loft(ruled=True)
    body = body.fuse(bp_flare.part)

    # 3. Guided sled body (Y = 113.40 -> 109.25)
    with BuildPart() as bp_sled:
        with BuildSketch(xz_plane(y_flare_back)):
            with BuildLine():
                Polyline(*sled_pts, close=True)
            make_face()
        extrude(amount=(y_flare_back - y_hook_front))
    body = body.fuse(bp_sled.part)

    # 4. Unified deep 45-deg rear locking hook + extended 12.75 mm anchor ski (Y = 109.25 -> 96.50)
    hook_yz = Plane(origin=(-hw_hook, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
    h_pts = [
        (y_hook_front + 0.15, z_bot),
        (y_hook_front, z_bot),
        (y_hook_ramp_end, z_hook_bot),
        (y_ski_back, z_hook_bot),
        (y_ski_back, z_ski_top),
        (y_al_front, z_ski_top),
        (y_al_front, z_sled),
        (y_hook_front + 0.15, z_sled),
    ]
    with BuildPart() as bp_hook:
        with BuildSketch(hook_yz):
            with BuildLine():
                Polyline(*h_pts, close=True)
            make_face()
        extrude(amount=2.0 * hw_hook)
    body = body.fuse(bp_hook.part)

    # 5. Full-height 45-deg anti-lift PCB lock block (W = 9.60, Y = 106.50 -> 101.80, Z_top = -1.85)
    al_yz = Plane(origin=(-hw_al, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
    al_pts = [
        (y_al_front + 0.15, z_ski_top - 0.15),
        (y_al_back, z_ski_top - 0.15),
        (y_al_back, z_al_top),
        (y_al_ramp_end, z_al_top),
        (y_al_front, z_sled),
        (y_al_front + 0.15, z_sled),
    ]
    with BuildPart() as bp_al:
        with BuildSketch(al_yz):
            with BuildLine():
                Polyline(*al_pts, close=True)
            make_face()
        extrude(amount=2.0 * hw_al)
    body = body.fuse(bp_al.part)

    # 6. Dual 45-deg ramped front-of-PCB bumpers (Y_back = 110.35 -> clears slanted PCB edge!)
    y_bump_back = max(cfg.power_slider_bumper_y_back, 110.35)
    y_bump_plat = y_bump_back + 0.60
    y_bump_front = y_bump_plat + (z_bump_top - z_sled)   # 114.00 (exact 45-deg ramp!)
    bump_w = 1.70
    bx_off = cfg.power_slider_bumper_x_offset
    b_pts = [
        (y_bump_front, z_sled - 0.15),
        (y_bump_back, z_sled - 0.15),
        (y_bump_back, z_bump_top),
        (y_bump_plat, z_bump_top),
        (y_bump_front, z_sled),
    ]
    for sign in (-1.0, 1.0):
        xc = sign * bx_off
        yz_plane = Plane(
            origin=(xc - bump_w / 2.0, 0.0, 0.0),
            x_dir=(0.0, 1.0, 0.0),
            z_dir=(1.0, 0.0, 0.0),
        )
        with BuildPart() as bp_b:
            with BuildSketch(yz_plane):
                with BuildLine():
                    Polyline(*b_pts, close=True)
                make_face()
            extrude(amount=bump_w)
        body = body.fuse(bp_b.part)

    # 7. 3 crisp 0.25 mm 90-deg recessed V-grooves on dead-flat Layer-1 front face (Y = 119.80)
    vg_d = 0.25
    with BuildPart() as bp_vgrooves:
        for gx in (-1.40, 0.00, 1.40):
            with BuildSketch(Plane.XY.offset(z_bot - 0.10)):
                with BuildLine():
                    Polyline(
                        (gx - vg_d, y_front + 0.05),
                        (gx + vg_d, y_front + 0.05),
                        (gx, y_front - vg_d),
                        close=True,
                    )
                make_face()
            extrude(amount=(z_tab_top - z_bot) + 0.20)
    body = body.cut(bp_vgrooves.part)

    return body, y_front, z_sled


def _build_power_slider_local(cfg: CaseConfig) -> Part:
    """Universal symmetric zero-reprint BACK-MOUNT (PCB underside) ALPS SSSS811101 guided power
    slider with extended 12.75 mm anti-fall-out anchor tail & full-height anti-lift PCB lock block.

    Printed 100% support-free FRONT-FACE-DOWN (+Y = 119.80 on Z_print = 0, H = 23.30 mm, <= 45 deg).
    """
    body, _y_front, z_sled = _build_power_slider_base(cfg)
    z_fork_top = cfg.power_slider_fork_z_top  # -1.80

    def xz_plane(y_val: float) -> Plane:
        return Plane(origin=(0.0, y_val, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))

    # Open-top 45-deg ramped U-fork gripping underside ALPS SSSS811101 actuator knob!
    # Slot width = 1.35 mm (+0.125 mm/side on 1.10 knob), Z = -3.40..-1.80 (0.20 mm below PCB),
    # Y = 109.70 (0.275 mm ahead of ALPS body 109.425) to Y = 111.45 (0.525 mm ahead of knob tip).
    half_slot = cfg.power_slider_fork_slot_w / 2.0  # 0.675 mm
    tine_w = 1.50                                   # sturdy 1.50 mm tines
    y_fork_back = cfg.alps_pcb_front_y + 0.275      # 109.70 mm
    y_fork_ramp_top = 111.45                        # 0.525 mm ahead of knob tip (110.925)
    y_fork_front = y_fork_ramp_top + (z_fork_top - z_sled)  # 113.05 mm (exact 45-deg ramp!)
    f_pts = [
        (y_fork_front, z_sled - 0.15),
        (y_fork_back, z_sled - 0.15),
        (y_fork_back, z_fork_top),
        (y_fork_ramp_top, z_fork_top),
        (y_fork_front, z_sled),
    ]
    for sign in (-1.0, 1.0):
        x0 = half_slot if sign > 0 else -(half_slot + tine_w)
        yz_plane = Plane(origin=(x0, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
        with BuildPart() as bp_f:
            with BuildSketch(yz_plane):
                with BuildLine():
                    Polyline(*f_pts, close=True)
                make_face()
            extrude(amount=tine_w)
        body = body.fuse(bp_f.part)

    # 0.20 mm 45-deg top lead-in bevels on inner U-fork edges (Z = -2.00..-1.80)
    bevel = 0.20
    with BuildPart() as bp_leadin:
        with BuildSketch(xz_plane(y_fork_ramp_top + 0.20)):
            with BuildLine():
                Polyline(
                    (-half_slot, z_fork_top - bevel),
                    (half_slot, z_fork_top - bevel),
                    (half_slot + bevel, z_fork_top + 0.05),
                    (-half_slot - bevel, z_fork_top + 0.05),
                    close=True,
                )
            make_face()
        extrude(amount=(y_fork_ramp_top + 0.20) - (y_fork_back - 0.20))
    body = body.cut(bp_leadin.part)

    return body


def build_trrs_dust_plug_printable(cfg: CaseConfig) -> Part:
    """Universal 100% support-free TPU (95A/90A) hollow elastomeric dual-seal-ring TRRS dust plug
    (print 2x upright flat on Z = 0, total height 5.40 mm, max overhang 45.0 deg, ~60s print!).

    Geometry (bottom-up from Z = 0.00 to Z = 5.40 mm -> world X = -0.90 .. +4.50 mm):
      - Z = 0.00 .. 0.40 : 0.40 mm 45-deg outer rim bevel (Φ8.80 -> Φ9.60 mm, zero elephant's foot)
      - Z = 0.40 .. 4.80 : Φ9.60 mm elastomeric core barrel (0.20 mm/side in Φ10.00 bore)
        + 2x 45-deg circumferential chevron sealing lips at Z = 1.90 & 3.90 mm (X = 1.00 & 3.00):
          ramping Φ9.60 -> Φ10.20 (+0.10 mm/side TPU compression) over 0.30 mm, 0.40 mm flat crest,
          and 0.30 mm ramp back to Φ9.60 (1.00 mm total axial width per sealing ring!)
      - Z = 4.80 .. 5.40 : 0.60 mm 45-deg lead-in insertion nose (Φ9.60 -> Φ8.40 mm)
      - Hollow back compliance cup: Φ5.20 mm bore open from Z = 5.40 down to Z = 2.20 mm (3.20 mm deep,
        leaving a supple 2.20 mm radial TPU wall & 1.20 mm solid web behind the outer pull groove!)
      - Outer face pull groove: 6.40 x 1.50 x 1.00 mm (Z = 0.00 .. 1.00 mm)
    """
    r_bar = cfg.trrs_dust_plug_barrel_dia / 2.0                # 4.80 mm
    r_lip = cfg.trrs_dust_plug_lip_od / 2.0                    # 5.10 mm
    dr_lip = r_lip - r_bar                                     # 0.30 mm (exact 45-deg ramp!)
    crest_w = cfg.trrs_dust_plug_lip_crest_w                   # 0.40 mm
    c_out = cfg.trrs_dust_plug_outer_chamfer                   # 0.40 mm
    c_nose = cfg.trrs_dust_plug_nose_chamfer                   # 0.60 mm
    total_h = cfg.trrs_dust_plug_inner_x - cfg.trrs_dust_plug_outer_x  # 5.40 mm
    z_nose_bot = total_h - c_nose                              # 4.80 mm
    r_cup = cfg.trrs_dust_plug_cup_dia / 2.0                   # 2.60 mm
    z_cup_bot = cfg.trrs_dust_plug_cup_start_x - cfg.trrs_dust_plug_outer_x  # 2.20 mm

    # Build ordered piecewise-linear (z, r) outer revolution stations from Z = 0 to total_h
    stations: list[tuple[float, float]] = [
        (0.0, r_bar - c_out),
        (c_out, r_bar),
    ]
    for lx in sorted(cfg.trrs_dust_plug_lip_xs):
        lz = lx - cfg.trrs_dust_plug_outer_x  # 1.90, 3.90 mm
        z0 = lz - crest_w / 2.0 - dr_lip
        z1 = lz - crest_w / 2.0
        z2 = lz + crest_w / 2.0
        z3 = lz + crest_w / 2.0 + dr_lip
        stations.extend([(z0, r_bar), (z1, r_lip), (z2, r_lip), (z3, r_bar)])
    stations.extend([
        (z_nose_bot, r_bar),
        (total_h, r_bar - c_nose),
    ])

    with BuildPart() as bp:
        for (za, ra), (zb, rb) in zip(stations[:-1], stations[1:]):
            seg_h = zb - za
            if seg_h <= 1e-6:
                continue
            z_mid = (za + zb) / 2.0
            with Locations((0.0, 0.0, z_mid)):
                if abs(ra - rb) <= 1e-6:
                    Cylinder(radius=ra, height=seg_h)
                else:
                    Cone(bottom_radius=ra, top_radius=rb, height=seg_h)
        # Hollow back compliance cup (open from Z = total_h down to z_cup_bot = 2.20 mm)
        cup_h = (total_h + 0.20) - z_cup_bot
        with Locations((0.0, 0.0, z_cup_bot + cup_h / 2.0)):
            Cylinder(radius=r_cup, height=cup_h, mode=Mode.SUBTRACT)

    # Outer face fingernail pull groove (6.40 x 1.50 x 1.00 mm, leaving 1.20 mm solid web to cup!)
    with BuildPart() as bp_slot:
        with BuildSketch(Plane.XY.offset(-0.10)):
            RectangleRounded(
                cfg.trrs_dust_plug_slot_len,
                cfg.trrs_dust_plug_slot_w,
                min(0.70, cfg.trrs_dust_plug_slot_w / 2.0 - 0.05),
            )
        extrude(amount=cfg.trrs_dust_plug_slot_depth + 0.10)
    return bp.part.cut(bp_slot.part)


def build_trrs_dust_plug_assembled(
    geom: dict[str, Any],
    cfg: CaseConfig,
    hand: str = "right",
) -> Part:
    """TPU hollow dual-seal-ring TRRS dust plug seated inside the Φ10.00 mm TRRS bore
    (Y = 59.35, Z = 2.50, X = -0.90 .. +4.50 mm -> flush exterior, 0.40 mm clear of MJ-4PP-9!).
    """
    plug = build_trrs_dust_plug_printable(cfg)
    # Rotate +90 deg around Y: local +Z (0..5.40) -> world +X (-0.90..+4.50)!
    placed = plug.moved(
        Location(
            (cfg.trrs_dust_plug_outer_x, cfg.trrs_center_y, cfg.trrs_center_z),
            (0.0, 90.0, 0.0),
        )
    )
    return _mirror_if_left(placed, geom, hand)


def build_power_slider_printable(cfg: CaseConfig) -> Part:
    """Universal 100% support-free zero-reprint ALPS SSSS811101 guided power slider
    oriented FRONT-FACE-DOWN flat on Z = 0 (print 2x, 0 supports, max overhang <= 45 deg!).
    """
    local = _build_power_slider_local(cfg)
    # Pure right-handed rigid rotation (-90 deg around X): (x, y, z)_asm -> (x, z, -y)
    # Places front face (Y_asm = 120.20) flat at Z_print = 0, building rearward to Z_print = 13.70!
    rotated = local.moved(Location((0.0, 0.0, 0.0), (-90.0, 0.0, 0.0)))
    bb = rotated.bounding_box()
    cx = (bb.min.X + bb.max.X) / 2.0
    cy = (bb.min.Y + bb.max.Y) / 2.0
    return rotated.moved(Location((-cx, -cy, -bb.min.Z)))


def build_power_slider_assembled(
    geom: dict[str, Any],
    cfg: CaseConfig,
    hand: str = "right",
    state: str = "on",
) -> Part:
    """Assembled zero-reprint ALPS power slider seated inside the v4.5 USB-C arch in ON or OFF state."""
    if state not in ("on", "off"):
        raise ValueError(f"state must be 'on' or 'off', got {state!r}")
    dx = (-cfg.alps_travel / 2.0) if state == "on" else (cfg.alps_travel / 2.0)
    placed = _build_power_slider_local(cfg).moved(Location((cfg.alps_center_x + dx, 0.0, 0.0)))
    return _mirror_if_left(placed, geom, hand)


def build_top_smd_and_clips(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """All 50 top-side (F.Cu) SMD components (30 diodes, 7 underglow LEDs, 3x1 headers,
    resistors, jumpers parsed directly from SofleKeyboard.kicad_pcb) + 29 per-key SK6812MINI-E
    LEDs + 29 realistic MX switch North/South snap-in clips (15.2 mm Y span at Z=2.4..3.4)
    for Blender BVH verification against the integrated sandwich-foam plate (Z=0.30..3.50)!
    """
    smd_comps = load_pcb_smd_components()
    parts: list[Part] = []

    with BuildPart() as bp_smd:
        # 1. All 50 F.Cu SMD components seated on PCB top (Z = 0.0 .. body_z)
        for comp in smd_comps:
            cx, cy = comp["cad_xy"]
            rot = comp["cad_rot_deg"]
            bw, bh, bz = comp["body_size"]
            with Locations(Location((cx, cy, bz / 2.0), (0, 0, rot))):
                Box(bw, bh, bz)

        # 2. All 29 per-key SK6812MINI-E LEDs + MX North/South snap-in clips
        for sw in geom["switches"]:
            cx, cy = sw["cad_xy"]
            rot = sw["cad_rot_deg"]
            rad = math.radians(rot)
            # Exact KiCad SK6812MINI-E pad centroid: local (0, +5.50) in KiCad -> (+5.50*sin, -5.50*cos) in CAD
            lx = cx + 5.50 * math.sin(rad)
            ly = cy - 5.50 * math.cos(rad)
            with Locations(Location((lx, ly, 0.70), (0, 0, rot))):
                Box(3.20, 2.80, 1.40)
            # Realistic MX switch North/South snap-in retention clips (5.0 x 15.2 x 1.0 mm, Z = 2.40 .. 3.40)
            with Locations(Location((cx, cy, 2.90), (0, 0, rot))):
                Box(5.00, 15.20, 1.00)

    parts.append(bp_smd.part)
    comp = Compound(children=parts)
    return _mirror_if_left(comp, geom, hand)


def build_encoder_and_knob(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """EC11 rotary encoder body + shaft + Φ19×14.5 mm aluminum knob."""
    ex, ey = geom["encoders"][0]["cad_xy"]
    with BuildPart() as bp:
        # EC11 square body (12.0 x 12.5 x 6.5 mm on PCB top Z = 0..6.5)
        with Locations((ex, ey, 3.25)):
            Box(12.0, 12.5, 6.5)
        # Threaded collar + D-shaft (Z = 6.5 .. 18.0)
        with Locations((ex, ey, 12.0)):
            Cylinder(radius=3.5, height=11.0)
        # Knob cap (Φ19.0 × 13.0 mm sitting Z = 7.5 .. 20.5 mm — clears plate Z=5.0 by 2.5 mm!)
        with Locations((ex, ey, 7.5 + cfg.encoder_knob_h / 2.0)):
            Cylinder(radius=cfg.encoder_knob_dia / 2.0, height=cfg.encoder_knob_h)
    return _mirror_if_left(bp.part, geom, hand)


def build_battery_304070(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Target LiPo battery (v4.2: 406080 3500mAh, actual cell 81.0 x 60.0 x 3.9 mm) seated in 85x62 bay."""
    bx, by = cfg.battery_center_xy
    # Seat battery on 0.4mm EVA foam pad above battery_bottom_z (-10.40 -> Z = -10.00 .. -6.10 mm)
    z_center = cfg.battery_bottom_z + 0.4 + cfg.battery_nom_thick / 2.0
    with BuildPart() as bp:
        with Locations((bx, by, z_center)):
            Box(cfg.battery_nom_len, cfg.battery_nom_wid, cfg.battery_nom_thick)
    return _mirror_if_left(bp.part, geom, hand)


def build_mx_switches(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """29 MX mechanical switches seated in the integrated plate (Z = 0.0 .. 15.2 mm)."""
    with BuildPart() as bp:
        for sw in geom["switches"]:
            cx, cy = sw["cad_xy"]
            rot = sw["cad_rot_deg"]
            # Bottom housing below plate (13.8 x 13.8 mm, Z = 0.05 .. 4.95)
            with Locations(Location((cx, cy, 2.50), (0, 0, rot))):
                Box(13.8, 13.8, 4.90)
            # Plate seating flange (15.5 x 15.5 x 0.8 mm seated on plate top with 0.05mm tolerance: Z = 5.05 .. 5.85)
            with Locations(Location((cx, cy, 5.45), (0, 0, rot))):
                Box(15.5, 15.5, 0.80)
            # Upper housing (13.6 x 13.6 x 5.8 mm, Z = 5.85 .. 11.65)
            with Locations(Location((cx, cy, 8.75), (0, 0, rot))):
                Box(13.6, 13.6, 5.80)
            # Stem pillar (4.0 x 4.0 x 3.6 mm, Z = 11.65 .. 15.25)
            with Locations(Location((cx, cy, 13.45), (0, 0, rot))):
                Box(4.0, 4.0, 3.60)
    return _mirror_if_left(bp.part, geom, hand)


def _single_keycap_solid(
    cx: float,
    cy: float,
    rot_deg: float,
    base_l: float,
    base_w: float,
    top_l: float,
    top_w: float,
    z_skirt: float,
    height: float,
) -> Part:
    """Tapered lofted keycap solid representing realistic Cherry/OEM skirt & top."""
    p_bot = Plane(origin=(cx, cy, z_skirt), z_dir=(0, 0, 1)).rotated((0, 0, rot_deg))
    p_top = Plane(origin=(cx, cy, z_skirt + height), z_dir=(0, 0, 1)).rotated((0, 0, rot_deg))
    with BuildPart() as bp:
        with BuildSketch(p_bot):
            Rectangle(base_l, base_w)
        with BuildSketch(p_top):
            Rectangle(top_l, top_w)
        loft()
    return bp.part


def build_keycaps(
    geom: dict[str, Any],
    cfg: CaseConfig,
    profile: str = "cherry",
    pressed_travel: float = 0.0,
    hand: str = "right",
) -> Part:
    """Build all 29 sculpted keycaps (Cherry or OEM profile) at rest or depressed travel.

    Standard MX heights above plate top (Z = 5.0 mm):
      - Cherry: skirt at +4.2 mm (Z = 9.2 - travel); cap heights by row ~7.4 .. 9.4 mm
      - OEM:    skirt at +4.5 mm (Z = 9.5 - travel); cap heights by row ~9.2 .. 11.9 mm
    """
    is_oem = profile.lower() == "oem"
    base_skirt_z = (cfg.plate_top_z + (4.50 if is_oem else 4.20)) - pressed_travel
    row_heights = (
        {"r1": 11.9, "r2": 10.0, "r3": 9.4, "r4": 10.0, "thumb": 9.8}
        if is_oem
        else {"r1": 9.4, "r2": 8.0, "r3": 7.4, "r4": 8.2, "thumb": 7.8}
    )

    caps = []
    for sw in geom["switches"]:
        cx, cy = sw["cad_xy"]
        rot = sw["cad_rot_deg"]
        is_15u = sw["ref"] == "SW26"
        bl = cfg.keycap_15u_length if is_15u else cfg.keycap_1u_base
        bw = cfg.keycap_1u_base
        tl = bl - 4.4
        tw = bw - 4.4

        # Classify approximate row by Y coordinate
        if cy < 30.0:
            h = row_heights["thumb"]
        elif cy < 50.0:
            h = row_heights["r4"]
        elif cy < 68.0:
            h = row_heights["r3"]
        elif cy < 88.0:
            h = row_heights["r2"]
        else:
            h = row_heights["r1"]

        caps.append(_single_keycap_solid(cx, cy, rot, bl, bw, tl, tw, base_skirt_z, h))

    comp = Compound(children=caps)
    return _mirror_if_left(comp, geom, hand)


def build_magnets(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """6x Φ6×2.0 mm neodymium magnets seated inside hidden internal bottom-plate pockets
    above the 0.70 mm smooth closed exterior skin (Z = magnet_bottom_z .. +2.0 mm).
    """
    if cfg.magnet_internal_hidden:
        # 0.05 mm seating clearance above pocket floor (-10.10 -> -10.05 .. -8.05 mm)
        z_center = cfg.magnet_bottom_z + 0.05 + 1.00
    else:
        z_center = cfg.bottom_outer_z + 1.10
    with BuildPart() as bp:
        for mx, my in cfg.magnet_positions_xy:
            with Locations((mx, my, z_center)):
                Cylinder(radius=3.00, height=2.00)
    return _mirror_if_left(bp.part, geom, hand)


def build_silicone_feet(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """4x Φ8×2.5 mm semicircular silicone feet mounted in 4 true-corner displaced pockets.

    Right half uses spot_A; Left half uses mirror(spot_B), matching opposite half's
    deep avoidance dimples with 0.0 mm seam gap during back-to-back magnetic folding.
    """
    z_bot = cfg.bottom_outer_z
    # Foot sits inside the 0.60mm mount recess (flat base at z_bot + 0.60, dome tip at z_bot - 1.90)
    z_base = z_bot + cfg.foot_mount_depth
    r_xy = cfg.foot_dia / 2.0  # 4.0 mm

    feet_parts = []
    for spot_a, spot_b in cfg.foot_pairs_xy:
        fx, fy = spot_a if hand == "right" else spot_b
        # Realistic low-dome semicircular bumper: 1.0mm cylindrical base + 1.5mm tapered dome (total 2.5mm)
        with BuildPart() as bp_dome:
            with Locations((fx, fy, z_base - 0.50)):
                Cylinder(radius=r_xy, height=1.00)
            with Locations((fx, fy, z_base - 1.00 - 0.75)):
                Cone(bottom_radius=2.20, top_radius=r_xy, height=1.50)
        feet_parts.append(bp_dome.part)

    comp = Compound(children=feet_parts)
    return _mirror_if_left(comp, geom, hand)


def build_brass_standoffs(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """4x standard M2 × 12.0 mm female-female round brass standoffs (OD 3.20 mm, ID 2.05 mm)
    passing cleanly through official Φ4.1 mm Sofle PCB holes (TH3, TH4, TH6, TH7) and Φ3.50 mm
    reinforced foam sleeves from bottom seat (Z = -9.15 mm) to reinforced top shelf (Z = +2.85 mm).
    """
    z_lo = cfg.standoff_bottom_z + 0.05   # -9.10 mm (0.05 mm CAD seating gap for zero-overlap BVH)
    z_hi = cfg.standoff_top_z - 0.05      # +2.80 mm
    h = z_hi - z_lo                       # 11.90 mm (12.0 mm nominal standoff)
    z_mid = (z_lo + z_hi) / 2.0
    r_od = cfg.standoff_od / 2.0          # 1.60 mm
    r_id = 1.025                          # Φ2.05 mm internal bore clears M2 screw shanks (Φ1.90)

    standoffs = []
    for sx, sy in cfg.screw_positions_xy:
        with BuildPart() as bp_st:
            with Locations((sx, sy, z_mid)):
                Cylinder(radius=r_od, height=h)
                Cylinder(radius=r_id, height=h + 0.5, mode=Mode.SUBTRACT)
        standoffs.append(bp_st.part)

    comp = Compound(children=standoffs)
    return _mirror_if_left(comp, geom, hand)


def build_m2_screws(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """3x top M2×6 KM (90-deg countersunk) screws hidden under keycaps (TH3, TH4, TH6 — NO top
    screw at TH7, which uses v4.5 Scheme A1 seamless closed top + glued blind socket!)
    + 4x bottom M2×6 KM countersunk screws (recessed below bottom face) threading cleanly
    into all 4x M2×12.0 mm round brass standoffs at TH3, TH4, TH6, TH7.
    """
    z_bot = cfg.bottom_outer_z            # -12.80
    z_plate_top = cfg.plate_top_z         # +5.00
    with BuildPart() as bp:
        # --- 4x Bottom M2x6 KM countersunk screws (TH3, TH4, TH6, TH7) ---
        for sx, sy in cfg.screw_positions_xy:
            # Countersunk head recessed 0.40 mm below bottom outer face
            with Locations((sx, sy, z_bot + 0.40 + 0.60)):
                Cone(bottom_radius=1.95, top_radius=0.95, height=1.20)
            # Bottom M2 shank rising through 3.65 mm bottom shelf into standoff (Z = -11.20 .. -6.65)
            bot_shank_z0 = z_bot + 1.60
            bot_shank_z1 = cfg.standoff_bottom_z + 2.50  # -6.65 mm (2.5 mm engagement into standoff)
            with Locations((sx, sy, (bot_shank_z0 + bot_shank_z1) / 2.0)):
                Cylinder(radius=0.95, height=bot_shank_z1 - bot_shank_z0)

        # --- 3x Top M2x6 KM (90-deg countersunk) screws (TH3, TH4, TH6 only!) ---
        for sx, sy in cfg.top_through_screw_positions_xy:
            # Conical head (Φ3.70 -> Φ1.90, h = 0.90 mm) seated sub-flush in 90-deg cone (Z = 4.05..4.95)
            top_head_z1 = z_plate_top - 0.05             # +4.95 mm
            top_head_z0 = top_head_z1 - 0.90             # +4.05 mm
            with Locations((sx, sy, (top_head_z0 + top_head_z1) / 2.0)):
                Cone(bottom_radius=0.95, top_radius=1.85, height=0.90)
            # Top M2 shank passing through 1.20 mm clamping web into standoff (Z = -1.05 .. +4.05 -> 3.90 mm engagement)
            top_shank_z0 = top_head_z1 - 6.00            # -1.05 mm (total M2x6 length = 6.00 mm!)
            with Locations((sx, sy, (top_shank_z0 + top_head_z0) / 2.0)):
                Cylinder(radius=0.95, height=top_head_z0 - top_shank_z0)
    return _mirror_if_left(bp.part, geom, hand)


def build_usbc_cable(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Realistic mated USB-C charging cable plug + thick 13.0 × 7.5 mm molded boot + strain relief
    for automated Blender BVH cable-insertion clearance verification.
    """
    cx = cfg.usbc_center_x                # 18.35 mm
    cz = cfg.usbc_center_z                # 4.00 mm
    y_front = cfg.usbc_receptacle_front_y # 109.75 mm (receptacle front opening face)
    boot_w = cfg.usbc_cable_boot_w        # 13.00 mm
    boot_h = cfg.usbc_cable_boot_h        # 7.50 mm
    boot_len = cfg.usbc_cable_boot_len    # 22.00 mm

    # Note: z_dir=(0,-1,0) gives right-handed y_dir=(0,0,+1) (+Z upward!);
    # negative extrude goes +Y (outward away from PCB), positive extrude goes -Y (into receptacle).
    plug_plane = Plane(origin=(0.0, y_front, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
    with BuildPart() as bp:
        # 1. USB-C metal plug tongue inserted 6.0 mm into receptacle (Y = 103.75 .. 109.75)
        with BuildSketch(plug_plane):
            with Locations((cx, cz)):
                RectangleRounded(8.20, 2.40, 1.00)
        extrude(amount=6.00)
        # 2. Thick molded charging cable boot (13.0 x 7.5 x 22.0 mm, R2.2 corners, Y = 109.75 .. 131.75)
        with BuildSketch(plug_plane):
            with Locations((cx, cz)):
                RectangleRounded(boot_w, boot_h, 2.20)
        extrude(amount=-boot_len)
        # 3. Tapered strain relief + braided cable tail extending outward (Y = 131.75 .. 157.75)
        sr_plane = Plane(origin=(0.0, y_front + boot_len, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        with BuildSketch(sr_plane):
            with Locations((cx, cz)):
                Circle(3.00)
        extrude(amount=-8.00)
        cable_plane = Plane(
            origin=(0.0, y_front + boot_len + 8.0, 0.0),
            x_dir=(1.0, 0.0, 0.0),
            z_dir=(0.0, -1.0, 0.0),
        )
        with BuildSketch(cable_plane):
            with Locations((cx, cz)):
                Circle(2.10)
        extrude(amount=-18.00)
    return _mirror_if_left(bp.part, geom, hand)


# =============================================================================
# Screwless Self-Locking EC11 Rotary Encoder Knob
# =============================================================================


def build_ec11_dshaft(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Realistic EC11 encoder body + low collar + Φ6.00 mm D-shaft (4.50 mm across flat on +Y)."""
    ex, ey = geom["encoders"][0]["cad_xy"]
    r_shaft = cfg.ec11_shaft_dia / 2.0                # 3.00 mm
    y_flat = cfg.ec11_shaft_flat_dist - r_shaft       # +1.50 mm from shaft center
    with BuildPart() as bp:
        # EC11 square body (12.0 x 12.5 x 6.5 mm on PCB top Z = 0..6.5)
        with Locations((ex, ey, 3.25)):
            Box(12.0, 12.5, 6.5)
        # Low M7 bushing collar (Z = 6.50 .. 7.00, clears clicked knob at Z = 7.00!)
        with Locations((ex, ey, 6.75)):
            Cylinder(radius=3.50, height=0.50)
        # Exact Φ6.00 mm D-shaft (Z = 7.00 .. 18.20 mm, flat facing +Y at Y = ey + 1.50)
        with Locations((ex, ey, (7.00 + 18.20) / 2.0)):
            Cylinder(radius=r_shaft, height=11.20)
        # Trim the D-flat off the +Y side of the shaft
        cut_d = r_shaft - y_flat + 0.50
        with Locations((ex, ey + y_flat + cut_d / 2.0, (7.00 + 18.20) / 2.0)):
            Box(cfg.ec11_shaft_dia + 2.0, cut_d, 11.40, mode=Mode.SUBTRACT)
    return _mirror_if_left(bp.part, geom, hand)


def build_ec11_knob_printable(cfg: CaseConfig) -> Part:
    """Screwless self-locking designer EC11 knob (Φ19.00 x 14.50 mm, bottom-down on Z = 0,
    100% support-free, max overhang <= 45 deg!):
      - Exterior: 24 helical architectural flutes (22 deg twist, 0.65 mm depth), 0.80 mm 45-deg
        bottom skirt chamfer, 1.40 mm 45-deg stepped crown bevel, 0.80 mm concave finger-spin
        top dish, and minimalist radial tactile index notch aligned to D-flat (+Y).
      - Interior: compliant split-collet D-bore (Φ6.08, 4.56 across flat, depth 11.20 mm,
        0.60 mm lead-in chamfer) with 1.00 mm crescent relief slot forming a 1.20 mm flexing
        spring beam + 0.16 mm preload contact pad on D-flat + 2x 0.12 mm axial micro-crush ribs!
    """
    r_od = cfg.ec11_knob_od / 2.0                     # 9.50 mm
    h_tot = cfg.ec11_knob_h                           # 14.50 mm
    h_skirt = 0.80                                    # 45-deg bottom skirt bevel
    h_crown = cfg.ec11_knob_crown_chamfer             # 1.40 mm 45-deg upper crown bevel
    z_flute_lo = h_skirt                              # 0.80 mm
    z_flute_hi = h_tot - h_crown                      # 13.10 mm
    n_flutes = cfg.ec11_knob_flute_count              # 24
    d_flute = cfg.ec11_knob_flute_depth               # 0.65 mm
    twist_rad = math.radians(cfg.ec11_knob_twist_deg) # 22.0 deg
    n_pts = n_flutes * 6                              # 144 uniform samples (6 pts/flute -> crisp valleys!)

    def _fluted_pts(r_base: float, amp: float, phase: float) -> list[tuple[float, float]]:
        pts = []
        for i in range(n_pts):
            th = 2.0 * math.pi * i / n_pts
            # Smooth raised flute crests (r_base) & crisp concave valleys (r_base - amp)
            r = r_base - amp * 0.5 * (1.0 - math.cos(n_flutes * (th - phase)))
            pts.append((r * math.cos(th), r * math.sin(th)))
        return pts

    # 1. Single multi-station helical-fluted outer shell (Z = 0.00 .. 14.50 mm):
    #    Uses closed Polyline (144 pts = 6 crisp facets/flute) + ruled loft for guaranteed
    #    watertight topology, razor-sharp architectural ridges, and zero periodic-NURBS seams!
    #    - Z = 0.00 -> 0.80: ~43.5-deg skirt from smooth R=8.74 circle to fluted drum (<=45 deg!)
    #    - Z = 0.80 -> 13.10: 8 twisted stations rotating 0 -> +22 deg (max ~14 deg overhang!)
    #    - Z = 13.10 -> 14.50: 45-deg stepped crown shrinking to smooth R=8.10 circle (0 deg ovh!)
    loft_stations: list[tuple[float, float, float, float]] = [
        (0.0, r_od - h_skirt + 0.04, 0.0, 0.0),
    ]
    n_twist_steps = 8
    for k in range(n_twist_steps + 1):
        t = k / n_twist_steps
        z = z_flute_lo + (z_flute_hi - z_flute_lo) * t
        loft_stations.append((z, r_od, d_flute, twist_rad * t))
    loft_stations.append((h_tot, r_od - h_crown, 0.0, twist_rad))

    with BuildPart() as bp_outer:
        for z, rb, amp, ph in loft_stations:
            with BuildSketch(Plane.XY.offset(z)):
                with BuildLine():
                    Polyline(*_fluted_pts(rb, amp, ph), close=True)
                make_face()
        loft(ruled=True)
    body = bp_outer.part

    # 2. Ergonomic shallow concave finger-spin top dish (Φ12.40 x 0.80 mm spherical bowl)
    #    Rotated 90 deg around X so sphere poles lie off-axis -> guaranteed watertight boolean!
    d_dish = cfg.ec11_knob_top_dish_depth             # 0.80 mm
    r_dish = 6.20
    r_sph = (r_dish * r_dish + d_dish * d_dish) / (2.0 * d_dish)
    with BuildPart() as bp_dish:
        with Locations(Location((0.0, 0.0, h_tot - d_dish + r_sph), (90.0, 0.0, 0.0))):
            Sphere(radius=r_sph)
    body = body.cut(bp_dish.part)

    # 3. Minimalist radial tactile index notch on upper crown bevel (+Y aligned with D-flat!)
    with BuildPart() as bp_idx:
        with Locations((0.0, r_od - 1.50, h_tot - 0.15)):
            Box(1.20, 3.20, 1.30)
    body = body.cut(bp_idx.part)

    # 4. Internal Self-Locking Compliant Split-Collet D-Shaft Bore (NO set screw!)
    r_bore = cfg.ec11_knob_bore_dia / 2.0             # 3.04 mm
    y_flat = cfg.ec11_knob_bore_flat_dist - r_bore    # +1.52 mm
    d_bore = cfg.ec11_knob_bore_depth                 # 11.20 mm
    c_lead = cfg.ec11_knob_leadin_chamfer             # 0.60 mm

    def _d_bore_face_pts(r_c: float, y_f: float, n_arc: int = 48) -> list[tuple[float, float]]:
        # Closed D-profile: circular arc below y_f + horizontal flat chord at y = y_f
        ang_f = math.asin(min(0.999, y_f / r_c))
        a_start = math.pi - ang_f
        a_end = 2.0 * math.pi + ang_f
        pts = [
            (r_c * math.cos(a_start + (a_end - a_start) * i / n_arc),
             r_c * math.sin(a_start + (a_end - a_start) * i / n_arc))
            for i in range(n_arc + 1)
        ]
        return pts

    # 4a. Single continuous ruled-loft D-bore (zero internal step ledges!):
    #     - Z = -0.05 -> 0.65: 40.6-deg lead-in bevel (enlarges bore by +0.60 mm at Z=0)
    #     - Z = 0.65 -> 11.20: straight D-bore (Φ6.08, 4.56 across flat)
    #     - Z = 11.20 -> 12.50: 42.7-deg D-profile roof taper (leaves 1.20 mm wall under dish & 2.16 mm bridge!)
    bore_stations = [
        (-0.05, r_bore + c_lead, y_flat + c_lead),
        (c_lead + 0.05, r_bore, y_flat),
        (d_bore, r_bore, y_flat),
        (d_bore + 1.30, r_bore - 1.20, y_flat - 1.20),
    ]
    with BuildPart() as bp_bore:
        for zb, rb, yf in bore_stations:
            with BuildSketch(Plane.XY.offset(zb)):
                with BuildLine():
                    Polyline(*_d_bore_face_pts(rb, yf), close=True)
                make_face()
        loft(ruled=True)
    body = body.cut(bp_bore.part)

    # 4b. Relief slot behind the D-flat wall -> creates uniform 1.20 mm elastic spring beam!
    #     Single continuous ruled loft with 42.3-deg gable roof (Z = 11.20 -> 11.75), zero step ledges!
    beam_t = cfg.ec11_knob_flex_beam_thick            # 1.20 mm
    slot_w = cfg.ec11_knob_flex_slot_w                # 1.00 mm
    slot_yc = y_flat + beam_t + slot_w / 2.0          # +3.22 mm
    with BuildPart() as bp_slot:
        with BuildSketch(Plane.XY.offset(-0.10)):
            with Locations((0.0, slot_yc)):
                RectangleRounded(5.60, slot_w, 0.45)
        with BuildSketch(Plane.XY.offset(d_bore)):
            with Locations((0.0, slot_yc)):
                RectangleRounded(5.60, slot_w, 0.45)
        with BuildSketch(Plane.XY.offset(d_bore + 0.55)):
            with Locations((0.0, slot_yc)):
                RectangleRounded(4.65, 0.04, 0.015)
        loft(ruled=True)
    body = body.cut(bp_slot.part)

    # 4c. Fuse +0.16 mm inward preload contact pad on D-flat + 2x +0.12 mm axial micro-crush ribs!
    preload = cfg.ec11_knob_flex_preload              # 0.16 mm (protrudes inward to Y = 1.36 mm)
    pad_w = 2.40                                      # centered on D-flat (X in [-1.20, +1.20])
    z_pad_ramp0 = c_lead + 0.05                       # 0.65 mm (starts flush on straight bore wall!)
    z_pad_ramp1 = c_lead + 0.65                       # 1.25 mm (14.9 deg lead-in!)
    z_pad_top = d_bore - 0.50                         # 10.70 mm
    pad_yz = Plane(origin=(-pad_w / 2.0, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
    pad_pts = [
        (y_flat + 0.30, z_pad_ramp0),
        (y_flat, z_pad_ramp0),
        (y_flat - preload, z_pad_ramp1),
        (y_flat - preload, z_pad_top),
        (y_flat + 0.30, z_pad_top),
    ]
    with BuildPart() as bp_pad:
        with BuildSketch(pad_yz):
            with BuildLine():
                Polyline(*pad_pts, close=True)
            make_face()
        extrude(amount=pad_w)
    body = body.fuse(bp_pad.part)

    # 2x axial micro-crush ribs on opposite cylindrical wall (-90 deg ± 40 deg -> 230 & 310 deg)
    crush_p = cfg.ec11_knob_crush_rib_protrusion      # 0.12 mm (protrudes inward to r = 2.92 mm)
    r_cr = 0.30
    cr_center_r = (r_bore - crush_p) + r_cr           # 3.22 mm -> inner apex at 2.92 mm!
    with BuildPart() as bp_ribs:
        for deg in (230.0, 310.0):
            ang = math.radians(deg)
            rx = cr_center_r * math.cos(ang)
            ry = cr_center_r * math.sin(ang)
            with Locations((rx, ry, (z_pad_ramp0 + z_pad_ramp1) / 2.0)):
                Cone(bottom_radius=0.08, top_radius=r_cr, height=z_pad_ramp1 - z_pad_ramp0)
            with Locations((rx, ry, (z_pad_ramp1 + z_pad_top) / 2.0)):
                Cylinder(radius=r_cr, height=z_pad_top - z_pad_ramp1)
    body = body.fuse(bp_ribs.part)

    return body


def build_ec11_knob_assembled(
    geom: dict[str, Any],
    cfg: CaseConfig,
    hand: str = "right",
    click_mm: float = 0.0,
) -> Part:
    """Assembled designer self-locking EC11 knob seated at (enc_x, enc_y, Z = 7.50 - click_mm)."""
    ex, ey = geom["encoders"][0]["cad_xy"]
    knob = build_ec11_knob_printable(cfg).moved(Location((ex, ey, cfg.ec11_knob_z_bot - click_mm)))
    return _mirror_if_left(knob, geom, hand)


def build_alps_switch_panda(
    geom: dict[str, Any],
    cfg: CaseConfig,
    hand: str = "right",
    state: str = "on",
) -> Part:
    """TOP-MOUNTED (PCB front/top face +Z) ALPS Alpine SSSS811101 SMD slide power switch.

    - Body: 6.70 x 2.60 x 1.40 mm at Z = 0.00 .. +1.40 mm, front flush at Y = 109.855 mm
    - Actuator knob: 1.10 x 1.50 x 1.10 mm at Z = +0.15 .. +1.25 mm, Y = 109.855 .. 111.355 mm
    """
    if state not in ("on", "off"):
        raise ValueError(f"state must be 'on' or 'off', got {state!r}")
    cx = cfg.alps_center_x
    y_front = getattr(cfg, "panda_alps_pcb_front_y", 109.855)
    z_bot = getattr(cfg, "panda_alps_z_bot", 0.00)
    z_top = getattr(cfg, "panda_alps_z_top", 1.40)
    dx_knob = (-cfg.alps_travel / 2.0) if state == "on" else (cfg.alps_travel / 2.0)
    z_mid = (z_bot + z_top) / 2.0  # +0.70 mm

    with BuildPart() as bp:
        with Locations((cx, y_front - cfg.alps_body_d / 2.0, z_mid)):
            Box(cfg.alps_body_w, cfg.alps_body_d, cfg.alps_body_h)
        with Locations((cx + dx_knob, y_front + cfg.alps_knob_len / 2.0, z_mid)):
            Box(cfg.alps_knob_w, cfg.alps_knob_len, cfg.alps_knob_h)
    return _mirror_if_left(bp.part, geom, hand)


def build_usbc_cable_panda(geom: dict[str, Any], cfg: CaseConfig, hand: str = "right") -> Part:
    """Mated thick 13.0 x 7.5 mm USB-C charging cable boot for face-up nice!nano (Z_center = +5.60)."""
    cx = cfg.usbc_center_x
    cz = getattr(cfg, "panda_usbc_center_z", 5.60)  # boot bottom at +1.85 mm!
    y_front = cfg.usbc_receptacle_front_y           # 109.75 mm
    boot_w = cfg.usbc_cable_boot_w                  # 13.00 mm
    boot_h = cfg.usbc_cable_boot_h                  # 7.50 mm
    boot_len = cfg.usbc_cable_boot_len              # 22.00 mm

    plug_plane = Plane(origin=(0.0, y_front, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
    with BuildPart() as bp:
        with BuildSketch(plug_plane):
            with Locations((cx, cz)):
                RectangleRounded(8.20, 2.40, 1.00)
        extrude(amount=6.00)
        with BuildSketch(plug_plane):
            with Locations((cx, cz)):
                RectangleRounded(boot_w, boot_h, 2.20)
        extrude(amount=-boot_len)
        sr_plane = Plane(origin=(0.0, y_front + boot_len, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))
        with BuildSketch(sr_plane):
            with Locations((cx, cz)):
                Circle(3.00)
        extrude(amount=-8.00)
    return _mirror_if_left(bp.part, geom, hand)


def _build_power_slider_panda_local(cfg: CaseConfig) -> Part:
    """Universal symmetric zero-reprint TOP-MOUNT (PCB front/top face +Z) ALPS SSSS811101 guided
    power slider with extended 12.75 mm anti-fall-out anchor tail & full-height anti-lift PCB lock block!

    Shares the exact rock-solid anti-fall-out chassis from `_build_power_slider_base` (dead-flat
    Layer-1 V-groove front at Y = 119.80, 2.45 mm deep hook at Z = -8.45, 9.60 mm anti-lift block
    0.25 mm below PCB, 12.75 mm anchor ski 1.10 mm under MX1.25), paired with twin 45.0-deg ramped
    top-side U-fork tines climbing to Z = +0.05..+1.45 in front of the PCB edge to cradle the
    TOP-mounted ALPS actuator knob (Z = +0.15..+1.25) while clearing face-up USB-C boot (+1.85) by 0.40 mm!
    """
    body, _y_front, z_sled = _build_power_slider_base(cfg)

    def xz_plane(y_val: float) -> Plane:
        return Plane(origin=(0.0, y_val, 0.0), x_dir=(1.0, 0.0, 0.0), z_dir=(0.0, -1.0, 0.0))

    # Top-Side 45.0-deg Ramped U-Fork reaching up to Z = +0.05..+1.45 in front of slanted PCB edge!
    half_slot = getattr(cfg, "panda_slider_fork_slot_w", 1.35) / 2.0  # 0.675 mm
    tine_w = 1.45                                                     # outer X = ±2.125 mm
    y_fk_back = getattr(cfg, "panda_slider_fork_y_back", 110.10)      # >=0.13 mm clear of slanted PCB!
    y_fk_front = getattr(cfg, "panda_slider_fork_y_front", 111.75)    # 0.395 mm ahead of knob tip
    z_fk_top = getattr(cfg, "panda_slider_fork_z_top", 1.45)          # 0.40 mm below USB-C boot (+1.85)
    z_slot_bot = getattr(cfg, "panda_slider_fork_z_slot_bot", 0.05)   # 0.10 mm below knob bottom (+0.15)
    y_fk_ramp0 = y_fk_front + (z_fk_top - z_sled)                     # 116.60 mm (EXACT 45.0 deg ramp!)

    f_pts = [
        (y_fk_ramp0, z_sled - 0.15),
        (y_fk_back, z_sled - 0.15),
        (y_fk_back, z_fk_top),
        (y_fk_front, z_fk_top),
        (y_fk_ramp0, z_sled),
    ]
    for sign in (-1.0, 1.0):
        x0 = half_slot if sign > 0 else -(half_slot + tine_w)
        yz_plane = Plane(origin=(x0, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
        with BuildPart() as bp_f:
            with BuildSketch(yz_plane):
                with BuildLine():
                    Polyline(*f_pts, close=True)
                make_face()
            extrude(amount=tine_w)
        body = body.fuse(bp_f.part)

    # 45-deg center tie-web bridging the two tines cleanly BELOW the U-slot (Z <= +0.05)
    y_web_ramp0 = y_fk_front + (z_slot_bot - z_sled)  # 115.20 mm (EXACT 45.0 deg!)
    web_yz = Plane(origin=(-half_slot - 0.10, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
    w_pts = [
        (y_web_ramp0, z_sled - 0.15),
        (y_fk_back, z_sled - 0.15),
        (y_fk_back, z_slot_bot),
        (y_fk_front, z_slot_bot),
        (y_web_ramp0, z_sled),
    ]
    with BuildPart() as bp_web:
        with BuildSketch(web_yz):
            with BuildLine():
                Polyline(*w_pts, close=True)
            make_face()
        extrude(amount=2.0 * half_slot + 0.20)
    body = body.fuse(bp_web.part)

    # 0.20 mm 45-deg top lead-in bevels on inner U-fork edges (Z = +1.25..+1.45)
    bevel = 0.20
    with BuildPart() as bp_leadin:
        with BuildSketch(xz_plane(y_fk_front + 0.20)):
            with BuildLine():
                Polyline(
                    (-half_slot, z_fk_top - bevel),
                    (half_slot, z_fk_top - bevel),
                    (half_slot + bevel, z_fk_top + 0.05),
                    (-half_slot - bevel, z_fk_top + 0.05),
                    close=True,
                )
            make_face()
        extrude(amount=(y_fk_front + 0.20) - (y_fk_back - 0.20))
    body = body.cut(bp_leadin.part)

    return body


def build_power_slider_panda_printable(cfg: CaseConfig) -> Part:
    """Universal 100% support-free TOP-MOUNT ALPS power slider oriented FRONT-FACE-DOWN
    flat on Z = 0 (H = 23.30 mm, 0 supports, max overhang <= 45 deg, dead-flat bed adhesion!).
    """
    local = _build_power_slider_panda_local(cfg)
    rotated = local.moved(Location((0.0, 0.0, 0.0), (-90.0, 0.0, 0.0)))
    bb = rotated.bounding_box()
    cx = (bb.min.X + bb.max.X) / 2.0
    cy = (bb.min.Y + bb.max.Y) / 2.0
    return rotated.moved(Location((-cx, -cy, -bb.min.Z)))


def build_power_slider_panda_assembled(
    geom: dict[str, Any],
    cfg: CaseConfig,
    hand: str = "right",
    state: str = "on",
) -> Part:
    """Assembled TOP-MOUNT ALPS power slider seated inside unchanged v4.5 USB-C arch."""
    if state not in ("on", "off"):
        raise ValueError(f"state must be 'on' or 'off', got {state!r}")
    dx = (-cfg.alps_travel / 2.0) if state == "on" else (cfg.alps_travel / 2.0)
    placed = _build_power_slider_panda_local(cfg).moved(Location((cfg.alps_center_x + dx, 0.0, 0.0)))
    return _mirror_if_left(placed, geom, hand)


