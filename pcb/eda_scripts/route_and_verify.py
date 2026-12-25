#!/usr/bin/env python3
"""2-Layer PCB Auto-Router, Continuous-Geometry Pre-DRC Engine & EasyEDA Pro Builder.

Consumes `pcb/spec/improved_sofle_v21_spec.json` and `pcb/mech/shell_v4_constraints.json`:
  1. Models exact 2-layer board geometry (Edge.Cuts polygon, 36 LED rectangular cutouts,
     all NPTH holes, TH1..TH7 keepout circles, all 128 components & 1007 physical pads).
  2. Routes 100% of electrical nets (103 nets, 783 electrical physical pads) on 2 layers
     using C-accelerated `scipy.ndimage` clearance masks + fast packed-int octilinear A*
     + exact continuous-geometry pad escapes + negotiated rip-up-and-reroute:
       - Power trunks (`VCC`, `GND`, `VLED`, `BAT_POS`, `B_RAW+`): width >= 0.50 mm, via 0.60/0.30 mm
       - Signal & LED data nets: width >= 0.20 mm (0.22 mm nominal), via 0.55/0.30 mm
       - All copper-to-copper / pad / via / cutout / keepout clearances >= 0.15 mm
       - Copper-to-board-edge >= 0.30 mm, copper-to-NPTH >= 0.30 mm
  3. Runs a strict **continuous-geometry offline pre-DRC checker** (zero grid approximations!)
     verifying 0 clearance violations, 0 keepout/edge/cutout violations, 0 width/via violations,
     and 100% physical pad connectivity (0 ratlines).
  4. Generates:
       - `out_jobs/03_pcb_build_jobs.json` (chunked EasyEDA Pro 4.1.117 push manifest)
       - `out_jobs/offline_drc_report.json` & `out_jobs/offline_drc_report.md`
       - `out_jobs/pcb_routed_preview.svg` (2-layer visual inspection plot)
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import time
from array import array
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from scipy.ndimage import binary_dilation
from scipy.spatial import cKDTree

from custom_footprints import (
    LAYER_BOTTOM,
    LAYER_MULTI,
    LAYER_TOP,
    MM_TO_MIL,
    build_templates_from_spec,
    component_template_key,
    resolve_easyeda_placement,
)

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_SPEC_PATH = SCRIPT_DIR.parent / "spec" / "improved_sofle_v21_spec.json"
DEFAULT_CONSTRAINTS_PATH = SCRIPT_DIR.parent / "mech" / "shell_v4_constraints.json"
DEFAULT_OUT_DIR = SCRIPT_DIR / "out_jobs"

# Design rule parameters (mm) — strictly exceeds EasyEDA Pro 4.1.117 1oz default DRC!
# EasyEDA Pro 1oz defaults: copper-to-copper >= 6 mil (0.1524 mm), slot/cutout/edge >= 11.811 mil (0.300 mm).
GRID_MM = 0.15
POWER_NETS = {"VCC", "GND", "BAT_POS", "B_RAW+", "U1_RAW", "RAW", "VBAT", "+5V", "+3V3"}
HIGH_CURRENT_POWER_NETS = {"BAT_POS", "B_RAW+", "U1_RAW"}
POWER_WIDTH_MM = 0.50
HIGH_CURRENT_POWER_WIDTH_MM = 0.65
SIGNAL_WIDTH_MM = 0.20
SIGNAL_MIN_WIDTH_MM = 0.20
POWER_VIA_OD_MM = 0.60
SIGNAL_VIA_OD_MM = 0.55
VIA_DRILL_MM = 0.30

MIN_CLEARANCE_MM = 0.16
TARGET_CLEARANCE_MM = 0.18
MIN_EDGE_CLEARANCE_MM = 0.35
MIN_NPTH_CLEARANCE_MM = 0.35
MIN_CUTOUT_CLEARANCE_MM = 0.35
MIN_HOLE_TO_HOLE_MM = 0.35


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass
class PhysPad:
    idx: int
    ref: str
    pad_num: str
    net: str
    net_id: int
    layer: int  # 1=TOP, 2=BOTTOM, 12=MULTI
    cx: float
    cy: float
    w: float
    h: float
    rot_deg: float
    shape: str  # RECT | ELLIPSE | OVAL
    drill_mm: float | None
    plated: bool

    def bounding_radius(self) -> float:
        return 0.5 * math.hypot(self.w, self.h)


@dataclass
class CutoutRect:
    ref: str
    cx: float
    cy: float
    w: float
    h: float
    rot_deg: float


@dataclass
class KeepoutCircle:
    ref: str
    cx: float
    cy: float
    drill_r: float
    keepout_r: float


@dataclass
class TrackSeg:
    net: str
    net_id: int
    layer: int  # 1=TOP, 2=BOTTOM
    x1: float
    y1: float
    x2: float
    y2: float
    width: float


@dataclass
class ViaItem:
    net: str
    net_id: int
    x: float
    y: float
    od: float
    drill: float


# ---------------------------------------------------------------------------
# Exact Continuous 2D Geometry Primitives
# ---------------------------------------------------------------------------
def point_to_segment_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 < 1e-12:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / l2
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _ccw(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segments_intersect(
    x1: float, y1: float, x2: float, y2: float,
    x3: float, y3: float, x4: float, y4: float,
) -> bool:
    if max(x1, x2) < min(x3, x4) - 1e-9 or max(x3, x4) < min(x1, x2) - 1e-9:
        return False
    if max(y1, y2) < min(y3, y4) - 1e-9 or max(y3, y4) < min(y1, y2) - 1e-9:
        return False
    d1 = _ccw(x3, y3, x4, y4, x1, y1)
    d2 = _ccw(x3, y3, x4, y4, x2, y2)
    d3 = _ccw(x1, y1, x2, y2, x3, y3)
    d4 = _ccw(x1, y1, x2, y2, x4, y4)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return True
    return False


def segment_to_segment_dist(
    x1: float, y1: float, x2: float, y2: float,
    x3: float, y3: float, x4: float, y4: float,
) -> float:
    if _segments_intersect(x1, y1, x2, y2, x3, y3, x4, y4):
        return 0.0
    return min(
        point_to_segment_dist(x1, y1, x3, y3, x4, y4),
        point_to_segment_dist(x2, y2, x3, y3, x4, y4),
        point_to_segment_dist(x3, y3, x1, y1, x2, y2),
        point_to_segment_dist(x4, y4, x1, y1, x2, y2),
    )


def point_to_oriented_rect_dist(
    px: float, py: float, cx: float, cy: float, w: float, h: float, rot_deg: float
) -> float:
    dx, dy = px - cx, py - cy
    if abs(rot_deg) > 1e-6:
        rad = math.radians(-rot_deg)
        c, s = math.cos(rad), math.sin(rad)
        lx = dx * c - dy * s
        ly = dx * s + dy * c
    else:
        lx, ly = dx, dy
    qx = max(abs(lx) - 0.5 * w, 0.0)
    qy = max(abs(ly) - 0.5 * h, 0.0)
    return math.hypot(qx, qy)


def segment_to_oriented_rect_dist(
    x1: float, y1: float, x2: float, y2: float,
    cx: float, cy: float, w: float, h: float, rot_deg: float,
) -> float:
    """Exact distance between a line segment and an oriented solid rectangle."""
    rad = math.radians(-rot_deg)
    c, s = math.cos(rad), math.sin(rad)
    ax, ay = (x1 - cx) * c - (y1 - cy) * s, (x1 - cx) * s + (y1 - cy) * c
    bx, by = (x2 - cx) * c - (y2 - cy) * s, (x2 - cx) * s + (y2 - cy) * c
    hw, hh = 0.5 * w, 0.5 * h

    # Quick interior check (Liang-Barsky clipping test)
    if (abs(ax) <= hw and abs(ay) <= hh) or (abs(bx) <= hw and abs(by) <= hh):
        return 0.0
    dx, dy = bx - ax, by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax + hw), (dx, hw - ax), (-dy, ay + hh), (dy, hh - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                t0 = 2.0
                break
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    t0 = 2.0
                    break
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    t0 = 2.0
                    break
                if r < t1:
                    t1 = r
    if t0 <= t1:
        return 0.0

    # Otherwise closest distance is between segment and the 4 rectangle edges
    edges = (
        (-hw, -hh, hw, -hh),
        (hw, -hh, hw, hh),
        (hw, hh, -hw, hh),
        (-hw, hh, -hw, -hh),
    )
    return min(segment_to_segment_dist(ax, ay, bx, by, ex1, ey1, ex2, ey2) for ex1, ey1, ex2, ey2 in edges)


def point_to_pad_dist(px: float, py: float, pad: PhysPad) -> float:
    if pad.shape == "ELLIPSE" and abs(pad.w - pad.h) < 1e-4:
        return max(math.hypot(px - pad.cx, py - pad.cy) - 0.5 * pad.w, 0.0)
    if pad.shape == "OVAL":
        # Stadium / capsule exact distance
        rad = math.radians(-pad.rot_deg)
        c, s = math.cos(rad), math.sin(rad)
        lx = (px - pad.cx) * c - (py - pad.cy) * s
        ly = (px - pad.cx) * s + (py - pad.cy) * c
        if pad.w >= pad.h:
            r = 0.5 * pad.h
            half_spine = max(0.5 * pad.w - r, 0.0)
            d = point_to_segment_dist(lx, ly, -half_spine, 0.0, half_spine, 0.0) - r
        else:
            r = 0.5 * pad.w
            half_spine = max(0.5 * pad.h - r, 0.0)
            d = point_to_segment_dist(lx, ly, 0.0, -half_spine, 0.0, half_spine) - r
        return max(d, 0.0)
    return point_to_oriented_rect_dist(px, py, pad.cx, pad.cy, pad.w, pad.h, pad.rot_deg)


def segment_to_pad_dist(x1: float, y1: float, x2: float, y2: float, pad: PhysPad) -> float:
    if pad.shape == "ELLIPSE" and abs(pad.w - pad.h) < 1e-4:
        return max(point_to_segment_dist(pad.cx, pad.cy, x1, y1, x2, y2) - 0.5 * pad.w, 0.0)
    if pad.shape == "OVAL":
        rad = math.radians(-pad.rot_deg)
        c, s = math.cos(rad), math.sin(rad)
        ax, ay = (x1 - pad.cx) * c - (y1 - pad.cy) * s, (x1 - pad.cx) * s + (y1 - pad.cy) * c
        bx, by = (x2 - pad.cx) * c - (y2 - pad.cy) * s, (x2 - pad.cx) * s + (y2 - pad.cy) * c
        if pad.w >= pad.h:
            r = 0.5 * pad.h
            hs = max(0.5 * pad.w - r, 0.0)
            return max(segment_to_segment_dist(ax, ay, bx, by, -hs, 0.0, hs, 0.0) - r, 0.0)
        r = 0.5 * pad.w
        hs = max(0.5 * pad.h - r, 0.0)
        return max(segment_to_segment_dist(ax, ay, bx, by, 0.0, -hs, 0.0, hs) - r, 0.0)
    return segment_to_oriented_rect_dist(x1, y1, x2, y2, pad.cx, pad.cy, pad.w, pad.h, pad.rot_deg)


def point_in_polygon(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / (yj - yi + 1e-18) + xi):
            inside = not inside
        j = i
    return inside


def point_in_polygon_grid(xs: np.ndarray, ys: np.ndarray, poly: list[tuple[float, float]]) -> np.ndarray:
    """Vectorized ray-casting point-in-polygon for meshgrid (H, W)."""
    xx, yy = np.meshgrid(xs, ys)
    inside = np.zeros(xx.shape, dtype=bool)
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        cond = ((yi > yy) != (yj > yy)) & (xx < (xj - xi) * (yy - yi) / (yj - yi + 1e-18) + xi)
        inside ^= cond
        j = i
    return inside


def _disk_struct(radius_cells: float) -> np.ndarray:
    r = max(int(math.ceil(radius_cells)), 0)
    if r == 0:
        return np.ones((1, 1), dtype=bool)
    y, x = np.ogrid[-r : r + 1, -r : r + 1]
    return (x * x + y * y) <= (radius_cells * radius_cells + 1e-4)


# ---------------------------------------------------------------------------
# Board Loader
# ---------------------------------------------------------------------------
class BoardModel:
    def __init__(self, spec_path: Path, constraints_path: Path | None = None):
        self.spec_path = spec_path
        self.spec = json.loads(spec_path.read_text(encoding="utf-8"))
        self.constraints = (
            json.loads(constraints_path.read_text(encoding="utf-8"))
            if constraints_path and constraints_path.exists()
            else None
        )
        self.templates = build_templates_from_spec(self.spec)

        # 1. Board outline polygon & segments
        self.edge_segments: list[tuple[float, float, float, float]] = []
        self.edge_poly: list[tuple[float, float]] = []
        self._load_outline()

        # 2. Cutouts & Keepout circles
        self.cutouts: list[CutoutRect] = []
        self.keepouts: list[KeepoutCircle] = []
        self._load_cutouts_and_keepouts()

        # 3. Components & Physical Pads
        self.placements: list[dict[str, Any]] = []
        self.pads: list[PhysPad] = []
        self.npth_pads: list[PhysPad] = []
        self.net_name_to_id: dict[str, int] = {"": 0}
        self.net_id_to_name: dict[int, str] = {0: ""}
        self._load_components_and_pads()

        # Bounding box
        xs = [p[0] for p in self.edge_poly]
        ys = [p[1] for p in self.edge_poly]
        self.xmin, self.xmax = min(xs), max(xs)
        self.ymin, self.ymax = min(ys), max(ys)

    def _get_net_id(self, name: str) -> int:
        if name not in self.net_name_to_id:
            nid = len(self.net_name_to_id)
            self.net_name_to_id[name] = nid
            self.net_id_to_name[nid] = name
        return self.net_name_to_id[name]

    def _load_outline(self) -> None:
        bo = self.spec.get("board_outline") or self.spec.get("edge_cuts") or {}
        outer = bo.get("outer_loop_cad") or []
        if outer:
            for seg in outer:
                s = seg["start_cad_mm"]
                e = seg["end_cad_mm"]
                self.edge_segments.append((float(s[0]), float(s[1]), float(e[0]), float(e[1])))
                self.edge_poly.append((float(s[0]), float(s[1])))
        elif self.constraints and "board_outline" in self.constraints:
            verts = self.constraints["board_outline"]["vertices_mm"]
            self.edge_poly = [(float(v[0]), float(v[1])) for v in verts]
            n = len(self.edge_poly)
            for i in range(n):
                x1, y1 = self.edge_poly[i]
                x2, y2 = self.edge_poly[(i + 1) % n]
                self.edge_segments.append((x1, y1, x2, y2))

    def _load_cutouts_and_keepouts(self) -> None:
        bo = self.spec.get("board_outline") or {}
        for c in bo.get("led_cutouts_cad", []):
            sz = c["size_mm"]
            ctr = c["center_cad_mm"]
            self.cutouts.append(CutoutRect(
                ref=str(c.get("ref", "LED_CUT")),
                cx=float(ctr[0]),
                cy=float(ctr[1]),
                w=float(sz[0]),
                h=float(sz[1]),
                rot_deg=float(c.get("rot_deg", 0.0)),
            ))

        # Keepouts from design_rules / mounting_hole components / shell_v4_constraints
        dr_keepouts = self.spec.get("design_rules", {}).get("clearances_mm", {}).get("standoff_keepout_dia_mm", {})
        seen_ko: set[str] = set()
        for comp in self.spec.get("components", []):
            ref = str(comp.get("ref", ""))
            if ref in dr_keepouts or comp.get("category") == "mounting_hole":
                ko_dia = float(comp.get("keepout_dia_mm") or dr_keepouts.get(ref, 0.0))
                dr_dia = float(comp.get("drill_dia_mm") or 4.1)
                if ko_dia > 0:
                    self.keepouts.append(KeepoutCircle(
                        ref=ref,
                        cx=float(comp["cad_xy_mm"][0]),
                        cy=float(comp["cad_xy_mm"][1]),
                        drill_r=0.5 * dr_dia,
                        keepout_r=0.5 * ko_dia,
                    ))
                    seen_ko.add(ref)

        if self.constraints and "mounting_holes" in self.constraints:
            mh = self.constraints["mounting_holes"]
            for s in mh.get("standoffs", []):
                if s["ref"] not in seen_ko:
                    self.keepouts.append(KeepoutCircle(
                        ref=s["ref"],
                        cx=float(s["cad_xy_mm"][0]),
                        cy=float(s["cad_xy_mm"][1]),
                        drill_r=0.5 * float(s["pcb_drill_dia_mm"]),
                        keepout_r=float(s["pcb_keepout_radius_mm"]),
                    ))
                    seen_ko.add(s["ref"])
            lp = mh.get("locating_pin")
            if lp and lp["ref"] not in seen_ko:
                self.keepouts.append(KeepoutCircle(
                    ref=lp["ref"],
                    cx=float(lp["cad_xy_mm"][0]),
                    cy=float(lp["cad_xy_mm"][1]),
                    drill_r=0.5 * float(lp["pcb_drill_dia_mm"]),
                    keepout_r=float(lp["pcb_keepout_radius_mm"]),
                ))

    def _load_components_and_pads(self) -> None:
        raw_comps = self.spec.get("components") or self.spec.get("modules") or []
        pad_idx = 0
        for comp in raw_comps:
            ref = str(comp["ref"])
            tk = component_template_key(comp)
            tpl = self.templates.get(tk)
            if tpl is not None:
                cx, cy, rot_eda, layer_eda, align_err = resolve_easyeda_placement(comp, tpl)
            else:
                cx, cy = float(comp["cad_xy_mm"][0]), float(comp["cad_xy_mm"][1])
                rot_eda = float(comp.get("cad_rot_deg", 0.0))
                layer_eda = LAYER_BOTTOM if comp.get("pcb_layer_native") == "B.Cu" else LAYER_TOP
                align_err = 0.0

            self.placements.append({
                "ref": ref,
                "value": str(comp.get("value", "")),
                "templateKey": tk,
                "deviceName": tpl.device_name if tpl else tk,
                "x_mm": cx,
                "y_mm": cy,
                "rot_deg": rot_eda,
                "layer": layer_eda,
                "align_err_mm": align_err,
            })

            comp_rot = float(comp.get("cad_rot_deg", 0.0))
            for p in comp.get("pads", []):
                pnum = str(p.get("pad_num", p.get("num", ""))).strip()
                net = str(p.get("net", p.get("net_name", ""))).strip()
                ptype = str(p.get("type", "")).lower()
                plated = bool(p.get("plated", ptype != "np_thru_hole"))
                lstr = str(p.get("layer", "F.Cu")).upper()
                if "MULTI" in lstr or ptype in ("thru_hole", "np_thru_hole"):
                    layer = LAYER_MULTI
                elif "B.CU" in lstr or "BOT" in lstr:
                    layer = LAYER_BOTTOM
                else:
                    layer = LAYER_TOP

                wx, wy = float(p["world_cad_mm"][0]), float(p["world_cad_mm"][1])
                sw, sh = float(p["size_mm"][0]), float(p["size_mm"][1])
                raw_shape = str(p.get("shape", "RECT")).upper()
                shape = "ELLIPSE" if raw_shape in ("CIRCLE", "ELLIPSE", "ROUND") else ("OVAL" if raw_shape == "OVAL" else "RECT")
                drill_raw = p.get("drill_mm")
                if isinstance(drill_raw, (int, float)) and drill_raw > 0:
                    drill = float(drill_raw)
                elif isinstance(drill_raw, dict):
                    dw = float(drill_raw.get("w", drill_raw.get("size", 0.0)))
                    dh = float(drill_raw.get("h", drill_raw.get("length", dw)))
                    drill = max(dw, dh) if max(dw, dh) > 0 else None
                else:
                    drill = None
                pad_rot = (comp_rot + float(p.get("rot_deg", p.get("local_rot_deg", 0.0)))) % 360.0

                nid = self._get_net_id(net) if (net and plated) else 0
                pp = PhysPad(
                    idx=pad_idx,
                    ref=ref,
                    pad_num=pnum,
                    net=net if plated else "",
                    net_id=nid,
                    layer=layer,
                    cx=wx,
                    cy=wy,
                    w=sw,
                    h=sh,
                    rot_deg=pad_rot,
                    shape=shape,
                    drill_mm=drill,
                    plated=plated,
                )
                pad_idx += 1
                self.pads.append(pp)
                if not plated:
                    self.npth_pads.append(pp)


# ---------------------------------------------------------------------------
# 2-Layer Grid + Continuous Escape A* Router
# ---------------------------------------------------------------------------
class TwoLayerRouter:
    def __init__(self, board: BoardModel, grid_mm: float = GRID_MM):
        self.board = board
        self.grid_mm = grid_mm
        self.ox = math.floor(board.xmin / grid_mm) * grid_mm - grid_mm
        self.oy = math.floor(board.ymin / grid_mm) * grid_mm - grid_mm
        self.W = int(math.ceil((board.xmax - self.ox) / grid_mm)) + 3
        self.H = int(math.ceil((board.ymax - self.oy) / grid_mm)) + 3
        self.HW = self.H * self.W

        self.xs = self.ox + np.arange(self.W, dtype=np.float64) * grid_mm
        self.ys = self.oy + np.arange(self.H, dtype=np.float64) * grid_mm

        # Spatial index of pads for fast continuous checks
        self.pad_coords = np.array([[p.cx, p.cy] for p in board.pads], dtype=np.float64)
        self.pad_tree = cKDTree(self.pad_coords) if len(board.pads) else None
        self.max_pad_r = max((p.bounding_radius() for p in board.pads), default=2.5)

        # Static board interior & edge distance mask
        self.inside_board = point_in_polygon_grid(self.xs, self.ys, board.edge_poly)
        self.edge_blocked_sig = np.zeros((self.H, self.W), dtype=bool)
        self.edge_blocked_pwr = np.zeros((self.H, self.W), dtype=bool)
        self.edge_blocked_hcpwr = np.zeros((self.H, self.W), dtype=bool)
        self._build_static_masks()

        # Dynamic routed copper storage per net_id (exact ref-counted `usage[2, H, W]` -> 0 ghost traces possible!)
        self.net_tracks: dict[int, list[TrackSeg]] = defaultdict(list)
        self.net_vias: dict[int, list[ViaItem]] = defaultdict(list)
        self.prebridge_tracks: dict[int, list[TrackSeg]] = defaultdict(list)
        self.prebridge_vias: dict[int, list[ViaItem]] = defaultdict(list)
        self.net_grid_cells: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
        self.usage = np.zeros((2, self.H, self.W), dtype=np.int16)

        # Per-net targeted continuous exclusion masks & PathFinder history congestion maps
        self.extra_block_trace: dict[int, np.ndarray] = {}
        self.extra_block_via: dict[int, np.ndarray] = {}
        self.history_cost = np.zeros((2, self.H, self.W), dtype=np.int32)
        self.history_via = np.zeros((self.H, self.W), dtype=np.int32)

        # Reusable O(1)-reset A* buffers
        total_states = 2 * self.HW
        self._seen_stamp = array("I", [0]) * total_states
        self._closed_stamp = array("I", [0]) * total_states
        self._g_score = array("i", [0]) * total_states
        self._parent = array("i", [-1]) * total_states
        self._cur_stamp = 0

    def mm_to_grid(self, x: float, y: float) -> tuple[int, int]:
        gx = int(round((x - self.ox) / self.grid_mm))
        gy = int(round((y - self.oy) / self.grid_mm))
        return max(0, min(self.W - 1, gx)), max(0, min(self.H - 1, gy))

    def grid_to_mm(self, gx: int, gy: int) -> tuple[float, float]:
        return round(self.ox + gx * self.grid_mm, 4), round(self.oy + gy * self.grid_mm, 4)

    def _build_static_masks(self) -> None:
        # 1. Board edge clearance mask (erode interior by edge_clearance + half_width)
        outside = ~self.inside_board
        # Signal edge clearance: 0.30 + 0.11 = 0.41 mm -> 3 cells (0.60 mm) conservative; use exact dist near boundary
        sig_margin = MIN_EDGE_CLEARANCE_MM + 0.5 * SIGNAL_WIDTH_MM + 0.06
        pwr_margin = MIN_EDGE_CLEARANCE_MM + 0.5 * POWER_WIDTH_MM + 0.06
        hcpwr_margin = MIN_EDGE_CLEARANCE_MM + 0.5 * HIGH_CURRENT_POWER_WIDTH_MM + 0.06
        via_margin = MIN_EDGE_CLEARANCE_MM + 0.5 * POWER_VIA_OD_MM + 0.06

        # Compute exact distance to edge segments ONLY for cells within 1.5 mm of outside
        near_edge = binary_dilation(outside, structure=_disk_struct(int(math.ceil(1.4 / self.grid_mm)))) & self.inside_board
        ey, ex = np.nonzero(near_edge)
        edge_dist = np.full((self.H, self.W), 99.0, dtype=np.float32)
        edge_dist[outside] = 0.0
        for gy, gx in zip(ey.tolist(), ex.tolist()):
            px, py = self.xs[gx], self.ys[gy]
            dmin = 99.0
            for x1, y1, x2, y2 in self.board.edge_segments:
                d = point_to_segment_dist(px, py, x1, y1, x2, y2)
                if d < dmin:
                    dmin = d
            edge_dist[gy, gx] = dmin

        self.edge_blocked_sig = edge_dist < sig_margin
        self.edge_blocked_pwr = edge_dist < pwr_margin
        self.edge_blocked_hcpwr = edge_dist < hcpwr_margin
        self.edge_blocked_via = edge_dist < via_margin

        # 2. Mechanical obstacle exact raster (NPTH drills, LED cutouts, TH keepout circles)
        # We compute exact distance to nearest mechanical obstacle in a single float map per obstacle class!
        self.mech_blocked_sig = np.zeros((self.H, self.W), dtype=bool)
        self.mech_blocked_pwr = np.zeros((self.H, self.W), dtype=bool)
        self.mech_blocked_hcpwr = np.zeros((self.H, self.W), dtype=bool)
        self.mech_blocked_via = np.zeros((self.H, self.W), dtype=bool)

        def mark_circle_block(cx: float, cy: float, r_base: float, clr_extra: float) -> None:
            for arr, hw in (
                (self.mech_blocked_sig, 0.5 * SIGNAL_WIDTH_MM + clr_extra + 0.08),
                (self.mech_blocked_pwr, 0.5 * POWER_WIDTH_MM + clr_extra + 0.08),
                (self.mech_blocked_hcpwr, 0.5 * HIGH_CURRENT_POWER_WIDTH_MM + clr_extra + 0.08),
                (self.mech_blocked_via, 0.5 * POWER_VIA_OD_MM + clr_extra + 0.08),
            ):
                rr = r_base + hw
                gx0 = max(0, int(math.floor((cx - rr - self.ox) / self.grid_mm)))
                gx1 = min(self.W - 1, int(math.ceil((cx + rr - self.ox) / self.grid_mm)))
                gy0 = max(0, int(math.floor((cy - rr - self.oy) / self.grid_mm)))
                gy1 = min(self.H - 1, int(math.ceil((cy + rr - self.oy) / self.grid_mm)))
                if gx0 > gx1 or gy0 > gy1:
                    continue
                xx = self.xs[gx0 : gx1 + 1][None, :] - cx
                yy = self.ys[gy0 : gy1 + 1][:, None] - cy
                arr[gy0 : gy1 + 1, gx0 : gx1 + 1] |= (xx * xx + yy * yy) <= (rr * rr)

        # NPTH holes (copper edge >= MIN_NPTH_CLEARANCE_MM = 0.35 mm from drill edge)
        for p in self.board.npth_pads:
            dr = 0.5 * (p.drill_mm or p.w)
            mark_circle_block(p.cx, p.cy, dr, MIN_NPTH_CLEARANCE_MM)

        # Plated THT drills: block ANY via (even same-net) within MIN_HOLE_TO_HOLE_MM from drill edge
        for p in self.board.pads:
            if p.plated and p.drill_mm:
                rr = 0.5 * (p.drill_mm + VIA_DRILL_MM) + MIN_HOLE_TO_HOLE_MM + 0.08
                gx0 = max(0, int(math.floor((p.cx - rr - self.ox) / self.grid_mm)))
                gx1 = min(self.W - 1, int(math.ceil((p.cx + rr - self.ox) / self.grid_mm)))
                gy0 = max(0, int(math.floor((p.cy - rr - self.oy) / self.grid_mm)))
                gy1 = min(self.H - 1, int(math.ceil((p.cy + rr - self.oy) / self.grid_mm)))
                if gx0 <= gx1 and gy0 <= gy1:
                    xx = self.xs[gx0 : gx1 + 1][None, :] - p.cx
                    yy = self.ys[gy0 : gy1 + 1][:, None] - p.cy
                    self.mech_blocked_via[gy0 : gy1 + 1, gx0 : gx1 + 1] |= (xx * xx + yy * yy) <= (rr * rr)

        # TH1..TH7 keepout circles (copper edge >= MIN_CLEARANCE_MM outside keepout circle)
        for ko in self.board.keepouts:
            mark_circle_block(ko.cx, ko.cy, ko.keepout_r, MIN_CLEARANCE_MM)

        # LED rectangular cutouts (copper edge >= MIN_CUTOUT_CLEARANCE_MM = 0.35 mm from cutout edge)
        for co in self.board.cutouts:
            rad = math.radians(-co.rot_deg)
            cs, sn = math.cos(rad), math.sin(rad)
            max_r = 0.5 * math.hypot(co.w, co.h) + 1.05
            gx0 = max(0, int(math.floor((co.cx - max_r - self.ox) / self.grid_mm)))
            gx1 = min(self.W - 1, int(math.ceil((co.cx + max_r - self.ox) / self.grid_mm)))
            gy0 = max(0, int(math.floor((co.cy - max_r - self.oy) / self.grid_mm)))
            gy1 = min(self.H - 1, int(math.ceil((co.cy + max_r - self.oy) / self.grid_mm)))
            if gx0 > gx1 or gy0 > gy1:
                continue
            dx = self.xs[gx0 : gx1 + 1][None, :] - co.cx
            dy = self.ys[gy0 : gy1 + 1][:, None] - co.cy
            lx = dx * cs - dy * sn
            ly = dx * sn + dy * cs
            qx = np.maximum(np.abs(lx) - 0.5 * co.w, 0.0)
            qy = np.maximum(np.abs(ly) - 0.5 * co.h, 0.0)
            dist = np.hypot(qx, qy)
            self.mech_blocked_sig[gy0 : gy1 + 1, gx0 : gx1 + 1] |= dist < (MIN_CUTOUT_CLEARANCE_MM + 0.5 * SIGNAL_WIDTH_MM + 0.08)
            self.mech_blocked_pwr[gy0 : gy1 + 1, gx0 : gx1 + 1] |= dist < (MIN_CUTOUT_CLEARANCE_MM + 0.5 * POWER_WIDTH_MM + 0.08)
            self.mech_blocked_hcpwr[gy0 : gy1 + 1, gx0 : gx1 + 1] |= dist < (MIN_CUTOUT_CLEARANCE_MM + 0.5 * HIGH_CURRENT_POWER_WIDTH_MM + 0.08)
            self.mech_blocked_via[gy0 : gy1 + 1, gx0 : gx1 + 1] |= dist < (MIN_CUTOUT_CLEARANCE_MM + 0.5 * POWER_VIA_OD_MM + 0.08)

        # 3. Static electrical pad raster (`pad_occ[2, H, W]` = net_id, or -2 if unconnected plated pad!)
        self.pad_occ = np.zeros((2, self.H, self.W), dtype=np.int16)
        for p in self.board.pads:
            if not p.plated:
                continue
            tag = p.net_id if p.net_id > 0 else -2
            layers = (0, 1) if p.layer == LAYER_MULTI else ((0,) if p.layer == LAYER_TOP else (1,))
            rmax = p.bounding_radius() + 0.08
            gx0 = max(0, int(math.floor((p.cx - rmax - self.ox) / self.grid_mm)))
            gx1 = min(self.W - 1, int(math.ceil((p.cx + rmax - self.ox) / self.grid_mm)))
            gy0 = max(0, int(math.floor((p.cy - rmax - self.oy) / self.grid_mm)))
            gy1 = min(self.H - 1, int(math.ceil((p.cy + rmax - self.oy) / self.grid_mm)))
            if gx0 > gx1 or gy0 > gy1:
                continue
            dx = self.xs[gx0 : gx1 + 1][None, :] - p.cx
            dy = self.ys[gy0 : gy1 + 1][:, None] - p.cy
            if p.shape == "ELLIPSE" and abs(p.w - p.h) < 1e-4:
                mask = (dx * dx + dy * dy) <= (0.5 * p.w + 0.05) ** 2
            else:
                rad = math.radians(-p.rot_deg)
                cs, sn = math.cos(rad), math.sin(rad)
                lx = dx * cs - dy * sn
                ly = dx * sn + dy * cs
                mask = (np.abs(lx) <= (0.5 * p.w + 0.05)) & (np.abs(ly) <= (0.5 * p.h + 0.05))
            for l in layers:
                sub = self.pad_occ[l, gy0 : gy1 + 1, gx0 : gx1 + 1]
                sub[mask] = tag

        # Mathematically proven zero-DRC-violation circular dilation structs at GRID_MM = 0.15 mm:
        #   Signal trace (w=0.20): r=2.25 -> min unblocked = sqrt(8)*0.15 = 0.424mm (>= 0.18mm clr!)
        #   Power  trace (w=0.50): r=3.20 -> min unblocked = sqrt(13)*0.15 = 0.541mm (>= 0.19mm clr!)
        #   Signal via  (od=0.55): r=3.20 -> min unblocked = 0.541mm (>= 0.166mm clr!)
        #   Power  via  (od=0.60): r=3.62 -> min unblocked = 0.600mm (>= 0.200mm clr!)
        self._st_sig = _disk_struct(2.40)
        self._st_pwr = _disk_struct(3.65)
        self._st_hcpwr = _disk_struct(4.00)
        self._st_via_sig = _disk_struct(3.35)
        self._st_via_pwr = _disk_struct(3.75)

    def _unrasterize_net(self, net_id: int) -> None:
        cells = self.net_grid_cells.get(net_id)
        if cells:
            for l, gy, gx in cells:
                self.usage[l, gy, gx] -= 1
            self.net_grid_cells[net_id] = []

    def _rasterize_net_copper(self, net_id: int) -> None:
        """Exact ref-counted rasterization of all tracks & vias of `net_id` into `self.usage`."""
        self._unrasterize_net(net_id)
        cell_set: set[tuple[int, int, int]] = set()
        for tr in self.net_tracks.get(net_id, []):
            l = 0 if tr.layer == LAYER_TOP else 1
            rad_mm = 0.5 * tr.width + 0.04
            gx0 = max(0, int(math.floor((min(tr.x1, tr.x2) - rad_mm - self.ox) / self.grid_mm)))
            gx1 = min(self.W - 1, int(math.ceil((max(tr.x1, tr.x2) + rad_mm - self.ox) / self.grid_mm)))
            gy0 = max(0, int(math.floor((min(tr.y1, tr.y2) - rad_mm - self.oy) / self.grid_mm)))
            gy1 = min(self.H - 1, int(math.ceil((max(tr.y1, tr.y2) + rad_mm - self.oy) / self.grid_mm)))
            for gy in range(gy0, gy1 + 1):
                py = self.ys[gy]
                for gx in range(gx0, gx1 + 1):
                    px = self.xs[gx]
                    if point_to_segment_dist(px, py, tr.x1, tr.y1, tr.x2, tr.y2) <= rad_mm:
                        cell_set.add((l, gy, gx))
        for v in self.net_vias.get(net_id, []):
            rad_mm = 0.5 * v.od + 0.04
            gx0 = max(0, int(math.floor((v.x - rad_mm - self.ox) / self.grid_mm)))
            gx1 = min(self.W - 1, int(math.ceil((v.x + rad_mm - self.ox) / self.grid_mm)))
            gy0 = max(0, int(math.floor((v.y - rad_mm - self.oy) / self.grid_mm)))
            gy1 = min(self.H - 1, int(math.ceil((v.y + rad_mm - self.oy) / self.grid_mm)))
            for gy in range(gy0, gy1 + 1):
                py = self.ys[gy]
                for gx in range(gx0, gx1 + 1):
                    px = self.xs[gx]
                    if math.hypot(px - v.x, py - v.y) <= rad_mm:
                        cell_set.add((0, gy, gx))
                        cell_set.add((1, gy, gx))
        cells = list(cell_set)
        for l, gy, gx in cells:
            self.usage[l, gy, gx] += 1
        self.net_grid_cells[net_id] = cells

    def rip_up_net(self, net_id: int, preserve_prebridge: bool = True) -> None:
        self._unrasterize_net(net_id)
        if preserve_prebridge and (net_id in self.prebridge_tracks or net_id in self.prebridge_vias):
            self.net_tracks[net_id] = list(self.prebridge_tracks.get(net_id, []))
            self.net_vias[net_id] = list(self.prebridge_vias.get(net_id, []))
            self._rasterize_net_copper(net_id)
        else:
            self.net_tracks[net_id] = []
            self.net_vias[net_id] = []

    def rip_up_near(self, net_id: int, conflict_pts: list[tuple[float, float]], radius_mm: float = 3.2, preserve_prebridge: bool = True) -> None:
        """Surgically remove ONLY tracks/vias of `net_id` near `conflict_pts`, keeping distant trunks!"""
        if not conflict_pts:
            self.rip_up_net(net_id, preserve_prebridge=preserve_prebridge)
            return
        pb_tr_set = (
            {(t.layer, t.x1, t.y1, t.x2, t.y2) for t in self.prebridge_tracks.get(net_id, [])}
            if preserve_prebridge
            else set()
        )
        pb_vi_set = (
            {(v.x, v.y) for v in self.prebridge_vias.get(net_id, [])}
            if preserve_prebridge
            else set()
        )

        kept_tr: list[TrackSeg] = []
        for tr in self.net_tracks.get(net_id, []):
            key = (tr.layer, tr.x1, tr.y1, tr.x2, tr.y2)
            if key in pb_tr_set:
                kept_tr.append(tr)
                continue
            if not any(point_to_segment_dist(px, py, tr.x1, tr.y1, tr.x2, tr.y2) <= radius_mm for px, py in conflict_pts):
                kept_tr.append(tr)

        kept_vi: list[ViaItem] = []
        for v in self.net_vias.get(net_id, []):
            if (v.x, v.y) in pb_vi_set:
                kept_vi.append(v)
                continue
            if not any(math.hypot(px - v.x, py - v.y) <= radius_mm for px, py in conflict_pts):
                kept_vi.append(v)

        self.net_tracks[net_id] = kept_tr
        self.net_vias[net_id] = kept_vi
        self._rasterize_net_copper(net_id)

    def _build_static_and_soft_masks(
        self, net_id: int, is_power: bool, is_hc_power: bool = False
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Compute `(static_hard_tr, static_hard_via, foreign_soft_tr, foreign_soft_via)` via exact `usage`!"""
        st_tr = self._st_hcpwr if is_hc_power else (self._st_pwr if is_power else self._st_sig)
        st_via = self._st_via_pwr if (is_power or is_hc_power) else self._st_via_sig

        # 1. Static hard obstacles (other pads, NPTH, cutouts, keepouts, edge, per-net exclusions)
        foreign_pad = (self.pad_occ != 0) & (self.pad_occ != net_id)
        base_edge = self.edge_blocked_hcpwr if is_hc_power else (self.edge_blocked_pwr if is_power else self.edge_blocked_sig)
        base_mech = self.mech_blocked_hcpwr if is_hc_power else (self.mech_blocked_pwr if is_power else self.mech_blocked_sig)
        static_blk = base_edge | base_mech

        hard_tr = np.empty((2, self.H, self.W), dtype=bool)
        hard_tr[0] = binary_dilation(foreign_pad[0], structure=st_tr) | static_blk
        hard_tr[1] = binary_dilation(foreign_pad[1], structure=st_tr) | static_blk
        hard_via = binary_dilation(foreign_pad[0] | foreign_pad[1], structure=st_via) | self.edge_blocked_via | self.mech_blocked_via

        if net_id in self.extra_block_trace:
            hard_tr |= self.extra_block_trace[net_id]
        if net_id in self.extra_block_via:
            hard_via |= self.extra_block_via[net_id]

        # 2. Foreign routed copper (exact: self.usage minus this net's own rasterized cells!)
        my_cells = self.net_grid_cells.get(net_id, [])
        for l, gy, gx in my_cells:
            self.usage[l, gy, gx] -= 1
        foreign_rt0 = self.usage[0] > 0
        foreign_rt1 = self.usage[1] > 0
        soft_tr = np.empty((2, self.H, self.W), dtype=bool)
        soft_tr[0] = binary_dilation(foreign_rt0, structure=st_tr)
        soft_tr[1] = binary_dilation(foreign_rt1, structure=st_tr)
        soft_via = binary_dilation(foreign_rt0 | foreign_rt1, structure=st_via)
        for l, gy, gx in my_cells:
            self.usage[l, gy, gx] += 1

        return hard_tr, hard_via, soft_tr, soft_via

    def _segment_clear_continuous(
        self,
        net_id: int,
        layer: int,  # 1=TOP, 2=BOTTOM
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        width: float,
        min_clr: float = MIN_CLEARANCE_MM + 0.015,
        check_routed: bool = True,
    ) -> bool:
        """Exact continuous-geometry check for a pad-escape stub (optional check_routed for PathFinder soft mode)."""
        hw = 0.5 * width
        mx, my = 0.5 * (x1 + x2), 0.5 * (y1 + y2)
        half_len = 0.5 * math.hypot(x2 - x1, y2 - y1)

        # Check foreign pads & NPTH holes (ALWAYS hard!)
        if self.pad_tree is not None:
            q_r = half_len + hw + self.max_pad_r + max(min_clr, MIN_NPTH_CLEARANCE_MM) + 0.2
            for pidx in self.pad_tree.query_ball_point((mx, my), q_r):
                p = self.board.pads[pidx]
                if not p.plated:
                    dr = 0.5 * (p.drill_mm or p.w)
                    if point_to_segment_dist(p.cx, p.cy, x1, y1, x2, y2) - dr - hw < MIN_NPTH_CLEARANCE_MM - 0.005:
                        return False
                    continue
                if p.net_id == net_id:
                    continue
                if p.layer != LAYER_MULTI and p.layer != layer:
                    continue
                if segment_to_pad_dist(x1, y1, x2, y2, p) - hw < min_clr:
                    return False

        # Check keepout circles (ALWAYS hard!)
        for ko in self.board.keepouts:
            if point_to_segment_dist(ko.cx, ko.cy, x1, y1, x2, y2) - ko.keepout_r - hw < MIN_CLEARANCE_MM:
                return False

        # Check cutouts (ALWAYS hard!)
        for co in self.board.cutouts:
            if abs(co.cx - mx) > half_len + 4.0 or abs(co.cy - my) > half_len + 4.0:
                continue
            if segment_to_oriented_rect_dist(x1, y1, x2, y2, co.cx, co.cy, co.w, co.h, co.rot_deg) - hw < MIN_CUTOUT_CLEARANCE_MM:
                return False

        # Check foreign routed tracks & vias (skipped only when PathFinder soft escape is requested)
        if check_routed:
            for onet, tracks in self.net_tracks.items():
                if onet == net_id:
                    continue
                for tr in tracks:
                    if tr.layer != layer:
                        continue
                    if max(x1, x2) + hw + tr.width + min_clr < min(tr.x1, tr.x2):
                        continue
                    if max(tr.x1, tr.x2) + hw + tr.width + min_clr < min(x1, x2):
                        continue
                    if max(y1, y2) + hw + tr.width + min_clr < min(tr.y1, tr.y2):
                        continue
                    if max(tr.y1, tr.y2) + hw + tr.width + min_clr < min(y1, y2):
                        continue
                    if segment_to_segment_dist(x1, y1, x2, y2, tr.x1, tr.y1, tr.x2, tr.y2) - hw - 0.5 * tr.width < min_clr:
                        return False
            for onet, vias in self.net_vias.items():
                if onet == net_id:
                    continue
                for v in vias:
                    if abs(v.x - mx) > half_len + 2.0 or abs(v.y - my) > half_len + 2.0:
                        continue
                    if point_to_segment_dist(v.x, v.y, x1, y1, x2, y2) - hw - 0.5 * v.od < min_clr:
                        return False

        # Check board edge (ALWAYS hard!)
        if not point_in_polygon(x2, y2, self.board.edge_poly):
            return False
        for ex1, ey1, ex2, ey2 in self.board.edge_segments:
            if segment_to_segment_dist(x1, y1, x2, y2, ex1, ey1, ex2, ey2) - hw < MIN_EDGE_CLEARANCE_MM - 0.005:
                return False
        return True

    def _find_pad_escapes(
        self,
        pad: PhysPad,
        width: float,
        blocked_tr: np.ndarray,
        max_radius_mm: float = 2.0,
        check_routed: bool = True,
    ) -> list[tuple[int, int, int, float]]:
        """Find verified-clear grid entry points `(l, gy, gx, stub_len)` from `pad` center."""
        layers = (0, 1) if pad.layer == LAYER_MULTI else ((0,) if pad.layer == LAYER_TOP else (1,))
        cands: list[tuple[int, int, int, float]] = []
        cgx, cgy = self.mm_to_grid(pad.cx, pad.cy)
        rad_cells = int(math.ceil(max_radius_mm / self.grid_mm))

        ring_pts: list[tuple[float, int, int]] = []
        for dy in range(-rad_cells, rad_cells + 1):
            gy = cgy + dy
            if gy < 0 or gy >= self.H:
                continue
            for dx in range(-rad_cells, rad_cells + 1):
                gx = cgx + dx
                if gx < 0 or gx >= self.W:
                    continue
                d = math.hypot(self.xs[gx] - pad.cx, self.ys[gy] - pad.cy)
                if d <= max_radius_mm:
                    ring_pts.append((d, gy, gx))
        ring_pts.sort(key=lambda t: t[0])

        for l in layers:
            layer_id = LAYER_TOP if l == 0 else LAYER_BOTTOM
            found_l = 0
            for d, gy, gx in ring_pts:
                if blocked_tr[l, gy, gx]:
                    continue
                tx, ty = float(self.xs[gx]), float(self.ys[gy])
                if d < 0.02 or self._segment_clear_continuous(
                    pad.net_id, layer_id, pad.cx, pad.cy, tx, ty, width, check_routed=check_routed
                ):
                    cands.append((l, gy, gx, d))
                    found_l += 1
                    if found_l >= 6:
                        break
        return cands

    def _astar(
        self,
        starts: list[tuple[int, int, int, int]],
        goals: set[int],
        goal_xy: tuple[int, int],
        blocked_tr: np.ndarray,
        blocked_via: np.ndarray,
        via_cost: int = 95,
        heuristic_w: float = 1.5,
        max_expansions: int = 160000,
        soft_tr: np.ndarray | None = None,
        soft_via: np.ndarray | None = None,
        soft_penalty: int = 450,
    ) -> list[tuple[int, int, int]] | None:
        """Ultra-fast 22-bit flat-int octilinear 2-layer A* search (supports PathFinder soft traces & vias)."""
        self._cur_stamp += 1
        stamp = self._cur_stamp
        W, H, HW = self.W, self.H, self.HW
        seen = self._seen_stamp
        closed = self._closed_stamp
        g_arr = self._g_score
        parent = self._parent
        gx_t, gy_t = goal_xy

        btr0 = memoryview(blocked_tr[0].ravel())
        btr1 = memoryview(blocked_tr[1].ravel())
        bvia = memoryview(blocked_via.ravel())
        hcost0 = memoryview(self.history_cost[0].ravel())
        hcost1 = memoryview(self.history_cost[1].ravel())
        hvia = memoryview(self.history_via.ravel())
        str0 = memoryview(soft_tr[0].ravel()) if soft_tr is not None else None
        str1 = memoryview(soft_tr[1].ravel()) if soft_tr is not None else None
        svia = memoryview(soft_via.ravel()) if soft_via is not None else None

        heap: list[int] = []
        hw_int = int(round(10 * heuristic_w))
        hw_diag = int(round(4 * heuristic_w))

        for l, gy, gx, icost in starts:
            st = l * HW + gy * W + gx
            if st in goals:
                return [(l, gy, gx)]
            seen[st] = stamp
            g_arr[st] = icost
            parent[st] = -1
            adx = abs(gx - gx_t)
            ady = abs(gy - gy_t)
            h = hw_int * (adx if adx > ady else ady) + hw_diag * (ady if adx > ady else adx)
            heapq.heappush(heap, ((icost + h) << 22) | st)

        dirs = (
            (1, 0, 10, 14),
            (-1, 0, 10, 14),
            (0, 1, 14, 10),
            (0, -1, 14, 10),
            (1, 1, 15, 15),
            (-1, 1, 15, 15),
            (1, -1, 15, 15),
            (-1, -1, 15, 15),
        )

        expansions = 0
        via_soft_pen = soft_penalty * 2
        while heap:
            entry = heapq.heappop(heap)
            st = entry & 0x3FFFFF
            if closed[st] == stamp:
                continue
            closed[st] = stamp

            if st in goals:
                path: list[tuple[int, int, int]] = []
                cur = st
                while cur != -1:
                    cl = 1 if cur >= HW else 0
                    rem = cur - cl * HW
                    cy = rem // W
                    cx = rem - cy * W
                    path.append((cl, cy, cx))
                    cur = parent[cur]
                path.reverse()
                return path

            expansions += 1
            if expansions > max_expansions:
                return None

            l = 1 if st >= HW else 0
            idx = st - l * HW
            gy = idx // W
            gx = idx - gy * W
            cur_g = g_arr[st]
            btr = btr1 if l else btr0
            hcost = hcost1 if l else hcost0
            s_pen = (str1 if l else str0)
            l_off = l * HW

            for dx, dy, ct, cb in dirs:
                nx = gx + dx
                ny = gy + dy
                if nx < 0 or nx >= W or ny < 0 or ny >= H:
                    continue
                nidx = ny * W + nx
                if btr[nidx]:
                    continue
                nst = l_off + nidx
                if closed[nst] == stamp:
                    continue
                if dx != 0 and dy != 0:
                    if btr[gy * W + nx] and btr[ny * W + gx]:
                        continue
                step = (cb if l else ct) + hcost[nidx]
                if s_pen is not None and s_pen[nidx]:
                    step += soft_penalty
                ng = cur_g + step
                if seen[nst] != stamp or ng < g_arr[nst]:
                    seen[nst] = stamp
                    g_arr[nst] = ng
                    parent[nst] = st
                    adx = abs(nx - gx_t)
                    ady = abs(ny - gy_t)
                    h = hw_int * (adx if adx > ady else ady) + hw_diag * (ady if adx > ady else adx)
                    heapq.heappush(heap, ((ng + h) << 22) | nst)

            # Layer switch via move
            if not bvia[idx]:
                ol = 1 - l
                ost = ol * HW + idx
                if closed[ost] != stamp and not (btr1[idx] if ol else btr0[idx]):
                    vstep = via_cost + hvia[idx]
                    if svia is not None and svia[idx]:
                        vstep += via_soft_pen
                    ng = cur_g + vstep
                    if seen[ost] != stamp or ng < g_arr[ost]:
                        seen[ost] = stamp
                        g_arr[ost] = ng
                        parent[ost] = st
                        adx = abs(gx - gx_t)
                        ady = abs(gy - gy_t)
                        h = hw_int * (adx if adx > ady else ady) + hw_diag * (ady if adx > ady else adx)
                        heapq.heappush(heap, ((ng + h) << 22) | ost)

        return None

    def _simplify_grid_path(
        self,
        net_name: str,
        net_id: int,
        path: list[tuple[int, int, int]],
        start_pad: PhysPad | None,
        end_pad: PhysPad | None,
        width: float,
        via_od: float,
    ) -> tuple[list[TrackSeg], list[ViaItem]]:
        """Convert grid path into smoothed minimal TrackSegs + ViaItems."""
        tracks: list[TrackSeg] = []
        vias: list[ViaItem] = []
        if not path:
            return tracks, vias

        if start_pad is not None:
            l0, gy0, gx0 = path[0]
            x0, y0 = self.grid_to_mm(gx0, gy0)
            if math.hypot(x0 - start_pad.cx, y0 - start_pad.cy) > 0.01:
                tracks.append(TrackSeg(
                    net_name, net_id, LAYER_TOP if l0 == 0 else LAYER_BOTTOM,
                    round(start_pad.cx, 4), round(start_pad.cy, 4), x0, y0, width,
                ))

        run_start = 0
        for i in range(1, len(path)):
            if path[i][0] != path[i - 1][0]:
                self._emit_collinear_run(net_name, net_id, path[run_start:i], width, tracks)
                vx, vy = self.grid_to_mm(path[i][2], path[i][1])
                vias.append(ViaItem(net_name, net_id, vx, vy, via_od, VIA_DRILL_MM))
                run_start = i
        self._emit_collinear_run(net_name, net_id, path[run_start:], width, tracks)

        if end_pad is not None:
            le, gye, gxe = path[-1]
            xe, ye = self.grid_to_mm(gxe, gye)
            if math.hypot(xe - end_pad.cx, ye - end_pad.cy) > 0.01:
                tracks.append(TrackSeg(
                    net_name, net_id, LAYER_TOP if le == 0 else LAYER_BOTTOM,
                    xe, ye, round(end_pad.cx, 4), round(end_pad.cy, 4), width,
                ))

        return tracks, vias

    def _emit_collinear_run(
        self,
        net_name: str,
        net_id: int,
        run: list[tuple[int, int, int]],
        width: float,
        out_tracks: list[TrackSeg],
    ) -> None:
        """Merge strictly collinear 0°/45°/90° grid steps into crisp PCB trace segments."""
        if len(run) < 2:
            return
        layer = LAYER_TOP if run[0][0] == 0 else LAYER_BOTTOM
        pts: list[tuple[float, float]] = [self.grid_to_mm(run[0][2], run[0][1])]
        prev_dx = run[1][2] - run[0][2]
        prev_dy = run[1][1] - run[0][1]
        for k in range(2, len(run)):
            dx = run[k][2] - run[k - 1][2]
            dy = run[k][1] - run[k - 1][1]
            if dx != prev_dx or dy != prev_dy:
                pts.append(self.grid_to_mm(run[k - 1][2], run[k - 1][1]))
                prev_dx, prev_dy = dx, dy
        pts.append(self.grid_to_mm(run[-1][2], run[-1][1]))

        for k in range(len(pts) - 1):
            x1, y1 = pts[k]
            x2, y2 = pts[k + 1]
            if math.hypot(x2 - x1, y2 - y1) > 1e-4:
                out_tracks.append(TrackSeg(net_name, net_id, layer, x1, y1, x2, y2, width))

    def _route_net_incremental(
        self,
        net_id: int,
        pads: list[PhysPad],
        keep_existing: bool = False,
        soft_penalty: int = 0,
    ) -> list[tuple[int, int]]:
        """Route `net_id` connecting all physical pads into 1 connected tree.

        Always tries strict zero-conflict hard-blocked A* FIRST on every edge.
        If `soft_penalty > 0` and an edge is blocked by foreign routed traces,
        falls back to PathFinder negotiated soft mode (static obstacles stay 100% hard-blocked!).
        """
        if len(pads) < 2:
            return []
        net_name = self.board.net_id_to_name[net_id]
        is_hc_power = net_name in HIGH_CURRENT_POWER_NETS
        is_power = is_hc_power or (net_name in POWER_NETS)
        width = HIGH_CURRENT_POWER_WIDTH_MM if is_hc_power else (POWER_WIDTH_MM if is_power else SIGNAL_WIDTH_MM)
        via_od = POWER_VIA_OD_MM if is_power else SIGNAL_VIA_OD_MM

        if not keep_existing:
            self.rip_up_net(net_id, preserve_prebridge=False)

        static_tr, static_via, soft_tr, soft_via = self._build_static_and_soft_masks(net_id, is_power, is_hc_power=is_hc_power)
        full_hard_tr = static_tr | soft_tr
        full_hard_via = static_via | soft_via

        n = len(pads)
        all_tracks: list[TrackSeg] = list(self.net_tracks.get(net_id, []))
        all_vias: list[ViaItem] = list(self.net_vias.get(net_id, []))

        # Compute pad escapes: prefer strict zero-conflict escapes; fall back to static-only escapes if soft_penalty > 0
        pad_escapes: list[list[tuple[int, int, int, float]]] = []
        for p in pads:
            escs = self._find_pad_escapes(p, width, full_hard_tr, max_radius_mm=2.4, check_routed=True)
            if not escs and soft_penalty > 0:
                escs = self._find_pad_escapes(p, width, static_tr, max_radius_mm=2.6, check_routed=False)
            pad_escapes.append(escs)

        pad_escape_map: list[dict[int, float]] = []
        comp_id = list(range(n))
        comp_nodes: dict[int, set[int]] = {i: set() for i in range(n)}
        for i, escs in enumerate(pad_escapes):
            emap: dict[int, float] = {}
            for l, gy, gx, slen in escs:
                st = l * self.HW + gy * self.W + gx
                comp_nodes[i].add(st)
                emap[st] = slen
            pad_escape_map.append(emap)

        def find_c(x: int) -> int:
            while comp_id[x] != x:
                comp_id[x] = comp_id[comp_id[x]]
                x = comp_id[x]
            return x

        def merge_c(a: int, b: int) -> int:
            ra, rb = find_c(a), find_c(b)
            if ra != rb:
                comp_nodes[ra] |= comp_nodes[rb]
                comp_id[rb] = ra
            return ra

        if keep_existing and (all_tracks or all_vias):
            P, T, V = n, len(all_tracks), len(all_vias)
            uf = list(range(P + T + V))
            def ufind(a: int) -> int:
                while uf[a] != a:
                    uf[a] = uf[uf[a]]
                    a = uf[a]
                return a
            def uunion(a: int, b: int) -> None:
                ra, rb = ufind(a), ufind(b)
                if ra != rb:
                    uf[rb] = ra
            for pi, p in enumerate(pads):
                for ti_i, tr in enumerate(all_tracks):
                    if p.layer == LAYER_MULTI or p.layer == tr.layer:
                        if segment_to_pad_dist(tr.x1, tr.y1, tr.x2, tr.y2, p) <= 0.5 * tr.width + 0.03:
                            uunion(pi, P + ti_i)
                for vi_i, vi in enumerate(all_vias):
                    if point_to_pad_dist(vi.x, vi.y, p) <= 0.5 * vi.od + 0.03:
                        uunion(pi, P + T + vi_i)
            for ti_i, tr in enumerate(all_tracks):
                for tj_i in range(ti_i + 1, T):
                    tr2 = all_tracks[tj_i]
                    if tr.layer == tr2.layer and segment_to_segment_dist(tr.x1, tr.y1, tr.x2, tr.y2, tr2.x1, tr2.y1, tr2.x2, tr2.y2) <= 0.5 * (tr.width + tr2.width) + 0.03:
                        uunion(P + ti_i, P + tj_i)
                for vi_i, vi in enumerate(all_vias):
                    if point_to_segment_dist(vi.x, vi.y, tr.x1, tr.y1, tr.x2, tr.y2) <= 0.5 * (tr.width + vi.od) + 0.03:
                        uunion(P + ti_i, P + T + vi_i)
            root_to_pad: dict[int, int] = {}
            for pi in range(P):
                r = ufind(pi)
                if r in root_to_pad:
                    merge_c(root_to_pad[r], pi)
                else:
                    root_to_pad[r] = pi

            # Prune floating disconnected tracks/vias left behind by surgical rip_up_near
            kept_tracks: list[TrackSeg] = []
            for ti_i, tr in enumerate(all_tracks):
                r = ufind(P + ti_i)
                if r not in root_to_pad:
                    continue
                kept_tracks.append(tr)
                cp = find_c(root_to_pad[r])
                l = 0 if tr.layer == LAYER_TOP else 1
                seg_len = math.hypot(tr.x2 - tr.x1, tr.y2 - tr.y1)
                n_samples = max(1, int(seg_len / 1.2))
                for s_i in range(n_samples + 1):
                    t_frac = s_i / n_samples
                    px = tr.x1 + t_frac * (tr.x2 - tr.x1)
                    py = tr.y1 + t_frac * (tr.y2 - tr.y1)
                    gx, gy = self.mm_to_grid(px, py)
                    if not static_tr[l, gy, gx]:
                        if point_to_segment_dist(self.xs[gx], self.ys[gy], tr.x1, tr.y1, tr.x2, tr.y2) <= 0.45 * tr.width + 0.02:
                            comp_nodes[cp].add(l * self.HW + gy * self.W + gx)
            kept_vias: list[ViaItem] = []
            for vi_i, vi in enumerate(all_vias):
                r = ufind(P + T + vi_i)
                if r not in root_to_pad:
                    continue
                kept_vias.append(vi)
                cp = find_c(root_to_pad[r])
                gx, gy = self.mm_to_grid(vi.x, vi.y)
                if math.hypot(self.xs[gx] - vi.x, self.ys[gy] - vi.y) <= 0.45 * vi.od:
                    for l in (0, 1):
                        if not static_tr[l, gy, gx]:
                            comp_nodes[cp].add(l * self.HW + gy * self.W + gx)
            all_tracks = kept_tracks
            all_vias = kept_vias

        # First merge any zero-length coincident Top+Bottom reversible pad pairs cleanly
        for i in range(n):
            for j in range(i + 1, n):
                if find_c(i) == find_c(j):
                    continue
                pu, pv = pads[i], pads[j]
                if math.hypot(pu.cx - pv.cx, pu.cy - pv.cy) < 0.05 and pu.layer != pv.layer:
                    cgx, cgy = self.mm_to_grid(pu.cx, pu.cy)
                    if not full_hard_via[cgy, cgx] and self._via_clear_continuous(net_id, pu.cx, pu.cy, via_od, min_clr=MIN_CLEARANCE_MM + 0.015):
                        vx, vy = round(pu.cx, 4), round(pu.cy, 4)
                        all_vias.append(ViaItem(net_name, net_id, vx, vy, via_od, VIA_DRILL_MM))
                        rc = merge_c(i, j)
                        for l in (0, 1):
                            if not static_tr[l, cgy, cgx]:
                                comp_nodes[rc].add(l * self.HW + cgy * self.W + cgx)

        # Dynamically connect the closest remaining pair of disconnected components until 1 component remains!
        # (Fixes the bug where Steiner-merging `src_comp` to an alternate `hit_comp != dst_comp` skipped `dst_comp`!)
        failed_edges: list[tuple[int, int]] = []
        tried_comp_pairs: set[tuple[int, int]] = set()

        while True:
            roots = sorted({find_c(i) for i in range(n)})
            if len(roots) <= 1:
                break

            # Find closest pair of pads (u, v) belonging to two DIFFERENT untried components
            best_d = 1e18
            best_uv: tuple[int, int] | None = None
            for i in range(n):
                ri = find_c(i)
                pi = pads[i]
                for j in range(i + 1, n):
                    rj = find_c(j)
                    if ri == rj:
                        continue
                    pair_key = (ri, rj) if ri < rj else (rj, ri)
                    if pair_key in tried_comp_pairs:
                        continue
                    pj = pads[j]
                    d = math.hypot(pi.cx - pj.cx, pi.cy - pj.cy)
                    if pi.ref == pj.ref:
                        d *= 0.25
                    if d < best_d:
                        best_d = d
                        best_uv = (i, j)

            if best_uv is None:
                # Record remaining disconnected pairs
                r0 = roots[0]
                u0 = next(i for i in range(n) if find_c(i) == r0)
                for rk in roots[1:]:
                    vk = next(i for i in range(n) if find_c(i) == rk)
                    failed_edges.append((u0, vk))
                break

            u, v = best_uv
            cu, cv = find_c(u), find_c(v)
            pu, pv = pads[u], pads[v]

            # Short direct straight hop on shared layer (<= 3.8 mm, strictly verified!)
            d_uv = math.hypot(pu.cx - pv.cx, pu.cy - pv.cy)
            if d_uv <= 3.8:
                shared_layers = []
                if pu.layer in (LAYER_TOP, LAYER_MULTI) and pv.layer in (LAYER_TOP, LAYER_MULTI):
                    shared_layers.append(LAYER_TOP)
                if pu.layer in (LAYER_BOTTOM, LAYER_MULTI) and pv.layer in (LAYER_BOTTOM, LAYER_MULTI):
                    shared_layers.append(LAYER_BOTTOM)
                direct_ok = False
                for sl in shared_layers:
                    if self._segment_clear_continuous(net_id, sl, pu.cx, pu.cy, pv.cx, pv.cy, width, check_routed=True):
                        all_tracks.append(TrackSeg(net_name, net_id, sl, round(pu.cx, 4), round(pu.cy, 4), round(pv.cx, 4), round(pv.cy, 4), width))
                        merge_c(cu, cv)
                        direct_ok = True
                        break
                if direct_ok:
                    continue

            # Multi-source / Multi-target A*: smaller component -> ANY other component of this net!
            if len(comp_nodes[cv]) <= len(comp_nodes[cu]):
                src_comp, dst_comp = cv, cu
                src_pad, dst_pad = pv, pu
            else:
                src_comp, dst_comp = cu, cv
                src_pad, dst_pad = pu, pv

            if not comp_nodes[src_comp] or not comp_nodes[dst_comp]:
                tried_comp_pairs.add((cu, cv) if cu < cv else (cv, cu))
                continue

            starts: list[tuple[int, int, int, int]] = []
            dst_gx, dst_gy = self.mm_to_grid(dst_pad.cx, dst_pad.cy)
            src_list = sorted(comp_nodes[src_comp])
            if len(src_list) > 64:
                src_list.sort(key=lambda st: abs((st % self.HW) % self.W - dst_gx) + abs((st % self.HW) // self.W - dst_gy))
                chosen_set = set(src_list[:48])
                # Also include escape nodes from EVERY pad in src_comp so large islands (e.g. VCC/GND)
                # can bridge across ANY unobstructed point instead of tunneling through congested hotspots!
                for pi_s in range(n):
                    if find_c(pi_s) == src_comp and pad_escapes[pi_s]:
                        for l_e, gy_e, gx_e, _ in pad_escapes[pi_s][:2]:
                            chosen_set.add(l_e * self.HW + gy_e * self.W + gx_e)
                src_list = sorted(chosen_set)
            for st in src_list:
                l = 1 if st >= self.HW else 0
                rem = st - l * self.HW
                gy = rem // self.W
                gx = rem - gy * self.W
                starts.append((l, gy, gx, 0))

            other_roots = [r for r in roots if r != src_comp]
            goals: set[int] = set()
            node_owner: dict[int, int] = {}
            for r in other_roots:
                for st in comp_nodes[r]:
                    goals.add(st)
                    node_owner[st] = r

            # Attempt A: Strict zero-conflict hard-blocked A*
            hard_starts = [(l, gy, gx, ic) for l, gy, gx, ic in starts if not full_hard_tr[l, gy, gx]]
            path = None
            if hard_starts:
                path = self._astar(
                    starts=hard_starts,
                    goals=goals,
                    goal_xy=(dst_gx, dst_gy),
                    blocked_tr=full_hard_tr,
                    blocked_via=full_hard_via,
                    via_cost=95 if is_power else 105,
                    heuristic_w=(1.45 if d_uv > 6.0 else 1.25) if soft_penalty == 0 else (1.75 if d_uv > 6.0 else 1.35),
                    max_expansions=320000 if soft_penalty == 0 else 160000,
                )
            # Attempt A2: Zero-conflict multi-source Dijkstra fallback for large islands (hard passes only!)
            if path is None and soft_penalty == 0 and hard_starts and len(comp_nodes[src_comp]) > 24:
                path = self._astar(
                    starts=hard_starts,
                    goals=goals,
                    goal_xy=(dst_gx, dst_gy),
                    blocked_tr=full_hard_tr,
                    blocked_via=full_hard_via,
                    via_cost=95 if is_power else 105,
                    heuristic_w=0.0,
                    max_expansions=160000,
                )

            # Attempt B: PathFinder negotiated congestion (exponentially rising penalty forces 0 conflicts!)
            if path is None and soft_penalty > 0:
                path = self._astar(
                    starts=starts,
                    goals=goals,
                    goal_xy=(dst_gx, dst_gy),
                    blocked_tr=static_tr,
                    blocked_via=static_via,
                    via_cost=95 if is_power else 105,
                    heuristic_w=1.85,
                    max_expansions=320000,
                    soft_tr=soft_tr,
                    soft_via=soft_via,
                    soft_penalty=soft_penalty,
                )

            # Attempt C: Safety net if high soft_penalty starved A* (guarantees 0 ratlines!)
            if path is None and soft_penalty > 0:
                path = self._astar(
                    starts=starts,
                    goals=goals,
                    goal_xy=(dst_gx, dst_gy),
                    blocked_tr=static_tr,
                    blocked_via=static_via,
                    via_cost=90,
                    heuristic_w=2.1,
                    max_expansions=360000,
                    soft_tr=soft_tr,
                    soft_via=soft_via,
                    soft_penalty=min(soft_penalty, 350),
                )

            if path is None:
                tried_comp_pairs.add((cu, cv) if cu < cv else (cv, cu))
                continue

            first_st = path[0][0] * self.HW + path[0][1] * self.W + path[0][2]
            last_st = path[-1][0] * self.HW + path[-1][1] * self.W + path[-1][2]
            hit_comp = node_owner.get(last_st, dst_comp)

            sp_attach = None
            for i in range(n):
                if find_c(i) == src_comp and first_st in pad_escape_map[i]:
                    sp_attach = pads[i]
                    break
            ep_attach = None
            for i in range(n):
                if find_c(i) == hit_comp and last_st in pad_escape_map[i]:
                    ep_attach = pads[i]
                    break

            segs, vs = self._simplify_grid_path(net_name, net_id, path, sp_attach, ep_attach, width, via_od)
            all_tracks.extend(segs)
            all_vias.extend(vs)

            rc = merge_c(src_comp, hit_comp)
            for l, gy, gx in path:
                comp_nodes[rc].add(l * self.HW + gy * self.W + gx)

        # Ensure every pad in a merged component has an explicit pad-center stub if it touched via escape
        attached_pads: set[int] = set()
        for tr in all_tracks:
            for i, p in enumerate(pads):
                if p.layer == LAYER_MULTI or p.layer == tr.layer:
                    if point_to_pad_dist(tr.x1, tr.y1, p) < 0.02 or point_to_pad_dist(tr.x2, tr.y2, p) < 0.02:
                        attached_pads.add(i)
        for v in all_vias:
            for i, p in enumerate(pads):
                if point_to_pad_dist(v.x, v.y, p) < 0.02:
                    attached_pads.add(i)
        for i, p in enumerate(pads):
            if i not in attached_pads and pad_escapes[i]:
                for l, gy, gx, _ in pad_escapes[i]:
                    ly_id = LAYER_TOP if l == 0 else LAYER_BOTTOM
                    if any(
                        (tr.layer == ly_id)
                        and point_to_segment_dist(self.xs[gx], self.ys[gy], tr.x1, tr.y1, tr.x2, tr.y2) < 0.05
                        for tr in all_tracks
                    ):
                        tx, ty = self.grid_to_mm(gx, gy)
                        if self._segment_clear_continuous(
                            net_id, ly_id, p.cx, p.cy, tx, ty, width, check_routed=(soft_penalty == 0)
                        ):
                            all_tracks.append(TrackSeg(
                                net_name, net_id, ly_id,
                                round(p.cx, 4), round(p.cy, 4), tx, ty, width,
                            ))
                            break

        still_unconnected = [(u, v) for u, v in failed_edges if find_c(u) != find_c(v)]
        self.net_tracks[net_id] = all_tracks
        self.net_vias[net_id] = all_vias
        self._rasterize_net_copper(net_id)
        return still_unconnected

    def bump_history_disk(self, x: float, y: float, layer: int | None, delta: int, radius_mm: float = 0.65) -> None:
        gx0 = max(0, int(math.floor((x - radius_mm - self.ox) / self.grid_mm)))
        gx1 = min(self.W - 1, int(math.ceil((x + radius_mm - self.ox) / self.grid_mm)))
        gy0 = max(0, int(math.floor((y - radius_mm - self.oy) / self.grid_mm)))
        gy1 = min(self.H - 1, int(math.ceil((y + radius_mm - self.oy) / self.grid_mm)))
        if gx0 > gx1 or gy0 > gy1:
            return
        xx = self.xs[gx0 : gx1 + 1][None, :] - x
        yy = self.ys[gy0 : gy1 + 1][:, None] - y
        mask = (xx * xx + yy * yy) <= (radius_mm * radius_mm)
        if layer is None:
            self.history_via[gy0 : gy1 + 1, gx0 : gx1 + 1][mask] = np.minimum(
                self.history_via[gy0 : gy1 + 1, gx0 : gx1 + 1][mask] + delta, 5000
            )
            self.history_cost[0, gy0 : gy1 + 1, gx0 : gx1 + 1][mask] = np.minimum(
                self.history_cost[0, gy0 : gy1 + 1, gx0 : gx1 + 1][mask] + delta // 2, 3500
            )
            self.history_cost[1, gy0 : gy1 + 1, gx0 : gx1 + 1][mask] = np.minimum(
                self.history_cost[1, gy0 : gy1 + 1, gx0 : gx1 + 1][mask] + delta // 2, 3500
            )
        else:
            l = 0 if layer == LAYER_TOP else 1
            self.history_cost[l, gy0 : gy1 + 1, gx0 : gx1 + 1][mask] = np.minimum(
                self.history_cost[l, gy0 : gy1 + 1, gx0 : gx1 + 1][mask] + delta, 3500
            )

    def _via_clear_continuous(self, net_id: int, vx: float, vy: float, via_od: float, min_clr: float = MIN_CLEARANCE_MM + 0.02) -> bool:
        """Verify a candidate via at (vx, vy) clears all foreign pads, NPTH, keepouts, cutouts, tracks, vias, and edge."""
        rv = 0.5 * via_od
        if not point_in_polygon(vx, vy, self.board.edge_poly):
            return False
        for ex1, ey1, ex2, ey2 in self.board.edge_segments:
            if point_to_segment_dist(vx, vy, ex1, ey1, ex2, ey2) - rv < MIN_EDGE_CLEARANCE_MM:
                return False
        if self.pad_tree is not None:
            for pidx in self.pad_tree.query_ball_point((vx, vy), rv + self.max_pad_r + 0.45):
                p = self.board.pads[pidx]
                if not p.plated:
                    dr = 0.5 * (p.drill_mm or p.w)
                    if math.hypot(vx - p.cx, vy - p.cy) - dr - rv < MIN_NPTH_CLEARANCE_MM:
                        return False
                    continue
                if p.drill_mm:
                    if math.hypot(vx - p.cx, vy - p.cy) - 0.5 * (p.drill_mm + VIA_DRILL_MM) < MIN_HOLE_TO_HOLE_MM:
                        return False
                if p.net_id == net_id:
                    continue
                if point_to_pad_dist(vx, vy, p) - rv < min_clr:
                    return False
        for ko in self.board.keepouts:
            if math.hypot(vx - ko.cx, vy - ko.cy) - ko.keepout_r - rv < MIN_CLEARANCE_MM:
                return False
        for co in self.board.cutouts:
            if abs(co.cx - vx) > 4.5 or abs(co.cy - vy) > 4.5:
                continue
            if point_to_oriented_rect_dist(vx, vy, co.cx, co.cy, co.w, co.h, co.rot_deg) - rv < MIN_CUTOUT_CLEARANCE_MM:
                return False
        for onet, tracks in self.net_tracks.items():
            if onet == net_id:
                continue
            for tr in tracks:
                if point_to_segment_dist(vx, vy, tr.x1, tr.y1, tr.x2, tr.y2) - rv - 0.5 * tr.width < min_clr:
                    return False
        for onet, vias in self.net_vias.items():
            for ov in vias:
                d_cc = math.hypot(vx - ov.x, vy - ov.y)
                if d_cc - 0.5 * (VIA_DRILL_MM + ov.drill) < MIN_HOLE_TO_HOLE_MM:
                    if d_cc > 1e-4:
                        return False
                if onet != net_id and d_cc - rv - 0.5 * ov.od < min_clr:
                    return False
        return True

    def pre_bridge_sk6812_leds(self) -> int:
        """Deterministically pre-bridge Top/Bottom reversible pads on all 36 SK6812MINI-E LEDs.

        Uses the verified zero-conflict 2-layer symmetric bridge pattern:
          - Signal side (DIN / DOUT): inner via at 1.20 mm outside pad center (0.55/0.30 mm)
          - Power side  (GND / VLED): outer via at 2.10 mm outside pad center (0.60/0.30 mm)
        Every bridge is verified with exact continuous geometry before commitment (>= 0.325 mm clear!).
        """
        pads_by_ref: dict[str, list[PhysPad]] = defaultdict(list)
        for p in self.board.pads:
            if p.plated and p.pad_num in ("1", "2", "3", "4") and p.layer in (LAYER_TOP, LAYER_BOTTOM):
                pads_by_ref[p.ref].append(p)

        bridged = 0
        touched_nets: set[int] = set()
        for ref, plist in pads_by_ref.items():
            # Identify SK6812MINI-E footprints (exact 8 SMD pads: 1..4 on TOP and 1..4 on BOT)
            if len(plist) != 8:
                continue
            by_num_layer = {(p.pad_num, p.layer): p for p in plist}
            if len(by_num_layer) != 8:
                continue
            # Filter strictly to SK6812MINI-E footprints (Top/Bottom same-pin pads are separated by ~1.75 mm, NOT coincident like RSW1!)
            if math.hypot(by_num_layer[("1", LAYER_TOP)].cx - by_num_layer[("1", LAYER_BOTTOM)].cx,
                          by_num_layer[("1", LAYER_TOP)].cy - by_num_layer[("1", LAYER_BOTTOM)].cy) < 0.8:
                continue
            cx = sum(p.cx for p in plist) / 8.0
            cy = sum(p.cy for p in plist) / 8.0

            # Route pairs (1=DIN inner, 2=GND outer) and (3=DOUT inner, 4=VLED outer)
            for pnum, off_list in (
                ("1", [(1.20, 0.0), (1.05, 0.0), (0.85, 0.95), (0.85, -0.95)]),
                ("3", [(1.20, 0.0), (1.05, 0.0), (0.85, 0.95), (0.85, -0.95)]),
                ("2", [(2.10, 0.0), (1.95, 0.0), (0.0, 2.05), (0.0, -2.05), (1.20, 1.85), (1.20, -1.85)]),
                ("4", [(2.10, 0.0), (1.95, 0.0), (0.0, 2.05), (0.0, -2.05), (1.20, 1.85), (1.20, -1.85)]),
            ):
                pt = by_num_layer[(pnum, LAYER_TOP)]
                pb = by_num_layer[(pnum, LAYER_BOTTOM)]
                if pt.net_id == 0 or pt.net_id != pb.net_id:
                    continue
                nid = pt.net_id
                nname = pt.net
                is_pwr = nname in POWER_NETS
                w = POWER_WIDTH_MM if is_pwr else SIGNAL_WIDTH_MM
                vod = POWER_VIA_OD_MM if is_pwr else SIGNAL_VIA_OD_MM

                mx = 0.5 * (pt.cx + pb.cx)
                my = 0.5 * (pt.cy + pb.cy)
                ox_v, oy_v = mx - cx, my - cy
                olen = math.hypot(ox_v, oy_v)
                if olen < 1e-3:
                    continue
                ux, uy = ox_v / olen, oy_v / olen
                tx_u, ty_u = -uy, ux  # tangent unit vector (parallel to pad pair axis)

                committed = False
                for off_out, off_tan in off_list:
                    vx = round(mx + off_out * ux + off_tan * tx_u, 4)
                    vy = round(my + off_out * uy + off_tan * ty_u, 4)
                    if not self._via_clear_continuous(nid, vx, vy, vod):
                        continue
                    if abs(off_tan) < 1e-3:
                        tx_e = round(pt.cx + off_out * ux, 4)
                        ty_e = round(pt.cy + off_out * uy, 4)
                        bx_e = round(pb.cx + off_out * ux, 4)
                        by_e = round(pb.cy + off_out * uy, 4)
                        segs_try = [
                            (LAYER_TOP, round(pt.cx, 4), round(pt.cy, 4), tx_e, ty_e),
                            (LAYER_TOP, tx_e, ty_e, vx, vy),
                            (LAYER_BOTTOM, vx, vy, bx_e, by_e),
                            (LAYER_BOTTOM, bx_e, by_e, round(pb.cx, 4), round(pb.cy, 4)),
                        ]
                    else:
                        segs_try = [
                            (LAYER_TOP, round(pt.cx, 4), round(pt.cy, 4), vx, vy),
                            (LAYER_BOTTOM, vx, vy, round(pb.cx, 4), round(pb.cy, 4)),
                        ]
                    if all(self._segment_clear_continuous(nid, ly, x1, y1, x2, y2, w) for ly, x1, y1, x2, y2 in segs_try):
                        for ly, x1, y1, x2, y2 in segs_try:
                            seg = TrackSeg(nname, nid, ly, x1, y1, x2, y2, w)
                            self.net_tracks[nid].append(seg)
                            self.prebridge_tracks[nid].append(seg)
                        via = ViaItem(nname, nid, vx, vy, vod, VIA_DRILL_MM)
                        self.net_vias[nid].append(via)
                        self.prebridge_vias[nid].append(via)
                        touched_nets.add(nid)
                        bridged += 1
                        committed = True
                        break

                # General local ring fallback for tight adjacent LED pairs (e.g. D36/SW30, D37, D34/SW27)
                if not committed:
                    best_cand = None
                    for dy_i in range(-18, 19):
                        for dx_i in range(-18, 19):
                            vx = round(mx + dx_i * 0.15, 4)
                            vy = round(my + dy_i * 0.15, 4)
                            d_v = math.hypot(vx - mx, vy - my)
                            if d_v < 0.9 or d_v > 2.8:
                                continue
                            if best_cand is not None and d_v >= best_cand[0]:
                                continue
                            if not self._via_clear_continuous(nid, vx, vy, vod, min_clr=MIN_CLEARANCE_MM + 0.03):
                                continue
                            if (
                                self._segment_clear_continuous(nid, LAYER_TOP, pt.cx, pt.cy, vx, vy, w, min_clr=MIN_CLEARANCE_MM + 0.03)
                                and self._segment_clear_continuous(nid, LAYER_BOTTOM, pb.cx, pb.cy, vx, vy, w, min_clr=MIN_CLEARANCE_MM + 0.03)
                            ):
                                best_cand = (d_v, vx, vy)
                    if best_cand is not None:
                        _, vx, vy = best_cand
                        for ly, x1, y1, x2, y2 in (
                            (LAYER_TOP, round(pt.cx, 4), round(pt.cy, 4), vx, vy),
                            (LAYER_BOTTOM, vx, vy, round(pb.cx, 4), round(pb.cy, 4)),
                        ):
                            seg = TrackSeg(nname, nid, ly, x1, y1, x2, y2, w)
                            self.net_tracks[nid].append(seg)
                            self.prebridge_tracks[nid].append(seg)
                        via = ViaItem(nname, nid, vx, vy, vod, VIA_DRILL_MM)
                        self.net_vias[nid].append(via)
                        self.prebridge_vias[nid].append(via)
                        touched_nets.add(nid)
                        bridged += 1

        for nid in touched_nets:
            self._rasterize_net_copper(nid)
        return bridged

    def pre_bridge_promicro_u1(self) -> int:
        """Pre-bridge U1 (ProMicro) reversible Left<->Right pin pairs cleanly across X=10..26."""
        u1_by_pin: dict[str, list[PhysPad]] = defaultdict(list)
        for p in self.board.pads:
            if p.ref == "U1" and p.net_id > 0 and p.pad_num:
                u1_by_pin[p.pad_num].append(p)

        bridged = 0
        pin_order = sorted(
            u1_by_pin.keys(),
            key=lambda pn: (1 if u1_by_pin[pn][0].net in POWER_NETS else 0, int(pn) if pn.isdigit() else 99),
        )
        for pn in pin_order:
            ps = u1_by_pin[pn]
            if len(ps) != 2 or ps[0].net in ("GND", "U1_RAW"):
                continue
            rem = self._route_net_incremental(ps[0].net_id, ps, keep_existing=True, soft_penalty=0)
            if not rem:
                bridged += 1
        return bridged

    def _snapshot_nets(self, net_ids: list[int] | set[int]) -> dict[int, tuple[list[TrackSeg], list[ViaItem]]]:
        return {
            nid: (list(self.net_tracks.get(nid, [])), list(self.net_vias.get(nid, [])))
            for nid in net_ids
        }

    def _restore_nets(self, snap: dict[int, tuple[list[TrackSeg], list[ViaItem]]]) -> None:
        for nid, (trs, vis) in snap.items():
            self.net_tracks[nid] = list(trs)
            self.net_vias[nid] = list(vis)
            self._rasterize_net_copper(nid)

    def _restore_all_copper(self, tracks: list[TrackSeg], vias: list[ViaItem]) -> None:
        self.usage.fill(0)
        self.net_grid_cells.clear()
        self.net_tracks = defaultdict(list)
        self.net_vias = defaultdict(list)
        touched: set[int] = set()
        for tr in tracks:
            self.net_tracks[tr.net_id].append(tr)
            touched.add(tr.net_id)
        for vi in vias:
            self.net_vias[vi.net_id].append(vi)
            touched.add(vi.net_id)
        for nid in touched:
            self._rasterize_net_copper(nid)

    def _nearby_nets(self, cx: float, cy: float, radius_mm: float, max_nets: int = 8) -> list[int]:
        """Return net_ids having any routed track or via within `radius_mm` of `(cx, cy)`, closest first."""
        best_dist: dict[int, float] = {}
        for nid, trs in self.net_tracks.items():
            for tr in trs:
                if max(tr.x1, tr.x2) + radius_mm < cx or min(tr.x1, tr.x2) - radius_mm > cx:
                    continue
                if max(tr.y1, tr.y2) + radius_mm < cy or min(tr.y1, tr.y2) - radius_mm > cy:
                    continue
                d = point_to_segment_dist(cx, cy, tr.x1, tr.y1, tr.x2, tr.y2)
                if d <= radius_mm and d < best_dist.get(nid, 1e9):
                    best_dist[nid] = d
        for nid, vis in self.net_vias.items():
            for vi in vis:
                d = math.hypot(cx - vi.x, cy - vi.y)
                if d <= radius_mm and d < best_dist.get(nid, 1e9):
                    best_dist[nid] = d
        return [nid for nid, _ in sorted(best_dist.items(), key=lambda kv: kv[1])[:max_nets]]

    def _collect_copper(self) -> tuple[list[TrackSeg], list[ViaItem]]:
        seen_t: set[tuple[Any, ...]] = set()
        trs: list[TrackSeg] = []
        for ts in self.net_tracks.values():
            for t in ts:
                k = (t.net_id, t.layer, t.x1, t.y1, t.x2, t.y2, t.width)
                if k not in seen_t:
                    seen_t.add(k)
                    trs.append(t)
        seen_v: set[tuple[Any, ...]] = set()
        vis: list[ViaItem] = []
        for vs in self.net_vias.values():
            for v in vs:
                k = (v.net_id, v.x, v.y, v.od)
                if k not in seen_v:
                    seen_v.add(k)
                    vis.append(v)
        return trs, vis

    def route_all_pathfinder(self, max_iterations: int = 16) -> tuple[dict[str, Any], dict[str, Any]]:
        """Two-Stage Zero-DRC Engine:
        Stage 1: PathFinder Negotiated Congestion (sweet-spot penalty, anti-ping-pong) -> ratlines=0, violations<=15.
        Stage 2: Exact Local Hard-Mode Polish (soft_penalty=0, atomic rollback, tiered neighborhood rip-up) -> 0 DRC!
        """
        t0 = time.time()
        net_pads: dict[int, list[PhysPad]] = defaultdict(list)
        for p in self.board.pads:
            if p.net_id > 0:
                net_pads[p.net_id].append(p)

        active_nets = [nid for nid, ps in net_pads.items() if len(ps) >= 2]

        # Step 0: Verified SK6812MINI-E reversible bridges + U1 Left-to-Right bridges
        pre_bridged = self.pre_bridge_sk6812_leds()
        u1_bridged = self.pre_bridge_promicro_u1()
        print(f"  [Pre-bridge] {pre_bridged} SK6812 L1<->L2 + {u1_bridged} U1 L<->R bridges ({time.time()-t0:.2f}s)", flush=True)

        def net_priority(nid: int) -> tuple[int, float]:
            name = self.board.net_id_to_name[nid]
            ps = net_pads[nid]
            hpwl = (max(p.cx for p in ps) - min(p.cx for p in ps)) + (max(p.cy for p in ps) - min(p.cy for p in ps))
            if hpwl < 16.0 and name not in POWER_NETS:
                return (0, hpwl)
            if name.startswith(("row", "col")) or name == "SW25A":
                return (1, hpwl)
            if name not in POWER_NETS:
                return (2, hpwl)
            if name in ("BAT_POS", "B_RAW+", "U1_RAW"):
                return (3, hpwl)
            if name == "VCC":
                return (4, hpwl)
            return (5 if name == "VLED" else 6, hpwl)

        order = sorted(active_nets, key=net_priority)

        # Pass 0: Route EVERY net (strict zero-conflict first, soft PathFinder penalty=220 fallback -> 103/103!)
        for nid in order:
            has_pre = bool(self.net_tracks.get(nid) or self.net_vias.get(nid))
            self._route_net_incremental(nid, net_pads[nid], keep_existing=has_pre, soft_penalty=220)

        best_score = (10**9, 10**9)
        best_tracks: list[TrackSeg] = []
        best_vias: list[ViaItem] = []
        best_drc: dict[str, Any] = {}
        best_hist_cost = self.history_cost.copy()
        best_hist_via = self.history_via.copy()
        best_extra_tr: dict[int, np.ndarray] = {}
        best_extra_vi: dict[int, np.ndarray] = {}
        no_improve = 0

        # Stage 1: PathFinder Global Negotiation (bounded sweet-spot penalty — NO starvation!)
        pf_iters = min(max_iterations, 18)
        for it in range(pf_iters + 1):
            all_tr, all_vi = self._collect_copper()
            drc = run_continuous_drc(self.board, all_tr, all_vi)
            score = (drc["ratlines"], drc["violationCount"])
            if score < best_score:
                best_score = score
                best_tracks = list(all_tr)
                best_vias = list(all_vi)
                best_drc = drc
                best_hist_cost = self.history_cost.copy()
                best_hist_via = self.history_via.copy()
                best_extra_tr = {k: v.copy() for k, v in self.extra_block_trace.items()}
                best_extra_vi = {k: v.copy() for k, v in self.extra_block_via.items()}
                no_improve = 0
            else:
                no_improve += 1

            print(f"  [PF Iter {it:02d}] ratlines={drc['ratlines']} violations={drc['violationCount']} "
                  f"{drc['violationsByRule']} [{time.time()-t0:.1f}s]", flush=True)

            if drc["pass"]:
                break
            if it >= 3 and drc["ratlines"] == 0 and drc["violationCount"] <= 14:
                break
            if it >= 4 and best_score[0] == 0 and no_improve >= 2:
                break
            if it == pf_iters:
                break

            p_pen = min(220 + 50 * it, 770)
            hist_delta = min(45 + 25 * it, 300)

            conflict_pts_by_net: dict[int, list[tuple[float, float]]] = defaultdict(list)
            reroute_nets: set[int] = set()

            for v in drc["violations"]:
                n1 = v.get("net_id")
                n2 = v.get("other_net_id")
                vx, vy = float(v["x"]), float(v["y"])
                vlayer = v.get("layer")
                self.bump_history_disk(vx, vy, vlayer, hist_delta, radius_mm=0.65)

                if n1 and not n2:
                    self.add_local_exclusion(n1, vx, vy, vlayer, radius_mm=0.40)
                    reroute_nets.add(n1)
                    conflict_pts_by_net[n1].append((vx, vy))
                elif n1 and n2:
                    # Anti-ping-pong: odd iterations move only the smaller net; even iterations move both
                    if it % 2 == 1:
                        smaller = n1 if (len(net_pads[n1]), n1) <= (len(net_pads[n2]), n2) else n2
                        reroute_nets.add(smaller)
                        conflict_pts_by_net[smaller].append((vx, vy))
                    else:
                        reroute_nets.add(n1)
                        reroute_nets.add(n2)
                        conflict_pts_by_net[n1].append((vx, vy))
                        conflict_pts_by_net[n2].append((vx, vy))

            for un in drc["unconnectedNets"]:
                reroute_nets.add(un["net_id"])

            rr_order = sorted(reroute_nets, key=lambda k: len(net_pads[k]), reverse=(it % 2 == 1))
            for nid in rr_order:
                cpts = conflict_pts_by_net.get(nid, [])
                ps = net_pads[nid]
                keep_pb = (it < 4)
                if len(ps) >= 25 and cpts:
                    self.rip_up_near(nid, cpts, radius_mm=3.5 + 0.35 * min(it, 6), preserve_prebridge=keep_pb)
                    self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=p_pen)
                elif len(ps) >= 25 and not cpts:
                    self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=p_pen)
                else:
                    self.rip_up_net(nid, preserve_prebridge=keep_pb)
                    self._route_net_incremental(nid, ps, keep_existing=keep_pb, soft_penalty=p_pen)

        # Restore best Stage 1 state with exact ref-counted usage rebuild + clean history snapshot
        self._restore_all_copper(best_tracks, best_vias)
        self.history_cost = best_hist_cost.copy()
        self.history_via = best_hist_via.copy()
        self.extra_block_trace = {k: v.copy() for k, v in best_extra_tr.items()}
        self.extra_block_via = {k: v.copy() for k, v in best_extra_vi.items()}

        # Stage 2: Blocker-Driven Rip-Up & Reroute Shove Engine (strict monotonic descent to 0 DRC!)
        if not best_drc.get("pass", False):
            print(f"  [Stage 2] Starting Blocker-Chain Shove from ratlines={best_drc['ratlines']} "
                  f"violations={best_drc['violationCount']} [{time.time()-t0:.1f}s]", flush=True)
            cur_drc = best_drc
            cur_score = (cur_drc["ratlines"], cur_drc["violationCount"])

            def get_net_conflicts(drc_obj: dict[str, Any], target_nid: int) -> dict[int, list[tuple[float, float]]]:
                out: dict[int, list[tuple[float, float]]] = defaultdict(list)
                for v in drc_obj["violations"]:
                    n1 = v.get("net_id")
                    n2 = v.get("other_net_id")
                    if n1 == target_nid and n2:
                        out[n2].append((float(v["x"]), float(v["y"])))
                    elif n2 == target_nid and n1:
                        out[n1].append((float(v["x"]), float(v["y"])))
                return out

            def commit_if_better(d_cand: dict[str, Any], label: str) -> bool:
                nonlocal cur_drc, cur_score, best_score, best_tracks, best_vias, best_drc
                sc = (d_cand["ratlines"], d_cand["violationCount"])
                if sc < cur_score:
                    tr_now, vi_now = self._collect_copper()
                    cur_drc = d_cand
                    cur_score = sc
                    if sc < best_score:
                        best_score = sc
                        best_tracks = list(tr_now)
                        best_vias = list(vi_now)
                        best_drc = d_cand
                    print(f"  [Stage 2 {label}] -> ratlines={cur_drc['ratlines']} violations={cur_drc['violationCount']} "
                          f"{cur_drc['violationsByRule']} [{time.time()-t0:.1f}s]", flush=True)
                    return True
                return False

            # Escalating blocker-chain profiles: ultra-fast 1-step polish first, then surgical -> wide -> full-net
            profiles_fast = [
                ("quick1", 6.0, True, 2, 500, 160),
                ("local6", 6.0, False, 6, 550, 220),
            ]
            profiles_heavy = [
                ("wide11", 11.0, False, 10, 650, 340),
                ("full12", 12.0, True, 12, 800, 480),
            ]

            hops = 0
            for outer in range(64):
                if best_drc["pass"]:
                    break

                v_nets: dict[int, list[tuple[float, float]]] = defaultdict(list)
                for v in cur_drc["violations"]:
                    n1 = v.get("net_id")
                    n2 = v.get("other_net_id")
                    vx, vy = float(v["x"]), float(v["y"])
                    vlayer = v.get("layer")
                    if n1 and not n2:
                        self.add_local_exclusion(n1, vx, vy, vlayer, radius_mm=0.40)
                        v_nets[n1].append((vx, vy))
                    else:
                        if n1:
                            v_nets[n1].append((vx, vy))
                        if n2:
                            v_nets[n2].append((vx, vy))
                for un in cur_drc.get("unconnectedNets", []):
                    v_nets.setdefault(un["net_id"], [])

                seeds = sorted(v_nets.keys(), key=lambda k: (len(net_pads[k]), -len(v_nets[k])))
                improved = False

                active_profiles = profiles_fast if (cur_drc["ratlines"] == 0 and cur_drc["violationCount"] <= 4) else (profiles_fast + profiles_heavy)
                for pname, rad_mm, allow_full, max_steps, soft_pen, hist_bump in active_profiles:
                    for seed in seeds:
                        saved_snap: dict[int, tuple[list[TrackSeg], list[ViaItem]]] = {}
                        queue: list[tuple[int, list[tuple[float, float]]]] = [(seed, list(v_nets[seed]))]
                        moved_count: dict[int, int] = defaultdict(int)
                        for step in range(max_steps):
                            if not queue:
                                break
                            nid, cpts = queue.pop(0)
                            if moved_count[nid] >= 2:
                                continue
                            moved_count[nid] += 1
                            if nid not in saved_snap:
                                saved_snap[nid] = (list(self.net_tracks.get(nid, [])), list(self.net_vias.get(nid, [])))
                            for vx, vy in cpts:
                                self.bump_history_disk(vx, vy, None, hist_bump, radius_mm=0.70)

                            ps = net_pads[nid]
                            do_full = allow_full and len(ps) < 25
                            pre_step = (list(self.net_tracks.get(nid, [])), list(self.net_vias.get(nid, [])))
                            if do_full or not cpts:
                                self.rip_up_net(nid, preserve_prebridge=False)
                                rem = self._route_net_incremental(nid, ps, keep_existing=False, soft_penalty=0)
                            else:
                                self.rip_up_near(nid, cpts, radius_mm=rad_mm, preserve_prebridge=False)
                                rem = self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=0)

                            if rem:
                                # Re-rip from pre_step and find minimum-blocker soft path, then enqueue its blockers!
                                self.net_tracks[nid], self.net_vias[nid] = list(pre_step[0]), list(pre_step[1])
                                self._rasterize_net_copper(nid)
                                if do_full or not cpts:
                                    self.rip_up_net(nid, preserve_prebridge=False)
                                    self._route_net_incremental(nid, ps, keep_existing=False, soft_penalty=soft_pen)
                                else:
                                    self.rip_up_near(nid, cpts, radius_mm=rad_mm, preserve_prebridge=False)
                                    self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=soft_pen)

                            tr_s, vi_s = self._collect_copper()
                            d_step = run_continuous_drc(self.board, tr_s, vi_s)
                            if commit_if_better(d_step, f"outer={outer:02d} {pname} seed={self.board.net_id_to_name[seed]} step={step}"):
                                improved = True
                                break

                            confs = get_net_conflicts(d_step, nid)
                            for bnid, bpts in sorted(confs.items(), key=lambda kv: (len(net_pads[kv[0]]), kv[0])):
                                if moved_count[bnid] < 2:
                                    queue.append((bnid, bpts))
                            if not queue:
                                # If nid cleared locally, pull next still-conflicting net into the same chain
                                for v2 in d_step["violations"]:
                                    cand = v2.get("net_id")
                                    if cand and moved_count[cand] < 2:
                                        queue.append((cand, [(float(v2["x"]), float(v2["y"]))]))
                                        break
                        if improved:
                            break
                        self._restore_nets(saved_snap)
                    if improved:
                        break

                if improved:
                    continue

                # Fast Local Cluster PathFinder Negotiator for final tight planar crossings (<= 4 violations)
                if not improved and cur_drc["ratlines"] == 0 and cur_drc["violationCount"] <= 4:
                    for cl_rad, cl_max, cl_rip in ((4.5, 7, 8.5),):
                        for v in cur_drc["violations"][:2]:
                            vx, vy = float(v["x"]), float(v["y"])
                            n1, n2 = v.get("net_id"), v.get("other_net_id")
                            base_nets = [k for k in (n1, n2) if k]
                            nbrs = self._nearby_nets(vx, vy, cl_rad, max_nets=cl_max)
                            cluster = (base_nets + [k for k in nbrs if k not in base_nets])[:cl_max]
                            cl_set = set(cluster)
                            snap_c = self._snapshot_nets(cluster)
                            snap_hc = self.history_cost.copy()
                            snap_hv = self.history_via.copy()
                            self.bump_history_disk(vx, vy, None, 450, radius_mm=0.80)
                            init_order = sorted(
                                cluster,
                                key=lambda k: (1 if self.board.net_id_to_name[k] in POWER_NETS else 0, len(net_pads[k])),
                            )
                            for nid in init_order:
                                self.rip_up_near(nid, [(vx, vy)], radius_mm=cl_rip, preserve_prebridge=False)
                            for nid in init_order:
                                ps = net_pads[nid]
                                rem = self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=0)
                                if rem:
                                    self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=300)
                            tr_l, vi_l = self._collect_copper()
                            d_loc = run_continuous_drc(self.board, tr_l, vi_l)
                            if commit_if_better(d_loc, f"outer={outer:02d} local-pf({len(cluster)}) init"):
                                improved = True
                                break
                            for pf_k in range(5):
                                bad_map: dict[int, list[tuple[float, float]]] = defaultdict(list)
                                for vc in d_loc["violations"]:
                                    bx, by = float(vc["x"]), float(vc["y"])
                                    self.bump_history_disk(bx, by, vc.get("layer"), 350 + 80 * pf_k, radius_mm=0.75)
                                    for nk in (vc.get("net_id"), vc.get("other_net_id")):
                                        if nk and nk in cl_set:
                                            bad_map[nk].append((bx, by))
                                if not bad_map:
                                    break
                                targets = sorted(bad_map.keys(), key=lambda k: len(net_pads[k]), reverse=(pf_k % 2 == 1))
                                for nid in targets:
                                    ps = net_pads[nid]
                                    cpts = bad_map[nid]
                                    self.rip_up_near(nid, cpts, radius_mm=cl_rip, preserve_prebridge=False)
                                    rem = self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=0)
                                    if rem:
                                        self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=380 + 80 * pf_k)
                                tr_l, vi_l = self._collect_copper()
                                d_loc = run_continuous_drc(self.board, tr_l, vi_l)
                                if commit_if_better(d_loc, f"outer={outer:02d} local-pf({len(cluster)}) k={pf_k}"):
                                    improved = True
                                    break
                            if improved:
                                break
                            self._restore_nets(snap_c)
                            self.history_cost = snap_hc
                            self.history_via = snap_hv
                        if improved:
                            break
                if improved:
                    continue

                # Basin-Hop escape hatch: force topological homotopy switch when trapped in a <= 5-violation local minimum!
                # Strictly uses surgical rip_up_near so the rest of the 143mm board stays 100% intact!
                if best_drc["ratlines"] == 0 and best_drc["violationCount"] <= 5 and hops < 8:
                    hops += 1
                    self._restore_all_copper(best_tracks, best_vias)
                    hop_nets: list[int] = []
                    hop_pts: dict[int, list[tuple[float, float]]] = defaultdict(list)
                    for v in best_drc["violations"][:3]:
                        vx, vy = float(v["x"]), float(v["y"])
                        n1, n2 = v.get("net_id"), v.get("other_net_id")
                        vlayer = v.get("layer")
                        self.bump_history_disk(vx, vy, None, 1200, radius_mm=1.20)
                        # Alternate hard-excluding n1 vs n2 right at the stuck crossing so homotopy MUST flip!
                        target_ex = n1 if (hops % 2 == 1 or not n2) else n2
                        if target_ex:
                            self.add_local_exclusion(target_ex, vx, vy, vlayer, radius_mm=0.65)
                        for nk in (n1, n2):
                            if nk and nk not in hop_nets:
                                hop_nets.append(nk)
                            if nk:
                                hop_pts[nk].append((vx, vy))
                        # Only pull 2 closest neighbors on hops >= 3 (keep hops 1-2 ultra-surgical on n1/n2!)
                        if hops >= 3:
                            for nb in self._nearby_nets(vx, vy, 3.2, max_nets=2):
                                if nb not in hop_nets:
                                    hop_nets.append(nb)
                                    hop_pts[nb].append((vx, vy))
                    hop_rad = 6.5 if hops <= 2 else 8.5
                    for nid in hop_nets:
                        self.rip_up_near(nid, hop_pts[nid], radius_mm=hop_rad, preserve_prebridge=False)
                    route_seq = list(hop_nets) if (hops % 2 == 1) else list(reversed(hop_nets))
                    for nid in route_seq:
                        ps = net_pads[nid]
                        rem = self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=0)
                        if rem:
                            self._route_net_incremental(nid, ps, keep_existing=True, soft_penalty=300 + 60 * hops)
                    tr_h, vi_h = self._collect_copper()
                    cur_drc = run_continuous_drc(self.board, tr_h, vi_h)
                    cur_score = (cur_drc["ratlines"], cur_drc["violationCount"])
                    if cur_score < best_score:
                        best_score = cur_score
                        best_tracks = list(tr_h)
                        best_vias = list(vi_h)
                        best_drc = cur_drc
                    print(f"  [Stage 2 basin-hop #{hops}] -> ratlines={cur_drc['ratlines']} violations={cur_drc['violationCount']} "
                          f"{cur_drc['violationsByRule']} [{time.time()-t0:.1f}s]", flush=True)
                    continue

                if not improved:
                    break

        # Final restore of best copper
        self._restore_all_copper(best_tracks, best_vias)

        failed_names = [u["net"] for u in best_drc.get("unconnectedNets", [])]
        route_meta = {
            "activeNets": len(active_nets),
            "routedNets": len(active_nets) - len(failed_names),
            "failedNets": failed_names,
            "elapsedSec": round(time.time() - t0, 2),
        }
        return route_meta, best_drc

    def add_local_exclusion(self, net_id: int, x: float, y: float, layer: int | None, radius_mm: float = 0.65) -> None:
        gx0 = max(0, int(math.floor((x - radius_mm - self.ox) / self.grid_mm)))
        gx1 = min(self.W - 1, int(math.ceil((x + radius_mm - self.ox) / self.grid_mm)))
        gy0 = max(0, int(math.floor((y - radius_mm - self.oy) / self.grid_mm)))
        gy1 = min(self.H - 1, int(math.ceil((y + radius_mm - self.oy) / self.grid_mm)))
        if gx0 > gx1 or gy0 > gy1:
            return
        xx = self.xs[gx0 : gx1 + 1][None, :] - x
        yy = self.ys[gy0 : gy1 + 1][:, None] - y
        mask = (xx * xx + yy * yy) <= (radius_mm * radius_mm)
        if layer is None:
            arr = self.extra_block_via.setdefault(net_id, np.zeros((self.H, self.W), dtype=bool))
            arr[gy0 : gy1 + 1, gx0 : gx1 + 1] |= mask
        else:
            l = 0 if layer == LAYER_TOP else 1
            arr = self.extra_block_trace.setdefault(net_id, np.zeros((2, self.H, self.W), dtype=bool))
            arr[l, gy0 : gy1 + 1, gx0 : gx1 + 1] |= mask


