"""Unit tests and randomized brute-force oracle fuzz tests for the PubGrub CDCL solver."""

import random
import unittest
from typing import Dict, List, Optional, Tuple

from depproof.models import CauseKind, PackageRelease, SetRelation, SolverOptions, Term, Workspace
from depproof.presets import get_preset_workspace
from depproof.semver import Version, VersionSet, filter_versions, parse_constraint
from depproof.solver import solve_workspace


def _verify_solution_valid(
    ws: Workspace, solution: Dict[str, str], allow_yanked: bool = False
) -> Optional[str]:
    """Independently verify that `solution` satisfies all root & transitive constraints."""
    for dep, spec in ws.dependencies.items():
        if dep not in solution:
            return f"Missing direct dependency '{dep}'"
        c = parse_constraint(spec)
        if not c.contains(Version.parse(solution[dep])):
            return f"Root dep '{dep}'={solution[dep]} violates '{spec}'"

    for pkg, ver_str in solution.items():
        v = Version.parse(ver_str)
        rels = ws.registry.get(pkg, [])
        rel = next((r for r in rels if r.parsed_version() == v), None)
        if rel is None:
            return f"Chosen {pkg}@{ver_str} not in registry"
        if rel.yanked and not allow_yanked:
            return f"Chosen {pkg}@{ver_str} is yanked"
        for dep, spec in rel.dependencies.items():
            if dep not in solution:
                return f"Missing transitive dep '{dep}' required by {pkg}@{ver_str}"
            c = parse_constraint(spec)
            if not c.contains(Version.parse(solution[dep])):
                return f"Transitive dep '{dep}'={solution[dep]} violates '{spec}' from {pkg}@{ver_str}"
    return None


def _brute_force_sat(ws: Workspace, allow_yanked: bool = False) -> Optional[Dict[str, str]]:
    """Independent exhaustive backtracking oracle for small random graphs."""
    # Pre-index selectable releases
    selectable: Dict[str, List[Tuple[Version, Dict[str, VersionSet]]]] = {}
    for pkg, rels in ws.registry.items():
        items = []
        for r in rels:
            if r.yanked and not allow_yanked:
                continue
            items.append((r.parsed_version(), r.parsed_dependencies()))
        items.sort(key=lambda x: x[0], reverse=True)
        selectable[pkg] = items

    root_deps = {d: parse_constraint(s) for d, s in ws.dependencies.items()}

    def search(chosen: Dict[str, Version]) -> Optional[Dict[str, str]]:
        # Collect all required constraints from root + chosen packages
        required: Dict[str, VersionSet] = {}
        for d, c in root_deps.items():
            required[d] = required[d].intersect(c) if d in required else c

        for pkg, ver in chosen.items():
            rels = selectable.get(pkg, [])
            deps = next((dp for v, dp in rels if v == ver), None)
            if deps is None:
                return None
            for d, c in deps.items():
                required[d] = required[d].intersect(c) if d in required else c

        # Verify all already-chosen packages satisfy required constraints
        for pkg, ver in chosen.items():
            if pkg in required and not required[pkg].contains(ver):
                return None

        # Find next undecided required package
        undecided = [d for d in sorted(required.keys()) if d not in chosen]
        if not undecided:
            return {p: str(v) for p, v in chosen.items()}

        next_pkg = undecided[0]
        constraint = required[next_pkg]
        if next_pkg not in selectable:
            return None

        for cand_v, _ in selectable[next_pkg]:
            if not constraint.contains(cand_v):
                continue
            chosen[next_pkg] = cand_v
            ans = search(chosen)
            if ans is not None:
                return ans
            del chosen[next_pkg]
        return None

    return search({})


class TestTermAlgebra(unittest.TestCase):
    def test_term_relations_and_operations(self) -> None:
        t_pos_wide = Term("a", parse_constraint(">=1.0.0 <3.0.0"), positive=True)
        t_pos_narrow = Term("a", parse_constraint("^1.2.0"), positive=True)
        t_neg_v2 = Term("a", parse_constraint("^2.0.0"), positive=False)

        self.assertEqual(t_pos_narrow.relation(t_pos_wide), SetRelation.SUBSET)
        self.assertEqual(t_pos_narrow.relation(t_neg_v2), SetRelation.SUBSET)
        self.assertEqual(t_neg_v2.relation(t_pos_narrow), SetRelation.OVERLAPPING)
        self.assertEqual(t_pos_narrow.relation(t_pos_narrow.negate()), SetRelation.DISJOINT)

        # Intersecting positive with negative removes the negative range
        inter = t_pos_wide.intersect(t_neg_v2)
        self.assertTrue(inter.positive)
        self.assertEqual(inter.constraint, parse_constraint(">=1.0.0 <2.0.0"))


