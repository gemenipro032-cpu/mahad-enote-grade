/* ==================== CONFIG & SUBJECT META ==================== */
const SUBJECT_META = {
  Tarbiyo:     { icon: "🕌", color: "#10b981" },
  Somali:      { icon: "🇸🇴", color: "#38bdf8" },
  Arabic:      { icon: "📖", color: "#f59e0b" },
  English:     { icon: "🇬🇧", color: "#6366f1" },
  Mathematics: { icon: "📐", color: "#ef4444" },
  Physics:     { icon: "⚡", color: "#8b5cf6" },
  Chemistry:   { icon: "🧪", color: "#ec4899" },
  Biology:     { icon: "🧬", color: "#22c55e" },
  History:     { icon: "🏛️", color: "#d97706" },
  Geography:   { icon: "🌍", color: "#14b8a6" },
  Business:    { icon: "💼", color: "#eab308" },
  Technology:  { icon: "💻", color: "#3b82f6" },
  Guud:        { icon: "📘", color: "#94a3b8" }
};

const EXAMS = {
  shahriga1: { label: "Shahriga 1aad (20%)", short: "Shahriga 1", perSub: 20, totalMax: 240, pass: 120, yellowMax: 160 },
  nisfi:     { label: "Nisfi (30%)",         short: "Nisfi",      perSub: 30, totalMax: 360, pass: 180, yellowMax: 240 },
  shahriga2: { label: "Shahriga 2aad (20%)", short: "Shahriga 2", perSub: 20, totalMax: 240, pass: 120, yellowMax: 160 },
  final:     { label: "Final Exam (30%)",    short: "Final",      perSub: 30, totalMax: 360, pass: 180, yellowMax: 240 }
};

const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (tg) { tg.ready(); tg.expand(); }

/* ==================== APPLICATION STATE ==================== */
let STATE = {
  user: { id: 0, first_name: "Arday", username: "", is_admin: false },
  config: {
    subjects: [
      "Tarbiyo", "Somali", "Arabic", "English",
      "Mathematics", "Physics", "Chemistry", "Biology",
      "History", "Geography", "Business", "Technology"
    ],
    classes: ["Form 1", "Form 2", "Form 3", "Form 4"],
    ai_enabled: true
  },
  settings: {
    full_name: "",
    grade_level: "Form 4",
    theme: localStorage.getItem("mahad_theme") || "dark",
    mode: "balanced",
    language: "so",
    goal_score: 600,
    exam_name: "Imtixaanka Xiga",
    exam_date: "",
    xp: 0,
    level: 1,
    streak_days: 0,
    notify_enabled: true,
    study_minutes_total: 0
  },
  notes: [],
  grades: { shahriga1: {}, nisfi: {}, shahriga2: {}, final: {} },
  pdfs: [],
  favorites: new Set(),
  flashcards: [],
  quizzes: [],
  plans: [],
  challenges: [],
  ai_status: { user_today: 0, user_limit: 25, global_today: 0, global_limit: 750, ai_enabled: true, paused: false },
  admin: null,

  // UI Filters
  currentExam: "shahriga1",
  noteFilterSub: "Dhammaan",
  noteFilterTag: "",
  pdfFilterClass: "Dhammaan",
  pdfFilterCat: "book",
  pdfFilterSub: "Dhammaan",
  fcFilterSub: "Dhammaan",
  fcQueueIndex: 0,
  planType: "daily",

  // AI Tutor temp state
  aiPendingFile: null,
  lastAiAnswer: null,

  // Active Quiz state
  activeQuiz: null,
  quizAnswers: {},
  quizTimerId: null,
  quizSecLeft: 0
};

// Study Timer state
let timerTotalSec = 25 * 60;
let timerLeftSec = 25 * 60;
let timerInterval = null;
let timerIsBreak = false;

// Voice Reader (TTS) state
let ttsVoices = [];
let ttsRate = 1.0;

/* ==================== HELPERS ==================== */
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, m => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[m]));
}

function getSubMeta(sub) {
  return SUBJECT_META[sub] || { icon: "📘", color: "#6366f1" };
}

function subBadgeHtml(sub) {
  const m = getSubMeta(sub);
  return `<span class="badge" style="background:${m.color}22;color:${m.color};border:1px solid ${m.color}55">${m.icon} ${esc(sub)}</span>`;
}

function showToast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), 3000);
}

function closeModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.remove("open");
}

async function api(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    "X-Telegram-Init-Data": tg ? (tg.initData || "") : "",
    ...(options.headers || {})
  };
  const resp = await fetch(path, { ...options, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (data.ai_status) {
      STATE.ai_status = data.ai_status;
      renderAiQuotaBar();
    }
    throw new Error(data.error || `HTTP ${resp.status}`);
  }
  return data;
}

/* ==================== THEME & NAVIGATION ==================== */
function applyTheme(theme) {
  const t = theme === "light" ? "light" : "dark";
  STATE.settings.theme = t;
  document.documentElement.setAttribute("data-theme", t);
  localStorage.setItem("mahad_theme", t);
  const btn = document.getElementById("themeToggle");
  if (btn) btn.textContent = t === "dark" ? "☀️" : "🌙";
  if (tg && tg.setHeaderColor) {
    try { tg.setHeaderColor(t === "dark" ? "#10172d" : "#ffffff"); } catch (_) {}
  }
  if (document.getElementById("sec-progress")?.classList.contains("active")) {
    renderProgressCharts();
  }
}

async function toggleTheme() {
  const next = STATE.settings.theme === "dark" ? "light" : "dark";
  applyTheme(next);
  try { await api("/api/settings", { method: "POST", body: JSON.stringify({ theme: next }) }); } catch (_) {}
}

function switchTab(sec) {
  document.getElementById("globalSearchResults")?.classList.remove("open");
  document.querySelectorAll(".section").forEach(s => s.classList.remove("active"));
  const target = document.getElementById(`sec-${sec}`);
  if (target) target.classList.add("active");

  const navMap = {
    menu: "menu", dashboard: "dashboard", ai: "ai", grades: "grades", notes: "notes"
  };
  document.querySelectorAll(".nav-btn").forEach(b => {
    b.classList.toggle("active", b.dataset.sec === (navMap[sec] || ""));
  });

  window.scrollTo({ top: 0, behavior: "smooth" });

  if (sec === "dashboard" || sec === "menu") renderDashboard();
  else if (sec === "ai") renderAiQuotaBar();
  else if (sec === "exam") renderPastQuizzes();
  else if (sec === "grades") { renderExamUI(); setTimeout(renderReportCard, 60); }
  else if (sec === "notes") renderNotes();
  else if (sec === "flashcards") renderFlashcards();
  else if (sec === "plan") renderPlans();
  else if (sec === "library") renderLibrary();
  else if (sec === "achievements") renderAchievements();
  else if (sec === "voice") renderVoiceSection();
  else if (sec === "progress") setTimeout(renderProgressCharts, 60);
  else if (sec === "settings") renderSettingsForm();
  else if (sec === "admin") renderAdminPanel();
}

/* ==================== GLOBAL SEARCH ==================== */
function handleGlobalSearch() {
  const q = (document.getElementById("globalSearchInput")?.value || "").trim().toLowerCase();
  const box = document.getElementById("globalSearchResults");
  if (!box) return;
  if (!q) { box.classList.remove("open"); box.innerHTML = ""; return; }

  const hits = [];
  STATE.config.subjects.forEach(s => {
    if (s.toLowerCase().includes(q)) {
      const m = getSubMeta(s);
      hits.push({ label: `${m.icon} Maadada: ${s}`, sub: "Fur Notes & PDF", fn: () => jumpToSubjectNotes(s) });
    }
  });
  STATE.notes.forEach(n => {
    if (`${n.title} ${n.content} ${n.subject} ${n.tags}`.toLowerCase().includes(q)) {
      hits.push({ label: `📓 ${n.title}`, sub: n.subject, fn: () => { switchTab("notes"); openNoteModal(n.id); } });
    }
  });
  STATE.pdfs.forEach(p => {
    if (`${p.title} ${p.subject} ${p.class_name}`.toLowerCase().includes(q)) {
      hits.push({ label: `📚 ${p.title}`, sub: `${p.class_name} • ${p.subject}`, fn: () => { STATE.pdfFilterSub = p.subject; renderLibraryChips(); switchTab("library"); } });
    }
  });
  STATE.plans.forEach(pl => {
    if (`${pl.task_title} ${pl.subject}`.toLowerCase().includes(q)) {
      hits.push({ label: `📅 ${pl.task_title}`, sub: pl.subject, fn: () => switchTab("plan") });
    }
  });

  if (!hits.length) {
    box.innerHTML = `<div class="muted" style="padding:10px">Wax natiijo ah lama helin "${esc(q)}"</div>`;
  } else {
    box.innerHTML = hits.slice(0, 8).map((h, i) => `
      <div class="search-hit" data-hit="${i}">
        <div>
          <div style="font-size:13px;font-weight:800">${esc(h.label)}</div>
          <div class="muted">${esc(h.sub)}</div>
        </div>
        <span class="muted">→</span>
      </div>
    `).join("");
    box.querySelectorAll(".search-hit").forEach((el, i) => {
      el.onclick = () => {
        box.classList.remove("open");
        document.getElementById("globalSearchInput").value = "";
        hits[i].fn();
      };
    });
  }
  box.classList.add("open");
}

function jumpToSubjectNotes(subject) {
  STATE.noteFilterSub = subject;
  STATE.noteFilterTag = "";
  renderNoteChips();
  switchTab("notes");
}

function jumpToSubjectPdf(subject) {
  STATE.pdfFilterSub = subject;
  renderLibraryChips();
  switchTab("library");
}

/* ==================== POPULATE DYNAMIC SELECTS ==================== */
function populateSubjectSelects() {
  const subs = STATE.config.subjects;
  const classes = STATE.config.classes;

  const setOpts = (id, list, includeGuud = false) => {
    const el = document.getElementById(id);
    if (!el) return;
    const prev = el.value;
    const items = includeGuud ? ["Guud", ...list] : [...list];
    el.innerHTML = items.map(s => `<option value="${esc(s)}">${getSubMeta(s).icon} ${esc(s)}</option>`).join("");
    if (prev && items.includes(prev)) el.value = prev;
  };

  setOpts("aiSubjectSelect", subs, true);
  setOpts("quizSubject", subs, false);
  setOpts("fcAiSubject", subs, false);
  setOpts("fcModalSub", subs, false);
  setOpts("planSubject", subs, false);
  setOpts("noteSubjectInput", subs, true);

  const gl = document.getElementById("setGradeLevel");
  if (gl) {
    gl.innerHTML = classes.map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    gl.value = STATE.settings.grade_level || classes[classes.length - 1] || "Form 4";
  }

  renderNoteChips();
  renderLibraryChips();
  renderFlashcardChips();
}

/* ==================== ANALYTICS (REAL SCORES ONLY) ==================== */
function getOverallStatus(score) {
  if (score < 600) return { cls: "status-red", fill: "fill-red", badge: "badge-red", emoji: "😱", label: "Khatar (Ka hooseeya 600) — Dedaal degdeg ah!", color: "#ef4444" };
  if (score <= 800) return { cls: "status-yellow", fill: "fill-yellow", badge: "badge-yellow", emoji: "💪", label: "Dhexdhexaad (600–800) — Waad baastay, kor u sii qaad!", color: "#f59e0b" };
  return { cls: "status-green", fill: "fill-green", badge: "badge-green", emoji: "🏆", label: "Guul Weyn (801–1200) — Hambalyo!", color: "#10b981" };
}

