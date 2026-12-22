# DepProof

Local PubGrub CDCL dependency version solver, interactive conflict-proof visualizer, diamond-skew auditor, and empirically verified minimal-repair workbench.

## The Problem

Package managers (`pip`, `uv`, `npm`, `cargo`, `poetry`, `pub`) fail with cryptic dependency resolution errors whenever transitive constraints collide across diamond graphs, zero-major `^0.x` ranges, yanked security releases, or ABI migrations (such as NumPy 1.x → 2.x). Engineers are left manually guessing which constraint to relax, which package is silently pinning a dependency two majors behind, or what blast radius an upgrade will trigger.

**DepProof** brings a complete, zero-dependency, offline implementation of Natalie Weizenbaum's **PubGrub CDCL (Conflict-Driven Clause Learning)** version solver into an interactive local browser workbench and CLI — letting you inspect formal conflict proof DAGs, scrub step-by-step through solver decisions and backjumps, audit diamond bottlenecks, simulate what-if upgrades, and apply solver-verified minimal repairs with one click.

## Key Features

- **Authentic PubGrub CDCL Version Solver**:
  - Exact Boolean interval algebra (`VersionSet` + `Term`) over SemVer 2.0.0 and PEP 440 version specs (`^`, `~`, `~=`, `>=`, `<=`, `>`, `<`, `=`, `!=`, wildcards `1.2.x` / `1.*`, hyphen ranges `1.2.0 - 2.3.4`, comma/space intersections, and `||` unions).
  - Adjacent-version dependency range coalescing, MRV (minimum remaining values) fail-first heuristic, unit propagation, 1-UIP conflict learning, and non-chronological backjumping.
  - Supports **Highest (Newest)** and **Lowest (MVS)** selection strategies, yanked-version policy toggling, and SemVer pre-release opt-in rules.
- **Interactive Conflict Proof DAG & Formal Derivation Text**:
  - Visualizes UNSAT conflict proofs as an interactive layered SVG derivation graph (External Facts → Learned Clauses → Root Contradiction) paired with numbered, Dart `pub` / `uv`-style human-readable explanations.
  - Visualizes SAT lockfiles as an interactive dependency DAG with zoom controls and per-node inspection (incoming constraints, combined range, surviving candidate slack, and outdated badges).
- **Empirically Verified Minimal Repair Advisor**:
  - Extracts the unsatisfiable external core from the conflict proof, synthesizes single-edge relaxations/upgrades/downgrades, policy fallbacks, and coordinated 2-edge pairwise repairs, and **re-runs PubGrub on every candidate** to verify that each repair genuinely achieves `SAT`.
- **Solver Microscope (CDCL Time-Travel)**:
  - Step-by-step playback (`Play/Pause`, `Prev/Next`, scrubber slider) over every recorded `INIT`, `DECIDE`, `PROPAGATE`, `CONFLICT`, `RESOLVE`, and `BACKTRACK` event, displaying the live partial solution state and decision-level stack at each step.
- **Ecosystem Health Audit & What-If Upgrade Simulator**:
  - Detects fragile **diamond dependencies** (measuring constraint slack), **stale-pin upgrade bottlenecks**, **dependency cycles** (Tarjan SCC), yanked/pre-release selections, and **Highest vs. Lowest (MVS) lower-bound drift**.
  - Simulates upgrading, downgrading, or pinning any direct or transitive package in isolation, reporting the exact lockfile diff (`Added`, `Upgraded`, `Downgraded`, `Removed`) or newly triggered conflict proof.
- **Range Algebra Lab & Multi-Ecosystem Import/Export**:
  - Built-in SemVer/PEP 440 interval calculator (`A ∩ B`, `A ∪ B`, `A \ B`, `¬A`, subset/disjoint predicates).
  - Imports `package.json`, `package-lock.json` (v2/v3 full dependency graph), `Cargo.toml`, `pyproject.toml` (PEP 621 & Poetry), `requirements.txt`, and native workspace JSON.
  - Exports lockfiles and reports to JSON, `requirements.txt`, Cargo-style TOML, Markdown conflict/audit reports, and Graphviz DOT.
- **100% Local, Privacy-First, Zero Dependencies**:
  - Pure Python 3 standard library backend (`http.server`, `tomllib`, `json`, `unittest`) and zero-build HTML/CSS/JS frontend with Dark/Light theme support. No telemetry, no API keys, no external network calls.

## Quick Start

Requires Python 3.11+ (tested on Python 3.14). No `pip install` or build step required.

### Launch the Local Web Workbench

```bash
python3 depproof.py serve
```

Then open `http://127.0.0.1:8765` in your browser (or pass `--port 9000` / `--no-browser`).

### Use the CLI

