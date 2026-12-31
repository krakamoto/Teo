// ---------------------------------------------------------------------------
// Preparazione Esami (Scritto & Orale) — Frontend Module
// ---------------------------------------------------------------------------

(() => {
  const examState = {
    courseId: null,
    course: null,
    overview: null,
    subview: "generator", // "generator" | "profile" | "archive" | "sessions"
    scopeMode: "completed",
    rangeEndPos: null,
    manualLessonIds: new Set(),
    selectedItemIds: new Set(),
    filterType: "all",
    filterReadiness: "all",
    archiveUploadTab: "files", // "files" | "text" | "obsidian"
    archiveUploadMode: "separate", // "separate" | "single"
    archiveSelectedMaterialId: "all", // "all" | material.id
    archiveSearchQuery: "",
    archiveUploadFormOpen: false,
    sessionsHistoryCollapsed: false,
    sessionsAssistantOpen: true,
    sessionsAssistantTab: "cheatsheet", // "cheatsheet" | "qa"
    sessionsQaExIdx: 0,
    obsidianRelPath: "",
    obsidianSelectedPaths: new Set(),
    activeSession: null,
    activeMessages: [],
    revealedHints: new Map(), // exIdx -> count
    genMode: "written_single",
    genSourceMode: "archive", // "archive" | "selected"
    genUseVerbatim: false,
    genNumItems: 2,
    genAutoNumItems: false,
    genDifficulty: "esame",
    genTimerMin: "",
    genPrioritizeWeak: true,
    genAdaptMixed: true,
    genInstructions: "",
    genStrategyPrefs: new Set(),
    genTwoPhase: true,
    defaultsHydratedForCourse: null,
    cheatsheetViewMode: "notes", // "barebones" | "notes"
    cheatsheetScope: "perimeter", // "perimeter" | "all"
    cheatsheetShowSuggestions: false,
    cockpitAdvancedOpen: false,
    playbookDurationMin: "",
    playbookPrefs: new Set(),
    playbookNotes: "",
    pollTimer: null,
    timer: {
      sessionId: null,
      remainingSec: 0,
      running: false,
      intervalId: null,
    },
    oralPendingAttachments: [],
    oralStreamingText: "",
    oralStreamingActive: false,
    lastGenerationError: null,
    sessionWatchers: new Map(), // sessionId -> { timerId, courseId, inFlight, cancelling }
    solutionWatchers: new Map(), // sessionId -> { timerId, courseId, inFlight }
  };

  function _root() {
    return document.getElementById("exam-workspace-root");
  }

  function _stopPolling() {
    if (examState.pollTimer !== null) {
      clearTimeout(examState.pollTimer);
      examState.pollTimer = null;
    }
  }

  function _stopTimer() {
    if (examState.timer.intervalId !== null) {
      clearInterval(examState.timer.intervalId);
      examState.timer.intervalId = null;
    }
    examState.timer.running = false;
  }

  function _formatTimer(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const hh = Math.floor(s / 3600);
    const mm = Math.floor((s % 3600) / 60);
    const ss = s % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return hh > 0 ? `${hh}:${pad(mm)}:${pad(ss)}` : `${pad(mm)}:${pad(ss)}`;
  }

  function _modeLabel(mode) {
    if (mode === "written_single") return "Esercizio Scritto";
    if (mode === "written_mock") return "Simulazione Scritta";
    if (mode === "oral_interview") return "Colloquio Orale";
    if (mode === "oral_cards") return "Schede Orale";
    return mode || "Esame";
  }

  function _formatPhaseLabel(phase) {
    if (phase === "queued") return "In coda (altre generazioni AI attive)";
    if (phase === "starting") return "Avvio generazione...";
    if (phase === "thinking") return "Ragionamento AI in corso";
    if (phase === "working") return "Elaborazione";
    if (phase === "writing") return "Scrittura esercizi";
    if (phase === "saving") return "Salvataggio sessione";
    return "Generazione in corso";
  }

  function _fmtCount(n) {
    if (typeof formatCompactCount === "function") return formatCompactCount(n);
    const v = Math.max(0, Number(n) || 0);
    return v < 1000 ? String(Math.round(v)) : `${(v / 1000).toFixed(1)}k`;
  }

  function _fmtElapsed(sec) {
    if (typeof formatElapsedIt === "function") return formatElapsedIt(sec);
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
  }

  function _formatProgressSummary(sess) {
    const p = sess?.generation_progress;
    if (!p) return "Elaborazione in background...";
    const parts = [_formatPhaseLabel(p.phase)];
    if (p.thinking_tokens > 0) parts.push(`${_fmtCount(p.thinking_tokens)} token pensiero`);
    if (p.chars > 0) parts.push(`${_fmtCount(p.chars)} car.`);
    return parts.join(" · ");
  }

  function _formatProgressMetrics(sess) {
    const p = sess?.generation_progress;
    if (!p) return "In attesa di aggiornamenti dallo stream AI...";
    const bits = [];
    if (p.phase === "queued" && p.queue_position > 0) bits.push(`Posizione in coda: #${p.queue_position}`);
    if (p.elapsed_seconds > 0) bits.push(`Tempo trascorso: ${_fmtElapsed(p.elapsed_seconds)}`);
    if (p.thinking_tokens > 0) bits.push(`Pensiero: ${_fmtCount(p.thinking_tokens)} token`);
    if (p.chars > 0) bits.push(`Testo: ${_fmtCount(p.chars)} car.`);
    return bits.length > 0 ? bits.join(" · ") : "Inizializzazione modello...";
  }

  function _stopSolutionsWatcher(sessionId) {
    const w = examState.solutionWatchers.get(sessionId);
    if (!w) return;
    if (w.timerId !== null) clearTimeout(w.timerId);
    examState.solutionWatchers.delete(sessionId);
  }

  function _renderExerciseSolutionHtml(ex, idx) {
    const folder = examState.course?.obsidian_folder || "";
    if ((ex.solution_md || "").trim()) {
      return `<details class="exam-solution-box">
                <summary style="cursor:pointer;font-weight:600;">Soluzione passo-passo</summary>
                <div class="markdown-body" style="margin-top:8px;">${renderMarkdownWithMath(ex.solution_md, folder)}</div>
              </details>`;
    }
    if (ex.solution_status === "generating") {
      return `<div class="exam-sol-pending">
                <div class="row-gap">
                  <span class="spinner"></span>
                  <span class="small">Soluzione passo-passo in preparazione in background...</span>
                </div>
              </div>`;
    }
    const errHtml = ex.solution_error
      ? `<div class="small muted">${escapeHtml(ex.solution_error)}</div>`
      : "";
    return `<div class="exam-sol-pending">
              <div>
                <strong class="small">${ex.solution_status === "failed" ? "Generazione soluzione non riuscita" : "Soluzione passo-passo non ancora disponibile"}</strong>
                ${errHtml}
              </div>
              <button type="button" class="btn btn-secondary btn-xs btn-ex-gen-solution" data-ex="${idx}">Genera soluzione passo-passo</button>
            </div>`;
  }

  function _bindSolutionGenButton(scopeEl, sessionId) {
    if (!scopeEl) return;
    scopeEl.querySelectorAll(".btn-ex-gen-solution").forEach((btn) => {
      btn.onclick = async () => {
        const exIdx = Number(btn.dataset.ex);
        const wrap = document.getElementById(`exam-ex-sol-wrap-${exIdx}`);
        const sess = examState.activeSession;
        if (sess?.exercises?.[exIdx]) {
          sess.exercises[exIdx].solution_status = "generating";
          sess.exercises[exIdx].solution_error = "";
          if (wrap) wrap.innerHTML = _renderExerciseSolutionHtml(sess.exercises[exIdx], exIdx);
        } else {
          setButtonLoading(btn, true, "Generazione...");
        }
        try {
          const model = document.getElementById("exam-model-select")?.value || getSavedModel("exam_model") || "";
          const res = await api(`/api/exam/sessions/${encodeURIComponent(sessionId)}/exercises/${exIdx}/solution`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model }),
          });
          if (examState.activeSession?.id === sessionId && res.exercise) {
            examState.activeSession.exercises[exIdx] = {
              ...examState.activeSession.exercises[exIdx],
              solution_md: res.exercise.solution_md || "",
              solution_status: res.exercise.solution_status || "ready",
              solution_error: res.exercise.solution_error || "",
            };
            const curWrap = document.getElementById(`exam-ex-sol-wrap-${exIdx}`);
            if (curWrap) {
              curWrap.innerHTML = _renderExerciseSolutionHtml(examState.activeSession.exercises[exIdx], exIdx);
              _bindSolutionGenButton(curWrap, sessionId);
            }
          }
          toast("Soluzione passo-passo pronta!");
          if (typeof scheduleUsageRefresh === "function") scheduleUsageRefresh();
        } catch (err) {
          toast(err.message, "err");
          if (examState.activeSession?.id === sessionId && examState.activeSession.exercises?.[exIdx]) {
            examState.activeSession.exercises[exIdx].solution_status = "failed";
            examState.activeSession.exercises[exIdx].solution_error = err.message || "";
            const curWrap = document.getElementById(`exam-ex-sol-wrap-${exIdx}`);
            if (curWrap) {
              curWrap.innerHTML = _renderExerciseSolutionHtml(examState.activeSession.exercises[exIdx], exIdx);
              _bindSolutionGenButton(curWrap, sessionId);
            }
          }
        }
      };
    });
  }

  function _ensureSolutionsWatcher(sess) {
    if (!sess || sess.status !== "in_corso") return;
    if (sess.mode !== "written_single" && sess.mode !== "written_mock") return;
    const hasPendingSol =
      Boolean(sess.solutions_progress) ||
      (sess.exercises || []).some((ex) => ex && ex.solution_status === "generating");
    if (!hasPendingSol) {
      _stopSolutionsWatcher(sess.id);
      return;
    }
    const sid = sess.id;
    if (examState.solutionWatchers.has(sid)) return;
    const watcher = { timerId: null, courseId: sess.course_id, inFlight: false };
    examState.solutionWatchers.set(sid, watcher);

    const pollOnce = async () => {
      const curW = examState.solutionWatchers.get(sid);
      if (!curW) return;
      if (curW.inFlight) {
        curW.timerId = setTimeout(pollOnce, 2800);
        return;
      }
      curW.inFlight = true;
      try {
        const res = await fetch(`/api/exam/sessions/${encodeURIComponent(sid)}`, { cache: "no-store" });
        if (!examState.solutionWatchers.has(sid)) return;
        if (!res.ok) {
          curW.timerId = setTimeout(pollOnce, 3500);
          return;
        }
        const data = await res.json();
        const latest = data.session;
        if (!latest) {
          _stopSolutionsWatcher(sid);
          return;
        }

        // Targeted DOM patch ONLY for solution wrappers so drafts/scroll/open details are preserved
        if (examState.activeSession?.id === sid && Array.isArray(latest.exercises)) {
          const curExs = examState.activeSession.exercises || [];
          latest.exercises.forEach((lex, idx) => {
            if (!curExs[idx] || !lex) return;
            const changed =
              (curExs[idx].solution_md || "") !== (lex.solution_md || "") ||
              (curExs[idx].solution_status || "") !== (lex.solution_status || "") ||
              (curExs[idx].solution_error || "") !== (lex.solution_error || "");
            if (changed) {
              curExs[idx].solution_md = lex.solution_md || "";
              curExs[idx].solution_status = lex.solution_status || "";
              curExs[idx].solution_error = lex.solution_error || "";
              const wrap = document.getElementById(`exam-ex-sol-wrap-${idx}`);
              if (wrap) {
                wrap.innerHTML = _renderExerciseSolutionHtml(curExs[idx], idx);
                _bindSolutionGenButton(wrap, sid);
              }
            }
          });
          examState.activeSession.solutions_progress = latest.solutions_progress || null;
        }

        const stillRunning =
          Boolean(latest.solutions_progress) ||
          (latest.exercises || []).some((ex) => ex && ex.solution_status === "generating");
        if (!stillRunning) {
          _stopSolutionsWatcher(sid);
          if (typeof scheduleUsageRefresh === "function") scheduleUsageRefresh();
          if (examState.courseId === latest.course_id && examState.overview?.sessions) {
            const idx = examState.overview.sessions.findIndex((x) => x.id === sid);
            if (idx !== -1) {
              examState.overview.sessions[idx] = { ...examState.overview.sessions[idx], ...latest };
            }
          }
          if ((latest.exercises || []).some((ex) => ex && (ex.solution_md || "").trim())) {
            toast("Soluzioni passo-passo pronte!");
          }
          return;
        }
        curW.timerId = setTimeout(pollOnce, 2800);
      } catch {
        if (examState.solutionWatchers.has(sid)) {
          curW.timerId = setTimeout(pollOnce, 3500);
        }
      } finally {
        curW.inFlight = false;
      }
    };

    watcher.timerId = setTimeout(pollOnce, 2200);
  }

  function _stopSessionWatcher(sessionId) {
    const w = examState.sessionWatchers.get(sessionId);
    if (!w) return;
    if (w.timerId !== null) clearTimeout(w.timerId);
    examState.sessionWatchers.delete(sessionId);
  }

  function _updateLiveProgressDom(sess) {
    const phaseEl = document.getElementById("exam-gen-live-phase");
    const metricsEl = document.getElementById("exam-gen-live-metrics");
    if (!phaseEl && !metricsEl) return false;
    const p = sess?.generation_progress;
    if (phaseEl) phaseEl.textContent = p ? _formatPhaseLabel(p.phase) : "Generazione in background...";
    if (metricsEl) metricsEl.textContent = _formatProgressMetrics(sess);
    return true;
  }

  async function _cancelGeneratingSession(sessionId, { showToast = true } = {}) {
    const w = examState.sessionWatchers.get(sessionId);
    if (w) w.cancelling = true;
    _stopSessionWatcher(sessionId);
    endJob(`exam-gen:${sessionId}`);
    try {
      const res = await api(`/api/exam/sessions/${encodeURIComponent(sessionId)}/cancel`, {
        method: "POST",
      });
      if (res.deleted) {
        if (examState.activeSession?.id === sessionId) {
          examState.activeSession = null;
          examState.activeMessages = [];
          examState.subview = "generator";
        }
        if (showToast) toast("Generazione annullata.");
      } else if (res.session) {
        if (examState.activeSession?.id === sessionId) {
          examState.activeSession = res.session;
        }
        if (showToast) toast("La sessione era già stata completata.");
      }
      await refreshOverview({ silent: true });
      renderWorkspace();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function _ensureSessionWatcher(sess) {
    if (!sess || sess.status !== "generating") return;
    const sid = sess.id;
    const jobKey = `exam-gen:${sid}`;
    if (!state.activeJobs.has(jobKey)) {
      startJob(jobKey, `Esame: ${_modeLabel(sess.mode)}`, {
        onCancel: () => {
          _cancelGeneratingSession(sid, { showToast: false });
        },
      });
    }
    setJobProgress(jobKey, { detail: _formatProgressSummary(sess) });

    if (examState.sessionWatchers.has(sid)) return;
    const watcher = { timerId: null, courseId: sess.course_id, inFlight: false, cancelling: false };
    examState.sessionWatchers.set(sid, watcher);

    const pollOnce = async () => {
      const curWatcher = examState.sessionWatchers.get(sid);
      if (!curWatcher || curWatcher.cancelling) return;
      if (curWatcher.inFlight) {
        curWatcher.timerId = setTimeout(pollOnce, 1800);
        return;
      }
      curWatcher.inFlight = true;
      try {
        const res = await fetch(`/api/exam/sessions/${encodeURIComponent(sid)}`, { cache: "no-store" });
        if (!examState.sessionWatchers.has(sid) || curWatcher.cancelling) return;
        if (res.status === 404) {
          _stopSessionWatcher(sid);
          endJob(jobKey);
          return;
        }
        if (!res.ok) {
          curWatcher.timerId = setTimeout(pollOnce, 2500);
          return;
        }
        const data = await res.json();
        const latest = data.session;
        if (!latest || curWatcher.cancelling || !examState.sessionWatchers.has(sid)) return;

        if (latest.status === "generating") {
          setJobProgress(jobKey, { detail: _formatProgressSummary(latest) });
          if (examState.courseId === latest.course_id && examState.overview?.sessions) {
            const idx = examState.overview.sessions.findIndex((x) => x.id === sid);
            if (idx !== -1) examState.overview.sessions[idx] = { ...examState.overview.sessions[idx], ...latest };
          }
          if (examState.activeSession?.id === sid) {
            examState.activeSession = latest;
            if (!_updateLiveProgressDom(latest)) {
              renderWorkspace();
            }
          }
          curWatcher.timerId = setTimeout(pollOnce, 1800);
          return;
        }

        _stopSessionWatcher(sid);
        endJob(jobKey);
        if (typeof scheduleUsageRefresh === "function") scheduleUsageRefresh();
        if (typeof scheduleSyncStatusRefresh === "function") scheduleSyncStatusRefresh();

        if (examState.activeSession?.id === sid) {
          examState.activeSession = latest;
          examState.activeMessages = data.messages || [];
          examState.revealedHints = new Map();
          if (latest.status === "in_corso" && latest.timer_minutes) {
            _initTimerForSession(latest);
          }
        }

        if (latest.status === "in_corso") {
          examState.lastGenerationError = null;
          _ensureSolutionsWatcher(latest);
          toast("Sessione d'esame pronta!");
        } else if (latest.status === "failed") {
          const errMsg = latest.generation_error || "Errore durante la generazione della sessione.";
          examState.lastGenerationError = {
            message: errMsg,
            mode: latest.mode,
            model: latest.model || "",
          };
          toast(errMsg, "err");
        }

        if (examState.courseId === latest.course_id) {
          await refreshOverview({ silent: true });
          renderWorkspace();
        }
      } catch {
        if (examState.sessionWatchers.has(sid) && !curWatcher.cancelling) {
          curWatcher.timerId = setTimeout(pollOnce, 2500);
        }
      } finally {
        curWatcher.inFlight = false;
      }
    };

    watcher.timerId = setTimeout(pollOnce, 1400);
  }

  function _syncWatchersFromSessions(sessions) {
    for (const s of sessions || []) {
      if (s && s.status === "generating") {
        _ensureSessionWatcher(s);
      } else if (s && s.status === "in_corso") {
        _ensureSolutionsWatcher(s);
      }
    }
  }

  function _formatFreqLabel(raw) {
    const k = String(raw || "").trim().toLowerCase();
    if (k === "molto_alta") return "Molto alta";
    if (k === "alta") return "Alta";
    if (k === "media") return "Media";
    if (k === "bassa") return "Bassa";
    return String(raw || "").trim();
  }

  function _renderInlineMdMath(rawText, folder) {
    const s = String(rawText || "").trim();
    if (!s) return "";
    const html = renderMarkdownWithMath(s, folder).trim();
    const singleP = html.match(/^<p>([\s\S]*?)<\/p>$/i);
    return singleP ? singleP[1] : html;
  }

  function _formatItemHeading(label, idx, rawTitle) {
    const t = String(rawTitle || "").trim();
    const prefixRe = new RegExp(`^${label}\\s+\\d+\\s*(?:[—–\\-:]\\s*)?`, "i");
    const cleaned = t.replace(prefixRe, "").trim();
    if (!cleaned) return `${label} ${idx + 1}`;
    return `${label} ${idx + 1} — ${cleaned}`;
  }

  function _readinessBadge(item) {
    const r = item.readiness || "da_mappare";
    if (r === "pronto") {
      return '<span class="badge badge-success">Pronto (100% coperto)</span>';
    }
    if (r === "parziale") {
      const miss = (item.missing_lessons || [])
        .map((m) => `${m.number_prefix ? m.number_prefix + " " : ""}${m.title}`)
        .join(", ");
      return `<span class="badge badge-warning" title="Mancano nel perimetro: ${escapeHtml(miss)}">Parziale (${item.covered_count}/${item.total_mapped})</span>`;
    }
    if (r === "futuro") {
      const miss = (item.missing_lessons || [])
        .map((m) => `${m.number_prefix ? m.number_prefix + " " : ""}${m.title}`)
        .join(", ");
      return `<span class="badge badge-danger" title="Richiede lezioni future: ${escapeHtml(miss)}">Fuori perimetro</span>`;
    }
    return '<span class="badge badge-muted">Da mappare</span>';
  }

  function _populateExamModelSelect() {
    const sel = document.getElementById("exam-model-select");
    if (!sel) return;
    const saved = getSavedModel("exam_model");
    sel.innerHTML = "";
    for (const m of getModelsWithFallback(saved)) {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = m.label;
      if (m.id === saved) opt.selected = true;
      sel.appendChild(opt);
    }
    sel.onchange = () => saveModelPreference("exam_model", sel.value);
  }

  function _lessonLabelById(lid) {
    const lessons = examState.overview?.lessons || state.lessons || [];
    const found = lessons.find((l) => l.id === lid);
    if (!found) return null;
    const pref = found.number_prefix ? `${found.number_prefix} ` : "";
    return `${pref}${found.title}`;
  }

  function _renderLessonTags(lessonIds) {
    if (!Array.isArray(lessonIds) || lessonIds.length === 0) return "";
    const pills = lessonIds
      .map((lid) => _lessonLabelById(lid))
      .filter(Boolean)
      .map((lbl) => `<span class="badge badge-muted">${escapeHtml(lbl)}</span>`);
    return pills.join(" ");
  }

  function _buildScopeQuery() {
    const params = new URLSearchParams();
    params.set("scope_mode", examState.scopeMode);
    if (examState.scopeMode === "range" && examState.rangeEndPos != null) {
      params.set("range_end", String(examState.rangeEndPos));
    }
    if (examState.scopeMode === "manual" && examState.manualLessonIds.size > 0) {
      params.set("lesson_ids", Array.from(examState.manualLessonIds).join(","));
    }
    return params.toString();
  }

  async function refreshOverview({ silent = false } = {}) {
    if (!examState.courseId) return;
    const cid = examState.courseId;
    try {
      const data = await api(`/api/courses/${encodeURIComponent(cid)}/exam/overview?${_buildScopeQuery()}`);
      if (examState.courseId !== cid) return;
      examState.overview = data;

      // Hydrate course-level default strategy prefs & duration once per course
      const ep = data.exam_profile || {};
      if (examState.defaultsHydratedForCourse !== cid) {
        examState.defaultsHydratedForCourse = cid;
        const defPrefs = Array.isArray(ep.default_strategy_prefs) ? ep.default_strategy_prefs : [];
        examState.genStrategyPrefs = new Set(defPrefs);
        examState.playbookPrefs = new Set(defPrefs);
        examState.playbookNotes = ep.default_strategy_notes || "";
        const defDur = ep.default_written_duration_minutes || ep.suggested_duration_minutes || "";
        if (defDur) {
          examState.playbookDurationMin = String(defDur);
          if (!examState.genTimerMin && examState.genMode === "written_mock") {
            examState.genTimerMin = String(defDur);
          }
        }
        examState.cheatsheetScope =
          ep.cheatsheet?.meta?.full_course || ep.cheatsheet?.meta?.scope_mode === "all"
            ? "all"
            : "perimeter";
      }

      const cntBadge = document.getElementById("course-tab-exam-count");
      if (cntBadge) {
        cntBadge.textContent = String((data.items || []).length);
      }

      _syncWatchersFromSessions(data.sessions || []);
      if (examState.activeSession) {
        const refreshedActive = (data.sessions || []).find((s) => s.id === examState.activeSession.id);
        if (refreshedActive && examState.activeSession.status === "generating" && refreshedActive.status !== "generating") {
          try {
            const fullRes = await api(`/api/exam/sessions/${encodeURIComponent(refreshedActive.id)}`);
            examState.activeSession = fullRes.session;
            examState.activeMessages = fullRes.messages || [];
          } catch {}
        }
      }

      const stillExtracting = (data.materials || []).some(
        (m) => m.extraction_status === "uploaded" || m.extraction_status === "extracting"
      );
      _stopPolling();
      const examPanelActive = document.getElementById("course-tab-exam")?.classList.contains("active");
      const courseViewActive = document.getElementById("view-course")?.classList.contains("active");
      if (stillExtracting && examPanelActive && courseViewActive) {
        examState.pollTimer = setTimeout(() => refreshOverview({ silent: true }), 3000);
      }

      if (!silent || examState.subview !== "sessions") {
        renderWorkspace();
      } else {
        // Only update counts in topbar without disrupting active runner input
        const archiveBtn = document.getElementById("exam-nav-archive");
        const sessBtn = document.getElementById("exam-nav-sessions");
        if (archiveBtn) archiveBtn.textContent = `Archivio (${(data.items || []).length})`;
        if (sessBtn) sessBtn.textContent = `Sessioni (${(data.sessions || []).length})`;
      }
    } catch (err) {
      if (!silent) toast(err.message, "err");
    }
  }

  function _openManualScopeModal() {
    const lessons = examState.overview?.lessons || state.lessons || [];
    if (lessons.length === 0) {
      toast("Nessuna lezione presente in questo corso.", "err");
      return;
    }
    const itemsHtml = lessons
      .map((l) => {
        const checked = examState.manualLessonIds.has(l.id) ? "checked" : "";
        const pref = l.number_prefix ? `${escapeHtml(l.number_prefix)} ` : "";
        const stLbl = l.status === "completata" ? "Completata" : l.status === "in_corso" ? "In corso" : "Da fare";
        return `
          <label class="vault-list-item" style="cursor:pointer;">
            <span>
              <input type="checkbox" class="exam-manual-chk" value="${escapeHtml(l.id)}" ${checked} />
              <strong>${pref}${escapeHtml(l.title)}</strong>
            </span>
            <span class="badge badge-muted">${stLbl}</span>
          </label>`;
      })
      .join("");

    openModal(
      "Seleziona manualmente le lezioni incluse",
      `
      <div class="row-gap" style="justify-content:space-between;">
        <button type="button" id="exam-manual-all" class="btn btn-secondary btn-sm">Tutte</button>
        <button type="button" id="exam-manual-done" class="btn btn-secondary btn-sm">Solo completate</button>
        <button type="button" id="exam-manual-none" class="btn btn-ghost btn-sm">Deseleziona tutte</button>
      </div>
      <div style="max-height:360px;overflow-y:auto;display:flex;flex-direction:column;gap:6px;">
        ${itemsHtml}
      </div>
      <div class="row-gap" style="justify-content:flex-end;">
        <button type="button" id="exam-manual-cancel" class="btn btn-secondary btn-sm">Annulla</button>
        <button type="button" id="exam-manual-apply" class="btn btn-primary btn-sm">Applica perimetro</button>
      </div>
    `
    );

    const modalBody = document.getElementById("modal-body");
    document.getElementById("exam-manual-all").onclick = () => {
      modalBody.querySelectorAll(".exam-manual-chk").forEach((c) => (c.checked = true));
    };
    document.getElementById("exam-manual-none").onclick = () => {
      modalBody.querySelectorAll(".exam-manual-chk").forEach((c) => (c.checked = false));
    };
    document.getElementById("exam-manual-done").onclick = () => {
      const doneSet = new Set(lessons.filter((l) => l.status === "completata").map((l) => l.id));
      modalBody.querySelectorAll(".exam-manual-chk").forEach((c) => (c.checked = doneSet.has(c.value)));
    };
    document.getElementById("exam-manual-cancel").onclick = closeModal;
    document.getElementById("exam-manual-apply").onclick = async () => {
      const picked = new Set();
      modalBody.querySelectorAll(".exam-manual-chk:checked").forEach((c) => picked.add(c.value));
      examState.manualLessonIds = picked;
      examState.scopeMode = "manual";
      closeModal();
      await refreshOverview();
    };
  }

  function _renderScopeBarHtml() {
    const ov = examState.overview;
    if (!ov) return "";
    const stats = ov.scope_stats || {};
    const weak = ov.weak_summary || {};
    const lessons = ov.lessons || [];
    const readiness = stats.readiness || {};
    const sm = examState.scopeMode;

    const rangeOpts = lessons
      .map((l) => {
        const pref = l.number_prefix ? `${l.number_prefix} ` : "";
        const sel = Number(examState.rangeEndPos) === Number(l.position) ? "selected" : "";
        return `<option value="${l.position}" ${sel}>Fino a ${escapeHtml(pref + l.title)}</option>`;
      })
      .join("");

    const zeroNotice =
      stats.allowed_count === 0
        ? `<div class="status-banner status-banner-warning">Nessuna lezione rientra nel perimetro attuale (${escapeHtml(sm)}). Scegli <strong>Completate + In corso</strong> oppure un intervallo di lezioni per iniziare.</div>`
        : "";

    return `
      <div class="card exam-scope-bar">
        <div class="row-between wrap">
          <strong>Perimetro lezioni studiate</strong>
          <div class="exam-scope-stats">
            <span class="badge badge-accent">${stats.allowed_count || 0} / ${stats.total_count || 0} lezioni incluse</span>
            <span class="badge badge-muted">${stats.excluded_count || 0} escluse</span>
            <span class="badge badge-warning">${weak.open_doubts || 0} dubbi · ${weak.missed_quiz_questions || 0} quiz errati</span>
            <span class="badge badge-success" title="Esercizi in archivio al 100% nel perimetro">${readiness.pronto || 0} pronti</span>
            <span class="badge badge-warning" title="Esercizi misti con argomenti futuri">${readiness.parziale || 0} parziali</span>
          </div>
        </div>
        <div class="exam-scope-presets">
          <button type="button" class="btn btn-sm ${sm === "completed" ? "btn-primary" : "btn-secondary"}" data-scope="completed">Solo completate</button>
          <button type="button" class="btn btn-sm ${sm === "completed_and_in_progress" ? "btn-primary" : "btn-secondary"}" data-scope="completed_and_in_progress">Completate + In corso</button>
          <button type="button" class="btn btn-sm ${sm === "range" ? "btn-primary" : "btn-secondary"}" data-scope="range">Esonero (1…N)</button>
          ${sm === "range" && lessons.length > 0 ? `<select id="exam-range-select" class="input input-sm">${rangeOpts}</select>` : ""}
          <button type="button" class="btn btn-sm ${sm === "manual" ? "btn-primary" : "btn-secondary"}" data-scope="manual">Selezione manuale (${examState.manualLessonIds.size})</button>
          <button type="button" class="btn btn-sm ${sm === "all" ? "btn-primary" : "btn-secondary"}" data-scope="all">Tutto il corso</button>
        </div>
        ${zeroNotice}
      </div>
    `;
  }

  function _bindScopeBarEvents(container) {
    container.querySelectorAll("[data-scope]").forEach((btn) => {
      btn.onclick = async () => {
        const next = btn.dataset.scope;
        if (next === "manual") {
          _openManualScopeModal();
          return;
        }
        examState.scopeMode = next;
        if (next === "range" && examState.rangeEndPos == null) {
          const lessons = examState.overview?.lessons || [];
          const lastDone = [...lessons].reverse().find((l) => l.status === "completata" || l.status === "in_corso");
          examState.rangeEndPos = lastDone ? lastDone.position : lessons[lessons.length - 1]?.position || 1;
        }
        await refreshOverview();
      };
    });
    const rangeSel = document.getElementById("exam-range-select");
    if (rangeSel) {
      rangeSel.onchange = async () => {
        examState.rangeEndPos = Number(rangeSel.value);
        await refreshOverview();
      };
    }
  }

  function _renderPresetChipsHtml(selectedSet, dataAttr) {
    const presets = examState.overview?.strategy_presets || [];
    if (!presets.length) return "";
    return `<div class="exam-chip-group">${presets
      .map((p) => {
        const active = selectedSet.has(p.id) ? "active" : "";
        return `<button type="button" class="exam-chip ${active}" ${dataAttr}="${escapeHtml(p.id)}">${escapeHtml(p.label)}</button>`;
      })
      .join("")}</div>`;
  }

  function _renderStrategyPanelHtml(strategy, folder, regenBtnHtml = "", openByDefault = false) {
    if (!strategy || typeof strategy !== "object") return "";
    const meta = strategy.meta || {};
    const timeAlloc = Array.isArray(strategy.time_allocation) ? strategy.time_allocation : [];
    const checks = Array.isArray(strategy.anti_error_checks) ? strategy.anti_error_checks : [];
    const oos = (strategy.out_of_scope_warning || "").trim();
    return `
      <details class="exam-strategy-box" ${openByDefault ? "open" : ""}>
        <summary class="row-between wrap" style="cursor:pointer;font-weight:600;">
          <span>Strategia ottimale: ${_renderInlineMdMath(strategy.recommended_method || "Piano guidato", folder)}</span>
          <span class="row-gap">
            ${strategy.estimated_minutes ? `<span class="badge badge-muted">⏱ ~${escapeHtml(String(strategy.estimated_minutes))} min</span>` : ""}
            ${regenBtnHtml}
          </span>
        </summary>
        <div class="exam-strategy-body">
          ${oos ? `<div class="exam-oos-warning"><strong>⚠ Perimetro:</strong> ${_renderInlineMdMath(oos, folder)}</div>` : ""}
          ${strategy.why_best_md ? `<div><strong class="small">Perché è la scelta migliore:</strong><div class="markdown-body">${renderMarkdownWithMath(strategy.why_best_md, folder)}</div></div>` : ""}
          ${strategy.step_by_step_strategy_md ? `<div><strong class="small">Piano tattico passo-passo:</strong><div class="markdown-body">${renderMarkdownWithMath(strategy.step_by_step_strategy_md, folder)}</div></div>` : ""}
          ${strategy.alternative_methods_md ? `<div><strong class="small">Confronto con alternative viste a lezione:</strong><div class="markdown-body">${renderMarkdownWithMath(strategy.alternative_methods_md, folder)}</div></div>` : ""}
          ${
            timeAlloc.length > 0
              ? `<div>
                   <strong class="small">Distribuzione del tempo:</strong>
                   <div class="exam-timeline">
                     ${timeAlloc
                       .map(
                         (t) => `<div class="exam-timeline-row">
                           <span class="badge badge-accent">${escapeHtml(String(t.minutes || 0))} min</span>
                           <div><strong>${_renderInlineMdMath(t.phase || "", folder)}</strong> — <span class="small muted">${_renderInlineMdMath(t.focus || "", folder)}</span></div>
                         </div>`
                       )
                       .join("")}
                   </div>
                 </div>`
              : ""
          }
          ${
            checks.length > 0
              ? `<div><strong class="small">Controlli anti-errore specifici:</strong><ul>${checks.map((c) => `<li>${_renderInlineMdMath(c, folder)}</li>`).join("")}</ul></div>`
              : ""
          }
          ${meta.custom_notes ? `<div class="muted small">Specifiche applicate: ${escapeHtml(meta.custom_notes)}</div>` : ""}
        </div>
      </details>
    `;
  }

  function _openStrategyRequestModal({ title, initialMinutes = "", initialPrefs = null, initialNotes = "", onSubmit }) {
    const ep = examState.overview?.exam_profile || {};
    const localPrefs = new Set(
      initialPrefs ? Array.from(initialPrefs) : Array.from(ep.default_strategy_prefs || [])
    );
    const effNotes = initialNotes || ep.default_strategy_notes || "";
    openModal(
      title,
      `
      <div class="subform">
        <label class="small">Obiettivi e vincoli operativi (scegline uno o più)</label>
        <div id="strat-modal-chips">${_renderPresetChipsHtml(localPrefs, "data-modal-strat-pref")}</div>
        <label class="small" style="margin-top:6px;">Specifiche personalizzate</label>
        <textarea id="strat-modal-notes" class="input input-full" rows="2" placeholder="Es. Devo minimizzare i rischi di errore di segno e finire in fretta...">${escapeHtml(effNotes)}</textarea>
        <div class="row-gap wrap">
          <label class="inline-label">Tempo target (min)
            <input id="strat-modal-min" type="number" min="1" max="300" class="input input-sm" style="width:90px;" placeholder="Auto" value="${escapeHtml(String(initialMinutes || ""))}" />
          </label>
        </div>
        <div class="muted small">La strategia userà rigorosamente solo metodi e teoremi delle lezioni nel perimetro selezionato.</div>
      </div>
      <div class="row-gap" style="justify-content:flex-end;">
        <button type="button" id="strat-modal-cancel" class="btn btn-secondary btn-sm">Annulla</button>
        <button type="button" id="strat-modal-submit" class="btn btn-primary btn-sm">Genera strategia ottimale</button>
      </div>
      `
    );
    const body = document.getElementById("modal-body");
    body.querySelectorAll("[data-modal-strat-pref]").forEach((btn) => {
      btn.onclick = () => {
        const pid = btn.dataset.modalStratPref;
        if (localPrefs.has(pid)) localPrefs.delete(pid);
        else localPrefs.add(pid);
        btn.classList.toggle("active", localPrefs.has(pid));
      };
    });
    document.getElementById("strat-modal-cancel").onclick = closeModal;
    document.getElementById("strat-modal-submit").onclick = async () => {
      const submitBtn = document.getElementById("strat-modal-submit");
      const rawMin = Number(document.getElementById("strat-modal-min").value);
      const targetMin = Number.isFinite(rawMin) && rawMin > 0 ? Math.round(rawMin) : null;
      const customNotes = document.getElementById("strat-modal-notes").value.trim();
      setButtonLoading(submitBtn, true, "Elaborazione...");
      try {
        await onSubmit({
          strategy_prefs: Array.from(localPrefs),
          custom_notes: customNotes,
          target_minutes: targetMin,
        });
        closeModal();
      } catch (err) {
        toast(err.message, "err");
        setButtonLoading(submitBtn, false);
      }
    };
  }

  function _renderGeneratorHtml() {
    const ov = examState.overview || {};
    const ep = ov.exam_profile || {};
    const prof = ep.profile || null;
    const cs = ep.cheatsheet || null;
    const stats = ov.scope_stats || {};
    const weak = ov.weak_summary || {};
    const readiness = stats.readiness || {};
    const lessons = ov.lessons || [];
    const allItems = ov.items || [];
    const sessions = ov.sessions || [];
    const nextExam = ov.next_exam || null;
    const sm = examState.scopeMode;
    const selectedItems = allItems.filter((it) => examState.selectedItemIds.has(it.id));
    if (examState.genSourceMode === "selected" && selectedItems.length === 0) {
      examState.genSourceMode = "archive";
    }
    const isWritten = examState.genMode === "written_single" || examState.genMode === "written_mock";
    const isMock = examState.genMode === "written_mock";
    const isOralInterview = examState.genMode === "oral_interview";

    const allowedCount = Number(stats.allowed_count || 0);
    const totalCount = Number(stats.total_count || 0);
    const covPct = totalCount > 0 ? Math.round((allowedCount / totalCount) * 100) : 0;

    const rangeOpts = lessons
      .map((l) => {
        const pref = l.number_prefix ? `${l.number_prefix} ` : "";
        const sel = Number(examState.rangeEndPos) === Number(l.position) ? "selected" : "";
        return `<option value="${l.position}" ${sel}>Fino a ${escapeHtml(pref + l.title)}</option>`;
      })
      .join("");

    const scopeZeroNotice =
      allowedCount === 0
        ? `<div class="status-banner status-banner-warning" style="margin-top:8px;">Nessuna lezione nel perimetro attuale. Scegli <strong>Completate + In corso</strong> oppure un intervallo di lezioni per iniziare.</div>`
        : "";

    const countdownHtml = nextExam
      ? `<div class="exam-b2-countdown">
           <strong>-${escapeHtml(String(nextExam.days_left))} ${nextExam.days_left === 1 ? "giorno" : "giorni"}</strong>
           <small title="${escapeHtml(nextExam.title)} · ${escapeHtml(nextExam.exam_date)}">ALL'APPELLO</small>
         </div>`
      : `<div class="exam-b2-countdown is-empty">
           <strong>—</strong>
           <small>NESSUN APPELLO</small>
         </div>`;

    const selectedChips = selectedItems
      .map(
        (it) => `
        <span class="badge badge-accent" style="display:inline-flex;align-items:center;gap:6px;">
          ${escapeHtml(it.title)}
          <button type="button" class="btn-unselect-chip" data-id="${escapeHtml(it.id)}" style="background:none;border:none;color:inherit;cursor:pointer;padding:0;">✕</button>
        </span>`
      )
      .join(" ");

    const durPlaceholder = ep.default_written_duration_minutes || ep.suggested_duration_minutes || "es. 90";
    const topicWeights = Array.isArray(prof?.topic_weights) ? prof.topic_weights.slice(0, 4) : [];
    const firstTrap =
      Array.isArray(prof?.professor_style_traps) && prof.professor_style_traps.length > 0
        ? String(prof.professor_style_traps[0])
        : "";
    const folder = examState.course?.obsidian_folder || "";
    const activePrefLabels = (ep.default_strategy_prefs || [])
      .map((pid) => (ov.strategy_presets || []).find((p) => p.id === pid)?.label)
      .filter(Boolean)
      .slice(0, 2);
    const metaStratSummary = [
      ep.default_written_duration_minutes ? `⏱ ${ep.default_written_duration_minutes} min` : "",
      ...activePrefLabels,
    ]
      .filter(Boolean)
      .join(" · ");

    const profileCardBody = prof
      ? `
        <div class="exam-b2-weights">
          ${
            topicWeights.length > 0
              ? topicWeights
                  .map(
                    (w) => `<div class="exam-b2-wrow">
                      <div class="row-between small">
                        <span class="exam-b2-wtopic">${_renderInlineMdMath(w.topic || "", folder)}</span>
                        <strong class="mono">${escapeHtml(String(w.weight_pct || 0))}%</strong>
                      </div>
                      <div class="exam-weight-bar"><span style="width:${Math.min(100, Math.max(0, Number(w.weight_pct) || 0))}%;"></span></div>
                    </div>`
                  )
                  .join("")
              : '<div class="muted small">Profilo attivo — apri il Playbook per i dettagli completi.</div>'
          }
        </div>
        ${
          firstTrap
            ? `<div class="exam-b2-trap"><strong>Trappola docente:</strong> ${_renderInlineMdMath(firstTrap, folder)}</div>`
            : ""
        }`
      : `<div class="exam-b2-empty-hint">
           ${
             allItems.length > 0
               ? `Hai <strong>${allItems.length}</strong> esercizi in archivio. Premi <strong>Analizza appelli</strong> per ricavare pesi degli argomenti e trappole del docente.`
               : "Carica uno o più vecchi appelli per generare il Profilo Esame, oppure crea subito una <strong>Cheatsheet barebones</strong> dalle lezioni studiate."
           }
         </div>`;

    const obsBtnHtml =
      cs?.obsidian_rel_path || ep.obsidian_rel_path
        ? `<button type="button" id="btn-b2-export-obs" class="btn btn-obsidian btn-xs">↗ Esporta su Obsidian</button>`
        : allItems.length > 0 && !prof
        ? `<button type="button" id="btn-b2-analyze-profile" class="btn btn-secondary btn-xs">Analizza appelli</button>`
        : cs
        ? `<button type="button" id="btn-b2-export-obs" class="btn btn-obsidian btn-xs">↗ Esporta su Obsidian</button>`
        : "";

    const recentSessions = sessions.slice(0, 3);
    const sessionsListHtml =
      recentSessions.length === 0
        ? '<div class="muted small">Nessuna sessione salvata. Avvia una prova o un colloquio dal pannello sopra.</div>'
        : recentSessions
            .map((s) => {
              const scoreLbl =
                s.evaluation?.score_30 !== undefined ? ` · ${s.evaluation.score_30}/30` : "";
              const isRunning = s.status === "in_corso";
              const statusTxt =
                s.status === "generating"
                  ? "Generazione…"
                  : s.status === "failed"
                  ? "Errore"
                  : s.status === "completata"
                  ? "Completata"
                  : "In corso";
              return `
                <div class="exam-b2-sess-row" data-open-sess="${escapeHtml(s.id)}">
                  <div class="exam-b2-sess-meta">
                    <strong>${escapeHtml(s.title)}${escapeHtml(scoreLbl)}</strong>
                    <div class="muted small">${escapeHtml(_modeLabel(s.mode))} · ${escapeHtml(statusTxt)}</div>
                  </div>
                  <div class="row-gap">
                    ${s.obsidian_rel_path ? '<span class="badge badge-obsidian">Obsidian salvato</span>' : ""}
                    ${
                      isRunning
                        ? `<button type="button" class="btn btn-primary btn-xs btn-b2-resume" data-id="${escapeHtml(s.id)}">Riprendi</button>`
                        : `<button type="button" class="btn btn-ghost btn-xs btn-b2-resume" data-id="${escapeHtml(s.id)}">Apri</button>`
                    }
                  </div>
                </div>`;
            })
            .join("");

    return `
      <div class="exam-b2-hero">
        <div class="exam-b2-hero-left">
          ${countdownHtml}
          <div class="exam-b2-hero-info">
            <h2 class="exam-b2-hero-title">Prontezza Esame · Copertura ${covPct}%</h2>
            <div class="row-gap wrap">
              <span class="badge badge-accent">${allowedCount}/${totalCount} lezioni incluse</span>
              <span class="badge badge-warning">${weak.open_doubts || 0} dubbi aperti</span>
              <span class="badge badge-success">${readiness.pronto || 0}/${allItems.length} esercizi pronti</span>
            </div>
          </div>
        </div>
        <div class="exam-b2-hero-right">
          <div class="exam-b2-scope-line">
            <span class="exam-b2-scope-lbl">PERIMETRO:</span>
            <select id="exam-b2-scope-select" class="input input-sm">
              <option value="completed" ${sm === "completed" ? "selected" : ""}>Solo completate</option>
              <option value="completed_and_in_progress" ${sm === "completed_and_in_progress" ? "selected" : ""}>Completate + In corso</option>
              <option value="range" ${sm === "range" ? "selected" : ""}>Esonero (1…N)</option>
              <option value="manual" ${sm === "manual" ? "selected" : ""}>Selezione manuale (${examState.manualLessonIds.size})</option>
              <option value="all" ${sm === "all" ? "selected" : ""}>Tutto il corso</option>
            </select>
            ${sm === "range" && lessons.length > 0 ? `<select id="exam-range-select" class="input input-sm">${rangeOpts}</select>` : ""}
            ${sm === "manual" ? `<button type="button" id="btn-b2-edit-manual" class="btn btn-ghost btn-xs">Modifica</button>` : ""}
          </div>
          <div class="row-gap wrap" style="justify-content:flex-end;">
            <button type="button" id="btn-b2-open-cheatsheet" class="btn btn-secondary btn-sm">✦ Apri Cheatsheet Esame</button>
            <button type="button" id="btn-b2-recommended" class="btn btn-primary btn-sm" ${allowedCount === 0 ? "disabled" : ""}>✦ Avvia allenamento consigliato</button>
          </div>
        </div>
      </div>
      ${scopeZeroNotice}

      <div class="exam-b2-grid">
        <!-- Bento 1: Modalità di Allenamento -->
        <div class="card exam-b2-card">
          <div class="exam-b2-card-head">
            <h3>Modalità di Allenamento</h3>
            <div class="row-gap wrap">
              <select id="exam-difficulty" class="input input-sm" title="Difficoltà">
                <option value="base" ${examState.genDifficulty === "base" ? "selected" : ""}>Difficoltà: Base</option>
                <option value="esame" ${examState.genDifficulty === "esame" ? "selected" : ""}>Difficoltà: Esame</option>
                <option value="lode" ${examState.genDifficulty === "lode" ? "selected" : ""}>Difficoltà: Lode</option>
              </select>
              <select id="exam-model-select" class="input input-sm" title="Modello AI esami"></select>
            </div>
          </div>

          <div class="exam-b2-mode-grid">
            <button type="button" class="exam-mode-card ${examState.genMode === "written_single" ? "active" : ""}" data-gen-mode="written_single">
              <div class="exam-mode-card-title">Esercizio Scritto Mirato</div>
              <div class="exam-mode-card-desc">Hint progressivi, strategia ottimale, correzione AI</div>
            </button>
            <button type="button" class="exam-mode-card ${examState.genMode === "written_mock" ? "active" : ""}" data-gen-mode="written_mock">
              <div class="exam-mode-card-title">Simulazione d'Appello</div>
              <div class="exam-mode-card-desc">Prova scritta completa con timer</div>
            </button>
            <button type="button" class="exam-mode-card ${examState.genMode === "oral_interview" ? "active" : ""}" data-gen-mode="oral_interview">
              <div class="exam-mode-card-title">Colloquio Orale Interattivo</div>
              <div class="exam-mode-card-desc">Commissione AI, foto dimostrazioni, voto /30</div>
            </button>
            <button type="button" class="exam-mode-card ${examState.genMode === "oral_cards" ? "active" : ""}" data-gen-mode="oral_cards">
              <div class="exam-mode-card-title">Schede Rapide Orale</div>
              <div class="exam-mode-card-desc">Punti chiave, trappole e risposta modello</div>
            </button>
          </div>

          <details id="exam-b2-adv-details" class="exam-b2-adv" ${examState.cockpitAdvancedOpen ? "open" : ""}>
            <summary class="exam-b2-adv-summary">Opzioni avanzate ▾</summary>
            <div class="exam-b2-adv-body">
              <div class="row-gap wrap">
                ${
                  !isOralInterview
                    ? `<label class="inline-label">Numero
                         <select id="exam-num-items" class="input input-sm">
                           ${isMock ? `<option value="auto" ${examState.genAutoNumItems ? "selected" : ""}>Auto</option>` : ""}
                           ${[1, 2, 3, 4, 5, 6].map((n) => `<option value="${n}" ${(!isMock || !examState.genAutoNumItems) && examState.genNumItems === n ? "selected" : ""}>${n}</option>`).join("")}
                         </select>
                       </label>`
                    : ""
                }
                ${
                  isWritten
                    ? `<label class="inline-label">${isMock ? "Durata (min)" : "Target (min)"}
                         <input id="exam-timer-min" type="number" min="1" max="300" class="input input-sm" style="width:82px;" placeholder="${escapeHtml(String(durPlaceholder))}" value="${escapeHtml(examState.genTimerMin)}" />
                       </label>`
                    : ""
                }
              </div>
              <div class="row-gap wrap">
                <label class="checkbox-label small">
                  <input type="radio" name="exam-src-mode" value="archive" ${examState.genSourceMode === "archive" ? "checked" : ""} />
                  <span>Usa archivio / lezioni</span>
                </label>
                <label class="checkbox-label small">
                  <input type="radio" name="exam-src-mode" value="selected" ${examState.genSourceMode === "selected" ? "checked" : ""} ${selectedItems.length === 0 ? "disabled" : ""} />
                  <span>Solo selezionati (${selectedItems.length})</span>
                </label>
              </div>
              ${selectedItems.length > 0 ? `<div class="row-gap wrap">${selectedChips}</div>` : ""}
              ${
                examState.genSourceMode === "selected" && isWritten && selectedItems.length > 0
                  ? `<label class="checkbox-label small">
                       <input type="checkbox" id="exam-use-verbatim" ${examState.genUseVerbatim ? "checked" : ""} />
                       <span>Tracce originali senza AI (0 token)</span>
                     </label>`
                  : ""
              }
              <label class="checkbox-label small">
                <input id="exam-adapt-mixed" type="checkbox" ${examState.genAdaptMixed ? "checked" : ""} />
                <span>Adatta esercizi misti restando nel perimetro</span>
              </label>
              ${
                isWritten &&
                !(examState.genSourceMode === "selected" && examState.genUseVerbatim) &&
                (isMock || examState.genNumItems >= 2)
                  ? `<label class="checkbox-label small">
                       <input id="exam-two-phase" type="checkbox" ${examState.genTwoPhase ? "checked" : ""} />
                       <span>Avvio rapido: soluzioni in background</span>
                     </label>`
                  : ""
              }
              <div>
                <label class="small muted">Obiettivi operativi</label>
                ${_renderPresetChipsHtml(examState.genStrategyPrefs, "data-gen-strat-pref")}
              </div>
              <input id="exam-gen-instructions" type="text" class="input input-full input-sm" value="${escapeHtml(examState.genInstructions)}" placeholder="Istruzioni libere (es. pochi conti frazionari, focus su ipotesi…)" />
            </div>
          </details>

          ${
            examState.lastGenerationError
              ? `<div class="exam-error-banner">
                   <div class="row-between wrap">
                     <strong class="small">Errore ultima generazione</strong>
                     <button type="button" id="btn-exam-gen-err-close" class="btn btn-ghost btn-xs">✕</button>
                   </div>
                   <div class="small">${escapeHtml(examState.lastGenerationError.message)}</div>
                 </div>`
              : ""
          }

          <div class="exam-b2-card-foot">
            <label class="checkbox-label small">
              <input id="exam-prioritize-weak" type="checkbox" ${examState.genPrioritizeWeak ? "checked" : ""} />
              <span>Priorità a dubbi e quiz errati</span>
            </label>
            <button type="button" id="btn-exam-generate" class="btn btn-primary btn-sm" ${allowedCount === 0 ? "disabled" : ""}>
              ▶ Avvia sessione
            </button>
          </div>
        </div>

        <!-- Bento 2: Profilo Appelli & Strategia -->
        <div class="card exam-b2-card">
          <div class="exam-b2-card-head">
            <h3>Profilo Appelli &amp; Strategia</h3>
            ${obsBtnHtml}
          </div>
          ${profileCardBody}
          <div class="exam-b2-card-foot" style="margin-top:auto;">
            <span class="muted small">${escapeHtml(metaStratSummary || (cs ? `Cheatsheet: ${(cs.sections || []).length} sezioni · ${(cs.margin_notes || []).length} note` : "Cheatsheet barebones non ancora creata"))}</span>
            <button type="button" id="btn-b2-goto-cheatsheet" class="btn btn-primary btn-sm">
              ${cs ? "Apri / Aggiorna Cheatsheet →" : "Crea Cheatsheet →"}
            </button>
          </div>
        </div>

        <!-- Bento 3: Archivio Vecchi Esami -->
        <div class="card exam-b2-card">
          <div class="exam-b2-card-head">
            <h3>Archivio Vecchi Esami (${allItems.length})</h3>
            <div class="row-gap wrap">
              <span class="badge badge-success">${readiness.pronto || 0} Pronti</span>
              <span class="badge badge-warning">${readiness.parziale || 0} Parziali</span>
              <span class="badge badge-obsidian">${readiness.futuro || 0} Fuori</span>
            </div>
          </div>
          <div id="exam-b2-dropzone" class="exam-b2-dropzone">
            <span class="muted small">Trascina qui PDF, foto di appelli o tracce</span>
            <input id="exam-b2-quick-files" type="file" multiple accept=".pdf,image/*" class="hidden" />
            <div class="row-gap">
              <button type="button" id="btn-b2-quick-upload" class="btn btn-secondary btn-xs">+ Carica esame</button>
              <button type="button" id="btn-b2-open-archive" class="btn btn-ghost btn-xs">Sfoglia banca →</button>
            </div>
          </div>
        </div>

        <!-- Bento 4: Sessioni & Storico -->
        <div class="card exam-b2-card">
          <div class="exam-b2-card-head">
            <h3>Sessioni &amp; Storico (${sessions.length})</h3>
            ${sessions.length > 0 ? `<button type="button" id="btn-b2-open-sessions" class="btn btn-ghost btn-xs">Vedi tutte →</button>` : ""}
          </div>
          <div class="exam-b2-sess-list">
            ${sessionsListHtml}
          </div>
        </div>
      </div>
    `;
  }

  async function _quickUploadFilesFromCockpit(fileList) {
    if (!fileList?.length || !examState.courseId) return;
    const fd = new FormData();
    for (const f of fileList) fd.append("files", f);
    fd.append("title", "");
    fd.append("exam_type", "scritto");
    fd.append("upload_mode", "separate");
    fd.append("has_solution", "false");
    fd.append("model", getSavedModel("vision_model"));
    try {
      const res = await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/materials/upload`, {
        method: "POST",
        body: fd,
      });
      const cnt = res.count || 1;
      toast(cnt > 1 ? `${cnt} appelli caricati e accodati!` : "Materiale caricato! Estrazione avviata.");
      examState.subview = "archive";
      await refreshOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function _bindGeneratorEvents(container) {
    const scopeSel = document.getElementById("exam-b2-scope-select");
    if (scopeSel) {
      scopeSel.onchange = async () => {
        const next = scopeSel.value;
        if (next === "manual") {
          _openManualScopeModal();
          return;
        }
        examState.scopeMode = next;
        if (next === "range" && examState.rangeEndPos == null) {
          const lessons = examState.overview?.lessons || [];
          const lastDone = [...lessons].reverse().find((l) => l.status === "completata" || l.status === "in_corso");
          examState.rangeEndPos = lastDone ? lastDone.position : lessons[lessons.length - 1]?.position || 1;
        }
        await refreshOverview();
      };
    }
    const editManual = document.getElementById("btn-b2-edit-manual");
    if (editManual) editManual.onclick = _openManualScopeModal;

    const openCs = document.getElementById("btn-b2-open-cheatsheet");
    if (openCs) {
      openCs.onclick = () => {
        examState.subview = "profile";
        renderWorkspace();
      };
    }
    const gotoCs = document.getElementById("btn-b2-goto-cheatsheet");
    if (gotoCs) {
      gotoCs.onclick = () => {
        examState.subview = "profile";
        renderWorkspace();
      };
    }
    const recommendedBtn = document.getElementById("btn-b2-recommended");
    if (recommendedBtn) {
      recommendedBtn.onclick = () => {
        examState.genMode = "written_single";
        examState.genPrioritizeWeak = true;
        examState.genSourceMode = "archive";
        _generateSession();
      };
    }
    const advDetails = document.getElementById("exam-b2-adv-details");
    if (advDetails) {
      advDetails.ontoggle = () => {
        examState.cockpitAdvancedOpen = advDetails.open;
      };
    }

    const b2ExportObs = document.getElementById("btn-b2-export-obs");
    if (b2ExportObs) {
      b2ExportObs.onclick = async () => {
        setButtonLoading(b2ExportObs, true, "Salvo...");
        try {
          const hasCs = Boolean(examState.overview?.exam_profile?.cheatsheet);
          const url = hasCs
            ? `/api/courses/${encodeURIComponent(examState.courseId)}/exam/cheatsheet/export-obsidian`
            : `/api/courses/${encodeURIComponent(examState.courseId)}/exam/playbook/export-obsidian`;
          const res = await api(url, { method: "POST" });
          toast(`Esportato in Obsidian: ${res.rel_path}`);
          await refreshOverview({ silent: true });
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(b2ExportObs, false);
        }
      };
    }
    const b2Analyze = document.getElementById("btn-b2-analyze-profile");
    if (b2Analyze) {
      b2Analyze.onclick = async () => {
        const cid = examState.courseId;
        const jobKey = `exam-prof:${cid}`;
        const controller = startJob(jobKey, "Analisi Profilo Esame...");
        setButtonLoading(b2Analyze, true, "Analisi...");
        try {
          const res = await api(`/api/courses/${encodeURIComponent(cid)}/exam/profile/analyze`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
            }),
            signal: controller.signal,
          });
          examState.overview.exam_profile = res.exam_profile;
          toast("Profilo esame aggiornato!");
          renderWorkspace();
        } catch (err) {
          if (err.name !== "AbortError") toast(err.message, "err");
        } finally {
          endJob(jobKey);
          setButtonLoading(b2Analyze, false);
        }
      };
    }

    const openArchive = document.getElementById("btn-b2-open-archive");
    if (openArchive) {
      openArchive.onclick = () => {
        examState.subview = "archive";
        renderWorkspace();
      };
    }
    const openSessions = document.getElementById("btn-b2-open-sessions");
    if (openSessions) {
      openSessions.onclick = () => {
        examState.subview = "sessions";
        renderWorkspace();
      };
    }

    const quickFileInput = document.getElementById("exam-b2-quick-files");
    const quickUploadBtn = document.getElementById("btn-b2-quick-upload");
    if (quickUploadBtn && quickFileInput) {
      quickUploadBtn.onclick = () => quickFileInput.click();
      quickFileInput.onchange = () => _quickUploadFilesFromCockpit(quickFileInput.files);
    }
    const dz = document.getElementById("exam-b2-dropzone");
    if (dz) {
      dz.ondragover = (e) => {
        e.preventDefault();
        dz.classList.add("is-dragover");
      };
      dz.ondragleave = () => dz.classList.remove("is-dragover");
      dz.ondrop = (e) => {
        e.preventDefault();
        dz.classList.remove("is-dragover");
        if (e.dataTransfer?.files?.length) _quickUploadFilesFromCockpit(e.dataTransfer.files);
      };
    }

    container.querySelectorAll(".btn-b2-resume").forEach((b) => {
      b.onclick = (e) => {
        e.stopPropagation();
        examState.subview = "sessions";
        _openSession(b.dataset.id);
      };
    });
    container.querySelectorAll("[data-open-sess]").forEach((row) => {
      row.onclick = () => {
        examState.subview = "sessions";
        _openSession(row.dataset.openSess);
      };
    });

    container.querySelectorAll("[data-gen-mode]").forEach((btn) => {
      btn.onclick = () => {
        examState.genMode = btn.dataset.genMode;
        if (examState.genMode === "written_mock") {
          if (examState.genNumItems < 3) examState.genNumItems = 3;
          const ep = examState.overview?.exam_profile || {};
          if (!examState.genTimerMin && (ep.default_written_duration_minutes || ep.suggested_duration_minutes)) {
            examState.genTimerMin = String(ep.default_written_duration_minutes || ep.suggested_duration_minutes);
          }
        } else {
          examState.genAutoNumItems = false;
        }
        renderWorkspace();
      };
    });
    container.querySelectorAll("[data-gen-strat-pref]").forEach((btn) => {
      btn.onclick = () => {
        const pid = btn.dataset.genStratPref;
        if (examState.genStrategyPrefs.has(pid)) examState.genStrategyPrefs.delete(pid);
        else examState.genStrategyPrefs.add(pid);
        btn.classList.toggle("active", examState.genStrategyPrefs.has(pid));
      };
    });
    container.querySelectorAll('input[name="exam-src-mode"]').forEach((r) => {
      r.onchange = () => {
        examState.genSourceMode = r.value;
        renderWorkspace();
      };
    });
    container.querySelectorAll(".btn-unselect-chip").forEach((b) => {
      b.onclick = () => {
        examState.selectedItemIds.delete(b.dataset.id);
        renderWorkspace();
      };
    });
    const verbChk = document.getElementById("exam-use-verbatim");
    if (verbChk) verbChk.onchange = () => (examState.genUseVerbatim = verbChk.checked);
    const numSel = document.getElementById("exam-num-items");
    if (numSel) {
      numSel.onchange = () => {
        if (numSel.value === "auto") {
          examState.genAutoNumItems = true;
        } else {
          examState.genAutoNumItems = false;
          examState.genNumItems = Number(numSel.value) || 2;
        }
      };
    }
    const diffSel = document.getElementById("exam-difficulty");
    if (diffSel) diffSel.onchange = () => (examState.genDifficulty = diffSel.value);
    const timerIn = document.getElementById("exam-timer-min");
    if (timerIn) timerIn.oninput = () => (examState.genTimerMin = timerIn.value);
    const weakChk = document.getElementById("exam-prioritize-weak");
    if (weakChk) weakChk.onchange = () => (examState.genPrioritizeWeak = weakChk.checked);
    const adaptChk = document.getElementById("exam-adapt-mixed");
    if (adaptChk) adaptChk.onchange = () => (examState.genAdaptMixed = adaptChk.checked);
    const twoPhaseChk = document.getElementById("exam-two-phase");
    if (twoPhaseChk) twoPhaseChk.onchange = () => (examState.genTwoPhase = twoPhaseChk.checked);
    const instIn = document.getElementById("exam-gen-instructions");
    if (instIn) instIn.oninput = () => (examState.genInstructions = instIn.value);

    const errCloseBtn = document.getElementById("btn-exam-gen-err-close");
    if (errCloseBtn) {
      errCloseBtn.onclick = () => {
        examState.lastGenerationError = null;
        renderWorkspace();
      };
    }

    const genBtn = document.getElementById("btn-exam-generate");
    if (genBtn) {
      genBtn.onclick = _generateSession;
    }
  }

  async function _generateSession() {
    const cid = examState.courseId;
    if (!cid) return;
    const hasRunningForCourse =
      Array.from(examState.sessionWatchers.values()).some((w) => w.courseId === cid) ||
      (examState.overview?.sessions || []).some((s) => s.status === "generating");
    if (hasRunningForCourse) {
      toast("Generazione esame già in corso per questo corso.", "err");
      return;
    }
    const btn = document.getElementById("btn-exam-generate");
    const model = document.getElementById("exam-model-select")?.value || getSavedModel("exam_model");
    const timerVal = Number(examState.genTimerMin);
    const useVerbatim = examState.genSourceMode === "selected" && examState.genUseVerbatim;
    const body = {
      mode: examState.genMode,
      scope_mode: examState.scopeMode,
      range_end_position: examState.scopeMode === "range" ? examState.rangeEndPos : null,
      manual_lesson_ids: examState.scopeMode === "manual" ? Array.from(examState.manualLessonIds) : [],
      source_item_ids: examState.genSourceMode === "selected" ? Array.from(examState.selectedItemIds) : [],
      use_verbatim: useVerbatim,
      adapt_mixed: examState.genAdaptMixed,
      prioritize_weak: examState.genPrioritizeWeak,
      num_items: examState.genNumItems,
      auto_num_items: examState.genMode === "written_mock" && examState.genAutoNumItems,
      difficulty: examState.genDifficulty,
      timer_minutes: Number.isFinite(timerVal) && timerVal > 0 ? Math.round(timerVal) : null,
      strategy_prefs: Array.from(examState.genStrategyPrefs),
      instructions: examState.genInstructions,
      model,
      async_mode: !useVerbatim,
      fast_two_phase: Boolean(
        (examState.genMode === "written_single" || examState.genMode === "written_mock") &&
          !useVerbatim &&
          (examState.genMode === "written_mock" || examState.genNumItems >= 2) &&
          examState.genTwoPhase
      ),
    };

    examState.lastGenerationError = null;
    setButtonLoading(btn, true, "Avvio...");
    try {
      const res = await api(`/api/courses/${encodeURIComponent(cid)}/exam/sessions/generate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (examState.courseId === cid) {
        examState.activeSession = res.session;
        examState.activeMessages = res.messages || [];
        examState.revealedHints = new Map();
        examState.subview = "sessions";
        if (res.session?.status === "generating") {
          _ensureSessionWatcher(res.session);
        } else if (res.session?.timer_minutes) {
          _initTimerForSession(res.session);
        }
        await refreshOverview({ silent: true });
        renderWorkspace();
      } else if (res.session?.status === "generating") {
        _ensureSessionWatcher(res.session);
      }
      if (!res.async) {
        toast("Sessione d'esame pronta!");
      }
    } catch (err) {
      if (err.name !== "AbortError") {
        examState.lastGenerationError = {
          message: err.message,
          mode: examState.genMode,
          model,
        };
        toast(err.message, "err");
        if (examState.courseId === cid) renderWorkspace();
      }
    } finally {
      if (btn) setButtonLoading(btn, false);
    }
  }

  function _openEditBankItemModal(existingItem = null) {
    const lessons = examState.overview?.lessons || state.lessons || [];
    const cur = existingItem || {
      item_type: "scritto",
      title: "",
      prompt_md: "",
      solution_md: "",
      points: "",
      difficulty: "esame",
      topics: [],
      lesson_ids: [],
    };
    const mappedSet = new Set(cur.lesson_ids || []);
    const lessonsBoxes = lessons
      .map((l) => {
        const pref = l.number_prefix ? `${escapeHtml(l.number_prefix)} ` : "";
        return `
          <label class="checkbox-label" style="font-size:12px;">
            <input type="checkbox" class="exam-item-lesson-chk" value="${escapeHtml(l.id)}" ${mappedSet.has(l.id) ? "checked" : ""} />
            <span>${pref}${escapeHtml(l.title)}</span>
          </label>`;
      })
      .join("");

    openModal(
      existingItem ? "Modifica esercizio / domanda d'esame" : "Nuovo esercizio / domanda manuale",
      `
      <div class="row-gap wrap">
        <div style="flex:2;min-width:200px;">
          <label class="small">Titolo</label>
          <input id="ei-title" type="text" class="input input-full" value="${escapeHtml(cur.title)}" placeholder="Es. Trave iperstatica con carico distribuito" />
        </div>
        <div style="flex:1;min-width:110px;">
          <label class="small">Tipo</label>
          <select id="ei-type" class="input input-full">
            <option value="scritto" ${cur.item_type === "scritto" ? "selected" : ""}>Scritto</option>
            <option value="orale" ${cur.item_type === "orale" ? "selected" : ""}>Orale</option>
          </select>
        </div>
        <div style="flex:1;min-width:110px;">
          <label class="small">Difficoltà</label>
          <select id="ei-diff" class="input input-full">
            <option value="base" ${cur.difficulty === "base" ? "selected" : ""}>Base</option>
            <option value="esame" ${cur.difficulty === "esame" ? "selected" : ""}>Esame</option>
            <option value="lode" ${cur.difficulty === "lode" ? "selected" : ""}>Lode</option>
          </select>
        </div>
        <div style="flex:1;min-width:90px;">
          <label class="small">Punteggio</label>
          <input id="ei-points" type="text" class="input input-full" value="${escapeHtml(cur.points || "")}" placeholder="es. 12 pt" />
        </div>
      </div>
      <label class="small">Argomenti (separati da virgola)</label>
      <input id="ei-topics" type="text" class="input input-full" value="${escapeHtml((cur.topics || []).join(", "))}" />
      <label class="small">Traccia / Domanda (Markdown + LaTeX)</label>
      <textarea id="ei-prompt" class="input input-full" rows="5">${escapeHtml(cur.prompt_md || "")}</textarea>
      <label class="small">Soluzione / Risposta attesa (opzionale)</label>
      <textarea id="ei-solution" class="input input-full" rows="4">${escapeHtml(cur.solution_md || "")}</textarea>
      <label class="small">Lezioni del corso collegate</label>
      <div style="max-height:170px;overflow-y:auto;border:1px solid var(--border);border-radius:8px;padding:8px;display:flex;flex-direction:column;gap:4px;">
        ${lessonsBoxes || '<span class="muted small">Nessuna lezione nel corso.</span>'}
      </div>
      <div class="row-gap" style="justify-content:flex-end;">
        <button type="button" id="ei-cancel" class="btn btn-secondary btn-sm">Annulla</button>
        <button type="button" id="ei-save" class="btn btn-primary btn-sm">Salva</button>
      </div>
    `,
      { wide: true }
    );

    document.getElementById("ei-cancel").onclick = closeModal;
    document.getElementById("ei-save").onclick = async () => {
      const btn = document.getElementById("ei-save");
      const modalBody = document.getElementById("modal-body");
      const lesson_ids = [];
      modalBody.querySelectorAll(".exam-item-lesson-chk:checked").forEach((c) => lesson_ids.push(c.value));
      const payload = {
        title: document.getElementById("ei-title").value.trim(),
        item_type: document.getElementById("ei-type").value,
        difficulty: document.getElementById("ei-diff").value,
        points: document.getElementById("ei-points").value.trim(),
        topics: document.getElementById("ei-topics").value.split(",").map((s) => s.trim()).filter(Boolean),
        prompt_md: document.getElementById("ei-prompt").value.trim(),
        solution_md: document.getElementById("ei-solution").value.trim(),
        lesson_ids,
      };
      if (!payload.title || !payload.prompt_md) {
        toast("Titolo e traccia sono obbligatori.", "err");
        return;
      }
      setButtonLoading(btn, true, "Salvataggio...");
      try {
        if (existingItem) {
          await api(`/api/exam/items/${encodeURIComponent(existingItem.id)}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
        } else {
          await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/items`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
        }
        closeModal();
        await refreshOverview();
        toast("Esercizio salvato nell'archivio");
      } catch (err) {
        toast(err.message, "err");
        setButtonLoading(btn, false);
      }
    };
  }

  function _openCheatsheetNoteModal(sectionId = "", existingNote = null) {
    const cs = examState.overview?.exam_profile?.cheatsheet || null;
    const sections = cs?.sections || [];
    const cur = existingNote || {
      section_id: sectionId || "",
      kind: "warning",
      title: "",
      body_md: "",
    };
    const secOpts = [
      `<option value="" ${!cur.section_id ? "selected" : ""}>Generale (margine foglio)</option>`,
      ...sections.map(
        (s) =>
          `<option value="${escapeHtml(s.id)}" ${cur.section_id === s.id ? "selected" : ""}>${escapeHtml(s.title)}</option>`
      ),
    ].join("");

    openModal(
      existingNote ? "Modifica nota a margine" : "Nuova nota a margine / ATTENZIONE!!!",
      `
      <div class="subform">
        <div class="row-gap wrap">
          <label class="inline-label" style="flex:1;min-width:160px;">Tipo
            <select id="csn-kind" class="input input-sm">
              <option value="warning" ${cur.kind === "warning" ? "selected" : ""}>ATTENZIONE!!! (trappola / errore)</option>
              <option value="sign" ${cur.kind === "sign" ? "selected" : ""}>Segno / Convenzione</option>
              <option value="unit" ${cur.kind === "unit" ? "selected" : ""}>Unità / Moltiplicatore</option>
              <option value="note" ${cur.kind === "note" ? "selected" : ""}>Nota rapida</option>
            </select>
          </label>
          <label class="inline-label" style="flex:1;min-width:160px;">Sezione
            <select id="csn-sec" class="input input-sm">${secOpts}</select>
          </label>
        </div>
        <label class="small">Titolo breve (opzionale)</label>
        <input id="csn-title" type="text" class="input input-full" value="${escapeHtml(cur.title || "")}" placeholder="Es. Ascissa curvilinea / Conversioni MPa / ATTENZIONE!!!" />
        <label class="small">Testo (supporta Markdown e LaTeX \`$...$\`)</label>
        <textarea id="csn-body" class="input input-full" rows="3" placeholder="Es. $A_0$ non è l'area della sezione, ma l'area racchiusa dalla linea media.">${escapeHtml(cur.body_md || "")}</textarea>
      </div>
      <div class="row-gap" style="justify-content:flex-end;">
        <button type="button" id="csn-cancel" class="btn btn-secondary btn-sm">Annulla</button>
        <button type="button" id="csn-save" class="btn btn-primary btn-sm">${existingNote ? "Salva modifiche" : "Aggiungi al margine"}</button>
      </div>
      `
    );

    document.getElementById("csn-cancel").onclick = closeModal;
    document.getElementById("csn-save").onclick = async () => {
      const btn = document.getElementById("csn-save");
      const payload = {
        kind: document.getElementById("csn-kind").value,
        section_id: document.getElementById("csn-sec").value,
        title: document.getElementById("csn-title").value.trim(),
        body_md: document.getElementById("csn-body").value.trim(),
      };
      if (!payload.title && !payload.body_md) {
        toast("Inserisci un titolo o un testo per la nota.", "err");
        return;
      }
      setButtonLoading(btn, true, "Salvataggio...");
      try {
        const base = `/api/courses/${encodeURIComponent(examState.courseId)}/exam/cheatsheet/notes`;
        const res = existingNote
          ? await api(`${base}/${encodeURIComponent(existingNote.id)}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            })
          : await api(base, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ ...payload, source: "manual", source_label: "Manuale" }),
            });
        examState.overview.exam_profile = res.exam_profile;
        examState.cheatsheetViewMode = "notes";
        closeModal();
        toast(existingNote ? "Nota aggiornata!" : "Nota aggiunta al margine!");
        renderWorkspace();
      } catch (err) {
        toast(err.message, "err");
        setButtonLoading(btn, false);
      }
    };
  }

  function _renderProfileStrategyHtml() {
    const ov = examState.overview || {};
    const ep = ov.exam_profile || {};
    const prof = ep.profile;
    const pb = ep.playbook;
    const cs = ep.cheatsheet || null;
    const folder = examState.course?.obsidian_folder || "";
    const defDurVal = ep.default_written_duration_minutes || "";
    const durPh = ep.suggested_duration_minutes ? `Suggerita: ${ep.suggested_duration_minutes}` : "es. 90";
    const totalItems = ep.total_item_count || (ov.items || []).length;
    const readyMats = ep.ready_material_count || 0;
    const allowedCount = Number(ov.scope_stats?.allowed_count || 0);
    const totalCount = Number(ov.scope_stats?.total_count || 0);

    const sections = cs?.sections || [];
    const marginNotes = cs?.margin_notes || [];
    const pendingSugs = cs?.pending_suggestions || [];
    const strugglesCnt = Number(ov.struggles_count || 0);
    const showNotes = examState.cheatsheetViewMode !== "barebones";
    const sugCountBadge = pendingSugs.length > 0 ? pendingSugs.length : strugglesCnt;
    const csIsFull = examState.cheatsheetScope === "all";
    const csEffectiveCount = csIsFull ? totalCount : allowedCount;
    const csMetaFull = Boolean(cs?.meta?.full_course || cs?.meta?.scope_mode === "all");
    const csHasSections = Boolean(cs && sections.length > 0);
    const csScopeMismatch = csHasSections && csMetaFull !== csIsFull;
    const csMetaAllowed = Number(cs?.meta?.allowed_count || (csMetaFull ? totalCount : allowedCount));
    const csMetaTotal = Number(cs?.meta?.total_count || totalCount);
    const csPaperScopeLabel = csHasSections
      ? csMetaFull
        ? `CORSO COMPLETO (${csMetaAllowed}/${csMetaTotal} LEZIONI)`
        : `${csMetaAllowed}/${csMetaTotal} LEZIONI`
      : csIsFull
      ? `CORSO COMPLETO (${totalCount}/${totalCount} LEZIONI)`
      : `${allowedCount}/${totalCount} LEZIONI`;
    const csGenBtnLabel = !csHasSections
      ? csIsFull
        ? "✦ Genera Completo"
        : "✦ Genera Barebones"
      : csScopeMismatch
      ? csIsFull
        ? "✦ Rigenera Completo"
        : "Rigenera su Perimetro"
      : csIsFull
      ? "Rigenera Completo"
      : "Rigenera Barebones";

    // Build obsidian:// link for cheatsheet note if saved
    const csObsPath = cs?.obsidian_rel_path || "";
    const csObsHref =
      csObsPath && typeof _buildFallbackObsidianUri === "function"
        ? _buildFallbackObsidianUri(csObsPath)
        : "";

    const suggestDrawerHtml = examState.cheatsheetShowSuggestions
      ? `<div class="exam-c2-suggest-drawer">
           <div class="row-between wrap">
             <div>
               <strong>Suggerimenti chirurgici dagli esercizi &amp; dubbi</strong>
               <div class="muted small">Proposte brevi stile <code>ATTENZIONE!!!</code> o fattori di conversione nate dai tuoi errori recenti (${strugglesCnt} segnali nel perimetro).</div>
             </div>
             <div class="row-gap">
               <button type="button" id="btn-cs-run-suggest" class="btn btn-primary btn-xs" ${!cs || sections.length === 0 ? "disabled" : ""}>✦ Analizza errori recenti</button>
               <button type="button" id="btn-cs-close-suggest" class="btn btn-ghost btn-xs">✕</button>
             </div>
           </div>
           ${
             pendingSugs.length === 0
               ? `<div class="muted small" style="margin-top:8px;">${
                   cs && sections.length > 0
                     ? "Nessuna proposta in attesa. Premi <strong>Analizza errori recenti</strong> per cercare nuove trappole dai tuoi esercizi corretti, quiz sbagliati o dubbi."
                     : "Genera prima una Cheatsheet Barebones."
                 }</div>`
               : `<div class="exam-c2-sug-list">
                    ${pendingSugs
                      .map(
                        (sg) => `<div class="exam-c2-sug-item">
                          <div class="exam-c2-sug-body">
                            <div class="row-gap wrap">
                              <span class="badge ${sg.kind === "warning" ? "badge-danger" : "badge-accent"}">${escapeHtml(sg.source_label || "Da errore")}</span>
                              <strong>${_renderInlineMdMath(sg.title || (sg.kind === "warning" ? "ATTENZIONE!!!" : "Nota"), folder)}</strong>
                            </div>
                            <div class="small">${_renderInlineMdMath(sg.body_md || "", folder)}</div>
                            ${sg.reason ? `<div class="muted small">${escapeHtml(sg.reason)}</div>` : ""}
                          </div>
                          <div class="row-gap">
                            <button type="button" class="btn btn-success btn-xs btn-cs-sug-apply" data-id="${escapeHtml(sg.id)}">+ Aggiungi</button>
                            <button type="button" class="btn btn-ghost btn-xs btn-cs-sug-dismiss" data-id="${escapeHtml(sg.id)}">✕</button>
                          </div>
                        </div>`
                      )
                      .join("")}
                  </div>`
           }
         </div>`
      : "";

    let paperInnerHtml = "";
    if (!cs || (sections.length === 0 && marginNotes.length === 0)) {
      paperInnerHtml = `
        <div class="exam-c2-empty">
          <h3>Nessuna Cheatsheet Barebones ancora</h3>
          <p>Parti da uno scheletro essenziale (solo formule, tabelle compatte e schemi SVG — zero prosa) dal <strong>perimetro studiato (${allowedCount}/${totalCount})</strong> oppure includi <strong>tutto il corso (${totalCount}/${totalCount} lezioni</strong>, anche quelle non ancora fatte). Aggiungerai note <strong>ATTENZIONE!!!</strong> dove incontri difficoltà negli esercizi.</p>
          <div class="row-gap wrap" style="justify-content:center;">
            <button type="button" id="btn-cs-generate-empty" class="btn ${!csIsFull ? "btn-primary" : "btn-secondary"} btn-sm" ${allowedCount === 0 ? "disabled" : ""}>✦ Genera da Perimetro (${allowedCount}/${totalCount})</button>
            <button type="button" id="btn-cs-generate-full-empty" class="btn ${csIsFull || allowedCount === 0 ? "btn-primary" : "btn-secondary"} btn-sm" ${totalCount === 0 ? "disabled" : ""}>✦ Genera Corso Completo (${totalCount}/${totalCount})</button>
            <button type="button" id="btn-cs-add-note-empty" class="btn btn-ghost btn-sm">+ Prima nota manuale</button>
          </div>
        </div>
      `;
    } else {
      const mainColsHtml = sections
        .map((sec, idx) => {
          const rowsHtml = (sec.rows || []).length
            ? `<table class="exam-c2-table">
                 <tbody>
                   ${(sec.rows || [])
                     .map(
                       (r) => `<tr class="${r.warning_highlight ? "is-warn" : ""}">
                         <td class="exam-c2-td-lbl">${_renderInlineMdMath(r.label || "", folder)}</td>
                         <td class="exam-c2-td-form">${_renderInlineMdMath(r.formula_md || "", folder)}</td>
                         <td class="exam-c2-td-note">${_renderInlineMdMath(r.note_md || "", folder)}</td>
                       </tr>`
                     )
                     .join("")}
                 </tbody>
               </table>`
            : "";
          const svgHtml = sec.svg_diagram
            ? `<figure class="exam-c2-svg-box">
                 ${sec.svg_diagram}
                 ${sec.svg_caption ? `<figcaption>${escapeHtml(sec.svg_caption)}</figcaption>` : ""}
               </figure>`
            : "";
          const ruleHtml = sec.rule_md
            ? `<div class="exam-c2-rule"><strong>Regola:</strong> ${_renderInlineMdMath(sec.rule_md, folder)}</div>`
            : "";
          const formulasHtml = sec.formulas_md
            ? `<div class="exam-c2-formulas markdown-body">${renderMarkdownWithMath(sec.formulas_md, folder)}</div>`
            : "";
          return `
            <section class="exam-c2-section" data-sec-id="${escapeHtml(sec.id)}">
              <div class="exam-c2-sec-head">
                <h4>${idx + 1}. ${_renderInlineMdMath(sec.title || `Sezione ${idx + 1}`, folder)}</h4>
                <button type="button" class="exam-c2-add-sec-note" data-sec="${escapeHtml(sec.id)}" title="Aggiungi nota a margine per questa sezione">+ Nota</button>
              </div>
              ${rowsHtml}
              ${formulasHtml}
              ${svgHtml}
              ${ruleHtml}
            </section>
          `;
        })
        .join("");

      const marginCardsHtml = marginNotes
        .map((n) => {
          const isWarn = n.kind === "warning";
          const headTitle = n.title || (isWarn ? "ATTENZIONE!!!" : n.kind === "unit" ? "Conversioni" : n.kind === "sign" ? "Segni" : "Nota");
          return `
            <div class="exam-c2-margin-card ${isWarn ? "is-warning" : ""}">
              <div class="exam-c2-mc-head">
                <strong>${_renderInlineMdMath(headTitle, folder)}</strong>
                <span class="exam-c2-mc-actions">
                  <button type="button" class="btn-cs-note-edit" data-id="${escapeHtml(n.id)}" title="Modifica">✎</button>
                  <button type="button" class="btn-cs-note-del" data-id="${escapeHtml(n.id)}" title="Rimuovi">✕</button>
                </span>
              </div>
              ${n.body_md ? `<div class="exam-c2-mc-body">${renderMarkdownWithMath(n.body_md, folder)}</div>` : ""}
              ${n.source_label ? `<div class="exam-c2-mc-src">${escapeHtml(n.source_label)}</div>` : ""}
            </div>
          `;
        })
        .join("");

      const inlineSugHtml = pendingSugs
        .slice(0, 2)
        .map(
          (sg) => `
          <div class="exam-c2-margin-card is-suggestion">
            <button type="button" class="exam-c2-sug-inline-btn btn-cs-sug-apply" data-id="${escapeHtml(sg.id)}">
              <strong>+ Inserisci nel margine: ${_renderInlineMdMath(sg.title || "Nota", folder)}</strong>
              <span>${escapeHtml(sg.source_label || "Da errore")} · Clicca per aggiungere</span>
            </button>
          </div>`
        )
        .join("");

      paperInnerHtml = `
        <div class="exam-c2-sheet-grid ${showNotes ? "" : "is-barebones"}">
          <div class="exam-c2-main-col">
            ${mainColsHtml}
          </div>
          ${
            showNotes
              ? `<aside class="exam-c2-margin-col">
                   <div class="exam-c2-margin-kicker">NOTE A MARGINE (${marginNotes.length})</div>
                   ${marginCardsHtml || '<div class="exam-c2-margin-empty">Nessuna nota ancora. Premi <strong>+ Nota</strong> quando incontri una trappola.</div>'}
                   ${inlineSugHtml}
                 </aside>`
              : ""
          }
        </div>
      `;
    }

    const profileBodyHtml = !prof
      ? `<div class="muted small">Nessun Profilo Esame generato ancora. ${totalItems > 0 ? `Hai <strong>${readyMats}</strong> appelli e <strong>${totalItems}</strong> esercizi pronti: clicca <strong>Analizza appelli</strong> per ottenere struttura tipica, archetipi ricorrenti e trappole del docente.` : "Carica prima uno o più vecchi appelli nell'Archivio."}</div>`
      : `
        <div class="row-gap wrap" style="margin-bottom:8px;">
          ${prof.typical_duration_minutes ? `<span class="badge badge-accent">⏱ Durata tipica: ${escapeHtml(String(prof.typical_duration_minutes))} min</span>` : ""}
          ${prof.typical_exercise_count ? `<span class="badge badge-muted">~${escapeHtml(String(prof.typical_exercise_count))} esercizi/appello</span>` : ""}
          <span class="badge badge-muted">Basato su ${ep.analyzed_material_count || 0} appelli · ${ep.analyzed_item_count || 0} item</span>
          ${ep.profile_stale ? `<span class="badge badge-warning">Da aggiornare</span>` : `<span class="badge badge-success">Aggiornato</span>`}
        </div>
        ${prof.summary_md ? `<div class="markdown-body">${renderMarkdownWithMath(prof.summary_md, folder)}</div>` : ""}
        ${prof.typical_structure_md ? `<div class="subform" style="margin-top:8px;"><div class="subform-title">Struttura tipica della prova</div><div class="markdown-body">${renderMarkdownWithMath(prof.typical_structure_md, folder)}</div></div>` : ""}
        ${
          Array.isArray(prof.topic_weights) && prof.topic_weights.length > 0
            ? `<div style="margin-top:12px;">
                 <strong class="small">Peso stimato degli argomenti</strong>
                 <div class="exam-weights-list">
                   ${prof.topic_weights
                     .map(
                       (w) => `<div class="exam-weight-row">
                         <div class="row-between small"><strong>${_renderInlineMdMath(w.topic || "", folder)}</strong><span>${escapeHtml(String(w.weight_pct || 0))}%</span></div>
                         <div class="exam-weight-bar"><span style="width:${Math.min(100, Math.max(0, Number(w.weight_pct) || 0))}%;"></span></div>
                         ${w.notes ? `<div class="muted small">${_renderInlineMdMath(w.notes, folder)}</div>` : ""}
                       </div>`
                     )
                     .join("")}
                 </div>
               </div>`
            : ""
        }
        ${
          Array.isArray(prof.recurring_archetypes) && prof.recurring_archetypes.length > 0
            ? `<div style="margin-top:12px;">
                 <strong class="small">Archetipi ricorrenti</strong>
                 <div class="exam-archetype-grid">
                   ${prof.recurring_archetypes
                     .map(
                       (a) => `<div class="exam-profile-archetype">
                         <div class="row-between wrap">
                           <strong>${_renderInlineMdMath(a.name || "", folder)}</strong>
                           <span class="badge badge-accent">${escapeHtml(_formatFreqLabel(a.frequency))}</span>
                         </div>
                         <div class="row-gap wrap">
                           <span class="badge badge-muted">${escapeHtml(a.item_type || "")}</span>
                           ${a.typical_points ? `<span class="badge badge-muted">${escapeHtml(a.typical_points)}</span>` : ""}
                           ${a.typical_minutes ? `<span class="badge badge-muted">⏱ ~${escapeHtml(String(a.typical_minutes))} min</span>` : ""}
                           ${_renderLessonTags(a.lesson_ids)}
                         </div>
                         <div class="small markdown-body">${renderMarkdownWithMath(a.description_md || "", folder)}</div>
                         ${Array.isArray(a.common_pitfalls) && a.common_pitfalls.length > 0 ? `<ul class="small" style="margin:4px 0 0;">${a.common_pitfalls.map((pf) => `<li><strong>Trappola:</strong> ${_renderInlineMdMath(pf, folder)}</li>`).join("")}</ul>` : ""}
                       </div>`
                     )
                     .join("")}
                 </div>
               </div>`
            : ""
        }
        ${
          Array.isArray(prof.professor_style_traps) && prof.professor_style_traps.length > 0
            ? `<div class="exam-oos-warning" style="margin-top:12px;">
                 <strong class="small">Abitudini &amp; trappole tipiche del docente:</strong>
                 <ul class="small" style="margin:4px 0 0;">${prof.professor_style_traps.map((t) => `<li>${_renderInlineMdMath(t, folder)}</li>`).join("")}</ul>
               </div>`
            : ""
        }
      `;

    const playbookBodyHtml = !pb
      ? `<div class="muted small">Seleziona la durata, le tue specifiche operative e genera il Playbook strategico ottimale vincolato alle lezioni studiate.</div>`
      : `
        <div class="row-between wrap" style="margin-bottom:8px;">
          <h4 style="margin:0;">${_renderInlineMdMath(pb.title || "Playbook Strategico d'Esame", folder)}</h4>
          <div class="row-gap wrap">
            ${pb.meta?.duration_minutes ? `<span class="badge badge-accent">⏱ ${escapeHtml(String(pb.meta.duration_minutes))} min</span>` : ""}
            ${ep.obsidian_rel_path ? `<span class="badge badge-obsidian" title="${escapeHtml(ep.obsidian_rel_path)}">Obsidian salvato</span>` : ""}
          </div>
        </div>
        ${Array.isArray(pb.out_of_scope_warnings) && pb.out_of_scope_warnings.length > 0 ? `<div class="exam-oos-warning"><strong class="small">Archetipi fuori perimetro:</strong><ul class="small" style="margin:4px 0 0;">${pb.out_of_scope_warnings.map((w) => `<li>${_renderInlineMdMath(w, folder)}</li>`).join("")}</ul></div>` : ""}
        ${pb.overview_md ? `<div class="markdown-body">${renderMarkdownWithMath(pb.overview_md, folder)}</div>` : ""}
        ${
          Array.isArray(pb.attack_order) && pb.attack_order.length > 0
            ? `<div style="margin-top:10px;">
                 <strong class="small">Ordine d'attacco consigliato</strong>
                 <div class="exam-timeline">
                   ${pb.attack_order
                     .map(
                       (st) => `<div class="exam-timeline-row">
                         <span class="badge badge-accent">${escapeHtml(String(st.step || ""))}. ${escapeHtml(String(st.recommended_minutes || 0))} min</span>
                         <div><strong>${_renderInlineMdMath(st.target_archetype || "", folder)}</strong><div class="small muted">${_renderInlineMdMath(st.why_md || "", folder)}</div></div>
                       </div>`
                     )
                     .join("")}
                 </div>
               </div>`
            : ""
        }
        ${
          Array.isArray(pb.archetype_strategies) && pb.archetype_strategies.length > 0
            ? `<div style="display:flex;flex-direction:column;gap:10px;margin-top:12px;">
                 <div class="row-between wrap">
                   <strong class="small">Strategia ottimale per tipologia</strong>
                   <button type="button" id="btn-pb-toggle-all-strat" class="btn btn-ghost btn-xs">Espandi tutte</button>
                 </div>
                 ${pb.archetype_strategies
                   .map(
                     (st) => `<details class="exam-strategy-box pb-strat-detail">
                       <summary style="cursor:pointer;font-weight:600;">${_renderInlineMdMath(st.archetype_name || "", folder)}</summary>
                       <div class="exam-strategy-body">
                         <div class="row-gap wrap">${_renderLessonTags(st.lesson_ids)}</div>
                         ${st.recommended_method ? `<div class="small"><strong>Metodo consigliato:</strong> ${_renderInlineMdMath(st.recommended_method, folder)}</div>` : ""}
                         ${st.why_best_for_constraints_md ? `<div class="markdown-body">${renderMarkdownWithMath(st.why_best_for_constraints_md, folder)}</div>` : ""}
                         ${st.step_by_step_plan_md ? `<div class="markdown-body">${renderMarkdownWithMath(st.step_by_step_plan_md, folder)}</div>` : ""}
                         ${Array.isArray(st.shortcuts_and_checks) && st.shortcuts_and_checks.length > 0 ? `<div><strong class="small">Scorciatoie e verifiche:</strong><ul class="small">${st.shortcuts_and_checks.map((sc) => `<li>${_renderInlineMdMath(sc, folder)}</li>`).join("")}</ul></div>` : ""}
                         ${Array.isArray(st.avoid_mistakes) && st.avoid_mistakes.length > 0 ? `<div><strong class="small">Errori da evitare:</strong><ul class="small">${st.avoid_mistakes.map((av) => `<li>${_renderInlineMdMath(av, folder)}</li>`).join("")}</ul></div>` : ""}
                       </div>
                     </details>`
                   )
                   .join("")}
               </div>`
            : ""
        }
        ${
          Array.isArray(pb.anti_error_checklist) && pb.anti_error_checklist.length > 0
            ? `<div class="subform" style="margin-top:12px;">
                 <div class="subform-title">Checklist anti-errore finale</div>
                 <ul class="small" style="margin:0;">${pb.anti_error_checklist.map((c) => `<li>${_renderInlineMdMath(c, folder)}</li>`).join("")}</ul>
               </div>`
            : ""
        }
      `;

    return `
      <div class="exam-c2-toolbar">
        <div class="exam-c2-tb-left">
          <div class="exam-c2-seg" role="group" aria-label="Vista Cheatsheet">
            <button type="button" class="${!showNotes ? "active" : ""}" data-cs-mode="barebones">Barebones</button>
            <button type="button" class="${showNotes ? "active" : ""}" data-cs-mode="notes">+ Mie note (${marginNotes.length})</button>
          </div>
          <div class="exam-c2-seg is-scope" role="group" aria-label="Copertura Cheatsheet">
            <button type="button" class="${!csIsFull ? "active" : ""}" data-cs-scope="perimeter" title="Usa solo le lezioni nel perimetro studiato">Perimetro (${allowedCount}/${totalCount})</button>
            <button type="button" class="${csIsFull ? "active" : ""}" data-cs-scope="all" title="Include tutto il corso, anche le lezioni non ancora fatte">Corso completo (${totalCount}/${totalCount})</button>
          </div>
          <button type="button" id="btn-cs-generate" class="btn ${csScopeMismatch ? "btn-primary" : "btn-secondary"} btn-xs" ${csEffectiveCount === 0 ? "disabled" : ""}>${csGenBtnLabel}</button>
          <button type="button" id="btn-cs-add-note" class="btn btn-ghost btn-xs">+ Nota</button>
        </div>
        <div class="exam-c2-tb-right">
          <button type="button" id="btn-cs-suggest-toggle" class="btn btn-secondary btn-xs">
            ✦ ${sugCountBadge > 0 ? `${sugCountBadge} suggerimenti da errori` : "Suggerimenti da errori"}
          </button>
          <button type="button" id="btn-cs-print" class="btn btn-secondary btn-xs" ${!cs ? "disabled" : ""}>Stampa / PDF A4</button>
          <button type="button" id="btn-cs-export-obs" class="btn btn-obsidian btn-xs" ${!cs ? "disabled" : ""}>↗ Salva su Obsidian</button>
          ${csObsHref ? `<a href="${escapeHtml(csObsHref)}" class="btn btn-ghost btn-xs" title="${escapeHtml(csObsPath)}">Apri nota</a>` : ""}
        </div>
      </div>

      ${suggestDrawerHtml}

      <article id="exam-c2-paper" class="exam-c2-paper">
        <header class="exam-c2-paper-head">
          <h2>${escapeHtml(cs?.title || `Formulario Operativo — ${examState.course?.name || ""}`)}</h2>
          <span class="exam-c2-paper-meta">FOGLIO A4 · ${csPaperScopeLabel}${csObsPath ? " · OBSIDIAN" : ""}</span>
        </header>
        ${paperInnerHtml}
      </article>

      <details class="card exam-c2-playbook-details">
        <summary class="exam-c2-playbook-summary">
          <span><strong>Profilo Appelli &amp; Playbook Strategico</strong> <span class="muted small">(tempi, archetipi ricorrenti, preferenze corso e ordine d'attacco)</span></span>
          ${ep.profile_stale ? '<span class="badge badge-warning">Da aggiornare</span>' : prof ? '<span class="badge badge-success">Attivo</span>' : ""}
        </summary>
        <div class="exam-c2-playbook-inner">
          ${_renderScopeBarHtml()}
          <div class="exam-grid-2">
            <div class="card">
              <h3>Preferenze standard del corso</h3>
              <div class="subform">
                <label class="inline-label">Durata standard esame scritto (min)
                  <input id="exam-prof-default-dur" type="number" min="1" max="600" class="input input-sm" style="width:110px;" placeholder="${escapeHtml(durPh)}" value="${escapeHtml(String(defDurVal))}" />
                </label>
                <label class="small">Obiettivi operativi predefiniti</label>
                ${_renderPresetChipsHtml(examState.playbookPrefs, "data-pb-pref")}
                <label class="small" style="margin-top:6px;">Specifiche personalizzate predefinite</label>
                <textarea id="exam-prof-default-notes" class="input input-full" rows="2" placeholder="Es. Portare al minimo errori di calcolo e lasciare 10 min di rilettura...">${escapeHtml(examState.playbookNotes)}</textarea>
                <div class="row-gap" style="justify-content:flex-end;">
                  <button type="button" id="btn-exam-save-prof-settings" class="btn btn-secondary btn-sm">Salva preferenze corso</button>
                </div>
              </div>
            </div>

            <div class="card">
              <div class="row-between wrap" style="margin-bottom:8px;">
                <div>
                  <h3 style="margin:0;">Profilo degli appelli del corso</h3>
                  <span class="muted small">Sintesi strutturata di tutti gli esami caricati in archivio.</span>
                </div>
                <button type="button" id="btn-exam-analyze-profile" class="btn btn-primary btn-sm" ${totalItems === 0 ? "disabled" : ""}>
                  ${prof ? (ep.profile_stale ? "Aggiorna Profilo" : "Rianalizza Profilo") : "Analizza appelli"}
                </button>
              </div>
              ${profileBodyHtml}
            </div>
          </div>

          <div class="card">
            <div class="row-between wrap" style="margin-bottom:10px;">
              <div>
                <h3 style="margin:0;">Playbook Strategico d'Esame</h3>
                <span class="muted small">Miglior strategia usando rigorosamente solo le lezioni nel perimetro.</span>
              </div>
              <div class="row-gap wrap">
                <label class="inline-label">Durata (min)
                  <input id="exam-pb-dur" type="number" min="1" max="600" class="input input-sm" style="width:90px;" placeholder="${escapeHtml(durPh)}" value="${escapeHtml(examState.playbookDurationMin)}" />
                </label>
                <button type="button" id="btn-exam-generate-playbook" class="btn btn-primary btn-sm" ${allowedCount === 0 ? "disabled" : ""}>Genera Playbook</button>
                ${prof || pb ? `<button type="button" id="btn-exam-export-playbook" class="btn btn-obsidian btn-sm">↗ Esporta Playbook su Obsidian</button>` : ""}
              </div>
            </div>
            ${playbookBodyHtml}
          </div>
        </div>
      </details>
    `;
  }

  async function _generateCheatsheetBarebones(triggerBtn, overrideScope = null) {
    const cid = examState.courseId;
    if (!cid) return;
    if (overrideScope === "all" || overrideScope === "perimeter") {
      examState.cheatsheetScope = overrideScope;
    }
    const useFull = examState.cheatsheetScope === "all";
    const jobKey = `exam-cs:${cid}`;
    const controller = startJob(
      jobKey,
      useFull ? "Generazione Cheatsheet Completa..." : "Generazione Cheatsheet Barebones..."
    );
    if (triggerBtn) setButtonLoading(triggerBtn, true, "Generazione...");
    try {
      const res = await api(`/api/courses/${encodeURIComponent(cid)}/exam/cheatsheet/generate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scope_mode: useFull ? "all" : examState.scopeMode,
          include_uncompleted: useFull,
          range_end_position: !useFull && examState.scopeMode === "range" ? examState.rangeEndPos : null,
          manual_lesson_ids: !useFull && examState.scopeMode === "manual" ? Array.from(examState.manualLessonIds) : [],
          preserve_user_notes: true,
          duration_minutes: Number(examState.playbookDurationMin) || null,
          strategy_prefs: Array.from(examState.playbookPrefs),
          custom_notes: examState.playbookNotes.trim(),
          model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
        }),
        signal: controller.signal,
      });
      examState.overview.exam_profile = res.exam_profile;
      toast(useFull ? "Cheatsheet completa pronta!" : "Cheatsheet Barebones pronta!");
      renderWorkspace();
    } catch (err) {
      if (err.name !== "AbortError") toast(err.message, "err");
    } finally {
      endJob(jobKey);
      if (triggerBtn) setButtonLoading(triggerBtn, false);
    }
  }

  function _bindProfileStrategyEvents(container) {
    // C2 Cheatsheet toolbar & paper actions
    container.querySelectorAll("[data-cs-mode]").forEach((btn) => {
      btn.onclick = () => {
        examState.cheatsheetViewMode = btn.dataset.csMode;
        renderWorkspace();
      };
    });
    container.querySelectorAll("[data-cs-scope]").forEach((btn) => {
      btn.onclick = () => {
        examState.cheatsheetScope = btn.dataset.csScope === "all" ? "all" : "perimeter";
        renderWorkspace();
      };
    });

    const genCsBtn = document.getElementById("btn-cs-generate");
    if (genCsBtn) genCsBtn.onclick = () => _generateCheatsheetBarebones(genCsBtn);
    const genCsEmptyBtn = document.getElementById("btn-cs-generate-empty");
    if (genCsEmptyBtn) genCsEmptyBtn.onclick = () => _generateCheatsheetBarebones(genCsEmptyBtn, "perimeter");
    const genCsFullEmptyBtn = document.getElementById("btn-cs-generate-full-empty");
    if (genCsFullEmptyBtn) genCsFullEmptyBtn.onclick = () => _generateCheatsheetBarebones(genCsFullEmptyBtn, "all");

    const addNoteBtn = document.getElementById("btn-cs-add-note");
    if (addNoteBtn) addNoteBtn.onclick = () => _openCheatsheetNoteModal("");
    const addNoteEmptyBtn = document.getElementById("btn-cs-add-note-empty");
    if (addNoteEmptyBtn) addNoteEmptyBtn.onclick = () => _openCheatsheetNoteModal("");

    container.querySelectorAll(".exam-c2-add-sec-note").forEach((b) => {
      b.onclick = () => _openCheatsheetNoteModal(b.dataset.sec || "");
    });

    container.querySelectorAll(".btn-cs-note-edit").forEach((b) => {
      b.onclick = () => {
        const notes = examState.overview?.exam_profile?.cheatsheet?.margin_notes || [];
        const found = notes.find((n) => n.id === b.dataset.id);
        if (found) _openCheatsheetNoteModal(found.section_id || "", found);
      };
    });

    container.querySelectorAll(".btn-cs-note-del").forEach((b) => {
      b.onclick = async () => {
        try {
          const res = await api(
            `/api/courses/${encodeURIComponent(examState.courseId)}/exam/cheatsheet/notes/${encodeURIComponent(b.dataset.id)}`,
            { method: "DELETE" }
          );
          examState.overview.exam_profile = res.exam_profile;
          toast("Nota rimossa");
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    const sugToggle = document.getElementById("btn-cs-suggest-toggle");
    if (sugToggle) {
      sugToggle.onclick = () => {
        examState.cheatsheetShowSuggestions = !examState.cheatsheetShowSuggestions;
        renderWorkspace();
      };
    }
    const sugClose = document.getElementById("btn-cs-close-suggest");
    if (sugClose) {
      sugClose.onclick = () => {
        examState.cheatsheetShowSuggestions = false;
        renderWorkspace();
      };
    }

    const runSugBtn = document.getElementById("btn-cs-run-suggest");
    if (runSugBtn) {
      runSugBtn.onclick = async () => {
        const cid = examState.courseId;
        const jobKey = `exam-cs-sug:${cid}`;
        const controller = startJob(jobKey, "Analisi errori per Cheatsheet...");
        setButtonLoading(runSugBtn, true, "Analisi...");
        try {
          const useFull = examState.cheatsheetScope === "all";
          const res = await api(`/api/courses/${encodeURIComponent(cid)}/exam/cheatsheet/suggest`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              scope_mode: useFull ? "all" : examState.scopeMode,
              range_end_position: !useFull && examState.scopeMode === "range" ? examState.rangeEndPos : null,
              manual_lesson_ids: !useFull && examState.scopeMode === "manual" ? Array.from(examState.manualLessonIds) : [],
              model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
            }),
            signal: controller.signal,
          });
          if (res.exam_profile) examState.overview.exam_profile = res.exam_profile;
          if (res.message) toast(res.message);
          else toast(`${(res.suggestions || []).length} suggerimenti pronti!`);
          renderWorkspace();
        } catch (err) {
          if (err.name !== "AbortError") toast(err.message, "err");
        } finally {
          endJob(jobKey);
          setButtonLoading(runSugBtn, false);
        }
      };
    }

    container.querySelectorAll(".btn-cs-sug-apply").forEach((b) => {
      b.onclick = async () => {
        try {
          const res = await api(
            `/api/courses/${encodeURIComponent(examState.courseId)}/exam/cheatsheet/suggestions/${encodeURIComponent(b.dataset.id)}/apply`,
            { method: "POST" }
          );
          examState.overview.exam_profile = res.exam_profile;
          examState.cheatsheetViewMode = "notes";
          toast("Nota aggiunta al margine!");
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    container.querySelectorAll(".btn-cs-sug-dismiss").forEach((b) => {
      b.onclick = async () => {
        try {
          const res = await api(
            `/api/courses/${encodeURIComponent(examState.courseId)}/exam/cheatsheet/suggestions/${encodeURIComponent(b.dataset.id)}`,
            { method: "DELETE" }
          );
          examState.overview.exam_profile = res.exam_profile;
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    const printBtn = document.getElementById("btn-cs-print");
    if (printBtn) {
      printBtn.onclick = () => window.print();
    }

    const expCsBtn = document.getElementById("btn-cs-export-obs");
    if (expCsBtn) {
      expCsBtn.onclick = async () => {
        setButtonLoading(expCsBtn, true, "Salvo...");
        try {
          const res = await api(
            `/api/courses/${encodeURIComponent(examState.courseId)}/exam/cheatsheet/export-obsidian`,
            { method: "POST" }
          );
          if (res.exam_profile) examState.overview.exam_profile = res.exam_profile;
          const svgTxt = res.svg_count ? ` (${res.svg_count} schemi SVG)` : "";
          toast(`Cheatsheet salvata su Obsidian: ${res.rel_path}${svgTxt}`);
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(expCsBtn, false);
        }
      };
    }

    container.querySelectorAll("[data-pb-pref]").forEach((btn) => {
      btn.onclick = () => {
        const pid = btn.dataset.pbPref;
        if (examState.playbookPrefs.has(pid)) examState.playbookPrefs.delete(pid);
        else examState.playbookPrefs.add(pid);
        btn.classList.toggle("active", examState.playbookPrefs.has(pid));
      };
    });
    const notesEl = document.getElementById("exam-prof-default-notes");
    if (notesEl) notesEl.oninput = () => (examState.playbookNotes = notesEl.value);
    const pbDurEl = document.getElementById("exam-pb-dur");
    if (pbDurEl) pbDurEl.oninput = () => (examState.playbookDurationMin = pbDurEl.value);

    const savePrefsBtn = document.getElementById("btn-exam-save-prof-settings");
    if (savePrefsBtn) {
      savePrefsBtn.onclick = async () => {
        const rawDur = Number(document.getElementById("exam-prof-default-dur")?.value);
        const durVal = Number.isFinite(rawDur) && rawDur > 0 ? Math.round(rawDur) : 0;
        const notes = document.getElementById("exam-prof-default-notes")?.value.trim() || "";
        const prefs = Array.from(examState.playbookPrefs);
        setButtonLoading(savePrefsBtn, true, "Salvataggio...");
        try {
          const res = await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/profile/settings`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              default_written_duration_minutes: durVal,
              default_strategy_prefs: prefs,
              default_strategy_notes: notes,
            }),
          });
          examState.overview.exam_profile = res.exam_profile;
          examState.genStrategyPrefs = new Set(prefs);
          if (durVal > 0) {
            examState.playbookDurationMin = String(durVal);
            if (examState.genMode === "written_mock") examState.genTimerMin = String(durVal);
          }
          toast("Preferenze esame del corso salvate!");
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(savePrefsBtn, false);
        }
      };
    }

    const analyzeBtn = document.getElementById("btn-exam-analyze-profile");
    if (analyzeBtn) {
      analyzeBtn.onclick = async () => {
        const cid = examState.courseId;
        const jobKey = `exam-prof:${cid}`;
        const controller = startJob(jobKey, "Analisi Profilo Esame...");
        setButtonLoading(analyzeBtn, true, "Analisi in corso...");
        try {
          const res = await api(`/api/courses/${encodeURIComponent(cid)}/exam/profile/analyze`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
            }),
            signal: controller.signal,
          });
          examState.overview.exam_profile = res.exam_profile;
          if (!examState.playbookDurationMin && res.exam_profile?.default_written_duration_minutes) {
            examState.playbookDurationMin = String(res.exam_profile.default_written_duration_minutes);
          }
          toast("Profilo esame aggiornato!");
          renderWorkspace();
        } catch (err) {
          if (err.name !== "AbortError") toast(err.message, "err");
        } finally {
          endJob(jobKey);
          setButtonLoading(analyzeBtn, false);
        }
      };
    }

    const genPbBtn = document.getElementById("btn-exam-generate-playbook");
    if (genPbBtn) {
      genPbBtn.onclick = async () => {
        const cid = examState.courseId;
        const rawDur = Number(document.getElementById("exam-pb-dur")?.value);
        const dur = Number.isFinite(rawDur) && rawDur > 0 ? Math.round(rawDur) : null;
        const jobKey = `exam-pb:${cid}`;
        const controller = startJob(jobKey, "Generazione Playbook Strategico...");
        setButtonLoading(genPbBtn, true, "Elaborazione...");
        try {
          const res = await api(`/api/courses/${encodeURIComponent(cid)}/exam/playbook/generate`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              scope_mode: examState.scopeMode,
              range_end_position: examState.scopeMode === "range" ? examState.rangeEndPos : null,
              manual_lesson_ids: examState.scopeMode === "manual" ? Array.from(examState.manualLessonIds) : [],
              duration_minutes: dur,
              strategy_prefs: Array.from(examState.playbookPrefs),
              custom_notes: examState.playbookNotes.trim(),
              model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
            }),
            signal: controller.signal,
          });
          examState.overview.exam_profile = res.exam_profile;
          toast("Playbook strategico pronto!");
          renderWorkspace();
        } catch (err) {
          if (err.name !== "AbortError") toast(err.message, "err");
        } finally {
          endJob(jobKey);
          setButtonLoading(genPbBtn, false);
        }
      };
    }

    const toggleAllBtn = document.getElementById("btn-pb-toggle-all-strat");
    if (toggleAllBtn) {
      toggleAllBtn.onclick = () => {
        const items = Array.from(container.querySelectorAll(".pb-strat-detail"));
        const anyClosed = items.some((d) => !d.open);
        items.forEach((d) => {
          d.open = anyClosed;
        });
        toggleAllBtn.textContent = anyClosed ? "Comprimi tutte" : "Espandi tutte";
      };
    }

    const expPbBtn = document.getElementById("btn-exam-export-playbook");
    if (expPbBtn) {
      expPbBtn.onclick = async () => {
        setButtonLoading(expPbBtn, true, "Esportazione...");
        try {
          const res = await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/playbook/export-obsidian`, {
            method: "POST",
          });
          examState.overview.exam_profile.obsidian_rel_path = res.rel_path;
          toast(`Esportato in Obsidian: ${res.rel_path}`);
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(expPbBtn, false);
        }
      };
    }
  }

  function _openEditMaterialModal(mat) {
    openModal(
      "Modifica metadati appello / materiale",
      `
      <div class="subform">
        <label class="small">Titolo</label>
        <input id="em-title" type="text" class="input input-full" value="${escapeHtml(mat.title || "")}" />
        <div class="row-gap wrap">
          <label class="inline-label">Tipo
            <select id="em-type" class="input input-sm">
              <option value="scritto" ${mat.exam_type === "scritto" ? "selected" : ""}>Scritto</option>
              <option value="orale" ${mat.exam_type === "orale" ? "selected" : ""}>Orale</option>
              <option value="misto" ${mat.exam_type === "misto" ? "selected" : ""}>Misto</option>
            </select>
          </label>
          <label class="inline-label">Data
            <input id="em-date" type="date" class="input input-sm" value="${escapeHtml(mat.exam_date || "")}" />
          </label>
          <label class="inline-label">Durata (min)
            <input id="em-dur" type="number" min="0" max="600" class="input input-sm" style="width:90px;" placeholder="Opz." value="${escapeHtml(mat.duration_minutes ? String(mat.duration_minutes) : "")}" />
          </label>
        </div>
        <label class="checkbox-label">
          <input id="em-hassol" type="checkbox" ${mat.has_solution ? "checked" : ""} />
          <span>Contiene soluzioni</span>
        </label>
      </div>
      <div class="row-gap" style="justify-content:flex-end;">
        <button type="button" id="em-cancel" class="btn btn-secondary btn-sm">Annulla</button>
        <button type="button" id="em-save" class="btn btn-primary btn-sm">Salva</button>
      </div>
      `
    );
    document.getElementById("em-cancel").onclick = closeModal;
    document.getElementById("em-save").onclick = async () => {
      const btn = document.getElementById("em-save");
      const rawDur = Number(document.getElementById("em-dur").value);
      const dur = Number.isFinite(rawDur) && rawDur > 0 ? Math.round(rawDur) : 0;
      setButtonLoading(btn, true, "Salvataggio...");
      try {
        await api(`/api/exam/materials/${encodeURIComponent(mat.id)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            title: document.getElementById("em-title").value.trim(),
            exam_type: document.getElementById("em-type").value,
            exam_date: document.getElementById("em-date").value,
            duration_minutes: dur,
            has_solution: document.getElementById("em-hassol").checked,
          }),
        });
        closeModal();
        await refreshOverview();
        toast("Materiale aggiornato!");
      } catch (err) {
        toast(err.message, "err");
        setButtonLoading(btn, false);
      }
    };
  }

  function _openExamObsidianPicker() {
    openModal("Seleziona note Obsidian da importare", '<div class="muted small">Caricamento note del vault...</div>', { wide: true });
    const folder = examState.course?.obsidian_folder || "";
    api(`/api/vault/notes?folder=${encodeURIComponent(folder)}&recursive=true`)
      .then((res) => {
        const notes = res.notes || [];
        const body = document.getElementById("modal-body");
        if (!body) return;
        if (notes.length === 0) {
          body.innerHTML = '<div class="muted">Nessuna nota trovata nel vault.</div>';
          return;
        }
        const picked = new Set(examState.obsidianSelectedPaths);
        body.innerHTML = `
          <input id="exam-obs-filter" type="text" class="input input-full" placeholder="Filtra per titolo o percorso..." />
          <div id="exam-obs-list" style="max-height:340px;overflow-y:auto;display:flex;flex-direction:column;gap:6px;"></div>
          <div class="row-between wrap" style="margin-top:8px;">
            <span id="exam-obs-count" class="muted small">${picked.size} note selezionate</span>
            <div class="row-gap">
              <button type="button" id="exam-obs-clear" class="btn btn-ghost btn-sm">Azzera</button>
              <button type="button" id="exam-obs-done" class="btn btn-primary btn-sm">Conferma selezione</button>
            </div>
          </div>
        `;
        const render = (q) => {
          const list = document.getElementById("exam-obs-list");
          list.innerHTML = "";
          for (const n of notes.filter((x) => !q || (x.title + " " + x.rel_path).toLowerCase().includes(q)).slice(0, 120)) {
            const row = document.createElement("label");
            row.className = "vault-list-item";
            row.style.cursor = "pointer";
            row.innerHTML = `
              <div class="row-gap" style="align-items:flex-start;">
                <input type="checkbox" ${picked.has(n.rel_path) ? "checked" : ""} />
                <div>
                  <strong>${escapeHtml(n.title)}</strong>
                  <div class="muted small">${escapeHtml(n.rel_path)}</div>
                </div>
              </div>
            `;
            row.querySelector("input").onchange = (ev) => {
              if (ev.target.checked) picked.add(n.rel_path);
              else picked.delete(n.rel_path);
              document.getElementById("exam-obs-count").textContent = `${picked.size} note selezionate`;
            };
            list.appendChild(row);
          }
        };
        render("");
        document.getElementById("exam-obs-filter").oninput = (e) => render(e.target.value.trim().toLowerCase());
        document.getElementById("exam-obs-clear").onclick = () => {
          picked.clear();
          document.getElementById("exam-obs-count").textContent = "0 note selezionate";
          render(document.getElementById("exam-obs-filter").value.trim().toLowerCase());
        };
        document.getElementById("exam-obs-done").onclick = () => {
          examState.obsidianSelectedPaths = new Set(picked);
          examState.obsidianRelPath = Array.from(picked)[0] || "";
          closeModal();
          const lbl = document.getElementById("exam-obs-picked-label");
          if (lbl) {
            lbl.textContent = picked.size === 0 ? "Nessuna nota selezionata" : picked.size === 1 ? examState.obsidianRelPath : `${picked.size} note selezionate`;
          }
        };
      })
      .catch((err) => {
        const body = document.getElementById("modal-body");
        if (body) body.innerHTML = `<div class="muted">${escapeHtml(err.message)}</div>`;
      });
  }

  function _renderArchiveHtml() {
    const ov = examState.overview || {};
    const materials = ov.materials || [];
    const allItems = ov.items || [];
    const folder = examState.course?.obsidian_folder || "";
    const stats = ov.scope_stats || {};
    const readiness = stats.readiness || {};
    const lessons = ov.lessons || [];
    const sm = examState.scopeMode;

    // Validate currently selected material
    const selectedMat =
      examState.archiveSelectedMaterialId !== "all"
        ? materials.find((m) => m.id === examState.archiveSelectedMaterialId) || null
        : null;
    if (examState.archiveSelectedMaterialId !== "all" && !selectedMat) {
      examState.archiveSelectedMaterialId = "all";
    }

    // Count items per material
    const countByMat = new Map();
    for (const it of allItems) {
      const mid = String(it.material_id || "");
      countByMat.set(mid, (countByMat.get(mid) || 0) + 1);
    }

    const q = (examState.archiveSearchQuery || "").trim().toLowerCase();
    const scopedToMat = selectedMat
      ? allItems.filter((it) => it.material_id === selectedMat.id)
      : allItems;
    const matReadiness = { pronto: 0, parziale: 0, futuro: 0, da_mappare: 0 };
    for (const it of scopedToMat) {
      const k = it.readiness || "da_mappare";
      matReadiness[k] = (matReadiness[k] || 0) + 1;
    }

    const filteredItems = scopedToMat.filter((it) => {
      if (examState.filterType !== "all" && it.item_type !== examState.filterType) return false;
      if (examState.filterReadiness !== "all" && it.readiness !== examState.filterReadiness) return false;
      if (q) {
        const hay = `${it.title || ""} ${(it.topics || []).join(" ")} ${it.prompt_md || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const materialsListHtml = materials
      .map((m) => {
        const isActive = selectedMat && selectedMat.id === m.id;
        const mCnt = countByMat.get(String(m.id)) || 0;
        const dotCls =
          m.extraction_status === "ready"
            ? "is-ready"
            : m.extraction_status === "failed"
            ? "is-err"
            : "is-busy";
        const stTxt =
          m.extraction_status === "ready"
            ? "Pronto"
            : m.extraction_status === "failed"
            ? "Errore"
            : m.extraction_status === "uploaded"
            ? "In coda"
            : "In corso";
        const metaBits = [
          `${mCnt} es.`,
          m.duration_minutes ? `${m.duration_minutes} min` : "",
          m.exam_date || "",
          m.has_solution ? "Soluzioni OK" : "",
        ]
          .filter(Boolean)
          .join(" · ");
        return `
          <div class="exam-a2-mat-row ${isActive ? "active" : ""}" data-select-mat="${escapeHtml(m.id)}">
            <div class="exam-a2-mat-top">
              <span class="exam-a2-status-dot ${dotCls}" aria-hidden="true"></span>
              <strong class="exam-a2-mat-title" title="${escapeHtml(m.title)}">${escapeHtml(m.title)}</strong>
              <span class="exam-a2-mat-actions">
                <button type="button" class="exam-a2-icon-btn btn-mat-edit" data-id="${escapeHtml(m.id)}" title="Modifica metadati">✎</button>
                <button type="button" class="exam-a2-icon-btn btn-mat-reextract" data-id="${escapeHtml(m.id)}" title="Riestrai">↻</button>
                <button type="button" class="exam-a2-icon-btn is-danger btn-mat-delete" data-id="${escapeHtml(m.id)}" title="Elimina">✕</button>
              </span>
            </div>
            <div class="exam-a2-mat-bottom">
              <span class="muted small">${escapeHtml(metaBits || m.exam_type)}</span>
              <span class="badge ${m.extraction_status === "ready" ? "badge-success" : m.extraction_status === "failed" ? "badge-danger" : "badge-warning"}">${stTxt}</span>
            </div>
            ${m.extraction_error ? `<div class="small" style="color:var(--danger);margin-top:4px;">${escapeHtml(m.extraction_error)}</div>` : ""}
          </div>`;
      })
      .join("");

    const upTab = examState.archiveUploadTab;
    const uploadFormHtml = examState.archiveUploadFormOpen
      ? `
        <div class="exam-a2-upload-form">
          <div class="row-between wrap">
            <div class="row-gap">
              <button type="button" class="btn btn-xs ${upTab === "files" ? "btn-primary" : "btn-secondary"}" data-uptab="files">PDF / Foto</button>
              <button type="button" class="btn btn-xs ${upTab === "text" ? "btn-primary" : "btn-secondary"}" data-uptab="text">Testo</button>
              <button type="button" class="btn btn-xs ${upTab === "obsidian" ? "btn-primary" : "btn-secondary"}" data-uptab="obsidian">Obsidian</button>
            </div>
            <button type="button" id="btn-a2-close-upload" class="btn btn-ghost btn-xs" title="Chiudi form">✕</button>
          </div>
          <input id="exam-up-title" type="text" class="input input-full input-sm" placeholder="Titolo (es. Appello 12/06/2025)" />
          <div class="row-gap wrap">
            <select id="exam-up-type" class="input input-sm" style="flex:1;min-width:95px;">
              <option value="scritto">Scritto</option>
              <option value="orale">Orale</option>
              <option value="misto">Misto</option>
            </select>
            <input id="exam-up-dur" type="number" min="1" max="600" class="input input-sm" style="width:90px;" placeholder="Min" title="Durata prova (min)" />
          </div>
          <div class="row-gap wrap">
            <input id="exam-up-date" type="date" class="input input-sm" style="flex:1;" title="Data appello" />
            <label class="checkbox-label small">
              <input id="exam-up-hassol" type="checkbox" />
              <span>Soluzioni</span>
            </label>
          </div>
          ${
            upTab === "files"
              ? `<input id="exam-up-files" type="file" multiple accept=".pdf,image/*" class="input input-full input-sm" />
                 <div id="exam-up-files-info" class="muted small">Puoi selezionare anche 5–15 PDF insieme.</div>
                 <div class="row-gap wrap">
                   <label class="checkbox-label small">
                     <input type="radio" name="exam-up-mode" value="separate" ${examState.archiveUploadMode !== "single" ? "checked" : ""} />
                     <span>Esami distinti</span>
                   </label>
                   <label class="checkbox-label small">
                     <input type="radio" name="exam-up-mode" value="single" ${examState.archiveUploadMode === "single" ? "checked" : ""} />
                     <span>Unisci in 1 esame</span>
                   </label>
                 </div>
                 <button type="button" id="btn-exam-upload-files" class="btn btn-primary btn-sm btn-full">Carica ed estrai</button>`
              : upTab === "text"
              ? `<textarea id="exam-up-rawtext" class="input input-full input-sm" rows="4" placeholder="Incolla tracce o domande d'orale..."></textarea>
                 <label class="checkbox-label small">
                   <input id="exam-up-autosplit" type="checkbox" checked />
                   <span>Estrai e mappa alle lezioni</span>
                 </label>
                 <button type="button" id="btn-exam-upload-text" class="btn btn-primary btn-sm btn-full">Salva ed estrai</button>`
              : `<button type="button" id="btn-exam-pick-obs" class="btn btn-secondary btn-sm btn-full">Scegli note Obsidian...</button>
                 <span id="exam-obs-picked-label" class="muted small">${escapeHtml(examState.obsidianSelectedPaths.size > 1 ? `${examState.obsidianSelectedPaths.size} note selezionate` : examState.obsidianRelPath || "Nessuna nota selezionata")}</span>
                 <label class="checkbox-label small">
                   <input id="exam-up-autosplit" type="checkbox" checked />
                   <span>Estrai e mappa alle lezioni</span>
                 </label>
                 <button type="button" id="btn-exam-upload-obs" class="btn btn-primary btn-sm btn-full">Importa ed estrai</button>`
          }
        </div>`
      : "";

    const rangeOpts = lessons
      .map((l) => {
        const pref = l.number_prefix ? `${l.number_prefix} ` : "";
        const sel = Number(examState.rangeEndPos) === Number(l.position) ? "selected" : "";
        return `<option value="${l.position}" ${sel}>Fino a ${escapeHtml(pref + l.title)}</option>`;
      })
      .join("");

    const itemsHtml =
      filteredItems.length === 0
        ? '<div class="card muted small" style="text-align:center;padding:24px;">Nessun esercizio o domanda corrisponde ai filtri attuali.</div>'
        : filteredItems
            .map((it) => {
              const isSel = examState.selectedItemIds.has(it.id);
              return `
                <div class="exam-item-card ${isSel ? "selected" : ""}">
                  <div class="exam-item-head">
                    <label class="checkbox-label" style="align-items:flex-start;">
                      <input type="checkbox" class="exam-item-select-chk" data-id="${escapeHtml(it.id)}" ${isSel ? "checked" : ""} />
                      <div>
                        <strong>${escapeHtml(it.title)}</strong>
                        <div class="row-gap wrap" style="margin-top:4px;">
                          <span class="badge badge-accent">${escapeHtml(it.item_type)}</span>
                          <span class="badge badge-muted">${escapeHtml(it.difficulty || "esame")}</span>
                          ${it.points ? `<span class="badge badge-muted">${escapeHtml(it.points)}</span>` : ""}
                          ${_readinessBadge(it)}
                          ${_renderLessonTags(it.lesson_ids)}
                        </div>
                      </div>
                    </label>
                    <div class="row-gap wrap">
                      <button type="button" class="btn btn-primary btn-xs btn-item-strategy" data-id="${escapeHtml(it.id)}">${it.strategy ? "Aggiorna strategia" : "Strategia ottimale"}</button>
                      <button type="button" class="btn btn-secondary btn-xs btn-item-edit" data-id="${escapeHtml(it.id)}">Modifica</button>
                      <button type="button" class="btn btn-danger-ghost btn-xs btn-item-del" data-id="${escapeHtml(it.id)}">Elimina</button>
                    </div>
                  </div>
                  <div class="exam-item-body markdown-body">${renderMarkdownWithMath(it.prompt_md, folder)}</div>
                  ${_renderStrategyPanelHtml(it.strategy, folder)}
                  ${
                    (it.solution_md || "").trim()
                      ? `<details class="exam-solution-box">
                           <summary style="cursor:pointer;font-weight:600;">Soluzione originale</summary>
                           <div class="markdown-body" style="margin-top:8px;">${renderMarkdownWithMath(it.solution_md, folder)}</div>
                         </details>`
                      : ""
                  }
                </div>`;
            })
            .join("");

    const headTitle = selectedMat
      ? escapeHtml(selectedMat.title)
      : `Tutti gli esercizi (${allItems.length})`;
    const headSub = selectedMat
      ? [
          selectedMat.duration_minutes ? `${selectedMat.duration_minutes} min` : "",
          `${scopedToMat.length} esercizi estratti`,
          selectedMat.has_solution ? "Con soluzioni" : "",
          selectedMat.exam_date || "",
        ]
          .filter(Boolean)
          .join(" · ")
      : `${materials.length} appelli · ${stats.allowed_count || 0}/${stats.total_count || 0} lezioni nel perimetro`;

    const selBarHtml =
      examState.selectedItemIds.size > 0
        ? `<div class="exam-a2-selection-bar">
             <span><strong>${examState.selectedItemIds.size}</strong> ${examState.selectedItemIds.size === 1 ? "esercizio selezionato" : "esercizi selezionati"}</span>
             <div class="row-gap">
               <button type="button" id="btn-a2-clear-sel" class="btn btn-ghost btn-xs">Deseleziona</button>
               <button type="button" id="btn-exam-use-selected" class="btn btn-primary btn-sm">Allenati sui ${examState.selectedItemIds.size} selezionati →</button>
             </div>
           </div>`
        : "";

    return `
      <div class="exam-a2-layout">
        <aside class="exam-a2-left">
          <div class="card exam-a2-upload-card">
            <div id="exam-a2-dropzone" class="exam-a2-dropzone">
              <span class="small"><strong>Trascina PDF, foto o tracce</strong></span>
              <input id="exam-a2-quick-files" type="file" multiple accept=".pdf,image/*" class="hidden" />
              <div class="row-gap wrap" style="justify-content:center;">
                <button type="button" class="btn btn-secondary btn-xs btn-a2-open-up" data-upopen="text">Testo</button>
                <button type="button" class="btn btn-secondary btn-xs btn-a2-open-up" data-upopen="obsidian">Obsidian</button>
                <button type="button" class="btn btn-primary btn-xs btn-a2-open-up" data-upopen="files">+ Carica</button>
              </div>
            </div>
            ${uploadFormHtml}
          </div>

          <div class="card exam-a2-materials-card">
            <div class="exam-a2-mat-header">
              <h3>Appelli &amp; Raccolte</h3>
              <span class="muted small">${materials.length}</span>
            </div>
            <div class="exam-a2-mat-list">
              <div class="exam-a2-mat-row is-all ${!selectedMat ? "active" : ""}" data-select-mat="all">
                <div class="exam-a2-mat-top">
                  <strong>Tutti gli esercizi (${allItems.length})</strong>
                  <span class="badge badge-success">${readiness.pronto || 0} Pronti</span>
                </div>
              </div>
              ${materialsListHtml || '<div class="muted small" style="padding:8px 4px;">Nessun appello caricato ancora.</div>'}
            </div>
          </div>
        </aside>

        <div class="exam-a2-right">
          <div class="card exam-a2-head-card">
            <div class="row-between wrap" style="gap:10px;">
              <div>
                <h3 style="margin:0;font-size:15px;">${headTitle}</h3>
                <div class="muted small">${escapeHtml(headSub)}</div>
              </div>
              <div class="row-gap wrap">
                <select id="exam-a2-scope-select" class="input input-sm" title="Perimetro lezioni studiate">
                  <option value="completed" ${sm === "completed" ? "selected" : ""}>Perimetro: Solo completate</option>
                  <option value="completed_and_in_progress" ${sm === "completed_and_in_progress" ? "selected" : ""}>Perimetro: Completate + In corso</option>
                  <option value="range" ${sm === "range" ? "selected" : ""}>Perimetro: Esonero (1…N)</option>
                  <option value="manual" ${sm === "manual" ? "selected" : ""}>Perimetro: Manuale (${examState.manualLessonIds.size})</option>
                  <option value="all" ${sm === "all" ? "selected" : ""}>Perimetro: Tutto il corso</option>
                </select>
                ${sm === "range" && lessons.length > 0 ? `<select id="exam-range-select" class="input input-sm">${rangeOpts}</select>` : ""}
                <button type="button" id="btn-exam-add-item" class="btn btn-secondary btn-xs">+ Manuale</button>
              </div>
            </div>

            <div class="exam-a2-filters-row">
              <div class="exam-a2-r-pills" role="group" aria-label="Filtro copertura">
                <button type="button" class="exam-a2-rpill ${examState.filterReadiness === "all" ? "active" : ""}" data-rfilter="all">Tutte (${scopedToMat.length})</button>
                <button type="button" class="exam-a2-rpill is-ok ${examState.filterReadiness === "pronto" ? "active" : ""}" data-rfilter="pronto">Pronti (${matReadiness.pronto || 0})</button>
                <button type="button" class="exam-a2-rpill is-warn ${examState.filterReadiness === "parziale" ? "active" : ""}" data-rfilter="parziale">Parziali (${matReadiness.parziale || 0})</button>
                <button type="button" class="exam-a2-rpill is-obs ${examState.filterReadiness === "futuro" ? "active" : ""}" data-rfilter="futuro">Fuori (${matReadiness.futuro || 0})</button>
              </div>
              <div class="row-gap wrap">
                <select id="exam-filter-type" class="input input-sm">
                  <option value="all" ${examState.filterType === "all" ? "selected" : ""}>Tutti i tipi</option>
                  <option value="scritto" ${examState.filterType === "scritto" ? "selected" : ""}>Solo Scritto</option>
                  <option value="orale" ${examState.filterType === "orale" ? "selected" : ""}>Solo Orale</option>
                </select>
                <input id="exam-archive-search" type="search" class="input input-sm" style="width:190px;" placeholder="Cerca traccia o tema…" value="${escapeHtml(examState.archiveSearchQuery)}" />
              </div>
            </div>
          </div>

          <div class="exam-a2-items-list">
            ${itemsHtml}
          </div>

          ${selBarHtml}
        </div>
      </div>
    `;
  }

  function _bindArchiveEvents(container) {
    // A2 Dropzone & Upload drawer toggles
    const dz = document.getElementById("exam-a2-dropzone");
    if (dz) {
      dz.ondragover = (e) => {
        e.preventDefault();
        dz.classList.add("is-dragover");
      };
      dz.ondragleave = () => dz.classList.remove("is-dragover");
      dz.ondrop = (e) => {
        e.preventDefault();
        dz.classList.remove("is-dragover");
        if (e.dataTransfer?.files?.length) _quickUploadFilesFromCockpit(e.dataTransfer.files);
      };
    }

    container.querySelectorAll(".btn-a2-open-up").forEach((b) => {
      b.onclick = () => {
        const nextTab = b.dataset.upopen;
        if (examState.archiveUploadFormOpen && examState.archiveUploadTab === nextTab) {
          examState.archiveUploadFormOpen = false;
        } else {
          examState.archiveUploadTab = nextTab;
          examState.archiveUploadFormOpen = true;
        }
        renderWorkspace();
      };
    });
    const closeUpBtn = document.getElementById("btn-a2-close-upload");
    if (closeUpBtn) {
      closeUpBtn.onclick = () => {
        examState.archiveUploadFormOpen = false;
        renderWorkspace();
      };
    }

    // Master-detail material selection
    container.querySelectorAll("[data-select-mat]").forEach((row) => {
      row.onclick = () => {
        examState.archiveSelectedMaterialId = row.dataset.selectMat;
        renderWorkspace();
      };
    });

    // Inline scope switcher
    const a2Scope = document.getElementById("exam-a2-scope-select");
    if (a2Scope) {
      a2Scope.onchange = async () => {
        const next = a2Scope.value;
        if (next === "manual") {
          _openManualScopeModal();
          return;
        }
        examState.scopeMode = next;
        if (next === "range" && examState.rangeEndPos == null) {
          const lessons = examState.overview?.lessons || [];
          const lastDone = [...lessons].reverse().find((l) => l.status === "completata" || l.status === "in_corso");
          examState.rangeEndPos = lastDone ? lastDone.position : lessons[lessons.length - 1]?.position || 1;
        }
        await refreshOverview();
      };
    }

    // Readiness filter pills
    container.querySelectorAll("[data-rfilter]").forEach((b) => {
      b.onclick = () => {
        examState.filterReadiness = b.dataset.rfilter;
        renderWorkspace();
      };
    });

    // Search input (preserve focus)
    const searchIn = document.getElementById("exam-archive-search");
    if (searchIn) {
      searchIn.oninput = () => {
        examState.archiveSearchQuery = searchIn.value;
        const pos = searchIn.selectionStart;
        renderWorkspace();
        const ref = document.getElementById("exam-archive-search");
        if (ref) {
          ref.focus();
          try {
            ref.setSelectionRange(pos, pos);
          } catch {}
        }
      };
    }

    const clearSelBtn = document.getElementById("btn-a2-clear-sel");
    if (clearSelBtn) {
      clearSelBtn.onclick = () => {
        examState.selectedItemIds.clear();
        renderWorkspace();
      };
    }

    container.querySelectorAll("[data-uptab]").forEach((b) => {
      b.onclick = () => {
        examState.archiveUploadTab = b.dataset.uptab;
        renderWorkspace();
      };
    });

    container.querySelectorAll('input[name="exam-up-mode"]').forEach((r) => {
      r.onchange = () => {
        examState.archiveUploadMode = r.value;
      };
    });
    const filesInput = document.getElementById("exam-up-files");
    if (filesInput) {
      filesInput.onchange = () => {
        const info = document.getElementById("exam-up-files-info");
        if (!info) return;
        const n = filesInput.files?.length || 0;
        info.textContent =
          n === 0
            ? "Puoi selezionare anche 5–15 PDF insieme: verranno accodati automaticamente."
            : n === 1
            ? `1 file selezionato: ${filesInput.files[0].name}`
            : `${n} file selezionati — verranno elaborati in coda (max 2 in parallelo).`;
      };
    }

    const uploadFilesBtn = document.getElementById("btn-exam-upload-files");
    if (uploadFilesBtn) {
      uploadFilesBtn.onclick = async () => {
        const filesIn = document.getElementById("exam-up-files");
        if (!filesIn?.files?.length) {
          toast("Seleziona almeno un PDF o un'immagine.", "err");
          return;
        }
        const fd = new FormData();
        for (const f of filesIn.files) fd.append("files", f);
        fd.append("title", document.getElementById("exam-up-title").value.trim());
        fd.append("exam_type", document.getElementById("exam-up-type").value);
        fd.append("exam_date", document.getElementById("exam-up-date").value);
        fd.append("duration_minutes", document.getElementById("exam-up-dur").value.trim());
        fd.append("upload_mode", examState.archiveUploadMode || "separate");
        fd.append("has_solution", document.getElementById("exam-up-hassol").checked ? "true" : "false");
        fd.append("model", getSavedModel("vision_model"));
        setButtonLoading(uploadFilesBtn, true, "Caricamento...");
        try {
          const res = await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/materials/upload`, {
            method: "POST",
            body: fd,
          });
          const cnt = res.count || 1;
          toast(cnt > 1 ? `${cnt} appelli caricati e accodati per l'estrazione!` : "Materiale caricato! Estrazione Vision avviata in background.");
          await refreshOverview();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(uploadFilesBtn, false);
        }
      };
    }

    const uploadTextBtn = document.getElementById("btn-exam-upload-text");
    if (uploadTextBtn) {
      uploadTextBtn.onclick = async () => {
        const rawText = document.getElementById("exam-up-rawtext").value.trim();
        const title = document.getElementById("exam-up-title").value.trim() || "Appunti d'esame";
        const rawDur = Number(document.getElementById("exam-up-dur").value);
        if (!rawText) {
          toast("Incolla il testo del materiale d'esame.", "err");
          return;
        }
        setButtonLoading(uploadTextBtn, true, "Salvataggio...");
        try {
          await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/materials/text`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              title,
              exam_type: document.getElementById("exam-up-type").value,
              exam_date: document.getElementById("exam-up-date").value,
              duration_minutes: Number.isFinite(rawDur) && rawDur > 0 ? Math.round(rawDur) : null,
              has_solution: document.getElementById("exam-up-hassol").checked,
              source_type: "text",
              raw_text: rawText,
              auto_split: document.getElementById("exam-up-autosplit").checked,
              model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
            }),
          });
          toast("Materiale salvato!");
          await refreshOverview();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(uploadTextBtn, false);
        }
      };
    }

    const pickObsBtn = document.getElementById("btn-exam-pick-obs");
    if (pickObsBtn) pickObsBtn.onclick = _openExamObsidianPicker;

    const uploadObsBtn = document.getElementById("btn-exam-upload-obs");
    if (uploadObsBtn) {
      uploadObsBtn.onclick = async () => {
        const paths = Array.from(examState.obsidianSelectedPaths);
        if (paths.length === 0 && examState.obsidianRelPath) paths.push(examState.obsidianRelPath);
        if (paths.length === 0) {
          toast("Seleziona prima almeno una nota Obsidian.", "err");
          return;
        }
        const rawDur = Number(document.getElementById("exam-up-dur").value);
        const durVal = Number.isFinite(rawDur) && rawDur > 0 ? Math.round(rawDur) : null;
        setButtonLoading(uploadObsBtn, true, "Importazione...");
        try {
          if (paths.length > 1) {
            const res = await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/materials/obsidian-bulk`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                rel_paths: paths,
                exam_type: document.getElementById("exam-up-type").value,
                duration_minutes: durVal,
                has_solution: document.getElementById("exam-up-hassol").checked,
                auto_split: document.getElementById("exam-up-autosplit").checked,
                model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
              }),
            });
            toast(`${res.count || paths.length} note d'esame importate!`);
          } else {
            const title = document.getElementById("exam-up-title").value.trim() || paths[0].split("/").pop();
            await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/materials/text`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                title,
                exam_type: document.getElementById("exam-up-type").value,
                exam_date: document.getElementById("exam-up-date").value,
                duration_minutes: durVal,
                has_solution: document.getElementById("exam-up-hassol").checked,
                source_type: "obsidian_note",
                obsidian_rel_path: paths[0],
                auto_split: document.getElementById("exam-up-autosplit").checked,
                model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
              }),
            });
            toast("Nota d'esame importata!");
          }
          examState.obsidianSelectedPaths.clear();
          examState.obsidianRelPath = "";
          await refreshOverview();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(uploadObsBtn, false);
        }
      };
    }

    container.querySelectorAll(".btn-mat-edit").forEach((b) => {
      b.onclick = (e) => {
        e.stopPropagation();
        const mat = (examState.overview?.materials || []).find((x) => x.id === b.dataset.id);
        if (mat) _openEditMaterialModal(mat);
      };
    });

    container.querySelectorAll(".btn-mat-reextract").forEach((b) => {
      b.onclick = async (e) => {
        e.stopPropagation();
        try {
          await api(`/api/exam/materials/${encodeURIComponent(b.dataset.id)}/reextract`, { method: "POST" });
          toast("Riestrazione avviata");
          await refreshOverview();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    container.querySelectorAll(".btn-mat-delete").forEach((b) => {
      b.onclick = async (e) => {
        e.stopPropagation();
        try {
          await api(`/api/exam/materials/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
          if (examState.archiveSelectedMaterialId === b.dataset.id) {
            examState.archiveSelectedMaterialId = "all";
          }
          toast("Materiale rimosso");
          await refreshOverview();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    const ft = document.getElementById("exam-filter-type");
    if (ft) {
      ft.onchange = () => {
        examState.filterType = ft.value;
        renderWorkspace();
      };
    }
    const fr = document.getElementById("exam-filter-readiness");
    if (fr) {
      fr.onchange = () => {
        examState.filterReadiness = fr.value;
        renderWorkspace();
      };
    }
    const addBtn = document.getElementById("btn-exam-add-item");
    if (addBtn) addBtn.onclick = () => _openEditBankItemModal(null);

    const useSelBtn = document.getElementById("btn-exam-use-selected");
    if (useSelBtn) {
      useSelBtn.onclick = () => {
        examState.genSourceMode = "selected";
        examState.subview = "generator";
        renderWorkspace();
      };
    }

    container.querySelectorAll(".exam-item-select-chk").forEach((chk) => {
      chk.onchange = () => {
        if (chk.checked) examState.selectedItemIds.add(chk.dataset.id);
        else examState.selectedItemIds.delete(chk.dataset.id);
        renderWorkspace();
      };
    });

    container.querySelectorAll(".btn-item-strategy").forEach((b) => {
      b.onclick = () => {
        const it = (examState.overview?.items || []).find((x) => x.id === b.dataset.id);
        if (!it) return;
        _openStrategyRequestModal({
          title: `Strategia ottimale — ${it.title}`,
          initialMinutes: it.strategy?.meta?.target_minutes || "",
          initialPrefs: it.strategy?.meta?.strategy_prefs || null,
          initialNotes: it.strategy?.meta?.custom_notes || "",
          onSubmit: async (req) => {
            await api(`/api/exam/items/${encodeURIComponent(it.id)}/strategy`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                scope_mode: examState.scopeMode,
                range_end_position: examState.scopeMode === "range" ? examState.rangeEndPos : null,
                manual_lesson_ids: examState.scopeMode === "manual" ? Array.from(examState.manualLessonIds) : [],
                target_minutes: req.target_minutes,
                strategy_prefs: req.strategy_prefs,
                custom_notes: req.custom_notes,
                model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
              }),
            });
            await refreshOverview();
            toast("Strategia ottimale salvata sull'esercizio!");
          },
        });
      };
    });

    container.querySelectorAll(".btn-item-edit").forEach((b) => {
      b.onclick = () => {
        const it = (examState.overview?.items || []).find((x) => x.id === b.dataset.id);
        if (it) _openEditBankItemModal(it);
      };
    });

    container.querySelectorAll(".btn-item-del").forEach((b) => {
      b.onclick = async () => {
        try {
          await api(`/api/exam/items/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
          examState.selectedItemIds.delete(b.dataset.id);
          toast("Esercizio eliminato");
          await refreshOverview();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });
  }

  function _initTimerForSession(sess) {
    _stopTimer();
    if (!sess?.timer_minutes) {
      examState.timer = { sessionId: null, remainingSec: 0, running: false, intervalId: null };
      return;
    }
    examState.timer = {
      sessionId: sess.id,
      remainingSec: Number(sess.timer_minutes) * 60,
      running: false,
      intervalId: null,
    };
  }

  async function _openSession(sessionId) {
    try {
      const res = await api(`/api/exam/sessions/${encodeURIComponent(sessionId)}`);
      examState.activeSession = res.session;
      examState.activeMessages = res.messages || [];
      examState.revealedHints = new Map();
      if (res.session?.timer_minutes && examState.timer.sessionId !== res.session.id) {
        _initTimerForSession(res.session);
      }
      if (res.session?.status === "generating") {
        _ensureSessionWatcher(res.session);
      } else if (res.session?.status === "in_corso") {
        _ensureSolutionsWatcher(res.session);
      }
      renderWorkspace();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function _sendExamDoubt(lessonId, topic, detail) {
    const sess = examState.activeSession;
    if (!sess) return;
    let targetLid = lessonId;
    if (!targetLid) {
      const lessons = examState.overview?.lessons || [];
      targetLid = lessons[0]?.id;
    }
    if (!targetLid) {
      toast("Nessuna lezione disponibile per salvare il dubbio.", "err");
      return;
    }
    try {
      await api(`/api/exam/sessions/${encodeURIComponent(sess.id)}/send-doubt`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lesson_id: targetLid, topic, detail }),
      });
      const lbl = _lessonLabelById(targetLid) || "lezione";
      toast(`Punto critico salvato in "${lbl}"`);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function _renderMiniCheatsheetHtml(folder) {
    const cs = examState.overview?.exam_profile?.cheatsheet || null;
    if (!cs || (!(cs.sections || []).length && !(cs.margin_notes || []).length)) {
      return `
        <div class="exam-s-mini-empty">
          <p class="small">Nessuna Cheatsheet ancora creata per questo corso.</p>
          <button type="button" id="btn-sess-goto-cs" class="btn btn-primary btn-xs">✦ Crea Cheatsheet Barebones →</button>
        </div>
      `;
    }
    const sections = cs.sections || [];
    const notes = cs.margin_notes || [];
    const secHtml = sections
      .map((sec, idx) => {
        const rowsHtml = (sec.rows || []).length
          ? `<table class="exam-c2-table exam-s-mini-table">
               <tbody>
                 ${(sec.rows || [])
                   .map(
                     (r) => `<tr class="${r.warning_highlight ? "is-warn" : ""}">
                       <td class="exam-c2-td-lbl">${_renderInlineMdMath(r.label || "", folder)}</td>
                       <td class="exam-c2-td-form">${_renderInlineMdMath(r.formula_md || "", folder)}</td>
                     </tr>`
                   )
                   .join("")}
               </tbody>
             </table>`
          : "";
        const formulasHtml = sec.formulas_md
          ? `<div class="exam-c2-formulas exam-s-mini-formulas markdown-body">${renderMarkdownWithMath(sec.formulas_md, folder)}</div>`
          : "";
        const svgHtml = sec.svg_diagram
          ? `<figure class="exam-c2-svg-box exam-s-mini-svg">${sec.svg_diagram}</figure>`
          : "";
        const ruleHtml = sec.rule_md
          ? `<div class="exam-c2-rule exam-s-mini-rule"><strong>Regola:</strong> ${_renderInlineMdMath(sec.rule_md, folder)}</div>`
          : "";
        return `
          <div class="exam-s-mini-sec">
            <h5>${idx + 1}. ${_renderInlineMdMath(sec.title || `Sezione ${idx + 1}`, folder)}</h5>
            ${rowsHtml}
            ${formulasHtml}
            ${svgHtml}
            ${ruleHtml}
          </div>
        `;
      })
      .join("");

    const notesHtml = notes
      .map((n) => {
        const isWarn = n.kind === "warning";
        const headTitle = n.title || (isWarn ? "ATTENZIONE!!!" : n.kind === "unit" ? "Unità" : n.kind === "sign" ? "Segni" : "Nota");
        return `
          <div class="exam-c2-margin-card ${isWarn ? "is-warning" : ""} exam-s-mini-note">
            <div class="exam-c2-mc-head"><strong>${_renderInlineMdMath(headTitle, folder)}</strong></div>
            ${n.body_md ? `<div class="exam-c2-mc-body">${renderMarkdownWithMath(n.body_md, folder)}</div>` : ""}
          </div>`;
      })
      .join("");

    return `
      <div class="exam-s-mini-paper">
        <div class="exam-s-mini-paper-head">
          <strong>${escapeHtml(cs.title || "Formulario Rapido")}</strong>
          <span>${cs?.meta?.full_course || cs?.meta?.scope_mode === "all" ? "CARTA A4 · COMPLETO" : "CARTA A4"}</span>
        </div>
        ${secHtml}
        ${notesHtml ? `<div class="exam-s-mini-notes">${notesHtml}</div>` : ""}
      </div>
    `;
  }

  function _renderSessionsHtml() {
    const ov = examState.overview || {};
    const sessions = ov.sessions || [];
    const sess = examState.activeSession;
    const folder = examState.course?.obsidian_folder || "";
    const leftCollapsed = Boolean(examState.sessionsHistoryCollapsed);
    const rightOpen = Boolean(examState.sessionsAssistantOpen);
    const aTab = examState.sessionsAssistantTab === "qa" ? "qa" : "cheatsheet";

    const historyHtml =
      sessions.length === 0
        ? '<div class="muted small" style="padding:8px 4px;">Nessuna sessione salvata.</div>'
        : sessions
            .map((s) => {
              const active = sess && sess.id === s.id;
              const scoreLbl =
                s.evaluation?.score_30 !== undefined ? `${s.evaluation.score_30}/30` : "";
              const statusTxt =
                s.status === "generating"
                  ? "Generazione…"
                  : s.status === "failed"
                  ? "Errore"
                  : s.status === "completata"
                  ? scoreLbl || "Completata"
                  : `In corso · ${s.exercise_count || 0} es.`;
              return `
                <div class="exam-s-hist-row ${active ? "active" : ""}" data-sess-id="${escapeHtml(s.id)}">
                  <div class="exam-sess-open" data-id="${escapeHtml(s.id)}" style="flex:1;min-width:0;">
                    <strong class="exam-s-hist-title" title="${escapeHtml(s.title)}">${escapeHtml(s.title)}</strong>
                    <div class="exam-s-hist-meta">
                      <span class="${s.status === "completata" ? "is-ok" : s.status === "failed" ? "is-err" : "is-warn"}">${escapeHtml(statusTxt)}</span>
                      ${s.obsidian_rel_path ? '<span class="is-obs">· Obsidian</span>' : ""}
                    </div>
                  </div>
                  <button type="button" class="exam-a2-icon-btn is-danger btn-sess-del" data-id="${escapeHtml(s.id)}" title="Elimina sessione">✕</button>
                </div>`;
            })
            .join("");

    let runnerHtml = `
      <div class="card exam-s-empty-card">
        <h3>Nessuna sessione aperta</h3>
        <p class="muted small">Seleziona una sessione dallo storico a sinistra oppure avvia una nuova prova dal Cockpit.</p>
        <button type="button" id="btn-sess-empty-new" class="btn btn-primary btn-sm">+ Nuova simulazione</button>
      </div>`;

    let isWrittenReady = false;
    let exCount = 0;

    if (sess) {
      const isReady = sess.status !== "generating" && sess.status !== "failed";
      isWrittenReady = isReady && (sess.mode === "written_single" || sess.mode === "written_mock");
      exCount = isWrittenReady ? (sess.exercises || []).length : 0;
      if (exCount > 0 && (examState.sessionsQaExIdx < 0 || examState.sessionsQaExIdx >= exCount)) {
        examState.sessionsQaExIdx = 0;
      }

      const showTimer = isWrittenReady && sess.timer_minutes;
      const timerWidget = showTimer
        ? `<div class="exam-timer-pill">
             <span>⏱ <span id="exam-timer-display">${_formatTimer(examState.timer.sessionId === sess.id ? examState.timer.remainingSec : sess.timer_minutes * 60)}</span></span>
             <button type="button" id="btn-exam-timer-toggle" class="btn btn-ghost btn-xs">${examState.timer.running ? "Pausa" : "Avvia"}</button>
             <button type="button" id="btn-exam-timer-reset" class="btn btn-ghost btn-xs">Reset</button>
           </div>`
        : "";

      const exJumpPills =
        isWrittenReady && exCount > 1
          ? `<div class="exam-s-ex-jumps">
               ${(sess.exercises || [])
                 .map(
                   (_, i) =>
                     `<button type="button" class="exam-s-ex-jump ${examState.sessionsQaExIdx === i ? "active" : ""}" data-jump-ex="${i}">Es. ${i + 1}</button>`
                 )
                 .join("")}
             </div>`
          : "";

      const headerHtml = `
        <div class="exam-s-runner-bar">
          <div class="exam-s-rb-left">
            <h2 class="exam-s-rb-title" title="${escapeHtml(sess.title)}">${escapeHtml(sess.title)}</h2>
            <span class="badge badge-accent">${escapeHtml(_modeLabel(sess.mode))}</span>
            ${sess.obsidian_rel_path ? `<span class="badge badge-obsidian" title="${escapeHtml(sess.obsidian_rel_path)}">Obsidian</span>` : ""}
            ${exJumpPills}
          </div>
          <div class="exam-s-rb-right">
            ${timerWidget}
            <button type="button" id="btn-sess-toggle-right" class="btn btn-secondary btn-xs ${rightOpen ? "is-active" : ""}" title="Mostra/nascondi Assistente Prova e Cheatsheet">✦ Cheatsheet</button>
            ${isReady ? '<button type="button" id="btn-exam-export-obs" class="btn btn-obsidian btn-xs">↗ Esporta su Obsidian</button>' : ""}
          </div>
        </div>
      `;

      if (sess.status === "generating") {
        const p = sess.generation_progress;
        runnerHtml = `
          ${headerHtml}
          <div class="card exam-gen-progress-card">
            <div class="row-between wrap">
              <div class="row-gap">
                <span class="spinner"></span>
                <strong id="exam-gen-live-phase">${escapeHtml(p ? _formatPhaseLabel(p.phase) : "Generazione in corso in background...")}</strong>
              </div>
              <button type="button" id="btn-exam-gen-cancel" class="btn btn-danger-ghost btn-sm">Annulla generazione</button>
            </div>
            <div id="exam-gen-live-metrics" class="small muted">${escapeHtml(_formatProgressMetrics(sess))}</div>
            <div class="muted small">Puoi cambiare scheda o ricaricare la pagina: la generazione prosegue sul server e verrà salvata nello storico.</div>
          </div>
        `;
      } else if (sess.status === "failed") {
        runnerHtml = `
          ${headerHtml}
          <div class="card exam-error-banner">
            <strong>Generazione non riuscita</strong>
            <div class="small">${escapeHtml(sess.generation_error || "Errore sconosciuto durante la generazione.")}</div>
            <div class="muted small">Puoi tornare al Cockpit per modificare i parametri o scegliere un modello più rapido, oppure rimuovere questo tentativo fallito.</div>
            <div class="row-gap wrap" style="margin-top:6px;">
              <button type="button" id="btn-exam-failed-retry" class="btn btn-primary btn-sm">Riprova subito</button>
              <button type="button" id="btn-exam-failed-back" class="btn btn-secondary btn-sm">Modifica nel Cockpit</button>
              <button type="button" id="btn-exam-failed-delete" class="btn btn-danger-ghost btn-sm">Elimina tentativo</button>
            </div>
          </div>
        `;
      } else if (sess.mode === "written_single" || sess.mode === "written_mock") {
        const exCards = (sess.exercises || [])
          .map((ex, idx) => {
            const revealed = examState.revealedHints.get(idx) || 0;
            const hints = ex.hints || [];
            const hintsHtml = hints
              .slice(0, revealed)
              .map((h, hIdx) => `<div class="exam-hint-item"><strong>Hint ${hIdx + 1}:</strong> ${renderMarkdownWithMath(h, folder)}</div>`)
              .join("");

            const atts = (ex.answer_attachments || [])
              .map((u) => `<a href="${escapeHtml(u)}" target="_blank"><img src="${escapeHtml(u)}" alt="Svolgimento" /></a>`)
              .join("");

            const grading = ex.grading;
            const gradingHtml = grading
              ? `<div class="exam-grading-box">
                   <div class="row-between wrap">
                     <strong>Correzione AI: ${escapeHtml(String(grading.score))}/${escapeHtml(String(grading.max_score))}</strong>
                     <span class="badge ${grading.verdict === "corretto" ? "badge-success" : grading.verdict === "parziale" ? "badge-warning" : "badge-danger"}">${escapeHtml(grading.verdict)}</span>
                   </div>
                   <div class="small">${_renderInlineMdMath(grading.summary || "", folder)}</div>
                   <div class="markdown-body">${renderMarkdownWithMath(grading.feedback_md || "", folder)}</div>
                   ${
                     Array.isArray(grading.errors) && grading.errors.length > 0
                       ? `<div style="display:flex;flex-direction:column;gap:6px;">
                            <strong class="small">Lacune / Errori individuati:</strong>
                            ${grading.errors
                              .map(
                                (er, eIdx) => `
                                <div class="exam-error-row">
                                  <div class="small">
                                    <strong>${_renderInlineMdMath(er.topic || "Errore", folder)}</strong>: ${_renderInlineMdMath(er.detail || "", folder)}
                                    ${_lessonLabelById(er.lesson_id) ? `<span class="badge badge-muted">${escapeHtml(_lessonLabelById(er.lesson_id))}</span>` : ""}
                                  </div>
                                  <div class="row-gap wrap">
                                    <button type="button" class="btn btn-secondary btn-xs btn-ex-send-doubt" data-ex="${idx}" data-err="${eIdx}">+ Dubbio Lezione</button>
                                    <button type="button" class="btn btn-obsidian btn-xs btn-ex-send-cs" data-ex="${idx}" data-err="${eIdx}">+ Salva in Cheatsheet</button>
                                  </div>
                                </div>`
                              )
                              .join("")}
                          </div>`
                       : ""
                   }
                 </div>`
              : "";

            const exMsgs = (examState.activeMessages || []).filter((m) => Number(m.exercise_index) === idx);
            const qaMsgsHtml = exMsgs
              .map(
                (m) => `
                <div class="chat-msg ${m.role}">
                  <div class="chat-msg-top"><strong>${m.role === "user" ? "Tu" : "Docente"}</strong></div>
                  <div class="markdown-body">${renderMarkdownWithMath(m.content, folder)}</div>
                </div>`
              )
              .join("");

            return `
              <div id="exam-ex-card-${idx}" class="card exam-ex-card" data-ex-idx="${idx}">
                <div class="row-between wrap">
                  <div>
                    <h3 style="margin:0;">${_renderInlineMdMath(_formatItemHeading("Esercizio", idx, ex.title), folder)}</h3>
                    <div class="row-gap wrap" style="margin-top:4px;">
                      ${ex.points ? `<span class="badge badge-accent">${escapeHtml(ex.points)}</span>` : ""}
                      ${ex.estimated_minutes ? `<span class="badge badge-muted">⏱ ~${escapeHtml(String(ex.estimated_minutes))} min</span>` : ""}
                      ${_renderLessonTags(ex.lesson_ids)}
                    </div>
                  </div>
                  <div class="row-gap wrap">
                    <button type="button" class="btn btn-primary btn-xs btn-ex-strategy" data-ex="${idx}">${ex.strategy ? "Aggiorna strategia" : "Strategia ottimale"}</button>
                    <button type="button" class="btn btn-ghost btn-xs btn-ex-rate ${ex.self_rating === "ok" ? "btn-primary" : ""}" data-ex="${idx}" data-rate="ok">Fatto bene</button>
                    <button type="button" class="btn btn-ghost btn-xs btn-ex-rate ${ex.self_rating === "parziale" ? "btn-primary" : ""}" data-ex="${idx}" data-rate="parziale">Parziale</button>
                    <button type="button" class="btn btn-ghost btn-xs btn-ex-rate ${ex.self_rating === "rivedere" ? "btn-primary" : ""}" data-ex="${idx}" data-rate="rivedere">Da rivedere</button>
                  </div>
                </div>

                <div class="markdown-body">${renderMarkdownWithMath(ex.statement_md || "", folder)}</div>

                ${_renderStrategyPanelHtml(ex.strategy, folder, "", true)}

                ${
                  hints.length > 0
                    ? `<div class="exam-hints-box">
                         <div>
                           <button type="button" class="btn btn-secondary btn-xs btn-ex-hint" data-ex="${idx}" ${revealed >= hints.length ? "disabled" : ""}>
                             ${revealed < hints.length ? `Mostra Hint ${revealed + 1}/${hints.length}` : "Tutti gli hint mostrati"}
                           </button>
                         </div>
                         ${hintsHtml}
                       </div>`
                    : ""
                }

                <div id="exam-ex-sol-wrap-${idx}">${_renderExerciseSolutionHtml(ex, idx)}</div>

                <div class="subform">
                  <div class="subform-title">Il tuo svolgimento (testo/LaTeX e/o foto foglio manoscritto)</div>
                  <textarea id="exam-ex-ans-${idx}" class="input input-full" rows="4" placeholder="Scrivi i passaggi principali o carica sotto le foto del tuo svolgimento su carta...">${escapeHtml(ex.user_answer_md || "")}</textarea>
                  ${atts ? `<div class="exam-thumb-row">${atts}</div>` : ""}
                  <div class="row-gap wrap">
                    <input id="exam-ex-files-${idx}" type="file" multiple accept="image/*" class="input input-sm" style="flex:1;min-width:170px;" />
                    <button type="button" class="btn btn-secondary btn-sm btn-ex-save-draft" data-ex="${idx}">Salva bozza</button>
                    <button type="button" class="btn btn-primary btn-sm btn-ex-grade" data-ex="${idx}">Correggi con AI</button>
                  </div>
                </div>

                ${gradingHtml}

                <div class="exam-qa-box">
                  <strong class="small">Chiedi chiarimenti su questo esercizio</strong>
                  <div id="exam-ex-qa-list-${idx}" style="display:flex;flex-direction:column;gap:8px;">${qaMsgsHtml}</div>
                  <div class="row-gap">
                    <input id="exam-ex-qa-in-${idx}" type="text" class="input input-full input-sm" placeholder="Chiedi un passaggio della soluzione o della correzione..." />
                    <button type="button" class="btn btn-secondary btn-sm btn-ex-qa-send" data-ex="${idx}">Chiedi</button>
                  </div>
                </div>
              </div>`;
          })
          .join("");
        runnerHtml = `${headerHtml}${exCards}`;
      } else if (sess.mode === "oral_cards") {
        const cardsHtml = (sess.exercises || [])
          .map((card, idx) => {
            const firstLid = (card.lesson_ids || [])[0] || "";
            return `
              <div class="card exam-ex-card">
                <div class="row-between wrap">
                  <div>
                    <h3 style="margin:0;">${_renderInlineMdMath(_formatItemHeading("Domanda", idx, card.title), folder)}</h3>
                    <div class="row-gap wrap" style="margin-top:4px;">${_renderLessonTags(card.lesson_ids)}</div>
                  </div>
                  <div class="row-gap wrap">
                    <button type="button" class="btn btn-ghost btn-xs btn-ex-rate ${card.self_rating === "ok" ? "btn-primary" : ""}" data-ex="${idx}" data-rate="ok">So bene</button>
                    <button type="button" class="btn btn-ghost btn-xs btn-ex-rate ${card.self_rating === "incerto" ? "btn-primary" : ""}" data-ex="${idx}" data-rate="incerto">Incerto</button>
                    <button type="button" class="btn btn-ghost btn-xs btn-ex-rate ${card.self_rating === "rivedere" ? "btn-primary" : ""}" data-ex="${idx}" data-rate="rivedere">Non so</button>
                    <button type="button" class="btn btn-secondary btn-xs btn-card-doubt" data-ex="${idx}" data-lid="${escapeHtml(firstLid)}">+ Salva dubbio</button>
                  </div>
                </div>
                <div class="markdown-body">${renderMarkdownWithMath(card.question_md || "", folder)}</div>
                <details class="exam-solution-box">
                  <summary style="cursor:pointer;font-weight:600;">Punti chiave &amp; Trappole d'esame</summary>
                  <div style="margin-top:8px;">
                    <strong class="small">Punti chiave:</strong>
                    <ul>${(card.key_points || []).map((k) => `<li>${_renderInlineMdMath(k, folder)}</li>`).join("")}</ul>
                    <strong class="small">Trappole comuni:</strong>
                    <ul>${(card.common_traps || []).map((t) => `<li>${_renderInlineMdMath(t, folder)}</li>`).join("")}</ul>
                  </div>
                </details>
                <details class="exam-solution-box">
                  <summary style="cursor:pointer;font-weight:600;">Risposta modello completa</summary>
                  <div class="markdown-body" style="margin-top:8px;">${renderMarkdownWithMath(card.model_answer_md || "", folder)}</div>
                </details>
              </div>`;
          })
          .join("");
        runnerHtml = `${headerHtml}${cardsHtml}`;
      } else if (sess.mode === "oral_interview") {
        const msgsHtml = (examState.activeMessages || [])
          .map((m) => {
            const atts = (m.attachments || [])
              .map((u) => `<a href="${escapeHtml(u)}" target="_blank"><img src="${escapeHtml(u)}" alt="Schema orale" /></a>`)
              .join("");
            return `
              <div class="chat-msg ${m.role}">
                <div class="chat-msg-top"><strong>${m.role === "user" ? "Studente" : "Commissione"}</strong></div>
                <div class="markdown-body">${renderMarkdownWithMath(m.content, folder)}</div>
                ${atts ? `<div class="exam-thumb-row" style="margin-top:6px;">${atts}</div>` : ""}
              </div>`;
          })
          .join("");

        const evalObj = sess.evaluation;
        const evalHtml = evalObj
          ? `<div class="card exam-grading-box">
               <div class="row-between wrap">
                 <h3 style="margin:0;">Valutazione Finale: ${escapeHtml(String(evalObj.score_30))}/30</h3>
                 <span class="badge badge-accent">${escapeHtml(evalObj.verdict || "")}</span>
               </div>
               <div>${_renderInlineMdMath(evalObj.summary || "", folder)}</div>
               ${
                 Array.isArray(evalObj.strengths) && evalObj.strengths.length > 0
                   ? `<div><strong class="small">Punti di forza:</strong><ul>${evalObj.strengths.map((s) => `<li>${_renderInlineMdMath(s, folder)}</li>`).join("")}</ul></div>`
                   : ""
               }
               ${
                 Array.isArray(evalObj.gaps) && evalObj.gaps.length > 0
                   ? `<div style="display:flex;flex-direction:column;gap:6px;">
                        <strong class="small">Lacune emerse:</strong>
                        ${evalObj.gaps
                          .map(
                            (g, gIdx) => `
                            <div class="exam-error-row">
                              <div class="small">
                                <strong>${_renderInlineMdMath(g.topic || "", folder)}</strong>: ${_renderInlineMdMath(g.detail || "", folder)}
                                ${_lessonLabelById(g.lesson_id) ? `<span class="badge badge-muted">${escapeHtml(_lessonLabelById(g.lesson_id))}</span>` : ""}
                              </div>
                              <div class="row-gap wrap">
                                <button type="button" class="btn btn-secondary btn-xs btn-oral-gap-doubt" data-gap="${gIdx}">+ Dubbio Lezione</button>
                                <button type="button" class="btn btn-obsidian btn-xs btn-oral-gap-cs" data-gap="${gIdx}">+ Salva in Cheatsheet</button>
                              </div>
                            </div>`
                          )
                          .join("")}
                      </div>`
                   : ""
               }
               <div class="markdown-body">${renderMarkdownWithMath(evalObj.study_plan_md || "", folder)}</div>
             </div>`
          : "";

        runnerHtml = `
          ${headerHtml}
          <div class="card" style="display:flex;flex-direction:column;gap:12px;">
            <div id="exam-oral-chat" class="exam-oral-chat">
              ${msgsHtml}
              ${
                examState.oralStreamingActive
                  ? `<div class="chat-msg assistant" id="exam-oral-stream-msg">
                       <div class="chat-msg-top"><strong>Commissione</strong></div>
                       <div class="markdown-body" id="exam-oral-stream-body">${
                         examState.oralStreamingText
                           ? renderMarkdownWithMath(examState.oralStreamingText, folder)
                           : '<div class="quiz-pending"><span class="spinner"></span> La commissione sta valutando...</div>'
                       }</div>
                     </div>`
                  : ""
              }
            </div>
            <div class="subform">
              <textarea id="exam-oral-input" class="input input-full" rows="3" placeholder="Rispondi alla domanda (testo + LaTeX) oppure allega una foto di un foglio/dimostrazione..."></textarea>
              <div class="row-gap wrap">
                <input id="exam-oral-files" type="file" multiple accept="image/*" class="input input-sm" style="flex:1;min-width:190px;" />
                <button type="button" id="btn-exam-oral-send" class="btn btn-primary btn-sm" ${examState.oralStreamingActive ? "disabled" : ""}>Invia risposta</button>
                <button type="button" id="btn-exam-oral-eval" class="btn btn-success btn-sm" ${examState.oralStreamingActive ? "disabled" : ""}>Concludi e valuta (/30)</button>
              </div>
            </div>
          </div>
          ${evalHtml}
        `;
      }
    }

    // Build right Assistente Prova pane (S2 style)
    let assistantBodyHtml = "";
    if (aTab === "cheatsheet") {
      assistantBodyHtml = `
        <div class="exam-s-assist-scroll">
          ${_renderMiniCheatsheetHtml(folder)}
        </div>
        <div class="exam-s-assist-foot">
          <button type="button" id="btn-sess-add-cs-note" class="btn btn-secondary btn-sm btn-full">+ Nota da questo esercizio</button>
        </div>
      `;
    } else if (isWrittenReady && exCount > 0) {
      const qaIdx = examState.sessionsQaExIdx;
      const qaMsgs = (examState.activeMessages || []).filter((m) => Number(m.exercise_index) === qaIdx);
      const qaListHtml =
        qaMsgs.length === 0
          ? `<div class="muted small" style="padding:10px 4px;">Chiedi chiarimenti su <strong>Esercizio ${qaIdx + 1}</strong> mentre lo svolgi.</div>`
          : qaMsgs
              .map(
                (m) => `<div class="chat-msg ${m.role}">
                  <div class="chat-msg-top"><strong>${m.role === "user" ? "Tu" : "Docente"}</strong></div>
                  <div class="markdown-body">${renderMarkdownWithMath(m.content, folder)}</div>
                </div>`
              )
              .join("");
      const exSelector =
        exCount > 1
          ? `<div class="exam-s-qa-picks">
               ${(sess.exercises || [])
                 .map(
                   (_, i) =>
                     `<button type="button" class="exam-s-ex-jump ${qaIdx === i ? "active" : ""}" data-qa-ex="${i}">Es. ${i + 1}</button>`
                 )
                 .join("")}
             </div>`
          : "";
      assistantBodyHtml = `
        ${exSelector}
        <div id="exam-s-qa-list" class="exam-s-assist-scroll exam-s-qa-msgs">${qaListHtml}</div>
        <div class="exam-s-assist-foot row-gap">
          <input id="exam-s-qa-in" type="text" class="input input-full input-sm" placeholder="Chiedi su Es. ${qaIdx + 1}…" />
          <button type="button" id="btn-sess-qa-send" class="btn btn-primary btn-sm">Invia</button>
        </div>
      `;
    } else {
      assistantBodyHtml = `
        <div class="exam-s-assist-scroll muted small" style="padding:12px;">
          ${sess?.mode === "oral_interview" ? "Usa la chat principale per rispondere alla commissione orale." : "Apri una sessione scritta per usare la Q&A Docente dedicata per esercizio."}
        </div>
      `;
    }

    const layoutCls = [
      "exam-s-layout",
      leftCollapsed ? "is-left-collapsed" : "",
      !rightOpen ? "is-right-collapsed" : "",
    ]
      .filter(Boolean)
      .join(" ");

    return `
      <div class="${layoutCls}">
        <!-- Left Rail: Session History (S1 style) -->
        <aside class="card exam-s-left">
          <div class="exam-s-left-head">
            ${leftCollapsed ? "" : `<h3>Sessioni (${sessions.length})</h3>`}
            <div class="row-gap">
              ${leftCollapsed ? "" : `<button type="button" id="btn-sess-new-from-rail" class="btn btn-ghost btn-xs" title="Nuova simulazione dal Cockpit">+</button>`}
              <button type="button" id="btn-sess-toggle-left" class="exam-a2-icon-btn" title="${leftCollapsed ? "Espandi storico" : "Comprimi storico"}">${leftCollapsed ? "▶" : "◀"}</button>
            </div>
          </div>
          ${leftCollapsed ? "" : `<div class="exam-s-hist-list">${historyHtml}</div>`}
        </aside>

        <!-- Center Stage: Active Runner -->
        <div class="exam-s-center">
          ${runnerHtml}
        </div>

        <!-- Right Pane: Assistente Prova (S2 style) -->
        ${
          rightOpen
            ? `<aside class="card exam-s-right">
                 <div class="exam-s-right-head">
                   <strong>Assistente Prova</strong>
                   <button type="button" id="btn-sess-close-right" class="exam-a2-icon-btn" title="Nascondi pannello">✕</button>
                 </div>
                 <div class="exam-s-right-tabs" role="tablist">
                   <button type="button" class="exam-s-rtab ${aTab === "cheatsheet" ? "active" : ""}" data-atab="cheatsheet" role="tab">Cheatsheet</button>
                   <button type="button" class="exam-s-rtab ${aTab === "qa" ? "active" : ""}" data-atab="qa" role="tab">Q&amp;A Docente</button>
                 </div>
                 ${assistantBodyHtml}
               </aside>`
            : ""
        }
      </div>
    `;
  }

  async function _saveErrorToCheatsheet(topic, detail, sourceLabel) {
    try {
      const res = await api(`/api/courses/${encodeURIComponent(examState.courseId)}/exam/cheatsheet/notes`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          section_id: "",
          kind: "warning",
          title: topic || "ATTENZIONE!!!",
          body_md: detail || "",
          source: "error",
          source_label: sourceLabel || "Da errore",
        }),
      });
      if (res.exam_profile) examState.overview.exam_profile = res.exam_profile;
      toast("Avvertenza salvata nella Cheatsheet!");
      renderWorkspace();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function _bindSessionsEvents(container) {
    // S1 left rail collapse & quick-new
    const toggleLeft = document.getElementById("btn-sess-toggle-left");
    if (toggleLeft) {
      toggleLeft.onclick = () => {
        examState.sessionsHistoryCollapsed = !examState.sessionsHistoryCollapsed;
        renderWorkspace();
      };
    }
    const newFromRail = document.getElementById("btn-sess-new-from-rail");
    if (newFromRail) {
      newFromRail.onclick = () => {
        examState.subview = "generator";
        renderWorkspace();
      };
    }
    const emptyNew = document.getElementById("btn-sess-empty-new");
    if (emptyNew) {
      emptyNew.onclick = () => {
        examState.subview = "generator";
        renderWorkspace();
      };
    }

    // S2 right Assistente Prova pane
    const toggleRight = document.getElementById("btn-sess-toggle-right");
    if (toggleRight) {
      toggleRight.onclick = () => {
        examState.sessionsAssistantOpen = !examState.sessionsAssistantOpen;
        renderWorkspace();
      };
    }
    const closeRight = document.getElementById("btn-sess-close-right");
    if (closeRight) {
      closeRight.onclick = () => {
        examState.sessionsAssistantOpen = false;
        renderWorkspace();
      };
    }
    container.querySelectorAll("[data-atab]").forEach((b) => {
      b.onclick = () => {
        examState.sessionsAssistantTab = b.dataset.atab;
        renderWorkspace();
      };
    });
    const gotoCsBtn = document.getElementById("btn-sess-goto-cs");
    if (gotoCsBtn) {
      gotoCsBtn.onclick = () => {
        examState.subview = "profile";
        renderWorkspace();
      };
    }
    const addCsNoteBtn = document.getElementById("btn-sess-add-cs-note");
    if (addCsNoteBtn) {
      addCsNoteBtn.onclick = () => _openCheatsheetNoteModal("");
    }

    // Exercise jump pills (scroll + sync Q&A index)
    container.querySelectorAll("[data-jump-ex]").forEach((b) => {
      b.onclick = () => {
        const idx = Number(b.dataset.jumpEx);
        examState.sessionsQaExIdx = idx;
        renderWorkspace();
        setTimeout(() => {
          document.getElementById(`exam-ex-card-${idx}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
        }, 40);
      };
    });
    container.querySelectorAll("[data-qa-ex]").forEach((b) => {
      b.onclick = () => {
        examState.sessionsQaExIdx = Number(b.dataset.qaEx);
        renderWorkspace();
      };
    });

    container.querySelectorAll(".exam-s-hist-row").forEach((row) => {
      row.onclick = () => _openSession(row.dataset.sessId);
    });
    container.querySelectorAll(".exam-sess-open").forEach((el) => {
      el.onclick = () => _openSession(el.dataset.id);
    });
    container.querySelectorAll(".btn-sess-del").forEach((b) => {
      b.onclick = async (e) => {
        e.stopPropagation();
        const delId = b.dataset.id;
        try {
          _stopSessionWatcher(delId);
          _stopSolutionsWatcher(delId);
          endJob(`exam-gen:${delId}`);
          await api(`/api/exam/sessions/${encodeURIComponent(delId)}`, { method: "DELETE" });
          if (examState.activeSession?.id === delId) {
            examState.activeSession = null;
            examState.activeMessages = [];
            _stopTimer();
          }
          toast("Sessione eliminata");
          await refreshOverview();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    const sess = examState.activeSession;
    if (!sess) return;

    const cancelGenBtn = document.getElementById("btn-exam-gen-cancel");
    if (cancelGenBtn) {
      cancelGenBtn.onclick = () => {
        cancelGenBtn.disabled = true;
        _cancelGeneratingSession(sess.id);
      };
    }

    const failedRetryBtn = document.getElementById("btn-exam-failed-retry");
    if (failedRetryBtn) {
      failedRetryBtn.onclick = async () => {
        const headerModel = document.getElementById("exam-model-select")?.value || getSavedModel("exam_model") || "";
        setButtonLoading(failedRetryBtn, true, "Riavvio...");
        try {
          const res = await api(`/api/exam/sessions/${encodeURIComponent(sess.id)}/retry`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ async_mode: true, model: headerModel }),
          });
          examState.lastGenerationError = null;
          examState.activeSession = res.session;
          if (res.session?.status === "generating") {
            _ensureSessionWatcher(res.session);
          }
          await refreshOverview({ silent: true });
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
          setButtonLoading(failedRetryBtn, false);
        }
      };
    }

    const failedBackBtn = document.getElementById("btn-exam-failed-back");
    if (failedBackBtn) {
      failedBackBtn.onclick = () => {
        const gp = sess.generation_params || {};
        if (gp.mode || sess.mode) examState.genMode = gp.mode || sess.mode;
        if (gp.difficulty || sess.difficulty) examState.genDifficulty = gp.difficulty || sess.difficulty;
        if (gp.timer_minutes || sess.timer_minutes) examState.genTimerMin = String(gp.timer_minutes || sess.timer_minutes);
        examState.genPrioritizeWeak = gp.prioritize_weak !== undefined ? Boolean(gp.prioritize_weak) : sess.prioritize_weak !== false;
        examState.genAdaptMixed = gp.adapt_mixed !== undefined ? Boolean(gp.adapt_mixed) : sess.adapt_mixed !== false;
        if (typeof gp.instructions === "string") examState.genInstructions = gp.instructions;
        if (gp.num_items) examState.genNumItems = Number(gp.num_items) || examState.genNumItems;
        if (gp.auto_num_items !== undefined) examState.genAutoNumItems = Boolean(gp.auto_num_items);
        if (gp.fast_two_phase !== undefined) examState.genTwoPhase = Boolean(gp.fast_two_phase);
        if (gp.scope_mode) examState.scopeMode = gp.scope_mode;
        if (gp.range_end_position !== undefined && gp.range_end_position !== null) examState.rangeEndPos = gp.range_end_position;
        if (Array.isArray(gp.manual_lesson_ids) && gp.manual_lesson_ids.length > 0) {
          examState.manualLessonIds = new Set(gp.manual_lesson_ids);
        }
        if (Array.isArray(gp.source_item_ids) && gp.source_item_ids.length > 0) {
          examState.selectedItemIds = new Set(gp.source_item_ids);
          examState.genSourceMode = "selected";
        }
        const prefs = Array.isArray(gp.strategy_prefs) && gp.strategy_prefs.length > 0 ? gp.strategy_prefs : sess.strategy_prefs;
        if (Array.isArray(prefs) && prefs.length > 0) {
          examState.genStrategyPrefs = new Set(prefs);
        }
        examState.lastGenerationError = {
          message: sess.generation_error || "Errore durante la generazione.",
          mode: sess.mode,
          model: sess.model || "",
        };
        examState.subview = "generator";
        renderWorkspace();
      };
    }

    const failedDelBtn = document.getElementById("btn-exam-failed-delete");
    if (failedDelBtn) {
      failedDelBtn.onclick = async () => {
        try {
          await api(`/api/exam/sessions/${encodeURIComponent(sess.id)}`, { method: "DELETE" });
          examState.activeSession = null;
          examState.activeMessages = [];
          await refreshOverview();
          toast("Tentativo rimosso");
        } catch (err) {
          toast(err.message, "err");
        }
      };
    }

    if (sess.status === "generating" || sess.status === "failed") return;
    _bindSolutionGenButton(container, sess.id);
    const folder = examState.course?.obsidian_folder || "";

    const toggleTimerBtn = document.getElementById("btn-exam-timer-toggle");
    if (toggleTimerBtn) {
      toggleTimerBtn.onclick = () => {
        if (examState.timer.running) {
          _stopTimer();
        } else {
          if (examState.timer.sessionId !== sess.id) _initTimerForSession(sess);
          examState.timer.running = true;
          examState.timer.intervalId = setInterval(() => {
            if (examState.timer.remainingSec > 0) {
              examState.timer.remainingSec -= 1;
              const disp = document.getElementById("exam-timer-display");
              if (disp) disp.textContent = _formatTimer(examState.timer.remainingSec);
              if (examState.timer.remainingSec === 0) {
                _stopTimer();
                toast("Tempo scaduto per la simulazione!", "err");
              }
            }
          }, 1000);
        }
        toggleTimerBtn.textContent = examState.timer.running ? "Pausa" : "Avvia";
      };
    }

    const resetTimerBtn = document.getElementById("btn-exam-timer-reset");
    if (resetTimerBtn) {
      resetTimerBtn.onclick = () => {
        _initTimerForSession(sess);
        const disp = document.getElementById("exam-timer-display");
        if (disp) disp.textContent = _formatTimer(examState.timer.remainingSec);
        if (toggleTimerBtn) toggleTimerBtn.textContent = "Avvia";
      };
    }

    const exportBtn = document.getElementById("btn-exam-export-obs");
    if (exportBtn) {
      exportBtn.onclick = async () => {
        setButtonLoading(exportBtn, true, "Esportazione...");
        try {
          const res = await api(`/api/exam/sessions/${encodeURIComponent(sess.id)}/export-obsidian`, {
            method: "POST",
          });
          sess.obsidian_rel_path = res.rel_path;
          toast(`Esportato in Obsidian: ${res.rel_path}`);
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(exportBtn, false);
        }
      };
    }

    container.querySelectorAll(".btn-ex-strategy").forEach((b) => {
      b.onclick = () => {
        const idx = Number(b.dataset.ex);
        const ex = (sess.exercises || [])[idx];
        if (!ex) return;
        _openStrategyRequestModal({
          title: `Strategia ottimale — ${_formatItemHeading("Esercizio", idx, ex.title)}`,
          initialMinutes: ex.strategy?.meta?.target_minutes || ex.estimated_minutes || "",
          initialPrefs: ex.strategy?.meta?.strategy_prefs || sess.strategy_prefs || null,
          initialNotes: ex.strategy?.meta?.custom_notes || "",
          onSubmit: async (req) => {
            const res = await api(`/api/exam/sessions/${encodeURIComponent(sess.id)}/exercises/${idx}/strategy`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                target_minutes: req.target_minutes,
                strategy_prefs: req.strategy_prefs,
                custom_notes: req.custom_notes,
                model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
              }),
            });
            examState.activeSession = res.session;
            renderWorkspace();
            toast("Strategia ottimale salvata!");
          },
        });
      };
    });

    container.querySelectorAll(".btn-ex-hint").forEach((b) => {
      b.onclick = () => {
        const idx = Number(b.dataset.ex);
        const cur = examState.revealedHints.get(idx) || 0;
        examState.revealedHints.set(idx, cur + 1);
        renderWorkspace();
      };
    });

    container.querySelectorAll(".btn-ex-rate").forEach((b) => {
      b.onclick = async () => {
        const idx = Number(b.dataset.ex);
        const rate = b.dataset.rate;
        try {
          const res = await api(`/api/exam/sessions/${encodeURIComponent(sess.id)}/exercises/${idx}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ self_rating: rate }),
          });
          examState.activeSession = res.session;
          renderWorkspace();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    container.querySelectorAll(".btn-ex-save-draft").forEach((b) => {
      b.onclick = async () => {
        const idx = Number(b.dataset.ex);
        const ans = document.getElementById(`exam-ex-ans-${idx}`)?.value || "";
        try {
          const res = await api(`/api/exam/sessions/${encodeURIComponent(sess.id)}/exercises/${idx}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ user_answer_md: ans }),
          });
          examState.activeSession = res.session;
          toast("Bozza salvata");
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    container.querySelectorAll(".btn-ex-grade").forEach((b) => {
      b.onclick = async () => {
        const idx = Number(b.dataset.ex);
        const ans = document.getElementById(`exam-ex-ans-${idx}`)?.value || "";
        const filesIn = document.getElementById(`exam-ex-files-${idx}`);
        if (!ans.trim() && !filesIn?.files?.length) {
          toast("Scrivi uno svolgimento o carica una foto del foglio.", "err");
          return;
        }
        const fd = new FormData();
        fd.append("answer_text", ans);
        fd.append("model", document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"));
        if (filesIn?.files) {
          for (const f of filesIn.files) fd.append("files", f);
        }
        const jobKey = `exam-grade:${sess.id}:${idx}`;
        const controller = startJob(jobKey, `Correzione Esercizio ${idx + 1}`);
        setButtonLoading(b, true, "Correzione...");
        try {
          const res = await api(`/api/exam/sessions/${encodeURIComponent(sess.id)}/exercises/${idx}/grade`, {
            method: "POST",
            body: fd,
            signal: controller.signal,
          });
          examState.activeSession.exercises[idx] = res.exercise;
          toast("Correzione completata!");
          renderWorkspace();
        } catch (err) {
          if (err.name !== "AbortError") toast(err.message, "err");
        } finally {
          endJob(jobKey);
          setButtonLoading(b, false);
        }
      };
    });

    container.querySelectorAll(".btn-ex-send-doubt").forEach((b) => {
      b.onclick = async () => {
        const exIdx = Number(b.dataset.ex);
        const errIdx = Number(b.dataset.err);
        const er = sess.exercises?.[exIdx]?.grading?.errors?.[errIdx];
        if (!er) return;
        await _sendExamDoubt(er.lesson_id || sess.exercises?.[exIdx]?.lesson_ids?.[0], er.topic, er.detail);
      };
    });

    container.querySelectorAll(".btn-ex-send-cs").forEach((b) => {
      b.onclick = async () => {
        const exIdx = Number(b.dataset.ex);
        const errIdx = Number(b.dataset.err);
        const er = sess.exercises?.[exIdx]?.grading?.errors?.[errIdx];
        if (!er) return;
        await _saveErrorToCheatsheet(er.topic, er.detail, `Errore Es. #${exIdx + 1}`);
      };
    });

    container.querySelectorAll(".btn-card-doubt").forEach((b) => {
      b.onclick = async () => {
        const idx = Number(b.dataset.ex);
        const card = sess.exercises?.[idx];
        if (!card) return;
        await _sendExamDoubt(b.dataset.lid, card.title || "Domanda orale", card.question_md || "");
      };
    });

    container.querySelectorAll(".btn-oral-gap-doubt").forEach((b) => {
      b.onclick = async () => {
        const gIdx = Number(b.dataset.gap);
        const g = sess.evaluation?.gaps?.[gIdx];
        if (!g) return;
        await _sendExamDoubt(g.lesson_id, g.topic, g.detail);
      };
    });

    container.querySelectorAll(".btn-oral-gap-cs").forEach((b) => {
      b.onclick = async () => {
        const gIdx = Number(b.dataset.gap);
        const g = sess.evaluation?.gaps?.[gIdx];
        if (!g) return;
        await _saveErrorToCheatsheet(g.topic, g.detail, "Lacuna Orale");
      };
    });

    // Right-panel Q&A Docente send button
    const sideQaSend = document.getElementById("btn-sess-qa-send");
    if (sideQaSend) {
      const sendSideQa = async () => {
        const idx = examState.sessionsQaExIdx;
        const input = document.getElementById("exam-s-qa-in");
        const q = (input?.value || "").trim();
        if (!q) return;
        input.value = "";
        const model = document.getElementById("exam-model-select")?.value || getSavedModel("exam_model");
        const listEl = document.getElementById("exam-s-qa-list");
        const userDiv = document.createElement("div");
        userDiv.className = "chat-msg user";
        userDiv.innerHTML = `<div class="chat-msg-top"><strong>Tu</strong></div><div class="markdown-body">${renderMarkdownWithMath(q, folder)}</div>`;
        const asstDiv = document.createElement("div");
        asstDiv.className = "chat-msg assistant";
        asstDiv.innerHTML = '<div class="chat-msg-top"><strong>Docente</strong></div><div class="markdown-body"><div class="quiz-pending"><span class="spinner"></span> Elaborazione...</div></div>';
        if (listEl) {
          listEl.appendChild(userDiv);
          listEl.appendChild(asstDiv);
          listEl.scrollTop = listEl.scrollHeight;
        }
        const asstBody = asstDiv.querySelector(".markdown-body");
        const jobKey = `exam-qa:${sess.id}:${idx}`;
        const controller = startJob(jobKey, "Chiarimento esame...");
        setButtonLoading(sideQaSend, true, "...");
        let acc = "";
        try {
          await streamSSE(
            `/api/exam/sessions/${encodeURIComponent(sess.id)}/exercises/${idx}/ask`,
            { question: q, model },
            {
              signal: controller.signal,
              onEvent(ev) {
                if (ev.type === "delta") {
                  acc += ev.text;
                  asstBody.innerHTML = renderMarkdownWithMath(acc, folder);
                  if (listEl) listEl.scrollTop = listEl.scrollHeight;
                } else if (ev.type === "error") {
                  throw new Error(ev.message);
                } else if (ev.type === "done") {
                  asstBody.innerHTML = renderMarkdownWithMath(ev.content || acc, folder);
                  examState.activeMessages.push(
                    { exercise_index: idx, role: "user", content: q },
                    { exercise_index: idx, role: "assistant", content: ev.content || acc }
                  );
                }
              },
            }
          );
        } catch (err) {
          if (err.name !== "AbortError") {
            asstBody.innerHTML = `<span style="color:var(--danger)">${escapeHtml(err.message)}</span>`;
            toast(err.message, "err");
          }
        } finally {
          endJob(jobKey);
          setButtonLoading(sideQaSend, false);
        }
      };
      sideQaSend.onclick = sendSideQa;
      const sideQaIn = document.getElementById("exam-s-qa-in");
      if (sideQaIn) {
        sideQaIn.onkeydown = (e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            sendSideQa();
          }
        };
      }
    }

    container.querySelectorAll(".btn-ex-qa-send").forEach((b) => {
      b.onclick = async () => {
        const idx = Number(b.dataset.ex);
        const input = document.getElementById(`exam-ex-qa-in-${idx}`);
        const q = (input?.value || "").trim();
        if (!q) return;
        input.value = "";
        const model = document.getElementById("exam-model-select")?.value || getSavedModel("exam_model");
        const listEl = document.getElementById(`exam-ex-qa-list-${idx}`);
        const userDiv = document.createElement("div");
        userDiv.className = "chat-msg user";
        userDiv.innerHTML = `<div class="chat-msg-top"><strong>Tu</strong></div><div class="markdown-body">${renderMarkdownWithMath(q, folder)}</div>`;
        const asstDiv = document.createElement("div");
        asstDiv.className = "chat-msg assistant";
        asstDiv.innerHTML = '<div class="chat-msg-top"><strong>Docente</strong></div><div class="markdown-body"><div class="quiz-pending"><span class="spinner"></span> Elaborazione...</div></div>';
        listEl.appendChild(userDiv);
        listEl.appendChild(asstDiv);
        const asstBody = asstDiv.querySelector(".markdown-body");

        const jobKey = `exam-qa:${sess.id}:${idx}`;
        const controller = startJob(jobKey, "Chiarimento esame...");
        setButtonLoading(b, true, "Invio...");
        let acc = "";
        try {
          await streamSSE(
            `/api/exam/sessions/${encodeURIComponent(sess.id)}/exercises/${idx}/ask`,
            { question: q, model },
            {
              signal: controller.signal,
              onEvent(ev) {
                if (ev.type === "delta") {
                  acc += ev.text;
                  asstBody.innerHTML = renderMarkdownWithMath(acc, folder);
                } else if (ev.type === "error") {
                  throw new Error(ev.message);
                } else if (ev.type === "done") {
                  asstBody.innerHTML = renderMarkdownWithMath(ev.content || acc, folder);
                  examState.activeMessages.push(
                    { exercise_index: idx, role: "user", content: q },
                    { exercise_index: idx, role: "assistant", content: ev.content || acc }
                  );
                }
              },
            }
          );
        } catch (err) {
          if (err.name !== "AbortError") {
            asstBody.innerHTML = `<span style="color:var(--danger)">${escapeHtml(err.message)}</span>`;
            toast(err.message, "err");
          }
        } finally {
          endJob(jobKey);
          setButtonLoading(b, false);
        }
      };
    });

    const oralSendBtn = document.getElementById("btn-exam-oral-send");
    if (oralSendBtn) {
      oralSendBtn.onclick = async () => {
        const input = document.getElementById("exam-oral-input");
        const filesIn = document.getElementById("exam-oral-files");
        const msg = (input?.value || "").trim();
        if (!msg && !filesIn?.files?.length) {
          toast("Scrivi una risposta o allega una foto.", "err");
          return;
        }
        const fd = new FormData();
        fd.append("message", msg);
        fd.append("model", document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"));
        if (filesIn?.files) {
          for (const f of filesIn.files) fd.append("files", f);
        }
        const sid = sess.id;
        const jobKey = `exam-oral:${sid}`;
        const controller = startJob(jobKey, "Colloquio orale...");
        examState.oralStreamingActive = true;
        examState.oralStreamingText = "";
        examState.activeMessages.push({
          role: "user",
          content: msg || "(Svolgimento allegato come immagine)",
          attachments: [],
        });
        renderWorkspace();

        const renderer = createThrottledRenderer(() => {
          const bodyEl = document.getElementById("exam-oral-stream-body");
          const chatEl = document.getElementById("exam-oral-chat");
          if (bodyEl) {
            bodyEl.innerHTML = renderMarkdownWithMath(examState.oralStreamingText, folder);
            if (chatEl) chatEl.scrollTop = chatEl.scrollHeight;
          }
        }, 180);

        try {
          await streamSSE(`/api/exam/sessions/${encodeURIComponent(sid)}/oral/turn`, fd, {
            signal: controller.signal,
            onEvent(ev) {
              if (ev.type === "user_saved" && ev.attachments?.length) {
                const lastUser = [...examState.activeMessages].reverse().find((m) => m.role === "user");
                if (lastUser) lastUser.attachments = ev.attachments;
              } else if (ev.type === "delta") {
                examState.oralStreamingText += ev.text;
                renderer.schedule();
              } else if (ev.type === "error") {
                throw new Error(ev.message);
              } else if (ev.type === "done") {
                renderer.cancel();
                examState.oralStreamingActive = false;
                examState.activeMessages.push({
                  role: "assistant",
                  content: ev.content || examState.oralStreamingText,
                  attachments: [],
                });
                examState.oralStreamingText = "";
                renderWorkspace();
              }
            },
          });
        } catch (err) {
          renderer.cancel();
          examState.oralStreamingActive = false;
          examState.oralStreamingText = "";
          if (err.name !== "AbortError") toast(err.message, "err");
          renderWorkspace();
        } finally {
          endJob(jobKey);
        }
      };
    }

    const oralEvalBtn = document.getElementById("btn-exam-oral-eval");
    if (oralEvalBtn) {
      oralEvalBtn.onclick = async () => {
        const sid = sess.id;
        const jobKey = `exam-oral-eval:${sid}`;
        const controller = startJob(jobKey, "Valutazione colloquio...");
        setButtonLoading(oralEvalBtn, true, "Valutazione...");
        try {
          const res = await api(`/api/exam/sessions/${encodeURIComponent(sid)}/oral/evaluate`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              model: document.getElementById("exam-model-select")?.value || getSavedModel("exam_model"),
            }),
            signal: controller.signal,
          });
          examState.activeSession = res.session;
          await refreshOverview({ silent: true });
          renderWorkspace();
          toast(`Valutazione completata: ${res.evaluation?.score_30}/30`);
        } catch (err) {
          if (err.name !== "AbortError") toast(err.message, "err");
        } finally {
          endJob(jobKey);
          setButtonLoading(oralEvalBtn, false);
        }
      };
    }
  }

  function renderWorkspace() {
    const root = _root();
    if (!root) return;
    if (!examState.courseId) {
      root.innerHTML = '<div class="card muted">Seleziona un corso per aprire la Preparazione Esame.</div>';
      return;
    }

    const ov = examState.overview;
    const itemCount = (ov?.items || []).length;
    const sessCount = (ov?.sessions || []).length;
    const qStats = ov?.queue_stats || {};
    const pendingCnt = (qStats.queued || 0) + (qStats.extracting || 0);
    const ep = ov?.exam_profile || {};
    const hasSheet = Boolean(ep.cheatsheet || ep.playbook);
    const profStale = Boolean(ep.profile_stale);
    const csSugCount = (ep.cheatsheet?.pending_suggestions || []).length;

    let bodyHtml = '<div class="card muted">Caricamento dati Preparazione Esame...</div>';
    if (ov) {
      if (examState.subview === "generator") bodyHtml = _renderGeneratorHtml();
      else if (examState.subview === "profile") bodyHtml = _renderProfileStrategyHtml();
      else if (examState.subview === "archive") bodyHtml = _renderArchiveHtml();
      else bodyHtml = _renderSessionsHtml();
    }

    const csBadgeHtml = hasSheet
      ? `<span class="exam-b2-pill-tag is-ok">Pronto</span>`
      : profStale
      ? `<span class="exam-b2-pill-tag is-warn">!</span>`
      : "";
    const sugBadgeHtml = csSugCount > 0 ? `<span class="exam-b2-pill-tag is-warn">${csSugCount}</span>` : "";

    root.innerHTML = `
      <div class="exam-workspace">
        <div class="exam-b2-subnav">
          <div class="exam-b2-pills" role="tablist" aria-label="Viste Preparazione Esame">
            <button type="button" id="exam-nav-generator" class="exam-b2-pill ${examState.subview === "generator" ? "active" : ""}" data-subview="generator" role="tab">Cockpit</button>
            <button type="button" id="exam-nav-profile" class="exam-b2-pill ${examState.subview === "profile" ? "active" : ""}" data-subview="profile" role="tab">
              <span>Cheatsheet &amp; Strategia</span>
              ${csBadgeHtml}
              ${sugBadgeHtml}
            </button>
            <button type="button" id="exam-nav-archive" class="exam-b2-pill ${examState.subview === "archive" ? "active" : ""}" data-subview="archive" role="tab">Archivio (${itemCount})${pendingCnt > 0 ? ` · ${pendingCnt}` : ""}</button>
            <button type="button" id="exam-nav-sessions" class="exam-b2-pill ${examState.subview === "sessions" ? "active" : ""}" data-subview="sessions" role="tab">Sessioni (${sessCount})</button>
          </div>
          ${
            examState.subview !== "generator"
              ? `<div class="row-gap">
                   <label class="inline-label small muted">Modello
                     <select id="exam-model-select" class="input input-sm"></select>
                   </label>
                 </div>`
              : ""
          }
        </div>
        ${bodyHtml}
      </div>
    `;

    _populateExamModelSelect();
    if (examState.courseId) {
      window.TeoTabMemory?.saveExamSubview?.(examState.courseId, examState.subview);
    }

    root.querySelectorAll("[data-subview]").forEach((btn) => {
      btn.onclick = () => {
        examState.subview = btn.dataset.subview;
        renderWorkspace();
      };
    });

    if (ov) {
      _bindScopeBarEvents(root);
      if (examState.subview === "generator") _bindGeneratorEvents(root);
      else if (examState.subview === "profile") _bindProfileStrategyEvents(root);
      else if (examState.subview === "archive") _bindArchiveEvents(root);
      else _bindSessionsEvents(root);
    }
  }

  window.TeoExam = {
    init() {
      renderWorkspace();
    },
    onCourseLoaded(course, lessons) {
      const changed = examState.courseId !== course?.id;
      examState.courseId = course?.id || null;
      examState.course = course || null;
      if (changed) {
        _stopPolling();
        _stopTimer();
        examState.overview = null;
        examState.selectedItemIds = new Set();
        examState.manualLessonIds = new Set();
        examState.archiveSelectedMaterialId = "all";
        examState.archiveSearchQuery = "";
        examState.archiveUploadFormOpen = false;
        examState.sessionsQaExIdx = 0;
        examState.activeSession = null;
        examState.activeMessages = [];
        examState.revealedHints = new Map();
        examState.obsidianRelPath = "";
        examState.obsidianSelectedPaths = new Set();
        examState.defaultsHydratedForCourse = null;
        examState.genStrategyPrefs = new Set();
        examState.playbookPrefs = new Set();
        examState.playbookDurationMin = "";
        examState.playbookNotes = "";
        examState.genTimerMin = "";
        examState.genAutoNumItems = false;
        examState.lastGenerationError = null;
        const hasCompleted = (lessons || []).some((l) => l.status === "completata");
        examState.scopeMode = hasCompleted ? "completed" : "completed_and_in_progress";
        examState.rangeEndPos = null;
        const savedCourseMem = window.TeoTabMemory?.getCourse?.(course?.id);
        examState.subview = savedCourseMem?.examSubview || "generator";
      }
      if (document.getElementById("course-tab-exam")?.classList.contains("active")) {
        refreshOverview();
      } else {
        renderWorkspace();
      }
    },
    onTabActivated() {
      if (!examState.courseId && state.currentCourse) {
        this.onCourseLoaded(state.currentCourse, state.lessons);
        return;
      }
      refreshOverview();
    },
    reset() {
      _stopPolling();
      _stopTimer();
      examState.courseId = null;
      examState.overview = null;
      renderWorkspace();
    },
  };
})();
