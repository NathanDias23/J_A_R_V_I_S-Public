/**
 * J.A.R.V.I.S. — Paleta de Comandos (Ctrl+K)
 * - Navegação instantânea por todas as abas, painéis sob demanda, 6 andares do HQ, modos gráficos,
 *   sons da interface, diagnóstico Doctor, modo demonstração e envio de comando livre ao JARVIS.
 * - 100% acessível por teclado (Ctrl+K, Setas ↑/↓, Enter, Esc).
 */
(() => {
  "use strict";
  window.JarvisHUD = window.JarvisHUD || {};

  function createCommandPalette(deps) {
    const {
      $,
      escapeHtml,
      switchView,
      openDrawer,
      closeDrawer,
      sendCommand,
      selectFloor,
      runDoctor,
      refreshGodsEye,
      triggerVoice,
      openBriefing,
      setPerfMode,
      showToast,
    } = deps;

    let isOpen = false;
    let selectedIdx = 0;
    let filteredItems = [];

    function buildCatalog() {
      const soundsOn = Boolean(window.JarvisSounds?.isEnabled?.());
      const demoOn = Boolean(window.JarvisState?.isDemoActive?.());
      return [
        // Abas
        { group: "Abas", icon: "◎", title: "Ir para Núcleo 3D", hint: "Palco principal", keys: "nucleo core inicio", run: () => switchView("core") },
        { group: "Abas", icon: "🌐", title: "Ir para Olho de Deus", hint: "Globo Natural Earth, clima e mercado", keys: "olho deus globo mapa dallas", run: () => switchView("gods-eye") },
        { group: "Abas", icon: "🏢", title: "Ir para HQ 6 Andares", hint: "29 agentes e elevador", keys: "hq agentes escritorio andares", run: () => switchView("agents") },
        { group: "Abas", icon: "🧩", title: "Ir para Workspaces & IA", hint: "Antigravity, Claude, Maestri", keys: "workspaces ia ferramentas delegar", run: () => switchView("workspaces") },
        { group: "Abas", icon: "🛡", title: "Ir para Cibersegurança // WSL", hint: "Saúde Blue Team e OWASP", keys: "cyber seguranca wsl docker hardening", run: () => switchView("cyber-lab") },
        { group: "Abas", icon: "🔌", title: "Ir para Conexões", hint: "APIs, chaves e testes", keys: "conexoes apis chaves provedores", run: () => switchView("connections") },
        { group: "Abas", icon: "🩺", title: "Ir para Poliglota & Doctor", hint: "Diagnóstico e 11 linguagens", keys: "doctor diagnostico poliglota", run: () => switchView("polyglot") },
        // Painéis sob demanda
        { group: "Painéis", icon: "💬", title: "Abrir painel Conversa", hint: "Histórico e streaming", keys: "conversa chat historico", run: () => openDrawer("chat") },
        { group: "Painéis", icon: "📅", title: "Abrir painel Hoje & PC", hint: "Agenda, CPU, RAM e 2º Cérebro", keys: "hoje agenda sistema cpu ram", run: () => openDrawer("hoje") },
        { group: "Painéis", icon: "🌍", title: "Abrir painel Mundo", hint: "Clima, dólar, Ibovespa e ISS", keys: "mundo clima mercado iss", run: () => openDrawer("mundo") },
        { group: "Painéis", icon: "✕", title: "Fechar painéis (foco no Núcleo)", hint: "Limpar palco", keys: "fechar painel limpar foco", run: () => { switchView("core"); closeDrawer(); } },
        // Ações rápidas
        { group: "Ações", icon: "🎤", title: "Falar com o J.A.R.V.I.S.", hint: "Escuta mãos-livres", keys: "falar voz microfone ouvir", run: () => triggerVoice?.() },
        { group: "Ações", icon: "☀", title: "Abrir Briefing Proativo", hint: "Resumo do dia", keys: "briefing bom dia resumo", run: () => openBriefing?.() },
        { group: "Ações", icon: "🩺", title: "Executar JARVIS Doctor", hint: "Checklist item por item", keys: "rodar doctor auditar diagnostico", run: () => { switchView("polyglot"); runDoctor?.(); } },
        { group: "Ações", icon: "↻", title: "Atualizar varredura Olho de Deus", hint: "Clima, mercado e eventos", keys: "varredura atualizar olho deus", run: () => { switchView("gods-eye"); refreshGodsEye?.(); } },
        // Elevador HQ 1F..6F
        { group: "Elevador HQ", icon: "1F", title: "HQ → 1F Comando, Triagem & Rotina", hint: "Andar Ciano", keys: "1f comando maestro triagem", run: () => { switchView("agents"); selectFloor?.(1); } },
        { group: "Elevador HQ", icon: "2F", title: "HQ → 2F Engenharia, RPA & Poliglota", hint: "Andar Índigo", keys: "2f engenharia python qa docker", run: () => { switchView("agents"); selectFloor?.(2); } },
        { group: "Elevador HQ", icon: "3F", title: "HQ → 3F Negócios & Afiliados", hint: "Andar Âmbar", keys: "3f negocios afiliados shopee", run: () => { switchView("agents"); selectFloor?.(3); } },
        { group: "Elevador HQ", icon: "4F", title: "HQ → 4F Lab Cibersegurança (WSL)", hint: "Andar Carmesim", keys: "4f cyber blue red wsl", run: () => { switchView("agents"); selectFloor?.(4); } },
        { group: "Elevador HQ", icon: "5F", title: "HQ → 5F Expansão Dallas/TX & ADS", hint: "Andar Azul", keys: "5f dallas ads ingles carreira", run: () => { switchView("agents"); selectFloor?.(5); } },
        { group: "Elevador HQ", icon: "6F", title: "HQ → 6F Biblioteca, Teologia & Música", hint: "Andar Violeta", keys: "6f biblioteca biblia musica obsidian", run: () => { switchView("agents"); selectFloor?.(6); } },
        // Preferências & Modos
        { group: "Sistema", icon: soundsOn ? "🔊" : "🔇", title: soundsOn ? "Desativar Sons de Interface" : "Ativar Sons de Interface", hint: "Mudo ao ouvir microfone", keys: "sons audio mute som interface", run: () => { const on = window.JarvisSounds?.toggle?.(); showToast?.(on ? "Sons de interface ativados." : "Sons de interface desativados."); } },
        { group: "Sistema", icon: "⚡", title: "Desempenho: Modo Econômico", hint: "Sem blur, ideal para RAM alta", keys: "economico eco desempenho ram", run: () => setPerfMode?.("eco") },
        { group: "Sistema", icon: "⚡", title: "Desempenho: Modo Equilibrado", hint: "Padrão recomendado (45–60 fps)", keys: "equilibrado padrao desempenho", run: () => setPerfMode?.("equilibrado") },
        { group: "Sistema", icon: "⚡", title: "Desempenho: Modo Máximo", hint: "Máxima nitidez e partículas", keys: "maximo ultra qualidade", run: () => setPerfMode?.("maximo") },
        { group: "Sistema", icon: "✨", title: demoOn ? "Sair do Modo Demonstração de Estados" : "Abrir Modo Demonstração (?demo=estados)", hint: "Testar todos os 6 estados vivos", keys: "demo estados testar nucleo", run: () => { switchView("core"); if (demoOn) window.JarvisState?.stopDemo?.(); else window.JarvisState?.startDemo?.({ autoCycle: true }); } },
      ];
    }

    function renderList(query = "") {
      const listEl = $("cmd-palette-list");
      if (!listEl) return;
      const q = String(query || "").trim().toLowerCase();
      const catalog = buildCatalog();

      filteredItems = q
        ? catalog.filter((item) =>
            `${item.group} ${item.title} ${item.hint} ${item.keys}`.toLowerCase().includes(q)
          )
        : catalog;

      if (q) {
        filteredItems.push({
          group: "Enviar ao J.A.R.V.I.S.",
          icon: "➤",
          title: `Executar comando: "${query.trim()}"`,
          hint: "Enviar texto ao núcleo",
          run: () => sendCommand?.(query.trim()),
        });
      }

      selectedIdx = Math.max(0, Math.min(selectedIdx, Math.max(0, filteredItems.length - 1)));

      if (!filteredItems.length) {
        listEl.innerHTML = `<div class="hud-empty-state"><strong>Nenhum atalho encontrado</strong><span class="hud-empty-hint">Pressione Enter para enviar o comando direto ao J.A.R.V.I.S.</span></div>`;
        return;
      }

      let lastGroup = "";
      listEl.innerHTML = filteredItems
        .map((item, idx) => {
          const groupHdr = item.group !== lastGroup
            ? `<div class="cmd-pal-group">${escapeHtml(item.group)}</div>`
            : "";
          lastGroup = item.group;
          return `${groupHdr}<button type="button" class="cmd-pal-item ${idx === selectedIdx ? "active" : ""}" data-pal-idx="${idx}">
            <span class="cmd-pal-ico">${escapeHtml(item.icon)}</span>
            <span class="cmd-pal-main">
              <strong>${escapeHtml(item.title)}</strong>
              <small>${escapeHtml(item.hint)}</small>
            </span>
          </button>`;
        })
        .join("");

      listEl.querySelectorAll("[data-pal-idx]").forEach((btn) => {
        btn.addEventListener("mouseenter", () => {
          selectedIdx = Number(btn.dataset.palIdx);
          highlightActive();
        });
        btn.addEventListener("click", () => executeIndex(Number(btn.dataset.palIdx)));
      });
    }

    function highlightActive() {
      const listEl = $("cmd-palette-list");
      if (!listEl) return;
      listEl.querySelectorAll("[data-pal-idx]").forEach((btn) => {
        const active = Number(btn.dataset.palIdx) === selectedIdx;
        btn.classList.toggle("active", active);
        if (active) btn.scrollIntoView({ block: "nearest" });
      });
    }

    function executeIndex(idx) {
      const item = filteredItems[idx];
      close();
      if (item && typeof item.run === "function") {
        item.run();
      }
    }

    function open() {
      const modal = $("cmd-palette-modal");
      const inp = $("cmd-palette-input");
      if (!modal || !inp) return;
      isOpen = true;
      selectedIdx = 0;
      modal.classList.remove("hidden");
      inp.value = "";
      renderList("");
      window.JarvisSounds?.play?.("palette");
      setTimeout(() => inp.focus(), 0);
    }

    function close() {
      const modal = $("cmd-palette-modal");
      if (!modal) return;
      isOpen = false;
      modal.classList.add("hidden");
    }

    function toggle() {
      if (isOpen) close();
      else open();
    }

    function bind() {
      const modal = $("cmd-palette-modal");
      const inp = $("cmd-palette-input");
      if (!modal || !inp) return;

      $("cmd-palette-close")?.addEventListener("click", close);
      modal.addEventListener("click", (e) => {
        if (e.target === modal) close();
      });

      inp.addEventListener("input", () => {
        selectedIdx = 0;
        renderList(inp.value);
      });

      inp.addEventListener("keydown", (e) => {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          if (filteredItems.length) {
            selectedIdx = (selectedIdx + 1) % filteredItems.length;
            highlightActive();
          }
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          if (filteredItems.length) {
            selectedIdx = (selectedIdx - 1 + filteredItems.length) % filteredItems.length;
            highlightActive();
          }
        } else if (e.key === "Enter") {
          e.preventDefault();
          executeIndex(selectedIdx);
        } else if (e.key === "Escape") {
          e.preventDefault();
          close();
        }
      });

      // Atalho global Ctrl+K / Cmd+K
      window.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && String(e.key).toLowerCase() === "k") {
          e.preventDefault();
          toggle();
        }
      });

      // Clique no lembrete "Ctrl+K comandos" também abre a paleta
      document.querySelector(".core-3d-hint")?.addEventListener("click", open);
    }

    return { open, close, toggle, bind, isOpen: () => isOpen };
  }

  window.JarvisHUD.createCommandPalette = createCommandPalette;
})();
