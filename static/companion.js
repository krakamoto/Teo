// ---------------------------------------------------------------------------
// AI Companion Obsidian-First — Wikilink/Backlink, Patch Diff & Sidekick
// ---------------------------------------------------------------------------

(() => {
  const LAYOUT_PREF_KEY = "teo_lesson_layout_mode";
  const SIDEKICK_BREAKPOINT = 680;

  let _layoutMode = "companion"; // "companion" | "reader" | "sidekick"
  let _manualSidekick = false;
  let _activePatch = null; // response from propose-patch
  let _patchBusy = false;
  let _patchEditing = false;

  function _readStoredMode() {
    try {
      const val = localStorage.getItem(LAYOUT_PREF_KEY);
      if (val === "companion" || val === "reader" || val === "sidekick") return val;
    } catch {
      // ignore storage errors
    }
    return null;
  }

  function _storeMode(mode) {
    try {
      localStorage.setItem(LAYOUT_PREF_KEY, mode);
    } catch {
      // ignore
    }
  }

  function _urlRequestsSidekick() {
    try {
      const sp = new URLSearchParams(window.location.search || "");
      return sp.get("mode") === "sidekick";
    } catch {
      return false;
    }
  }

  function applyLayoutClasses() {
    const viewLesson = $("view-lesson");
    const isNarrow = window.innerWidth <= SIDEKICK_BREAKPOINT;
    const useSidekick = _manualSidekick || _urlRequestsSidekick() || isNarrow;
    document.body.classList.toggle("sidekick-mode", useSidekick);

    const effectiveMode = useSidekick ? "sidekick" : _layoutMode;
    if (viewLesson) {
      viewLesson.classList.toggle("mode-companion", effectiveMode === "companion");
      viewLesson.classList.toggle("mode-reader", effectiveMode === "reader");
      viewLesson.classList.toggle("mode-sidekick", effectiveMode === "sidekick");
    }

    document.querySelectorAll("#lesson-layout-switch button").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.layout === effectiveMode);
    });
  }

  function setLayoutMode(mode, { persist = true } = {}) {
    if (!["companion", "reader", "sidekick"].includes(mode)) return;
    if (mode === "sidekick") {
      _manualSidekick = true;
    } else {
      _manualSidekick = false;
      _layoutMode = mode;
      if (persist) _storeMode(mode);
    }
    applyLayoutClasses();
    if (mode === "companion" && state.currentTab === "theory") {
      showTab("chat");
    }
  }

  function applyResponsiveSidekick() {
    applyLayoutClasses();
  }

  function syncHeaderMeta() {
    const d = state.currentLessonDetail;
    const openBtn = $("btn-open-obsidian");
    if (openBtn) {
      const uri = d?.lesson?.obsidian_uri || "";
      const exists = Boolean(uri && !d?.lesson?.obsidian_missing);
      openBtn.disabled = !exists;
      openBtn.title = exists
        ? `Apri ${d.lesson.obsidian_rel_path} in Obsidian`
        : "Nota non ancora collegata o salvata su Obsidian";
    }
    const examChip = $("sidekick-exam-chip");
    if (examChip) {
      const ex = window.TeoPlanner?.getNextExam?.();
      if (ex && typeof ex.days_left === "number") {
        examChip.textContent = `${ex.days_left} gg esame`;
        examChip.classList.remove("hidden");
      } else {
        examChip.classList.add("hidden");
      }
    }
  }

  function _renderLinkCard(item, isBacklink = false) {
    const num = item.number_prefix || "";
    const title = item.title || item.label || item.target || "Nota";
    const sub = isBacklink
      ? item.snippet || "Cita questa lezione"
      : item.resolved
      ? item.obsidian_rel_path || "Lezione collegata"
      : "Non ancora importata in Teo";
    const hasObs = Boolean(item.obsidian_uri);
    const hasLesson = Boolean(item.lesson_id);
    return `
      <div class="comp-link-card ${item.resolved || isBacklink ? "" : "unresolved"}">
        <button type="button" class="comp-link-main" ${hasLesson ? `data-jump-lesson="${escapeHtml(item.lesson_id)}"` : hasObs ? `data-jump-obs="${escapeHtml(item.obsidian_uri)}"` : "disabled"}>
          <div class="comp-link-top">
            ${num ? `<span class="comp-link-num">${escapeHtml(num)}</span>` : ""}
            <span class="comp-link-title">${escapeHtml(title)}</span>
          </div>
          <div class="comp-link-sub">${escapeHtml(sub)}</div>
        </button>
        ${hasObs ? `<button type="button" class="comp-link-obs" data-jump-obs="${escapeHtml(item.obsidian_uri)}" title="Apri direttamente in Obsidian">↗</button>` : ""}
      </div>
    `;
  }

  function renderLinksPanel() {
    const wrap = $("companion-links-pane");
    const tabPane = $("links-tab-content");
    const d = state.currentLessonDetail;
    if (!d) return;

    const outgoing = d.obsidian_links?.outgoing || [];
    const backlinks = d.obsidian_links?.backlinks || [];
    const sources = d.sources || [];
    const priorCount = (d.prior_lessons || []).length;

    const outCountEl = $("tab-links-count");
    if (outCountEl) outCountEl.textContent = String(outgoing.length + backlinks.length);

    const html = `
      <div class="comp-section">
        <div class="comp-kicker"><span>Wikilink in questa nota</span><span>${outgoing.length}</span></div>
        ${
          outgoing.length
            ? outgoing.map((it) => _renderLinkCard(it, false)).join("")
            : '<div class="muted small comp-empty">Nessun [[wikilink]] presente nella nota.</div>'
        }
      </div>

      <div class="comp-section">
        <div class="comp-kicker"><span>Backlink (chi cita ${escapeHtml(d.lesson.number_prefix || "questa")})</span><span>${backlinks.length}</span></div>
        ${
          backlinks.length
            ? backlinks.map((it) => _renderLinkCard(it, true)).join("")
            : '<div class="muted small comp-empty">Nessun&#39;altra lezione del corso cita questa nota.</div>'
        }
      </div>

      <div class="comp-section">
        <div class="comp-kicker">
          <span>Fonti collegate</span>
          <button type="button" class="comp-inline-btn" data-open-sources="1">+ Gestisci</button>
        </div>
        ${
          sources.length
            ? sources
                .slice(0, 4)
                .map((src) => {
                  const pages = src.page_start || src.page_end ? ` · pp. ${src.page_start || 1}-${src.page_end || "fine"}` : "";
                  return `<div class="comp-src-card"><div class="comp-src-title">${escapeHtml(src.label)}</div><div class="comp-src-meta">${escapeHtml(src.source_type)}${escapeHtml(pages)}</div></div>`;
                })
                .join("")
            : '<div class="muted small comp-empty">Nessuna fonte collegata.</div>'
        }
      </div>

      <div class="comp-iso-box">
        <strong>✓ ISOLAMENTO ATTIVO</strong>
        <span>Teo legge questa nota e solo le <b>${priorCount}</b> lezioni precedenti (1…N-1).</span>
      </div>
    `;

    const bindLinks = (container) => {
      if (!container) return;
      container.innerHTML = html;
      container.querySelectorAll("[data-jump-lesson]").forEach((btn) => {
        btn.onclick = () => openLesson(btn.dataset.jumpLesson, state.currentTab || "chat");
      });
      container.querySelectorAll("[data-jump-obs]").forEach((btn) => {
        btn.onclick = (e) => {
          e.stopPropagation();
          openInObsidianUri(btn.dataset.jumpObs);
        };
      });
      container.querySelectorAll("[data-open-sources]").forEach((btn) => {
        btn.onclick = () => showTab("sources");
      });
    };

    bindLinks(wrap);
    bindLinks(tabPane);
  }

  function renderOutlineIntoReader() {
    const outWrap = $("reader-outline-list");
    if (!outWrap || !state.currentLessonDetail) return;
    const md = state.currentLessonDetail.lesson.content_md || "";
    const headings = [];
    for (const line of md.split(/\r?\n/)) {
      const m = line.match(/^(#{1,3})\s+(.+?)\s*$/);
      if (m) headings.push({ level: m[1].length, text: m[2].trim() });
    }
    if (headings.length === 0) {
      outWrap.innerHTML = '<div class="muted small">Nessuna sezione nella nota.</div>';
      return;
    }
    outWrap.innerHTML = headings
      .slice(0, 24)
      .map((h) => `<div class="reader-outline-item lvl-${h.level}">${escapeHtml(h.text)}</div>`)
      .join("");
  }

  function renderTufteMargin() {
    const col = $("reader-tufte-col");
    const d = state.currentLessonDetail;
    if (!col || !d) return;
    const outgoing = d.obsidian_links?.outgoing || [];
    const pendingDoubts = (state.doubts || []).filter((x) => !x.integrated);
    const sources = d.sources || [];

    col.innerHTML = `
      ${
        outgoing.length
          ? `<div class="tufte-block">
               <div class="tufte-title">Richiami precedenti</div>
               ${outgoing
                 .slice(0, 5)
                 .map(
                   (lk) => `<button type="button" class="tufte-link" ${lk.lesson_id ? `data-tufte-lesson="${escapeHtml(lk.lesson_id)}"` : lk.obsidian_uri ? `data-tufte-obs="${escapeHtml(lk.obsidian_uri)}"` : "disabled"}>
                     <span class="mono">${escapeHtml(lk.number_prefix || "·")}</span> ${escapeHtml(lk.title || lk.label)}
                   </button>`
                 )
                 .join("")}
             </div>`
          : ""
      }
      ${
        sources.length
          ? `<div class="tufte-block">
               <div class="tufte-title">Fonte attiva</div>
               <div class="tufte-box">
                 <strong>${escapeHtml(sources[0].label)}</strong>
                 <div class="small muted">${escapeHtml(sources[0].page_start || sources[0].page_end ? `pp. ${sources[0].page_start || 1}-${sources[0].page_end || "fine"}` : sources[0].source_type)}</div>
               </div>
             </div>`
          : ""
      }
      ${
        pendingDoubts.length
          ? `<div class="tufte-block">
               <div class="tufte-doubt">
                 <strong>? ${pendingDoubts.length} ${pendingDoubts.length === 1 ? "punto critico" : "punti critici"}</strong>
                 <div>${escapeHtml(pendingDoubts[0].topic)}</div>
                 <button type="button" class="tufte-doubt-btn" id="tufte-propose-patch">Proponi patch →</button>
               </div>
             </div>`
          : ""
      }
    `;
    col.querySelectorAll("[data-tufte-lesson]").forEach((b) => {
      b.onclick = () => openLesson(b.dataset.tufteLesson, "theory");
    });
    col.querySelectorAll("[data-tufte-obs]").forEach((b) => {
      b.onclick = () => openInObsidianUri(b.dataset.tufteObs);
    });
    $("tufte-propose-patch")?.addEventListener("click", () => {
      proposePatch({ doubt_ids: pendingDoubts.map((x) => x.id) });
    });
  }

  function _renderDiffHunksHtml(hunks) {
    if (!Array.isArray(hunks) || hunks.length === 0) {
      return '<div class="diff-line ctx">Nessuna anteprima disponibile.</div>';
    }
    return hunks
      .map((h) => {
        const cls = h.type === "add" ? "add" : "ctx";
        const prefix = h.type === "add" ? "+ " : "  ";
        return `<div class="diff-line ${cls}">${escapeHtml(prefix + (h.text || ""))}</div>`;
      })
      .join("");
  }

  function _renderOrchCardHtml() {
    const modelSel = $("theory-model-select")?.value || getSavedModel("theory_model");
    const exp = getSavedExpansion();
    const expLabel = exp === "fedele" ? "Fedele" : exp === "esteso" ? "Estesa" : "Bilanciata";
    return `
      <div class="comp-orch-card">
        <div class="comp-orch-title">Orchestrazione AI sulla nota</div>
        <div class="comp-orch-row"><span>Modello teoria</span><span class="mono">${escapeHtml(modelSel)}</span></div>
        <div class="comp-orch-row"><span>Espansione</span><span>${escapeHtml(expLabel)}</span></div>
        <div class="comp-orch-btns">
          <button type="button" class="btn btn-secondary btn-sm" id="comp-btn-improve">⚡ Migliora nota</button>
          <button type="button" class="btn btn-secondary btn-sm" id="comp-btn-notation">∑ Notazione</button>
        </div>
      </div>
    `;
  }

  function renderPatchPanel() {
    const pane = $("companion-patch-pane");
    const inlineWrap = $("sidekick-patch-inline");
    const d = state.currentLessonDetail;
    if (!d) return;

    const pendingDoubts = (state.doubts || []).filter((x) => !x.integrated);
    let bodyHtml = "";

    if (_patchBusy) {
      bodyHtml = `
        <div class="comp-patch-head"><h3>Patch per Obsidian</h3><span class="badge badge-accent">Analisi…</span></div>
        <div class="quiz-pending" style="padding:18px 0"><span class="spinner"></span><span>Preparazione patch chirurgica…</span></div>
      `;
    } else if (!_activePatch) {
      bodyHtml = `
        <div class="comp-patch-head">
          <h3>Patch per Obsidian</h3>
          <span class="badge badge-muted">In attesa</span>
        </div>
        <p class="comp-patch-desc">
          Premi <strong>⊕ Proponi patch</strong> su una risposta del Tutor o su un punto critico: Teo prepara un&#39;aggiunta mirata (backup automatico prima di scrivere).
        </p>
        <div class="comp-patch-actions">
          <button type="button" class="btn btn-secondary btn-full" id="comp-propose-from-doubts" ${pendingDoubts.length === 0 && (state.chatMessages || []).length === 0 ? "disabled" : ""}>
            ${pendingDoubts.length > 0 ? `⊕ Genera patch da ${pendingDoubts.length} dubbi` : "⊕ Genera patch dalla chat"}
          </button>
        </div>
      `;
    } else {
      const p = _activePatch;
      const fname = p.obsidian_rel_path ? p.obsidian_rel_path.split("/").pop() : `${d.lesson.number_prefix || ""} ${d.lesson.title}.md`;
      bodyHtml = `
        <div class="comp-patch-head">
          <h3>Patch pronta</h3>
          <span class="badge badge-success">+${p.added_lines || 1} righe</span>
        </div>
        <p class="comp-patch-desc">
          ${escapeHtml(p.summary || "Inserimento chiarimento nella nota")} — <strong>${escapeHtml(p.applied_location || "In fondo alla nota")}</strong>.
        </p>
        ${
          _patchEditing
            ? `<textarea id="comp-patch-editor" class="raw-editor comp-patch-textarea" rows="8">${escapeHtml(p.patch_md)}</textarea>`
            : `<div class="diff-card">
                 <div class="diff-file"><span>${escapeHtml(fname)}</span><span class="diff-tag">in-place</span></div>
                 <div class="diff-body">${_renderDiffHunksHtml(p.diff_hunks)}</div>
               </div>`
        }
        <div class="comp-patch-actions">
          <button type="button" class="btn btn-success btn-full" id="comp-apply-patch">
            ✓ Applica patch${d.lesson.obsidian_uri ? " e apri in Obsidian" : ""}
          </button>
          <div class="comp-patch-sub-actions">
            <button type="button" class="btn btn-secondary btn-sm" id="comp-toggle-edit-patch">${_patchEditing ? "Vedi anteprima diff" : "Modifica testo"}</button>
            <button type="button" class="btn btn-ghost btn-sm" id="comp-discard-patch">Scarta</button>
          </div>
        </div>
      `;
    }

    const bindPatchEvents = (el) => {
      if (!el) return;
      el.querySelector("#comp-propose-from-doubts")?.addEventListener("click", () => {
        proposePatch(pendingDoubts.length > 0 ? { doubt_ids: pendingDoubts.map((x) => x.id) } : {});
      });
      el.querySelector("#comp-toggle-edit-patch")?.addEventListener("click", () => {
        if (_patchEditing) {
          const ed = el.querySelector("#comp-patch-editor");
          if (ed && _activePatch) {
            _activePatch.patch_md = ed.value;
            _activePatch.added_lines = ed.value.trim().split(/\r?\n/).length;
            _activePatch.diff_hunks = ed.value
              .trim()
              .split(/\r?\n/)
              .map((t) => ({ type: "add", text: t }));
          }
        }
        _patchEditing = !_patchEditing;
        renderPatchPanel();
      });
      el.querySelector("#comp-discard-patch")?.addEventListener("click", () => {
        _activePatch = null;
        _patchEditing = false;
        renderPatchPanel();
      });
      el.querySelector("#comp-apply-patch")?.addEventListener("click", (e) => {
        if (_patchEditing) {
          const ed = el.querySelector("#comp-patch-editor");
          if (ed && _activePatch) _activePatch.patch_md = ed.value;
        }
        applyActivePatch(e.currentTarget, false);
      });
      el.querySelector("#comp-btn-improve")?.addEventListener("click", () => {
        showTab("theory");
        if ($("theory-mode-select")) $("theory-mode-select").value = "improve";
        generateTheory();
      });
      el.querySelector("#comp-btn-notation")?.addEventListener("click", () => extractCurrentLessonNotation());
    };

    if (pane) {
      pane.innerHTML = bodyHtml + '<div class="comp-divider"></div>' + _renderOrchCardHtml();
      bindPatchEvents(pane);
    }
    if (inlineWrap) {
      if (_patchBusy || _activePatch) {
        inlineWrap.classList.remove("hidden");
        inlineWrap.innerHTML = bodyHtml;
        bindPatchEvents(inlineWrap);
      } else {
        inlineWrap.classList.add("hidden");
        inlineWrap.innerHTML = "";
      }
    }
  }

  async function proposePatch(opts = {}) {
    const d = state.currentLessonDetail;
    if (!d || _patchBusy) return;
    _patchBusy = true;
    _patchEditing = false;
    renderPatchPanel();
    try {
      const res = await api(`/api/lessons/${d.lesson.id}/propose-patch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_id: opts.message_id || null,
          doubt_ids: opts.doubt_ids || null,
          instruction: opts.instruction || "",
          model: opts.model || getSavedModel("chat_model"),
        }),
      });
      _activePatch = res;
      toast("Patch pronta per la revisione");
    } catch (err) {
      toast(err.message || "Errore proposta patch", "err");
    } finally {
      _patchBusy = false;
      renderPatchPanel();
    }
  }

  async function applyActivePatch(btn, force = false) {
    const d = state.currentLessonDetail;
    if (!d || !_activePatch) return;
    if (btn) setButtonLoading(btn, true, "Applicazione…");
    try {
      const res = await api(`/api/lessons/${d.lesson.id}/apply-patch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          base_mtime_ns: _activePatch.base_mtime_ns,
          target_heading: _activePatch.target_heading,
          insert_mode: _activePatch.insert_mode,
          anchor_text: _activePatch.anchor_text,
          patch_md: _activePatch.patch_md,
          doubt_ids: _activePatch.doubt_ids || [],
          force,
        }),
      });
      _activePatch = null;
      _patchEditing = false;
      state.obsidianFileState = res.file_state || state.obsidianFileState;
      const uri = res.obsidian_uri || res.lesson?.obsidian_uri || "";
      toast(`Patch applicata (${res.applied_location || "in-place"})`);
      await openLesson(d.lesson.id, state.currentTab || "chat");
      if (uri) openInObsidianUri(uri);
    } catch (err) {
      if (err && /409|modificato su Obsidian/i.test(err.message || "")) {
        openModal(
          "Conflitto con Obsidian",
          `
            <p class="small">${escapeHtml(err.message)}</p>
            <div class="row-gap" style="justify-content:flex-end;margin-top:12px">
              <button type="button" class="btn btn-secondary btn-sm" id="conflict-reload">Ricarica nota</button>
              <button type="button" class="btn btn-primary btn-sm" id="conflict-force">Applica comunque</button>
            </div>
          `
        );
        $("conflict-reload").onclick = async () => {
          closeModal();
          await reloadFromObsidian();
        };
        $("conflict-force").onclick = async () => {
          closeModal();
          await applyActivePatch(null, true);
        };
      } else {
        toast(err.message || "Errore applicazione patch", "err");
      }
    } finally {
      if (btn) setButtonLoading(btn, false);
      renderPatchPanel();
    }
  }

  function onLessonLoaded(detail) {
    const stored = _readStoredMode();
    if (!stored) {
      _layoutMode = detail?.lesson?.obsidian_rel_path ? "companion" : "reader";
    }
    _activePatch = null;
    _patchEditing = false;
    syncHeaderMeta();
    renderLinksPanel();
    renderOutlineIntoReader();
    renderTufteMargin();
    renderPatchPanel();
    applyLayoutClasses();
  }

  function init() {
    const stored = _readStoredMode();
    if (stored && stored !== "sidekick") _layoutMode = stored;
    if (stored === "sidekick" || _urlRequestsSidekick()) _manualSidekick = true;

    document.querySelectorAll("#lesson-layout-switch button").forEach((btn) => {
      btn.onclick = () => setLayoutMode(btn.dataset.layout);
    });
    $("btn-open-obsidian")?.addEventListener("click", () => {
      const uri = state.currentLessonDetail?.lesson?.obsidian_uri || "";
      openInObsidianUri(uri);
    });
    $("sk-q-quiz")?.addEventListener("click", () => showTab("quiz"));
    $("sk-q-improve")?.addEventListener("click", () => {
      showTab("theory");
      if ($("theory-mode-select")) $("theory-mode-select").value = "improve";
      generateTheory();
    });
    $("sk-q-notation")?.addEventListener("click", () => extractCurrentLessonNotation());

    window.addEventListener("resize", () => applyLayoutClasses());
    document.addEventListener("keydown", (e) => {
      if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key || "").toLowerCase() === "r") {
        if ($("view-lesson")?.classList.contains("active")) {
          e.preventDefault();
          setLayoutMode(_layoutMode === "reader" ? "companion" : "reader");
        }
      }
    });
    applyLayoutClasses();
  }

  window.TeoCompanion = {
    init,
    onLessonLoaded,
    proposePatch,
    renderLinksPanel,
    renderPatchPanel,
    renderOutlineIntoReader,
    renderTufteMargin,
    setLayoutMode,
    applyResponsiveSidekick,
    syncHeaderMeta,
    getLayoutMode: () => (_manualSidekick || window.innerWidth <= SIDEKICK_BREAKPOINT ? "sidekick" : _layoutMode),
  };
})();
