// ---------------------------------------------------------------------------
// Calendario Accademico, Obiettivi Giornalieri/Settimanali & Chat Strategica
// ---------------------------------------------------------------------------

(() => {
  const WEEKDAYS_IT = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"];
  const WEEKDAYS_SHORT = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"];
  const MONTHS_IT = [
    "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno",
    "Luglio", "Agosto", "Settembre", "Ottobre", "Novembre", "Dicembre",
  ];
  const EXAM_TYPE_LABELS = {
    scritto: "Scritto",
    orale: "Orale",
    scritto_orale: "Scritto + Orale",
    parziale: "Parziale",
    progetto: "Progetto",
  };
  const PREP_FOCUS_LABELS = {
    scritto: "Scritto",
    orale: "Orale",
    teoria: "Teoria",
    ripasso: "Ripasso",
    generale: "Generale",
  };
  const LESSON_TYPE_LABELS = {
    lezione: "Lezione",
    esercitazione: "Esercitazione",
    laboratorio: "Laboratorio",
  };
  const COURSE_PALETTE = [
    "#38bdf8", "#818cf8", "#34d399", "#fbbf24",
    "#f472b6", "#fb923c", "#2dd4bf", "#a78bfa",
  ];

  const PLANNER_STARTERS = [
    {
      label: "Organizzami gli obiettivi settimanali e giornalieri per il prossimo esame in calendario",
      structured: true,
    },
    {
      label: "Dividi la preparazione tra scritto e orale della mia materia più vicina, tenendo conto delle lezioni settimanali",
      structured: true,
    },
    {
      label: "Analizza il mio stato attuale (lezioni da fare, dubbi aperti e quiz) e dimmi dove ho più lacune",
      structured: false,
    },
    {
      label: "Costruisci una tabella di marcia realistica per questa settimana bilanciando lezioni e studio",
      structured: true,
    },
  ];

  const plannerState = {
    initialized: false,
    activeTab: "calendar", // "calendar" | "goals" | "chat"
    calMode: "month", // "month" | "week"
    anchorDate: toIsoDate(new Date()),
    selectedDate: toIsoDate(new Date()),
    filterCourseId: "",
    showLessons: true,
    showExams: true,
    showGoals: true,
    summary: null,
    profile: {
      lecture_day_hours: 2.5,
      free_day_hours: 6.0,
      rest_days: [6],
      preferred_slot: "misto",
      notes: "",
    },
    semesters: [],
    allExams: [],
    calendarData: null,
    googleStatus: null,
    // Goals tab
    goals: [],
    goalHorizon: "week", // "today" | "week" | "two_weeks" | "all"
    goalFilterCourse: "",
    goalFilterExam: "",
    goalFilterFocus: "",
    goalShowCompleted: true,
    // Strategic Chat tab
    threads: [],
    activeThreadId: null,
    activeThread: null,
    messages: [],
    requestStructuredPlan: false,
    threadsSidebarOpen: true,
    contextPaneOpen: true,
    railLockUntil: 0,
    scrollRaf: null,
  };

  // -------------------------------------------------------------------------
  // Date helpers (strictly local calendar dates, never UTC-shifted)
  // -------------------------------------------------------------------------

  function toIsoDate(d) {
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function parseLocalDate(iso) {
    const parts = String(iso || "").split("-").map(Number);
    if (parts.length !== 3 || parts.some(Number.isNaN)) return new Date();
    return new Date(parts[0], parts[1] - 1, parts[2]);
  }

  function addDays(iso, delta) {
    const d = parseLocalDate(iso);
    d.setDate(d.getDate() + delta);
    return toIsoDate(d);
  }

  function mondayIso(iso) {
    const d = parseLocalDate(iso);
    const wd = (d.getDay() + 6) % 7; // 0=Mon..6=Sun
    d.setDate(d.getDate() - wd);
    return toIsoDate(d);
  }

  function weekdayMon0(iso) {
    return (parseLocalDate(iso).getDay() + 6) % 7;
  }

  function formatDateHuman(iso) {
    if (!iso) return "";
    const d = parseLocalDate(iso);
    const wd = WEEKDAYS_IT[(d.getDay() + 6) % 7];
    return `${wd} ${d.getDate()} ${MONTHS_IT[d.getMonth()]} ${d.getFullYear()}`;
  }

  function formatDateShort(iso) {
    if (!iso) return "";
    const d = parseLocalDate(iso);
    return `${d.getDate()} ${MONTHS_IT[d.getMonth()].slice(0, 3)}`;
  }

  function daysCountdownLabel(daysLeft) {
    const n = Number(daysLeft);
    if (Number.isNaN(n)) return "";
    if (n === 0) return "Oggi";
    if (n === 1) return "Domani";
    if (n > 1) return `${n}g`;
    return `${Math.abs(n)}g fa`;
  }

  function timeToMinutes(hhmm) {
    if (!hhmm || !hhmm.includes(":")) return 0;
    const [h, m] = hhmm.split(":").map(Number);
    return (h || 0) * 60 + (m || 0);
  }

  function formatDurationMinutes(mins) {
    const m = Math.max(0, Number(mins) || 0);
    if (!m) return "";
    if (m < 60) return `${m} min`;
    const h = Math.floor(m / 60);
    const rem = m % 60;
    return rem ? `${h}h ${rem}m` : `${h}h`;
  }

  function sanitizeStreamingPlannerMd(raw) {
    let txt = String(raw || "");
    txt = txt.replace(
      /<teo-study-plan>[\s\S]*?<\/teo-study-plan>/gi,
      "\n> *Piano strutturato pronto per la revisione qui sotto.*\n"
    );
    txt = txt.replace(
      /<teo-study-plan>[\s\S]*$/i,
      "\n> *Generazione piano strutturato (obiettivi giornalieri e settimanali) in corso...*\n"
    );
    return txt;
  }

  function rootEl() {
    return $("planner-workspace-root");
  }

  function isPlannerVisible() {
    return $("view-planner")?.classList.contains("active");
  }

  // -------------------------------------------------------------------------
  // Sidebar Widget ("Prossimi esami")
  // -------------------------------------------------------------------------

  async function refreshSidebarWidget() {
    const box = $("sidebar-exams-widget");
    if (!box) return;
    try {
      const sum = await api("/api/planner/summary");
      plannerState.summary = sum;
      if (sum?.study_profile) plannerState.profile = sum.study_profile;
    } catch {
      return;
    }

    const sum = plannerState.summary;
    const exams = sum?.upcoming_exams || [];
    const todayTodo = Number(sum?.today_goals_todo || 0);
    const todayDone = Number(sum?.today_goals_done || 0);

    if (exams.length === 0 && todayTodo === 0 && todayDone === 0) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }

    box.classList.remove("hidden");
    const goalsMeta =
      exams.length > 0
        ? `<span class="sidebar-exams-today">${exams.length} ${exams.length === 1 ? "appello" : "appelli"}</span>`
        : "";
    const rowsHtml =
      exams.length === 0
        ? '<div class="sidebar-exams-empty muted small">Nessun esame in calendario</div>'
        : exams
            .slice(0, 3)
            .map((ex) => {
              const urgency =
                ex.days_left <= 3 ? "is-urgent" : ex.days_left <= 10 ? "is-soon" : "";
              return `
                <button type="button" class="sidebar-exam-row" data-exam-date="${escapeHtml(ex.exam_date)}" title="${escapeHtml(`${ex.course_name} — ${ex.title} (${ex.exam_type_label})`)}">
                  <span class="exam-type-dot exam-type-${escapeHtml(ex.exam_type)}"></span>
                  <span class="sidebar-exam-info">
                    <span class="sidebar-exam-course">${escapeHtml(ex.course_name)}</span>
                    <span class="sidebar-exam-sub">${escapeHtml(ex.exam_type_label)} · ${escapeHtml(formatDateShort(ex.exam_date))}</span>
                  </span>
                  <span class="sidebar-exam-cd ${urgency}">${escapeHtml(daysCountdownLabel(ex.days_left))}</span>
                </button>`;
            })
            .join("");

    box.innerHTML = `
      <div class="sidebar-exams-head">
        <button type="button" class="sidebar-exams-head-btn" id="btn-sidebar-exams-open">
          <span>PROSSIMI ESAMI</span>
          ${goalsMeta}
        </button>
      </div>
      <div class="sidebar-exams-list">${rowsHtml}</div>
    `;
    box.querySelector("#btn-sidebar-exams-open").onclick = () => open("calendar");
    box.querySelectorAll(".sidebar-exam-row").forEach((btn) => {
      btn.onclick = () => {
        const dt = btn.dataset.examDate;
        if (dt) {
          plannerState.anchorDate = dt;
          plannerState.selectedDate = dt;
        }
        open("calendar");
      };
    });

    // Sync goals tab badge if planner view is rendered
    const badge = $("planner-tab-goals-count");
    if (badge) badge.textContent = String(todayTodo);
  }

  // -------------------------------------------------------------------------
  // Data Loading
  // -------------------------------------------------------------------------

  async function loadBasePlannerData() {
    const [sumRes, semRes, exRes, gRes] = await Promise.all([
      api("/api/planner/summary"),
      api("/api/calendar/semesters"),
      api("/api/calendar/exams?include_past=true"),
      api("/api/google/status").catch(() => null),
    ]);
    plannerState.summary = sumRes;
    if (sumRes?.study_profile) plannerState.profile = sumRes.study_profile;
    plannerState.semesters = semRes.semesters || [];
    plannerState.allExams = exRes.exams || [];
    if (gRes) plannerState.googleStatus = gRes;
  }

  function getVisibleCalendarBounds() {
    if (plannerState.calMode === "week") {
      const start = mondayIso(plannerState.anchorDate);
      return { start, end: addDays(start, 6) };
    }
    const anchor = parseLocalDate(plannerState.anchorDate);
    const firstOfMonth = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
    const lastOfMonth = new Date(anchor.getFullYear(), anchor.getMonth() + 1, 0);
    const gridStart = mondayIso(toIsoDate(firstOfMonth));
    const endWd = (lastOfMonth.getDay() + 6) % 7;
    const gridEnd = addDays(toIsoDate(lastOfMonth), 6 - endWd);
    return { start: gridStart, end: gridEnd };
  }

  async function loadCalendarData() {
    const { start, end } = getVisibleCalendarBounds();
    const qs = new URLSearchParams({ start, end });
    if (plannerState.filterCourseId) qs.set("course_id", plannerState.filterCourseId);
    plannerState.calendarData = await api(`/api/calendar/events?${qs.toString()}`);
  }

  async function loadGoalsData() {
    const today = toIsoDate(new Date());
    const qs = new URLSearchParams();
    if (plannerState.goalFilterCourse) qs.set("course_id", plannerState.goalFilterCourse);
    if (plannerState.goalFilterExam) qs.set("exam_id", plannerState.goalFilterExam);
    if (plannerState.goalFilterFocus) qs.set("prep_focus", plannerState.goalFilterFocus);
    if (plannerState.goalHorizon === "today") {
      qs.set("date_from", today);
      qs.set("date_to", today);
    } else if (plannerState.goalHorizon === "week") {
      const ws = mondayIso(today);
      qs.set("date_from", ws);
      qs.set("date_to", addDays(ws, 6));
    } else if (plannerState.goalHorizon === "two_weeks") {
      const ws = mondayIso(today);
      qs.set("date_from", ws);
      qs.set("date_to", addDays(ws, 13));
    }
    const res = await api(`/api/planner/goals?${qs.toString()}`);
    plannerState.goals = res.goals || [];
  }

  async function loadThreadsData(preferredThreadId = null) {
    const res = await api("/api/planner/threads");
    plannerState.threads = res.threads || [];
    if (preferredThreadId && plannerState.threads.some((t) => t.id === preferredThreadId)) {
      plannerState.activeThreadId = preferredThreadId;
    } else if (!plannerState.activeThreadId || !plannerState.threads.some((t) => t.id === plannerState.activeThreadId)) {
      plannerState.activeThreadId = plannerState.threads[0]?.id || null;
    }
    if (plannerState.activeThreadId) {
      await loadActiveThreadMessages(plannerState.activeThreadId);
    } else {
      plannerState.activeThread = null;
      plannerState.messages = [];
    }
  }

  async function loadActiveThreadMessages(threadId) {
    if (!threadId) {
      plannerState.activeThread = null;
      plannerState.messages = [];
      return;
    }
    const res = await api(`/api/planner/threads/${threadId}/messages`);
    plannerState.activeThread = res.thread;
    plannerState.messages = res.messages || [];
  }

  // -------------------------------------------------------------------------
  // Navigation & Shell Rendering
  // -------------------------------------------------------------------------

  async function open(subTab = null, opts = {}) {
    if (!plannerState.memoryHydrated) {
      plannerState.memoryHydrated = true;
      const mem = window.TeoTabMemory?.getPlanner?.();
      if (mem) {
        if (!subTab && ["calendar", "goals", "chat"].includes(mem.activeTab)) {
          plannerState.activeTab = mem.activeTab;
        }
        if (!opts.threadId && !plannerState.activeThreadId && mem.activeThreadId) {
          plannerState.activeThreadId = mem.activeThreadId;
        }
        if (mem.calMode === "week" || mem.calMode === "month") {
          plannerState.calMode = mem.calMode;
        }
      }
    }
    if (subTab && ["calendar", "goals", "chat"].includes(subTab)) {
      plannerState.activeTab = subTab;
    }
    showView("planner");
    const effectiveThreadId = opts.threadId || plannerState.activeThreadId;
    if (opts.updateHash !== false) {
      const suffix =
        plannerState.activeTab === "chat" && effectiveThreadId
          ? `planner/chat/${encodeURIComponent(effectiveThreadId)}`
          : `planner/${plannerState.activeTab}`;
      updateUrlHash(suffix);
    }
    try {
      await loadBasePlannerData();
      if (plannerState.activeTab === "calendar") {
        await loadCalendarData();
      } else if (plannerState.activeTab === "goals") {
        await loadGoalsData();
      } else if (plannerState.activeTab === "chat") {
        await loadThreadsData(effectiveThreadId);
      }
      renderPlannerShell();
      refreshSidebarWidget();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function switchSubTab(tabName) {
    plannerState.activeTab = tabName;
    const suffix =
      tabName === "chat" && plannerState.activeThreadId
        ? `planner/chat/${encodeURIComponent(plannerState.activeThreadId)}`
        : `planner/${tabName}`;
    updateUrlHash(suffix);
    try {
      if (tabName === "calendar") await loadCalendarData();
      else if (tabName === "goals") await loadGoalsData();
      else if (tabName === "chat") await loadThreadsData(plannerState.activeThreadId);
      renderPlannerShell();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderPlannerShell() {
    const root = rootEl();
    if (!root) return;
    window.TeoTabMemory?.savePlanner?.({
      activeTab: plannerState.activeTab,
      activeThreadId: plannerState.activeThreadId,
      calMode: plannerState.calMode,
    });
    const activeSem = plannerState.summary?.active_semester;
    const semBadge = activeSem
      ? `<span class="badge badge-accent">${escapeHtml(activeSem.name)} · ${escapeHtml(formatDateShort(activeSem.start_date))} – ${escapeHtml(formatDateShort(activeSem.end_date))}</span>`
      : `<span class="badge badge-muted">Nessun semestre attivo</span>`;
    const todayTodo = Number(plannerState.summary?.today_goals_todo || 0);
    const prof = plannerState.profile || {};
    const profSummary = `${prof.lecture_day_hours ?? 2.5}h / ${prof.free_day_hours ?? 6}h`;
    const gStat = plannerState.googleStatus;
    const gDotClass = !gStat?.connected
      ? "is-disconnected"
      : gStat.last_error || gStat.auth_error_paused
        ? "is-error"
        : "is-connected";
    const evCnt = Number(gStat?.linked_events_count || 0);
    const taskCnt = Number(gStat?.linked_tasks_count || 0);
    const evWord = evCnt === 1 ? "evento" : "eventi";
    const gBtnTitle = gStat?.connected
      ? `Account Google collegato · ${evCnt} ${evWord}, ${taskCnt} task`
      : "Collega Google Calendar e Google Tasks";
    const gHeaderMeta = gStat?.connected
      ? `<span class="badge badge-muted planner-g-meta"><span class="google-status-dot ${gDotClass}" aria-hidden="true"></span><span>Account Google collegato · ${evCnt} ${evWord}, ${taskCnt} task</span></span>`
      : "";
    const semOnboarding = !activeSem
      ? `<div class="planner-onboarding-banner">
           <span><strong>Nessun semestre attivo</strong> · Configura orario lezioni per bilanciare automaticamente il piano di studio.</span>
           <button type="button" id="btn-pl-onboarding-sem" class="btn btn-secondary btn-xs">Configura</button>
         </div>`
      : "";

    root.innerHTML = `
      <header class="course-header planner-header">
        <div class="course-header-info">
          <div class="course-eyebrow">
            ${gHeaderMeta || semBadge}
            <span class="badge badge-muted">Ritmo studio: ${escapeHtml(profSummary)}</span>
          </div>
          <h1>Calendario &amp; Piano Studio</h1>
          <p class="muted">Gestisci semestri, orario lezioni, esami (Scritto e Orale), obiettivi giornalieri/settimanali e pianificazione con l'AI.</p>
        </div>
        <div class="course-header-actions planner-header-compact">
          <button type="button" id="btn-pl-new-exam" class="btn btn-primary btn-sm">
            <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
            <span>Nuovo esame</span>
          </button>
          ${
            gStat?.connected
              ? `<button type="button" id="btn-pl-google-sync-quick" class="btn btn-secondary btn-sm" title="${escapeHtml(gBtnTitle)}">Sync Google</button>`
              : `<button type="button" id="btn-pl-google-primary" class="btn btn-secondary btn-sm" title="${escapeHtml(gBtnTitle)}">Collega Google</button>`
          }
          <details class="planner-more-details">
            <summary class="btn btn-secondary btn-sm">Impostazioni &amp; Export ▾</summary>
            <div class="course-overflow-menu planner-more-menu" role="menu">
              <button type="button" id="btn-pl-semesters" class="overflow-item">Semestre &amp; Orario</button>
              <button type="button" id="btn-pl-profile" class="overflow-item">Preferenze studio</button>
              <button type="button" id="btn-pl-google" class="overflow-item" title="${escapeHtml(gBtnTitle)}">
                <span class="google-status-dot ${gDotClass}" aria-hidden="true"></span>
                <span>Google Calendar</span>
              </button>
              <div class="overflow-sep"></div>
              <button type="button" id="btn-pl-export-ics" class="overflow-item">Esporta .ics</button>
              <button type="button" id="btn-pl-export-obs" class="overflow-item">Salva su Obsidian</button>
            </div>
          </details>
        </div>
      </header>
      ${semOnboarding}

      <nav class="tabs-bar planner-tabs-bar">
        <button type="button" class="tab-btn ${plannerState.activeTab === "calendar" ? "active" : ""}" data-planner-tab="calendar">
          <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
          <span>Calendario</span>
        </button>
        <button type="button" class="tab-btn ${plannerState.activeTab === "goals" ? "active" : ""}" data-planner-tab="goals">
          <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 11 12 14 22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>
          <span>Obiettivi</span>
          <span id="planner-tab-goals-count" class="tab-count">${todayTodo}</span>
        </button>
        <button type="button" class="tab-btn ${plannerState.activeTab === "chat" ? "active" : ""}" data-planner-tab="chat">
          <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
          <span>Chat Strategica</span>
        </button>
      </nav>

      <div id="planner-tab-body"></div>
    `;

    root.querySelectorAll(".planner-tabs-bar .tab-btn").forEach((btn) => {
      btn.onclick = () => switchSubTab(btn.dataset.plannerTab);
    });
    $("btn-pl-new-exam").onclick = () => openExamModal(null, plannerState.selectedDate);
    $("btn-pl-semesters").onclick = () => openSemesterManagerModal();
    $("btn-pl-onboarding-sem")?.addEventListener("click", () => openSemesterManagerModal());
    $("btn-pl-profile").onclick = () => openStudyProfileModal();
    $("btn-pl-google").onclick = () => openGoogleSyncModal();
    $("btn-pl-google-primary")?.addEventListener("click", () => openGoogleSyncModal());
    const quickSyncBtn = $("btn-pl-google-sync-quick");
    if (quickSyncBtn) {
      quickSyncBtn.onclick = () => runGoogleSyncNow(quickSyncBtn);
    }
    $("btn-pl-export-ics").onclick = () => openIcsExportModal();
    $("btn-pl-export-obs").onclick = () => openObsidianExportModal();

    const body = $("planner-tab-body");
    if (plannerState.activeTab === "calendar") {
      renderCalendarTab(body);
    } else if (plannerState.activeTab === "goals") {
      renderGoalsTab(body);
    } else {
      renderStrategicChatTab(body);
    }
  }

  // -------------------------------------------------------------------------
  // SUB-TAB 1: CALENDARIO (Mese + Settimana + Agenda & Countdown Esami)
  // -------------------------------------------------------------------------

  function renderCalendarTab(container) {
    const data = plannerState.calendarData || {
      semesters: [],
      breaks: [],
      occurrences: [],
      skipped_occurrences: [],
      exams: [],
      daily_goals: [],
      weekly_goals: [],
    };
    const anchor = parseLocalDate(plannerState.anchorDate);
    let periodLabel = `${MONTHS_IT[anchor.getMonth()]} ${anchor.getFullYear()}`;
    if (plannerState.calMode === "week") {
      const ws = mondayIso(plannerState.anchorDate);
      const we = addDays(ws, 6);
      periodLabel = `${formatDateShort(ws)} – ${formatDateShort(we)} ${parseLocalDate(we).getFullYear()}`;
    }

    const courseOpts = (state.courses || [])
      .map(
        (c) =>
          `<option value="${escapeHtml(c.id)}" ${plannerState.filterCourseId === c.id ? "selected" : ""}>${escapeHtml(c.name)}</option>`
      )
      .join("");

    container.innerHTML = `
      <div class="planner-cal-toolbar card">
        <div class="row-gap wrap">
          <div class="planner-nav-group">
            <button type="button" id="btn-cal-prev" class="btn btn-secondary btn-sm" title="Periodo precedente">←</button>
            <button type="button" id="btn-cal-today" class="btn btn-secondary btn-sm">Oggi</button>
            <button type="button" id="btn-cal-next" class="btn btn-secondary btn-sm" title="Periodo successivo">→</button>
          </div>
          <h2 class="planner-period-title">${escapeHtml(periodLabel)}</h2>
        </div>
        <div class="row-gap wrap">
          <div class="status-pills" role="group" aria-label="Vista calendario">
            <button type="button" class="status-pill ${plannerState.calMode === "month" ? "active" : ""}" data-cal-mode="month">Mese</button>
            <button type="button" class="status-pill ${plannerState.calMode === "week" ? "active" : ""}" data-cal-mode="week">Settimana</button>
          </div>
          <select id="cal-course-filter" class="input input-sm">
            <option value="">Tutti i corsi</option>
            ${courseOpts}
          </select>
          <div class="planner-layer-chips">
            <button type="button" class="exam-chip ${plannerState.showLessons ? "active" : ""}" data-layer="lessons">Lezioni</button>
            <button type="button" class="exam-chip ${plannerState.showExams ? "active" : ""}" data-layer="exams">Esami</button>
            <button type="button" class="exam-chip ${plannerState.showGoals ? "active" : ""}" data-layer="goals">Obiettivi</button>
          </div>
        </div>
      </div>

      <div class="planner-cal-layout">
        <div id="planner-cal-main" class="planner-cal-main card"></div>
        <aside id="planner-cal-agenda" class="planner-cal-agenda"></aside>
      </div>
    `;

    $("btn-cal-prev").onclick = async () => {
      if (plannerState.calMode === "week") {
        plannerState.anchorDate = addDays(plannerState.anchorDate, -7);
      } else {
        const d = parseLocalDate(plannerState.anchorDate);
        d.setMonth(d.getMonth() - 1, 1);
        plannerState.anchorDate = toIsoDate(d);
      }
      await loadCalendarData();
      renderCalendarTab(container);
    };
    $("btn-cal-next").onclick = async () => {
      if (plannerState.calMode === "week") {
        plannerState.anchorDate = addDays(plannerState.anchorDate, 7);
      } else {
        const d = parseLocalDate(plannerState.anchorDate);
        d.setMonth(d.getMonth() + 1, 1);
        plannerState.anchorDate = toIsoDate(d);
      }
      await loadCalendarData();
      renderCalendarTab(container);
    };
    $("btn-cal-today").onclick = async () => {
      const today = toIsoDate(new Date());
      plannerState.anchorDate = today;
      plannerState.selectedDate = today;
      await loadCalendarData();
      renderCalendarTab(container);
    };
    container.querySelectorAll("[data-cal-mode]").forEach((btn) => {
      btn.onclick = async () => {
        plannerState.calMode = btn.dataset.calMode;
        await loadCalendarData();
        renderCalendarTab(container);
      };
    });
    $("cal-course-filter").onchange = async (e) => {
      plannerState.filterCourseId = e.target.value;
      await loadCalendarData();
      renderCalendarTab(container);
    };
    container.querySelectorAll("[data-layer]").forEach((btn) => {
      btn.onclick = () => {
        const layer = btn.dataset.layer;
        if (layer === "lessons") plannerState.showLessons = !plannerState.showLessons;
        if (layer === "exams") plannerState.showExams = !plannerState.showExams;
        if (layer === "goals") plannerState.showGoals = !plannerState.showGoals;
        renderCalendarTab(container);
      };
    });

    const mainEl = $("planner-cal-main");
    if (plannerState.calMode === "week") {
      renderWeekGrid(mainEl, data);
    } else {
      renderMonthGrid(mainEl, data);
    }
    renderAgendaAndCountdown($("planner-cal-agenda"), data);
  }

  function isDateInAnySemester(iso, semesters) {
    return (semesters || []).some((s) => iso >= s.start_date && iso <= s.end_date);
  }

  function findBreakForDate(iso, breaks) {
    return (breaks || []).find((b) => iso >= b.start_date && iso <= b.end_date) || null;
  }

  function renderMonthGrid(el, data) {
    const { start, end } = getVisibleCalendarBounds();
    const today = toIsoDate(new Date());
    const anchorMonth = parseLocalDate(plannerState.anchorDate).getMonth();

    const occByDay = new Map();
    if (plannerState.showLessons) {
      for (const o of data.occurrences || []) {
        if (!occByDay.has(o.date)) occByDay.set(o.date, []);
        occByDay.get(o.date).push(o);
      }
    }
    const examsByDay = new Map();
    if (plannerState.showExams) {
      for (const ex of data.exams || []) {
        if (!examsByDay.has(ex.exam_date)) examsByDay.set(ex.exam_date, []);
        examsByDay.get(ex.exam_date).push(ex);
      }
    }
    const goalsByDay = new Map();
    if (plannerState.showGoals) {
      for (const g of data.daily_goals || []) {
        if (!goalsByDay.has(g.target_date)) goalsByDay.set(g.target_date, []);
        goalsByDay.get(g.target_date).push(g);
      }
    }

    const headHtml = WEEKDAYS_SHORT.map((w) => `<div class="cal-month-dow">${w}</div>`).join("");
    const cells = [];
    let cur = start;
    while (cur <= end) {
      const d = parseLocalDate(cur);
      const isOther = d.getMonth() !== anchorMonth;
      const isToday = cur === today;
      const isSel = cur === plannerState.selectedDate;
      const inSem = isDateInAnySemester(cur, data.semesters);
      const brk = findBreakForDate(cur, data.breaks);

      const dayExams = examsByDay.get(cur) || [];
      const dayOccs = occByDay.get(cur) || [];
      const dayGoals = goalsByDay.get(cur) || [];

      const pills = [];
      for (const ex of dayExams.slice(0, 2)) {
        pills.push(
          `<div class="cal-pill cal-pill-exam exam-type-${escapeHtml(ex.exam_type)}" title="${escapeHtml(`${ex.course_name} · ${ex.exam_type_label}: ${ex.title}`)}">
            <span class="cal-pill-tag">${escapeHtml(ex.exam_type_label.slice(0, 3).toUpperCase())}</span>
            <span class="cal-pill-text">${escapeHtml(ex.course_name)}</span>
          </div>`
        );
      }
      const remainingSlots = Math.max(0, 3 - pills.length);
      for (const o of dayOccs.slice(0, remainingSlots)) {
        pills.push(
          `<div class="cal-pill cal-pill-lesson" style="--pill-color:${escapeHtml(o.color || "#38bdf8")}" title="${escapeHtml(`${o.start_time}-${o.end_time} ${o.course_name}`)}">
            <span class="cal-pill-time">${escapeHtml(o.start_time)}</span>
            <span class="cal-pill-text">${escapeHtml(o.course_name)}</span>
          </div>`
        );
      }
      const goalSlots = Math.max(0, 3 - pills.length);
      const shownGoals = dayGoals.slice(0, goalSlots);
      for (const g of shownGoals) {
        const prefix = g.status === "done" ? "✓ " : "";
        pills.push(
          `<div class="cal-pill cal-pill-goal ${g.status === "done" ? "is-done" : ""}" title="${escapeHtml(`${g.course_name ? g.course_name + " · " : ""}${g.title}`)}">
            <span class="cal-pill-text">${escapeHtml(prefix + g.title)}</span>
          </div>`
        );
      }
      const hiddenCount = dayExams.length + dayOccs.length + dayGoals.length - pills.length;
      const goalsDot =
        dayGoals.length > 0
          ? `<span class="cal-day-goals-pill" title="${dayGoals.filter((g) => g.status === "done").length}/${dayGoals.length} obiettivi">✓ ${dayGoals.filter((g) => g.status === "done").length}/${dayGoals.length}</span>`
          : "";
      const breakTag = brk ? `<div class="cal-break-chip" title="${escapeHtml(brk.label)}">${escapeHtml(brk.label)}</div>` : "";

      const cls = [
        "cal-day-cell",
        isOther ? "is-other-month" : "",
        isToday ? "is-today" : "",
        isSel ? "is-selected" : "",
        inSem ? "in-semester" : "",
        brk ? "is-break" : "",
      ]
        .filter(Boolean)
        .join(" ");

      cells.push(`
        <button type="button" class="${cls}" data-day="${cur}">
          <div class="cal-day-head">
            <span class="cal-day-num">${d.getDate()}</span>
            ${goalsDot}
          </div>
          ${breakTag}
          <div class="cal-day-pills">
            ${pills.join("")}
            ${hiddenCount > 0 ? `<div class="cal-pill-more">+${hiddenCount} altri</div>` : ""}
          </div>
        </button>
      `);
      cur = addDays(cur, 1);
    }

    el.innerHTML = `
      <div class="cal-month-head">${headHtml}</div>
      <div class="cal-month-grid">${cells.join("")}</div>
    `;

    el.querySelectorAll(".cal-day-cell").forEach((cell) => {
      cell.onclick = () => {
        plannerState.selectedDate = cell.dataset.day;
        el.querySelectorAll(".cal-day-cell.is-selected").forEach((c) => c.classList.remove("is-selected"));
        cell.classList.add("is-selected");
        renderAgendaAndCountdown($("planner-cal-agenda"), data);
      };
    });
  }

  function renderWeekGrid(el, data) {
    const weekStart = mondayIso(plannerState.anchorDate);
    const today = toIsoDate(new Date());
    const days = Array.from({ length: 7 }, (_, i) => addDays(weekStart, i));

    // Determine hour bounds dynamically (at least 08..20)
    let minHour = 8;
    let maxHour = 20;
    const timedEvents = [];
    if (plannerState.showLessons) {
      for (const o of data.occurrences || []) {
        const sMin = timeToMinutes(o.start_time);
        const eMin = Math.max(sMin + 30, timeToMinutes(o.end_time));
        minHour = Math.min(minHour, Math.floor(sMin / 60));
        maxHour = Math.max(maxHour, Math.ceil(eMin / 60));
        timedEvents.push({ kind: "lesson", date: o.date, sMin, eMin, raw: o });
      }
    }
    if (plannerState.showExams) {
      for (const ex of data.exams || []) {
        if (ex.start_time) {
          const sMin = timeToMinutes(ex.start_time);
          const eMin = ex.end_time ? Math.max(sMin + 45, timeToMinutes(ex.end_time)) : sMin + 120;
          minHour = Math.min(minHour, Math.floor(sMin / 60));
          maxHour = Math.max(maxHour, Math.ceil(eMin / 60));
          timedEvents.push({ kind: "exam", date: ex.exam_date, sMin, eMin, raw: ex });
        }
      }
    }
    minHour = Math.max(6, minHour);
    maxHour = Math.min(23, maxHour);
    const totalHours = Math.max(8, maxHour - minHour);
    const pxPerHour = 52;
    const gridHeight = totalHours * pxPerHour;

    // Weekly goals banner
    const weekGoals = (data.weekly_goals || []).filter((g) => g.week_start === weekStart);
    const weekGoalsHtml =
      weekGoals.length === 0
        ? `<span class="muted small">Nessun obiettivo settimanale per questa settimana.</span>`
        : weekGoals
            .map(
              (g) => `
              <label class="cal-week-goal-chip ${g.status === "done" ? "is-done" : ""}">
                <input type="checkbox" class="cal-inline-goal-chk" data-goal-id="${escapeHtml(g.id)}" ${g.status === "done" ? "checked" : ""} />
                <span class="prep-badge prep-${escapeHtml(g.prep_focus)}">${escapeHtml(PREP_FOCUS_LABELS[g.prep_focus] || g.prep_focus)}</span>
                <span>${escapeHtml(g.title)}</span>
              </label>`
            )
            .join("");

    // Day headers + all-day strip (all-day exams, breaks, daily goals)
    const dayHeadCells = days
      .map((iso, i) => {
        const d = parseLocalDate(iso);
        const isToday = iso === today;
        const isSel = iso === plannerState.selectedDate;
        const brk = findBreakForDate(iso, data.breaks);
        const allDayExams = plannerState.showExams
          ? (data.exams || []).filter((ex) => ex.exam_date === iso && !ex.start_time)
          : [];
        const dayGoals = plannerState.showGoals
          ? (data.daily_goals || []).filter((g) => g.target_date === iso)
          : [];
        const chips = [];
        if (brk) chips.push(`<div class="cal-break-chip">${escapeHtml(brk.label)}</div>`);
        for (const ex of allDayExams) {
          chips.push(
            `<button type="button" class="cal-pill cal-pill-exam exam-type-${escapeHtml(ex.exam_type)} cal-week-exam-btn" data-exam-id="${escapeHtml(ex.id)}">
              <span class="cal-pill-tag">${escapeHtml(ex.exam_type_label.slice(0, 3).toUpperCase())}</span>
              <span class="cal-pill-text">${escapeHtml(ex.course_name)}</span>
            </button>`
          );
        }
        for (const g of dayGoals.slice(0, 3)) {
          chips.push(
            `<label class="cal-week-daily-chip ${g.status === "done" ? "is-done" : ""}" title="${escapeHtml(g.title)}">
              <input type="checkbox" class="cal-inline-goal-chk" data-goal-id="${escapeHtml(g.id)}" ${g.status === "done" ? "checked" : ""} />
              <span class="cal-pill-text">${escapeHtml(g.title)}</span>
            </label>`
          );
        }
        if (dayGoals.length > 3) {
          chips.push(`<div class="cal-pill-more">+${dayGoals.length - 3} obiettivi</div>`);
        }
        const dayMinutes = dayGoals.reduce((sum, g) => sum + (Number(g.estimated_minutes) || 0), 0);
        const dayHours = dayMinutes > 0 ? Math.round((dayMinutes / 60) * 10) / 10 : 0;
        const targetCap = Number(plannerState.profile?.free_day_hours || 6);
        const loadPct = Math.min(100, Math.round((dayHours / Math.max(1, targetCap)) * 100));
        return `
          <div class="cal-week-day-head ${isToday ? "is-today" : ""} ${isSel ? "is-selected" : ""}" data-day="${iso}">
            <div class="cal-week-day-title">
              <span>${WEEKDAYS_SHORT[i]}</span>
              <span class="cal-day-num">${d.getDate()}</span>
            </div>
            ${dayGoals.length ? `<div class="cal-week-load" title="Carico stimato ${dayHours}h / ${targetCap}h"><div class="cal-week-load-meta"><span>Carico</span><span>${dayHours}h / ${targetCap}h</span></div><div class="cal-week-load-bar"><div style="width:${loadPct}%"></div></div></div>` : ""}
            <div class="cal-week-allday">${chips.join("")}</div>
          </div>
        `;
      })
      .join("");

    // Hour labels
    const hoursHtml = Array.from({ length: totalHours }, (_, i) => {
      const h = minHour + i;
      return `<div class="cal-week-hour-label" style="height:${pxPerHour}px">${String(h).padStart(2, "0")}:00</div>`;
    }).join("");

    // Columns with positioned blocks
    const dayColsHtml = days
      .map((iso) => {
        const isToday = iso === today;
        const brk = findBreakForDate(iso, data.breaks);
        const colEvents = timedEvents
          .filter((ev) => ev.date === iso)
          .sort((a, b) => a.sMin - b.sMin);

        // Simple overlap lane assignment
        const lanes = [];
        for (const ev of colEvents) {
          let placed = false;
          for (let li = 0; li < lanes.length; li++) {
            if (lanes[li][lanes[li].length - 1].eMin <= ev.sMin) {
              lanes[li].push(ev);
              ev._lane = li;
              placed = true;
              break;
            }
          }
          if (!placed) {
            ev._lane = lanes.length;
            lanes.push([ev]);
          }
        }
        const laneCount = Math.max(1, lanes.length);

        const blocksHtml = colEvents
          .map((ev) => {
            const top = ((ev.sMin - minHour * 60) / 60) * pxPerHour;
            const height = Math.max(26, ((ev.eMin - ev.sMin) / 60) * pxPerHour - 2);
            const widthPct = 100 / laneCount;
            const leftPct = ev._lane * widthPct;
            if (ev.kind === "exam") {
              const ex = ev.raw;
              return `
                <button type="button" class="cal-week-block is-exam exam-type-${escapeHtml(ex.exam_type)}"
                  data-exam-id="${escapeHtml(ex.id)}"
                  style="top:${top}px;height:${height}px;left:calc(${leftPct}% + 2px);width:calc(${widthPct}% - 4px);">
                  <div class="cal-block-time">${escapeHtml(ex.start_time)}${ex.end_time ? "–" + escapeHtml(ex.end_time) : ""} · ${escapeHtml(ex.exam_type_label.toUpperCase())}</div>
                  <div class="cal-block-title">${escapeHtml(ex.course_name)}</div>
                  <div class="cal-block-sub">${escapeHtml(ex.title)}${ex.location ? " · " + escapeHtml(ex.location) : ""}</div>
                </button>`;
            }
            const o = ev.raw;
            return `
              <button type="button" class="cal-week-block is-lesson"
                data-occ-id="${escapeHtml(o.occurrence_id)}"
                style="--block-color:${escapeHtml(o.color || "#38bdf8")};top:${top}px;height:${height}px;left:calc(${leftPct}% + 2px);width:calc(${widthPct}% - 4px);">
                <div class="cal-block-time">${escapeHtml(o.start_time)}–${escapeHtml(o.end_time)}</div>
                <div class="cal-block-title">${escapeHtml(o.course_name)}</div>
                ${o.location ? `<div class="cal-block-sub">${escapeHtml(o.location)}</div>` : ""}
              </button>`;
          })
          .join("");

        const hourLines = Array.from({ length: totalHours }, (_, i) =>
          `<div class="cal-week-slot-line" style="top:${i * pxPerHour}px"></div>`
        ).join("");

        return `
          <div class="cal-week-col ${isToday ? "is-today" : ""} ${brk ? "is-break" : ""}" data-day="${iso}" style="height:${gridHeight}px">
            ${hourLines}
            ${blocksHtml}
          </div>
        `;
      })
      .join("");

    const todayIsoWeek = toIsoDate(new Date());
    const nextExamWeek = (plannerState.allExams || [])
      .filter((ex) => ex.status === "pianificato" && ex.exam_date >= todayIsoWeek)
      .sort((a, b) => a.exam_date.localeCompare(b.exam_date))[0];
    const weekExamStrip = nextExamWeek
      ? `<div class="cal-week-exam-strip">
           <span class="badge badge-warning mono">${Math.max(0, Number(nextExamWeek.days_left) || 0)}g</span>
           <div class="cal-week-exam-copy">
             <strong>${escapeHtml(nextExamWeek.title)} · ${escapeHtml(nextExamWeek.course_name || "")}</strong>
             <span>${escapeHtml(nextExamWeek.exam_type_label || nextExamWeek.exam_type || "Esame")} · ${escapeHtml(formatDateShort(nextExamWeek.exam_date))}${nextExamWeek.start_time ? ` · Ore ${escapeHtml(nextExamWeek.start_time)}` : ""}</span>
           </div>
           <button type="button" class="btn btn-secondary btn-xs" id="btn-week-open-exam" data-exam-id="${escapeHtml(nextExamWeek.id)}">Dettagli</button>
         </div>`
      : "";

    el.innerHTML = `
      ${weekExamStrip}
      <div class="cal-week-goals-bar">
        <div class="cal-week-goals-head">
          <span class="cal-week-goals-kicker">OBIETTIVI SETTIMANA (${escapeHtml(formatDateShort(weekStart))})</span>
          <button type="button" id="btn-week-add-goal" class="btn btn-ghost btn-xs">+ Obiettivo settimanale</button>
        </div>
        <div class="cal-week-goals-chips">${weekGoalsHtml}</div>
      </div>

      <div class="cal-week-scroll">
        <div class="cal-week-header-row">
          <div class="cal-week-gutter-head">Ora</div>
          ${dayHeadCells}
        </div>
        <div class="cal-week-body-row">
          <div class="cal-week-hours" style="height:${gridHeight}px">${hoursHtml}</div>
          ${dayColsHtml}
        </div>
      </div>
    `;

    $("btn-week-add-goal").onclick = () =>
      openGoalModal(null, { granularity: "weekly", week_start: weekStart });
    $("btn-week-open-exam")?.addEventListener("click", (e) => {
      const ex = (plannerState.allExams || []).find((x) => x.id === e.currentTarget.dataset.examId);
      if (ex) openExamModal(ex);
    });

    el.querySelectorAll(".cal-week-day-head, .cal-week-col").forEach((node) => {
      node.addEventListener("click", (e) => {
        if (e.target.closest("button, input, label")) return;
        plannerState.selectedDate = node.dataset.day;
        renderAgendaAndCountdown($("planner-cal-agenda"), data);
      });
    });

    el.querySelectorAll(".cal-week-block.is-lesson").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const occ = (data.occurrences || []).find((o) => o.occurrence_id === btn.dataset.occId);
        if (occ) openOccurrenceActionModal(occ);
      };
    });

    el.querySelectorAll(".cal-week-block.is-exam, .cal-week-exam-btn").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const ex = (data.exams || []).find((x) => x.id === btn.dataset.examId);
        if (ex) openExamModal(ex);
      };
    });

    el.querySelectorAll(".cal-inline-goal-chk").forEach((chk) => {
      chk.onchange = async () => {
        await toggleGoalStatus(chk.dataset.goalId, chk.checked ? "done" : "todo");
      };
    });
  }

  function renderAgendaAndCountdown(panel, data) {
    if (!panel) return;
    const sel = plannerState.selectedDate;
    const dayExams = (data.exams || []).filter((ex) => ex.exam_date === sel);
    const dayOccs = (data.occurrences || []).filter((o) => o.date === sel);
    const daySkipped = (data.skipped_occurrences || []).filter((o) => o.date === sel);
    const dayGoals = (data.daily_goals || []).filter((g) => g.target_date === sel);
    const dayBreak = findBreakForDate(sel, data.breaks);

    const today = toIsoDate(new Date());
    const upcomingExams = (plannerState.allExams || [])
      .filter((ex) => ex.status === "pianificato" && ex.exam_date >= today)
      .sort((a, b) => a.exam_date.localeCompare(b.exam_date));
    const examsById = new Map((plannerState.allExams || []).map((e) => [e.id, e]));

    const dayBreakHtml = dayBreak
      ? `<div class="planner-agenda-break">🏖️ Pausa didattica: <strong>${escapeHtml(dayBreak.label)}</strong></div>`
      : "";

    const dayExamsHtml = dayExams
      .map(
        (ex) => `
        <div class="planner-agenda-item is-exam exam-type-${escapeHtml(ex.exam_type)}">
          <div class="row-between">
            <span class="exam-type-badge exam-type-${escapeHtml(ex.exam_type)}">${escapeHtml(ex.exam_type_label)}</span>
            <span class="muted small">${escapeHtml(ex.start_time || "Tutto il giorno")}</span>
          </div>
          <div class="planner-agenda-title">${escapeHtml(ex.course_name)} — ${escapeHtml(ex.title)}</div>
          ${ex.location ? `<div class="muted small">Aula: ${escapeHtml(ex.location)}</div>` : ""}
          <div class="row-gap" style="margin-top:6px;">
            <button type="button" class="btn btn-primary btn-xs btn-plan-for-exam" data-exam-id="${escapeHtml(ex.id)}">Organizza studio →</button>
            <button type="button" class="btn btn-ghost btn-xs btn-edit-exam" data-exam-id="${escapeHtml(ex.id)}">Modifica</button>
          </div>
        </div>`
      )
      .join("");

    const dayOccsHtml = dayOccs
      .map(
        (o) => `
        <div class="planner-agenda-item is-lesson" style="--item-color:${escapeHtml(o.color || "#38bdf8")}">
          <div class="row-between">
            <span class="planner-agenda-time">${escapeHtml(o.start_time)}–${escapeHtml(o.end_time)}</span>
            <span class="badge badge-muted">${escapeHtml(LESSON_TYPE_LABELS[o.lesson_type] || o.lesson_type)}</span>
          </div>
          <div class="planner-agenda-title">${escapeHtml(o.course_name)}</div>
          ${o.location || o.notes ? `<div class="muted small">${escapeHtml([o.location, o.notes].filter(Boolean).join(" · "))}</div>` : ""}
          <div class="row-gap" style="margin-top:5px;">
            ${
              o.is_exception && o.exception_id
                ? `<button type="button" class="btn btn-danger-ghost btn-xs btn-del-exc" data-exc-id="${escapeHtml(o.exception_id)}">Rimuovi eccezione</button>`
                : `<button type="button" class="btn btn-ghost btn-xs btn-occ-action" data-occ-id="${escapeHtml(o.occurrence_id)}">Salta / Sposta</button>`
            }
          </div>
        </div>`
      )
      .join("");

    const daySkippedHtml = daySkipped
      .map(
        (s) => `
        <div class="planner-agenda-item is-skipped">
          <div class="row-between">
            <span class="muted small">${escapeHtml(s.start_time)}–${escapeHtml(s.end_time)}</span>
            <span class="badge badge-muted">${s.action === "move" ? `Spostata al ${escapeHtml(formatDateShort(s.new_date))}` : "Saltata"}</span>
          </div>
          <div class="planner-agenda-title muted" style="text-decoration:line-through">${escapeHtml(s.course_name)}</div>
          <button type="button" class="btn btn-ghost btn-xs btn-del-exc" data-exc-id="${escapeHtml(s.exception_id)}">Ripristina lezione</button>
        </div>`
      )
      .join("");

    const dayGoalsHtml = dayGoals
      .map((g) => {
        const isGeneric = !g.prep_focus || g.prep_focus === "generale";
        const badgeLabel = isGeneric && g.course_name
          ? (g.course_name.length > 16 ? `${g.course_name.slice(0, 14)}…` : g.course_name)
          : (PREP_FOCUS_LABELS[g.prep_focus] || g.prep_focus);
        return `
        <div class="planner-agenda-goal ${g.status === "done" ? "is-done" : ""}">
          <label class="planner-goal-check-row">
            <input type="checkbox" class="agenda-goal-chk" data-goal-id="${escapeHtml(g.id)}" ${g.status === "done" ? "checked" : ""} />
            <span class="planner-agenda-goal-text">
              <span class="prep-badge prep-${escapeHtml(g.prep_focus)}">${escapeHtml(badgeLabel)}</span>
              <strong>${escapeHtml(g.title)}</strong>
              ${g.estimated_minutes ? `<span class="muted small"> · ${escapeHtml(formatDurationMinutes(g.estimated_minutes))}</span>` : ""}
            </span>
          </label>
        </div>`;
      })
      .join("");

    const dayEmpty =
      !dayExamsHtml && !dayOccsHtml && !daySkippedHtml && !dayGoalsHtml && !dayBreakHtml
        ? '<div class="muted small">Nessun evento per questo giorno.</div>'
        : "";

    const countdownHtml =
      upcomingExams.length === 0
        ? '<div class="muted small">Nessun esame futuro pianificato. Premi <strong>+ Nuovo esame</strong> per aggiungere scritto e orale delle tue materie.</div>'
        : upcomingExams
            .map((ex) => {
              const linked = ex.linked_exam_id ? examsById.get(ex.linked_exam_id) : null;
              const urgency =
                ex.days_left <= 3 ? "is-urgent" : ex.days_left <= 10 ? "is-soon" : "";
              return `
                <div class="planner-countdown-card exam-type-${escapeHtml(ex.exam_type)}">
                  <div class="row-between">
                    <span class="exam-type-badge exam-type-${escapeHtml(ex.exam_type)}">${escapeHtml(ex.exam_type_label)}</span>
                    <span class="planner-cd-pill ${urgency}">${escapeHtml(daysCountdownLabel(ex.days_left))}</span>
                  </div>
                  <div class="planner-cd-course">${escapeHtml(ex.course_name)}</div>
                  <div class="planner-cd-meta">${escapeHtml(ex.title)} · ${escapeHtml(formatDateShort(ex.exam_date))}${ex.start_time ? " " + escapeHtml(ex.start_time) : ""}</div>
                  ${linked ? `<div class="planner-cd-linked">↳ Collegato a ${escapeHtml(linked.exam_type_label)} (${escapeHtml(formatDateShort(linked.exam_date))})</div>` : ""}
                  <div class="planner-cd-actions">
                    <button type="button" class="btn btn-primary btn-xs btn-plan-for-exam" data-exam-id="${escapeHtml(ex.id)}">Organizza studio</button>
                    <button type="button" class="btn btn-ghost btn-xs btn-edit-exam" data-exam-id="${escapeHtml(ex.id)}">Modifica</button>
                  </div>
                </div>`;
            })
            .join("");

    panel.innerHTML = `
      <div class="card planner-agenda-card">
        <div class="planner-agenda-head">
          <div>
            <div class="planner-agenda-kicker">AGENDA DEL GIORNO</div>
            <h3>${escapeHtml(formatDateHuman(sel))}</h3>
          </div>
        </div>
        <div class="row-gap wrap" style="margin-bottom:10px;">
          <button type="button" id="btn-agenda-add-exam" class="btn btn-secondary btn-xs">+ Esame</button>
          <button type="button" id="btn-agenda-add-goal" class="btn btn-secondary btn-xs">+ Obiettivo</button>
          <button type="button" id="btn-agenda-add-extra" class="btn btn-secondary btn-xs">+ Recupero</button>
        </div>
        <div class="planner-agenda-list">
          ${dayBreakHtml}
          ${dayExamsHtml}
          ${dayOccsHtml}
          ${daySkippedHtml}
          ${dayGoalsHtml}
          ${dayEmpty}
        </div>
      </div>

      <div class="card planner-countdown-box">
        <div class="row-between" style="margin-bottom:10px;">
          <h3 style="margin:0;">Countdown Esami</h3>
          <span class="badge badge-muted">${upcomingExams.length} in programma</span>
        </div>
        <div class="planner-countdown-list">${countdownHtml}</div>
      </div>
    `;

    $("btn-agenda-add-exam").onclick = () => openExamModal(null, sel);
    $("btn-agenda-add-goal").onclick = () =>
      openGoalModal(null, { granularity: "daily", target_date: sel });
    $("btn-agenda-add-extra").onclick = () => openExtraLessonModal(sel);

    panel.querySelectorAll(".btn-edit-exam").forEach((b) => {
      b.onclick = () => {
        const ex = (plannerState.allExams || []).find((x) => x.id === b.dataset.examId);
        if (ex) openExamModal(ex);
      };
    });
    panel.querySelectorAll(".btn-plan-for-exam").forEach((b) => {
      b.onclick = () => launchStrategicChatForExam(b.dataset.examId);
    });
    panel.querySelectorAll(".btn-occ-action").forEach((b) => {
      b.onclick = () => {
        const occ = (data.occurrences || []).find((o) => o.occurrence_id === b.dataset.occId);
        if (occ) openOccurrenceActionModal(occ);
      };
    });
    panel.querySelectorAll(".btn-del-exc").forEach((b) => {
      b.onclick = async () => {
        try {
          await api(`/api/calendar/schedule-exceptions/${b.dataset.excId}`, { method: "DELETE" });
          await loadCalendarData();
          renderCalendarTab($("planner-tab-body"));
          toast("Eccezione rimossa");
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });
    panel.querySelectorAll(".agenda-goal-chk").forEach((chk) => {
      chk.onchange = async () => {
        await toggleGoalStatus(chk.dataset.goalId, chk.checked ? "done" : "todo");
      };
    });
  }

  // -------------------------------------------------------------------------
  // SUB-TAB 2: OBIETTIVI GIORNALIERI & SETTIMANALI
  // -------------------------------------------------------------------------

  async function toggleGoalStatus(goalId, nextStatus) {
    try {
      await api(`/api/planner/goals/${goalId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: nextStatus }),
      });
      await Promise.all([
        refreshSidebarWidget(),
        plannerState.activeTab === "calendar" ? loadCalendarData() : Promise.resolve(),
        plannerState.activeTab === "goals" ? loadGoalsData() : Promise.resolve(),
      ]);
      if (isPlannerVisible()) {
        if (plannerState.activeTab === "calendar") {
          renderCalendarTab($("planner-tab-body"));
        } else if (plannerState.activeTab === "goals") {
          renderGoalsTab($("planner-tab-body"));
        }
      }
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderGoalsTab(container) {
    const allGoals = plannerState.goals || [];
    const visibleGoals = plannerState.goalShowCompleted
      ? allGoals
      : allGoals.filter((g) => g.status !== "done");

    const weeklyGoals = visibleGoals.filter((g) => g.granularity === "weekly");
    const dailyGoals = visibleGoals.filter((g) => g.granularity === "daily");

    const today = toIsoDate(new Date());
    const todayAll = allGoals.filter((g) => g.granularity === "daily" && g.target_date === today);
    const todayDone = todayAll.filter((g) => g.status === "done").length;
    const todayMins = todayAll.reduce((acc, g) => acc + (Number(g.estimated_minutes) || 0), 0);
    const scrittoTodo = allGoals.filter((g) => g.status === "todo" && g.prep_focus === "scritto").length;
    const oraleTodo = allGoals.filter((g) => g.status === "todo" && g.prep_focus === "orale").length;

    const courseOpts = (state.courses || [])
      .map(
        (c) =>
          `<option value="${escapeHtml(c.id)}" ${plannerState.goalFilterCourse === c.id ? "selected" : ""}>${escapeHtml(c.name)}</option>`
      )
      .join("");
    const examOpts = (plannerState.allExams || [])
      .map(
        (ex) =>
          `<option value="${escapeHtml(ex.id)}" ${plannerState.goalFilterExam === ex.id ? "selected" : ""}>${escapeHtml(`${ex.course_name} · ${ex.exam_type_label} (${formatDateShort(ex.exam_date)})`)}</option>`
      )
      .join("");
    const focusOpts = Object.entries(PREP_FOCUS_LABELS)
      .map(
        ([k, lbl]) =>
          `<option value="${k}" ${plannerState.goalFilterFocus === k ? "selected" : ""}>Focus: ${escapeHtml(lbl)}</option>`
      )
      .join("");

    const renderGoalCard = (g) => {
      const lessonChips = (g.lessons || [])
        .map(
          (l) =>
            `<button type="button" class="goal-lesson-link" data-course-id="${escapeHtml(l.course_id)}" data-lesson-id="${escapeHtml(l.id)}">
              ${escapeHtml(`${l.number_prefix || ""} ${l.title}`.trim())}
            </button>`
        )
        .join("");
      return `
        <div class="planner-goal-item ${g.status === "done" ? "is-done" : ""}">
          <input type="checkbox" class="goal-chk" data-goal-id="${escapeHtml(g.id)}" ${g.status === "done" ? "checked" : ""} />
          <div class="planner-goal-body">
            <div class="planner-goal-top">
              <span class="prep-badge prep-${escapeHtml(g.prep_focus)}">${escapeHtml(PREP_FOCUS_LABELS[g.prep_focus] || g.prep_focus)}</span>
              ${g.course_name ? `<span class="badge badge-muted">${escapeHtml(g.course_name)}</span>` : ""}
              ${g.exam_summary ? `<span class="exam-type-badge exam-type-${escapeHtml(g.exam_summary.exam_type)}">${escapeHtml(EXAM_TYPE_LABELS[g.exam_summary.exam_type] || g.exam_summary.exam_type)} · ${escapeHtml(formatDateShort(g.exam_summary.exam_date))}</span>` : ""}
              ${g.source === "ai_plan" ? `<span class="badge badge-accent">Piano AI</span>` : ""}
              ${g.estimated_minutes ? `<span class="muted small">⏱ ${escapeHtml(formatDurationMinutes(g.estimated_minutes))}</span>` : ""}
              ${g.start_time ? `<span class="muted small">🕒 ${escapeHtml(g.start_time)}</span>` : ""}
            </div>
            <div class="planner-goal-title">${escapeHtml(g.title)}</div>
            ${g.description ? `<div class="planner-goal-desc">${escapeHtml(g.description)}</div>` : ""}
            ${lessonChips ? `<div class="planner-goal-lessons">${lessonChips}</div>` : ""}
          </div>
          <div class="planner-goal-actions">
            <button type="button" class="btn btn-ghost btn-xs btn-edit-goal" data-goal-id="${escapeHtml(g.id)}">Modifica</button>
            <button type="button" class="btn btn-danger-ghost btn-xs btn-del-goal" data-goal-id="${escapeHtml(g.id)}">Elimina</button>
          </div>
        </div>
      `;
    };

    // Group weekly goals by week_start
    const byWeek = new Map();
    for (const g of weeklyGoals) {
      const k = g.week_start || "Senza settimana";
      if (!byWeek.has(k)) byWeek.set(k, []);
      byWeek.get(k).push(g);
    }
    const weeklyHtml =
      byWeek.size === 0
        ? '<div class="muted small">Nessun obiettivo settimanale in questo filtro. Puoi aggiungerli manualmente o generarli dalla <strong>Chat Strategica</strong>.</div>'
        : Array.from(byWeek.entries())
            .sort(([a], [b]) => a.localeCompare(b))
            .map(([wk, list]) => {
              const doneN = list.filter((x) => x.status === "done").length;
              const pct = list.length ? Math.round((doneN / list.length) * 100) : 0;
              return `
                <div class="planner-goal-group">
                  <div class="planner-goal-group-head">
                    <h4>Settimana dal ${escapeHtml(formatDateShort(wk))} (${escapeHtml(wk)})</h4>
                    <span class="badge badge-muted">${doneN}/${list.length} (${pct}%)</span>
                  </div>
                  <div class="progress-bar-wrap" style="height:5px;margin-bottom:10px;">
                    <div class="progress-bar-fill" style="width:${pct}%"></div>
                  </div>
                  <div class="planner-goal-list">${list.map(renderGoalCard).join("")}</div>
                </div>`;
            })
            .join("");

    // Separate today's goals (Hero Focus Oggi) from upcoming days
    const todayGoalsList = dailyGoals.filter((g) => g.target_date === today);
    const otherDailyGoals = dailyGoals.filter((g) => g.target_date !== today);
    const byDay = new Map();
    for (const g of otherDailyGoals) {
      const k = g.target_date || "Senza data";
      if (!byDay.has(k)) byDay.set(k, []);
      byDay.get(k).push(g);
    }
    const nextDaysHtml =
      byDay.size === 0
        ? `<div class="muted small">${plannerState.goalHorizon === "today" ? "Seleziona <strong>Questa settimana</strong> o <strong>2 settimane</strong> per vedere i giorni successivi." : "Nessun altro obiettivo giornaliero nel filtro corrente."}</div>`
        : Array.from(byDay.entries())
            .sort(([a], [b]) => a.localeCompare(b))
            .map(([dayIso, list]) => {
              const doneN = list.filter((x) => x.status === "done").length;
              const mins = list.reduce((acc, x) => acc + (Number(x.estimated_minutes) || 0), 0);
              return `
                <div class="planner-goal-group">
                  <div class="planner-goal-group-head">
                    <h4>${escapeHtml(formatDateHuman(dayIso))}</h4>
                    <div class="row-gap">
                      ${mins ? `<span class="badge badge-muted">⏱ ${escapeHtml(formatDurationMinutes(mins))}</span>` : ""}
                      <span class="badge ${doneN === list.length && list.length > 0 ? "badge-success" : "badge-muted"}">${doneN}/${list.length}</span>
                    </div>
                  </div>
                  <div class="planner-goal-list">${list.map(renderGoalCard).join("")}</div>
                </div>`;
            })
            .join("");

    const todayPct = todayAll.length > 0 ? Math.round((todayDone / todayAll.length) * 100) : 0;
    const ringCirc = 2 * Math.PI * 34;
    const ringDash = Math.round((ringCirc * todayPct) / 100);
    const prof = plannerState.profile || {};
    const profLine = `${prof.lecture_day_hours ?? 2.5}h / ${prof.free_day_hours ?? 6}h`;
    const todayListHtml =
      todayGoalsList.length === 0
        ? '<div class="goals-v2-empty muted small">Nessun obiettivo pianificato per oggi. Aggiungine uno oppure chiedi un piano al <strong>Coach Strategico</strong>.</div>'
        : `<div class="planner-goal-list">${todayGoalsList.map(renderGoalCard).join("")}</div>`;

    container.innerHTML = `
      <section class="goals-v2-hero card" aria-label="Focus Oggi">
        <div class="goals-v2-focus-summary">
          <div class="goals-v2-ring-wrap">
            <svg class="goals-v2-ring" viewBox="0 0 84 84" aria-hidden="true">
              <circle class="goals-v2-ring-track" cx="42" cy="42" r="34" fill="none" stroke-width="7"/>
              <circle class="goals-v2-ring-fill" cx="42" cy="42" r="34" fill="none" stroke-width="7" stroke-dasharray="${ringDash} ${Math.round(ringCirc)}" stroke-linecap="round" transform="rotate(-90 42 42)"/>
            </svg>
            <div class="goals-v2-ring-label">
              <strong>${todayPct}%</strong>
              <span>${todayDone}/${todayAll.length}</span>
            </div>
          </div>
          <div class="goals-v2-focus-meta">
            <div class="goals-v2-kicker">FOCUS OGGI</div>
            <h2 class="goals-v2-today-date">${escapeHtml(formatDateHuman(today))}</h2>
            <div class="goals-v2-load muted small">
              ${todayMins ? `<strong>${escapeHtml(formatDurationMinutes(todayMins))}</strong> stimati` : "Nessun blocco stimato"} · profilo ${escapeHtml(profLine)}
            </div>
            <div class="goals-v2-focus-pills">
              <span class="goals-v2-pill is-scritto">Scritto: <strong>${scrittoTodo}</strong></span>
              <span class="goals-v2-pill is-orale">Orale: <strong>${oraleTodo}</strong></span>
            </div>
          </div>
        </div>

        <div class="goals-v2-focus-list">
          <div class="row-between" style="margin-bottom:10px;">
            <h3 style="margin:0;font-size:14.5px;">Checklist di oggi</h3>
            <div class="row-gap">
              <button type="button" id="btn-goals-open-chat" class="btn btn-secondary btn-xs">Chiedi al Coach</button>
              <button type="button" id="btn-new-daily-goal" class="btn btn-primary btn-xs">+ Per oggi</button>
            </div>
          </div>
          ${todayListHtml}
        </div>
      </section>

      <div class="planner-goals-toolbar goals-v2-toolbar card">
        <div class="row-gap wrap">
          <div class="status-pills" role="group" aria-label="Orizzonte temporale">
            <button type="button" class="status-pill ${plannerState.goalHorizon === "today" ? "active" : ""}" data-horizon="today">Oggi</button>
            <button type="button" class="status-pill ${plannerState.goalHorizon === "week" ? "active" : ""}" data-horizon="week">Questa settimana</button>
            <button type="button" class="status-pill ${plannerState.goalHorizon === "two_weeks" ? "active" : ""}" data-horizon="two_weeks">2 settimane</button>
            <button type="button" class="status-pill ${plannerState.goalHorizon === "all" ? "active" : ""}" data-horizon="all">Tutti</button>
          </div>
          <select id="goal-filter-course" class="input input-sm">
            <option value="">Tutti i corsi</option>
            ${courseOpts}
          </select>
          <select id="goal-filter-exam" class="input input-sm">
            <option value="">Tutti gli esami</option>
            ${examOpts}
          </select>
          <select id="goal-filter-focus" class="input input-sm">
            <option value="">Tutti i focus</option>
            ${focusOpts}
          </select>
          <label class="checkbox-label small">
            <input type="checkbox" id="goal-show-completed" ${plannerState.goalShowCompleted ? "checked" : ""} />
            Mostra completati
          </label>
        </div>
        <button type="button" id="btn-new-goal" class="btn btn-primary btn-sm">+ Nuovo obiettivo</button>
      </div>

      <div class="goals-v2-bottom">
        <section class="card">
          <div class="row-between" style="margin-bottom:12px;">
            <h3 style="margin:0;">Prossimi Giorni</h3>
            <span class="badge badge-muted">${otherDailyGoals.length}</span>
          </div>
          ${nextDaysHtml}
        </section>

        <section class="card">
          <div class="row-between" style="margin-bottom:12px;">
            <h3 style="margin:0;">Roadmap Settimanale</h3>
            <button type="button" id="btn-new-weekly-goal" class="btn btn-secondary btn-xs">+ Settimanale</button>
          </div>
          ${weeklyHtml}
        </section>
      </div>
    `;

    $("btn-goals-open-chat")?.addEventListener("click", () => switchSubTab("chat"));

    container.querySelectorAll("[data-horizon]").forEach((b) => {
      b.onclick = async () => {
        plannerState.goalHorizon = b.dataset.horizon;
        await loadGoalsData();
        renderGoalsTab(container);
      };
    });
    $("goal-filter-course").onchange = async (e) => {
      plannerState.goalFilterCourse = e.target.value;
      await loadGoalsData();
      renderGoalsTab(container);
    };
    $("goal-filter-exam").onchange = async (e) => {
      plannerState.goalFilterExam = e.target.value;
      await loadGoalsData();
      renderGoalsTab(container);
    };
    $("goal-filter-focus").onchange = async (e) => {
      plannerState.goalFilterFocus = e.target.value;
      await loadGoalsData();
      renderGoalsTab(container);
    };
    $("goal-show-completed").onchange = (e) => {
      plannerState.goalShowCompleted = e.target.checked;
      renderGoalsTab(container);
    };
    $("btn-new-goal").onclick = () => openGoalModal(null, { granularity: "daily", target_date: today });
    $("btn-new-daily-goal").onclick = () => openGoalModal(null, { granularity: "daily", target_date: today });
    $("btn-new-weekly-goal").onclick = () =>
      openGoalModal(null, { granularity: "weekly", week_start: mondayIso(today) });

    container.querySelectorAll(".goal-chk").forEach((chk) => {
      chk.onchange = () => toggleGoalStatus(chk.dataset.goalId, chk.checked ? "done" : "todo");
    });
    container.querySelectorAll(".btn-edit-goal").forEach((b) => {
      b.onclick = () => {
        const g = allGoals.find((x) => x.id === b.dataset.goalId);
        if (g) openGoalModal(g);
      };
    });
    container.querySelectorAll(".btn-del-goal").forEach((b) => {
      b.onclick = async () => {
        try {
          await api(`/api/planner/goals/${b.dataset.goalId}`, { method: "DELETE" });
          await Promise.all([loadGoalsData(), refreshSidebarWidget()]);
          renderGoalsTab(container);
          toast("Obiettivo eliminato");
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });
    container.querySelectorAll(".goal-lesson-link").forEach((btn) => {
      btn.onclick = async () => {
        const cid = btn.dataset.courseId;
        const lid = btn.dataset.lessonId;
        if (cid && lid) {
          await selectCourse(cid, { updateHash: false });
          await openLesson(lid, "theory");
        }
      };
    });
  }

  // -------------------------------------------------------------------------
  // SUB-TAB 3: CHAT STRATEGICA (DeepSeek-style + Multi-thread + Plan Apply)
  // -------------------------------------------------------------------------

  async function launchStrategicChatForExam(examId) {
    const ex = (plannerState.allExams || []).find((x) => x.id === examId);
    if (!ex) return;
    // Check if course has paired written/oral exam to mention both!
    const siblingExams = (plannerState.allExams || []).filter(
      (other) =>
        other.id !== ex.id &&
        other.status === "pianificato" &&
        ex.course_id &&
        other.course_id === ex.course_id
    );
    const title = `${ex.course_name} (${ex.exam_type_label} ${formatDateShort(ex.exam_date)})`;
    try {
      const res = await api("/api/planner/threads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title,
          focus_course_ids: ex.course_id ? [ex.course_id] : [],
          focus_exam_id: ex.id,
        }),
      });
      plannerState.activeThreadId = res.thread.id;
      plannerState.requestStructuredPlan = true;
      await open("chat", { threadId: res.thread.id });
      const ta = $("planner-chat-input");
      if (ta) {
        const siblingNote =
          siblingExams.length > 0
            ? ` (tenendo conto anche di ${siblingExams
                .map((s) => `${s.exam_type_label} il ${s.exam_date}`)
                .join(", ")})`
            : "";
        ta.value = `Aiutami a organizzare lo studio con obiettivi settimanali e giornalieri per arrivare preparato a ${ex.course_name} — ${ex.exam_type_label} del ${ex.exam_date}${siblingNote}, tenendo conto delle mie lezioni e del mio ritmo di studio.`;
        autoResizePlannerInput();
        syncPlannerComposerState();
        ta.focus();
      }
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderStrategicChatTab(container) {
    const threads = plannerState.threads || [];
    const active = plannerState.activeThread;

    const focusLabel = (() => {
      if (!active) return "Tutti i corsi";
      const ex = active.focus_exam_id
        ? (plannerState.allExams || []).find((e) => e.id === active.focus_exam_id)
        : null;
      if (ex) return `Esame: ${ex.course_name} (${ex.exam_type_label})`;
      const cids = active.focus_course_ids || [];
      if (cids.length === 0) return "Tutti i corsi";
      const names = cids
        .map((id) => (state.courses || []).find((c) => c.id === id)?.name)
        .filter(Boolean);
      return names.length ? names.join(", ") : "Tutti i corsi";
    })();

    const threadListHtml =
      threads.length === 0
        ? '<div class="muted small" style="padding:10px 6px;">Nessuna chat salvata. Scrivi un messaggio per crearne una automaticamente.</div>'
        : threads
            .map(
              (t) => `
              <div class="planner-thread-row ${t.id === plannerState.activeThreadId ? "active" : ""}">
                <button type="button" class="planner-thread-btn" data-thread-id="${escapeHtml(t.id)}">
                  <span class="planner-thread-title">${escapeHtml(t.title)}</span>
                  <span class="planner-thread-meta">${escapeHtml((t.updated_at || "").slice(0, 10))}</span>
                </button>
                <div class="planner-thread-actions">
                  <button type="button" class="btn btn-ghost btn-xs btn-rename-thread" data-thread-id="${escapeHtml(t.id)}" title="Rinomina">✎</button>
                  <button type="button" class="btn btn-danger-ghost btn-xs btn-del-thread" data-thread-id="${escapeHtml(t.id)}" title="Elimina">✕</button>
                </div>
              </div>`
            )
            .join("");

    container.innerHTML = `
      <div id="planner-chat-workspace" class="chat-workspace planner-chat-workspace planner-chat-v2 ${plannerState.threadsSidebarOpen ? "threads-open" : ""} ${plannerState.contextPaneOpen ? "context-open" : ""}">
        <aside class="planner-threads-col" aria-label="Conversazioni Piano Studio">
          <div class="planner-threads-head">
            <button type="button" id="btn-planner-new-thread" class="btn btn-primary btn-sm btn-full">
              <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
              <span>Nuova chat</span>
            </button>
          </div>
          <div class="planner-threads-list">${threadListHtml}</div>
        </aside>

        <div class="chat-stage">
          <div class="chat-topbar">
            <div class="chat-topbar-left">
              <button type="button" id="btn-toggle-planner-threads" class="chat-pill-btn" title="Mostra/nascondi elenco chat">
                <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></svg>
                <span>Chat</span>
              </button>
              <span class="chat-topbar-badge">
                <span class="chat-live-dot" aria-hidden="true"></span>
                <span>Coach Strategico</span>
              </span>
            </div>

            <div class="chat-topbar-actions">
              <button type="button" id="btn-planner-focus" class="chat-pill-btn" title="Scegli corsi o esame in focus per questa chat">
                <span>Focus: ${escapeHtml(focusLabel)}</span>
              </button>
              <button type="button" id="btn-planner-profile-inline" class="chat-pill-btn" title="Modifica ore di studio e giorni di riposo">
                <span>⏱ ${escapeHtml(`${plannerState.profile.lecture_day_hours}h / ${plannerState.profile.free_day_hours}h`)}</span>
              </button>
              <div class="chat-questions-nav-wrap">
                <button id="btn-planner-questions" type="button" class="chat-pill-btn hidden" title="Salta alle tue domande">
                  <span>Domande</span>
                  <span id="planner-questions-count" class="chat-pill-count">0</span>
                </button>
                <div id="planner-questions-popover" class="chat-questions-popover hidden">
                  <div class="chat-questions-popover-head">
                    <span>Domande evidenziate</span>
                    <span id="planner-questions-popover-sub" class="muted small"></span>
                  </div>
                  <div id="planner-questions-list" class="chat-questions-list"></div>
                </div>
              </div>
              <button type="button" id="btn-toggle-planner-context" class="chat-pill-btn ${plannerState.contextPaneOpen ? "active" : ""}" title="Mostra/nascondi pannello Contesto e Piano">
                <span>Contesto &amp; Piano</span>
              </button>
            </div>
          </div>

          <div class="chat-scroll-shell">
            <div id="planner-chat-messages" class="chat-messages"></div>
            <nav id="planner-question-rail" class="chat-question-rail hidden" aria-label="Scaletta rapida domande">
              <div class="chat-rail-card" role="menu">
                <div class="chat-rail-card-head">
                  <span>Domande</span>
                  <span id="planner-rail-card-count" class="muted small"></span>
                </div>
                <div id="planner-rail-items" class="chat-rail-items"></div>
              </div>
              <div id="planner-rail-ticks" class="chat-rail-ticks"></div>
            </nav>
            <button id="btn-planner-scroll-bottom" type="button" class="chat-scroll-bottom hidden" title="Vai all'ultimo messaggio">
              <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="12" y1="5" x2="12" y2="19"/><polyline points="19 12 12 19 5 12"/></svg>
            </button>
          </div>

          <div class="chat-composer-dock">
            <form id="planner-chat-form" class="chat-composer">
              <textarea
                id="planner-chat-input"
                class="chat-composer-input"
                rows="1"
                placeholder="Chiedi come organizzare lo studio, bilanciare scritto e orale, o creare obiettivi..."
              ></textarea>
              <div class="chat-composer-bar">
                <div class="chat-composer-left">
                  <label class="chat-model-pill" title="Modello AI per la Chat Strategica">
                    <svg class="icon chat-model-pill-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2l2.4 7.2L22 12l-7.6 2.8L12 22l-2.4-7.2L2 12l7.6-2.8L12 2z"/></svg>
                    <select id="planner-model-select" class="chat-model-select" aria-label="Modello Chat Strategica"></select>
                  </label>
                  <button
                    type="button"
                    id="btn-planner-plan-mode"
                    class="planner-mode-pill ${plannerState.requestStructuredPlan ? "active" : ""}"
                    title="Chiedi all'AI di allegare obiettivi giornalieri/settimanali applicabili in 1 click"
                  >
                    <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 11 12 14 22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>
                    <span>Proponi piano strutturato</span>
                  </button>
                </div>
                <div class="chat-composer-right">
                  <button id="btn-planner-send" type="submit" class="chat-send-btn" title="Invia messaggio (Invio)">
                    <svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>

        <aside id="planner-context-pane" class="planner-v2-context-pane" aria-label="Contesto e Piano proposto"></aside>
      </div>
    `;

    // Populate model selector
    populateModelSelects();

    // Wire events
    $("btn-toggle-planner-threads").onclick = () => {
      plannerState.threadsSidebarOpen = !plannerState.threadsSidebarOpen;
      $("planner-chat-workspace")?.classList.toggle("threads-open", plannerState.threadsSidebarOpen);
    };
    $("btn-toggle-planner-context")?.addEventListener("click", () => {
      plannerState.contextPaneOpen = !plannerState.contextPaneOpen;
      $("planner-chat-workspace")?.classList.toggle("context-open", plannerState.contextPaneOpen);
      $("btn-toggle-planner-context")?.classList.toggle("active", plannerState.contextPaneOpen);
    });
    $("btn-planner-new-thread").onclick = async () => {
      try {
        const res = await api("/api/planner/threads", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: "Nuovo piano di studio" }),
        });
        plannerState.activeThreadId = res.thread.id;
        await loadThreadsData(res.thread.id);
        updateUrlHash(`planner/chat/${encodeURIComponent(res.thread.id)}`);
        renderStrategicChatTab(container);
      } catch (err) {
        toast(err.message, "err");
      }
    };
    container.querySelectorAll(".planner-thread-btn").forEach((b) => {
      b.onclick = async () => {
        const tid = b.dataset.threadId;
        plannerState.activeThreadId = tid;
        await loadActiveThreadMessages(tid);
        updateUrlHash(`planner/chat/${encodeURIComponent(tid)}`);
        renderStrategicChatTab(container);
      };
    });
    container.querySelectorAll(".btn-rename-thread").forEach((b) => {
      b.onclick = (e) => {
        e.stopPropagation();
        const th = threads.find((t) => t.id === b.dataset.threadId);
        if (th) openRenameThreadModal(th);
      };
    });
    container.querySelectorAll(".btn-del-thread").forEach((b) => {
      b.onclick = async (e) => {
        e.stopPropagation();
        const tid = b.dataset.threadId;
        try {
          await api(`/api/planner/threads/${tid}`, { method: "DELETE" });
          if (plannerState.activeThreadId === tid) plannerState.activeThreadId = null;
          await loadThreadsData();
          renderStrategicChatTab(container);
          toast("Conversazione eliminata");
        } catch (err) {
          toast(err.message, "err");
        }
      };
    });

    $("btn-planner-focus").onclick = () => openThreadFocusModal();
    $("btn-planner-profile-inline").onclick = () => openStudyProfileModal();
    $("btn-planner-plan-mode").onclick = () => {
      plannerState.requestStructuredPlan = !plannerState.requestStructuredPlan;
      $("btn-planner-plan-mode").classList.toggle("active", plannerState.requestStructuredPlan);
    };
    $("btn-planner-questions").onclick = (e) => {
      e.stopPropagation();
      const pop = $("planner-questions-popover");
      const openNow = pop.classList.contains("hidden");
      pop.classList.toggle("hidden", !openNow);
      $("btn-planner-questions").classList.toggle("active", openNow);
    };

    const ta = $("planner-chat-input");
    ta.addEventListener("input", () => {
      autoResizePlannerInput();
      syncPlannerComposerState();
    });
    ta.onkeydown = (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (ta.value.trim()) $("planner-chat-form").requestSubmit();
      }
    };
    $("planner-chat-form").onsubmit = sendPlannerChatMessage;

    const msgWrap = $("planner-chat-messages");
    msgWrap.addEventListener(
      "scroll",
      () => {
        if (plannerState.scrollRaf !== null) return;
        plannerState.scrollRaf = requestAnimationFrame(() => {
          plannerState.scrollRaf = null;
          updatePlannerScrollBottom();
          updatePlannerActiveQuestion();
        });
      },
      { passive: true }
    );
    $("btn-planner-scroll-bottom").onclick = () => {
      msgWrap.scrollTo({ top: msgWrap.scrollHeight, behavior: "smooth" });
    };

    renderPlannerMessages({ scrollToBottom: true });
    renderPlannerContextPane();
    syncPlannerComposerState();
  }

  function renderPlannerContextPane() {
    const pane = $("planner-context-pane");
    if (!pane) return;
    const active = plannerState.activeThread;
    const prof = plannerState.profile || {};
    const restDays = Array.isArray(prof.rest_days) ? prof.rest_days : [];
    const restLabels = restDays
      .map((d) => WEEKDAYS_SHORT[Number(d)] || "")
      .filter(Boolean)
      .join(", ");

    let focusLabel = "Tutti i corsi";
    if (active) {
      const ex = active.focus_exam_id
        ? (plannerState.allExams || []).find((e) => e.id === active.focus_exam_id)
        : null;
      if (ex) {
        focusLabel = `${ex.course_name} · ${ex.exam_type_label || ex.exam_type}`;
      } else if ((active.focus_course_ids || []).length > 0) {
        const names = (active.focus_course_ids || [])
          .map((id) => (state.courses || []).find((c) => c.id === id)?.name)
          .filter(Boolean);
        if (names.length) focusLabel = names.join(", ");
      }
    }

    // Find latest proposed plan in current thread messages
    const msgs = plannerState.messages || [];
    let latestPlanMsg = null;
    for (let i = msgs.length - 1; i >= 0; i--) {
      const m = msgs[i];
      const p = m?.proposed_plan;
      if (p && ((p.weekly_goals || []).length > 0 || (p.daily_goals || []).length > 0)) {
        latestPlanMsg = m;
        break;
      }
    }

    let planCardHtml = "";
    if (latestPlanMsg) {
      const p = latestPlanMsg.proposed_plan;
      const weekly = p.weekly_goals || [];
      const daily = p.daily_goals || [];
      const totalMins = [...weekly, ...daily].reduce(
        (acc, g) => acc + (Number(g.estimated_minutes) || 0),
        0
      );
      const previewItems = [...weekly.slice(0, 3), ...daily.slice(0, 3)].slice(0, 6);
      planCardHtml = `
        <div class="planner-v2-ctx-card">
          <div class="row-between" style="margin-bottom:6px;">
            <span class="planner-v2-ctx-kicker">PIANO PROPOSTO</span>
            <span class="badge ${latestPlanMsg.applied_at ? "badge-success" : "badge-accent"}">${latestPlanMsg.applied_at ? "Applicato" : "Da applicare"}</span>
          </div>
          <div class="planner-v2-plan-summary">${escapeHtml(p.summary || "Piano strutturato")}</div>
          <div class="planner-v2-plan-stats">
            <span class="badge badge-muted">${weekly.length} sett.</span>
            <span class="badge badge-muted">${daily.length} giorn.</span>
            ${totalMins ? `<span class="badge badge-muted">⏱ ${escapeHtml(formatDurationMinutes(totalMins))}</span>` : ""}
          </div>
          <div class="planner-v2-plan-list">
            ${previewItems
              .map(
                (g) => `
              <div class="planner-v2-plan-item">
                <span class="prep-badge prep-${escapeHtml(g.prep_focus || "generale")}">${escapeHtml(PREP_FOCUS_LABELS[g.prep_focus] || g.prep_focus || "Studio")}</span>
                <span class="planner-v2-plan-item-title">${escapeHtml(g.title || "")}</span>
              </div>`
              )
              .join("")}
          </div>
          <button type="button" id="btn-ctx-jump-plan" class="btn btn-primary btn-sm btn-full">Vai al piano in chat</button>
        </div>
      `;
    } else {
      planCardHtml = `
        <div class="planner-v2-ctx-card">
          <div class="planner-v2-ctx-kicker">PIANO STRUTTURATO</div>
          <p class="muted small" style="margin:6px 0 10px;">
            Attiva <strong>Proponi piano strutturato</strong> nel composer per ricevere obiettivi settimanali e giornalieri applicabili in un click.
          </p>
          <button type="button" id="btn-ctx-enable-plan" class="btn btn-secondary btn-sm btn-full">
            ${plannerState.requestStructuredPlan ? "✓ Modalità piano attiva" : "Attiva modalità piano"}
          </button>
        </div>
      `;
    }

    pane.innerHTML = `
      <div class="planner-v2-ctx-card">
        <div class="planner-v2-ctx-kicker">CONTESTO &amp; BUDGET STUDIO</div>
        <div class="planner-v2-ctx-row">
          <span class="muted small">Focus attivo</span>
          <strong class="planner-v2-ctx-val">${escapeHtml(focusLabel)}</strong>
        </div>
        <div class="planner-v2-ctx-row">
          <span class="muted small">Ore / giorno (lez. / lib.)</span>
          <strong class="planner-v2-ctx-val mono">${escapeHtml(`${prof.lecture_day_hours ?? 2.5}h / ${prof.free_day_hours ?? 6}h`)}</strong>
        </div>
        <div class="planner-v2-ctx-row">
          <span class="muted small">Giorni di riposo</span>
          <span class="planner-v2-ctx-val small">${escapeHtml(restLabels || "Nessuno")}</span>
        </div>
        <div class="planner-v2-ctx-actions">
          <button type="button" id="btn-ctx-focus" class="btn btn-secondary btn-xs">Cambia focus</button>
          <button type="button" id="btn-ctx-profile" class="btn btn-secondary btn-xs">Modifica profilo</button>
        </div>
      </div>
      ${planCardHtml}
    `;

    $("btn-ctx-focus")?.addEventListener("click", () => openThreadFocusModal());
    $("btn-ctx-profile")?.addEventListener("click", () => openStudyProfileModal());
    $("btn-ctx-enable-plan")?.addEventListener("click", () => {
      plannerState.requestStructuredPlan = true;
      $("btn-planner-plan-mode")?.classList.add("active");
      $("planner-chat-input")?.focus();
      renderPlannerContextPane();
    });
    $("btn-ctx-jump-plan")?.addEventListener("click", () => {
      if (!latestPlanMsg?.id) return;
      const target = $("planner-chat-messages")?.querySelector(
        `.chat-msg[data-msg-id="${CSS.escape(latestPlanMsg.id)}"] .planner-plan-card`
      );
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.classList.remove("chat-msg-pulse");
        void target.offsetWidth;
        target.classList.add("chat-msg-pulse");
        setTimeout(() => target.classList.remove("chat-msg-pulse"), 1400);
      }
    });
  }

  function autoResizePlannerInput() {
    const ta = $("planner-chat-input");
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = `${Math.min(180, Math.max(46, ta.scrollHeight))}px`;
  }

  function syncPlannerComposerState() {
    const btn = $("btn-planner-send");
    const ta = $("planner-chat-input");
    if (!btn) return;
    const tid = plannerState.activeThreadId;
    const jobKey = tid ? `planner:${tid}` : null;
    const isStreaming = Boolean(jobKey && state.activeJobs.has(jobKey));
    if (isStreaming) {
      btn.type = "button";
      btn.disabled = false;
      btn.classList.add("is-streaming");
      btn.innerHTML =
        '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2.5"/></svg>';
      btn.title = "Interrompi risposta";
      btn.onclick = (ev) => {
        ev.preventDefault();
        cancelJob(jobKey);
        toast("Risposta interrotta");
        syncPlannerComposerState();
      };
    } else {
      btn.type = "submit";
      btn.classList.remove("is-streaming");
      btn.innerHTML =
        '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>';
      btn.title = "Invia messaggio (Invio)";
      btn.onclick = null;
      btn.disabled = !ta || !ta.value.trim();
    }
  }

  function updatePlannerScrollBottom() {
    const wrap = $("planner-chat-messages");
    const btn = $("btn-planner-scroll-bottom");
    if (!wrap || !btn) return;
    const dist = wrap.scrollHeight - wrap.scrollTop - wrap.clientHeight;
    btn.classList.toggle("hidden", dist < 160 || plannerState.messages.length === 0);
  }

  function setPlannerActiveQuestion(qNum) {
    const rail = $("planner-question-rail");
    if (!rail || !qNum) return;
    rail.querySelectorAll(".chat-rail-tick").forEach((el) => {
      el.classList.toggle("is-active", Number(el.dataset.qNum) === qNum);
    });
    rail.querySelectorAll(".chat-rail-item").forEach((el) => {
      el.classList.toggle("is-active", Number(el.dataset.qNum) === qNum);
    });
    const activeTick = rail.querySelector(`.chat-rail-tick[data-q-num="${qNum}"]`);
    const ticksWrap = $("planner-rail-ticks");
    if (activeTick && ticksWrap && ticksWrap.scrollHeight > ticksWrap.clientHeight + 2) {
      activeTick.scrollIntoView({ block: "nearest" });
    }
  }

  function updatePlannerActiveQuestion() {
    if (performance.now() < plannerState.railLockUntil) return;
    const wrap = $("planner-chat-messages");
    if (!wrap) return;
    const nodes = wrap.querySelectorAll(".chat-msg.user[data-q-num]");
    if (nodes.length === 0) return;
    const dist = wrap.scrollHeight - wrap.scrollTop - wrap.clientHeight;
    if (dist <= 24) {
      setPlannerActiveQuestion(Number(nodes[nodes.length - 1].dataset.qNum));
      return;
    }
    const wrapRect = wrap.getBoundingClientRect();
    const threshold = wrapRect.top + Math.min(180, Math.max(72, wrapRect.height * 0.34));
    let active = Number(nodes[0].dataset.qNum);
    for (const el of nodes) {
      if (el.getBoundingClientRect().top <= threshold) {
        active = Number(el.dataset.qNum);
      } else {
        break;
      }
    }
    setPlannerActiveQuestion(active);
  }

  function jumpToPlannerQuestion(qNum) {
    const pop = $("planner-questions-popover");
    if (pop) pop.classList.add("hidden");
    $("btn-planner-questions")?.classList.remove("active");
    if (document.activeElement?.closest?.("#planner-question-rail")) {
      document.activeElement.blur();
    }
    const target = $("planner-chat-messages")?.querySelector(`.chat-msg[data-q-num="${qNum}"]`);
    if (!target) return;
    plannerState.railLockUntil = performance.now() + 550;
    setPlannerActiveQuestion(qNum);
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    target.classList.remove("chat-msg-pulse");
    void target.offsetWidth;
    target.classList.add("chat-msg-pulse");
    setTimeout(() => target.classList.remove("chat-msg-pulse"), 1400);
  }

  function renderPlannerQuestionsRail() {
    const btn = $("btn-planner-questions");
    const countEl = $("planner-questions-count");
    const subEl = $("planner-questions-popover-sub");
    const listEl = $("planner-questions-list");
    const rail = $("planner-question-rail");
    const ticksEl = $("planner-rail-ticks");
    const itemsEl = $("planner-rail-items");
    const railCountEl = $("planner-rail-card-count");

    const userQuestions = [];
    (plannerState.messages || []).forEach((m) => {
      if (m.role === "user") userQuestions.push({ msg: m, qNum: userQuestions.length + 1 });
    });

    if (userQuestions.length === 0) {
      if (btn) btn.classList.add("hidden");
      if (rail) rail.classList.add("hidden");
      if (listEl) listEl.innerHTML = "";
      if (ticksEl) ticksEl.innerHTML = "";
      if (itemsEl) itemsEl.innerHTML = "";
      return;
    }

    if (btn) btn.classList.remove("hidden");
    if (rail) rail.classList.remove("hidden");
    const summary = `${userQuestions.length} domand${userQuestions.length === 1 ? "a" : "e"}`;
    if (countEl) countEl.textContent = String(userQuestions.length);
    if (subEl) subEl.textContent = summary;
    if (railCountEl) railCountEl.textContent = summary;
    if (listEl) listEl.innerHTML = "";
    if (ticksEl) ticksEl.innerHTML = "";
    if (itemsEl) itemsEl.innerHTML = "";

    const setHoverPair = (qNum, hovered) => {
      rail?.querySelector(`.chat-rail-tick[data-q-num="${qNum}"]`)?.classList.toggle("is-hovered", hovered);
      rail?.querySelector(`.chat-rail-item[data-q-num="${qNum}"]`)?.classList.toggle("is-hovered", hovered);
    };

    for (const item of userQuestions) {
      const clean = String(item.msg.content || "").replace(/\s+/g, " ").trim();
      if (listEl) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "chat-question-nav-item";
        row.innerHTML = `<span class="chat-question-nav-num">D${item.qNum}</span><span class="chat-question-nav-text">${escapeHtml(clean)}</span>`;
        row.onclick = () => jumpToPlannerQuestion(item.qNum);
        listEl.appendChild(row);
      }
      if (ticksEl) {
        const tick = document.createElement("button");
        tick.type = "button";
        tick.className = "chat-rail-tick";
        tick.dataset.qNum = String(item.qNum);
        tick.title = `Domanda ${item.qNum}: ${clean.slice(0, 90)}`;
        tick.innerHTML = '<span class="chat-rail-bar"></span>';
        tick.onclick = () => jumpToPlannerQuestion(item.qNum);
        tick.onmouseenter = () => setHoverPair(item.qNum, true);
        tick.onmouseleave = () => setHoverPair(item.qNum, false);
        ticksEl.appendChild(tick);
      }
      if (itemsEl) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "chat-rail-item";
        row.dataset.qNum = String(item.qNum);
        row.innerHTML = `<span class="chat-rail-item-num">${item.qNum}</span><span class="chat-rail-item-text">${escapeHtml(clean)}</span>`;
        row.onclick = () => jumpToPlannerQuestion(item.qNum);
        row.onmouseenter = () => setHoverPair(item.qNum, true);
        row.onmouseleave = () => setHoverPair(item.qNum, false);
        itemsEl.appendChild(row);
      }
    }

    requestAnimationFrame(() => {
      if (ticksEl) ticksEl.classList.toggle("is-scrollable", ticksEl.scrollHeight > ticksEl.clientHeight + 4);
      updatePlannerActiveQuestion();
    });
  }

  function buildPlanPreviewCard(msg) {
    const plan = msg.proposed_plan;
    if (!plan) return null;
    const weekly = plan.weekly_goals || [];
    const daily = plan.daily_goals || [];
    if (weekly.length === 0 && daily.length === 0) return null;

    const card = document.createElement("div");
    card.className = "planner-plan-card";
    const appliedBadge = msg.applied_at
      ? `<span class="badge badge-success">✓ Applicato il ${escapeHtml(msg.applied_at.slice(0, 10))}</span>`
      : `<span class="badge badge-accent">Pronto da applicare</span>`;

    const weeklyItemsHtml = weekly
      .map(
        (g, idx) => `
        <label class="plan-preview-row">
          <input type="checkbox" class="plan-w-chk" data-idx="${idx}" checked />
          <div class="plan-preview-info">
            <div class="plan-preview-meta">
              <span class="prep-badge prep-${escapeHtml(g.prep_focus)}">${escapeHtml(PREP_FOCUS_LABELS[g.prep_focus] || g.prep_focus)}</span>
              <span class="muted small">Settimana ${escapeHtml(formatDateShort(g.week_start))}</span>
              ${g.estimated_minutes ? `<span class="muted small">· ${escapeHtml(formatDurationMinutes(g.estimated_minutes))}</span>` : ""}
            </div>
            <div class="plan-preview-title">${escapeHtml(g.title)}</div>
            ${g.description ? `<div class="muted small">${escapeHtml(g.description)}</div>` : ""}
          </div>
        </label>`
      )
      .join("");

    const dailyItemsHtml = daily
      .map(
        (g, idx) => `
        <label class="plan-preview-row">
          <input type="checkbox" class="plan-d-chk" data-idx="${idx}" checked />
          <div class="plan-preview-info">
            <div class="plan-preview-meta">
              <span class="prep-badge prep-${escapeHtml(g.prep_focus)}">${escapeHtml(PREP_FOCUS_LABELS[g.prep_focus] || g.prep_focus)}</span>
              <span class="muted small">${escapeHtml(formatDateShort(g.target_date))}${g.start_time ? " " + escapeHtml(g.start_time) : ""}</span>
              ${g.estimated_minutes ? `<span class="muted small">· ${escapeHtml(formatDurationMinutes(g.estimated_minutes))}</span>` : ""}
            </div>
            <div class="plan-preview-title">${escapeHtml(g.title)}</div>
            ${g.description ? `<div class="muted small">${escapeHtml(g.description)}</div>` : ""}
          </div>
        </label>`
      )
      .join("");

    card.innerHTML = `
      <div class="planner-plan-card-head">
        <div>
          <div class="planner-plan-kicker">PIANO DI STUDIO PROPOSTO</div>
          <div class="planner-plan-title">${escapeHtml(plan.summary || "Obiettivi suggeriti")}</div>
        </div>
        ${appliedBadge}
      </div>

      ${weekly.length ? `<div class="planner-plan-section-label">Obiettivi settimanali (${weekly.length})</div><div class="planner-plan-items">${weeklyItemsHtml}</div>` : ""}
      ${daily.length ? `<div class="planner-plan-section-label">Obiettivi giornalieri (${daily.length})</div><div class="planner-plan-items">${dailyItemsHtml}</div>` : ""}

      <div class="planner-plan-footer">
        <select class="input input-sm plan-apply-mode">
          <option value="append">Aggiungi agli obiettivi esistenti</option>
          <option value="replace_future_ai">Sostituisci obiettivi AI futuri di questi esami/corsi</option>
        </select>
        <div class="row-gap">
          <button type="button" class="btn btn-ghost btn-xs btn-plan-toggle-all">Deseleziona tutti</button>
          <button type="button" class="btn btn-primary btn-sm btn-apply-plan" ${!msg.id ? "disabled" : ""}>
            Applica al Calendario &amp; Obiettivi
          </button>
        </div>
      </div>
    `;

    const toggleAllBtn = card.querySelector(".btn-plan-toggle-all");
    toggleAllBtn.onclick = () => {
      const chks = Array.from(card.querySelectorAll(".plan-w-chk, .plan-d-chk"));
      const allChecked = chks.every((c) => c.checked);
      chks.forEach((c) => {
        c.checked = !allChecked;
      });
      toggleAllBtn.textContent = allChecked ? "Seleziona tutti" : "Deseleziona tutti";
    };

    const applyBtn = card.querySelector(".btn-apply-plan");
    applyBtn.onclick = async () => {
      const selectedW = Array.from(card.querySelectorAll(".plan-w-chk:checked")).map((c) =>
        Number(c.dataset.idx)
      );
      const selectedD = Array.from(card.querySelectorAll(".plan-d-chk:checked")).map((c) =>
        Number(c.dataset.idx)
      );
      if (selectedW.length === 0 && selectedD.length === 0) {
        return toast("Seleziona almeno un obiettivo da applicare", "err");
      }
      const mode = card.querySelector(".plan-apply-mode").value;
      setButtonLoading(applyBtn, true, "Applicazione...");
      try {
        const res = await api(`/api/planner/messages/${msg.id}/apply-plan`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mode,
            selected_weekly_indices: selectedW,
            selected_daily_indices: selectedD,
          }),
        });
        msg.applied_at = res.applied_at;
        await refreshSidebarWidget();
        renderPlannerMessages({ scrollToBottom: false });
        const delTxt = res.deleted_count ? ` (${res.deleted_count} precedenti sostituiti)` : "";
        toast(`Aggiunti ${res.created_count} obiettivi al Calendario e agli Obiettivi${delTxt}!`);
      } catch (err) {
        toast(err.message, "err");
      } finally {
        setButtonLoading(applyBtn, false);
      }
    };

    return card;
  }

  function renderPlannerMessages(opts = { scrollToBottom: true }) {
    const wrap = $("planner-chat-messages");
    if (!wrap) return;
    wrap.innerHTML = "";
    wrap.classList.remove("is-empty");

    const msgs = plannerState.messages || [];
    if (msgs.length === 0) {
      wrap.classList.add("is-empty");
      const empty = document.createElement("div");
      empty.className = "chat-empty-state";
      empty.innerHTML = `
        <div class="chat-empty-logo">
          <img src="/static/teo-icon.svg" alt="Teo" width="46" height="46" />
        </div>
        <h2>Come vuoi organizzare il tuo studio?</h2>
        <p class="chat-empty-sub">
          Conosco il tuo calendario del semestre, le date di <strong>Scritto e Orale</strong>, l'avanzamento delle lezioni, i dubbi aperti e le tue preferenze di studio.
        </p>
        <div class="chat-starter-grid"></div>
      `;
      const grid = empty.querySelector(".chat-starter-grid");
      for (const s of PLANNER_STARTERS) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chat-starter-chip";
        chip.innerHTML = `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg><span>${escapeHtml(s.label)}</span>`;
        chip.onclick = () => {
          plannerState.requestStructuredPlan = s.structured;
          $("btn-planner-plan-mode")?.classList.toggle("active", s.structured);
          const ta = $("planner-chat-input");
          if (!ta) return;
          ta.value = s.label;
          autoResizePlannerInput();
          syncPlannerComposerState();
          $("planner-chat-form")?.requestSubmit();
        };
        grid.appendChild(chip);
      }
      wrap.appendChild(empty);
      renderPlannerQuestionsRail();
      updatePlannerScrollBottom();
      return;
    }

    let qNum = 0;
    for (const m of msgs) {
      const article = document.createElement("article");
      const isStreaming = Boolean(m.pending || m.streaming);
      article.className = `chat-msg ${m.role}` + (isStreaming ? " is-streaming" : "");
      if (m.tempId) article.dataset.tempId = m.tempId;
      if (m.id) article.dataset.msgId = m.id;

      if (m.role === "user") {
        qNum += 1;
        article.dataset.qNum = String(qNum);
        article.innerHTML = `
          <div class="chat-user-bubble">
            <div class="chat-user-bubble-head">
              <span class="chat-question-pill">Domanda ${qNum}</span>
            </div>
            <div class="markdown-body">${renderMarkdownWithMath(m.content, "")}</div>
          </div>
          <div class="chat-user-actions"></div>
        `;
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "chat-action-btn";
        copyBtn.textContent = "Copia";
        copyBtn.onclick = async () => {
          if (await copyTextToClipboard(m.content)) toast("Domanda copiata");
        };
        article.querySelector(".chat-user-actions").appendChild(copyBtn);
        enhanceChatCodeBlocks(article);
      } else {
        const modelLabel = formatChatModelLabel(m.model);
        const thinkingHtml = m.pending
          ? `<div class="chat-thinking-pill quiz-pending"><span class="spinner"></span><span>Analisi calendario e preparazione risposta...</span></div>`
          : m.thinkingSummary
          ? `<div class="chat-thinking-pill done-chip"><span>${escapeHtml(m.thinkingSummary)}</span></div>`
          : "";
        const bodyHtml = m.pending ? "" : renderMarkdownWithMath(m.content, "");
        article.innerHTML = `
          <div class="chat-avatar" aria-hidden="true">
            <img src="/static/teo-icon.svg" alt="" width="28" height="28" />
          </div>
          <div class="chat-assistant-col">
            <div class="chat-assistant-meta">
              <span class="chat-assistant-name">Teo Coach</span>
              <span class="chat-model-tag">${escapeHtml(modelLabel)}</span>
            </div>
            ${thinkingHtml}
            <div class="chat-assistant-body markdown-body">${bodyHtml}</div>
            <div class="planner-plan-slot"></div>
            <div class="chat-msg-actions ${isStreaming ? "hidden" : ""}"></div>
          </div>
        `;
        const planCard = buildPlanPreviewCard(m);
        if (planCard) {
          article.querySelector(".planner-plan-slot").appendChild(planCard);
        }
        const actions = article.querySelector(".chat-msg-actions");
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "chat-action-btn";
        copyBtn.textContent = "Copia";
        copyBtn.onclick = async () => {
          if (await copyTextToClipboard(m.content)) toast("Risposta copiata");
        };
        actions.appendChild(copyBtn);
        if (Number(m.tokens) > 0) {
          const tok = document.createElement("span");
          tok.className = "chat-tokens-meta";
          tok.textContent = `${formatCompactCount(m.tokens)} token`;
          actions.appendChild(tok);
        }
        if (!m.pending) enhanceChatCodeBlocks(article);
      }
      wrap.appendChild(article);
    }

    renderPlannerQuestionsRail();
    renderPlannerContextPane();
    if (opts.scrollToBottom !== false) {
      wrap.scrollTop = wrap.scrollHeight;
    }
    updatePlannerScrollBottom();
    updatePlannerActiveQuestion();
  }

  async function sendPlannerChatMessage(e) {
    e.preventDefault();
    const ta = $("planner-chat-input");
    const text = ta?.value.trim();
    if (!text) return;

    // Auto-create a thread if none exists yet
    if (!plannerState.activeThreadId) {
      try {
        const created = await api("/api/planner/threads", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: "Nuovo piano di studio" }),
        });
        plannerState.activeThreadId = created.thread.id;
        plannerState.activeThread = created.thread;
        plannerState.threads.unshift(created.thread);
        updateUrlHash(`planner/chat/${encodeURIComponent(created.thread.id)}`);
      } catch (err) {
        toast(err.message, "err");
        return;
      }
    }

    const tid = plannerState.activeThreadId;
    const jobKey = `planner:${tid}`;
    if (state.activeJobs.has(jobKey)) return;

    const model = $("planner-model-select")?.value || getSavedModel("planner_model");
    const reqPlan = Boolean(plannerState.requestStructuredPlan);
    ta.value = "";
    autoResizePlannerInput();

    const startedAt = Date.now();
    let phase = "starting";
    let thinkingTokens = 0;
    let acc = "";

    const tempId = `pl_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
    const tempUser = { id: 0, role: "user", content: text, model };
    const tempAssistant = {
      id: 0,
      tempId,
      role: "assistant",
      content: "",
      pending: true,
      streaming: true,
      proposed_plan: null,
      applied_at: "",
      model,
      tokens: 0,
      thinkingSummary: "",
    };

    const isSameThread = () =>
      isPlannerVisible() &&
      plannerState.activeTab === "chat" &&
      plannerState.activeThreadId === tid;

    const updateProgress = () => {
      const elapsed = formatElapsedIt((Date.now() - startedAt) / 1000);
      if (tempAssistant.pending) {
        const label =
          phase === "thinking"
            ? "Ragionamento sul piano di studio..."
            : "Analisi calendario e preparazione risposta...";
        const parts = [];
        if (thinkingTokens > 0) parts.push(`${formatCompactCount(thinkingTokens)} token`);
        parts.push(elapsed);
        setJobProgress(jobKey, { detail: phase === "thinking" ? "Ragionamento" : "Attesa" });
        if (isSameThread()) {
          const el = $("planner-chat-messages")?.querySelector(`.chat-msg[data-temp-id="${tempId}"] .chat-thinking-pill`);
          if (el) {
            el.innerHTML = `<span class="spinner"></span><span>${escapeHtml(label)}</span><span class="chat-thinking-meta">${escapeHtml(parts.join(" · "))}</span>`;
          }
        }
      } else {
        setJobProgress(jobKey, { detail: `Scrittura · ${formatCompactCount(acc.length)} car.` });
      }
    };

    const controller = startJob(jobKey, "Piano studio AI...", { onTick: updateProgress });
    plannerState.messages.push(tempUser, tempAssistant);
    renderPlannerMessages({ scrollToBottom: true });
    updateProgress();
    syncPlannerComposerState();

    const renderer = createThrottledRenderer(() => {
      if (!isSameThread()) return;
      const container = $("planner-chat-messages");
      const msgEl = container?.querySelector(`.chat-msg[data-temp-id="${tempId}"]`);
      const bodyEl = msgEl?.querySelector(".chat-assistant-body");
      if (bodyEl) {
        const thinkingEl = msgEl.querySelector(".chat-thinking-pill");
        if (thinkingEl && !thinkingEl.classList.contains("done-chip")) {
          if (tempAssistant.thinkingSummary) {
            thinkingEl.className = "chat-thinking-pill done-chip";
            thinkingEl.innerHTML = `<span>${escapeHtml(tempAssistant.thinkingSummary)}</span>`;
          } else {
            thinkingEl.remove();
          }
        }
        bodyEl.innerHTML = renderMarkdownWithMath(sanitizeStreamingPlannerMd(acc), "");
        smartScrollToBottom(container);
        updatePlannerScrollBottom();
      }
    }, 160);

    try {
      await streamSSE(
        `/api/planner/threads/${tid}/chat`,
        { message: text, model, request_structured_plan: reqPlan },
        {
          signal: controller.signal,
          onEvent(ev) {
            if (ev.type === "user_saved") {
              tempUser.id = ev.user_message_id;
              if (ev.thread_title && plannerState.activeThread?.id === tid) {
                plannerState.activeThread.title = ev.thread_title;
                const th = plannerState.threads.find((t) => t.id === tid);
                if (th) th.title = ev.thread_title;
                const btnTitle = document.querySelector(`.planner-thread-btn[data-thread-id="${tid}"] .planner-thread-title`);
                if (btnTitle) btnTitle.textContent = ev.thread_title;
              }
            } else if (ev.type === "progress") {
              if (Number(ev.thinking_tokens) > 0) thinkingTokens = Number(ev.thinking_tokens);
              if (tempAssistant.pending) {
                phase = ev.phase || phase;
                updateProgress();
              }
            } else if (ev.type === "delta") {
              if (tempAssistant.pending) {
                tempAssistant.pending = false;
                const elapsedSec = Math.floor((Date.now() - startedAt) / 1000);
                if (phase === "thinking" && (elapsedSec >= 1 || thinkingTokens > 0)) {
                  const p = [`Ragionamento · ${formatElapsedIt(elapsedSec)}`];
                  if (thinkingTokens > 0) p.push(`${formatCompactCount(thinkingTokens)} token`);
                  tempAssistant.thinkingSummary = p.join(" · ");
                }
              }
              phase = "writing";
              acc += ev.text;
              tempAssistant.content = acc;
              updateProgress();
              renderer.schedule();
            } else if (ev.type === "error") {
              throw new Error(ev.message);
            } else if (ev.type === "done") {
              renderer.cancel();
              tempAssistant.pending = false;
              tempAssistant.streaming = false;
              tempAssistant.id = ev.assistant_message_id;
              tempAssistant.content = ev.content;
              tempAssistant.proposed_plan = ev.proposed_plan || null;
              tempAssistant.tokens = Number(ev.usage?.total_tokens || 0);
              if (isSameThread()) {
                renderPlannerMessages({ scrollToBottom: true });
              } else {
                toast("Risposta della Chat Strategica pronta!");
              }
            }
          },
        }
      );
    } catch (err) {
      renderer.cancel();
      tempAssistant.pending = false;
      tempAssistant.streaming = false;
      if (err.name !== "AbortError") {
        tempAssistant.content = `Errore: ${err.message}`;
        if (isSameThread()) renderPlannerMessages({ scrollToBottom: true });
        toast(err.message, "err");
      } else if (isSameThread()) {
        tempAssistant.content = sanitizeStreamingPlannerMd(acc) || "*Risposta interrotta.*";
        renderPlannerMessages({ scrollToBottom: true });
      }
    } finally {
      endJob(jobKey);
      if (isSameThread()) syncPlannerComposerState();
    }
  }

  // -------------------------------------------------------------------------
  // Modals: Semesters & Schedule, Exams, Goals, Exceptions, Profile, Exports
  // -------------------------------------------------------------------------

  async function openSemesterManagerModal(selectedSemesterId = null) {
    try {
      const [semRes, rulesRes] = await Promise.all([
        api("/api/calendar/semesters"),
        api("/api/calendar/schedule-rules"),
      ]);
      plannerState.semesters = semRes.semesters || [];
      const allRules = rulesRes.rules || [];
      const activeSemId =
        selectedSemesterId ||
        plannerState.semesters.find((s) => s.is_active)?.id ||
        plannerState.semesters[0]?.id ||
        "";

      const wrap = document.createElement("div");
      wrap.className = "planner-modal-stack";

      const semTabsHtml = plannerState.semesters
        .map(
          (s) => `
          <div class="planner-sem-row ${s.id === activeSemId ? "active" : ""}">
            <button type="button" class="planner-sem-select-btn" data-sem-id="${escapeHtml(s.id)}">
              <strong>${escapeHtml(s.name)}</strong>
              <span class="muted small">${escapeHtml(s.start_date)} → ${escapeHtml(s.end_date)}</span>
              ${s.is_active ? '<span class="badge badge-accent">Attivo</span>' : ""}
            </button>
            <div class="row-gap">
              <button type="button" class="btn btn-ghost btn-xs btn-edit-sem" data-sem-id="${escapeHtml(s.id)}">Modifica</button>
              <button type="button" class="btn btn-danger-ghost btn-xs btn-del-sem" data-sem-id="${escapeHtml(s.id)}">Elimina</button>
            </div>
          </div>`
        )
        .join("");

      const currentSem = plannerState.semesters.find((s) => s.id === activeSemId);
      const semRules = allRules.filter((r) => r.semester_id === activeSemId);

      const rulesHtml =
        !currentSem
          ? '<div class="muted small">Crea prima un semestre per aggiungere l\'orario settimanale delle lezioni.</div>'
          : semRules.length === 0
          ? '<div class="muted small">Nessuna lezione settimanale inserita per questo semestre.</div>'
          : semRules
              .map(
                (r) => `
                <div class="planner-rule-row" style="--rule-color:${escapeHtml(r.color || "#38bdf8")}">
                  <span class="planner-rule-day">${escapeHtml(WEEKDAYS_SHORT[r.weekday])}</span>
                  <span class="planner-rule-time">${escapeHtml(r.start_time)}–${escapeHtml(r.end_time)}</span>
                  <span class="planner-rule-course">
                    <strong>${escapeHtml(r.course_name)}</strong>
                    <span class="muted small"> · ${escapeHtml(LESSON_TYPE_LABELS[r.lesson_type] || r.lesson_type)}${r.location ? " · " + escapeHtml(r.location) : ""}</span>
                  </span>
                  <button type="button" class="btn btn-danger-ghost btn-xs btn-del-rule" data-rule-id="${escapeHtml(r.id)}">✕</button>
                </div>`
              )
              .join("");

      const courseOptions = (state.courses || [])
        .map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`)
        .join("");

      wrap.innerHTML = `
        <div class="row-between">
          <div class="subform-title">Semestri accademici</div>
          <button type="button" id="btn-new-semester" class="btn btn-primary btn-xs">+ Nuovo semestre</button>
        </div>
        <div class="planner-sem-list">
          ${semTabsHtml || '<div class="muted small">Nessun semestre ancora configurato.</div>'}
        </div>

        ${
          currentSem
            ? `
          <div class="subform">
            <div class="subform-title">Orario settimanale — ${escapeHtml(currentSem.name)}</div>
            <div class="planner-rules-list">${rulesHtml}</div>

            <div class="planner-rule-form">
              <div class="planner-form-grid">
                <div>
                  <label class="small muted">Corso Teo</label>
                  <select id="rule-course-id" class="input input-full input-sm">
                    <option value="">(Materia libera sotto)</option>
                    ${courseOptions}
                  </select>
                </div>
                <div>
                  <label class="small muted">Oppure nome materia</label>
                  <input id="rule-course-label" type="text" class="input input-full input-sm" placeholder="Es. Meccanica del Volo" />
                </div>
                <div>
                  <label class="small muted">Giorno</label>
                  <select id="rule-weekday" class="input input-full input-sm">
                    ${WEEKDAYS_IT.map((w, i) => `<option value="${i}">${w}</option>`).join("")}
                  </select>
                </div>
                <div>
                  <label class="small muted">Tipo</label>
                  <select id="rule-type" class="input input-full input-sm">
                    <option value="lezione">Lezione</option>
                    <option value="esercitazione">Esercitazione</option>
                    <option value="laboratorio">Laboratorio</option>
                  </select>
                </div>
                <div>
                  <label class="small muted">Ora inizio</label>
                  <input id="rule-start" type="time" class="input input-full input-sm" value="09:00" />
                </div>
                <div>
                  <label class="small muted">Ora fine</label>
                  <input id="rule-end" type="time" class="input input-full input-sm" value="11:00" />
                </div>
                <div>
                  <label class="small muted">Aula (opzionale)</label>
                  <input id="rule-location" type="text" class="input input-full input-sm" placeholder="Aula B1" />
                </div>
                <div>
                  <label class="small muted">Colore</label>
                  <select id="rule-color" class="input input-full input-sm">
                    <option value="">Automatico</option>
                    ${COURSE_PALETTE.map((c) => `<option value="${c}">${c}</option>`).join("")}
                  </select>
                </div>
              </div>
              <button type="button" id="btn-add-rule" class="btn btn-secondary btn-sm" style="margin-top:8px;">+ Aggiungi slot settimanale</button>
            </div>
          </div>`
            : ""
        }
      `;

      openModal("Semestri & Orario Lezioni", wrap, { wide: true });

      wrap.querySelector("#btn-new-semester").onclick = () => openSemesterFormModal(null);
      wrap.querySelectorAll(".planner-sem-select-btn").forEach((b) => {
        b.onclick = () => openSemesterManagerModal(b.dataset.semId);
      });
      wrap.querySelectorAll(".btn-edit-sem").forEach((b) => {
        b.onclick = () => {
          const sem = plannerState.semesters.find((s) => s.id === b.dataset.semId);
          if (sem) openSemesterFormModal(sem);
        };
      });
      wrap.querySelectorAll(".btn-del-sem").forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/calendar/semesters/${b.dataset.semId}`, { method: "DELETE" });
            await refreshPlannerAfterMutation();
            openSemesterManagerModal();
            toast("Semestre eliminato");
          } catch (err) {
            toast(err.message, "err");
          }
        };
      });
      wrap.querySelectorAll(".btn-del-rule").forEach((b) => {
        b.onclick = async () => {
          try {
            await api(`/api/calendar/schedule-rules/${b.dataset.ruleId}`, { method: "DELETE" });
            await refreshPlannerAfterMutation();
            openSemesterManagerModal(activeSemId);
            toast("Slot rimosso");
          } catch (err) {
            toast(err.message, "err");
          }
        };
      });
      const addRuleBtn = wrap.querySelector("#btn-add-rule");
      if (addRuleBtn) {
        addRuleBtn.onclick = async () => {
          setButtonLoading(addRuleBtn, true, "Aggiunta...");
          try {
            await api("/api/calendar/schedule-rules", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                semester_id: activeSemId,
                course_id: wrap.querySelector("#rule-course-id").value || null,
                course_label: wrap.querySelector("#rule-course-label").value.trim(),
                weekday: Number(wrap.querySelector("#rule-weekday").value),
                start_time: wrap.querySelector("#rule-start").value,
                end_time: wrap.querySelector("#rule-end").value,
                lesson_type: wrap.querySelector("#rule-type").value,
                location: wrap.querySelector("#rule-location").value.trim(),
                color: wrap.querySelector("#rule-color").value,
              }),
            });
            await refreshPlannerAfterMutation();
            openSemesterManagerModal(activeSemId);
            toast("Slot orario aggiunto");
          } catch (err) {
            toast(err.message, "err");
          } finally {
            setButtonLoading(addRuleBtn, false);
          }
        };
      }
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function openSemesterFormModal(existing = null) {
    const today = toIsoDate(new Date());
    const breaksList = existing ? [...(existing.breaks || [])] : [];
    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";

    const renderBreaks = () => {
      const box = wrap.querySelector("#sem-breaks-list");
      if (!box) return;
      if (breaksList.length === 0) {
        box.innerHTML = '<div class="muted small">Nessuna pausa/vacanza aggiunta.</div>';
        return;
      }
      box.innerHTML = breaksList
        .map(
          (b, i) => `
          <div class="row-gap wrap" style="margin-bottom:6px;">
            <input type="text" class="input input-sm brk-lbl" data-i="${i}" value="${escapeHtml(b.label)}" placeholder="Nome pausa" style="flex:1.4" />
            <input type="date" class="input input-sm brk-start" data-i="${i}" value="${escapeHtml(b.start_date)}" />
            <input type="date" class="input input-sm brk-end" data-i="${i}" value="${escapeHtml(b.end_date)}" />
            <button type="button" class="btn btn-danger-ghost btn-xs brk-del" data-i="${i}">✕</button>
          </div>`
        )
        .join("");
      box.querySelectorAll(".brk-lbl").forEach((el) => (el.oninput = () => (breaksList[el.dataset.i].label = el.value)));
      box.querySelectorAll(".brk-start").forEach((el) => (el.onchange = () => (breaksList[el.dataset.i].start_date = el.value)));
      box.querySelectorAll(".brk-end").forEach((el) => (el.onchange = () => (breaksList[el.dataset.i].end_date = el.value)));
      box.querySelectorAll(".brk-del").forEach((el) => {
        el.onclick = () => {
          breaksList.splice(Number(el.dataset.i), 1);
          renderBreaks();
        };
      });
    };

    wrap.innerHTML = `
      <label class="small muted">Nome semestre</label>
      <input id="sem-name" type="text" class="input input-full" value="${escapeHtml(existing?.name || "")}" placeholder="Es. 2° Semestre 2026/27" />
      <div class="planner-form-grid">
        <div>
          <label class="small muted">Data inizio</label>
          <input id="sem-start" type="date" class="input input-full" value="${escapeHtml(existing?.start_date || today)}" />
        </div>
        <div>
          <label class="small muted">Data fine</label>
          <input id="sem-end" type="date" class="input input-full" value="${escapeHtml(existing?.end_date || addDays(today, 95))}" />
        </div>
      </div>
      <label class="checkbox-label">
        <input id="sem-active" type="checkbox" ${existing ? (existing.is_active ? "checked" : "") : "checked"} />
        Imposta come semestre attivo
      </label>
      <div class="subform">
        <div class="row-between">
          <div class="subform-title">Pause / Vacanze didattiche (salta le lezioni ricorrenti)</div>
          <button type="button" id="btn-add-break" class="btn btn-secondary btn-xs">+ Aggiungi pausa</button>
        </div>
        <div id="sem-breaks-list"></div>
      </div>
      <label class="small muted">Note (opzionale)</label>
      <textarea id="sem-notes" class="input input-full" rows="2">${escapeHtml(existing?.notes || "")}</textarea>
      <div class="row-gap" style="justify-content:flex-end;margin-top:8px;">
        <button type="button" id="btn-sem-back" class="btn btn-ghost btn-sm">Indietro</button>
        <button type="button" id="btn-sem-save" class="btn btn-primary btn-sm">Salva semestre</button>
      </div>
    `;

    openModal(existing ? "Modifica semestre" : "Nuovo semestre", wrap);
    renderBreaks();

    wrap.querySelector("#btn-add-break").onclick = () => {
      const base = wrap.querySelector("#sem-start").value || today;
      breaksList.push({ label: "Vacanze", start_date: base, end_date: addDays(base, 4) });
      renderBreaks();
    };
    wrap.querySelector("#btn-sem-back").onclick = () => openSemesterManagerModal(existing?.id || null);
    wrap.querySelector("#btn-sem-save").onclick = async () => {
      const btn = wrap.querySelector("#btn-sem-save");
      setButtonLoading(btn, true, "Salvataggio...");
      const payload = {
        name: wrap.querySelector("#sem-name").value.trim(),
        start_date: wrap.querySelector("#sem-start").value,
        end_date: wrap.querySelector("#sem-end").value,
        is_active: wrap.querySelector("#sem-active").checked,
        breaks: breaksList.filter((b) => b.start_date),
        notes: wrap.querySelector("#sem-notes").value.trim(),
      };
      try {
        const res = existing
          ? await api(`/api/calendar/semesters/${existing.id}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            })
          : await api("/api/calendar/semesters", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            });
        await refreshPlannerAfterMutation();
        openSemesterManagerModal(res.semester.id);
        toast("Semestre salvato");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        setButtonLoading(btn, false);
      }
    };
  }

  function openExamModal(existing = null, defaultDate = null) {
    const coursesOpts = (state.courses || [])
      .map(
        (c) =>
          `<option value="${escapeHtml(c.id)}" ${existing?.course_id === c.id ? "selected" : ""}>${escapeHtml(c.name)}</option>`
      )
      .join("");
    const semOpts = (plannerState.semesters || [])
      .map(
        (s) =>
          `<option value="${escapeHtml(s.id)}" ${(existing?.semester_id || plannerState.summary?.active_semester?.id) === s.id ? "selected" : ""}>${escapeHtml(s.name)}</option>`
      )
      .join("");
    const otherExamsOpts = (plannerState.allExams || [])
      .filter((x) => !existing || x.id !== existing.id)
      .map(
        (x) =>
          `<option value="${escapeHtml(x.id)}" ${existing?.linked_exam_id === x.id ? "selected" : ""}>${escapeHtml(`${x.course_name} · ${x.exam_type_label} (${x.exam_date})`)}</option>`
      )
      .join("");

    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <div class="planner-form-grid">
        <div>
          <label class="small muted">Corso Teo</label>
          <select id="ex-course-id" class="input input-full">
            <option value="">(Materia libera sotto)</option>
            ${coursesOpts}
          </select>
        </div>
        <div>
          <label class="small muted">Nome materia (se non in Teo)</label>
          <input id="ex-course-label" type="text" class="input input-full" value="${escapeHtml(existing?.course_label || "")}" placeholder="Opzionale se selezioni un corso" />
        </div>
        <div>
          <label class="small muted">Tipo prova</label>
          <select id="ex-type" class="input input-full">
            ${Object.entries(EXAM_TYPE_LABELS)
              .map(([k, lbl]) => `<option value="${k}" ${(existing?.exam_type || "scritto") === k ? "selected" : ""}>${lbl}</option>`)
              .join("")}
          </select>
        </div>
        <div>
          <label class="small muted">Appello / Etichetta</label>
          <input id="ex-title" type="text" class="input input-full" value="${escapeHtml(existing?.title || "1° Appello")}" placeholder="Es. 1° Appello, Parziale 1..." />
        </div>
        <div>
          <label class="small muted">Data esame</label>
          <input id="ex-date" type="date" class="input input-full" value="${escapeHtml(existing?.exam_date || defaultDate || plannerState.selectedDate)}" />
        </div>
        <div>
          <label class="small muted">Semestre (opzionale)</label>
          <select id="ex-sem-id" class="input input-full">
            <option value="">Nessuno</option>
            ${semOpts}
          </select>
        </div>
        <div>
          <label class="small muted">Ora inizio (opzionale)</label>
          <input id="ex-start" type="time" class="input input-full" value="${escapeHtml(existing?.start_time || "")}" />
        </div>
        <div>
          <label class="small muted">Ora fine (opzionale)</label>
          <input id="ex-end" type="time" class="input input-full" value="${escapeHtml(existing?.end_time || "")}" />
        </div>
        <div>
          <label class="small muted">Priorità</label>
          <select id="ex-priority" class="input input-full">
            <option value="alta" ${(existing?.priority || "alta") === "alta" ? "selected" : ""}>Alta</option>
            <option value="media" ${existing?.priority === "media" ? "selected" : ""}>Media</option>
            <option value="bassa" ${existing?.priority === "bassa" ? "selected" : ""}>Bassa</option>
          </select>
        </div>
        <div>
          <label class="small muted">Stato</label>
          <select id="ex-status" class="input input-full">
            <option value="pianificato" ${(existing?.status || "pianificato") === "pianificato" ? "selected" : ""}>Pianificato</option>
            <option value="superato" ${existing?.status === "superato" ? "selected" : ""}>Superato</option>
            <option value="rimandato" ${existing?.status === "rimandato" ? "selected" : ""}>Rimandato</option>
            <option value="saltato" ${existing?.status === "saltato" ? "selected" : ""}>Saltato</option>
          </select>
        </div>
      </div>
      <div class="planner-form-grid">
        <div>
          <label class="small muted">Aula / Luogo (opzionale)</label>
          <input id="ex-location" type="text" class="input input-full" value="${escapeHtml(existing?.location || "")}" placeholder="Es. Aula Magna" />
        </div>
        <div>
          <label class="small muted">Collegato a prova (es. Orale → Scritto)</label>
          <select id="ex-linked" class="input input-full">
            <option value="">Nessun collegamento</option>
            ${otherExamsOpts}
          </select>
        </div>
      </div>
      <label class="small muted">Note (argomenti, voto target, peso...)</label>
      <textarea id="ex-notes" class="input input-full" rows="2">${escapeHtml(existing?.notes || "")}</textarea>
      <div class="row-between" style="margin-top:10px;">
        <div>
          ${existing ? '<button type="button" id="btn-ex-delete" class="btn btn-danger-ghost btn-sm">Elimina esame</button>' : ""}
        </div>
        <div class="row-gap">
          <button type="button" id="btn-ex-cancel" class="btn btn-ghost btn-sm">Annulla</button>
          <button type="button" id="btn-ex-save" class="btn btn-primary btn-sm">Salva esame</button>
        </div>
      </div>
    `;

    openModal(existing ? "Modifica esame" : "Nuovo esame (Scritto / Orale)", wrap, { wide: true });

    wrap.querySelector("#btn-ex-cancel").onclick = closeModal;
    const delBtn = wrap.querySelector("#btn-ex-delete");
    if (delBtn) {
      delBtn.onclick = async () => {
        try {
          await api(`/api/calendar/exams/${existing.id}`, { method: "DELETE" });
          closeModal();
          await refreshPlannerAfterMutation();
          toast("Esame eliminato");
        } catch (err) {
          toast(err.message, "err");
        }
      };
    }

    wrap.querySelector("#btn-ex-save").onclick = async () => {
      const btn = wrap.querySelector("#btn-ex-save");
      setButtonLoading(btn, true, "Salvataggio...");
      const payload = {
        course_id: wrap.querySelector("#ex-course-id").value || null,
        course_label: wrap.querySelector("#ex-course-label").value.trim(),
        exam_type: wrap.querySelector("#ex-type").value,
        title: wrap.querySelector("#ex-title").value.trim(),
        exam_date: wrap.querySelector("#ex-date").value,
        semester_id: wrap.querySelector("#ex-sem-id").value || null,
        start_time: wrap.querySelector("#ex-start").value,
        end_time: wrap.querySelector("#ex-end").value,
        priority: wrap.querySelector("#ex-priority").value,
        status: wrap.querySelector("#ex-status").value,
        location: wrap.querySelector("#ex-location").value.trim(),
        linked_exam_id: wrap.querySelector("#ex-linked").value || null,
        notes: wrap.querySelector("#ex-notes").value.trim(),
      };
      try {
        if (existing) {
          await api(`/api/calendar/exams/${existing.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
        } else {
          await api("/api/calendar/exams", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
        }
        closeModal();
        await refreshPlannerAfterMutation();
        toast("Esame salvato");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        setButtonLoading(btn, false);
      }
    };
  }

  function openOccurrenceActionModal(occ) {
    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <p class="muted small" style="margin:0;">
        <strong>${escapeHtml(occ.course_name)}</strong> · ${escapeHtml(formatDateHuman(occ.date))} (${escapeHtml(occ.start_time)}–${escapeHtml(occ.end_time)})
      </p>
      <div class="subform">
        <div class="subform-title">1. Salta solo questa data</div>
        <input id="exc-skip-note" type="text" class="input input-full input-sm" placeholder="Motivo opzionale (es. lezione annullata)" />
        <button type="button" id="btn-exc-skip" class="btn btn-secondary btn-sm">Salta lezione del ${escapeHtml(formatDateShort(occ.date))}</button>
      </div>
      <div class="subform">
        <div class="subform-title">2. Sposta questa lezione a un'altra data/orario</div>
        <div class="planner-form-grid">
          <input id="exc-move-date" type="date" class="input input-sm" value="${escapeHtml(addDays(occ.date, 1))}" />
          <input id="exc-move-start" type="time" class="input input-sm" value="${escapeHtml(occ.start_time)}" />
          <input id="exc-move-end" type="time" class="input input-sm" value="${escapeHtml(occ.end_time)}" />
          <input id="exc-move-loc" type="text" class="input input-sm" value="${escapeHtml(occ.location || "")}" placeholder="Aula" />
        </div>
        <button type="button" id="btn-exc-move" class="btn btn-primary btn-sm">Sposta occorrenza</button>
      </div>
    `;
    openModal("Gestisci singola lezione", wrap);

    wrap.querySelector("#btn-exc-skip").onclick = async () => {
      try {
        await api("/api/calendar/schedule-exceptions", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            semester_id: occ.semester_id,
            rule_id: occ.rule_id,
            course_id: occ.course_id,
            course_label: occ.course_name,
            exception_date: occ.date,
            action: "skip",
            notes: wrap.querySelector("#exc-skip-note").value.trim(),
          }),
        });
        closeModal();
        await refreshPlannerAfterMutation();
        toast("Lezione saltata per questa data");
      } catch (err) {
        toast(err.message, "err");
      }
    };

    wrap.querySelector("#btn-exc-move").onclick = async () => {
      try {
        await api("/api/calendar/schedule-exceptions", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            semester_id: occ.semester_id,
            rule_id: occ.rule_id,
            course_id: occ.course_id,
            course_label: occ.course_name,
            exception_date: occ.date,
            action: "move",
            new_date: wrap.querySelector("#exc-move-date").value,
            start_time: wrap.querySelector("#exc-move-start").value,
            end_time: wrap.querySelector("#exc-move-end").value,
            location: wrap.querySelector("#exc-move-loc").value.trim(),
            lesson_type: occ.lesson_type,
          }),
        });
        closeModal();
        await refreshPlannerAfterMutation();
        toast("Lezione spostata");
      } catch (err) {
        toast(err.message, "err");
      }
    };
  }

  function openExtraLessonModal(defaultDate) {
    const activeSem = plannerState.summary?.active_semester || plannerState.semesters[0];
    if (!activeSem) {
      toast("Crea prima un semestre da 'Semestre & Orario'", "err");
      openSemesterManagerModal();
      return;
    }
    const courseOpts = (state.courses || [])
      .map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`)
      .join("");
    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <div class="planner-form-grid">
        <div>
          <label class="small muted">Corso Teo</label>
          <select id="extra-course-id" class="input input-full">
            <option value="">(Materia libera)</option>
            ${courseOpts}
          </select>
        </div>
        <div>
          <label class="small muted">Nome materia (se non in Teo)</label>
          <input id="extra-course-label" type="text" class="input input-full" placeholder="Es. Esercitazione extra" />
        </div>
        <div>
          <label class="small muted">Data</label>
          <input id="extra-date" type="date" class="input input-full" value="${escapeHtml(defaultDate || plannerState.selectedDate)}" />
        </div>
        <div>
          <label class="small muted">Tipo</label>
          <select id="extra-type" class="input input-full">
            <option value="lezione">Lezione / Recupero</option>
            <option value="esercitazione">Esercitazione</option>
            <option value="laboratorio">Laboratorio</option>
          </select>
        </div>
        <div>
          <label class="small muted">Ora inizio</label>
          <input id="extra-start" type="time" class="input input-full" value="14:00" />
        </div>
        <div>
          <label class="small muted">Ora fine</label>
          <input id="extra-end" type="time" class="input input-full" value="16:00" />
        </div>
      </div>
      <input id="extra-loc" type="text" class="input input-full" placeholder="Aula (opzionale)" />
      <input id="extra-notes" type="text" class="input input-full" placeholder="Note (es. Recupero lezione saltata)" />
      <div class="row-gap" style="justify-content:flex-end;margin-top:8px;">
        <button type="button" id="btn-extra-cancel" class="btn btn-ghost btn-sm">Annulla</button>
        <button type="button" id="btn-extra-save" class="btn btn-primary btn-sm">Aggiungi lezione extra</button>
      </div>
    `;
    openModal("Aggiungi lezione extra / recupero", wrap);
    wrap.querySelector("#btn-extra-cancel").onclick = closeModal;
    wrap.querySelector("#btn-extra-save").onclick = async () => {
      try {
        await api("/api/calendar/schedule-exceptions", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            semester_id: activeSem.id,
            course_id: wrap.querySelector("#extra-course-id").value || null,
            course_label: wrap.querySelector("#extra-course-label").value.trim(),
            exception_date: wrap.querySelector("#extra-date").value,
            action: "extra",
            start_time: wrap.querySelector("#extra-start").value,
            end_time: wrap.querySelector("#extra-end").value,
            lesson_type: wrap.querySelector("#extra-type").value,
            location: wrap.querySelector("#extra-loc").value.trim(),
            notes: wrap.querySelector("#extra-notes").value.trim(),
          }),
        });
        closeModal();
        await refreshPlannerAfterMutation();
        toast("Lezione extra aggiunta");
      } catch (err) {
        toast(err.message, "err");
      }
    };
  }

  function openGoalModal(existing = null, defaults = {}) {
    const gran = existing?.granularity || defaults.granularity || "daily";
    const today = toIsoDate(new Date());
    const initDate = existing?.target_date || defaults.target_date || today;
    const initWeek = existing?.week_start || defaults.week_start || mondayIso(initDate);

    const courseOpts = (state.courses || [])
      .map(
        (c) =>
          `<option value="${escapeHtml(c.id)}" ${existing?.course_id === c.id ? "selected" : ""}>${escapeHtml(c.name)}</option>`
      )
      .join("");
    const examOpts = (plannerState.allExams || [])
      .map(
        (ex) =>
          `<option value="${escapeHtml(ex.id)}" ${existing?.exam_id === ex.id ? "selected" : ""}>${escapeHtml(`${ex.course_name} · ${ex.exam_type_label} (${ex.exam_date})`)}</option>`
      )
      .join("");

    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <label class="small muted">Titolo obiettivo</label>
      <input id="g-title" type="text" class="input input-full" value="${escapeHtml(existing?.title || "")}" placeholder="Es. Svolgere 2 tracce scritte di flessione deviata" />
      <div class="planner-form-grid">
        <div>
          <label class="small muted">Tipo obiettivo</label>
          <select id="g-gran" class="input input-full">
            <option value="daily" ${gran === "daily" ? "selected" : ""}>Giornaliero</option>
            <option value="weekly" ${gran === "weekly" ? "selected" : ""}>Settimanale</option>
          </select>
        </div>
        <div>
          <label class="small muted">Focus preparazione</label>
          <select id="g-focus" class="input input-full">
            ${Object.entries(PREP_FOCUS_LABELS)
              .map(([k, lbl]) => `<option value="${k}" ${(existing?.prep_focus || "generale") === k ? "selected" : ""}>${lbl}</option>`)
              .join("")}
          </select>
        </div>
        <div id="g-date-wrap">
          <label class="small muted">Data obiettivo</label>
          <input id="g-date" type="date" class="input input-full" value="${escapeHtml(initDate)}" />
        </div>
        <div id="g-week-wrap">
          <label class="small muted">Settimana (qualsiasi giorno della settimana)</label>
          <input id="g-week" type="date" class="input input-full" value="${escapeHtml(initWeek)}" />
        </div>
        <div>
          <label class="small muted">Durata stimata (minuti)</label>
          <input id="g-mins" type="number" min="5" max="3600" class="input input-full" value="${escapeHtml(existing?.estimated_minutes || "")}" placeholder="Es. 90" />
        </div>
        <div>
          <label class="small muted">Orario opzionale (solo giornaliero)</label>
          <input id="g-time" type="time" class="input input-full" value="${escapeHtml(existing?.start_time || "")}" />
        </div>
        <div>
          <label class="small muted">Corso</label>
          <select id="g-course" class="input input-full">
            <option value="">Nessuno / Generale</option>
            ${courseOpts}
          </select>
        </div>
        <div>
          <label class="small muted">Esame collegato (Scritto / Orale)</label>
          <select id="g-exam" class="input input-full">
            <option value="">Nessuno</option>
            ${examOpts}
          </select>
        </div>
      </div>
      <label class="small muted">Dettagli operativi (opzionale)</label>
      <textarea id="g-desc" class="input input-full" rows="2">${escapeHtml(existing?.description || "")}</textarea>
      <div class="row-gap" style="justify-content:flex-end;margin-top:8px;">
        <button type="button" id="btn-g-cancel" class="btn btn-ghost btn-sm">Annulla</button>
        <button type="button" id="btn-g-save" class="btn btn-primary btn-sm">Salva obiettivo</button>
      </div>
    `;

    openModal(existing ? "Modifica obiettivo" : "Nuovo obiettivo di studio", wrap, { wide: true });

    const syncGranUi = () => {
      const isDaily = wrap.querySelector("#g-gran").value === "daily";
      wrap.querySelector("#g-date-wrap").classList.toggle("hidden", !isDaily);
      wrap.querySelector("#g-week-wrap").classList.toggle("hidden", isDaily);
    };
    wrap.querySelector("#g-gran").onchange = syncGranUi;
    syncGranUi();

    wrap.querySelector("#btn-g-cancel").onclick = closeModal;
    wrap.querySelector("#btn-g-save").onclick = async () => {
      const btn = wrap.querySelector("#btn-g-save");
      setButtonLoading(btn, true, "Salvataggio...");
      const gVal = wrap.querySelector("#g-gran").value;
      const minsRaw = wrap.querySelector("#g-mins").value;
      const payload = {
        granularity: gVal,
        target_date: gVal === "daily" ? wrap.querySelector("#g-date").value : "",
        week_start: gVal === "weekly" ? wrap.querySelector("#g-week").value : "",
        start_time: gVal === "daily" ? wrap.querySelector("#g-time").value : "",
        estimated_minutes: minsRaw ? Number(minsRaw) : null,
        course_id: wrap.querySelector("#g-course").value || null,
        exam_id: wrap.querySelector("#g-exam").value || null,
        prep_focus: wrap.querySelector("#g-focus").value,
        title: wrap.querySelector("#g-title").value.trim(),
        description: wrap.querySelector("#g-desc").value.trim(),
      };
      try {
        if (existing) {
          await api(`/api/planner/goals/${existing.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
        } else {
          await api("/api/planner/goals", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
        }
        closeModal();
        await refreshPlannerAfterMutation();
        toast("Obiettivo salvato");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        setButtonLoading(btn, false);
      }
    };
  }

  function openStudyProfileModal() {
    const p = plannerState.profile || {};
    const restSet = new Set(p.rest_days || []);
    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <p class="muted small" style="margin:0;">
        La Chat Strategica usa sempre questi parametri insieme alle ore di lezione del semestre per proporre obiettivi giornalieri realistici.
      </p>
      <div class="planner-form-grid">
        <div>
          <label class="small muted">Ore studio nei giorni con lezione</label>
          <input id="prof-lec-h" type="number" step="0.5" min="0" max="16" class="input input-full" value="${escapeHtml(p.lecture_day_hours ?? 2.5)}" />
        </div>
        <div>
          <label class="small muted">Ore studio nei giorni liberi</label>
          <input id="prof-free-h" type="number" step="0.5" min="0" max="16" class="input input-full" value="${escapeHtml(p.free_day_hours ?? 6.0)}" />
        </div>
      </div>
      <div>
        <label class="small muted">Giorni di riposo preferiti</label>
        <div class="row-gap wrap" style="margin-top:6px;">
          ${WEEKDAYS_SHORT.map(
            (w, i) => `
            <label class="checkbox-label small">
              <input type="checkbox" class="prof-rest-chk" value="${i}" ${restSet.has(i) ? "checked" : ""} />
              ${w}
            </label>`
          ).join("")}
        </div>
      </div>
      <div>
        <label class="small muted">Fascia oraria preferita</label>
        <select id="prof-slot" class="input input-full">
          <option value="mattina" ${p.preferred_slot === "mattina" ? "selected" : ""}>Mattina</option>
          <option value="pomeriggio" ${p.preferred_slot === "pomeriggio" ? "selected" : ""}>Pomeriggio</option>
          <option value="sera" ${p.preferred_slot === "sera" ? "selected" : ""}>Sera</option>
          <option value="misto" ${(p.preferred_slot || "misto") === "misto" ? "selected" : ""}>Misto / Flessibile</option>
        </select>
      </div>
      <div>
        <label class="small muted">Note personali sul metodo o vincoli fissi</label>
        <textarea id="prof-notes" class="input input-full" rows="2" placeholder="Es. Preferisco fare esercizi scritti al mattino e ripetere per l'orale nel pomeriggio; giovedì sera palestra.">${escapeHtml(p.notes || "")}</textarea>
      </div>
      <div class="row-gap" style="justify-content:flex-end;margin-top:8px;">
        <button type="button" id="btn-prof-cancel" class="btn btn-ghost btn-sm">Annulla</button>
        <button type="button" id="btn-prof-save" class="btn btn-primary btn-sm">Salva preferenze</button>
      </div>
    `;
    openModal("Preferenze di disponibilità allo studio", wrap);
    wrap.querySelector("#btn-prof-cancel").onclick = closeModal;
    wrap.querySelector("#btn-prof-save").onclick = async () => {
      const btn = wrap.querySelector("#btn-prof-save");
      setButtonLoading(btn, true, "Salvataggio...");
      const restDays = Array.from(wrap.querySelectorAll(".prof-rest-chk:checked")).map((c) => Number(c.value));
      try {
        const res = await api("/api/planner/profile", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            lecture_day_hours: Number(wrap.querySelector("#prof-lec-h").value),
            free_day_hours: Number(wrap.querySelector("#prof-free-h").value),
            rest_days: restDays,
            preferred_slot: wrap.querySelector("#prof-slot").value,
            notes: wrap.querySelector("#prof-notes").value.trim(),
          }),
        });
        plannerState.profile = res.profile;
        closeModal();
        renderPlannerShell();
        toast("Preferenze di studio salvate");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        setButtonLoading(btn, false);
      }
    };
  }

  function openThreadFocusModal() {
    const active = plannerState.activeThread;
    if (!active) {
      toast("Invia un messaggio o crea una nuova chat prima di impostare il focus", "err");
      return;
    }
    const selCourses = new Set(active.focus_course_ids || []);
    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <p class="muted small" style="margin:0;">
        Scegli se la Chat Strategica deve ragionare su <strong>tutti i corsi</strong> oppure concentrarsi in dettaglio su specifici corsi o su una singola prova d'esame.
      </p>
      <div>
        <label class="small muted">Esame specifico in focus (opzionale)</label>
        <select id="tf-exam" class="input input-full">
          <option value="">Nessun esame singolo (usa tutti gli esami dei corsi selezionati)</option>
          ${(plannerState.allExams || [])
            .map(
              (ex) =>
                `<option value="${escapeHtml(ex.id)}" ${active.focus_exam_id === ex.id ? "selected" : ""}>${escapeHtml(`${ex.course_name} · ${ex.exam_type_label} (${ex.exam_date})`)}</option>`
            )
            .join("")}
        </select>
      </div>
      <div>
        <label class="small muted">Corsi in focus (lascia tutti deselezionati per "Tutti i corsi")</label>
        <div class="planner-focus-checks">
          ${(state.courses || [])
            .map(
              (c) => `
              <label class="checkbox-label small">
                <input type="checkbox" class="tf-course-chk" value="${escapeHtml(c.id)}" ${selCourses.has(c.id) ? "checked" : ""} />
                ${escapeHtml(c.name)}
              </label>`
            )
            .join("")}
        </div>
      </div>
      <div class="row-gap" style="justify-content:flex-end;margin-top:8px;">
        <button type="button" id="btn-tf-cancel" class="btn btn-ghost btn-sm">Annulla</button>
        <button type="button" id="btn-tf-save" class="btn btn-primary btn-sm">Salva focus</button>
      </div>
    `;
    openModal("Focus della conversazione", wrap);
    wrap.querySelector("#btn-tf-cancel").onclick = closeModal;
    wrap.querySelector("#btn-tf-save").onclick = async () => {
      const cids = Array.from(wrap.querySelectorAll(".tf-course-chk:checked")).map((c) => c.value);
      const eid = wrap.querySelector("#tf-exam").value || "";
      try {
        const res = await api(`/api/planner/threads/${active.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ focus_course_ids: cids, focus_exam_id: eid }),
        });
        plannerState.activeThread = res.thread;
        const idx = plannerState.threads.findIndex((t) => t.id === active.id);
        if (idx !== -1) plannerState.threads[idx] = { ...plannerState.threads[idx], ...res.thread };
        closeModal();
        renderStrategicChatTab($("planner-tab-body"));
        toast("Focus aggiornato");
      } catch (err) {
        toast(err.message, "err");
      }
    };
  }

  function openRenameThreadModal(thread) {
    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <input id="rt-title" type="text" class="input input-full" value="${escapeHtml(thread.title)}" />
      <div class="row-gap" style="justify-content:flex-end;margin-top:8px;">
        <button type="button" id="btn-rt-cancel" class="btn btn-ghost btn-sm">Annulla</button>
        <button type="button" id="btn-rt-save" class="btn btn-primary btn-sm">Salva</button>
      </div>
    `;
    openModal("Rinomina conversazione", wrap);
    wrap.querySelector("#btn-rt-cancel").onclick = closeModal;
    wrap.querySelector("#btn-rt-save").onclick = async () => {
      const title = wrap.querySelector("#rt-title").value.trim();
      if (!title) return;
      try {
        await api(`/api/planner/threads/${thread.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title }),
        });
        closeModal();
        await loadThreadsData(plannerState.activeThreadId);
        renderStrategicChatTab($("planner-tab-body"));
      } catch (err) {
        toast(err.message, "err");
      }
    };
  }

  function formatGoogleSyncStats(stats) {
    if (!stats) return "";
    const parts = [];
    const evTot = (stats.events_created || 0) + (stats.events_updated || 0) + (stats.events_deleted || 0);
    const tkTot = (stats.tasks_created || 0) + (stats.tasks_updated || 0) + (stats.tasks_deleted || 0);
    const pullTot =
      (stats.pulled_tasks_updated || 0) +
      (stats.pulled_tasks_created || 0) +
      (stats.pulled_tasks_deleted || 0) +
      (stats.pulled_exams_updated || 0);
    if (evTot) {
      parts.push(
        `eventi: +${stats.events_created || 0}/~${stats.events_updated || 0}/-${stats.events_deleted || 0}`
      );
    }
    if (tkTot) {
      parts.push(
        `task: +${stats.tasks_created || 0}/~${stats.tasks_updated || 0}/-${stats.tasks_deleted || 0}`
      );
    }
    if (pullTot) {
      parts.push(`aggiornati da Google: ${pullTot}`);
    }
    return parts.length ? parts.join(" · ") : "tutto già allineato";
  }

  async function runGoogleSyncNow(triggerBtn = null) {
    if (triggerBtn) setButtonLoading(triggerBtn, true, "Sync...");
    try {
      const res = await api("/api/google/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ direction: "both", pull_teo_first: true }),
      });
      if (res.status) plannerState.googleStatus = res.status;
      if (res.ok) {
        toast(`Sync Google completata (${formatGoogleSyncStats(res.stats)})`);
        await refreshPlannerAfterMutation();
      } else {
        toast(res.error || "Errore durante la sincronizzazione Google", "err");
        if (isPlannerVisible()) renderPlannerShell();
      }
      return res;
    } catch (err) {
      toast(err.message || "Errore sincronizzazione Google", "err");
      return { ok: false, error: err.message };
    } finally {
      if (triggerBtn) setButtonLoading(triggerBtn, false);
    }
  }

  async function openGoogleSyncModal() {
    let status;
    try {
      status = await api("/api/google/status");
      plannerState.googleStatus = status;
    } catch (err) {
      toast(err.message || "Impossibile caricare stato Google", "err");
      return;
    }

    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack google-sync-modal";

    function renderModalContent(st, resources = null) {
      const s = st.settings || {};
      const connected = Boolean(st.connected);
      const configured = Boolean(st.configured);
      const dotClass = !connected
        ? "is-disconnected"
        : st.last_error || st.auth_error_paused
          ? "is-error"
          : "is-connected";
      const lastSyncLabel = st.last_sync_at
        ? `Ultima sync: ${st.last_sync_at.replace("T", " ").slice(0, 16)} UTC`
        : "Nessuna sincronizzazione eseguita ancora";

      const calOptions = [];
      if (resources?.calendars?.length) {
        resources.calendars.forEach((c) => {
          const sel = c.id === s.gcal_calendar_id ? "selected" : "";
          const badge = c.primary ? " (Principale)" : "";
          calOptions.push(
            `<option value="${escapeHtml(c.id)}" data-name="${escapeHtml(c.summary)}" ${sel}>${escapeHtml(c.summary + badge)}</option>`
          );
        });
      }
      if (s.gcal_calendar_id && !resources?.calendars?.some((c) => c.id === s.gcal_calendar_id)) {
        calOptions.unshift(
          `<option value="${escapeHtml(s.gcal_calendar_id)}" data-name="${escapeHtml(s.gcal_calendar_name || s.gcal_calendar_id)}" selected>${escapeHtml(s.gcal_calendar_name || s.gcal_calendar_id)}</option>`
        );
      }
      if (!calOptions.length) {
        calOptions.push(`<option value="" data-name="">Crea automaticamente "Teo — Università"</option>`);
      }

      const tlOptions = [];
      if (resources?.tasklists?.length) {
        resources.tasklists.forEach((tl) => {
          const sel = tl.id === s.gcal_tasklist_id ? "selected" : "";
          tlOptions.push(
            `<option value="${escapeHtml(tl.id)}" data-name="${escapeHtml(tl.title)}" ${sel}>${escapeHtml(tl.title)}</option>`
          );
        });
      }
      if (s.gcal_tasklist_id && !resources?.tasklists?.some((tl) => tl.id === s.gcal_tasklist_id)) {
        tlOptions.unshift(
          `<option value="${escapeHtml(s.gcal_tasklist_id)}" data-name="${escapeHtml(s.gcal_tasklist_name || s.gcal_tasklist_id)}" selected>${escapeHtml(s.gcal_tasklist_name || s.gcal_tasklist_id)}</option>`
        );
      }
      if (!tlOptions.length) {
        tlOptions.push(`<option value="" data-name="">Crea automaticamente "Teo — Piano Studio"</option>`);
      }

      wrap.innerHTML = `
        <div class="google-status-banner ${connected ? "is-connected" : ""}">
          <div class="google-status-banner-main">
            <span class="google-status-dot ${dotClass}" aria-hidden="true"></span>
            <div>
              <div style="font-weight:600;">
                ${connected ? `Connesso come ${escapeHtml(st.account_email || "account Google")}` : "Google Calendar & Tasks non collegato"}
              </div>
              <div class="small muted">
                ${connected ? `${escapeHtml(lastSyncLabel)} · ${st.linked_events_count || 0} eventi · ${st.linked_tasks_count || 0} task collegati` : "Sincronizza lezioni, esami e obiettivi (con checkbox bidirezionali) tra Teo, Google Calendar e telefono."}
              </div>
            </div>
          </div>
          ${
            connected
              ? `<div class="row-gap">
                   <button type="button" id="btn-gcal-sync-now" class="btn btn-primary btn-sm">Sincronizza ora</button>
                   <button type="button" id="btn-gcal-disconnect" class="btn btn-ghost btn-sm">Scollega</button>
                 </div>`
              : ""
          }
        </div>

        ${
          st.last_error
            ? `<div class="google-alert google-alert-err small">${escapeHtml(st.last_error)}</div>`
            : ""
        }
        ${
          st.redirect_uri_warning
            ? `<div class="google-alert google-alert-warn small">${escapeHtml(st.redirect_uri_warning)}</div>`
            : ""
        }

        <details class="google-setup-details" ${!connected ? "open" : ""}>
          <summary class="google-setup-summary">
            <span>1. Credenziali OAuth 2.0 (Google Cloud Console)</span>
            <span class="small muted">${configured ? `Configurate (${escapeHtml(st.client_id_hint)})` : "Da configurare"}</span>
          </summary>
          <div class="google-setup-body">
            <ol class="google-guide-list small muted">
              <li>Apri <strong>Google Cloud Console</strong> → crea (o seleziona) un progetto gratuito.</li>
              <li>In <strong>API e servizi → Libreria</strong> abilita sia <strong>Google Calendar API</strong> sia <strong>Google Tasks API</strong>.</li>
              <li>In <strong>Schermata consenso OAuth</strong> (Esterno) aggiungiti come <em>Utente di test</em> (oppure clicca <em>Pubblica app</em> per evitare il rinnovo ogni 7 giorni su account Gmail personale).</li>
              <li>In <strong>Credenziali → Crea credenziali → ID client OAuth</strong> scegli <strong>Applicazione desktop</strong>, scarica il file <code>client_secret_*.json</code> e caricalo qui sotto.</li>
            </ol>
            <div class="small muted google-multipc-note">
              <strong>PC fisso + Portatile + Server:</strong> carica lo stesso file <code>.json</code> anche sul portatile e clicca <em>Connetti con Google</em>. Calendario, lista Tasks e mappature vengono sincronizzati tramite il tuo server Teo per evitare duplicati (sul server centrale non serve collegare Google).
            </div>

            <div class="row-gap wrap" style="align-items:center;">
              <label class="btn btn-secondary btn-sm" style="cursor:pointer;">
                Carica file JSON Google
                <input id="gcal-json-file" type="file" accept=".json,application/json" style="display:none;" />
              </label>
              <span class="small muted">oppure incolla il JSON / inserisci Client ID e Secret manualmente</span>
            </div>

            <textarea id="gcal-raw-json" class="input input-full" rows="3" placeholder='Incolla qui il contenuto di client_secret_....json (opzionale)'></textarea>

            <div class="planner-form-grid">
              <div>
                <label class="small muted">Client ID</label>
                <input id="gcal-client-id" type="text" class="input input-full" placeholder="${configured ? escapeHtml(st.client_id_hint) : "xxxx.apps.googleusercontent.com"}" />
              </div>
              <div>
                <label class="small muted">Client Secret</label>
                <input id="gcal-client-secret" type="password" class="input input-full" placeholder="${st.has_client_secret ? "Configurato — lascia vuoto per mantenerlo" : "GOCSPX-..."}" />
              </div>
            </div>

            ${
              st.redirect_uri_hint
                ? `<div class="small muted google-redirect-row">
                     <span>URI reindirizzamento (solo se usi client Web): <code>${escapeHtml(st.redirect_uri_hint)}</code></span>
                     <button type="button" id="btn-gcal-copy-uri" class="btn btn-ghost btn-sm">Copia</button>
                   </div>`
                : ""
            }

            <div class="row-gap wrap" style="justify-content:space-between;margin-top:4px;">
              <div class="row-gap">
                <button type="button" id="btn-gcal-save-creds" class="btn btn-secondary btn-sm">Salva credenziali</button>
                <button type="button" id="btn-gcal-connect" class="btn btn-primary btn-sm" ${!configured ? "disabled" : ""}>
                  ${connected ? "Ricollega account Google" : "Connetti con Google"}
                </button>
              </div>
              ${
                configured
                  ? `<button type="button" id="btn-gcal-delete-creds" class="btn btn-ghost btn-sm" style="color:var(--danger);">Rimuovi credenziali</button>`
                  : ""
              }
            </div>
          </div>
        </details>

        <div class="google-options-section ${!connected ? "is-dimmed" : ""}">
          <div class="row-gap" style="justify-content:space-between;align-items:center;">
            <strong class="small">2. Destinazioni &amp; Opzioni di sincronizzazione</strong>
            ${
              connected
                ? `<div class="row-gap">
                     <button type="button" id="btn-gcal-reload-res" class="btn btn-ghost btn-sm">Ricarica liste</button>
                     <button type="button" id="btn-gcal-ensure-def" class="btn btn-ghost btn-sm">Usa calendari dedicati Teo</button>
                   </div>`
                : ""
            }
          </div>

          <div class="planner-form-grid">
            <div>
              <label class="small muted">Calendario Google (lezioni, esami, blocchi)</label>
              <select id="gcal-cal-select" class="input input-full" ${!connected ? "disabled" : ""}>${calOptions.join("")}</select>
            </div>
            <div>
              <label class="small muted">Lista Google Tasks (obiettivi studio)</label>
              <select id="gcal-tl-select" class="input input-full" ${!connected ? "disabled" : ""}>${tlOptions.join("")}</select>
            </div>
          </div>

          <div class="planner-form-grid">
            <div>
              <label class="small muted">Blocchi di studio su Google Calendar</label>
              <select id="gcal-goals-cal-mode" class="input input-full">
                <option value="timed" ${s.gcal_sync_goals_calendar === "timed" ? "selected" : ""}>Solo obiettivi giornalieri con orario (consigliato)</option>
                <option value="all" ${s.gcal_sync_goals_calendar === "all" ? "selected" : ""}>Tutti gli obiettivi giornalieri</option>
                <option value="off" ${s.gcal_sync_goals_calendar === "off" ? "selected" : ""}>Disattivato (solo Google Tasks)</option>
              </select>
            </div>
            <div>
              <label class="small muted">Fuso orario (IANA)</label>
              <input id="gcal-timezone" type="text" class="input input-full" value="${escapeHtml(s.gcal_timezone || "Europe/Rome")}" placeholder="Europe/Rome" />
            </div>
          </div>

          <div class="google-checks-grid">
            <label class="checkbox-label"><input id="gcal-sync-lessons" type="checkbox" ${s.gcal_sync_lessons !== false ? "checked" : ""} /> Lezioni del semestre (ricorrenti con pause ed eccezioni)</label>
            <label class="checkbox-label"><input id="gcal-sync-exams" type="checkbox" ${s.gcal_sync_exams !== false ? "checked" : ""} /> Esami (Scritto / Orale con promemoria 24h e 2h)</label>
            <label class="checkbox-label"><input id="gcal-sync-tasks" type="checkbox" ${s.gcal_sync_goals_tasks !== false ? "checked" : ""} /> Obiettivi giornalieri su <strong>Google Tasks</strong> (visibili in Google Calendar con spunta)</label>
            <label class="checkbox-label"><input id="gcal-bidir-tasks" type="checkbox" ${s.gcal_bidir_tasks !== false ? "checked" : ""} /> Sync <strong>bidirezionale</strong> task (spunta, titolo e scadenza da Google → Teo)</label>
            <label class="checkbox-label"><input id="gcal-import-tasks" type="checkbox" ${s.gcal_import_new_tasks !== false ? "checked" : ""} /> Importa nuovi task creati direttamente nella lista Google Tasks</label>
            <label class="checkbox-label"><input id="gcal-bidir-exams" type="checkbox" ${s.gcal_bidir_exams ? "checked" : ""} /> Aggiorna data/orario/luogo esami se spostati su Google Calendar</label>
            <label class="checkbox-label"><input id="gcal-local-auto" type="checkbox" ${s.google_local_auto_sync !== false ? "checked" : ""} /> Sincronizzazione automatica su questo PC (ogni 5 min e ad ogni modifica)</label>
          </div>
        </div>

        <div class="row-gap" style="justify-content:flex-end;margin-top:6px;">
          <button type="button" id="btn-gcal-close" class="btn btn-ghost btn-sm">Chiudi</button>
          <button type="button" id="btn-gcal-save-opts" class="btn btn-secondary btn-sm">Salva opzioni</button>
          ${connected ? `<button type="button" id="btn-gcal-save-and-sync" class="btn btn-primary btn-sm">Salva e sincronizza</button>` : ""}
        </div>
      `;

      // Bind file upload for Google JSON
      const fileInput = wrap.querySelector("#gcal-json-file");
      if (fileInput) {
        fileInput.onchange = () => {
          const f = fileInput.files?.[0];
          if (!f) return;
          const reader = new FileReader();
          reader.onload = async () => {
            const text = String(reader.result || "");
            wrap.querySelector("#gcal-raw-json").value = text;
            try {
              const updated = await api("/api/google/credentials", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ raw_json: text }),
              });
              plannerState.googleStatus = updated;
              toast("Credenziali Google caricate: ora clicca 'Connetti con Google'");
              renderModalContent(updated, resources);
            } catch (err) {
              toast(err.message || "File JSON credenziali non valido", "err");
            }
          };
          reader.readAsText(f);
        };
      }

      const copyBtn = wrap.querySelector("#btn-gcal-copy-uri");
      if (copyBtn && st.redirect_uri_hint) {
        copyBtn.onclick = async () => {
          try {
            await navigator.clipboard.writeText(st.redirect_uri_hint);
            toast("URI copiato negli appunti");
          } catch {
            toast(st.redirect_uri_hint);
          }
        };
      }

      wrap.querySelector("#btn-gcal-save-creds").onclick = async () => {
        const btn = wrap.querySelector("#btn-gcal-save-creds");
        setButtonLoading(btn, true, "Salvataggio...");
        try {
          const updated = await api("/api/google/credentials", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              raw_json: wrap.querySelector("#gcal-raw-json").value.trim(),
              client_id: wrap.querySelector("#gcal-client-id").value.trim(),
              client_secret: wrap.querySelector("#gcal-client-secret").value.trim(),
            }),
          });
          plannerState.googleStatus = updated;
          toast("Credenziali Google salvate");
          renderModalContent(updated, resources);
        } catch (err) {
          toast(err.message || "Errore salvataggio credenziali", "err");
        } finally {
          setButtonLoading(btn, false);
        }
      };

      wrap.querySelector("#btn-gcal-connect").onclick = async () => {
        const btn = wrap.querySelector("#btn-gcal-connect");
        setButtonLoading(btn, true, "Apertura Google...");
        try {
          const res = await api("/api/google/oauth/start");
          window.location.href = res.auth_url;
        } catch (err) {
          toast(err.message || "Impossibile avviare il login Google", "err");
          setButtonLoading(btn, false);
        }
      };

      const delCredsBtn = wrap.querySelector("#btn-gcal-delete-creds");
      if (delCredsBtn) {
        delCredsBtn.onclick = async () => {
          if (!confirm("Rimuovere completamente le credenziali OAuth Google salvate su questo PC?")) return;
          try {
            const updated = await api("/api/google/credentials", { method: "DELETE" });
            plannerState.googleStatus = updated;
            toast("Credenziali Google rimosse da questo PC");
            renderModalContent(updated, null);
            if (isPlannerVisible()) renderPlannerShell();
          } catch (err) {
            toast(err.message, "err");
          }
        };
      }

      const discBtn = wrap.querySelector("#btn-gcal-disconnect");
      if (discBtn) {
        discBtn.onclick = async () => {
          if (!confirm("Scollegare l'account Google su questo PC? (Gli eventi già su Google non verranno cancellati.)")) return;
          try {
            const updated = await api("/api/google/disconnect", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ clear_credentials: false }),
            });
            plannerState.googleStatus = updated;
            toast("Account Google scollegato");
            renderModalContent(updated, null);
            if (isPlannerVisible()) renderPlannerShell();
          } catch (err) {
            toast(err.message, "err");
          }
        };
      }

      const syncNowBtn = wrap.querySelector("#btn-gcal-sync-now");
      if (syncNowBtn) {
        syncNowBtn.onclick = async () => {
          const res = await runGoogleSyncNow(syncNowBtn);
          if (res?.status) renderModalContent(res.status, resources);
        };
      }

      const reloadResBtn = wrap.querySelector("#btn-gcal-reload-res");
      if (reloadResBtn) {
        reloadResBtn.onclick = async () => {
          setButtonLoading(reloadResBtn, true, "Caricamento...");
          try {
            const freshRes = await api("/api/google/resources");
            renderModalContent(plannerState.googleStatus || st, freshRes);
            toast("Liste Google aggiornate");
          } catch (err) {
            toast(err.message, "err");
          } finally {
            setButtonLoading(reloadResBtn, false);
          }
        };
      }

      const ensureDefBtn = wrap.querySelector("#btn-gcal-ensure-def");
      if (ensureDefBtn) {
        ensureDefBtn.onclick = async () => {
          setButtonLoading(ensureDefBtn, true, "Creazione...");
          try {
            const defRes = await api("/api/google/resources/ensure-defaults", { method: "POST" });
            const freshRes = await api("/api/google/resources").catch(() => resources);
            if (defRes.status) plannerState.googleStatus = defRes.status;
            toast("Calendario e lista dedicati Teo selezionati");
            renderModalContent(plannerState.googleStatus || st, freshRes);
          } catch (err) {
            toast(err.message, "err");
          } finally {
            setButtonLoading(ensureDefBtn, false);
          }
        };
      }

      async function saveOptionsFromForm() {
        const calSel = wrap.querySelector("#gcal-cal-select");
        const tlSel = wrap.querySelector("#gcal-tl-select");
        const calOpt = calSel?.selectedOptions?.[0];
        const tlOpt = tlSel?.selectedOptions?.[0];
        const payload = {
          gcal_sync_lessons: wrap.querySelector("#gcal-sync-lessons").checked,
          gcal_sync_exams: wrap.querySelector("#gcal-sync-exams").checked,
          gcal_sync_goals_tasks: wrap.querySelector("#gcal-sync-tasks").checked,
          gcal_sync_goals_calendar: wrap.querySelector("#gcal-goals-cal-mode").value,
          gcal_bidir_tasks: wrap.querySelector("#gcal-bidir-tasks").checked,
          gcal_import_new_tasks: wrap.querySelector("#gcal-import-tasks").checked,
          gcal_bidir_exams: wrap.querySelector("#gcal-bidir-exams").checked,
          gcal_timezone: wrap.querySelector("#gcal-timezone").value.trim(),
          google_local_auto_sync: wrap.querySelector("#gcal-local-auto").checked,
        };
        if (connected && calSel && calSel.value) {
          payload.gcal_calendar_id = calSel.value;
          payload.gcal_calendar_name = calOpt?.dataset?.name || calOpt?.textContent || "";
        }
        if (connected && tlSel && tlSel.value) {
          payload.gcal_tasklist_id = tlSel.value;
          payload.gcal_tasklist_name = tlOpt?.dataset?.name || tlOpt?.textContent || "";
        }
        const updated = await api("/api/google/settings", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        plannerState.googleStatus = updated;
        return updated;
      }

      wrap.querySelector("#btn-gcal-close").onclick = closeModal;
      wrap.querySelector("#btn-gcal-save-opts").onclick = async () => {
        const btn = wrap.querySelector("#btn-gcal-save-opts");
        setButtonLoading(btn, true, "Salvataggio...");
        try {
          const updated = await saveOptionsFromForm();
          toast("Opzioni Google salvate");
          renderModalContent(updated, resources);
          if (isPlannerVisible()) renderPlannerShell();
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(btn, false);
        }
      };

      const saveSyncBtn = wrap.querySelector("#btn-gcal-save-and-sync");
      if (saveSyncBtn) {
        saveSyncBtn.onclick = async () => {
          setButtonLoading(saveSyncBtn, true, "Sincronizzazione...");
          try {
            await saveOptionsFromForm();
            const res = await runGoogleSyncNow(null);
            if (res?.status) renderModalContent(res.status, resources);
          } catch (err) {
            toast(err.message, "err");
          } finally {
            setButtonLoading(saveSyncBtn, false);
          }
        };
      }
    }

    openModal("Google Calendar & Tasks", wrap);
    renderModalContent(status, null);

    if (status.connected) {
      api("/api/google/resources")
        .then((res) => {
          if (wrap.isConnected) {
            renderModalContent(plannerState.googleStatus || status, res);
          }
        })
        .catch(() => {
          // Keep current selected IDs visible even if offline
        });
    }
  }

  async function handleGoogleAuthQueryParams() {
    const params = new URLSearchParams(window.location.search);
    const authRes = params.get("google_auth");
    if (!authRes) return;
    const authErr = params.get("google_error") || "";
    params.delete("google_auth");
    params.delete("google_error");
    const cleanQuery = params.toString();
    const cleanUrl = `${window.location.pathname}${cleanQuery ? `?${cleanQuery}` : ""}${window.location.hash}`;
    history.replaceState(null, "", cleanUrl);

    if (authRes === "ok") {
      toast("Account Google collegato! Avvio apertura configurazione...");
      await open("calendar", { updateHash: false });
      await openGoogleSyncModal();
    } else {
      toast(`Collegamento Google non riuscito: ${authErr || "annullato"}`, "err");
      await open("calendar", { updateHash: false });
      await openGoogleSyncModal();
    }
  }

  function openIcsExportModal() {
    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <p class="muted small" style="margin:0;">
        Scarica un file <code>.ics</code> compatibile con Google Calendar, Apple Calendar e Thunderbird.
      </p>
      <label class="checkbox-label"><input id="ics-exams" type="checkbox" checked /> Includi Esami (Scritto / Orale con promemoria 24h)</label>
      <label class="checkbox-label"><input id="ics-lessons" type="checkbox" checked /> Includi Lezioni del semestre (escluse pause ed eccezioni)</label>
      <label class="checkbox-label"><input id="ics-goals" type="checkbox" /> Includi Obiettivi giornalieri di studio</label>
      <div>
        <label class="small muted">Filtra per corso (opzionale)</label>
        <select id="ics-course" class="input input-full">
          <option value="">Tutti i corsi</option>
          ${(state.courses || []).map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`).join("")}
        </select>
      </div>
      <div class="row-gap" style="justify-content:flex-end;margin-top:8px;">
        <button type="button" id="btn-ics-cancel" class="btn btn-ghost btn-sm">Annulla</button>
        <button type="button" id="btn-ics-download" class="btn btn-primary btn-sm">Scarica teo-calendario.ics</button>
      </div>
    `;
    openModal("Esporta calendario (.ics)", wrap);
    wrap.querySelector("#btn-ics-cancel").onclick = closeModal;
    wrap.querySelector("#btn-ics-download").onclick = () => {
      const qs = new URLSearchParams({
        include_exams: String(wrap.querySelector("#ics-exams").checked),
        include_lessons: String(wrap.querySelector("#ics-lessons").checked),
        include_goals: String(wrap.querySelector("#ics-goals").checked),
      });
      const cid = wrap.querySelector("#ics-course").value;
      if (cid) qs.set("course_id", cid);
      window.location.href = `/api/calendar/export.ics?${qs.toString()}`;
      closeModal();
      toast("Download calendario .ics avviato");
    };
  }

  function openObsidianExportModal() {
    const wrap = document.createElement("div");
    wrap.className = "planner-modal-stack";
    wrap.innerHTML = `
      <p class="muted small" style="margin:0;">
        Salva esami e obiettivi come nota Markdown <code>_Piano Studio.md</code> nel tuo vault Obsidian (con backup automatico se già esiste).
      </p>
      <div>
        <label class="small muted">Ambito</label>
        <select id="obs-course" class="input input-full">
          <option value="">Piano generale (root del vault)</option>
          ${(state.courses || []).map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`).join("")}
        </select>
      </div>
      <label class="checkbox-label">
        <input id="obs-completed" type="checkbox" checked />
        Includi anche obiettivi già completati
      </label>
      <div class="row-gap" style="justify-content:flex-end;margin-top:8px;">
        <button type="button" id="btn-obs-cancel" class="btn btn-ghost btn-sm">Annulla</button>
        <button type="button" id="btn-obs-save" class="btn btn-success btn-sm">Salva su Obsidian</button>
      </div>
    `;
    openModal("Salva piano studio su Obsidian", wrap);
    wrap.querySelector("#btn-obs-cancel").onclick = closeModal;
    wrap.querySelector("#btn-obs-save").onclick = async () => {
      const btn = wrap.querySelector("#btn-obs-save");
      setButtonLoading(btn, true, "Salvataggio...");
      try {
        const res = await api("/api/planner/export-obsidian", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            course_id: wrap.querySelector("#obs-course").value || null,
            include_completed: wrap.querySelector("#obs-completed").checked,
          }),
        });
        closeModal();
        toast(`Piano salvato in Obsidian: ${res.rel_path}`);
      } catch (err) {
        toast(err.message, "err");
      } finally {
        setButtonLoading(btn, false);
      }
    };
  }

  async function refreshPlannerAfterMutation() {
    await Promise.all([
      loadBasePlannerData(),
      plannerState.activeTab === "calendar" ? loadCalendarData() : Promise.resolve(),
      plannerState.activeTab === "goals" ? loadGoalsData() : Promise.resolve(),
    ]);
    await refreshSidebarWidget();
    if (isPlannerVisible()) renderPlannerShell();
  }

  function init() {
    if (plannerState.initialized) return;
    plannerState.initialized = true;
    document.addEventListener("click", (e) => {
      const pop = $("planner-questions-popover");
      if (!pop || pop.classList.contains("hidden")) return;
      if (!e.target.closest(".chat-questions-nav-wrap")) {
        pop.classList.add("hidden");
        $("btn-planner-questions")?.classList.remove("active");
      }
    });
  }

  window.TeoPlanner = {
    init,
    open,
    refreshSidebarWidget,
    openGoogleSyncModal,
    handleGoogleAuthQueryParams,
    onCoursesChanged() {
      if (isPlannerVisible()) {
        refreshPlannerAfterMutation();
      }
    },
  };
})();