function getExamStatus(examKey, score) {
  const ex = EXAMS[examKey];
  if (score < ex.pass) return { cls: "status-red", emoji: "😱", label: `Digniin: Xadka baasidda waa ${ex.pass}+` };
  if (score <= ex.yellowMax) return { cls: "status-yellow", emoji: "💪", label: `Dhexdhexaad: Waad baastay (${ex.pass}–${ex.yellowMax}), sii kordhi!` };
  return { cls: "status-green", emoji: "🏆", label: `Guul Weyn! (${ex.yellowMax + 1}–${ex.totalMax})` };
}

function computeAnalytics() {
  const subs = STATE.config.subjects;
  const examTotals = {};
  const enteredExams = [];
  for (const k of Object.keys(EXAMS)) {
    const map = STATE.grades[k] || {};
    let sum = 0, hasAny = false;
    for (const s of subs) {
      if (map[s] !== undefined && map[s] !== null && map[s] !== "") {
        sum += Number(map[s]) || 0;
        hasAny = true;
      }
    }
    examTotals[k] = Number(sum.toFixed(1));
    if (hasAny) enteredExams.push(k);
  }

  const subjectTotals = {};
  const subjectEnteredMax = {};
  let overallTotal = 0;
  let totalEnteredMax = 0;

  for (const s of subs) {
    let sSum = 0, sMax = 0;
    for (const k of Object.keys(EXAMS)) {
      const v = STATE.grades[k]?.[s];
      if (v !== undefined && v !== null && v !== "") {
        sSum += Number(v) || 0;
        sMax += EXAMS[k].perSub;
      }
    }
    subjectTotals[s] = Number(sSum.toFixed(1));
    subjectEnteredMax[s] = sMax;
    overallTotal += sSum;
    totalEnteredMax += sMax;
  }
  overallTotal = Number(overallTotal.toFixed(1));

  const withData = subs.filter(s => subjectEnteredMax[s] > 0);
  let best = null, worst = null;
  const weakList = [];
  for (const s of withData) {
    const pct = (subjectTotals[s] / subjectEnteredMax[s]) * 100;
    if (!best || pct > best.pct) best = { subject: s, score: subjectTotals[s], max: subjectEnteredMax[s], pct };
    if (!worst || pct < worst.pct) worst = { subject: s, score: subjectTotals[s], max: subjectEnteredMax[s], pct };
    if (pct < 50) weakList.push({ subject: s, score: subjectTotals[s], max: subjectEnteredMax[s], pct });
  }
  weakList.sort((a, b) => a.pct - b.pct);

  const maxPossibleAll = subs.length * 100;
  const remainingMax = Object.keys(EXAMS)
    .filter(k => !enteredExams.includes(k))
    .reduce((acc, k) => acc + (EXAMS[k].perSub * subs.length), 0);

  const avgPct = totalEnteredMax > 0 ? Number(((overallTotal / totalEnteredMax) * 100).toFixed(1)) : null;

  return {
    examTotals, enteredExams, subjectTotals, subjectEnteredMax,
    overallTotal, totalEnteredMax, maxPossibleAll, avgPct,
    best, worst, weakList, remainingMax
  };
}

/* ==================== DASHBOARD & PROFILE ==================== */
function renderHeaderAndProfile() {
  const name = STATE.settings.full_name || STATE.user.first_name || "Arday";
  const grade = STATE.settings.grade_level || "Form 4";
  const xp = Number(STATE.settings.xp || 0);
  const lvl = Number(STATE.settings.level || 1);
  const streak = Number(STATE.settings.streak_days || 0);
  const mins = Number(STATE.settings.study_minutes_total || 0);
  const initial = (name[0] || "A").toUpperCase();

  document.getElementById("userGreeting").textContent = `${name} • ${grade}`;
  document.getElementById("topXpPill").textContent = `⭐ Lvl ${lvl} • ${xp} XP`;

  document.getElementById("menuAvatar").textContent = initial;
  document.getElementById("menuStudentName").textContent = name;
  document.getElementById("menuStudentMeta").textContent = `${grade} • 🔥 ${streak} maalmood • ⏱️ ${mins}m`;

  document.getElementById("dashAvatar").textContent = initial;
  document.getElementById("dashStudentName").textContent = name;
  document.getElementById("dashStudentClass").textContent = `${grade} • Level ${lvl} (${xp} XP)`;
  document.getElementById("dashStreakBadge").textContent = `🔥 ${streak} maalmood`;
  document.getElementById("dashStudyMins").textContent = `⏱️ ${mins} daqiiqo`;

  const admTile = document.getElementById("adminMenuTile");
  if (admTile) admTile.style.display = STATE.user.is_admin ? "flex" : "none";
}

function renderDashboard() {
  renderHeaderAndProfile();
  const a = computeAnalytics();
  const banner = document.getElementById("overallBanner");
  const bar = document.getElementById("overallBar");

  if (!a.enteredExams.length) {
    banner.className = "status-banner";
    document.getElementById("overallScoreText").textContent = "Weli lama gelin";
    document.getElementById("overallEmoji").textContent = "📊";
    document.getElementById("overallStatusLabel").textContent = "Geli dhibcahaaga dhabta ah qaybta Grades (lama muujinayo dhibco been ah)";
    bar.className = "progress-fill fill-purple";
    bar.style.width = "0%";
    document.getElementById("avgPctText").textContent = "—";
    document.getElementById("bestSubText").textContent = "—";
    document.getElementById("worstSubText").textContent = "—";
    document.getElementById("goalRemainText").textContent = "—";
  } else {
    const st = getOverallStatus(a.overallTotal);
    banner.className = `status-banner ${st.cls}`;
    document.getElementById("overallScoreText").textContent = `${a.overallTotal} / ${a.maxPossibleAll}`;
    document.getElementById("overallEmoji").textContent = st.emoji;
    document.getElementById("overallStatusLabel").textContent = st.label;
    bar.className = `progress-fill ${st.fill}`;
    bar.style.width = `${Math.min(100, (a.overallTotal / a.maxPossibleAll) * 100)}%`;

    document.getElementById("avgPctText").textContent = a.avgPct !== null ? `${a.avgPct}%` : "—";
    document.getElementById("bestSubText").textContent = a.best ? `${getSubMeta(a.best.subject).icon} ${a.best.subject} (${a.best.score}/${a.best.max})` : "—";
    document.getElementById("worstSubText").textContent = a.worst ? `${getSubMeta(a.worst.subject).icon} ${a.worst.subject} (${a.worst.score}/${a.worst.max})` : "—";

    const goal = Number(STATE.settings.goal_score || 600);
    document.getElementById("goalTargetNum").textContent = goal;
    const diff = Math.max(0, Number((goal - a.overallTotal).toFixed(1)));
    document.getElementById("goalRemainText").textContent = diff === 0 ? "🎉 Waad gaartay!" : `${diff} dhibcood`;
  }

  document.getElementById("weakCountBadge").textContent = `${a.weakList.length} maado`;
  const weakBox = document.getElementById("weakSubjectsList");
  if (!a.weakList.length) {
    weakBox.innerHTML = `<div class="muted">${a.enteredExams.length ? "🎉 Hambalyo! Ma jirto maado ka hoosaysa 50%." : "Geli dhibcahaaga qaybta 📊 Grades si aan u ogaanno maadooyinka ku adag."}</div>`;
  } else {
    weakBox.innerHTML = a.weakList.map(w => `
      <div class="weak-item">
        <div>
          <div style="font-weight:800;font-size:13px">${getSubMeta(w.subject).icon} ${esc(w.subject)}</div>
          <div class="muted">${w.score} / ${w.max} (${Math.round(w.pct)}%)</div>
        </div>
        <div class="row">
          <button class="btn btn-soft btn-sm" onclick="jumpToSubjectNotes('${esc(w.subject)}')">📓</button>
          <button class="btn btn-primary btn-sm" onclick="jumpToSubjectPdf('${esc(w.subject)}')">📚</button>
        </div>
      </div>
    `).join("");
  }
  renderCountdown();
}

function renderCountdown() {
  const name = STATE.settings.exam_name || "Imtixaanka Xiga";
  const dateStr = STATE.settings.exam_date || "";
  document.getElementById("cdExamName").textContent = name;
  if (!dateStr) {
    document.getElementById("cdExamDate").textContent = "Taabo 'Beddel' si aad taariikhda u geliso";
    document.getElementById("cdDaysLeft").textContent = "—";
    return;
  }
  const target = new Date(dateStr + "T00:00:00");
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const diff = Math.ceil((target - today) / 86400000);
  document.getElementById("cdExamDate").textContent = `Taariikh: ${dateStr}`;
  document.getElementById("cdDaysLeft").textContent = diff > 0 ? diff : (diff === 0 ? "Maanta!" : "Dhaafay");
}

function openCountdownModal() {
  document.getElementById("cdNameInput").value = STATE.settings.exam_name || "Imtixaanka Xiga";
  document.getElementById("cdDateInput").value = STATE.settings.exam_date || "";
  document.getElementById("countdownModal").classList.add("open");
}

async function saveCountdown() {
  const exam_name = document.getElementById("cdNameInput").value.trim() || "Imtixaanka Xiga";
  const exam_date = document.getElementById("cdDateInput").value || null;
  try {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ exam_name, exam_date }) });
    STATE.settings.exam_name = exam_name;
    STATE.settings.exam_date = exam_date || "";
    renderCountdown();
    closeModal("countdownModal");
    showToast("✅ Taariikhda imtixaanka waa la kaydiyay!");
  } catch (e) { showToast("❌ " + e.message); }
}

/* ==================== STUDY TIMER (SAVES MINUTES + XP) ==================== */
function updateTimerDisplay() {
  const m = String(Math.floor(timerLeftSec / 60)).padStart(2, "0");
  const s = String(timerLeftSec % 60).padStart(2, "0");
  document.getElementById("timerDisplay").textContent = `${m}:${s}`;
  const badge = document.getElementById("timerModeBadge");
  if (badge) {
    badge.textContent = timerIsBreak ? "☕ Nasasho" : "📚 Wax-akhris";
    badge.className = `badge ${timerIsBreak ? "badge-green" : "badge-purple"}`;
  }
}

function setTimerMinutes(mins, isBreak = false) {
  clearInterval(timerInterval); timerInterval = null;
  timerIsBreak = isBreak;
  timerTotalSec = mins * 60;
  timerLeftSec = timerTotalSec;
  document.getElementById("timerStartBtn").textContent = "▶️ Bilow";
  updateTimerDisplay();
}

function applyCustomTimer() {
  const val = parseInt(document.getElementById("customTimerInput").value || "0", 10);
  if (isNaN(val) || val < 1 || val > 180) {
    showToast("⚠️ Geli waqti u dhexeeya 1 ilaa 180 daqiiqo.");
    return;
  }
  setTimerMinutes(val, false);
  showToast(`⏱️ Waqtiga waxaa laga dhigay ${val} daqiiqo.`);
}

function toggleTimer() {
  if (timerInterval) {
    clearInterval(timerInterval); timerInterval = null;
    document.getElementById("timerStartBtn").textContent = "▶️ Sii wad";
    return;
  }
  document.getElementById("timerStartBtn").textContent = "⏸️ Hakad";
  timerInterval = setInterval(async () => {
    timerLeftSec--;
    updateTimerDisplay();
    if (timerLeftSec <= 0) {
      clearInterval(timerInterval); timerInterval = null;
      document.getElementById("timerStartBtn").textContent = "▶️ Bilow";
      if (!timerIsBreak) {
        const minsDone = Math.max(1, Math.round(timerTotalSec / 60));
        showToast(`🎉 Hambalyo! ${minsDone} daqiiqo wax-akhris ah waa la kaydiyay (+${minsDone} XP).`);
        try {
          const res = await api("/api/study_session", { method: "POST", body: JSON.stringify({ minutes: minsDone }) });
          if (res.settings) STATE.settings = { ...STATE.settings, ...res.settings };
          if (res.challenges) STATE.challenges = res.challenges;
          renderHeaderAndProfile();
        } catch (_) {}
        setTimerMinutes(5, true);
      } else {
        showToast("☕ Nasashadii way dhammaatay! Diyaar u noqo wax-akhris.");
        setTimerMinutes(25, false);
      }
    }
  }, 1000);
}

