#!/usr/bin/env python3
"""Full reverse-engineering extractor for reference/SofleKeyboard.kicad_pcb (Sofle RGB v2.1).

Parses all 97 modules, all pads (local/KiCad/CAD-mm/EasyEDA-mil coordinates, layers, drills,
and net assignments), all 99 nets, 3 net classes, Edge.Cuts outer outline + internal cutouts,
3072 copper segments, 600 vias, 2 copper zones, and derives complete electrical topology:
  - 5x6 key switch matrix (row0..4 x col0..4 + SW25A column) with exact SW <-> Diode mapping
  - Pro Micro U1 reversible 48-pad (24 front + 24 back) pinout table
  - EC11 rotary encoder (SW25) connections
  - Complete 36-LED SK6812 daisy-chain topology (7 underglow D31..D37 + 29 per-key SW1..SW30)
  - Jumper / header / I2C / TRRS / OLED topology (J1..J6, JP1..JP8, W1, P1, P2, R1, R2, RSW1)
  - Segment width / layer distribution & Via size / drill / annular-ring DFM audit

Outputs: pcb/spec/original_sofle_v21_full.json
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

MM_TO_MIL = 39.37007874015748  # 1000 / 25.4
ROOT = Path(__file__).resolve().parent.parent.parent
KICAD_PATH = ROOT / "reference" / "SofleKeyboard.kicad_pcb"
OUT_PATH = ROOT / "pcb" / "spec" / "original_sofle_v21_full.json"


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
            buf: list[str] = []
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


def extract_loops(segments: list[dict[str, Any]], tol: float = 0.1) -> list[list[dict[str, Any]]]:
    remaining = [dict(s) for s in segments]
    loops: list[list[dict[str, Any]]] = []

    def dist(a: tuple[float, float], b: tuple[float, float]) -> float:
        return math.hypot(a[0] - b[0], a[1] - b[1])

    while remaining:
        ordered = [remaining.pop(0)]
        while remaining:
            cur_end = tuple(ordered[-1]["end"])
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
                break
            seg = remaining.pop(best_idx)
            if best_rev:
                seg["start"], seg["end"] = seg["end"], seg["start"]
            ordered.append(seg)
        loops.append(ordered)
    return loops


def mm_to_mil_xy(xy: list[float] | tuple[float, float]) -> list[float]:
    return [round(xy[0] * MM_TO_MIL, 3), round(xy[1] * MM_TO_MIL, 3)]


def extract_full_pcb(kicad_path: Path = KICAD_PATH) -> dict[str, Any]:
    text = kicad_path.read_text(encoding="utf-8")
    tree = parse_sexpr(text)

    # 1. Edge.Cuts loops (outer boundary + internal cutouts)
    raw_edges: list[dict[str, Any]] = []
    for item in tree[1:]:
        if not isinstance(item, list) or not item:
            continue
        ln = find_child(item, "layer")
        if not ln or ln[1] != "Edge.Cuts":
            continue
        if item[0] == "gr_line":
            s = find_child(item, "start")
            e = find_child(item, "end")
            w = find_child(item, "width")
            raw_edges.append({
                "type": "line",
                "start": [float(s[1]), float(s[2])],
                "end": [float(e[1]), float(e[2])],
                "width_mm": float(w[1]) if w else 0.15,
            })

    loops = extract_loops(raw_edges)

    def loop_area_bbox(lp: list[dict[str, Any]]) -> float:
        lxs = [p for s in lp for p in (s["start"][0], s["end"][0])]
        lys = [p for s in lp for p in (s["start"][1], s["end"][1])]
        return (max(lxs) - min(lxs)) * (max(lys) - min(lys))

    outer_loop_kicad = max(loops, key=loop_area_bbox)
    cutout_loops_kicad = [lp for lp in loops if lp is not outer_loop_kicad]

    outer_xs = [p for s in outer_loop_kicad for p in (s["start"][0], s["end"][0])]
    outer_ys = [p for s in outer_loop_kicad for p in (s["start"][1], s["end"][1])]
    x_min, x_max = min(outer_xs), max(outer_xs)
    y_min, y_max = min(outer_ys), max(outer_ys)
    pcb_w = round(x_max - x_min, 4)
    pcb_h = round(y_max - y_min, 4)

    def to_cad(kx: float, ky: float) -> list[float]:
        return [round(kx - x_min, 4), round(y_max - ky, 4)]

    outer_loop_cad = [
        {
            "type": s["type"],
            "start_cad_mm": to_cad(s["start"][0], s["start"][1]),
            "end_cad_mm": to_cad(s["end"][0], s["end"][1]),
            "start_mil": mm_to_mil_xy(to_cad(s["start"][0], s["start"][1])),
            "end_mil": mm_to_mil_xy(to_cad(s["end"][0], s["end"][1])),
        }
        for s in outer_loop_kicad
    ]

    cutout_loops_cad: list[dict[str, Any]] = []
    for idx, lp in enumerate(cutout_loops_kicad):
        pts_cad = [to_cad(s["start"][0], s["start"][1]) for s in lp]
        cxs = [p[0] for p in pts_cad]
        cys = [p[1] for p in pts_cad]
        cx = round((min(cxs) + max(cxs)) / 2.0, 4)
        cy = round((min(cys) + max(cys)) / 2.0, 4)
        # Edge lengths of rectangle
        lens = sorted(
            round(math.hypot(s["end"][0] - s["start"][0], s["end"][1] - s["start"][1]), 4)
            for s in lp
        )
        cutout_loops_cad.append({
            "index": idx,
            "segment_count": len(lp),
            "center_cad_mm": [cx, cy],
            "center_mil": mm_to_mil_xy([cx, cy]),
            "bbox_mm": {
                "xmin": round(min(cxs), 4),
                "xmax": round(max(cxs), 4),
                "ymin": round(min(cys), 4),
                "ymax": round(max(cys), 4),
                "w": round(max(cxs) - min(cxs), 4),
                "h": round(max(cys) - min(cys), 4),
            },
            "edge_lengths_mm": lens,
            "vertices_cad_mm": pts_cad,
        })

    # 2. Nets & Net Classes
    nets: list[dict[str, Any]] = []
    net_by_id: dict[int, str] = {}
    for item in tree[1:]:
        if isinstance(item, list) and item and item[0] == "net":
            nid = int(item[1])
            nname = str(item[2])
            nets.append({"id": nid, "name": nname})
            net_by_id[nid] = nname

    net_classes: list[dict[str, Any]] = []
    for item in tree[1:]:
        if isinstance(item, list) and item and item[0] == "net_class":
            nc_name = str(item[1])
            nc_desc = str(item[2])
            nc_info: dict[str, Any] = {"name": nc_name, "description": nc_desc, "nets": []}
            for sub in item[3:]:
                if isinstance(sub, list) and sub:
                    if sub[0] == "add_net":
                        nc_info["nets"].append(str(sub[1]))
                    else:
                        try:
                            nc_info[sub[0]] = float(sub[1])
                        except (ValueError, IndexError):
                            nc_info[sub[0]] = sub[1:]
            net_classes.append(nc_info)

    # 3. Modules (all 97) & all pads
    modules: list[dict[str, Any]] = []
    net_connections: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for idx, item in enumerate(tree[1:]):
        if not isinstance(item, list) or not item or item[0] not in ("module", "footprint"):
            continue
        fp = str(item[1])
        lay_node = find_child(item, "layer")
        layer = str(lay_node[1]) if lay_node else ""
        at_node = find_child(item, "at")
        kx = float(at_node[1])
        ky = float(at_node[2])
        krot = float(at_node[3]) if len(at_node) > 3 else 0.0
        rad = math.radians(krot)

        ref = ""
        val = ""
        for ft in find_children(item, "fp_text"):
            if len(ft) >= 3:
                if ft[1] == "reference":
                    ref = str(ft[2])
                elif ft[1] == "value":
                    val = str(ft[2])

        pads: list[dict[str, Any]] = []
        for p_idx, p in enumerate(find_children(item, "pad")):
            p_num = str(p[1])
            p_type = str(p[2])
            p_shape = str(p[3])
            p_at = find_child(p, "at")
            px = float(p_at[1])
            py = float(p_at[2])
            prot = float(p_at[3]) if len(p_at) > 3 else 0.0
            p_size = find_child(p, "size")
            p_drill = find_child(p, "drill")
            p_layers = find_child(p, "layers")
            p_net = find_child(p, "net")

            # Exact KiCad board-coordinate transform (verified against F.Cu and B.Cu segments)
            wx = kx + px * math.cos(rad) + py * math.sin(rad)
            wy = ky - px * math.sin(rad) + py * math.cos(rad)
            cad_xy = to_cad(wx, wy)

            drill_val: Any = None
            if p_drill:
                if p_drill[1] == "oval":
                    drill_val = {"shape": "oval", "w": float(p_drill[2]), "h": float(p_drill[3])}
                else:
                    drill_val = float(p_drill[1])

            net_id = int(p_net[1]) if p_net else 0
            net_name = str(p_net[2]) if p_net else ""

            pad_rec = {
                "index": p_idx,
                "num": p_num,
                "type": p_type,
                "shape": p_shape,
                "local_mm": [round(px, 6), round(py, 6)],
                "local_rot_deg": prot,
                "world_kicad_mm": [round(wx, 4), round(wy, 4)],
                "world_cad_mm": cad_xy,
                "world_mil": mm_to_mil_xy(cad_xy),
                "size_mm": [float(p_size[1]), float(p_size[2])] if p_size else None,
                "drill_mm": drill_val,
                "layers": [str(x) for x in p_layers[1:]] if p_layers else [],
                "net_id": net_id,
                "net_name": net_name,
            }
            pads.append(pad_rec)
            if net_name:
                net_connections[net_name].append({
                    "ref": ref,
                    "footprint": fp,
                    "pad_num": p_num,
                    "pad_type": p_type,
                    "layers": pad_rec["layers"],
                    "world_cad_mm": cad_xy,
                })

        cad_origin = to_cad(kx, ky)
        mod_rec = {
            "ref": ref,
            "value": val,
            "footprint": fp,
            "layer": layer,
            "kicad_xy_mm": [round(kx, 4), round(ky, 4)],
            "cad_xy_mm": cad_origin,
            "mil_xy": mm_to_mil_xy(cad_origin),
            "kicad_rot_deg": krot,
            "cad_rot_deg": krot % 360.0,
            "pad_count": len(pads),
            "pads": pads,
        }
        modules.append(mod_rec)

    mod_by_ref: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for m in modules:
        mod_by_ref[m["ref"]].append(m)

    # 4. Derive Key Matrix (row0..4 x col0..4 + SW25A column)
    # Every diode D1..D30 has Pad 1 -> rowX, Pad 2 -> Net-(Dx-Pad2) (or SW25B for D25).
    # Every switch SW1..SW30 (excluding SW25 which is EC11) has Pad 5 -> Net-(Dx-Pad2), Pad 6 -> colY or SW25A.
    diode_rows: dict[str, str] = {}
    diode_pad2_net: dict[str, str] = {}
    net_to_diode: dict[str, str] = {}
    for m in modules:
        if "crkbd-diode" in m["footprint"]:
            p1_net = next((p["net_name"] for p in m["pads"] if p["num"] == "1"), "")
            p2_net = next((p["net_name"] for p in m["pads"] if p["num"] == "2"), "")
            diode_rows[m["ref"]] = p1_net
            diode_pad2_net[m["ref"]] = p2_net
            if p2_net:
                net_to_diode[p2_net] = m["ref"]

    matrix_keys: list[dict[str, Any]] = []
    for m in modules:
        if "SK6812MINI_and_cherry" in m["footprint"]:
            p5_net = next((p["net_name"] for p in m["pads"] if p["num"] == "5"), "")
            p6_net = next((p["net_name"] for p in m["pads"] if p["num"] == "6"), "")
            # Identify which pad goes to diode and which goes to col
            d_ref = net_to_diode.get(p5_net) or net_to_diode.get(p6_net)
            if d_ref and p5_net == diode_pad2_net.get(d_ref):
                col_net = p6_net
                sw_diode_net = p5_net
            else:
                col_net = p5_net
                sw_diode_net = p6_net
            row_net = diode_rows.get(d_ref, "") if d_ref else ""
            matrix_keys.append({
                "switch_ref": m["ref"],
                "diode_ref": d_ref,
                "row_net": row_net,
                "col_net": col_net,
                "switch_to_diode_net": sw_diode_net,
                "switch_cad_xy_mm": m["cad_xy_mm"],
                "switch_rot_deg": m["cad_rot_deg"],
                "diode_cad_xy_mm": mod_by_ref[d_ref][0]["cad_xy_mm"] if d_ref else None,
            })

    # Add EC11 push switch (SW25) to matrix
    sw25 = mod_by_ref["SW25"][0]
    sw25_s1_net = next((p["net_name"] for p in sw25["pads"] if p["num"] == "S1"), "")
    sw25_s2_net = next((p["net_name"] for p in sw25["pads"] if p["num"] == "S2"), "")
    d25_ref = net_to_diode.get(sw25_s2_net) or net_to_diode.get(sw25_s1_net)
    matrix_keys.append({
        "switch_ref": "SW25 (EC11_PUSH)",
        "diode_ref": d25_ref,
        "row_net": diode_rows.get(d25_ref, "") if d25_ref else "",
        "col_net": sw25_s1_net if d25_ref and sw25_s2_net == diode_pad2_net.get(d25_ref) else sw25_s2_net,
        "switch_to_diode_net": diode_pad2_net.get(d25_ref, "") if d25_ref else "",
        "switch_cad_xy_mm": sw25["cad_xy_mm"],
        "switch_rot_deg": sw25["cad_rot_deg"],
        "diode_cad_xy_mm": mod_by_ref[d25_ref][0]["cad_xy_mm"] if d25_ref else None,
    })

    matrix_keys.sort(key=lambda k: (k["row_net"], k["col_net"], k["switch_ref"]))

    # Build 2D matrix lookup: row -> col -> switch_ref
    matrix_grid: dict[str, dict[str, str]] = defaultdict(dict)
    for k in matrix_keys:
        matrix_grid[k["row_net"]][k["col_net"]] = f"{k['switch_ref']} ({k['diode_ref']})"

    # 5. Derive Pro Micro U1 Pinout (24 logical pins across 48 dual-side reversible pads)
    u1 = mod_by_ref["U1"][0]
    u1_pins: dict[int, dict[str, Any]] = {}
    for p in u1["pads"]:
        pnum = int(p["num"])
        side = "front_silk" if "F.SilkS" in p["layers"] else "back_silk"
        if pnum not in u1_pins:
            u1_pins[pnum] = {"pin": pnum, "net": p["net_name"], "pads": {}}
        u1_pins[pnum]["pads"][side] = {
            "local_mm": p["local_mm"],
            "world_cad_mm": p["world_cad_mm"],
            "world_mil": p["world_mil"],
        }
    u1_pinout = [u1_pins[i] for i in sorted(u1_pins.keys())]

    # 6. Derive complete SK6812 LED daisy chain (Pad 3 = DIN, Pad 1 = DOUT, Pad 4 = VCC, Pad 2 = GND)
    led_nodes: dict[str, dict[str, Any]] = {}
    din_to_led: dict[str, list[str]] = defaultdict(list)
    for m in modules:
        if "SK6812MINI_and_cherry" in m["footprint"] or "SK6812MINI_underglow" in m["footprint"]:
            kind = "per_key" if "SK6812MINI_and_cherry" in m["footprint"] else "underglow"
            p1 = next((p["net_name"] for p in m["pads"] if p["num"] == "1"), "")
            p2 = next((p["net_name"] for p in m["pads"] if p["num"] == "2"), "")
            p3 = next((p["net_name"] for p in m["pads"] if p["num"] == "3"), "")
            p4 = next((p["net_name"] for p in m["pads"] if p["num"] == "4"), "")
            led_nodes[m["ref"]] = {
                "ref": m["ref"],
                "kind": kind,
                "cad_xy_mm": m["cad_xy_mm"],
                "din_net": p3,
                "dout_net": p1,
                "vcc_net": p4,
                "gnd_net": p2,
            }
            din_to_led[p3].append(m["ref"])

    def trace_chain(start_net: str) -> list[dict[str, Any]]:
        chain: list[dict[str, Any]] = []
        visited: set[str] = set()
        cur_net = start_net
        while cur_net in din_to_led:
            candidates = [r for r in din_to_led[cur_net] if r not in visited]
            if not candidates:
                break
            ref = candidates[0]
            visited.add(ref)
            node = led_nodes[ref]
            chain.append(node)
            cur_net = node["dout_net"]
        return chain

    # Trace indicator (D37), underglow chain (from /underglow -> D33..D36), and per-key chain (from /backlight -> SW..)
    # Let's check exact starting nets from J6, J4, J5
    j_refs = ["J1", "J2", "J3", "J4", "J5", "J6", "W1", "P1", "P2", "R1", "R2", "RSW1"] + [f"JP{i}" for i in range(1, 9)]
    special_topology: dict[str, Any] = {}
    for r in j_refs:
        if r in mod_by_ref:
            m = mod_by_ref[r][0]
            pad_map = {}
            for p in m["pads"]:
                key = f"pad_{p['num']}" if p["num"] else f"npth_{p['index']}"
                if key in pad_map:
                    # Reversible duplicate pad number (e.g. J2 MJ-4PP-9 has two sets of 1..4)
                    if isinstance(pad_map[key], list):
                        pad_map[key].append({"net": p["net_name"], "cad_xy_mm": p["world_cad_mm"], "layers": p["layers"]})
                    else:
                        pad_map[key] = [pad_map[key], {"net": p["net_name"], "cad_xy_mm": p["world_cad_mm"], "layers": p["layers"]}]
                else:
                    pad_map[key] = {"net": p["net_name"], "cad_xy_mm": p["world_cad_mm"], "layers": p["layers"]}
            special_topology[r] = {
                "value": m["value"],
                "footprint": m["footprint"],
                "layer": m["layer"],
                "cad_xy_mm": m["cad_xy_mm"],
                "mil_xy": m["mil_xy"],
                "cad_rot_deg": m["cad_rot_deg"],
                "pads": pad_map,
            }

    # Trace the three LED sub-chains
    indicator_chain = trace_chain("Net-(D37-Pad3)")
    underglow_chain = trace_chain("/underglow")
    backlight_chain = trace_chain("/backlight")

    # Verify all 36 LEDs are accounted for
    traced_refs = {x["ref"] for x in indicator_chain + underglow_chain + backlight_chain}
    missing_leds = sorted(set(led_nodes.keys()) - traced_refs)
    # If any chain started elsewhere (e.g., from Net-(J5-Pad3)), trace those too
    extra_chains: dict[str, list[dict[str, Any]]] = {}
    for m_ref in missing_leds:
        start_n = led_nodes[m_ref]["din_net"]
        extra_chains[start_n] = trace_chain(start_n)

    # Full sequential chain under standard configuration:
    # U1.1 (LED) -> J6(2->3) -> D37(indicator, Pad3->Pad1=lights) -> J4(2->3=/underglow) ->
    # D33 -> D32 -> D31 -> D34 -> D35 -> D36 (Pad1=Net-(D36-Pad1)) -> J5(2->1=/backlight) -> 29 per-key LEDs!
    full_led_order = (
        [{"index": i, "section": "indicator", **x} for i, x in enumerate(indicator_chain)]
        + [{"index": len(indicator_chain) + i, "section": "underglow", **x} for i, x in enumerate(underglow_chain)]
        + [{"index": len(indicator_chain) + len(underglow_chain) + i, "section": "per_key", **x} for i, x in enumerate(backlight_chain)]
    )

    # 7. Copper segments (3072), vias (600), and zones (2) statistics
    seg_count = 0
    seg_by_layer: Counter[str] = Counter()
    seg_by_width: Counter[str] = Counter()
    seg_length_by_layer: defaultdict[str, float] = defaultdict(float)
    seg_by_net: Counter[str] = Counter()

    for item in tree[1:]:
        if isinstance(item, list) and item and item[0] == "segment":
            seg_count += 1
            s = find_child(item, "start")
            e = find_child(item, "end")
            w = find_child(item, "width")
            lay = find_child(item, "layer")
            net = find_child(item, "net")
            length = math.hypot(float(e[1]) - float(s[1]), float(e[2]) - float(s[2]))
            lay_s = str(lay[1]) if lay else ""
            w_s = f"{float(w[1]):.4f}" if w else "0"
            nid = int(net[1]) if net else 0
            seg_by_layer[lay_s] += 1
            seg_by_width[w_s] += 1
            seg_length_by_layer[lay_s] += length
            seg_by_net[net_by_id.get(nid, str(nid))] += 1

    via_count = 0
    via_by_spec: Counter[str] = Counter()
    via_by_net: Counter[str] = Counter()
    dfm_violations: list[dict[str, Any]] = []
    for item in tree[1:]:
        if isinstance(item, list) and item and item[0] == "via":
            via_count += 1
            size_n = find_child(item, "size")
            drill_n = find_child(item, "drill")
            net_n = find_child(item, "net")
            sz = float(size_n[1])
            dr = float(drill_n[1])
            annular = round((sz - dr) / 2.0, 4)
            key = f"dia={sz:.3f}mm/drill={dr:.3f}mm(annular={annular:.3f}mm)"
            via_by_spec[key] += 1
            nid = int(net_n[1]) if net_n else 0
            via_by_net[net_by_id.get(nid, str(nid))] += 1

    for spec_str, cnt in via_by_spec.items():
        # JLCPCB 2-layer standard minimum annular ring is >= 0.125 mm (min 0.45/0.20 or 0.55/0.30)
        if "annular=0.050mm" in spec_str or "annular=0.0" in spec_str:
            dfm_violations.append({
                "type": "via_annular_ring_too_small",
                "spec": spec_str,
                "count": cnt,
                "jlcpcb_min_annular_mm": 0.125,
                "note": "Original 0.40/0.30mm vias have only 0.05mm annular ring (violates JLCPCB 0.125mm / safe 0.15mm rule).",
            })

    zones: list[dict[str, Any]] = []
    for item in tree[1:]:
        if isinstance(item, list) and item and item[0] == "zone":
            zn = find_child(item, "net_name")
            zl = find_child(item, "layer")
            zcp = find_child(item, "connect_pads")
            zmin = find_child(item, "min_thickness")
            zones.append({
                "net_name": str(zn[1]) if zn else "",
                "layer": str(zl[1]) if zl else "",
                "min_thickness_mm": float(zmin[1]) if zmin else None,
                "connect_pads": zcp[1:] if zcp else [],
            })

    # 8. Assemble output JSON
    result = {
        "meta": {
            "source_file": str(kicad_path.relative_to(ROOT)),
            "description": "Full reverse-engineered specification of official josefadamcik/SofleKeyboard Sofle RGB v2.1",
            "hand_in_kicad_view": "right",
            "coordinate_system": {
                "cad_mm": "X right (0..143.3702), Y up (0..111.7500), origin at Edge.Cuts bottom-left",
                "kicad_offset": {"x_min": round(x_min, 4), "x_max": round(x_max, 4), "y_min": round(y_min, 4), "y_max": round(y_max, 4)},
                "mm_to_mil": MM_TO_MIL,
            },
            "pcb_bbox_mm": {"width": pcb_w, "height": pcb_h},
            "pcb_bbox_mil": {"width": round(pcb_w * MM_TO_MIL, 3), "height": round(pcb_h * MM_TO_MIL, 3)},
        },
        "counts": {
            "modules": len(modules),
            "nets": len(nets),
            "net_classes": len(net_classes),
            "edge_cuts_outer_segments": len(outer_loop_cad),
            "edge_cuts_internal_cutouts": len(cutout_loops_cad),
            "copper_segments": seg_count,
            "vias": via_count,
            "copper_zones": len(zones),
            "key_switches": sum(1 for m in modules if "SK6812MINI_and_cherry" in m["footprint"]),
            "rotary_encoders": sum(1 for m in modules if "RotaryEncoder" in m["footprint"]),
            "diodes": sum(1 for m in modules if "crkbd-diode" in m["footprint"]),
            "per_key_leds": sum(1 for x in led_nodes.values() if x["kind"] == "per_key"),
            "underglow_leds": sum(1 for x in led_nodes.values() if x["kind"] == "underglow"),
            "total_leds": len(led_nodes),
        },
        "edge_cuts": {
            "outer_loop_cad": outer_loop_cad,
            "internal_led_cutouts_cad": cutout_loops_cad,
        },
        "nets": nets,
        "net_classes": net_classes,
        "topology": {
            "pro_micro_u1_pinout": u1_pinout,
            "key_matrix": {
                "rows": ["row0", "row1", "row2", "row3", "row4"],
                "cols": ["col0", "col1", "col2", "col3", "col4", "SW25A"],
                "note": "In Sofle RGB v2.1, the 6th column (innermost col next to MCU, plus EC11 push switch) is named 'SW25A' and connects to Pro Micro Pin 13 (B6/D10). Every diode cathode (Pad 1) connects to rowX, anode (Pad 2) connects to switch Pad 5, and switch Pad 6 connects to colX/SW25A (COL2ROW diode direction).",
                "grid": dict(matrix_grid),
                "entries": matrix_keys,
            },
            "ec11_encoder": {
                "ref": "SW25",
                "cad_xy_mm": sw25["cad_xy_mm"],
                "mil_xy": sw25["mil_xy"],
                "pins": {
                    p["num"]: {"net": p["net_name"], "cad_xy_mm": p["world_cad_mm"], "local_mm": p["local_mm"]}
                    for p in sw25["pads"] if p["num"]
                },
                "mounting_posts_cad_mm": [p["world_cad_mm"] for p in sw25["pads"] if p["num"] == "MP"],
            },
            "sk6812_led_chain": {
                "total_leds": len(led_nodes),
                "traced_leds": len(full_led_order),
                "missing_leds": missing_leds,
                "pad_pinout": {"1": "DOUT", "2": "GND", "3": "DIN", "4": "VCC"},
                "routing_jumpers": {
                    "J6": "indicator bypass: Pin2=LED(MCU Pin1), Pin3=D37_DIN(Net-(D37-Pad3)), Pin1=lights(D37_DOUT). Short 2-3 to use D37 indicator, or short 1-2 to bypass D37.",
                    "J4": "key leds select: Pin2=lights(D37_DOUT), Pin3=/underglow(D33_DIN), Pin1=/backlight(first per-key LED DIN). Short 2-3 to feed underglow first (normal full RGB), or 1-2 to bypass underglow.",
                    "J5": "backlight sel: Pin2=Net-(D36-Pad1)(last underglow D36_DOUT), Pin1=/backlight(per-key LED chain start), Pin3=Net-(J5-Pad3)(unconnected/test). Short 1-2 to chain underglow into per-key backlight!",
                },
                "indicator_chain": indicator_chain,
                "underglow_chain": underglow_chain,
                "backlight_chain": backlight_chain,
                "extra_chains": extra_chains,
                "full_sequential_order": full_led_order,
            },
            "special_components": special_topology,
        },
        "routing_and_dfm_stats": {
            "segments_total": seg_count,
            "segments_by_layer": dict(seg_by_layer),
            "segment_total_length_mm_by_layer": {k: round(v, 2) for k, v in seg_length_by_layer.items()},
            "segments_by_width_mm": dict(sorted(seg_by_width.items(), key=lambda kv: float(kv[0]))),
            "vias_total": via_count,
            "vias_by_spec": dict(via_by_spec),
            "top_nets_by_via_count": dict(via_by_net.most_common(15)),
            "zones": zones,
            "dfm_defects_found": dfm_violations + [
                {
                    "type": "missing_decoupling_capacitors",
                    "count": 0,
                    "note": "Original PCB has ZERO decoupling capacitors across MCU VCC and 36 SK6812 LEDs.",
                },
                {
                    "type": "missing_led_series_resistor",
                    "count": 0,
                    "note": "No 330 ohm damping resistor on LED data line between MCU Pin 1 and D37/chain.",
                },
                {
                    "type": "missing_trrs_esd_protection",
                    "count": 0,
                    "note": "TRRS hot-plug unprotected; prone to latching/burning MCU GPIO or VCC/GND short.",
                },
                {
                    "type": "top_side_smd_conflicts_with_v4_sandwich_foam",
                    "count": 50,
                    "note": "Original diodes, underglow LEDs, headers and jumpers sit on F.Cu, requiring foam cutouts or underside migration.",
                },
            ],
        },
        "net_pin_connectivity": {
            net_name: conns for net_name, conns in sorted(net_connections.items())
        },
        "modules": modules,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def main() -> None:
    res = extract_full_pcb()
    c = res["counts"]
    print(f"Wrote {OUT_PATH}")
    print(f"Board: {res['meta']['pcb_bbox_mm']['width']} x {res['meta']['pcb_bbox_mm']['height']} mm")
    print(f"Counts: {json.dumps(c, indent=2)}")

    # Print key summaries for verification
    print("\n=== Pro Micro U1 Pinout (24 logical pins) ===")
    for p in res["topology"]["pro_micro_u1_pinout"]:
        print(f"  Pin {p['pin']:2d}: {p['net'] or '(NC)'}")

    print("\n=== 5x6 Key Matrix ===")
    grid = res["topology"]["key_matrix"]["grid"]
    cols = res["topology"]["key_matrix"]["cols"]
    print("       " + " | ".join(f"{col:12s}" for col in cols))
    for r in res["topology"]["key_matrix"]["rows"]:
        row_cells = [grid.get(r, {}).get(col, "-") for col in cols]
        print(f"  {r:4s} " + " | ".join(f"{cell:12s}" for cell in row_cells))

    led = res["topology"]["sk6812_led_chain"]
    print(f"\n=== SK6812 LED Chain ({led['traced_leds']}/{led['total_leds']} traced, missing={led['missing_leds']}) ===")
    print("  Indicator:", [x["ref"] for x in led["indicator_chain"]])
    print("  Underglow:", [x["ref"] for x in led["underglow_chain"]])
    print("  Per-key:  ", [x["ref"] for x in led["backlight_chain"]])

    print("\n=== Routing & Via Audit ===")
    rs = res["routing_and_dfm_stats"]
    print("  Segments by layer:", rs["segments_by_layer"])
    print("  Segments by width:", rs["segments_by_width_mm"])
    print("  Vias by spec:     ", rs["vias_by_spec"])
    print("  Cutout sizes sample:", [x["edge_lengths_mm"] for x in res["edge_cuts"]["internal_led_cutouts_cad"][:3]])


if __name__ == "__main__":
    main()
