/**
 * J.A.R.V.I.S. v8.1 — HQ Isométrico Realista (Canvas 2D HiDPI, camada estática em cache + FPS adaptativo)
 *
 * - Prédio em corte isométrico: piso de madeira/ardósia, paredes iluminadas com janelas (céu conforme a hora),
 *   árvores e vegetação externa, calçada, área de café (balcão, cafeteira com vapor, mesas, sofá),
 *   telões com gráficos ao vivo, estações de computador com monitores acesos, racks, roteador + indicador de link.
 * - Avatares expressivos (cabelo, pele, roupa, braços/pernas animados), rota A* pelos corredores,
 *   sentam e digitam, levam briefing ao Maestro, caminham até o QA, tomam café e conversam entre si.
 * - Performance: cena estática pré-renderizada em canvas offscreen, qualidade/FPS adaptativos (60→30 fps),
 *   pausa total quando a aba/janela/canvas não está visível (IntersectionObserver + visibilitychange).
 *
 * API pública (compatível com v8.0): createIsometricOffice({ canvas, onSelectAgent, getOfficeSnapshot,
 *   getTelemetry?, onSelectMaestro?, onSelectBoard? }) -> { start, stop, resetCamera, zoomIn, zoomOut,
 *   triggerRender, resize, focusAgent, setQuality, getStats }
 */