function resetTimer() { setTimerMinutes(Math.round(timerTotalSec / 60), timerIsBreak); }

/* ==================== AI TUTOR (TEXT / PHOTO / PDF + FREE QUOTA) ==================== */
function renderAiQuotaBar() {
  const q = STATE.ai_status || {};
  const bar = document.getElementById("aiQuotaBanner");
  const txt = document.getElementById("aiQuotaText");
  if (!bar || !txt) return;
  if (q.paused) {
    bar.className = "ai-quota-bar paused";
    txt.textContent = "⛔ AI wuu hakisan yahay (Free Tier Limit)";
  } else {
    bar.className = "ai-quota-bar";
    txt.textContent = `${q.user_today || 0} / ${q.user_limit || 25} maanta (Bilaash)`;
  }
  const ls = document.getElementById("aiLangSelect");
  if (ls) ls.value = STATE.settings.language || "so";
  const ms = document.getElementById("aiModeSelect");
  if (ms) ms.value = STATE.settings.mode || "balanced";
}

async function saveQuickLang(lang) {
  STATE.settings.language = lang;
  try { await api("/api/settings", { method: "POST", body: JSON.stringify({ language: lang }) }); } catch (_) {}
}

async function saveQuickMode(mode) {
  STATE.settings.mode = mode;
  try { await api("/api/settings", { method: "POST", body: JSON.stringify({ mode }) }); } catch (_) {}
}

function onAiFileSelected(ev) {
  const file = ev.target.files?.[0];
  if (!file) {
    STATE.aiPendingFile = null;
    document.getElementById("aiFilePreview").textContent = "Fayl lama dooran";
    return;
  }
  if (file.size > 9 * 1024 * 1024) {
    showToast("⚠️ Faylku wuu ka weyn yahay 9MB.");
    ev.target.value = "";
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    const b64 = String(reader.result || "").split(",")[1];
    STATE.aiPendingFile = { name: file.name, mime: file.type || "image/jpeg", base64: b64 };
    document.getElementById("aiFilePreview").textContent = `📎 ${file.name.slice(0, 26)}`;
  };
  reader.readAsDataURL(file);
}

function appendChatBubble(role, text) {
  const box = document.getElementById("aiChatBox");
  const div = document.createElement("div");
  div.className = `chat-msg ${role === "user" ? "chat-user" : "chat-ai"}`;
  div.textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}

async function sendAiQuestion() {
  const inp = document.getElementById("aiPromptInput");
  const prompt = inp.value.trim();
  const file = STATE.aiPendingFile;
  if (!prompt && !file) {
    showToast("⚠️ Qor su'aal ama dooro sawir/PDF.");
    return;
  }

  const subject = document.getElementById("aiSubjectSelect").value;
  const language = document.getElementById("aiLangSelect").value;
  const mode = document.getElementById("aiModeSelect").value;

  appendChatBubble("user", (file ? `[📎 ${file.name}]\n` : "") + (prompt || "Fadlan xalli faylkan tallaabo tallaabo."));
  const thinking = appendChatBubble("ai", "🧠 AI Macallinku wuu ka fikirayaa...");

  const btn = document.getElementById("aiSendBtn");
  btn.disabled = true;
  inp.value = "";
  STATE.aiPendingFile = null;
  document.getElementById("aiFileInput").value = "";
  document.getElementById("aiFilePreview").textContent = "Fayl lama dooran";

  try {
    const res = await api("/api/ai/ask", {
      method: "POST",
      body: JSON.stringify({
        prompt,
        subject,
        language,
        mode,
        media_base64: file ? file.base64 : null,
        mime_type: file ? file.mime : null,
        is_homework_photo: file ? file.mime.startsWith("image/") : false
      })
    });
    thinking.textContent = res.answer;
    STATE.lastAiAnswer = {
      subject: res.subject || subject || "Guud",
      title: (prompt || file?.name || `${res.subject} — Jawaab AI`).slice(0, 80),
      content: res.answer
    };
    document.getElementById("aiSaveLastBtn").style.display = "inline-flex";
    if (res.ai_status) STATE.ai_status = res.ai_status;
    if (res.settings) STATE.settings = { ...STATE.settings, ...res.settings };
    if (res.challenges) STATE.challenges = res.challenges;
    renderAiQuotaBar();
    renderHeaderAndProfile();
  } catch (e) {
    thinking.textContent = "❌ " + e.message;
  } finally {
    btn.disabled = false;
  }
}

async function saveLastAiAnswer() {
  if (!STATE.lastAiAnswer) return;
  try {
    const res = await api("/api/notes", {
      method: "POST",
      body: JSON.stringify({ ...STATE.lastAiAnswer, tags: "#AI" })
    });
    if (res.note) STATE.notes.unshift(res.note);
    if (res.settings) STATE.settings = { ...STATE.settings, ...res.settings };
    document.getElementById("aiSaveLastBtn").style.display = "none";
    renderHeaderAndProfile();
    showToast("💾 Jawaabta AI waxaa lagu kaydiyay E-Notes!");
  } catch (e) { showToast("❌ " + e.message); }
}

/* ==================== SMART EXAM (AI QUIZZES) ==================== */
async function startAiQuiz() {
  const subject = document.getElementById("quizSubject").value;
  const difficulty = document.getElementById("quizDiff").value;
  const count = parseInt(document.getElementById("quizCount").value, 10);
  const topic = document.getElementById("quizTopic").value.trim();

  const btn = document.getElementById("startQuizBtn");
  btn.disabled = true; btn.textContent = "⏳ AI wuxuu diyaarinayaa imtixaanka...";

  try {
    const res = await api("/api/ai/quiz", {
      method: "POST",
      body: JSON.stringify({ subject, difficulty, count, topic, language: STATE.settings.language || "so" })
    });
    if (res.ai_status) STATE.ai_status = res.ai_status;
    STATE.activeQuiz = {
      subject, difficulty,
      title: res.quiz.title || `${subject} Smart Exam`,
      questions: res.quiz.questions || []
    };
    STATE.quizAnswers = {};
    STATE.quizSecLeft = count * 60;

    document.getElementById("quizSetupCard").style.display = "none";
    document.getElementById("quizResultCard").style.display = "none";
    document.getElementById("activeQuizCard").style.display = "block";
    document.getElementById("quizMetaBadge").textContent = `${subject} • ${difficulty.toUpperCase()}`;

    renderActiveQuizQuestions();
    startQuizTimer();
  } catch (e) {
    showToast("❌ " + e.message);
  } finally {
    btn.disabled = false; btn.textContent = "🚀 Bilow Imtixaanka AI";
  }
}

function renderActiveQuizQuestions() {
  const qs = STATE.activeQuiz?.questions || [];
  const wrap = document.getElementById("quizQuestionsWrap");
  wrap.innerHTML = qs.map((q, idx) => {
    let inputHtml = "";
    if ((q.type === "mcq" || q.type === "tf") && Array.isArray(q.options) && q.options.length) {
      inputHtml = q.options.map((opt, oi) => `
        <button type="button" class="quiz-opt" id="qopt_${idx}_${oi}"
          onclick="pickQuizOption(${idx}, ${oi}, '${esc(opt).replace(/'/g, "\\'")}')">
          ${esc(opt)}
        </button>
      `).join("");
    } else {
      inputHtml = `<input class="input mt-8" placeholder="Halkan ku qor jawaabtaada..."
        oninput="STATE.quizAnswers[${idx}] = this.value" />`;
    }
    const typeLbl = { mcq: "Doorasho", tf: "Sax/Qalad", fill: "Buuxi", short: "Qoraal" }[q.type] || "Su'aal";
    return `
      <div class="item-box">
        <div class="row-between">
          <span class="badge badge-purple">Su'aasha ${idx + 1}</span>
          <span class="muted">${typeLbl}</span>
        </div>
        <div style="font-weight:800;font-size:13.5px;margin-top:6px">${esc(q.question)}</div>
        ${inputHtml}
      </div>
    `;
  }).join("");
}

function pickQuizOption(qIdx, optIdx, value) {
  STATE.quizAnswers[qIdx] = value;
  const qs = STATE.activeQuiz.questions[qIdx];
  (qs.options || []).forEach((_, i) => {
    const el = document.getElementById(`qopt_${qIdx}_${i}`);
    if (el) el.classList.toggle("selected", i === optIdx);
  });
}

function startQuizTimer() {
  clearInterval(STATE.quizTimerId);
  const tick = () => {
    const m = String(Math.floor(STATE.quizSecLeft / 60)).padStart(2, "0");
    const s = String(STATE.quizSecLeft % 60).padStart(2, "0");
    document.getElementById("quizTimerBadge").textContent = `⏱️ ${m}:${s}`;
    if (STATE.quizSecLeft <= 0) {
      clearInterval(STATE.quizTimerId);
      showToast("⏰ Waqtigii imtixaanku wuu dhammaaday — si otomaatig ah ayaa loo saxayaa!");
      submitActiveQuiz();
    }
    STATE.quizSecLeft--;
  };
  tick();
  STATE.quizTimerId = setInterval(tick, 1000);
}

function checkQuizAnswer(q, userAns) {
  const ua = String(userAns || "").trim().toLowerCase();
  const ca = String(q.answer || "").trim().toLowerCase();
  if (!ua) return false;
  if (ua === ca) return true;
  if (q.type === "fill" || q.type === "short") {
    if (ca && (ua.includes(ca) || ca.includes(ua))) return true;
    const kws = Array.isArray(q.keywords) ? q.keywords : [];
    if (kws.length) {
      const hits = kws.filter(k => ua.includes(String(k).toLowerCase())).length;
      return hits >= Math.max(1, Math.ceil(kws.length / 2));
    }
  }
  return false;
}

async function submitActiveQuiz() {
  clearInterval(STATE.quizTimerId);
  const quiz = STATE.activeQuiz;
  if (!quiz) return;

  let score = 0;
  const graded = quiz.questions.map((q, idx) => {
    const userAns = STATE.quizAnswers[idx] || "";
    const ok = checkQuizAnswer(q, userAns);
    if (ok) score++;
    return { ...q, user_answer: userAns, is_correct: ok };
  });

  const total = graded.length;
  const pct = Math.round((score / Math.max(1, total)) * 100);
  const stCls = pct < 50 ? "status-red" : (pct < 80 ? "status-yellow" : "status-green");

  document.getElementById("activeQuizCard").style.display = "none";
  const resCard = document.getElementById("quizResultCard");
  resCard.style.display = "block";
  resCard.innerHTML = `
    <div class="status-banner ${stCls}">
      <div class="status-top">
        <div>
          <div class="muted">${esc(quiz.subject)} • ${esc(quiz.difficulty)}</div>
          <div class="status-score">${score} / ${total} (${pct}%)</div>
        </div>
        <div class="status-emoji">${pct >= 80 ? "🏆" : (pct >= 50 ? "💪" : "📚")}</div>
      </div>
    </div>
    ${graded.map((g, i) => `
      <div class="item-box" style="border-color:${g.is_correct ? "var(--green)" : "var(--red)"}">
        <div style="font-weight:800;font-size:13px">${i + 1}. ${esc(g.question)}</div>
        <div class="mt-8" style="font-size:12.5px">
          <b>Jawaabtaada:</b> ${g.is_correct ? "✅" : "❌"} ${esc(g.user_answer || "(Madhan)")}<br>
          ${!g.is_correct ? `<b>Jawaabta Saxda ah:</b> ✅ ${esc(g.answer)}<br>` : ""}
          <span class="muted"><b>Sababta:</b> ${esc(g.explanation || "")}</span>
        </div>
      </div>
    `).join("")}
    <button class="btn btn-primary btn-full mt-8" onclick="resetQuizUI()">🔄 Imtixaan Kale Samee</button>
  `;

  try {
    const saved = await api("/api/quizzes", {
      method: "POST",
      body: JSON.stringify({
        subject: quiz.subject,
        difficulty: quiz.difficulty,
        score, total,
        questions_json: graded
      })
    });
    if (saved.quiz) STATE.quizzes.unshift(saved.quiz);
    if (saved.settings) STATE.settings = { ...STATE.settings, ...saved.settings };
    if (saved.challenges) STATE.challenges = saved.challenges;
    renderHeaderAndProfile();
    renderPastQuizzes();
    showToast(`✅ Imtixaankii waa la kaydiyay (+${saved.xp_awarded || 20} XP)!`);
  } catch (e) { showToast("⚠️ Kaydinta imtixaanka: " + e.message); }
}

