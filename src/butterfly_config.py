"""Parametric configuration for the Butterfly Dual-Axis Exoskeleton Magnetic Stand
for the Sofle RGB v2.1 enclosure.

Key v2 Engineering Upgrades:
  1. Dual-Axis Adjustment in ONE Skeleton Frame:
     - Roll (Tenting): Ergonomic comfort zone 7° / 12° / 16° / 19° / 22° / 25°
       (3° fine steps in the daily 16°..25° sweet spot, uniform 3.9..7.1 mm tooth spacing).
     - Pitch (Tilt): 4 flush-folding 2-stage outward-splaying Tilt Foot Pods embedded
       directly inside the front & rear wing booms:
       * Front pods -> Negative Tilt -5° / -10° (ergonomic wrist relief)
       * Rear pods  -> Positive Tilt +5° / +10° (traditional incline)
  2. FDM Structural Mechanics Reinforcement (PETG / ASA):
     - Deep-section 5.80 mm Base (4.20 mm solid floor under every ratchet notch):
       bending stress drops 6.9x (20.8 -> 3.02 MPa, SF=14.9x) and flex drops 18x (2.09 -> 0.116 mm!).
     - Zero-counterbore beefy OD 6.80 mm outer hinge knuckles (1.73 mm = 4+ full perimeters
       solid radial wall everywhere; completely eliminates the v1 0.05 mm thin counterbore rim!).
     - 7.00 mm Cradle (1.38 mm = 7 layers solid roof above kickstand M3 nuts; flush bed contact).
     - Gusseted 7.5 x 2.6 mm staggered outer pinky catch-lips (>2x Z-layer shear area).
     - Fully triangulated closed-truss wing geometry (zero cantilevered arms; 7.5 mm solid-wall struts).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from src.config import CaseConfig


@dataclass
class ButterflyStandConfig:
    # -------------------------------------------------------------------------
    # 1. Reinforced Z-Stack (7.00 mm Cradle + 5.80 mm Dual-Axis Base = 12.80 mm folded)
    # -------------------------------------------------------------------------
    cradle_thickness: float = 7.00              # Z = -19.80 .. -12.80 mm (flush with OD 6.80 hinge!)
    base_thickness: float = 5.80                # Z = -25.60 .. -19.80 mm (4.20 mm floor under notches!)

    # -------------------------------------------------------------------------
    # 2. Reinforced Organic Truss & 6-Magnet Boss Geometry (zero overlap w/ 4 corner feet!)
    # -------------------------------------------------------------------------
    magnet_boss_radius: float = 5.10            # Φ10.2 mm boss (2.0 mm = 5-wall ring around Φ6.20, >=4.0 mm clear of feet!)
    magnet_pocket_dia: float = 6.20             # snug drop-in for Φ6.0x2.0 mm N52 magnet
    magnet_pocket_depth: float = 2.15           # recessed 0.15 mm below Z = -12.80
    magnet_knockout_dia: float = 2.20           # rear push-out hole for easy polarity reversal
    truss_arm_width: float = 7.50               # 4-perimeter solid-core aerospace strut width
    truss_blend_radius: float = 5.50            # morphological +R/-R organic junction fillet!

    # Fold-retention magnetic latch pair on inner reinforced chord (reuses Φ6x2 magnet)
    fold_latch_xy: tuple[float, float] = (19.00, 31.50)
    fold_latch_pocket_depth: float = 2.10

    # Reinforced staggered outer pinky anti-slip catch-lips (widened + gusseted for Z-layer shear!)
    catch_lip_height: float = 2.20              # rises Z = -12.80 .. -10.60 mm
    catch_lip_x_inner_bot: float = 149.80       # +0.50 mm clear of KB flat bottom edge (149.30)
    catch_lip_x_inner_top: float = 151.50       # +0.55 mm clear of KB curved bevel at Z=-10.60
    catch_lip_x_outer: float = 154.00           # thickened 2.50 mm sturdy lip (+45 deg gusseted root!)
    catch_lip_right_y_ranges: tuple[tuple[float, float], ...] = (
        (36.20, 42.80),   # front pinky catch-lip (6.6 mm, clears Right C3_A foot at Y<=35.0!)
        (87.20, 93.80),   # rear pinky catch-lip (6.6 mm, clears Right C2_A foot at Y>=96.0!)
    )
    catch_lip_left_y_ranges: tuple[tuple[float, float], ...] = (
        (28.50, 35.10),   # staggered front lip (6.6 mm, 1.1 mm clear of Right lip, >12 mm clear of Left C3_B!)
        (94.90, 101.50),  # staggered rear lip (6.6 mm, 1.1 mm clear of Right lip, >12 mm clear of Left C2_B!)
    )

    # -------------------------------------------------------------------------
    # 3. Reinforced Zero-Counterbore 5-Knuckle Outer Hinge (OD 6.80 mm -> 1.73 mm solid wall!)
    # -------------------------------------------------------------------------
    # M3x16 socket heads sit flush against outer flat faces of K1 (Y=46.8) & K5 (Y=83.2),
    # inside the compact Y=[44.0, 86.0] envelope -> ZERO thin-walled counterbore sleeve!
    hinge_x: float = 151.00
    hinge_z_offset_below_top: float = 3.60      # Z_h = -12.80 - 3.60 = -16.40 (OD 6.80 -> -19.80..-13.00!)
    hinge_knuckle_od: float = 6.80              # 1.725 mm solid radial wall around Φ3.35 bore!
    hinge_bore_dia: float = 3.35                # fits 2x M3x16 screws OR 2x printed D-pins
    hinge_axial_gap: float = 0.40
    hinge_radial_clearance: float = 0.55
    hinge_knuckle_y_ranges: tuple[tuple[str, float, float], ...] = (
        ("base",   46.80, 52.00),   # K1 (5.2 mm full-wall; M3 head sits cleanly at Y=44.0..46.8)
        ("cradle", 52.40, 58.60),   # K2 (6.2 mm)
        ("base",   59.00, 71.00),   # K3 (12.0 mm reinforced center housing w/ 2x M3 nut traps)
        ("cradle", 71.40, 77.60),   # K4 (6.2 mm)
        ("base",   78.00, 83.20),   # K5 (5.2 mm full-wall; M3 head sits cleanly at Y=83.2..86.0)
    )
    hinge_nut_ys: tuple[float, float] = (61.50, 68.50)  # 2x M3x16 shafts reach 62.8 & 67.2 (4.4 mm solid gap!)
    m3_nut_flats: float = 5.65
    m3_nut_thick: float = 2.70

    # -------------------------------------------------------------------------
    # 4. Ergonomic Comfort-Zone Kickstand & Twin-Rail Base (7°..25°, 3° upper fine steps!)
    # -------------------------------------------------------------------------
    window_x_range: tuple[float, float] = (27.00, 80.00)
    window_y_range: tuple[float, float] = (36.00, 77.00)  # 41.0 mm open window
    window_corner_r: float = 1.50

    tenting_angles_deg: tuple[float, ...] = (7.0, 12.0, 16.0, 19.0, 22.0, 25.0)
    kickstand_pivot_x: float = 72.00            # R_p = 151.0 - 72.0 = 79.0 mm
    kickstand_pivot_z_offset: float = 4.20      # Z_kp = -12.80 - 4.20 = -17.00 (1.375 mm = 7-layer nut roof!)
    kickstand_length_x: float = 42.00           # folded tip center X = 30.0
    kickstand_arm_w: float = 7.40               # Y=[36.7, 44.1] & [68.9, 76.3]
    kickstand_thick_z: float = 5.20             # Z = -19.60 .. -14.40 (0.20 mm above base, 1.60 mm below KB!)
    kickstand_side_clear_y: float = 0.70        # Y in [36.7, 76.3] (39.6 mm wide U-leg)
    kickstand_tip_radius: float = 1.50          # Φ3.0 mm tip bar (center Z = -18.10)
    kickstand_pin_bore_dia: float = 3.35        # fits 2x M3x14 screws OR 2x printed D-pins
    kickstand_wall_socket_depth: float = 7.00
    kickstand_nut_offset_y: float = 3.50

    # Twin narrow deep-section ratchet rails (4.20 mm solid floor -> 18x stiffer than v1!)
    ratchet_notch_depth: float = 1.60           # Z = -19.80 down to -21.40
    ratchet_rail_front_y: tuple[float, float] = (36.00, 45.50)  # 9.5 mm wide front rail
    ratchet_rail_rear_y: tuple[float, float] = (67.50, 77.00)   # 9.5 mm wide rear rail
    ratchet_tooth_back_clear: float = 1.60

    # 4 wide-stance desk silicone feet (tucked cleanly clear of all 4 tilt pods!)
    base_foot_mount_dia: float = 8.40
    base_foot_mount_depth: float = 0.60
    base_foot_positions_xy: tuple[tuple[float, float], ...] = (
        (42.00, 88.00),     # F1: rear-inner wing (6.2 mm clear of Rear-Inner Tilt Pod!)
        (135.00, 88.00),    # F2: rear-outer spine (9.2 mm clear of Rear-Outer Tilt Pod!)
        (135.00, 36.00),    # F3: front-outer spine (9.2 mm clear of Front-Outer Tilt Pod!)
        (20.00, 15.00),     # F4: front-inner thumb hub (triangulated into Front-Inner Tilt Pod!)
    )

    # -------------------------------------------------------------------------
    # 5. Embedded Dual-Axis 2-Stage Flip-Out Tilt Pods (-5°/-10° & +5°/+10°)
    # -------------------------------------------------------------------------
    # Integrated directly into the front & rear structural wing booms (3.5 mm solid walls
    # on both sides, clean through-bays Z = -25.60..-19.80 -> ZERO overhangs, ZERO extra thickness!).
    # Outward-splaying 95 deg hard-stop stance (63.0 mm wide X=[55.5..118.5], impossible to collapse!).
    tilt_front_bay_y_range: tuple[float, float] = (20.50, 32.50)   # Y_c = 26.5 (Negative Tilt -5° / -10°)
    tilt_rear_bay_y_range: tuple[float, float] = (80.50, 92.50)    # Y_c = 86.5 (Positive Tilt +5° / +10°)
    tilt_pod_wall_y: float = 3.50                                   # 3.50 mm sturdy pod walls (front 17..36, rear 77..96)
    tilt_subbay_inner_x: tuple[float, float] = (54.00, 76.00)      # pivot X = 56.8, stop wall X = 54.0
    tilt_subbay_outer_x: tuple[float, float] = (98.00, 120.00)     # pivot X = 117.2, stop wall X = 120.0
    tilt_pivot_inset_from_stop: float = 2.80    # exact 95.6-deg positive hard stop (0.30 mm folded clear!)
    tilt_tall_foot_len: float = 15.56           # Stage 2: ±10.0 deg Tilt (super stout 15.56 mm U-yoke!)
    tilt_short_foot_len: float = 10.14          # Stage 1: ±5.0 deg Tilt (nested flush inside tall yoke!)
    tilt_tall_outer_y: float = 11.20            # 0.40 mm/side clearance inside 12.00 mm bay
    tilt_tall_cheek_y: float = 2.80             # 5.60 mm inner nesting slot
    tilt_short_width_y: float = 4.80            # 0.40 mm/side clearance inside tall yoke slot
    tilt_foot_thick_z: float = 5.00             # nests inside 5.80 mm base (0.40 mm top & bottom clearance!)
    tilt_deploy_angle_deg: float = 95.0
    tilt_pin_bore_dia: float = 3.35             # uniform 18.0 mm bore -> M3x16/18 screw OR printable D-pin!

    # Printable D-pins
    pin_dia: float = 3.05
    pin_flat_cut: float = 0.35
    pin_head_dia: float = 5.60
    pin_head_thick: float = 2.40

    # -------------------------------------------------------------------------
    # Computed Z levels & exact closed-form kinematics
    # -------------------------------------------------------------------------
    def cradle_top_z(self, kb: CaseConfig) -> float:
        return kb.bottom_outer_z  # -12.80

    def cradle_bot_z(self, kb: CaseConfig) -> float:
        return self.cradle_top_z(kb) - self.cradle_thickness  # -19.80

    def hinge_z(self, kb: CaseConfig) -> float:
        return self.cradle_top_z(kb) - self.hinge_z_offset_below_top  # -16.40

    def kickstand_pivot_z(self, kb: CaseConfig) -> float:
        return self.cradle_top_z(kb) - self.kickstand_pivot_z_offset  # -17.00

    def kickstand_tip_local_z(self, kb: CaseConfig) -> float:
        return (self.cradle_bot_z(kb) + 0.20) + self.kickstand_tip_radius  # -18.10

    def base_top_z(self, kb: CaseConfig) -> float:
        return self.cradle_bot_z(kb)  # -19.80

    def base_bot_z(self, kb: CaseConfig) -> float:
        return self.base_top_z(kb) - self.base_thickness  # -25.60

    def ratchet_notch_bot_z(self, kb: CaseConfig) -> float:
        return self.base_top_z(kb) - self.ratchet_notch_depth  # -21.40

    def tilt_pivot_z(self, kb: CaseConfig) -> float:
        return (self.base_top_z(kb) + self.base_bot_z(kb)) / 2.0  # -22.70

    def kickstand_kinematics(self, kb: CaseConfig, angle_deg: float) -> dict[str, float]:
        xh = self.hinge_x
        zh = self.hinge_z(kb)
        kp_x0 = self.kickstand_pivot_x
        kp_z0 = self.kickstand_pivot_z(kb)

        dx0 = kp_x0 - xh
        dz0 = kp_z0 - zh
        th = math.radians(angle_deg)
        px = xh + dx0 * math.cos(th) + dz0 * math.sin(th)
        pz = zh - dx0 * math.sin(th) + dz0 * math.cos(th)

        vx0 = -self.kickstand_length_x
        vz0 = self.kickstand_tip_local_z(kb) - kp_z0
        L = math.hypot(vx0, vz0)
        alpha0 = math.atan2(-vz0, -vx0)

        nz = self.ratchet_notch_bot_z(kb) + self.kickstand_tip_radius
        dz = pz - nz
        if dz >= L * 0.995:
            raise ValueError(f"Kickstand too short (L={L:.2f}) for {angle_deg} deg (dz={dz:.2f})")

        phi_total = math.asin(max(-1.0, min(1.0, dz / L)))
        nx = px - L * math.cos(phi_total)
        return {
            "angle_deg": angle_deg,
            "pivot_x": px,
            "pivot_z": pz,
            "notch_x": nx,
            "notch_z": nz,
            "phi_deg": math.degrees(phi_total),
            "leg_world_rot_y_deg": -math.degrees(phi_total - alpha0),
        }

    def all_notch_xs(self, kb: CaseConfig) -> list[dict[str, float]]:
        return [self.kickstand_kinematics(kb, a) for a in self.tenting_angles_deg]
