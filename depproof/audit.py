"""Dependency graph builder, diamond/bottleneck/cycle auditor, strategy diff & upgrade simulator."""

from __future__ import annotations

from collections import deque
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import SolveResult, SolverOptions, Workspace
from .proof import build_proof_graph
from .semver import Version, VersionSet, filter_versions, parse_constraint
from .solver import solve_workspace


def _find_release(workspace: Workspace, pkg: str, version_str: str):
    target_v = Version.parse(version_str)
    for r in workspace.registry.get(pkg, []):
        if r.parsed_version() == target_v:
            return r
    return None


def build_resolved_graph(workspace: Workspace, solve_result: SolveResult) -> Dict[str, Any]:
    """Build an interactive DAG payload (nodes, edges, layers, incoming constraints) for a SAT solve."""
    if not solve_result.sat:
        return {"nodes": [], "edges": [], "max_depth": 0}

    root = workspace.name
    sol = solve_result.solution

    # Adjacency list in the resolved graph
    adj: Dict[str, List[Tuple[str, str]]] = {root: []}
    incoming: Dict[str, List[Dict[str, str]]] = {root: []}
    for pkg in sol:
        adj[pkg] = []
        incoming[pkg] = []

    edges: List[Dict[str, Any]] = []
    for dep, spec in sorted(workspace.dependencies.items()):
        if dep in sol:
            adj[root].append((dep, spec))
            incoming[dep].append({"from": root, "spec": spec})
            edges.append({"from": root, "to": dep, "spec": spec, "direct": True})

    for pkg, ver_str in sorted(sol.items()):
        rel = _find_release(workspace, pkg, ver_str)
        if rel is None:
            continue
        for dep, spec in sorted(rel.dependencies.items()):
            if dep in sol:
                adj[pkg].append((dep, spec))
                incoming[dep].append({"from": pkg, "spec": spec})
                edges.append({"from": pkg, "to": dep, "spec": spec, "direct": False})

    # BFS shortest-path depth from root
    depth: Dict[str, int] = {root: 0}
    q: deque[str] = deque([root])
    while q:
        u = q.popleft()
        for v, _ in adj.get(u, []):
            if v not in depth:
                depth[v] = depth[u] + 1
                q.append(v)

    nodes: List[Dict[str, Any]] = [
        {
            "id": root,
            "version": workspace.root_version,
            "is_root": True,
            "direct": False,
            "depth": 0,
            "yanked": False,
            "latest_version": workspace.root_version,
            "outdated": False,
            "incoming": [],
            "outgoing_count": len(adj[root]),
        }
    ]

    for pkg, ver_str in sorted(sol.items()):
        rel = _find_release(workspace, pkg, ver_str)
        chosen_v = Version.parse(ver_str)
        all_vers = sorted(
            [r.parsed_version() for r in workspace.registry.get(pkg, []) if not r.yanked]
        )
        latest_v = all_vers[-1] if all_vers else chosen_v

        # Intersect all incoming constraints to compute surviving candidate count (slack)
        combined = VersionSet.any()
        for inc in incoming[pkg]:
            combined = combined.intersect(parse_constraint(inc["spec"]))
        surviving = filter_versions(all_vers, combined, include_prereleases=chosen_v.is_prerelease)

        nodes.append(
            {
                "id": pkg,
                "version": ver_str,
                "is_root": False,
                "direct": pkg in workspace.dependencies,
                "depth": depth.get(pkg, 1),
                "yanked": bool(rel.yanked) if rel else False,
                "yank_reason": rel.yank_reason if rel else "",
                "latest_version": str(latest_v),
                "outdated": latest_v > chosen_v,
                "major_behind": latest_v.major > chosen_v.major,
                "combined_constraint": combined.pretty(),
                "surviving_versions": [str(v) for v in surviving],
                "slack_count": len(surviving),
                "incoming": incoming[pkg],
                "outgoing_count": len(adj.get(pkg, [])),
            }
        )

    max_depth = max((n["depth"] for n in nodes), default=0)
    return {
        "nodes": nodes,
        "edges": edges,
        "max_depth": max_depth,
    }