function resetQuizUI() {
  STATE.activeQuiz = null;
  document.getElementById("quizResultCard").style.display = "none";
  document.getElementById("quizSetupCard").style.display = "block";
}

function renderPastQuizzes() {
  const box = document.getElementById("pastQuizzesList");
  if (!STATE.quizzes.length) {
    box.innerHTML = `<div class="empty">📝 Weli imtixaan AI ah ma aadan qaadin.</div>`;
    return;
  }
  box.innerHTML = STATE.quizzes.map(q => {
    const pct = Math.round((q.score / Math.max(1, q.total)) * 100);
    const bCls = pct < 50 ? "badge-red" : (pct < 80 ? "badge-yellow" : "badge-green");
    return `
      <div class="item-box">
        <div class="row-between">
          ${subBadgeHtml(q.subject)}
          <span class="badge ${bCls}">${q.score}/${q.total} (${pct}%)</span>
        </div>
        <div class="muted mt-8">Heerka: ${esc(q.difficulty)} • ${(q.created_at || "").slice(0, 10)}</div>
      </div>
    `;
  }).join("");
}

/* ==================== GRADES & REPORT CARD ==================== */
function selectExam(key) {
  STATE.currentExam = key;
  document.querySelectorAll(".exam-tab").forEach(t => t.classList.toggle("active", t.dataset.exam === key));
  renderExamUI();
}

function renderExamUI() {
  const key = STATE.currentExam;
  const a = computeAnalytics();
  const subs = STATE.config.subjects;
  const list = document.getElementById("gradesList");
  const saveBtn = document.getElementById("saveGradesBtn");
  const card = document.getElementById("examSummaryCard");

  if (key === "total") {
    const st = a.enteredExams.length ? getOverallStatus(a.overallTotal) : { cls: "", emoji: "📊", label: "Weli dhibco lama gelin" };
    card.className = `status-banner ${st.cls}`;
    document.getElementById("examSummaryTitle").textContent = "Iskudar Guud (4-ta Imtixaan)";
    document.getElementById("examSummaryScore").textContent = a.enteredExams.length ? `${a.overallTotal} / ${a.maxPossibleAll}` : "Weli lama gelin";
    document.getElementById("examSummaryEmoji").textContent = st.emoji;
    document.getElementById("examSummaryText").textContent = st.label;
    document.getElementById("gradeListTitle").textContent = "Iskudarka Maado Kasta (100)";
    document.getElementById("gradeMaxHint").textContent = `${subs.length} × 100 = ${a.maxPossibleAll}`;
    saveBtn.style.display = "none";

    list.innerHTML = subs.map(s => {
      const val = a.subjectTotals[s] || 0;
      const has = a.subjectEnteredMax[s] > 0;
      const bCls = !has ? "badge-purple" : (val < 50 ? "badge-red" : (val <= 66.7 ? "badge-yellow" : "badge-green"));
      return `
        <div class="grade-row">
          <div>${subBadgeHtml(s)}</div>
          <span class="badge ${bCls}">${has ? `${val} / 100` : "—"}</span>
        </div>
      `;
    }).join("");
  } else {
    const ex = EXAMS[key];
    const examMax = ex.perSub * subs.length;
    const sum = a.examTotals[key] || 0;
    const hasExam = a.enteredExams.includes(key);
    const st = hasExam ? getExamStatus(key, sum) : { cls: "", emoji: "📝", label: `Geli dhibcahaaga (${ex.short})` };
    card.className = `status-banner ${st.cls}`;
    document.getElementById("examSummaryTitle").textContent = ex.label;
    document.getElementById("examSummaryScore").textContent = hasExam ? `${sum} / ${examMax}` : "Weli lama gelin";
    document.getElementById("examSummaryEmoji").textContent = st.emoji;
    document.getElementById("examSummaryText").textContent = st.label;
    document.getElementById("gradeListTitle").textContent = `Geli Dhibcaha — ${ex.short}`;
    document.getElementById("gradeMaxHint").textContent = `Maadadiiba: 0–${ex.perSub}`;
    saveBtn.style.display = "inline-flex";

    const map = STATE.grades[key] || {};
    list.innerHTML = subs.map((s, idx) => {
      const val = map[s] !== undefined && map[s] !== null ? map[s] : "";
      const num = Number(val);
      const half = ex.perSub / 2;
      const badge = val === "" ? "" : (num < half ? `<span class="badge badge-red">Hoos</span>` : `<span class="badge badge-green">Fiican</span>`);
      return `
        <div class="grade-row">
          <div style="flex:1;font-size:13px;font-weight:700">${idx + 1}. ${getSubMeta(s).icon} ${esc(s)} ${badge}</div>
          <div class="row">
            <input type="number" step="0.5" min="0" max="${ex.perSub}" class="input grade-input"
              data-subject="${esc(s)}" value="${esc(val)}" placeholder="—" />
            <span class="muted">/ ${ex.perSub}</span>
          </div>
        </div>
      `;
    }).join("");
  }
  renderTargetCalculator(a);
}

function renderTargetCalculator(a) {
  const goal = Number(STATE.settings.goal_score || 600);
  document.getElementById("goalInput").value = goal;
  const box = document.getElementById("targetCalcResult");
  const needed = Number((goal - a.overallTotal).toFixed(1));
  if (needed <= 0) {
    box.innerHTML = `🎉 <b>Hambalyo!</b> Hadafkaagii <b>${goal}</b> hore ayaad u gaartay (${a.overallTotal}/${a.maxPossibleAll}).`;
  } else if (a.remainingMax <= 0) {
    box.innerHTML = `Dhammaan 4-ta imtixaan way ku jiraan. Waxaa hadafka <b>${goal}</b> kaa dhiman <b>${needed}</b> dhibcood.`;
  } else if (needed > a.remainingMax) {
    box.innerHTML = `⚠️ Hadafka <b>${goal}</b> wuu ka badan yahay dhibcaha haray (${a.remainingMax}). Ugu badnaan waxaad gaari kartaa <b>${a.overallTotal + a.remainingMax}</b>.`;
  } else {
    const pctNeeded = Math.round((needed / a.remainingMax) * 100);
    box.innerHTML = `Si aad u gaarto <b>${goal}</b>, waxaad u baahan tahay <b>${needed} dhibcood</b> oo kale (${pctNeeded}% imtixaannada haray).`;
  }
}

async function saveGoal() {
  const val = Math.max(600, Math.min(1200, parseInt(document.getElementById("goalInput").value || "600", 10)));
  try {
    await api("/api/settings", { method: "POST", body: JSON.stringify({ goal_score: val }) });
    STATE.settings.goal_score = val;
    renderDashboard();
    renderTargetCalculator(computeAnalytics());
    showToast(`🎯 Hadafka cusub (${val}) waa la kaydiyay!`);
  } catch (e) { showToast("❌ " + e.message); }
}

async function saveCurrentExamGrades() {
  const key = STATE.currentExam;
  if (key === "total") return;
  const maxVal = EXAMS[key].perSub;
  const scores = {};
  document.querySelectorAll("#gradesList input[data-subject]").forEach(inp => {
    const raw = inp.value.trim();
    if (raw !== "") {
      let num = parseFloat(raw);
      if (isNaN(num) || num < 0) num = 0;
      if (num > maxVal) num = maxVal;
      scores[inp.dataset.subject] = num;
    }
  });
  const btn = document.getElementById("saveGradesBtn");
  btn.disabled = true; btn.textContent = "⏳ Waa la kaydinayaa...";
  try {
    const res = await api("/api/grades", { method: "POST", body: JSON.stringify({ exam_type: key, scores }) });
    STATE.grades[key] = { ...STATE.grades[key], ...scores };
    if (res.settings) STATE.settings = { ...STATE.settings, ...res.settings };
    renderDashboard();
    renderExamUI();
    renderReportCard();
    showToast("✅ Dhibcaha waa la kaydiyay (+15 XP)!");
  } catch (e) { showToast("❌ " + e.message); }
  finally { btn.disabled = false; btn.textContent = "💾 Kaydi Dhibcaha"; }
}

function renderReportCard() {
  const c = document.getElementById("reportCanvas");
  if (!c) return;
  const ctx = c.getContext("2d");
  const a = computeAnalytics();
  const st = getOverallStatus(a.overallTotal);
  const subs = STATE.config.subjects.slice(0, 12);

  const grad = ctx.createLinearGradient(0, 0, 760, 980);
  grad.addColorStop(0, "#070b18");
  grad.addColorStop(1, "#1e1b4b");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 760, 980);

  const barGrad = ctx.createLinearGradient(0, 0, 760, 0);
  barGrad.addColorStop(0, "#2563eb");
  barGrad.addColorStop(0.5, "#7c3aed");
  barGrad.addColorStop(1, "#f59e0b");
  ctx.fillStyle = barGrad;
  ctx.fillRect(0, 0, 760, 12);

  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 30px sans-serif";
  ctx.fillText("MAHAD AI E-NOTE & GRADE", 40, 68);
  ctx.fillStyle = "#94a3b8";
  ctx.font = "20px sans-serif";
  const name = STATE.settings.full_name || STATE.user.first_name || "Arday";
  ctx.fillText(`${name} • ${STATE.settings.grade_level || "Form 4"} • Warqadda Natiijada`, 40, 102);

  ctx.fillStyle = "rgba(255,255,255,0.06)";
  ctx.fillRect(40, 128, 680, 120);
  ctx.strokeStyle = a.enteredExams.length ? st.color : "#7c3aed";
  ctx.lineWidth = 3;
  ctx.strokeRect(40, 128, 680, 120);

  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 44px sans-serif";
  ctx.fillText(a.enteredExams.length ? `${a.overallTotal} / ${a.maxPossibleAll}` : "Weli lama gelin", 64, 188);
  ctx.fillStyle = a.enteredExams.length ? st.color : "#94a3b8";
  ctx.font = "bold 20px sans-serif";
  ctx.fillText(a.enteredExams.length ? `${st.emoji}  ${st.label}` : "Geli dhibcahaaga si warqaddu u buuxsanto", 64, 228);

  let y = 294;
  ctx.fillStyle = "#1e293b";
  ctx.fillRect(40, y - 28, 680, 38);
  ctx.fillStyle = "#f8fafc";
  ctx.font = "bold 18px sans-serif";
  ctx.fillText("Maadada", 56, y - 3);
  ctx.fillText("Sh1", 330, y - 3);
  ctx.fillText("Nisfi", 410, y - 3);
  ctx.fillText("Sh2", 495, y - 3);
  ctx.fillText("Final", 570, y - 3);
  ctx.fillText("Total", 650, y - 3);

  y += 28;
  subs.forEach((s, i) => {
    if (i % 2 === 0) {
      ctx.fillStyle = "rgba(255,255,255,0.03)";
      ctx.fillRect(40, y - 24, 680, 40);
    }
    const g1 = STATE.grades.shahriga1?.[s] ?? "-";
    const g2 = STATE.grades.nisfi?.[s] ?? "-";
    const g3 = STATE.grades.shahriga2?.[s] ?? "-";
    const g4 = STATE.grades.final?.[s] ?? "-";
    const tot = a.subjectEnteredMax[s] > 0 ? a.subjectTotals[s] : "-";

    ctx.fillStyle = "#f1f5f9";
    ctx.font = "bold 18px sans-serif";
    ctx.fillText(`${i + 1}. ${s}`, 56, y);
    ctx.fillStyle = "#cbd5e1";
    ctx.font = "18px sans-serif";
    ctx.fillText(String(g1), 336, y);
    ctx.fillText(String(g2), 418, y);
    ctx.fillText(String(g3), 500, y);
    ctx.fillText(String(g4), 578, y);

    ctx.fillStyle = tot === "-" ? "#94a3b8" : (tot < 50 ? "#ef4444" : (tot <= 66.7 ? "#f59e0b" : "#10b981"));
    ctx.font = "bold 19px sans-serif";
    ctx.fillText(String(tot), 656, y);
    y += 42;
  });

  ctx.fillStyle = "#94a3b8";
  ctx.font = "17px sans-serif";
  ctx.fillText(`Celcelis: ${a.avgPct !== null ? a.avgPct + "%" : "—"}  •  Level ${STATE.settings.level || 1}  •  @MahadAiEnote_bot`, 40, 938);
}

