let showcaseData = null;
let currentSnapshot = null;
let selectedChapterId = "CH01";
let isLocalLive = false;

const els = {
  runtimeModeBadge: document.getElementById("runtimeModeBadge"),
  campusNameBadge: document.getElementById("campusNameBadge"),
  faultSelect: document.getElementById("faultSelect"),
  modeSelect: document.getElementById("modeSelect"),
  modeSelectWrap: document.getElementById("modeSelectWrap"),
  runBtn: document.getElementById("runBtn"),
  repairBtn: document.getElementById("repairBtn"),
  runStatusVal: document.getElementById("runStatusVal"),
  pubStatusVal: document.getElementById("pubStatusVal"),
  exitCodeVal: document.getElementById("exitCodeVal"),
  passingCountVal: document.getElementById("passingCountVal"),
  pubBanner: document.getElementById("pubBanner"),
  chapterList: document.getElementById("chapterList"),
  chapterDetail: document.getElementById("chapterDetail"),
  rubricTableBody: document.querySelector("#rubricTable tbody"),
  markdownPreview: document.getElementById("markdownPreview"),
  downloadMdBtn: document.getElementById("downloadMdBtn"),
};

function statusBadgeClass(status) {
  if (status === "AUDITED_PASS") return "st-pass";
  if (status === "ABSTAINED") return "st-abstain";
  if (status === "GENERATED") return "st-gen";
  return "st-fail";
}

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

async function detectRuntimeAndInit() {
  try {
    const healthResp = await fetch("/api/health", { cache: "no-store" });
    if (healthResp.ok) {
      const h = await healthResp.json();
      if (h.ok) {
        isLocalLive = true;
      }
    }
  } catch {
    isLocalLive = false;
  }

  if (isLocalLive) {
    els.runtimeModeBadge.textContent = "LOCAL LIVE PYTHON API";
    els.runtimeModeBadge.className = "mode-pill mode-live";
    els.runBtn.textContent = "Run Live Pipeline";
  } else {
    els.runtimeModeBadge.textContent = "GITHUB PAGES STATIC SHOWCASE";
    els.runtimeModeBadge.className = "mode-pill mode-static";
    els.modeSelectWrap.style.display = "none";
    els.runBtn.textContent = "Load Scenario";
  }

  const dataResp = await fetch("./data/sop_showcase.json");
  showcaseData = await dataResp.json();
  els.campusNameBadge.textContent = showcaseData.campus_profile?.institution_name || "NIET Campus";
  loadSnapshot(showcaseData.scenarios["none"]);
}

function loadSnapshot(snapshot) {
  currentSnapshot = snapshot;
  const res = snapshot.result;
  const statuses = res.chapter_statuses || {};
  const ids = Object.keys(statuses);
  const passCount = ids.filter((id) => statuses[id] === "AUDITED_PASS").length;

  els.runStatusVal.textContent = res.status;
  els.pubStatusVal.textContent = res.published ? "PUBLISHED" : "BLOCKED";
  els.exitCodeVal.textContent = String(res.exit_code);
  els.passingCountVal.textContent = `${passCount} / ${ids.length}`;

  els.pubBanner.classList.remove("hidden", "pub-pass", "pub-block");
  if (res.published) {
    els.pubBanner.classList.add("pub-pass");
    els.pubBanner.textContent = "PUBLICATION GATE PASSED — All chapters audited >= 75/100 with zero hard-fail violations.";
  } else {
    els.pubBanner.classList.add("pub-block");
    els.pubBanner.textContent =
      snapshot.publication_report?.reason ||
      "PUBLICATION GATE BLOCKED — Incomplete or failing chapters prevent SOP publication.";
  }

  const failedIds = ids.filter((id) => statuses[id] !== "AUDITED_PASS");
  els.repairBtn.disabled = !(isLocalLive && failedIds.length > 0);
  if (!ids.includes(selectedChapterId) && ids.length > 0) {
    selectedChapterId = ids[0];
  }

  renderChapterList();
  renderChapterDetail();
  renderRubricTable();
  renderMarkdown();
}

