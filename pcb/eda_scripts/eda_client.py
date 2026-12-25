#!/usr/bin/env python3
"""EasyEDA Pro WebSocket Bridge HTTP Client.

Wraps the local EasyEDA Pro bridge server (default http://127.0.0.1:49620,
auto-discovering ports 49620..49629):
  - GET  /health
  - GET  /eda-windows
  - POST /eda-windows/select
  - POST /execute

Key engineering safeguards:
  1. Automatic chunking (`execute_batches`) to stay well under the bridge's
     30-second hard timeout (`REQUEST_TIMEOUT_MS = 30_000`).
  2. Structured error handling & configurable retry for transient errors.
  3. Dry-run & JS job manifest execution (`execute_manifest`) so generated
     library, schematic, and PCB jobs can be audited offline and executed
     reliably in one command once EasyEDA Pro connects.
  4. Built-in runtime environment & coordinate-system probe.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

SERVICE_ID = "easyeda-bridge"
PORT_START = 49620
PORT_END = 49629
MM_TO_MIL = 1.0 / 0.0254  # 39.37007874015748
MM_TO_SCH = 1.0 / 0.254   # 3.937007874015748 (0.01 inch = 10 mil)


class EdaBridgeError(RuntimeError):
    """Raised when the EasyEDA bridge is unreachable or returns an error."""

    def __init__(self, message: str, status_code: int | None = None, transient: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.transient = transient


class EdaNotConnectedError(EdaBridgeError):
    """Raised when the bridge is running but no EasyEDA window is attached."""


@dataclass
class BatchReport:
    description: str
    total_items: int
    total_batches: int
    succeeded_batches: int = 0
    results: list[Any] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0 and self.succeeded_batches == self.total_batches


class EasyEDAClient:
    """HTTP client for EasyEDA Pro WebSocket Bridge."""

    def __init__(
        self,
        base_url: str | None = None,
        window_id: str | None = None,
        timeout: float = 35.0,
        retries: int = 2,
        retry_delay: float = 1.5,
    ) -> None:
        self.base_url = base_url.rstrip("/") if base_url else None
        self.window_id = window_id
        self.timeout = timeout
        self.retries = retries
        self.retry_delay = retry_delay

    # ------------------------------------------------------------------
    # Discovery & Low-level HTTP
    # ------------------------------------------------------------------
    def _http_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
        base_url_override: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        url_root = (base_url_override or self.base_url or f"http://127.0.0.1:{PORT_START}").rstrip("/")
        url = f"{url_root}{path}"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        eff_timeout = timeout if timeout is not None else self.timeout
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=eff_timeout) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                body = {"error": raw or str(exc)}
            return exc.code, body
        except urllib.error.URLError as exc:
            raise EdaBridgeError(
                f"Cannot reach EasyEDA bridge at {url}: {exc.reason}",
                transient=True,
            ) from exc
        except TimeoutError as exc:
            raise EdaBridgeError(
                f"HTTP timeout ({eff_timeout:.1f}s) calling {url}",
                transient=True,
            ) from exc

    def discover(self, port_start: int = PORT_START, port_end: int = PORT_END) -> str:
        """Scan 49620..49629 and verify service == 'easyeda-bridge'."""
        if self.base_url:
            status, body = self._http_json("GET", "/health", timeout=2.0, base_url_override=self.base_url)
            if status == 200 and body.get("service") == SERVICE_ID:
                return self.base_url
            raise EdaBridgeError(f"Bridge at {self.base_url} failed handshake: status={status}, body={body}")

        for port in range(port_start, port_end + 1):
            candidate = f"http://127.0.0.1:{port}"
            try:
                status, body = self._http_json("GET", "/health", timeout=1.0, base_url_override=candidate)
                if status == 200 and body.get("service") == SERVICE_ID:
                    self.base_url = candidate
                    return candidate
            except EdaBridgeError:
                continue
        raise EdaBridgeError(f"No EasyEDA bridge server found on ports {port_start}-{port_end}")

    def ensure_url(self) -> str:
        if not self.base_url:
            self.discover()
        assert self.base_url is not None
        return self.base_url

    # ------------------------------------------------------------------
    # Bridge Endpoints
    # ------------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        self.ensure_url()
        status, body = self._http_json("GET", "/health", timeout=3.0)
        if status != 200 or body.get("service") != SERVICE_ID:
            raise EdaBridgeError(f"Unexpected /health response ({status}): {body}", status_code=status)
        # Normalize bridge field variations (edaConnected / edaWindowCount / connectedClients)
        win_count = body.get("edaWindowCount")
        if win_count is None:
            win_count = body.get("connectedClients")
        if win_count is None:
            win_count = 1 if body.get("edaConnected") else 0
        body["edaWindowCount"] = int(win_count)
        body["edaConnected"] = bool(body.get("edaConnected", int(win_count) > 0))
        body["connectedClients"] = int(win_count)
        return body

    def list_windows(self) -> dict[str, Any]:
        self.ensure_url()
        status, body = self._http_json("GET", "/eda-windows", timeout=3.0)
        if status != 200:
            raise EdaBridgeError(f"GET /eda-windows failed ({status}): {body}", status_code=status)
        return body

    def select_window(self, window_id: str) -> dict[str, Any]:
        self.ensure_url()
        status, body = self._http_json("POST", "/eda-windows/select", {"windowId": window_id}, timeout=5.0)
        if status != 200:
            raise EdaBridgeError(f"POST /eda-windows/select failed ({status}): {body}", status_code=status)
        self.window_id = window_id
        return body

    def ensure_connected(self) -> str:
        """Verify at least one EasyEDA window is connected and return activeWindowId."""
        info = self.health()
        if not info.get("edaConnected"):
            raise EdaNotConnectedError(
                "EasyEDA bridge is running, but no EasyEDA Pro window is connected. "
                "Please open EasyEDA Pro with the run-api-gateway extension enabled."
            )
        active = self.window_id or info.get("activeWindowId")
        if not active:
            win = self.list_windows()
            windows = win.get("windows") or []
            if not windows:
                raise EdaNotConnectedError("No connected EasyEDA windows reported by /eda-windows.")
            active = windows[0]["windowId"]
            self.select_window(active)
        return str(active)

    def execute(
        self,
        code: str,
        window_id: str | None = None,
        timeout: float | None = None,
        retries: int | None = None,
    ) -> Any:
        """Execute async JS snippet inside EasyEDA Pro and return the `return` value."""
        self.ensure_url()
        eff_retries = self.retries if retries is None else retries
        payload: dict[str, Any] = {"code": code}
        target_win = window_id or self.window_id
        if target_win:
            payload["windowId"] = target_win

        last_err: Exception | None = None
        for attempt in range(eff_retries + 1):
            try:
                status, body = self._http_json("POST", "/execute", payload, timeout=timeout)
                if status == 200 and body.get("success"):
                    return body.get("result")

                err_msg = str(body.get("error") or body)
                if status == 503 or "not connected" in err_msg.lower() or "disconnected" in err_msg.lower():
                    raise EdaNotConnectedError(f"EasyEDA window disconnected: {err_msg}", status_code=status)

                is_timeout = "timed out" in err_msg.lower()
                err = EdaBridgeError(
                    f"EDA execute failed (HTTP {status}): {err_msg}",
                    status_code=status,
                    transient=is_timeout,
                )
                if not err.transient or attempt >= eff_retries:
                    raise err
                last_err = err
            except EdaNotConnectedError:
                raise
            except EdaBridgeError as exc:
                if not exc.transient or attempt >= eff_retries:
                    raise
                last_err = exc

            sleep_s = self.retry_delay * (attempt + 1)
            time.sleep(sleep_s)

        assert last_err is not None
        raise last_err

    # ------------------------------------------------------------------
    # Batching & Manifest Execution
    # ------------------------------------------------------------------
    def execute_batches(
        self,
        items: Sequence[Any],
        js_builder: Callable[[list[Any], int, int], str],
        batch_size: int = 40,
        description: str = "batch-job",
        dry_run: bool = False,
        dump_dir: Path | None = None,
        pause_between_s: float = 0.05,
        stop_on_error: bool = True,
    ) -> BatchReport:
        """Split a large list of primitives into safe chunks to avoid the 30s bridge timeout."""
        t0 = time.monotonic()
        chunks = [list(items[i : i + batch_size]) for i in range(0, len(items), batch_size)]
        report = BatchReport(
            description=description,
            total_items=len(items),
            total_batches=len(chunks),
        )
        if dump_dir is not None:
            dump_dir.mkdir(parents=True, exist_ok=True)

        for idx, chunk in enumerate(chunks):
            code = js_builder(chunk, idx, len(chunks))
            if dump_dir is not None:
                (dump_dir / f"{description}_{idx:03d}.js").write_text(code, encoding="utf-8")

            if dry_run:
                report.succeeded_batches += 1
                report.results.append({"dryRun": True, "batch": idx, "count": len(chunk)})
                continue

            try:
                res = self.execute(code)
                report.succeeded_batches += 1
                report.results.append(res)
            except Exception as exc:  # noqa: BLE001
                report.errors.append({"batch": idx, "count": len(chunk), "error": str(exc)})
                if stop_on_error:
                    break

            if pause_between_s > 0 and idx + 1 < len(chunks):
                time.sleep(pause_between_s)

        report.elapsed_s = round(time.monotonic() - t0, 3)
        return report

    def execute_manifest(
        self,
        manifest_path: Path,
        dry_run: bool = False,
        start_step: int = 0,
        end_step: int | None = None,
        verbose: bool = True,
    ) -> list[dict[str, Any]]:
        """Execute a JSON manifest of ordered JS jobs: `{"jobs": [{"name": ..., "code": ...}]}`."""
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        jobs: list[dict[str, Any]] = data["jobs"] if isinstance(data, dict) else data
        selected = jobs[start_step:end_step]
        outputs: list[dict[str, Any]] = []

        if not dry_run:
            self.ensure_connected()

        for offset, job in enumerate(selected):
            idx = start_step + offset
            name = job.get("name", f"job_{idx:03d}")
            code = job["code"]
            t0 = time.monotonic()
            if dry_run:
                outputs.append({"index": idx, "name": name, "dryRun": True, "codeBytes": len(code)})
                if verbose:
                    print(f"[DRY-RUN {idx + 1}/{len(jobs)}] {name} ({len(code)} bytes)")
                continue

            res = self.execute(code)
            dt = round(time.monotonic() - t0, 3)
            outputs.append({"index": idx, "name": name, "elapsed_s": dt, "result": res})
            if verbose:
                preview = json.dumps(res, ensure_ascii=False)
                if len(preview) > 160:
                    preview = preview[:157] + "..."
                print(f"[OK {idx + 1}/{len(jobs)}] {name} ({dt:.2f}s) -> {preview}")

        return outputs

    # ------------------------------------------------------------------
    # Live Diagnostics & Coordinate Probe
    # ------------------------------------------------------------------
    def probe_environment(self) -> dict[str, Any]:
        """Inspect active project, document, libraries, and runtime API surface."""
        code = r"""