function downloadReportCard() {
  renderReportCard();
  const c = document.getElementById("reportCanvas");
  const link = document.createElement("a");
  link.download = "Mahad_Report_Card.png";
  link.href = c.toDataURL("image/png");
  link.click();
}

async function sendReportToTelegram() {
  renderReportCard();
  const c = document.getElementById("reportCanvas");
  const b64 = c.toDataURL("image/png").split(",")[1];
  const a = computeAnalytics();
  showToast("📤 Warqadda natiijada ayaa chat-ka loo dirayaa...");
  try {
    await api("/api/send_report_card", {
      method: "POST",
      body: JSON.stringify({
        image_base64: b64,
        caption: `🪪 Warqadda Natiijada: ${a.overallTotal} / ${a.maxPossibleAll}`
      })
    });
    showToast("✅ Chat-kaaga Telegram ayaa laguugu soo diray!");
  } catch (e) { showToast("❌ " + e.message); }
}

/* ==================== E-NOTES VAULT + PDF EXPORT ==================== */
function renderNoteChips() {
  const subs = ["Dhammaan", ...STATE.config.subjects, "Guud"];
  document.getElementById("noteSubjectChips").innerHTML = subs.map(s => `
    <button class="chip ${STATE.noteFilterSub === s ? "active" : ""}" onclick="setNoteSub('${esc(s)}')">
      ${s === "Dhammaan" ? "✨" : getSubMeta(s).icon} ${esc(s)}
    </button>
  `).join("");

  const tags = ["", "#Imtixaan", "#Qaacido", "#Adag", "#AI", "#PDF"];
  document.getElementById("noteTagChips").innerHTML = tags.map(t => `
    <button class="chip ${STATE.noteFilterTag === t ? "active" : ""}" onclick="setNoteTag('${esc(t)}')">${t || "🏷️ Dhammaan Tags"}</button>
  `).join("");
}
function setNoteSub(s) { STATE.noteFilterSub = s; renderNoteChips(); renderNotes(); }
function setNoteTag(t) { STATE.noteFilterTag = t; renderNoteChips(); renderNotes(); }

function renderNotes() {
  const q = (document.getElementById("noteSearch")?.value || "").toLowerCase().trim();
  const filtered = STATE.notes.filter(n => {
    if (STATE.noteFilterSub !== "Dhammaan" && n.subject !== STATE.noteFilterSub) return false;
    if (STATE.noteFilterTag && !(n.tags || "").toLowerCase().includes(STATE.noteFilterTag.toLowerCase())) return false;
    if (q && !(`${n.title} ${n.content} ${n.tags} ${n.subject}`.toLowerCase().includes(q))) return false;
    return true;
  });

  const box = document.getElementById("notesList");
  if (!filtered.length) {
    box.innerHTML = `<div class="empty">📓 Weli qoraal kuma jiro halkan.<br>Taabo <b>➕ Qoraal Cusub</b> ama buug PDF ah ka soo saar <b>✨ AI Notes</b>.</div>`;
    return;
  }

  box.innerHTML = filtered.map(n => `
    <div class="item-box">
      <div class="row-between">
        ${subBadgeHtml(n.subject)}
        <span class="muted">${(n.created_at || "").slice(0, 10)}</span>
      </div>
      <div style="font-weight:800;font-size:14px;margin-top:8px">${esc(n.title)}</div>
      <div class="muted mt-8" style="white-space:pre-wrap;max-height:76px;overflow:hidden">${esc(n.content)}</div>
      <div class="row-wrap mt-8">
        <button class="btn btn-soft btn-sm" onclick="openNoteModal(${n.id})">✏️ Fur</button>
        <button class="btn btn-soft btn-sm" onclick="readNoteInVoice(${n.id})">🎙️ Akhri</button>
        <button class="btn btn-gold btn-sm" onclick="exportNotePdf(${n.id})">⬇️ PDF</button>
        <button class="btn btn-danger btn-sm" onclick="deleteNote(${n.id})">🗑️</button>
      </div>
    </div>
  `).join("");
}

function openNoteModal(noteId = null) {
  const sel = document.getElementById("noteSubjectInput");
  if (noteId) {
    const n = STATE.notes.find(x => x.id === noteId);
    if (!n) return;
    document.getElementById("noteModalTitle").textContent = "✏️ Wax ka beddel Qoraalka";
    document.getElementById("editNoteId").value = n.id;
    sel.value = n.subject || "Guud";
    document.getElementById("noteTitleInput").value = n.title || "";
    document.getElementById("noteTagsInput").value = n.tags || "";
    document.getElementById("noteContentInput").value = n.content || "";
  } else {
    document.getElementById("noteModalTitle").textContent = "➕ Qoraal Cusub";
    document.getElementById("editNoteId").value = "";
    sel.value = STATE.noteFilterSub !== "Dhammaan" ? STATE.noteFilterSub : (STATE.config.subjects[0] || "Guud");
    document.getElementById("noteTitleInput").value = "";
    document.getElementById("noteTagsInput").value = "";
    document.getElementById("noteContentInput").value = "";
  }
  document.getElementById("noteModal").classList.add("open");
}

function appendTag(tag) {
  const inp = document.getElementById("noteTagsInput");
  if (!inp.value.includes(tag)) inp.value = (inp.value.trim() + " " + tag).trim();
}

async function saveNote() {
  const id = document.getElementById("editNoteId").value;
  const payload = {
    subject: document.getElementById("noteSubjectInput").value,
    title: document.getElementById("noteTitleInput").value.trim(),
    tags: document.getElementById("noteTagsInput").value.trim(),
    content: document.getElementById("noteContentInput").value.trim()
  };
  if (!payload.title || !payload.content) { showToast("⚠️ Geli cinwaanka iyo qoraalka."); return; }
  try {
    if (id) {
      const updated = await api(`/api/notes/${id}`, { method: "PATCH", body: JSON.stringify(payload) });
      const idx = STATE.notes.findIndex(x => x.id === Number(id));
      if (idx >= 0) STATE.notes[idx] = updated.note;
    } else {
      const created = await api("/api/notes", { method: "POST", body: JSON.stringify(payload) });
      STATE.notes.unshift(created.note);
      if (created.settings) STATE.settings = { ...STATE.settings, ...created.settings };
      renderHeaderAndProfile();
    }
    closeModal("noteModal");
    renderNotes();
    showToast("✅ Qoraalka waa la kaydiyay!");
  } catch (e) { showToast("❌ " + e.message); }
}

async function deleteNote(id) {
  if (!confirm("Ma hubtaa inaad tirtirto qoraalkan?")) return;
  try {
    await api(`/api/notes/${id}`, { method: "DELETE" });
    STATE.notes = STATE.notes.filter(x => x.id !== id);
    renderNotes();
    showToast("🗑️ Qoraalka waa la tirtiray.");
  } catch (e) { showToast("❌ " + e.message); }
}

// 100% Free Pure-JS PDF Generator (creates a real downloadable .pdf file)
function buildPdfBytes(title, subtitle, bodyText) {
  const clean = s => String(s || "").replace(/[^\x20-\x7E\n]/g, " ");
  const pdfEsc = s => s.replace(/\\/g, "\\\\").replace(/\(/g, "\\(").replace(/\)/g, "\\)");
  const lines = [];
  const wrap = (txt, maxLen) => {
    clean(txt).split("\n").forEach(para => {
      if (!para.trim()) { lines.push(""); return; }
      let cur = "";
      para.split(/\s+/).forEach(w => {
        if ((cur + " " + w).trim().length > maxLen) {
          if (cur) lines.push(cur);
          cur = w;
        } else cur = (cur + " " + w).trim();
      });
      if (cur) lines.push(cur);
    });
  };
  wrap(title, 62);
  lines.push(clean(subtitle));
  lines.push("----------------------------------------------------------------");
  wrap(bodyText, 78);

  const pages = [];
  const perPage = 44;
  for (let i = 0; i < lines.length; i += perPage) pages.push(lines.slice(i, i + perPage));
  if (!pages.length) pages.push([""]);

  const objects = [];
  const addObj = str => { objects.push(str); return objects.length; };
  const fontId = addObj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>");
  const pageIds = [];

  pages.forEach(pLines => {
    let stream = "BT\n/F1 11 Tf\n50 780 Td\n16 TL\n";
    pLines.forEach((ln, idx) => {
      stream += (idx === 0 ? `(${pdfEsc(ln)}) Tj\n` : `T* (${pdfEsc(ln)}) Tj\n`);
    });
    stream += "ET";
    const contentId = addObj(`<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`);
    const pageId = addObj(`<< /Type /Page /Parent PAGES_REF /MediaBox [0 0 595 842] /Resources << /Font << /F1 ${fontId} 0 R >> >> /Contents ${contentId} 0 R >>`);
    pageIds.push(pageId);
  });

  const pagesId = addObj(`<< /Type /Pages /Kids [${pageIds.map(id => `${id} 0 R`).join(" ")}] /Count ${pageIds.length} >>`);
  pageIds.forEach(pid => { objects[pid - 1] = objects[pid - 1].replace("PAGES_REF", `${pagesId} 0 R`); });
  const catalogId = addObj(`<< /Type /Catalog /Pages ${pagesId} 0 R >>`);

  let pdf = "%PDF-1.4\n";
  const offsets = [0];
  objects.forEach((obj, i) => {
    offsets.push(pdf.length);
    pdf += `${i + 1} 0 obj\n${obj}\nendobj\n`;
  });
  const xrefPos = pdf.length;
  pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (let i = 1; i < offsets.length; i++) {
    pdf += String(offsets[i]).padStart(10, "0") + " 00000 n \n";
  }
  pdf += `trailer\n<< /Size ${objects.length + 1} /Root ${catalogId} 0 R >>\nstartxref\n${xrefPos}\n%%EOF`;
  return new Blob([pdf], { type: "application/pdf" });
}

