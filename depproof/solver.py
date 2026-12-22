"""Authentic PubGrub CDCL version solver with dependency coalescing and step-by-step trace."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import time
from typing import Dict, List, Optional, Set, Tuple

from .models import (
    Cause,
    CauseKind,
    Incompatibility,
    PackageRelease,
    SetRelation,
    SolveResult,
    SolverOptions,
    SolverStats,
    Term,
    TraceEvent,
    Workspace,
)
from .semver import Version, VersionRange, VersionSet, filter_versions, parse_constraint


@dataclass
class Assignment:
    """Either a solver Decision or a Unit-Propagation Derivation in the partial solution."""

    index: int
    package: str
    term: Term
    decision_level: int
    is_decision: bool
    cause: Optional[Incompatibility] = None
    chosen_version: Optional[Version] = None


class PartialSolution:
    """Maintains chronological assignments and per-package intersected terms."""

    def __init__(self) -> None:
        self.assignments: List[Assignment] = []
        self.decisions: Dict[str, Version] = {}
        self.decision_level: int = 0
        self._by_package: Dict[str, List[Assignment]] = {}
        self._terms: Dict[str, Term] = {}

    def term_for(self, package: str) -> Term:
        return self._terms.get(package, Term(package, VersionSet.empty(), positive=False))

    def relation(self, term: Term) -> SetRelation:
        return self.term_for(term.package).relation(term)

    def satisfies(self, term: Term) -> bool:
        return self.relation(term) == SetRelation.SUBSET

    def decide(self, package: str, version: Version) -> Assignment:
        self.decision_level += 1
        term = Term(package, VersionSet.exact(version), positive=True)
        a = Assignment(
            index=len(self.assignments),
            package=package,
            term=term,
            decision_level=self.decision_level,
            is_decision=True,
            cause=None,
            chosen_version=version,
        )
        self._push(a)
        self.decisions[package] = version
        return a

    def derive(self, term: Term, cause: Incompatibility) -> Assignment:
        a = Assignment(
            index=len(self.assignments),
            package=term.package,
            term=term,
            decision_level=self.decision_level,
            is_decision=False,
            cause=cause,
            chosen_version=None,
        )
        self._push(a)
        return a

    def _push(self, assignment: Assignment) -> None:
        self.assignments.append(assignment)
        pkg = assignment.package
        self._by_package.setdefault(pkg, []).append(assignment)
        if pkg in self._terms:
            self._terms[pkg] = self._terms[pkg].intersect(assignment.term)
        else:
            self._terms[pkg] = assignment.term

    def satisfier(self, term: Term) -> Assignment:
        """Return the earliest assignment for term.package after which `term` is satisfied."""
        pkg_assignments = self._by_package.get(term.package, [])
        acc: Optional[Term] = None
        for a in pkg_assignments:
            acc = a.term if acc is None else acc.intersect(a.term)
            if acc.is_subset_of(term):
                return a
        raise RuntimeError(
            f"Internal solver invariant violated: term {term} is not satisfied by partial solution"
        )

    def backtrack(self, target_level: int) -> None:
        """Undo all assignments strictly above `target_level`."""
        self.decision_level = target_level
        kept: List[Assignment] = []
        for a in self.assignments:
            if a.decision_level <= target_level:
                kept.append(a)
        self.assignments = kept
        self.decisions = {}
        self._by_package = {}
        self._terms = {}
        for idx, a in enumerate(self.assignments):
            a.index = idx
            pkg = a.package
            self._by_package.setdefault(pkg, []).append(a)
            if pkg in self._terms:
                self._terms[pkg] = self._terms[pkg].intersect(a.term)
            else:
                self._terms[pkg] = a.term
            if a.is_decision and a.chosen_version is not None:
                self.decisions[pkg] = a.chosen_version

    def undecided_positive_packages(self) -> List[Tuple[str, VersionSet]]:
        """Return packages that must be selected (positive term) but have not yet been decided."""
        out: List[Tuple[str, VersionSet]] = []
        for pkg, term in self._terms.items():
            if term.positive and pkg not in self.decisions:
                out.append((pkg, term.constraint))
        return out

    def snapshot(self) -> Dict[str, Dict[str, object]]:
        snap: Dict[str, Dict[str, object]] = {}
        for pkg in sorted(self._terms.keys()):
            term = self._terms[pkg]
            dec = self.decisions.get(pkg)
            snap[pkg] = {
                "term": term.pretty(),
                "positive": term.positive,
                "decided": str(dec) if dec is not None else None,
            }
        return snap


class PubGrubSolver:
    """PubGrub CDCL version solver operating on a local Workspace."""

    def __init__(self, workspace: Workspace, options: Optional[SolverOptions] = None) -> None:
        self.workspace = workspace
        self.options = options or SolverOptions()
        self.root_name = workspace.name
        self.root_version = Version.parse(workspace.root_version)

        self.solution = PartialSolution()
        self.incompatibilities: Dict[int, Incompatibility] = {}
        self._incomp_by_pkg: Dict[str, List[Incompatibility]] = {}
        self._incomp_signatures: Set[Tuple[Tuple[str, VersionSet, bool], ...]] = set()
        self._next_incomp_id = 1

        self.stats = SolverStats()
        self.trace: List[TraceEvent] = []
        self._step_counter = 0

        # Pre-parse registry data
        self._all_releases: Dict[str, List[Tuple[Version, PackageRelease, Dict[str, VersionSet]]]] = {}
        self._selectable_releases: Dict[str, List[Tuple[Version, PackageRelease, Dict[str, VersionSet]]]] = {}
        self._yanked_versions: Dict[str, List[Tuple[Version, str]]] = {}
        self._loaded_dep_keys: Set[Tuple[str, Version]] = set()

        self._prepare_registry()

    def _prepare_registry(self) -> None:
        # Root pseudo-package
        root_deps = {
            dep: parse_constraint(spec)
            for dep, spec in self.workspace.dependencies.items()
        }
        root_rel = PackageRelease(
            version=str(self.root_version),
            dependencies=dict(self.workspace.dependencies),
        )
        self._all_releases[self.root_name] = [(self.root_version, root_rel, root_deps)]
        self._selectable_releases[self.root_name] = [(self.root_version, root_rel, root_deps)]
        self._yanked_versions[self.root_name] = []

        for pkg, rels in self.workspace.registry.items():
            if pkg == self.root_name:
                continue
            parsed_all: List[Tuple[Version, PackageRelease, Dict[str, VersionSet]]] = []
            yanked_list: List[Tuple[Version, str]] = []
            for r in rels:
                v = r.parsed_version()
                deps = r.parsed_dependencies()
                parsed_all.append((v, r, deps))
                if r.yanked:
                    yanked_list.append((v, r.yank_reason))
            parsed_all.sort(key=lambda x: x[0])
            yanked_list.sort(key=lambda x: x[0])
            self._all_releases[pkg] = parsed_all
            self._yanked_versions[pkg] = yanked_list
            if self.options.allow_yanked:
                self._selectable_releases[pkg] = list(parsed_all)
            else:
                self._selectable_releases[pkg] = [x for x in parsed_all if not x[1].yanked]

    def _record(
        self,
        kind: str,
        message: str,
        package: Optional[str] = None,
        incompat_id: Optional[int] = None,
    ) -> None:
        if not self.options.record_trace:
            return
        self._step_counter += 1
        self.trace.append(
            TraceEvent(
                step=self._step_counter,
                kind=kind,
                decision_level=self.solution.decision_level,
                message=message,
                package=package,
                incompat_id=incompat_id,
                partial_solution=self.solution.snapshot(),
            )
        )

    def _add_incompatibility(
        self,
        terms: List[Term],
        cause: Cause,
        allow_duplicate: bool = False,
    ) -> Incompatibility:
        # Canonicalize terms sorted by package name
        ordered = tuple(sorted(terms, key=lambda t: t.package))
        sig = tuple((t.package, t.constraint, t.positive) for t in ordered)
        if not allow_duplicate and sig in self._incomp_signatures:
            for inc in self.incompatibilities.values():
                inc_sig = tuple((t.package, t.constraint, t.positive) for t in inc.terms)
                if inc_sig == sig:
                    return inc

        inc = Incompatibility(id=self._next_incomp_id, terms=ordered, cause=cause)
        self._next_incomp_id += 1
        self.incompatibilities[inc.id] = inc
        self._incomp_signatures.add(sig)
        for t in ordered:
            self._incomp_by_pkg.setdefault(t.package, []).append(inc)
        if cause.kind == CauseKind.CONFLICT:
            self.stats.learned_clauses += 1
        return inc

    def solve(self) -> SolveResult:
        t0 = time.perf_counter()
        validation_errors = self.workspace.validate()
        if validation_errors:
            return SolveResult(
                sat=False,
                root_name=self.root_name,
                root_version=str(self.root_version),
                error="; ".join(validation_errors),
            )

        # Seed root incompatibility: not (root = root_version) is forbidden
        root_incomp = self._add_incompatibility(
            [Term(self.root_name, VersionSet.exact(self.root_version), positive=False)],
            Cause(
                kind=CauseKind.ROOT,
                package=self.root_name,
                detail=f"Root project {self.root_name} {self.root_version} must be satisfied",
            ),
        )
        self._record(
            "init",
            f"Initialize root target {self.root_name} ={self.root_version}",
            package=self.root_name,
            incompat_id=root_incomp.id,
        )

        # Immediately load root's direct dependency incompatibilities
        self._load_dependencies(self.root_name, self.root_version)

        next_pkg: Optional[str] = self.root_name
        iterations = 0
        while True:
            iterations += 1
            if iterations > self.options.max_steps:
                self.stats.elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return SolveResult(
                    sat=False,
                    root_name=self.root_name,
                    root_version=str(self.root_version),
                    stats=self.stats,
                    trace=self.trace,
                    incompatibilities=self.incompatibilities,
                    error=f"Solver step limit ({self.options.max_steps}) exceeded",
                )

            if next_pkg is not None:
                failure = self._propagate(next_pkg)
                if failure is not None:
                    self.stats.elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    self._record(
                        "unsat",
                        f"Unsatisfiable: derived root failure clause #{failure.id}",
                        package=self.root_name,
                        incompat_id=failure.id,
                    )
                    return SolveResult(
                        sat=False,
                        root_name=self.root_name,
                        root_version=str(self.root_version),
                        failure_incompatibility=failure,
                        stats=self.stats,
                        trace=self.trace,
                        incompatibilities=self.incompatibilities,
                    )

            next_pkg = self._choose_package_version()
            if next_pkg is None:
                # Every required positive package has been decided and propagated cleanly!
                sol = {
                    pkg: str(ver)
                    for pkg, ver in sorted(self.solution.decisions.items())
                    if pkg != self.root_name
                }
                self.stats.elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self._record(
                    "solved",
                    f"Resolved {len(sol)} package(s) cleanly in {self.stats.decisions} decision(s)",
                )
                return SolveResult(
                    sat=True,
                    solution=sol,
                    root_name=self.root_name,
                    root_version=str(self.root_version),
                    stats=self.stats,
                    trace=self.trace,
                    incompatibilities=self.incompatibilities,
                )

    def _propagate(self, initial_package: str) -> Optional[Incompatibility]:
        """Unit propagation loop. Returns root failure Incompatibility if UNSAT, else None."""
        changed: deque[str] = deque([initial_package])
        in_queue: Set[str] = {initial_package}

        while changed:
            pkg = changed.popleft()
            in_queue.discard(pkg)

            # Iterate over a snapshot because conflict resolution can append new incompatibilities
            incomps = list(reversed(self._incomp_by_pkg.get(pkg, [])))
            for incomp in incomps:
                result_kind, almost_term = self._check_incompatibility(incomp)

                if result_kind == "satisfied":
                    # Conflict! Resolve and backtrack.
                    self.stats.conflicts += 1
                    self._record(
                        "conflict",
                        f"Conflict on clause #{incomp.id}: {incomp.summary()}",
                        package=pkg,
                        incompat_id=incomp.id,
                    )
                    root_cause = self._resolve(incomp)
                    if root_cause.is_failure(self.root_name):
                        return root_cause

                    # After backtracking, root_cause is guaranteed almost-satisfied
                    check_kind, derived_term = self._check_incompatibility(root_cause)
                    if check_kind == "almost_satisfied" and derived_term is not None:
                        neg = derived_term.negate()
                        self.solution.derive(neg, root_cause)
                        self.stats.propagations += 1
                        self._record(
                            "propagate",
                            f"Derived {neg.pretty()} from learned clause #{root_cause.id}",
                            package=neg.package,
                            incompat_id=root_cause.id,
                        )
                        changed.clear()
                        in_queue.clear()
                        changed.append(neg.package)
                        in_queue.add(neg.package)
                        break
                    elif check_kind == "satisfied":
                        # Rare nested conflict at lower level — restart propagation on it
                        changed.clear()
                        in_queue.clear()
                        target_pkg = root_cause.terms[0].package if root_cause.terms else self.root_name
                        changed.append(target_pkg)
                        in_queue.add(target_pkg)
                        break
                    else:
                        # Should not happen under PubGrub invariants
                        break

                elif result_kind == "almost_satisfied" and almost_term is not None:
                    neg = almost_term.negate()
                    self.solution.derive(neg, incomp)
                    self.stats.propagations += 1
                    self._record(
                        "propagate",
                        f"Derived {neg.pretty()} from clause #{incomp.id} ({incomp.cause.detail})",
                        package=neg.package,
                        incompat_id=incomp.id,
                    )
                    if neg.package not in in_queue:
                        changed.append(neg.package)
                        in_queue.add(neg.package)

        return None

    def _check_incompatibility(
        self, incomp: Incompatibility
    ) -> Tuple[str, Optional[Term]]:
        """Evaluate an incompatibility against the current partial solution.

        Returns:
          ("contradicted", None)     — at least one term is disjoint from partial solution
          ("satisfied", None)        — all terms are satisfied (CONFLICT!)
          ("almost_satisfied", term) — all terms except `term` are satisfied; `term` is overlapping
          ("inconclusive", None)     — 2+ terms are overlapping
        """
        unsatisfied: Optional[Term] = None
        for term in incomp.terms:
            rel = self.solution.relation(term)
            if rel == SetRelation.DISJOINT:
                return ("contradicted", None)
            if rel == SetRelation.OVERLAPPING:
                if unsatisfied is not None:
                    return ("inconclusive", None)
                unsatisfied = term
        if unsatisfied is None:
            return ("satisfied", None)
        return ("almost_satisfied", unsatisfied)

    def _resolve(self, incompatibility: Incompatibility) -> Incompatibility:
        """PubGrub CDCL conflict resolution & non-chronological backjumping."""
        current = incompatibility

        while not current.is_failure(self.root_name):
            # Find the term in `current` whose satisfier is the most recent assignment
            most_recent_term: Optional[Term] = None
            most_recent_satisfier: Optional[Assignment] = None
            previous_satisfier_level = 0
            has_previous_satisfier = False

            # First find the satisfier for each term
            term_satisfiers: List[Tuple[Term, Assignment]] = []
            for term in current.terms:
                sat = self.solution.satisfier(term)
                term_satisfiers.append((term, sat))
                if most_recent_satisfier is None or sat.index > most_recent_satisfier.index:
                    most_recent_satisfier = sat
                    most_recent_term = term

            assert most_recent_term is not None and most_recent_satisfier is not None

            # Find highest decision level among all OTHER terms' satisfiers
            for term, sat in term_satisfiers:
                if term is most_recent_term:
                    continue
                if not has_previous_satisfier or sat.decision_level > previous_satisfier_level:
                    previous_satisfier_level = sat.decision_level
                    has_previous_satisfier = True

            # Check if most_recent_satisfier alone implies most_recent_term
            difference = most_recent_satisfier.term.difference(most_recent_term)
            if not difference.is_empty():
                # Earlier assignments on the same package also contributed to satisfying most_recent_term
                diff_sat = self.solution.satisfier(difference.negate())
                if not has_previous_satisfier or diff_sat.decision_level > previous_satisfier_level:
                    previous_satisfier_level = diff_sat.decision_level
                    has_previous_satisfier = True

            # Stop condition (1-UIP):
            # - If satisfier is a decision, OR
            # - All other contributing terms were satisfied at a strictly lower decision level
            if (
                most_recent_satisfier.is_decision
                or previous_satisfier_level < most_recent_satisfier.decision_level
            ):
                if most_recent_satisfier.decision_level == 0 and not most_recent_satisfier.is_decision:
                    # Still at decision level 0: keep resolving to root failure!
                    pass
                else:
                    # Backtrack to previous_satisfier_level and learn `current`
                    old_level = self.solution.decision_level
                    self.solution.backtrack(previous_satisfier_level)
                    self.stats.backtracks += 1
                    if current.id not in self.incompatibilities:
                        current = self._add_incompatibility(
                            list(current.terms), current.cause, allow_duplicate=False
                        )
                    self._record(
                        "backtrack",
                        f"Backjump from level {old_level} → {previous_satisfier_level}; learned clause #{current.id}: {current.summary()}",
                        package=most_recent_term.package,
                        incompat_id=current.id,
                    )
                    return current

            # Resolve `current` with `most_recent_satisfier.cause`
            prior_cause = most_recent_satisfier.cause
            assert prior_cause is not None, "Derivation must have a cause incompatibility"

            new_terms_map: Dict[str, Term] = {}
            for t in current.terms:
                if t.package == most_recent_term.package:
                    continue
                new_terms_map[t.package] = t

            for t in prior_cause.terms:
                if t.package == most_recent_term.package:
                    continue
                if t.package in new_terms_map:
                    new_terms_map[t.package] = new_terms_map[t.package].intersect(t)
                else:
                    new_terms_map[t.package] = t

            if not difference.is_empty():
                new_terms_map[most_recent_term.package] = difference.negate()

            resolved_terms = list(new_terms_map.values())
            cause = Cause(
                kind=CauseKind.CONFLICT,
                package=most_recent_term.package,
                detail=f"Resolved clauses #{current.id} and #{prior_cause.id} on {most_recent_term.package}",
                incompat1=current,
                incompat2=prior_cause,
            )
            current = self._add_incompatibility(resolved_terms, cause, allow_duplicate=True)
            self._record(
                "resolve",
                f"Learned clause #{current.id} resolving #{cause.incompat1.id} + #{cause.incompat2.id} on {most_recent_term.package}: {current.summary()}",
                package=most_recent_term.package,
                incompat_id=current.id,
            )

        return current

    def _choose_package_version(self) -> Optional[str]:
        """Choose the next undecided positive package using MRV (fewest matching versions)."""
        undecided = self.solution.undecided_positive_packages()
        if not undecided:
            return None

        # Always decide root first at level 0? Actually root is positive exact(root_version).
        # Let's check matching versions for every undecided package.
        best_pkg: Optional[str] = None
        best_candidates: Optional[List[Version]] = None

        for pkg, constraint in sorted(undecided, key=lambda x: x[0]):
            if pkg not in self._all_releases:
                inc = self._add_incompatibility(
                    [Term(pkg, VersionSet.any(), positive=True)],
                    Cause(
                        kind=CauseKind.PACKAGE_NOT_FOUND,
                        package=pkg,
                        detail=f"Package '{pkg}' does not exist in the registry",
                    ),
                )
                self._record(
                    "propagate",
                    f"Package '{pkg}' not found in registry (clause #{inc.id})",
                    package=pkg,
                    incompat_id=inc.id,
                )
                return pkg

            selectable_versions = [v for v, _, _ in self._selectable_releases[pkg]]
            matching = filter_versions(
                selectable_versions,
                constraint,
                include_prereleases=self.options.include_prereleases,
            )

            if not matching:
                # Check if yanked versions would have matched
                yanked_matching: List[str] = []
                if not self.options.allow_yanked:
                    yanked_vers = [v for v, _ in self._yanked_versions.get(pkg, [])]
                    ym = filter_versions(
                        yanked_vers,
                        constraint,
                        include_prereleases=self.options.include_prereleases,
                    )
                    yanked_matching = [str(v) for v in ym]

                if yanked_matching:
                    inc = self._add_incompatibility(
                        [Term(pkg, constraint, positive=True)],
                        Cause(
                            kind=CauseKind.YANKED,
                            package=pkg,
                            detail=(
                                f"All versions of {pkg} matching {constraint.pretty()} are yanked "
                                f"({', '.join(yanked_matching)})"
                            ),
                            yanked_versions=tuple(yanked_matching),
                        ),
                    )
                else:
                    inc = self._add_incompatibility(
                        [Term(pkg, constraint, positive=True)],
                        Cause(
                            kind=CauseKind.NO_VERSIONS,
                            package=pkg,
                            detail=f"No available versions of {pkg} match {constraint.pretty()}",
                        ),
                    )
                self._record(
                    "propagate",
                    f"{inc.cause.detail} (clause #{inc.id})",
                    package=pkg,
                    incompat_id=inc.id,
                )
                return pkg

            if best_candidates is None or len(matching) < len(best_candidates):
                best_pkg = pkg
                best_candidates = matching

        assert best_pkg is not None and best_candidates is not None

        chosen = best_candidates[-1] if self.options.strategy == "highest" else best_candidates[0]

        # Load dependencies of (best_pkg, chosen) with adjacent-version coalescing
        added_incomps = self._load_dependencies(best_pkg, chosen)

        # Check if any newly added incompatibility immediately rules out `best_pkg = chosen`
        # (e.g. a dependency's constraint is already contradicted by the partial solution).
        # If so, propagate without wasting a decision level!
        for inc in added_incomps:
            kind, almost = self._check_incompatibility(inc)
            if kind == "satisfied":
                return best_pkg
            if kind == "almost_satisfied" and almost is not None and almost.package == best_pkg:
                if almost.positive and almost.constraint.contains(chosen):
                    return best_pkg

        # Commit decision
        self.solution.decide(best_pkg, chosen)
        self.stats.decisions += 1
        self._record(
            "decide",
            f"Decide {best_pkg} ={chosen} (from {len(best_candidates)} candidate(s), strategy={self.options.strategy})",
            package=best_pkg,
        )
        return best_pkg

    def _load_dependencies(self, package: str, version: Version) -> List[Incompatibility]:
        """Add coalesced dependency incompatibilities for `package @ version`."""
        key = (package, version)
        if key in self._loaded_dep_keys:
            return []
        self._loaded_dep_keys.add(key)

        releases = self._selectable_releases.get(package, [])
        idx = -1
        for i, (v, _, _) in enumerate(releases):
            if v == version:
                idx = i
                break
        if idx < 0:
            return []

        _, _, deps = releases[idx]
        added: List[Incompatibility] = []

        for dep_pkg, dep_constraint in sorted(deps.items(), key=lambda x: x[0]):
            # Coalesce adjacent selectable versions of `package` that share the exact same
            # dependency constraint on `dep_pkg`.
            low_idx = idx
            while low_idx > 0 and releases[low_idx - 1][2].get(dep_pkg) == dep_constraint:
                low_idx -= 1
            high_idx = idx
            while (
                high_idx + 1 < len(releases)
                and releases[high_idx + 1][2].get(dep_pkg) == dep_constraint
            ):
                high_idx += 1

            if package == self.root_name:
                pkg_range = VersionSet.exact(version)
            else:
                low_v = releases[low_idx][0]
                if high_idx + 1 < len(releases):
                    high_v = releases[high_idx + 1][0]
                    pkg_range = VersionSet.from_range(
                        VersionRange(low_v, high_v, include_min=True, include_max=False)
                    )
                else:
                    pkg_range = VersionSet.from_range(
                        VersionRange(low_v, None, include_min=True, include_max=False)
                    )

            # Handle self-dependency safely
            if dep_pkg == package:
                forbidden = pkg_range.difference(dep_constraint)
                if not forbidden.is_empty():
                    inc = self._add_incompatibility(
                        [Term(package, forbidden, positive=True)],
                        Cause(
                            kind=CauseKind.DEPENDENCY,
                            package=package,
                            dep_package=dep_pkg,
                            detail=f"{package} {pkg_range.pretty()} depends on itself ({dep_constraint.pretty()})",
                        ),
                    )
                    added.append(inc)
                continue

            # If dep_constraint is empty, package in pkg_range is directly impossible
            if dep_constraint.is_empty():
                inc = self._add_incompatibility(
                    [Term(package, pkg_range, positive=True)],
                    Cause(
                        kind=CauseKind.DEPENDENCY,
                        package=package,
                        dep_package=dep_pkg,
                        detail=f"{package} {pkg_range.pretty()} has unsatisfiable constraint on {dep_pkg} (∅)",
                    ),
                )
                added.append(inc)
                continue

            inc = self._add_incompatibility(
                [
                    Term(package, pkg_range, positive=True),
                    Term(dep_pkg, dep_constraint, positive=False),
                ],
                Cause(
                    kind=CauseKind.DEPENDENCY,
                    package=package,
                    dep_package=dep_pkg,
                    detail=f"{package} {pkg_range.pretty()} depends on {dep_pkg} {dep_constraint.pretty()}",
                ),
            )
            added.append(inc)

        return added


def solve_workspace(
    workspace: Workspace, options: Optional[SolverOptions] = None
) -> SolveResult:
    """Convenience entrypoint to solve a Workspace with PubGrub."""
    return PubGrubSolver(workspace, options).solve()