class TestPubGrubPresetsAndEdgeCases(unittest.TestCase):
    def test_all_builtin_presets(self) -> None:
        expected_sat = {
            "diamond-conflict": False,
            "cdcl-backtrack": True,
            "yanked-cve": False,
            "coordinated-pair": False,
            "fragile-audit": True,
            "cyclic-peers": True,
            "zero-major-trap": False,
            "python-numpy-split": False,
        }
        for preset_id, should_sat in expected_sat.items():
            ws = get_preset_workspace(preset_id)
            res = solve_workspace(ws)
            self.assertEqual(res.sat, should_sat, f"Preset {preset_id} SAT mismatch")
            if should_sat:
                err = _verify_solution_valid(ws, res.solution)
                self.assertIsNone(err, f"Preset {preset_id} invalid solution: {err}")
            else:
                self.assertIsNotNone(res.failure_incompatibility)

    def test_cdcl_backtrack_actually_backtracks(self) -> None:
        ws = get_preset_workspace("cdcl-backtrack")
        res = solve_workspace(ws)
        self.assertTrue(res.sat)
        self.assertGreaterEqual(res.stats.conflicts, 1)
        self.assertGreaterEqual(res.stats.backtracks, 1)
        self.assertEqual(res.solution["ui-kit"], "3.2.0")
        self.assertEqual(res.solution["native-abi"], "1.2.0")

    def test_yanked_policy_toggle(self) -> None:
        ws = get_preset_workspace("yanked-cve")
        res_skip = solve_workspace(ws, SolverOptions(allow_yanked=False))
        self.assertFalse(res_skip.sat)
        # Verify yanked cause appears in incompatibilities
        has_yanked = any(inc.cause.kind == CauseKind.YANKED for inc in res_skip.incompatibilities.values())
        self.assertTrue(has_yanked)

        res_allow = solve_workspace(ws, SolverOptions(allow_yanked=True))
        self.assertTrue(res_allow.sat)
        self.assertEqual(res_allow.solution["tls-engine"], "2.2.0")

    def test_highest_vs_lowest_strategy(self) -> None:
        ws = get_preset_workspace("fragile-audit")
        hi = solve_workspace(ws, SolverOptions(strategy="highest"))
        lo = solve_workspace(ws, SolverOptions(strategy="lowest"))
        self.assertTrue(hi.sat and lo.sat)
        self.assertEqual(hi.solution["http-core"], "1.4.2")
        self.assertEqual(lo.solution["http-core"], "1.2.0")
        self.assertEqual(hi.solution["retry-kit"], "1.8.0")
        self.assertEqual(lo.solution["retry-kit"], "1.0.0")

    def test_empty_root_dependencies(self) -> None:
        ws = Workspace(name="empty-app", root_version="1.0.0", dependencies={}, registry={})
        res = solve_workspace(ws)
        self.assertTrue(res.sat)
        self.assertEqual(res.solution, {})

    def test_missing_package_in_registry(self) -> None:
        ws = Workspace(name="app", dependencies={"ghost-pkg": "^1.0.0"}, registry={})
        res = solve_workspace(ws)
        self.assertFalse(res.sat)
        self.assertTrue(
            any(inc.cause.kind == CauseKind.PACKAGE_NOT_FOUND for inc in res.incompatibilities.values())
        )

    def test_self_dependency_handling(self) -> None:
        # Compatible self-dependency resolves cleanly; incompatible self-dependency fails cleanly
        ws_ok = Workspace(
            name="app",
            dependencies={"selfie": "^1.0.0"},
            registry={
                "selfie": [PackageRelease("1.0.0", {"selfie": ">=1.0.0"})],
            },
        )
        res_ok = solve_workspace(ws_ok)
        self.assertTrue(res_ok.sat)
        self.assertEqual(res_ok.solution["selfie"], "1.0.0")

        ws_bad = Workspace(
            name="app",
            dependencies={"selfie": "^1.0.0"},
            registry={
                "selfie": [PackageRelease("1.0.0", {"selfie": "^2.0.0"})],
            },
        )
        res_bad = solve_workspace(ws_bad)
        self.assertFalse(res_bad.sat)

    def test_disjoint_union_branch_backtracking(self) -> None:
        ws = Workspace(
            name="app",
            dependencies={"router": "^1.0.0 || ^3.0.0", "guard": "^1.0.0"},
            registry={
                "router": [
                    PackageRelease("1.2.0", {"core": "^1.0.0"}),
                    PackageRelease("3.1.0", {"core": "^3.0.0"}),
                ],
                "guard": [
                    PackageRelease("1.0.0", {"core": "^1.0.0"}),
                ],
                "core": [
                    PackageRelease("1.5.0", {}),
                    PackageRelease("3.0.0", {}),
                ],
            },
        )
        res = solve_workspace(ws)
        self.assertTrue(res.sat)
        self.assertEqual(res.solution, {"core": "1.5.0", "guard": "1.0.0", "router": "1.2.0"})

    def test_prerelease_opt_in_and_out(self) -> None:
        ws = Workspace(
            name="app",
            dependencies={"beta-lib": ">=2.0.0-alpha.1 <3.0.0", "other": "^1.0.0"},
            registry={
                "beta-lib": [
                    PackageRelease("2.0.0-alpha.1", {"other": "^1.0.0"}),
                    PackageRelease("2.0.0-beta.1", {"other": "^1.0.0"}),
                ],
                "other": [
                    PackageRelease("1.0.0", {}),
                    PackageRelease("1.1.0-rc.1", {}),
                ],
            },
        )
        res_default = solve_workspace(ws, SolverOptions(include_prereleases=False))
        self.assertTrue(res_default.sat)
        # Explicit pre-release bound on beta-lib allows 2.0.0-beta.1, while other stays stable 1.0.0
        self.assertEqual(res_default.solution["beta-lib"], "2.0.0-beta.1")
        self.assertEqual(res_default.solution["other"], "1.0.0")

        res_pre = solve_workspace(ws, SolverOptions(include_prereleases=True))
        self.assertTrue(res_pre.sat)
        self.assertEqual(res_pre.solution["other"], "1.1.0-rc.1")


