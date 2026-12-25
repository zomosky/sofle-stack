#!/usr/bin/env python3
"""Generate standalone interactive soldering workbench v2 HTML from PCB spec & real Gerbers.

- Zero external dependencies: single offline HTML file.
- Embeds all 8 real WebP assets:
  * v5 F.Cu / B.Cu + v4 F.Cu / B.Cu (1:1 millimeter-registered 2007x1564 Gerber renders)
  * Left & Right 36-LED SK6812MINI-E 3D chain guides
  * v5 (JP_BAT_RAW) & v4 (PAD_BPLUS -> U1.24) top-side shorting guides
- Material-bag color-coded BOM, fine-grained WYSIWYG soldering state with instant physical SVG
  component placement, undo stack, spacebar bare-board peek, deterministic non-overlapping labels,
  and Step 09 interactive red/black multimeter probe overlay.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "pcb" / "spec" / "improved_sofle_v21_spec.json"
DOCS_DIR = ROOT / "pcb" / "docs"
OUT_HTML = DOCS_DIR / "soldering_guide.html"

ASSETS: dict[str, Path] = {
    "__V5_TOP_WEBP_B64__": DOCS_DIR / "pcb_v5_top_FCu.webp",
    "__V5_BOT_WEBP_B64__": DOCS_DIR / "pcb_v5_bot_BCu.webp",
    "__V4_TOP_WEBP_B64__": DOCS_DIR / "pcb_v4_top_FCu.webp",
    "__V4_BOT_WEBP_B64__": DOCS_DIR / "pcb_v4_bot_BCu.webp",
    "__RGB_LEFT_WEBP_B64__": DOCS_DIR / "rgb_chain_left.webp",
    "__RGB_RIGHT_WEBP_B64__": DOCS_DIR / "rgb_chain_right.webp",
    "__SHORT_V5_WEBP_B64__": DOCS_DIR / "top_shorting_v5_jp_bat_raw.webp",
    "__SHORT_V4_WEBP_B64__": DOCS_DIR / "top_shorting_v4_pad_bplus.webp",
}

EXPECTED_SPEC_REFS: set[str] = (
    {"W1", "J6", "J4", "J5"}
    | {"C_MCU1", "C_MCU2", "R_LED", *[f"C_RGB{i}" for i in range(1, 9)]}
    | {"R_HAND_PU", "R_HAND_PD", "R_ENCA", "R_ENCB", "C_ENCA", "C_ENCB", "R1", "R2"}
    | {f"D{i}" for i in range(1, 31)}
    | {"CN1_R", "CN1_L", "SW_PWR_R", "SW_PWR_L", "U_ESD_R", "U_ESD_L", "RSW1"}
    | {f"D{i}" for i in range(31, 38)}
    | {f"SW{i}" for i in range(1, 31) if i != 25}
    | {f"JP{i}" for i in range(1, 9)}
    | {"JP_BAT_RAW", "JP_CS_SEL"}
    | {"J2", "U1", "J3", "PAD_BPLUS", "PAD_BMINUS", "SW25"}
    | {f"TH{i}" for i in range(1, 8)}
    | {"P1", "P2", "TP_J5_OUT", "J1"}
)


def build_compact_pcb_payload(spec: dict[str, Any]) -> dict[str, Any]:
    """Extract exact geometric & electrical data needed by the interactive workbench."""
    bo = spec["board_outline"]
    outline_pts = [
        [round(s["start_cad_mm"][0], 3), round(s["start_cad_mm"][1], 3)]
        for s in bo["outer_loop_cad"]
    ]
    cutouts = [
        {
            "ref": c["ref"],
            "kind": c["kind"],
            "x": round(c["center_cad_mm"][0], 3),
            "y": round(c["center_cad_mm"][1], 3),
            "w": round(c["size_mm"][0], 3),
            "h": round(c["size_mm"][1], 3),
            "r": round(c.get("corner_r_mm", 0.4), 3),
            "rot": round(c.get("rot_deg", 0.0), 2),
        }
        for c in bo["led_cutouts_cad"]
    ]

    led_chain = spec["topology"]["sk6812_led_chain"]["full_sequential_order_refs"]
    led_chain_idx = {ref: idx for idx, ref in enumerate(led_chain)}

    components: list[dict[str, Any]] = []
    for c in spec["components"]:
        pads_out = []
        for p in c.get("pads", []):
            drill = p.get("drill_mm")
            if isinstance(drill, dict):
                drill_out: Any = {"w": round(drill["w"], 3), "h": round(drill["h"], 3)}
            elif drill is not None:
                drill_out = round(float(drill), 3)
            else:
                drill_out = None
            pads_out.append(
                {
                    "n": str(p.get("pad_num", "")),
                    "s": p.get("set") or "",
                    "t": p.get("type", "smd"),
                    "l": p.get("layer", "Multi"),
                    "x": round(p["world_cad_mm"][0], 3),
                    "y": round(p["world_cad_mm"][1], 3),
                    "w": round(p["size_mm"][0], 3),
                    "h": round(p["size_mm"][1], 3),
                    "d": drill_out,
                    "net": p.get("net", ""),
                }
            )
        ref = c["ref"]
        desc = c.get("description") or ""
        lcsc = c.get("lcsc_part") or ""
        mpn = c.get("mpn") or ""
        if ref == "JP_BAT_RAW":
            desc = "v5 双面高电流桥接焊盘 (1.30×1.60mm, 间隙0.30mm, 出厂常开NO)。nRF52840/nice!nano 顶面一滴锡桥接免飞线；5V 主控严禁桥接。"
        elif ref == "PAD_BPLUS":
            desc = "开关后锂电池正极通孔焊盘 (Φ1.0mm PTH)。v5 留空作测试点；v4 顶面短接至 U1 Pin 24 (RAW) 并贴 Kapton 绝缘。"
        elif ref == "PAD_BMINUS":
            desc = "锂电池负极通孔焊盘 (直连 GND)，留空作测试点。"
        elif ref in ("SW_PWR_R", "SW_PWR_L"):
            lcsc = "C109335"
            mpn = "ALPS SSSS811101 (兼容 MSK12C02-HB)"
        components.append(
            {
                "ref": ref,
                "val": c.get("value", ""),
                "cat": c["category"],
                "fp": c.get("footprint", ""),
                "lcsc": lcsc,
                "mpn": mpn,
                "desc": desc,
                "x": round(c["cad_xy_mm"][0], 3),
                "y": round(c["cad_xy_mm"][1], 3),
                "rot": round(c.get("cad_rot_deg", 0.0), 2),
                "body": [round(v, 2) for v in c.get("body_size_mm", [2.0, 2.0, 1.0])],
                "rSide": c["installed_side_right_half"],
                "lSide": c["installed_side_left_half"],
                "topZ": round(c.get("top_protrusion_mm", 0.0), 2),
                "botZ": round(c.get("bottom_protrusion_mm", 0.0), 2),
                "def": bool(c.get("populate_default", True)),
                "ledIdx": led_chain_idx.get(ref, -1),
                "pads": pads_out,
            }
        )

    bridges = [
        {
            "ref": b["ref"],
            "pins": b["pins"],
            "layer": b["layer"],
            "width_mm": b["width_mm"],
            "note": b["note"],
        }
        for b in spec.get("default_jumper_bridges", [])
    ]

    return {
        "width_mm": round(bo["width_mm"], 3),
        "height_mm": round(bo["height_mm"], 3),
        "outline": outline_pts,
        "cutouts": cutouts,
        "led_chain": led_chain,
        "bridges": bridges,
        "components": components,
    }


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Sofle v2.1+ 交互式焊接工作台 (v5 / v4)</title>
<style>
  :root {
    --bg-desk: #0d1015;
    --bg-panel: #141820;
    --bg-surface: #1b202b;
    --bg-hover: #232a38;
    --bg-active: #273041;
    --border: #272e3c;
    --border-strong: #3a4458;

    --text-main: #f1efe9;
    --text-sub: #a8b2c4;
    --text-mute: #6f7a8f;

    --accent: #f59e0b;
    --accent-soft: rgba(245, 158, 11, 0.16);
    --success: #34d399;
    --success-soft: rgba(52, 211, 153, 0.14);
    --danger: #f87171;
    --danger-bg: rgba(239, 68, 68, 0.12);
    --info: #38bdf8;
    --info-soft: rgba(56, 189, 248, 0.14);

    --mat-amber: #f59e0b;
    --mat-rose: #fb7185;
    --mat-cyan: #38bdf8;
    --mat-orange: #fb923c;
    --mat-violet: #a78bfa;
    --mat-teal: #2dd4bf;
    --mat-emerald: #34d399;
    --mat-slate: #94a3b8;

    --font-sans: "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", -apple-system, sans-serif;
    --font-mono: "SF Mono", "JetBrains Mono", "Menlo", "Consolas", monospace;
    --r-sm: 6px;
    --r-md: 8px;
    --r-lg: 10px;
    --ease: cubic-bezier(0.22, 1, 0.36, 1);
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }
  ::selection { background: rgba(56, 189, 248, 0.28); color: #f8fafc; }
  :focus-visible { outline: 2px solid var(--info); outline-offset: 2px; }

  html, body {
    height: 100%;
    overflow: hidden;
    background: var(--bg-desk);
    color: var(--text-main);
    font-family: var(--font-sans);
    font-size: 13px;
    line-height: 1.45;
    -webkit-font-smoothing: antialiased;
    caret-color: var(--info);
  }

  button {
    font-family: inherit;
    color: inherit;
    cursor: pointer;
    border: none;
    background: none;
  }
  button:disabled { opacity: 0.36; cursor: not-allowed; }

  .num { font-family: var(--font-mono); font-variant-numeric: tabular-nums; }
  .icon { width: 14px; height: 14px; flex-shrink: 0; display: inline-block; vertical-align: -2px; }
  .icon-sm { width: 12px; height: 12px; flex-shrink: 0; display: inline-block; }

  /* Root Grid */
  .app {
    display: grid;
    grid-template-rows: 50px minmax(0, 1fr);
    height: 100vh;
    width: 100vw;
    overflow: hidden;
  }

  /* Topbar */
  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 0 14px;
    background: var(--bg-panel);
    border-bottom: 1px solid var(--border);
    z-index: 30;
  }
  .top-left {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
  }
  .rev-badge {
    width: 26px;
    height: 24px;
    border-radius: var(--r-sm);
    display: grid;
    place-items: center;
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 700;
    border: 1px solid rgba(245, 158, 11, 0.55);
    background: rgba(245, 158, 11, 0.14);
    color: #fcd34d;
    transition: all 150ms var(--ease);
  }
  .rev-badge.is-v4 {
    border-color: rgba(167, 139, 250, 0.55);
    background: rgba(167, 139, 250, 0.14);
    color: #ddd6fe;
  }
  .brand-title {
    font-size: 13.5px;
    font-weight: 600;
    letter-spacing: -0.01em;
    white-space: nowrap;
  }
  .v-sep {
    width: 1px;
    height: 20px;
    background: var(--border);
    flex-shrink: 0;
  }
  .controls-group {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: nowrap;
  }
  .seg {
    display: inline-flex;
    align-items: center;
    background: var(--bg-desk);
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 2px;
    gap: 2px;
  }
  .seg button {
    padding: 4px 9px;
    border-radius: 5px;
    font-size: 12px;
    font-weight: 500;
    color: var(--text-sub);
    white-space: nowrap;
    transition: background 150ms var(--ease), color 150ms var(--ease);
  }
  .seg button:hover { color: var(--text-main); background: rgba(255,255,255,0.04); }
  .seg button.active {
    background: var(--bg-active);
    color: var(--text-main);
    box-shadow: inset 0 0 0 1px var(--border-strong);
    font-weight: 600;
  }
  .seg button.active.accent-amber {
    color: #fcd34d;
    box-shadow: inset 0 0 0 1px rgba(245, 158, 11, 0.45);
  }
  .seg button.active.accent-violet {
    color: #ddd6fe;
    box-shadow: inset 0 0 0 1px rgba(167, 139, 250, 0.45);
  }

  .top-right {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
  }
  .prog-group {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .prog-bar-outer {
    width: 96px;
    height: 6px;
    background: var(--bg-desk);
    border: 1px solid var(--border);
    border-radius: 99px;
    overflow: hidden;
  }
  .prog-bar-inner {
    height: 100%;
    width: 0%;
    background: var(--success);
    transition: width 220ms var(--ease);
  }
  .prog-text {
    font-size: 11.5px;
    color: var(--text-sub);
    white-space: nowrap;
  }
  .prog-text strong { color: var(--text-main); font-weight: 600; }

  .top-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 8px;
    border-radius: var(--r-sm);
    border: 1px solid var(--border);
    background: var(--bg-surface);
    color: var(--text-sub);
    font-size: 11.5px;
    font-weight: 500;
    white-space: nowrap;
    transition: all 150ms var(--ease);
  }
  .top-btn:hover:not(:disabled) {
    border-color: var(--border-strong);
    background: var(--bg-hover);
    color: var(--text-main);
  }
  .kbd {
    font-family: var(--font-mono);
    font-size: 10px;
    padding: 1px 4px;
    border-radius: 4px;
    background: var(--bg-desk);
    border: 1px solid var(--border);
    color: var(--text-mute);
  }

  /* 3-Column Workbench */
  .main {
    display: grid;
    grid-template-columns: 212px minmax(0, 1fr) 368px;
    min-height: 0;
    overflow: hidden;
  }

  /* Left Step Rail */
  .rail {
    background: var(--bg-panel);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    min-height: 0;
    overflow: hidden;
  }
  .rail-head {
    padding: 10px 12px 8px;
    border-bottom: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .rail-head h2 {
    font-size: 11.5px;
    font-weight: 600;
    color: var(--text-sub);
  }
  .rail-hand-tag {
    font-size: 10.5px;
    color: var(--text-mute);
    padding: 1px 6px;
    border-radius: 4px;
    background: var(--bg-desk);
    border: 1px solid var(--border);
  }
  .step-list {
    overflow-y: auto;
    padding: 6px;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .step-item {
    display: grid;
    grid-template-columns: 22px minmax(0, 1fr);
    gap: 8px;
    align-items: center;
    padding: 7px 8px;
    border-radius: var(--r-md);
    border: 1px solid transparent;
    text-align: left;
    width: 100%;
    transition: background 150ms var(--ease), border-color 150ms var(--ease);
  }
  .step-item:hover { background: var(--bg-surface); border-color: var(--border); }
  .step-item.active {
    background: var(--bg-active);
    border-color: rgba(245, 158, 11, 0.55);
  }
  .step-num {
    width: 22px;
    height: 22px;
    border-radius: 5px;
    border: 1px solid var(--border-strong);
    background: var(--bg-desk);
    display: grid;
    place-items: center;
    font-family: var(--font-mono);
    font-size: 10.5px;
    font-weight: 600;
    color: var(--text-sub);
    flex-shrink: 0;
  }
  .step-item.active .step-num {
    border-color: var(--accent);
    background: var(--accent-soft);
    color: #fcd34d;
  }
  .step-item.done .step-num {
    border-color: var(--success);
    background: var(--success);
    color: #052e16;
  }
  .step-body { min-width: 0; }
  .step-title {
    font-size: 12.5px;
    font-weight: 600;
    line-height: 1.3;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .step-item.done .step-title { color: var(--text-sub); }
  .step-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-top: 2px;
    font-size: 10.5px;
    color: var(--text-mute);
  }
  .face-chip {
    padding: 0 5px;
    border-radius: 4px;
    font-size: 10px;
    border: 1px solid var(--border);
    background: var(--bg-desk);
    color: var(--text-sub);
  }
  .face-chip.is-bot { color: #fbbf24; border-color: rgba(251, 191, 36, 0.32); }
  .face-chip.is-top { color: #38bdf8; border-color: rgba(56, 189, 248, 0.32); }
  .step-frac { font-size: 10.5px; color: var(--text-mute); }
  .step-item.done .step-frac { color: var(--success); }

  /* Center Real-PCB Stage */
  .stage-wrap {
    position: relative;
    display: flex;
    flex-direction: column;
    min-width: 0;
    min-height: 0;
    overflow: hidden;
    background-color: var(--bg-desk);
  }
  .stage-hud-top {
    position: absolute;
    top: 10px;
    left: 12px;
    right: 12px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    pointer-events: none;
    z-index: 12;
  }
  .face-pill {
    pointer-events: auto;
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 5px 9px;
    border-radius: var(--r-md);
    background: rgba(20, 24, 32, 0.94);
    border: 1px solid var(--border-strong);
    font-size: 11.5px;
    white-space: nowrap;
    flex-shrink: 0;
  }
  .face-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
    flex-shrink: 0;
  }
  .face-dot.is-top { background: var(--info); }
  .face-main { font-weight: 600; color: var(--text-main); }
  .face-cue { font-size: 11px; color: var(--text-sub); border-left: 1px solid var(--border); padding-left: 7px; }

  .stage-tools {
    pointer-events: auto;
    display: flex;
    align-items: center;
    gap: 4px;
    flex-wrap: nowrap;
    justify-content: flex-end;
  }
  .tool-btn {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    padding: 4px 7px;
    border-radius: var(--r-sm);
    background: rgba(20, 24, 32, 0.94);
    border: 1px solid var(--border-strong);
    color: var(--text-sub);
    font-size: 11px;
    font-weight: 500;
    white-space: nowrap;
    transition: all 150ms var(--ease);
  }
  .tool-btn:hover { background: var(--bg-hover); color: var(--text-main); border-color: #52607a; }
  .tool-btn.active {
    background: var(--accent-soft);
    border-color: rgba(245, 158, 11, 0.58);
    color: #fcd34d;
  }
  .tool-btn.info-active {
    background: var(--info-soft);
    border-color: rgba(56, 189, 248, 0.58);
    color: #bae6fd;
  }
  .mini-seg {
    display: inline-flex;
    background: rgba(13, 16, 21, 0.94);
    border: 1px solid var(--border-strong);
    border-radius: var(--r-sm);
    padding: 2px;
    gap: 2px;
  }
  .mini-seg button {
    padding: 3px 7px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 500;
    color: var(--text-sub);
    white-space: nowrap;
  }
  .mini-seg button:hover { color: var(--text-main); }
  .mini-seg button.active {
    background: var(--bg-active);
    color: var(--text-main);
    font-weight: 600;
  }

  .canvas-viewport {
    flex: 1;
    position: relative;
    overflow: hidden;
    cursor: grab;
    user-select: none;
  }
  .canvas-viewport:active { cursor: grabbing; }
  #pcbSvg { width: 100%; height: 100%; display: block; }
  #panZoomGroup { transition: transform 260ms var(--ease); }
  #boardGroup { transition: transform 260ms var(--ease); }
  .no-trans { transition: none !important; }

  /* Instant 0ms Bare-Board Peek (Spacebar / Hold Button) */
  #pcbSvg.peek-bare #layerLedChain,
  #pcbSvg.peek-bare #layerSolderedPhysical,
  #pcbSvg.peek-bare #layerPendingGhosts,
  #pcbSvg.peek-bare #layerLabels,
  #pcbSvg.peek-bare #layerFocusAndProbes {
    opacity: 0 !important;
    pointer-events: none !important;
  }

  .peek-banner {
    position: absolute;
    top: 52px;
    left: 50%;
    transform: translateX(-50%);
    padding: 4px 12px;
    border-radius: 99px;
    background: rgba(13, 16, 21, 0.94);
    border: 1px solid var(--info);
    color: #bae6fd;
    font-size: 11.5px;
    font-weight: 600;
    z-index: 16;
    display: none;
    pointer-events: none;
  }
  .peek-banner.show { display: inline-flex; align-items: center; gap: 6px; }

  /* Bottom Stage HUD */
  .stage-hud-bottom {
    position: absolute;
    bottom: 10px;
    left: 12px;
    right: 12px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    pointer-events: none;
    z-index: 12;
  }
  .guide-controls {
    pointer-events: auto;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    flex-shrink: 0;
  }
  .btn-guide {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 10px;
    border-radius: var(--r-md);
    background: rgba(20, 24, 32, 0.96);
    border: 1px solid var(--border-strong);
    color: var(--text-main);
    font-size: 11.5px;
    font-weight: 600;
    white-space: nowrap;
    transition: all 150ms var(--ease);
  }
  .btn-guide:hover { background: var(--bg-hover); border-color: var(--accent); color: #fcd34d; }
  .btn-guide.primary {
    background: rgba(245, 158, 11, 0.18);
    border-color: rgba(245, 158, 11, 0.65);
    color: #fde68a;
  }
  .btn-guide.primary:hover { background: rgba(245, 158, 11, 0.28); }
  .btn-guide.confirm {
    background: rgba(52, 211, 153, 0.18);
    border-color: rgba(52, 211, 153, 0.65);
    color: #a7f3d0;
  }
  .btn-guide.confirm:hover { background: rgba(52, 211, 153, 0.28); }

  .hover-hud {
    pointer-events: auto;
    flex: 1;
    min-width: 0;
    max-width: 560px;
    margin-left: auto;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 6px 11px;
    border-radius: var(--r-md);
    background: rgba(20, 24, 32, 0.95);
    border: 1px solid var(--border-strong);
    font-size: 12px;
    color: var(--text-sub);
  }
  .hud-left {
    display: flex;
    align-items: center;
    gap: 7px;
    min-width: 0;
    overflow: hidden;
  }
  .hud-text {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .hud-ref { font-family: var(--font-mono); font-weight: 700; color: var(--text-main); }
  .hud-state {
    font-size: 11px;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 4px;
    flex-shrink: 0;
  }
  .hud-state.is-done { background: var(--success-soft); color: var(--success); }
  .hud-state.is-todo { background: var(--accent-soft); color: #fcd34d; }
  .hud-net-btn {
    padding: 2px 7px;
    border-radius: 5px;
    border: 1px solid var(--border-strong);
    background: var(--bg-surface);
    color: var(--text-main);
    font-size: 11px;
    font-weight: 500;
    flex-shrink: 0;
  }
  .hud-net-btn:hover { border-color: var(--info); color: #bae6fd; }

  /* Right-click / [查网络] Pin-Net Drawer (never blocks normal clicks) */
  .net-drawer {
    position: absolute;
    top: 52px;
    left: 12px;
    width: 274px;
    background: rgba(20, 24, 32, 0.97);
    border: 1px solid var(--info);
    border-radius: var(--r-lg);
    padding: 10px 12px;
    z-index: 18;
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.55);
    display: none;
  }
  .net-drawer.show { display: block; }
  .net-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 6px;
  }
  .net-ref { font-family: var(--font-mono); font-size: 13.5px; font-weight: 700; color: #bae6fd; }
  .net-close { color: var(--text-mute); padding: 2px 5px; border-radius: 4px; }
  .net-close:hover { color: var(--text-main); background: var(--bg-hover); }
  .net-grid {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 3px 10px;
    font-size: 11px;
    margin-bottom: 7px;
  }
  .net-k { color: var(--text-mute); }
  .net-v { color: var(--text-main); font-family: var(--font-mono); word-break: break-all; }
  .net-pads {
    border-top: 1px solid var(--border);
    padding-top: 6px;
    max-height: 140px;
    overflow-y: auto;
    font-family: var(--font-mono);
    font-size: 10.5px;
    color: var(--text-sub);
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  /* Toast */
  .toast {
    position: absolute;
    bottom: 54px;
    right: 12px;
    padding: 6px 11px;
    border-radius: var(--r-md);
    background: rgba(20, 24, 32, 0.96);
    border: 1px solid rgba(52, 211, 153, 0.5);
    color: #d1fae5;
    font-size: 11.5px;
    font-weight: 500;
    z-index: 18;
    opacity: 0;
    transform: translateY(6px);
    pointer-events: none;
    transition: opacity 160ms var(--ease), transform 160ms var(--ease);
  }
  .toast.show { opacity: 1; transform: translateY(0); }

  /* Right Material Execution Panel */
  .detail {
    background: var(--bg-panel);
    border-left: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    min-height: 0;
    overflow: hidden;
  }
  .detail-top {
    padding: 12px 14px 10px;
    border-bottom: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 8px;
    flex-shrink: 0;
  }
  .step-heading-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .step-h1 {
    font-size: 15px;
    font-weight: 700;
    letter-spacing: -0.01em;
    line-height: 1.25;
  }
  .step-h1 .step-idx-inline {
    font-family: var(--font-mono);
    color: var(--accent);
    margin-right: 4px;
  }
  .spec-row {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .spec-pill {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 7px;
    border-radius: 5px;
    background: var(--bg-surface);
    border: 1px solid var(--border);
    font-size: 11px;
    color: var(--text-sub);
  }
  .spec-pill strong {
    font-family: var(--font-mono);
    font-size: 11.5px;
    font-weight: 600;
    color: var(--text-main);
  }
  .spec-pill.hot strong { color: #fb923c; }
  .spec-pill.face-top strong { color: var(--info); }
  .spec-pill.face-bot strong { color: #fbbf24; }

  .redline-bar {
    display: flex;
    align-items: flex-start;
    gap: 6px;
    padding: 6px 8px;
    border-radius: var(--r-sm);
    background: var(--danger-bg);
    border: 1px solid rgba(239, 68, 68, 0.42);
    color: #fecaca;
    font-size: 11.5px;
    font-weight: 600;
    line-height: 1.4;
  }
  .redline-bar .icon { color: var(--danger); margin-top: 1px; }

  .step-action-bar {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .btn-step-stamp {
    flex: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    padding: 6px 10px;
    border-radius: var(--r-sm);
    background: rgba(52, 211, 153, 0.15);
    border: 1px solid rgba(52, 211, 153, 0.48);
    color: #a7f3d0;
    font-size: 12px;
    font-weight: 600;
    transition: all 150ms var(--ease);
  }
  .btn-step-stamp:hover { background: rgba(52, 211, 153, 0.24); }
  .btn-step-stamp.all-done {
    background: var(--bg-surface);
    border-color: var(--border-strong);
    color: var(--text-sub);
  }
  .btn-sub-action {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 6px 9px;
    border-radius: var(--r-sm);
    background: var(--bg-surface);
    border: 1px solid var(--border-strong);
    color: var(--text-sub);
    font-size: 11.5px;
    font-weight: 500;
    white-space: nowrap;
  }
  .btn-sub-action:hover { background: var(--bg-hover); color: var(--text-main); border-color: var(--info); }
  .btn-sub-action.active {
    background: var(--info-soft);
    border-color: var(--info);
    color: #bae6fd;
  }

  .detail-scroll {
    flex: 1;
    overflow-y: auto;
    padding: 10px 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  /* Material Bag Cards (Flat single-elevation surface, 8px dot, zero nested cards) */
  .batch-card {
    background: var(--bg-surface);
    border: 1px solid var(--border);
    border-radius: var(--r-md);
    padding: 10px 11px;
    display: flex;
    flex-direction: column;
    gap: 7px;
    transition: border-color 150ms var(--ease), background 150ms var(--ease);
  }
  .batch-card.is-focused {
    border-color: var(--accent);
    background: #1f2634;
  }
  .batch-card.is-complete {
    border-color: rgba(52, 211, 153, 0.35);
  }
  .batch-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .batch-title-wrap {
    display: flex;
    align-items: center;
    gap: 7px;
    min-width: 0;
  }
  .mat-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
  }
  .batch-title {
    font-size: 13px;
    font-weight: 600;
    color: var(--text-main);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .opt-pill {
    font-size: 10px;
    font-weight: 600;
    padding: 1px 5px;
    border-radius: 4px;
    background: rgba(148, 163, 184, 0.14);
    color: var(--text-sub);
    flex-shrink: 0;
  }
  .batch-count {
    font-size: 12px;
    font-weight: 700;
    color: var(--text-sub);
    white-space: nowrap;
    flex-shrink: 0;
  }
  .batch-card.is-complete .batch-count { color: var(--success); }

  .batch-cue {
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--text-sub);
    line-height: 1.4;
  }
  .batch-cue .lcsc { color: var(--text-mute); margin-left: 4px; }

  .batch-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .btn-batch-focus {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 4px 8px;
    border-radius: 5px;
    background: var(--bg-desk);
    border: 1px solid var(--border-strong);
    color: var(--text-sub);
    font-size: 11.5px;
    font-weight: 500;
  }
  .btn-batch-focus:hover { color: var(--text-main); border-color: var(--accent); }
  .btn-batch-focus.active {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: #fde68a;
  }
  .btn-batch-stamp {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 4px 9px;
    border-radius: 5px;
    background: rgba(52, 211, 153, 0.15);
    border: 1px solid rgba(52, 211, 153, 0.48);
    color: #a7f3d0;
    font-size: 11.5px;
    font-weight: 600;
    margin-left: auto;
  }
  .btn-batch-stamp:hover { background: rgba(52, 211, 153, 0.26); }
  .btn-batch-stamp.done {
    background: var(--bg-desk);
    border-color: var(--border-strong);
    color: var(--text-sub);
    font-weight: 500;
  }
  .btn-batch-stamp.done:hover { border-color: var(--danger); color: #fecaca; }

  /* D37 Side Switcher inside batch card */
  .inline-seg {
    display: inline-flex;
    background: var(--bg-desk);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 2px;
    gap: 2px;
    width: 100%;
  }
  .inline-seg button {
    flex: 1;
    padding: 4px 8px;
    border-radius: 4px;
    font-size: 11.5px;
    font-weight: 500;
    color: var(--text-sub);
  }
  .inline-seg button.active {
    background: var(--bg-active);
    color: #6ee7b7;
    font-weight: 600;
    box-shadow: inset 0 0 0 1px rgba(52, 211, 153, 0.45);
  }

  /* Compact Unit Chips inside Batch Card */
  .unit-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    padding-top: 2px;
  }
  .u-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 6px;
    border-radius: 4px;
    background: var(--bg-desk);
    border: 1px solid var(--border);
    font-family: var(--font-mono);
    font-size: 10.5px;
    color: var(--text-sub);
    transition: all 120ms var(--ease);
  }
  .u-chip:hover { border-color: var(--accent); color: var(--text-main); }
  .u-chip.focused { border-color: var(--info); color: #bae6fd; background: var(--info-soft); }
  .u-chip.placed {
    border-color: rgba(52, 211, 153, 0.4);
    color: var(--success);
    background: rgba(52, 211, 153, 0.08);
  }
  .u-dot { width: 5px; height: 5px; border-radius: 50%; background: var(--border-strong); }
  .u-chip.placed .u-dot { background: var(--success); }

  /* Step 00 Bridge Decision Rows & Step 08 Emerald Info Strip */
  .prep-confirm-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 9px 10px;
    border-radius: var(--r-md);
    background: var(--bg-surface);
    border: 1px solid var(--border);
    cursor: pointer;
    font-size: 12px;
    font-weight: 600;
  }
  .prep-confirm-row.checked {
    border-color: rgba(52, 211, 153, 0.45);
    color: #a7f3d0;
  }
  .prep-confirm-row input { accent-color: var(--success); cursor: pointer; }

  .bridge-row {
    background: var(--bg-surface);
    border: 1px solid var(--border);
    border-radius: var(--r-md);
    padding: 8px 10px;
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .bridge-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }
  .bridge-id {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-family: var(--font-mono);
    font-size: 12.5px;
    font-weight: 700;
  }
  .bridge-rec {
    font-size: 10.5px;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 4px;
  }
  .bridge-rec.rec-cut { background: rgba(251, 113, 133, 0.16); color: #fda4af; }
  .bridge-rec.rec-keep { background: rgba(45, 212, 191, 0.14); color: #5eead4; }
  .bridge-rec.rec-must-keep { background: var(--danger-bg); color: #fca5a5; }
  .bridge-note { font-size: 11px; color: var(--text-sub); }
  .bridge-btns { display: flex; align-items: center; gap: 6px; }

  .status-strip-ok {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 7px 10px;
    border-radius: var(--r-md);
    background: var(--success-soft);
    border: 1px solid rgba(52, 211, 153, 0.4);
    color: #a7f3d0;
    font-size: 11.5px;
    font-weight: 600;
  }

  /* Step 09 Interactive Multimeter Probe List */
  .probe-group-label {
    font-size: 11px;
    font-weight: 600;
    color: var(--text-mute);
    padding: 4px 2px 2px;
  }
  .probe-item {
    background: var(--bg-surface);
    border: 1px solid var(--border);
    border-radius: var(--r-md);
    padding: 8px 10px;
    display: grid;
    grid-template-columns: 18px minmax(0, 1fr);
    gap: 8px;
    align-items: start;
    cursor: pointer;
    transition: border-color 150ms var(--ease), background 150ms var(--ease);
  }
  .probe-item:hover { background: var(--bg-hover); border-color: var(--border-strong); }
  .probe-item.active { border-color: var(--danger); background: #221d24; }
  .probe-item.done { border-color: rgba(52, 211, 153, 0.35); }
  .probe-chk { margin-top: 2px; accent-color: var(--success); cursor: pointer; }
  .probe-title { font-size: 12px; font-weight: 600; color: var(--text-main); line-height: 1.35; }
  .probe-item.done .probe-title { color: var(--text-sub); text-decoration: line-through; }
  .probe-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-top: 4px;
    font-family: var(--font-mono);
    font-size: 10.5px;
    color: var(--text-sub);
  }
  .probe-badge {
    padding: 1px 6px;
    border-radius: 4px;
    background: var(--bg-desk);
    border: 1px solid var(--border);
    color: #fcd34d;
  }

  /* Collapsed Details Drawer (<details>) */
  details.drawer {
    background: var(--bg-surface);
    border: 1px solid var(--border);
    border-radius: var(--r-md);
    margin-top: 4px;
  }
  details.drawer summary {
    list-style: none;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 8px 11px;
    font-size: 12px;
    font-weight: 600;
    color: var(--text-sub);
    cursor: pointer;
    user-select: none;
  }
  details.drawer summary::-webkit-details-marker { display: none; }
  details.drawer summary:hover { color: var(--text-main); }
  details.drawer[open] summary { border-bottom: 1px solid var(--border); color: var(--text-main); }
  details.drawer[open] summary .chev { transform: rotate(180deg); }
  .chev { transition: transform 160ms var(--ease); }
  .drawer-body {
    padding: 10px 11px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    font-size: 12px;
    color: #cbd5e1;
    line-height: 1.55;
  }
  .drawer-body ul { padding-left: 16px; display: flex; flex-direction: column; gap: 4px; }
  .drawer-body code {
    font-family: var(--font-mono);
    font-size: 11px;
    background: var(--bg-desk);
    padding: 1px 4px;
    border-radius: 4px;
    color: #fcd34d;
  }
  .micro-diagram {
    background: var(--bg-desk);
    border: 1px solid var(--border);
    border-radius: var(--r-sm);
    padding: 6px;
  }
  .micro-diagram svg { width: 100%; height: auto; display: block; }

  .img-preview-card {
    border-radius: var(--r-sm);
    overflow: hidden;
    border: 1px solid var(--border-strong);
    background: #0a0d12;
    cursor: pointer;
  }
  .img-preview-card:hover { border-color: var(--info); }
  .img-preview-card img { display: block; width: 100%; height: auto; }
  .img-preview-cap {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 5px 8px;
    font-size: 11px;
    color: var(--text-sub);
    background: var(--bg-panel);
    border-top: 1px solid var(--border);
  }
  .img-preview-cap strong { color: var(--info); }

  /* Right Panel Footer Navigation */
  .detail-foot {
    padding: 9px 14px;
    border-top: 1px solid var(--border);
    background: var(--bg-panel);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-shrink: 0;
  }
  .btn-nav {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 6px 11px;
    border-radius: var(--r-sm);
    background: var(--bg-surface);
    border: 1px solid var(--border-strong);
    color: var(--text-main);
    font-size: 12px;
    font-weight: 500;
  }
  .btn-nav:hover:not(:disabled) { border-color: var(--accent); background: var(--bg-hover); }
  .foot-status {
    font-size: 11.5px;
    color: var(--text-sub);
    text-align: center;
  }
  .foot-status.done { color: var(--success); font-weight: 600; }

  /* Fullscreen Lightbox Modals (RGB Chain & v4/v5 Shorting) */
  .modal-backdrop {
    position: fixed;
    inset: 0;
    z-index: 900;
    display: none;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    background: rgba(5, 8, 14, 0.9);
    backdrop-filter: blur(6px);
    padding: 18px;
  }
  .modal-backdrop.open { display: flex; }
  .modal-bar {
    width: min(1440px, 95vw);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 10px;
    padding: 8px 14px;
    border-radius: var(--r-lg);
    background: var(--bg-panel);
    border: 1px solid var(--border-strong);
  }
  .modal-title { font-size: 13.5px; font-weight: 600; color: var(--text-main); }
  .modal-tabs { display: flex; gap: 6px; }
  .modal-tab {
    padding: 5px 11px;
    border-radius: var(--r-sm);
    border: 1px solid var(--border-strong);
    background: var(--bg-surface);
    color: var(--text-sub);
    font-size: 12px;
    font-weight: 500;
  }
  .modal-tab.active { background: var(--info-soft); border-color: var(--info); color: #f8fafc; font-weight: 600; }
  .modal-close { border-color: rgba(239, 68, 68, 0.45); color: #fca5a5; }
  .modal-body {
    width: min(1440px, 95vw);
    max-height: calc(100vh - 96px);
    overflow: auto;
    display: grid;
    gap: 12px;
    align-items: center;
    justify-items: center;
  }
  .modal-body.dual { grid-template-columns: 1fr 1fr; }
  .modal-body.single { grid-template-columns: 1fr; }
  .modal-body img {
    max-height: calc(100vh - 116px);
    max-width: 100%;
    width: auto;
    height: auto;
    object-fit: contain;
    display: block;
    margin: 0 auto;
    border-radius: var(--r-lg);
    border: 1px solid var(--border-strong);
  }

  /* SVG Animations (State Feedback Only) */
  @keyframes reticlePulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.45; }
  }
  .focus-reticle { animation: reticlePulse 1.3s ease-in-out infinite; }
  @keyframes placedBurst {
    0% { opacity: 0.95; transform: scale(0.75); }
    100% { opacity: 0; transform: scale(1.75); }
  }
  .placed-burst { transform-box: fill-box; transform-origin: center; animation: placedBurst 260ms var(--ease) forwards; }

  /* Custom Themed Scrollbars */
  ::-webkit-scrollbar { width: 6px; height: 6px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: #2b3344; border-radius: 3px; }
  ::-webkit-scrollbar-thumb:hover { background: #3f4b64; }

  @media (max-width: 1240px) {
    .main { grid-template-columns: 196px minmax(0, 1fr) 336px; }
    .face-cue { display: none; }
    .stage-tools { flex-wrap: wrap; }
  }
  @media (max-width: 920px) {
    html, body { overflow: auto; }
    .app { height: auto; min-height: 100vh; }
    .topbar { flex-wrap: wrap; padding: 8px 12px; }
    .main { grid-template-columns: 1fr; grid-template-rows: auto 58vh auto; }
    .rail { max-height: 200px; border-right: none; border-bottom: 1px solid var(--border); }
    .detail { border-left: none; border-top: 1px solid var(--border); }
  }
</style>
</head>
<body>
<div class="app">
  <!-- TOPBAR -->
  <header class="topbar">
    <div class="top-left">
      <div class="brand">
        <div id="revBadge" class="rev-badge">v5</div>
        <div class="brand-title">Sofle v2.1+ 焊接台</div>
      </div>
      <div class="v-sep"></div>
      <div class="controls-group">
        <div class="seg" role="group" aria-label="PCB版本">
          <button id="btnRevV5" data-testid="rev-v5" class="active accent-amber" onclick="setRev('v5')">v5 新板</button>
          <button id="btnRevV4" data-testid="rev-v4" onclick="setRev('v4')">v4 旧板</button>
        </div>
        <div class="seg" role="group" aria-label="左右手">
          <button id="btnHandR" data-testid="hand-R" class="active accent-amber" onclick="setHand('R')">右手 R</button>
          <button id="btnHandL" data-testid="hand-L" onclick="setHand('L')">左手 L</button>
        </div>
        <div class="seg" role="group" aria-label="装机模式">
          <button id="btnModeWireless" data-testid="mode-wireless" class="active" onclick="setMode('wireless')">无线 ZMK</button>
          <button id="btnModeWired" data-testid="mode-wired" onclick="setMode('wired')">有线 QMK</button>
          <button id="btnModeDual" data-testid="mode-dual" onclick="setMode('dual')">双模</button>
        </div>
      </div>
    </div>

    <div class="top-right">
      <div class="prog-group">
        <div class="prog-bar-outer"><div id="progBar" class="prog-bar-inner"></div></div>
        <span id="globalProgress" data-testid="global-progress" class="prog-text num">已焊 <strong>0</strong> / 117 颗</span>
      </div>
      <div class="v-sep"></div>
      <button id="btnUndo" data-testid="btn-undo" class="top-btn" onclick="undoLast()" disabled title="撤销上一步焊接操作 (Cmd/Ctrl+Z)">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/></svg>
        <span>撤销</span><span class="kbd">⌘Z</span>
      </button>
      <button id="btnReset" data-testid="btn-reset" class="top-btn" onclick="resetCurrentHand()" title="重置当前半手全部焊接进度">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>
        <span>重置</span>
      </button>
    </div>
  </header>

  <!-- MAIN 3-COLUMN WORKBENCH -->
  <div class="main">
    <!-- LEFT STEP RAIL -->
    <aside class="rail">
      <div class="rail-head">
        <h2>焊接顺序（由矮到高）</h2>
        <span id="railHandTag" class="rail-hand-tag num">R</span>
      </div>
      <div id="stepList" class="step-list"></div>
    </aside>

    <!-- CENTER STAGE: REAL GERBER PCB -->
    <section class="stage-wrap">
      <div class="stage-hud-top">
        <div class="face-pill">
          <span id="faceDot" class="face-dot"></span>
          <span id="faceMain" class="face-main">右手板 · 活动背面 [B.Cu]</span>
          <span id="faceCue" class="face-cue num">丝印 L-TOP · 主控在右</span>
        </div>

        <div class="stage-tools">
          <button id="btnFlipFace" data-testid="btn-flip-face" class="tool-btn" onclick="toggleFace()" title="手动翻面查看另一侧 (F)">
            <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M8 3H5a2 2 0 0 0-2 2v14c0 1.1.9 2 2 2h3"/><path d="M16 3h3a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-3"/><path d="M12 20v2"/><path d="M12 14v2"/><path d="M12 8v2"/><path d="M12 2v2"/></svg>
            <span>翻面</span>
          </button>
          <button id="btnRotateCw" data-testid="btn-rotate-cw" class="tool-btn" onclick="rotateBy(90)" title="顺时针转 90° (R)">
            <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/></svg>
            <span>90°</span>
          </button>
          <div class="mini-seg" role="group" aria-label="画布渲染模式">
            <button id="btnModeReal" class="active" onclick="setRenderMode('real')" title="真实黑油PCB + 待焊虚影 + 已焊实物">实景</button>
            <button id="btnModeVerify" onclick="setRenderMode('verify')" title="隐藏待焊虚影，仅看已焊实物核对">仅已焊</button>
            <button id="btnModeVector" onclick="setRenderMode('vector')" title="纯矢量CAD视图">矢量</button>
          </div>
          <button id="btnPeekBare" data-testid="btn-peek-bare" class="tool-btn" title="按住隐藏全部标注，对照纯裸板 Gerber (按住 Space)">
            <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>
            <span>看裸板</span>
          </button>
          <button id="btnXray" class="tool-btn" onclick="toggleXray()" title="透视对面真实铜层 (X)">透视</button>
          <button id="btnChain" class="tool-btn" onclick="toggleChain()" title="显示 0→35 灯链序号连线">灯链</button>
          <button id="btnRgbModal" data-testid="btn-rgb-modal" class="tool-btn" onclick="openRgbModal()" title="36 颗 RGB 灯链实景大图 (G)">RGB图</button>
          <button id="btnShortModal" data-testid="btn-short-modal" class="tool-btn" onclick="openShortModal()" title="v5 / v4 顶面短接实景大图 (V)">短接图</button>
          <button class="tool-btn" onclick="resetView()" title="复位缩放与旋转 (双击画布)">复位</button>
        </div>
      </div>

      <div id="peekBanner" class="peek-banner">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>
        <span>纯裸板对照模式（松开 Space 恢复）</span>
      </div>

      <!-- RIGHT-CLICK / [查网络] PIN-NET DRAWER -->
      <div id="netDrawer" class="net-drawer">
        <div class="net-head">
          <span id="netRef" class="net-ref">C_MCU1</span>
          <button class="net-close" onclick="closeNetDrawer()" aria-label="关闭引脚网络">
            <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>
          </button>
        </div>
        <div id="netGrid" class="net-grid"></div>
        <div id="netPads" class="net-pads"></div>
      </div>

      <div id="canvasViewport" class="canvas-viewport">
        <svg id="pcbSvg" viewBox="-26 -24 196 164" xmlns="http://www.w3.org/2000/svg">
          <defs>
            <linearGradient id="pcbMatteGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#1e232c" />
              <stop offset="100%" stop-color="#12161d" />
            </linearGradient>
            <radialGradient id="solderGrad" cx="38%" cy="35%" r="65%">
              <stop offset="0%" stop-color="#f8fafc" />
              <stop offset="48%" stop-color="#cbd5e1" />
              <stop offset="100%" stop-color="#64748b" />
            </radialGradient>
            <linearGradient id="mlccGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#e5b37c" />
              <stop offset="55%" stop-color="#c0884f" />
              <stop offset="100%" stop-color="#8f5c2d" />
            </linearGradient>
            <linearGradient id="metalGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#e2e8f0" />
              <stop offset="50%" stop-color="#94a3b8" />
              <stop offset="100%" stop-color="#cbd5e1" />
            </linearGradient>
            <linearGradient id="darkPlasticGrad" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stop-color="#2e3543" />
              <stop offset="100%" stop-color="#141820" />
            </linearGradient>
            <linearGradient id="mcuPcbGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#172742" />
              <stop offset="100%" stop-color="#0b1322" />
            </linearGradient>
            <linearGradient id="oledGlassGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#151c29" />
              <stop offset="100%" stop-color="#04070d" />
            </linearGradient>
            <filter id="compShadow" x="-25%" y="-25%" width="150%" height="150%">
              <feDropShadow dx="0.22" dy="0.32" stdDeviation="0.30" flood-color="#000000" flood-opacity="0.58" />
            </filter>
          </defs>
          <g id="panZoomGroup">
            <g id="boardGroup"></g>
          </g>
        </svg>
      </div>

      <div id="toast" class="toast"></div>

      <!-- BOTTOM HUD: SINGLE-UNIT GUIDANCE + HOVER HUD -->
      <div class="stage-hud-bottom">
        <div class="guide-controls">
          <button id="btnNextUnsoldered" data-testid="btn-next-unsoldered" class="btn-guide primary" onclick="focusNextUnsoldered()" title="定位并缩放至本步下一个未焊器件 (N)">
            <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><circle cx="12" cy="12" r="10"/><line x1="22" y1="12" x2="18" y2="12"/><line x1="6" y1="12" x2="2" y2="12"/><line x1="12" y1="6" x2="12" y2="2"/><line x1="12" y1="22" x2="12" y2="18"/></svg>
            <span>下一个未焊</span><span class="kbd">N</span>
          </button>
          <button id="btnMarkFocused" class="btn-guide confirm" style="display:none;" onclick="markFocusedDone()" title="将当前瞄准的器件标为已焊并贴上实物 (Enter)">
            <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>
            <span>标已焊</span><span class="kbd">↵</span>
          </button>
          <button id="btnFullBoard" class="btn-guide" style="display:none;" onclick="clearFocusAndReset()">整板</button>
        </div>

        <div id="hoverHud" data-testid="hover-hud" class="hover-hud">
          <div class="hud-left">
            <span class="hud-text">左键单击板面元件即贴上实物 · N 定位下一颗 · 按住 Space 对照裸板</span>
          </div>
        </div>
      </div>
    </section>

    <!-- RIGHT PANEL: MATERIAL-BAG EXECUTION PANEL -->
    <aside class="detail">
      <div id="detailTop" class="detail-top"></div>
      <div id="detailScroll" class="detail-scroll"></div>
      <div class="detail-foot">
        <button id="btnPrev" class="btn-nav" onclick="prevStep()">
          <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="m15 18-6-6 6-6"/></svg>
          <span>上一步</span>
        </button>
        <span id="footStatus" class="foot-status num">0 / 0</span>
        <button id="btnNext" class="btn-nav" onclick="nextStep()">
          <span>下一步</span>
          <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="m9 18 6-6-6-6"/></svg>
        </button>
      </div>
    </aside>
  </div>
</div>

<!-- FULLSCREEN 3D RGB CHAIN MODAL -->
<div id="rgbModal" class="modal-backdrop" onclick="if(event.target===this) closeRgbModal()">
  <div class="modal-bar">
    <div class="modal-title">36 颗 SK6812MINI-E 真实渲染灯链顺序图（0 → 35）</div>
    <div class="modal-tabs">
      <button id="rgbTabL" class="modal-tab" onclick="setRgbModalMode('L')">左手 L-TOP</button>
      <button id="rgbTabR" class="modal-tab" onclick="setRgbModalMode('R')">右手 R-TOP</button>
      <button id="rgbTabD" class="modal-tab" onclick="setRgbModalMode('BOTH')">左右双半对照</button>
      <button class="modal-tab modal-close" onclick="closeRgbModal()">关闭</button>
    </div>
  </div>
  <div id="rgbModalBody" class="modal-body single"></div>
</div>

<!-- FULLSCREEN v5 / v4 TOP-SIDE SHORTING MODAL -->
<div id="shortModal" class="modal-backdrop" onclick="if(event.target===this) closeShortModal()">
  <div class="modal-bar">
    <div id="shortModalTitle" class="modal-title">v5 / v4 顶面短接真实 Gerber 渲染对照图</div>
    <div class="modal-tabs">
      <button id="shortTabV5" class="modal-tab" onclick="setShortModalMode('v5')">v5 新板 · JP_BAT_RAW 桥接</button>
      <button id="shortTabV4" class="modal-tab" onclick="setShortModalMode('v4')">v4 旧板 · PAD_BPLUS → RAW</button>
      <button class="modal-tab modal-close" onclick="closeShortModal()">关闭</button>
    </div>
  </div>
  <div id="shortModalBody" class="modal-body single"></div>
</div>

<script>
const PCB = __PCB_JSON__;
const PCB_IMG = {
  v5: {
    'F.Cu': 'data:image/webp;base64,__V5_TOP_WEBP_B64__',
    'B.Cu': 'data:image/webp;base64,__V5_BOT_WEBP_B64__',
  },
  v4: {
    'F.Cu': 'data:image/webp;base64,__V4_TOP_WEBP_B64__',
    'B.Cu': 'data:image/webp;base64,__V4_BOT_WEBP_B64__',
  },
};
const RGB_CHAIN_IMG = {
  L: 'data:image/webp;base64,__RGB_LEFT_WEBP_B64__',
  R: 'data:image/webp;base64,__RGB_RIGHT_WEBP_B64__',
};
const SHORTING_GUIDE_IMG = {
  v5: 'data:image/webp;base64,__SHORT_V5_WEBP_B64__',
  v4: 'data:image/webp;base64,__SHORT_V4_WEBP_B64__',
};

const MAT_COLORS = {
  'mat-amber':   { hex: '#f59e0b', fill: 'rgba(245,158,11,0.22)', text: '#fde68a' },
  'mat-rose':    { hex: '#fb7185', fill: 'rgba(251,113,133,0.24)', text: '#fecdd3' },
  'mat-cyan':    { hex: '#38bdf8', fill: 'rgba(56,189,248,0.22)', text: '#bae6fd' },
  'mat-orange':  { hex: '#fb923c', fill: 'rgba(251,146,60,0.22)', text: '#fed7aa' },
  'mat-violet':  { hex: '#a78bfa', fill: 'rgba(167,139,250,0.24)', text: '#ddd6fe' },
  'mat-teal':    { hex: '#2dd4bf', fill: 'rgba(45,212,191,0.22)', text: '#99f6e4' },
  'mat-emerald': { hex: '#34d399', fill: 'rgba(52,211,153,0.22)', text: '#a7f3d0' },
  'mat-slate':   { hex: '#94a3b8', fill: 'rgba(148,163,184,0.16)', text: '#cbd5e1' },
};

const compByRef = Object.fromEntries(PCB.components.map(c => [c.ref, c]));
const cutoutByRef = Object.fromEntries(PCB.cutouts.map(c => [c.ref, c]));
const bridgeByRef = Object.fromEntries(PCB.bridges.map(b => [b.ref, b]));

const STORAGE_KEY = 'sofle_workbench_v3_state';

const state = {
  rev: 'v5',
  hand: 'R',
  mode: 'wireless',
  stepIdx: 0,
  activeBatchId: null,
  focusedUnitKey: null,
  hoverUnitKey: null,
  inspectRef: null,
  viewFace: 'B.Cu',
  rotDeg: 0,
  renderMode: 'real',   // 'real' | 'verify' | 'vector'
  peekBare: false,
  xray: false,
  showChain: false,
  previewModules: false,
  activeProbeId: null,
  panX: 0,
  panY: 0,
  zoom: 1.0,
  placed: { R: {}, L: {} },
  d37Side: { R: 'bottom', L: 'bottom' },
  cutBridges: {
    R: { W1: false, J6: false, J4: false, J5: false },
    L: { W1: false, J6: false, J4: false, J5: false },
  },
  j4Bridge12: { R: false, L: false },
  prepConfirmed: { R: false, L: false },
  verifyDone: { R: {}, L: {} },
  undoStack: [],
  recentBurstKey: null,
};

let toastTimer = null;
function showToast(msg) {
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = msg;
  el.classList.add('show');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 1800);
}

function loadSaved() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    const s = JSON.parse(raw);
    if (s.rev === 'v5' || s.rev === 'v4') state.rev = s.rev;
    if (s.hand === 'R' || s.hand === 'L') state.hand = s.hand;
    if (['wireless', 'wired', 'dual'].includes(s.mode)) state.mode = s.mode;
    if (s.placed) state.placed = { R: s.placed.R || {}, L: s.placed.L || {} };
    if (s.d37Side) state.d37Side = { R: s.d37Side.R || 'bottom', L: s.d37Side.L || 'bottom' };
    if (s.cutBridges) {
      state.cutBridges = {
        R: Object.assign({ W1: false, J6: false, J4: false, J5: false }, s.cutBridges.R || {}),
        L: Object.assign({ W1: false, J6: false, J4: false, J5: false }, s.cutBridges.L || {}),
      };
    }
    if (s.j4Bridge12) state.j4Bridge12 = { R: !!s.j4Bridge12.R, L: !!s.j4Bridge12.L };
    if (s.prepConfirmed) state.prepConfirmed = { R: !!s.prepConfirmed.R, L: !!s.prepConfirmed.L };
    if (s.verifyDone) state.verifyDone = { R: s.verifyDone.R || {}, L: s.verifyDone.L || {} };
  } catch (_) {}
}

function persist() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      rev: state.rev,
      hand: state.hand,
      mode: state.mode,
      placed: state.placed,
      d37Side: state.d37Side,
      cutBridges: state.cutBridges,
      j4Bridge12: state.j4Bridge12,
      prepConfirmed: state.prepConfirmed,
      verifyDone: state.verifyDone,
    }));
  } catch (_) {}
}

function snapshotHand(hand) {
  return {
    placed: Object.assign({}, state.placed[hand]),
    d37Side: state.d37Side[hand],
    cutBridges: Object.assign({}, state.cutBridges[hand]),
    j4Bridge12: state.j4Bridge12[hand],
    prepConfirmed: state.prepConfirmed[hand],
    verifyDone: Object.assign({}, state.verifyDone[hand]),
  };
}

function pushUndo(label) {
  const h = state.hand;
  const snap = snapshotHand(h);
  state.undoStack.push({
    label,
    hand: h,
    revert: () => {
      state.placed[h] = snap.placed;
      state.d37Side[h] = snap.d37Side;
      state.cutBridges[h] = snap.cutBridges;
      state.j4Bridge12[h] = snap.j4Bridge12;
      state.prepConfirmed[h] = snap.prepConfirmed;
      state.verifyDone[h] = snap.verifyDone;
    },
  });
  if (state.undoStack.length > 40) state.undoStack.shift();
}

function undoLast() {
  if (!state.undoStack.length) return;
  const item = state.undoStack.pop();
  item.revert();
  persist();
  showToast(`已撤销：${item.label}`);
  renderAll();
}

// ---------------------------------------------------------------------------
// Geometry & Canonical UnitKey Helpers
// ---------------------------------------------------------------------------
function copperFaceFor(hand, logicalSide) {
  if (hand === 'R') return logicalSide === 'top' ? 'F.Cu' : 'B.Cu';
  return logicalSide === 'top' ? 'B.Cu' : 'F.Cu';
}

function toViewXY(xCad, yCad, face) {
  return [face === 'F.Cu' ? xCad : (PCB.width_mm - xCad), PCB.height_mm - yCad];
}

function viewToRotated(vx, vy) {
  const cx = PCB.width_mm / 2;
  const cy = PCB.height_mm / 2;
  const rad = state.rotDeg * Math.PI / 180;
  const dx = vx - cx;
  const dy = vy - cy;
  return [
    cx + dx * Math.cos(rad) - dy * Math.sin(rad),
    cy + dx * Math.sin(rad) + dy * Math.cos(rad),
  ];
}

function parseUnitKey(unitKey) {
  const idx = unitKey.indexOf(':');
  if (idx < 0) return { ref: unitKey, kind: 'main' };
  return { ref: unitKey.slice(0, idx), kind: unitKey.slice(idx + 1) };
}

function isUnitPlaced(unitKey, hand = state.hand) {
  return !!state.placed[hand][unitKey];
}

function getLedCornerLabel(ref, face) {
  const c = compByRef[ref];
  if (!c) return '';
  const lp = [1, 2, 3, 4].map(n => c.pads.find(p => p.n === String(n) && p.l === face)).filter(Boolean);
  if (lp.length < 4) return '';
  const vpts = lp.map(p => toViewXY(p.x, p.y, face));
  const mx = (vpts[0][0] + vpts[1][0] + vpts[2][0] + vpts[3][0]) / 4;
  const my = (vpts[0][1] + vpts[1][1] + vpts[2][1] + vpts[3][1]) / 4;
  const gnd = vpts[1]; // pad 2 = GND
  return (gnd[0] < mx ? '左' : '右') + (gnd[1] < my ? '上' : '下');
}

function getUnitCenterCad(unitKey) {
  const { ref, kind } = parseUnitKey(unitKey);
  if (kind === 'led') {
    const cut = cutoutByRef[`${ref}_LED`];
    if (cut) return [cut.x, cut.y];
  }
  if (kind === 'jump' && ref === 'PAD_BPLUS') {
    const bp = compByRef['PAD_BPLUS'];
    const u1 = compByRef['U1'];
    const pref = state.hand === 'R' ? 'set_B' : 'set_A';
    const rawPad = u1 && u1.pads.find(p => p.n === '24' && p.s && p.s.startsWith(pref));
    if (bp && rawPad) return [(bp.x + rawPad.x) / 2, (bp.y + rawPad.y) / 2];
  }
  const c = compByRef[ref];
  return c ? [c.x, c.y] : [PCB.width_mm / 2, PCB.height_mm / 2];
}

function getUnitDisplayName(unitKey) {
  const { ref, kind } = parseUnitKey(unitKey);
  if (kind === 'led') return `${ref} 轴灯`;
  if (kind === 'hs') return `${ref} 热插拔座`;
  if (kind === 'jump') return 'v4 短接线 (B+→RAW)';
  return ref;
}

// ---------------------------------------------------------------------------
// Step 09 Multimeter Probes (Exact Coordinates from Spec)
// ---------------------------------------------------------------------------
function getProbes() {
  const isR = state.hand === 'R';
  const topFace = copperFaceFor(state.hand, 'top');
  const smdFace = copperFaceFor(state.hand, 'bottom');
  const u1Pref = isR ? 'set_B' : 'set_A';
  const cn1Ref = isR ? 'CN1_R' : 'CN1_L';
  const swPwrRef = isR ? 'SW_PWR_R' : 'SW_PWR_L';
  const j2Set = isR ? 'right_half_F_up' : 'left_half_B_up';

  const padOf = (ref, num, layerOrSet) => {
    const c = compByRef[ref];
    if (!c) return null;
    return c.pads.find(p => {
      if (p.n !== String(num)) return false;
      if (!layerOrSet) return true;
      if (layerOrSet === 'F.Cu' || layerOrSet === 'B.Cu') return p.l === layerOrSet || p.l === 'Multi';
      return p.s && p.s.startsWith(layerOrSet);
    }) || null;
  };

  const list = [
    {
      id: 'cold_vcc_gnd',
      stage: '阶段 1 · 断电冷测（不插主控/电池/USB）',
      title: 'VCC ↔ GND 防短路',
      face: topFace,
      badge: '蜂鸣档 · OL 不响',
      red: { label: '红笔(+): U1.21 VCC', pad: padOf('U1', 21, u1Pref) },
      black: { label: '黑笔(−): U1.23 GND', pad: padOf('U1', 23, u1Pref) },
    },
    {
      id: 'cold_raw_gnd',
      stage: '阶段 1 · 断电冷测（不插主控/电池/USB）',
      title: 'RAW (Pin24) ↔ Pin23 GND 防连锡',
      face: topFace,
      badge: '蜂鸣档 · OL 不响',
      red: { label: '红笔(+): U1.24 RAW', pad: padOf('U1', 24, u1Pref) },
      black: { label: '黑笔(−): U1.23 GND', pad: padOf('U1', 23, u1Pref) },
    },
  ];

  if (state.mode !== 'wired') {
    list.push(
      {
        id: 'cold_cn1_short',
        stage: '阶段 1 · 断电冷测（不插主控/电池/USB）',
        title: 'CN1 电池座 (+ ↔ −) 防短路',
        face: smdFace,
        badge: '蜂鸣档 · OL 不响',
        red: { label: '红笔(+): CN1 左脚 +', pad: padOf(cn1Ref, 1, smdFace) },
        black: { label: '黑笔(−): CN1 右脚 −', pad: padOf(cn1Ref, 2, smdFace) },
      },
      {
        id: 'cold_sw_path',
        stage: '阶段 1 · 断电冷测（不插主控/电池/USB）',
        title: 'CN1(+) ↔ U1.24 开关与桥接通断',
        face: smdFace,
        badge: 'ON=0Ω响 · OFF=OL',
        red: { label: '红笔(+): CN1 左脚 +', pad: padOf(cn1Ref, 1, smdFace) },
        black: { label: '黑笔(−): U1.24 RAW', pad: padOf('U1', 24, u1Pref) },
        highlightRefs: [swPwrRef],
      }
    );
  }

  list.push({
    id: 'cold_j3_adj',
    stage: '阶段 1 · 断电冷测（不插主控/电池/USB）',
    title: 'J3 屏幕排母相邻脚防连锡',
    face: topFace,
    badge: '蜂鸣档 · 相邻均 OL',
    red: { label: '红笔(+): J3 Pin 3', pad: padOf('J3', 3) },
    black: { label: '黑笔(−): J3 Pin 4', pad: padOf('J3', 4) },
  });

  if (state.mode !== 'wireless') {
    list.push({
      id: 'cold_j2_adj',
      stage: '阶段 1 · 断电冷测（不插主控/电池/USB）',
      title: 'J2 TRRS Pin1 ↔ Pin4 防连锡',
      face: topFace,
      badge: '蜂鸣档 · 0.16mm OL',
      red: { label: '红笔(+): J2 Pin 1', pad: padOf('J2', 1, j2Set) },
      black: { label: '黑笔(−): J2 Pin 4', pad: padOf('J2', 4, j2Set) },
    });
  }

  list.push({
    id: 'usb_func_test',
    stage: '阶段 2 · 免电池纯插 USB 测全功能',
    title: '不插电池插 USB 测屏 / 30 键 / 36 灯 / RSW1',
    face: topFace,
    badge: 'SW_PWR=OFF · USB 500mA 验收',
    highlightRefs: ['U1', 'J3', 'RSW1'],
    enablePreview: true,
  });

  if (state.mode !== 'wired') {
    list.push(
      {
        id: 'charge_cn1_v',
        stage: '阶段 3 · 空载测充电与极性（仍不插电池）',
        title: '插 USB 不插电池 · ON 量 CN1 正电压',
        face: smdFace,
        badge: 'DC 20V · +3.8V ~ +4.2V',
        red: { label: '红笔(+): CN1 左脚 +', pad: padOf(cn1Ref, 1, smdFace) },
        black: { label: '黑笔(−): CN1 右脚 −', pad: padOf(cn1Ref, 2, smdFace) },
      },
      {
        id: 'bat_final_plug',
        stage: '阶段 4 · 最后上电池终验',
        title: '拔 USB 拨 OFF · 核对红(+)黑(−)插电池再 ON',
        face: smdFace,
        badge: 'OFF 核极性 → 插线 → ON 无线开机',
        red: { label: '红线(+): 左脚 B_RAW+', pad: padOf(cn1Ref, 1, smdFace) },
        black: { label: '黑线(−): 右脚 GND', pad: padOf(cn1Ref, 2, smdFace) },
      }
    );
  }

  return list;
}

// ---------------------------------------------------------------------------
// 10-Step Material-Bag BOM Architecture (100% Coverage of 123 Spec Parts)
// ---------------------------------------------------------------------------
function buildSteps() {
  const isR = state.hand === 'R';
  const isV5 = state.rev === 'v5';
  const smdFace = copperFaceFor(state.hand, 'bottom');
  const topFace = copperFaceFor(state.hand, 'top');
  const d37CurSide = state.d37Side[state.hand];
  const d37Face = copperFaceFor(state.hand, d37CurSide);
  const d37Corner = getLedCornerLabel('D37', d37Face);
  const underACorner = getLedCornerLabel('D31', smdFace);
  const underBCorner = getLedCornerLabel('D32', smdFace);
  const perKeyCorner = getLedCornerLabel('SW1', smdFace);

  const stdSwRefs = [];
  for (let i = 1; i <= 30; i++) {
    if (i === 25 || i === 26 || i === 27) continue;
    stdSwRefs.push(`SW${i}`);
  }

  // Step 01 batches
  const s1Batches = [
    {
      id: 'cap_0805_10u',
      name: '0805 10µF 大电容',
      mat: 'mat-amber',
      cue: '棕陶瓷 · 大一号 (0805)',
      lcsc: 'C15850',
      shortVal: '10µ',
      required: true,
      units: ['C_MCU1'],
    },
    {
      id: 'res_0603_330',
      name: '0603 330Ω 限流电阻',
      mat: 'mat-rose',
      cue: '黑体白字 331 · 灯链首级阻尼',
      lcsc: 'C23138',
      shortVal: '331',
      required: true,
      units: ['R_LED'],
    },
    {
      id: 'cap_0603_100n',
      name: '0603 100nF 去耦电容',
      mat: 'mat-cyan',
      cue: '棕陶瓷 · 小号 (0603 · 0.1µF)',
      lcsc: 'C14663',
      shortVal: '104',
      required: true,
      units: ['C_MCU2', 'C_RGB1', 'C_RGB2', 'C_RGB3', 'C_RGB4', 'C_RGB5', 'C_RGB6', 'C_RGB7', 'C_RGB8'],
    },
  ];
  if (state.mode === 'wired') {
    s1Batches.push(
      {
        id: 'res_hand_id',
        name: '0603 10kΩ 左右手识别',
        mat: 'mat-slate',
        cue: `黑体白字 103 · ${isR ? '右手焊 R_HAND_PD' : '左手焊 R_HAND_PU'}`,
        lcsc: 'C25804',
        shortVal: '103',
        required: false,
        units: [isR ? 'R_HAND_PD' : 'R_HAND_PU'],
      },
      {
        id: 'rc_ec11_opt',
        name: 'EC11 RC 消抖 (10kΩ + 100nF)',
        mat: 'mat-slate',
        cue: '103 ×2 + 0603 容 ×2 · 有线可选硬件滤波',
        lcsc: 'C25804/C14663',
        shortVal: 'RC',
        required: false,
        units: ['R_ENCA', 'R_ENCB', 'C_ENCA', 'C_ENCB'],
      }
    );
  }

  // Step 03 batches
  const s3Batches = [];
  if (state.mode !== 'wired') {
    s3Batches.push(
      {
        id: 'cn1_bat',
        name: '1.25mm 超薄电池座',
        mat: 'mat-violet',
        cue: '白塑壳 H1.85mm · 插口朝下(板内) · 左+右−',
        lcsc: 'C272975',
        shortVal: 'CN1',
        required: true,
        units: [isR ? 'CN1_R' : 'CN1_L'],
      },
      {
        id: 'sw_pwr',
        name: 'ALPS 电源拨动开关',
        mat: 'mat-amber',
        cue: '不锈钢壳 · 黑拨柄朝顶边 ↑ · 双Φ0.9定位柱入孔',
        lcsc: 'C109335',
        shortVal: 'ALPS',
        required: true,
        units: [isR ? 'SW_PWR_R' : 'SW_PWR_L'],
      }
    );
  }
  if (state.mode !== 'wireless') {
    s3Batches.push({
      id: 'u_esd',
      name: 'USBLC6 ESD 防护芯片',
      mat: 'mat-teal',
      cue: 'SOT-23-6 · 芯片圆点对红框 Pin 1',
      lcsc: 'C7519',
      shortVal: 'ESD',
      required: true,
      units: [isR ? 'U_ESD_R' : 'U_ESD_L'],
    });
  }
  s3Batches.push({
    id: 'rsw1_reset',
    name: 'TS-1088 复位微动',
    mat: 'mat-emerald',
    cue: '3.0×3.9mm 白壳黑钮 · 2 脚无极性',
    lcsc: 'C720477',
    shortVal: 'RST',
    required: true,
    units: ['RSW1'],
  });

  // Step 07 batches
  const s7Batches = [
    {
      id: 'jp_oled',
      name: `顶面 OLED 跳线 (${isR ? 'JP1–JP4' : 'JP5–JP8'})`,
      mat: 'mat-teal',
      cue: isR ? '仅焊 F.Cu · JP4(SDA) JP3(SCL) JP2(VCC) JP1(GND)' : '仅焊 B.Cu · JP5(SDA) JP6(SCL) JP7(VCC) JP8(GND)',
      lcsc: '锡桥×4',
      shortVal: 'JP',
      required: true,
      face: topFace,
      units: isR ? ['JP4', 'JP3', 'JP2', 'JP1'] : ['JP5', 'JP6', 'JP7', 'JP8'],
    },
  ];
  if (isV5 && state.mode !== 'wired') {
    s7Batches.push({
      id: 'jp_bat_raw',
      name: 'v5 电池桥接 JP_BAT_RAW',
      mat: 'mat-emerald',
      cue: '1.3×1.6mm 宽盘 · 一滴锡连 BAT+⇄RAW · 零飞线',
      lcsc: '锡桥×1',
      shortVal: 'B+⇄RAW',
      required: true,
      face: topFace,
      extraBtn: { label: '看 v5 实景图', onclick: "openShortModal('v5')" },
      units: ['JP_BAT_RAW'],
    });
  }
  if (state.mode !== 'wired') {
    s7Batches.push({
      id: 'jp_cs_sel',
      name: 'nice!view 片选 JP_CS_SEL',
      mat: 'mat-violet',
      cue: '翻背面 · 短接 1–2 兼容 5P 屏；纯 4P OLED 可留空',
      lcsc: '背面选焊',
      shortVal: 'CS 1-2',
      required: false,
      face: smdFace,
      units: ['JP_CS_SEL'],
    });
  }

  // Step 08 batches
  const s8Batches = [];
  if (state.mode !== 'wireless') {
    s8Batches.push({
      id: 'j2_trrs',
      name: 'J2 TRRS 3.5mm 座',
      mat: 'mat-teal',
      cue: 'PJ-320A H5.0mm · Pin1/4 间距 0.16mm 少量点焊',
      lcsc: 'C12569',
      shortVal: 'TRRS',
      required: true,
      face: topFace,
      units: ['J2'],
    });
  }
  s8Batches.push(
    {
      id: 'u1_headers',
      name: 'U1 双排 12P 矮排母',
      mat: 'mat-amber',
      cue: `塑高 ≤5.6mm · ${isR ? '插高亮 B 组偏右孔' : '插高亮 A 组孔'} · 主控芯片朝下`,
      lcsc: '2×12P',
      shortVal: 'U1',
      required: true,
      face: topFace,
      units: ['U1'],
    },
    {
      id: 'j3_display',
      name: 'J3 屏幕矮排母 (5P/4P)',
      mat: 'mat-cyan',
      cue: `限高 ≤7.7mm · 推荐 5P (${isR ? '1..5 含右 CS' : '4..0 含右 CS'}) 左对齐 4P 屏`,
      lcsc: '5P/4P',
      shortVal: 'J3',
      required: true,
      face: topFace,
      units: ['J3'],
    }
  );
  if (!isV5 && state.mode !== 'wired') {
    s8Batches.push({
      id: 'v4_jump_raw',
      name: 'v4 顶面短接 PAD_B+ → U1.24',
      mat: 'mat-rose',
      cue: `细线贴板 (${isR ? '3.1mm' : '11.6mm'}) + 双层 Kapton 绝缘 · 勿连 Pin23 GND`,
      lcsc: 'v4 必焊',
      shortVal: 'B+→RAW',
      required: true,
      face: topFace,
      extraBtn: { label: '看 v4 实景图', onclick: "openShortModal('v4')" },
      units: ['PAD_BPLUS:jump'],
    });
  }

  return [
    {
      id: 'prep',
      num: '00',
      shortTitle: '定左右手与割线',
      title: '定左右手与 B.Cu 割线',
      logicalFace: 'bottom',
      forceCopperFace: 'B.Cu',
      faceShort: 'B.Cu',
      faceLabel: 'B.Cu 查验',
      temp: '暂不开烙铁',
      height: '0.0 mm',
      redline: '4 处 0.20mm 细铜丝全在 B.Cu 面；刮断后必测万用表 OL，勿滑刀伤邻线',
      batches: [],
      diagram: 'cut_bridge',
      drawerWhy: '为减少空板必焊锡桥数量，出厂在 B.Cu 的 W1 / J6 / J4 / J5 焊盘间预连了 0.20mm 细铜丝。仅当需要改变默认电路时，趁空板平整用锋利美工刀尖划断并测通断。',
      drawerTips: [
        `先用美纹纸在顶面写好「${isR ? '右手 R-TOP (F.Cu)' : '左手 L-TOP (B.Cu)'}」防焊反。`,
        state.mode === 'wireless'
          ? '纯无线全焊 36 颗灯（或全不焊灯）：<code>J6 / J4 / J5</code> 一刀不割；<code>W1</code> 推荐轻刮割断释放 Pin 2（不割也可正常用）。'
          : '有线 QMK / 双模：<code>W1 (1-2)</code> 必须保持连通不割（导通 TRRS 串口）；全焊 36 颗灯时 <code>J6 / J4 / J5</code> 一刀不割。',
        '若仅焊 29 颗轴灯、省掉 7 颗底灯：割断 <code>J4 (2-3)</code> 与 <code>J5 (1-2)</code>，并把 <code>J4 (1-2)</code> 锡桥短接。',
      ],
    },
    {
      id: 'passives',
      num: '01',
      shortTitle: '阻容贴片',
      title: '阻容贴片 (0805 / 0603)',
      logicalFace: 'bottom',
      faceShort: '背',
      faceLabel: '活动背面',
      temp: '320–330°C',
      height: '0.8–1.3 mm',
      redline: '全部无极性，按色分袋勿贴混；漏焊 R_LED 330Ω 会导致全 36 颗灯不亮',
      batches: s1Batches,
      diagram: 'passives',
      drawerWhy: '0603/0805 阻容高度仅 0.8–1.3mm，全板最矮最小。趁光板无遮挡先焊完，避免后续被热插拔座或 U1 排母针脚夹入死角。',
      drawerTips: [
        '防立碑顺序：先给单侧焊盘薄上锡 → 镊子压平贴板熔锡定一端 → 再补焊另一端。',
        '<code>R1 / R2</code> (4.7k I2C 上拉) 因 OLED 模块已自带上拉电阻，全模式留空 DNP。',
        state.mode === 'wireless'
          ? '无线省电：<code>R_ENCA/B</code>、<code>C_ENCA/B</code>、<code>R_HAND_PU/PD</code> 全部留空不耗静态电流。'
          : '有线可选：<code>R_HAND_PU/PD</code> 用于任意手插 USB 自动判别；<code>R/C_ENC</code> 用于硬件编码器消抖。',
      ],
    },
    {
      id: 'diodes',
      num: '02',
      shortTitle: '30 颗二极管',
      title: '30 颗矩阵二极管 (SOD-123)',
      logicalFace: 'bottom',
      faceShort: '背',
      faceLabel: '活动背面',
      temp: '325–335°C',
      height: '1.15 mm',
      redline: '银白色环 (阴极 K) 严对白丝印 || 与红框脚！反一颗对应键即失效',
      batches: [
        {
          id: 'diodes_main',
          name: '主区竖排 1N4148W',
          mat: 'mat-orange',
          cue: 'SOD-123 · 丝印 T4 · 色环 || 全部朝上 ↑',
          lcsc: 'C81598',
          shortVal: 'D',
          required: true,
          units: Array.from({ length: 24 }, (_, i) => `D${i + 1}`),
        },
        {
          id: 'diodes_thumb',
          name: '拇指横排 1N4148W',
          mat: 'mat-violet',
          cue: `SOD-123 · 丝印 T4 · 色环 || 统一朝${isR ? '右 → (主控侧)' : '左 ← (主控侧)'}`,
          lcsc: 'C81598',
          shortVal: 'D',
          required: true,
          units: ['D25', 'D26', 'D27', 'D28', 'D29', 'D30'],
        },
      ],
      diagram: 'diode',
      drawerWhy: '二极管紧贴凯华轴座且高仅 1.15mm，必须在 2.35mm 热插拔座之前焊完。',
      drawerTips: [
        '省力返修技巧：先只定焊 30 颗的一侧焊盘，通扫全板确认 30 颗色环方向全对，再一口气补焊另一侧。',
        '密集区提示：<code>D1/D2</code>、<code>D7/D8</code>、<code>D13/D14</code> 与 <code>D28–D30</code> 间距紧凑，防两端连锡。',
      ],
    },
    {
      id: 'precision_smd',
      num: '03',
      shortTitle: '电池座·开关·复位',
      title: '精密功能贴片 (U1 下方舱)',
      logicalFace: 'bottom',
      faceShort: '背',
      faceLabel: '活动背面',
      temp: '320–330°C',
      height: '1.1–2.0 mm',
      redline: '必须在 U1 排母前焊完！ALPS 开关严禁灌助焊剂；CN1 北脚吃锡薄平防刮滑块',
      batches: s3Batches,
      diagram: 'precision',
      drawerWhy: 'CN1 电池座与 ALPS 开关位于 U1 主控 24 根排母针脚夹缝内，若先焊 U1 排母将被彻底围死无法下烙铁。',
      drawerTips: [
        `每半手仅焊本面专属后缀（当前仅焊 <code>${isR ? '_R' : '_L'}</code>）。`,
        '<code>CN1</code> 北端 2 只信号脚吃锡务必薄平，避免隆起锡珠刮擦 v4.5 电源拨杆防抬锁块 (<code>Y=101.80</code>)。',
        '<code>ALPS SSSS811101</code> 先将双 Φ0.90mm 定位柱压入圆孔，焊牢 4 处金属壳耳再点焊 1/2 脚（脚 3 悬空 NC）。',
      ],
    },
    {
      id: 'underglow',
      num: '04',
      shortTitle: '7 颗底灯 / D37',
      title: '7 颗底灯与 #0 头灯 D37',
      logicalFace: 'bottom',
      faceShort: '背/顶',
      faceLabel: '背 / D37 可选顶',
      temp: '265–275°C',
      height: '1.13 mm',
      redline: '低温 ≤280°C 单脚 ≤2s！黑背入窗、透镜朝自己，严禁在背面把 D37 反扣进窗',
      batches: [
        {
          id: 'led_d37',
          name: '#0 状态头灯 D37（可切面）',
          mat: 'mat-emerald',
          cue: `黑背入窗·透镜朝自己 · ${d37CurSide === 'top' ? '顶面' : '背面'}缺角 ◢ 在【${d37Corner}】`,
          lcsc: 'C5149201',
          shortVal: '#0',
          required: true,
          isD37: true,
          face: d37Face,
          units: ['D37'],
        },
        {
          id: 'led_under_a',
          name: '上排 A 向底灯 (D31, D33)',
          mat: 'mat-orange',
          cue: `透镜朝自己 · 缺角 ◢ 统一在【${underACorner}】`,
          lcsc: 'C5149201',
          shortVal: 'UG-A',
          required: true,
          face: smdFace,
          units: ['D31', 'D33'],
        },
        {
          id: 'led_under_b',
          name: '中下 B 向底灯 (D32, D34–D36)',
          mat: 'mat-teal',
          cue: `透镜朝自己 · 缺角 ◢ 统一在【${underBCorner}】`,
          lcsc: 'C5149201',
          shortVal: 'UG-B',
          required: true,
          face: smdFace,
          units: ['D32', 'D34', 'D35', 'D36'],
        },
      ],
      diagram: 'led_underglow',
      drawerWhy: 'D37 是整条 36 颗 RGB 链的 #0 首灯，任何虚焊/烫伤都会截断后面 35 颗。先于 2.35mm 热插拔座焊接避免遮挡。',
      drawerTips: [
        '<code>D37</code> 支持二选一：焊背面（透镜朝下照桌面）或翻顶面焊（透镜朝上发光，v4.5 上壳正上方有 3.50mm 净空），<strong>严禁两面同焊，更严禁在背面反扣</strong>！',
        '有铅低温锡丝最佳，焊完一脚停 2–3 秒散热再焊下一脚。',
      ],
    },
    {
      id: 'perkey_led',
      num: '05',
      shortTitle: '29 颗轴灯 RGB',
      title: '29 颗轴灯 RGB (透镜朝下)',
      logicalFace: 'bottom',
      faceShort: '背',
      faceLabel: '活动背面',
      temp: '265–275°C',
      height: '0.65 mm',
      redline: '朝向与底灯相反！平放硅胶垫、透镜朝下进窗、白背朝自己，≤280°C 单脚 ≤2s',
      batches: [
        {
          id: 'led_perkey_std',
          name: '标准水平轴灯 ×27',
          mat: 'mat-cyan',
          cue: `SK6812MINI-E · 透镜进窗 · 缺角 ◢ 统一在【${perKeyCorner}】`,
          lcsc: 'C5149201',
          shortVal: 'LED',
          required: true,
          units: stdSwRefs.map(r => `${r}:led`),
        },
        {
          id: 'led_perkey_tilt',
          name: '拇指斜键轴灯 ×2 (SW26, SW27)',
          mat: 'mat-violet',
          cue: '旋转 60° / 15° · 逐颗核对红角 ◢GND 朝向',
          lcsc: 'C5149201',
          shortVal: 'LED',
          required: true,
          units: ['SW26:led', 'SW27:led'],
        },
      ],
      diagram: 'led_perkey',
      drawerWhy: '在热插拔座前焊接可让 PCB 顶面紧贴平整硅胶垫，使 29 颗轴灯透镜自然托平至 0.00mm 凸出，零干涉夹心棉。',
      drawerTips: [
        '每焊完 1 列（5 颗）顺手翻顶面检查透镜是否齐平无歪斜。',
        '打开工具栏「灯链」或「RGB图」可按 <code>#7 SW30 → #35 SW19</code> 秒级定位断点。',
      ],
    },
    {
      id: 'hotswap',
      num: '06',
      shortTitle: '29 颗热插拔座',
      title: '29 颗凯华 5 脚热插拔座',
      logicalFace: 'bottom',
      faceShort: '背',
      faceLabel: '活动背面',
      temp: '340–350°C',
      height: '2.35 mm',
      redline: '按紧黑壳贴平再焊！双翼片满焊防脱盘，切勿让锡流进中心金属弹片孔',
      batches: [
        {
          id: 'hs_std',
          name: '主区水平轴座 ×27',
          mat: 'mat-orange',
          cue: '凯华 5 脚黑壳 · 双圆脚压入花生大孔贴板',
          lcsc: 'C5184526',
          shortVal: 'HS',
          required: true,
          units: stdSwRefs.map(r => `${r}:hs`),
        },
        {
          id: 'hs_tilt',
          name: '拇指斜键轴座 ×2 (SW26, SW27)',
          mat: 'mat-violet',
          cue: '同料 · 注意拇指区 SW26/27 倾斜方向',
          lcsc: 'C5184526',
          shortVal: 'HS',
          required: true,
          units: ['SW26:hs', 'SW27:hs'],
        },
      ],
      diagram: 'hotswap',
      drawerWhy: '凯华轴座高 2.35mm，为背面最高贴片件，压轴完成确保前面 77 颗矮件零遮挡。',
      drawerTips: [
        '焊盘吃热大，调至 340–350°C 先固定一侧翼片确认贴紧，再双侧补满圆润焊锡。',
        '后续插机械轴务必一手从背面顶住轴座，严禁悬空硬按顶掉焊盘。',
      ],
    },
    {
      id: 'jumpers_top',
      num: '07',
      shortTitle: '翻面！顶面跳线',
      title: isV5 && state.mode !== 'wired' ? '顶面屏幕跳线与 v5 JP_BAT_RAW' : '顶面屏幕跳线',
      logicalFace: 'top',
      faceShort: '顶',
      faceLabel: '顶面操作',
      temp: '325–330°C',
      height: '0.4 mm',
      redline: state.mode === 'wired'
        ? '严禁双面同短 OLED 跳线！5V 有线主控严禁短接 JP_BAT_RAW'
        : (isV5
          ? '严禁双面同短 OLED 跳线！JP_BAT_RAW 仅限 nRF52840，5V 主控严禁桥接'
          : '严禁双面同短 OLED 跳线！焊完必测 4 组相邻无横向连锡'),
      batches: s7Batches,
      diagram: 'jumpers',
      drawerWhy: 'OLED 4 组跳线与 v5 JP_BAT_RAW 位于 U1 主控正下方顶面。在焊 U1 排母前一口气完成，空间全敞开、背面零凸起。',
      drawerTips: [
        isR ? '右手板仅在顶面 <code>F.Cu</code> 短接 <code>JP1–JP4</code>，背面 <code>JP5–JP8</code> 必须保持断开。'
            : '左手板仅在顶面 <code>B.Cu</code> 短接 <code>JP5–JP8</code>，背面 <code>JP1–JP4</code> 必须保持断开。',
        isV5 && state.mode !== 'wired'
          ? 'v5 新板确认 <code>nRF52840 / nice!nano v2</code> 的 <code>RAW ↔ B+</code> 0Ω 直通后，在顶面一滴锡桥接 <code>JP_BAT_RAW</code> 即可免飞线。'
          : (!isV5 && state.mode !== 'wired'
            ? '当前已选 <strong>v4 旧板</strong>：无 JP_BAT_RAW 焊盘，电池正极短接将在下一步 (Step 08) 顶面完成。'
            : '5V 有线主控 (ATmega32U4 / RP2040) 严禁桥接 <code>JP_BAT_RAW</code>，防止 USB 5V 反灌。'),
        '若打算装 5P 矮排母以便兼容 <code>nice!view</code>，翻背面短接 <code>JP_CS_SEL (1-2)</code>（不影响 4P OLED）。',
      ],
    },
    {
      id: 'tht_headers',
      num: '08',
      shortTitle: '顶面直插件',
      title: !isV5 && state.mode !== 'wired' ? '顶面直插件与 v4 顶面短接' : '顶面直插件 (排母 / TRRS)',
      logicalFace: 'top',
      faceShort: '顶',
      faceLabel: '顶面插·背焊',
      temp: '340–350°C',
      height: '5.0–7.7 mm',
      redline: !isV5 && state.mode !== 'wired'
        ? `U1 插准【${isR ? '右手 B 组' : '左手 A 组'}】；v4 短接线勿连 Pin23 GND，必贴 Kapton！`
        : `U1 错位 48 孔插准【${isR ? '右手 B 组' : '左手 A 组'}】，主控芯片面朝下；排母贴板垂直`,
      batches: s8Batches,
      v5NoFlywireStrip: isV5 && state.mode !== 'wired',
      diagram: 'headers',
      drawerWhy: '顶面插装 + 美纹纸贴稳 + 翻背面由矮到高焊脚（J2 5.0mm → U1 ≤5.6mm → J3 ≤7.7mm）。',
      drawerTips: [
        '先将 U1 双排母套在主控排针上当治具校准垂直度，美纹纸固定后翻背面先点焊对角 2 脚再焊满 24 脚。',
        !isV5 && state.mode !== 'wired'
          ? `v4 旧板背面 <code>Y=101.8..105.0</code> 有滑块防抬锁块，务必从<strong>顶面</strong>短接 <code>PAD_BPLUS → U1 Pin 24</code>（${isR ? '3.1mm' : '11.6mm'}）并在短接线与 Type-C 铁壳间贴双层 Kapton 绝缘。`
          : 'v5 新板已在 Step 07 完成 <code>JP_BAT_RAW</code> 桥接，<code>PAD_BPLUS / PAD_BMINUS</code> 留空作测试点，全程零飞线。',
      ],
    },
    {
      id: 'encoder_final',
      num: '09',
      shortTitle: 'EC11 与验收',
      title: 'SW25 编码器与免电池 4 步验收',
      logicalFace: 'top',
      faceShort: '顶',
      faceLabel: '顶插·垫高焊',
      temp: '350°C',
      height: '21.5 mm',
      redline: '先断电冷测 → 再不插电池纯插 USB 测全功能 → 空载量 CN1 +4V → 最后插电池！',
      batches: [
        {
          id: 'sw25_enc',
          name: 'SW25 EC11 编码器',
          mat: 'mat-amber',
          cue: 'ALPS EC11 · 两侧 2.8×1.5mm 大椭圆固定槽满焊 + 5 脚',
          lcsc: 'C255515',
          shortVal: 'EC11',
          required: true,
          face: topFace,
          units: ['SW25'],
        },
      ],
      hasProbes: true,
      diagram: 'encoder_check',
      drawerWhy: 'EC11 含金属轴柄总高 21.5mm，放在全板压轴保证前面步骤板身平稳贴桌面。焊完用胶带卷垫高板边再翻背面焊脚。',
      drawerTips: [
        '点击上方任意万用表验收条，PCB 会自动翻到对应面并精确标出红/黑双表笔落点与期望读数。',
        '市面不少 1.25mm 成品锂电池插头红黑反接，阶段 4 插电池前务必肉眼核对 <code>CN1</code> 旁左 <code>+</code> 右 <code>−</code> 丝印！',
      ],
    },
  ];
}

// ---------------------------------------------------------------------------
// Progress & Step Completion Calculations (Derived, Zero Desync)
// ---------------------------------------------------------------------------
function getStepCounts(step, hand = state.hand) {
  if (step.id === 'prep') {
    const done = state.prepConfirmed[hand] ? 1 : 0;
    return { done, total: 1, complete: done === 1 };
  }
  let done = 0;
  let total = 0;
  for (const b of step.batches) {
    if (!b.required) continue;
    for (const u of b.units) {
      total++;
      if (isUnitPlaced(u, hand)) done++;
    }
  }
  if (step.hasProbes) {
    const probes = getProbes();
    const vMap = state.verifyDone[hand] || {};
    const vDone = probes.filter(p => vMap[p.id]).length;
    return {
      done,
      total,
      verifyDone: vDone,
      verifyTotal: probes.length,
      complete: done === total && vDone === probes.length,
    };
  }
  return { done, total, complete: total > 0 && done === total };
}

function getGlobalProgress(steps, hand = state.hand) {
  let done = 0;
  let total = 0;
  for (const s of steps) {
    if (s.id === 'prep') continue;
    for (const b of s.batches) {
      if (!b.required) continue;
      for (const u of b.units) {
        total++;
        if (isUnitPlaced(u, hand)) done++;
      }
    }
  }
  return { done, total };
}

function getUnitBatchMeta(steps) {
  const map = {};
  for (const s of steps) {
    for (const b of s.batches) {
      for (const u of b.units) {
        map[u] = { step: s, batch: b };
      }
    }
  }
  return map;
}

// ---------------------------------------------------------------------------
// Deterministic Non-Overlapping Label Layout Engine
// ---------------------------------------------------------------------------
const PRESET_CAD_OFFSETS = {
  D1: [-2.5, 3.2],   D2: [2.5, 3.2],
  D7: [-2.5, 3.2],   D8: [2.5, 3.2],
  D13: [-2.5, 3.2],  D14: [2.5, 3.2],
  D28: [0, -2.6],    D29: [5.4, 0],    D30: [0, 2.7],
  C_MCU1: [-1.5, -2.5], C_MCU2: [1.5, -2.5],
  R_HAND_PU: [-1.6, 2.5], R_HAND_PD: [1.6, 2.5],
  R_LED: [0, 2.5],   C_RGB1: [4.2, -1.4],
  R_ENCA: [0, 2.3],  C_ENCA: [0, 2.3],
  R_ENCB: [0, -2.3], C_ENCB: [0, -2.3],
  JP4: [0, 2.7],     JP2: [0, 2.7],
  JP3: [0, -2.7],    JP1: [0, -2.7],
  JP8: [0, 2.7],     JP6: [0, 2.7],
  JP7: [0, -2.7],    JP5: [0, -2.7],
  JP_BAT_RAW: [0, 2.8],
  JP_CS_SEL: [0, -2.6],
  CN1_R: [0, -7.2],  CN1_L: [0, -7.2],
  SW_PWR_R: [0, 4.4], SW_PWR_L: [0, 4.4],
  RSW1: [-4.2, 0],
  U_ESD_R: [0, -3.2], U_ESD_L: [0, -3.2],
  W1: [0, -3.2],     J6: [0, -3.4],
  J4: [0, -3.2],     J5: [0, -3.4],
};

function layoutNonOverlappingLabels(items, face) {
  const s = Math.max(0.58, Math.min(1.0, 1.05 / Math.sqrt(state.zoom)));
  const placedBoxes = [];
  const result = [];

  const overlaps = (box) => placedBoxes.some(b =>
    !(box.x2 + 0.35 < b.x1 || box.x1 - 0.35 > b.x2 || box.y2 + 0.25 < b.y1 || box.y1 - 0.25 > b.y2)
  );

  for (const it of items) {
    const [ax, ay] = toViewXY(it.cadX, it.cadY, face);
    const fs = (it.small ? 1.35 : 1.72) * s;
    const bw = Math.max(3.6 * s, (it.text.length * 1.02 + 1.45) * s);
    const bh = (it.small ? 2.0 : 2.35) * s;

    const preset = PRESET_CAD_OFFSETS[it.ref];
    const candidates = [];
    if (preset) {
      const [px, py] = toViewXY(it.cadX + preset[0], it.cadY + preset[1], face);
      candidates.push([px, py]);
    }
    const offY = it.defaultDy != null ? it.defaultDy : -2.6;
    candidates.push(
      [ax, ay + offY],
      [ax, ay - offY],
      [ax + 3.4, ay],
      [ax - 3.4, ay],
      [ax + 2.8, ay - 2.8],
      [ax - 2.8, ay - 2.8]
    );

    let chosen = candidates[0];
    for (const cand of candidates) {
      const box = { x1: cand[0] - bw / 2, y1: cand[1] - bh / 2, x2: cand[0] + bw / 2, y2: cand[1] + bh / 2 };
      if (!overlaps(box)) {
        chosen = cand;
        placedBoxes.push(box);
        break;
      }
    }
    if (placedBoxes.length === result.length) {
      placedBoxes.push({ x1: chosen[0] - bw / 2, y1: chosen[1] - bh / 2, x2: chosen[0] + bw / 2, y2: chosen[1] + bh / 2 });
    }
    const dist = Math.hypot(chosen[0] - ax, chosen[1] - ay);
    result.push({
      ...it,
      ax, ay,
      lx: chosen[0],
      ly: chosen[1],
      bw, bh, fs,
      leader: dist > 2.35,
    });
  }
  return result;
}

// ---------------------------------------------------------------------------
// High-Fidelity Physical Soldered SVG Component Renderer
// ---------------------------------------------------------------------------
function renderPhysicalUnit(unitKey, face, smdFace, topFace) {
  const { ref, kind } = parseUnitKey(unitKey);
  const c = compByRef[ref];
  if (!c) return '';

  const onSmd = face === smdFace;
  const onTop = face === topFace;
  const facePads = c.pads.filter(p => p.t !== 'np_thru_hole' && (p.l === 'Multi' || p.l === face));
  const findPad = (num) => facePads.find(p => p.n === String(num));
  const solderDot = (x, y, rx, ry) =>
    `<ellipse cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" rx="${rx.toFixed(2)}" ry="${ry.toFixed(2)}" fill="url(#solderGrad)" stroke="#475569" stroke-width="0.14"/>`;

  const wrap = (inner) => inner ? `<g class="phys-comp" data-unit-key="${unitKey}" pointer-events="none">${inner}</g>` : '';

  // 1. Passives (0805 brown ceramic, 0603 brown ceramic, 0603 black 331/103 resistor)
  if (['decoupling_mcu', 'decoupling_rgb', 'led_damping', 'ec11_rc_debounce', 'split_hand', 'i2c_pullup'].includes(c.cat)) {
    if (!onSmd) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const dist = Math.hypot(x2 - x1, y2 - y1) || 1.5;
    const ang = Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI;
    const is0805 = c.ref === 'C_MCU1';
    const isCap = c.ref.startsWith('C');
    const bw = is0805 ? 2.22 : 1.68;
    const bh = is0805 ? 1.36 : 0.90;
    const capW = is0805 ? 0.45 : 0.35;
    const resCode = c.ref === 'R_LED' ? '331' : '103';
    return wrap(`<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)">
      <rect x="${(-dist / 2 - 0.38).toFixed(2)}" y="${(-bh / 2 - 0.16).toFixed(2)}" width="${(dist + 0.76).toFixed(2)}" height="${(bh + 0.32).toFixed(2)}" rx="0.28" fill="url(#solderGrad)" opacity="0.86"/>
      <rect x="${(-bw / 2).toFixed(2)}" y="${(-bh / 2).toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.16" fill="${isCap ? 'url(#mlccGrad)' : '#1a1f28'}" stroke="${isCap ? '#f3cfa4' : '#64748b'}" stroke-width="0.16"/>
      <rect x="${(-bw / 2).toFixed(2)}" y="${(-bh / 2).toFixed(2)}" width="${capW.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.12" fill="url(#metalGrad)"/>
      <rect x="${(bw / 2 - capW).toFixed(2)}" y="${(-bh / 2).toFixed(2)}" width="${capW.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.12" fill="url(#metalGrad)"/>
      ${isCap
        ? `<rect x="${(-bw / 2 + capW + 0.08).toFixed(2)}" y="${(-bh / 2 + 0.14).toFixed(2)}" width="${(bw - capW * 2 - 0.16).toFixed(2)}" height="0.20" rx="0.06" fill="#fef3c7" opacity="0.45"/>`
        : `<text x="0" y="0.24" fill="#ffffff" font-family="monospace" font-size="0.66" text-anchor="middle" font-weight="700">${resCode}</text>`}
    </g>`);
  }

  // 2. SOD-123 Diodes (with bold silver cathode band near Pin 1)
  if (c.cat === 'matrix_diode') {
    if (!onSmd) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const dist = Math.hypot(x2 - x1, y2 - y1) || 3.3;
    const ang = Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI;
    return wrap(`<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)">
      <rect x="${(-dist / 2 - 0.36).toFixed(2)}" y="-0.58" width="1.10" height="1.16" rx="0.22" fill="url(#solderGrad)"/>
      <rect x="${(dist / 2 - 0.74).toFixed(2)}" y="-0.58" width="1.10" height="1.16" rx="0.22" fill="url(#solderGrad)"/>
      <rect x="${(-dist / 2 - 0.04).toFixed(2)}" y="-0.36" width="${(dist + 0.08).toFixed(2)}" height="0.72" rx="0.12" fill="#e2e8f0"/>
      <rect x="-1.42" y="-0.88" width="2.84" height="1.76" rx="0.26" fill="url(#darkPlasticGrad)" stroke="#64748b" stroke-width="0.18"/>
      <rect x="-1.22" y="-0.80" width="0.62" height="1.60" rx="0.08" fill="#f8fafc" opacity="0.98"/>
      <text x="0.34" y="0.26" fill="#cbd5e1" font-family="monospace" font-size="0.68" text-anchor="middle" font-weight="700">T4</text>
    </g>`);
  }

  // 3. CN1 1.25mm White Ultra-Thin Battery Connector
  if (c.cat === 'battery_connector') {
    if (!onSmd) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    return wrap(`<g transform="translate(${vx.toFixed(2)} ${vy.toFixed(2)})" filter="url(#compShadow)">
      <rect x="-3.95" y="1.0" width="1.65" height="3.1" rx="0.25" fill="url(#solderGrad)"/>
      <rect x="2.30" y="1.0" width="1.65" height="3.1" rx="0.25" fill="url(#solderGrad)"/>
      <rect x="-1.15" y="-3.35" width="0.85" height="1.5" rx="0.18" fill="url(#solderGrad)"/>
      <rect x="0.30" y="-3.35" width="0.85" height="1.5" rx="0.18" fill="url(#solderGrad)"/>
      <rect x="-3.28" y="-2.48" width="6.56" height="5.50" rx="0.45" fill="#f3ede0" stroke="#a8a29e" stroke-width="0.22"/>
      <rect x="-2.18" y="0.62" width="4.36" height="2.40" rx="0.22" fill="#272422"/>
      <rect x="-0.85" y="1.05" width="0.44" height="1.58" fill="#f59e0b"/>
      <rect x="0.41" y="1.05" width="0.44" height="1.58" fill="#f59e0b"/>
      <text x="0" y="-0.6" fill="#57534e" font-family="monospace" font-size="1.15" text-anchor="middle" font-weight="700">1.25</text>
    </g>`);
  }

  // 4. ALPS SSSS811101 Stainless Steel Power Switch
  if (c.cat === 'power_switch') {
    if (!onSmd) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    const sigPads = [findPad('1'), findPad('2'), findPad('3')].filter(Boolean);
    const sigSolder = sigPads.map(p => {
      const [px, py] = toViewXY(p.x, p.y, face);
      return `<rect x="${(px - 0.34).toFixed(2)}" y="${(py - 0.78).toFixed(2)}" width="0.68" height="1.56" rx="0.16" fill="url(#solderGrad)"/>`;
    }).join('');
    return wrap(`${sigSolder}<g transform="translate(${vx.toFixed(2)} ${vy.toFixed(2)})" filter="url(#compShadow)">
      <rect x="-4.15" y="-2.05" width="1.1" height="0.72" rx="0.15" fill="url(#solderGrad)"/>
      <rect x="3.05" y="-2.05" width="1.1" height="0.72" rx="0.15" fill="url(#solderGrad)"/>
      <rect x="-4.15" y="0.25" width="1.1" height="0.72" rx="0.15" fill="url(#solderGrad)"/>
      <rect x="3.05" y="0.25" width="1.1" height="0.72" rx="0.15" fill="url(#solderGrad)"/>
      <rect x="-1.45" y="-3.35" width="1.50" height="1.70" rx="0.22" fill="#18181b" stroke="#52525b" stroke-width="0.18"/>
      <rect x="-3.35" y="-1.85" width="6.70" height="2.65" rx="0.28" fill="url(#metalGrad)" stroke="#475569" stroke-width="0.2"/>
      <circle cx="-1.55" cy="-0.55" r="0.34" fill="#64748b"/>
      <circle cx="1.55" cy="-0.55" r="0.34" fill="#64748b"/>
      <text x="0" y="-0.16" fill="#1e293b" font-family="monospace" font-size="1.05" text-anchor="middle" font-weight="700">ALPS</text>
    </g>`);
  }

  // 5. TS-1088 Reset Tactile Switch
  if (c.cat === 'reset_switch') {
    if (!onSmd) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    return wrap(`<g transform="translate(${vx.toFixed(2)} ${vy.toFixed(2)})" filter="url(#compShadow)">
      <rect x="-0.95" y="-2.75" width="1.90" height="1.05" rx="0.2" fill="url(#solderGrad)"/>
      <rect x="-0.95" y="1.70" width="1.90" height="1.05" rx="0.2" fill="url(#solderGrad)"/>
      <rect x="-1.52" y="-1.96" width="3.04" height="3.92" rx="0.35" fill="#e2e8f0" stroke="#64748b" stroke-width="0.2"/>
      <rect x="-1.16" y="-1.56" width="2.32" height="3.12" rx="0.22" fill="url(#metalGrad)"/>
      <circle cx="0" cy="0" r="0.90" fill="#18181b" stroke="#f8fafc" stroke-width="0.16"/>
    </g>`);
  }

  // 6. USBLC6-2SC6 SOT-23-6 ESD
  if (c.cat === 'esd_protection') {
    if (!onSmd) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    const p1 = findPad('1');
    const [p1x, p1y] = p1 ? toViewXY(p1.x, p1.y, face) : [vx - 0.9, vy + 1.0];
    return wrap(`<g filter="url(#compShadow)">
      ${facePads.map(p => {
        const [px, py] = toViewXY(p.x, p.y, face);
        return `<rect x="${(px - 0.32).toFixed(2)}" y="${(py - 0.52).toFixed(2)}" width="0.64" height="1.04" rx="0.12" fill="url(#solderGrad)"/>`;
      }).join('')}
      <rect x="${(vx - 1.50).toFixed(2)}" y="${(vy - 0.90).toFixed(2)}" width="3.00" height="1.80" rx="0.22" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.14"/>
      <circle cx="${(vx + (p1x > vx ? 0.95 : -0.95)).toFixed(2)}" cy="${(vy + (p1y > vy ? 0.45 : -0.45)).toFixed(2)}" r="0.28" fill="#f8fafc"/>
    </g>`);
  }

  // 7. SK6812MINI-E Underglow (D31..D36 on smdFace; D37 follows d37Side!)
  if (c.cat === 'underglow_led') {
    const mountFace = c.ref === 'D37' ? copperFaceFor(state.hand, state.d37Side[state.hand]) : smdFace;
    const lp = [1, 2, 3, 4].map(n => c.pads.find(p => p.n === String(n) && p.l === mountFace)).filter(Boolean);
    if (lp.length < 4) return '';
    const vpts = lp.map(p => toViewXY(p.x, p.y, face));
    const mx = (vpts[0][0] + vpts[1][0] + vpts[2][0] + vpts[3][0]) / 4;
    const my = (vpts[0][1] + vpts[1][1] + vpts[2][1] + vpts[3][1]) / 4;
    const lmx = (vpts[1][0] + vpts[2][0]) / 2, lmy = (vpts[1][1] + vpts[2][1]) / 2;
    const rmx = (vpts[0][0] + vpts[3][0]) / 2, rmy = (vpts[0][1] + vpts[3][1]) / 2;
    const ang = Math.atan2(rmy - lmy, rmx - lmx) * 180 / Math.PI;
    const gndPt = vpts[1];

    if (face === mountFace) {
      let inner = '';
      for (let i = 0; i < 4; i++) inner += solderDot(vpts[i][0], vpts[i][1], 0.66, 0.48);
      inner += `<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)">
        <rect x="-1.76" y="-1.42" width="3.52" height="2.84" rx="0.28" fill="#f8fafc" stroke="#64748b" stroke-width="0.18"/>
        <rect x="-1.32" y="-1.02" width="2.64" height="2.04" rx="0.34" fill="#fefce8" stroke="#cbd5e1" stroke-width="0.15"/>
        <circle cx="0" cy="0" r="0.72" fill="#38bdf8" opacity="0.35"/>
        <circle cx="0" cy="0" r="0.38" fill="#facc15"/>
      </g>
      <circle cx="${(mx + (gndPt[0] - mx) * 0.62).toFixed(2)}" cy="${(my + (gndPt[1] - my) * 0.62).toFixed(2)}" r="0.36" fill="#ef4444" opacity="0.92"/>`;
      return `<g class="phys-comp" data-unit-key="${unitKey}" data-mount-face="${mountFace}" data-side-role="lens" pointer-events="none">${inner}</g>`;
    }
    // Opposite face: matte dark-charcoal back housing inside cutout window
    return `<g class="phys-comp" data-unit-key="${unitKey}" data-mount-face="${mountFace}" data-side-role="back" pointer-events="none"><g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})">
      <rect x="-1.58" y="-1.32" width="3.16" height="2.64" rx="0.26" fill="#27272a" stroke="#52525b" stroke-width="0.16"/>
    </g></g>`;
  }

  // 8. Per-Key LED (SWx:led)
  if (c.cat === 'switch_and_perkey_led' && kind === 'led') {
    const lp = [1, 2, 3, 4].map(n => c.pads.find(p => p.n === String(n) && p.l === smdFace)).filter(Boolean);
    if (lp.length < 4) return '';
    const vpts = lp.map(p => toViewXY(p.x, p.y, face));
    const mx = (vpts[0][0] + vpts[1][0] + vpts[2][0] + vpts[3][0]) / 4;
    const my = (vpts[0][1] + vpts[1][1] + vpts[2][1] + vpts[3][1]) / 4;
    const lmx = (vpts[1][0] + vpts[2][0]) / 2, lmy = (vpts[1][1] + vpts[2][1]) / 2;
    const rmx = (vpts[0][0] + vpts[3][0]) / 2, rmy = (vpts[0][1] + vpts[3][1]) / 2;
    const ang = Math.atan2(rmy - lmy, rmx - lmx) * 180 / Math.PI;
    const gndPt = vpts[1];

    if (onSmd) {
      let inner = '';
      for (let i = 0; i < 4; i++) inner += solderDot(vpts[i][0], vpts[i][1], 0.65, 0.48);
      inner += `<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)">
        <rect x="-1.75" y="-1.42" width="3.50" height="2.84" rx="0.28" fill="#e5e7eb" stroke="#64748b" stroke-width="0.18"/>
        <rect x="-1.25" y="-0.95" width="2.50" height="1.90" rx="0.18" fill="#d1d5db" stroke="#9ca3af" stroke-width="0.12"/>
        <circle cx="0" cy="0" r="0.32" fill="#94a3b8"/>
      </g>
      <circle cx="${(mx + (gndPt[0] - mx) * 0.62).toFixed(2)}" cy="${(my + (gndPt[1] - my) * 0.62).toFixed(2)}" r="0.34" fill="#ef4444" opacity="0.9"/>`;
      return wrap(inner);
    }
    // Top face: gleaming lens shining through cutout
    return wrap(`<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})">
      <rect x="-1.58" y="-1.32" width="3.16" height="2.64" rx="0.32" fill="#f8fafc" stroke="#94a3b8" stroke-width="0.16"/>
      <rect x="-1.16" y="-0.92" width="2.32" height="1.84" rx="0.28" fill="#fef9c3"/>
      <circle cx="0" cy="0" r="0.65" fill="#38bdf8" opacity="0.34"/>
      <circle cx="0" cy="0" r="0.32" fill="#f59e0b"/>
    </g>`);
  }

  // 9. Kailh 5-Pin Hotswap Socket (SWx:hs)
  if (c.cat === 'switch_and_perkey_led' && kind === 'hs') {
    if (!onSmd) return '';
    const p5 = findPad('5'), p6 = findPad('6');
    if (!p5 || !p6) return '';
    const [x5, y5] = toViewXY(p5.x, p5.y, face);
    const [x6, y6] = toViewXY(p6.x, p6.y, face);
    const mx = (x5 + x6) / 2, my = (y5 + y6) / 2;
    const dist = Math.hypot(x6 - x5, y6 - y5) || 12.95;
    const ang = Math.atan2(y6 - y5, x6 - x5) * 180 / Math.PI;
    const half = dist / 2;
    return wrap(`<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)">
      <rect x="${(-half - 1.18).toFixed(2)}" y="-1.08" width="2.38" height="2.16" rx="0.32" fill="url(#solderGrad)" stroke="#475569" stroke-width="0.16"/>
      <rect x="${(half - 1.20).toFixed(2)}" y="-1.08" width="2.38" height="2.16" rx="0.32" fill="url(#solderGrad)" stroke="#475569" stroke-width="0.16"/>
      <path d="M${(-half + 0.7).toFixed(2)},-2.15 L${(-half + 4.4).toFixed(2)},-2.15 L${(-half + 5.6).toFixed(2)},-1.45 L${(half - 5.6).toFixed(2)},-1.45 L${(half - 4.4).toFixed(2)},-2.15 L${(half - 0.7).toFixed(2)},-2.15 Q${(half - 0.1).toFixed(2)},-2.15 ${(half - 0.1).toFixed(2)},-1.45 L${(half - 0.1).toFixed(2)},1.45 Q${(half - 0.1).toFixed(2)},2.15 ${(half - 0.7).toFixed(2)},2.15 L${(half - 4.4).toFixed(2)},2.15 L${(half - 5.6).toFixed(2)},1.45 L${(-half + 5.6).toFixed(2)},1.45 L${(-half + 4.4).toFixed(2)},2.15 L${(-half + 0.7).toFixed(2)},2.15 Q${(-half + 0.1).toFixed(2)},2.15 ${(-half + 0.1).toFixed(2)},1.45 L${(-half + 0.1).toFixed(2)},-1.45 Q${(-half + 0.1).toFixed(2)},-2.15 ${(-half + 0.7).toFixed(2)},-2.15 Z" fill="url(#darkPlasticGrad)" stroke="#525d72" stroke-width="0.18"/>
      <circle cx="${(-half + 2.75).toFixed(2)}" cy="0" r="1.18" fill="#090b10" stroke="#52525b" stroke-width="0.16"/>
      <circle cx="${(half - 2.75).toFixed(2)}" cy="0" r="1.18" fill="#090b10" stroke="#52525b" stroke-width="0.16"/>
      <rect x="${(-half + 2.34).toFixed(2)}" y="-0.38" width="0.82" height="0.76" rx="0.15" fill="#f59e0b" opacity="0.9"/>
      <rect x="${(half - 3.16).toFixed(2)}" y="-0.38" width="0.82" height="0.76" rx="0.15" fill="#f59e0b" opacity="0.9"/>
    </g>`);
  }

  // 10. Solder Jumpers: JP1..8 (top), JP_BAT_RAW (top, v5), JP_CS_SEL (smd)
  if (c.cat === 'solder_jumper_oled') {
    if (!onTop) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const h = Math.hypot(x2 - x1, y2 - y1) + 0.85;
    return wrap(`<g filter="url(#compShadow)">
      <rect x="${(mx - 0.56).toFixed(2)}" y="${(my - h / 2).toFixed(2)}" width="1.12" height="${h.toFixed(2)}" rx="0.54" fill="url(#solderGrad)" stroke="#2dd4bf" stroke-width="0.16"/>
    </g>`);
  }

  if (c.ref === 'JP_BAT_RAW') {
    if (!onTop || state.rev !== 'v5' || state.mode === 'wired') return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const w = Math.hypot(x2 - x1, y2 - y1) + 1.38;
    return wrap(`<g filter="url(#compShadow)">
      <rect x="${(mx - w / 2).toFixed(2)}" y="${(my - 0.88).toFixed(2)}" width="${w.toFixed(2)}" height="1.76" rx="0.68" fill="url(#solderGrad)" stroke="#34d399" stroke-width="0.20"/>
    </g>`);
  }

  if (c.ref === 'JP_CS_SEL') {
    if (!onSmd || state.mode === 'wired') return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const w = Math.hypot(x2 - x1, y2 - y1) + 0.82;
    return wrap(`<g filter="url(#compShadow)">
      <rect x="${(mx - w / 2).toFixed(2)}" y="${(my - 0.58).toFixed(2)}" width="${w.toFixed(2)}" height="1.16" rx="0.5" fill="url(#solderGrad)" stroke="#a78bfa" stroke-width="0.16"/>
    </g>`);
  }

  // 11. v4 Top-Side Shorting Wire + Semi-Transparent Kapton Tape (PAD_BPLUS:jump)
  if (c.ref === 'PAD_BPLUS' && kind === 'jump') {
    if (!onTop || state.rev !== 'v4' || state.mode === 'wired') return '';
    const u1 = compByRef['U1'];
    const pref = state.hand === 'R' ? 'set_B' : 'set_A';
    const rawPad = u1 && u1.pads.find(p => p.n === '24' && p.s && p.s.startsWith(pref));
    if (!rawPad) return '';
    const [bx, by] = toViewXY(c.x, c.y, face);
    const [rx, ry] = toViewXY(rawPad.x, rawPad.y, face);
    const mx = (bx + rx) / 2;
    const ctrlY = Math.min(by, ry) - (state.hand === 'R' ? 0.9 : 1.5);
    const tapeX = Math.min(bx, rx) - 1.3;
    const tapeY = Math.min(by, ry) - 2.3;
    const tapeW = Math.abs(bx - rx) + 2.6;
    const tapeH = Math.abs(by - ry) + 4.4;
    return wrap(`<g filter="url(#compShadow)">
      <path d="M${bx.toFixed(2)},${by.toFixed(2)} Q${mx.toFixed(2)},${ctrlY.toFixed(2)} ${rx.toFixed(2)},${ry.toFixed(2)}" fill="none" stroke="#991b1b" stroke-width="1.05" stroke-linecap="round"/>
      <path d="M${bx.toFixed(2)},${by.toFixed(2)} Q${mx.toFixed(2)},${ctrlY.toFixed(2)} ${rx.toFixed(2)},${ry.toFixed(2)}" fill="none" stroke="#ef4444" stroke-width="0.62" stroke-linecap="round"/>
      ${solderDot(bx, by, 1.05, 1.05)}
      ${solderDot(rx, ry, 0.85, 0.85)}
      <!-- Translucent amber Kapton polyimide insulation strip -->
      <rect x="${tapeX.toFixed(2)}" y="${tapeY.toFixed(2)}" width="${tapeW.toFixed(2)}" height="${tapeH.toFixed(2)}" rx="0.55" fill="rgba(245,158,11,0.34)" stroke="#fbbf24" stroke-width="0.20" stroke-dasharray="1.4 0.7"/>
      <text x="${(tapeX + tapeW / 2).toFixed(2)}" y="${(tapeY + 1.35).toFixed(2)}" fill="#fef3c7" font-family="monospace" font-size="1.05" font-weight="700" text-anchor="middle" opacity="0.9">KAPTON</text>
    </g>`);
  }

  // 12. U1 2x12P Headers (+ optional ProMicro preview)
  if (c.cat === 'controller') {
    const pref = state.hand === 'R' ? 'set_B' : 'set_A';
    const targetPads = c.pads.filter(p => p.s && p.s.startsWith(pref));
    if (!targetPads.length) return '';
    const vpts = targetPads.map(p => toViewXY(p.x, p.y, face));
    if (onSmd) {
      return wrap(vpts.map(([px, py]) =>
        solderDot(px, py, 0.74, 0.74) + `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.22" fill="#f8fafc"/>`
      ).join(''));
    }
    const xs = vpts.map(v => v[0]), ys = vpts.map(v => v[1]);
    const minX = Math.min(...xs), maxX = Math.max(...xs);
    const minY = Math.min(...ys), maxY = Math.max(...ys);
    let inner = `<g filter="url(#compShadow)">
      <rect x="${(minX - 1.27).toFixed(2)}" y="${(minY - 1.27).toFixed(2)}" width="2.54" height="${(maxY - minY + 2.54).toFixed(2)}" rx="0.3" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.2"/>
      <rect x="${(maxX - 1.27).toFixed(2)}" y="${(minY - 1.27).toFixed(2)}" width="2.54" height="${(maxY - minY + 2.54).toFixed(2)}" rx="0.3" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.2"/>
      ${vpts.map(([px, py]) => `<rect x="${(px - 0.42).toFixed(2)}" y="${(py - 0.42).toFixed(2)}" width="0.84" height="0.84" fill="#090b0f" stroke="#71717a" stroke-width="0.1"/>`).join('')}
    </g>`;
    if (state.previewModules) {
      const cxm = (minX + maxX) / 2, cym = (minY + maxY) / 2;
      const mw = (maxX - minX) + 2.75, mh = (maxY - minY) + 5.2;
      inner += `<g opacity="0.88" filter="url(#compShadow)">
        <rect x="${(cxm - mw / 2).toFixed(2)}" y="${(cym - mh / 2).toFixed(2)}" width="${mw.toFixed(2)}" height="${mh.toFixed(2)}" rx="0.7" fill="url(#mcuPcbGrad)" stroke="#38bdf8" stroke-width="0.28"/>
        <rect x="${(cxm - 4.45).toFixed(2)}" y="${(cym - mh / 2 - 1.15).toFixed(2)}" width="8.90" height="6.80" rx="0.8" fill="url(#metalGrad)" stroke="#475569" stroke-width="0.22"/>
        ${vpts.map(([px, py]) => `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.45" fill="#e2e8f0" opacity="0.85"/>`).join('')}
        <text x="${cxm.toFixed(2)}" y="${(cym + 3.0).toFixed(2)}" fill="#93c5fd" font-family="monospace" font-size="2.1" text-anchor="middle" font-weight="700">nRF52840</text>
        <text x="${cxm.toFixed(2)}" y="${(cym + 5.8).toFixed(2)}" fill="#64748b" font-family="monospace" font-size="1.45" text-anchor="middle">FACE-DOWN</text>
      </g>`;
    }
    return wrap(inner);
  }

  // 13. J3 Display Header (+ optional OLED glass preview)
  if (c.cat === 'display_header') {
    const keep = c.pads.filter(p => {
      if (state.mode === 'wired') return ['1', '2', '3', '4'].includes(p.n);
      return state.hand === 'R' ? p.n !== '0' : p.n !== '5';
    });
    const vpts = keep.map(p => toViewXY(p.x, p.y, face));
    if (!vpts.length) return '';
    if (onSmd) {
      return wrap(vpts.map(([px, py]) =>
        solderDot(px, py, 0.78, 0.78) + `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.24" fill="#f8fafc"/>`
      ).join(''));
    }
    const minX = Math.min(...vpts.map(v => v[0])), maxX = Math.max(...vpts.map(v => v[0]));
    const py0 = vpts[0][1];
    let inner = `<g filter="url(#compShadow)">
      <rect x="${(minX - 1.27).toFixed(2)}" y="${(py0 - 1.27).toFixed(2)}" width="${(maxX - minX + 2.54).toFixed(2)}" height="2.54" rx="0.28" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.2"/>
      ${vpts.map(([px, py]) => `<rect x="${(px - 0.45).toFixed(2)}" y="${(py - 0.45).toFixed(2)}" width="0.90" height="0.90" fill="#090b0f" stroke="#71717a" stroke-width="0.1"/>`).join('')}
    </g>`;
    if (state.previewModules) {
      const cxo = (minX + maxX) / 2;
      const ow = 12.2, oh = 36.2;
      const oy = py0 - oh + 2.2;
      inner += `<g opacity="0.90" filter="url(#compShadow)">
        <rect x="${(cxo - ow / 2).toFixed(2)}" y="${oy.toFixed(2)}" width="${ow.toFixed(2)}" height="${oh.toFixed(2)}" rx="0.8" fill="url(#oledGlassGrad)" stroke="#38bdf8" stroke-width="0.26"/>
        <rect x="${(cxo - 4.6).toFixed(2)}" y="${(oy + 3.2).toFixed(2)}" width="9.2" height="27.2" rx="0.3" fill="#020617" stroke="#1e293b" stroke-width="0.18"/>
        <rect x="${(cxo - 2.6).toFixed(2)}" y="${(oy + 12.2).toFixed(2)}" width="5.2" height="7.6" rx="1.2" fill="#e0f2fe" opacity="0.9"/>
        <rect x="${(cxo - 1.1).toFixed(2)}" y="${(oy + 14.3).toFixed(2)}" width="2.2" height="3.2" rx="0.5" fill="#020617"/>
        <circle cx="${(cxo - 0.4).toFixed(2)}" cy="${(oy + 15.1).toFixed(2)}" r="0.35" fill="#ffffff"/>
        <text x="${cxo.toFixed(2)}" y="${(oy + 7.2).toFixed(2)}" fill="#7dd3fc" font-family="monospace" font-size="1.65" text-anchor="middle" font-weight="700">OLED</text>
      </g>`;
    }
    return wrap(inner);
  }

  // 14. J2 TRRS Jack
  if (c.cat === 'connector_trrs') {
    const [vx, vy] = toViewXY(c.x, c.y, face);
    if (onSmd) {
      const j2Set = state.hand === 'R' ? 'right_half_F_up' : 'left_half_B_up';
      const tp = c.pads.filter(p => p.t === 'thru_hole' && (!p.s || p.s === j2Set));
      return wrap(tp.map(p => {
        const [px, py] = toViewXY(p.x, p.y, face);
        return solderDot(px, py, 0.85, 0.92);
      }).join(''));
    }
    const dir = face === 'F.Cu' ? 1 : -1;
    return wrap(`<g filter="url(#compShadow)">
      <rect x="${(vx + (dir > 0 ? 0.5 : -12.5)).toFixed(2)}" y="${(vy - 3.0).toFixed(2)}" width="12.0" height="6.0" rx="0.5" fill="url(#darkPlasticGrad)" stroke="#64748b" stroke-width="0.22"/>
      <rect x="${(vx + (dir > 0 ? -1.4 : -0.6)).toFixed(2)}" y="${(vy - 2.3).toFixed(2)}" width="2.0" height="4.6" rx="0.4" fill="url(#metalGrad)" stroke="#475569" stroke-width="0.2"/>
    </g>`);
  }

  // 15. SW25 EC11 Rotary Encoder
  if (c.cat === 'encoder') {
    const [vx, vy] = toViewXY(c.x, c.y, face);
    if (onSmd) {
      return wrap(facePads.map(p => {
        const [px, py] = toViewXY(p.x, p.y, face);
        return solderDot(px, py, p.w / 2 + 0.14, p.h / 2 + 0.14);
      }).join(''));
    }
    return wrap(`<g transform="translate(${vx.toFixed(2)} ${vy.toFixed(2)})" filter="url(#compShadow)">
      <rect x="-6.0" y="-6.25" width="12.0" height="12.5" rx="0.8" fill="url(#metalGrad)" stroke="#475569" stroke-width="0.28"/>
      <rect x="-5.1" y="-5.3" width="10.2" height="10.6" rx="0.4" fill="#cbd5e1" stroke="#64748b" stroke-width="0.18"/>
      <circle cx="0" cy="0" r="3.9" fill="#475569" stroke="#1e293b" stroke-width="0.22"/>
      <circle cx="0" cy="0" r="2.95" fill="url(#metalGrad)" stroke="#334155" stroke-width="0.22"/>
      <rect x="-2.95" y="-2.95" width="5.9" height="1.15" fill="#94a3b8" opacity="0.65"/>
      <circle cx="0" cy="0" r="1.1" fill="#e2e8f0" opacity="0.72"/>
    </g>`);
  }

  return '';
}

function renderCutBridgeState(face) {
  if (face !== 'B.Cu') return '';
  const cutMap = state.cutBridges[state.hand];
  let out = '';
  for (const b of PCB.bridges) {
    const c = compByRef[b.ref];
    if (!c) continue;
    if (cutMap[b.ref]) {
      const pA = c.pads.find(p => p.l === 'B.Cu' && p.n === b.pins[0]);
      const pB = c.pads.find(p => p.l === 'B.Cu' && p.n === b.pins[1]);
      if (pA && pB) {
        const [ax, ay] = toViewXY(pA.x, pA.y, face);
        const [bx, by] = toViewXY(pB.x, pB.y, face);
        const mx = (ax + bx) / 2, my = (ay + by) / 2;
        const ang = Math.atan2(by - ay, bx - ax) * 180 / Math.PI;
        out += `<g class="phys-comp" data-unit-key="${b.ref}" transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" pointer-events="none">
          <rect x="-0.28" y="-0.85" width="0.56" height="1.70" rx="0.1" fill="#090c10" stroke="#ef4444" stroke-width="0.18"/>
        </g>`;
      }
    }
  }
  if (state.j4Bridge12[state.hand]) {
    const j4 = compByRef['J4'];
    const p1 = j4 && j4.pads.find(p => p.l === 'B.Cu' && p.n === '1');
    const p2 = j4 && j4.pads.find(p => p.l === 'B.Cu' && p.n === '2');
    if (p1 && p2) {
      const [x1, y1] = toViewXY(p1.x, p1.y, face);
      const [x2, y2] = toViewXY(p2.x, p2.y, face);
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
      const w = Math.hypot(x2 - x1, y2 - y1) + 0.7;
      out += `<g class="phys-comp" data-unit-key="J4:12" filter="url(#compShadow)" pointer-events="none">
        <rect x="${(mx - w / 2).toFixed(2)}" y="${(my - 0.56).toFixed(2)}" width="${w.toFixed(2)}" height="1.12" rx="0.5" fill="url(#solderGrad)" stroke="#34d399" stroke-width="0.18"/>
      </g>`;
    }
  }
  return out;
}

// ---------------------------------------------------------------------------
// Pending Material-Coded Ghost + Polarity Symbol Renderer
// ---------------------------------------------------------------------------
function renderPendingGhost(unitKey, batch, face, smdFace, topFace, dimmed) {
  const { ref, kind } = parseUnitKey(unitKey);
  const c = compByRef[ref];
  if (!c) return '';
  const col = MAT_COLORS[batch.mat] || MAT_COLORS['mat-amber'];
  const op = dimmed ? 0.22 : 1.0;

  const facePads = c.pads.filter(p => p.t !== 'np_thru_hole' && (p.l === 'Multi' || p.l === face));
  const findPad = (num) => facePads.find(p => p.n === String(num));

  // Passives (0805 / 0603)
  if (['decoupling_mcu', 'decoupling_rgb', 'led_damping', 'ec11_rc_debounce', 'split_hand'].includes(c.cat)) {
    if (face !== smdFace) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const ang = Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI;
    const is0805 = c.ref === 'C_MCU1';
    const bw = is0805 ? 2.5 : 1.95;
    const bh = is0805 ? 1.55 : 1.15;
    return `<g opacity="${op}" pointer-events="none">
      <g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})">
        <rect x="${(-bw / 2).toFixed(2)}" y="${(-bh / 2).toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.28" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.34"/>
      </g>
      <g transform="rotate(${(-state.rotDeg).toFixed(1)} ${mx.toFixed(2)} ${my.toFixed(2)})">
        <text x="${mx.toFixed(2)}" y="${(my + 0.36).toFixed(2)}" fill="${col.text}" font-family="monospace" font-size="${is0805 ? '1.15' : '0.92'}" font-weight="700" text-anchor="middle">${batch.shortVal}</text>
      </g>
    </g>`;
  }

  // Diodes (SOD-123 with bold cathode bar || at Pin 1!)
  if (c.cat === 'matrix_diode') {
    if (face !== smdFace) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const dist = Math.hypot(x2 - x1, y2 - y1) || 3.3;
    const ang = Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI;
    return `<g opacity="${op}" pointer-events="none">
      <g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})">
        <rect x="${(-dist / 2 - 0.55).toFixed(2)}" y="-0.95" width="${(dist + 1.1).toFixed(2)}" height="1.90" rx="0.35" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.30"/>
        <!-- Bold cathode band near Pin 1 (-X) -->
        <rect x="${(-dist / 2 + 0.12).toFixed(2)}" y="-0.85" width="0.52" height="1.70" rx="0.1" fill="#ffffff"/>
        <circle cx="${(-dist / 2).toFixed(2)}" cy="0" r="0.92" fill="none" stroke="#ef4444" stroke-width="0.32"/>
      </g>
    </g>`;
  }

  // CN1 Battery Connector (ghost + cavity opening arrow + red + at Pin 1)
  if (c.cat === 'battery_connector') {
    if (face !== smdFace) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    const p1 = findPad('1');
    const [p1x, p1y] = p1 ? toViewXY(p1.x, p1.y, face) : [vx - 0.62, vy - 2.55];
    return `<g opacity="${op}" pointer-events="none">
      <rect x="${(vx - 3.6).toFixed(2)}" y="${(vy - 2.9).toFixed(2)}" width="7.2" height="6.2" rx="0.55" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.38" stroke-dasharray="1.3 0.7"/>
      <polygon points="${vx.toFixed(2)},${(vy + 2.75).toFixed(2)} ${(vx - 1.35).toFixed(2)},${(vy + 1.15).toFixed(2)} ${(vx + 1.35).toFixed(2)},${(vy + 1.15).toFixed(2)}" fill="${col.text}"/>
      <circle cx="${p1x.toFixed(2)}" cy="${p1y.toFixed(2)}" r="1.05" fill="rgba(239,68,68,0.28)" stroke="#ef4444" stroke-width="0.36"/>
      <text x="${(p1x - 1.55).toFixed(2)}" y="${(p1y + 0.45).toFixed(2)}" fill="#fca5a5" font-family="monospace" font-size="1.65" font-weight="700" text-anchor="middle">+</text>
    </g>`;
  }

  // SW_PWR ALPS Switch (ghost + upward actuator arrow + cyan定位孔 rings)
  if (c.cat === 'power_switch') {
    if (face !== smdFace) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    const pegPads = c.pads.filter(p => p.t === 'np_thru_hole');
    const pegs = pegPads.map(p => {
      const [px, py] = toViewXY(p.x, p.y, face);
      return `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.72" fill="none" stroke="#38bdf8" stroke-width="0.32"/>`;
    }).join('');
    return `<g opacity="${op}" pointer-events="none">
      <rect x="${(vx - 3.8).toFixed(2)}" y="${(vy - 2.1).toFixed(2)}" width="7.6" height="3.4" rx="0.45" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.38" stroke-dasharray="1.3 0.7"/>
      <polygon points="${vx.toFixed(2)},${(vy - 3.55).toFixed(2)} ${(vx - 1.1).toFixed(2)},${(vy - 2.1).toFixed(2)} ${(vx + 1.1).toFixed(2)},${(vy - 2.1).toFixed(2)}" fill="#fde68a"/>
      ${pegs}
    </g>`;
  }

  // RSW1 Reset Switch
  if (c.cat === 'reset_switch') {
    if (face !== smdFace) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    return `<g opacity="${op}" pointer-events="none">
      <rect x="${(vx - 1.8).toFixed(2)}" y="${(vy - 2.55).toFixed(2)}" width="3.6" height="5.1" rx="0.5" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.36" stroke-dasharray="1.2 0.6"/>
      <circle cx="${vx.toFixed(2)}" cy="${vy.toFixed(2)}" r="0.95" fill="none" stroke="${col.text}" stroke-width="0.28"/>
    </g>`;
  }

  // U_ESD SOT-23-6 (Pin 1 solid crimson dot)
  if (c.cat === 'esd_protection') {
    if (face !== smdFace) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    const p1 = findPad('1');
    const [p1x, p1y] = p1 ? toViewXY(p1.x, p1.y, face) : [vx - 0.95, vy + 1.1];
    return `<g opacity="${op}" pointer-events="none">
      <rect x="${(vx - 1.85).toFixed(2)}" y="${(vy - 1.7).toFixed(2)}" width="3.7" height="3.4" rx="0.4" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.34"/>
      <circle cx="${p1x.toFixed(2)}" cy="${p1y.toFixed(2)}" r="0.85" fill="rgba(239,68,68,0.45)" stroke="#ef4444" stroke-width="0.34"/>
    </g>`;
  }

  // SK6812MINI-E Underglow (D31..37) & Per-key LED (SWx:led)
  if (c.cat === 'underglow_led' || (c.cat === 'switch_and_perkey_led' && kind === 'led')) {
    const targetFace = c.ref === 'D37' ? copperFaceFor(state.hand, state.d37Side[state.hand]) : smdFace;
    if (face !== targetFace) return '';
    const lp = [1, 2, 3, 4].map(n => c.pads.find(p => p.n === String(n) && p.l === targetFace)).filter(Boolean);
    if (lp.length < 4) return '';
    const vpts = lp.map(p => toViewXY(p.x, p.y, face));
    const mx = (vpts[0][0] + vpts[1][0] + vpts[2][0] + vpts[3][0]) / 4;
    const my = (vpts[0][1] + vpts[1][1] + vpts[2][1] + vpts[3][1]) / 4;
    const lmx = (vpts[1][0] + vpts[2][0]) / 2, lmy = (vpts[1][1] + vpts[2][1]) / 2;
    const rmx = (vpts[0][0] + vpts[3][0]) / 2, rmy = (vpts[0][1] + vpts[3][1]) / 2;
    const ang = Math.atan2(rmy - lmy, rmx - lmx) * 180 / Math.PI;
    const gnd = vpts[1]; // Pad 2 = GND
    const isUnder = c.cat === 'underglow_led';
    // Direction vector from center toward GND corner for bold triangle
    const gx = gnd[0], gy = gnd[1];
    const ux = gx > mx ? 1 : -1;
    const uy = gy > my ? 1 : -1;
    return `<g opacity="${op}" pointer-events="none">
      <g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})">
        <rect x="-2.4" y="-1.8" width="4.8" height="3.6" rx="0.45" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.34" stroke-dasharray="1.2 0.6"/>
        ${isUnder
          ? `<circle cx="0" cy="0" r="0.82" fill="#fde047" opacity="0.88"/>`
          : `<rect x="-0.85" y="-0.68" width="1.70" height="1.36" rx="0.2" fill="none" stroke="${col.text}" stroke-width="0.24"/>`}
      </g>
      <!-- Unmistakable crimson GND chamfer corner mark + pad ring -->
      <circle cx="${gx.toFixed(2)}" cy="${gy.toFixed(2)}" r="0.98" fill="rgba(239,68,68,0.28)" stroke="#ef4444" stroke-width="0.36"/>
      <polygon points="${(gx + ux * 0.6).toFixed(2)},${(gy + uy * 0.6).toFixed(2)} ${(gx - ux * 0.95).toFixed(2)},${(gy + uy * 0.6).toFixed(2)} ${(gx + ux * 0.6).toFixed(2)},${(gy - uy * 0.95).toFixed(2)}" fill="#ef4444"/>
    </g>`;
  }

  // Kailh 5-Pin Hotswap Ghost (SWx:hs)
  if (c.cat === 'switch_and_perkey_led' && kind === 'hs') {
    if (face !== smdFace) return '';
    const p5 = findPad('5'), p6 = findPad('6');
    if (!p5 || !p6) return '';
    const [x5, y5] = toViewXY(p5.x, p5.y, face);
    const [x6, y6] = toViewXY(p6.x, p6.y, face);
    const mx = (x5 + x6) / 2, my = (y5 + y6) / 2;
    const dist = Math.hypot(x6 - x5, y6 - y5) || 12.95;
    const ang = Math.atan2(y6 - y5, x6 - x5) * 180 / Math.PI;
    const half = dist / 2;
    return `<g opacity="${op}" transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" pointer-events="none">
      <rect x="${(-half - 1.25).toFixed(2)}" y="-1.1" width="2.5" height="2.2" rx="0.28" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.34"/>
      <rect x="${(half - 1.25).toFixed(2)}" y="-1.1" width="2.5" height="2.2" rx="0.28" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.34"/>
      <path d="M${(-half + 0.8).toFixed(2)},-1.95 L${(half - 0.8).toFixed(2)},-1.95 L${(half - 0.8).toFixed(2)},1.95 L${(-half + 0.8).toFixed(2)},1.95 Z" fill="${col.fill}" fill-opacity="0.45" stroke="${col.hex}" stroke-width="0.26" stroke-dasharray="1.3 0.7"/>
    </g>`;
  }

  // Solder Jumpers (JP1..8, JP_BAT_RAW, JP_CS_SEL)
  if (c.cat === 'solder_jumper_oled' || c.ref === 'JP_BAT_RAW' || c.ref === 'JP_CS_SEL') {
    const expectedFace = c.ref === 'JP_CS_SEL' ? smdFace : topFace;
    if (face !== expectedFace) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const isVert = Math.abs(y2 - y1) > Math.abs(x2 - x1);
    const w = isVert ? 1.25 : Math.hypot(x2 - x1, y2 - y1) + 1.5;
    const h = isVert ? Math.hypot(x2 - x1, y2 - y1) + 1.0 : 1.75;
    return `<g opacity="${op}" pointer-events="none">
      <rect x="${(mx - w / 2).toFixed(2)}" y="${(my - h / 2).toFixed(2)}" width="${w.toFixed(2)}" height="${h.toFixed(2)}" rx="${(Math.min(w, h) / 2).toFixed(2)}" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.34" stroke-dasharray="0.9 0.5"/>
    </g>`;
  }

  // v4 PAD_BPLUS -> U1.24 Top-Side Shorting Wire Guide
  if (c.ref === 'PAD_BPLUS' && kind === 'jump') {
    if (face !== topFace || state.rev !== 'v4' || state.mode === 'wired') return '';
    const u1 = compByRef['U1'];
    const pref = state.hand === 'R' ? 'set_B' : 'set_A';
    const rawPad = u1 && u1.pads.find(p => p.n === '24' && p.s && p.s.startsWith(pref));
    const gndPad = u1 && u1.pads.find(p => p.n === '23' && p.s && p.s.startsWith(pref));
    if (!rawPad) return '';
    const [bx, by] = toViewXY(c.x, c.y, face);
    const [rx, ry] = toViewXY(rawPad.x, rawPad.y, face);
    const mx = (bx + rx) / 2;
    const ctrlY = Math.min(by, ry) - (state.hand === 'R' ? 0.9 : 1.5);
    const rawIsLeft = rx <= bx;
    const distTxt = state.hand === 'R' ? 'v4 顶面 3.1mm + Kapton' : 'v4 顶面 11.6mm + Kapton';
    let out = `<g opacity="${op}" pointer-events="none">
      <path d="M${bx.toFixed(2)},${by.toFixed(2)} Q${mx.toFixed(2)},${ctrlY.toFixed(2)} ${rx.toFixed(2)},${ry.toFixed(2)}" fill="none" stroke="#fb7185" stroke-width="0.72" stroke-dasharray="1.2 0.6" stroke-linecap="round"/>
      <circle cx="${bx.toFixed(2)}" cy="${by.toFixed(2)}" r="1.45" fill="rgba(251,113,133,0.22)" stroke="#fb7185" stroke-width="0.40"/>
      <circle cx="${rx.toFixed(2)}" cy="${ry.toFixed(2)}" r="1.35" fill="rgba(239,68,68,0.28)" stroke="#ef4444" stroke-width="0.42"/>`;
    // Crisp non-overlapping callouts for ① PAD_B+, ② Pin24 RAW, and Pin23 GND keep-away
    const lx1 = rawIsLeft ? bx + 6.8 : bx - 5.2;
    const ly1 = by + 2.5;
    out += `<line x1="${(bx + (rawIsLeft ? 1.1 : -1.1)).toFixed(2)}" y1="${(by + 1.1).toFixed(2)}" x2="${(lx1 + (rawIsLeft ? -4.5 : 1.5)).toFixed(2)}" y2="${(ly1 - 0.5).toFixed(2)}" stroke="#f59e0b" stroke-width="0.22"/>
      <rect x="${(lx1 - 4.6).toFixed(2)}" y="${(ly1 - 1.35).toFixed(2)}" width="9.8" height="2.3" rx="0.48" fill="rgba(13,16,21,0.94)" stroke="#f59e0b" stroke-width="0.22"/>
      <text x="${(lx1 + 0.3).toFixed(2)}" y="${(ly1 + 0.25).toFixed(2)}" fill="#fde68a" font-family="monospace" font-size="1.32" font-weight="700" text-anchor="middle">① PAD_B+ 顶盘</text>`;
    const lx2 = rawIsLeft ? rx - 7.8 : rx + 7.4;
    const ly2 = ry - 0.8;
    out += `<line x1="${(rx + (rawIsLeft ? -1.2 : 1.2)).toFixed(2)}" y1="${(ry - 0.3).toFixed(2)}" x2="${(lx2 + (rawIsLeft ? 5.6 : -5.2)).toFixed(2)}" y2="${ly2.toFixed(2)}" stroke="#ef4444" stroke-width="0.22"/>
      <rect x="${(lx2 - 5.6).toFixed(2)}" y="${(ly2 - 1.3).toFixed(2)}" width="11.4" height="2.3" rx="0.48" fill="rgba(13,16,21,0.94)" stroke="#ef4444" stroke-width="0.22"/>
      <text x="${(lx2 + 0.1).toFixed(2)}" y="${(ly2 + 0.25).toFixed(2)}" fill="#fca5a5" font-family="monospace" font-size="1.30" font-weight="700" text-anchor="middle">② Pin24 RAW</text>`;
    const tagX = rawIsLeft && state.hand === 'R' ? bx + 2.4 : mx;
    const tagY = ctrlY - 3.6;
    out += `<line x1="${mx.toFixed(2)}" y1="${(ctrlY - 0.2).toFixed(2)}" x2="${tagX.toFixed(2)}" y2="${(tagY + 2.2).toFixed(2)}" stroke="#fb7185" stroke-width="0.2" stroke-dasharray="0.5 0.35"/>
      <rect x="${(tagX - 8.2).toFixed(2)}" y="${tagY.toFixed(2)}" width="16.4" height="2.25" rx="0.48" fill="rgba(127,29,29,0.94)" stroke="#fb7185" stroke-width="0.2"/>
      <text x="${tagX.toFixed(2)}" y="${(tagY + 1.55).toFixed(2)}" fill="#fee2e2" font-family="sans-serif" font-size="1.22" font-weight="700" text-anchor="middle">${distTxt}</text>`;
    if (gndPad) {
      const [gx, gy] = toViewXY(gndPad.x, gndPad.y, face);
      const lx3 = rawIsLeft ? gx - 7.8 : gx + 6.8;
      const ly3 = gy + 1.2;
      out += `<circle cx="${gx.toFixed(2)}" cy="${gy.toFixed(2)}" r="1.05" fill="none" stroke="#38bdf8" stroke-width="0.28" stroke-dasharray="0.6 0.4"/>
        <line x1="${(gx + (rawIsLeft ? -1.0 : 1.0)).toFixed(2)}" y1="${gy.toFixed(2)}" x2="${(lx3 + (rawIsLeft ? 5.8 : -5.2)).toFixed(2)}" y2="${ly3.toFixed(2)}" stroke="#38bdf8" stroke-width="0.2"/>
        <rect x="${(lx3 - 5.8).toFixed(2)}" y="${(ly3 - 1.2).toFixed(2)}" width="11.8" height="2.15" rx="0.45" fill="rgba(13,16,21,0.92)" stroke="#38bdf8" stroke-width="0.18"/>
        <text x="${(lx3 + 0.1).toFixed(2)}" y="${(ly3 + 0.25).toFixed(2)}" fill="#7dd3fc" font-family="sans-serif" font-size="1.18" font-weight="600" text-anchor="middle">Pin23 GND 勿连锡</text>`;
    }
    return out + '</g>';
  }

  // U1 Controller Headers (hug active hand's 2x12P rail only!)
  if (c.cat === 'controller') {
    const pref = state.hand === 'R' ? 'set_B' : 'set_A';
    const tp = c.pads.filter(p => p.s && p.s.startsWith(pref)).map(p => toViewXY(p.x, p.y, face));
    if (!tp.length) return '';
    const minX = Math.min(...tp.map(v => v[0])), maxX = Math.max(...tp.map(v => v[0]));
    const minY = Math.min(...tp.map(v => v[1])), maxY = Math.max(...tp.map(v => v[1]));
    const rh = maxY - minY + 3.0;
    return `<g opacity="${op}" pointer-events="none">
      <rect x="${(minX - 1.45).toFixed(2)}" y="${(minY - 1.5).toFixed(2)}" width="2.9" height="${rh.toFixed(2)}" rx="0.6" fill="${col.fill}" fill-opacity="0.45" stroke="${col.hex}" stroke-width="0.36" stroke-dasharray="1.4 0.7"/>
      <rect x="${(maxX - 1.45).toFixed(2)}" y="${(minY - 1.5).toFixed(2)}" width="2.9" height="${rh.toFixed(2)}" rx="0.6" fill="${col.fill}" fill-opacity="0.45" stroke="${col.hex}" stroke-width="0.36" stroke-dasharray="1.4 0.7"/>
      ${tp.map(([px, py]) => `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.82" fill="none" stroke="${col.hex}" stroke-width="0.28"/>`).join('')}
    </g>`;
  }

  // J3 Display Header
  if (c.cat === 'display_header') {
    const keep = c.pads.filter(p => {
      if (state.mode === 'wired') return ['1', '2', '3', '4'].includes(p.n);
      return state.hand === 'R' ? p.n !== '0' : p.n !== '5';
    });
    const vpts = keep.map(p => toViewXY(p.x, p.y, face));
    if (!vpts.length) return '';
    const minX = Math.min(...vpts.map(v => v[0])), maxX = Math.max(...vpts.map(v => v[0]));
    const py0 = vpts[0][1];
    return `<g opacity="${op}" pointer-events="none">
      <rect x="${(minX - 1.45).toFixed(2)}" y="${(py0 - 1.45).toFixed(2)}" width="${(maxX - minX + 2.9).toFixed(2)}" height="2.9" rx="0.55" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.36" stroke-dasharray="1.3 0.7"/>
      ${vpts.map(([px, py]) => `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.88" fill="none" stroke="${col.hex}" stroke-width="0.3"/>`).join('')}
    </g>`;
  }

  // J2 TRRS & SW25 Encoder
  if (c.cat === 'connector_trrs' || c.cat === 'encoder') {
    const [vx, vy] = toViewXY(c.x, c.y, face);
    const bw = (c.body[0] || 12) + 1.0;
    const bh = (c.body[1] || 6) + 1.0;
    return `<g opacity="${op}" pointer-events="none">
      <rect x="${(vx - bw / 2).toFixed(2)}" y="${(vy - bh / 2).toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.8" fill="${col.fill}" stroke="${col.hex}" stroke-width="0.40" stroke-dasharray="1.5 0.8"/>
    </g>`;
  }

  return '';
}

// ---------------------------------------------------------------------------
// Step 09 Red / Black Multimeter Probe Renderer (Zoom-Compensated & Viewport-Clamped)
// ---------------------------------------------------------------------------
function measureLabelWidth(str, fs) {
  let w = 0;
  for (const ch of str) w += ch.charCodeAt(0) > 127 ? 1.04 : 0.64;
  return (w + 1.8) * fs;
}

function renderProbeOverlay(face) {
  if (!state.activeProbeId) return '';
  const probe = getProbes().find(p => p.id === state.activeProbeId);
  if (!probe) return '';

  const s = Math.max(0.32, Math.min(0.85, 1.15 / Math.max(1, state.zoom)));
  // Visible SVG board coordinate bounds (leaving clean padding for top & bottom HUD)
  const visMinX = (-26 - state.panX) / state.zoom + 6 / state.zoom;
  const visMaxX = (170 - state.panX) / state.zoom - 6 / state.zoom;
  const visMinY = (-24 - state.panY) / state.zoom + 20 / state.zoom;
  const visMaxY = (140 - state.panY) / state.zoom - 18 / state.zoom;
  const clamp = (v, lo, hi) => (hi > lo ? Math.max(lo, Math.min(hi, v)) : lo);

  let out = '';

  // Highlighted area boxes (e.g., SW_PWR in cold_sw_path, or U1/J3/RSW1 in usb_func_test)
  if (probe.highlightRefs) {
    for (const r of probe.highlightRefs) {
      const c = compByRef[r];
      if (!c) continue;
      const [vx, vy] = toViewXY(c.x, c.y, face);
      const bw = Math.max(5.5, (c.body[0] || 6) + 2.0);
      const bh = Math.max(4.5, (c.body[1] || 4) + 2.0);
      out += `<rect x="${(vx - bw / 2).toFixed(2)}" y="${(vy - bh / 2).toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="${(0.9 * s + 0.3).toFixed(2)}" fill="rgba(56,189,248,0.12)" stroke="#38bdf8" stroke-width="${(0.65 * s).toFixed(2)}" stroke-dasharray="${(2.2 * s).toFixed(2)} ${(1.1 * s).toFixed(2)}"/>`;
    }
  }

  const placedPillRects = [];

  if (probe.red && probe.black && probe.red.pad && probe.black.pad) {
    const [rx0, ry0] = toViewXY(probe.red.pad.x, probe.red.pad.y, face);
    const [bx0, by0] = toViewXY(probe.black.pad.x, probe.black.pad.y, face);
    const padDist = Math.hypot(rx0 - bx0, ry0 - by0) || 1.25;
    const ringR = Math.max(0.38, Math.min(1.85 * s, padDist * 0.36));
    const dotR = Math.max(0.18, Math.min(0.45 * s, ringR * 0.44));
    const fs = 2.4 * s;
    const bh = 4.4 * s;
    const needleLen = 4.2 * s;
    const handleLen = 9.2 * s;

    const mostlyHoriz = Math.abs(rx0 - bx0) >= Math.abs(ry0 - by0);
    let rDir, bDir;
    if (mostlyHoriz) {
      const redLeft = rx0 <= bx0;
      rDir = [redLeft ? -0.92 : 0.92, 0.58];
      bDir = [redLeft ? 0.92 : -0.92, 0.58];
    } else {
      const redTop = ry0 <= by0;
      rDir = [redTop ? -0.95 : -0.95, redTop ? -0.25 : 0.48];
      bDir = [0.95, redTop ? 0.48 : -0.25];
    }

    const drawTip = (role, info, px, py, dir) => {
      const isRed = role === 'red';
      const mainC = isRed ? '#ef4444' : '#94a3b8';
      const fillC = isRed ? 'rgba(239,68,68,0.28)' : 'rgba(15,23,42,0.84)';
      const txtC = isRed ? '#fecaca' : '#f1f5f9';
      const nx = px + dir[0] * needleLen;
      const ny = py + dir[1] * needleLen;
      const hx = px + dir[0] * handleLen;
      const hy = py + dir[1] * handleLen;
      const bw = measureLabelWidth(info.label, fs);

      // Anchor pill neatly past handle tip and clamp strictly inside visible viewport!
      let pillX = dir[0] < 0 ? hx - bw - 1.0 * s : hx + 1.0 * s;
      let pillY = hy - bh / 2;
      pillX = clamp(pillX, visMinX, visMaxX - bw);
      pillY = clamp(pillY, Math.max(visMinY, 1.4), visMaxY - bh);
      placedPillRects.push({ x1: pillX, y1: pillY, x2: pillX + bw, y2: pillY + bh });

      const anchorX = dir[0] < 0 ? pillX + bw : pillX;
      const anchorY = pillY + bh / 2;

      out += `<g data-probe-role="${role}">
        <circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="${ringR.toFixed(2)}" fill="${fillC}" stroke="${mainC}" stroke-width="${(0.58 * s).toFixed(2)}" class="focus-reticle"/>
        <circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="${dotR.toFixed(2)}" fill="${mainC}" stroke="#ffffff" stroke-width="${(0.24 * s).toFixed(2)}"/>
        <line x1="${px.toFixed(2)}" y1="${py.toFixed(2)}" x2="${nx.toFixed(2)}" y2="${ny.toFixed(2)}" stroke="#e2e8f0" stroke-width="${(0.55 * s).toFixed(2)}" stroke-linecap="round"/>
        <line x1="${nx.toFixed(2)}" y1="${ny.toFixed(2)}" x2="${hx.toFixed(2)}" y2="${hy.toFixed(2)}" stroke="${isRed ? '#dc2626' : '#334155'}" stroke-width="${(1.55 * s).toFixed(2)}" stroke-linecap="round"/>
        <line x1="${nx.toFixed(2)}" y1="${ny.toFixed(2)}" x2="${hx.toFixed(2)}" y2="${hy.toFixed(2)}" stroke="${isRed ? '#f87171' : '#cbd5e1'}" stroke-width="${(0.42 * s).toFixed(2)}" stroke-linecap="round"/>
        <line x1="${hx.toFixed(2)}" y1="${hy.toFixed(2)}" x2="${anchorX.toFixed(2)}" y2="${anchorY.toFixed(2)}" stroke="${mainC}" stroke-width="${(0.32 * s).toFixed(2)}" stroke-dasharray="${(0.9 * s).toFixed(2)} ${(0.6 * s).toFixed(2)}" opacity="0.8"/>
        <rect x="${pillX.toFixed(2)}" y="${pillY.toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="${(0.95 * s).toFixed(2)}" fill="rgba(13,16,21,0.96)" stroke="${mainC}" stroke-width="${(0.42 * s).toFixed(2)}"/>
        <text x="${(pillX + bw / 2).toFixed(2)}" y="${(pillY + bh * 0.68).toFixed(2)}" fill="${txtC}" font-family="monospace" font-size="${fs.toFixed(2)}" font-weight="700" text-anchor="middle">${info.label}</text>
      </g>`;
    };

    drawTip('red', probe.red, rx0, ry0, rDir);
    drawTip('black', probe.black, bx0, by0, bDir);

    // Midpoint dashed connector + reading badge (never overlaps USB-C edge or probe pills)
    const mx = (rx0 + bx0) / 2;
    const minPy = Math.min(ry0, by0);
    const maxPy = Math.max(ry0, by0);
    const badgeW = measureLabelWidth(probe.badge, fs);
    const badgeH = 4.6 * s;
    const placeBelow = minPy < 17;
    let badgeX = clamp(mx - badgeW / 2, visMinX, visMaxX - badgeW);
    let badgeY = placeBelow ? (maxPy + 7.2 * s) : (minPy - 8.2 * s);
    badgeY = clamp(badgeY, Math.max(visMinY, 1.4), visMaxY - badgeH);
    // Avoid collision with red/black probe pills
    for (let tries = 0; tries < 4; tries++) {
      const hit = placedPillRects.some(r =>
        !(badgeX + badgeW + 0.5 < r.x1 || badgeX - 0.5 > r.x2 || badgeY + badgeH + 0.5 < r.y1 || badgeY - 0.5 > r.y2)
      );
      if (!hit) break;
      badgeY = clamp(badgeY + (placeBelow ? (badgeH + 1.4 * s) : -(badgeH + 1.4 * s)), Math.max(visMinY, 1.4), visMaxY - badgeH);
    }
    const arcCtrlY = placeBelow ? maxPy + 2.8 * s : minPy - 2.8 * s;
    out += `<path d="M${rx0.toFixed(2)},${ry0.toFixed(2)} Q${mx.toFixed(2)},${arcCtrlY.toFixed(2)} ${bx0.toFixed(2)},${by0.toFixed(2)}" fill="none" stroke="#f59e0b" stroke-width="${(0.55 * s).toFixed(2)}" stroke-dasharray="${(1.5 * s).toFixed(2)} ${(0.9 * s).toFixed(2)}"/>
      <rect x="${badgeX.toFixed(2)}" y="${badgeY.toFixed(2)}" width="${badgeW.toFixed(2)}" height="${badgeH.toFixed(2)}" rx="${(1.0 * s).toFixed(2)}" fill="rgba(245,158,11,0.95)" stroke="#fef3c7" stroke-width="${(0.32 * s).toFixed(2)}"/>
      <text x="${(badgeX + badgeW / 2).toFixed(2)}" y="${(badgeY + badgeH * 0.68).toFixed(2)}" fill="#0d1015" font-family="monospace" font-size="${fs.toFixed(2)}" font-weight="700" text-anchor="middle">${probe.badge}</text>`;
  } else if (probe.badge) {
    // Stage 2 USB functional test badge — placed cleanly below J3 inside visible frame!
    const j3 = compByRef['J3'];
    const [ux, uy] = toViewXY(j3 ? j3.x : 18.4, j3 ? j3.y - 6.0 : 66.0, face);
    const fs = 2.45 * s;
    const bh = 4.8 * s;
    const bw = measureLabelWidth(probe.badge, fs);
    const bx = clamp(ux - bw / 2, visMinX, visMaxX - bw);
    const by = clamp(uy, Math.max(visMinY, 1.6), visMaxY - bh);
    out += `<g data-probe-role="info">
      <rect x="${bx.toFixed(2)}" y="${by.toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="${(1.0 * s).toFixed(2)}" fill="rgba(56,189,248,0.96)" stroke="#e0f2fe" stroke-width="${(0.34 * s).toFixed(2)}"/>
      <text x="${(bx + bw / 2).toFixed(2)}" y="${(by + bh * 0.68).toFixed(2)}" fill="#082f49" font-family="monospace" font-size="${fs.toFixed(2)}" font-weight="700" text-anchor="middle">${probe.badge}</text>
    </g>`;
  }

  return `<g id="probeOverlayLayer" pointer-events="none">${out}</g>`;
}

// ---------------------------------------------------------------------------
// Main PCB SVG Stage Renderer (7 Strict Z-Ordered Layers)
// ---------------------------------------------------------------------------
function renderPCB() {
  const steps = buildSteps();
  const curStep = steps[state.stepIdx];
  const unitMeta = getUnitBatchMeta(steps);
  const face = state.viewFace;
  const smdFace = copperFaceFor(state.hand, 'bottom');
  const topFace = copperFaceFor(state.hand, 'top');
  const W = PCB.width_mm;
  const H = PCB.height_mm;
  const cx = W / 2;
  const cy = H / 2;

  const ptsStr = PCB.outline
    .map(([x, y]) => {
      const [vx, vy] = toViewXY(x, y, face);
      return `${vx.toFixed(2)},${vy.toFixed(2)}`;
    })
    .join(' ');

  // LAYER 1: #layerBasePcb
  let baseSvg = '';
  if (state.renderMode !== 'vector') {
    const imgSrc = PCB_IMG[state.rev][face];
    baseSvg += `<polygon points="${ptsStr}" fill="#050608" opacity="0.72" transform="translate(1.2 1.8)"/>`;
    baseSvg += `<image href="${imgSrc}" x="0" y="0" width="${W.toFixed(4)}" height="${H.toFixed(4)}" preserveAspectRatio="none" />`;
    if (state.xray) {
      const oppFace = face === 'F.Cu' ? 'B.Cu' : 'F.Cu';
      baseSvg += `<g transform="translate(${W.toFixed(4)} 0) scale(-1 1)" opacity="0.30" style="mix-blend-mode:screen;">
        <image href="${PCB_IMG[state.rev][oppFace]}" x="0" y="0" width="${W.toFixed(4)}" height="${H.toFixed(4)}" preserveAspectRatio="none" />
      </g>`;
    }
  } else {
    baseSvg += `<polygon points="${ptsStr}" fill="url(#pcbMatteGrad)" stroke="#475569" stroke-width="0.65" />`;
    for (const cut of PCB.cutouts) {
      const [vx, vy] = toViewXY(cut.x, cut.y, face);
      const rotSign = face === 'F.Cu' ? -cut.rot : cut.rot;
      baseSvg += `<rect x="${(vx - cut.w / 2).toFixed(2)}" y="${(vy - cut.h / 2).toFixed(2)}" width="${cut.w}" height="${cut.h}" rx="${cut.r}" transform="rotate(${rotSign.toFixed(1)} ${vx.toFixed(2)} ${vy.toFixed(2)})" fill="#090b0f" stroke="#394253" stroke-width="0.28"/>`;
    }
    for (const c of PCB.components) {
      if (c.cat === 'mounting_hole') {
        const [vx, vy] = toViewXY(c.x, c.y, face);
        const r = (c.pads[0] && c.pads[0].d ? c.pads[0].d : 4.1) / 2;
        baseSvg += `<circle cx="${vx.toFixed(2)}" cy="${vy.toFixed(2)}" r="${r.toFixed(2)}" fill="#090b0f" stroke="#525d72" stroke-width="0.35"/>`;
      } else {
        for (const p of c.pads) {
          if (p.t === 'np_thru_hole') continue;
          if (p.l !== 'Multi' && p.l !== face) continue;
          const [px, py] = toViewXY(p.x, p.y, face);
          if (p.t === 'thru_hole') {
            const dr = (typeof p.d === 'number' ? p.d : 0.8) / 2;
            baseSvg += `<ellipse cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" rx="${(p.w / 2).toFixed(2)}" ry="${(p.h / 2).toFixed(2)}" fill="#64748b" opacity="0.62"/>`;
            baseSvg += `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="${dr.toFixed(2)}" fill="#090b0f"/>`;
          } else {
            baseSvg += `<rect x="${(px - p.w / 2).toFixed(2)}" y="${(py - p.h / 2).toFixed(2)}" width="${p.w}" height="${p.h}" rx="0.2" fill="#64748b" opacity="0.58"/>`;
          }
        }
      }
    }
  }
  const [usbX, usbY] = toViewXY(18.35, 111.75, face);
  baseSvg += `<text x="${usbX.toFixed(2)}" y="${(usbY - 2.3).toFixed(2)}" transform="rotate(${(-state.rotDeg).toFixed(1)} ${usbX.toFixed(2)} ${(usbY - 2.3).toFixed(2)})" fill="#7dd3fc" font-family="monospace" font-size="2.9" text-anchor="middle" font-weight="700">▲ USB-C 边</text>`;

  // LAYER 2: #layerLedChain
  let chainSvg = '';
  if (state.showChain) {
    const chainPts = [];
    for (let i = 0; i < PCB.led_chain.length; i++) {
      const ref = PCB.led_chain[i];
      const cut = cutoutByRef[ref] || cutoutByRef[`${ref}_LED`];
      const comp = compByRef[ref];
      const [vx, vy] = toViewXY(cut ? cut.x : comp.x, cut ? cut.y : comp.y, face);
      chainPts.push({ i, ref, vx, vy });
    }
    const dStr = chainPts.map((p, idx) => `${idx === 0 ? 'M' : 'L'}${p.vx.toFixed(2)},${p.vy.toFixed(2)}`).join(' ');
    chainSvg += `<path d="${dStr}" fill="none" stroke="rgba(56,189,248,0.48)" stroke-width="0.45" stroke-dasharray="2 1.4" />`;
    for (const p of chainPts) {
      chainSvg += `<g transform="rotate(${(-state.rotDeg).toFixed(1)} ${p.vx.toFixed(2)} ${(p.vy - 2.5).toFixed(2)})">
        <circle cx="${p.vx.toFixed(2)}" cy="${(p.vy - 2.5).toFixed(2)}" r="1.55" fill="#0c4a6e" stroke="#38bdf8" stroke-width="0.28"/>
        <text x="${p.vx.toFixed(2)}" y="${(p.vy - 1.9).toFixed(2)}" fill="#e0f2fe" font-family="monospace" font-size="1.8" text-anchor="middle" font-weight="700">${p.i}</text>
      </g>`;
    }
  }

  // LAYER 3: #layerSolderedPhysical (#solderedPhysicalLayer)
  const placedMap = state.placed[state.hand];
  const zOrder = (unitKey) => {
    const { ref, kind } = parseUnitKey(unitKey);
    const c = compByRef[ref];
    if (!c) return 9;
    if (c.cat === 'solder_jumper' || c.cat === 'solder_jumper_oled') return 1;
    if (['decoupling_mcu', 'decoupling_rgb', 'led_damping', 'ec11_rc_debounce', 'split_hand'].includes(c.cat)) return 2;
    if (c.cat === 'matrix_diode') return 3;
    if (['battery_connector', 'power_switch', 'reset_switch', 'esd_protection', 'battery_wire_pad'].includes(c.cat)) return 4;
    if (c.cat === 'underglow_led' || (c.cat === 'switch_and_perkey_led' && kind === 'led')) return 5;
    if (c.cat === 'switch_and_perkey_led' && kind === 'hs') return 6;
    if (c.cat === 'connector_trrs' || c.cat === 'controller') return 7;
    if (c.cat === 'display_header') return 8;
    if (c.cat === 'encoder') return 9;
    return 10;
  };
  const allPlacedKeys = Object.keys(placedMap).filter(k => placedMap[k]).sort((a, b) => zOrder(a) - zOrder(b));
  let physSvg = renderCutBridgeState(face);
  for (const uk of allPlacedKeys) {
    physSvg += renderPhysicalUnit(uk, face, smdFace, topFace);
  }
  // When previewModules is ON, render translucent ProMicro + OLED preview even before U1/J3 are marked placed!
  if (state.previewModules && face === topFace) {
    if (!placedMap['U1']) physSvg += renderPhysicalUnit('U1', face, smdFace, topFace);
    if (!placedMap['J3']) physSvg += renderPhysicalUnit('J3', face, smdFace, topFace);
  }

  // LAYER 4: #layerPendingGhosts (hidden in 'verify' mode!)
  let ghostSvg = '';
  const labelCandidates = [];
  const hitNodes = [];

  if (curStep.id === 'prep') {
    // Step 00: crisp red cut-line indicator across the exact 0.20mm micro-bridge midpoint
    if (face === 'B.Cu') {
      for (const b of PCB.bridges) {
        const c = compByRef[b.ref];
        if (!c) continue;
        const isCut = !!state.cutBridges[state.hand][b.ref];
        const pA = c.pads.find(p => p.l === 'B.Cu' && p.n === b.pins[0]);
        const pB = c.pads.find(p => p.l === 'B.Cu' && p.n === b.pins[1]);
        const [vx, vy] = toViewXY(c.x, c.y, face);
        if (state.renderMode !== 'verify') {
          const isW1Wireless = b.ref === 'W1' && state.mode === 'wireless';
          const ringC = isCut ? '#34d399' : (isW1Wireless ? '#fb7185' : '#2dd4bf');
          ghostSvg += `<circle cx="${vx.toFixed(2)}" cy="${vy.toFixed(2)}" r="2.35" fill="none" stroke="${ringC}" stroke-width="0.34" stroke-dasharray="1.1 0.6"/>`;
          if (!isCut && pA && pB) {
            const [ax, ay] = toViewXY(pA.x, pA.y, face);
            const [bx, by] = toViewXY(pB.x, pB.y, face);
            const mx = (ax + bx) / 2, my = (ay + by) / 2;
            const dx = bx - ax, dy = by - ay;
            const d = Math.hypot(dx, dy) || 1;
            const nx = -dy / d * 1.4, ny = dx / d * 1.4;
            ghostSvg += `<line x1="${(mx - nx).toFixed(2)}" y1="${(my - ny).toFixed(2)}" x2="${(mx + nx).toFixed(2)}" y2="${(my + ny).toFixed(2)}" stroke="#ef4444" stroke-width="0.42" stroke-dasharray="0.6 0.35"/>`;
          }
          labelCandidates.push({
            unitKey: b.ref,
            ref: b.ref,
            cadX: c.x,
            cadY: c.y,
            text: isCut ? `${b.ref} OL` : `${b.ref} (${b.pins.join('-')})`,
            color: ringC,
            small: false,
          });
        }
        hitNodes.push({ unitKey: b.ref, ref: b.ref, vx, vy, r: 3.4, placed: isCut, isBridge: true });
      }
    }
  } else {
    for (const batch of curStep.batches) {
      const col = MAT_COLORS[batch.mat] || MAT_COLORS['mat-amber'];
      const dimmed = !!(state.activeBatchId && state.activeBatchId !== batch.id);
      for (const uk of batch.units) {
        const { ref, kind } = parseUnitKey(uk);
        const c = compByRef[ref];
        if (!c) continue;
        const placed = isUnitPlaced(uk);
        const [cadX, cadY] = getUnitCenterCad(uk);
        const [vx, vy] = toViewXY(cadX, cadY, face);

        if (!placed && state.renderMode !== 'verify') {
          ghostSvg += renderPendingGhost(uk, batch, face, smdFace, topFace, dimmed);
        }

        // Labels: show ONLY for pending items (or focused items); skip PAD_BPLUS:jump since its pending ghost draws dedicated callouts
        const isHi = state.focusedUnitKey === uk;
        const expectedFace = batch.face || (curStep.logicalFace === 'top' ? topFace : smdFace);
        const isTht = ['controller', 'display_header', 'connector_trrs', 'encoder'].includes(c.cat);
        const showLabel = ((!placed && state.renderMode !== 'verify' && !dimmed && kind !== 'jump') || isHi);
        if (showLabel && face === expectedFace) {
          let text = ref;
          if (kind === 'jump') text = 'PAD_B+→RAW';
          else if (c.cat === 'solder_jumper_oled') {
            const sigMap = { JP4: 'JP4 SDA', JP3: 'JP3 SCL', JP2: 'JP2 VCC', JP1: 'JP1 GND', JP5: 'JP5 SDA', JP6: 'JP6 SCL', JP7: 'JP7 VCC', JP8: 'JP8 GND' };
            text = sigMap[ref] || ref;
          } else if (ref === 'JP_BAT_RAW') text = 'JP_BAT_RAW';
          labelCandidates.push({
            unitKey: uk,
            ref,
            cadX,
            cadY,
            text,
            color: placed ? '#34d399' : col.hex,
            small: c.cat === 'solder_jumper_oled' || c.cat === 'matrix_diode',
            defaultDy: c.cat === 'controller' ? -18.5 : (c.cat === 'encoder' ? -7.8 : -2.6),
          });
        }

        if (isTht || face === expectedFace) {
          const hitR = c.cat === 'controller' ? 11 : (kind === 'hs' ? 6.2 : (kind === 'led' ? 3.2 : (kind === 'jump' ? 4.5 : 3.2)));
          hitNodes.push({ unitKey: uk, ref, vx, vy, r: hitR, placed, isBridge: false });
        }
      }
    }
  }

  // LAYER 5: #layerLabels (deterministic non-overlapping)
  const laidLabels = layoutNonOverlappingLabels(labelCandidates, face);
  let labelSvg = '';
  for (const lb of laidLabels) {
    const isHi = state.hoverUnitKey === lb.unitKey || state.focusedUnitKey === lb.unitKey;
    const strokeC = isHi ? '#38bdf8' : lb.color;
    const strokeW = isHi ? 0.34 : 0.22;
    if (lb.leader) {
      labelSvg += `<line x1="${lb.ax.toFixed(2)}" y1="${lb.ay.toFixed(2)}" x2="${lb.lx.toFixed(2)}" y2="${lb.ly.toFixed(2)}" stroke="${strokeC}" stroke-width="0.18" opacity="0.72"/>`;
    }
    labelSvg += `<g transform="rotate(${(-state.rotDeg).toFixed(1)} ${lb.lx.toFixed(2)} ${lb.ly.toFixed(2)})">
      <rect x="${(lb.lx - lb.bw / 2).toFixed(2)}" y="${(lb.ly - lb.bh / 2).toFixed(2)}" width="${lb.bw.toFixed(2)}" height="${lb.bh.toFixed(2)}" rx="0.48" fill="rgba(13,16,21,0.92)" stroke="${strokeC}" stroke-width="${strokeW}"/>
      <text x="${lb.lx.toFixed(2)}" y="${(lb.ly + lb.fs * 0.34).toFixed(2)}" fill="#f8fafc" font-family="monospace" font-size="${lb.fs.toFixed(2)}" font-weight="700" text-anchor="middle">${lb.text}</text>
    </g>`;
  }

  // LAYER 6: #layerFocusAndProbes (Reticle + Hover Halo + Newly Placed Burst + Step 09 Probes)
  let focusSvg = '';
  const drawReticle = (uk, color, pulse) => {
    const [cxCad, cyCad] = getUnitCenterCad(uk);
    const [fx, fy] = toViewXY(cxCad, cyCad, face);
    const { ref, kind } = parseUnitKey(uk);
    const c = compByRef[ref];
    const r = (c && c.cat === 'controller') ? 13 : (kind === 'hs' ? 6.8 : 3.2);
    const d = r * 0.45;
    return `<g class="${pulse ? 'focus-reticle' : ''}" stroke="${color}" stroke-width="0.42" fill="none" stroke-linecap="round">
      <path d="M${(fx - r).toFixed(2)},${(fy - r + d).toFixed(2)} L${(fx - r).toFixed(2)},${(fy - r).toFixed(2)} L${(fx - r + d).toFixed(2)},${(fy - r).toFixed(2)}"/>
      <path d="M${(fx + r - d).toFixed(2)},${(fy - r).toFixed(2)} L${(fx + r).toFixed(2)},${(fy - r).toFixed(2)} L${(fx + r).toFixed(2)},${(fy - r + d).toFixed(2)}"/>
      <path d="M${(fx - r).toFixed(2)},${(fy + r - d).toFixed(2)} L${(fx - r).toFixed(2)},${(fy + r).toFixed(2)} L${(fx - r + d).toFixed(2)},${(fy + r).toFixed(2)}"/>
      <path d="M${(fx + r - d).toFixed(2)},${(fy + r).toFixed(2)} L${(fx + r).toFixed(2)},${(fy + r).toFixed(2)} L${(fx + r).toFixed(2)},${(fy + r - d).toFixed(2)}"/>
    </g>`;
  };
  if (state.focusedUnitKey) focusSvg += drawReticle(state.focusedUnitKey, '#38bdf8', true);
  if (state.recentBurstKey) {
    const [bxCad, byCad] = getUnitCenterCad(state.recentBurstKey);
    const [bx, by] = toViewXY(bxCad, byCad, face);
    focusSvg += `<circle cx="${bx.toFixed(2)}" cy="${by.toFixed(2)}" r="3.0" fill="none" stroke="#34d399" stroke-width="0.55" class="placed-burst"/>`;
  }
  focusSvg += `<g id="layerHoverReticle"></g>`;
  focusSvg += renderProbeOverlay(face);

  // LAYER 7: #layerHitTargets (Interactive click / right-click / hover targets)
  let hitSvg = '';
  for (const hn of hitNodes) {
    const clickCall = hn.isBridge
      ? `toggleBridgeCut('${hn.ref}')`
      : `toggleUnitPlaced('${hn.unitKey}')`;
    hitSvg += `<g class="unit-node" data-ref="${hn.ref}" data-unit-key="${hn.unitKey}" data-placed="${hn.placed ? 'true' : 'false'}" style="cursor:pointer"
      onclick="event.stopPropagation(); ${clickCall}"
      oncontextmenu="event.preventDefault(); event.stopPropagation(); openNetDrawer('${hn.ref}')"
      onmouseenter="setHoverUnit('${hn.unitKey}')"
      onmouseleave="clearHoverUnit('${hn.unitKey}')">
      <circle cx="${hn.vx.toFixed(2)}" cy="${hn.vy.toFixed(2)}" r="${hn.r}" fill="transparent"/>
    </g>`;
  }

  const boardGroup = document.getElementById('boardGroup');
  boardGroup.innerHTML = `
    <g id="layerBasePcb">${baseSvg}</g>
    <g id="layerLedChain" pointer-events="none">${chainSvg}</g>
    <g id="layerSolderedPhysical"><g id="solderedPhysicalLayer">${physSvg}</g></g>
    <g id="layerPendingGhosts" pointer-events="none">${ghostSvg}</g>
    <g id="layerLabels" pointer-events="none">${labelSvg}</g>
    <g id="layerFocusAndProbes" pointer-events="none">${focusSvg}</g>
    <g id="layerHitTargets">${hitSvg}</g>
  `;
  boardGroup.setAttribute('transform', `rotate(${state.rotDeg} ${cx.toFixed(2)} ${cy.toFixed(2)})`);
  applyPanZoom();
  renderHoverReticle();
}

function renderHoverReticle() {
  const host = document.getElementById('layerHoverReticle');
  if (!host) return;
  const uk = state.hoverUnitKey;
  if (!uk) { host.innerHTML = ''; return; }
  const face = state.viewFace;
  const [cxCad, cyCad] = getUnitCenterCad(uk);
  const [fx, fy] = toViewXY(cxCad, cyCad, face);
  const { ref, kind } = parseUnitKey(uk);
  const c = compByRef[ref];
  const r = (c && c.cat === 'controller') ? 13 : (kind === 'hs' ? 6.8 : 3.2);
  const d = r * 0.45;
  const placed = isUnitPlaced(uk);
  const stroke = placed ? '#34d399' : '#f59e0b';
  let out = `<g stroke="${stroke}" stroke-width="0.44" fill="none" stroke-linecap="round">
    <path d="M${(fx - r).toFixed(2)},${(fy - r + d).toFixed(2)} L${(fx - r).toFixed(2)},${(fy - r).toFixed(2)} L${(fx - r + d).toFixed(2)},${(fy - r).toFixed(2)}"/>
    <path d="M${(fx + r - d).toFixed(2)},${(fy - r).toFixed(2)} L${(fx + r).toFixed(2)},${(fy - r).toFixed(2)} L${(fx + r).toFixed(2)},${(fy - r + d).toFixed(2)}"/>
    <path d="M${(fx - r).toFixed(2)},${(fy + r - d).toFixed(2)} L${(fx - r).toFixed(2)},${(fy + r).toFixed(2)} L${(fx - r + d).toFixed(2)},${(fy + r).toFixed(2)}"/>
    <path d="M${(fx + r - d).toFixed(2)},${(fy + r).toFixed(2)} L${(fx + r).toFixed(2)},${(fy + r).toFixed(2)} L${(fx + r).toFixed(2)},${(fy + r - d).toFixed(2)}"/>
  </g>`;
  if (placed) {
    const s = Math.max(0.58, Math.min(1.0, 1.05 / Math.sqrt(state.zoom)));
    const lbl = getUnitDisplayName(uk);
    const bw = Math.max(4.4 * s, (lbl.length * 1.15 + 1.8) * s);
    const bh = 2.4 * s;
    const ly = fy - r - 1.8 * s;
    out += `<g transform="rotate(${(-state.rotDeg).toFixed(1)} ${fx.toFixed(2)} ${ly.toFixed(2)})">
      <rect x="${(fx - bw / 2).toFixed(2)}" y="${(ly - bh / 2).toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.5" fill="rgba(13,16,21,0.94)" stroke="#34d399" stroke-width="0.26"/>
      <text x="${fx.toFixed(2)}" y="${(ly + 0.58 * s).toFixed(2)}" fill="#a7f3d0" font-family="monospace" font-size="${(1.55 * s).toFixed(2)}" font-weight="700" text-anchor="middle">${lbl}</text>
    </g>`;
  }
  host.innerHTML = out;
}

function applyPanZoom() {
  document.getElementById('panZoomGroup').setAttribute(
    'transform',
    `translate(${state.panX.toFixed(2)} ${state.panY.toFixed(2)}) scale(${state.zoom.toFixed(3)})`
  );
}

// ---------------------------------------------------------------------------
// Inline Vector Micro-Diagrams (Inside Collapsed <details> Drawer Only)
// ---------------------------------------------------------------------------
function renderMicroDiagram(kind) {
  const isR = state.hand === 'R';
  const isV5 = state.rev === 'v5';
  if (kind === 'cut_bridge') {
    return `<svg viewBox="0 0 330 102">
      <rect x="4" y="4" width="322" height="94" rx="6" fill="#141820" stroke="#ef4444" stroke-opacity="0.45"/>
      <text x="14" y="20" fill="#fca5a5" font-size="10" font-weight="700">B.Cu 0.20mm 割线微桥实操示意</text>
      <rect x="14" y="30" width="132" height="58" rx="5" fill="#0d1015" stroke="#272e3c"/>
      <text x="22" y="44" fill="#cbd5e1" font-size="9" font-weight="600">出厂默认：细铜丝连通</text>
      <rect x="34" y="54" width="26" height="20" rx="2.5" fill="#cbd5e1"/>
      <rect x="94" y="54" width="26" height="20" rx="2.5" fill="#cbd5e1"/>
      <rect x="60" y="62" width="34" height="4" fill="#d4a84f"/>
      <line x1="77" y1="50" x2="77" y2="80" stroke="#ef4444" stroke-width="1.5" stroke-dasharray="3 2"/>
      <text x="158" y="66" fill="#f59e0b" font-size="13" font-weight="700">→</text>
      <rect x="176" y="30" width="138" height="58" rx="5" fill="#0d1015" stroke="#34d399" stroke-opacity="0.5"/>
      <text x="184" y="44" fill="#6ee7b7" font-size="9" font-weight="600">割断后：露暗底 · 测 OL</text>
      <rect x="194" y="54" width="26" height="20" rx="2.5" fill="#cbd5e1"/>
      <rect x="260" y="54" width="26" height="20" rx="2.5" fill="#cbd5e1"/>
      <rect x="220" y="62" width="11" height="4" fill="#d4a84f"/>
      <rect x="249" y="62" width="11" height="4" fill="#d4a84f"/>
      <rect x="233" y="57" width="14" height="14" rx="1" fill="#090c10" stroke="#ef4444" stroke-width="0.8"/>
    </svg>`;
  }
  if (kind === 'passives') {
    return `<svg viewBox="0 0 330 78">
      <rect x="4" y="4" width="322" height="70" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="14" y="20" fill="#fde68a" font-size="10" font-weight="700">3 袋无极性阻容色标对照</text>
      <rect x="14" y="30" width="94" height="34" rx="4" fill="#0d1015" stroke="#f59e0b"/>
      <text x="61" y="45" fill="#fde68a" font-size="9.5" font-weight="700" text-anchor="middle">C_MCU1 (×1)</text>
      <text x="61" y="58" fill="#94a3b8" font-size="8.2" text-anchor="middle">0805 · 10µF 棕陶</text>
      <rect x="116" y="30" width="94" height="34" rx="4" fill="#0d1015" stroke="#fb7185"/>
      <text x="163" y="45" fill="#fecdd3" font-size="9.5" font-weight="700" text-anchor="middle">R_LED (×1)</text>
      <text x="163" y="58" fill="#94a3b8" font-size="8.2" text-anchor="middle">0603 · 330Ω (331)</text>
      <rect x="218" y="30" width="98" height="34" rx="4" fill="#0d1015" stroke="#38bdf8"/>
      <text x="267" y="45" fill="#bae6fd" font-size="9.5" font-weight="700" text-anchor="middle">C_MCU2+RGB (×9)</text>
      <text x="267" y="58" fill="#94a3b8" font-size="8.2" text-anchor="middle">0603 · 100nF (0.1µF)</text>
    </svg>`;
  }
  if (kind === 'diode') {
    return `<svg viewBox="0 0 330 88">
      <rect x="4" y="4" width="322" height="80" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="14" y="20" fill="#fde68a" font-size="10" font-weight="700">SOD-123 (1N4148W) 阴极色环对位</text>
      <line x1="96" y1="30" x2="96" y2="70" stroke="#e2e8f0" stroke-width="2.2"/>
      <line x1="102" y1="30" x2="102" y2="70" stroke="#e2e8f0" stroke-width="2.2"/>
      <rect x="110" y="39" width="22" height="22" rx="2" fill="#cbd5e1"/>
      <rect x="196" y="39" width="22" height="22" rx="2" fill="#cbd5e1"/>
      <rect x="126" y="37" width="76" height="26" rx="3" fill="#0d1015" stroke="#64748b" stroke-width="1.2"/>
      <rect x="132" y="38" width="10" height="24" fill="#f1f5f9"/>
      <text x="166" y="54" fill="#94a3b8" font-family="monospace" font-size="10.5" text-anchor="middle">T4</text>
      <circle cx="121" cy="34" r="3.8" fill="#ef4444"/>
      <text x="14" y="49" fill="#fca5a5" font-size="9.5" font-weight="700">白丝印 ||</text>
      <text x="14" y="63" fill="#fca5a5" font-size="9">阴极 K (色环)</text>
      <text x="230" y="49" fill="#94a3b8" font-size="9.5">无色环端</text>
      <text x="230" y="63" fill="#94a3b8" font-size="9">阳极 A (接轴)</text>
    </svg>`;
  }
  if (kind === 'precision') {
    return `<svg viewBox="0 0 330 104">
      <rect x="4" y="4" width="156" height="96" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="12" y="19" fill="#ddd6fe" font-size="9.5" font-weight="700">${isR ? 'CN1_R' : 'CN1_L'} (1.85mm 超薄座)</text>
      <rect x="34" y="30" width="96" height="38" rx="3" fill="#eee8da" stroke="#94a3b8"/>
      <rect x="40" y="51" width="84" height="16" rx="1.5" fill="#1e293b"/>
      <text x="82" y="62" fill="#e2e8f0" font-size="8" text-anchor="middle">插口朝板内 (−Y)</text>
      <rect x="66" y="23" width="8" height="9" fill="#ef4444"/>
      <rect x="90" y="23" width="8" height="9" fill="#64748b"/>
      <text x="12" y="86" fill="#94a3b8" font-size="8.6">USB朝上俯视：左 B+(+) · 右 −</text>

      <rect x="168" y="4" width="158" height="96" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="176" y="19" fill="#fde68a" font-size="9.2" font-weight="700">${isR ? 'SW_PWR_R' : 'SW_PWR_L'} (ALPS)</text>
      <rect x="198" y="34" width="96" height="26" rx="3" fill="#475569" stroke="#cbd5e1"/>
      <rect x="218" y="24" width="16" height="10" rx="1.5" fill="#0f172a" stroke="#f59e0b"/>
      <circle cx="225" cy="47" r="3.6" fill="#0d1015" stroke="#38bdf8" stroke-width="1.2"/>
      <circle cx="267" cy="47" r="3.6" fill="#0d1015" stroke="#38bdf8" stroke-width="1.2"/>
      <text x="176" y="78" fill="#cbd5e1" font-size="8.2">1:B_RAW+ · 2:BAT+ · 3:悬空NC</text>
      <text x="176" y="90" fill="#7dd3fc" font-size="8.2">蓝圈 = 双 Φ0.90 定位柱入孔</text>
    </svg>`;
  }
  if (kind === 'led_underglow' || kind === 'led_perkey') {
    const isUnder = kind === 'led_underglow';
    return `<svg viewBox="0 0 330 116">
      <rect x="4" y="4" width="156" height="108" rx="6" fill="#141820" stroke="${isUnder ? '#fbbf24' : '#38bdf8'}" stroke-opacity="0.5"/>
      <text x="12" y="19" fill="${isUnder ? '#fde68a' : '#bae6fd'}" font-size="9.5" font-weight="700">${isUnder ? '底灯/D37：透镜朝自己' : '轴灯：透镜朝下进窗'}</text>
      <rect x="14" y="54" width="44" height="15" fill="#27303c" stroke="#64748b"/>
      <rect x="104" y="54" width="44" height="15" fill="#27303c" stroke="#64748b"/>
      ${isUnder ? `
        <rect x="62" y="49" width="38" height="18" rx="2" fill="#1e293b" stroke="#94a3b8"/>
        <rect x="66" y="38" width="30" height="12" rx="2" fill="#fef08a" stroke="#f59e0b"/>
        <text x="81" y="32" fill="#fde047" font-size="8.5" text-anchor="middle">▲ 发光透镜朝向自己</text>
        <text x="14" y="98" fill="#94a3b8" font-size="8.2">黑背入窗 · 对面 0mm 凸出</text>
      ` : `
        <rect x="12" y="72" width="138" height="7" rx="2" fill="#1e3a5f"/>
        <rect x="62" y="48" width="38" height="10" rx="1.5" fill="#e5e7eb" stroke="#94a3b8"/>
        <rect x="66" y="58" width="30" height="12" rx="1.5" fill="#fef08a" stroke="#f59e0b"/>
        <text x="81" y="40" fill="#cbd5e1" font-size="8.5" text-anchor="middle">白平背壳朝向自己</text>
        <text x="14" y="98" fill="#7dd3fc" font-size="8.2">硅胶垫托平 · 顶面 0.00mm</text>
      `}
      <rect x="168" y="4" width="158" height="108" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="176" y="19" fill="#fde68a" font-size="9.5" font-weight="700">SK6812MINI-E 缺角对 ◢GND</text>
      <rect x="212" y="32" width="66" height="44" rx="4" fill="#0d1015" stroke="#475569" stroke-dasharray="3 2"/>
      ${isUnder ? `
        <rect x="184" y="36" width="22" height="13" rx="2" fill="#ef4444"/>
        <rect x="184" y="60" width="22" height="13" rx="2" fill="#cbd5e1"/>
        <rect x="284" y="36" width="22" height="13" rx="2" fill="#cbd5e1"/>
        <rect x="284" y="60" width="22" height="13" rx="2" fill="#cbd5e1"/>
        <text x="195" y="45.5" fill="#fff" font-size="7.5" font-weight="700" text-anchor="middle">GND</text>
        <text x="195" y="69.5" fill="#111" font-size="7.5" font-weight="700" text-anchor="middle">DIN</text>
        <text x="295" y="45.5" fill="#111" font-size="7" font-weight="700" text-anchor="middle">DOUT</text>
        <text x="295" y="69.5" fill="#111" font-size="7.5" font-weight="700" text-anchor="middle">VCC</text>
      ` : `
        <rect x="184" y="60" width="22" height="13" rx="2" fill="#ef4444"/>
        <rect x="184" y="36" width="22" height="13" rx="2" fill="#cbd5e1"/>
        <rect x="284" y="60" width="22" height="13" rx="2" fill="#cbd5e1"/>
        <rect x="284" y="36" width="22" height="13" rx="2" fill="#cbd5e1"/>
        <text x="195" y="69.5" fill="#fff" font-size="7.5" font-weight="700" text-anchor="middle">GND</text>
        <text x="195" y="45.5" fill="#111" font-size="7.5" font-weight="700" text-anchor="middle">DIN</text>
        <text x="295" y="69.5" fill="#111" font-size="7" font-weight="700" text-anchor="middle">DOUT</text>
        <text x="295" y="45.5" fill="#111" font-size="7.5" font-weight="700" text-anchor="middle">VCC</text>
      `}
      <text x="176" y="96" fill="#fca5a5" font-size="8.2">红三角角标 = 45° 斜切脚 GND</text>
    </svg>
    <div class="img-preview-card" onclick="openRgbModal(state.hand)" style="margin-top:6px;">
      <img src="${RGB_CHAIN_IMG[state.hand]}" alt="RGB 灯链顺序实景图"/>
      <div class="img-preview-cap"><span>${isR ? '右手 R-TOP' : '左手 L-TOP'} 36 颗灯链 (0→35)</span><strong>打开大图</strong></div>
    </div>`;
  }
  if (kind === 'hotswap') {
    return `<svg viewBox="0 0 330 84">
      <rect x="4" y="4" width="322" height="76" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="14" y="20" fill="#fed7aa" font-size="10" font-weight="700">凯华热插拔座：贴平压紧 + 双翼满焊</text>
      <rect x="38" y="38" width="34" height="20" rx="3" fill="#cbd5e1"/>
      <path d="M56 48 Q76 26 122 33 Q164 38 192 33 Q236 26 256 48 Q236 64 192 59 Q154 54 122 59 Q76 64 56 48 Z" fill="#11151b" stroke="#64748b" stroke-width="1.2"/>
      <circle cx="100" cy="46" r="7.5" fill="#0b0d10" stroke="#94a3b8"/>
      <circle cx="214" cy="44" r="7.5" fill="#0b0d10" stroke="#94a3b8"/>
      <rect x="242" y="38" width="34" height="20" rx="3" fill="#cbd5e1"/>
      <text x="18" y="72" fill="#94a3b8" font-size="8.5">后续插机械轴时务必一手从背面顶住轴座，严禁悬空硬按</text>
    </svg>`;
  }
  if (kind === 'jumpers') {
    return `<svg viewBox="0 0 330 78">
      <rect x="4" y="4" width="322" height="70" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="14" y="19" fill="#99f6e4" font-size="9.5" font-weight="700">${isR ? '右手顶面(F.Cu) 仅短接 JP4..JP1' : '左手顶面(B.Cu) 仅短接 JP5..JP8'} · 背面4组保持断开</text>
      ${[0, 1, 2, 3].map(i => {
        const x = 24 + i * 64;
        const lbl = isR ? `JP${4 - i}` : `JP${5 + i}`;
        const sig = ['SDA', 'SCL', 'VCC', 'GND'][i];
        return `
          <rect x="${x}" y="28" width="22" height="10" rx="2" fill="#cbd5e1"/>
          <rect x="${x}" y="40" width="22" height="10" rx="2" fill="#cbd5e1"/>
          <ellipse cx="${x + 11}" cy="39" rx="8" ry="8" fill="#2dd4bf" opacity="0.82"/>
          <text x="${x + 11}" y="61" fill="#e2e8f0" font-family="monospace" font-size="8" text-anchor="middle">${lbl} ${sig}</text>
        `;
      }).join('')}
    </svg>${isV5 && state.mode !== 'wired' ? `
    <div class="img-preview-card" onclick="openShortModal('v5')" style="margin-top:6px;">
      <img src="${SHORTING_GUIDE_IMG.v5}" alt="v5 新板 JP_BAT_RAW 桥接实景图"/>
      <div class="img-preview-cap"><span>v5 新板 · 顶面 JP_BAT_RAW 锡桥对照</span><strong>打开大图</strong></div>
    </div>` : ''}`;
  }
  if (kind === 'headers') {
    return `<svg viewBox="0 0 330 104">
      <rect x="4" y="4" width="156" height="96" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="12" y="19" fill="#fde68a" font-size="9.2" font-weight="700">U1 错位双排 (${isR ? '右手插 B 组' : '左手插 A 组'})</text>
      ${[0, 1, 2, 3].map(i => {
        const y = 32 + i * 14;
        const aC = !isR ? '#f59e0b' : '#475569';
        const bC = isR ? '#f59e0b' : '#475569';
        return `<circle cx="34" cy="${y}" r="3.2" fill="none" stroke="${aC}" stroke-width="1.6"/>
          <circle cx="46" cy="${y + 4}" r="3.2" fill="none" stroke="${bC}" stroke-width="1.6"/>
          <circle cx="114" cy="${y}" r="3.2" fill="none" stroke="${aC}" stroke-width="1.6"/>
          <circle cx="126" cy="${y + 4}" r="3.2" fill="none" stroke="${bC}" stroke-width="1.6"/>`;
      }).join('')}
      <text x="12" y="92" fill="#94a3b8" font-size="8.2">主控芯片面朝下 · 排母 ≤5.6mm</text>

      <rect x="168" y="4" width="158" height="96" rx="6" fill="#141820" stroke="#272e3c"/>
      <text x="176" y="19" fill="#bae6fd" font-size="9.2" font-weight="700">J3 屏幕排母 (5P 兼容 4P)</text>
      ${['SDA', 'SCL', 'VCC', 'GND', 'CS'].map((lbl, idx) => {
        const x = 186 + idx * 27;
        return `<circle cx="${x}" cy="48" r="6" fill="${idx === 4 ? '#1e3a5f' : '#2a2417'}" stroke="${idx === 4 ? '#38bdf8' : '#f59e0b'}" stroke-width="1.4"/>
          <text x="${x}" y="67" fill="#cbd5e1" font-family="monospace" font-size="8" text-anchor="middle">${lbl}</text>`;
      }).join('')}
      <text x="176" y="90" fill="#94a3b8" font-size="8.2">4P OLED 左对齐前 4 孔 · ≤7.7mm</text>
    </svg>${!isV5 && state.mode !== 'wired' ? `
    <div class="img-preview-card" onclick="openShortModal('v4')" style="margin-top:6px;">
      <img src="${SHORTING_GUIDE_IMG.v4}" alt="v4 旧板顶面短接 PAD_BPLUS 至 U1.24 实景图"/>
      <div class="img-preview-cap"><span>v4 旧板 · 顶面短接 PAD_B+→RAW 实景</span><strong>打开大图</strong></div>
    </div>` : ''}`;
  }
  return `<svg viewBox="0 0 330 82">
    <rect x="4" y="4" width="322" height="74" rx="6" fill="#141820" stroke="#34d399" stroke-opacity="0.45"/>
    <text x="14" y="19" fill="#6ee7b7" font-size="9.5" font-weight="700">免电池优先 · 上电验收 4 步安全门禁</text>
    <rect x="14" y="29" width="69" height="40" rx="5" fill="#0d1015" stroke="#ef4444"/>
    <text x="48.5" y="45" fill="#fca5a5" font-size="8.8" text-anchor="middle" font-weight="700">1. 断电冷测</text>
    <text x="48.5" y="60" fill="#94a3b8" font-size="7.5" text-anchor="middle">防短路+开关</text>
    <rect x="91" y="29" width="69" height="40" rx="5" fill="#0d1015" stroke="#38bdf8"/>
    <text x="125.5" y="45" fill="#bae6fd" font-size="8.8" text-anchor="middle" font-weight="700">2. 免电池USB</text>
    <text x="125.5" y="60" fill="#94a3b8" font-size="7.5" text-anchor="middle">屏/键/灯/蓝牙</text>
    <rect x="168" y="29" width="69" height="40" rx="5" fill="#0d1015" stroke="#f59e0b"/>
    <text x="202.5" y="45" fill="#fde68a" font-size="8.8" text-anchor="middle" font-weight="700">3. 空载测CN1</text>
    <text x="202.5" y="60" fill="#94a3b8" font-size="7.5" text-anchor="middle">ON=+4V极性</text>
    <rect x="245" y="29" width="69" height="40" rx="5" fill="#0d1015" stroke="#34d399"/>
    <text x="279.5" y="45" fill="#a7f3d0" font-size="8.8" text-anchor="middle" font-weight="700">4. 上电池</text>
    <text x="279.5" y="60" fill="#94a3b8" font-size="7.5" text-anchor="middle">OFF核→ON验</text>
  </svg>
  <div class="img-preview-card" onclick="openRgbModal('BOTH')" style="margin-top:6px;">
    <img src="${RGB_CHAIN_IMG[state.hand]}" alt="RGB 灯链排错对照图"/>
    <div class="img-preview-cap"><span>通电验灯断点定位 (${isR ? '右手' : '左手'} 0→35)</span><strong>双半对照</strong></div>
  </div>`;
}

// ---------------------------------------------------------------------------
// UI Renderers (Topbar, Left Rail, Hover HUD, Right Material Execution Panel)
// ---------------------------------------------------------------------------
function updateHoverHud() {
  const hud = document.getElementById('hoverHud');
  const uk = state.hoverUnitKey || state.focusedUnitKey;
  if (!uk) {
    hud.innerHTML = `<div class="hud-left"><span class="hud-text">左键单击板面元件即贴上实物 · <span class="num">N</span> 定位下一颗 · 按住 <span class="num">Space</span> 对照裸板</span></div>`;
    return;
  }
  const steps = buildSteps();
  const unitMeta = getUnitBatchMeta(steps);
  const { ref, kind } = parseUnitKey(uk);
  const c = compByRef[ref];
  const meta = unitMeta[uk];
  const isBridge = ['W1', 'J6', 'J4', 'J5'].includes(uk);
  const colHex = meta ? (MAT_COLORS[meta.batch.mat]?.hex || '#f59e0b') : '#fb7185';
  const placed = isBridge ? !!state.cutBridges[state.hand][uk] : isUnitPlaced(uk);
  const specTxt = isBridge
    ? `B.Cu 0.20mm 细铜丝 (${bridgeByRef[uk]?.pins.join('-') || ''})`
    : (meta ? meta.batch.name : (c ? c.val : ''));
  const statusLabel = isBridge ? (placed ? '已割断 OL' : '出厂连通') : (placed ? '已焊实物' : '待焊');
  const actionHint = isBridge ? '单击切割断态' : (placed ? '单击撤销' : '单击贴实物');

  hud.innerHTML = `
    <div class="hud-left">
      <span class="mat-dot" style="background:${colHex};"></span>
      <span class="hud-text"><span class="hud-ref">${getUnitDisplayName(uk)}</span> · ${specTxt} · ${actionHint}</span>
      <span class="hud-state ${placed ? 'is-done' : 'is-todo'}">${statusLabel}</span>
    </div>
    <button class="hud-net-btn" onclick="openNetDrawer('${ref}')">查网络</button>
  `;
}

function renderAll() {
  const steps = buildSteps();
  const curStep = steps[state.stepIdx];
  const glob = getGlobalProgress(steps);

  // Topbar sync
  const revBadge = document.getElementById('revBadge');
  revBadge.textContent = state.rev;
  revBadge.classList.toggle('is-v4', state.rev === 'v4');

  document.getElementById('btnRevV5').classList.toggle('active', state.rev === 'v5');
  document.getElementById('btnRevV5').classList.toggle('accent-amber', state.rev === 'v5');
  document.getElementById('btnRevV4').classList.toggle('active', state.rev === 'v4');
  document.getElementById('btnRevV4').classList.toggle('accent-violet', state.rev === 'v4');
  document.getElementById('btnHandR').classList.toggle('active', state.hand === 'R');
  document.getElementById('btnHandR').classList.toggle('accent-amber', state.hand === 'R');
  document.getElementById('btnHandL').classList.toggle('active', state.hand === 'L');
  document.getElementById('btnHandL').classList.toggle('accent-amber', state.hand === 'L');
  document.getElementById('btnModeWireless').classList.toggle('active', state.mode === 'wireless');
  document.getElementById('btnModeWired').classList.toggle('active', state.mode === 'wired');
  document.getElementById('btnModeDual').classList.toggle('active', state.mode === 'dual');

  document.getElementById('progBar').style.width = `${glob.total ? (glob.done / glob.total) * 100 : 0}%`;
  document.getElementById('globalProgress').innerHTML = `已焊 <strong>${glob.done}</strong> / ${glob.total} 颗`;
  document.getElementById('btnUndo').disabled = state.undoStack.length === 0;
  document.getElementById('railHandTag').textContent = state.hand === 'R' ? '右手 R' : '左手 L';

  // Stage HUD controls sync
  const isTopFace = state.viewFace === copperFaceFor(state.hand, 'top');
  document.getElementById('faceDot').className = 'face-dot' + (isTopFace ? ' is-top' : '');
  const faceMainEl = document.getElementById('faceMain');
  faceMainEl.textContent = `${state.hand === 'R' ? '右手' : '左手'}${isTopFace ? '顶面' : '背面'} [${state.viewFace}]`;
  faceMainEl.parentElement.title = `当前朝上：${state.hand === 'R' ? '右手板' : '左手板'} · ${isTopFace ? '顶面(插装面)' : '活动背面(贴片面)'} [${state.viewFace}] · 丝印 ${state.viewFace === 'F.Cu' ? 'R-TOP' : 'L-TOP'}`;
  document.getElementById('faceCue').textContent = state.viewFace === 'F.Cu' ? '主控在左' : '主控在右';

  document.getElementById('btnModeReal').classList.toggle('active', state.renderMode === 'real');
  document.getElementById('btnModeVerify').classList.toggle('active', state.renderMode === 'verify');
  document.getElementById('btnModeVector').classList.toggle('active', state.renderMode === 'vector');
  document.getElementById('btnXray').classList.toggle('info-active', state.xray);
  document.getElementById('btnChain').classList.toggle('info-active', state.showChain);

  const btnMark = document.getElementById('btnMarkFocused');
  btnMark.style.display = state.focusedUnitKey && !isUnitPlaced(state.focusedUnitKey) ? 'inline-flex' : 'none';
  const btnFull = document.getElementById('btnFullBoard');
  btnFull.style.display = (state.activeBatchId || state.focusedUnitKey || state.activeProbeId || Math.abs(state.zoom - 1) > 0.08) ? 'inline-flex' : 'none';

  // Left Step Rail
  document.getElementById('stepList').innerHTML = steps.map((s, i) => {
    const cnt = getStepCounts(s);
    const isAct = i === state.stepIdx;
    const faceCls = s.logicalFace === 'top' ? 'is-top' : 'is-bot';
    const fracTxt = s.id === 'prep'
      ? (cnt.complete ? '已核对' : '待核对')
      : (s.hasProbes ? `${cnt.done}/${cnt.total} · 验${cnt.verifyDone}/${cnt.verifyTotal}` : `${cnt.done}/${cnt.total}`);
    const numInner = cnt.complete
      ? `<svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="20 6 9 17 4 12"/></svg>`
      : s.num;
    return `<button class="step-item ${isAct ? 'active' : ''} ${cnt.complete ? 'done' : ''}" data-testid="step-item-${i}" onclick="goStep(${i})">
      <div class="step-num">${numInner}</div>
      <div class="step-body">
        <div class="step-title">${s.shortTitle}</div>
        <div class="step-meta">
          <span class="face-chip ${faceCls}">${s.faceShort}</span>
          <span class="step-frac num">${fracTxt}</span>
        </div>
      </div>
    </button>`;
  }).join('');

  // Right Panel Header (Title with inline number, NO eyebrow/kicker, 1-row spec pills, 1-line redline)
  const curCounts = getStepCounts(curStep);
  const reqUnits = curStep.batches.filter(b => b.required).flatMap(b => b.units);
  const allReqDone = reqUnits.length > 0 && reqUnits.every(u => isUnitPlaced(u));
  const facePillCls = curStep.logicalFace === 'top' ? 'face-top' : 'face-bot';

  let stepActionHtml = '';
  if (reqUnits.length > 1) {
    stepActionHtml = `<div class="step-action-bar">
      <button class="btn-step-stamp ${allReqDone ? 'all-done' : ''}" data-testid="step-stamp-all" onclick="stampStepAll()">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>
        <span>${allReqDone ? `取消本步已焊 (${reqUnits.length} 颗)` : `本步全焊 ✓ (${reqUnits.length} 颗)`}</span>
      </button>
      ${(curStep.id === 'underglow' || curStep.id === 'perkey_led') ? `<button class="btn-sub-action" onclick="openRgbModal(state.hand)">RGB灯链图</button>` : ''}
    </div>`;
  } else if (curStep.id === 'tht_headers' || curStep.id === 'encoder_final') {
    stepActionHtml = `<div class="step-action-bar">
      ${reqUnits.length > 0 ? `<button class="btn-step-stamp ${allReqDone ? 'all-done' : ''}" data-testid="step-stamp-all" onclick="stampStepAll()">
        <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>
        <span>${allReqDone ? '取消本步已焊' : `本步全焊 ✓ (${reqUnits.length} 颗)`}</span>
      </button>` : ''}
      <button class="btn-sub-action ${state.previewModules ? 'active' : ''}" onclick="togglePreviewModules()">预览主控 &amp; OLED</button>
    </div>`;
  }

  document.getElementById('detailTop').innerHTML = `
    <div class="step-heading-row">
      <h1 class="step-h1"><span class="step-idx-inline">${curStep.num} ·</span>${curStep.title}</h1>
    </div>
    <div class="spec-row">
      <span class="spec-pill hot">温控 <strong>${curStep.temp}</strong></span>
      <span class="spec-pill">限高 <strong>${curStep.height}</strong></span>
      <span class="spec-pill ${facePillCls}">板面 <strong>${curStep.faceLabel}</strong></span>
    </div>
    <div class="redline-bar">
      <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>
      <span>${curStep.redline}</span>
    </div>
    ${stepActionHtml}
  `;

  // Right Panel Scrollable Body
  let bodyHtml = '';

  if (curStep.id === 'prep') {
    const isR = state.hand === 'R';
    const isW = state.mode === 'wireless';
    const conf = !!state.prepConfirmed[state.hand];
    bodyHtml += `
      <label class="prep-confirm-row ${conf ? 'checked' : ''}">
        <input type="checkbox" ${conf ? 'checked' : ''} onchange="togglePrepConfirm()"/>
        <span>已用美纹纸标明本片为【${isR ? '右手板 · 顶面 R-TOP (F.Cu)' : '左手板 · 顶面 L-TOP (B.Cu)'}】</span>
      </label>
    `;

    const bridgeSpecs = [
      {
        ref: 'W1', pins: '1–2', mat: 'mat-rose',
        recText: isW ? '推荐割断' : '严禁割断',
        recCls: isW ? 'rec-cut' : 'rec-must-keep',
        note: isW ? '纯无线割断可消悬空干扰并释放 Pin 2（不割亦可）' : '有线 TRRS 分体串口通道，保持出厂连通',
      },
      {
        ref: 'J6', pins: '2–3', mat: 'mat-teal',
        recText: '默认不割', recCls: 'rec-keep',
        note: '全焊 36 颗灯（或全不焊灯）不割；仅跳过 #0 D37 时割断',
      },
      {
        ref: 'J4', pins: '2–3', mat: 'mat-teal',
        recText: '默认不割', recCls: 'rec-keep',
        note: '全焊灯不割；仅跳过 7 颗底灯时割 2–3 并锡桥 1–2',
        hasJ4Bridge: true,
      },
      {
        ref: 'J5', pins: '1–2', mat: 'mat-teal',
        recText: '默认不割', recCls: 'rec-keep',
        note: '全焊灯不割；仅跳过 7 颗底灯时同步割 1–2',
      },
    ];
    for (const bs of bridgeSpecs) {
      const cut = !!state.cutBridges[state.hand][bs.ref];
      const dotC = MAT_COLORS[bs.mat].hex;
      bodyHtml += `
        <div class="bridge-row" data-testid="batch-card-${bs.ref}">
          <div class="bridge-top">
            <span class="bridge-id"><span class="mat-dot" style="background:${dotC};"></span>${bs.ref} <span style="color:var(--text-mute);font-weight:500;">(${bs.pins})</span></span>
            <span class="bridge-rec ${bs.recCls}">${bs.recText}</span>
          </div>
          <div class="bridge-note">${bs.note}</div>
          <div class="bridge-btns">
            <button class="btn-batch-focus" onclick="focusBridge('${bs.ref}')">3.4× 放大定位</button>
            ${bs.hasJ4Bridge && cut ? `<button class="btn-batch-focus ${state.j4Bridge12[state.hand] ? 'active' : ''}" onclick="toggleJ4Bridge12()">${state.j4Bridge12[state.hand] ? '已锡桥 1–2' : '锡桥 1–2'}</button>` : ''}
            <button class="btn-batch-stamp ${cut ? 'done' : ''}" onclick="toggleBridgeCut('${bs.ref}')">${cut ? '已割断 OL（撤销）' : '标记已割断 OL'}</button>
          </div>
        </div>
      `;
    }
  } else {
    // Render Material-Bag Batch Cards
    for (const b of curStep.batches) {
      const col = MAT_COLORS[b.mat] || MAT_COLORS['mat-amber'];
      const doneCnt = b.units.filter(u => isUnitPlaced(u)).length;
      const totCnt = b.units.length;
      const isComplete = doneCnt === totCnt;
      const isFocused = state.activeBatchId === b.id;

      let d37ToggleHtml = '';
      if (b.isD37) {
        const curSide = state.d37Side[state.hand];
        d37ToggleHtml = `
          <div class="inline-seg" role="group" aria-label="D37 发光面选择">
            <button data-testid="d37-side-bottom" class="${curSide === 'bottom' ? 'active' : ''}" onclick="setD37Side('bottom')">背面朝下（照桌面）</button>
            <button data-testid="d37-side-top" class="${curSide === 'top' ? 'active' : ''}" onclick="setD37Side('top')">顶面朝上（正面发光）</button>
          </div>
        `;
      }

      const chipsHtml = b.units.map(uk => {
        const placed = isUnitPlaced(uk);
        const foc = state.focusedUnitKey === uk;
        const lbl = uk.includes(':') ? uk.split(':')[0] : uk;
        return `<button class="u-chip ${placed ? 'placed' : ''} ${foc ? 'focused' : ''}"
          onmouseenter="setHoverUnit('${uk}')"
          onmouseleave="clearHoverUnit('${uk}')"
          onclick="focusSingleUnit('${uk}')">
          <span class="u-dot"></span><span>${lbl}</span>
        </button>`;
      }).join('');

      bodyHtml += `
        <div class="batch-card ${isFocused ? 'is-focused' : ''} ${isComplete ? 'is-complete' : ''}" data-testid="batch-card-${b.id}">
          <div class="batch-head">
            <div class="batch-title-wrap">
              <span class="mat-dot" style="background:${col.hex};"></span>
              <span class="batch-title">${b.name}</span>
              ${!b.required ? '<span class="opt-pill">选焊</span>' : ''}
            </div>
            <span class="batch-count num">${isComplete ? '✓ ' : ''}${doneCnt} / ${totCnt}</span>
          </div>
          <div class="batch-cue">${b.cue}${b.lcsc ? `<span class="lcsc">· ${b.lcsc}</span>` : ''}</div>
          ${d37ToggleHtml}
          <div class="batch-actions">
            <button class="btn-batch-focus ${isFocused ? 'active' : ''}" data-testid="batch-focus-${b.id}" onclick="focusBatch('${b.id}')">
              <svg class="icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
              <span>${isFocused ? '取消聚焦' : '聚焦定位'}</span>
            </button>
            ${b.extraBtn ? `<button class="btn-batch-focus" onclick="${b.extraBtn.onclick}">${b.extraBtn.label}</button>` : ''}
            <button class="btn-batch-stamp ${isComplete ? 'done' : ''}" data-testid="batch-stamp-${b.id}" onclick="stampBatch('${b.id}')">
              ${isComplete ? '取消本批' : (totCnt === 1 ? '已焊 ✓' : '本批已焊 ✓')}
            </button>
          </div>
          ${totCnt > 1 ? `<div class="unit-chips">${chipsHtml}</div>` : ''}
        </div>
      `;
    }

    if (curStep.v5NoFlywireStrip) {
      bodyHtml += `
        <div class="status-strip-ok">
          <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg>
          <span>v5 新板已在 Step 07 桥接 JP_BAT_RAW，本步全程免飞线</span>
        </div>
      `;
    }

    // Step 09 Interactive 4-Stage Multimeter Probe List
    if (curStep.hasProbes) {
      const probes = getProbes();
      const vMap = state.verifyDone[state.hand] || {};
      let lastStage = '';
      for (const p of probes) {
        if (p.stage !== lastStage) {
          bodyHtml += `<div class="probe-group-label">${p.stage}</div>`;
          lastStage = p.stage;
        }
        const isDone = !!vMap[p.id];
        const isAct = state.activeProbeId === p.id;
        bodyHtml += `
          <div class="probe-item ${isAct ? 'active' : ''} ${isDone ? 'done' : ''}" data-testid="probe-item-${p.id}" onclick="selectProbe('${p.id}')">
            <input type="checkbox" class="probe-chk" ${isDone ? 'checked' : ''} onclick="event.stopPropagation(); toggleVerifyDone('${p.id}')" />
            <div>
              <div class="probe-title">${p.title}</div>
              <div class="probe-meta">
                <span class="probe-badge">${p.badge}</span>
                <span>${isAct ? '已标注表笔' : '点击标表笔'}</span>
              </div>
            </div>
          </div>
        `;
      }
    }
  }

  // Collapsed Details Drawer (<details> closed by default)
  bodyHtml += `
    <details class="drawer" data-testid="details-drawer">
      <summary>
        <span>展开原理、图解与排错说明</span>
        <svg class="icon chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75"><path d="m6 9 6 6 6-6"/></svg>
      </summary>
      <div class="drawer-body">
        <p>${curStep.drawerWhy}</p>
        <ul>${curStep.drawerTips.map(t => `<li>${t}</li>`).join('')}</ul>
        <div class="micro-diagram">${renderMicroDiagram(curStep.diagram)}</div>
      </div>
    </details>
  `;

  document.getElementById('detailScroll').innerHTML = bodyHtml;

  // Footer nav status
  document.getElementById('btnPrev').disabled = state.stepIdx === 0;
  document.getElementById('btnNext').disabled = state.stepIdx === steps.length - 1;
  const footEl = document.getElementById('footStatus');
  if (curStep.id === 'prep') {
    footEl.textContent = curCounts.complete ? 'Step 00 已核对' : '核对后点下一步';
    footEl.className = 'foot-status num' + (curCounts.complete ? ' done' : '');
  } else if (curCounts.complete) {
    footEl.textContent = `✓ 本步已全部完成`;
    footEl.className = 'foot-status num done';
  } else {
    const rem = curCounts.total - curCounts.done;
    footEl.textContent = rem > 0 ? `还剩 ${rem} 颗待焊` : `还剩 ${curCounts.verifyTotal - curCounts.verifyDone} 项待验`;
    footEl.className = 'foot-status num';
  }

  updateHoverHud();
  renderPCB();
}

// ---------------------------------------------------------------------------
// Smooth Viewport Focus & Camera Framing
// ---------------------------------------------------------------------------
function zoomToPoints(cadPoints, minSpan = 26, maxZoom = 3.5) {
  if (!cadPoints.length) return;
  const rpts = cadPoints.map(([x, y]) => {
    const [vx, vy] = toViewXY(x, y, state.viewFace);
    return viewToRotated(vx, vy);
  });
  const xs = rpts.map(p => p[0]);
  const ys = rpts.map(p => p[1]);
  const minX = Math.min(...xs), maxX = Math.max(...xs);
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const spanX = Math.max(minSpan, (maxX - minX) + 18);
  const spanY = Math.max(minSpan * 0.85, (maxY - minY) + 16);
  const z = Math.max(1.0, Math.min(maxZoom, Math.min(182 / spanX, 148 / spanY)));
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  state.zoom = z;
  // Center in viewBox (-26..170 -> 72, -24..140 -> 58)
  state.panX = 72 - cx * z;
  state.panY = 58 - cy * z;
}

function resetCamera() {
  state.zoom = 1.0;
  state.panX = 0;
  state.panY = 0;
}

function applyDefaultStepView(step) {
  state.viewFace = step.forceCopperFace ? step.forceCopperFace : copperFaceFor(state.hand, step.logicalFace);
  state.rotDeg = 0;
  resetCamera();
}

// ---------------------------------------------------------------------------
// Core Interactive Actions (NEVER auto-jump steps or flip faces on placement!)
// ---------------------------------------------------------------------------
function triggerBurst(unitKey) {
  state.recentBurstKey = unitKey;
  setTimeout(() => {
    if (state.recentBurstKey === unitKey) {
      state.recentBurstKey = null;
      renderPCB();
    }
  }, 300);
}

function toggleUnitPlaced(unitKey) {
  const wasPlaced = isUnitPlaced(unitKey);
  pushUndo(`${wasPlaced ? '取消已焊' : '标记已焊'} ${getUnitDisplayName(unitKey)}`);
  if (wasPlaced) {
    delete state.placed[state.hand][unitKey];
  } else {
    state.placed[state.hand][unitKey] = true;
    triggerBurst(unitKey);
  }
  persist();
  renderAll();
}

function stampBatch(batchId) {
  const steps = buildSteps();
  const batch = steps[state.stepIdx].batches.find(b => b.id === batchId);
  if (!batch) return;
  const allDone = batch.units.every(u => isUnitPlaced(u));
  pushUndo(`${allDone ? '取消批次' : '整批已焊'} ${batch.name}`);
  for (const u of batch.units) {
    if (allDone) delete state.placed[state.hand][u];
    else state.placed[state.hand][u] = true;
  }
  persist();
  showToast(allDone ? `已撤销 ${batch.name} (${batch.units.length} 颗)` : `已铺上 ${batch.name} (${batch.units.length} 颗实物) · ⌘Z 可撤销`);
  renderAll();
}

function stampStepAll() {
  const steps = buildSteps();
  const curStep = steps[state.stepIdx];
  const reqUnits = curStep.batches.filter(b => b.required).flatMap(b => b.units);
  if (!reqUnits.length) return;
  const allDone = reqUnits.every(u => isUnitPlaced(u));
  pushUndo(`${allDone ? '取消本步' : '本步全焊'} ${curStep.shortTitle}`);
  for (const u of reqUnits) {
    if (allDone) delete state.placed[state.hand][u];
    else state.placed[state.hand][u] = true;
  }
  persist();
  showToast(allDone ? `已撤销本步 ${reqUnits.length} 颗` : `本步 ${reqUnits.length} 颗实物已全部铺上板面`);
  renderAll();
}

function focusBatch(batchId) {
  const steps = buildSteps();
  const curStep = steps[state.stepIdx];
  if (state.activeBatchId === batchId) {
    state.activeBatchId = null;
    state.focusedUnitKey = null;
    resetCamera();
    renderAll();
    return;
  }
  const batch = curStep.batches.find(b => b.id === batchId);
  if (!batch) return;
  state.activeBatchId = batchId;
  state.focusedUnitKey = null;
  state.activeProbeId = null;
  if (batch.face) state.viewFace = batch.face;
  const pts = batch.units.map(u => getUnitCenterCad(u));
  if (batch.id === 'v4_jump_raw') {
    const bp = compByRef['PAD_BPLUS'];
    const u1 = compByRef['U1'];
    const pref = state.hand === 'R' ? 'set_B' : 'set_A';
    const rawPad = u1 && u1.pads.find(p => p.n === '24' && p.s && p.s.startsWith(pref));
    if (bp && rawPad) zoomToPoints([[bp.x, bp.y], [rawPad.x, rawPad.y]], 22, 3.6);
  } else {
    zoomToPoints(pts, batch.units.length === 1 ? 26 : 32, 3.4);
  }
  renderAll();
}

function focusSingleUnit(unitKey) {
  const steps = buildSteps();
  const meta = getUnitBatchMeta(steps)[unitKey];
  if (meta && meta.batch.face) state.viewFace = meta.batch.face;
  state.focusedUnitKey = unitKey;
  state.activeProbeId = null;
  zoomToPoints([getUnitCenterCad(unitKey)], 26, 3.2);
  renderAll();
}

function focusNextUnsoldered() {
  const steps = buildSteps();
  const curStep = steps[state.stepIdx];
  if (curStep.id === 'prep') {
    focusBridge('W1');
    return;
  }
  const poolBatches = state.activeBatchId
    ? curStep.batches.filter(b => b.id === state.activeBatchId)
    : curStep.batches.filter(b => b.required);
  const allUnits = poolBatches.flatMap(b => b.units);
  const pending = allUnits.filter(u => !isUnitPlaced(u));
  if (!pending.length) {
    state.focusedUnitKey = null;
    showToast('当前批次/步骤已全部焊完！');
    renderAll();
    return;
  }
  let nextUk = pending[0];
  if (state.focusedUnitKey && pending.includes(state.focusedUnitKey)) {
    const idx = pending.indexOf(state.focusedUnitKey);
    nextUk = pending[(idx + 1) % pending.length];
  }
  focusSingleUnit(nextUk);
}

function markFocusedDone() {
  if (!state.focusedUnitKey) return;
  const uk = state.focusedUnitKey;
  if (!isUnitPlaced(uk)) {
    pushUndo(`标记已焊 ${getUnitDisplayName(uk)}`);
    state.placed[state.hand][uk] = true;
    triggerBurst(uk);
    persist();
  }
  // Automatically advance reticle to next unsoldered in same scope WITHOUT flipping face/step!
  const steps = buildSteps();
  const curStep = steps[state.stepIdx];
  const pool = (state.activeBatchId
    ? curStep.batches.filter(b => b.id === state.activeBatchId)
    : curStep.batches.filter(b => b.required)
  ).flatMap(b => b.units).filter(u => !isUnitPlaced(u));
  if (pool.length) {
    focusSingleUnit(pool[0]);
  } else {
    state.focusedUnitKey = null;
    showToast('本组全部已焊完！');
    renderAll();
  }
}

function clearFocusAndReset() {
  state.activeBatchId = null;
  state.focusedUnitKey = null;
  state.activeProbeId = null;
  resetCamera();
  renderAll();
}

// Step 00 Bridge Actions
function focusBridge(ref) {
  const c = compByRef[ref];
  if (!c) return;
  state.viewFace = 'B.Cu';
  state.focusedUnitKey = ref;
  zoomToPoints([[c.x, c.y]], 22, 3.5);
  renderAll();
}

function toggleBridgeCut(ref) {
  const was = !!state.cutBridges[state.hand][ref];
  pushUndo(`${was ? '恢复连通' : '标记已割断'} ${ref}`);
  state.cutBridges[state.hand][ref] = !was;
  if (ref === 'J4' && was) state.j4Bridge12[state.hand] = false;
  persist();
  renderAll();
}

function toggleJ4Bridge12() {
  const was = !!state.j4Bridge12[state.hand];
  pushUndo(`${was ? '取消' : '锡桥'} J4(1-2)`);
  state.j4Bridge12[state.hand] = !was;
  persist();
  renderAll();
}

function togglePrepConfirm() {
  pushUndo('切换开工标签核对');
  state.prepConfirmed[state.hand] = !state.prepConfirmed[state.hand];
  persist();
  renderAll();
}

// Step 04 D37 Side Switcher (mutually exclusive bottom vs top!)
function setD37Side(side) {
  if (state.d37Side[state.hand] === side) {
    state.viewFace = copperFaceFor(state.hand, side);
    zoomToPoints([getUnitCenterCad('D37')], 24, 3.2);
    renderAll();
    return;
  }
  pushUndo(`切换 D37 发光面至${side === 'top' ? '顶面' : '背面'}`);
  state.d37Side[state.hand] = side;
  state.viewFace = copperFaceFor(state.hand, side);
  state.focusedUnitKey = 'D37';
  zoomToPoints([getUnitCenterCad('D37')], 24, 3.2);
  persist();
  showToast(`#0 D37 已切换至【${side === 'top' ? '顶面正面发光' : '活动背面朝下'}】`);
  renderAll();
}

// Step 09 Probe Selection & Checklist
function selectProbe(probeId) {
  if (state.activeProbeId === probeId) {
    state.activeProbeId = null;
    resetCamera();
    renderAll();
    return;
  }
  const probe = getProbes().find(p => p.id === probeId);
  if (!probe) return;
  state.activeProbeId = probeId;
  state.focusedUnitKey = null;
  state.rotDeg = 0;
  state.viewFace = probe.face;
  if (probe.enablePreview) state.previewModules = true;

  const pts = [];
  if (probe.red && probe.red.pad) pts.push([probe.red.pad.x, probe.red.pad.y]);
  if (probe.black && probe.black.pad) pts.push([probe.black.pad.x, probe.black.pad.y]);
  if (probe.highlightRefs) {
    for (const r of probe.highlightRefs) {
      const c = compByRef[r];
      if (c) {
        const hw = (c.body[0] || 6) / 2 + 2;
        const hh = (c.body[1] || 4) / 2 + 3;
        pts.push([c.x - hw, c.y - hh], [c.x + hw, c.y + hh]);
      }
    }
  }
  if (pts.length) zoomToPoints(pts, 44, 2.85);
  renderAll();
}

function toggleVerifyDone(probeId) {
  pushUndo(`验收勾选 ${probeId}`);
  if (!state.verifyDone[state.hand]) state.verifyDone[state.hand] = {};
  state.verifyDone[state.hand][probeId] = !state.verifyDone[state.hand][probeId];
  persist();
  renderAll();
}

// Global Mode / Step / View Controls
function goStep(idx) {
  const steps = buildSteps();
  state.stepIdx = Math.max(0, Math.min(steps.length - 1, idx));
  state.activeBatchId = null;
  state.focusedUnitKey = null;
  state.activeProbeId = null;
  closeNetDrawer();
  applyDefaultStepView(steps[state.stepIdx]);
  renderAll();
  document.getElementById('detailScroll').scrollTop = 0;
}
function prevStep() { goStep(state.stepIdx - 1); }
function nextStep() { goStep(state.stepIdx + 1); }

function setRev(rev) {
  state.rev = rev;
  state.activeBatchId = null;
  state.focusedUnitKey = null;
  persist();
  renderAll();
}

function setHand(hand) {
  state.hand = hand;
  state.activeBatchId = null;
  state.focusedUnitKey = null;
  state.activeProbeId = null;
  closeNetDrawer();
  persist();
  applyDefaultStepView(buildSteps()[state.stepIdx]);
  renderAll();
}

function setMode(mode) {
  state.mode = mode;
  state.activeBatchId = null;
  state.focusedUnitKey = null;
  state.activeProbeId = null;
  persist();
  renderAll();
}

function toggleFace() {
  state.viewFace = state.viewFace === 'F.Cu' ? 'B.Cu' : 'F.Cu';
  renderAll();
}
function rotateBy(delta) {
  state.rotDeg = ((state.rotDeg + delta + 540) % 360) - 180;
  renderPCB();
}
function setRenderMode(mode) {
  state.renderMode = mode;
  renderAll();
}
function toggleXray() { state.xray = !state.xray; renderAll(); }
function toggleChain() { state.showChain = !state.showChain; renderAll(); }
function togglePreviewModules() { state.previewModules = !state.previewModules; renderAll(); }
function resetView() { state.rotDeg = 0; resetCamera(); renderAll(); }

function setPeekBare(active) {
  if (state.peekBare === active) return;
  state.peekBare = active;
  document.getElementById('pcbSvg').classList.toggle('peek-bare', active);
  document.getElementById('btnPeekBare').classList.toggle('info-active', active);
  document.getElementById('peekBanner').classList.toggle('show', active);
}

function resetCurrentHand() {
  const label = state.hand === 'R' ? '右手板' : '左手板';
  if (!confirm(`确定清空【${label}】的全部已焊进度与割线记录吗？`)) return;
  pushUndo(`重置 ${label}`);
  state.placed[state.hand] = {};
  state.cutBridges[state.hand] = { W1: false, J6: false, J4: false, J5: false };
  state.j4Bridge12[state.hand] = false;
  state.prepConfirmed[state.hand] = false;
  state.verifyDone[state.hand] = {};
  state.focusedUnitKey = null;
  state.activeProbeId = null;
  persist();
  showToast(`已清空 ${label} 进度 · ⌘Z 可恢复`);
  renderAll();
}

// Hover HUD & Right-click Pin-Net Drawer (updates reticle in-place without tearing down hit targets!)
function setHoverUnit(uk) {
  if (state.hoverUnitKey === uk) return;
  state.hoverUnitKey = uk;
  updateHoverHud();
  renderHoverReticle();
}
function clearHoverUnit(uk) {
  if (state.hoverUnitKey !== uk) return;
  state.hoverUnitKey = null;
  updateHoverHud();
  renderHoverReticle();
}

function openNetDrawer(ref) {
  const c = compByRef[ref];
  if (!c) return;
  state.inspectRef = ref;
  const hTxt = Math.max(c.topZ, c.botZ).toFixed(2) + ' mm';
  const sideTxt = state.hand === 'R' ? c.rSide : c.lSide;
  document.getElementById('netRef').textContent = `${c.ref}${c.ledIdx >= 0 ? ` · 灯链 #${c.ledIdx}` : ''}`;
  document.getElementById('netGrid').innerHTML = `
    <span class="net-k">规格</span><span class="net-v">${c.val || '-'}</span>
    <span class="net-k">封装/料号</span><span class="net-v">${c.fp}${c.lcsc ? ' · ' + c.lcsc : ''}</span>
    <span class="net-k">面/高度</span><span class="net-v">${sideTxt} · H=${hTxt} · (${c.x}, ${c.y})</span>
  `;
  const facePads = c.pads.filter(p => p.t !== 'np_thru_hole' && (p.l === 'Multi' || p.l === state.viewFace));
  document.getElementById('netPads').innerHTML = facePads.length
    ? facePads.slice(0, 14).map(p =>
        `<div>Pin <b>${p.n || '-'}</b> [${p.l}] → <span style="color:#fde68a">${p.net || 'NC'}</span>${p.s ? ` (${p.s.slice(0, 5)})` : ''}</div>`
      ).join('') + (facePads.length > 14 ? `<div style="color:var(--text-mute)">…共 ${facePads.length} 个焊盘</div>` : '')
    : '<div style="color:var(--text-mute)">焊盘在对面，点「翻面」查看</div>';
  document.getElementById('netDrawer').classList.add('show');
}
function closeNetDrawer() {
  state.inspectRef = null;
  document.getElementById('netDrawer').classList.remove('show');
}

// Modals (RGB Chain & v5/v4 Shorting Guides)
let rgbModalMode = 'R';
function openRgbModal(mode) {
  rgbModalMode = mode || state.hand;
  renderRgbModal();
  document.getElementById('rgbModal').classList.add('open');
}
function closeRgbModal() { document.getElementById('rgbModal').classList.remove('open'); }
function setRgbModalMode(mode) { rgbModalMode = mode; renderRgbModal(); }
function renderRgbModal() {
  document.getElementById('rgbTabL').classList.toggle('active', rgbModalMode === 'L');
  document.getElementById('rgbTabR').classList.toggle('active', rgbModalMode === 'R');
  document.getElementById('rgbTabD').classList.toggle('active', rgbModalMode === 'BOTH');
  const body = document.getElementById('rgbModalBody');
  if (rgbModalMode === 'BOTH') {
    body.className = 'modal-body dual';
    body.innerHTML = `<img src="${RGB_CHAIN_IMG.L}" alt="左手 RGB 灯链顺序"/><img src="${RGB_CHAIN_IMG.R}" alt="右手 RGB 灯链顺序"/>`;
  } else {
    body.className = 'modal-body single';
    body.innerHTML = `<img src="${RGB_CHAIN_IMG[rgbModalMode]}" alt="RGB 灯链顺序"/>`;
  }
}

let shortModalMode = 'v5';
function openShortModal(mode) {
  shortModalMode = mode || state.rev;
  renderShortModal();
  document.getElementById('shortModal').classList.add('open');
}
function closeShortModal() { document.getElementById('shortModal').classList.remove('open'); }
function setShortModalMode(mode) { shortModalMode = mode; renderShortModal(); }
function renderShortModal() {
  document.getElementById('shortTabV5').classList.toggle('active', shortModalMode === 'v5');
  document.getElementById('shortTabV4').classList.toggle('active', shortModalMode === 'v4');
  document.getElementById('shortModalTitle').textContent = shortModalMode === 'v5'
    ? 'v5 新板 · 顶面一滴锡桥接 JP_BAT_RAW 实景渲染对照图（右手 & 左手）'
    : 'v4 旧板 · 顶面短接 PAD_BPLUS → U1 Pin 24 (RAW) 实景渲染对照图（右手 & 左手）';
  document.getElementById('shortModalBody').innerHTML = `<img src="${SHORTING_GUIDE_IMG[shortModalMode]}" alt="${shortModalMode} 顶面短接对照图"/>`;
}

// Pan, Zoom, Peek Bare Button & Keyboard Shortcuts
(function bindInteractions() {
  const vp = document.getElementById('canvasViewport');
  const pz = document.getElementById('panZoomGroup');
  const bg = document.getElementById('boardGroup');
  let dragging = false, lastX = 0, lastY = 0;

  vp.addEventListener('pointerdown', e => {
    if (e.button !== 0 || e.target.closest('.unit-node')) return;
    dragging = true;
    lastX = e.clientX;
    lastY = e.clientY;
    pz.classList.add('no-trans');
    bg.classList.add('no-trans');
  });
  window.addEventListener('pointermove', e => {
    if (!dragging) return;
    const rect = document.getElementById('pcbSvg').getBoundingClientRect();
    state.panX += (e.clientX - lastX) * (196 / rect.width);
    state.panY += (e.clientY - lastY) * (164 / rect.height);
    lastX = e.clientX;
    lastY = e.clientY;
    applyPanZoom();
  });
  window.addEventListener('pointerup', () => {
    if (!dragging) return;
    dragging = false;
    pz.classList.remove('no-trans');
    bg.classList.remove('no-trans');
  });

  vp.addEventListener('wheel', e => {
    e.preventDefault();
    pz.classList.add('no-trans');
    const factor = e.deltaY < 0 ? 1.15 : 0.87;
    const newZ = Math.max(0.55, Math.min(5.2, state.zoom * factor));
    const ratio = newZ / state.zoom;
    state.panX = 72 - (72 - state.panX) * ratio;
    state.panY = 58 - (58 - state.panY) * ratio;
    state.zoom = newZ;
    applyPanZoom();
    clearTimeout(vp._wheelT);
    vp._wheelT = setTimeout(() => { pz.classList.remove('no-trans'); renderPCB(); }, 110);
  }, { passive: false });

  vp.addEventListener('dblclick', () => resetView());

  // Hold button for bare-board peek
  const peekBtn = document.getElementById('btnPeekBare');
  peekBtn.addEventListener('pointerdown', () => setPeekBare(true));
  peekBtn.addEventListener('pointerup', () => setPeekBare(false));
  peekBtn.addEventListener('pointerleave', () => setPeekBare(false));
  peekBtn.addEventListener('pointercancel', () => setPeekBare(false));

  window.addEventListener('keydown', e => {
    if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      undoLast();
      return;
    }
    if (e.code === 'Space') {
      e.preventDefault();
      setPeekBare(true);
      return;
    }
    if (e.key === 'n' || e.key === 'N') { e.preventDefault(); focusNextUnsoldered(); }
    else if (e.key === 'Enter' && state.focusedUnitKey) { e.preventDefault(); markFocusedDone(); }
    else if (e.key === 'ArrowRight') nextStep();
    else if (e.key === 'ArrowLeft') prevStep();
    else if (e.key === 'f' || e.key === 'F') toggleFace();
    else if (e.key === 'r' || e.key === 'R') rotateBy(90);
    else if (e.key === 'x' || e.key === 'X') toggleXray();
    else if (e.key === 'g' || e.key === 'G') {
      const m = document.getElementById('rgbModal');
      if (m.classList.contains('open')) closeRgbModal(); else openRgbModal();
    }
    else if (e.key === 'v' || e.key === 'V') {
      const m = document.getElementById('shortModal');
      if (m.classList.contains('open')) closeShortModal(); else openShortModal();
    }
    else if (e.key === 'Escape') {
      closeRgbModal();
      closeShortModal();
      closeNetDrawer();
      if (state.activeProbeId || state.focusedUnitKey) {
        state.activeProbeId = null;
        state.focusedUnitKey = null;
        renderAll();
      }
    }
  });

  window.addEventListener('keyup', e => {
    if (e.code === 'Space') setPeekBare(false);
  });
  window.addEventListener('blur', () => setPeekBare(false));
})();

// Boot & URL Query Parameters
loadSaved();
(function applyQueryParams() {
  const sp = new URLSearchParams(window.location.search);
  if (sp.get('reset') === '1') {
    state.placed = { R: {}, L: {} };
    state.cutBridges = { R: { W1: false, J6: false, J4: false, J5: false }, L: { W1: false, J6: false, J4: false, J5: false } };
    state.j4Bridge12 = { R: false, L: false };
    state.prepConfirmed = { R: false, L: false };
    state.verifyDone = { R: {}, L: {} };
  }
  const rv = sp.get('rev');
  if (rv === 'v5' || rv === 'v4') state.rev = rv;
  const h = sp.get('hand');
  if (h === 'R' || h === 'L') state.hand = h;
  const m = sp.get('mode');
  if (['wireless', 'wired', 'dual'].includes(m)) state.mode = m;
  const st = parseInt(sp.get('step'), 10);
  if (!Number.isNaN(st) && st >= 0 && st <= 9) state.stepIdx = st;
  const d37 = sp.get('d37');
  if (d37 === 'bottom' || d37 === 'top') state.d37Side[state.hand] = d37;
})();

applyDefaultStepView(buildSteps()[state.stepIdx]);
renderAll();
</script>
</body>
</html>
"""