const project = await eda.dmt_Project.getCurrentProjectInfo().catch(() => null);
const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo().catch(() => null);
const projLib = await eda.lib_LibrariesList.getProjectLibraryUuid().catch(() => null);
const sysLib = await eda.lib_LibrariesList.getSystemLibraryUuid().catch(() => null);
const teams = await eda.dmt_Team.getAllTeamsInfo().catch(() => []);
const stringMethods = eda.pcb_PrimitiveString
  ? Object.getOwnPropertyNames(Object.getPrototypeOf(eda.pcb_PrimitiveString))
  : [];
const pourMethods = eda.pcb_PrimitivePour
  ? Object.getOwnPropertyNames(Object.getPrototypeOf(eda.pcb_PrimitivePour))
  : [];
return {
  project: project ? { uuid: project.uuid, name: project.name, friendlyName: project.friendlyName } : null,
  document: doc || null,
  projectLibraryUuid: projLib || null,
  systemLibraryUuid: sysLib || null,
  teams: (teams || []).map(t => ({ uuid: t.uuid, name: t.name })),
  pcbPrimitiveStringMethods: stringMethods,
  pcbPrimitivePourMethods: pourMethods,
};
"""
        return self.execute(code)

    def probe_pcb_pad_transform(self) -> dict[str, Any]:
        """Empirically verify EasyEDA Pro PCB rotation sign & BOTTOM-layer flip axis.

        Creates a temporary 2-pad footprint in the Project Library, places it on
        TOP (rot=0, rot=90) and BOTTOM (rot=0, rot=90) in the active PCB, reads
        back actual pad positions via `comp.getAllPins()`, and cleans up.
        """
        code = r"""
