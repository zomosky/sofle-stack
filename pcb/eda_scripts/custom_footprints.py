#!/usr/bin/env python3
"""Parametric EasyEDA Pro Footprint, Symbol & Device Library Generator.

Single source of truth for EVERY custom/reversible and standard SMD/THT
footprint in the Sofle RGB v2.1+ (Improved) PCB:
  - Both EasyEDA Pro live footprint creation (`LIB_Footprint` + `LIB_Symbol`
    + `LIB_Device` in the Project Library) AND the offline 2-layer router /
    pre-DRC engine (`route_and_verify.py`) consume the exact same pad, hole,
    cutout, and courtyard definitions in mm (+X right, +Y up).

Coordinate convention (matching BOTH EasyEDA Pro API and src/config.py CAD):
  - +X = right, +Y = up
  - Positive rotation = counter-clockwise (CCW) in degrees
  - PCB/Footprint API unit = 1 mil = 0.0254 mm (1 mm = 39.37007874015748 mil)
  - Schematic/Symbol API unit = 0.01 inch = 10 mil = 0.254 mm
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MM_TO_MIL = 1.0 / 0.0254  # 39.37007874015748

# EasyEDA Pro EPCB_LayerId constants
LAYER_TOP = 1
LAYER_BOTTOM = 2
LAYER_TOP_SILK = 3
LAYER_BOT_SILK = 4
LAYER_BOARD_OUTLINE = 11
LAYER_MULTI = 12


@dataclass(frozen=True)
class PadDef:
    """Single pad or NPTH drill hole inside a footprint (local mm, +X right, +Y up)."""

    pad_num: str                    # '' for mechanical NPTH holes
    layer: int                      # 1=TOP, 2=BOTTOM, 12=MULTI
    x_mm: float
    y_mm: float
    w_mm: float                     # pad copper width (or hole dia for NPTH)
    h_mm: float                     # pad copper height (or hole dia for NPTH)
    shape: str = "RECT"             # "RECT" | "ELLIPSE" | "OVAL"
    rot_deg: float = 0.0
    corner_r_mm: float = 0.0
    drill_mm: float | None = None   # circular drill diameter (mm)
    slot_len_mm: float | None = None  # if set, oval slot length (mm)
    slot_w_mm: float | None = None    # explicit oval slot X width (mm) in footprint local frame
    slot_h_mm: float | None = None    # explicit oval slot Y height (mm) in footprint local frame
    hole_rot_deg: float = 0.0
    plated: bool = True             # False -> NPTH (metallization=false)


@dataclass(frozen=True)
class CutoutDef:
    """Rectangular board cutout (e.g. SK6812MINI-E reverse-mount LED window)."""

    cx_mm: float
    cy_mm: float
    w_mm: float
    h_mm: float
    rot_deg: float = 0.0
    corner_r_mm: float = 0.15


@dataclass(frozen=True)
class SilkLineDef:
    """Silkscreen line segment in footprint local mm."""

    x1_mm: float
    y1_mm: float
    x2_mm: float
    y2_mm: float
    layer: int = LAYER_TOP_SILK
    width_mm: float = 0.15


@dataclass(frozen=True)
class SymPinDef:
    """Schematic symbol pin definition (0.01 inch = 10 mil units)."""

    pin_num: str
    pin_name: str
    x: int              # pin tip connection point in 10mil units (grid of 10)
    y: int
    rotation: int       # 0 (extends right into body), 90 (up), 180 (left), 270 (down)
    length: int = 20
    pin_type: str = "Passive"  # "Passive" | "IN" | "OUT" | "BI" | "Power" | "Ground"


@dataclass
class DeviceTemplate:
    """Complete parametric Library Device (Symbol + Footprint + BOM metadata)."""

    key: str                        # canonical footprint/device lookup key
    device_name: str
    footprint_name: str
    symbol_name: str
    designator_prefix: str          # e.g. "SW?", "D?", "R?", "C?", "U?", "J?"
    default_value: str
    description: str
    lcsc_id: str = ""
    pads: list[PadDef] = field(default_factory=list)
    cutouts: list[CutoutDef] = field(default_factory=list)
    silk_lines: list[SilkLineDef] = field(default_factory=list)
    sym_pins: list[SymPinDef] = field(default_factory=list)
    sym_box: tuple[int, int, int, int] = (-40, 40, 80, 80)  # topLeftX, topLeftY, width, height (10mil)
    courtyard_mm: tuple[float, float] = (4.0, 4.0)          # nominal (W, H) mm for offline check


def _rect_silk(w: float, h: float, cx: float = 0.0, cy: float = 0.0, layer: int = LAYER_TOP_SILK) -> list[SilkLineDef]:
    hw, hh = w / 2.0, h / 2.0
    x0, x1 = cx - hw, cx + hw
    y0, y1 = cy - hh, cy + hh
    return [
        SilkLineDef(x0, y0, x1, y0, layer),
        SilkLineDef(x1, y0, x1, y1, layer),
        SilkLineDef(x1, y1, x0, y1, layer),
        SilkLineDef(x0, y1, x0, y0, layer),
    ]


def _make_kailh_mx_5pin_reversible(include_led: bool = True) -> DeviceTemplate:
    """Kailh MX 5-pin reversible hot-swap socket (+ optional integrated SK6812MINI-E window).

    Converted cleanly from SofleKeyboard.kicad_pcb `SK6812MINI_and_cherry` (KiCad Y-down -> EasyEDA Y-up):
      - Center stem hole: (0, 0) Φ4.1 mm NPTH
      - 5-pin MX PCB-mount locator holes: (±5.08, 0) Φ1.9 mm NPTH
      - Kailh hot-swap socket plastic peg holes (mirrored L/R): (±2.54, +5.08) and (±3.81, +2.54) Φ3.0 mm NPTH
      - Kailh hot-swap SMD pads (reversible Top+Bottom):
          Pin 5 (diode side):  (+7.0, +2.58) TOP, (-7.0, +2.58) BOT, 2.5 x 2.0 mm
          Pin 6 (col side):    (-5.7, +5.12) TOP, (+5.7, +5.12) BOT, 2.5 x 2.0 mm
      - Optional integrated SK6812MINI-E reverse-mount LED at (0, -5.5):
          Window cutout: 3.5 x 2.8 mm centered at (0, -5.5)
          Pads (reversible Top+Bottom, verified against Sofle RGB v2.1):
            Pin 1 (DIN):  (-2.4, -4.625) BOT, (-2.4, -6.375) TOP
            Pin 2 (GND):  (-2.4, -6.375) BOT, (-2.4, -4.625) TOP
            Pin 3 (DOUT): (+2.4, -6.375) BOT, (+2.4, -4.625) TOP
            Pin 4 (VDD):  (+2.4, -4.625) BOT, (+2.4, -6.375) TOP
    """
    pads = [
        # Mechanical NPTH holes
        PadDef("", LAYER_MULTI, 0.0, 0.0, 4.1, 4.1, "ELLIPSE", drill_mm=4.1, plated=False),
        PadDef("", LAYER_MULTI, -5.08, 0.0, 1.9, 1.9, "ELLIPSE", drill_mm=1.9, plated=False),
        PadDef("", LAYER_MULTI, 5.08, 0.0, 1.9, 1.9, "ELLIPSE", drill_mm=1.9, plated=False),
        PadDef("", LAYER_MULTI, -2.54, 5.08, 3.0, 3.0, "ELLIPSE", drill_mm=3.0, plated=False),
        PadDef("", LAYER_MULTI, 2.54, 5.08, 3.0, 3.0, "ELLIPSE", drill_mm=3.0, plated=False),
        PadDef("", LAYER_MULTI, -3.81, 2.54, 3.0, 3.0, "ELLIPSE", drill_mm=3.0, plated=False),
        PadDef("", LAYER_MULTI, 3.81, 2.54, 3.0, 3.0, "ELLIPSE", drill_mm=3.0, plated=False),
        # Kailh hot-swap SMD pads (mirrored Top & Bottom)
        PadDef("5", LAYER_TOP, 7.0, 2.58, 2.4, 2.0, "RECT"),
        PadDef("5", LAYER_BOTTOM, -7.0, 2.58, 2.4, 2.0, "RECT"),
        PadDef("6", LAYER_TOP, -5.7, 5.12, 2.4, 2.0, "RECT"),
        PadDef("6", LAYER_BOTTOM, 5.7, 5.12, 2.4, 2.0, "RECT"),
    ]
    cutouts: list[CutoutDef] = []
    if include_led:
        pads.extend([
            # SK6812MINI-E reverse-mount pads (Bottom & Top)
            PadDef("1", LAYER_BOTTOM, -2.4, -4.625, 1.6, 1.0, "RECT"),
            PadDef("2", LAYER_BOTTOM, -2.4, -6.375, 1.6, 1.0, "RECT"),
            PadDef("3", LAYER_BOTTOM, 2.4, -6.375, 1.6, 1.0, "RECT"),
            PadDef("4", LAYER_BOTTOM, 2.4, -4.625, 1.6, 1.0, "RECT"),
            PadDef("1", LAYER_TOP, -2.4, -6.375, 1.6, 1.0, "RECT"),
            PadDef("2", LAYER_TOP, -2.4, -4.625, 1.6, 1.0, "RECT"),
            PadDef("3", LAYER_TOP, 2.4, -4.625, 1.6, 1.0, "RECT"),
            PadDef("4", LAYER_TOP, 2.4, -6.375, 1.6, 1.0, "RECT"),
        ])
        cutouts.append(CutoutDef(0.0, -5.5, 3.5, 2.8, corner_r_mm=0.2))
        sym_pins = [
            SymPinDef("6", "COL", -60, 20, 0, 20, "Passive"),
            SymPinDef("5", "SW", 60, 20, 180, 20, "Passive"),
            SymPinDef("4", "VDD", -60, -10, 0, 20, "Power"),
            SymPinDef("1", "DIN", -60, -30, 0, 20, "IN"),
            SymPinDef("3", "DOUT", 60, -30, 180, 20, "OUT"),
            SymPinDef("2", "GND", 60, -10, 180, 20, "Ground"),
        ]
        sym_box = (-40, 40, 80, 90)
        key = "Kailh_MX_5Pin_SK6812MINIE_Rev"
        name = "MX_5PIN_SK6812MINIE_REV"
        desc = "Reversible 5-pin Kailh MX Hot-Swap + SK6812MINI-E Cutout"
    else:
        sym_pins = [
            SymPinDef("1", "COL", -50, 0, 0, 20, "Passive"),
            SymPinDef("2", "SW", 50, 0, 180, 20, "Passive"),
        ]
        # Rename pads 5->2, 6->1 for switch-only variant
        pads = [
            PadDef(
                "2" if p.pad_num == "5" else ("1" if p.pad_num == "6" else p.pad_num),
                p.layer, p.x_mm, p.y_mm, p.w_mm, p.h_mm, p.shape, p.rot_deg,
                p.corner_r_mm, p.drill_mm, p.slot_len_mm, p.hole_rot_deg, p.plated,
            )
            for p in pads
        ]
        sym_box = (-30, 20, 60, 40)
        key = "Kailh_MX_5Pin_Hotswap_Rev"
        name = "KAILH_MX_5PIN_HOTSWAP_REV"
        desc = "Reversible 5-pin Kailh MX Hot-Swap Socket (CPG151101S11)"

    silk = _rect_silk(14.0, 14.0, 0.0, 0.0, LAYER_TOP_SILK) + _rect_silk(14.0, 14.0, 0.0, 0.0, LAYER_BOT_SILK)
    return DeviceTemplate(
        key=key,
        device_name=name,
        footprint_name=key,
        symbol_name=f"SYM_{key}",
        designator_prefix="SW?",
        default_value="MX_5PIN_HS",
        description=desc,
        lcsc_id="C2803349",
        pads=pads,
        cutouts=cutouts,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=sym_box,
        courtyard_mm=(16.5, 14.5),
    )


def _make_sk6812mini_e_standalone() -> DeviceTemplate:
    """Standalone reversible SK6812MINI-E reverse-mount LED with 3.5x2.8 mm cutout.

    Pinout (standard SK6812MINI-E):
      1 = VDD, 2 = DOUT, 3 = GND, 4 = DIN
    (Note: in Sofle original schematic, SK6812MINI pin numbering was 1=DIN, 2=GND, 3=DOUT, 4=VDD.
    We provide BOTH standard SK6812MINI-E and Sofle-numbered variants so spec-architect's exact
    pin mapping matches 100%.)
    """
    pads = [
        # Bottom-mount pads (LED sits on bottom shining up through 3.5x2.8 window)
        PadDef("1", LAYER_BOTTOM, -2.4, 0.875, 1.6, 1.0, "RECT"),
        PadDef("2", LAYER_BOTTOM, -2.4, -0.875, 1.6, 1.0, "RECT"),
        PadDef("3", LAYER_BOTTOM, 2.4, -0.875, 1.6, 1.0, "RECT"),
        PadDef("4", LAYER_BOTTOM, 2.4, 0.875, 1.6, 1.0, "RECT"),
        # Top-mount reversible mirror pads
        PadDef("1", LAYER_TOP, -2.4, -0.875, 1.6, 1.0, "RECT"),
        PadDef("2", LAYER_TOP, -2.4, 0.875, 1.6, 1.0, "RECT"),
        PadDef("3", LAYER_TOP, 2.4, 0.875, 1.6, 1.0, "RECT"),
        PadDef("4", LAYER_TOP, 2.4, -0.875, 1.6, 1.0, "RECT"),
    ]
    cutouts = [CutoutDef(0.0, 0.0, 3.5, 2.8, corner_r_mm=0.2)]
    silk = _rect_silk(5.8, 3.4, 0.0, 0.0, LAYER_TOP_SILK) + _rect_silk(5.8, 3.4, 0.0, 0.0, LAYER_BOT_SILK)
    sym_pins = [
        SymPinDef("4", "VDD", -50, 10, 0, 20, "Power"),
        SymPinDef("1", "DIN", -50, -10, 0, 20, "IN"),
        SymPinDef("3", "DOUT", 50, -10, 180, 20, "OUT"),
        SymPinDef("2", "GND", 50, 10, 180, 20, "Ground"),
    ]
    return DeviceTemplate(
        key="SK6812MINI-E_Cutout_Rev",
        device_name="SK6812MINI-E_REV",
        footprint_name="SK6812MINI-E_Cutout_Rev",
        symbol_name="SYM_SK6812MINI_E",
        designator_prefix="LED?",
        default_value="SK6812MINI-E",
        description="SK6812MINI-E Reverse-Mount RGB LED with 3.5x2.8mm PCB Cutout (Reversible)",
        lcsc_id="C5149201",
        pads=pads,
        cutouts=cutouts,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=(-30, 30, 60, 60),
        courtyard_mm=(6.4, 3.8),
    )


def _make_promicro_reversible() -> DeviceTemplate:
    """Reversible 24-pin Pro Micro / nice!nano v2 / SuperMini nRF52840 (48 staggered PTH pads).

    Exact pad positions matched to SofleKeyboard.kicad_pcb `ProMicro` (KiCad Y-down -> EasyEDA Y-up).
    """
    pads: list[PadDef] = []
    # Set B (normal side): pins 1..12 on left (x=-8.82), pins 24..13 on right (x=+6.42)
    for k in range(12):
        y_eda = round(14.77 - 2.54 * k, 4)
        pads.append(PadDef(str(k + 1), LAYER_MULTI, -8.82, y_eda, 1.524, 1.524, "ELLIPSE", drill_mm=0.8128, plated=True))
        pads.append(PadDef(str(24 - k), LAYER_MULTI, 6.42, y_eda, 1.524, 1.524, "ELLIPSE", drill_mm=0.8128, plated=True))
    # Set A (flipped side): pins 1..12 on right (x=+7.7188), pins 24..13 on left (x=-7.5212)
    for k in range(12):
        y_eda = round(13.5743 - 2.54 * k, 4)
        pads.append(PadDef(str(k + 1), LAYER_MULTI, 7.7188, y_eda, 1.524, 1.524, "ELLIPSE", drill_mm=0.8128, plated=True))
        pads.append(PadDef(str(24 - k), LAYER_MULTI, -7.5212, y_eda, 1.524, 1.524, "ELLIPSE", drill_mm=0.8128, plated=True))

    pin_names_left = [
        ("1", "TX/D1/LED"), ("2", "RX/D0/DATA"), ("3", "GND"), ("4", "GND"),
        ("5", "D2/SDA"), ("6", "D3/SCL"), ("7", "D4/HAND"), ("8", "D5/ROW0"),
        ("9", "D6/ROW1"), ("10", "D7/ROW2"), ("11", "D8/ROW3"), ("12", "D9/ROW4"),
    ]
    pin_names_right = [
        ("24", "RAW"), ("23", "GND"), ("22", "RST"), ("21", "VCC"),
        ("20", "A3/ENCA"), ("19", "A2/ENCB"), ("18", "A1/COL0"), ("17", "A0/COL1"),
        ("16", "D15/COL2"), ("15", "D14/COL3"), ("14", "D16/COL4"), ("13", "D10/ENC_SW"),
    ]
    sym_pins: list[SymPinDef] = []
    for i, (num, nm) in enumerate(pin_names_left):
        y = 110 - i * 20
        sym_pins.append(SymPinDef(num, nm, -90, y, 0, 20, "BI"))
    for i, (num, nm) in enumerate(pin_names_right):
        y = 110 - i * 20
        sym_pins.append(SymPinDef(num, nm, 90, y, 180, 20, "BI"))

    silk = _rect_silk(18.2, 33.5, -0.55, 0.2, LAYER_TOP_SILK) + _rect_silk(18.2, 33.5, -0.55, 0.2, LAYER_BOT_SILK)
    return DeviceTemplate(
        key="ProMicro_Reversible",
        device_name="ProMicro_nRF52840_Rev",
        footprint_name="ProMicro_Reversible",
        symbol_name="SYM_ProMicro_24P",
        designator_prefix="U?",
        default_value="ProMicro/nice!nano",
        description="Reversible 24-pin Pro Micro / nice!nano v2 / SuperMini nRF52840",
        pads=pads,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=(-70, 130, 140, 260),
        courtyard_mm=(19.0, 34.0),
    )


def _make_promicro_reversible_v4() -> DeviceTemplate:
    """v4-shell-compliant symmetric reversible 24-pin Pro Micro / nice!nano v2.

    Eliminates the legacy -0.15 mm Left-Half wall collision (shell_v4_constraints.json):
      - Origin at (18.20, 91.00) mm (controller cavity center X=18.20)
      - F.Cu (Right-Half) cx=-0.45 -> cols X=-8.07 (10.13) & +7.17 (25.37), Y=14.59 - 2.54*k
      - B.Cu (Left-Half)  cx=+0.45 -> cols X=+8.07 (26.27) & -7.17 (11.03), Y=13.32 - 2.54*k
      - ΔX=0.90, ΔY=1.27, drill Φ0.85 mm, pad Φ1.35 mm -> pad-to-pad clearance 0.2066 mm!
    """
    pads: list[PadDef] = []
    # Right-half (F.Cu) set: pins 1..12 on left (-8.07), pins 24..13 on right (+7.17)
    for k in range(12):
        y_eda = round(14.59 - 2.54 * k, 4)
        pads.append(PadDef(str(k + 1), LAYER_MULTI, -8.07, y_eda, 1.35, 1.35, "ELLIPSE", drill_mm=0.85, plated=True))
        pads.append(PadDef(str(24 - k), LAYER_MULTI, 7.17, y_eda, 1.35, 1.35, "ELLIPSE", drill_mm=0.85, plated=True))
    # Left-half (B.Cu) set: pins 1..12 on right (+8.07), pins 24..13 on left (-7.17)
    for k in range(12):
        y_eda = round(13.32 - 2.54 * k, 4)
        pads.append(PadDef(str(k + 1), LAYER_MULTI, 8.07, y_eda, 1.35, 1.35, "ELLIPSE", drill_mm=0.85, plated=True))
        pads.append(PadDef(str(24 - k), LAYER_MULTI, -7.17, y_eda, 1.35, 1.35, "ELLIPSE", drill_mm=0.85, plated=True))

    pin_names_left = [
        ("1", "TX/D1/LED"), ("2", "RX/D0/DATA"), ("3", "GND"), ("4", "GND"),
        ("5", "D2/SDA"), ("6", "D3/SCL"), ("7", "D4/HAND"), ("8", "D5/ROW0"),
        ("9", "D6/ROW1"), ("10", "D7/ROW2"), ("11", "D8/ROW3"), ("12", "D9/ROW4"),
    ]
    pin_names_right = [
        ("24", "RAW"), ("23", "GND"), ("22", "RST"), ("21", "VCC"),
        ("20", "A3/ENCA"), ("19", "A2/ENCB"), ("18", "A1/COL0"), ("17", "A0/COL1"),
        ("16", "D15/COL2"), ("15", "D14/COL3"), ("14", "D16/COL4"), ("13", "D10/ENC_SW"),
    ]
    sym_pins: list[SymPinDef] = []
    for i, (num, nm) in enumerate(pin_names_left):
        sym_pins.append(SymPinDef(num, nm, -90, 110 - i * 20, 0, 20, "BI"))
    for i, (num, nm) in enumerate(pin_names_right):
        sym_pins.append(SymPinDef(num, nm, 90, 110 - i * 20, 180, 20, "BI"))

    silk = _rect_silk(18.0, 33.3, -0.45, 0.5, LAYER_TOP_SILK) + _rect_silk(18.0, 33.3, 0.45, -0.5, LAYER_BOT_SILK)
    return DeviceTemplate(
        key="ProMicro_Reversible_v4",
        device_name="ProMicro_nRF52840_Rev_v4",
        footprint_name="ProMicro_Reversible_v4",
        symbol_name="SYM_ProMicro_24P_v4",
        designator_prefix="U?",
        default_value="ProMicro/nice!nano",
        description="Symmetric Reversible 24-pin Pro Micro / nice!nano v2 (v4 Shell Safe ΔX=0.90, ΔY=1.27)",
        pads=pads,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=(-70, 130, 140, 260),
        courtyard_mm=(18.9, 34.0),
    )


def _make_ec11_encoder() -> DeviceTemplate:
    """Alps EC11E vertical rotary encoder with switch (exact Sofle coordinates)."""
    pads = [
        PadDef("A", LAYER_MULTI, -7.5, 2.5, 2.0, 2.0, "ELLIPSE", drill_mm=1.0, plated=True),
        PadDef("C", LAYER_MULTI, -7.5, 0.0, 2.0, 2.0, "ELLIPSE", drill_mm=1.0, plated=True),
        PadDef("B", LAYER_MULTI, -7.5, -2.5, 2.0, 2.0, "ELLIPSE", drill_mm=1.0, plated=True),
        PadDef("S1", LAYER_MULTI, 7.0, -2.5, 2.0, 2.0, "ELLIPSE", drill_mm=1.0, plated=True),
        PadDef("S2", LAYER_MULTI, 7.0, 2.5, 2.0, 2.0, "ELLIPSE", drill_mm=1.0, plated=True),
        # Mechanical mounting tabs (plated oval slots)
        PadDef("MP", LAYER_MULTI, 0.0, 5.6, 3.2, 2.0, "RECT", drill_mm=1.5, slot_len_mm=2.8, plated=True),
        PadDef("MP", LAYER_MULTI, 0.0, -5.6, 3.2, 2.0, "RECT", drill_mm=1.5, slot_len_mm=2.8, plated=True),
    ]
    sym_pins = [
        SymPinDef("A", "A", -60, 20, 0, 20, "Passive"),
        SymPinDef("C", "C", -60, 0, 0, 20, "Passive"),
        SymPinDef("B", "B", -60, -20, 0, 20, "Passive"),
        SymPinDef("S1", "S1", 60, 10, 180, 20, "Passive"),
        SymPinDef("S2", "S2", 60, -10, 180, 20, "Passive"),
        SymPinDef("MP", "SHLD", 0, -50, 90, 20, "Passive"),
    ]
    silk = _rect_silk(12.2, 12.6, 0.0, 0.0, LAYER_TOP_SILK) + _rect_silk(12.2, 12.6, 0.0, 0.0, LAYER_BOT_SILK)
    return DeviceTemplate(
        key="EC11E_Encoder",
        device_name="EC11E_Encoder",
        footprint_name="EC11E_Encoder",
        symbol_name="SYM_EC11E",
        designator_prefix="SW?",
        default_value="EC11E",
        description="Alps EC11E Vertical Rotary Encoder with Push Switch",
        lcsc_id="C470667",
        pads=pads,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=(-40, 35, 80, 70),
        courtyard_mm=(17.0, 13.5),
    )


def _make_mj4pp9_trrs() -> DeviceTemplate:
    """Reversible MJ-4PP-9 3.5mm TRRS Jack (exact Sofle pad geometry, Y-flipped to EasyEDA +Y up)."""
    pads = [
        # NPTH plastic alignment pegs
        PadDef("", LAYER_MULTI, -1.75, -8.5, 1.2, 1.2, "ELLIPSE", drill_mm=1.2, plated=False),
        PadDef("", LAYER_MULTI, -1.75, -1.5, 1.2, 1.2, "ELLIPSE", drill_mm=1.2, plated=False),
        PadDef("", LAYER_MULTI, 0.0, -1.5, 1.2, 1.2, "ELLIPSE", drill_mm=1.2, plated=False),
        PadDef("", LAYER_MULTI, 0.0, -8.5, 1.2, 1.2, "ELLIPSE", drill_mm=1.2, plated=False),
        # Side A PTH oval slots (KiCad: size=[1.7, 2.5], drill oval 1.0x1.5)
        PadDef("1", LAYER_MULTI, -3.85, -10.3, 1.7, 2.5, "OVAL", drill_mm=1.0, slot_len_mm=1.5, hole_rot_deg=90.0, plated=True),
        PadDef("2", LAYER_MULTI, -3.85, -6.3, 1.7, 2.5, "OVAL", drill_mm=1.0, slot_len_mm=1.5, hole_rot_deg=90.0, plated=True),
        PadDef("3", LAYER_MULTI, -3.85, -3.3, 1.7, 2.5, "OVAL", drill_mm=1.0, slot_len_mm=1.5, hole_rot_deg=90.0, plated=True),
        PadDef("4", LAYER_MULTI, 0.35, -11.8, 1.7, 2.5, "OVAL", drill_mm=1.0, slot_len_mm=1.5, hole_rot_deg=90.0, plated=True),
        # Side B mirrored PTH oval slots
        PadDef("1", LAYER_MULTI, 2.1, -10.3, 1.7, 2.5, "OVAL", drill_mm=1.0, slot_len_mm=1.5, hole_rot_deg=90.0, plated=True),
        PadDef("2", LAYER_MULTI, 2.1, -6.3, 1.7, 2.5, "OVAL", drill_mm=1.0, slot_len_mm=1.5, hole_rot_deg=90.0, plated=True),
        PadDef("3", LAYER_MULTI, 2.1, -3.3, 1.7, 2.5, "OVAL", drill_mm=1.0, slot_len_mm=1.5, hole_rot_deg=90.0, plated=True),
        PadDef("4", LAYER_MULTI, -2.1, -11.8, 1.7, 2.5, "OVAL", drill_mm=1.0, slot_len_mm=1.5, hole_rot_deg=90.0, plated=True),
    ]
    sym_pins = [
        SymPinDef("1", "TIP/VCC", 50, 30, 180, 20, "Passive"),
        SymPinDef("2", "RING1/GND", 50, 10, 180, 20, "Passive"),
        SymPinDef("3", "RING2/DATA", 50, -10, 180, 20, "Passive"),
        SymPinDef("4", "SLEEVE/CLK", 50, -30, 180, 20, "Passive"),
    ]
    silk = _rect_silk(6.5, 13.0, -0.875, -6.5, LAYER_TOP_SILK) + _rect_silk(6.5, 13.0, -0.875, -6.5, LAYER_BOT_SILK)
    return DeviceTemplate(
        key="MJ-4PP-9_TRRS",
        device_name="MJ-4PP-9_TRRS_REV",
        footprint_name="MJ-4PP-9_TRRS",
        symbol_name="SYM_TRRS_4P",
        designator_prefix="J?",
        default_value="MJ-4PP-9",
        description="Reversible PJ-320A / MJ-4PP-9 3.5mm 4-Pole TRRS Jack",
        lcsc_id="C95562",
        pads=pads,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=(-30, 45, 60, 90),
        courtyard_mm=(8.0, 14.5),
    )


def _make_mj4pp9_trrs_coaxial() -> DeviceTemplate:
    """v4-shell-compliant coaxial reversible MJ-4PP-9 3.5mm TRRS Jack (Y=59.35 both halves!).

    Origin at inner face center (5.90, 59.35), rot=0:
      - Shared NPTH alignment pegs at (1.50, 0.0) -> (7.40, 59.35) and (8.50, 0.0) -> (14.40, 59.35) Φ1.20
      - Signal PTH holes Φ1.00 mm, oval pads 1.30(X) x 1.80(Y) mm -> Pin1(10.30) to Pin4(11.80) gap 0.20 mm!
      - Both halves concentric at Y=59.35 -> 0.80 mm radial clearance to Φ10.0 shell bore!
    """
    pads = [
        PadDef("", LAYER_MULTI, 1.50, 0.0, 1.20, 1.20, "ELLIPSE", drill_mm=1.20, plated=False),
        PadDef("", LAYER_MULTI, 8.50, 0.0, 1.20, 1.20, "ELLIPSE", drill_mm=1.20, plated=False),
        # Side A (installed top = F.Cu)
        PadDef("3", LAYER_MULTI, 3.30, -2.10, 1.30, 1.80, "OVAL", drill_mm=1.00, plated=True),
        PadDef("2", LAYER_MULTI, 6.30, -2.10, 1.30, 1.80, "OVAL", drill_mm=1.00, plated=True),
        PadDef("1", LAYER_MULTI, 10.30, -2.10, 1.30, 1.80, "OVAL", drill_mm=1.00, plated=True),
        PadDef("4", LAYER_MULTI, 11.80, 2.10, 1.30, 1.80, "OVAL", drill_mm=1.00, plated=True),
        # Side B (installed top = B.Cu, coaxial mirror across Y=0)
        PadDef("3", LAYER_MULTI, 3.30, 2.10, 1.30, 1.80, "OVAL", drill_mm=1.00, plated=True),
        PadDef("2", LAYER_MULTI, 6.30, 2.10, 1.30, 1.80, "OVAL", drill_mm=1.00, plated=True),
        PadDef("1", LAYER_MULTI, 10.30, 2.10, 1.30, 1.80, "OVAL", drill_mm=1.00, plated=True),
        PadDef("4", LAYER_MULTI, 11.80, -2.10, 1.30, 1.80, "OVAL", drill_mm=1.00, plated=True),
    ]
    sym_pins = [
        SymPinDef("1", "TIP/VCC", 50, 30, 180, 20, "Passive"),
        SymPinDef("2", "RING1/GND", 50, 10, 180, 20, "Passive"),
        SymPinDef("3", "RING2/DATA", 50, -10, 180, 20, "Passive"),
        SymPinDef("4", "SLEEVE/CLK", 50, -30, 180, 20, "Passive"),
    ]
    silk = _rect_silk(12.0, 6.0, 6.0, 0.0, LAYER_TOP_SILK) + _rect_silk(12.0, 6.0, 6.0, 0.0, LAYER_BOT_SILK)
    return DeviceTemplate(
        key="MJ-4PP-9_TRRS_Coaxial",
        device_name="MJ-4PP-9_TRRS_Coaxial",
        footprint_name="MJ-4PP-9_TRRS_Coaxial",
        symbol_name="SYM_TRRS_4P_COAX",
        designator_prefix="J?",
        default_value="MJ-4PP-9",
        description="Coaxial Reversible MJ-4PP-9 3.5mm TRRS Jack (Y=59.35 Both Halves, v4 Shell Safe)",
        lcsc_id="C95562",
        pads=pads,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=(-30, 45, 60, 90),
        courtyard_mm=(13.0, 6.8),
    )


def _make_oled_5pin(cs_side: str = "right") -> DeviceTemplate:
    """5-pin OLED / nice!view header (4 original SSD1306 pins at x=0, 2.54, 5.08, 7.62 + pin 5 CS)."""
    cs_x = 10.16 if cs_side == "right" else -2.54
    pads = [
        PadDef("1", LAYER_MULTI, 0.0, 0.0, 1.50, 1.50, "RECT", drill_mm=0.90, plated=True),
        PadDef("2", LAYER_MULTI, 2.54, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
        PadDef("3", LAYER_MULTI, 5.08, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
        PadDef("4", LAYER_MULTI, 7.62, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
        PadDef("5", LAYER_MULTI, cs_x, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
    ]
    sym_pins = [
        SymPinDef("1", "P1/GND", -50, 40, 0, 20, "Passive"),
        SymPinDef("2", "P2/VCC", -50, 20, 0, 20, "Passive"),
        SymPinDef("3", "P3/SCL", -50, 0, 0, 20, "Passive"),
        SymPinDef("4", "P4/SDA", -50, -20, 0, 20, "Passive"),
        SymPinDef("5", "P5/CS", -50, -40, 0, 20, "Passive"),
    ]
    cx = (min(p.x_mm for p in pads) + max(p.x_mm for p in pads)) / 2.0
    silk = _rect_silk(13.0, 2.6, cx, 0.0, LAYER_TOP_SILK) + _rect_silk(13.0, 2.6, cx, 0.0, LAYER_BOT_SILK)
    return DeviceTemplate(
        key="OLED_5P_NiceView",
        device_name="OLED_5P_NiceView",
        footprint_name="OLED_5P_NiceView",
        symbol_name="SYM_OLED_5P",
        designator_prefix="J?",
        default_value="OLED/nice!view 5P",
        description="5-Pin 2.54mm Header (SSD1306 4P compatible + Pin 5 CS for nice!view)",
        lcsc_id="C2685143",
        pads=pads,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=(-30, 55, 70, 110),
        courtyard_mm=(13.2, 2.8),
    )


def _make_oled_6pin_reversible() -> DeviceTemplate:
    """Reversible 6-pin OLED / nice!view header (4 original SSD1306 pins + CS_L + CS_R).

    Origin at Pin 1 (14.60, 72.15):
      - Pin 5 (CS_L): -2.54 -> 12.06 mm (Left-Half nice!view CS)
      - Pin 1..4: 0.00, 2.54, 5.08, 7.62 -> 14.60, 17.14, 19.68, 22.22 mm (SSD1306 4P compatible)
      - Pin 6 (CS_R): +10.16 -> 24.76 mm (Right-Half nice!view CS)
    """
    pads = [
        PadDef("5", LAYER_MULTI, -2.54, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
        PadDef("1", LAYER_MULTI, 0.00, 0.0, 1.50, 1.50, "RECT", drill_mm=0.90, plated=True),
        PadDef("2", LAYER_MULTI, 2.54, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
        PadDef("3", LAYER_MULTI, 5.08, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
        PadDef("4", LAYER_MULTI, 7.62, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
        PadDef("6", LAYER_MULTI, 10.16, 0.0, 1.50, 1.50, "ELLIPSE", drill_mm=0.90, plated=True),
    ]
    sym_pins = [
        SymPinDef("5", "CS_L", -50, 50, 0, 20, "Passive"),
        SymPinDef("1", "P1", -50, 30, 0, 20, "Passive"),
        SymPinDef("2", "P2", -50, 10, 0, 20, "Passive"),
        SymPinDef("3", "P3", -50, -10, 0, 20, "Passive"),
        SymPinDef("4", "P4", -50, -30, 0, 20, "Passive"),
        SymPinDef("6", "CS_R", -50, -50, 0, 20, "Passive"),
    ]
    silk = _rect_silk(15.4, 2.6, 3.81, 0.0, LAYER_TOP_SILK) + _rect_silk(15.4, 2.6, 3.81, 0.0, LAYER_BOT_SILK)
    return DeviceTemplate(
        key="OLED_6P_NiceView_Rev",
        device_name="OLED_6P_NiceView_Rev",
        footprint_name="OLED_6P_NiceView_Rev",
        symbol_name="SYM_OLED_6P_REV",
        designator_prefix="J?",
        default_value="OLED/nice!view 6P",
        description="Reversible 6-Pin 2.54mm Header (4P SSD1306 + CS_L/CS_R for Left/Right nice!view)",
        lcsc_id="C2685143",
        pads=pads,
        silk_lines=silk,
        sym_pins=sym_pins,
        sym_box=(-30, 65, 70, 130),
        courtyard_mm=(15.6, 2.8),
    )


def _make_standard_devices() -> dict[str, DeviceTemplate]:
    """Build all built-in device templates keyed by canonical footprint name."""
    devs: dict[str, DeviceTemplate] = {}

    def reg(t: DeviceTemplate) -> None:
        devs[t.key] = t

    reg(_make_kailh_mx_5pin_reversible(include_led=True))
    reg(_make_kailh_mx_5pin_reversible(include_led=False))
    reg(_make_sk6812mini_e_standalone())
    reg(_make_promicro_reversible())
    reg(_make_promicro_reversible_v4())
    reg(_make_ec11_encoder())
    reg(_make_mj4pp9_trrs())
    reg(_make_mj4pp9_trrs_coaxial())
    reg(_make_oled_5pin(cs_side="right"))
    reg(_make_oled_6pin_reversible())

    # SOD-123 Diode (1N4148W) — single-sided SMD (placed on Bottom or Top per spec)
    reg(DeviceTemplate(
        key="D_SOD-123",
        device_name="1N4148W_SOD123",
        footprint_name="D_SOD-123",
        symbol_name="SYM_DIODE",
        designator_prefix="D?",
        default_value="1N4148W",
        description="SOD-123 Fast Switching Diode (Pin 1 = Cathode K, Pin 2 = Anode A)",
        lcsc_id="C81598",
        pads=[
            PadDef("1", LAYER_TOP, -1.65, 0.0, 1.0, 1.2, "RECT"),
            PadDef("2", LAYER_TOP, 1.65, 0.0, 1.0, 1.2, "RECT"),
        ],
        silk_lines=_rect_silk(2.8, 1.7, 0.0, 0.0, LAYER_TOP_SILK) + [SilkLineDef(-0.9, -0.85, -0.9, 0.85, LAYER_TOP_SILK, 0.25)],
        sym_pins=[
            SymPinDef("2", "A", -40, 0, 0, 20, "Passive"),
            SymPinDef("1", "K", 40, 0, 180, 20, "Passive"),
        ],
        sym_box=(-20, 15, 40, 30),
        courtyard_mm=(4.6, 2.0),
    ))

    # Reversible dual-sided SOD-123 Diode (pads on BOTH Top & Bottom at identical XY)
    reg(DeviceTemplate(
        key="D_SOD-123_Rev",
        device_name="1N4148W_SOD123_REV",
        footprint_name="D_SOD-123_Rev",
        symbol_name="SYM_DIODE_REV",
        designator_prefix="D?",
        default_value="1N4148W",
        description="Reversible Dual-Sided SOD-123 Diode (Pin 1 = Cathode K, Pin 2 = Anode A)",
        lcsc_id="C81598",
        pads=[
            PadDef("1", LAYER_TOP, -1.65, 0.0, 1.0, 1.2, "RECT"),
            PadDef("2", LAYER_TOP, 1.65, 0.0, 1.0, 1.2, "RECT"),
            PadDef("1", LAYER_BOTTOM, -1.65, 0.0, 1.0, 1.2, "RECT"),
            PadDef("2", LAYER_BOTTOM, 1.65, 0.0, 1.0, 1.2, "RECT"),
        ],
        silk_lines=(
            _rect_silk(2.8, 1.7, 0.0, 0.0, LAYER_TOP_SILK)
            + _rect_silk(2.8, 1.7, 0.0, 0.0, LAYER_BOT_SILK)
            + [SilkLineDef(-0.9, -0.85, -0.9, 0.85, LAYER_TOP_SILK, 0.25)]
            + [SilkLineDef(-0.9, -0.85, -0.9, 0.85, LAYER_BOT_SILK, 0.25)]
        ),
        sym_pins=[
            SymPinDef("2", "A", -40, 0, 0, 20, "Passive"),
            SymPinDef("1", "K", 40, 0, 180, 20, "Passive"),
        ],
        sym_box=(-20, 15, 40, 30),
        courtyard_mm=(4.6, 2.0),
    ))

    # 0603 Resistor
    reg(DeviceTemplate(
        key="R_0603",
        device_name="R_0603",
        footprint_name="R_0603",
        symbol_name="SYM_RES",
        designator_prefix="R?",
        default_value="10k",
        description="0603 Imperial (1608 Metric) Chip Resistor",
        lcsc_id="C25804",
        pads=[
            PadDef("1", LAYER_TOP, -0.80, 0.0, 0.85, 0.95, "RECT"),
            PadDef("2", LAYER_TOP, 0.80, 0.0, 0.85, 0.95, "RECT"),
        ],
        silk_lines=_rect_silk(2.6, 1.3, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "1", -40, 0, 0, 20, "Passive"),
            SymPinDef("2", "2", 40, 0, 180, 20, "Passive"),
        ],
        sym_box=(-20, 10, 40, 20),
        courtyard_mm=(2.8, 1.4),
    ))

    # 0603 Capacitor
    reg(DeviceTemplate(
        key="C_0603",
        device_name="C_0603",
        footprint_name="C_0603",
        symbol_name="SYM_CAP",
        designator_prefix="C?",
        default_value="100nF",
        description="0603 Imperial (1608 Metric) Ceramic Capacitor",
        lcsc_id="C14663",
        pads=[
            PadDef("1", LAYER_TOP, -0.80, 0.0, 0.85, 0.95, "RECT"),
            PadDef("2", LAYER_TOP, 0.80, 0.0, 0.85, 0.95, "RECT"),
        ],
        silk_lines=_rect_silk(2.6, 1.3, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "1", -40, 0, 0, 20, "Passive"),
            SymPinDef("2", "2", 40, 0, 180, 20, "Passive"),
        ],
        sym_box=(-20, 12, 40, 24),
        courtyard_mm=(2.8, 1.4),
    ))

    # 0805 Capacitor (10uF bulk decoupling)
    reg(DeviceTemplate(
        key="C_0805",
        device_name="C_0805",
        footprint_name="C_0805",
        symbol_name="SYM_CAP_0805",
        designator_prefix="C?",
        default_value="10uF",
        description="0805 Imperial (2012 Metric) Bulk Ceramic Capacitor",
        lcsc_id="C15850",
        pads=[
            PadDef("1", LAYER_TOP, -0.95, 0.0, 1.0, 1.35, "RECT"),
            PadDef("2", LAYER_TOP, 0.95, 0.0, 1.0, 1.35, "RECT"),
        ],
        silk_lines=_rect_silk(3.1, 1.7, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "1", -40, 0, 0, 20, "Passive"),
            SymPinDef("2", "2", 40, 0, 180, 20, "Passive"),
        ],
        sym_box=(-20, 12, 40, 24),
        courtyard_mm=(3.3, 1.8),
    ))

    # USBLC6-2SC6 ESD Protection (SOT-23-6, 0.95 mm pitch)
    reg(DeviceTemplate(
        key="SOT-23-6",
        device_name="USBLC6-2SC6",
        footprint_name="SOT-23-6",
        symbol_name="SYM_USBLC6_2SC6",
        designator_prefix="U?",
        default_value="USBLC6-2SC6",
        description="STMicro USBLC6-2SC6 Low-Capacitance ESD Protection SOT-23-6",
        lcsc_id="C7519",
        pads=[
            PadDef("1", LAYER_TOP, -0.95, -1.30, 0.60, 1.10, "RECT"),
            PadDef("2", LAYER_TOP, 0.00, -1.30, 0.60, 1.10, "RECT"),
            PadDef("3", LAYER_TOP, 0.95, -1.30, 0.60, 1.10, "RECT"),
            PadDef("4", LAYER_TOP, 0.95, 1.30, 0.60, 1.10, "RECT"),
            PadDef("5", LAYER_TOP, 0.00, 1.30, 0.60, 1.10, "RECT"),
            PadDef("6", LAYER_TOP, -0.95, 1.30, 0.60, 1.10, "RECT"),
        ],
        silk_lines=_rect_silk(3.0, 1.65, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "IO1", -60, 20, 0, 20, "BI"),
            SymPinDef("2", "GND", -60, 0, 0, 20, "Ground"),
            SymPinDef("3", "IO2", -60, -20, 0, 20, "BI"),
            SymPinDef("6", "IO1_B", 60, 20, 180, 20, "BI"),
            SymPinDef("5", "VBUS", 60, 0, 180, 20, "Power"),
            SymPinDef("4", "IO2_B", 60, -20, 180, 20, "BI"),
        ],
        sym_box=(-40, 35, 80, 70),
        courtyard_mm=(3.4, 3.8),
    ))

    # AO3401A P-MOSFET (SOT-23-3: Pin 1=G, Pin 2=S, Pin 3=D)
    reg(DeviceTemplate(
        key="SOT-23-3",
        device_name="AO3401A_SOT23",
        footprint_name="SOT-23-3",
        symbol_name="SYM_PMOS_SOT23",
        designator_prefix="Q?",
        default_value="AO3401A",
        description="AO3401A -30V -4A P-Channel MOSFET SOT-23 (1=G, 2=S, 3=D)",
        lcsc_id="C15127",
        pads=[
            PadDef("1", LAYER_TOP, -0.95, -1.10, 0.70, 1.00, "RECT"),
            PadDef("2", LAYER_TOP, 0.95, -1.10, 0.70, 1.00, "RECT"),
            PadDef("3", LAYER_TOP, 0.00, 1.10, 0.70, 1.00, "RECT"),
        ],
        silk_lines=_rect_silk(3.0, 1.4, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "G", -50, 0, 0, 20, "IN"),
            SymPinDef("2", "S", 50, 20, 180, 20, "Passive"),
            SymPinDef("3", "D", 50, -20, 180, 20, "Passive"),
        ],
        sym_box=(-30, 30, 60, 60),
        courtyard_mm=(3.4, 3.3),
    ))

    # MX1.25 2P Horizontal SMD Battery Connector (Molex PicoBlade / Jianbo 1.25mm 2P)
    reg(DeviceTemplate(
        key="MX1.25_2P_SMD",
        device_name="MX1.25-2P-SMD",
        footprint_name="MX1.25_2P_SMD",
        symbol_name="SYM_BAT_2P",
        designator_prefix="CN?",
        default_value="MX1.25-2P",
        description="Ultra-thin 1.25mm Pitch 2-Pin SMD Battery Header (Pin 1=B+, Pin 2=B-)",
        lcsc_id="C131337",
        pads=[
            PadDef("1", LAYER_TOP, -0.625, 1.85, 0.75, 1.50, "RECT"),
            PadDef("2", LAYER_TOP, 0.625, 1.85, 0.75, 1.50, "RECT"),
            PadDef("MP1", LAYER_TOP, -2.55, -0.75, 1.20, 2.20, "RECT"),
            PadDef("MP2", LAYER_TOP, 2.55, -0.75, 1.20, 2.20, "RECT"),
        ],
        silk_lines=_rect_silk(5.0, 4.5, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "B+", -50, 10, 0, 20, "Power"),
            SymPinDef("2", "B-", -50, -10, 0, 20, "Ground"),
            SymPinDef("MP1", "MP1", 50, 10, 180, 20, "Passive"),
            SymPinDef("MP2", "MP2", 50, -10, 180, 20, "Passive"),
        ],
        sym_box=(-30, 25, 60, 50),
        courtyard_mm=(6.5, 5.4),
    ))

    # MSK-12C02 / SS-12D00G3 Mini SMD 3-Pin SPDT Slide Switch (ON/OFF)
    reg(DeviceTemplate(
        key="MSK12C02_ONOFF",
        device_name="MSK12C02_ONOFF",
        footprint_name="MSK12C02_ONOFF",
        symbol_name="SYM_SPDT_SW",
        designator_prefix="SW?",
        default_value="MSK12C02",
        description="Mini 3-Pin SMD SPDT Power Slide Switch (Pin 2=COM, Pin 1/3=Throws)",
        lcsc_id="C431540",
        pads=[
            PadDef("1", LAYER_TOP, -2.25, -1.65, 0.80, 1.10, "RECT"),
            PadDef("2", LAYER_TOP, -0.75, -1.65, 0.80, 1.10, "RECT"),
            PadDef("3", LAYER_TOP, 2.25, -1.65, 0.80, 1.10, "RECT"),
            PadDef("MP", LAYER_TOP, -3.55, -0.95, 1.00, 0.90, "RECT"),
            PadDef("MP", LAYER_TOP, 3.55, -0.95, 1.00, 0.90, "RECT"),
            PadDef("MP", LAYER_TOP, -3.55, 1.05, 1.00, 0.90, "RECT"),
            PadDef("MP", LAYER_TOP, 3.55, 1.05, 1.00, 0.90, "RECT"),
            PadDef("", LAYER_MULTI, -1.50, 0.0, 0.85, 0.85, "ELLIPSE", drill_mm=0.85, plated=False),
            PadDef("", LAYER_MULTI, 1.50, 0.0, 0.85, 0.85, "ELLIPSE", drill_mm=0.85, plated=False),
        ],
        silk_lines=_rect_silk(6.7, 2.7, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "NC", -50, 20, 0, 20, "Passive"),
            SymPinDef("2", "COM", -50, 0, 0, 20, "Passive"),
            SymPinDef("3", "ON", -50, -20, 0, 20, "Passive"),
            SymPinDef("MP", "SHLD", 50, 0, 180, 20, "Passive"),
        ],
        sym_box=(-30, 30, 60, 60),
        courtyard_mm=(8.3, 4.4),
    ))

    # RSW1: 4-pin SMD tactile reset button (TS-1187A 5.1x5.1mm or 3x6mm SMD)
    reg(DeviceTemplate(
        key="RSW1_SMD_4P",
        device_name="RSW1_TS1187A_SMD",
        footprint_name="RSW1_SMD_4P",
        symbol_name="SYM_TACT_2P",
        designator_prefix="RSW?",
        default_value="TS-1187A",
        description="4-Pin SMD Tactile Reset Switch (Pins 1-2 paired, 3-4 paired -> 1=GND, 2=RESET)",
        lcsc_id="C318884",
        pads=[
            PadDef("1", LAYER_TOP, -2.85, 1.85, 1.30, 1.00, "RECT"),
            PadDef("1", LAYER_TOP, 2.85, 1.85, 1.30, 1.00, "RECT"),
            PadDef("2", LAYER_TOP, -2.85, -1.85, 1.30, 1.00, "RECT"),
            PadDef("2", LAYER_TOP, 2.85, -1.85, 1.30, 1.00, "RECT"),
        ],
        silk_lines=_rect_silk(5.1, 5.1, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "1", -40, 0, 0, 20, "Passive"),
            SymPinDef("2", "2", 40, 0, 180, 20, "Passive"),
        ],
        sym_box=(-20, 15, 40, 30),
        courtyard_mm=(7.2, 5.4),
    ))

    # Solder Jumper 2-pad (open or bridged via silk/copper)
    reg(DeviceTemplate(
        key="SJ2_Open",
        device_name="SJ2_SolderJumper",
        footprint_name="SJ2_Open",
        symbol_name="SYM_SJ2",
        designator_prefix="JP?",
        default_value="SJ2",
        description="2-Pad SMD Solder Jumper (0.25mm gap)",
        pads=[
            PadDef("1", LAYER_TOP, -0.50, 0.0, 0.70, 1.20, "RECT"),
            PadDef("2", LAYER_TOP, 0.50, 0.0, 0.70, 1.20, "RECT"),
        ],
        silk_lines=_rect_silk(2.0, 1.6, 0.0, 0.0, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "1", -40, 0, 0, 20, "Passive"),
            SymPinDef("2", "2", 40, 0, 180, 20, "Passive"),
        ],
        sym_box=(-20, 12, 40, 24),
        courtyard_mm=(2.2, 1.7),
    ))

    # High-current reversible 2-pad SMD power solder jumper (JP_BAT_RAW: default OPEN / NO)
    reg(DeviceTemplate(
        key="SJ2_Power_Open_Rev",
        device_name="SJ2_Power_Open_Rev",
        footprint_name="SJ2_Power_Open_Rev",
        symbol_name="SYM_SJ2_PWR",
        designator_prefix="JP?",
        default_value="SJ2_Power_Open",
        description="Reversible Dual-Side High-Current 2-Pad SMD Solder Jumper (1.30x1.60mm pads, 0.30mm gap, Default OPEN / NO)",
        pads=[
            PadDef("1", LAYER_BOTTOM, -0.80, 0.0, 1.30, 1.60, "RECT"),
            PadDef("2", LAYER_BOTTOM, 0.80, 0.0, 1.30, 1.60, "RECT"),
            PadDef("1", LAYER_TOP, -0.80, 0.0, 1.30, 1.60, "RECT"),
            PadDef("2", LAYER_TOP, 0.80, 0.0, 1.30, 1.60, "RECT"),
        ],
        silk_lines=_rect_silk(3.60, 2.30, 0.0, 0.0, LAYER_TOP_SILK) + _rect_silk(3.60, 2.30, 0.0, 0.0, LAYER_BOT_SILK),
        sym_pins=[
            SymPinDef("1", "BAT_POS", -40, 0, 0, 20, "Passive"),
            SymPinDef("2", "U1_RAW", 40, 0, 180, 20, "Passive"),
        ],
        sym_box=(-20, 14, 40, 28),
        courtyard_mm=(3.50, 2.20),
    ))

    # 3x1 2.54mm Header (LED bypass / external RGB tap)
    reg(DeviceTemplate(
        key="HDR_1x3_2.54",
        device_name="HDR_1x3_2.54mm",
        footprint_name="HDR_1x3_2.54",
        symbol_name="SYM_HDR_1x3",
        designator_prefix="J?",
        default_value="Conn_01x03",
        description="1x3 2.54mm Pitch Through-Hole Header",
        pads=[
            PadDef("1", LAYER_MULTI, 0.0, 0.0, 1.55, 1.55, "RECT", drill_mm=0.95, plated=True),
            PadDef("2", LAYER_MULTI, 0.0, -2.54, 1.55, 1.55, "ELLIPSE", drill_mm=0.95, plated=True),
            PadDef("3", LAYER_MULTI, 0.0, -5.08, 1.55, 1.55, "ELLIPSE", drill_mm=0.95, plated=True),
        ],
        silk_lines=_rect_silk(2.54, 7.62, 0.0, -2.54, LAYER_TOP_SILK),
        sym_pins=[
            SymPinDef("1", "1", -40, 20, 0, 20, "Passive"),
            SymPinDef("2", "2", -40, 0, 0, 20, "Passive"),
            SymPinDef("3", "3", -40, -20, 0, 20, "Passive"),
        ],
        sym_box=(-20, 30, 40, 60),
        courtyard_mm=(2.8, 7.8),
    ))

    # Single solder pad / test pad (B+, B-, EXT_VCC, P1/P2)
    reg(DeviceTemplate(
        key="PAD_1P_TH",
        device_name="PAD_1P_TH",
        footprint_name="PAD_1P_TH",
        symbol_name="SYM_PAD_1P",
        designator_prefix="P?",
        default_value="TP",
        description="Single 1.6mm Through-Hole Solder Pad",
        pads=[
            PadDef("1", LAYER_MULTI, 0.0, 0.0, 1.60, 1.60, "ELLIPSE", drill_mm=0.90, plated=True),
        ],
        sym_pins=[
            SymPinDef("1", "1", -40, 0, 0, 20, "Passive"),
        ],
        sym_box=(-20, 10, 30, 20),
        courtyard_mm=(2.0, 2.0),
    ))

    # M2 Standoff Pass-Through Mounting Hole (Φ4.1mm NPTH for TH3/TH4/TH5/TH6/TH7)
    reg(DeviceTemplate(
        key="MountingHole_4.1mm_NPTH",
        device_name="MountingHole_4.1mm_NPTH",
        footprint_name="MountingHole_4.1mm_NPTH",
        symbol_name="SYM_MH",
        designator_prefix="TH?",
        default_value="Hole_4.1mm",
        description="Φ4.1mm Non-Plated Standoff Pass-Through Hole (5.4mm Keepout)",
        pads=[
            PadDef("", LAYER_MULTI, 0.0, 0.0, 4.10, 4.10, "ELLIPSE", drill_mm=4.10, plated=False),
        ],
        sym_pins=[],
        sym_box=(-15, 15, 30, 30),
        courtyard_mm=(5.4, 5.4),
    ))

    return devs


BUILTIN_DEVICES: dict[str, DeviceTemplate] = _make_standard_devices()


# ----------------------------------------------------------------------
# Geometry transformation matching EasyEDA Pro (+X right, +Y up, CCW rot)
# ----------------------------------------------------------------------
def transform_local_to_world_mm(
    local_x: float,
    local_y: float,
    comp_x: float,
    comp_y: float,
    rot_deg: float,
    layer: int,
) -> tuple[float, float]:
    """Transform footprint local (mm) to board world (mm).

    Verified live on EasyEDA Pro 4.1.117: when a component is placed on
    BOTTOM (layer == 2), EasyEDA flips its local Y axis (x -> +x, y -> -y)
    and swaps TOP/BOTTOM pad layers before rotating by `rot_deg` CCW.
    """
    lx = local_x
    ly = -local_y if layer == LAYER_BOTTOM else local_y
    rad = math.radians(rot_deg)
    c, s = math.cos(rad), math.sin(rad)
    wx = comp_x + lx * c - ly * s
    wy = comp_y + lx * s + ly * c
    return round(wx, 4), round(wy, 4)


def effective_pad_layer(pad_layer: int, comp_layer: int) -> int:
    if pad_layer == LAYER_MULTI:
        return LAYER_MULTI
    if comp_layer == LAYER_BOTTOM:
        return LAYER_BOTTOM if pad_layer == LAYER_TOP else LAYER_TOP
    return pad_layer


# ----------------------------------------------------------------------
# EasyEDA Pro JS Code Generation for Library Creation
# ----------------------------------------------------------------------
def _mil(mm: float) -> float:
    return round(mm * MM_TO_MIL, 4)


def build_device_creation_js(tpl: DeviceTemplate) -> str:
    """Generate an idempotent EasyEDA Pro JS snippet to build Footprint + Symbol + Device in Project Library."""
    pad_specs: list[dict[str, Any]] = []
    for p in tpl.pads:
        if p.shape == "ELLIPSE":
            shape_arr: list[Any] = ["ELLIPSE", _mil(p.w_mm), _mil(p.h_mm)]
        elif p.shape == "OVAL":
            shape_arr = ["OVAL", _mil(p.w_mm), _mil(p.h_mm)]
        else:
            shape_arr = ["RECT", _mil(p.w_mm), _mil(p.h_mm), _mil(p.corner_r_mm)]

        hole_arr: list[Any] | None = None
        if p.slot_w_mm is not None and p.slot_h_mm is not None:
            hole_arr = ["SLOT", _mil(p.slot_w_mm), _mil(p.slot_h_mm)]
        elif p.drill_mm is not None:
            if p.slot_len_mm is not None:
                # Preserve orientation: horizontal if w >= h, else vertical
                if p.w_mm >= p.h_mm:
                    hole_arr = ["SLOT", _mil(max(p.slot_len_mm, p.drill_mm)), _mil(p.drill_mm)]
                else:
                    hole_arr = ["SLOT", _mil(p.drill_mm), _mil(max(p.slot_len_mm, p.drill_mm))]
            else:
                hole_arr = ["ROUND", _mil(p.drill_mm)]

        pad_specs.append({
            "layer": p.layer,
            "num": p.pad_num,
            "x": _mil(p.x_mm),
            "y": _mil(p.y_mm),
            "rot": p.rot_deg,
            "shape": shape_arr,
            "hole": hole_arr,
            "holeRot": p.hole_rot_deg,
            "plated": p.plated,
        })

    cutout_specs = [
        {
            "tlx": _mil(c.cx_mm - c.w_mm / 2.0),
            "tly": _mil(c.cy_mm + c.h_mm / 2.0),
            "w": _mil(c.w_mm),
            "h": _mil(c.h_mm),
            "rot": c.rot_deg,
            "r": _mil(c.corner_r_mm),
        }
        for c in tpl.cutouts
    ]

    silk_specs = [
        {
            "layer": s.layer,
            "x1": _mil(s.x1_mm),
            "y1": _mil(s.y1_mm),
            "x2": _mil(s.x2_mm),
            "y2": _mil(s.y2_mm),
            "w": _mil(s.width_mm),
        }
        for s in tpl.silk_lines
    ]

    sym_pin_specs = [
        {
            "num": sp.pin_num,
            "name": sp.pin_name,
            "x": sp.x,
            "y": sp.y,
            "rot": sp.rotation,
            "len": sp.length,
            "type": sp.pin_type,
        }
        for sp in tpl.sym_pins
    ]

    spec_json = json.dumps(
        {
            "key": tpl.key,
            "deviceName": tpl.device_name,
            "footprintName": tpl.footprint_name,
            "symbolName": tpl.symbol_name,
            "designator": tpl.designator_prefix,
            "value": tpl.default_value,
            "description": tpl.description,
            "lcscId": tpl.lcsc_id,
            "m3dUuid": getattr(tpl, "_resolved_m3d_uuid", ""),
            "pads": pad_specs,
            "cutouts": cutout_specs,
            "silk": silk_specs,
            "symPins": sym_pin_specs,
            "symBox": list(tpl.sym_box),
        },
        ensure_ascii=False,
    )

    return f"""
