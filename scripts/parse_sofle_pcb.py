#!/usr/bin/env python3
"""Parse official Sofle RGB v2.1 KiCad PCB file into normalized CAD geometry JSON.

KiCad uses Y-down coordinates. This script converts to standard CAD Y-up coordinates
(x_cad = x_kicad - x_min, y_cad = y_max - y_kicad) and verifies which hand (left/right)
the KiCad PCB represents so downstream CAD modules have an unambiguous ground truth.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
KICAD_PATH = ROOT / "reference" / "SofleKeyboard.kicad_pcb"
OUT_JSON = ROOT / "reference" / "sofle_rgb_v21_geometry.json"


def parse_sexpr(text: str) -> list[Any]:
    """Iterative S-expression parser for KiCad .kicad_pcb files."""
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
        elif c in "()":
            tokens.append(c)
            i += 1
        elif c == '"':
            j = i + 1
            buf = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    break
                else:
                    buf.append(text[j])
                    j += 1
            tokens.append('"' + "".join(buf) + '"')
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in " \t\r\n()":
                j += 1
            tokens.append(text[i:j])
            i = j

    stack: list[list[Any]] = [[]]
    for tok in tokens:
        if tok == "(":
            new_list: list[Any] = []
            stack[-1].append(new_list)
            stack.append(new_list)
        elif tok == ")":
            stack.pop()
        else:
            if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
                stack[-1].append(tok[1:-1])
            else:
                stack[-1].append(tok)
    return stack[0][0]


def find_child(node: list[Any], tag: str) -> list[Any] | None:
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == tag:
            return item
    return None


def find_children(node: list[Any], tag: str) -> list[list[Any]]:
    return [item for item in node[1:] if isinstance(item, list) and item and item[0] == tag]


def arc_points_kicad(start: tuple[float, float], end: tuple[float, float], angle_deg: float) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    """KiCad v5 gr_arc stores (start = center, end = arc_start, angle = sweep_deg in Y-down)."""
    cx, cy = start
    sx, sy = end
    dx = sx - cx
    dy = sy - cy
    rad = math.radians(angle_deg)
    ex = cx + dx * math.cos(rad) - dy * math.sin(rad)
    ey = cy + dx * math.sin(rad) + dy * math.cos(rad)
    mid_rad = rad / 2.0
    mx = cx + dx * math.cos(mid_rad) - dy * math.sin(mid_rad)
    my = cy + dx * math.sin(mid_rad) + dy * math.cos(mid_rad)
    return (sx, sy), (mx, my), (ex, ey)


def extract_loops(segments: list[dict[str, Any]], tol: float = 0.1) -> list[list[dict[str, Any]]]:
    """Extract all closed loops from unordered line/arc segments."""
    remaining = [dict(s) for s in segments]
    loops: list[list[dict[str, Any]]] = []

    def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
        return math.hypot(a[0] - b[0], a[1] - b[1])

    while remaining:
        ordered = [remaining.pop(0)]
        while remaining:
            cur_end = tuple(ordered[-1]["end"])
            # Check if current loop already closed
            if len(ordered) >= 2 and dist(cur_end, tuple(ordered[0]["start"])) <= tol:
                break
            best_idx = -1
            best_rev = False
            best_d = 1e9
            for idx, seg in enumerate(remaining):
                d_start = dist(cur_end, tuple(seg["start"]))
                d_end = dist(cur_end, tuple(seg["end"]))
                if d_start < best_d:
                    best_d = d_start
                    best_idx = idx
                    best_rev = False
                if d_end < best_d:
                    best_d = d_end
                    best_idx = idx
                    best_rev = True
            if best_d > tol:
                print(f"  [warn] loop stopped with open gap={best_d:.4f} mm at {cur_end}, len={len(ordered)}")
                break
            seg = remaining.pop(best_idx)
            if best_rev:
                seg["start"], seg["end"] = seg["end"], seg["start"]
            ordered.append(seg)
        loops.append(ordered)
    return loops


def main() -> None:
    text = KICAD_PATH.read_text(encoding="utf-8")
    tree = parse_sexpr(text)

    # 1. Extract Edge.Cuts segments (in KiCad Y-down coordinates)
    raw_edges: list[dict[str, Any]] = []
    for item in tree[1:]:
        if not isinstance(item, list) or not item:
            continue
        tag = item[0]
        layer_node = find_child(item, "layer")
        if not layer_node or layer_node[1] != "Edge.Cuts":
            continue
        if tag == "gr_line":
            s = find_child(item, "start")
            e = find_child(item, "end")
            raw_edges.append({
                "type": "line",
                "start": [float(s[1]), float(s[2])],
                "end": [float(e[1]), float(e[2])],
            })
        elif tag == "gr_arc":
            s = find_child(item, "start")
            e = find_child(item, "end")
            a = find_child(item, "angle")
            mid = find_child(item, "mid")
            if mid is not None:
                # KiCad 6+ format
                raw_edges.append({
                    "type": "arc",
                    "start": [float(s[1]), float(s[2])],
                    "mid": [float(mid[1]), float(mid[2])],
                    "end": [float(e[1]), float(e[2])],
                })
            else:
                p0, pm, p1 = arc_points_kicad(
                    (float(s[1]), float(s[2])),
                    (float(e[1]), float(e[2])),
                    float(a[1]),
                )
                raw_edges.append({
                    "type": "arc",
                    "start": [p0[0], p0[1]],
                    "mid": [pm[0], pm[1]],
                    "end": [p1[0], p1[1]],
                })

    loops = extract_loops(raw_edges)
    print(f"Found {len(loops)} Edge.Cuts loop(s):")
    for idx, lp in enumerate(loops):
        lxs = [p for s in lp for p in (s["start"][0], s["end"][0])]
        lys = [p for s in lp for p in (s["start"][1], s["end"][1])]
        print(f"  loop {idx}: {len(lp)} segs, bbox=({max(lxs)-min(lxs):.2f} x {max(lys)-min(lys):.2f}) mm")
    # Pick the largest loop (outer PCB perimeter)
    def loop_span(lp: list[dict[str, Any]]) -> float:
        lxs = [p for s in lp for p in (s["start"][0], s["end"][0])]
        lys = [p for s in lp for p in (s["start"][1], s["end"][1])]
        return (max(lxs) - min(lxs)) * (max(lys) - min(lys))

    ordered_edges_kicad = max(loops, key=loop_span)

    # Compute exact Edge.Cuts bounding box (sampling arcs densely)
    xs: list[float] = []
    ys: list[float] = []
    for seg in ordered_edges_kicad:
        xs.extend([seg["start"][0], seg["end"][0]])
        ys.extend([seg["start"][1], seg["end"][1]])
        if seg["type"] == "arc":
            xs.append(seg["mid"][0])
            ys.append(seg["mid"][1])
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)

    def to_cad(pt: list[float] | tuple[float, float]) -> list[float]:
        # Flip Y from KiCad Y-down to CAD Y-up, origin at bottom-left of PCB bbox
        return [round(pt[0] - x_min, 4), round(y_max - pt[1], 4)]

    edges_cad: list[dict[str, Any]] = []
    for seg in ordered_edges_kicad:
        out_seg: dict[str, Any] = {
            "type": seg["type"],
            "start": to_cad(seg["start"]),
            "end": to_cad(seg["end"]),
        }
        if seg["type"] == "arc":
            out_seg["mid"] = to_cad(seg["mid"])
        edges_cad.append(out_seg)

    # 2. Extract footprints/modules
    footprints: list[dict[str, Any]] = []
    for item in tree[1:]:
        if not isinstance(item, list) or not item or item[0] not in ("module", "footprint"):
            continue
        fp_name = item[1]
        layer_node = find_child(item, "layer")
        layer = layer_node[1] if layer_node else ""
        at_node = find_child(item, "at")
        if not at_node:
            continue
        fx = float(at_node[1])
        fy = float(at_node[2])
        frot = float(at_node[3]) if len(at_node) > 3 else 0.0

        ref = ""
        val = ""
        for ft in find_children(item, "fp_text"):
            if len(ft) >= 3:
                if ft[1] == "reference":
                    ref = ft[2]
                elif ft[1] == "value":
                    val = ft[2]

        # Extract pad drills / positions for holes & pin headers
        pads = []
        for p in find_children(item, "pad"):
            p_at = find_child(p, "at")
            p_size = find_child(p, "size")
            p_drill = find_child(p, "drill")
            if p_at:
                pads.append({
                    "num": p[1],
                    "type": p[2],
                    "x": float(p_at[1]),
                    "y": float(p_at[2]),
                    "size": [float(p_size[1]), float(p_size[2])] if p_size else None,
                    "drill": float(p_drill[1]) if p_drill and p_drill[1] != "oval" else None,
                })

        cad_xy = to_cad((fx, fy))
        # KiCad angle is CCW in Y-down? Actually in KiCad 5, positive rotation is CCW on screen (Y-down),
        # which corresponds to +angle CW in Y-up OR wait: let's verify empirically from thumb keys!
        footprints.append({
            "ref": ref,
            "val": val,
            "footprint": fp_name,
            "layer": layer,
            "kicad_xy": [round(fx, 4), round(fy, 4)],
            "cad_xy": cad_xy,
            "kicad_rot": frot,
            "pad_count": len(pads),
            "pads": pads,
        })

    # Classify components
    switches = []
    encoders = []
    mounting_holes = []
    oled_headers = []
    controllers = []
    trrs_list = []
    resets = []
    leds = []
    other_summary = {}

    for fp in footprints:
        name_l = (fp["footprint"] + " " + fp["ref"] + " " + fp["val"]).lower()
        if "rotary" in name_l or "ec11" in name_l:
            encoders.append(fp)
        elif "mx" in name_l and ("kailh" in name_l or "switch" in name_l or fp["ref"].startswith("SW")):
            switches.append(fp)
        elif "hole_m2" in name_l or "m2_hole" in name_l or "mountinghole" in name_l:
            drills = [p["drill"] for p in fp["pads"] if p["drill"]]
            fp["drill_diameter"] = max(drills) if drills else None
            mounting_holes.append(fp)
        elif "promicro" in name_l or "micro" in name_l or "arduino" in name_l:
            controllers.append(fp)
        elif "oled" in name_l or "ssd1306" in name_l or ("pinheader_1x04" in name_l):
            oled_headers.append(fp)
        elif "trrs" in name_l or "pj320" in name_l or "mj-4pp-9" in name_l:
            trrs_list.append(fp)
        elif "reset" in name_l or "tact_switch" in name_l or "tvbp06" in name_l or "sw_push" in name_l:
            resets.append(fp)
        elif "sk6812" in name_l or "led" in name_l or fp["ref"].startswith("D_RGB"):
            leds.append(fp)
        else:
            other_summary[fp["footprint"]] = other_summary.get(fp["footprint"], 0) + 1

    # Determine which hand the KiCad PCB depicts:
    # If controller/OLED/encoder are on the RIGHT side (large X in CAD), it's the LEFT half!
    ctrl_x = controllers[0]["cad_xy"][0] if controllers else (encoders[0]["cad_xy"][0] if encoders else 0.0)
    pcb_w = round(x_max - x_min, 4)
    pcb_h = round(y_max - y_min, 4)
    hand = "left" if ctrl_x > pcb_w / 2.0 else "right"

    # Compute pad world bounding box in CAD coords for controller & OLED
    def footprint_pad_bbox_cad(fp: dict[str, Any]) -> dict[str, Any]:
        # In KiCad, local pad (px, py) is rotated by kicad_rot (CCW in Y-up? Wait: KiCad Y-down rotates
        # x' = x*cos(a) + y*sin(a), y' = -x*sin(a) + y*cos(a) for positive angle a in KiCad!)
        a = math.radians(fp["kicad_rot"])
        kx0, ky0 = fp["kicad_xy"]
        pts = []
        for p in fp["pads"]:
            px, py = p["x"], p["y"]
            wx = kx0 + px * math.cos(a) + py * math.sin(a)
            wy = ky0 - px * math.sin(a) + py * math.cos(a)
            pts.append(to_cad((wx, wy)))
        if not pts:
            return {}
        pxs = [pt[0] for pt in pts]
        pys = [pt[1] for pt in pts]
        return {
            "xmin": round(min(pxs), 4),
            "xmax": round(max(pxs), 4),
            "ymin": round(min(pys), 4),
            "ymax": round(max(pys), 4),
            "cx": round((min(pxs) + max(pxs)) / 2.0, 4),
            "cy": round((min(pys) + max(pys)) / 2.0, 4),
            "w": round(max(pxs) - min(pxs), 4),
            "h": round(max(pys) - min(pys), 4),
        }

    # Compute CAD CCW rotation angle for switches:
    # In KiCad Y-down, local (1, 0) rotated by kicad_rot maps to (cos(a), -sin(a)) in KiCad Y-down,
    # which in CAD Y-up (y_cad = y_max - y_kicad) is (cos(a), +sin(a)) -> EXACTLY +kicad_rot CCW in CAD Y-up!
    for s in switches:
        # Normalize to [-90, 90) mod 90 or full [0, 360)
        rot_cad = s["kicad_rot"] % 360.0
        s["cad_rot_deg"] = rot_cad
        # Check pad bbox too for verification
        s["pad_bbox_cad"] = footprint_pad_bbox_cad(s)

    for group in (controllers, oled_headers, encoders, trrs_list, resets):
        for fp in group:
            fp["pad_bbox_cad"] = footprint_pad_bbox_cad(fp)

    def slim(fp: dict[str, Any]) -> dict[str, Any]:
        d = {
            "ref": fp["ref"],
            "val": fp["val"],
            "footprint": fp["footprint"],
            "layer": fp["layer"],
            "cad_xy": fp["cad_xy"],
            "kicad_rot": fp["kicad_rot"],
        }
        if "cad_rot_deg" in fp:
            d["cad_rot_deg"] = fp["cad_rot_deg"]
        if "drill_diameter" in fp:
            d["drill_diameter"] = fp["drill_diameter"]
        if "pad_bbox_cad" in fp:
            d["pad_bbox_cad"] = fp["pad_bbox_cad"]
        return d

    result = {
        "source": "josefadamcik/SofleKeyboard Sofle_RGB/PCB/SofleKeyboard.kicad_pcb",
        "hand": hand,
        "pcb_bbox_mm": {"width": pcb_w, "height": pcb_h},
        "edge_cuts_cad": edges_cad,
        "switches": [slim(s) for s in sorted(switches, key=lambda s: (s["cad_xy"][0], s["cad_xy"][1]))],
        "encoders": [slim(e) for e in encoders],
        "mounting_holes": [slim(h) for h in sorted(mounting_holes, key=lambda h: (h["cad_xy"][0], h["cad_xy"][1]))],
        "controllers": [slim(c) for c in controllers],
        "oled_headers": [slim(o) for o in oled_headers],
        "trrs": [slim(t) for t in trrs_list],
        "resets": [slim(r) for r in resets],
        "leds_count": len(leds),
        "other_footprints": other_summary,
    }

    OUT_JSON.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Parsed Sofle RGB v2.1 PCB ({hand} half): {pcb_w} x {pcb_h} mm")
    print(f"  Edge.Cuts segments: {len(edges_cad)}")
    print(f"  Switches: {len(switches)}")
    print(f"  Encoders: {len(encoders)} -> {[e['cad_xy'] for e in encoders]}")
    print(f"  Mounting holes: {len(mounting_holes)}")
    for h in result["mounting_holes"]:
        print(f"    {h['ref']} ({h['footprint']}): xy={h['cad_xy']}, drill={h.get('drill_diameter')}")
    print(f"  Controllers: {len(controllers)}")
    for c in result["controllers"]:
        print(f"    {c['ref']} ({c['footprint']}): xy={c['cad_xy']}, rot={c['kicad_rot']}, bbox={c['pad_bbox_cad']}")
    print(f"  OLED headers: {len(oled_headers)}")
    for o in result["oled_headers"]:
        print(f"    {o['ref']} ({o['footprint']}): xy={o['cad_xy']}, rot={o['kicad_rot']}, bbox={o['pad_bbox_cad']}")
    print(f"  TRRS: {len(trrs_list)}")
    for t in result["trrs"]:
        print(f"    {t['ref']} ({t['footprint']}): xy={t['cad_xy']}, rot={t['kicad_rot']}, bbox={t['pad_bbox_cad']}")
    print(f"  Resets: {len(resets)}")
    for r in result["resets"]:
        print(f"    {r['ref']} ({r['footprint']}): xy={r['cad_xy']}, rot={r['kicad_rot']}, bbox={r['pad_bbox_cad']}")
    print(f"  LEDs: {len(leds)}")
    print(f"  Other footprints: {other_summary}")
    print("\nThumb/rotated switches:")
    for s in result["switches"]:
        if abs(s["kicad_rot"]) > 0.01:
            print(f"    {s['ref']}: xy={s['cad_xy']}, kicad_rot={s['kicad_rot']}")


if __name__ == "__main__":
    main()
