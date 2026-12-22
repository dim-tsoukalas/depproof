"""Tests for Ecosystem Audit, Upgrade Simulator, Manifest Importers, and Lockfile Exporters."""

import json
import unittest

from depproof.audit import audit_workspace, build_resolved_graph, simulate_upgrade
from depproof.importers import export_lockfile, import_manifest
from depproof.presets import get_preset_workspace
from depproof.solver import solve_workspace


class TestAuditAndSimulator(unittest.TestCase):
    def test_fragile_audit_detects_diamonds_bottlenecks_and_drift(self) -> None:
        ws = get_preset_workspace("fragile-audit")
        res = solve_workspace(ws)
        self.assertTrue(res.sat)

        audit = audit_workspace(ws, res)
        self.assertTrue(audit["sat"])

        # json-schema is a fragile diamond with slack_count == 1
        diamonds_by_pkg = {d["package"]: d for d in audit["diamonds"]}
        self.assertIn("json-schema", diamonds_by_pkg)
        self.assertEqual(diamonds_by_pkg["json-schema"]["slack_count"], 1)
        self.assertEqual(diamonds_by_pkg["json-schema"]["severity"], "high")
        self.assertIn("http-core", diamonds_by_pkg)

        # http-core is blocked from 3.1.0 by legacy-orm
        bottlenecks_by_pkg = {b["package"]: b for b in audit["bottlenecks"]}
        self.assertIn("http-core", bottlenecks_by_pkg)
        self.assertTrue(bottlenecks_by_pkg["http-core"]["major_behind"])
        blocker_names = [bl["from"] for bl in bottlenecks_by_pkg["http-core"]["blockers"]]
        self.assertIn("legacy-orm", blocker_names)

        # Highest vs Lowest MVS drift should catch retry-kit and http-core
        drift_pkgs = {d["package"] for d in audit["strategy_drift"]}
        self.assertIn("retry-kit", drift_pkgs)
        self.assertIn("http-core", drift_pkgs)

    def test_tarjan_scc_cycle_detection(self) -> None:
        ws = get_preset_workspace("cyclic-peers")
        res = solve_workspace(ws)
        self.assertTrue(res.sat)
        audit = audit_workspace(ws, res)
        self.assertEqual(audit["cycles"], [["plugin-core", "plugin-host"]])

    def test_upgrade_simulator_sat_and_unsat(self) -> None:
        ws = get_preset_workspace("fragile-audit")
        # Upgrading legacy-orm to ^2.0.0 breaks json-schema compatibility with openapi-router!
        sim_break = simulate_upgrade(ws, "legacy-orm", "^2.0.0")
        self.assertFalse(sim_break["sat"])
        self.assertIn("proof", sim_break)

        # Pinning retry-kit to =1.3.0 downgrades retry-kit cleanly
        sim_ok = simulate_upgrade(ws, "retry-kit", "=1.3.0")
        self.assertTrue(sim_ok["sat"])
        diff_map = {d["package"]: d for d in sim_ok["diff"]}
        self.assertEqual(diff_map["retry-kit"]["status"], "downgraded")
        self.assertEqual(diff_map["retry-kit"]["old_version"], "1.8.0")
        self.assertEqual(diff_map["retry-kit"]["new_version"], "1.3.0")

    def test_resolved_graph_builder(self) -> None:
        ws = get_preset_workspace("cdcl-backtrack")
        res = solve_workspace(ws)
        graph = build_resolved_graph(ws, res)
        node_ids = {n["id"] for n in graph["nodes"]}
        self.assertIn(ws.name, node_ids)
        self.assertIn("native-abi", node_ids)
        self.assertGreaterEqual(graph["max_depth"], 3)


class TestImportersAndExporters(unittest.TestCase):
    def test_import_package_json(self) -> None:
        raw = json.dumps(
            {
                "name": "demo-web",
                "version": "1.2.0",
                "dependencies": {"react": "^18.2.0", "lodash": "~4.17.21"},
                "devDependencies": {"vite": "^5.0.0"},
            }
        )
        ws = import_manifest("package.json", raw)
        self.assertEqual(ws.name, "demo-web")
        self.assertEqual(ws.dependencies["react"], "^18.2.0")
        self.assertTrue(solve_workspace(ws).sat)

    def test_import_package_lock_json(self) -> None:
        raw = json.dumps(
            {
                "name": "locked-app",
                "version": "1.0.0",
                "lockfileVersion": 3,
                "packages": {
                    "": {"dependencies": {"alpha": "^1.0.0"}},
                    "node_modules/alpha": {"version": "1.2.0", "dependencies": {"beta": "^2.0.0"}},
                    "node_modules/beta": {"version": "2.3.1", "dependencies": {}},
                },
            }
        )
        ws = import_manifest("package-lock.json", raw)
        res = solve_workspace(ws)
        self.assertTrue(res.sat)
        self.assertEqual(res.solution, {"alpha": "1.2.0", "beta": "2.3.1"})

    def test_import_cargo_toml(self) -> None:
        raw = '[package]\nname = "my-crate"\nversion = "0.2.0"\n[dependencies]\nserde = "1.0.190"\ntokio = { version = "^1.35.0" }\n'
        ws = import_manifest("cargo.toml", raw)
        self.assertEqual(ws.name, "my-crate")
        self.assertEqual(ws.dependencies["serde"], "^1.0.190")
        self.assertTrue(solve_workspace(ws).sat)

    def test_import_pyproject_and_requirements(self) -> None:
        pyproj = '[project]\nname = "ml-app"\nversion = "0.3.0"\ndependencies = ["numpy>=1.26.0,<2.0.0", "pydantic~=2.6.0"]\n'
        ws1 = import_manifest("pyproject.toml", pyproj)
        self.assertEqual(ws1.name, "ml-app")
        self.assertIn("numpy", ws1.dependencies)
        self.assertTrue(solve_workspace(ws1).sat)

        reqs = "# comment\nrequests>=2.31.0,<3.0.0\nurllib3==2.2.1\n"
        ws2 = import_manifest("requirements.txt", reqs)
        self.assertIn("requests", ws2.dependencies)
        self.assertTrue(solve_workspace(ws2).sat)

    def test_all_exporters(self) -> None:
        ws_sat = get_preset_workspace("fragile-audit")
        res_sat = solve_workspace(ws_sat)
        for fmt in ("json", "requirements.txt", "toml", "dot", "markdown"):
            out = export_lockfile(ws_sat, res_sat, fmt)
            self.assertTrue(len(out) > 20, f"Empty export for {fmt}")

        ws_unsat = get_preset_workspace("diamond-conflict")
        res_unsat = solve_workspace(ws_unsat)
        md = export_lockfile(ws_unsat, res_unsat, "markdown")
        self.assertIn("UNSAT", md)
        self.assertIn("Formal PubGrub Conflict Proof", md)


if __name__ == "__main__":
    unittest.main()
