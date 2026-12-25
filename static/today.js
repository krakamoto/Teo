// ---------------------------------------------------------------------------
// Cockpit Oggi — Dashboard strategica iniziale (Bento Grid Obsidian-First)
// ---------------------------------------------------------------------------

(() => {
  let _data = null;
  let _loading = false;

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
      return fmt.charAt(0).toUpperCase() + fmt.slice(1);
    } catch {
      return isoStr || "";
    }
  }

  function greetingByHour() {
    const h = new Date().getHours();
    if (h < 12) return "Buongiorno, buono studio";
    if (h < 18) return "Buon pomeriggio di studio";
    return "Buona serata di studio";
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

  function getQuotaChipData() {
    const q = window.state?.quota;
    if (!q || !q.available || !Array.isArray(q.pools) || q.pools.length === 0) {
      return { ok: false, pct5h: null, pctWeek: null, text: "Quota…" };
    }
    const used = new Set(Object.values(q.teo_pools || {}));
    const pool = q.pools.find((p) => used.has(p.id)) || q.pools[0];
    const w5 = pool?.windows?.find((w) => w.window === "5h") || pool?.windows?.[0];
    const ww = pool?.windows?.find((w) => w.window === "weekly");
    return {
      ok: true,
      pct5h: w5 ? Math.round(w5.remaining_pct) : null,
      pctWeek: ww ? Math.round(ww.remaining_pct) : null,
      reset5h: w5?.reset_in_seconds || null,
      tier: q.plan_tier || "Piano Google",
      text: w5 ? `5h · ${Math.round(w5.remaining_pct)}%` : "Quota ok",
    };
  }

  function getSyncChipData() {
    const st = window.state?.syncStatus;
    if (!st) return { cls: "", label: "Sync…" };
    if (!st.enabled) return { cls: "muted", label: "Sync off" };
    if (st.state === "synced") return { cls: "ok", label: "Sync attivo" };
    if (st.state === "syncing") return { cls: "accent", label: "Sync…" };
    if (st.state === "error") return { cls: "err", label: "Errore sync" };
    return { cls: "warn", label: "Sync pendente" };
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

  function renderHeroHtml(d) {
    const ex = d.upcoming_exams?.[0] || null;
    const rl = d.resume_lesson || null;
    const act = d.activity || {};
    const resumeCourse = rl
      ? (d.courses || []).find((c) => c.id === rl.course_id)
      : null;

    const resumeObsBtn =
      rl && rl.obsidian_uri
        ? `<button type="button" class="btn btn-obsidian" id="today-resume-obs">↗ Riprendi su Obsidian</button>`
        : "";
    const resumeTeoBtn = rl
      ? `<button type="button" class="btn btn-primary" id="today-resume-teo">✦ Tutor AI · ${escapeHtml(rl.number_prefix || "")}</button>`
      : `<button type="button" class="btn btn-primary" id="today-open-first-course">Apri corsi</button>`;
    const examSimBtn =
      ex?.course_id || rl?.course_id
        ? `<button type="button" class="btn btn-secondary" id="today-open-exam">Preparazione Esame</button>`
        : "";

    if (ex) {
      const days = Math.max(0, Number(ex.days_left) || 0);
      const circ = 2 * Math.PI * 62;
      const pctCourse =
        resumeCourse && resumeCourse.total_lessons > 0
          ? Math.round((resumeCourse.completed_lessons / resumeCourse.total_lessons) * 100)
          : Math.max(10, Math.min(100, Math.round(((30 - Math.min(days, 30)) / 30) * 100)));
      const dash = Math.round((circ * Math.max(6, pctCourse)) / 100);
      const progressNote = resumeCourse
        ? `Hai completato <strong>${resumeCourse.completed_lessons} lezioni su ${resumeCourse.total_lessons}</strong> in ${escapeHtml(formatDisplayTitle(resumeCourse.name))}`
        : `Prossima prova in calendario: <strong>${escapeHtml(ex.course_name || "")}</strong>`;
      const doubtsNote =
        act.pending_doubts_total > 0
          ? ` e hai <strong>${act.pending_doubts_total} ${act.pending_doubts_total === 1 ? "dubbio aperto pronto" : "dubbi aperti pronti"}</strong> da integrare su Obsidian.`
          : ".";

      return `
        <section class="today-card today-hero">
          <div class="today-hero-copy">
            <span class="today-hero-tag">PROSSIMO APPELLO · ${escapeHtml((ex.exam_type_label || ex.exam_type || "ESAME").toUpperCase())}</span>
            <h2>${escapeHtml(ex.title)} — ${escapeHtml(formatExamDateIt(ex.exam_date))}</h2>
            <p>
              ${ex.start_time ? `Inizio ore <strong>${escapeHtml(ex.start_time)}</strong>. ` : ""}${progressNote}${doubtsNote}
            </p>
            <div class="today-hero-ctas">
              ${resumeObsBtn || resumeTeoBtn}
              ${resumeObsBtn ? resumeTeoBtn : ""}
              ${examSimBtn}
            </div>
          </div>
          <div class="today-countdown-ring" aria-label="${days} giorni all'esame">
            <svg viewBox="0 0 146 146">
              <circle class="today-ring-track" cx="73" cy="73" r="62" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="9"/>
              <circle cx="73" cy="73" r="62" fill="none" stroke="var(--warning)" stroke-width="9"
                stroke-dasharray="${dash} ${Math.round(circ)}" stroke-linecap="round" transform="rotate(-90 73 73)"/>
            </svg>
            <div class="today-ring-center">
              <div class="today-ring-num">${days}</div>
              <div class="today-ring-sub">${days === 1 ? "GIORNO" : "GIORNI"}</div>
            </div>
          </div>
        </section>
      `;
    }

    const totalAll = (d.courses || []).reduce((acc, c) => acc + (c.total_lessons || 0), 0);
    const doneAll = (d.courses || []).reduce((acc, c) => acc + (c.completed_lessons || 0), 0);
    const pctAll = totalAll > 0 ? Math.round((doneAll / totalAll) * 100) : 0;
    const circ = 2 * Math.PI * 62;
    const dash = Math.round((circ * Math.max(4, pctAll)) / 100);

    return `
      <section class="today-card today-hero">
        <div class="today-hero-copy">
          <span class="today-hero-tag is-accent">STUDIO PROGRESSIVO · OBSIDIAN-FIRST</span>
          <h2>${rl ? `Riprendi da ${escapeHtml(rl.number_prefix || "")} ${escapeHtml(rl.title)}` : "Pronto per la prossima sessione"}</h2>
          <p>
            Progresso complessivo: <strong>${doneAll} su ${totalAll} lezioni completate</strong> (${pctAll}%) su ${(d.courses || []).length} corsi.
            ${act.pending_doubts_total > 0 ? `Ci sono <strong>${act.pending_doubts_total} dubbi</strong> pronti per una patch su Obsidian.` : "Apri una nota su Obsidian e affianca il Tutor AI di Teo."}
          </p>
          <div class="today-hero-ctas">
            ${resumeObsBtn || resumeTeoBtn}
            ${resumeObsBtn ? resumeTeoBtn : ""}
            <button type="button" class="btn btn-secondary" id="today-open-planner-hero">Aggiungi esame</button>
          </div>
        </div>
        <div class="today-countdown-ring">
          <svg viewBox="0 0 146 146">
            <circle class="today-ring-track" cx="73" cy="73" r="62" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="9"/>
            <circle cx="73" cy="73" r="62" fill="none" stroke="var(--accent)" stroke-width="9"
              stroke-dasharray="${dash} ${Math.round(circ)}" stroke-linecap="round" transform="rotate(-90 73 73)"/>
          </svg>
          <div class="today-ring-center">
            <div class="today-ring-num">${pctAll}%</div>
            <div class="today-ring-sub">COMPLETO</div>
          </div>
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
    const act = d.activity || {};
    const q = getQuotaChipData();
    const s = getSyncChipData();

    const goalsHtml =
      goals.length === 0
        ? `<div class="today-empty-goals">
             <div class="muted small">Nessun obiettivo giornaliero fissato per oggi.</div>
             <button type="button" class="btn btn-secondary btn-sm" id="today-add-goal-btn">+ Pianifica nel Calendario</button>
           </div>`
        : goals
            .slice(0, 6)
            .map(
              (g) => `
          <label class="today-goal-row ${g.status === "done" ? "done" : ""}">
            <input type="checkbox" class="today-goal-chk" data-goal-id="${escapeHtml(g.id)}" ${g.status === "done" ? "checked" : ""} />
            <div class="today-goal-body">
              <div class="today-goal-title">${escapeHtml(g.title)}</div>
              <div class="today-goal-meta">${escapeHtml(g.course_name || "Generale")}${g.estimated_minutes ? ` · ${g.estimated_minutes} min` : ""}</div>
            </div>
          </label>`
            )
            .join("");

    const coursesHtml = visibleCourses
      .map((c, idx) => {
        const pct = c.total_lessons > 0 ? Math.round((c.completed_lessons / c.total_lessons) * 100) : 0;
        const col = courseColor(c.id, idx);
        return `
        <button type="button" class="today-mini-course" data-course-id="${escapeHtml(c.id)}">
          <div class="today-mc-top">
            <span class="today-mc-name">
              <span class="course-color-dot" style="background:${col}"></span>
              <span>${escapeHtml(formatDisplayTitle(c.name))}</span>
            </span>
            <span class="today-mc-pct">${pct}%</span>
          </div>
          <div class="today-bar"><div style="width:${pct}%;background:${col}"></div></div>
          <div class="today-mc-meta">
            <span>${c.completed_lessons} / ${c.total_lessons} completate</span>
            <span>${c.in_progress_lessons ? `${c.in_progress_lessons} in corso` : c.pending_doubts ? `${c.pending_doubts} dubbi` : "Apri →"}</span>
          </div>
        </button>`;
      })
      .join("");

    const w5Pct = q.pct5h ?? 0;
    const wwPct = q.pctWeek ?? 0;

    root.innerHTML = `
      <header class="today-topbar">
        <div class="today-greet">
          <h1>${escapeHtml(greetingByHour())}</h1>
          <span>${escapeHtml(formatTodayItalian(d.today))}</span>
        </div>
        <button type="button" class="today-cmd-bar" id="today-cmd-trigger" title="Ricerca rapida (Ctrl+K)">
          <span>⌕ Salta a corso, lezione o comando…</span>
          <kbd class="kbd-hint">Ctrl+K</kbd>
        </button>
        <div class="today-sys-pills">
          <button type="button" class="today-sys-pill ${s.cls}" id="today-sync-pill">
            <span class="today-dot"></span><span>${escapeHtml(s.label)}</span>
          </button>
          <button type="button" class="today-sys-pill" id="today-quota-pill">
            <span class="mono">${escapeHtml(q.text)}</span>
          </button>
        </div>
      </header>

      <div class="today-bento">
        ${renderHeroHtml(d)}

        <section class="today-card today-goals-card">
          <div class="today-kicker">
            <span>Obiettivi di oggi</span>
            <span class="accent mono">${goalsDone} / ${goals.length}</span>
          </div>
          <div class="today-goals-list">${goalsHtml}</div>
          ${goals.length > 0 ? '<button type="button" class="btn btn-ghost btn-xs today-link-btn" id="today-open-goals-btn">Gestisci nel Planner →</button>' : ""}
        </section>

        <section class="today-card today-courses-card">
          <div class="today-kicker">
            <span>I tuoi corsi attivi</span>
            <button type="button" class="today-kicker-link" id="today-see-all-courses">Vedi tutti (${courses.length}) →</button>
          </div>
          <div class="today-courses-grid">${coursesHtml || '<div class="muted small">Nessun corso importato.</div>'}</div>
        </section>

        <section class="today-card today-queue-card">
          <div class="today-kicker"><span>Stato studio &amp; coda</span><span>Live</span></div>
          <button type="button" class="today-q-item" id="today-q-doubts">
            <div>
              <div class="today-q-title">Dubbi da integrare</div>
              <div class="today-q-sub">Pronti come patch per Obsidian</div>
            </div>
            <span class="badge ${act.pending_doubts_total > 0 ? "badge-warning" : "badge-muted"}">${act.pending_doubts_total || 0}</span>
          </button>
          <button type="button" class="today-q-item" id="today-q-capture">
            <div>
              <div class="today-q-title">Acquisizioni foto/PDF</div>
              <div class="today-q-sub">${act.capture_jobs_pending ? `${act.capture_jobs_pending} in elaborazione` : "Storico elaborazioni"}</div>
            </div>
            <span class="badge badge-accent">${act.capture_jobs_total || 0}</span>
          </button>
          <button type="button" class="today-q-item" id="today-q-vault">
            <div>
              <div class="today-q-title">Vault Obsidian</div>
              <div class="today-q-sub">${escapeHtml(d.vault?.vault_name || (d.vault?.exists ? "Connesso" : "Non trovato"))}</div>
            </div>
            <span class="badge ${d.vault?.exists ? "badge-success" : "badge-danger"}">${d.vault?.exists ? "OK" : "!"}</span>
          </button>
        </section>

        <section class="today-card today-quota-card">
          <div class="today-kicker">
            <span>Telemetria Quota Google AI</span>
            <button type="button" class="today-kicker-link" id="today-quota-details">Dettagli &amp; previsioni →</button>
          </div>
          <div class="today-qbars">
            <div>
              <div class="today-qb-head"><span>Finestra 5 ore</span><strong class="${q.ok ? "ok" : "muted"}">${q.ok && q.pct5h !== null ? `${q.pct5h}% libera` : "Lettura…"}</strong></div>
              <div class="today-bar big"><div style="width:${w5Pct}%;background:var(--success)"></div></div>
              <div class="today-qb-foot">${q.reset5h ? `Reset tra ${fmtCountdown(q.reset5h)}` : escapeHtml(q.tier || "Piano Google")}</div>
            </div>
            <div>
              <div class="today-qb-head"><span>Finestra settimanale</span><strong class="${q.ok ? "accent" : "muted"}">${q.ok && q.pctWeek !== null ? `${q.pctWeek}% libera` : "Lettura…"}</strong></div>
              <div class="today-bar big"><div style="width:${wwPct}%;background:linear-gradient(90deg,var(--accent),var(--nebula))"></div></div>
              <div class="today-qb-foot">${escapeHtml(q.tier || "Monitoraggio attivo")}</div>
            </div>
          </div>
        </section>

        <section class="today-card today-quick-card">
          <div class="today-kicker"><span>Azioni rapide</span><span>Workspace</span></div>
          <div class="today-qa-grid">
            <button type="button" class="today-qa-btn" id="today-qa-import">↓ Importa Obsidian</button>
            <button type="button" class="today-qa-btn" id="today-qa-new-course">＋ Nuovo Corso</button>
            <button type="button" class="today-qa-btn" id="today-qa-capture">◎ Foto / PDF</button>
            <button type="button" class="today-qa-btn" id="today-qa-planner">◷ Piano Studio</button>
          </div>
        </section>
      </div>
    `;

    // Bind events
    const rl = d.resume_lesson;
    const ex = d.upcoming_exams?.[0];
    $("today-cmd-trigger")?.addEventListener("click", () => $("btn-open-quick-search")?.click());
    $("today-sync-pill")?.addEventListener("click", () => openSettingsModal({ focusSync: true }));
    $("today-quota-pill")?.addEventListener("click", () => openUsageModal());
    $("today-quota-details")?.addEventListener("click", () => openUsageModal());
    $("today-qa-import")?.addEventListener("click", () => openImportObsidianModal());
    $("today-qa-new-course")?.addEventListener("click", () => openNewCourseModal());
    $("today-qa-capture")?.addEventListener("click", () => $("btn-open-capture")?.click());
    $("today-qa-planner")?.addEventListener("click", () => window.TeoPlanner?.open("calendar"));
    $("today-open-goals-btn")?.addEventListener("click", () => window.TeoPlanner?.open("goals"));
    $("today-add-goal-btn")?.addEventListener("click", () => window.TeoPlanner?.open("goals"));
    $("today-open-planner-hero")?.addEventListener("click", () => window.TeoPlanner?.open("calendar"));
    $("today-q-capture")?.addEventListener("click", () => $("btn-open-capture")?.click());
    $("today-q-vault")?.addEventListener("click", () => $("btn-open-vault-tools")?.click());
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

    if (rl) {
      $("today-resume-obs")?.addEventListener("click", () => openInObsidianUri(rl.obsidian_uri));
      $("today-resume-teo")?.addEventListener("click", async () => {
        if (state.currentCourse?.id !== rl.course_id) {
          await selectCourse(rl.course_id, { updateHash: false });
        }
        await openLesson(rl.id, "chat");
      });
    }
    if (ex?.course_id || rl?.course_id) {
      $("today-open-exam")?.addEventListener("click", async () => {
        const cid = ex?.course_id || rl.course_id;
        await selectCourse(cid, { updateHash: true, courseTab: "exam" });
      });
    }

    root.querySelectorAll(".today-mini-course").forEach((btn) => {
      btn.onclick = () => selectCourse(btn.dataset.courseId);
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

  window.TeoToday = { open, refresh, renderIfActive: () => { if ($("view-today")?.classList.contains("active")) render(); } };
})();
