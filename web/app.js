(() => {
  "use strict";

  const state = {
    presets: [],
    activePresetId: null,
    workspace: null,
    previousWorkspace: null,
    lastResult: null,
  };

  const $ = (id) => document.getElementById(id);

  function esc(s) {
    return String(s ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function showError(msg) {
    const el = $("error-banner");
    if (!msg) {
      el.textContent = "";
      el.classList.add("hidden");
      return;
    }
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  async function copyText(btn, text) {
    try {
      await navigator.clipboard.writeText(text);
      const old = btn.textContent;
      btn.textContent = "Copied!";
      setTimeout(() => { btn.textContent = old; }, 1400);
    } catch {
      showError("Clipboard copy blocked by browser; please copy manually.");
    }
  }

  function initTheme() {
    const saved = localStorage.getItem("depproof-theme") || "light";
    const apply = (t) => {
      document.documentElement.setAttribute("data-theme", t);
      $("btn-theme").textContent = t === "dark" ? "Light mode" : "Dark mode";
      localStorage.setItem("depproof-theme", t);
    };
    apply(saved);
    $("btn-theme").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      apply(cur === "dark" ? "light" : "dark");
    });
  }

  async function apiGet(url) {
    const r = await fetch(url);
    const data = await r.json();
    if (!r.ok || data.ok === false) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
  }

  async function apiPost(url, body) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json();
    if (!r.ok || data.ok === false) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
  }

  function renderDepsEditor() {
    const ws = state.workspace;
    if (!ws) return;
    $("workspace-title").textContent = `${ws.name || "app"} dependencies`;
    $("btn-undo").classList.toggle("hidden", !state.previousWorkspace);

    const entries = Object.entries(ws.dependencies || {});
    if (!entries.length) {
      $("deps-list").innerHTML = '<p class="muted">No root dependencies in this workspace.</p>';
    } else {
      $("deps-list").innerHTML = entries
        .map(
          ([pkg, constraint]) => `
        <div class="dep-row">
          <span class="dep-name">${esc(pkg)}</span>
          <input class="dep-input" data-pkg="${esc(pkg)}" value="${esc(constraint)}" aria-label="Constraint for ${esc(pkg)}" />
        </div>`
        )
        .join("");

      $("deps-list").querySelectorAll(".dep-input").forEach((inp) => {
        inp.addEventListener("change", () => {
          state.workspace.dependencies[inp.dataset.pkg] = inp.value.trim() || "*";
          $("raw-json").value = JSON.stringify(state.workspace, null, 2);
        });
      });
    }
    $("raw-json").value = JSON.stringify(ws, null, 2);
  }

  function renderDiagram(res) {
    const sec = $("diagram-section");
    const wrap = $("diagram-wrap");

    // Build clean layered SVG either from resolved graph or from conflict proof external edges
    let nodes = [];
    let edges = [];
    let conflictPkgs = new Set();

    if (res.sat && res.graph && Array.isArray(res.graph.nodes) && res.graph.nodes.length) {
      $("diagram-title").textContent = "Resolved Dependency Graph";
      nodes = res.graph.nodes.slice(0, 14).map((n) => ({
        id: n.id,
        sub: n.version ? `v${n.version}` : "",
        depth: Number(n.depth || 0),
        isRoot: Boolean(n.is_root),
        conflict: false,
      }));
      const nodeSet = new Set(nodes.map((n) => n.id));
      for (const n of res.graph.nodes) {
        for (const inc of n.incoming || []) {
          if (nodeSet.has(inc.from) && nodeSet.has(n.id)) {
            edges.push({ from: inc.from, to: n.id, label: inc.spec || "", conflict: false });
          }
        }
      }
    } else if (!res.sat && res.proof && Array.isArray(res.proof.nodes)) {
      $("diagram-title").textContent = "Conflict Dependency Chain";
      const rootName = res.root_name || "root";
      const pkgEdges = new Map();
      const targets = new Map();
      for (const pn of res.proof.nodes) {
        if (pn.type === "external" && pn.package && pn.dep_package) {
          const key = `${pn.package}->${pn.dep_package}`;
          const specTerm = (pn.terms || []).find((t) => t.package === pn.dep_package);
          const lbl = specTerm ? specTerm.constraint : "";
          if (!pkgEdges.has(key)) {
            pkgEdges.set(key, { from: pn.package, to: pn.dep_package, label: lbl, conflict: false });
            targets.set(pn.dep_package, (targets.get(pn.dep_package) || 0) + 1);
          }
        }
      }
      // Mark packages with multiple incoming conflicting constraints (diamond tip) or terminal leaf
      for (const [pkg, cnt] of targets.entries()) {
        if (cnt >= 2) conflictPkgs.add(pkg);
      }
      if (!conflictPkgs.size && res.proof.involved_packages && res.proof.involved_packages.length) {
        conflictPkgs.add(res.proof.involved_packages[res.proof.involved_packages.length - 1]);
      }

      const adj = new Map();
      for (const e of pkgEdges.values()) {
        if (conflictPkgs.has(e.to)) e.conflict = true;
        edges.push(e);
        if (!adj.has(e.from)) adj.set(e.from, []);
        adj.get(e.from).push(e.to);
      }

      const depthMap = new Map([[rootName, 0]]);
      const q = [rootName];
      while (q.length) {
        const cur = q.shift();
        const d = depthMap.get(cur);
        for (const nxt of adj.get(cur) || []) {
          if (!depthMap.has(nxt) || depthMap.get(nxt) < d + 1) {
            depthMap.set(nxt, Math.min(d + 1, 3));
            q.push(nxt);
          }
        }
      }
      for (const e of edges) {
        if (!depthMap.has(e.from)) depthMap.set(e.from, 1);
        if (!depthMap.has(e.to)) depthMap.set(e.to, 2);
      }

      nodes = Array.from(depthMap.entries()).map(([id, depth]) => ({
        id,
        sub: id === rootName ? "your app" : conflictPkgs.has(id) ? "CONFLICT" : "dependency",
        depth,
        isRoot: id === rootName,
        conflict: conflictPkgs.has(id),
      }));
    }

    if (!nodes.length) {
      sec.classList.add("hidden");
      return;
    }

    // Group by depth
    const layers = new Map();
    for (const n of nodes) {
      if (!layers.has(n.depth)) layers.set(n.depth, []);
      layers.get(n.depth).push(n);
    }
    const sortedDepths = Array.from(layers.keys()).sort((a, b) => a - b);
    const colW = 210;
    const rowH = 68;
    const maxRows = Math.max(...sortedDepths.map((d) => layers.get(d).length), 1);
    const width = Math.max(540, sortedDepths.length * colW + 40);
    const height = Math.max(120, maxRows * rowH + 36);

    const coords = new Map();
    sortedDepths.forEach((d, cIdx) => {
      const list = layers.get(d);
      const startY = (height - list.length * rowH) / 2 + rowH / 2;
      list.forEach((n, rIdx) => {
        coords.set(n.id, { x: 105 + cIdx * colW, y: startY + rIdx * rowH });
      });
    });

    const parts = [`<svg viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img" aria-label="Dependency graph">`];
    parts.push(`<defs><marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#94a3b8"/></marker><marker id="arr-bad" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="#dc2626"/></marker></defs>`);

    for (const e of edges) {
      const a = coords.get(e.from);
      const b = coords.get(e.to);
      if (!a || !b) continue;
      const x1 = a.x + 68;
      const x2 = b.x - 72;
      const stroke = e.conflict ? "#dc2626" : "#94a3b8";
      const marker = e.conflict ? "url(#arr-bad)" : "url(#arr)";
      parts.push(`<line x1="${x1}" y1="${a.y}" x2="${x2}" y2="${b.y}" stroke="${stroke}" stroke-width="${e.conflict ? 2 : 1.5}" marker-end="${marker}" />`);
      if (e.label) {
        const mx = (x1 + x2) / 2;
        const my = (a.y + b.y) / 2 - 5;
        parts.push(`<text x="${mx}" y="${my}" fill="${e.conflict ? "#dc2626" : "#64748b"}" font-size="10" font-family="monospace" text-anchor="middle">${esc(e.label)}</text>`);
      }
    }

    for (const n of nodes) {
      const c = coords.get(n.id);
      const fill = n.conflict ? "#fee2e2" : n.isRoot ? "#dbeafe" : "#f0fdf4";
      const stroke = n.conflict ? "#dc2626" : n.isRoot ? "#2563eb" : "#16a34a";
      const txt = n.conflict ? "#991b1b" : n.isRoot ? "#1e3a8a" : "#166534";
      parts.push(`<g>`);
      parts.push(`<rect x="${c.x - 68}" y="${c.y - 21}" width="136" height="42" rx="9" fill="${fill}" stroke="${stroke}" stroke-width="1.6" />`);
      parts.push(`<text x="${c.x}" y="${c.y - 2}" fill="${txt}" font-size="11.5" font-weight="700" font-family="monospace" text-anchor="middle">${esc(n.id)}</text>`);
      parts.push(`<text x="${c.x}" y="${c.y + 13}" fill="${txt}" font-size="10" font-family="monospace" text-anchor="middle">${esc(n.sub)}</text>`);
      parts.push(`</g>`);
    }

    parts.push("</svg>");
    wrap.innerHTML = parts.join("");
    sec.classList.remove("hidden");
  }

  function applyRepair(repair) {
    if (!state.workspace || !repair || !repair.changes) return;
    state.previousWorkspace = JSON.parse(JSON.stringify(state.workspace));
    for (const ch of repair.changes) {
      if (ch.target === "root_dep" && ch.package) {
        state.workspace.dependencies[ch.package] = ch.new_value;
      }
    }
    renderDepsEditor();
    runAnalysis();
  }

  function renderResult(res) {
    state.lastResult = res;
    const stats = res.stats || {};
    const hero = $("hero-verdict");
    hero.className = `hero ${res.sat ? "hero-ok" : "hero-fail"}`;

    if (res.sat) {
      const count = Object.keys(res.solution || {}).length;
      hero.innerHTML = `
        <div>
          <p class="hero-title">All dependencies resolved cleanly</p>
          <p class="hero-sub">Found a compatible version for all ${count} package(s) with zero conflicts.</p>
        </div>
        <div class="stat-strip">
          <div class="stat"><div class="stat-val">${count}</div><div class="stat-lbl">Packages</div></div>
          <div class="stat"><div class="stat-val">${stats.backtracks ?? 0}</div><div class="stat-lbl">Backtracks</div></div>
          <div class="stat"><div class="stat-val">${stats.elapsed_ms ?? 0} ms</div><div class="stat-lbl">Time</div></div>
        </div>`;
    } else {
      const repairCount = (res.repairs || []).length;
      hero.innerHTML = `
        <div>
          <p class="hero-title">Dependency conflict found</p>
          <p class="hero-sub">${repairCount ? `Found ${repairCount} verified fix(es) you can apply in one click below.` : "No compatible version combination satisfies all constraints."}</p>
        </div>
        <div class="stat-strip">
          <div class="stat"><div class="stat-val">${repairCount}</div><div class="stat-lbl">Fixes</div></div>
          <div class="stat"><div class="stat-val">${stats.conflicts ?? 0}</div><div class="stat-lbl">Conflicts</div></div>
          <div class="stat"><div class="stat-val">${stats.elapsed_ms ?? 0} ms</div><div class="stat-lbl">Time</div></div>
        </div>`;
    }

    renderDiagram(res);

    const repairs = res.repairs || [];
    if (!res.sat && repairs.length) {
      $("repairs-section").classList.remove("hidden");
      $("repairs-list").innerHTML = repairs
        .slice(0, 4)
        .map(
          (rep, idx) => `
        <div class="repair-card">
          <div>
            <div class="repair-title">${esc(rep.title.replaceAll("`", ""))}</div>
            <div class="repair-sub">${esc((rep.rationale || "").replaceAll("`", ""))}</div>
          </div>
          <button class="btn btn-fix" type="button" data-repair-idx="${idx}">Apply Fix</button>
        </div>`
        )
        .join("");

      $("repairs-list").querySelectorAll("button[data-repair-idx]").forEach((btn) => {
        btn.addEventListener("click", () => applyRepair(repairs[Number(btn.dataset.repairIdx)]));
      });
    } else {
      $("repairs-section").classList.add("hidden");
    }

    if (!res.sat && res.proof && res.proof.text) {
      $("proof-section").classList.remove("hidden");
      $("proof-text").textContent = res.proof.text;
    } else {
      $("proof-section").classList.add("hidden");
    }

    if (res.sat && res.solution) {
      $("solution-section").classList.remove("hidden");
      const pkgs = Object.entries(res.solution).sort(([a], [b]) => a.localeCompare(b));
      $("solution-grid").innerHTML = pkgs
        .map(
          ([pkg, ver]) => `
        <div class="version-chip">
          <span>${esc(pkg)}</span>
          <span class="version-num">${esc(ver)}</span>
        </div>`
        )
        .join("");
    } else {
      $("solution-section").classList.add("hidden");
    }

    const audit = res.audit || {};
    $("audit-content").innerHTML = `
      <p class="muted">Health score: <strong>${audit.health_score ?? "—"}</strong> · Diamond packages: <strong>${(audit.diamonds || []).length}</strong> · Cycles: <strong>${(audit.cycles || []).length}</strong> · Bottlenecks: <strong>${(audit.bottlenecks || []).length}</strong></p>
      ${audit.summary ? `<p>${esc(audit.summary)}</p>` : ""}`;

    const trace = res.trace || [];
    $("trace-count").textContent = String(trace.length);
    $("trace-content").innerHTML = trace.length
      ? `<table class="simple-table">
          <thead><tr><th>#</th><th>Event</th><th>Detail</th></tr></thead>
          <tbody>${trace
            .slice(0, 80)
            .map(
              (ev, i) => `
            <tr>
              <td>${i + 1}</td>
              <td class="mono">${esc(ev.kind || ev.type || "")}</td>
              <td class="mono">${esc(ev.message || ev.detail || JSON.stringify(ev))}</td>
            </tr>`
            )
            .join("")}</tbody>
        </table>`
      : '<p class="muted">No trace events recorded.</p>';
  }

  async function runAnalysis() {
    showError("");
    if (!state.workspace) return;
    try {
      const options = { strategy: $("strategy-select").value, record_trace: true };
      const res = await apiPost("/api/analyze", { workspace: state.workspace, options });
      renderResult(res);
    } catch (err) {
      showError(err.message);
    }
  }

  async function importFileObject(file) {
    showError("");
    const name = (file.name || "").toLowerCase();
    let fmt = "requirements.txt";
    if (name.endsWith("package.json")) fmt = "package.json";
    else if (name.endsWith(".toml")) fmt = "Cargo.toml";
    else if (name.endsWith(".json")) fmt = "json";
    try {
      const content = await file.text();
      const imp = await apiPost("/api/import", { format: fmt, content });
      state.previousWorkspace = null;
      state.workspace = imp.workspace;
      $("preset-summary").textContent = `Loaded ${file.name} (${fmt}).`;
      document.querySelectorAll(".pill-btn").forEach((b) => b.classList.remove("active"));
      renderDepsEditor();
      await runAnalysis();
    } catch (err) {
      showError(`Import failed (${file.name}): ${err.message}`);
    }
  }

  function setupDropzone() {
    const dz = $("dropzone");
    const fileInp = $("manifest-file");
    dz.addEventListener("click", () => fileInp.click());
    dz.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") fileInp.click(); });
    fileInp.addEventListener("change", () => { if (fileInp.files && fileInp.files[0]) importFileObject(fileInp.files[0]); });
    dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
    dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      dz.classList.remove("dragover");
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
        importFileObject(e.dataTransfer.files[0]);
      }
    });
  }

  async function selectPreset(presetId) {
    showError("");
    state.activePresetId = presetId;
    state.previousWorkspace = null;
    document.querySelectorAll(".pill-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.presetId === presetId);
    });
    try {
      const data = await apiGet(`/api/presets/${encodeURIComponent(presetId)}`);
      const p = data.preset;
      state.workspace = p.workspace;
      $("preset-summary").textContent = p.summary || "";
      renderDepsEditor();
      await runAnalysis();
    } catch (err) {
      showError(err.message);
    }
  }

  async function init() {
    initTheme();
    setupDropzone();
    try {
      const data = await apiGet("/api/presets");
      state.presets = data.presets || [];
      $("preset-pills").innerHTML = state.presets
        .map((p) => `<button class="pill-btn" type="button" data-preset-id="${esc(p.id)}">${esc(p.title)}</button>`)
        .join("");

      $("preset-pills").querySelectorAll(".pill-btn").forEach((btn) => {
        btn.addEventListener("click", () => selectPreset(btn.dataset.presetId));
      });

      $("btn-solve").addEventListener("click", runAnalysis);
      $("strategy-select").addEventListener("change", runAnalysis);
      $("btn-undo").addEventListener("click", () => {
        if (!state.previousWorkspace) return;
        state.workspace = state.previousWorkspace;
        state.previousWorkspace = null;
        renderDepsEditor();
        runAnalysis();
      });

      $("btn-copy-proof").addEventListener("click", () => copyText($("btn-copy-proof"), $("proof-text").textContent));
      $("btn-copy-export").addEventListener("click", () => copyText($("btn-copy-export"), $("export-output").textContent));

      $("btn-apply-json").addEventListener("click", () => {
        try {
          state.workspace = JSON.parse($("raw-json").value);
          state.previousWorkspace = null;
          renderDepsEditor();
          runAnalysis();
        } catch (err) {
          showError(`Invalid JSON: ${err.message}`);
        }
      });

      $("btn-import").addEventListener("click", async () => {
        showError("");
        try {
          const imp = await apiPost("/api/import", {
            format: $("import-format").value,
            content: $("import-text").value,
          });
          state.previousWorkspace = null;
          state.workspace = imp.workspace;
          $("preset-summary").textContent = "Imported custom manifest.";
          renderDepsEditor();
          await runAnalysis();
        } catch (err) {
          showError(`Import failed: ${err.message}`);
        }
      });

      $("btn-export").addEventListener("click", async () => {
        showError("");
        if (!state.workspace) return;
        try {
          const exp = await apiPost("/api/export", {
            workspace: state.workspace,
            format: $("export-format").value,
            options: { strategy: $("strategy-select").value },
          });
          $("export-output").textContent = exp.content;
          $("export-output").classList.remove("hidden");
          $("btn-copy-export").classList.remove("hidden");
        } catch (err) {
          showError(err.message);
        }
      });

      if (state.presets.length) {
        await selectPreset(state.presets[0].id);
      }
    } catch (err) {
      showError(`Failed to initialize DepProof: ${err.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
