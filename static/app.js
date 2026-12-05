/* JEE CBT Portal Frontend Application */

const app = (() => {
  const state = {
    user: null,
    view: "home", // home | auth | student_quizzes | student_history | submitted_pending | cbt | result | admin_quizzes | admin_editor | admin_results | admin_students | admin_volunteers | volunteer_papers
    authTab: "login",
    pendingQuizId: null,
    publicData: { quizzes: [], stats: { total_quizzes: 0, total_questions: 0, total_students: 0, total_submissions: 0 } },
    quizzes: [],
    pastAttempts: [],
    activeResult: null,
    resultBackView: "student_history",
    resultFilter: "all",
    adminOverview: null,
    adminEditingQuiz: null, // { quiz, questions }
    adminEditingQuestion: null,
    adminResultsQuizId: null,
    adminResultsData: null,
    adminStudents: [],
    adminVolunteers: [],
    volunteerOverview: null,
    submittedInfo: null,
    cbt: null, // { attemptId, quiz, questions, currentIdx, subjectFilter, remainingSeconds, qEnteredAtMs, timerId, autosaveId, countdownId }
    countdownIntervalId: null,
  };

  /* ---------- Utilities ---------- */
  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtDuration(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m ${String(s).padStart(2, "0")}s`;
    if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
    return `${s}s`;
  }

  function fmtClock(sec) {
    sec = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    if (h > 0) return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function fmtDateTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function toLocalDatetimeInput(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return "";
    const offset = d.getTimezoneOffset();
    const local = new Date(d.getTime() - offset * 60000);
    return local.toISOString().slice(0, 16);
  }

  function fmtAnswer(val) {
    if (val === null || val === undefined || val === "" || (Array.isArray(val) && val.length === 0)) {
      return "Unattempted";
    }
    if (Array.isArray(val)) return val.join(", ");
    return String(val);
  }

  function qTypeLabel(t) {
    if (t === "single") return "Single Correct";
    if (t === "multiple") return "Multiple Correct";
    return "Numerical Value";
  }

  function toast(msg, type = "info") {
    const root = document.getElementById("toast-root");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    root.appendChild(el);
    setTimeout(() => el.remove(), 3600);
  }

  function showModal(html) {
    const root = document.getElementById("modal-root");
    root.innerHTML = `<div class="modal-card">${html}</div>`;
    root.classList.remove("hidden");
  }

  function closeModal() {
    const root = document.getElementById("modal-root");
    root.classList.add("hidden");
    root.innerHTML = "";
  }

  /** Read the jee_csrf cookie set by the server (not HttpOnly, readable by JS). */
  function getCsrfToken() {
    const match = document.cookie.split("; ").find(c => c.startsWith("jee_csrf="));
    return match ? match.split("=")[1] : "";
  }

  async function api(url, opts = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    // Attach CSRF token on every request so the server can validate it.
    const csrf = getCsrfToken();
    if (csrf) headers["X-CSRF-Token"] = csrf;
    const res = await fetch(url, Object.assign({}, opts, { headers, credentials: "same-origin" }));
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { error: text }; }
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  /* ---------- Lifecycle & Routing ---------- */
  async function init() {
    // Fetch (or refresh) the CSRF token first so it is in place for all API calls.
    try { await fetch("/api/auth/csrf", { credentials: "same-origin" }); } catch { /* non-fatal */ }
    try {
      const [meData, pubData] = await Promise.all([
        api("/api/auth/me"),
        api("/api/public/overview").catch(() => ({ quizzes: [], stats: {} })),
      ]);
      state.user = meData.user;
      state.publicData = pubData;
      if (!state.user) {
        state.view = "home";
        render();
        startUpcomingCountdowns();
      } else if (state.user.role === "admin") {
        await goAdminQuizzes();
      } else if (state.user.role === "volunteer") {
        await goVolunteerPapers();
      } else {
        await goStudentQuizzes();
      }
    } catch (err) {
      state.view = "home";
      render();
    }
  }

  async function goPublicHome(scrollTargetId = null) {
    clearIntervals();
    try {
      state.publicData = await api("/api/public/overview");
    } catch {
      // keep existing publicData
    }
    state.view = "home";
    render();
    startUpcomingCountdowns();
    if (scrollTargetId) {
      setTimeout(() => document.getElementById(scrollTargetId)?.scrollIntoView({ behavior: "smooth" }), 50);
    }
  }

  function openAuth(tab = "login", pendingQuizId = null) {
    clearIntervals();
    state.authTab = tab;
    state.pendingQuizId = pendingQuizId;
    state.view = "auth";
    render();
  }

  function clearIntervals() {
    if (state.countdownIntervalId) {
      clearInterval(state.countdownIntervalId);
      state.countdownIntervalId = null;
    }
  }

  function stopCbtTimers() {
    if (state.cbt) {
      clearInterval(state.cbt.timerId);
      clearInterval(state.cbt.autosaveId);
      clearInterval(state.cbt.qTickId);
    }
  }

  async function goHome() {
    if (!state.user) {
      return goPublicHome();
    }
    if (state.user.role === "admin") {
      return goAdminQuizzes();
    }
    if (state.user.role === "volunteer") {
      return goVolunteerPapers();
    }
    return goStudentQuizzes();
  }

  async function goStudentQuizzes() {
    clearIntervals();
    const data = await api("/api/quizzes");
    state.quizzes = data.quizzes || [];
    state.view = "student_quizzes";
    render();
    startUpcomingCountdowns();
  }

  async function goStudentHistory() {
    clearIntervals();
    const data = await api("/api/attempts/mine");
    state.pastAttempts = data.attempts || [];
    state.view = "student_history";
    render();
  }

  async function openResult(attemptId, backView = "student_history") {
    clearIntervals();
    try {
      const data = await api(`/api/attempts/${attemptId}/result`);
      state.activeResult = data;
      state.resultBackView = backView;
      state.resultFilter = "all";
      state.view = "result";
      render();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function goAdminQuizzes() {
    clearIntervals();
    const data = await api("/api/admin/overview");
    state.adminOverview = data;
    state.view = "admin_quizzes";
    render();
  }

  async function openAdminQuizEditor(quizId) {
    clearIntervals();
    const data = await api(`/api/admin/quizzes/${quizId}`);
    state.adminEditingQuiz = data;
    state.adminEditingQuestion = null;
    state.view = "admin_editor";
    render();
  }

  async function goAdminResults(quizId = null) {
    clearIntervals();
    if (!state.adminOverview) {
      state.adminOverview = await api("/api/admin/overview");
    }
    const quizzes = state.adminOverview.quizzes || [];
    const targetId = quizId || state.adminResultsQuizId || (quizzes[0] ? quizzes[0].id : null);
    state.adminResultsQuizId = targetId;
    if (targetId) {
      state.adminResultsData = await api(`/api/admin/quizzes/${targetId}/results`);
    } else {
      state.adminResultsData = null;
    }
    state.view = "admin_results";
    render();
  }

  async function goAdminStudents() {
    clearIntervals();
    const data = await api("/api/admin/students");
    state.adminStudents = data.students || [];
    state.view = "admin_students";
    render();
  }

  async function goAdminVolunteers() {
    clearIntervals();
    try {
      const data = await api("/api/admin/volunteers");
      state.adminVolunteers = data.volunteers || [];
      state.view = "admin_volunteers";
      render();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function goVolunteerPapers() {
    clearIntervals();
    try {
      state.volunteerOverview = await api("/api/volunteer/overview");
      state.view = "volunteer_papers";
      render();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* ---------- Paper review workflow (volunteer drafts -> admin publishes into a quiz slot) ---------- */
  const PAPER_STATUS = {
    draft: { label: "DRAFT", cls: "gray" },
    pending: { label: "AWAITING REVIEW", cls: "amber" },
    published: { label: "PUBLISHED", cls: "green" },
  };

  function paperStatusBadge(q) {
    const st = PAPER_STATUS[q.paper_status] || PAPER_STATUS.draft;
    return `<span class="badge badge-${st.cls}">${st.label}</span>`;
  }

  function findPaper(quizId) {
    return (state.adminOverview?.quizzes || []).find((x) => x.id === quizId)
      || (state.volunteerOverview?.quizzes || []).find((x) => x.id === quizId)
      || (state.adminEditingQuiz?.quiz?.id === quizId ? state.adminEditingQuiz.quiz : null);
  }

  async function refreshAfterPaperChange(quizId) {
    if (state.user.role === "volunteer") {
      if (state.view === "admin_editor" && quizId) await openAdminQuizEditor(quizId);
      else await goVolunteerPapers();
    } else if (state.view === "admin_editor" && quizId) {
      await openAdminQuizEditor(quizId);
    } else {
      await goAdminQuizzes();
    }
  }

  async function submitForReview(quizId) {
    if (!confirm("Submit this paper to the admin for review?\n\nYou can't edit it while it is under review, unless you withdraw it.")) return;
    try {
      await api(`/api/volunteer/quizzes/${quizId}/submit`, { method: "POST" });
      toast("Paper submitted. The admin will review it and schedule a quiz slot.", "success");
      await goVolunteerPapers();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function withdrawPaper(quizId) {
    try {
      await api(`/api/volunteer/quizzes/${quizId}/withdraw`, { method: "POST" });
      toast("Paper withdrawn. It is a draft again and you can edit it.", "success");
      await refreshAfterPaperChange(quizId);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function openPublishModal(quizId) {
    const q = findPaper(quizId);
    if (!q) return;
    const base = q.start_time ? new Date(q.start_time) : new Date(Date.now() + 86400000);
    const startVal = toLocalDatetimeInput(base.toISOString());
    const endVal = toLocalDatetimeInput(
      (q.end_time ? new Date(q.end_time) : new Date(base.getTime() + 7 * 86400000)).toISOString()
    );
    showModal(`
      <h2 style="margin-top:0">Publish to a Quiz Slot</h2>
      <p class="section-sub" style="margin-top:-4px"><strong>${esc(q.title)}</strong> · ${q.question_count ?? ""} questions${q.creator_name && q.creator_role === "volunteer" ? ` · designed by ${esc(q.creator_name)}` : ""}</p>
      <form onsubmit="app.publishPaper(event, ${q.id})">
        <div class="grid-2">
          <div class="form-group">
            <label>Slot Opens</label>
            <input id="pub-start" type="datetime-local" required value="${startVal}">
          </div>
          <div class="form-group">
            <label>Slot Closes</label>
            <input id="pub-end" type="datetime-local" required value="${endVal}">
          </div>
        </div>
        <div class="form-group">
          <label>Duration (Minutes)</label>
          <input id="pub-duration" type="number" min="1" max="360" required value="${q.duration_minutes}">
        </div>
        <p style="font-size:12.5px;color:var(--text-muted);margin:0 0 16px">
          The paper becomes visible to students as an upcoming quiz. Scores, ranks and solutions stay hidden from students until the slot closes.
        </p>
        <div style="display:flex;justify-content:flex-end;gap:10px">
          <button type="button" class="btn btn-outline" onclick="app.closeModal()">Cancel</button>
          <button type="submit" class="btn btn-primary">Publish Paper</button>
        </div>
      </form>
    `);
  }

  async function publishPaper(e, quizId) {
    e.preventDefault();
    const startVal = document.getElementById("pub-start").value;
    const endVal = document.getElementById("pub-end").value;
    try {
      await api(`/api/admin/quizzes/${quizId}/publish`, {
        method: "POST",
        body: JSON.stringify({
          start_time: new Date(startVal).toISOString(),
          end_time: new Date(endVal).toISOString(),
          duration_minutes: Number(document.getElementById("pub-duration").value),
        }),
      });
      closeModal();
      toast("Paper published to the quiz slot.", "success");
      await refreshAfterPaperChange(quizId);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function openReturnModal(quizId) {
    showModal(`
      <h2 style="margin-top:0">Return Paper to Volunteer</h2>
      <form onsubmit="app.returnPaper(event, ${quizId})">
        <div class="form-group">
          <label>What should be changed?</label>
          <textarea id="ret-note" rows="4" placeholder="e.g. Q3 answer key looks wrong, add a diagram for Q7..."></textarea>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:10px">
          <button type="button" class="btn btn-outline" onclick="app.closeModal()">Cancel</button>
          <button type="submit" class="btn btn-primary">Send Back</button>
        </div>
      </form>
    `);
  }

  async function returnPaper(e, quizId) {
    e.preventDefault();
    try {
      await api(`/api/admin/quizzes/${quizId}/return`, {
        method: "POST",
        body: JSON.stringify({ note: document.getElementById("ret-note").value.trim() }),
      });
      closeModal();
      toast("Paper sent back to the volunteer.", "success");
      await refreshAfterPaperChange(quizId);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function openVolunteerModal() {
    showModal(`
      <h2 style="margin-top:0">Add Volunteer Account</h2>
      <p class="section-sub" style="margin-top:-4px">Volunteers can design and upload papers as drafts. They cannot publish, schedule, or see results.</p>
      <form onsubmit="app.createVolunteer(event)">
        <div class="form-group"><label>Full Name</label><input id="vol-name" required minlength="2" placeholder="e.g. Meera Iyer"></div>
        <div class="form-group"><label>Email</label><input id="vol-email" type="email" required placeholder="volunteer@example.com"></div>
        <div class="grid-2">
          <div class="form-group"><label>Temporary Password</label><input id="vol-password" type="password" minlength="8" required placeholder="Min 8 chars, 1 uppercase, 1 digit"></div>
          <div class="form-group"><label>ID / Roll No. (Optional)</label><input id="vol-roll"></div>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:10px">
          <button type="button" class="btn btn-outline" onclick="app.closeModal()">Cancel</button>
          <button type="submit" class="btn btn-primary">Create Volunteer</button>
        </div>
      </form>
    `);
  }

  async function createVolunteer(e) {
    e.preventDefault();
    try {
      await api("/api/admin/volunteers", {
        method: "POST",
        body: JSON.stringify({
          name: document.getElementById("vol-name").value.trim(),
          email: document.getElementById("vol-email").value.trim(),
          password: document.getElementById("vol-password").value,
          roll_number: document.getElementById("vol-roll").value.trim(),
        }),
      });
      closeModal();
      toast("Volunteer account created. Share the email and temporary password with them.", "success");
      await goAdminVolunteers();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function deleteVolunteer(id, name) {
    if (!confirm(`Remove volunteer "${name}"?\n\nTheir login is deleted. Their papers stay in the system.`)) return;
    try {
      await api(`/api/admin/volunteers/${id}`, { method: "DELETE" });
      toast("Volunteer removed.", "success");
      await goAdminVolunteers();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* ---------- Auth Actions ---------- */
  function switchAuthTab(tab) {
    state.authTab = tab;
    render();
  }

  function fillDemo(email, password) {
    state.authTab = "login";
    render();
    document.getElementById("login-email").value = email;
    document.getElementById("login-password").value = password;
  }

  async function handleLogin(e) {
    e.preventDefault();
    const email = document.getElementById("login-email").value.trim();
    const password = document.getElementById("login-password").value;
    try {
      const data = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      state.user = data.user;
      toast(`Welcome back, ${data.user.name}!`, "success");
      const pending = state.pendingQuizId;
      state.pendingQuizId = null;
      if (pending && data.user.role === "student") {
        await startQuiz(pending);
      } else {
        await goHome();
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function handleRegister(e) {
    e.preventDefault();
    const name = document.getElementById("reg-name").value.trim();
    const email = document.getElementById("reg-email").value.trim();
    const password = document.getElementById("reg-password").value;
    const target_exam = document.getElementById("reg-target").value.trim();
    const roll_number = document.getElementById("reg-roll").value.trim();
    try {
      const data = await api("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({ name, email, password, target_exam, roll_number }),
      });
      state.user = data.user;
      toast("Account created! You can now attempt live JEE quizzes.", "success");
      const pending = state.pendingQuizId;
      state.pendingQuizId = null;
      if (pending) {
        await startQuiz(pending);
      } else {
        await goHome();
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function logout() {
    stopCbtTimers();
    clearIntervals();
    await api("/api/auth/logout", { method: "POST" });
    state.user = null;
    state.cbt = null;
    state.pendingQuizId = null;
    await goPublicHome();
  }

  function openChangePasswordModal() {
    showModal(`
      <h3 style="margin-top:0">Change Password</h3>
      <form onsubmit="app.submitChangePassword(event)">
        <div class="form-group">
          <label>Current Password</label>
          <input id="cp-current" type="password" required placeholder="Enter current password">
        </div>
        <div class="form-group">
          <label>New Password (min 8 chars, 1 uppercase, 1 digit)</label>
          <input id="cp-new" type="password" minlength="8" required placeholder="Min 8 chars, e.g. NewPass@1">
        </div>
        <div class="form-group">
          <label>Confirm New Password</label>
          <input id="cp-confirm" type="password" minlength="8" required placeholder="Repeat new password">
        </div>
        <div class="btn-row" style="justify-content:flex-end;margin-top:14px">
          <button type="button" class="btn btn-outline" onclick="app.closeModal()">Cancel</button>
          <button type="submit" class="btn btn-primary">Update Password</button>
        </div>
      </form>
    `);
  }

  async function submitChangePassword(e) {
    e.preventDefault();
    const current_password = document.getElementById("cp-current").value;
    const new_password = document.getElementById("cp-new").value;
    const confirm_pw = document.getElementById("cp-confirm").value;
    if (new_password !== confirm_pw) {
      toast("New passwords do not match.", "error");
      return;
    }
    try {
      await api("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({ current_password, new_password }),
      });
      closeModal();
      toast("Password updated and other active sessions signed out.", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* ---------- Student Quiz Start & CBT Runner ---------- */
  async function startQuiz(quizId) {
    try {
      const data = await api(`/api/quizzes/${quizId}/start`, { method: "POST" });
      clearIntervals();
      const questions = data.questions.map((q) => {
        const hasSaved = q.saved_answer !== null && q.saved_answer !== undefined && !(Array.isArray(q.saved_answer) && q.saved_answer.length === 0);
        return {
          id: q.id,
          question_order: q.question_order,
          subject: q.subject,
          question_type: q.question_type,
          prompt: q.prompt,
          image_url: q.image_url || "",
          options: q.options || [],
          marks: q.marks,
          negative_marks: q.negative_marks,
          answer: q.saved_answer ?? (q.question_type === "multiple" ? [] : null),
          time_spent_seconds: q.time_spent_seconds || 0,
          review_status: q.review_status === "not_visited" && hasSaved ? "answered" : (q.review_status || "not_visited"),
        };
      });

      // Mark first question visited
      if (questions.length > 0 && questions[0].review_status === "not_visited") {
        questions[0].review_status = "not_answered";
      }

      state.cbt = {
        attemptId: data.attempt.id,
        quiz: data.quiz,
        questions,
        currentIdx: 0,
        subjectFilter: "All",
        remainingSeconds: data.attempt.remaining_seconds,
        qEnteredAtMs: Date.now(),
        submitting: false,
      };

      state.cbt.timerId = setInterval(() => {
        if (!state.cbt) return;
        state.cbt.remainingSeconds = Math.max(0, state.cbt.remainingSeconds - 1);
        const timerEl = document.getElementById("cbt-timer-pill");
        if (timerEl) {
          timerEl.textContent = fmtClock(state.cbt.remainingSeconds);
          timerEl.className = "timer-pill tabular" + (state.cbt.remainingSeconds <= 60 ? " danger" : state.cbt.remainingSeconds <= 300 ? " warn" : "");
        }
        if (state.cbt.remainingSeconds <= 0 && !state.cbt.submitting) {
          toast("Time is up! Submitting your exam automatically...", "info");
          submitCbt(true);
        }
      }, 1000);

      state.cbt.qTickId = setInterval(() => {
        if (!state.cbt) return;
        const q = state.cbt.questions[state.cbt.currentIdx];
        const liveSec = q.time_spent_seconds + Math.floor((Date.now() - state.cbt.qEnteredAtMs) / 1000);
        const el = document.getElementById("cbt-q-time");
        if (el) el.textContent = fmtClock(liveSec);
      }, 1000);

      state.cbt.autosaveId = setInterval(() => {
        saveCbtProgress(false);
      }, 15000);

      state.view = "cbt";
      render();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function flushCurrentQuestionTime() {
    if (!state.cbt) return;
    const now = Date.now();
    const elapsedSec = Math.max(0, Math.round((now - state.cbt.qEnteredAtMs) / 1000));
    const q = state.cbt.questions[state.cbt.currentIdx];
    if (q) {
      q.time_spent_seconds += elapsedSec;
    }
    state.cbt.qEnteredAtMs = now;
  }

  function hasValidAnswer(q) {
    if (q.question_type === "multiple") return Array.isArray(q.answer) && q.answer.length > 0;
    if (q.question_type === "numerical") return q.answer !== null && q.answer !== undefined && String(q.answer).trim() !== "";
    return q.answer !== null && q.answer !== undefined && String(q.answer).trim() !== "";
  }

  function selectQuestion(idx) {
    if (!state.cbt || idx < 0 || idx >= state.cbt.questions.length) return;
    flushCurrentQuestionTime();
    const prevQ = state.cbt.questions[state.cbt.currentIdx];
    if (prevQ && prevQ.review_status === "not_visited") {
      prevQ.review_status = hasValidAnswer(prevQ) ? "answered" : "not_answered";
    }
    state.cbt.currentIdx = idx;
    const nextQ = state.cbt.questions[idx];
    if (nextQ.review_status === "not_visited") {
      nextQ.review_status = "not_answered";
    }
    render();
  }

  function setSubjectFilter(subj) {
    if (!state.cbt) return;
    state.cbt.subjectFilter = subj;
    if (subj !== "All") {
      const firstIdx = state.cbt.questions.findIndex((q) => q.subject === subj);
      if (firstIdx >= 0) {
        selectQuestion(firstIdx);
        return;
      }
    }
    render();
  }

  function pickSingleOption(optId) {
    const q = state.cbt.questions[state.cbt.currentIdx];
    q.answer = optId;
    q.review_status = q.review_status === "marked" || q.review_status === "answered_marked" ? "answered_marked" : "answered";
    render();
  }

  function toggleMultipleOption(optId) {
    const q = state.cbt.questions[state.cbt.currentIdx];
    const arr = Array.isArray(q.answer) ? [...q.answer] : [];
    const pos = arr.indexOf(optId);
    if (pos >= 0) arr.splice(pos, 1);
    else arr.push(optId);
    q.answer = arr.sort();
    if (arr.length > 0) {
      q.review_status = q.review_status === "marked" || q.review_status === "answered_marked" ? "answered_marked" : "answered";
    } else {
      q.review_status = q.review_status === "answered_marked" ? "marked" : "not_answered";
    }
    render();
  }

  function setNumericalAnswer(val) {
    const q = state.cbt.questions[state.cbt.currentIdx];
    q.answer = val;
    if (String(val).trim() !== "") {
      q.review_status = q.review_status === "marked" || q.review_status === "answered_marked" ? "answered_marked" : "answered";
    } else {
      q.review_status = q.review_status === "answered_marked" ? "marked" : "not_answered";
    }
  }

  function numpadPress(ch) {
    const input = document.getElementById("cbt-numerical-input");
    if (!input) return;
    let cur = input.value || "";
    if (ch === "CLEAR") cur = "";
    else if (ch === "BACK") cur = cur.slice(0, -1);
    else if (ch === "-" && cur.includes("-")) return;
    else if (ch === "-" && cur.length > 0) return;
    else if (ch === "." && cur.includes(".")) return;
    else cur += ch;
    input.value = cur;
    setNumericalAnswer(cur);
    updatePaletteOnly();
  }

  function updatePaletteOnly() {
    // Lightweight re-render for numerical typing without losing input focus
    if (!state.cbt) return;
    const q = state.cbt.questions[state.cbt.currentIdx];
    const btn = document.getElementById(`pal-btn-${q.id}`);
    if (btn) {
      btn.className = `pal-btn pal-${q.review_status} current`;
    }
  }

  function clearResponse() {
    const q = state.cbt.questions[state.cbt.currentIdx];
    q.answer = q.question_type === "multiple" ? [] : null;
    q.review_status = "not_answered";
    render();
  }

  function saveAndNext() {
    const q = state.cbt.questions[state.cbt.currentIdx];
    q.review_status = hasValidAnswer(q) ? "answered" : "not_answered";
    saveCbtProgress(false);
    const nextIdx = (state.cbt.currentIdx + 1) % state.cbt.questions.length;
    selectQuestion(nextIdx);
  }

  function markForReviewAndNext() {
    const q = state.cbt.questions[state.cbt.currentIdx];
    q.review_status = hasValidAnswer(q) ? "answered_marked" : "marked";
    saveCbtProgress(false);
    const nextIdx = (state.cbt.currentIdx + 1) % state.cbt.questions.length;
    selectQuestion(nextIdx);
  }

  async function saveCbtProgress(showToast = false) {
    if (!state.cbt || state.cbt.submitting) return;
    const now = Date.now();
    const extraSec = Math.max(0, Math.round((now - state.cbt.qEnteredAtMs) / 1000));
    const curQ = state.cbt.questions[state.cbt.currentIdx];
    const responses = state.cbt.questions.map((q) => ({
      question_id: q.id,
      answer: q.answer,
      time_spent_seconds: q.id === curQ.id ? q.time_spent_seconds + extraSec : q.time_spent_seconds,
      review_status: q.review_status,
    }));
    try {
      await api(`/api/attempts/${state.cbt.attemptId}/save`, {
        method: "POST",
        body: JSON.stringify({ responses }),
      });
      if (showToast) toast("Responses saved.", "success");
    } catch {
      // silent background autosave
    }
  }

  function confirmSubmitModal() {
    if (!state.cbt) return;
    flushCurrentQuestionTime();
    const counts = { answered: 0, not_answered: 0, marked: 0, answered_marked: 0, not_visited: 0 };
    state.cbt.questions.forEach((q) => {
      counts[q.review_status] = (counts[q.review_status] || 0) + 1;
    });
    showModal(`
      <h2 style="margin-top:0">Submit Examination?</h2>
      <p style="color:var(--text-muted)">Please review your question summary before final submission. You cannot modify answers after submitting.</p>
      <div class="grid-2" style="margin:16px 0">
        <div class="kpi-card"><div class="kpi-label">Answered</div><div class="kpi-value" style="color:var(--green)">${counts.answered + counts.answered_marked}</div></div>
        <div class="kpi-card"><div class="kpi-label">Unattempted / Not Visited</div><div class="kpi-value" style="color:var(--red)">${counts.not_answered + counts.not_visited}</div></div>
        <div class="kpi-card"><div class="kpi-label">Marked for Review</div><div class="kpi-value" style="color:var(--purple)">${counts.marked + counts.answered_marked}</div></div>
        <div class="kpi-card"><div class="kpi-label">Time Remaining</div><div class="kpi-value tabular">${fmtClock(state.cbt.remainingSeconds)}</div></div>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:16px">
        <button class="btn btn-outline" onclick="app.closeModal()">Resume Test</button>
        <button class="btn btn-success" onclick="app.submitCbt(false)">Confirm &amp; Submit</button>
      </div>
    `);
  }

  async function submitCbt(auto = false) {
    if (!state.cbt || state.cbt.submitting) return;
    state.cbt.submitting = true;
    closeModal();
    flushCurrentQuestionTime();
    stopCbtTimers();

    const totalTime = state.cbt.questions.reduce((acc, q) => acc + (q.time_spent_seconds || 0), 0);
    const responses = state.cbt.questions.map((q) => ({
      question_id: q.id,
      answer: q.answer,
      time_spent_seconds: q.time_spent_seconds,
      review_status: q.review_status,
    }));

    try {
      const payload = await api(`/api/attempts/${state.cbt.attemptId}/submit`, {
        method: "POST",
        body: JSON.stringify({ responses, total_time_seconds: totalTime }),
      });
      state.cbt = null;
      if (payload.result_pending) {
        state.submittedInfo = payload;
        state.view = "submitted_pending";
        toast(auto ? "Exam auto-submitted!" : "Exam submitted!", "success");
        render();
        return;
      }
      state.activeResult = payload;
      state.resultBackView = "student_quizzes";
      state.resultFilter = "all";
      state.view = "result";
      toast(auto ? "Exam auto-submitted!" : "Exam submitted! Here is your scorecard.", "success");
      render();
    } catch (err) {
      if (state.cbt) state.cbt.submitting = false;
      toast(err.message, "error");
    }
  }

  /* ---------- Upcoming Quiz Live Countdown ---------- */
  function startUpcomingCountdowns() {
    clearIntervals();
    const update = () => {
      const els = document.querySelectorAll("[data-countdown-start]");
      if (!els.length) return;
      const nowMs = Date.now();
      let needRefresh = false;
      els.forEach((el) => {
        const targetMs = new Date(el.getAttribute("data-countdown-start")).getTime();
        const diffSec = Math.floor((targetMs - nowMs) / 1000);
        if (diffSec <= 0) {
          el.textContent = "Starting now...";
          needRefresh = true;
        } else {
          const d = Math.floor(diffSec / 86400);
          const h = Math.floor((diffSec % 86400) / 3600);
          const m = Math.floor((diffSec % 3600) / 60);
          const s = diffSec % 60;
          el.textContent = d > 0 ? `Starts in ${d}d ${h}h ${m}m` : `Starts in ${fmtClock(diffSec)}`;
        }
      });
      if (needRefresh && state.view === "student_quizzes") {
        clearIntervals();
        goStudentQuizzes();
      } else if (needRefresh && state.view === "home") {
        clearIntervals();
        goPublicHome();
      }
    };
    update();
    state.countdownIntervalId = setInterval(update, 1000);
  }

  /* ---------- Admin Quiz & Question Paper Builder ---------- */
  function openQuizModal(quiz = null) {
    const isEdit = Boolean(quiz);
    const isVol = state.user?.role === "volunteer";
    const now = new Date();
    const defaultStart = toLocalDatetimeInput(quiz ? quiz.start_time : now.toISOString());
    const defaultEnd = toLocalDatetimeInput(quiz ? quiz.end_time : new Date(now.getTime() + 7 * 86400000).toISOString());

    showModal(`
      <h2 style="margin-top:0">${isVol ? (isEdit ? "Edit Paper Details" : "Design New Question Paper") : (isEdit ? "Edit Quiz Details &amp; Timing" : "Create New JEE Question Paper")}</h2>
      ${isVol ? `<p class="section-sub" style="margin-top:-4px">Saved as a draft. The admin chooses the quiz slot when publishing.</p>` : ""}
      <form onsubmit="app.saveQuizForm(event, ${isEdit ? quiz.id : "null"})">
        <div class="form-group">
          <label>Paper Title</label>
          <input id="qz-title" required value="${esc(quiz ? quiz.title : "")}" placeholder="e.g. JEE Main 2026 Grand Test #4">
        </div>
        <div class="form-group">
          <label>Description / Syllabus</label>
          <textarea id="qz-desc" rows="2" placeholder="Topics covered, marking instructions...">${esc(quiz ? quiz.description : "")}</textarea>
        </div>
        <div class="grid-2">
          <div class="form-group">
            <label>Exam Pattern</label>
            <select id="qz-type">
              ${["JEE Main", "JEE Advanced", "JEE Main + Adv Mix", "Chapter Test"].map((t) => `<option ${quiz && quiz.exam_type === t ? "selected" : ""}>${t}</option>`).join("")}
            </select>
          </div>
          <div class="form-group">
            <label>Duration (Minutes)</label>
            <input id="qz-duration" type="number" min="1" max="360" required value="${quiz ? quiz.duration_minutes : 60}">
          </div>
        </div>
        <div class="grid-2 ${isVol ? "hidden" : ""}">
          <div class="form-group">
            <label>Scheduled Start Time</label>
            <input id="qz-start" type="datetime-local" required value="${defaultStart}">
          </div>
          <div class="form-group">
            <label>Scheduled End Time</label>
            <input id="qz-end" type="datetime-local" required value="${defaultEnd}">
          </div>
        </div>
        <div class="grid-2" style="margin-bottom:16px">
          <label style="display:flex;align-items:center;gap:8px;cursor:pointer">
            <input id="qz-partial" type="checkbox" style="width:auto" ${!quiz || quiz.partial_marking ? "checked" : ""}>
            Partial Marking for Multiple Correct
          </label>
          <label class="${isVol ? "hidden" : ""}" style="display:flex;align-items:center;gap:8px;cursor:pointer">
            <input id="qz-published" type="checkbox" style="width:auto" ${!quiz || quiz.is_published ? "checked" : ""}>
            Published (Visible to Students)
          </label>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:10px">
          <button type="button" class="btn btn-outline" onclick="app.closeModal()">Cancel</button>
          <button type="submit" class="btn btn-primary">${isEdit ? "Save Changes" : "Create &amp; Add Questions"}</button>
        </div>
      </form>
    `);
  }

  async function saveQuizForm(e, quizId) {
    e.preventDefault();
    const startVal = document.getElementById("qz-start").value;
    const endVal = document.getElementById("qz-end").value;
    const payload = {
      title: document.getElementById("qz-title").value.trim(),
      description: document.getElementById("qz-desc").value.trim(),
      exam_type: document.getElementById("qz-type").value,
      duration_minutes: Number(document.getElementById("qz-duration").value),
      start_time: new Date(startVal).toISOString(),
      end_time: new Date(endVal).toISOString(),
      partial_marking: document.getElementById("qz-partial").checked,
      is_published: document.getElementById("qz-published").checked,
    };
    if (state.user.role === "volunteer") {
      // Volunteers never set the schedule or publish state (the server ignores them too).
      delete payload.start_time;
      delete payload.end_time;
      delete payload.is_published;
    }
    try {
      if (quizId) {
        await api(`/api/admin/quizzes/${quizId}`, { method: "PUT", body: JSON.stringify(payload) });
        closeModal();
        toast("Quiz updated.", "success");
        if (state.view === "admin_editor") await openAdminQuizEditor(quizId);
        else await refreshAfterPaperChange(null);
      } else {
        const res = await api("/api/admin/quizzes", { method: "POST", body: JSON.stringify(payload) });
        closeModal();
        toast("Quiz created! Now add or upload questions.", "success");
        await openAdminQuizEditor(res.quiz.id);
      }
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function deleteQuiz(quizId, title) {
    if (!confirm(`Delete "${title}" and all its questions & attempts?`)) return;
    try {
      await api(`/api/admin/quizzes/${quizId}`, { method: "DELETE" });
      toast("Quiz deleted.", "success");
      await refreshAfterPaperChange(null);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function editQuizById(quizId) {
    const q = findPaper(quizId);
    if (q) openQuizModal(q);
  }

  function editQuestionById(qid) {
    const q = (state.adminEditingQuiz?.questions || []).find((x) => x.id === qid) || null;
    startEditQuestion(q);
  }

  function startEditQuestion(q = null) {
    state.adminEditingQuestion = q;
    render();
    document.getElementById("q-builder-form")?.scrollIntoView({ behavior: "smooth" });
    // Auto-show diagram preview when editing a question that already has an image.
    if (q && q.image_url) {
      setTimeout(() => updateDiagramPreview(q.image_url), 50);
    }
  }

  function onQuestionTypeChange() {
    const qtype = document.getElementById("qb-type").value;
    const optsWrap = document.getElementById("qb-options-wrap");
    const numWrap = document.getElementById("qb-numerical-wrap");
    const singleKeyWrap = document.getElementById("qb-single-key-wrap");
    const multiKeyWrap = document.getElementById("qb-multi-key-wrap");
    const negInput = document.getElementById("qb-neg");

    if (qtype === "numerical") {
      optsWrap.classList.add("hidden");
      numWrap.classList.remove("hidden");
      if (negInput && !state.adminEditingQuestion) negInput.value = "0";
    } else {
      optsWrap.classList.remove("hidden");
      numWrap.classList.add("hidden");
      if (qtype === "single") {
        singleKeyWrap.classList.remove("hidden");
        multiKeyWrap.classList.add("hidden");
        if (negInput && !state.adminEditingQuestion) negInput.value = "1";
      } else {
        singleKeyWrap.classList.add("hidden");
        multiKeyWrap.classList.remove("hidden");
        if (negInput && !state.adminEditingQuestion) negInput.value = "2";
      }
    }
  }

  async function uploadImageFile(file) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const res = await api("/api/admin/upload-image", {
          method: "POST",
          body: JSON.stringify({ filename: file.name || "diagram.png", data_url: reader.result }),
        });
        const input = document.getElementById("qb-image-url");
        if (input) input.value = res.image_url;
        updateDiagramPreview(res.image_url);
        toast("Diagram uploaded and attached to question!", "success");
      } catch (err) {
        toast(`Image upload failed: ${err.message}`, "error");
      }
    };
    reader.readAsDataURL(file);
  }

  function uploadQuestionImage(e) {
    const file = e.target.files[0];
    if (file) uploadImageFile(file);
    e.target.value = "";
  }

  function handleQuestionImagePaste(e) {
    const items = e.clipboardData?.items || [];
    for (const item of items) {
      if (item.type && item.type.startsWith("image/")) {
        const file = item.getAsFile();
        if (file) {
          e.preventDefault();
          uploadImageFile(file);
          break;
        }
      }
    }
  }

  function isSafeImageUrl(url) {
    const u = (url || "").trim();
    if (!u) return false;
    return u.startsWith("/uploads/") || u.startsWith("https://") || u.startsWith("http://");
  }

  function updateDiagramPreview(url) {
    const wrap = document.getElementById("qb-image-preview-wrap");
    const img = document.getElementById("qb-image-preview");
    if (!wrap || !img) return;
    const trimmed = (url || "").trim();
    if (isSafeImageUrl(trimmed)) {
      img.src = trimmed;
      wrap.classList.remove("hidden");
    } else {
      img.removeAttribute("src");
      wrap.classList.add("hidden");
    }
  }

  function clearQuestionImage() {
    const input = document.getElementById("qb-image-url");
    if (input) input.value = "";
    updateDiagramPreview("");
  }

  async function saveQuestionForm(e) {
    e.preventDefault();
    const qzId = state.adminEditingQuiz.quiz.id;
    const qtype = document.getElementById("qb-type").value;
    const payload = {
      subject: document.getElementById("qb-subject").value,
      question_type: qtype,
      prompt: document.getElementById("qb-prompt").value.trim(),
      image_url: (document.getElementById("qb-image-url")?.value || "").trim(),
      marks: Number(document.getElementById("qb-marks").value),
      negative_marks: Number(document.getElementById("qb-neg").value),
      explanation: document.getElementById("qb-exp").value.trim(),
      tolerance: 0,
      options: [],
      correct_answer: null,
    };

    if (qtype === "numerical") {
      payload.correct_answer = document.getElementById("qb-num-ans").value.trim();
      payload.tolerance = Number(document.getElementById("qb-num-tol").value || 0);
    } else {
      const opts = [];
      ["A", "B", "C", "D"].forEach((id) => {
        const txt = document.getElementById(`qb-opt-${id}`).value.trim();
        if (txt) opts.push({ id, text: txt });
      });
      payload.options = opts;
      if (qtype === "single") {
        payload.correct_answer = document.getElementById("qb-single-key").value;
      } else {
        const checked = Array.from(document.querySelectorAll('input[name="qb-multi-key"]:checked')).map((el) => el.value);
        payload.correct_answer = checked;
      }
    }

    try {
      if (state.adminEditingQuestion) {
        await api(`/api/admin/questions/${state.adminEditingQuestion.id}`, { method: "PUT", body: JSON.stringify(payload) });
        toast("Question updated.", "success");
      } else {
        await api(`/api/admin/quizzes/${qzId}/questions`, { method: "POST", body: JSON.stringify(payload) });
        toast("Question added to paper.", "success");
      }
      await openAdminQuizEditor(qzId);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function deleteQuestion(qid) {
    if (!confirm("Delete this question from the paper?")) return;
    try {
      await api(`/api/admin/questions/${qid}`, { method: "DELETE" });
      toast("Question removed.", "success");
      await openAdminQuizEditor(state.adminEditingQuiz.quiz.id);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function downloadSampleTemplate(fmt) {
    let content = "";
    let filename = "";
    let mime = "";
    if (fmt === "json") {
      content = JSON.stringify(
        [
          {
            subject: "Physics",
            question_type: "single",
            prompt: "What is the SI unit of magnetic flux?",
            options: [
              { id: "A", text: "Tesla" },
              { id: "B", text: "Weber" },
              { id: "C", text: "Henry" },
              { id: "D", text: "Gauss" },
            ],
            correct_answer: "B",
            marks: 4,
            negative_marks: 1,
            explanation: "Weber (Wb) is the SI unit of magnetic flux.",
          },
          {
            subject: "Mathematics",
            question_type: "multiple",
            prompt: "Which of the following functions are differentiable at x = 0?",
            options: [
              { id: "A", text: "f(x) = x²" },
              { id: "B", text: "f(x) = |x|" },
              { id: "C", text: "f(x) = x|x|" },
              { id: "D", text: "f(x) = sin(x)" },
            ],
            correct_answer: ["A", "C", "D"],
            marks: 4,
            negative_marks: 2,
            explanation: "|x| has a sharp corner at x = 0, while x², x|x|, and sin(x) are differentiable at 0.",
          },
          {
            subject: "Chemistry",
            question_type: "numerical",
            prompt: "Find the oxidation state of Cr in K₂Cr₂O₇.",
            correct_answer: 6,
            tolerance: 0,
            marks: 4,
            negative_marks: 0,
            explanation: "2(+1) + 2x + 7(-2) = 0 ⇒ x = +6.",
          },
        ],
        null,
        2
      );
      filename = "jee_paper_template.json";
      mime = "application/json";
    } else {
      content = [
        "subject,question_type,prompt,option_a,option_b,option_c,option_d,correct_answer,tolerance,marks,negative_marks,explanation",
        'Physics,single,"What is the SI unit of magnetic flux?",Tesla,Weber,Henry,Gauss,B,0,4,1,"Weber is the SI unit of magnetic flux."',
        'Mathematics,multiple,"Which functions are differentiable at x=0?",x^2,|x|,x|x|,sin(x),"A,C,D",0,4,2,"|x| is not differentiable at x=0."',
        'Chemistry,numerical,"Find the oxidation state of Cr in K2Cr2O7.",,,,,6,0,4,0,"2(+1)+2x+7(-2)=0 => x=6"',
      ].join("\n");
      filename = "jee_paper_template.csv";
      mime = "text/csv";
    }
    const blob = new Blob([content], { type: mime });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  async function handlePaperFileUpload(e) {
    const file = e.target.files[0];
    if (!file) return;
    const text = await file.text();
    const replace = document.getElementById("upload-replace-chk")?.checked || false;
    const qzId = state.adminEditingQuiz.quiz.id;

    try {
      let payload;
      if (file.name.toLowerCase().endsWith(".csv")) {
        payload = { csv_text: text, replace };
      } else {
        const parsed = JSON.parse(text);
        const questions = Array.isArray(parsed) ? parsed : parsed.questions;
        payload = { questions, replace };
      }
      const res = await api(`/api/admin/quizzes/${qzId}/upload-paper`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      toast(`Uploaded ${res.inserted} questions into the paper!`, "success");
      await openAdminQuizEditor(qzId);
    } catch (err) {
      toast(`Upload failed: ${err.message}`, "error");
    } finally {
      e.target.value = "";
    }
  }

  /* ---------- Views Rendering ---------- */
  function renderNav() {
    const nav = document.getElementById("top-nav");
    if (state.view === "cbt") {
      nav.classList.add("hidden");
      return;
    }
    nav.classList.remove("hidden");
    const links = document.getElementById("nav-links");
    const userBox = document.getElementById("nav-user");

    if (!state.user) {
      links.innerHTML = `
        <button class="nav-link ${state.view === "home" ? "active" : ""}" onclick="app.goPublicHome()">Home</button>
        <button class="nav-link" onclick="app.goPublicHome('front-tests-section')">Live &amp; Upcoming Tests</button>
        <button class="nav-link" onclick="app.goPublicHome('front-pattern-section')">Exam Pattern</button>
      `;
      userBox.innerHTML = `
        <button class="btn btn-outline btn-sm" style="background:transparent;color:#e2e8f0;border-color:#475569" onclick="app.openAuth('login')">Sign In</button>
        <button class="btn btn-primary btn-sm" onclick="app.openAuth('register')">Create Account</button>
      `;
      return;
    }

    if (state.user.role === "admin") {
      links.innerHTML = `
        <button class="nav-link ${state.view === "home" ? "active" : ""}" onclick="app.goPublicHome()">Home</button>
        <button class="nav-link ${state.view === "admin_quizzes" || state.view === "admin_editor" ? "active" : ""}" onclick="app.goAdminQuizzes()">Papers &amp; Upload</button>
        <button class="nav-link ${state.view === "admin_results" || state.view === "result" ? "active" : ""}" onclick="app.goAdminResults()">Results &amp; Rankings</button>
        <button class="nav-link ${state.view === "admin_students" ? "active" : ""}" onclick="app.goAdminStudents()">Candidates</button>
        <button class="nav-link ${state.view === "admin_volunteers" ? "active" : ""}" onclick="app.goAdminVolunteers()">Volunteers</button>
      `;
    } else if (state.user.role === "volunteer") {
      links.innerHTML = `
        <button class="nav-link ${state.view === "home" ? "active" : ""}" onclick="app.goPublicHome()">Home</button>
        <button class="nav-link ${state.view === "volunteer_papers" || state.view === "admin_editor" ? "active" : ""}" onclick="app.goVolunteerPapers()">My Papers</button>
      `;
    } else {
      links.innerHTML = `
        <button class="nav-link ${state.view === "home" ? "active" : ""}" onclick="app.goPublicHome()">Home</button>
        <button class="nav-link ${state.view === "student_quizzes" ? "active" : ""}" onclick="app.goStudentQuizzes()">My Quizzes</button>
        <button class="nav-link ${state.view === "student_history" || state.view === "result" ? "active" : ""}" onclick="app.goStudentHistory()">Past Results</button>
      `;
    }

    userBox.innerHTML = `
      <div class="user-chip">
        <span class="role-pill ${state.user.role}">${esc(state.user.role)}</span>
        <span>${esc(state.user.name)}</span>
      </div>
      <button class="btn btn-outline btn-sm" style="background:transparent;color:#e2e8f0;border-color:#475569" onclick="app.openChangePasswordModal()">Password</button>
      <button class="btn btn-outline btn-sm" style="background:transparent;color:#e2e8f0;border-color:#475569" onclick="app.logout()">Sign Out</button>
    `;
  }

  function renderHomeView() {
    const pub = state.publicData || { quizzes: [], stats: {} };
    const quizzes = pub.quizzes || [];
    const stats = pub.stats || { total_quizzes: 0, total_questions: 0, total_students: 0, total_submissions: 0 };
    const live = quizzes.filter((q) => q.status === "live");
    const upcoming = quizzes.filter((q) => q.status === "upcoming");

    const heroActions = !state.user
      ? `
        <button class="btn btn-primary" style="padding:12px 22px;font-size:15px" onclick="app.openAuth('register')">Create Free Student Account</button>
        <button class="btn btn-outline" style="background:rgba(255,255,255,0.1);color:#fff;border-color:rgba(255,255,255,0.3);padding:12px 20px;font-size:15px" onclick="app.openAuth('login')">Sign In</button>
        <button class="btn btn-ghost" style="color:#cbd5e1" onclick="document.getElementById('front-tests-section').scrollIntoView({behavior:'smooth'})">Browse Schedule ↓</button>
      `
      : state.user.role === "volunteer"
      ? `
        <button class="btn btn-primary" style="padding:12px 22px;font-size:15px" onclick="app.goVolunteerPapers()">Open My Question Papers</button>
      `
      : state.user.role === "admin"
      ? `
        <button class="btn btn-primary" style="padding:12px 22px;font-size:15px" onclick="app.goAdminQuizzes()">Open Paper Builder &amp; Upload</button>
        <button class="btn btn-outline" style="background:rgba(255,255,255,0.1);color:#fff;border-color:rgba(255,255,255,0.3);padding:12px 20px;font-size:15px" onclick="app.goAdminResults()">View Candidate Rankings</button>
      `
      : `
        <button class="btn btn-primary" style="padding:12px 22px;font-size:15px" onclick="app.goStudentQuizzes()">Go to My Quizzes (${live.length} Live)</button>
        <button class="btn btn-outline" style="background:rgba(255,255,255,0.1);color:#fff;border-color:rgba(255,255,255,0.3);padding:12px 20px;font-size:15px" onclick="app.goStudentHistory()">View Past Results</button>
      `;

    return `
      <section class="front-hero">
        <div class="front-hero-inner">
          <div>
            <div class="hero-pill">NTA / JEE Main &amp; Advanced · Real CBT Test Series</div>
            <h1>Crack JEE With Authentic CBT Papers &amp; Per-Question Time Analytics</h1>
            <p>Solve admin-uploaded JEE question papers featuring Single Correct, Multiple Correct, and Numerical Value questions. Track exact seconds spent per question, see your rank among candidates, and download official scorecards.</p>
            <div class="hero-ctas">${heroActions}</div>
            <div class="hero-stats-row">
              <div class="hero-stat"><strong>${stats.total_quizzes || quizzes.length}</strong><span>Published Papers</span></div>
              <div class="hero-stat"><strong>${stats.total_questions || 0}+</strong><span>Curated JEE Questions</span></div>
              <div class="hero-stat"><strong>${stats.total_students || 0}</strong><span>Registered Candidates</span></div>
              <div class="hero-stat"><strong>${stats.total_submissions || 0}</strong><span>Ranked Attempts</span></div>
            </div>
          </div>

          <div class="hero-preview-card">
            <div class="preview-topbar">
              <span><strong>Live CBT Preview</strong> · Physics Q2</span>
              <span class="badge badge-green tabular">Time: 00:42 · +4 / -2</span>
            </div>
            <div class="preview-q-box">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
                <span class="badge badge-purple">Multiple Correct MCQ</span>
                <span style="font-size:12px;color:var(--text-light)">Rank #1 Leaderboard Ready</span>
              </div>
              <div style="font-size:13.5px;font-weight:600;margin-bottom:10px">A parallel plate capacitor is charged and disconnected from the battery. A dielectric slab (K &gt; 1) is inserted. Which statements are CORRECT?</div>
              <div class="preview-opt active"><span class="badge badge-blue">A</span> Charge on the plates remains unchanged.</div>
              <div class="preview-opt active"><span class="badge badge-blue">B</span> Potential difference decreases to V₀/K.</div>
              <div class="preview-opt"><span class="badge badge-gray">C</span> Stored energy increases by factor K.</div>
              <div class="preview-opt active"><span class="badge badge-blue">D</span> Electric field decreases by factor K.</div>
            </div>
          </div>
        </div>
      </section>

      <section id="front-tests-section" class="front-section">
        <div class="section-header">
          <div>
            <h2 class="section-title" style="font-size:24px">Live &amp; Upcoming JEE Question Papers</h2>
            <p class="section-sub">Browse active papers and scheduled exam timings uploaded by the Admin. ${!state.user ? "Create a free account or sign in to attempt any live paper." : ""}</p>
          </div>
          ${!state.user ? `<button class="btn btn-primary" onclick="app.openAuth('register')">Register to Attempt Tests</button>` : ""}
        </div>

        ${live.length > 0 ? `
          <h3 style="font-size:16px;margin:0 0 12px;color:var(--green)">● Live Right Now (${live.length})</h3>
          <div class="grid-2" style="margin-bottom:32px">
            ${live.map((q) => `
              <div class="quiz-card">
                <div>
                  <div class="quiz-card-top">
                    <span class="badge badge-green">LIVE NOW</span>
                    <span class="badge badge-blue">${esc(q.exam_type)}</span>
                  </div>
                  <h3 class="quiz-title">${esc(q.title)}</h3>
                  <p class="quiz-desc">${esc(q.description)}</p>
                </div>
                <div class="quiz-meta">
                  <span><strong>${q.question_count}</strong> Questions</span>
                  <span><strong>${q.total_marks}</strong> Marks</span>
                  <span><strong>${q.duration_minutes} mins</strong></span>
                  <span><strong>${q.submission_count}</strong> Attempts</span>
                </div>
                <div class="quiz-actions">
                  <span style="font-size:12px;color:var(--text-light)">Window closes ${fmtDateTime(q.end_time)}</span>
                  ${state.user?.role === "volunteer"
                    ? ""
                    : state.user?.role === "admin"
                    ? `<button class="btn btn-outline btn-sm" onclick="app.goAdminResults(${q.id})">View Rankings</button>`
                    : state.user
                    ? `<button class="btn btn-primary btn-sm" onclick="app.startQuiz(${q.id})">Start Test Now</button>`
                    : `<button class="btn btn-primary btn-sm" onclick="app.openAuth('register', ${q.id})">Sign Up &amp; Attempt</button>`}
                </div>
              </div>
            `).join("")}
          </div>
        ` : ""}

        <h3 style="font-size:16px;margin:0 0 12px;color:var(--primary)">Upcoming Scheduled Quizzes &amp; Timings (${upcoming.length})</h3>
        ${upcoming.length === 0 ? `<div class="card" style="color:var(--text-muted)">No upcoming quizzes scheduled right now.</div>` : `
          <div class="card table-wrap" style="padding:0">
            <table>
              <thead>
                <tr>
                  <th>Paper Title</th>
                  <th>Pattern</th>
                  <th>Questions / Marks</th>
                  <th>Duration</th>
                  <th>Start Timing</th>
                  <th>End Timing</th>
                  <th>Countdown</th>
                </tr>
              </thead>
              <tbody>
                ${upcoming.map((q) => `
                  <tr>
                    <td>
                      <strong>${esc(q.title)}</strong>
                      <div style="font-size:12px;color:var(--text-light)">${esc(q.description)}</div>
                    </td>
                    <td><span class="badge badge-blue">${esc(q.exam_type)}</span></td>
                    <td>${q.question_count} Qs · ${q.total_marks} Marks</td>
                    <td>${q.duration_minutes} mins</td>
                    <td><strong>${fmtDateTime(q.start_time)}</strong></td>
                    <td>${fmtDateTime(q.end_time)}</td>
                    <td><span class="badge badge-amber tabular" data-countdown-start="${esc(q.start_time)}">Scheduled</span></td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        `}
      </section>

      <section id="front-pattern-section" class="front-section-alt">
        <div class="front-section">
          <div class="front-heading">
            <h2>Built for Authentic JEE Preparation</h2>
            <p>Everything students and exam controllers need—from creating multi-format question papers to deep post-exam performance insights.</p>
          </div>
          <div class="grid-3" style="margin-bottom:28px">
            <div class="card">
              <span class="badge badge-blue" style="margin-bottom:10px">Type 1</span>
              <h3 style="margin:0 0 8px;font-size:17px">Single Correct MCQs</h3>
              <p style="margin:0;color:var(--text-muted);font-size:14px">Classic 4-option JEE Main format with configurable +4 / -1 marking, instant option switching, and clear-response controls.</p>
            </div>
            <div class="card">
              <span class="badge badge-purple" style="margin-bottom:10px">Type 2</span>
              <h3 style="margin:0 0 8px;font-size:17px">Multiple Correct MCQs</h3>
              <p style="margin:0;color:var(--text-muted);font-size:14px">JEE Advanced multi-select questions supporting partial marking (+1 or +2 per correct choice when no wrong option is picked).</p>
            </div>
            <div class="card">
              <span class="badge badge-green" style="margin-bottom:10px">Type 3</span>
              <h3 style="margin:0 0 8px;font-size:17px">Numerical Value &amp; Numpad</h3>
              <p style="margin:0;color:var(--text-muted);font-size:14px">Integer &amp; decimal numerical questions with an on-screen JEE virtual numpad and configurable ± tolerance checking.</p>
            </div>
          </div>

          <div class="grid-4">
            <div class="step-card">
              <div class="step-num">1</div>
              <h4 style="margin:0 0 6px">Create Your Account</h4>
              <p style="margin:0;font-size:13.5px;color:var(--text-muted)">Register in seconds with your target JEE year to unlock live papers and save your test history.</p>
            </div>
            <div class="step-card">
              <div class="step-num">2</div>
              <h4 style="margin:0 0 6px">Attempt in CBT Mode</h4>
              <p style="margin:0;font-size:13.5px;color:var(--text-muted)">Use the NTA-style Question Palette, mark questions for review, and beat the live countdown clock.</p>
            </div>
            <div class="step-card">
              <div class="step-num">3</div>
              <h4 style="margin:0 0 6px">Per-Question Time Chart</h4>
              <p style="margin:0;font-size:13.5px;color:var(--text-muted)">See exact seconds spent on every question alongside correct, partial, wrong, and unattempted outcomes.</p>
            </div>
            <div class="step-card">
              <div class="step-num">4</div>
              <h4 style="margin:0 0 6px">Rank &amp; Download</h4>
              <p style="margin:0;font-size:13.5px;color:var(--text-muted)">Check your rank against other candidates and download your official scorecard in HTML, CSV, or PDF.</p>
            </div>
          </div>
        </div>
      </section>

      <footer class="site-footer">
        <div class="footer-inner">
          <div>
            <strong style="color:#fff">JEE CBT Portal</strong> · Physics, Chemistry &amp; Mathematics Online Examination Platform
            <div style="font-size:12px;margin-top:4px">NTA-Pattern Single Correct, Multiple Correct &amp; Numerical Value Testing</div>
          </div>
          <div class="footer-links">
            <button onclick="app.goPublicHome()">Home</button>
            <button onclick="app.goPublicHome('front-tests-section')">Schedule</button>
            ${!state.user ? `
              <button onclick="app.openAuth('login')">Student Login</button>
              <button onclick="app.openAuth('register')">Register</button>
              <button onclick="app.openAuth('login')">Admin Portal</button>
            ` : `
              <button onclick="app.goHome()">Dashboard</button>
              <button onclick="app.logout()">Sign Out</button>
            `}
          </div>
        </div>
      </footer>
    `;
  }

  function renderAuthView() {
    const isLogin = state.authTab === "login";
    const pendingQuiz = state.pendingQuizId
      ? (state.publicData?.quizzes || []).find((q) => q.id === state.pendingQuizId)
      : null;

    return `
      <div class="auth-wrapper">
        <div class="auth-grid">
          <div class="hero-pane">
            <button type="button" class="btn btn-outline btn-sm" style="background:rgba(255,255,255,0.1);color:#fff;border-color:rgba(255,255,255,0.28);margin-bottom:18px" onclick="app.goPublicHome()">← Back to Homepage</button>
            <div class="hero-pill">NTA / JEE CBT Simulation Platform</div>
            <h1>${pendingQuiz ? `Sign in to start "${esc(pendingQuiz.title)}"` : "Master JEE Main &amp; Advanced with Real-Time Time Analytics"}</h1>
            <p>Create your student account to attempt admin-uploaded question papers, track exact time spent per question, review detailed solutions, compare your rank, and download official scorecards.</p>
            <div class="feature-list">
              <div class="feature-item">
                <strong>All 3 JEE Question Types</strong>
                <span>Single Correct, Multiple Correct (with partial marking), and Numerical Value with virtual numpad.</span>
              </div>
              <div class="feature-item">
                <strong>Per-Question Time Insights</strong>
                <span>Exact seconds spent on every question paired with correct/wrong breakdown.</span>
              </div>
              <div class="feature-item">
                <strong>Upcoming Schedule &amp; History</strong>
                <span>View upcoming test timings with live countdowns and revisit or download past results.</span>
              </div>
              <div class="feature-item">
                <strong>Admin Paper Builder &amp; Ranks</strong>
                <span>Upload papers via JSON/CSV or build interactively, and view full candidate leaderboards.</span>
              </div>
            </div>
          </div>

          <div class="auth-card">
            ${pendingQuiz ? `<div class="badge badge-amber" style="margin-bottom:12px;width:100%;justify-content:center;padding:7px 10px">Account required to attempt: ${esc(pendingQuiz.title)}</div>` : ""}
            <div class="auth-tabs">
              <button class="auth-tab ${isLogin ? "active" : ""}" onclick="app.switchAuthTab('login')">Sign In</button>
              <button class="auth-tab ${!isLogin ? "active" : ""}" onclick="app.switchAuthTab('register')">Create Account</button>
            </div>

            ${isLogin ? `
              <form onsubmit="app.handleLogin(event)">
                <div class="form-group">
                  <label>Email Address</label>
                  <input id="login-email" type="email" required placeholder="you@example.com">
                </div>
                <div class="form-group">
                  <label>Password</label>
                  <input id="login-password" type="password" required placeholder="••••••••">
                </div>
                <button type="submit" class="btn btn-primary" style="width:100%;padding:11px">Sign In to Portal</button>
              </form>
            ` : `
              <form onsubmit="app.handleRegister(event)">
                <div class="form-group">
                  <label>Full Name</label>
                  <input id="reg-name" required placeholder="e.g. Ananya Iyer">
                </div>
                <div class="form-group">
                  <label>Email Address</label>
                  <input id="reg-email" type="email" required placeholder="ananya@student.in">
                </div>
                <div class="form-group">
                  <label>Password (min 8 chars, 1 uppercase, 1 digit)</label>
                  <input id="reg-password" type="password" minlength="8" required placeholder="Min 8 chars, e.g. Secret@1">
                </div>
                <div class="grid-2">
                  <div class="form-group">
                    <label>Target Exam</label>
                    <select id="reg-target">
                      <option>JEE Main &amp; Advanced 2027</option>
                      <option>JEE Main 2026</option>
                      <option>JEE Advanced 2026</option>
                    </select>
                  </div>
                  <div class="form-group">
                    <label>Roll No. (Optional)</label>
                    <input id="reg-roll" placeholder="Auto-generated if blank">
                  </div>
                </div>
                <button type="submit" class="btn btn-primary" style="width:100%;padding:11px">Create Student Account</button>
              </form>
            `}

            ${(location.hostname === "127.0.0.1" || location.hostname === "localhost") ? `
              <div class="demo-box">
                <div class="demo-box-title">Local Student Demo Accounts</div>
                <div class="demo-btns">
                  <button type="button" class="btn btn-outline btn-sm" onclick="app.fillDemo('aarav@student.in', 'Student@123')">Student (Aarav)</button>
                  <button type="button" class="btn btn-outline btn-sm" onclick="app.fillDemo('priya@student.in', 'Student@123')">Student (Priya)</button>
                </div>
              </div>
            ` : ""}
          </div>
        </div>
      </div>
    `;
  }

  function renderStudentQuizzes() {
    const live = state.quizzes.filter((q) => q.status === "live");
    const upcoming = state.quizzes.filter((q) => q.status === "upcoming");
    const ended = state.quizzes.filter((q) => q.status === "ended");
    const completedCount = state.quizzes.filter((q) => q.my_attempt?.status === "submitted").length;

    return `
      <div class="container">
        <div class="section-header">
          <div>
            <h1 class="section-title">Welcome, ${esc(state.user.name)}</h1>
            <p class="section-sub">Roll No: <strong>${esc(state.user.roll_number || "N/A")}</strong> · Target: ${esc(state.user.target_exam)}</p>
          </div>
          <button class="btn btn-outline" onclick="app.goStudentHistory()">View Past Results (${completedCount})</button>
        </div>

        <div class="grid-3" style="margin-bottom:24px">
          <div class="kpi-card">
            <div class="kpi-label">Live Question Papers</div>
            <div class="kpi-value" style="color:var(--green)">${live.length}</div>
            <div class="kpi-sub">Open for immediate attempt</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Upcoming Scheduled Quizzes</div>
            <div class="kpi-value" style="color:var(--primary)">${upcoming.length}</div>
            <div class="kpi-sub">Check start &amp; end timings below</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label">Quizzes Completed</div>
            <div class="kpi-value">${completedCount}</div>
            <div class="kpi-sub">Results &amp; rankings ready to download</div>
          </div>
        </div>

        <div class="section-header">
          <div>
            <h2 class="section-title" style="font-size:18px">Live Question Papers (Active Now)</h2>
            <p class="section-sub">Select a live paper to launch the distraction-free JEE CBT exam interface.</p>
          </div>
        </div>
        ${live.length === 0 ? `<div class="card" style="margin-bottom:28px;color:var(--text-muted)">No live quizzes active right now. Check the upcoming schedule below.</div>` : `
          <div class="grid-2" style="margin-bottom:28px">
            ${live.map((q) => {
              const att = q.my_attempt;
              let actionHtml = `<button class="btn btn-primary" onclick="app.startQuiz(${q.id})">Start Test Now</button>`;
              if (att && att.status === "in_progress") {
                actionHtml = `<button class="btn btn-purple" onclick="app.startQuiz(${q.id})">Resume Attempt</button>`;
              } else if (att && att.status === "submitted") {
                actionHtml = att.result_available
                  ? `
                  <div style="display:flex;gap:8px;align-items:center">
                    <span class="badge badge-green">Score: ${att.score}/${att.max_score} · Rank #${att.rank}</span>
                    <button class="btn btn-outline btn-sm" onclick="app.openResult(${att.id}, 'student_quizzes')">View Result</button>
                  </div>
                `
                  : `
                  <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                    <span class="badge badge-amber">Submitted ✓</span>
                    <span style="font-size:12px;color:var(--text-light)">Result unlocks ${fmtDateTime(q.end_time)}</span>
                  </div>
                `;
              }
              return `
                <div class="quiz-card">
                  <div>
                    <div class="quiz-card-top">
                      <span class="badge badge-green">LIVE NOW</span>
                      <span class="badge badge-blue">${esc(q.exam_type)}</span>
                    </div>
                    <h3 class="quiz-title">${esc(q.title)}</h3>
                    <p class="quiz-desc">${esc(q.description)}</p>
                  </div>
                  <div class="quiz-meta">
                    <span><strong>${q.question_count}</strong> Questions</span>
                    <span><strong>${q.total_marks}</strong> Marks</span>
                    <span><strong>${q.duration_minutes} mins</strong> Duration</span>
                    <span>Ends: <strong>${fmtDateTime(q.end_time)}</strong></span>
                  </div>
                  <div class="quiz-actions">
                    <span style="font-size:12px;color:var(--text-light)">${q.partial_marking ? "Partial marking enabled" : "Standard marking"}</span>
                    ${actionHtml}
                  </div>
                </div>
              `;
            }).join("")}
          </div>
        `}

        <div class="section-header">
          <div>
            <h2 class="section-title" style="font-size:18px">Upcoming Quizzes &amp; Schedule</h2>
            <p class="section-sub">Upcoming papers uploaded by Admin with exact start and end timings.</p>
          </div>
        </div>
        ${upcoming.length === 0 ? `<div class="card" style="margin-bottom:28px;color:var(--text-muted)">No upcoming quizzes scheduled at the moment.</div>` : `
          <div class="card table-wrap" style="margin-bottom:28px;padding:0">
            <table>
              <thead>
                <tr>
                  <th>Quiz Title</th>
                  <th>Pattern</th>
                  <th>Questions / Marks</th>
                  <th>Duration</th>
                  <th>Start Timing</th>
                  <th>End Timing</th>
                  <th>Countdown</th>
                </tr>
              </thead>
              <tbody>
                ${upcoming.map((q) => `
                  <tr>
                    <td>
                      <strong>${esc(q.title)}</strong>
                      <div style="font-size:12px;color:var(--text-light)">${esc(q.description)}</div>
                    </td>
                    <td><span class="badge badge-blue">${esc(q.exam_type)}</span></td>
                    <td>${q.question_count} Qs · ${q.total_marks} Marks</td>
                    <td>${q.duration_minutes} mins</td>
                    <td><strong>${fmtDateTime(q.start_time)}</strong></td>
                    <td>${fmtDateTime(q.end_time)}</td>
                    <td><span class="badge badge-amber tabular" data-countdown-start="${esc(q.start_time)}">Scheduled</span></td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        `}

        ${ended.length > 0 ? `
          <div class="section-header">
            <h2 class="section-title" style="font-size:18px">Closed / Past Window Quizzes</h2>
          </div>
          <div class="grid-2">
            ${ended.map((q) => `
              <div class="quiz-card" style="opacity:0.85">
                <div>
                  <div class="quiz-card-top">
                    <span class="badge badge-gray">WINDOW CLOSED</span>
                    <span class="badge badge-blue">${esc(q.exam_type)}</span>
                  </div>
                  <h3 class="quiz-title">${esc(q.title)}</h3>
                </div>
                <div class="quiz-actions">
                  <span style="font-size:12px;color:var(--text-light)">Ended ${fmtDateTime(q.end_time)}</span>
                  ${q.my_attempt?.status === "submitted"
                    ? `<button class="btn btn-outline btn-sm" onclick="app.openResult(${q.my_attempt.id}, 'student_quizzes')">View My Result</button>`
                    : `<span class="badge badge-gray">Not Attempted</span>`}
                </div>
              </div>
            `).join("")}
          </div>
        ` : ""}
      </div>
    `;
  }

  function renderStudentHistory() {
    const items = state.pastAttempts;
    return `
      <div class="container">
        <div class="section-header">
          <div>
            <h1 class="section-title">My Previous Quiz Results</h1>
            <p class="section-sub">Review your past scores, ranks, per-question time analytics, or download official scorecards.</p>
          </div>
          <button class="btn btn-primary" onclick="app.goStudentQuizzes()">Take Another Quiz</button>
        </div>

        ${items.length === 0 ? `
          <div class="card" style="text-align:center;padding:48px">
            <h3 style="margin-top:0">No Completed Quizzes Yet</h3>
            <p style="color:var(--text-muted)">Attempt a live JEE question paper to view your score, per-question time breakdown, and rank.</p>
            <button class="btn btn-primary" onclick="app.goStudentQuizzes()">Browse Live Quizzes</button>
          </div>
        ` : `
          <div class="card table-wrap" style="padding:0">
            <table>
              <thead>
                <tr>
                  <th>Question Paper</th>
                  <th>Submitted On</th>
                  <th>Score</th>
                  <th>Rank</th>
                  <th>Accuracy</th>
                  <th>Total Time</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                ${items.map((a) => a.result_available === false ? `
                  <tr>
                    <td>
                      <strong>${esc(a.quiz_title)}</strong>
                      <div style="font-size:12px;color:var(--text-light)">${esc(a.exam_type)}</div>
                    </td>
                    <td>${fmtDateTime(a.submitted_at)}</td>
                    <td colspan="5">
                      <span class="badge badge-amber">Result locked</span>
                      <span style="font-size:12.5px;color:var(--text-muted);margin-left:6px">Scores, rank and solutions are released after the quiz window ends on ${fmtDateTime(a.results_at)}.</span>
                    </td>
                  </tr>
                ` : `
                  <tr>
                    <td>
                      <strong>${esc(a.quiz_title)}</strong>
                      <div style="font-size:12px;color:var(--text-light)">${esc(a.exam_type)}</div>
                    </td>
                    <td>${fmtDateTime(a.submitted_at)}</td>
                    <td class="tabular"><strong>${a.score}</strong> / ${a.max_score} (${a.percentage}%)</td>
                    <td><span class="badge badge-purple tabular">#${a.rank} of ${a.total_candidates}</span></td>
                    <td class="tabular">${a.accuracy}%</td>
                    <td class="tabular">${fmtDuration(a.total_time_seconds)}</td>
                    <td>
                      <div style="display:flex;gap:6px;flex-wrap:wrap">
                        <button class="btn btn-primary btn-sm" onclick="app.openResult(${a.id}, 'student_history')">Analysis</button>
                        <a class="btn btn-outline btn-sm" href="/api/attempts/${a.id}/download?format=html">HTML</a>
                        <a class="btn btn-outline btn-sm" href="/api/attempts/${a.id}/download?format=csv">CSV</a>
                      </div>
                    </td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        `}
      </div>
    `;
  }

  function renderCbtRunner() {
    const cbt = state.cbt;
    const questions = cbt.questions;
    const q = questions[cbt.currentIdx];
    const subjects = ["All", ...Array.from(new Set(questions.map((item) => item.subject)))];
    const liveQTime = q.time_spent_seconds + Math.floor((Date.now() - cbt.qEnteredAtMs) / 1000);

    const counts = { answered: 0, not_answered: 0, marked: 0, answered_marked: 0, not_visited: 0 };
    questions.forEach((item) => { counts[item.review_status] = (counts[item.review_status] || 0) + 1; });

    const visibleQuestions = cbt.subjectFilter === "All"
      ? questions.map((item, idx) => ({ item, idx }))
      : questions.map((item, idx) => ({ item, idx })).filter((x) => x.item.subject === cbt.subjectFilter);

    let answerHtml = "";
    if (q.question_type === "single") {
      answerHtml = `
        <div class="option-list">
          ${q.options.map((opt) => {
            const selected = q.answer === opt.id;
            return `
              <button type="button" class="option-card ${selected ? "selected" : ""}" onclick="app.pickSingleOption('${esc(opt.id)}')">
                <span class="option-key">${esc(opt.id)}</span>
                <span class="option-text">${esc(opt.text)}</span>
              </button>
            `;
          }).join("")}
        </div>
      `;
    } else if (q.question_type === "multiple") {
      const picked = Array.isArray(q.answer) ? q.answer : [];
      answerHtml = `
        <p style="font-size:13px;color:var(--accent);margin-top:0;font-weight:600">Select one or more correct options${cbt.quiz.partial_marking ? " (Partial marking enabled)" : ""}.</p>
        <div class="option-list">
          ${q.options.map((opt) => {
            const selected = picked.includes(opt.id);
            return `
              <button type="button" class="option-card ${selected ? "selected" : ""}" onclick="app.toggleMultipleOption('${esc(opt.id)}')">
                <span class="option-key">${selected ? "✓" : esc(opt.id)}</span>
                <span class="option-text"><strong>${esc(opt.id)}.</strong> ${esc(opt.text)}</span>
              </button>
            `;
          }).join("")}
        </div>
      `;
    } else {
      const val = q.answer === null || q.answer === undefined ? "" : String(q.answer);
      answerHtml = `
        <div class="numerical-box">
          <label>Enter Numerical Value (Integer or Decimal)</label>
          <input id="cbt-numerical-input" class="numerical-input tabular" type="text" inputmode="decimal"
                 value="${esc(val)}" placeholder="Type answer..."
                 oninput="app.setNumericalAnswer(this.value); app.updatePaletteOnly();">
          <div class="numpad-grid">
            ${["7","8","9","4","5","6","1","2","3","-","0","."].map((k) => `
              <button type="button" class="numpad-btn" onclick="app.numpadPress('${k}')">${k}</button>
            `).join("")}
            <button type="button" class="numpad-btn" style="grid-column:span 2" onclick="app.numpadPress('BACK')">Backspace</button>
            <button type="button" class="numpad-btn" onclick="app.numpadPress('CLEAR')">Clear</button>
          </div>
        </div>
      `;
    }

    return `
      <div class="cbt-shell">
        <header class="cbt-header">
          <div class="cbt-title-block">
            <h2>${esc(cbt.quiz.title)}</h2>
            <span>Candidate: ${esc(state.user.name)} (${esc(state.user.roll_number || "Student")})</span>
          </div>
          <div class="cbt-timer-box">
            <div>
              <div style="font-size:11px;color:#94a3b8;text-align:right">TIME LEFT</div>
              <div id="cbt-timer-pill" class="timer-pill tabular ${cbt.remainingSeconds <= 60 ? "danger" : cbt.remainingSeconds <= 300 ? "warn" : ""}">${fmtClock(cbt.remainingSeconds)}</div>
            </div>
            <button class="btn btn-success" onclick="app.confirmSubmitModal()">Submit Test</button>
          </div>
        </header>

        <div class="cbt-body">
          <section class="cbt-question-pane">
            <div class="subject-tabs">
              ${subjects.map((s) => `
                <button class="subject-tab ${cbt.subjectFilter === s ? "active" : ""}" onclick="app.setSubjectFilter('${esc(s)}')">${esc(s)}</button>
              `).join("")}
            </div>

            <div class="q-topbar">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <strong style="font-size:15px">Question ${q.question_order} of ${questions.length}</strong>
                <span class="badge badge-blue">${esc(q.subject)}</span>
                <span class="badge badge-purple">${qTypeLabel(q.question_type)}</span>
              </div>
              <div style="display:flex;align-items:center;gap:12px;font-size:13px">
                <span class="badge badge-green">+${q.marks} / -${q.negative_marks}</span>
                <span style="color:var(--text-muted)">Q Time: <strong id="cbt-q-time" class="tabular">${fmtClock(liveQTime)}</strong></span>
              </div>
            </div>

            <div class="q-content">
              <div class="q-prompt">${esc(q.prompt)}</div>
              ${q.image_url ? `<div class="q-diagram-wrap"><img src="${esc(q.image_url)}" alt="Question Diagram" class="q-diagram-img"></div>` : ""}
              ${answerHtml}
            </div>

            <div class="cbt-footer">
              <div style="display:flex;gap:8px;flex-wrap:wrap">
                <button class="btn btn-outline" ${cbt.currentIdx === 0 ? "disabled" : ""} onclick="app.selectQuestion(${cbt.currentIdx - 1})">← Previous</button>
                <button class="btn btn-outline" onclick="app.clearResponse()">Clear Response</button>
                <button class="btn btn-purple" onclick="app.markForReviewAndNext()">Mark for Review &amp; Next</button>
              </div>
              <button class="btn btn-primary" onclick="app.saveAndNext()">Save &amp; Next →</button>
            </div>
          </section>

          <aside class="cbt-sidebar">
            <div style="font-weight:700;font-size:14px">Question Status Legend</div>
            <div class="legend-grid">
              <div class="legend-item"><span class="pal-dot pal-answered">${counts.answered}</span> Answered</div>
              <div class="legend-item"><span class="pal-dot pal-not_answered">${counts.not_answered}</span> Not Answered</div>
              <div class="legend-item"><span class="pal-dot pal-not_visited">${counts.not_visited}</span> Not Visited</div>
              <div class="legend-item"><span class="pal-dot pal-marked">${counts.marked}</span> Marked</div>
              <div class="legend-item" style="grid-column:span 2"><span class="pal-dot pal-answered_marked">${counts.answered_marked}</span> Answered &amp; Marked for Review</div>
            </div>

            <div style="border-top:1px solid var(--border);padding-top:12px">
              <div style="font-weight:700;font-size:13.5px;margin-bottom:10px">Question Palette (${esc(cbt.subjectFilter)})</div>
              <div class="palette-grid">
                ${visibleQuestions.map(({ item, idx }) => `
                  <button id="pal-btn-${item.id}" class="pal-btn pal-${item.review_status} ${idx === cbt.currentIdx ? "current" : ""}" onclick="app.selectQuestion(${idx})">${item.question_order}</button>
                `).join("")}
              </div>
            </div>

            <button class="btn btn-success" style="width:100%;margin-top:6px" onclick="app.confirmSubmitModal()">Submit Question Paper</button>
          </aside>
        </div>
      </div>
    `;
  }

  function setResultFilter(f) {
    state.resultFilter = f;
    render();
  }

  function renderResultView() {
    const res = state.activeResult;
    if (!res) return "";
    const att = res.attempt;
    const stu = res.student;
    const qz = res.quiz;
    const subjects = res.subject_breakdown || [];
    const questions = res.questions || [];
    const leaderboard = res.leaderboard || [];
    const maxQTime = Math.max(10, ...questions.map((q) => q.time_spent_seconds || 0));

    const filteredQs = state.resultFilter === "all"
      ? questions
      : questions.filter((q) => q.outcome === state.resultFilter);

    const backAction = state.user.role === "admin"
      ? `app.goAdminResults(${qz.id})`
      : (state.resultBackView === "student_quizzes" ? "app.goStudentQuizzes()" : "app.goStudentHistory()");

    return `
      <div class="container">
        <div class="section-header no-print">
          <button class="btn btn-outline" onclick="${backAction}">← Back</button>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <a class="btn btn-primary" href="/api/attempts/${att.id}/download?format=html">Download Scorecard (HTML)</a>
            <a class="btn btn-outline" href="/api/attempts/${att.id}/download?format=csv">Download CSV</a>
            <button class="btn btn-outline" onclick="window.print()">Print / Save PDF</button>
          </div>
        </div>

        <div class="card" style="margin-bottom:20px">
          <div class="section-header" style="margin-bottom:14px">
            <div>
              <span class="badge badge-blue">${esc(qz.exam_type)}</span>
              <h1 class="section-title" style="margin-top:6px">${esc(qz.title)} — Scorecard</h1>
              <p class="section-sub">Candidate: <strong>${esc(stu.name)}</strong> (${esc(stu.email)}) · Roll No: ${esc(stu.roll_number || "N/A")} · Submitted: ${fmtDateTime(att.submitted_at)}</p>
            </div>
          </div>

          <div class="grid-5">
            <div class="kpi-card">
              <div class="kpi-label">Total Score</div>
              <div class="kpi-value tabular" style="color:var(--primary)">${att.score} <span style="font-size:15px;color:var(--text-light)">/ ${att.max_score}</span></div>
              <div class="kpi-sub">${att.percentage}% of max marks</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label">Candidate Rank</div>
              <div class="kpi-value tabular" style="color:var(--purple)">#${att.rank || "—"} <span style="font-size:15px;color:var(--text-light)">/ ${att.total_candidates}</span></div>
              <div class="kpi-sub">${att.percentile ? `${att.percentile} Percentile` : ""}</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label">Accuracy</div>
              <div class="kpi-value tabular">${att.accuracy}%</div>
              <div class="kpi-sub">${att.correct_count} Correct · ${att.partial_count} Partial</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label">Wrong / Unattempted</div>
              <div class="kpi-value tabular" style="color:var(--red)">${att.wrong_count} <span style="font-size:15px;color:var(--text-light)">/ ${att.unattempted_count}</span></div>
              <div class="kpi-sub">Negative marks applied on wrong</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label">Total Time Taken</div>
              <div class="kpi-value tabular">${fmtDuration(att.total_time_seconds)}</div>
              <div class="kpi-sub">Allowed: ${qz.duration_minutes} mins</div>
            </div>
          </div>
        </div>

        <div class="grid-2" style="margin-bottom:20px">
          <div class="card">
            <h2 class="section-title" style="font-size:16px;margin-bottom:12px">Subject-Wise Breakdown</h2>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Subject</th><th>Score</th><th>Correct</th><th>Wrong</th><th>Time</th></tr></thead>
                <tbody>
                  ${subjects.map((s) => `
                    <tr>
                      <td><strong>${esc(s.subject)}</strong></td>
                      <td class="tabular"><strong>${s.score}</strong> / ${s.max_score}</td>
                      <td style="color:var(--green)">${s.correct}${s.partial ? ` (+${s.partial}p)` : ""}</td>
                      <td style="color:var(--red)">${s.wrong}</td>
                      <td class="tabular">${fmtDuration(s.time_seconds)}</td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <h2 class="section-title" style="font-size:16px;margin-bottom:12px">Candidate Leaderboard (Rankings)</h2>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Rank</th><th>Candidate</th><th>Score</th><th>Accuracy</th><th>Time</th></tr></thead>
                <tbody>
                  ${leaderboard.slice(0, 8).map((r) => `
                    <tr class="${r.attempt_id === att.id ? "highlight-row" : ""}">
                      <td class="tabular"><strong>#${r.rank}</strong></td>
                      <td>${esc(r.student_name)} ${r.attempt_id === att.id ? '<span class="badge badge-blue">You</span>' : ""}</td>
                      <td class="tabular"><strong>${r.score}</strong> / ${r.max_score}</td>
                      <td class="tabular">${r.accuracy}%</td>
                      <td class="tabular">${fmtDuration(r.total_time_seconds)}</td>
                    </tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div class="card" style="margin-bottom:20px">
          <h2 class="section-title" style="font-size:16px;margin-bottom:4px">Per-Question Time Spent Analysis</h2>
          <p class="section-sub" style="margin-bottom:14px">Spot which questions consumed the most time and whether they were correct (green), partial (amber), wrong (red), or unattempted (gray).</p>
          <div class="time-bars">
            ${questions.map((q) => {
              const pct = Math.min(100, Math.round(((q.time_spent_seconds || 0) / maxQTime) * 100));
              return `
                <div class="time-bar-row">
                  <div><strong>Q${q.question_order}</strong> <span style="font-size:11px;color:var(--text-light)">${esc(q.subject.slice(0, 4))}</span></div>
                  <div class="time-track"><div class="time-fill fill-${q.outcome}" style="width:${Math.max(4, pct)}%"></div></div>
                  <div class="tabular" style="text-align:right;font-weight:600">${fmtDuration(q.time_spent_seconds)}</div>
                  <div style="text-align:right"><span class="badge badge-${q.outcome === "correct" ? "green" : q.outcome === "wrong" ? "red" : q.outcome === "partial" ? "amber" : "gray"}">${q.marks_awarded >= 0 ? `+${q.marks_awarded}` : q.marks_awarded}</span></div>
                </div>
              `;
            }).join("")}
          </div>
        </div>

        <div class="section-header">
          <div>
            <h2 class="section-title" style="font-size:18px">Question-by-Question Review</h2>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap" class="no-print">
            ${["all", "correct", "wrong", "partial", "unattempted"].map((f) => `
              <button class="btn btn-sm ${state.resultFilter === f ? "btn-primary" : "btn-outline"}" onclick="app.setResultFilter('${f}')">${f.charAt(0).toUpperCase() + f.slice(1)}</button>
            `).join("")}
          </div>
        </div>

        ${filteredQs.map((q) => `
          <div class="review-card outcome-${q.outcome}">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px">
              <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                <strong>Q${q.question_order}.</strong>
                <span class="badge badge-blue">${esc(q.subject)}</span>
                <span class="badge badge-purple">${qTypeLabel(q.question_type)}</span>
                <span class="badge badge-${q.outcome === "correct" ? "green" : q.outcome === "wrong" ? "red" : q.outcome === "partial" ? "amber" : "gray"}">${q.outcome.toUpperCase()} (${q.marks_awarded >= 0 ? `+${q.marks_awarded}` : q.marks_awarded} marks)</span>
              </div>
              <span class="badge badge-gray tabular">Time Taken: ${fmtDuration(q.time_spent_seconds)}</span>
            </div>
            <div style="font-size:15px;margin-bottom:10px;white-space:pre-wrap">${esc(q.prompt)}</div>
            ${q.image_url ? `<div class="q-diagram-wrap"><img src="${esc(q.image_url)}" alt="Question Diagram" class="q-diagram-img"></div>` : ""}

            ${q.options && q.options.length ? `
              <div class="review-options">
                ${q.options.map((opt) => {
                  const corrList = Array.isArray(q.correct_answer) ? q.correct_answer : [q.correct_answer];
                  const studList = Array.isArray(q.student_answer) ? q.student_answer : (q.student_answer ? [q.student_answer] : []);
                  const isCorr = corrList.includes(opt.id);
                  const isPicked = studList.includes(opt.id);
                  let cls = "";
                  if (isCorr) cls = "is-correct";
                  else if (isPicked) cls = "is-wrong-pick";
                  return `<div class="rev-opt ${cls}"><strong>${esc(opt.id)}.</strong> ${esc(opt.text)} ${isCorr ? "✓" : isPicked ? "✗" : ""}</div>`;
                }).join("")}
              </div>
            ` : ""}

            <div style="display:flex;gap:20px;flex-wrap:wrap;font-size:13.5px;margin-top:6px">
              <div><strong>Your Answer:</strong> ${esc(fmtAnswer(q.student_answer))}</div>
              <div><strong>Correct Answer:</strong> <span style="color:var(--green);font-weight:700">${esc(fmtAnswer(q.correct_answer))}</span>${q.question_type === "numerical" && q.tolerance > 0 ? ` (±${q.tolerance})` : ""}</div>
            </div>

            ${q.explanation ? `<div class="explanation-box"><strong>Solution:</strong> ${esc(q.explanation)}</div>` : ""}
          </div>
        `).join("")}
      </div>
    `;
  }

  /* ---------- Admin Views ---------- */
  function renderAdminQuizzes() {
    const ov = state.adminOverview;
    if (!ov) return "";
    const stats = ov.stats;
    const quizzes = ov.quizzes || [];

    return `
      <div class="container">
        <div class="section-header">
          <div>
            <h1 class="section-title">Admin Control Center — Question Papers</h1>
            <p class="section-sub">Create or upload JEE question papers, set upcoming quiz schedules, and monitor candidate rankings.</p>
          </div>
          <button class="btn btn-primary" onclick="app.openQuizModal()">+ Create New Question Paper</button>
        </div>

        ${stats.pending_review > 0 ? `
          <div class="card" style="border-left:4px solid var(--amber);margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
            <div><strong>${stats.pending_review} volunteer paper${stats.pending_review === 1 ? "" : "s"} awaiting your review.</strong>
            <span style="color:var(--text-muted)"> Check the questions, then publish each one into a quiz slot.</span></div>
          </div>` : ""}
        <div class="grid-4" style="margin-bottom:24px">
          <div class="kpi-card"><div class="kpi-label">Total Papers</div><div class="kpi-value">${stats.total_quizzes}</div></div>
          <div class="kpi-card"><div class="kpi-label">Total Questions</div><div class="kpi-value">${stats.total_questions}</div></div>
          <div class="kpi-card"><div class="kpi-label">Registered Students</div><div class="kpi-value">${stats.total_students}</div></div>
          <div class="kpi-card"><div class="kpi-label">Total Submissions</div><div class="kpi-value">${stats.total_submissions}</div></div>
        </div>

        <div class="card table-wrap" style="padding:0">
          <table>
            <thead>
              <tr>
                <th>Question Paper</th>
                <th>Schedule &amp; Timing</th>
                <th>Status</th>
                <th>Questions / Marks</th>
                <th>Submissions</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              ${quizzes.map((q) => `
                <tr>
                  <td>
                    <strong>${esc(q.title)}</strong>
                    <div style="font-size:12px;color:var(--text-light)">${esc(q.exam_type)} · ${q.duration_minutes} mins</div>
                    ${q.creator_role === "volunteer" ? `<div style="font-size:12px;color:var(--text-light)">Designed by <strong>${esc(q.creator_name)}</strong> (volunteer)</div>` : ""}
                  </td>
                  <td style="font-size:12.5px">
                    ${q.start_time
                      ? `<div>Start: <strong>${fmtDateTime(q.start_time)}</strong></div><div>End: ${fmtDateTime(q.end_time)}</div>`
                      : `<span style="color:var(--text-light)">No slot yet</span>`}
                  </td>
                  <td>
                    ${q.is_published
                      ? `<span class="badge badge-${q.status === "live" ? "green" : q.status === "upcoming" ? "amber" : "gray"}">${q.status.toUpperCase()}</span>`
                      : paperStatusBadge(q)}
                  </td>
                  <td>${q.question_count} Qs · ${q.total_marks} Marks</td>
                  <td><strong>${q.submission_count}</strong></td>
                  <td>
                    <div style="display:flex;gap:6px;flex-wrap:wrap">
                      ${!q.is_published ? `<button class="btn btn-primary btn-sm" onclick="app.openPublishModal(${q.id})">Publish to Slot</button>` : ""}
                      <button class="btn ${q.paper_status === "pending" ? "btn-outline" : "btn-primary"} btn-sm" onclick="app.openAdminQuizEditor(${q.id})">${q.paper_status === "pending" ? "Review Paper" : "Questions &amp; Upload"}</button>
                      <button class="btn btn-outline btn-sm" onclick="app.goAdminResults(${q.id})">Rankings (${q.submission_count})</button>
                      <button class="btn btn-outline btn-sm" onclick="app.editQuizById(${q.id})">Edit Timing</button>
                      <button class="btn btn-danger btn-sm" onclick="app.deleteQuiz(${q.id}, '${esc(q.title)}')">Delete</button>
                    </div>
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }

  function renderAdminQuizEditor() {
    const data = state.adminEditingQuiz;
    if (!data) return "";
    const qz = data.quiz;
    const questions = data.questions || [];
    const eq = state.adminEditingQuestion;
    const qtype = eq ? eq.question_type : "single";
    const isVol = state.user.role === "volunteer";
    const canEdit = qz.can_edit !== false;
    const btn = (cls, action, label) => `<button class="btn ${cls}" onclick="${action}">${label}</button>`;
    let editorActions = "";
    if (isVol) {
      if (canEdit) {
        editorActions += btn("btn-outline", `app.editQuizById(${qz.id})`, "Edit Paper Details");
        editorActions += btn("btn-primary", `app.submitForReview(${qz.id})`, "Submit for Admin Review");
      }
      if (qz.paper_status === "pending") editorActions += btn("btn-outline", `app.withdrawPaper(${qz.id})`, "Withdraw to Edit");
    } else {
      editorActions += btn("btn-outline", `app.editQuizById(${qz.id})`, "Edit Paper Timing");
      if (!qz.is_published) editorActions += btn("btn-primary", `app.openPublishModal(${qz.id})`, "Publish to Quiz Slot");
      if (qz.paper_status === "pending") editorActions += btn("btn-outline", `app.openReturnModal(${qz.id})`, "Return to Volunteer");
      editorActions += btn(qz.is_published ? "btn-primary" : "btn-outline", `app.goAdminResults(${qz.id})`, "View Candidate Rankings");
    }

    const getOptVal = (id) => {
      if (!eq || !eq.options) return "";
      const found = eq.options.find((o) => o.id === id);
      return found ? found.text : "";
    };

    return `
      <div class="container">
        <div class="section-header">
          <div>
            <button class="btn btn-outline btn-sm" style="margin-bottom:8px" onclick="${isVol ? "app.goVolunteerPapers()" : "app.goAdminQuizzes()"}">← ${isVol ? "My Papers" : "All Question Papers"}</button>
            <h1 class="section-title">${esc(qz.title)}</h1>
            <p class="section-sub">${paperStatusBadge(qz)} ${esc(qz.exam_type)} · ${qz.duration_minutes} mins · ${qz.start_time ? `Start: ${fmtDateTime(qz.start_time)} · End: ${fmtDateTime(qz.end_time)}` : "No quiz slot yet. The admin schedules it when publishing."}${qz.creator_name && !isVol ? ` · Designed by ${esc(qz.creator_name)}` : ""}</p>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            ${editorActions}
          </div>
        </div>

        ${qz.review_note && qz.paper_status === "draft" ? `
          <div class="card" style="border-left:4px solid var(--amber);margin-bottom:16px">
            <strong>Feedback from admin</strong>
            <div style="white-space:pre-wrap;margin-top:4px">${esc(qz.review_note)}</div>
          </div>` : ""}
        ${!canEdit ? `<div class="card" style="border-left:4px solid var(--primary);margin-bottom:16px">${esc(qz.edit_block_reason || "This paper is read-only.")}</div>` : ""}
        ${isVol && canEdit && qz.paper_status === "draft" ? `<div class="card" style="margin-bottom:16px;color:var(--text-muted)">Draft: only you and the admin can see this paper. When it is ready, click <strong>Submit for Admin Review</strong>.</div>` : ""}

        <div class="grid-2 ${canEdit ? "" : "hidden"}" style="margin-bottom:24px;align-items:start">
          <div class="card" id="q-builder-form" onpaste="app.handleQuestionImagePaste(event)">
            <h2 class="section-title" style="font-size:17px;margin-bottom:14px">${eq ? `Edit Question #${eq.question_order}` : "Add Question (Single / Multiple / Numerical)"}</h2>
            <form onsubmit="app.saveQuestionForm(event)">
              <div class="grid-2">
                <div class="form-group">
                  <label>Subject</label>
                  <select id="qb-subject">
                    ${["Physics", "Chemistry", "Mathematics"].map((s) => `<option ${eq && eq.subject === s ? "selected" : ""}>${s}</option>`).join("")}
                  </select>
                </div>
                <div class="form-group">
                  <label>Question Type</label>
                  <select id="qb-type" onchange="app.onQuestionTypeChange()">
                    <option value="single" ${qtype === "single" ? "selected" : ""}>Single Correct MCQ</option>
                    <option value="multiple" ${qtype === "multiple" ? "selected" : ""}>Multiple Correct MCQ</option>
                    <option value="numerical" ${qtype === "numerical" ? "selected" : ""}>Numerical Value</option>
                  </select>
                </div>
              </div>

              <div class="form-group">
                <label>Question Statement</label>
                <textarea id="qb-prompt" rows="3" required placeholder="Enter the JEE question text...">${esc(eq ? eq.prompt : "")}</textarea>
              </div>

              <div class="form-group">
                <label>Question Diagram / Picture (Optional)</label>
                <div class="diagram-upload-box">
                  <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:8px">
                    <input type="file" accept="image/png,image/jpeg,image/gif,image/webp,image/svg+xml" onchange="app.uploadQuestionImage(event)" style="border:none;background:transparent;padding:0;width:auto">
                    <span style="font-size:12px;color:var(--text-light)">or paste screenshot (Ctrl+V / Cmd+V) or image URL below</span>
                  </div>
                  <input id="qb-image-url" value="${esc(eq ? (eq.image_url || "") : "")}" placeholder="/uploads/... or https://..." oninput="app.updateDiagramPreview(this.value)">
                  <div id="qb-image-preview-wrap" class="${eq && eq.image_url ? "" : "hidden"}" style="margin-top:10px">
                    <img id="qb-image-preview" src="${esc(eq ? (eq.image_url || "") : "")}" alt="Diagram preview" class="q-diagram-img" style="max-height:200px;border:1px solid var(--border)">
                    <button type="button" class="btn btn-outline btn-sm" style="margin-top:6px" onclick="app.clearQuestionImage()">Remove Diagram</button>
                  </div>
                </div>
              </div>

              <div id="qb-options-wrap" class="${qtype === "numerical" ? "hidden" : ""}">
                <div class="grid-2">
                  ${["A", "B", "C", "D"].map((id) => `
                    <div class="form-group">
                      <label>Option ${id}</label>
                      <input id="qb-opt-${id}" value="${esc(getOptVal(id))}" placeholder="Option ${id} text">
                    </div>
                  `).join("")}
                </div>

                <div id="qb-single-key-wrap" class="form-group ${qtype === "single" ? "" : "hidden"}">
                  <label>Correct Option (Single)</label>
                  <select id="qb-single-key">
                    ${["A", "B", "C", "D"].map((id) => `<option ${eq && eq.correct_answer === id ? "selected" : ""}>${id}</option>`).join("")}
                  </select>
                </div>

                <div id="qb-multi-key-wrap" class="form-group ${qtype === "multiple" ? "" : "hidden"}">
                  <label>Correct Options (Select all that apply)</label>
                  <div style="display:flex;gap:14px;padding:8px 0">
                    ${["A", "B", "C", "D"].map((id) => {
                      const chk = eq && Array.isArray(eq.correct_answer) && eq.correct_answer.includes(id);
                      return `<label style="display:flex;align-items:center;gap:6px;margin:0;cursor:pointer"><input type="checkbox" name="qb-multi-key" value="${id}" style="width:auto" ${chk ? "checked" : ""}> ${id}</label>`;
                    }).join("")}
                  </div>
                </div>
              </div>

              <div id="qb-numerical-wrap" class="${qtype === "numerical" ? "" : "hidden"}">
                <div class="grid-2">
                  <div class="form-group">
                    <label>Correct Numerical Value</label>
                    <input id="qb-num-ans" type="number" step="any" value="${eq && qtype === "numerical" ? esc(eq.correct_answer) : ""}" placeholder="e.g. 12 or 0.785">
                  </div>
                  <div class="form-group">
                    <label>Tolerance (±)</label>
                    <input id="qb-num-tol" type="number" step="any" min="0" value="${eq ? eq.tolerance : 0.01}">
                  </div>
                </div>
              </div>

              <div class="grid-2">
                <div class="form-group">
                  <label>Positive Marks</label>
                  <input id="qb-marks" type="number" step="0.5" value="${eq ? eq.marks : 4}">
                </div>
                <div class="form-group">
                  <label>Negative Marks</label>
                  <input id="qb-neg" type="number" step="0.5" min="0" value="${eq ? eq.negative_marks : (qtype === "numerical" ? 0 : 1)}">
                </div>
              </div>

              <div class="form-group">
                <label>Solution / Explanation (Shown after test submission)</label>
                <textarea id="qb-exp" rows="2" placeholder="Step-by-step explanation...">${esc(eq ? eq.explanation : "")}</textarea>
              </div>

              <div style="display:flex;gap:8px;justify-content:flex-end">
                ${eq ? `<button type="button" class="btn btn-outline" onclick="app.startEditQuestion(null)">Cancel Edit</button>` : ""}
                <button type="submit" class="btn btn-primary">${eq ? "Update Question" : "+ Add Question to Paper"}</button>
              </div>
            </form>
          </div>

          <div class="card">
            <h2 class="section-title" style="font-size:17px;margin-bottom:8px">Bulk Upload Question Paper (JSON / CSV)</h2>
            <p class="section-sub" style="margin-bottom:14px">Upload a full question paper file containing Single, Multiple, and Numerical questions in one step.</p>

            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px">
              <button type="button" class="btn btn-outline btn-sm" onclick="app.downloadSampleTemplate('json')">Download JSON Template</button>
              <button type="button" class="btn btn-outline btn-sm" onclick="app.downloadSampleTemplate('csv')">Download CSV Template</button>
            </div>

            <label style="display:flex;align-items:center;gap:8px;margin-bottom:12px;cursor:pointer">
              <input id="upload-replace-chk" type="checkbox" style="width:auto">
              Replace existing questions in this paper (uncheck to append)
            </label>

            <div style="border:2px dashed var(--border-strong);border-radius:10px;padding:20px;text-align:center;background:var(--surface-alt)">
              <input type="file" accept=".json,.csv" onchange="app.handlePaperFileUpload(event)" style="border:none;background:transparent;padding:0">
              <div style="font-size:12.5px;color:var(--text-light);margin-top:8px">Supports <code>.json</code> and <code>.csv</code> question paper files</div>
            </div>
          </div>
        </div>

        <div class="section-header">
          <h2 class="section-title" style="font-size:18px">Questions in This Paper (${questions.length})</h2>
        </div>
        ${questions.length === 0 ? `<div class="card" style="color:var(--text-muted)">No questions added yet.${canEdit ? " Use the builder or upload a JSON/CSV paper above." : ""}</div>` : `
          <div>
            ${questions.map((q) => `
              <div class="review-card">
                <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px">
                  <div style="display:flex;gap:8px;align-items:center">
                    <strong>Q${q.question_order}.</strong>
                    <span class="badge badge-blue">${esc(q.subject)}</span>
                    <span class="badge badge-purple">${qTypeLabel(q.question_type)}</span>
                    <span class="badge badge-green">+${q.marks} / -${q.negative_marks}</span>
                  </div>
                  ${canEdit ? `<div style="display:flex;gap:6px">
                    <button class="btn btn-outline btn-sm" onclick="app.editQuestionById(${q.id})">Edit</button>
                    <button class="btn btn-danger btn-sm" onclick="app.deleteQuestion(${q.id})">Delete</button>
                  </div>` : ""}
                </div>
                <div style="font-size:14.5px;margin-bottom:8px;white-space:pre-wrap">${esc(q.prompt)}</div>
                ${q.image_url ? `<div class="q-diagram-wrap"><img src="${esc(q.image_url)}" alt="Question Diagram" class="q-diagram-img" style="max-height:220px"></div>` : ""}
                <div style="font-size:13px;color:var(--green);font-weight:700">Answer Key: ${esc(fmtAnswer(q.correct_answer))}</div>
              </div>
            `).join("")}
          </div>
        `}
      </div>
    `;
  }

  function renderAdminResults() {
    const quizzes = state.adminOverview?.quizzes || [];
    const data = state.adminResultsData;
    const rankings = data?.rankings || [];
    const summary = data?.summary || { total_candidates: 0, highest_score: 0, average_score: 0, average_accuracy: 0 };

    return `
      <div class="container">
        <div class="section-header">
          <div>
            <h1 class="section-title">Candidate Results &amp; Rankings</h1>
            <p class="section-sub">View candidate leaderboard, ranks, scores, and inspect individual per-question time breakdowns.</p>
          </div>
          <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
            <select style="width:auto;min-width:280px" onchange="app.goAdminResults(Number(this.value))">
              ${quizzes.map((q) => `<option value="${q.id}" ${q.id === state.adminResultsQuizId ? "selected" : ""}>${esc(q.title)} (${q.submission_count} attempts)</option>`).join("")}
            </select>
            ${state.adminResultsQuizId ? `<a class="btn btn-outline" href="/api/admin/quizzes/${state.adminResultsQuizId}/results/export">Export Rankings CSV</a>` : ""}
          </div>
        </div>

        <div class="grid-4" style="margin-bottom:22px">
          <div class="kpi-card"><div class="kpi-label">Total Candidates</div><div class="kpi-value">${summary.total_candidates}</div></div>
          <div class="kpi-card"><div class="kpi-label">Highest Score</div><div class="kpi-value" style="color:var(--green)">${summary.highest_score}</div></div>
          <div class="kpi-card"><div class="kpi-label">Average Score</div><div class="kpi-value">${summary.average_score}</div></div>
          <div class="kpi-card"><div class="kpi-label">Avg Accuracy</div><div class="kpi-value">${summary.average_accuracy}%</div></div>
        </div>

        <div class="card table-wrap" style="padding:0">
          ${rankings.length === 0 ? `<div style="padding:32px;text-align:center;color:var(--text-muted)">No candidate submissions for this quiz yet.</div>` : `
            <table>
              <thead>
                <tr>
                  <th>Rank</th>
                  <th>Candidate</th>
                  <th>Roll No.</th>
                  <th>Score</th>
                  <th>Accuracy</th>
                  <th>Correct / Partial / Wrong</th>
                  <th>Time Taken</th>
                  <th>Percentile</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                ${rankings.map((r) => `
                  <tr>
                    <td class="tabular"><span class="badge badge-${r.rank === 1 ? "amber" : "purple"}">#${r.rank}</span></td>
                    <td>
                      <strong>${esc(r.student_name)}</strong>
                      <div style="font-size:12px;color:var(--text-light)">${esc(r.student_email)}</div>
                    </td>
                    <td>${esc(r.roll_number || "—")}</td>
                    <td class="tabular"><strong>${r.score}</strong> / ${r.max_score}</td>
                    <td class="tabular">${r.accuracy}%</td>
                    <td class="tabular">${r.correct_count} / ${r.partial_count} / ${r.wrong_count}</td>
                    <td class="tabular">${fmtDuration(r.total_time_seconds)}</td>
                    <td class="tabular">${r.percentile}%</td>
                    <td>
                      <button class="btn btn-primary btn-sm" onclick="app.openResult(${r.attempt_id}, 'admin_results')">Inspect Answers &amp; Time</button>
                    </td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          `}
        </div>
      </div>
    `;
  }

  function renderAdminStudents() {
    const students = state.adminStudents || [];
    return `
      <div class="container">
        <div class="section-header">
          <div>
            <h1 class="section-title">Registered JEE Candidates (${students.length})</h1>
            <p class="section-sub">Overview of all student accounts and their test participation.</p>
          </div>
        </div>
        <div class="card table-wrap" style="padding:0">
          <table>
            <thead>
              <tr><th>Name</th><th>Email</th><th>Roll Number</th><th>Target Exam</th><th>Quizzes Taken</th><th>Avg Score %</th><th>Joined</th></tr>
            </thead>
            <tbody>
              ${students.map((s) => `
                <tr>
                  <td><strong>${esc(s.name)}</strong></td>
                  <td>${esc(s.email)}</td>
                  <td>${esc(s.roll_number || "—")}</td>
                  <td>${esc(s.target_exam)}</td>
                  <td class="tabular">${s.attempts_count}</td>
                  <td class="tabular">${s.avg_percentage}%</td>
                  <td>${fmtDateTime(s.created_at)}</td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
  }


  function renderVolunteerPapers() {
    const ov = state.volunteerOverview;
    if (!ov) return "";
    const st = ov.stats;
    const papers = ov.quizzes || [];
    return `
      <div class="container">
        <div class="section-header">
          <div>
            <h1 class="section-title">Volunteer Workspace — My Question Papers</h1>
            <p class="section-sub">Design papers and upload them as drafts. Submit a draft for review, then the admin picks the quiz slot and publishes it.</p>
          </div>
          <button class="btn btn-primary" onclick="app.openQuizModal()">+ Design New Paper</button>
        </div>

        <div class="grid-4" style="margin-bottom:24px">
          <div class="kpi-card"><div class="kpi-label">My Papers</div><div class="kpi-value">${st.total_papers}</div></div>
          <div class="kpi-card"><div class="kpi-label">Drafts</div><div class="kpi-value">${st.drafts}</div><div class="kpi-sub">Private to you and the admin</div></div>
          <div class="kpi-card"><div class="kpi-label">Awaiting Review</div><div class="kpi-value" style="color:var(--amber)">${st.pending}</div></div>
          <div class="kpi-card"><div class="kpi-label">Published</div><div class="kpi-value" style="color:var(--green)">${st.published}</div></div>
        </div>

        ${papers.length === 0 ? `
          <div class="card" style="text-align:center;padding:48px">
            <h3 style="margin-top:0">No papers yet</h3>
            <p style="color:var(--text-muted)">Create a paper, add questions one by one or upload a JSON / CSV file, then send it to the admin for review.</p>
            <button class="btn btn-primary" onclick="app.openQuizModal()">Design Your First Paper</button>
          </div>
        ` : `
          <div class="card table-wrap" style="padding:0">
            <table>
              <thead>
                <tr>
                  <th>Question Paper</th>
                  <th>Status</th>
                  <th>Quiz Slot</th>
                  <th>Questions / Marks</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                ${papers.map((q) => `
                  <tr>
                    <td>
                      <strong>${esc(q.title)}</strong>
                      <div style="font-size:12px;color:var(--text-light)">${esc(q.exam_type)} · ${q.duration_minutes} mins</div>
                      ${q.review_note && q.paper_status === "draft" ? `<div style="font-size:12.5px;margin-top:6px;color:var(--amber)"><strong>Admin feedback:</strong> ${esc(q.review_note)}</div>` : ""}
                    </td>
                    <td>${paperStatusBadge(q)}</td>
                    <td style="font-size:12.5px">
                      ${q.start_time && q.is_published
                        ? `<div>Start: <strong>${fmtDateTime(q.start_time)}</strong></div><div>End: ${fmtDateTime(q.end_time)}</div>`
                        : `<span style="color:var(--text-light)">Set by admin on publish</span>`}
                    </td>
                    <td>${q.question_count} Qs · ${q.total_marks} Marks</td>
                    <td>
                      <div style="display:flex;gap:6px;flex-wrap:wrap">
                        <button class="btn ${q.paper_status === "draft" ? "btn-primary" : "btn-outline"} btn-sm" onclick="app.openAdminQuizEditor(${q.id})">${q.paper_status === "draft" ? "Questions &amp; Upload" : "View"}</button>
                        ${q.paper_status === "draft" && q.question_count > 0 ? `<button class="btn btn-outline btn-sm" onclick="app.submitForReview(${q.id})">Submit for Review</button>` : ""}
                        ${q.paper_status === "pending" ? `<button class="btn btn-outline btn-sm" onclick="app.withdrawPaper(${q.id})">Withdraw</button>` : ""}
                        ${q.paper_status === "draft" ? `<button class="btn btn-danger btn-sm" onclick="app.deleteQuiz(${q.id}, '${esc(q.title)}')">Delete</button>` : ""}
                      </div>
                    </td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        `}
      </div>
    `;
  }

  function renderAdminVolunteers() {
    const vols = state.adminVolunteers || [];
    return `
      <div class="container">
        <div class="section-header">
          <div>
            <h1 class="section-title">Volunteers</h1>
            <p class="section-sub">Volunteers design papers and upload them as drafts. Only you can publish a paper into a quiz slot.</p>
          </div>
          <button class="btn btn-primary" onclick="app.openVolunteerModal()">+ Add Volunteer</button>
        </div>
        ${vols.length === 0 ? `<div class="card" style="color:var(--text-muted)">No volunteer accounts yet. Add one so they can start designing papers.</div>` : `
          <div class="card table-wrap" style="padding:0">
            <table>
              <thead>
                <tr><th>Volunteer</th><th>ID</th><th>Papers</th><th>Awaiting Review</th><th>Published</th><th>Joined</th><th>Actions</th></tr>
              </thead>
              <tbody>
                ${vols.map((v) => `
                  <tr>
                    <td><strong>${esc(v.name)}</strong><div style="font-size:12px;color:var(--text-light)">${esc(v.email)}</div></td>
                    <td>${esc(v.roll_number || "—")}</td>
                    <td>${v.papers_total}</td>
                    <td>${v.papers_pending > 0 ? `<span class="badge badge-amber">${v.papers_pending}</span>` : "0"}</td>
                    <td>${v.papers_published}</td>
                    <td>${fmtDateTime(v.created_at)}</td>
                    <td><button class="btn btn-danger btn-sm" onclick="app.deleteVolunteer(${v.id}, '${esc(v.name)}')">Remove</button></td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        `}
      </div>
    `;
  }

  function renderSubmittedPending() {
    const info = state.submittedInfo || {};
    return `
      <div class="container">
        <div class="card" style="text-align:center;padding:48px 28px;max-width:640px;margin:32px auto">
          <div style="font-size:44px;line-height:1">✅</div>
          <h1 class="section-title" style="margin:12px 0 8px">Exam Submitted</h1>
          <p style="margin:0 0 8px">Your responses for <strong>${esc(info.quiz_title || "this quiz")}</strong> were recorded on ${fmtDateTime(info.submitted_at)}.</p>
          <p class="section-sub" style="margin:0 0 22px">To keep the ranking fair, scores, ranks and solutions are released after the quiz window closes on <strong>${fmtDateTime(info.results_at)}</strong>.</p>
          <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap">
            <button class="btn btn-primary" onclick="app.goStudentQuizzes()">Back to My Quizzes</button>
            <button class="btn btn-outline" onclick="app.goStudentHistory()">Past Results</button>
          </div>
        </div>
      </div>
    `;
  }

  function render() {
    renderNav();
    const main = document.getElementById("main-content");
    if (state.view === "home") main.innerHTML = renderHomeView();
    else if (state.view === "auth") main.innerHTML = renderAuthView();
    else if (state.view === "student_quizzes") main.innerHTML = renderStudentQuizzes();
    else if (state.view === "student_history") main.innerHTML = renderStudentHistory();
    else if (state.view === "cbt") main.innerHTML = renderCbtRunner();
    else if (state.view === "result") main.innerHTML = renderResultView();
    else if (state.view === "admin_quizzes") main.innerHTML = renderAdminQuizzes();
    else if (state.view === "admin_editor") main.innerHTML = renderAdminQuizEditor();
    else if (state.view === "admin_results") main.innerHTML = renderAdminResults();
    else if (state.view === "admin_students") main.innerHTML = renderAdminStudents();
    else if (state.view === "admin_volunteers") main.innerHTML = renderAdminVolunteers();
    else if (state.view === "volunteer_papers") main.innerHTML = renderVolunteerPapers();
    else if (state.view === "submitted_pending") main.innerHTML = renderSubmittedPending();
  }

  window.addEventListener("DOMContentLoaded", init);

  return {
    goHome,
    goPublicHome,
    openAuth,
    goStudentQuizzes,
    goStudentHistory,
    openResult,
    goAdminQuizzes,
    openAdminQuizEditor,
    goAdminResults,
    goAdminStudents,
    goAdminVolunteers,
    goVolunteerPapers,
    submitForReview,
    withdrawPaper,
    openPublishModal,
    publishPaper,
    openReturnModal,
    returnPaper,
    openVolunteerModal,
    createVolunteer,
    deleteVolunteer,
    switchAuthTab,
    fillDemo,
    handleLogin,
    handleRegister,
    logout,
    openChangePasswordModal,
    submitChangePassword,
    startQuiz,
    selectQuestion,
    setSubjectFilter,
    pickSingleOption,
    toggleMultipleOption,
    setNumericalAnswer,
    numpadPress,
    updatePaletteOnly,
    clearResponse,
    saveAndNext,
    markForReviewAndNext,
    confirmSubmitModal,
    submitCbt,
    closeModal,
    setResultFilter,
    openQuizModal,
    editQuizById,
    editQuestionById,
    saveQuizForm,
    deleteQuiz,
    startEditQuestion,
    onQuestionTypeChange,
    uploadQuestionImage,
    handleQuestionImagePaste,
    updateDiagramPreview,
    clearQuestionImage,
    saveQuestionForm,
    deleteQuestion,
    downloadSampleTemplate,
    handlePaperFileUpload,
  };
})();
