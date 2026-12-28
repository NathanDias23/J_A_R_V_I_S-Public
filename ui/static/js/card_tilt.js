/**
 * J.A.R.V.I.S. — Inclinação 3D Leve sob o Mouse (Delegada e Zero Vazamento)
 * - Aplica inclinação sutil (±3.2°) em cartões interativos sem atrapalhar canvases nem drag;
 * - Desativa automaticamente em modo Econômico (data-perf="eco") e sob prefers-reduced-motion.
 */
(() => {
  "use strict";

  const TILT_SELECTOR = ".ws-tool-card, .conn-card, .dallas-stat-box, .ticker-card, .cyber-score-card";
  const MAX_DEG = 3.2;

  function canTilt() {
    if (document.body?.dataset?.perf === "eco") return false;
    if (window.JarvisRAF?.isReducedMotion?.()) return false;
    return true;
  }

  let activeCard = null;

  function resetCard(card) {
    if (!card) return;
    card.style.transform = "";
    card.style.removeProperty("--tilt-gx");
    card.style.removeProperty("--tilt-gy");
  }

  function bindCardTilt() {
    document.addEventListener("pointermove", (e) => {
      if (!canTilt()) {
        if (activeCard) { resetCard(activeCard); activeCard = null; }
        return;
      }
      const card = e.target?.closest?.(TILT_SELECTOR);
      if (activeCard && activeCard !== card) {
        resetCard(activeCard);
        activeCard = null;
      }
      if (!card || card.querySelector("canvas, iframe")) return;
      // Não inclina enquanto o usuário edita um campo de texto dentro do cartão
      if (document.activeElement && card.contains(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) {
        resetCard(card);
        return;
      }
      const rect = card.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const nx = ((e.clientX - rect.left) / rect.width) - 0.5;
      const ny = ((e.clientY - rect.top) / rect.height) - 0.5;
      const rx = (-ny * MAX_DEG * 2).toFixed(2);
      const ry = (nx * MAX_DEG * 2).toFixed(2);
      card.style.transform = `perspective(900px) rotateX(${rx}deg) rotateY(${ry}deg) translateZ(2px)`;
      card.style.setProperty("--tilt-gx", `${((nx + 0.5) * 100).toFixed(0)}%`);
      card.style.setProperty("--tilt-gy", `${((ny + 0.5) * 100).toFixed(0)}%`);
      activeCard = card;
    }, { passive: true });

    document.addEventListener("pointerleave", () => {
      if (activeCard) { resetCard(activeCard); activeCard = null; }
    });
  }

  window.JarvisCardTilt = { bindCardTilt };
})();