function renderChapterList() {
  const chapters = currentSnapshot.chapters || {};
  const statuses = currentSnapshot.result.chapter_statuses || {};
  els.chapterList.innerHTML = "";

  Object.keys(statuses).forEach((chId) => {
    const art = chapters[chId];
    const st = statuses[chId];
    const title = art?.content?.title || art?.evidence?.chapter_id || chId;
    const score = art?.audit ? `${art.audit.total_score}/100` : "—";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `chapter-item ${chId === selectedChapterId ? "selected" : ""}`;
    btn.innerHTML = `
      <div class="chapter-item-top">
        <strong>${escapeHtml(chId)}</strong>
        <span class="status-badge ${statusBadgeClass(st)}">${escapeHtml(st)}</span>
      </div>
      <div style="font-size:0.86rem;">${escapeHtml(title)}</div>
      <div class="muted" style="font-size:0.76rem; margin-top:0.2rem;">Score: ${escapeHtml(score)}</div>
    `;
    btn.addEventListener("click", () => {
      selectedChapterId = chId;
      renderChapterList();
      renderChapterDetail();
    });
    els.chapterList.appendChild(btn);
  });
}

function renderChapterDetail() {
  const art = currentSnapshot.chapters?.[selectedChapterId];
  if (!art) {
    els.chapterDetail.innerHTML = `<p class="muted">No persisted artifact for ${escapeHtml(selectedChapterId)}.</p>`;
    return;
  }

  const content = art.content || {};
  const audit = art.audit || null;
  const evidence = art.evidence || {};
  const retrieved = evidence.retrieved || [];

  let html = `
    <div style="display:flex; justify-content:space-between; align-items:center; gap:0.75rem; flex-wrap:wrap;">
      <h2 style="margin:0;">${escapeHtml(art.chapter_id)}: ${escapeHtml(content.title || "Chapter Artifact")}</h2>
      <span class="status-badge ${statusBadgeClass(art.status)}">${escapeHtml(art.status)}</span>
    </div>
    <p class="muted" style="margin-top:0.4rem;">${escapeHtml(content.objective || art.error || "")}</p>
  `;

  if (art.error) {
    html += `<div class="finding-box"><strong>Pipeline Error:</strong> ${escapeHtml(art.error)}</div>`;
  }

  if (audit?.findings?.length) {
    html += `<div class="detail-section"><h3>Audit Findings (${audit.hard_fails?.length || 0} Hard-Fails)</h3>`;
    audit.findings.forEach((f) => {
      html += `
        <div class="finding-box">
          <strong>[${escapeHtml(f.code)}] (${escapeHtml(f.severity)})</strong> — ${escapeHtml(f.message)}
          ${f.remediation ? `<div class="muted" style="font-size:0.82rem; margin-top:0.2rem;">Remediation: ${escapeHtml(f.remediation)}</div>` : ""}
        </div>`;
    });
    html += `</div>`;
  }

  if (content.summary) {
    html += `
      <div class="detail-section">
        <h3>Executive Summary</h3>
        <p>${escapeHtml(content.summary)}</p>
        <div>${(content.citations || []).map((c) => `<span class="cite-chip">${escapeHtml(c)}</span>`).join(" ")}</div>
      </div>`;
  }

  if (Array.isArray(content.procedures) && content.procedures.length) {
    html += `<div class="detail-section"><h3>Procedures</h3><ol>`;
    content.procedures.forEach((p) => {
      html += `
        <li style="margin-bottom:0.55rem;">
          <strong>${escapeHtml(p.actor)}:</strong> ${escapeHtml(p.action)}
          <span class="muted">(SLA: ${escapeHtml(p.sla)})</span>
          <span class="cite-chip">${escapeHtml(p.citation)}</span>
        </li>`;
    });
    html += `</ol></div>`;
  }

  if (Array.isArray(content.roles_and_slas) && content.roles_and_slas.length) {
    html += `<div class="detail-section"><h3>Roles &amp; SLAs</h3><ul>`;
    content.roles_and_slas.forEach((r) => {
      html += `<li><strong>${escapeHtml(r.role)}:</strong> ${escapeHtml(r.responsibility)} — <em>${escapeHtml(r.sla)}</em></li>`;
    });
    html += `</ul></div>`;
  }

  html += `<div class="detail-section"><h3>RAG Retrieved Evidence (${retrieved.length} chunks)</h3>`;
  if (evidence.abstained) {
    html += `<div class="finding-box"><strong>RAG ABSTAINED:</strong> ${escapeHtml(evidence.abstention_reason)}</div>`;
  }
  retrieved.forEach((item) => {
    const ch = item.chunk;
    html += `
      <div class="evidence-card">
        <div style="display:flex; justify-content:space-between; gap:0.5rem; flex-wrap:wrap;">
          <span class="cite-chip">[${escapeHtml(ch.doc_id)}:${escapeHtml(ch.section_id)}]</span>
          <span class="muted">corpus=${escapeHtml(ch.corpus)} | tier=${escapeHtml(ch.authority_tier)} | page=${ch.page_number} | final=${item.final_score} (BM25=${item.bm25_score}, Vec=${item.vector_score})</span>
        </div>
        <p style="margin:0.45rem 0 0;">${escapeHtml(ch.text)}</p>
      </div>`;
  });
  html += `</div>`;

  els.chapterDetail.innerHTML = html;
}