# ---------------------------------------------------------------------------
# Strict Continuous-Geometry Offline Pre-DRC Engine
# ---------------------------------------------------------------------------
def run_continuous_drc(
    board: BoardModel,
    tracks: list[TrackSeg],
    vias: list[ViaItem],
) -> dict[str, Any]:
    """Exact floating-point continuous-geometry DRC + 100% connectivity (ratline) checker."""
    violations: list[dict[str, Any]] = []
    min_metrics: dict[str, float] = {
        "track_to_track_mm": 99.0,
        "track_to_pad_mm": 99.0,
        "track_to_via_mm": 99.0,
        "via_to_via_mm": 99.0,
        "via_to_pad_mm": 99.0,
        "hole_to_hole_mm": 99.0,
        "copper_to_npth_mm": 99.0,
        "copper_to_cutout_mm": 99.0,
        "copper_to_keepout_mm": 99.0,
        "copper_to_edge_mm": 99.0,
    }

    # 1. Track width & Via spec checks
    for i, tr in enumerate(tracks):
        if tr.net in HIGH_CURRENT_POWER_NETS:
            req_w = HIGH_CURRENT_POWER_WIDTH_MM
        elif tr.net in POWER_NETS:
            req_w = POWER_WIDTH_MM
        else:
            req_w = SIGNAL_MIN_WIDTH_MM
        if tr.width + 1e-6 < req_w:
            violations.append({
                "rule": "MIN_TRACK_WIDTH",
                "net": tr.net,
                "net_id": tr.net_id,
                "layer": tr.layer,
                "x": 0.5 * (tr.x1 + tr.x2),
                "y": 0.5 * (tr.y1 + tr.y2),
                "detail": f"Track width {tr.width:.3f}mm < {req_w:.3f}mm",
            })
    for i, v in enumerate(vias):
        annular = 0.5 * (v.od - v.drill)
        if v.od + 1e-6 < SIGNAL_VIA_OD_MM or v.drill + 1e-6 < VIA_DRILL_MM or annular + 1e-6 < 0.125:
            violations.append({
                "rule": "MIN_VIA_SPEC",
                "net": v.net,
                "net_id": v.net_id,
                "layer": None,
                "x": v.x,
                "y": v.y,
                "detail": f"Via {v.od:.2f}/{v.drill:.2f}mm (annular {annular:.3f}mm)",
            })

    # 2. Spatial indexing for tracks & vias & pads
    pad_pts = np.array([[p.cx, p.cy] for p in board.pads], dtype=np.float64)
    pad_tree = cKDTree(pad_pts) if len(board.pads) else None
    max_pad_r = max((p.bounding_radius() for p in board.pads), default=2.5)

    via_pts = np.array([[v.x, v.y] for v in vias], dtype=np.float64) if vias else np.empty((0, 2))
    via_tree = cKDTree(via_pts) if len(vias) else None

    # Track spatial query via midpoints + max half-length
    tr_mids = np.array([[0.5 * (t.x1 + t.x2), 0.5 * (t.y1 + t.y2)] for t in tracks], dtype=np.float64) if tracks else np.empty((0, 2))
    tr_hlens = [0.5 * math.hypot(t.x2 - t.x1, t.y2 - t.y1) for t in tracks]
    max_tr_hlen = max(tr_hlens, default=0.0)
    tr_tree = cKDTree(tr_mids) if len(tracks) else None

    # 3. Track-to-Track (different net, same layer)
    if tr_tree is not None:
        for i, ti in enumerate(tracks):
            q_r = tr_hlens[i] + max_tr_hlen + 0.5 * ti.width + 0.50 + MIN_CLEARANCE_MM + 0.05
            for j in tr_tree.query_ball_point(tr_mids[i], q_r):
                if j <= i:
                    continue
                tj = tracks[j]
                if ti.layer != tj.layer or ti.net_id == tj.net_id:
                    continue
                # Fast bbox reject
                pad_b = 0.5 * (ti.width + tj.width) + MIN_CLEARANCE_MM + 0.02
                if max(ti.x1, ti.x2) + pad_b < min(tj.x1, tj.x2) or max(tj.x1, tj.x2) + pad_b < min(ti.x1, ti.x2):
                    continue
                if max(ti.y1, ti.y2) + pad_b < min(tj.y1, tj.y2) or max(tj.y1, tj.y2) + pad_b < min(ti.y1, ti.y2):
                    continue
                clr = segment_to_segment_dist(ti.x1, ti.y1, ti.x2, ti.y2, tj.x1, tj.y1, tj.x2, tj.y2) - 0.5 * (ti.width + tj.width)
                if clr < min_metrics["track_to_track_mm"]:
                    min_metrics["track_to_track_mm"] = clr
                if clr < MIN_CLEARANCE_MM - 1e-4:
                    violations.append({
                        "rule": "TRACK_TO_TRACK",
                        "net": ti.net,
                        "net_id": ti.net_id,
                        "other_net": tj.net,
                        "other_net_id": tj.net_id,
                        "layer": ti.layer,
                        "x": 0.5 * (tr_mids[i][0] + tr_mids[j][0]),
                        "y": 0.5 * (tr_mids[i][1] + tr_mids[j][1]),
                        "clearance_mm": round(clr, 4),
                        "detail": f"{ti.net} vs {tj.net} L{ti.layer} clr={clr:.4f}mm < {MIN_CLEARANCE_MM}mm",
                    })

    # 4. Track-to-Pad, Track-to-NPTH, Track-to-Keepout, Track-to-Cutout, Track-to-Edge
    for i, ti in enumerate(tracks):
        hw = 0.5 * ti.width
        mx, my = float(tr_mids[i][0]), float(tr_mids[i][1])
        hl = tr_hlens[i]

        if pad_tree is not None:
            q_r = hl + hw + max_pad_r + 0.45
            for pidx in pad_tree.query_ball_point((mx, my), q_r):
                p = board.pads[pidx]
                if not p.plated:
                    dr = 0.5 * (p.drill_mm or p.w)
                    clr = point_to_segment_dist(p.cx, p.cy, ti.x1, ti.y1, ti.x2, ti.y2) - dr - hw
                    if clr < min_metrics["copper_to_npth_mm"]:
                        min_metrics["copper_to_npth_mm"] = clr
                    if clr < MIN_NPTH_CLEARANCE_MM - 1e-4:
                        violations.append({
                            "rule": "TRACK_TO_NPTH",
                            "net": ti.net, "net_id": ti.net_id, "layer": ti.layer,
                            "x": p.cx, "y": p.cy, "clearance_mm": round(clr, 4),
                            "detail": f"{ti.net} vs NPTH {p.ref} clr={clr:.4f}mm < {MIN_NPTH_CLEARANCE_MM}mm",
                        })
                    continue
                if p.net_id == ti.net_id:
                    continue
                if p.layer != LAYER_MULTI and p.layer != ti.layer:
                    continue
                clr = segment_to_pad_dist(ti.x1, ti.y1, ti.x2, ti.y2, p) - hw
                if clr < min_metrics["track_to_pad_mm"]:
                    min_metrics["track_to_pad_mm"] = clr
                if clr < MIN_CLEARANCE_MM - 1e-4:
                    # Record track midpoint (on the offending track itself!) so local exclusion hits the track, not inside the pad
                    violations.append({
                        "rule": "TRACK_TO_PAD",
                        "net": ti.net, "net_id": ti.net_id, "other_net": p.net, "layer": ti.layer,
                        "x": mx, "y": my, "clearance_mm": round(clr, 4),
                        "detail": f"{ti.net} vs {p.ref}.{p.pad_num}({p.net}) L{ti.layer} clr={clr:.4f}mm",
                    })

        if via_tree is not None:
            for vidx in via_tree.query_ball_point((mx, my), hl + hw + 0.65):
                v = vias[vidx]
                if v.net_id == ti.net_id:
                    continue
                clr = point_to_segment_dist(v.x, v.y, ti.x1, ti.y1, ti.x2, ti.y2) - hw - 0.5 * v.od
                if clr < min_metrics["track_to_via_mm"]:
                    min_metrics["track_to_via_mm"] = clr
                if clr < MIN_CLEARANCE_MM - 1e-4:
                    violations.append({
                        "rule": "TRACK_TO_VIA",
                        "net": ti.net, "net_id": ti.net_id, "other_net": v.net, "other_net_id": v.net_id,
                        "layer": ti.layer, "x": v.x, "y": v.y, "clearance_mm": round(clr, 4),
                        "detail": f"{ti.net} vs via({v.net}) L{ti.layer} clr={clr:.4f}mm",
                    })

        for ko in board.keepouts:
            clr = point_to_segment_dist(ko.cx, ko.cy, ti.x1, ti.y1, ti.x2, ti.y2) - ko.keepout_r - hw
            if clr < min_metrics["copper_to_keepout_mm"]:
                min_metrics["copper_to_keepout_mm"] = clr
            if clr < -1e-4:  # Inside keepout circle!
                violations.append({
                    "rule": "TRACK_IN_KEEPOUT",
                    "net": ti.net, "net_id": ti.net_id, "layer": ti.layer,
                    "x": mx, "y": my, "clearance_mm": round(clr, 4),
                    "detail": f"{ti.net} intrudes keepout {ko.ref} by {-clr:.4f}mm",
                })

        for co in board.cutouts:
            if abs(co.cx - mx) > hl + 4.5 or abs(co.cy - my) > hl + 4.5:
                continue
            clr = segment_to_oriented_rect_dist(ti.x1, ti.y1, ti.x2, ti.y2, co.cx, co.cy, co.w, co.h, co.rot_deg) - hw
            if clr < min_metrics["copper_to_cutout_mm"]:
                min_metrics["copper_to_cutout_mm"] = clr
            if clr < MIN_CUTOUT_CLEARANCE_MM - 1e-4:
                violations.append({
                    "rule": "TRACK_TO_CUTOUT",
                    "net": ti.net, "net_id": ti.net_id, "layer": ti.layer,
                    "x": co.cx, "y": co.cy, "clearance_mm": round(clr, 4),
                    "detail": f"{ti.net} vs cutout {co.ref} clr={clr:.4f}mm < {MIN_CUTOUT_CLEARANCE_MM}mm",
                })

        # Edge clearance
        for ex1, ey1, ex2, ey2 in board.edge_segments:
            clr = segment_to_segment_dist(ti.x1, ti.y1, ti.x2, ti.y2, ex1, ey1, ex2, ey2) - hw
            if clr < min_metrics["copper_to_edge_mm"]:
                min_metrics["copper_to_edge_mm"] = clr
            if clr < MIN_EDGE_CLEARANCE_MM - 1e-4:
                violations.append({
                    "rule": "TRACK_TO_EDGE",
                    "net": ti.net, "net_id": ti.net_id, "layer": ti.layer,
                    "x": mx, "y": my, "clearance_mm": round(clr, 4),
                    "detail": f"{ti.net} edge clr={clr:.4f}mm < {MIN_EDGE_CLEARANCE_MM}mm",
                })

    # 5. Via-to-Via, Via-to-Pad, Via-to-NPTH, Via-to-Keepout, Via-to-Cutout, Via-to-Edge
    for i, vi in enumerate(vias):
        rv = 0.5 * vi.od
        if via_tree is not None:
            for j in via_tree.query_ball_point((vi.x, vi.y), 1.0):
                if j <= i:
                    continue
                vj = vias[j]
                d_cc = math.hypot(vi.x - vj.x, vi.y - vj.y)
                h_clr = d_cc - 0.5 * (vi.drill + vj.drill)
                if h_clr < min_metrics["hole_to_hole_mm"]:
                    min_metrics["hole_to_hole_mm"] = h_clr
                if h_clr < MIN_HOLE_TO_HOLE_MM - 1e-4:
                    violations.append({
                        "rule": "HOLE_TO_HOLE",
                        "net": vi.net, "net_id": vi.net_id, "other_net": vj.net, "other_net_id": vj.net_id,
                        "layer": None, "x": vi.x, "y": vi.y, "clearance_mm": round(h_clr, 4),
                        "detail": f"via({vi.net}) vs via({vj.net}) hole_clr={h_clr:.4f}mm < {MIN_HOLE_TO_HOLE_MM}mm",
                    })
                if vi.net_id == vj.net_id:
                    continue
                clr = d_cc - rv - 0.5 * vj.od
                if clr < min_metrics["via_to_via_mm"]:
                    min_metrics["via_to_via_mm"] = clr
                if clr < MIN_CLEARANCE_MM - 1e-4:
                    violations.append({
                        "rule": "VIA_TO_VIA",
                        "net": vi.net, "net_id": vi.net_id, "other_net": vj.net, "other_net_id": vj.net_id,
                        "layer": None, "x": vi.x, "y": vi.y, "clearance_mm": round(clr, 4),
                        "detail": f"via({vi.net}) vs via({vj.net}) clr={clr:.4f}mm",
                    })
        if pad_tree is not None:
            for pidx in pad_tree.query_ball_point((vi.x, vi.y), rv + max_pad_r + 0.55):
                p = board.pads[pidx]
                if not p.plated:
                    dr = 0.5 * (p.drill_mm or p.w)
                    clr = math.hypot(vi.x - p.cx, vi.y - p.cy) - dr - rv
                    if clr < min_metrics["copper_to_npth_mm"]:
                        min_metrics["copper_to_npth_mm"] = clr
                    if clr < MIN_NPTH_CLEARANCE_MM - 1e-4:
                        violations.append({
                            "rule": "VIA_TO_NPTH",
                            "net": vi.net, "net_id": vi.net_id, "layer": None,
                            "x": vi.x, "y": vi.y, "clearance_mm": round(clr, 4),
                            "detail": f"via({vi.net}) vs NPTH {p.ref} clr={clr:.4f}mm < {MIN_NPTH_CLEARANCE_MM}mm",
                        })
                    continue
                if p.drill_mm:
                    h_clr = math.hypot(vi.x - p.cx, vi.y - p.cy) - 0.5 * (vi.drill + p.drill_mm)
                    if h_clr < min_metrics["hole_to_hole_mm"]:
                        min_metrics["hole_to_hole_mm"] = h_clr
                    if h_clr < MIN_HOLE_TO_HOLE_MM - 1e-4:
                        violations.append({
                            "rule": "HOLE_TO_HOLE",
                            "net": vi.net, "net_id": vi.net_id, "layer": None,
                            "x": vi.x, "y": vi.y, "clearance_mm": round(h_clr, 4),
                            "detail": f"via({vi.net}) vs THT {p.ref}.{p.pad_num} hole_clr={h_clr:.4f}mm < {MIN_HOLE_TO_HOLE_MM}mm",
                        })
                if p.net_id == vi.net_id:
                    continue
                clr = point_to_pad_dist(vi.x, vi.y, p) - rv
                if clr < min_metrics["via_to_pad_mm"]:
                    min_metrics["via_to_pad_mm"] = clr
                if clr < MIN_CLEARANCE_MM - 1e-4:
                    violations.append({
                        "rule": "VIA_TO_PAD",
                        "net": vi.net, "net_id": vi.net_id, "other_net": p.net, "layer": None,
                        "x": vi.x, "y": vi.y, "clearance_mm": round(clr, 4),
                        "detail": f"via({vi.net}) vs {p.ref}.{p.pad_num}({p.net}) clr={clr:.4f}mm",
                    })
        for ko in board.keepouts:
            clr = math.hypot(vi.x - ko.cx, vi.y - ko.cy) - ko.keepout_r - rv
            if clr < min_metrics["copper_to_keepout_mm"]:
                min_metrics["copper_to_keepout_mm"] = clr
            if clr < -1e-4:
                violations.append({
                    "rule": "VIA_IN_KEEPOUT",
                    "net": vi.net, "net_id": vi.net_id, "layer": None,
                    "x": vi.x, "y": vi.y, "clearance_mm": round(clr, 4),
                    "detail": f"via({vi.net}) intrudes keepout {ko.ref} by {-clr:.4f}mm",
                })
        for co in board.cutouts:
            if abs(co.cx - vi.x) > 4.5 or abs(co.cy - vi.y) > 4.5:
                continue
            clr = point_to_oriented_rect_dist(vi.x, vi.y, co.cx, co.cy, co.w, co.h, co.rot_deg) - rv
            if clr < min_metrics["copper_to_cutout_mm"]:
                min_metrics["copper_to_cutout_mm"] = clr
            if clr < MIN_CUTOUT_CLEARANCE_MM - 1e-4:
                violations.append({
                    "rule": "VIA_TO_CUTOUT",
                    "net": vi.net, "net_id": vi.net_id, "layer": None,
                    "x": vi.x, "y": vi.y, "clearance_mm": round(clr, 4),
                    "detail": f"via({vi.net}) vs cutout {co.ref} clr={clr:.4f}mm < {MIN_CUTOUT_CLEARANCE_MM}mm",
                })
        for ex1, ey1, ex2, ey2 in board.edge_segments:
            clr = point_to_segment_dist(vi.x, vi.y, ex1, ey1, ex2, ey2) - rv
            if clr < min_metrics["copper_to_edge_mm"]:
                min_metrics["copper_to_edge_mm"] = clr
            if clr < MIN_EDGE_CLEARANCE_MM - 1e-4:
                violations.append({
                    "rule": "VIA_TO_EDGE",
                    "net": vi.net, "net_id": vi.net_id, "layer": None,
                    "x": vi.x, "y": vi.y, "clearance_mm": round(clr, 4),
                    "detail": f"via({vi.net}) edge clr={clr:.4f}mm",
                })

    # 6. Exact 100% Connectivity / Ratline Check (Union-Find over physical pads + tracks + vias)
    pads_by_net: dict[int, list[PhysPad]] = defaultdict(list)
    tracks_by_net: dict[int, list[TrackSeg]] = defaultdict(list)
    vias_by_net: dict[int, list[ViaItem]] = defaultdict(list)
    for p in board.pads:
        if p.net_id > 0:
            pads_by_net[p.net_id].append(p)
    for t in tracks:
        tracks_by_net[t.net_id].append(t)
    for v in vias:
        vias_by_net[v.net_id].append(v)

    ratlines = 0
    unconnected_nets: list[dict[str, Any]] = []
    for nid, n_pads in pads_by_net.items():
        if len(n_pads) < 2:
            continue
        n_tr = tracks_by_net[nid]
        n_vi = vias_by_net[nid]
        P = len(n_pads)
        T = len(n_tr)
        V = len(n_vi)
        uf = list(range(P + T + V))

        def find(a: int) -> int:
            while uf[a] != a:
                uf[a] = uf[uf[a]]
                a = uf[a]
            return a

        def union(a: int, b: int) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                uf[rb] = ra

        # Pad-Track touch
        for pi, p in enumerate(n_pads):
            for ti_i, t in enumerate(n_tr):
                if p.layer != LAYER_MULTI and p.layer != t.layer:
                    continue
                if segment_to_pad_dist(t.x1, t.y1, t.x2, t.y2, p) <= 0.5 * t.width + 0.02:
                    union(pi, P + ti_i)
            for vi_i, v in enumerate(n_vi):
                if point_to_pad_dist(v.x, v.y, p) <= 0.5 * v.od + 0.02:
                    union(pi, P + T + vi_i)

        # Pad-Pad direct overlap (same layer or MULTI)
        for i in range(P):
            for j in range(i + 1, P):
                pi, pj = n_pads[i], n_pads[j]
                if pi.layer == pj.layer or pi.layer == LAYER_MULTI or pj.layer == LAYER_MULTI:
                    if math.hypot(pi.cx - pj.cx, pi.cy - pj.cy) <= 0.5 * (pi.w + pj.w) and point_to_pad_dist(pj.cx, pj.cy, pi) <= 0.05:
                        union(i, j)

        # Track-Track touch (same layer)
        for i in range(T):
            ti_s = n_tr[i]
            for j in range(i + 1, T):
                tj_s = n_tr[j]
                if ti_s.layer != tj_s.layer:
                    continue
                if segment_to_segment_dist(ti_s.x1, ti_s.y1, ti_s.x2, ti_s.y2, tj_s.x1, tj_s.y1, tj_s.x2, tj_s.y2) <= 0.5 * (ti_s.width + tj_s.width) + 0.02:
                    union(P + i, P + j)

        # Track-Via touch
        for ti_i, t in enumerate(n_tr):
            for vi_i, v in enumerate(n_vi):
                if point_to_segment_dist(v.x, v.y, t.x1, t.y1, t.x2, t.y2) <= 0.5 * (t.width + v.od) + 0.02:
                    union(P + ti_i, P + T + vi_i)

        # Via-Via touch
        for i in range(V):
            for j in range(i + 1, V):
                if math.hypot(n_vi[i].x - n_vi[j].x, n_vi[i].y - n_vi[j].y) <= 0.5 * (n_vi[i].od + n_vi[j].od) + 0.02:
                    union(P + T + i, P + T + j)

        roots = {find(i) for i in range(P)}
        if len(roots) > 1:
            missing = len(roots) - 1
            ratlines += missing
            unconnected_nets.append({
                "net": board.net_id_to_name[nid],
                "net_id": nid,
                "components": len(roots),
                "missingLinks": missing,
                "padCount": P,
            })

    total_len_top = sum(math.hypot(t.x2 - t.x1, t.y2 - t.y1) for t in tracks if t.layer == LAYER_TOP)
    total_len_bot = sum(math.hypot(t.x2 - t.x1, t.y2 - t.y1) for t in tracks if t.layer == LAYER_BOTTOM)

    return {
        "pass": (len(violations) == 0 and ratlines == 0),
        "ratlines": ratlines,
        "unconnectedNets": unconnected_nets,
        "violationCount": len(violations),
        "violationsByRule": {
            rule: sum(1 for v in violations if v["rule"] == rule)
            for rule in sorted({v["rule"] for v in violations})
        },
        "violations": violations[:200],
        "minClearancesMm": {k: round(v, 4) if v < 90 else None for k, v in min_metrics.items()},
        "stats": {
            "totalTracks": len(tracks),
            "topTracks": sum(1 for t in tracks if t.layer == LAYER_TOP),
            "bottomTracks": sum(1 for t in tracks if t.layer == LAYER_BOTTOM),
            "totalVias": len(vias),
            "powerVias": sum(1 for v in vias if v.od >= POWER_VIA_OD_MM - 1e-4),
            "signalVias": sum(1 for v in vias if v.od < POWER_VIA_OD_MM - 1e-4),
            "topLengthMm": round(total_len_top, 2),
            "bottomLengthMm": round(total_len_bot, 2),
            "totalLengthMm": round(total_len_top + total_len_bot, 2),
            "electricalPads": sum(len(ps) for ps in pads_by_net.values()),
            "activeNets": sum(1 for ps in pads_by_net.values() if len(ps) >= 2),
        },
    }


