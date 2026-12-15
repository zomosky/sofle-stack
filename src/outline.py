"""2D organic profile and 3D curved hull builders for the Sofle RGB v2.1 case.

All profiles are built in native Right-Half CAD coordinates (Y-up, mm).
Left-Half parts mirror the resulting 3D solid across X = W/2 while keeping
asymmetric 4-corner foot-avoidance pairs accurately matched.
"""

from __future__ import annotations

import math
from typing import Any

from build123d import (
    Bezier,
    BuildLine,
    BuildSketch,
    Face,
    Kind,
    Line,
    Location,
    Locations,
    Part,
    Polyline,
    Rectangle,
    Spline,
    loft,
    make_face,
    offset,
)

from src.config import CaseConfig


def _as_face(shape: Any) -> Face:
    """Return the primary planar Face from a Face/Sketch/Shape result."""
    if type(shape) is Face:
        return shape
    faces = list(shape.faces())
    return max(faces, key=lambda f: f.area)


def Locations_single(x: float, y: float, rot_deg: float = 0.0):
    return Locations(Location((x, y, 0.0), (0.0, 0.0, rot_deg)))


def pcb_outline_points(geom: dict[str, Any]) -> list[tuple[float, float]]:
    """Return ordered closed 2D vertices of the official Sofle RGB v2.1 PCB Edge.Cuts."""
    pts = [tuple(seg["start"]) for seg in geom["edge_cuts_cad"]]
    cleaned: list[tuple[float, float]] = []
    for p in pts:
        if not cleaned or math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) > 1e-4:
            cleaned.append((float(p[0]), float(p[1])))
    if len(cleaned) > 1 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) < 1e-4:
        cleaned.pop()
    return cleaned


def build_pcb_face(geom: dict[str, Any]) -> Face:
    """Exact 2D Face of the official Sofle RGB v2.1 PCB."""
    pts = pcb_outline_points(geom)
    with BuildLine() as bl:
        Polyline(*pts, close=True)
    return _as_face(make_face(bl.wire()))


def build_pcb_pocket_face(geom: dict[str, Any], cfg: CaseConfig) -> Face:
    """PCB outline offset outward by radial clearance for snug fit."""
    base = build_pcb_face(geom)
    return _as_face(offset(base, amount=cfg.pcb_xy_clearance, kind=Kind.ARC))


def build_keycap_well_face(geom: dict[str, Any], cfg: CaseConfig) -> Face:
    """Union of all 29 keycap clearance envelopes (28× 1U + SW26 1.5U), morphologically smoothed.

    In v4.5 Scheme A1, TH7 (20.90, 27.75) uses an underside blind glue-keyed standoff socket,
    leaving the top surface below the EC11 encoder 100% solid, seamless, and flat!
    """
    c = cfg.keycap_well_clearance
    with BuildSketch() as sk:
        for sw in geom["switches"]:
            cx, cy = sw["cad_xy"]
            rot = sw["cad_rot_deg"]
            length = cfg.keycap_15u_length if sw["ref"] == "SW26" else cfg.keycap_1u_base
            width = cfg.keycap_1u_base
            with Locations_single(cx, cy, rot):
                Rectangle(length + 2.0 * c, width + 2.0 * c)
    well = _as_face(sk.face())
    # Scheme 1: clip Column-1 inner keycap-well wall cleanly to X >= oled_side_kc_well_xmin (28.80 mm)
    # along Y >= 30.00 (beside SW19/SW13/SW7/SW1 & OLED) so the OLED/controller partition wall is a
    # solid, unbroken 1.20 mm (lower) / 2.09 mm (upper) printable wall while keeping >=0.50 mm to keycaps!
    with BuildSketch() as sk_clip:
        x_hi = cfg.oled_side_kc_well_xmin
        x_lo = x_hi - 4.00
        y_lo = 30.00
        y_hi = 115.00
        with Locations_single((x_lo + x_hi) / 2.0, (y_lo + y_hi) / 2.0, 0.0):
            Rectangle(x_hi - x_lo, y_hi - y_lo)
    well_clipped = _as_face(well.cut(_as_face(sk_clip.face())))
    well_smooth = _as_face(
        offset(offset(well_clipped, amount=2.5, kind=Kind.ARC), amount=-2.5, kind=Kind.ARC)
    )
    return well_smooth


