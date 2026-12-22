"""Unsatisfiable core extraction & empirically verified minimal repair advisor."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import CauseKind, SolveResult, SolverOptions, Workspace
from .proof import extract_external_core
from .semver import Version, VersionRange, VersionSet, parse_constraint
from .solver import solve_workspace


@dataclass
class RepairChange:
    target: str  # "root_dep" | "option"
    package: str
    old_value: str
    new_value: str
    change_kind: str  # "widen" | "upgrade" | "downgrade" | "relax_any" | "allow_yanked" | "include_prereleases"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target": self.target,
            "package": self.package,
            "old_value": self.old_value,
            "new_value": self.new_value,
            "change_kind": self.change_kind,
        }


@dataclass
class RepairSuggestion:
    id: str
    title: str
    rationale: str
    disruption_score: float
    changes: List[RepairChange] = field(default_factory=list)
    verified_solution: Dict[str, str] = field(default_factory=dict)
    solver_stats: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "rationale": self.rationale,
            "disruption_score": round(self.disruption_score, 2),
            "changes": [c.to_dict() for c in self.changes],
            "verified_solution": self.verified_solution,
            "solver_stats": self.solver_stats,
        }


def _semver_distance(old_spec: str, chosen: Version, all_versions: List[Version]) -> float:
    """Estimate semantic disruption of choosing `chosen` relative to `old_spec`."""
    try:
        old_set = parse_constraint(old_spec)
    except ValueError:
        return 5.0
    if old_set.contains(chosen):
        return 0.0

    # Find nearest version that matched old_spec, or nearest bound
    old_matches = [v for v in all_versions if old_set.contains(v)]
    ref: Optional[Version] = None
    if old_matches:
        ref = min(
            old_matches,
            key=lambda v: (
                abs(v.major - chosen.major),
                abs(v.minor - chosen.minor),
                abs(v.patch - chosen.patch),
            ),
        )
    else:
        for r in old_set.ranges:
            if r.min_ver is not None:
                ref = r.min_ver
                break
            if r.max_ver is not None:
                ref = r.max_ver
                break

    if ref is None:
        return 2.0

    major_diff = abs(chosen.major - ref.major)
    minor_diff = abs(chosen.minor - ref.minor)
    patch_diff = abs(chosen.patch - ref.patch)
    # Prefer upgrades slightly over downgrades (major downgrade is risky)
    direction_penalty = 0.4 if chosen < ref else 0.0
    return 1.0 + major_diff * 3.0 + minor_diff * 0.6 + patch_diff * 0.1 + direction_penalty


def _minimal_widened_spec(old_spec: str, target: Version) -> Tuple[str, str]:
    """Compute a clean, minimal constraint expression covering `target` (or widening `old_spec`)."""
    old_set = parse_constraint(old_spec)
    if old_set.contains(target):
        return old_spec, "widen"

    # Determine if target is above or below old_set
    low_bound: Optional[Version] = None
    high_bound: Optional[Version] = None
    for r in old_set.ranges:
        if r.min_ver is not None and (low_bound is None or r.min_ver < low_bound):
            low_bound = r.min_ver
        if r.max_ver is not None and (high_bound is None or r.max_ver > high_bound):
            high_bound = r.max_ver

    # Prefer caret range ^target if target is a new major/minor jump
    caret_spec = f"^{target}"
    if high_bound is not None and target >= high_bound:
        if low_bound is not None:
            next_maj = target.next_major() if target.major > 0 else target.next_minor()
            widened = f">={low_bound} <{next_maj}"
            if target.major > (low_bound.major if low_bound else 0):
                return caret_spec, "upgrade"
            return widened, "widen"
        return caret_spec, "upgrade"

    if low_bound is not None and target < low_bound:
        if target.major < low_bound.major:
            return caret_spec, "downgrade"
        if high_bound is not None:
            return f">={target} <{high_bound}", "widen"
        return f">={target}", "widen"

    return caret_spec, "widen"


def _candidate_specs_for_dep(
    pkg: str,
    old_spec: str,
    workspace: Workspace,
    allow_yanked: bool,
) -> List[Tuple[str, str, Version]]:
    """Generate candidate alternative constraints for root dependency `pkg`."""
    rels = workspace.registry.get(pkg, [])
    versions = sorted(
        [r.parsed_version() for r in rels if allow_yanked or not r.yanked]
    )
    if not versions:
        return []

    old_set = parse_constraint(old_spec)
    # Pick representative versions outside old_set (highest of each major.minor branch, plus exacts)
    outside = [v for v in versions if not old_set.contains(v)]
    if not outside:
        return []

    # Group by major (and minor when major==0) so we test meaningful semver alternatives
    buckets: Dict[Tuple[int, int], Version] = {}
    for v in outside:
        key = (v.major, v.minor if v.major == 0 else -1)
        if key not in buckets or v > buckets[key]:
            buckets[key] = v

    candidates: List[Tuple[str, str, Version]] = []
    seen_specs: Set[str] = {old_spec}

    # Test highest representative per semver branch first
    for v in sorted(buckets.values(), reverse=True):
        spec, kind = _minimal_widened_spec(old_spec, v)
        if spec not in seen_specs:
            seen_specs.add(spec)
            candidates.append((spec, kind, v))
        exact_spec = f"^{v}"
        if exact_spec not in seen_specs:
            seen_specs.add(exact_spec)
            kind2 = "upgrade" if (not old_set.is_empty() and all(r.max_ver is not None and v >= r.max_ver for r in old_set.ranges)) else "widen"
            candidates.append((exact_spec, kind2, v))

    # Also test exact versions if there aren't many outside versions
    if len(outside) <= 8:
        for v in reversed(outside):
            ex = f"={v}"
            if ex not in seen_specs:
                seen_specs.add(ex)
                candidates.append((ex, "widen", v))

    return candidates


def find_verified_repairs(
    workspace: Workspace,
    solve_result: SolveResult,
    options: Optional[SolverOptions] = None,
    max_suggestions: int = 8,
) -> List[RepairSuggestion]:
    """Discover minimal, PubGrub-verified repairs for an UNSAT workspace."""
    if solve_result.sat or solve_result.failure_incompatibility is None:
        return []

    opts = options or SolverOptions(record_trace=False)
    verify_opts = SolverOptions(
        strategy=opts.strategy,
        allow_yanked=opts.allow_yanked,
        include_prereleases=opts.include_prereleases,
        record_trace=False,
        max_steps=opts.max_steps,
    )

    core = extract_external_core(solve_result.failure_incompatibility)

    # Identify root direct dependencies directly implicated in the conflict proof
    core_root_deps: List[str] = []
    has_yanked_cause = False
    for inc in core:
        if inc.cause.kind == CauseKind.YANKED:
            has_yanked_cause = True
        if (
            inc.cause.kind == CauseKind.DEPENDENCY
            and inc.cause.package == workspace.name
            and inc.cause.dep_package
            and inc.cause.dep_package in workspace.dependencies
        ):
            if inc.cause.dep_package not in core_root_deps:
                core_root_deps.append(inc.cause.dep_package)

    # Fallback: if no root dep appeared directly (rare), consider all root deps
    if not core_root_deps:
        core_root_deps = sorted(workspace.dependencies.keys())

    suggestions: List[RepairSuggestion] = []
    seen_solutions: Set[Tuple[Tuple[str, str], ...]] = set()
    suggestion_idx = 0

    def try_candidate(
        changes: List[RepairChange],
        title: str,
        rationale: str,
        ws_mod: Workspace,
        run_opts: SolverOptions,
        base_score: float,
    ) -> None:
        nonlocal suggestion_idx
        res = solve_workspace(ws_mod, run_opts)
        if not res.sat:
            return
        sol_key = tuple(sorted(res.solution.items()))
        change_key = tuple((c.package, c.new_value) for c in changes)
        dedup_key = (sol_key, change_key)
        if dedup_key in seen_solutions:
            return
        seen_solutions.add(dedup_key)
        suggestion_idx += 1
        suggestions.append(
            RepairSuggestion(
                id=f"repair-{suggestion_idx}",
                title=title,
                rationale=rationale,
                disruption_score=base_score,
                changes=changes,
                verified_solution=res.solution,
                solver_stats=res.stats.to_dict(),
            )
        )

    # 1. Option-level repair: allow yanked if yanked versions caused UNSAT
    if has_yanked_cause and not opts.allow_yanked:
        yank_opts = SolverOptions(
            strategy=opts.strategy,
            allow_yanked=True,
            include_prereleases=opts.include_prereleases,
            record_trace=False,
        )
        try_candidate(
            changes=[
                RepairChange(
                    target="option",
                    package="policy",
                    old_value="skip-yanked",
                    new_value="allow-yanked",
                    change_kind="allow_yanked",
                )
            ],
            title="Temporarily allow yanked releases (not recommended for production)",
            rationale="Conflict is caused by yanked versions; allowing yanked releases unblocks resolution while you plan a real upgrade.",
            ws_mod=workspace.clone(),
            run_opts=yank_opts,
            base_score=8.5,
        )

    # 2. Option-level repair: include prereleases if disabled
    if not opts.include_prereleases:
        pre_opts = SolverOptions(
            strategy=opts.strategy,
            allow_yanked=opts.allow_yanked,
            include_prereleases=True,
            record_trace=False,
        )
        try_candidate(
            changes=[
                RepairChange(
                    target="option",
                    package="policy",
                    old_value="stable-only",
                    new_value="include-prereleases",
                    change_kind="include_prereleases",
                )
            ],
            title="Opt into pre-release versions",
            rationale="A pre-release version satisfies the conflicting dependency constraints.",
            ws_mod=workspace.clone(),
            run_opts=pre_opts,
            base_score=6.0,
        )

    # 3. Single root-dependency constraint relaxations / upgrades / downgrades
    for dep in core_root_deps:
        old_spec = workspace.dependencies[dep]
        all_vers = sorted(
            r.parsed_version()
            for r in workspace.registry.get(dep, [])
            if opts.allow_yanked or not r.yanked
        )
        # First probe unconstrained ("*") to discover what version PubGrub naturally prefers!
        ws_probe = workspace.clone()
        ws_probe.dependencies[dep] = "*"
        probe_res = solve_workspace(ws_probe, verify_opts)
        if probe_res.sat and dep in probe_res.solution:
            chosen_v = Version.parse(probe_res.solution[dep])
            clean_spec, kind = _minimal_widened_spec(old_spec, chosen_v)
            ws_clean = workspace.clone()
            ws_clean.dependencies[dep] = clean_spec
            dist = _semver_distance(old_spec, chosen_v, all_vers)
            verb = {"upgrade": "Upgrade", "downgrade": "Downgrade", "widen": "Relax"}.get(kind, "Adjust")
            try_candidate(
                changes=[
                    RepairChange(
                        target="root_dep",
                        package=dep,
                        old_value=old_spec,
                        new_value=clean_spec,
                        change_kind=kind,
                    )
                ],
                title=f"{verb} `{dep}` from `{old_spec}` to `{clean_spec}`",
                rationale=f"Empirically verified: resolves `{dep}` to `{chosen_v}` and eliminates the conflict in 1 manifest edit.",
                ws_mod=ws_clean,
                run_opts=verify_opts,
                base_score=dist,
            )

        # Also test concrete branch candidates to offer alternative choices (e.g. upgrade vs downgrade)
        for cand_spec, kind, target_v in _candidate_specs_for_dep(
            dep, old_spec, workspace, opts.allow_yanked
        ):
            ws_mod = workspace.clone()
            ws_mod.dependencies[dep] = cand_spec
            dist = _semver_distance(old_spec, target_v, all_vers) + 0.15
            verb = {"upgrade": "Upgrade", "downgrade": "Downgrade", "widen": "Relax"}.get(kind, "Adjust")
            try_candidate(
                changes=[
                    RepairChange(
                        target="root_dep",
                        package=dep,
                        old_value=old_spec,
                        new_value=cand_spec,
                        change_kind=kind,
                    )
                ],
                title=f"{verb} `{dep}` from `{old_spec}` to `{cand_spec}`",
                rationale=f"Empirically verified: admits `{dep} {target_v}` and resolves the full dependency graph.",
                ws_mod=ws_mod,
                run_opts=verify_opts,
                base_score=dist,
            )

    # 4. Pairwise root-dependency relaxations if no single-edge manifest fix succeeded
    single_manifest_fixes = [
        s for s in suggestions if all(c.target == "root_dep" for c in s.changes)
    ]
    if not single_manifest_fixes and len(core_root_deps) >= 2:
        for dep_a, dep_b in combinations(core_root_deps[:6], 2):
            ws_pair = workspace.clone()
            ws_pair.dependencies[dep_a] = "*"
            ws_pair.dependencies[dep_b] = "*"
            pair_res = solve_workspace(ws_pair, verify_opts)
            if not pair_res.sat:
                continue
            if dep_a not in pair_res.solution or dep_b not in pair_res.solution:
                continue

            va = Version.parse(pair_res.solution[dep_a])
            vb = Version.parse(pair_res.solution[dep_b])
            old_a = workspace.dependencies[dep_a]
            old_b = workspace.dependencies[dep_b]
            spec_a, kind_a = _minimal_widened_spec(old_a, va)
            spec_b, kind_b = _minimal_widened_spec(old_b, vb)

            # Skip if either wasn't actually changed (would be a single-dep fix)
            if spec_a == old_a or spec_b == old_b:
                continue

            ws_clean = workspace.clone()
            ws_clean.dependencies[dep_a] = spec_a
            ws_clean.dependencies[dep_b] = spec_b
            all_a = [r.parsed_version() for r in workspace.registry.get(dep_a, [])]
            all_b = [r.parsed_version() for r in workspace.registry.get(dep_b, [])]
            score = (
                2.5
                + _semver_distance(old_a, va, all_a)
                + _semver_distance(old_b, vb, all_b)
            )
            try_candidate(
                changes=[
                    RepairChange("root_dep", dep_a, old_a, spec_a, kind_a),
                    RepairChange("root_dep", dep_b, old_b, spec_b, kind_b),
                ],
                title=f"Coordinated update: `{dep_a}` → `{spec_a}` and `{dep_b}` → `{spec_b}`",
                rationale=(
                    f"No single-dependency edit resolves this conflict; updating both resolves "
                    f"`{dep_a} {va}` and `{dep_b} {vb}` cleanly."
                ),
                ws_mod=ws_clean,
                run_opts=verify_opts,
                base_score=score,
            )

    # Deduplicate by resulting solution keeping lowest disruption score
    best_by_sol: Dict[Tuple[Tuple[str, str], ...], RepairSuggestion] = {}
    for s in sorted(suggestions, key=lambda x: (x.disruption_score, len(x.changes), x.title)):
        key = tuple(sorted(s.verified_solution.items()))
        if key not in best_by_sol:
            best_by_sol[key] = s

    ranked = sorted(
        best_by_sol.values(),
        key=lambda x: (x.disruption_score, len(x.changes), x.title),
    )
    return ranked[:max_suggestions]
