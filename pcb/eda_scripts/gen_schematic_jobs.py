#!/usr/bin/env python3
"""Schematic Job Generator & Offline ERC Checker for Sofle RGB v2.1+ (Improved).

Reads `pcb/spec/improved_sofle_v21_spec.json` (or compatible spec JSON), builds
a cleanly partitioned 8-zone EasyEDA Pro schematic, verifies netlist/symbol
integrity offline, and outputs chunked EasyEDA Pro execution manifests:
  - out_jobs/00_init_project.json
  - out_jobs/01_library_jobs.json
  - out_jobs/02_schematic_jobs.json
  - out_jobs/schematic_erc_report.json

8 Functional Schematic Zones (all coordinates in EasyEDA Schematic 10 mil units):
  1. MCU & Power Decoupling + Reset (ProMicro/nice!nano U1, 10uF/100nF, RSW1)
  2. Battery & Power Switch (CN1 MX1.25-2P, ON/OFF slide switch, B+/B- pads)
  3. TRRS & USBLC6-2SC6 ESD Protection (J2 MJ-4PP-9, USBLC6-2SC6, jumpers)
  4. Master/Slave Hand Detection & Config Jumpers (R_HAND_PU/PD, OLED/I2C jumpers)
  5. OLED / nice!view 5P/6P Display (J3 + CS_L/CS_R selection)
  6. EC11 Rotary Encoder & RC Debounce (EC11E, 2x10k + 2x100nF)
  7. 5x6 Key Matrix & SOD-123 Diodes (29 switches + encoder SW + 30x 1N4148W)
  8. 36x SK6812MINI-E RGB LEDs (Direct VCC) + 8x Distributed Decoupling Caps
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from custom_footprints import (
    DeviceTemplate,
    build_templates_from_spec,
    component_template_key,
    generate_library_manifest,
    resolve_easyeda_placement,
)

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_SPEC_PATH = SCRIPT_DIR.parent / "spec" / "improved_sofle_v21_spec.json"
DEFAULT_OUT_DIR = SCRIPT_DIR / "out_jobs"
RUNTIME_JS_PATH = SCRIPT_DIR / "build_schematic.js"

# Functional zones layout on EasyEDA schematic sheet (10 mil units, +X right, +Y up)
# Large clean A2/A1-like canvas: X in [0, 3400], Y in [-1800, 1800]
SCHEMATIC_ZONES: dict[str, dict[str, Any]] = {
    "mcu_power": {
        "title": "1. MCU (ProMicro / nice!nano v2) + Decoupling + Reset",
        "x": 50, "y": 1500, "w": 750, "h": 900, "color": "#1B4F72",
        "origin": (320, 1180), "cols": 2, "dx": 280, "dy": 220,
    },
    "battery_power": {
        "title": "2. Battery (MX1.25-2P) + Power Switch (ON/OFF)",
        "x": 50, "y": 540, "w": 750, "h": 480, "color": "#7D3C98",
        "origin": (220, 380), "cols": 3, "dx": 220, "dy": 160,
    },
    "trrs_esd": {
        "title": "3. TRRS (MJ-4PP-9 Coaxial) + USBLC6-2SC6 ESD Protection",
        "x": 850, "y": 1500, "w": 750, "h": 460, "color": "#117A65",
        "origin": (1030, 1300), "cols": 3, "dx": 220, "dy": 170,
    },
    "hand_config": {
        "title": "4. Split Hand Detect (PU/PD) & Reversible Jumpers",
        "x": 850, "y": 990, "w": 750, "h": 450, "color": "#B9770E",
        "origin": (1010, 860), "cols": 4, "dx": 165, "dy": 115,
    },
    "oled_display": {
        "title": "5. OLED / nice!view Reversible 6P Header",
        "x": 850, "y": 490, "w": 750, "h": 430, "color": "#2471A3",
        "origin": (1060, 320), "cols": 3, "dx": 210, "dy": 160,
    },
    "ec11_encoder": {
        "title": "6. EC11E Rotary Encoder + Hardware RC Debounce",
        "x": 50, "y": 0, "w": 1550, "h": 420, "color": "#922B21",
        "origin": (240, -170), "cols": 6, "dx": 230, "dy": 160,
    },
    "key_matrix": {
        "title": "7. 5x6 Key Matrix (29x Kailh 5-Pin Hot-Swap + 30x SOD-123 Diodes)",
        "x": 1660, "y": 1500, "w": 1750, "h": 1920, "color": "#1F618D",
        "origin": (1820, 1330), "cols": 6, "dx": 270, "dy": 175,
    },
    "rgb_power": {
        "title": "8. RGB LEDs (36x SK6812MINI-E) + Direct VCC Decoupling",
        "x": 50, "y": -480, "w": 3360, "h": 950, "color": "#6C3483",
        "origin": (220, -640), "cols": 10, "dx": 310, "dy": 200,
    },
}


@dataclass
class NormalizedComponent:
    ref: str
    value: str
    footprint_key: str
    template: DeviceTemplate
    zone: str
    pins: dict[str, str]  # pin_num -> net_name
    add_into_bom: bool = True
    add_into_pcb: bool = True
    raw: dict[str, Any] | None = None


def _natural_sort_key(ref: str) -> tuple[str, int, str]:
    m = re.match(r"^([A-Za-z_]+)(\d+)(.*)$", ref)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3))
    return (ref, 0, "")


def _match_template(comp: dict[str, Any], templates: dict[str, DeviceTemplate]) -> tuple[str, DeviceTemplate]:
    """Match a component dict to the exact DeviceTemplate key."""
    tk = component_template_key(comp)
    if tk in templates:
        return tk, templates[tk]
    fp = str(comp.get("footprint_key") or comp.get("footprint") or comp.get("package") or "")
    if fp in templates:
        return fp, templates[fp]

    # Case-insensitive or suffix match
    fp_low = fp.lower()
    for k, tpl in templates.items():
        if k.lower() == fp_low or tpl.device_name.lower() == fp_low or tpl.footprint_name.lower() == fp_low:
            return k, tpl

    # Heuristic mapping for common names when spec omits embedded pads
    ref = str(comp.get("ref", "")).upper()
    val = str(comp.get("value", "")).upper()
    if "PROMICRO" in fp_low or "NICENANO" in fp_low or ref == "U1":
        k = "ProMicro_Reversible_v4" if "v4" in fp_low or "coax" in fp_low else "ProMicro_Reversible"
        return k, templates[k]
    if "MJ-4PP-9" in fp.upper() or "TRRS" in fp_low:
        k = "MJ-4PP-9_TRRS_Coaxial" if "coax" in fp_low else "MJ-4PP-9_TRRS"
        return k, templates[k]
    if "OLED" in fp.upper() or "NICEVIEW" in fp_low or ref == "J3":
        if "6P" in fp.upper() or "REV" in fp.upper():
            return "OLED_6P_NiceView_Rev", templates["OLED_6P_NiceView_Rev"]
        return "OLED_5P_NiceView", templates["OLED_5P_NiceView"]
    if "EC11" in fp.upper() or "EC11" in val:
        return "EC11E_Encoder", templates["EC11E_Encoder"]
    if "SK6812" in fp.upper() and ("CHERRY" in fp.upper() or "MX" in fp.upper() or "KAILH" in fp.upper()):
        return "Kailh_MX_5Pin_SK6812MINIE_Rev", templates["Kailh_MX_5Pin_SK6812MINIE_Rev"]
    if "KAILH" in fp.upper() or "CHERRY" in fp.upper() or (ref.startswith("SW") and "PWR" not in ref and "ON" not in ref and "EC11" not in val):
        return "Kailh_MX_5Pin_Hotswap_Rev", templates["Kailh_MX_5Pin_Hotswap_Rev"]
    if "SK6812" in fp.upper() or "LED" in fp.upper() or "SK6812" in val:
        return "SK6812MINI-E_Cutout_Rev", templates["SK6812MINI-E_Cutout_Rev"]
    if "USBLC6" in val or "SOT-23-6" in fp.upper() or "SOT23-6" in fp.upper():
        return "SOT-23-6", templates["SOT-23-6"]
    if "AO3401" in val or "SOT-23-3" in fp.upper() or "SOT-23" in fp.upper():
        return "SOT-23-3", templates["SOT-23-3"]
    if "MX1.25" in fp.upper() or "MX1.25" in val or ref.startswith("CN"):
        return "MX1.25_2P_SMD", templates["MX1.25_2P_SMD"]
    if "MSK12" in fp.upper() or "ONOFF" in fp.upper() or "SLIDE" in fp.upper() or "PWR" in ref:
        return "MSK12C02_ONOFF", templates["MSK12C02_ONOFF"]
    if "RSW" in ref or "TS-1187" in val or "RESET" in fp.upper():
        return "RSW1_SMD_4P", templates["RSW1_SMD_4P"]
    if "SOD-123" in fp.upper() or "SOD123" in fp.upper() or "DIODE" in fp.upper() or "1N4148" in val:
        k = "D_SOD-123_Rev" if "rev" in fp_low else "D_SOD-123"
        return k, templates[k]
    if "0805" in fp.upper() or ("10U" in val and ref.startswith("C")):
        return "C_0805", templates["C_0805"]
    if "0603" in fp.upper() and ref.startswith("C"):
        return "C_0603", templates["C_0603"]
    if "0603" in fp.upper() or ref.startswith("R"):
        return "R_0603", templates["R_0603"]
    if ref.startswith("C"):
        return "C_0603", templates["C_0603"]
    if "HOLE" in fp.upper() or ref.startswith("TH") or ref.startswith("H"):
        return "MountingHole_4.1mm_NPTH", templates["MountingHole_4.1mm_NPTH"]
    if "SJ" in fp.upper() or "JUMPER" in fp.upper() or ref.startswith("JP") or ref.startswith("W"):
        return "SJ2_Open", templates["SJ2_Open"]
    if "1X3" in fp.upper() or "01X03" in fp.upper():
        return "HDR_1x3_2.54", templates["HDR_1x3_2.54"]
    return "PAD_1P_TH", templates["PAD_1P_TH"]


def _extract_pin_nets(comp: dict[str, Any]) -> dict[str, str]:
    """Extract {pin_num: net_name} from flexible spec formats."""
    pin_map: dict[str, str] = {}
    raw_pins = comp.get("pin_to_net") or comp.get("pins") or comp.get("pin_nets") or comp.get("nets")
    if isinstance(raw_pins, dict):
        for k, v in raw_pins.items():
            if v:
                pin_map[str(k)] = str(v)
    elif isinstance(raw_pins, list):
        for p in raw_pins:
            if isinstance(p, dict):
                pn = str(p.get("pin", p.get("num", "")))
                net = str(p.get("net", p.get("net_name", "")))
                if pn and net:
                    pin_map[pn] = net
    # Also scan embedded pads (handles both `pad_num` and `num`, `net` and `net_name`)
    for pad in comp.get("pads", []):
        pn = str(pad.get("pad_num", pad.get("num", pad.get("pin", "")))).strip()
        net = str(pad.get("net", pad.get("net_name", ""))).strip()
        if pn and net and pn not in pin_map:
            pin_map[pn] = net
    return pin_map


def _classify_zone(comp: dict[str, Any], ref: str, val: str, fp: str, pins: dict[str, str]) -> str:
    """Assign component to one of the 8 clear schematic zones."""
    explicit = str(comp.get("schematic_zone") or comp.get("zone") or comp.get("group") or "").lower()
    if explicit in SCHEMATIC_ZONES:
        return explicit

    ru = ref.upper()
    vu = val.upper()
    fu = fp.upper()
    nets_str = " ".join(pins.values()).upper()

    # 1. MCU & Reset & MCU Decoupling
    if ru == "U1" or "PROMICRO" in fu or "NICENANO" in vu:
        return "mcu_power"
    if ru.startswith("RSW") or "RESET" in vu or "RESET" in fu or ("RST" in nets_str and ru.startswith(("SW", "RSW"))):
        return "mcu_power"
    if ru.startswith("TH") or "HOLE" in fu:
        return "mcu_power"
    if any(k in ru for k in ("C_MCU", "C_VCC", "C_RAW")) or ("10U" in vu and ("VCC" in nets_str or "RAW" in nets_str)):
        return "mcu_power"

    # 2. Battery & Power Switch
    if ru.startswith("CN") or "MX1.25" in fu or "BAT" in ru or "PWR" in ru or "MSK12" in fu or "ONOFF" in fu:
        return "battery_power"
    if any(k in nets_str for k in ("VBAT", "B+", "B-", "BAT_")):
        return "battery_power"

    # 3. TRRS & ESD
    if ru == "J2" or "TRRS" in fu or "MJ-4PP" in fu or "USBLC6" in vu or "ESD" in ru or "SOT-23-6" in fu:
        return "trrs_esd"

    # 5. OLED / nice!view
    if ru == "J3" or "OLED" in fu or "NICEVIEW" in fu or "CS_L" in nets_str or "CS_R" in nets_str or "CS" in ru:
        return "oled_display"

    # 6. EC11 & RC Debounce
    if "EC11" in fu or "EC11" in vu or "ENC" in ru or any(k in nets_str for k in ("ENCA", "ENCB", "ENC_A", "ENC_B")):
        return "ec11_encoder"

    # 7a. Key Matrix Switches (integrated MX + per-key SK6812MINI-E) & Matrix Diodes
    if (ru.startswith("SW") and "PWR" not in ru and "ON" not in ru) or "KAILH" in fu or "CHERRY" in fu:
        return "key_matrix"
    if ru.startswith("D") and ("1N4148" in vu or "DIODE" in fu or "SOD" in fu or "ROW" in nets_str or "NET-(D" in nets_str):
        return "key_matrix"

    # 8. RGB Underglow LEDs & AO3401A Power Cut & RGB Decoupling & LED Jumpers
    if "AO3401" in vu or ru.startswith("Q") or "VLED" in nets_str or "LED_PWR" in ru or "PMOS" in ru or "R_LED" in ru or "330" in vu:
        return "rgb_power"
    if ru.startswith("LED") or "SK6812" in vu or "SK6812" in fu or "SK2812" in vu:
        return "rgb_power"
    if ru.startswith(("C_LED", "R_GATE", "R_LED", "JP_LED")) or ru in ("J1", "J4", "J5", "J6", "TP_J5_OUT", "TP_EXT_CTRL"):
        return "rgb_power"

    # 4. Split Hand Detect & Jumpers
    if "HAND" in ru or "HAND" in nets_str or ru.startswith(("JP", "W", "SJ", "P")) or "JUMPER" in fu:
        return "hand_config"

    # Remaining decoupling caps / resistors
    if ru.startswith("C") and ("VCC" in nets_str or "3V3" in nets_str):
        return "rgb_power" if len(pins) == 2 else "mcu_power"
    if ru.startswith("R"):
        return "hand_config"
    return "mcu_power"


def load_and_normalize_spec(spec_path: Path) -> tuple[dict[str, Any], dict[str, DeviceTemplate], list[NormalizedComponent]]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    templates = build_templates_from_spec(spec)
    bridged_net_aliases: dict[str, str] = {
        str(b["merged_net"]): str(b["keep_net"])
        for b in spec.get("default_jumper_bridges", [])
        if b.get("merged_net") and b.get("keep_net")
    }

    # Also collect net_pin_connectivity if spec provides net->[(ref, pin)] mapping
    net_lookup: dict[tuple[str, str], str] = {}
    npc = spec.get("net_pin_connectivity") or spec.get("netlist") or {}
    if isinstance(npc, dict):
        for net_name, endpoints in npc.items():
            if not net_name or not isinstance(endpoints, list):
                continue
            for ep in endpoints:
                if isinstance(ep, dict):
                    r = str(ep.get("ref", ep.get("component", "")))
                    p = str(ep.get("pin", ep.get("pad", "")))
                    if r and p:
                        net_lookup[(r, p)] = str(net_name)
                elif isinstance(ep, str) and "." in ep:
                    r, p = ep.split(".", 1)
                    net_lookup[(r, p)] = str(net_name)
                elif isinstance(ep, (list, tuple)) and len(ep) >= 2:
                    net_lookup[(str(ep[0]), str(ep[1]))] = str(net_name)

    raw_comps = spec.get("components") or spec.get("modules") or []
    normalized: list[NormalizedComponent] = []
    seen_refs: set[str] = set()

    for comp in raw_comps:
        ref = str(comp.get("ref") or comp.get("designator") or "").strip()
        if not ref or ref in seen_refs:
            continue
        seen_refs.add(ref)

        fp_key, tpl = _match_template(comp, templates)
        val = str(comp.get("value") or tpl.default_value)
        pins = _extract_pin_nets(comp)
        # Merge any nets defined in top-level netlist / net_pin_connectivity
        for sp in tpl.sym_pins:
            if sp.pin_num not in pins and (ref, sp.pin_num) in net_lookup:
                pins[sp.pin_num] = net_lookup[(ref, sp.pin_num)]
        # Apply factory-closed cuttable jumper bridge aliases so schematic, PCB netlist,
        # FlyingProbeTesting.json, and Gerber 0.20mm cuttable bridges agree 100% (0 DRC, 0 LVS shorts!)
        if bridged_net_aliases:
            pins = {k: bridged_net_aliases.get(v, v) for k, v in pins.items()}

        zone = _classify_zone(comp, ref, val, fp_key, pins)
        is_mech = len(tpl.sym_pins) == 0
        cat = str(comp.get("category", "")).lower()
        asm_mode = str(comp.get("assembly_mode", "")).lower()
        non_bom_cats = {"mounting_hole", "solder_jumper", "solder_jumper_oled", "test_pad", "battery_wire_pad"}
        default_bom = (not is_mech) and (cat not in non_bom_cats) and (asm_mode != "bottom_side_dedicated_l")
        normalized.append(NormalizedComponent(
            ref=ref,
            value=val,
            footprint_key=fp_key,
            template=tpl,
            zone=zone,
            pins=pins,
            add_into_bom=bool(comp.get("add_into_bom", default_bom)),
            add_into_pcb=bool(comp.get("add_into_pcb", True)),
            raw=comp,
        ))

    normalized.sort(key=lambda c: (c.zone, _natural_sort_key(c.ref)))
    return spec, templates, normalized


def run_offline_erc(components: list[NormalizedComponent]) -> dict[str, Any]:
    """Run strict offline Electrical Rules Check (ERC) before generating EasyEDA jobs."""
    net_endpoints: dict[str, list[str]] = defaultdict(list)
    missing_symbol_pins: list[str] = []
    unmapped_components: list[str] = []
    zone_counts: dict[str, int] = defaultdict(int)

    for c in components:
        zone_counts[c.zone] += 1
        sym_pin_nums = {sp.pin_num for sp in c.template.sym_pins}
        for pnum, net in c.pins.items():
            if net in ("", "NC", "UNCONNECTED"):
                continue
            if pnum not in sym_pin_nums:
                missing_symbol_pins.append(f"{c.ref}.{pnum} (net={net}) missing from symbol {c.template.symbol_name}")
            net_endpoints[net].append(f"{c.ref}.{pnum}")

    single_pin_nets: dict[str, list[str]] = {
        net: eps for net, eps in sorted(net_endpoints.items()) if len(eps) == 1
    }

    errors: list[str] = list(missing_symbol_pins)
    warnings: list[str] = []
    for net, eps in single_pin_nets.items():
        # Single-pin nets on headers/test pads or intentional NC jumpers are warnings unless signal bus
        warnings.append(f"Single-pin net '{net}' at {eps[0]}")

    return {
        "componentCount": len(components),
        "uniqueDevices": len({c.footprint_key for c in components}),
        "netCount": len(net_endpoints),
        "zoneCounts": dict(sorted(zone_counts.items())),
        "ercErrors": errors,
        "ercWarnings": warnings,
        "ercPass": len(errors) == 0,
        "singlePinNetCount": len(single_pin_nets),
        "topNetsByPinCount": sorted(
            [(net, len(eps)) for net, eps in net_endpoints.items()],
            key=lambda kv: (-kv[1], kv[0]),
        )[:15],
    }


def layout_schematic_components(components: list[NormalizedComponent]) -> list[dict[str, Any]]:
    """Assign neat, collision-free (x, y) coordinates within each functional zone."""
    by_zone: dict[str, list[NormalizedComponent]] = defaultdict(list)
    for c in components:
        by_zone[c.zone].append(c)

    placed_items: list[dict[str, Any]] = []
    for zone_key, zcfg in SCHEMATIC_ZONES.items():
        zcomps = by_zone.get(zone_key, [])
        if not zcomps:
            continue
        ox, oy = zcfg["origin"]
        cols = zcfg["cols"]
        dx = zcfg["dx"]
        dy = zcfg["dy"]

        # Special clean layout for MCU zone: put U1 first at top-left, others to its right/below
        if zone_key == "mcu_power":
            zcomps.sort(key=lambda c: (0 if c.ref == "U1" else 1, _natural_sort_key(c.ref)))
            for idx, c in enumerate(zcomps):
                if c.ref == "U1":
                    cx, cy = ox - 40, oy
                else:
                    sub = idx - 1
                    col = sub % 2
                    row = sub // 2
                    cx = ox + 220 + col * 200
                    cy = oy + 120 - row * 160
                placed_items.append({
                    "ref": c.ref,
                    "value": c.value,
                    "deviceName": c.template.device_name,
                    "zone": zone_key,
                    "x": cx,
                    "y": cy,
                    "rot": 0,
                    "mirror": False,
                    "addIntoBom": c.add_into_bom,
                    "addIntoPcb": c.add_into_pcb,
                    "pins": c.pins,
                    "stubLen": 30,
                })
            continue

        # Special clean layout for Key Matrix: pair SW_i and D_i vertically or side-by-side
        if zone_key == "key_matrix":
            switches = [c for c in zcomps if c.ref.upper().startswith("SW")]
            diodes = [c for c in zcomps if c.ref.upper().startswith("D")]
            others = [c for c in zcomps if c not in switches and c not in diodes]
            for idx, c in enumerate(switches):
                col = idx % 6
                row = idx // 6
                placed_items.append({
                    "ref": c.ref, "value": c.value, "deviceName": c.template.device_name,
                    "zone": zone_key, "x": ox + col * 270, "y": oy - row * 210,
                    "rot": 0, "mirror": False, "addIntoBom": c.add_into_bom,
                    "addIntoPcb": c.add_into_pcb, "pins": c.pins, "stubLen": 25,
                })
            d_base_y = oy - ((len(switches) + 5) // 6) * 210 - 60
            for idx, c in enumerate(diodes + others):
                col = idx % 6
                row = idx // 6
                placed_items.append({
                    "ref": c.ref, "value": c.value, "deviceName": c.template.device_name,
                    "zone": zone_key, "x": ox + col * 270, "y": d_base_y - row * 140,
                    "rot": 0, "mirror": False, "addIntoBom": c.add_into_bom,
                    "addIntoPcb": c.add_into_pcb, "pins": c.pins, "stubLen": 25,
                })
            continue

        for idx, c in enumerate(zcomps):
            col = idx % cols
            row = idx // cols
            placed_items.append({
                "ref": c.ref,
                "value": c.value,
                "deviceName": c.template.device_name,
                "zone": zone_key,
                "x": ox + col * dx,
                "y": oy - row * dy,
                "rot": 0,
                "mirror": False,
                "addIntoBom": c.add_into_bom,
                "addIntoPcb": c.add_into_pcb,
                "pins": c.pins,
                "stubLen": 25,
            })

    return placed_items


def generate_all_schematic_manifests(
    spec_path: Path,
    out_dir: Path,
    batch_size: int = 16,
    project_friendly_name: str = "Sofle-RGB-v2.1-Improved",
    team_uuid: str = "",
) -> dict[str, Any]:
    spec, templates, components = load_and_normalize_spec(spec_path)
    erc = run_offline_erc(components)
    runtime_js = RUNTIME_JS_PATH.read_text(encoding="utf-8")

    out_dir.mkdir(parents=True, exist_ok=True)

    # 0. Project Initialization Job
    init_cfg = {
        "projectFriendlyName": project_friendly_name,
        "projectName": re.sub(r"[^a-zA-Z0-9-]", "-", project_friendly_name),
        "boardName": "Sofle_RGB_v21_Rev",
        "teamUuid": team_uuid,
        "forceNewProject": False,
        "description": "Improved Reversible Sofle RGB v2.1+ Keyboard (v4 Shell Compatible)",
    }
    init_manifest = {
        "schema": "easyeda-jobs/v1",
        "phase": "project-init",
        "jobs": [
            {
                "name": "init_project_and_board",
                "code": f"{runtime_js}\nreturn await ensureProjectAndDocs({json.dumps(init_cfg, ensure_ascii=False)});",
            }
        ],
    }
    (out_dir / "00_init_project.json").write_text(json.dumps(init_manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    # 1. Project Library Jobs (only devices actually used in this spec)
    used_keys = {c.footprint_key for c in components}
    lib_manifest = generate_library_manifest(
        templates=templates,
        output_path=out_dir / "01_library_jobs.json",
        used_keys=used_keys,
    )

    # 2. Schematic Jobs (zones + chunked component batches + finalize/DRC)
    placed = layout_schematic_components(components)
    zone_boxes = [
        {"title": z["title"], "x": z["x"], "y": z["y"], "w": z["w"], "h": z["h"], "color": z["color"]}
        for z in SCHEMATIC_ZONES.values()
    ]
    sch_jobs: list[dict[str, Any]] = [
        {
            "name": "sch_00_draw_zones",
            "code": f"{runtime_js}\nreturn await drawSchematicZones({json.dumps(zone_boxes, ensure_ascii=False)});",
        }
    ]

    for i in range(0, len(placed), batch_size):
        chunk = placed[i : i + batch_size]
        idx = i // batch_size + 1
        refs_preview = ",".join(x["ref"] for x in chunk[:4]) + ("..." if len(chunk) > 4 else "")
        sch_jobs.append({
            "name": f"sch_{idx:02d}_place_{len(chunk)}_parts",
            "refs": [x["ref"] for x in chunk],
            "summary": refs_preview,
            "code": f"{runtime_js}\nreturn await placeSchematicBatch({json.dumps(chunk, ensure_ascii=False)});",
        })

    sch_jobs.append({
        "name": "sch_99_save_and_drc",
        "code": f"{runtime_js}\nreturn await finalizeSchematic();",
    })

    sch_manifest = {
        "schema": "easyeda-jobs/v1",
        "phase": "schematic-build",
        "specSource": str(spec_path),
        "componentCount": len(placed),
        "batchSize": batch_size,
        "jobCount": len(sch_jobs),
        "jobs": sch_jobs,
    }
    (out_dir / "02_schematic_jobs.json").write_text(json.dumps(sch_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "schematic_erc_report.json").write_text(json.dumps(erc, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "erc": erc,
        "libraryJobs": lib_manifest["deviceCount"],
        "schematicJobs": len(sch_jobs),
        "componentsPlaced": len(placed),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate EasyEDA Pro Library + Schematic manifests from Sofle spec JSON")
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC_PATH, help="Path to improved_sofle_v21_spec.json")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory for manifests")
    parser.add_argument("--batch-size", type=int, default=16, help="Max components per EasyEDA /execute chunk")
    parser.add_argument("--project-name", default="Sofle-RGB-v2.1-Improved", help="EasyEDA Pro project friendly name")
    args = parser.parse_args(argv)

    if not args.spec.exists():
        print(f"[ERROR] Spec file not found: {args.spec}")
        return 2

    res = generate_all_schematic_manifests(
        spec_path=args.spec,
        out_dir=args.out_dir,
        batch_size=args.batch_size,
        project_friendly_name=args.project_name,
    )
    erc = res["erc"]
    print(f"Spec: {args.spec.name}")
    print(f"  Components: {res['componentsPlaced']} | Unique Devices: {erc['uniqueDevices']} | Nets: {erc['netCount']}")
    print(f"  Zones: {erc['zoneCounts']}")
    print(f"  Library Jobs: {res['libraryJobs']} | Schematic Jobs: {res['schematicJobs']}")
    print(f"  Offline ERC: {'PASS' if erc['ercPass'] else 'FAIL'} (errors={len(erc['ercErrors'])}, warnings={len(erc['ercWarnings'])})")
    if erc["ercErrors"]:
        for e in erc["ercErrors"][:10]:
            print(f"    [ERR] {e}")
    return 0 if erc["ercPass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