function exportNotePdf(noteId) {
  const n = STATE.notes.find(x => x.id === noteId);
  if (!n) return;
  const blob = buildPdfBytes(
    n.title,
    `Mahad AI E-Note & Grade | Subject: ${n.subject} | ${(n.created_at || "").slice(0, 10)}`,
    n.content
  );
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${(n.title || "note").replace(/[^a-z0-9]/gi, "_").slice(0, 32)}.pdf`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  showToast("📄 Note-ka waxaa loo soo dejiyay PDF ahaan!");
}

/* ==================== FLASHCARDS (3D FLIP + SPACED REPETITION) ==================== */
function renderFlashcardChips() {
  const subs = ["Dhammaan", "Ku Adag", ...STATE.config.subjects];
  const box = document.getElementById("fcFilterChips");
  if (!box) return;
  box.innerHTML = subs.map(s => `
    <button class="chip ${STATE.fcFilterSub === s ? "active" : ""}" onclick="setFcFilter('${esc(s)}')">${esc(s)}</button>
  `).join("");
}

function setFcFilter(s) {
  STATE.fcFilterSub = s;
  STATE.fcQueueIndex = 0;
  renderFlashcardChips();
  renderFlashcards();
}

function getFilteredFlashcards() {
  let list = [...STATE.flashcards];
  if (STATE.fcFilterSub === "Ku Adag") list = list.filter(c => c.status !== "known");
  else if (STATE.fcFilterSub !== "Dhammaan") list = list.filter(c => c.subject === STATE.fcFilterSub);
  // Prioritize hard cards first
  list.sort((a, b) => (a.status === "hard" ? -1 : 1) - (b.status === "hard" ? -1 : 1));
  return list;
}

function renderFlashcards() {
  const list = getFilteredFlashcards();
  const knownCount = STATE.flashcards.filter(c => c.status === "known").length;
  document.getElementById("fcStatsBadge").textContent = `${knownCount}/${STATE.flashcards.length} la yaqaan`;

  const area = document.getElementById("fcStudyArea");
  if (!list.length) {
    area.innerHTML = `<div class="empty">🧠 Weli Flashcard kuma jiro qaybtan.<br>Taabo <b>➕ Ku dar</b> ama <b>🤖 Samee 5 Flashcards AI ah</b>.</div>`;
    return;
  }
  if (STATE.fcQueueIndex >= list.length) STATE.fcQueueIndex = 0;
  const card = list[STATE.fcQueueIndex];

  area.innerHTML = `
    <div class="row-between">
      ${subBadgeHtml(card.subject)}
      <span class="muted">Kaarka ${STATE.fcQueueIndex + 1} / ${list.length} • ${card.status === "known" ? "✅ Waan aqaan" : "🔁 Ku adag"}</span>
    </div>
    <div class="flash-stage">
      <div class="flashcard" id="activeFlashcard" onclick="this.classList.toggle('flipped')">
        <div class="flash-face flash-front">
          <div class="muted" style="margin-bottom:8px">SU'AAL (Taabo si uu u is rogo 🔄)</div>
          <div style="font-size:16px;font-weight:900;line-height:1.4">${esc(card.question)}</div>
        </div>
        <div class="flash-face flash-back">
          <div class="muted" style="margin-bottom:8px;color:var(--gold)">JAWAABTA ✅</div>
          <div style="font-size:15px;font-weight:800;line-height:1.45">${esc(card.answer)}</div>
        </div>
      </div>
    </div>
    <div class="grid-2">
      <button class="btn btn-danger" onclick="markFlashcard(${card.id}, 'hard')">🔁 Wuu igu adag yahay</button>
      <button class="btn btn-green" onclick="markFlashcard(${card.id}, 'known')">✅ Waan aqaan</button>
    </div>
    <div class="row-between mt-8">
      <button class="btn btn-soft btn-sm" onclick="stepFlashcard(-1)">← Hore</button>
      <button class="btn btn-danger btn-sm" onclick="deleteFlashcard(${card.id})">🗑️ Tirtir</button>
      <button class="btn btn-soft btn-sm" onclick="stepFlashcard(1)">Xiga →</button>
    </div>
  `;
}

function stepFlashcard(delta) {
  const list = getFilteredFlashcards();
  if (!list.length) return;
  STATE.fcQueueIndex = (STATE.fcQueueIndex + delta + list.length) % list.length;
  renderFlashcards();
}

async function markFlashcard(id, status) {
  try {
    const res = await api(`/api/flashcards/${id}`, { method: "PATCH", body: JSON.stringify({ status }) });
    const c = STATE.flashcards.find(x => x.id === id);
    if (c) c.status = status;
    if (res.settings) STATE.settings = { ...STATE.settings, ...res.settings };
    if (res.challenges) STATE.challenges = res.challenges;
    renderHeaderAndProfile();
    showToast(status === "known" ? "✅ Waa la calaamadiyay (+3 XP)!" : "🔁 Dib ayaa laguu soo celin doonaa!");
    stepFlashcard(1);
  } catch (e) { showToast("❌ " + e.message); }
}

async function deleteFlashcard(id) {
  if (!confirm("Ma tirtirtaa kaarkan?")) return;
  try {
    await api(`/api/flashcards/${id}`, { method: "DELETE" });
    STATE.flashcards = STATE.flashcards.filter(x => x.id !== id);
    renderFlashcards();
  } catch (e) { showToast("❌ " + e.message); }
}

function openFlashcardModal() {
  document.getElementById("fcModalQ").value = "";
  document.getElementById("fcModalA").value = "";
  document.getElementById("fcModal").classList.add("open");
}

async function saveManualFlashcard() {
  const subject = document.getElementById("fcModalSub").value;
  const question = document.getElementById("fcModalQ").value.trim();
  const answer = document.getElementById("fcModalA").value.trim();
  if (!question || !answer) { showToast("⚠️ Geli su'aasha iyo jawaabta."); return; }
  try {
    const res = await api("/api/flashcards", { method: "POST", body: JSON.stringify({ subject, question, answer }) });
    if (res.card) STATE.flashcards.unshift(res.card);
    closeModal("fcModal");
    renderFlashcards();
    showToast("✅ Flashcard cusub waa la kaydiyay!");
  } catch (e) { showToast("❌ " + e.message); }
}

async function generateAiFlashcards() {
  const subject = document.getElementById("fcAiSubject").value;
  const topic = document.getElementById("fcAiTopic").value.trim();
  const btn = document.getElementById("fcAiGenBtn");
  btn.disabled = true; btn.textContent = "⏳ AI wuxuu samaynayaa kaararka...";
  try {
    const res = await api("/api/ai/flashcards", {
      method: "POST",
      body: JSON.stringify({ subject, topic, count: 5, language: STATE.settings.language || "so" })
    });
    if (res.cards?.length) STATE.flashcards = [...res.cards, ...STATE.flashcards];
    if (res.ai_status) STATE.ai_status = res.ai_status;
    STATE.fcFilterSub = subject;
    STATE.fcQueueIndex = 0;
    renderFlashcardChips();
    renderFlashcards();
    showToast(`🎉 ${res.cards?.length || 5} Flashcards cusub ayaa la sameeyay!`);
  } catch (e) { showToast("❌ " + e.message); }
  finally { btn.disabled = false; btn.textContent = "🤖 Samee 5 Flashcards AI ah"; }
}

/* ==================== STUDY PLAN ==================== */
function setPlanType(pt) {
  STATE.planType = pt;
  document.querySelectorAll("#planTypeChips .chip").forEach(c => c.classList.toggle("active", c.dataset.ptype === pt));
  renderPlans();
}

function renderPlans() {
  const list = STATE.plans.filter(p => (p.plan_type || "daily") === STATE.planType);
  const box = document.getElementById("plansList");
  if (!list.length) {
    box.innerHTML = `<div class="empty">📅 Weli qorshe kuma jiro qaybtan.<br>Ku dar hawl cusub ama taabo <b>⚡ Auto-Plan</b> si mudnaan loo siiyo maadooyinka ku adag.</div>`;
    return;
  }
  box.innerHTML = list.map(p => `
    <div class="plan-row ${p.is_done ? "done" : ""}">
      <div class="row" style="flex:1">
        <input type="checkbox" ${p.is_done ? "checked" : ""} style="width:20px;height:20px;cursor:pointer"
          onchange="togglePlanDone(${p.id}, this.checked)" />
        <div>
          <div class="plan-title" style="font-weight:800;font-size:13.5px">${esc(p.task_title)}</div>
          <div class="row-wrap mt-8">
            ${subBadgeHtml(p.subject)}
            ${p.priority === "high" ? `<span class="badge badge-red">🔥 Mudnaan</span>` : ""}
            ${p.due_date ? `<span class="muted">📅 ${esc(p.due_date)}</span>` : ""}
          </div>
        </div>
      </div>
      <button class="btn btn-danger btn-sm" onclick="deletePlan(${p.id})">🗑️</button>
    </div>
  `).join("");
}

async function addStudyPlan() {
  const subject = document.getElementById("planSubject").value;
  const task_title = document.getElementById("planTaskInput").value.trim();
  const due_date = document.getElementById("planDueDate").value || null;
  if (!task_title) { showToast("⚠️ Qor hawsha waxbarashada."); return; }
  const a = computeAnalytics();
  const isWeak = a.weakList.some(w => w.subject === subject);
  try {
    const res = await api("/api/plans", {
      method: "POST",
      body: JSON.stringify({
        subject, task_title, plan_type: STATE.planType,
        due_date, priority: isWeak ? "high" : "normal"
      })
    });
    if (res.plan) STATE.plans.unshift(res.plan);
    document.getElementById("planTaskInput").value = "";
    renderPlans();
    showToast("✅ Qorshaha waa la kaydiyay!");
  } catch (e) { showToast("❌ " + e.message); }
}

async function autoBuildWeakPlan() {
  const a = computeAnalytics();
  const weakSubs = a.weakList.length ? a.weakList.map(w => w.subject) : STATE.config.subjects.slice(0, 3);
  try {
    const res = await api("/api/plans/auto", {
      method: "POST",
      body: JSON.stringify({ weak_subjects: weakSubs, plan_type: STATE.planType })
    });
    if (res.plans?.length) STATE.plans = [...res.plans, ...STATE.plans];
    renderPlans();
    showToast("⚡ Qorshe mudnaan siinaya maadooyinka ku adag waa la diyaariyay!");
  } catch (e) { showToast("❌ " + e.message); }
}

async function togglePlanDone(id, isDone) {
  try {
    const res = await api(`/api/plans/${id}`, { method: "PATCH", body: JSON.stringify({ is_done: isDone }) });
    const p = STATE.plans.find(x => x.id === id);
    if (p) p.is_done = isDone;
    if (res.settings) STATE.settings = { ...STATE.settings, ...res.settings };
    renderHeaderAndProfile();
    renderPlans();
    if (isDone) showToast("🎉 Hawsha waa la dhammaystiray (+10 XP)!");
  } catch (e) { showToast("❌ " + e.message); }
}

async function deletePlan(id) {
  try {
    await api(`/api/plans/${id}`, { method: "DELETE" });
    STATE.plans = STATE.plans.filter(x => x.id !== id);
    renderPlans();
  } catch (e) { showToast("❌ " + e.message); }
}

/* ==================== PDF LIBRARY (SEARCH, FAVORITES, AI NOTES) ==================== */
function renderLibraryChips() {
  const classes = ["Dhammaan", ...STATE.config.classes];
  document.getElementById("pdfClassChips").innerHTML = classes.map(c => `
    <button class="chip ${STATE.pdfFilterClass === c ? "active" : ""}" onclick="setPdfClass('${esc(c)}')">${esc(c)}</button>
  `).join("");

  const subs = ["Dhammaan", ...STATE.config.subjects];
  document.getElementById("pdfSubjectChips").innerHTML = subs.map(s => `
    <button class="chip ${STATE.pdfFilterSub === s ? "active" : ""}" onclick="setPdfSub('${esc(s)}')">
      ${s === "Dhammaan" ? "✨" : getSubMeta(s).icon} ${esc(s)}
    </button>
  `).join("");

  document.getElementById("catBookBtn").className = `btn ${STATE.pdfFilterCat === "book" ? "btn-primary" : "btn-soft"} btn-sm`;
  document.getElementById("catExamBtn").className = `btn ${STATE.pdfFilterCat === "past_exam" ? "btn-primary" : "btn-soft"} btn-sm`;
  document.getElementById("catFavBtn").className = `btn ${STATE.pdfFilterCat === "fav" ? "btn-gold" : "btn-soft"} btn-sm`;
}
function setPdfClass(c) { STATE.pdfFilterClass = c; renderLibraryChips(); renderLibrary(); }
function setPdfCategory(c) { STATE.pdfFilterCat = c; renderLibraryChips(); renderLibrary(); }
function setPdfSub(s) { STATE.pdfFilterSub = s; renderLibraryChips(); renderLibrary(); }

function renderLibrary() {
  const q = (document.getElementById("pdfSearchInput")?.value || "").toLowerCase().trim();
  const items = STATE.pdfs.filter(p => {
    if (STATE.pdfFilterClass !== "Dhammaan" && p.class_name !== STATE.pdfFilterClass) return false;
    if (STATE.pdfFilterCat === "fav") {
      if (!STATE.favorites.has(Number(p.id))) return false;
    } else if (p.category !== STATE.pdfFilterCat) return false;
    if (STATE.pdfFilterSub !== "Dhammaan" && p.subject !== STATE.pdfFilterSub) return false;
    if (q && !(`${p.title} ${p.subject} ${p.class_name}`.toLowerCase().includes(q))) return false;
    return true;
  });

  const box = document.getElementById("pdfList");
  if (!items.length) {
    box.innerHTML = `<div class="empty">📚 Weli PDF kuma jiro qaybtan.</div>`;
    return;
  }

  box.innerHTML = items.map(p => {
    const isFav = STATE.favorites.has(Number(p.id));
    return `
      <div class="item-box">
        <div class="row-between">
          ${subBadgeHtml(p.subject)}
          <span class="muted">${esc(p.class_name)} • ${p.category === "book" ? "📖 Buug" : "📝 Imtixaan"}</span>
        </div>
        <div style="font-weight:800;font-size:14px;margin-top:8px">${esc(p.title)}</div>
        <div class="row-wrap mt-8">
          <button class="btn btn-primary btn-sm" onclick="requestPdf(${p.id})">📥 Telegram u dir</button>
          <button class="btn btn-gold btn-sm" onclick="extractAiNotesFromPdf(${p.id}, this)">✨ AI Notes</button>
          <button class="btn ${isFav ? "btn-gold" : "btn-soft"} btn-sm" onclick="toggleFavoritePdf(${p.id})">${isFav ? "⭐ Jecel" : "☆ Jecel"}</button>
        </div>
      </div>
    `;
  }).join("");
}

async function requestPdf(pdfId) {
  showToast("📥 PDF-ka ayaa chat-kaaga loo dirayaa...");
  try {
    await api("/api/send_pdf", { method: "POST", body: JSON.stringify({ pdf_id: pdfId }) });
    showToast("✅ PDF-kii waa laguugu soo diray chat-ka!");
  } catch (e) { showToast("❌ " + e.message); }
}

async function toggleFavoritePdf(pdfId) {
  try {
    const res = await api("/api/favorites", { method: "POST", body: JSON.stringify({ pdf_id: pdfId }) });
    if (res.favorited) STATE.favorites.add(Number(pdfId));
    else STATE.favorites.delete(Number(pdfId));
    renderLibrary();
  } catch (e) { showToast("❌ " + e.message); }
}

async function extractAiNotesFromPdf(pdfId, btn) {
  btn.disabled = true; btn.textContent = "⏳ AI akhrinaya...";
  try {
    const res = await api("/api/ai/pdf_notes", { method: "POST", body: JSON.stringify({ pdf_id: pdfId }) });
    if (res.note) STATE.notes.unshift(res.note);
    if (res.ai_status) STATE.ai_status = res.ai_status;
    showToast("🎉 Notes Af-Soomaali ah ayaa laga soo saaray PDF-ka! Ka eeg E-Notes.");
    switchTab("notes");
  } catch (e) { showToast("❌ " + e.message); }
  finally { btn.disabled = false; btn.textContent = "✨ AI Notes"; }
}

/* ==================== ACHIEVEMENTS, XP & DAILY CHALLENGES ==================== */
function renderAchievements() {
  const xp = Number(STATE.settings.xp || 0);
  const lvl = Number(STATE.settings.level || 1);
  const streak = Number(STATE.settings.streak_days || 0);
  const mins = Number(STATE.settings.study_minutes_total || 0);
  const xpInLvl = xp % 100;

  document.getElementById("achLevelTitle").textContent = `🏆 Level ${lvl}`;
  document.getElementById("achXpSub").textContent = `${xp} XP • ${100 - xpInLvl} XP ilaa Level ${lvl + 1}`;
  document.getElementById("achStreakNum").textContent = `🔥 ${streak}`;
  document.getElementById("achXpBar").style.width = `${xpInLvl}%`;

  const chBox = document.getElementById("dailyChallengesList");
  chBox.innerHTML = (STATE.challenges || []).map(c => {
    const pct = Math.min(100, Math.round((c.progress / Math.max(1, c.target)) * 100));
    const ready = c.progress >= c.target && !c.claimed;
    return `
      <div class="item-box">
        <div class="row-between">
          <div style="font-weight:800;font-size:13px">${esc(c.title)}</div>
          <span class="badge badge-gold">+${c.xp} XP</span>
        </div>
        <div class="progress-track"><div class="progress-fill fill-gold" style="width:${pct}%"></div></div>
        <div class="row-between mt-8">
          <span class="muted">${c.progress} / ${c.target}</span>
          ${c.claimed ? `<span class="badge badge-green">✅ La qaatay</span>`
            : (ready ? `<button class="btn btn-gold btn-sm" onclick="claimChallenge('${esc(c.key)}')">🎁 Qaado XP</button>` : `<span class="muted">Weli socda</span>`)}
        </div>
      </div>
    `;
  }).join("");

  const badges = [
    { ico: "🚀", name: "Bilow Fiican", desc: "Hel 50+ XP", ok: xp >= 50 },
    { ico: "🔥", name: "Xiriir 3 Maalmood", desc: "3 maalmood oo xiriir ah", ok: streak >= 3 },
    { ico: "📓", name: "Qoraa Firfircoon", desc: "Kaydi 5+ Notes", ok: STATE.notes.length >= 5 },
    { ico: "📝", name: "Horyaal Imtixaan", desc: "Dhammaystir 3+ Imtixaan AI", ok: STATE.quizzes.length >= 3 },
    { ico: "⏱️", name: "Saacad Wax-akhris", desc: "Wax akhri 60+ daqiiqo", ok: mins >= 60 },
    { ico: "🧠", name: "Maskax Furan", desc: "Baro 10+ Flashcards", ok: STATE.flashcards.filter(x => x.status === "known").length >= 10 }
  ];

  document.getElementById("badgesGrid").innerHTML = badges.map(b => `
    <div class="achievement-card ${b.ok ? "unlocked" : ""}">
      <div style="font-size:28px">${b.ok ? b.ico : "🔒"}</div>
      <div style="font-weight:800;font-size:13px;margin-top:4px">${b.name}</div>
      <div class="muted">${b.desc}</div>
    </div>
  `).join("");
}

async function claimChallenge(key) {
  try {
    const res = await api("/api/challenges/claim", { method: "POST", body: JSON.stringify({ key }) });
    if (res.settings) STATE.settings = { ...STATE.settings, ...res.settings };
    if (res.challenges) STATE.challenges = res.challenges;
    renderHeaderAndProfile();
    renderAchievements();
    showToast(`🎁 Hambalyo! Waxaad heshay +${res.xp_awarded} XP!`);
  } catch (e) { showToast("❌ " + e.message); }
}

/* ==================== VOICE READER (FREE WEB SPEECH API) ==================== */
function initVoices() {
  if (!("speechSynthesis" in window)) return;
  const load = () => {
    ttsVoices = window.speechSynthesis.getVoices() || [];
    const sel = document.getElementById("ttsVoiceSelect");
    if (!sel) return;
    if (!ttsVoices.length) {
      sel.innerHTML = `<option value="">Codka caadiga ah ee qalabka</option>`;
      return;
    }
    sel.innerHTML = ttsVoices.map((v, i) => `<option value="${i}">${esc(v.name)} (${esc(v.lang)})</option>`).join("");
  };
  load();
  window.speechSynthesis.onvoiceschanged = load;
}

function renderVoiceSection() {
  const sel = document.getElementById("ttsNoteSelect");
  if (!sel) return;
  sel.innerHTML = `<option value="">— Dooro Note kaydsan —</option>` +
    STATE.notes.map(n => `<option value="${n.id}">${esc(n.subject)}: ${esc(n.title)}</option>`).join("");
}

function loadNoteToTts(id) {
  const n = STATE.notes.find(x => String(x.id) === String(id));
  if (n) document.getElementById("ttsTextInput").value = `${n.title}.\n\n${n.content}`;
}

function readNoteInVoice(noteId) {
  switchTab("voice");
  loadNoteToTts(noteId);
  ttsPlay();
}

function updateTtsRate(val) {
  ttsRate = parseFloat(val) || 1.0;
  document.getElementById("ttsRateLabel").textContent = `${ttsRate.toFixed(1)}x`;
}

function ttsPlay() {
  if (!("speechSynthesis" in window)) {
    showToast("⚠️ Browser-kan ma taageero codka (Web Speech API).");
    return;
  }
  const text = document.getElementById("ttsTextInput").value.trim();
  if (!text) { showToast("⚠️ Geli qoraal ama dooro Note la akhriyo."); return; }
  window.speechSynthesis.cancel();
  const utter = new SpeechSynthesisUtterance(text);
  utter.rate = ttsRate;
  const vIdx = document.getElementById("ttsVoiceSelect").value;
  if (vIdx !== "" && ttsVoices[Number(vIdx)]) utter.voice = ttsVoices[Number(vIdx)];
  utter.onstart = () => { document.getElementById("ttsStatusText").textContent = "🔊 Wuu akhrinayaa..."; };
  utter.onend = () => { document.getElementById("ttsStatusText").textContent = "✅ Akhrintii way dhammaatay."; };
  utter.onerror = () => { document.getElementById("ttsStatusText").textContent = "⚠️ Codka qalabka lama shidi karin."; };
  window.speechSynthesis.speak(utter);
}

function ttsPauseResume() {
  if (!("speechSynthesis" in window)) return;
  if (window.speechSynthesis.paused) {
    window.speechSynthesis.resume();
    document.getElementById("ttsStatusText").textContent = "🔊 Wuu sii wadaa...";
  } else if (window.speechSynthesis.speaking) {
    window.speechSynthesis.pause();
    document.getElementById("ttsStatusText").textContent = "⏸️ Wuu hakaday.";
  }
}

function ttsStop() {
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  document.getElementById("ttsStatusText").textContent = "⏹️ Waa la joojiyay.";
}

/* ==================== PROGRESS CHARTS ==================== */
function renderProgressCharts() {
  const a = computeAnalytics();
  const isDark = STATE.settings.theme === "dark";

  // 1) 4-Exam Progress Chart
  const c1 = document.getElementById("progressChart");
  if (c1) {
    const dpr = window.devicePixelRatio || 1;
    const w = c1.clientWidth || 320, h = 200;
    c1.width = w * dpr; c1.height = h * dpr;
    const ctx = c1.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.fillStyle = isDark ? "#10172d" : "#ffffff";
    ctx.fillRect(0, 0, w, h);

    const keys = ["shahriga1", "nisfi", "shahriga2", "final"];
    const padL = 34, padR = 16, padT = 22, padB = 34;
    const chartW = w - padL - padR, chartH = h - padT - padB;
    ctx.strokeStyle = isDark ? "#25335c" : "#e2e8f0";
    ctx.fillStyle = isDark ? "#94a3b8" : "#475569";
    ctx.font = "11px sans-serif";
    [0, 50, 100].forEach(p => {
      const y = padT + chartH - (p / 100) * chartH;
      ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(w - padR, y); ctx.stroke();
      ctx.fillText(p + "%", 4, y + 4);
    });

    const barW = Math.min(46, chartW / 6), step = chartW / keys.length;
    keys.forEach((k, i) => {
      const ex = EXAMS[k];
      const maxEx = ex.perSub * STATE.config.subjects.length;
      const score = a.examTotals[k] || 0;
      const pct = maxEx > 0 ? (score / maxEx) * 100 : 0;
      const bh = (pct / 100) * chartH;
      const cx = padL + step * i + step / 2, x = cx - barW / 2, y = padT + chartH - bh;
      ctx.fillStyle = !a.enteredExams.includes(k) ? "#334155" : (pct < 50 ? "#ef4444" : (pct <= 66.7 ? "#f59e0b" : "#10b981"));
      ctx.fillRect(x, y, barW, Math.max(4, bh));
      ctx.fillStyle = isDark ? "#f8fafc" : "#0f172a";
      ctx.font = "bold 11px sans-serif"; ctx.textAlign = "center";
      ctx.fillText(`${Math.round(pct)}%`, cx, Math.max(14, y - 6));
      ctx.fillStyle = isDark ? "#94a3b8" : "#475569"; ctx.font = "11px sans-serif";
      ctx.fillText(ex.short, cx, h - 12);
    });
  }

  // 2) Subject Bars Chart
  const c2 = document.getElementById("subjectChart");
  if (c2) {
    const dpr = window.devicePixelRatio || 1;
    const w = c2.clientWidth || 320, h = 200;
    c2.width = w * dpr; c2.height = h * dpr;
    const ctx = c2.getContext("2d");
    ctx.scale(dpr, dpr);
    ctx.fillStyle = isDark ? "#10172d" : "#ffffff";
    ctx.fillRect(0, 0, w, h);

    const subs = STATE.config.subjects.slice(0, 12);
    const padL = 10, padR = 10, padT = 22, padB = 42;
    const chartW = w - padL - padR, chartH = h - padT - padB;
    const step = chartW / Math.max(1, subs.length);
    const barW = Math.max(10, step * 0.58);

    subs.forEach((s, i) => {
      const mx = a.subjectEnteredMax[s] || 0;
      const pct = mx > 0 ? (a.subjectTotals[s] / mx) * 100 : 0;
      const bh = (pct / 100) * chartH;
      const cx = padL + step * i + step / 2, x = cx - barW / 2, y = padT + chartH - bh;
      ctx.fillStyle = mx === 0 ? "#334155" : getSubMeta(s).color;
      ctx.fillRect(x, y, barW, Math.max(3, bh));
      ctx.fillStyle = isDark ? "#94a3b8" : "#475569";
      ctx.font = "9px sans-serif"; ctx.textAlign = "center";
      ctx.fillText(s.slice(0, 4), cx, h - 18);
    });
  }

  document.getElementById("progMins").textContent = `${STATE.settings.study_minutes_total || 0} daqiiqo`;
  document.getElementById("progQuizzes").textContent = `${STATE.quizzes.length} imtixaan`;
  const known = STATE.flashcards.filter(c => c.status === "known").length;
  document.getElementById("progCards").textContent = `${known} / ${STATE.flashcards.length}`;
  const donePlans = STATE.plans.filter(p => p.is_done).length;
  document.getElementById("progPlans").textContent = `${donePlans} / ${STATE.plans.length}`;
}

/* ==================== SETTINGS & PROFILE ==================== */
function renderSettingsForm() {
  document.getElementById("setFullName").value = STATE.settings.full_name || STATE.user.first_name || "";
  document.getElementById("setGradeLevel").value = STATE.settings.grade_level || "Form 4";
  document.getElementById("setLanguage").value = STATE.settings.language || "so";
  document.getElementById("setNotifyToggle").checked = STATE.settings.notify_enabled !== false;
}

async function saveProfileSettings() {
  const payload = {
    full_name: document.getElementById("setFullName").value.trim() || STATE.user.first_name || "Arday",
    grade_level: document.getElementById("setGradeLevel").value,
    language: document.getElementById("setLanguage").value,
    notify_enabled: document.getElementById("setNotifyToggle").checked
  };
  try {
    const res = await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
    STATE.settings = { ...STATE.settings, ...(res.settings || payload) };
    renderHeaderAndProfile();
    renderAiQuotaBar();
    showToast("✅ Profile-ka iyo Settings-ka waa la kaydiyay!");
  } catch (e) { showToast("❌ " + e.message); }
}

/* ==================== ADMIN PANEL ==================== */
function renderAdminPanel() {
  if (!STATE.user.is_admin || !STATE.admin) return;
  const adm = STATE.admin;
  document.getElementById("admUsers").textContent = adm.users_count;
  document.getElementById("admPdfs").textContent = STATE.pdfs.length;
  document.getElementById("admAiToday").textContent = `${adm.ai_today_total} / ${STATE.ai_status.global_limit}`;
  document.getElementById("admQuizzes").textContent = adm.quizzes_count;

  const tBtn = document.getElementById("admAiToggleBtn");
  const en = STATE.config.ai_enabled !== false;
  tBtn.className = `btn ${en ? "btn-green" : "btn-danger"} btn-sm`;
  tBtn.textContent = en ? "✅ AI Shidan" : "⛔ AI Damisan";

  const pendBox = document.getElementById("admPendingList");
  const pend = adm.pending_submissions || [];
  if (!pend.length) {
    pendBox.innerHTML = `<div class="muted">Ma jiro codsi PDF oo sugaya ansixin.</div>`;
  } else {
    pendBox.innerHTML = pend.map(s => `
      <div class="item-box">
        <div style="font-weight:800;font-size:13.5px">📄 ${esc(s.title)}</div>
        <div class="muted mt-8">👤 ${esc(s.username)} • ${esc(s.class_name)} • ${esc(s.subject)}</div>
        <div class="row-wrap mt-8">
          <button class="btn btn-green btn-sm" onclick="adminSubAction(${s.id}, 'approve_book')">✅ Buug</button>
          <button class="btn btn-primary btn-sm" onclick="adminSubAction(${s.id}, 'approve_exam')">📝 Imtixaan</button>
          <button class="btn btn-danger btn-sm" onclick="adminSubAction(${s.id}, 'reject_sub')">❌ Diid</button>
        </div>
      </div>
    `).join("");
  }

  const pdfBox = document.getElementById("admPdfManageList");
  pdfBox.innerHTML = STATE.pdfs.slice(0, 20).map(p => `
    <div class="row-between item-box" style="margin-bottom:6px">
      <div>
        <div style="font-weight:800;font-size:13px">${esc(p.title)}</div>
        <div class="muted">${esc(p.class_name)} • ${esc(p.subject)}</div>
      </div>
      <button class="btn btn-danger btn-sm" onclick="adminDeletePdf(${p.id})">🗑️</button>
    </div>
  `).join("") || `<div class="muted">Library-gu wuu madhan yahay.</div>`;

  document.getElementById("admSubjectsInput").value = STATE.config.subjects.join(", ");
  document.getElementById("admClassesInput").value = STATE.config.classes.join(", ");
}

async function adminToggleAi() {
  const next = !(STATE.config.ai_enabled !== false);
  try {
    await api("/api/admin/action", { method: "POST", body: JSON.stringify({ action: "toggle_ai", enabled: next }) });
    STATE.config.ai_enabled = next;
    STATE.ai_status.ai_enabled = next;
    STATE.ai_status.paused = !next;
    renderAdminPanel();
    renderAiQuotaBar();
    showToast(next ? "✅ AI-ga dib ayaa loo shiday!" : "⛔ AI-ga waa la hakiyay.");
  } catch (e) { showToast("❌ " + e.message); }
}

async function adminSubAction(subId, action) {
  try {
    const res = await api("/api/admin/action", { method: "POST", body: JSON.stringify({ action, sub_id: subId }) });
    STATE.admin.pending_submissions = (STATE.admin.pending_submissions || []).filter(x => x.id !== subId);
    if (res.pdf) STATE.pdfs.unshift(res.pdf);
    renderAdminPanel();
    showToast(action === "reject_sub" ? "❌ Codsiga waa la diiday." : "✅ Waa la ansixiyay waxaana lagu daray Library-ga!");
  } catch (e) { showToast("❌ " + e.message); }
}

async function adminDeletePdf(pdfId) {
  if (!confirm("Ma hubtaa inaad PDF-kan ka tirtirto Library-ga?")) return;
  try {
    await api("/api/admin/action", { method: "POST", body: JSON.stringify({ action: "delete_pdf", pdf_id: pdfId }) });
    STATE.pdfs = STATE.pdfs.filter(x => x.id !== pdfId);
    renderAdminPanel();
    showToast("🗑️ PDF-ka waa la tirtiray.");
  } catch (e) { showToast("❌ " + e.message); }
}

async function adminSaveConfig() {
  const subjects = document.getElementById("admSubjectsInput").value.split(",").map(x => x.trim()).filter(Boolean);
  const classes = document.getElementById("admClassesInput").value.split(",").map(x => x.trim()).filter(Boolean);
  if (!subjects.length || !classes.length) { showToast("⚠️ Geli ugu yaraan hal maado iyo hal fasal."); return; }
  try {
    const res = await api("/api/admin/action", { method: "POST", body: JSON.stringify({ action: "save_config", subjects, classes }) });
    if (res.config) {
      STATE.config.subjects = res.config.subjects;
      STATE.config.classes = res.config.classes;
    }
    populateSubjectSelects();
    showToast("✅ Maadooyinka iyo Fasallada waa la cusboonaysiiyay!");
  } catch (e) { showToast("❌ " + e.message); }
}

/* ==================== BOOTSTRAP ==================== */
async function boot() {
  applyTheme(STATE.settings.theme);
  populateSubjectSelects();
  updateTimerDisplay();
  initVoices();

  try {
    const data = await api("/api/bootstrap");
    STATE.user = data.user || STATE.user;
    if (data.config) STATE.config = { ...STATE.config, ...data.config };
    STATE.settings = { ...STATE.settings, ...(data.settings || {}) };
    STATE.notes = data.notes || [];
    STATE.pdfs = data.pdfs || [];
    STATE.favorites = new Set((data.favorites || []).map(Number));
    STATE.flashcards = data.flashcards || [];
    STATE.quizzes = data.quizzes || [];
    STATE.plans = data.plans || [];
    STATE.challenges = data.challenges || [];
    STATE.ai_status = data.ai_status || STATE.ai_status;
    STATE.admin = data.admin || null;

    STATE.grades = { shahriga1: {}, nisfi: {}, shahriga2: {}, final: {} };
    (data.grades || []).forEach(g => {
      if (STATE.grades[g.exam_type]) STATE.grades[g.exam_type][g.subject] = g.score;
    });

    applyTheme(STATE.settings.theme);
    populateSubjectSelects();
    renderDashboard();
    renderAiQuotaBar();
    renderExamUI();
    renderNotes();
    renderLibrary();
  } catch (e) {
    showToast("⚠️ " + e.message);
  }
}

boot();
