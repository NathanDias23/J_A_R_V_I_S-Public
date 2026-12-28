/**
 * J.A.R.V.I.S. v8.1 — Módulo HQ Isométrico Realista em Tela Cheia, Quadro de Fluxos, Comms Dock (AudioGate) & Modal de Entrega
 */
(() => {
  "use strict";
  window.JarvisHUD = window.JarvisHUD || {};

  const OFFICE_STATE_COLORS = {
    idle:      "#38bdf8",
    queued:    "#94a3b8",
    delegated: "#a78bfa",
    running:   "#ff9f1c",
    review:    "#facc15",
    delivered: "#10f5a8",
    failed:    "#ff4757",
  };
  const QUALITY_MODES = [
    { key: "auto", label: "⚡ Q:AUTO" },
    { key: 2,      label: "⚡ Q:ALTA" },
    { key: 1,      label: "⚡ Q:MÉDIA" },
    { key: 0,      label: "⚡ Q:30FPS" },
  ];

  function createOfficeModule(deps) {
    const {
      $,
      apiJson,
      escapeHtml,
      showToast,
      syncHiDpiCanvas,
      getAnimTime,
      sendCommand,
      getVoiceMod,
      getLastStatus,
      getCurrentView,
    } = deps;

    let lastOfficeSnapshot = null;
    let lastFlowBoard = null;
    let officeDeskNodes = [];
    let activeArtifactDelivery = null;
    let officeViewMode = "iso"; // "iso" (HQ Realista) | "radial"
    let isoEngine = null;
    let selectedDrawerDesk = null;
    let isFullscreen = false;
    let fsPlaceholder = null;
    let qualityIdx = 0;
    let activeCommsStreamEl = null;
    let activeCommsStreamId = null;
    let currentFloor = 1;

    function selectFloor(floorNum) {
      const n = Math.max(1, Math.min(6, Number(floorNum) || 1));
      currentFloor = n;
      const meta = isoEngine?.setFloor?.(n) || (window.JarvisHUD.HQ_FLOORS || [])[n - 1];
      const shell = $("office-hq-shell");
      if (shell) shell.dataset.floor = String(n);
      document.querySelectorAll(".hq-floor-btn").forEach((b) => {
        b.classList.toggle("active", Number(b.dataset.floor) === n);
      });
      // Move a cabine luminosa na coluna vertical do elevador (6F no topo = 0%, 1F na base = 83.3%)
      const cabin = $("hq-elev-cabin");
      if (cabin) {
        const slotIdx = 6 - n;
        cabin.style.top = `${(slotIdx * (100 / 6)).toFixed(2)}%`;
      }
      if ($("hq-floor-banner-title") && meta) {
        $("hq-floor-banner-title").textContent = `${meta.code} — ${meta.name}`;
      }
      if ($("hq-floor-banner-sub") && meta) {
        $("hq-floor-banner-sub").textContent = meta.subtitle || "";
      }
    }

    function openAgentDrawer(desk) {
      if (!desk || typeof desk !== "object") return;
      selectedDrawerDesk = desk;
      const modal = $("agent-drawer-modal");
      if (!modal) return;
      if ($("agent-drawer-name")) $("agent-drawer-name").textContent = `${desk.agent_name.toUpperCase()} — ${desk.role || "Especialista"}`;
      if ($("agent-drawer-role")) $("agent-drawer-role").textContent = desk.specialty || "";
      if ($("agent-drawer-state")) $("agent-drawer-state").textContent = (desk.state_label || desk.state || "idle").toUpperCase();
      if ($("agent-drawer-progress")) $("agent-drawer-progress").style.width = `${Math.max(0, Math.min(100, Number(desk.progress || 0)))}%`;
      if ($("agent-drawer-detail")) $("agent-drawer-detail").textContent = desk.detail || desk.current_goal || "Em prontidão.";
      if ($("dispatch-agent-select")) $("dispatch-agent-select").value = desk.agent_name;

      const logEl = $("agent-drawer-log");
      if (logEl) {
        const evs = (lastOfficeSnapshot?.recent_events || []).filter((e) => e.agent_name === desk.agent_name);
        logEl.innerHTML = evs.length
          ? evs.slice(0, 8).map((ev) => `<div class="office-event-row">[${escapeHtml((ev.timestamp || "").slice(11, 19))}] ${escapeHtml(ev.message)}</div>`).join("")
          : `<div class="agenda-empty">Nenhuma atividade registrada para ${escapeHtml(desk.agent_name)} nesta sessão.</div>`;
      }
      modal.classList.remove("hidden");
    }

    function closeAgentDrawer() {
      $("agent-drawer-modal")?.classList.add("hidden");
    }

    function setOfficeViewMode(mode) {
      officeViewMode = mode === "radial" ? "radial" : "iso";
      $("agents-iso-canvas")?.classList.toggle("hidden", officeViewMode !== "iso");
      $("agents-office-canvas")?.classList.toggle("hidden", officeViewMode !== "radial");
      $("iso-cam-controls")?.classList.toggle("hidden", officeViewMode !== "iso");
      $("office-mode-iso")?.classList.toggle("active", officeViewMode === "iso");
      $("office-mode-radial")?.classList.toggle("active", officeViewMode === "radial");
      if (officeViewMode === "iso") {
        isoEngine?.start();
        setTimeout(() => isoEngine?.resize(), 30);
      } else {
        isoEngine?.stop();
        drawGraph();
      }
    }

    function setVisible(isVisible) {
      if (!isoEngine) return;
      if (isVisible && officeViewMode === "iso") {
        isoEngine.start();
        refreshFlowBoard();
        setTimeout(() => isoEngine?.resize(), 40);
      } else {
        isoEngine.stop();
        if (!isVisible && isFullscreen) setFullscreen(false);
      }
    }

    // -------------------- MODO TELA CHEIA (HQ FULLSCREEN v8.1) --------------------
    function setOverlayVisible(overlayId, toggleBtnId, show) {
      const panel = $(overlayId);
      if (!panel) return;
      panel.classList.toggle("hidden", !show);
      if (toggleBtnId) $(toggleBtnId)?.classList.toggle("active", Boolean(show));
    }

    function setFullscreen(nextState) {
      const shell = $("office-hq-shell");
      if (!shell) return;
      isFullscreen = Boolean(nextState);
      if (isFullscreen) {
        // Move #office-hq-shell para document.body (evita contain: layout e z-index de .glass-card / .subview-layout!)
        if (shell.parentNode !== document.body) {
          fsPlaceholder = document.createComment("office-hq-shell-anchor");
          shell.parentNode?.insertBefore(fsPlaceholder, shell);
          document.body.appendChild(shell);
        }
      } else if (fsPlaceholder && fsPlaceholder.parentNode) {
        fsPlaceholder.parentNode.insertBefore(shell, fsPlaceholder);
        fsPlaceholder.remove();
        fsPlaceholder = null;
      }
      shell.classList.toggle("hq-fullscreen", isFullscreen);
      document.body.classList.toggle("hq-fs-active", isFullscreen);
      $("hq-fs-topbar")?.classList.toggle("hidden", !isFullscreen);
      $("office-fullscreen-btn")?.classList.toggle("active", isFullscreen);
      if ($("office-fullscreen-btn")) {
        $("office-fullscreen-btn").textContent = isFullscreen ? "✕ Sair Tela Cheia" : "⛶ Tela Cheia";
      }
      if (isFullscreen) {
        if (officeViewMode !== "iso") setOfficeViewMode("iso");
        setOverlayVisible("hq-flow-overlay", "hq-flow-toggle-btn", true);
        setOverlayVisible("hq-comms-dock", "hq-comms-toggle-btn", true);
        $("hq-comms-dock")?.classList.remove("collapsed");
        refreshFlowBoard();
        // Solicita fullscreen do documento inteiro (mantém modais e toasts sempre por cima!)
        if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
          document.documentElement.requestFullscreen().catch(() => {});
        }
      } else {
        if (document.fullscreenElement && document.exitFullscreen) {
          document.exitFullscreen().catch(() => {});
        }
      }
      requestAnimationFrame(() => {
        if (officeViewMode === "iso") {
          isoEngine?.start();
          isoEngine?.resize();
        } else {
          drawGraph();
        }
      });
    }

    function toggleFullscreen() {
      setFullscreen(!isFullscreen);
    }

    // -------------------- QUADRO DE FLUXOS (HUD OVERLAY) --------------------
    function formatMs(ms) {
      const v = Number(ms || 0);
      if (v <= 0) return "—";
      return v >= 1000 ? `${(v / 1000).toFixed(1)}s` : `${Math.round(v)} ms`;
    }

    function renderFlowBoard(board) {
      if (!board) return;
      lastFlowBoard = board;
      if ($("hq-flow-latency")) {
        $("hq-flow-latency").textContent = board.avg_run_ms ? `média ${formatMs(board.avg_run_ms)}` : `${board.active_count || 0} ativos`;
      }
      if ($("hq-fs-metrics")) {
        $("hq-fs-metrics").textContent = `${board.active_count || 0} ativos • ${board.total_deliveries || 0} entregas${board.avg_run_ms ? " • " + formatMs(board.avg_run_ms) : ""}`;
      }
      if (board.audio_gate) updateCommsGateBadge(board.audio_gate);

      const stagesEl = $("hq-flow-stages");
      if (stagesEl) {
        const stages = board.stages || [];
        const failed = board.failed || [];
        const parts = stages.map((st) => {
          const col = OFFICE_STATE_COLORS[st.key] || "#38bdf8";
          const cards = (st.agents || []).map((a) => `
            <div class="hq-stage-card" data-flow-agent="${escapeHtml(a.agent_name)}" style="border-left-color:${col}">
              <div class="hq-stage-card-top">
                <strong>${escapeHtml(a.agent_name)}</strong>
                <span>${Number(a.progress || 0)}% • ${escapeHtml(formatMs(a.stage_elapsed_ms || a.last_run_ms))}</span>
              </div>
              <div style="opacity:.78;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(a.detail || "")}</div>
              <div class="hq-stage-prog"><span style="width:${Math.max(0, Math.min(100, Number(a.progress || 0)))}%;background:${col}"></span></div>
            </div>
          `).join("");
          return `
            <div class="hq-stage-group">
              <div class="hq-stage-head" style="color:${col}">
                <span>${escapeHtml(st.label)}</span>
                <span class="hq-stage-count">${(st.agents || []).length}</span>
              </div>
              ${cards || `<div style="font-size:.64rem;opacity:.45">Vazio</div>`}
            </div>
          `;
        });
        if (failed.length) {
          parts.push(`
            <div class="hq-stage-group" style="border-color:rgba(255,71,87,.5)">
              <div class="hq-stage-head" style="color:#ff4757"><span>Falhou</span><span class="hq-stage-count">${failed.length}</span></div>
              ${failed.map((a) => `<div class="hq-stage-card" data-flow-agent="${escapeHtml(a.agent_name)}" style="border-left-color:#ff4757"><strong>${escapeHtml(a.agent_name)}</strong><div>${escapeHtml(a.detail || "")}</div></div>`).join("")}
            </div>
          `);
        }
        stagesEl.innerHTML = parts.join("");
        stagesEl.querySelectorAll("[data-flow-agent]").forEach((el) => {
          el.addEventListener("click", () => {
            const name = el.dataset.flowAgent;
            isoEngine?.focusAgent(name);
            const desk = (lastOfficeSnapshot?.desks || []).find((d) => d.agent_name === name);
            if (desk) openAgentDrawer(desk);
          });
        });
      }

      const linksEl = $("hq-flow-links");
      if (linksEl) {
        const links = board.links || [];
        linksEl.innerHTML = links.length
          ? links.slice(0, 6).map((lk) => `<span class="hq-link-pill">${escapeHtml(lk.from)} → ${escapeHtml(lk.to)}</span>`).join("")
          : `<span style="opacity:.55">Conexões ativas aparecerão aqui ao despachar agentes.</span>`;
      }

      const lastDel = board.last_delivery;
      const openBtn = $("hq-flow-open-last");
      if ($("hq-flow-last-label")) {
        $("hq-flow-last-label").textContent = lastDel
          ? `${lastDel.agent_name}: ${lastDel.title || lastDel.file_name}`
          : "Sem entregas nesta sessão.";
      }
      if (openBtn) {
        openBtn.disabled = !lastDel?.delivery_id;
        openBtn.dataset.deliveryId = lastDel?.delivery_id || "";
      }
    }

    async function refreshFlowBoard() {
      try {
        const res = await apiJson("/api/office/flow");
        if (res && res.ok) renderFlowBoard(res);
      } catch (_) {}
    }

    // -------------------- COMMS DOCK (CHAT COMPACTO + MICROFONE AUDIOGATE) --------------------
    function appendCommsMessage(role, text, who = "") {
      const feed = $("hq-comms-feed");
      if (!feed || !text) return null;
      const div = document.createElement("div");
      div.className = `hq-comms-msg ${role}`;
      if (who) {
        const sp = document.createElement("span");
        sp.className = "hq-comms-who";
        sp.textContent = who;
        div.appendChild(sp);
      }
      const body = document.createElement("span");
      body.textContent = text;
      div.appendChild(body);
      feed.appendChild(div);
      while (feed.children.length > 28) feed.removeChild(feed.firstChild);
      feed.scrollTop = feed.scrollHeight;
      return body;
    }

    function onCommsAck(ackText) {
      if (!ackText) return;
      appendCommsMessage("system", ackText, "ACK");
    }

    function onCommsStreamDelta(streamId, delta) {
      if (!delta) return;
      if (activeCommsStreamId !== streamId || !activeCommsStreamEl) {
        activeCommsStreamId = streamId;
        activeCommsStreamEl = appendCommsMessage("assistant", delta, "J.A.R.V.I.S. • streaming");
      } else {
        activeCommsStreamEl.textContent += delta;
        const feed = $("hq-comms-feed");
        if (feed) feed.scrollTop = feed.scrollHeight;
      }
    }

    function onCommsReply(text, meta = "J.A.R.V.I.S.") {
      const short = String(text || "").trim();
      if (!short) return;
      if (activeCommsStreamEl) {
        activeCommsStreamEl.textContent = short;
        activeCommsStreamEl = null;
        activeCommsStreamId = null;
        return;
      }
      appendCommsMessage("assistant", short, meta);
    }

    function syncCommsTargetOptions(desks) {
      const sel = $("hq-comms-target");
      if (!sel || !Array.isArray(desks)) return;
      const prev = sel.value || "jarvis";
      const opts = [`<option value="jarvis">J.A.R.V.I.S. (Maestro)</option>`];
      desks.forEach((d) => {
        opts.push(`<option value="${escapeHtml(d.agent_name)}">🤖 ${escapeHtml(d.agent_name)} — ${escapeHtml(d.role || "Especialista")}</option>`);
      });
      sel.innerHTML = opts.join("");
      if (Array.from(sel.options).some((o) => o.value === prev)) sel.value = prev;
    }

    function updateCommsGateBadge(stateOrInfo) {
      const badge = $("hq-comms-gate-badge");
      const micBtn = $("hq-comms-mic-btn");
      if (!badge) return;
      if (stateOrInfo === "recording") {
        badge.className = "hq-gate-badge recording";
        badge.textContent = "GRAVANDO...";
        micBtn?.classList.add("recording");
        micBtn?.classList.remove("blocked");
        return;
      }
      if (stateOrInfo === "transcribing") {
        badge.className = "hq-gate-badge blocked";
        badge.textContent = "TRANSCREVENDO";
        micBtn?.classList.remove("recording");
        return;
      }
      const blocked = Boolean(stateOrInfo && (stateOrInfo.blocked || stateOrInfo.mic_blocked || stateOrInfo.speaking));
      const reason = (stateOrInfo && (stateOrInfo.reason || stateOrInfo.block_reason)) || (stateOrInfo?.speaking ? "speaking" : "open");
      micBtn?.classList.remove("recording");
      micBtn?.classList.toggle("blocked", blocked);
      if (blocked) {
        badge.className = "hq-gate-badge blocked";
        badge.textContent = reason === "speaking" ? "FALANDO (BLOQ.)" : "COOLDOWN (BLOQ.)";
      } else {
        badge.className = "hq-gate-badge open";
        badge.textContent = "MIC LIVRE";
      }
    }

    async function sendCommsMessage(rawText) {
      const clean = String(rawText || "").trim();
      if (!clean) return;
      const target = $("hq-comms-target")?.value || "jarvis";
      appendCommsMessage("user", clean, target === "jarvis" ? "VOCÊ → JARVIS" : `VOCÊ → ${target.toUpperCase()}`);

      if (target === "jarvis") {
        if (typeof sendCommand === "function") {
          await sendCommand(clean, false);
        }
        return;
      }
      // Envio direto para agente específico com atualização no HQ + Auto-Open
      isoEngine?.focusAgent(target);
      const res = await apiJson("/api/agents/dispatch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ agent_name: target, goal: clean, background: false }),
      });
      const reply = res.summary || res.message || res.error || "Ordem executada.";
      appendCommsMessage("assistant", reply.slice(0, 320), target.toUpperCase());
      if (res.data?.delivery) openArtifactModal(res.data.delivery);
      const snap = await apiJson("/api/office/state");
      renderOfficePanels(snap);
      refreshFlowBoard();
    }

    // -------------------- MODAL DE ENTREGA AUTOMÁTICA --------------------
    function openArtifactModal(delivery) {
      if (!delivery || typeof delivery !== "object") return;
      activeArtifactDelivery = delivery;
      const modal = $("artifact-modal");
      if (!modal) return;
      const qaBadge = delivery.qa_seal ? ` • ${delivery.qa_seal}` : "";
      if ($("artifact-modal-agent")) {
        $("artifact-modal-agent").textContent = `AGENTE ${(delivery.agent_name || "JARVIS").toUpperCase()}${qaBadge}`;
      }
      if ($("artifact-modal-title")) $("artifact-modal-title").textContent = delivery.title || delivery.file_name || "Entrega de Agente";
      if ($("artifact-modal-path")) $("artifact-modal-path").textContent = delivery.file_path || "";
      const statusEl = $("artifact-modal-status");
      if (statusEl) {
        if (delivery.opened) {
          statusEl.className = "artifact-status-bar";
          statusEl.textContent = `✓ Arquivo validado (${delivery.size_bytes || 0} bytes) e aberto automaticamente no aplicativo padrão.`;
        } else {
          statusEl.className = "artifact-status-bar fallback";
          statusEl.textContent = `⚠ Exibição no painel (${delivery.open_mode || "fallback"}): ${delivery.fallback_reason || "Arquivo exibido diretamente no HUD."}`;
        }
      }
      if ($("artifact-modal-preview")) {
        $("artifact-modal-preview").textContent = delivery.preview || "(Arquivo binário ou sem prévia textual — clique em 'Abrir no App Padrão'.)";
      }
      $("island-delivery-btn")?.classList.remove("hidden");
      if ($("island-last-delivery-box")) {
        $("island-last-delivery-box").innerHTML = `<strong>Última entrega:</strong> ${escapeHtml(delivery.title || delivery.file_name)} (${escapeHtml(delivery.agent_name || "")}) — ${delivery.opened ? "aberto automaticamente" : escapeHtml(delivery.open_mode || "painel")}`;
      }
      modal.classList.remove("hidden");
    }

    function closeArtifactModal() {
      $("artifact-modal")?.classList.add("hidden");
    }

    function renderPipelineBanner(p) {
      const el = $("office-pipeline-banner");
      if (!el || !p) return;
      el.classList.remove("hidden");
      const stagesTxt = (p.stages || [])
        .map((s) => `${s.agent_name}(${s.success ? "✓" : "!"})`)
        .join(" → ");
      el.textContent = `Pipeline [${p.pipeline}] (${p.status}): ${p.topic || ""} ${stagesTxt ? "• " + stagesTxt : ""}`;
    }

    function renderOfficePanels(office) {
      if (!office) return;
      lastOfficeSnapshot = office;
      syncCommsTargetOptions(office.desks || []);
      if ($("office-active-badge")) {
        $("office-active-badge").textContent = `${office.active_count || 0} ATIVOS`;
        $("office-active-badge").classList.toggle("online", (office.active_count || 0) > 0);
      }
      if ($("office-deliveries-badge")) {
        $("office-deliveries-badge").textContent = `${office.total_deliveries || 0} ENTREGAS`;
      }
      if ($("hq-fs-metrics")) {
        $("hq-fs-metrics").textContent = `${office.active_count || 0} ativos • ${office.total_deliveries || 0} entregas`;
      }

      const dList = $("office-deliveries-list");
      const deliveries = office.deliveries || [];
      if (dList) {
        dList.innerHTML = deliveries.length
          ? deliveries.map((d) => `
              <div class="office-delivery-item" data-open-delivery="${escapeHtml(d.delivery_id)}">
                <div>
                  <strong>${escapeHtml(d.title || d.file_name)}</strong><br/>
                  <span style="opacity:.7">${escapeHtml(d.agent_name)} • ${escapeHtml(d.open_mode)}</span>
                </div>
                <span class="micro-badge ${d.opened ? "online" : ""}">${d.opened ? "ABERTO" : "VER"}</span>
              </div>
            `).join("")
          : `<div class="hud-empty-state"><strong>Nenhuma entrega registrada ainda</strong><span class="hud-empty-hint">Clique em um agente ou use Pipeline QA / Radar Afiliados acima.</span></div>`;
        dList.querySelectorAll("[data-open-delivery]").forEach((el) => {
          el.addEventListener("click", async () => {
            const res = await apiJson(`/api/office/artifact?id=${encodeURIComponent(el.dataset.openDelivery)}`);
            if (res.ok && res.delivery) openArtifactModal(res.delivery);
          });
        });
      }

      const eLog = $("office-events-log");
      const events = office.recent_events || [];
      if (eLog) {
        eLog.innerHTML = events.length
          ? events.slice(0, 14).map((ev) => `
              <div class="office-event-row">
                <span style="opacity:.65">[${escapeHtml((ev.timestamp || "").slice(11, 19))}]</span>
                ${escapeHtml(ev.message)}
              </div>
            `).join("")
          : `<div class="hud-empty-state"><strong>Aguardando eventos dos agentes</strong><span class="hud-empty-hint">Selecione um andar no elevador à esquerda ou envie uma ordem.</span></div>`;
      }
      if (selectedDrawerDesk && office.desks) {
        const fresh = office.desks.find((d) => d.agent_name === selectedDrawerDesk.agent_name);
        if (fresh && !$("agent-drawer-modal")?.classList.contains("hidden")) {
          openAgentDrawer(fresh);
        }
      }
      if (officeViewMode === "radial") drawGraph();
      else isoEngine?.triggerRender();
      refreshFlowBoard();
    }

    function drawGraph() {
      const sync = syncHiDpiCanvas($("agents-office-canvas"));
      if (!sync) return;
      const { ctx, w, h } = sync;
      ctx.clearRect(0, 0, w, h);

      const animT = typeof getAnimTime === "function" ? getAnimTime() : 0;
      const desks = (lastOfficeSnapshot && lastOfficeSnapshot.desks) || [];
      const cx = w * 0.5;
      const cy = h * 0.5;
      const orbitR = Math.min(w, h) * 0.35;

      ctx.strokeStyle = "rgba(0, 229, 255, 0.14)";
      ctx.lineWidth = 1;
      [orbitR * 0.48, orbitR, orbitR * 1.18].forEach((r) => {
        ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke();
      });

      officeDeskNodes = [];
      const count = Math.max(1, desks.length);

      desks.forEach((desk, idx) => {
        const angle = (idx / count) * Math.PI * 2 - Math.PI / 2;
        const nx = cx + Math.cos(angle) * orbitR;
        const ny = cy + Math.sin(angle) * orbitR;
        const stCol = OFFICE_STATE_COLORS[desk.state] || "#38bdf8";
        const isBusy = ["queued", "delegated", "running", "review"].includes(desk.state);

        ctx.strokeStyle = isBusy ? stCol : "rgba(56, 189, 248, 0.25)";
        ctx.lineWidth = isBusy ? 2.0 : 1.1;
        ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(nx, ny); ctx.stroke();

        if (isBusy) {
          const t = (animT * 0.7 + idx * 0.23) % 1.0;
          const px = cx + (nx - cx) * t;
          const py = cy + (ny - cy) * t;
          ctx.fillStyle = stCol;
          ctx.beginPath(); ctx.arc(px, py, 3.2, 0, Math.PI * 2); ctx.fill();
        }

        const nodeR = 23;
        if (isBusy) {
          const pulseR = nodeR + 4 + Math.sin(animT * 4 + idx) * 3;
          ctx.strokeStyle = stCol;
          ctx.globalAlpha = 0.45;
          ctx.lineWidth = 2;
          ctx.beginPath(); ctx.arc(nx, ny, pulseR, 0, Math.PI * 2); ctx.stroke();
          ctx.globalAlpha = 1.0;
        }

        ctx.fillStyle = "#04142a";
        ctx.beginPath(); ctx.arc(nx, ny, nodeR, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = stCol;
        ctx.lineWidth = 2.2;
        ctx.stroke();

        const prog = Math.max(0, Math.min(100, Number(desk.progress || 0)));
        if (prog > 0) {
          ctx.strokeStyle = "#ffffff";
          ctx.lineWidth = 2.4;
          ctx.beginPath();
          ctx.arc(nx, ny, nodeR + 3, -Math.PI / 2, -Math.PI / 2 + (prog / 100) * Math.PI * 2);
          ctx.stroke();
        }

        ctx.fillStyle = "#e8faff";
        ctx.font = "700 10px monospace";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText((desk.agent_name || "AG").slice(0, 4).toUpperCase(), nx, ny - 2);

        ctx.fillStyle = stCol;
        ctx.font = "600 9px sans-serif";
        ctx.fillText(desk.state_label || desk.state, nx, ny + nodeR + 11);

        ctx.fillStyle = "#a8d8f0";
        ctx.font = "500 9px monospace";
        ctx.fillText(desk.agent_name, nx, ny + nodeR + 22);

        if ((desk.deliveries_count || 0) > 0) {
          ctx.fillStyle = "#10f5a8";
          ctx.beginPath(); ctx.arc(nx + 16, ny - 16, 8, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = "#02121f";
          ctx.font = "700 9px monospace";
          ctx.fillText(String(desk.deliveries_count), nx + 16, ny - 16);
        }

        officeDeskNodes.push({ x: nx, y: ny, r: nodeR + 6, desk });
      });

      ctx.fillStyle = "#051c38";
      ctx.beginPath(); ctx.arc(cx, cy, 30, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = "#00e5ff";
      ctx.lineWidth = 2.6;
      ctx.stroke();
      ctx.fillStyle = "#ffffff";
      ctx.font = "700 10px monospace";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("JARVIS", cx, cy - 4);
      ctx.fillStyle = "#ffbe3b";
      ctx.font = "600 8px monospace";
      ctx.fillText("MAESTRO", cx, cy + 8);
    }

    async function runBidirectionalMaestriSync() {
      const res = await apiJson("/api/maestri/sync", { method: "POST" });
      const pulledN = res.pulled?.applied || 0;
      showToast(
        res.ok
          ? `Maestri sincronizado (${res.exported_count || 0} papéis exportados, ${pulledN} status aplicados).`
          : (res.error || "Falha ao sincronizar Maestri."),
        3800
      );
      const snap = await apiJson("/api/office/state");
      renderOfficePanels(snap);
    }

    function bind() {
      const isoCanvas = $("agents-iso-canvas");
      if (isoCanvas && window.JarvisHUD?.createIsometricOffice) {
        isoEngine = window.JarvisHUD.createIsometricOffice({
          canvas: isoCanvas,
          onSelectAgent: (desk) => openAgentDrawer(desk),
          getOfficeSnapshot: () => lastOfficeSnapshot,
          getTelemetry: () => {
            const st = getLastStatus?.() || {};
            const ping = st.system?.network_ping_ms;
            return { online: navigator.onLine !== false, latencyMs: ping != null ? Math.round(ping) : null };
          },
          onSelectMaestro: () => {
            setOverlayVisible("hq-comms-dock", "hq-comms-toggle-btn", true);
            $("hq-comms-dock")?.classList.remove("collapsed");
            if ($("hq-comms-target")) $("hq-comms-target").value = "jarvis";
            $("hq-comms-input")?.focus();
          },
          onSelectBoard: () => {
            const panel = $("hq-flow-overlay");
            const show = panel ? panel.classList.contains("hidden") : true;
            setOverlayVisible("hq-flow-overlay", "hq-flow-toggle-btn", show);
            if (show) refreshFlowBoard();
          },
        });
      }

      const vMod = getVoiceMod?.();
      if (vMod && typeof vMod.onGateChange === "function") {
        vMod.onGateChange((info) => updateCommsGateBadge(info));
      }

      $("office-mode-iso")?.addEventListener("click", () => setOfficeViewMode("iso"));
      $("office-mode-radial")?.addEventListener("click", () => setOfficeViewMode("radial"));
      $("iso-zoom-in")?.addEventListener("click", () => isoEngine?.zoomIn());
      $("iso-zoom-out")?.addEventListener("click", () => isoEngine?.zoomOut());
      $("iso-cam-reset")?.addEventListener("click", () => isoEngine?.resetCamera());

      // Qualidade adaptativa
      $("office-quality-btn")?.addEventListener("click", () => {
        qualityIdx = (qualityIdx + 1) % QUALITY_MODES.length;
        const m = QUALITY_MODES[qualityIdx];
        isoEngine?.setQuality(m.key);
        if ($("office-quality-btn")) $("office-quality-btn").textContent = m.label;
      });

      // Tela Cheia (botões + sincronismo com saída via ESC nativo do navegador)
      $("office-fullscreen-btn")?.addEventListener("click", toggleFullscreen);
      $("iso-fs-mini-btn")?.addEventListener("click", toggleFullscreen);
      $("hq-fs-exit-btn")?.addEventListener("click", () => setFullscreen(false));
      document.addEventListener("fullscreenchange", () => {
        if (!document.fullscreenElement && isFullscreen) setFullscreen(false);
      });

      // Atalhos de teclado: F alterna Tela Cheia na aba Agentes; ESC fecha modais ou sai da Tela Cheia
      window.addEventListener("keydown", (e) => {
        const tag = document.activeElement?.tagName;
        const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
        if (e.key === "Escape") {
          if (!$("artifact-modal")?.classList.contains("hidden")) { closeArtifactModal(); return; }
          if (!$("agent-drawer-modal")?.classList.contains("hidden")) { closeAgentDrawer(); return; }
          if (isFullscreen) { setFullscreen(false); return; }
        }
        if (!typing && !e.ctrlKey && !e.altKey && !e.metaKey && (e.key === "f" || e.key === "F")) {
          const cur = typeof getCurrentView === "function" ? getCurrentView() : document.body.dataset.view;
          if (cur === "agents") {
            e.preventDefault();
            toggleFullscreen();
          }
        }
      });

      // Toggles de overlays (Fluxos + Comms)
      const toggleFlow = () => {
        const hidden = $("hq-flow-overlay")?.classList.contains("hidden");
        setOverlayVisible("hq-flow-overlay", "hq-flow-toggle-btn", hidden);
        if (hidden) refreshFlowBoard();
      };
      const toggleComms = () => {
        const hidden = $("hq-comms-dock")?.classList.contains("hidden");
        setOverlayVisible("hq-comms-dock", "hq-comms-toggle-btn", hidden);
        if (hidden) $("hq-comms-dock")?.classList.remove("collapsed");
      };
      $("hq-flow-toggle-btn")?.addEventListener("click", toggleFlow);
      $("iso-toggle-flow-mini")?.addEventListener("click", toggleFlow);
      $("hq-flow-close-btn")?.addEventListener("click", () => setOverlayVisible("hq-flow-overlay", "hq-flow-toggle-btn", false));
      $("hq-comms-toggle-btn")?.addEventListener("click", toggleComms);
      $("iso-toggle-comms-mini")?.addEventListener("click", toggleComms);
      $("hq-comms-collapse-btn")?.addEventListener("click", () => {
        const dock = $("hq-comms-dock");
        if (!dock) return;
        const col = dock.classList.toggle("collapsed");
        if ($("hq-comms-collapse-btn")) $("hq-comms-collapse-btn").textContent = col ? "▴" : "▾";
      });

      // Auto-Open da última entrega no Quadro de Fluxos
      $("hq-flow-open-last")?.addEventListener("click", async () => {
        const did = $("hq-flow-open-last")?.dataset.deliveryId || lastFlowBoard?.last_delivery?.delivery_id;
        if (!did) return;
        const res = await apiJson("/api/office/open-artifact", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ delivery_id: did }),
        });
        if (res.delivery) openArtifactModal(res.delivery);
        else {
          const art = await apiJson(`/api/office/artifact?id=${encodeURIComponent(did)}`);
          if (art.ok && art.delivery) openArtifactModal(art.delivery);
        }
        showToast(res.message || "Entrega aberta!", 3500);
      });

      // Comms Dock: texto + microfone Push-to-Talk integrado ao AudioGate
      $("hq-comms-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const inp = $("hq-comms-input");
        const txt = (inp?.value || "").trim();
        if (!txt) return;
        inp.value = "";
        await sendCommsMessage(txt);
      });
      const commsMic = $("hq-comms-mic-btn");
      const startCommsMic = () => {
        const vm = getVoiceMod?.();
        if (!vm || typeof vm.startGatedRecording !== "function") {
          showToast("Módulo de voz indisponível.");
          return;
        }
        vm.startGatedRecording({
          onTranscript: (text) => sendCommsMessage(text),
          onStateChange: (st, info) => updateCommsGateBadge(st === "blocked" ? (info || { blocked: true }) : st),
        });
      };
      const stopCommsMic = () => { getVoiceMod?.()?.stopGatedRecording?.(false); };
      commsMic?.addEventListener("mousedown", startCommsMic);
      commsMic?.addEventListener("mouseup", stopCommsMic);
      commsMic?.addEventListener("mouseleave", stopCommsMic);
      commsMic?.addEventListener("touchstart", (e) => { e.preventDefault(); startCommsMic(); });
      commsMic?.addEventListener("touchend", (e) => { e.preventDefault(); stopCommsMic(); });

      // Sincronização Maestri bidirecional
      $("office-maestri-sync-btn")?.addEventListener("click", runBidirectionalMaestriSync);
      $("hq-fs-maestri-btn")?.addEventListener("click", runBidirectionalMaestriSync);

      // Drawer do agente
      $("agent-drawer-close")?.addEventListener("click", closeAgentDrawer);
      $("agent-drawer-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const inp = $("agent-drawer-input");
        const goal = (inp?.value || "").trim();
        if (!goal || !selectedDrawerDesk) return;
        inp.value = "";
        showToast(`Ordem enviada para ${selectedDrawerDesk.agent_name}!`);
        const res = await apiJson("/api/agents/dispatch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ agent_name: selectedDrawerDesk.agent_name, goal, background: false }),
        });
        if (res.data?.delivery) openArtifactModal(res.data.delivery);
        const snap = await apiJson("/api/office/state");
        renderOfficePanels(snap);
      });
      $("agent-drawer-open-delivery")?.addEventListener("click", async () => {
        if (!selectedDrawerDesk?.last_artifact_id) {
          showToast("Este agente ainda não gerou nenhuma entrega nesta sessão.");
          return;
        }
        const res = await apiJson(`/api/office/artifact?id=${encodeURIComponent(selectedDrawerDesk.last_artifact_id)}`);
        if (res.ok && res.delivery) openArtifactModal(res.delivery);
      });
      $("agent-drawer-maestri")?.addEventListener("click", async () => {
        const res = await apiJson("/api/maestri/delegate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            target: "maestri",
            module_hint: selectedDrawerDesk?.agent_name || "office",
            prompt: `Colaborar com agente ${selectedDrawerDesk?.agent_name || "JARVIS"}: ${selectedDrawerDesk?.current_goal || "abrir workspace"}`,
          }),
        });
        showToast(res.message || "Maestri acionado!", 4500);
      });
      $("agent-drawer-antigravity")?.addEventListener("click", async () => {
        const res = await apiJson("/api/evolution/antigravity", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            module: selectedDrawerDesk?.agent_name || "office",
            hint: selectedDrawerDesk?.current_goal || `Evoluir módulo ligado ao agente ${selectedDrawerDesk?.agent_name || ""}`,
          }),
        });
        showToast(res.message || "Antigravity IDE acionado!", 4500);
      });
      $("agent-drawer-claude")?.addEventListener("click", async () => {
        const res = await apiJson("/api/maestri/delegate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            target: "claude",
            module_hint: selectedDrawerDesk?.agent_name || "engenheiro",
            prompt: selectedDrawerDesk?.current_goal || `Revisar arquitetura do agente ${selectedDrawerDesk?.agent_name || "JARVIS"}`,
          }),
        });
        showToast(res.message || "Briefing delegado para Claude!", 4500);
      });

      // Elevador Multi-Andares (1F..5F + teclas 1..5 no modo HQ/Tela Cheia)
      document.querySelectorAll(".hq-floor-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
          selectFloor(Number(btn.dataset.floor || 1));
          const meta = (window.JarvisHUD.HQ_FLOORS || [])[currentFloor - 1];
          if (meta) showToast(`Elevador HQ → ${meta.code}: ${meta.name}`, 2400);
        });
      });
      window.addEventListener("keydown", (e) => {
        const tag = document.activeElement?.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        if ((getCurrentView() === "agents" || isFullscreen) && e.key >= "1" && e.key <= "6" && !e.ctrlKey && !e.altKey) {
          selectFloor(Number(e.key));
        }
      });

      $("office-refresh-btn")?.addEventListener("click", async () => {
        const snap = await apiJson("/api/office/state");
        renderOfficePanels(snap);
      });
      $("office-radar-btn")?.addEventListener("click", async () => {
        showToast("Disparando agente Afiliados (Radar de Ofertas)...");
        const res = await apiJson("/api/business/affiliate-radar", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ niche: "tecnologia" }),
        });
        if (res.delivery) openArtifactModal(res.delivery);
        const snap = await apiJson("/api/office/state");
        renderOfficePanels(snap);
      });
      const triggerPipeline = async () => {
        showToast("Executando Pipeline DAG: Pesquisa → Afiliados → QA Automático...");
        const res = await apiJson("/api/office/pipeline", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pipeline: "campanha_afiliados", topic: "tecnologia" }),
        });
        if (res.delivery) openArtifactModal(res.delivery);
        if (res.qa_seal) showToast(`Pipeline concluído — ${res.qa_seal}`, 4500);
        const snap = await apiJson("/api/office/state");
        renderOfficePanels(snap);
      };
      $("office-pipeline-btn")?.addEventListener("click", triggerPipeline);
      $("hq-fs-pipeline-btn")?.addEventListener("click", triggerPipeline);

      $("agents-office-canvas")?.addEventListener("click", async (ev) => {
        const canvas = $("agents-office-canvas");
        if (!canvas) return;
        const rect = canvas.getBoundingClientRect();
        const mx = ev.clientX - rect.left;
        const my = ev.clientY - rect.top;
        const hit = officeDeskNodes.find((n) => Math.hypot(n.x - mx, n.y - my) <= n.r);
        if (!hit) return;
        openAgentDrawer(hit.desk);
      });
      $("artifact-modal-close-btn")?.addEventListener("click", closeArtifactModal);
      $("artifact-modal-open-btn")?.addEventListener("click", async () => {
        if (!activeArtifactDelivery?.delivery_id) return;
        const res = await apiJson("/api/office/open-artifact", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ delivery_id: activeArtifactDelivery.delivery_id }),
        });
        if (res.delivery) openArtifactModal(res.delivery);
        showToast(res.message || "Tentativa de abertura registrada.", 4000);
      });
      $("artifact-modal-copy-btn")?.addEventListener("click", () => {
        if (activeArtifactDelivery?.file_path && navigator.clipboard) {
          navigator.clipboard.writeText(activeArtifactDelivery.file_path).then(() => showToast("Caminho copiado!")).catch(() => {});
        }
      });
    }

    const api = {
      openArtifactModal,
      closeArtifactModal,
      openAgentDrawer,
      closeAgentDrawer,
      setOfficeViewMode,
      setVisible,
      setFullscreen,
      toggleFullscreen,
      selectFloor,
      getFloor: () => currentFloor,
      renderOfficePanels,
      renderFlowBoard,
      refreshFlowBoard,
      renderPipelineBanner,
      onCommsAck,
      onCommsStreamDelta,
      onCommsReply,
      updateCommsGateBadge,
      drawGraph,
      bind,
      getActiveDelivery: () => activeArtifactDelivery,
      setSnapshot: (s) => { lastOfficeSnapshot = s; },
    };
    window.JarvisHUD.Office = api;
    return api;
  }

  window.JarvisHUD.createOfficeModule = createOfficeModule;
})();
