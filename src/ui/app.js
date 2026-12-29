(() => {
  const state = {
    cfg: null,
    models: [],
    modelInfo: {},
    langCodes: [],
    languages: {},
    strings: {},
    milestones: {},
    queue: [],
    vram: { loaded: false, model: "", device: "", compute: "" },
    running: false,
    stage: "idle",
    fileStartMs: 0,
    transcribeStartMs: 0,
    currentIndex: 0,
    totalFiles: 0,
    lastPct: 0,
    dlInfo: null,
    firedMilestones: new Set(),
    version: "1.0.0",
    update: { checking: false, result: null },
  };
  let updateDismissTimer = null;

  const MAX_LOG_LINES = 500;

  const MILESTONE_STEPS = [
    { pct: 10, bucket: "early" },
    { pct: 25, bucket: "quarter" },
    { pct: 45, bucket: "half" },
    { pct: 65, bucket: "late" },
    { pct: 85, bucket: "final" },
  ];

  const STATUS_ICONS = {
    pending: "⏳",
    running: "▶",
    done: "✓",
    skipped: "↷",
    error: "✗",
    cancelled: "■",
  };

  const $ = (id) => document.getElementById(id);

  function t(key, vars = {}) {
    const lang = (state.cfg && state.cfg.ui_lang) || "en";
    const tbl = state.strings[lang] || state.strings.en || {};
    const str = tbl[key] || (state.strings.en && state.strings.en[key]) || key;
    return str.replace(/\{(\w+)(?::[^}]+)?\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
  }

  function fmtTime(sec) {
    const sTotal = Math.max(0, Math.round(sec));
    const h = Math.floor(sTotal / 3600);
    const m = Math.floor((sTotal % 3600) / 60);
    const s = sTotal % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function fmtSpeed(bps) {
    const mb = bps / (1024 * 1024);
    return mb >= 1 ? `${mb.toFixed(1)} MB/s` : `${Math.round(bps / 1024)} KB/s`;
  }

  let chimeCtx = null;
  function playDoneChime() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      if (!chimeCtx || chimeCtx.state === "closed") {
        chimeCtx = new AudioCtx();
      }
      const schedule = () => {
        if (!chimeCtx || chimeCtx.state === "closed") return;
        const now = chimeCtx.currentTime + 0.01;
        const notes = [
          { freq: 523.25, start: 0, dur: 0.16, peak: 0.08 },
          { freq: 659.25, start: 0.09, dur: 0.17, peak: 0.075 },
        ];
        notes.forEach(({ freq, start, dur, peak }) => {
          const osc = chimeCtx.createOscillator();
          const gain = chimeCtx.createGain();
          osc.type = "sine";
          osc.frequency.setValueAtTime(freq, now + start);
          gain.gain.setValueAtTime(0.0001, now + start);
          gain.gain.linearRampToValueAtTime(peak, now + start + 0.015);
          gain.gain.exponentialRampToValueAtTime(0.0001, now + start + dur);
          osc.connect(gain);
          gain.connect(chimeCtx.destination);
          osc.start(now + start);
          osc.stop(now + start + dur + 0.01);
        });
      };
      if (chimeCtx.state === "suspended") {
        chimeCtx.resume().then(schedule).catch(() => {});
      } else {
        schedule();
      }
    } catch (_err) {
      // Ignore audio errors
    }
  }

  function appendLog(text, tag = "info") {
    const out = $("log-output");
    const now = new Date();
    const ts = now.toTimeString().slice(0, 8);
    const line = document.createElement("div");
    line.className = "log-line";
    const tsSpan = document.createElement("span");
    tsSpan.className = "log-ts";
    tsSpan.textContent = `[${ts}]`;
    const msgSpan = document.createElement("span");
    msgSpan.className = `log-${tag}`;
    msgSpan.textContent = text;
    line.append(tsSpan, msgSpan);
    out.appendChild(line);
    while (out.childElementCount > MAX_LOG_LINES) {
      out.removeChild(out.firstElementChild);
    }
    out.scrollTop = out.scrollHeight;
  }

  function closeAllPopovers() {
    document.querySelectorAll(".select-popover").forEach((el) => el.classList.add("hidden"));
  }

  function renderVram() {
    const pill = $("vram-pill");
    const txt = $("vram-text");
    const btn = $("btn-unload");
    if (state.vram.loaded) {
      pill.classList.remove("idle");
      pill.classList.add("loaded");
      txt.textContent = t("vram_loaded", {
        model: state.vram.model,
        device: state.vram.device,
        compute: state.vram.compute,
      });
      btn.disabled = state.running;
    } else {
      pill.classList.remove("loaded");
      pill.classList.add("idle");
      txt.textContent = t("vram_idle");
      btn.disabled = true;
    }
  }

  function renderQueue() {
    const list = $("queue-list");
    $("file-count").textContent = t("file_count", { n: state.queue.length });
    list.innerHTML = "";
    if (!state.queue.length) {
      const empty = document.createElement("div");
      empty.className = "queue-empty";
      empty.innerHTML = `
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
          <path d="M9 18V5l12-2v13"/>
          <circle cx="6" cy="18" r="3"/>
          <circle cx="18" cy="16" r="3"/>
        </svg>
        <span>${t("drop_hint")}</span>
      `;
      list.appendChild(empty);
      return;
    }

    state.queue.forEach((item) => {
      const row = document.createElement("div");
      row.className = `queue-item status-${item.status}`;
      const icon = document.createElement("span");
      icon.className = `q-icon ${item.status}`;
      icon.textContent = STATUS_ICONS[item.status] || "⏳";

      const meta = document.createElement("div");
      meta.className = "q-meta";
      const name = document.createElement("span");
      name.className = "q-name";
      name.textContent = item.name;
      const folder = document.createElement("span");
      folder.className = "q-folder";
      folder.textContent = item.folder;
      meta.append(name, folder);

      const rm = document.createElement("button");
      rm.className = "q-remove";
      rm.type = "button";
      rm.textContent = "×";
      rm.disabled = state.running;
      rm.addEventListener("click", async () => {
        const res = await window.pywebview.api.remove_file(item.index);
        state.queue = res.queue;
        renderQueue();
      });

      row.append(icon, meta, rm);
      list.appendChild(row);
    });
  }

  function renderModelInfo() {
    const m = state.cfg.model;
    const info = state.modelInfo[m] || {};
    const desc = info[state.cfg.ui_lang] || info.en || "";
    $("model-trigger-label").textContent = m;
    $("model-info-strip").textContent = `ℹ  ${m}  ·  ${info.size || ""}  ·  ${info.vram || ""}  —  ${desc}`;
  }

  function renderModelPopover() {
    const pop = $("model-popover");
    pop.innerHTML = "";
    state.models.forEach((m) => {
      const info = state.modelInfo[m] || {};
      const desc = info[state.cfg.ui_lang] || info.en || "";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `pop-item${state.cfg.model === m ? " selected" : ""}`;
      btn.innerHTML = `
        <div class="pop-model-col">
          <div class="pop-model-top">
            <span class="pop-model-name">${m}</span>
            <span class="pop-pill">${info.size || ""}</span>
            <span class="pop-pill">${info.vram || ""}</span>
          </div>
          <div class="pop-model-desc">${desc}</div>
        </div>
      `;
      btn.addEventListener("click", async () => {
        state.cfg.model = m;
        await window.pywebview.api.update_config({ model: m });
        renderModelInfo();
        closeAllPopovers();
      });
      pop.appendChild(btn);
    });
  }

  function langDisplay(code) {
    if (code === "auto") return `🌐 ${t("lang_auto")}`;
    const isFav = state.cfg.favorite_languages.includes(code);
    return `${isFav ? "★ " : ""}${state.languages[code] || code} (${code})`;
  }

  function renderFavButton() {
    const btn = $("btn-fav");
    const code = state.cfg.language;
    if (code === "auto") {
      btn.textContent = "☆";
      btn.title = "";
      btn.classList.remove("active");
      btn.disabled = true;
      return;
    }
    const isFav = state.cfg.favorite_languages.includes(code);
    btn.textContent = isFav ? "★" : "☆";
    btn.classList.toggle("active", isFav);
    btn.title = isFav ? t("fav_tip_rem") : t("fav_tip_add");
    btn.disabled = state.running;
  }

  async function toggleFavorite(code) {
    if (code === "auto") return;
    const favs = [...state.cfg.favorite_languages];
    const idx = favs.indexOf(code);
    if (idx >= 0) favs.splice(idx, 1);
    else favs.unshift(code);
    state.cfg.favorite_languages = favs;
    await window.pywebview.api.update_config({ favorite_languages: favs });
    $("lang-trigger-label").textContent = langDisplay(state.cfg.language);
    renderFavButton();
    renderLangPopover();
  }

  function renderLangPopover() {
    const list = $("lang-list");
    const query = ($("lang-search").value || "").trim().toLowerCase();
    list.innerHTML = "";

    const favs = state.cfg.favorite_languages.filter((c) => state.languages[c]);
    const favSet = new Set(favs);

    const makeRow = (code, isFav) => {
      const row = document.createElement("div");
      row.className = `pop-item${state.cfg.language === code ? " selected" : ""}`;
      const label = document.createElement("span");
      label.textContent = code === "auto" ? `🌐 ${t("lang_auto")}` : `${state.languages[code]} (${code})`;
      row.appendChild(label);

      if (code !== "auto") {
        const star = document.createElement("button");
        star.type = "button";
        star.className = `pop-star${isFav ? " active" : ""}`;
        star.textContent = isFav ? "★" : "☆";
        star.addEventListener("click", (e) => {
          e.stopPropagation();
          toggleFavorite(code);
        });
        row.appendChild(star);
      }

      row.addEventListener("click", async () => {
        state.cfg.language = code;
        await window.pywebview.api.update_config({ language: code });
        $("lang-trigger-label").textContent = langDisplay(code);
        renderFavButton();
        closeAllPopovers();
      });
      return row;
    };

    if (!query || t("lang_auto").toLowerCase().includes(query) || "auto".includes(query)) {
      list.appendChild(makeRow("auto", false));
    }

    const favMatches = favs.filter(
      (c) => !query || state.languages[c].toLowerCase().includes(query) || c.includes(query)
    );
    favMatches.forEach((c) => list.appendChild(makeRow(c, true)));

    const otherMatches = state.langCodes.filter(
      (c) => !favSet.has(c) && (!query || state.languages[c].toLowerCase().includes(query) || c.includes(query))
    );
    if (favMatches.length && otherMatches.length) {
      const div = document.createElement("div");
      div.className = "pop-divider";
      list.appendChild(div);
    }
    otherMatches.forEach((c) => list.appendChild(makeRow(c, false)));
  }

  function renderExistingPopover() {
    const map = {
      overwrite: t("exist_overwrite"),
      skip: t("exist_skip"),
      rename: t("exist_rename"),
    };
    $("existing-trigger-label").textContent = map[state.cfg.existing_policy] || map.overwrite;
    const pop = $("existing-popover");
    pop.innerHTML = "";
    for (const [key, lbl] of Object.entries(map)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `pop-item${state.cfg.existing_policy === key ? " selected" : ""}`;
      btn.textContent = lbl;
      btn.addEventListener("click", async () => {
        state.cfg.existing_policy = key;
        await window.pywebview.api.update_config({ existing_policy: key });
        $("existing-trigger-label").textContent = lbl;
        closeAllPopovers();
      });
      pop.appendChild(btn);
    }
  }

  function renderOutputDir() {
    const dir = (state.cfg && state.cfg.output_dir) || "";
    const el = $("outdir-path");
    const reset = $("btn-reset-out");
    if (dir) {
      el.textContent = dir;
      el.title = dir;
      el.classList.add("custom");
      reset.classList.remove("hidden");
    } else {
      el.textContent = t("out_same_as_input");
      el.title = "";
      el.classList.remove("custom");
      reset.classList.add("hidden");
    }
  }

  function maybeLogMilestone(pctInt, segs) {
    if (pctInt < 10 || pctInt >= 99) return;
    let target = null;
    for (const step of MILESTONE_STEPS) {
      if (pctInt >= step.pct) target = step;
    }
    if (!target || state.firedMilestones.has(target.pct)) return;
    for (const step of MILESTONE_STEPS) {
      if (step.pct <= target.pct) state.firedMilestones.add(step.pct);
    }

    const lang = (state.cfg && state.cfg.ui_lang) || "en";
    const pools = state.milestones[lang] || state.milestones.en || {};
    const elapsed = state.transcribeStartMs ? (Date.now() - state.transcribeStartMs) / 1000 : 0;
    let etaPart = "";
    if (pctInt >= 5 && elapsed > 1.0) {
      const frac = pctInt / 100;
      const eta = (elapsed * (1 - frac)) / frac;
      etaPart = t("status_eta", { eta: fmtTime(eta) });
    }
    const list = pools[target.bucket] || [];
    if (list.length) {
      const tpl = list[Math.floor(Math.random() * list.length)];
      const msg = tpl
        .replaceAll("{pct}", String(pctInt))
        .replaceAll("{segs}", String(segs || 0))
        .replaceAll("{eta}", etaPart);
      appendLog(`✦ ${msg}`, "milestone");
    }
  }

  function syncTimestampToggle() {
    const isSrtOnly = state.cfg && state.cfg.output_format === "srt";
    $("chk-timestamps").disabled = state.running || isSrtOnly;
  }

  function clearUpdateTimer() {
    if (updateDismissTimer) {
      clearTimeout(updateDismissTimer);
      updateDismissTimer = null;
    }
  }

  function renderUpdateUI() {
    const btn = $("btn-check-update");
    const verLbl = $("lbl-version");
    const dot = $("upd-dot");
    const banner = $("update-banner");
    const text = $("update-banner-text");
    const openBtn = $("btn-open-release");
    const dismissBtn = $("btn-dismiss-update");

    btn.title = t("upd_btn_tip");
    dismissBtn.title = t("upd_dismiss_tip");
    openBtn.textContent = t("upd_open_release");
    btn.disabled = state.update.checking;
    btn.classList.toggle("checking", state.update.checking);
    verLbl.textContent = state.update.checking ? t("upd_checking") : `v${state.version}`;

    const res = state.update.result;
    const hasUpdate = Boolean(res && res.status === "update_available");
    dot.classList.toggle("hidden", !hasUpdate);
    btn.classList.toggle("has-update", hasUpdate);

    if (!res) {
      banner.classList.add("hidden");
      return;
    }

    banner.classList.remove("hidden", "tone-ok", "tone-available", "tone-info", "tone-error");
    openBtn.classList.add("hidden");

    if (res.status === "update_available") {
      banner.classList.add("tone-available");
      text.textContent = t("upd_available", { latest: res.latestVersion || "" });
      if (res.releaseUrl) openBtn.classList.remove("hidden");
    } else if (res.status === "up_to_date") {
      banner.classList.add("tone-ok");
      text.textContent = t("upd_up_to_date", { version: res.currentVersion || state.version });
    } else if (res.status === "no_release") {
      banner.classList.add("tone-info");
      text.textContent = t("upd_no_release");
    } else {
      banner.classList.add("tone-error");
      const msg = String(res.message || "");
      text.textContent = /rate limit/i.test(msg)
        ? t("upd_rate_limit")
        : msg
          ? `${t("upd_error")}: ${msg}`
          : t("upd_error");
    }
  }

  async function runUpdateCheck() {
    if (state.update.checking) return;
    clearUpdateTimer();
    state.update.checking = true;
    renderUpdateUI();
    try {
      const res = await window.pywebview.api.check_for_updates();
      state.update.result = res || { status: "error", currentVersion: state.version, message: "" };
    } catch (err) {
      state.update.result = {
        status: "error",
        currentVersion: state.version,
        message: String(err || ""),
      };
    } finally {
      state.update.checking = false;
      renderUpdateUI();
    }

    const st = state.update.result && state.update.result.status;
    if (st === "up_to_date" || st === "no_release" || st === "error") {
      updateDismissTimer = setTimeout(() => {
        state.update.result = null;
        renderUpdateUI();
      }, st === "error" ? 8000 : 6000);
    }
  }

  function applyLanguage() {
    $("lbl-title").textContent = t("app_title");
    $("lbl-subtitle").textContent = t("subtitle");
    $("btn-unload").textContent = t("btn_unload");
    $("lbl-queue-title").textContent = t("queue_title");
    $("btn-add-files").textContent = t("btn_add_files");
    $("btn-add-folder").textContent = t("btn_add_folder");
    $("btn-clear").textContent = t("btn_clear");
    $("lbl-model").textContent = t("lbl_model");
    $("lbl-lang").textContent = t("lbl_lang");
    $("lang-search").placeholder = t("lang_search_ph");
    $("lbl-format").textContent = t("lbl_format");
    $("lbl-existing").textContent = t("lbl_existing");
    $("lbl-timestamps").textContent = t("chk_timestamps");
    $("lbl-auto-unload").textContent = t("chk_auto_unload");
    $("lbl-out-dir").textContent = t("lbl_out_dir");
    $("btn-browse-out").textContent = t("btn_browse");
    $("btn-reset-out").title = t("btn_reset_out_tip");
    $("lbl-live-preview").textContent = t("chk_live_preview");
    $("btn-start").textContent = t("btn_start");
    $("btn-stop").textContent = t("btn_stop");
    $("btn-open-out").textContent = t("btn_open_out");
    $("lbl-log-title").textContent = t("log_title");
    $("btn-clear-log").textContent = t("btn_clear_log");
    $("drop-overlay-text").textContent = t("drop_hint");

    $("ui-lang-seg").querySelectorAll("button").forEach((b) => {
      b.classList.toggle("active", b.dataset.val === state.cfg.ui_lang);
    });
    $("format-seg").querySelectorAll("button").forEach((b) => {
      b.classList.toggle("active", b.dataset.val === state.cfg.output_format);
    });

    $("chk-timestamps").checked = !!state.cfg.include_timestamps;
    $("chk-auto-unload").checked = !!state.cfg.auto_unload;
    $("chk-live-preview").checked = !!state.cfg.live_preview;
    $("lang-trigger-label").textContent = langDisplay(state.cfg.language);

    renderOutputDir();
    renderVram();
    renderQueue();
    renderModelInfo();
    renderFavButton();
    renderExistingPopover();
    renderUpdateUI();
    syncTimestampToggle();
    if (!state.running) {
      $("status-text").textContent = t("status_ready");
    }
  }

  function setRunningUI(running) {
    state.running = running;
    $("btn-add-files").disabled = running;
    $("btn-add-folder").disabled = running;
    $("btn-clear").disabled = running;
    $("model-trigger").disabled = running;
    $("lang-trigger").disabled = running;
    $("existing-trigger").disabled = running;
    $("format-seg").querySelectorAll("button").forEach((b) => (b.disabled = running));
    $("chk-auto-unload").disabled = running;
    $("chk-live-preview").disabled = running;
    $("btn-browse-out").disabled = running;
    $("btn-reset-out").disabled = running;
    $("btn-start").disabled = running;
    $("btn-stop").disabled = !running;
    syncTimestampToggle();
    $("status-spinner").classList.toggle("hidden", !running);
    const dot = $("log-dot");
    dot.classList.toggle("active", running);
    if (running) {
      dot.classList.remove("ok", "warn");
    }
    renderFavButton();
    renderVram();
    renderQueue();
  }

  function setProgressMode(mode, pct = 0) {
    const fill = $("progress-fill");
    fill.classList.remove("indeterminate", "downloading");
    if (mode === "indeterminate") {
      fill.classList.add("indeterminate");
    } else if (mode === "downloading") {
      fill.classList.add("downloading");
      fill.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    } else {
      fill.style.width = `${Math.max(0, Math.min(100, pct))}%`;
    }
  }

  function updateTicker() {
    if (!state.running) return;
    const elapsed = state.fileStartMs ? (Date.now() - state.fileStartMs) / 1000 : 0;
    if (state.stage === "downloading" && state.dlInfo) {
      const { done, total, speed, eta } = state.dlInfo;
      const pct = total > 0 ? Math.round((done / total) * 100) : 0;
      $("status-text").textContent = t("status_downloading", {
        idx: state.currentIndex,
        total: state.totalFiles,
        model: state.cfg.model,
        pct,
        speed: fmtSpeed(speed),
        eta: fmtTime(eta),
      });
    } else if (state.stage === "loading") {
      $("status-text").textContent = t("status_loading", {
        idx: state.currentIndex,
        total: state.totalFiles,
        model: state.cfg.model,
        elapsed: fmtTime(elapsed),
      });
    } else if (state.stage === "decoding") {
      $("status-text").textContent = t("status_decoding", {
        idx: state.currentIndex,
        total: state.totalFiles,
        elapsed: fmtTime(elapsed),
      });
    } else if (state.stage === "transcribing") {
      const txElapsed = state.transcribeStartMs ? (Date.now() - state.transcribeStartMs) / 1000 : 0;
      let etaPart = "";
      if (state.lastPct >= 0.03 && txElapsed > 1.0) {
        const eta = (txElapsed * (1 - state.lastPct)) / state.lastPct;
        etaPart = t("status_eta", { eta: fmtTime(eta) });
      }
      $("status-text").textContent = t("status_transcribing", {
        idx: state.currentIndex,
        total: state.totalFiles,
        pct: Math.round(state.lastPct * 100),
        elapsed: fmtTime(elapsed),
        eta: etaPart,
      });
    }
  }

  window.__onBackendEvent = (ev) => {
    switch (ev.type) {
      case "queue_updated":
        state.queue = ev.queue;
        renderQueue();
        break;
      case "drop_result":
        $("drop-overlay").classList.add("hidden");
        state.queue = ev.queue;
        renderQueue();
        if (ev.busy) appendLog(t("log_busy_drop"), "warn");
        else if (ev.added > 0) appendLog(t("log_added", { n: ev.added }), "info");
        else appendLog(t("log_no_new"), "warn");
        break;
      case "log":
        appendLog(ev.text, ev.tag || "info");
        break;
      case "file_start":
        state.currentIndex = ev.index + 1;
        state.totalFiles = ev.total;
        state.fileStartMs = Date.now();
        state.transcribeStartMs = 0;
        state.lastPct = 0;
        state.dlInfo = null;
        state.firedMilestones = new Set();
        state.stage = "loading";
        state.queue = ev.queue;
        renderQueue();
        setProgressMode("indeterminate");
        appendLog(`━━━ [${ev.index + 1}/${ev.total}] ${ev.name} ━━━`, "header");
        updateTicker();
        break;
      case "stage":
        state.stage = ev.stage;
        if (ev.vram) {
          state.vram = ev.vram;
          renderVram();
        }
        if (ev.stage === "loading" || ev.stage === "decoding") {
          setProgressMode("indeterminate");
        } else if (ev.stage === "transcribing") {
          state.transcribeStartMs = Date.now();
          setProgressMode("determinate", 0);
        }
        updateTicker();
        break;
      case "download":
        state.stage = "downloading";
        state.dlInfo = ev;
        setProgressMode("downloading", ev.total > 0 ? (ev.done / ev.total) * 100 : 0);
        updateTicker();
        break;
      case "segment": {
        const preview = ev.text.length <= 96 ? ev.text : ev.text.slice(0, 93) + "...";
        const s = ev.start.toFixed(1).padStart(6, " ");
        const e = ev.end.toFixed(1).padStart(6, " ");
        appendLog(`  [${s}–${e}] ${preview}`, "segment");
        break;
      }
      case "progress":
        state.lastPct = ev.dur > 0 ? ev.pos / ev.dur : 0;
        setProgressMode("determinate", state.lastPct * 100);
        maybeLogMilestone(Math.round(state.lastPct * 100), ev.segs || 0);
        updateTicker();
        break;
      case "file_skipped":
        state.queue = ev.queue;
        renderQueue();
        appendLog(t("log_skipped", { name: ev.name }), "warn");
        break;
      case "file_done":
        state.queue = ev.queue;
        if (ev.vram) state.vram = ev.vram;
        renderQueue();
        renderVram();
        $("btn-open-out").disabled = false;
        setProgressMode("determinate", 100);
        appendLog(
          "✓ " +
            t("log_done", {
              out: ev.out_names,
              device: ev.device,
              compute: ev.compute,
              lang: ev.lang,
              prob: Number(ev.prob).toFixed(2),
              segs: ev.segs,
              sec: Number(ev.sec).toFixed(1),
            }),
          "success"
        );
        break;
      case "file_cancelled":
        state.queue = ev.queue;
        renderQueue();
        appendLog(t("log_cancelled", { name: ev.name }), "warn");
        break;
      case "file_error":
        state.queue = ev.queue;
        renderQueue();
        appendLog("✗ " + t("log_error", { name: ev.name, err: ev.err }), "error");
        break;
      case "batch_done":
        state.stage = "idle";
        if (ev.vram) state.vram = ev.vram;
        setProgressMode("determinate", ev.cancelled ? state.lastPct * 100 : 100);
        setRunningUI(false);
        const dot = $("log-dot");
        dot.classList.remove("active");
        dot.classList.add(ev.fail || ev.cancelled ? "warn" : "ok");
        if (ev.unloaded) appendLog(t("log_unloaded"), "warn");
        $("status-text").textContent = t(ev.cancelled ? "status_stopped" : "status_finished", {
          done: ev.done,
          skipped: ev.skipped,
          fail: ev.fail,
        });
        appendLog(
          t("log_batch_done", { done: ev.done, skipped: ev.skipped, fail: ev.fail }),
          ev.fail ? "warn" : "success"
        );
        if (!ev.cancelled && (ev.done > 0 || ev.fail === 0)) playDoneChime();
        break;
    }
  };

  function wireEvents() {
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".custom-select")) closeAllPopovers();
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeAllPopovers();
        $("drop-overlay").classList.add("hidden");
      }
    });

    $("model-trigger").addEventListener("click", (e) => {
      e.stopPropagation();
      const pop = $("model-popover");
      const open = pop.classList.contains("hidden");
      closeAllPopovers();
      if (open) {
        renderModelPopover();
        pop.classList.remove("hidden");
      }
    });

    $("lang-trigger").addEventListener("click", (e) => {
      e.stopPropagation();
      const pop = $("lang-popover");
      const open = pop.classList.contains("hidden");
      closeAllPopovers();
      if (open) {
        $("lang-search").value = "";
        renderLangPopover();
        pop.classList.remove("hidden");
        setTimeout(() => $("lang-search").focus(), 20);
      }
    });

    $("lang-search").addEventListener("input", renderLangPopover);

    $("existing-trigger").addEventListener("click", (e) => {
      e.stopPropagation();
      const pop = $("existing-popover");
      const open = pop.classList.contains("hidden");
      closeAllPopovers();
      if (open) {
        renderExistingPopover();
        pop.classList.remove("hidden");
      }
    });

    $("btn-fav").addEventListener("click", () => toggleFavorite(state.cfg.language));

    $("ui-lang-seg").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.cfg.ui_lang = btn.dataset.val;
        await window.pywebview.api.update_config({ ui_lang: state.cfg.ui_lang });
        applyLanguage();
      });
    });

    $("format-seg").querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.cfg.output_format = btn.dataset.val;
        await window.pywebview.api.update_config({ output_format: state.cfg.output_format });
        $("format-seg").querySelectorAll("button").forEach((b) => {
          b.classList.toggle("active", b.dataset.val === state.cfg.output_format);
        });
        syncTimestampToggle();
      });
    });

    $("chk-timestamps").addEventListener("change", async (e) => {
      state.cfg.include_timestamps = e.target.checked;
      await window.pywebview.api.update_config({ include_timestamps: e.target.checked });
    });

    $("chk-auto-unload").addEventListener("change", async (e) => {
      state.cfg.auto_unload = e.target.checked;
      await window.pywebview.api.update_config({ auto_unload: e.target.checked });
    });

    $("chk-live-preview").addEventListener("change", async (e) => {
      state.cfg.live_preview = e.target.checked;
      await window.pywebview.api.update_config({ live_preview: e.target.checked });
    });

    $("btn-browse-out").addEventListener("click", async () => {
      try {
        const res = await window.pywebview.api.pick_output_dir();
        state.cfg.output_dir = res.output_dir || "";
        renderOutputDir();
        if (res.has_output) $("btn-open-out").disabled = false;
      } catch (err) {
        appendLog(`Error: ${err}`, "error");
      }
    });

    $("btn-reset-out").addEventListener("click", async () => {
      const res = await window.pywebview.api.clear_output_dir();
      state.cfg.output_dir = "";
      renderOutputDir();
      $("btn-open-out").disabled = !res.has_output;
    });

    $("btn-add-files").addEventListener("click", async () => {
      try {
        const res = await window.pywebview.api.pick_files();
        state.queue = res.queue;
        renderQueue();
        if (res.added > 0) appendLog(t("log_added", { n: res.added }), "info");
      } catch (err) {
        appendLog(`Error: ${err}`, "error");
      }
    });

    $("btn-add-folder").addEventListener("click", async () => {
      try {
        const res = await window.pywebview.api.pick_folder();
        state.queue = res.queue;
        renderQueue();
        if (res.added > 0) appendLog(t("log_added", { n: res.added }), "info");
      } catch (err) {
        appendLog(`Error: ${err}`, "error");
      }
    });

    $("btn-clear").addEventListener("click", async () => {
      const res = await window.pywebview.api.clear_queue();
      state.queue = res.queue;
      renderQueue();
    });

    $("btn-unload").addEventListener("click", async () => {
      const res = await window.pywebview.api.unload_vram();
      state.vram = res.vram;
      renderVram();
      if (res.unloaded) appendLog(t("log_unloaded"), "warn");
    });

    $("btn-start").addEventListener("click", async () => {
      if (!state.queue.length) {
        appendLog(t("msg_no_files"), "warn");
        return;
      }
      setRunningUI(true);
      setProgressMode("indeterminate");
      try {
        const res = await window.pywebview.api.start_batch();
        if (!res || !res.started) {
          setRunningUI(false);
          setProgressMode("determinate", 0);
          if (res && res.reason === "empty") appendLog(t("msg_no_files"), "warn");
        }
      } catch (err) {
        setRunningUI(false);
        setProgressMode("determinate", 0);
        appendLog(`Error: ${err}`, "error");
      }
    });

    $("btn-stop").addEventListener("click", async () => {
      $("btn-stop").disabled = true;
      await window.pywebview.api.stop_batch();
      appendLog(t("log_stop_req"), "warn");
    });

    $("btn-open-out").addEventListener("click", () => {
      window.pywebview.api.open_output_folder();
    });

    $("btn-clear-log").addEventListener("click", () => {
      $("log-output").innerHTML = "";
    });

    $("btn-check-update").addEventListener("click", runUpdateCheck);
    $("btn-open-release").addEventListener("click", () => {
      const url = state.update.result && state.update.result.releaseUrl;
      if (url) window.pywebview.api.open_release_url(url);
    });
    $("btn-dismiss-update").addEventListener("click", () => {
      clearUpdateTimer();
      state.update.result = null;
      renderUpdateUI();
    });

    // Visual drag overlay feedback (only for OS file drags, not internal text selection)
    let dragDepth = 0;
    const isFileDrag = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
    window.addEventListener("dragenter", (e) => {
      if (!isFileDrag(e)) return;
      e.preventDefault();
      dragDepth++;
      $("drop-overlay").classList.remove("hidden");
    });
    window.addEventListener("dragover", (e) => {
      if (isFileDrag(e)) e.preventDefault();
    });
    window.addEventListener("dragleave", (e) => {
      if (!isFileDrag(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) $("drop-overlay").classList.add("hidden");
    });
    window.addEventListener("drop", (e) => {
      e.preventDefault();
      dragDepth = 0;
      $("drop-overlay").classList.add("hidden");
    });
    window.addEventListener("blur", () => {
      dragDepth = 0;
      $("drop-overlay").classList.add("hidden");
    });

    setInterval(updateTicker, 500);
  }

  async function init() {
    const data = await window.pywebview.api.get_init_state();
    state.version = data.version || "1.0.0";
    state.cfg = data.config;
    state.models = data.models;
    state.modelInfo = data.model_info;
    state.langCodes = data.language_codes;
    state.languages = data.languages;
    state.strings = data.strings;
    state.milestones = data.milestones || {};
    state.vram = data.vram;
    state.queue = data.queue;
    state.running = data.running;
    $("btn-open-out").disabled = !data.has_output;

    wireEvents();
    applyLanguage();
  }

  if (window.pywebview && window.pywebview.api) {
    init();
  } else {
    window.addEventListener("pywebviewready", init);
  }
})();
