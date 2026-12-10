// Simkl Taste & Recommendation Engine - Frontend Application
document.addEventListener("DOMContentLoaded", () => {
  // App State
  const state = {
    runs: [],
    currentRun: null,
    recommendations: [],
    filters: {
      type: "all",
      status: "all",
    },
    activeProfile: null,
    languages: [],
    currentLang: localStorage.getItem("movie_recommend_lang") || "pl",
    translations: {},
    activePollTimer: null,
    pollAbortController: null,
    activePollingRunId: null,
  };

  // DOM Elements
  const langSelect = document.getElementById("lang-select");
  const runActiveLangLabel = document.getElementById("run-active-lang-label");
  const profilePillText = document.getElementById("profile-pill-text");
  const profileStatusDot = document.getElementById("profile-status-dot");
  const btnProfile = document.getElementById("btn-profile");
  const btnMobileMenu = document.getElementById("btn-mobile-menu");
  const headerUtils = document.getElementById("header-utils");
  const btnToggleSummary = document.getElementById("btn-toggle-summary");
  const runSummaryBox = document.getElementById("run-summary-box");
  const modalProfile = document.getElementById("modal-profile");
  const profileContentContainer = document.getElementById("profile-content-container");
  const btnGenerateProfile = document.getElementById("btn-generate-profile");
  const runSelect = document.getElementById("run-select");
  const runMetaStatus = document.getElementById("run-meta-status");
  const summaryMeta = document.getElementById("summary-meta");
  const summaryText = document.getElementById("summary-text");
  const recsContainer = document.getElementById("recommendations-container");
  const approvalBar = document.getElementById("approval-bar");
  const approvedCountText = document.getElementById("approved-count-text");
  const btnSubmitApprove = document.getElementById("btn-submit-approve");
  const btnSync = document.getElementById("btn-sync");
  const btnNewRun = document.getElementById("btn-new-run");
  const btnHistory = document.getElementById("btn-history");
  const btnAiSettings = document.getElementById("btn-ai-settings");
  const modalNewRun = document.getElementById("modal-new-run");
  const modalHistory = document.getElementById("modal-history");
  const modalAiSettings = document.getElementById("modal-ai-settings");
  const formAiSettings = document.getElementById("form-ai-settings");
  const aiProviderSelect = document.getElementById("ai-provider");
  const aiBaseUrlGroup = document.getElementById("ai-base-url-group");
  const aiBaseUrlInput = document.getElementById("ai-base-url");
  const aiApiKeyInput = document.getElementById("ai-api-key");
  const aiApiKeyStatus = document.getElementById("ai-api-key-status");
  const aiClearApiKey = document.getElementById("ai-clear-api-key");
  const aiModelSelect = document.getElementById("ai-model-select");
  const aiModelInput = document.getElementById("ai-model-input");
  const btnFetchModels = document.getElementById("btn-fetch-models");
  const aiTimeoutInput = document.getElementById("ai-timeout");
  const aiTestResult = document.getElementById("ai-test-result");
  const btnTestAi = document.getElementById("btn-test-ai");
  const btnSaveAi = document.getElementById("btn-save-ai");
  const formNewRun = document.getElementById("form-new-run");
  const historyTableContainer = document.getElementById("history-table-container");
  const toastContainer = document.getElementById("toast-container");
  const fallbackBanner = document.getElementById("fallback-banner");
  const runFiltersBadge = document.getElementById("run-filters-badge");
  const generationProgress = document.getElementById("generation-progress");
  const generationProgressPercent = document.getElementById("generation-progress-percent");
  const generationProgressBar = document.getElementById("generation-progress-bar");
  const generationProgressDetail = document.getElementById("generation-progress-detail");

  // Translation helper
  function t(key, fallback = "") {
    return state.translations?.ui?.[key] || fallback;
  }

  // Helper: Toast Notifications
  function showToast(message, type = "info") {
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    const iconSvg =
      type === "success"
        ? `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>`
        : type === "error"
        ? `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#f43f5e" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>`
        : `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#6366f1" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="16" x2="12" y2="12"></line><line x1="12" y1="8" x2="12.01" y2="8"></line></svg>`;
    toast.innerHTML = `${iconSvg} <div>${message}</div>`;
    toastContainer.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(-10px)";
      setTimeout(() => toast.remove(), 300);
    }, 4000);
  }

  // API helper
  async function api(path, options = {}) {
    const headers = {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    };
    const controller = new AbortController();
    const timeoutMs = options.timeoutMs || 90000;
    const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
    if (options.signal) {
      if (options.signal.aborted) {
        controller.abort();
      } else {
        options.signal.addEventListener("abort", () => controller.abort(), { once: true });
      }
    }

    try {
      const resp = await fetch(path, {
        ...options,
        headers,
        signal: controller.signal,
      });
      clearTimeout(timeoutId);
      if (!resp.ok) {
        let errData = {};
        try {
          errData = await resp.json();
        } catch (_) {}
        const msg = errData.message || `Server error (HTTP ${resp.status})`;
        throw new Error(msg);
      }
      if (resp.status === 204) return null;
      return await resp.json();
    } catch (err) {
      clearTimeout(timeoutId);
      if (err.name === "AbortError") {
        throw new Error(t("error_timeout", "Przekroczono limit czasu żądania (timeout). Spróbuj ponownie za chwilę."));
      }
      console.error(`API Error on ${path}:`, err);
      throw err;
    }
  }

  // i18n: Load available languages and initialize active language
  async function initLanguages() {
    try {
      const langs = await api("/api/v1/languages");
      state.languages = langs || [];

      // Check if stored language is supported, fallback to first available
      const langCodes = state.languages.map((l) => l.code);
      if (!langCodes.includes(state.currentLang)) {
        state.currentLang = langCodes.includes("pl") ? "pl" : langCodes[0] || "pl";
      }

      // Populate language selector in header (clean code format without flag emoji)
      if (langSelect) {
        langSelect.innerHTML = state.languages
          .map((l) => `<option value="${l.code}" title="${l.name}">${l.code.toUpperCase()}</option>`)
          .join("");
        langSelect.value = state.currentLang;
      }

      // Fetch dictionary for current language
      await applyLanguage(state.currentLang);
    } catch (err) {
      console.error("Failed to initialize languages:", err);
    }
  }

  // i18n: Fetch dictionary and update UI strings
  async function applyLanguage(code) {
    try {
      const data = await api(`/api/v1/languages/${code}`);
      state.translations = data;
      state.currentLang = code;
      localStorage.setItem("movie_recommend_lang", code);
      document.documentElement.lang = code;

      if (langSelect && langSelect.value !== code) {
        langSelect.value = code;
      }

      if (runActiveLangLabel) {
        const langObj = state.languages.find((l) => l.code === code);
        const name = langObj ? langObj.name : code;
        runActiveLangLabel.textContent = `${name} (${code.toUpperCase()})`;
      }

      // Update static elements with data-i18n attribute
      document.querySelectorAll("[data-i18n]").forEach((el) => {
        const key = el.getAttribute("data-i18n");
        const val = t(key);
        if (val) {
          el.textContent = val;
        }
      });

      document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
        const key = el.getAttribute("data-i18n-placeholder");
        const val = t(key);
        if (val) {
          el.setAttribute("placeholder", val);
        }
      });

      // Update dynamic UI parts
      updateProfilePill();

      updateApprovalBar();
      if (state.recommendations && state.recommendations.length > 0) {
        renderRecommendations();
      }
    } catch (err) {
      console.error(`Failed to apply language ${code}:`, err);
    }
  }

  // Initial Load
  async function init() {
    await initLanguages();
    await Promise.all([loadProfile(), loadRuns()]);
  }

  function updateProfilePill() {
    if (!profilePillText) return;
    if (state.activeProfile) {
      const label = state.currentLang === "en" ? "Taste" : "Gust";
      profilePillText.textContent = `${label}: ${state.activeProfile.version}`;
      if (profileStatusDot) profileStatusDot.classList.add("active");
    } else {
      profilePillText.textContent = t("profile_none", "Brak profilu");
      if (profileStatusDot) profileStatusDot.classList.remove("active");
    }
  }

  // Load Active Taste Profile
  async function loadProfile() {
    try {
      const data = await api("/api/profile");
      state.activeProfile = data;
    } catch (err) {
      state.activeProfile = null;
    }
    updateProfilePill();
  }

  // Load All Recommendation Runs
  async function loadRuns() {
    try {
      const runs = await api("/api/recommendation-runs?limit=30");
      state.runs = runs;
      runSelect.innerHTML = "";

      if (!runs || runs.length === 0) {
        updateFallbackBanner(null);
        runSelect.innerHTML = `<option value="">${t("run_select_empty", "Brak wygenerowanych edycji")}</option>`;
        recsContainer.innerHTML = `
          <div class="empty-state">
            <span style="font-size: 3rem;">🎬</span>
            <h3>${t("no_recommendations", "Brak rekomendacji")}</h3>
            <p>${t("run_summary_empty", "Nie wygenerowano jeszcze żadnej edycji. Kliknij 'Nowa Edycja', aby stworzyć pierwsze propozycje.")}</p>
          </div>
        `;
        return;
      }

      runs.forEach((r) => {
        const opt = document.createElement("option");
        opt.value = r.id;
        const localeCode = state.currentLang === "en" ? "en-US" : "pl-PL";
        const dateStr = new Date(r.created_at).toLocaleString(localeCode, {
          day: "2-digit",
          month: "2-digit",
          year: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        });
        opt.textContent = `Edycja #${r.id} (${dateStr}) - ${r.status.toUpperCase()}`;
        runSelect.appendChild(opt);
      });

      // Load latest run automatically
      const latestRunId = runs[0].id;
      runSelect.value = latestRunId;
      await loadRunDetails(latestRunId);
    } catch (err) {
      showToast(`Error loading runs: ${err.message}`, "error");
    }
  }

  function updateFallbackBanner(run) {
    if (!fallbackBanner) return;
    fallbackBanner.classList.toggle("hidden", !run || !run.is_fallback);
  }

  function updateRunFiltersBadge(run) {
    if (!runFiltersBadge) return;
    const params = (run && run.parameters) || {};
    const chips = [];

    if (params.mood_prompt && String(params.mood_prompt).trim()) {
      chips.push(`"${String(params.mood_prompt).trim()}"`);
    }
    if (params.media_type === "movie") {
      chips.push(t("tonight_media_movie", "Tylko filmy"));
    } else if (params.media_type === "show") {
      chips.push(t("tonight_media_show", "Tylko seriale"));
    }
    if (params.max_runtime_minutes) {
      chips.push(`≤ ${params.max_runtime_minutes} min`);
    }
    if (params.year_min || params.year_max) {
      const from = params.year_min || "…";
      const to = params.year_max || "…";
      chips.push(`${from}–${to}`);
    }

    runFiltersBadge.innerHTML = "";
    if (chips.length === 0) {
      runFiltersBadge.classList.add("hidden");
      return;
    }

    const prefix = document.createElement("span");
    prefix.className = "run-filters-prefix";
    prefix.textContent = `${t("tonight_badge_prefix", "Na dziś wieczór")}:`;
    runFiltersBadge.appendChild(prefix);

    chips.forEach((label) => {
      const chip = document.createElement("span");
      chip.className = "run-filter-chip";
      chip.textContent = label;
      runFiltersBadge.appendChild(chip);
    });

    runFiltersBadge.classList.remove("hidden");
  }

  function hideGenerationProgress() {
    if (!generationProgress) return;
    generationProgress.classList.add("hidden");
  }

  function updateGenerationProgress(run) {
    if (!generationProgress || !run) return;
    generationProgress.classList.remove("hidden");

    const total = run.progress_total || 3;
    const step = run.progress_step || 0;
    const percent = run.status === "completed" ? 100 : Math.min(100, Math.round((step / total) * 100));

    if (generationProgressPercent) {
      generationProgressPercent.textContent = `${percent}%`;
    }
    if (generationProgressBar) {
      generationProgressBar.style.width = `${percent}%`;
    }
    if (generationProgressDetail) {
      if (run.status === "failed") {
        generationProgressDetail.textContent = run.summary || t("progress_failed", "Generowanie edycji nie powiodło się.");
      } else if (step >= 1 && step <= total) {
        generationProgressDetail.textContent = t(`progress_step_${step}`, run.progress_message || "");
      } else {
        generationProgressDetail.textContent = run.progress_message || t("progress_generating_title", "Generowanie nowej edycji...");
      }
    }

    generationProgress.querySelectorAll(".progress-step[data-step]").forEach((stepEl) => {
      const stepNum = Number(stepEl.dataset.step);
      stepEl.classList.remove("is-active", "is-done", "is-error");
      if (run.status === "failed") {
        if (stepNum < step) {
          stepEl.classList.add("is-done");
        } else if (stepNum === (step || 1)) {
          stepEl.classList.add("is-error");
        }
      } else if (run.status === "completed") {
        stepEl.classList.add("is-done");
      } else {
        if (stepNum < step) {
          stepEl.classList.add("is-done");
        } else if (stepNum === step) {
          stepEl.classList.add("is-active");
        }
      }
    });
  }

  function stopPolling() {
    if (state.activePollTimer) {
      clearTimeout(state.activePollTimer);
      state.activePollTimer = null;
    }
    if (state.pollAbortController) {
      state.pollAbortController.abort();
      state.pollAbortController = null;
    }
    state.activePollingRunId = null;
  }

  function startPollingRun(runId) {
    stopPolling();
    state.activePollingRunId = runId;
    const startedAt = Date.now();
    const maxDurationMs = 5 * 60 * 1000;
    let consecutiveErrors = 0;

    async function pollOnce() {
      if (state.activePollingRunId !== runId) return;
      if (Date.now() - startedAt > maxDurationMs) {
        stopPolling();
        showToast(t("error_timeout", "Przekroczono limit czasu generowania edycji."), "error");
        return;
      }

      state.pollAbortController = new AbortController();
      try {
        const run = await api(`/api/recommendation-runs/${runId}`, {
          timeoutMs: 15000,
          signal: state.pollAbortController.signal,
        });
        if (state.activePollingRunId !== runId) return;
        consecutiveErrors = 0;
        updateGenerationProgress(run);
        updateFallbackBanner(run);

        if (run.status === "completed") {
          stopPolling();
          showToast(`${t("toast_run_success", "Nowa edycja rekomendacji została wygenerowana!")} #${run.id}`, "success");
          await loadRuns();
          setTimeout(() => {
            if (!state.activePollingRunId) hideGenerationProgress();
          }, 1500);
          return;
        }

        if (run.status === "failed") {
          stopPolling();
          showToast(run.summary || t("progress_failed", "Błąd generowania rekomendacji."), "error");
          await loadRuns();
          return;
        }

        state.activePollTimer = setTimeout(pollOnce, 1500);
      } catch (err) {
        if (state.activePollingRunId !== runId) return;
        consecutiveErrors += 1;
        if (consecutiveErrors >= 5) {
          stopPolling();
          showToast(`Error polling run #${runId}: ${err.message}`, "error");
          return;
        }
        state.activePollTimer = setTimeout(pollOnce, 2500);
      }
    }

    state.activePollTimer = setTimeout(pollOnce, 1500);
  }

  // Load Single Run Details and Items
  async function loadRunDetails(runId) {
    try {
      recsContainer.innerHTML = `
        <div class="loading-state">
          <div class="spinner"></div>
          <p>${t("loading_recommendations", "Ładowanie rekomendacji...")}</p>
        </div>
      `;

      const run = await api(`/api/recommendation-runs/${runId}`);
      state.currentRun = run;
      state.recommendations = run.recommendations || [];

      // Update Run Info Toolbar
      runMetaStatus.textContent = run.status.toUpperCase();
      runMetaStatus.className = `badge ${run.status === "completed" ? "badge-success" : "badge-warning"}`;
      updateFallbackBanner(run);
      updateRunFiltersBadge(run);

      if (run.status === "pending" || run.status === "running") {
        updateGenerationProgress(run);
        if (state.activePollingRunId !== run.id) {
          startPollingRun(run.id);
        }
      } else if (!state.activePollingRunId) {
        hideGenerationProgress();
      }

      const localeCode = state.currentLang === "en" ? "en-US" : "pl-PL";
      const dateFormatted = new Date(run.created_at).toLocaleString(localeCode);
      summaryMeta.textContent = `Run #${run.id} | Model: ${run.model_provider || "N/A"} (${run.model_name || "N/A"}) | ${dateFormatted}`;
      summaryText.textContent = run.summary || t("run_summary_empty", "Brak podsumowania dla tej edycji.");

      renderRecommendations();
      updateApprovalBar();
    } catch (err) {
      showToast(`Error loading edition #${runId}: ${err.message}`, "error");
    }
  }

  function updateFilterCounts() {
    const type = state.filters.type;
    const base = type === "all"
      ? state.recommendations
      : state.recommendations.filter((r) => r.media_item && r.media_item.media_type === type);

    const counts = {
      all: base.length,
      pending: base.filter((r) => r.status === "pending").length,
      accepted: base.filter((r) => r.status === "accepted").length,
      added: base.filter((r) => r.status === "added").length,
      rejected: base.filter((r) => r.status === "rejected").length,
      seen: base.filter((r) => r.status === "seen").length,
    };

    Object.entries(counts).forEach(([key, val]) => {
      const el = document.querySelector(`[data-count-for="${key}"]`);
      if (el) el.textContent = val;
    });
  }

  // Render Filtered Cards
  function renderRecommendations() {
    updateFilterCounts();
    const { type, status } = state.filters;
    let filtered = state.recommendations;

    if (type !== "all") {
      filtered = filtered.filter((r) => r.media_item && r.media_item.media_type === type);
    }
    if (status !== "all") {
      filtered = filtered.filter((r) => r.status === status);
    }

    if (filtered.length === 0) {
      recsContainer.innerHTML = `
        <div class="empty-state">
          <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
            <circle cx="11" cy="11" r="8"></circle>
            <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
          </svg>
          <h3>${t("no_recommendations", "Brak pozycji dla wybranych filtrów")}</h3>
          <p>${t("filter_status_all", "Zmień kryteria filtrowania, aby zobaczyć inne rekomendacje.")}</p>
        </div>
      `;
      return;
    }

    recsContainer.innerHTML = "";
    filtered.forEach((rec) => {
      recsContainer.appendChild(createCardElement(rec));
    });
  }

  // Create Recommendation Card HTML Element
  function createCardElement(rec) {
    const card = document.createElement("div");
    card.className = rec.is_wildcard ? "card card-wildcard" : "card";
    card.id = `rec-card-${rec.id}`;

    const media = rec.media_item || {};
    const isMovie = media.media_type === "movie";
    const typeLabel = isMovie ? t("filter_type_movie", "FILM").toUpperCase() : t("filter_type_show", "SERIAL").toUpperCase();
    const typeBadgeClass = isMovie ? "badge-movie" : "badge-show";
    const title = media.title || "Unknown title";
    const year = media.year ? `(${media.year})` : "";
    const posterUrl = media.poster_path
      ? (media.poster_path.startsWith("http") ? media.poster_path : `https://image.tmdb.org/t/p/w500${media.poster_path}`)
      : null;

    const matchPercent = Math.round(rec.match_score);
    const tmdbRating = media.vote_average ? Number(media.vote_average).toFixed(1) : null;
    const isLowConfidence = rec.confidence < 0.5;

    // Status mapping with localized labels
    const statusMap = {
      pending: { label: t("filter_status_pending", "Do decyzji"), class: "badge-status-pending" },
      accepted: { label: t("filter_status_accepted", "Zaakceptowano"), class: "badge-status-accepted" },
      added: { label: t("filter_status_added", "W Simkl"), class: "badge-status-added" },
      rejected: { label: t("filter_status_rejected", "Odrzucono"), class: "badge-status-rejected" },
      seen: { label: t("filter_status_seen", "Obejrzane"), class: "badge-status-seen" },
    };
    const currentStatus = statusMap[rec.status] || { label: rec.status, class: "badge-status-pending" };

    const posFactorsHtml = (rec.positive_factors || [])
      .map((f) => `<span class="factor-tag factor-positive">+ ${f}</span>`)
      .join("");

    const risksHtml = (rec.risks || [])
      .map((r) => `<span class="factor-tag factor-risk">− ${r}</span>`)
      .join("");

    const statusBadgeHtml = rec.status !== "pending"
      ? `<span class="badge ${currentStatus.class}" id="status-badge-${rec.id}">${currentStatus.label}</span>`
      : "";

    card.innerHTML = `
      <div class="card-poster-wrap">
        ${posterUrl
          ? `<img src="${posterUrl}" alt="${title}" class="card-poster" loading="lazy" onerror="this.onerror=null; this.parentElement.innerHTML='<div class=\\'card-poster-placeholder\\'><svg width=\\'36\\' height=\\'36\\' viewBox=\\'0 0 24 24\\' fill=\\'none\\' stroke=\\'currentColor\\' stroke-width=\\'1.5\\'><rect x=\\'2\\' y=\\'2\\' width=\\'20\\' height=\\'20\\' rx=\\'2.18\\'></rect><line x1=\\'7\\' y1=\\'2\\' x2=\\'7\\' y2=\\'22\\'></line><line x1=\\'17\\' y1=\\'2\\' x2=\\'17\\' y2=\\'22\\'></line></svg></div>';">`
          : `<div class="card-poster-placeholder"><svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="2" y="2" width="20" height="20" rx="2.18"></rect><line x1="7" y1="2" x2="7" y2="22"></line><line x1="17" y1="2" x2="17" y2="22"></line></svg></div>`
        }
        <div class="card-poster-overlay">
          <div class="poster-badges-left">
            <span class="badge ${typeBadgeClass}">${typeLabel}</span>
            ${rec.is_wildcard ? `<span class="badge badge-wildcard">${t("badge_wildcard", "Zaskocz mnie")}</span>` : ""}
          </div>
          ${statusBadgeHtml}
        </div>
        <button class="btn-poster-play" data-action="trailer" data-id="${rec.id}" title="${t("btn_trailer", "Zwiastun")}">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" stroke="none">
            <polygon points="5 3 19 12 5 21 5 3"></polygon>
          </svg>
          <span>${t("btn_trailer", "Zwiastun")}</span>
        </button>
      </div>
      <div class="card-body">
        <div class="card-title-row">
          <h3 class="card-title">${title}</h3>
          <span class="card-year">${year}</span>
        </div>
        <div class="card-metrics-row">
          <span class="match-score-pill" title="Dopasowanie: ${matchPercent}%">${matchPercent}%</span>
          ${tmdbRating ? `<span class="rating-pill" title="TMDB Community Rating">★ ${tmdbRating}</span>` : ""}
          ${isLowConfidence ? `<span class="low-data-icon" title="${t("tooltip_low_metadata", "Ograniczone metadane w bazie dla tego tytułu")}"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg></span>` : ""}
        </div>
        <div class="card-reason">
          ${rec.reason}
        </div>
        ${posFactorsHtml || risksHtml ? `
          <div class="factors-section">
            ${posFactorsHtml}
            ${risksHtml}
          </div>
        ` : ""}
        <div class="card-actions">
          <div class="card-actions-primary">
            <button class="action-btn action-btn-main btn-accept ${rec.status === "accepted" ? "active" : ""}" data-action="accept" data-id="${rec.id}">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>
              <span>${t("btn_accept", "Zaakceptuj")}</span>
            </button>
            <button class="action-btn action-btn-main btn-reject ${rec.status === "rejected" ? "active" : ""}" data-action="reject" data-id="${rec.id}">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>
              <span>${t("btn_reject", "Odrzuć")}</span>
            </button>
          </div>
          <div class="card-actions-secondary">
            <button class="action-btn action-btn-sub btn-seen ${rec.status === "seen" ? "active" : ""}" data-action="seen" data-id="${rec.id}">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"></path><circle cx="12" cy="12" r="3"></circle></svg>
              <span>${t("btn_seen", "Widziałem")}</span>
            </button>
            <button class="action-btn action-btn-sub btn-later" data-action="later" data-id="${rec.id}">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>
              <span>${t("btn_later", "Później")}</span>
            </button>
          </div>
        </div>
      </div>
    `;

    return card;
  }

  // Handle User Decision (Accept, Reject, Seen, Later)
  async function handleDecision(recId, decision) {
    try {
      const payload = {
        decisions: [{ recommendation_id: recId, decision }],
      };
      await api("/api/recommendations/decisions", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      // Update local state
      const target = state.recommendations.find((r) => r.id === recId);
      if (target) {
        if (decision === "accept") target.status = "accepted";
        else if (decision === "reject") target.status = "rejected";
        else if (decision === "seen") target.status = "seen";
        else if (decision === "later") target.status = "pending";
      }

      renderRecommendations();
      updateApprovalBar();

      showToast(`${t("toast_decision_saved", "Zapisano decyzję")}: ${decision.toUpperCase()}`, "success");
    } catch (err) {
      showToast(`Error saving decision: ${err.message}`, "error");
    }
  }

  // Update Sticky Bottom Approval Bar
  function updateApprovalBar() {
    const acceptedCount = state.recommendations.filter(
      (r) => r.status === "accepted"
    ).length;

    if (acceptedCount > 0) {
      approvedCountText.innerHTML = `${acceptedCount} <span>${t("approved_items_count", "pozycji zaakceptowanych")}</span>`;
      approvalBar.classList.remove("hidden");
    } else {
      approvalBar.classList.add("hidden");
    }
  }

  // Bulk Approve Accepted Items to Simkl
  async function submitBulkApprove() {
    const acceptedItems = state.recommendations.filter((r) => r.status === "accepted");
    if (acceptedItems.length === 0) return;

    btnSubmitApprove.disabled = true;
    btnSubmitApprove.textContent = `⏳ ${t("toast_approve_submitting", "Wysyłanie do Simkl...")}`;

    try {
      const payload = {
        recommendation_ids: acceptedItems.map((r) => r.id),
      };
      const res = await api("/api/recommendations/approve", {
        method: "POST",
        body: JSON.stringify(payload),
      });

      res.items.forEach((item) => {
        const found = state.recommendations.find((r) => r.media_item && r.media_item.title === item.title);
        if (found && item.success) {
          found.status = "added";
        }
      });

      renderRecommendations();
      updateApprovalBar();
      showToast(t("toast_approve_success", "Pomyślnie dodano do Simkl!"), "success");
    } catch (err) {
      showToast(`Error: ${err.message}`, "error");
    } finally {
      btnSubmitApprove.disabled = false;
      btnSubmitApprove.textContent = `🚀 ${t("btn_submit_approve", "Wyślij zaakceptowane do Simkl")}`;
    }
  }

  // Open Taste Profile Modal
  async function openProfileModal() {
    modalProfile.classList.remove("hidden");
    profileContentContainer.innerHTML = `<p class="loading-text">${t("profile_loading", "Ładowanie profilu gustu...")}</p>`;

    try {
      const profile = await api("/api/profile");
      state.activeProfile = profile;
      if (profilePillText) profilePillText.textContent = `${t("profile_active", "Profil: Aktywny")}: ${profile.version}`;

      const content = profile.content || {};
      const genres = content.genres || [];
      const themes = content.themes || [];
      const directors = content.directors_or_creators || [];
      const anti = content.anti_preferences || [];
      const temp = content.temporary_interests || [];
      const localeCode = state.currentLang === "en" ? "en-US" : "pl-PL";
      const createdDate = new Date(profile.created_at).toLocaleString(localeCode);

      profileContentContainer.innerHTML = `
        <div style="margin-bottom: 1rem; padding: 0.75rem 1rem; background: var(--bg-primary); border-radius: var(--radius-sm); border: 1px solid var(--border-color); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.5rem;">
          <div>
            <strong>Version:</strong> <span class="badge badge-profile">${profile.version}</span>
            <span style="color: var(--text-muted); font-size: 0.85rem; margin-left: 0.5rem;">(${createdDate})</span>
          </div>
          <div style="font-size: 0.85rem; color: var(--color-success);">● ${t("profile_active", "Aktywny")}</div>
        </div>

        <div class="profile-section-title">Summary</div>
        <p style="color: var(--text-main); font-size: 0.95rem; line-height: 1.6; background: var(--bg-primary); padding: 0.85rem; border-radius: var(--radius-sm); border: 1px solid var(--border-color);">
          ${content.summary || "No summary available."}
        </p>

        <div class="profile-section-title">Preferred Genres</div>
        <div class="profile-tags-grid">
          ${genres.map(g => `<span class="profile-tag"><strong>${g.name}</strong> <span class="profile-tag-weight">${Math.round(g.weight * 100)}%</span></span>`).join("")}
        </div>

        <div class="profile-section-title">Key Themes</div>
        <div class="profile-tags-grid">
          ${themes.map(t => `<span class="profile-tag">🎯 ${t.name} <span class="profile-tag-weight">${Math.round(t.weight * 100)}%</span></span>`).join("")}
        </div>

        <div class="profile-section-title">Favorite Directors & Creators</div>
        <div class="profile-tags-grid">
          ${directors.map(d => `<span class="profile-tag">🎬 ${d}</span>`).join("")}
        </div>

        ${anti.length > 0 ? `
          <div class="profile-section-title" style="color: var(--color-danger);">⛔ Anti-preferences (Exclusions)</div>
          <div class="profile-tags-grid">
            ${anti.map(a => `<span class="profile-tag" style="border-color: rgba(239, 68, 68, 0.4); color: #fca5a5;">✕ ${a}</span>`).join("")}
          </div>
        ` : ""}

        ${temp.length > 0 ? `
          <div class="profile-section-title" style="color: var(--color-warning);">⏳ Temporary Interests</div>
          <div class="profile-tags-grid">
            ${temp.map(ti => `<span class="profile-tag">✨ ${ti.name}</span>`).join("")}
          </div>
        ` : ""}
      `;

      btnGenerateProfile.textContent = t("btn_generate_profile", "⚡ Wygeneruj profil (Gemini)");
    } catch (err) {
      state.activeProfile = null;
      if (profilePillText) profilePillText.textContent = t("profile_none", "Profil: Brak");
      profileContentContainer.innerHTML = `
        <div class="empty-state" style="padding: 2rem 1rem;">
          <span style="font-size: 3rem;">🧠</span>
          <h3 style="margin: 0.75rem 0 0.5rem;">${t("profile_none", "Brak wygenerowanego profilu gustu")}</h3>
          <p style="color: var(--text-muted); max-width: 500px; margin: 0 auto 1.5rem;">
            Click below to generate a taste profile via Gemini based on your Simkl library.
          </p>
        </div>
      `;
      btnGenerateProfile.textContent = t("btn_generate_profile", "⚡ Wygeneruj profil (Gemini)");
    }
  }

  // Generate Profile Handler
  async function handleGenerateProfile() {
    btnGenerateProfile.disabled = true;
    const origText = btnGenerateProfile.textContent;
    btnGenerateProfile.textContent = `⏳ ${t("toast_profile_generating", "Generowanie profilu...")}`;

    try {
      const payload = { language: state.currentLang };
      const newProfile = await api("/api/profile/generate", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.activeProfile = newProfile;
      if (profilePillText) profilePillText.textContent = `${t("profile_active", "Profil: Aktywny")}: ${newProfile.version}`;
      showToast(t("toast_profile_success", "Nowy profil gustu został pomyślnie wygenerowany!"), "success");
      await openProfileModal();
    } catch (err) {
      showToast(`Error: ${err.message}`, "error");
    } finally {
      btnGenerateProfile.disabled = false;
      btnGenerateProfile.textContent = origText;
    }
  }

  // Open Decision History Modal
  async function openHistoryModal() {
    modalHistory.classList.remove("hidden");
    historyTableContainer.innerHTML = `<p class="loading-text">${t("profile_loading", "Ładowanie...")}</p>`;

    try {
      const decisions = await api("/api/recommendations/decisions?limit=50");
      if (!decisions || decisions.length === 0) {
        historyTableContainer.innerHTML = `<p>${t("history_empty", "Brak zapisanych decyzji.")}</p>`;
        return;
      }

      const localeCode = state.currentLang === "en" ? "en-US" : "pl-PL";
      let rowsHtml = decisions
        .map((d) => {
          const dateStr = new Date(d.created_at).toLocaleString(localeCode);
          const decisionBadgeClass =
            d.decision === "accept"
              ? "badge-status-accepted"
              : d.decision === "reject"
              ? "badge-status-rejected"
              : d.decision === "seen"
              ? "badge-status-seen"
              : "badge-status-pending";

          return `
            <tr>
              <td>${dateStr}</td>
              <td><strong>${d.media_title || "Unknown"}</strong> (${d.media_year || "-"})</td>
              <td><span class="badge ${d.media_type === "movie" ? "badge-movie" : "badge-show"}">${(d.media_type || "").toUpperCase()}</span></td>
              <td><span class="badge ${decisionBadgeClass}">${d.decision.toUpperCase()}</span></td>
              <td>${d.note || "-"}</td>
            </tr>
          `;
        })
        .join("");

      historyTableContainer.innerHTML = `
        <table class="history-table">
          <thead>
            <tr>
              <th>${t("history_col_date", "Data")}</th>
              <th>${t("history_col_title", "Tytuł")}</th>
              <th>${t("history_col_type", "Typ")}</th>
              <th>${t("history_col_decision", "Decyzja")}</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      `;
    } catch (err) {
      historyTableContainer.innerHTML = `<p style="color: var(--color-danger)">Error: ${err.message}</p>`;
    }
  }

  // Language Selector Listener
  if (langSelect) {
    langSelect.addEventListener("change", async (e) => {
      await applyLanguage(e.target.value);
    });
  }

  // Event Listeners
  runSelect.addEventListener("change", (e) => {
    if (e.target.value) {
      loadRunDetails(Number(e.target.value));
    }
  });

  // Type Filters
  document.querySelectorAll("[data-type-filter]").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll("[data-type-filter]").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.filters.type = chip.dataset.typeFilter;
      renderRecommendations();
    });
  });

  // Status Filters
  document.querySelectorAll("[data-status-filter]").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll("[data-status-filter]").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.filters.status = chip.dataset.statusFilter;
      renderRecommendations();
    });
  });

  // Card Action Buttons (Event Delegation)
  recsContainer.addEventListener("click", (e) => {
    const trailerBtn = e.target.closest("[data-action='trailer']");
    if (trailerBtn) {
      const recId = Number(trailerBtn.dataset.id);
      if (recId) openTrailerModal(recId);
      return;
    }

    const btn = e.target.closest(".action-btn");
    if (!btn) return;
    const recId = Number(btn.dataset.id);
    const action = btn.dataset.action;
    if (recId && action) {
      handleDecision(recId, action);
    }
  });

  // Trailer Modal Handlers
  const modalTrailer = document.getElementById("modal-trailer");
  const modalTrailerTitle = document.getElementById("modal-trailer-title");
  const trailerPlayerContainer = document.getElementById("trailer-player-container");
  const trailerFallbackContainer = document.getElementById("trailer-fallback-container");
  const trailerFallbackLink = document.getElementById("trailer-fallback-link");
  const trailerDirectLink = document.getElementById("trailer-direct-link");

  function closeTrailerModal() {
    if (!modalTrailer) return;
    modalTrailer.classList.add("hidden");
    trailerPlayerContainer.innerHTML = "";
    trailerFallbackContainer.classList.add("hidden");
    trailerPlayerContainer.classList.remove("hidden");
  }

  async function openTrailerModal(recId) {
    const rec = state.recommendations.find((r) => r.id === recId);
    const title = rec?.media_item?.title || "Trailer";
    const year = rec?.media_item?.year ? `(${rec.media_item.year})` : "";
    modalTrailerTitle.textContent = `${title} ${year} — ${t("modal_trailer_title", "Zwiastun")}`;

    trailerPlayerContainer.innerHTML = `<div class="loading-state"><div class="spinner"></div><p>${t("loading_recommendations", "Ładowanie...")}</p></div>`;
    trailerFallbackContainer.classList.add("hidden");
    trailerPlayerContainer.classList.remove("hidden");
    modalTrailer.classList.remove("hidden");

    try {
      let trailerKey = rec?.trailer_key || rec?.media_item?.trailer_key;
      let trailerUrl = rec?.trailer_url || rec?.media_item?.trailer_url;
      let fallbackUrl = `https://www.youtube.com/results?search_query=${encodeURIComponent(`${title} ${year} official trailer`)}`;

      if (!trailerKey) {
        const data = await api(`/api/recommendations/${recId}/trailer`);
        trailerKey = data.trailer_key;
        trailerUrl = data.trailer_url;
        fallbackUrl = data.fallback_search_url || fallbackUrl;
        if (rec && trailerKey) {
          rec.trailer_key = trailerKey;
          rec.trailer_url = trailerUrl;
          if (rec.media_item) {
            rec.media_item.trailer_key = trailerKey;
            rec.media_item.trailer_url = trailerUrl;
          }
        }
      }

      if (trailerKey) {
        trailerPlayerContainer.classList.remove("hidden");
        trailerFallbackContainer.classList.add("hidden");
        trailerPlayerContainer.innerHTML = `
          <iframe
            src="https://www.youtube-nocookie.com/embed/${trailerKey}?autoplay=1&rel=0"
            title="${title} Trailer"
            allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
            allowfullscreen>
          </iframe>
        `;
        trailerDirectLink.href = trailerUrl || `https://www.youtube.com/watch?v=${trailerKey}`;
        trailerDirectLink.classList.remove("hidden");
      } else {
        trailerPlayerContainer.classList.add("hidden");
        trailerFallbackContainer.classList.remove("hidden");
        trailerFallbackLink.href = fallbackUrl;
        trailerDirectLink.classList.add("hidden");
      }
    } catch (err) {
      trailerPlayerContainer.classList.add("hidden");
      trailerFallbackContainer.classList.remove("hidden");
      trailerFallbackLink.href = `https://www.youtube.com/results?search_query=${encodeURIComponent(`${title} ${year} official trailer`)}`;
      trailerDirectLink.classList.add("hidden");
      showToast(`Trailer error: ${err.message}`, "error");
    }
  }

  // Submit Approval
  btnSubmitApprove.addEventListener("click", submitBulkApprove);

  // Sync Simkl
  btnSync.addEventListener("click", async () => {
    const origHtml = btnSync.innerHTML;
    btnSync.disabled = true;
    btnSync.textContent = t("toast_sync_started", "Synchronizacja...");
    try {
      await api("/api/sync/simkl", { method: "POST" });
      showToast(t("toast_sync_success", "Synchronizacja z Simkl zakończona pomyślnie!"), "success");
    } catch (err) {
      showToast(`Sync error: ${err.message}`, "error");
    } finally {
      btnSync.disabled = false;
      btnSync.innerHTML = origHtml;
    }
  });

  // Mobile Menu Toggle
  if (btnMobileMenu && headerUtils) {
    btnMobileMenu.addEventListener("click", () => {
      const isOpen = headerUtils.classList.toggle("open");
      btnMobileMenu.setAttribute("aria-expanded", String(isOpen));
    });
  }

  // Collapsible Run Summary Toggle
  if (btnToggleSummary && runSummaryBox) {
    btnToggleSummary.addEventListener("click", () => {
      const isCollapsed = runSummaryBox.classList.toggle("collapsed");
      btnToggleSummary.setAttribute("aria-expanded", String(!isCollapsed));
    });
  }

  // New Run Modal & Submission
  btnNewRun.addEventListener("click", () => {
    if (runActiveLangLabel) {
      const langObj = state.languages.find((l) => l.code === state.currentLang);
      const name = langObj ? langObj.name : state.currentLang;
      runActiveLangLabel.textContent = `${name} (${state.currentLang.toUpperCase()})`;
    }
    modalNewRun.classList.remove("hidden");
  });

  // Stepper buttons in New Run Modal (+ / - buttons)
  document.querySelectorAll(".stepper-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.dataset.stepTarget;
      const step = Number(btn.dataset.step) || 0;
      const input = document.getElementById(targetId);
      if (!input) return;
      const min = Number(input.min) || 1;
      const max = Number(input.max) || 100;
      const currentVal = Number(input.value) || min;
      const nextVal = Math.min(Math.max(currentVal + step, min), max);
      input.value = nextVal;
    });
  });

  formNewRun.addEventListener("submit", async (e) => {
    e.preventDefault();

    if (!state.activeProfile) {
      modalNewRun.classList.add("hidden");
      showToast("Przed utworzeniem rekomendacji należy wygenerować profil gustu.", "warning");
      openProfileModal();
      return;
    }

    const movieLimit = Number(document.getElementById("input-movie-limit").value) || 10;
    const showLimit = Number(document.getElementById("input-show-limit").value) || 5;
    const excludeAnim = document.getElementById("input-exclude-animation").checked;
    const includeWildcards = document.getElementById("input-include-wildcards") ? document.getElementById("input-include-wildcards").checked : true;
    const moodPrompt = (document.getElementById("input-mood-prompt")?.value || "").trim();
    const mediaType = document.getElementById("input-media-type")?.value || "all";
    const maxRuntimeRaw = document.getElementById("input-max-runtime")?.value || "";
    const yearMinRaw = document.getElementById("input-year-min")?.value || "";
    const yearMaxRaw = document.getElementById("input-year-max")?.value || "";
    const yearMin = yearMinRaw ? Number(yearMinRaw) : null;
    const yearMax = yearMaxRaw ? Number(yearMaxRaw) : null;
    const runLang = state.currentLang;

    if (yearMin !== null && yearMax !== null && yearMin > yearMax) {
      showToast(t("tonight_invalid_years", "Rok początkowy nie może być większy niż rok końcowy."), "warning");
      return;
    }

    const btnSubmit = document.getElementById("btn-submit-run");
    btnSubmit.disabled = true;
    btnSubmit.textContent = `⏳ ${t("toast_run_generating", "Generowanie...")}`;

    try {
      const payload = {
        movie_limit: movieLimit,
        show_limit: showLimit,
        mode: "ondemand",
        exclude_genres: excludeAnim ? ["Animation"] : [],
        include_wildcards: includeWildcards,
        language: runLang,
        media_type: mediaType,
      };
      if (moodPrompt) payload.mood_prompt = moodPrompt;
      if (maxRuntimeRaw) payload.max_runtime_minutes = Number(maxRuntimeRaw);
      if (yearMin !== null) payload.year_min = yearMin;
      if (yearMax !== null) payload.year_max = yearMax;
      const newRun = await api("/api/recommendation-runs", {
        method: "POST",
        body: JSON.stringify(payload),
        timeoutMs: 30000,
      });

      modalNewRun.classList.add("hidden");
      updateGenerationProgress(newRun);

      if (newRun.status === "completed") {
        showToast(`${t("toast_run_success", "Nowa edycja rekomendacji została wygenerowana!")} #${newRun.id}`, "success");
        await loadRuns();
        setTimeout(() => {
          if (!state.activePollingRunId) hideGenerationProgress();
        }, 1500);
      } else if (newRun.status === "failed") {
        showToast(newRun.summary || t("progress_failed", "Błąd generowania rekomendacji."), "error");
        await loadRuns();
      } else {
        showToast(`${t("toast_run_started", "Rozpoczęto generowanie nowej edycji...")} #${newRun.id}`, "info");
        startPollingRun(newRun.id);
      }
    } catch (err) {
      showToast(`Error: ${err.message}`, "error");
    } finally {
      btnSubmit.disabled = false;
      btnSubmit.textContent = t("btn_start_generation", "Uruchom generowanie");
    }
  });

  // Profile Modal Listeners
  if (btnProfile) btnProfile.addEventListener("click", openProfileModal);
  if (btnGenerateProfile) btnGenerateProfile.addEventListener("click", handleGenerateProfile);

  // History Modal
  btnHistory.addEventListener("click", openHistoryModal);

  // AI Settings Modal
  function toggleAiProviderFields() {
    if (!aiProviderSelect) return;
    const isOpenAiCompat = aiProviderSelect.value === "openai_compat";
    if (aiBaseUrlGroup) {
      aiBaseUrlGroup.classList.toggle("hidden", !isOpenAiCompat);
    }
    if (aiTimeoutInput) {
      aiTimeoutInput.placeholder = isOpenAiCompat ? "60" : "15";
    }
  }

  function renderAiApiKeyStatus(data) {
    if (!aiApiKeyStatus) return;
    if (data && data.has_api_key) {
      const sourceLabel =
        data.api_key_source === "env"
          ? t("ai_api_key_from_env", "Aktywny klucz z .env:")
          : t("ai_api_key_from_db", "Zapisany w bazie:");
      aiApiKeyStatus.textContent = `${sourceLabel} ${data.api_key_masked || "••••"}`;
    } else {
      aiApiKeyStatus.textContent = t("ai_api_key_not_set", "Nie ustawiono (opcjonalny dla Ollama)");
    }
  }

  async function openAiSettingsModal() {
    if (!modalAiSettings) return;
    modalAiSettings.classList.remove("hidden");
    if (headerUtils) headerUtils.classList.remove("open");
    if (btnMobileMenu) btnMobileMenu.setAttribute("aria-expanded", "false");
    if (aiTestResult) {
      aiTestResult.classList.add("hidden");
      aiTestResult.classList.remove("ok", "error");
      aiTestResult.textContent = "";
    }
    if (aiModelSelect) {
      aiModelSelect.classList.add("hidden");
      aiModelSelect.innerHTML = "";
    }
    if (aiApiKeyInput) {
      aiApiKeyInput.value = "";
      aiApiKeyInput.placeholder = t("ai_api_key_placeholder", "Pozostaw puste, aby zachować obecny");
    }
    if (aiClearApiKey) aiClearApiKey.checked = false;

    try {
      const cfg = await api("/api/v1/settings/llm", { timeoutMs: 15000 });
      if (aiProviderSelect) aiProviderSelect.value = cfg.provider || "gemini";
      if (aiBaseUrlInput) aiBaseUrlInput.value = cfg.base_url || "";
      if (aiModelInput) aiModelInput.value = cfg.model || "";
      if (aiTimeoutInput) {
        aiTimeoutInput.value = cfg.timeout_seconds !== null && cfg.timeout_seconds !== undefined
          ? String(cfg.timeout_seconds)
          : "";
      }
      renderAiApiKeyStatus(cfg);
      toggleAiProviderFields();
    } catch (err) {
      showToast(`Error: ${err.message}`, "error");
    }
  }

  if (btnAiSettings) btnAiSettings.addEventListener("click", openAiSettingsModal);
  if (aiProviderSelect) aiProviderSelect.addEventListener("change", toggleAiProviderFields);

  if (aiModelSelect) {
    aiModelSelect.addEventListener("change", () => {
      if (aiModelSelect.value && aiModelInput) {
        aiModelInput.value = aiModelSelect.value;
      }
    });
  }

  if (btnFetchModels) {
    btnFetchModels.addEventListener("click", async () => {
      const origText = btnFetchModels.textContent;
      btnFetchModels.disabled = true;
      btnFetchModels.textContent = "...";
      try {
        const params = new URLSearchParams();
        if (aiProviderSelect && aiProviderSelect.value) params.set("provider", aiProviderSelect.value);
        if (aiBaseUrlInput && aiBaseUrlInput.value.trim()) params.set("base_url", aiBaseUrlInput.value.trim());
        const res = await api(`/api/v1/settings/llm/models?${params.toString()}`, { timeoutMs: 15000 });
        if (aiModelSelect) {
          aiModelSelect.innerHTML = "";
          const placeholderOpt = document.createElement("option");
          placeholderOpt.value = "";
          placeholderOpt.textContent = t("ai_model_select_placeholder", "Wybierz pobrany model...");
          aiModelSelect.appendChild(placeholderOpt);
          (res.models || []).forEach((modelId) => {
            const opt = document.createElement("option");
            opt.value = modelId;
            opt.textContent = modelId;
            if (aiModelInput && aiModelInput.value.trim() === modelId) opt.selected = true;
            aiModelSelect.appendChild(opt);
          });
          aiModelSelect.classList.remove("hidden");
        }
        showToast(`${t("toast_ai_models_loaded", "Pobrano listę modeli")} (${(res.models || []).length})`, "success");
      } catch (err) {
        showToast(`Error: ${err.message}`, "error");
      } finally {
        btnFetchModels.disabled = false;
        btnFetchModels.textContent = origText;
      }
    });
  }

  if (btnTestAi) {
    btnTestAi.addEventListener("click", async () => {
      const origText = btnTestAi.textContent;
      btnTestAi.disabled = true;
      btnTestAi.textContent = t("ai_test_running", "Testowanie...");
      if (aiTestResult) {
        aiTestResult.classList.add("hidden");
        aiTestResult.classList.remove("ok", "error");
      }
      try {
        const timeoutVal = aiTimeoutInput && aiTimeoutInput.value ? Number(aiTimeoutInput.value) : null;
        const payload = {
          provider: aiProviderSelect ? aiProviderSelect.value : "gemini",
          base_url: aiBaseUrlInput && aiBaseUrlInput.value.trim() ? aiBaseUrlInput.value.trim() : null,
          model: aiModelInput && aiModelInput.value.trim() ? aiModelInput.value.trim() : null,
          timeout_seconds: timeoutVal,
          api_key: aiApiKeyInput && aiApiKeyInput.value.trim() ? aiApiKeyInput.value.trim() : null,
        };
        const res = await api("/api/v1/settings/llm/test", {
          method: "POST",
          body: JSON.stringify(payload),
          timeoutMs: Math.max((timeoutVal || 60) * 1000 + 5000, 20000),
        });
        if (aiTestResult) {
          aiTestResult.classList.remove("hidden");
          aiTestResult.classList.add(res.ok ? "ok" : "error");
          const prefix = res.ok ? t("ai_test_ok", "Połączenie działa poprawnie") : t("ai_test_failed", "Błąd połączenia");
          aiTestResult.textContent = `${prefix} — ${res.model} (${res.latency_ms} ms): ${res.message}`;
        }
      } catch (err) {
        if (aiTestResult) {
          aiTestResult.classList.remove("hidden");
          aiTestResult.classList.add("error");
          aiTestResult.textContent = `${t("ai_test_failed", "Błąd połączenia")}: ${err.message}`;
        }
      } finally {
        btnTestAi.disabled = false;
        btnTestAi.textContent = origText;
      }
    });
  }

  if (formAiSettings) {
    formAiSettings.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (btnSaveAi) btnSaveAi.disabled = true;
      try {
        const timeoutVal = aiTimeoutInput && aiTimeoutInput.value ? Number(aiTimeoutInput.value) : null;
        const payload = {
          provider: aiProviderSelect ? aiProviderSelect.value : "gemini",
          base_url: aiBaseUrlInput && aiBaseUrlInput.value.trim() ? aiBaseUrlInput.value.trim() : null,
          model: aiModelInput && aiModelInput.value.trim() ? aiModelInput.value.trim() : null,
          timeout_seconds: timeoutVal,
          api_key: aiApiKeyInput && aiApiKeyInput.value.trim() ? aiApiKeyInput.value.trim() : null,
          clear_api_key: aiClearApiKey ? aiClearApiKey.checked : false,
        };
        const saved = await api("/api/v1/settings/llm", {
          method: "PUT",
          body: JSON.stringify(payload),
          timeoutMs: 15000,
        });
        renderAiApiKeyStatus(saved);
        if (modalAiSettings) modalAiSettings.classList.add("hidden");
        showToast(t("toast_ai_saved", "Zapisano ustawienia AI!"), "success");
      } catch (err) {
        showToast(`Error: ${err.message}`, "error");
      } finally {
        if (btnSaveAi) btnSaveAi.disabled = false;
      }
    });
  }

  // Modal Closers
  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => {
      modalNewRun.classList.add("hidden");
      modalHistory.classList.add("hidden");
      if (modalProfile) modalProfile.classList.add("hidden");
      if (modalAiSettings) modalAiSettings.classList.add("hidden");
    });
  });

  document.querySelectorAll("[data-close-trailer]").forEach((btn) => {
    btn.addEventListener("click", closeTrailerModal);
  });

  // Close modal on click outside dialog
  window.addEventListener("click", (e) => {
    if (e.target === modalNewRun) modalNewRun.classList.add("hidden");
    if (e.target === modalHistory) modalHistory.classList.add("hidden");
    if (e.target === modalProfile) modalProfile.classList.add("hidden");
    if (e.target === modalAiSettings) modalAiSettings.classList.add("hidden");
    if (e.target === modalTrailer) closeTrailerModal();
  });

  // Close trailer modal on Escape key
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && modalTrailer && !modalTrailer.classList.contains("hidden")) {
      closeTrailerModal();
    }
  });

  // Run app
  init();
});
