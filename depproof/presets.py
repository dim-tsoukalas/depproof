"""Curated real-world dependency resolution scenarios for DepProof."""

from __future__ import annotations

from typing import Any, Dict, List

from .models import Workspace


PRESETS: List[Dict[str, Any]] = [
    {
        "id": "diamond-conflict",
        "title": "Diamond Conflict (Auth vs Telemetry)",
        "badge": "UNSAT",
        "summary": "Classic transitive diamond split on crypto-core v2 vs v3, with verified single-upgrade repair.",
        "workspace": {
            "name": "web-app",
            "root_version": "1.0.0",
            "ecosystem": "semver",
            "description": "web-app depends on auth-sdk ^2.0.0 and telemetry ^1.0.0, which pull incompatible major lines of crypto-core.",
            "dependencies": {
                "auth-sdk": "^2.0.0",
                "telemetry": "^1.0.0",
                "http-client": "^1.2.0",
            },
            "registry": {
                "auth-sdk": [
                    {"version": "1.5.0", "dependencies": {"crypto-core": "^2.0.0", "http-client": "^1.0.0"}},
                    {"version": "2.0.0", "dependencies": {"crypto-core": "^3.0.0", "http-client": "^1.2.0"}},
                    {"version": "2.1.0", "dependencies": {"crypto-core": "^3.1.0", "http-client": "^1.2.0"}},
                ],
                "telemetry": [
                    {"version": "1.0.0", "dependencies": {"crypto-core": "^2.1.0", "logger": "^1.0.0"}},
                    {"version": "1.2.0", "dependencies": {"crypto-core": "^2.2.0", "logger": "^1.1.0"}},
                    {"version": "2.0.0", "dependencies": {"crypto-core": "^3.0.0", "logger": "^2.0.0"}},
                ],
                "crypto-core": [
                    {"version": "2.1.0", "dependencies": {}},
                    {"version": "2.2.0", "dependencies": {}},
                    {"version": "2.3.1", "dependencies": {}},
                    {"version": "3.0.0", "dependencies": {}},
                    {"version": "3.1.0", "dependencies": {}},
                    {"version": "3.2.0", "dependencies": {}},
                ],
                "http-client": [
                    {"version": "1.2.0", "dependencies": {"logger": ">=1.0.0 <3.0.0"}},
                    {"version": "1.4.0", "dependencies": {"logger": ">=1.0.0 <3.0.0"}},
                ],
                "logger": [
                    {"version": "1.0.0", "dependencies": {}},
                    {"version": "1.1.0", "dependencies": {}},
                    {"version": "2.0.0", "dependencies": {}},
                    {"version": "2.1.0", "dependencies": {}},
                ],
            },
        },
    },
    {
        "id": "cdcl-backtrack",
        "title": "Deep Transitive Backjump (CDCL Showcase)",
        "badge": "SAT + Backtrack",
        "summary": "Greedy newest-first hits a deep 4-layer conflict, learns a clause, backjumps, and resolves cleanly.",
        "workspace": {
            "name": "studio-ide",
            "root_version": "3.0.0",
            "ecosystem": "semver",
            "description": "Latest ui-kit 4.x pulls render-engine 3.x → gpu-bridge 2.x, which clashes with analytics-core. Watch PubGrub learn and backjump in the Microscope!",
            "dependencies": {
                "ui-kit": ">=3.0.0 <5.0.0",
                "analytics-core": "^1.5.0",
                "state-bus": "^2.0.0",
            },
            "registry": {
                "ui-kit": [
                    {"version": "3.0.0", "dependencies": {"render-engine": "^2.0.0", "state-bus": "^2.0.0"}},
                    {"version": "3.2.0", "dependencies": {"render-engine": "^2.1.0", "state-bus": "^2.0.0"}},
                    {"version": "4.0.0", "dependencies": {"render-engine": "^3.0.0", "state-bus": "^2.1.0"}},
                    {"version": "4.1.0", "dependencies": {"render-engine": "^3.0.0", "state-bus": "^2.1.0"}},
                ],
                "render-engine": [
                    {"version": "2.0.0", "dependencies": {"gpu-bridge": "^1.0.0"}},
                    {"version": "2.1.0", "dependencies": {"gpu-bridge": "^1.2.0"}},
                    {"version": "3.0.0", "dependencies": {"gpu-bridge": "^2.0.0"}},
                    {"version": "3.1.0", "dependencies": {"gpu-bridge": "^2.0.0"}},
                ],
                "gpu-bridge": [
                    {"version": "1.0.0", "dependencies": {"native-abi": "^1.0.0"}},
                    {"version": "1.2.0", "dependencies": {"native-abi": "^1.1.0"}},
                    {"version": "2.0.0", "dependencies": {"native-abi": "^2.0.0"}},
                ],
                "analytics-core": [
                    {"version": "1.5.0", "dependencies": {"native-abi": "^1.0.0", "state-bus": "^2.0.0"}},
                    {"version": "1.6.0", "dependencies": {"native-abi": "^1.1.0", "state-bus": "^2.0.0"}},
                ],
                "native-abi": [
                    {"version": "1.0.0", "dependencies": {}},
                    {"version": "1.1.0", "dependencies": {}},
                    {"version": "1.2.0", "dependencies": {}},
                    {"version": "2.0.0", "dependencies": {}},
                ],
                "state-bus": [
                    {"version": "2.0.0", "dependencies": {}},
                    {"version": "2.1.0", "dependencies": {}},
                    {"version": "2.2.0", "dependencies": {}},
                ],
            },
        },
    },
    {
        "id": "yanked-cve",
        "title": "Yanked CVE Release Cascade",
        "badge": "UNSAT (Yanked)",
        "summary": "All matching versions of tls-engine were yanked due to a critical security advisory.",
        "workspace": {
            "name": "edge-gateway",
            "root_version": "2.4.0",
            "ecosystem": "semver",
            "description": "edge-gateway pins proxy-core ^2.0.0 which requires tls-engine >=2.1.0 <2.3.0, but both 2.1.0 and 2.2.0 were yanked for CVE-2026-4102.",
            "dependencies": {
                "proxy-core": "^2.0.0",
                "metrics-exporter": "^1.0.0",
            },
            "registry": {
                "proxy-core": [
                    {"version": "2.0.0", "dependencies": {"tls-engine": ">=2.1.0 <2.3.0"}},
                    {"version": "2.1.0", "dependencies": {"tls-engine": ">=2.1.0 <2.3.0"}},
                    {"version": "3.0.0", "dependencies": {"tls-engine": "^2.3.0"}},
                ],
                "tls-engine": [
                    {"version": "2.0.0", "dependencies": {}},
                    {"version": "2.1.0", "dependencies": {}, "yanked": True, "yank_reason": "CVE-2026-4102 buffer over-read"},
                    {"version": "2.2.0", "dependencies": {}, "yanked": True, "yank_reason": "CVE-2026-4102 buffer over-read"},
                    {"version": "2.3.0", "dependencies": {}},
                    {"version": "2.3.1", "dependencies": {}},
                ],
                "metrics-exporter": [
                    {"version": "1.0.0", "dependencies": {"tls-engine": ">=2.0.0 <3.0.0"}},
                    {"version": "1.1.0", "dependencies": {"tls-engine": ">=2.0.0 <3.0.0"}},
                ],
            },
        },
    },
    {
        "id": "coordinated-pair",
        "title": "Coordinated 2-Edge Contradiction",
        "badge": "UNSAT (2-Fix)",
        "summary": "No single manifest edit works — requires a coordinated pairwise upgrade verified by PubGrub.",
        "workspace": {
            "name": "payments-svc",
            "root_version": "1.0.0",
            "ecosystem": "semver",
            "description": "Three services pin incompatible slices of schema-kit; fixing only one still leaves two in conflict, so DepProof synthesizes a verified 2-edge repair.",
            "dependencies": {
                "ledger-api": "^1.0.0",
                "fraud-engine": "^1.0.0",
                "audit-trail": "^3.0.0",
            },
            "registry": {
                "ledger-api": [
                    {"version": "1.0.0", "dependencies": {"schema-kit": "^1.0.0"}},
                    {"version": "2.0.0", "dependencies": {"schema-kit": "^3.0.0"}},
                ],
                "fraud-engine": [
                    {"version": "1.0.0", "dependencies": {"schema-kit": "^2.0.0"}},
                    {"version": "2.0.0", "dependencies": {"schema-kit": "^3.0.0"}},
                ],
                "audit-trail": [
                    {"version": "3.0.0", "dependencies": {"schema-kit": "^3.0.0"}},
                    {"version": "3.1.0", "dependencies": {"schema-kit": "^3.0.0"}},
                ],
                "schema-kit": [
                    {"version": "1.0.0", "dependencies": {}},
                    {"version": "1.2.0", "dependencies": {}},
                    {"version": "2.0.0", "dependencies": {}},
                    {"version": "3.0.0", "dependencies": {}},
                    {"version": "3.1.0", "dependencies": {}},
                ],
            },
        },
    },
    {
        "id": "fragile-audit",
        "title": "Fragile Diamond & Stale Pin Audit",
        "badge": "SAT (Audit)",
        "summary": "Resolves cleanly, but legacy-orm traps http-core at 1.x and json-schema has only 1 surviving version.",
        "workspace": {
            "name": "commerce-api",
            "root_version": "4.2.0",
            "ecosystem": "semver",
            "description": "Healthy build on the surface, but Audit uncovers a major-version bottleneck on http-core, a 1-version fragile diamond on json-schema, and Highest-vs-Lowest drift.",
            "dependencies": {
                "legacy-orm": "^1.0.0",
                "openapi-router": "^2.0.0",
                "webhook-worker": "^1.0.0",
            },
            "registry": {
                "legacy-orm": [
                    {"version": "1.0.0", "dependencies": {"http-core": "^1.0.0", "json-schema": ">=2.0.0 <=2.2.0"}},
                    {"version": "1.3.0", "dependencies": {"http-core": "^1.2.0", "json-schema": ">=2.0.0 <=2.2.0"}},
                    {"version": "2.0.0", "dependencies": {"http-core": "^3.0.0", "json-schema": "^3.0.0"}},
                ],
                "openapi-router": [
                    {"version": "2.0.0", "dependencies": {"http-core": ">=1.2.0 <4.0.0", "json-schema": ">=2.2.0 <3.0.0"}},
                    {"version": "2.3.0", "dependencies": {"http-core": ">=1.2.0 <4.0.0", "json-schema": ">=2.2.0 <3.0.0"}},
                ],
                "webhook-worker": [
                    {"version": "1.0.0", "dependencies": {"http-core": ">=1.0.0 <4.0.0", "retry-kit": ">=1.0.0 <2.0.0"}},
                    {"version": "1.4.0", "dependencies": {"http-core": ">=1.0.0 <4.0.0", "retry-kit": ">=1.0.0 <2.0.0"}},
                ],
                "http-core": [
                    {"version": "1.0.0", "dependencies": {}},
                    {"version": "1.2.0", "dependencies": {}},
                    {"version": "1.4.2", "dependencies": {}},
                    {"version": "2.0.0", "dependencies": {}},
                    {"version": "3.0.0", "dependencies": {}},
                    {"version": "3.1.0", "dependencies": {}},
                ],
                "json-schema": [
                    {"version": "2.0.0", "dependencies": {}},
                    {"version": "2.1.0", "dependencies": {}},
                    {"version": "2.2.0", "dependencies": {}},
                    {"version": "2.3.0", "dependencies": {}},
                    {"version": "3.0.0", "dependencies": {}},
                ],
                "retry-kit": [
                    {"version": "1.0.0", "dependencies": {}},
                    {"version": "1.3.0", "dependencies": {}},
                    {"version": "1.8.0", "dependencies": {}},
                ],
            },
        },
    },
    {
        "id": "cyclic-peers",
        "title": "Cyclic Mutual Peer Dependencies",
        "badge": "SAT (Cycle)",
        "summary": "Mutual plugin-host ↔ plugin-core cycle handled cleanly by PubGrub and flagged by Tarjan SCC audit.",
        "workspace": {
            "name": "extensible-cli",
            "root_version": "1.2.0",
            "ecosystem": "semver",
            "description": "plugin-host and plugin-core mutually depend on each other; PubGrub resolves cycles without looping and Audit flags the SCC.",
            "dependencies": {
                "plugin-host": "^2.0.0",
                "cli-theme": "^1.0.0",
            },
            "registry": {
                "plugin-host": [
                    {"version": "2.0.0", "dependencies": {"plugin-core": "^2.0.0"}},
                    {"version": "2.1.0", "dependencies": {"plugin-core": "^2.1.0"}},
                ],
                "plugin-core": [
                    {"version": "2.0.0", "dependencies": {"plugin-host": "^2.0.0", "cli-theme": "^1.0.0"}},
                    {"version": "2.1.0", "dependencies": {"plugin-host": "^2.0.0", "cli-theme": "^1.1.0"}},
                ],
                "cli-theme": [
                    {"version": "1.0.0", "dependencies": {}},
                    {"version": "1.1.0", "dependencies": {}},
                    {"version": "1.2.0", "dependencies": {}},
                ],
            },
        },
    },
    {
        "id": "zero-major-trap",
        "title": "SemVer ^0.x Zero-Major Trap",
        "badge": "UNSAT (^0.x)",
        "summary": "Classic Cargo/npm trap where ^0.2.0 means >=0.2.0 <0.3.0, clashing with a sibling's ^0.3.0.",
        "workspace": {
            "name": "async-worker",
            "root_version": "0.5.0",
            "ecosystem": "cargo",
            "description": "In SemVer, ^0.2.0 locks the minor version (<0.3.0). Two crates pull ^0.2.0 and ^0.3.0 of wire-codec, causing an unexpected conflict.",
            "dependencies": {
                "grpc-lite": "^0.4.0",
                "mq-stream": "^0.8.0",
            },
            "registry": {
                "grpc-lite": [
                    {"version": "0.4.0", "dependencies": {"wire-codec": "^0.2.0"}},
                    {"version": "0.4.2", "dependencies": {"wire-codec": "^0.2.1"}},
                    {"version": "0.5.0", "dependencies": {"wire-codec": "^0.3.0"}},
                ],
                "mq-stream": [
                    {"version": "0.8.0", "dependencies": {"wire-codec": "^0.3.0"}},
                    {"version": "0.8.1", "dependencies": {"wire-codec": "^0.3.1"}},
                ],
                "wire-codec": [
                    {"version": "0.2.0", "dependencies": {}},
                    {"version": "0.2.1", "dependencies": {}},
                    {"version": "0.2.4", "dependencies": {}},
                    {"version": "0.3.0", "dependencies": {}},
                    {"version": "0.3.1", "dependencies": {}},
                ],
            },
        },
    },
    {
        "id": "python-numpy-split",
        "title": "Python ML Stack (NumPy 1.x vs 2.x)",
        "badge": "UNSAT (PEP 440)",
        "summary": "Real-world PEP 440 conflict using ~=, !=, and comma ranges across scikit-vision and fast-tensor.",
        "workspace": {
            "name": "ml-pipeline",
            "root_version": "0.9.0",
            "ecosystem": "pep440",
            "description": "Models the real-world Python NumPy 2.0 ABI migration: fast-tensor requires numpy>=2.0.0,!=2.0.1 while legacy scikit-vision pins numpy~=1.26.0.",
            "dependencies": {
                "fast-tensor": ">=2.1.0,<3.0.0",
                "scikit-vision": "~=0.18.0",
                "pandas-lite": ">=2.2.0",
            },
            "registry": {
                "fast-tensor": [
                    {"version": "1.9.0", "dependencies": {"numpy": ">=1.24.0,<2.0.0"}},
                    {"version": "2.1.0", "dependencies": {"numpy": ">=2.0.0,<3.0.0,!=2.0.1"}},
                    {"version": "2.2.0", "dependencies": {"numpy": ">=2.0.0,<3.0.0,!=2.0.1"}},
                ],
                "scikit-vision": [
                    {"version": "0.18.0", "dependencies": {"numpy": "~=1.26.0", "pillow-mini": ">=10.0.0"}},
                    {"version": "0.18.2", "dependencies": {"numpy": "~=1.26.0", "pillow-mini": ">=10.0.0"}},
                    {"version": "0.19.0", "dependencies": {"numpy": ">=1.26.0,<3.0.0", "pillow-mini": ">=10.2.0"}},
                ],
                "pandas-lite": [
                    {"version": "2.2.0", "dependencies": {"numpy": ">=1.26.0,<3.0.0"}},
                    {"version": "2.2.3", "dependencies": {"numpy": ">=1.26.0,<3.0.0"}},
                ],
                "numpy": [
                    {"version": "1.26.0", "dependencies": {}},
                    {"version": "1.26.4", "dependencies": {}},
                    {"version": "2.0.0", "dependencies": {}},
                    {"version": "2.0.1", "dependencies": {}},
                    {"version": "2.1.0", "dependencies": {}},
                ],
                "pillow-mini": [
                    {"version": "10.0.0", "dependencies": {}},
                    {"version": "10.2.0", "dependencies": {}},
                    {"version": "10.4.0", "dependencies": {}},
                ],
            },
        },
    },
]


def list_presets() -> List[Dict[str, Any]]:
    return [
        {
            "id": p["id"],
            "title": p["title"],
            "badge": p["badge"],
            "summary": p["summary"],
        }
        for p in PRESETS
    ]


def get_preset(preset_id: str) -> Dict[str, Any]:
    for p in PRESETS:
        if p["id"] == preset_id:
            return p
    raise KeyError(f"Unknown preset id: '{preset_id}'")


def get_preset_workspace(preset_id: str) -> Workspace:
    return Workspace.from_dict(get_preset(preset_id)["workspace"])
