"""Command-line interface for DepProof."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import List, Optional

from .audit import audit_workspace
from .importers import export_lockfile, import_manifest
from .models import SolverOptions, Workspace
from .presets import get_preset_workspace, list_presets
from .proof import format_proof_text
from .repair import find_verified_repairs
from .server import run_server
from .solver import solve_workspace


def _load_workspace(path_or_preset: str) -> Workspace:
    p = Path(path_or_preset)
    if p.is_file():
        raw = p.read_text(encoding="utf-8")
        name = p.name.lower()
        if name == "package.json":
            return import_manifest("package.json", raw)
        if name == "package-lock.json":
            return import_manifest("package-lock.json", raw)
        if name == "cargo.toml":
            return import_manifest("cargo.toml", raw)
        if name == "pyproject.toml":
            return import_manifest("pyproject.toml", raw)
        if name.endswith(".txt"):
            return import_manifest("requirements.txt", raw)
        return Workspace.from_dict(json.loads(raw))
    # Fallback: treat as preset ID
    return get_preset_workspace(path_or_preset)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="depproof",
        description="DepProof — Local PubGrub dependency solver, conflict-proof visualizer & minimal-repair workbench",
    )
    sub = parser.add_subparsers(dest="command")

    # serve
    p_serve = sub.add_parser("serve", help="Start the local browser workbench")
    p_serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    p_serve.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    p_serve.add_argument("--verbose", action="store_true", help="Log HTTP requests")

    # solve
    p_solve = sub.add_parser("solve", help="Resolve a workspace JSON/manifest or preset ID")
    p_solve.add_argument("target", help="Path to workspace JSON/manifest, or preset ID")
    p_solve.add_argument("--strategy", choices=["highest", "lowest"], default="highest")
    p_solve.add_argument("--allow-yanked", action="store_true")
    p_solve.add_argument("--include-prereleases", action="store_true")
    p_solve.add_argument("--format", choices=["text", "json", "requirements.txt", "toml", "markdown", "dot"], default="text")

    # audit
    p_audit = sub.add_parser("audit", help="Audit diamonds, bottlenecks, cycles & MVS drift")
    p_audit.add_argument("target", help="Path to workspace JSON or preset ID")
    p_audit.add_argument("--strategy", choices=["highest", "lowest"], default="highest")
    p_audit.add_argument("--allow-yanked", action="store_true")

    # repair
    p_repair = sub.add_parser("repair", help="Compute PubGrub-verified minimal repairs for an UNSAT workspace")
    p_repair.add_argument("target", help="Path to workspace JSON or preset ID")
    p_repair.add_argument("--strategy", choices=["highest", "lowest"], default="highest")

    # preset
    p_preset = sub.add_parser("preset", help="List or export built-in scenarios")
    p_preset.add_argument("action", choices=["list", "export"])
    p_preset.add_argument("preset_id", nargs="?", help="Preset ID for export")

    args = parser.parse_args(argv)
    cmd = args.command or "serve"

    if cmd == "serve":
        run_server(
            host=getattr(args, "host", "127.0.0.1"),
            port=getattr(args, "port", 8765),
            open_browser=not getattr(args, "no_browser", False),
            verbose=getattr(args, "verbose", False),
        )
        return 0

    if cmd == "preset":
        if args.action == "list":
            for p in list_presets():
                print(f"{p['id']:22s} [{p['badge']:15s}] {p['title']}")
            return 0
        if not args.preset_id:
            print("Error: specify a preset_id to export", file=sys.stderr)
            return 1
        ws = get_preset_workspace(args.preset_id)
        print(json.dumps(ws.to_dict(), indent=2))
        return 0

    ws = _load_workspace(args.target)

    if cmd == "solve":
        opts = SolverOptions(
            strategy=args.strategy,
            allow_yanked=args.allow_yanked,
            include_prereleases=args.include_prereleases,
            record_trace=False,
        )
        res = solve_workspace(ws, opts)
        if args.format != "text":
            print(export_lockfile(ws, res, args.format))
            return 0 if res.sat else 2

        if res.sat:
            print(f"SAT — Resolved {len(res.solution)} package(s) for {ws.name} {ws.root_version}")
            print(
                f"Stats: decisions={res.stats.decisions}, propagations={res.stats.propagations}, "
                f"conflicts={res.stats.conflicts}, backtracks={res.stats.backtracks}, "
                f"time={res.stats.elapsed_ms:.2f}ms\n"
            )
            for pkg, ver in sorted(res.solution.items()):
                tag = " (direct)" if pkg in ws.dependencies else ""
                print(f"  {pkg:24s} == {ver}{tag}")
            return 0

        print(f"UNSAT — Version solving failed for {ws.name} {ws.root_version}\n")
        if res.failure_incompatibility is not None:
            print(format_proof_text(res.failure_incompatibility, ws.name))
        elif res.error:
            print(f"Error: {res.error}")
        return 2

    if cmd == "audit":
        opts = SolverOptions(
            strategy=args.strategy,
            allow_yanked=args.allow_yanked,
            record_trace=False,
        )
        res = solve_workspace(ws, opts)
        report = audit_workspace(ws, res, opts)
        print(json.dumps(report, indent=2))
        return 0 if res.sat else 2

    if cmd == "repair":
        opts = SolverOptions(strategy=args.strategy, record_trace=False)
        res = solve_workspace(ws, opts)
        if res.sat:
            print("Workspace is already SAT — no repairs needed.")
            return 0
        repairs = find_verified_repairs(ws, res, opts)
        if not repairs:
            print("No automated repair candidates found.")
            return 2
        print(f"Found {len(repairs)} PubGrub-verified repair(s):\n")
        for idx, r in enumerate(repairs, 1):
            print(f"[{idx}] {r.title} (disruption={r.disruption_score:.2f})")
            print(f"    {r.rationale}")
            for ch in r.changes:
                print(f"    - {ch.package}: {ch.old_value} -> {ch.new_value}")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