function renderRubricTable() {
  const chapters = currentSnapshot.chapters || {};
  const statuses = currentSnapshot.result.chapter_statuses || {};
  els.rubricTableBody.innerHTML = "";

  Object.keys(statuses).forEach((chId) => {
    const art = chapters[chId];
    const audit = art?.audit;
    const p = audit?.parameter_scores || {};
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><strong>${escapeHtml(chId)}</strong></td>
      <td><span class="status-badge ${statusBadgeClass(statuses[chId])}">${escapeHtml(statuses[chId])}</span></td>
      <td>${p.clinical_procedural_completeness ?? "—"}</td>
      <td>${p.evidence_citation_grounding ?? "—"}</td>
      <td>${p.static_regulatory_compliance ?? "—"}</td>
      <td>${p.role_clarity_operational_feasibility ?? "—"}</td>
      <td>${p.cross_chapter_consistency ?? "—"}</td>
      <td>${p.structural_schema_hygiene ?? "—"}</td>
      <td><strong>${audit ? audit.total_score : "—"}</strong></td>
      <td>${audit?.hard_fails?.length ? escapeHtml(audit.hard_fails.join(", ")) : "None"}</td>
    `;
    els.rubricTableBody.appendChild(tr);
  });
}

function renderMarkdown() {
  if (currentSnapshot.sop_markdown) {
    els.markdownPreview.textContent = currentSnapshot.sop_markdown;
    els.downloadMdBtn.disabled = false;
  } else {
    els.markdownPreview.textContent =
      "SOP_COMPLETE.md was NOT generated because the publication gate blocked this run.\n" +
      "Inspect failed/abstained chapters in the Chapters or Audit Rubric tab.";
    els.downloadMdBtn.disabled = true;
  }
}

async function runAction(repair = false) {
  const faultProfile = els.faultSelect.value;
  if (!isLocalLive) {
    const snap = showcaseData.scenarios[faultProfile] || showcaseData.scenarios["none"];
    loadSnapshot(snap);
    return;
  }

  const statuses = currentSnapshot?.result?.chapter_statuses || {};
  const failedIds = Object.keys(statuses).filter((id) => statuses[id] !== "AUDITED_PASS");

  els.runBtn.disabled = true;
  els.repairBtn.disabled = true;
  try {
    const payload = {
      mode: els.modeSelect.value,
      run_id: repair ? currentSnapshot.result.run_id : `web-${faultProfile}-${Date.now()}`,
      fault_profile: faultProfile,
      resume: repair,
      repair_chapters: repair ? failedIds : null,
    };
    const resp = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    loadSnapshot(data);
  } finally {
    els.runBtn.disabled = false;
  }
}

els.runBtn.addEventListener("click", () => runAction(false));
els.repairBtn.addEventListener("click", () => runAction(true));
els.faultSelect.addEventListener("change", () => {
  if (!isLocalLive && showcaseData) {
    loadSnapshot(showcaseData.scenarios[els.faultSelect.value] || showcaseData.scenarios["none"]);
  }
});

els.downloadMdBtn.addEventListener("click", () => {
  if (!currentSnapshot?.sop_markdown) return;
  const blob = new Blob([currentSnapshot.sop_markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "SOP_COMPLETE.md";
  a.click();
  URL.revokeObjectURL(url);
});

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(btn.dataset.tab).classList.add("active");
  });
});

detectRuntimeAndInit();