const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
if (!doc || doc.documentType !== 3) {
  throw new Error('probe_pcb_pad_transform requires an active PCB document (documentType === 3)');
}
const pcbUuid = doc.uuid;
const pcbTabId = doc.tabId;
const projLib = await eda.lib_LibrariesList.getProjectLibraryUuid();
if (!projLib) throw new Error('No project library UUID');

const ts = Date.now();
const fpName = `__PROBE_FP_${ts}`;
const symName = `__PROBE_SYM_${ts}`;
const devName = `__PROBE_DEV_${ts}`;

const fpUuid = await eda.lib_Footprint.create(projLib, fpName, undefined, 'temp coord probe');
const fpTab = await eda.lib_Footprint.openInEditor(fpUuid, projLib);
// Pad 1 at (+100, 0), Pad 2 at (0, +200) on TOP layer
await eda.pcb_PrimitivePad.create(1, '1', 100, 0, 0, ['RECT', 40, 40, 0], '', null, 0, 0, 0, false, 0);
await eda.pcb_PrimitivePad.create(1, '2', 0, 200, 0, ['RECT', 40, 40, 0], '', null, 0, 0, 0, false, 0);
await eda.pcb_Document.save(fpUuid);
await eda.dmt_EditorControl.closeDocument(fpTab);

