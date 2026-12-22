"""Real-world manifest importers (package.json, package-lock.json, Cargo.toml, pyproject.toml, requirements.txt) & exporters."""

from __future__ import annotations

import json
import re
import tomllib
from typing import Any, Dict, List, Tuple

from .models import PackageRelease, SolveResult, Workspace
from .proof import format_proof_text
from .semver import Version, parse_constraint


def _clean_npm_spec(spec: str) -> str:
    s = spec.strip()
    if not s or s == "latest":
        return "*"
    # Strip workspace: / npm: prefixes gracefully
    if s.startswith("workspace:"):
        s = s[len("workspace:"):]
        if s in ("*", "^", "~"):
            return "*"
    return s


def import_package_json(raw: str) -> Workspace:
    data = json.loads(raw)
    name = str(data.get("name") or "npm-project")
    version = str(data.get("version") or "1.0.0")
    deps: Dict[str, str] = {}
    for section in ("dependencies", "devDependencies"):
        for pkg, spec in (data.get(section) or {}).items():
            cleaned = _clean_npm_spec(str(spec))
            try:
                parse_constraint(cleaned)
                deps[pkg] = cleaned
            except ValueError:
                # Non-semver (git/file URL) -> treat as unconstrained placeholder
                deps[pkg] = "*"

    # Seed editable registry stub with sensible candidate versions derived from constraints
    registry: Dict[str, List[PackageRelease]] = {}
    for pkg, spec in deps.items():
        vs = parse_constraint(spec)
        seed_ver = "1.0.0"
        for r in vs.ranges:
            if r.min_ver is not None:
                seed_ver = str(r.min_ver)
                break
            if r.max_ver is not None:
                seed_ver = str(r.max_ver)
                break
        v = Version.parse(seed_ver)
        registry[pkg] = [
            PackageRelease(version=str(v), dependencies={}),
            PackageRelease(version=str(v.next_minor()), dependencies={}),
            PackageRelease(version=str(v.next_major()), dependencies={}),
        ]

    return Workspace(
        name=name,
        root_version=version,
        ecosystem="npm",
        description=f"Imported from package.json ({len(deps)} direct dependencies). Edit registry releases to model transitive constraints.",
        dependencies=deps,
        registry=registry,
    )


def import_package_lock_json(raw: str) -> Workspace:
    """Import npm package-lock.json (v2/v3), extracting BOTH root dependencies and full package graph."""
    data = json.loads(raw)
    name = str(data.get("name") or "npm-project")
    version = str(data.get("version") or "1.0.0")
    packages = data.get("packages") or {}

    root_entry = packages.get("") or {}
    root_deps: Dict[str, str] = {}
    for section in ("dependencies", "devDependencies"):
        for pkg, spec in (root_entry.get(section) or {}).items():
            cleaned = _clean_npm_spec(str(spec))
            try:
                parse_constraint(cleaned)
                root_deps[pkg] = cleaned
            except ValueError:
                root_deps[pkg] = "*"

    # Extract every resolved package release from `packages`
    registry_map: Dict[str, Dict[str, PackageRelease]] = {}
    for path_key, info in packages.items():
        if not path_key or not isinstance(info, dict):
            continue
        ver = info.get("version")
        if not ver:
            continue
        # Extract package name from last node_modules/ segment
        if "node_modules/" in path_key:
            pkg_name = path_key.rsplit("node_modules/", 1)[-1]
        else:
            pkg_name = info.get("name") or path_key

        try:
            Version.parse(str(ver))
        except ValueError:
            continue

        rel_deps: Dict[str, str] = {}
        for dep, spec in (info.get("dependencies") or {}).items():
            cleaned = _clean_npm_spec(str(spec))
            try:
                parse_constraint(cleaned)
                rel_deps[dep] = cleaned
            except ValueError:
                rel_deps[dep] = "*"

        registry_map.setdefault(pkg_name, {})[str(ver)] = PackageRelease(
            version=str(ver),
            dependencies=rel_deps,
        )

    registry = {
        pkg: sorted(rels.values(), key=lambda r: r.parsed_version())
        for pkg, rels in sorted(registry_map.items())
    }
    return Workspace(
        name=name,
        root_version=version,
        ecosystem="npm",
        description=f"Imported from package-lock.json ({len(root_deps)} direct deps, {len(registry)} registry packages).",
        dependencies=root_deps,
        registry=registry,
    )


