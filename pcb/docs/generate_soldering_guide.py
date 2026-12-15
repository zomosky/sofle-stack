#!/usr/bin/env python3
"""Generate standalone interactive soldering-order workbench HTML from v4 PCB spec & real Gerbers.

- Embeds 1:1 millimeter-registered photorealistic matte-black + HASL silver + white silkscreen
  renders generated directly from `pcb/manufacture/Sofle-RGB-v2.1-Improved_Gerber.zip`.
- Focuses cleanly on soldering order (low-to-high, blocking avoidance), cuttable copper
  micro-bridges (W1/J6/J4/J5), single-sided OLED jumpers (JP1-4 / JP5-8), polarity, staggered U1
  socket rows, and power-on multimeter checks — without soldering-iron angle clutter.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "pcb" / "spec" / "improved_sofle_v21_spec.json"
OUT_HTML = ROOT / "pcb" / "docs" / "soldering_guide.html"
TOP_WEBP = ROOT / "pcb" / "docs" / "pcb_v4_top_FCu.webp"
BOT_WEBP = ROOT / "pcb" / "docs" / "pcb_v4_bot_BCu.webp"
RGB_LEFT_WEBP = ROOT / "pcb" / "docs" / "rgb_chain_left.webp"
RGB_RIGHT_WEBP = ROOT / "pcb" / "docs" / "rgb_chain_right.webp"


def build_compact_pcb_payload(spec: dict[str, Any]) -> dict[str, Any]:
    """Extract exact geometric & electrical data needed by the interactive viewer."""
    bo = spec["board_outline"]
    outline_pts = [[round(s["start_cad_mm"][0], 3), round(s["start_cad_mm"][1], 3)] for s in bo["outer_loop_cad"]]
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
        notes = c.get("populate_mode_notes") or ""
        lcsc = c.get("lcsc_part") or ""
        mpn = c.get("mpn") or ""
        if ref == "PAD_BPLUS":
            desc = "经电源开关切换后的锂电池正极焊盘 (Φ1.0mm PTH)。无线方案在 Step 08 背面短连至 U1 Pin 24 (RAW)，主控零焊线自由插拔。"
            notes = "右手距 U1 Pin 24 (RAW) 仅 3.1mm，左手约 12mm；全在背面完成短连，无需穿孔绕到正面。"
        elif ref == "PAD_BMINUS":
            desc = "锂电池负极焊盘 (Φ1.0mm PTH，已在 PCB 内部直连主控 GND)。采用背面 PAD_B+→RAW 方案时留空无需接线。"
            notes = "仅在冷门主控实测 RAW 与 B+ 不通、退回传统焊线方案时才需使用。"
        elif ref in ("SW_PWR_R", "SW_PWR_L"):
            lcsc = "C109335"
            mpn = "ALPS SSSS811101 (300mA, 兼容 MSK12C02-HB)"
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
                "notes": notes,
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
<title>Sofle RGB v2.1+ (v4) · 交互式焊接顺序与割线指南</title>
<style>
  :root {
    --bg-desk: #111317;
    --bg-panel: #171a20;
    --bg-card: #1e222a;
    --bg-hover: #252a34;
    --border: #2c323e;
    --border-strong: #3c4454;
    --text-main: #ede9e0;
    --text-sub: #a3aab8;
    --text-mute: #6d7585;
    --gold: #d4a84f;
    --gold-bright: #f0c975;
    --amber: #f59e0b;
    --amber-soft: rgba(245, 158, 11, 0.16);
    --emerald: #22c55e;
    --crimson: #ef4444;
    --crimson-soft: rgba(239, 68, 68, 0.14);
    --cyan: #38bdf8;
    --pcb-matte: #1b1f25;
    --font-sans: "SF Pro Display", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", -apple-system, sans-serif;
    --font-mono: "SF Mono", "JetBrains Mono", "Menlo", "Consolas", monospace;
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    height: 100%;
    overflow: hidden;
    background: var(--bg-desk);
    color: var(--text-main);
    font-family: var(--font-sans);
    font-size: 13px;
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }

  .app {
    display: grid;
    grid-template-rows: 54px minmax(0, 1fr);
    height: 100vh;
    width: 100vw;
    overflow: hidden;
  }

  /* Top Toolbar */
  .topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 0 16px;
    background: var(--bg-panel);
    border-bottom: 1px solid var(--border);
    z-index: 20;
  }
  .brand { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .brand-mark {
    width: 28px; height: 28px; border-radius: 6px;
    background: linear-gradient(145deg, #2b2517, #1a1711);
    border: 1px solid var(--gold);
    display: grid; place-items: center;
    font-family: var(--font-mono); font-weight: 700; font-size: 11px;
    color: var(--gold-bright); flex-shrink: 0;
  }
  .brand-title { font-size: 14px; font-weight: 600; white-space: nowrap; }
  .brand-sub { font-size: 11px; color: var(--text-mute); font-family: var(--font-mono); white-space: nowrap; }

  .controls-group { display: flex; align-items: center; gap: 10px; flex-wrap: nowrap; }
  .seg {
    display: inline-flex;
    background: #12151a;
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 2px;
    gap: 2px;
  }
  .seg button {
    background: transparent; border: none; color: var(--text-sub);
    padding: 4px 11px; border-radius: 5px; font-size: 12px;
    font-family: var(--font-sans); cursor: pointer; white-space: nowrap;
    transition: all 0.14s ease;
  }
  .seg button:hover { color: var(--text-main); background: rgba(255,255,255,0.04); }
  .seg button.active {
    background: var(--bg-card); color: var(--gold-bright);
    box-shadow: inset 0 0 0 1px rgba(212, 168, 79, 0.45);
    font-weight: 600;
  }

  .progress-wrap { display: flex; align-items: center; gap: 10px; flex-shrink: 0; }
  .prog-bar-outer {
    width: 108px; height: 7px; background: #101317;
    border: 1px solid var(--border); border-radius: 99px; overflow: hidden;
  }
  .prog-bar-inner {
    height: 100%; width: 0%;
    background: linear-gradient(90deg, var(--gold), var(--emerald));
    transition: width 0.25s ease;
  }
  .prog-text { font-family: var(--font-mono); font-size: 11px; color: var(--text-sub); font-variant-numeric: tabular-nums; white-space: nowrap; }
  .btn-ghost {
    background: transparent; border: 1px solid var(--border); color: var(--text-sub);
    padding: 4px 9px; border-radius: 6px; font-size: 11px; cursor: pointer;
  }
  .btn-ghost:hover { border-color: var(--border-strong); color: var(--text-main); background: var(--bg-card); }

  /* 3-Column Layout */
  .main {
    display: grid;
    grid-template-columns: 266px minmax(0, 1fr) 392px;
    min-height: 0;
    overflow: hidden;
  }

  /* Left Step Rail */
  .rail {
    background: var(--bg-panel);
    border-right: 1px solid var(--border);
    display: flex; flex-direction: column;
    min-height: 0; overflow: hidden;
  }
  .rail-head {
    padding: 11px 14px 9px;
    border-bottom: 1px solid var(--border);
    display: flex; justify-content: space-between; align-items: baseline;
  }
  .rail-head h2 { font-size: 12px; font-weight: 600; color: var(--text-sub); letter-spacing: 0.4px; }
  .rail-head span { font-size: 11px; color: var(--text-mute); font-family: var(--font-mono); }
  .step-list { overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 4px; }
  .step-item {
    display: grid; grid-template-columns: 22px 1fr; gap: 8px; align-items: start;
    padding: 9px 10px; border-radius: 8px; border: 1px solid transparent;
    cursor: pointer; background: transparent; text-align: left; color: var(--text-main); width: 100%;
    transition: all 0.14s ease;
  }
  .step-item:hover { background: var(--bg-card); border-color: var(--border); }
  .step-item.active {
    background: #21252e; border-color: rgba(245, 158, 11, 0.55);
    box-shadow: 0 0 0 1px rgba(245, 158, 11, 0.16);
  }
  .step-item.done .step-title { color: var(--text-sub); }
  .step-check {
    width: 20px; height: 20px; border-radius: 5px;
    border: 1px solid var(--border-strong); background: #12151a;
    display: grid; place-items: center;
    font-family: var(--font-mono); font-size: 11px; font-weight: 600; color: var(--text-sub);
    margin-top: 1px; flex-shrink: 0;
  }
  .step-item.active .step-check { border-color: var(--amber); color: var(--amber); background: var(--amber-soft); }
  .step-item.done .step-check { border-color: var(--emerald); background: var(--emerald); color: #09130c; }
  .step-title { font-size: 12.5px; font-weight: 600; line-height: 1.35; margin-bottom: 3px; }
  .step-meta { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; font-size: 10.5px; font-family: var(--font-mono); color: var(--text-mute); }
  .tag {
    padding: 1px 5px; border-radius: 4px; font-size: 10px; font-family: var(--font-mono);
    border: 1px solid var(--border); background: #12151a; color: var(--text-sub);
  }
  .tag-bot { color: #fbbf24; border-color: rgba(251, 191, 36, 0.35); background: rgba(251, 191, 36, 0.08); }
  .tag-top { color: #38bdf8; border-color: rgba(56, 189, 248, 0.35); background: rgba(56, 189, 248, 0.08); }

  /* Center Real-PCB Stage */
  .stage-wrap {
    position: relative;
    display: flex; flex-direction: column;
    min-width: 0; min-height: 0; overflow: hidden;
    background-color: var(--bg-desk);
    background-image: radial-gradient(circle at 1px 1px, rgba(255,255,255,0.05) 1px, transparent 0);
    background-size: 24px 24px;
  }
  .stage-hud-top {
    position: absolute; top: 12px; left: 14px; right: 14px;
    display: flex; justify-content: space-between; align-items: flex-start; gap: 10px;
    pointer-events: none; z-index: 10;
  }
  .face-banner {
    pointer-events: auto;
    background: rgba(21, 24, 30, 0.96);
    border: 1px solid var(--border-strong);
    border-radius: 9px; padding: 7px 12px;
    display: flex; flex-direction: column; gap: 2px;
  }
  .face-banner-row { display: flex; align-items: center; gap: 8px; }
  .face-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--amber); box-shadow: 0 0 8px var(--amber); }
  .face-dot.top-face { background: var(--cyan); box-shadow: 0 0 8px var(--cyan); }
  .face-label { font-size: 12.5px; font-weight: 600; }
  .face-cue { font-size: 11px; color: var(--text-sub); font-family: var(--font-mono); }

  .stage-tools { pointer-events: auto; display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px; }
  .tool-btn {
    background: rgba(21, 24, 30, 0.96);
    border: 1px solid var(--border-strong); color: var(--text-main);
    padding: 5px 10px; border-radius: 7px; font-size: 11.5px;
    font-family: var(--font-sans); cursor: pointer;
    display: inline-flex; align-items: center; gap: 5px; white-space: nowrap;
    transition: all 0.14s ease;
  }
  .tool-btn:hover { background: var(--bg-hover); border-color: var(--gold); }
  .tool-btn.active { background: rgba(212, 168, 79, 0.18); border-color: var(--gold); color: var(--gold-bright); }

  .canvas-viewport { flex: 1; position: relative; overflow: hidden; cursor: grab; user-select: none; }
  .canvas-viewport:active { cursor: grabbing; }
  #pcbSvg { width: 100%; height: 100%; display: block; }
  #boardGroup { transition: transform 0.3s cubic-bezier(0.22, 1, 0.36, 1); }
  .no-trans { transition: none !important; }

  .stage-hud-bottom {
    position: absolute; bottom: 12px; left: 14px; right: 14px;
    display: flex; justify-content: space-between; align-items: flex-end; gap: 10px;
    pointer-events: none; z-index: 10;
  }
  .batch-pills {
    pointer-events: auto;
    display: inline-flex; flex-wrap: wrap; gap: 4px;
    background: rgba(21, 24, 30, 0.96);
    border: 1px solid var(--border-strong);
    border-radius: 8px; padding: 4px;
  }
  .batch-pills:empty { display: none; }
  .batch-btn {
    background: transparent; border: 1px solid transparent; color: var(--text-sub);
    padding: 4px 9px; border-radius: 5px; font-size: 11.5px; cursor: pointer; white-space: nowrap;
    transition: all 0.14s ease;
  }
  .batch-btn:hover { color: var(--text-main); background: rgba(255,255,255,0.05); }
  .batch-btn.active { background: var(--amber-soft); border-color: rgba(245, 158, 11, 0.55); color: #fcd34d; font-weight: 600; }

  .legend-box {
    pointer-events: auto;
    background: rgba(21, 24, 30, 0.96);
    border: 1px solid var(--border);
    border-radius: 8px; padding: 6px 10px;
    display: flex; gap: 10px; font-size: 11px; color: var(--text-sub); white-space: nowrap;
    margin-left: auto;
  }
  .leg-item { display: inline-flex; align-items: center; gap: 5px; }
  .leg-sw { width: 9px; height: 9px; border-radius: 2px; }

  /* Floating Component Inspector */
  .inspector {
    position: absolute; top: 76px; left: 14px; width: 282px;
    background: rgba(20, 23, 29, 0.97);
    border: 1px solid var(--gold); border-radius: 10px;
    padding: 11px 12px; z-index: 15;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
    display: none;
  }
  .inspector.show { display: block; }
  .insp-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
  .insp-ref { font-family: var(--font-mono); font-size: 14px; font-weight: 700; color: var(--gold-bright); }
  .insp-close { background: none; border: none; color: var(--text-mute); cursor: pointer; font-size: 14px; padding: 2px 5px; }
  .insp-close:hover { color: var(--text-main); }
  .insp-grid { display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; font-size: 11px; margin-bottom: 8px; }
  .insp-k { color: var(--text-mute); }
  .insp-v { color: var(--text-main); font-family: var(--font-mono); word-break: break-all; }
  .insp-pads {
    border-top: 1px solid var(--border); padding-top: 6px;
    max-height: 120px; overflow-y: auto;
    font-family: var(--font-mono); font-size: 10.5px; color: var(--text-sub);
    display: flex; flex-direction: column; gap: 2px;
  }

  /* Right Detail Panel */
  .detail {
    background: var(--bg-panel);
    border-left: 1px solid var(--border);
    display: flex; flex-direction: column;
    min-height: 0; overflow: hidden;
  }
  .detail-scroll { flex: 1; overflow-y: auto; padding: 14px 16px 18px; display: flex; flex-direction: column; gap: 12px; }
  .step-header-block { display: flex; flex-direction: column; gap: 5px; }
  .step-kicker { display: flex; justify-content: space-between; align-items: center; font-family: var(--font-mono); font-size: 11px; color: var(--amber); }
  .step-h1 { font-size: 15.5px; font-weight: 700; line-height: 1.3; }

  .spec-strip { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
  .spec-box { background: var(--bg-card); border: 1px solid var(--border); border-radius: 7px; padding: 6px 8px; }
  .spec-box .sk { font-size: 10px; color: var(--text-mute); margin-bottom: 2px; }
  .spec-box .sv { font-size: 12px; font-weight: 600; font-family: var(--font-mono); color: var(--text-main); }
  .spec-box .sv.hot { color: #fb923c; }

  .card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
  .card-title {
    font-size: 11px; font-weight: 700; color: var(--gold-bright); letter-spacing: 0.3px;
    margin-bottom: 6px; display: flex; justify-content: space-between; align-items: center;
  }
  .card p, .card li { font-size: 12px; color: #d6dbe5; line-height: 1.56; }
  .card ul { padding-left: 16px; display: flex; flex-direction: column; gap: 5px; }
  .card code {
    font-family: var(--font-mono); font-size: 11px;
    background: #12151a; padding: 1px 4px; border-radius: 4px; color: #fcd34d;
  }

  .card-danger { background: var(--crimson-soft); border: 1px solid rgba(239, 68, 68, 0.45); }
  .card-danger .card-title { color: #fca5a5; }
  .card-danger p, .card-danger li { color: #fee2e2; }

  /* Bridge Detail Table inside Step 0 */
  .bridge-table {
    width: 100%; border-collapse: collapse; margin-top: 6px; font-size: 11px;
  }
  .bridge-table th, .bridge-table td {
    border: 1px solid var(--border); padding: 5px 6px; text-align: left; vertical-align: top;
  }
  .bridge-table th { background: #14171d; color: var(--gold-bright); font-weight: 600; }
  .bridge-table td { color: #d6dbe5; line-height: 1.45; }
  .bridge-table tr { cursor: pointer; }
  .bridge-table tbody tr:hover { background: rgba(245, 158, 11, 0.08); }

  /* RGB 3D Chain Render Lightbox Modal + Inline Preview Card */
  .rgb-preview-card {
    margin-top: 8px; border-radius: 8px; overflow: hidden; cursor: pointer;
    border: 1px solid rgba(56, 189, 248, 0.35); background: #0c1017;
    transition: border-color .15s, transform .15s;
  }
  .rgb-preview-card:hover { border-color: rgba(251, 191, 36, 0.75); transform: translateY(-1px); }
  .rgb-preview-card img { display: block; width: 100%; height: auto; }
  .rgb-preview-cap {
    display: flex; align-items: center; justify-content: space-between;
    padding: 6px 10px; font-size: 11px; color: #cbd5e1;
    background: rgba(15, 20, 29, 0.92); border-top: 1px solid rgba(255,255,255,0.06);
  }
  .rgb-preview-cap strong { color: #38bdf8; }
  .rgb-modal {
    position: fixed; inset: 0; z-index: 9999; display: none;
    align-items: center; justify-content: center; flex-direction: column;
    background: rgba(5, 8, 14, 0.90); backdrop-filter: blur(8px); padding: 18px;
  }
  .rgb-modal.open { display: flex; }
  .rgb-modal-bar {
    width: min(1480px, 96vw); display: flex; align-items: center; justify-content: space-between;
    gap: 12px; margin-bottom: 10px; padding: 8px 14px; border-radius: 10px;
    background: rgba(19, 24, 33, 0.96); border: 1px solid rgba(255,255,255,0.10);
  }
  .rgb-modal-title { font-size: 13.5px; font-weight: 700; color: #f1f5f9; }
  .rgb-modal-tabs { display: flex; gap: 6px; }
  .rgb-modal-tab {
    padding: 5px 12px; border-radius: 7px; font-size: 12px; cursor: pointer;
    border: 1px solid rgba(255,255,255,0.12); background: rgba(255,255,255,0.04); color: #cbd5e1;
  }
  .rgb-modal-tab.active {
    background: rgba(56, 189, 248, 0.20); border-color: #38bdf8; color: #f8fafc; font-weight: 600;
  }
  .rgb-modal-body {
    width: min(1480px, 96vw); max-height: calc(100vh - 96px); overflow: auto;
    display: grid; gap: 12px; align-items: start;
  }
  .rgb-modal-body.dual { grid-template-columns: 1fr 1fr; }
  .rgb-modal-body.single { grid-template-columns: 1fr; }
  .rgb-modal-body img {
    width: 100%; height: auto; border-radius: 10px;
    border: 1px solid rgba(255,255,255,0.12); box-shadow: 0 12px 36px rgba(0,0,0,0.65);
  }

  .micro-diagram { background: #12151a; border: 1px solid var(--border); border-radius: 7px; padding: 8px; margin-top: 6px; }
  .micro-diagram svg { width: 100%; height: auto; display: block; }

  .checklist { display: flex; flex-direction: column; gap: 5px; }
  .chk-row {
    display: flex; align-items: flex-start; gap: 8px;
    padding: 6px 8px; border-radius: 6px;
    background: #14171d; border: 1px solid var(--border); cursor: pointer;
  }
  .chk-row:hover { border-color: var(--border-strong); }
  .chk-row input { margin-top: 3px; accent-color: var(--emerald); cursor: pointer; }
  .chk-row.checked span { color: var(--text-mute); text-decoration: line-through; }
  .chk-row span { font-size: 12px; line-height: 1.45; }

  .chip-wrap { display: flex; flex-wrap: wrap; gap: 5px; max-height: 108px; overflow-y: auto; }
  .comp-chip {
    font-family: var(--font-mono); font-size: 11px; padding: 2px 7px; border-radius: 5px;
    background: #12151a; border: 1px solid var(--border); color: var(--text-sub); cursor: pointer;
  }
  .comp-chip:hover { border-color: var(--amber); color: var(--amber); }
  .comp-chip.dnp { opacity: 0.42; text-decoration: line-through; }

  .detail-foot {
    padding: 10px 14px; border-top: 1px solid var(--border); background: #14171c;
    display: flex; gap: 8px; align-items: center;
  }
  .btn-nav {
    background: var(--bg-card); border: 1px solid var(--border-strong); color: var(--text-main);
    padding: 8px 12px; border-radius: 7px; font-size: 12px; cursor: pointer;
  }
  .btn-nav:hover:not(:disabled) { border-color: var(--gold); }
  .btn-nav:disabled { opacity: 0.38; cursor: not-allowed; }
  .btn-complete {
    flex: 1; background: linear-gradient(180deg, #d97706, #b45309);
    border: 1px solid #f59e0b; color: #fffbeb; font-weight: 600;
    padding: 8px 14px; border-radius: 7px; font-size: 12.5px; cursor: pointer;
  }
  .btn-complete:hover { filter: brightness(1.08); }
  .btn-complete.is-done { background: linear-gradient(180deg, #15803d, #166534); border-color: #22c55e; }

  @keyframes pulseHalo {
    0%, 100% { opacity: 0.92; stroke-width: 0.85; }
    50% { opacity: 0.38; stroke-width: 1.5; }
  }
  .active-halo { animation: pulseHalo 1.7s ease-in-out infinite; }

  ::-webkit-scrollbar { width: 6px; height: 6px; }
  ::-webkit-scrollbar-track { background: transparent; }
  ::-webkit-scrollbar-thumb { background: #2e3440; border-radius: 3px; }
  ::-webkit-scrollbar-thumb:hover { background: #434c5e; }

  @media (max-width: 1120px) {
    .main { grid-template-columns: 225px minmax(0, 1fr) 330px; }
    .brand-sub { display: none; }
  }
  @media (max-width: 860px) {
    html, body { overflow: auto; }
    .app { height: auto; min-height: 100vh; }
    .main { grid-template-columns: 1fr; grid-template-rows: auto 56vh auto; }
    .rail { max-height: 220px; border-right: none; border-bottom: 1px solid var(--border); }
    .detail { border-left: none; border-top: 1px solid var(--border); }
  }
</style>
</head>
<body>
<div class="app">
  <!-- TOP BAR -->
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark">v4</div>
      <div>
        <div class="brand-title">Sofle RGB v2.1+ 交互式焊接顺序与割线指南</div>
        <div class="brand-sub">真实生产 Gerber 黑油喷锡渲染 · 1:1 坐标映射 · 滚轮缩放 / 拖拽平移</div>
      </div>
    </div>

    <div class="controls-group">
      <div class="seg" role="group" aria-label="左右手选择">
        <button id="btnRightHand" class="active" onclick="setHand('R')">右手板 Right</button>
        <button id="btnLeftHand" onclick="setHand('L')">左手板 Left</button>
      </div>
      <div class="seg" role="group" aria-label="装机模式">
        <button id="btnModeWireless" class="active" onclick="setMode('wireless')">无线 ZMK</button>
        <button id="btnModeWired" onclick="setMode('wired')">有线 QMK</button>
        <button id="btnModeDual" onclick="setMode('dual')">双模全焊</button>
      </div>
    </div>

    <div class="progress-wrap">
      <div class="prog-bar-outer"><div id="progBar" class="prog-bar-inner"></div></div>
      <span id="progText" class="prog-text">0 / 10 步</span>
      <button class="btn-ghost" onclick="resetCurrentHand()" title="重置当前半手的进度记录">重置进度</button>
    </div>
  </header>

  <!-- MAIN 3-COLUMN WORKBENCH -->
  <div class="main">
    <!-- LEFT RAIL: 10 STEPS -->
    <aside class="rail">
      <div class="rail-head">
        <h2>焊接顺序（由矮到高）</h2>
        <span id="railHandTag">RIGHT</span>
      </div>
      <div id="stepList" class="step-list"></div>
    </aside>

    <!-- CENTER STAGE: REAL RENDERED PCB -->
    <section class="stage-wrap">
      <div class="stage-hud-top">
        <div class="face-banner">
          <div class="face-banner-row">
            <span id="faceDot" class="face-dot"></span>
            <span id="faceLabel" class="face-label">当前朝上：右手板 · 活动背面 (B.Cu)</span>
          </div>
          <div id="faceCue" class="face-cue">USB-C 边朝上 · 主控区在右侧，小指列在左侧（点击任意焊盘查引脚）</div>
        </div>

        <div class="stage-tools">
          <button class="tool-btn" onclick="toggleFace()" title="手动翻面查看另一侧 (快捷键 F)">翻面</button>
          <button class="tool-btn" onclick="rotateBy(-90)" title="逆时针转 90°">↺ -90°</button>
          <button class="tool-btn" onclick="rotateBy(90)" title="顺时针转 90° (快捷键 R)">↻ +90°</button>
          <button id="btnRealPcb" class="tool-btn active" onclick="toggleRealPcb()" title="切换真实渲染黑油PCB / 纯矢量图">真实PCB图</button>
          <button id="btnSoldered" class="tool-btn active" onclick="toggleSoldered()" title="显示已完成步骤的已焊实物元件 (快捷键 S)">已焊实物</button>
          <button id="btnXray" class="tool-btn" onclick="toggleXray()" title="透视对面真实铜层 (快捷键 X)">透视背面</button>
          <button id="btnChain" class="tool-btn" onclick="toggleChain()">灯链序号</button>
          <button id="btnRgbModal" class="tool-btn" onclick="openRgbModal()" title="查看 3D 真实渲染左右手 36 颗 RGB 灯链顺序图 (快捷键 G)">RGB灯链图</button>
          <button class="tool-btn" onclick="resetView()" title="双击画布也可复位视图">复位视图</button>
        </div>
      </div>

      <!-- FLOATING COMPONENT INSPECTOR -->
      <div id="inspector" class="inspector">
        <div class="insp-head">
          <span id="inspRef" class="insp-ref">W1</span>
          <button class="insp-close" onclick="closeInspector()">✕</button>
        </div>
        <div id="inspGrid" class="insp-grid"></div>
        <div id="inspPads" class="insp-pads"></div>
      </div>

      <div id="canvasViewport" class="canvas-viewport">
        <svg id="pcbSvg" viewBox="-26 -24 196 164" xmlns="http://www.w3.org/2000/svg">
          <defs>
            <linearGradient id="pcbMatteGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#20252d" />
              <stop offset="100%" stop-color="#14181e" />
            </linearGradient>
            <radialGradient id="solderGrad" cx="38%" cy="35%" r="65%">
              <stop offset="0%" stop-color="#f8fafc" />
              <stop offset="45%" stop-color="#cbd5e1" />
              <stop offset="100%" stop-color="#64748b" />
            </radialGradient>
            <linearGradient id="mlccGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#cfa06e" />
              <stop offset="55%" stop-color="#a87646" />
              <stop offset="100%" stop-color="#7c512a" />
            </linearGradient>
            <linearGradient id="metalGrad" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#e2e8f0" />
              <stop offset="50%" stop-color="#94a3b8" />
              <stop offset="100%" stop-color="#cbd5e1" />
            </linearGradient>
            <linearGradient id="darkPlasticGrad" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stop-color="#2e3542" />
              <stop offset="100%" stop-color="#151921" />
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
              <feDropShadow dx="0.22" dy="0.32" stdDeviation="0.32" flood-color="#000000" flood-opacity="0.58" />
            </filter>
          </defs>
          <g id="panZoomGroup">
            <g id="boardGroup"></g>
          </g>
        </svg>
      </div>

      <div class="stage-hud-bottom">
        <div id="batchPills" class="batch-pills"></div>
        <div class="legend-box">
          <span class="leg-item"><span class="leg-sw" style="background:#f59e0b;"></span>本步待焊/操作</span>
          <span class="leg-item"><span class="leg-sw" style="background:#cbd5e1;border:1px solid #22c55e;"></span>已焊实物</span>
          <span class="leg-item"><span class="leg-sw" style="background:#ef4444;"></span>极性/割线重点</span>
        </div>
      </div>
    </section>

    <!-- RIGHT PANEL: STEP GUIDE & CHECKLIST -->
    <aside class="detail">
      <div id="detailScroll" class="detail-scroll"></div>
      <div class="detail-foot">
        <button id="btnPrev" class="btn-nav" onclick="prevStep()">← 上一步</button>
        <button id="btnToggleDone" class="btn-complete" onclick="toggleStepDoneAndAdvance()">完成本步并继续 →</button>
        <button id="btnNext" class="btn-nav" onclick="nextStep()">下一步 →</button>
      </div>
    </aside>
  </div>
</div>

<!-- FULLSCREEN 3D RGB CHAIN RENDER MODAL -->
<div id="rgbModal" class="rgb-modal" onclick="if(event.target===this) closeRgbModal()">
  <div class="rgb-modal-bar">
    <div class="rgb-modal-title">36 颗 SK6812MINI-E 真实渲染灯链顺序图（0 → 35）</div>
    <div class="rgb-modal-tabs">
      <button id="rgbTabL" class="rgb-modal-tab" onclick="setRgbModalMode('L')">左手 L-TOP</button>
      <button id="rgbTabR" class="rgb-modal-tab" onclick="setRgbModalMode('R')">右手 R-TOP</button>
      <button id="rgbTabD" class="rgb-modal-tab" onclick="setRgbModalMode('BOTH')">左右双半对照</button>
      <button class="rgb-modal-tab" onclick="closeRgbModal()" style="border-color:rgba(239,68,68,0.45);color:#fca5a5;">✕ 关闭</button>
    </div>
  </div>
  <div id="rgbModalBody" class="rgb-modal-body single"></div>
</div>

<script>
const PCB = __PCB_JSON__;
const REAL_PCB_IMG = {
  'F.Cu': 'data:image/webp;base64,__TOP_WEBP_B64__',
  'B.Cu': 'data:image/webp;base64,__BOT_WEBP_B64__',
};
const RGB_CHAIN_IMG = {
  L: 'data:image/webp;base64,__RGB_LEFT_WEBP_B64__',
  R: 'data:image/webp;base64,__RGB_RIGHT_WEBP_B64__',
};

const STORAGE_KEY = 'sofle_v4_soldering_workbench_v2';

const state = {
  hand: 'R',          // 'R' (Right: top=F.Cu, bot=B.Cu) | 'L' (Left: top=B.Cu, bot=F.Cu)
  mode: 'wireless',   // 'wireless' | 'wired' | 'dual'
  stepIdx: 0,
  batchIdx: 0,
  viewFace: 'B.Cu',
  rotDeg: 0,
  realPcb: true,
  showSoldered: true,
  xray: false,
  showChain: false,
  panX: 0,
  panY: 0,
  zoom: 1.0,
  selectedRef: null,
  doneSteps: { R: {}, L: {} },
  doneChecks: { R: {}, L: {} },
};

function loadSaved() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (saved.doneSteps) state.doneSteps = saved.doneSteps;
    if (saved.doneChecks) state.doneChecks = saved.doneChecks;
    if (saved.mode) state.mode = saved.mode;
  } catch (_) {}
}
function persist() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({
      doneSteps: state.doneSteps,
      doneChecks: state.doneChecks,
      mode: state.mode,
    }));
  } catch (_) {}
}

function copperFaceFor(hand, logicalSide) {
  if (hand === 'R') return logicalSide === 'top' ? 'F.Cu' : 'B.Cu';
  return logicalSide === 'top' ? 'B.Cu' : 'F.Cu';
}

function isComponentPopulated(comp, hand, mode) {
  const side = hand === 'R' ? comp.rSide : comp.lSide;
  if (side === 'dnp_other_half') return false;
  const r = comp.ref;
  if (comp.cat === 'mounting_hole' || comp.cat === 'test_pad') return false;
  if (r === 'R1' || r === 'R2' || r === 'P1' || r === 'P2') return false;
  if (mode === 'wireless') {
    if (r === 'J2' || r.startsWith('U_ESD') || r === 'R_HAND_PU' || r === 'R_HAND_PD') return false;
    if (r === 'R_ENCA' || r === 'R_ENCB' || r === 'C_ENCA' || r === 'C_ENCB') return false;
  } else if (mode === 'wired') {
    if (r.startsWith('CN1') || r.startsWith('SW_PWR') || r === 'PAD_BPLUS' || r === 'PAD_BMINUS' || r === 'JP_CS_SEL') return false;
    if (hand === 'R' && r === 'R_HAND_PU') return false;
    if (hand === 'L' && r === 'R_HAND_PD') return false;
  } else {
    if (r === 'R_HAND_PU' || r === 'R_HAND_PD') return false;
    if (r === 'R_ENCA' || r === 'R_ENCB' || r === 'C_ENCA' || r === 'C_ENCB') return false;
  }
  return true;
}

const compByRef = Object.fromEntries(PCB.components.map(c => [c.ref, c]));

// ---------------------------------------------------------------------------
// 10-Step Soldering Sequence (Strictly Low-to-High & Blocking-Aware)
// ---------------------------------------------------------------------------
function getSteps() {
  const isR = state.hand === 'R';
  const smdFace = copperFaceFor(state.hand, 'bottom');
  const topFace = copperFaceFor(state.hand, 'top');

  return [
    {
      id: 'prep',
      num: '00',
      title: '开工防呆与 B.Cu 割线微桥全解',
      shortTitle: '定左右手与割线',
      logicalFace: 'bottom',
      forceCopperFace: 'B.Cu',
      heightTag: '0.0 mm',
      temp: '暂不开烙铁',
      faceTag: 'B.Cu 检查',
      refs: ['W1', 'J6', 'J4', 'J5'],
      whyOrder: '什么叫「割线」？为了让你拿到空板后无需多焊 4 处锡桥就能默认导通全 36 颗 RGB 与有线串口，我们在 B.Cu 的 W1 / J6 / J4 / J5 焊盘之间出厂预连了一根仅 0.20mm 宽的细铜丝（微桥）。只有在需要改变默认电路时，才趁光板平整用美工刀尖轻轻把这根细铜丝划断。',
      technique: [
        `<strong>① 先贴左右手标签</strong>：本板一片正反通用。右手板以 <strong>R-TOP (F.Cu)</strong> 为顶面、<strong>B.Cu</strong> 为贴片背面；左手板以 <strong>L-TOP (B.Cu)</strong> 为顶面、<strong>F.Cu</strong> 为贴片背面。先用美纹纸在顶面写好「左/右」防焊反。`,
        state.mode === 'wireless'
          ? '<strong>② 无线 ZMK 割线决策（重要！）</strong>：<br>· <strong>全焊 36 颗灯（或全不焊灯）</strong>：<code>J6 / J4 / J5</code> <strong>一刀都不用割！</strong><br>· <strong>只焊 29 颗轴灯、省掉 7 颗底灯</strong>：必须割断 <code>J4 (2-3)</code> 和 <code>J5 (1-2)</code>，再把 <code>J4 (1-2)</code> 锡桥短接（否则信号在空底灯位断链）。<br>· <strong><code>W1 (1-2)</code></strong>：连向有线 TRRS 座的细铜丝。纯无线不焊 TRRS 时<strong>不割也能正常用</strong>，轻轻割断更干净（消悬空线干扰，且把主控 Pin 2 腾出来备用）。'
          : '<strong>② 有线 QMK / 双模割线决策</strong>：<code>W1 (1-2)</code> 必须<strong>保持连通不割</strong>（导通 TRRS 分体串口）；全焊 36 颗灯时 <code>J6 / J4 / J5</code> 同样<strong>一刀不割</strong>。',
        '<strong>③ 割线手法与验收</strong>：点击下方放大按钮或表格任意一行，即可在真实黑油 B.Cu 渲染图上 3.2× 微距看清那根 0.20mm 铜丝。用锋利美工刀尖在两焊盘正中轻刮 2–3 下露出深色玻纤底，再用<strong>万用表蜂鸣档测两焊盘不响（OL）</strong>即割断成功。',
      ],
      bridgeTable: true,
      danger: '① 所有 4 处可割断细铜丝均只位于 <strong>B.Cu</strong> 这一面（无论左手板还是右手板，割线都翻到标有 <code>L-TOP</code> 的 B.Cu 面操作）；② 刮刀只切两焊盘正中，切勿滑刀划伤旁边正常走线！',
      diagram: 'cut_bridge',
      checks: [
        isR ? '已确认本片作【右手板】：F.Cu (R-TOP) 为顶面，B.Cu 为贴片背面' : '已确认本片作【左手板】：B.Cu (L-TOP) 为顶面，F.Cu 为贴片背面',
        state.mode === 'wireless' ? '已处理 W1（纯无线推荐割断 B.Cu 上 1-2 细铜丝并测 OL；不割亦可正常使用）' : '已确认 W1 保持出厂连通不割断（有线 TRRS 串口）',
        '已核对 J6 / J4 / J5：全焊 36 颗灯（或全不焊灯）一刀不割；仅跳过底灯时才割 J4/J5 并短接 J4(1-2)',
      ],
      batches: [
        { label: '整板 B.Cu 总览', face: 'B.Cu', filter: null, zoomTo: null },
        { label: '🔍 放大 W1 (串口微桥)', face: 'B.Cu', filter: ['W1'], zoomTo: { ref: 'W1', zoom: 3.4 } },
        { label: '🔍 放大 J6 (D37微桥)', face: 'B.Cu', filter: ['J6'], zoomTo: { ref: 'J6', zoom: 3.4 } },
        { label: '🔍 放大 J4 (底灯入口)', face: 'B.Cu', filter: ['J4'], zoomTo: { ref: 'J4', zoom: 3.4 } },
        { label: '🔍 放大 J5 (轴灯入口)', face: 'B.Cu', filter: ['J5'], zoomTo: { ref: 'J5', zoom: 3.4 } },
      ],
    },
    {
      id: 'passives',
      num: '01',
      title: '最矮贴片：0603 / 0805 滤波与限流阻容（11 颗）',
      shortTitle: '0603/0805阻容',
      logicalFace: 'bottom',
      heightTag: '0.8–1.3 mm',
      temp: '320–330°C',
      faceTag: '活动背面',
      refs: ['C_MCU1', 'C_MCU2', 'R_LED', 'C_RGB1', 'C_RGB2', 'C_RGB3', 'C_RGB4', 'C_RGB5', 'C_RGB6', 'C_RGB7', 'C_RGB8', 'R_HAND_PU', 'R_HAND_PD', 'R_ENCA', 'R_ENCB', 'C_ENCA', 'C_ENCB'],
      whyOrder: '0603/0805 阻容高度仅 0.8–1.3 mm，是全板最矮、体积最小的器件。先焊它们时板面完全敞开无遮挡；若等热插拔轴座或 U1 排母焊完再补，C_MCU 与 C_RGB 都会被夹在死角里。',
      technique: [
        '<strong>全部无极性，但务必分清阻容值</strong>：<code>C_MCU1</code> = <strong>0805 10µF</strong>（仅 1 颗大一点的）；<code>R_LED</code> = <strong>0603 330Ω</strong>（LED 数据串联阻尼，必焊）；<code>C_MCU2</code> + <code>C_RGB1..8</code> 共 9 颗全是 <strong>0603 100nF (0.1µF)</strong>。',
        '<strong>防立碑顺序</strong>：先给单侧焊盘薄薄上锡 → 镊子压平器件贴板并熔锡固定一端 → 再补焊另一端。',
        state.mode === 'wired'
          ? `<strong>有线主手任意插（可选）</strong>：当前为${isR ? '右手板，可焊 <code>R_HAND_PD</code> (10kΩ)' : '左手板，可焊 <code>R_HAND_PU</code> (10kΩ)'}；不焊也 100% 兼容默认 QMK。`
          : '<strong>无线省电模式</strong>：<code>R_ENCA/B</code>、<code>C_ENCA/B</code>、<code>R_HAND_PU/PD</code>、<code>R1/R2</code> 全部<strong>留空不焊</strong>（既不耗静态电流，又保留 Pin 7 给将来扩展 5P nice!view）。',
      ],
      danger: '<code>R_LED (330Ω)</code> 串联在主控 Pin 1 与首颗灯珠之间，漏焊会导致整条 36 颗 RGB 灯链完全不亮！<code>C_MCU1/2</code> 位于 U1 下方，务必此刻焊完。',
      diagram: 'passives',
      checks: [
        '已焊 C_MCU1 (0805 10µF) 与 C_MCU2 (0603 100nF)',
        '已焊 R_LED (0603 330Ω) 限流阻尼电阻',
        '已焊 8 颗 RGB 去耦电容 C_RGB1..C_RGB8 (0603 100nF)',
      ],
      batches: [
        { label: '全部阻容 (11颗)', filter: null, zoomTo: null },
        { label: '🔍 放大主控区 (C_MCU / R_LED)', filter: ['C_MCU1', 'C_MCU2', 'R_LED', 'R_HAND_PU', 'R_HAND_PD'], zoomTo: { ref: 'C_MCU1', zoom: 2.3 } },
        { label: '灯链去耦 (C_RGB1..8)', filter: ['C_RGB1', 'C_RGB2', 'C_RGB3', 'C_RGB4', 'C_RGB5', 'C_RGB6', 'C_RGB7', 'C_RGB8'], zoomTo: null },
      ],
    },
    {
      id: 'diodes',
      num: '02',
      title: '30 颗矩阵二极管 D1–D30（SOD-123）',
      shortTitle: '30颗二极管',
      logicalFace: 'bottom',
      heightTag: '1.15 mm',
      temp: '325–335°C',
      faceTag: '活动背面',
      refs: Array.from({ length: 30 }, (_, i) => `D${i + 1}`),
      whyOrder: '二极管紧贴每一颗凯华热插拔轴座旁且高度仅 1.15 mm，必须在热插拔座（2.35 mm）之前完成，否则轴座塑料体会挡住二极管焊盘。',
      technique: [
        '<strong>分清两组排向</strong>：主键盘区 <code>D1–D24</code> 为竖排，拇指与编码器区 <code>D25–D30</code> 为横排。',
        '<strong>极性核对铁律</strong>：<code>1N4148W</code> 本体一端有白色/浅灰<strong>色环（阴极 K）</strong>，必须严格对准真实 PCB 白字丝印的<strong>粗双竖线 <code>||</code></strong> 以及本图高亮的<strong>红色框焊盘</strong>！',
        '<strong>省力小技巧</strong>：先只定焊 30 颗的一侧焊盘，整板通扫一遍确认所有色环方向全对，再一口气补焊另一侧焊盘，返修成本为零。',
      ],
      danger: '任意 1 颗二极管焊反都会导致对应按键完全无响应！务必在焊第二脚前先核对一遍 30 颗色环方向。',
      diagram: 'diode',
      checks: [
        'D1–D24（24 颗）色环全部对准本面丝印双竖线 ||（红框端）',
        'D25–D30（6 颗拇指/编码器键）色环全部对准 ||（红框端）',
        '30 颗两端均贴板无立碑、无虚焊',
      ],
      batches: [
        { label: '全部 30 颗', filter: null, zoomTo: null },
        { label: '主区 D1–D24 (24颗)', filter: Array.from({ length: 24 }, (_, i) => `D${i + 1}`), zoomTo: null },
        { label: '拇指区 D25–D30 (6颗)', filter: ['D25', 'D26', 'D27', 'D28', 'D29', 'D30'], zoomTo: { ref: 'D28', zoom: 2.2 } },
      ],
    },
    {
      id: 'precision_smd',
      num: '03',
      title: '精密贴片功能件：电池座 / 开关 / 复位 / ESD',
      shortTitle: '电池座·开关·复位',
      logicalFace: 'bottom',
      heightTag: '1.1–2.0 mm',
      temp: '320–330°C',
      faceTag: '活动背面',
      refs: [isR ? 'U_ESD_R' : 'U_ESD_L', isR ? 'CN1_R' : 'CN1_L', isR ? 'SW_PWR_R' : 'SW_PWR_L', 'RSW1'],
      whyOrder: '【绝对核心顺序红线！】CN1 超薄电池座与 SW_PWR 拨动开关全部位于 U1 主控 24 根排母针脚的夹缝内。必须在焊接 U1 排母之前全部焊完，否则 U1 背面针脚会把这一区域围死！',
      technique: [
        state.mode !== 'wired'
          ? `<strong>① <code>${isR ? 'CN1_R' : 'CN1_L'}</code>（A1254WR-S-2P 超薄 1.85mm 电池座）</strong>：插口朝向板内（电池走线槽方向）。先焊两侧大固定耳定正，再点焊中间两只 1.25mm 信号脚，焊完即测两脚不短路。`
          : '<strong>纯有线模式</strong>：可跳过 <code>CN1</code> 与 <code>SW_PWR</code>。',
        state.mode !== 'wired'
          ? `<strong>② <code>${isR ? 'SW_PWR_R' : 'SW_PWR_L'}</code>（ALPS <code>SSSS811101</code> / <code>C109335</code> 300mA 电源开关，兼容 <code>MSK12C02-HB</code>）</strong>：先将底部 2 根塑料定位柱卡入板面 <code>2 × Φ0.90mm</code> 定位孔（拨柄朝顶边伸出），焊牢 4 处金属壳固定脚再点焊 3 脚（<strong>脚 3 悬空 NC</strong>）。<strong>严禁让助焊剂流进开关滑槽！</strong>`
          : '',
        state.mode !== 'wired'
          ? '<strong>③ 主控免焊线预告</strong>：本步<strong>不需要</strong>焊 <code>PAD_BPLUS / PAD_BMINUS</code> 长线！等 <strong>Step 08 焊完 U1 排母</strong>后，直接在背面用一根极短红线把 <code>PAD_BPLUS</code> 连到 <code>U1 Pin 24 (RAW)</code> 背面针脚即可实现主控免焊线纯插拔。'
          : '',
        state.mode !== 'wireless'
          ? `<strong>④ <code>${isR ? 'U_ESD_R' : 'U_ESD_L'}</code>（USBLC6-2SC6, SOT-23-6）</strong>：芯片圆点/缺口对准板面 <strong>Pin 1 菱形丝印</strong>（本图红框脚）。`
          : '',
        '<strong>⑤ <code>RSW1</code>（TS-1088 居中 2 脚复位微动）</strong>：无极性，紧靠内侧边缘，压平贴板焊牢南北两脚。',
      ].filter(Boolean),
      danger: `① 每半手<strong>只焊本面专属后缀</strong>（当前只焊 <code>${isR ? '_R' : '_L'}</code>）；② <code>ALPS SSSS811101</code> 极怕进松香卡死，不要给它灌助焊剂；③ 焊完用万用表确认 <code>CN1</code> 两脚不短路！`,
      diagram: 'precision',
      checks: [
        ...(state.mode !== 'wired' ? [
          `已焊 ${isR ? 'CN1_R' : 'CN1_L'}（插口朝板内，万用表测两信号脚无连锡）`,
          `已焊 ${isR ? 'SW_PWR_R' : 'SW_PWR_L'}（双 Φ0.9mm 定位柱已入孔，拨动顺滑）`,
        ] : []),
        ...(state.mode !== 'wireless' ? [`已焊 ${isR ? 'U_ESD_R' : 'U_ESD_L'}（Pin 1 对准丝印菱形点，6 脚无连锡）`] : []),
        '已焊 RSW1 复位微动（按压清脆回弹正常）',
      ],
      batches: [
        { label: '🔍 放大电子舱总览', filter: null, zoomTo: { ref: isR ? 'CN1_R' : 'CN1_L', zoom: 2.1 } },
        ...(state.mode !== 'wired' ? [{ label: '🔍 放大 CN1 + SW_PWR', filter: [isR ? 'CN1_R' : 'CN1_L', isR ? 'SW_PWR_R' : 'SW_PWR_L'], zoomTo: { ref: isR ? 'CN1_R' : 'CN1_L', zoom: 2.9 } }] : []),
        { label: '🔍 放大 RSW1 + U_ESD', filter: ['RSW1', isR ? 'U_ESD_R' : 'U_ESD_L'], zoomTo: { ref: 'RSW1', zoom: 2.8 } },
      ],
    },
    {
      id: 'underglow',
      num: '04',
      title: '7 颗底灯 D31–D37（D37 可选正面/背面发光）',
      shortTitle: '7颗底灯 / D37',
      logicalFace: 'bottom',
      heightTag: '1.13 mm',
      temp: '260–280°C',
      faceTag: '背面 / D37可选顶面',
      refs: ['D37', 'D33', 'D32', 'D31', 'D34', 'D35', 'D36'],
      whyOrder: '① 底灯排在整条 36 灯信号链最前端（D37 是 #0 号状态头灯，若它虚焊、焊反或烫坏，后面 35 颗全不亮）；② 高度仅 1.13 mm，比热插拔座矮一半，先焊底灯不会被轴座遮挡。',
      technique: [
        '<strong>【核心规则：两面均为「透镜朝外」底灯盘】</strong>无论是 <code>D31–D36</code> 还是 <code>D37</code>，焊接时都必须把<strong>黑色背壳嵌进 3.50×3.10mm 开窗、白色发光透镜朝向正在焊它的你</strong>，再将 <strong>45° 斜切缺角（GND）</strong>对准本面丝印<strong>三角角标 ◢</strong>（本图红框焊盘）。',
        '<strong><code>D31–D36</code>（6 颗底灯 · 固定焊活动背面）</strong>：全部焊在活动背面，透镜朝自己（向下照亮底壳/桌面）。注意 <code>D31 / D33</code> 与 <code>D32 / D34–D36</code> 朝向相反，每放一颗必看本面红框三角标！',
        '<strong><code>D37</code>（#0 状态头灯 · 支持正面 / 背面二选一）</strong>：<br>· <strong>正面发光（焊顶面）</strong>：翻到<strong>顶面（右手 R-TOP / 左手 L-TOP）</strong>，点下方「🔍 顶面焊 D37 (正面发光)」切到顶面视图，把 <code>D37</code> 焊在<strong>顶面 4 个对称焊盘</strong>上，同样<strong>黑背入窗、白色透镜朝向自己（朝上 +Z 发光）</strong>，斜缺口对准<strong>顶面</strong>红框 <code>GND ◢</code>（顶面凸出仅 1.13 mm，v4.5 上壳正上方留有 3.50 mm 内腔净空不会顶壳；若用透明/半透上壳或亚克力盖可直接看到正面状态光，实色不透光上壳合盖后则主要从旋钮/屏幕缝隙微透）。<br>· <strong>背面发光（焊活动背面）</strong>：留在活动背面与 <code>D31–D36</code> 一起单面焊完，透镜朝自己（向下照底壳），斜缺口对准<strong>背面</strong>红框 <code>GND ◢</code>。',
        '<strong>低温保命铁律</strong>：烙铁降至 <strong>265–275°C</strong>（强烈建议有铅低温锡丝），<strong>单脚停留 ≤ 2 秒</strong>，焊完一脚晾 2–3 秒再焊下一脚，严禁高温连焊憋坏灯珠内置 IC。',
      ],
      danger: '【两条红线】① <strong>严禁在活动背面把 D37 像轴灯那样反扣（透镜塞进开窗）！</strong>底灯盘与轴灯盘手性相反，背面反扣必然 4 脚错位导致 #0 头灯死掉、后面 35 颗全灭；② <strong>D37 顶面/背面只能二选一焊 1 颗</strong>，切勿两面同时焊，且翻面后务必重新核对该面的红框 <code>GND ◢</code> 位置！',
      diagram: 'led_underglow',
      checks: [
        '烙铁已降至 260–280°C（有铅低温锡丝最佳）',
        'D31–D36 已焊在活动背面：全部「发光透镜朝向自己、黑背嵌进孔内」，缺角对准背面红框 GND ◢',
        'D37(#0) 已选定正面（焊顶面、透镜朝上对顶面 GND ◢）或背面（焊背面、透镜朝下对背面 GND ◢），且仅焊 1 面、绝未在背面反扣',
      ],
      batches: [
        { label: '全部 7 颗（背面视图）', filter: null, zoomTo: null },
        { label: '🔍 背面焊 D37 (朝下)', filter: ['D37'], zoomTo: { ref: 'D37', zoom: 3.0 } },
        { label: '🔍 顶面焊 D37 (正面发光)', face: isR ? 'F.Cu' : 'B.Cu', filter: ['D37'], zoomTo: { ref: 'D37', zoom: 3.2 } },
        { label: '下方底灯 D34–D36', filter: ['D34', 'D35', 'D36'], zoomTo: { ref: 'D35', zoom: 2.0 } },
      ],
    },
    {
      id: 'perkey_led',
      num: '05',
      title: '29 颗轴灯 SW1–SW30（SK6812MINI-E · 透镜朝下）',
      shortTitle: '29颗轴灯 RGB',
      logicalFace: 'bottom',
      heightTag: '0.65 mm',
      temp: '260–280°C',
      faceTag: '活动背面',
      refs: Array.from({ length: 30 }, (_, i) => `SW${i + 1}`).filter(r => r !== 'SW25'),
      whyOrder: '轴灯嵌在每个轴位开窗内，必须在热插拔座（2.35 mm）之前焊完！这样 PCB 顶面能平贴在硅胶垫上，让每一颗灯珠透镜自然托平至 0.00 mm 凸出，绝不干涉 v4 一体化夹心棉。',
      technique: [
        '<strong>【朝向与底灯相反！】</strong>轴灯向上照亮键帽，安装时将<strong>发光透镜朝下放进 3.50×3.10mm 开窗</strong>（平放硅胶垫托平），你在焊接面看到的是灯珠平面背壳。',
        '<strong>极性核对</strong>：每一颗灯珠的 <strong>45° 缺角脚（GND）</strong>必须对准本面丝印<strong>三角标 ◢</strong>（本图红框焊盘）。v4 已彻底修正正反手性，按红框和板面三角标对位 100% 准确。',
        '<strong>分排推进 + 低温焊接</strong>：全程保持 <strong>260–280°C、单脚 ≤ 2 秒</strong>。每焊完 1 列（5 颗）顺手翻到顶面看一眼透镜是否齐平无歪斜；点击「灯链序号」可查看 <code>#7 SW30 → #35 SW19</code> 精确串联顺序，排查哪颗不亮时一眼定位断点。',
      ],
      danger: '再次确认：① 温度 <strong>≤ 280°C</strong>；② 29 颗轴灯全部<strong>透镜朝下进窗</strong>（与上一步底灯方向相反）；③ 全部 29 颗焊完且顶面检查齐平后，再进行下一步热插拔座焊接。',
      diagram: 'led_perkey',
      checks: [
        'PCB 已平放硅胶垫，确认 29 颗轴灯全部「透镜朝下进窗」',
        '全部 29 颗 GND 缺角脚均对准本面丝印三角 ◢（红框焊盘）',
        '翻转到顶面检查：29 颗发光透镜齐平无突出，不顶夹心棉',
      ],
      batches: [
        { label: '全部 29 颗轴灯', filter: null, zoomTo: null },
        { label: '🔍 放大拇指斜键 SW26/27', filter: ['SW26', 'SW27'], zoomTo: { ref: 'SW26', zoom: 2.5 } },
      ],
    },
    {
      id: 'hotswap',
      num: '06',
      title: '29 颗凯华 5 脚热插拔轴座（背面最高贴片）',
      shortTitle: '29颗热插拔座',
      logicalFace: 'bottom',
      heightTag: '2.35 mm',
      temp: '340–350°C',
      faceTag: '活动背面',
      refs: Array.from({ length: 30 }, (_, i) => `SW${i + 1}`).filter(r => r !== 'SW25'),
      whyOrder: '凯华热插拔座高达 2.35 mm，是背面最高、最占空间的贴片件。放在背面贴片压轴，确保前面 77 颗低矮器件均在零遮挡状态下焊完。',
      technique: [
        '<strong>压平贴板</strong>：将轴座两根塑料圆脚完全压入 PCB 两个花生形大孔中，确保黑色底壳紧贴板面（不可悬空翘脚）。',
        '<strong>满焊防脱盘</strong>：调高温度至 <strong>340–350°C</strong>（焊盘大、吃热快），先固定一侧翼片确认贴紧板面，再将两侧大焊盘补满圆润焊锡（切勿让多余焊锡流进中心弹片洞里）。',
        '<strong>背面全检</strong>：焊完本步后，活动背面所有贴片件即全部完工，下一步将翻回顶面处理跳线与直插件。',
      ],
      danger: '将来安装机械轴时，务必<strong>一手从背面顶住对应的热插拔座</strong>、另一手从正面垂直按轴，切忌悬空硬插把焊盘顶掉！',
      diagram: 'hotswap',
      checks: [
        '29 颗凯华 5 脚热插拔座全部贴板压平、双翼片满焊无虚焊',
        '确认没有焊锡流入轴座内部弹片孔',
        '背面全部贴片件（阻容、30二极管、功能件、36灯、29轴座）已全部完工',
      ],
      batches: [
        { label: '全部 29 颗轴座', filter: null, zoomTo: null },
        { label: '🔍 放大拇指区 SW26–SW30', filter: ['SW26', 'SW27', 'SW28', 'SW29', 'SW30'], zoomTo: { ref: 'SW28', zoom: 2.1 } },
      ],
    },
    {
      id: 'jumpers_top',
      num: '07',
      title: '翻面！单侧屏幕跳线 JP1–4 / JP5–8 与 JP_CS_SEL',
      shortTitle: '屏幕跳线短接',
      logicalFace: 'top',
      heightTag: '0.4 mm',
      temp: '325–330°C',
      faceTag: '顶面操作',
      refs: isR ? ['JP1', 'JP2', 'JP3', 'JP4', 'JP_CS_SEL'] : ['JP5', 'JP6', 'JP7', 'JP8', 'JP_CS_SEL'],
      whyOrder: 'JP1–JP8 夹在 U1 主控排母（高 5.6mm）和 J3 屏幕排母（高 5–7.7mm）之间的窄缝里。必须在焊任何排母之前把 4 组小锡桥连好！',
      technique: [
        isR
          ? '<strong>右手板（顶面 F.Cu）</strong>：仅在顶面用锡桥分别短接 <strong><code>JP1</code>、<code>JP2</code>、<code>JP3</code>、<code>JP4</code></strong> 共 4 组焊盘；背面（B.Cu）的 <code>JP5–JP8</code> <strong>必须保持断开！</strong>'
          : '<strong>左手板（顶面 B.Cu）</strong>：仅在顶面用锡桥分别短接 <strong><code>JP5</code>、<code>JP6</code>、<code>JP7</code>、<code>JP8</code></strong> 共 4 组焊盘；背面（F.Cu）的 <code>JP1–JP4</code> <strong>必须保持断开！</strong>',
        '<strong>短接核验</strong>：每一组内部上下两半圆连成光亮锡拱，相邻两组之间绝不横向连锡。',
        '<strong><code>JP_CS_SEL</code>（背面 3 脚跳线）</strong>：<br>· <strong>推荐双兼容焊法</strong>：若下步准备焊 <strong>5P 矮排母</strong>（方便以后零拆焊在 4P OLED 与 5P <code>nice!view</code> 间互换），现在就可以翻背面把 <code>JP_CS_SEL</code> 的 <strong>1–2 焊盘</strong>提前锡桥短接（直连主控 Pin 7 / P0.22，SSD1306 固件不使用该脚，零副作用）。<br>· 若确定永远只用 4P OLED：保持断开也可。',
      ],
      danger: '【致命短路红线！】严禁正反两面同时短接 OLED 跳线！两面都短接会直接把 <strong>VCC 与 GND 短路</strong>烧毁主控！焊完立刻用万用表蜂鸣档确认 <code>J3</code> 相邻脚之间均不短路！',
      diagram: 'jumpers',
      checks: [
        isR ? '已仅在顶面 (F.Cu) 锡桥短接 JP1–JP4（确认背面 JP5–JP8 保持断开）' : '已仅在顶面 (B.Cu) 锡桥短接 JP5–JP8（确认背面 JP1–JP4 保持断开）',
        '万用表蜂鸣档确认 4 组跳线各自导通、且两两相邻之间绝无横向连锡',
        '已核对 JP_CS_SEL：焊 5P 排母/装 nice!view 已在背面短接 1-2；仅装 4P 排母可保持断开',
      ],
      batches: [
        { label: `🔍 放大顶面 ${isR ? 'JP1–JP4' : 'JP5–JP8'}`, face: topFace, filter: isR ? ['JP1', 'JP2', 'JP3', 'JP4'] : ['JP5', 'JP6', 'JP7', 'JP8'], zoomTo: { ref: isR ? 'JP2' : 'JP6', zoom: 3.1 } },
        { label: '🔍 翻背面看 JP_CS_SEL', face: smdFace, filter: ['JP_CS_SEL'], zoomTo: { ref: 'JP_CS_SEL', zoom: 3.1 } },
        { label: '整板顶面总览', face: topFace, filter: isR ? ['JP1', 'JP2', 'JP3', 'JP4'] : ['JP5', 'JP6', 'JP7', 'JP8'], zoomTo: null },
      ],
    },
    {
      id: 'tht_headers',
      num: '08',
      title: '顶面中矮直插件：TRRS → U1 主控排母 → J3 屏幕排母',
      shortTitle: 'J2·U1·J3直插',
      logicalFace: 'top',
      heightTag: '5.0–7.7 mm',
      temp: '340–350°C',
      faceTag: '顶面插·背面焊',
      refs: state.mode !== 'wired' ? ['J2', 'U1', 'J3', 'PAD_BPLUS'] : ['J2', 'U1', 'J3'],
      whyOrder: '直插件采用「顶面插装 + 美纹纸贴稳 + 翻背面焊脚」顺序，必须由矮到高上件（J2 5.0mm → U1 ≤5.6mm → J3 ≤7.7mm）；焊完 U1 背面 24 脚后，直接在背面短连 PAD_BPLUS → U1 Pin 24 (RAW)，无需绕线到正面，主控直接插拔即用！',
      technique: [
        state.mode !== 'wireless'
          ? '<strong>① <code>J2</code> TRRS 座（PJ-320A，高 5.0mm）</strong>：顶面插入双 <code>Φ1.50mm</code> 共轴定位孔，美纹纸贴紧翻背面焊 4 只信号椭圆槽。<strong>【黑油防连锡】</strong>Pin 1 与 Pin 4 间距 0.160mm，少量点焊，焊完即测 4 脚两两不短路！'
          : '<strong>纯无线 ZMK 模式</strong>：<code>J2</code> TRRS 座<strong>留空不焊</strong>（无线双电池版严禁插 TRRS 线防 3.3V LDO 反灌短路），直接从 ② 开始。',
        isR
          ? '<strong>② <code>U1</code> 双排 12P 矮排母（塑高 5.0mm，限高 ≤5.6mm）</strong>：【核对错位孔！】右手板（R-TOP 朝上）必须插入<strong>高亮的 B 组孔位（整体偏右 0.90mm）</strong>！建议把排母先插在主控排针上作治具对齐，美纹纸固定，翻背面先点焊对角 2 脚调正再焊满 24 脚。'
          : '<strong>② <code>U1</code> 双排 12P 矮排母（塑高 5.0mm，限高 ≤5.6mm）</strong>：【核对错位孔！】左手板（L-TOP 朝上）必须插入<strong>高亮的 A 组孔位（与右手镜像对称，确保主控距壳壁留足 ≥0.20mm）</strong>！建议套上主控排针作治具对齐垂直度再焊。',
        `<strong>③ <code>J3</code> 屏幕矮排母（选 5.0mm 矮排母，限高 ≤7.7mm！）</strong>：<br>· <strong>推荐直接焊 5P 排母</strong>（${isR ? '右手焊 1..5 孔含最右 <code>CS_R</code>' : '左手焊 4..0 孔含左手视角最右 <code>CS_L</code>'}）：插 <strong>4P OLED</strong> 时左对齐前 4 孔（<code>SDA-SCL-VCC-GND</code>）、第 5 孔 <code>CS</code> 留空贴防呆塞；以后换 <strong>5P nice!view</strong> 零拆焊直插 5 孔即可！<br>· 若仅买 4P 排母：焊中央 4 孔（<code>1..4</code>）。`,
        state.mode !== 'wired'
          ? `<strong>④ 【无线主控零焊线神技 · 全在背面完成！】</strong>先用万用表确认你的 <code>ProMicro nRF52840</code> 上 <code>RAW</code> 脚与 <code>B+</code> 焊盘内部 0 Ω 直通；随后趁板子正处于<strong>活动背面</strong>，直接用一根极短 30AWG 细红绝缘线（${isR ? '<strong>右手仅 3.1 mm！</strong>' : '<strong>左手约 12 mm</strong>，平贴 CN1 与开关之间空隙'}）把 <code>PAD_BPLUS</code> 连到本半手露出的 <strong><code>U1 Pin 24 (RAW)</code> 背面针脚</strong>（切勿连锡到下方紧邻的 <code>Pin 23 GND</code>；<code>GND</code> 已通过排母直通，<code>PAD_BMINUS</code> 不用连）。<strong>无需绕线到正面，主控一根线都不用焊，插进排母即通电+充电！</strong>`
          : '',
      ].filter(Boolean),
      danger: '① <code>U1</code> 错位 48 孔<strong>绝不能插错组</strong>（主控<strong>芯片面朝下</strong>插入）；② 背面短连 <code>PAD_BPLUS → U1 Pin 24 (RAW)</code> 时严防与紧邻的 <code>Pin 23 (GND)</code> 连锡，且连后本板专供 nRF52840（换回老式 5V ATmega32U4 前务必断电池/拆线）；③ SuperMini 背面 Type-C 铁壳务必贴一层 Kapton 高温胶带绝缘！',
      diagram: 'headers',
      checks: [
        ...(state.mode !== 'wireless' ? ['已焊 J2 (PJ-320A)，且万用表确认 4 脚两两无连锡'] : []),
        isR ? '已将 U1 双 12P 矮排母（≤5.6mm）焊在【右手 B 组】孔位，插拔垂直顺畅' : '已将 U1 双 12P 矮排母（≤5.6mm）焊在【左手 A 组】孔位，插拔垂直顺畅',
        '已焊 J3 屏幕矮排母（≤7.7mm，推荐 5P 兼容 OLED/nice!view），贴板垂直无歪斜',
        ...(state.mode !== 'wired' ? [`已确认主控 RAW↔B+ 内部直通，并在背面短连 PAD_BPLUS → U1 Pin 24 (RAW)（${isR ? '右手 3.1mm' : '左手 12mm'}），与 Pin 23 GND 无连锡`] : []),
        '已在 SuperMini 背面平口 Type-C 铁壳处贴好 Kapton 高温胶带',
      ],
      batches: [
        { label: `🔍 放大 U1 (${isR ? '右手B组' : '左手A组'})`, face: topFace, filter: ['U1'], zoomTo: { ref: 'U1', zoom: 2.3 } },
        ...(state.mode !== 'wired' ? [{ label: '🔍 翻背面看 PAD_B+→RAW 短连', face: smdFace, filter: ['U1', 'PAD_BPLUS'], pinFilter: { U1: ['24'] }, showRawJumpGuide: true, zoomTo: { ref: 'PAD_BPLUS', zoom: 3.4 } }] : []),
        { label: '🔍 放大 J3 屏幕排母', face: topFace, filter: ['J3'], zoomTo: { ref: 'J3', zoom: 2.9 } },
        ...(state.mode !== 'wireless' ? [{ label: '🔍 放大 J2 TRRS', face: topFace, filter: ['J2'], zoomTo: { ref: 'J2', zoom: 3.0 } }] : []),
      ],
    },
    {
      id: 'encoder_final',
      num: '09',
      title: '压轴最高件：SW25 EC11 编码器 + 免电池 4 步通电验收',
      shortTitle: 'EC11与免电池验收',
      logicalFace: 'top',
      heightTag: '21.5 mm',
      temp: '350°C',
      faceTag: '顶面插·垫高焊',
      refs: ['SW25'],
      whyOrder: 'EC11 编码器含 15mm 金属轴柄总高 21.5 mm，放在全部焊接的最后一步，确保前面所有步骤 PCB 都能稳稳平贴桌面。焊完后强烈建议「先不接电池、纯插 USB」完成全功能验收，最后确认充电极性无误再插电池！',
      technique: [
        '<strong>① 焊牢 EC11</strong>：从顶面压入 <code>SW25</code>，两侧宽固定脚落进 <code>2.80×1.50mm</code> 镀通大椭圆槽且底面紧贴板面；翻背面时用胶带卷垫高板边避开轴柄，350°C 填满两侧固定大槽，再 330°C 焊牢 5 只信号脚。',
        '<strong>② 【阶段 1 · 彻底断电冷测】</strong>（不插主控、不插电池、不插 USB）：万用表蜂鸣档确认 <code>VCC ↔ GND</code>、<code>RAW (Pin 24) ↔ GND</code>、<code>CN1 (+ ↔ -)</code>、<code>J3</code> 相邻脚均<strong>不短路</strong>；同时测 <code>CN1(+)</code> 对 <code>U1 Pin 24 (RAW)</code>：<code>SW_PWR</code> 拨 <strong>ON = 导通 (0Ω)</strong>、拨 <strong>OFF = 断开 (OL)</strong>，且 <code>Pin 24</code> 与紧邻的 <code>Pin 23 (GND)</code> 无连锡。',
        '<strong>③ 【阶段 2 · 免电池纯插 USB 测全功能】</strong>（<strong>不接电池</strong>，<code>SW_PWR</code> 保持 <strong>OFF</strong>）：核对 OLED 引脚（正面看引脚在底部、左→右 <code>SDA-SCL-VCC-GND</code>）与主控芯片朝下插稳，插 USB-C 连电脑（自带 500mA 限流更安全）即可测完 95% 电路：<br>· <strong>上电观察</strong>：主控亮灯、OLED 立刻点亮显示、无发烫无异味；<br>· <strong>测 30 颗按键 + EC11</strong>：用金属镊子逐个短接 29 颗热插拔轴座两孔 + 旋转/按压 <code>SW25</code>，验证无串键、无漏键、无二极管焊反；<br>· <strong>测 36 颗 RGB & 蓝牙双边同步</strong>：单边插 USB 刷完固件重启即<strong>自动解锁 36 颗全亮彩虹波</strong>（<code>USB+</code> 档），直接逐颗核验 7 颗底灯 + 29 颗轴灯无死灯/缺色/断链（点右上角「<strong>RGB灯链图</strong>」按 0→35 定位断点）；两半同时通电即可验收双边蓝牙互联与跨屏动画；<br>· <strong>测复位键</strong>：双击背面 <code>RSW1</code>，电脑弹出 <code>NICENANO</code> U 盘即正常。',
        state.mode !== 'wired'
          ? '<strong>④ 【阶段 3 · 免电池空载测充电与极性】</strong>（保持插 USB、<strong>仍不插电池</strong>）：把 <code>SW_PWR</code> 拨到 <strong>ON</strong>，万用表直流 20V 档量 <code>CN1</code>（红表笔点左脚 <code>+</code>，黑表笔点右脚 <code>-</code>）：应测得 <strong><code>+3.8V ~ +4.2V</code> 正电压</strong>（部分充电芯片空载轻微跳动属正常）。这一步直接证明「充电芯片 → RAW → 背面红线 → ALPS 开关 → CN1」全链路畅通且极性无反！'
          : '<strong>④ 纯有线模式</strong>：跳过电池链路检查，刷入 QMK 后连接 TRRS 验证双边通信即可。',
        state.mode !== 'wired'
          ? '<strong>⑤ 【阶段 4 · 最后上电池终验】</strong>：拔掉 USB，把 <code>SW_PWR</code> 拨回 <strong>OFF</strong>；肉眼再次核对 <code>51146-0200</code> 电池插头<strong>红(+)黑(-)</strong>与 <code>CN1</code> 旁 <code>+/-</code> 丝印一致（若相反，用镊子挑起白插头卡舌对调两根金属片），插好电池再拨 <strong>ON</strong> 验证纯电池无线开机、电量百分比显示与插 USB 充电，即可装入 v4.5 外壳！'
          : '<strong>⑤ 收尾装壳</strong>：全部按键、编码器、OLED 与 RGB 验证通过后即可装入 v4.5 外壳！',
      ],
      danger: '<strong>【安全第一铁律】</strong>切忌未做冷测就直接插锂电池！务必严格遵循「<strong>断电测短路 → 不接电池插 USB 测全功能 → 空载 ON 测 CN1 +4V 极性 → 拔 USB 拨 OFF 核对红黑线再插电池</strong>」四步顺序；市面很多 1.25mm 锂电池成品线正负相反，插电池前必须肉眼核对丝印！',
      diagram: 'encoder_check',
      checks: [
        'SW25 编码器双侧 2.80×1.50mm 大固定槽已填满焊牢，5 信号脚无连锡',
        '【阶段 1 · 冷测】断电万用表测 VCC/RAW/CN1/J3 均无短路，且 SW_PWR 拨 ON/OFF 通断正确',
        '【阶段 2 · 免电池 USB】不接电池插 USB，OLED 亮屏、30 键矩阵、EC11、36 颗 RGB、双击 RSW1 全部通过',
        ...(state.mode !== 'wired' ? [
          '【阶段 3 · 空载测 CN1】保持插 USB 不插电池、SW_PWR 拨 ON，实测 CN1 左(+)右(-) = +3.8~4.2V 正电压',
          '【阶段 4 · 上电池终验】拔 USB 拨 OFF，核对红(+)黑(-)后插电池，拨 ON 纯电池无线开机与电量显示正常',
        ] : [
          '【阶段 3 · 有线双边联调】插 TRRS 线验证左右半边 QMK 通信与全功能正常',
        ]),
      ],
      batches: [
        { label: '🔍 放大顶面 SW25', face: topFace, filter: ['SW25'], zoomTo: { ref: 'SW25', zoom: 2.8 } },
        { label: '🔍 翻背面焊脚', face: smdFace, filter: ['SW25'], zoomTo: { ref: 'SW25', zoom: 2.8 } },
        { label: '整板总览', face: topFace, filter: ['SW25'], zoomTo: null },
      ],
    },
  ];
}

// ---------------------------------------------------------------------------
// Precision Inline Vector Micro-Diagrams
// ---------------------------------------------------------------------------
function renderMicroDiagram(kind) {
  const isR = state.hand === 'R';
  if (kind === 'cut_bridge') {
    return `<svg viewBox="0 0 330 108">
      <rect x="6" y="6" width="318" height="96" rx="6" fill="#181c23" stroke="#ef4444" stroke-opacity="0.5"/>
      <text x="16" y="22" fill="#fca5a5" font-size="10.5" font-weight="700">B.Cu 割线微桥（0.20mm 细铜丝）实操示意图</text>
      <!-- Left: before cut -->
      <rect x="18" y="34" width="126" height="58" rx="5" fill="#12151a" stroke="#2c323e"/>
      <text x="26" y="48" fill="#cbd5e1" font-size="9.5" font-weight="600">出厂默认：中间细铜桥连通</text>
      <rect x="38" y="58" width="26" height="22" rx="2.5" fill="#d2dae4"/>
      <rect x="96" y="58" width="26" height="22" rx="2.5" fill="#d2dae4"/>
      <rect x="64" y="67" width="32" height="4" fill="#d4a84f"/>
      <line x1="80" y1="53" x2="80" y2="85" stroke="#ef4444" stroke-width="1.6" stroke-dasharray="3 2"/>
      <text x="80" y="90" fill="#fca5a5" font-size="8" text-anchor="middle">美工刀尖从此处轻刮</text>

      <!-- Arrow -->
      <text x="155" y="70" fill="#f59e0b" font-size="14" font-weight="700">→</text>

      <!-- Right: after cut -->
      <rect x="176" y="34" width="136" height="58" rx="5" fill="#12151a" stroke="#22c55e" stroke-opacity="0.55"/>
      <text x="184" y="48" fill="#4ade80" font-size="9.5" font-weight="600">割断后：露暗底 · 万用表 OL</text>
      <rect x="196" y="58" width="26" height="22" rx="2.5" fill="#d2dae4"/>
      <rect x="260" y="58" width="26" height="22" rx="2.5" fill="#d2dae4"/>
      <rect x="222" y="67" width="11" height="4" fill="#d4a84f"/>
      <rect x="249" y="67" width="11" height="4" fill="#d4a84f"/>
      <rect x="234" y="61" width="14" height="16" rx="1" fill="#0d1115" stroke="#ef4444" stroke-width="0.8"/>
      <text x="241" y="88" fill="#4ade80" font-size="8" text-anchor="middle">两盘不通 = 成功</text>
    </svg>`;
  }
  if (kind === 'passives') {
    return `<svg viewBox="0 0 330 84">
      <rect x="6" y="6" width="318" height="72" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="16" y="22" fill="#f0c975" font-size="10.5" font-weight="700">0603 / 0805 无极性阻容对照（仅需分清数值）</text>
      <rect x="18" y="34" width="90" height="34" rx="4" fill="#12151a" stroke="#d4a84f"/>
      <text x="63" y="49" fill="#fcd34d" font-size="10" font-weight="700" text-anchor="middle">C_MCU1 (×1)</text>
      <text x="63" y="62" fill="#94a3b8" font-size="8.5" text-anchor="middle">0805 · 10µF 大电容</text>

      <rect x="118" y="34" width="90" height="34" rx="4" fill="#12151a" stroke="#ef4444"/>
      <text x="163" y="49" fill="#fca5a5" font-size="10" font-weight="700" text-anchor="middle">R_LED (×1)</text>
      <text x="163" y="62" fill="#94a3b8" font-size="8.5" text-anchor="middle">0603 · 330Ω (丝印331)</text>

      <rect x="218" y="34" width="96" height="34" rx="4" fill="#12151a" stroke="#38bdf8"/>
      <text x="266" y="49" fill="#7dd3fc" font-size="10" font-weight="700" text-anchor="middle">C_MCU2+RGB (×9)</text>
      <text x="266" y="62" fill="#94a3b8" font-size="8.5" text-anchor="middle">0603 · 100nF (0.1µF)</text>
    </svg>`;
  }
  if (kind === 'diode') {
    return `<svg viewBox="0 0 330 96">
      <rect x="6" y="6" width="318" height="84" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="16" y="22" fill="#f0c975" font-size="10.5" font-weight="700">SOD-123 (1N4148W) 极性对位示意图</text>
      <line x1="90" y1="34" x2="90" y2="76" stroke="#e2e8f0" stroke-width="2.5"/>
      <line x1="96" y1="34" x2="96" y2="76" stroke="#e2e8f0" stroke-width="2.5"/>
      <rect x="104" y="44" width="24" height="22" rx="2" fill="#cbd5e1"/>
      <rect x="196" y="44" width="24" height="22" rx="2" fill="#cbd5e1"/>
      <rect x="122" y="42" width="80" height="26" rx="3" fill="#0f1216" stroke="#64748b" stroke-width="1.2"/>
      <rect x="128" y="43" width="10" height="24" fill="#f1f5f9"/>
      <text x="152" y="59" fill="#94a3b8" font-family="monospace" font-size="11">T4</text>
      <rect x="110" y="50" width="12" height="10" fill="#e2e8f0"/>
      <rect x="202" y="50" width="12" height="10" fill="#e2e8f0"/>
      <circle cx="116" cy="38" r="4" fill="#ef4444"/>
      <text x="18" y="54" fill="#fca5a5" font-size="10" font-weight="700">白丝印双杠 ||</text>
      <text x="18" y="68" fill="#fca5a5" font-size="9.5">阴极 K (色环端)</text>
      <text x="230" y="54" fill="#94a3b8" font-size="10">无色环端</text>
      <text x="230" y="68" fill="#94a3b8" font-size="9.5">阳极 A (接轴座)</text>
    </svg>`;
  }
  if (kind === 'precision') {
    return `<svg viewBox="0 0 330 112">
      <rect x="6" y="6" width="154" height="100" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="14" y="21" fill="#f0c975" font-size="9.8" font-weight="700">${isR ? 'CN1_R' : 'CN1_L'} (1.85mm 超薄座)</text>
      <rect x="34" y="34" width="98" height="40" rx="3" fill="#e2e8f0" stroke="#94a3b8"/>
      <rect x="40" y="56" width="86" height="17" rx="1.5" fill="#1e293b"/>
      <text x="83" y="67.5" fill="#e2e8f0" font-size="8.2" text-anchor="middle">插口朝向板内(-Y)</text>
      <rect x="67" y="26" width="8" height="10" fill="#ef4444"/>
      <rect x="91" y="26" width="8" height="10" fill="#64748b"/>
      <text x="14" y="92" fill="#94a3b8" font-size="9">USB在上俯视：</text>
      <text x="78" y="92" fill="#fca5a5" font-size="9.5" font-weight="700">左 B+(+)</text>
      <text x="122" y="92" fill="#94a3b8" font-size="9.5">右 -</text>

      <rect x="168" y="6" width="156" height="100" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="175" y="21" fill="#f0c975" font-size="9.2" font-weight="700">${isR ? 'SW_PWR_R' : 'SW_PWR_L'} (ALPS SSSS811101)</text>
      <rect x="196" y="38" width="98" height="28" rx="3" fill="#475569" stroke="#cbd5e1"/>
      <rect x="216" y="28" width="18" height="10" rx="1.5" fill="#0f172a" stroke="#f59e0b"/>
      <text x="238" y="36" fill="#fbbf24" font-size="8.5">拨柄朝顶边(+Y)</text>
      <circle cx="224" cy="52" r="4" fill="#0b0d10" stroke="#38bdf8" stroke-width="1.2"/>
      <circle cx="266" cy="52" r="4" fill="#0b0d10" stroke="#38bdf8" stroke-width="1.2"/>
      <rect x="206" y="66" width="7" height="11" fill="#ef4444"/>
      <rect x="226" y="66" width="7" height="11" fill="#f59e0b"/>
      <rect x="268" y="66" width="7" height="11" fill="#64748b"/>
      <text x="176" y="90" fill="#cbd5e1" font-size="8.5">脚1:B_RAW+ · 脚2:BAT+ · 脚3:悬空NC</text>
      <text x="176" y="101" fill="#7dd3fc" font-size="8.5">蓝圈=双 Φ0.9mm 定位柱先入孔再焊</text>
    </svg>`;
  }
  if (kind === 'led_underglow' || kind === 'led_perkey') {
    const isUnder = kind === 'led_underglow';
    return `<svg viewBox="0 0 330 132">
      <rect x="6" y="6" width="154" height="120" rx="6" fill="#181c23" stroke="${isUnder ? '#fbbf24' : '#38bdf8'}" stroke-opacity="0.55"/>
      <text x="14" y="21" fill="${isUnder ? '#fbbf24' : '#7dd3fc'}" font-size="10" font-weight="700">${isUnder ? '底灯剖面：透镜朝上(向你)' : '轴灯剖面：透镜朝下进窗'}</text>
      <rect x="16" y="62" width="44" height="16" fill="#27303c" stroke="#64748b"/>
      <rect x="104" y="62" width="44" height="16" fill="#27303c" stroke="#64748b"/>
      <text x="18" y="73" fill="#94a3b8" font-size="8">PCB</text>
      <rect x="44" y="59" width="16" height="3" fill="#cbd5e1"/>
      <rect x="104" y="59" width="16" height="3" fill="#cbd5e1"/>
      ${isUnder ? `
        <rect x="63" y="56" width="38" height="20" rx="2" fill="#1e293b" stroke="#94a3b8"/>
        <rect x="67" y="44" width="30" height="13" rx="2" fill="#fef08a" stroke="#f59e0b"/>
        <polyline points="48,59 63,59 63,64" fill="none" stroke="#cbd5e1" stroke-width="2"/>
        <polyline points="116,59 101,59 101,64" fill="none" stroke="#cbd5e1" stroke-width="2"/>
        <text x="36" y="37" fill="#fde047" font-size="9">▲ 发光透镜朝向自己</text>
        <text x="18" y="108" fill="#94a3b8" font-size="8.5">黑背嵌入开窗 · 顶面 0mm 凸出</text>
      ` : `
        <rect x="14" y="80" width="136" height="8" rx="2" fill="#1e3a5f"/>
        <text x="20" y="102" fill="#7dd3fc" font-size="8.5">硅胶垫托平 (顶面严格 0mm)</text>
        <rect x="63" y="56" width="38" height="10" rx="1.5" fill="#1e293b" stroke="#94a3b8"/>
        <rect x="67" y="66" width="30" height="12" rx="1.5" fill="#fef08a" stroke="#f59e0b"/>
        <polyline points="48,59 63,59 63,63" fill="none" stroke="#cbd5e1" stroke-width="2"/>
        <polyline points="116,59 101,59 101,63" fill="none" stroke="#cbd5e1" stroke-width="2"/>
        <text x="44" y="45" fill="#cbd5e1" font-size="9">背面平壳朝向自己</text>
        <text x="30" y="117" fill="#fde047" font-size="8.5">▼ 透镜朝下透光至键帽</text>
      `}
      <rect x="168" y="6" width="156" height="120" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="176" y="21" fill="#f0c975" font-size="10" font-weight="700">${isUnder ? '底灯/D37 脚位(透镜朝你)' : '轴灯脚位(背壳朝你)'}</text>
      <rect x="210" y="38" width="68" height="48" rx="5" fill="#0b0d10" stroke="#475569" stroke-dasharray="3 2"/>
      ${isUnder ? `
        <rect x="182" y="42" width="22" height="14" rx="2" fill="#ef4444"/>
        <polygon points="179,38 187,38 179,46" fill="#fca5a5"/>
        <rect x="182" y="68" width="22" height="14" rx="2" fill="#cbd5e1"/>
        <rect x="284" y="42" width="22" height="14" rx="2" fill="#cbd5e1"/>
        <rect x="284" y="68" width="22" height="14" rx="2" fill="#cbd5e1"/>
        <text x="183" y="52" fill="#fff" font-size="8" font-weight="700">GND</text>
        <text x="185" y="78" fill="#111" font-size="8" font-weight="700">DIN</text>
        <text x="285" y="52" fill="#111" font-size="7.5" font-weight="700">DOUT</text>
        <text x="287" y="78" fill="#111" font-size="8" font-weight="700">VCC</text>
      ` : `
        <rect x="182" y="68" width="22" height="14" rx="2" fill="#ef4444"/>
        <polygon points="179,86 187,86 179,78" fill="#fca5a5"/>
        <rect x="182" y="42" width="22" height="14" rx="2" fill="#cbd5e1"/>
        <rect x="284" y="68" width="22" height="14" rx="2" fill="#cbd5e1"/>
        <rect x="284" y="42" width="22" height="14" rx="2" fill="#cbd5e1"/>
        <text x="183" y="78" fill="#fff" font-size="8" font-weight="700">GND</text>
        <text x="185" y="52" fill="#111" font-size="8" font-weight="700">DIN</text>
        <text x="285" y="78" fill="#111" font-size="7.5" font-weight="700">DOUT</text>
        <text x="287" y="52" fill="#111" font-size="8" font-weight="700">VCC</text>
      `}
      <text x="176" y="104" fill="#fca5a5" font-size="8.5">红角(斜切缺角脚)=GND 对丝印◢</text>
      <text x="176" y="118" fill="#94a3b8" font-size="8.5">${isUnder ? '逆时针: GND→DIN→VCC→DOUT' : '顺时针: GND→DIN→VCC→DOUT'}</text>
    </svg>
    <div class="rgb-preview-card" onclick="openRgbModal(state.hand)" title="点击放大查看 3D 真实渲染灯链顺序图">
      <img src="${RGB_CHAIN_IMG[state.hand]}" alt="RGB 灯链顺序真实渲染图"/>
      <div class="rgb-preview-cap"><span>${state.hand === 'R' ? '右手 R-TOP' : '左手 L-TOP'} 36 颗灯链实景渲染 (0→35)</span><strong>🔍 点击大图 / 双半对照</strong></div>
    </div>`;
  }
  if (kind === 'hotswap') {
    return `<svg viewBox="0 0 330 92">
      <rect x="6" y="6" width="318" height="80" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="16" y="22" fill="#f0c975" font-size="10.5" font-weight="700">凯华热插拔座：压实贴板 + 满焊防脱盘</text>
      <rect x="38" y="44" width="36" height="22" rx="3" fill="#cbd5e1"/>
      <path d="M56 55 Q76 30 122 38 Q164 44 192 38 Q236 30 256 55 Q236 72 192 66 Q154 60 122 66 Q76 72 56 55 Z" fill="#11151b" stroke="#64748b" stroke-width="1.3"/>
      <circle cx="100" cy="52" r="8.5" fill="#0b0d10" stroke="#94a3b8"/>
      <circle cx="214" cy="50" r="8.5" fill="#0b0d10" stroke="#94a3b8"/>
      <rect x="240" y="42" width="36" height="22" rx="3" fill="#cbd5e1"/>
      <text x="118" y="55" fill="#fbbf24" font-size="9.5" font-weight="600">按紧黑壳贴平再焊！</text>
      <text x="20" y="79" fill="#94a3b8" font-size="9">双翼片满焊加固 · 切勿让锡流进两侧圆洞弹片内</text>
    </svg>`;
  }
  if (kind === 'jumpers') {
    return `<svg viewBox="0 0 330 100">
      <rect x="6" y="6" width="318" height="88" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="16" y="22" fill="#f0c975" font-size="10.5" font-weight="700">${isR ? '右手顶面(F.Cu)只短接 JP1–JP4' : '左手顶面(B.Cu)只短接 JP5–JP8'} · 严禁双面短接!</text>
      ${[0, 1, 2, 3].map(i => {
        const x = 34 + i * 66;
        const lbl = isR ? `JP${4 - i}` : `JP${5 + i}`;
        const sig = ['SDA', 'SCL', 'VCC', 'GND'][i];
        return `
          <rect x="${x}" y="34" width="28" height="14" rx="3" fill="#d2dae4"/>
          <rect x="${x}" y="52" width="28" height="14" rx="3" fill="#d2dae4"/>
          <ellipse cx="${x + 14}" cy="50" rx="11" ry="11" fill="#f59e0b" opacity="0.82"/>
          <text x="${x + 4}" y="79" fill="#f0c975" font-family="monospace" font-size="9.5" font-weight="700">${lbl}</text>
          <text x="${x + 4}" y="89" fill="#94a3b8" font-family="monospace" font-size="8.5">${sig}</text>
        `;
      }).join('')}
      <text x="312" y="52" fill="#fca5a5" font-size="9" text-anchor="end">背面4组</text>
      <text x="312" y="64" fill="#fca5a5" font-size="9" text-anchor="end">保持断开</text>
    </svg>`;
  }
  if (kind === 'headers') {
    return `<svg viewBox="0 0 330 126">
      <rect x="6" y="6" width="156" height="114" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="14" y="20" fill="#f0c975" font-size="9.5" font-weight="700">U1 错位双排 (${isR ? '右手插B组' : '左手插A组'})</text>
      ${[0, 1, 2, 3, 4].map(i => {
        const y = 32 + i * 13.5;
        const aColor = !isR ? '#f59e0b' : '#475569';
        const bColor = isR ? '#f59e0b' : '#475569';
        return `
          <circle cx="34" cy="${y}" r="3.4" fill="none" stroke="${aColor}" stroke-width="1.8"/>
          <circle cx="46" cy="${y + 4.5}" r="3.4" fill="none" stroke="${bColor}" stroke-width="1.8"/>
          <circle cx="114" cy="${y}" r="3.4" fill="none" stroke="${aColor}" stroke-width="1.8"/>
          <circle cx="126" cy="${y + 4.5}" r="3.4" fill="none" stroke="${bColor}" stroke-width="1.8"/>
        `;
      }).join('')}
      <text x="14" y="111" fill="#fbbf24" font-size="8.5">高亮圈=本半手插孔(主控芯片朝下)</text>

      <rect x="168" y="6" width="156" height="114" rx="6" fill="#181c23" stroke="#2c323e"/>
      <text x="176" y="20" fill="#7dd3fc" font-size="9.5" font-weight="700">J3 屏幕排母(俯视屏正面)</text>
      ${['SDA', 'SCL', 'VCC', 'GND', 'CS'].map((lbl, idx) => {
        const x = 186 + idx * 27;
        const isCS = idx === 4;
        return `
          <circle cx="${x}" cy="52" r="6.5" fill="${isCS ? '#1e3a5f' : '#2a2417'}" stroke="${isCS ? '#38bdf8' : '#e5c06b'}" stroke-width="1.6"/>
          <text x="${x}" y="72" fill="${isCS ? '#7dd3fc' : '#e2e8f0'}" font-family="monospace" font-size="8.5" text-anchor="middle">${lbl}</text>
        `;
      }).join('')}
      <rect x="176" y="81" width="110" height="12" rx="2" fill="rgba(212,168,79,0.22)"/>
      <text x="231" y="90" fill="#f0c975" font-size="8" text-anchor="middle">4P OLED 焊左 4 孔 (SDA..GND)</text>
      <text x="176" y="110" fill="#7dd3fc" font-size="8">5P nice!view 焊全 5 孔 · 限高≤7.7mm</text>
    </svg>`;
  }
  return `<svg viewBox="0 0 330 98">
    <rect x="6" y="6" width="318" height="86" rx="6" fill="#181c23" stroke="#22c55e" stroke-opacity="0.5"/>
    <text x="16" y="22" fill="#4ade80" font-size="10" font-weight="700">免电池优先 · 上电验收 4 步安全门禁（先纯USB测完再上电池！）</text>
    <g font-size="9.2" font-family="sans-serif">
      <rect x="16" y="34" width="68" height="44" rx="5" fill="#13171d" stroke="#ef4444"/>
      <text x="50" y="51" fill="#fca5a5" text-anchor="middle" font-weight="700">1. 断电冷测</text>
      <text x="50" y="67" fill="#94a3b8" font-size="7.8" text-anchor="middle">防短路+开关</text>

      <rect x="92" y="34" width="68" height="44" rx="5" fill="#13171d" stroke="#38bdf8"/>
      <text x="126" y="51" fill="#7dd3fc" text-anchor="middle" font-weight="700">2. 免电池USB</text>
      <text x="126" y="67" fill="#94a3b8" font-size="7.8" text-anchor="middle">屏/键/灯/蓝牙</text>

      <rect x="168" y="34" width="68" height="44" rx="5" fill="#13171d" stroke="#f59e0b"/>
      <text x="202" y="51" fill="#fcd34d" text-anchor="middle" font-weight="700">3. 空载测CN1</text>
      <text x="202" y="67" fill="#94a3b8" font-size="7.8" text-anchor="middle">ON=+4V极性</text>

      <rect x="244" y="34" width="68" height="44" rx="5" fill="#13171d" stroke="#22c55e"/>
      <text x="278" y="51" fill="#4ade80" text-anchor="middle" font-weight="700">4. 上电池</text>
      <text x="278" y="67" fill="#94a3b8" font-size="7.8" text-anchor="middle">OFF插→ON验</text>
    </g>
  </svg>
  <div class="rgb-preview-card" onclick="openRgbModal('BOTH')" title="点击查看左右手 36 颗灯链顺序真实渲染图">
    <img src="${RGB_CHAIN_IMG[state.hand]}" alt="RGB 灯链顺序真实渲染图"/>
    <div class="rgb-preview-cap"><span>通电验灯排错对照（${state.hand === 'R' ? '右手 R-TOP' : '左手 L-TOP'} 0→35）</span><strong>🔍 点开左右双半大图</strong></div>
  </div>`;
}

// ---------------------------------------------------------------------------
// Coordinate Mapping & Real-PCB SVG Rendering
// ---------------------------------------------------------------------------
function toViewXY(xCad, yCad, face) {
  const vx = face === 'F.Cu' ? xCad : (PCB.width_mm - xCad);
  const vy = PCB.height_mm - yCad;
  return [vx, vy];
}

function getActiveStepRefs(step) {
  let refs = step.refs.filter(r => {
    const c = compByRef[r];
    if (!c) return false;
    if (step.id === 'prep') return true;
    return isComponentPopulated(c, state.hand, state.mode);
  });
  if (step.batches && step.batches[state.batchIdx] && step.batches[state.batchIdx].filter) {
    const allow = new Set(step.batches[state.batchIdx].filter);
    refs = refs.filter(r => allow.has(r));
  }
  return refs;
}

// ---------------------------------------------------------------------------
// Realistic Physical Soldered Component Renderer (Appears as Steps Are Done!)
// ---------------------------------------------------------------------------
function renderSolderedPhysical(c, face, smdFace, topFace, doneMap) {
  const populated = isComponentPopulated(c, state.hand, state.mode);
  if (!populated) return '';

  const onSmdFace = (face === smdFace);
  const onTopFace = (face === topFace);
  const facePads = c.pads.filter(p => p.t !== 'np_thru_hole' && (p.l === 'Multi' || p.l === face));
  const findPad = (num) => facePads.find(p => p.n === String(num));

  const solderDot = (x, y, rx, ry) =>
    `<ellipse cx="${x.toFixed(2)}" cy="${y.toFixed(2)}" rx="${rx.toFixed(2)}" ry="${ry.toFixed(2)}" fill="url(#solderGrad)" stroke="#475569" stroke-width="0.14"/>`;

  // 1. Passives (0603 / 0805 Capacitors & Resistors)
  if (['decoupling_mcu', 'decoupling_rgb', 'led_damping', 'ec11_rc_debounce', 'split_hand', 'i2c_pullup'].includes(c.cat)) {
    if (!doneMap['passives'] || !onSmdFace) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const dist = Math.hypot(x2 - x1, y2 - y1) || 1.5;
    const ang = Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI;
    const is0805 = c.ref === 'C_MCU1';
    const isCap = c.ref.startsWith('C');
    const bw = is0805 ? 2.15 : 1.65;
    const bh = is0805 ? 1.32 : 0.88;
    const capW = is0805 ? 0.44 : 0.34;
    const resCode = c.ref === 'R_LED' ? '331' : (c.ref.startsWith('R1') || c.ref.startsWith('R2') ? '472' : '103');
    return `<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)" pointer-events="none">
      <rect x="${(-dist / 2 - 0.35).toFixed(2)}" y="${(-bh / 2 - 0.14).toFixed(2)}" width="${(dist + 0.7).toFixed(2)}" height="${(bh + 0.28).toFixed(2)}" rx="0.25" fill="url(#solderGrad)" opacity="0.72"/>
      <rect x="${(-bw / 2).toFixed(2)}" y="${(-bh / 2).toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.16" fill="${isCap ? 'url(#mlccGrad)' : '#1c2028'}" stroke="#0f172a" stroke-width="0.12"/>
      <rect x="${(-bw / 2).toFixed(2)}" y="${(-bh / 2).toFixed(2)}" width="${capW.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.12" fill="url(#metalGrad)"/>
      <rect x="${(bw / 2 - capW).toFixed(2)}" y="${(-bh / 2).toFixed(2)}" width="${capW.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.12" fill="url(#metalGrad)"/>
      ${!isCap ? `<text x="0" y="0.24" fill="#e2e8f0" font-family="monospace" font-size="0.62" text-anchor="middle" font-weight="700">${resCode}</text>` : ''}
    </g>`;
  }

  // 2. 1N4148W SOD-123 Diodes (with exact silver cathode band on Pin 1!)
  if (c.cat === 'matrix_diode') {
    if (!doneMap['diodes'] || !onSmdFace) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const dist = Math.hypot(x2 - x1, y2 - y1) || 3.3;
    const ang = Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI;
    // Pin 1 (Cathode) is at (-dist/2, 0), Pin 2 (Anode) is at (+dist/2, 0)
    return `<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)" pointer-events="none">
      <rect x="${(-dist / 2 - 0.35).toFixed(2)}" y="-0.55" width="1.05" height="1.10" rx="0.22" fill="url(#solderGrad)"/>
      <rect x="${(dist / 2 - 0.70).toFixed(2)}" y="-0.55" width="1.05" height="1.10" rx="0.22" fill="url(#solderGrad)"/>
      <rect x="${(-dist / 2 - 0.05).toFixed(2)}" y="-0.34" width="${(dist + 0.1).toFixed(2)}" height="0.68" rx="0.12" fill="#cbd5e1"/>
      <rect x="-1.38" y="-0.82" width="2.76" height="1.64" rx="0.25" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.12"/>
      <!-- Cathode silver stripe near Pin 1 (-X) -->
      <rect x="-1.16" y="-0.74" width="0.46" height="1.48" rx="0.08" fill="#e2e8f0" opacity="0.92"/>
      <rect x="-0.55" y="-0.45" width="1.65" height="0.22" rx="0.08" fill="#ffffff" opacity="0.12"/>
    </g>`;
  }

  // 3. Precision Functional SMD (CN1, ALPS SW_PWR, RSW1, U_ESD, PAD_B+/B-)
  if (c.cat === 'battery_connector') {
    if (!doneMap['precision_smd'] || !onSmdFace) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    // Cavity opens toward -Y_cad (+Y_view = downward toward battery bay)
    return `<g transform="translate(${vx.toFixed(2)} ${vy.toFixed(2)})" filter="url(#compShadow)" pointer-events="none">
      <rect x="-3.95" y="1.0" width="1.65" height="3.1" rx="0.25" fill="url(#solderGrad)"/>
      <rect x="2.30" y="1.0" width="1.65" height="3.1" rx="0.25" fill="url(#solderGrad)"/>
      <rect x="-1.15" y="-3.35" width="0.85" height="1.5" rx="0.18" fill="url(#solderGrad)"/>
      <rect x="0.30" y="-3.35" width="0.85" height="1.5" rx="0.18" fill="url(#solderGrad)"/>
      <rect x="-3.25" y="-2.45" width="6.50" height="5.45" rx="0.45" fill="#eee8da" stroke="#a8a29e" stroke-width="0.2"/>
      <rect x="-2.15" y="0.65" width="4.30" height="2.35" rx="0.22" fill="#292524"/>
      <rect x="-0.85" y="1.05" width="0.42" height="1.55" fill="#fbbf24"/>
      <rect x="0.43" y="1.05" width="0.42" height="1.55" fill="#fbbf24"/>
      <text x="0" y="-0.6" fill="#57534e" font-family="monospace" font-size="1.15" text-anchor="middle" font-weight="700">1.25</text>
    </g>`;
  }

  if (c.cat === 'power_switch') {
    if (!doneMap['precision_smd'] || !onSmdFace) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    const sigPads = [findPad('1'), findPad('2'), findPad('3')].filter(Boolean);
    const sigSolder = sigPads.map(p => {
      const [px, py] = toViewXY(p.x, p.y, face);
      return `<rect x="${(px - 0.34).toFixed(2)}" y="${(py - 0.78).toFixed(2)}" width="0.68" height="1.56" rx="0.16" fill="url(#solderGrad)"/>`;
    }).join('');
    // ALPS SSSS811101: 6.7x2.6mm brushed stainless shell, knob protrudes -Y_view (toward top USB-C edge!)
    return `<g pointer-events="none">${sigSolder}<g transform="translate(${vx.toFixed(2)} ${vy.toFixed(2)})" filter="url(#compShadow)">
      <!-- 4 corner ground tabs -->
      <rect x="-4.15" y="-2.05" width="1.1" height="0.72" rx="0.15" fill="url(#solderGrad)"/>
      <rect x="3.05" y="-2.05" width="1.1" height="0.72" rx="0.15" fill="url(#solderGrad)"/>
      <rect x="-4.15" y="0.25" width="1.1" height="0.72" rx="0.15" fill="url(#solderGrad)"/>
      <rect x="3.05" y="0.25" width="1.1" height="0.72" rx="0.15" fill="url(#solderGrad)"/>
      <!-- Black slide actuator protruding toward top edge (-Y_view) -->
      <rect x="-1.45" y="-3.35" width="1.45" height="1.65" rx="0.22" fill="#18181b" stroke="#52525b" stroke-width="0.18"/>
      <!-- Stainless steel switch body -->
      <rect x="-3.35" y="-1.85" width="6.70" height="2.65" rx="0.28" fill="url(#metalGrad)" stroke="#475569" stroke-width="0.2"/>
      <circle cx="-1.5" cy="-0.55" r="0.35" fill="#64748b"/>
      <circle cx="1.5" cy="-0.55" r="0.35" fill="#64748b"/>
      <text x="0" y="-0.18" fill="#1e293b" font-family="monospace" font-size="1.05" text-anchor="middle" font-weight="700">ALPS</text>
    </g></g>`;
  }

  if (c.cat === 'battery_wire_pad') {
    // Only draw the ultra-clean underside jumper wire from PAD_BPLUS -> U1 Pin 24 (RAW) once Step 08 (tht_headers) is done!
    if (c.ref !== 'PAD_BPLUS' || !doneMap['tht_headers'] || !onSmdFace || state.mode === 'wired') return '';
    const u1 = compByRef['U1'];
    if (!u1) return '';
    const targetPrefix = state.hand === 'R' ? 'set_B' : 'set_A';
    const rawPad = u1.pads.find(p => p.n === '24' && p.s && p.s.startsWith(targetPrefix));
    if (!rawPad) return '';
    const [bx, by] = toViewXY(c.x, c.y, face);
    const [rx, ry] = toViewXY(rawPad.x, rawPad.y, face);
    const mx = (bx + rx) / 2;
    const ctrlY = Math.min(by, ry) - (state.hand === 'R' ? 0.6 : 1.1);
    return `<g filter="url(#compShadow)" pointer-events="none">
      <path d="M${bx.toFixed(2)},${by.toFixed(2)} Q${mx.toFixed(2)},${ctrlY.toFixed(2)} ${rx.toFixed(2)},${ry.toFixed(2)}" fill="none" stroke="#dc2626" stroke-width="1.05" stroke-linecap="round"/>
      <path d="M${bx.toFixed(2)},${by.toFixed(2)} Q${mx.toFixed(2)},${ctrlY.toFixed(2)} ${rx.toFixed(2)},${ry.toFixed(2)}" fill="none" stroke="#fca5a5" stroke-width="0.28" stroke-linecap="round"/>
      ${solderDot(bx, by, 1.05, 1.05)}
      ${solderDot(rx, ry, 0.92, 0.92)}
    </g>`;
  }

  if (c.cat === 'reset_switch') {
    if (!doneMap['precision_smd'] || !onSmdFace) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    return `<g transform="translate(${vx.toFixed(2)} ${vy.toFixed(2)})" filter="url(#compShadow)" pointer-events="none">
      <rect x="-0.95" y="-2.75" width="1.90" height="1.05" rx="0.2" fill="url(#solderGrad)"/>
      <rect x="-0.95" y="1.70" width="1.90" height="1.05" rx="0.2" fill="url(#solderGrad)"/>
      <rect x="-1.50" y="-1.95" width="3.00" height="3.90" rx="0.35" fill="#e2e8f0" stroke="#64748b" stroke-width="0.2"/>
      <rect x="-1.15" y="-1.55" width="2.30" height="3.10" rx="0.22" fill="url(#metalGrad)"/>
      <circle cx="0" cy="0" r="0.88" fill="#1e293b" stroke="#f8fafc" stroke-width="0.16"/>
    </g>`;
  }

  if (c.cat === 'esd_protection') {
    if (!doneMap['precision_smd'] || !onSmdFace) return '';
    const [vx, vy] = toViewXY(c.x, c.y, face);
    const p1 = findPad('1');
    const [p1x, p1y] = p1 ? toViewXY(p1.x, p1.y, face) : [vx - 0.9, vy + 1.0];
    return `<g filter="url(#compShadow)" pointer-events="none">
      ${facePads.map(p => {
        const [px, py] = toViewXY(p.x, p.y, face);
        return `<rect x="${(px - 0.32).toFixed(2)}" y="${(py - 0.52).toFixed(2)}" width="0.64" height="1.04" rx="0.12" fill="url(#solderGrad)"/>`;
      }).join('')}
      <rect x="${(vx - 1.50).toFixed(2)}" y="${(vy - 0.90).toFixed(2)}" width="3.00" height="1.80" rx="0.22" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.14"/>
      <circle cx="${(vx + (p1x > vx ? 0.95 : -0.95)).toFixed(2)}" cy="${(vy + (p1y > vy ? 0.45 : -0.45)).toFixed(2)}" r="0.26" fill="#f8fafc"/>
    </g>`;
  }

  // 4. SK6812MINI-E Underglow (lens UP on smdFace) & Per-Key LEDs (lens DOWN on smdFace, visible from topFace!)
  if (c.cat === 'underglow_led' || c.cat === 'switch_and_perkey_led') {
    let out = '';
    const isPerKey = c.cat === 'switch_and_perkey_led';
    const ledDone = isPerKey ? !!doneMap['perkey_led'] : !!doneMap['underglow'];

    if (ledDone) {
      const lp = [1, 2, 3, 4].map(n => c.pads.find(p => p.n === String(n) && p.l === smdFace)).filter(Boolean);
      if (lp.length === 4) {
        const vpts = lp.map(p => toViewXY(p.x, p.y, face));
        const mx = (vpts[0][0] + vpts[1][0] + vpts[2][0] + vpts[3][0]) / 4;
        const my = (vpts[0][1] + vpts[1][1] + vpts[2][1] + vpts[3][1]) / 4;
        const leftMidX = (vpts[1][0] + vpts[2][0]) / 2, leftMidY = (vpts[1][1] + vpts[2][1]) / 2;
        const rightMidX = (vpts[0][0] + vpts[3][0]) / 2, rightMidY = (vpts[0][1] + vpts[3][1]) / 2;
        const ang = Math.atan2(rightMidY - leftMidY, rightMidX - leftMidX) * 180 / Math.PI;
        const gndPt = vpts[1]; // pad 2 = GND

        if (onSmdFace) {
          // Soldered legs + body (Underglow = glowing lens up; Per-key = flat white back up)
          out += `<g pointer-events="none">`;
          for (let i = 0; i < 4; i++) {
            out += solderDot(vpts[i][0], vpts[i][1], 0.65, 0.48);
          }
          out += `<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)">
            <rect x="-1.75" y="-1.42" width="3.50" height="2.84" rx="0.28" fill="${isPerKey ? '#e5e7eb' : '#f8fafc'}" stroke="#64748b" stroke-width="0.18"/>
            ${isPerKey
              ? `<rect x="-1.25" y="-0.95" width="2.50" height="1.90" rx="0.18" fill="#d1d5db" stroke="#9ca3af" stroke-width="0.12"/>
                 <circle cx="0" cy="0" r="0.32" fill="#94a3b8"/>`
              : `<rect x="-1.32" y="-1.02" width="2.64" height="2.04" rx="0.35" fill="#fefce8" stroke="#cbd5e1" stroke-width="0.16"/>
                 <circle cx="0" cy="0" r="0.72" fill="#38bdf8" opacity="0.35"/>
                 <circle cx="0" cy="0" r="0.36" fill="#fde047"/>`
            }
          </g>
          <!-- GND 45-deg chamfer notch mark at exact Pad 2 corner -->
          <circle cx="${(mx + (gndPt[0] - mx) * 0.62).toFixed(2)}" cy="${(my + (gndPt[1] - my) * 0.62).toFixed(2)}" r="0.34" fill="#ef4444" opacity="0.88"/>
          </g>`;
        } else if (onTopFace) {
          // Viewed through cutout window from TOP face!
          out += `<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" pointer-events="none">
            ${isPerKey
              ? `<rect x="-1.58" y="-1.32" width="3.16" height="2.64" rx="0.32" fill="#f8fafc" stroke="#94a3b8" stroke-width="0.16"/>
                 <rect x="-1.15" y="-0.92" width="2.30" height="1.84" rx="0.28" fill="#fef9c3"/>
                 <circle cx="0" cy="0" r="0.65" fill="#38bdf8" opacity="0.32"/>
                 <circle cx="0" cy="0" r="0.32" fill="#f59e0b"/>`
              : `<rect x="-1.58" y="-1.32" width="3.16" height="2.64" rx="0.28" fill="#27272a" stroke="#52525b" stroke-width="0.15"/>`
            }
          </g>`;
        }
      }
    }

    // 5. Kailh 5-Pin Hotswap Socket (Step 06, on smdFace)
    if (isPerKey && doneMap['hotswap'] && onSmdFace) {
      const p5 = findPad('5'), p6 = findPad('6');
      if (p5 && p6) {
        const [x5, y5] = toViewXY(p5.x, p5.y, face);
        const [x6, y6] = toViewXY(p6.x, p6.y, face);
        const mx = (x5 + x6) / 2, my = (y5 + y6) / 2;
        const dist = Math.hypot(x6 - x5, y6 - y5) || 12.95;
        const ang = Math.atan2(y6 - y5, x6 - x5) * 180 / Math.PI;
        const half = dist / 2;
        out += `<g transform="translate(${mx.toFixed(2)} ${my.toFixed(2)}) rotate(${ang.toFixed(1)})" filter="url(#compShadow)" pointer-events="none">
          <!-- Soldered silver metal wings on Pad 5 & Pad 6 -->
          <rect x="${(-half - 1.15).toFixed(2)}" y="-1.05" width="2.35" height="2.10" rx="0.32" fill="url(#solderGrad)" stroke="#475569" stroke-width="0.16"/>
          <rect x="${(half - 1.20).toFixed(2)}" y="-1.05" width="2.35" height="2.10" rx="0.32" fill="url(#solderGrad)" stroke="#475569" stroke-width="0.16"/>
          <!-- Iconic matte-black Kailh hotswap socket body -->
          <path d="M${(-half + 0.7).toFixed(2)},-2.15 L${(-half + 4.4).toFixed(2)},-2.15 L${(-half + 5.6).toFixed(2)},-1.45 L${(half - 5.6).toFixed(2)},-1.45 L${(half - 4.4).toFixed(2)},-2.15 L${(half - 0.7).toFixed(2)},-2.15 Q${(half - 0.1).toFixed(2)},-2.15 ${(half - 0.1).toFixed(2)},-1.45 L${(half - 0.1).toFixed(2)},1.45 Q${(half - 0.1).toFixed(2)},2.15 ${(half - 0.7).toFixed(2)},2.15 L${(half - 4.4).toFixed(2)},2.15 L${(half - 5.6).toFixed(2)},1.45 L${(-half + 5.6).toFixed(2)},1.45 L${(-half + 4.4).toFixed(2)},2.15 L${(-half + 0.7).toFixed(2)},2.15 Q${(-half + 0.1).toFixed(2)},2.15 ${(-half + 0.1).toFixed(2)},1.45 L${(-half + 0.1).toFixed(2)},-1.45 Q${(-half + 0.1).toFixed(2)},-2.15 ${(-half + 0.7).toFixed(2)},-2.15 Z" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.18"/>
          <!-- Pin socket barrels + brass spring contact glint -->
          <circle cx="${(-half + 2.75).toFixed(2)}" cy="0" r="1.15" fill="#0b0e13" stroke="#52525b" stroke-width="0.16"/>
          <circle cx="${(half - 2.75).toFixed(2)}" cy="0" r="1.15" fill="#0b0e13" stroke="#52525b" stroke-width="0.16"/>
          <rect x="${(-half + 2.35).toFixed(2)}" y="-0.38" width="0.80" height="0.76" rx="0.15" fill="#d97706" opacity="0.85"/>
          <rect x="${(half - 3.15).toFixed(2)}" y="-0.38" width="0.80" height="0.76" rx="0.15" fill="#d97706" opacity="0.85"/>
        </g>`;
      }
    }
    return out;
  }

  // 6. Solder Jumpers: JP1..4 / JP5..8 (Step 07 topFace) & JP_CS_SEL (Step 07 smdFace) & W1 cut (Step 00)
  if (c.cat === 'solder_jumper_oled') {
    if (!doneMap['jumpers_top'] || !onTopFace) return '';
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const h = Math.hypot(x2 - x1, y2 - y1) + 0.85;
    return `<g filter="url(#compShadow)" pointer-events="none">
      <rect x="${(mx - 0.56).toFixed(2)}" y="${(my - h / 2).toFixed(2)}" width="1.12" height="${h.toFixed(2)}" rx="0.52" fill="url(#solderGrad)" stroke="#38bdf8" stroke-width="0.16"/>
    </g>`;
  }

  if (c.ref === 'JP_CS_SEL' && doneMap['jumpers_top'] && onSmdFace && state.mode !== 'wired') {
    const p1 = findPad('1'), p2 = findPad('2');
    if (!p1 || !p2) return '';
    const [x1, y1] = toViewXY(p1.x, p1.y, face);
    const [x2, y2] = toViewXY(p2.x, p2.y, face);
    const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const w = Math.hypot(x2 - x1, y2 - y1) + 0.8;
    return `<g filter="url(#compShadow)" pointer-events="none">
      <rect x="${(mx - w / 2).toFixed(2)}" y="${(my - 0.58).toFixed(2)}" width="${w.toFixed(2)}" height="1.16" rx="0.5" fill="url(#solderGrad)" stroke="#38bdf8" stroke-width="0.16"/>
    </g>`;
  }

  if (c.ref === 'W1' && doneMap['prep'] && face === 'B.Cu' && state.mode === 'wireless') {
    const p1 = findPad('1'), p2 = findPad('2');
    if (p1 && p2) {
      const [x1, y1] = toViewXY(p1.x, p1.y, face);
      const [x2, y2] = toViewXY(p2.x, p2.y, face);
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
      return `<g pointer-events="none">
        <rect x="${(mx - 0.25).toFixed(2)}" y="${(my - 0.72).toFixed(2)}" width="0.50" height="1.44" rx="0.1" fill="#090c10" stroke="#ef4444" stroke-width="0.16"/>
      </g>`;
    }
  }

  // 7. THT Headers & Jack (Step 08): U1 2x12P Headers, J3 5P/4P Header, J2 TRRS
  if (c.cat === 'controller' && doneMap['tht_headers']) {
    const targetPrefix = state.hand === 'R' ? 'set_B' : 'set_A';
    const targetPads = c.pads.filter(p => p.s && p.s.startsWith(targetPrefix));
    if (!targetPads.length) return '';
    const vpts = targetPads.map(p => toViewXY(p.x, p.y, face));
    const xs = vpts.map(v => v[0]), ys = vpts.map(v => v[1]);
    const minX = Math.min(...xs), maxX = Math.max(...xs);
    const minY = Math.min(...ys), maxY = Math.max(...ys);

    if (onSmdFace) {
      // Back side: 24 shiny soldered through-hole pins
      return `<g pointer-events="none">${vpts.map(([px, py]) =>
        solderDot(px, py, 0.72, 0.72) + `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.22" fill="#f8fafc"/>`
      ).join('')}</g>`;
    }

    // Top side: two matte-black 1x12P female headers (+ installed ProMicro nRF52840 once Step 09 final is done!)
    let out = `<g filter="url(#compShadow)" pointer-events="none">
      <rect x="${(minX - 1.27).toFixed(2)}" y="${(minY - 1.27).toFixed(2)}" width="2.54" height="${(maxY - minY + 2.54).toFixed(2)}" rx="0.3" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.2"/>
      <rect x="${(maxX - 1.27).toFixed(2)}" y="${(minY - 1.27).toFixed(2)}" width="2.54" height="${(maxY - minY + 2.54).toFixed(2)}" rx="0.3" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.2"/>
      ${vpts.map(([px, py]) => `<rect x="${(px - 0.42).toFixed(2)}" y="${(py - 0.42).toFixed(2)}" width="0.84" height="0.84" fill="#090b0f" stroke="#52525b" stroke-width="0.1"/>`).join('')}
    </g>`;

    if (doneMap['encoder_final']) {
      // Installed ProMicro nRF52840 (chip face-down, silver Type-C port flush at top edge!)
      const cxm = (minX + maxX) / 2, cym = (minY + maxY) / 2;
      const mw = (maxX - minX) + 2.75, mh = (maxY - minY) + 5.2;
      out += `<g opacity="0.86" filter="url(#compShadow)" pointer-events="none">
        <rect x="${(cxm - mw / 2).toFixed(2)}" y="${(cym - mh / 2).toFixed(2)}" width="${mw.toFixed(2)}" height="${mh.toFixed(2)}" rx="0.7" fill="url(#mcuPcbGrad)" stroke="#38bdf8" stroke-width="0.28"/>
        <!-- USB-C metal shell at top edge -->
        <rect x="${(cxm - 4.45).toFixed(2)}" y="${(cym - mh / 2 - 1.15).toFixed(2)}" width="8.90" height="6.80" rx="0.8" fill="url(#metalGrad)" stroke="#475569" stroke-width="0.22"/>
        <!-- Castellation / pin solder dots -->
        ${vpts.map(([px, py]) => `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.45" fill="#e2e8f0" opacity="0.85"/>`).join('')}
        <text x="${cxm.toFixed(2)}" y="${(cym + 3.2).toFixed(2)}" fill="#93c5fd" font-family="monospace" font-size="2.1" text-anchor="middle" font-weight="700">nRF52840</text>
        <text x="${cxm.toFixed(2)}" y="${(cym + 6.0).toFixed(2)}" fill="#64748b" font-family="monospace" font-size="1.5" text-anchor="middle">FACE-DOWN</text>
      </g>`;
    }
    return out;
  }

  if (c.cat === 'display_header' && doneMap['tht_headers']) {
    const keep = c.pads.filter(p => {
      if (state.mode === 'wired') return ['1', '2', '3', '4'].includes(p.n);
      return state.hand === 'R' ? p.n !== '0' : p.n !== '5';
    });
    const vpts = keep.map(p => toViewXY(p.x, p.y, face));
    if (!vpts.length) return '';
    if (onSmdFace) {
      return `<g pointer-events="none">${vpts.map(([px, py]) =>
        solderDot(px, py, 0.78, 0.78) + `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="0.24" fill="#f8fafc"/>`
      ).join('')}</g>`;
    }
    const minX = Math.min(...vpts.map(v => v[0])), maxX = Math.max(...vpts.map(v => v[0]));
    const py0 = vpts[0][1];
    let out = `<g filter="url(#compShadow)" pointer-events="none">
      <rect x="${(minX - 1.27).toFixed(2)}" y="${(py0 - 1.27).toFixed(2)}" width="${(maxX - minX + 2.54).toFixed(2)}" height="2.54" rx="0.28" fill="url(#darkPlasticGrad)" stroke="#475569" stroke-width="0.2"/>
      ${vpts.map(([px, py]) => `<rect x="${(px - 0.45).toFixed(2)}" y="${(py - 0.45).toFixed(2)}" width="0.90" height="0.90" fill="#090b0f" stroke="#52525b" stroke-width="0.1"/>`).join('')}
    </g>`;

    if (doneMap['encoder_final']) {
      // Installed 0.91" SSD1306 OLED glass floating cleanly above MCU!
      const cxo = (minX + maxX) / 2;
      const ow = 12.2, oh = 36.2;
      const oy = py0 - oh + 2.2;
      out += `<g opacity="0.88" filter="url(#compShadow)" pointer-events="none">
        <rect x="${(cxo - ow / 2).toFixed(2)}" y="${oy.toFixed(2)}" width="${ow.toFixed(2)}" height="${oh.toFixed(2)}" rx="0.8" fill="url(#oledGlassGrad)" stroke="#38bdf8" stroke-width="0.26"/>
        <rect x="${(cxo - 4.6).toFixed(2)}" y="${(oy + 3.2).toFixed(2)}" width="9.2" height="27.2" rx="0.3" fill="#020617" stroke="#1e293b" stroke-width="0.18"/>
        <!-- Mini glowing OLED cyber eye icon -->
        <rect x="${(cxo - 2.6).toFixed(2)}" y="${(oy + 12.2).toFixed(2)}" width="5.2" height="7.6" rx="1.2" fill="#e0f2fe" opacity="0.9"/>
        <rect x="${(cxo - 1.1).toFixed(2)}" y="${(oy + 14.3).toFixed(2)}" width="2.2" height="3.2" rx="0.5" fill="#020617"/>
        <circle cx="${(cxo - 0.4).toFixed(2)}" cy="${(oy + 15.1).toFixed(2)}" r="0.35" fill="#ffffff"/>
        <text x="${cxo.toFixed(2)}" y="${(oy + 7.2).toFixed(2)}" fill="#7dd3fc" font-family="monospace" font-size="1.65" text-anchor="middle" font-weight="700">OLED</text>
      </g>`;
    }
    return out;
  }

  if (c.cat === 'connector_trrs' && doneMap['tht_headers']) {
    const [vx, vy] = toViewXY(c.x, c.y, face);
    if (onSmdFace) {
      const tp = c.pads.filter(p => p.t === 'thru_hole');
      return `<g pointer-events="none">${tp.map(p => {
        const [px, py] = toViewXY(p.x, p.y, face);
        return solderDot(px, py, 0.85, 0.92);
      }).join('')}</g>`;
    }
    const dir = face === 'F.Cu' ? 1 : -1;
    return `<g filter="url(#compShadow)" pointer-events="none">
      <rect x="${(vx + (dir > 0 ? 0.5 : -12.5)).toFixed(2)}" y="${(vy - 3.0).toFixed(2)}" width="12.0" height="6.0" rx="0.5" fill="url(#darkPlasticGrad)" stroke="#64748b" stroke-width="0.22"/>
      <rect x="${(vx + (dir > 0 ? -1.4 : -0.6)).toFixed(2)}" y="${(vy - 2.3).toFixed(2)}" width="2.0" height="4.6" rx="0.4" fill="url(#metalGrad)" stroke="#475569" stroke-width="0.2"/>
    </g>`;
  }

  // 8. EC11 Rotary Encoder (Step 09)
  if (c.cat === 'encoder' && doneMap['encoder_final']) {
    const [vx, vy] = toViewXY(c.x, c.y, face);
    if (onSmdFace) {
      return `<g pointer-events="none">${facePads.map(p => {
        const [px, py] = toViewXY(p.x, p.y, face);
        return solderDot(px, py, p.w / 2 + 0.12, p.h / 2 + 0.12);
      }).join('')}</g>`;
    }
    return `<g transform="translate(${vx.toFixed(2)} ${vy.toFixed(2)})" filter="url(#compShadow)" pointer-events="none">
      <rect x="-6.0" y="-6.25" width="12.0" height="12.5" rx="0.8" fill="url(#metalGrad)" stroke="#475569" stroke-width="0.28"/>
      <rect x="-5.1" y="-5.3" width="10.2" height="10.6" rx="0.4" fill="#cbd5e1" stroke="#64748b" stroke-width="0.18"/>
      <circle cx="0" cy="0" r="3.9" fill="#475569" stroke="#1e293b" stroke-width="0.22"/>
      <circle cx="0" cy="0" r="2.95" fill="url(#metalGrad)" stroke="#334155" stroke-width="0.22"/>
      <rect x="-2.95" y="-2.95" width="5.9" height="1.15" fill="#94a3b8" opacity="0.65"/>
      <circle cx="0" cy="0" r="1.1" fill="#e2e8f0" opacity="0.7"/>
    </g>`;
  }

  return '';
}

function componentStatus(ref, steps) {
  const step = steps[state.stepIdx];
  const activeSet = new Set(getActiveStepRefs(step));
  if (activeSet.has(ref)) return 'active';
  const doneMap = state.doneSteps[state.hand] || {};
  for (let i = 1; i < steps.length; i++) {
    if (steps[i].refs.includes(ref) && doneMap[steps[i].id]) return 'done';
  }
  return 'idle';
}

function renderPCB() {
  const steps = getSteps();
  const curStep = steps[state.stepIdx];
  const face = state.viewFace;
  const W = PCB.width_mm;
  const H = PCB.height_mm;
  const cx = W / 2;
  const cy = H / 2;

  const activeSet = new Set(getActiveStepRefs(curStep));
  const doneMap = state.doneSteps[state.hand] || {};
  const curBatch = (curStep.batches && curStep.batches[state.batchIdx]) || null;
  const pinFilter = (curBatch && curBatch.pinFilter) || null;
  const showRawJumpGuide = !!(curBatch && curBatch.showRawJumpGuide && state.mode !== 'wired');

  let svg = '';
  const ptsStr = PCB.outline
    .map(([x, y]) => {
      const [vx, vy] = toViewXY(x, y, face);
      return `${vx.toFixed(2)},${vy.toFixed(2)}`;
    })
    .join(' ');

  if (state.realPcb) {
    svg += `<polygon points="${ptsStr}" fill="#050608" opacity="0.72" transform="translate(1.4 2.0)"/>`;
    svg += `<image href="${REAL_PCB_IMG[face]}" x="0" y="0" width="${W.toFixed(4)}" height="${H.toFixed(4)}" preserveAspectRatio="none" />`;
    if (state.xray) {
      const oppFace = face === 'F.Cu' ? 'B.Cu' : 'F.Cu';
      svg += `<g transform="translate(${W.toFixed(4)} 0) scale(-1 1)" opacity="0.32" style="mix-blend-mode:screen;">
        <image href="${REAL_PCB_IMG[oppFace]}" x="0" y="0" width="${W.toFixed(4)}" height="${H.toFixed(4)}" preserveAspectRatio="none" />
      </g>`;
    }
    const [usbX, usbY] = toViewXY(18.35, 111.75, face);
    svg += `<text x="${usbX.toFixed(2)}" y="${(usbY - 2.2).toFixed(2)}" transform="rotate(${(-state.rotDeg).toFixed(1)} ${usbX.toFixed(2)} ${(usbY - 2.2).toFixed(2)})" fill="#7dd3fc" font-family="monospace" font-size="3.1" text-anchor="middle" font-weight="700">▲ USB-C 边</text>`;
  } else {
    svg += `<polygon points="${ptsStr}" fill="url(#pcbMatteGrad)" stroke="#4d576a" stroke-width="0.65" />`;
    const [usbX, usbY] = toViewXY(18.35, 110.2, face);
    svg += `<text x="${usbX.toFixed(2)}" y="${(usbY - 2.6).toFixed(2)}" fill="#7dd3fc" font-family="monospace" font-size="3.1" text-anchor="middle" font-weight="700">▲ USB-C 边</text>`;
    for (const cut of PCB.cutouts) {
      const [vx, vy] = toViewXY(cut.x, cut.y, face);
      const rotSign = face === 'F.Cu' ? -cut.rot : cut.rot;
      svg += `<rect x="${(vx - cut.w / 2).toFixed(2)}" y="${(vy - cut.h / 2).toFixed(2)}" width="${cut.w}" height="${cut.h}" rx="${cut.r}"
        transform="rotate(${rotSign.toFixed(1)} ${vx.toFixed(2)} ${vy.toFixed(2)})" fill="#090b0f" stroke="#394253" stroke-width="0.28" />`;
    }
    for (const c of PCB.components) {
      if (c.cat !== 'mounting_hole') continue;
      const [vx, vy] = toViewXY(c.x, c.y, face);
      const r = (c.pads[0]?.d || 4.1) / 2;
      svg += `<circle cx="${vx.toFixed(2)}" cy="${vy.toFixed(2)}" r="${r.toFixed(2)}" fill="#090b0f" stroke="#525d72" stroke-width="0.35"/>`;
    }
  }

  // Optional LED Chain Flow
  if (state.showChain || curStep.id === 'underglow' || curStep.id === 'perkey_led') {
    const chainPts = [];
    for (let i = 0; i < PCB.led_chain.length; i++) {
      const ref = PCB.led_chain[i];
      const cut = PCB.cutouts.find(x => x.ref === ref || x.ref === `${ref}_LED`);
      const comp = compByRef[ref];
      const [vx, vy] = toViewXY(cut ? cut.x : comp.x, cut ? cut.y : comp.y, face);
      chainPts.push({ i, ref, vx, vy, isUnder: ref.startsWith('D3') });
    }
    const dStr = chainPts.map((p, idx) => `${idx === 0 ? 'M' : 'L'}${p.vx.toFixed(2)},${p.vy.toFixed(2)}`).join(' ');
    svg += `<path d="${dStr}" fill="none" stroke="rgba(56,189,248,0.45)" stroke-width="0.45" stroke-dasharray="2 1.5" />`;
    for (const p of chainPts) {
      if (!state.showChain && curStep.id === 'underglow' && !p.isUnder) continue;
      if (!state.showChain && curStep.id === 'perkey_led' && p.isUnder) continue;
      svg += `<g transform="rotate(${(-state.rotDeg).toFixed(1)} ${p.vx.toFixed(2)} ${(p.vy - 2.6).toFixed(2)})">
        <circle cx="${p.vx.toFixed(2)}" cy="${(p.vy - 2.6).toFixed(2)}" r="1.65" fill="#0c4a6e" stroke="#38bdf8" stroke-width="0.28"/>
        <text x="${p.vx.toFixed(2)}" y="${(p.vy - 1.95).toFixed(2)}" fill="#e0f2fe" font-family="monospace" font-size="1.9" text-anchor="middle" font-weight="700">${p.i}</text>
      </g>`;
    }
  }

  // Realistic Soldered Physical Component Overlay Layer (in proper Z-order: SMD -> LEDs -> Hotswaps -> Headers -> EC11/Modules)
  if (state.showSoldered) {
    const smdFace = copperFaceFor(state.hand, 'bottom');
    const topFace = copperFaceFor(state.hand, 'top');
    const zPriority = (c) => {
      if (c.cat === 'solder_jumper' || c.cat === 'solder_jumper_oled') return 1;
      if (['decoupling_mcu', 'decoupling_rgb', 'led_damping', 'ec11_rc_debounce', 'split_hand', 'i2c_pullup', 'matrix_diode'].includes(c.cat)) return 2;
      if (['underglow_led', 'battery_connector', 'power_switch', 'reset_switch', 'esd_protection', 'battery_wire_pad'].includes(c.cat)) return 3;
      if (c.cat === 'switch_and_perkey_led') return 4;
      if (c.cat === 'connector_trrs' || c.cat === 'controller') return 5;
      if (c.cat === 'display_header') return 6;
      if (c.cat === 'encoder') return 7;
      return 8;
    };
    const ordered = [...PCB.components].sort((a, b) => zPriority(a) - zPriority(b));
    let physSvg = '';
    for (const c of ordered) {
      if (c.cat === 'mounting_hole') continue;
      physSvg += renderSolderedPhysical(c, face, smdFace, topFace, doneMap);
    }
    svg += `<g id="solderedPhysicalLayer">${physSvg}</g>`;
  }

  // Components & Pad Overlays
  for (const c of PCB.components) {
    if (c.cat === 'mounting_hole') continue;
    const populated = isComponentPopulated(c, state.hand, state.mode);
    const isAct = activeSet.has(c.ref);
    const isSel = state.selectedRef === c.ref;

    let isDone = false;
    if (c.cat === 'switch_and_perkey_led') {
      if (curStep.id === 'perkey_led') isDone = !!doneMap['perkey_led'];
      else if (curStep.id === 'hotswap') isDone = !!doneMap['hotswap'];
      else isDone = !!(doneMap['perkey_led'] && doneMap['hotswap']);
    } else {
      isDone = componentStatus(c.ref, steps) === 'done';
    }

    const visiblePads = c.pads.filter(p => p.l === 'Multi' || p.l === face || (!state.realPcb && state.xray));
    const isLedStep = curStep.id === 'perkey_led';
    const isHsStep = curStep.id === 'hotswap';

    let padSvg = '';
    for (const p of visiblePads) {
      const isOpp = (p.l !== 'Multi' && p.l !== face);
      const [px, py] = toViewXY(p.x, p.y, face);
      if (p.t === 'np_thru_hole') {
        if (!state.realPcb) {
          const dr = typeof p.d === 'number' ? p.d / 2 : 0.9;
          padSvg += `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="${dr.toFixed(2)}" fill="#090b0f" stroke="#333c4c" stroke-width="0.22"/>`;
        }
        continue;
      }

      let u1TargetSet = true;
      if (c.ref === 'U1' && p.s) u1TargetSet = state.hand === 'R' ? p.s.startsWith('set_B') : p.s.startsWith('set_A');
      let j3TargetPin = true;
      if (c.ref === 'J3') {
        if (state.mode === 'wired') j3TargetPin = ['1', '2', '3', '4'].includes(p.n);
        else j3TargetPin = state.hand === 'R' ? p.n !== '0' : p.n !== '5';
      }

      let padActive = isAct;
      if (c.cat === 'switch_and_perkey_led') {
        if (isLedStep) padActive = isAct && ['1', '2', '3', '4'].includes(p.n);
        else if (isHsStep) padActive = isAct && ['5', '6'].includes(p.n);
      }
      if (c.ref === 'U1') {
        padActive = isAct && u1TargetSet;
        if (padActive && pinFilter && pinFilter.U1) padActive = pinFilter.U1.includes(p.n);
      }
      if (c.ref === 'J3') padActive = isAct && j3TargetPin;

      const isPolarityPin =
        ((c.cat === 'underglow_led' || c.cat === 'switch_and_perkey_led') && p.n === '2') ||
        (c.cat === 'matrix_diode' && p.n === '1') ||
        (c.cat === 'battery_connector' && p.n === '1') ||
        (c.cat === 'esd_protection' && p.n === '1') ||
        (c.cat === 'power_switch' && p.n === '1') ||
        (showRawJumpGuide && (c.ref === 'PAD_BPLUS' || (c.ref === 'U1' && p.n === '24')));

      if (state.realPcb) {
        // When physical soldered body is rendered and step is done, hide redundant active/done pad boxes (unless selected or raw-jump guide)
        const hideDoneActive = isDone && state.showSoldered && !isSel && !showRawJumpGuide;
        if (isOpp || hideDoneActive || (!padActive && !isSel && (!isDone || state.showSoldered))) continue;
        // In Step 0 prep (cuttable bridges), do NOT fill solid over W1/J6/J4/J5 pads so the real 0.20mm copper bridge remains 100% crisp!
        if (curStep.id === 'prep' && ['W1', 'J6', 'J4', 'J5'].includes(c.ref)) continue;
        const strokeCol = padActive ? (isPolarityPin ? '#ef4444' : '#f59e0b') : (isSel ? '#38bdf8' : '#22c55e');
        const fillCol = padActive ? (isPolarityPin ? 'rgba(239,68,68,0.28)' : 'rgba(245,158,11,0.20)') : (isSel ? 'rgba(56,189,248,0.20)' : 'rgba(34,197,94,0.16)');
        if (p.t === 'thru_hole') {
          padSvg += `<ellipse cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" rx="${(p.w / 2 + 0.14).toFixed(2)}" ry="${(p.h / 2 + 0.14).toFixed(2)}" fill="${fillCol}" stroke="${strokeCol}" stroke-width="${padActive ? '0.36' : '0.24'}"/>`;
        } else {
          padSvg += `<rect x="${(px - p.w / 2 - 0.12).toFixed(2)}" y="${(py - p.h / 2 - 0.12).toFixed(2)}" width="${(p.w + 0.24).toFixed(2)}" height="${(p.h + 0.24).toFixed(2)}" rx="0.24" fill="${fillCol}" stroke="${strokeCol}" stroke-width="${padActive ? '0.34' : '0.22'}"/>`;
        }
        if (padActive && isPolarityPin) {
          padSvg += `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="1.25" fill="none" stroke="#ef4444" stroke-width="0.38"/>`;
        }
        continue;
      }

      let fill = '#8a7241';
      let op = isOpp ? 0.16 : (populated ? 0.72 : 0.22);
      if (isDone && !isOpp) { fill = '#22c55e'; op = 0.72; }
      if (padActive && !isOpp) { fill = isPolarityPin ? '#ef4444' : '#f59e0b'; op = 1.0; }
      if (p.t === 'thru_hole') {
        const dr = (typeof p.d === 'number' ? p.d : 0.8) / 2;
        padSvg += `<ellipse cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" rx="${(p.w / 2).toFixed(2)}" ry="${(p.h / 2).toFixed(2)}" fill="${fill}" opacity="${op}"/>`;
        padSvg += `<circle cx="${px.toFixed(2)}" cy="${py.toFixed(2)}" r="${dr.toFixed(2)}" fill="#090b0f"/>`;
      } else {
        padSvg += `<rect x="${(px - p.w / 2).toFixed(2)}" y="${(py - p.h / 2).toFixed(2)}" width="${p.w}" height="${p.h}" rx="0.22" fill="${fill}" opacity="${op}"/>`;
      }
    }

    let [cxv, cyv] = toViewXY(c.x, c.y, face);
    if (c.cat === 'switch_and_perkey_led' && isLedStep) {
      const cut = PCB.cutouts.find(x => x.ref === `${c.ref}_LED`);
      if (cut) [cxv, cyv] = toViewXY(cut.x, cut.y, face);
    }

    let haloSvg = '';
    const suppressHalo = (isDone && state.showSoldered && !isSel) || (showRawJumpGuide && (c.ref === 'U1' || c.ref === 'PAD_BPLUS'));
    if ((isAct || isSel) && !suppressHalo) {
      const isBridge = curStep.id === 'prep' && ['W1', 'J6', 'J4', 'J5'].includes(c.ref);
      const isOledJp = c.cat === 'solder_jumper_oled';
      const strokeC = isBridge ? '#ef4444' : (isSel ? '#38bdf8' : '#f59e0b');
      if (c.cat === 'controller') {
        // Sleek hollow dashed frames hugging ONLY the two 1x12P target header rails (never obscuring interior parts!)
        const pref = state.hand === 'R' ? 'set_B' : 'set_A';
        const tp = c.pads.filter(p => p.s && p.s.startsWith(pref)).map(p => toViewXY(p.x, p.y, face));
        if (tp.length) {
          const minX = Math.min(...tp.map(v => v[0])), maxX = Math.max(...tp.map(v => v[0]));
          const minY = Math.min(...tp.map(v => v[1])), maxY = Math.max(...tp.map(v => v[1]));
          const rh = maxY - minY + 3.0;
          haloSvg += `<rect x="${(minX - 1.45).toFixed(2)}" y="${(minY - 1.5).toFixed(2)}" width="2.9" height="${rh.toFixed(2)}" rx="0.6" fill="none" stroke="${strokeC}" stroke-width="0.34" stroke-dasharray="1.4 0.8"/>`;
          haloSvg += `<rect x="${(maxX - 1.45).toFixed(2)}" y="${(minY - 1.5).toFixed(2)}" width="2.9" height="${rh.toFixed(2)}" rx="0.6" fill="none" stroke="${strokeC}" stroke-width="0.34" stroke-dasharray="1.4 0.8"/>`;
        }
      } else if (c.cat === 'switch_and_perkey_led') {
        if (isLedStep) {
          haloSvg += `<rect x="${(cxv - 2.6).toFixed(2)}" y="${(cyv - 2.0).toFixed(2)}" width="5.2" height="4.0" rx="0.6" fill="none" stroke="${strokeC}" stroke-width="0.32" stroke-dasharray="1.1 0.6"/>`;
        } else if (isSel) {
          haloSvg += `<circle cx="${cxv.toFixed(2)}" cy="${cyv.toFixed(2)}" r="5.2" fill="none" stroke="#38bdf8" stroke-width="0.35" stroke-dasharray="1.4 0.8"/>`;
        }
        // In hotswap step, individual pad highlights (Pad 5 & Pad 6) are clean and never obscure the PCB or sockets!
      } else if (c.cat === 'encoder' || c.cat === 'connector_trrs' || c.cat === 'battery_connector' || c.cat === 'power_switch' || c.cat === 'display_header') {
        const bw = (c.body && c.body[0] ? c.body[0] : 6) + 1.2;
        const bh = (c.body && c.body[1] ? c.body[1] : 4) + 1.2;
        haloSvg += `<rect x="${(cxv - bw / 2).toFixed(2)}" y="${(cyv - bh / 2).toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="0.8" fill="none" stroke="${strokeC}" stroke-width="0.36" stroke-dasharray="1.5 0.8"/>`;
      } else {
        const hr = isBridge ? 2.4 : (isOledJp ? 0.95 : 1.9);
        haloSvg += `<circle cx="${cxv.toFixed(2)}" cy="${cyv.toFixed(2)}" r="${hr}" fill="none" stroke="${strokeC}" stroke-width="${isOledJp ? '0.28' : '0.36'}" stroke-dasharray="${isBridge ? '1.1 0.6' : '1.0 0.5'}"/>`;
      }
    }

    // Crisp red cut-line indicator across the exact 0.20mm micro-bridge midpoint in Step 0!
    let cutMarkerSvg = '';
    if (curStep.id === 'prep' && ['W1', 'J6', 'J4', 'J5'].includes(c.ref) && face === 'B.Cu' && isAct) {
      const bridgeDef = PCB.bridges.find(b => b.ref === c.ref);
      if (bridgeDef) {
        const pA = c.pads.find(p => p.l === 'B.Cu' && p.n === bridgeDef.pins[0]);
        const pB = c.pads.find(p => p.l === 'B.Cu' && p.n === bridgeDef.pins[1]);
        if (pA && pB) {
          const [ax, ay] = toViewXY(pA.x, pA.y, face);
          const [bx, by] = toViewXY(pB.x, pB.y, face);
          const mx = (ax + bx) / 2, my = (ay + by) / 2;
          const dx = bx - ax, dy = by - ay;
          const d = Math.hypot(dx, dy) || 1;
          const nx = -dy / d * 1.4, ny = dx / d * 1.4;
          cutMarkerSvg = `<line x1="${(mx - nx).toFixed(2)}" y1="${(my - ny).toFixed(2)}" x2="${(mx + nx).toFixed(2)}" y2="${(my + ny).toFixed(2)}" stroke="#ef4444" stroke-width="0.42" stroke-dasharray="0.6 0.35"/>`;
        }
      }
    }

    let labelSvg = '';
    const suppressLbl = (showRawJumpGuide && (c.ref === 'U1' || c.ref === 'PAD_BPLUS')) || (isDone && state.showSoldered && !isSel && !showRawJumpGuide);
    const showLbl = (isAct || isSel) && !suppressLbl;
    if (showLbl && (populated || isAct)) {
      const isBridge = ['W1', 'J4', 'J5', 'J6'].includes(c.ref);
      const isOledJp = c.cat === 'solder_jumper_oled';
      const isSw = c.cat === 'switch_and_perkey_led';
      const lblY = isBridge ? cyv + 4.1 : (isOledJp ? cyv - 2.1 : (c.cat === 'controller' ? cyv - 18.2 : (c.cat === 'encoder' ? cyv - 7.4 : (c.cat === 'matrix_diode' ? cyv - 2.3 : (isSw ? cyv - 2.6 : cyv - 2.4)))));
      const fs = isOledJp ? 1.1 : 1.75;
      const bw = isOledJp ? 2.15 : Math.max(4.4, c.ref.length * 1.18 + 1.4);
      const bh = isOledJp ? 1.55 : 2.35;
      const by = isOledJp ? lblY - 1.18 : lblY - 1.72;
      labelSvg = `<g transform="rotate(${(-state.rotDeg).toFixed(1)} ${cxv.toFixed(2)} ${lblY.toFixed(2)})" pointer-events="none">
        <rect x="${(cxv - bw / 2).toFixed(2)}" y="${by.toFixed(2)}" width="${bw.toFixed(2)}" height="${bh.toFixed(2)}" rx="${isOledJp ? '0.35' : '0.55'}" fill="rgba(12,15,20,0.88)" stroke="${isSel ? '#38bdf8' : '#f59e0b'}" stroke-width="${isOledJp ? '0.15' : '0.2'}"/>
        <text x="${cxv.toFixed(2)}" y="${lblY.toFixed(2)}" fill="#fef3c7" font-family="monospace" font-size="${fs}" font-weight="700" text-anchor="middle">${c.ref}</text>
      </g>`;
    }

    const hitR = c.cat === 'controller' ? 11 : (c.cat === 'switch_and_perkey_led' ? 6.5 : 3.2);
    svg += `<g class="comp-node" data-ref="${c.ref}" style="cursor:pointer" onclick="selectComponent('${c.ref}')">
      ${haloSvg}${padSvg}${cutMarkerSvg}${labelSvg}
      <circle cx="${cxv.toFixed(2)}" cy="${cyv.toFixed(2)}" r="${hitR}" fill="transparent"/>
    </g>`;
  }

  // Dedicated razor-sharp PAD_BPLUS -> U1 Pin 24 (RAW) jumper callout overlay (no clutter!)
  if (showRawJumpGuide) {
    const bp = compByRef['PAD_BPLUS'];
    const u1 = compByRef['U1'];
    const pref = state.hand === 'R' ? 'set_B' : 'set_A';
    const rawPad = u1 && u1.pads.find(p => p.n === '24' && p.s && p.s.startsWith(pref));
    const gndPad = u1 && u1.pads.find(p => p.n === '23' && p.s && p.s.startsWith(pref));
    if (bp && rawPad) {
      const [bx, by] = toViewXY(bp.x, bp.y, face);
      const [rx, ry] = toViewXY(rawPad.x, rawPad.y, face);
      const mx = (bx + rx) / 2;
      const ctrlY = Math.min(by, ry) - (state.hand === 'R' ? 0.6 : 1.1);
      const distTxt = state.hand === 'R' ? '3.1mm 红线短连' : '12mm 红线短连';
      let guideSvg = '';
      if (!doneMap['tht_headers']) {
        guideSvg += `<path d="M${bx.toFixed(2)},${by.toFixed(2)} Q${mx.toFixed(2)},${ctrlY.toFixed(2)} ${rx.toFixed(2)},${ry.toFixed(2)}" fill="none" stroke="#ef4444" stroke-width="0.65" stroke-dasharray="1.1 0.65" stroke-linecap="round"/>`;
      }
      // Endpoint rings (tight around exact 2 points ONLY!)
      guideSvg += `<circle cx="${bx.toFixed(2)}" cy="${by.toFixed(2)}" r="1.45" fill="none" stroke="#f59e0b" stroke-width="0.38"/>`;
      guideSvg += `<circle cx="${rx.toFixed(2)}" cy="${ry.toFixed(2)}" r="1.35" fill="none" stroke="#ef4444" stroke-width="0.42"/>`;
      // Callout ① PAD_BPLUS (placed cleanly to left-bottom so it never covers the wire or CN1)
      const lx1 = bx - 5.2, ly1 = by + 2.8;
      guideSvg += `<line x1="${bx.toFixed(2)}" y1="${(by + 1.4).toFixed(2)}" x2="${(lx1 + 1.5).toFixed(2)}" y2="${(ly1 - 1.1).toFixed(2)}" stroke="#f59e0b" stroke-width="0.22"/>
        <rect x="${(lx1 - 4.6).toFixed(2)}" y="${(ly1 - 1.5).toFixed(2)}" width="9.2" height="2.4" rx="0.5" fill="rgba(12,15,20,0.94)" stroke="#f59e0b" stroke-width="0.22"/>
        <text x="${lx1.toFixed(2)}" y="${(ly1 + 0.25).toFixed(2)}" fill="#fde68a" font-family="monospace" font-size="1.45" font-weight="700" text-anchor="middle">① PAD_B+</text>`;
      // Callout ② U1 Pin 24 (RAW) (placed cleanly to right-top OUTSIDE the header!)
      const lx2 = rx + (state.hand === 'R' ? 7.4 : 7.0), ly2 = ry - (state.hand === 'R' ? 1.4 : 1.8);
      guideSvg += `<line x1="${(rx + 1.2).toFixed(2)}" y1="${(ry - 0.4).toFixed(2)}" x2="${(lx2 - 5.2).toFixed(2)}" y2="${ly2.toFixed(2)}" stroke="#ef4444" stroke-width="0.22"/>
        <rect x="${(lx2 - 5.2).toFixed(2)}" y="${(ly2 - 1.4).toFixed(2)}" width="11.2" height="2.4" rx="0.5" fill="rgba(12,15,20,0.94)" stroke="#ef4444" stroke-width="0.22"/>
        <text x="${(lx2 + 0.4).toFixed(2)}" y="${(ly2 + 0.3).toFixed(2)}" fill="#fca5a5" font-family="monospace" font-size="1.42" font-weight="700" text-anchor="middle">② Pin24 RAW</text>`;
      // Wire length tag above arc (offset cleanly to left on Right half so it never touches ② Pin24 RAW!)
      const tagX = state.hand === 'R' ? bx - 3.6 : mx;
      const tagY = state.hand === 'R' ? ctrlY - 3.6 : ctrlY - 3.3;
      if (state.hand === 'R') {
        guideSvg += `<line x1="${mx.toFixed(2)}" y1="${(ctrlY - 0.2).toFixed(2)}" x2="${(tagX + 2.6).toFixed(2)}" y2="${(tagY + 2.2).toFixed(2)}" stroke="#ef4444" stroke-width="0.2" stroke-dasharray="0.5 0.35"/>`;
      }
      guideSvg += `<rect x="${(tagX - 6.2).toFixed(2)}" y="${tagY.toFixed(2)}" width="12.4" height="2.2" rx="0.5" fill="rgba(127,29,29,0.92)" stroke="#ef4444" stroke-width="0.2"/>
        <text x="${tagX.toFixed(2)}" y="${(tagY + 1.6).toFixed(2)}" fill="#fee2e2" font-family="sans-serif" font-size="1.35" font-weight="700" text-anchor="middle">${distTxt}</text>`;
      // Nearby Pin 23 GND warning tag (placed cleanly to right!)
      if (gndPad) {
        const [gx, gy] = toViewXY(gndPad.x, gndPad.y, face);
        const lx3 = gx + 6.8, ly3 = gy + 0.8;
        guideSvg += `<circle cx="${gx.toFixed(2)}" cy="${gy.toFixed(2)}" r="1.05" fill="none" stroke="#38bdf8" stroke-width="0.26" stroke-dasharray="0.6 0.4"/>
          <line x1="${(gx + 1.0).toFixed(2)}" y1="${gy.toFixed(2)}" x2="${(lx3 - 5.2).toFixed(2)}" y2="${ly3.toFixed(2)}" stroke="#38bdf8" stroke-width="0.2"/>
          <rect x="${(lx3 - 5.4).toFixed(2)}" y="${(ly3 - 1.25).toFixed(2)}" width="11.6" height="2.2" rx="0.45" fill="rgba(12,15,20,0.92)" stroke="#38bdf8" stroke-width="0.18"/>
          <text x="${(lx3 + 0.4).toFixed(2)}" y="${(ly3 + 0.3).toFixed(2)}" fill="#7dd3fc" font-family="sans-serif" font-size="1.25" font-weight="600" text-anchor="middle">Pin23 GND 勿连锡</text>`;
      }
      svg += `<g id="rawJumpGuideLayer" pointer-events="none">${guideSvg}</g>`;
    }
  }

  const boardGroup = document.getElementById('boardGroup');
  boardGroup.innerHTML = svg;
  boardGroup.setAttribute('transform', `rotate(${state.rotDeg} ${cx.toFixed(2)} ${cy.toFixed(2)})`);
  applyPanZoom();
}

function applyPanZoom() {
  document.getElementById('panZoomGroup').setAttribute(
    'transform',
    `translate(${state.panX.toFixed(2)} ${state.panY.toFixed(2)}) scale(${state.zoom.toFixed(3)})`
  );
}

// ---------------------------------------------------------------------------
// UI Rendering
// ---------------------------------------------------------------------------
function renderBridgeTableHtml() {
  const isW = state.mode === 'wireless';
  return `<table class="bridge-table">
    <thead>
      <tr><th>位号 (B.Cu)</th><th>出厂预连</th><th>无线 / 有线处理建议（点击放大看实物）</th></tr>
    </thead>
    <tbody>
      <tr onclick="selectBatch(1)">
        <td><code>W1</code></td>
        <td>1–2 (0.20mm)</td>
        <td>${isW ? '<strong>无线推荐轻刮割断</strong>（不割也能用，割断消干扰并释放 Pin 2）' : '<strong>保持连通不割</strong>（TRRS 有线串口）'}</td>
      </tr>
      <tr onclick="selectBatch(2)">
        <td><code>J6</code></td>
        <td>2–3 (0.20mm)</td>
        <td><strong>全焊/全不焊灯均不割</strong>；仅跳过 #0 头灯 D37 时割断 2-3 并短接 1-2</td>
      </tr>
      <tr onclick="selectBatch(3)">
        <td><code>J4</code></td>
        <td>2–3 (0.20mm)</td>
        <td><strong>全焊/全不焊灯均不割</strong>；仅跳过 7 颗底灯时割断 2-3 并短接 1-2</td>
      </tr>
      <tr onclick="selectBatch(4)">
        <td><code>J5</code></td>
        <td>1–2 (0.20mm)</td>
        <td><strong>全焊/全不焊灯均不割</strong>；仅跳过 7 颗底灯时同步割断 1-2</td>
      </tr>
    </tbody>
  </table>`;
}

function renderAll() {
  const steps = getSteps();
  const curStep = steps[state.stepIdx];
  const doneMap = state.doneSteps[state.hand] || {};

  document.getElementById('btnRightHand').classList.toggle('active', state.hand === 'R');
  document.getElementById('btnLeftHand').classList.toggle('active', state.hand === 'L');
  document.getElementById('btnModeWireless').classList.toggle('active', state.mode === 'wireless');
  document.getElementById('btnModeWired').classList.toggle('active', state.mode === 'wired');
  document.getElementById('btnModeDual').classList.toggle('active', state.mode === 'dual');
  document.getElementById('railHandTag').textContent = state.hand === 'R' ? 'RIGHT 右手' : 'LEFT 左手';
  document.getElementById('btnRealPcb').classList.toggle('active', state.realPcb);
  document.getElementById('btnSoldered').classList.toggle('active', state.showSoldered);
  document.getElementById('btnXray').classList.toggle('active', state.xray);
  document.getElementById('btnChain').classList.toggle('active', state.showChain);

  const doneCount = steps.filter(s => doneMap[s.id]).length;
  document.getElementById('progBar').style.width = `${(doneCount / steps.length) * 100}%`;
  document.getElementById('progText').textContent = `${doneCount} / ${steps.length} 步`;

  const isTopFace = state.viewFace === copperFaceFor(state.hand, 'top');
  const handName = state.hand === 'R' ? '右手板' : '左手板';
  const faceRole = isTopFace ? '顶面 (插装面)' : '活动背面 (贴片面)';
  document.getElementById('faceDot').className = 'face-dot' + (isTopFace ? ' top-face' : '');
  document.getElementById('faceLabel').textContent = `当前朝上：${handName} · ${faceRole} [${state.viewFace}]`;
  const mcuSideTxt = state.viewFace === 'F.Cu' ? '主控区在左、小指在右' : '主控区在右、小指在左';
  document.getElementById('faceCue').textContent = `丝印核对：${state.viewFace === 'F.Cu' ? 'R-TOP' : 'L-TOP'} · ${mcuSideTxt} · 点击任意焊盘查引脚网络`;

  const bp = document.getElementById('batchPills');
  if (curStep.batches && curStep.batches.length) {
    bp.innerHTML = curStep.batches.map((b, i) =>
      `<button class="batch-btn ${i === state.batchIdx ? 'active' : ''}" onclick="selectBatch(${i})">${b.label}</button>`
    ).join('');
  } else {
    bp.innerHTML = '';
  }

  document.getElementById('stepList').innerHTML = steps.map((s, i) => {
    const isDone = !!doneMap[s.id];
    const isAct = i === state.stepIdx;
    const faceTagCls = s.logicalFace === 'top' ? 'tag-top' : 'tag-bot';
    return `<button class="step-item ${isAct ? 'active' : ''} ${isDone ? 'done' : ''}" onclick="goStep(${i})">
      <div class="step-check" onclick="event.stopPropagation(); toggleStepDone(${i})">${isDone ? '✓' : s.num}</div>
      <div>
        <div class="step-title">${s.shortTitle}</div>
        <div class="step-meta">
          <span class="tag ${faceTagCls}">${s.faceTag}</span>
          <span>${s.heightTag}</span>
        </div>
      </div>
    </button>`;
  }).join('');

  const activeRefs = getActiveStepRefs(curStep);
  const checkState = state.doneChecks[state.hand] || {};
  const checksHtml = curStep.checks.map((txt, idx) => {
    const key = `${curStep.id}_${idx}`;
    const ck = !!checkState[key];
    return `<label class="chk-row ${ck ? 'checked' : ''}">
      <input type="checkbox" ${ck ? 'checked' : ''} onchange="toggleCheck('${key}')"/>
      <span>${txt}</span>
    </label>`;
  }).join('');

  const chipsHtml = curStep.refs.map(ref => {
    const c = compByRef[ref];
    if (!c) return '';
    const pop = curStep.id === 'prep' || isComponentPopulated(c, state.hand, state.mode);
    return `<button class="comp-chip ${pop ? '' : 'dnp'}" onclick="selectComponent('${ref}')">${ref}</button>`;
  }).join('');

  document.getElementById('detailScroll').innerHTML = `
    <div class="step-header-block">
      <div class="step-kicker">
        <span>STEP ${curStep.num} / 09 · ${curStep.faceTag}</span>
        <span>本步涉及 ${activeRefs.length} 项</span>
      </div>
      <div class="step-h1">${curStep.title}</div>
    </div>

    <div class="spec-strip">
      <div class="spec-box"><div class="sk">建议温控</div><div class="sv hot">${curStep.temp}</div></div>
      <div class="spec-box"><div class="sk">器件高度</div><div class="sv">${curStep.heightTag}</div></div>
      <div class="spec-box"><div class="sk">操作板面</div><div class="sv">${curStep.faceTag}</div></div>
    </div>

    <div class="card">
      <div class="card-title"><span>为什么排在这一步？（顺序与防干涉）</span></div>
      <p>${curStep.whyOrder}</p>
      ${curStep.bridgeTable ? renderBridgeTableHtml() : ''}
    </div>

    <div class="card">
      <div class="card-title"><span>操作要点与细节</span></div>
      <ul>${curStep.technique.map(t => `<li>${t}</li>`).join('')}</ul>
      <div class="micro-diagram">${renderMicroDiagram(curStep.diagram)}</div>
    </div>

    ${curStep.danger ? `<div class="card card-danger"><div class="card-title"><span>避坑红线</span></div><p>${curStep.danger}</p></div>` : ''}

    <div class="card">
      <div class="card-title"><span>本步核对清单（自动保存）</span></div>
      <div class="checklist">${checksHtml}</div>
    </div>

    <div class="card">
      <div class="card-title"><span>本步位号（点击定位）</span><span style="color:var(--text-mute);font-weight:400;">划线=本模式不焊</span></div>
      <div class="chip-wrap">${chipsHtml}</div>
    </div>
  `;

  document.getElementById('btnPrev').disabled = state.stepIdx === 0;
  document.getElementById('btnNext').disabled = state.stepIdx === steps.length - 1;
  const isCurDone = !!doneMap[curStep.id];
  const btnDone = document.getElementById('btnToggleDone');
  btnDone.classList.toggle('is-done', isCurDone);
  btnDone.textContent = isCurDone
    ? '✓ 本步已完成（点击取消）'
    : (state.stepIdx < steps.length - 1 ? '完成本步并进入下一步 →' : '✓ 全部完成！标记本半手验收通过');

  renderPCB();
}

// ---------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------
function applyStepView(step) {
  state.viewFace = step.forceCopperFace ? step.forceCopperFace : copperFaceFor(state.hand, step.logicalFace);
  const batch = step.batches && step.batches[state.batchIdx];
  if (batch && batch.face) state.viewFace = batch.face;
  state.rotDeg = 0;
  if (batch && batch.zoomTo && compByRef[batch.zoomTo.ref]) {
    const c = compByRef[batch.zoomTo.ref];
    const [vx, vy] = toViewXY(c.x, c.y, state.viewFace);
    const z = batch.zoomTo.zoom || 2.8;
    // Center in viewBox (-26..170 -> cx=72, -24..140 -> cy=58)
    state.zoom = z;
    state.panX = 72 - vx * z;
    state.panY = 58 - vy * z;
  } else {
    state.zoom = 1.0;
    state.panX = 0;
    state.panY = 0;
  }
}

function goStep(idx) {
  const steps = getSteps();
  state.stepIdx = Math.max(0, Math.min(steps.length - 1, idx));
  state.batchIdx = 0;
  state.selectedRef = null;
  closeInspector();
  applyStepView(steps[state.stepIdx]);
  renderAll();
  document.getElementById('detailScroll').scrollTop = 0;
}
function prevStep() { goStep(state.stepIdx - 1); }
function nextStep() { goStep(state.stepIdx + 1); }

function selectBatch(i) {
  state.batchIdx = i;
  applyStepView(getSteps()[state.stepIdx]);
  renderAll();
}

function setHand(h) {
  state.hand = h;
  state.selectedRef = null;
  closeInspector();
  applyStepView(getSteps()[state.stepIdx]);
  renderAll();
}

function setMode(m) {
  state.mode = m;
  persist();
  state.batchIdx = 0;
  applyStepView(getSteps()[state.stepIdx]);
  renderAll();
}

function rotateBy(delta) {
  state.rotDeg = ((state.rotDeg + delta + 540) % 360) - 180;
  renderPCB();
}
function toggleFace() {
  state.viewFace = state.viewFace === 'F.Cu' ? 'B.Cu' : 'F.Cu';
  renderAll();
}
function toggleRealPcb() { state.realPcb = !state.realPcb; renderAll(); }
function toggleSoldered() { state.showSoldered = !state.showSoldered; renderAll(); }
function toggleXray() { state.xray = !state.xray; renderAll(); }
function toggleChain() { state.showChain = !state.showChain; renderAll(); }
function resetView() { state.panX = 0; state.panY = 0; state.zoom = 1.0; state.rotDeg = 0; renderPCB(); }

let rgbModalMode = 'R';
function openRgbModal(mode) {
  rgbModalMode = mode || state.hand;
  renderRgbModal();
  document.getElementById('rgbModal').classList.add('open');
}
function closeRgbModal() {
  document.getElementById('rgbModal').classList.remove('open');
}
function setRgbModalMode(mode) {
  rgbModalMode = mode;
  renderRgbModal();
}
function renderRgbModal() {
  document.getElementById('rgbTabL').classList.toggle('active', rgbModalMode === 'L');
  document.getElementById('rgbTabR').classList.toggle('active', rgbModalMode === 'R');
  document.getElementById('rgbTabD').classList.toggle('active', rgbModalMode === 'BOTH');
  const body = document.getElementById('rgbModalBody');
  if (rgbModalMode === 'BOTH') {
    body.className = 'rgb-modal-body dual';
    body.innerHTML = `<img src="${RGB_CHAIN_IMG.L}" alt="左手 RGB 灯链顺序"/><img src="${RGB_CHAIN_IMG.R}" alt="右手 RGB 灯链顺序"/>`;
  } else {
    body.className = 'rgb-modal-body single';
    body.innerHTML = `<img src="${RGB_CHAIN_IMG[rgbModalMode]}" alt="RGB 灯链顺序"/>`;
  }
}

function toggleStepDone(idx) {
  const id = getSteps()[idx].id;
  if (!state.doneSteps[state.hand]) state.doneSteps[state.hand] = {};
  state.doneSteps[state.hand][id] = !state.doneSteps[state.hand][id];
  persist();
  renderAll();
}

function toggleStepDoneAndAdvance() {
  const steps = getSteps();
  const id = steps[state.stepIdx].id;
  if (!state.doneSteps[state.hand]) state.doneSteps[state.hand] = {};
  const wasDone = !!state.doneSteps[state.hand][id];
  state.doneSteps[state.hand][id] = !wasDone;
  persist();
  if (!wasDone && state.stepIdx < steps.length - 1) goStep(state.stepIdx + 1);
  else renderAll();
}

function toggleCheck(key) {
  if (!state.doneChecks[state.hand]) state.doneChecks[state.hand] = {};
  state.doneChecks[state.hand][key] = !state.doneChecks[state.hand][key];
  persist();
  renderAll();
}

function resetCurrentHand() {
  const label = state.hand === 'R' ? '右手板' : '左手板';
  if (!confirm(`确定清空【${label}】的全部勾选与完成进度吗？`)) return;
  state.doneSteps[state.hand] = {};
  state.doneChecks[state.hand] = {};
  persist();
  renderAll();
}

function selectComponent(ref) {
  const c = compByRef[ref];
  if (!c) return;
  state.selectedRef = ref;
  const pop = isComponentPopulated(c, state.hand, state.mode);
  const sideTxt = state.hand === 'R' ? c.rSide : c.lSide;
  const hTxt = Math.max(c.topZ, c.botZ).toFixed(2) + ' mm';
  const bridge = PCB.bridges.find(b => b.ref === ref);

  document.getElementById('inspRef').textContent = `${c.ref}${c.ledIdx >= 0 ? ' (灯链 #' + c.ledIdx + ')' : ''}`;
  document.getElementById('inspGrid').innerHTML = `
    <span class="insp-k">规格值</span><span class="insp-v">${c.val || c.desc || '-'}</span>
    <span class="insp-k">封装/料号</span><span class="insp-v">${c.fp}${c.lcsc ? ' · ' + c.lcsc : ''}</span>
    <span class="insp-k">装配状态</span><span class="insp-v" style="color:${pop ? '#4ade80' : '#f87171'}">${bridge ? 'B.Cu 出厂0.20mm微桥 (' + bridge.pins.join('-') + ')' : (pop ? '需焊 (' + sideTxt + ')' : '本模式不焊 (DNP)')}</span>
    <span class="insp-k">坐标/高度</span><span class="insp-v">(${c.x}, ${c.y}) mm · H=${hTxt}</span>
  `;

  const facePads = c.pads.filter(p => p.t !== 'np_thru_hole' && (p.l === 'Multi' || p.l === state.viewFace));
  const shown = facePads.slice(0, 12);
  document.getElementById('inspPads').innerHTML = shown.length
    ? shown.map(p => `<div>Pin <b>${p.n || '-'}</b> [${p.l}] → <span style="color:#fcd34d">${p.net || 'NC'}</span>${p.s ? ' (' + p.s.slice(0, 5) + ')' : ''}</div>`).join('') + (facePads.length > 12 ? `<div style="color:var(--text-mute)">...共 ${facePads.length} 个焊盘</div>` : '')
    : '<div style="color:var(--text-mute)">此器件焊盘在对面（点“翻面”或“透视背面”查看）</div>';

  document.getElementById('inspector').classList.add('show');
  renderPCB();
}

function closeInspector() {
  state.selectedRef = null;
  document.getElementById('inspector').classList.remove('show');
}

// Pan, Zoom & Shortcuts
(function bindInteractions() {
  const vp = document.getElementById('canvasViewport');
  let dragging = false, lastX = 0, lastY = 0;

  vp.addEventListener('pointerdown', e => {
    if (e.target.closest('.comp-node')) return;
    dragging = true;
    lastX = e.clientX; lastY = e.clientY;
    document.getElementById('boardGroup').classList.add('no-trans');
  });
  window.addEventListener('pointermove', e => {
    if (!dragging) return;
    const rect = document.getElementById('pcbSvg').getBoundingClientRect();
    state.panX += (e.clientX - lastX) * (196 / rect.width);
    state.panY += (e.clientY - lastY) * (164 / rect.height);
    lastX = e.clientX; lastY = e.clientY;
    applyPanZoom();
  });
  window.addEventListener('pointerup', () => {
    if (!dragging) return;
    dragging = false;
    document.getElementById('boardGroup').classList.remove('no-trans');
  });

  vp.addEventListener('wheel', e => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.14 : 0.88;
    const newZ = Math.max(0.55, Math.min(5.0, state.zoom * factor));
    // Zoom smoothly toward canvas center
    const ratio = newZ / state.zoom;
    state.panX = 72 - (72 - state.panX) * ratio;
    state.panY = 58 - (58 - state.panY) * ratio;
    state.zoom = newZ;
    applyPanZoom();
  }, { passive: false });

  vp.addEventListener('dblclick', () => resetView());

  window.addEventListener('keydown', e => {
    if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    if (e.key === 'ArrowRight') nextStep();
    else if (e.key === 'ArrowLeft') prevStep();
    else if (e.key === 'f' || e.key === 'F') toggleFace();
    else if (e.key === 's' || e.key === 'S') toggleSoldered();
    else if (e.key === 'r' || e.key === 'R') rotateBy(90);
    else if (e.key === 'x' || e.key === 'X') toggleXray();
    else if (e.key === 'g' || e.key === 'G') {
      const m = document.getElementById('rgbModal');
      if (m.classList.contains('open')) closeRgbModal(); else openRgbModal();
    }
    else if (e.key === 'Escape') { closeRgbModal(); closeInspector(); renderPCB(); }
  });
})();

// Init
loadSaved();
(function applyQueryParams() {
  const sp = new URLSearchParams(window.location.search);
  const h = sp.get('hand');
  if (h === 'L' || h === 'R') state.hand = h;
  const m = sp.get('mode');
  if (['wireless', 'wired', 'dual'].includes(m)) state.mode = m;
  const st = parseInt(sp.get('step'), 10);
  if (!Number.isNaN(st) && st >= 0 && st <= 9) state.stepIdx = st;
  const bt = parseInt(sp.get('batch'), 10);
  if (!Number.isNaN(bt) && bt >= 0) state.batchIdx = bt;
  const dn = sp.get('done');
  if (dn) {
    const allSteps = getSteps();
    const limit = dn === 'all' ? allSteps.length : Math.min(allSteps.length, parseInt(dn, 10) || 0);
    state.doneSteps[state.hand] = {};
    for (let i = 0; i < limit; i++) state.doneSteps[state.hand][allSteps[i].id] = true;
  }
})();
applyStepView(getSteps()[state.stepIdx]);
renderAll();
</script>
</body>
</html>
"""


