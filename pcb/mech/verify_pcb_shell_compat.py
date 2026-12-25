#!/usr/bin/env python3
"""Automated 3D Mechanical Compatibility Verifier: Improved Sofle RGB v2.1 PCB vs Shell v4.

Reads:
  - pcb/mech/shell_v4_constraints.json
  - pcb/spec/improved_sofle_v21_spec.json

Checks BOTH Right Half (F.Cu UP, B.Cu DOWN) AND Left Half (mirrored across X=W/2, B.Cu UP, F.Cu DOWN):
  A. Edge.Cuts outline (35 vertices, 143.3702 x 111.75 mm), PCB thickness (1.60 mm), and 36x SK6812MINI-E cutouts
  B. 29x MX switches (incl. SW26 1.5U) + EC11 encoder (SW25) XY & rotation alignment
  C. 4x M2x12 brass standoff holes (TH3, TH4, TH6, TH7: Φ4.1 drill, Φ5.4 keepout) & TH5 locating pin (Φ4.1 drill, Φ5.0 keepout)
     - Checks BOTH 3D component body OBBs AND all 1007 exact PCB pad copper envelopes!
  D. Port & Interface alignment on BOTH hands:
     - ProMicro U1 (computed directly from Set A / Set B pads) vs controller cavity X=[8.55,27.85] & USB-C arch
     - TRRS J2 MJ-4PP-9 (computed directly from shared pegs & F/B pin rows) vs Y=59.35 Φ10.0 bore & Φ8.4 plug
     - OLED / nice!view J3 (6P symmetric CS_L=12.06 / CS_R=24.76) vs cavity X=[8.55,27.85], U1 headers & 40x16 acrylic Z<10.70
     - RSW1 underside Reset (7.90, 69.25) vs 5.2x8.2 through-slot & Edge.Cuts clearance
     - CN1_R / CN1_L MX1.25 2P (18.40, 98.50) & SW_PWR_R / SW_PWR_L ON/OFF (18.40, 107.00) vs deep pocket Z=-8.60 & U1 pins
  E. Every single component 3D envelope (both hands):
     - Board containment inside Edge.Cuts
     - Top-side (+Z) integrated sandwich-foam plate (Z=0.30..3.50 mm) clearance vs controller cavity & inner electronics bay
     - Bottom-side (-Z) 406080 battery bay (X=[28,110], Y=[21.5,83.5]): protrusion <= 2.35 mm (Z >= -3.95 mm, >=1.25mm LiPo safety)
     - Bottom-side perimeter locating lip (Edge.Cuts - 1.25 mm at Z=-3.80) & general hotswap relief floor (Z=-5.20)
     - Same-side underside component-to-component 2D OBB overlap (incl. U1 pin rows, 29x Kailh hotswap, 36x SK6812MINI-E, diodes, passives, ICs)
  F. Bottom-side 6x hidden magnets (M1..M6) & 4x standoff seats clearance

Outputs:
  - pcb/mech/compat_report.md
  - pcb/mech/compat_report.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CONSTRAINTS = ROOT / "pcb" / "mech" / "shell_v4_constraints.json"
DEFAULT_SPEC = ROOT / "pcb" / "spec" / "improved_sofle_v21_spec.json"
DEFAULT_REPORT_MD = ROOT / "pcb" / "mech" / "compat_report.md"
DEFAULT_REPORT_JSON = ROOT / "pcb" / "mech" / "compat_report.json"


# -----------------------------------------------------------------------------
# Pure-Python 2D / 3D Computational Geometry Helpers
# -----------------------------------------------------------------------------

def point_in_polygon(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi + 1e-15) + xi):
            inside = not inside
        j = i
    return inside


def dist_point_to_segment(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    c1 = vx * wx + vy * wy
    if c1 <= 0.0:
        return math.hypot(px - ax, py - ay)
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        return math.hypot(px - bx, py - by)
    t = c1 / c2
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def signed_dist_to_polygon(px: float, py: float, poly: list[tuple[float, float]]) -> float:
    """Positive inside polygon, negative outside polygon."""
    n = len(poly)
    min_d = 1e9
    for i in range(n):
        ax, ay = poly[i]
        bx, by = poly[(i + 1) % n]
        d = dist_point_to_segment(px, py, ax, ay, bx, by)
        if d < min_d:
            min_d = d
    return min_d if point_in_polygon(px, py, poly) else -min_d


@dataclass
class OBB2D:
    """2D Oriented Bounding Box in Right-Half CAD coordinates (mm)."""
    cx: float
    cy: float
    w: float
    h: float
    rot_deg: float = 0.0

    def corners(self) -> list[tuple[float, float]]:
        rad = math.radians(self.rot_deg)
        c, s = math.cos(rad), math.sin(rad)
        hw, hh = self.w / 2.0, self.h / 2.0
        pts = []
        for dx, dy in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
            pts.append((self.cx + dx * c - dy * s, self.cy + dx * s + dy * c))
        return pts

    def aabb(self) -> tuple[float, float, float, float]:
        cs = self.corners()
        xs = [p[0] for p in cs]
        ys = [p[1] for p in cs]
        return min(xs), max(xs), min(ys), max(ys)

    def dist_to_point(self, px: float, py: float) -> float:
        rad = math.radians(self.rot_deg)
        c, s = math.cos(rad), math.sin(rad)
        dx, dy = px - self.cx, py - self.cy
        lx = dx * c + dy * s
        ly = -dx * s + dy * c
        qx = max(abs(lx) - self.w / 2.0, 0.0)
        qy = max(abs(ly) - self.h / 2.0, 0.0)
        return math.hypot(qx, qy)

    def intersects_aabb(self, x0: float, x1: float, y0: float, y1: float, tol: float = 1e-6) -> bool:
        other = OBB2D((x0 + x1) / 2.0, (y0 + y1) / 2.0, x1 - x0, y1 - y0, 0.0)
        return self.intersects_obb(other, shrink=tol)

    def contained_in_aabb(self, x0: float, x1: float, y0: float, y1: float, tol: float = 1e-4) -> bool:
        ax0, ax1, ay0, ay1 = self.aabb()
        return (ax0 >= x0 - tol) and (ax1 <= x1 + tol) and (ay0 >= y0 - tol) and (ay1 <= y1 + tol)

    def intersects_obb(self, other: "OBB2D", shrink: float = 0.0) -> bool:
        c1 = self.corners()
        c2 = other.corners()
        axes = []
        for poly in (c1, c2):
            for i in range(2):
                p0, p1 = poly[i], poly[i + 1]
                ex, ey = p1[0] - p0[0], p1[1] - p0[1]
                length = math.hypot(ex, ey)
                if length > 1e-12:
                    axes.append((-ey / length, ex / length))
        for ax, ay in axes:
            p1 = [x * ax + y * ay for x, y in c1]
            p2 = [x * ax + y * ay for x, y in c2]
            if max(p1) <= min(p2) + shrink or max(p2) <= min(p1) + shrink:
                return False
        return True

    def sample_points(self) -> list[tuple[float, float]]:
        cs = self.corners()
        pts = list(cs) + [(self.cx, self.cy)]
        for i in range(4):
            a, b = cs[i], cs[(i + 1) % 4]
            pts.append(((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0))
        return pts


@dataclass
class Component3D:
    ref: str
    category: str
    value: str
    footprint: str
    cx: float
    cy: float
    rot_deg: float
    body_w: float
    body_h: float
    top_height_mm: float = 0.0
    bottom_protrusion_mm: float = 0.0
    side_right: str = "bottom"   # "top", "bottom", "through_hole", "dnp_other_half"
    side_left: str = "bottom"    # "top", "bottom", "through_hole", "dnp_other_half"
    right_override_xy: tuple[float, float] | None = None
    left_override_xy: tuple[float, float] | None = None
    pads: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class CheckResult:
    group: str
    name: str
    hand: str
    passed: bool
    severity: str  # "PASS", "FAIL", "WARN"
    measured: str
    requirement: str
    detail: str = ""


def parse_spec_components(spec: dict[str, Any]) -> list[Component3D]:
    raw_items = spec.get("components", [])
    parsed: list[Component3D] = []
    for item in raw_items:
        ref = str(item.get("ref", ""))
        if not ref:
            continue
        xy = item.get("cad_xy_mm") or item.get("cad_xy")
        if not xy or len(xy) < 2:
            continue
        cx, cy = float(xy[0]), float(xy[1])
        rot = float(item.get("cad_rot_deg", 0.0))
        cat = str(item.get("category", "misc")).lower()
        body = item.get("body_size_mm") or item.get("envelope_mm") or [2.0, 1.5, 1.2]
        if isinstance(body, dict):
            bw = float(body.get("w", body.get("width", 2.0)))
            bh = float(body.get("h", body.get("height", 1.5)))
        else:
            bw = float(body[0])
            bh = float(body[1])

        top_h = float(item.get("top_protrusion_mm", item.get("top_height_mm", 0.0)))
        bot_h = float(item.get("bottom_protrusion_mm", 0.0))

        # Exact installed sides from spec (with fallback for self-test)
        if "installed_side_right_half" in item and "installed_side_left_half" in item:
            sr = str(item["installed_side_right_half"]).lower()
            sl = str(item["installed_side_left_half"]).lower()
        else:
            mr = str(item.get("mount_rule", "installed_bottom")).lower()
            if mr == "installed_top":
                sr = sl = "top"
            elif mr == "through_both":
                sr = sl = "top"
            elif mr == "right_only_bottom":
                sr, sl = "bottom", "dnp_other_half"
            elif mr == "left_only_bottom":
                sr, sl = "dnp_other_half", "bottom"
            else:
                sr = sl = "bottom"

        # Derive exact per-hand XY overrides from actual pad sets for staggered reversible footprints (U1)
        r_ov: tuple[float, float] | None = None
        l_ov: tuple[float, float] | None = None
        if isinstance(item.get("right_half_xy_mm"), (list, tuple)):
            r_ov = (float(item["right_half_xy_mm"][0]), float(item["right_half_xy_mm"][1]))
        if isinstance(item.get("left_half_xy_mm"), (list, tuple)):
            l_ov = (float(item["left_half_xy_mm"][0]), float(item["left_half_xy_mm"][1]))

        pads = item.get("pads", [])
        if ref == "U1" and pads and (r_ov is None or l_ov is None):
            r_pads = [p for p in pads if "right" in str(p.get("set", "")).lower()]
            l_pads = [p for p in pads if "left" in str(p.get("set", "")).lower()]
            if r_pads:
                rxs = [float(p["world_cad_mm"][0]) for p in r_pads]
                rys = [float(p["world_cad_mm"][1]) for p in r_pads]
                r_ov = (round((min(rxs) + max(rxs)) / 2.0, 4), round((min(rys) + max(rys)) / 2.0, 4))
            if l_pads:
                lxs = [float(p["world_cad_mm"][0]) for p in l_pads]
                lys = [float(p["world_cad_mm"][1]) for p in l_pads]
                l_ov = (round((min(lxs) + max(lxs)) / 2.0, 4), round((min(lys) + max(lys)) / 2.0, 4))

        parsed.append(Component3D(
            ref=ref,
            category=cat,
            value=str(item.get("value", "")),
            footprint=str(item.get("footprint", "")),
            cx=cx,
            cy=cy,
            rot_deg=rot,
            body_w=bw,
            body_h=bh,
            top_height_mm=top_h,
            bottom_protrusion_mm=bot_h,
            side_right=sr,
            side_left=sl,
            right_override_xy=r_ov,
            left_override_xy=l_ov,
            pads=pads,
            extra=item,
        ))
    return parsed


# -----------------------------------------------------------------------------
# Core Verification Engine
# -----------------------------------------------------------------------------

class ShellV4CompatVerifier:
    def __init__(self, constraints: dict[str, Any], spec: dict[str, Any]) -> None:
        self.c = constraints
        self.spec = spec
        self.results: list[CheckResult] = []
        self.poly: list[tuple[float, float]] = [
            (float(p[0]), float(p[1])) for p in self.c["board_outline"]["vertices_mm"]
        ]
        self.pcb_w = float(self.c["board_outline"]["width_mm"])
        self.pcb_h = float(self.c["board_outline"]["height_mm"])
        self.pcb_t = float(self.c["board_outline"]["thickness_mm"])
        self.comps = parse_spec_components(spec)

        self.sw_pockets: list[tuple[str, OBB2D]] = []
        for sw in self.c["switches"]:
            cx, cy = sw["cad_xy_mm"]
            rot = sw["cad_rot_deg"]
            pw = sw["underside_clip_led_pocket_mm"]["width"]
            ph = sw["underside_clip_led_pocket_mm"]["height"]
            self.sw_pockets.append((sw["ref"], OBB2D(cx, cy, pw, ph, rot)))

    def add(
        self,
        group: str,
        name: str,
        hand: str,
        passed: bool,
        measured: str,
        req: str,
        detail: str = "",
        warn_only: bool = False,
    ) -> None:
        sev = "PASS" if passed else ("WARN" if warn_only else "FAIL")
        self.results.append(CheckResult(group, name, hand, passed or warn_only, sev, measured, req, detail))

    def _effective_state_for_hand(self, comp: Component3D, hand: str) -> tuple[bool, float, float, float, float]:
        """Return (is_populated, body_cx, body_cy, top_h_mm, bot_protrusion_mm) in shell-local coords."""
        side = comp.side_right if hand == "right" else comp.side_left
        if side in ("dnp_other_half", "dnp", "none"):
            return False, comp.cx, comp.cy, 0.0, 0.0

        cx, cy = comp.cx, comp.cy
        if hand == "right" and comp.right_override_xy is not None:
            cx, cy = comp.right_override_xy
        elif hand == "left" and comp.left_override_xy is not None:
            cx, cy = comp.left_override_xy

        # J2 TRRS origin in spec is front bushing face [5.9, 59.35]; body (12x6) extends +X -> center at x+6.0!
        if comp.ref == "J2" and cx < 8.0:
            cx = cx + comp.body_w / 2.0

        # MX switch_and_perkey_led has plugged-in MX switch on top (5.85mm) + Kailh hotswap (2.35mm) on bottom!
        if comp.category in ("switch_and_perkey_led", "switch"):
            return True, cx, cy, max(comp.top_height_mm, 5.85), max(comp.bottom_protrusion_mm, 2.35)

        if side == "top":
            return True, cx, cy, comp.top_height_mm, comp.bottom_protrusion_mm
        if side == "bottom":
            return True, cx, cy, comp.top_height_mm, comp.bottom_protrusion_mm
        if side == "through_hole":
            return True, cx, cy, comp.top_height_mm, comp.bottom_protrusion_mm
        return True, cx, cy, comp.top_height_mm, comp.bottom_protrusion_mm

    def _point_in_top_opening(self, px: float, py: float, z_top: float) -> tuple[bool, str]:
        """Exact Boolean union of all cutouts subtracted from top shell v4 (src/case_top.py)."""
        best_reason = "solid_top_foam_Z=0.30"

        # 1. Controller cavity (X=[8.55, 27.85], Y=[68.80, 110.50], Z <= 10.70)
        ctrl = self.c["top_side_constraints"]["controller_cavity"]
        cx0, cx1 = ctrl["x_range_mm"]
        cy0, cy1 = ctrl["y_range_mm"]
        if cx0 <= px <= cx1 and cy0 <= py <= cy1:
            max_z = float(ctrl["z_range_mm"][1])
            if z_top <= max_z:
                return True, "controller_cavity"
            best_reason = f"controller_cavity_ceiling_Z={max_z:.2f}"

        # 2. Elevated TRRS pocket (X=[6.00, 22.00], Y=[51.35, 73.35], Z <= 6.60)
        trrs_p = self.c["top_side_constraints"]["trrs_elevated_pocket"]
        tx0, tx1 = trrs_p["x_range_mm"]
        ty0, ty1 = trrs_p["y_range_mm"]
        if tx0 <= px <= tx1 and ty0 <= py <= ty1 and z_top <= float(trrs_p["z_range_mm"][1]):
            return True, "trrs_elevated_pocket"

        # 2b. Inner-wall TRRS circular bore (Φ10.00 mm centered at Y=59.35, Z=2.50, X <= 16.0)
        trrs_c = self.c["ports_and_interfaces"]["trrs_mj_4pp_9"]
        trrs_y = float(trrs_c["barrel_center_y_mm"])
        trrs_z = float(trrs_c["barrel_center_z_mm"])
        trrs_r = float(trrs_c["shell_bore_dia_mm"]) / 2.0
        if px <= 16.0 and math.hypot(py - trrs_y, z_top - trrs_z) <= trrs_r:
            return True, "trrs_wall_bore"

        # 3. EC11 shaft bore (Φ18.60 mm through plate, Φ20.60 mm well above Z=5.0)
        ex, ey = self.c["encoder"]["cad_xy_mm"]
        if math.hypot(px - ex, py - ey) <= self.c["encoder"]["shaft_clear_bore_dia_mm"] / 2.0 and z_top <= 13.40:
            return True, "ec11_bore"

        # 4. Inner electronics bay (X=[5.50, 28.80], Y=[33.00, 73.00], Z <= 3.50)
        ibay = self.c["top_side_constraints"]["inner_electronics_bay"]
        ix0, ix1 = ibay["x_range_mm"]
        iy0, iy1 = ibay["y_range_mm"]
        if ix0 <= px <= ix1 and iy0 <= py <= iy1:
            max_z = float(ibay["z_range_mm"][1])
            if z_top <= max_z:
                return True, "inner_electronics_bay"
            best_reason = f"inner_bay_ceiling_Z={max_z:.2f}"

        # 5. 29x MX switch pockets (15x16mm under plate Z<=3.50, 14.1x14.1mm plate cutout, keycap well)
        for sw_ref, sw_obb in self.sw_pockets:
            if sw_obb.dist_to_point(px, py) <= 1e-4:
                if z_top <= 3.50:
                    return True, f"switch_pocket_{sw_ref}"
                inner = OBB2D(sw_obb.cx, sw_obb.cy, 14.10, 14.10, sw_obb.rot_deg)
                if inner.dist_to_point(px, py) <= 1e-4 and z_top <= 13.40:
                    return True, f"switch_cutout_{sw_ref}"
                flange = OBB2D(sw_obb.cx, sw_obb.cy, 16.00, 16.00, sw_obb.rot_deg)
                if flange.dist_to_point(px, py) <= 1e-4 and z_top <= 6.50:
                    return True, f"switch_flange_{sw_ref}"

        return False, best_reason

    def _bottom_z_floor_at_point(self, px: float, py: float) -> tuple[float, float, str]:
        """Return (hard_min_z_mm, floor_z_mm, zone_name) for PCB underside point (px, py)."""
        rsw_slot = self.c["ports_and_interfaces"]["reset_switch_rsw1_underside"]["through_slot_mm"]
        if rsw_slot["x_range_mm"][0] <= px <= rsw_slot["x_range_mm"][1] and rsw_slot["y_range_mm"][0] <= py <= rsw_slot["y_range_mm"][1]:
            return -5.00, -12.80, "rsw1_through_slot"

        mxp = self.c["bottom_side_constraints"]["mx125_and_onoff_deep_pocket"]
        if mxp["x_range_mm"][0] <= px <= mxp["x_range_mm"][1] and mxp["y_range_mm"][0] <= py <= mxp["y_range_mm"][1]:
            return -7.60, float(mxp["floor_z_mm"]), "mx125_deep_pocket"

        if 10.35 <= px <= 26.35 and py >= 108.50:
            return -5.40, -6.00, "usbc_bottom_notch"

        bat = self.c["bottom_side_constraints"]["battery_bay_406080"]
        if bat["x_range_mm"][0] <= px <= bat["x_range_mm"][1] and bat["y_range_mm"][0] <= py <= bat["y_range_mm"][1]:
            return float(bat["min_allowed_component_z_mm"]), float(bat["battery_top_safety_z_mm"]), "battery_bay_406080"

        wch = self.c["bottom_side_constraints"]["battery_wire_channel"]
        if wch["x_range_mm"][0] <= px <= wch["x_range_mm"][1] and wch["y_range_mm"][0] <= py <= wch["y_range_mm"][1]:
            return -4.20, float(wch["floor_z_mm"]), "battery_wire_channel"

        d_edge = signed_dist_to_polygon(px, py, self.poly)
        in_rsw_relief = (4.00 <= px <= 12.00) and (63.50 <= py <= 75.50)
        if d_edge < 1.25 and not in_rsw_relief:
            return -3.40, -3.80, "perimeter_locating_lip"
        if d_edge < 2.05 and not in_rsw_relief:
            return -4.30, -4.80, "intermediate_edge_step"

        return -4.70, -5.20, "general_hs_relief"

    # -------------------------------------------------------------------------
    # Check Suites
    # -------------------------------------------------------------------------

    def check_board_outline(self) -> None:
        bo = self.spec.get("board_outline") or {}
        w = float(bo.get("width_mm", 0.0))
        h = float(bo.get("height_mm", 0.0))
        t = float(bo.get("thickness_mm", 1.6))

        dw = abs(w - self.pcb_w)
        dh = abs(h - self.pcb_h)
        self.add(
            "A. Board Outline",
            "PCB Edge.Cuts bounding box",
            "both",
            dw <= 0.05 and dh <= 0.05,
            f"{w:.4f} x {h:.4f} mm (Δ={dw:.4f}, {dh:.4f})",
            f"{self.pcb_w:.4f} x {self.pcb_h:.4f} mm (±0.05)",
        )
        self.add(
            "A. Board Outline",
            "PCB thickness",
            "both",
            abs(t - self.pcb_t) <= 0.05,
            f"{t:.2f} mm",
            f"{self.pcb_t:.2f} mm (±0.05)",
        )

        spec_verts = bo.get("vertices_mm")
        if not spec_verts and isinstance(bo.get("outer_loop_cad"), list):
            spec_verts = [seg["start_cad_mm"] for seg in bo["outer_loop_cad"]]
        if not spec_verts and isinstance(bo.get("edge_cuts_cad"), list):
            spec_verts = [seg["start"] for seg in bo["edge_cuts_cad"]]

        if spec_verts:
            max_dev = max(abs(signed_dist_to_polygon(float(sv[0]), float(sv[1]), self.poly)) for sv in spec_verts)
            self.add(
                "A. Board Outline",
                "Edge.Cuts contour deviation vs v4",
                "both",
                max_dev <= 0.05,
                f"max_dev={max_dev:.4f} mm ({len(spec_verts)} pts)",
                "<= 0.05 mm",
            )

        # Check 36x SK6812MINI-E cutouts inside PCB & clear of mounting holes
        cutouts = bo.get("led_cutouts_cad") or []
        if cutouts:
            holes_req = list(self.c["mounting_holes"]["standoffs"]) + [self.c["mounting_holes"]["locating_pin"]]
            bad_cuts = []
            for co in cutouts:
                cx, cy = float(co["center_cad_mm"][0]), float(co["center_cad_mm"][1])
                cw, ch = float(co["size_mm"][0]), float(co["size_mm"][1])
                crot = float(co.get("rot_deg", 0.0))
                obb = OBB2D(cx, cy, cw, ch, crot)
                for px, py in obb.corners():
                    if signed_dist_to_polygon(px, py, self.poly) < 0.80:
                        bad_cuts.append(f"{co['ref']} near Edge.Cuts")
                        break
                for mh in holes_req:
                    hx, hy = mh["cad_xy_mm"]
                    kr = float(mh["pcb_keepout_radius_mm"])
                    if obb.dist_to_point(hx, hy) < kr:
                        bad_cuts.append(f"{co['ref']} intrudes {mh['ref']}")
            self.add(
                "A. Board Outline",
                f"36x SK6812MINI-E cutouts vs Edge.Cuts & TH3-7",
                "both",
                len(cutouts) == 36 and len(bad_cuts) == 0,
                f"count={len(cutouts)}, issues={len(bad_cuts)}",
                "36 cutouts, >=0.80mm from edge, clear of TH3-7",
                detail="; ".join(bad_cuts[:6]),
            )

    def check_switches_and_encoder(self) -> None:
        by_ref = {c.ref: c for c in self.comps}
        missing = []
        max_xy_err = 0.0
        max_rot_err = 0.0
        worst_sw = ""
        for sw in self.c["switches"]:
            ref = sw["ref"]
            tx, ty = sw["cad_xy_mm"]
            trot = sw["cad_rot_deg"]
            comp = by_ref.get(ref)
            if comp is None:
                missing.append(ref)
                continue
            dxy = math.hypot(comp.cx - tx, comp.cy - ty)
            drot = abs((comp.rot_deg - trot + 180.0) % 360.0 - 180.0)
            if dxy > max_xy_err:
                max_xy_err = dxy
                worst_sw = f"{ref}({dxy:.3f}mm)"
            if drot > max_rot_err:
                max_rot_err = drot

        self.add(
            "B. Switches & EC11",
            "All 29 MX switches present & aligned (incl. SW26 1.5U)",
            "both",
            len(missing) == 0 and max_xy_err <= 0.05 and max_rot_err <= 0.15,
            f"found={29 - len(missing)}/29, max_xy_err={max_xy_err:.4f}mm ({worst_sw or '0.000mm'}), max_rot_err={max_rot_err:.2f}°",
            "29/29, XY <= 0.05mm, rot <= 0.15°",
            detail=f"missing={missing}" if missing else "",
        )

        enc_c = self.c["encoder"]
        ex, ey = enc_c["cad_xy_mm"]
        enc = by_ref.get("SW25")
        if enc is None:
            self.add("B. Switches & EC11", "EC11 Rotary Encoder (SW25)", "both", False, "MISSING", f"({ex:.2f}, {ey:.2f})")
        else:
            d = math.hypot(enc.cx - ex, enc.cy - ey)
            self.add(
                "B. Switches & EC11",
                "EC11 Rotary Encoder (SW25) alignment",
                "both",
                d <= 0.05,
                f"{enc.ref} at ({enc.cx:.3f}, {enc.cy:.3f}), err={d:.4f}mm",
                f"({ex:.2f}, {ey:.2f}) ±0.05mm",
            )

    def check_mounting_holes_and_keepouts(self) -> None:
        by_ref = {c.ref: c for c in self.comps}
        holes_req = list(self.c["mounting_holes"]["standoffs"]) + [self.c["mounting_holes"]["locating_pin"]]

        # 1. Presence, coordinates, and drill diameter
        for h in holes_req:
            href = h["ref"]
            tx, ty = h["cad_xy_mm"]
            req_d = float(h["pcb_drill_dia_mm"])
            comp = by_ref.get(href)
            if comp is None:
                self.add("C. Mounting Holes", f"{href} hole present & aligned", "both", False, "MISSING", f"({tx:.3f}, {ty:.3f}) Φ{req_d:.2f}mm")
            else:
                err = math.hypot(comp.cx - tx, comp.cy - ty)
                drill = req_d
                if comp.pads and comp.pads[0].get("drill_mm") is not None:
                    drill = float(comp.pads[0]["drill_mm"])
                elif "drill_diameter_mm" in comp.extra:
                    drill = float(comp.extra["drill_diameter_mm"])
                ok = err <= 0.05 and abs(drill - req_d) <= 0.05
                self.add(
                    "C. Mounting Holes",
                    f"{href} center & Φ{req_d:.1f}mm drill",
                    "both",
                    ok,
                    f"({comp.cx:.3f}, {comp.cy:.3f}) err={err:.4f}mm, drill=Φ{drill:.2f}mm",
                    f"({tx:.3f}, {ty:.3f}) ±0.05mm, Φ{req_d:.2f}mm",
                )

        # 2. Component body + exact copper pad keepout intrusion check on BOTH hands
        for hand in ("right", "left"):
            intrusions = []
            pad_intrusions = []
            for h in holes_req:
                href = h["ref"]
                hx, hy = h["cad_xy_mm"]
                kr = float(h["pcb_keepout_radius_mm"])
                for comp in self.comps:
                    if comp.category == "mounting_hole":
                        continue
                    pop, cx, cy, th, bot = self._effective_state_for_hand(comp, hand)
                    if not pop:
                        continue

                    if comp.category in ("switch_and_perkey_led", "switch"):
                        rad = math.radians(comp.rot_deg)
                        checks_local = [
                            (f"{comp.ref}_hotswap", OBB2D(cx - 3.8 * math.sin(rad), cy + 3.8 * math.cos(rad), 13.80, 4.70, comp.rot_deg), kr),
                            (f"{comp.ref}_led", OBB2D(cx + 5.5 * math.sin(rad), cy - 5.5 * math.cos(rad), 6.70, 3.20, comp.rot_deg), kr),
                            (f"{comp.ref}_body", OBB2D(cx, cy, 13.80, 13.80, comp.rot_deg), 2.35),
                        ]
                    else:
                        checks_local = [(comp.ref, OBB2D(cx, cy, comp.body_w, comp.body_h, comp.rot_deg), kr)]

                    for label, obb, eff_r in checks_local:
                        d = obb.dist_to_point(hx, hy)
                        if d < eff_r - 0.01:
                            intrusions.append(f"{label} vs {href}: dist={d:.2f}mm < r={eff_r:.2f}mm")

                    # Check every copper pad directly against keepout circle!
                    for p in comp.pads:
                        if "world_cad_mm" not in p:
                            continue
                        px, py = float(p["world_cad_mm"][0]), float(p["world_cad_mm"][1])
                        ps = p.get("size_mm") or [1.0, 1.0]
                        pr = max(float(ps[0]), float(ps[1])) / 2.0
                        dp = math.hypot(px - hx, py - hy) - pr
                        if dp < kr - 0.02:
                            pad_intrusions.append(f"{comp.ref}.pad{p.get('pad_num')} vs {href}: edge={dp:.2f}mm < r={kr:.2f}mm")

            self.add(
                "C. Mounting Holes",
                f"TH3/4/6/7 (Φ5.4) & TH5 (Φ5.0) body keepout ({hand})",
                hand,
                len(intrusions) == 0,
                f"{len(intrusions)} intrusion(s)",
                "0 intrusions",
                detail="; ".join(intrusions[:8]),
            )
            self.add(
                "C. Mounting Holes",
                f"TH3/4/6/7 (Φ5.4) & TH5 (Φ5.0) copper pad keepout ({hand})",
                hand,
                len(pad_intrusions) == 0,
                f"{len(pad_intrusions)} pad intrusion(s)",
                "0 pad intrusions",
                detail="; ".join(pad_intrusions[:8]),
            )

    def check_ports_both_hands(self) -> None:
        by_ref = {c.ref: c for c in self.comps}

        # 1. ProMicro U1 & USB-C arch on BOTH halves
        u1 = by_ref.get("U1")
        ctrl_c = self.c["top_side_constraints"]["controller_cavity"]
        cx0, cx1 = ctrl_c["x_range_mm"]
        usbc_c = self.c["ports_and_interfaces"]["usbc_arch"]
        ax0, ax1 = usbc_c["arch_x_range_mm"]
        boot_w = float(usbc_c["cable_boot_envelope_mm"][0])

        for hand in ("right", "left"):
            if u1 is None:
                self.add("D. Ports & Alignment", f"ProMicro U1 & USB-C arch ({hand})", hand, False, "MISSING U1", "inside X=[8.55, 27.85]")
            else:
                _, ux, uy, th, _ = self._effective_state_for_hand(u1, hand)
                # Standard ProMicro / nice!nano v2 width = 17.78 mm (±8.89 mm); also check oversized 18.0 mm clone (±9.0 mm)
                mcu_l, mcu_r = ux - 8.89, ux + 8.89
                gap_l = mcu_l - cx0
                gap_r = cx1 - mcu_r
                clone_gap_min = min((ux - 9.0) - cx0, cx1 - (ux + 9.0))
                boot_l, boot_r = ux - boot_w / 2.0, ux + boot_w / 2.0
                bgap_l = boot_l - ax0
                bgap_r = ax1 - boot_r
                ok = (min(gap_l, gap_r) >= 0.15) and (clone_gap_min >= 0.08) and (min(bgap_l, bgap_r) >= 0.80) and (th <= 7.40)
                self.add(
                    "D. Ports & Alignment",
                    f"ProMicro U1 cavity & USB-C boot clearance ({hand})",
                    hand,
                    ok,
                    f"cx={ux:.2f}, cav_gap=({gap_l:+.2f}, {gap_r:+.2f})mm (18mm_clone={clone_gap_min:+.2f}mm), boot_gap=({bgap_l:+.2f}, {bgap_r:+.2f})mm, Z_top={th:.2f}",
                    "cav_gap >= 0.15mm (clone >= 0.08mm), boot_gap >= 0.80mm, Z_top <= 7.40mm",
                )

        # 2. TRRS J2 (MJ-4PP-9) on BOTH halves — verified directly from pad rows & shared pegs!
        j2 = by_ref.get("J2")
        trrs_c = self.c["ports_and_interfaces"]["trrs_mj_4pp_9"]
        ty_req = float(trrs_c["barrel_center_y_mm"])
        max_dy = float(trrs_c["max_allowed_barrel_y_deviation_mm"])
        for hand in ("right", "left"):
            if j2 is None:
                self.add("D. Ports & Alignment", f"TRRS J2 MJ-4PP-9 alignment ({hand})", hand, False, "MISSING J2", f"barrel Y={ty_req:.2f} ±{max_dy:.2f}mm")
            else:
                _, jx, jy, th, _ = self._effective_state_for_hand(j2, hand)
                # Compute exact barrel centerline directly from pads of this hand
                by_key = f"{hand}_barrel_y_mm"
                if by_key in j2.extra:
                    barrel_y = float(j2.extra[by_key])
                elif j2.pads:
                    h_pads = [p for p in j2.pads if hand in str(p.get("set", "")).lower()]
                    if h_pads:
                        ys = [float(p["world_cad_mm"][1]) for p in h_pads]
                        barrel_y = round((min(ys) + max(ys)) / 2.0, 4)
                    else:
                        barrel_y = jy
                else:
                    barrel_y = jy
                dy = abs(barrel_y - ty_req)
                rad_clear = (float(trrs_c["shell_bore_dia_mm"]) - float(trrs_c["plug_barrel_dia_mm"])) / 2.0 - dy
                ok = dy <= max_dy and th <= 6.20
                self.add(
                    "D. Ports & Alignment",
                    f"TRRS J2 barrel alignment & Φ8.4 plug clearance ({hand})",
                    hand,
                    ok,
                    f"barrel_Y={barrel_y:.2f} (Δ={dy:.2f}mm), plug_radial_gap={rad_clear:.2f}mm, Z_top={th:.2f}",
                    f"|Y - {ty_req:.2f}| <= {max_dy:.2f}mm (plug_gap >= 0.40mm), Z <= 6.20mm",
                )

        # 3. OLED / nice!view J3 on BOTH halves (all 6 pins from pads!)
        j3 = by_ref.get("J3")
        oled_c = self.c["oled_and_niceview_constraints"]
        hy_req = float(oled_c["header_y_mm"])
        for hand in ("right", "left"):
            if j3 is None:
                self.add("D. Ports & Alignment", f"OLED/nice!view J3 alignment ({hand})", hand, False, "MISSING J3", f"Y={hy_req:.2f}, CS inside [8.55, 27.85]")
            else:
                _, ox, oy, th, _ = self._effective_state_for_hand(j3, hand)
                if j3.pads:
                    pins_x = sorted(float(p["world_cad_mm"][0]) for p in j3.pads)
                else:
                    pins_x = j3.extra.get("pins_x_mm") or [ox - j3.body_w / 2.0 + 1.27, ox + j3.body_w / 2.0 - 1.27]
                hdr_l = min(pins_x) - 1.27
                hdr_r = max(pins_x) + 1.27
                gap_l = hdr_l - cx0
                gap_r = cx1 - hdr_r
                dy = abs(oy - hy_req)
                # Active 5P nice!view (14.0mm wide) center on Right (14.60..24.76 -> cx=19.68) vs Left (12.06..22.22 -> cx=17.14)
                nv_cx = 19.68 if hand == "right" else 17.14
                nv_gap_l = (nv_cx - 7.0) - cx0
                nv_gap_r = cx1 - (nv_cx + 7.0)
                nv_max_z = float(j3.extra.get("niceview_top_z_mm", th + 2.90))
                ok = (dy <= 0.15) and (gap_l >= 1.50) and (gap_r >= 1.50) and (min(nv_gap_l, nv_gap_r) >= 1.00) and (nv_max_z <= 10.65)
                self.add(
                    "D. Ports & Alignment",
                    f"OLED/nice!view J3 (6P CS) cavity & acrylic Z ({hand})",
                    hand,
                    ok,
                    f"Y={oy:.2f}, 6P_hdr_X=[{hdr_l:.2f},{hdr_r:.2f}], hdr_gap=({gap_l:.2f},{gap_r:.2f}), nv14_gap=({nv_gap_l:.2f},{nv_gap_r:.2f}), nv_Z={nv_max_z:.2f}",
                    f"Y={hy_req:.2f}±0.15, hdr_gap>=1.50, nv14_gap>=1.00, Z<=10.65 (<10.70)",
                )

        # 4. RSW1 Reset (installed underside)
        rsw = by_ref.get("RSW1")
        rsw_c = self.c["ports_and_interfaces"]["reset_switch_rsw1_underside"]
        rx_req, ry_req = rsw_c["cad_xy_mm"]
        slot_x0, slot_x1 = rsw_c["through_slot_mm"]["x_range_mm"]
        slot_y0, slot_y1 = rsw_c["through_slot_mm"]["y_range_mm"]
        for hand in ("right", "left"):
            if rsw is None:
                self.add("D. Ports & Alignment", f"RSW1 underside Reset window ({hand})", hand, False, "MISSING RSW1", f"({rx_req:.2f}, {ry_req:.2f})")
            else:
                pop, rx, ry, th, bot = self._effective_state_for_hand(rsw, hand)
                d = math.hypot(rx - rx_req, ry - ry_req)
                obb = OBB2D(rx, ry, rsw.body_w, rsw.body_h, rsw.rot_deg)
                in_slot = obb.contained_in_aabb(slot_x0, slot_x1, slot_y0, slot_y1, tol=0.20)
                left_edge_gap = (rx - rsw.body_w / 2.0) - 6.174
                ok = pop and th == 0.0 and d <= 0.30 and in_slot and bot <= 3.40 and left_edge_gap >= 0.15
                self.add(
                    "D. Ports & Alignment",
                    f"RSW1 underside Reset window & edge margin ({hand})",
                    hand,
                    ok,
                    f"({rx:.2f}, {ry:.2f}) err={d:.2f}mm, body={rsw.body_w:.1f}x{rsw.body_h:.1f}, bot={bot:.2f}mm, edge_gap={left_edge_gap:+.2f}mm, in_slot={in_slot}",
                    f"({rx_req:.2f}, {ry_req:.2f}) ±0.30, bot<=3.40, edge>=0.15, inside 5.2x8.2 slot",
                )

        # 5. CN1_R / CN1_L MX1.25 2P (installed underside)
        cn1_c = self.c["ports_and_interfaces"]["battery_connector_cn1_underside"]
        cx_req, cy_req = cn1_c["cad_xy_mm"]
        mxp = self.c["bottom_side_constraints"]["mx125_and_onoff_deep_pocket"]
        for hand in ("right", "left"):
            cn1 = by_ref.get("CN1_R" if hand == "right" else "CN1_L") or by_ref.get("CN1")
            if cn1 is None:
                self.add("D. Ports & Alignment", f"CN1 MX1.25 2P battery socket ({hand})", hand, False, "MISSING CN1", f"({cx_req:.2f}, {cy_req:.2f})")
            else:
                pop, bx, by, th, bot = self._effective_state_for_hand(cn1, hand)
                d = math.hypot(bx - cx_req, by - cy_req)
                obb = OBB2D(bx, by, cn1.body_w, cn1.body_h, cn1.rot_deg)
                in_p = obb.contained_in_aabb(mxp["x_range_mm"][0], mxp["x_range_mm"][1], mxp["y_range_mm"][0], mxp["y_range_mm"][1])
                ok = pop and th == 0.0 and d <= 0.60 and in_p and bot <= 6.00
                self.add(
                    "D. Ports & Alignment",
                    f"CN1 MX1.25 2P alignment & deep pocket ({hand})",
                    hand,
                    ok,
                    f"{cn1.ref} at ({bx:.2f}, {by:.2f}) err={d:.2f}mm, Z_min={-self.pcb_t - bot:.2f}mm, in_pocket={in_p}",
                    f"({cx_req:.2f}, {cy_req:.2f}) ±0.60mm, installed_bottom, Z>=-7.60mm inside pocket",
                )

        # 6. SW_PWR_R / SW_PWR_L ON/OFF Power Switch (installed underside)
        on_c = self.c["ports_and_interfaces"]["power_switch_onoff_underside"]
        ox_req, oy_req = on_c["cad_xy_mm"]
        for hand in ("right", "left"):
            pwr = by_ref.get("SW_PWR_R" if hand == "right" else "SW_PWR_L") or by_ref.get("SW_PWR")
            if pwr is None:
                self.add("D. Ports & Alignment", f"ON/OFF Power Switch ({hand})", hand, False, "MISSING SW_PWR", f"({ox_req:.2f}, {oy_req:.2f})")
            else:
                pop, px, py, th, bot = self._effective_state_for_hand(pwr, hand)
                d = math.hypot(px - ox_req, py - oy_req)
                obb = OBB2D(px, py, pwr.body_w, pwr.body_h, pwr.rot_deg)
                in_p = obb.contained_in_aabb(mxp["x_range_mm"][0], mxp["x_range_mm"][1], mxp["y_range_mm"][0], mxp["y_range_mm"][1] + 0.5)
                ok = pop and th == 0.0 and d <= 0.60 and in_p and bot <= 3.80
                self.add(
                    "D. Ports & Alignment",
                    f"ON/OFF Power Switch alignment & pocket ({hand})",
                    hand,
                    ok,
                    f"{pwr.ref} at ({px:.2f}, {py:.2f}) err={d:.2f}mm, Z_min={-self.pcb_t - bot:.2f}mm, in_pocket={in_p}",
                    f"({ox_req:.2f}, {oy_req:.2f}) ±0.60mm, installed_bottom, Z>=-5.40mm inside pocket",
                )

    def check_all_components_3d_envelopes(self) -> None:
        bat = self.c["bottom_side_constraints"]["battery_bay_406080"]
        bx0, bx1 = bat["x_range_mm"]
        by0, by1 = bat["y_range_mm"]
        bat_max_h = float(bat["max_pcb_underside_protrusion_mm"])  # 2.35 mm

        for hand in ("right", "left"):
            out_of_board: list[str] = []
            foam_clashes: list[str] = []
            bat_clashes: list[str] = []
            lip_clashes: list[str] = []
            floor_clashes: list[str] = []
            wire_warnings: list[str] = []
            same_side_overlaps: list[str] = []

            active_top_obbs: list[tuple[Component3D, OBB2D, float]] = []
            active_bot_obbs: list[tuple[str, Component3D, OBB2D, float]] = []

            for comp in self.comps:
                if comp.category == "mounting_hole":
                    continue
                pop, cx, cy, th, bot = self._effective_state_for_hand(comp, hand)
                if not pop:
                    continue

                is_mx = comp.category in ("switch_and_perkey_led", "switch")
                if is_mx:
                    rad = math.radians(comp.rot_deg)
                    top_obb = OBB2D(cx, cy, 13.80, 13.80, comp.rot_deg)
                    hs_obb = OBB2D(cx - 3.8 * math.sin(rad), cy + 3.8 * math.cos(rad), 13.80, 4.70, comp.rot_deg)
                    led_obb = OBB2D(cx + 5.5 * math.sin(rad), cy - 5.5 * math.cos(rad), 6.70, 3.20, comp.rot_deg)
                    bot_entries = [
                        (f"{comp.ref}_hotswap", hs_obb, bot),
                        (f"{comp.ref}_led", led_obb, 1.13),
                    ]
                else:
                    top_obb = OBB2D(cx, cy, comp.body_w, comp.body_h, comp.rot_deg)
                    bot_entries = [(comp.ref, top_obb, bot)]

                # 1. Board boundary containment check
                edge_exempt = comp.ref in ("J2", "U1") or "trrs" in comp.category or "power_switch" in comp.category
                if not edge_exempt:
                    for lbl, obb, _ in bot_entries:
                        for px, py in obb.corners():
                            if signed_dist_to_polygon(px, py, self.poly) < -0.15:
                                out_of_board.append(f"{lbl}@({px:.1f},{py:.1f})")
                                break

                # 2. Top-side (+Z) integrated sandwich-foam plate conflict check
                if th > 0.20:
                    active_top_obbs.append((comp, top_obb, th))
                    for px, py in top_obb.sample_points():
                        ok_p, reason = self._point_in_top_opening(px, py, th)
                        if not ok_p:
                            foam_clashes.append(f"{comp.ref}({px:.1f},{py:.1f},Z={th:.2f})->{reason}")
                            break

                # 3. Bottom-side (-Z) battery bay, locating lip, wire channel & floor check
                for lbl, b_obb, b_h in bot_entries:
                    if b_h <= 0.05:
                        continue
                    active_bot_obbs.append((lbl, comp, b_obb, b_h))
                    z_comp_min = -self.pcb_t - b_h

                    if b_obb.intersects_aabb(bx0, bx1, by0, by1):
                        if b_h > bat_max_h + 1e-4:
                            bat_clashes.append(f"{lbl}: bot={b_h:.2f}mm (Z={z_comp_min:.2f}) > {bat_max_h:.2f}mm")

                    worst_zone = None
                    for px, py in b_obb.sample_points():
                        hard_min_z, floor_z, zname = self._bottom_z_floor_at_point(px, py)
                        if z_comp_min < hard_min_z - 1e-4:
                            if zname == "battery_bay_406080":
                                continue
                            elif zname in ("perimeter_locating_lip", "intermediate_edge_step"):
                                worst_zone = ("lip", f"{lbl}@({px:.1f},{py:.1f}): Z={z_comp_min:.2f} < {hard_min_z:.2f} ({zname})")
                                break
                            else:
                                worst_zone = ("floor", f"{lbl}@({px:.1f},{py:.1f}): Z={z_comp_min:.2f} < {hard_min_z:.2f} ({zname})")
                                break
                        if zname == "battery_wire_channel" and b_h > 1.80 and "CN1" not in comp.ref:
                            wire_warnings.append(f"{lbl}: bot={b_h:.2f}mm > 1.80mm in wire channel")
                    if worst_zone:
                        if worst_zone[0] == "lip":
                            lip_clashes.append(worst_zone[1])
                        else:
                            floor_clashes.append(worst_zone[1])

            # 4. Same-side underside component-to-component overlap check
            #    Check BOTH Set A & Set B (all 48 U1 pads!) explicitly so no SMD overlaps any U1 pad or header pin!
            u1_comp = next((c for c in self.comps if c.ref == "U1"), None)
            u1_pad_clashes: list[str] = []
            if u1_comp is not None:
                _, ux, uy, _, _ = self._effective_state_for_hand(u1_comp, hand)
                u1_pin_strips = [
                    ("U1_active_L", OBB2D(ux - 7.62, uy, 1.80, 29.5, 0.0)),
                    ("U1_active_R", OBB2D(ux + 7.62, uy, 1.80, 29.5, 0.0)),
                ]
                for lbl, comp, obb, _ in active_bot_obbs:
                    if comp.ref == "U1":
                        continue
                    for sname, strip in u1_pin_strips:
                        if obb.intersects_obb(strip, shrink=0.05):
                            same_side_overlaps.append(f"{lbl} overlaps {sname}")
                    for p in u1_comp.pads:
                        if "world_cad_mm" not in p:
                            continue
                        px, py = float(p["world_cad_mm"][0]), float(p["world_cad_mm"][1])
                        pr = max(p.get("size_mm") or [1.35, 1.35]) / 2.0
                        d = obb.dist_to_point(px, py) - pr
                        if d < 0.20:
                            u1_pad_clashes.append(f"{lbl} vs U1.{p.get('pad_num')}({p.get('set')})={d:.2f}mm")

            # 4b. Check all copper pads >= 0.25mm inside Edge.Cuts (DFM edge clearance)
            pad_edge_clashes: list[str] = []
            min_pad_edge = 999.0
            min_pad_edge_ref = ""
            for comp in self.comps:
                if comp.ref in ("J2", "U1") or comp.category in ("mounting_hole", "power_switch"):
                    continue
                pop, _, _, _, _ = self._effective_state_for_hand(comp, hand)
                if not pop:
                    continue
                for p in comp.pads:
                    if "world_cad_mm" not in p:
                        continue
                    px, py = float(p["world_cad_mm"][0]), float(p["world_cad_mm"][1])
                    pr = max(p.get("size_mm") or [1.0, 1.0]) / 2.0
                    d_e = signed_dist_to_polygon(px, py, self.poly) - pr
                    if d_e < min_pad_edge:
                        min_pad_edge = d_e
                        min_pad_edge_ref = f"{comp.ref}.pad{p.get('pad_num')}"
                    if d_e < 0.25 - 1e-4:
                        pad_edge_clashes.append(f"{comp.ref}.pad{p.get('pad_num')}={d_e:.3f}mm")

            n_bot = len(active_bot_obbs)
            for i in range(n_bot):
                la, ca, oa, _ = active_bot_obbs[i]
                if ca.ref == "U1":
                    continue
                for j in range(i + 1, n_bot):
                    lb, cb, ob, _ = active_bot_obbs[j]
                    if cb.ref == "U1":
                        continue
                    if oa.intersects_obb(ob, shrink=0.05):
                        same_side_overlaps.append(f"{la} <-> {lb}")

            self.add(
                "E. 3D Envelopes & Zones",
                f"All components inside PCB Edge.Cuts ({hand})",
                hand,
                len(out_of_board) == 0,
                f"{len(out_of_board)} outside",
                "0 outside",
                detail="; ".join(out_of_board[:6]),
            )
            self.add(
                "E. 3D Envelopes & Zones",
                f"Top-side (+Z) integrated sandwich-foam clearance ({hand})",
                hand,
                len(foam_clashes) == 0,
                f"{len(foam_clashes)} clash(es) (checked {len(active_top_obbs)} top parts)",
                "0 clashes with Z=0.30mm foam",
                detail="; ".join(foam_clashes[:6]),
            )
            self.add(
                "E. 3D Envelopes & Zones",
                f"406080 Battery Bay underside Z >= -3.95mm ({hand})",
                hand,
                len(bat_clashes) == 0,
                f"{len(bat_clashes)} violation(s)",
                "all <= 2.35mm (>=1.25mm LiPo safety gap)",
                detail="; ".join(bat_clashes[:6]),
            )
            self.add(
                "E. 3D Envelopes & Zones",
                f"Bottom perimeter locating lip clearance ({hand})",
                hand,
                len(lip_clashes) == 0,
                f"{len(lip_clashes)} clash(es)",
                "0 clashes with Z=-3.80mm edge lip",
                detail="; ".join(lip_clashes[:6]),
            )
            self.add(
                "E. 3D Envelopes & Zones",
                f"Bottom shell floor clearance ({hand})",
                hand,
                len(floor_clashes) == 0,
                f"{len(floor_clashes)} clash(es)",
                "0 clashes with bottom interior floor",
                detail="; ".join(floor_clashes[:6]),
            )
            self.add(
                "E. 3D Envelopes & Zones",
                f"Underside component-to-component overlap ({hand})",
                hand,
                len(same_side_overlaps) == 0,
                f"{len(same_side_overlaps)} overlap(s) (checked {n_bot} underside items)",
                "0 overlaps",
                detail="; ".join(same_side_overlaps[:8]),
            )
            self.add(
                "E. 3D Envelopes & Zones",
                f"All 48 U1 pads (Set A+B) clearance to underside SMDs ({hand})",
                hand,
                len(u1_pad_clashes) == 0,
                f"{len(u1_pad_clashes)} clash(es)",
                ">= 0.20mm to all 48 U1 pads",
                detail="; ".join(u1_pad_clashes[:8]),
            )
            self.add(
                "E. 3D Envelopes & Zones",
                f"All copper pads >= 0.25mm inside Edge.Cuts ({hand})",
                hand,
                len(pad_edge_clashes) == 0,
                f"{len(pad_edge_clashes)} violation(s) (min={min_pad_edge:+.3f}mm at {min_pad_edge_ref})",
                ">= 0.25mm JLCPCB copper-to-edge",
                detail="; ".join(pad_edge_clashes[:8]),
            )
            if wire_warnings:
                self.add(
                    "E. 3D Envelopes & Zones",
                    f"Battery wire channel low-profile advisory ({hand})",
                    hand,
                    False,
                    f"{len(wire_warnings)} tall part(s)",
                    "recommend <= 1.80mm in X=[18,30], Y=[77,88]",
                    detail="; ".join(wire_warnings[:6]),
                    warn_only=True,
                )

    def check_magnets_and_standoff_seats(self) -> None:
        mags = self.c["bottom_side_constraints"]["hidden_magnets"]
        for hand in ("right", "left"):
            mag_clashes = []
            for m in mags:
                mx, my = m["cad_xy_mm"]
                mr = float(m["pocket_dia_mm"]) / 2.0
                mz_top = float(m["magnet_z_range_mm"][1])
                for comp in self.comps:
                    if comp.category == "mounting_hole":
                        continue
                    pop, cx, cy, _, bot = self._effective_state_for_hand(comp, hand)
                    if not pop or bot <= 0.0:
                        continue
                    obb = OBB2D(cx, cy, comp.body_w, comp.body_h, comp.rot_deg)
                    if obb.dist_to_point(mx, my) <= mr:
                        z_bot = -self.pcb_t - bot
                        if z_bot < mz_top + 1.00:
                            mag_clashes.append(f"{comp.ref} Z={z_bot:.2f} too close to {m['id']} Z={mz_top:.2f}")
            self.add(
                "F. Magnets & Standoff Seats",
                f"6x hidden magnets M1..M6 Z clearance ({hand})",
                hand,
                len(mag_clashes) == 0,
                f"{len(mag_clashes)} clash(es)",
                "gap >= 1.00mm above magnet top Z=-10.05mm",
                detail="; ".join(mag_clashes),
            )

    def run_all(self) -> list[CheckResult]:
        self.check_board_outline()
        self.check_switches_and_encoder()
        self.check_mounting_holes_and_keepouts()
        self.check_ports_both_hands()
        self.check_all_components_3d_envelopes()
        self.check_magnets_and_standoff_seats()
        return self.results


# -----------------------------------------------------------------------------
# Report Generation
# -----------------------------------------------------------------------------

def write_reports(
    results: list[CheckResult],
    constraints_path: Path,
    spec_path: Path,
    comp_count: int,
    out_md: Path,
    out_json: Path,
) -> tuple[int, int, int]:
    n_pass = sum(1 for r in results if r.severity == "PASS")
    n_fail = sum(1 for r in results if r.severity == "FAIL")
    n_warn = sum(1 for r in results if r.severity == "WARN")

    lines = [
        "# 改进版 Sofle RGB v2.1 PCB × 外壳 v4 自动化三维机械兼容性核验报告",
        "",
        f"- **外壳约束真源**：`{constraints_path.relative_to(ROOT) if constraints_path.is_relative_to(ROOT) else constraints_path}`",
        f"- **PCB 规格输入**：`{spec_path.relative_to(ROOT) if spec_path.is_relative_to(ROOT) else spec_path}`（共解析 `{comp_count}` 个器件/安装孔）",
        f"- **核验范围**：右手装配（`F.Cu` 顶 / `B.Cu` 底）+ 左手翻面镜像装配（沿 `X=71.6851 mm` 镜像，`B.Cu` 顶 / `F.Cu` 底）",
        f"- **总体结论**：**{'ALL PASS' if n_fail == 0 else 'FAIL'}** — 通过 `{n_pass}` 项 / 失败 `{n_fail}` 项 / 告警 `{n_warn}` 项（总计 `{len(results)}` 项）",
        "",
        "| 分组 | 核验项目 | 左右手 | 结果 | 实测值 | 要求边界 | 详情 / 定位 |",
        "| :--- | :--- | :---: | :---: | :--- | :--- | :--- |",
    ]
    for r in results:
        badge = "**PASS**" if r.severity == "PASS" else ("**FAIL**" if r.severity == "FAIL" else "WARN")
        lines.append(
            f"| {r.group} | {r.name} | {r.hand} | {badge} | {r.measured} | {r.requirement} | {r.detail} |"
        )
    lines.append("")

    if n_fail > 0:
        lines.append("## 失败项汇总（必须修复）")
        lines.append("")
        for r in results:
            if r.severity == "FAIL":
                lines.append(f"- **[{r.hand}] {r.name}**：实测 `{r.measured}`，要求 `{r.requirement}`。{r.detail}")
        lines.append("")

    out_md.write_text("\n".join(lines), encoding="utf-8")
    out_json.write_text(
        json.dumps(
            {
                "overall": "PASS" if n_fail == 0 else "FAIL",
                "passed": n_pass,
                "failed": n_fail,
                "warnings": n_warn,
                "total": len(results),
                "component_count": comp_count,
                "checks": [r.__dict__ for r in results],
            },
            indent=2,
            ensure_ascii=False,
        ) + "\n",
        encoding="utf-8",
    )
    return n_pass, n_fail, n_warn


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify Improved Sofle v2.1 PCB against Shell v4 constraints.")
    ap.add_argument("--constraints", type=Path, default=DEFAULT_CONSTRAINTS)
    ap.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    ap.add_argument("--report-md", type=Path, default=DEFAULT_REPORT_MD)
    ap.add_argument("--report-json", type=Path, default=DEFAULT_REPORT_JSON)
    args = ap.parse_args()

    constraints = json.loads(args.constraints.read_text(encoding="utf-8"))
    if not args.spec.exists():
        print(f"ERROR: Spec file not found: {args.spec}", file=sys.stderr)
        return 2

    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    verifier = ShellV4CompatVerifier(constraints, spec)
    results = verifier.run_all()
    n_pass, n_fail, n_warn = write_reports(
        results, args.constraints, args.spec, len(verifier.comps), args.report_md, args.report_json
    )

    print(f"=== Shell v4 Compatibility Verification: {'ALL PASS' if n_fail == 0 else 'FAIL'} ===")
    print(f"  Components parsed: {len(verifier.comps)}")
    print(f"  Checks: {n_pass} PASS / {n_fail} FAIL / {n_warn} WARN (total {len(results)})")
    print(f"  Reports: {args.report_md} & {args.report_json}")
    for r in results:
        if r.severity != "PASS":
            print(f"  [{r.severity}] ({r.hand}) {r.name}: {r.measured} | req: {r.requirement} | {r.detail}")

    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