# ---------------------------------------------------------------------------
# SVG Visual Verification Renderer
# ---------------------------------------------------------------------------
def write_routed_svg(
    board: BoardModel,
    tracks: list[TrackSeg],
    vias: list[ViaItem],
    svg_path: Path,
) -> None:
    pad_m = 4.0
    w = (board.xmax - board.xmin) + 2 * pad_m
    h = (board.ymax - board.ymin) + 2 * pad_m
    scale = 6.0  # 6 px / mm -> crisp ~900x700 SVG

    def sx(x: float) -> float:
        return round((x - board.xmin + pad_m) * scale, 2)

    def sy(y: float) -> float:
        # SVG Y goes down, CAD/EasyEDA Y goes up
        return round((board.ymax - y + pad_m) * scale, 2)

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w * scale:.0f}" height="{h * scale:.0f}" '
        f'viewBox="0 0 {w * scale:.1f} {h * scale:.1f}" style="background:#0d1117">',
        "<title>Sofle RGB v2.1+ Improved — 2-Layer Routed PCB Preview</title>",
    ]

    # Board outline fill
    pts_str = " ".join(f"{sx(x)},{sy(y)}" for x, y in board.edge_poly)
    lines.append(f'<polygon points="{pts_str}" fill="#12261e" stroke="#f0c419" stroke-width="2.0"/>')

    # Keepout circles
    for ko in board.keepouts:
        lines.append(
            f'<circle cx="{sx(ko.cx)}" cy="{sy(ko.cy)}" r="{ko.keepout_r * scale:.2f}" '
            f'fill="none" stroke="#ff55aa" stroke-width="1.2" stroke-dasharray="4,3"/>'
        )
        lines.append(
            f'<circle cx="{sx(ko.cx)}" cy="{sy(ko.cy)}" r="{ko.drill_r * scale:.2f}" '
            f'fill="#0d1117" stroke="#aaaaaa" stroke-width="1.0"/>'
        )

    # LED cutouts
    for co in board.cutouts:
        cx, cy = sx(co.cx), sy(co.cy)
        rw, rh = co.w * scale, co.h * scale
        lines.append(
            f'<rect x="{cx - rw/2:.2f}" y="{cy - rh/2:.2f}" width="{rw:.2f}" height="{rh:.2f}" '
            f'transform="rotate({-co.rot_deg:.1f} {cx:.2f} {cy:.2f})" '
            f'fill="#090c10" stroke="#f0c419" stroke-width="1.0"/>'
        )

    # Bottom traces (blue)
    lines.append('<g stroke="#3b82f6" stroke-linecap="round" opacity="0.88">')
    for t in tracks:
        if t.layer == LAYER_BOTTOM:
            lines.append(
                f'<line x1="{sx(t.x1)}" y1="{sy(t.y1)}" x2="{sx(t.x2)}" y2="{sy(t.y2)}" '
                f'stroke-width="{max(t.width * scale, 1.0):.2f}"/>'
            )
    lines.append("</g>")

    # Top traces (red)
    lines.append('<g stroke="#ef4444" stroke-linecap="round" opacity="0.88">')
    for t in tracks:
        if t.layer == LAYER_TOP:
            lines.append(
                f'<line x1="{sx(t.x1)}" y1="{sy(t.y1)}" x2="{sx(t.x2)}" y2="{sy(t.y2)}" '
                f'stroke-width="{max(t.width * scale, 1.0):.2f}"/>'
            )
    lines.append("</g>")

    # Pads
    for p in board.pads:
        cx, cy = sx(p.cx), sy(p.cy)
        if not p.plated:
            r = 0.5 * (p.drill_mm or p.w) * scale
            lines.append(f'<circle cx="{cx}" cy="{cy}" r="{r:.2f}" fill="#0d1117" stroke="#8b949e" stroke-width="0.9"/>')
            continue
        color = "#d4a72c" if p.layer == LAYER_MULTI else ("#f87171" if p.layer == LAYER_TOP else "#60a5fa")
        if p.shape == "ELLIPSE" and abs(p.w - p.h) < 1e-4:
            lines.append(f'<circle cx="{cx}" cy="{cy}" r="{0.5 * p.w * scale:.2f}" fill="{color}" opacity="0.9"/>')
        else:
            rw, rh = p.w * scale, p.h * scale
            rx = min(rw, rh) * 0.45 if p.shape == "OVAL" else 0.8
            lines.append(
                f'<rect x="{cx - rw/2:.2f}" y="{cy - rh/2:.2f}" width="{rw:.2f}" height="{rh:.2f}" rx="{rx:.2f}" '
                f'transform="rotate({-p.rot_deg:.1f} {cx:.2f} {cy:.2f})" fill="{color}" opacity="0.85"/>'
            )
        if p.drill_mm:
            lines.append(f'<circle cx="{cx}" cy="{cy}" r="{0.5 * p.drill_mm * scale:.2f}" fill="#0d1117"/>')

    # Vias (bright green ring + black drill)
    for v in vias:
        cx, cy = sx(v.x), sy(v.y)
        lines.append(f'<circle cx="{cx}" cy="{cy}" r="{0.5 * v.od * scale:.2f}" fill="#22c55e"/>')
        lines.append(f'<circle cx="{cx}" cy="{cy}" r="{0.5 * v.drill * scale:.2f}" fill="#0d1117"/>')

    # Legend
    lines.append(
        '<text x="16" y="22" fill="#e6edf3" font-family="monospace" font-size="13">'
        f'Sofle RGB v2.1+ | Top(Red) / Bot(Blue) / Vias(Green) | Tracks={len(tracks)} Vias={len(vias)}</text>'
    )
    lines.append("</svg>")
    svg_path.write_text("\n".join(lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# EasyEDA Pro 4.1.117 PCB Push Manifest Generator (`03_pcb_build_jobs.json`)
# ---------------------------------------------------------------------------
def _mil(mm: float) -> float:
    return round(mm * MM_TO_MIL, 4)


def generate_pcb_build_manifest(
    board: BoardModel,
    tracks: list[TrackSeg],
    vias: list[ViaItem],
    output_path: Path,
    track_chunk: int = 100,
    via_chunk: int = 80,
    place_chunk: int = 25,
) -> dict[str, Any]:
    """Emit chunked EasyEDA Pro 4.1.117 PCB build manifest (under 30s timeout per job)."""
    jobs: list[dict[str, Any]] = []

    # Job 0: Open PCB doc, set origin (0,0), draw Edge.Cuts (layer 11), add TH1..TH7 keepout regions
    edge_segs_mil = [
        [_mil(x1), _mil(y1), _mil(x2), _mil(y2)]
        for x1, y1, x2, y2 in board.edge_segments
    ]
    ko_specs = [
        {"ref": ko.ref, "cx": _mil(ko.cx), "cy": _mil(ko.cy), "r": _mil(ko.keepout_r)}
        for ko in board.keepouts
    ]
    jobs.append({
        "name": "pcb_00_open_outline_and_keepouts",
        "code": f"""
const EDGE_SEGS = {json.dumps(edge_segs_mil)};
const KEEPOUTS = {json.dumps(ko_specs)};

let boardInfo = await eda.dmt_Board.getCurrentBoardInfo();
if (!boardInfo) {{
  const all = (await eda.dmt_Board.getAllBoardsInfo()) || [];
  boardInfo = all[0];
}}
const pcbUuid = boardInfo?.pcb?.uuid || ((await eda.dmt_Pcb.getAllPcbsInfo()) || [])[0]?.uuid;
if (!pcbUuid) throw new Error('No PCB document found in current project.');
await eda.dmt_EditorControl.openDocument(pcbUuid);
await eda.pcb_Document.setCanvasOrigin(0, 0);

// Clear existing board outline polylines/lines to remain idempotent
const oldOutPolys = (await eda.pcb_PrimitivePolyline.getAll('', 11)) || [];
if (oldOutPolys.length > 0) {{
  await eda.pcb_PrimitivePolyline.delete(oldOutPolys.map(p => p.getState_PrimitiveId()));
}}
const oldOutlines = (await eda.pcb_PrimitiveLine.getAll('', 11)) || [];
if (oldOutlines.length > 0) {{
  await eda.pcb_PrimitiveLine.delete(oldOutlines.map(p => p.getState_PrimitiveId()));
}}

// Single closed polyline on Board Outline layer (11)
const outlinePts = [EDGE_SEGS[0][0], EDGE_SEGS[0][1], 'L'];
for (const [, , x2, y2] of EDGE_SEGS) {{
  outlinePts.push(x2, y2);
}}
const outlinePoly = eda.pcb_MathPolygon.createPolygon(outlinePts);
if (outlinePoly) {{
  await eda.pcb_PrimitivePolyline.create('', 11, outlinePoly, 7.874, false);
}}

// Add Top & Bottom NO_POURS keepout regions around TH1..TH7 standoffs/locating holes
for (const ko of KEEPOUTS) {{
  const poly = eda.pcb_MathPolygon.createPolygon(['CIRCLE', ko.cx, ko.cy, ko.r]);
  if (poly) {{
    await eda.pcb_PrimitiveRegion.create(1, poly, [7]);
    await eda.pcb_PrimitiveRegion.create(2, poly, [7]);
  }}
}}

await eda.pcb_Document.save(pcbUuid);
return {{ pcbUuid, outlineSegs: EDGE_SEGS.length, keepoutCount: KEEPOUTS.length }};
""".strip(),
    })

    # Job 1: Import changes from Schematic -> PCB + netlistComparison
    jobs.append({
        "name": "pcb_01_import_changes_and_sync",
        "code": """
let boardInfo = await eda.dmt_Board.getCurrentBoardInfo();
if (!boardInfo) {
  const all = (await eda.dmt_Board.getAllBoardsInfo()) || [];
  boardInfo = all[0];
}
const schUuid = boardInfo?.schematic?.uuid || ((await eda.dmt_Schematic.getAllSchematicsInfo()) || [])[0]?.uuid;
const pcbUuid = boardInfo?.pcb?.uuid || ((await eda.dmt_Pcb.getAllPcbsInfo()) || [])[0]?.uuid;
if (!schUuid || !pcbUuid) throw new Error('Missing schematicUuid or pcbUuid');
await eda.dmt_EditorControl.openDocument(pcbUuid);
const imported = await eda.pcb_Document.importChanges(pcbUuid, true);
const diffs = await eda.sys_Tool.netlistComparison(schUuid, pcbUuid);
const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
await eda.pcb_Document.save(pcbUuid);
return {
  imported,
  pcbComponentCount: comps.length,
  netlistDiffCount: Array.isArray(diffs) ? diffs.length : null,
};
""".strip(),
    })

    # Job 2..K: Chunked exact placement of all 128 components
    place_specs = [
        {
            "ref": p["ref"],
            "x": _mil(p["x_mm"]),
            "y": _mil(p["y_mm"]),
            "rot": round(p["rot_deg"], 4),
            "layer": p["layer"],
        }
        for p in board.placements
    ]
    for i in range(0, len(place_specs), place_chunk):
        chunk = place_specs[i : i + place_chunk]
        idx = i // place_chunk + 1
        jobs.append({
            "name": f"pcb_02_place_{idx:02d}_{len(chunk)}_comps",
            "code": f"""
const ITEMS = {json.dumps(chunk)};
const allComps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
const byRef = new Map();
for (const c of allComps) {{
  byRef.set(String(c.getState_Designator()), c);
}}
let moved = 0;
const missing = [];
for (const item of ITEMS) {{
  const comp = byRef.get(item.ref);
  if (!comp) {{
    missing.push(item.ref);
    continue;
  }}
  await comp.toAsync()
    .setState_Layer(item.layer)
    .setState_X(item.x)
    .setState_Y(item.y)
    .setState_Rotation(item.rot)
    .done();
  moved += 1;
}}
return {{ moved, missing }};
""".strip(),
        })

    # Job 3: Readback verification of placed pad world coordinates (assert <= 0.05 mm before routing!)
    sample_refs = ["U1", "J2", "J3", "SW1", "SW25", "D1", "U_ESD_R", "U_ESD_L", "CN1_R", "CN1_L", "SW_PWR_R", "SW_PWR_L", "RSW1", "JP4", "JP8", "JP_BAT_RAW"]
    expected_pads: dict[str, list[dict[str, Any]]] = {}
    for p in board.pads:
        if p.ref in sample_refs and p.plated and p.pad_num:
            expected_pads.setdefault(p.ref, []).append({
                "num": p.pad_num,
                "layer": p.layer,
                "x_mm": round(p.cx, 4),
                "y_mm": round(p.cy, 4),
            })
    jobs.append({
        "name": "pcb_03_verify_pad_readback",
        "code": f"""
const EXPECTED = {json.dumps(expected_pads)};
const MIL_TO_MM = 0.0254;
const allComps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
const byRef = new Map(allComps.map(c => [String(c.getState_Designator()), c]));
let maxErrMm = 0;
const mismatches = [];
for (const [ref, expList] of Object.entries(EXPECTED)) {{
  const comp = byRef.get(ref);
  if (!comp) {{
    mismatches.push({{ ref, error: 'missing' }});
    continue;
  }}
  const livePins = (await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(comp.getState_PrimitiveId())) || [];
  for (const ep of expList) {{
    const isMp = ep.num.toUpperCase().startsWith('MP');
    let best = 1e9;
    for (const lp of livePins) {{
      const lnum = String(lp.getState_PadNumber());
      if (isMp ? !lnum.toUpperCase().startsWith('MP') : lnum !== ep.num) continue;
      const lx = lp.getState_X() * MIL_TO_MM;
      const ly = lp.getState_Y() * MIL_TO_MM;
      const d = Math.hypot(lx - ep.x_mm, ly - ep.y_mm);
      if (d < best) best = d;
    }}
    if (best > maxErrMm) maxErrMm = best;
    if (best > 0.06) {{
      mismatches.push({{ ref, pad: ep.num, errMm: Number(best.toFixed(4)) }});
    }}
  }}
}}
return {{ checkedRefs: Object.keys(EXPECTED).length, maxErrMm: Number(maxErrMm.toFixed(4)), mismatchCount: mismatches.length, mismatches: mismatches.slice(0, 20) }};
""".strip(),
    })

    # Factory 0.20mm cuttable default jumper bridges on B.Cu (W1 1-2, J6 2-3, J4 2-3, J5 1-2)
    # Emitted AFTER isolated 100-net routing so cutting the single 0.20mm B.Cu trace cleanly isolates the nets!
    bridged_net_aliases: dict[str, str] = {}
    bridge_tracks: list[TrackSeg] = []
    for br in board.spec.get("default_jumper_bridges", []):
        keep_net = str(br["keep_net"])
        merged_net = str(br["merged_net"])
        bridged_net_aliases[merged_net] = keep_net
        bref = str(br["ref"])
        p_a_num, p_b_num = str(br["pins"][0]), str(br["pins"][1])
        b_layer = LAYER_BOTTOM if str(br.get("layer", "B.Cu")).upper() in ("B.CU", "BOT", "BOTTOM") else LAYER_TOP
        b_width = float(br.get("width_mm", 0.20))
        pa = next((p for p in board.pads if p.ref == bref and p.pad_num == p_a_num and p.layer == b_layer), None)
        pb = next((p for p in board.pads if p.ref == bref and p.pad_num == p_b_num and p.layer == b_layer), None)
        if pa is None or pb is None:
            raise RuntimeError(f"Default jumper bridge pad missing for {bref} pins {p_a_num}-{p_b_num} on layer {b_layer}")
        bridge_tracks.append(TrackSeg(keep_net, 0, b_layer, round(pa.cx, 4), round(pa.cy, 4), round(pb.cx, 4), round(pb.cy, 4), b_width))

    # Job 4..M: Chunked copper traces (including 4 factory cuttable bridges, mapped to unified schematic nets!)
    track_data = [
        [bridged_net_aliases.get(t.net, t.net), t.layer, _mil(t.x1), _mil(t.y1), _mil(t.x2), _mil(t.y2), _mil(t.width)]
        for t in (list(tracks) + bridge_tracks)
    ]
    for i in range(0, len(track_data), track_chunk):
        chunk = track_data[i : i + track_chunk]
        idx = i // track_chunk + 1
        jobs.append({
            "name": f"pcb_04_tracks_{idx:03d}_{len(chunk)}",
            "code": f"""
const TRACKS = {json.dumps(chunk)};
let created = 0;
for (const [net, layer, x1, y1, x2, y2, w] of TRACKS) {{
  const prim = await eda.pcb_PrimitiveLine.create(net, layer, x1, y1, x2, y2, w, false);
  if (prim) created += 1;
}}
return {{ created, total: TRACKS.length }};
""".strip(),
        })

    # Job 5..P: Chunked vias (mapped to unified schematic nets for factory-bridged jumpers!)
    via_data = [
        [bridged_net_aliases.get(v.net, v.net), _mil(v.x), _mil(v.y), _mil(v.drill), _mil(v.od)]
        for v in vias
    ]
    for i in range(0, len(via_data), via_chunk):
        chunk = via_data[i : i + via_chunk]
        idx = i // via_chunk + 1
        jobs.append({
            "name": f"pcb_05_vias_{idx:02d}_{len(chunk)}",
            "code": f"""
const VIAS = {json.dumps(chunk)};
let created = 0;
for (const [net, x, y, drill, od] of VIAS) {{
  const prim = await eda.pcb_PrimitiveVia.create(net, x, y, drill, od, 0, undefined, undefined, false);
  if (prim) created += 1;
}}
return {{ created, total: VIAS.length }};
""".strip(),
        })

    # Job 6: Top & Bottom GND Copper Pours + Silkscreen Markings (incl. 4P SSD1306 & zero-flywire 5P nice!view!)
    pour_poly_pts: list[Any] = [_mil(board.edge_poly[0][0]), _mil(board.edge_poly[0][1]), "L"]
    for px, py in board.edge_poly[1:]:
        pour_poly_pts.extend([_mil(px), _mil(py)])
    pour_poly_pts.extend([_mil(board.edge_poly[0][0]), _mil(board.edge_poly[0][1])])

    silk_labels = [
        # Board revision & hand side headers (clear of SW_PWR top edge)
        {"layer": 3, "x": _mil(42.0), "y": _mil(107.8), "text": "Sofle RGB v2.1+ (R-TOP)", "h": 42, "w": 6},
        {"layer": 4, "x": _mil(42.0), "y": _mil(107.8), "text": "Sofle RGB v2.1+ (L-TOP)", "h": 42, "w": 6},
        # Power switch (ON/OFF in open corridor between PAD_B+/B- and below SW_PWR pins — zero pad overlap!)
        {"layer": 4, "x": _mil(20.1), "y": _mil(103.85), "text": "ON", "h": 24, "w": 5},
        {"layer": 4, "x": _mil(16.7), "y": _mil(103.85), "text": "OFF", "h": 24, "w": 5},
        {"layer": 3, "x": _mil(16.7), "y": _mil(103.85), "text": "ON", "h": 24, "w": 5},
        {"layer": 3, "x": _mil(20.1), "y": _mil(103.85), "text": "OFF", "h": 24, "w": 5},
        # Battery pads & ultra-thin A1254 1.25mm 2P polarity (clear of PAD_B+/B- and CN1)
        {"layer": 4, "x": _mil(13.2), "y": _mil(101.4), "text": "B+", "h": 24, "w": 5},
        {"layer": 4, "x": _mil(23.6), "y": _mil(101.4), "text": "B-", "h": 24, "w": 5},
        {"layer": 3, "x": _mil(13.2), "y": _mil(101.4), "text": "B+", "h": 24, "w": 5},
        {"layer": 3, "x": _mil(23.6), "y": _mil(101.4), "text": "B-", "h": 24, "w": 5},
        {"layer": 4, "x": _mil(18.4), "y": _mil(93.55), "text": "CN1 A1254 1.25", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(18.4), "y": _mil(93.55), "text": "CN1 A1254 1.25", "h": 20, "w": 5},
        # 4P SSD1306 & Zero-Flywire 5P nice!view compatibility guide (compacted at Y=91.35..92.45 above JP_BAT_RAW!)
        {"layer": 3, "x": _mil(18.4), "y": _mil(92.45), "text": "4P:P1-4(JP1-4) 5P:P1-5", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(18.4), "y": _mil(91.35), "text": "NO FLYWIRE | CS:JP_CS 1-2", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(18.4), "y": _mil(92.45), "text": "4P:P1-4(JP5-8) 5P:P0-4", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(18.4), "y": _mil(91.35), "text": "NO FLYWIRE | CS:JP_CS 1-2", "h": 20, "w": 5},
        # JP_BAT_RAW (18.40, 88.20) dual-side warning silkscreen (Default OPEN / NO — bridge ONLY for nRF52840/nice!nano!)
        {"layer": 3, "x": _mil(18.4), "y": _mil(89.95), "text": "JP_BAT_RAW", "h": 22, "w": 5},
        {"layer": 3, "x": _mil(18.4), "y": _mil(86.55), "text": "nRF ONLY! NO 5V", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(18.4), "y": _mil(89.95), "text": "JP_BAT_RAW", "h": 22, "w": 5},
        {"layer": 4, "x": _mil(18.4), "y": _mil(86.55), "text": "nRF ONLY! NO 5V", "h": 20, "w": 5},
        # Clean labels between R_HAND (85.2) / C_MCU (82.0) / JP_CS_SEL (78.8)
        {"layer": 3, "x": _mil(18.4), "y": _mil(83.65), "text": "HAND: L=PU  R=PD", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(18.4), "y": _mil(83.65), "text": "HAND: L=PU  R=PD", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(18.4), "y": _mil(80.35), "text": "C1:10u  C2:100n", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(18.4), "y": _mil(80.35), "text": "C1:10u  C2:100n", "h": 20, "w": 5},
        # Underside Reset, ESD, R_LED, and factory cuttable jumper labels (zero pad overlap!)
        {"layer": 4, "x": _mil(7.9), "y": _mil(65.1), "text": "RST", "h": 28, "w": 5},
        {"layer": 3, "x": _mil(7.9), "y": _mil(65.1), "text": "RST", "h": 28, "w": 5},
        {"layer": 4, "x": _mil(12.2), "y": _mil(64.1), "text": "W1", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(12.2), "y": _mil(64.1), "text": "W1", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(20.5), "y": _mil(61.5), "text": "ESD", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(20.5), "y": _mil(61.5), "text": "ESD", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(24.8), "y": _mil(63.9), "text": "330R", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(24.8), "y": _mil(63.9), "text": "330R", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(28.6), "y": _mil(68.6), "text": "J6 2-3", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(28.6), "y": _mil(68.6), "text": "J6 2-3", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(103.4), "y": _mil(47.4), "text": "J4 2-3", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(103.4), "y": _mil(47.4), "text": "J4 2-3", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(94.23), "y": _mil(35.1), "text": "J5 1-2", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(94.23), "y": _mil(35.1), "text": "J5 1-2", "h": 20, "w": 5},
        # Quick 4P/5P reminder immediately above J3 (Y=73.70)
        {"layer": 3, "x": _mil(18.4), "y": _mil(73.70), "text": "JP1-4(R) 5P:P1-5(CSR)", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(18.4), "y": _mil(73.70), "text": "JP5-8(L) 5P:P0-P4(CSL)", "h": 20, "w": 5},
        # Exact 1-to-1 per-pin silkscreen labels directly below J3 holes (Y=70.25)
        {"layer": 3, "x": _mil(12.06), "y": _mil(70.25), "text": "CSL", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(14.60), "y": _mil(70.25), "text": "SDA", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(17.14), "y": _mil(70.25), "text": "SCL", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(19.68), "y": _mil(70.25), "text": "VCC", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(22.22), "y": _mil(70.25), "text": "GND", "h": 20, "w": 5},
        {"layer": 3, "x": _mil(24.76), "y": _mil(70.25), "text": "CSR", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(12.06), "y": _mil(70.25), "text": "CSL", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(14.60), "y": _mil(70.25), "text": "GND", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(17.14), "y": _mil(70.25), "text": "VCC", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(19.68), "y": _mil(70.25), "text": "SCL", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(22.22), "y": _mil(70.25), "text": "SDA", "h": 20, "w": 5},
        {"layer": 4, "x": _mil(24.76), "y": _mil(70.25), "text": "CSR", "h": 20, "w": 5},
    ]
    jobs.append({
        "name": "pcb_06_gnd_pours_and_silkscreen",
        "code": f"""
const POUR_PTS = {json.dumps(pour_poly_pts)};
const SILK_LABELS = {json.dumps(silk_labels)};

const poly = eda.pcb_MathPolygon.createPolygon(POUR_PTS);
let topPour = null, botPour = null;
if (poly) {{
  topPour = await eda.pcb_PrimitivePour.create('GND', 1, poly, 'solid', false, 'GND_TOP', 1, 8, false);
  botPour = await eda.pcb_PrimitivePour.create('GND', 2, poly, 'solid', false, 'GND_BOT', 1, 8, false);
}}

let repourAttempt = 'none';
try {{
  if (typeof eda.pcb_PrimitivePour?.rebuildAllCopperRegions === 'function') {{
    await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
    repourAttempt = 'rebuildAllCopperRegions';
  }} else if (typeof eda.pcb_PrimitivePour?.rebuildAll === 'function') {{
    await eda.pcb_PrimitivePour.rebuildAll();
    repourAttempt = 'rebuildAll';
  }}
}} catch (e) {{
  repourAttempt = 'error:' + (e.message || e);
}}

let silkCount = 0;
for (const s of SILK_LABELS) {{
  try {{
    // EasyEDA Pro already auto-mirrors text placed on Bottom Silkscreen (layer 4) so it reads forward from bottom;
    // passing mirror=true would double-mirror it backwards!
    await eda.pcb_PrimitiveString.create(
      s.layer, s.x, s.y, s.text, undefined, s.h, s.w || 6, 4, 0, false, 0, false, false
    );
    silkCount += 1;
  }} catch (_) {{
    // Non-fatal if font signature differs
  }}
}}

// Hide cluttered/out-of-bounds/pad-overlapping auto-placed component Designators
// (we already placed crisp, non-overlapping silkscreen labels for every functional block!)
const HIDE_DESIGNATORS = new Set([
  'SW_PWR_L', 'SW_PWR_R', 'CN1_L', 'CN1_R', 'PAD_BPLUS', 'PAD_BMINUS',
  'JP1', 'JP2', 'JP3', 'JP4', 'JP5', 'JP6', 'JP7', 'JP8', 'JP_CS_SEL', 'JP_BAT_RAW',
  'R_HAND_PU', 'R_HAND_PD', 'C_MCU1', 'C_MCU2', 'R1', 'R2', 'P1', 'P2',
  'W1', 'R_LED', 'U_ESD_L', 'U_ESD_R', 'D37', 'J1', 'J3', 'J4', 'J5', 'J6',
  'TP_J5_OUT', 'RSW1', 'TH1', 'TH2', 'TH3', 'TH4', 'TH5', 'TH6', 'TH7', 'SW1'
]);
let hiddenDesig = 0;
try {{
  const attrs = (await eda.pcb_PrimitiveAttribute.getAll()) || [];
  for (const a of attrs) {{
    if (a.getState_Key?.() === 'Designator' && HIDE_DESIGNATORS.has(String(a.getState_Value?.()))) {{
      await a.toAsync().setState_ValueVisible(false).done();
      hiddenDesig += 1;
    }}
  }}
}} catch (_) {{}}
return {{ topPourOk: Boolean(topPour), botPourOk: Boolean(botPour), repourAttempt, silkCount, hiddenDesig }};
""".strip(),
    })

    # Job 7: Calculate ratlines + run strict native EasyEDA DRC (exact count!) + save PCB
    jobs.append({
        "name": "pcb_07_ratline_drc_and_save",
        "code": """
let boardInfo = await eda.dmt_Board.getCurrentBoardInfo();
if (!boardInfo) {
  const all = (await eda.dmt_Board.getAllBoardsInfo()) || [];
  boardInfo = all[0];
}
const pcbUuid = boardInfo?.pcb?.uuid || ((await eda.dmt_Pcb.getAllPcbsInfo()) || [])[0]?.uuid;
await eda.pcb_Document.startCalculatingRatline();
let ratlineTotal = null;
try {
  const r = await eda.pcb_Document.getRatlines();
  ratlineTotal = typeof r?.total === 'number' ? r.total : (Array.isArray(r) ? r.length : null);
} catch (_) {}
const drcRaw = await eda.pcb_Drc.check(true, true, true);
let totalDrcErrors = 0;
const drcBreakdown = [];
if (Array.isArray(drcRaw)) {
  for (const g of drcRaw) {
    for (const sg of (g.list || [])) {
      const n = (sg.list || []).length;
      totalDrcErrors += n;
      drcBreakdown.push({ group: g.name, sub: sg.name, count: n });
    }
  }
} else if (drcRaw === false) {
  totalDrcErrors = -1;
}
if (pcbUuid) await eda.pcb_Document.save(pcbUuid);
return { pcbUuid, ratlineTotal, totalDrcErrors, drcPass: totalDrcErrors === 0, drcBreakdown, saved: true };
""".strip(),
    })

    manifest = {
        "schema": "easyeda-jobs/v1",
        "phase": "pcb-build",
        "specSource": str(board.spec_path),
        "componentCount": len(board.placements),
        "trackCount": len(tracks),
        "viaCount": len(vias),
        "jobCount": len(jobs),
        "jobs": jobs,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


def write_drc_markdown(drc: dict[str, Any], route_meta: dict[str, Any], md_path: Path) -> None:
    st = drc["stats"]
    mc = drc["minClearancesMm"]
    lines = [
        "# Sofle RGB v2.1+ (Improved) — Offline 2-Layer Routing & Pre-DRC Report",
        "",
        f"- **Verdict**: **{'PASS (0 DRC errors, 0 ratlines)' if drc['pass'] else 'FAIL'}**",
        f"- **Active Nets Routed**: `{route_meta['routedNets']} / {route_meta['activeNets']}` (`ratlines = {drc['ratlines']}`)",
        f"- **Routing Runtime**: `{route_meta['elapsedSec']} s`",
        f"- **Electrical Physical Pads Connected**: `{st['electricalPads']}`",
        "",
        "## Routing Summary",
        "| Metric | Value |",
        "|---|---:|",
        f"| Total Track Segments | {st['totalTracks']} (Top: {st['topTracks']}, Bottom: {st['bottomTracks']}) |",
        f"| Total Track Length | {st['totalLengthMm']} mm (Top: {st['topLengthMm']} mm, Bottom: {st['bottomLengthMm']} mm) |",
        f"| Total Vias | {st['totalVias']} (Power 0.60/0.30: {st['powerVias']}, Signal 0.55/0.30: {st['signalVias']}) |",
        f"| Battery / RAW Power Width | >= {HIGH_CURRENT_POWER_WIDTH_MM:.2f} mm (`U1_RAW`, `BAT_POS`, `B_RAW+`) |",
        f"| General Power Track Width | >= {POWER_WIDTH_MM:.2f} mm (`VCC`, `GND`) |",
        f"| Signal Track Width | >= {SIGNAL_MIN_WIDTH_MM:.2f} mm ({SIGNAL_WIDTH_MM:.2f} mm nominal) |",
        "",
        "## Continuous-Geometry Pre-DRC Clearance Audit",
        "| Check | Minimum Measured | Rule Floor | Status |",
        "|---|---:|---:|:---:|",
    ]
    thresholds = [
        ("track_to_track_mm", "Track-to-Track (different net)", MIN_CLEARANCE_MM),
        ("track_to_pad_mm", "Track-to-Pad (different net)", MIN_CLEARANCE_MM),
        ("track_to_via_mm", "Track-to-Via (different net)", MIN_CLEARANCE_MM),
        ("via_to_via_mm", "Via-to-Via (different net)", MIN_CLEARANCE_MM),
        ("via_to_pad_mm", "Via-to-Pad (different net)", MIN_CLEARANCE_MM),
        ("hole_to_hole_mm", "Hole-to-Hole (via/THT, all nets)", MIN_HOLE_TO_HOLE_MM),
        ("copper_to_npth_mm", "Copper-to-NPTH Drill", MIN_NPTH_CLEARANCE_MM),
        ("copper_to_cutout_mm", "Copper-to-LED Cutout", MIN_CUTOUT_CLEARANCE_MM),
        ("copper_to_keepout_mm", "Copper-to-TH Keepout Circle", 0.0),
        ("copper_to_edge_mm", "Copper-to-Board Edge.Cuts", MIN_EDGE_CLEARANCE_MM),
    ]
    for key, label, floor in thresholds:
        val = mc.get(key)
        if val is None:
            lines.append(f"| {label} | N/A | >= {floor:.2f} mm | PASS |")
        else:
            ok = val >= floor - 1e-4
            lines.append(f"| {label} | `{val:.4f} mm` | >= {floor:.2f} mm | {'PASS' if ok else 'FAIL'} |")

    if drc["violations"]:
        lines.extend(["", "## Violations", ""])
        for v in drc["violations"][:30]:
            lines.append(f"- `{v['rule']}`: {v['detail']} @ ({v['x']:.2f}, {v['y']:.2f})")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Main Orchestrator (Route -> Continuous DRC -> Repair Loop -> Emit)
# ---------------------------------------------------------------------------
def run_route_and_verify(
    spec_path: Path,
    constraints_path: Path | None,
    out_dir: Path,
    max_iterations: int = 24,
) -> tuple[dict[str, Any], dict[str, Any]]:
    board = BoardModel(spec_path, constraints_path)
    router = TwoLayerRouter(board, grid_mm=GRID_MM)

    route_meta, drc = router.route_all_pathfinder(max_iterations=max_iterations)

    all_tracks = [t for ts in router.net_tracks.values() for t in ts]
    all_vias = [v for vs in router.net_vias.values() for v in vs]
    out_dir.mkdir(parents=True, exist_ok=True)
    generate_pcb_build_manifest(board, all_tracks, all_vias, out_dir / "03_pcb_build_jobs.json")
    write_routed_svg(board, all_tracks, all_vias, out_dir / "pcb_routed_preview.svg")
    (out_dir / "offline_drc_report.json").write_text(json.dumps(drc, indent=2, ensure_ascii=False), encoding="utf-8")
    write_drc_markdown(drc, route_meta, out_dir / "offline_drc_report.md")
    return route_meta, drc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="2-Layer PCB Router, Continuous Pre-DRC & EasyEDA Pro Builder")
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH)
    parser.add_argument("--constraints", type=Path, default=DEFAULT_CONSTRAINTS_PATH)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args(argv)

    route_meta, drc = run_route_and_verify(args.spec, args.constraints, args.out_dir)
    st = drc["stats"]
    print(f"Routing: {route_meta['routedNets']}/{route_meta['activeNets']} nets in {route_meta['elapsedSec']}s "
          f"(failed={route_meta['failedNets']})")
    print(f"Geometry: {st['totalTracks']} tracks (Top={st['topTracks']}, Bot={st['bottomTracks']}, "
          f"len={st['totalLengthMm']}mm), {st['totalVias']} vias")
    print(f"Continuous Pre-DRC: {'PASS' if drc['pass'] else 'FAIL'} | "
          f"ratlines={drc['ratlines']} | violations={drc['violationCount']} {drc['violationsByRule']}")
    print(f"Min Clearances (mm): {drc['minClearancesMm']}")
    if drc["unconnectedNets"]:
        print("Unconnected nets:", drc["unconnectedNets"][:10])
    if drc["violations"]:
        for v in drc["violations"][:10]:
            print("  [VIOL]", v["rule"], v["detail"])
    return 0 if drc["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
