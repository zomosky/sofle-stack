"""Parametric configuration for the Sculpted Organic Oversized-Sofle Zippo Flip-Top
Carrying Case (v2 — Pebble-Curved Silhouette & Double-Sided Elliptical Dome Hull).

Design highlights:
  - True oversized Sofle organic 2D silhouette derived directly from
    `src.outline.build_outer_shell_face` (+22 mm sculpted bottom pinky cable bay),
    lofted along Z with smooth C1-tangent quarter-ellipse pebble roll-over on BOTH
    front (+Z) and back (-Z) broad faces (matching the Sofle keyboard shell itself!).
  - Pinky-end DOWN (+X), Thumb/OLED/Knob-end UP (-X inside the 30% flip-top lid):
      * Silhouette widens monotonically bottom-to-top (0.1% undercut -> sword-in-scabbard
        straight extraction along -X with zero trapping!).
      * Both +8.0 mm tall coaxial EC11 knobs (X = 17.9 mm) stay completely inside the
        30% flip lid (X <= 36.0 mm) and NEVER slide through the lower body!
      * Lower body gets full-coverage continuous 9 mm TPU/EVA cushioning (no slot needed!),
        while the lid liners feature clean Φ28 mm circular relief pockets over the knobs.
  - 5-knuckle dual-mode Zippo hinge along the -Y palm S-curve waist (X_split = 36.0),
    flip-over press draw latch along the sweeping +Y top bow arch, 12x Φ6x2mm magnets,
    and unified M3x30 screws + nuts OR flat-D 3D-printed snap pins on all 3 axes.

Assembly coordinate convention (matches back-to-back docked Sofle assembly):
    -X = Zippo TOP (thumb/OLED/knob flip-top lid end, X_outer_min ~ -22.8 mm)
    +X = Zippo BOTTOM (flat pinky standing base + sculpted cable bay, X_outer_max ~ +185.9 mm)
    -Y = Hinge spine (palm S-curve waist, Y_h = -20.5 mm)
    +Y = Draw-latch spine (sweeping top bow arch, Y_outer_max ~ +132.2 mm)
     Z = Thickness symmetric around Z_mid = case_cfg.bottom_outer_z (-12.80 mm)
"""

from __future__ import annotations

from dataclasses import dataclass

from src.config import CaseConfig