def _find_cycles(adj: Dict[str, List[str]]) -> List[List[str]]:
    """Tarjan's Strongly Connected Components to identify cyclic dependency clusters."""
    index_counter = 0
    stack: List[str] = []
    on_stack: Set[str] = set()
    indices: Dict[str, int] = {}
    lowlink: Dict[str, int] = {}
    cycles: List[List[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index_counter
        indices[v] = index_counter
        lowlink[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)

        for w in adj.get(v, []):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])

        if lowlink[v] == indices[v]:
            scc: List[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) > 1:
                cycles.append(sorted(scc))
            elif len(scc) == 1 and v in adj.get(v, []):
                cycles.append([v])

    for node in sorted(adj.keys()):
        if node not in indices:
            strongconnect(node)
    return cycles


def audit_workspace(
    workspace: Workspace,
    solve_result: SolveResult,
    options: Optional[SolverOptions] = None,
) -> Dict[str, Any]:
    """Run ecosystem health audit: diamonds, stale-pin bottlenecks, cycles, yanked & MVS drift."""
    opts = options or SolverOptions(record_trace=False)

    if not solve_result.sat:
        return {
            "sat": False,
            "diamonds": [],
            "bottlenecks": [],
            "cycles": [],
            "yanked_selected": [],
            "prereleases_selected": [],
            "strategy_drift": [],
            "health_score": 0,
            "summary": "Workspace is UNSAT; resolve conflicts first to audit the resolved graph.",
        }

    graph = build_resolved_graph(workspace, solve_result)
    sol = solve_result.solution

    # 1. Diamond Dependencies (packages with >=2 incoming edges)
    diamonds: List[Dict[str, Any]] = []
    for node in graph["nodes"]:
        if node["is_root"]:
            continue
        inc = node["incoming"]
        if len(inc) >= 2:
            distinct_specs = {e["spec"] for e in inc}
            slack = node["slack_count"]
            severity = "high" if slack <= 1 else ("medium" if len(distinct_specs) > 1 and slack <= 2 else "low")
            diamonds.append(
                {
                    "package": node["id"],
                    "chosen_version": node["version"],
                    "requirers": inc,
                    "combined_constraint": node["combined_constraint"],
                    "surviving_versions": node["surviving_versions"],
                    "slack_count": slack,
                    "divergent_specs": len(distinct_specs) > 1,
                    "severity": severity,
                }
            )
    diamonds.sort(key=lambda d: ({"high": 0, "medium": 1, "low": 2}[d["severity"]], d["package"]))

    # 2. Stale-Pin & Upgrade Bottlenecks (packages held back from latest non-yanked version)
    bottlenecks: List[Dict[str, Any]] = []
    for node in graph["nodes"]:
        if node["is_root"] or not node["outdated"]:
            continue
        pkg = node["id"]
        latest_v = Version.parse(node["latest_version"])
        blockers: List[Dict[str, str]] = []
        for inc in node["incoming"]:
            cs = parse_constraint(inc["spec"])
            if not cs.contains(latest_v):
                blockers.append({"from": inc["from"], "spec": inc["spec"]})
        if blockers:
            bottlenecks.append(
                {
                    "package": pkg,
                    "chosen_version": node["version"],
                    "latest_version": node["latest_version"],
                    "major_behind": node["major_behind"],
                    "blockers": blockers,
                }
            )
    bottlenecks.sort(key=lambda b: (not b["major_behind"], b["package"]))

    # 3. Cycles (Tarjan SCC)
    adj_names: Dict[str, List[str]] = {n["id"]: [] for n in graph["nodes"]}
    for e in graph["edges"]:
        adj_names.setdefault(e["from"], []).append(e["to"])
    cycles = _find_cycles(adj_names)

    # 4. Yanked & Pre-release selections
    yanked_selected = [
        {"package": n["id"], "version": n["version"], "reason": n.get("yank_reason", "")}
        for n in graph["nodes"]
        if n.get("yanked")
    ]
    prereleases_selected = [
        {"package": n["id"], "version": n["version"]}
        for n in graph["nodes"]
        if not n["is_root"] and Version.parse(n["version"]).is_prerelease
    ]

    # 5. Strategy Drift (Highest vs Lowest / MVS comparison)
    other_strategy = "lowest" if opts.strategy == "highest" else "highest"
    alt_res = solve_workspace(
        workspace,
        SolverOptions(
            strategy=other_strategy,
            allow_yanked=opts.allow_yanked,
            include_prereleases=opts.include_prereleases,
            record_trace=False,
        ),
    )
    strategy_drift: List[Dict[str, Any]] = []
    if alt_res.sat:
        high_sol = sol if opts.strategy == "highest" else alt_res.solution
        low_sol = alt_res.solution if opts.strategy == "highest" else sol
        all_pkgs = sorted(set(high_sol.keys()) | set(low_sol.keys()))
        for pkg in all_pkgs:
            hv = high_sol.get(pkg)
            lv = low_sol.get(pkg)
            if hv != lv:
                major_gap = False
                if hv and lv:
                    major_gap = Version.parse(hv).major != Version.parse(lv).major
                strategy_drift.append(
                    {
                        "package": pkg,
                        "highest_version": hv or "—",
                        "lowest_version": lv or "—",
                        "major_gap": major_gap,
                    }
                )

    # Compute transparent 0-100 health score
    score = 100
    score -= sum(12 if d["severity"] == "high" else (5 if d["severity"] == "medium" else 0) for d in diamonds)
    score -= sum(10 if b["major_behind"] else 4 for b in bottlenecks)
    score -= len(cycles) * 15
    score -= len(yanked_selected) * 20
    score -= len(prereleases_selected) * 5
    score = max(0, min(100, score))

    return {
        "sat": True,
        "diamonds": diamonds,
        "bottlenecks": bottlenecks,
        "cycles": cycles,
        "yanked_selected": yanked_selected,
        "prereleases_selected": prereleases_selected,
        "strategy_drift": strategy_drift,
        "health_score": score,
        "summary": (
            f"Resolved {len(sol)} packages · {len(diamonds)} diamond(s) · "
            f"{len(bottlenecks)} stale bottleneck(s) · {len(cycles)} cycle(s)"
        ),
    }


