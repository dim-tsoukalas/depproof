(() => {
  "use strict";

  const state = {
    presets: [],
    activePresetId: null,
    workspace: null,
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
    const deps = ws.dependencies || {};
    const entries = Object.entries(deps);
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

  function applyRepair(repair) {
    if (!state.workspace || !repair || !repair.changes) return;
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

    // Verified Repairs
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

    // Conflict Proof
    if (!res.sat && res.proof && res.proof.text) {
      $("proof-section").classList.remove("hidden");
      $("proof-text").textContent = res.proof.text;
    } else {
      $("proof-section").classList.add("hidden");
    }

    // Resolved Versions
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

    // Audit & Trace (collapsed by default)
    const audit = res.audit || {};
    const diamonds = (audit.diamonds || []).length;
    const cycles = (audit.cycles || []).length;
    const bottlenecks = (audit.bottlenecks || []).length;
    $("audit-content").innerHTML = `
      <p class="muted">Health score: <strong>${audit.health_score ?? "—"}</strong> · Diamond packages: <strong>${diamonds}</strong> · Cycles: <strong>${cycles}</strong> · Bottlenecks: <strong>${bottlenecks}</strong></p>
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

  async function selectPreset(presetId) {
    showError("");
    state.activePresetId = presetId;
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
    try {
      const data = await apiGet("/api/presets");
      state.presets = data.presets || [];
      $("preset-pills").innerHTML = state.presets
        .map(
          (p) =>
            `<button class="pill-btn" type="button" data-preset-id="${esc(p.id)}">${esc(p.title)}</button>`
        )
        .join("");

      $("preset-pills").querySelectorAll(".pill-btn").forEach((btn) => {
        btn.addEventListener("click", () => selectPreset(btn.dataset.presetId));
      });

      $("btn-solve").addEventListener("click", runAnalysis);
      $("strategy-select").addEventListener("change", runAnalysis);

      $("btn-apply-json").addEventListener("click", () => {
        try {
          state.workspace = JSON.parse($("raw-json").value);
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
        } catch (err) {
          showError(`Export failed: ${err.message}`);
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