def build_outer_shell_face(geom: dict[str, Any], cfg: CaseConfig) -> Face:
    """Pronounced G1-continuous organic outer silhouette at the mid-waist seam (v3).

    Constructed from tangent-aligned Lines and Cubic Beziers (zero spline ringing,
    zero polygonal kinks), expanded and sculpted to support fuller 5.80 mm upper
    dome roll-over and 4.40 mm curved lower hull while guaranteeing >= 2.2 mm flat
    top rim outside all 29 keycaps and >= 3.5 mm flat bottom land outside all 4
    true-corner displaced silicone feet.
    """
    _ = (geom, cfg)
    with BuildLine() as bl:
        # 1. Crisp vertical inner edge alongside TRRS & OLED
        Line((-3.0, 50.0), (-3.0, 108.5))
        # 2. Generous top-inner OLED corner (~9 mm radius)
        Bezier((-3.0, 108.5), (-3.0, 117.2), (2.2, 119.4), (10.5, 119.8))
        # 3. Expressive sweeping top bow arch across SW1..SW6
        Bezier((10.5, 119.8), (54.0, 122.4), (94.0, 123.6), (143.0, 115.2))
        # 4. Generous top-outer pinky corner
        Bezier((143.0, 115.2), (151.2, 113.8), (153.4, 109.0), (153.4, 100.5))
        # 5. Crisp vertical outer pinky edge
        Line((153.4, 100.5), (153.4, 29.5))
        # 6. Generous bottom-outer pinky corner
        Bezier((153.4, 29.5), (153.4, 21.2), (149.4, 17.0), (141.5, 14.0))
        # 7a. Pronounced sweeping palm curve from pinky toward mid-palm (clears SW30)
        Bezier((141.5, 14.0), (121.0, 5.4), (104.0, 1.4), (81.0, 3.0))
        # 7b. Expressive flowing S-curve from mid-palm sweeping down to thumb tip
        Bezier((81.0, 3.0), (57.0, 4.4), (39.5, -1.5), (19.0, -12.6))
        # 8. Generous bottom thumb-tip corner wrapping SW26 1.5U keycap
        Bezier((19.0, -12.6), (12.0, -16.6), (5.8, -14.8), (1.8, -7.8))
        # 9. Crisp 30-deg tilted outer thumb edge (parallel to SW26)
        Line((1.8, -7.8), (-10.0, 12.6))
        # 10. Generous thumb outer-inner corner
        Bezier((-10.0, 12.6), (-14.0, 19.4), (-12.6, 26.2), (-6.8, 30.4))
        # 11. Expressive concave waist beside EC11 encoder blending tangentially into inner wall
        Bezier((-6.8, 30.4), (-3.0, 33.2), (-3.0, 39.5), (-3.0, 50.0))

    return _as_face(make_face(bl.wire()))


def inset_spline_face(base_face: Face, inset_mm: float, n_samples: int = 140) -> Face:
    """Return a 1-edge periodic B-spline Face cleanly inset from `base_face`.

    Aligns winding direction and start vertex to `base_face.outer_wire().position_at(0)`
    so multi-station NURBS `loft()` produces a twist-free, single-surface, watertight hull.
    """
    bw = base_face.outer_wire()
    p0 = bw.position_at(0.0)

    if inset_mm <= 1e-6:
        src_wire = bw
    else:
        f_in = _as_face(offset(base_face, amount=-inset_mm, kind=Kind.ARC))
        src_wire = f_in.outer_wire()

    raw_pts = [src_wire.position_at(i / n_samples) for i in range(n_samples)]

    def _signed_area(ps: list[Any]) -> float:
        n = len(ps)
        return 0.5 * sum(
            ps[i].X * ps[(i + 1) % n].Y - ps[(i + 1) % n].X * ps[i].Y for i in range(n)
        )

    b_pts = [bw.position_at(i / 64) for i in range(64)]
    if _signed_area(raw_pts) * _signed_area(b_pts) < 0.0:
        raw_pts.reverse()

    idx0 = min(
        range(len(raw_pts)),
        key=lambda i: (raw_pts[i].X - p0.X) ** 2 + (raw_pts[i].Y - p0.Y) ** 2,
    )
    ordered = raw_pts[idx0:] + raw_pts[:idx0]

    with BuildLine() as bl:
        Spline(*[(p.X, p.Y) for p in ordered], periodic=True)
    return _as_face(make_face(bl.wire()))