const SPEC = {spec_json};
const _projInfo = await eda.dmt_Project.getCurrentProjectInfo();
const _rawProjLib = await eda.lib_LibrariesList.getProjectLibraryUuid();
const projLib = (_rawProjLib && _rawProjLib !== 'project') ? _rawProjLib : (_projInfo?.uuid || _rawProjLib);
if (!projLib) throw new Error('No open project: getProjectLibraryUuid() returned undefined');

// 1. Check if device already exists in Project Library (idempotent)
const existingDevs = await eda.lib_Device.search(SPEC.deviceName, projLib, undefined, undefined, 20, 1);
const foundDev = (existingDevs || []).find(d => d.name === SPEC.deviceName);
if (foundDev) {{
  return {{
    key: SPEC.key,
    reused: true,
    libraryUuid: projLib,
    deviceUuid: foundDev.uuid,
    footprintUuid: foundDev.footprint?.uuid || foundDev.footprintUuid || null,
    symbolUuid: foundDev.symbol?.uuid || foundDev.symbolUuid || null,
  }};
}}

// 2. Create or reuse Footprint
const existingFps = await eda.lib_Footprint.search(SPEC.footprintName, projLib, undefined, 20, 1);
let fpUuid = (existingFps || []).find(f => f.name === SPEC.footprintName)?.uuid;
if (!fpUuid) {{
  fpUuid = await eda.lib_Footprint.create(projLib, SPEC.footprintName, undefined, SPEC.description);
  if (!fpUuid) throw new Error('Failed to create footprint: ' + SPEC.footprintName);
  const fpTab = await eda.lib_Footprint.openInEditor(fpUuid, projLib);
  if (!fpTab) throw new Error('Failed to open footprint editor: ' + SPEC.footprintName);

  for (const p of SPEC.pads) {{
    await eda.pcb_PrimitivePad.create(
      p.layer, p.num, p.x, p.y, p.rot,
      p.shape, '', p.hole, 0, 0, p.holeRot,
      p.plated, 0, undefined, null, null, false
    );
  }}
  for (const c of SPEC.cutouts) {{
    const poly = eda.pcb_MathPolygon.createPolygon(['R', c.tlx, c.tly, c.w, c.h, c.rot, c.r]);
    if (poly) {{
      await eda.pcb_PrimitiveFill.create(12, poly, '', 0, 0, false);
    }}
  }}
  for (const s of SPEC.silk) {{
    const sPoly = eda.pcb_MathPolygon.createPolygon([s.x1, s.y1, 'L', s.x2, s.y2]);
    if (sPoly) {{
      await eda.pcb_PrimitivePolyline.create('', s.layer, sPoly, s.w, false);
    }}
  }}
  await eda.pcb_Document.save(fpUuid);
  await eda.dmt_EditorControl.closeDocument(fpTab);
}}

