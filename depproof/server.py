"""Local-only HTTP/JSON API & static web server for DepProof."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from .audit import audit_workspace, build_resolved_graph, simulate_upgrade
from .importers import export_lockfile, import_manifest
from .models import SolverOptions, Workspace
from .presets import get_preset, list_presets
from .proof import build_proof_graph
from .repair import find_verified_repairs
from .semver import Version, filter_versions, parse_constraint
from .solver import solve_workspace


WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def _parse_options(raw: Dict[str, Any]) -> SolverOptions:
    strategy = str(raw.get("strategy", "highest")).lower()
    if strategy not in ("highest", "lowest"):
        strategy = "highest"
    return SolverOptions(
        strategy=strategy,
        allow_yanked=bool(raw.get("allow_yanked", False)),
        include_prereleases=bool(raw.get("include_prereleases", False)),
        record_trace=bool(raw.get("record_trace", True)),
    )


def analyze_payload(body: Dict[str, Any]) -> Dict[str, Any]:
    """Run full PubGrub solve + proof/graph + verified repairs + ecosystem audit."""
    ws = Workspace.from_dict(body.get("workspace") or body)
    opts = _parse_options(body.get("options") or {})

    val_errors = ws.validate()
    if val_errors:
        return {
            "ok": False,
            "error": "; ".join(val_errors),
            "validation_errors": val_errors,
        }

    result = solve_workspace(ws, opts)
    response: Dict[str, Any] = {
        "ok": True,
        "sat": result.sat,
        "root_name": ws.name,
        "root_version": ws.root_version,
        "solution": result.solution,
        "stats": result.stats.to_dict(),
        "trace": [ev.to_dict() for ev in result.trace],
        "incompatibilities": {
            str(k): v.to_dict() for k, v in result.incompatibilities.items()
        },
        "error": result.error,
    }

    if result.sat:
        response["graph"] = build_resolved_graph(ws, result)
        response["audit"] = audit_workspace(ws, result, opts)
        response["proof"] = None
        response["repairs"] = []
    else:
        response["graph"] = None
        response["audit"] = audit_workspace(ws, result, opts)
        if result.failure_incompatibility is not None:
            response["proof"] = build_proof_graph(result.failure_incompatibility, ws.name)
            repairs = find_verified_repairs(ws, result, opts)
            response["repairs"] = [r.to_dict() for r in repairs]
        else:
            response["proof"] = None
            response["repairs"] = []

    return response


def range_algebra_payload(body: Dict[str, Any]) -> Dict[str, Any]:
    """Compute exact SemVer / PEP 440 interval algebra operations for the Range Lab."""
    expr_a = str(body.get("expr_a", "*"))
    expr_b = str(body.get("expr_b", "*"))
    raw_versions = body.get("versions") or []
    include_pre = bool(body.get("include_prereleases", False))

    set_a = parse_constraint(expr_a)
    set_b = parse_constraint(expr_b)

    inter = set_a.intersect(set_b)
    union = set_a.union(set_b)
    diff_ab = set_a.difference(set_b)
    diff_ba = set_b.difference(set_a)
    comp_a = set_a.complement()

    parsed_vers = []
    invalid_vers = []
    for item in raw_versions:
        s = str(item).strip()
        if not s:
            continue
        try:
            parsed_vers.append(Version.parse(s))
        except ValueError:
            invalid_vers.append(s)
    parsed_vers.sort()

    return {
        "ok": True,
        "a": set_a.pretty(),
        "b": set_b.pretty(),
        "intersection": inter.pretty(),
        "intersection_empty": inter.is_empty(),
        "union": union.pretty(),
        "difference_a_minus_b": diff_ab.pretty(),
        "difference_b_minus_a": diff_ba.pretty(),
        "complement_a": comp_a.pretty(),
        "a_subset_b": set_a.is_subset_of(set_b),
        "b_subset_a": set_b.is_subset_of(set_a),
        "disjoint": set_a.is_disjoint(set_b),
        "matches_a": [str(v) for v in filter_versions(parsed_vers, set_a, include_pre)],
        "matches_b": [str(v) for v in filter_versions(parsed_vers, set_b, include_pre)],
        "matches_intersection": [str(v) for v in filter_versions(parsed_vers, inter, include_pre)],
        "invalid_versions": invalid_vers,
    }


class DepProofHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving the DepProof API and static frontend."""

    server_version = "DepProof/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep stdout clean during tests; uncomment for verbose server logs
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def _send_json(self, payload: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 5 * 1024 * 1024:
            raise ValueError("Request body exceeds 5 MB limit")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            self._send_json({"ok": True, "service": "DepProof", "version": "1.0.0"})
            return

        if path == "/api/presets":
            self._send_json({"ok": True, "presets": list_presets()})
            return

        if path.startswith("/api/presets/"):
            preset_id = path[len("/api/presets/"):].strip("/")
            try:
                preset = get_preset(preset_id)
                self._send_json({"ok": True, "preset": preset})
            except KeyError as exc:
                self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.NOT_FOUND)
            return

        # Static web assets
        self._serve_static(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json({"ok": False, "error": f"Invalid JSON body: {exc}"}, HTTPStatus.BAD_REQUEST)
            return

        try:
            if path == "/api/analyze":
                resp = analyze_payload(body)
                status = HTTPStatus.OK if resp.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(resp, status)
                return

            if path == "/api/simulate":
                ws = Workspace.from_dict(body.get("workspace") or {})
                pkg = str(body.get("package", "")).strip()
                target = str(body.get("target_constraint", "*")).strip()
                opts = _parse_options(body.get("options") or {})
                if not pkg:
                    self._send_json({"ok": False, "error": "Missing package name"}, HTTPStatus.BAD_REQUEST)
                    return
                sim = simulate_upgrade(ws, pkg, target, opts)
                self._send_json({"ok": True, "simulation": sim})
                return

            if path == "/api/import":
                fmt = str(body.get("format", "json"))
                content = str(body.get("content", ""))
                ws = import_manifest(fmt, content)
                self._send_json({"ok": True, "workspace": ws.to_dict()})
                return

            if path == "/api/export":
                ws = Workspace.from_dict(body.get("workspace") or {})
                fmt = str(body.get("format", "json"))
                opts = _parse_options(body.get("options") or {})
                opts.record_trace = False
                res = solve_workspace(ws, opts)
                text = export_lockfile(ws, res, fmt)
                self._send_json({"ok": True, "format": fmt, "content": text})
                return

            if path == "/api/range":
                resp = range_algebra_payload(body)
                self._send_json(resp)
                return

            self._send_json({"ok": False, "error": f"Unknown API endpoint: {path}"}, HTTPStatus.NOT_FOUND)

        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _serve_static(self, req_path: str) -> None:
        rel = "index.html" if req_path in ("/", "") else req_path.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        # Prevent path traversal outside WEB_DIR
        try:
            target.relative_to(WEB_DIR.resolve())
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN, "Forbidden")
            return

        if not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return

        ctype, _ = mimetypes.guess_type(str(target))
        if not ctype:
            ctype = "application/octet-stream"
        data = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8" if ctype.startswith("text/") or "javascript" in ctype or "json" in ctype else ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


def create_server(
    host: str = "127.0.0.1", port: int = 8765, verbose: bool = False
) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), DepProofHandler)
    setattr(server, "verbose", verbose)
    return server


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    verbose: bool = False,
) -> None:
    server = create_server(host=host, port=port, verbose=verbose)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}"
    print(f"DepProof workbench running locally at {url} (Ctrl+C to stop)")
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down DepProof server.")
    finally:
        server.server_close()