def import_cargo_toml(raw: str) -> Workspace:
    data = tomllib.loads(raw)
    pkg_section = data.get("package") or {}
    name = str(pkg_section.get("name") or "rust-crate")
    version = str(pkg_section.get("version") or "0.1.0")

    deps: Dict[str, str] = {}
    for section in ("dependencies", "dev-dependencies"):
        for dep_name, val in (data.get(section) or {}).items():
            if isinstance(val, str):
                spec = val.strip()
            elif isinstance(val, dict) and "version" in val:
                spec = str(val["version"]).strip()
            else:
                spec = "*"
            # Cargo bare version "1.2.3" means caret "^1.2.3"
            if re.match(r"^\d+(\.\d+){0,2}$", spec):
                spec = f"^{spec}"
            try:
                parse_constraint(spec)
                deps[dep_name] = spec
            except ValueError:
                deps[dep_name] = "*"

    registry: Dict[str, List[PackageRelease]] = {}
    for pkg, spec in deps.items():
        vs = parse_constraint(spec)
        seed_ver = "1.0.0"
        for r in vs.ranges:
            if r.min_ver is not None:
                seed_ver = str(r.min_ver)
                break
        v = Version.parse(seed_ver)
        registry[pkg] = [
            PackageRelease(version=str(v), dependencies={}),
            PackageRelease(version=str(v.next_minor()), dependencies={}),
            PackageRelease(version=str(v.next_major()), dependencies={}),
        ]

    return Workspace(
        name=name,
        root_version=version,
        ecosystem="cargo",
        description=f"Imported from Cargo.toml ({len(deps)} dependencies).",
        dependencies=deps,
        registry=registry,
    )


_PEP508_RE = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*?)(?:\s*;.*)?$"
)


def _parse_pep508_line(line: str) -> Tuple[str, str]:
    m = _PEP508_RE.match(line.strip())
    if not m:
        raise ValueError(f"Cannot parse PEP 508 requirement: '{line}'")
    pkg = m.group(1).lower().replace("_", "-")
    spec = m.group(2).strip()
    if not spec:
        return pkg, "*"
    try:
        parse_constraint(spec)
        return pkg, spec
    except ValueError:
        return pkg, "*"


def import_requirements_txt(raw: str, name: str = "python-app") -> Workspace:
    deps: Dict[str, str] = {}
    for line in raw.splitlines():
        stripped = line.split("#", 1)[0].strip()
        if not stripped or stripped.startswith("-"):
            continue
        pkg, spec = _parse_pep508_line(stripped)
        deps[pkg] = spec

    registry: Dict[str, List[PackageRelease]] = {}
    for pkg, spec in deps.items():
        vs = parse_constraint(spec)
        seed_ver = "1.0.0"
        for r in vs.ranges:
            if r.min_ver is not None:
                seed_ver = str(r.min_ver)
                break
            if r.max_ver is not None:
                seed_ver = str(r.max_ver)
                break
        v = Version.parse(seed_ver)
        registry[pkg] = [
            PackageRelease(version=str(v), dependencies={}),
            PackageRelease(version=str(v.next_minor()), dependencies={}),
            PackageRelease(version=str(v.next_major()), dependencies={}),
        ]

    return Workspace(
        name=name,
        root_version="1.0.0",
        ecosystem="pep440",
        description=f"Imported from requirements.txt ({len(deps)} dependencies).",
        dependencies=deps,
        registry=registry,
    )


def import_pyproject_toml(raw: str) -> Workspace:
    data = tomllib.loads(raw)
    project = data.get("project") or {}
    poetry = (data.get("tool") or {}).get("poetry") or {}

    name = str(project.get("name") or poetry.get("name") or "python-project")
    version = str(project.get("version") or poetry.get("version") or "0.1.0")
    deps: Dict[str, str] = {}

    # PEP 621 [project].dependencies
    for item in project.get("dependencies") or []:
        pkg, spec = _parse_pep508_line(str(item))
        deps[pkg] = spec

    # Poetry [tool.poetry.dependencies]
    for pkg, val in (poetry.get("dependencies") or {}).items():
        if pkg.lower() == "python":
            continue
        spec = str(val.get("version", "*")) if isinstance(val, dict) else str(val)
        try:
            parse_constraint(spec)
            deps[pkg.lower()] = spec
        except ValueError:
            deps[pkg.lower()] = "*"

    registry: Dict[str, List[PackageRelease]] = {}
    for pkg, spec in deps.items():
        vs = parse_constraint(spec)
        seed_ver = "1.0.0"
        for r in vs.ranges:
            if r.min_ver is not None:
                seed_ver = str(r.min_ver)
                break
        v = Version.parse(seed_ver)
        registry[pkg] = [
            PackageRelease(version=str(v), dependencies={}),
            PackageRelease(version=str(v.next_minor()), dependencies={}),
            PackageRelease(version=str(v.next_major()), dependencies={}),
        ]

    return Workspace(
        name=name,
        root_version=version,
        ecosystem="pep440",
        description=f"Imported from pyproject.toml ({len(deps)} dependencies).",
        dependencies=deps,
        registry=registry,
    )


