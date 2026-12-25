#!/usr/bin/env python3
"""One-Click EasyEDA Pro 4.1.117 End-to-End Orchestrator for Sofle RGB v2.1+ (Improved).

Runs all four verified manifest phases sequentially against the local EasyEDA Pro
WebSocket Bridge (http://127.0.0.1:49620):
  Phase 0: `out_jobs/00_init_project.json`   — Create/open project `Sofle-RGB-v2.1-Improved`
  Phase 1: `out_jobs/01_library_jobs.json`   — Create 25 exact Project Library devices (LCSC + 3D models)
  Phase 2: `out_jobs/02_schematic_jobs.json` — Draw 8-zone schematic, wire all 103 nets, run SCH DRC
  Phase 3: `out_jobs/03_pcb_build_jobs.json` — Edge.Cuts, keepouts, importChanges, placement, pad readback
                                               check, 2-layer traces & vias, GND pours, silkscreen, PCB DRC

Usage:
  # Offline dry-run validation (no live EasyEDA needed):
  python run_all_eda.py --dry-run

  # Live push to EasyEDA Pro 4.1.117 (after verifying bridge on 49620):
  python run_all_eda.py --window-id 1cefb821-3e7c-490f-8f16-1dcfc62c345a

  # Run a single phase or resume from a specific job:
  python run_all_eda.py --stage pcb --resume-from pcb_04_tracks_001
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from eda_client import EasyEDAClient

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_JOBS_DIR = SCRIPT_DIR / "out_jobs"

PHASE_FILES = [
    ("init", "00_init_project.json"),
    ("library", "01_library_jobs.json"),
    ("schematic", "02_schematic_jobs.json"),
    ("pcb", "03_pcb_build_jobs.json"),
]


def run_pipeline(
    jobs_dir: Path,
    stage: str = "all",
    dry_run: bool = False,
    port: int | None = None,
    window_id: str | None = None,
    resume_from: str | None = None,
    stop_on_pad_mismatch: bool = True,
) -> dict[str, Any]:
    selected = PHASE_FILES if stage == "all" else [p for p in PHASE_FILES if p[0] == stage]
    if not selected:
        raise ValueError(f"Unknown stage '{stage}'. Expected one of: all, init, library, schematic, pcb")

    # Verify all required manifests exist before starting
    loaded: list[tuple[str, Path, dict[str, Any]]] = []
    for phase_name, fname in selected:
        fpath = jobs_dir / fname
        if not fpath.exists():
            raise FileNotFoundError(f"Required manifest not found: {fpath}")
        manifest = json.loads(fpath.read_text(encoding="utf-8"))
        loaded.append((phase_name, fpath, manifest))

    if dry_run:
        summary = {"mode": "dry-run", "phases": []}
        total_jobs = 0
        for phase_name, fpath, manifest in loaded:
            jobs = manifest.get("jobs", [])
            max_bytes = max((len(j["code"].encode("utf-8")) for j in jobs), default=0)
            summary["phases"].append({
                "phase": phase_name,
                "file": str(fpath),
                "jobCount": len(jobs),
                "maxCodeBytes": max_bytes,
                "firstJob": jobs[0]["name"] if jobs else None,
                "lastJob": jobs[-1]["name"] if jobs else None,
            })
            total_jobs += len(jobs)
        summary["totalJobs"] = total_jobs
        return summary

    base_url = f"http://127.0.0.1:{port}" if port else "http://127.0.0.1:49620"
    client = EasyEDAClient(base_url=base_url, window_id=window_id)
    health = client.health()
    connected = bool(
        health.get("edaConnected")
        or (health.get("edaWindowCount") or 0) > 0
        or (health.get("connectedClients") or 0) > 0
    )
    if not connected:
        raise RuntimeError(f"EasyEDA Pro bridge at {client.base_url} has 0 connected windows: {health}")
    if window_id:
        client.select_window(window_id)

    transcript: dict[str, Any] = {
        "mode": "live",
        "baseUrl": client.base_url,
        "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "health": health,
        "results": [],
    }
    resuming = resume_from is not None

    for phase_name, fpath, manifest in loaded:
        jobs = manifest.get("jobs", [])
        print(f"\n=== Phase [{phase_name}] ({len(jobs)} jobs from {fpath.name}) ===")
        for idx, job in enumerate(jobs, 1):
            jname = job["name"]
            if resuming:
                if jname == resume_from:
                    resuming = False
                else:
                    continue

            t0 = time.time()
            print(f"  [{idx:02d}/{len(jobs):02d}] {jname} ... ", end="", flush=True)
            res = client.execute(job["code"], retries=2)
            dt = round(time.time() - t0, 2)
            print(f"OK ({dt}s) -> {json.dumps(res, ensure_ascii=False)[:140]}")
            transcript["results"].append({
                "phase": phase_name,
                "job": jname,
                "elapsedSec": dt,
                "result": res,
            })

            # Safety gate: abort BEFORE laying traces if live pad readback detects coordinate mismatch!
            if (
                stop_on_pad_mismatch
                and jname == "pcb_03_verify_pad_readback"
                and isinstance(res, dict)
                and res.get("mismatchCount", 0) > 0
            ):
                raise RuntimeError(
                    f"Pad readback mismatch detected BEFORE routing! maxErrMm={res.get('maxErrMm')}, "
                    f"mismatches={res.get('mismatches')}. Inspect bottom-layer flip/rotation before continuing."
                )

    log_path = jobs_dir / "live_execution_log.json"
    log_path.write_text(json.dumps(transcript, indent=2, ensure_ascii=False), encoding="utf-8")
    transcript["logPath"] = str(log_path)
    return transcript


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run full EasyEDA Pro Sofle RGB v2.1+ automated build pipeline")
    parser.add_argument("--jobs-dir", type=Path, default=DEFAULT_JOBS_DIR)
    parser.add_argument("--stage", choices=["all", "init", "library", "schematic", "pcb"], default="all")
    parser.add_argument("--dry-run", action="store_true", help="Validate all manifests offline without connecting")
    parser.add_argument("--port", type=int, default=None, help="Bridge port (default auto-discover 49620-49629)")
    parser.add_argument("--window-id", default=None, help="Target EasyEDA Pro windowId")
    parser.add_argument("--resume-from", default=None, help="Skip jobs until matching job name")
    parser.add_argument("--ignore-pad-mismatch", action="store_true", help="Do not stop on pad readback mismatch")
    args = parser.parse_args(argv)

    try:
        out = run_pipeline(
            jobs_dir=args.jobs_dir,
            stage=args.stage,
            dry_run=args.dry_run,
            port=args.port,
            window_id=args.window_id,
            resume_from=args.resume_from,
            stop_on_pad_mismatch=not args.ignore_pad_mismatch,
        )
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(f"\n[ERROR] Pipeline aborted: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