// 3. Create or reuse Symbol
const existingSyms = await eda.lib_Symbol.search(SPEC.symbolName, projLib, undefined, 2, 20, 1);
let symUuid = (existingSyms || []).find(s => s.name === SPEC.symbolName)?.uuid;
if (!symUuid) {{
  symUuid = await eda.lib_Symbol.create(projLib, SPEC.symbolName, undefined, 2, SPEC.description);
  if (!symUuid) throw new Error('Failed to create symbol: ' + SPEC.symbolName);
  const symTab = await eda.lib_Symbol.openInEditor(symUuid, projLib);
  if (!symTab) throw new Error('Failed to open symbol editor: ' + SPEC.symbolName);

  const [bx, by, bw, bh] = SPEC.symBox;
  await eda.sch_PrimitiveRectangle.create(bx, by, bw, bh, 0, 0, '#880000', '#FFFFCC', 1, null, null);
  for (const sp of SPEC.symPins) {{
    await eda.sch_PrimitivePin.create(sp.x, sp.y, sp.num, sp.name, sp.rot, sp.len, null, 'None', sp.type);
  }}
  await eda.sch_Document.save();
  await eda.dmt_EditorControl.closeDocument(symTab);
}}

// 4. Attach real LCSC 3D model (pre-resolved UUID or live EasyEDA Pro 4.1.117 lookup)
let model3DAssoc = undefined;
const sysLib = '0819f05c4eef4c71ace90d822a990e87';
if (SPEC.m3dUuid) {{
  model3DAssoc = {{ uuid: SPEC.m3dUuid, libraryUuid: sysLib }};
}} else if (SPEC.lcscId) {{
  try {{
    const lcscDevs = await eda.lib_Device.getByLcscIds([SPEC.lcscId], sysLib, false);
    const lcscDev = Array.isArray(lcscDevs) ? lcscDevs[0] : lcscDevs;
    if (lcscDev?.model3D?.uuid && lcscDev?.model3D?.libraryUuid) {{
      model3DAssoc = {{ uuid: lcscDev.model3D.uuid, libraryUuid: lcscDev.model3D.libraryUuid }};
    }}
  }} catch (_) {{
    // Non-fatal: proceed cleanly without 3D model if offline or unmapped
  }}
}}

