/* DepProof — Client Application (Zero-Build ES6, Local-Only) */

(function () {
  "use strict";

  const state = {
    presets: [],
    workspace: null,
    analysis: null,
    options: {
      strategy: "highest",
      allow_yanked: false,
      include_prereleases: false,
      record_trace: true,
    },
    expandedPkgs: new Set(),
    zoom: 1.0,
    traceIndex: 0,
    playTimer: null,
    selectedNodeId: null,
  };

  const IMPORT_SAMPLES = {
    "package.json": JSON.stringify(
      {
        name: "dashboard-web",
        version: "2.1.0",
        dependencies: {
          react: "^18.2.0",
          "react-router": "^6.20.0",
          axios: "^1.6.0",
        },
        devDependencies: {
          vite: "^5.0.0",
        },
      },
      null,
      2
    ),
    "package-lock.json": JSON.stringify(
      {
        name: "lockfile-demo",
        version: "1.0.0",
        lockfileVersion: 3,
        packages: {
          "": {
            name: "lockfile-demo",
            version: "1.0.0",
            dependencies: { "http-kit": "^2.0.0", "auth-lib": "^1.0.0" },
          },
          "node_modules/http-kit": {
            version: "2.1.0",
            dependencies: { "url-parse": "^1.5.0" },
          },
          "node_modules/auth-lib": {
            version: "1.2.0",
            dependencies: { "url-parse": "^1.4.0" },
          },
          "node_modules/url-parse": {
            version: "1.5.10",
            dependencies: {},
          },
        },
      },
      null,
      2
    ),
    "cargo.toml": `[package]\nname = "edge-proxy"\nversion = "0.4.0"\n\n[dependencies]\ntokio = "1.36.0"\nserde = { version = "^1.0.195", features = ["derive"] }\nhyper = "^1.1.0"\n`,
    "pyproject.toml": `[project]\nname = "forecast-engine"\nversion = "0.8.0"\ndependencies = [\n  "numpy>=1.26.0,<2.0.0",\n  "pydantic~=2.6.0",\n  "httpx>=0.27.0"\n]\n`,
    "requirements.txt": `# Core API dependencies\nfastapi>=0.110.0,<1.0.0\npydantic~=2.6.0\nuvicorn==0.29.0\n`,
    json: "",
  };

  // DOM helpers
  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    const data = await res.json();
    if (!res.ok && !data.error) {
      throw new Error(`HTTP ${res.status}`);
    }
    return data;
  }

  // -------------------------------------------------------------------------
  // Initialization & Event Wiring
  // -------------------------------------------------------------------------
  async function init() {
    wireEvents();
    const data = await api("/api/presets");
    state.presets = data.presets || [];
    const sel = $("presetSelect");
    sel.innerHTML = state.presets
      .map((p) => `<option value="${esc(p.id)}">[${esc(p.badge)}] ${esc(p.title)}</option>`)
      .join("");
    if (state.presets.length > 0) {
      await loadPreset(state.presets[0].id);
    }
    evaluateRangeLab();
  }

  function wireEvents() {
    $("presetSelect").addEventListener("change", (e) => loadPreset(e.target.value));
    $("strategySelect").addEventListener("change", (e) => {
      state.options.strategy = e.target.value;
      runAnalysis();
    });
    $("allowYankedToggle").addEventListener("change", (e) => {
      state.options.allow_yanked = e.target.checked;
      runAnalysis();
    });
    $("prereleaseToggle").addEventListener("change", (e) => {
      state.options.include_prereleases = e.target.checked;
      runAnalysis();
    });

    $("resolveBtn").addEventListener("click", () => runAnalysis());

    // Visual vs JSON editor toggle
    $("modeVisualBtn").addEventListener("click", () => switchEditorMode("visual"));
    $("modeJsonBtn").addEventListener("click", () => switchEditorMode("json"));
    $("applyJsonBtn").addEventListener("click", applyRawJson);
    $("formatJsonBtn").addEventListener("click", () => {
      try {
        const parsed = JSON.parse($("workspaceJsonArea").value);
        $("workspaceJsonArea").value = JSON.stringify(parsed, null, 2);
        $("jsonErrorBox").classList.add("hidden");
      } catch (err) {
        $("jsonErrorBox").textContent = `JSON syntax error: ${err.message}`;
        $("jsonErrorBox").classList.remove("hidden");
      }
    });

    // Root metadata inputs
    $("rootNameInput").addEventListener("input", (e) => {
      if (state.workspace) state.workspace.name = e.target.value;
    });
    $("rootVerInput").addEventListener("input", (e) => {
      if (state.workspace) state.workspace.root_version = e.target.value;
    });
    $("addRootDepBtn").addEventListener("click", addRootDependency);
    $("addPkgBtn").addEventListener("click", addRegistryPackage);

    // Analysis tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => activateTab(btn.dataset.tab));
    });

    // Zoom controls
    $("zoomInBtn").addEventListener("click", () => setZoom(state.zoom + 0.15));
    $("zoomOutBtn").addEventListener("click", () => setZoom(state.zoom - 0.15));
    $("zoomResetBtn").addEventListener("click", () => setZoom(1.0));

    // Copy proof
    $("copyProofBtn").addEventListener("click", () => {
      const txt = $("proofTextPre").textContent || "";
      navigator.clipboard?.writeText(txt);
      showToast("Conflict proof copied to clipboard");
    });

    // Microscope controls
    $("traceFirstBtn").addEventListener("click", () => setTraceStep(0));
    $("tracePrevBtn").addEventListener("click", () => setTraceStep(state.traceIndex - 1));
    $("traceNextBtn").addEventListener("click", () => setTraceStep(state.traceIndex + 1));
    $("traceLastBtn").addEventListener("click", () => {
      const n = (state.analysis?.trace?.length || 1) - 1;
      setTraceStep(n);
    });
    $("tracePlayBtn").addEventListener("click", toggleTracePlay);
    $("traceSlider").addEventListener("input", (e) => {
      stopTracePlay();
      setTraceStep(Number(e.target.value));
    });

    // Simulator
    $("simPackageSelect").addEventListener("change", renderSimQuickChips);
    $("runSimBtn").addEventListener("click", runUpgradeSimulation);

    // Range Lab
    $("evalRangeBtn").addEventListener("click", evaluateRangeLab);

    // Theme
    $("themeToggleBtn").addEventListener("click", () => {
      const root = document.documentElement;
      const next = root.dataset.theme === "dark" ? "light" : "dark";
      root.dataset.theme = next;
    });

    // Import & Export modals
    $("openImportBtn").addEventListener("click", () => {
      $("importErrorBox").classList.add("hidden");
      $("importModal").classList.remove("hidden");
    });
    $("openExportBtn").addEventListener("click", async () => {
      $("exportModal").classList.remove("hidden");
      await refreshExportPreview();
    });
    $("exportFormatSelect").addEventListener("change", refreshExportPreview);
    $("copyExportBtn").addEventListener("click", () => {
      navigator.clipboard?.writeText($("exportTextArea").value || "");
      showToast("Copied export to clipboard");
    });
    $("downloadExportBtn").addEventListener("click", downloadExport);

    $("loadImportSampleBtn").addEventListener("click", () => {
      const fmt = $("importFormatSelect").value;
      $("importTextArea").value =
        fmt === "json" ? JSON.stringify(state.workspace, null, 2) : IMPORT_SAMPLES[fmt] || "";
    });
    $("importFileInput").addEventListener("change", (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const lower = file.name.toLowerCase();
      if (lower.includes("package-lock")) $("importFormatSelect").value = "package-lock.json";
      else if (lower.includes("package.json")) $("importFormatSelect").value = "package.json";
      else if (lower.includes("cargo")) $("importFormatSelect").value = "cargo.toml";
      else if (lower.includes("pyproject")) $("importFormatSelect").value = "pyproject.toml";
      else if (lower.endsWith(".txt")) $("importFormatSelect").value = "requirements.txt";
      else if (lower.endsWith(".json")) $("importFormatSelect").value = "json";
      const reader = new FileReader();
      reader.onload = () => {
        $("importTextArea").value = String(reader.result || "");
      };
      reader.readAsText(file);
    });
    $("confirmImportBtn").addEventListener("click", confirmImport);

    document.querySelectorAll(".modal-close, .modal-backdrop").forEach((el) => {
      el.addEventListener("click", () => {
        $("importModal").classList.add("hidden");
        $("exportModal").classList.add("hidden");
      });
    });
  }

  function activateTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      const active = b.dataset.tab === tabName;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
  }

  function switchEditorMode(mode) {
    const isJson = mode === "json";
    $("modeVisualBtn").classList.toggle("active", !isJson);
    $("modeJsonBtn").classList.toggle("active", isJson);
    $("visualEditorPane").classList.toggle("hidden", isJson);
    $("jsonEditorPane").classList.toggle("hidden", !isJson);
    if (isJson && state.workspace) {
      $("workspaceJsonArea").value = JSON.stringify(state.workspace, null, 2);
      $("jsonErrorBox").classList.add("hidden");
    }
  }

  function applyRawJson() {
    try {
      const parsed = JSON.parse($("workspaceJsonArea").value);
      state.workspace = parsed;
      $("jsonErrorBox").classList.add("hidden");
      renderVisualEditor();
      runAnalysis();
      showToast("Workspace JSON applied");
    } catch (err) {
      $("jsonErrorBox").textContent = `Invalid JSON: ${err.message}`;
      $("jsonErrorBox").classList.remove("hidden");
    }
  }

  // -------------------------------------------------------------------------
  // Loading Presets & Running Analysis
  // -------------------------------------------------------------------------
  async function loadPreset(presetId) {
    const data = await api(`/api/presets/${encodeURIComponent(presetId)}`);
    state.workspace = structuredClone(data.preset.workspace);
    state.expandedPkgs.clear();
    state.selectedNodeId = null;
    renderVisualEditor();
    $("workspaceJsonArea").value = JSON.stringify(state.workspace, null, 2);
    await runAnalysis();
  }

  async function runAnalysis() {
    if (!state.workspace) return;
    stopTracePlay();
    state.selectedNodeId = null;
    $("nodeInspector").classList.add("hidden");

    const data = await api("/api/analyze", {
      method: "POST",
      body: JSON.stringify({
        workspace: state.workspace,
        options: state.options,
      }),
    });

    if (!data.ok) {
      renderValidationError(data.error || "Validation error");
      return;
    }

    state.analysis = data;
    renderStatusBanner();
    renderResolutionTab();
    renderRepairsTab();
    renderMicroscopeTab();
    renderAuditTab();
    renderSimulatorForm();
  }

  function renderValidationError(msg) {
    const banner = $("statusBanner");
    banner.className = "status-banner status-unsat";
    $("statusBadge").className = "badge badge-unsat";
    $("statusBadge").textContent = "INVALID";
    $("statusTitle").textContent = msg;
    $("statsStrip").innerHTML = "";
  }

  // -------------------------------------------------------------------------
  // Visual Editor (Root Dependencies + Local Registry)
  // -------------------------------------------------------------------------
  function renderVisualEditor() {
    const ws = state.workspace;
    if (!ws) return;
    $("rootNameInput").value = ws.name || "";
    $("rootVerInput").value = ws.root_version || "1.0.0";
    $("scenarioDesc").textContent = ws.description || "";

    // Direct dependencies
    const depsWrap = $("rootDepsList");
    const entries = Object.entries(ws.dependencies || {});
    if (entries.length === 0) {
      depsWrap.innerHTML = `<div class="muted">No direct dependencies. Click "+ Add Dep" to add one.</div>`;
    } else {
      depsWrap.innerHTML = entries
        .map(
          ([pkg, spec], idx) => `
          <div class="dep-row" data-dep-idx="${idx}">
            <input type="text" class="root-dep-name" value="${esc(pkg)}" data-old-key="${esc(pkg)}" aria-label="Dependency package name" />
            <input type="text" class="root-dep-spec" value="${esc(spec)}" data-key="${esc(pkg)}" aria-label="Version constraint" />
            <button class="btn btn-xs btn-danger remove-root-dep" data-key="${esc(pkg)}" type="button" title="Remove">&times;</button>
          </div>`
        )
        .join("");

      depsWrap.querySelectorAll(".root-dep-name").forEach((inp) => {
        inp.addEventListener("change", (e) => {
          const oldKey = e.target.dataset.oldKey;
          const newKey = e.target.value.trim();
          if (!newKey || newKey === oldKey) return;
          const val = ws.dependencies[oldKey];
          delete ws.dependencies[oldKey];
          ws.dependencies[newKey] = val;
          renderVisualEditor();
        });
      });

      depsWrap.querySelectorAll(".root-dep-spec").forEach((inp) => {
        inp.addEventListener("input", (e) => {
          ws.dependencies[e.target.dataset.key] = e.target.value;
        });
        inp.addEventListener("keydown", (e) => {
          if (e.key === "Enter") runAnalysis();
        });
      });

      depsWrap.querySelectorAll(".remove-root-dep").forEach((btn) => {
        btn.addEventListener("click", () => {
          delete ws.dependencies[btn.dataset.key];
          renderVisualEditor();
          runAnalysis();
        });
      });
    }

    // Registry packages
    const regWrap = $("registryList");
    const pkgs = Object.keys(ws.registry || {}).sort();
    if (pkgs.length === 0) {
      regWrap.innerHTML = `<div class="muted">Registry is empty.</div>`;
      return;
    }

    regWrap.innerHTML = pkgs
      .map((pkg) => {
        const rels = ws.registry[pkg] || [];
        const expanded = state.expandedPkgs.has(pkg);
        const pills = rels
          .map(
            (r) =>
              `<span class="ver-pill ${r.yanked ? "yanked" : ""}" title="${esc(r.yank_reason || "")}">${esc(r.version)}</span>`
          )
          .join("");

        let bodyHtml = "";
        if (expanded) {
          const relBoxes = rels
            .map((r, rIdx) => {
              const depStr = Object.entries(r.dependencies || {})
                .map(([dk, dv]) => `${dk}: ${dv}`)
                .join(", ");
              return `
                <div class="release-box">
                  <div class="release-top">
                    <input type="text" class="release-ver-input" data-pkg="${esc(pkg)}" data-ridx="${rIdx}" value="${esc(r.version)}" aria-label="Release version" />
                    <label class="toggle-chip" style="padding:2px 6px;font-size:11px;">
                      <input type="checkbox" class="release-yank-cb" data-pkg="${esc(pkg)}" data-ridx="${rIdx}" ${r.yanked ? "checked" : ""} />
                      <span>Yanked</span>
                    </label>
                    <button class="btn btn-xs btn-danger del-rel-btn" data-pkg="${esc(pkg)}" data-ridx="${rIdx}" type="button">&times;</button>
                  </div>
                  <input type="text" class="release-deps-input mono" data-pkg="${esc(pkg)}" data-ridx="${rIdx}" value="${esc(depStr)}" placeholder="depA: ^1.0.0, depB: >=2.0.0" aria-label="Release dependencies" />
                </div>`;
            })
            .join("");

          bodyHtml = `
            <div class="reg-pkg-body">
              ${relBoxes}
              <div style="display:flex;justify-content:space-between;gap:6px;">
                <button class="btn btn-xs btn-secondary add-rel-btn" data-pkg="${esc(pkg)}" type="button">+ Add Release</button>
                <button class="btn btn-xs btn-danger del-pkg-btn" data-pkg="${esc(pkg)}" type="button">Delete Package</button>
              </div>
            </div>`;
        }

        return `
          <div class="reg-pkg">
            <div class="reg-pkg-head" data-toggle-pkg="${esc(pkg)}">
              <span class="reg-pkg-name">${expanded ? "▾" : "▸"} ${esc(pkg)}</span>
              <div class="reg-ver-pills">${pills}</div>
            </div>
            ${bodyHtml}
          </div>`;
      })
      .join("");

    // Registry event wiring
    regWrap.querySelectorAll(".reg-pkg-head").forEach((el) => {
      el.addEventListener("click", () => {
        const pkg = el.dataset.togglePkg;
        if (state.expandedPkgs.has(pkg)) state.expandedPkgs.delete(pkg);
        else state.expandedPkgs.add(pkg);
        renderVisualEditor();
      });
    });

    regWrap.querySelectorAll(".release-ver-input").forEach((inp) => {
      inp.addEventListener("change", (e) => {
        const { pkg, ridx } = e.target.dataset;
        ws.registry[pkg][Number(ridx)].version = e.target.value.trim();
        renderVisualEditor();
      });
    });

    regWrap.querySelectorAll(".release-yank-cb").forEach((cb) => {
      cb.addEventListener("change", (e) => {
        const { pkg, ridx } = e.target.dataset;
        ws.registry[pkg][Number(ridx)].yanked = e.target.checked;
        renderVisualEditor();
        runAnalysis();
      });
    });

    regWrap.querySelectorAll(".release-deps-input").forEach((inp) => {
      inp.addEventListener("change", (e) => {
        const { pkg, ridx } = e.target.dataset;
        const parsed = {};
        const raw = e.target.value.trim();
        if (raw) {
          // Split by commas only when followed by "pkg:"
          const parts = raw.split(/,(?=\s*[A-Za-z0-9@/_.-]+\s*:)/);
          for (const part of parts) {
            const idx = part.indexOf(":");
            if (idx > 0) {
              const dk = part.slice(0, idx).trim();
              const dv = part.slice(idx + 1).trim();
              if (dk && dv) parsed[dk] = dv;
            }
          }
        }
        ws.registry[pkg][Number(ridx)].dependencies = parsed;
      });
    });

    regWrap.querySelectorAll(".add-rel-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pkg = btn.dataset.pkg;
        const rels = ws.registry[pkg] || [];
        const nextVer = rels.length ? bumpMinorStr(rels[rels.length - 1].version) : "1.0.0";
        rels.push({ version: nextVer, dependencies: {} });
        ws.registry[pkg] = rels;
        renderVisualEditor();
      });
    });

    regWrap.querySelectorAll(".del-rel-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const { pkg, ridx } = btn.dataset;
        ws.registry[pkg].splice(Number(ridx), 1);
        renderVisualEditor();
        runAnalysis();
      });
    });

    regWrap.querySelectorAll(".del-pkg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        delete ws.registry[btn.dataset.pkg];
        state.expandedPkgs.delete(btn.dataset.pkg);
        renderVisualEditor();
        runAnalysis();
      });
    });
  }

  function bumpMinorStr(v) {
    const m = String(v).match(/^(\d+)\.(\d+)/);
    return m ? `${m[1]}.${Number(m[2]) + 1}.0` : "1.0.0";
  }

  function addRootDependency() {
    if (!state.workspace) return;
    let i = 1;
    let name = "new-lib";
    while (state.workspace.dependencies[name]) {
      name = `new-lib-${++i}`;
    }
    state.workspace.dependencies[name] = "^1.0.0";
    if (!state.workspace.registry[name]) {
      state.workspace.registry[name] = [{ version: "1.0.0", dependencies: {} }];
    }
    renderVisualEditor();
  }

  function addRegistryPackage() {
    if (!state.workspace) return;
    let i = 1;
    let name = "pkg-extra";
    while (state.workspace.registry[name]) {
      name = `pkg-extra-${++i}`;
    }
    state.workspace.registry[name] = [{ version: "1.0.0", dependencies: {} }];
    state.expandedPkgs.add(name);
    renderVisualEditor();
  }

  // -------------------------------------------------------------------------
  // Status Banner
  // -------------------------------------------------------------------------
  function renderStatusBanner() {
    const a = state.analysis;
    const banner = $("statusBanner");
    const badge = $("statusBadge");
    const title = $("statusTitle");
    const strip = $("statsStrip");

    if (a.sat) {
      const count = Object.keys(a.solution || {}).length;
      banner.className = "status-banner status-sat";
      badge.className = "badge badge-sat";
      badge.textContent = "SAT · RESOLVED";
      title.textContent = `${a.root_name} ${a.root_version} resolved ${count} package(s)`;
    } else {
      banner.className = "status-banner status-unsat";
      badge.className = "badge badge-unsat";
      badge.textContent = "UNSAT · CONFLICT";
      title.textContent = `Version solving failed for ${a.root_name} ${a.root_version}`;
    }

    const s = a.stats || {};
    const healthHtml =
      a.sat && a.audit
        ? `<span class="stat-pill">Health <strong>${a.audit.health_score}/100</strong></span>`
        : "";
    strip.innerHTML = `
      <span class="stat-pill">Decisions <strong>${s.decisions ?? 0}</strong></span>
      <span class="stat-pill">Propagations <strong>${s.propagations ?? 0}</strong></span>
      <span class="stat-pill">Conflicts <strong>${s.conflicts ?? 0}</strong></span>
      <span class="stat-pill">Backtracks <strong>${s.backtracks ?? 0}</strong></span>
      <span class="stat-pill">Learned <strong>${s.learned_clauses ?? 0}</strong></span>
      <span class="stat-pill">Time <strong>${s.elapsed_ms ?? 0} ms</strong></span>
      ${healthHtml}
    `;

    const rPill = $("repairCountPill");
    const rCount = (a.repairs || []).length;
    if (!a.sat && rCount > 0) {
      rPill.textContent = String(rCount);
      rPill.classList.remove("hidden");
      rPill.classList.add("pill-alert");
    } else {
      rPill.classList.add("hidden");
    }
    $("traceCountPill").textContent = String((a.trace || []).length);
  }

  // -------------------------------------------------------------------------
  // Tab 1: Resolution DAG & Conflict Proof SVG Renderers
  // -------------------------------------------------------------------------
  function setZoom(z) {
    state.zoom = Math.max(0.55, Math.min(1.8, z));
    $("zoomResetBtn").textContent = `${Math.round(state.zoom * 100)}%`;
    renderResolutionGraphOnly();
  }

  function renderResolutionTab() {
    const a = state.analysis;
    if (!a) return;

    renderResolutionGraphOnly();

    if (a.sat) {
      $("proofTextCard").classList.add("hidden");
      $("lockfileCard").classList.remove("hidden");
      renderLockfileTable();
    } else {
      $("lockfileCard").classList.add("hidden");
      if (a.proof) {
        $("proofTextCard").classList.remove("hidden");
        $("proofTextPre").textContent = a.proof.text || "";
      } else {
        $("proofTextCard").classList.add("hidden");
      }
    }
  }

  function renderResolutionGraphOnly() {
    const a = state.analysis;
    if (!a) return;
    if (a.sat && a.graph) {
      $("graphLegend").innerHTML = `
        <span class="legend-item"><i class="legend-dot" style="background:#4f8cff"></i>Root</span>
        <span class="legend-item"><i class="legend-dot" style="background:#22c55e"></i>Direct Dep</span>
        <span class="legend-item"><i class="legend-dot" style="background:#a855f7"></i>Transitive Dep</span>
        <span class="legend-item"><i class="legend-dot" style="background:#f59e0b"></i>Outdated / Tight Diamond</span>
      `;
      renderSatDagSvg(a.graph);
    } else if (!a.sat && a.proof) {
      $("graphLegend").innerHTML = `
        <span class="legend-item"><i class="legend-dot" style="background:#4f8cff"></i>External Fact (Manifest / Registry)</span>
        <span class="legend-item"><i class="legend-dot" style="background:#a855f7"></i>Derived CDCL Clause</span>
        <span class="legend-item"><i class="legend-dot" style="background:#f43f5e"></i>Root Contradiction</span>
      `;
      renderProofDagSvg(a.proof);
    } else {
      $("mainSvg").innerHTML = "";
    }
  }

  function truncate(s, maxLen) {
    return s.length > maxLen ? s.slice(0, maxLen - 1) + "…" : s;
  }

  function renderSatDagSvg(graph) {
    const svg = $("mainSvg");
    const nodes = graph.nodes || [];
    const edges = graph.edges || [];
    if (!nodes.length) {
      svg.innerHTML = "";
      return;
    }

    // Group nodes by depth column (left -> right DAG)
    const layers = new Map();
    for (const n of nodes) {
      if (!layers.has(n.depth)) layers.set(n.depth, []);
      layers.get(n.depth).push(n);
    }

    const colW = 240;
    const rowH = 92;
    const nodeW = 178;
    const nodeH = 56;
    const padX = 36;
    const padY = 34;

    const maxCols = Math.max(...layers.keys()) + 1;
    const maxRows = Math.max(...[...layers.values()].map((arr) => arr.length));
    const width = Math.max(660, padX * 2 + (maxCols - 1) * colW + nodeW);
    const height = Math.max(300, padY * 2 + (maxRows - 1) * rowH + nodeH);

    const pos = new Map();
    for (const [d, arr] of layers.entries()) {
      const colHeight = (arr.length - 1) * rowH + nodeH;
      const startY = (height - colHeight) / 2;
      arr.forEach((n, i) => {
        pos.set(n.id, { x: padX + d * colW, y: startY + i * rowH });
      });
    }

    const edgeSvg = edges
      .map((e) => {
        const p1 = pos.get(e.from);
        const p2 = pos.get(e.to);
        if (!p1 || !p2) return "";
        const isBack = p2.x <= p1.x;
        let pathD;
        let lx, ly;
        if (!isBack) {
          const x1 = p1.x + nodeW;
          const y1 = p1.y + nodeH / 2;
          const x2 = p2.x;
          const y2 = p2.y + nodeH / 2;
          const cx = (x1 + x2) / 2;
          pathD = `M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}`;
          lx = cx;
          ly = (y1 + y2) / 2 - 5;
        } else {
          // Cycle back-edge arches underneath
          const x1 = p1.x + nodeW / 2;
          const y1 = p1.y + nodeH;
          const x2 = p2.x + nodeW / 2;
          const y2 = p2.y + nodeH;
          const archY = Math.max(y1, y2) + 34;
          pathD = `M ${x1} ${y1} C ${x1} ${archY}, ${x2} ${archY}, ${x2} ${y2}`;
          lx = (x1 + x2) / 2;
          ly = archY - 6;
        }
        return `
          <g>
            <path d="${pathD}" fill="none" stroke="${isBack ? "var(--warn)" : "var(--svg-edge)"}" stroke-width="1.6" ${isBack ? 'stroke-dasharray="5 3"' : ""} marker-end="url(#arrowHead)" />
            <text x="${lx}" y="${ly}" text-anchor="middle" fill="var(--text-muted)" font-size="10.5" font-family="ui-monospace, monospace">${esc(truncate(e.spec, 18))}</text>
          </g>`;
      })
      .join("");

    const nodeSvg = nodes
      .map((n) => {
        const p = pos.get(n.id);
        let stroke = "var(--purple)";
        let fill = "var(--svg-trans-fill)";
        if (n.is_root) {
          stroke = "var(--accent)";
          fill = "var(--svg-root-fill)";
        } else if (n.yanked) {
          stroke = "var(--unsat)";
          fill = "var(--svg-fail-fill)";
        } else if (n.outdated || (n.incoming.length >= 2 && n.slack_count <= 1)) {
          stroke = "var(--warn)";
          fill = "var(--svg-warn-fill)";
        } else if (n.direct) {
          stroke = "var(--sat)";
          fill = "var(--svg-direct-fill)";
        }
        const selected = state.selectedNodeId === n.id ? "selected" : "";
        const subLine = n.is_root
          ? `root · ${n.version}`
          : `${n.version}${n.outdated ? ` (latest ${n.latest_version})` : ""}`;
        return `
          <g class="graph-node ${selected}" data-sat-node="${esc(n.id)}" transform="translate(${p.x}, ${p.y})">
            <rect width="${nodeW}" height="${nodeH}" rx="9" fill="${fill}" stroke="${stroke}" stroke-width="1.6" />
            <text x="12" y="23" fill="var(--text)" font-size="12.5" font-weight="700" font-family="ui-monospace, monospace">${esc(truncate(n.id, 20))}</text>
            <text x="12" y="42" fill="var(--text-muted)" font-size="11" font-family="ui-monospace, monospace">${esc(truncate(subLine, 24))}</text>
          </g>`;
      })
      .join("");

    svg.setAttribute("width", String(Math.round(width * state.zoom)));
    svg.setAttribute("height", String(Math.round(height * state.zoom)));
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = `
      <defs>
        <marker id="arrowHead" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#64789c" />
        </marker>
      </defs>
      ${edgeSvg}
      ${nodeSvg}
    `;

    svg.querySelectorAll("[data-sat-node]").forEach((el) => {
      el.addEventListener("click", () => {
        const id = el.dataset.satNode;
        state.selectedNodeId = id;
        const node = nodes.find((x) => x.id === id);
        if (node) showSatInspector(node);
        renderSatDagSvg(graph);
      });
    });
  }

  function showSatInspector(node) {
    const box = $("nodeInspector");
    box.classList.remove("hidden");
    const incHtml =
      node.incoming.length === 0
        ? `<span class="muted">Root target</span>`
        : node.incoming
            .map((e) => `<span class="stat-pill">${esc(e.from)} → <strong>${esc(e.spec)}</strong></span>`)
            .join(" ");
    box.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <div class="mono"><strong>${esc(node.id)} @ ${esc(node.version)}</strong> ${node.outdated ? `<span class="badge badge-warn">Latest: ${esc(node.latest_version)}</span>` : `<span class="badge badge-sat">Up to date</span>`}</div>
        ${!node.is_root ? `<span class="muted">Combined: <code class="mono">${esc(node.combined_constraint)}</code> · Slack: <strong>${node.slack_count}</strong> matching version(s)</span>` : ""}
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
        <span class="muted">Required by:</span> ${incHtml}
      </div>
    `;
  }

  function renderProofDagSvg(proof) {
    const svg = $("mainSvg");
    const nodes = proof.nodes || [];
    const edges = proof.edges || [];
    if (!nodes.length) {
      svg.innerHTML = "";
      return;
    }

    // Layered top-to-bottom: external facts (depth 0) at top -> root contradiction (max_depth) at bottom
    const layers = new Map();
    for (const n of nodes) {
      if (!layers.has(n.depth)) layers.set(n.depth, []);
      layers.get(n.depth).push(n);
    }

    const nodeW = 246;
    const nodeH = 62;
    const gapX = 26;
    const gapY = 54;
    const padX = 28;
    const padY = 26;

    const maxCols = Math.max(...[...layers.values()].map((a) => a.length));
    const maxDepth = Math.max(...layers.keys());
    const width = Math.max(700, padX * 2 + maxCols * nodeW + (maxCols - 1) * gapX);
    const height = Math.max(320, padY * 2 + (maxDepth + 1) * nodeH + maxDepth * gapY);

    const pos = new Map();
    for (const [d, arr] of layers.entries()) {
      const rowW = arr.length * nodeW + (arr.length - 1) * gapX;
      const startX = (width - rowW) / 2;
      const y = padY + d * (nodeH + gapY);
      arr.forEach((n, i) => {
        pos.set(n.id, { x: startX + i * (nodeW + gapX), y });
      });
    }

    const edgeSvg = edges
      .map((e) => {
        const p1 = pos.get(e.from);
        const p2 = pos.get(e.to);
        if (!p1 || !p2) return "";
        const x1 = p1.x + nodeW / 2;
        const y1 = p1.y + nodeH;
        const x2 = p2.x + nodeW / 2;
        const y2 = p2.y;
        const cy = (y1 + y2) / 2;
        return `
          <g>
            <path d="M ${x1} ${y1} C ${x1} ${cy}, ${x2} ${cy}, ${x2} ${y2}" fill="none" stroke="var(--svg-edge)" stroke-width="1.6" marker-end="url(#proofArrow)" />
            ${e.resolved_on ? `<text x="${(x1 + x2) / 2}" y="${cy - 3}" text-anchor="middle" fill="var(--text-muted)" font-size="10" font-family="ui-monospace, monospace">resolve ${esc(e.resolved_on)}</text>` : ""}
          </g>`;
      })
      .join("");

    const nodeSvg = nodes
      .map((n) => {
        const p = pos.get(n.id);
        let stroke = "var(--accent)";
        let fill = "var(--svg-root-fill)";
        let tag = n.cause_kind.toUpperCase();
        if (n.type === "derived") {
          stroke = "var(--purple)";
          fill = "var(--svg-trans-fill)";
          tag = `DERIVED #${n.id}`;
        } else if (n.type === "failure") {
          stroke = "var(--unsat)";
          fill = "var(--svg-fail-fill)";
          tag = `CONTRADICTION #${n.id}`;
        } else {
          tag = `FACT #${n.id} · ${n.cause_kind.toUpperCase()}`;
        }
        const selected = state.selectedNodeId === n.id ? "selected" : "";
        return `
          <g class="graph-node ${selected}" data-proof-node="${n.id}" transform="translate(${p.x}, ${p.y})">
            <rect width="${nodeW}" height="${nodeH}" rx="9" fill="${fill}" stroke="${stroke}" stroke-width="1.7" />
            <text x="11" y="20" fill="${stroke}" font-size="10" font-weight="700" font-family="ui-monospace, monospace">${esc(truncate(tag, 34))}</text>
            <text x="11" y="40" fill="var(--text)" font-size="11.5" font-family="ui-monospace, monospace">${esc(truncate(n.label, 33))}</text>
            <text x="11" y="54" fill="var(--text-muted)" font-size="10">${esc(truncate(n.summary, 38))}</text>
          </g>`;
      })
      .join("");

    svg.setAttribute("width", String(Math.round(width * state.zoom)));
    svg.setAttribute("height", String(Math.round(height * state.zoom)));
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = `
      <defs>
        <marker id="proofArrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="#7c8fb0" />
        </marker>
      </defs>
      ${edgeSvg}
      ${nodeSvg}
    `;

    svg.querySelectorAll("[data-proof-node]").forEach((el) => {
      el.addEventListener("click", () => {
        const id = Number(el.dataset.proofNode);
        state.selectedNodeId = id;
        const node = nodes.find((x) => x.id === id);
        if (node) showProofInspector(node);
        renderProofDagSvg(proof);
      });
    });
  }

  function showProofInspector(node) {
    const box = $("nodeInspector");
    box.classList.remove("hidden");
    const termsHtml = (node.terms || [])
      .map(
        (t) =>
          `<span class="badge ${t.positive ? "badge-info" : "badge-warn"} mono">${esc(t.text)}</span>`
      )
      .join(" ");
    box.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <strong>Clause #${node.id} (${esc(node.cause_kind)})</strong>
        <span class="muted">Proof Depth: ${node.depth}</span>
      </div>
      <div>${esc(node.label)}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
        <span class="muted">Incompatibility Terms:</span> ${termsHtml || '<span class="mono">∅</span>'}
      </div>
    `;
  }

  function renderLockfileTable() {
    const graph = state.analysis?.graph;
    if (!graph) return;
    const rows = (graph.nodes || []).filter((n) => !n.is_root);
    $("lockfileSummary").textContent = `${rows.length} package(s) locked`;
    $("lockfileTableBody").innerHTML = rows
      .map(
        (n) => `
        <tr>
          <td class="mono"><strong>${esc(n.id)}</strong></td>
          <td class="mono">${esc(n.version)} ${n.yanked ? '<span class="badge badge-unsat">YANKED</span>' : ""}</td>
          <td class="mono">${esc(n.latest_version)} ${n.major_behind ? '<span class="badge badge-warn">Major behind</span>' : n.outdated ? '<span class="badge badge-info">Behind</span>' : '<span class="badge badge-sat">Latest</span>'}</td>
          <td>${n.direct ? '<span class="badge badge-sat">Direct</span>' : '<span class="badge">Transitive</span>'}</td>
          <td class="mono">${esc(n.combined_constraint)}</td>
          <td class="mono">${n.slack_count} ver(s)</td>
        </tr>`
      )
      .join("");
  }

  // -------------------------------------------------------------------------
  // Tab 2: Verified Repairs
  // -------------------------------------------------------------------------
  function renderRepairsTab() {
    const wrap = $("repairsContainer");
    const a = state.analysis;
    if (!a) return;

    if (a.sat) {
      wrap.innerHTML = `
        <div class="card">
          <h3>No Conflicts Detected</h3>
          <p class="muted">This workspace already resolves cleanly (SAT). Use the <strong>Ecosystem Audit</strong> tab to inspect stale bottlenecks and fragile diamonds, or test upgrades in the <strong>Upgrade Simulator</strong>.</p>
        </div>`;
      return;
    }

    const repairs = a.repairs || [];
    if (!repairs.length) {
      wrap.innerHTML = `
        <div class="card">
          <h3>No Automated Single/Pairwise Manifest Repair Found</h3>
          <p class="muted">The conflict may involve a missing registry package or require a 3+ package coordinated change. Inspect the Conflict Proof Tree to identify missing releases or edit the registry directly.</p>
        </div>`;
      return;
    }

    wrap.innerHTML = repairs
      .map((r, idx) => {
        const changesHtml = r.changes
          .map(
            (c) => `
            <span class="diff-chip">
              <strong>${esc(c.package)}</strong>:
              <span class="diff-old">${esc(c.old_value)}</span> →
              <span class="diff-new">${esc(c.new_value)}</span>
            </span>`
          )
          .join("");

        const previewEntries = Object.entries(r.verified_solution || {})
          .map(([k, v]) => `<span class="stat-pill">${esc(k)} <strong>${esc(v)}</strong></span>`)
          .join(" ");

        return `
          <div class="card repair-card">
            <div class="repair-head">
              <div>
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                  <span class="badge badge-sat">VERIFIED #${idx + 1}</span>
                  <strong>${esc(r.title)}</strong>
                  <span class="muted mono">disruption=${r.disruption_score}</span>
                </div>
                <p class="muted" style="margin:6px 0 0;">${esc(r.rationale)}</p>
              </div>
              <button class="btn btn-primary apply-repair-btn" data-ridx="${idx}" type="button">Apply Repair &amp; Re-Solve</button>
            </div>
            <div class="diff-chips">${changesHtml}</div>
            <div>
              <div class="muted" style="margin-bottom:5px;">PubGrub-Verified Resulting Lockfile:</div>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">${previewEntries}</div>
            </div>
          </div>`;
      })
      .join("");

    wrap.querySelectorAll(".apply-repair-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const repair = repairs[Number(btn.dataset.ridx)];
        applyRepair(repair);
      });
    });
  }

  function applyRepair(repair) {
    for (const ch of repair.changes) {
      if (ch.target === "root_dep") {
        state.workspace.dependencies[ch.package] = ch.new_value;
      } else if (ch.target === "option") {
        if (ch.change_kind === "allow_yanked") {
          state.options.allow_yanked = true;
          $("allowYankedToggle").checked = true;
        } else if (ch.change_kind === "include_prereleases") {
          state.options.include_prereleases = true;
          $("prereleaseToggle").checked = true;
        }
      }
    }
    renderVisualEditor();
    $("workspaceJsonArea").value = JSON.stringify(state.workspace, null, 2);
    activateTab("resolution");
    runAnalysis();
    showToast(`Applied repair: ${repair.title}`);
  }

  // -------------------------------------------------------------------------
  // Tab 3: Solver Microscope (CDCL Time-Travel)
  // -------------------------------------------------------------------------
  function renderMicroscopeTab() {
    const trace = state.analysis?.trace || [];
    const slider = $("traceSlider");
    slider.max = String(Math.max(0, trace.length - 1));
    state.traceIndex = Math.max(0, trace.length - 1);
    slider.value = String(state.traceIndex);

    const tl = $("traceTimeline");
    tl.innerHTML = trace
      .map(
        (ev, idx) => `
        <div class="timeline-item" data-tidx="${idx}">
          <span class="mono muted" style="min-width:26px;">#${ev.step}</span>
          <span class="badge ${traceBadgeClass(ev.kind)}">${esc(ev.kind.toUpperCase())}</span>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(ev.message)}</span>
        </div>`
      )
      .join("");

    tl.querySelectorAll(".timeline-item").forEach((el) => {
      el.addEventListener("click", () => {
        stopTracePlay();
        setTraceStep(Number(el.dataset.tidx));
      });
    });

    setTraceStep(state.traceIndex);
  }

  function traceBadgeClass(kind) {
    if (kind === "solved") return "badge-sat";
    if (kind === "conflict" || kind === "unsat") return "badge-unsat";
    if (kind === "backtrack" || kind === "resolve") return "badge-purple";
    if (kind === "decide") return "badge-info";
    return "";
  }

  function setTraceStep(idx) {
    const trace = state.analysis?.trace || [];
    if (!trace.length) {
      $("traceStepLabel").textContent = "Step 0 / 0";
      $("activeTraceBanner").innerHTML = `<span class="muted">No trace recorded.</span>`;
      $("partialSolutionBody").innerHTML = "";
      return;
    }
    const clamped = Math.max(0, Math.min(trace.length - 1, idx));
    state.traceIndex = clamped;
    $("traceSlider").value = String(clamped);
    $("traceStepLabel").textContent = `Step ${clamped + 1} / ${trace.length}`;

    const ev = trace[clamped];
    $("activeTraceBanner").innerHTML = `
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <span class="badge ${traceBadgeClass(ev.kind)}">${esc(ev.kind.toUpperCase())}</span>
        <strong>${esc(ev.message)}</strong>
      </div>
      <span class="stat-pill">Decision Level <strong>${ev.decision_level}</strong></span>
    `;

    const ps = ev.partial_solution || {};
    $("partialSolutionBody").innerHTML = Object.entries(ps)
      .map(
        ([pkg, info]) => `
        <tr>
          <td class="mono"><strong>${esc(pkg)}</strong></td>
          <td class="mono">${esc(info.term)}</td>
          <td class="mono">${info.decided ? `<span class="badge badge-sat">=${esc(info.decided)}</span>` : '<span class="muted">undecided</span>'}</td>
        </tr>`
      )
      .join("");

    const items = $("traceTimeline").querySelectorAll(".timeline-item");
    items.forEach((el, i) => {
      el.classList.toggle("active", i === clamped);
    });
    if (items[clamped]) {
      items[clamped].scrollIntoView({ block: "nearest" });
    }
  }

  function toggleTracePlay() {
    if (state.playTimer) {
      stopTracePlay();
      return;
    }
    const trace = state.analysis?.trace || [];
    if (!trace.length) return;
    if (state.traceIndex >= trace.length - 1) setTraceStep(0);
    $("tracePlayBtn").textContent = "Pause";
    state.playTimer = setInterval(() => {
      if (state.traceIndex >= trace.length - 1) {
        stopTracePlay();
      } else {
        setTraceStep(state.traceIndex + 1);
      }
    }, 650);
  }

  function stopTracePlay() {
    if (state.playTimer) {
      clearInterval(state.playTimer);
      state.playTimer = null;
      $("tracePlayBtn").textContent = "Play";
    }
  }

  // -------------------------------------------------------------------------
  // Tab 4: Ecosystem Audit
  // -------------------------------------------------------------------------
  function renderAuditTab() {
    const wrap = $("auditContainer");
    const audit = state.analysis?.audit;
    if (!audit || !audit.sat) {
      wrap.innerHTML = `
        <div class="card">
          <h3>Ecosystem Audit Unavailable (UNSAT)</h3>
          <p class="muted">${esc(audit?.summary || "Resolve conflicts first to audit diamonds, bottlenecks, cycles, and MVS drift.")}</p>
        </div>`;
      return;
    }

    const scoreColor =
      audit.health_score >= 80 ? "var(--sat)" : audit.health_score >= 55 ? "var(--warn)" : "var(--unsat)";

    const diamondsHtml = audit.diamonds.length
      ? audit.diamonds
          .map(
            (d) => `
            <div class="card">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                <strong class="mono">${esc(d.package)} @ ${esc(d.chosen_version)}</strong>
                <span class="badge ${d.severity === "high" ? "badge-unsat" : d.severity === "medium" ? "badge-warn" : "badge-sat"}">
                  ${d.severity === "high" ? "FRAGILE (1 ver)" : `${d.slack_count} ver(s) slack`}
                </span>
              </div>
              <div class="muted" style="margin:6px 0;">Combined: <code class="mono">${esc(d.combined_constraint)}</code></div>
              <div style="display:flex;gap:5px;flex-wrap:wrap;">
                ${d.requirers.map((r) => `<span class="stat-pill">${esc(r.from)} → <strong>${esc(r.spec)}</strong></span>`).join("")}
              </div>
            </div>`
          )
          .join("")
      : `<div class="card muted">No diamond dependencies detected.</div>`;

    const bottlenecksHtml = audit.bottlenecks.length
      ? audit.bottlenecks
          .map(
            (b) => `
            <div class="card">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
                <span class="mono"><strong>${esc(b.package)}</strong> locked at <strong>${esc(b.chosen_version)}</strong> → latest <strong>${esc(b.latest_version)}</strong></span>
                <button class="btn btn-xs btn-secondary sim-shortcut-btn" data-pkg="${esc(b.package)}" data-spec="^${esc(b.latest_version)}" type="button">Simulate ^${esc(b.latest_version)}</button>
              </div>
              <div style="margin-top:6px;display:flex;gap:5px;flex-wrap:wrap;align-items:center;">
                <span class="muted">Blocked by:</span>
                ${b.blockers.map((bl) => `<span class="badge badge-warn mono">${esc(bl.from)} (${esc(bl.spec)})</span>`).join("")}
              </div>
            </div>`
          )
          .join("")
      : `<div class="card muted">All resolved packages are at their latest available non-yanked versions.</div>`;

    const cyclesHtml = audit.cycles.length
      ? audit.cycles
          .map((c) => `<span class="badge badge-warn mono">${c.map(esc).join(" ↔ ")}</span>`)
          .join(" ")
      : `<span class="muted">None detected (acyclic DAG).</span>`;

    const driftHtml = audit.strategy_drift.length
      ? `<div class="table-wrap"><table class="data-table">
           <thead><tr><th>Package</th><th>Highest (Newest)</th><th>Lowest (MVS)</th><th>Risk</th></tr></thead>
           <tbody>
             ${audit.strategy_drift
               .map(
                 (d) => `
                 <tr>
                   <td class="mono"><strong>${esc(d.package)}</strong></td>
                   <td class="mono">${esc(d.highest_version)}</td>
                   <td class="mono">${esc(d.lowest_version)}</td>
                   <td>${d.major_gap ? '<span class="badge badge-unsat">Major drift</span>' : '<span class="badge badge-info">Minor/Patch drift</span>'}</td>
                 </tr>`
               )
               .join("")}
           </tbody>
         </table></div>`
      : `<div class="muted">Highest and Lowest strategies produce the exact same lockfile.</div>`;

    wrap.innerHTML = `
      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <h3>Ecosystem Health Score: ${audit.health_score} / 100</h3>
          <span class="muted">${esc(audit.summary)}</span>
        </div>
        <div class="score-bar-track"><div class="score-bar-fill" style="width:${audit.health_score}%;background:${scoreColor};"></div></div>
      </div>

      <div class="card">
        <h3>Dependency Cycles (Tarjan SCC)</h3>
        <div>${cyclesHtml}</div>
      </div>

      <div>
        <h3 style="margin:4px 0 8px;font-size:13.5px;">Diamond Dependencies (${audit.diamonds.length})</h3>
        <div class="audit-grid">${diamondsHtml}</div>
      </div>

      <div>
        <h3 style="margin:4px 0 8px;font-size:13.5px;">Stale-Pin &amp; Upgrade Bottlenecks (${audit.bottlenecks.length})</h3>
        <div class="stack">${bottlenecksHtml}</div>
      </div>

      <div class="card">
        <h3>Highest vs. Lowest (MVS) Lower-Bound Drift</h3>
        <p class="hint">Compares newest-first against minimal-version selection to reveal untested lower bounds.</p>
        ${driftHtml}
      </div>
    `;

    wrap.querySelectorAll(".sim-shortcut-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("simPackageSelect").value = btn.dataset.pkg;
        $("simConstraintInput").value = btn.dataset.spec;
        renderSimQuickChips();
        activateTab("simulator");
        runUpgradeSimulation();
      });
    });
  }

  // -------------------------------------------------------------------------
  // Tab 5: Upgrade Simulator
  // -------------------------------------------------------------------------
  function renderSimulatorForm() {
    const ws = state.workspace;
    if (!ws) return;
    const pkgs = Array.from(
      new Set([...Object.keys(ws.dependencies || {}), ...Object.keys(ws.registry || {})])
    ).sort();
    const sel = $("simPackageSelect");
    const prev = sel.value;
    sel.innerHTML = pkgs.map((p) => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
    if (prev && pkgs.includes(prev)) sel.value = prev;
    renderSimQuickChips();
    $("simResultContainer").innerHTML = "";
  }

  function renderSimQuickChips() {
    const pkg = $("simPackageSelect").value;
    const rels = state.workspace?.registry?.[pkg] || [];
    const wrap = $("simQuickVersions");
    if (!rels.length) {
      wrap.innerHTML = "";
      return;
    }
    const chips = rels.map(
      (r) =>
        `<button class="quick-chip" data-spec="^${esc(r.version)}" type="button">^${esc(r.version)}${r.yanked ? " (yanked)" : ""}</button>`
    );
    const latest = rels[rels.length - 1];
    if (latest) {
      chips.push(`<button class="quick-chip" data-spec="=${esc(latest.version)}" type="button">=${esc(latest.version)}</button>`);
    }
    wrap.innerHTML = `<span class="muted" style="align-self:center;">Quick pick:</span> ${chips.join("")}`;
    wrap.querySelectorAll(".quick-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("simConstraintInput").value = btn.dataset.spec;
        runUpgradeSimulation();
      });
    });
    if (!$("simConstraintInput").value && latest) {
      $("simConstraintInput").value = `^${latest.version}`;
    }
  }

  async function runUpgradeSimulation() {
    const pkg = $("simPackageSelect").value;
    const target = $("simConstraintInput").value.trim() || "*";
    const data = await api("/api/simulate", {
      method: "POST",
      body: JSON.stringify({
        workspace: state.workspace,
        package: pkg,
        target_constraint: target,
        options: state.options,
      }),
    });

    const wrap = $("simResultContainer");
    if (!data.ok) {
      wrap.innerHTML = `<div class="inline-error">${esc(data.error)}</div>`;
      return;
    }

    const sim = data.simulation;
    if (!sim.sat) {
      wrap.innerHTML = `
        <div class="card" style="border-left:4px solid var(--unsat);">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;">
            <span class="badge badge-unsat">BREAKING CHANGE · UNSAT</span>
            <strong class="mono">${esc(sim.package)}: ${esc(sim.old_spec)} → ${esc(sim.new_spec)}</strong>
          </div>
          ${sim.proof ? `<pre class="proof-pre">${esc(sim.proof.text)}</pre>` : `<div class="inline-error">${esc(sim.error || "Unsatisfiable")}</div>`}
        </div>`;
      return;
    }

    const c = sim.diff_counts || {};
    const rows = (sim.diff || [])
      .map((d) => {
        const badgeCls =
          d.status === "upgraded"
            ? "badge-sat"
            : d.status === "downgraded"
            ? "badge-warn"
            : d.status === "added"
            ? "badge-info"
            : d.status === "removed"
            ? "badge-unsat"
            : "";
        return `
          <tr>
            <td class="mono"><strong>${esc(d.package)}</strong></td>
            <td class="mono">${esc(d.old_version)}</td>
            <td class="mono">${esc(d.new_version)}</td>
            <td><span class="badge ${badgeCls}">${esc(d.status.toUpperCase())}</span></td>
          </tr>`;
      })
      .join("");

    wrap.innerHTML = `
      <div class="card" style="border-left:4px solid var(--sat);">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:10px;">
          <div>
            <span class="badge badge-sat">COMPATIBLE · SAT</span>
            <strong class="mono" style="margin-left:6px;">${esc(sim.package)}: ${esc(sim.old_spec)} → ${esc(sim.new_spec)}</strong>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <span class="stat-pill">Upgraded <strong>${c.upgraded || 0}</strong></span>
            <span class="stat-pill">Downgraded <strong>${c.downgraded || 0}</strong></span>
            <span class="stat-pill">Added <strong>${c.added || 0}</strong></span>
            <span class="stat-pill">Removed <strong>${c.removed || 0}</strong></span>
          </div>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Package</th><th>Baseline</th><th>Simulated</th><th>Change</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>`;
  }

  // -------------------------------------------------------------------------
  // Tab 6: Range Algebra Lab
  // -------------------------------------------------------------------------
  async function evaluateRangeLab() {
    const expr_a = $("rangeAInput").value;
    const expr_b = $("rangeBInput").value;
    const versions = $("rangeVersionsInput")
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const wrap = $("rangeResultsContainer");
    const data = await api("/api/range", {
      method: "POST",
      body: JSON.stringify({
        expr_a,
        expr_b,
        versions,
        include_prereleases: state.options.include_prereleases,
      }),
    });

    if (!data.ok) {
      wrap.innerHTML = `<div class="inline-error">${esc(data.error)}</div>`;
      return;
    }

    wrap.innerHTML = `
      <div class="card">
        <div class="table-wrap">
          <table class="data-table">
            <tbody>
              <tr><th>Canonical A</th><td class="mono">${esc(data.a)}</td></tr>
              <tr><th>Canonical B</th><td class="mono">${esc(data.b)}</td></tr>
              <tr><th>Intersection (A ∩ B)</th><td class="mono"><strong>${esc(data.intersection)}</strong> ${data.disjoint ? '<span class="badge badge-unsat">DISJOINT</span>' : '<span class="badge badge-sat">COMPATIBLE</span>'}</td></tr>
              <tr><th>Union (A ∪ B)</th><td class="mono">${esc(data.union)}</td></tr>
              <tr><th>Difference (A \\ B)</th><td class="mono">${esc(data.difference_a_minus_b)}</td></tr>
              <tr><th>Difference (B \\ A)</th><td class="mono">${esc(data.difference_b_minus_a)}</td></tr>
              <tr><th>Complement (¬A)</th><td class="mono">${esc(data.complement_a)}</td></tr>
              <tr><th>Predicates</th><td><span class="stat-pill">A ⊆ B: <strong>${data.a_subset_b}</strong></span> <span class="stat-pill">B ⊆ A: <strong>${data.b_subset_a}</strong></span> <span class="stat-pill">Disjoint: <strong>${data.disjoint}</strong></span></td></tr>
            </tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <h3>Candidate Version Evaluation</h3>
        <div style="display:flex;flex-direction:column;gap:8px;">
          <div><span class="muted">Matches A:</span> ${renderVerPills(data.matches_a)}</div>
          <div><span class="muted">Matches B:</span> ${renderVerPills(data.matches_b)}</div>
          <div><span class="muted">Matches A ∩ B:</span> ${renderVerPills(data.matches_intersection)}</div>
        </div>
      </div>
    `;
  }

  function renderVerPills(list) {
    if (!list || !list.length) return `<span class="muted mono">∅ (none)</span>`;
    return list.map((v) => `<span class="ver-pill">${esc(v)}</span>`).join(" ");
  }

  // -------------------------------------------------------------------------
  // Import & Export Modals
  // -------------------------------------------------------------------------
  async function confirmImport() {
    const format = $("importFormatSelect").value;
    const content = $("importTextArea").value;
    const data = await api("/api/import", {
      method: "POST",
      body: JSON.stringify({ format, content }),
    });
    if (!data.ok) {
      $("importErrorBox").textContent = data.error || "Import failed";
      $("importErrorBox").classList.remove("hidden");
      return;
    }
    state.workspace = data.workspace;
    state.expandedPkgs.clear();
    $("importModal").classList.add("hidden");
    renderVisualEditor();
    $("workspaceJsonArea").value = JSON.stringify(state.workspace, null, 2);
    await runAnalysis();
    showToast(`Imported ${format} workspace`);
  }

  async function refreshExportPreview() {
    if (!state.workspace) return;
    const format = $("exportFormatSelect").value;
    const data = await api("/api/export", {
      method: "POST",
      body: JSON.stringify({
        workspace: state.workspace,
        format,
        options: state.options,
      }),
    });
    $("exportTextArea").value = data.ok ? data.content : `Error: ${data.error}`;
  }

  function downloadExport() {
    const fmt = $("exportFormatSelect").value;
    const extMap = {
      markdown: "md",
      json: "json",
      "requirements.txt": "txt",
      toml: "toml",
      dot: "dot",
    };
    const blob = new Blob([$("exportTextArea").value || ""], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${state.workspace?.name || "depproof"}-lock.${extMap[fmt] || "txt"}`;
    a.click();
    URL.revokeObjectURL(url);
  }

  init().catch((err) => {
    console.error(err);
    renderValidationError(`Failed to initialize DepProof: ${err.message}`);
  });
})();