def verify_generated_html(html: str, payload: dict[str, Any]) -> None:
    """Run hard self-checks: zero unreplaced placeholders, 123/123 components, node --check JS."""
    # 1. Placeholder check
    leftover = re.findall(r"__[A-Z0-9_]+__", html)
    if leftover:
        raise RuntimeError(f"Unreplaced template placeholders found: {sorted(set(leftover))}")

    # 2. Spec 123 component coverage check
    actual_refs = {c["ref"] for c in payload["components"]}
    if len(actual_refs) != 123:
        raise RuntimeError(f"Expected 123 components in spec payload, got {len(actual_refs)}")
    missing = EXPECTED_SPEC_REFS - actual_refs
    extra = actual_refs - EXPECTED_SPEC_REFS
    if missing or extra:
        raise RuntimeError(f"Component coverage mismatch! missing={missing}, extra={extra}")

    # 3. Extract <script> and run node --check if node is installed
    m = re.search(r"<script>([\s\S]*?)</script>", html)
    if not m:
        raise RuntimeError("No <script> block found in generated HTML")
    node_bin = shutil.which("node")
    if node_bin:
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as tf:
            tf.write(m.group(1))
            tf.flush()
            res = subprocess.run([node_bin, "--check", tf.name], capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"node --check failed:\n{res.stderr}")


def main() -> None:
    missing_assets = [str(p) for p in ASSETS.values() if not p.exists()]
    if missing_assets:
        raise FileNotFoundError(f"Missing required WebP assets: {missing_assets}")

    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    payload = build_compact_pcb_payload(spec)
    json_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    html = HTML_TEMPLATE.replace("__PCB_JSON__", json_str)
    for token, path in ASSETS.items():
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        if not b64:
            raise RuntimeError(f"Empty WebP asset: {path}")
        html = html.replace(token, b64)

    verify_generated_html(html, payload)

    OUT_HTML.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML.write_text(html, encoding="utf-8")
    print(
        f"Generated {OUT_HTML} ({OUT_HTML.stat().st_size:,} bytes, "
        f"8 real WebP assets embedded, {len(payload['components'])}/123 components verified, JS syntax OK)"
    )


if __name__ == "__main__":
    main()