class TestRandomizedBruteForceOracle(unittest.TestCase):
    def test_150_random_graphs_match_brute_force_oracle(self) -> None:
        rng = random.Random(20261222)
        version_pool = ["1.0.0", "1.1.0", "1.2.0", "2.0.0", "2.1.0", "3.0.0"]
        constraint_pool = [
            "^1.0.0",
            "^1.1.0",
            "^2.0.0",
            ">=1.0.0 <2.1.0",
            ">=1.1.0 <3.0.0",
            "=1.0.0",
            "=2.0.0",
            "!=1.1.0",
            "*",
        ]

        sat_count = 0
        unsat_count = 0

        for trial in range(150):
            num_pkgs = rng.randint(4, 6)
            pkg_names = [f"p{i}" for i in range(num_pkgs)]
            registry: Dict[str, List[PackageRelease]] = {}

            for p in pkg_names:
                k_vers = rng.randint(2, 4)
                chosen_vers = sorted(rng.sample(version_pool, k_vers), key=Version.parse)
                rels: List[PackageRelease] = []
                for v in chosen_vers:
                    deps: Dict[str, str] = {}
                    # Allow both DAG edges and occasional cycles
                    others = [q for q in pkg_names if q != p]
                    num_deps = rng.randint(0, min(2, len(others)))
                    for dep in rng.sample(others, num_deps):
                        deps[dep] = rng.choice(constraint_pool)
                    yanked = rng.random() < 0.08
                    rels.append(PackageRelease(version=v, dependencies=deps, yanked=yanked))
                registry[p] = rels

            root_deps = {
                p: rng.choice(constraint_pool)
                for p in rng.sample(pkg_names, rng.randint(2, 3))
            }
            ws = Workspace(
                name=f"fuzz-{trial}",
                root_version="1.0.0",
                dependencies=root_deps,
                registry=registry,
            )

            oracle_sol = _brute_force_sat(ws, allow_yanked=False)
            strategy = "highest" if trial % 2 == 0 else "lowest"
            res = solve_workspace(
                ws, SolverOptions(strategy=strategy, allow_yanked=False, record_trace=False)
            )

            self.assertEqual(
                res.sat,
                oracle_sol is not None,
                f"Oracle mismatch on trial {trial} (strategy={strategy}): "
                f"PubGrub sat={res.sat}, oracle sat={oracle_sol is not None}",
            )
            if res.sat:
                sat_count += 1
                err = _verify_solution_valid(ws, res.solution, allow_yanked=False)
                self.assertIsNone(err, f"Invalid PubGrub solution on trial {trial}: {err}")
            else:
                unsat_count += 1
                self.assertIsNotNone(res.failure_incompatibility)

        # Ensure our fuzz distribution actually exercises both SAT and UNSAT thoroughly
        self.assertGreater(sat_count, 25)
        self.assertGreater(unsat_count, 25)


if __name__ == "__main__":
    unittest.main()
