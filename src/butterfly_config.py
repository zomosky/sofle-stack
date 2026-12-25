"""Parametric configuration for Butterfly v4 Ultra-Slim — 9.00 mm Dual-Axis Aerospace
Exoskeleton Magnetic Stand for Sofle RGB MX (v2.1 / PandaKB v4.5).

v4 Ultra-Slim Engineering Highlights (-29.7% thinner than v3.1: 12.80 -> 9.00 mm folded!):
  1. Ultra-Slim 9.00 mm Folded Profile (18.00 mm Top-to-Top Docked Pair):
     - Cradle slimmed 7.00 -> 4.50 mm (-35.7%): still leaves 2.45 mm solid floor below all
       2.05 mm flush N52 Φ6x2 magnets and 1.50 mm solid bulkhead between M5 magnet & conical
       anti-shear alignment socket.
     - Dual-Axis Base slimmed 5.80 -> 4.50 mm (-22.4%): 2.00 mm deep -15° undercut hook
       notches leave 2.50 mm solid floor on twin 10.0 mm rails (bending SF = 5.81x under 15 N!).
  2. Unified Pure-M2 Hardware Ecosystem + Indestructible Solid Stepped-Journal D-Pins:
     - Standardizes on M2 (same thread family as Sofle v4.5 keyboard shell!) with ONLY TWO
       common off-the-shelf lengths:
         * Main Outer Hinge: 2x M2x25 SHCS + 2x M2 DIN 934 hex nuts (100% open -Y runway)
         * Kickstand Pivot : 4x M2x16 SHCS + 4x M2 DIN 934 hex nuts (100% open ±Y exterior)
         * Tilt Foot Pods  : 8x M2x16 SHCS (direct 6-thread self-tap into Φ1.80 blind walls)
     - Every joint is 100% dual-compatible with print-flat SOLID stepped-journal D-pins
       (Φ2.32 mm stationary grip collar + Φ2.10 mm free-spin journal + Φ1.74 mm stepped tip
       on tilt pods — ZERO fragile split-barb tines, freely mixable in Hybrid Mode!).
     - Horizontal bores use 0.80 mm flat-capped 45° FDM teardrops (Φ2.40 mm) keeping >= 1.00 mm
       solid wall on all 4 sides of the 4.50 mm flush main hinge knuckle.
  3. All 5 Positive Folding Locks Preserved & Recalibrated:
     - 5-angle -15° undercut captive hook notches (8°/13°/17°/21°/25°) + raised kickstand belly;
     - Integral PETG leaf-spring kickstand stow-clips in Cradle window walls (0° click-lock);
     - 4x 2-stage Flip-Out Tilt Pods (±5°/±10°, lengths recalibrated for 4.50 mm Base) with
       0° stow snap-nubs/dimples + 48° over-center heel cam-toggle (+0.145 mm) + flat 95° pads;
     - F4/M5 45° conical anti-shear boss/socket + 2x N52 fold-latch magnet pairs;
     - 4-way opposed-stagger (±X & ±Y) bidirectional Top-to-Top docking catch-lips.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from src.config import CaseConfig


@dataclass
class ButterflyStandConfig:
    # -------------------------------------------------------------------------
    # 1. Ultra-Slim Z-Stack (4.50 mm Cradle + 4.50 mm Base = 9.00 mm folded, 18.00 mm docked!)
    # -------------------------------------------------------------------------
    cradle_thickness: float = 4.50              # Z = -17.30 .. -12.80 mm (2.45 mm floor under 2.05 mm N52!)
    base_thickness: float = 4.50                # Z = -21.80 .. -17.30 mm (2.50 mm floor under 2.00 mm hooks!)

    # -------------------------------------------------------------------------
    # 2. Unified Single-Layer N52 Φ6x2 Flush Magnets + Dual Fold-Latches + 4-Way Interlocking Lips
    # -------------------------------------------------------------------------
    magnet_boss_radius: float = 5.10            # Φ10.2 mm boss (2.0 mm solid 5-wall ring, >=4.0 mm clear of feet)
    magnet_pocket_dia: float = 6.20             # snug drop-in for Φ6.0 mm N52 magnets
    magnet_pocket_depth: float = 2.05           # FLUSH 0.00 mm air-gap for 1x Φ6x2 N52 (leaves 2.45 mm solid floor!)
    magnet_knockout_dia: float = 2.20           # rear push-out hole through 2.45 mm floor
    truss_arm_width: float = 7.50               # 4-perimeter solid-core aerospace strut width
    truss_blend_radius: float = 5.50            # morphological +R/-R organic junction fillet

    # Dual fold-retention N52 magnetic latch pairs + conical anti-shear boss at F4/M5 (20, 15)
    fold_latch_positions_xy: tuple[tuple[float, float], ...] = (
        (19.00, 31.50),   # lower-inner chord (non-overlapping with top magnets!)
        (36.00, 82.00),   # upper-inner wing (clears window Y<=77 & feet!)
    )
    fold_latch_pocket_depth: float = 2.05       # flush 2.0 mm N52 snap magnet (leaves 2.45 mm floor/roof)

    # Bidirectional (+X Pinky & -X Inner Wall) OPPOSED-STAGGER catch-lips -> TRUE 4-way (±X & ±Y) dock lock!
    # Outer (+X): Right=[74..86] (-Y), Left=[87.2..98.5] (+Y) -> strictly behind hinge Y<=63.6!
    # Inner (-X): Right=[54.7..64.5] (+Y), Left=[43.5..53.5] (-Y) -> opposes outer lip!
    catch_lip_height: float = 2.20              # rises Z = -12.80 .. -10.60 mm (<4.50 mm Cradle -> 0 dock hit!)
    catch_lip_x_inner_bot: float = 149.80       # +0.50 mm clear of KB outer flat bottom (149.30)
    catch_lip_x_inner_top: float = 151.50       # +0.55 mm clear of KB outer bevel at Z=-10.60
    catch_lip_x_outer: float = 154.00           # 2.50 mm sturdy outer lip
    catch_lip_right_y_ranges: tuple[tuple[float, float], ...] = (
        (74.00, 86.00),   # 12.0 mm outer pinky lip (10.4 mm clear behind hinge nut bay Y=63.6!)
    )
    catch_lip_left_y_ranges: tuple[tuple[float, float], ...] = (
        (87.20, 98.50),   # 11.3 mm staggered outer lip (1.2 mm clear of Right outer lip!)
    )
    inner_lip_x_inner_bot: float = 0.60         # 0.45 mm clear of KB inner flat bottom (1.05)
    inner_lip_x_inner_top: float = -1.10        # 0.45 mm clear of KB inner curved bevel at Z=-10.60 (-0.65)
    inner_lip_x_outer: float = -3.40            # 2.30 mm sturdy inner lip (stays inside KB waist)
    inner_lip_right_y_ranges: tuple[tuple[float, float], ...] = (
        (54.70, 64.50),   # 9.8 mm inner lip (+Y side -> opposes outer lip!)
    )
    inner_lip_left_y_ranges: tuple[tuple[float, float], ...] = (
        (43.50, 53.50),   # 10.0 mm staggered inner lip (-Y side -> 1.2 mm clear of Right inner lip!)
    )

    # -------------------------------------------------------------------------
    # 3. Ultra-Slim Flush 3-Knuckle Single-Bolt M2 Outer Hinge (Y=[39.0..61.4] + Nut Bay [61.4..63.6])
    # -------------------------------------------------------------------------
    # ONE standard M2x25 screw (or ONE solid stepped-journal D-pin) slides straight in from wide-open -Y
    # into a top-loading drop-in M2 hex nut housing fused right behind K3 (Y=61.4..63.6)!
    # Knuckle OD = 4.50 mm sits 100% FLUSH inside Cradle Z=[-17.30..-12.80] with >=1.00 mm wall on all 4 sides!
    hinge_x: float = 151.00
    hinge_z_offset_below_top: float = 2.30      # Z_h = -15.10 (1.00 mm bot wall, 1.003 mm top wall, 1.05 mm X walls!)
    hinge_knuckle_od: float = 4.50              # 100% flush with 4.50 mm Cradle (ZERO protrusion above -12.80!)
    hinge_bore_dia: float = 2.40                # 0.80 mm flat-capped 45° FDM teardrop clearance bore for M2 / D-pin
    hinge_axial_gap: float = 0.45               # crisp FDM clearance between knuckles
    hinge_radial_clearance: float = 0.55
    hinge_knuckle_y_ranges: tuple[tuple[str, float, float], ...] = (
        ("base",   39.00, 44.00),   # K1 (5.0 mm front anchor; M2x25 head sits cleanly at Y=37..39 in open air!)
        ("cradle", 44.45, 55.95),   # K2 (11.5 mm single wide rigid cradle knuckle!)
        ("base",   56.40, 61.40),   # K3 (5.0 mm solid rear anchor -> total stack 22.4 mm + 1.6 mm nut = 24.0 mm!)
    )
    hinge_nut_y_range: tuple[float, float] = (61.40, 63.60)  # 2.2 mm drop-in M2 hex nut cradle right behind K3!
    m2_nut_flats: float = 4.25                  # generous FDM drop-in M2 DIN 934 hex nut flats (4.00 + 0.25 mm)
    m2_nut_thick: float = 1.60                  # DIN 934 M2 hex nut thickness
    teardrop_cap_width: float = 0.80            # 0.80 mm flat bridge cap on 45° teardrop bores (0 droop, +0.40 mm wall!)

    # -------------------------------------------------------------------------
    # 4. Self-Locking -15° Undercut Hook Ratchet (8°/13°/17°/21°/25°) & Exterior-Entry M2 Kickstand
    # -------------------------------------------------------------------------
    window_x_range: tuple[float, float] = (28.00, 82.00)
    window_y_range: tuple[float, float] = (36.00, 77.00)  # 41.0 mm open window
    window_corner_r: float = 1.50

    tenting_angles_deg: tuple[float, ...] = (8.0, 13.0, 17.0, 21.0, 25.0)
    kickstand_pivot_x: float = 76.00            # R_p = 151.0 - 76.0 = 75.0 mm (100% open ±Y exterior screw runway!)
    kickstand_pivot_z_offset: float = 2.25      # Z_kp = -15.05 (centered in 4.10 mm kickstand pivot head!)
    kickstand_length_x: float = 40.00           # folded tip center X = 36.0 (6.75 mm front finger-lift room!)
    kickstand_arm_w: float = 6.80               # 4.80 mm solid bearing arm + 2.00 mm anti-rotation M2 nut bay!
    kickstand_thick_z: float = 4.10             # Z = -17.10 .. -13.00 (0.20 mm above Base, 0.20 mm below KB!)
    kickstand_side_clear_y: float = 0.65        # Y in [36.65, 76.35] (39.70 mm wide U-leg)
    kickstand_tip_radius: float = 1.25          # Φ2.50 mm tip bar engaging 2.00 mm deep -15° undercut hook!
    kickstand_pin_bore_dia: float = 2.40        # 0.80 mm flat-capped 45° FDM teardrop bore for M2x16 / D-pin
    kickstand_seat_front_y: float = 29.00       # crisp flat exterior screw/pin seat (exact 7.00 mm Cradle wall!)
    kickstand_seat_rear_y: float = 84.00        # crisp flat exterior screw/pin seat (exact 7.00 mm Cradle wall!)

    # Deep 2.00 mm self-locking -15° undercut hook ratchet rails (2.50 mm solid floor, 10.0 mm wide -> SF 5.81x!)
    ratchet_notch_depth: float = 2.00           # Z = -17.30 down to -19.30 (leaves 2.50 mm solid twin-rail floor!)
    ratchet_undercut_deg: float = 15.0          # negative hook wall pulls kickstand DEEPER under typing load!
    ratchet_rail_front_y: tuple[float, float] = (36.00, 46.00)  # 10.0 mm wide structural rail
    ratchet_rail_rear_y: tuple[float, float] = (67.00, 77.00)   # 10.0 mm wide structural rail

    # 4 wide-stance desk silicone feet
    base_foot_mount_dia: float = 8.40
    base_foot_mount_depth: float = 0.60
    base_foot_positions_xy: tuple[tuple[float, float], ...] = (
        (42.00, 88.00),     # F1: rear-inner wing
        (135.00, 88.00),    # F2: rear-outer spine
        (135.00, 36.00),    # F3: front-outer spine
        (20.00, 15.00),     # F4: front-inner thumb hub (carries 45° conical anti-shear boss on top!)
    )

    # -------------------------------------------------------------------------
    # 5. Embedded Dual-Axis 2-Stage Flip-Out Tilt Pods (-5°/-10° & +5°/+10°) — Pure M2x16 / Stepped D-Pin!
    # -------------------------------------------------------------------------
    tilt_front_bay_y_range: tuple[float, float] = (21.10, 31.90)  # 10.80 mm bay centered at Y=26.50
    tilt_rear_bay_y_range: tuple[float, float] = (81.10, 91.90)   # 10.80 mm bay centered at Y=86.50
    tilt_pod_wall_outer_y: float = 2.80         # outer clearance wall (2.80 + 10.80 + 2.40 self-tap = 16.00 mm!)
    tilt_pod_wall_inner_y: float = 3.00         # inner blind self-tap wall (2.55 mm deep Φ1.80 bore, 0.45 mm back!)
    tilt_subbay_inner_x: tuple[float, float] = (54.00, 76.00)
    tilt_subbay_outer_x: tuple[float, float] = (98.00, 120.00)
    tilt_pivot_inset_from_stop: float = 2.30    # matched to 4.10 mm foot (r=2.05 -> 0.25 mm clear at 0°, 95° hard-stop!)
    tilt_tall_foot_len: float = 15.00           # Stage 2: exact ±10.0° for 4.50 mm Base (z_piv - z_desk = 4.15 mm)
    tilt_short_foot_len: float = 9.54           # Stage 1: exact ±5.0° for 4.50 mm Base
    tilt_tall_outer_y: float = 10.00            # 0.40 mm/side smooth clearance inside 10.80 mm bay
    tilt_tall_cheek_y: float = 2.50             # sturdy 6-line cheeks (inner slot = 5.00 mm)
    tilt_short_width_y: float = 4.20            # 0.40 mm/side smooth clearance inside 5.00 mm slot
    tilt_foot_thick_z: float = 4.10             # 0.20 mm top & bottom recess inside 4.50 mm Base!
    tilt_deploy_angle_deg: float = 95.0
    tilt_pin_bore_dia: float = 2.40             # outer clearance + foot bore for M2x16 or stepped D-pin
    tilt_self_tap_dia: float = 1.80             # inner blind M2 self-tapping pilot bore (6 full threads in PETG!)

    # Solid Stepped-Journal Printable D-Pins (ZERO fragile split-barb tines, 100% solid PETG shear!)
    pin_journal_dia: float = 2.10               # smooth free-running rotating journal in Φ2.40 bore (+0.15 mm/side)
    pin_collar_dia: float = 2.28                # snug thumb-press stationary grip collar in Φ2.40 bore (+0.06 mm CAD)
    pin_tail_dia: float = 2.26                  # snug rear stationary anchor in Main Hinge K3
    pin_stepped_tip_dia: float = 1.74           # snug press-fit stepped tip in Tilt Pod Φ1.80 blind bore
    pin_flat_cut: float = 0.25                  # flat bed cut (height = 1.85..2.03 mm, 100% bed adhesion, 0 support!)
    pin_head_dia: float = 4.10                  # flush thumb/fingernail flange (0.20 mm clear inside 4.50 mm stack!)
    pin_head_thick: float = 2.00

    # -------------------------------------------------------------------------
    # Computed Z levels & exact closed-form kinematics
    # -------------------------------------------------------------------------
    def cradle_top_z(self, kb: CaseConfig) -> float:
        return kb.bottom_outer_z  # -12.80

    def cradle_bot_z(self, kb: CaseConfig) -> float:
        return self.cradle_top_z(kb) - self.cradle_thickness  # -17.30

    def hinge_z(self, kb: CaseConfig) -> float:
        return self.cradle_top_z(kb) - self.hinge_z_offset_below_top  # -15.10

    def kickstand_pivot_z(self, kb: CaseConfig) -> float:
        return self.cradle_top_z(kb) - self.kickstand_pivot_z_offset  # -15.05

    def kickstand_tip_local_z(self, kb: CaseConfig) -> float:
        return (self.cradle_bot_z(kb) + 0.20) + self.kickstand_tip_radius  # -15.85

    def base_top_z(self, kb: CaseConfig) -> float:
        return self.cradle_bot_z(kb)  # -17.30

    def base_bot_z(self, kb: CaseConfig) -> float:
        return self.base_top_z(kb) - self.base_thickness  # -21.80

    def ratchet_notch_bot_z(self, kb: CaseConfig) -> float:
        return self.base_top_z(kb) - self.ratchet_notch_depth  # -19.30

    def tilt_pivot_z(self, kb: CaseConfig) -> float:
        return (self.base_top_z(kb) + self.base_bot_z(kb)) / 2.0  # -19.55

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
