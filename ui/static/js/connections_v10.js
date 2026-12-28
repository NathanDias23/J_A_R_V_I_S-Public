/**
 * J.A.R.V.I.S. — Aba CONEXÕES Plug-and-Play (Fase 5: Spinner de Teste, Causa Clara e Acessibilidade WCAG)
 */
(() => {
  "use strict";
  window.JarvisHUD = window.JarvisHUD || {};

  const CATEGORY_META = {
    ai:           { title: "🧠 IAs & VOZ NEURAL",            order: 1 },
    productivity: { title: "💬 COMUNICAÇÃO & PRODUTIVIDADE", order: 2 },
    system:       { title: "⚙ AUTOMAÇÃO & SISTEMA LOCAL",    order: 3 },
  };

  function createConnectionsModule(deps) {
    const { $, apiJson, escapeHtml, showToast, loadStatus } = deps;
    let activeCategory = "all";
    let cachedItems = [];

    function renderConnections(items) {
      cachedItems = Array.isArray(items) ? items : [];
      const container = $("connections-cards-root");
      if (!container) return;

      const filtered = activeCategory === "all"
        ? cachedItems
        : cachedItems.filter((c) => c.category === activeCategory);

      const connectedCount = cachedItems.filter((c) => c.connected).length;
      if ($("connections-summary-badge")) {
        $("connections-summary-badge").textContent = `${connectedCount}/${cachedItems.length} CONECTADO(S)`;
      }

      if (!filtered.length) {
        container.innerHTML = `<div class="hud-empty-state"><strong>Nenhuma conexão nesta categoria</strong><span class="hud-empty-hint">Selecione "Todas" acima ou clique em Atualizar Status.</span></div>`;
        return;
      }

      const byCat = {};
      filtered.forEach((item) => {
        if (!byCat[item.category]) byCat[item.category] = [];
        byCat[item.category].push(item);
      });

      const orderedCats = Object.keys(byCat).sort(
        (a, b) => (CATEGORY_META[a]?.order || 99) - (CATEGORY_META[b]?.order || 99)
      );

      container.innerHTML = orderedCats.map((catKey) => {
        const meta = CATEGORY_META[catKey] || { title: catKey.toUpperCase() };
        const cardsHtml = byCat[catKey].map((item) => {
          const safeId = escapeHtml(item.id);
          const fieldsHtml = (item.fields || []).map((f, idx) => {
            const inputId = `conn-inp-${item.id}-${f.env_key || idx}`.replace(/[^a-zA-Z0-9_-]/g, "_");
            const valAttr = f.secret ? "" : escapeHtml(f.display_value || "");
            const ph = f.secret && f.has_value
              ? `Salvo (${f.display_value}) — digite apenas para trocar`
              : (f.placeholder || f.default || "");
            return `
              <div class="conn-field-wrap">
                <label class="conn-field-label" for="${inputId}">${escapeHtml(f.label)}</label>
                <input
                  id="${inputId}"
                  class="ge-input conn-field-input"
                  type="${f.secret ? "password" : "text"}"
                  data-env-key="${escapeHtml(f.env_key)}"
                  value="${valAttr}"
                  placeholder="${escapeHtml(ph)}"
                  autocomplete="${f.secret ? "new-password" : "off"}"
                />
              </div>
            `;
          }).join("");

          const maskedBadges = (item.fields || [])
            .filter((f) => f.secret && f.has_value)
            .map((f) => `${f.env_key}: ${f.display_value}`)
            .join(" • ");

          const hasSecretField = (item.fields || []).some((f) => f.secret);
          return `
            <article class="conn-card ${item.connected ? "connected" : ""}" data-conn-id="${safeId}">
              <form class="conn-card-form" autocomplete="off">
                ${hasSecretField ? `<input type="text" name="username" autocomplete="username" value="${safeId}" hidden readonly tabindex="-1" aria-hidden="true" />` : ""}
                <div class="conn-card-head">
                  <div class="conn-card-title">
                    <span class="conn-card-ico" aria-hidden="true">${escapeHtml(item.icon)}</span>
                    <span>${escapeHtml(item.name)}</span>
                  </div>
                  <span class="conn-status-pill ${item.connected ? "on" : "off"}">${escapeHtml(item.status_label.toUpperCase())}</span>
                </div>
                <div class="conn-card-desc">${escapeHtml(item.description)}</div>
                <div class="conn-masked-row">${escapeHtml(item.status_detail)}${maskedBadges ? ` • 🔒 ${escapeHtml(maskedBadges)}` : ""}</div>
                <div class="conn-fields-box">${fieldsHtml}</div>
                <div class="conn-card-actions">
                  <button type="submit" class="hud-btn primary tiny-btn conn-save-btn">💾 Conectar / Salvar</button>
                  <button type="button" class="hud-btn subtle tiny-btn conn-test-btn">
                    <span class="conn-test-ring hidden" aria-hidden="true"></span>
                    <span class="conn-test-lbl">🩺 Testar Conexão</span>
                  </button>
                  ${item.supports_oauth ? `<button type="button" class="hud-btn subtle tiny-btn conn-oauth-btn">🔐 Autorizar Google OAuth</button>` : ""}
                  ${item.connected ? `<button type="button" class="hud-btn danger tiny-btn conn-disconnect-btn">Desconectar</button>` : ""}
                </div>
                <div class="conn-feedback hidden" role="status" aria-live="polite"></div>
              </form>
            </article>
          `;
        }).join("");

        return `
          <h3 class="connections-category-title">${escapeHtml(meta.title)}</h3>
          <div class="connections-grid">${cardsHtml}</div>
        `;
      }).join("");

      container.querySelectorAll(".conn-card").forEach((card) => {
        const sid = card.dataset.connId;
        const form = card.querySelector(".conn-card-form");
        const fb = card.querySelector(".conn-feedback");
        const setFeedback = (state, msg) => {
          if (!fb) return;
          fb.classList.remove("hidden", "ok", "err", "testing");
          fb.classList.add(state);
          if (state === "testing") {
            fb.innerHTML = `<span class="conn-test-ring" aria-hidden="true"></span><span>${escapeHtml(msg)}</span>`;
          } else if (state === "ok") {
            fb.innerHTML = `<strong>✓ Sucesso:</strong> ${escapeHtml(msg)}`;
          } else {
            fb.innerHTML = `<strong>✕ Falha — Causa:</strong> ${escapeHtml(msg)}`;
          }
        };

        form?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const values = {};
          card.querySelectorAll(".conn-field-input").forEach((inp) => {
            const k = inp.dataset.envKey;
            if (k) values[k] = inp.value;
          });
          setFeedback("testing", "Salvando com segurança no .env...");
          try {
            const res = await apiJson("/api/connections/save", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ service_id: sid, values }),
            });
            setFeedback(res.ok ? "ok" : "err", res.message || res.error || "Atualizado.");
            window.JarvisSounds?.play?.(res.ok ? "ok" : "err");
            showToast(res.message || res.error || "Conexão salva.", 3800, res.ok ? "ok" : "err");
            if (res.ok) {
              await refreshConnections();
              loadStatus?.();
            }
          } catch (err) {
            setFeedback("err", err?.message || "Erro de rede local ao salvar.");
            window.JarvisSounds?.play?.("err");
          }
        });

        card.querySelector(".conn-test-btn")?.addEventListener("click", async (e) => {
          const btn = e.currentTarget;
          const ring = btn.querySelector(".conn-test-ring");
          const lbl = btn.querySelector(".conn-test-lbl");
          btn.disabled = true;
          card.classList.add("testing");
          ring?.classList.remove("hidden");
          if (lbl) lbl.textContent = "Testando...";
          setFeedback("testing", "Validando credenciais e endpoint do provedor...");
          try {
            const res = await apiJson("/api/connections/test", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ service_id: sid }),
            });
            const ok = Boolean(res.ok);
            const detail = ok
              ? (res.message || "Conexão verificada com sucesso.")
              : (res.error || res.message || "Provedor não respondeu ou credencial ausente/inválida.");
            setFeedback(ok ? "ok" : "err", detail);
            window.JarvisSounds?.play?.(ok ? "ok" : "err");
            showToast(detail, 4200, ok ? "ok" : "err");
          } catch (err) {
            const cause = err?.message || "Sem resposta do servidor local.";
            setFeedback("err", cause);
            window.JarvisSounds?.play?.("err");
            showToast(`Erro no teste: ${cause}`, 4200, "err");
          } finally {
            btn.disabled = false;
            card.classList.remove("testing");
            ring?.classList.add("hidden");
            if (lbl) lbl.textContent = "🩺 Testar Conexão";
          }
        });

        card.querySelector(".conn-disconnect-btn")?.addEventListener("click", async () => {
          setFeedback("testing", "Desconectando...");
          const res = await apiJson("/api/connections/disconnect", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ service_id: sid }),
          });
          setFeedback(res.ok ? "ok" : "err", res.message || res.error || "Desconectado.");
          showToast(res.message || "Desconectado.", 3400);
          if (res.ok) {
            await refreshConnections();
            loadStatus?.();
          }
        });

        card.querySelector(".conn-oauth-btn")?.addEventListener("click", async () => {
          setFeedback("testing", "Abrindo autorização Google OAuth no navegador...");
          const res = await apiJson("/api/connections/google-oauth", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: "{}",
          });
          setFeedback(res.ok ? "ok" : "err", res.message || res.error || "OAuth concluído.");
          showToast(res.message || "Google OAuth atualizado.", 4500);
          await refreshConnections();
        });
      });
    }

    async function refreshConnections() {
      const container = $("connections-cards-root");
      if (container && !cachedItems.length) {
        container.innerHTML = `<div class="hud-skeleton-stack"><span class="hud-skeleton" style="width:65%"></span><span class="hud-skeleton" style="width:92%"></span><span class="hud-skeleton" style="width:80%"></span></div>`;
      }
      try {
        const res = await apiJson("/api/connections");
        if (res && Array.isArray(res.connections)) {
          renderConnections(res.connections);
        } else if (res?.error) {
          throw new Error(res.error);
        }
      } catch (err) {
        if (container) {
          container.innerHTML = `<div class="hud-error-state"><strong>Falha ao carregar conexões</strong><span>${escapeHtml(err?.message || "Erro local.")}</span><button type="button" class="hud-btn subtle tiny-btn" id="retry-conns-btn">Tentar novamente</button></div>`;
          $("retry-conns-btn")?.addEventListener("click", refreshConnections);
        }
        showToast(`Erro ao carregar conexões: ${err.message}`, 3500, "err");
      }
    }

    function bind() {
      document.querySelectorAll(".conn-cat-filter").forEach((btn) => {
        btn.addEventListener("click", () => {
          activeCategory = btn.dataset.cat || "all";
          document.querySelectorAll(".conn-cat-filter").forEach((b) =>
            b.classList.toggle("active", b.dataset.cat === activeCategory)
          );
          renderConnections(cachedItems);
        });
      });
      $("connections-refresh-btn")?.addEventListener("click", refreshConnections);
    }

    return { bind, refreshConnections };
  }

  window.JarvisHUD.createConnectionsModule = createConnectionsModule;
})();
