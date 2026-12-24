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
        if (archiveBtn) archiveBtn.textContent = `Archivio Vecchi Esami (${(data.items || []).length})`;
        if (sessBtn) sessBtn.textContent = `Sessioni & Storico (${(data.sessions || []).length})`;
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
    const allItems = ov.items || [];
    const selectedItems = allItems.filter((it) => examState.selectedItemIds.has(it.id));
    if (examState.genSourceMode === "selected" && selectedItems.length === 0) {
      examState.genSourceMode = "archive";
    }
    const isWritten = examState.genMode === "written_single" || examState.genMode === "written_mock";
    const isMock = examState.genMode === "written_mock";
    const isOralInterview = examState.genMode === "oral_interview";

    const selectedChips = selectedItems
      .map(
        (it) => `
        <span class="badge badge-accent" style="display:inline-flex;align-items:center;gap:6px;">
          ${escapeHtml(it.title)}
          <button type="button" class="btn-unselect-chip" data-id="${escapeHtml(it.id)}" style="background:none;border:none;color:inherit;cursor:pointer;padding:0;">✕</button>
        </span>`
      )
      .join(" ");

    const archiveNotice =
      allItems.length === 0
        ? `<div class="muted small">Nessun vecchio scritto o domanda d'orale caricato ancora: Teo genererà tracce d'esame direttamente dalle lezioni incluse nel perimetro (oppure carica più appelli nell'<strong>Archivio Vecchi Esami</strong>).</div>`
        : `<div class="muted small">Archivio disponibile: <strong>${allItems.length}</strong> esercizi/domande. Puoi anche selezionarne alcuni specifici nell'Archivio.</div>`;

    const profilePill = ep.profile
      ? ep.profile_stale
        ? `<span class="badge badge-warning">Profilo esame da aggiornare</span>`
        : `<span class="badge badge-success">Profilo esame attivo (${ep.analyzed_material_count || 0} appelli)</span>`
      : allItems.length > 0
      ? `<span class="badge badge-warning">Consigliato: analizza il Profilo Esame</span>`
      : "";

    const durPlaceholder = ep.default_written_duration_minutes || ep.suggested_duration_minutes || "es. 90";

    return `
      ${_renderScopeBarHtml()}
      <div class="card">
        <div class="row-between wrap" style="margin-bottom:6px;">
          <h3 style="margin:0;">Scegli modalità di allenamento</h3>
          <div class="row-gap wrap">
            ${profilePill}
            ${allItems.length > 0 ? `<button type="button" id="btn-gen-goto-profile" class="btn btn-ghost btn-xs">Profilo &amp; Strategia →</button>` : ""}
          </div>
        </div>
        <div class="exam-mode-cards">
          <button type="button" class="exam-mode-card ${examState.genMode === "written_single" ? "active" : ""}" data-gen-mode="written_single">
            <div class="exam-mode-card-title">Esercizio Scritto Mirato</div>
            <div class="exam-mode-card-desc">1-4 esercizi con hint progressivi, soluzione a scomparsa, strategia ottimale, correzione AI e Q&amp;A.</div>
          </button>
          <button type="button" class="exam-mode-card ${examState.genMode === "written_mock" ? "active" : ""}" data-gen-mode="written_mock">
            <div class="exam-mode-card-title">Simulazione d'Appello</div>
            <div class="exam-mode-card-desc">Prova scritta completa calibrata su durata e profilo degli appelli, con timer opzionale.</div>
          </button>
          <button type="button" class="exam-mode-card ${examState.genMode === "oral_interview" ? "active" : ""}" data-gen-mode="oral_interview">
            <div class="exam-mode-card-title">Colloquio Orale Interattivo</div>
            <div class="exam-mode-card-desc">Simulazione a turni con il docente AI: contro-domande, foto di dimostrazioni e voto in /30.</div>
          </button>
          <button type="button" class="exam-mode-card ${examState.genMode === "oral_cards" ? "active" : ""}" data-gen-mode="oral_cards">
            <div class="exam-mode-card-title">Schede Rapide Orale</div>
            <div class="exam-mode-card-desc">Domande frequenti con punti chiave, trappole d'esame e risposta modello estesa.</div>
          </button>
        </div>

        <div class="exam-grid-2">
          <div class="subform">
            <div class="subform-title">Sorgente tracce</div>
            <label class="checkbox-label">
              <input type="radio" name="exam-src-mode" value="archive" ${examState.genSourceMode === "archive" ? "checked" : ""} />
              <span>Usa l'archivio del corso (o lezioni nel perimetro se vuoto)</span>
            </label>
            <label class="checkbox-label">
              <input type="radio" name="exam-src-mode" value="selected" ${examState.genSourceMode === "selected" ? "checked" : ""} ${selectedItems.length === 0 ? "disabled" : ""} />
              <span>Solo esercizi/domande selezionati (${selectedItems.length})</span>
            </label>
            ${selectedItems.length > 0 ? `<div class="row-gap wrap">${selectedChips}</div>` : archiveNotice}
            ${
              examState.genSourceMode === "selected" && isWritten && selectedItems.length > 0
                ? `<label class="checkbox-label" style="margin-top:6px;">
                     <input type="checkbox" id="exam-use-verbatim" ${examState.genUseVerbatim ? "checked" : ""} />
                     <span>Svolgi le tracce originali così come sono (0 token AI)</span>
                   </label>`
                : ""
            }
          </div>

          <div class="subform">
            <div class="subform-title">Parametri prova</div>
            <div class="row-gap wrap">
              ${
                !isOralInterview
                  ? `<label class="inline-label">Numero
                       <select id="exam-num-items" class="input input-sm">
                         ${isMock ? `<option value="auto" ${examState.genAutoNumItems ? "selected" : ""}>Auto (da durata/profilo)</option>` : ""}
                         ${[1, 2, 3, 4, 5, 6].map((n) => `<option value="${n}" ${(!isMock || !examState.genAutoNumItems) && examState.genNumItems === n ? "selected" : ""}>${n}</option>`).join("")}
                       </select>
                     </label>`
                  : ""
              }
              <label class="inline-label">Difficoltà
                <select id="exam-difficulty" class="input input-sm">
                  <option value="base" ${examState.genDifficulty === "base" ? "selected" : ""}>Base</option>
                  <option value="esame" ${examState.genDifficulty === "esame" ? "selected" : ""}>Esame</option>
                  <option value="lode" ${examState.genDifficulty === "lode" ? "selected" : ""}>Lode</option>
                </select>
              </label>
              ${
                isWritten
                  ? `<label class="inline-label">${isMock ? "Durata prova (min)" : "Tempo target (min)"}
                       <input id="exam-timer-min" type="number" min="1" max="300" class="input input-sm" style="width:95px;" placeholder="${escapeHtml(String(durPlaceholder))}" value="${escapeHtml(examState.genTimerMin)}" />
                     </label>`
                  : ""
              }
            </div>
            ${isWritten ? `<div class="muted small">L'AI calibra complessità, sottopunti e carico di calcolo in base alla durata indicata${isMock ? " (lasciando ~10% per rilettura su prove ≥ 60 min)" : ""}.</div>` : ""}
            <label class="checkbox-label">
              <input id="exam-prioritize-weak" type="checkbox" ${examState.genPrioritizeWeak ? "checked" : ""} />
              <span>Dai priorità ai miei dubbi e quiz sbagliati nel perimetro</span>
            </label>
            <label class="checkbox-label">
              <input id="exam-adapt-mixed" type="checkbox" ${examState.genAdaptMixed ? "checked" : ""} />
              <span>Adatta esercizi misti restando dentro le sole lezioni studiate</span>
            </label>
            ${
              isWritten &&
              !(examState.genSourceMode === "selected" && examState.genUseVerbatim) &&
              (isMock || examState.genNumItems >= 2)
                ? `<label class="checkbox-label">
                     <input id="exam-two-phase" type="checkbox" ${examState.genTwoPhase ? "checked" : ""} />
                     <span>Avvio rapido: genera prima tracce e hint, poi le soluzioni in background</span>
                   </label>`
                : ""
            }
          </div>
        </div>

        <div class="subform" style="margin-top:12px;">
          <label class="small">Specifiche operative rapide (opzionali)</label>
          ${_renderPresetChipsHtml(examState.genStrategyPrefs, "data-gen-strat-pref")}
          <label class="small" style="margin-top:6px;">Istruzioni libere per l'AI</label>
          <input id="exam-gen-instructions" type="text" class="input input-full" value="${escapeHtml(examState.genInstructions)}" placeholder="Es. Insisti su metodo degli spostamenti / pochi conti frazionari / domande su ipotesi di Kirchhoff" />
        </div>

        ${
          examState.lastGenerationError
            ? `<div class="exam-error-banner" style="margin-top:12px;">
                 <div class="row-between wrap">
                   <strong>Errore nell'ultima generazione (${escapeHtml(_modeLabel(examState.lastGenerationError.mode))}${examState.lastGenerationError.model ? ` · ${escapeHtml(examState.lastGenerationError.model)}` : ""})</strong>
                   <button type="button" id="btn-exam-gen-err-close" class="btn btn-ghost btn-xs" title="Chiudi avviso">✕</button>
                 </div>
                 <div class="small">${escapeHtml(examState.lastGenerationError.message)}</div>
                 <div class="muted small">Suggerimento: se hai riscontrato un timeout, prova a ridurre il numero di esercizi, chiudere eventuali generazioni parallele oppure selezionare un modello più rapido in alto a destra.</div>
               </div>`
            : ""
        }

        <div class="row-gap" style="margin-top:14px;justify-content:flex-end;">
          <button type="button" id="btn-exam-generate" class="btn btn-primary" ${(ov.scope_stats?.allowed_count || 0) === 0 ? "disabled" : ""}>
            Avvia ${escapeHtml(_modeLabel(examState.genMode))}
          </button>
        </div>
      </div>
    `;
  }

  function _bindGeneratorEvents(container) {
    const gotoProf = document.getElementById("btn-gen-goto-profile");
    if (gotoProf) {
      gotoProf.onclick = () => {
        examState.subview = "profile";
        renderWorkspace();
      };
    }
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

  function _renderProfileStrategyHtml() {
    const ov = examState.overview || {};
    const ep = ov.exam_profile || {};
    const prof = ep.profile;
    const pb = ep.playbook;
    const folder = examState.course?.obsidian_folder || "";
    const defDurVal = ep.default_written_duration_minutes || "";
    const durPh = ep.suggested_duration_minutes ? `Suggerita: ${ep.suggested_duration_minutes}` : "es. 90";
    const totalItems = ep.total_item_count || (ov.items || []).length;
    const readyMats = ep.ready_material_count || 0;

    const profileBodyHtml = !prof
      ? `<div class="muted small">Nessun Profilo Esame generato ancora. ${totalItems > 0 ? `Hai <strong>${readyMats}</strong> appelli e <strong>${totalItems}</strong> esercizi pronti: clicca <strong>Analizza appelli</strong> per ottenere struttura tipica, archetipi ricorrenti e trappole del docente.` : "Carica prima uno o più vecchi appelli nell'Archivio Vecchi Esami."}</div>`
      : `
        <div class="row-gap wrap" style="margin-bottom:8px;">
          ${prof.typical_duration_minutes ? `<span class="badge badge-accent">⏱ Durata tipica: ${escapeHtml(String(prof.typical_duration_minutes))} min</span>` : ""}
          ${prof.typical_exercise_count ? `<span class="badge badge-muted">~${escapeHtml(String(prof.typical_exercise_count))} esercizi/appello</span>` : ""}
          <span class="badge badge-muted">Basato su ${ep.analyzed_material_count || 0} appelli · ${ep.analyzed_item_count || 0} item</span>
          ${ep.profile_stale ? `<span class="badge badge-warning">Da aggiornare (nuovi appelli in archivio)</span>` : `<span class="badge badge-success">Aggiornato</span>`}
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
      ? `<div class="muted small">Seleziona la durata, le tue specifiche operative e genera il Playbook strategico ottimale vincolato alle lezioni studiate nel perimetro sopra.</div>`
      : `
        <div class="row-between wrap" style="margin-bottom:8px;">
          <h4 style="margin:0;">${_renderInlineMdMath(pb.title || "Playbook Strategico d'Esame", folder)}</h4>
          <div class="row-gap wrap">
            ${pb.meta?.duration_minutes ? `<span class="badge badge-accent">⏱ ${escapeHtml(String(pb.meta.duration_minutes))} min</span>` : ""}
            ${ep.obsidian_rel_path ? `<span class="badge badge-success" title="${escapeHtml(ep.obsidian_rel_path)}">Obsidian salvato</span>` : ""}
          </div>
        </div>
        ${Array.isArray(pb.out_of_scope_warnings) && pb.out_of_scope_warnings.length > 0 ? `<div class="exam-oos-warning"><strong class="small">Archetipi che richiedono lezioni ancora da studiare:</strong><ul class="small" style="margin:4px 0 0;">${pb.out_of_scope_warnings.map((w) => `<li>${_renderInlineMdMath(w, folder)}</li>`).join("")}</ul></div>` : ""}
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
                   <strong class="small">Strategia ottimale per tipologia (solo lezioni studiate)</strong>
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
            <textarea id="exam-prof-default-notes" class="input input-full" rows="2" placeholder="Es. Devo portare al minimo la possibilità di errori di calcolo e lasciare 10 min di rilettura...">${escapeHtml(examState.playbookNotes)}</textarea>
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
            <span class="muted small">Miglior strategia di risoluzione usando rigorosamente solo le lezioni nel perimetro sopra.</span>
          </div>
          <div class="row-gap wrap">
            <label class="inline-label">Durata (min)
              <input id="exam-pb-dur" type="number" min="1" max="600" class="input input-sm" style="width:90px;" placeholder="${escapeHtml(durPh)}" value="${escapeHtml(examState.playbookDurationMin)}" />
            </label>
            <button type="button" id="btn-exam-generate-playbook" class="btn btn-primary btn-sm" ${(ov.scope_stats?.allowed_count || 0) === 0 ? "disabled" : ""}>Genera Playbook</button>
            ${prof || pb ? `<button type="button" id="btn-exam-export-playbook" class="btn btn-secondary btn-sm">Esporta su Obsidian (Esami/)</button>` : ""}
          </div>
        </div>
        ${playbookBodyHtml}
      </div>
    `;
  }

  function _bindProfileStrategyEvents(container) {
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
    const filteredItems = allItems.filter((it) => {
      if (examState.filterType !== "all" && it.item_type !== examState.filterType) return false;
      if (examState.filterReadiness !== "all" && it.readiness !== examState.filterReadiness) return false;
      return true;
    });

    const materialsHtml =
      materials.length === 0
        ? '<div class="muted small">Nessun file o raccolta ancora caricata per questo corso.</div>'
        : materials
            .map((m) => {
              const stCls =
                m.extraction_status === "ready"
                  ? "badge-success"
                  : m.extraction_status === "failed"
                  ? "badge-danger"
                  : "badge-warning";
              const stTxt =
                m.extraction_status === "ready"
                  ? "Estratto"
                  : m.extraction_status === "failed"
                  ? "Errore"
                  : m.extraction_status === "uploaded"
                  ? "In coda..."
                  : "Estrazione Vision...";
              return `
                <div class="vault-list-item wrap">
                  <div>
                    <strong>${escapeHtml(m.title)}</strong>
                    <div class="row-gap wrap" style="margin-top:4px;">
                      <span class="badge ${stCls}">${stTxt}</span>
                      <span class="badge badge-muted">${escapeHtml(m.exam_type)}</span>
                      ${m.exam_date ? `<span class="badge badge-muted">${escapeHtml(m.exam_date)}</span>` : ""}
                      ${m.duration_minutes ? `<span class="badge badge-accent">⏱ ${escapeHtml(String(m.duration_minutes))} min</span>` : ""}
                      ${m.has_solution ? '<span class="badge badge-accent">Con soluzioni</span>' : ""}
                    </div>
                    ${m.extraction_error ? `<div class="small" style="color:var(--danger);margin-top:4px;">${escapeHtml(m.extraction_error)}</div>` : ""}
                  </div>
                  <div class="row-gap">
                    <button type="button" class="btn btn-ghost btn-xs btn-mat-edit" data-id="${escapeHtml(m.id)}">Modifica</button>
                    <button type="button" class="btn btn-secondary btn-xs btn-mat-reextract" data-id="${escapeHtml(m.id)}">Riestrai</button>
                    <button type="button" class="btn btn-danger-ghost btn-xs btn-mat-delete" data-id="${escapeHtml(m.id)}">Elimina</button>
                  </div>
                </div>`;
            })
            .join("");

    const itemsHtml =
      filteredItems.length === 0
        ? '<div class="muted small">Nessun esercizio o domanda corrisponde ai filtri attuali.</div>'
        : filteredItems
            .map((it) => {
              const isSel = examState.selectedItemIds.has(it.id);
              const folder = examState.course?.obsidian_folder || "";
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

    const upTab = examState.archiveUploadTab;
    return `
      ${_renderScopeBarHtml()}
      <div class="exam-grid-2">
        <div class="card">
          <h3>Carica vecchio scritto o domande d'orale</h3>
          <div class="row-gap wrap" style="margin-bottom:10px;">
            <button type="button" class="btn btn-sm ${upTab === "files" ? "btn-primary" : "btn-secondary"}" data-uptab="files">PDF / Foto</button>
            <button type="button" class="btn btn-sm ${upTab === "text" ? "btn-primary" : "btn-secondary"}" data-uptab="text">Testo / Markdown</button>
            <button type="button" class="btn btn-sm ${upTab === "obsidian" ? "btn-primary" : "btn-secondary"}" data-uptab="obsidian">Nota Obsidian</button>
          </div>
          <div class="subform">
            <input id="exam-up-title" type="text" class="input input-full" placeholder="Titolo (es. Appello 12/06/2025)" />
            <div class="row-gap wrap">
              <select id="exam-up-type" class="input input-sm">
                <option value="scritto">Scritto</option>
                <option value="orale">Orale</option>
                <option value="misto">Misto (Scritto + Orale)</option>
              </select>
              <input id="exam-up-date" type="date" class="input input-sm" title="Data appello (opzionale)" />
              <input id="exam-up-dur" type="number" min="1" max="600" class="input input-sm" style="width:105px;" placeholder="Durata (min)" title="Durata prova scritta in minuti (opzionale, rilevata anche in automatico dall'AI)" />
              <label class="checkbox-label">
                <input id="exam-up-hassol" type="checkbox" />
                <span>Contiene già soluzioni</span>
              </label>
            </div>
            ${
              upTab === "files"
                ? `<input id="exam-up-files" type="file" multiple accept=".pdf,image/*" class="input input-full" />
                   <div id="exam-up-files-info" class="muted small">Puoi selezionare anche 5–15 PDF insieme: verranno accodati automaticamente.</div>
                   <div class="row-gap wrap">
                     <label class="checkbox-label" style="font-size:12px;">
                       <input type="radio" name="exam-up-mode" value="separate" ${examState.archiveUploadMode !== "single" ? "checked" : ""} />
                       <span>Ogni file è un esame distinto</span>
                     </label>
                     <label class="checkbox-label" style="font-size:12px;">
                       <input type="radio" name="exam-up-mode" value="single" ${examState.archiveUploadMode === "single" ? "checked" : ""} />
                       <span>Unisci i file in un unico esame (più pagine/foto)</span>
                     </label>
                   </div>
                   <button type="button" id="btn-exam-upload-files" class="btn btn-primary btn-sm">Carica ed estrai esercizi</button>`
                : upTab === "text"
                ? `<textarea id="exam-up-rawtext" class="input input-full" rows="5" placeholder="Incolla il testo dei vecchi scritti o l'elenco delle domande d'orale..."></textarea>
                   <label class="checkbox-label">
                     <input id="exam-up-autosplit" type="checkbox" checked />
                     <span>Estrai e mappa automaticamente i singoli esercizi alle lezioni</span>
                   </label>
                   <button type="button" id="btn-exam-upload-text" class="btn btn-primary btn-sm">Salva ed estrai</button>`
                : `<div class="row-gap wrap">
                     <button type="button" id="btn-exam-pick-obs" class="btn btn-secondary btn-sm">Scegli note Obsidian (anche multiple)...</button>
                     <span id="exam-obs-picked-label" class="muted small">${escapeHtml(examState.obsidianSelectedPaths.size > 1 ? `${examState.obsidianSelectedPaths.size} note selezionate` : examState.obsidianRelPath || "Nessuna nota selezionata")}</span>
                   </div>
                   <label class="checkbox-label">
                     <input id="exam-up-autosplit" type="checkbox" checked />
                     <span>Estrai e mappa automaticamente i singoli esercizi alle lezioni</span>
                   </label>
                   <button type="button" id="btn-exam-upload-obs" class="btn btn-primary btn-sm">Importa ed estrai</button>`
            }
          </div>
        </div>

        <div class="card">
          <h3>Materiali caricati (${materials.length})</h3>
          <div style="display:flex;flex-direction:column;gap:8px;max-height:360px;overflow-y:auto;">
            ${materialsHtml}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="row-between wrap" style="margin-bottom:12px;">
          <div>
            <h3 style="margin:0;">Banca esercizi &amp; domande (${filteredItems.length}/${allItems.length})</h3>
            <span class="muted small">Seleziona uno o più item se vuoi generare varianti mirate o svolgerli così come sono.</span>
          </div>
          <div class="row-gap wrap">
            <select id="exam-filter-type" class="input input-sm">
              <option value="all" ${examState.filterType === "all" ? "selected" : ""}>Tutti i tipi</option>
              <option value="scritto" ${examState.filterType === "scritto" ? "selected" : ""}>Solo Scritto</option>
              <option value="orale" ${examState.filterType === "orale" ? "selected" : ""}>Solo Orale</option>
            </select>
            <select id="exam-filter-readiness" class="input input-sm">
              <option value="all" ${examState.filterReadiness === "all" ? "selected" : ""}>Tutte le coperture</option>
              <option value="pronto" ${examState.filterReadiness === "pronto" ? "selected" : ""}>Solo Pronti (100%)</option>
              <option value="parziale" ${examState.filterReadiness === "parziale" ? "selected" : ""}>Parziali (Misti)</option>
              <option value="futuro" ${examState.filterReadiness === "futuro" ? "selected" : ""}>Fuori perimetro</option>
              <option value="da_mappare" ${examState.filterReadiness === "da_mappare" ? "selected" : ""}>Da mappare</option>
            </select>
            <button type="button" id="btn-exam-add-item" class="btn btn-secondary btn-sm">+ Aggiungi manuale</button>
            ${
              examState.selectedItemIds.size > 0
                ? `<button type="button" id="btn-exam-use-selected" class="btn btn-primary btn-sm">Allenati sui ${examState.selectedItemIds.size} selezionati →</button>`
                : ""
            }
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:12px;">
          ${itemsHtml}
        </div>
      </div>
    `;
  }

  function _bindArchiveEvents(container) {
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
      b.onclick = () => {
        const mat = (examState.overview?.materials || []).find((x) => x.id === b.dataset.id);
        if (mat) _openEditMaterialModal(mat);
      };
    });

    container.querySelectorAll(".btn-mat-reextract").forEach((b) => {
      b.onclick = async () => {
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
      b.onclick = async () => {
        try {
          await api(`/api/exam/materials/${encodeURIComponent(b.dataset.id)}`, { method: "DELETE" });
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

  function _renderSessionsHtml() {
    const ov = examState.overview || {};
    const sessions = ov.sessions || [];
    const sess = examState.activeSession;
    const folder = examState.course?.obsidian_folder || "";

    const historyHtml =
      sessions.length === 0
        ? '<div class="muted small">Nessuna sessione salvata. Avvia una prova dal Generatore.</div>'
        : sessions
            .map((s) => {
              const active = sess && sess.id === s.id;
              const scoreLbl =
                s.evaluation?.score_30 !== undefined ? ` · ${s.evaluation.score_30}/30` : "";
              const stCls =
                s.status === "completata"
                  ? "badge-success"
                  : s.status === "failed"
                  ? "badge-danger"
                  : "badge-warning";
              const stTxt =
                s.status === "generating"
                  ? "In generazione..."
                  : s.status === "failed"
                  ? "Errore"
                  : s.status;
              return `
                <div class="vault-list-item ${active ? "selected" : ""}" style="cursor:pointer;">
                  <div class="exam-sess-open" data-id="${escapeHtml(s.id)}" style="flex:1;">
                    <strong>${escapeHtml(s.title)}</strong>
                    <div class="row-gap wrap" style="margin-top:3px;">
                      <span class="badge badge-accent">${escapeHtml(_modeLabel(s.mode))}</span>
                      <span class="badge badge-muted">${escapeHtml(s.difficulty || "esame")}${escapeHtml(scoreLbl)}</span>
                      <span class="badge ${stCls}">${escapeHtml(stTxt)}</span>
                    </div>
                  </div>
                  <button type="button" class="btn btn-danger-ghost btn-xs btn-sess-del" data-id="${escapeHtml(s.id)}">✕</button>
                </div>`;
            })
            .join("");

    let runnerHtml = '<div class="card muted">Seleziona una sessione dallo storico o generane una nuova.</div>';
    if (sess) {
      const isReady = sess.status !== "generating" && sess.status !== "failed";
      const showTimer = isReady && (sess.mode === "written_single" || sess.mode === "written_mock") && sess.timer_minutes;
      const timerWidget = showTimer
        ? `<div class="exam-timer-pill">
             <span>⏱ <span id="exam-timer-display">${_formatTimer(examState.timer.sessionId === sess.id ? examState.timer.remainingSec : sess.timer_minutes * 60)}</span></span>
             <button type="button" id="btn-exam-timer-toggle" class="btn btn-ghost btn-xs">${examState.timer.running ? "Pausa" : "Avvia"}</button>
             <button type="button" id="btn-exam-timer-reset" class="btn btn-ghost btn-xs">Reset</button>
           </div>`
        : "";

      const totalEstMin =
        isReady && (sess.mode === "written_single" || sess.mode === "written_mock")
          ? (sess.exercises || []).reduce((acc, e) => acc + (Number(e.estimated_minutes) || 0), 0)
          : 0;
      const headerHtml = `
        <div class="card exam-runner-header">
          <div>
            <div class="row-gap wrap" style="margin-bottom:4px;">
              <span class="badge badge-accent">${escapeHtml(_modeLabel(sess.mode))}</span>
              <span class="badge badge-muted">${escapeHtml(sess.difficulty || "esame")}</span>
              ${sess.model ? `<span class="badge badge-muted">${escapeHtml(sess.model)}</span>` : ""}
              ${totalEstMin > 0 ? `<span class="badge badge-muted">⏱ ~${escapeHtml(String(totalEstMin))} min stimati</span>` : ""}
              ${sess.obsidian_rel_path ? `<span class="badge badge-success" title="${escapeHtml(sess.obsidian_rel_path)}">Obsidian salvato</span>` : ""}
            </div>
            <h2 style="margin:0;">${escapeHtml(sess.title)}</h2>
          </div>
          <div class="row-gap wrap">
            ${timerWidget}
            ${isReady ? '<button type="button" id="btn-exam-export-obs" class="btn btn-secondary btn-sm">Esporta su Obsidian (Esami/)</button>' : ""}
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
            <div class="muted small">Puoi tornare al Generatore per modificare i parametri o scegliere un modello più rapido (es. Gemini Neon Medium o Gemini Helium), oppure rimuovere questo tentativo fallito.</div>
            <div class="row-gap wrap" style="margin-top:6px;">
              <button type="button" id="btn-exam-failed-retry" class="btn btn-primary btn-sm">Riprova subito</button>
              <button type="button" id="btn-exam-failed-back" class="btn btn-secondary btn-sm">Modifica nel Generatore</button>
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
                                  <button type="button" class="btn btn-secondary btn-xs btn-ex-send-doubt" data-ex="${idx}" data-err="${eIdx}">+ Salva dubbio in Lezione</button>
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
              <div class="card exam-ex-card" data-ex-idx="${idx}">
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
                    <input id="exam-ex-files-${idx}" type="file" multiple accept="image/*" class="input input-sm" style="flex:1;min-width:190px;" />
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
                              <button type="button" class="btn btn-secondary btn-xs btn-oral-gap-doubt" data-gap="${gIdx}">+ Salva dubbio in Lezione</button>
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

    return `
      <div class="exam-sessions-grid">
        <div class="card exam-sessions-history">
          <h3>Storico sessioni (${sessions.length})</h3>
          <div style="display:flex;flex-direction:column;gap:8px;max-height:560px;overflow-y:auto;">
            ${historyHtml}
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:14px;min-width:0;">
          ${runnerHtml}
        </div>
      </div>
    `;
  }

  function _bindSessionsEvents(container) {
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
    const profStale = !!ov?.exam_profile?.profile_stale;

    let bodyHtml = '<div class="card muted">Caricamento dati Preparazione Esame...</div>';
    if (ov) {
      if (examState.subview === "generator") bodyHtml = _renderGeneratorHtml();
      else if (examState.subview === "profile") bodyHtml = _renderProfileStrategyHtml();
      else if (examState.subview === "archive") bodyHtml = _renderArchiveHtml();
      else bodyHtml = _renderSessionsHtml();
    }

    root.innerHTML = `
      <div class="exam-workspace">
        <div class="card exam-topbar">
          <div class="exam-subnav">
            <button type="button" id="exam-nav-generator" class="btn btn-sm ${examState.subview === "generator" ? "btn-primary" : "btn-secondary"}" data-subview="generator">Generatore &amp; Allenamento</button>
            <button type="button" id="exam-nav-profile" class="btn btn-sm ${examState.subview === "profile" ? "btn-primary" : "btn-secondary"}" data-subview="profile">Profilo &amp; Strategia${profStale ? ' <span class="badge badge-warning" style="margin-left:4px;">!</span>' : ""}</button>
            <button type="button" id="exam-nav-archive" class="btn btn-sm ${examState.subview === "archive" ? "btn-primary" : "btn-secondary"}" data-subview="archive">Archivio Vecchi Esami (${itemCount})${pendingCnt > 0 ? ` · ${pendingCnt} in coda` : ""}</button>
            <button type="button" id="exam-nav-sessions" class="btn btn-sm ${examState.subview === "sessions" ? "btn-primary" : "btn-secondary"}" data-subview="sessions">Sessioni &amp; Storico (${sessCount})</button>
          </div>
          <div class="row-gap">
            <label class="inline-label">Modello Esami
              <select id="exam-model-select" class="input input-sm"></select>
            </label>
          </div>
        </div>
        ${bodyHtml}
      </div>
    `;

    _populateExamModelSelect();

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