// 5. Create Device binding Symbol + Footprint (+ optional LCSC 3D Model)
const prop = {{
  designator: SPEC.designator,
  name: SPEC.value,
  addIntoBom: SPEC.pads.some(p => p.num !== ''),
  addIntoPcb: true,
}};
if (SPEC.lcscId) {{
  prop.supplier = 'LCSC';
  prop.supplierId = SPEC.lcscId;
}}
const assoc = {{
  symbolUuid: symUuid,
  footprintUuid: fpUuid,
}};
if (model3DAssoc) {{
  assoc.model3D = model3DAssoc;
}}
const devUuid = await eda.lib_Device.create(
  projLib,
  SPEC.deviceName,
  undefined,
  assoc,
  SPEC.description,
  prop
);
if (!devUuid) throw new Error('Failed to create device: ' + SPEC.deviceName);
return {{
  key: SPEC.key,
  reused: false,
  libraryUuid: projLib,
  deviceUuid: devUuid,
  footprintUuid: fpUuid,
  symbolUuid: symUuid,
}};
""".strip()


def _sanitize_ident(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("_", "-", ".") else "_" for ch in name)[:48]


def _auto_sym_pins(pad_nums: list[str]) -> tuple[list[SymPinDef], tuple[int, int, int, int]]:
    """Build a neat two-column schematic symbol pin layout for any dynamic footprint."""
    unique: list[str] = []
    for pn in pad_nums:
        s = str(pn).strip()
        if s and s not in unique:
            unique.append(s)
    if not unique:
        return [], (-15, 15, 30, 30)
    half = (len(unique) + 1) // 2
    left_pins = unique[:half]
    right_pins = unique[half:]
    rows = max(len(left_pins), len(right_pins), 1)
    top_y = (rows - 1) * 10
    sym_pins: list[SymPinDef] = []
    for i, pn in enumerate(left_pins):
        sym_pins.append(SymPinDef(pn, pn, -60, top_y - i * 20, 0, 20, "Passive"))
    for i, pn in enumerate(right_pins):
        sym_pins.append(SymPinDef(pn, pn, 60, top_y - i * 20, 180, 20, "Passive"))
    h = max(rows * 20 + 20, 40)
    return sym_pins, (-40, top_y + 20, 80, h)


def _pad_from_spec_dict(p: dict[str, Any], is_kicad_local: bool = False) -> PadDef:
    """Parse a pad dict from original_sofle_v21_full.json or improved_sofle_v21_spec.json."""
    num = str(p.get("num", p.get("pad_num", p.get("pin", ""))))
    if "local_eda_mm" in p:
        lx, ly = float(p["local_eda_mm"][0]), float(p["local_eda_mm"][1])
    elif "local_cad_mm" in p:
        lx, ly = float(p["local_cad_mm"][0]), float(p["local_cad_mm"][1])
    elif "local_mm" in p:
        lx = float(p["local_mm"][0])
        ly = -float(p["local_mm"][1]) if is_kicad_local else float(p["local_mm"][1])
    else:
        lx = float(p.get("x_mm", p.get("x", 0.0)))
        ly = float(p.get("y_mm", p.get("y", 0.0)))

    size = p.get("size_mm")
    if size is not None:
        w, h = float(size[0]), float(size[1])
    else:
        w = float(p.get("w_mm", p.get("w", 1.0)))
        h = float(p.get("h_mm", p.get("h", 1.0)))

    raw_layers = p.get("layers", p.get("layer", "F.Cu"))
    if isinstance(raw_layers, int):
        layer = raw_layers
    elif isinstance(raw_layers, str):
        rl = raw_layers.upper()
        if "MULTI" in rl or "*.CU" in rl or "BOTH" in rl or "TH" in rl:
            layer = LAYER_MULTI
        elif "B.CU" in rl or "BOT" in rl:
            layer = LAYER_BOTTOM
        else:
            layer = LAYER_TOP
    else:
        joined = " ".join(str(x).upper() for x in raw_layers)
        if "*.CU" in joined or ("F.CU" in joined and "B.CU" in joined) or "MULTI" in joined:
            layer = LAYER_MULTI
        elif "B.CU" in joined or "BOT" in joined:
            layer = LAYER_BOTTOM
        else:
            layer = LAYER_TOP

    ptype = str(p.get("type", "")).lower()
    plated = p.get("plated", ptype != "np_thru_hole")
    if ptype in ("thru_hole", "np_thru_hole"):
        layer = LAYER_MULTI

    drill_raw = p.get("drill_mm", p.get("drill"))
    drill_mm: float | None = None
    slot_len_mm: float | None = None
    slot_w_mm: float | None = None
    slot_h_mm: float | None = None
    if isinstance(drill_raw, (int, float)) and drill_raw > 0:
        drill_mm = float(drill_raw)
    elif isinstance(drill_raw, list) and len(drill_raw) >= 2:
        dw, dh = float(drill_raw[0]), float(drill_raw[1])
        drill_mm = min(dw, dh)
        slot_len_mm = max(dw, dh)
        if abs(dw - dh) > 1e-4:
            slot_w_mm, slot_h_mm = dw, dh
    elif isinstance(drill_raw, dict):
        if "w" in drill_raw or "h" in drill_raw:
            dw = float(drill_raw.get("w", drill_raw.get("size", 0.0)))
            dh = float(drill_raw.get("h", drill_raw.get("length", dw)))
        else:
            dw = float(drill_raw.get("size", drill_raw.get("d", 0.0)))
            dh = float(drill_raw.get("length", drill_raw.get("size_y", dw)))
        if dw > 0 and dh > 0:
            drill_mm = min(dw, dh)
            if abs(dw - dh) > 1e-4 or str(drill_raw.get("shape", "")).lower() == "oval":
                slot_len_mm = max(dw, dh)
                slot_w_mm, slot_h_mm = dw, dh

    raw_shape = str(p.get("shape", "rect")).upper()
    if raw_shape in ("CIRCLE", "ELLIPSE", "ROUND"):
        shape = "ELLIPSE"
    elif raw_shape == "OVAL":
        shape = "OVAL"
    else:
        shape = "RECT"

    rot_deg = float(p.get("rot_deg", p.get("local_rot_deg", 0.0)))
    hole_rot = float(p.get("hole_rot_deg", 0.0))
    return PadDef(
        pad_num=num,
        layer=layer,
        x_mm=round(lx, 4),
        y_mm=round(ly, 4),
        w_mm=round(w, 4),
        h_mm=round(h, 4),
        shape=shape,
        rot_deg=rot_deg,
        drill_mm=round(drill_mm, 4) if drill_mm else None,
        slot_len_mm=round(slot_len_mm, 4) if slot_len_mm else None,
        slot_w_mm=round(slot_w_mm, 4) if slot_w_mm else None,
        slot_h_mm=round(slot_h_mm, 4) if slot_h_mm else None,
        hole_rot_deg=hole_rot,
        plated=bool(plated),
    )


LCSC_SYS_LIB_UUID = "0819f05c4eef4c71ace90d822a990e87"

# Live-verified EasyEDA Pro 4.1.117 LCSC 3D model UUIDs (resolved from sysLib 0819f05c4eef4c71ace90d822a990e87)
VERIFIED_LCSC_M3D_MAP: dict[str, str] = {
    "C12569": "381eaac2709044fbbf4bc3a3c1377ae4",   # PJ-320A / MJ-4PP-9 THT 4P TRRS
    "C136687": "7c35bce40e8b4869a00659be1b9adda8",  # PJ-3200B-4A (alt)
    "C14663": "ac125912035d415993ca9572d50418b1",   # 100nF 0603 Basic Part
    "C15127": "c62791f0466c4ae2a892c056b845b0ca",   # AO3401A SOT-23-3
    "C15850": "1ba041120af144c991958decab20d241",   # 10uF 0805 Basic Part
    "C23138": "fc143cca1e79419f9cd78b61e9279f08",   # 330R 0603 Basic Part
    "C23162": "fc143cca1e79419f9cd78b61e9279f08",   # 4.7k 0603 Basic Part
    "C255515": "755ee6ff59f244c18866c5b37c9f8825",  # EC11E18244A5
    "C25803": "fc143cca1e79419f9cd78b61e9279f08",   # 100k 0603 Basic Part
    "C25804": "fc143cca1e79419f9cd78b61e9279f08",   # 10k 0603 Basic Part
    "C272975": "41cdc8da20e043d1a0bffe127964304b",  # CJT A1254WR-S-2P 1.85mm Ultra-Thin 1.25mm 2P Horizontal
    "C3029350": "5814ea6ec12f410b91dbf2c307071ab1", # WAFER-MX1.25-2PLB (legacy)
    "C431541": "9147e68eec3a4a2d833b8419a41143d5",  # MSK12C02-HB
    "C5149201": "1fdd18f600ee4914bff270f177ea42a0", # OPSCO SK6812MINI-E
    "C5184526": "1b6717e2cef44ffab29298c3bf8650d5", # Kailh CPG151101S11-1
    "C720477": "b26698b69f274ffabef8a26c7d0e5dd1",  # TS-1088-AR02016 2P SMD Basic Part
    "C7519": "18da8f6c14a34920b3e136b5c401a119",    # USBLC6-2SC6 SOT-23-6
    "C81598": "7091c985327f41e7b1e4fbd3002f031e",   # 1N4148W SOD-123 Basic Part
}


def _load_resolved_lcsc_map() -> dict[str, dict[str, Any]]:
    return {k: {"m3dUuid": v} for k, v in VERIFIED_LCSC_M3D_MAP.items()}


def _extract_lcsc_code(comp: dict[str, Any]) -> str:
    raw = str(comp.get("lcsc_id") or comp.get("lcsc_part") or comp.get("lcsc") or "")
    for token in raw.replace("+", " ").replace(",", " ").replace("/", " ").split():
        t = token.strip()
        if len(t) >= 5 and t[0] == "C" and t[1:].isdigit():
            return t
    return ""


def component_template_key(comp: dict[str, Any]) -> str:
    """Compute a unique template key that disambiguates 1-sided vs dual-sided variants
    and distinct LCSC resistor values (preventing BOM part-number collisions!)."""
    base = str(comp.get("footprint_key") or comp.get("footprint") or comp.get("package") or "").strip()
    if not base:
        return "PAD_1P_TH"
    pads = comp.get("pads", [])
    native = str(comp.get("pcb_layer_native") or comp.get("layer") or "")
    if base == "SJ2_Open":
        return "SJ2_Open_Rev" if (len(pads) >= 4 or "F.Cu+B.Cu" in native) else "SJ2_Open_1S"
    if base == "R_0603_Rev":
        lcsc = _extract_lcsc_code(comp)
        if lcsc:
            return f"R_0603_Rev_{lcsc}"
    return base


def resolve_easyeda_placement(
    comp: dict[str, Any],
    tpl: DeviceTemplate,
) -> tuple[float, float, float, int, float]:
    """Find exact EasyEDA (x_mm, y_mm, rot_deg, layer_id, max_pad_err_mm) matching spec `world_cad_mm`.

    Handles:
      - `F.Cu`, `F.Cu+B.Cu`, `Multi`: placed on `LAYER_TOP (1)` at `cad_rot_deg`.
      - `B.Cu`: placed on `LAYER_BOTTOM (2)` with auto-verified rotation (`cad_rot_deg`,
        `(cad_rot_deg + 180) % 360`, or `(-cad_rot_deg) % 360`) that aligns EVERY pad
        with `world_cad_mm` to < 0.01 mm!
    """
    cx, cy = float(comp["cad_xy_mm"][0]), float(comp["cad_xy_mm"][1])
    rot = float(comp.get("cad_rot_deg", 0.0)) % 360.0
    native = str(comp.get("pcb_layer_native") or comp.get("layer") or "F.Cu")

    spec_pads = comp.get("pads", [])
    if not spec_pads or "world_cad_mm" not in spec_pads[0]:
        layer_id = LAYER_BOTTOM if native == "B.Cu" else LAYER_TOP
        return cx, cy, rot, layer_id, 0.0

    def eval_err(cand_rot: float, cand_layer: int) -> float:
        # Build list of transformed template pads: (pad_num, eff_layer, wx, wy)
        t_pads = []
        for tp in tpl.pads:
            wx, wy = transform_local_to_world_mm(tp.x_mm, tp.y_mm, cx, cy, cand_rot, cand_layer)
            el = effective_pad_layer(tp.layer, cand_layer)
            t_pads.append((tp.pad_num, el, wx, wy))

        worst = 0.0
        for sp in spec_pads:
            sp_num = str(sp.get("pad_num", sp.get("num", "")))
            sp_wx, sp_wy = float(sp["world_cad_mm"][0]), float(sp["world_cad_mm"][1])
            sp_layer_str = str(sp.get("layer", "F.Cu")).upper()
            if "MULTI" in sp_layer_str:
                sp_l = LAYER_MULTI
            elif "B.CU" in sp_layer_str:
                sp_l = LAYER_BOTTOM
            else:
                sp_l = LAYER_TOP
            best = 1e9
            is_shield = (sp_num == "" or sp_num.upper().startswith("MP"))
            for tn, tl, twx, twy in t_pads:
                if tl != sp_l:
                    continue
                if is_shield:
                    if tn == "" or tn.upper().startswith("MP"):
                        d = math.hypot(twx - sp_wx, twy - sp_wy)
                        if d < best:
                            best = d
                elif tn == sp_num:
                    d = math.hypot(twx - sp_wx, twy - sp_wy)
                    if d < best:
                        best = d
            if best > worst:
                worst = best
        return worst

    if native == "B.Cu":
        candidates = [
            (rot, LAYER_BOTTOM),
            ((rot + 180.0) % 360.0, LAYER_BOTTOM),
            ((-rot) % 360.0, LAYER_BOTTOM),
            ((180.0 - rot) % 360.0, LAYER_BOTTOM),
        ]
    else:
        candidates = [(rot, LAYER_TOP)]

    best_cfg = (rot, LAYER_BOTTOM if native == "B.Cu" else LAYER_TOP, 1e9)
    for cr, cl in candidates:
        err = eval_err(cr, cl)
        if err < best_cfg[2]:
            best_cfg = (cr, cl, err)
    return cx, cy, best_cfg[0], best_cfg[1], round(best_cfg[2], 5)


def _build_clean_footprint_silk(
    tk: str,
    pads: list[PadDef],
    cw: float,
    ch: float,
    cx: float,
    cy: float,
    has_top: bool,
    has_bot: bool,
) -> list[SilkLineDef]:
    """Generate pad-clear silkscreen + unmistakable polarity markings for every footprint."""
    silk: list[SilkLineDef] = []
    layers: list[int] = []
    if has_top:
        layers.append(LAYER_TOP_SILK)
    if has_bot:
        layers.append(LAYER_BOT_SILK)

    if tk.startswith("MountingHole_"):
        return []

    if tk == "D_SOD-123_Rev":
        # Pin 1 = Cathode K (-1.65), Pin 2 = Anode A (+1.65); pads occupy |x| in [1.10, 2.20]
        for ly in layers:
            silk.extend([
                SilkLineDef(-0.85, -0.85, 0.85, -0.85, ly, 0.15),
                SilkLineDef(-0.85, 0.85, 0.85, 0.85, ly, 0.15),
                # Bold double cathode bar K(|) at x = -0.85 and -0.60
                SilkLineDef(-0.85, -0.85, -0.85, 0.85, ly, 0.25),
                SilkLineDef(-0.60, -0.85, -0.60, 0.85, ly, 0.25),
            ])
        return silk

    if tk == "MX_5Pin_Kailh_Hotswap_SK6812MINI-E_Rev":
        # Cutout at (0, -5.50), size 3.50 x 3.10 -> X in [-1.75, +1.75], Y in [-7.05, -3.95]
        # F.Cu GND = (-2.80, -6.375) [BL]; B.Cu GND = (-2.80, -4.625) [TL]
        for ly in layers:
            # Cutout rails (clear of pads |x| >= 2.15 and cutout)
            silk.extend([
                SilkLineDef(-1.75, -7.30, 1.75, -7.30, ly, 0.15),
                SilkLineDef(-1.75, -3.70, 1.75, -3.70, ly, 0.15),
            ])
            # Corner switch outline ticks at (±6.8, ±6.8), 1.2mm long (clear of Kailh pads)
            for sx in (-1.0, 1.0):
                for sy in (-1.0, 1.0):
                    x0, y0 = 6.8 * sx, 6.8 * sy
                    silk.append(SilkLineDef(x0, y0, x0 - 1.2 * sx, y0, ly, 0.15))
                    silk.append(SilkLineDef(x0, y0, x0, y0 - 1.2 * sy, ly, 0.15))
        # Unmistakable GND chamfer notch triangle on each active face!
        if has_top:
            # F.Cu GND at bottom-left (-2.80, -6.375)
            silk.extend([
                SilkLineDef(-2.05, -7.30, -1.10, -7.30, LAYER_TOP_SILK, 0.20),
                SilkLineDef(-1.10, -7.30, -2.05, -7.85, LAYER_TOP_SILK, 0.20),
                SilkLineDef(-2.05, -7.85, -2.05, -7.30, LAYER_TOP_SILK, 0.20),
                SilkLineDef(-1.90, -7.45, -1.45, -7.45, LAYER_TOP_SILK, 0.20),
            ])
        if has_bot:
            # B.Cu GND at top-left (-2.80, -4.625)
            silk.extend([
                SilkLineDef(-2.05, -3.70, -1.10, -3.70, LAYER_BOT_SILK, 0.20),
                SilkLineDef(-1.10, -3.70, -2.05, -3.15, LAYER_BOT_SILK, 0.20),
                SilkLineDef(-2.05, -3.15, -2.05, -3.70, LAYER_BOT_SILK, 0.20),
                SilkLineDef(-1.90, -3.55, -1.45, -3.55, LAYER_BOT_SILK, 0.20),
            ])
        return silk

    if tk == "SK6812MINI-E_Underglow_Cutout_Rev":
        # Cutout at (0, 0), size 3.50 x 3.10 -> X in [-1.75, +1.75], Y in [-1.55, +1.55]
        # F.Cu GND = (-2.80, +0.875) [TL]; B.Cu GND = (-2.80, -0.875) [BL]
        for ly in layers:
            silk.extend([
                SilkLineDef(-1.75, -1.80, 1.75, -1.80, ly, 0.15),
                SilkLineDef(-1.75, 1.80, 1.75, 1.80, ly, 0.15),
            ])
        if has_top:
            silk.extend([
                SilkLineDef(-2.05, 1.80, -1.10, 1.80, LAYER_TOP_SILK, 0.20),
                SilkLineDef(-1.10, 1.80, -2.05, 2.35, LAYER_TOP_SILK, 0.20),
                SilkLineDef(-2.05, 2.35, -2.05, 1.80, LAYER_TOP_SILK, 0.20),
                SilkLineDef(-1.90, 1.95, -1.45, 1.95, LAYER_TOP_SILK, 0.20),
            ])
        if has_bot:
            silk.extend([
                SilkLineDef(-2.05, -1.80, -1.10, -1.80, LAYER_BOT_SILK, 0.20),
                SilkLineDef(-1.10, -1.80, -2.05, -2.35, LAYER_BOT_SILK, 0.20),
                SilkLineDef(-2.05, -2.35, -2.05, -1.80, LAYER_BOT_SILK, 0.20),
                SilkLineDef(-1.90, -1.95, -1.45, -1.95, LAYER_BOT_SILK, 0.20),
            ])
        return silk

    if tk == "SOT-23-6":
        # Canonical F.Cu (U_ESD_L): Pin 1 = (-0.95, -1.20), pads span |x|<=1.25, |y| in [0.65, 1.75]
        # EasyEDA auto-flips/rotates to B.Cu for U_ESD_R so Pin 1 marker lands on U_ESD_R Pin 1 too!
        ly = LAYER_TOP_SILK
        return [
            # Body side rails (clear of pads)
            SilkLineDef(-1.55, -0.45, -1.55, 0.45, ly, 0.15),
            SilkLineDef(1.55, -0.45, 1.55, 0.45, ly, 0.15),
            # Bold Pin 1 diamond marker + L-bracket at (-1.65, -1.20)
            SilkLineDef(-1.85, -1.20, -1.65, -1.00, ly, 0.22),
            SilkLineDef(-1.65, -1.00, -1.45, -1.20, ly, 0.22),
            SilkLineDef(-1.45, -1.20, -1.65, -1.40, ly, 0.22),
            SilkLineDef(-1.65, -1.40, -1.85, -1.20, ly, 0.22),
            SilkLineDef(-1.75, -1.20, -1.55, -1.20, ly, 0.22),
        ]

    if tk == "SW_Tact_2P_SMD_3.0x3.9_Rev":
        # Pads at (0, ±2.185) 1.86x1.23 -> pads occupy |y| >= 1.57; side rails stay clear!
        for ly in layers:
            silk.extend([
                SilkLineDef(-1.55, -1.30, -1.55, 1.30, ly, 0.15),
                SilkLineDef(1.55, -1.30, 1.55, 1.30, ly, 0.15),
            ])
        return silk

    if tk in ("MSK12C02_ONOFF_L", "MSK12C02_ONOFF_R"):
        # Canonical F.Cu; stays strictly inside top Edge.Cuts (y<=+2.10 -> 109.40 < 109.85) and clear of all pads
        ly = LAYER_TOP_SILK
        return [
            SilkLineDef(-2.70, 2.10, 2.70, 2.10, ly, 0.15),
            SilkLineDef(-4.15, -0.05, -4.15, 1.15, ly, 0.15),
            SilkLineDef(4.15, -0.05, 4.15, 1.15, ly, 0.15),
        ]

    if tk == "A1254WR_S_2P_UltraThin":
        # Canonical F.Cu (CN1_L): Pin 1 (+ B_RAW+) at (-0.625, +2.55), Pin 2 (- GND) at (+0.625, +2.55)
        # Plug opens toward -Y; + and - signs auto-mirror cleanly onto CN1_R (B.Cu, rot=180)!
        ly = LAYER_TOP_SILK
        return [
            # Top & side rails clear of Pin1/2 and MP1/2
            SilkLineDef(-3.90, 3.65, -1.35, 3.65, ly, 0.15),
            SilkLineDef(1.35, 3.65, 3.90, 3.65, ly, 0.15),
            SilkLineDef(-3.90, -0.45, -3.90, 3.65, ly, 0.15),
            SilkLineDef(3.90, -0.45, 3.90, 3.65, ly, 0.15),
            # Plug-mouth indicator at -Y
            SilkLineDef(-1.90, -3.35, 1.90, -3.35, ly, 0.15),
            # '+' mark beside Pin 1 (-1.75, +2.55)
            SilkLineDef(-2.00, 2.55, -1.50, 2.55, ly, 0.18),
            SilkLineDef(-1.75, 2.30, -1.75, 2.80, ly, 0.18),
            # '-' mark beside Pin 2 (+1.75, +2.55)
            SilkLineDef(1.50, 2.55, 2.00, 2.55, ly, 0.18),
        ]

    if tk.startswith("R_0603_Rev") or tk == "C_0603_Rev":
        for ly in layers:
            silk.extend([
                SilkLineDef(-0.22, -0.72, 0.22, -0.72, ly, 0.15),
                SilkLineDef(-0.22, 0.72, 0.22, 0.72, ly, 0.15),
            ])
        return silk

    if tk == "C_0805_Rev":
        for ly in layers:
            silk.extend([
                SilkLineDef(-0.26, -0.95, 0.26, -0.95, ly, 0.15),
                SilkLineDef(-0.26, 0.95, 0.26, 0.95, ly, 0.15),
            ])
        return silk

    if tk in ("SJ2_Open_1S", "SJ2_Open_Rev", "SJ2_Power_Open_Rev", "SJ2_Closed", "SJ3_SMD", "PAD_3P_SMD_2.0mm", "TP_SMD_1.2mm", "PAD_1P_TH_2.0mm"):
        # Outer courtyard box 0.25mm outside pad bbox (zero pad overlap!)
        for ly in layers:
            silk.extend(_rect_silk(cw + 0.10, ch + 0.10, cx, cy, ly))
        return silk

    # Default for large THT footprints (U1, J2, J3, SW25): clean outer outline outside pads
    for ly in layers:
        silk.extend(_rect_silk(max(cw - 0.10, 1.0), max(ch - 0.10, 1.0), cx, cy, ly))
    return silk


def build_templates_from_spec(spec: dict[str, Any]) -> dict[str, DeviceTemplate]:
    """Synthesize a complete DeviceTemplate map from a spec JSON + BUILTIN_DEVICES.

    Reads exact pads, cutouts (e.g. 3.40 x 3.00 mm LED windows), LCSC C-codes, and
    live-resolved EasyEDA Pro `m3dUuid` directly from the spec. Always prefers an
    F.Cu / Multi / F.Cu+B.Cu reference instance when a footprint is shared across
    F.Cu and B.Cu components (e.g. Q1_L/Q1_R, U_ESD_L/U_ESD_R, CN1_L/CN1_R, SW_PWR_L/R).
    """
    templates: dict[str, DeviceTemplate] = dict(BUILTIN_DEVICES)
    lcsc_map = _load_resolved_lcsc_map()

    # Determine LED cutout dimensions & corner radius from spec board_outline if present
    led_cutout_wh = (3.50, 3.10)
    led_cutout_r = 0.40
    bo = spec.get("board_outline", {})
    if isinstance(bo, dict) and bo.get("led_cutouts_cad"):
        sz = bo["led_cutouts_cad"][0].get("size_mm")
        if sz and len(sz) >= 2:
            led_cutout_wh = (float(sz[0]), float(sz[1]))
        if bo["led_cutouts_cad"][0].get("corner_r_mm") is not None:
            led_cutout_r = float(bo["led_cutouts_cad"][0]["corner_r_mm"])

    # 1. Explicit footprints dictionary in spec (if present)
    spec_fps = spec.get("footprints", {})
    if isinstance(spec_fps, dict):
        for fp_key, fp_def in spec_fps.items():
            if not isinstance(fp_def, dict) or not fp_def.get("pads"):
                continue
            pads = [_pad_from_spec_dict(p, is_kicad_local=bool(fp_def.get("kicad_local", False))) for p in fp_def["pads"]]
            cutouts = [
                CutoutDef(
                    cx_mm=float(c.get("cx_mm", c.get("cx", 0.0))),
                    cy_mm=float(c.get("cy_mm", c.get("cy", 0.0))),
                    w_mm=float(c.get("w_mm", c.get("w", led_cutout_wh[0]))),
                    h_mm=float(c.get("h_mm", c.get("h", led_cutout_wh[1]))),
                    rot_deg=float(c.get("rot_deg", 0.0)),
                    corner_r_mm=float(c.get("corner_r_mm", 0.15)),
                )
                for c in fp_def.get("cutouts", [])
            ]
            base = templates.get(fp_key)
            sym_pins, sym_box = (base.sym_pins, base.sym_box) if base else _auto_sym_pins([p.pad_num for p in pads])
            xs = [p.x_mm - p.w_mm / 2 for p in pads] + [p.x_mm + p.w_mm / 2 for p in pads]
            ys = [p.y_mm - p.h_mm / 2 for p in pads] + [p.y_mm + p.h_mm / 2 for p in pads]
            cw = round((max(xs) - min(xs)) + 0.6, 2) if xs else 4.0
            ch = round((max(ys) - min(ys)) + 0.6, 2) if ys else 4.0
            cx = (min(xs) + max(xs)) / 2.0 if xs else 0.0
            cy = (min(ys) + max(ys)) / 2.0 if ys else 0.0
            clean = _sanitize_ident(fp_key)
            templates[fp_key] = DeviceTemplate(
                key=fp_key,
                device_name=fp_def.get("device_name", f"DEV_{clean}"),
                footprint_name=fp_def.get("footprint_name", f"FP_{clean}"),
                symbol_name=fp_def.get("symbol_name", f"SYM_{clean}"),
                designator_prefix=fp_def.get("designator_prefix", base.designator_prefix if base else "U?"),
                default_value=fp_def.get("default_value", base.default_value if base else clean),
                description=fp_def.get("description", f"Spec-derived footprint {fp_key}"),
                lcsc_id=fp_def.get("lcsc_id", base.lcsc_id if base else ""),
                pads=pads,
                cutouts=cutouts,
                silk_lines=base.silk_lines if base else _rect_silk(max(cw - 0.4, 1.0), max(ch - 0.4, 1.0), cx, cy),
                sym_pins=sym_pins,
                sym_box=sym_box,
                courtyard_mm=(cw, ch),
            )

    # 2. Group spec components by template key, choosing F.Cu / Multi / F.Cu+B.Cu as canonical reference!
    comps = spec.get("components") or spec.get("modules") or []
    is_orig_kicad = "modules" in spec and "components" not in spec
    grouped: dict[str, list[dict[str, Any]]] = {}
    for comp in comps:
        if comp.get("pads"):
            tk = component_template_key(comp)
            grouped.setdefault(tk, []).append(comp)

    for tk, comp_list in grouped.items():
        # Prefer non-B.Cu instance so template pads are defined in canonical F.Cu / Multi / F.Cu+B.Cu frame
        ref_comp = next(
            (c for c in comp_list if str(c.get("pcb_layer_native") or c.get("layer") or "") != "B.Cu"),
            comp_list[0],
        )
        raw_pads = ref_comp.get("pads", [])
        pads = [_pad_from_spec_dict(p, is_kicad_local=is_orig_kicad) for p in raw_pads]
        # If canonical component only existed on B.Cu, mirror its pads to F.Cu frame so BOTTOM placement aligns
        if str(ref_comp.get("pcb_layer_native") or "") == "B.Cu":
            pads = [
                PadDef(
                    p.pad_num,
                    LAYER_TOP if p.layer == LAYER_BOTTOM else p.layer,
                    -p.x_mm,
                    p.y_mm,
                    p.w_mm,
                    p.h_mm,
                    p.shape,
                    p.rot_deg,
                    p.corner_r_mm,
                    p.drill_mm,
                    p.slot_len_mm,
                    p.slot_w_mm,
                    p.slot_h_mm,
                    p.hole_rot_deg,
                    p.plated,
                )
                for p in pads
            ]

        cutouts: list[CutoutDef] = []
        if "SK6812" in tk.upper():
            led_pads = [p for p in pads if p.pad_num in ("1", "2", "3", "4") and p.drill_mm is None]
            if led_pads:
                lcx = round(sum(p.x_mm for p in led_pads) / len(led_pads), 4)
                lcy = round(sum(p.y_mm for p in led_pads) / len(led_pads), 4)
                cutouts.append(CutoutDef(lcx, lcy, led_cutout_wh[0], led_cutout_wh[1], corner_r_mm=led_cutout_r))

        sym_pins, sym_box = _auto_sym_pins([p.pad_num for p in pads])
        # Preserve meaningful pin names from built-in symbols where pin numbers match 100%
        builtin_hint = templates.get(tk)
        if builtin_hint and {p.pin_num for p in builtin_hint.sym_pins} == {p.pin_num for p in sym_pins}:
            sym_pins, sym_box = builtin_hint.sym_pins, builtin_hint.sym_box

        xs = [p.x_mm - p.w_mm / 2 for p in pads] + [p.x_mm + p.w_mm / 2 for p in pads]
        ys = [p.y_mm - p.h_mm / 2 for p in pads] + [p.y_mm + p.h_mm / 2 for p in pads]
        cw = round((max(xs) - min(xs)) + 0.6, 2) if xs else 4.0
        ch = round((max(ys) - min(ys)) + 0.6, 2) if ys else 4.0
        cx = (min(xs) + max(xs)) / 2.0 if xs else 0.0
        cy = (min(ys) + max(ys)) / 2.0 if ys else 0.0
        clean = _sanitize_ident(tk.split(":")[-1])
        ref = str(ref_comp.get("ref", "U1"))
        prefix = "".join(ch for ch in ref if ch.isalpha()) + "?"
        lcsc_id = ""
        for c in comp_list:
            lcsc_id = _extract_lcsc_code(c)
            if lcsc_id:
                break

        has_top = any(p.layer in (LAYER_TOP, LAYER_MULTI) for p in pads)
        has_bot = any(p.layer in (LAYER_BOTTOM, LAYER_MULTI) for p in pads)
        silk = _build_clean_footprint_silk(tk, pads, cw, ch, cx, cy, has_top, has_bot)

        templates[tk] = DeviceTemplate(
            key=tk,
            device_name=f"DEV_{clean}",
            footprint_name=f"FP_{clean}",
            symbol_name=f"SYM_{clean}",
            designator_prefix=prefix if prefix != "?" else "U?",
            default_value=str(ref_comp.get("value", clean)),
            description=str(ref_comp.get("description") or f"Spec-exact footprint ({tk})")[:180],
            lcsc_id=lcsc_id,
            pads=pads,
            cutouts=cutouts,
            silk_lines=silk,
            sym_pins=sym_pins,
            sym_box=sym_box,
            courtyard_mm=(cw, ch),
        )
        # Attach pre-resolved EasyEDA 3D model UUID as dynamic attribute if available
        if lcsc_id and lcsc_id in lcsc_map and lcsc_map[lcsc_id].get("m3dUuid"):
            setattr(templates[tk], "_resolved_m3d_uuid", lcsc_map[lcsc_id]["m3dUuid"])

    return templates


def generate_library_manifest(
    templates: dict[str, DeviceTemplate] | None = None,
    output_path: Path | None = None,
    used_keys: set[str] | None = None,
) -> dict[str, Any]:
    """Generate a JSON job manifest (1 device per job) for safe execution under 30s timeout."""
    devs = templates or BUILTIN_DEVICES
    items = [tpl for k, tpl in devs.items() if used_keys is None or k in used_keys]
    jobs = [
        {"name": f"lib_device_{_sanitize_ident(tpl.key)}", "deviceKey": tpl.key, "deviceName": tpl.device_name, "code": build_device_creation_js(tpl)}
        for tpl in items
    ]
    manifest = {
        "schema": "easyeda-jobs/v1",
        "phase": "project-library",
        "deviceCount": len(jobs),
        "jobs": jobs,
    }
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "out_jobs" / "01_library_jobs.json"
    m = generate_library_manifest(output_path=out)
    print(f"Generated {m['deviceCount']} custom Project Library device jobs -> {out}")