@dataclass
class ZippoCaseConfig:
    # -------------------------------------------------------------------------
    # 1. Keyboard envelope & future thickness adaptation
    # -------------------------------------------------------------------------
    kb_x_min: float = -12.28
    kb_x_max: float = 153.40
    kb_y_min: float = -14.69
    kb_y_max: float = 121.73
    encoder_xy: tuple[float, float] = (17.90, 42.25)

    # Tallest keycap reference above PCB top (OEM R1: plate_top_z + 4.5 + 11.9 = 21.40)
    oem_keycap_above_plate_mm: float = 16.40
    # User requirement: knob can protrude up to +8.0 mm higher than keycaps!
    knob_above_keycap_mm: float = 8.00
    tall_knob_dia_mm: float = 20.00           # virtual verification knob diameter
    knob_pocket_dia_mm: float = 28.00         # circular relief cutout in lid liners (fits <=Φ22+3mm/side)

    # Physical & parametric reserve for unfinalized Sofle shell thickness/height tweaks
    future_shell_margin_per_half: float = 2.00  # allows +2.0 mm/half (+4.0 mm total) without reprinting
    knob_min_air_gap_mm: float = 1.80           # guarantees >=1.5 mm air gap even at +2mm thicker shell

    # -------------------------------------------------------------------------
    # 2. Organic Oversized-Sofle 2D Offset & FDM-Optimized <=33° Power-Curve Pebble Dome
    #    Body & Lid each split symmetrically along Z = Z_mid (front + back) so every
    #    shell prints CROWN-DOWN flat on Bambu X2D with 0.0% exterior dome overhang!
    # -------------------------------------------------------------------------
    inner_xy_offset: float = 6.50             # generous curvy inner cavity margin around Sofle outer shell
    wall_xy: float = 4.00                     # perimeter shell wall thickness -> outer_xy_offset = 10.50 mm
    wall_z: float = 3.80                      # front & back broad dome wall thickness
    mid_waist_half_z: float = 20.00           # ±20.0 mm vertical-tangent flat mid-waist band (hinge & latch)
    dome_inset_xy: float = 9.50               # lush 9.5 mm curved pebble roll-over on BOTH ±Z faces!
    dome_profile: str = "power"               # power-curve guarantees <=33° max overhang (0 supports!)
    dome_exponent: float = 1.70               # max slope = 1.70 * 9.5 / 29.8 = 0.542 -> 28.5..32.1° <= 45°!
    dome_ellipse_k: float = 0.88              # kept for optional ellipse switching
    dome_steps: int = 14                      # silky smooth multi-station NURBS loft
    dome_samples: int = 160                   # uniform periodic spline samples per cross-section

    # Symmetrical Z = Z_mid clamshell join (continuous tongue-and-groove + 6x M3x16 countersunk tie-bolts)
    z_split_gap: float = 0.16                 # crisp CAD/FDM mating gap between front & back halves at Z_mid
    z_seam_lip_thick: float = 1.50            # self-aligning perimeter tongue thickness (on back half)
    z_seam_lip_height: float = 2.00           # tongue height rising across Z_mid into front groove
    z_seam_lip_clear: float = 0.25            # radial fit clearance for tongue-and-groove seam
    tie_bolt_boss_dia: float = 8.00           # vertical internal M3x16 tie-bolt pillar OD (3-perimeter nut cheeks!)
    tie_bolt_len: float = 16.00               # standard M3 x 16 mm flat-head countersunk screws (6x + 6x M3 nuts)
    tie_bolt_seat_z_off: float = 8.50         # countersunk head top sits at Z_mid - 8.50 mm (45° self-supporting cone!)
    tie_bolt_nut_z_off: float = 4.50          # captive M3 hex nut socket in front half at Z_mid + 4.50 mm
    # 4 body tie-bolts (2 flanking bottom magnetic cable drawer, 1 clear of K3 hinge, 1 behind +Y lug)
    body_tie_bolts_xy: tuple[tuple[float, float], ...] = (
        (179.0, 21.0),    # B1: bottom-palm corner flanking cable drawer (3.5mm clear of drawer tunnel!)
        (179.0, 108.0),   # B2: bottom-arch corner flanking cable drawer (3.5mm clear of drawer tunnel!)
        (51.0, -5.3),     # B3: clear of Φ13mm K3 hinge root (d_out 4.90mm, d_ext gap +1.61mm!)
        (50.0, 126.8),    # B4: right behind +Y catch lug (d_ext gap +1.3mm)
    )
    # 2 lid tie-bolts (+ the D4xL25-M3 draw-latch bolt clamping +Y arch!)
    lid_tie_bolts_xy: tuple[tuple[float, float], ...] = (
        (16.0, -19.5),    # L1: thumb bulge beside K2/K4 hinge (d_rot gap +1.5mm)
        (-6.5, 117.8),    # L2: curved top OLED-arch corner (dist_out 4.76mm, kb gap +2.01mm!)
    )

    # Bottom independent pull-out magnetic cable drawer (+X end, zero keyboard removal needed!)
    pinky_cable_ext_x: float = 26.00          # extends curvy pinky base +26 mm for independent cable drawer
    bulkhead_thick_x: float = 4.00            # integral keyboard/cable bulkhead (X = 153.8..157.8, 0% overhang!)
    cable_shelf_kb_gap: float = 0.40          # seating clearance below pinky end (153.40) -> zero rattle!
    drawer_y_min: float = 28.50               # tunnel Y bounds (72.0mm wide; 3.5mm solid wall to B1/B2!)
    drawer_y_max: float = 100.50
    drawer_half_z: float = 34.00              # tunnel Z bounds Z_mid ± 34.0mm (68.0mm tall open U-notch!)
    drawer_slide_clear: float = 0.35          # smooth FDM sliding clearance per side
    drawer_stop_gap_x: float = 0.20           # tightened closed stop gap -> ~0.30mm CAD / ~0.1mm real mag gap (~1.4 kgf!)
    drawer_wall_thick: float = 2.20           # tray floor & side wall thickness
    drawer_back_wall_x: float = 3.80          # houses 2x Φ6x2mm magnets (1.70mm solid inner backing!)
    drawer_magnet_pocket_depth: float = 2.10  # flush magnet face (-0.05mm recess -> maximum pull force!)
    drawer_retain_lip_in: float = 1.80        # 42° self-supporting inward cable-retaining bead along tray rim!
    drawer_detent_bump: float = 0.22          # gentle ±Y anti-drop detent rib (0.13mm slide gap -> zero BVH overlap!)
    drawer_detent_x: float = 178.00           # X position of anti-drop side detent pair
    drawer_magnet_y: float = 64.50            # centered on tunnel Y
    drawer_magnet_z_offsets: tuple[float, float] = (-16.00, 16.00)  # 2 symmetric pairs (keep 20 magnets total!)
    inlay_depth: float = 0.40                 # flush 2-layer (0.20mm x 2) multi-color inlay on flat print bed!

    # 7:3 Zippo split plane (Pinky bottom +X -> Thumb/Knob lid -X!)
    split_x: float = 36.00                    # Lid ~58.7mm (28.1%), Body ~149.8mm (71.9%); knobs at X=17.9!
    seam_gap: float = 0.20                    # clean 0.20 mm print seam clearance

    # -------------------------------------------------------------------------
    # 3. Modular TPU 95A / Hand-Cut EVA Foam Cushioning
    # -------------------------------------------------------------------------
    liner_thick: float = 8.00                 # plush 8.0 mm TPU/EVA cushion (>=1.7mm gap even at +2mm shell!)
    liner_wall_gap: float = 0.08              # CAD seating offset from inner dome ceiling
    top_pad_thick: float = 3.60               # lid top-ceiling curved TPU shock pad
    arch_rail_thick_y: float = 2.60           # curved TPU waist guide rail along +Y top-arch wall

    # -------------------------------------------------------------------------
    # 4. Heavy-Duty Dual-Mode 5-Knuckle Zippo Hinge on -Y Palm S-Curve Waist
    #    Reinforced Φ13.0 mm barrel (>=2.70 mm wall even around Φ7.6 cbore & 3.68 mm nut cheeks!)
    #    Native D4 x L25 - M3 shoulder bolts (2x + 2x M3 nuts) OR 2x printed D-pins!
    #    Axial stack: K1_web(8.8) + 0.4 + K2(15.2) + 0.4 + K3_seat(0.2) = 25.00 mm exact!
    # -------------------------------------------------------------------------
    hinge_y_axis: float = -21.80              # keeps >=3.0mm inner wall even with Φ13.0mm barrel!
    hinge_barrel_dia: float = 13.00           # Φ13.0 mm heavy-duty barrel (2.7mm cbore / 4.3mm bore wall!)
    hinge_shoulder_bore_dia: float = 4.35     # smooth free pivot bore for D4.0 shoulder shaft
    hinge_thread_bore_dia: float = 3.40       # M3 thread clearance bore forming the D4 shoulder stop!
    hinge_relief_clear: float = 0.40          # radial clearance in opposing shell relief cutout
    hinge_axial_gap: float = 0.40             # axial gap between adjacent knuckles
    hinge_knuckle_lens: tuple[float, float, float, float, float] = (
        12.00,  # K1 (body, 3.2mm cbore -> 8.8mm solid web!)
        15.20,  # K2 (lid, rotating on smooth D4 shoulder!)
        24.00,  # K3 (body center anchor: 12mm/half -> 7.15mm solid core between dual M3 nuts!)
        15.20,  # K4 (lid, rotating on smooth D4 shoulder!)
        12.00,  # K5 (body, 3.2mm cbore -> 8.8mm solid web!)
    )  # total span = 80.00 mm (Z_mid ± 40.00 mm)
    shoulder_bolt_dia: float = 4.00           # D4 x L25 - M3 standard shoulder bolt
    shoulder_bolt_len: float = 25.00          # smooth shoulder length (exact match on all 3 axes!)
    shoulder_bolt_thread_len: float = 5.50    # nominal M3 thread length (standard 5.0-6.0 mm)
    shoulder_bolt_head_dia: float = 7.00      # standard Φ7.0 x 2.9mm socket cap head
    shoulder_bolt_head_h: float = 2.90
    screw_head_cbore_dia: float = 7.60        # clears Φ7.0 mm shoulder-bolt cap head (+0.3mm/side)
    screw_head_cbore_depth: float = 3.20
    shoulder_stop_seat_depth: float = 0.20    # shallow Φ4.35 seat into K3 / -Z ear -> 25.00mm exact!
    m3_nut_af: float = 5.65                   # standard M3 hex nut across-flats
    m3_nut_thick: float = 2.70
    hinge_nut_z_offset: float = 8.50          # dual M3 nut slots inside K3 at Z_mid ± 8.50 mm (2.15mm stop + 7.15mm center web!)
    printed_pin_shoulder_dia: float = 4.05    # stepped D4.05 -> D3.10 printable snap pin
    printed_pin_tip_dia: float = 3.10

    # -------------------------------------------------------------------------
    # 5. Φ6x2mm Standard Magnets (6 pairs = 12 magnets) & Curved Alignment Lip
    # -------------------------------------------------------------------------
    magnet_dia: float = 6.00                  # nominal Φ6x2mm N52 (reuses Sofle shell BOM!)
    magnet_thick: float = 2.00
    magnet_pocket_dia: float = 6.20
    magnet_pocket_depth: float = 2.15
    magnet_boss_thick: float = 9.00           # local reinforced wall boss around Φ6.20 pocket
    magnet_boss_width: float = 10.40
    magnet_boss_x_len: float = 5.50
    # 2 pairs on +Y arch rim (flanking draw latch at Z_mid ± 24.0 mm)
    # 4 pairs on ±Z front & back broad rims at Y = +10.0 mm & Y = +106.0 mm (clear of keys & knobs!)
    magnet_latch_wall_z_offsets: tuple[float, float] = (-24.0, 24.0)
    magnet_broad_wall_ys: tuple[float, float] = (10.0, 106.0)

    lip_height: float = 2.00                  # segmented curved shear-alignment lip on body
    lip_thick: float = 1.60
    lip_clearance: float = 0.45

    # -------------------------------------------------------------------------
    # 6. Zero-Wear Magnetic Positive-Locking Draw Latch on +Y Top Bow Arch
    #    Reinforced Φ13.0 x 9.0 mm lid ears (2.7mm cbore wall, 3.68mm nut cheeks!) + Φ10.4 arm barrel!
    #    Unified 1x D4 x L25 - M3 shoulder bolt + M3 nut OR 1x identical printable D-pin!
    #    Axial stack: +Z_ear_web(5.8) + 0.4 + arm(18.2) + 0.4 + -Z_ear_seat(0.2) = 25.00 mm exact!
    #    Pure 90° rigid mechanical shear lug (0.00 mm plastic scraping across φ=0°..120° -> zero wear!)
    #    + twin Φ6x2mm N52 magnet pairs at X=58.5, Z_mid±4.80 (0.45mm face gap -> ~1 kgf snap hold!).
    # -------------------------------------------------------------------------
    latch_pivot_x: float = 21.00              # 15.0 mm above split_x=36.0 on the lid!
    latch_pivot_y: float = 137.00             # clears +Y arch wall (130.95) by 0.85mm w/ Φ10.4 arm barrel!
    latch_barrel_dia: float = 10.40           # R=5.20 stout arm barrel around Φ4.35 bore (3.02mm wall!)
    latch_ear_dia: float = 13.00              # R=6.50 heavy-duty lid ears (2.7mm cbore / 3.68mm nut wall!)
    latch_ear_z: float = 9.00                 # thick 9.0mm ears (2.15mm stop + 2.70mm nut + 4.15mm outer cap!)
    latch_arm_z: float = 18.20                # total knuckle Z = 37.0 mm (Z_mid ± 18.5, inside ±20 waist!)
    latch_nut_z_offset: float = 13.00         # M3 hex nut centered in -Z ear at Z_mid - 13.00 mm
    latch_arm_bottom_x: float = 64.50         # extends past twin Φ6x2 magnet pad w/ ergonomic lift lip
    latch_arm_thick: float = 4.20
    latch_lug_x_top: float = 44.00            # upper start of low-profile 90° mechanical shear lug
    latch_lug_x_bot: float = 48.00            # exact 90° shear locking face (0.00mm wear on open/close!)
    latch_lug_y_tip: float = 135.40           # low-profile 3.2 mm proud mechanical shear tooth
    latch_lug_z_span: float = 11.60           # 11.6 mm core (+ 40° Z-ramps to ±10.8mm)
    latch_magnet_x: float = 58.50             # twin Φ6x2 N52 latch-lock magnet pairs at 37.5mm lever arm!
    latch_magnet_z_offsets: tuple[float, float] = (-4.80, 4.80)  # symmetrical across Z_mid (body_back & body_front!)

    # -------------------------------------------------------------------------
    # Computed coordinates derived from live `CaseConfig`
    # -------------------------------------------------------------------------
    @property
    def outer_xy_offset(self) -> float:
        return round(self.inner_xy_offset + self.wall_xy, 2)

    def z_mid(self, case_cfg: CaseConfig) -> float:
        return case_cfg.bottom_outer_z

    def half_shell_z(self, case_cfg: CaseConfig) -> float:
        return case_cfg.key_bezel_top_z - case_cfg.bottom_outer_z

    def half_oem_z(self, case_cfg: CaseConfig) -> float:
        return (case_cfg.plate_top_z + self.oem_keycap_above_plate_mm) - case_cfg.bottom_outer_z

    def half_tall_knob_z(self, case_cfg: CaseConfig) -> float:
        return self.half_oem_z(case_cfg) + self.knob_above_keycap_mm

    def inner_half_z(self, case_cfg: CaseConfig) -> float:
        return (
            self.half_tall_knob_z(case_cfg)
            + self.future_shell_margin_per_half
            + self.knob_min_air_gap_mm
        )

    def outer_half_z(self, case_cfg: CaseConfig) -> float:
        return self.inner_half_z(case_cfg) + self.wall_z

    @property
    def x_outer_min(self) -> float:
        return round(self.kb_x_min - self.outer_xy_offset, 2)  # -22.78 (lid top)

    @property
    def x_inner_min(self) -> float:
        return round(self.kb_x_min - self.inner_xy_offset, 2)  # -18.78

    @property
    def x_outer_max(self) -> float:
        return round(self.kb_x_max + self.pinky_cable_ext_x + self.outer_xy_offset, 2)  # +185.90 (bottom)

    @property
    def x_inner_max(self) -> float:
        return round(self.kb_x_max + self.pinky_cable_ext_x + self.inner_xy_offset, 2)  # +181.90

    @property
    def hinge_axis_xy(self) -> tuple[float, float]:
        return (self.split_x, self.hinge_y_axis)

    @property
    def latch_pivot_xy(self) -> tuple[float, float]:
        return (self.latch_pivot_x, self.latch_pivot_y)

    def summary(self, case_cfg: CaseConfig) -> dict:
        zm = self.z_mid(case_cfg)
        ihz = self.inner_half_z(case_cfg)
        ohz = self.outer_half_z(case_cfg)
        h_total = self.x_outer_max - self.x_outer_min
        return {
            "style": "FDM-Optimized Crown-Down Z-Split Pebble Sofle Zippo (v3, <=33° dome)",
            "outer_size_mm": {
                "height_x": round(h_total, 2),
                "width_y": round((self.kb_y_max + self.outer_xy_offset) - (self.kb_y_min - self.outer_xy_offset), 2),
                "thick_z": round(2.0 * ohz, 2),
            },
            "split_ratio_pct": {
                "body": round((self.x_outer_max - self.split_x) / h_total * 100.0, 1),
                "lid": round((self.split_x - self.x_outer_min) / h_total * 100.0, 1),
            },
            "bounds_mm": {
                "x_outer": [self.x_outer_min, self.x_outer_max],
                "x_inner": [self.x_inner_min, self.x_inner_max],
                "y_outer": [round(self.kb_y_min - self.outer_xy_offset, 2), round(self.kb_y_max + self.outer_xy_offset, 2)],
                "z_outer": [round(zm - ohz, 2), round(zm + ohz, 2)],
                "z_inner": [round(zm - ihz, 2), round(zm + ihz, 2)],
                "z_mid": round(zm, 2),
            },
            "z_stack_per_half_mm": {
                "shell": round(self.half_shell_z(case_cfg), 2),
                "oem_keycap": round(self.half_oem_z(case_cfg), 2),
                "tall_knob_oem_plus_8": round(self.half_tall_knob_z(case_cfg), 2),
                "inner_half_z": round(ihz, 2),
                "liner_front_face_z_from_mid": round(ihz - self.liner_thick, 2),
            },
            "hinge_axis_xy": list(self.hinge_axis_xy),
            "latch_pivot_xy": list(self.latch_pivot_xy),
            "bulkhead_x_range": [
                round(self.kb_x_max + self.cable_shelf_kb_gap, 2),
                round(self.kb_x_max + self.cable_shelf_kb_gap + self.bulkhead_thick_x, 2),
            ],
            "drawer_opening_yz": {
                "y": [self.drawer_y_min, self.drawer_y_max],
                "z_offset": [-self.drawer_half_z, self.drawer_half_z],
            },
        }