(() => {
  "use strict";
  window.JarvisHUD = window.JarvisHUD || {};

  // ------------------------------------------------------------------ Constantes de mundo
  const TW = 64;
  const TH = 32;
  const GX = 16;
  const GY = 12;
  const WALL_H = 104;
  const DESK_W = 1.4;
  const DESK_D = 0.8;
  const DESK_H = 18;

  const STATE_COLORS = {
    idle: "#38bdf8",
    queued: "#94a3b8",
    delegated: "#a78bfa",
    running: "#ff9f1c",
    review: "#facc15",
    delivered: "#10f5a8",
    failed: "#ff4757",
  };
  const ACTIVE_STATES = new Set(["queued", "delegated", "running", "review"]);

  const MAESTRO = { gx: 8.2, gy: 6.0 };

  const HQ_FLOORS = [
    {
      num: 1,
      code: "1F",
      name: "Comando, Triagem & Rotina",
      subtitle: "jarvis_maestro • triagem (WhatsApp/E-mail/Telegram) • agenda_rotina • sentinela",
      accent: "#22D3EE",
      accent2: "#34F5A0",
      floorA: "#31495e",
      floorB: "#293e52",
      wallDay: "#dcecf7",
      wallNight: "#2b3d54",
      banner: "1F // COMANDO, TRIAGEM & ROTINA",
      agents: ["jarvis_maestro", "triagem", "agenda_rotina", "sentinela", "openultron_pilot"],
      propsLabel: "CAFÉ & LOUNGE • COMANDO CENTRAL • ULTRON PILOT",
      greeting: "Monitorando fluxo e rotina do dia",
    },
    {
      num: 2,
      code: "2F",
      name: "Engenharia, RPA & Poliglota",
      subtitle: "engenheiro_python • arquiteto_poliglota (TS/Go/Rust/C++/SQL) • qa_revisor • devops_docker",
      accent: "#6366F1",
      accent2: "#22D3EE",
      floorA: "#323764",
      floorB: "#2a2f56",
      wallDay: "#e0e7ff",
      wallNight: "#2b3052",
      banner: "2F // ENGENHARIA, RPA & POLIGLOTA (11 LANGS)",
      agents: ["engenheiro_python", "arquiteto_poliglota", "qa_revisor", "devops_docker", "openjarvis_core", "engenheiro", "organizador"],
      propsLabel: "PYTHON • POLYGLOT • OPENJARVIS CORE • DOCKER/WSL",
      greeting: "Testes e compiladores prontos",
    },
    {
      num: 3,
      code: "3F",
      name: "Negócios, Afiliados & Conteúdo",
      subtitle: "radar_shopee • radar_ml • copy_video (Reels/TikTok/Shopee) • estrategista_receita",
      accent: "#FFB547",
      accent2: "#34F5A0",
      floorA: "#664d2f",
      floorB: "#594227",
      wallDay: "#fef3c7",
      wallNight: "#473722",
      banner: "3F // NEGÓCIOS, AFILIADOS & CONTEÚDO",
      agents: ["radar_shopee", "radar_ml", "copy_video", "estrategista_receita", "afiliados", "operacoes"],
      propsLabel: "SHOPEE • MERCADO LIVRE • COPY VIDEO • ROI",
      greeting: "Analisando ofertas e campanhas",
    },
    {
      num: 4,
      code: "4F",
      name: "Laboratório de Cibersegurança (WSL)",
      subtitle: "blue_team (Defesa/Logs/Hardening) • red_team_edu (OWASP 127.0.0.1) • auditor_codigo",
      accent: "#FF4D6D",
      accent2: "#34F5A0",
      floorA: "#3f2230",
      floorB: "#341c28",
      wallDay: "#ffe4e9",
      wallNight: "#381c29",
      banner: "4F // LAB CIBERSEGURANÇA WSL • 127.0.0.1 GUARD",
      agents: ["blue_team", "red_team_edu", "auditor_codigo", "red_team"],
      propsLabel: "WSL SOC • BLUE TEAM • OWASP LAB • SAST",
      greeting: "Perímetro 127.0.0.1 monitorado",
    },
    {
      num: 5,
      code: "5F",
      name: "Expansão Global (Dallas/TX), Carreira & Estudos",
      subtitle: "scout_dallas (Vagas TI/Imigração EUA) • tutor_ads (UNINTER) • coach_ingles (Entrevistas)",
      accent: "#38BDF8",
      accent2: "#FACC15",
      floorA: "#244369",
      floorB: "#1e3859",
      wallDay: "#e0f2fe",
      wallNight: "#1f3454",
      banner: "5F // DALLAS (TEXAS), CARREIRA & ADS",
      agents: ["scout_dallas", "tutor_ads", "coach_ingles"],
      propsLabel: "DALLAS/DFW • FACULDADE ADS • ENGLISH LAB",
      greeting: "Radar Dallas/TX e plano ADS ativos",
    },
    {
      num: 6,
      code: "6F",
      name: "Biblioteca, Teologia, Música & Segundo Cérebro",
      subtitle: "pesquisador_web • teologo_biblico (66 Livros) • produtor_musical (Guitarra) • curador_memoria",
      accent: "#A78BFA",
      accent2: "#FFB547",
      floorA: "#4c3563",
      floorB: "#412c56",
      wallDay: "#f3e8ff",
      wallNight: "#35244a",
      banner: "6F // BIBLIOTECA, TEOLOGIA, MÚSICA & D:\\JARVIS_KB",
      agents: ["pesquisador_web", "teologo_biblico", "produtor_musical", "curador_memoria", "pesquisador"],
      propsLabel: "66 LIVROS • ESTÚDIO GUITARRA • OBSIDIAN D:\\",
      greeting: "Curadoria de memória e estudos pronta",
    },
  ];

  const STATION_MAP = {
    // 1F — Comando, Triagem & Rotina
    jarvis_maestro:       { gx: 5.2,  gy: 2.4, zone: "COMANDO MAESTRO",      accent: "#00f0ff", shirt: "#0284c7", floor: 1 },
    triagem:              { gx: 6.6,  gy: 9.8, zone: "TRIAGEM COMMS",        accent: "#fb7185", shirt: "#e11d48", floor: 1 },
    agenda_rotina:        { gx: 10.8, gy: 2.4, zone: "AGENDA & ROTINA",      accent: "#38bdf8", shirt: "#2563eb", floor: 1 },
    sentinela:            { gx: 13.2, gy: 9.4, zone: "SENTINELA & SISTEMA",  accent: "#2dd4bf", shirt: "#0f766e", floor: 1 },
    openultron_pilot:     { gx: 3.6,  gy: 9.6, zone: "ULTRON PILOT & PII",   accent: "#ef4444", shirt: "#b91c1c", floor: 1 },
    // 2F — Engenharia, RPA & Poliglota
    engenheiro_python:    { gx: 5.2,  gy: 2.4, zone: "PYTHON & RPA",         accent: "#22d3ee", shirt: "#0ea5e9", floor: 2 },
    arquiteto_poliglota:  { gx: 10.8, gy: 2.4, zone: "POLIGLOTA 11 LANGS",   accent: "#818cf8", shirt: "#4f46e5", floor: 2 },
    qa_revisor:           { gx: 9.9,  gy: 9.8, zone: "MESA QA & UTEST",      accent: "#34d399", shirt: "#059669", floor: 2 },
    devops_docker:        { gx: 3.6,  gy: 9.6, zone: "WSL & DOCKER DEPLOY",  accent: "#60a5fa", shirt: "#1d4ed8", floor: 2 },
    openjarvis_core:      { gx: 6.6,  gy: 9.8, zone: "OPENJARVIS LOCAL CORE",accent: "#06b6d4", shirt: "#0891b2", floor: 2 },
    engenheiro:           { gx: 12.4, gy: 6.0, zone: "CÓDIGO & ANTIGRAVITY", accent: "#0ea5e9", shirt: "#0369a1", floor: 2 },
    organizador:          { gx: 2.2,  gy: 7.2, zone: "RACKS & MANUTENÇÃO",   accent: "#60a5fa", shirt: "#475569", floor: 2 },
    // 3F — Negócios, Afiliados & Conteúdo
    radar_shopee:         { gx: 5.2,  gy: 2.4, zone: "RADAR SHOPEE",         accent: "#fb923c", shirt: "#ea580c", floor: 3 },
    radar_ml:             { gx: 10.8, gy: 2.4, zone: "MERCADO LIVRE",        accent: "#facc15", shirt: "#ca8a04", floor: 3 },
    copy_video:           { gx: 3.6,  gy: 9.6, zone: "ESTÚDIO REELS/TIKTOK", accent: "#f472b6", shirt: "#db2777", floor: 3 },
    estrategista_receita: { gx: 12.4, gy: 6.0, zone: "RECEITA, EPC & ROI",   accent: "#a78bfa", shirt: "#7c3aed", floor: 3 },
    afiliados:            { gx: 6.6,  gy: 9.8, zone: "AFILIADOS & OFERTAS",  accent: "#f59e0b", shirt: "#d97706", floor: 3 },
    operacoes:            { gx: 13.2, gy: 9.4, zone: "OPERAÇÕES & CLIENTES", accent: "#8b5cf6", shirt: "#6d28d9", floor: 3 },
    // 4F — Cibersegurança (Lab WSL)
    blue_team:            { gx: 5.2,  gy: 6.0, zone: "BLUE TEAM (DEFESA)",   accent: "#10b981", shirt: "#059669", floor: 4 },
    red_team_edu:         { gx: 11.0, gy: 6.0, zone: "RED TEAM OWASP LAB",   accent: "#f43f5e", shirt: "#be123c", floor: 4 },
    red_team:             { gx: 11.0, gy: 6.0, zone: "RED TEAM OWASP LAB",   accent: "#f43f5e", shirt: "#be123c", floor: 4 },
    auditor_codigo:       { gx: 8.2,  gy: 9.8, zone: "AUDITORIA SAST",       accent: "#14b8a6", shirt: "#0d9488", floor: 4 },
    // 5F — Expansão Global (Dallas/TX), Carreira & Estudos
    scout_dallas:         { gx: 5.2,  gy: 2.4, zone: "SCOUT DALLAS / TX",    accent: "#38bdf8", shirt: "#0284c7", floor: 5 },
    tutor_ads:            { gx: 10.8, gy: 2.4, zone: "TUTOR ADS / UNINTER",  accent: "#a855f7", shirt: "#7c3aed", floor: 5 },
    coach_ingles:         { gx: 8.2,  gy: 9.8, zone: "ENGLISH TECH COACH",   accent: "#f59e0b", shirt: "#b45309", floor: 5 },
    // 6F — Biblioteca, Teologia, Música & Segundo Cérebro
    pesquisador_web:      { gx: 5.2,  gy: 2.4, zone: "PESQUISA PROFUNDA",    accent: "#38bdf8", shirt: "#0369a1", floor: 6 },
    teologo_biblico:      { gx: 10.8, gy: 2.4, zone: "TEOLOGIA & 66 LIVROS", accent: "#fbbf24", shirt: "#b45309", floor: 6 },
    produtor_musical:     { gx: 3.6,  gy: 9.6, zone: "GUITARRA & TIMBRES",   accent: "#ec4899", shirt: "#be185d", floor: 6 },
    curador_memoria:      { gx: 12.4, gy: 6.0, zone: "OBSIDIAN D:\\JARVIS",  accent: "#a855f7", shirt: "#6d28d9", floor: 6 },
    pesquisador:          { gx: 9.9,  gy: 9.8, zone: "BIBLIOTECA & ESTUDOS", accent: "#60a5fa", shirt: "#2563eb", floor: 6 },
  };
  const EXTRA_STATIONS = [
    { key: "extra_1", gx: 14.3, gy: 3.4, zone: "HOT DESK 1", accent: "#e879f9", shirt: "#c026d3" },
    { key: "extra_2", gx: 2.8,  gy: 5.2, zone: "HOT DESK 2", accent: "#fb923c", shirt: "#ea580c" },
    { key: "extra_3", gx: 11.0, gy: 7.6, zone: "HOT DESK 3", accent: "#818cf8", shirt: "#4f46e5" },
    { key: "extra_4", gx: 14.3, gy: 6.2, zone: "HOT DESK 4", accent: "#4ade80", shirt: "#16a34a" },
  ];
  Object.keys(STATION_MAP).forEach((k) => { STATION_MAP[k].key = k; });
  const ALL_STATIONS = [...Object.values(STATION_MAP), ...EXTRA_STATIONS];

  const COFFEE_SPOTS = [
    { gx: 1.6, gy: 1.55 }, { gx: 2.8, gy: 1.55 }, { gx: 2.0, gy: 2.25 },
    { gx: 2.75, gy: 3.05 }, { gx: 1.35, gy: 3.3 }, { gx: 3.85, gy: 2.85 },
    { gx: 4.5, gy: 3.75 }, { gx: 1.55, gy: 4.85 }, { gx: 1.55, gy: 5.6 },
  ];
  const COFFEE_TABLES = [{ gx: 2.05, gy: 2.95 }, { gx: 3.85, gy: 3.55 }];
  const RACK_ROWS = [7.0, 7.9, 8.8, 9.7];
  const PLANTS = [
    { gx: 15.5, gy: 1.7 }, { gx: 0.6, gy: 11.3 }, { gx: 15.4, gy: 11.3 },
    { gx: 4.7, gy: 0.6 }, { gx: 8.95, gy: 11.45 }, { gx: 9.95, gy: 0.6 },
  ];
  const TREES_BACK = [
    { gx: -1.8, gy: 2.6, s: 1.0 }, { gx: -2.3, gy: 7.4, s: 1.15 }, { gx: -1.6, gy: 11.2, s: 0.9 },
    { gx: 3.2, gy: -1.9, s: 1.05 }, { gx: 8.8, gy: -2.4, s: 1.2 }, { gx: 14.2, gy: -1.7, s: 0.95 },
  ];
  const TREES_FRONT = [
    { gx: 17.7, gy: 2.4, s: 1.0 }, { gx: 18.0, gy: 7.3, s: 1.15 }, { gx: 17.6, gy: 11.9, s: 0.95 },
    { gx: 2.8, gy: 13.7, s: 1.0 }, { gx: 8.6, gy: 14.0, s: 1.2 }, { gx: 13.8, gy: 13.7, s: 0.9 },
  ];
  const ROUTER_POS = { gx: 14.5, gy: 0.25 };

  const SKIN = ["#f1c27d", "#e0ac69", "#c68642", "#8d5524", "#ffdbac", "#d2a679"];
  const HAIR = ["#1f1300", "#3b2414", "#6b3e1f", "#a0522d", "#111111", "#d4a017", "#4a4a4a"];
  const PANTS = ["#1f2937", "#334155", "#1e3a5f", "#3f3f46", "#292524"];
  const COFFEE_CHATTER = [
    "Café forte hoje!", "Viu o último deploy?", "Bora revisar o PR?", "O Maestro tá on fire.",
    "Mais um café e volto.", "Entrega saiu limpinha!", "Testes verdes ✓", "Alguém viu o link?",
  ];

  // ------------------------------------------------------------------ Utilitários de cor/geom
  function hexToRgb(hex) {
    let h = String(hex || "#000000").replace("#", "");
    if (h.length === 3) h = h.split("").map((c) => c + c).join("");
    const n = parseInt(h, 16) || 0;
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function shade(hex, amt) {
    const [r, g, b] = hexToRgb(hex);
    const f = (c) => Math.max(0, Math.min(255, Math.round(amt >= 0 ? c + (255 - c) * amt : c * (1 + amt))));
    return `rgb(${f(r)},${f(g)},${f(b)})`;
  }
  function rgba(hex, a) {
    const [r, g, b] = hexToRgb(hex);
    return `rgba(${r},${g},${b},${a})`;
  }
  function hashStr(s) {
    let h = 2166136261;
    for (const c of String(s)) {
      h ^= c.charCodeAt(0);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }
  function iso(gx, gy, z = 0) {
    return { x: (gx - gy) * (TW / 2), y: (gx + gy) * (TH / 2) - z };
  }
  function poly(ctx, pts, fill, stroke, lw = 1) {
    ctx.beginPath();
    ctx.moveTo(pts[0].x, pts[0].y);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
    ctx.closePath();
    if (fill) { ctx.fillStyle = fill; ctx.fill(); }
    if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke(); }
  }
  function tile(gx, gy, gw = 1, gh = 1, z = 0) {
    return [iso(gx, gy, z), iso(gx + gw, gy, z), iso(gx + gw, gy + gh, z), iso(gx, gy + gh, z)];
  }
  function drawBox(ctx, gx, gy, gw, gh, z0, hz, top, left, right, stroke) {
    const z1 = z0 + hz;
    const a = iso(gx, gy, z1), b = iso(gx + gw, gy, z1), c = iso(gx + gw, gy + gh, z1), d = iso(gx, gy + gh, z1);
    const b0 = iso(gx + gw, gy, z0), c0 = iso(gx + gw, gy + gh, z0), d0 = iso(gx, gy + gh, z0);
    poly(ctx, [d, c, c0, d0], left, stroke, 0.6);
    poly(ctx, [c, b, b0, c0], right, stroke, 0.6);
    poly(ctx, [a, b, c, d], top, stroke, 0.6);
  }
  function planeGy(gx0, gx1, gy, z0, z1) {
    return [iso(gx0, gy, z1), iso(gx1, gy, z1), iso(gx1, gy, z0), iso(gx0, gy, z0)];
  }
  function planeGx(gx, gy0, gy1, z0, z1) {
    return [iso(gx, gy1, z1), iso(gx, gy0, z1), iso(gx, gy0, z0), iso(gx, gy1, z0)];
  }
  // Desenha em coordenadas locais sobre plano vertical gy=const (x → +gx, y ↓). Largura = Δgx*32, altura = Δz.
  function withPlaneGy(ctx, gx0, gy, zTop, fn) {
    const o = iso(gx0, gy, zTop);
    ctx.save();
    ctx.transform(1, 0.5, 0, 1, o.x, o.y);
    fn();
    ctx.restore();
  }
  // Plano vertical gx=const (x → -gy para leitura natural). Largura = Δgy*32.
  function withPlaneGx(ctx, gx, gyNear, zTop, fn) {
    const o = iso(gx, gyNear, zTop);
    ctx.save();
    ctx.transform(1, -0.5, 0, 1, o.x, o.y);
    fn();
    ctx.restore();
  }
  // Texto pintado no piso (plano isométrico).
  function withFloor(ctx, gx, gy, fn) {
    const o = iso(gx, gy, 0);
    ctx.save();
    ctx.transform(1, 0.5, -1, 0.5, o.x, o.y);
    fn();
    ctx.restore();
  }
  function drawCylinder(ctx, gx, gy, r, z0, hz, top, side, stroke) {
    const p0 = iso(gx, gy, z0), p1 = iso(gx, gy, z0 + hz);
    const rx = r * 45.25, ry = r * 22.63;
    ctx.beginPath();
    ctx.moveTo(p0.x - rx, p0.y);
    ctx.ellipse(p0.x, p0.y, rx, ry, 0, Math.PI, 0, true);
    ctx.lineTo(p1.x + rx, p1.y);
    ctx.ellipse(p1.x, p1.y, rx, ry, 0, 0, Math.PI, true);
    ctx.closePath();
    ctx.fillStyle = side;
    ctx.fill();
    ctx.beginPath();
    ctx.ellipse(p1.x, p1.y, rx, ry, 0, 0, Math.PI * 2);
    ctx.fillStyle = top;
    ctx.fill();
    if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = 0.7; ctx.stroke(); }
  }
  function roundRect(ctx, x, y, w, h, r) {
    const rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.arcTo(x + w, y, x + w, y + h, rr);
    ctx.arcTo(x + w, y + h, x, y + h, rr);
    ctx.arcTo(x, y + h, x, y, rr);
    ctx.arcTo(x, y, x + w, y, rr);
    ctx.closePath();
  }
  function skyPalette(hour) {
    if (hour >= 6 && hour < 9) return { top: "#f6b98a", bottom: "#ffe3c2", night: false, tint: "rgba(255,170,90,0.06)" };
    if (hour >= 9 && hour < 17) return { top: "#5aa9e6", bottom: "#cfe8ff", night: false, tint: null };
    if (hour >= 17 && hour < 19) return { top: "#d9734e", bottom: "#ffc48a", night: false, tint: "rgba(120,50,20,0.10)" };
    return { top: "#0a1230", bottom: "#24305e", night: true, tint: "rgba(6,12,38,0.34)" };
  }

  // ------------------------------------------------------------------ Grade de navegação (A*)
  const CELL = 0.5;
  const CW = Math.ceil(GX / CELL);
  const CH = Math.ceil(GY / CELL);
  const navBlocked = new Uint8Array(CW * CH);
  function markRect(gx, gy, gw, gh, pad = 0.12) {
    const x0 = Math.floor((gx - pad) / CELL), x1 = Math.floor((gx + gw + pad - 1e-6) / CELL);
    const y0 = Math.floor((gy - pad) / CELL), y1 = Math.floor((gy + gh + pad - 1e-6) / CELL);
    for (let cy = y0; cy <= y1; cy++) {
      for (let cx = x0; cx <= x1; cx++) {
        if (cx >= 0 && cy >= 0 && cx < CW && cy < CH) navBlocked[cy * CW + cx] = 1;
      }
    }
  }
  (function buildNavGrid() {
    ALL_STATIONS.forEach((s) => markRect(s.gx, s.gy, DESK_W, DESK_D));
    markRect(MAESTRO.gx - 0.9, MAESTRO.gy - 0.9, 1.8, 1.8);
    markRect(1.0, 0.0, 2.6, 1.05, 0.05); // balcão do café
    COFFEE_TABLES.forEach((t) => markRect(t.gx - 0.3, t.gy - 0.3, 0.6, 0.6, 0.02));
    markRect(0.0, 4.2, 1.1, 1.8, 0.02); // sofá
    RACK_ROWS.forEach((gy) => markRect(0.0, gy, 0.95, 0.8, 0.02));
    markRect(ROUTER_POS.gx, 0.0, 1.0, 0.85, 0.02);
    PLANTS.forEach((p) => markRect(p.gx - 0.25, p.gy - 0.25, 0.5, 0.5, 0.0));
    // bordas (paredes)
    for (let cx = 0; cx < CW; cx++) navBlocked[cx] = 1;
    for (let cy = 0; cy < CH; cy++) navBlocked[cy * CW] = 1;
  })();

  function findPath(sx, sy, tx, ty) {
    const toCell = (v, max) => Math.max(0, Math.min(max - 1, Math.floor(v / CELL)));
    const s = toCell(sy, CH) * CW + toCell(sx, CW);
    const t = toCell(ty, CH) * CW + toCell(tx, CW);
    if (s === t) return [{ gx: tx, gy: ty }];
    const open = [s];
    const came = new Int32Array(CW * CH).fill(-1);
    const g = new Float32Array(CW * CH).fill(Infinity);
    const inOpen = new Uint8Array(CW * CH);
    g[s] = 0;
    inOpen[s] = 1;
    const tcx = t % CW, tcy = (t / CW) | 0;
    const h = (i) => {
      const dx = Math.abs((i % CW) - tcx), dy = Math.abs(((i / CW) | 0) - tcy);
      return (dx + dy) + (Math.SQRT2 - 2) * Math.min(dx, dy);
    };
    const free = (i) => i === t || i === s || !navBlocked[i];
    let iter = 0;
    while (open.length && iter++ < 2400) {
      let bi = 0, bf = Infinity;
      for (let k = 0; k < open.length; k++) {
        const f = g[open[k]] + h(open[k]);
        if (f < bf) { bf = f; bi = k; }
      }
      const cur = open.splice(bi, 1)[0];
      inOpen[cur] = 0;
      if (cur === t) break;
      const cx = cur % CW, cy = (cur / CW) | 0;
      for (let dy = -1; dy <= 1; dy++) {
        for (let dx = -1; dx <= 1; dx++) {
          if (!dx && !dy) continue;
          const nx = cx + dx, ny = cy + dy;
          if (nx < 0 || ny < 0 || nx >= CW || ny >= CH) continue;
          const ni = ny * CW + nx;
          if (!free(ni)) continue;
          if (dx && dy && (!free(cy * CW + nx) || !free(ny * CW + cx))) continue;
          const ng = g[cur] + (dx && dy ? Math.SQRT2 : 1);
          if (ng < g[ni]) {
            g[ni] = ng;
            came[ni] = cur;
            if (!inOpen[ni]) { open.push(ni); inOpen[ni] = 1; }
          }
        }
      }
    }
    if (came[t] === -1) return [{ gx: tx, gy: ty }];
    const cells = [];
    for (let c = t; c !== s && c !== -1; c = came[c]) cells.push(c);
    cells.reverse();
    const pts = [];
    let lastDir = null;
    cells.forEach((c, idx) => {
      const px = (c % CW + 0.5) * CELL, py = (((c / CW) | 0) + 0.5) * CELL;
      if (idx === cells.length - 1) return;
      const nxt = cells[idx + 1];
      const dir = `${(nxt % CW) - (c % CW)},${((nxt / CW) | 0) - ((c / CW) | 0)}`;
      if (dir !== lastDir) pts.push({ gx: px, gy: py });
      lastDir = dir;
    });
    pts.push({ gx: tx, gy: ty });
    return pts;
  }

  // ------------------------------------------------------------------ Motor principal
  function createIsometricOffice(deps) {
    const { canvas, onSelectAgent, getOfficeSnapshot, getTelemetry, onSelectMaestro, onSelectBoard } = deps || {};
    if (!canvas) return null;
    const ctx = canvas.getContext("2d");

    let rafId = null;
    let rafUnreg = null;
    let active = false;
    let pageVisible = !document.hidden;
    let inViewport = true;
    let lastTs = performance.now();
    let lastDrawTs = 0;
    let animTime = 0;

    // Transição animada de elevador entre andares
    let floorTransProgress = 1.0; // 0 -> 1
    let floorTransDir = 0;        // +1 subindo | -1 descendo
    let floorBannerFlashUntil = 0;

    // Cache de gradiente de fundo do canvas (evita createRadialGradient a cada frame!)
    let cachedBgGrad = null;
    let cachedBgKey = "";

    // Câmera
    let camZoom = 1.0;
    let targetZoom = 1.0;
    let camX = 0;
    let camY = 0;
    let isPanning = false;
    let panMoved = false;
    let panStart = { x: 0, y: 0, cx: 0, cy: 0 };
    let viewW = 0;
    let viewH = 0;
    let dpr = 1;
    let fitScale = 1;
    const WORLD_CENTER = { x: 64, y: 196 };

    // Qualidade adaptativa
    let qualityMode = "auto";
    let quality = 2; // 2 alto | 1 médio | 0 econômico (30 fps)
    let renderCostEma = 6;
    let goodSince = 0;
    let fpsEma = 60;

    // Estado dinâmico + Seletor Multi-Andares (v9.0 — 5 Andares + Elevador)
    const avatars = new Map();
    const stationOwner = new Map(); // station.key -> avatar
    const particles = [];
    let hitboxes = [];
    let hovered = null;
    let mouseScreen = null;
    let lastSnapshot = null;
    let activeFloor = 1; // 1..6

    function getFloorMeta(num = activeFloor) {
      return HQ_FLOORS.find((f) => f.num === Number(num)) || HQ_FLOORS[0];
    }

    function getFloorStations(floorNum = activeFloor) {
      const f = Number(floorNum) || 1;
      const seenPos = new Set();
      const out = [];
      for (const s of Object.values(STATION_MAP)) {
        if (Number(s.floor || 1) !== f) continue;
        const posKey = `${s.gx},${s.gy}`;
        if (seenPos.has(posKey)) continue;
        seenPos.add(posKey);
        out.push(s);
      }
      EXTRA_STATIONS.forEach((s) => {
        if (stationOwner.has(s.key)) out.push(s);
      });
      return out;
    }

    function setFloor(floorNum) {
      const target = Math.max(1, Math.min(6, Number(floorNum) || 1));
      if (target === activeFloor) return getFloorMeta(activeFloor);
      const prev = activeFloor;
      activeFloor = target;
      const reduced = window.JarvisRAF?.isReducedMotion?.() || false;
      floorTransDir = target > prev ? 1 : -1;
      floorTransProgress = reduced ? 1.0 : 0.0;
      floorBannerFlashUntil = animTime + 1.45;
      staticKey = ""; // força reconstrução da camada estática com a paleta e decoração do andar
      if (lastSnapshot && Array.isArray(lastSnapshot.desks)) {
        syncAvatars(lastSnapshot.desks);
      }
      // Exibe balão vivo imediato no primeiro agente do andar selecionado
      const fMeta = getFloorMeta(activeFloor);
      const firstAv = avatars.values().next().value;
      if (firstAv && fMeta?.greeting) {
        say(firstAv, firstAv.desk?.detail && firstAv.desk.state !== "idle" ? firstAv.desk.detail : fMeta.greeting, 4.5);
      }
      if (active) render();
      return fMeta;
    }

    // Camada estática em cache (coordenadas de mundo)
    const WB = { x0: -660, y0: -280, w: 1440, h: 920 };
    let staticCv = null;
    let staticKey = "";

    function worldScale() { return fitScale * camZoom; }
    function w2s(p) {
      const s = worldScale();
      return { x: (p.x - WORLD_CENTER.x) * s + viewW / 2 + camX, y: (p.y - WORLD_CENTER.y) * s + viewH / 2 + camY };
    }
    function gridToScreen(gx, gy, z = 0) {
      return w2s(iso(gx, gy, z));
    }
    function s2w(x, y) {
      const s = worldScale();
      return { x: (x - viewW / 2 - camX) / s + WORLD_CENTER.x, y: (y - viewH / 2 - camY) / s + WORLD_CENTER.y };
    }
    function applyWorldTransform() {
      const s = worldScale() * dpr;
      // Deslocamento suave vertical do elevador durante transição de andar (cubic ease-out)
      const ease = 1 - Math.pow(1 - Math.min(1, floorTransProgress), 3);
      const slideY = floorTransProgress < 1 ? (1 - ease) * floorTransDir * 56 : 0;
      ctx.setTransform(
        s, 0, 0, s,
        (viewW / 2 + camX - WORLD_CENTER.x * worldScale()) * dpr,
        (viewH / 2 + camY + slideY - WORLD_CENTER.y * worldScale()) * dpr
      );
    }

    function resize() {
      const rect = canvas.getBoundingClientRect();
      const w = Math.max(0, Math.round(rect.width));
      const h = Math.max(0, Math.round(rect.height));
      const perfMode = window.JarvisRAF?.getMode?.() || "equilibrado";
      const dprCap = perfMode === "eco" ? 1.0 : (perfMode === "maximo" ? 1.75 : 1.35);
      const nd = Math.min(dprCap, window.devicePixelRatio || 1);
      if (w !== viewW || h !== viewH || nd !== dpr) {
        viewW = w;
        viewH = h;
        dpr = nd;
        canvas.width = Math.max(1, Math.round(w * dpr));
        canvas.height = Math.max(1, Math.round(h * dpr));
        fitScale = Math.max(0.35, Math.min(w / 1040, h / 620));
        cachedBgKey = "";
      }
      return w > 0 && h > 0;
    }

    // ---------------------------------------------------------------- Cena estática (v9.0 Multi-Andar + Paisagem)
    function buildStatic() {
      const hour = new Date().getHours();
      const sc = Math.min(2, Math.max(1, dpr * 1.25));
      const fMeta = getFloorMeta(activeFloor);
      const key = `${hour}|${sc}|F${fMeta.num}`;
      if (staticCv && key === staticKey) return;
      staticKey = key;
      if (!staticCv) staticCv = document.createElement("canvas");
      staticCv.width = Math.round(WB.w * sc);
      staticCv.height = Math.round(WB.h * sc);
      const c = staticCv.getContext("2d");
      c.setTransform(sc, 0, 0, sc, -WB.x0 * sc, -WB.y0 * sc);
      c.clearRect(WB.x0, WB.y0, WB.w, WB.h);
      const sky = skyPalette(hour);

      // 1) Gramado externo, jardim, lago futurista, estrada e heliponto
      for (let gx = -5; gx < GX + 5; gx++) {
        for (let gy = -5; gy < GY + 5; gy++) {
          const insideFloor = gx >= 0 && gy >= 0 && gx < GX && gy < GY;
          if (insideFloor) continue;
          const hv = hashStr(`${gx},${gy}`) % 7;
          const base = sky.night ? "#153227" : "#3f8d4e";
          poly(c, tile(gx, gy), shade(base, (hv - 3) * 0.025), null);
          if (hv === 0) {
            const p = iso(gx + 0.5, gy + 0.5);
            c.fillStyle = sky.night ? "#38bdf8" : ["#fde047", "#f472b6", "#38bdf8"][hashStr(`f${gx}${gy}`) % 3];
            c.beginPath(); c.arc(p.x, p.y, 1.8, 0, Math.PI * 2); c.fill();
          }
        }
      }
      // Estrada futurista na frente do prédio (com faixa tracejada)
      poly(c, tile(-5, GY + 1.6, GX + 10, 1.9), sky.night ? "#1e293b" : "#334155", "rgba(0,240,255,0.22)", 1);
      for (let rx = -4; rx < GX + 4; rx += 1.4) {
        poly(c, tile(rx, GY + 2.48, 0.72, 0.14), "#fbbf24", null);
      }
      // Lago ornamental iluminado no jardim lateral esquerdo
      poly(c, tile(-4.2, 3.2, 2.4, 3.4), sky.night ? "#0c4a6e" : "#0284c7", "rgba(56,189,248,0.65)", 1.3);
      poly(c, tile(-3.7, 3.8, 1.4, 2.2), rgba("#38bdf8", 0.35), null);
      // Heliponto futurista no jardim lateral direito
      poly(c, tile(GX + 1.4, 4.2, 2.6, 2.6), "#1e293b", rgba(fMeta.accent, 0.7), 1.4);
      const hp = iso(GX + 2.7, 5.5);
      c.strokeStyle = "#fbbf24";
      c.lineWidth = 1.6;
      c.beginPath(); c.ellipse(hp.x, hp.y, 34, 17, 0, 0, Math.PI * 2); c.stroke();
      c.font = "800 14px 'Segoe UI', sans-serif";
      c.fillStyle = "#fef08a";
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.fillText("H", hp.x, hp.y);
      c.textAlign = "left";

      // Calçadas (frente e lateral direita)
      const walk = sky.night ? "#475569" : "#d6d3cb";
      poly(c, tile(-1, GY + 0.35, GX + 2.2, 0.9), walk, "rgba(0,0,0,0.14)");
      poly(c, tile(GX + 0.35, -1, 0.9, GY + 2.3), walk, "rgba(0,0,0,0.14)");
      for (let i = -1; i < GX + 1; i++) poly(c, tile(i, GY + 0.35, 0.04, 0.9), "rgba(0,0,0,0.10)", null);

      // 2) Árvores de fundo (atrás das paredes)
      TREES_BACK.forEach((t) => drawTree(c, t.gx, t.gy, t.s, 0, sky.night));

      // 3) Fachada multicamadas da torre (altura proporcional ao andar selecionado 1..5!) + piso do andar
      const slab = 10 + (fMeta.num - 1) * 14;
      poly(c, planeGy(0, GX, GY, -slab, 0), "#273347", rgba(fMeta.accent, 0.45), 1);
      poly(c, planeGx(GX, 0, GY, -slab, 0), "#1e293b", rgba(fMeta.accent, 0.35), 1);
      for (let subF = 1; subF < fMeta.num; subF++) {
        const zBand = -subF * 14;
        poly(c, planeGy(0.3, GX - 0.3, GY, zBand + 2, zBand + 9), rgba(fMeta.accent, 0.24), null);
        poly(c, planeGx(GX, 0.3, GY - 0.3, zBand + 2, zBand + 9), rgba(fMeta.accent2, 0.20), null);
      }
      for (let gx = 0; gx < GX; gx++) {
        for (let gy = 0; gy < GY; gy++) {
          const inCoffee = gx < 5 && gy < 5;
          const inRacks = gx < 2 && gy >= 6;
          let base;
          if (inCoffee && fMeta.num === 1) base = (gx + gy) % 2 ? "#5b6675" : "#526070";
          else if (inRacks) base = (gx + gy) % 2 ? "#2d3b4d" : "#253141";
          else base = (gx + gy) % 2 ? fMeta.floorA : fMeta.floorB;
          poly(c, tile(gx, gy), base, "rgba(0,0,0,0.12)", 0.5);
          if (fMeta.num === 1 && !inCoffee && !inRacks) {
            for (let k = 1; k < 4; k++) {
              const a = iso(gx + k / 4, gy), b = iso(gx + k / 4, gy + 1);
              c.strokeStyle = "rgba(40,20,5,0.18)";
              c.lineWidth = 0.6;
              c.beginPath(); c.moveTo(a.x, a.y); c.lineTo(b.x, b.y); c.stroke();
            }
          }
        }
      }
      // Tapete circular central iluminado na cor do andar
      const mp = iso(MAESTRO.gx, MAESTRO.gy);
      const rug = c.createRadialGradient(mp.x, mp.y, 10, mp.x, mp.y, 120);
      rug.addColorStop(0, rgba(fMeta.accent, 0.34));
      rug.addColorStop(0.65, "rgba(14,42,72,0.86)");
      rug.addColorStop(1, "rgba(14,42,72,0)");
      c.fillStyle = rug;
      c.beginPath(); c.ellipse(mp.x, mp.y, 2.3 * 45.25, 2.3 * 22.63, 0, 0, Math.PI * 2); c.fill();
      c.strokeStyle = rgba(fMeta.accent, 0.62);
      c.lineWidth = 1.4;
      c.beginPath(); c.ellipse(mp.x, mp.y, 2.0 * 45.25, 2.0 * 22.63, 0, 0, Math.PI * 2); c.stroke();

      // Decoração temática específica por andar (2F Poliglota, 3F Negócios, 4F Lab Cyber, 5F Dallas/ADS, 6F Biblioteca)
      if (fMeta.num === 2) {
        [
          { gx: 0.5, gy: 1.2, col: "#22D3EE", lbl: "ANTIGRAVITY" },
          { gx: 2.5, gy: 1.2, col: "#A78BFA", lbl: "CLAUDE" },
          { gx: 0.5, gy: 3.1, col: "#FFB547", lbl: "MAESTRI" },
          { gx: 2.5, gy: 3.1, col: "#34F5A0", lbl: "MAUSBOT" },
        ].forEach((pod) => {
          poly(c, tile(pod.gx, pod.gy, 1.5, 1.3), rgba(pod.col, 0.20), rgba(pod.col, 0.78), 1);
          withFloor(c, pod.gx + 0.1, pod.gy + 0.8, () => {
            c.fillStyle = pod.col; c.font = "800 7px monospace"; c.fillText(pod.lbl, 0, 0);
          });
        });
      } else if (fMeta.num === 3) {
        poly(c, tile(0.5, 1.2, 3.8, 3.0), "rgba(255,181,71,0.16)", "#FFB547", 1.2);
        withFloor(c, 0.7, 2.8, () => {
          c.fillStyle = "#FFE4A8"; c.font = "800 8px monospace"; c.fillText("SHOPEE • ML • ROI", 0, 0);
        });
      } else if (fMeta.num === 4) {
        poly(c, tile(0.4, 0.8, 4.2, 3.8), "rgba(255,77,109,0.14)", "#FF4D6D", 1.2);
        withFloor(c, 0.6, 2.6, () => {
          c.fillStyle = "#FF8FA3"; c.font = "800 8px monospace"; c.fillText("WSL / DOCKER LAB", 0, 0);
        });
        poly(c, tile(4.4, 5.2, 2.8, 2.2), "rgba(52,245,160,0.20)", "#34F5A0", 1.2);
        poly(c, tile(10.2, 5.2, 2.8, 2.2), "rgba(255,77,109,0.22)", "#FF4D6D", 1.2);
      } else if (fMeta.num === 5) {
        // Estação 5F: Mapa Dallas/TX + Estudo ADS / Inglês
        poly(c, tile(0.5, 1.1, 3.8, 3.2), "rgba(56,189,248,0.18)", "#38BDF8", 1.2);
        withFloor(c, 0.7, 2.6, () => {
          c.fillStyle = "#BAE6FD"; c.font = "800 8px monospace"; c.fillText("DALLAS / TX • ADS", 0, 0);
        });
      } else if (fMeta.num === 6) {
        // Estantes iluminadas da Biblioteca Bíblica (66 livros) + Cofre HD D:\JARVIS_KB
        for (let bx = 0.6; bx <= 3.8; bx += 1.0) {
          drawBox(c, bx, 0.5, 0.72, 0.45, 0, 34, "#A78BFA", "#4c1d95", "#5b21b6", "rgba(255,181,71,0.55)");
        }
        poly(c, tile(0.5, 2.2, 3.8, 2.2), "rgba(167,139,250,0.20)", "#FFB547", 1.2);
        withFloor(c, 0.7, 3.4, () => {
          c.fillStyle = "#FDE68A"; c.font = "800 8px sans-serif"; c.fillText("66 LIVROS • D:\\JARVIS_KB", 0, 0);
        });
      }

      // Tapetes sob estações do andar ativo
      const fStations = getFloorStations(fMeta.num);
      fStations.forEach((s) => {
        poly(c, tile(s.gx - 0.15, s.gy - 0.1, DESK_W + 0.3, 1.75), rgba(s.accent, 0.15), rgba(s.accent, 0.42), 0.85);
      });
      // Cabos de rede do roteador até as estações do andar
      const rp = iso(ROUTER_POS.gx + 0.5, ROUTER_POS.gy + 0.6);
      c.setLineDash([3, 3]);
      c.strokeStyle = rgba(fMeta.accent, 0.28);
      c.lineWidth = 1;
      fStations.forEach((s) => {
        const dp = iso(s.gx + 0.7, s.gy + 0.1);
        c.beginPath(); c.moveTo(rp.x, rp.y); c.lineTo(dp.x, dp.y); c.stroke();
      });
      c.setLineDash([]);
      // Rótulos de zona pintados no piso
      c.font = "700 9px 'Segoe UI', sans-serif";
      c.textAlign = "left";
      c.textBaseline = "middle";
      fStations.forEach((s) => {
        withFloor(c, s.gx, s.gy + 1.62, () => {
          c.fillStyle = rgba(s.accent, 0.92);
          c.fillText(s.zone, 0, 0);
        });
      });
      withFloor(c, 0.4, 4.3, () => { c.fillStyle = rgba(fMeta.accent2, 0.92); c.fillText(fMeta.propsLabel, 0, 0); });

      // 4) Paredes de fundo (em corte), janelas, rodapé e cap iluminado na cor do andar
      const wallR = sky.night ? fMeta.wallNight : fMeta.wallDay;
      const wallL = shade(wallR, -0.10);
      poly(c, planeGy(0, GX, 0, 0, WALL_H), wallR, null);
      poly(c, planeGx(0, 0, GY, 0, WALL_H), wallL, null);
      // Faixa de destaque neon do andar (sanca iluminada)
      poly(c, planeGy(0, GX, 0, WALL_H - 10, WALL_H - 5), rgba(fMeta.accent, 0.55), null);
      poly(c, planeGx(0, 0, GY, WALL_H - 10, WALL_H - 5), rgba(fMeta.accent2, 0.48), null);
      // Rodapé
      poly(c, planeGy(0, GX, 0, 0, 5), "#3b3026", null);
      poly(c, planeGx(0, 0, GY, 0, 5), "#2f261e", null);
      // Janelas
      const winR = [[4.0, 5.6], [11.4, 13.8]];
      const winL = [[1.0, 2.9], [7.2, 10.4]];
      winR.forEach(([a, b]) => drawWindowGy(c, a, b, 30, 86, sky));
      winL.forEach(([a, b]) => drawWindowGx(c, a, b, 44, 86, sky));
      // Placa do Andar no HQ
      withPlaneGy(c, 0.5, 0, WALL_H - 18, () => {
        c.font = "800 11px 'Segoe UI', sans-serif";
        c.fillStyle = sky.night ? fMeta.accent : "#0e4d64";
        c.fillText(fMeta.banner, 0, 10);
      });
      // Caixa de Elevador na parede esquerda (marcação do andar atual)
      poly(c, planeGx(0, 5.2, 6.5, 2, 64), "#1e293b", rgba(fMeta.accent, 0.8), 1.4);
      withPlaneGx(c, 0, 6.4, 58, () => {
        c.fillStyle = fMeta.accent;
        c.font = "800 8px monospace";
        c.fillText(`ELEV ${fMeta.code}`, 4, 10);
      });
      // Quadro de menu / informações
      withPlaneGy(c, 3.6, 0, 76, () => {
        c.fillStyle = "#1c1917"; roundRect(c, 0, 0, 34, 22, 2); c.fill();
        c.fillStyle = fMeta.accent2; c.font = "700 5px sans-serif";
        c.fillText(fMeta.code, 3, 6);
        c.fillStyle = "#e7e5e4";
        c.fillText(fMeta.num === 4 ? "127.0.0.1" : (fMeta.num === 5 ? "DALLAS" : (fMeta.num === 6 ? "66 LIVROS" : "HQ 6F")), 3, 14);
      });
      // Cap superior das paredes (espessura)
      poly(c, [iso(0, 0, WALL_H), iso(GX, 0, WALL_H), iso(GX, -0.18, WALL_H), iso(-0.18, -0.18, WALL_H), iso(-0.18, GY, WALL_H), iso(0, GY, WALL_H)], "#2b2f36", null);
      poly(c, planeGy(-0.18, 0, GY, 0, WALL_H), "#23272d", null);
      poly(c, planeGx(GX, -0.18, 0, 0, WALL_H), "#1d2025", null);
    }

    function drawWindowGy(c, gx0, gx1, z0, z1, sky) {
      const pts = planeGy(gx0, gx1, 0, z0, z1);
      const g = c.createLinearGradient(pts[0].x, pts[0].y, pts[3].x, pts[3].y);
      g.addColorStop(0, sky.top); g.addColorStop(1, sky.bottom);
      poly(c, pts, g, "#3f3f46", 2.2);
      if (sky.night) drawStars(c, pts);
      else drawCloudHint(c, gx0, gx1, z1);
      const mid = (gx0 + gx1) / 2;
      const a = iso(mid, 0, z1), b = iso(mid, 0, z0);
      c.strokeStyle = "#3f3f46"; c.lineWidth = 1.6; c.beginPath(); c.moveTo(a.x, a.y); c.lineTo(b.x, b.y); c.stroke();
      poly(c, planeGy(gx0 - 0.05, gx1 + 0.05, 0, z0 - 3, z0), "#a8a29e", null);
    }
    function drawWindowGx(c, gy0, gy1, z0, z1, sky) {
      const pts = planeGx(0, gy0, gy1, z0, z1);
      const g = c.createLinearGradient(pts[0].x, pts[0].y, pts[3].x, pts[3].y);
      g.addColorStop(0, sky.top); g.addColorStop(1, sky.bottom);
      poly(c, pts, g, "#3f3f46", 2.2);
      if (sky.night) drawStars(c, pts);
      const mid = (gy0 + gy1) / 2;
      const a = iso(0, mid, z1), b = iso(0, mid, z0);
      c.strokeStyle = "#3f3f46"; c.lineWidth = 1.6; c.beginPath(); c.moveTo(a.x, a.y); c.lineTo(b.x, b.y); c.stroke();
      poly(c, planeGx(0, gy0 - 0.05, gy1 + 0.05, z0 - 3, z0), "#a8a29e", null);
    }
    function drawStars(c, pts) {
      const minX = Math.min(...pts.map((p) => p.x)), maxX = Math.max(...pts.map((p) => p.x));
      const minY = Math.min(...pts.map((p) => p.y)), maxY = Math.max(...pts.map((p) => p.y));
      c.save();
      c.beginPath(); pts.forEach((p, i) => (i ? c.lineTo(p.x, p.y) : c.moveTo(p.x, p.y))); c.closePath(); c.clip();
      c.fillStyle = "rgba(255,255,255,0.85)";
      for (let i = 0; i < 14; i++) {
        const hx = hashStr(`s${i}${minX}`), x = minX + (hx % 1000) / 1000 * (maxX - minX);
        const y = minY + ((hx >> 10) % 1000) / 1000 * (maxY - minY);
        c.fillRect(x, y, 1.1, 1.1);
      }
      c.restore();
    }
    function drawCloudHint(c, gx0, gx1, z1) {
      const p = iso(gx0 + (gx1 - gx0) * 0.35, 0, z1 - 14);
      c.fillStyle = "rgba(255,255,255,0.75)";
      c.beginPath(); c.ellipse(p.x, p.y, 9, 4, 0.46, 0, Math.PI * 2); c.fill();
      c.beginPath(); c.ellipse(p.x + 7, p.y + 1, 7, 3.4, 0.46, 0, Math.PI * 2); c.fill();
    }
    function drawTree(c, gx, gy, s, sway, night) {
      const p = iso(gx, gy);
      c.fillStyle = "rgba(0,0,0,0.22)";
      c.beginPath(); c.ellipse(p.x + 6, p.y + 2, 24 * s, 11 * s, 0, 0, Math.PI * 2); c.fill();
      c.fillStyle = "#6b4423";
      c.fillRect(p.x - 3 * s, p.y - 34 * s, 6 * s, 34 * s);
      const greens = night ? ["#1e4d2b", "#24603a", "#2c6e3f"] : ["#2f6b2f", "#3d8b3d", "#4caf50"];
      const blobs = [[0, -58, 22], [-14, -46, 16], [14, -46, 16], [-6, -72, 14], [8, -66, 13]];
      blobs.forEach(([dx, dy, r], i) => {
        c.fillStyle = greens[i % 3];
        c.beginPath(); c.arc(p.x + (dx + sway * (i % 2 ? 1 : -1)) * s, p.y + dy * s, r * s, 0, Math.PI * 2); c.fill();
      });
      c.fillStyle = "rgba(255,255,255,0.10)";
      c.beginPath(); c.arc(p.x - 6 * s, p.y - 64 * s, 8 * s, 0, Math.PI * 2); c.fill();
    }

    // ---------------------------------------------------------------- Mobília dinâmica
    function stationStateOf(st) {
      const av = stationOwner.get(st.key);
      return av ? (av.desk.state || "idle") : "vacant";
    }

    function drawMonitorScreen(c, gx0, gy, zTop, wTiles, hZ, state, accent, seed) {
      const quad = planeGy(gx0, gx0 + wTiles, gy, zTop - hZ, zTop);
      poly(c, planeGy(gx0 - 0.03, gx0 + wTiles + 0.03, gy - 0.02, zTop - hZ - 2, zTop + 2), "#0b0f17", null);
      const on = state !== "vacant";
      let fill = "#0b1220";
      if (on) {
        if (state === "failed") fill = "#3b0a10";
        else if (state === "delivered") fill = "#052e22";
        else if (state === "review") fill = "#2e2405";
        else if (state === "idle") fill = "#0c1a2e";
        else fill = "#06263a";
      }
      poly(c, quad, fill, null);
      if (!on) return;
      const wPx = wTiles * 32;
      withPlaneGy(c, gx0, gy, zTop, () => {
        c.save();
        c.beginPath(); c.rect(0, 0, wPx, hZ); c.clip();
        if (state === "running" || state === "delegated" || state === "queued") {
          const scroll = (animTime * 14 + seed * 7) % 6;
          for (let i = 0; i < 6; i++) {
            const y = 2 + i * 3 - scroll * 0.5;
            const len = 6 + ((seed * 13 + i * 7) % 11);
            c.fillStyle = i % 3 === 0 ? accent : (i % 3 === 1 ? "#a7f3d0" : "#93c5fd");
            c.globalAlpha = 0.85;
            c.fillRect(2 + (i % 2) * 3, y, len, 1.3);
          }
          c.globalAlpha = 1;
        } else if (state === "delivered") {
          c.strokeStyle = "#10f5a8"; c.lineWidth = 1.6;
          c.beginPath(); c.moveTo(wPx * 0.32, hZ * 0.55); c.lineTo(wPx * 0.45, hZ * 0.72); c.lineTo(wPx * 0.7, hZ * 0.3); c.stroke();
        } else if (state === "failed") {
          c.fillStyle = "#ff4757"; c.font = "800 9px sans-serif"; c.fillText("!", wPx * 0.45, hZ * 0.78);
        } else if (state === "review") {
          c.fillStyle = "#facc15"; c.font = "800 6px sans-serif"; c.fillText("QA", wPx * 0.3, hZ * 0.7);
        } else {
          const t = (animTime * 0.4 + seed) % 1;
          c.fillStyle = rgba(accent, 0.55);
          c.beginPath(); c.arc(wPx * (0.2 + 0.6 * t), hZ * 0.5, 2, 0, Math.PI * 2); c.fill();
        }
        c.restore();
      });
    }

    function drawDesk(c, st, idx) {
      const state = stationStateOf(st);
      const { gx, gy } = st;
      // pernas metálicas + tampo
      [[gx + 0.06, gy + 0.06], [gx + DESK_W - 0.14, gy + 0.06], [gx + 0.06, gy + DESK_D - 0.14], [gx + DESK_W - 0.14, gy + DESK_D - 0.14]].forEach(([lx, ly]) => {
        drawBox(c, lx, ly, 0.08, 0.08, 0, DESK_H - 3, "#9ca3af", "#6b7280", "#4b5563");
      });
      drawBox(c, gx, gy, DESK_W, DESK_D, DESK_H - 3, 3, "#f1efe9", "#c9c5bb", "#b3aea3", "rgba(0,0,0,0.12)");
      poly(c, tile(gx + 0.02, gy + 0.6, DESK_W - 0.04, 0.06, DESK_H + 0.01), rgba(st.accent, 0.9), null);
      // teclado, mouse, caneca
      drawBox(c, gx + 0.45, gy + 0.42, 0.5, 0.16, DESK_H, 1.2, "#1f2937", "#111827", "#0b0f17");
      drawBox(c, gx + 1.06, gy + 0.46, 0.08, 0.1, DESK_H, 1.2, "#374151", "#1f2937", "#111827");
      if (idx % 2 === 0) drawCylinder(c, gx + 0.2, gy + 0.5, 0.07, DESK_H, 5, "#3b2414", "#f8fafc");
      // monitores (dois, virados para +gy)
      const zTop = DESK_H + 26;
      [[gx + 0.18, 0.55], [gx + 0.76, 0.5]].forEach(([mx, mw], k) => {
        drawBox(c, mx + mw / 2 - 0.03, gy + 0.16, 0.06, 0.06, DESK_H, 8, "#374151", "#1f2937", "#111827");
        drawMonitorScreen(c, mx, gy + 0.18, zTop, mw, 16, state, st.accent, idx * 3 + k);
      });
    }
    function drawChairSeat(c, st) {
      const sx = st.gx + 0.7, sy = st.gy + 1.2;
      drawBox(c, sx - 0.04, sy - 0.04, 0.08, 0.08, 0, 8, "#4b5563", "#374151", "#1f2937");
      drawBox(c, sx - 0.24, sy - 0.22, 0.48, 0.44, 8, 3, "#1f2937", "#111827", "#0b0f17");
    }
    function drawChairBack(c, st) {
      const sx = st.gx + 0.7, sy = st.gy + 1.2;
      const pts = planeGy(sx - 0.24, sx + 0.24, sy + 0.24, 11, 27);
      poly(c, pts, "#111827", rgba(st.accent, 0.7), 0.8);
      poly(c, planeGy(sx - 0.2, sx + 0.2, sy + 0.245, 20, 22), rgba(st.accent, 0.85), null);
    }

    function drawMaestro(c) {
      const snap = lastSnapshot || {};
      const activeN = snap.active_count || 0;
      drawCylinder(c, MAESTRO.gx, MAESTRO.gy, 0.95, 0, 14, "#0f2a44", "#0b1d30", "rgba(0,229,255,0.65)");
      drawCylinder(c, MAESTRO.gx, MAESTRO.gy, 0.75, 14, 2, "#0b3a5a", "#0b1d30", "rgba(0,229,255,0.9)");
      const p = iso(MAESTRO.gx, MAESTRO.gy, 16);
      // cone holográfico
      const cone = c.createLinearGradient(p.x, p.y, p.x, p.y - 86);
      cone.addColorStop(0, `rgba(0,229,255,${0.32 + activeN * 0.04})`);
      cone.addColorStop(1, "rgba(0,229,255,0)");
      c.fillStyle = cone;
      c.beginPath(); c.moveTo(p.x - 30, p.y); c.lineTo(p.x + 30, p.y); c.lineTo(p.x + 46, p.y - 86); c.lineTo(p.x - 46, p.y - 86); c.closePath(); c.fill();
      // anéis girando
      for (let i = 0; i < 3; i++) {
        const z = 30 + i * 18 + Math.sin(animTime * 1.5 + i) * 3;
        const q = iso(MAESTRO.gx, MAESTRO.gy, z);
        c.strokeStyle = i === 1 ? "rgba(255,190,59,0.8)" : "rgba(0,229,255,0.75)";
        c.lineWidth = 1.4;
        c.beginPath();
        c.ellipse(q.x, q.y, 32 - i * 5, 15 - i * 2.4, 0, animTime * (1 + i * 0.4), animTime * (1 + i * 0.4) + Math.PI * 1.5);
        c.stroke();
      }
      const core = iso(MAESTRO.gx, MAESTRO.gy, 52);
      const glow = c.createRadialGradient(core.x, core.y, 1, core.x, core.y, 16);
      glow.addColorStop(0, "rgba(255,255,255,0.95)");
      glow.addColorStop(0.4, "rgba(0,229,255,0.75)");
      glow.addColorStop(1, "rgba(0,229,255,0)");
      c.fillStyle = glow;
      c.beginPath(); c.arc(core.x, core.y, 16, 0, Math.PI * 2); c.fill();
    }

    function drawRack(c, gy, i) {
      drawBox(c, 0.18, gy, 0.75, 0.8, 0, 64, "#1f2937", "#111827", "#0b0f17", "rgba(56,189,248,0.25)");
      for (let r = 0; r < 7; r++) {
        const z = 8 + r * 8;
        poly(c, planeGx(0.93, gy + 0.08, gy + 0.72, z, z + 5), "#0b0f17", null);
        for (let l = 0; l < 4; l++) {
          const on = Math.sin(animTime * (3 + l) + r * 1.7 + i * 2.3 + l) > 0.1;
          const lp = iso(0.93, gy + 0.62 - l * 0.12, z + 2.5);
          c.fillStyle = on ? (l === 3 ? "#f59e0b" : "#22d3ee") : "#0f3b4a";
          c.fillRect(lp.x - 0.8, lp.y - 0.8, 1.8, 1.8);
        }
      }
    }

    function drawCoffeeCounter(c) {
      drawBox(c, 1.0, 0.3, 2.6, 0.72, 0, 22, "#e7e5e4", "#57412f", "#4a3628", "rgba(0,0,0,0.15)");
      poly(c, planeGy(1.0, 3.6, 1.02, 4, 18), "#6b4f3a", null);
      // cafeteira
      drawBox(c, 1.2, 0.38, 0.5, 0.42, 22, 20, "#d1d5db", "#9ca3af", "#6b7280", "rgba(0,0,0,0.2)");
      const led = iso(1.7, 0.6, 36);
      c.fillStyle = Math.sin(animTime * 4) > 0 ? "#ef4444" : "#7f1d1d";
      c.beginPath(); c.arc(led.x, led.y, 1.4, 0, Math.PI * 2); c.fill();
      drawCylinder(c, 1.48, 0.86, 0.07, 22, 5, "#3b2414", "#ffffff");
      // vapor
      const sp = iso(1.48, 0.86, 28);
      c.strokeStyle = "rgba(255,255,255,0.55)";
      c.lineWidth = 1.2;
      for (let k = 0; k < 2; k++) {
        c.beginPath();
        for (let t = 0; t <= 1; t += 0.1) {
          const y = sp.y - t * 18;
          const x = sp.x + k * 3 + Math.sin(t * 8 + animTime * 3 + k) * 2.2;
          if (t === 0) c.moveTo(x, y); else c.lineTo(x, y);
        }
        c.stroke();
      }
      // xícaras e cesta de pães
      drawCylinder(c, 2.3, 0.62, 0.07, 22, 4, "#3b2414", "#f8fafc");
      drawCylinder(c, 2.55, 0.62, 0.07, 22, 4, "#3b2414", "#f8fafc");
      drawCylinder(c, 3.15, 0.62, 0.18, 22, 4, "#fbbf24", "#92400e");
    }
    function drawCoffeeTable(c, t) {
      drawCylinder(c, t.gx, t.gy, 0.06, 0, 14, "#4b5563", "#374151");
      drawCylinder(c, t.gx, t.gy, 0.32, 14, 2, "#f5f5f4", "#a8a29e", "rgba(0,0,0,0.15)");
      drawCylinder(c, t.gx + 0.08, t.gy - 0.05, 0.05, 16, 3, "#3b2414", "#ffffff");
    }
    function drawSofa(c) {
      drawBox(c, 0.25, 4.2, 0.85, 1.8, 0, 10, "#475569", "#334155", "#1e293b");
      drawBox(c, 0.12, 4.2, 0.28, 1.8, 10, 14, "#3f4b5e", "#334155", "#1e293b");
      drawBox(c, 0.25, 4.05, 0.85, 0.2, 10, 8, "#3f4b5e", "#334155", "#1e293b");
      drawBox(c, 0.25, 5.95, 0.85, 0.2, 10, 8, "#3f4b5e", "#334155", "#1e293b");
      drawBox(c, 0.45, 4.35, 0.6, 0.7, 10, 3, "#0ea5e9", "#0284c7", "#0369a1");
      drawBox(c, 0.45, 5.15, 0.6, 0.7, 10, 3, "#f59e0b", "#d97706", "#b45309");
    }
    function drawPlant(c, p) {
      drawCylinder(c, p.gx, p.gy, 0.2, 0, 12, "#7c4a1e", "#a16207");
      const q = iso(p.gx, p.gy, 12);
      const leaves = ["#15803d", "#16a34a", "#22c55e"];
      for (let i = 0; i < 7; i++) {
        const ang = (i / 7) * Math.PI * 2 + Math.sin(animTime * 0.8 + p.gx) * 0.05;
        c.fillStyle = leaves[i % 3];
        c.beginPath();
        c.ellipse(q.x + Math.cos(ang) * 6, q.y - 10 + Math.sin(ang) * 3, 4.2, 9, ang, 0, Math.PI * 2);
        c.fill();
      }
    }
    function drawRouter(c) {
      const tel = (typeof getTelemetry === "function" ? getTelemetry() : null) || {};
      const online = tel.online !== false;
      drawBox(c, ROUTER_POS.gx, ROUTER_POS.gy, 1.0, 0.55, 0, 20, "#e5e7eb", "#9ca3af", "#6b7280", "rgba(0,0,0,0.15)");
      drawBox(c, ROUTER_POS.gx + 0.18, ROUTER_POS.gy + 0.1, 0.6, 0.32, 20, 5, "#111827", "#0b0f17", "#020617");
      [0.28, 0.68].forEach((dx) => {
        const a = iso(ROUTER_POS.gx + dx, ROUTER_POS.gy + 0.18, 25), b = iso(ROUTER_POS.gx + dx, ROUTER_POS.gy + 0.18, 40);
        c.strokeStyle = "#111827"; c.lineWidth = 1.4; c.beginPath(); c.moveTo(a.x, a.y); c.lineTo(b.x, b.y); c.stroke();
      });
      for (let l = 0; l < 4; l++) {
        const lp = iso(ROUTER_POS.gx + 0.28 + l * 0.12, ROUTER_POS.gy + 0.42, 23);
        const blink = Math.sin(animTime * (6 + l * 2) + l) > -0.2;
        c.fillStyle = online ? (blink ? "#22c55e" : "#14532d") : (l === 0 ? "#ef4444" : "#3f1d1d");
        c.fillRect(lp.x - 0.9, lp.y - 0.9, 1.8, 1.8);
      }
      if (online && quality > 0) {
        const wp = iso(ROUTER_POS.gx + 0.5, ROUTER_POS.gy + 0.2, 44);
        const ph = (animTime * 0.8) % 1;
        c.strokeStyle = `rgba(34,197,94,${0.6 * (1 - ph)})`;
        c.lineWidth = 1.2;
        c.beginPath(); c.arc(wp.x, wp.y, 4 + ph * 12, Math.PI * 1.15, Math.PI * 1.85); c.stroke();
      }
    }

    // Telões e TVs animadas nas paredes (dinâmicos, sempre atrás de tudo)
    function drawWallScreens(c) {
      const snap = lastSnapshot || {};
      const desks = snap.desks || [];
      const activeN = snap.active_count || 0;
      const deliveries = snap.total_deliveries || 0;
      const tel = (typeof getTelemetry === "function" ? getTelemetry() : null) || {};
      // Telão principal do Maestro (parede direita)
      const g0 = 6.4, g1 = 10.4, zT = 92, zB = 38;
      poly(c, planeGy(g0 - 0.1, g1 + 0.1, 0.02, zB - 4, zT + 4), "#0b0f17", null);
      poly(c, planeGy(g0, g1, 0.03, zB, zT), "#041627", null);
      const wPx = (g1 - g0) * 32, hPx = zT - zB;
      withPlaneGy(c, g0, 0.03, zT, () => {
        c.save();
        c.beginPath(); c.rect(0, 0, wPx, hPx); c.clip();
        c.fillStyle = "#67e8f9";
        c.font = "800 7px 'Segoe UI', sans-serif";
        c.fillText("J.A.R.V.I.S. MAESTRO // FLUXO AO VIVO", 4, 9);
        c.font = "600 5.5px monospace";
        c.fillStyle = "#fbbf24";
        c.fillText(`ATIVOS ${activeN}   ENTREGAS ${deliveries}   LINK ${tel.online === false ? "OFF" : (tel.latencyMs != null ? tel.latencyMs + "ms" : "OK")}`, 4, 17);
        const n = Math.max(1, desks.length);
        const bw = (wPx - 10) / n;
        desks.forEach((d, i) => {
          const base = Number(d.progress || 0) / 100;
          const wob = ACTIVE_STATES.has(d.state) ? (Math.sin(animTime * 3 + i) + 1) * 0.04 : 0;
          const hh = Math.max(2, (hPx - 30) * Math.min(1, base * 0.9 + wob + 0.06));
          c.fillStyle = STATE_COLORS[d.state] || "#38bdf8";
          c.fillRect(5 + i * bw + 1, hPx - 4 - hh, Math.max(2, bw - 3), hh);
          c.fillStyle = "rgba(255,255,255,0.55)";
          c.font = "600 3.6px monospace";
          c.fillText(String(d.agent_name || "").slice(0, 4).toUpperCase(), 5 + i * bw + 1, hPx - 1);
        });
        // linha de varredura
        const sy = (animTime * 18) % hPx;
        c.fillStyle = "rgba(103,232,249,0.08)";
        c.fillRect(0, sy, wPx, 3);
        c.restore();
      });
      // TV parede esquerda: gráfico de linha (entregas/eventos)
      const l0 = 3.4, l1 = 6.6, lzT = 84, lzB = 44;
      poly(c, planeGx(0.02, l0 - 0.08, l1 + 0.08, lzB - 3, lzT + 3), "#0b0f17", null);
      poly(c, planeGx(0.03, l0, l1, lzB, lzT), "#06121f", null);
      const lw = (l1 - l0) * 32, lh = lzT - lzB;
      withPlaneGx(c, 0.03, l1, lzT, () => {
        c.save();
        c.beginPath(); c.rect(0, 0, lw, lh); c.clip();
        c.fillStyle = "#a7f3d0"; c.font = "700 5.5px 'Segoe UI', sans-serif";
        c.fillText("PERFORMANCE // TEMPO REAL", 3, 7);
        c.strokeStyle = "#10f5a8"; c.lineWidth = 1.1;
        c.beginPath();
        for (let i = 0; i <= 24; i++) {
          const x = 3 + (i / 24) * (lw - 6);
          const y = lh - 6 - (Math.sin(i * 0.6 + animTime * 0.9) * 0.3 + 0.5 + (activeN * 0.05)) * (lh - 18);
          if (i === 0) c.moveTo(x, y); else c.lineTo(x, y);
        }
        c.stroke();
        c.strokeStyle = "#fbbf24"; c.lineWidth = 0.9;
        c.beginPath();
        for (let i = 0; i <= 24; i++) {
          const x = 3 + (i / 24) * (lw - 6);
          const y = lh - 6 - (Math.cos(i * 0.45 + animTime * 0.6) * 0.22 + 0.35) * (lh - 18);
          if (i === 0) c.moveTo(x, y); else c.lineTo(x, y);
        }
        c.stroke();
        c.restore();
      });
      // TV pequena do café
      poly(c, planeGy(1.35, 3.25, 0.03, 52, 74), "#0b0f17", null);
      withPlaneGy(c, 1.45, 0.04, 72, () => {
        c.fillStyle = "#1e1b4b"; c.fillRect(0, 0, 57, 18);
        c.fillStyle = "#fde68a"; c.font = "700 5px sans-serif";
        const clock = new Date().toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
        c.fillText(`☕ CAFÉ ONLINE  ${clock}`, 3, 11);
      });
    }

    // ---------------------------------------------------------------- Avatares
    function getStationFor(name, idx) {
      const key = String(name || "").toLowerCase();
      if (STATION_MAP[key]) return STATION_MAP[key];
      const used = new Set(Array.from(avatars.values()).filter((a) => a.name !== key).map((a) => a.station?.key));
      const free = EXTRA_STATIONS.find((s) => !used.has(s.key));
      return free || EXTRA_STATIONS[idx % EXTRA_STATIONS.length];
    }
    function seatOf(st) { return { gx: st.gx + 0.7, gy: st.gy + 1.2 }; }

    function setTarget(av, gx, gy, mode) {
      if (Math.hypot(av.goal.gx - gx, av.goal.gy - gy) < 0.05 && av.goalMode === mode) return;
      av.goal = { gx, gy };
      av.goalMode = mode;
      av.path = findPath(av.gx, av.gy, gx, gy);
    }
    function say(av, text, dur = 5) {
      av.speech = String(text || "").slice(0, 38);
      av.speechUntil = animTime + dur;
    }

    function syncAvatars(desks) {
      const floorDesks = (desks || []).filter((desk) => {
        const key = String(desk.agent_name || "").toLowerCase();
        const stFloor = Number(desk.floor || STATION_MAP[key]?.floor || 1);
        return stFloor === activeFloor;
      });
      const seen = new Set();
      floorDesks.forEach((desk, idx) => {
        const name = String(desk.agent_name || "").toLowerCase();
        if (!name) return;
        seen.add(name);
        let av = avatars.get(name);
        if (!av) {
          const st = getStationFor(name, idx);
          const seat = seatOf(st);
          const hsh = hashStr(name);
          av = {
            name,
            station: st,
            gx: seat.gx,
            gy: seat.gy,
            goal: { gx: seat.gx, gy: seat.gy },
            goalMode: "seat",
            path: [],
            walkPhase: idx * 0.9,
            dirX: 0,
            dirY: 1,
            isMoving: false,
            idleWanderAt: animTime + 1.4 + (idx % 4) * 1.1,
            speech: idx === 0 ? (getFloorMeta(activeFloor)?.greeting || "") : "",
            speechUntil: idx === 0 ? animTime + 4.5 : 0,
            lastState: "",
            stateSince: animTime,
            skin: SKIN[hsh % SKIN.length],
            hair: HAIR[(hsh >> 3) % HAIR.length],
            pants: PANTS[(hsh >> 6) % PANTS.length],
            hairStyle: (hsh >> 9) % 3,
            desk,
          };
          avatars.set(name, av);
          stationOwner.set(st.key, av);
        }
        av.desk = desk;
        const state = desk.state || "idle";
        const st = av.station;
        if (state !== av.lastState) {
          av.lastState = state;
          av.stateSince = animTime;
          if (state === "queued" || state === "delegated") say(av, "Pegando briefing com o Maestro...", 5);
          else if (state === "running") say(av, desk.detail || desk.current_goal || "Executando tarefa...", 7);
          else if (state === "review") say(av, "Levando para revisão QA...", 5.5);
          else if (state === "delivered") say(av, "Entrega concluída! ✓", 6);
          else if (state === "failed") say(av, "Alerta na execução!", 7);
        }
        const seat = seatOf(st);
        if (state === "queued" || state === "delegated") {
          const ang = (idx / Math.max(1, desks.length)) * Math.PI * 2 + 0.4;
          setTarget(av, MAESTRO.gx + Math.cos(ang) * 1.7, MAESTRO.gy + Math.sin(ang) * 1.7, "maestro");
        } else if (state === "review") {
          if (name === "qa_revisor") setTarget(av, seat.gx, seat.gy, "seat");
          else {
            const qa = STATION_MAP.qa_revisor;
            const off = (hashStr(name) % 3) * 0.45;
            setTarget(av, qa.gx - 0.35 - off, qa.gy + 1.45, "qa");
          }
        } else if (state === "running" || state === "delivered" || state === "failed") {
          setTarget(av, seat.gx, seat.gy, "seat");
        } else if (animTime >= av.idleWanderAt) {
          av.idleWanderAt = animTime + 4.5 + Math.random() * 5.5;
          const roll = Math.random();
          if (roll < 0.48) {
            const spot = COFFEE_SPOTS[Math.floor(Math.random() * COFFEE_SPOTS.length)];
            setTarget(av, spot.gx, spot.gy, "coffee");
          } else if (roll < 0.72) {
            const ang = (idx / Math.max(1, floorDesks.length)) * Math.PI * 2 + animTime * 0.3;
            setTarget(av, MAESTRO.gx + Math.cos(ang) * 1.65, MAESTRO.gy + Math.sin(ang) * 1.65, "maestro");
            if (animTime > av.speechUntil) say(av, "Sincronizando com o Maestro", 3.2);
          } else {
            setTarget(av, seat.gx, seat.gy, "seat");
          }
        }
      });
      for (const k of Array.from(avatars.keys())) {
        if (!seen.has(k)) {
          const av = avatars.get(k);
          if (av?.station) stationOwner.delete(av.station.key);
          avatars.delete(k);
        }
      }
    }

    function updateSimulation(dt) {
      animTime += dt;
      if (floorTransProgress < 1.0) {
        floorTransProgress = Math.min(1.0, floorTransProgress + dt * 2.5);
      }
      camZoom += (targetZoom - camZoom) * Math.min(1, dt * 8);
      const snap = typeof getOfficeSnapshot === "function" ? getOfficeSnapshot() : null;
      lastSnapshot = snap || lastSnapshot;
      syncAvatars((lastSnapshot && lastSnapshot.desks) || []);

      const coffeeCrowd = [];
      avatars.forEach((av) => {
        const wp = av.path[0];
        if (wp) {
          const dx = wp.gx - av.gx, dy = wp.gy - av.gy;
          const dist = Math.hypot(dx, dy);
          const speed = av.desk.state === "idle" ? 1.25 : 2.4;
          if (dist < 0.06) {
            av.path.shift();
          } else {
            const step = Math.min(dist, speed * dt);
            av.gx += (dx / dist) * step;
            av.gy += (dy / dist) * step;
            av.dirX = dx / dist;
            av.dirY = dy / dist;
            av.walkPhase += dt * 11;
          }
          av.isMoving = true;
        } else {
          av.isMoving = false;
        }
        av.seated = !av.isMoving && av.goalMode === "seat";
        av.atCoffee = !av.isMoving && av.goalMode === "coffee";
        if (av.atCoffee) coffeeCrowd.push(av);

        if (quality > 0 && av.seated && av.desk.state === "running" && Math.random() < dt * (quality === 2 ? 6 : 2.5) && particles.length < 70) {
          const p = iso(av.station.gx + 0.7, av.station.gy + 0.2, DESK_H + 28);
          particles.push({ x: p.x + (Math.random() - 0.5) * 22, y: p.y, vy: -(14 + Math.random() * 16), life: 1, color: av.station.accent });
        }
      });
      // Conversa espontânea no café
      if (coffeeCrowd.length >= 2 && Math.random() < dt * 0.35) {
        const speaker = coffeeCrowd[Math.floor(Math.random() * coffeeCrowd.length)];
        if (animTime > speaker.speechUntil) say(speaker, COFFEE_CHATTER[Math.floor(Math.random() * COFFEE_CHATTER.length)], 3.5);
      }
      for (let i = particles.length - 1; i >= 0; i--) {
        const p = particles[i];
        p.y += p.vy * dt;
        p.life -= dt * 1.1;
        if (p.life <= 0) particles.splice(i, 1);
      }
    }

    function drawAvatarBody(c, av) {
      const st = av.desk.state || "idle";
      const accent = av.station.accent;
      const shirt = av.station.shirt;
      const p = iso(av.gx, av.gy);
      const seatedLift = av.seated ? 11 : 0;
      const facingFront = av.isMoving ? (av.dirX + av.dirY) > -0.1 : !av.seated;
      const isHover = hovered && hovered.kind === "agent" && hovered.name === av.name;

      // sombra + anel de estado
      c.fillStyle = "rgba(0,0,0,0.28)";
      c.beginPath(); c.ellipse(p.x, p.y, 10, 4.6, 0, 0, Math.PI * 2); c.fill();
      const ringCol = STATE_COLORS[st] || "#38bdf8";
      const pulse = ACTIVE_STATES.has(st) ? 1 + Math.sin(animTime * 5) * 0.12 : 1;
      c.strokeStyle = ringCol;
      c.globalAlpha = isHover ? 1 : 0.8;
      c.lineWidth = isHover ? 2.2 : 1.5;
      c.beginPath(); c.ellipse(p.x, p.y, 13 * pulse, 6 * pulse, 0, 0, Math.PI * 2); c.stroke();
      c.globalAlpha = 1;

      const baseY = p.y - seatedLift;
      // pernas
      if (!av.seated) {
        const sw = av.isMoving ? Math.sin(av.walkPhase) * 3 : 0;
        c.fillStyle = av.pants;
        roundRect(c, p.x - 5.5, baseY - 14 + Math.max(0, sw) * 0.3, 4.4, 14 - Math.max(0, sw) * 0.3, 1.6); c.fill();
        roundRect(c, p.x + 1.1, baseY - 14 + Math.max(0, -sw) * 0.3, 4.4, 14 - Math.max(0, -sw) * 0.3, 1.6); c.fill();
        c.fillStyle = "#111827";
        c.beginPath(); c.ellipse(p.x - 3.3 + sw * 0.4, baseY, 3, 1.6, 0, 0, Math.PI * 2); c.fill();
        c.beginPath(); c.ellipse(p.x + 3.3 - sw * 0.4, baseY, 3, 1.6, 0, 0, Math.PI * 2); c.fill();
      } else {
        c.fillStyle = av.pants;
        roundRect(c, p.x - 6, baseY - 4, 12, 5, 2); c.fill();
      }
      // tronco
      const tg = c.createLinearGradient(p.x - 8, 0, p.x + 8, 0);
      tg.addColorStop(0, shade(shirt, 0.18));
      tg.addColorStop(1, shade(shirt, -0.25));
      c.fillStyle = tg;
      roundRect(c, p.x - 7.5, baseY - 31, 15, 18, 5); c.fill();
      c.fillStyle = rgba(accent, 0.95);
      c.fillRect(p.x - 7.5, baseY - 18, 15, 2);
      if (facingFront) {
        c.fillStyle = "#f8fafc";
        c.beginPath(); c.moveTo(p.x - 3, baseY - 31); c.lineTo(p.x, baseY - 27); c.lineTo(p.x + 3, baseY - 31); c.closePath(); c.fill();
        c.fillStyle = "#0f172a";
        c.fillRect(p.x + 2, baseY - 26, 3.5, 4.5);
        c.fillStyle = accent;
        c.fillRect(p.x + 2.6, baseY - 25.4, 2.3, 1.2);
      }
      // braços
      c.strokeStyle = shade(shirt, -0.1);
      c.lineCap = "round";
      c.lineWidth = 3.4;
      const typing = av.seated && st === "running";
      if (typing || (av.seated && st !== "idle")) {
        const j = typing ? Math.sin(animTime * 22) * 1.3 : 0;
        c.beginPath(); c.moveTo(p.x - 7, baseY - 27); c.lineTo(p.x - 5, baseY - 33 + j); c.stroke();
        c.beginPath(); c.moveTo(p.x + 7, baseY - 27); c.lineTo(p.x + 5, baseY - 33 - j); c.stroke();
      } else {
        const sw = av.isMoving ? Math.sin(av.walkPhase) * 3.5 : 0;
        c.beginPath(); c.moveTo(p.x - 7.5, baseY - 28); c.lineTo(p.x - 9 - sw * 0.3, baseY - 16 + sw); c.stroke();
        c.beginPath(); c.moveTo(p.x + 7.5, baseY - 28); c.lineTo(p.x + 9 + sw * 0.3, baseY - 16 - sw); c.stroke();
        c.fillStyle = av.skin;
        c.beginPath(); c.arc(p.x - 9 - sw * 0.3, baseY - 15.5 + sw, 1.8, 0, Math.PI * 2); c.fill();
        c.beginPath(); c.arc(p.x + 9 + sw * 0.3, baseY - 15.5 - sw, 1.8, 0, Math.PI * 2); c.fill();
        if (av.atCoffee) {
          c.fillStyle = "#f8fafc";
          roundRect(c, p.x + 8, baseY - 21, 4.5, 5, 1); c.fill();
          c.fillStyle = "#3b2414"; c.fillRect(p.x + 8.5, baseY - 20.6, 3.5, 1);
        }
      }
      c.lineCap = "butt";
      // cabeça
      const hy = baseY - 38;
      c.fillStyle = av.skin;
      c.beginPath(); c.arc(p.x, hy, 6.6, 0, Math.PI * 2); c.fill();
      c.fillStyle = av.hair;
      if (facingFront) {
        c.beginPath(); c.arc(p.x, hy - 1.2, 6.9, Math.PI * 1.02, Math.PI * 1.98); c.fill();
        if (av.hairStyle === 1) { c.fillRect(p.x - 6.9, hy - 2, 2.2, 7); c.fillRect(p.x + 4.7, hy - 2, 2.2, 7); }
        if (av.hairStyle === 2) { c.beginPath(); c.arc(p.x + 5, hy - 5, 3, 0, Math.PI * 2); c.fill(); }
        c.fillStyle = "#111827";
        const ex = av.isMoving ? av.dirX - av.dirY : 0;
        const blink = Math.sin(animTime * 1.3 + av.walkPhase) > 0.97;
        if (blink) {
          c.fillRect(p.x - 3.2 + ex, hy + 0.4, 2.2, 0.6);
          c.fillRect(p.x + 1.1 + ex, hy + 0.4, 2.2, 0.6);
        } else {
          c.beginPath(); c.arc(p.x - 2.2 + ex, hy + 0.6, 0.95, 0, Math.PI * 2); c.fill();
          c.beginPath(); c.arc(p.x + 2.2 + ex, hy + 0.6, 0.95, 0, Math.PI * 2); c.fill();
        }
        c.strokeStyle = st === "failed" ? "#7f1d1d" : "#7c2d12";
        c.lineWidth = 0.8;
        c.beginPath();
        if (st === "failed") c.arc(p.x + ex * 0.5, hy + 4.6, 1.6, Math.PI * 1.15, Math.PI * 1.85);
        else c.arc(p.x + ex * 0.5, hy + 2.6, 1.7, Math.PI * 0.15, Math.PI * 0.85);
        c.stroke();
      } else {
        c.beginPath(); c.arc(p.x, hy - 0.4, 6.9, 0, Math.PI * 2); c.fill();
        c.fillStyle = shade(av.hair, 0.15);
        c.beginPath(); c.arc(p.x - 2, hy - 3, 2.2, 0, Math.PI * 2); c.fill();
      }
      // headset quando executando/revisão
      if (st === "running" || st === "review") {
        c.strokeStyle = "#0f172a"; c.lineWidth = 1.3;
        c.beginPath(); c.arc(p.x, hy - 0.5, 7.6, Math.PI * 1.1, Math.PI * 1.9); c.stroke();
        c.fillStyle = accent;
        c.fillRect(p.x - 8.4, hy - 1.5, 2.4, 4);
        c.fillRect(p.x + 6, hy - 1.5, 2.4, 4);
      }
    }

    // ---------------------------------------------------------------- Render
    function collectDrawables() {
      const list = [];
      getFloorStations(activeFloor).forEach((st, idx) => {
        const seat = seatOf(st);
        list.push({ d: st.gx + st.gy + DESK_W / 2 + DESK_D / 2, fn: () => drawDesk(ctx, st, idx) });
        list.push({ d: seat.gx + seat.gy - 0.02, fn: () => drawChairSeat(ctx, st) });
        list.push({ d: seat.gx + seat.gy + 0.04, fn: () => drawChairBack(ctx, st) });
      });
      list.push({ d: MAESTRO.gx + MAESTRO.gy, fn: () => drawMaestro(ctx) });
      RACK_ROWS.forEach((gy, i) => list.push({ d: 0.55 + gy + 0.4, fn: () => drawRack(ctx, gy, i) }));
      list.push({ d: 2.3 + 0.66, fn: () => drawCoffeeCounter(ctx) });
      COFFEE_TABLES.forEach((t) => list.push({ d: t.gx + t.gy, fn: () => drawCoffeeTable(ctx, t) }));
      list.push({ d: 0.7 + 5.1, fn: () => drawSofa(ctx) });
      PLANTS.forEach((p) => list.push({ d: p.gx + p.gy, fn: () => drawPlant(ctx, p) }));
      list.push({ d: ROUTER_POS.gx + 0.5 + ROUTER_POS.gy + 0.3, fn: () => drawRouter(ctx) });
      const night = skyPalette(new Date().getHours()).night;
      TREES_FRONT.forEach((t) => list.push({ d: t.gx + t.gy, fn: () => drawTree(ctx, t.gx, t.gy, t.s, quality > 0 ? Math.sin(animTime * 0.9 + t.gx) * 1.2 : 0, night) }));
      avatars.forEach((av) => {
        const extra = av.seated ? 0.02 : 0;
        list.push({ d: av.gx + av.gy + extra, fn: () => drawAvatarBody(ctx, av) });
      });
      list.sort((a, b) => a.d - b.d);
      return list;
    }

    function drawFlows() {
      const qaAv = avatars.get("qa_revisor");
      const qaPt = qaAv ? iso(qaAv.gx, qaAv.gy, 24) : iso(STATION_MAP.qa_revisor.gx + 0.7, STATION_MAP.qa_revisor.gy + 1.2, 24);
      const maestroPt = iso(MAESTRO.gx, MAESTRO.gy, 52);
      avatars.forEach((av) => {
        const st = av.desk.state;
        if (!ACTIVE_STATES.has(st)) return;
        const from = iso(av.gx, av.gy, 24);
        const to = st === "review" && av.name !== "qa_revisor" ? qaPt : maestroPt;
        const col = STATE_COLORS[st] || "#00e5ff";
        ctx.save();
        ctx.strokeStyle = col;
        ctx.globalAlpha = 0.6;
        ctx.lineWidth = 1.6;
        ctx.setLineDash([5, 4]);
        ctx.lineDashOffset = -animTime * 18;
        const mx = (from.x + to.x) / 2, my = Math.min(from.y, to.y) - 30;
        ctx.beginPath(); ctx.moveTo(from.x, from.y); ctx.quadraticCurveTo(mx, my, to.x, to.y); ctx.stroke();
        ctx.setLineDash([]);
        const t = (animTime * 0.8 + hashStr(av.name) % 10 / 10) % 1;
        const bx = (1 - t) * (1 - t) * from.x + 2 * (1 - t) * t * mx + t * t * to.x;
        const by = (1 - t) * (1 - t) * from.y + 2 * (1 - t) * t * my + t * t * to.y;
        ctx.globalAlpha = 1;
        ctx.fillStyle = "#ffffff";
        ctx.shadowColor = col;
        ctx.shadowBlur = quality === 2 ? 8 : 0;
        ctx.beginPath(); ctx.arc(bx, by, 2.6, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      });
      particles.forEach((p) => {
        ctx.globalAlpha = Math.max(0, p.life);
        ctx.fillStyle = p.color;
        ctx.fillRect(p.x, p.y, 2.2, 2.2);
      });
      ctx.globalAlpha = 1;
    }

    function drawLighting(sky) {
      if (sky.tint) {
        ctx.fillStyle = sky.tint;
        ctx.fillRect(WB.x0, WB.y0, WB.w, WB.h);
      }
      if (quality < 2) return;
      ctx.save();
      ctx.globalCompositeOperation = "lighter";
      const lamp = (gx, gy, r, col, a) => {
        const p = iso(gx, gy);
        const g = ctx.createRadialGradient(p.x, p.y, 2, p.x, p.y, r);
        g.addColorStop(0, `rgba(${col},${a})`);
        g.addColorStop(1, `rgba(${col},0)`);
        ctx.fillStyle = g;
        ctx.beginPath(); ctx.ellipse(p.x, p.y, r, r * 0.5, 0, 0, Math.PI * 2); ctx.fill();
      };
      const warmA = sky.night ? 0.22 : 0.10;
      lamp(2.4, 2.2, 120, "255,196,120", warmA);
      lamp(MAESTRO.gx, MAESTRO.gy, 150, "0,229,255", 0.16 + Math.sin(animTime * 2) * 0.02);
      getFloorStations(activeFloor).forEach((st) => {
        const s = stationStateOf(st);
        if (s === "vacant") return;
        const col = s === "failed" ? "255,71,87" : (s === "delivered" ? "16,245,168" : hexToRgb(st.accent).join(","));
        lamp(st.gx + 0.7, st.gy + 0.6, s === "running" ? 70 : 46, col, s === "running" ? 0.2 : 0.08);
      });
      ctx.restore();
    }

    function drawScreenOverlays() {
      // Coordenadas de tela (texto nítido, tamanho constante)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const k = Math.max(0.8, Math.min(1.35, worldScale()));
      // Maestro + telão primeiro (agentes têm prioridade no clique, pois pickHit varre do fim)
      const mp = w2s(iso(MAESTRO.gx, MAESTRO.gy, 40));
      const tvp = w2s(iso(8.4, 0, 64));
      hitboxes = [
        { kind: "board", x: tvp.x, y: tvp.y, r: 60 * worldScale() },
        { kind: "maestro", x: mp.x, y: mp.y, r: 40 * worldScale() + 6 },
      ];
      const sorted = Array.from(avatars.values()).sort((a, b) => (a.gx + a.gy) - (b.gx + b.gy));
      sorted.forEach((av) => {
        const st = av.desk.state || "idle";
        const lift = av.seated ? 11 : 0;
        const head = w2s(iso(av.gx, av.gy, 38 + lift));
        const body = w2s(iso(av.gx, av.gy, 20 + lift));
        const isHover = hovered && hovered.kind === "agent" && hovered.name === av.name;
        hitboxes.push({ kind: "agent", name: av.name, x: body.x, y: body.y, r: 22 * worldScale() + 6, desk: av.desk });

        // crachá
        const tag = isHover ? av.name : av.name.slice(0, 3).toUpperCase();
        ctx.font = `700 ${Math.round(9 * k)}px 'Segoe UI', sans-serif`;
        const tw = ctx.measureText(tag).width + 10;
        const ty = head.y - 16 * k;
        ctx.fillStyle = "rgba(2,10,22,0.82)";
        roundRect(ctx, head.x - tw / 2, ty - 7 * k, tw, 13 * k, 6 * k); ctx.fill();
        ctx.strokeStyle = av.station.accent;
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.fillStyle = "#e8faff";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(tag, head.x, ty);

        // barra de progresso
        let topY = ty - 9 * k;
        if (ACTIVE_STATES.has(st)) {
          const prog = Math.max(0, Math.min(100, Number(av.desk.progress || 0)));
          const bw = 38 * k;
          ctx.fillStyle = "rgba(2,10,22,0.85)";
          ctx.fillRect(head.x - bw / 2, topY - 4 * k, bw, 4 * k);
          ctx.fillStyle = STATE_COLORS[st];
          ctx.fillRect(head.x - bw / 2, topY - 4 * k, bw * (prog / 100), 4 * k);
          topY -= 7 * k;
        }
        // ícones de estado
        if (st === "delivered" || st === "failed") {
          const ok = st === "delivered";
          ctx.fillStyle = ok ? "#10f5a8" : "#ff4757";
          ctx.beginPath(); ctx.arc(head.x + tw / 2 + 7 * k, ty, 6 * k, 0, Math.PI * 2); ctx.fill();
          ctx.fillStyle = "#02121f";
          ctx.font = `800 ${Math.round(8 * k)}px sans-serif`;
          ctx.fillText(ok ? "✓" : "!", head.x + tw / 2 + 7 * k, ty + 0.5);
        }
        // balão de fala (sempre visível quando trabalhando, ao falar ou no hover)
        const isWorking = ACTIVE_STATES.has(st);
        const showBubble = (av.speech && animTime < av.speechUntil) || isWorking || isHover;
        if (showBubble) {
          const dots = isWorking ? " " + ".".repeat((Math.floor(animTime * 3) % 3) + 1) : "";
          const rawTxt = (isHover && !(av.speech && animTime < av.speechUntil))
            ? `${av.desk.state_label || st} • ${(av.desk.detail || av.desk.current_goal || "Em prontidão").slice(0, 30)}`
            : ((av.speech && animTime < av.speechUntil) ? av.speech : `${(av.desk.detail || av.desk.current_goal || "Trabalhando").slice(0, 28)}${dots}`);
          ctx.font = `600 ${Math.max(11, Math.round(10.5 * k))}px 'Exo 2', 'Segoe UI', sans-serif`;
          const bw = Math.min(250, ctx.measureText(rawTxt).width + 18);
          const bh = Math.max(20, 19 * k);
          const bx = head.x - bw / 2, by = topY - bh - 7 * k;
          ctx.fillStyle = isWorking ? "rgba(14, 26, 51, 0.96)" : "rgba(244, 250, 255, 0.96)";
          roundRect(ctx, bx, by, bw, bh, 8 * k); ctx.fill();
          ctx.beginPath(); ctx.moveTo(head.x - 4, by + bh); ctx.lineTo(head.x + 4, by + bh); ctx.lineTo(head.x, by + bh + 5 * k); ctx.closePath(); ctx.fill();
          ctx.strokeStyle = isWorking ? (STATE_COLORS[st] || av.station.accent) : av.station.accent;
          ctx.lineWidth = isWorking ? 1.6 : 1.2;
          roundRect(ctx, bx, by, bw, bh, 8 * k); ctx.stroke();
          ctx.fillStyle = isWorking ? "#E8F4FF" : "#0B172B";
          ctx.fillText(rawTxt, head.x, by + bh / 2 + 0.5, bw - 10);
        }
      });
      // Rótulo do Maestro
      ctx.font = `800 ${Math.round(10 * k)}px 'Segoe UI', sans-serif`;
      ctx.fillStyle = "#ffbe3b";
      ctx.textAlign = "center";
      ctx.fillText("JARVIS MAESTRO", mp.x, mp.y + 46 * worldScale());
      // Link de internet
      const tel = (typeof getTelemetry === "function" ? getTelemetry() : null) || {};
      const rp = w2s(iso(ROUTER_POS.gx + 0.5, ROUTER_POS.gy + 0.3, 52));
      const linkTxt = tel.online === false ? "LINK OFFLINE" : `LINK ${tel.latencyMs != null ? tel.latencyMs + " ms" : "OK"}`;
      ctx.font = `700 ${Math.round(8.5 * k)}px monospace`;
      const lw = ctx.measureText(linkTxt).width + 10;
      ctx.fillStyle = "rgba(2,10,22,0.8)";
      roundRect(ctx, rp.x - lw / 2, rp.y - 8, lw, 15, 7); ctx.fill();
      ctx.fillStyle = tel.online === false ? "#ff4757" : "#22c55e";
      ctx.fillText(linkTxt, rp.x, rp.y);

      // Tooltip de hover (Maestro/Telão)
      if (hovered && hovered.kind !== "agent" && mouseScreen) {
        const label = hovered.kind === "maestro" ? "Falar com o J.A.R.V.I.S. Maestro" : "Abrir Quadro de Fluxos";
        ctx.font = "600 11px 'Segoe UI', sans-serif";
        const w = ctx.measureText(label).width + 14;
        ctx.fillStyle = "rgba(2,10,22,0.9)";
        roundRect(ctx, mouseScreen.x + 12, mouseScreen.y - 10, w, 20, 6); ctx.fill();
        ctx.fillStyle = "#e8faff";
        ctx.textAlign = "left";
        ctx.fillText(label, mouseScreen.x + 19, mouseScreen.y);
      }
    }

    function render() {
      if (!resize()) return;
      buildStatic();
      const sky = skyPalette(new Date().getHours());
      const fMeta = getFloorMeta(activeFloor);
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      const bgKey = `${canvas.width}x${canvas.height}|${sky.night ? 1 : 0}|${fMeta.num}`;
      if (bgKey !== cachedBgKey || !cachedBgGrad) {
        cachedBgKey = bgKey;
        cachedBgGrad = ctx.createRadialGradient(
          canvas.width / 2, canvas.height * 0.45, 20,
          canvas.width / 2, canvas.height * 0.5, Math.max(canvas.width, canvas.height) * 0.75
        );
        cachedBgGrad.addColorStop(0, sky.night ? "#0B1B36" : "#153252");
        cachedBgGrad.addColorStop(1, "#050A18");
      }
      ctx.fillStyle = cachedBgGrad;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.textAlign = "left";
      ctx.textBaseline = "alphabetic";

      const easeAlpha = floorTransProgress < 1 ? (0.35 + 0.65 * floorTransProgress) : 1.0;
      ctx.globalAlpha = easeAlpha;
      applyWorldTransform();
      ctx.imageSmoothingEnabled = true;
      ctx.drawImage(staticCv, WB.x0, WB.y0, WB.w, WB.h);
      drawWallScreens(ctx);
      collectDrawables().forEach((it) => it.fn());
      drawFlows();
      drawLighting(sky);
      ctx.globalAlpha = 1.0;
      drawScreenOverlays();

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      // Badge transitório de andar do elevador durante a troca
      if (animTime < floorBannerFlashUntil) {
        const remain = Math.min(1, (floorBannerFlashUntil - animTime) / 0.45);
        const arrow = floorTransDir > 0 ? "▲" : (floorTransDir < 0 ? "▼" : "◆");
        const pill = `${arrow} ${fMeta.code} — ${fMeta.name}`;
        ctx.save();
        ctx.globalAlpha = Math.max(0, Math.min(1, remain));
        ctx.font = "700 13px Oxanium, 'Segoe UI', sans-serif";
        const pw = ctx.measureText(pill).width + 26;
        const px = (viewW - pw) / 2;
        ctx.fillStyle = "rgba(5, 10, 24, 0.90)";
        roundRect(ctx, px, 14, pw, 30, 15); ctx.fill();
        ctx.strokeStyle = fMeta.accent;
        ctx.lineWidth = 1.4;
        roundRect(ctx, px, 14, pw, 30, 15); ctx.stroke();
        ctx.fillStyle = "#E8F4FF";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(pill, viewW / 2, 29);
        ctx.restore();
      }

      ctx.font = "700 11px Oxanium, monospace";
      ctx.textAlign = "left";
      ctx.textBaseline = "bottom";
      ctx.fillStyle = "rgba(186,232,255,0.88)";
      ctx.fillText(
        `${fMeta.code}: ${fMeta.name} • ${avatars.size} agente(s) • ${Math.round(fpsEma)} FPS`,
        14,
        viewH - 12,
        Math.max(180, viewW - 220)
      );
    }

    // ---------------------------------------------------------------- Loop integrado ao JarvisRAF
    function shouldRun() { return active && pageVisible && inViewport; }

    function adaptQuality(cost, nowTs) {
      const perfMode = window.JarvisRAF?.getMode?.() || "equilibrado";
      if (perfMode === "eco") { quality = 0; return; }
      renderCostEma = renderCostEma * 0.92 + cost * 0.08;
      if (qualityMode !== "auto") return;
      if (renderCostEma > 13 && quality > 0) {
        quality -= 1;
        renderCostEma = 8;
        goodSince = nowTs;
      } else if (renderCostEma < 5.5 && quality < 2) {
        if (!goodSince) goodSince = nowTs;
        if (nowTs - goodSince > 4000) { quality += 1; goodSince = nowTs; }
      } else {
        goodSince = 0;
      }
    }

    function stepAndRender(dt, nowTs) {
      if (!shouldRun()) return;
      const targetInterval = quality === 0 ? 1000 / 30 : 0;
      if (targetInterval > 0 && (nowTs - lastDrawTs) < (targetInterval - 2)) return;
      fpsEma = fpsEma * 0.9 + (1 / Math.max(0.004, dt)) * 0.1;
      lastDrawTs = nowTs;
      const t0 = performance.now();
      updateSimulation(dt);
      render();
      adaptQuality(performance.now() - t0, nowTs);
    }

    function loop(nowTs) {
      if (!shouldRun()) { rafId = null; return; }
      rafId = requestAnimationFrame(loop);
      const dt = Math.min(0.05, Math.max(0.008, (nowTs - lastTs) / 1000));
      lastTs = nowTs;
      stepAndRender(dt, nowTs);
    }

    function kick() {
      if (!shouldRun()) return;
      if (window.JarvisRAF && typeof window.JarvisRAF.register === "function") {
        if (!rafUnreg) {
          rafUnreg = window.JarvisRAF.register(
            "office-iso",
            (dt, now, meta) => {
              const calm = meta && typeof meta.calmFactor === "number" ? meta.calmFactor : 1.0;
              stepAndRender(dt * calm, now);
            },
            { scope: "agents" }
          );
        }
        return;
      }
      if (rafId === null) {
        lastTs = performance.now();
        rafId = requestAnimationFrame(loop);
      }
    }

    function start() { active = true; kick(); }
    function stop() {
      active = false;
      if (rafUnreg) { rafUnreg(); rafUnreg = null; }
      if (rafId !== null) { cancelAnimationFrame(rafId); rafId = null; }
    }

    document.addEventListener("visibilitychange", () => {
      pageVisible = !document.hidden;
      if (pageVisible) kick();
    });
    if ("IntersectionObserver" in window) {
      const io = new IntersectionObserver((entries) => {
        inViewport = entries.some((e) => e.isIntersecting);
        if (inViewport) kick();
      });
      io.observe(canvas);
    }
    window.addEventListener("resize", () => { if (active) render(); });

    // ---------------------------------------------------------------- Câmera & interação
    function resetCamera() { camX = 0; camY = 0; targetZoom = 1.0; }
    function zoomAt(mx, my, newZoom) {
      const before = s2w(mx, my);
      camZoom = targetZoom = Math.max(0.55, Math.min(2.4, newZoom));
      const after = w2s(before);
      camX += mx - after.x;
      camY += my - after.y;
    }
    function focusAgent(name) {
      const av = avatars.get(String(name || "").toLowerCase());
      if (!av) return false;
      targetZoom = Math.max(targetZoom, 1.6);
      camZoom = targetZoom;
      camX = 0; camY = 0;
      const p = w2s(iso(av.gx, av.gy, 20));
      camX = viewW / 2 - p.x;
      camY = viewH / 2 - p.y;
      return true;
    }
    function pickHit(mx, my) {
      for (let i = hitboxes.length - 1; i >= 0; i--) {
        const hb = hitboxes[i];
        if (Math.hypot(hb.x - mx, hb.y - my) <= hb.r) return hb;
      }
      return null;
    }

    canvas.addEventListener("pointerdown", (ev) => {
      isPanning = true;
      panMoved = false;
      panStart = { x: ev.clientX, y: ev.clientY, cx: camX, cy: camY };
      canvas.setPointerCapture?.(ev.pointerId);
    });
    canvas.addEventListener("pointermove", (ev) => {
      const rect = canvas.getBoundingClientRect();
      const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
      mouseScreen = { x: mx, y: my };
      if (isPanning) {
        const dx = ev.clientX - panStart.x, dy = ev.clientY - panStart.y;
        if (Math.hypot(dx, dy) > 4) panMoved = true;
        if (panMoved) {
          camX = Math.max(-900, Math.min(900, panStart.cx + dx));
          camY = Math.max(-700, Math.min(700, panStart.cy + dy));
        }
        return;
      }
      hovered = pickHit(mx, my);
      canvas.style.cursor = hovered ? "pointer" : "grab";
    });
    canvas.addEventListener("pointerup", (ev) => {
      if (isPanning && !panMoved) {
        const rect = canvas.getBoundingClientRect();
        const hit = pickHit(ev.clientX - rect.left, ev.clientY - rect.top);
        if (hit?.kind === "agent" && typeof onSelectAgent === "function") onSelectAgent(hit.desk);
        else if (hit?.kind === "maestro" && typeof onSelectMaestro === "function") onSelectMaestro();
        else if (hit?.kind === "board" && typeof onSelectBoard === "function") onSelectBoard();
      }
      isPanning = false;
    });
    canvas.addEventListener("dblclick", (ev) => {
      const rect = canvas.getBoundingClientRect();
      const hit = pickHit(ev.clientX - rect.left, ev.clientY - rect.top);
      if (hit?.kind === "agent") focusAgent(hit.name);
    });
    canvas.addEventListener("pointerleave", () => { hovered = null; mouseScreen = null; });
    canvas.addEventListener("pointercancel", () => { isPanning = false; });
    canvas.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const rect = canvas.getBoundingClientRect();
      zoomAt(ev.clientX - rect.left, ev.clientY - rect.top, targetZoom * (ev.deltaY > 0 ? 0.9 : 1.1));
    }, { passive: false });

    return {
      start,
      stop,
      resetCamera,
      zoomIn: () => { targetZoom = Math.min(2.4, targetZoom * 1.18); },
      zoomOut: () => { targetZoom = Math.max(0.55, targetZoom / 1.18); },
      triggerRender: () => { if (!rafId && !rafUnreg) { updateSimulation(0.016); render(); } },
      resize: () => { viewW = 0; render(); },
      focusAgent,
      setQuality: (q) => {
        if (q === "auto") { qualityMode = "auto"; return; }
        qualityMode = "manual";
        quality = Math.max(0, Math.min(2, Number(q) || 0));
      },
      setFloor,
      getFloor: () => activeFloor,
      getFloorsMeta: () => HQ_FLOORS,
      getStats: () => ({ fps: Math.round(fpsEma), quality, qualityMode, floor: activeFloor, avatars: avatars.size, running: rafId !== null || rafUnreg !== null }),
    };
  }

  window.JarvisHUD.createIsometricOffice = createIsometricOffice;
  window.JarvisHUD.ISO_STATIONS = STATION_MAP;
  window.JarvisHUD.HQ_FLOORS = HQ_FLOORS;
})();
