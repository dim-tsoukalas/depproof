"""Tests for PubGrub conflict proof trees and empirically verified minimal repairs."""

import unittest

from depproof.models import SolverOptions
from depproof.presets import get_preset_workspace
from depproof.proof import build_proof_graph, extract_external_core
from depproof.repair import find_verified_repairs
from depproof.solver import solve_workspace


class TestProofAndRepairs(unittest.TestCase):
    def test_proof_graph_structure_on_all_unsat_presets(self) -> None:
        unsat_ids = [
            "diamond-conflict",
            "yanked-cve",
            "coordinated-pair",
            "zero-major-trap",
            "python-numpy-split",
        ]
        for pid in unsat_ids:
            ws = get_preset_workspace(pid)
            res = solve_workspace(ws)
            self.assertFalse(res.sat)
            assert res.failure_incompatibility is not None

            proof = build_proof_graph(res.failure_incompatibility, ws.name)
            self.assertEqual(proof["root_id"], res.failure_incompatibility.id)
            self.assertGreaterEqual(proof["external_count"], 2)
            self.assertGreaterEqual(proof["derived_count"], 1)
            self.assertTrue(len(proof["text"].strip()) > 20)

            node_ids = {n["id"] for n in proof["nodes"]}
            for e in proof["edges"]:
                self.assertIn(e["from"], node_ids)
                self.assertIn(e["to"], node_ids)

            leaves = extract_external_core(res.failure_incompatibility)
            self.assertEqual(len(leaves), proof["external_count"])

    def test_single_edge_verified_repairs(self) -> None:
        for pid in ("diamond-conflict", "yanked-cve", "zero-major-trap", "python-numpy-split"):
            ws = get_preset_workspace(pid)
            res = solve_workspace(ws)
            self.assertFalse(res.sat)
            repairs = find_verified_repairs(ws, res)
            self.assertGreaterEqual(len(repairs), 1, f"Expected repairs for {pid}")

            # Independently apply every suggested repair and verify PubGrub returns SAT
            for r in repairs:
                ws_mod = ws.clone()
                opts = SolverOptions(record_trace=False)
                for ch in r.changes:
                    if ch.target == "root_dep":
                        ws_mod.dependencies[ch.package] = ch.new_value
                    elif ch.change_kind == "allow_yanked":
                        opts.allow_yanked = True
                    elif ch.change_kind == "include_prereleases":
                        opts.include_prereleases = True
                recheck = solve_workspace(ws_mod, opts)
                self.assertTrue(recheck.sat, f"Repair '{r.title}' failed re-verification on {pid}")
                self.assertEqual(recheck.solution, r.verified_solution)

    def test_pairwise_coordinated_repair(self) -> None:
        ws = get_preset_workspace("coordinated-pair")
        res = solve_workspace(ws)
        self.assertFalse(res.sat)
        repairs = find_verified_repairs(ws, res)
        self.assertGreaterEqual(len(repairs), 1)
        # Coordinated pair must have 2 root_dep changes
        pair_fix = repairs[0]
        self.assertEqual(len(pair_fix.changes), 2)
        ws_mod = ws.clone()
        for ch in pair_fix.changes:
            ws_mod.dependencies[ch.package] = ch.new_value
        recheck = solve_workspace(ws_mod)
        self.assertTrue(recheck.sat)
        self.assertEqual(recheck.solution["schema-kit"], "3.1.0")


if __name__ == "__main__":
    unittest.main()
