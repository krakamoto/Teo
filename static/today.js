// ---------------------------------------------------------------------------
// Cockpit Oggi — Dashboard esecutiva Bento Compatto (Obsidian-First)
// ---------------------------------------------------------------------------

(() => {
  let _data = null;
  let _loading = false;
  let _addingGoal = false;

  const COURSE_COLORS = [
    "#38bdf8",
    "#818cf8",
    "#34d399",
    "#fbbf24",
    "#f472b6",
    "#fb923c",
    "#2dd4bf",
    "#a78bfa",
  ];

  function courseColor(courseId, idx = 0) {
    if (typeof window.getTeoCourseColor === "function") {
      return window.getTeoCourseColor(courseId, idx);
    }
    return COURSE_COLORS[idx % COURSE_COLORS.length];
  }

  function formatDisplayTitle(raw) {
    if (typeof window.formatCourseDisplayName === "function") {
      return window.formatCourseDisplayName(raw);
    }
    const s = String(raw || "").trim();
    return s ? s.charAt(0).toUpperCase() + s.slice(1) : "";
  }

  function formatTodayItalian(isoStr) {
    try {
      const d = isoStr ? new Date(`${isoStr}T12:00:00`) : new Date();
      const fmt = new Intl.DateTimeFormat("it-IT", {
        weekday: "long",
        day: "numeric",
        month: "long",
        year: "numeric",
      }).format(d);
      return fmt.toUpperCase();
    } catch {
      return String(isoStr || "").toUpperCase();
    }
  }

  function formatExamDateIt(isoStr) {
    try {
      const d = new Date(`${isoStr}T12:00:00`);
      return new Intl.DateTimeFormat("it-IT", {
        day: "numeric",
        month: "long",
        year: "numeric",
      }).format(d);
    } catch {
      return isoStr || "";
    }
  }

  function formatShortDateIt(isoStr) {
    try {
      const d = new Date(`${isoStr}T12:00:00`);
      return new Intl.DateTimeFormat("it-IT", {
        day: "numeric",
        month: "short",
      }).format(d);
    } catch {
      return isoStr || "";
    }
  }

  function shortCourseTag(raw) {
    const s = formatDisplayTitle(raw || "");
    if (s.length <= 18) return s || "Generale";
    const parts = s.split(/\s+/);
    if (parts.length >= 2) {
      return `${parts[0]} ${parts[parts.length - 1].slice(0, 6)}.`;
    }
    return `${s.slice(0, 16)}…`;
  }

  function doubtLabel(n) {
    return `${n} ${n === 1 ? "dubbio" : "dubbi"}`;
  }

  function examCountLabel(n) {
    return `${n} ${n === 1 ? "appello" : "appelli"}`;
  }

  function getQuotaPoolsData() {
    const q = window.state?.quota;
    if (!q || !q.available || !Array.isArray(q.pools) || q.pools.length === 0) {
      return { ok: false, tier: "Piano Google", items: [] };
    }
    const items = [];
    for (const pool of q.pools.slice(0, 2)) {
      const label = /claude/i.test(pool.label || pool.id || "")
        ? "Claude"
        : /gemini/i.test(pool.label || pool.id || "")
        ? "Gemini"
        : pool.label || pool.id || "AI";
      const w5 = pool.windows?.find((w) => w.window === "5h") || pool.windows?.[0];
      const ww = pool.windows?.find((w) => w.window === "weekly");
      if (w5) {
        items.push({
          name: `${label} 5 ore`,
          pct: Math.round(w5.remaining_pct),
          tone: /claude/i.test(label) ? "ok" : "accent",
        });
      }
      if (ww) {
        items.push({
          name: `${label} Settimana`,
          pct: Math.round(ww.remaining_pct),
          tone: /claude/i.test(label) ? "ok" : "accent",
        });
      }
    }
    return {
      ok: true,
      tier: q.plan_tier || "Google AI Pro",
      items: items.slice(0, 4),
    };
  }

  async function toggleGoal(goalId, nextStatus) {
    try {
      await api(`/api/planner/goals/${encodeURIComponent(goalId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: nextStatus }),
      });
      if (_data && Array.isArray(_data.today_goals)) {
        const g = _data.today_goals.find((x) => x.id === goalId);
        if (g) g.status = nextStatus;
      }
      render();
      if (window.TeoPlanner?.refreshSidebarWidget) {
        window.TeoPlanner.refreshSidebarWidget();
      }
    } catch (err) {
      toast(err.message || "Errore aggiornamento obiettivo", "err");
    }
  }

  async function addQuickGoal(title) {
    const clean = String(title || "").trim();
    if (!clean || _addingGoal) return;
    _addingGoal = true;
    try {
      const ex = _data?.upcoming_exams?.[0] || null;
      const body = {
        granularity: "daily",
        target_date: _data?.today || new Date().toISOString().slice(0, 10),
        title: clean,
        status: "todo",
        prep_focus: "generale",
      };
      if (ex?.course_id) body.course_id = ex.course_id;
      if (ex?.id) body.exam_id = ex.id;
      await api("/api/planner/goals", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      toast("Obiettivo aggiunto");
      await refresh();
      if (window.TeoPlanner?.refreshSidebarWidget) {
        window.TeoPlanner.refreshSidebarWidget();
      }
    } catch (err) {
      toast(err.message || "Errore creazione obiettivo", "err");
    } finally {
      _addingGoal = false;
    }
  }

  function renderHeroHtml(d) {
    const exams = d.upcoming_exams || [];
    const ex = exams[0] || null;
    const rl = d.resume_lesson || null;

    const resumeObsBtn =
      rl && rl.obsidian_uri
        ? `<button type="button" class="btn btn-obsidian btn-sm" id="today-resume-obs">↗ Riprendi su Obsidian</button>`
        : "";
    const resumeTeoBtn = rl
      ? `<button type="button" class="btn btn-primary btn-sm" id="today-resume-teo">✦ Tutor AI · ${escapeHtml(rl.number_prefix || "")}</button>`
      : `<button type="button" class="btn btn-primary btn-sm" id="today-open-first-course">Apri corsi</button>`;
    const examSimBtn =
      ex?.course_id || rl?.course_id
        ? `<button type="button" class="btn btn-secondary btn-sm" id="today-open-exam">Preparazione Esame</button>`
        : "";

    if (ex) {
      const days = Math.max(0, Number(ex.days_left) || 0);
      const circ = 2 * Math.PI * 38;
      const pctRing = Math.max(10, Math.min(100, Math.round(((30 - Math.min(days, 30)) / 30) * 100)));
      const dash = Math.round((circ * pctRing) / 100);
      const cdLabel = days === 0 ? "oggi" : `${days}g`;
      const examCourseName =
        ex.course_name ||
        (d.courses || []).find((c) => c.id === ex.course_id)?.name ||
        "";

      return `
        <section class="today-card today-hero-compact">
          <div class="today-kicker">
            <span>Prossimo esame</span>
            <span class="today-pill-muted">${escapeHtml(examCountLabel(exams.length))}</span>
          </div>
          <div class="today-hero-main">
            <div class="today-countdown-ring is-compact" aria-label="${days} giorni all'esame">
              <svg viewBox="0 0 92 92">
                <circle class="today-ring-track" cx="46" cy="46" r="38" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="6.5"/>
                <circle cx="46" cy="46" r="38" fill="none" stroke="var(--warning)" stroke-width="6.5"
                  stroke-dasharray="${dash} ${Math.round(circ)}" stroke-linecap="round" transform="rotate(-90 46 46)"/>
              </svg>
              <div class="today-ring-center">
                <div class="today-ring-num is-compact">${escapeHtml(cdLabel)}</div>
                <div class="today-ring-sub is-compact">APPELLO</div>
              </div>
            </div>
            <div class="today-hero-copy">
              <h2>${escapeHtml(ex.title)} — ${escapeHtml(formatExamDateIt(ex.exam_date))}</h2>
              <div class="today-hero-meta">${escapeHtml(formatDisplayTitle(ex.exam_type_label || ex.exam_type || "Esame"))}${ex.start_time ? ` · ${escapeHtml(ex.start_time)}` : ""}</div>
              ${examCourseName ? `<div class="today-hero-course">${escapeHtml(formatDisplayTitle(examCourseName))}</div>` : ""}
            </div>
          </div>
          <div class="today-hero-ctas is-single-row">
            ${resumeObsBtn}
            ${resumeTeoBtn}
            ${examSimBtn}
          </div>
        </section>
      `;
    }

    const totalAll = (d.courses || []).reduce((acc, c) => acc + (c.total_lessons || 0), 0);
    const doneAll = (d.courses || []).reduce((acc, c) => acc + (c.completed_lessons || 0), 0);
    const pctAll = totalAll > 0 ? Math.round((doneAll / totalAll) * 100) : 0;
    const circ = 2 * Math.PI * 38;
    const dash = Math.round((circ * Math.max(4, pctAll)) / 100);

    return `
      <section class="today-card today-hero-compact">
        <div class="today-kicker">
          <span>Studio progressivo</span>
          <span class="today-pill-muted">0 appelli</span>
        </div>
        <div class="today-hero-main">
          <div class="today-countdown-ring is-compact">
            <svg viewBox="0 0 92 92">
              <circle class="today-ring-track" cx="46" cy="46" r="38" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="6.5"/>
              <circle cx="46" cy="46" r="38" fill="none" stroke="var(--accent)" stroke-width="6.5"
                stroke-dasharray="${dash} ${Math.round(circ)}" stroke-linecap="round" transform="rotate(-90 46 46)"/>
            </svg>
            <div class="today-ring-center">
              <div class="today-ring-num is-compact">${pctAll}%</div>
              <div class="today-ring-sub is-compact is-accent">COMPLETO</div>
            </div>
          </div>
          <div class="today-hero-copy">
            <h2>${rl ? `Riprendi da ${escapeHtml(rl.number_prefix || "")} ${escapeHtml(rl.title)}` : "Pronto per la prossima sessione"}</h2>
            <div class="today-hero-meta">${doneAll} su ${totalAll} lezioni completate su ${(d.courses || []).length} corsi</div>
          </div>
        </div>
        <div class="today-hero-ctas is-single-row">
          ${resumeObsBtn}
          ${resumeTeoBtn}
          <button type="button" class="btn btn-secondary btn-sm" id="today-open-planner-hero">Aggiungi esame</button>
        </div>
      </section>
    `;
  }

  function render() {
    const root = $("today-workspace-root");
    if (!root) return;
    if (!_data) {
      root.innerHTML = '<div class="muted small" style="padding:24px">Caricamento dashboard di oggi…</div>';
      return;
    }
    const d = _data;
    const goals = d.today_goals || [];
    const goalsDone = goals.filter((g) => g.status === "done").length;
    const courses = d.courses || [];
    const visibleCourses = courses.slice(0, 4);
    const exams = d.upcoming_exams || [];
    const nextEx = exams[0] || null;
    const act = d.activity || {};
    const q = getQuotaPoolsData();
    const vaultOk = Boolean(d.vault?.exists);
    const vaultLabel = d.vault?.vault_name || (vaultOk ? "connesso" : "non trovato");

    const goalsHtml =
      goals.length === 0
        ? `<div class="today-empty-goals">
             <div class="muted small">Nessun obiettivo fissato per oggi. Aggiungine uno qui sotto.</div>
           </div>`
        : goals
            .slice(0, 5)
            .map(
              (g) => `
          <label class="today-goal-row is-compact ${g.status === "done" ? "done" : ""}">
            <input type="checkbox" class="today-goal-chk" data-goal-id="${escapeHtml(g.id)}" ${g.status === "done" ? "checked" : ""} />
            <span class="today-goal-title">${escapeHtml(g.title)}</span>
            <span class="today-goal-tag">${escapeHtml(shortCourseTag(g.course_name || "Generale"))}</span>
          </label>`
            )
            .join("");

    const coursesHtml = visibleCourses
      .map((c, idx) => {
        const pct = c.total_lessons > 0 ? Math.round((c.completed_lessons / c.total_lessons) * 100) : 0;
        const col = courseColor(c.id, idx);
        const obsUri = c.last_lesson?.obsidian_uri || "";
        return `
        <div class="today-mini-course" role="button" tabindex="0" data-course-id="${escapeHtml(c.id)}">
          <div class="today-mc-top">
            <span class="today-mc-name">
              <span>${escapeHtml(formatDisplayTitle(c.name))}</span>
            </span>
            <span class="course-color-dot is-right" style="background:${col}" aria-hidden="true"></span>
          </div>
          <div class="today-bar"><div style="width:${pct}%;background:${col}"></div></div>
          <div class="today-mc-meta">
            <span>${c.completed_lessons} / ${c.total_lessons} lezioni · <strong>${pct}%</strong></span>
            ${obsUri ? `<button type="button" class="today-mc-obs" data-obs-uri="${escapeHtml(obsUri)}" title="Apri ultima nota in Obsidian">↗ Obsidian</button>` : `<span class="muted">Apri →</span>`}
          </div>
        </div>`;
      })
      .join("");

    const quotaBarsHtml =
      q.ok && q.items.length
        ? q.items
            .map(
              (it) => `
          <div>
            <div class="today-qb-head">
              <span>${escapeHtml(it.name)}</span>
              <strong class="${it.tone}">${it.pct}% libera</strong>
            </div>
            <div class="today-bar big"><div style="width:${it.pct}%;background:${it.tone === "ok" ? "var(--success)" : "var(--accent)"}"></div></div>
          </div>`
            )
            .join("")
        : `<div class="muted small" style="grid-column:1 / -1">Lettura telemetria quota AI…</div>`;

    root.innerHTML = `
      <header class="today-topbar">
        <div class="today-greet">
          <span class="today-date-kicker">${escapeHtml(formatTodayItalian(d.today))} · COCKPIT ESECUTIVO</span>
          <h1>Oggi — Panoramica Studio</h1>
        </div>
        <button type="button" class="today-cmd-bar" id="today-cmd-trigger" title="Ricerca rapida (Ctrl+K)" aria-label="Cerca corso o lezione">
          <span>Cerca corso o lezione…</span>
          <kbd class="kbd-hint">Ctrl+K</kbd>
        </button>
        <div class="today-sys-pills">
          <button type="button" class="today-sys-pill ${vaultOk ? "ok" : "err"}" id="today-vault-pill" title="Stato Vault Obsidian">
            <span class="today-dot"></span><span>Vault Obsidian · ${escapeHtml(vaultLabel)} · ${vaultOk ? "OK" : "!"}</span>
          </button>
        </div>
      </header>

      <div class="today-bento">
        ${renderHeroHtml(d)}

        <section class="today-card today-goals-bento">
          <div class="today-kicker">
            <span>Obiettivi di oggi</span>
            <span class="today-pill-accent mono">${goalsDone} / ${goals.length} completati</span>
          </div>
          <div class="today-goals-list">${goalsHtml}</div>
          <form class="today-quick-goal-form" id="today-quick-goal-form">
            <input type="text" class="input input-sm today-quick-goal-input" id="today-quick-goal-input" placeholder="Aggiungi obiettivo rapido…" autocomplete="off" />
            <button type="submit" class="btn btn-secondary btn-sm">+ Obiettivo</button>
          </form>
        </section>

        <section class="today-card today-courses-card">
          <div class="today-kicker">
            <span>I tuoi corsi attivi</span>
            <button type="button" class="today-kicker-link" id="today-see-all-courses">${courses.length} ${courses.length === 1 ? "CORSO" : "CORSI"}</button>
          </div>
          <div class="today-courses-grid">${coursesHtml || '<div class="muted small">Nessun corso importato.</div>'}</div>
        </section>

        <section class="today-card today-queue-card">
          <div class="today-kicker">
            <span>Dubbi, Coda &amp; Esami</span>
            <span class="today-pill-warn">${escapeHtml(examCountLabel(exams.length))}</span>
          </div>
          <button type="button" class="today-q-item" id="today-q-doubts">
            <div>
              <div class="today-q-title">Dubbi pendenti</div>
              <div class="today-q-sub">${escapeHtml(d.resume_lesson?.title || "Pronti come patch per Obsidian")}</div>
            </div>
            <span class="badge ${act.pending_doubts_total > 0 ? "badge-warning" : "badge-muted"}">${escapeHtml(doubtLabel(act.pending_doubts_total || 0))}</span>
          </button>
          <button type="button" class="today-q-item" id="today-q-capture">
            <div>
              <div class="today-q-title">Coda Acquisizione OCR</div>
              <div class="today-q-sub">${act.capture_jobs_pending ? `${act.capture_jobs_pending} in elaborazione` : "Foto e PDF elaborati"}</div>
            </div>
            <span class="badge badge-muted">${act.capture_jobs_pending || 0} in coda</span>
          </button>
          <button type="button" class="today-q-item" id="today-q-exam">
            <div>
              <div class="today-q-title">${nextEx ? `${escapeHtml(formatShortDateIt(nextEx.exam_date))} · ${escapeHtml(shortCourseTag(nextEx.course_name || ""))}` : "Nessun appello"}</div>
              <div class="today-q-sub">${nextEx ? `${escapeHtml(nextEx.title)}${nextEx.start_time ? ` · ${escapeHtml(nextEx.start_time)}` : ""}` : "Aggiungi nel Calendario"}</div>
            </div>
            <span class="badge ${nextEx ? "badge-warning" : "badge-muted"}">${nextEx ? `${Math.max(0, Number(nextEx.days_left) || 0)}g` : "Piano"}</span>
          </button>
        </section>

        <section class="today-card today-quota-card">
          <div class="today-kicker">
            <span>Telemetria Quota AI</span>
            <button type="button" class="today-kicker-link" id="today-quota-details">${escapeHtml(q.tier)} · nessun rischio</button>
          </div>
          <div class="today-qbars">${quotaBarsHtml}</div>
        </section>

        <section class="today-card today-quick-card">
          <div class="today-kicker"><span>Azioni rapide</span></div>
          <div class="today-qa-grid">
            <button type="button" class="today-qa-btn" id="today-qa-exam">Preparazione Esame</button>
            <button type="button" class="today-qa-btn" id="today-qa-capture">Acquisisci appunti</button>
            <button type="button" class="today-qa-btn" id="today-qa-planner">Calendario studio</button>
            <button type="button" class="today-qa-btn is-obsidian" id="today-qa-vault">↗ Apri Vault</button>
          </div>
        </section>
      </div>
    `;

    // Bind events
    const rl = d.resume_lesson;
    $("today-cmd-trigger")?.addEventListener("click", () => $("btn-open-quick-search")?.click());
    $("today-vault-pill")?.addEventListener("click", () => $("btn-open-vault-tools")?.click());
    $("today-quota-details")?.addEventListener("click", () => openUsageModal());
    $("today-qa-capture")?.addEventListener("click", () => $("btn-open-capture")?.click());
    $("today-qa-planner")?.addEventListener("click", () => window.TeoPlanner?.open("calendar"));
    $("today-qa-vault")?.addEventListener("click", () => {
      if (rl?.obsidian_uri) openInObsidianUri(rl.obsidian_uri);
      else $("btn-open-vault-tools")?.click();
    });
    $("today-qa-exam")?.addEventListener("click", () => {
      const cid = nextEx?.course_id || rl?.course_id || courses[0]?.id;
      if (cid) selectCourse(cid, { updateHash: true, courseTab: "exam" });
      else window.TeoPlanner?.open("calendar");
    });
    $("today-open-planner-hero")?.addEventListener("click", () => window.TeoPlanner?.open("calendar"));
    $("today-q-capture")?.addEventListener("click", () => $("btn-open-capture")?.click());
    $("today-q-exam")?.addEventListener("click", () => window.TeoPlanner?.open("calendar"));
    $("today-q-doubts")?.addEventListener("click", () => {
      if (rl) {
        selectCourse(rl.course_id, { updateHash: false }).then(() => openLesson(rl.id, "chat"));
      } else if (courses[0]) {
        selectCourse(courses[0].id);
      }
    });
    $("today-see-all-courses")?.addEventListener("click", () => {
      if (typeof window.setDrawerCollapsed === "function") window.setDrawerCollapsed(false);
      if (courses[0]) selectCourse(courses[0].id);
    });
    $("today-open-first-course")?.addEventListener("click", () => {
      if (courses[0]) selectCourse(courses[0].id);
    });
    $("today-quick-goal-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = $("today-quick-goal-input");
      if (!inp) return;
      const val = inp.value;
      inp.value = "";
      await addQuickGoal(val);
    });

    if (rl) {
      $("today-resume-obs")?.addEventListener("click", () => openInObsidianUri(rl.obsidian_uri));
      $("today-resume-teo")?.addEventListener("click", async () => {
        if (state.currentCourse?.id !== rl.course_id) {
          await selectCourse(rl.course_id, { updateHash: false });
        }
        await openLesson(rl.id, "chat");
      });
    }
    if (nextEx?.course_id || rl?.course_id) {
      $("today-open-exam")?.addEventListener("click", async () => {
        const cid = nextEx?.course_id || rl.course_id;
        await selectCourse(cid, { updateHash: true, courseTab: "exam" });
      });
    }

    root.querySelectorAll(".today-mini-course").forEach((card) => {
      card.onclick = (e) => {
        if (e.target.closest(".today-mc-obs")) return;
        selectCourse(card.dataset.courseId);
      };
      card.onkeydown = (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectCourse(card.dataset.courseId);
        }
      };
    });
    root.querySelectorAll(".today-mc-obs").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        openInObsidianUri(btn.dataset.obsUri);
      };
    });
    root.querySelectorAll(".today-goal-chk").forEach((chk) => {
      chk.onchange = () => toggleGoal(chk.dataset.goalId, chk.checked ? "done" : "todo");
    });
  }

  async function refresh() {
    if (_loading) return;
    _loading = true;
    try {
      _data = await api("/api/dashboard/today");
      render();
    } catch (err) {
      const root = $("today-workspace-root");
      if (root) root.innerHTML = `<div class="muted small" style="padding:24px">Errore caricamento dashboard: ${escapeHtml(err.message)}</div>`;
    } finally {
      _loading = false;
    }
  }

  async function open(opts = { updateHash: true }) {
    showView("today");
    if (opts.updateHash !== false) {
      updateUrlHash("today");
    }
    render();
    await refresh();
  }

  window.TeoToday = {
    open,
    refresh,
    renderIfActive: () => {
      if ($("view-today")?.classList.contains("active")) render();
    },
  };
})();
