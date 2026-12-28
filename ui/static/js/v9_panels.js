/**
 * J.A.R.V.I.S. v9.0 — Painéis Modulares:
 * 1) Olho de Deus v2 (3 Pilares Coloridos: Dallas/Texas EUA + Brasil + Mundo + Imigração/Vagas/Custo de Vida)
 * 2) Central "WORKSPACES & IA" (Antigravity, Claude, Maestri, OpenMausBot + Webview Local + Espelho ao Vivo)
 * 3) Área "CIBERSEGURANÇA // LAB WSL" (Blue Team Defesa Real + Red Team OWASP Educacional + Trava 127.0.0.1)
 */
(() => {
  "use strict";
  window.JarvisHUD = window.JarvisHUD || {};

  function safeUrl(u) {
    return /^https?:\/\//i.test(String(u || "").trim()) ? String(u).trim() : "";
  }

  function isLoopbackUrl(u) {
    try {
      const p = new URL(String(u || "").trim());
      if (p.protocol !== "http:" && p.protocol !== "https:") return false;
      return ["127.0.0.1", "localhost", "::1"].includes(p.hostname.toLowerCase());
    } catch (_) {
      return false;
    }
  }

  function createV9PanelsModule(deps) {
    const { $, apiJson, escapeHtml, showToast, sendCommand, loadStatus } = deps;
    let activePillarFilter = "all";
    let lastSnapshotRef = null;

    // ------------------------------------------------------------------
    // 1. OLHO DE DEUS v2 — 3 PILARES (DALLAS/TX + BRASIL + MUNDO)
    // ------------------------------------------------------------------
    function applyPillarFilter(filter) {
      activePillarFilter = filter || "all";
      document.querySelectorAll(".ge-pillar-filter").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.pillar === activePillarFilter);
      });
      document.querySelectorAll("[data-pillar-card]").forEach((card) => {
        const tag = card.dataset.pillarCard || "";
        const visible = activePillarFilter === "all" || tag.split(",").includes(activePillarFilter);
        card.classList.toggle("hidden", !visible);
      });
    }

    function renderGodsEyeV2(snap) {
      lastSnapshotRef = snap;
      const pillars = snap?.pillars || {};
      const dl = pillars.dallas_tx || snap?.layers?.dallas_focus || {};
      const br = pillars.brasil || {};
      const wd = pillars.world || {};

      // ---- PILAR 1: DALLAS, TEXAS (EUA) — SEM NÚMEROS INVENTADOS ----
      const dWeatherEl = $("ge-dallas-weather");
      if (dWeatherEl) {
        const dw = dl.weather;
        const col = dl.cost_of_living || null;
        const hasMonthly = col && col.estimated_monthly_single_usd != null;
        const hasRent = col && col.rent_1br_suburb_usd != null && col.rent_1br_center_usd != null;
        const brlTxt = col && col.estimated_monthly_single_brl != null && col.usd_brl_rate != null
          ? ` (~R$ ${Number(col.estimated_monthly_single_brl).toLocaleString("pt-BR")}/mês a R$ ${col.usd_brl_rate})`
          : "";
        const taxVal = col && col.state_income_tax ? "0%" : "Sem dados";
        const taxSub = col && col.state_income_tax ? "Sem State Income Tax (Ref. TX)" : "Camada Dallas/TX desativada";
        const salJr = col && col.tech_salary_junior_mid_usd ? `US$ ${escapeHtml(col.tech_salary_junior_mid_usd)}` : "Sem dados";
        const salSr = col && col.tech_salary_senior_auto_usd ? `Sênior/Auto: US$ ${escapeHtml(col.tech_salary_senior_auto_usd)}` : "Sem dados de referência";

        dWeatherEl.innerHTML = `
          <div class="dallas-hero-grid">
            <div class="dallas-stat-box cyan">
              <span class="dallas-lbl">CLIMA DALLAS, TX</span>
              <strong>${dw && dw.temperature_c != null ? `${Number(dw.temperature_c).toFixed(1)}°C` : "Sem dados"}</strong>
              <small>${escapeHtml(dw ? (dw.condition || "Atualizado") : (dl.weather_error || "Clima indisponível sem conexão"))}</small>
            </div>
            <div class="dallas-stat-box emerald">
              <span class="dallas-lbl">IMPOSTO ESTADUAL TX</span>
              <strong>${taxVal}</strong>
              <small>${escapeHtml(taxSub)}</small>
            </div>
            <div class="dallas-stat-box gold">
              <span class="dallas-lbl">CUSTO DE VIDA (REF. DFW)</span>
              <strong>${hasMonthly ? `US$ ${Number(col.estimated_monthly_single_usd).toLocaleString("en-US")}/mês` : "Sem dados"}</strong>
              <small>${hasRent ? `1BR: US$ ${col.rent_1br_suburb_usd}–${col.rent_1br_center_usd}${escapeHtml(brlTxt)}` : "Ative a camada Dallas/TX para ver a referência"}</small>
            </div>
            <div class="dallas-stat-box violet">
              <span class="dallas-lbl">FAIXA SALARIAL TECH (REF.)</span>
              <strong>${salJr}</strong>
              <small>${salSr}</small>
            </div>
          </div>
        `;
      }

      const dJobsEl = $("ge-dallas-jobs");
      if (dJobsEl) {
        const portals = (dl.job_portals || []).map((p) => {
          const href = safeUrl(p.url);
          return `<div class="ge-list-item v2-card violet">
            <div class="ge-list-item-head">
              <span class="urgency-badge info">${escapeHtml(p.role_focus || "TI")}</span>
              <span class="c-cyan">${escapeHtml(p.source || "")}</span>
            </div>
            <div>${href ? `<a class="v2-link" href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(p.title)} ↗</a>` : escapeHtml(p.title)}</div>
          </div>`;
        });
        const news = (dl.jobs_news || []).map((n) => {
          const href = safeUrl(n.link);
          return `<div class="ge-list-item v2-card cyan">
            <div class="ge-list-item-head">
              <span class="urgency-badge media">VAGAS DALLAS</span>
              <span>${escapeHtml(n.source || "")}</span>
            </div>
            <div>${href ? `<a class="v2-link" href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(n.title)}</a>` : escapeHtml(n.title)}</div>
          </div>`;
        });
        dJobsEl.innerHTML = [...portals, ...news].join("") || `<div class="hud-empty-state"><strong>Sem vagas carregadas</strong><span class="hud-empty-hint">Clique em Varredura Agora para consultar portais de TI em Dallas.</span></div>`;
      }

      const dImmEl = $("ge-dallas-immigration");
      if (dImmEl) {
        const official = (dl.immigration_official_portals || []).map((p) => {
          const href = safeUrl(p.url);
          const uCls = (p.urgency || "MEDIA").toLowerCase();
          return `<div class="ge-list-item v2-card gold">
            <div class="ge-list-item-head">
              <span class="urgency-badge ${uCls}">${escapeHtml(p.urgency || "OFICIAL")}</span>
              <span class="c-gold">${escapeHtml(p.source || "")}</span>
            </div>
            <div>${href ? `<a class="v2-link" href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(p.title)} ↗</a>` : escapeHtml(p.title)}</div>
          </div>`;
        });
        const updates = (dl.immigration_updates || []).map((u) => {
          const href = safeUrl(u.link);
          return `<div class="ge-list-item v2-card danger">
            <div class="ge-list-item-head">
              <span class="urgency-badge alta">${escapeHtml(u.urgency || "ATUALIZAÇÃO")}</span>
              <span>${escapeHtml(u.source || "")}</span>
            </div>
            <div>${href ? `<a class="v2-link" href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(u.title)}</a>` : escapeHtml(u.title)}</div>
          </div>`;
        });
        dImmEl.innerHTML = [...official, ...updates].join("") || `<div class="hud-empty-state"><strong>Sem atualizações de imigração</strong><span class="hud-empty-hint">Fontes oficiais USCIS aparecerão após a varredura.</span></div>`;
      }

      const dNewsEl = $("ge-dallas-news");
      if (dNewsEl) {
        const items = dl.local_news || [];
        dNewsEl.innerHTML = items.length
          ? items.map((n) => {
              const href = safeUrl(n.link);
              return `<div class="ge-list-item v2-card emerald">
                <div class="ge-list-item-head"><span class="urgency-badge info">DALLAS / TX</span><span>${escapeHtml(n.source || "")}</span></div>
                <div>${href ? `<a class="v2-link" href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(n.title)}</a>` : escapeHtml(n.title)}</div>
              </div>`;
            }).join("")
          : `<div class="hud-empty-state"><strong>Sem notícias locais de Dallas</strong><span class="hud-empty-hint">Clique em Varredura Agora para atualizar.</span></div>`;
      }

      // ---- PILAR 2: BRASIL & PILAR 3: MUNDO (Resumo Colorido) ----
      const brBox = $("ge-pillar-brasil-list");
      if (brBox) {
        const brHeads = br.headlines || [];
        brBox.innerHTML = brHeads.length
          ? brHeads.map((h) => {
              const href = safeUrl(h.link);
              return `<div class="ge-list-item v2-card emerald">
                <div class="ge-list-item-head"><span class="urgency-badge media">🇧🇷 ${escapeHtml(h.topic || "Brasil")}</span><span>${escapeHtml(h.source || "")}</span></div>
                <div>${href ? `<a class="v2-link" href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(h.title)}</a>` : escapeHtml(h.title)}</div>
              </div>`;
            }).join("")
          : `<div class="hud-empty-state"><strong>Sem manchetes do Brasil</strong><span class="hud-empty-hint">Sem notícias retornadas nesta varredura.</span></div>`;
      }

      const wdBox = $("ge-pillar-world-list");
      if (wdBox) {
        const wdHeads = wd.headlines || [];
        wdBox.innerHTML = wdHeads.length
          ? wdHeads.map((h) => {
              const href = safeUrl(h.link);
              return `<div class="ge-list-item v2-card magenta">
                <div class="ge-list-item-head"><span class="urgency-badge alta">🌍 ${escapeHtml(h.topic || "Mundo")}</span><span>${escapeHtml(h.source || "")}</span></div>
                <div>${href ? `<a class="v2-link" href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(h.title)}</a>` : escapeHtml(h.title)}</div>
              </div>`;
            }).join("")
          : `<div class="hud-empty-state"><strong>Sem manchetes globais</strong><span class="hud-empty-hint">Sem notícias retornadas nesta varredura.</span></div>`;
      }
    }

    // ------------------------------------------------------------------
    // 2. CENTRAL "WORKSPACES & IA" (ANTIGRAVITY, CLAUDE, MAESTRI, MAUSBOT)
    // ------------------------------------------------------------------
    async function refreshWorkspaces() {
      try {
        const data = await apiJson("/api/workspaces/status");
        const m = data.maestri || {};
        const mb = data.mausbot || {};

        const cardsEl = $("ws-tools-grid");
        if (cardsEl) {
          const tools = [
            {
              id: "antigravity",
              name: "Antigravity IDE",
              icon: "🚀",
              accent: "cyan",
              ok: Boolean(m.antigravity_installed),
              status: m.antigravity_installed ? "INSTALADO" : "STANDBY",
              detail: m.antigravity_path || "Pronto para delegar via briefing técnico em data/briefings/.",
            },
            {
              id: "claude",
              name: "Claude Code CLI",
              icon: "🤖",
              accent: "violet",
              ok: Boolean(m.claude_cli_available),
              status: m.claude_cli_available ? "CLI DETECTADO" : "STANDBY",
              detail: m.claude_cli_path || "Configure CLAUDE_CLI_PATH no .env ou instale `claude` no PATH.",
            },
            {
              id: "maestri",
              name: "Maestri Canvas",
              icon: "🎼",
              accent: "gold",
              ok: Boolean(m.canvas_connected || m.app_installed),
              status: m.canvas_connected ? "CONECTADO" : (m.app_installed ? "INSTALADO" : "STANDBY"),
              detail: `Papéis exportados: ${(m.exported_roles || []).length} • Espelho .maestri/office_mirror.json ativo.`,
            },
            {
              id: "mausbot",
              name: "OpenMausBot (Automação)",
              icon: "🖱",
              accent: "emerald",
              ok: Boolean(mb.enabled && (mb.harness_reachable || mb.app_installed)),
              status: mb.enabled ? (mb.harness_reachable ? "HARNESS ONLINE" : "ATIVADO") : "DESATIVADO",
              detail: `${mb.api_url || "http://127.0.0.1:43110"} • Approval Broker 2 etapas: ${mb.require_confirmation ? "ON" : "OFF"}.`,
            },
          ];
          cardsEl.innerHTML = tools.map((t) => `
            <div class="ws-tool-card ${t.accent}">
              <div class="ws-tool-top">
                <div class="ws-tool-icon-lg ${t.accent}" aria-hidden="true">${t.icon}</div>
                <div class="ws-tool-meta">
                  <div class="ws-tool-head">
                    <strong>${escapeHtml(t.name)}</strong>
                    <span class="micro-badge ${t.ok ? "online" : ""}">${escapeHtml(t.status)}</span>
                  </div>
                  <div class="ws-tool-detail">${escapeHtml(t.detail)}</div>
                </div>
              </div>
              <div class="btn-row">
                ${t.id === "mausbot"
                  ? `<button type="button" class="hud-btn ${mb.enabled ? "danger" : "primary"} tiny-btn ws-mausbot-toggle">${mb.enabled ? "Desativar" : "Ativar"} MausBot</button>`
                  : `<button type="button" class="hud-btn primary tiny-btn ws-quick-open" data-ws-target="${t.id}">Abrir / Delegar</button>`
                }
              </div>
            </div>
          `).join("");

          cardsEl.querySelectorAll(".ws-quick-open").forEach((btn) => {
            btn.addEventListener("click", () => {
              const target = btn.dataset.wsTarget || "antigravity";
              if ($("ws-delegate-target")) $("ws-delegate-target").value = target;
              $("ws-delegate-prompt")?.focus();
              showToast(`Destinatário selecionado: ${target.toUpperCase()}`, 2200);
            });
          });
          cardsEl.querySelector(".ws-mausbot-toggle")?.addEventListener("click", async () => {
            const res = await apiJson("/api/mausbot/toggle", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ enabled: !mb.enabled }),
            });
            showToast(res.message || "OpenMausBot atualizado.", 3500);
            refreshWorkspaces();
            loadStatus?.();
          });
        }

        const feedEl = $("ws-live-mirror");
        if (feedEl) {
          const rows = [];
          (data.tasks || []).forEach((tk) => {
            const st = String(tk.status || "running").toLowerCase();
            const dotCls = st.includes("fail") || st.includes("err") ? "err" : (st.includes("done") || st.includes("comp") ? "ok" : "run");
            const when = tk.created_at ? String(tk.created_at).replace("T", " ").slice(0, 19) : "Sessão atual";
            rows.push(`<div class="ws-timeline-item">
              <span class="ws-tl-dot ${dotCls}" aria-hidden="true"></span>
              <div class="ws-tl-card">
                <div class="ws-tl-head">
                  <strong>${escapeHtml(tk.title || "Tarefa delegada")}</strong>
                  <span class="micro-badge ${dotCls === "ok" ? "online" : ""}">${escapeHtml(st.toUpperCase())}</span>
                </div>
                <div class="ws-tl-time">${escapeHtml(when)}</div>
                <div class="ws-tl-desc">${escapeHtml(tk.summary || tk.error || "Em andamento...")}</div>
              </div>
            </div>`);
          });
          (data.briefings || []).forEach((bf) => {
            rows.push(`<div class="ws-timeline-item">
              <span class="ws-tl-dot briefing" aria-hidden="true"></span>
              <div class="ws-tl-card">
                <div class="ws-tl-head">
                  <strong>📄 Briefing: ${escapeHtml(bf.name)}</strong>
                  <span class="micro-badge">ESPELHO</span>
                </div>
                <div class="ws-tl-desc">${escapeHtml((bf.preview || "").replace(/\s+/g, " ").slice(0, 160))}</div>
              </div>
            </div>`);
          });
          feedEl.innerHTML = rows.length
            ? `<div class="ws-timeline">${rows.join("")}</div>`
            : `<div class="hud-empty-state"><strong>Nenhuma delegação na linha do tempo</strong><span class="hud-empty-hint">Escolha Antigravity, Claude, Maestri ou OpenMausBot à esquerda e despache uma tarefa.</span></div>`;
        }
      } catch (err) {
        showToast(`Erro ao carregar Workspaces: ${err.message}`, 3500, "err");
      }
    }

    // ------------------------------------------------------------------
    // 3. CIBERSEGURANÇA // LAB WSL (ANEL DE SAÚDE + VARREDURA + COMO CORRIGIR)
    // ------------------------------------------------------------------
    function buildCyberFixHint(check) {
      const item = String(check.item || "").toLowerCase();
      const detail = String(check.detail || "").toLowerCase();
      if (check.fix) return check.fix;
      if (detail.includes("0.0.0.0") || item.includes("container")) {
        return "Restrinja o mapeamento de portas no docker-compose.yml ou docker run para loopback local: troque `-p 8080:8080` por `-p 127.0.0.1:8080:8080` e reinicie o container.";
      }
      if (item.includes("wsl")) {
        return "Instale ou ative o WSL2 no PowerShell como Administrador com `wsl --install` e reinicie o Windows.";
      }
      if (item.includes("docker")) {
        return "Abra o Docker Desktop (ou serviço dockerd no WSL) antes de executar laboratórios isolados em containers.";
      }
      if (item.includes("sha-256") || item.includes("auditoria") || item.includes("trilha")) {
        return "Execute uma nova auditoria e verifique se o arquivo de log local não foi editado manualmente fora do JARVIS.";
      }
      return "Revise a configuração local deste item e restrinja serviços de desenvolvimento exclusivamente a `127.0.0.1` / `localhost`.";
    }

    function updateCyberHealthRing(checklist) {
      const list = Array.isArray(checklist) ? checklist : [];
      const arc = $("cyber-health-arc");
      const scoreEl = $("cyber-health-score");
      const summaryEl = $("cyber-health-summary");
      const ringWrap = $("cyber-score-card");
      if (!list.length) {
        if (scoreEl) scoreEl.textContent = "--";
        if (summaryEl) summaryEl.textContent = "Sem itens auditados";
        return;
      }
      let okCount = 0;
      let warnCount = 0;
      let failCount = 0;
      let pts = 0;
      list.forEach((c) => {
        const st = String(c.status || "").toUpperCase();
        if (st === "OK") { okCount++; pts += 100; }
        else if (st === "WARN") { warnCount++; pts += 55; }
        else { failCount++; }
      });
      const score = Math.round(pts / list.length);
      const circ = 276.46;
      if (arc) {
        arc.style.strokeDashoffset = String(circ * (1 - score / 100));
        arc.style.stroke = score >= 85 ? "#34F5A0" : (score >= 60 ? "#FFB547" : "#FF4D6D");
      }
      if (ringWrap) {
        ringWrap.dataset.health = score >= 85 ? "good" : (score >= 60 ? "warn" : "bad");
      }
      if (scoreEl) {
        const reduced = window.JarvisRAF?.isReducedMotion?.() || document.body?.dataset?.perf === "eco";
        if (reduced || !window.JarvisRAF) {
          scoreEl.textContent = `${score}`;
        } else {
          const from = parseInt(scoreEl.textContent || "0", 10) || 0;
          const start = performance.now();
          const dur = 480;
          window.JarvisRAF.register(
            "cyber-score-count",
            (now) => {
              const p = Math.min(1, (now - start) / dur);
              const cur = Math.round(from + (score - from) * (1 - Math.pow(1 - p, 3)));
              scoreEl.textContent = String(cur);
              if (p >= 1) window.JarvisRAF.unregister("cyber-score-count");
            },
            { scope: "cyber-lab", minIntervalMs: 16 }
          );
        }
      }
      if (summaryEl) {
        summaryEl.textContent = `${okCount} OK • ${warnCount} aviso(s) • ${failCount} crítico(s)`;
      }
    }

    function setCyberScanning(active) {
      $("cyber-scan-bar")?.classList.toggle("scanning", Boolean(active));
      const btn = $("cyber-refresh-btn");
      if (btn) {
        btn.disabled = Boolean(active);
        btn.textContent = active ? "Varrendo..." : "↻ Auditar Ambiente";
      }
    }

    async function refreshCyberLab() {
      setCyberScanning(true);
      try {
        const data = await apiJson("/api/cyber/status");
        const env = data.environment || {};
        const statusEl = $("cyber-env-strip");
        if (statusEl) {
          statusEl.innerHTML = `
            <span class="runtime-pill ${env.wsl_installed ? "" : "off"}">WSL: ${escapeHtml((env.wsl_distros || []).join(", ") || (env.wsl_installed ? "Instalado" : "Ausente"))}</span>
            <span class="runtime-pill ${env.docker_running ? "" : "off"}">Docker: ${env.docker_running ? `${(env.containers || []).length} container(s)` : (env.docker_installed ? "Parado" : "Ausente")}</span>
            <span class="runtime-pill">🛡 Trava Ativa: 127.0.0.1 / localhost APENAS</span>
          `;
        }

        const checklist = data.hardening?.checklist || [];
        updateCyberHealthRing(checklist);

        const hardEl = $("cyber-hardening-list");
        if (hardEl) {
          hardEl.innerHTML = checklist.length
            ? checklist.map((c) => {
                const st = c.status === "OK" ? "OK" : (c.status === "WARN" ? "WARN" : "FAIL");
                const fixHtml = st !== "OK"
                  ? `<details class="cyber-fix-box"><summary>💡 Como corrigir</summary><div class="cyber-fix-body">${escapeHtml(buildCyberFixHint(c))}</div></details>`
                  : "";
                return `
                  <div class="doctor-row ${st}">
                    <div class="doctor-row-head"><span>${escapeHtml(c.item)}</span><span class="doctor-status-tag ${st}">${escapeHtml(st)}</span></div>
                    <div>${escapeHtml(c.detail)}</div>
                    ${fixHtml}
                  </div>
                `;
              }).join("")
            : `<div class="hud-empty-state"><strong>Checklist ainda não executado</strong><span class="hud-empty-hint">Clique em Auditar Ambiente para calcular a nota de saúde.</span></div>`;
        }

        const topicsEl = $("cyber-owasp-pills");
        if (topicsEl && Array.isArray(data.owasp_topics)) {
          topicsEl.innerHTML = data.owasp_topics.map((t) =>
            `<button type="button" class="chip-btn cyber-owasp-btn" data-owasp-topic="${escapeHtml(t.key)}">${escapeHtml(t.id)} • ${escapeHtml(t.title.split("(")[0].trim())}</button>`
          ).join("");
          topicsEl.querySelectorAll(".cyber-owasp-btn").forEach((btn) => {
            btn.addEventListener("click", () => loadRedTeamLesson(btn.dataset.owaspTopic));
          });
        }
      } catch (err) {
        showToast(`Erro ao carregar Lab WSL: ${err.message}`, 3500, "err");
      } finally {
        setTimeout(() => setCyberScanning(false), 650);
      }
    }

    async function loadRedTeamLesson(topic) {
      const target = ($("cyber-red-target")?.value || "").trim();
      const box = $("cyber-red-output");
      if (box) box.innerHTML = `<div class="agenda-empty">Compilando módulo OWASP (${escapeHtml(topic)})...</div>`;
      const res = await apiJson("/api/cyber/red/lesson", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ topic, target }),
      });
      if (!box) return;
      if (!res.ok) {
        box.innerHTML = `<div class="ge-alert-item" style="border-left-color:#ff4d6d;">🚫 ${escapeHtml(res.message || "Bloqueado pela trava de segurança.")}</div>`;
        showToast(res.message || "Alvo externo bloqueado!", 4500);
        return;
      }
      const l = res.lesson || {};
      const postureHtml = res.local_target_posture
        ? `<div class="info-callout" style="margin-top:8px;"><strong>Auditoria Local (${escapeHtml(res.local_target_posture.target || "")}):</strong> ${escapeHtml(res.local_target_posture.message || "")}</div>`
        : "";
      box.innerHTML = `
        <div class="cyber-lesson-card">
          <div class="cyber-lesson-head">
            <span class="urgency-badge alta">${escapeHtml(l.id || "OWASP")}</span>
            <strong>${escapeHtml(l.title || "")}</strong>
          </div>
          <p><strong>Como funciona (conceitual):</strong> ${escapeHtml(l.how_it_happens || "")}</p>
          <div class="cyber-code-bad"><strong>⚠ Padrão Vulnerável:</strong> <code>${escapeHtml(l.vulnerable_pattern || "")}</code></div>
          <div class="cyber-code-good"><strong>✓ Como se Defender:</strong> ${escapeHtml(l.secure_pattern || "")}</div>
          <p><strong>🛡 Detecção Blue Team:</strong> ${escapeHtml(l.blue_team_detection || "")}</p>
          ${postureHtml}
          <div class="cyber-safety-foot">${escapeHtml(res.safety_note || "")}</div>
        </div>
      `;
    }

    function bind() {
      // Filtros rápidos Olho de Deus v2
      document.querySelectorAll(".ge-pillar-filter").forEach((btn) => {
        btn.addEventListener("click", () => applyPillarFilter(btn.dataset.pillar));
      });

      // Workspaces & IA: delegação direta
      $("ws-delegate-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const target = $("ws-delegate-target")?.value || "antigravity";
        const module_hint = ($("ws-delegate-module")?.value || "").trim();
        const prompt = ($("ws-delegate-prompt")?.value || "").trim();
        if (!prompt) return;
        const outBox = $("ws-delegate-output");
        if (target === "mausbot") {
          const res = await apiJson("/api/mausbot/dispatch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ goal: prompt, agent: module_hint || "default" }),
          });
          if (outBox) { outBox.classList.remove("hidden"); outBox.textContent = res.message || JSON.stringify(res, null, 2); }
          showToast(res.message || "OpenMausBot acionado.", 4500);
          loadStatus?.();
        } else {
          const res = await apiJson("/api/workspaces/delegate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target, module_hint, prompt }),
          });
          if (outBox) { outBox.classList.remove("hidden"); outBox.textContent = res.message || JSON.stringify(res, null, 2); }
          showToast(res.message || `Delegado para ${target}!`, 4500);
        }
        refreshWorkspaces();
      });

      $("ws-refresh-btn")?.addEventListener("click", refreshWorkspaces);

      // Webview / Iframe local seguro (somente 127.0.0.1 / localhost)
      $("ws-embed-form")?.addEventListener("submit", (e) => {
        e.preventDefault();
        const url = ($("ws-embed-url")?.value || "").trim();
        const frame = $("ws-local-iframe");
        if (!isLoopbackUrl(url)) {
          showToast("Segurança Fortress: o painel embutido aceita apenas URLs locais (http://127.0.0.1:... ou http://localhost:...).", 4800);
          return;
        }
        if (frame) {
          frame.src = url;
          frame.classList.remove("hidden");
          $("ws-embed-placeholder")?.classList.add("hidden");
          showToast(`Painel local embutido conectado a ${url}`, 3000);
        }
      });

      // Cyber Lab WSL — Blue Team
      $("cyber-refresh-btn")?.addEventListener("click", refreshCyberLab);
      $("cyber-blue-ports-btn")?.addEventListener("click", async () => {
        const res = await apiJson("/api/cyber/blue/ports", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
        const box = $("cyber-blue-output");
        if (box) {
          const lines = (res.ports || []).map((p) => `${p.risk.padEnd(7)} ${p.address}:${p.port} (${p.process}) [${p.scope}]`);
          box.classList.remove("hidden");
          box.textContent = `Portas em escuta: ${res.total_listening} | Fora de loopback: ${res.exposed_non_loopback}\n${res.recommendation}\n\n` + lines.join("\n");
        }
        showToast("Auditoria Blue Team de portas concluída!");
      });
      $("cyber-blue-hardening-btn")?.addEventListener("click", async () => {
        await refreshCyberLab();
        showToast("Auditoria Blue Team de logs SHA-256 & hardening atualizada!");
      });
      $("cyber-blue-headers-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const target = ($("cyber-headers-input")?.value || "").trim();
        const res = await apiJson("/api/cyber/blue/headers", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ target }),
        });
        const box = $("cyber-blue-output");
        if (box) {
          box.classList.remove("hidden");
          if (!res.ok) {
            box.textContent = `🚫 ${res.message || "Falha na auditoria."}`;
          } else {
            const lines = (res.checks || []).map((c) => `[${c.present ? "OK" : "FALTA"}] ${c.header}: ${c.value || c.purpose}`);
            box.textContent = `${res.message}\n\n` + lines.join("\n");
          }
        }
        showToast(res.message || "Auditoria de headers concluída.", 4200);
      });
      $("cyber-blue-static-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const file = ($("cyber-static-file")?.value || "ui/server.py").trim();
        const res = await apiJson("/api/cyber/blue/static", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ file }),
        });
        const box = $("cyber-blue-output");
        if (box) {
          box.classList.remove("hidden");
          const lines = (res.findings || []).map((f) => `L${f.line} [${f.severity}] ${f.rule}: ${f.detail}`);
          box.textContent = `${res.message || ""}\n\n` + (lines.join("\n") || "Nenhum alerta encontrado.");
        }
      });

      // Cyber Lab WSL — Red Team OWASP
      $("cyber-red-form")?.addEventListener("submit", (e) => {
        e.preventDefault();
        loadRedTeamLesson($("cyber-red-topic")?.value || "injection");
      });
    }

    return {
      bind,
      renderGodsEyeV2,
      applyPillarFilter,
      refreshWorkspaces,
      refreshCyberLab,
      loadRedTeamLesson,
      getLastSnapshot: () => lastSnapshotRef,
    };
  }

  window.JarvisHUD.createV9PanelsModule = createV9PanelsModule;
})();
