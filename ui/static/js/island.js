/**
 * J.A.R.V.I.S. v7.0 — Módulo Ilha Dinâmica, Central de Lembretes, Alertas Proativos & Pin Always-on-Top
 */
(() => {
  "use strict";
  window.JarvisHUD = window.JarvisHUD || {};

  let pinnedTop = false;

  function createIslandModule(deps) {
    const { $, apiJson, escapeHtml, showToast, sendCommand, openArtifactModal, setHudMode, switchView } = deps;

    function setIslandTab(tabName) {
      const valid = ["reminders", "confirm", "business"];
      const target = valid.includes(tabName) ? tabName : "reminders";
      document.querySelectorAll(".island-tab").forEach((b) => {
        b.classList.toggle("active", b.dataset.islandTab === target);
      });
      valid.forEach((t) => {
        const pane = $(`island-pane-${t}`);
        if (pane) pane.classList.toggle("hidden", t !== target);
      });
    }

    function openIslandDrawer(tabName = null) {
      $("island-drawer")?.classList.remove("hidden");
      if ($("island-expand-btn")) $("island-expand-btn").textContent = "▴";
      if (tabName) setIslandTab(tabName);
    }

    function closeIslandDrawer() {
      if (document.body.dataset.mode === "island") return;
      $("island-drawer")?.classList.add("hidden");
      if ($("island-expand-btn")) $("island-expand-btn").textContent = "▾";
    }

    function renderRemindersList(reminders) {
      const list = $("island-reminders-list");
      const badge = $("island-rem-count");
      const items = Array.isArray(reminders) ? reminders : [];
      if (badge) badge.textContent = String(items.length);
      if (!list) return;
      if (!items.length) {
        list.innerHTML = `<div class="hud-empty-state"><strong>Nenhum lembrete pendente</strong><span class="hud-empty-hint">Crie abaixo ou diga "me lembra amanhã 13:00...".</span></div>`;
        return;
      }
      list.innerHTML = items.map((r) => {
        const dueIso = r.due_at ? ` • ⏰ ${escapeHtml(String(r.due_at).slice(5, 16).replace("T", " "))}` : "";
        return `
          <div class="island-rem-row">
            <div><span class="island-rem-due">[${escapeHtml(r.due_label)}]${dueIso}</span>${escapeHtml(r.title)}</div>
            <div style="display:flex;gap:4px;">
              <button class="island-icon-btn" data-complete-rem="${escapeHtml(r.id)}" title="Concluir">✓</button>
              <button class="island-icon-btn" data-delete-rem="${escapeHtml(r.id)}" title="Remover">✕</button>
            </div>
          </div>
        `;
      }).join("");

      list.querySelectorAll("[data-complete-rem]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const res = await apiJson("/api/reminders/complete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: btn.dataset.completeRem }),
          });
          if (res.reminders) renderRemindersList(res.reminders);
          showToast("Lembrete concluído!");
        });
      });
      list.querySelectorAll("[data-delete-rem]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await apiJson(`/api/reminders/${encodeURIComponent(btn.dataset.deleteRem)}`, { method: "DELETE" });
          const fresh = await apiJson("/api/reminders");
          renderRemindersList(fresh.reminders || []);
          showToast("Lembrete removido.");
        });
      });
    }

    function renderConfirmation(pending) {
      const banner = $("confirmation-banner");
      const islText = $("island-confirm-text");
      const islActs = $("island-confirm-actions");
      if (!pending) {
        banner?.classList.add("hidden");
        if (islText) islText.textContent = "Nenhuma ação sensível aguardando aprovação.";
        islActs?.classList.add("hidden");
        return;
      }
      const summary = pending.summary || pending.target || "Ação sensível pendente.";
      if ($("confirm-summary")) $("confirm-summary").textContent = summary;
      banner?.classList.remove("hidden");
      if (islText) islText.textContent = summary;
      islActs?.classList.remove("hidden");
      openIslandDrawer("confirm");
    }

    function onReminderDue(payload) {
      const txt = payload?.message || `Lembrete agora: ${payload?.title || ""}`;
      if ($("island-status-text")) $("island-status-text").textContent = `⏰ ${txt}`;
      openIslandDrawer("reminders");
      showToast(`⏰ ${txt}`, 6000);
      apiJson("/api/reminders").then((r) => renderRemindersList(r.reminders || [])).catch(() => {});
    }

    function onScheduledJobRan(payload) {
      const msg = `Rotina agendada '${payload?.name || "tarefa"}' executada.`;
      if ($("island-status-text")) $("island-status-text").textContent = `⏱ ${msg}`;
      showToast(`⏱ ${msg}`, 4500);
    }

    function bind() {
      $("island-mode-btn")?.addEventListener("click", () => {
        setHudMode(document.body.dataset.mode === "island" ? "full" : "island");
      });
      $("island-exit-btn")?.addEventListener("click", () => setHudMode("full"));
      $("island-expand-btn")?.addEventListener("click", () => {
        const drawer = $("island-drawer");
        if (!drawer) return;
        if (drawer.classList.contains("hidden")) openIslandDrawer();
        else closeIslandDrawer();
      });
      $("island-rem-btn")?.addEventListener("click", async () => {
        openIslandDrawer("reminders");
        const res = await apiJson("/api/reminders");
        renderRemindersList(res.reminders || []);
      });
      $("island-pin-btn")?.addEventListener("click", async () => {
        pinnedTop = !pinnedTop;
        const res = await apiJson("/api/ui/island-pin", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ topmost: pinnedTop, borderless: false, center_top: false }),
        });
        const btn = $("island-pin-btn");
        if (btn) btn.classList.toggle("accent", pinnedTop && res.ok);
        showToast(res.message || (pinnedTop ? "Janela fixada no topo." : "Janela desafixada."));
      });
      $("island-pin-drawer-btn")?.addEventListener("click", () => {
        $("island-pin-btn")?.click();
      });
      document.addEventListener("click", (e) => {
        if (document.body.dataset.mode === "island") return;
        const island = $("dynamic-island");
        const drawer = $("island-drawer");
        if (!island || !drawer || drawer.classList.contains("hidden")) return;
        if (!island.contains(e.target)) closeIslandDrawer();
      });
      $("island-delivery-btn")?.addEventListener("click", () => {
        const active = window.JarvisHUD.Office?.getActiveDelivery?.();
        if (active) openArtifactModal(active);
      });
      $("island-open-office-btn")?.addEventListener("click", () => {
        setHudMode("full");
        switchView("agents");
      });
      document.querySelectorAll(".island-tab").forEach((btn) => {
        btn.addEventListener("click", () => setIslandTab(btn.dataset.islandTab));
      });
      $("island-rem-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const titleEl = $("island-rem-title");
        const dueEl = $("island-rem-due");
        const title = (titleEl?.value || "").trim();
        if (!title) return;
        const res = await apiJson("/api/reminders", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title, due_label: (dueEl?.value || "hoje").trim() || "hoje" }),
        });
        if (res.ok) {
          if (titleEl) titleEl.value = "";
          if (dueEl) dueEl.value = "";
          renderRemindersList(res.reminders || []);
          showToast("Lembrete salvo com alerta automático!");
        }
      });
      $("island-confirm-yes")?.addEventListener("click", () => sendCommand("sim"));
      $("island-confirm-no")?.addEventListener("click", () => sendCommand("não"));
      $("island-quick-cmd-form")?.addEventListener("submit", (e) => {
        e.preventDefault();
        const inp = $("island-quick-cmd-input");
        if (!inp?.value.trim()) return;
        const val = inp.value.trim();
        inp.value = "";
        sendCommand(val);
      });
    }

    return {
      setIslandTab,
      openIslandDrawer,
      closeIslandDrawer,
      renderRemindersList,
      renderConfirmation,
      onReminderDue,
      onScheduledJobRan,
      bind,
    };
  }

  window.JarvisHUD.createIslandModule = createIslandModule;
})();
