/**
 * J.A.R.V.I.S. — Loop Único requestAnimationFrame (Desempenho + Monitor de FPS + Auto-Downgrade)
 *
 * Requisitos:
 * - Um único loop requestAnimationFrame para todo o HUD;
 * - Apenas callbacks da aba visível (ou escopo "global") são executados;
 * - Pausa 100% quando `document.hidden === true`;
 * - Modos: "eco" (Econômico), "equilibrado" (padrão, meta >= 45 fps), "maximo" (Máximo);
 * - Auto-downgrade se FPS sustentado cair abaixo de 30 fps por > 3s;
 * - Respeita `prefers-reduced-motion: reduce`.
 */
(() => {
  "use strict";

  const MODE_CONFIG = {
    eco:         { label: "Econômico",   fpsCap: 30, maxDpr: 1.0,  particles: 24, waves: 16 },
    equilibrado: { label: "Equilibrado", fpsCap: 60, maxDpr: 1.5,  particles: 56, waves: 30 },
    maximo:      { label: "Máximo",      fpsCap: 60, maxDpr: 2.0,  particles: 90, waves: 36 },
  };

  function normalizeMode(raw) {
    const k = String(raw || "").trim().toLowerCase();
    if (k === "eco" || k === "economico" || k === "econômico") return "eco";
    if (k === "maximo" || k === "máximo" || k === "ultra" || k === "max") return "maximo";
    return "equilibrado";
  }

  const tasks = new Map(); // id -> { scope, fn, minIntervalMs, lastRunTs }
  const modeListeners = new Set();
  const reducedMotionQuery = window.matchMedia
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : { matches: false };

  let mode = "equilibrado";
  let activeView = "core";
  let rafId = null;
  let lastTickTs = 0;

  // Medição de FPS em janela deslizante
  let frameCount = 0;
  let fpsWindowStart = 0;
  let currentFps = 60;
  let lowFpsSinceTs = 0;
  let manualLockUntilTs = 0;
  let onAutoDowngrade = null;

  function applyBodyPerfAttr() {
    if (document.body) {
      document.body.dataset.perf = mode;
    }
    const fpsEl = document.getElementById("hud-fps-pill");
    if (fpsEl) {
      fpsEl.textContent = `${Math.round(currentFps)} FPS`;
      fpsEl.classList.toggle("low", currentFps < 30);
    }
  }

  function setMode(nextMode, opts = {}) {
    const normalized = normalizeMode(nextMode);
    if (opts.userInitiated) {
      // Dá 6s de carência antes de eventual auto-downgrade quando o usuário escolhe manualmente
      manualLockUntilTs = performance.now() + 6000;
    }
    const changed = normalized !== mode;
    mode = normalized;
    applyBodyPerfAttr();
    const sel = document.getElementById("perf-mode-select");
    if (sel && sel.value !== mode) {
      // Compatibilidade se o <select> tiver opção "maximo" ou "ultra"
      const hasExact = Array.from(sel.options).some((o) => o.value === mode);
      if (hasExact) sel.value = mode;
    }
    if (changed) {
      const cfg = MODE_CONFIG[mode];
      modeListeners.forEach((fn) => {
        try { fn(mode, cfg); } catch (_) {}
      });
    }
    return MODE_CONFIG[mode];
  }

  function setActiveView(view) {
    activeView = String(view || "core");
    lowFpsSinceTs = 0;
  }

  function register(id, fn, options = {}) {
    if (!id || typeof fn !== "function") return () => {};
    tasks.set(id, {
      scope: options.scope || "global", // "global" | "core" | "gods-eye" | "agents" | ...
      fn,
      minIntervalMs: Math.max(0, Number(options.minIntervalMs || 0)),
      lastRunTs: 0,
    });
    ensureRunning();
    return () => unregister(id);
  }

  function unregister(id) {
    tasks.delete(id);
    if (tasks.size === 0) stopLoop();
  }

  function onModeChange(fn) {
    if (typeof fn === "function") modeListeners.add(fn);
    return () => modeListeners.delete(fn);
  }

  function setAutoDowngradeHandler(fn) {
    onAutoDowngrade = typeof fn === "function" ? fn : null;
  }

  function stopLoop() {
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
  }

  function ensureRunning() {
    if (rafId === null && !document.hidden && tasks.size > 0) {
      lastTickTs = performance.now();
      fpsWindowStart = lastTickTs;
      frameCount = 0;
      rafId = requestAnimationFrame(tick);
    }
  }

  function tick(now) {
    rafId = null;
    if (document.hidden || tasks.size === 0) return;

    const cfg = MODE_CONFIG[mode] || MODE_CONFIG.equilibrado;
    const minFrameMs = cfg.fpsCap < 60 ? (1000 / cfg.fpsCap) : 0;
    const rawElapsed = now - lastTickTs;

    if (minFrameMs > 0 && rawElapsed < (minFrameMs - 1.5)) {
      rafId = requestAnimationFrame(tick);
      return;
    }

    const dt = Math.min(0.05, Math.max(0.004, rawElapsed / 1000));
    lastTickTs = now;
    const calmFactor = reducedMotionQuery.matches ? 0.25 : 1.0;

    tasks.forEach((task) => {
      if (task.scope !== "global" && task.scope !== activeView) return;
      if (task.minIntervalMs > 0 && (now - task.lastRunTs) < task.minIntervalMs) return;
      task.lastRunTs = now;
      try {
        task.fn(dt, now, { mode, config: cfg, calmFactor, activeView });
      } catch (_) {}
    });

    // Atualiza medição de FPS a cada ~500 ms
    frameCount += 1;
    const winMs = now - fpsWindowStart;
    if (winMs >= 500) {
      currentFps = (frameCount * 1000) / winMs;
      frameCount = 0;
      fpsWindowStart = now;
      applyBodyPerfAttr();

      // Auto-downgrade se sustentado < 30 fps por > 3 segundos
      if (now > manualLockUntilTs && currentFps < 30 && mode !== "eco") {
        if (!lowFpsSinceTs) {
          lowFpsSinceTs = now;
        } else if ((now - lowFpsSinceTs) >= 3200) {
          const prev = mode;
          const next = mode === "maximo" ? "equilibrado" : "eco";
          lowFpsSinceTs = 0;
          setMode(next);
          if (onAutoDowngrade) {
            onAutoDowngrade(prev, next, Math.round(currentFps));
          }
        }
      } else {
        lowFpsSinceTs = 0;
      }
    }

    rafId = requestAnimationFrame(tick);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopLoop();
    } else {
      lowFpsSinceTs = 0;
      ensureRunning();
    }
  });

  window.JarvisRAF = {
    register,
    unregister,
    setMode,
    getMode: () => mode,
    getConfig: () => MODE_CONFIG[mode],
    getFps: () => Math.round(currentFps),
    getRawFps: () => Number(currentFps.toFixed(1)),
    setActiveView,
    onModeChange,
    setAutoDowngradeHandler,
    isReducedMotion: () => Boolean(reducedMotionQuery.matches),
    getActiveTaskCount: () => tasks.size,
  };
})();