```bash
# List the 8 built-in real-world scenarios
python3 -m depproof preset list

# Solve a scenario (exit code 0 on SAT, 2 on UNSAT with formal PubGrub proof)
python3 -m depproof solve diamond-conflict
python3 -m depproof solve cdcl-backtrack

# Compute PubGrub-verified minimal repairs
python3 -m depproof repair diamond-conflict
python3 -m depproof repair coordinated-pair

# Run full ecosystem audit (diamonds, bottlenecks, cycles, MVS drift)
python3 -m depproof audit fragile-audit

# Export a Markdown report or Graphviz DOT graph
python3 -m depproof solve diamond-conflict --format markdown
python3 -m depproof solve fragile-audit --format dot
```

You can also pass a local manifest file (`package.json`, `package-lock.json`, `Cargo.toml`, `pyproject.toml`, `requirements.txt`, or workspace `.json`) directly to `solve`, `audit`, or `repair`.

## Project Structure

```text
depproof.py                  # Convenience CLI/server launcher
depproof/
  semver.py                  # SemVer 2.0.0 / PEP 440 Version & VersionSet Boolean algebra
  models.py                  # Workspace, Term, Incompatibility, Cause & Trace data models
  solver.py                  # Authentic PubGrub CDCL solver with coalescing & trace recorder
  proof.py                   # Human-readable derivation formatter & Proof DAG builder
  repair.py                  # Unsatisfiable core extraction & verified minimal repair advisor
  audit.py                   # DAG builder, diamonds, bottlenecks, Tarjan SCC, MVS drift & simulator
  importers.py               # package.json, package-lock.json, Cargo.toml, pyproject.toml, requirements.txt
  presets.py                 # 8 curated realistic dependency scenarios
  server.py                  # Local stdlib ThreadingHTTPServer JSON API + static file server
  __main__.py                # CLI entrypoint
web/
  index.html                 # Accessible zero-build workbench UI
  styles.css                 # Responsive dark/light theme stylesheet
  app.js                     # Interactive SVG graph renderers, Microscope, Editors & Labs
tests/
  run_tests.py               # Automated test suite entrypoint (exit 0 on pass)
  test_semver.py             # Version precedence, Boolean algebra laws & constraint parser tests
  test_solver.py             # PubGrub presets, edge cases & 150-graph brute-force oracle fuzz tests
  test_proof_repair.py       # Proof DAG structure & independently verified repair tests
  test_audit_importers.py    # Audit, Tarjan SCC, simulator, importers & exporters tests
  test_server_api.py         # Live local HTTP API & CLI integration tests
```

## Test Results

Run the automated test suite with:

```bash
python3 tests/run_tests.py
```

Latest verified run (Python 3.14.8):

- **36 tests ran in 1.360s — 36 passed, 0 failed (exit code 0)**
- Highlights covered:
  - SemVer 2.0.0 precedence chain, PEP 440 pre-releases/post-releases, De Morgan & Boolean complement algebra laws, and multi-ecosystem constraint syntax.
  - **150 randomized dependency graphs** (4–6 packages, diamonds, cycles, exact pins, ranges, yanked releases, alternating Highest/Lowest strategies) cross-checked against an independent exhaustive brute-force solver oracle — **150/150 exact SAT/UNSAT agreement** and 100% independent constraint verification on every SAT solution.
  - All 8 built-in scenarios, proof DAG structural checks, independent PubGrub re-verification of single-edge and coordinated 2-edge repairs, Tarjan SCC cycle detection, upgrade simulator diffs, all 6 manifest importers, all 5 exporters, live HTTP server API endpoints, and CLI subprocess tests.

## Known Limitations

- **Offline / Local Registry Model**: By design (privacy-first, zero external network calls), DepProof does not query live npm, PyPI, or crates.io APIs. Importing a standalone `package.json`, `Cargo.toml`, `pyproject.toml`, or `requirements.txt` creates an editable local registry stub; importing a `package-lock.json` (v2/v3) extracts the real transitive package graph contained in the lockfile.
- **Single-Version-Per-Package Semantics**: Like Cargo (per semver-compatible major), pip/uv, Dart Pub, and Poetry, PubGrub resolves one version per package name. npm's nested duplicate-version hoisting (installing two majors of the same package simultaneously under separate `node_modules`) is intentionally not modeled.
- **Repair Search Horizon**: Automated repair search explores option-level fixes, all single-dependency manifest edits from the conflict core, and pairwise (2-dependency) coordinated updates. Conflicts requiring 3 or more simultaneous root manifest edits or new registry releases must be adjusted manually in the workspace editor.
- **Environment Markers & Optional Features**: PEP 508 environment markers (e.g., `python_version < "3.11"`) and Cargo optional feature flags are stripped on import rather than evaluated per target platform.

## License

MIT — see [LICENSE](LICENSE).