def simulate_upgrade(
    workspace: Workspace,
    package: str,
    target_constraint: str,
    options: Optional[SolverOptions] = None,
) -> Dict[str, Any]:
    """Simulate changing or pinning `package` to `target_constraint` and compute lockfile diff."""
    opts = options or SolverOptions(record_trace=False)
    sim_opts = SolverOptions(
        strategy=opts.strategy,
        allow_yanked=opts.allow_yanked,
        include_prereleases=opts.include_prereleases,
        record_trace=False,
    )

    baseline = solve_workspace(workspace, sim_opts)
    ws_mod = workspace.clone()

    # If package is already a root dependency, replace its constraint;
    # otherwise add a temporary root constraint (like a pin/override) to test upgrading a transitive dep!
    was_direct = package in ws_mod.dependencies
    old_spec = ws_mod.dependencies.get(package, "(transitive)")
    ws_mod.dependencies[package] = target_constraint

    # Validate before solving
    val_errs = ws_mod.validate()
    if val_errs:
        return {
            "sat": False,
            "error": "; ".join(val_errs),
            "package": package,
            "old_spec": old_spec,
            "new_spec": target_constraint,
            "was_direct": was_direct,
        }

    simulated = solve_workspace(ws_mod, sim_opts)
    payload: Dict[str, Any] = {
        "sat": simulated.sat,
        "package": package,
        "old_spec": old_spec,
        "new_spec": target_constraint,
        "was_direct": was_direct,
        "stats": simulated.stats.to_dict(),
    }

    if not simulated.sat:
        if simulated.failure_incompatibility is not None:
            payload["proof"] = build_proof_graph(
                simulated.failure_incompatibility, ws_mod.name
            )
        payload["error"] = simulated.error
        return payload

    # Compute exact lockfile diff
    old_sol = baseline.solution if baseline.sat else {}
    new_sol = simulated.solution
    all_pkgs = sorted(set(old_sol.keys()) | set(new_sol.keys()))

    diff: List[Dict[str, Any]] = []
    counts = {"added": 0, "removed": 0, "upgraded": 0, "downgraded": 0, "unchanged": 0}
    for pkg in all_pkgs:
        ov = old_sol.get(pkg)
        nv = new_sol.get(pkg)
        if ov is None and nv is not None:
            status = "added"
        elif ov is not None and nv is None:
            status = "removed"
        elif ov == nv:
            status = "unchanged"
        else:
            status = "upgraded" if Version.parse(nv) > Version.parse(ov) else "downgraded"
        counts[status] += 1
        diff.append(
            {
                "package": pkg,
                "old_version": ov or "—",
                "new_version": nv or "—",
                "status": status,
            }
        )

    payload["solution"] = new_sol
    payload["diff"] = diff
    payload["diff_counts"] = counts
    return payload