def main() -> None:
    if not TOP_WEBP.exists() or not BOT_WEBP.exists():
        import render_real_pcb
        render_real_pcb.render_both_faces()
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    payload = build_compact_pcb_payload(spec)
    json_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    top_b64 = base64.b64encode(TOP_WEBP.read_bytes()).decode("ascii")
    bot_b64 = base64.b64encode(BOT_WEBP.read_bytes()).decode("ascii")
    rgb_l_b64 = base64.b64encode(RGB_LEFT_WEBP.read_bytes()).decode("ascii") if RGB_LEFT_WEBP.exists() else ""
    rgb_r_b64 = base64.b64encode(RGB_RIGHT_WEBP.read_bytes()).decode("ascii") if RGB_RIGHT_WEBP.exists() else ""
    html = (
        HTML_TEMPLATE
        .replace("__PCB_JSON__", json_str)
        .replace("__TOP_WEBP_B64__", top_b64)
        .replace("__BOT_WEBP_B64__", bot_b64)
        .replace("__RGB_LEFT_WEBP_B64__", rgb_l_b64)
        .replace("__RGB_RIGHT_WEBP_B64__", rgb_r_b64)
    )
    OUT_HTML.parent.mkdir(parents=True, exist_ok=True)
    OUT_HTML.write_text(html, encoding="utf-8")
    print(f"Generated {OUT_HTML} ({OUT_HTML.stat().st_size:,} bytes, real Gerber PCB WebP embedded, {len(payload['components'])} components)")


if __name__ == "__main__":
    main()
