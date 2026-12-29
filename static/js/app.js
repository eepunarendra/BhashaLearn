/**
 * BhashaLearn Frontend Application
 *
 * Clean, dependency-light vanilla JavaScript handling:
 * - Separate UI language vs. Tutor reply language detection
 * - Adaptive AI Tutor chat with conversational memory per session
 * - Safe Markdown rendering (Marked.js + DOMPurify) + KaTeX math
 * - My Learning library (search, filter, complete, delete, resume)
 * - Quiz & Practice mode (MCQ, short-answer, mixed, AI grading, saved history)
 * - Real SQLite-backed Learning Progress dashboard
 */

(() => {
  "use strict";

  const LANG_NAMES = {
    en: "English",
    te: "తెలుగు",
    hi: "हिन्दी",
    ta: "தமிழ்",
    kn: "ಕನ್ನಡ",
    ml: "മലയാളം",
    bn: "বাংলা",
    mr: "मराठी",
    auto: "Auto",
  };

  const QTYPE_LABELS = {
    conceptual: "Conceptual",
    roadmap: "Learning Path",
    programming: "Programming",
    mathematical: "Mathematics",
    comparison: "Comparison",
    exam_prep: "Exam Prep",
    practical: "Practical",
    followup: "Follow-up",
    general: "General",
  };

  const state = {
    view: "tutor",
    uiLanguage: localStorage.getItem("bl_ui_lang") || "en",
    responseLanguage: localStorage.getItem("bl_reply_lang") || "auto",
    theme: localStorage.getItem("bl_theme") || "light",
    autoSpeak: localStorage.getItem("bl_auto_speak") === "1",
    ttsPace: Number(localStorage.getItem("bl_tts_pace") || "1") || 1,
    aiConfigured: false,
    authRequired: false,
    user: null,
    usageToday: {},
    limits: { chat: 80, ocr: 20, tts: 50 },
    authMode: "login",
    sessions: [],
    searchSessions: null,
    activeSession: null,
    messages: [],
    isSending: false,
    streamAbortController: null,
    sessionAttachments: [],
    pendingAttachments: [],
    isUploadingFile: false,
    quizzes: [],
    activeQuiz: null,
    detectTimer: null,
    searchTimer: null,
    mediaRecorder: null,
    audioChunks: [],
    isRecording: false,
    currentAudio: null,
    currentListenBtn: null,
  };

  const $ = (id) => document.getElementById(id);

  // ------------------------------------------------------------------
  // Markdown + KaTeX + DOMPurify Safe Renderer
  // ------------------------------------------------------------------
  function configureMarked() {
    if (!window.marked) return;
    const renderer = new window.marked.Renderer();
    renderer.code = function (token) {
      const text = typeof token === "object" ? token.text : token;
      const langRaw = typeof token === "object" ? token.lang : arguments[1];
      const lang = (langRaw || "code").split(/\s+/)[0].toLowerCase();
      const escaped = escapeHtml(text || "");
      if (lang === "mermaid") {
        return (
          `<div class="mermaid-card">` +
          `<div class="mermaid-card-head"><span>Diagram</span>` +
          `<button type="button" class="copy-code-btn" data-download-svg="1" style="color:var(--ink-secondary);border-color:var(--border)">Save SVG</button></div>` +
          `<div class="mermaid-svg-wrap" data-mermaid-src="${escaped}"><pre><code>${escaped}</code></pre></div>` +
          `</div>`
        );
      }
      const safeLang = escapeHtml(lang);
      return (
        `<div class="code-block-wrap">` +
        `<div class="code-block-header"><span>${safeLang}</span>` +
        `<button type="button" class="copy-code-btn" data-copy-code="1">Copy</button></div>` +
        `<pre><code class="language-${safeLang}">${escaped}</code></pre>` +
        `</div>`
      );
    };
    window.marked.setOptions({
      renderer,
      gfm: true,
      breaks: true,
    });
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderMathInPlaceholders(markdown) {
    const mathTokens = [];
    const store = (expr, displayMode) => {
      const idx = mathTokens.length;
      mathTokens.push({ expr, displayMode });
      return `@@BHASHA_MATH_${idx}@@`;
    };

    // Protect fenced code blocks and inline code so '$' in code isn't treated as math
    const codeTokens = [];
    let safe = markdown.replace(/```[\s\S]*?```|`[^`\n]+`/g, (match) => {
      const idx = codeTokens.length;
      codeTokens.push(match);
      return `@@BHASHA_CODE_${idx}@@`;
    });

    // Display math: $$...$$ and \[...\]
    safe = safe.replace(/\$\$([\s\S]+?)\$\$/g, (_, expr) => store(expr.trim(), true));
    safe = safe.replace(/\\\[([\s\S]+?)\\\]/g, (_, expr) => store(expr.trim(), true));

    // Inline math: $...$ (avoid currency like "$100" followed by space) and \(...\)
    safe = safe.replace(/\\\((.+?)\\\)/g, (_, expr) => store(expr.trim(), false));
    safe = safe.replace(/\$([^\$\n]+?)\$/g, (match, expr) => {
      const trimmed = expr.trim();
      if (!trimmed || /^\d+(?:\.\d+)?(?:\s|$)/.test(trimmed)) return match;
      return store(trimmed, false);
    });

    // Restore protected code blocks
    safe = safe.replace(/@@BHASHA_CODE_(\d+)@@/g, (_, i) => codeTokens[Number(i)] || "");

    return { text: safe, mathTokens };
  }

  function renderSafeMarkdown(rawText) {
    const source = String(rawText || "");
    if (!window.marked || !window.DOMPurify) {
      return `<p>${escapeHtml(source).replace(/\n/g, "<br>")}</p>`;
    }

    const { text, mathTokens } = renderMathInPlaceholders(source);
    let html = window.marked.parse(text);

    // Replace math placeholders with KaTeX output if KaTeX is loaded
    html = html.replace(/@@BHASHA_MATH_(\d+)@@/g, (_, i) => {
      const tok = mathTokens[Number(i)];
      if (!tok) return "";
      if (window.katex) {
        try {
          return window.katex.renderToString(tok.expr, {
            displayMode: tok.displayMode,
            throwOnError: false,
            strict: false,
          });
        } catch {
          return `<code>${escapeHtml(tok.expr)}</code>`;
        }
      }
      return `<code>${escapeHtml(tok.expr)}</code>`;
    });

    // Strict DOMPurify sanitization — NEVER render unsanitized AI HTML
    return window.DOMPurify.sanitize(html, {
      USE_PROFILES: { html: true, svg: true, mathMl: true },
      ADD_ATTR: ["data-copy-code", "data-mermaid-src", "data-download-svg", "type", "class", "style", "aria-hidden"],
      FORBID_TAGS: ["script", "iframe", "object", "embed", "form", "input"],
    });
  }

  // ------------------------------------------------------------------
  // Toast & API Helper
  // ------------------------------------------------------------------
  function showToast(message, isError = false) {
    const container = $("toast-container");
    const toast = document.createElement("div");
    toast.className = `toast${isError ? " error" : ""}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => toast.remove(), 3500);
  }

  async function apiFetch(url, options = {}) {
    const headers = Object.assign(
      { "Content-Type": "application/json" },
      options.headers || {}
    );
    const resp = await fetch(url, Object.assign({}, options, { headers }));
    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = {};
    }
    if (!resp.ok) {
      if (resp.status === 401 && !url.startsWith("/api/auth/")) {
        showAuthOverlay("login");
      }
      const err = new Error(data.error || `Request failed (${resp.status})`);
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  // ------------------------------------------------------------------
  // Reusable In-App Dialogs (replaces browser prompt() / confirm())
  // ------------------------------------------------------------------
  function openDialog({ title, message, showInput = false, defaultValue = "", confirmLabel = "Confirm", danger = false, readOnly = false }) {
    return new Promise((resolve) => {
      const modal = $("dialog-modal");
      const input = $("dialog-input");
      const confirmBtn = $("dialog-confirm-btn");
      const cancelBtn = $("dialog-cancel-btn");
      const closeBtn = $("dialog-close-btn");

      $("dialog-title").textContent = title || "Notice";
      $("dialog-message").textContent = message || "";
      input.hidden = !showInput;
      input.value = defaultValue || "";
      input.readOnly = readOnly;
      confirmBtn.textContent = confirmLabel;
      confirmBtn.className = "btn btn-sm btn-primary";
      confirmBtn.style.background = danger ? "var(--danger)" : "";
      cancelBtn.textContent = readOnly ? "Close" : "Cancel";
      modal.hidden = false;
      if (showInput) {
        setTimeout(() => {
          input.focus();
          input.select();
        }, 20);
      }

      const cleanup = (result) => {
        modal.hidden = true;
        confirmBtn.style.background = "";
        confirmBtn.removeEventListener("click", onConfirm);
        cancelBtn.removeEventListener("click", onCancel);
        closeBtn.removeEventListener("click", onCancel);
        input.removeEventListener("keydown", onKey);
        resolve(result);
      };
      const onConfirm = () => cleanup(showInput ? input.value : true);
      const onCancel = () => cleanup(null);
      const onKey = (e) => {
        if (e.key === "Enter") onConfirm();
        if (e.key === "Escape") onCancel();
      };

      confirmBtn.addEventListener("click", onConfirm);
      cancelBtn.addEventListener("click", onCancel);
      closeBtn.addEventListener("click", onCancel);
      input.addEventListener("keydown", onKey);
    });
  }

  async function showShareUrlDialog(title, url) {
    const res = await openDialog({
      title: `Share ${title}`,
      message: "Anyone with this link can view a read-only copy (and print or save it as PDF).",
      showInput: true,
      defaultValue: url,
      confirmLabel: "Copy Link",
      readOnly: true,
    });
    if (res) {
      try {
        await navigator.clipboard.writeText(url);
        showToast("Share link copied to clipboard!");
      } catch {
        showToast("Copy the link manually from the dialog.");
      }
    }
  }

  // ------------------------------------------------------------------
  // Authentication & Student Profile
  // ------------------------------------------------------------------
  function showAuthOverlay(mode = "login") {
    state.authMode = mode;
    const isRegister = mode === "register";
    $("tab-login-btn").classList.toggle("active", !isRegister);
    $("tab-register-btn").classList.toggle("active", isRegister);
    $("auth-name-group").hidden = !isRegister;
    $("auth-submit-btn").textContent = isRegister ? "Create Account" : "Sign In";
    $("auth-error-text").hidden = true;
    $("auth-overlay").hidden = false;
  }

  function hideAuthOverlay() {
    $("auth-overlay").hidden = true;
  }

  function updateUserCard() {
    const card = $("user-account-card");
    if (!state.user) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    $("sidebar-user-name").textContent = state.user.name || state.user.email;
    const bits = [state.user.student_class, state.user.exam_board].filter(Boolean);
    $("sidebar-user-meta").textContent = bits.length ? bits.join(" · ") : state.user.email;
  }

  async function checkAuth() {
    try {
      const data = await apiFetch("/api/auth/me");
      state.authRequired = Boolean(data.auth_required);
      if (data.authenticated && data.user) {
        state.user = data.user;
        state.usageToday = data.usage_today || {};
        state.limits = data.limits || state.limits;
        updateUserCard();
        hideAuthOverlay();
        return true;
      }
    } catch {
      // fall through
    }
    state.user = null;
    updateUserCard();
    if (state.authRequired) {
      showAuthOverlay("login");
      return false;
    }
    return true;
  }

  async function handleAuthSubmit(e) {
    e.preventDefault();
    const errEl = $("auth-error-text");
    errEl.hidden = true;
    const btn = $("auth-submit-btn");
    const isRegister = state.authMode === "register";

    const payload = {
      email: $("auth-email-input").value.trim(),
      password: $("auth-password-input").value,
    };
    if (isRegister) payload.name = $("auth-name-input").value.trim();

    btn.disabled = true;
    try {
      const data = await apiFetch(isRegister ? "/api/auth/register" : "/api/auth/login", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.user = data.user;
      updateUserCard();
      hideAuthOverlay();
      $("auth-password-input").value = "";
      await Promise.all([loadSessions(), loadQuizzes(), loadProgress()]);
      showToast(`Welcome${isRegister ? "" : " back"}, ${state.user.name}!`);
      if (isRegister && !state.user.onboarding_done) {
        openProfileModal(true);
      }
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
    } finally {
      btn.disabled = false;
    }
  }

  async function openProfileModal(isOnboarding = false) {
    if (!state.user) return;
    $("profile-modal-title").textContent = isOnboarding
      ? "Quick Setup (Optional)"
      : "Student Profile & Account";
    $("profile-name-input").value = state.user.name || "";
    $("profile-class-input").value = state.user.student_class || "";
    $("profile-board-input").value = state.user.exam_board || "";

    try {
      const me = await apiFetch("/api/auth/me");
      if (me.authenticated) {
        state.usageToday = me.usage_today || {};
        state.limits = me.limits || state.limits;
      }
    } catch {
      // keep existing usage state
    }
    const u = state.usageToday;
    const l = state.limits;
    $("profile-usage-box").innerHTML =
      `<span>Today: <strong>${u.chat || 0}/${l.chat}</strong> chats</span>` +
      `<span><strong>${u.ocr || 0}/${l.ocr}</strong> uploads</span>` +
      `<span><strong>${u.tts || 0}/${l.tts}</strong> voice</span>`;
    $("logout-btn").hidden = !state.authRequired;
    $("delete-account-btn").hidden = !state.authRequired;
    $("profile-modal").hidden = false;
  }

  async function handleSaveProfile(e) {
    e.preventDefault();
    try {
      const data = await apiFetch("/api/auth/profile", {
        method: "PATCH",
        body: JSON.stringify({
          name: $("profile-name-input").value.trim(),
          student_class: $("profile-class-input").value.trim(),
          exam_board: $("profile-board-input").value.trim(),
          onboarding_done: true,
        }),
      });
      state.user = data.user;
      updateUserCard();
      $("profile-modal").hidden = true;
      showToast("Profile saved!");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function handleLogout() {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch {
      // ignore network error
    }
    $("profile-modal").hidden = true;
    state.user = null;
    state.sessions = [];
    state.activeSession = null;
    state.messages = [];
    state.sessionAttachments = [];
    state.pendingAttachments = [];
    renderAttachmentStrip();
    renderMessages();
    renderRecentSessions();
    updateUserCard();
    showAuthOverlay("login");
  }

  async function handleDeleteAccount() {
    const ok = await openDialog({
      title: "Delete Account Permanently?",
      message: "This will permanently erase your account, all lessons, uploaded notes, quizzes, flashcards, and progress. This cannot be undone.",
      confirmLabel: "Delete Everything",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiFetch("/api/auth/account", { method: "DELETE" });
      $("profile-modal").hidden = true;
      state.user = null;
      state.sessions = [];
      state.activeSession = null;
      state.messages = [];
      renderMessages();
      renderRecentSessions();
      updateUserCard();
      showAuthOverlay("register");
      showToast("Your account and all data have been deleted.");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function shareCurrentStudyGuide() {
    if (!state.activeSession || !state.messages.length) {
      showToast("Start a lesson first before creating a share link.", true);
      return;
    }
    showToast("Creating shareable Study Guide link…");
    try {
      const sg = await apiFetch(`/api/sessions/${state.activeSession.id}/study-guide`, { method: "POST" });
      const shared = await apiFetch("/api/share", {
        method: "POST",
        body: JSON.stringify({
          item_type: "study_guide",
          title: sg.title,
          language: sg.language,
          markdown: sg.markdown,
        }),
      });
      await showShareUrlDialog("Study Guide", shared.url);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function shareQuizById(quiz) {
    if (!quiz) return;
    try {
      const shared = await apiFetch("/api/share", {
        method: "POST",
        body: JSON.stringify({ item_type: "quiz", quiz_id: quiz.id }),
      });
      await showShareUrlDialog("Quiz", shared.url);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // ------------------------------------------------------------------
  // Theme (Light / Dark Mode)
  // ------------------------------------------------------------------
  function applyTheme(theme) {
    state.theme = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", state.theme);
    localStorage.setItem("bl_theme", state.theme);
    const btn = $("theme-toggle-btn");
    if (btn) {
      btn.textContent = state.theme === "dark" ? "☀️" : "🌙";
      btn.title = state.theme === "dark" ? "Switch to Light Mode" : "Switch to Dark Mode";
    }
  }

  // ------------------------------------------------------------------
  // UI Language (translates chrome ONLY — never overrides question language)
  // ------------------------------------------------------------------
  function applyUiLanguage(lang) {
    const dict = (window.BHASHA_I18N && window.BHASHA_I18N[lang]) || window.BHASHA_I18N.en;
    state.uiLanguage = lang;
    localStorage.setItem("bl_ui_lang", lang);
    $("ui-language-select").value = lang;

    document.querySelectorAll("[data-i18n]").forEach((el) => {
      const key = el.getAttribute("data-i18n");
      if (dict[key]) el.textContent = dict[key];
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      const key = el.getAttribute("data-i18n-placeholder");
      if (dict[key]) el.setAttribute("placeholder", dict[key]);
    });

    updateApiStatusUI();
    updateTopbar();
  }

  function t(key, fallback) {
    const dict = (window.BHASHA_I18N && window.BHASHA_I18N[state.uiLanguage]) || {};
    return dict[key] || (window.BHASHA_I18N.en && window.BHASHA_I18N.en[key]) || fallback || key;
  }

  // ------------------------------------------------------------------
  // Navigation & Views
  // ------------------------------------------------------------------
  function switchView(viewName) {
    state.view = viewName;
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    document.querySelectorAll(".view").forEach((sec) => {
      const active = sec.id === `view-${viewName}`;
      sec.hidden = !active;
      sec.classList.toggle("active", active);
    });

    $("tutor-controls").hidden = viewName !== "tutor";
    closeMobileSidebar();
    updateTopbar();

    if (viewName === "learning") renderLearningView();
    if (viewName === "quiz") loadQuizzes();
    if (viewName === "progress") loadProgress();
  }

  let mermaidCounter = 0;

  async function renderMermaidDiagrams(root) {
    if (!window.mermaid || !root) return;
    try {
      window.mermaid.initialize({
        startOnLoad: false,
        theme: state.theme === "dark" ? "dark" : "default",
        securityLevel: "strict",
      });
    } catch {
      return;
    }

    const targets = root.querySelectorAll(".mermaid-svg-wrap[data-mermaid-src]");
    for (const el of targets) {
      if (el.dataset.rendered === "1") continue;
      const code = el.getAttribute("data-mermaid-src") || "";
      if (!code.trim()) continue;
      try {
        mermaidCounter += 1;
        const { svg } = await window.mermaid.render(`bl-mermaid-${mermaidCounter}`, code);
        el.innerHTML = window.DOMPurify
          ? window.DOMPurify.sanitize(svg, { USE_PROFILES: { svg: true, html: true } })
          : svg;
        el.dataset.rendered = "1";
        const card = el.closest(".mermaid-card");
        const dlBtn = card?.querySelector("[data-download-svg]");
        if (dlBtn) {
          dlBtn.addEventListener("click", () => {
            const svgEl = el.querySelector("svg");
            if (!svgEl) return;
            const blob = new Blob([svgEl.outerHTML], { type: "image/svg+xml;charset=utf-8" });
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = "bhashalearn-diagram.svg";
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(url);
          });
        }
      } catch {
        // Leave clean source fallback if AI produced invalid Mermaid syntax
      }
    }
  }

  async function generatePdfStudyGuide() {
    if (!state.activeSession || !state.messages.length) {
      showToast("Start a lesson first to generate a PDF study guide.", true);
      return;
    }
    showToast("Generating PDF Study Guide…");
    try {
      const data = await apiFetch(`/api/sessions/${state.activeSession.id}/study-guide`, {
        method: "POST",
      });
      const safeHtml = renderSafeMarkdown(data.markdown || "");
      const win = window.open("", "_blank");
      if (!win) {
        showToast("Popup blocked. Allow popups to open the printable PDF Study Guide.", true);
        return;
      }
      win.document.write(`<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>${escapeHtml(data.title)} — BhashaLearn Study Guide</title>
  <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+Devanagari:wght@400;600;700&family=Noto+Sans+Telugu:wght@400;600;700&family=Plus+Jakarta+Sans:wght@400;600;700&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css" />
  <style>
    body { font-family: "Plus Jakarta Sans", "Noto Sans Telugu", "Noto Sans Devanagari", system-ui, sans-serif; color: #1a211f; max-width: 820px; margin: 28px auto; padding: 0 24px 48px; line-height: 1.65; }
    .hdr { border-bottom: 2px solid #0f6b5d; padding-bottom: 12px; margin-bottom: 22px; }
    .brand { font-size: 12px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; color: #0f6b5d; }
    h1 { margin: 4px 0 6px; font-size: 24px; }
    .meta { font-size: 12.5px; color: #5b6762; }
    table { width: 100%; border-collapse: collapse; margin: 14px 0; font-size: 13.5px; }
    th, td { border: 1px solid #d4d0c5; padding: 8px 10px; text-align: left; }
    th { background: #f2efe7; }
    pre { background: #171d1c; color: #e9f1ef; padding: 12px 14px; border-radius: 8px; overflow-x: auto; font-size: 12.5px; }
    code:not(pre code) { background: #ebe7dc; padding: 1px 5px; border-radius: 4px; }
    .print-btn { position: fixed; top: 16px; right: 16px; background: #0f6b5d; color: #fff; border: none; padding: 9px 15px; border-radius: 8px; font-weight: 600; cursor: pointer; }
    @media print { .print-btn { display: none; } body { margin: 0 auto; } }
  </style>
</head>
<body>
  <button class="print-btn" onclick="window.print()">Save as PDF / Print</button>
  <div class="hdr">
    <div class="brand">BhashaLearn · Study Guide</div>
    <h1>${escapeHtml(data.title)}</h1>
    <div class="meta">${escapeHtml(data.subject)} · ${escapeHtml(LANG_NAMES[data.language] || "English")} · ${new Date().toLocaleDateString()}</div>
  </div>
  <div>${safeHtml}</div>
</body>
</html>`);
      win.document.close();
      showToast("Study Guide ready! Click 'Save as PDF / Print'.");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderAttachmentStrip() {
    const strip = $("attachment-strip");
    const items = [...state.sessionAttachments, ...state.pendingAttachments];
    strip.innerHTML = "";
    if (!items.length) {
      strip.hidden = true;
      return;
    }
    strip.hidden = false;
    items.forEach((att) => {
      const pill = document.createElement("span");
      pill.className = `attachment-pill ${att.file_type || "pdf"}`;
      const icon = att.file_type === "image" ? "🖼" : "📄";
      const extra =
        att.file_type === "pdf"
          ? ` · ${att.page_count}p`
          : att.extraction_method === "sarvam_ocr"
          ? " · OCR"
          : "";
      const label = document.createElement("span");
      label.textContent = `${icon} ${att.filename}${extra}`;
      pill.appendChild(label);

      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "attachment-remove-btn";
      rm.title = "Remove attachment";
      rm.setAttribute("aria-label", `Remove ${att.filename}`);
      rm.textContent = "×";
      rm.addEventListener("click", () => removeAttachment(att.id));
      pill.appendChild(rm);
      strip.appendChild(pill);
    });
  }

  async function handleFileUpload(file) {
    if (!file || state.isUploadingFile) return;
    if (file.size > 10 * 1024 * 1024) {
      showToast("File is too large (max 10 MB).", true);
      return;
    }
    state.isUploadingFile = true;
    $("attach-btn").disabled = true;
    const isImage = file.type.startsWith("image/") || /\.(png|jpe?g|webp)$/i.test(file.name);
    showToast(isImage ? "Reading image with Sarvam Vision OCR…" : "Reading PDF notes…");

    try {
      const fd = new FormData();
      fd.append("file", file);
      if (state.activeSession) fd.append("session_id", state.activeSession.id);
      const langHint = state.responseLanguage === "auto" ? state.uiLanguage : state.responseLanguage;
      fd.append("language", langHint);

      const resp = await fetch("/api/attachments/upload", { method: "POST", body: fd });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Could not process file.");

      if (state.activeSession) {
        state.sessionAttachments.push(data.attachment);
      } else {
        state.pendingAttachments.push(data.attachment);
      }
      renderAttachmentStrip();
      const methodLabel = data.attachment.extraction_method === "sarvam_ocr" ? "via Sarvam Vision OCR" : "extracted";
      showToast(`Attached ${data.attachment.filename} (${methodLabel})! Ask anything about it.`);
    } catch (err) {
      showToast(err.message, true);
    } finally {
      state.isUploadingFile = false;
      $("attach-btn").disabled = false;
      $("file-upload-input").value = "";
    }
  }

  async function removeAttachment(attId) {
    try {
      await apiFetch(`/api/attachments/${attId}`, { method: "DELETE" });
      state.sessionAttachments = state.sessionAttachments.filter((a) => a.id !== attId);
      state.pendingAttachments = state.pendingAttachments.filter((a) => a.id !== attId);
      renderAttachmentStrip();
      showToast("Attachment removed.");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function highlightCodeBlocks(root) {
    if (!window.hljs || !root) return;
    root.querySelectorAll("pre code").forEach((block) => {
      try {
        window.hljs.highlightElement(block);
      } catch {
        // Ignore unknown language highlighting gracefully
      }
    });
  }

  function exportSessionMarkdown() {
    if (!state.activeSession || !state.messages.length) {
      showToast("No lesson to export yet.", true);
      return;
    }
    const s = state.activeSession;
    const dateStr = new Date().toLocaleDateString();
    const lines = [
      `# ${s.title || "BhashaLearn Study Notes"}`,
      "",
      `- **Subject:** ${s.subject || "General"}`,
      `- **Language:** ${LANG_NAMES[s.detected_language] || "English"}`,
      `- **Exported:** ${dateStr}`,
      "",
      "---",
      "",
    ];
    state.messages.forEach((m) => {
      if (m.role === "user") {
        lines.push(`## Student Question`, "", m.content, "");
      } else {
        lines.push(`## BhashaLearn Tutor`, "", m.content, "", "---", "");
      }
    });
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    const slug = (s.title || "bhashalearn-notes")
      .toLowerCase()
      .replace(/[^a-z0-9\u0900-\u097f\u0c00-\u0c7f]+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 50) || "bhashalearn-notes";
    a.href = url;
    a.download = `${slug}.md`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    showToast("Study notes downloaded (.md)!");
  }

  function closeExportMenu() {
    $("export-dropdown").hidden = true;
    $("export-notes-btn").setAttribute("aria-expanded", "false");
  }

  function updateTopbar() {
    const titleEl = $("topbar-title");
    const subjectBadge = $("session-subject-badge");
    const completeBtn = $("mark-complete-btn");
    const quizBtn = $("quiz-session-btn");
    const exportWrap = $("export-menu-wrap");

    if (state.view === "tutor") {
      if (state.activeSession && state.messages.length > 0) {
        titleEl.textContent = state.activeSession.title || t("nav_tutor", "AI Tutor");
        if (state.activeSession.subject) {
          subjectBadge.textContent = state.activeSession.subject;
          subjectBadge.hidden = false;
        } else {
          subjectBadge.hidden = true;
        }
        completeBtn.hidden = false;
        quizBtn.hidden = false;
        exportWrap.hidden = false;
        const done = Boolean(state.activeSession.is_completed);
        completeBtn.classList.toggle("active", done);
        $("mark-complete-icon").textContent = done ? "✓" : "○";
        $("mark-complete-text").textContent = done
          ? t("completed_label", "Completed")
          : t("mark_complete", "Mark complete");
      } else {
        titleEl.textContent = t("nav_tutor", "AI Tutor");
        subjectBadge.hidden = true;
        completeBtn.hidden = true;
        quizBtn.hidden = true;
        exportWrap.hidden = true;
        closeExportMenu();
      }
    } else if (state.view === "learning") {
      titleEl.textContent = t("nav_learning", "My Learning");
      subjectBadge.hidden = true;
    } else if (state.view === "quiz") {
      titleEl.textContent = t("nav_quiz", "Quiz & Practice");
      subjectBadge.hidden = true;
    } else if (state.view === "progress") {
      titleEl.textContent = t("nav_progress", "Progress");
      subjectBadge.hidden = true;
    }
  }

  function openMobileSidebar() {
    $("sidebar").classList.add("open");
    $("sidebar-backdrop").hidden = false;
  }

  function closeMobileSidebar() {
    $("sidebar").classList.remove("open");
    $("sidebar-backdrop").hidden = true;
  }

  // ------------------------------------------------------------------
  // Health Check
  // ------------------------------------------------------------------
  function updateApiStatusUI() {
    const pill = $("api-status-pill");
    const text = $("api-status-text");
    pill.classList.remove("checking", "ok", "missing");
    if (state.aiConfigured) {
      pill.classList.add("ok");
      text.textContent = t("ai_ready", "Sarvam AI connected");
      $("api-setup-banner").hidden = true;
    } else {
      pill.classList.add("missing");
      text.textContent = t("ai_missing", "API key needed (.env)");
      $("api-setup-banner").hidden = false;
    }
  }

  async function checkHealth() {
    try {
      const data = await apiFetch("/api/health");
      state.aiConfigured = Boolean(data.ai_configured);
      updateApiStatusUI();
    } catch {
      state.aiConfigured = false;
      updateApiStatusUI();
    }
  }

  // ------------------------------------------------------------------
  // Sessions & Sidebar
  // ------------------------------------------------------------------
  async function loadSessions() {
    try {
      const data = await apiFetch("/api/sessions");
      state.sessions = data.sessions || [];
      renderRecentSessions();
      populateQuizSessionDropdown();
      if (state.view === "learning") renderLearningView();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderRecentSessions() {
    const list = $("recent-sessions-list");
    list.innerHTML = "";
    if (!state.sessions.length) {
      const empty = document.createElement("div");
      empty.className = "sidebar-empty";
      empty.textContent = t("no_sessions_yet", "Your study sessions will appear here.");
      list.appendChild(empty);
      return;
    }

    state.sessions.slice(0, 25).forEach((s) => {
      const item = document.createElement("div");
      item.className = `session-item${state.activeSession && state.activeSession.id === s.id ? " active" : ""}`;

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "session-item-btn";
      btn.addEventListener("click", () => openSession(s.id));

      const title = document.createElement("span");
      title.className = "session-item-title";
      title.textContent = `${s.is_completed ? "✓ " : ""}${s.title || "Study Session"}`;

      const meta = document.createElement("span");
      meta.className = "session-item-meta";
      meta.textContent = `${LANG_NAMES[s.detected_language] || "EN"} · ${s.question_count || 0} Q`;

      btn.appendChild(title);
      btn.appendChild(meta);

      const renameBtn = document.createElement("button");
      renameBtn.type = "button";
      renameBtn.className = "session-rename-btn";
      renameBtn.title = "Rename session";
      renameBtn.setAttribute("aria-label", "Rename session");
      renameBtn.textContent = "✎";
      renameBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        renameSession(s);
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "session-delete-btn";
      delBtn.title = "Delete session";
      delBtn.setAttribute("aria-label", "Delete session");
      delBtn.textContent = "🗑";
      delBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteSession(s.id);
      });

      item.appendChild(btn);
      item.appendChild(renameBtn);
      item.appendChild(delBtn);
      list.appendChild(item);
    });
  }

  function startNewSession() {
    state.activeSession = null;
    state.messages = [];
    state.sessionAttachments = [];
    state.pendingAttachments = [];
    renderAttachmentStrip();
    hideChatError();
    renderMessages();
    renderRecentSessions();
    switchView("tutor");
    $("message-input").focus();
  }

  async function openSession(sessionId) {
    try {
      const data = await apiFetch(`/api/sessions/${sessionId}`);
      state.activeSession = data.session;
      state.messages = data.messages || [];
      state.sessionAttachments = data.attachments || [];
      state.pendingAttachments = [];
      renderAttachmentStrip();
      hideChatError();
      switchView("tutor");
      renderMessages();
      renderRecentSessions();
      scrollToBottom(true);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function deleteSession(sessionId) {
    const ok = await openDialog({
      title: "Delete Study Session?",
      message: "This will delete the conversation and any attached files inside this lesson.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiFetch(`/api/sessions/${sessionId}`, { method: "DELETE" });
      if (state.activeSession && state.activeSession.id === sessionId) {
        state.activeSession = null;
        state.messages = [];
        state.sessionAttachments = [];
        renderAttachmentStrip();
        renderMessages();
      }
      await loadSessions();
      updateTopbar();
      showToast("Session deleted");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function renameSession(session) {
    if (!session) return;
    const nextTitle = await openDialog({
      title: "Rename Lesson",
      message: "Give this study session a clear, memorable name.",
      showInput: true,
      defaultValue: session.title || "",
      confirmLabel: "Save Name",
    });
    if (nextTitle === null) return;
    const trimmed = nextTitle.trim();
    if (!trimmed) {
      showToast("Title cannot be empty.", true);
      return;
    }
    try {
      const data = await apiFetch(`/api/sessions/${session.id}`, {
        method: "PATCH",
        body: JSON.stringify({ title: trimmed }),
      });
      if (state.activeSession && state.activeSession.id === session.id) {
        state.activeSession = data.session;
      }
      await loadSessions();
      updateTopbar();
      showToast("Lesson renamed!");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function toggleSessionComplete(sessionId, currentStatus) {
    try {
      const data = await apiFetch(`/api/sessions/${sessionId}`, {
        method: "PATCH",
        body: JSON.stringify({ is_completed: !currentStatus }),
      });
      if (state.activeSession && state.activeSession.id === sessionId) {
        state.activeSession = data.session;
      }
      await loadSessions();
      updateTopbar();
      showToast(data.session.is_completed ? "Marked lesson as completed!" : "Lesson marked in progress");
    } catch (err) {
      showToast(err.message, true);
    }
  }

  // ------------------------------------------------------------------
  // Chat Rendering & Sending
  // ------------------------------------------------------------------
  function extractFollowUpQuestions(markdown) {
    const text = String(markdown || "").trim();
    if (!text) return [];
    const lines = text.split("\n").map((l) => l.trim()).filter(Boolean);
    const tail = lines.slice(-6);
    const bullets = [];
    for (let i = tail.length - 1; i >= 0; i--) {
      const line = tail[i];
      const match = line.match(/^(?:[-*•]|\d+[\.\)])\s+(.+\?)\s*$/);
      if (match) {
        const q = match[1].replace(/\*\*/g, "").replace(/`/g, "").trim();
        if (q.length >= 8 && q.length <= 180) bullets.unshift(q);
      } else if (bullets.length > 0) {
        break;
      }
    }
    if (bullets.length) return bullets.slice(0, 2);

    // Fallback: check the very last line if it's a standalone question
    const lastLine = (lines[lines.length - 1] || "").replace(/\*\*/g, "").trim();
    if (lastLine.endsWith("?") && lastLine.length >= 12 && lastLine.length <= 180 && !lastLine.startsWith("#")) {
      return [lastLine];
    }
    return [];
  }

  function renderFollowUpSuggestions(lastAssistantMsg) {
    const container = $("messages-container");
    container.querySelectorAll(".suggested-followups").forEach((el) => el.remove());
    if (!lastAssistantMsg || lastAssistantMsg.role !== "assistant" || state.isSending) return;

    const questions = extractFollowUpQuestions(lastAssistantMsg.content);
    if (!questions.length) return;

    const wrap = document.createElement("div");
    wrap.className = "suggested-followups";
    questions.forEach((q) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "suggested-followup-btn";
      btn.innerHTML = `<span>${escapeHtml(q)}</span><span class="sf-arrow" aria-hidden="true">↗</span>`;
      btn.addEventListener("click", () => sendMessage(q));
      wrap.appendChild(btn);
    });
    container.appendChild(wrap);
  }

  function renderMessages() {
    const welcome = $("welcome-screen");
    const container = $("messages-container");
    const followupBar = $("followup-bar");

    if (!state.messages.length) {
      welcome.hidden = false;
      container.hidden = true;
      container.innerHTML = "";
      followupBar.hidden = true;
      updateTopbar();
      return;
    }

    welcome.hidden = true;
    container.hidden = false;
    container.innerHTML = "";

    state.messages.forEach((msg) => {
      container.appendChild(buildMessageElement(msg));
    });

    const last = state.messages[state.messages.length - 1];
    renderFollowUpSuggestions(last);
    followupBar.hidden = !(last && last.role === "assistant" && !state.isSending);
    updateTopbar();
  }

  function buildMessageElement(msg) {
    const row = document.createElement("div");
    row.className = `message-row ${msg.role}`;

    if (msg.role === "user") {
      const wrap = document.createElement("div");
      wrap.className = "user-msg-wrap";

      if (msg.id && msg.id !== "temp-user" && state.activeSession) {
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "edit-msg-btn";
        editBtn.title = "Edit & resend question";
        editBtn.setAttribute("aria-label", "Edit and resend question");
        editBtn.textContent = "✎";
        editBtn.addEventListener("click", () => editAndResendMessage(msg));
        wrap.appendChild(editBtn);
      }

      const bubble = document.createElement("div");
      bubble.className = "user-bubble";
      bubble.textContent = msg.content;
      wrap.appendChild(bubble);
      row.appendChild(wrap);
      return row;
    }

    const avatar = document.createElement("div");
    avatar.className = "avatar avatar-tutor";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = "B";

    const card = document.createElement("div");
    card.className = "message-card";

    // Metadata bar (reply language + adaptive question type + copy button)
    const metaBar = document.createElement("div");
    metaBar.className = "message-meta-bar";

    const badges = document.createElement("div");
    badges.className = "meta-badges";

    const langPill = document.createElement("span");
    langPill.className = "pill pill-accent";
    langPill.textContent = LANG_NAMES[msg.response_language] || "English";
    badges.appendChild(langPill);

    if (msg.question_type && msg.question_type !== "general") {
      const qPill = document.createElement("span");
      qPill.className = "pill pill-subtle";
      qPill.textContent = QTYPE_LABELS[msg.question_type] || msg.question_type;
      badges.appendChild(qPill);
    }

    const actionsWrap = document.createElement("div");
    actionsWrap.className = "msg-actions";

    const listenBtn = document.createElement("button");
    listenBtn.type = "button";
    listenBtn.className = "copy-msg-btn listen-msg-btn";
    listenBtn.title = "Listen to explanation";
    listenBtn.textContent = "🔊 Listen";
    listenBtn.addEventListener("click", () => toggleListenMessage(msg, listenBtn));

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "copy-msg-btn";
    copyBtn.textContent = "Copy";
    copyBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(msg.content);
        copyBtn.textContent = "Copied!";
        setTimeout(() => (copyBtn.textContent = "Copy"), 1500);
      } catch {
        showToast("Could not copy text", true);
      }
    });

    actionsWrap.append(listenBtn, copyBtn);
    metaBar.appendChild(badges);
    metaBar.appendChild(actionsWrap);

    const body = document.createElement("div");
    body.className = "markdown-body";
    body.innerHTML = renderSafeMarkdown(msg.content);

    wireCodeCopyButtons(body);
    highlightCodeBlocks(body);
    renderMermaidDiagrams(body);

    card.appendChild(metaBar);
    card.appendChild(body);
    row.appendChild(avatar);
    row.appendChild(card);
    return row;
  }

  function showChatError(message) {
    $("chat-error-text").textContent = message;
    $("chat-error-banner").hidden = false;
  }

  function hideChatError() {
    $("chat-error-banner").hidden = true;
  }

  function scrollToBottom(force = false) {
    const area = $("chat-scroll-area");
    const nearBottom = area.scrollHeight - area.scrollTop - area.clientHeight < 180;
    if (force || nearBottom) {
      requestAnimationFrame(() => {
        area.scrollTop = area.scrollHeight;
      });
    }
  }

  function autoResizeTextarea() {
    const input = $("message-input");
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  }

  function wireCodeCopyButtons(root) {
    root.querySelectorAll("[data-copy-code]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pre = btn.closest(".code-block-wrap")?.querySelector("code");
        if (!pre) return;
        try {
          await navigator.clipboard.writeText(pre.textContent || "");
          btn.textContent = "Copied!";
          setTimeout(() => (btn.textContent = "Copy"), 1500);
        } catch {
          showToast("Could not copy code", true);
        }
      });
    });
  }

  function setStreamingControls(active) {
    $("send-btn").hidden = active;
    $("send-btn").disabled = active;
    $("stop-btn").hidden = !active;
    $("mic-btn").disabled = active;
  }

  function stopStreamingReply() {
    if (state.streamAbortController) {
      state.streamAbortController.abort();
      state.streamAbortController = null;
    }
  }

  async function editAndResendMessage(msg) {
    if (!state.activeSession || state.isSending || !msg || !msg.id) return;
    const edited = await openDialog({
      title: "Edit & Resend Question",
      message: "Updating this question will replace its answer (and any later turns in this lesson).",
      showInput: true,
      defaultValue: msg.content,
      confirmLabel: "Update & Send",
    });
    if (edited === null) return;
    const trimmed = edited.trim();
    if (!trimmed) {
      showToast("Question cannot be empty.", true);
      return;
    }
    try {
      const data = await apiFetch(`/api/sessions/${state.activeSession.id}/truncate-from`, {
        method: "POST",
        body: JSON.stringify({ message_id: msg.id }),
      });
      state.messages = data.messages || [];
      renderMessages();
      await sendMessage(trimmed);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function regenerateLastReply() {
    if (!state.activeSession || state.isSending) return;
    try {
      const data = await apiFetch(`/api/sessions/${state.activeSession.id}/pop-last`, {
        method: "POST",
      });
      const lastText = data.removed_user_message?.content;
      if (!lastText) return;
      // Refresh local messages to match DB before re-streaming
      const sData = await apiFetch(`/api/sessions/${state.activeSession.id}`);
      state.activeSession = sData.session;
      state.messages = sData.messages || [];
      renderMessages();
      await sendMessage(lastText);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function sendMessage(rawText) {
    const message = (rawText || "").trim();
    if (!message || state.isSending) return;

    hideChatError();
    state.isSending = true;
    state.streamAbortController = new AbortController();
    setStreamingControls(true);
    $("followup-bar").hidden = true;

    // Optimistically show user message in chat immediately
    state.messages.push({ id: "temp-user", role: "user", content: message });
    renderMessages();
    $("typing-indicator").hidden = false;
    scrollToBottom(true);

    $("message-input").value = "";
    localStorage.removeItem("bl_draft");
    autoResizeTextarea();
    $("live-detect-badge").hidden = true;

    let streamCardRow = null;
    let streamBody = null;
    let streamedText = "";
    let renderScheduled = false;

    const ensureStreamCard = (meta) => {
      if (streamCardRow) return;
      $("typing-indicator").hidden = true;
      const tempMsg = {
        id: "temp-assistant",
        role: "assistant",
        content: "",
        response_language: meta?.language_detection?.response_language || "en",
        question_type: meta?.question_type || "general",
      };
      streamCardRow = buildMessageElement(tempMsg);
      streamCardRow.classList.add("streaming");
      streamBody = streamCardRow.querySelector(".markdown-body");
      $("messages-container").appendChild(streamCardRow);
      $("messages-container").hidden = false;
    };

    const scheduleStreamRender = () => {
      if (renderScheduled || !streamBody) return;
      renderScheduled = true;
      requestAnimationFrame(() => {
        renderScheduled = false;
        streamBody.innerHTML = renderSafeMarkdown(streamedText);
        scrollToBottom(false);
      });
    };

    try {
      const resp = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: state.streamAbortController.signal,
        body: JSON.stringify({
          session_id: state.activeSession ? state.activeSession.id : null,
          message,
          response_language: state.responseLanguage,
          attachment_ids: state.pendingAttachments.map((a) => a.id),
        }),
      });

      if (!resp.ok) {
        let errPayload = {};
        try {
          errPayload = await resp.json();
        } catch {
          errPayload = {};
        }
        throw new Error(errPayload.error || `Request failed (${resp.status})`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      let streamDoneData = null;

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        // Process complete SSE frames separated by a blank line
        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";

        for (const frame of frames) {
          if (!frame.trim()) continue;
          let eventName = "message";
          const dataLines = [];
          for (const line of frame.split("\n")) {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
          }
          if (!dataLines.length) continue;
          let data;
          try {
            data = JSON.parse(dataLines.join("\n"));
          } catch {
            continue;
          }

          if (eventName === "meta") {
            ensureStreamCard(data);
          } else if (eventName === "delta") {
            ensureStreamCard(null);
            streamedText += data.content || "";
            scheduleStreamRender();
          } else if (eventName === "done") {
            streamDoneData = data;
          } else if (eventName === "error") {
            throw new Error(data.error || "Streaming error occurred.");
          }
        }
      }

      if (!streamDoneData) {
        throw new Error("Connection closed before the response finished.");
      }

      // Replace optimistic messages with persisted DB records
      state.messages.pop();
      state.activeSession = streamDoneData.session;
      if (Array.isArray(streamDoneData.attachments)) {
        state.sessionAttachments = streamDoneData.attachments;
        state.pendingAttachments = [];
        renderAttachmentStrip();
      }
      state.messages.push(streamDoneData.user_message, streamDoneData.assistant_message);
      $("typing-indicator").hidden = true;
      state.isSending = false;
      state.streamAbortController = null;
      setStreamingControls(false);
      renderMessages();
      scrollToBottom(false);
      if (state.autoSpeak && streamDoneData.assistant_message) {
        const lastListen = $("messages-container").querySelector(".message-row.assistant:last-of-type .listen-msg-btn");
        if (lastListen) toggleListenMessage(streamDoneData.assistant_message, lastListen);
      }
      await loadSessions();
    } catch (err) {
      if (err && err.name === "AbortError") {
        if (streamCardRow) streamCardRow.remove();
        state.messages.pop();
        $("typing-indicator").hidden = true;
        state.isSending = false;
        renderMessages();
        $("message-input").value = message;
        autoResizeTextarea();
        showToast("Generation stopped.");
        return;
      }
      if (streamCardRow) streamCardRow.remove();
      state.messages.pop();
      $("typing-indicator").hidden = true;
      state.isSending = false;
      renderMessages();
      $("message-input").value = message;
      autoResizeTextarea();
      showChatError(err.message);
      scrollToBottom(true);
    } finally {
      state.streamAbortController = null;
      setStreamingControls(false);
      $("message-input").focus();
    }
  }

  // ------------------------------------------------------------------
  // Voice Tutor: Speech-to-Text (Mic) & Text-to-Speech (Listen)
  // ------------------------------------------------------------------
  function stopCurrentAudio() {
    if (state.currentAudio) {
      state.currentAudio.pause();
      state.currentAudio = null;
    }
    if (state.currentListenBtn) {
      state.currentListenBtn.textContent = "🔊 Listen";
      state.currentListenBtn.classList.remove("playing");
      state.currentListenBtn = null;
    }
  }

  function updateVoicePrefUI() {
    const autoBtn = $("auto-speak-btn");
    const paceSel = $("tts-pace-select");
    if (autoBtn) {
      autoBtn.classList.toggle("active", state.autoSpeak);
      autoBtn.textContent = state.autoSpeak ? "🔊 Auto-speak" : "🔇 Auto-speak";
    }
    if (paceSel) {
      paceSel.value = String(state.ttsPace);
    }
  }

  async function toggleListenMessage(msg, btn) {
    if (state.currentListenBtn === btn && state.currentAudio) {
      stopCurrentAudio();
      return;
    }
    stopCurrentAudio();

    btn.disabled = true;
    btn.textContent = "Loading…";
    try {
      const data = await apiFetch("/api/voice/tts", {
        method: "POST",
        body: JSON.stringify({
          text: msg.content,
          language: msg.response_language || "en",
          pace: state.ttsPace,
        }),
      });
      const audio = new Audio(`data:${data.mime_type || "audio/mpeg"};base64,${data.audio_base64}`);
      state.currentAudio = audio;
      state.currentListenBtn = btn;
      btn.disabled = false;
      btn.classList.add("playing");
      btn.textContent = "⏹ Stop";

      audio.addEventListener("ended", stopCurrentAudio);
      audio.addEventListener("error", () => {
        stopCurrentAudio();
        showToast("Could not play audio.", true);
      });
      await audio.play();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "🔊 Listen";
      showToast(err.message, true);
    }
  }

  async function toggleVoiceRecording() {
    const micBtn = $("mic-btn");
    if (state.isRecording && state.mediaRecorder) {
      state.mediaRecorder.stop();
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || !window.MediaRecorder) {
      showToast("Voice recording is not supported in this browser. Try Chrome or Edge.", true);
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const preferredTypes = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
      const mimeType = preferredTypes.find((t) => MediaRecorder.isTypeSupported(t)) || "";
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      state.audioChunks = [];
      state.mediaRecorder = recorder;
      state.isRecording = true;
      micBtn.classList.add("recording");
      micBtn.title = "Stop recording";
      showToast("Listening… click the mic again when finished.");

      recorder.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) state.audioChunks.push(e.data);
      };

      recorder.onstop = async () => {
        stream.getTracks().forEach((tr) => tr.stop());
        state.isRecording = false;
        state.mediaRecorder = null;
        micBtn.classList.remove("recording");
        micBtn.title = "Ask using your voice (English, Telugu, Hindi)";

        const blobType = recorder.mimeType || "audio/webm";
        const ext = blobType.includes("ogg") ? "ogg" : blobType.includes("mp4") ? "mp4" : "webm";
        const blob = new Blob(state.audioChunks, { type: blobType });
        if (blob.size < 400) {
          showToast("Recording was too short. Please try again.", true);
          return;
        }

        micBtn.disabled = true;
        showToast("Transcribing with Sarvam AI…");
        try {
          const fd = new FormData();
          fd.append("audio", blob, `question.${ext}`);
          fd.append("language", state.responseLanguage);
          const resp = await fetch("/api/voice/stt", { method: "POST", body: fd });
          const data = await resp.json();
          if (!resp.ok) throw new Error(data.error || "Could not transcribe audio.");

          const input = $("message-input");
          const current = input.value.trim();
          input.value = current ? `${current} ${data.transcript}` : data.transcript;
          autoResizeTextarea();
          scheduleLanguagePreview();
          input.focus();
          showToast(`Heard (${LANG_NAMES[data.detected_language] || "EN"}): Ready to send!`);
        } catch (err) {
          showToast(err.message, true);
        } finally {
          micBtn.disabled = false;
        }
      };

      recorder.start();
    } catch {
      state.isRecording = false;
      micBtn.classList.remove("recording");
      showToast("Microphone permission denied. Allow mic access in your browser to use voice.", true);
    }
  }

  // Live language detection preview as the student types
  function scheduleLanguagePreview() {
    clearTimeout(state.detectTimer);
    const text = $("message-input").value.trim();
    const badge = $("live-detect-badge");
    if (text.length < 3) {
      badge.hidden = true;
      return;
    }
    state.detectTimer = setTimeout(async () => {
      try {
        const res = await apiFetch("/api/detect-language", {
          method: "POST",
          body: JSON.stringify({
            text,
            response_language: state.responseLanguage,
          }),
        });
        const detectedName = LANG_NAMES[res.detected_language] || "English";
        const replyName = LANG_NAMES[res.response_language] || "English";
        let label = `Detected: ${detectedName}`;
        if (res.is_romanized) label += " (Romanized)";
        else if (res.is_mixed) label += " (Mixed)";
        if (res.response_language !== res.detected_language) {
          label += ` → Reply: ${replyName}`;
        }
        badge.textContent = label;
        badge.hidden = false;
      } catch {
        badge.hidden = true;
      }
    }, 280);
  }

  // ------------------------------------------------------------------
  // My Learning View (with Full-Text Backend Search)
  // ------------------------------------------------------------------
  function scheduleLearningSearch() {
    clearTimeout(state.searchTimer);
    const query = ($("learning-search").value || "").trim();
    if (!query) {
      state.searchSessions = null;
      renderLearningView();
      return;
    }
    state.searchTimer = setTimeout(async () => {
      try {
        const data = await apiFetch(`/api/sessions?q=${encodeURIComponent(query)}`);
        state.searchSessions = data.sessions || [];
        renderLearningView();
      } catch (err) {
        showToast(err.message, true);
      }
    }, 220);
  }

  function renderLearningView() {
    const grid = $("learning-grid");
    const query = ($("learning-search").value || "").trim().toLowerCase();
    const filter = $("learning-filter").value;
    const sourceList = query && state.searchSessions !== null ? state.searchSessions : state.sessions;

    const filtered = sourceList.filter((s) => {
      if (filter === "active" && s.is_completed) return false;
      if (filter === "completed" && !s.is_completed) return false;
      return true;
    });

    grid.innerHTML = "";
    if (!filtered.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.style.gridColumn = "1 / -1";
      empty.textContent = state.sessions.length
        ? "No lessons match your current search or filter."
        : "No lessons yet. Start a conversation in AI Tutor to build your learning library!";
      grid.appendChild(empty);
      return;
    }

    filtered.forEach((s) => {
      const card = document.createElement("article");
      card.className = "lesson-card";

      const head = document.createElement("div");
      head.className = "lesson-card-head";

      const subj = document.createElement("span");
      subj.className = "pill pill-subtle";
      subj.textContent = s.subject || "General";

      const status = document.createElement("span");
      status.className = s.is_completed ? "pill pill-success" : "pill pill-warm";
      status.textContent = s.is_completed ? t("completed_label", "Completed") : "In progress";

      head.appendChild(subj);
      head.appendChild(status);

      const title = document.createElement("h3");
      title.className = "lesson-card-title";
      title.textContent = s.title || "Untitled Lesson";

      const meta = document.createElement("div");
      meta.className = "lesson-card-meta";
      const dateStr = s.updated_at ? new Date(s.updated_at).toLocaleDateString() : "";
      meta.textContent = `${LANG_NAMES[s.detected_language] || "English"} · ${s.question_count || 0} questions · ${dateStr}`;

      const actions = document.createElement("div");
      actions.className = "lesson-card-actions";

      const resumeBtn = document.createElement("button");
      resumeBtn.className = "btn btn-primary btn-sm";
      resumeBtn.textContent = "Resume";
      resumeBtn.addEventListener("click", () => openSession(s.id));

      const completeBtn = document.createElement("button");
      completeBtn.className = "btn btn-outline btn-sm";
      completeBtn.textContent = s.is_completed ? "Undo" : "Complete";
      completeBtn.addEventListener("click", () => toggleSessionComplete(s.id, s.is_completed));

      const renameBtn = document.createElement("button");
      renameBtn.className = "btn btn-outline btn-sm";
      renameBtn.textContent = "Rename";
      renameBtn.addEventListener("click", () => renameSession(s));

      const quizBtn = document.createElement("button");
      quizBtn.className = "btn btn-outline btn-sm";
      quizBtn.textContent = "Quiz";
      quizBtn.addEventListener("click", () => openQuizForSession(s));

      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger-ghost btn-sm";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", () => deleteSession(s.id));

      actions.append(resumeBtn, completeBtn, renameBtn, quizBtn, delBtn);
      card.append(head, title, meta, actions);
      grid.appendChild(card);
    });
  }

  // ------------------------------------------------------------------
  // Quiz & Practice View
  // ------------------------------------------------------------------
  function populateQuizSessionDropdown() {
    const sel = $("quiz-session-select");
    const current = sel.value;
    sel.innerHTML = `<option value="">— Any topic —</option>`;
    state.sessions.forEach((s) => {
      const opt = document.createElement("option");
      opt.value = s.id;
      opt.textContent = s.title || s.topic || "Study Session";
      sel.appendChild(opt);
    });
    if (current) sel.value = current;
  }

  function openQuizForSession(session) {
    if (!session) return;
    switchView("quiz");
    $("quiz-topic-input").value = session.topic || session.title || "";
    $("quiz-session-select").value = session.id;
    $("quiz-language-select").value =
      session.response_language === "auto"
        ? session.detected_language || "en"
        : session.response_language;
  }

  async function loadQuizzes() {
    try {
      const data = await apiFetch("/api/quizzes");
      state.quizzes = data.quizzes || [];
      renderSavedQuizzes();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderSavedQuizzes() {
    const list = $("saved-quizzes-list");
    list.innerHTML = "";
    if (!state.quizzes.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state-compact";
      empty.textContent = "No quizzes generated yet. Create one using the form!";
      list.appendChild(empty);
      return;
    }

    state.quizzes.forEach((q) => {
      const row = document.createElement("div");
      row.className = "saved-quiz-row";

      const info = document.createElement("div");
      info.className = "saved-quiz-info";
      const best = q.best_percentage !== null ? ` · Best: ${q.best_percentage}%` : "";
      info.innerHTML = `<strong>${escapeHtml(q.topic)}</strong><span>${escapeHtml(
        LANG_NAMES[q.language] || q.language
      )} · ${escapeHtml(q.quiz_type.toUpperCase())} · ${q.question_count} Q · ${escapeHtml(
        q.difficulty
      )}${best}</span>`;

      const openBtn = document.createElement("button");
      openBtn.className = "btn btn-outline btn-sm";
      openBtn.textContent = q.attempt_count > 0 ? "Retake" : "Start";
      openBtn.addEventListener("click", () => loadQuizById(q.id));

      row.append(info, openBtn);
      list.appendChild(row);
    });
  }

  async function loadQuizById(quizId) {
    try {
      const data = await apiFetch(`/api/quizzes/${quizId}`);
      state.activeQuiz = data.quiz;
      renderActiveQuiz(null);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function handleGenerateQuiz(e) {
    e.preventDefault();
    const errBox = $("quiz-error-banner");
    errBox.hidden = true;

    const btn = $("generate-quiz-btn");
    const topic = $("quiz-topic-input").value.trim();
    if (!topic) {
      errBox.textContent = "Please enter a topic for the quiz.";
      errBox.hidden = false;
      return;
    }

    btn.disabled = true;
    const origText = btn.textContent;
    btn.textContent = "Generating quiz…";

    try {
      const data = await apiFetch("/api/quizzes/generate", {
        method: "POST",
        body: JSON.stringify({
          topic,
          session_id: $("quiz-session-select").value || null,
          language: $("quiz-language-select").value,
          quiz_type: $("quiz-type-select").value,
          difficulty: $("quiz-difficulty-select").value,
          num_questions: Number($("quiz-count-select").value),
        }),
      });
      state.activeQuiz = data.quiz;
      renderActiveQuiz(null);
      await loadQuizzes();
      showToast("Quiz ready!");
    } catch (err) {
      errBox.textContent = err.message;
      errBox.hidden = false;
    } finally {
      btn.disabled = false;
      btn.textContent = origText;
    }
  }

  function renderActiveQuiz(graded) {
    const panel = $("active-quiz-panel");
    const quiz = state.activeQuiz;
    if (!quiz) {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    panel.innerHTML = "";

    const header = document.createElement("div");
    header.className = "quiz-header-bar";
    header.innerHTML = `<div><h3 class="panel-title" style="margin:0">${escapeHtml(
      quiz.topic
    )}</h3><span class="lesson-card-meta">${escapeHtml(
      LANG_NAMES[quiz.language] || quiz.language
    )} · ${escapeHtml(quiz.difficulty)} · ${quiz.questions.length} questions</span></div>`;

    const headBtns = document.createElement("div");
    headBtns.style.display = "flex";
    headBtns.style.gap = "6px";

    const shareQuizBtn = document.createElement("button");
    shareQuizBtn.className = "btn btn-outline btn-sm";
    shareQuizBtn.textContent = "Share";
    shareQuizBtn.addEventListener("click", () => shareQuizById(quiz));

    const closeBtn = document.createElement("button");
    closeBtn.className = "btn btn-outline btn-sm";
    closeBtn.textContent = "Close";
    closeBtn.addEventListener("click", () => {
      state.activeQuiz = null;
      panel.hidden = true;
    });
    headBtns.append(shareQuizBtn, closeBtn);
    header.appendChild(headBtns);
    panel.appendChild(header);

    if (graded && graded.attempt) {
      const banner = document.createElement("div");
      banner.className = "quiz-score-banner";
      banner.innerHTML = `<span>Score: ${graded.attempt.score} / ${graded.attempt.total} (${graded.attempt.percentage}%)</span>`;
      const retryBtn = document.createElement("button");
      retryBtn.className = "btn btn-primary btn-sm";
      retryBtn.textContent = "Try Again";
      retryBtn.addEventListener("click", () => renderActiveQuiz(null));
      banner.appendChild(retryBtn);
      panel.appendChild(banner);
    }

    const resultMap = {};
    if (graded && graded.results) {
      graded.results.forEach((r) => (resultMap[String(r.id)] = r));
    }

    const form = document.createElement("form");
    quiz.questions.forEach((q, idx) => {
      const card = document.createElement("div");
      card.className = "quiz-question-card";

      const qTitle = document.createElement("p");
      qTitle.className = "quiz-question-text";
      qTitle.textContent = `${idx + 1}. ${q.question}`;
      card.appendChild(qTitle);

      const res = resultMap[String(q.id)];

      if (q.type === "mcq") {
        const optsWrap = document.createElement("div");
        optsWrap.className = "quiz-options";
        (q.options || []).forEach((optText, oIdx) => {
          const label = document.createElement("label");
          label.className = "quiz-option";
          if (res) {
            if (oIdx === res.correct_index) label.classList.add("correct");
            else if (oIdx === res.selected_index && !res.is_correct) label.classList.add("wrong");
          }

          const radio = document.createElement("input");
          radio.type = "radio";
          radio.name = `q_${q.id}`;
          radio.value = String(oIdx);
          if (res) {
            radio.disabled = true;
            if (res.selected_index === oIdx) radio.checked = true;
          }

          const span = document.createElement("span");
          span.textContent = optText;
          label.append(radio, span);
          optsWrap.appendChild(label);
        });
        card.appendChild(optsWrap);
      } else {
        const ta = document.createElement("textarea");
        ta.className = "textarea-control";
        ta.name = `q_${q.id}`;
        ta.placeholder = "Write your answer here…";
        if (res) {
          ta.disabled = true;
          ta.value = res.user_answer || "";
        }
        card.appendChild(ta);
      }

      if (res) {
        const fb = document.createElement("div");
        fb.className = "quiz-feedback";
        const parts = [];
        if (q.type === "short") {
          parts.push(`<strong>Points: ${res.score} / 1</strong>`);
          if (res.feedback) parts.push(escapeHtml(res.feedback));
          if (res.sample_answer) {
            parts.push(`<strong>Sample Answer:</strong> ${escapeHtml(res.sample_answer)}`);
          }
        } else {
          parts.push(res.is_correct ? "<strong>✓ Correct!</strong>" : "<strong>✗ Incorrect</strong>");
        }
        if (res.explanation) {
          parts.push(`<em>${escapeHtml(res.explanation)}</em>`);
        }
        fb.innerHTML = parts.join("<br>");
        card.appendChild(fb);
      }

      form.appendChild(card);
    });

    if (!graded) {
      const submitBtn = document.createElement("button");
      submitBtn.type = "submit";
      submitBtn.className = "btn btn-primary btn-block";
      submitBtn.textContent = "Submit Quiz & Check Answers";
      form.appendChild(submitBtn);

      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const answers = {};
        quiz.questions.forEach((q) => {
          const el = form.elements[`q_${q.id}`];
          if (!el) return;
          answers[String(q.id)] = el.value;
        });

        submitBtn.disabled = true;
        submitBtn.textContent = "Grading…";
        try {
          const res = await apiFetch(`/api/quizzes/${quiz.id}/submit`, {
            method: "POST",
            body: JSON.stringify({ answers, use_ai_grading: true }),
          });
          renderActiveQuiz(res);
          await loadQuizzes();
          const fcNote = res.flashcards_created > 0
            ? ` · ${res.flashcards_created} revision flashcard${res.flashcards_created === 1 ? "" : "s"} saved!`
            : "";
          showToast(`Quiz graded: ${res.attempt.percentage}%${fcNote}`);
        } catch (err) {
          showToast(err.message, true);
          submitBtn.disabled = false;
          submitBtn.textContent = "Submit Quiz & Check Answers";
        }
      });
    }

    panel.appendChild(form);
    panel.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ------------------------------------------------------------------
  // Progress Dashboard (Strictly REAL SQLite stats)
  // ------------------------------------------------------------------
  async function loadProgress() {
    try {
      const p = await apiFetch("/api/progress");
      $("kpi-topics").textContent = p.topics_studied_count ?? 0;
      $("kpi-questions").textContent = p.total_questions ?? 0;
      $("kpi-completed").textContent = p.completed_lessons ?? 0;
      $("kpi-quiz-avg").textContent =
        p.quiz_stats && p.quiz_stats.average_percentage !== null
          ? `${p.quiz_stats.average_percentage}%`
          : "—";

      // 7-day activity chart
      const chart = $("activity-chart");
      chart.innerHTML = "";
      const activity = p.daily_activity || [];
      const maxQ = Math.max(1, ...activity.map((d) => d.questions));
      activity.forEach((d) => {
        const col = document.createElement("div");
        col.className = "activity-col";
        const pct = Math.round((d.questions / maxQ) * 100);
        col.innerHTML =
          `<div class="activity-count">${d.questions > 0 ? d.questions : ""}</div>` +
          `<div class="activity-bar-wrap"><div class="activity-bar" style="height:${d.questions > 0 ? Math.max(8, pct) : 0}%"></div></div>` +
          `<div class="activity-day">${escapeHtml(d.label)}</div>`;
        chart.appendChild(col);
      });

      // Subjects
      const subjList = $("subjects-list");
      subjList.innerHTML = "";
      if (!p.recent_subjects || !p.recent_subjects.length) {
        subjList.innerHTML = `<div class="empty-state-compact">Ask a question in AI Tutor to start tracking subjects.</div>`;
      } else {
        const maxS = Math.max(1, ...p.recent_subjects.map((s) => s.session_count));
        p.recent_subjects.forEach((s) => {
          const item = document.createElement("div");
          const width = Math.round((s.session_count / maxS) * 100);
          item.innerHTML =
            `<div class="breakdown-row"><strong>${escapeHtml(s.subject)}</strong><span>${s.session_count} lesson${s.session_count === 1 ? "" : "s"} (${s.completed_count} done)</span></div>` +
            `<div class="breakdown-bar-track"><div class="breakdown-bar-fill" style="width:${width}%"></div></div>`;
          subjList.appendChild(item);
        });
      }

      // Question types & Languages
      const bp = $("breakdown-panel");
      bp.innerHTML = "";
      const makeCol = (title, obj, labelMap) => {
        const col = document.createElement("div");
        col.innerHTML = `<div class="field-label">${escapeHtml(title)}</div>`;
        const entries = Object.entries(obj || {});
        if (!entries.length) {
          col.innerHTML += `<div class="lesson-card-meta">No data yet.</div>`;
        } else {
          entries.forEach(([k, v]) => {
            const row = document.createElement("div");
            row.className = "breakdown-row";
            row.style.marginBottom = "6px";
            row.innerHTML = `<span>${escapeHtml(labelMap[k] || k)}</span><strong>${v}</strong>`;
            col.appendChild(row);
          });
        }
        return col;
      };
      bp.appendChild(makeCol("Question Types", p.question_type_breakdown, QTYPE_LABELS));
      bp.appendChild(makeCol("Reply Languages", p.language_breakdown, LANG_NAMES));

      // Recent quiz attempts
      const attList = $("quiz-attempts-list");
      attList.innerHTML = "";
      const attempts = (p.quiz_stats && p.quiz_stats.recent_attempts) || [];
      if (!attempts.length) {
        attList.innerHTML = `<div class="empty-state-compact">Complete a quiz to track your scores here.</div>`;
      } else {
        attempts.forEach((a) => {
          const row = document.createElement("div");
          row.className = "breakdown-row";
          row.innerHTML = `<div><strong>${escapeHtml(a.topic)}</strong><div class="lesson-card-meta">${escapeHtml(
            LANG_NAMES[a.language] || a.language
          )} · ${escapeHtml(a.difficulty)}</div></div><span class="pill ${
            a.percentage >= 70 ? "pill-success" : "pill-warm"
          }">${a.score}/${a.total} (${a.percentage}%)</span>`;
          attList.appendChild(row);
        });
      }

      // Real study streak badge + Revision Flashcards
      const streakBadge = $("streak-badge");
      if (p.streak_days && p.streak_days > 0) {
        streakBadge.textContent = `🔥 ${p.streak_days}-day streak`;
        streakBadge.hidden = false;
      } else {
        streakBadge.hidden = true;
      }
      await loadFlashcards();
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function loadFlashcards() {
    const grid = $("flashcards-grid");
    if (!grid) return;
    try {
      const data = await apiFetch("/api/flashcards");
      const cards = data.flashcards || [];
      grid.innerHTML = "";
      if (!cards.length) {
        grid.innerHTML = `<div class="empty-state-compact" style="grid-column:1/-1;">Missed quiz questions automatically become revision flashcards here.</div>`;
        return;
      }
      cards.forEach((card) => {
        const el = document.createElement("article");
        el.className = `flashcard${card.mastered ? " mastered" : ""}`;

        let flipped = false;
        const body = document.createElement("div");
        body.className = "flashcard-body";
        const renderSide = () => {
          body.innerHTML =
            `<div class="flashcard-side-label">${flipped ? "Answer (tap to flip)" : `Question · ${escapeHtml(card.topic)} (tap to reveal)`}</div>` +
            `<div>${escapeHtml(flipped ? card.back : card.front)}</div>`;
        };
        renderSide();
        body.addEventListener("click", () => {
          flipped = !flipped;
          renderSide();
        });

        const actions = document.createElement("div");
        actions.className = "flashcard-actions";
        const masterBtn = document.createElement("button");
        masterBtn.className = "btn btn-outline btn-sm";
        masterBtn.textContent = card.mastered ? "Unmark" : "✓ Got it";
        masterBtn.addEventListener("click", async () => {
          await apiFetch(`/api/flashcards/${card.id}`, {
            method: "PATCH",
            body: JSON.stringify({ mastered: !card.mastered }),
          });
          await loadFlashcards();
        });
        const delBtn = document.createElement("button");
        delBtn.className = "btn btn-danger-ghost btn-sm";
        delBtn.textContent = "Remove";
        delBtn.addEventListener("click", async () => {
          await apiFetch(`/api/flashcards/${card.id}`, { method: "DELETE" });
          await loadFlashcards();
        });
        actions.append(masterBtn, delBtn);
        el.append(body, actions);
        grid.appendChild(el);
      });
    } catch {
      grid.innerHTML = `<div class="empty-state-compact" style="grid-column:1/-1;">Could not load flashcards right now.</div>`;
    }
  }

  // ------------------------------------------------------------------
  // Event Wiring & Init
  // ------------------------------------------------------------------
  function bindEvents() {
    // Navigation
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    $("new-session-btn").addEventListener("click", startNewSession);
    $("sidebar-open-btn").addEventListener("click", openMobileSidebar);
    $("sidebar-close-btn").addEventListener("click", closeMobileSidebar);
    $("sidebar-backdrop").addEventListener("click", closeMobileSidebar);

    // Language & Theme selectors
    $("ui-language-select").addEventListener("change", (e) => {
      applyUiLanguage(e.target.value);
    });
    $("theme-toggle-btn").addEventListener("click", () => {
      applyTheme(state.theme === "dark" ? "light" : "dark");
    });

    $("response-language-select").value = state.responseLanguage;
    $("response-language-select").addEventListener("change", (e) => {
      state.responseLanguage = e.target.value;
      localStorage.setItem("bl_reply_lang", state.responseLanguage);
      scheduleLanguagePreview();
    });

    // Session header actions
    $("mark-complete-btn").addEventListener("click", () => {
      if (state.activeSession) {
        toggleSessionComplete(state.activeSession.id, state.activeSession.is_completed);
      }
    });
    $("quiz-session-btn").addEventListener("click", () => {
      if (state.activeSession) openQuizForSession(state.activeSession);
    });
    $("export-notes-btn").addEventListener("click", (e) => {
      e.stopPropagation();
      const dd = $("export-dropdown");
      const open = dd.hidden;
      dd.hidden = !open;
      $("export-notes-btn").setAttribute("aria-expanded", String(open));
    });
    $("export-study-guide-btn").addEventListener("click", () => {
      closeExportMenu();
      generatePdfStudyGuide();
    });
    $("share-study-guide-btn").addEventListener("click", () => {
      closeExportMenu();
      shareCurrentStudyGuide();
    });
    $("tab-login-btn").addEventListener("click", () => showAuthOverlay("login"));
    $("tab-register-btn").addEventListener("click", () => showAuthOverlay("register"));
    $("auth-form").addEventListener("submit", handleAuthSubmit);
    $("open-profile-btn").addEventListener("click", () => openProfileModal(false));
    $("profile-close-btn").addEventListener("click", () => ($("profile-modal").hidden = true));
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !$("profile-modal").hidden) {
        $("profile-modal").hidden = true;
      }
    });
    $("profile-form").addEventListener("submit", handleSaveProfile);
    $("logout-btn").addEventListener("click", handleLogout);
    $("delete-account-btn").addEventListener("click", handleDeleteAccount);
    $("export-md-btn").addEventListener("click", () => {
      closeExportMenu();
      exportSessionMarkdown();
    });
    $("export-pdf-btn").addEventListener("click", () => {
      closeExportMenu();
      window.print();
    });
    document.addEventListener("click", (e) => {
      if (!e.target.closest("#export-menu-wrap")) closeExportMenu();
    });

    // Quick follow-up chips
    document.querySelectorAll(".followup-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        if (chip.dataset.action === "quiz" && state.activeSession) {
          openQuizForSession(state.activeSession);
          return;
        }
        if (chip.dataset.action === "regenerate") {
          regenerateLastReply();
          return;
        }
        sendMessage(chip.dataset.followup);
      });
    });

    // Chat composer (with draft persistence in localStorage)
    const input = $("message-input");
    const savedDraft = localStorage.getItem("bl_draft");
    if (savedDraft) {
      input.value = savedDraft;
      autoResizeTextarea();
    }
    input.addEventListener("input", () => {
      localStorage.setItem("bl_draft", input.value);
      autoResizeTextarea();
      scheduleLanguagePreview();
    });
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage(input.value);
      }
    });
    $("chat-form").addEventListener("submit", (e) => {
      e.preventDefault();
      sendMessage(input.value);
    });
    $("stop-btn").addEventListener("click", stopStreamingReply);
    $("auto-speak-btn").addEventListener("click", () => {
      state.autoSpeak = !state.autoSpeak;
      localStorage.setItem("bl_auto_speak", state.autoSpeak ? "1" : "0");
      updateVoicePrefUI();
      showToast(state.autoSpeak ? "Auto-speak enabled for new replies." : "Auto-speak turned off.");
    });
    $("tts-pace-select").addEventListener("change", (e) => {
      state.ttsPace = Number(e.target.value) || 1;
      localStorage.setItem("bl_tts_pace", String(state.ttsPace));
    });
    $("attach-btn").addEventListener("click", () => $("file-upload-input").click());
    $("file-upload-input").addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) handleFileUpload(file);
    });
    $("mic-btn").addEventListener("click", toggleVoiceRecording);
    $("chat-error-dismiss").addEventListener("click", hideChatError);

    // My Learning filters (full-text backend search)
    $("learning-search").addEventListener("input", scheduleLearningSearch);
    $("learning-filter").addEventListener("change", renderLearningView);

    // Quiz form & auto-fill topic from session
    $("quiz-session-select").addEventListener("change", (e) => {
      const sid = e.target.value;
      const found = state.sessions.find((s) => s.id === sid);
      if (found && !$("quiz-topic-input").value.trim()) {
        $("quiz-topic-input").value = found.topic || found.title || "";
      }
    });
    $("quiz-form").addEventListener("submit", handleGenerateQuiz);

    // Progress refresh
    $("refresh-progress-btn").addEventListener("click", loadProgress);
  }

  async function init() {
    configureMarked();
    applyTheme(state.theme);
    updateVoicePrefUI();
    setStreamingControls(false);
    bindEvents();
    applyUiLanguage(state.uiLanguage);

    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/static/sw.js").catch(() => {});
    }

    await checkHealth();
    const authed = await checkAuth();
    if (authed) {
      await loadSessions();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
