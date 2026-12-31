const state = {
  settings: {},
  models: [],
  courses: [],
  currentCourse: null,
  lessons: [],
  currentLessonDetail: null,
  chatMessages: [],
  doubts: [],
  quizzes: [],
  activeQuizId: null,
  activeQuizResult: null,
  quizQaMessages: [],
  activeJobs: new Map(),
  lastTheoryBackup: null,
  courseLoadSeq: 0,
  lessonLoadSeq: 0,
  currentTab: "theory",
  currentCourseTab: "lessons",
  lastSettingsSyncAt: 0,
  lessonsByCourseCache: new Map(),
  courseAlignment: null,
  syncStatus: null,
  syncBusy: false,
  sequentialQueues: new Map(),
  obsidianFileState: null,
  obsidianWatchTimer: null,
  obsidianModifiedOutsideEditor: false,
  courseFilter: "all",
  courseSearch: "",
  courseViewMode: "modules",
  resolvedVaultName: "",
  wikilinkHistory: [],
  viewScrollTop: new Map(),
};
window.state = state;

// ---------------------------------------------------------------------------
// Tab & Course Navigation Memory (in-memory + sessionStorage)
// ---------------------------------------------------------------------------

const TAB_MEMORY_STORAGE_KEY = "teo_tab_memory_v1";
const VALID_LESSON_TABS = new Set(["theory", "sources", "chat", "quiz", "links", "patch"]);
const VALID_PLANNER_TABS = new Set(["calendar", "goals", "chat"]);
const VALID_EXAM_SUBVIEWS = new Set(["generator", "profile", "archive", "sessions"]);

function _defaultTabMemory() {
  return {
    courses: {
      view: "course",
      courseId: null,
      courseTab: "lessons",
      lessonId: null,
      lessonTab: null,
    },
    byCourse: {},
    planner: {
      activeTab: "calendar",
      activeThreadId: null,
      calMode: "month",
    },
  };
}

function _loadTabMemory() {
  const base = _defaultTabMemory();
  try {
    try { localStorage.removeItem(TAB_MEMORY_STORAGE_KEY); } catch {}
    const raw = sessionStorage.getItem(TAB_MEMORY_STORAGE_KEY);
    if (!raw) return base;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return base;
    if (parsed.courses && typeof parsed.courses === "object") {
      base.courses = {
        view: parsed.courses.view === "lesson" ? "lesson" : "course",
        courseId: typeof parsed.courses.courseId === "string" ? parsed.courses.courseId : null,
        courseTab: parsed.courses.courseTab === "exam" ? "exam" : "lessons",
        lessonId: typeof parsed.courses.lessonId === "string" ? parsed.courses.lessonId : null,
        lessonTab: VALID_LESSON_TABS.has(parsed.courses.lessonTab) ? parsed.courses.lessonTab : null,
      };
    }
    if (parsed.byCourse && typeof parsed.byCourse === "object") {
      for (const [cid, entry] of Object.entries(parsed.byCourse)) {
        if (!cid || !entry || typeof entry !== "object") continue;
        base.byCourse[cid] = {
          view: entry.view === "lesson" ? "lesson" : "course",
          courseTab: entry.courseTab === "exam" ? "exam" : "lessons",
          lessonId: typeof entry.lessonId === "string" ? entry.lessonId : null,
          lessonTab: VALID_LESSON_TABS.has(entry.lessonTab) ? entry.lessonTab : null,
          examSubview: VALID_EXAM_SUBVIEWS.has(entry.examSubview) ? entry.examSubview : "generator",
        };
      }
    }
    if (parsed.planner && typeof parsed.planner === "object") {
      base.planner = {
        activeTab: VALID_PLANNER_TABS.has(parsed.planner.activeTab) ? parsed.planner.activeTab : "calendar",
        activeThreadId: typeof parsed.planner.activeThreadId === "string" ? parsed.planner.activeThreadId : null,
        calMode: parsed.planner.calMode === "week" ? "week" : "month",
      };
    }
  } catch {
    // ignore storage errors
  }
  return base;
}

const _tabMemory = _loadTabMemory();

function _persistTabMemory() {
  try {
    sessionStorage.setItem(TAB_MEMORY_STORAGE_KEY, JSON.stringify(_tabMemory));
  } catch {
    // ignore storage errors
  }
}

const TeoTabMemory = {
  getCourses() {
    return { ..._tabMemory.courses };
  },
  getCourse(courseId) {
    if (!courseId || !_tabMemory.byCourse[courseId]) return null;
    return { ..._tabMemory.byCourse[courseId] };
  },
  recordCourseHub(courseId, courseTab = "lessons") {
    if (!courseId) return;
    const prev = _tabMemory.byCourse[courseId] || {};
    const tab = courseTab === "exam" ? "exam" : "lessons";
    _tabMemory.byCourse[courseId] = {
      ...prev,
      view: "course",
      courseTab: tab,
      lessonId: null,
      lessonTab: prev.lessonTab || null,
      examSubview: VALID_EXAM_SUBVIEWS.has(prev.examSubview) ? prev.examSubview : "generator",
    };
    _tabMemory.courses = {
      view: "course",
      courseId,
      courseTab: tab,
      lessonId: null,
      lessonTab: null,
    };
    _persistTabMemory();
  },
  recordLesson(courseId, lessonId, lessonTab = null) {
    if (!courseId || !lessonId) return;
    const prev = _tabMemory.byCourse[courseId] || {};
    const validTab = VALID_LESSON_TABS.has(lessonTab) ? lessonTab : (prev.lessonTab || null);
    _tabMemory.byCourse[courseId] = {
      ...prev,
      view: "lesson",
      courseTab: prev.courseTab === "exam" ? "exam" : "lessons",
      lessonId,
      lessonTab: validTab,
      examSubview: VALID_EXAM_SUBVIEWS.has(prev.examSubview) ? prev.examSubview : "generator",
    };
    _tabMemory.courses = {
      view: "lesson",
      courseId,
      courseTab: "lessons",
      lessonId,
      lessonTab: validTab,
    };
    _persistTabMemory();
  },
  recordLessonTab(courseId, lessonId, lessonTab) {
    if (!courseId || !lessonId || !VALID_LESSON_TABS.has(lessonTab)) return;
    this.recordLesson(courseId, lessonId, lessonTab);
  },
  saveExamSubview(courseId, subview) {
    if (!courseId || !VALID_EXAM_SUBVIEWS.has(subview)) return;
    const prev = _tabMemory.byCourse[courseId] || {
      view: "course",
      courseTab: "exam",
      lessonId: null,
      lessonTab: null,
    };
    if (prev.examSubview === subview) return;
    _tabMemory.byCourse[courseId] = { ...prev, examSubview: subview };
    _persistTabMemory();
  },
  clearCourse(courseId) {
    if (!courseId) return;
    delete _tabMemory.byCourse[courseId];
    if (_tabMemory.courses.courseId === courseId) {
      _tabMemory.courses = _defaultTabMemory().courses;
    }
    _persistTabMemory();
  },
  clearLesson(courseId, lessonId) {
    if (!lessonId) return;
    if (courseId && _tabMemory.byCourse[courseId]?.lessonId === lessonId) {
      _tabMemory.byCourse[courseId].view = "course";
      _tabMemory.byCourse[courseId].lessonId = null;
    }
    if (_tabMemory.courses.lessonId === lessonId) {
      _tabMemory.courses.view = "course";
      _tabMemory.courses.lessonId = null;
      _tabMemory.courses.lessonTab = null;
    }
    _persistTabMemory();
  },
  getPlanner() {
    return { ..._tabMemory.planner };
  },
  savePlanner({ activeTab, activeThreadId, calMode } = {}) {
    const nextTab = VALID_PLANNER_TABS.has(activeTab) ? activeTab : _tabMemory.planner.activeTab;
    const nextThread = activeThreadId === undefined ? _tabMemory.planner.activeThreadId : (activeThreadId || null);
    const nextCalMode = calMode === "week" ? "week" : (calMode === "month" ? "month" : _tabMemory.planner.calMode);
    if (
      _tabMemory.planner.activeTab === nextTab &&
      _tabMemory.planner.activeThreadId === nextThread &&
      _tabMemory.planner.calMode === nextCalMode
    ) {
      return;
    }
    _tabMemory.planner = {
      activeTab: nextTab,
      activeThreadId: nextThread,
      calMode: nextCalMode,
    };
    _persistTabMemory();
  },
};
window.TeoTabMemory = TeoTabMemory;

const COURSE_PALETTE_TEO = [
  "#38bdf8",
  "#818cf8",
  "#34d399",
  "#fbbf24",
  "#f472b6",
  "#fb923c",
  "#2dd4bf",
  "#a78bfa",
];

function getTeoCourseColor(courseId, fallbackIdx = 0) {
  const list = state.courses || [];
  const idx = list.findIndex((c) => c.id === courseId);
  const useIdx = idx >= 0 ? idx : fallbackIdx;
  return COURSE_PALETTE_TEO[Math.abs(useIdx) % COURSE_PALETTE_TEO.length];
}

function formatCourseDisplayName(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function openInObsidianUri(uri) {
  const clean = String(uri || "").trim();
  if (!clean.startsWith("obsidian://open?")) {
    toast("Nota non ancora collegata a un file Obsidian esistente", "err");
    return false;
  }
  const a = document.createElement("a");
  a.href = clean;
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  return true;
}

function applyUiTheme(theme, { persistBackend = false } = {}) {
  const next = theme === "carta" ? "carta" : "dark";
  if (next === "carta") {
    document.documentElement.dataset.theme = "carta";
  } else {
    delete document.documentElement.dataset.theme;
  }
  try {
    localStorage.setItem("teo_ui_theme", next);
  } catch {
    // ignore storage errors
  }
  const lessonThemeLbl = $("lesson-theme-label");
  if (lessonThemeLbl) {
    lessonThemeLbl.textContent = next === "carta" ? "Dark" : "Carta";
  }
  const iconEl = $("rail-theme-icon");
  if (iconEl) iconEl.textContent = next === "carta" ? "☾" : "☀";
  const btn = $("rail-btn-theme");
  if (btn) btn.title = next === "carta" ? "Passa a tema Notte Deep-Space" : "Passa a tema Carta Accademica";
  if (persistBackend) {
    api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ui_theme: next }),
    }).then((res) => {
      if (res?.settings) state.settings = res.settings;
    }).catch(() => {});
  }
}

function setDrawerCollapsed(collapsed) {
  const shell = $("app-shell");
  if (shell) shell.classList.toggle("drawer-collapsed", Boolean(collapsed));
}

function stopLessonObsidianWatch() {
  if (state.obsidianWatchTimer) {
    clearInterval(state.obsidianWatchTimer);
    state.obsidianWatchTimer = null;
  }
}

function updateObsidianLivePill(text, isWarn = false) {
  const pill = $("lesson-obsidian-live-pill");
  if (!pill) return;
  if (!text) {
    pill.classList.add("hidden");
    pill.textContent = "";
    return;
  }
  pill.textContent = text;
  pill.classList.toggle("warn", Boolean(isWarn));
  pill.classList.remove("hidden");
}

async function checkLessonObsidianState() {
  const d = state.currentLessonDetail;
  if (!d?.lesson?.id || !$("view-lesson")?.classList.contains("active")) return;
  if (document.visibilityState !== "visible") return;
  const lid = d.lesson.id;
  if (state.activeJobs.has(`theory:${lid}`) || state.activeJobs.has(`doubts:${lid}`)) return;
  if (!d.lesson.obsidian_rel_path) return;
  try {
    const res = await api(`/api/lessons/${encodeURIComponent(lid)}/obsidian-state`);
    if (!isCurrentLesson(lid)) return;
    const fs = res?.file_state;
    if (!fs?.exists) {
      updateObsidianLivePill("File non trovato", true);
      return;
    }
    const prevMtime = state.obsidianFileState?.mtime_ns;
    if (prevMtime && fs.mtime_ns && fs.mtime_ns !== prevMtime) {
      state.obsidianFileState = fs;
      const editorOpen = !$("theory-editor-wrap")?.classList.contains("hidden");
      if (editorOpen) {
        state.obsidianModifiedOutsideEditor = true;
        const banner = $("lesson-obsidian-conflict-banner");
        if (banner) {
          banner.className = "status-banner status-banner-warning";
          banner.innerHTML =
            '<span>Questa nota è stata modificata su Obsidian.</span> <button type="button" class="btn btn-secondary btn-xs" id="btn-reload-from-conflict">Ricarica da Obsidian</button>';
          banner.querySelector("#btn-reload-from-conflict").onclick = () => reloadFromObsidian();
        }
        updateObsidianLivePill("Mod. su Obsidian", true);
        return;
      }
      // Silent live reload when internal editor is closed
      const reloaded = await api(`/api/lessons/${encodeURIComponent(lid)}/reload-obsidian`, { method: "POST" });
      if (isCurrentLesson(lid) && reloaded?.lesson) {
        const refreshed = await api(`/api/lessons/${encodeURIComponent(lid)}`);
        if (isCurrentLesson(lid)) {
          state.currentLessonDetail = refreshed;
          state.obsidianFileState = refreshed.obsidian_file_state || fs;
          renderLessonWorkspace();
          if (window.TeoCompanion?.renderLinksPanel) window.TeoCompanion.renderLinksPanel();
          if (window.TeoCompanion?.renderOutlineIntoReader) window.TeoCompanion.renderOutlineIntoReader();
          if (window.TeoCompanion?.renderTufteMargin) window.TeoCompanion.renderTufteMargin();
          updateObsidianLivePill("Sync live · aggiornata ora");
        }
      }
    } else {
      state.obsidianFileState = fs;
      const rel = formatRelativeTimeIt(fs.mtime_iso);
      updateObsidianLivePill(rel ? `Sync live · mod. ${rel}` : "Sync file live");
    }
  } catch {
    // Non-blocking background poll
  }
}

function startLessonObsidianWatch(lessonId) {
  stopLessonObsidianWatch();
  if (!lessonId) return;
  const d = state.currentLessonDetail;
  if (d?.lesson?.obsidian_rel_path && state.obsidianFileState?.exists) {
    const rel = formatRelativeTimeIt(state.obsidianFileState.mtime_iso);
    updateObsidianLivePill(rel ? `Sync live · mod. ${rel}` : "Sync file live");
  } else {
    updateObsidianLivePill("");
  }
  state.obsidianWatchTimer = setInterval(() => {
    checkLessonObsidianState();
  }, 4000);
}

function _buildFallbackObsidianUri(relPath) {
  const cleanRel = String(relPath || "").replace(/\\/g, "/").replace(/^\/+/, "");
  const vaultName = (state.settings?.obsidian_vault_name || state.resolvedVaultName || "").trim();
  if (!cleanRel || !vaultName) return "";
  const noExt = cleanRel.toLowerCase().endsWith(".md") ? cleanRel.slice(0, -3) : cleanRel;
  return `obsidian://open?vault=${encodeURIComponent(vaultName)}&file=${noExt.split("/").map(encodeURIComponent).join("/")}`;
}

function _resolveWikilinkChipInfo(target) {
  const clean = String(target || "").trim();
  const low = clean.toLowerCase();
  const noExt = low.endsWith(".md") ? low.slice(0, -3) : low;
  const baseName = noExt.split("/").pop();
  const outgoing = state.currentLessonDetail?.obsidian_links?.outgoing || [];
  const exact = outgoing.find(
    (o) =>
      String(o.target || "").toLowerCase() === low ||
      String(o.label || "").toLowerCase() === low ||
      String(o.label || "").toLowerCase() === baseName
  );
  if (exact) {
    return exact;
  }
  const numMatch = baseName.match(/^(\d{1,4})[\s._-]/);
  const pools = [state.lessons || []];
  for (const arr of state.lessonsByCourseCache.values()) {
    pools.push(arr);
  }
  for (const list of pools) {
    for (const l of list) {
      const stem = (l.obsidian_rel_path || "").split("/").pop().replace(/\.md$/i, "").toLowerCase();
      if (
        (stem && (stem === noExt || stem === baseName)) ||
        (l.title || "").toLowerCase() === baseName ||
        (numMatch && (l.number_prefix || "").replace(/^0+/, "") === numMatch[1].replace(/^0+/, "") && stem.startsWith(numMatch[1]))
      ) {
        return {
          lesson_id: l.id,
          course_id: l.course_id,
          obsidian_rel_path: l.obsidian_rel_path || "",
          obsidian_uri: l.obsidian_uri || _buildFallbackObsidianUri(l.obsidian_rel_path || ""),
          resolved: true,
        };
      }
    }
  }
  return { lesson_id: "", obsidian_rel_path: "", obsidian_uri: "", resolved: false };
}

function _openCourseOverflowMenu(force) {
  const menu = $("course-overflow-menu");
  const btn = $("btn-course-more");
  if (!menu || !btn) return;
  const next = typeof force === "boolean" ? force : menu.classList.contains("hidden");
  menu.classList.toggle("hidden", !next);
  btn.setAttribute("aria-expanded", next ? "true" : "false");
}

function _openLessonOverflowMenu(force) {
  const menu = $("lesson-overflow-menu");
  const btn = $("btn-lesson-more");
  if (!menu || !btn) return;
  const next = typeof force === "boolean" ? force : menu.classList.contains("hidden");
  menu.classList.toggle("hidden", !next);
  btn.setAttribute("aria-expanded", next ? "true" : "false");
}

const $ = (id) => document.getElementById(id);

function isCurrentLesson(lid) {
  return state.currentLessonDetail?.lesson?.id === lid;
}

let activeJobsTimer = null;

function formatElapsedIt(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}m ${rem}s`;
}

function formatCompactCount(n) {
  const v = Math.max(0, Number(n) || 0);
  if (v < 1000) return String(Math.round(v));
  return `${(v / 1000).toFixed(1).replace(".", ",")}k`;
}

function inspectStreamingArtifacts(text) {
  const src = String(text || "");
  const completedRe = /<teo-file\b[^>]*name=["']([^"']+)["'][^>]*>[\s\S]*?<\/teo-file>/gi;
  let completedFiles = 0;
  let completedSvgs = 0;
  let lastEnd = 0;
  let match;
  while ((match = completedRe.exec(src)) !== null) {
    completedFiles += 1;
    if (match[1].trim().toLowerCase().endsWith(".svg")) {
      completedSvgs += 1;
    }
    lastEnd = completedRe.lastIndex;
  }
  const tail = src.slice(lastEnd);
  const openMatch = tail.match(/<teo-file\b[^>]*name=["']([^"']+)["'][^>]*>/i);
  const activeFileName = openMatch ? openMatch[1].trim() : "";
  const isActiveSvg = activeFileName.toLowerCase().endsWith(".svg");
  return { completedFiles, completedSvgs, activeFileName, isActiveSvg };
}

function sanitizeStreamingTheoryPreview(text) {
  let out = String(text || "").replace(/\n*<teo-notation-delta>[\s\S]*$/i, "");
  out = out.replace(
    /<teo-file\b[^>]*name=["']([^"']+)["'][^>]*>[\s\S]*?<\/teo-file>/gi,
    (_m, name) => `\n> *Allegato pronto: \`${name.trim()}\`*\n`
  );
  out = out.replace(
    /<teo-file\b[^>]*name=["']([^"']+)["'][^>]*>[\s\S]*$/i,
    (_m, name) => `\n> *Generazione allegato in corso: \`${name.trim()}\`...*\n`
  );
  return out;
}

function formatJobMetaText(job) {
  const elapsed = formatElapsedIt((Date.now() - job.startedAt) / 1000);
  return job.detail ? `${job.detail} · ${elapsed}` : elapsed;
}

function updateActiveJobMetaDom(key, job) {
  const bar = $("active-jobs-bar");
  if (!bar) return;
  for (const item of bar.querySelectorAll(".active-job-item")) {
    if (item.dataset.job === key) {
      item.classList.toggle("is-queued", Boolean(job.queued));
      const lead = item.querySelector(".active-job-lead");
      if (lead) {
        const wantQueued = Boolean(job.queued);
        if (wantQueued && !lead.classList.contains("active-job-queue-icon")) {
          const ic = document.createElement("span");
          ic.className = "active-job-lead active-job-queue-icon";
          ic.setAttribute("aria-hidden", "true");
          ic.textContent = "⏳";
          lead.replaceWith(ic);
        } else if (!wantQueued && !lead.classList.contains("spinner")) {
          const sp = document.createElement("span");
          sp.className = "active-job-lead spinner";
          lead.replaceWith(sp);
        }
      }
      const metaEl = item.querySelector(".active-job-meta");
      if (metaEl) metaEl.textContent = formatJobMetaText(job);
      break;
    }
  }
}

function ensureActiveJobsTicker() {
  if (state.activeJobs.size === 0) {
    if (activeJobsTimer !== null) {
      clearInterval(activeJobsTimer);
      activeJobsTimer = null;
    }
    return;
  }
  if (activeJobsTimer !== null) return;
  activeJobsTimer = setInterval(() => {
    if (state.activeJobs.size === 0) {
      clearInterval(activeJobsTimer);
      activeJobsTimer = null;
      return;
    }
    for (const [key, job] of state.activeJobs.entries()) {
      if (typeof job.onTick === "function") {
        try {
          job.onTick();
        } catch {}
      }
      updateActiveJobMetaDom(key, job);
    }
  }, 1000);
}

function setJobProgress(key, { detail, statusHtml, queued } = {}) {
  const job = state.activeJobs.get(key);
  if (!job) return;
  if (detail !== undefined) job.detail = detail;
  if (statusHtml !== undefined) job.statusHtml = statusHtml;
  if (queued !== undefined) job.queued = Boolean(queued);
  updateActiveJobMetaDom(key, job);
}

function startJob(key, label, options = {}) {
  const controller = new AbortController();
  state.activeJobs.set(key, {
    controller,
    label,
    startedAt: Date.now(),
    detail: "",
    statusHtml: "",
    courseId: options.courseId || "",
    lessonPosition: options.lessonPosition ?? null,
    queued: Boolean(options.queued),
    onTick: typeof options.onTick === "function" ? options.onTick : null,
    onCancel: typeof options.onCancel === "function" ? options.onCancel : null,
  });
  renderActiveJobsPill();
  ensureActiveJobsTicker();
  return controller;
}

function endJob(key) {
  state.activeJobs.delete(key);
  renderActiveJobsPill();
  ensureActiveJobsTicker();
}

function cancelJob(key) {
  const job = state.activeJobs.get(key);
  if (job) {
    if (typeof job.onCancel === "function") {
      try {
        job.onCancel();
      } catch {}
    }
    job.controller.abort();
    state.activeJobs.delete(key);
    renderActiveJobsPill();
    ensureActiveJobsTicker();
  }
}

function renderActiveJobsPill() {
  let bar = $("active-jobs-bar");
  if (state.activeJobs.size === 0) {
    if (bar) bar.remove();
    return;
  }
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "active-jobs-bar";
    bar.className = "active-jobs-bar";
    document.body.appendChild(bar);
  }
  const items = Array.from(state.activeJobs.entries()).map(
    ([key, job]) => `
      <div class="active-job-item${job.queued ? " is-queued" : ""}" data-job="${escapeHtml(key)}">
        ${job.queued ? '<span class="active-job-lead active-job-queue-icon" aria-hidden="true">⏳</span>' : '<span class="active-job-lead spinner"></span>'}
        <div class="active-job-text">
          <div class="active-job-label">${escapeHtml(job.label)}</div>
          <div class="active-job-meta">${escapeHtml(formatJobMetaText(job))}</div>
        </div>
        <button class="btn btn-ghost btn-xs btn-cancel-job" data-job="${escapeHtml(key)}" title="Interrompi">✕</button>
      </div>`
  );
  bar.innerHTML = items.join("");
  bar.querySelectorAll(".btn-cancel-job").forEach((b) => {
    b.onclick = () => {
      cancelJob(b.dataset.job);
      toast("Generazione interrotta");
    };
  });
}

function createThrottledRenderer(renderFn, minIntervalMs = 220) {
  let timer = null;
  let rafId = null;
  let lastRun = 0;
  let pending = false;

  const exec = () => {
    timer = null;
    rafId = null;
    if (!pending) return;
    pending = false;
    lastRun = performance.now();
    renderFn();
  };

  return {
    schedule() {
      pending = true;
      if (timer !== null || rafId !== null) return;
      const elapsed = performance.now() - lastRun;
      const wait = Math.max(0, minIntervalMs - elapsed);
      if (wait === 0) {
        rafId = requestAnimationFrame(exec);
      } else {
        timer = setTimeout(() => {
          timer = null;
          rafId = requestAnimationFrame(exec);
        }, wait);
      }
    },
    flush() {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      pending = false;
      renderFn();
    },
    cancel() {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      pending = false;
    },
  };
}

function smartScrollToBottom(el) {
  if (!el) return;
  const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
  if (distFromBottom < 140) {
    el.scrollTop = el.scrollHeight;
  }
}

// ---------------------------------------------------------------------------
// API helpers & notifications
// ---------------------------------------------------------------------------

async function api(url, opts = {}) {
  const res = await fetch(url, { cache: "no-store", ...opts });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    throw new Error(data?.detail || `Errore HTTP ${res.status}`);
  }
  const method = (opts.method || "GET").toUpperCase();
  if (method === "POST") scheduleUsageRefresh();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method) && !url.startsWith("/api/sync/")) {
    scheduleSyncStatusRefresh();
  }
  return data;
}

async function streamSSE(url, bodyObj, handlers) {
  const isFormData = typeof FormData !== "undefined" && bodyObj instanceof FormData;
  const fetchOpts = {
    method: "POST",
    body: isFormData ? bodyObj : JSON.stringify(bodyObj),
    signal: handlers.signal,
  };
  if (!isFormData) {
    fetchOpts.headers = { "Content-Type": "application/json" };
  }
  const res = await fetch(url, fetchOpts);
  if (!res.ok) {
    const errText = await res.text();
    let msg = errText;
    try {
      msg = JSON.parse(errText).detail || errText;
    } catch {}
    throw new Error(msg || `Errore HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processFrame = (part) => {
    const lines = part.split("\n");
    const dataLines = [];
    for (const line of lines) {
      if (line.startsWith("data:")) {
        dataLines.push(line.slice(line.startsWith("data: ") ? 6 : 5));
      }
    }
    if (dataLines.length === 0) return;
    let ev = null;
    try {
      ev = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }
    handlers.onEvent?.(ev);
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        break;
      }
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const part of parts) {
        if (part.trim()) processFrame(part);
      }
    }
    if (buffer.trim()) {
      for (const part of buffer.replace(/\r\n/g, "\n").split("\n\n")) {
        if (part.trim()) processFrame(part);
      }
    }
  } finally {
    try {
      await reader.cancel();
    } catch {}
    try {
      reader.releaseLock();
    } catch {}
    scheduleUsageRefresh();
    scheduleSyncStatusRefresh();
  }
}

function toast(msg, kind = "ok") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("toast-container").appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setButtonLoading(btn, loading, loadingText = "Elaborazione...") {
  if (!btn) return;
  if (loading) {
    if (btn.dataset.origHtml === undefined) {
      btn.dataset.origHtml = btn.innerHTML;
    }
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner"></span> ${escapeHtml(loadingText)}`;
  } else {
    btn.disabled = false;
    if (btn.dataset.origHtml !== undefined) {
      btn.innerHTML = btn.dataset.origHtml;
      delete btn.dataset.origHtml;
    }
  }
}

// ---------------------------------------------------------------------------
// Markdown + KaTeX + Obsidian Callouts & Wikilinks renderer
// ---------------------------------------------------------------------------

function sanitizeRenderedHtml(html) {
  if (window.DOMPurify) {
    return window.DOMPurify.sanitize(html, {
      FORBID_TAGS: ["script", "style", "iframe", "object", "embed", "form", "input", "textarea", "select"],
      FORBID_ATTR: ["onerror", "onload", "onclick", "onmouseover", "onfocus", "onblur"],
      ALLOW_DATA_ATTR: false,
      ADD_ATTR: ["data-wl-target", "data-wl-ext", "role", "tabindex"],
    });
  }
  // Safe fallback if DOMPurify CDN fails to load offline
  return String(html || "")
    .replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, "")
    .replace(/<iframe\b[^<]*(?:(?!<\/iframe>)<[^<]*)*<\/iframe>/gi, "")
    .replace(/\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, "")
    .replace(/\bhref\s*=\s*(["'])\s*javascript:[^"']*\1/gi, 'href="#"');
}

const _katexCache = new Map();
const _KATEX_CACHE_MAX = 1500;

function _renderKatexCached(tex, displayMode) {
  const cleanTex = String(tex || "").trim();
  const key = `${displayMode ? "D" : "I"}:${cleanTex}`;
  if (_katexCache.has(key)) {
    const cached = _katexCache.get(key);
    _katexCache.delete(key);
    _katexCache.set(key, cached);
    return cached;
  }
  let rendered = escapeHtml(tex);
  if (window.katex) {
    try {
      rendered = window.katex.renderToString(cleanTex, {
        displayMode,
        throwOnError: false,
        strict: false,
      });
    } catch {
      rendered = `<code>${escapeHtml(tex)}</code>`;
    }
  }
  if (_katexCache.size >= _KATEX_CACHE_MAX) {
    const oldest = _katexCache.keys().next().value;
    if (oldest !== undefined) _katexCache.delete(oldest);
  }
  _katexCache.set(key, rendered);
  return rendered;
}

function renderMarkdownWithMath(rawMd, courseFolder = "") {
  let text = String(rawMd || "");
  if (!text.trim()) {
    return '<p class="muted">Nessun contenuto ancora presente. Usa "Genera Teoria" per iniziare.</p>';
  }

  // Strip leading YAML frontmatter so Obsidian metadata does not render as a setext heading
  text = text.replace(/^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)/, "");
  if (!text.trim()) {
    return '<p class="muted">Nessun contenuto ancora presente. Usa "Genera Teoria" per iniziare.</p>';
  }

  const nonce = Math.random().toString(36).slice(2, 10);
  const mathTokens = [];
  const storeMath = (tex, displayMode) => {
    const idx = mathTokens.length;
    const id = `@@M_${nonce}_${idx}@@`;
    mathTokens.push({ id, tex, displayMode });
    return id;
  };

  // Protect fenced code blocks and inline code spans first
  const codeTokens = [];
  let safe = text.replace(/```[\s\S]*?```/g, (m) => {
    const id = `@@C_${nonce}_${codeTokens.length}@@`;
    codeTokens.push({ id, raw: m });
    return id;
  });
  safe = safe.replace(/`[^`\n]+`/g, (m) => {
    const id = `@@C_${nonce}_${codeTokens.length}@@`;
    codeTokens.push({ id, raw: m });
    return id;
  });

  // Protect block math $$...$$ and \[...\]
  safe = safe.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => storeMath(tex, true));
  safe = safe.replace(/\\\[([\s\S]+?)\\\]/g, (_, tex) => storeMath(tex, true));

  // Protect inline math $...$ and \(...\)
  safe = safe.replace(/(?<!\\)\$([^\n$]+?)(?<!\\)\$/g, (_, tex) => storeMath(tex, false));
  safe = safe.replace(/\\\((.+?)\\\)/g, (_, tex) => storeMath(tex, false));

  // Obsidian image embeds: ![[file.png|300]] or ![[file.png]]
  safe = safe.replace(/!\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, fname, width) => {
    const clean = fname.trim();
    const wAttr = width && /^\d+$/.test(width.trim()) ? ` style="max-width:${width.trim()}px"` : "";
    const url = `/api/vault/asset?filename=${encodeURIComponent(clean)}&course_folder=${encodeURIComponent(courseFolder || "")}`;
    return `<img src="${url}" alt="${escapeHtml(clean)}"${wAttr} loading="lazy" />`;
  });

  // Obsidian wikilinks: [[target|alias]] or [[target]] — clickable (Teo or ↗ Obsidian)
  safe = safe.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, target, alias) => {
    const cleanTarget = target.trim();
    const label = (alias || target).trim();
    return `<span class="wikilink-chip" data-wl-target="${escapeHtml(cleanTarget)}" role="button" tabindex="0" title="Clic: apri in Teo · Ctrl+Clic o ↗: apri in Obsidian"><span>${escapeHtml(label)}</span><span class="wl-ext" data-wl-ext="1" title="Apri in Obsidian">↗</span></span>`;
  });

  // Restore code blocks & inline code before marked parses
  for (const c of codeTokens) {
    safe = safe.replace(c.id, () => c.raw);
  }

  let html = "";
  if (window.marked) {
    html = window.marked.parse(safe, { breaks: false, gfm: true });
  } else {
    html = `<pre>${escapeHtml(safe)}</pre>`;
  }

  html = sanitizeRenderedHtml(html);

  // Transform Obsidian callouts inside blockquotes (supporting both single-paragraph and multi-paragraph callouts)
  const temp = document.createElement("div");
  temp.innerHTML = html;

  temp.querySelectorAll("blockquote").forEach((bq) => {
    const firstP = bq.querySelector(":scope > p");
    if (!firstP) return;
    const rawLines = (firstP.innerHTML || "").split(/\n|<br\s*\/?>/i);
    const firstLineText = (rawLines[0] || "").replace(/<[^>]+>/g, "").trim();
    const m = firstLineText.match(/^\[!(info|tip|question|warning|note|important|example)\]\s*(.*)$/i);
    if (!m) return;
    const kind = m[1].toLowerCase();
    const titleText = m[2] || kind.toUpperCase();
    const cls =
      kind === "tip"
        ? "callout callout-tip"
        : kind === "question"
        ? "callout callout-question"
        : kind === "warning"
        ? "callout callout-warning"
        : kind === "example"
        ? "callout callout-example"
        : "callout";
    bq.className = cls;
    const titleDiv = document.createElement("div");
    titleDiv.className = "callout-title";
    titleDiv.textContent = titleText;
    bq.insertBefore(titleDiv, firstP);
    const rest = rawLines.slice(1).join("\n").trim();
    if (rest) {
      firstP.innerHTML = rest;
    } else {
      firstP.remove();
    }
  });

  let finalHtml = temp.innerHTML;
  if (mathTokens.length > 0) {
    const tokenRe = new RegExp(`@@M_${nonce}_(\\d+)@@`, "g");
    finalHtml = finalHtml.replace(tokenRe, (full, idxStr) => {
      const tok = mathTokens[Number(idxStr)];
      if (!tok) return full;
      return _renderKatexCached(tok.tex, tok.displayMode);
    });
  }
  return finalHtml;
}

// ---------------------------------------------------------------------------
// Views & Navigation
// ---------------------------------------------------------------------------

function _getActiveScrollKey(viewName = null) {
  const active =
    viewName ||
    document.querySelector(".view.active")?.id?.replace(/^view-/, "") ||
    "";
  if (!active) return null;
  if (active === "lesson" && state.currentLessonDetail?.lesson?.id) {
    return `lesson:${state.currentLessonDetail.lesson.id}:${state.currentTab || "theory"}`;
  }
  if (active === "course" && state.currentCourse?.id) {
    return `course:${state.currentCourse.id}:${state.currentCourseTab || "lessons"}`;
  }
  return active;
}

function _saveCurrentViewScroll() {
  const mainArea = document.querySelector(".main-area");
  const key = _getActiveScrollKey();
  if (mainArea && key) {
    state.viewScrollTop.set(key, mainArea.scrollTop);
  }
}

function _restoreViewScroll(key) {
  const mainArea = document.querySelector(".main-area");
  if (!mainArea || !key) return;
  const saved = state.viewScrollTop.get(key);
  requestAnimationFrame(() => {
    mainArea.scrollTop = typeof saved === "number" ? saved : 0;
  });
}

function showView(name) {
  _saveCurrentViewScroll();
  if (name !== "capture" && typeof stopCapturePolling === "function") {
    stopCapturePolling();
  }
  if (name !== "lesson") {
    stopLessonObsidianWatch();
    updateObsidianLivePill("");
  }
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  $(`view-${name}`)?.classList.add("active");
  if (window.TeoCompanion?.applyLayoutClasses) {
    window.TeoCompanion.applyLayoutClasses();
  }

  // Update active icon rail button
  const railMap = {
    today: "rail-btn-today",
    course: "rail-btn-courses",
    lesson: "rail-btn-courses",
    planner: "btn-open-planner",
    capture: "btn-open-capture",
    "vault-tools": "btn-open-vault-tools",
  };
  document.querySelectorAll(".icon-rail .rail-btn[data-nav]").forEach((b) => {
    b.classList.toggle("active", b.id === railMap[name]);
  });

  // Auto-collapse course drawer on focused full-width views
  if (["today", "planner", "capture", "vault-tools"].includes(name)) {
    setDrawerCollapsed(true);
  } else if (name === "course") {
    setDrawerCollapsed(false);
  } else if (name === "lesson") {
    setDrawerCollapsed(true);
  }

  _restoreViewScroll(_getActiveScrollKey(name));
}

function updateUrlHash(newHash) {
  const target = newHash ? (newHash.startsWith("#") ? newHash : `#${newHash}`) : "";
  if (window.location.hash !== target) {
    history.replaceState(null, "", target || window.location.pathname + window.location.search);
  }
}

function parseUrlHash() {
  const raw = (window.location.hash || "").replace(/^#\/?/, "").trim();
  if (!raw) return null;
  let parts;
  try {
    parts = raw.split("/").map((p) => decodeURIComponent(p));
  } catch {
    return null;
  }
  if (parts[0] === "today") {
    return { today: true };
  }
  if (parts[0] === "planner") {
    const validSub = new Set(["calendar", "goals", "chat"]);
    const subTab = validSub.has(parts[1]) ? parts[1] : "calendar";
    const threadId = subTab === "chat" && parts[2] ? parts[2] : null;
    return { planner: true, subTab, threadId };
  }
  if (parts[0] === "course" && parts[1]) {
    if (parts[2] === "lesson" && parts[3]) {
      const validTabs = new Set(["theory", "sources", "chat", "quiz", "links", "patch"]);
      const tab = validTabs.has(parts[4]) ? parts[4] : "theory";
      return { courseId: parts[1], lessonId: parts[3], tab, courseTab: "lessons" };
    }
    const courseTab = parts[2] === "exam" ? "exam" : "lessons";
    return { courseId: parts[1], lessonId: null, tab: "theory", courseTab };
  }
  return null;
}

function showTab(tabName) {
  if ($("view-lesson")?.classList.contains("active")) {
    _saveCurrentViewScroll();
  }
  const validTabs = new Set(["theory", "sources", "chat", "quiz", "links", "patch"]);
  const nextTab = validTabs.has(tabName) ? tabName : "theory";
  state.currentTab = nextTab;
  const lessonView = $("view-lesson");
  if (lessonView) {
    lessonView.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === nextTab);
    });
    lessonView.querySelectorAll(".sk-tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.skTab === nextTab);
    });
    lessonView.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
  }
  $(`tab-${nextTab}`)?.classList.add("active");
  if (state.currentLessonDetail?.lesson?.id && state.currentCourse?.id) {
    TeoTabMemory.recordLessonTab(state.currentCourse.id, state.currentLessonDetail.lesson.id, nextTab);
    updateUrlHash(`course/${encodeURIComponent(state.currentCourse.id)}/lesson/${encodeURIComponent(state.currentLessonDetail.lesson.id)}/${nextTab}`);
  }
  if ($("view-lesson")?.classList.contains("active")) {
    _restoreViewScroll(_getActiveScrollKey("lesson"));
  }
  if (nextTab === "chat") {
    closeChatQuestionsPopover();
    requestAnimationFrame(() => {
      const wrap = $("chat-messages");
      if (wrap && state.chatMessages.length > 0) {
        wrap.scrollTop = wrap.scrollHeight;
      }
      updateChatScrollBottomBtn();
      syncChatRailScrollMask();
      updateActiveChatQuestion();
      syncChatComposerState();
    });
  }
}

function showCourseTab(tabName, opts = { updateHash: true }) {
  if ($("view-course")?.classList.contains("active")) {
    _saveCurrentViewScroll();
  }
  const nextTab = tabName === "exam" ? "exam" : "lessons";
  state.currentCourseTab = nextTab;
  const courseView = $("view-course");
  if (courseView) {
    courseView.querySelectorAll("#course-tabs-bar .tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.courseTab === nextTab);
    });
    courseView.querySelectorAll(".course-tab-panel").forEach((p) => p.classList.remove("active"));
  }
  $(`course-tab-${nextTab}`)?.classList.add("active");
  if (state.currentCourse?.id && opts.recordMemory !== false) {
    TeoTabMemory.recordCourseHub(state.currentCourse.id, nextTab);
  }
  if (opts.updateHash !== false && state.currentCourse?.id) {
    const suffix = nextTab === "exam" ? "/exam" : "";
    updateUrlHash(`course/${encodeURIComponent(state.currentCourse.id)}${suffix}`);
  }
  if ($("view-course")?.classList.contains("active")) {
    _restoreViewScroll(_getActiveScrollKey("course"));
  }
  if (nextTab === "exam" && window.TeoExam?.onTabActivated) {
    window.TeoExam.onTabActivated();
  }
}

function openModal(title, htmlOrElement, opts = {}) {
  $("modal-title").textContent = title;
  $("modal-box").classList.toggle("modal-wide", Boolean(opts.wide));
  $("modal-box").classList.toggle("modal-settings-v2", Boolean(opts.settingsV2));
  const body = $("modal-body");
  body.innerHTML = "";
  if (typeof htmlOrElement === "string") {
    body.innerHTML = htmlOrElement;
  } else {
    body.appendChild(htmlOrElement);
  }
  $("modal-backdrop").classList.remove("hidden");
}

function closeModal() {
  $("modal-backdrop").classList.add("hidden");
  $("modal-box").classList.remove("modal-wide");
  $("modal-box").classList.remove("modal-settings-v2");
  const body = $("modal-body");
  if (body) body.innerHTML = "";
}

// ---------------------------------------------------------------------------
// Initialization & Data Loading
// ---------------------------------------------------------------------------

async function loadBootstrap(opts = {}) {
  const [settingsRes, modelsRes, coursesRes] = await Promise.all([
    api("/api/settings"),
    api("/api/models"),
    api("/api/courses"),
  ]);
  state.settings = settingsRes.settings || {};
  state.resolvedVaultName = settingsRes.resolved_vault_name || "";
  state.lastSettingsSyncAt = Date.now();
  state.models = modelsRes.models || [];
  state.courses = coursesRes.courses || [];
  state.lessonsByCourseCache.clear();

  try {
    const localTheme = localStorage.getItem("teo_ui_theme");
    const serverTheme = state.settings.ui_theme === "carta" ? "carta" : "dark";
    applyUiTheme(localTheme || serverTheme, { persistBackend: false });
  } catch {
    applyUiTheme(state.settings.ui_theme || "dark", { persistBackend: false });
  }

  const pill = $("vault-status-pill");
  if (settingsRes.vault_exists) {
    pill.textContent = "Obsidian connesso";
    pill.className = "vault-pill ok";
  } else {
    pill.textContent = "Vault non trovato";
    pill.className = "vault-pill err";
  }

  populateModelSelects();
  renderCoursesSidebar();
  if (window.TeoPlanner?.refreshSidebarWidget) {
    window.TeoPlanner.refreshSidebarWidget();
  }
  if (window.TeoPlanner?.onCoursesChanged) {
    window.TeoPlanner.onCoursesChanged();
  }

  if (opts.followHash) {
    const route = parseUrlHash();
    if (route?.today && window.TeoToday?.open) {
      await window.TeoToday.open({ updateHash: false });
      return;
    }
    if (route?.planner && window.TeoPlanner?.open) {
      await window.TeoPlanner.open(route.subTab || "calendar", {
        threadId: route.threadId || null,
        updateHash: false,
      });
      return;
    }
    if (route && state.courses.some((c) => c.id === route.courseId)) {
      await selectCourse(route.courseId, {
        updateHash: !route.lessonId,
        courseTab: route.courseTab || "lessons",
      });
      if (route.lessonId && state.lessons.some((l) => l.id === route.lessonId)) {
        await openLesson(route.lessonId, route.tab);
      }
      return;
    }
  }

  const inCaptureView = $("view-capture")?.classList.contains("active");
  const inVaultToolsView = $("view-vault-tools")?.classList.contains("active");
  const inPlannerView = $("view-planner")?.classList.contains("active");
  if (inCaptureView || inVaultToolsView || inPlannerView) {
    return;
  }

  if (state.currentCourse && state.courses.some((c) => c.id === state.currentCourse.id)) {
    const activeLessonId = state.currentLessonDetail?.lesson?.id || null;
    const inLessonView = $("view-lesson")?.classList.contains("active");
    await selectCourse(state.currentCourse.id, {
      updateHash: !(inLessonView && activeLessonId),
      courseTab: inLessonView ? "lessons" : state.currentCourseTab || "lessons",
    });
    if (inLessonView && activeLessonId && state.lessons.some((l) => l.id === activeLessonId)) {
      await openLesson(activeLessonId, state.currentTab || "theory");
    }
    return;
  }

  if ($("view-today")?.classList.contains("active")) {
    if (window.TeoToday?.refresh) await window.TeoToday.refresh();
    return;
  }

  if (state.courses.length > 0) {
    if (window.TeoToday?.open) {
      await window.TeoToday.open({ updateHash: false });
    } else {
      await selectCourse(state.courses[0].id);
    }
  } else {
    state.currentCourse = null;
    state.lessons = [];
    state.currentLessonDetail = null;
    updateUrlHash("");
    showView("welcome");
  }
}

function getSavedModel(key) {
  const s = state.settings || {};
  if (key === "theory_model") return s.theory_model || "gemini-4-neon-medium";
  if (key === "chat_model") return s.chat_model || s.theory_model || "gemini-4-neon-medium";
  if (key === "quiz_model") return s.quiz_model || s.fast_model || "gemini-3.8-flash-medium";
  if (key === "quiz_ask_model") return s.quiz_ask_model || s.chat_model || s.theory_model || "gemini-4-neon-medium";
  if (key === "exam_model") return s.exam_model || s.theory_model || "gemini-4-neon-medium";
  if (key === "planner_model") return s.planner_model || s.chat_model || s.theory_model || "gemini-4-neon-medium";
  if (key === "vision_model") return s.vision_model || "gemini-4-carbon-medium";
  return s[key] || "gemini-4-neon-medium";
}

async function saveModelPreference(key, modelId) {
  if (!modelId) return;
  state.settings[key] = modelId;
  if (key === "quiz_model") state.settings.fast_model = modelId;
  try {
    const res = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [key]: modelId }),
    });
    if (res?.settings) state.settings = res.settings;
  } catch (err) {
    toast(err.message, "err");
  }
}

function getModelsWithFallback(selectedId) {
  const models = state.models || [];
  if (!selectedId || models.some((m) => m.id === selectedId)) {
    return models;
  }
  return [...models, { id: selectedId, label: `${selectedId} (non disponibile)` }];
}

function populateModelSelects() {
  const selects = [
    { el: $("theory-model-select"), key: "theory_model" },
    { el: $("chat-model-select"), key: "chat_model" },
    { el: $("quiz-model-select"), key: "quiz_model" },
    { el: $("exam-model-select"), key: "exam_model" },
    { el: $("planner-model-select"), key: "planner_model" },
  ];
  for (const { el, key } of selects) {
    if (!el) continue;
    const def = getSavedModel(key);
    el.innerHTML = "";
    for (const m of getModelsWithFallback(def)) {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = m.label;
      if (m.id === def) opt.selected = true;
      el.appendChild(opt);
    }
    el.onchange = () => saveModelPreference(key, el.value);
  }
  const quizAskEl = $("quiz-ask-model");
  if (quizAskEl) {
    const savedQuizAsk = getSavedModel("quiz_ask_model");
    const prevOnChange = quizAskEl.onchange;
    quizAskEl.innerHTML = "";
    for (const m of getModelsWithFallback(savedQuizAsk)) {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = m.label;
      if (m.id === savedQuizAsk) opt.selected = true;
      quizAskEl.appendChild(opt);
    }
    quizAskEl.onchange = prevOnChange || ((e) => saveModelPreference("quiz_ask_model", e.target.value));
  }
  const expEl = $("theory-expansion-select");
  if (expEl) {
    expEl.value = getSavedExpansion();
    expEl.onchange = () => saveExpansionPreference(expEl.value);
  }
  const modeEl = $("theory-mode-select");
  if (modeEl) {
    modeEl.value = getSavedTheoryMode(state.currentLessonDetail?.lesson);
    modeEl.onchange = () => saveTheoryModePreference(modeEl.value);
  }
}

const SYNCED_UI_SETTING_KEYS = [
  "theory_model",
  "chat_model",
  "quiz_model",
  "quiz_ask_model",
  "exam_model",
  "fast_model",
  "theory_expansion",
  "theory_mode",
  "auto_save_obsidian",
];

async function syncSettingsFromBackend() {
  if ($("set-save")) return;
  try {
    const res = await api("/api/settings");
    if (!res?.settings) return;
    const prev = state.settings || {};
    const next = res.settings;
    const changed = SYNCED_UI_SETTING_KEYS.some((k) => (prev[k] || "") !== (next[k] || ""));
    state.settings = next;
    if (changed) {
      populateModelSelects();
    }
  } catch {
    // Ignore transient polling failures
  }
}

const VALID_EXPANSIONS = new Set(["fedele", "bilanciato", "esteso"]);
const VALID_THEORY_MODES = new Set(["generate", "improve"]);

function getSavedExpansion() {
  const val = (state.settings?.theory_expansion || "bilanciato").toLowerCase();
  return VALID_EXPANSIONS.has(val) ? val : "bilanciato";
}

function getSavedTheoryMode(lesson = null) {
  const saved = (state.settings?.theory_mode || "").toLowerCase();
  if (VALID_THEORY_MODES.has(saved)) return saved;
  return (lesson?.content_md || "").trim() ? "improve" : "generate";
}

async function saveExpansionPreference(level) {
  const val = VALID_EXPANSIONS.has(level) ? level : "bilanciato";
  state.settings.theory_expansion = val;
  try {
    const res = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ theory_expansion: val }),
    });
    if (res?.settings) state.settings = res.settings;
  } catch (err) {
    toast(err.message, "err");
  }
}

async function saveTheoryModePreference(mode) {
  const val = VALID_THEORY_MODES.has(mode) ? mode : "generate";
  state.settings.theory_mode = val;
  try {
    const res = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ theory_mode: val }),
    });
    if (res?.settings) state.settings = res.settings;
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderCoursesSidebar() {
  const wrap = $("courses-list");
  wrap.innerHTML = "";
  if (state.courses.length === 0) {
    wrap.innerHTML = '<div class="muted small">Nessun corso ancora.</div>';
    return;
  }
  state.courses.forEach((c, idx) => {
    const pct = c.total_lessons > 0 ? Math.round((c.completed_lessons / c.total_lessons) * 100) : 0;
    const color = getTeoCourseColor(c.id, idx);
    const circ = 2 * Math.PI * 14;
    const dash = Math.round((circ * pct) / 100);
    const row = document.createElement("div");
    row.className = "course-item-row" + (state.currentCourse?.id === c.id ? " active" : "");

    const btn = document.createElement("button");
    btn.className = "course-item" + (state.currentCourse?.id === c.id ? " active" : "");
    btn.innerHTML = `
      <div class="course-item-flex">
        <span class="course-color-dot" style="background:${color}"></span>
        <div class="course-item-body">
          <div class="course-item-title">${escapeHtml(formatCourseDisplayName(c.name))}</div>
          <div class="course-item-meta">${c.completed_lessons}/${c.total_lessons} · ${pct}%${c.pending_doubts ? ` · ${c.pending_doubts}d` : ""}</div>
        </div>
        <svg class="course-ring" viewBox="0 0 36 36" aria-hidden="true">
          <circle class="course-ring-track" cx="18" cy="18" r="14" fill="none" stroke-width="3.5"/>
          <circle cx="18" cy="18" r="14" fill="none" stroke="${color}" stroke-width="3.5" stroke-dasharray="${dash} ${Math.round(circ)}" stroke-linecap="round" transform="rotate(-90 18 18)"/>
        </svg>
      </div>
    `;
    btn.onclick = () => openCourseWithMemory(c.id);

    const delBtn = document.createElement("button");
    delBtn.className = "course-item-del";
    delBtn.title = `Rimuovi corso "${c.name}"`;
    delBtn.setAttribute("aria-label", `Rimuovi corso ${c.name}`);
    delBtn.textContent = "✕";
    delBtn.onclick = (e) => {
      e.stopPropagation();
      openDeleteCourseModal(c);
    };

    row.appendChild(btn);
    row.appendChild(delBtn);
    wrap.appendChild(row);
  });
}

function openDeleteCourseModal(course) {
  if (!course) return;
  const lessonsInfo =
    course.total_lessons !== undefined
      ? ` (${course.total_lessons} ${course.total_lessons === 1 ? "lezione" : "lezioni"})`
      : "";
  openModal(
    "Conferma rimozione corso",
    `
    <div class="danger-box">
      <strong>Stai per rimuovere il corso "${escapeHtml(course.name)}"${lessonsInfo}.</strong>
      <p class="small" style="margin:6px 0 0;">
        Verranno eliminati da Teo tutte le lezioni, le chat, i punti critici e i quiz associati a questo corso.
        <strong>Le note presenti nel tuo vault Obsidian non verranno toccate.</strong>
      </p>
    </div>
    <label class="checkbox-label" style="margin:12px 0;">
      <input id="del-course-confirm-chk" type="checkbox" />
      <span>Sì, sono sicuro di voler rimuovere questo corso da Teo</span>
    </label>
    <div class="row-gap" style="justify-content:flex-end;">
      <button id="del-course-cancel" class="btn btn-secondary">Annulla</button>
      <button id="del-course-confirm" class="btn btn-danger" disabled>Rimuovi corso</button>
    </div>
  `
  );
  const chk = $("del-course-confirm-chk");
  const confirmBtn = $("del-course-confirm");
  const cancelBtn = $("del-course-cancel");
  cancelBtn.focus();
  cancelBtn.onclick = closeModal;
  chk.onchange = () => {
    confirmBtn.disabled = !chk.checked;
  };
  confirmBtn.onclick = async () => {
    if (!chk.checked) return;
    setButtonLoading(confirmBtn, true, "Rimozione...");
    try {
      await api(`/api/courses/${course.id}`, { method: "DELETE" });
      TeoTabMemory.clearCourse(course.id);
      if (state.currentCourse?.id === course.id) {
        state.currentCourse = null;
        state.currentLessonDetail = null;
      }
      closeModal();
      await loadBootstrap();
      toast(`Corso "${course.name}" rimosso da Teo`);
    } catch (err) {
      toast(err.message, "err");
      setButtonLoading(confirmBtn, false);
    }
  };
}

async function selectCourse(courseId, opts = { updateHash: true, courseTab: "lessons" }) {
  const seq = ++state.courseLoadSeq;
  try {
    const data = await api(`/api/courses/${courseId}/lessons`);
    if (seq !== state.courseLoadSeq) return;
    if (state.currentCourse?.id !== courseId) {
      state.courseFilter = "all";
      state.courseSearch = "";
      if ($("course-lesson-search")) $("course-lesson-search").value = "";
    }
    state.currentCourse = data.course;
    state.lessons = data.lessons || [];
    state.courseAlignment = data.alignment || null;
    state.lessonsByCourseCache.set(courseId, state.lessons);
    if (!opts.preserveLesson) {
      state.currentLessonDetail = null;
    }
    const nextCourseTab = opts.courseTab === "exam" ? "exam" : "lessons";
    const examCountEl = $("course-tab-exam-count");
    const courseSummary = state.courses.find((c) => c.id === courseId);
    if (examCountEl && courseSummary && courseSummary.exam_items_count !== undefined) {
      examCountEl.textContent = String(courseSummary.exam_items_count || 0);
    }
    if (window.TeoExam?.onCourseLoaded) {
      window.TeoExam.onCourseLoaded(data.course, state.lessons);
    }
    renderCoursesSidebar();
    renderCourseHome();
    if (!opts.skipView) {
      showView("course");
      showCourseTab(nextCourseTab, {
        updateHash: opts.updateHash !== false,
        recordMemory: opts.recordMemory !== false,
      });
    }
  } catch (err) {
    if (seq === state.courseLoadSeq) toast(err.message, "err");
  }
}

async function openCourseWithMemory(courseId) {
  if (!courseId) return;
  const inLesson = $("view-lesson")?.classList.contains("active");
  const inCourse = $("view-course")?.classList.contains("active");

  // Clicking the already-active course in the sidebar while inside one of its lessons
  // returns to that course's hub (convenient alongside the ← back button).
  if (inLesson && state.currentCourse?.id === courseId) {
    state.wikilinkHistory = [];
    renderWikilinkBackButton();
    await selectCourse(courseId, { updateHash: true, courseTab: "lessons" });
    return;
  }

  const mem = TeoTabMemory.getCourse(courseId);
  if (mem?.view === "lesson" && mem.lessonId) {
    if (
      state.currentCourse?.id === courseId &&
      state.currentLessonDetail?.lesson?.id === mem.lessonId
    ) {
      showView("lesson");
      showTab(mem.lessonTab || state.currentTab || "theory");
      startLessonObsidianWatch(mem.lessonId);
      return;
    }
    await selectCourse(courseId, {
      updateHash: false,
      courseTab: "lessons",
      skipView: true,
      recordMemory: false,
    });
    if (state.currentCourse?.id !== courseId) return;
    if (state.lessons.some((l) => l.id === mem.lessonId)) {
      await openLesson(mem.lessonId, mem.lessonTab);
      return;
    }
    TeoTabMemory.clearLesson(courseId, mem.lessonId);
    showView("course");
    showCourseTab(mem.courseTab || "lessons", { updateHash: true });
    return;
  }

  const targetCourseTab = mem?.courseTab === "exam" ? "exam" : "lessons";
  if (
    !inCourse &&
    state.currentCourse?.id === courseId &&
    !state.currentLessonDetail
  ) {
    showView("course");
    showCourseTab(targetCourseTab, { updateHash: true });
    return;
  }
  await selectCourse(courseId, { updateHash: true, courseTab: targetCourseTab });
}

async function restoreCoursesTabMemory() {
  const mem = TeoTabMemory.getCourses();
  const hasMemCourse = Boolean(mem.courseId && state.courses.some((c) => c.id === mem.courseId));

  if (mem.view === "lesson" && hasMemCourse && mem.lessonId) {
    if (
      state.currentCourse?.id === mem.courseId &&
      state.currentLessonDetail?.lesson?.id === mem.lessonId
    ) {
      showView("lesson");
      showTab(mem.lessonTab || state.currentTab || "theory");
      startLessonObsidianWatch(mem.lessonId);
      return;
    }
    await selectCourse(mem.courseId, {
      updateHash: false,
      courseTab: "lessons",
      skipView: true,
      recordMemory: false,
    });
    if (state.currentCourse?.id !== mem.courseId) return;
    if (state.lessons.some((l) => l.id === mem.lessonId)) {
      await openLesson(mem.lessonId, mem.lessonTab);
      return;
    }
    TeoTabMemory.clearLesson(mem.courseId, mem.lessonId);
    showView("course");
    showCourseTab(mem.courseTab || "lessons", { updateHash: true });
    return;
  }

  if (hasMemCourse) {
    const targetCourseTab = mem.courseTab === "exam" ? "exam" : "lessons";
    if (state.currentCourse?.id === mem.courseId && !state.currentLessonDetail) {
      showView("course");
      showCourseTab(targetCourseTab, { updateHash: true });
      return;
    }
    await selectCourse(mem.courseId, { updateHash: true, courseTab: targetCourseTab });
    return;
  }

  if (state.currentCourse && state.courses.some((c) => c.id === state.currentCourse.id)) {
    if (state.currentLessonDetail?.lesson?.id) {
      showView("lesson");
      showTab(state.currentTab || "theory");
      startLessonObsidianWatch(state.currentLessonDetail.lesson.id);
      return;
    }
    showView("course");
    showCourseTab(state.currentCourseTab || "lessons", { updateHash: true });
    return;
  }

  if (state.courses[0]) {
    await openCourseWithMemory(state.courses[0].id);
  } else {
    setDrawerCollapsed(false);
  }
}

function _moduleOpenPrefsKey(courseId) {
  return `teo_mod_open:${courseId}`;
}

function _loadModuleOpenPrefs(courseId) {
  try {
    const raw = localStorage.getItem(_moduleOpenPrefsKey(courseId));
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function _saveModuleOpenPrefs(courseId, mapObj) {
  try {
    localStorage.setItem(_moduleOpenPrefsKey(courseId), JSON.stringify(mapObj));
  } catch {
    // ignore
  }
}

function _extractThemeLead(title) {
  const s = String(title || "").trim();
  const split = s.split(/\s+[—–-]\s+|:\s+/)[0] || s;
  const words = split.split(/\s+/).filter(Boolean).slice(0, 4);
  while (words.length > 2 && /^(e|ed|o|di|del|dello|della|dei|degli|delle|da|in|a|al|alla|per|con|su)$/i.test(words[words.length - 1])) {
    words.pop();
  }
  const joined = words.join(" ");
  return joined.length > 34 ? joined.slice(0, 34).trim() : joined;
}

function groupLessonsIntoModules(lessons) {
  const list = lessons || [];
  if (list.length === 0) return [];

  // Group by numeric module prefix (e.g. "1.1", "1.2" -> "Modulo 1") when present
  const dotPrefixCount = list.filter((l) => /^\d+\.\d+/.test(String(l.number_prefix || "").trim())).length;
  if (dotPrefixCount >= Math.max(2, Math.floor(list.length * 0.5))) {
    const map = new Map();
    for (const l of list) {
      const m = String(l.number_prefix || "").trim().match(/^(\d+)\.\d+/);
      const key = m ? `mod-${m[1]}` : "mod-misc";
      const tag = m ? `Modulo ${m[1]}` : "Altre";
      if (!map.has(key)) map.set(key, { id: key, tag, lessons: [] });
      map.get(key).lessons.push(l);
    }
    const out = [];
    for (const entry of map.values()) {
      const lead = _extractThemeLead(entry.lessons[0]?.title || "Argomenti");
      out.push({
        id: entry.id,
        tag: entry.tag,
        label: lead,
        lessons: entry.lessons,
      });
    }
    return out;
  }

  if (list.length <= 12) {
    return [
      {
        id: "mod-0",
        tag: "Modulo 1",
        label: "Programma del corso",
        lessons: list,
      },
    ];
  }
  const chunkSize = list.length > 60 ? 12 : 10;
  const mods = [];
  for (let i = 0; i < list.length; i += chunkSize) {
    const slice = list.slice(i, i + chunkSize);
    const firstNum = slice[0].number_prefix || String(i + 1).padStart(3, "0");
    const lastNum = slice[slice.length - 1].number_prefix || String(i + slice.length).padStart(3, "0");
    const modNum = mods.length + 1;
    const lead = _extractThemeLead(slice[0].title);
    mods.push({
      id: `mod-${String(modNum).padStart(2, "0")}`,
      tag: `Modulo ${modNum}`,
      label: `${lead} (${firstNum}–${lastNum})`,
      lessons: slice,
    });
  }
  return mods;
}

function _createCompactLessonRow(l, idx, total) {
  const statusVal = l.status || "da_fare";
  const statusIcon = statusVal === "completata" ? "✓" : "";
  const lenText = Number(l.content_length) > 0 ? `${formatCompactCount(l.content_length)} parole` : "—";
  const doubtBadge =
    l.pending_doubts_count > 0
      ? `<span class="badge badge-warning">${l.pending_doubts_count} ${l.pending_doubts_count === 1 ? "dubbio" : "dubbi"}</span>`
      : "";
  const isUnlinked = !l.obsidian_rel_path || l.obsidian_missing;
  const missingBadge = isUnlinked
    ? `<button type="button" class="badge badge-warning btn-row-link-obs" title="Collega o crea la nota su Obsidian">Collega nota</button>`
    : "";
  const contentBadge =
    !isUnlinked && !doubtBadge
      ? l.has_content
        ? `<span class="badge badge-muted">Teoria ok</span>`
        : `<span class="badge badge-muted">Bozza</span>`
      : "";
  const quizBadge = l.best_quiz
    ? `<span class="badge badge-success">${l.best_quiz.score}/${l.best_quiz.total}</span>`
    : "";
  const obsBtn = l.obsidian_uri
    ? `<button type="button" class="btn btn-obsidian btn-xs btn-row-obs" title="Apri direttamente in Obsidian">↗ Obsidian</button>`
    : "";

  const row = document.createElement("div");
  row.className = "mc-row" + (statusVal === "in_corso" ? " highlight" : "");
  row.innerHTML = `
    <button type="button" class="mc-status-dot-btn status-${escapeHtml(statusVal)}" title="Clicca per cambiare stato" aria-label="Cambia stato lezione ${escapeHtml(l.title)}">${statusIcon}</button>
    <span class="mc-r-num">${escapeHtml(l.number_prefix || String(idx + 1).padStart(3, "0"))}</span>
    <button type="button" class="mc-r-title" title="${escapeHtml(l.title)}">${escapeHtml(l.title)}</button>
    <div class="mc-r-badges">${missingBadge}${doubtBadge}${quizBadge}${contentBadge}</div>
    <span class="mc-r-len">${escapeHtml(lenText)}</span>
    <div class="mc-r-reorder">
      <button type="button" class="btn btn-ghost btn-xs btn-move-up" title="Sposta su" aria-label="Sposta su" ${idx === 0 ? "disabled" : ""}>↑</button>
      <button type="button" class="btn btn-ghost btn-xs btn-move-down" title="Sposta giù" aria-label="Sposta giù" ${idx === total - 1 ? "disabled" : ""}>↓</button>
    </div>
    <div class="mc-r-actions">
      ${obsBtn}
      <button type="button" class="btn btn-ghost btn-xs btn-open-lesson">Apri →</button>
    </div>
  `;
  row.querySelector(".mc-status-dot-btn").onclick = (e) => {
    e.stopPropagation();
    const next = statusVal === "da_fare" ? "in_corso" : statusVal === "in_corso" ? "completata" : "da_fare";
    updateLessonStatus(l.id, next);
  };
  row.querySelector(".mc-r-title").onclick = () => openLesson(l.id);
  row.querySelector(".btn-open-lesson").onclick = () => openLesson(l.id);
  row.querySelector(".btn-row-obs")?.addEventListener("click", (e) => {
    e.stopPropagation();
    openInObsidianUri(l.obsidian_uri);
  });
  row.querySelector(".btn-row-link-obs")?.addEventListener("click", (e) => {
    e.stopPropagation();
    openLesson(l.id, "theory");
  });
  row.querySelector(".btn-move-up").onclick = (e) => {
    e.stopPropagation();
    moveLesson(idx, -1);
  };
  row.querySelector(".btn-move-down").onclick = (e) => {
    e.stopPropagation();
    moveLesson(idx, 1);
  };
  return row;
}

function renderCourseHome() {
  const c = state.currentCourse;
  if (!c) return;
  const displayName = formatCourseDisplayName(c.name);
  $("course-title").textContent = displayName;
  if ($("mc-crumb-course-name")) $("mc-crumb-course-name").textContent = displayName;
  if ($("course-title-dot")) $("course-title-dot").style.background = getTeoCourseColor(c.id);
  $("course-desc").textContent = c.description || "";
  const badge = $("course-vault-badge");
  if (c.obsidian_folder) {
    badge.textContent = `obsidian://${c.obsidian_folder}`;
    badge.className = "badge badge-accent";
  } else {
    badge.textContent = "Solo locale";
    badge.className = "badge badge-muted";
  }
  $("btn-sync-course").disabled = !c.obsidian_folder;

  const total = state.lessons.length;
  if ($("course-tab-lessons-count")) $("course-tab-lessons-count").textContent = String(total);
  const seqBtn = $("btn-sequential-queue");
  if (seqBtn) seqBtn.disabled = total === 0;
  renderCourseSequentialQueueBanner();

  const realignBtn = $("btn-realign-course");
  const realignBadge = $("btn-realign-badge");
  const moreBadge = $("btn-course-more-badge");
  if (realignBtn) {
    realignBtn.disabled = total === 0;
    const align = state.courseAlignment;
    const needed = Boolean(align && align.needs_realign);
    realignBtn.classList.toggle("btn-realign-needed", needed);
    const issueCount = needed ? (align.missing_count || 0) + (align.misaligned_count || 0) : 0;
    if (realignBadge) {
      realignBadge.textContent = String(issueCount);
      realignBadge.classList.toggle("hidden", !needed || issueCount <= 0);
    }
    if (moreBadge) {
      moreBadge.textContent = String(issueCount);
      moreBadge.classList.toggle("hidden", !needed || issueCount <= 0);
      const moreBtn = $("btn-course-more");
      if (moreBtn) {
        moreBtn.title = needed && issueCount > 0
          ? `Altre azioni corso · Riallineamento consigliato (${issueCount})`
          : "Altre azioni corso";
        moreBtn.setAttribute("aria-label", moreBtn.title);
      }
    }
    const mcRealignBanner = $("mc-realign-banner");
    if (mcRealignBanner) {
      if (needed && issueCount > 0) {
        mcRealignBanner.classList.remove("hidden");
        mcRealignBanner.innerHTML = `
          <span><strong>Riallineamento consigliato</strong> · ${issueCount} ${issueCount === 1 ? "nota da verificare" : "note da verificare"} con Obsidian.</span>
          <button type="button" class="btn btn-secondary btn-xs" id="mc-realign-banner-btn">Riallinea con Obsidian</button>
        `;
        mcRealignBanner.querySelector("#mc-realign-banner-btn").onclick = openRealignCourseModal;
      } else {
        mcRealignBanner.classList.add("hidden");
        mcRealignBanner.innerHTML = "";
      }
    }
  }

  const completed = state.lessons.filter((l) => l.status === "completata").length;
  const wipCount = state.lessons.filter((l) => l.status === "in_corso").length;
  const todoCount = state.lessons.filter((l) => !l.status || l.status === "da_fare").length;
  const doubtsLessonsCount = state.lessons.filter((l) => (l.pending_doubts_count || 0) > 0).length;
  const totalDoubts = state.lessons.reduce((acc, l) => acc + (l.pending_doubts_count || 0), 0);
  const pct = total > 0 ? Math.round((completed / total) * 100) : 0;

  $("course-progress-text").textContent = `${completed} / ${total} completate`;
  $("course-progress-fill").style.width = `${pct}%`;
  if ($("course-progress-pct")) $("course-progress-pct").textContent = `${pct}%`;
  if ($("mc-kpi-progress-sub")) $("mc-kpi-progress-sub").textContent = `${completed} / ${total}`;
  if ($("mc-kpi-wip")) $("mc-kpi-wip").textContent = String(wipCount);
  if ($("mc-kpi-wip-fill")) $("mc-kpi-wip-fill").style.width = `${total > 0 ? Math.min(100, Math.round((wipCount / total) * 100) + (wipCount ? 8 : 0)) : 0}%`;
  if ($("mc-kpi-doubts")) $("mc-kpi-doubts").textContent = String(totalDoubts);
  if ($("mc-kpi-doubts-fill")) $("mc-kpi-doubts-fill").style.width = `${totalDoubts > 0 ? Math.min(100, totalDoubts * 20) : 0}%`;

  // Populate next exam KPI & rail badge from planner summary (non-blocking)
  api("/api/planner/summary").then((ps) => {
    const exams = ps?.upcoming_exams || [];
    const courseExam = exams.find((e) => e.course_id === c.id) || exams[0];
    const railBadge = $("rail-exam-badge");
    if (railBadge) {
      const first = exams[0];
      if (first && typeof first.days_left === "number") {
        railBadge.textContent = `${first.days_left}g`;
        railBadge.classList.remove("hidden");
      } else {
        railBadge.classList.add("hidden");
      }
    }
    if (state.currentCourse?.id !== c.id) return;
    if (courseExam && typeof courseExam.days_left === "number") {
      if ($("mc-kpi-exam-days")) $("mc-kpi-exam-days").textContent = `${courseExam.days_left}g`;
      if ($("mc-kpi-exam-sub")) $("mc-kpi-exam-sub").textContent = `${courseExam.title}`;
      const barPct = Math.max(10, Math.min(100, Math.round(((30 - Math.min(courseExam.days_left, 30)) / 30) * 100)));
      if ($("mc-kpi-exam-fill")) $("mc-kpi-exam-fill").style.width = `${barPct}%`;
    } else {
      if ($("mc-kpi-exam-days")) $("mc-kpi-exam-days").textContent = "—";
      if ($("mc-kpi-exam-sub")) $("mc-kpi-exam-sub").textContent = "Nessun esame";
      if ($("mc-kpi-exam-fill")) $("mc-kpi-exam-fill").style.width = "0%";
    }
  }).catch(() => {});

  // Filter pill counts
  if ($("fc-all")) $("fc-all").textContent = String(total);
  if ($("fc-wip")) $("fc-wip").textContent = String(wipCount);
  if ($("fc-todo")) $("fc-todo").textContent = String(todoCount);
  if ($("fc-done")) $("fc-done").textContent = String(completed);
  if ($("fc-doubts")) $("fc-doubts").textContent = String(doubtsLessonsCount);

  document.querySelectorAll("#course-status-filters .f-pill").forEach((b) => {
    b.classList.toggle("active", b.dataset.filter === (state.courseFilter || "all"));
  });
  document.querySelectorAll("#course-view-switch button").forEach((b) => {
    b.classList.toggle("active", b.dataset.viewMode === (state.courseViewMode || "modules"));
  });

  // Resume CTA
  const resumeWrap = $("mc-resume-wrap");
  if (resumeWrap) {
    const resumeTarget =
      state.lessons.find((l) => l.status === "in_corso") ||
      state.lessons.find((l) => !l.status || l.status === "da_fare") ||
      state.lessons[0];
    if (resumeTarget) {
      const shortTitle = resumeTarget.title.length > 28 ? resumeTarget.title.slice(0, 28) + "…" : resumeTarget.title;
      resumeWrap.innerHTML = `
        ${resumeTarget.obsidian_uri ? `<button type="button" class="btn btn-obsidian btn-sm" id="mc-resume-obs">↗ Obsidian · ${escapeHtml(resumeTarget.number_prefix || "")}</button>` : ""}
        <button type="button" class="btn btn-secondary btn-sm" id="mc-resume-teo">▶ Riprendi ${escapeHtml(resumeTarget.number_prefix || "")} · ${escapeHtml(shortTitle)}</button>
      `;
      resumeWrap.querySelector("#mc-resume-obs")?.addEventListener("click", () => openInObsidianUri(resumeTarget.obsidian_uri));
      resumeWrap.querySelector("#mc-resume-teo")?.addEventListener("click", () => openLesson(resumeTarget.id));
    } else {
      resumeWrap.innerHTML = "";
    }
  }

  // Apply search & filter
  const q = (state.courseSearch || "").trim().toLowerCase();
  const filter = state.courseFilter || "all";
  const indexById = new Map(state.lessons.map((l, i) => [l.id, i]));
  const filtered = state.lessons.filter((l) => {
    if (filter === "in_corso" && l.status !== "in_corso") return false;
    if (filter === "da_fare" && l.status && l.status !== "da_fare") return false;
    if (filter === "completata" && l.status !== "completata") return false;
    if (filter === "doubts" && !(l.pending_doubts_count > 0)) return false;
    if (q) {
      const hay = `${l.number_prefix || ""} ${l.title || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const tl = $("lessons-timeline");
  tl.innerHTML = "";
  const mode = state.courseViewMode || "modules";
  tl.className = `lessons-timeline mode-${mode}`;

  if (total === 0) {
    tl.innerHTML =
      '<div class="card muted">Nessuna lezione presente. Aggiungine una o proponi la scaletta da un PDF/nota.</div>';
    return;
  }
  if (filtered.length === 0) {
    const emptyCard = document.createElement("div");
    emptyCard.className = "card mc-empty-filter";
    emptyCard.innerHTML = `
      <span class="muted small">Nessuna lezione corrisponde ai filtri attivi.</span>
      <button type="button" class="btn btn-secondary btn-xs" id="mc-reset-filters-btn">Reimposta filtri</button>
    `;
    emptyCard.querySelector("#mc-reset-filters-btn").onclick = () => {
      state.courseSearch = "";
      state.courseFilter = "all";
      if ($("course-lesson-search")) $("course-lesson-search").value = "";
      renderCourseHome();
    };
    tl.appendChild(emptyCard);
    return;
  }

  if (mode === "modules" && !q && filter === "all") {
    const prefs = _loadModuleOpenPrefs(c.id);
    const modules = groupLessonsIntoModules(filtered);
    let defaultOpenAssigned = false;
    for (const mod of modules) {
      const modDone = mod.lessons.filter((l) => l.status === "completata").length;
      const modWip = mod.lessons.filter((l) => l.status === "in_corso").length;
      const modPct = mod.lessons.length > 0 ? Math.round((modDone / mod.lessons.length) * 100) : 0;

      let isOpen = prefs[mod.id];
      if (typeof isOpen !== "boolean") {
        if (!defaultOpenAssigned && (modWip > 0 || modDone < mod.lessons.length)) {
          isOpen = true;
          defaultOpenAssigned = true;
        } else {
          isOpen = modules.length === 1;
        }
      }

      const modEl = document.createElement("div");
      modEl.className = "mc-module" + (isOpen ? "" : " collapsed");
      modEl.innerHTML = `
        <button type="button" class="mc-mod-head">
          <div class="mc-mod-title">
            <span class="mc-mod-chev">${isOpen ? "▾" : "▸"}</span>
            <span class="mc-mod-tag">${escapeHtml(mod.tag)}</span>
            <span>${escapeHtml(mod.label)}</span>
          </div>
          <div class="mc-mod-meta">
            <span>${modDone} / ${mod.lessons.length}${modWip ? ` · ${modWip} in corso` : ""}</span>
            <div class="mc-mod-mini"><div style="width:${modPct}%;background:${modPct === 100 ? "var(--success)" : "var(--accent)"}"></div></div>
          </div>
        </button>
        <div class="mc-mod-body"></div>
      `;
      const bodyEl = modEl.querySelector(".mc-mod-body");
      for (const l of mod.lessons) {
        bodyEl.appendChild(_createCompactLessonRow(l, indexById.get(l.id) ?? 0, total));
      }
      modEl.querySelector(".mc-mod-head").onclick = () => {
        const nextOpen = modEl.classList.contains("collapsed");
        modEl.classList.toggle("collapsed", !nextOpen);
        modEl.querySelector(".mc-mod-chev").textContent = nextOpen ? "▾" : "▸";
        const curPrefs = _loadModuleOpenPrefs(c.id);
        curPrefs[mod.id] = nextOpen;
        _saveModuleOpenPrefs(c.id, curPrefs);
      };
      tl.appendChild(modEl);
    }
    return;
  }

  if (mode === "compact" || (mode === "modules" && (q || filter !== "all"))) {
    const box = document.createElement("div");
    box.className = "mc-module";
    const bodyEl = document.createElement("div");
    bodyEl.className = "mc-mod-body";
    for (const l of filtered) {
      bodyEl.appendChild(_createCompactLessonRow(l, indexById.get(l.id) ?? 0, total));
    }
    box.appendChild(bodyEl);
    tl.appendChild(box);
    return;
  }

  // Classic orbital timeline mode
  filtered.forEach((l) => {
    const idx = indexById.get(l.id) ?? 0;
    const statusLabel =
      l.status === "completata" ? "Completata" : l.status === "in_corso" ? "In corso" : "Da fare";
    const statusCls =
      l.status === "completata" ? "badge-success" : l.status === "in_corso" ? "badge-accent" : "badge-muted";
    const quizBadge = l.best_quiz
      ? `<span class="badge badge-success">Quiz: ${l.best_quiz.score}/${l.best_quiz.total}</span>`
      : "";
    const doubtBadge =
      l.pending_doubts_count > 0
        ? `<span class="badge badge-warning">${l.pending_doubts_count} dubbi da integrare</span>`
        : "";
    const obsBadge = l.obsidian_missing
      ? `<span class="badge badge-danger" title="File Obsidian non trovato: ${escapeHtml(l.obsidian_rel_path || "")}">File mancante</span>`
      : l.obsidian_rel_path
      ? `<span class="badge badge-muted" title="${escapeHtml(l.obsidian_rel_path)}">Obsidian collegata</span>`
      : "";

    const card = document.createElement("div");
    card.className = `lesson-card status-${l.status || "da_fare"}`;
    card.innerHTML = `
      <div class="lesson-card-left">
        <div class="lesson-num">${escapeHtml(l.number_prefix || String(idx + 1).padStart(3, "0"))}</div>
        <div>
          <div class="lesson-card-title">${escapeHtml(l.title)}</div>
          <div class="lesson-card-badges">
            <span class="badge ${statusCls}">${statusLabel}</span>
            ${obsBadge}
            <span class="badge badge-muted">${l.sources_count} fonti</span>
            ${quizBadge}
            ${doubtBadge}
          </div>
        </div>
      </div>
      <div class="lesson-card-actions">
        ${l.obsidian_uri ? '<button class="btn btn-obsidian btn-sm btn-obs-lesson">↗ Obsidian</button>' : ""}
        <select class="input input-sm lesson-card-status-select status-${escapeHtml(l.status || "da_fare")}" title="Cambia stato">
          <option value="da_fare" ${l.status === "da_fare" || !l.status ? "selected" : ""}>Da fare</option>
          <option value="in_corso" ${l.status === "in_corso" ? "selected" : ""}>In corso</option>
          <option value="completata" ${l.status === "completata" ? "selected" : ""}>Completata</option>
        </select>
        <button class="btn btn-ghost btn-sm btn-move-up" title="Sposta su" ${idx === 0 ? "disabled" : ""}>↑</button>
        <button class="btn btn-ghost btn-sm btn-move-down" title="Sposta giù" ${idx === total - 1 ? "disabled" : ""}>↓</button>
        <button class="btn btn-primary btn-sm btn-open-lesson">Apri</button>
      </div>
    `;
    card.querySelector(".lesson-card-left").onclick = () => openLesson(l.id);
    card.querySelector(".btn-open-lesson").onclick = () => openLesson(l.id);
    card.querySelector(".btn-obs-lesson")?.addEventListener("click", (e) => {
      e.stopPropagation();
      openInObsidianUri(l.obsidian_uri);
    });
    card.querySelector(".btn-move-up").onclick = () => moveLesson(idx, -1);
    card.querySelector(".btn-move-down").onclick = () => moveLesson(idx, 1);
    const cardStatusSel = card.querySelector(".lesson-card-status-select");
    cardStatusSel.onclick = (e) => e.stopPropagation();
    cardStatusSel.onchange = (e) => updateLessonStatus(l.id, e.target.value);
    tl.appendChild(card);
  });
}

async function moveLesson(index, delta) {
  const target = index + delta;
  if (target < 0 || target >= state.lessons.length) return;
  const arr = [...state.lessons];
  const [item] = arr.splice(index, 1);
  arr.splice(target, 0, item);
  try {
    await api(`/api/courses/${state.currentCourse.id}/reorder`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lesson_ids: arr.map((x) => x.id) }),
    });
    await selectCourse(state.currentCourse.id);
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderCourseSequentialQueueBanner() {
  const banner = $("course-seq-queue-banner");
  const courseId = state.currentCourse?.id;
  if (!banner) return;
  const q = courseId ? state.sequentialQueues.get(courseId) : null;
  if (!q) {
    banner.className = "status-banner hidden";
    banner.innerHTML = "";
    return;
  }

  if (q.running) {
    const elapsed = formatElapsedIt((Date.now() - q.startedAt) / 1000);
    const cur = q.currentLesson;
    const curTitle = cur ? `${cur.number_prefix || String(cur.position || "").padStart(3, "0")} ${cur.title}` : "";
    const meta = [q.phaseLabel, q.metaDetail, `${q.completedCount}/${q.total} ok`];
    if (q.failedCount > 0) meta.push(`${q.failedCount} errori`);
    meta.push(elapsed);
    banner.className = "status-banner quiz-ask-status";
    banner.innerHTML = `
      <div class="seq-queue-banner-inner">
        <div class="seq-queue-banner-left">
          <span class="spinner"></span>
          <span><strong>Coda sequenziale (${q.currentIndex + 1}/${q.total}):</strong> ${escapeHtml(curTitle)}</span>
          <span class="progress-meta">${escapeHtml(meta.filter(Boolean).join(" · "))}</span>
        </div>
        <button id="btn-stop-seq-queue" type="button" class="btn btn-ghost btn-xs">Interrompi coda</button>
      </div>
    `;
    const stopBtn = $("btn-stop-seq-queue");
    if (stopBtn) {
      stopBtn.onclick = () => {
        cancelJob(`seq-queue:${courseId}`);
        toast("Interruzione coda sequenziale richiesta");
      };
    }
    return;
  }

  const totalElapsed = formatElapsedIt((q.finishedAt - q.startedAt) / 1000);
  const tokLabel = q.totalTokens > 0 ? ` · ${formatCompactCount(q.totalTokens)} token` : "";
  const errLabel = q.failedCount > 0 ? `, ${q.failedCount} error${q.failedCount === 1 ? "e" : "i"}` : "";
  const statusPrefix = q.aborted ? "Coda interrotta" : "Coda sequenziale completata";
  banner.className = q.failedCount > 0 ? "status-banner quiz-ask-status error" : "status-banner";
  banner.innerHTML = `
    <div class="seq-queue-banner-inner">
      <span>${escapeHtml(`${statusPrefix}: ${q.completedCount}/${q.total} riuscite${errLabel} · ${totalElapsed}${tokLabel}`)}</span>
      <button id="btn-dismiss-seq-queue" type="button" class="btn btn-ghost btn-xs" title="Chiudi riepilogo">✕</button>
    </div>
  `;
  const dismissBtn = $("btn-dismiss-seq-queue");
  if (dismissBtn) {
    dismissBtn.onclick = () => {
      state.sequentialQueues.delete(courseId);
      renderCourseSequentialQueueBanner();
    };
  }
}

function openSequentialQueueModal() {
  if (!state.currentCourse) return;
  const courseId = state.currentCourse.id;
  const courseName = state.currentCourse.name;
  const lessons = [...(state.lessons || [])].sort(
    (a, b) => (a.position ?? 0) - (b.position ?? 0) || String(a.number_prefix || "").localeCompare(String(b.number_prefix || ""))
  );
  if (lessons.length === 0) {
    return toast("Nessuna lezione disponibile in questo corso", "err");
  }
  const jobKey = `seq-queue:${courseId}`;
  if (state.activeJobs.has(jobKey)) {
    return toast("È già attiva una coda sequenziale per questo corso");
  }

  const defaultModel = getSavedModel("theory_model");
  const defaultExp = getSavedExpansion();
  const modelOpts = state.models
    .map((m) => `<option value="${escapeHtml(m.id)}" ${m.id === defaultModel ? "selected" : ""}>${escapeHtml(m.label)}</option>`)
    .join("");

  const lessonLabel = (l, idx) => {
    const pref = l.number_prefix || String(l.position || idx + 1).padStart(3, "0");
    return `${pref} ${l.title}`;
  };
  const rangeOpts = lessons
    .map((l, idx) => `<option value="${idx}">${escapeHtml(lessonLabel(l, idx))}</option>`)
    .join("");

  const rowsHtml = lessons
    .map((l, idx) => {
      const pref = l.number_prefix || String(l.position || idx + 1).padStart(3, "0");
      const statusText = l.status === "completata" ? "Completata" : l.status === "in_corso" ? "In corso" : "Da fare";
      const statusCls = l.status === "completata" ? "badge-success" : l.status === "in_corso" ? "badge-accent" : "badge-muted";
      const contentBadge = l.has_content
        ? '<span class="badge badge-muted">Con bozza</span>'
        : '<span class="badge badge-warning">Vuota</span>';
      return `
        <div class="notation-lesson-opt">
          <label>
            <input type="checkbox" class="seq-lesson-cb" value="${escapeHtml(l.id)}" data-idx="${idx}" data-status="${escapeHtml(l.status || "da_fare")}" data-has-content="${l.has_content ? "1" : "0"}" />
            <span class="title"><strong>${escapeHtml(pref)}</strong> ${escapeHtml(l.title)}</span>
          </label>
          <span class="row-gap">${contentBadge}<span class="badge ${statusCls}">${statusText}</span></span>
        </div>
      `;
    })
    .join("");

  openModal(
    `Coda sequenziale — ${courseName}`,
    `
    <p class="muted small" style="margin-top:0">
      Elabora le lezioni selezionate una dopo l'altra in ordine cronologico: ogni lezione riceve lo scheletro aggiornato della precedente e la notazione consolidata senza conflitti.
    </p>

    <div class="notation-lessons-picker">
      <div class="row-between">
        <strong>Seleziona lezioni da elaborare</strong>
        <span id="seq-selected-summary" class="small muted">0 selezionate</span>
      </div>
      <div class="seq-queue-range-row">
        <select id="seq-range-from" class="input input-sm" title="Lezione iniziale">${rangeOpts}</select>
        <span class="small muted">→</span>
        <select id="seq-range-to" class="input input-sm" title="Lezione finale">${rangeOpts}</select>
        <button id="seq-pick-range" type="button" class="btn btn-secondary btn-xs">Seleziona intervallo</button>
      </div>
      <div class="notation-picker-actions">
        <button id="seq-pick-dafare" type="button" class="btn btn-secondary btn-xs">Solo da fare</button>
        <button id="seq-pick-incorso" type="button" class="btn btn-secondary btn-xs">Solo in corso</button>
        <button id="seq-pick-draft" type="button" class="btn btn-secondary btn-xs">Con bozza</button>
        <button id="seq-pick-all" type="button" class="btn btn-secondary btn-xs">Tutte (${lessons.length})</button>
        <button id="seq-pick-none" type="button" class="btn btn-ghost btn-xs">Nessuna</button>
      </div>
      <div class="notation-lessons-list" style="max-height:220px;">${rowsHtml}</div>
    </div>

    <div class="seq-queue-controls">
      <div>
        <label class="small muted" for="seq-model-select">Modello</label>
        <select id="seq-model-select" class="input input-sm input-full">${modelOpts}</select>
      </div>
      <div>
        <label class="small muted" for="seq-mode-select">Modalità</label>
        <select id="seq-mode-select" class="input input-sm input-full">
          <option value="auto" selected>Automatica (migliora se ha contenuto, altrimenti genera)</option>
          <option value="improve">Migliora nota esistente</option>
          <option value="generate">Genera / Rigenera completa</option>
        </select>
      </div>
      <div>
        <label class="small muted" for="seq-expansion-select">Espansione</label>
        <select id="seq-expansion-select" class="input input-sm input-full">
          <option value="fedele" ${defaultExp === "fedele" ? "selected" : ""}>Fedele</option>
          <option value="bilanciato" ${defaultExp === "bilanciato" ? "selected" : ""}>Bilanciata</option>
          <option value="esteso" ${defaultExp === "esteso" ? "selected" : ""}>Estesa</option>
        </select>
      </div>
    </div>

    <div style="margin-top:10px;">
      <input id="seq-instructions-input" type="text" class="input input-full" placeholder="Istruzioni opzionali comuni per tutte le lezioni della coda" />
    </div>

    <div class="notation-footer" style="margin-top:14px;">
      <label class="checkbox-label">
        <input id="seq-continue-on-error" type="checkbox" checked />
        Continua con le lezioni successive in caso di errore
      </label>
      <div class="row-gap">
        <button id="seq-cancel-btn" type="button" class="btn btn-secondary">Annulla</button>
        <button id="seq-start-btn" type="button" class="btn btn-primary" disabled>Avvia coda sequenziale (0)</button>
      </div>
    </div>
    `,
    { wide: true }
  );

  $("seq-range-from").selectedIndex = 0;
  $("seq-range-to").selectedIndex = Math.max(0, lessons.length - 1);

  const getCheckedLessons = () => {
    const selectedIds = new Set(
      Array.from(document.querySelectorAll(".seq-lesson-cb:checked")).map((cb) => cb.value)
    );
    return lessons.filter((l) => selectedIds.has(l.id));
  };

  const refreshSeqSelection = () => {
    const count = document.querySelectorAll(".seq-lesson-cb:checked").length;
    if ($("seq-selected-summary")) {
      $("seq-selected-summary").textContent = `${count} selezionat${count === 1 ? "a" : "e"}`;
    }
    const startBtn = $("seq-start-btn");
    if (startBtn) {
      startBtn.disabled = count === 0;
      startBtn.textContent = `Avvia coda sequenziale (${count})`;
    }
  };

  document.querySelectorAll(".seq-lesson-cb").forEach((cb) => {
    cb.onchange = refreshSeqSelection;
  });

  $("seq-pick-range").onclick = () => {
    const a = Number($("seq-range-from").value);
    const b = Number($("seq-range-to").value);
    const lo = Math.min(a, b);
    const hi = Math.max(a, b);
    document.querySelectorAll(".seq-lesson-cb").forEach((cb) => {
      const idx = Number(cb.dataset.idx);
      cb.checked = idx >= lo && idx <= hi;
    });
    refreshSeqSelection();
  };
  $("seq-pick-dafare").onclick = () => {
    document.querySelectorAll(".seq-lesson-cb").forEach((cb) => {
      cb.checked = cb.dataset.status === "da_fare";
    });
    refreshSeqSelection();
  };
  $("seq-pick-incorso").onclick = () => {
    document.querySelectorAll(".seq-lesson-cb").forEach((cb) => {
      cb.checked = cb.dataset.status === "in_corso";
    });
    refreshSeqSelection();
  };
  $("seq-pick-draft").onclick = () => {
    document.querySelectorAll(".seq-lesson-cb").forEach((cb) => {
      cb.checked = cb.dataset.hasContent === "1";
    });
    refreshSeqSelection();
  };
  $("seq-pick-all").onclick = () => {
    document.querySelectorAll(".seq-lesson-cb").forEach((cb) => {
      cb.checked = true;
    });
    refreshSeqSelection();
  };
  $("seq-pick-none").onclick = () => {
    document.querySelectorAll(".seq-lesson-cb").forEach((cb) => {
      cb.checked = false;
    });
    refreshSeqSelection();
  };

  $("seq-cancel-btn").onclick = closeModal;
  $("seq-start-btn").onclick = () => {
    const picked = getCheckedLessons();
    if (picked.length === 0) return;
    const cfg = {
      courseId,
      courseName,
      lessons: picked,
      model: $("seq-model-select").value,
      mode: $("seq-mode-select").value,
      expansion_level: $("seq-expansion-select").value,
      instructions: $("seq-instructions-input").value,
      continueOnError: Boolean($("seq-continue-on-error").checked),
    };
    closeModal();
    runSequentialQueue(cfg);
  };
}

async function runSequentialQueue(cfg) {
  const jobKey = `seq-queue:${cfg.courseId}`;
  if (state.activeJobs.has(jobKey)) {
    return toast("È già attiva una coda sequenziale per questo corso");
  }

  const queueState = {
    courseId: cfg.courseId,
    running: true,
    aborted: false,
    startedAt: Date.now(),
    finishedAt: 0,
    total: cfg.lessons.length,
    currentIndex: 0,
    currentLesson: cfg.lessons[0] || null,
    phaseLabel: "Avvio",
    metaDetail: "",
    completedCount: 0,
    failedCount: 0,
    totalTokens: 0,
    failures: [],
  };
  state.sequentialQueues.set(cfg.courseId, queueState);

  const updateQueueProgressUi = () => {
    const cur = queueState.currentLesson;
    const pref = cur ? cur.number_prefix || String(cur.position || "").padStart(3, "0") : "";
    const detail = [`${queueState.currentIndex + 1}/${queueState.total} (${pref})`, queueState.phaseLabel, queueState.metaDetail]
      .filter(Boolean)
      .join(" · ");
    setJobProgress(jobKey, { detail });
    if (state.currentCourse?.id === cfg.courseId) {
      renderCourseSequentialQueueBanner();
    }
  };

  const controller = startJob(jobKey, `Coda: ${cfg.courseName.slice(0, 24)} (${cfg.lessons.length})`, {
    onTick: updateQueueProgressUi,
  });
  updateQueueProgressUi();
  toast(`Coda sequenziale avviata (${cfg.lessons.length} lezioni)`);

  try {
    for (let idx = 0; idx < cfg.lessons.length; idx++) {
      if (controller.signal.aborted) {
        queueState.aborted = true;
        break;
      }
      const l = cfg.lessons[idx];
      queueState.currentIndex = idx;
      queueState.currentLesson = l;
      queueState.phaseLabel = "Avvio";
      queueState.metaDetail = "";
      updateQueueProgressUi();

      if (state.activeJobs.has(`theory:${l.id}`)) {
        queueState.failedCount += 1;
        queueState.failures.push({ lesson: l, error: "Generazione già in corso" });
        toast(`Saltata ${l.title}: generazione già in corso`, "err");
        if (!cfg.continueOnError) break;
        continue;
      }

      const effectiveMode = cfg.mode === "auto" ? (l.has_content ? "improve" : "generate") : cfg.mode;
      let accLen = 0;
      let gotDelta = false;
      let thinkingTokens = 0;
      let lastUiAt = 0;

      try {
        await streamSSE(
          `/api/lessons/${l.id}/generate`,
          {
            model: cfg.model,
            mode: effectiveMode,
            instructions: cfg.instructions,
            expansion_level: cfg.expansion_level,
          },
          {
            signal: controller.signal,
            onEvent(ev) {
              if (ev.type === "status") {
                const msg = String(ev.message || "");
                queueState.phaseLabel = gotDelta || msg.toLowerCase().includes("svg") ? "Riparazione SVG" : "Avvio";
                updateQueueProgressUi();
              } else if (ev.type === "progress") {
                if (Number(ev.thinking_tokens) > 0) {
                  thinkingTokens = Number(ev.thinking_tokens);
                }
                if (!gotDelta) {
                  queueState.phaseLabel =
                    ev.phase === "course_queued"
                      ? ev.queue_position
                        ? `In coda corso (#${ev.queue_position})`
                        : "In coda corso"
                      : ev.phase === "queued"
                      ? "In coda"
                      : ev.phase === "thinking"
                      ? "Ragionamento"
                      : "Elaborazione";
                  queueState.metaDetail = thinkingTokens > 0 ? `${formatCompactCount(thinkingTokens)} tok` : "";
                  updateQueueProgressUi();
                }
              } else if (ev.type === "delta") {
                const firstDelta = !gotDelta;
                gotDelta = true;
                accLen += (ev.text || "").length;
                queueState.phaseLabel = "Scrittura";
                queueState.metaDetail = `${formatCompactCount(accLen)} car.`;
                const now = performance.now();
                if (firstDelta || now - lastUiAt >= 300) {
                  lastUiAt = now;
                  updateQueueProgressUi();
                }
              } else if (ev.type === "error") {
                throw new Error(ev.message);
              } else if (ev.type === "done") {
                queueState.completedCount += 1;
                const usedTok = Number(ev.usage?.total_tokens || 0);
                if (usedTok > 0) queueState.totalTokens += usedTok;

                if (ev.lesson) {
                  const cached = state.lessonsByCourseCache.get(cfg.courseId);
                  if (Array.isArray(cached)) {
                    const pos = cached.findIndex((x) => x.id === l.id);
                    if (pos !== -1) cached[pos] = ev.lesson;
                  }
                  if (state.currentCourse?.id === cfg.courseId && Array.isArray(state.lessons)) {
                    const pos = state.lessons.findIndex((x) => x.id === l.id);
                    if (pos !== -1) state.lessons[pos] = ev.lesson;
                    if ($("view-course")?.classList.contains("active")) {
                      renderCourseHome();
                    }
                  }
                  if (isCurrentLesson(l.id)) {
                    state.currentLessonDetail.lesson = ev.lesson;
                    state.currentLessonDetail.missing_attachments = Array.isArray(ev.missing_attachments)
                      ? ev.missing_attachments
                      : [];
                    renderLessonWorkspace();
                  }
                }
                if (ev.notation_update?.updated && state.currentCourse?.id === cfg.courseId && ev.notation_update.notation_md) {
                  state.currentCourse.notation_md = ev.notation_update.notation_md;
                  state.currentCourse.notation_updated_at = ev.notation_update.notation_updated_at || "";
                }
              }
            },
          }
        );
      } catch (err) {
        if (err.name === "AbortError" || controller.signal.aborted) {
          queueState.aborted = true;
          break;
        }
        queueState.failedCount += 1;
        queueState.failures.push({ lesson: l, error: err.message });
        toast(`Errore su "${l.title}": ${err.message}`, "err");
        if (!cfg.continueOnError) break;
      }
    }
  } finally {
    queueState.running = false;
    queueState.finishedAt = Date.now();
    endJob(jobKey);
    if (state.currentCourse?.id === cfg.courseId) {
      renderCourseSequentialQueueBanner();
    }
    if (typeof refreshUsage === "function") {
      refreshUsage();
    }
    const label = queueState.aborted ? "Coda sequenziale interrotta" : "Coda sequenziale completata";
    const kind = queueState.failedCount > 0 ? "err" : "ok";
    toast(
      `${label}: ${queueState.completedCount}/${queueState.total} riuscite` +
        (queueState.failedCount > 0 ? `, ${queueState.failedCount} errori` : ""),
      kind
    );
  }
}

async function openRealignCourseModal() {
  const course = state.currentCourse;
  if (!course) return;
  let removeMissingOpt = true;

  const renderPreviewModal = async () => {
    let preview;
    try {
      preview = await api(`/api/courses/${course.id}/realign`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dry_run: true,
          remove_missing: removeMissingOpt,
          rename_obsidian: true,
        }),
      });
    } catch (err) {
      toast(err.message, "err");
      return;
    }

    const missing = preview.missing_lessons || [];
    const renumbers = preview.renumbers || [];
    const skipped = preview.skipped_renames || [];
    const linkFiles = preview.updated_link_files || [];
    const linksTotal = Number(preview.updated_links_total || 0);
    const willApplySomething =
      (removeMissingOpt && missing.length > 0) || renumbers.length > 0;

    const missingHtml =
      missing.length > 0
        ? `
      <div class="realign-missing-box">
        <div class="small" style="font-weight:600">
          ${missing.length} ${missing.length === 1 ? "lezione ha" : "lezioni hanno"} il file mancante su Obsidian:
        </div>
        <ul class="realign-missing-list">
          ${missing
            .map(
              (m) =>
                `<li><code>${escapeHtml(m.number_prefix || String(m.position || "").padStart(3, "0"))}</code> ${escapeHtml(m.title)} <span class="muted">(${escapeHtml(m.obsidian_rel_path)})</span></li>`
            )
            .join("")}
        </ul>
        <label class="checkbox-label">
          <input id="realign-remove-missing" type="checkbox" ${removeMissingOpt ? "checked" : ""} />
          <span>Rimuovi da Teo ${missing.length === 1 ? "questa lezione orfana" : `queste ${missing.length} lezioni orfane`} prima di rinumerare</span>
        </label>
      </div>`
        : "";

    const renumbersHtml =
      renumbers.length > 0
        ? `
      <div class="small" style="font-weight:600;margin-top:6px">
        Rinumerazione prevista (${renumbers.length} ${renumbers.length === 1 ? "lezione" : "lezioni"}):
      </div>
      <div class="realign-preview-list">
        ${renumbers
          .map((r) => {
            const oldNum = r.old_prefix || String(r.old_position || "").padStart(3, "0");
            const scope = r.will_rename_file ? "Teo + Obsidian" : "Solo Teo";
            return `
              <div class="realign-row">
                <span class="realign-nums">${escapeHtml(oldNum)} <span class="realign-arrow">→</span> ${escapeHtml(r.new_prefix)}</span>
                <span class="realign-title" title="${escapeHtml(r.title)}">${escapeHtml(r.title)}</span>
                <span class="realign-scope">${scope}</span>
              </div>`;
          })
          .join("")}
      </div>`
        : !willApplySomething
        ? `<div class="muted small" style="margin:8px 0 12px">Lezioni già allineate e numerate in sequenza (001…${String(state.lessons.length).padStart(3, "0")}).</div>`
        : "";

    const linksHtml =
      linksTotal > 0
        ? `<div class="small muted" style="margin-bottom:8px">Verranno aggiornati automaticamente <strong>${linksTotal}</strong> wikilink in <strong>${linkFiles.length}</strong> ${linkFiles.length === 1 ? "nota" : "note"} del vault + <code>_Indice.md</code>.</div>`
        : (preview.renamed_files_count > 0 || (removeMissingOpt && missing.length > 0)) && course.obsidian_folder
        ? `<div class="small muted" style="margin-bottom:8px">Verrà aggiornato automaticamente anche <code>_Indice.md</code> della cartella corso.</div>`
        : "";

    const skippedHtml =
      skipped.length > 0
        ? `<div class="danger-box small" style="margin-bottom:10px">Alcuni file Obsidian non verranno rinominati per evitare conflitti di nome: ${skipped.map((s) => escapeHtml(s.target_rel_path)).join(", ")}</div>`
        : "";

    openModal(
      `Rinumera / Riallinea — ${course.name}`,
      `
      <p class="small muted" style="margin:0 0 10px">
        Riallinea numeri e posizioni da <code>001</code> secondo l'ordine attuale in Teo, rinominando i file <code>.md</code> su Obsidian e aggiornando i <code>[[wikilink]]</code>.
      </p>
      ${missingHtml}
      ${renumbersHtml}
      ${linksHtml}
      ${skippedHtml}
      <div class="row-gap" style="justify-content:flex-end;margin-top:10px">
        <button id="realign-cancel-btn" class="btn btn-secondary">Chiudi</button>
        <button id="realign-apply-btn" class="btn btn-primary" ${willApplySomething ? "" : "disabled"}>Applica rinumerazione</button>
      </div>
      `
    );

    const rmChk = $("realign-remove-missing");
    if (rmChk) {
      rmChk.onchange = async () => {
        removeMissingOpt = rmChk.checked;
        await renderPreviewModal();
      };
    }

    $("realign-cancel-btn").onclick = closeModal;
    const applyBtn = $("realign-apply-btn");
    applyBtn.onclick = async () => {
      if (!willApplySomething) return;
      setButtonLoading(applyBtn, true, "Riallineamento...");
      try {
        const res = await api(`/api/courses/${course.id}/realign`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            dry_run: false,
            remove_missing: removeMissingOpt,
            rename_obsidian: true,
          }),
        });
        closeModal();
        await loadCoursesAndSelect(course.id);
        const parts = [];
        if (res.removed_missing_count > 0) parts.push(`${res.removed_missing_count} orfane rimosse`);
        if (res.renumbered_count > 0) parts.push(`${res.renumbered_count} lezioni rinumerate`);
        if (res.updated_links_total > 0) parts.push(`${res.updated_links_total} wikilink aggiornati`);
        toast(parts.length > 0 ? `Riallineamento completato: ${parts.join(", ")}` : "Nessuna modifica necessaria");
      } catch (err) {
        toast(err.message, "err");
        setButtonLoading(applyBtn, false);
      }
    };
  };

  await renderPreviewModal();
}

function openDeleteLessonModal(lesson) {
  if (!lesson) return;
  const hasObsidianFile = Boolean(lesson.obsidian_rel_path && !lesson.obsidian_missing);
  const pref = lesson.number_prefix || String(lesson.position || "").padStart(3, "0");

  openModal(
    "Conferma eliminazione lezione",
    `
    <div class="danger-box">
      <strong>Stai per eliminare la lezione "${escapeHtml(pref)} ${escapeHtml(lesson.title)}" da Teo.</strong>
      <p class="small" style="margin:6px 0 0;">
        Verranno rimossi da Teo la lezione, le fonti collegate, la chat tutor, i punti critici e i quiz associati.
      </p>
    </div>
    ${
      hasObsidianFile
        ? `
      <label class="checkbox-label" style="margin:12px 0 6px;">
        <input id="del-lesson-trash-obs" type="checkbox" checked />
        <span>Sposta anche il file <code>.md</code> nel cestino Obsidian (<code>.trash</code>)</span>
      </label>
      <div class="small muted" style="margin:0 0 10px 24px"><code>${escapeHtml(lesson.obsidian_rel_path)}</code></div>`
        : lesson.obsidian_missing
        ? `<div class="small muted" style="margin:10px 0">Il file Obsidian collegato (<code>${escapeHtml(lesson.obsidian_rel_path)}</code>) risulta già mancante dal vault.</div>`
        : ""
    }
    <label class="checkbox-label" style="margin:8px 0;">
      <input id="del-lesson-renumber" type="checkbox" checked />
      <span>Rinumera automaticamente le lezioni successive (Teo + Obsidian + wikilink)</span>
    </label>
    <div id="del-lesson-renumber-hint" class="small muted hidden" style="margin:4px 0 10px 24px">
      Il file <code>.md</code> resterà nel vault; verranno aggiornati solo posizioni e prefissi dentro Teo.
    </div>
    <div class="row-gap" style="justify-content:flex-end;margin-top:12px">
      <button id="del-lesson-cancel" class="btn btn-secondary">Annulla</button>
      <button id="del-lesson-confirm" class="btn btn-danger">Elimina lezione</button>
    </div>
    `
  );

  const trashChk = $("del-lesson-trash-obs");
  const renumChk = $("del-lesson-renumber");
  const hintEl = $("del-lesson-renumber-hint");
  const syncHint = () => {
    if (!hintEl) return;
    const onlyDb = Boolean(trashChk && !trashChk.checked && renumChk && renumChk.checked);
    hintEl.classList.toggle("hidden", !onlyDb);
  };
  if (trashChk) trashChk.onchange = syncHint;
  if (renumChk) renumChk.onchange = syncHint;
  syncHint();

  const cancelBtn = $("del-lesson-cancel");
  const confirmBtn = $("del-lesson-confirm");
  cancelBtn.focus();
  cancelBtn.onclick = closeModal;
  confirmBtn.onclick = async () => {
    const deleteObs = Boolean(trashChk && trashChk.checked);
    const renum = Boolean(renumChk && renumChk.checked);
    setButtonLoading(confirmBtn, true, "Eliminazione...");
    try {
      const qs = new URLSearchParams({
        delete_obsidian_file: deleteObs ? "true" : "false",
        renumber: renum ? "true" : "false",
      });
      const res = await api(`/api/lessons/${lesson.id}?${qs.toString()}`, { method: "DELETE" });
      TeoTabMemory.clearLesson(state.currentCourse?.id, lesson.id);
      closeModal();
      await loadCoursesAndSelect(state.currentCourse.id);
      const notes = ["Lezione eliminata"];
      if (res.obsidian_trashed) notes.push("file spostato in .trash");
      if (res.realign?.renumbered_count > 0) {
        notes.push(`${res.realign.renumbered_count} lezioni rinumerate`);
      }
      toast(notes.join(" · "));
    } catch (err) {
      toast(err.message, "err");
      setButtonLoading(confirmBtn, false);
    }
  };
}

// ---------------------------------------------------------------------------
// Lesson Workspace
// ---------------------------------------------------------------------------

function updatePrevNextButtons() {
  const prevBtn = $("btn-prev-lesson");
  const nextBtn = $("btn-next-lesson");
  if (!prevBtn || !nextBtn) return;
  const lid = state.currentLessonDetail?.lesson?.id;
  const idx = lid ? state.lessons.findIndex((x) => x.id === lid) : -1;
  const prevLesson = idx > 0 ? state.lessons[idx - 1] : null;
  const nextLesson = idx >= 0 && idx < state.lessons.length - 1 ? state.lessons[idx + 1] : null;

  prevBtn.disabled = !prevLesson;
  prevBtn.title = prevLesson ? `Precedente: ${prevLesson.number_prefix || ""} ${prevLesson.title}`.trim() : "Nessuna lezione precedente";
  prevBtn.onclick = prevLesson ? () => openLesson(prevLesson.id, state.currentTab || "theory") : null;

  nextBtn.disabled = !nextLesson;
  nextBtn.title = nextLesson ? `Successiva: ${nextLesson.number_prefix || ""} ${nextLesson.title}`.trim() : "Nessuna lezione successiva";
  nextBtn.onclick = nextLesson ? () => openLesson(nextLesson.id, state.currentTab || "theory") : null;
}

function updateUndoTheoryButton() {
  const undoBtn = $("btn-undo-theory");
  if (!undoBtn) return;
  const lid = state.currentLessonDetail?.lesson?.id;
  const canUndo = Boolean(lid && state.lastTheoryBackup && state.lastTheoryBackup.lessonId === lid);
  undoBtn.classList.toggle("hidden", !canUndo);
}

function renderTheoryLivePreview() {
  const preview = $("theory-live-preview");
  const editor = $("theory-raw-editor");
  if (!preview || !editor) return;
  const folder = state.currentLessonDetail?.course?.obsidian_folder || "";
  preview.innerHTML = renderMarkdownWithMath(editor.value, folder);
}

function renderWikilinkBackButton() {
  const btn = $("btn-wikilink-back");
  const label = $("btn-wikilink-back-label");
  if (!btn || !label) return;
  const hist = state.wikilinkHistory || [];
  if (!hist.length) {
    btn.classList.add("hidden");
    return;
  }
  const prev = hist[hist.length - 1];
  const shortRef = prev.numberPrefix
    ? prev.numberPrefix
    : String(prev.title || "nota").slice(0, 18) + (String(prev.title || "").length > 18 ? "…" : "");
  label.textContent = `Torna a ${shortRef}`;
  const fullDesc = prev.numberPrefix ? `${prev.numberPrefix} - ${prev.title}` : prev.title || "nota precedente";
  btn.title = `Torna a ${fullDesc} (Alt+←)`;
  btn.setAttribute("aria-label", btn.title);
  btn.classList.remove("hidden");
}

function openLessonViaWikilink(targetLessonId, tab = null) {
  if (!targetLessonId) return;
  const cur = state.currentLessonDetail?.lesson;
  if (cur && cur.id && cur.id !== targetLessonId) {
    const hist = state.wikilinkHistory || [];
    const entry = {
      lessonId: cur.id,
      numberPrefix: cur.number_prefix || "",
      title: cur.title || "",
      tab: state.currentTab || "chat",
    };
    const last = hist[hist.length - 1];
    if (!last || last.lessonId !== entry.lessonId) {
      hist.push(entry);
      if (hist.length > 25) hist.shift();
    }
    state.wikilinkHistory = hist;
  }
  return openLesson(targetLessonId, tab || state.currentTab || "chat", { fromWikilink: true });
}

function goBackWikilink() {
  const hist = state.wikilinkHistory || [];
  if (!hist.length) return false;
  const prev = hist.pop();
  state.wikilinkHistory = hist;
  renderWikilinkBackButton();
  openLesson(prev.lessonId, prev.tab || state.currentTab || "chat", { fromWikilinkBack: true });
  return true;
}

window.renderWikilinkBackButton = renderWikilinkBackButton;
window.openLessonViaWikilink = openLessonViaWikilink;
window.goBackWikilink = goBackWikilink;

async function openLesson(lessonId, tab = null, opts = {}) {
  const seq = ++state.lessonLoadSeq;
  if (!opts.fromWikilink && !opts.fromWikilinkBack && !opts.preserveHistory) {
    const curId = state.currentLessonDetail?.lesson?.id;
    if (curId !== lessonId) {
      state.wikilinkHistory = [];
    }
  }
  try {
    const [detail, chatRes, quizRes] = await Promise.all([
      api(`/api/lessons/${lessonId}`),
      api(`/api/lessons/${lessonId}/chat`),
      api(`/api/lessons/${lessonId}/quizzes`),
    ]);
    if (seq !== state.lessonLoadSeq) return;
    state.currentLessonDetail = detail;
    state.obsidianFileState = detail.obsidian_file_state || null;
    state.obsidianModifiedOutsideEditor = false;
    state.chatMessages = chatRes.messages || [];
    state.doubts = detail.doubts || [];
    state.quizzes = quizRes.quizzes || [];
    state.activeQuizId = state.quizzes[0]?.id || null;
    state.activeQuizResult = null;
    state.quizQaMessages = [];

    const conflictBanner = $("lesson-obsidian-conflict-banner");
    if (conflictBanner) conflictBanner.classList.add("hidden");

    renderLessonWorkspace();
    const theoryBanner = $("theory-status-banner");
    if (theoryBanner) {
      const activeTheoryJob = state.activeJobs.get(`theory:${lessonId}`);
      if (activeTheoryJob && activeTheoryJob.statusHtml) {
        theoryBanner.className = "status-banner quiz-ask-status";
        theoryBanner.innerHTML = activeTheoryJob.statusHtml;
      } else {
        theoryBanner.className = "status-banner hidden";
        theoryBanner.textContent = "";
      }
    }
    showView("lesson");
    renderWikilinkBackButton();
    if (window.TeoCompanion?.onLessonLoaded) {
      window.TeoCompanion.onLessonLoaded(detail);
    }
    const mode = window.TeoCompanion?.getLayoutMode?.() || "companion";
    const defaultTab = mode === "companion" || mode === "sidekick" ? "chat" : "theory";
    showTab(tab || defaultTab);
    startLessonObsidianWatch(lessonId);
  } catch (err) {
    if (seq === state.lessonLoadSeq) toast(err.message, "err");
  }
}

function renderLessonStatusPills(status) {
  const active = status || "da_fare";
  document.querySelectorAll("#lesson-status-pills .status-pill").forEach((btn) => {
    const isMatch = btn.dataset.status === active;
    btn.classList.toggle("active", isMatch);
    btn.setAttribute("aria-pressed", isMatch ? "true" : "false");
  });
}

async function updateLessonStatus(lessonId, newStatus) {
  try {
    await api(`/api/lessons/${lessonId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: newStatus }),
    });
    if (state.currentLessonDetail?.lesson?.id === lessonId) {
      state.currentLessonDetail.lesson.status = newStatus;
      renderLessonStatusPills(newStatus);
    }
    const idx = state.lessons.findIndex((x) => x.id === lessonId);
    if (idx !== -1) {
      state.lessons[idx].status = newStatus;
    }
    if (state.currentCourse) {
      const courseSummary = state.courses.find((c) => c.id === state.currentCourse.id);
      if (courseSummary) {
        courseSummary.completed_lessons = state.lessons.filter((x) => x.status === "completata").length;
      }
      renderCourseHome();
    }
    renderCoursesSidebar();
    toast("Stato aggiornato");
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderMissingAttachmentsBanner() {
  const banner = $("theory-missing-attachments-banner");
  if (!banner) return;
  const detail = state.currentLessonDetail;
  const missing = Array.isArray(detail?.missing_attachments) ? detail.missing_attachments : [];
  if (!detail || missing.length === 0) {
    banner.classList.add("hidden");
    banner.innerHTML = "";
    return;
  }

  const lid = detail.lesson.id;
  const hasMissingSvg = missing.some((name) => name.toLowerCase().endsWith(".svg"));
  const filesHtml = missing.map((name) => `<code>${escapeHtml(name)}</code>`).join(", ");
  banner.classList.remove("hidden");
  banner.innerHTML = `
    <span><strong>Allegati mancanti nel vault:</strong> ${filesHtml}</span>
    ${hasMissingSvg ? '<button id="btn-repair-svgs" class="btn btn-primary btn-sm">Genera SVG mancanti</button>' : ""}
  `;

  const repairBtn = $("btn-repair-svgs");
  if (repairBtn) {
    const jobKey = `repair-svgs:${lid}`;
    setButtonLoading(repairBtn, state.activeJobs.has(jobKey), "Generazione SVG...");
    repairBtn.onclick = async () => {
      if (state.activeJobs.has(jobKey)) {
        toast("Generazione SVG già in corso per questa lezione.", "err");
        return;
      }
      const model = $("theory-model-select")?.value || state.settings?.theory_model || "";
      const controller = startJob(jobKey, `SVG: ${detail.lesson.title.slice(0, 24)}`);
      setButtonLoading(repairBtn, true, "Generazione SVG...");
      try {
        const res = await api(`/api/lessons/${lid}/repair-svgs`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ model }),
          signal: controller.signal,
        });
        const savedCount = Array.isArray(res.saved) ? res.saved.length : 0;
        const stillMissing = Array.isArray(res.missing_attachments) ? res.missing_attachments : [];
        if (isCurrentLesson(lid)) {
          await openLesson(lid, "theory");
        }
        if (savedCount > 0 && stillMissing.length === 0) {
          toast(`Creati ${savedCount} file SVG in Allegati!`);
        } else if (savedCount > 0) {
          toast(`Creati ${savedCount} SVG, ne mancano ancora ${stillMissing.length}.`, "err");
        } else {
          toast("Impossibile generare gli SVG mancanti.", "err");
        }
      } catch (err) {
        toast(err.message, "err");
      } finally {
        endJob(jobKey);
        if (isCurrentLesson(lid) && $("btn-repair-svgs")) {
          setButtonLoading($("btn-repair-svgs"), false);
        }
      }
    };
  }
}

function renderLessonWorkspace() {
  const d = state.currentLessonDetail;
  if (!d) return;
  const l = d.lesson;
  const c = d.course;

  $("lesson-prefix-badge").textContent = l.number_prefix || String(l.position).padStart(3, "0");
  $("lesson-title-heading").textContent = l.title;
  if ($("lesson-course-crumb")) $("lesson-course-crumb").textContent = formatCourseDisplayName(c.name);
  renderLessonStatusPills(l.status);
  renderMissingAttachmentsBanner();
  updatePrevNextButtons();
  updateUndoTheoryButton();
  if (window.TeoCompanion?.syncHeaderMeta) window.TeoCompanion.syncHeaderMeta();

  const modeSel = $("theory-mode-select");
  if (modeSel) {
    modeSel.value = getSavedTheoryMode(l);
  }

  const obsBadge = $("lesson-obsidian-badge");
  if (obsBadge) {
    if (l.obsidian_missing) {
      obsBadge.textContent = `File mancante: ${l.obsidian_rel_path}`;
      obsBadge.className = "badge badge-danger";
    } else if (l.obsidian_rel_path) {
      obsBadge.textContent = `Obsidian: ${l.obsidian_rel_path}`;
      obsBadge.className = "badge badge-success hidden";
    } else {
      obsBadge.textContent = "Non ancora salvata su Obsidian";
      obsBadge.className = "badge badge-muted hidden";
    }
  }

  $("tab-sources-count").textContent = d.sources.length;
  $("tab-doubts-count").textContent = d.doubts.filter((x) => !x.integrated).length;
  $("tab-quizzes-count").textContent = state.quizzes.length;

  // Sync action button loading states with per-lesson active background jobs
  setButtonLoading($("btn-generate-theory"), state.activeJobs.has(`theory:${l.id}`), "Generazione...");
  setButtonLoading($("btn-integrate-doubts"), state.activeJobs.has(`doubts:${l.id}`), "Integrazione in corso...");
  setButtonLoading($("btn-generate-quiz"), state.activeJobs.has(`quiz:${l.id}`), "Generazione quiz...");
  syncChatComposerState();

  // Theory render
  $("theory-render-wrap").innerHTML = renderMarkdownWithMath(l.content_md, c.obsidian_folder);
  $("theory-raw-editor").value = l.content_md || "";
  if (!$("theory-editor-wrap").classList.contains("hidden")) {
    renderTheoryLivePreview();
  }

  // Prior & Sources
  $("prior-lessons-count").textContent = d.prior_lessons.length;
  $("prior-lessons-box").innerHTML =
    d.prior_lessons.length === 0
      ? "<strong>Prerequisiti:</strong> Prima lezione del corso (nessuna lezione precedente)."
      : `<strong>Prerequisiti noti (lezioni precedenti):</strong> ${d.prior_lessons
          .map((p) => `${escapeHtml(p.number_prefix || "")} ${escapeHtml(p.title)}`.trim())
          .join(" → ")}`;

  if ($("sources-v2-count")) $("sources-v2-count").textContent = String(d.sources.length);

  const sl = $("sources-list");
  sl.innerHTML = "";
  if (d.sources.length === 0) {
    sl.innerHTML = '<div class="sources-v2-empty muted small">Nessuna fonte collegata. Aggiungi un PDF locale, carica un file o sfoglia una nota dal vault Obsidian.</div>';
  } else {
    for (const src of d.sources) {
      const pageTxt =
        src.page_start || src.page_end
          ? `pag. ${src.page_start || 1}–${src.page_end || "fine"}`
          : "";
      const hasExtracted = Boolean((src.extracted_md || "").trim());
      const canExtract = ["image_upload", "pdf_upload", "pdf_local"].includes(src.source_type);
      const typeMeta =
        src.source_type === "obsidian_note"
          ? { label: "Obsidian", cls: "badge-obsidian" }
          : src.source_type === "pdf_local"
          ? { label: "PDF locale", cls: "badge-accent" }
          : src.source_type === "pdf_upload"
          ? { label: "PDF caricato", cls: "badge-muted" }
          : { label: "Immagine", cls: "badge-muted" };
      const item = document.createElement("div");
      item.className = `source-item source-v2-item${src.source_type === "obsidian_note" ? " is-obsidian" : ""}`;
      item.innerHTML = `
        <div class="source-v2-item-main">
          <div class="source-v2-item-top">
            <span class="badge ${typeMeta.cls}">${escapeHtml(typeMeta.label)}</span>
            ${pageTxt ? `<span class="badge badge-muted mono">${escapeHtml(pageTxt)}</span>` : ""}
            ${hasExtracted ? '<span class="badge badge-success">✓ Vision estratta</span>' : ""}
          </div>
          <div class="source-item-title">${escapeHtml(src.label)}</div>
          <div class="source-item-meta">${escapeHtml(src.path)}</div>
        </div>
        <div class="source-v2-item-actions">
          ${canExtract ? '<button type="button" class="btn btn-secondary btn-sm btn-extract-src">Estrai con Vision</button>' : ""}
          <button type="button" class="btn btn-danger-ghost btn-sm btn-del-src">Rimuovi</button>
        </div>
      `;
      const extractBtn = item.querySelector(".btn-extract-src");
      if (extractBtn) {
        extractBtn.onclick = async () => {
          setButtonLoading(extractBtn, true, "Estrazione...");
          try {
            await api(`/api/lessons/${l.id}/sources/${src.id}/extract`, { method: "POST" });
            await openLesson(l.id, "sources");
            toast("Testo e figure estratti con Vision");
          } catch (err) {
            toast(err.message, "err");
          } finally {
            setButtonLoading(extractBtn, false);
          }
        };
      }
      item.querySelector(".btn-del-src").onclick = async () => {
        try {
          await api(`/api/sources/${src.id}`, { method: "DELETE" });
          await openLesson(l.id, "sources");
          toast("Fonte rimossa");
        } catch (err) {
          toast(err.message, "err");
        }
      };
      sl.appendChild(item);
    }
  }

  renderChatMessages();
  renderDoubtsList();
  syncDoubtsDrawerState();
  renderQuizzes();
}

// ---------------------------------------------------------------------------
// Theory Generation & Obsidian Actions
// ---------------------------------------------------------------------------

async function generateTheory(opts = {}) {
  if (!state.currentLessonDetail) return;
  const l = state.currentLessonDetail.lesson;
  const c = state.currentLessonDetail.course;
  const lid = l.id;
  const jobKey = `theory:${lid}`;
  if (state.activeJobs.has(jobKey)) {
    toast("Generazione teoria già in corso per questa lezione");
    return;
  }
  const model = $("theory-model-select").value;
  const mode = VALID_THEORY_MODES.has(opts?.modeOverride)
    ? opts.modeOverride
    : $("theory-mode-select").value;
  const expansion_level = $("theory-expansion-select")?.value || getSavedExpansion();
  const instructions = $("theory-instructions-input").value;

  const prevContent = String(l.content_md || "");
  if (prevContent.trim()) {
    state.lastTheoryBackup = { lessonId: lid, contentMd: prevContent };
  }

  const hasSameCourseJob = Array.from(state.activeJobs.entries()).some(
    ([k, j]) => (k.startsWith("theory:") && j.courseId === c.id) || k === `seq-queue:${c.id}`
  );
  const pref = l.number_prefix || String(l.position || "").padStart(3, "0");

  const startedAt = Date.now();
  let phase = hasSameCourseJob ? "course_queued" : "starting";
  let queuePosition = 0;
  let queueActiveLesson = "";
  let customStatus = "";
  let thinkingTokens = 0;
  let acc = "";
  let gotDelta = false;
  let lastProgressUiAt = 0;
  let lastArtifactKey = "";

  const buildProgressState = () => {
    const elapsed = formatElapsedIt((Date.now() - startedAt) / 1000);
    let labelHtml = `Avvio generazione con <strong>${escapeHtml(model)}</strong>...`;
    let detailParts = [];
    const metaParts = [];
    let isQueued = false;

    if (phase === "course_queued") {
      isQueued = true;
      const posHtml = queuePosition > 0 ? ` (<strong>#${queuePosition}</strong>)` : "";
      if (queueActiveLesson) {
        labelHtml = `In coda nel corso${posHtml} — in attesa di <strong>${escapeHtml(queueActiveLesson)}</strong>...`;
      } else {
        labelHtml = `In coda nel corso${posHtml} — in attesa della lezione precedente...`;
      }
      detailParts.push(`In coda corso${queuePosition > 0 ? ` #${queuePosition}` : ""}`);
    } else if (phase === "queued") {
      isQueued = true;
      const posTxt = queuePosition > 0 ? ` #${queuePosition}` : "";
      labelHtml = `In coda (altre generazioni AI attive${posTxt})...`;
      detailParts.push(`In coda${posTxt}`);
    } else if (phase === "starting") {
      if (customStatus) {
        labelHtml = escapeHtml(customStatus);
      }
      detailParts.push("Avvio");
    } else if (phase === "thinking") {
      labelHtml = `Ragionamento in corso con <strong>${escapeHtml(model)}</strong>...`;
      detailParts.push("Ragionamento");
      if (thinkingTokens > 0) {
        const tokLabel = `${formatCompactCount(thinkingTokens)} token`;
        metaParts.push(tokLabel);
        detailParts.push(tokLabel);
      }
    } else if (phase === "working") {
      labelHtml = `Elaborazione in corso con <strong>${escapeHtml(model)}</strong>...`;
      detailParts.push("Elaborazione");
    } else if (phase === "repair_svg") {
      labelHtml = escapeHtml(customStatus || "Riparazione SVG mancanti...");
      detailParts.push("Riparazione SVG");
    } else if (phase === "writing") {
      const art = inspectStreamingArtifacts(acc);
      if (art.activeFileName) {
        const kind = art.isActiveSvg ? "SVG" : "allegato";
        labelHtml = `Disegno ${kind} (<strong>${escapeHtml(art.activeFileName)}</strong>)...`;
        detailParts.push(`${kind}: ${art.activeFileName}`);
      } else {
        labelHtml = "Scrittura teoria in corso...";
        detailParts.push("Scrittura");
      }
      if (acc.length > 0) {
        const charLabel = `${formatCompactCount(acc.length)} car.`;
        metaParts.push(charLabel);
        detailParts.push(charLabel);
      }
      if (art.completedSvgs > 0) {
        const svgLabel = `${art.completedSvgs} SVG`;
        metaParts.push(svgLabel);
        detailParts.push(svgLabel);
      }
    }

    metaParts.push(elapsed);
    const metaText = metaParts.join(" · ");
    const leadHtml = isQueued
      ? '<span class="active-job-queue-icon" aria-hidden="true">⏳</span>'
      : '<span class="spinner"></span>';
    const statusHtml = `${leadHtml} <span>${labelHtml}</span><span class="progress-meta">${escapeHtml(metaText)}</span>`;
    return { statusHtml, detail: detailParts.join(" · "), queued: isQueued };
  };

  const renderTheoryProgress = () => {
    const info = buildProgressState();
    setJobProgress(jobKey, info);
    if (isCurrentLesson(lid)) {
      const b = $("theory-status-banner");
      if (b) {
        b.className = "status-banner quiz-ask-status";
        b.innerHTML = info.statusHtml;
      }
    }
  };

  const controller = startJob(jobKey, `Teoria ${pref}: ${l.title.slice(0, 24)}`, {
    onTick: renderTheoryProgress,
    courseId: c.id,
    lessonPosition: l.position,
    queued: hasSameCourseJob,
  });
  const genBtn = $("btn-generate-theory");
  setButtonLoading(genBtn, true, "Generazione...");
  const banner = $("theory-status-banner");
  renderTheoryProgress();

  const renderer = createThrottledRenderer(() => {
    if (!isCurrentLesson(lid)) return;
    const wrap = $("theory-render-wrap");
    if (wrap) {
      wrap.innerHTML = renderMarkdownWithMath(sanitizeStreamingTheoryPreview(acc), c.obsidian_folder);
    }
  }, 240);

  try {
    await streamSSE(
      `/api/lessons/${lid}/generate`,
      { model, mode, instructions, expansion_level },
      {
        signal: controller.signal,
        onEvent(ev) {
          if (ev.type === "status") {
            const msg = String(ev.message || "");
            if (phase === "course_queued" || phase === "queued") {
              phase = "starting";
              queuePosition = 0;
              queueActiveLesson = "";
              customStatus = msg;
            } else if (gotDelta || msg.toLowerCase().includes("svg")) {
              phase = "repair_svg";
              customStatus = msg;
            } else if (phase === "starting") {
              customStatus = msg;
            }
            renderTheoryProgress();
          } else if (ev.type === "progress") {
            if (Number(ev.thinking_tokens) > 0) {
              thinkingTokens = Number(ev.thinking_tokens);
            }
            if (!gotDelta && phase !== "repair_svg") {
              if (ev.phase === "course_queued") {
                phase = "course_queued";
                queuePosition = Number(ev.queue_position || 0);
                queueActiveLesson = String(ev.active_lesson_label || "");
              } else if (ev.phase === "queued") {
                phase = "queued";
                queuePosition = Number(ev.queue_position || 0);
                queueActiveLesson = "";
              } else {
                queuePosition = 0;
                queueActiveLesson = "";
                phase = ev.phase || phase;
              }
            }
            renderTheoryProgress();
          } else if (ev.type === "delta") {
            const firstDelta = !gotDelta;
            gotDelta = true;
            phase = "writing";
            acc += ev.text;
            const art = inspectStreamingArtifacts(acc);
            const artKey = `${art.activeFileName}:${art.completedSvgs}`;
            const now = performance.now();
            if (firstDelta || artKey !== lastArtifactKey || now - lastProgressUiAt >= 250) {
              lastArtifactKey = artKey;
              lastProgressUiAt = now;
              renderTheoryProgress();
            }
            renderer.schedule();
          } else if (ev.type === "error") {
            throw new Error(ev.message);
          } else if (ev.type === "done") {
            renderer.cancel();
            if (ev.lesson) {
              const cached = state.lessonsByCourseCache.get(c.id);
              if (Array.isArray(cached)) {
                const pos = cached.findIndex((x) => x.id === lid);
                if (pos !== -1) cached[pos] = ev.lesson;
              }
              if (state.currentCourse?.id === c.id && Array.isArray(state.lessons)) {
                const pos = state.lessons.findIndex((x) => x.id === lid);
                if (pos !== -1) state.lessons[pos] = ev.lesson;
                if ($("view-course")?.classList.contains("active")) {
                  renderCourseHome();
                }
              }
            }
            if (isCurrentLesson(lid)) {
              state.currentLessonDetail.lesson = ev.lesson;
              state.currentLessonDetail.missing_attachments = Array.isArray(ev.missing_attachments)
                ? ev.missing_attachments
                : [];
              renderLessonWorkspace();
              const tok = ev.usage?.total_tokens ? ` · ${ev.usage.total_tokens} token` : "";
              let obsMsg = "";
              if (ev.obsidian && !ev.obsidian.error) {
                obsMsg = ev.obsidian.updated_existing
                  ? ` · Aggiornata nota Obsidian esistente (${ev.obsidian.rel_path})`
                  : ` · Creata nuova nota Obsidian (${ev.obsidian.rel_path})`;
              } else if (ev.obsidian?.error) {
                obsMsg = ` · Errore Obsidian: ${ev.obsidian.error}`;
              }
              const attCount = Array.isArray(ev.attachments) ? ev.attachments.length : 0;
              const attMsg = attCount ? ` · ${attCount} allegat${attCount === 1 ? "o" : "i"} salvat${attCount === 1 ? "o" : "i"}` : "";
              const totalElapsed = formatElapsedIt((Date.now() - startedAt) / 1000);
              banner.className = "status-banner";
              banner.textContent = `Completato in ${totalElapsed}${tok}${attMsg}${obsMsg}`;
            }
            toast(
              `Teoria pronta (${l.title})` + (ev.obsidian?.updated_existing ? " e nota aggiornata in-place!" : "!")
            );
            if (ev.notation_update?.updated) {
              const parts = [];
              if (ev.notation_update.added_symbols) {
                const n = ev.notation_update.added_symbols;
                parts.push(`+${n} simbol${n === 1 ? "o" : "i"}`);
              }
              if (ev.notation_update.added_conventions) {
                const n = ev.notation_update.added_conventions;
                parts.push(`+${n} convenzion${n === 1 ? "e" : "i"}`);
              }
              if (state.currentCourse && state.currentCourse.id === c.id && ev.notation_update.notation_md) {
                state.currentCourse.notation_md = ev.notation_update.notation_md;
                state.currentCourse.notation_updated_at = ev.notation_update.notation_updated_at || "";
              }
              toast(`Notazione corso aggiornata (${parts.join(", ")})`);
            }
          }
        },
      }
    );
  } catch (err) {
    renderer.cancel();
    if (err.name === "AbortError") {
      if (isCurrentLesson(lid)) {
        banner.className = "status-banner";
        banner.textContent = "Generazione interrotta.";
      }
    } else {
      if (isCurrentLesson(lid)) {
        banner.className = "status-banner quiz-ask-status error";
        banner.textContent = `Errore: ${err.message}`;
      }
      toast(err.message, "err");
    }
  } finally {
    endJob(jobKey);
    if (isCurrentLesson(lid)) {
      setButtonLoading(genBtn, false);
      updateUndoTheoryButton();
    }
  }
}

async function undoLastTheoryGeneration() {
  const detail = state.currentLessonDetail;
  const backup = state.lastTheoryBackup;
  if (!detail || !backup || backup.lessonId !== detail.lesson.id) return;
  const lid = detail.lesson.id;
  const btn = $("btn-undo-theory");
  setButtonLoading(btn, true, "Ripristino...");
  try {
    await api(`/api/lessons/${lid}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content_md: backup.contentMd }),
    });
    if (state.settings?.auto_save_obsidian === "true") {
      try {
        await api(`/api/lessons/${lid}/save-obsidian`, { method: "POST" });
      } catch {
        // Ignore if vault isn't configured or offline
      }
    }
    state.lastTheoryBackup = null;
    await openLesson(lid, "theory");
    toast("Nota ripristinata alla versione precedente");
  } catch (err) {
    toast(err.message, "err");
  } finally {
    setButtonLoading(btn, false);
    updateUndoTheoryButton();
  }
}

async function saveToObsidian() {
  if (!state.currentLessonDetail) return;
  const lid = state.currentLessonDetail.lesson.id;
  const btn = $("btn-save-obsidian");
  setButtonLoading(btn, true, "Salvataggio...");
  try {
    const res = await api(`/api/lessons/${lid}/save-obsidian`, { method: "POST" });
    await openLesson(lid, "theory");
    toast(
      res.updated_existing
        ? `Nota esistente aggiornata in-place: ${res.rel_path}`
        : `Nuova nota creata nel vault: ${res.rel_path}`
    );
  } catch (err) {
    toast(err.message, "err");
  } finally {
    setButtonLoading(btn, false);
  }
}

async function reloadFromObsidian() {
  if (!state.currentLessonDetail) return;
  const lid = state.currentLessonDetail.lesson.id;
  const btn = $("btn-reload-obsidian");
  setButtonLoading(btn, true, "Ricaricamento...");
  try {
    await api(`/api/lessons/${lid}/reload-obsidian`, { method: "POST" });
    await openLesson(lid, "theory");
    toast("Contenuto ricaricato da Obsidian");
  } catch (err) {
    toast(err.message, "err");
  } finally {
    setButtonLoading(btn, false);
  }
}

// ---------------------------------------------------------------------------
// Chat & Doubts Integration (DeepSeek-inspired AI Chat + Doubts Drawer)
// ---------------------------------------------------------------------------

const CHAT_DOUBTS_PREF_KEY = "teo_chat_doubts_open";

const CHAT_STARTER_PROMPTS = [
  {
    label: "Spiegami in modo intuitivo il concetto chiave di questa lezione",
    icon: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
  },
  {
    label: "Quali sono le ipotesi critiche e i casi limite da ricordare?",
    icon: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
  },
  {
    label: "Fammi un esempio applicativo o numerico svolto passo passo",
    icon: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>',
  },
  {
    label: "Come si collega questa lezione ai concetti delle lezioni precedenti?",
    icon: '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>',
  },
];

const CHAT_ICON_SEND =
  '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="5 12 12 5 19 12"/></svg>';
const CHAT_ICON_STOP =
  '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2.5"/></svg>';
const CHAT_ICON_COPY =
  '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>';
const CHAT_ICON_CHECK =
  '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>';
const CHAT_ICON_STAR =
  '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>';
const CHAT_ICON_STAR_FILL =
  '<svg class="icon" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>';

async function copyTextToClipboard(text) {
  const value = String(text || "");
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // Fallback below for non-HTTPS origins (e.g. local IP / Tailscale)
    }
  }
  const ta = document.createElement("textarea");
  ta.value = value;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "-9999px";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  ta.remove();
  return ok;
}

function formatChatModelLabel(modelId) {
  const id = String(modelId || "").trim();
  if (!id) return "AI";
  const found = (state.models || []).find((m) => m.id === id);
  return found?.label || id;
}

function enhanceChatCodeBlocks(rootEl) {
  if (!rootEl) return;
  rootEl.querySelectorAll("pre").forEach((pre) => {
    if (pre.parentElement?.classList.contains("chat-code-block")) return;
    const codeEl = pre.querySelector("code");
    const langMatch = (codeEl?.className || "").match(/language-([a-z0-9_+-]+)/i);
    const lang = langMatch ? langMatch[1] : "codice";
    const wrapper = document.createElement("div");
    wrapper.className = "chat-code-block";
    const head = document.createElement("div");
    head.className = "chat-code-head";
    head.innerHTML = `
      <span>${escapeHtml(lang)}</span>
      <button type="button" class="chat-code-copy-btn">${CHAT_ICON_COPY}<span>Copia</span></button>
    `;
    const copyBtn = head.querySelector(".chat-code-copy-btn");
    copyBtn.onclick = async () => {
      const ok = await copyTextToClipboard(codeEl ? codeEl.textContent : pre.textContent);
      if (!ok) return toast("Impossibile copiare negli appunti", "err");
      copyBtn.innerHTML = `${CHAT_ICON_CHECK}<span>Copiato</span>`;
      setTimeout(() => {
        copyBtn.innerHTML = `${CHAT_ICON_COPY}<span>Copia</span>`;
      }, 1800);
    };
    pre.parentNode.insertBefore(wrapper, pre);
    wrapper.appendChild(head);
    wrapper.appendChild(pre);
  });
}

function autoResizeChatInput() {
  const ta = $("chat-input");
  if (!ta) return;
  ta.style.height = "auto";
  const next = Math.min(180, Math.max(46, ta.scrollHeight));
  ta.style.height = `${next}px`;
}

function syncChatComposerState() {
  const btn = $("btn-send-chat");
  const ta = $("chat-input");
  if (!btn) return;
  const lid = state.currentLessonDetail?.lesson?.id;
  const jobKey = lid ? `chat:${lid}` : null;
  const isStreaming = Boolean(jobKey && state.activeJobs.has(jobKey));

  if (isStreaming) {
    btn.type = "button";
    btn.disabled = false;
    btn.classList.add("is-streaming");
    btn.innerHTML = CHAT_ICON_STOP;
    btn.title = "Interrompi risposta";
    btn.setAttribute("aria-label", "Interrompi risposta");
    btn.onclick = (ev) => {
      ev.preventDefault();
      cancelJob(jobKey);
      toast("Risposta interrotta");
      syncChatComposerState();
    };
  } else {
    btn.type = "submit";
    btn.classList.remove("is-streaming");
    btn.innerHTML = CHAT_ICON_SEND;
    btn.title = "Invia messaggio (Invio)";
    btn.setAttribute("aria-label", "Invia messaggio");
    btn.onclick = null;
    btn.disabled = !ta || !ta.value.trim();
  }
}

function updateChatScrollBottomBtn() {
  const wrap = $("chat-messages");
  const btn = $("btn-chat-scroll-bottom");
  if (!wrap || !btn) return;
  const distFromBottom = wrap.scrollHeight - wrap.scrollTop - wrap.clientHeight;
  btn.classList.toggle("hidden", distFromBottom < 160 || state.chatMessages.length === 0);
}

function setDoubtsDrawerOpen(open, persist = false) {
  const ws = $("chat-workspace");
  const toggleBtn = $("btn-toggle-doubts");
  if (!ws) return;
  ws.classList.toggle("doubts-open", Boolean(open));
  if (toggleBtn) {
    toggleBtn.classList.toggle("active", Boolean(open));
    toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (persist) {
    try {
      localStorage.setItem(CHAT_DOUBTS_PREF_KEY, open ? "1" : "0");
    } catch {}
  }
}

function syncDoubtsDrawerState() {
  let saved = null;
  try {
    saved = localStorage.getItem(CHAT_DOUBTS_PREF_KEY);
  } catch {}
  if (saved === "1") {
    setDoubtsDrawerOpen(true, false);
    return;
  }
  if (saved === "0") {
    setDoubtsDrawerOpen(false, false);
    return;
  }
  const pendingCount = (state.doubts || []).filter((x) => !x.integrated).length;
  const inCompanion = window.TeoCompanion?.getLayoutMode?.() === "companion";
  const shouldAutoOpen = !inCompanion && pendingCount > 0 && window.innerWidth > 1180;
  setDoubtsDrawerOpen(shouldAutoOpen, false);
}

function closeChatQuestionsPopover() {
  const pop = $("chat-questions-popover");
  const btn = $("btn-chat-questions");
  if (pop) pop.classList.add("hidden");
  if (btn) {
    btn.classList.remove("active");
    btn.setAttribute("aria-expanded", "false");
  }
}

function toggleChatQuestionsPopover(force) {
  const pop = $("chat-questions-popover");
  const btn = $("btn-chat-questions");
  if (!pop || !btn) return;
  const shouldOpen = force !== undefined ? Boolean(force) : pop.classList.contains("hidden");
  pop.classList.toggle("hidden", !shouldOpen);
  btn.classList.toggle("active", shouldOpen);
  btn.setAttribute("aria-expanded", shouldOpen ? "true" : "false");
}

let chatRailLockUntil = 0;
let chatActiveQNum = 0;
let chatScrollRaf = null;

function setActiveChatQuestion(qNum) {
  const target = Number(qNum) || 0;
  if (!target) return;
  chatActiveQNum = target;
  const rail = $("chat-question-rail");
  if (!rail) return;
  rail.querySelectorAll(".chat-rail-tick").forEach((el) => {
    const active = Number(el.dataset.qNum) === target;
    el.classList.toggle("is-active", active);
    if (active) el.setAttribute("aria-current", "true");
    else el.removeAttribute("aria-current");
  });
  rail.querySelectorAll(".chat-rail-item").forEach((el) => {
    const active = Number(el.dataset.qNum) === target;
    el.classList.toggle("is-active", active);
  });
  const activeTick = rail.querySelector(`.chat-rail-tick[data-q-num="${target}"]`);
  const ticksWrap = $("chat-rail-ticks");
  if (activeTick && ticksWrap && ticksWrap.scrollHeight > ticksWrap.clientHeight + 2) {
    activeTick.scrollIntoView({ block: "nearest" });
  }
}

function syncChatRailScrollMask() {
  const ticksWrap = $("chat-rail-ticks");
  if (!ticksWrap) return;
  ticksWrap.classList.toggle("is-scrollable", ticksWrap.scrollHeight > ticksWrap.clientHeight + 4);
}

function updateActiveChatQuestion() {
  if (performance.now() < chatRailLockUntil) return;
  const wrap = $("chat-messages");
  if (!wrap) return;
  const nodes = wrap.querySelectorAll(".chat-msg.user[data-q-num]");
  if (nodes.length === 0) return;

  const distFromBottom = wrap.scrollHeight - wrap.scrollTop - wrap.clientHeight;
  if (distFromBottom <= 24) {
    setActiveChatQuestion(Number(nodes[nodes.length - 1].dataset.qNum));
    return;
  }

  const wrapRect = wrap.getBoundingClientRect();
  const threshold = wrapRect.top + Math.min(180, Math.max(72, wrapRect.height * 0.34));
  let active = Number(nodes[0].dataset.qNum);
  for (const el of nodes) {
    const rect = el.getBoundingClientRect();
    if (rect.top <= threshold) {
      active = Number(el.dataset.qNum);
    } else {
      break;
    }
  }
  setActiveChatQuestion(active);
}

function jumpToChatQuestion(qNum) {
  closeChatQuestionsPopover();
  if (document.activeElement?.closest?.("#chat-question-rail")) {
    document.activeElement.blur();
  }
  const target = $("chat-messages")?.querySelector(`.chat-msg[data-q-num="${qNum}"]`);
  if (!target) return;
  chatRailLockUntil = performance.now() + 550;
  setActiveChatQuestion(qNum);
  target.scrollIntoView({ behavior: "smooth", block: "start" });
  target.classList.remove("chat-msg-pulse");
  void target.offsetWidth;
  target.classList.add("chat-msg-pulse");
  setTimeout(() => target.classList.remove("chat-msg-pulse"), 1400);
}

function setRailHoverPair(qNum, hovered) {
  const rail = $("chat-question-rail");
  if (!rail) return;
  const tick = rail.querySelector(`.chat-rail-tick[data-q-num="${qNum}"]`);
  const item = rail.querySelector(`.chat-rail-item[data-q-num="${qNum}"]`);
  if (tick) tick.classList.toggle("is-hovered", hovered);
  if (item) item.classList.toggle("is-hovered", hovered);
}

function renderChatQuestionsIndex() {
  const btn = $("btn-chat-questions");
  const countEl = $("chat-questions-count");
  const subEl = $("chat-questions-popover-sub");
  const listEl = $("chat-questions-list");
  const rail = $("chat-question-rail");
  const ticksEl = $("chat-rail-ticks");
  const railItemsEl = $("chat-rail-items");
  const railCountEl = $("chat-rail-card-count");

  const userQuestions = [];
  state.chatMessages.forEach((m, idx) => {
    if (m.role === "user") {
      userQuestions.push({ msg: m, msgIdx: idx, qNum: userQuestions.length + 1 });
    }
  });

  if (userQuestions.length === 0) {
    if (btn) btn.classList.add("hidden");
    if (rail) rail.classList.add("hidden");
    closeChatQuestionsPopover();
    if (listEl) listEl.innerHTML = "";
    if (ticksEl) ticksEl.innerHTML = "";
    if (railItemsEl) railItemsEl.innerHTML = "";
    chatActiveQNum = 0;
    return;
  }

  if (btn) btn.classList.remove("hidden");
  if (rail) rail.classList.remove("hidden");
  if (countEl) countEl.textContent = String(userQuestions.length);
  const flaggedCount = userQuestions.filter((q) => q.msg.is_doubt).length;
  const summaryLabel =
    flaggedCount > 0
      ? `${userQuestions.length} · ${flaggedCount} critic${flaggedCount === 1 ? "a" : "he"}`
      : `${userQuestions.length} domand${userQuestions.length === 1 ? "a" : "e"}`;
  if (subEl) subEl.textContent = summaryLabel;
  if (railCountEl) railCountEl.textContent = summaryLabel;

  if (listEl) listEl.innerHTML = "";
  if (ticksEl) ticksEl.innerHTML = "";
  if (railItemsEl) railItemsEl.innerHTML = "";

  for (const item of userQuestions) {
    const cleanText = String(item.msg.content || "").replace(/\s+/g, " ").trim();
    const isFlagged = Boolean(item.msg.is_doubt);

    // Topbar popover row
    if (listEl) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "chat-question-nav-item" + (isFlagged ? " flagged" : "");
      row.innerHTML = `
        <span class="chat-question-nav-num">${isFlagged ? "★ " : ""}D${item.qNum}</span>
        <span class="chat-question-nav-text">${escapeHtml(cleanText)}</span>
      `;
      row.onclick = () => jumpToChatQuestion(item.qNum);
      listEl.appendChild(row);
    }

    // Side rail tick mark
    if (ticksEl) {
      const tick = document.createElement("button");
      tick.type = "button";
      tick.className = "chat-rail-tick" + (isFlagged ? " is-flagged" : "");
      tick.dataset.qNum = String(item.qNum);
      tick.title = `Domanda ${item.qNum}: ${cleanText.slice(0, 90)}`;
      tick.setAttribute("aria-label", `Vai alla domanda ${item.qNum}`);
      tick.innerHTML = '<span class="chat-rail-bar"></span>';
      tick.onclick = () => jumpToChatQuestion(item.qNum);
      tick.onmouseenter = () => setRailHoverPair(item.qNum, true);
      tick.onmouseleave = () => setRailHoverPair(item.qNum, false);
      ticksEl.appendChild(tick);
    }

    // Side rail hover-card outline item
    if (railItemsEl) {
      const railRow = document.createElement("button");
      railRow.type = "button";
      railRow.className = "chat-rail-item" + (isFlagged ? " is-flagged" : "");
      railRow.dataset.qNum = String(item.qNum);
      railRow.innerHTML = `
        <span class="chat-rail-item-num">${isFlagged ? "★" : item.qNum}</span>
        <span class="chat-rail-item-text">${escapeHtml(cleanText)}</span>
      `;
      railRow.onclick = () => jumpToChatQuestion(item.qNum);
      railRow.onmouseenter = () => setRailHoverPair(item.qNum, true);
      railRow.onmouseleave = () => setRailHoverPair(item.qNum, false);
      railItemsEl.appendChild(railRow);
    }
  }

  requestAnimationFrame(() => {
    syncChatRailScrollMask();
    updateActiveChatQuestion();
  });
}

function renderChatEmptyState(wrap) {
  const lessonTitle = state.currentLessonDetail?.lesson?.title || "questa lezione";
  wrap.classList.add("is-empty");
  const container = document.createElement("div");
  container.className = "chat-empty-state";
  container.innerHTML = `
    <div class="chat-empty-logo">
      <img src="/static/teo-icon.svg" alt="Teo" width="46" height="46" />
    </div>
    <h2>Come posso aiutarti su questa lezione?</h2>
    <p class="chat-empty-sub">
      Chiedi chiarimenti su <strong>${escapeHtml(lessonTitle)}</strong>. Ogni tua domanda rimane evidenziata nella conversazione e puoi segnare i passaggi critici da integrare su Obsidian.
    </p>
    <div class="chat-starter-grid"></div>
  `;
  const grid = container.querySelector(".chat-starter-grid");
  for (const prompt of CHAT_STARTER_PROMPTS) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chat-starter-chip";
    chip.innerHTML = `${prompt.icon}<span>${escapeHtml(prompt.label)}</span>`;
    chip.onclick = () => {
      const ta = $("chat-input");
      if (!ta) return;
      ta.value = prompt.label;
      autoResizeChatInput();
      syncChatComposerState();
      $("chat-form")?.requestSubmit();
    };
    grid.appendChild(chip);
  }
  wrap.appendChild(container);
}

async function toggleChatMessageFlag(m) {
  if (!m?.id || !state.currentLessonDetail) return;
  const lid = state.currentLessonDetail.lesson.id;
  const next = !m.is_doubt;
  try {
    await api(`/api/chat/${m.id}/flag`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ is_doubt: next }),
    });
    m.is_doubt = next ? 1 : 0;
    const doubtsRes = await api(`/api/lessons/${lid}/doubts`);
    state.doubts = doubtsRes.doubts || [];
    if (state.currentLessonDetail?.lesson?.id === lid) {
      state.currentLessonDetail.doubts = state.doubts;
    }
    const wrap = $("chat-messages");
    const prevScroll = wrap ? wrap.scrollTop : 0;
    renderChatMessages({ scrollToBottom: false });
    if (wrap) wrap.scrollTop = prevScroll;
    renderDoubtsList();
    if (next) {
      const toggleBtn = $("btn-toggle-doubts");
      if (toggleBtn) {
        toggleBtn.classList.remove("badge-pop");
        void toggleBtn.offsetWidth;
        toggleBtn.classList.add("badge-pop");
      }
    }
    toast(next ? "Aggiunto ai punti critici" : "Rimosso dai punti critici");
  } catch (err) {
    toast(err.message, "err");
  }
}

function buildCopyActionButton(rawText) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "chat-action-btn";
  btn.innerHTML = `${CHAT_ICON_COPY}<span>Copia</span>`;
  btn.onclick = async () => {
    const ok = await copyTextToClipboard(rawText);
    if (!ok) return toast("Impossibile copiare negli appunti", "err");
    btn.classList.add("copied");
    btn.innerHTML = `${CHAT_ICON_CHECK}<span>Copiato</span>`;
    setTimeout(() => {
      btn.classList.remove("copied");
      btn.innerHTML = `${CHAT_ICON_COPY}<span>Copia</span>`;
    }, 1800);
  };
  return btn;
}

function buildFlagActionButton(m) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "chat-action-btn btn-flag-msg" + (m.is_doubt ? " is-flagged" : "") + (m.pending || !m.id ? " hidden" : "");
  btn.innerHTML = m.is_doubt
    ? `${CHAT_ICON_STAR_FILL}<span>Punto critico</span>`
    : `${CHAT_ICON_STAR}<span>Segna difficoltà</span>`;
  btn.onclick = () => toggleChatMessageFlag(m);
  return btn;
}

function _restoreControlCharsAsLatex(tok) {
  return String(tok || "")
    .replace(/\x08/g, "\\b")
    .replace(/\x0c/g, "\\f")
    .replace(/\t/g, "\\t")
    .replace(/\r/g, "\\r")
    .replace(/\n/g, "\\n")
    .trim();
}

function parseSymbolFixFromMessage(rawText) {
  const src = String(rawText || "");
  if (!src.includes("<teo-symbol-fix")) {
    return { cleanText: src, symbolFix: null };
  }
  const completeRe = /<teo-symbol-fix>([\s\S]*?)<\/teo-symbol-fix>/i;
  const match = src.match(completeRe);
  if (!match) {
    // Strip incomplete tag while streaming so raw JSON never flickers in chat
    const cleanStreaming = src.replace(/<teo-symbol-fix[\s\S]*$/i, "").trimEnd();
    return { cleanText: cleanStreaming, symbolFix: null };
  }
  const cleanText = src.replace(completeRe, "").trimEnd();
  let jsonRaw = (match[1] || "").trim();
  jsonRaw = jsonRaw.replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/i, "").trim();
  let parsed = null;
  try {
    parsed = JSON.parse(jsonRaw);
  } catch {
    try {
      const repaired = jsonRaw.replace(/\\(?![\\"\/bfnrtu])/g, "\\\\");
      parsed = JSON.parse(repaired);
    } catch {
      parsed = null;
    }
  }
  if (!parsed || !Array.isArray(parsed.replacements)) {
    return { cleanText, symbolFix: null };
  }
  const replacements = parsed.replacements
    .map((item) => ({
      old: _restoreControlCharsAsLatex(item?.old || item?.old_symbol || ""),
      new: _restoreControlCharsAsLatex(item?.new || item?.new_symbol || ""),
      reason: String(item?.reason || "").trim(),
    }))
    .filter((r) => r.old && r.new && r.old !== r.new);
  if (!replacements.length) {
    return { cleanText, symbolFix: null };
  }
  const rawScope = String(parsed.scope || "lesson").toLowerCase();
  const scope = ["lesson", "in_corso", "all"].includes(rawScope) ? rawScope : "lesson";
  return {
    cleanText,
    symbolFix: {
      scope,
      include_notation: parsed.include_notation !== false,
      summary: String(parsed.summary || "Correzioni notazione proposte dal Tutor").trim(),
      replacements,
    },
  };
}

const _symbolFixCardStates = new Map();

function buildSymbolFixCard(msg, symbolFix, lessonId) {
  const key = `${lessonId}:${msg.id || msg.tempId || symbolFix.summary}`;
  let cardState = _symbolFixCardStates.get(key);
  if (!cardState) {
    cardState = {
      status: "pending", // "pending" | "applied" | "dismissed"
      scope: symbolFix.scope || "lesson",
      includeNotation: symbolFix.include_notation !== false,
      disabledIndexes: new Set(),
      preview: null,
      loading: false,
      applying: false,
      error: "",
      appliedResult: null,
    };
    _symbolFixCardStates.set(key, cardState);
  }

  const card = document.createElement("div");
  card.className = "chat-symbol-fix-card";

  const activeReplacements = () =>
    symbolFix.replacements.filter((_, idx) => !cardState.disabledIndexes.has(idx));

  async function fetchPreview() {
    const active = activeReplacements();
    if (!active.length) {
      cardState.preview = {
        total_replacements: 0,
        matched_files_count: 0,
        scanned_files: 0,
        pair_counts: [],
        files: [],
      };
      cardState.loading = false;
      cardState.error = "";
      renderCard();
      return;
    }
    cardState.loading = true;
    cardState.error = "";
    renderCard();
    try {
      const res = await api(`/api/lessons/${lessonId}/symbol-fixes`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          replacements: active,
          scope: cardState.scope,
          include_notation: cardState.includeNotation,
          dry_run: true,
        }),
      });
      cardState.preview = res;
    } catch (err) {
      cardState.error = err.message || "Impossibile calcolare l'anteprima.";
      cardState.preview = null;
    } finally {
      cardState.loading = false;
      renderCard();
    }
  }

  async function applyFixes() {
    const active = activeReplacements();
    if (!active.length || cardState.applying) return;
    cardState.applying = true;
    cardState.error = "";
    renderCard();
    try {
      const res = await api(`/api/lessons/${lessonId}/symbol-fixes`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          replacements: active,
          scope: cardState.scope,
          include_notation: cardState.includeNotation,
          dry_run: false,
        }),
      });
      cardState.status = "applied";
      cardState.appliedResult = res;
      cardState.applying = false;
      renderCard();
      toast(
        `Applicate ${res.total_replacements} sostituzioni in ${res.matched_files_count} file (backup salvati)`
      );
      if (state.currentLessonDetail?.lesson?.id === lessonId) {
        await openLesson(lessonId, state.currentTab, { preserveHistory: true });
      }
    } catch (err) {
      cardState.error = err.message || "Errore durante l'applicazione delle correzioni.";
      cardState.applying = false;
      renderCard();
      toast(cardState.error, "err");
    }
  }

  function renderCard() {
    if (cardState.status === "dismissed") {
      card.className = "chat-symbol-fix-card is-dismissed";
      card.innerHTML = `
        <div class="csf-compact-row">
          <span class="muted small">Proposta correzione notazione ignorata.</span>
          <button type="button" class="btn btn-ghost btn-xs csf-restore-btn">Mostra</button>
        </div>
      `;
      card.querySelector(".csf-restore-btn")?.addEventListener("click", () => {
        cardState.status = "pending";
        renderCard();
        if (!cardState.preview) fetchPreview();
      });
      return;
    }

    if (cardState.status === "applied") {
      const r = cardState.appliedResult || {};
      const dedupeInfo = r.notation_deduped_rows
        ? ` · ${r.notation_deduped_rows} riga/he duplicate rimosse da _notazione.md`
        : "";
      card.className = "chat-symbol-fix-card is-applied";
      card.innerHTML = `
        <div class="csf-compact-row">
          <span><strong>✓ Notazione aggiornata su Obsidian</strong> — ${r.total_replacements || 0} sostituzioni in ${r.matched_files_count || 0} file${escapeHtml(dedupeInfo)} (backup creati).</span>
        </div>
      `;
      return;
    }

    card.className = "chat-symbol-fix-card";
    const countByOld = new Map();
    for (const pc of cardState.preview?.pair_counts || []) {
      countByOld.set(pc.old, pc.count);
    }

    const pairsHtml = symbolFix.replacements
      .map((item, idx) => {
        const checked = !cardState.disabledIndexes.has(idx);
        const cnt = checked && cardState.preview ? countByOld.get(item.old) : null;
        const cntBadge =
          cnt !== null && cnt !== undefined
            ? `<span class="badge ${cnt > 0 ? "badge-accent" : "badge-muted"}">${cnt}×</span>`
            : "";
        return `
          <label class="csf-pair-row">
            <input type="checkbox" data-pair-idx="${idx}" ${checked ? "checked" : ""} />
            <div class="csf-pair-main">
              <div class="csf-pair-tokens">
                <code class="csf-tok-old">${escapeHtml(item.old)}</code>
                <span class="muted">→</span>
                <code class="csf-tok-new">${escapeHtml(item.new)}</code>
                ${cntBadge}
              </div>
              ${item.reason ? `<div class="csf-pair-reason muted">${escapeHtml(item.reason)}</div>` : ""}
            </div>
          </label>
        `;
      })
      .join("");

    let previewHtml = "";
    if (cardState.loading) {
      previewHtml = `<div class="csf-preview-status muted small">Verifica occorrenze nei file...</div>`;
    } else if (cardState.error) {
      previewHtml = `<div class="csf-preview-status csf-error small">${escapeHtml(cardState.error)}</div>`;
    } else if (cardState.preview) {
      const files = cardState.preview.files || [];
      if (!files.length) {
        previewHtml = `<div class="csf-preview-status muted small">Nessuna occorrenza trovata nell'ambito selezionato (${cardState.preview.scanned_files || 0} file controllati).</div>`;
      } else {
        const filesHtml = files
          .map((f) => {
            const samplesHtml = (f.samples || [])
              .map(
                (s) =>
                  `<div class="csf-sample-line"><span class="mono muted">L${s.line}</span> <code>${escapeHtml(s.before)}</code> → <code>${escapeHtml(s.after)}</code></div>`
              )
              .join("");
            const dedupeNote = f.deduped_rows
              ? ` <span class="badge badge-muted">-${f.deduped_rows} dup.</span>`
              : "";
            return `
              <div class="csf-file-block">
                <div class="csf-file-head">
                  <strong>${escapeHtml(f.name)}</strong>
                  <span class="badge badge-muted">${escapeHtml(f.status)}</span>
                  <span class="badge badge-accent">${f.replacements}×</span>${dedupeNote}
                </div>
                ${samplesHtml}
              </div>
            `;
          })
          .join("");
        previewHtml = `
          <details class="csf-preview-details" open>
            <summary class="small">
              Anteprima modifiche: <strong>${cardState.preview.total_replacements}</strong> occorrenze in <strong>${cardState.preview.matched_files_count}</strong> file
            </summary>
            <div class="csf-files-list">${filesHtml}</div>
          </details>
        `;
      }
    }

    const totalMatches = Number(cardState.preview?.total_replacements || 0);
    const canApply = !cardState.loading && !cardState.applying && activeReplacements().length > 0 && totalMatches > 0;

    card.innerHTML = `
      <div class="csf-head">
        <div>
          <span class="csf-kicker">CONFERMA CORREZIONE NOTAZIONE</span>
          <div class="csf-summary">${escapeHtml(symbolFix.summary)}</div>
        </div>
      </div>
      <div class="csf-pairs">${pairsHtml}</div>
      <div class="csf-controls">
        <label class="small csf-scope-label">
          <span>Ambito</span>
          <select class="input csf-scope-select">
            <option value="lesson" ${cardState.scope === "lesson" ? "selected" : ""}>Solo questa lezione</option>
            <option value="in_corso" ${cardState.scope === "in_corso" ? "selected" : ""}>Lezioni in corso</option>
            <option value="all" ${cardState.scope === "all" ? "selected" : ""}>Tutto il corso</option>
          </select>
        </label>
        <label class="small csf-not-check">
          <input type="checkbox" class="csf-notation-toggle" ${cardState.includeNotation ? "checked" : ""} />
          <span>Includi <code>_notazione.md</code></span>
        </label>
      </div>
      ${previewHtml}
      <div class="csf-actions">
        <button type="button" class="btn btn-success btn-sm csf-apply-btn" ${canApply ? "" : "disabled"}>
          ${cardState.applying ? "Applicazione..." : `✓ Conferma e applica (${totalMatches})`}
        </button>
        <button type="button" class="btn btn-ghost btn-sm csf-dismiss-btn" ${cardState.applying ? "disabled" : ""}>Ignora</button>
      </div>
    `;

    card.querySelectorAll('input[data-pair-idx]').forEach((cb) => {
      cb.addEventListener("change", () => {
        const idx = Number(cb.dataset.pairIdx);
        if (cb.checked) cardState.disabledIndexes.delete(idx);
        else cardState.disabledIndexes.add(idx);
        fetchPreview();
      });
    });
    card.querySelector(".csf-scope-select")?.addEventListener("change", (e) => {
      cardState.scope = e.target.value;
      fetchPreview();
    });
    card.querySelector(".csf-notation-toggle")?.addEventListener("change", (e) => {
      cardState.includeNotation = Boolean(e.target.checked);
      fetchPreview();
    });
    card.querySelector(".csf-apply-btn")?.addEventListener("click", () => applyFixes());
    card.querySelector(".csf-dismiss-btn")?.addEventListener("click", () => {
      cardState.status = "dismissed";
      renderCard();
    });
  }

  renderCard();
  if (cardState.status === "pending" && !cardState.preview && !cardState.loading) {
    fetchPreview();
  }
  return card;
}

function renderChatMessages(opts = { scrollToBottom: true }) {
  const wrap = $("chat-messages");
  if (!wrap) return;
  const c = state.currentLessonDetail?.course;
  wrap.innerHTML = "";
  wrap.classList.remove("is-empty");

  const clearBtn = $("btn-clear-chat");
  if (clearBtn) clearBtn.disabled = state.chatMessages.length === 0;

  const doubtBar = $("chat-doubt-bar");
  const doubtBarMeta = $("chat-doubt-bar-meta");
  const proposeConvBtn = $("btn-propose-patch-conversation");
  const hasStreamingMsg = state.chatMessages.some((m) => m.pending || m.streaming);
  const completedAssistantCount = state.chatMessages.filter(
    (m) => m.role === "assistant" && !m.pending && !m.streaming && (m.content || "").trim()
  ).length;
  const userTurnCount = state.chatMessages.filter((m) => m.role === "user").length;
  if (doubtBar) {
    doubtBar.classList.toggle("hidden", completedAssistantCount === 0);
  }
  if (doubtBarMeta && completedAssistantCount > 0) {
    doubtBarMeta.textContent =
      userTurnCount === 1
        ? "Dubbio attivo · 1 scambio"
        : `Dubbio attivo · ${userTurnCount} domande`;
  }
  if (proposeConvBtn) {
    proposeConvBtn.disabled = completedAssistantCount === 0 || hasStreamingMsg;
  }

  if (state.chatMessages.length === 0) {
    renderChatEmptyState(wrap);
    renderChatQuestionsIndex();
    updateChatScrollBottomBtn();
    syncChatComposerState();
    window.TeoCompanion?.renderPatchPanel?.();
    return;
  }

  let qNum = 0;
  for (const m of state.chatMessages) {
    const article = document.createElement("article");
    const isStreaming = Boolean(m.pending || m.streaming);
    article.className =
      `chat-msg ${m.role}` + (m.is_doubt ? " flagged" : "") + (isStreaming ? " is-streaming" : "");
    if (m.tempId) article.dataset.tempId = m.tempId;
    if (m.id) article.dataset.msgId = m.id;

    if (m.role === "user") {
      qNum += 1;
      article.dataset.qNum = String(qNum);
      const flaggedChip = m.is_doubt ? '<span class="chat-flagged-chip">★ Punto critico</span>' : "";
      article.innerHTML = `
        <div class="chat-user-bubble">
          <div class="chat-user-bubble-head">
            <span class="chat-question-pill">Domanda ${qNum}</span>
            ${flaggedChip}
          </div>
          <div class="markdown-body">${renderMarkdownWithMath(m.content, c?.obsidian_folder)}</div>
        </div>
        <div class="chat-user-actions"></div>
      `;
      const actions = article.querySelector(".chat-user-actions");
      actions.appendChild(buildCopyActionButton(m.content));
      actions.appendChild(buildFlagActionButton(m));
      enhanceChatCodeBlocks(article);
    } else {
      const modelLabel = formatChatModelLabel(m.model);
      const flaggedChip = m.is_doubt ? '<span class="chat-flagged-chip">★ Punto critico</span>' : "";
      const thinkingHtml = m.pending
        ? `<div class="chat-thinking-pill quiz-pending"><span class="spinner"></span><span>Elaborazione risposta...</span></div>`
        : m.thinkingSummary
        ? `<div class="chat-thinking-pill done-chip"><span>${escapeHtml(m.thinkingSummary)}</span></div>`
        : "";
      const parsedMsg = m.pending ? { cleanText: "", symbolFix: null } : parseSymbolFixFromMessage(m.content);
      const bodyHtml = m.pending ? "" : renderMarkdownWithMath(parsedMsg.cleanText, c?.obsidian_folder);
      article.innerHTML = `
        <div class="chat-avatar" aria-hidden="true">
          <img src="/static/teo-icon.svg" alt="" width="28" height="28" />
        </div>
        <div class="chat-assistant-col">
          <div class="chat-assistant-meta">
            <span class="chat-assistant-name">Teo</span>
            <span class="chat-model-tag">${escapeHtml(modelLabel)}</span>
            ${flaggedChip}
          </div>
          ${thinkingHtml}
          <div class="chat-assistant-body markdown-body">${bodyHtml}</div>
          <div class="chat-symbol-fix-slot"></div>
          <div class="chat-msg-actions ${isStreaming ? "hidden" : ""}"></div>
        </div>
      `;
      const fixSlot = article.querySelector(".chat-symbol-fix-slot");
      if (!isStreaming && parsedMsg.symbolFix && state.currentLessonDetail?.lesson?.id && fixSlot) {
        fixSlot.appendChild(buildSymbolFixCard(m, parsedMsg.symbolFix, state.currentLessonDetail.lesson.id));
      }
      const actions = article.querySelector(".chat-msg-actions");
      actions.appendChild(buildCopyActionButton(parsedMsg.cleanText || m.content));
      actions.appendChild(buildFlagActionButton(m));
      if (m.id && window.TeoCompanion?.proposePatch) {
        const patchBtn = document.createElement("button");
        patchBtn.type = "button";
        patchBtn.className = "chat-patch-btn";
        patchBtn.textContent = "⊕ Patch solo da qui";
        patchBtn.title = "Genera una patch solo da questa singola risposta (ignora il resto della chat)";
        patchBtn.onclick = () => window.TeoCompanion.proposePatch({ message_id: m.id, scope: "message" });
        actions.appendChild(patchBtn);
      }
      if (Number(m.tokens) > 0) {
        const tokSpan = document.createElement("span");
        tokSpan.className = "chat-tokens-meta";
        tokSpan.textContent = `${formatCompactCount(m.tokens)} token`;
        actions.appendChild(tokSpan);
      }
      if (!m.pending) enhanceChatCodeBlocks(article);
    }

    wrap.appendChild(article);
  }

  renderChatQuestionsIndex();
  if (opts.scrollToBottom !== false) {
    wrap.scrollTop = wrap.scrollHeight;
  }
  updateChatScrollBottomBtn();
  updateActiveChatQuestion();
  syncChatComposerState();
  window.TeoCompanion?.renderPatchPanel?.();
}

function renderDoubtsList() {
  const wrap = $("doubts-list");
  if (!wrap) return;
  const pendingCount = (state.doubts || []).filter((x) => !x.integrated).length;
  const totalCount = (state.doubts || []).length;

  const tabCountEl = $("tab-doubts-count");
  if (tabCountEl) tabCountEl.textContent = String(pendingCount);
  const pillCountEl = $("chat-doubts-pill-count");
  if (pillCountEl) pillCountEl.textContent = String(pendingCount);
  const toggleBtn = $("btn-toggle-doubts");
  if (toggleBtn) toggleBtn.classList.toggle("has-pending", pendingCount > 0);
  const integrateBtn = $("btn-integrate-doubts");
  if (integrateBtn) integrateBtn.classList.toggle("has-pending", pendingCount > 0);

  const summaryEl = $("doubts-drawer-summary");
  if (summaryEl) {
    if (pendingCount > 0) {
      summaryEl.textContent = `${pendingCount} da integrare`;
      summaryEl.className = "badge badge-warning";
    } else if (totalCount > 0) {
      summaryEl.textContent = "Tutti integrati";
      summaryEl.className = "badge badge-success";
    } else {
      summaryEl.textContent = "Nessuno";
      summaryEl.className = "badge badge-muted";
    }
  }

  const manualDetails = $("doubt-manual-details");
  if (manualDetails && totalCount === 0) {
    manualDetails.open = true;
  }

  wrap.innerHTML = "";
  if (totalCount === 0) {
    wrap.innerHTML =
      '<div class="doubts-empty">Nessun punto critico salvato.<br/>Clicca <strong>☆ Segna difficoltà</strong> su un messaggio in chat oppure aggiungine uno manualmente qui sotto.</div>';
    return;
  }

  const sourceLabels = { chat: "Chat", quiz: "Quiz", manual: "Manuale" };

  for (const d of state.doubts) {
    const el = document.createElement("div");
    el.className = "doubt-item" + (d.integrated ? " integrated" : "");
    const srcLabel = sourceLabels[d.source] || d.source || "Nota";
    el.innerHTML = `
      <div class="doubt-item-head">
        <span class="doubt-item-topic">${escapeHtml(d.topic)}</span>
        <span class="badge ${d.integrated ? "badge-success" : "badge-warning"}">
          ${d.integrated ? "Integrato" : "Da integrare"}
        </span>
      </div>
      <div class="doubt-item-detail" title="Clicca per espandere o ridurre">${escapeHtml(d.detail)}</div>
      <div class="doubt-item-foot">
        <span class="doubt-source-pill">${escapeHtml(srcLabel)}</span>
        <div class="row-gap">
          ${!d.integrated ? '<button type="button" class="chat-patch-btn btn-doubt-patch">⊕ Patch</button>' : ""}
          <button type="button" class="btn btn-danger-ghost btn-xs btn-doubt-del">Elimina</button>
        </div>
      </div>
    `;
    const detailEl = el.querySelector(".doubt-item-detail");
    detailEl.onclick = () => detailEl.classList.toggle("expanded");
    el.querySelector(".btn-doubt-patch")?.addEventListener("click", () => {
      window.TeoCompanion?.proposePatch({ doubt_ids: [d.id] });
    });
    el.querySelector(".btn-doubt-del").onclick = async () => {
      try {
        await api(`/api/doubts/${d.id}`, { method: "DELETE" });
        state.doubts = state.doubts.filter((x) => x.id !== d.id);
        if (state.currentLessonDetail) {
          state.currentLessonDetail.doubts = state.doubts;
        }
        renderDoubtsList();
        toast("Punto critico rimosso");
      } catch (err) {
        toast(err.message, "err");
      }
    };
    wrap.appendChild(el);
  }
}

function openClearChatModal() {
  if (!state.currentLessonDetail || state.chatMessages.length === 0) return;
  const lid = state.currentLessonDetail.lesson.id;
  const wrap = document.createElement("div");
  wrap.innerHTML = `
    <p style="margin:0;">
      Dubbio chiarito? Svuotando la chat liberi lo spazio per iniziare una nuova conversazione su un altro dubbio. I <strong>punti critici</strong> salvati restano intatti.
    </p>
    <div class="row-gap" style="justify-content:flex-end; margin-top:14px;">
      <button type="button" id="btn-cancel-clear-chat" class="btn btn-ghost btn-sm">Annulla</button>
      <button type="button" id="btn-confirm-clear-chat" class="btn btn-primary btn-sm">✓ Pulisci e inizia nuovo dubbio</button>
    </div>
  `;
  openModal("Dubbio risolto · Nuova chat", wrap);
  wrap.querySelector("#btn-cancel-clear-chat").onclick = closeModal;
  wrap.querySelector("#btn-confirm-clear-chat").onclick = async () => {
    const confirmBtn = wrap.querySelector("#btn-confirm-clear-chat");
    setButtonLoading(confirmBtn, true, "Pulizia...");
    try {
      await api(`/api/lessons/${lid}/chat`, { method: "DELETE" });
      state.chatMessages = [];
      if (state.currentLessonDetail?.lesson?.id === lid) {
        state.currentLessonDetail.chat_messages = [];
      }
      closeModal();
      renderChatMessages();
      toast("Chat pulita: pronto per un nuovo dubbio");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(confirmBtn, false);
    }
  };
}

async function sendChatMessage(e) {
  e.preventDefault();
  if (!state.currentLessonDetail) return;
  const lid = state.currentLessonDetail.lesson.id;
  const jobKey = `chat:${lid}`;
  if (state.activeJobs.has(jobKey)) return;
  const ta = $("chat-input");
  const text = ta.value.trim();
  if (!text) return;
  const c = state.currentLessonDetail.course;
  const model = $("chat-model-select").value;

  ta.value = "";
  autoResizeChatInput();
  const chatStartedAt = Date.now();
  let chatPhase = "starting";
  let chatThinkingTokens = 0;
  let thinkingElapsedOnFirstDelta = 0;
  let acc = "";

  const tempId = `chat_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  const tempUserId = `user_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  const tempUser = { id: 0, tempId: tempUserId, role: "user", content: text, is_doubt: 0, model };
  const tempAssistant = {
    id: 0,
    tempId,
    role: "assistant",
    content: "",
    pending: true,
    streaming: true,
    is_doubt: 0,
    model,
    tokens: 0,
    thinkingSummary: "",
  };

  const updateChatProgress = () => {
    const elapsed = formatElapsedIt((Date.now() - chatStartedAt) / 1000);
    if (tempAssistant.pending) {
      const label =
        chatPhase === "thinking"
          ? "Ragionamento in corso..."
          : "Elaborazione risposta...";
      const metaParts = [];
      if (chatThinkingTokens > 0) metaParts.push(`${formatCompactCount(chatThinkingTokens)} token`);
      metaParts.push(elapsed);
      setJobProgress(jobKey, { detail: chatPhase === "thinking" ? "Ragionamento" : "Attesa" });
      if (isCurrentLesson(lid)) {
        const msgEl = $("chat-messages")?.querySelector(`.chat-msg[data-temp-id="${tempId}"]`);
        const pendingEl = msgEl?.querySelector(".chat-thinking-pill");
        if (pendingEl) {
          pendingEl.innerHTML = `<span class="spinner"></span><span>${escapeHtml(label)}</span><span class="chat-thinking-meta">${escapeHtml(metaParts.join(" · "))}</span>`;
        }
      }
    } else {
      setJobProgress(jobKey, { detail: `Scrittura · ${formatCompactCount(acc.length)} car.` });
    }
  };

  const controller = startJob(jobKey, "Risposta chat...", { onTick: updateChatProgress });
  state.chatMessages.push(tempUser, tempAssistant);
  renderChatMessages({ scrollToBottom: true });
  updateChatProgress();
  syncChatComposerState();

  const renderer = createThrottledRenderer(() => {
    if (!isCurrentLesson(lid)) return;
    const container = $("chat-messages");
    const msgEl = container?.querySelector(`.chat-msg[data-temp-id="${tempId}"]`);
    const targetBody = msgEl?.querySelector(".chat-assistant-body");
    if (targetBody) {
      const thinkingEl = msgEl.querySelector(".chat-thinking-pill");
      if (thinkingEl && !thinkingEl.classList.contains("done-chip")) {
        if (tempAssistant.thinkingSummary) {
          thinkingEl.className = "chat-thinking-pill done-chip";
          thinkingEl.innerHTML = `<span>${escapeHtml(tempAssistant.thinkingSummary)}</span>`;
        } else {
          thinkingEl.remove();
        }
      }
      targetBody.innerHTML = renderMarkdownWithMath(acc, c.obsidian_folder);
      smartScrollToBottom(container);
      updateChatScrollBottomBtn();
    }
  }, 160);

  try {
    await streamSSE(
      `/api/lessons/${lid}/chat`,
      { message: text, model },
      {
        signal: controller.signal,
        onEvent(ev) {
          if (ev.type === "user_saved") {
            tempUser.id = ev.user_message_id;
            const userEl = $("chat-messages")?.querySelector(`.chat-msg[data-temp-id="${tempUserId}"]`);
            if (userEl) {
              userEl.dataset.msgId = tempUser.id;
              const flagBtn = userEl.querySelector(".btn-flag-msg");
              if (flagBtn) flagBtn.classList.remove("hidden");
            }
          } else if (ev.type === "progress") {
            if (Number(ev.thinking_tokens) > 0) chatThinkingTokens = Number(ev.thinking_tokens);
            if (tempAssistant.pending) {
              chatPhase = ev.phase || chatPhase;
              updateChatProgress();
            }
          } else if (ev.type === "delta") {
            if (tempAssistant.pending) {
              tempAssistant.pending = false;
              thinkingElapsedOnFirstDelta = Math.floor((Date.now() - chatStartedAt) / 1000);
              if (chatPhase === "thinking" && (thinkingElapsedOnFirstDelta >= 1 || chatThinkingTokens > 0)) {
                const parts = [`Ragionamento · ${formatElapsedIt(thinkingElapsedOnFirstDelta)}`];
                if (chatThinkingTokens > 0) parts.push(`${formatCompactCount(chatThinkingTokens)} token`);
                tempAssistant.thinkingSummary = parts.join(" · ");
              }
            }
            chatPhase = "writing";
            acc += ev.text;
            tempAssistant.content = acc;
            updateChatProgress();
            renderer.schedule();
          } else if (ev.type === "error") {
            throw new Error(ev.message);
          } else if (ev.type === "done") {
            renderer.cancel();
            tempAssistant.pending = false;
            tempAssistant.streaming = false;
            tempAssistant.id = ev.assistant_message_id;
            tempAssistant.content = ev.content;
            tempAssistant.tokens = Number(ev.usage?.total_tokens || 0);
            if (isCurrentLesson(lid)) {
              const container = $("chat-messages");
              const nearBottom = container
                ? container.scrollHeight - container.scrollTop - container.clientHeight < 180
                : true;
              const prevScroll = container ? container.scrollTop : 0;
              renderChatMessages({ scrollToBottom: nearBottom });
              if (!nearBottom && container) container.scrollTop = prevScroll;
            } else {
              toast("Risposta chat pronta!");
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
      if (isCurrentLesson(lid)) renderChatMessages({ scrollToBottom: true });
      toast(err.message, "err");
    } else if (isCurrentLesson(lid)) {
      tempAssistant.content = acc || "*Risposta interrotta.*";
      renderChatMessages({ scrollToBottom: true });
    }
  } finally {
    endJob(jobKey);
    if (isCurrentLesson(lid)) syncChatComposerState();
  }
}

async function integrateDoubtsIntoNote() {
  if (!state.currentLessonDetail) return;
  const lid = state.currentLessonDetail.lesson.id;
  const jobKey = `doubts:${lid}`;
  if (state.activeJobs.has(jobKey)) return;
  const model = $("theory-model-select").value;
  const btn = $("btn-integrate-doubts");
  let doubtPhase = "starting";
  let doubtThinkingTokens = 0;
  let doubtAcc = "";
  let doubtGotDelta = false;
  let lastDoubtUiAt = 0;

  const updateDoubtsProgress = () => {
    const parts = [];
    if (doubtPhase === "thinking") {
      parts.push("Ragionamento");
      if (doubtThinkingTokens > 0) parts.push(`${formatCompactCount(doubtThinkingTokens)} token`);
    } else if (doubtPhase === "repair_svg") {
      parts.push("Riparazione SVG");
    } else if (doubtPhase === "writing") {
      const art = inspectStreamingArtifacts(doubtAcc);
      parts.push(art.activeFileName ? `Allegato: ${art.activeFileName}` : "Scrittura");
      if (doubtAcc.length > 0) parts.push(`${formatCompactCount(doubtAcc.length)} car.`);
      if (art.completedSvgs > 0) parts.push(`${art.completedSvgs} SVG`);
    } else {
      parts.push("Elaborazione");
    }
    setJobProgress(jobKey, { detail: parts.join(" · ") });
  };

  const controller = startJob(jobKey, "Integrazione dubbi nella nota...", {
    onTick: updateDoubtsProgress,
  });
  setButtonLoading(btn, true, "Integrazione in corso...");
  updateDoubtsProgress();

  try {
    await streamSSE(
      `/api/lessons/${lid}/integrate-doubts`,
      { model, save_to_obsidian: true },
      {
        signal: controller.signal,
        onEvent(ev) {
          if (ev.type === "status") {
            if (ev.message && ev.message.toLowerCase().includes("svg")) {
              doubtPhase = "repair_svg";
              updateDoubtsProgress();
              toast(ev.message);
            }
          } else if (ev.type === "progress") {
            if (Number(ev.thinking_tokens) > 0) doubtThinkingTokens = Number(ev.thinking_tokens);
            if (!doubtGotDelta && doubtPhase !== "repair_svg") {
              doubtPhase = ev.phase || doubtPhase;
            }
            updateDoubtsProgress();
          } else if (ev.type === "delta") {
            const first = !doubtGotDelta;
            doubtGotDelta = true;
            doubtPhase = "writing";
            doubtAcc += ev.text;
            const now = performance.now();
            if (first || now - lastDoubtUiAt >= 250) {
              lastDoubtUiAt = now;
              updateDoubtsProgress();
            }
          } else if (ev.type === "error") {
            throw new Error(ev.message);
          } else if (ev.type === "done") {
            if (isCurrentLesson(lid)) {
              state.currentLessonDetail.lesson = ev.lesson;
              state.currentLessonDetail.missing_attachments = Array.isArray(ev.missing_attachments)
                ? ev.missing_attachments
                : [];
            }
            const msg = ev.obsidian?.updated_existing
              ? `Punti critici integrati e aggiornati su ${ev.obsidian.rel_path}!`
              : "Punti critici integrati nella nota e salvati su Obsidian!";
            toast(msg);
          }
        },
      }
    );
    if (isCurrentLesson(lid)) await openLesson(lid, "theory");
  } catch (err) {
    if (err.name !== "AbortError") toast(err.message, "err");
  } finally {
    endJob(jobKey);
    if (isCurrentLesson(lid)) setButtonLoading(btn, false);
  }
}

// ---------------------------------------------------------------------------
// Interactive Quizzes
// ---------------------------------------------------------------------------

function renderQuizzes() {
  const listWrap = $("quiz-list");
  const bestBadge = $("quiz-best-badge");
  listWrap.innerHTML = "";
  if (state.quizzes.length === 0) {
    if (bestBadge) bestBadge.classList.add("hidden");
    listWrap.innerHTML = '<div class="muted small">Nessun quiz ancora generato.</div>';
    $("quiz-runner").innerHTML = '<div class="quiz-v2-empty muted">Premi <strong>Genera Nuovo Quiz</strong> nella colonna a sinistra per metterti alla prova su questa lezione.</div>';
    return;
  }

  let bestPct = -1;
  for (const q of state.quizzes) {
    for (const att of q.attempts || []) {
      if (att.total > 0) {
        const pct = Math.round((att.score / att.total) * 100);
        if (pct > bestPct) bestPct = pct;
      }
    }
  }
  if (bestBadge) {
    if (bestPct >= 0) {
      bestBadge.textContent = `Migliore: ${bestPct}%`;
      bestBadge.className = bestPct >= 75 ? "badge badge-success" : "badge badge-accent";
    } else {
      bestBadge.classList.add("hidden");
    }
  }

  for (const q of state.quizzes) {
    const last = q.attempts?.[0];
    const lastPct = last && last.total > 0 ? Math.round((last.score / last.total) * 100) : null;
    const scoreBadge = last
      ? `<span class="badge ${lastPct >= 75 ? "badge-success" : lastPct >= 50 ? "badge-warning" : "badge-danger"}">${last.score}/${last.total} · ${lastPct}%</span>`
      : `<span class="badge badge-accent">Da completare</span>`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "quiz-list-item quiz-v2-hist-item" + (q.id === state.activeQuizId ? " active" : "");
    btn.innerHTML = `
      <div class="quiz-v2-hist-top">
        <span class="quiz-v2-hist-title">${escapeHtml(q.title)}</span>
        ${scoreBadge}
      </div>
      <div class="quiz-v2-hist-meta">
        <span>${q.questions.length} dom.</span>
        ${q.model ? `<span>· ${escapeHtml(q.model)}</span>` : ""}
      </div>
    `;
    btn.onclick = () => {
      state.activeQuizId = q.id;
      state.activeQuizResult = null;
      state.quizQaMessages = [];
      renderQuizzes();
    };
    listWrap.appendChild(btn);
  }

  const active = state.quizzes.find((q) => q.id === state.activeQuizId) || state.quizzes[0];
  renderQuizRunner(active);
}

function buildAttemptResultFromSaved(quiz, attempt) {
  if (!quiz || !attempt || !Array.isArray(attempt.answers)) return null;
  return {
    attempt_id: attempt.id,
    score: attempt.score,
    total: attempt.total,
    details: quiz.questions.map((q, idx) => {
      const chosen = attempt.answers[idx];
      const correct = Number(q.correct_index);
      return {
        index: idx,
        chosen,
        correct_index: correct,
        is_correct: chosen === correct,
        explanation: q.explanation || "",
        topic: q.topic || "",
        question: q.question || "",
      };
    }),
  };
}

function renderQuizQaMessages(courseFolder) {
  const wrap = $("quiz-qa-list");
  if (!wrap) return;
  wrap.innerHTML = "";
  if (state.quizQaMessages.length === 0) {
    wrap.innerHTML =
      '<div class="muted small">Chiedi un chiarimento su una risposta sbagliata o usa i pulsanti rapidi qui sopra.</div>';
    return;
  }
  for (const m of state.quizQaMessages) {
    const item = document.createElement("div");
    item.className = `quiz-qa-item ${m.role}`;
    const header =
      m.role === "user"
        ? `<strong>Tu</strong>`
        : `<div class="row-gap" style="justify-content:space-between;">
             <strong>Tutor (${escapeHtml(m.model || "AI")})</strong>
             <button class="btn btn-secondary btn-sm btn-save-qa-doubt">Salva nei dubbi della nota</button>
           </div>`;
    const bodyHtml = m.pending
      ? `<div class="quiz-pending"><span class="spinner"></span> Elaborazione della spiegazione in corso con ${escapeHtml(m.model || "AI")}...</div>`
      : renderMarkdownWithMath(m.content, courseFolder);
    item.innerHTML = `
      <div class="quiz-qa-top">${header}</div>
      <div class="markdown-body">${bodyHtml}</div>
    `;
    const saveBtn = item.querySelector(".btn-save-qa-doubt");
    if (saveBtn) {
      if (m.pending) saveBtn.classList.add("hidden");
      saveBtn.onclick = async () => {
        const lid = state.currentLessonDetail.lesson.id;
        await api(`/api/lessons/${lid}/doubts`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            topic: m.topic || "Chiarimento quiz",
            detail: m.content.slice(0, 2000),
            source: "quiz",
          }),
        });
        saveBtn.disabled = true;
        saveBtn.textContent = "Salvato nei dubbi!";
        const detail = await api(`/api/lessons/${lid}`);
        state.doubts = detail.doubts || [];
        $("tab-doubts-count").textContent = state.doubts.filter((x) => !x.integrated).length;
        renderDoubtsList();
        toast("Chiarimento aggiunto ai dubbi della nota");
      };
    }
    wrap.appendChild(item);
  }
  wrap.scrollTop = wrap.scrollHeight;
}

function setQuizAskButtonsDisabled(disabled, triggerBtn = null) {
  const buttons = [
    $("btn-explain-all-wrong"),
    $("btn-quiz-recap"),
    $("btn-quiz-ask"),
    ...document.querySelectorAll(".btn-explain-q"),
  ].filter(Boolean);
  for (const b of buttons) {
    b.disabled = disabled;
    if (disabled && b === triggerBtn) {
      b.dataset.origHtml = b.innerHTML;
      b.innerHTML = '<span class="spinner"></span> Generazione...';
    } else if (!disabled && b.dataset.origHtml) {
      b.innerHTML = b.dataset.origHtml;
      delete b.dataset.origHtml;
    }
  }
}

async function askQuizFollowup(quiz, questionText, questionIndex = null, triggerBtn = null) {
  if (!quiz || !state.activeQuizResult) return;
  const jobKey = `quiz_ask:${quiz.id}`;
  if (state.activeJobs.has(jobKey)) return;
  const text = String(questionText || "").trim();
  if (!text) return;

  const lid = state.currentLessonDetail?.lesson?.id;
  const model = $("quiz-ask-model")?.value || getSavedModel("quiz_ask_model");
  const courseFolder = state.currentLessonDetail?.course?.obsidian_folder || "";

  const qaStartedAt = Date.now();
  let qaPhase = "starting";
  let qaThinkingTokens = 0;
  let acc = "";
  let gotFirstDelta = false;
  let lastQaUiAt = 0;

  const updateQuizQaProgress = () => {
    const elapsed = formatElapsedIt((Date.now() - qaStartedAt) / 1000);
    let labelHtml = `Richiesta inviata — elaborazione con <strong>${escapeHtml(model)}</strong>...`;
    const detailParts = [];
    const metaParts = [];

    if (qaPhase === "thinking") {
      labelHtml = `Ragionamento in corso con <strong>${escapeHtml(model)}</strong>...`;
      detailParts.push("Ragionamento");
      if (qaThinkingTokens > 0) {
        const tokLabel = `${formatCompactCount(qaThinkingTokens)} token`;
        metaParts.push(tokLabel);
        detailParts.push(tokLabel);
      }
    } else if (qaPhase === "writing") {
      labelHtml = "Generazione risposta in corso...";
      detailParts.push("Scrittura");
      if (acc.length > 0) {
        const charLabel = `${formatCompactCount(acc.length)} car.`;
        metaParts.push(charLabel);
        detailParts.push(charLabel);
      }
    } else {
      detailParts.push("Elaborazione");
    }

    metaParts.push(elapsed);
    const metaText = metaParts.join(" · ");
    setJobProgress(jobKey, { detail: detailParts.join(" · ") });
    if (statusEl && isCurrentLesson(lid) && state.activeQuizId === quiz.id) {
      statusEl.className = "status-banner quiz-ask-status";
      statusEl.innerHTML = `<span class="spinner"></span> <span>${labelHtml}</span><span class="progress-meta">${escapeHtml(metaText)}</span>`;
    }
  };

  const controller = startJob(jobKey, "Spiegazione quiz...", { onTick: updateQuizQaProgress });
  setQuizAskButtonsDisabled(true, triggerBtn);

  const statusEl = $("quiz-ask-status");
  updateQuizQaProgress();
  toast("Richiesta inviata, generazione in corso...");

  const topicLabel =
    questionIndex !== null && quiz.questions[questionIndex]
      ? quiz.questions[questionIndex].topic || `Domanda ${questionIndex + 1}`
      : `Quiz: ${quiz.title}`;
  const userMsg = { role: "user", content: text, model };
  const assistantMsg = { role: "assistant", content: "", pending: true, model, topic: topicLabel };
  state.quizQaMessages.push(userMsg, assistantMsg);
  renderQuizQaMessages(courseFolder);

  document.querySelector(".quiz-followup-box")?.scrollIntoView({ behavior: "smooth", block: "nearest" });

  const renderer = createThrottledRenderer(() => {
    if (!isCurrentLesson(lid) || state.activeQuizId !== quiz.id) return;
    const qaList = $("quiz-qa-list");
    const bodies = qaList?.querySelectorAll(".quiz-qa-item .markdown-body");
    const last = bodies?.[bodies.length - 1];
    if (last) {
      last.innerHTML = renderMarkdownWithMath(acc, courseFolder);
      smartScrollToBottom(qaList);
    }
  }, 180);

  try {
    await streamSSE(
      `/api/quizzes/${quiz.id}/ask`,
      {
        question: text,
        attempt_id: state.activeQuizResult.attempt_id,
        question_index: questionIndex,
        model,
      },
      {
        signal: controller.signal,
        onEvent(ev) {
          if (ev.type === "user_saved" && statusEl && isCurrentLesson(lid)) {
            updateQuizQaProgress();
          } else if (ev.type === "progress") {
            if (Number(ev.thinking_tokens) > 0) qaThinkingTokens = Number(ev.thinking_tokens);
            if (!gotFirstDelta) {
              qaPhase = ev.phase || qaPhase;
              updateQuizQaProgress();
            }
          } else if (ev.type === "delta") {
            const first = !gotFirstDelta;
            if (first) {
              gotFirstDelta = true;
              assistantMsg.pending = false;
            }
            qaPhase = "writing";
            acc += ev.text;
            assistantMsg.content = acc;
            const now = performance.now();
            if (first || now - lastQaUiAt >= 250) {
              lastQaUiAt = now;
              updateQuizQaProgress();
            }
            renderer.schedule();
          } else if (ev.type === "error") {
            throw new Error(ev.message);
          } else if (ev.type === "done") {
            renderer.cancel();
            assistantMsg.pending = false;
            assistantMsg.content = ev.content;
            if (isCurrentLesson(lid) && state.activeQuizId === quiz.id) {
              renderQuizQaMessages(courseFolder);
              const chatInput = $("quiz-ask-input");
              if (chatInput) chatInput.value = "";
              if (statusEl) {
                const tok = ev.usage?.total_tokens ? ` · ${ev.usage.total_tokens} token` : "";
                statusEl.className = "status-banner quiz-ask-status";
                statusEl.textContent = `Spiegazione completata${tok}`;
              }
            } else {
              toast("Spiegazione del quiz pronta!");
            }
          }
        },
      }
    );
  } catch (err) {
    renderer.cancel();
    if (err.name !== "AbortError") {
      assistantMsg.pending = false;
      assistantMsg.content = `Errore durante la generazione: ${err.message}`;
      if (isCurrentLesson(lid) && state.activeQuizId === quiz.id) {
        renderQuizQaMessages(courseFolder);
        if (statusEl) {
          statusEl.className = "status-banner quiz-ask-status error";
          statusEl.textContent = `Errore: ${err.message}`;
        }
      }
      toast(err.message, "err");
    }
  } finally {
    endJob(jobKey);
    if (isCurrentLesson(lid) && state.activeQuizId === quiz.id) {
      setQuizAskButtonsDisabled(false);
    }
  }
}

function renderQuizRunner(quiz) {
  const runner = $("quiz-runner");
  if (!quiz) return;
  const c = state.currentLessonDetail?.course;
  const res = state.activeQuizResult;
  const lastAttempt = quiz.attempts?.[0];

  let html = `<div class="quiz-v2-head">
    <div>
      <div class="quiz-v2-kicker">QUIZ INTERATTIVO · ${quiz.questions.length} DOMANDE</div>
      <h3 style="margin:0;">${escapeHtml(quiz.title)}</h3>
    </div>
    ${!res && lastAttempt && Array.isArray(lastAttempt.answers) ? `<button id="btn-review-last-attempt" type="button" class="btn btn-secondary btn-sm">Rivedi ultimo (${lastAttempt.score}/${lastAttempt.total})</button>` : ""}
    ${res ? `<span class="badge ${Math.round((res.score / res.total) * 100) >= 75 ? "badge-success" : "badge-warning"}">${res.score}/${res.total} · ${Math.round((res.score / res.total) * 100)}%</span>` : ""}
  </div>`;
  if (res) {
    const pct = Math.round((res.score / res.total) * 100);
    html += `<div class="status-banner">Punteggio: <strong>${res.score} / ${res.total}</strong> (${pct}%)</div>`;
  }

  const optLetters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";

  quiz.questions.forEach((q, idx) => {
    const detail = res?.details?.[idx];
    html += `<div class="quiz-question-card" data-qidx="${idx}">`;
    html += `<div class="quiz-q-title">${idx + 1}. ${renderMarkdownWithMath(q.question, c?.obsidian_folder)}</div>`;

    q.options.forEach((opt, oidx) => {
      const letter = optLetters[oidx] || String(oidx + 1);
      let optCls = "quiz-option";
      let checked = "";
      let badgeHtml = `<span class="quiz-opt-badge badge-selected">✓ Selezionata</span>`;
      if (detail) {
        optCls += " locked";
        const isChosen = oidx === detail.chosen;
        const isRight = oidx === detail.correct_index;
        if (isChosen) checked = "checked";
        if (isRight && isChosen) {
          optCls += " correct";
          badgeHtml = `<span class="quiz-opt-badge badge-correct">✓ La tua scelta · Corretta</span>`;
        } else if (isRight) {
          optCls += " correct";
          badgeHtml = `<span class="quiz-opt-badge badge-correct">✓ Risposta corretta</span>`;
        } else if (isChosen) {
          optCls += " wrong";
          badgeHtml = `<span class="quiz-opt-badge badge-wrong">✕ La tua scelta</span>`;
        } else {
          badgeHtml = "";
        }
      }
      html += `
        <label class="${optCls}" data-qidx="${idx}" data-oidx="${oidx}">
          <input type="radio" name="quiz_q_${idx}" value="${oidx}" ${checked} ${detail ? "disabled" : ""} />
          <span class="quiz-opt-letter">${letter}</span>
          <span class="quiz-opt-text">${renderMarkdownWithMath(opt, c?.obsidian_folder)}</span>
          ${badgeHtml}
        </label>
      `;
    });

    if (detail) {
      html += `
        <div class="quiz-explanation">
          <strong>${detail.is_correct ? "Corretta" : "Da rivedere"} (${escapeHtml(detail.topic)})</strong>
          <div>${renderMarkdownWithMath(detail.explanation, c?.obsidian_folder)}</div>
          <div class="row-gap wrap" style="margin-top:8px;">
            <button class="btn btn-primary btn-sm btn-explain-q" data-idx="${idx}">Spiegami questa risposta</button>
            ${
              !detail.is_correct
                ? `<button class="btn btn-secondary btn-sm btn-add-quiz-doubt" data-topic="${escapeHtml(detail.topic)}" data-idx="${idx}">Aggiungi ai punti critici della nota</button>`
                : ""
            }
          </div>
        </div>
      `;
    }
    html += `</div>`;
  });

  if (!res) {
    html += `
      <div class="quiz-submit-bar">
        <span id="quiz-progress-text" class="quiz-progress-text">Risposte selezionate: <strong>0 / ${quiz.questions.length}</strong></span>
        <button id="btn-submit-quiz" class="btn btn-primary">Verifica Risposte</button>
      </div>
    `;
  } else {
    html += `<button id="btn-retry-quiz" class="btn btn-secondary">Ripeti Quiz</button>`;
    const savedQuizAskModel = getSavedModel("quiz_ask_model");
    const modelOpts = getModelsWithFallback(savedQuizAskModel)
      .map((m) => {
        const sel = m.id === savedQuizAskModel ? "selected" : "";
        return `<option value="${escapeHtml(m.id)}" ${sel}>${escapeHtml(m.label)}</option>`;
      })
      .join("");
    html += `
      <div class="quiz-followup-box quiz-v2-followup">
        <div class="row-gap" style="justify-content:space-between; flex-wrap:wrap;">
          <h4 style="margin:0;">Chiedi informazioni sul quiz</h4>
          <select id="quiz-ask-model" class="input input-sm">${modelOpts}</select>
        </div>
        <div class="quiz-quick-actions">
          ${res.score < res.total ? `<button id="btn-explain-all-wrong" class="btn btn-primary btn-sm">Spiega tutte le risposte sbagliate</button>` : ""}
          <button id="btn-quiz-recap" class="btn btn-secondary btn-sm">Riepilogo concetti da ripassare</button>
        </div>
        <div id="quiz-ask-status" class="status-banner quiz-ask-status hidden"></div>
        <div id="quiz-qa-list" class="quiz-qa-list"></div>
        <div class="row-gap" style="margin-top:10px;">
          <input id="quiz-ask-input" type="text" class="input input-full" placeholder="Fai una domanda sul quiz (es. 'Perché alla domanda 2 non vale...')" />
          <button id="btn-quiz-ask" class="btn btn-primary btn-sm">Chiedi</button>
        </div>
      </div>
    `;
  }

  runner.innerHTML = html;

  if (!res) {
    const updateQuizSelectionUI = () => {
      let answeredCount = 0;
      quiz.questions.forEach((_, idx) => {
        const card = runner.querySelector(`.quiz-question-card[data-qidx="${idx}"]`);
        if (!card) return;
        const checkedInput = card.querySelector(`input[name="quiz_q_${idx}"]:checked`);
        card.querySelectorAll(".quiz-option").forEach((lbl) => {
          const inp = lbl.querySelector("input");
          lbl.classList.toggle("selected", Boolean(inp && inp.checked));
        });
        if (checkedInput) {
          answeredCount += 1;
          card.classList.add("answered");
          card.classList.remove("missing-answer");
        } else {
          card.classList.remove("answered");
        }
      });
      const prog = $("quiz-progress-text");
      if (prog) {
        prog.innerHTML = `Risposte selezionate: <strong>${answeredCount} / ${quiz.questions.length}</strong>`;
      }
    };
    runner.querySelectorAll('input[type="radio"]').forEach((inp) => {
      inp.addEventListener("change", updateQuizSelectionUI);
    });
  }

  if (res) {
    if ($("quiz-ask-model")) {
      $("quiz-ask-model").onchange = (e) => saveModelPreference("quiz_ask_model", e.target.value);
    }
    renderQuizQaMessages(c?.obsidian_folder || "");
    if ($("btn-explain-all-wrong")) {
      $("btn-explain-all-wrong").onclick = () =>
        askQuizFollowup(
          quiz,
          "Spiegami passo-passo tutte le risposte che ho sbagliato in questo quiz, chiarendo perché la mia risposta è errata e come si ottiene quella corretta.",
          null,
          $("btn-explain-all-wrong")
        );
    }
    if ($("btn-quiz-recap")) {
      $("btn-quiz-recap").onclick = () =>
        askQuizFollowup(
          quiz,
          "In base alle mie risposte in questo quiz, quali concetti chiave dovrei ripassare e quali errori di ragionamento devo evitare?",
          null,
          $("btn-quiz-recap")
        );
    }
    if ($("btn-quiz-ask")) {
      $("btn-quiz-ask").onclick = () =>
        askQuizFollowup(quiz, $("quiz-ask-input").value, null, $("btn-quiz-ask"));
    }
    if ($("quiz-ask-input")) {
      $("quiz-ask-input").onkeydown = (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          askQuizFollowup(quiz, $("quiz-ask-input").value, null, $("btn-quiz-ask"));
        }
      };
    }
    runner.querySelectorAll(".btn-explain-q").forEach((btn) => {
      btn.onclick = () => {
        const idx = Number(btn.dataset.idx);
        askQuizFollowup(
          quiz,
          `Spiegami nel dettaglio la Domanda ${idx + 1}, mostrando tutti i passaggi della soluzione corretta e perché la mia scelta era ${res.details[idx].is_correct ? "giusta" : "sbagliata"}.`,
          idx,
          btn
        );
      };
    });
  }

  if ($("btn-review-last-attempt")) {
    $("btn-review-last-attempt").onclick = () => {
      state.activeQuizResult = buildAttemptResultFromSaved(quiz, lastAttempt);
      state.quizQaMessages = [];
      renderQuizRunner(quiz);
    };
  }

  if ($("btn-submit-quiz")) {
    $("btn-submit-quiz").onclick = async () => {
      const submitBtn = $("btn-submit-quiz");
      const answers = quiz.questions.map((_, idx) => {
        const chosen = runner.querySelector(`input[name="quiz_q_${idx}"]:checked`);
        return chosen ? Number(chosen.value) : -1;
      });
      if (answers.includes(-1)) {
        let firstMissing = null;
        answers.forEach((a, idx) => {
          const card = runner.querySelector(`.quiz-question-card[data-qidx="${idx}"]`);
          if (card) {
            const missing = a === -1;
            card.classList.toggle("missing-answer", missing);
            if (missing && !firstMissing) firstMissing = card;
          }
        });
        firstMissing?.scrollIntoView({ behavior: "smooth", block: "center" });
        toast("Rispondi a tutte le domande evidenziate prima di verificare", "err");
        return;
      }
      setButtonLoading(submitBtn, true, "Verifica...");
      try {
        state.activeQuizResult = await api(`/api/quizzes/${quiz.id}/attempt`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ answers }),
        });
        state.quizQaMessages = [];
        quiz.attempts = [
          { id: state.activeQuizResult.attempt_id, score: state.activeQuizResult.score, total: state.activeQuizResult.total, answers },
          ...(quiz.attempts || []),
        ];
        renderQuizzes();
      } catch (err) {
        toast(err.message, "err");
        setButtonLoading(submitBtn, false);
      }
    };
  }
  if ($("btn-retry-quiz")) {
    $("btn-retry-quiz").onclick = () => {
      state.activeQuizResult = null;
      state.quizQaMessages = [];
      renderQuizRunner(quiz);
    };
  }
  runner.querySelectorAll(".btn-add-quiz-doubt").forEach((btn) => {
    btn.onclick = async () => {
      const idx = Number(btn.dataset.idx);
      const q = quiz.questions[idx];
      await api(`/api/lessons/${state.currentLessonDetail.lesson.id}/doubts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          topic: q.topic || "Domanda quiz errata",
          detail: `Domanda: ${q.question}\nSpiegazione: ${q.explanation}`,
          source: "quiz",
        }),
      });
      btn.disabled = true;
      btn.textContent = "Aggiunto ai dubbi!";
      const detail = await api(`/api/lessons/${state.currentLessonDetail.lesson.id}`);
      state.doubts = detail.doubts || [];
      $("tab-doubts-count").textContent = state.doubts.filter((x) => !x.integrated).length;
      renderDoubtsList();
      toast("Errore aggiunto ai dubbi della lezione");
    };
  });
}

async function generateQuiz() {
  if (!state.currentLessonDetail) return;
  const lesson = state.currentLessonDetail.lesson;
  const lid = lesson.id;
  const jobKey = `quiz:${lid}`;
  if (state.activeJobs.has(jobKey)) {
    toast("Generazione quiz già in corso per questa lezione");
    return;
  }
  const num = Number($("quiz-count-select").value);
  const model = $("quiz-model-select").value;
  const includePrior = $("quiz-include-prior").checked;
  const btn = $("btn-generate-quiz");

  const controller = startJob(jobKey, `Quiz: ${lesson.title.slice(0, 28)}`);
  setButtonLoading(btn, true, "Generazione quiz...");
  $("quiz-runner").innerHTML = `
    <div class="quiz-pending">
      <span class="spinner"></span>
      <span>Generazione di ${num} domande in corso con <strong>${escapeHtml(model)}</strong>... (puoi cambiare scheda o lezione nel frattempo)</span>
    </div>
  `;
  try {
    const res = await api(`/api/lessons/${lid}/quizzes/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model, num_questions: num, include_prior: includePrior }),
      signal: controller.signal,
    });
    if (isCurrentLesson(lid)) {
      state.quizzes.unshift(res.quiz);
      state.activeQuizId = res.quiz.id;
      state.activeQuizResult = null;
      state.quizQaMessages = [];
      $("tab-quizzes-count").textContent = state.quizzes.length;
      renderQuizzes();
    }
    toast(`Quiz pronto (${lesson.title})!`);
  } catch (err) {
    if (err.name !== "AbortError") {
      if (isCurrentLesson(lid)) renderQuizzes();
      toast(err.message, "err");
    } else if (isCurrentLesson(lid)) {
      renderQuizzes();
    }
  } finally {
    endJob(jobKey);
    if (isCurrentLesson(lid)) setButtonLoading(btn, false);
  }
}

// ---------------------------------------------------------------------------
// Modals: Import Obsidian, New Course, New Lesson, Vault Picker, Syllabus, Settings
// ---------------------------------------------------------------------------

async function openImportObsidianModal() {
  try {
    const data = await api("/api/vault/folders");
    const box = document.createElement("div");
    box.innerHTML = `
      <div class="muted small">Vault: ${escapeHtml(data.vault_path)}</div>
      <div class="checkbox-label"><input id="imp-sync-content" type="checkbox" /> Sovrascrivi il testo locale se il corso è già importato</div>
      <div id="imp-folders-list" style="display:flex; flex-direction:column; gap:6px; max-height:360px; overflow-y:auto;"></div>
    `;
    const list = box.querySelector("#imp-folders-list");
    for (const f of data.folders) {
      const row = document.createElement("div");
      row.className = "vault-list-item";
      const countLabel = f.note_count === 0 ? "0 note Markdown (vuota)" : `${f.note_count} note Markdown`;
      row.innerHTML = `
        <div>
          <div style="font-weight:600; font-size:13px;">${escapeHtml(f.label)}</div>
          <div class="muted small">${countLabel}</div>
        </div>
        <button class="btn btn-primary btn-sm">Importa</button>
      `;
      row.querySelector("button").onclick = async (e) => {
        const btn = e.currentTarget;
        setButtonLoading(btn, true, "Importazione...");
        try {
          const syncContent = box.querySelector("#imp-sync-content").checked;
          const res = await api("/api/courses/import-obsidian", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ folder: f.rel_path, sync_content: syncContent }),
          });
          closeModal();
          await loadCoursesAndSelect(res.course.id);
          toast(`Importate ${res.imported_count} lezioni (${res.updated_count} già presenti collegate)`);
        } catch (err) {
          toast(err.message, "err");
          setButtonLoading(btn, false);
        }
      };
      list.appendChild(row);
    }
    openModal("Importa corso da Obsidian", box);
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadCoursesAndSelect(courseId) {
  const coursesRes = await api("/api/courses");
  state.courses = coursesRes.courses || [];
  await selectCourse(courseId);
}

function openNewCourseModal() {
  openModal(
    "Nuovo Corso",
    `
    <label class="small">Nome del corso</label>
    <input id="nc-name" type="text" class="input input-full" placeholder="es. Scienza delle Costruzioni" />
    <label class="small">Cartella relativa nel vault Obsidian (opzionale)</label>
    <input id="nc-folder" type="text" class="input input-full" placeholder="es. Uni/magistrale/strutture_aerospaziali" />
    <label class="small">Descrizione</label>
    <input id="nc-desc" type="text" class="input input-full" placeholder="Note del corso..." />
    <button id="nc-submit" class="btn btn-primary">Crea Corso</button>
  `
  );
  $("nc-submit").onclick = async () => {
    const name = $("nc-name").value.trim();
    if (!name) return toast("Inserisci il nome del corso", "err");
    const res = await api("/api/courses", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name,
        obsidian_folder: $("nc-folder").value.trim(),
        description: $("nc-desc").value.trim(),
      }),
    });
    closeModal();
    await loadCoursesAndSelect(res.course.id);
    toast("Corso creato");
  };
}

function openNewLessonModal() {
  if (!state.currentCourse) return;
  const nextNum = String(state.lessons.length + 1).padStart(3, "0");
  openModal(
    "Nuova Lezione",
    `
    <label class="small">Prefisso numerico (ordine cronologico)</label>
    <input id="nl-prefix" type="text" class="input input-full" value="${nextNum}" />
    <label class="small">Titolo della lezione</label>
    <input id="nl-title" type="text" class="input input-full" placeholder="es. Basi di algebra lineare e applicazioni lineari" />
    <button id="nl-submit" class="btn btn-primary">Crea Lezione</button>
  `
  );
  $("nl-submit").onclick = async () => {
    const title = $("nl-title").value.trim();
    if (!title) return toast("Inserisci un titolo", "err");
    try {
      const res = await api(`/api/courses/${state.currentCourse.id}/lessons`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title,
          number_prefix: $("nl-prefix").value.trim(),
        }),
      });
      closeModal();
      await selectCourse(state.currentCourse.id);
      await openLesson(res.lesson.id, "sources");
      if (res.lesson?.title && res.lesson.title !== title) {
        toast(`Lezione creata come "${res.lesson.title}" (titolo adattato per Obsidian)`);
      } else {
        toast("Lezione creata");
      }
    } catch (err) {
      toast(err.message, "err");
    }
  };
}

async function openVaultNotePickerModal() {
  if (!state.currentLessonDetail) return;
  const lid = state.currentLessonDetail.lesson.id;
  const folder = state.currentLessonDetail.course.obsidian_folder || "";
  const data = await api(`/api/vault/notes?folder=${encodeURIComponent(folder)}&recursive=true`);
  const box = document.createElement("div");
  box.innerHTML = `<input id="vp-filter" type="text" class="input input-full" placeholder="Filtra note..." />
    <div id="vp-list" style="display:flex; flex-direction:column; gap:6px; max-height:380px; overflow-y:auto;"></div>`;

  const renderList = (q) => {
    const list = box.querySelector("#vp-list");
    list.innerHTML = "";
    const filtered = (data.notes || []).filter((n) =>
      `${n.title} ${n.rel_path}`.toLowerCase().includes(q.toLowerCase())
    );
    for (const n of filtered.slice(0, 80)) {
      const item = document.createElement("div");
      item.className = "vault-list-item";
      item.innerHTML = `
        <div>
          <div style="font-weight:600; font-size:13px;">${escapeHtml(n.title)}</div>
          <div class="muted small">${escapeHtml(n.rel_path)}</div>
        </div>
        <button class="btn btn-primary btn-sm">Collega</button>
      `;
      item.querySelector("button").onclick = async () => {
        await api(`/api/lessons/${lid}/sources/link`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ source_type: "obsidian_note", path: n.rel_path, label: n.title }),
        });
        closeModal();
        await openLesson(lid, "sources");
        toast("Nota Obsidian collegata alle fonti");
      };
      list.appendChild(item);
    }
  };
  box.querySelector("#vp-filter").oninput = (e) => renderList(e.target.value);
  renderList("");
  openModal("Seleziona nota Obsidian come fonte", box);
}

async function openCourseNotationModal() {
  if (!state.currentCourse) return;
  const courseId = state.currentCourse.id;
  const courseName = state.currentCourse.name;
  let data;
  try {
    data = await api(`/api/courses/${courseId}/notation`);
  } catch (err) {
    return toast(err.message, "err");
  }

  const defaultTemplate = `# Notazione — ${courseName}\n\n## Convenzioni tipografiche\n\n## Registro simboli\n\n| Simbolo | Significato | Note / Convenzione | Lezione |\n| :--- | :--- | :--- | :--- |\n`;
  let currentMd = (data.notation_md || "").trim() ? data.notation_md : defaultTemplate;
  let currentUpdatedAt = data.notation_updated_at || "";
  let viewMode = "preview";

  const fastModel = getSavedModel("quiz_model") || getSavedModel("fast_model");
  const modelOpts = state.models
    .map((m) => `<option value="${escapeHtml(m.id)}" ${m.id === fastModel ? "selected" : ""}>${escapeHtml(m.label)}</option>`)
    .join("");
  const obsBadgeText = data.obsidian_rel_path
    ? `Obsidian: ${data.obsidian_rel_path}`
    : data.obsidian_folder
    ? `Obsidian: ${data.obsidian_folder}/_notazione.md (verrà creato al salvataggio)`
    : "Solo locale (nessuna cartella Obsidian collegata)";
  const updatedText = currentUpdatedAt
    ? `Ultimo aggiornamento: ${currentUpdatedAt.replace("T", " ").slice(0, 16)} UTC`
    : "Non ancora salvata";
  const autoObsDefault = state.settings.auto_save_obsidian === "true" && Boolean(data.obsidian_folder);
  const lessonsWithContent = (data.lessons || []).filter((l) => l.has_content);
  const regenCount = lessonsWithContent.filter((l) => l.is_regenerated).length;

  const lessonRowsHtml = lessonsWithContent.length
    ? lessonsWithContent
        .map((l) => {
          const pref = l.number_prefix || String(l.position).padStart(3, "0");
          const badge = l.is_regenerated
            ? '<span class="badge badge-success">Rigenerata</span>'
            : '<span class="badge badge-muted">Originale</span>';
          return `
            <div class="notation-lesson-opt">
              <label>
                <input type="checkbox" class="not-lesson-cb" value="${escapeHtml(l.id)}" data-regenerated="${l.is_regenerated ? "1" : "0"}" ${l.is_regenerated ? "checked" : ""} />
                <span class="title"><strong>${escapeHtml(pref)}</strong> ${escapeHtml(l.title)}</span>
              </label>
              ${badge}
            </div>
          `;
        })
        .join("")
    : '<div class="muted small">Nessuna lezione con contenuto disponibile in questo corso.</div>';

  openModal(
    `Notazione del corso — ${courseName}`,
    `
    <div class="notation-meta-row">
      <span id="not-obs-badge" class="badge ${data.obsidian_rel_path ? "badge-accent" : "badge-muted"}">${escapeHtml(obsBadgeText)}</span>
      <span id="not-updated-label" class="small muted">${escapeHtml(updatedText)}</span>
    </div>

    <div class="notation-toolbar">
      <div class="row-gap">
        <button id="not-tab-preview" type="button" class="btn btn-primary btn-sm">Anteprima</button>
        <button id="not-tab-edit" type="button" class="btn btn-secondary btn-sm">Modifica Markdown</button>
      </div>
      <span class="small muted">La lezione N vede solo simboli introdotti fino alla lezione N (o <code>globale</code>).</span>
    </div>

    <div id="not-preview-wrap" class="notation-preview markdown-body"></div>
    <textarea id="not-raw-editor" class="raw-editor notation-editor hidden"></textarea>

    <details class="notation-lessons-picker" ${regenCount > 0 ? "open" : ""}>
      <summary>
        <span>Note da cui estrarre la notazione</span>
        <span id="not-selected-summary" class="small muted">${regenCount} selezionat${regenCount === 1 ? "a" : "e"} (${regenCount} rigenerate)</span>
      </summary>
      <div class="notation-picker-actions">
        <button id="not-pick-regen" type="button" class="btn btn-secondary btn-xs">Solo rigenerate (${regenCount})</button>
        <button id="not-pick-all" type="button" class="btn btn-secondary btn-xs">Tutte (${lessonsWithContent.length})</button>
        <button id="not-pick-none" type="button" class="btn btn-ghost btn-xs">Nessuna</button>
      </div>
      <div class="notation-lessons-list">${lessonRowsHtml}</div>
    </details>

    <div class="notation-ai-bar">
      <select id="not-ai-model" class="input input-sm" title="Modello AI per notazione">${modelOpts}</select>
      <input
        id="not-ai-instructions"
        type="text"
        class="input input-full"
        style="flex:1; min-width:180px;"
        placeholder="Istruzioni opzionali (es. 'Usa vettori in grassetto \\mathbf{v} e tensori maiuscoli')"
      />
      <button id="not-ai-extract-selected" type="button" class="btn btn-primary btn-sm" ${regenCount === 0 ? "disabled" : ""}>Estrai da note rigenerate (${regenCount})</button>
      <button id="not-ai-generate" type="button" class="btn btn-secondary btn-sm">Consolida tutto con AI</button>
    </div>

    <div class="notation-footer">
      <label class="checkbox-label">
        <input id="not-save-obs" type="checkbox" ${autoObsDefault ? "checked" : ""} ${data.obsidian_folder ? "" : "disabled"} />
        Salva anche su Obsidian (<code>_notazione.md</code>)
      </label>
      <button id="not-save-btn" type="button" class="btn btn-primary">Salva notazione</button>
    </div>
    `,
    { wide: true }
  );

  const getSelectedLessonIds = () =>
    Array.from(document.querySelectorAll(".not-lesson-cb:checked")).map((cb) => cb.value);

  const refreshSelectionUI = () => {
    const selected = getSelectedLessonIds();
    const n = selected.length;
    if ($("not-selected-summary")) {
      $("not-selected-summary").textContent = `${n} selezionat${n === 1 ? "a" : "e"} (${regenCount} rigenerate)`;
    }
    const extractBtn = $("not-ai-extract-selected");
    if (extractBtn) {
      extractBtn.disabled = n === 0;
      const allSelectedRegen =
        n > 0 && Array.from(document.querySelectorAll(".not-lesson-cb:checked")).every((cb) => cb.dataset.regenerated === "1");
      extractBtn.textContent = allSelectedRegen
        ? `Estrai da note rigenerate (${n})`
        : `Estrai da selezionate (${n})`;
    }
  };

  document.querySelectorAll(".not-lesson-cb").forEach((cb) => {
    cb.onchange = refreshSelectionUI;
  });
  $("not-pick-regen").onclick = () => {
    document.querySelectorAll(".not-lesson-cb").forEach((cb) => {
      cb.checked = cb.dataset.regenerated === "1";
    });
    refreshSelectionUI();
  };
  $("not-pick-all").onclick = () => {
    document.querySelectorAll(".not-lesson-cb").forEach((cb) => {
      cb.checked = true;
    });
    refreshSelectionUI();
  };
  $("not-pick-none").onclick = () => {
    document.querySelectorAll(".not-lesson-cb").forEach((cb) => {
      cb.checked = false;
    });
    refreshSelectionUI();
  };

  const renderPreview = () => {
    $("not-preview-wrap").innerHTML = renderMarkdownWithMath(currentMd, data.obsidian_folder || "");
  };
  const setMode = (next) => {
    if (viewMode === "edit" && next === "preview") {
      currentMd = $("not-raw-editor").value;
    }
    viewMode = next;
    $("not-tab-preview").classList.toggle("btn-primary", viewMode === "preview");
    $("not-tab-preview").classList.toggle("btn-secondary", viewMode !== "preview");
    $("not-tab-edit").classList.toggle("btn-primary", viewMode === "edit");
    $("not-tab-edit").classList.toggle("btn-secondary", viewMode !== "edit");
    $("not-preview-wrap").classList.toggle("hidden", viewMode !== "preview");
    $("not-raw-editor").classList.toggle("hidden", viewMode !== "edit");
    if (viewMode === "preview") {
      renderPreview();
    } else {
      $("not-raw-editor").value = currentMd;
    }
  };

  renderPreview();
  $("not-raw-editor").value = currentMd;
  $("not-tab-preview").onclick = () => setMode("preview");
  $("not-tab-edit").onclick = () => setMode("edit");

  $("not-save-btn").onclick = async () => {
    if (viewMode === "edit") {
      currentMd = $("not-raw-editor").value;
    }
    const btn = $("not-save-btn");
    setButtonLoading(btn, true, "Salvataggio...");
    try {
      const res = await api(`/api/courses/${courseId}/notation`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          notation_md: currentMd,
          save_to_obsidian: $("not-save-obs").checked,
        }),
      });
      currentMd = res.notation_md;
      currentUpdatedAt = res.notation_updated_at || "";
      if (state.currentCourse && state.currentCourse.id === courseId) {
        state.currentCourse.notation_md = currentMd;
        state.currentCourse.notation_updated_at = currentUpdatedAt;
      }
      $("not-updated-label").textContent = `Ultimo aggiornamento: ${currentUpdatedAt.replace("T", " ").slice(0, 16)} UTC`;
      if (res.obsidian && !res.obsidian.error) {
        $("not-obs-badge").textContent = `Obsidian: ${res.obsidian.rel_path}`;
        $("not-obs-badge").className = "badge badge-accent";
        toast("Notazione salvata su DB e Obsidian");
      } else if (res.obsidian?.error) {
        toast(`Salvata su DB, errore Obsidian: ${res.obsidian.error}`, "err");
      } else {
        toast("Notazione del corso salvata");
      }
      renderPreview();
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(btn, false);
    }
  };

  const runAiNotation = async (btn, lessonIds = null) => {
    const model = $("not-ai-model").value;
    const instructions = $("not-ai-instructions").value.trim();
    const saveObs = $("not-save-obs").checked;
    setButtonLoading(btn, true, "Analisi AI...");
    try {
      const bodyPayload = {
        model,
        instructions,
        save_to_obsidian: saveObs,
      };
      if (Array.isArray(lessonIds) && lessonIds.length > 0) {
        bodyPayload.lesson_ids = lessonIds;
      }
      const res = await api(`/api/courses/${courseId}/notation/generate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(bodyPayload),
      });
      currentMd = res.notation_md;
      currentUpdatedAt = res.notation_updated_at || "";
      if (state.currentCourse && state.currentCourse.id === courseId) {
        state.currentCourse.notation_md = currentMd;
        state.currentCourse.notation_updated_at = currentUpdatedAt;
      }
      if ($("not-raw-editor")) {
        $("not-raw-editor").value = currentMd;
        renderPreview();
        $("not-updated-label").textContent = `Ultimo aggiornamento: ${currentUpdatedAt.replace("T", " ").slice(0, 16)} UTC`;
        if (res.obsidian && !res.obsidian.error) {
          $("not-obs-badge").textContent = `Obsidian: ${res.obsidian.rel_path}`;
          $("not-obs-badge").className = "badge badge-accent";
        }
      }
      const analyzed = res.analyzed_lessons_count ? `${res.analyzed_lessons_count} lezion${res.analyzed_lessons_count === 1 ? "e" : "i"}` : "";
      const tok = res.usage?.total_tokens ? `${res.usage.total_tokens} token` : "";
      const metaInfo = [analyzed, tok].filter(Boolean).join(" · ");
      toast(`Notazione aggiornata con AI${metaInfo ? ` (${metaInfo})` : ""}`);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      if (btn && document.body.contains(btn)) {
        setButtonLoading(btn, false);
        refreshSelectionUI();
      }
    }
  };

  $("not-ai-extract-selected").onclick = () => {
    const selected = getSelectedLessonIds();
    if (selected.length === 0) {
      return toast("Seleziona almeno una lezione da cui estrarre la notazione", "err");
    }
    runAiNotation($("not-ai-extract-selected"), selected);
  };
  $("not-ai-generate").onclick = () => runAiNotation($("not-ai-generate"), null);
}

async function extractCurrentLessonNotation() {
  if (!state.currentLessonDetail) return;
  const l = state.currentLessonDetail.lesson;
  const c = state.currentLessonDetail.course;
  if (!(l.content_md || "").trim()) {
    return toast("Questa lezione non ha ancora contenuto testuale da cui estrarre la notazione", "err");
  }
  const btn = $("btn-extract-lesson-notation");
  const model = getSavedModel("quiz_model") || getSavedModel("fast_model");
  const saveObs = state.settings.auto_save_obsidian === "true" && Boolean(c.obsidian_folder);
  setButtonLoading(btn, true, "Estrazione...");
  try {
    const res = await api(`/api/courses/${c.id}/notation/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model,
        lesson_ids: [l.id],
        save_to_obsidian: saveObs,
      }),
    });
    if (state.currentCourse && state.currentCourse.id === c.id) {
      state.currentCourse.notation_md = res.notation_md;
      state.currentCourse.notation_updated_at = res.notation_updated_at || "";
    }
    const tok = res.usage?.total_tokens ? ` · ${res.usage.total_tokens} token` : "";
    const obsMsg = res.obsidian && !res.obsidian.error ? " e salvata su Obsidian" : "";
    toast(`Notazione estratta da "${l.title}"${obsMsg}${tok}`);
  } catch (err) {
    toast(err.message, "err");
  } finally {
    setButtonLoading(btn, false);
  }
}

function openProposeSyllabusModal() {
  if (!state.currentCourse) return;
  const courseId = state.currentCourse.id;
  const courseName = state.currentCourse.name;
  openModal(
    "Proponi scaletta cronologica",
    `
    <p class="muted small">Deriva la lista ordinata delle lezioni dal <strong>registro lezioni</strong> (incollato o da file <code>.txt</code>) oppure da un PDF.</p>
    <div class="row-gap wrap" style="margin-bottom:10px;">
      <button type="button" class="btn btn-primary btn-sm syl-mode-btn" data-mode="raw_text">Registro lezioni / File .txt</button>
      <button type="button" class="btn btn-secondary btn-sm syl-mode-btn" data-mode="text_local">Percorso .txt locale</button>
      <button type="button" class="btn btn-secondary btn-sm syl-mode-btn" data-mode="pdf_local">PDF locale</button>
    </div>

    <div id="syl-panel-raw_text">
      <div class="row-gap" style="justify-content:space-between; align-items:center; margin-bottom:6px;">
        <label class="small" style="margin:0;">Incolla il registro lezioni oppure carica un file <code>.txt</code> / <code>.md</code></label>
        <label class="btn btn-secondary btn-sm" style="cursor:pointer; margin:0;">
          Carica .txt
          <input id="syl-txt-file" type="file" accept=".txt,.md,.csv,text/plain" style="display:none;" />
        </label>
      </div>
      <div id="syl-file-info" class="small muted" style="margin-bottom:6px;"></div>
      <textarea id="syl-raw-text" class="input input-full" rows="10" placeholder="Es.&#10;01/10/2026 (2h) - Introduzione al corso, definizione di sistema dinamico...&#10;03/10/2026 (2h) - Trasformata di Laplace e funzione di trasferimento..."></textarea>
    </div>

    <div id="syl-panel-text_local" class="hidden">
      <label class="small">Percorso file .txt / .md locale</label>
      <input id="syl-txt-path" type="text" class="input input-full" placeholder="~/Documents/corso/registro_lezioni.txt" />
    </div>

    <div id="syl-panel-pdf_local" class="hidden">
      <label class="small">Percorso PDF locale</label>
      <input id="syl-path" type="text" class="input input-full" placeholder="~/Documents/corso/dispensa.pdf" />
      <div class="row-gap" style="margin-top:8px;">
        <input id="syl-start" type="number" min="1" class="input input-sm" placeholder="Da pag. (es. 1)" />
        <input id="syl-end" type="number" min="1" class="input input-sm" placeholder="A pag. (es. 15)" />
      </div>
    </div>

    <div class="row-gap" style="margin-top:12px;">
      <button id="syl-run" class="btn btn-primary">Analizza e crea lezioni</button>
    </div>
    <div id="syl-preview"></div>
  `
  );

  let mode = "raw_text";
  const switchMode = (next) => {
    mode = next;
    document.querySelectorAll(".syl-mode-btn").forEach((b) => {
      const active = b.dataset.mode === mode;
      b.classList.toggle("btn-primary", active);
      b.classList.toggle("btn-secondary", !active);
    });
    ["raw_text", "text_local", "pdf_local"].forEach((m) => {
      $(`syl-panel-${m}`)?.classList.toggle("hidden", m !== mode);
    });
  };
  document.querySelectorAll(".syl-mode-btn").forEach((b) => {
    b.onclick = () => switchMode(b.dataset.mode);
  });

  $("syl-txt-file").onchange = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      $("syl-raw-text").value = text;
      $("syl-file-info").textContent = `Caricato: ${file.name} (${text.length.toLocaleString("it-IT")} caratteri)`;
      toast(`File ${file.name} caricato`);
    } catch (err) {
      toast("Impossibile leggere il file selezionato", "err");
    }
  };

  $("syl-run").onclick = async () => {
    const payload = { source_type: mode, create_lessons: true };
    if (mode === "raw_text") {
      const raw = $("syl-raw-text").value.trim();
      if (!raw) return toast("Incolla il registro lezioni o carica un file .txt", "err");
      payload.raw_text = raw;
    } else if (mode === "text_local") {
      const p = $("syl-txt-path").value.trim();
      if (!p) return toast("Inserisci il percorso del file .txt", "err");
      payload.path = p;
    } else {
      const p = $("syl-path").value.trim();
      if (!p) return toast("Inserisci il percorso del PDF", "err");
      payload.path = p;
      payload.page_start = $("syl-start").value ? Number($("syl-start").value) : null;
      payload.page_end = $("syl-end").value ? Number($("syl-end").value) : null;
    }

    const jobKey = `syllabus:${courseId}`;
    if (state.activeJobs.has(jobKey)) {
      return toast("Analisi scaletta già in corso per questo corso");
    }
    const controller = startJob(jobKey, `Scaletta: ${courseName.slice(0, 24)}`);
    const btn = $("syl-run");
    setButtonLoading(btn, true, "Analisi in corso...");
    toast("Analisi della scaletta avviata — puoi continuare a navigare");
    try {
      const res = await api(`/api/courses/${courseId}/propose-syllabus`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      closeModal();
      if (state.currentCourse?.id === courseId) {
        await selectCourse(courseId);
      }
      toast(`Create ${res.created_count} lezioni in ordine cronologico!`);
    } catch (err) {
      if (err.name !== "AbortError") toast(err.message, "err");
    } finally {
      endJob(jobKey);
      if ($("syl-run")) setButtonLoading($("syl-run"), false);
    }
  };
}

async function openSettingsModal(modalOpts = {}) {
  try {
    const res = await api("/api/settings");
    if (res?.settings) {
      state.settings = res.settings;
      populateModelSelects();
    }
  } catch {
    // Keep existing state.settings on transient error
  }
  const s = state.settings;
  const opts = (sel) =>
    getModelsWithFallback(sel)
      .map((m) => `<option value="${escapeHtml(m.id)}" ${m.id === sel ? "selected" : ""}>${escapeHtml(m.label)}</option>`)
      .join("");
  const currentTheoryMode = (s.theory_mode || "generate").toLowerCase() === "improve" ? "improve" : "generate";
  const initialTab = modalOpts?.focusSync ? "sync" : "general";
  const syncEnabled = s.sync_enabled === "true";

  openModal(
    "Impostazioni & Modelli",
    `
    <div class="settings-v2-shell">
      <nav class="settings-v2-nav" aria-label="Categorie impostazioni">
        <button type="button" class="settings-v2-nav-btn${initialTab === "general" ? " active" : ""}" data-settings-tab="general">
          <span class="settings-v2-nav-title">Generale &amp; Obsidian</span>
          <span class="settings-v2-nav-sub">Vault, tema e salvataggi</span>
        </button>
        <button type="button" class="settings-v2-nav-btn${initialTab === "models" ? " active" : ""}" data-settings-tab="models">
          <span class="settings-v2-nav-title">Modelli AI &amp; Teoria</span>
          <span class="settings-v2-nav-sub">7 compiti + default teoria</span>
        </button>
        <button type="button" class="settings-v2-nav-btn${initialTab === "sync" ? " active" : ""}" data-settings-tab="sync">
          <span class="settings-v2-nav-title">Sincronizzazione &amp; Google</span>
          <span class="settings-v2-nav-sub">Multi-PC, rclone, Calendar</span>
        </button>
        <div class="settings-v2-nav-spacer"></div>
        <div class="settings-v2-nav-chip">
          <span class="settings-v2-dot ${state.resolvedVaultName ? "is-ok" : "is-warn"}"></span>
          <span>${state.resolvedVaultName ? `Vault: ${escapeHtml(state.resolvedVaultName)}` : "Verifica percorso vault"}</span>
        </div>
      </nav>

      <div class="settings-v2-main">
        <div class="settings-v2-scroll">
          <!-- TAB 1: GENERALE & OBSIDIAN -->
          <section class="settings-v2-section${initialTab === "general" ? " active" : ""}" data-settings-pane="general">
            <div class="settings-v2-sec-head">
              <h4>Generale &amp; Obsidian</h4>
              <p class="muted small">Percorsi locali, tema visivo e comportamento di salvataggio automatico nel vault.</p>
            </div>

            <div class="settings-v2-card">
              <div class="settings-v2-field-grid">
                <div>
                  <label class="small settings-v2-label" for="set-vault">Percorso Vault Obsidian</label>
                  <input id="set-vault" type="text" class="input input-full" value="${escapeHtml(s.vault_path || "")}" />
                </div>
                <div>
                  <label class="small settings-v2-label" for="set-obsidian-vault-name">Nome vault Obsidian (opzionale, per link obsidian://)</label>
                  <input id="set-obsidian-vault-name" type="text" class="input input-full" value="${escapeHtml(s.obsidian_vault_name || "")}" placeholder="${escapeHtml(state.resolvedVaultName ? `Auto: ${state.resolvedVaultName}` : "Auto dal nome cartella")}" />
                </div>
                <div>
                  <label class="small settings-v2-label" for="set-ui-theme">Tema interfaccia</label>
                  <select id="set-ui-theme" class="input input-full">
                    <option value="dark" ${document.documentElement.dataset.theme === "carta" ? "" : "selected"}>Notte Deep-Space</option>
                    <option value="carta" ${document.documentElement.dataset.theme === "carta" ? "selected" : ""}>Carta Accademica (chiaro editoriale)</option>
                  </select>
                </div>
                <div>
                  <label class="small settings-v2-label" for="set-materials-path">Percorso cartella Materiali/PDF (locale)</label>
                  <input id="set-materials-path" type="text" class="input input-full" value="${escapeHtml(s.materials_path || "")}" placeholder="/home/giacomo/MaterialiUni" />
                </div>
              </div>
            </div>

            <div class="settings-v2-card">
              <div class="settings-v2-card-title">Automazioni di salvataggio</div>
              <label class="settings-v2-toggle">
                <input id="set-autosave" type="checkbox" ${s.auto_save_obsidian === "true" ? "checked" : ""} />
                <div>
                  <strong>Salvataggio automatico su Obsidian</strong>
                  <div class="muted small">Salva o aggiorna in-place la nota nel vault al termine di ogni generazione di teoria (con backup).</div>
                </div>
              </label>
              <label class="settings-v2-toggle">
                <input id="set-autosave-capture" type="checkbox" ${s.auto_save_capture === "true" ? "checked" : ""} />
                <div>
                  <strong>Salvataggio automatico acquisizioni foto/PDF</strong>
                  <div class="muted small">Scrive automaticamente nel vault le note estratte al termine dell'analisi Vision.</div>
                </div>
              </label>
            </div>
          </section>

          <!-- TAB 2: MODELLI AI & TEORIA -->
          <section class="settings-v2-section${initialTab === "models" ? " active" : ""}" data-settings-pane="models">
            <div class="settings-v2-sec-head">
              <h4>Modelli AI &amp; Default Teoria</h4>
              <p class="muted small">Ogni compito usa il proprio modello salvato. Le modifiche dai selettori rapidi restano sincronizzate qui.</p>
            </div>

            <div class="settings-v2-models-grid">
              <div class="settings-v2-model-card">
                <label class="small settings-v2-label" for="set-theory-model">Teoria &amp; Nota</label>
                <select id="set-theory-model" class="input input-full">${opts(getSavedModel("theory_model"))}</select>
              </div>
              <div class="settings-v2-model-card">
                <label class="small settings-v2-label" for="set-chat-model">Chat &amp; Dubbi</label>
                <select id="set-chat-model" class="input input-full">${opts(getSavedModel("chat_model"))}</select>
              </div>
              <div class="settings-v2-model-card">
                <label class="small settings-v2-label" for="set-quiz-model">Generazione Quiz</label>
                <select id="set-quiz-model" class="input input-full">${opts(getSavedModel("quiz_model"))}</select>
              </div>
              <div class="settings-v2-model-card">
                <label class="small settings-v2-label" for="set-quiz-ask-model">Spiegazioni Post-Quiz</label>
                <select id="set-quiz-ask-model" class="input input-full">${opts(getSavedModel("quiz_ask_model"))}</select>
              </div>
              <div class="settings-v2-model-card">
                <label class="small settings-v2-label" for="set-exam-model">Preparazione Esami (Scritto &amp; Orale)</label>
                <select id="set-exam-model" class="input input-full">${opts(getSavedModel("exam_model"))}</select>
              </div>
              <div class="settings-v2-model-card">
                <label class="small settings-v2-label" for="set-planner-model">Chat Strategica &amp; Piano Studio</label>
                <select id="set-planner-model" class="input input-full">${opts(getSavedModel("planner_model"))}</select>
              </div>
              <div class="settings-v2-model-card is-span-2">
                <label class="small settings-v2-label" for="set-vision-model">Vision &amp; Acquisizione Foto/PDF</label>
                <select id="set-vision-model" class="input input-full">${opts(getSavedModel("vision_model"))}</select>
              </div>
            </div>

            <div class="settings-v2-card">
              <div class="settings-v2-card-title">Preferenze generazione teoria</div>
              <div class="settings-v2-field-grid">
                <div>
                  <label class="small settings-v2-label" for="set-theory-expansion">Livello di espansione predefinito</label>
                  <select id="set-theory-expansion" class="input input-full">
                    <option value="fedele" ${getSavedExpansion() === "fedele" ? "selected" : ""}>Fedele (solo chiarimenti essenziali)</option>
                    <option value="bilanciato" ${getSavedExpansion() === "bilanciato" ? "selected" : ""}>Bilanciato (spiegazioni ed esempi)</option>
                    <option value="esteso" ${getSavedExpansion() === "esteso" ? "selected" : ""}>Esteso (dimostrazioni rigorose complete)</option>
                  </select>
                </div>
                <div>
                  <label class="small settings-v2-label" for="set-theory-mode">Modalità teoria predefinita</label>
                  <select id="set-theory-mode" class="input input-full">
                    <option value="generate" ${currentTheoryMode === "generate" ? "selected" : ""}>Genera / Rigenera completa</option>
                    <option value="improve" ${currentTheoryMode === "improve" ? "selected" : ""}>Migliora nota esistente</option>
                  </select>
                </div>
              </div>
            </div>
          </section>

          <!-- TAB 3: SINCRONIZZAZIONE & GOOGLE -->
          <section class="settings-v2-section${initialTab === "sync" ? " active" : ""}" data-settings-pane="sync">
            <div class="settings-v2-sec-head">
              <h4>Sincronizzazione &amp; Google</h4>
              <p class="muted small">Sincronizza il database tra più PC e collega Google Calendar &amp; Tasks.</p>
            </div>

            <div id="settings-sync-section" class="settings-v2-card">
              <div class="row-between" style="margin-bottom:8px;">
                <div class="settings-v2-card-title" style="margin:0;">Sincronizzazione multi-PC</div>
                <span class="badge ${syncEnabled ? "badge-success" : "badge-muted"}">${syncEnabled ? "Abilitata" : "Disattivata"}</span>
              </div>
              <label class="settings-v2-toggle" style="margin-bottom:10px;">
                <input id="set-sync-enabled" type="checkbox" ${syncEnabled ? "checked" : ""} />
                <div><strong>Abilita sincronizzazione multi-PC</strong></div>
              </label>
              <div class="settings-v2-field-grid">
                <div>
                  <label class="small settings-v2-label" for="set-sync-url">URL server</label>
                  <input id="set-sync-url" type="text" class="input input-full" value="${escapeHtml(s.sync_server_url || "")}" placeholder="https://teo-srv.tailXXXX.ts.net" />
                </div>
                <div>
                  <label class="small settings-v2-label" for="set-sync-token">Token segreto</label>
                  <input id="set-sync-token" type="password" class="input input-full" value="" placeholder="${s.sync_token_set ? escapeHtml(`Configurato (${s.sync_token_hint || "***"}) — lascia vuoto`) : "Inserisci token di sync..."}" />
                </div>
              </div>
              <div style="margin-top:10px;">
                <label class="small settings-v2-label" for="set-sync-fallback">Fallback rclone Google Drive (opzionale)</label>
                <input id="set-sync-fallback" type="text" class="input input-full" value="${escapeHtml(s.sync_fallback_rclone || "")}" placeholder="gdrive:TeoSync" />
              </div>
              <div class="row-gap wrap" style="margin-top:12px;">
                <button id="set-sync-test" type="button" class="btn btn-secondary btn-sm">Testa connessione</button>
                <button id="set-sync-now" type="button" class="btn btn-secondary btn-sm">Sincronizza ora</button>
                <span id="set-sync-status" class="small muted"></span>
              </div>
              ${s.sync_last_at && s.sync_last_at > "2001" ? `<div class="small muted" style="margin-top:8px;">Ultima sync: ${escapeHtml(s.sync_last_at.replace("T"," ").slice(0,16))} UTC</div>` : ""}
            </div>

            <div class="settings-v2-card">
              <div class="settings-v2-card-title">Google Calendar &amp; Tasks</div>
              <p class="muted small" style="margin:0 0 10px;">Sincronizza lezioni del semestre, esami e obiettivi giornalieri (bidirezionali su Google Tasks).</p>
              <button id="set-open-google" type="button" class="btn btn-secondary btn-sm">Configura Google Calendar &amp; Tasks</button>
            </div>
          </section>
        </div>

        <footer class="settings-v2-footer">
          <span class="small muted">Modelli e preferenze si sincronizzano automaticamente tra i dispositivi abilitati.</span>
          <div class="row-gap">
            <button id="set-cancel" type="button" class="btn btn-ghost btn-sm">Chiudi</button>
            <button id="set-save" type="button" class="btn btn-primary btn-sm">Salva impostazioni</button>
          </div>
        </footer>
      </div>
    </div>
  `,
    { settingsV2: true }
  );

  const modalBody = $("modal-body");
  modalBody?.querySelectorAll("[data-settings-tab]").forEach((btn) => {
    btn.onclick = () => {
      const target = btn.dataset.settingsTab;
      modalBody.querySelectorAll("[data-settings-tab]").forEach((b) => {
        b.classList.toggle("active", b.dataset.settingsTab === target);
      });
      modalBody.querySelectorAll("[data-settings-pane]").forEach((p) => {
        p.classList.toggle("active", p.dataset.settingsPane === target);
      });
    };
  });

  if ($("set-cancel")) $("set-cancel").onclick = closeModal;

  if (modalOpts && modalOpts.focusSync) {
    const syncSection = $("settings-sync-section");
    if (syncSection) {
      requestAnimationFrame(() => {
        syncSection.classList.add("settings-section-highlight");
        setTimeout(() => syncSection.classList.remove("settings-section-highlight"), 1500);
      });
    }
  }

  if ($("set-open-google")) {
    $("set-open-google").onclick = () => {
      closeModal();
      if (window.TeoPlanner?.openGoogleSyncModal) {
        window.TeoPlanner.openGoogleSyncModal();
      }
    };
  }

  $("set-sync-test").onclick = async () => {
    const statusEl = $("set-sync-status");
    statusEl.textContent = "Verifica...";
    statusEl.style.color = "";
    const url = $("set-sync-url").value.trim();
    const token = $("set-sync-token").value.trim();
    try {
      await api("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sync_server_url: url, sync_token: token || undefined }),
      });
      const r = await api("/api/sync/check", { method: "POST" });
      statusEl.textContent = r.reachable
        ? "✓ Server raggiungibile"
        : `✗ ${r.error || "Non raggiungibile"}`;
      statusEl.style.color = r.reachable ? "var(--accent)" : "var(--danger)";
    } catch (e) {
      statusEl.textContent = "✗ Errore: " + (e.message || e);
      statusEl.style.color = "var(--danger)";
    }
  };

  $("set-sync-now").onclick = async () => {
    $("set-sync-status").textContent = "Sincronizzazione...";
    try {
      const r = await api("/api/sync/now?direction=both", { method: "POST" });
      const viaLabel = r.via === "rclone_fallback" ? " (fallback Google Drive)" : " (Server)";
      $("set-sync-status").textContent = r.ok ? `✓ Sync completata${viaLabel}` : "✗ " + (r.error || "Errore");
      $("set-sync-status").style.color = r.ok ? "var(--accent)" : "var(--danger)";
      if (r.ok) {
        if (isSafeToReloadAfterSync()) {
          await loadBootstrap();
        } else {
          toast("Sync completata. Ricarica al termine della modifica o generazione in corso.");
        }
      }
      await refreshSyncStatus();
    } catch (e) {
      $("set-sync-status").textContent = "✗ " + (e.message || e);
      $("set-sync-status").style.color = "var(--danger)";
      await refreshSyncStatus();
    }
  };

  $("set-save").onclick = async () => {
    const btn = $("set-save");
    setButtonLoading(btn, true, "Salvataggio...");
    const tokenVal = $("set-sync-token").value.trim();
    const quizModel = $("set-quiz-model").value;
    const body = {
      vault_path: $("set-vault").value.trim(),
      obsidian_vault_name: $("set-obsidian-vault-name")?.value.trim() ?? "",
      ui_theme: $("set-ui-theme")?.value || "dark",
      materials_path: $("set-materials-path").value.trim(),
      theory_model: $("set-theory-model").value,
      chat_model: $("set-chat-model").value,
      quiz_model: quizModel,
      fast_model: quizModel,
      quiz_ask_model: $("set-quiz-ask-model").value,
      exam_model: $("set-exam-model").value,
      planner_model: $("set-planner-model").value,
      vision_model: $("set-vision-model").value,
      theory_expansion: $("set-theory-expansion").value,
      theory_mode: $("set-theory-mode")?.value === "improve" ? "improve" : "generate",
      auto_save_obsidian: $("set-autosave").checked ? "true" : "false",
      auto_save_capture: $("set-autosave-capture").checked ? "true" : "false",
      sync_enabled: $("set-sync-enabled").checked ? "true" : "false",
      sync_server_url: $("set-sync-url").value.trim(),
      sync_fallback_rclone: $("set-sync-fallback").value.trim(),
    };
    if (tokenVal) body.sync_token = tokenVal;
    try {
      await api("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      closeModal();
      applyUiTheme(body.ui_theme, { persistBackend: false });
      await loadBootstrap();
      await refreshSyncStatus();
      toast("Impostazioni salvate");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(btn, false);
    }
  };
}

// ---------------------------------------------------------------------------
// Sidebar Sync Status & Quick Sync
// ---------------------------------------------------------------------------

let _syncStatusInFlight = false;
let _syncStatusRefreshTimer1 = null;
let _syncStatusRefreshTimer2 = null;

function formatRelativeTimeIt(isoStr) {
  if (!isoStr || isoStr <= "2001") return "";
  const ms = Date.parse(isoStr);
  if (!Number.isFinite(ms)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
  if (diffSec < 45) return "Adesso";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin} min fa`;
  const diffHours = Math.floor(diffMin / 60);
  if (diffHours < 24) return `${diffHours} h fa`;
  const diffDays = Math.floor(diffHours / 24);
  return `${diffDays} g fa`;
}

function formatLocalTimestampIt(isoStr) {
  if (!isoStr || isoStr <= "2001") return "Mai";
  const ms = Date.parse(isoStr);
  if (!Number.isFinite(ms)) return isoStr;
  return new Date(ms).toLocaleString("it-IT", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function isSafeToReloadAfterSync() {
  const edWrap = $("theory-editor-wrap");
  const editorOpen = Boolean(edWrap && !edWrap.classList.contains("hidden"));
  return !editorOpen && state.activeJobs.size === 0;
}

function renderSyncWidget(status) {
  const widget = $("sync-widget");
  const infoBtn = $("btn-sync-status-open");
  const labelEl = $("sync-status-label");
  const metaEl = $("sync-status-meta");
  const syncBtn = $("btn-quick-sync");
  if (!widget || !infoBtn || !labelEl || !metaEl || !syncBtn) return;

  const s = status || {};
  const effectiveState =
    state.syncBusy || s.sync_in_progress ? "syncing" : s.state || "disabled";

  widget.className = `sync-widget state-${effectiveState}`;
  widget.dataset.syncState = effectiveState;

  const relTime = formatRelativeTimeIt(s.sync_last_at);
  const fullTime = formatLocalTimestampIt(s.sync_last_at);
  const pendingCount = Number(s.pending_changes || 0);
  const btnTextEl = syncBtn.querySelector(".sync-btn-text");

  let label = "Verifica sync…";
  let meta = "Controllo configurazione…";
  let btnText = "Sync";
  let btnDisabled = false;

  if (effectiveState === "syncing") {
    label = "Sincronizzazione…";
    meta = "Scambio dati in corso";
    btnText = "Sync…";
    btnDisabled = true;
  } else if (effectiveState === "disabled") {
    label = "Sync disattivata";
    meta = s.sync_enabled ? "Configura URL o Drive" : "Clicca per configurare";
    btnText = "Attiva";
  } else if (effectiveState === "error") {
    label = s.auth_error ? "Errore auth" : "Offline / Errore";
    const errRaw = String(s.last_error || "").trim();
    meta = errRaw ? errRaw.slice(0, 42) : "Server non raggiungibile";
  } else if (effectiveState === "pending") {
    label = "Da sincronizzare";
    if (pendingCount > 0) {
      meta = `${pendingCount} ${pendingCount === 1 ? "modifica locale" : "modifiche locali"}`;
    } else {
      meta = "Mai sincronizzato";
    }
  } else if (effectiveState === "fallback") {
    label = "Sync via Drive";
    meta = `${relTime || "Completata"} · Fallback`;
  } else {
    label = "Sincronizzato";
    const viaLabel = s.last_via === "rclone_fallback" ? "Drive" : "Server";
    meta = `${relTime || "Adesso"} · ${viaLabel}`;
  }

  labelEl.textContent = label;
  metaEl.textContent = meta;
  syncBtn.disabled = btnDisabled;
  if (btnTextEl) btnTextEl.textContent = btnText;

  const tooltipLines = [`Stato: ${label}`];
  if (s.sync_server_url) tooltipLines.push(`Server: ${s.sync_server_url}`);
  if (s.sync_fallback_rclone) tooltipLines.push(`Fallback Drive: ${s.sync_fallback_rclone}`);
  tooltipLines.push(`Ultima sync: ${fullTime}`);
  if (pendingCount > 0) tooltipLines.push(`Modifiche locali in attesa: ${pendingCount}`);
  if (s.last_error) tooltipLines.push(`Ultimo errore: ${s.last_error}`);
  tooltipLines.push("Clicca qui per aprire le impostazioni di sincronizzazione");
  infoBtn.title = tooltipLines.join("\n");
  syncBtn.title =
    effectiveState === "disabled"
      ? "Configura e attiva la sincronizzazione"
      : "Avvia sincronizzazione bidirezionale (pull + push)";

  const railDot = $("rail-sync-dot");
  if (railDot) {
    railDot.className = "rail-dot";
    if (effectiveState === "synced") railDot.classList.add("ok");
    else if (effectiveState === "syncing") railDot.classList.add("accent");
    else if (effectiveState === "error") railDot.classList.add("err");
    else if (effectiveState === "pending" || effectiveState === "fallback") railDot.classList.add("warn");
  }
  window.TeoToday?.renderIfActive?.();
}

async function refreshSyncStatus() {
  if (_syncStatusInFlight) return;
  _syncStatusInFlight = true;
  try {
    const status = await api("/api/sync/status");
    state.syncStatus = status;
    renderSyncWidget(status);
  } catch {
    // Keep last known status silently during transient local restarts
  } finally {
    _syncStatusInFlight = false;
  }
}

function scheduleSyncStatusRefresh(delayMs = 400) {
  if (_syncStatusRefreshTimer1) clearTimeout(_syncStatusRefreshTimer1);
  if (_syncStatusRefreshTimer2) clearTimeout(_syncStatusRefreshTimer2);
  _syncStatusRefreshTimer1 = setTimeout(() => {
    refreshSyncStatus();
  }, delayMs);
  if (state.syncStatus?.sync_enabled) {
    _syncStatusRefreshTimer2 = setTimeout(() => {
      refreshSyncStatus();
    }, delayMs + 1600);
  }
}

async function triggerQuickSync() {
  if (state.syncBusy) return;
  if (!state.syncStatus || state.syncStatus.state === "disabled") {
    toast("Configura o attiva la sincronizzazione nelle Impostazioni");
    await openSettingsModal({ focusSync: true });
    return;
  }

  state.syncBusy = true;
  renderSyncWidget(state.syncStatus);
  try {
    const r = await api("/api/sync/now?direction=both", { method: "POST" });
    if (r.ok) {
      const viaLabel = r.via === "rclone_fallback" ? " (Fallback Drive)" : " (Server)";
      if (isSafeToReloadAfterSync()) {
        toast(`Sync completata${viaLabel}`);
        await loadBootstrap();
      } else {
        toast(`Sync completata${viaLabel}. Ricarica al termine della modifica o generazione in corso.`);
      }
    } else {
      toast(r.error || "Errore durante la sync", "err");
    }
  } catch (err) {
    toast(err.message || "Errore durante la sync", "err");
  } finally {
    state.syncBusy = false;
    await refreshSyncStatus();
  }
}


// ---------------------------------------------------------------------------
// Token usage tracker (percentuali + previsioni)
// ---------------------------------------------------------------------------

const GIORNI_IT = ["dom", "lun", "mar", "mer", "gio", "ven", "sab"];
const GIORNI_SETT_IT = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"];
let usageRefreshTimer = null;
let quotaRetryTimer = null;
let quotaRetryCount = 0;

function fmtTokens(n) {
  n = Number(n || 0);
  if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace(".", ",") + " M";
  if (n >= 1e3) return Math.round(n / 1e3) + " k";
  return String(n);
}

function fmtDateTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return `${GIORNI_IT[d.getDay()]} ${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function pctClass(pct) {
  return pct <= 15 ? "low" : pct <= 40 ? "mid" : "";
}

const POOL_SHORT = { gemini: "Gemini", "3p": "Claude" };
const WINDOW_SHORT = { "5h": "5 ore", weekly: "Sett." };

function fmtCountdown(sec) {
  if (sec == null) return "";
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  return d ? `${d}g ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}

function scheduleUsageRefresh() {
  // the backend refreshes the real quota ~20s after each AI call
  clearTimeout(usageRefreshTimer);
  usageRefreshTimer = setTimeout(refreshUsage, 25000);
}

function teoPoolIds(q) {
  return new Set(Object.values(q.teo_pools || {}));
}

function renderUsageWidget(q) {
  const rowsEl = $("usage-rows");
  const hint = $("usage-hint");
  if (!q.available) {
    rowsEl.innerHTML = `<div class="usage-hint ${q.error ? "err" : ""}">${q.error ? "Quota non disponibile" : "Lettura quota piano Google..."}</div>`;
    hint.textContent = q.error ? "Clicca per riprovare" : "";
    return;
  }
  const used = teoPoolIds(q);
  rowsEl.innerHTML = q.pools.map((p) => `
    <div class="usage-pool-title">${escapeHtml(POOL_SHORT[p.id] || p.label)}${used.has(p.id) ? '<span class="tag">· usato da Teo</span>' : ""}</div>
    ${p.windows.map((w) => `
      <div class="usage-row" title="${escapeHtml(w.label)} · reset tra ${fmtCountdown(w.reset_in_seconds)}">
        <span class="usage-label">${WINDOW_SHORT[w.window] || w.window}</span>
        <div class="usage-bar"><div class="usage-fill ${pctClass(w.remaining_pct)}" style="width:${w.remaining_pct}%"></div></div>
        <span class="usage-pct">${Math.round(w.remaining_pct)}%</span>
      </div>`).join("")}`).join("");

  const all = q.pools.flatMap((p) => p.windows.map((w) => ({ p, w })));
  const relevant = all.filter((x) => used.has(x.p.id));
  const pick = (list, st) => list.find((x) => x.w.forecast.status === st);
  const worst = pick(relevant, "exhausted") || pick(relevant, "warning") || pick(all, "exhausted") || pick(all, "warning");
  if (worst) {
    const name = `${POOL_SHORT[worst.p.id] || worst.p.label} ${WINDOW_SHORT[worst.w.window] || ""}`;
    hint.className = `usage-hint ${worst.w.forecast.status === "exhausted" ? "err" : "warn"}`;
    hint.textContent = worst.w.forecast.status === "exhausted"
      ? `${name}: esaurita, reset tra ${fmtCountdown(worst.w.reset_in_seconds)}`
      : `${name}: finisce ~${fmtDateTime(worst.w.forecast.eta)}`;
  } else {
    hint.className = "usage-hint";
    hint.textContent = `${q.plan_tier || "Piano Google"} · nessun rischio`;
  }
  const compactSum = $("usage-compact-summary");
  if (compactSum) {
    const firstPool = q.pools.find((p) => used.has(p.id)) || q.pools[0];
    const w5 = firstPool?.windows?.find((w) => w.window === "5h") || firstPool?.windows?.[0];
    compactSum.textContent = w5 ? `${Math.round(w5.remaining_pct)}%` : "ok";
  }
  window.TeoToday?.renderIfActive?.();
}

async function refreshUsage(force = false) {
  try {
    const [q, u] = await Promise.all([
      force ? api("/api/quota/refresh", { method: "POST" }) : fetch("/api/quota").then((r) => r.json()),
      fetch("/api/usage").then((r) => r.json()),
    ]);
    state.quota = q;
    state.usage = u;
    renderUsageWidget(q);
    if ($("usage-modal-root")) renderUsageModalBody();
    clearTimeout(quotaRetryTimer);
    if (q.available || q.error) {
      quotaRetryCount = 0;
    } else if (quotaRetryCount < 3) {
      quotaRetryCount += 1;
      quotaRetryTimer = setTimeout(() => {
        if (!document.hidden) refreshUsage(false);
      }, 5000);
    }
  } catch (err) {
    if (force) throw err;
  }
}

function renderUsageModalBody() {
  const q = state.quota, u = state.usage;
  const root = $("usage-modal-root");
  if (!q || !u || !root) return;
  const used = teoPoolIds(q);

  const poolCards = q.available
    ? q.pools.map((p) => `
      <div class="usage-card">
        <h4><span>${escapeHtml(p.label)}</span>${used.has(p.id) ? '<span class="small" style="color:var(--accent)">modelli usati da Teo</span>' : ""}</h4>
        ${p.windows.map((w) => `
          <div class="usage-window">
            <div class="usage-window-head">
              <span>${escapeHtml(w.label)} <span class="small muted">· reset ${fmtDateTime(w.reset_at)} (tra ${fmtCountdown(w.reset_in_seconds)})</span></span>
              <span class="big-pct">${Math.round(w.remaining_pct)}%</span>
            </div>
            <div class="usage-bar big"><div class="usage-fill ${pctClass(w.remaining_pct)}" style="width:${w.remaining_pct}%"></div></div>
            <div class="usage-fc ${w.forecast.status}">🔮 ${escapeHtml(w.forecast.message || "")}</div>
          </div>`).join("")}
      </div>`).join("")
    : `<div class="usage-card"><div class="small ${q.error ? "" : "muted"}">${escapeHtml(q.error || "Lettura della quota in corso...")}</div></div>`;

  const hist = u.history || [];
  const maxVal = Math.max(...hist.map((h) => h.tokens), 1);
  const cols = hist.map((h) => `<div class="col ${h.today ? "today" : ""}" style="height:${Math.max(2, (100 * h.tokens) / maxVal)}%" title="${h.date}: ${fmtTokens(h.tokens)} token"></div>`).join("");
  const labels = hist.map((h, i) => `<span>${i % 2 === hist.length % 2 || h.today ? h.date.slice(8) : ""}</span>`).join("");
  const purposeLabels = { teoria: "Teoria", chat: "Chat tutor", chiarimenti: "Integrazione dubbi", quiz: "Generazione quiz", quiz_domande: "Domande sul quiz", scaletta: "Scaletta corso" };
  const rows = (u.breakdown_7d || []).map((r) => `
    <tr><td>${escapeHtml(purposeLabels[r.purpose] || r.purpose || "altro")}</td>
    <td class="small muted">${escapeHtml(r.model)}</td>
    <td class="num">${r.calls}</td><td class="num">${fmtTokens(r.tokens)}</td></tr>`).join("");

  root.innerHTML = `
    <div class="usage-meta">
      <span class="small muted">${escapeHtml(q.plan_tier || "")}${q.updated_at ? ` · aggiornato ${fmtDateTime(q.updated_at)}` : ""}${q.available && q.error ? ` · ultimo aggiornamento fallito` : ""}</span>
      <button id="usage-refresh" class="btn btn-secondary btn-sm">↻ Aggiorna ora</button>
    </div>
    ${poolCards}
    <div class="usage-card">
      <h4><span>Token usati da Teo · ultimi 15 giorni</span><span class="small muted">media: ${u.avg_daily ? fmtTokens(u.avg_daily) + "/giorno" : "n.d."}</span></h4>
      <div class="usage-chart">${cols}</div>
      <div class="usage-chart-labels">${labels}</div>
    </div>
    <div class="usage-card">
      <h4><span>Dove vanno i token di Teo (7 giorni)</span></h4>
      ${rows ? `<table class="usage-table"><tr><th>Attività</th><th>Modello</th><th class="num">Richieste</th><th class="num">Token</th></tr>${rows}</table>` : `<div class="small muted">Nessun consumo registrato.</div>`}
    </div>
    <p class="small muted">Le percentuali sono la quota reale del tuo piano Google, letta dalla CLI <code>agy</code>: comprendono anche ciò che consumi fuori da Teo (CLI, IDE, app). Le previsioni usano il consumo medio dall'inizio di ogni finestra (5 ore / settimana) e, per la finestra di 5 ore, il ritmo dell'ultima ora quando disponibile.</p>`;

  $("usage-refresh").onclick = async () => {
    const btn = $("usage-refresh");
    setButtonLoading(btn, true, "Lettura quota...");
    try {
      await refreshUsage(true);
      toast(state.quota?.error && !state.quota?.available ? state.quota.error : "Quota aggiornata", state.quota?.available ? "ok" : "err");
    } catch (err) {
      toast(err.message || "Errore lettura quota", "err");
    } finally {
      if ($("usage-refresh")) setButtonLoading($("usage-refresh"), false);
    }
  };
}

async function openUsageModal() {
  openModal("Quota piano Google & previsioni", `<div id="usage-modal-root"><div class="quiz-pending"><span class="spinner"></span> Caricamento...</div></div>`);
  await refreshUsage();
}

// ---------------------------------------------------------------------------
// Event Wiring
// ---------------------------------------------------------------------------

document.addEventListener("DOMContentLoaded", async () => {
  $("modal-close").onclick = closeModal;
  $("modal-backdrop").onclick = (e) => {
    if (e.target === $("modal-backdrop")) closeModal();
  };

  $("btn-import-obsidian").onclick = openImportObsidianModal;
  $("welcome-import-btn").onclick = openImportObsidianModal;
  $("btn-new-course").onclick = openNewCourseModal;
  $("welcome-new-btn").onclick = openNewCourseModal;
  if ($("btn-open-settings")) $("btn-open-settings").onclick = () => openSettingsModal();
  if ($("btn-sync-status-open")) $("btn-sync-status-open").onclick = () => openSettingsModal({ focusSync: true });
  if ($("btn-quick-sync")) $("btn-quick-sync").onclick = triggerQuickSync;
  if ($("rail-btn-sync")) $("rail-btn-sync").onclick = triggerQuickSync;
  if ($("rail-btn-theme")) {
    $("rail-btn-theme").onclick = () => {
      const next = document.documentElement.dataset.theme === "carta" ? "dark" : "carta";
      applyUiTheme(next, { persistBackend: true });
    };
  }
  if ($("rail-logo-btn")) {
    $("rail-logo-btn").onclick = () => window.TeoToday?.open?.();
  }
  if ($("rail-btn-today")) {
    $("rail-btn-today").onclick = () => window.TeoToday?.open?.();
  }
  if ($("rail-btn-courses")) {
    $("rail-btn-courses").onclick = () => {
      const inCoursesTab =
        $("view-course")?.classList.contains("active") ||
        $("view-lesson")?.classList.contains("active");
      const shell = $("app-shell");
      if (inCoursesTab && shell) {
        setDrawerCollapsed(!shell.classList.contains("drawer-collapsed"));
      } else {
        restoreCoursesTabMemory();
      }
    };
  }
  if ($("mc-crumb-courses")) {
    $("mc-crumb-courses").onclick = () => window.TeoToday?.open?.();
  }
  if ($("btn-course-more")) {
    $("btn-course-more").onclick = (e) => {
      e.stopPropagation();
      _openLessonOverflowMenu(false);
      _openCourseOverflowMenu();
    };
  }
  if ($("btn-lesson-more")) {
    $("btn-lesson-more").onclick = (e) => {
      e.stopPropagation();
      _openCourseOverflowMenu(false);
      _openLessonOverflowMenu();
    };
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".overflow-wrap")) {
      _openCourseOverflowMenu(false);
      _openLessonOverflowMenu(false);
    }
    const wlChip = e.target.closest(".wikilink-chip");
    if (wlChip) {
      e.preventDefault();
      e.stopPropagation();
      const target = wlChip.dataset.wlTarget || "";
      const info = _resolveWikilinkChipInfo(target);
      const wantsObs = Boolean(e.target.closest("[data-wl-ext]") || e.ctrlKey || e.metaKey);
      if (wantsObs) {
        if (info.obsidian_uri) openInObsidianUri(info.obsidian_uri);
        else toast(`Nota "${target}" non ancora collegata a Obsidian`, "err");
      } else if (info.lesson_id) {
        openLessonViaWikilink(info.lesson_id, state.currentTab || "chat");
      } else if (info.obsidian_uri) {
        openInObsidianUri(info.obsidian_uri);
      } else {
        toast(`Wikilink "${target}" non trovato nel corso corrente`);
      }
    }
  });
  if ($("course-lesson-search")) {
    $("course-lesson-search").addEventListener("input", (e) => {
      state.courseSearch = e.target.value;
      renderCourseHome();
    });
  }
  document.querySelectorAll("#course-status-filters .f-pill").forEach((btn) => {
    btn.onclick = () => {
      state.courseFilter = btn.dataset.filter || "all";
      renderCourseHome();
    };
  });
  document.querySelectorAll("#course-view-switch button").forEach((btn) => {
    btn.onclick = () => {
      state.courseViewMode = btn.dataset.viewMode || "modules";
      renderCourseHome();
    };
  });
  window.addEventListener("focus", () => checkLessonObsidianState());
  if (window.TeoCompanion?.init) window.TeoCompanion.init();
  const initialLocalTheme = (() => {
    try { return localStorage.getItem("teo_ui_theme"); } catch { return null; }
  })();
  if (initialLocalTheme) {
    applyUiTheme(initialLocalTheme, { persistBackend: false });
  } else {
    const iconEl = $("rail-theme-icon");
    if (iconEl) iconEl.textContent = document.documentElement.dataset.theme === "carta" ? "☾" : "☀";
  }
  $("usage-widget").onclick = openUsageModal;
  refreshUsage();
  refreshSyncStatus();
  setTimeout(() => {
    refreshSyncStatus();
  }, 3500);
  setInterval(() => {
    if (!document.hidden) {
      refreshUsage();
      refreshSyncStatus();
    }
  }, 20000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      refreshUsage();
      refreshSyncStatus();
      if (Date.now() - state.lastSettingsSyncAt > 60000) {
        state.lastSettingsSyncAt = Date.now();
        syncSettingsFromBackend();
      }
    }
  });

  $("btn-new-lesson").onclick = openNewLessonModal;
  $("btn-realign-course").onclick = openRealignCourseModal;
  $("btn-course-notation").onclick = openCourseNotationModal;
  if ($("btn-sequential-queue")) {
    $("btn-sequential-queue").onclick = openSequentialQueueModal;
  }
  $("btn-propose-syllabus").onclick = openProposeSyllabusModal;
  $("btn-sync-course").onclick = async () => {
    if (!state.currentCourse?.obsidian_folder) return;
    const btn = $("btn-sync-course");
    setButtonLoading(btn, true, "Sincronizzazione...");
    try {
      const res = await api("/api/courses/import-obsidian", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folder: state.currentCourse.obsidian_folder, sync_content: false }),
      });
      await selectCourse(state.currentCourse.id);
      toast(`Sincronizzato: ${res.imported_count} nuove, ${res.updated_count} collegate`);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(btn, false);
    }
  };
  $("btn-delete-course").onclick = () => {
    if (!state.currentCourse) return;
    const summary = state.courses.find((c) => c.id === state.currentCourse.id) || state.currentCourse;
    openDeleteCourseModal(summary);
  };

  $("btn-back-course").onclick = () => {
    state.wikilinkHistory = [];
    renderWikilinkBackButton();
    selectCourse(state.currentCourse.id);
  };
  if ($("btn-wikilink-back")) {
    $("btn-wikilink-back").onclick = () => goBackWikilink();
  }
  document.addEventListener("keydown", (e) => {
    if (e.altKey && !e.ctrlKey && !e.metaKey && e.key === "ArrowLeft") {
      const tag = (e.target?.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable) return;
      if ($("view-lesson")?.classList.contains("active") && (state.wikilinkHistory || []).length > 0) {
        e.preventDefault();
        goBackWikilink();
      }
    }
  });
  document.querySelectorAll("#lesson-status-pills .status-pill").forEach((btn) => {
    btn.onclick = async () => {
      if (!state.currentLessonDetail) return;
      await updateLessonStatus(state.currentLessonDetail.lesson.id, btn.dataset.status);
    };
  });
  $("btn-delete-lesson").onclick = () => {
    if (!state.currentLessonDetail?.lesson) return;
    openDeleteLessonModal(state.currentLessonDetail.lesson);
  };

  document.querySelectorAll("#view-lesson .tab-btn").forEach((btn) => {
    btn.onclick = () => showTab(btn.dataset.tab);
  });
  document.querySelectorAll("#course-tabs-bar .tab-btn").forEach((btn) => {
    btn.onclick = () => showCourseTab(btn.dataset.courseTab);
  });
  if (window.TeoExam?.init) {
    window.TeoExam.init();
  }

  $("btn-generate-theory").onclick = generateTheory;
  if ($("btn-undo-theory")) $("btn-undo-theory").onclick = undoLastTheoryGeneration;
  $("btn-save-obsidian").onclick = saveToObsidian;
  $("btn-reload-obsidian").onclick = reloadFromObsidian;
  $("btn-extract-lesson-notation").onclick = extractCurrentLessonNotation;

  let editorPreviewTimer = null;
  $("theory-raw-editor").addEventListener("input", () => {
    clearTimeout(editorPreviewTimer);
    editorPreviewTimer = setTimeout(renderTheoryLivePreview, 200);
  });

  $("btn-toggle-editor").onclick = () => {
    const editorWrap = $("theory-editor-wrap");
    const renderWrap = $("theory-render-wrap");
    const willShow = editorWrap.classList.contains("hidden");
    editorWrap.classList.toggle("hidden");
    renderWrap.classList.toggle("hidden");
    if (willShow) {
      renderTheoryLivePreview();
      $("theory-raw-editor").focus();
    }
  };
  $("btn-cancel-raw-md").onclick = () => {
    $("theory-editor-wrap").classList.add("hidden");
    $("theory-render-wrap").classList.remove("hidden");
  };
  $("btn-save-raw-md").onclick = async () => {
    const lid = state.currentLessonDetail.lesson.id;
    const md = $("theory-raw-editor").value;
    const btn = $("btn-save-raw-md");
    setButtonLoading(btn, true, "Salvataggio...");
    try {
      await api(`/api/lessons/${lid}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content_md: md }),
      });
      $("theory-editor-wrap").classList.add("hidden");
      $("theory-render-wrap").classList.remove("hidden");
      await openLesson(lid, "theory");
      toast("Markdown salvato");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(btn, false);
    }
  };

  // Sources
  $("btn-check-pdf").onclick = async () => {
    const path = $("local-pdf-path").value.trim();
    if (!path) return;
    const btn = $("btn-check-pdf");
    setButtonLoading(btn, true, "Verifica...");
    try {
      const info = await api("/api/pdf/info", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path }),
      });
      $("local-pdf-info").textContent = info.exists
        ? `Trovato: ${info.name} (${info.pages ?? "?"} pagine)`
        : "File PDF non trovato";
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(btn, false);
    }
  };
  $("btn-add-local-pdf").onclick = async () => {
    const lid = state.currentLessonDetail.lesson.id;
    const path = $("local-pdf-path").value.trim();
    if (!path) return toast("Inserisci il percorso del PDF", "err");
    const btn = $("btn-add-local-pdf");
    setButtonLoading(btn, true, "Collegamento...");
    try {
      await api(`/api/lessons/${lid}/sources/link`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_type: "pdf_local",
          path,
          page_start: $("local-pdf-start").value ? Number($("local-pdf-start").value) : null,
          page_end: $("local-pdf-end").value ? Number($("local-pdf-end").value) : null,
        }),
      });
      await openLesson(lid, "sources");
      toast("PDF collegato alla lezione");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(btn, false);
    }
  };
  $("btn-upload-pdf").onclick = async () => {
    const lid = state.currentLessonDetail.lesson.id;
    const file = $("upload-pdf-file").files[0];
    if (!file) return toast("Seleziona un file PDF o un'immagine", "err");
    const btn = $("btn-upload-pdf");
    setButtonLoading(btn, true, "Caricamento...");
    const fd = new FormData();
    fd.append("file", file);
    if ($("upload-pdf-start").value) fd.append("page_start", $("upload-pdf-start").value);
    if ($("upload-pdf-end").value) fd.append("page_end", $("upload-pdf-end").value);
    try {
      await api(`/api/lessons/${lid}/sources/upload`, { method: "POST", body: fd });
      await openLesson(lid, "sources");
      toast("File caricato");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(btn, false);
    }
  };
  $("btn-pick-vault-source").onclick = openVaultNotePickerModal;

  // Chat & Doubts
  $("chat-form").onsubmit = sendChatMessage;
  $("chat-input").addEventListener("input", () => {
    autoResizeChatInput();
    syncChatComposerState();
  });
  $("chat-input").onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if ($("chat-input").value.trim()) {
        $("chat-form").requestSubmit();
      }
    }
  };
  $("chat-messages").addEventListener(
    "scroll",
    () => {
      if (chatScrollRaf !== null) return;
      chatScrollRaf = requestAnimationFrame(() => {
        chatScrollRaf = null;
        updateChatScrollBottomBtn();
        updateActiveChatQuestion();
      });
    },
    { passive: true }
  );
  $("btn-chat-scroll-bottom").onclick = () => {
    const wrap = $("chat-messages");
    if (wrap) wrap.scrollTo({ top: wrap.scrollHeight, behavior: "smooth" });
  };
  $("btn-toggle-doubts").onclick = () => {
    const isOpen = $("chat-workspace")?.classList.contains("doubts-open");
    setDoubtsDrawerOpen(!isOpen, true);
  };
  $("btn-close-doubts").onclick = () => setDoubtsDrawerOpen(false, true);
  $("btn-chat-questions").onclick = (e) => {
    e.stopPropagation();
    toggleChatQuestionsPopover();
  };
  document.addEventListener("click", (e) => {
    const pop = $("chat-questions-popover");
    if (!pop || pop.classList.contains("hidden")) return;
    if (!e.target.closest(".chat-questions-nav-wrap")) {
      closeChatQuestionsPopover();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeChatQuestionsPopover();
  });
  $("btn-clear-chat").onclick = openClearChatModal;
  $("btn-propose-patch-conversation")?.addEventListener("click", () => {
    window.TeoCompanion?.proposePatch({ scope: "conversation" });
  });
  $("btn-add-manual-doubt").onclick = async () => {
    if (!state.currentLessonDetail) return;
    const lid = state.currentLessonDetail.lesson.id;
    const topic = $("manual-doubt-topic").value.trim();
    const detail = $("manual-doubt-detail").value.trim();
    if (!topic || !detail) return toast("Compila argomento e dettaglio", "err");
    const btn = $("btn-add-manual-doubt");
    setButtonLoading(btn, true, "Salvataggio...");
    try {
      await api(`/api/lessons/${lid}/doubts`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic, detail, source: "manual" }),
      });
      $("manual-doubt-topic").value = "";
      $("manual-doubt-detail").value = "";
      const doubtsRes = await api(`/api/lessons/${lid}/doubts`);
      state.doubts = doubtsRes.doubts || [];
      if (state.currentLessonDetail?.lesson?.id === lid) {
        state.currentLessonDetail.doubts = state.doubts;
      }
      renderDoubtsList();
      toast("Punto critico aggiunto");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      setButtonLoading(btn, false);
    }
  };
  $("btn-integrate-doubts").onclick = integrateDoubtsIntoNote;

  // Quiz
  $("btn-generate-quiz").onclick = generateQuiz;

  // Fonti v2 quick-add segmented tabs
  document.querySelectorAll(".sources-v2-tabs [data-src-tab]").forEach((tabBtn) => {
    tabBtn.onclick = () => {
      const target = tabBtn.dataset.srcTab;
      document.querySelectorAll(".sources-v2-tabs [data-src-tab]").forEach((b) => {
        const isAct = b.dataset.srcTab === target;
        b.classList.toggle("active", isAct);
        b.setAttribute("aria-selected", isAct ? "true" : "false");
      });
      document.querySelectorAll(".sources-v2-pane[data-src-pane]").forEach((p) => {
        p.classList.toggle("active", p.dataset.srcPane === target);
      });
    };
  });

  // Capture & Queue + Vault Tools
  if ($("btn-open-capture")) $("btn-open-capture").onclick = openCaptureView;
  if ($("btn-refresh-jobs")) $("btn-refresh-jobs").onclick = loadCaptureJobs;
  if ($("capture-course-select")) {
    $("capture-course-select").onchange = () => loadCaptureLessonsForCourse($("capture-course-select").value);
  }
  if ($("btn-capture-more-opts")) {
    $("btn-capture-more-opts").onclick = () => {
      const dr = $("capture-advanced-drawer");
      if (!dr) return;
      const isHidden = dr.classList.toggle("hidden");
      $("btn-capture-more-opts").textContent = isHidden ? "Opzioni ▾" : "Opzioni ▴";
      $("btn-capture-more-opts").setAttribute("aria-expanded", isHidden ? "false" : "true");
    };
  }
  const updateCaptureFilesLabel = () => {
    const inp = $("capture-files");
    const lbl = $("capture-files-summary");
    if (!lbl) return;
    const files = inp?.files;
    if (!files || files.length === 0) lbl.textContent = "Trascina o scegli foto/PDF";
    else if (files.length === 1) lbl.textContent = files[0].name;
    else lbl.textContent = `${files.length} file selezionati`;
  };
  if ($("capture-files")) {
    $("capture-files").addEventListener("change", updateCaptureFilesLabel);
  }
  const capDrop = document.querySelector(".capture-v2-drop");
  if (capDrop) {
    capDrop.addEventListener("dragover", (e) => {
      e.preventDefault();
      capDrop.classList.add("is-dragover");
    });
    capDrop.addEventListener("dragleave", () => capDrop.classList.remove("is-dragover"));
    capDrop.addEventListener("drop", (e) => {
      e.preventDefault();
      capDrop.classList.remove("is-dragover");
      const dt = e.dataTransfer;
      const inp = $("capture-files");
      if (dt?.files?.length && inp) {
        try {
          inp.files = dt.files;
          updateCaptureFilesLabel();
        } catch {
          // ignore browsers blocking programmatic FileList assignment
        }
      }
    });
  }
  if ($("btn-capture-upload")) $("btn-capture-upload").onclick = submitCaptureUpload;

  if ($("btn-open-vault-tools")) $("btn-open-vault-tools").onclick = openVaultToolsView;
  if ($("btn-open-planner")) {
    $("btn-open-planner").onclick = () => {
      if (window.TeoPlanner?.open) window.TeoPlanner.open();
    };
  }
  if (window.TeoPlanner?.init) {
    window.TeoPlanner.init();
  }
  if ($("btn-refresh-vault-tools")) $("btn-refresh-vault-tools").onclick = loadVaultToolsData;
  if ($("btn-vt-rebuild")) {
    $("btn-vt-rebuild").onclick = () =>
      runVaultTool("/api/vault/rebuild-artifacts", { folder: $("vault-tools-folder").value }, "Rigenerazione _Indice.md");
  }
  if ($("btn-vt-norm-dry")) {
    $("btn-vt-norm-dry").onclick = () =>
      runVaultTool("/api/vault/normalize-links", { folder: $("vault-tools-folder").value, dry_run: true }, "Anteprima normalizzazione wikilink");
  }
  if ($("btn-vt-norm-apply")) {
    $("btn-vt-norm-apply").onclick = () =>
      runVaultTool("/api/vault/normalize-links", { folder: $("vault-tools-folder").value, dry_run: false, rebuild_indexes: true }, "Normalizzazione wikilink applicata");
  }
  if ($("btn-vt-clean-dry")) {
    $("btn-vt-clean-dry").onclick = () =>
      runVaultTool("/api/vault/clean-links", { folder: $("vault-tools-folder").value, dry_run: true }, "Anteprima pulizia wikilink orfani");
  }
  if ($("btn-vt-clean-apply")) {
    $("btn-vt-clean-apply").onclick = () =>
      runVaultTool("/api/vault/clean-links", { folder: $("vault-tools-folder").value, dry_run: false, rebuild_indexes: true }, "Pulizia wikilink orfani applicata");
  }
  if ($("btn-vt-renum-dry")) {
    $("btn-vt-renum-dry").onclick = () => {
      const folder = $("vault-tools-folder").value;
      if (!folder) return toast("Seleziona una cartella materia specifica per rinumerare", "err");
      runVaultTool("/api/vault/renumber", { folder, dry_run: true }, "Anteprima rinumerazione note");
    };
  }
  if ($("btn-vt-renum-apply")) {
    $("btn-vt-renum-apply").onclick = async () => {
      const folder = $("vault-tools-folder").value;
      if (!folder) return toast("Seleziona una cartella materia specifica per rinumerare", "err");
      await runVaultTool("/api/vault/renumber", { folder, dry_run: false }, "Rinumerazione applicata");
      await loadBootstrap();
    };
  }

  initQuickSearchAndShortcuts();
  window.addEventListener("hashchange", async () => {
    const route = parseUrlHash();
    if (!route) return;
    if (route.today && window.TeoToday?.open) {
      await window.TeoToday.open({ updateHash: false });
      return;
    }
    if (route.planner && window.TeoPlanner?.open) {
      await window.TeoPlanner.open(route.subTab || "calendar", {
        threadId: route.threadId || null,
        updateHash: false,
      });
      return;
    }
    if (!state.courses.some((c) => c.id === route.courseId)) return;
    if (state.currentCourse?.id !== route.courseId) {
      await selectCourse(route.courseId, {
        updateHash: false,
        courseTab: route.courseTab || "lessons",
      });
    }
    if (route.lessonId && state.currentLessonDetail?.lesson?.id !== route.lessonId) {
      await openLesson(route.lessonId, route.tab);
    } else if (route.lessonId) {
      showTab(route.tab);
    } else {
      showView("course");
      showCourseTab(route.courseTab || "lessons", { updateHash: false });
    }
  });

  await loadBootstrap({ followHash: true });
  if (window.TeoPlanner?.handleGoogleAuthQueryParams) {
    await window.TeoPlanner.handleGoogleAuthQueryParams();
  }
});

// ---------------------------------------------------------------------------
// Acquisisci & Coda (Capture Jobs)
// ---------------------------------------------------------------------------

let _capturePollTimer = null;
let _selectedCaptureJobId = null;

function stopCapturePolling() {
  if (_capturePollTimer) {
    clearInterval(_capturePollTimer);
    _capturePollTimer = null;
  }
}

function startCapturePolling() {
  if (_capturePollTimer) return;
  _capturePollTimer = setInterval(() => {
    const view = $("view-capture");
    if (!view || !view.classList.contains("active")) {
      stopCapturePolling();
      return;
    }
    loadCaptureJobs(true);
  }, 4000);
}

async function openCaptureView() {
  showView("capture");
  populateCaptureCourseSelect();
  await loadCaptureJobs();
}

function populateCaptureCourseSelect() {
  const sel = $("capture-course-select");
  if (!sel) return;
  const prev = sel.value;
  sel.innerHTML = '<option value="">Nuovo corso / usa nome sotto</option>';
  for (const c of state.courses || []) {
    const opt = document.createElement("option");
    opt.value = c.id;
    opt.textContent = c.name;
    if (c.id === prev) opt.selected = true;
    sel.appendChild(opt);
  }
  loadCaptureLessonsForCourse(sel.value);

  const modelSel = $("capture-model-select");
  if (modelSel) {
    const prevM = modelSel.value;
    const defLabel = getSavedModel("vision_model");
    modelSel.innerHTML = `<option value="">Predefinito del server (${escapeHtml(defLabel)})</option>`;
    for (const m of state.models || []) {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = m.label;
      if (m.id === prevM) opt.selected = true;
      modelSel.appendChild(opt);
    }
  }
}

async function loadCaptureLessonsForCourse(courseId) {
  const sel = $("capture-lesson-select");
  if (!sel) return;
  sel.innerHTML = '<option value="">Crea nuove lezioni automaticamente</option>';
  if (!courseId) return;
  try {
    const data = await api(`/api/courses/${courseId}/lessons`);
    for (const l of data.lessons || []) {
      const opt = document.createElement("option");
      opt.value = l.id;
      opt.textContent = `${l.number_prefix ? l.number_prefix + " " : ""}${l.title}`;
      sel.appendChild(opt);
    }
  } catch {
    // Ignore transient errors
  }
}

function _jobStatusBadge(status) {
  const map = {
    uploaded: ["In coda", "badge-muted"],
    processing: ["Elaborazione...", "badge-accent"],
    completed: ["Pronto (da salvare)", "badge-accent"],
    saved: ["Salvato", "badge-accent"],
    failed: ["Errore", "badge-danger"],
    cancelled: ["Annullato", "badge-muted"],
  };
  const [label, cls] = map[status] || [status, "badge-muted"];
  return `<span class="badge ${cls}">${escapeHtml(label)}</span>`;
}

async function loadCaptureJobs(silent = false) {
  const listEl = $("capture-jobs-list");
  if (!listEl) return;
  try {
    const data = await api("/api/jobs?limit=30");
    const jobs = data.jobs || [];
    if ($("capture-queue-count")) $("capture-queue-count").textContent = String(jobs.length);
    const hasActive = jobs.some((j) => j.status === "uploaded" || j.status === "processing");
    if (hasActive) startCapturePolling();
    else stopCapturePolling();

    listEl.innerHTML = "";
    if (jobs.length === 0) {
      listEl.innerHTML = '<div class="muted small">Nessuna elaborazione in coda.</div>';
      return;
    }
    for (const j of jobs) {
      const el = document.createElement("div");
      el.className = `capture-job-item capture-v2-job-row${j.id === _selectedCaptureJobId ? " active" : ""}`;
      const ts = j.created_at ? formatRelativeTimeIt(j.created_at) : "";
      el.innerHTML = `
        <div class="row-between">
          <strong class="capture-v2-job-title">${escapeHtml(j.title || "Senza titolo")}</strong>
          ${_jobStatusBadge(j.status)}
        </div>
        <div class="capture-v2-job-meta">
          <span>${escapeHtml(j.course_name || "Corso non specificato")}</span>
          <span>· ${j.note_count || 0} note</span>
          ${ts ? `<span>· ${escapeHtml(ts)}</span>` : ""}
        </div>
        ${j.error ? `<div class="small" style="color:var(--danger);margin-top:4px">${escapeHtml(j.error)}</div>` : ""}
      `;
      el.onclick = () => openCaptureJobDetail(j.id);
      listEl.appendChild(el);
    }
    if (_selectedCaptureJobId && jobs.some((j) => j.id === _selectedCaptureJobId)) {
      const selJob = jobs.find((j) => j.id === _selectedCaptureJobId);
      if (selJob && (selJob.status === "completed" || selJob.status === "saved")) {
        // Keep user edits untouched if already open
      } else if (selJob) {
        await openCaptureJobDetail(_selectedCaptureJobId);
      }
    }
  } catch (err) {
    if (!silent) toast(err.message, "err");
  }
}

async function openCaptureJobDetail(jobId) {
  _selectedCaptureJobId = jobId;
  document.querySelectorAll("#capture-jobs-list .capture-job-item").forEach((el) => {
    el.classList.remove("active");
  });
  const wrap = $("capture-job-detail");
  if (!wrap) return;
  try {
    const data = await api(`/api/jobs/${jobId}`);
    const j = data.job;
    const notes = j.notes && j.notes.length > 0 ? j.notes : [{ title: j.title || "Nota", markdown: j.markdown || "" }];
    const warningsHtml = (j.warnings || []).length
      ? `<div class="info-callout" style="margin:.5rem 0"><strong>Avvisi:</strong><ul>${j.warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}</ul></div>`
      : "";
    const linksHtml = (j.links || []).length
      ? `<div class="small muted" style="margin:.4rem 0">Wikilink: ${j.links.map((lk) => `<span class="badge ${lk.exists ? "badge-obsidian" : "badge-muted"}" style="margin-right:.25rem">${escapeHtml(lk.target)}</span>`).join("")}</div>`
      : "";
    const vaultHtml = (j.vault_paths || []).length
      ? `<div class="small" style="margin:.4rem 0;color:var(--success)">Salvate: ${j.vault_paths.map((p) => `<code>${escapeHtml(p)}</code>`).join(", ")}</div>`
      : "";

    const canEdit = j.status === "completed" || j.status === "saved";
    const viewSwitchHtml = canEdit
      ? `<div class="capture-v2-view-switch" role="group" aria-label="Vista editor">
           <button type="button" class="active" data-cap-mode="split">Split</button>
           <button type="button" data-cap-mode="edit">Editor</button>
           <button type="button" data-cap-mode="preview">Anteprima</button>
         </div>`
      : "";

    const editorsHtml = notes
      .map(
        (n, idx) => `
        <div class="capture-note-editor capture-v2-note-card">
          <div class="capture-v2-note-head">
            <label class="small muted">Titolo nota ${notes.length > 1 ? idx + 1 : ""}</label>
            <input type="text" class="input input-sm input-full cap-note-title" data-idx="${idx}" value="${escapeHtml(n.title || "")}" />
          </div>
          <div class="capture-v2-editor-split" data-cap-split>
            <div class="capture-v2-pane-edit">
              <div class="capture-v2-pane-lbl">MARKDOWN</div>
              <textarea class="raw-editor cap-note-md" data-idx="${idx}" rows="12">${escapeHtml(n.markdown || "")}</textarea>
            </div>
            <div class="capture-v2-pane-preview">
              <div class="capture-v2-pane-lbl">ANTEPRIMA CON FORMULE</div>
              <div class="cap-note-preview markdown-body" data-idx="${idx}"></div>
            </div>
          </div>
        </div>`
      )
      .join("");

    wrap.innerHTML = `
      <div class="capture-v2-detail-head">
        <div>
          <div class="row-gap" style="align-items:center;">
            <h3 style="margin:0;">${escapeHtml(j.title || "Dettaglio job")}</h3>
            ${_jobStatusBadge(j.status)}
          </div>
          ${j.course_name ? `<div class="muted small">${escapeHtml(j.course_name)} · ${notes.length} ${notes.length === 1 ? "nota" : "note"}</div>` : ""}
        </div>
        ${viewSwitchHtml}
      </div>
      ${warningsHtml}
      ${linksHtml}
      ${vaultHtml}
      ${canEdit ? editorsHtml : `<div class="capture-v2-empty muted small">Stato attuale: <strong>${escapeHtml(j.status)}</strong>${j.error ? ` — ${escapeHtml(j.error)}` : ""}</div>`}
      <div class="capture-v2-detail-footer">
        <div class="row-gap wrap">
          ${j.status === "completed" ? '<button id="btn-cap-save-md" type="button" class="btn btn-secondary btn-sm">Salva modifiche</button>' : ""}
          ${j.status === "completed" ? '<button id="btn-cap-save-vault" type="button" class="btn btn-primary btn-sm">Salva nel vault e in Teo</button>' : ""}
        </div>
        <div class="row-gap">
          ${j.status === "failed" || j.status === "completed" ? '<button id="btn-cap-retry" type="button" class="btn btn-secondary btn-sm">Riprova</button>' : ""}
          <button id="btn-cap-delete" type="button" class="btn btn-danger-ghost btn-sm">Elimina</button>
        </div>
      </div>
    `;

    if (canEdit) {
      const renderCapPreview = (idx) => {
        const mdEl = wrap.querySelector(`.cap-note-md[data-idx="${idx}"]`);
        const pvEl = wrap.querySelector(`.cap-note-preview[data-idx="${idx}"]`);
        if (mdEl && pvEl) {
          pvEl.innerHTML = renderMarkdownWithMath(mdEl.value || "", "");
        }
      };
      wrap.querySelectorAll(".cap-note-md").forEach((ta) => {
        const idx = ta.dataset.idx;
        renderCapPreview(idx);
        let timer = null;
        ta.addEventListener("input", () => {
          clearTimeout(timer);
          timer = setTimeout(() => renderCapPreview(idx), 160);
        });
      });
      wrap.querySelectorAll("[data-cap-mode]").forEach((btn) => {
        btn.onclick = () => {
          const mode = btn.dataset.capMode;
          wrap.querySelectorAll("[data-cap-mode]").forEach((b) => b.classList.toggle("active", b.dataset.capMode === mode));
          wrap.querySelectorAll("[data-cap-split]").forEach((sp) => {
            sp.classList.toggle("is-edit-only", mode === "edit");
            sp.classList.toggle("is-preview-only", mode === "preview");
          });
        };
      });
    }

    const collectNotes = () => {
      const titles = [...wrap.querySelectorAll(".cap-note-title")];
      const mds = [...wrap.querySelectorAll(".cap-note-md")];
      return titles.map((tEl, i) => ({
        title: tEl.value.trim(),
        markdown: mds[i] ? mds[i].value : "",
      }));
    };

    if ($("btn-cap-save-md")) {
      $("btn-cap-save-md").onclick = async () => {
        const btn = $("btn-cap-save-md");
        setButtonLoading(btn, true, "Salvataggio...");
        try {
          await api(`/api/jobs/${jobId}/markdown`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ notes: collectNotes() }),
          });
          toast("Modifiche Markdown salvate");
          await openCaptureJobDetail(jobId);
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(btn, false);
        }
      };
    }

    if ($("btn-cap-save-vault")) {
      $("btn-cap-save-vault").onclick = async () => {
        const btn = $("btn-cap-save-vault");
        setButtonLoading(btn, true, "Salvataggio nel vault...");
        try {
          await api(`/api/jobs/${jobId}/markdown`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ notes: collectNotes() }),
          });
          const res = await api(`/api/jobs/${jobId}/save-to-vault`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
          });
          toast(res.message || "Note salvate nel vault");
          await loadBootstrap();
          populateCaptureCourseSelect();
          await loadCaptureJobs();
          await openCaptureJobDetail(jobId);
        } catch (err) {
          toast(err.message, "err");
        } finally {
          setButtonLoading(btn, false);
        }
      };
    }

    if ($("btn-cap-retry")) {
      $("btn-cap-retry").onclick = async () => {
        try {
          await api(`/api/jobs/${jobId}/retry`, { method: "POST" });
          toast("Job rimesso in coda");
          await loadCaptureJobs();
        } catch (err) {
          toast(err.message, "err");
        }
      };
    }

    if ($("btn-cap-delete")) {
      $("btn-cap-delete").onclick = async () => {
        try {
          await api(`/api/jobs/${jobId}`, { method: "DELETE" });
          _selectedCaptureJobId = null;
          wrap.innerHTML = '<div class="muted small">Job eliminato.</div>';
          await loadCaptureJobs();
          toast("Job eliminato");
        } catch (err) {
          toast(err.message, "err");
        }
      };
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function submitCaptureUpload() {
  const input = $("capture-files");
  const files = input?.files;
  if (!files || files.length === 0) return toast("Seleziona almeno una foto o un PDF", "err");

  const btn = $("btn-capture-upload");
  setButtonLoading(btn, true, "Caricamento...");
  const fd = new FormData();
  for (const f of files) fd.append("files", f);
  const courseId = $("capture-course-select")?.value || "";
  const courseName = $("capture-course-name")?.value.trim() || "";
  const lessonId = $("capture-lesson-select")?.value || "";
  if (courseId) fd.append("course_id", courseId);
  if (courseName) fd.append("course", courseName);
  if (lessonId) fd.append("lesson_id", lessonId);
  if ($("capture-date")?.value) fd.append("lesson_date", $("capture-date").value);
  if ($("capture-title")?.value.trim()) fd.append("title", $("capture-title").value.trim());
  if ($("capture-tags")?.value.trim()) fd.append("tags", $("capture-tags").value.trim());
  if ($("capture-notes")?.value.trim()) fd.append("user_notes", $("capture-notes").value.trim());
  if ($("capture-model-select")?.value) fd.append("model", $("capture-model-select").value);

  try {
    const res = await api("/api/uploads", { method: "POST", body: fd });
    input.value = "";
    if ($("capture-files-summary")) $("capture-files-summary").textContent = "Trascina o scegli foto/PDF";
    _selectedCaptureJobId = res.job?.id || null;
    toast("File caricati: analisi Vision avviata");
    await loadCaptureJobs();
    if (_selectedCaptureJobId) await openCaptureJobDetail(_selectedCaptureJobId);
  } catch (err) {
    toast(err.message, "err");
  } finally {
    setButtonLoading(btn, false);
  }
}

// ---------------------------------------------------------------------------
// Strumenti Vault & WebDAV
// ---------------------------------------------------------------------------

async function openVaultToolsView() {
  showView("vault-tools");
  await loadVaultToolsData();
}

async function loadVaultToolsData() {
  const folderSel = $("vault-tools-folder");
  const davEl = $("vault-webdav-status");
  try {
    const [fData, wData] = await Promise.all([api("/api/vault/folders"), api("/api/vault/webdav-status")]);
    if (folderSel) {
      const prev = folderSel.value;
      folderSel.innerHTML = '<option value="">Tutto il vault</option>';
      for (const f of fData.folders || []) {
        if (!f.rel_path) continue;
        const opt = document.createElement("option");
        opt.value = f.rel_path;
        opt.textContent = `${f.rel_path} (${f.note_count} note)`;
        if (f.rel_path === prev) opt.selected = true;
        folderSel.appendChild(opt);
      }
    }
    if (davEl) {
      davEl.innerHTML = `
        <div class="vault-v2-stat">
          <span class="vault-v2-stat-lbl">Stato Server</span>
          <div class="vault-v2-stat-val">${wData.enabled ? '<span class="badge badge-success">Attivo</span>' : '<span class="badge badge-muted">Disabilitato</span>'}</div>
        </div>
        <div class="vault-v2-stat">
          <span class="vault-v2-stat-lbl">Percorso HTTP</span>
          <div class="vault-v2-stat-val mono">${escapeHtml(wData.path || "/webdav")}</div>
        </div>
        <div class="vault-v2-stat">
          <span class="vault-v2-stat-lbl">Utente &amp; Password</span>
          <div class="vault-v2-stat-val"><code class="mono">${escapeHtml(wData.username || "teo")}</code> · ${wData.password_configured ? "configurata" : "mancante (.env)"}</div>
        </div>
        <div class="vault-v2-stat">
          <span class="vault-v2-stat-lbl">Pulizia link orfani</span>
          <div class="vault-v2-stat-val">${wData.auto_clean_links ? '<span class="badge badge-accent">Attiva</span>' : '<span class="badge badge-muted">Disattivata</span>'}</div>
        </div>
      `;
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

async function runVaultTool(endpoint, payload, label) {
  const out = $("vault-tools-output");
  const badge = $("vault-tools-op-badge");
  if (badge) {
    badge.textContent = "In corso…";
    badge.className = "badge badge-accent";
  }
  if (out) out.innerHTML = '<div class="muted small">Esecuzione in corso...</div>';
  try {
    const res = await api(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    if (badge) {
      badge.textContent = "Completato";
      badge.className = "badge badge-success";
    }
    if (out) {
      const summaryEntries = Object.entries(res || {})
        .filter(([, v]) => typeof v === "number" || typeof v === "boolean")
        .slice(0, 6)
        .map(([k, v]) => `<span class="badge badge-muted mono">${escapeHtml(k)}: ${escapeHtml(String(v))}</span>`)
        .join("");
      out.innerHTML = `
        <div class="vault-v2-out-head">
          <strong>${escapeHtml(label)}</strong>
          <div class="row-gap wrap">${summaryEntries}</div>
        </div>
        <pre class="vault-v2-pre">${escapeHtml(JSON.stringify(res, null, 2))}</pre>
      `;
    }
    toast(label);
  } catch (err) {
    if (badge) {
      badge.textContent = "Errore";
      badge.className = "badge badge-danger";
    }
    if (out) out.innerHTML = `<div style="color:var(--danger)">Errore: ${escapeHtml(err.message)}</div>`;
    toast(err.message, "err");
  }
}


// ---------------------------------------------------------------------------
// Quick Search (Ctrl+K) & Keyboard Shortcuts
// ---------------------------------------------------------------------------

function initQuickSearchAndShortcuts() {
  const backdrop = $("quick-search-backdrop");
  const input = $("quick-search-input");
  const resultsEl = $("quick-search-results");
  const triggerBtn = $("btn-open-quick-search");
  let activeIdx = 0;
  let currentMatches = [];
  let loadingLessons = false;

  const isQuickSearchOpen = () => backdrop && !backdrop.classList.contains("hidden");
  const isModalOpen = () => $("modal-backdrop") && !$("modal-backdrop").classList.contains("hidden");

  const closeQuickSearch = () => {
    if (backdrop) backdrop.classList.add("hidden");
  };

  const ensureAllLessonsCached = async () => {
    if (loadingLessons) return;
    const missing = (state.courses || []).filter((c) => !state.lessonsByCourseCache.has(c.id));
    if (missing.length === 0) return;
    loadingLessons = true;
    try {
      await Promise.all(
        missing.map(async (c) => {
          try {
            const res = await api(`/api/courses/${c.id}/lessons`);
            state.lessonsByCourseCache.set(c.id, res.lessons || []);
          } catch {
            // Skip failed course
          }
        })
      );
    } finally {
      loadingLessons = false;
    }
  };

  const renderResults = () => {
    if (!resultsEl || !input) return;
    const q = input.value.trim().toLowerCase();
    const items = [];

    for (const c of state.courses || []) {
      const hayCourse = `${c.name} ${c.obsidian_folder || ""}`.toLowerCase();
      if (!q || hayCourse.includes(q)) {
        items.push({
          kind: "course",
          courseId: c.id,
          title: c.name,
          subtitle: `Corso · ${c.total_lessons || 0} lezioni`,
        });
      }
      const lessons = state.lessonsByCourseCache.get(c.id) || [];
      for (const l of lessons) {
        const prefix = l.number_prefix ? `${l.number_prefix} ` : "";
        const hayLesson = `${prefix}${l.title} ${c.name}`.toLowerCase();
        if (!q || hayLesson.includes(q)) {
          items.push({
            kind: "lesson",
            courseId: c.id,
            lessonId: l.id,
            title: `${prefix}${l.title}`,
            subtitle: c.name,
            obsidianUri: l.obsidian_uri || "",
          });
        }
      }
    }

    currentMatches = items.slice(0, 30);
    if (activeIdx >= currentMatches.length) activeIdx = 0;

    if (currentMatches.length === 0) {
      resultsEl.innerHTML = `<div class="muted small" style="padding:10px;">${loadingLessons ? "Caricamento lezioni..." : "Nessun risultato trovato."}</div>`;
      return;
    }

    resultsEl.innerHTML = currentMatches
      .map(
        (it, idx) => `
        <button type="button" class="quick-search-item${idx === activeIdx ? " active" : ""}" data-idx="${idx}">
          <div class="quick-search-main">
            <div class="quick-search-title">${escapeHtml(it.title)}</div>
            <div class="quick-search-sub">${escapeHtml(it.subtitle)}</div>
          </div>
          <div class="quick-search-meta">
            ${it.obsidianUri ? `<span class="quick-search-obs" data-obs-uri="${escapeHtml(it.obsidianUri)}" title="Apri direttamente in Obsidian">↗ Obsidian</span>` : ""}
            <span class="badge ${it.kind === "course" ? "badge-accent" : "badge-muted"}">${it.kind === "course" ? "Corso" : "Lezione"}</span>
          </div>
        </button>`
      )
      .join("");

    resultsEl.querySelectorAll(".quick-search-item").forEach((btn) => {
      btn.onclick = (e) => {
        const obsEl = e.target.closest(".quick-search-obs");
        const item = currentMatches[Number(btn.dataset.idx)];
        if (obsEl || ((e.ctrlKey || e.metaKey) && item?.obsidianUri)) {
          e.preventDefault();
          e.stopPropagation();
          closeQuickSearch();
          openInObsidianUri(obsEl?.dataset.obsUri || item.obsidianUri);
          return;
        }
        activateMatch(Number(btn.dataset.idx));
      };
    });
  };

  const activateMatch = async (idx) => {
    const item = currentMatches[idx];
    if (!item) return;
    closeQuickSearch();
    if (item.kind === "course") {
      await selectCourse(item.courseId);
    } else {
      if (state.currentCourse?.id !== item.courseId) {
        await selectCourse(item.courseId, { updateHash: false });
      }
      await openLesson(item.lessonId);
    }
  };

  const openQuickSearch = async () => {
    if (!backdrop || !input) return;
    closeModal();
    activeIdx = 0;
    input.value = "";
    backdrop.classList.remove("hidden");
    renderResults();
    input.focus();
    await ensureAllLessonsCached();
    if (isQuickSearchOpen()) renderResults();
  };

  if (triggerBtn) triggerBtn.onclick = openQuickSearch;
  if (backdrop) {
    backdrop.onclick = (e) => {
      if (e.target === backdrop) closeQuickSearch();
    };
  }
  if (input) {
    input.addEventListener("input", () => {
      activeIdx = 0;
      renderResults();
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (currentMatches.length > 0) {
          activeIdx = (activeIdx + 1) % currentMatches.length;
          renderResults();
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (currentMatches.length > 0) {
          activeIdx = (activeIdx - 1 + currentMatches.length) % currentMatches.length;
          renderResults();
        }
      } else if (e.key === "Enter") {
        e.preventDefault();
        activateMatch(activeIdx);
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeQuickSearch();
      }
    });
  }

  document.addEventListener("keydown", (e) => {
    const keyLow = (e.key || "").toLowerCase();
    if ((e.ctrlKey || e.metaKey) && keyLow === "k") {
      e.preventDefault();
      if (isQuickSearchOpen()) closeQuickSearch();
      else openQuickSearch();
      return;
    }

    if (e.key === "Escape") {
      if (isQuickSearchOpen()) {
        e.preventDefault();
        closeQuickSearch();
        return;
      }
      if (isModalOpen()) {
        e.preventDefault();
        closeModal();
        return;
      }
    }

    if ((e.ctrlKey || e.metaKey) && keyLow === "s") {
      if (isModalOpen() && $("not-save-btn")) {
        e.preventDefault();
        $("not-save-btn").click();
        return;
      }
      const edWrap = $("theory-editor-wrap");
      if (edWrap && !edWrap.classList.contains("hidden") && $("btn-save-raw-md")) {
        e.preventDefault();
        $("btn-save-raw-md").click();
        return;
      }
    }

    const activeEl = document.activeElement;
    const isNonTextInput =
      activeEl?.tagName === "INPUT" &&
      ["radio", "checkbox", "button", "submit", "reset"].includes((activeEl.type || "").toLowerCase());
    const isTyping =
      activeEl &&
      !isNonTextInput &&
      (activeEl.tagName === "INPUT" ||
        activeEl.tagName === "TEXTAREA" ||
        activeEl.tagName === "SELECT" ||
        activeEl.isContentEditable);
    if (isTyping || isModalOpen() || isQuickSearchOpen()) return;

    const inLessonView = $("view-lesson")?.classList.contains("active");
    if (!inLessonView) return;

    if (e.altKey && !e.ctrlKey && !e.metaKey) {
      const tabMap = { "1": "theory", "2": "sources", "3": "chat", "4": "quiz" };
      if (tabMap[e.key]) {
        e.preventDefault();
        showTab(tabMap[e.key]);
        return;
      }
    }

    if (!e.altKey && !e.ctrlKey && !e.metaKey && state.currentTab === "quiz" && !state.activeQuizResult) {
      const num = Number(e.key);
      if (num >= 1 && num <= 4) {
        const cards = Array.from(document.querySelectorAll("#quiz-runner .quiz-question-card"));
        let targetCard = cards.find((c) => c.contains(activeEl));
        if (!targetCard) {
          targetCard = cards.find((c) => !c.querySelector('input[type="radio"]:checked')) || cards[0];
        }
        const optInputs = targetCard ? Array.from(targetCard.querySelectorAll('input[type="radio"]')) : [];
        const opt = optInputs[num - 1];
        if (opt && !opt.disabled) {
          e.preventDefault();
          opt.checked = true;
          opt.dispatchEvent(new Event("change", { bubbles: true }));
        }
      }
    }
  });
}
