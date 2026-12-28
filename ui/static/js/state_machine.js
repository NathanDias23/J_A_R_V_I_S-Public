/**
 * J.A.R.V.I.S. — Máquina de Estados Única (Estado Vivo) + Modo Demonstração (?demo=estados)
 *
 * Estados canônicos (definem body[data-state], cor da borda, cabeçalho escrito e núcleo 3D):
 *   idle      -> REPOUSO     (#22D3EE)
 *   listening -> OUVINDO     (#34F5A0)
 *   thinking  -> PENSANDO    (#A78BFA)
 *   speaking  -> FALANDO     (#FFB547)
 *   acting    -> EXECUTANDO  (#F472B6)
 *   error     -> ERRO        (#FF4D6D)
 */
(() => {
  "use strict";

  const STATES = {
    idle: {
      key: "idle",
      pill: "REPOUSO",
      label: "REPOUSO",
      detail: "Toque no núcleo, clique em Falar ou digite um comando.",
      demoDetail: "Sistemas operacionais — núcleo em repouso.",
      color: "#22D3EE",
      rgb: "34 211 238",
    },
    listening: {
      key: "listening",
      pill: "OUVINDO",
      label: "OUVINDO",
      detail: "Pode falar, Senhor...",
      demoDetail: "Captando voz — núcleo acompanha o volume real do áudio.",
      color: "#34F5A0",
      rgb: "52 245 160",
    },
    thinking: {
      key: "thinking",
      pill: "PENSANDO",
      label: "PENSANDO",
      detail: "Processamento neural em andamento...",
      demoDetail: "Analisando contexto, memória e ferramentas...",
      color: "#A78BFA",
      rgb: "167 139 250",
    },
    speaking: {
      key: "speaking",
      pill: "FALANDO",
      label: "FALANDO",
      detail: "Respondendo em voz...",
      demoDetail: "Voz ativa — anéis harmônicos reagem à amplitude da fala.",
      color: "#FFB547",
      rgb: "255 181 71",
    },
    acting: {
      key: "acting",
      pill: "EXECUTANDO",
      label: "EXECUTANDO",
      detail: "Executando protocolo solicitado...",
      demoDetail: "Executando tarefa e sincronizando módulos do sistema...",
      color: "#F472B6",
      rgb: "244 114 182",
    },
    error: {
      key: "error",
      pill: "ERRO",
      label: "ERRO",
      detail: "Ocorreu um problema — verifique o aviso.",
      demoDetail: "Alerta simulado — borda e núcleo sinalizam falha com clareza.",
      color: "#FF4D6D",
      rgb: "255 77 109",
    },
  };

  const ORDER = ["idle", "listening", "thinking", "speaking", "acting", "error"];
  const LEGACY_MAP = {
    wake_detected: "listening",
    executing: "acting",
    alert: "error",
  };

  let currentState = "idle";
  let currentRawState = "idle";
  let audioLevel = 0.08;
  let audioSource = "idle";
  let lastAudioTs = 0;

  let demoActive = false;
  let demoAuto = false;
  let demoIndex = 0;
  let demoTimer = null;
  let demoAudioUnreg = null;

  let coreBridge = null;
  let cancelHandler = null;
  const listeners = new Set();

  const $ = (id) => document.getElementById(id);

  function normalizeState(raw) {
    const key = String(raw || "idle").trim().toLowerCase();
    if (STATES[key]) return key;
    if (LEGACY_MAP[key]) return LEGACY_MAP[key];
    return "idle";
  }

  function updateListeningBanner(canonical, headline = "") {
    const bar = $("listening-alert-bar");
    if (!bar) return;
    const visible = canonical === "listening";
    bar.classList.toggle("hidden", !visible);
    if (visible && headline && $("listening-alert-text")) {
      $("listening-alert-text").textContent = headline;
    } else if (visible && $("listening-alert-text") && !$("listening-alert-text").textContent.trim()) {
      $("listening-alert-text").textContent = "Ouvindo você — pode falar, Senhor";
    }
    if (!visible && $("listening-level-fill")) {
      $("listening-level-fill").style.width = "6%";
    }
  }

  function transition(rawState, detail = "", opts = {}) {
    if (demoActive && !opts.fromDemo && !opts.force) {
      return currentState;
    }

    const raw = String(rawState || "idle").trim().toLowerCase();
    const canonical = normalizeState(raw);
    const prev = currentState;
    const meta = STATES[canonical];

    currentState = canonical;
    currentRawState = raw;

    if (document.body) {
      document.body.dataset.state = canonical;
    }

    const pillText = $("state-pill-text");
    if (pillText) pillText.textContent = meta.pill;
    else if ($("state-pill")) $("state-pill").textContent = meta.pill;

    const labelEl = $("state-label");
    if (labelEl) {
      labelEl.textContent = raw === "wake_detected" ? "OUVINDO • ATIVADO" : meta.label;
    }

    const finalDetail = detail || (opts.fromDemo ? meta.demoDetail : "");
    if (finalDetail && $("state-detail")) {
      $("state-detail").textContent = finalDetail;
    }
    if (finalDetail && $("island-status-text")) {
      $("island-status-text").textContent = finalDetail;
    }

    const hfBtn = $("handsfree-btn");
    if (hfBtn) {
      hfBtn.classList.toggle("recording", canonical === "listening");
      hfBtn.setAttribute("aria-pressed", canonical === "listening" ? "true" : "false");
    }

    const alertHeadline =
      opts.alertTitle ||
      (raw === "wake_detected"
        ? "Ouvindo — ativação detectada"
        : canonical === "listening"
          ? "Ouvindo você — pode falar"
          : "");
    updateListeningBanner(canonical, alertHeadline);

    if (coreBridge && typeof coreBridge.setState === "function") {
      coreBridge.setState(canonical);
    }

    if (raw === "wake_detected" || opts.wakeWave) {
      triggerWave(2);
    } else if (canonical !== prev && canonical !== "idle") {
      triggerWave(1);
    }

    if (canonical === "idle") {
      setAudioLevel(0.08, "idle");
    }

    syncDemoButtons();

    listeners.forEach((fn) => {
      try {
        fn({ state: canonical, prevState: prev, rawState: raw, detail: finalDetail, meta });
      } catch (_) {}
    });

    return canonical;
  }

  function setAudioLevel(level, source = "mic") {
    const clamped = Math.max(0.04, Math.min(1.0, Number(level) || 0.08));
    audioLevel = clamped;
    audioSource = source;
    lastAudioTs = performance.now();

    if (coreBridge && typeof coreBridge.setAudioLevel === "function") {
      coreBridge.setAudioLevel(clamped);
    }

    const fill = $("listening-level-fill");
    if (fill && currentState === "listening") {
      fill.style.width = `${Math.round(Math.max(8, clamped * 100))}%`;
    }
  }

  function triggerWave(count = 1) {
    if (coreBridge && typeof coreBridge.triggerShockwave === "function") {
      coreBridge.triggerShockwave(count);
    }
  }

  function triggerWakeAlert(headline = "Ouvindo — duas palmas detectadas", detail = "Pode falar seu comando, Senhor.") {
    transition("wake_detected", detail, {
      fromDemo: demoActive,
      wakeWave: true,
      alertTitle: headline,
    });
    setAudioLevel(0.72, "wake");
  }

  function bindCore(coreInstance) {
    coreBridge = coreInstance || null;
    if (coreBridge) {
      coreBridge.setState(currentState);
      coreBridge.setAudioLevel(audioLevel);
    }
  }

  function setCancelHandler(fn) {
    cancelHandler = typeof fn === "function" ? fn : null;
  }

  function requestCancelListening() {
    if (demoActive) {
      setDemoState("idle", { stopAuto: true });
      return;
    }
    if (cancelHandler) {
      cancelHandler();
    } else {
      transition("idle", "Escuta cancelada.", { force: true });
    }
  }

  function onChange(fn) {
    if (typeof fn === "function") listeners.add(fn);
    return () => listeners.delete(fn);
  }

  // -------------------- MODO DEMONSTRAÇÃO (?demo=estados) --------------------
  function syncDemoButtons() {
    const bar = $("demo-states-bar");
    if (!bar) return;
    bar.querySelectorAll("[data-demo-state]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.demoState === currentState);
    });
    const autoBtn = $("demo-auto-btn");
    if (autoBtn) {
      autoBtn.classList.toggle("active", demoAuto);
      autoBtn.textContent = demoAuto ? "⏸ Pausar ciclo" : "▶ Ciclo auto";
    }
  }

  function startDemoAudioWave() {
    if (demoAudioUnreg) return;
    if (window.JarvisRAF && typeof window.JarvisRAF.register === "function") {
      demoAudioUnreg = window.JarvisRAF.register(
        "demo-audio-sim",
        (_dt, now) => {
          if (!demoActive) return;
          if (currentState === "listening" || currentState === "speaking") {
            const t = now * 0.001;
            const env =
              0.38 +
              0.34 * Math.abs(Math.sin(t * 4.7) * Math.cos(t * 2.1)) +
              0.22 * Math.abs(Math.sin(t * 9.3 + 0.8));
            setAudioLevel(Math.min(0.98, env), "demo");
          } else if (currentState === "acting" || currentState === "thinking") {
            const t = now * 0.001;
            setAudioLevel(0.28 + 0.14 * Math.sin(t * 3.4), "demo");
          } else if (currentState === "error") {
            const t = now * 0.001;
            setAudioLevel(0.32 + 0.28 * Math.abs(Math.sin(t * 6.0)), "demo");
          }
        },
        { scope: "global", minIntervalMs: 50 }
      );
    }
  }

  function stopDemoAudioWave() {
    if (demoAudioUnreg) {
      demoAudioUnreg();
      demoAudioUnreg = null;
    }
  }

  function scheduleNextDemoTick() {
    clearTimeout(demoTimer);
    if (!demoActive || !demoAuto) return;
    demoTimer = setTimeout(() => {
      if (!demoActive || !demoAuto) return;
      demoIndex = (demoIndex + 1) % ORDER.length;
      const next = ORDER[demoIndex];
      transition(next, STATES[next].demoDetail, { fromDemo: true });
      scheduleNextDemoTick();
    }, 2800);
  }

  function setDemoState(stateKey, opts = {}) {
    if (!demoActive) startDemo({ autoCycle: false });
    const canonical = normalizeState(stateKey);
    demoIndex = Math.max(0, ORDER.indexOf(canonical));
    if (opts.stopAuto) {
      demoAuto = false;
      clearTimeout(demoTimer);
    }
    transition(canonical, STATES[canonical].demoDetail, {
      fromDemo: true,
      wakeWave: canonical === "listening",
    });
    syncDemoButtons();
  }

  function toggleDemoAuto() {
    if (!demoActive) startDemo({ autoCycle: true });
    else {
      demoAuto = !demoAuto;
      if (demoAuto) scheduleNextDemoTick();
      else clearTimeout(demoTimer);
      syncDemoButtons();
    }
  }

  function simulateClapWake() {
    if (!demoActive) startDemo({ autoCycle: false });
    demoAuto = false;
    clearTimeout(demoTimer);
    demoIndex = ORDER.indexOf("listening");
    triggerWakeAlert("Ouvindo — duas palmas simuladas", "Onda de ativação disparada! Clique em Cancelar para encerrar.");
    syncDemoButtons();
  }

  function startDemo(opts = {}) {
    demoActive = true;
    demoAuto = opts.autoCycle !== false;
    const bar = $("demo-states-bar");
    if (bar) bar.classList.remove("hidden");
    document.body?.classList.add("demo-states-active");

    // Pula abertura automaticamente no modo demo para inspeção imediata
    $("hud-boot-intro")?.remove();

    const startKey = opts.initialState ? normalizeState(opts.initialState) : "idle";
    demoIndex = Math.max(0, ORDER.indexOf(startKey));
    transition(startKey, STATES[startKey].demoDetail, { fromDemo: true });
    startDemoAudioWave();
    if (demoAuto) scheduleNextDemoTick();
    syncDemoButtons();
  }

  function stopDemo() {
    demoActive = false;
    demoAuto = false;
    clearTimeout(demoTimer);
    stopDemoAudioWave();
    $("demo-states-bar")?.classList.add("hidden");
    document.body?.classList.remove("demo-states-active");
    transition("idle", "Modo demonstração encerrado — conectado ao núcleo.", { force: true });
  }

  function shouldAutoStartDemoFromUrl() {
    try {
      const params = new URLSearchParams(window.location.search);
      const val = (params.get("demo") || "").trim().toLowerCase();
      return val === "estados" || val === "states" || val === "1" || val === "true";
    } catch (_) {
      return false;
    }
  }

  function bindUi() {
    $("cancel-listening-btn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      requestCancelListening();
    });

    const bar = $("demo-states-bar");
    if (bar) {
      bar.querySelectorAll("[data-demo-state]").forEach((btn) => {
        btn.addEventListener("click", () => setDemoState(btn.dataset.demoState, { stopAuto: true }));
      });
    }
    $("demo-auto-btn")?.addEventListener("click", () => toggleDemoAuto());
    $("demo-clap-btn")?.addEventListener("click", () => simulateClapWake());
    $("demo-exit-btn")?.addEventListener("click", () => stopDemo());

    if (shouldAutoStartDemoFromUrl()) {
      const params = new URLSearchParams(window.location.search);
      const initial = params.get("estado") || params.get("state") || "idle";
      const auto = params.get("auto") !== "0";
      startDemo({ autoCycle: auto, initialState: initial });
    }
  }

  window.JarvisState = {
    STATES,
    ORDER,
    normalizeState,
    transition,
    setAudioLevel,
    getAudioLevel: () => audioLevel,
    getAudioSource: () => audioSource,
    getLastAudioTs: () => lastAudioTs,
    getState: () => currentState,
    getRawState: () => currentRawState,
    getMeta: (s) => STATES[normalizeState(s || currentState)],
    triggerWave,
    triggerWakeAlert,
    bindCore,
    setCancelHandler,
    requestCancelListening,
    onChange,
    startDemo,
    stopDemo,
    setDemoState,
    toggleDemoAuto,
    simulateClapWake,
    isDemoActive: () => demoActive,
    shouldAutoStartDemoFromUrl,
    bindUi,
  };
})();
