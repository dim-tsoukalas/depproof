"""Integration tests for the local HTTP API server, static web assets, and CLI."""

import json
import subprocess
import sys
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from depproof.presets import get_preset_workspace
from depproof.server import create_server


class TestLocalServerAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = create_server(host="127.0.0.1", port=0, verbose=False)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _get_json(self, path: str):
        with urlopen(f"{self.base_url}{path}") as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path: str, body: dict):
        data = json.dumps(body).encode("utf-8")
        req = Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_static_frontend_assets_served(self) -> None:
        for path, marker in [
            ("/", "DepProof"),
            ("/styles.css", "--accent"),
            ("/app.js", "runAnalysis"),
        ]:
            with urlopen(f"{self.base_url}{path}") as resp:
                self.assertEqual(resp.status, 200)
                text = resp.read().decode("utf-8")
                self.assertIn(marker, text)

    def test_health_and_presets_endpoints(self) -> None:
        status, health = self._get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])

        status, plist = self._get_json("/api/presets")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(plist["presets"]), 8)

        status, p = self._get_json("/api/presets/diamond-conflict")
        self.assertEqual(status, 200)
        self.assertEqual(p["preset"]["workspace"]["name"], "web-app")

    def test_analyze_simulate_import_export_range_endpoints(self) -> None:
        ws = get_preset_workspace("diamond-conflict").to_dict()
        status, ans = self._post_json("/api/analyze", {"workspace": ws})
        self.assertEqual(status, 200)
        self.assertTrue(ans["ok"])
        self.assertFalse(ans["sat"])
        self.assertIsNotNone(ans["proof"])
        self.assertGreaterEqual(len(ans["repairs"]), 1)
        self.assertGreater(len(ans["trace"]), 3)

        # Simulate upgrading telemetry to ^2.0.0 -> resolves!
        status, sim = self._post_json(
            "/api/simulate",
            {"workspace": ws, "package": "telemetry", "target_constraint": "^2.0.0"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(sim["simulation"]["sat"])

        # Import requirements.txt
        status, imp = self._post_json(
            "/api/import",
            {"format": "requirements.txt", "content": "fastapi>=0.110.0\npydantic~=2.6.0\n"},
        )
        self.assertEqual(status, 200)
        self.assertIn("fastapi", imp["workspace"]["dependencies"])

        # Export markdown
        status, exp = self._post_json(
            "/api/export", {"workspace": ws, "format": "markdown"}
        )
        self.assertEqual(status, 200)
        self.assertIn("PubGrub Conflict Proof", exp["content"])

        # Range algebra lab
        status, rng = self._post_json(
            "/api/range",
            {
                "expr_a": ">=1.0.0 <2.0.0",
                "expr_b": "^1.5.0",
                "versions": ["1.2.0", "1.5.0", "1.9.0", "2.0.0"],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(rng["matches_intersection"], ["1.5.0", "1.9.0"])

    def test_invalid_endpoint_returns_404(self) -> None:
        with self.assertRaises(HTTPError) as ctx:
            self._get_json("/api/presets/nonexistent-preset")
        self.assertEqual(ctx.exception.code, 404)

    def test_cli_entrypoints(self) -> None:
        p1 = subprocess.run(
            [sys.executable, "-m", "depproof", "solve", "cdcl-backtrack"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p1.returncode, 0)
        self.assertIn("SAT", p1.stdout)

        p2 = subprocess.run(
            [sys.executable, "-m", "depproof", "solve", "diamond-conflict"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p2.returncode, 2)
        self.assertIn("UNSAT", p2.stdout)

        p3 = subprocess.run(
            [sys.executable, "-m", "depproof", "repair", "coordinated-pair"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p3.returncode, 0)
        self.assertIn("PubGrub-verified", p3.stdout)


if __name__ == "__main__":
    unittest.main()