const symUuid = await eda.lib_Symbol.create(projLib, symName, undefined, 2, 'temp probe sym');
const symTab = await eda.lib_Symbol.openInEditor(symUuid, projLib);
await eda.sch_PrimitivePin.create(-20, 0, '1', 'P1', 0, 10);
await eda.sch_PrimitivePin.create(20, 0, '2', 'P2', 180, 10);
await eda.sch_Document.save();
await eda.dmt_EditorControl.closeDocument(symTab);

const devUuid = await eda.lib_Device.create(
  projLib,
  devName,
  undefined,
  { symbol: { uuid: symUuid, libraryUuid: projLib }, footprint: { uuid: fpUuid, libraryUuid: projLib } },
  'temp probe',
  { designator: 'PROBE?', addIntoBom: false, addIntoPcb: true }
);

await eda.dmt_EditorControl.activateDocument(pcbTabId);
const results = {};
const cases = [
  { key: 'TOP_0',   layer: 1, rot: 0 },
  { key: 'TOP_90',  layer: 1, rot: 90 },
  { key: 'BOT_0',   layer: 2, rot: 0 },
  { key: 'BOT_90',  layer: 2, rot: 90 },
];
const createdIds = [];
for (const c of cases) {
  const comp = await eda.pcb_PrimitiveComponent.create({ libraryUuid: projLib, uuid: devUuid }, c.layer, 1000, 1000, c.rot, false);
  if (!comp) { results[c.key] = null; continue; }
  createdIds.push(comp.getState_PrimitiveId());
  const pins = await comp.getAllPins();
  results[c.key] = (pins || []).map(p => ({
    pad: p.getState_PadNumber(),
    dx: Math.round((p.getState_X() - 1000) * 100) / 100,
    dy: Math.round((p.getState_Y() - 1000) * 100) / 100,
    layer: p.getState_Layer(),
  }));
}
if (createdIds.length) await eda.pcb_PrimitiveComponent.delete(createdIds);
await eda.lib_Device.delete(devUuid, projLib).catch(() => {});
await eda.lib_Footprint.delete(fpUuid, projLib).catch(() => {});
await eda.lib_Symbol.delete(symUuid, projLib).catch(() => {});
return { pcbUuid, expectedLocal: { p1: [100, 0], p2: [0, 200] }, cases: results };
"""
        return self.execute(code)


def _build_cli() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="EasyEDA Pro WebSocket Bridge Client")
    p.add_argument("--url", help="Bridge base URL (default: auto-discover 49620..49629)")
    p.add_argument("--window", help="Target EDA windowId")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health", help="Check bridge health & EDA connection")
    sub.add_parser("windows", help="List connected EasyEDA windows")

    sel = sub.add_parser("select", help="Select active EasyEDA window")
    sel.add_argument("window_id")

    ex = sub.add_parser("exec", help="Execute inline JS code or a .js file")
    ex.add_argument("--code", help="Inline async JS body")
    ex.add_argument("--file", type=Path, help="Path to JS file")

    man = sub.add_parser("run-manifest", help="Run a JSON manifest of batched JS jobs")
    man.add_argument("manifest", type=Path)
    man.add_argument("--dry-run", action="store_true")
    man.add_argument("--start", type=int, default=0)
    man.add_argument("--end", type=int, default=None)

    sub.add_parser("probe", help="Inspect EDA project, document, and API runtime")
    sub.add_parser("probe-coords", help="Empirically verify PCB rotation & BOTTOM-flip transform")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_cli().parse_args(argv)
    client = EasyEDAClient(base_url=args.url, window_id=args.window)
    try:
        if args.cmd == "health":
            print(json.dumps(client.health(), indent=2, ensure_ascii=False))
        elif args.cmd == "windows":
            print(json.dumps(client.list_windows(), indent=2, ensure_ascii=False))
        elif args.cmd == "select":
            print(json.dumps(client.select_window(args.window_id), indent=2, ensure_ascii=False))
        elif args.cmd == "exec":
            code = args.file.read_text(encoding="utf-8") if args.file else args.code
            if not code:
                raise SystemExit("Provide --code or --file")
            res = client.execute(code)
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif args.cmd == "run-manifest":
            out = client.execute_manifest(args.manifest, dry_run=args.dry_run, start_step=args.start, end_step=args.end)
            print(json.dumps({"steps": len(out), "ok": True}, indent=2))
        elif args.cmd == "probe":
            print(json.dumps(client.probe_environment(), indent=2, ensure_ascii=False))
        elif args.cmd == "probe-coords":
            print(json.dumps(client.probe_pcb_pad_transform(), indent=2, ensure_ascii=False))
        return 0
    except EdaBridgeError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
