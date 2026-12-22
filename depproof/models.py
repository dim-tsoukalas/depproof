"""Core data models for DepProof workspaces, PubGrub terms, incompatibilities, and solver traces."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from .semver import Version, VersionSet, parse_constraint


class SetRelation(str, Enum):
    SUBSET = "subset"
    DISJOINT = "disjoint"
    OVERLAPPING = "overlapping"


@dataclass(frozen=True)
class Term:
    """PubGrub term on a single package.

    positive=True  means package IS selected and version ∈ constraint.
    positive=False means package is NOT selected OR version ∉ constraint.
    """

    package: str
    constraint: VersionSet
    positive: bool = True

    def is_empty(self) -> bool:
        return self.positive and self.constraint.is_empty()

    def is_universal(self) -> bool:
        return (not self.positive) and self.constraint.is_empty()

    def negate(self) -> "Term":
        return Term(self.package, self.constraint, not self.positive)

    def intersect(self, other: "Term") -> "Term":
        if self.package != other.package:
            raise ValueError(f"Cannot intersect terms for {self.package} and {other.package}")
        if self.positive and other.positive:
            return Term(self.package, self.constraint.intersect(other.constraint), True)
        if self.positive and not other.positive:
            return Term(self.package, self.constraint.difference(other.constraint), True)
        if not self.positive and other.positive:
            return Term(self.package, other.constraint.difference(self.constraint), True)
        # both negative: ¬A ∩ ¬B = ¬(A ∪ B)
        return Term(self.package, self.constraint.union(other.constraint), False)

    def union(self, other: "Term") -> "Term":
        if self.package != other.package:
            raise ValueError(f"Cannot union terms for {self.package} and {other.package}")
        if self.positive and other.positive:
            return Term(self.package, self.constraint.union(other.constraint), True)
        if self.positive and not other.positive:
            return Term(self.package, other.constraint.difference(self.constraint), False)
        if not self.positive and other.positive:
            return Term(self.package, self.constraint.difference(other.constraint), False)
        # both negative: ¬A ∪ ¬B = ¬(A ∩ B)
        return Term(self.package, self.constraint.intersect(other.constraint), False)

    def difference(self, other: "Term") -> "Term":
        return self.intersect(other.negate())

    def is_subset_of(self, other: "Term") -> bool:
        if self.package != other.package:
            raise ValueError(f"Cannot compare terms for {self.package} and {other.package}")
        if self.is_empty():
            return True
        if self.positive and other.positive:
            return self.constraint.is_subset_of(other.constraint)
        if self.positive and not other.positive:
            return self.constraint.is_disjoint(other.constraint)
        if not self.positive and other.positive:
            # Negative term includes "package not selected", positive term does not
            return False
        # ¬A ⊆ ¬B iff B ⊆ A
        return other.constraint.is_subset_of(self.constraint)

    def is_disjoint(self, other: "Term") -> bool:
        if self.package != other.package:
            raise ValueError(f"Cannot compare terms for {self.package} and {other.package}")
        if self.is_empty() or other.is_empty():
            return True
        if self.positive and other.positive:
            return self.constraint.is_disjoint(other.constraint)
        if self.positive and not other.positive:
            return self.constraint.is_subset_of(other.constraint)
        if not self.positive and other.positive:
            return other.constraint.is_subset_of(self.constraint)
        # Two negative terms both include "not selected"
        return False

    def relation(self, other: "Term") -> SetRelation:
        if self.is_subset_of(other):
            return SetRelation.SUBSET
        if self.is_disjoint(other):
            return SetRelation.DISJOINT
        return SetRelation.OVERLAPPING

    def pretty(self) -> str:
        c = self.constraint.pretty()
        if self.positive:
            return f"{self.package} {c}" if c != "any" else f"{self.package} (any)"
        if self.constraint.is_any():
            return f"not {self.package}"
        return f"not ({self.package} {c})"

    def __str__(self) -> str:
        return self.pretty()


class CauseKind(str, Enum):
    ROOT = "root"
    DEPENDENCY = "dependency"
    NO_VERSIONS = "no_versions"
    PACKAGE_NOT_FOUND = "package_not_found"
    YANKED = "yanked"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class Cause:
    kind: CauseKind
    package: Optional[str] = None
    dep_package: Optional[str] = None
    detail: str = ""
    yanked_versions: Tuple[str, ...] = ()
    incompat1: Optional["Incompatibility"] = None
    incompat2: Optional["Incompatibility"] = None


@dataclass(frozen=True)
class Incompatibility:
    """A set of terms that cannot simultaneously be satisfied."""

    id: int
    terms: Tuple[Term, ...]
    cause: Cause

    def term_for(self, package: str) -> Optional[Term]:
        for t in self.terms:
            if t.package == package:
                return t
        return None

    def is_failure(self, root_name: str) -> bool:
        if len(self.terms) == 0:
            return True
        if len(self.terms) == 1 and self.terms[0].package == root_name and self.terms[0].positive:
            return True
        return False

    def is_external(self) -> bool:
        return self.cause.kind != CauseKind.CONFLICT

    def summary(self) -> str:
        if not self.terms:
            return "contradiction (∅)"
        return " and ".join(t.pretty() for t in self.terms) + " is forbidden"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "terms": [
                {
                    "package": t.package,
                    "constraint": t.constraint.pretty(),
                    "positive": t.positive,
                    "text": t.pretty(),
                }
                for t in self.terms
            ],
            "cause_kind": self.cause.kind.value,
            "detail": self.cause.detail,
            "summary": self.summary(),
        }


@dataclass
class PackageRelease:
    """A single published version of a package in the local registry."""

    version: str
    dependencies: Dict[str, str] = field(default_factory=dict)
    yanked: bool = False
    yank_reason: str = ""

    def parsed_version(self) -> Version:
        return Version.parse(self.version)

    def parsed_dependencies(self) -> Dict[str, VersionSet]:
        return {dep: parse_constraint(spec) for dep, spec in self.dependencies.items()}

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "version": self.version,
            "dependencies": dict(self.dependencies),
        }
        if self.yanked:
            d["yanked"] = True
        if self.yank_reason:
            d["yank_reason"] = self.yank_reason
        return d


@dataclass
class Workspace:
    """A complete local dependency resolution scenario: root manifest + local package registry."""

    name: str
    root_version: str = "1.0.0"
    ecosystem: str = "semver"
    description: str = ""
    dependencies: Dict[str, str] = field(default_factory=dict)
    registry: Dict[str, List[PackageRelease]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Workspace":
        name = str(data.get("name") or "root-app").strip() or "root-app"
        root_version = str(data.get("root_version") or "1.0.0").strip() or "1.0.0"
        ecosystem = str(data.get("ecosystem") or "semver").strip()
        description = str(data.get("description") or "")
        deps = {
            str(k).strip(): str(v).strip()
            for k, v in (data.get("dependencies") or {}).items()
            if str(k).strip()
        }
        registry: Dict[str, List[PackageRelease]] = {}
        raw_reg = data.get("registry") or {}
        for pkg_name, releases in raw_reg.items():
            p_clean = str(pkg_name).strip()
            if not p_clean:
                continue
            parsed_releases: List[PackageRelease] = []
            if isinstance(releases, dict):
                # Also accept shorthand dict: {"1.0.0": {"dep": "^1.0"}}
                for ver_str, spec in releases.items():
                    if isinstance(spec, dict) and ("dependencies" in spec or "yanked" in spec):
                        parsed_releases.append(
                            PackageRelease(
                                version=str(ver_str),
                                dependencies={
                                    str(dk): str(dv)
                                    for dk, dv in (spec.get("dependencies") or {}).items()
                                },
                                yanked=bool(spec.get("yanked", False)),
                                yank_reason=str(spec.get("yank_reason", "")),
                            )
                        )
                    elif isinstance(spec, dict):
                        parsed_releases.append(
                            PackageRelease(
                                version=str(ver_str),
                                dependencies={str(dk): str(dv) for dk, dv in spec.items()},
                            )
                        )
            elif isinstance(releases, list):
                for item in releases:
                    parsed_releases.append(
                        PackageRelease(
                            version=str(item["version"]),
                            dependencies={
                                str(dk): str(dv)
                                for dk, dv in (item.get("dependencies") or {}).items()
                            },
                            yanked=bool(item.get("yanked", False)),
                            yank_reason=str(item.get("yank_reason", "")),
                        )
                    )
            registry[p_clean] = parsed_releases
        return cls(
            name=name,
            root_version=root_version,
            ecosystem=ecosystem,
            description=description,
            dependencies=deps,
            registry=registry,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "root_version": self.root_version,
            "ecosystem": self.ecosystem,
            "description": self.description,
            "dependencies": dict(self.dependencies),
            "registry": {
                pkg: [r.to_dict() for r in rels]
                for pkg, rels in self.registry.items()
            },
        }

    def clone(self) -> "Workspace":
        return Workspace.from_dict(self.to_dict())

    def validate(self) -> List[str]:
        """Return a list of validation errors (empty if valid)."""
        errors: List[str] = []
        try:
            Version.parse(self.root_version)
        except ValueError as exc:
            errors.append(f"Root version invalid: {exc}")
        for dep, spec in self.dependencies.items():
            if dep == self.name:
                errors.append(f"Root package '{self.name}' cannot depend on itself.")
            try:
                parse_constraint(spec)
            except ValueError as exc:
                errors.append(f"Root dependency '{dep}' constraint '{spec}' invalid: {exc}")
        for pkg, rels in self.registry.items():
            seen = set()
            for r in rels:
                try:
                    v = Version.parse(r.version)
                    if str(v) in seen:
                        errors.append(f"Duplicate version '{r.version}' in package '{pkg}'.")
                    seen.add(str(v))
                except ValueError as exc:
                    errors.append(f"Package '{pkg}' version '{r.version}' invalid: {exc}")
                for dep, spec in r.dependencies.items():
                    try:
                        parse_constraint(spec)
                    except ValueError as exc:
                        errors.append(
                            f"Package '{pkg} {r.version}' dependency '{dep}' constraint '{spec}' invalid: {exc}"
                        )
        return errors


@dataclass
class SolverOptions:
    strategy: str = "highest"  # "highest" | "lowest"
    allow_yanked: bool = False
    include_prereleases: bool = False
    record_trace: bool = True
    max_steps: int = 10000


@dataclass
class TraceEvent:
    step: int
    kind: str  # init | propagate | decide | conflict | resolve | backtrack | solved | unsat
    decision_level: int
    message: str
    package: Optional[str] = None
    incompat_id: Optional[int] = None
    partial_solution: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step": self.step,
            "kind": self.kind,
            "decision_level": self.decision_level,
            "message": self.message,
            "package": self.package,
            "incompat_id": self.incompat_id,
            "partial_solution": self.partial_solution,
        }


@dataclass
class SolverStats:
    decisions: int = 0
    propagations: int = 0
    conflicts: int = 0
    backtracks: int = 0
    learned_clauses: int = 0
    elapsed_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "decisions": self.decisions,
            "propagations": self.propagations,
            "conflicts": self.conflicts,
            "backtracks": self.backtracks,
            "learned_clauses": self.learned_clauses,
            "elapsed_ms": round(self.elapsed_ms, 3),
        }


@dataclass
class SolveResult:
    sat: bool
    solution: Dict[str, str] = field(default_factory=dict)  # package -> chosen version str (excluding root)
    root_name: str = ""
    root_version: str = ""
    failure_incompatibility: Optional[Incompatibility] = None
    stats: SolverStats = field(default_factory=SolverStats)
    trace: List[TraceEvent] = field(default_factory=list)
    incompatibilities: Dict[int, Incompatibility] = field(default_factory=dict)
    error: Optional[str] = None
