(() => {
  "use strict";

  const STATE_META = {
    idle:          { pill: "REPOUSO",    label: "REPOUSO",             color: "#22D3EE" },
    wake_detected: { pill: "OUVINDO",    label: "ATIVAÇÃO DETECTADA",  color: "#34F5A0" },
    listening:     { pill: "OUVINDO",    label: "OUVINDO",             color: "#34F5A0" },
    thinking:      { pill: "PENSANDO",   label: "PENSANDO",            color: "#A78BFA" },
    speaking:      { pill: "FALANDO",    label: "FALANDO",             color: "#FFB547" },
    acting:        { pill: "EXECUTANDO", label: "EXECUTANDO",          color: "#F472B6" },
    executing:     { pill: "EXECUTANDO", label: "EXECUTANDO",          color: "#F472B6" },
    error:         { pill: "ERRO",       label: "ERRO",                color: "#FF4D6D" },
    alert:         { pill: "ERRO",       label: "ERRO",                color: "#FF4D6D" },
  };

  let currentState = "idle";
  let currentView = "core";
  let activeDrawer = null; // null | "chat" | "hoje" | "mundo"
  let lastStatus = null;
  let lastGodsEye = null;
  let godsEyeInFlight = null;
  let godsEyeLastError = null;
  let mapMarkers = [];
  let telemetryHistory = [];
  let audioLevel = 0.08;
  let activeStreamId = null;
  let activeStreamBodyEl = null;
  let explodeActive = false;
  let lastUiActionSig = "";
  let lastUiActionTs = 0;
  let core3d = null;
  let perfMode = "equilibrado";

  // Módulos desacoplados v7.0–v10.0 (voice_tts, island, office, v9_panels, gods_eye_globe, connections_v10)
  let voiceMod = null;
  let islandMod = null;
  let officeMod = null;
  let v9Mod = null;
  let godsEyeGlobe = null;
  let connectionsMod = null;
  let commandPalette = null;

  // Briefing proativo
  let currentBriefing = null;
  let briefingStepIdx = 0;
  let spaceHeld = false;

  const $ = (id) => document.getElementById(id);

  function getAppVersionTag() {
    const meta = document.querySelector('meta[name="jarvis-version"]');
    const ver = meta ? (meta.getAttribute("content") || "").trim() : "";
    if (ver) return ver.startsWith("v") ? ver : `v${ver}`;
    return lastStatus?.version_tag || "";
  }

  function getCsrfToken() {
    const meta = document.querySelector('meta[name="jarvis-csrf-token"]');
    return meta ? (meta.getAttribute("content") || "").trim() : "";
  }

  function authHeaders(extra = {}) {
    const token = getCsrfToken();
    const out = { ...extra };
    if (token) out["X-Jarvis-Token"] = token;
    return out;
  }

  // -------------------- UTILITÁRIOS --------------------
  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function safeHttpUrl(url) {
    const s = String(url || "").trim();
    return /^https?:\/\//i.test(s) ? s : "";
  }

  function showToast(msg, durationMs = 3200, type = "info") {
    const legacy = $("hud-toast");
    if (legacy) legacy.textContent = msg;

    const stack = $("hud-toast-stack");
    if (!stack) {
      if (legacy) {
        legacy.classList.remove("hidden");
        setTimeout(() => legacy.classList.add("hidden"), durationMs);
      }
      return;
    }
    const item = document.createElement("div");
    item.className = `hud-toast-item ${type !== "info" ? type : ""}`.trim();
    item.textContent = msg;
    stack.appendChild(item);
    while (stack.children.length > 4) stack.removeChild(stack.firstChild);
    setTimeout(() => {
      item.style.opacity = "0";
      item.style.transform = "translateY(-6px)";
      item.style.transition = "opacity .2s ease, transform .2s ease";
      setTimeout(() => item.remove(), 220);
    }, Math.max(1200, Number(durationMs) || 3200));
  }

  // -------------------- ABERTURA ANIMADA (<= 2s, PULÁVEL) --------------------
  function initBootIntro() {
    const overlay = $("hud-boot-intro");
    if (!overlay) return;
    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const seen = (() => {
      try { return sessionStorage.getItem("jarvis_boot_seen") === "1"; } catch (_) { return false; }
    })();

    let dismissed = false;
    const dismiss = () => {
      if (dismissed) return;
      dismissed = true;
      overlay.classList.add("done");
      try { sessionStorage.setItem("jarvis_boot_seen", "1"); } catch (_) {}
      setTimeout(() => overlay.remove(), 380);
    };

    if (reduced || seen || window.JarvisState?.shouldAutoStartDemoFromUrl?.()) {
      overlay.remove();
      return;
    }

    $("boot-skip-btn")?.addEventListener("click", dismiss);
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) dismiss();
    });
    setTimeout(dismiss, 1650);
  }

  // -------------------- PAINÉIS SOB DEMANDA & POPOVER [MAIS] --------------------
  const VALID_DRAWERS = ["chat", "hoje", "mundo"];

  function closeMorePopover() {
    const pop = $("more-actions-popover");
    const btn = $("btn-more-actions");
    if (pop) pop.classList.add("hidden");
    if (btn) btn.setAttribute("aria-expanded", "false");
  }

  function toggleMorePopover(forceState = null) {
    const pop = $("more-actions-popover");
    const btn = $("btn-more-actions");
    if (!pop) return;
    const willOpen = forceState !== null ? Boolean(forceState) : pop.classList.contains("hidden");
    pop.classList.toggle("hidden", !willOpen);
    if (btn) btn.setAttribute("aria-expanded", willOpen ? "true" : "false");
  }

  function openDrawer(name) {
    if (!VALID_DRAWERS.includes(name)) return;
    if (currentView !== "core") switchView("core");
    closeMorePopover();
    activeDrawer = name;
    VALID_DRAWERS.forEach((d) => {
      $(`drawer-${d}`)?.classList.toggle("on", d === name);
    });
    $("view-core")?.classList.add("drawer-open");
    document.querySelectorAll("[data-open-drawer]").forEach((b) => {
      b.classList.toggle("active", b.dataset.openDrawer === name);
    });
    if (name === "mundo" && !lastGodsEye) loadGodsEye(false);
    window.JarvisSounds?.play?.("drawer");
    if (core3d) setTimeout(() => core3d.resize(), 340);
  }

  function closeDrawer() {
    activeDrawer = null;
    VALID_DRAWERS.forEach((d) => $(`drawer-${d}`)?.classList.remove("on"));
    $("view-core")?.classList.remove("drawer-open");
    document.querySelectorAll("[data-open-drawer]").forEach((b) => b.classList.remove("active"));
    if (core3d) setTimeout(() => core3d.resize(), 340);
  }

  function toggleDrawer(name) {
    if (activeDrawer === name) closeDrawer();
    else openDrawer(name);
  }

  let clapBadgeTimer = null;
  function flashCoreBadge(text, durationMs = 2400) {
    const badge = $("clap-flash-badge");
    if (!badge) return;
    badge.textContent = text;
    badge.classList.add("visible");
    clearTimeout(clapBadgeTimer);
    clapBadgeTimer = setTimeout(() => badge.classList.remove("visible"), durationMs);
  }

  let sessionReloadPending = false;

  function maybeReloadOnStaleSession(status, errMsg) {
    if (sessionReloadPending || status !== 403) return false;
    if (!/Token criptogr/i.test(String(errMsg || ""))) return false;
    const now = Date.now();
    try {
      const last = Number(sessionStorage.getItem("jarvis_last_resync_ts") || "0");
      if (now - last < 12000) return false;
      sessionStorage.setItem("jarvis_last_resync_ts", String(now));
    } catch (_) {}
    sessionReloadPending = true;
    showToast("Sessão do HUD reiniciada — sincronizando token local...", 2200, "warn");
    setTimeout(() => window.location.reload(), 350);
    return true;
  }

  async function apiJson(url, options = {}) {
    const mergedOpts = { ...options, headers: authHeaders(options.headers || {}) };
    const res = await fetch(url, mergedOpts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok && !data.error) data.error = `HTTP ${res.status}`;
    if (res.status === 403) maybeReloadOnStaleSession(res.status, data.error);
    return data;
  }

  function setAudioEnergy(lvl, source = "mic") {
    audioLevel = Number(lvl) || 0.08;
    if (window.JarvisState && typeof window.JarvisState.setAudioLevel === "function") {
      window.JarvisState.setAudioLevel(audioLevel, source);
    } else if (core3d) {
      core3d.setAudioLevel(audioLevel);
    }
  }

  // -------------------- RELÓGIO --------------------
  function updateClock() {
    if (document.hidden) return;
    const el = $("live-datetime");
    if (!el) return;
    const now = new Date();
    const dateStr = now.toLocaleDateString("pt-BR", { day: "2-digit", month: "short", year: "numeric" }).toUpperCase();
    const timeStr = now.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    el.textContent = `${dateStr} | ${timeStr}`;
  }

  // -------------------- ESTADO & NAVEGAÇÃO --------------------
  function applyState(state, detail = "", opts = {}) {
    if (window.JarvisState && typeof window.JarvisState.transition === "function") {
      currentState = window.JarvisState.transition(state, detail, opts);
      return currentState;
    }
    const s = STATE_META[state] ? state : "idle";
    currentState = s;
    document.body.dataset.state = s;
    const meta = STATE_META[s];
    if ($("state-pill-text")) $("state-pill-text").textContent = meta.pill;
    else if ($("state-pill")) $("state-pill").textContent = meta.pill;
    if ($("state-label")) $("state-label").textContent = meta.label;
    if (detail && $("state-detail")) $("state-detail").textContent = detail;
    if (detail && $("island-status-text")) $("island-status-text").textContent = detail;
    if (core3d) core3d.setState(s);

    const hfBtn = $("handsfree-btn");
    if (hfBtn) hfBtn.classList.toggle("recording", s === "listening");
    return s;
  }

  function openIslandDrawer(tabName = null) { islandMod?.openIslandDrawer(tabName); }
  function renderRemindersList(reminders) { islandMod?.renderRemindersList(reminders); }
  function renderConfirmation(pending) { islandMod?.renderConfirmation(pending); }
  function openArtifactModal(delivery) { officeMod?.openArtifactModal(delivery); }
  function renderOfficePanels(office) { officeMod?.renderOfficePanels(office); }
  function drawAgentsOfficeGraph() { officeMod?.drawGraph(); }
  function stopAllSpeech() { voiceMod?.stopAllSpeech(); }
  function speakBrowserTTS(text) { voiceMod?.speakBrowserTTS(text); }
  function speakResponseFull(text, allowBrowserFallback = true) { return voiceMod?.speakResponseFull(text, allowBrowserFallback); }
  function triggerHandsFreeListen() { return voiceMod?.triggerHandsFreeListen(); }
  function startRecording() { return voiceMod?.startRecording(); }
  function stopRecording() { return voiceMod?.stopRecording(); }
  function enqueueStreamedSentence(streamId, sentence, doneFlag) { voiceMod?.enqueueStreamedSentence(streamId, sentence, doneFlag); }

  function switchView(view) {
    const valid = ["core", "gods-eye", "agents", "workspaces", "cyber-lab", "connections", "polyglot"];
    const target = valid.includes(view) ? view : "core";
    const changed = target !== currentView;

    const applyViewDOM = () => {
      currentView = target;
      document.body.dataset.view = target;
      window.JarvisRAF?.setActiveView(target);
      if (target !== "core") closeMorePopover();

      valid.forEach((v) => {
        const sec = $(`view-${v}`);
        const tab = $(`tab-${v}`);
        if (sec) sec.classList.toggle("hidden", v !== target);
        if (tab) tab.classList.toggle("active", v === target);
      });
    };

    const allowVT =
      changed &&
      typeof document.startViewTransition === "function" &&
      perfMode !== "eco" &&
      !window.JarvisRAF?.isReducedMotion?.();

    if (allowVT) {
      try { document.startViewTransition(() => applyViewDOM()); } catch (_) { applyViewDOM(); }
    } else {
      applyViewDOM();
    }

    if (core3d) {
      if (typeof core3d.setPaused === "function") core3d.setPaused(target !== "core");
      else core3d.paused = target !== "core";
    }
    officeMod?.setVisible(target === "agents");
    if (godsEyeGlobe) {
      if (target === "gods-eye") godsEyeGlobe.start();
      else godsEyeGlobe.stop();
    }
    if (target === "core" && core3d) core3d.resize();
    if (target === "gods-eye") {
      if (lastGodsEye) {
        renderGodsEyePanel(lastGodsEye);
      } else if (godsEyeLastError) {
        renderGodsEyeError(godsEyeLastError);
      } else {
        renderGodsEyeLoadingState();
        loadGodsEye(false);
      }
    }
    if (target === "workspaces") v9Mod?.refreshWorkspaces();
    if (target === "cyber-lab") v9Mod?.refreshCyberLab();
    if (target === "connections") connectionsMod?.refreshConnections();
    if (target === "polyglot" || target === "agents") loadStatus();
  }

  function setHudMode(mode) {
    const m = mode === "widget" ? "widget" : (mode === "island" ? "island" : "full");
    document.body.dataset.mode = m;
    if ($("widget-mode-btn")) {
      $("widget-mode-btn").textContent = m === "widget" ? "HUD Completo" : "Widget";
    }
    if (m === "island") {
      if (core3d && typeof core3d.setPaused === "function") core3d.setPaused(true);
      officeMod?.setVisible(false);
      openIslandDrawer("reminders");
    } else if (m === "widget") {
      switchView("core");
    } else if (currentView === "core" && core3d && typeof core3d.setPaused === "function") {
      core3d.setPaused(false);
    }
    if (core3d) setTimeout(() => core3d.resize(), 60);
  }

  function handleUiAction(action) {
    if (!action || typeof action !== "object") return;
    const sig = JSON.stringify(action);
    const now = Date.now();
    if (sig === lastUiActionSig && (now - lastUiActionTs) < 600) return;
    lastUiActionSig = sig;
    lastUiActionTs = now;
    if (action.action === "switch_view" && action.view) {
      if (document.body.dataset.mode !== "full" && action.view !== "core") setHudMode("full");
      switchView(action.view);
      if (action.view === "gods-eye") {
        if (action.city && $("ge-city-input")) $("ge-city-input").value = action.city;
        loadGodsEye(false);
      }
      const names = {
        "gods-eye": "Olho de Deus 3D",
        core: "Núcleo 3D",
        agents: "HQ 6 Andares",
        workspaces: "Workspaces & IA",
        "cyber-lab": "Cibersegurança // Lab WSL",
        connections: "Conexões Plug-and-Play",
        polyglot: "Poliglota & Doctor",
      };
      showToast(`Tela alternada para: ${names[action.view] || action.view}`);
    } else if (action.action === "set_mode" && action.mode) {
      setHudMode(action.mode);
    } else if (action.action === "show_briefing" && action.briefing) {
      switchView("core");
      showBriefing(action.briefing);
    } else if (action.action === "open_island") {
      const card = action.card === "confirmation" ? "confirm" : (action.card || "reminders");
      openIslandDrawer(card);
      if (card === "reminders") {
        apiJson("/api/reminders").then((r) => renderRemindersList(r.reminders || [])).catch(() => {});
      }
    } else if (action.action === "open_artifact" && action.delivery) {
      openArtifactModal(action.delivery);
    }
  }

  // -------------------- BRIEFING PROATIVO --------------------
  function showBriefing(briefing) {
    currentBriefing = briefing;
    briefingStepIdx = 0;
    const overlay = $("briefing-overlay");
    if (!overlay) return;
    overlay.classList.remove("hidden");
    renderBriefingCard();
  }

  function hideBriefing() {
    $("briefing-overlay")?.classList.add("hidden");
  }

  function getBriefingSlides(b) {
    const slides = [
      {
        key: "clima",
        label: "CLIMA & MERCADO",
        html: `
          <div class="briefing-card-title">${escapeHtml(b.salutation || "Briefing")}, Senhor (${escapeHtml(b.time || "")})</div>
          <div class="briefing-item"><strong>Clima:</strong> ${escapeHtml(b.weather_summary || "Sem dados")}</div>
          <div class="briefing-item"><strong>Mercado:</strong> ${escapeHtml(b.usd_text || "Offline")}</div>
        `,
      },
      {
        key: "agenda",
        label: `AGENDA (${(b.agenda || []).length})`,
        html: `
          <div class="briefing-card-title">COMPROMISSOS &amp; ROTINA</div>
          ${
            (b.agenda || []).length
              ? (b.agenda || []).map((a) => `<div class="briefing-item"><strong>${escapeHtml(a.time)}</strong> — ${escapeHtml(a.title)} <span style="opacity:.7">[${escapeHtml(a.source)}]</span></div>`).join("")
              : `<div class="briefing-item">Agenda livre no momento, Senhor.</div>`
          }
        `,
      },
      {
        key: "emails",
        label: `E-MAILS (${(b.emails_attention || []).length})`,
        html: `
          <div class="briefing-card-title">TRIAGEM EXECUTIVA (${escapeHtml((b.email_source || "em espera").toUpperCase())})</div>
          ${
            b.email_source === "standby"
              ? `<div class="briefing-item">Conector de e-mail em espera. Configure IMAP ou Gmail OAuth no .env quando desejar ativar triagem automática.</div>`
              : `<div class="briefing-item"><strong>${(b.emails_attention || []).length}</strong> pede(m) atenção | <strong>${b.emails_consolidated_count || 0}</strong> consolidado(s).</div>` +
                (b.emails_attention || []).map((e) => `<div class="briefing-item"><strong>${escapeHtml(e.subject)}</strong><br/><span style="opacity:.75">${escapeHtml(e.sender)}</span></div>`).join("")
          }
        `,
      },
      {
        key: "noticias",
        label: "NOTÍCIAS",
        html: `
          <div class="briefing-card-title">MANCHETES DO DIA</div>
          ${
            (b.headlines || []).length
              ? (b.headlines || []).map((h) => `<div class="briefing-item">${escapeHtml(h.title)} <span style="opacity:.65">(${escapeHtml(h.source)})</span></div>`).join("")
              : `<div class="briefing-item">Nenhuma manchete carregada no momento.</div>`
          }
        `,
      },
    ];

    if ((b.private_observations_count || 0) > 0) {
      slides.push({
        key: "privado",
        label: `PRIVADO (${b.private_observations_count})`,
        isPrivate: true,
        html: b.requires_private_consent
          ? `
            <div class="briefing-card-title">CONTROLE DE PRIVACIDADE</div>
            <div class="briefing-item">Há <strong>${b.private_observations_count}</strong> observação(ões) privada(s) registrada(s). Deseja liberar a leitura agora?</div>
          `
          : `
            <div class="briefing-card-title">OBSERVAÇÕES PRIVADAS AUTORIZADAS</div>
            ${(b.private_observations || []).map((o) => `<div class="briefing-item">${escapeHtml(o)}</div>`).join("")}
          `,
      });
    }
    return slides;
  }

  function renderBriefingCard() {
    if (!currentBriefing) return;
    const slides = getBriefingSlides(currentBriefing);
    briefingStepIdx = Math.max(0, Math.min(slides.length - 1, briefingStepIdx));

    const stepsEl = $("briefing-steps");
    if (stepsEl) {
      stepsEl.innerHTML = slides
        .map((s, idx) => `<span class="briefing-step-pill ${idx === briefingStepIdx ? "active" : ""}" data-bidx="${idx}">${escapeHtml(s.label)}</span>`)
        .join("");
      stepsEl.querySelectorAll("[data-bidx]").forEach((pill) => {
        pill.addEventListener("click", () => {
          briefingStepIdx = Number(pill.dataset.bidx);
          renderBriefingCard();
        });
      });
    }

    const slide = slides[briefingStepIdx];
    if ($("briefing-body")) $("briefing-body").innerHTML = slide.html;

    const extra = $("briefing-extra-actions");
    if (extra) {
      if (slide.isPrivate && currentBriefing.requires_private_consent) {
        extra.innerHTML = `<button id="briefing-unlock-priv" class="hud-btn primary tiny-btn">Autorizar Leitura Privada</button>`;
        $("briefing-unlock-priv")?.addEventListener("click", async () => {
          const data = await apiJson("/api/briefing?private=1");
          currentBriefing = data;
          renderBriefingCard();
          if (data.private_observations?.length) speakResponseFull(data.private_observations.join(". "), true);
        });
      } else {
        extra.innerHTML = `<button id="briefing-speak-btn" class="hud-btn subtle tiny-btn">🔊 Ouvir Resumo</button>`;
        $("briefing-speak-btn")?.addEventListener("click", () => speakResponseFull(currentBriefing.spoken_summary || "", true));
      }
    }
  }

  // -------------------- CHAT & COMANDOS --------------------
  function appendChatMessage(role, text, meta = "") {
    const feed = $("chat-feed");
    if (!feed) return;
    $("chat-loading-skeleton")?.remove();
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    if (meta) {
      const m = document.createElement("div");
      m.className = "msg-meta";
      m.textContent = meta;
      div.appendChild(m);
    }
    const body = document.createElement("div");
    body.textContent = text;
    div.appendChild(body);
    feed.appendChild(div);
    // Mantém histórico DOM enxuto (máximo 40 bolhas para não gastar RAM!)
    while (feed.children.length > 40) feed.removeChild(feed.firstChild);
    feed.scrollTop = feed.scrollHeight;
  }

  async function sendCommand(text, silentEcho = false) {
    const clean = (text || "").trim();
    if (!clean) return;

    // Atalhos instantâneos de abertura/fechamento dos painéis sob demanda
    const low = clean.toLowerCase();
    if (/^(fechar|esconder|ocultar)\s+(painel|pain[eé]is|conversa|tudo|janela)$/.test(low) || /^voltar(\s+ao\s+n[uú]cleo)?$/.test(low)) {
      closeDrawer();
      closeMorePopover();
      applyState("idle", "Núcleo em foco.");
      return;
    }
    if (/^(abrir\s+)?(conversa|chat|hist[oó]rico)$/.test(low)) {
      openDrawer("chat");
      return;
    }
    if (/^(abrir\s+)?(hoje|agenda|sistema|sa[uú]de\s+do\s+pc|telemetria)$/.test(low)) {
      openDrawer("hoje");
      return;
    }
    if (/^(abrir\s+)?(mundo|clima\s+global|painel\s+mundo)$/.test(low)) {
      openDrawer("mundo");
      return;
    }

    if (currentView === "core") {
      if (/\b(agenda|rotina|cpu|ram|mem[oó]ria|segundo\s+c[eé]rebro)\b/i.test(clean) && activeDrawer === "hoje") {
        // Mantém Hoje & PC aberto enquanto responde
      } else if (/\b(clima|tempo|d[oó]lar|mercado|ibovespa|iss)\b/i.test(clean) && activeDrawer === "mundo") {
        // Mantém Mundo aberto enquanto responde
      } else if (!activeDrawer) {
        openDrawer("chat");
      }
    }

    if (!silentEcho) appendChatMessage("user", clean, "VOCÊ");
    applyState("thinking", "Processando comando...");

    try {
      const data = await apiJson("/api/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: clean }),
      });

      const meta = `J.A.R.V.I.S. • ${data.skill_name || "núcleo"}`;
      if (activeStreamBodyEl) {
        activeStreamBodyEl.textContent = data.text || data.error || "Sem resposta.";
        const parentMeta = activeStreamBodyEl.parentElement?.querySelector(".msg-meta");
        if (parentMeta) parentMeta.textContent = meta;
        activeStreamBodyEl = null;
        activeStreamId = null;
      } else {
        appendChatMessage("assistant", data.text || data.error || "Sem resposta.", meta);
      }
      officeMod?.onCommsReply(data.text || data.error || "Sem resposta.", meta);
      renderConfirmation(data.pending_confirmation);
      if (data.delivery) openArtifactModal(data.delivery);
      if (data.ui_action) handleUiAction(data.ui_action);

      const alreadyStreamedVoice = Number(data.streamed_sentences || 0) > 0 && Boolean(voiceMod?.isStreamedVoiceActive());
      if (alreadyStreamedVoice) {
        // Sentenças já foram/estão sendo faladas em tempo real pelo streaming incremental!
      } else if (data.tts_ready && data.text) {
        speakResponseFull(data.text, true);
      } else if ($("browser-tts-toggle")?.checked && data.text && lastStatus?.voice?.mode !== "text") {
        speakBrowserTTS(data.text);
      } else {
        applyState(data.state || "idle", "Pronto.");
      }

      loadStatus();
    } catch (err) {
      activeStreamBodyEl = null;
      activeStreamId = null;
      appendChatMessage("assistant", `Erro de comunicação com o núcleo local: ${err.message}`, "ERRO");
      applyState("error", "Falha de comunicação local.");
      showToast(`Erro local: ${err.message}`, 4200, "err");
    }
  }

  // -------------------- STATUS & TELEMETRIA (LEVE) --------------------
  async function loadStatus() {
    if (document.hidden && lastStatus) return;
    try {
      const data = await apiJson("/api/status");
      lastStatus = data;
      if (data.audio_gate || data.voice?.audio_gate) {
        officeMod?.updateCommsGateBadge(data.audio_gate || data.voice.audio_gate);
      }

      const sys = data.system || {};
      if ($("ping-val")) $("ping-val").textContent = sys.network_ping_ms != null ? `${sys.network_ping_ms} ms` : "LOCAL";

      const bat = sys.battery_percent;
      if ($("battery-bar")) $("battery-bar").style.width = `${bat != null ? bat : 100}%`;
      if ($("battery-val")) $("battery-val").textContent = bat != null ? `${bat}% ${sys.battery_plugged ? "⚡" : ""}` : "AC ⚡";

      const loadPct = Math.round(((sys.cpu_percent || 0) + (sys.ram_percent || 0)) / 2);
      const cells = document.querySelectorAll("#power-matrix .pm-cell");
      const activeCells = Math.max(2, Math.min(7, Math.round((100 - loadPct * 0.45) / 14)));
      cells.forEach((c, idx) => {
        c.className = "pm-cell";
        if (idx < activeCells) c.classList.add(loadPct > 78 ? "warn" : "on");
      });

      const ge = data.gods_eye || {};
      if ($("live-coords") && ge.focus_city) {
        const latStr = ge.focus_lat != null ? `${Number(ge.focus_lat).toFixed(2)}°` : "";
        const lonStr = ge.focus_lon != null ? `${Number(ge.focus_lon).toFixed(2)}°` : "";
        $("live-coords").textContent = `${ge.focus_city.toUpperCase()}, ${(ge.focus_region || "").toUpperCase()} • ${latStr}, ${lonStr}`;
      }

      const faceWrap = $("custom-face-wrap");
      const faceImg = $("custom-face-img");
      if (data.has_custom_face && faceWrap && faceImg) {
        faceImg.src = `/api/ui/face?v=${data.face_version || 1}`;
        faceWrap.classList.remove("hidden");
        $("reset-face-btn")?.classList.remove("hidden");
      } else if (faceWrap) {
        faceWrap.classList.add("hidden");
        $("reset-face-btn")?.classList.add("hidden");
      }

      const agendaList = $("agenda-list");
      if (agendaList) {
        const routine = data.routine || [];
        agendaList.innerHTML = routine.length
          ? routine.slice(0, 5).map((r) => `<div class="agenda-item"><span class="agenda-time">${escapeHtml(r.time)}</span><span>${escapeHtml(r.title)}</span></div>`).join("")
          : `<div class="hud-empty-state"><strong>Agenda livre hoje</strong><span class="hud-empty-hint">Diga ou digite "adicionar rotina 09:00 Estudar IA".</span></div>`;
      }

      const agents = data.agents || [];
      const tasks = data.tasks || { active: 0, items: [] };
      const llm = data.llm || {};
      const maestri = data.maestri || {};

      if ($("cog-agents-count")) $("cog-agents-count").textContent = `${agents.length} especialistas`;
      if ($("cog-tasks-count")) $("cog-tasks-count").textContent = `${tasks.active || 0} em execução`;
      if ($("llm-status")) $("llm-status").textContent = llm.configured ? `${llm.provider} (${llm.healthy_keys}/${llm.total_keys})` : "offline";
      if ($("cog-maestri-status")) {
        $("cog-maestri-status").textContent = maestri.canvas_connected
          ? "CANVAS ONLINE"
          : (maestri.app_installed ? `INSTALADO (${maestri.exported_roles} papéis)` : "EM ESPERA");
      }
      if ($("local-mode-select") && llm.local_first_mode) $("local-mode-select").value = llm.local_first_mode;

      const ollama = llm.local_ollama || {};
      const oBadge = $("ollama-badge");
      if (oBadge) {
        oBadge.textContent = ollama.reachable ? `OLLAMA ATIVO` : "OLLAMA OFF";
        oBadge.classList.toggle("online", Boolean(ollama.reachable));
      }

      // Sincronia calculada exclusivamente de métricas reais do backend
      let syncPct = llm.configured ? 92.0 : 58.0;
      if (agents.length > 0) syncPct += 5.0;
      if ((sys.cpu_percent || 0) > 85) syncPct -= 6;
      if ((sys.ram_percent || 0) > 90) syncPct -= 6;
      syncPct = Math.max(35, Math.min(99.5, syncPct));
      if ($("neural-sync-pct")) $("neural-sync-pct").textContent = `${syncPct.toFixed(0)}%`;
      const arc = $("neural-sync-arc");
      if (arc) arc.style.strokeDashoffset = String(276.46 * (1 - syncPct / 100));

      const cpu = Number(sys.cpu_percent || 0);
      const ram = Number(sys.ram_percent || 0);
      const disk = Number(sys.disk_used_percent || 0);
      if ($("cpu-val")) $("cpu-val").textContent = `${cpu.toFixed(0)}%`;
      if ($("cpu-bar")) $("cpu-bar").style.width = `${Math.min(100, cpu)}%`;
      if ($("ram-val")) $("ram-val").textContent = `${ram.toFixed(0)}%`;
      if ($("ram-bar")) $("ram-bar").style.width = `${Math.min(100, ram)}%`;
      if ($("disk-val")) $("disk-val").textContent = `${disk.toFixed(0)}%`;
      if ($("disk-bar")) $("disk-bar").style.width = `${Math.min(100, disk)}%`;

      const ramHint = $("ram-health-hint");
      if (ramHint) {
        if (ram >= 90) {
          ramHint.classList.remove("hidden");
          ramHint.innerHTML = `<span>⚠ RAM em <strong>${ram.toFixed(0)}%</strong> — modo Econômico reduz o uso de GPU/RAM.</span>`;
        } else {
          ramHint.classList.add("hidden");
        }
      }

      if (Array.isArray(sys.history) && sys.history.length) telemetryHistory = sys.history;

      const kb = data.knowledge_base || {};
      if ($("hd-status")) $("hd-status").textContent = kb.using_external_drive ? "HD EXTERNO ATIVO" : "FALLBACK LOCAL";
      if ($("kb-count")) $("kb-count").textContent = `${kb.entries || 0}`;
      if ($("sync-status")) $("sync-status").textContent = String(kb.pending_sync_count || 0);
      if ($("voice-status")) $("voice-status").textContent = `${data.voice?.tts_engine || "nenhum"}`;

      const clap = data.clap || {};
      $("clap-toggle-btn")?.classList.toggle("active", Boolean(clap.running));
      if ($("clap-btn-lbl")) $("clap-btn-lbl").textContent = clap.running ? "ATIVO" : "PALMAS";
      if ($("foot-claps")) $("foot-claps").textContent = clap.running ? `OUVINDO (${Math.round((clap.sensitivity || 0.65) * 100)}%)` : "EM ESPERA";

      const ints = data.integrations || {};
      const activeInts = Object.entries(ints).filter(([, v]) => Boolean(v)).length;
      if ($("integrations-status")) $("integrations-status").textContent = `${activeInts} ativos`;
      if ($("foot-uptime")) $("foot-uptime").textContent = `${Number(sys.uptime_hours || 0).toFixed(1)}h • CPU ${cpu.toFixed(0)}% • RAM ${ram.toFixed(0)}%`;
      if ($("foot-protocol")) {
        $("foot-protocol").textContent = sys.take_control_active ? "CONTROLE TOTAL ATIVO" : "MODO ASSISTENTE";
        $("foot-protocol").className = sys.take_control_active ? "c-gold" : "c-cyan";
      }
      if ($("foot-boot")) {
        $("foot-boot").textContent = sys.boot_autostart ? "ATIVO" : "DESATIVADO";
        $("foot-boot").className = sys.boot_autostart ? "c-emerald" : "";
      }
      if ($("toggle-boot-btn")) {
        $("toggle-boot-btn").textContent = sys.boot_autostart ? "Remover Início no Windows" : "Ativar Início no Windows";
      }

      renderConfirmation(data.pending_confirmation);
      if (Array.isArray(data.reminders)) renderRemindersList(data.reminders);
      if (data.office) {
        officeMod?.setSnapshot(data.office);
        if (currentView === "agents") renderOfficePanels(data.office);
      }
      if (data.gesture_3d && $("gesture-cam-btn")) {
        const g = data.gesture_3d;
        $("gesture-cam-btn").textContent = g.running ? "Gestos: ON" : "Gestos: OFF";
      }
      if (currentView === "agents") renderAgentsView(data);
      if (currentView === "polyglot") renderPolyglotView(data);
    } catch (_) {}
  }

  // -------------------- ABAS AGENTES & POLIGLOTA --------------------
  function renderAgentsView(data) {
    const agents = data.agents || [];
    const roster = $("agents-roster");
    const select = $("dispatch-agent-select");
    if (roster) {
      roster.innerHTML = agents
        .map((ag) => `
          <div class="roster-card">
            <div class="roster-card-info">
              <div class="roster-card-title">${escapeHtml(ag.name.toUpperCase())} <span style="opacity:.65;font-size:.62rem">[${escapeHtml(ag.preferred_language || "python")}${ag.builtin ? " • núcleo" : " • customizado"}]</span></div>
              <div class="roster-card-desc">${escapeHtml(ag.specialty)}</div>
            </div>
            <button class="hud-btn subtle tiny-btn" data-pick-agent="${escapeHtml(ag.name)}">Selecionar</button>
          </div>
        `).join("");
      roster.querySelectorAll("[data-pick-agent]").forEach((btn) => {
        btn.addEventListener("click", () => {
          if (select) select.value = btn.dataset.pickAgent;
          $("dispatch-goal-input")?.focus();
        });
      });
    }
    if (select) {
      const prev = select.value;
      select.innerHTML = agents.map((ag) => `<option value="${escapeHtml(ag.name)}">${escapeHtml(ag.name)} — ${escapeHtml(ag.specialty.slice(0, 42))}</option>`).join("");
      if (prev && agents.some((a) => a.name === prev)) select.value = prev;
    }

    const maestri = data.maestri || {};
    const mBox = $("maestri-status-box");
    if (mBox) {
      mBox.innerHTML = `
        <strong>Situação:</strong> ${maestri.canvas_connected ? "Conectado ao Canvas Maestri (MAESTRI_PIPE ativo)" : "Modo Independente (pronto para abrir ou sincronizar papéis)"}<br/>
        <strong>Aplicativo:</strong> ${maestri.app_installed ? escapeHtml(maestri.app_path) : "Não localizado"}<br/>
        <strong>CLI Nativa:</strong> ${maestri.cli_available ? escapeHtml(maestri.cli_path) : "Não encontrada"}<br/>
        <strong>Papéis exportados (.maestri/roles):</strong> ${maestri.exported_roles || 0}
      `;
    }

    const tasksList = $("bg-tasks-list");
    const items = (data.tasks && data.tasks.items) || [];
    if (tasksList) {
      tasksList.innerHTML = items.length
        ? items.map((t) => `
            <div class="roster-card">
              <div class="roster-card-info">
                <div class="roster-card-title">#${escapeHtml(t.task_id)} [${escapeHtml(t.status.toUpperCase())}] ${escapeHtml(t.title)}</div>
                <div class="roster-card-desc">${escapeHtml(t.summary || t.error || "Em execução...")}</div>
              </div>
            </div>
          `).join("")
        : `<div class="agenda-empty">Nenhuma tarefa em segundo plano registrada ainda.</div>`;
    }
  }

  function renderPolyglotView(data) {
    const poly = data.polyglot || {};
    const rtGrid = $("polyglot-runtimes-grid");
    if (rtGrid) {
      rtGrid.innerHTML = Object.entries(poly.runtimes || {})
        .map(([lang, info]) => `<span class="runtime-pill ${info.available ? "" : "off"}">${escapeHtml(lang.toUpperCase())}: ${escapeHtml(info.mode || (info.available ? "ativo" : "off"))}</span>`)
        .join("");
    }

    const modList = $("polyglot-modules-list");
    if (modList) {
      const mods = poly.modules || [];
      modList.innerHTML = mods.length
        ? mods.map((m) => `
            <div class="roster-card">
              <div class="roster-card-info">
                <div class="roster-card-title">${escapeHtml(m.name)}</div>
                <div class="roster-card-desc">${m.size_bytes} bytes • ${escapeHtml(m.ext)}</div>
              </div>
              <button class="hud-btn primary tiny-btn" data-run-mod="${escapeHtml(m.name)}">▶ Executar</button>
            </div>
          `).join("")
        : `<div class="agenda-empty">Nenhum módulo criado em modules/polyglot/ ainda.</div>`;
      modList.querySelectorAll("[data-run-mod]").forEach((btn) => {
        btn.addEventListener("click", () => runPolyglotModule(btn.dataset.runMod));
      });
    }

    const connMat = $("connectors-matrix");
    if (connMat) {
      const ints = data.integrations || {};
      const rows = [
        ["E-mail IMAP", ints.email_imap ? "CONECTADO" : "Em espera (.env)"],
        ["E-mail SMTP", ints.email_smtp ? "CONECTADO" : "Em espera (.env)"],
        ["WhatsApp API", ints.whatsapp_api ? "API ATIVA" : "Rascunho Web"],
        ["Telegram Bot", ints.telegram ? "CONFIGURADO" : "Em espera (.env)"],
        ["Google Agenda/Mail", ints.google ? "CONECTADO" : "Em espera (.env)"],
        ["Spotify", ints.spotify ? "API OAUTH" : "Mídia Local"],
        ["Maestri", ints.maestri ? "DETECTADO" : "Em espera"],
        ["Assumir Controle", data.system?.take_control_active ? "ATIVO" : "Desativado"],
      ];
      connMat.innerHTML = rows.map(([k, v]) => `<div class="conn-pill"><span>${escapeHtml(k)}</span><strong>${escapeHtml(v)}</strong></div>`).join("");
    }
  }

  async function runPolyglotModule(name) {
    const outBox = $("polyglot-output-box");
    if (outBox) { outBox.classList.remove("hidden"); outBox.textContent = `Executando ${name}...`; }
    const res = await apiJson("/api/polyglot/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ module_name: name }),
    });
    if (outBox) {
      outBox.textContent = `[${res.language || "?"} via ${res.runtime_used || "?"}] código=${res.exit_code}\n${res.stdout || ""}${res.stderr ? "\nERRO:\n" + res.stderr : ""}`;
    }
    showToast(res.ok ? `Módulo ${name} concluído!` : `Falha ao executar ${name}`);
  }

  let doctorRunSeq = 0;
  async function runDoctorUi() {
    const seq = ++doctorRunSeq;
    const list = $("doctor-results-list");
    const progWrap = $("doctor-progress-wrap");
    const progBar = $("doctor-progress-bar");
    const progText = $("doctor-progress-text");
    const progPct = $("doctor-progress-pct");
    const runBtn = $("run-doctor-btn");

    if (runBtn) { runBtn.disabled = true; runBtn.textContent = "Auditando..."; }
    progWrap?.classList.remove("hidden");
    if (progBar) progBar.style.width = "12%";
    if (progPct) progPct.textContent = "12%";
    if (progText) progText.textContent = "Coletando diagnósticos (Python, Áudio, Modelos, Docker, WSL, Maestri, HD)...";
    if (list) {
      list.innerHTML = `<div class="hud-skeleton-stack"><span class="hud-skeleton" style="width:76%"></span><span class="hud-skeleton" style="width:88%"></span><span class="hud-skeleton" style="width:68%"></span></div>`;
    }

    try {
      const rep = await apiJson("/api/doctor");
      if (seq !== doctorRunSeq) return;
      const checks = Array.isArray(rep.checks) ? rep.checks : [];
      if (!list) return;
      if (!checks.length) {
        list.innerHTML = `<div class="hud-empty-state"><strong>Nenhum item retornado pelo Doctor</strong></div>`;
        return;
      }

      list.innerHTML = "";
      const reduced = window.JarvisRAF?.isReducedMotion?.() || perfMode === "eco";
      const total = checks.length;
      let okCount = 0;
      let warnCount = 0;
      let failCount = 0;

      const appendCheckRow = (c, idx) => {
        const st = String(c.status || "OK").toUpperCase();
        if (st === "OK") okCount++;
        else if (st === "WARN") warnCount++;
        else failCount++;

        const ico = st === "OK" ? "✓" : (st === "WARN" ? "!" : "✕");
        const row = document.createElement("div");
        row.className = `doctor-row ${st} item-reveal`;
        row.innerHTML = `
          <div class="doctor-row-head">
            <span class="doctor-name-wrap"><span class="doctor-check-ico ${st}" aria-hidden="true">${ico}</span><span>${escapeHtml(c.name)}</span></span>
            <span class="doctor-status-tag ${st}">${escapeHtml(st)}</span>
          </div>
          <div>${escapeHtml(c.detail)}</div>
          ${c.fix ? `<div class="doctor-fix">💡 Como corrigir: ${escapeHtml(c.fix)}</div>` : ""}
        `;
        list.appendChild(row);
        list.scrollTop = list.scrollHeight;

        const pct = Math.round(((idx + 1) / total) * 100);
        if (progBar) progBar.style.width = `${pct}%`;
        if (progPct) progPct.textContent = `${pct}%`;
        if (progText) {
          progText.textContent = idx + 1 < total
            ? `Marcando item ${idx + 1}/${total}: ${c.name}...`
            : `Checklist concluído (${total}/${total}): ${okCount} OK • ${warnCount} aviso(s) • ${failCount} falha(s)`;
        }
      };

      if (reduced) {
        checks.forEach((c, idx) => appendCheckRow(c, idx));
      } else {
        for (let i = 0; i < checks.length; i++) {
          if (seq !== doctorRunSeq) return;
          appendCheckRow(checks[i], i);
          await new Promise((r) => setTimeout(r, 70));
        }
      }

      window.JarvisSounds?.play?.(failCount > 0 ? "err" : "ok");
      showToast(`Diagnóstico concluído: ${rep.summary || `${okCount}/${total} OK`}`, 3800, failCount > 0 ? "warn" : "ok");
    } catch (err) {
      if (list) {
        list.innerHTML = `<div class="hud-error-state"><strong>Falha ao executar Doctor</strong><span>${escapeHtml(err?.message || "Erro local.")}</span></div>`;
      }
      showToast(`Erro no Doctor: ${err.message}`, 3800, "err");
    } finally {
      if (runBtn) { runBtn.disabled = false; runBtn.textContent = "Executar Agora"; }
    }
  }

  // -------------------- OLHO DE DEUS & PAINEL DIREITO --------------------
  function renderGodsEyeLoadingState() {
    if ($("ge-focus-banner") && !lastGodsEye) {
      $("ge-focus-banner").textContent = "FOCO REGIONAL: SINCRONIZANDO SENSORES...";
    }
    if ($("ge-last-updated") && !lastGodsEye) {
      $("ge-last-updated").textContent = "Última varredura: coletando...";
    }
    const skel = `<div class="hud-skeleton-stack"><span class="hud-skeleton" style="width:76%"></span><span class="hud-skeleton" style="width:58%"></span></div>`;
    if ($("ge-dallas-weather") && !lastGodsEye) $("ge-dallas-weather").innerHTML = skel;
    if ($("ge-weather-box") && !lastGodsEye) $("ge-weather-box").innerHTML = skel;
    if ($("ge-space-box") && !lastGodsEye) $("ge-space-box").innerHTML = skel;
  }

  function renderGodsEyeError(errMsg) {
    const safeMsg = escapeHtml(errMsg || "Falha ao coletar sensores do Olho de Deus.");
    if ($("ge-focus-banner")) $("ge-focus-banner").textContent = "FOCO REGIONAL: SEM CONEXÃO COM SENSORES";
    if ($("ge-last-updated")) $("ge-last-updated").textContent = "Última varredura: indisponível";
    const errHtml = `<div class="hud-error-state"><strong>Sensores indisponíveis</strong><span>${safeMsg}</span><button type="button" class="hud-btn subtle tiny-btn ge-retry-scan-btn">Tentar novamente</button></div>`;
    if ($("ge-dallas-weather")) $("ge-dallas-weather").innerHTML = errHtml;
    if ($("ge-weather-box")) $("ge-weather-box").innerHTML = errHtml;
    if ($("ge-space-box")) $("ge-space-box").innerHTML = errHtml;
    document.querySelectorAll(".ge-retry-scan-btn").forEach((btn) => {
      btn.addEventListener("click", () => loadGodsEye(true));
    });
  }

  async function loadGodsEye(forceRefresh = false) {
    if (godsEyeInFlight && !forceRefresh) {
      return godsEyeInFlight;
    }

    const stateBox = $("mundo-telemetry-state");
    if (stateBox && !lastGodsEye) {
      stateBox.classList.remove("hidden");
      stateBox.className = "hud-empty-state";
      stateBox.innerHTML = `<strong>Coletando sensores externos...</strong><span class="hud-empty-hint">Clima, ISS e cotações em sincronização.</span>`;
    }
    if (currentView === "gods-eye" && !lastGodsEye) {
      renderGodsEyeLoadingState();
    }

    const refreshBtn = $("ge-refresh-btn");
    if (refreshBtn) {
      refreshBtn.disabled = true;
      refreshBtn.textContent = "Varrendo...";
    }

    const task = (async () => {
      try {
        const checked = Array.from(document.querySelectorAll(".ge-layer-toggle:checked")).map((i) => i.value);
        const city = ($("ge-city-input")?.value || "").trim();
        const qs = new URLSearchParams();
        if (checked.length) qs.set("layers", checked.join(","));
        if (forceRefresh) qs.set("refresh", "1");
        if (city) qs.set("city", city);

        const snap = await apiJson(`/api/gods-eye?${qs.toString()}`);
        if (snap.error) throw new Error(snap.error);
        lastGodsEye = snap;
        godsEyeLastError = null;
        renderRightTelemetryFromGodsEye(snap);
        if (currentView === "gods-eye") renderGodsEyePanel(snap);
        return snap;
      } catch (err) {
        godsEyeLastError = err?.message || "Sem resposta da rede local.";
        if (stateBox) {
          stateBox.classList.remove("hidden");
          stateBox.className = "hud-error-state";
          stateBox.innerHTML = `<strong>Sensores externos indisponíveis</strong><span>${escapeHtml(godsEyeLastError)}</span><button type="button" class="hud-btn subtle tiny-btn" id="retry-mundo-btn">Tentar novamente</button>`;
          $("retry-mundo-btn")?.addEventListener("click", () => loadGodsEye(true));
        }
        if (currentView === "gods-eye" && !lastGodsEye) {
          renderGodsEyeError(godsEyeLastError);
        }
        return null;
      } finally {
        godsEyeInFlight = null;
        if (refreshBtn) {
          refreshBtn.disabled = false;
          refreshBtn.textContent = "Varredura Agora";
        }
      }
    })();

    godsEyeInFlight = task;
    return task;
  }

  function renderRightTelemetryFromGodsEye(snap) {
    let anyData = false;
    const w = snap.layers?.weather_events?.weather;
    if (w && w.temperature_c != null) {
      anyData = true;
      if ($("right-weather-city")) $("right-weather-city").textContent = `${w.city || "LOCAL"}`.toUpperCase();
      if ($("right-weather-temp")) $("right-weather-temp").textContent = `${Number(w.temperature_c).toFixed(0)}°C`;
      if ($("right-weather-cond")) $("right-weather-cond").textContent = w.condition || "Sem dados";
      if ($("right-weather-wind")) $("right-weather-wind").textContent = w.wind_kmh != null ? `${Number(w.wind_kmh).toFixed(0)} km/h` : "Sem dados";
    } else if ($("right-weather-cond")) {
      $("right-weather-cond").textContent = snap.layers?.weather_events?.weather_error || "Clima indisponível sem conexão.";
    }
    const iss = snap.layers?.space_infra?.iss;
    const issLat = iss ? (iss.lat ?? iss.latitude) : null;
    const issLon = iss ? (iss.lon ?? iss.longitude) : null;
    if (iss && issLat != null && issLon != null) {
      anyData = true;
      if ($("right-iss-lat")) $("right-iss-lat").textContent = `${Number(issLat).toFixed(2)}°`;
      if ($("right-iss-lon")) $("right-iss-lon").textContent = `${Number(issLon).toFixed(2)}°`;
      if ($("right-iss-alt")) $("right-iss-alt").textContent = iss.altitude_km != null ? `${Number(iss.altitude_km).toFixed(0)} km` : "Sem dados";
      if ($("right-iss-vel")) $("right-iss-vel").textContent = iss.velocity_kmh != null ? `${Math.round(Number(iss.velocity_kmh))} km/h` : "Sem dados";
    }
    const sw = snap.layers?.space_infra?.space_weather;
    if (sw && sw.kp_index != null && $("right-noaa-kp")) {
      anyData = true;
      $("right-noaa-kp").textContent = `Kp ${sw.kp_index} (${sw.status || "Normal"})`;
    }
    const cur = snap.layers?.market?.currencies || [];
    const usd = cur.find((c) => String(c.pair).toUpperCase().includes("USD"));
    if (usd && usd.available !== false && usd.bid != null && $("right-usd")) {
      anyData = true;
      const pctTxt = usd.pct_change != null ? ` (${Number(usd.pct_change).toFixed(2)}%)` : "";
      $("right-usd").textContent = `R$ ${Number(usd.bid).toFixed(2)}${pctTxt}`;
    }
    const idx = snap.layers?.market?.indices || [];
    const ibov = idx.find((i) => String(i.symbol).includes("BVSP") || String(i.label).toLowerCase().includes("ibov"));
    if (ibov && ibov.available && $("right-ibov")) {
      anyData = true;
      $("right-ibov").textContent = `${Math.round(Number(ibov.price)).toLocaleString("pt-BR")} (${Number(ibov.change_pct || 0).toFixed(2)}%)`;
    }
    const evs = (snap.layers?.weather_events?.earthquakes?.length || 0) + (snap.layers?.weather_events?.natural_events?.length || 0);
    if ($("right-events-count")) $("right-events-count").textContent = `${evs} globais`;

    const stateBox = $("mundo-telemetry-state");
    if (stateBox) {
      if (anyData) {
        stateBox.classList.add("hidden");
      } else {
        stateBox.classList.remove("hidden");
        stateBox.className = "hud-empty-state";
        stateBox.innerHTML = `<strong>Sem dados externos no momento</strong><span class="hud-empty-hint">Clima, ISS e mercado exigem acesso à internet. Clique em ↻ Atualizar para tentar novamente.</span>`;
      }
    }
  }

  function renderGodsEyePanel(snap) {
    if (!snap) return;
    const focus = snap.focus || {};
    if ($("ge-focus-banner")) {
      const cityLbl = focus.city || "Local não informado";
      const regLbl = focus.region ? `, ${focus.region}` : "";
      const coordsLbl = focus.lat != null && focus.lon != null
        ? ` (${Number(focus.lat).toFixed(2)}°, ${Number(focus.lon).toFixed(2)}°)`
        : "";
      $("ge-focus-banner").textContent = `FOCO REGIONAL: ${cityLbl}${regLbl}${coordsLbl}`;
    }
    if ($("ge-last-updated")) {
      const ts = snap.generated_at ? String(snap.generated_at).replace("T", " ") : "Sem registro";
      $("ge-last-updated").textContent = `Última varredura: ${ts}`;
    }

    const we = snap.layers?.weather_events;
    if (we) {
      const w = we.weather;
      if ($("ge-weather-box")) {
        const rainP = w ? (w.rain_prob_pct ?? w.rain_probability_max) : null;
        const cloudP = w ? (w.cloud_cover_pct ?? w.cloud_cover_percent) : null;
        const feelsTxt = w && w.feels_like_c != null ? `${Number(w.feels_like_c).toFixed(1)}°C` : "Sem dados";
        const windTxt = w && w.wind_kmh != null ? `${Number(w.wind_kmh).toFixed(0)} km/h` : "Sem dados";
        $("ge-weather-box").innerHTML = w && w.temperature_c != null
          ? `<strong>${escapeHtml(w.city || focus.city || "Local")}</strong> — ${Number(w.temperature_c).toFixed(1)}°C (sensação ${feelsTxt}) • ${escapeHtml(w.condition || "Sem condição")}<br/>Vento: ${windTxt} | Chuva: ${rainP != null ? rainP + "%" : "Sem dados"} | Nuvens: ${cloudP != null ? cloudP + "%" : "Sem dados"}`
          : `<div class="hud-empty-state"><strong>Clima regional sem dados</strong><span class="hud-empty-hint">${escapeHtml(we.weather_error || "Verifique sua conexão e clique em Varredura Agora.")}</span></div>`;
      }
      if ($("ge-alerts-box")) {
        const alertItems = we.local_alerts || we.alerts || [];
        $("ge-alerts-box").innerHTML = alertItems
          .map((a) => {
            const label = typeof a === "string" ? a : `${a.title || "Alerta"}: ${a.detail || ""}`;
            return `<div class="ge-alert-item">⚠ ${escapeHtml(label)}</div>`;
          })
          .join("");
      }
      const evItems = [];
      (we.earthquakes || []).forEach((q) => {
        const flyAttr = q.lat != null && q.lon != null ? ` data-fly-lat="${Number(q.lat)}" data-fly-lon="${Number(q.lon)}"` : "";
        evItems.push(`<div class="ge-list-item ge-fly-item"${flyAttr}><div class="ge-list-item-head"><strong>🔴 Terremoto M${escapeHtml(q.magnitude)}</strong><span>${escapeHtml(q.observed_at || q.time_iso || "")}</span></div><div>${escapeHtml(q.title || q.place || "")}</div></div>`);
      });
      (we.natural_events || []).forEach((e) => {
        const flyAttr = e.lat != null && e.lon != null ? ` data-fly-lat="${Number(e.lat)}" data-fly-lon="${Number(e.lon)}"` : "";
        evItems.push(`<div class="ge-list-item ge-fly-item"${flyAttr}><div class="ge-list-item-head"><strong>🟠 ${escapeHtml(e.category)}</strong><span>${escapeHtml(e.observed_at || e.date || "")}</span></div><div>${escapeHtml(e.title)}</div></div>`);
      });
      if ($("ge-events-list")) {
        $("ge-events-list").innerHTML = evItems.join("") || `<div class="hud-empty-state"><strong>Sem alertas críticos no momento</strong><span class="hud-empty-hint">Terremotos (USGS) e eventos naturais (NASA) aparecerão aqui quando disponíveis.</span></div>`;
        $("ge-events-list").querySelectorAll("[data-fly-lat]").forEach((row) => {
          row.style.cursor = "pointer";
          row.title = "Clique para voar a câmera do globo até este evento";
          row.addEventListener("click", () => {
            godsEyeGlobe?.flyTo(Number(row.dataset.flyLat), Number(row.dataset.flyLon), 1.32);
          });
        });
      }
    } else if ($("ge-weather-box")) {
      $("ge-weather-box").innerHTML = `<div class="hud-empty-state"><strong>Camada Clima &amp; Eventos desativada</strong><span class="hud-empty-hint">Marque "Clima &amp; Eventos" na barra superior para coletar.</span></div>`;
    }

    const mkt = snap.layers?.market;
    if (mkt) {
      if ($("ge-currencies-grid")) {
        const curs = mkt.currencies || [];
        $("ge-currencies-grid").innerHTML = curs.length
          ? curs.map((c) => {
              const ok = c.available !== false && c.bid != null;
              const hasPct = ok && c.pct_change != null;
              const up = hasPct && Number(c.pct_change) >= 0;
              return `
              <div class="ticker-card">
                <div class="ticker-name">${escapeHtml(c.pair)}</div>
                <div class="ticker-price">${ok ? "R$ " + Number(c.bid).toFixed(2) : "Sem dados"}</div>
                <div class="ticker-chg ${hasPct ? (up ? "up" : "down") : ""}">${hasPct ? (up ? "▲ " : "▼ ") + Number(c.pct_change).toFixed(2) + "%" : "Indisponível"}</div>
              </div>`;
            }).join("")
          : `<div class="hud-empty-state"><strong>Cotações sem dados</strong><span class="hud-empty-hint">Nenhuma moeda retornada nesta varredura.</span></div>`;
      }
      const renderAssets = (list) => {
        const arr = list || [];
        if (!arr.length) return `<div class="hud-empty-state"><strong>Sem ativos carregados</strong><span class="hud-empty-hint">Clique em Varredura Agora ou adicione um ticker abaixo.</span></div>`;
        return arr.map((a) => `
          <div class="ticker-card">
            <div class="ticker-name">${escapeHtml(a.label || a.symbol)}</div>
            <div class="ticker-price">${a.available && a.price != null ? Number(a.price).toLocaleString("pt-BR", { maximumFractionDigits: 2 }) : "Sem dados"}</div>
            <div class="ticker-chg ${a.available && a.change_pct != null ? (Number(a.change_pct) >= 0 ? "up" : "down") : ""}">${a.available && a.change_pct != null ? (Number(a.change_pct) >= 0 ? "▲ " : "▼ ") + Number(a.change_pct).toFixed(2) + "%" : "Indisponível"}</div>
          </div>
        `).join("");
      };
      if ($("ge-indices-grid")) $("ge-indices-grid").innerHTML = renderAssets(mkt.indices);
      if ($("ge-watchlist-grid")) $("ge-watchlist-grid").innerHTML = renderAssets(mkt.watchlist);
    }

    const news = snap.layers?.news_intel;
    if (news && $("ge-news-list")) {
      $("ge-news-list").innerHTML = (news.headlines || []).map((h, i) => `
        <div class="ge-list-item">
          <div class="ge-list-item-head"><strong>${escapeHtml(h.source || "Notícia")}</strong><span>${escapeHtml(h.published_at || "")}</span></div>
          <div>${escapeHtml(h.title)}</div>
          <div style="margin-top:4px;display:flex;gap:8px;align-items:center;">
            ${safeHttpUrl(h.link) ? `<a href="${escapeHtml(safeHttpUrl(h.link))}" target="_blank" rel="noopener noreferrer" style="color:#22D3EE;font-size:12px;">Abrir fonte ↗</a>` : ""}
            <button class="micro-pill-btn" data-save-news="${i}">Salvar no HD</button>
          </div>
        </div>
      `).join("") || `<div class="hud-empty-state"><strong>Nenhuma manchete carregada</strong><span class="hud-empty-hint">Clique em Varredura Agora para buscar notícias.</span></div>`;

      $("ge-news-list").querySelectorAll("[data-save-news]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const item = (news.headlines || [])[Number(btn.dataset.saveNews)];
          if (!item) return;
          const res = await apiJson("/api/gods-eye/save", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ topic: "noticias", title: item.title, summary: item.title, content: `${item.title}\nFonte: ${item.source}\nLink: ${item.link}`, source: item.source, source_url: item.link }),
          });
          showToast(res.message || "Salvo no Segundo Cérebro!", 3000, "ok");
        });
      });
    }

    const sp = snap.layers?.space_infra;
    if (sp) {
      const iss = sp.iss || {};
      const issLat = iss.lat ?? iss.latitude;
      const issLon = iss.lon ?? iss.longitude;
      const issOk = issLat != null && issLon != null;
      const issAlt = iss.altitude_km != null ? `${Number(iss.altitude_km).toFixed(0)} km` : "Sem dados";
      const issVel = iss.velocity_kmh != null ? `${Math.round(Number(iss.velocity_kmh))} km/h` : "Sem dados";
      const sw = sp.space_weather || {};
      if ($("ge-space-box")) {
        $("ge-space-box").innerHTML = `
          <strong>Estação Espacial (ISS):</strong> ${issOk ? `Lat ${Number(issLat).toFixed(2)}° | Lon ${Number(issLon).toFixed(2)}° | Alt ${issAlt} | Vel ${issVel}` : "Sem dados (sem conexão com API orbital)"}<br/>
          <strong>Clima Espacial (NOAA):</strong> ${sw.kp_index != null ? `Kp=${sw.kp_index} (${escapeHtml(sw.status || "Normal")})` : "Sem dados"}
        `;
      }
      if ($("ge-connectors-list")) {
        const entries = Object.entries(sp.connectors || {});
        $("ge-connectors-list").innerHTML = entries.length
          ? entries.map(([k, v]) => `<div class="conn-pill"><span>${escapeHtml(k)}</span><strong>${escapeHtml(v)}</strong></div>`).join("")
          : `<div class="hud-empty-state"><strong>Sem status de conectores</strong></div>`;
      }
    } else if ($("ge-space-box")) {
      $("ge-space-box").innerHTML = `<div class="hud-empty-state"><strong>Camada Espaço &amp; Infra desativada</strong></div>`;
    }

    mapMarkers = [];
    if (focus.lat != null && focus.lon != null) {
      mapMarkers.push({ type: "focus", lat: focus.lat, lon: focus.lon, label: `${focus.city} (Brasil)`, detail: "Sua localização monitorada" });
    }
    const dc = snap.dallas_coords || { lat: 32.7767, lon: -96.7970, city: "Dallas, TX" };
    mapMarkers.push({ type: "dallas", lat: dc.lat, lon: dc.lon, label: "🇺🇸 Dallas, Texas (EUA)", detail: "Pilar 1: Vagas TI, Custo de Vida & Imigração Oficial" });
    (we?.earthquakes || []).forEach((q) => {
      if (q.lat != null && q.lon != null) mapMarkers.push({ type: "quake", lat: q.lat, lon: q.lon, label: `Terremoto M${q.magnitude}`, detail: q.title || q.place || "" });
    });
    (we?.natural_events || []).forEach((e) => {
      if (e.lat != null && e.lon != null) mapMarkers.push({ type: "eonet", lat: e.lat, lon: e.lon, label: e.category, detail: e.title });
    });
    const mIssLat = sp?.iss ? (sp.iss.lat ?? sp.iss.latitude) : null;
    const mIssLon = sp?.iss ? (sp.iss.lon ?? sp.iss.longitude) : null;
    if (mIssLat != null && mIssLon != null) {
      const mIssAlt = sp.iss.altitude_km != null ? `Alt ${Math.round(sp.iss.altitude_km)} km` : "Órbita terrestre baixa";
      mapMarkers.push({ type: "iss", lat: mIssLat, lon: mIssLon, label: "ISS (Ao Vivo)", detail: mIssAlt });
    }
    v9Mod?.renderGodsEyeV2(snap);
    drawGodsEyeMap();
  }

  // -------------------- CANVASES HIDPI CRISP (ZERO SHADOWBLUR, 12-15 FPS) --------------------
  function syncHiDpiCanvas(canvas) {
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const maxDpr = perfMode === "eco" ? 1.0 : Math.min(window.devicePixelRatio || 1, 2.0);
    const w = Math.max(60, Math.round(rect.width * maxDpr));
    const h = Math.max(30, Math.round(rect.height * maxDpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(maxDpr, 0, 0, maxDpr, 0, 0);
    return { ctx, w: rect.width, h: rect.height };
  }

  function drawGodsEyeMap() {
    if (godsEyeGlobe) {
      godsEyeGlobe.setData(mapMarkers);
      if (currentView === "gods-eye") godsEyeGlobe.start();
      return;
    }
    const info = syncHiDpiCanvas($("gods-eye-map-canvas"));
    if (!info) return;
    const { ctx, w, h } = info;
    ctx.clearRect(0, 0, w, h);

    ctx.fillStyle = "#020b18";
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = "rgba(0, 229, 255, 0.12)";
    ctx.lineWidth = 1;
    for (let x = 0; x <= w; x += w / 12) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke(); }
    for (let y = 0; y <= h; y += h / 6) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }

    const proj = (lat, lon) => ({ x: ((lon + 180) / 360) * w, y: ((90 - lat) / 180) * h });
    const continents = [
      [[-168, 66], [-140, 70], [-95, 72], [-60, 50], [-82, 25], [-105, 20], [-125, 48]],
      [[-80, 10], [-50, 5], [-35, -8], [-40, -23], [-58, -38], [-70, -54], [-76, -15]],
      [[-10, 36], [5, 51], [28, 60], [45, 58], [32, 42], [12, 37]],
      [[-17, 15], [10, 36], [35, 30], [50, 11], [35, -24], [18, -34], [9, 4]],
      [[42, 68], [135, 68], [142, 42], [120, 22], [102, 10], [77, 8], [55, 24]],
      [[114, -22], [153, -24], [148, -38], [116, -34]],
    ];
    ctx.fillStyle = "rgba(0, 190, 235, 0.15)";
    ctx.strokeStyle = "rgba(0, 229, 255, 0.4)";
    for (const poly of continents) {
      ctx.beginPath();
      poly.forEach(([lon, lat], i) => {
        const p = proj(lat, lon);
        if (i === 0) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y);
      });
      ctx.closePath(); ctx.fill(); ctx.stroke();
    }

    const colors = { focus: "#00f0ff", dallas: "#a855f7", quake: "#ff4d6d", eonet: "#ff9f1c", iss: "#10f5a8" };
    for (const m of mapMarkers) {
      const p = proj(m.lat, m.lon);
      m._x = p.x; m._y = p.y;
      const col = colors[m.type] || "#00e5ff";
      ctx.beginPath(); ctx.arc(p.x, p.y, m.type === "focus" ? 10 : 7, 0, Math.PI * 2);
      ctx.strokeStyle = col; ctx.lineWidth = 1.6; ctx.stroke();
      ctx.beginPath(); ctx.arc(p.x, p.y, 3.8, 0, Math.PI * 2);
      ctx.fillStyle = col; ctx.fill();
    }
  }

  let widgetAnimTime = 0;
  function renderSideWidgetsTick() {
    if (document.hidden || document.body.dataset.mode === "island") return;
    widgetAnimTime += 0.085;
    if (currentView !== "core") return;

    // 1) Modulação de voz — desenha somente quando o popover [Mais] está aberto
    const moreOpen = $("more-actions-popover") && !$("more-actions-popover").classList.contains("hidden");
    const vw = moreOpen ? syncHiDpiCanvas($("voice-wave-canvas")) : null;
    if (vw) {
      const { ctx, w, h } = vw;
      const mid = h / 2;
      ctx.clearRect(0, 0, w, h);
      const bars = 42;
      const step = w / bars;
      const meta = STATE_META[currentState] || STATE_META.idle;
      const energy = (currentState === "speaking" || currentState === "listening") ? 0.92 : (currentState === "thinking" || currentState === "executing" || currentState === "acting" ? 0.50 : 0.18);
      for (let i = 0; i < bars; i++) {
        const distCenter = Math.abs(i - bars / 2) / (bars / 2);
        const env = Math.max(0.08, 1 - distCenter * distCenter);
        const wave = Math.abs(Math.sin(widgetAnimTime * 4.5 + i * 0.45) * Math.cos(widgetAnimTime * 2.1 - i * 0.2));
        const amp = Math.max(1.5, env * (wave * energy + audioLevel * 0.45) * (h * 0.46));
        ctx.fillStyle = distCenter < 0.35 ? meta.color : "rgba(34, 211, 238, 0.58)";
        ctx.fillRect(i * step + 1, mid - amp, Math.max(1.6, step - 2.4), amp * 2);
      }
    }

    // No modo widget ou com painéis sob demanda fechados, pula desenho lateral (economia real de CPU/RAM!)
    if (document.body.dataset.mode === "widget" || !activeDrawer) return;

    // 2) Gráfico de tendência CPU & ondas neurais — somente com drawer Hoje & PC aberto
    if (activeDrawer === "hoje") {
      const mt = syncHiDpiCanvas($("mini-trend-canvas"));
      if (mt) {
        const { ctx, w, h } = mt;
        ctx.clearRect(0, 0, w, h);
        ctx.strokeStyle = "rgba(34, 211, 238, 0.14)";
        ctx.beginPath(); ctx.moveTo(0, h * 0.5); ctx.lineTo(w, h * 0.5); ctx.stroke();
        if (telemetryHistory.length >= 2) {
          ctx.strokeStyle = "#22D3EE"; ctx.lineWidth = 1.8;
          ctx.beginPath();
          telemetryHistory.forEach((p, idx) => {
            const x = (idx / Math.max(1, telemetryHistory.length - 1)) * (w - 8) + 4;
            const y = h - 6 - (Math.min(100, p.cpu) / 100) * (h - 14);
            if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
          });
          ctx.stroke();
        }
      }

      const qw = syncHiDpiCanvas($("quantum-wave-canvas"));
      if (qw) {
        const { ctx, w, h } = qw;
        ctx.clearRect(0, 0, w, h);
        const drawW = (color, freq, ampScale, phase) => {
          ctx.strokeStyle = color; ctx.lineWidth = 1.6; ctx.beginPath();
          for (let x = 0; x <= w; x += 5) {
            const y = h * 0.54 + Math.sin(x * freq + widgetAnimTime * 1.8 + phase) * (h * ampScale) * Math.sin((x / w) * Math.PI);
            if (x === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
          }
          ctx.stroke();
        };
        drawW("#22D3EE", 0.032, 0.30, 0);
        drawW("#A78BFA", 0.025, 0.22, 1.9);
        drawW("#FFB547", 0.044, 0.13, 3.2);
      }
      return;
    }

    // 3) Astrometria, Terra & Radar — somente com drawer Mundo aberto
    if (activeDrawer === "mundo") {
      const ca = syncHiDpiCanvas($("astrometrics-canvas"));
      if (ca) {
        const { ctx, w, h } = ca;
        const cx = w / 2, cy = h / 2;
        ctx.clearRect(0, 0, w, h);
        ctx.save(); ctx.translate(cx, cy); ctx.rotate(-0.22);
        [18, 30, 42, 54].forEach((r, idx) => {
          ctx.strokeStyle = idx === 1 ? "rgba(255,181,71,0.48)" : "rgba(34,211,238,0.32)";
          ctx.lineWidth = 1;
          ctx.beginPath(); ctx.ellipse(0, 0, r, r * 0.42, 0, 0, Math.PI * 2); ctx.stroke();
          const ang = widgetAnimTime * (0.95 - idx * 0.16) + idx * 1.4;
          ctx.fillStyle = idx === 2 ? "#34F5A0" : (idx === 1 ? "#FFB547" : "#22D3EE");
          ctx.beginPath(); ctx.arc(Math.cos(ang) * r, Math.sin(ang) * r * 0.42, idx === 2 ? 2.8 : 2.1, 0, Math.PI * 2); ctx.fill();
        });
        ctx.fillStyle = "#FFB547";
        ctx.beginPath(); ctx.arc(0, 0, 5, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      }

      const ce = syncHiDpiCanvas($("earth-sat-canvas"));
      if (ce) {
        const { ctx, w, h } = ce;
        ctx.clearRect(0, 0, w, h);
        const ex = w * 0.35, ey = h * 0.65, er = 30;
        const g = ctx.createRadialGradient(ex - 7, ey - 7, 3, ex, ey, er);
        g.addColorStop(0, "#22D3EE"); g.addColorStop(0.68, "#0369a1"); g.addColorStop(1, "rgba(34, 211, 238, 0.14)");
        ctx.fillStyle = g;
        ctx.beginPath(); ctx.arc(ex, ey, er, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = "rgba(34, 211, 238, 0.45)";
        ctx.setLineDash([3, 4]);
        ctx.beginPath(); ctx.ellipse(ex + 10, ey - 8, 50, 20, -0.42, 0, Math.PI * 2); ctx.stroke();
        ctx.setLineDash([]);
        const sa = widgetAnimTime * 0.72;
        const sx = ex + 10 + Math.cos(sa) * 48, sy = ey - 8 + Math.sin(sa) * 18;
        ctx.fillStyle = "#FFB547"; ctx.fillRect(sx - 4, sy - 2, 8, 4);
        ctx.strokeStyle = "rgba(52, 245, 160, 0.6)";
        ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(ex, ey - 8); ctx.stroke();
      }

      const cd = syncHiDpiCanvas($("deepspace-canvas"));
      if (cd) {
        const { ctx, w, h } = cd;
        const cx = w / 2, cy = h / 2, rMax = Math.min(w, h) * 0.42;
        ctx.clearRect(0, 0, w, h);
        ctx.strokeStyle = "rgba(34, 211, 238, 0.25)"; ctx.lineWidth = 1;
        [0.35, 0.68, 1.0].forEach((f) => { ctx.beginPath(); ctx.arc(cx, cy, rMax * f, 0, Math.PI * 2); ctx.stroke(); });
        const sweep = widgetAnimTime * 1.15;
        ctx.strokeStyle = "#22D3EE"; ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(sweep) * rMax, cy + Math.sin(sweep) * rMax); ctx.stroke();
        [[0.5, 0.4], [-0.45, 0.55], [0.25, -0.6], [-0.55, -0.35]].forEach(([bx, by]) => {
          ctx.fillStyle = "#34F5A0"; ctx.beginPath(); ctx.arc(cx + bx * rMax, cy + by * rMax, 2.2, 0, Math.PI * 2); ctx.fill();
        });
      }
    }
  }

  // -------------------- EVENTOS SSE EM TEMPO REAL --------------------
  let sseRetryMs = 4000;
  function connectEvents() {
    if (sessionReloadPending) return;
    const es = new EventSource("/api/events");
    es.onopen = () => { sseRetryMs = 4000; };
    es.addEventListener("state.changed", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        applyState(p.state, p.detail);
      } catch (_) {}
    });
    es.addEventListener("response.ack", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        if (p.ack) {
          if ($("island-status-text")) $("island-status-text").textContent = p.ack;
          if ($("state-detail")) $("state-detail").textContent = p.ack;
          officeMod?.onCommsAck(p.ack);
        }
      } catch (_) {}
    });
    es.addEventListener("llm.sentence", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        enqueueStreamedSentence(p.stream_id, p.sentence || "", Boolean(p.done));
      } catch (_) {}
    });
    es.addEventListener("response.async_completed", (ev) => {
      try {
        const d = JSON.parse(ev.data);
        if (d.text) appendChatMessage("assistant", d.text, `J.A.R.V.I.S. • ${d.skill_name || "async"}`);
        if (d.pending_confirmation) renderConfirmation(d.pending_confirmation);
        if (d.ui_action) handleUiAction(d.ui_action);
        showToast("Tarefa assíncrona concluída!");
        loadStatus();
      } catch (_) {}
    });
    es.addEventListener("agent.office.update", () => {
      apiJson("/api/office/state").then((snap) => renderOfficePanels(snap)).catch(() => {});
    });
    es.addEventListener("agent.artifact.delivered", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        if (p.delivery) {
          openArtifactModal(p.delivery);
          showToast(`Entrega de ${p.delivery.agent_name}: ${p.delivery.title}`, 4000);
        }
        apiJson("/api/office/state").then((snap) => renderOfficePanels(snap)).catch(() => {});
      } catch (_) {}
    });
    es.addEventListener("agent.pipeline.update", (ev) => {
      try {
        officeMod?.renderPipelineBanner(JSON.parse(ev.data));
        apiJson("/api/office/state").then((snap) => renderOfficePanels(snap)).catch(() => {});
      } catch (_) {}
    });
    es.addEventListener("reminder.due", (ev) => {
      try { islandMod?.onReminderDue(JSON.parse(ev.data)); } catch (_) {}
    });
    es.addEventListener("scheduler.job_ran", (ev) => {
      try { islandMod?.onScheduledJobRan(JSON.parse(ev.data)); } catch (_) {}
    });
    es.addEventListener("evolution.status", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        showToast(`Auto-Evolução [${p.status}]: ${p.target || ""}`, 4500);
        loadStatus();
      } catch (_) {}
    });
    es.addEventListener("gesture.telemetry", (ev) => {
      try {
        const frame = JSON.parse(ev.data);
        if (core3d && typeof core3d.applyGesture === "function") core3d.applyGesture(frame);
      } catch (_) {}
    });
    es.addEventListener("ui.action", (ev) => {
      try { handleUiAction(JSON.parse(ev.data)); } catch (_) {}
    });
    es.addEventListener("llm.token", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        const feed = $("chat-feed");
        if (!feed) return;
        if (p.delta) {
          if (currentView === "core" && !activeDrawer) openDrawer("chat");
          $("chat-loading-skeleton")?.remove();
          if (activeStreamId !== p.stream_id || !activeStreamBodyEl) {
            activeStreamId = p.stream_id;
            const div = document.createElement("div");
            div.className = "msg assistant";
            const m = document.createElement("div");
            m.className = "msg-meta";
            m.textContent = "J.A.R.V.I.S. • streaming";
            const body = document.createElement("div");
            body.textContent = p.delta;
            div.appendChild(m);
            div.appendChild(body);
            feed.appendChild(div);
            while (feed.children.length > 40) feed.removeChild(feed.firstChild);
            activeStreamBodyEl = body;
          } else {
            activeStreamBodyEl.textContent += p.delta;
          }
          feed.scrollTop = feed.scrollHeight;
          officeMod?.onCommsStreamDelta(p.stream_id, p.delta);
        }
      } catch (_) {}
    });
    es.addEventListener("clap.first", () => {
      flashCoreBadge("👏 PALMA 1 DETECTADA...", 950);
      if (core3d) core3d.triggerShockwave(1);
    });
    es.addEventListener("clap.double_detected", () => {
      flashCoreBadge("👏 DUAS PALMAS • OUVINDO VOCÊ!", 2800);
      if (window.JarvisState && typeof window.JarvisState.triggerWakeAlert === "function") {
        window.JarvisState.triggerWakeAlert("Ouvindo — duas palmas detectadas", "Pode falar seu comando, Senhor.");
      } else {
        if (core3d) core3d.triggerShockwave(2);
        setAudioEnergy(0.75, "wake");
      }
      showToast("Duas palmas detectadas! Pode falar seu comando, Senhor.", 3200, "ok");
    });
    es.addEventListener("audio.level", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        if (!window.JarvisState?.isDemoActive?.()) {
          setAudioEnergy(Number(p.level || 0.08), p.source || "mic");
        }
      } catch (_) {}
    });
    es.addEventListener("voice.transcript", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        if (p.text) {
          appendChatMessage("user", p.text, "VOCÊ (VOZ)");
          if (currentView === "core") {
            const low = String(p.text).toLowerCase();
            if (/\b(fechar\s+painel|voltar\s+ao\s+n[uú]cleo)\b/.test(low)) closeDrawer();
            else if (/\b(agenda|rotina|sa[uú]de\s+do\s+pc|cpu|ram)\b/.test(low)) openDrawer("hoje");
            else if (/\b(clima|mercado|d[oó]lar|iss|mundo)\b/.test(low)) openDrawer("mundo");
            else if (!activeDrawer) openDrawer("chat");
          }
        }
      } catch (_) {}
    });
    es.addEventListener("voice.notice", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        if (p.message) showToast(p.message, 3600);
      } catch (_) {}
    });
    es.addEventListener("hands_free.response", (ev) => {
      try {
        const d = JSON.parse(ev.data);
        if (d.text) {
          if (activeStreamBodyEl) {
            activeStreamBodyEl.textContent = d.text;
            const parentMeta = activeStreamBodyEl.parentElement?.querySelector(".msg-meta");
            if (parentMeta) parentMeta.textContent = `J.A.R.V.I.S. • ${d.skill_name || "núcleo"}`;
            activeStreamBodyEl = null;
            activeStreamId = null;
          } else {
            appendChatMessage("assistant", d.text, `J.A.R.V.I.S. • ${d.skill_name || "núcleo"}`);
          }
        }
        renderConfirmation(d.pending_confirmation);
        if (d.ui_action) handleUiAction(d.ui_action);
        if (d.tts_ready && d.text) {
          speakResponseFull(d.text, true);
        } else if ($("browser-tts-toggle")?.checked && d.text && lastStatus?.voice?.mode !== "text") {
          speakBrowserTTS(d.text);
        }
        loadStatus();
      } catch (_) {}
    });
    es.addEventListener("task.started", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        showToast(`Tarefa em segundo plano iniciada: ${p.title}`);
        loadStatus();
      } catch (_) {}
    });
    es.addEventListener("task.completed", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        showToast(`Tarefa concluída: ${p.title}`);
        appendChatMessage("assistant", `[Tarefa #${p.task_id} concluída] ${p.title}\n${p.summary || ""}`, "SEGUNDO PLANO");
        loadStatus();
      } catch (_) {}
    });
    es.addEventListener("task.failed", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        showToast(`Falha na tarefa #${p.task_id}: ${p.error}`);
        loadStatus();
      } catch (_) {}
    });
    es.addEventListener("multi_ai.started", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        const bar = $("multi-ai-live-bar");
        if (bar) {
          bar.classList.remove("hidden");
          const pills = (p.providers || []).map((n) => `<span class="multi-ai-pill">⚡ ${escapeHtml(n.toUpperCase())}...</span>`).join("");
          bar.innerHTML = `<strong style="font-size:.68rem;color:#c084fc;">MULTI-IA PARALELA:</strong> ${pills}`;
        }
      } catch (_) {}
    });
    es.addEventListener("multi_ai.provider_done", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        const bar = $("multi-ai-live-bar");
        if (bar) {
          bar.classList.remove("hidden");
          const span = document.createElement("span");
          span.className = `multi-ai-pill ${p.success ? "ok" : ""}`;
          span.textContent = `${p.success ? "✓" : "✕"} ${String(p.provider || "").toUpperCase()} (${Math.round(p.latency_ms || 0)}ms)`;
          bar.appendChild(span);
        }
      } catch (_) {}
    });
    es.addEventListener("multi_ai.completed", (ev) => {
      try {
        const p = JSON.parse(ev.data);
        showToast(`Multi-IA concluída (${(p.providers_used || []).join(", ")} • ${Math.round(p.total_latency_ms || 0)}ms)`, 3800);
      } catch (_) {}
    });
    es.onerror = () => {
      es.close();
      if (sessionReloadPending) return;
      const delay = sseRetryMs;
      sseRetryMs = Math.min(30000, sseRetryMs * 2);
      setTimeout(connectEvents, delay);
    };
  }

  // -------------------- LISTENERS & INICIALIZAÇÃO --------------------
  function bindEvents() {
    document.querySelectorAll(".nav-tab[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    $("perf-mode-select")?.addEventListener("change", (e) => {
      perfMode = e.target.value;
      if (window.JarvisRAF) window.JarvisRAF.setMode(perfMode, { userInitiated: true });
      if (core3d) core3d.setPerformanceMode(perfMode);
      const lbl = perfMode === "eco" ? "Econômico" : (perfMode === "maximo" ? "Máximo" : "Equilibrado");
      showToast(`Modo gráfico ajustado para: ${lbl}`, 2800, "ok");
    });

    // Painéis sob demanda (Conversa, Hoje & PC, Mundo) e popover [Mais ▾]
    document.querySelectorAll("[data-open-drawer]").forEach((btn) => {
      btn.addEventListener("click", () => toggleDrawer(btn.dataset.openDrawer));
    });
    document.querySelectorAll("[data-close-drawer]").forEach((btn) => {
      btn.addEventListener("click", () => closeDrawer());
    });
    $("btn-more-actions")?.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleMorePopover();
    });
    $("more-popover-close")?.addEventListener("click", () => closeMorePopover());
    document.addEventListener("click", (e) => {
      const pop = $("more-actions-popover");
      const btn = $("btn-more-actions");
      if (!pop || pop.classList.contains("hidden")) return;
      if (!pop.contains(e.target) && !(btn && btn.contains(e.target))) {
        closeMorePopover();
      }
    });

    // Parallax leve das estrelas sob o mouse (desligado em modo Econômico ou reduced-motion)
    const starsEl = $("hud-stars-layer");
    if (starsEl) {
      let px = 0, py = 0;
      window.addEventListener("pointermove", (e) => {
        if (perfMode === "eco" || document.hidden) return;
        if (window.JarvisRAF?.isReducedMotion?.()) return;
        const nx = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * -14;
        const ny = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * -10;
        if (Math.abs(nx - px) > 0.4 || Math.abs(ny - py) > 0.4) {
          px = nx; py = ny;
          starsEl.style.transform = `translate3d(${px.toFixed(1)}px, ${py.toFixed(1)}px, 0)`;
        }
      }, { passive: true });
    }

    $("widget-mode-btn")?.addEventListener("click", () => {
      setHudMode(document.body.dataset.mode === "widget" ? "full" : "widget");
    });

    // Vincula módulos desacoplados v7.0 (Ilha Dinâmica, Escritório Radial & Voz/Barge-In)
    islandMod?.bind();
    officeMod?.bind();
    voiceMod?.bind();

    // Controles gestuais 3D opcionais
    $("gesture-explode-btn")?.addEventListener("click", async () => {
      explodeActive = !explodeActive;
      $("gesture-explode-btn").textContent = explodeActive ? "Montar 3D" : "Explodir 3D";
      await apiJson("/api/gesture/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          gesture: explodeActive ? "spread_explode" : "fist_reset",
          explode: explodeActive ? 0.85 : 0.0,
          zoom: explodeActive ? 1.15 : 1.0,
        }),
      });
    });
    $("gesture-reset-btn")?.addEventListener("click", async () => {
      explodeActive = false;
      if ($("gesture-explode-btn")) $("gesture-explode-btn").textContent = "Explodir 3D";
      await apiJson("/api/gesture/simulate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ gesture: "fist_reset", explode: 0.0, zoom: 1.0 }),
      });
    });
    $("gesture-cam-btn")?.addEventListener("click", async () => {
      const curOn = Boolean(lastStatus?.gesture_3d?.running);
      const res = await apiJson("/api/gesture/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !curOn }),
      });
      showToast(res.message || "Telemetria gestual 3D atualizada.", 4000);
      loadStatus();
    });
    $("fullscreen-btn")?.addEventListener("click", () => {
      if (!document.fullscreenElement) document.documentElement.requestFullscreen?.().catch(() => {});
      else document.exitFullscreen?.().catch(() => {});
    });

    document.querySelectorAll("[data-cmd]").forEach((btn) => {
      btn.addEventListener("click", () => sendCommand(btn.dataset.cmd));
    });

    $("open-gods-eye-quick")?.addEventListener("click", () => {
      closeMorePopover();
      switchView("gods-eye");
    });

    $("open-briefing-btn")?.addEventListener("click", async () => {
      showToast("Compilando Briefing Proativo...");
      const data = await apiJson("/api/briefing");
      showBriefing(data);
    });
    $("briefing-close-btn")?.addEventListener("click", hideBriefing);
    $("briefing-prev-btn")?.addEventListener("click", () => { briefingStepIdx -= 1; renderBriefingCard(); });
    $("briefing-next-btn")?.addEventListener("click", () => { briefingStepIdx += 1; renderBriefingCard(); });

    $("command-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      const input = $("command-input");
      if (!input) return;
      const val = input.value;
      input.value = "";
      sendCommand(val);
    });
    $("toggle-console-btn")?.addEventListener("click", () => {
      $("neural-console-box")?.classList.toggle("expanded");
    });

    $("deep-mode-btn")?.addEventListener("click", async () => {
      const cur = Boolean(lastStatus?.llm?.deep_mode);
      const res = await apiJson("/api/llm/deep-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !cur }),
      });
      if ($("deep-mode-lbl")) $("deep-mode-lbl").textContent = res.deep_mode ? "SAGAZ" : "RÁPIDO";
      $("deep-mode-btn")?.classList.toggle("recording", Boolean(res.deep_mode));
      showToast(res.message || "Modo cognitivo alternado.", 3800);
      loadStatus();
    });

    $("multi-ai-btn")?.addEventListener("click", async () => {
      const inp = $("command-input");
      const q = (inp?.value || "").trim();
      if (!q) {
        if (inp) {
          inp.value = "multi ia ";
          inp.focus();
        }
        showToast("Digite sua pergunta após 'multi ia' para consultar todas as IAs em paralelo.", 3600);
        return;
      }
      if (inp) inp.value = "";
      appendChatMessage("user", `[Multi-IA] ${q}`, "VOCÊ");
      const res = await apiJson("/api/multi-ai/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: q, mode: "consensus" }),
      });
      const txt = res.ok
        ? `[Multi-IA: ${(res.providers_used || []).join(" + ")} • ${Math.round(res.total_latency_ms || 0)}ms]\n${res.final_answer}`
        : (res.error || "Falha na consulta Multi-IA.");
      appendChatMessage("assistant", txt, `MULTI-IA • ${res.synthesized_by || "consenso"}`);
    });

    $("globe-fly-dallas")?.addEventListener("click", () => godsEyeGlobe?.flyTo(32.7767, -96.7970, 1.22));
    $("globe-fly-brasil")?.addEventListener("click", () => {
      const f = lastGodsEye?.focus || { lat: -23.55, lon: -46.63 };
      godsEyeGlobe?.flyTo(f.lat ?? -23.55, f.lon ?? -46.63, 1.18);
    });
    $("globe-fly-iss")?.addEventListener("click", () => {
      const iss = lastGodsEye?.layers?.space_infra?.iss;
      if (iss && (iss.lat ?? iss.latitude) != null) {
        godsEyeGlobe?.flyTo(iss.lat ?? iss.latitude, iss.lon ?? iss.longitude, 1.15);
      } else {
        showToast("Posição da ISS ainda carregando...", 2200);
      }
    });
    $("globe-toggle-spin")?.addEventListener("click", (e) => {
      const spinning = godsEyeGlobe?.toggleAutoRotate();
      e.currentTarget?.classList.toggle("active", Boolean(spinning));
    });

    $("confirm-yes")?.addEventListener("click", () => sendCommand("sim"));
    $("confirm-no")?.addEventListener("click", () => sendCommand("não"));

    $("local-mode-select")?.addEventListener("change", async (e) => {
      const res = await apiJson("/api/llm/mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: e.target.value }),
      });
      showToast(res.message || "Modo IA atualizado.");
      loadStatus();
    });

    $("clap-toggle-btn")?.addEventListener("click", async () => {
      const res = await apiJson("/api/clap/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      showToast(res.message || res.error || "Duas Palmas alternado.");
      loadStatus();
    });

    $("calibrate-clap-btn")?.addEventListener("click", async () => {
      const btn = $("calibrate-clap-btn");
      if (btn) btn.classList.add("recording");
      showToast("Calibrando microfone (silêncio ambiente por 2s)...", 2600);
      try {
        const res = await apiJson("/api/clap/calibrate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ duration_seconds: 2.0 }),
        });
        showToast(res.message || res.error || "Calibração concluída.", 5200);
        loadStatus();
      } finally {
        if (btn) btn.classList.remove("recording");
      }
    });

    $("voice-trigger-mode-btn")?.addEventListener("click", async () => {
      const curMode = lastStatus?.wake_listener?.trigger_mode || "strict_wake";
      const nextMode = curMode === "push_to_talk" ? "strict_wake" : "push_to_talk";
      const res = await apiJson("/api/voice/trigger-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: nextMode }),
      });
      const lbl = $("trigger-mode-lbl");
      if (lbl) lbl.textContent = nextMode === "push_to_talk" ? "PTT" : "WAKE";
      showToast(res.message || `Modo de voz: ${nextMode}`, 3800);
      loadStatus();
    });

    window.addEventListener("blur", () => {
      if (spaceHeld) {
        spaceHeld = false;
        stopRecording();
      }
    });

    window.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        if (window.JarvisState?.getState?.() === "listening") {
          window.JarvisState.requestCancelListening();
          return;
        }
        closeMorePopover();
        hideBriefing();
        islandMod?.closeIslandDrawer?.();
        if (activeDrawer) closeDrawer();
        return;
      }
      const tag = document.activeElement?.tagName;
      if (e.code === "Space" && !spaceHeld && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
        e.preventDefault();
        spaceHeld = true;
        startRecording();
      }
    });
    window.addEventListener("keyup", (e) => {
      if (e.code === "Space" && spaceHeld) {
        spaceHeld = false;
        stopRecording();
      }
    });

    $("face-upload")?.addEventListener("change", async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      const res = await fetch("/api/ui/face", {
        method: "POST",
        headers: authHeaders({ "X-Image-Filename": file.name }),
        body: file,
      });
      const data = await res.json();
      showToast(data.ok ? "Rosto customizado aplicado!" : data.error || "Erro no envio.");
      loadStatus();
    });
    $("reset-face-btn")?.addEventListener("click", async () => {
      await fetch("/api/ui/face", { method: "DELETE", headers: authHeaders() });
      showToast("Núcleo 3D padrão restaurado.");
      loadStatus();
    });

    $("refresh-telemetry-btn")?.addEventListener("click", () => loadGodsEye(true));
    $("ge-refresh-btn")?.addEventListener("click", () => loadGodsEye(true));
    document.querySelectorAll(".ge-layer-toggle").forEach((cb) => cb.addEventListener("change", () => loadGodsEye(false)));
    $("ge-snapshot-btn")?.addEventListener("click", async () => {
      const res = await apiJson("/api/gods-eye/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ save_snapshot: true }),
      });
      showToast(res.message || "Snapshot arquivado!");
    });
    $("ge-add-asset-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = $("ge-asset-symbol");
      if (!inp?.value.trim()) return;
      const res = await apiJson("/api/gods-eye/watchlist", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol: inp.value.trim() }),
      });
      inp.value = "";
      showToast(res.message || "Lista atualizada.");
      loadGodsEye(true);
    });
    $("ge-research-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const inp = $("ge-research-input");
      if (!inp?.value.trim()) return;
      const q = inp.value.trim();
      const prev = $("ge-research-preview");
      if (prev) { prev.classList.remove("hidden"); prev.textContent = `Estudando '${q}' na internet e salvando no Segundo Cérebro...`; }
      const res = await apiJson("/api/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: `JARVIS, pesquisar e salvar ${q}` }),
      });
      if (prev) prev.textContent = res.text || "Concluído.";
      inp.value = "";
      loadStatus();
    });

    const mapCanvas = $("gods-eye-map-canvas");
    if (mapCanvas && !godsEyeGlobe) {
      mapCanvas.addEventListener("mousemove", (ev) => {
        const rect = mapCanvas.getBoundingClientRect();
        const mx = ev.clientX - rect.left;
        const my = ev.clientY - rect.top;
        const hit = mapMarkers.find((m) => Math.hypot((m._x || 0) - mx, (m._y || 0) - my) < 14);
        const tip = $("ge-map-tooltip");
        if (hit && tip) {
          tip.innerHTML = `<strong>${escapeHtml(hit.label)}</strong><br/>${escapeHtml(hit.detail)}`;
          tip.style.left = `${Math.min(rect.width - 200, mx + 12)}px`;
          tip.style.top = `${Math.max(8, my - 10)}px`;
          tip.classList.remove("hidden");
          if ($("ge-selected-marker")) $("ge-selected-marker").textContent = `${hit.label}: ${hit.detail}`;
        } else if (tip) {
          tip.classList.add("hidden");
        }
      });
    }

    $("agent-create-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await apiJson("/api/agents/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: $("new-agent-name")?.value || "",
          specialty: $("new-agent-spec")?.value || "",
          instructions: $("new-agent-inst")?.value || "",
          preferred_language: $("new-agent-lang")?.value || "python",
        }),
      });
      showToast(res.message || res.error || "Agente salvo.");
      if (res.ok) { $("agent-create-form")?.reset(); loadStatus(); }
    });
    $("agent-dispatch-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const goal = $("dispatch-goal-input")?.value?.trim();
      const agentName = $("dispatch-agent-select")?.value;
      const bg = Boolean($("dispatch-bg-check")?.checked);
      if (!goal || !agentName) return;
      const outBox = $("agent-output-box");
      if (outBox) { outBox.classList.remove("hidden"); outBox.textContent = `Acionando agente ${agentName}...`; }
      const res = await apiJson("/api/agents/dispatch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ agent_name: agentName, goal, background: bg }),
      });
      if (outBox) outBox.textContent = res.message || res.summary || res.error || "Concluído.";
      $("dispatch-goal-input").value = "";
      loadStatus();
    });
    $("maestri-launch-btn")?.addEventListener("click", async () => {
      const res = await apiJson("/api/maestri/launch", { method: "POST" });
      showToast(res.message || res.error || "Maestri");
    });
    $("maestri-sync-btn")?.addEventListener("click", async () => {
      const res = await apiJson("/api/maestri/sync", { method: "POST" });
      showToast(res.message || "Papéis sincronizados!");
      loadStatus();
    });

    $("polyglot-create-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await apiJson("/api/polyglot/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          language: $("poly-lang-select")?.value || "python",
          name: $("poly-mod-name")?.value || "",
          code: $("poly-mod-code")?.value || "",
        }),
      });
      showToast(res.message || res.error || "Módulo salvo.");
      if (res.ok) { $("polyglot-create-form")?.reset(); loadStatus(); }
    });
    $("run-doctor-btn")?.addEventListener("click", runDoctorUi);
    $("toggle-boot-btn")?.addEventListener("click", async () => {
      const cur = Boolean(lastStatus?.system?.boot_autostart);
      const res = await apiJson("/api/boot/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !cur }),
      });
      showToast(res.message || "Início no Windows atualizado.");
      loadStatus();
    });
  }

  async function loadHistory() {
    const feed = $("chat-feed");
    try {
      const data = await apiJson("/api/history");
      if (data.error) throw new Error(data.error);
      $("chat-loading-skeleton")?.remove();
      const turns = data.turns || [];
      if (!turns.length) {
        appendChatMessage("assistant", `J.A.R.V.I.S. ${getAppVersionTag()} pronto, Senhor. Toque no núcleo, clique em Falar ou digite um comando.`, "SISTEMA");
        return;
      }
      turns.slice(-5).forEach((t) => {
        appendChatMessage("user", t.user_text, "VOCÊ");
        appendChatMessage("assistant", t.assistant_text, `J.A.R.V.I.S. • ${t.skill_name}`);
      });
    } catch (err) {
      $("chat-loading-skeleton")?.remove();
      if (feed) {
        feed.innerHTML = `<div class="hud-error-state"><strong>Histórico indisponível</strong><span>${escapeHtml(err?.message || "Falha ao ler histórico local.")}</span><button type="button" class="hud-btn subtle tiny-btn" id="retry-history-btn">Tentar novamente</button></div>`;
        $("retry-history-btn")?.addEventListener("click", () => {
          feed.innerHTML = `<div class="hud-skeleton-stack" id="chat-loading-skeleton"><span class="hud-skeleton" style="width:72%"></span><span class="hud-skeleton" style="width:90%"></span></div>`;
          loadHistory();
        });
      }
    }
  }

  function init() {
    // Instancia módulos desacoplados v7.0 antes de bindEvents e modo inicial
    if (window.JarvisHUD?.createVoiceModule) {
      voiceMod = window.JarvisHUD.createVoiceModule({
        $,
        apiJson,
        authHeaders,
        applyState,
        setAudioEnergy,
        showToast,
        flashCoreBadge,
        getCore3d: () => core3d,
        getLastStatus: () => lastStatus,
        sendCommand,
      });
    }
    if (window.JarvisHUD?.createOfficeModule) {
      officeMod = window.JarvisHUD.createOfficeModule({
        $,
        apiJson,
        escapeHtml,
        showToast,
        syncHiDpiCanvas,
        getAnimTime: () => widgetAnimTime,
        sendCommand,
        getVoiceMod: () => voiceMod,
        getLastStatus: () => lastStatus,
        getCurrentView: () => currentView,
      });
    }
    if (window.JarvisHUD?.createIslandModule) {
      islandMod = window.JarvisHUD.createIslandModule({
        $,
        apiJson,
        escapeHtml,
        showToast,
        sendCommand,
        openArtifactModal,
        setHudMode,
        switchView,
      });
    }

    if (window.JarvisHUD?.createV9PanelsModule) {
      v9Mod = window.JarvisHUD.createV9PanelsModule({
        $,
        apiJson,
        escapeHtml,
        showToast,
        sendCommand,
        loadStatus,
      });
      v9Mod.bind();
    }

    if (window.JarvisHUD?.createGodsEyeGlobe && $("gods-eye-map-canvas")) {
      godsEyeGlobe = window.JarvisHUD.createGodsEyeGlobe({
        canvas: $("gods-eye-map-canvas"),
        tooltipEl: $("ge-map-tooltip"),
        selectedEl: $("ge-selected-marker"),
      });
    }

    if (window.JarvisHUD?.createConnectionsModule) {
      connectionsMod = window.JarvisHUD.createConnectionsModule({
        $,
        apiJson,
        escapeHtml,
        showToast,
        loadStatus,
      });
      connectionsMod.bind();
    }

    window.JarvisHUD = window.JarvisHUD || {};
    window.JarvisHUD.showToast = showToast;

    if (window.JarvisHUD?.createCommandPalette) {
      commandPalette = window.JarvisHUD.createCommandPalette({
        $,
        escapeHtml,
        switchView,
        openDrawer,
        closeDrawer,
        sendCommand,
        selectFloor: (n) => officeMod?.selectFloor?.(n),
        runDoctor: runDoctorUi,
        refreshGodsEye: () => loadGodsEye(true),
        triggerVoice: () => triggerHandsFreeListen(),
        openBriefing: async () => {
          showToast("Compilando Briefing Proativo...");
          const data = await apiJson("/api/briefing");
          showBriefing(data);
        },
        setPerfMode: (nextMode) => {
          perfMode = nextMode;
          window.JarvisRAF?.setMode(nextMode, { userInitiated: true });
          core3d?.setPerformanceMode(nextMode);
          if ($("perf-mode-select")) $("perf-mode-select").value = nextMode;
          showToast(`Modo gráfico ajustado para: ${nextMode.toUpperCase()}`, 2600, "ok");
        },
        showToast,
      });
      commandPalette.bind();
    }

    window.JarvisSounds?.bindGlobalFeedback?.();
    window.JarvisCardTilt?.bindCardTilt?.();

    document.addEventListener("visibilitychange", () => {
      document.body.classList.toggle("hud-paused", document.hidden);
    });

    const params = new URLSearchParams(window.location.search);
    const modeParam = params.get("mode");
    if (modeParam === "widget") setHudMode("widget");
    else if (modeParam === "island") setHudMode("island");
    if (params.get("view")) switchView(params.get("view"));

    // Abertura animada (<= 2s, pulável)
    initBootIntro();

    // Sincroniza modo gráfico e auto-downgrade com o loop único JarvisRAF
    if (window.JarvisRAF) {
      window.JarvisRAF.setMode(perfMode);
      window.JarvisRAF.setActiveView(currentView);
      window.JarvisRAF.onModeChange((nextMode) => {
        perfMode = nextMode;
        if (core3d) core3d.setPerformanceMode(nextMode);
      });
      window.JarvisRAF.setAutoDowngradeHandler((_prev, next, fps) => {
        const lbl = next === "eco" ? "Econômico" : "Equilibrado";
        showToast(`FPS abaixo de 30 (${fps} fps): modo ajustado para ${lbl}.`, 4500, "warn");
      });
    }

    // Inicia Núcleo 3D WebGL Interativo em Alta Resolução (dentro do loop único JarvisRAF)
    const coreCanvas = $("orbital-core-canvas");
    if (coreCanvas && window.JarvisCore3D) {
      core3d = new window.JarvisCore3D(coreCanvas, {
        onCoreClick: () => triggerHandsFreeListen(),
      });
      core3d.setPerformanceMode(perfMode);
      core3d.start();
    }

    // Conecta máquina de estados única ao núcleo, ao cancelamento de escuta e ao ?demo=estados
    if (window.JarvisState) {
      window.JarvisState.bindCore(core3d);
      window.JarvisState.onChange((ev) => { currentState = ev.state; });
      window.JarvisState.setCancelHandler(() => voiceMod?.cancelListening?.());
      window.JarvisState.bindUi();
    }

    updateClock();
    setInterval(updateClock, 1000);

    bindEvents();
    connectEvents();
    loadHistory();
    loadStatus();

    // Carrega telemetria externa 2.2s depois para abertura instantânea da tela sem travamento!
    setTimeout(() => loadGodsEye(false), 2200);

    // Polling leve: 10s para status local e 4min para Olho de Deus (pausa automaticamente quando minimizado)
    setInterval(loadStatus, 10000);
    setInterval(() => { if (!document.hidden) loadGodsEye(false); }, 240000);

    // Widgets laterais integrados ao loop único requestAnimationFrame (desenham só quando visíveis!)
    if (window.JarvisRAF) {
      window.JarvisRAF.register("side-widgets", () => renderSideWidgetsTick(), { scope: "core", minIntervalMs: 85 });
      window.JarvisRAF.register("office-radial", () => {
        const radialCv = $("agents-office-canvas");
        if (radialCv && !radialCv.classList.contains("hidden")) {
          widgetAnimTime += 0.085;
          drawAgentsOfficeGraph();
        }
      }, { scope: "agents", minIntervalMs: 85 });
    } else {
      setInterval(renderSideWidgetsTick, 85);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