def import_manifest(fmt: str, raw: str) -> Workspace:
    """Dispatch manifest import by format name."""
    f = fmt.lower().strip()
    if f == "json" or f == "workspace":
        return Workspace.from_dict(json.loads(raw))
    if f == "package.json":
        return import_package_json(raw)
    if f == "package-lock.json":
        return import_package_lock_json(raw)
    if f == "cargo.toml":
        return import_cargo_toml(raw)
    if f == "pyproject.toml":
        return import_pyproject_toml(raw)
    if f == "requirements.txt":
        return import_requirements_txt(raw)
    raise ValueError(f"Unsupported import format: '{fmt}'")


# ---------------------------------------------------------------------------
# Exporters
# ---------------------------------------------------------------------------

def export_lockfile(workspace: Workspace, result: SolveResult, fmt: str = "json") -> str:
    """Export a resolved lockfile or conflict report."""
    f = fmt.lower().strip()
    if f == "json":
        payload = {
            "generator": "DepProof",
            "root": {"name": workspace.name, "version": workspace.root_version},
            "status": "sat" if result.sat else "unsat",
            "packages": result.solution if result.sat else {},
            "stats": result.stats.to_dict(),
        }
        return json.dumps(payload, indent=2)

    if f == "requirements.txt":
        if not result.sat:
            return "# UNSAT — No valid lockfile available\n"
        lines = [f"# Generated by DepProof for {workspace.name} {workspace.root_version}"]
        for pkg, ver in sorted(result.solution.items()):
            lines.append(f"{pkg}=={ver}")
        return "\n".join(lines) + "\n"

    if f == "toml":
        lines = [
            f"# Generated by DepProof for {workspace.name} {workspace.root_version}",
            f'version = 1',
            "",
        ]
        if result.sat:
            for pkg, ver in sorted(result.solution.items()):
                lines.append("[[package]]")
                lines.append(f'name = "{pkg}"')
                lines.append(f'version = "{ver}"')
                lines.append("")
        return "\n".join(lines)

    if f == "dot":
        lines = [f'digraph "{workspace.name}" {{', '  rankdir=LR;']
        if result.sat:
            for dep, spec in sorted(workspace.dependencies.items()):
                if dep in result.solution:
                    lines.append(f'  "{workspace.name}" -> "{dep}@{result.solution[dep]}" [label="{spec}"];')
            for pkg, ver in sorted(result.solution.items()):
                v_obj = Version.parse(ver)
                for r in workspace.registry.get(pkg, []):
                    if r.parsed_version() == v_obj:
                        for dep, spec in sorted(r.dependencies.items()):
                            if dep in result.solution:
                                lines.append(
                                    f'  "{pkg}@{ver}" -> "{dep}@{result.solution[dep]}" [label="{spec}"];'
                                )
        lines.append("}")
        return "\n".join(lines) + "\n"

    if f == "markdown":
        lines = [
            f"# DepProof Resolution Report — `{workspace.name} {workspace.root_version}`",
            "",
            f"- **Status:** {'SAT (Resolved)' if result.sat else 'UNSAT (Conflict)'}",
            f"- **Decisions:** {result.stats.decisions} | **Propagations:** {result.stats.propagations} | **Conflicts:** {result.stats.conflicts} | **Backtracks:** {result.stats.backtracks}",
            "",
        ]
        if result.sat:
            lines.append("## Resolved Lockfile")
            lines.append("")
            lines.append("| Package | Version | Direct |")
            lines.append("| --- | --- | --- |")
            for pkg, ver in sorted(result.solution.items()):
                direct = "Yes" if pkg in workspace.dependencies else "Transitive"
                lines.append(f"| `{pkg}` | `{ver}` | {direct} |")
        elif result.failure_incompatibility is not None:
            lines.append("## Formal PubGrub Conflict Proof")
            lines.append("")
            lines.append("```text")
            lines.append(format_proof_text(result.failure_incompatibility, workspace.name))
            lines.append("```")
        return "\n".join(lines) + "\n"

    raise ValueError(f"Unsupported export format: '{fmt}'")