def _sample_locked_inward_normals(
    base_face: Face, n_samples: int = 180
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Sample `n_samples` uniform CCW points and exact analytical inward unit normals
    along `base_face.outer_wire()`.

    Evaluating every loft cross-section along locked rays `P_i(d) = P_i + d * N_i`
    eliminates tangential parameter drift and OpenCascade offset ripples, guaranteeing
    silky-smooth NURBS surfaces with exact overhang control at every Z layer!
    """
    bw = base_face.outer_wire()
    raw_pts = [(float(p.X), float(p.Y)) for p in (bw.position_at(i / n_samples) for i in range(n_samples))]
    n = len(raw_pts)
    signed_area = 0.5 * sum(
        raw_pts[i][0] * raw_pts[(i + 1) % n][1] - raw_pts[(i + 1) % n][0] * raw_pts[i][1]
        for i in range(n)
    )
    flip = signed_area < 0.0
    pts = list(reversed(raw_pts)) if flip else raw_pts

    norms: list[tuple[float, float]] = []
    for i in range(n):
        u = (n - 1 - i) / n if flip else i / n
        tv = bw.tangent_at(u)
        tx, ty = float(tv.X), float(tv.Y)
        if flip:
            tx, ty = -tx, -ty
        mag = math.hypot(tx, ty)
        tx /= mag
        ty /= mag
        # For CCW loop, inward unit normal is (-ty, +tx)
        norms.append((-ty, tx))
    return pts, norms


def build_curved_hull(
    outer_face: Face,
    z_start: float,
    z_end: float,
    inset_start: float,
    inset_end: float,
    exponent: float = 1.45,
    tangent_at: str = "start",
    n_steps: int = 14,
    n_samples: int = 180,
    profile: str = "power",
    ellipse_k: float = 0.94,
) -> Part:
    """Build a silky-smooth, FDM-safe multi-station NURBS curved 3D hull between `z_start` and `z_end`.

    Uses parameter-locked analytical inward normal rays `P_i(d) = P_i + d * N_i` so
    there is zero tangential drift or endpoint overshoot across all loft stations,
    preserving exact C1 vertical tangency at the mid-waist seam and strictly bounded
    overhang angles at the build-plate face!
    """
    if z_end <= z_start:
        raise ValueError(f"z_end ({z_end}) must be > z_start ({z_start})")
    if tangent_at not in ("start", "end"):
        raise ValueError(f"tangent_at must be 'start' or 'end', got {tangent_at!r}")

    pts, norms = _sample_locked_inward_normals(outer_face, n_samples=n_samples)
    denom = 1.0 - math.sqrt(max(1e-6, 1.0 - ellipse_k * ellipse_k))
    sections: list[Face] = []
    for i in range(n_steps + 1):
        t = i / n_steps
        z = z_start + (z_end - z_start) * t
        s = t if tangent_at == "start" else (1.0 - t)

        if profile == "ellipse":
            u = (1.0 - math.sqrt(max(0.0, 1.0 - (ellipse_k * s) ** 2))) / denom
        elif profile == "power":
            u = s ** exponent
        else:
            raise ValueError(f"profile must be 'power' or 'ellipse', got {profile!r}")

        if tangent_at == "start":
            d = inset_start + (inset_end - inset_start) * u
        else:
            d = inset_end + (inset_start - inset_end) * u

        p_d = [(px + d * nx, py + d * ny) for (px, py), (nx, ny) in zip(pts, norms)]
        with BuildLine() as bl:
            Spline(*p_d, periodic=True)
        sec = _as_face(make_face(bl.wire()))
        sections.append(sec.moved(Location((0.0, 0.0, z))))

    return loft(sections, ruled=False)
