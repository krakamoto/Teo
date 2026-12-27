// ---------------------------------------------------------------------------
// AI Companion Obsidian-First — Wikilink/Backlink, Patch Diff & Sidekick
// ---------------------------------------------------------------------------

(() => {
  const LAYOUT_PREF_KEY = "teo_lesson_layout_mode";
  const LEFT_COLLAPSED_KEY = "teo_comp_left_collapsed";
  const RIGHT_COLLAPSED_KEY = "teo_comp_right_collapsed";
  const SIDEKICK_BREAKPOINT = 680;

  let _layoutMode = "companion"; // "companion" | "reader" | "sidekick"
  let _manualSidekick = false;
  let _sidekickDismissed = false;
  let _activePatch = null; // response from propose-patch
  let _patchBusy = false;
  let _patchViewMode = "rendered"; // "rendered" | "diff" | "edit"
  let _clearChatAfterApply = true;
  let _lastPatchRequestOpts = null;
  let _leftCollapsed = false;
  let _rightCollapsed = false;

  function _readBool(key) {
    try {
      return localStorage.getItem(key) === "1";
    } catch {
      return false;
    }
  }

  function _writeBool(key, val) {
    try {
      localStorage.setItem(key, val ? "1" : "0");
    } catch {
      // ignore storage errors
    }
  }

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

  function _clearUrlSidekickParam() {
    try {
      const url = new URL(window.location.href);
      if (url.searchParams.get("mode") === "sidekick") {
        url.searchParams.delete("mode");
        const nextSearch = url.searchParams.toString();
        history.replaceState(null, "", url.pathname + (nextSearch ? `?${nextSearch}` : "") + url.hash);
      }
    } catch {
      // ignore URL errors
    }
  }

  function _isSidekickActive() {
    const isNarrow = window.innerWidth <= SIDEKICK_BREAKPOINT;
    return _manualSidekick || (!_sidekickDismissed && (_urlRequestsSidekick() || isNarrow));
  }

  function _doubtLabel(count) {
    return `${count} ${count === 1 ? "dubbio" : "dubbi"}`;
  }

  function _renderInlineMathHtml(raw) {
    const text = String(raw || "");
    if (!text) return "";
    if (!window.katex) return escapeHtml(text);
    const parts = [];
    const re = /\$([^\n$]+?)\$/g;
    let lastIdx = 0;
    let m;
    while ((m = re.exec(text)) !== null) {
      if (m.index > lastIdx) parts.push(escapeHtml(text.slice(lastIdx, m.index)));
      try {
        parts.push(
          window.katex.renderToString(m[1], {
            displayMode: false,
            throwOnError: false,
            strict: false,
          })
        );
      } catch {
        parts.push(escapeHtml(m[0]));
      }
      lastIdx = re.lastIndex;
    }
    if (lastIdx < text.length) parts.push(escapeHtml(text.slice(lastIdx)));
    return parts.join("");
  }

  function applyLayoutClasses() {
    const viewLesson = $("view-lesson");
    const inLessonView = Boolean(viewLesson?.classList.contains("active"));
    const useSidekick = inLessonView && _isSidekickActive();
    document.body.classList.toggle("sidekick-mode", useSidekick);

    const effectiveMode = useSidekick ? "sidekick" : _layoutMode;
    if (viewLesson) {
      viewLesson.classList.toggle("mode-companion", effectiveMode === "companion");
      viewLesson.classList.toggle("mode-reader", effectiveMode === "reader");
      viewLesson.classList.toggle("mode-sidekick", effectiveMode === "sidekick");
      viewLesson.classList.toggle("comp-left-collapsed", _leftCollapsed && effectiveMode !== "sidekick");
      viewLesson.classList.toggle("comp-right-collapsed", _rightCollapsed && effectiveMode === "companion");
    }

    document.querySelectorAll("#lesson-layout-switch button").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.layout === effectiveMode);
    });

    const exitBtn = $("btn-exit-sidekick");
    if (exitBtn) {
      const targetLabel = _layoutMode === "reader" ? "Lettura" : "Companion";
      exitBtn.title = `Torna a ${targetLabel}`;
      exitBtn.setAttribute("aria-label", `Esci da Sidekick e torna a ${targetLabel}`);
    }
  }

  function toggleLeftPane() {
    _leftCollapsed = !_leftCollapsed;
    _writeBool(LEFT_COLLAPSED_KEY, _leftCollapsed);
    applyLayoutClasses();
    renderLinksPanel();
  }

  function toggleRightPane() {
    _rightCollapsed = !_rightCollapsed;
    _writeBool(RIGHT_COLLAPSED_KEY, _rightCollapsed);
    applyLayoutClasses();
    renderPatchPanel();
  }

  function setLayoutMode(mode, { persist = true } = {}) {
    if (!["companion", "reader", "sidekick"].includes(mode)) return;
    if (mode === "sidekick") {
      _manualSidekick = true;
      _sidekickDismissed = false;
    } else {
      _manualSidekick = false;
      _sidekickDismissed = true;
      _layoutMode = mode;
      _clearUrlSidekickParam();
      if (persist) _storeMode(mode);
    }
    applyLayoutClasses();
    if (mode === "companion" && ["theory", "patch", "links"].includes(state.currentTab)) {
      showTab("chat");
    } else if (mode === "reader" && ["patch", "links"].includes(state.currentTab)) {
      showTab("theory");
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
        examChip.textContent = ex.days_left >= 0 ? `tra ${ex.days_left}g esame` : "Esame passato";
        examChip.classList.remove("hidden");
      } else {
        examChip.classList.add("hidden");
      }
    }
  }

  function _jumpToLessonViaWikilink(lessonId, tab = null) {
    if (typeof window.openLessonViaWikilink === "function") {
      window.openLessonViaWikilink(lessonId, tab || state.currentTab || "chat");
    } else {
      openLesson(lessonId, tab || state.currentTab || "chat");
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
        ${hasObs ? `<button type="button" class="comp-link-obs" data-jump-obs="${escapeHtml(item.obsidian_uri)}" title="Apri direttamente in Obsidian" aria-label="Apri ${escapeHtml(title)} in Obsidian">↗</button>` : ""}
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
    const skLinksCountEl = $("sk-tab-links-count");
    if (skLinksCountEl) skLinksCountEl.textContent = String(outgoing.length + backlinks.length);

    const innerHtml = `
      <div class="comp-section">
        <div class="comp-kicker"><span>Wikilink nella nota</span><span class="comp-count-pill">${outgoing.length}</span></div>
        ${
          outgoing.length
            ? outgoing.map((it) => _renderLinkCard(it, false)).join("")
            : '<div class="muted small comp-empty">Nessun [[wikilink]] presente nella nota.</div>'
        }
      </div>

      <div class="comp-section">
        <div class="comp-kicker"><span>Backlink entranti</span><span class="comp-count-pill">${backlinks.length}</span></div>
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
      container.querySelectorAll("[data-jump-lesson]").forEach((btn) => {
        btn.onclick = () => _jumpToLessonViaWikilink(btn.dataset.jumpLesson, state.currentTab || "chat");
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
      container.querySelector("#comp-collapse-left")?.addEventListener("click", toggleLeftPane);
      container.querySelector("#comp-expand-left")?.addEventListener("click", toggleLeftPane);
    };

    if (wrap) {
      if (_leftCollapsed) {
        wrap.innerHTML = `<button type="button" id="comp-expand-left" class="comp-rail-expand" title="Espandi pannello contesto Obsidian" aria-label="Espandi pannello contesto Obsidian">›</button>`;
      } else {
        wrap.innerHTML = `
          <div class="comp-pane-head">
            <span class="comp-pane-head-title">Contesto Obsidian</span>
            <button type="button" id="comp-collapse-left" class="comp-pane-toggle" title="Comprimi pannello contesto" aria-label="Comprimi pannello contesto">‹</button>
          </div>
          ${innerHtml}
        `;
      }
      bindLinks(wrap);
    }
    if (tabPane) {
      tabPane.innerHTML = innerHtml;
      bindLinks(tabPane);
    }
  }

  function renderOutlineIntoReader() {
    const outWrap = $("reader-outline-list");
    if (!outWrap || !state.currentLessonDetail) return;
    const md = state.currentLessonDetail.lesson.content_md || "";
    const stripped = md.replace(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/, "");
    const headings = [];
    for (const line of stripped.split(/\r?\n/)) {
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
                 <strong>? ${escapeHtml(_doubtLabel(pendingDoubts.length))}</strong>
                 <div>${_renderInlineMathHtml(pendingDoubts[0].topic)}</div>
                 <button type="button" class="tufte-doubt-btn" id="tufte-propose-patch">Proponi patch →</button>
               </div>
             </div>`
          : ""
      }
    `;
    col.querySelectorAll("[data-tufte-lesson]").forEach((b) => {
      b.onclick = () => _jumpToLessonViaWikilink(b.dataset.tufteLesson, "theory");
    });
    col.querySelectorAll("[data-tufte-obs]").forEach((b) => {
      b.onclick = () => openInObsidianUri(b.dataset.tufteObs);
    });
    $("tufte-propose-patch")?.addEventListener("click", () => {
      proposePatch({ doubt_ids: pendingDoubts.map((x) => x.id) });
    });
  }

  function _renderDiffHunksHtml(hunks, startLine = 1) {
    if (!Array.isArray(hunks) || hunks.length === 0) {
      return '<div class="diff-line ctx"><span class="diff-ln">—</span><span>Nessuna anteprima disponibile.</span></div>';
    }
    let lineNo = Number.isFinite(Number(startLine)) && Number(startLine) > 0 ? Number(startLine) : 1;
    return hunks
      .map((h) => {
        const isAdd = h.type === "add";
        const cls = isAdd ? "add" : "ctx";
        const lnLabel = h.line != null ? (isAdd ? `+${h.line}` : String(h.line)) : isAdd ? `+${lineNo}` : String(lineNo);
        lineNo += 1;
        const prefix = isAdd ? "+ " : "";
        return `<div class="diff-line ${cls}"><span class="diff-ln">${escapeHtml(lnLabel)}</span><span class="diff-code">${escapeHtml(prefix + (h.text || ""))}</span></div>`;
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

  function _renderStepperHtml(pendingCount, hasPatch) {
    const s1Cls = pendingCount > 0 ? "active-warn" : "done";
    const s2Cls = hasPatch ? "active-ok" : _patchBusy ? "active-ok" : "";
    const s1Text = pendingCount > 0 ? `1. ${_doubtLabel(pendingCount)}` : "1. 0 dubbi";
    const s2Text = _patchBusy ? "2. Analisi…" : hasPatch ? "2. Diff pronta" : "2. Diff";
    return `
      <div class="comp-stepper" aria-label="Avanzamento patch Obsidian">
        <span class="comp-step ${s1Cls}">${escapeHtml(s1Text)}</span>
        <span class="comp-step-arrow" aria-hidden="true">→</span>
        <span class="comp-step ${s2Cls}">${escapeHtml(s2Text)}</span>
        <span class="comp-step-arrow" aria-hidden="true">→</span>
        <span class="comp-step">3. Vault</span>
      </div>
    `;
  }

  function _renderActiveDoubtCardHtml(pendingDoubts) {
    if (!pendingDoubts.length) return "";
    const d = pendingDoubts[0];
    return `
      <div class="comp-doubt-card">
        <div class="comp-doubt-kicker">
          <span>⚠ Dubbio aperto</span>
          ${pendingDoubts.length > 1 ? `<span class="muted">1 di ${pendingDoubts.length}</span>` : '<span class="muted">collegato alla patch</span>'}
        </div>
        <div class="comp-doubt-topic">${_renderInlineMathHtml(d.topic)}</div>
        ${d.detail ? `<div class="comp-doubt-detail">${_renderInlineMathHtml(d.detail)}</div>` : ""}
        <div class="comp-doubt-actions">
          <button type="button" class="btn btn-secondary btn-xs" id="comp-doubt-ask">Chiedi al Tutor</button>
          <button type="button" class="btn btn-ghost btn-xs" id="comp-doubt-remove" data-doubt-id="${escapeHtml(d.id)}">Rimuovi</button>
        </div>
      </div>
    `;
  }

  function renderPatchPanel() {
    const pane = $("companion-patch-pane");
    const patchTabPane = $("patch-tab-content");
    const inlineWrap = $("sidekick-patch-inline");
    const d = state.currentLessonDetail;
    if (!d) return;

    const pendingDoubts = (state.doubts || []).filter((x) => !x.integrated);
    const skPatchCnt = $("sk-tab-patch-count");
    if (skPatchCnt) skPatchCnt.textContent = String(_activePatch ? 1 : pendingDoubts.length);
    const stepperHtml = _renderStepperHtml(pendingDoubts.length, Boolean(_activePatch));
    const doubtCardHtml = _renderActiveDoubtCardHtml(pendingDoubts);
    let bodyHtml = "";

    const hasChatMessages = (state.chatMessages || []).some((m) => !m.pending && !m.streaming && (m.content || "").trim());
    if (_patchBusy) {
      bodyHtml = `
        <div class="quiz-pending" style="padding:18px 0"><span class="spinner"></span><span>Preparazione patch chirurgica…</span></div>
      `;
    } else if (!_activePatch) {
      bodyHtml = `
        <p class="comp-patch-desc">
          Discuti il tuo dubbio in chat e poi genera una <strong>patch chiara e sintetica</strong> dall&#39;intera conversazione (backup automatico prima di scrivere).
        </p>
        <div class="comp-patch-actions">
          <button type="button" class="btn btn-secondary btn-full" id="comp-propose-from-doubts" ${pendingDoubts.length === 0 && !hasChatMessages ? "disabled" : ""}>
            ${hasChatMessages ? "⊕ Genera patch dalla conversazione" : pendingDoubts.length > 0 ? `⊕ Genera patch da ${_doubtLabel(pendingDoubts.length)}` : "⊕ Genera patch dalla conversazione"}
          </button>
        </div>
      `;
    } else {
      const p = _activePatch;
      const fname = p.obsidian_rel_path ? p.obsidian_rel_path.split("/").pop() : `${d.lesson.number_prefix || ""} ${d.lesson.title}.md`;
      const courseFolder = d.course?.obsidian_folder || "";
      const renderedPatchHtml =
        typeof renderMarkdownWithMath === "function"
          ? renderMarkdownWithMath(p.patch_md || "", courseFolder)
          : `<pre>${escapeHtml(p.patch_md || "")}</pre>`;
      const scopeBadge =
        p.source_scope === "conversation"
          ? `<span class="comp-patch-scope-pill">Intera conversazione</span>`
          : p.source_scope === "message"
          ? `<span class="comp-patch-scope-pill">Singola risposta</span>`
          : "";
      const clearChatOptHtml = hasChatMessages
        ? `<label class="comp-clear-chat-opt">
             <input type="checkbox" id="comp-clear-chat-after" ${_clearChatAfterApply ? "checked" : ""} />
             <span>Pulisci chat dopo aver applicato la patch</span>
           </label>`
        : "";
      bodyHtml = `
        <div class="diff-card">
          <div class="diff-file">
            <span class="diff-fname" title="${escapeHtml(fname)}">${escapeHtml(fname)}</span>
            <div class="diff-view-toggle" role="group" aria-label="Modalità anteprima patch">
              <button type="button" class="${_patchViewMode === "rendered" ? "active" : ""}" id="comp-mode-rendered" aria-pressed="${_patchViewMode === "rendered"}">Anteprima</button>
              <button type="button" class="${_patchViewMode === "diff" ? "active" : ""}" id="comp-mode-preview" aria-pressed="${_patchViewMode === "diff"}">Diff</button>
              <button type="button" class="${_patchViewMode === "edit" ? "active" : ""}" id="comp-mode-edit" aria-pressed="${_patchViewMode === "edit"}">Modifica</button>
            </div>
          </div>
          ${
            p.applied_location || scopeBadge
              ? `<div class="comp-patch-loc-bar">
                   <span class="comp-patch-loc-text" title="${escapeHtml(p.applied_location || "")}">📍 ${escapeHtml(p.applied_location || "in-place")}</span>
                   ${scopeBadge}
                 </div>`
              : ""
          }
          ${
            _patchViewMode === "edit"
              ? `<textarea id="comp-patch-editor" class="raw-editor comp-patch-textarea" rows="10">${escapeHtml(p.patch_md)}</textarea>`
              : _patchViewMode === "diff"
              ? `<div class="diff-body">${_renderDiffHunksHtml(p.diff_hunks, p.start_line || 1)}</div>`
              : `<div class="comp-patch-rendered markdown-body">${renderedPatchHtml}</div>`
          }
        </div>
        <div class="comp-patch-refine-row">
          <input type="text" id="comp-patch-refine-input" class="comp-patch-refine-input" placeholder="Affina patch (es. più breve, aggiungi tabella, meno conti)…" />
          <button type="button" class="btn btn-secondary btn-xs" id="comp-patch-refine-btn">Affina</button>
        </div>
        <div class="comp-patch-actions">
          ${clearChatOptHtml}
          <button type="button" class="btn btn-success btn-full" id="comp-apply-patch">
            ✓ Applica patch${d.lesson.obsidian_uri ? " e apri in Obsidian" : ""}
          </button>
          <div class="comp-patch-sub-actions">
            <span class="comp-patch-meta">+${p.added_lines || 1} righe · ${escapeHtml(p.applied_location || "in-place")}</span>
            <button type="button" class="btn btn-ghost btn-sm" id="comp-discard-patch">Scarta</button>
          </div>
          <div class="comp-backup-hint">Backup automatico prima di scrivere nel vault</div>
        </div>
      `;
    }

    const syncEditedTextarea = (el) => {
      const ed = el.querySelector("#comp-patch-editor");
      if (ed && _activePatch) {
        _activePatch.patch_md = ed.value;
        _activePatch.added_lines = ed.value.trim() ? ed.value.trim().split(/\r?\n/).length : 0;
        _activePatch.diff_hunks = ed.value
          .trim()
          .split(/\r?\n/)
          .filter((t) => t.length > 0)
          .map((t) => ({ type: "add", text: t }));
      }
    };

    const bindPatchEvents = (el) => {
      if (!el) return;
      el.querySelector("#comp-collapse-right")?.addEventListener("click", toggleRightPane);
      el.querySelector("#comp-expand-right")?.addEventListener("click", toggleRightPane);
      el.querySelector("#comp-propose-from-doubts")?.addEventListener("click", () => {
        if (hasChatMessages) {
          proposePatch({ scope: "conversation" });
        } else {
          proposePatch(pendingDoubts.length > 0 ? { doubt_ids: pendingDoubts.map((x) => x.id), scope: "doubts" } : { scope: "conversation" });
        }
      });
      el.querySelector("#comp-mode-rendered")?.addEventListener("click", () => {
        if (_patchViewMode === "rendered") return;
        if (_patchViewMode === "edit") syncEditedTextarea(el);
        _patchViewMode = "rendered";
        renderPatchPanel();
      });
      el.querySelector("#comp-mode-preview")?.addEventListener("click", () => {
        if (_patchViewMode === "diff") return;
        if (_patchViewMode === "edit") syncEditedTextarea(el);
        _patchViewMode = "diff";
        renderPatchPanel();
      });
      el.querySelector("#comp-mode-edit")?.addEventListener("click", () => {
        if (_patchViewMode === "edit") return;
        _patchViewMode = "edit";
        renderPatchPanel();
      });
      el.querySelector("#comp-clear-chat-after")?.addEventListener("change", (e) => {
        _clearChatAfterApply = Boolean(e.currentTarget.checked);
      });
      const triggerRefine = () => {
        const inp = el.querySelector("#comp-patch-refine-input");
        const instruction = (inp?.value || "").trim();
        if (!instruction) {
          inp?.focus();
          return toast("Scrivi come vuoi affinare la patch", "err");
        }
        if (_patchViewMode === "edit") syncEditedTextarea(el);
        const baseOpts = _lastPatchRequestOpts || {};
        proposePatch({
          scope: _activePatch?.source_scope || baseOpts.scope || "conversation",
          message_id: baseOpts.message_id || null,
          doubt_ids: _activePatch?.doubt_ids?.length ? _activePatch.doubt_ids : baseOpts.doubt_ids || null,
          previous_patch_md: _activePatch?.patch_md || "",
          instruction,
        });
      };
      el.querySelector("#comp-patch-refine-btn")?.addEventListener("click", triggerRefine);
      el.querySelector("#comp-patch-refine-input")?.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          triggerRefine();
        }
      });
      el.querySelector("#comp-discard-patch")?.addEventListener("click", () => {
        _activePatch = null;
        _patchViewMode = "rendered";
        _lastPatchRequestOpts = null;
        renderPatchPanel();
      });
      el.querySelector("#comp-apply-patch")?.addEventListener("click", (e) => {
        if (_patchViewMode === "edit") syncEditedTextarea(el);
        const chk = el.querySelector("#comp-clear-chat-after");
        if (chk) _clearChatAfterApply = Boolean(chk.checked);
        applyActivePatch(e.currentTarget, false);
      });
      el.querySelector("#comp-doubt-ask")?.addEventListener("click", () => {
        const input = $("chat-input");
        const first = pendingDoubts[0];
        if (input && first) {
          showTab("chat");
          input.value = `Chiariscimi questo dubbio: ${first.topic}`;
          input.focus();
        }
      });
      el.querySelector("#comp-doubt-remove")?.addEventListener("click", async (e) => {
        const id = e.currentTarget.dataset.doubtId;
        if (!id) return;
        try {
          await api(`/api/doubts/${id}`, { method: "DELETE" });
          state.doubts = (state.doubts || []).filter((x) => x.id !== id);
          if (state.currentLessonDetail) state.currentLessonDetail.doubts = state.doubts;
          if (typeof renderDoubtsList === "function") renderDoubtsList();
          renderPatchPanel();
          renderTufteMargin();
          toast("Dubbio rimosso");
        } catch (err) {
          toast(err.message || "Errore rimozione dubbio", "err");
        }
      });
      el.querySelector("#comp-btn-improve")?.addEventListener("click", () => {
        showTab("theory");
        if ($("theory-ai-drawer")) $("theory-ai-drawer").open = true;
        if ($("theory-mode-select")) $("theory-mode-select").value = "improve";
        generateTheory();
      });
      el.querySelector("#comp-btn-notation")?.addEventListener("click", () => extractCurrentLessonNotation());
    };

    if (pane) {
      if (_rightCollapsed) {
        pane.innerHTML = `<button type="button" id="comp-expand-right" class="comp-rail-expand" title="Espandi pannello Punti critici e Patch" aria-label="Espandi pannello Punti critici e Patch">‹</button>`;
      } else {
        const pillBadge = pendingDoubts.length
          ? `<span class="badge badge-warning">${escapeHtml(_doubtLabel(pendingDoubts.length))}</span>`
          : _activePatch
          ? `<span class="badge badge-success">Pronta</span>`
          : `<span class="badge badge-muted">In attesa</span>`;
        pane.innerHTML = `
          <div class="comp-pane-head">
            <span class="comp-pane-head-title">Punti critici &amp; Patch</span>
            <div class="comp-pane-head-right">
              ${pillBadge}
              <button type="button" id="comp-collapse-right" class="comp-pane-toggle" title="Comprimi pannello patch" aria-label="Comprimi pannello patch">›</button>
            </div>
          </div>
          ${stepperHtml}
          ${doubtCardHtml}
          ${bodyHtml}
          <div class="comp-divider"></div>
          ${_renderOrchCardHtml()}
        `;
      }
      bindPatchEvents(pane);
    }
    if (patchTabPane) {
      const stickyApply = _activePatch
        ? `<div class="sk-patch-sticky-foot">
             <button type="button" class="btn btn-success btn-full" id="comp-apply-patch">✓ Applica patch su Obsidian</button>
             <div class="comp-backup-hint">Backup automatico prima di scrivere nel vault</div>
           </div>`
        : "";
      patchTabPane.innerHTML = stepperHtml + doubtCardHtml + bodyHtml + stickyApply;
      // Remove duplicate non-sticky apply button inside Sidekick tab when sticky footer is shown
      if (_activePatch) {
        patchTabPane.querySelector(".comp-patch-actions #comp-apply-patch")?.remove();
      }
      bindPatchEvents(patchTabPane);
    }
    if (inlineWrap) {
      inlineWrap.classList.add("hidden");
      inlineWrap.innerHTML = "";
    }
  }

  async function proposePatch(opts = {}) {
    const d = state.currentLessonDetail;
    if (!d || _patchBusy) return;
    if (_rightCollapsed) {
      _rightCollapsed = false;
      _writeBool(RIGHT_COLLAPSED_KEY, false);
      applyLayoutClasses();
    }
    _patchBusy = true;
    _patchViewMode = "rendered";
    if (!opts.previous_patch_md) {
      _clearChatAfterApply = true;
      _lastPatchRequestOpts = {
        scope: opts.scope || "auto",
        message_id: opts.message_id || null,
        doubt_ids: opts.doubt_ids || null,
      };
    }
    if (document.body.classList.contains("sidekick-mode")) {
      showTab("patch");
    }
    renderPatchPanel();
    try {
      const res = await api(`/api/lessons/${d.lesson.id}/propose-patch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_id: opts.message_id || null,
          doubt_ids: opts.doubt_ids || null,
          instruction: opts.instruction || "",
          scope: opts.scope || "auto",
          previous_patch_md: opts.previous_patch_md || "",
          model: opts.model || getSavedModel("chat_model"),
        }),
      });
      _activePatch = res;
      toast(opts.previous_patch_md ? "Patch affinata e pronta" : "Patch pronta per la revisione");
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
    const shouldClearChat = Boolean(
      _clearChatAfterApply && (state.chatMessages || []).length > 0
    );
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
          clear_chat: shouldClearChat,
        }),
      });
      _activePatch = null;
      _patchViewMode = "rendered";
      _lastPatchRequestOpts = null;
      state.obsidianFileState = res.file_state || state.obsidianFileState;
      const uri = res.obsidian_uri || res.lesson?.obsidian_uri || "";
      toast(
        res.chat_cleared
          ? `Patch applicata e chat ripulita (${res.applied_location || "in-place"})`
          : `Patch applicata (${res.applied_location || "in-place"})`
      );
      await openLesson(d.lesson.id, state.currentTab || "chat", { preserveHistory: true });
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
    _patchViewMode = "rendered";
    _clearChatAfterApply = true;
    _lastPatchRequestOpts = null;
    syncHeaderMeta();
    renderLinksPanel();
    renderOutlineIntoReader();
    renderTufteMargin();
    renderPatchPanel();
    applyLayoutClasses();
  }

  function init() {
    _leftCollapsed = _readBool(LEFT_COLLAPSED_KEY);
    _rightCollapsed = _readBool(RIGHT_COLLAPSED_KEY);
    const stored = _readStoredMode();
    if (stored && stored !== "sidekick") _layoutMode = stored;
    if (stored === "sidekick" || _urlRequestsSidekick()) _manualSidekick = true;

    document.querySelectorAll("#lesson-layout-switch button").forEach((btn) => {
      btn.onclick = () => setLayoutMode(btn.dataset.layout);
    });
    $("btn-exit-sidekick")?.addEventListener("click", () => {
      setLayoutMode(_layoutMode === "reader" ? "reader" : "companion");
    });
    $("btn-menu-mode-companion")?.addEventListener("click", () => {
      if (typeof _openLessonOverflowMenu === "function") _openLessonOverflowMenu(false);
      setLayoutMode("companion");
    });
    $("btn-menu-mode-reader")?.addEventListener("click", () => {
      if (typeof _openLessonOverflowMenu === "function") _openLessonOverflowMenu(false);
      setLayoutMode("reader");
    });
    document.querySelectorAll("#sidekick-tabs-bar .sk-tab-btn").forEach((btn) => {
      btn.onclick = () => showTab(btn.dataset.skTab);
    });
    $("btn-lesson-theme-toggle")?.addEventListener("click", () => {
      const cur = document.documentElement.dataset.theme === "carta" ? "carta" : "dark";
      const next = cur === "carta" ? "dark" : "carta";
      if (typeof applyUiTheme === "function") applyUiTheme(next, { persistBackend: true });
    });
    $("btn-toggle-editor")?.addEventListener("click", () => {
      if ($("theory-ai-drawer")) $("theory-ai-drawer").open = true;
    });
    $("btn-open-obsidian")?.addEventListener("click", () => {
      const uri = state.currentLessonDetail?.lesson?.obsidian_uri || "";
      openInObsidianUri(uri);
    });
    $("sk-q-quiz")?.addEventListener("click", () => showTab("quiz"));
    $("sk-q-improve")?.addEventListener("click", () => {
      showTab("theory");
      if ($("theory-ai-drawer")) $("theory-ai-drawer").open = true;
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
    applyLayoutClasses,
    applyResponsiveSidekick,
    syncHeaderMeta,
    toggleLeftPane,
    toggleRightPane,
    getLayoutMode: () => (_isSidekickActive() ? "sidekick" : _layoutMode),
  };
})();
