/**
 * J.A.R.V.I.S. — Sons Opcionais de Interface (Web Audio Sintetizado, Zero CDN)
 *
 * Regras obrigatórias:
 * - DESLIGADO por padrão (enabled = false);
 * - Automaticamente MUDO enquanto o microfone estiver escutando (state === "listening" / wake_detected);
 * - Respeita preferência explícita do usuário (botão em [Mais ▾] ou Ctrl+K).
 */
(() => {
  "use strict";

  const STORAGE_KEY = "jarvis_hud_ui_sounds";
  let enabled = false;
  let audioCtx = null;
  let micMutedOverride = false;

  try {
    enabled = localStorage.getItem(STORAGE_KEY) === "1";
  } catch (_) {
    enabled = false;
  }

  function ensureCtx() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    if (!audioCtx) {
      try { audioCtx = new Ctx(); } catch (_) { return null; }
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
    return audioCtx;
  }

  function isMicListening() {
    if (micMutedOverride) return true;
    const st = window.JarvisState?.getState?.() || document.body?.dataset?.state || "idle";
    return st === "listening" || st === "wake_detected";
  }

  function tone(freqStart, freqEnd, durSec, gainVal = 0.045, type = "sine") {
    if (!enabled || isMicListening()) return false;
    const ctx = ensureCtx();
    if (!ctx) return false;
    try {
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = type;
      osc.frequency.setValueAtTime(freqStart, now);
      if (freqEnd !== freqStart) {
        osc.frequency.exponentialRampToValueAtTime(Math.max(40, freqEnd), now + durSec);
      }
      g.gain.setValueAtTime(0.0001, now);
      g.gain.linearRampToValueAtTime(gainVal, now + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, now + durSec);
      osc.connect(g);
      g.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + durSec + 0.01);
      return true;
    } catch (_) {
      return false;
    }
  }

  const SOUNDS = {
    click:   () => tone(680, 520, 0.055, 0.032, "sine"),
    tab:     () => tone(440, 660, 0.085, 0.038, "triangle"),
    drawer:  () => tone(360, 540, 0.09, 0.034, "sine"),
    palette: () => tone(520, 780, 0.075, 0.036, "sine"),
    ok:      () => { tone(523.25, 659.25, 0.09, 0.042, "sine"); setTimeout(() => tone(783.99, 880, 0.11, 0.04, "sine"), 75); },
    err:     () => tone(240, 150, 0.16, 0.048, "sawtooth"),
  };

  function play(kind = "click") {
    if (!enabled || isMicListening()) return false;
    const fn = SOUNDS[kind] || SOUNDS.click;
    return Boolean(fn());
  }

  function syncToggleUi() {
    const btn = document.getElementById("ui-sounds-btn");
    const lbl = document.getElementById("ui-sounds-lbl");
    if (btn) {
      btn.classList.toggle("active", enabled);
      btn.setAttribute("aria-pressed", enabled ? "true" : "false");
    }
    if (lbl) lbl.textContent = enabled ? "Sons: ON" : "Sons: OFF";
  }

  function setEnabled(next) {
    enabled = Boolean(next);
    try { localStorage.setItem(STORAGE_KEY, enabled ? "1" : "0"); } catch (_) {}
    syncToggleUi();
    if (enabled && !isMicListening()) play("ok");
    return enabled;
  }

  function toggle() {
    return setEnabled(!enabled);
  }

  function bindGlobalFeedback() {
    syncToggleUi();
    document.getElementById("ui-sounds-btn")?.addEventListener("click", () => {
      const on = toggle();
      const msg = on
        ? "Sons de interface ativados (silenciados automaticamente ao ouvir)."
        : "Sons de interface desativados.";
      window.JarvisHUD?.showToast?.(msg, 2800, "info");
    });

    // Feedback tátil/sonoro sutil em cliques de botões reais
    document.addEventListener("click", (e) => {
      if (!enabled || isMicListening()) return;
      const btn = e.target?.closest?.("button, .nav-tab");
      if (!btn || btn.id === "ui-sounds-btn" || btn.id === "handsfree-btn" || btn.id === "ptt-btn") return;
      if (btn.classList.contains("nav-tab")) play("tab");
      else play("click");
    });
  }

  window.JarvisSounds = {
    play,
    isEnabled: () => enabled,
    isMutedByMic: isMicListening,
    setMicMuted: (flag) => { micMutedOverride = Boolean(flag); },
    setEnabled,
    toggle,
    syncToggleUi,
    bindGlobalFeedback,
  };
})();
