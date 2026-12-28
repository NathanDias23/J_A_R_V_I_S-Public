/**
 * J.A.R.V.I.S. — Olho de Deus: Globo 3D com Continentes Reais (Natural Earth 110m Local)
 *
 * Recursos:
 * - Continentes reais da Natural Earth 1:110m salvos localmente em /static/vendor/geo/ne_110m_land.json (zero CDN);
 * - Agrupamento em 7 lotes por cor + grade/arcos 3D pré-computados + cache offscreen de fundo (50–60 FPS em 1080p);
 * - Clipping real no hemisfério visível com fechamento curvo na borda esférica (zero triângulos cortando o globo);
 * - Atmosfera multicamada + terminador Dia e Noite calculado em tempo real (UTC) + luzes de metrópoles no lado noturno;
 * - Arcos geodésicos 3D animados com pulsos luminosos + marcadores pulsantes clicáveis + flyTo suave;
 * - Integrado ao loop único window.JarvisRAF (escopo "gods-eye" — pausa 100% fora da aba ou janela oculta).
 */
(() => {
  "use strict";
  window.JarvisHUD = window.JarvisHUD || {};

  const DEG = Math.PI / 180;
  const GEO_URL = "/static/vendor/geo/ne_110m_land.json";

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function normalizeLonDeg(deg) {
    return ((((deg + 180) % 360) + 360) % 360) - 180;
  }

  const MARKER_COLORS = {
    focus: "#22D3EE",
    dallas: "#A78BFA",
    quake: "#FF4D6D",
    eonet: "#FFB547",
    iss: "#34F5A0",
    hub: "#F472B6",
  };

  // Principais polos urbanos para luzes douradas sutis no hemisfério noturno
  const NIGHT_CITIES = [
    [-23.55, -46.63], [-22.90, -43.17], [-12.97, -38.51], [-15.79, -47.88], [-34.60, -58.38],
    [32.78, -96.80], [40.71, -74.01], [34.05, -118.24], [41.88, -87.63], [19.43, -99.13],
    [25.76, -80.19], [43.65, -79.38], [51.51, -0.13], [48.86, 2.35], [52.52, 13.40],
    [40.42, -3.70], [41.90, 12.50], [55.76, 37.62], [41.01, 28.98], [30.04, 31.24],
    [25.20, 55.27], [19.08, 72.88], [28.61, 77.21], [1.35, 103.82], [31.23, 121.47],
    [39.90, 116.41], [22.32, 114.17], [35.68, 139.65], [37.57, 126.98], [-33.87, 151.21],
    [-26.20, 28.05], [6.52, 3.38], [-1.29, 36.82], [-12.05, -77.04], [4.71, -74.07],
  ];

  function latLonToVec3(latDeg, lonDeg, radius = 1) {
    const lat = latDeg * DEG;
    const lon = lonDeg * DEG;
    const cosLat = Math.cos(lat);
    return {
      x: radius * cosLat * Math.sin(lon),
      y: radius * Math.sin(lat),
      z: radius * cosLat * Math.cos(lon),
    };
  }

  function slerpLatLon(lat1, lon1, lat2, lon2, t) {
    const a = latLonToVec3(lat1, lon1, 1);
    const b = latLonToVec3(lat2, lon2, 1);
    const dot = Math.max(-1, Math.min(1, a.x * b.x + a.y * b.y + a.z * b.z));
    const omega = Math.acos(dot);
    if (omega < 1e-4) return a;
    const sinO = Math.sin(omega);
    const s1 = Math.sin((1 - t) * omega) / sinO;
    const s2 = Math.sin(t * omega) / sinO;
    return {
      x: a.x * s1 + b.x * s2,
      y: a.y * s1 + b.y * s2,
      z: a.z * s1 + b.z * s2,
    };
  }

  function computeSubsolarVec3(dateObj) {
    const now = dateObj || new Date();
    const startOfYear = Date.UTC(now.getUTCFullYear(), 0, 1);
    const dayOfYear = (now.getTime() - startOfYear) / 86400000;
    const declDeg = -23.44 * Math.cos(((2 * Math.PI) / 365) * (dayOfYear + 10));
    const utcHours = now.getUTCHours() + now.getUTCMinutes() / 60 + now.getUTCSeconds() / 3600;
    const subsolarLonDeg = (12 - utcHours) * 15;
    return {
      vec: latLonToVec3(declDeg, subsolarLonDeg, 1),
      declDeg,
      lonDeg: subsolarLonDeg,
      utcLabel: `${String(now.getUTCHours()).padStart(2, "0")}:${String(now.getUTCMinutes()).padStart(2, "0")} UTC`,
    };
  }

  // Pré-computa grade esférica UMA ÚNICA VEZ (zero Math.sin/cos por quadro!)
  const GRATICULE_LINES = (() => {
    const lines = [];
    for (let lat = -60; lat <= 60; lat += 30) {
      const pts = [];
      for (let lon = -180; lon <= 180; lon += 10) pts.push(latLonToVec3(lat, lon, 1));
      lines.push(pts);
    }
    for (let lon = -180; lon < 180; lon += 30) {
      const pts = [];
      for (let lat = -84; lat <= 84; lat += 10) pts.push(latLonToVec3(lat, lon, 1));
      lines.push(pts);
    }
    return lines;
  })();

  const PALETTE_BUCKETS = [
    { key: "antarctica", fill: "rgba(186, 230, 253, 0.22)", stroke: "rgba(186, 230, 253, 0.65)" },
    { key: "sa",         fill: "rgba(52, 245, 160, 0.28)",  stroke: "rgba(52, 245, 160, 0.82)" },
    { key: "na",         fill: "rgba(34, 211, 238, 0.26)",  stroke: "rgba(103, 232, 249, 0.80)" },
    { key: "eu",         fill: "rgba(96, 165, 250, 0.28)",  stroke: "rgba(147, 197, 253, 0.82)" },
    { key: "af",         fill: "rgba(255, 181, 71, 0.24)",  stroke: "rgba(253, 224, 138, 0.78)" },
    { key: "oc",         fill: "rgba(244, 114, 182, 0.26)", stroke: "rgba(249, 168, 212, 0.82)" },
    { key: "as",         fill: "rgba(167, 139, 250, 0.25)", stroke: "rgba(196, 181, 253, 0.80)" },
  ];

  function classifyBucketIndex(ring) {
    let sumLon = 0;
    let sumLat = 0;
    for (let i = 0; i < ring.length; i++) {
      sumLon += ring[i][0];
      sumLat += ring[i][1];
    }
    const lon = sumLon / Math.max(1, ring.length);
    const lat = sumLat / Math.max(1, ring.length);

    if (lat < -60) return 0;
    if (lon < -30 && lat < 13) return 1;
    if (lon < -30) return 2;
    if (lon < 55 && lat > 34) return 3;
    if (lon < 55 && lat <= 34) return 4;
    if (lon >= 105 && lat < -10) return 5;
    return 6;
  }

  // Cache compartilhado para a malha Natural Earth 110m agrupada em 7 lotes por cor
  let sharedLandData = null;
  let sharedLandPromise = null;

  function loadNaturalEarthLand() {
    if (sharedLandData) return Promise.resolve(sharedLandData);
    if (sharedLandPromise) return sharedLandPromise;
    sharedLandPromise = fetch(GEO_URL)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!data || !Array.isArray(data.rings)) return null;
        const buckets = PALETTE_BUCKETS.map((p) => ({ fill: p.fill, stroke: p.stroke, rings: [] }));
        for (let i = 0; i < data.rings.length; i++) {
          const ring = data.rings[i];
          const bIdx = classifyBucketIndex(ring);
          const vecs = ring.map(([lon, lat]) => latLonToVec3(lat, lon, 1.0));
          buckets[bIdx].rings.push(vecs);
        }
        sharedLandData = { totalRings: data.rings.length, buckets };
        return sharedLandData;
      })
      .catch(() => null);
    return sharedLandPromise;
  }

  const NIGHT_CITY_VECS = NIGHT_CITIES.map(([lat, lon]) => latLonToVec3(lat, lon, 1.002));

  function createGodsEyeGlobe(options = {}) {
    const { canvas, tooltipEl, selectedEl, onSelectMarker } = options;
    if (!canvas) return null;
    const ctx = canvas.getContext("2d");

    // Estado da câmera esférica (focado inicialmente no corredor Brasil ↔ Dallas/TX)
    let rotLon = 64 * DEG;
    let rotLat = 12 * DEG;
    let targetLon = rotLon;
    let targetLat = rotLat;
    let flyActive = false;
    let autoRotate = true;
    let zoom = 1.0;
    let targetZoom = 1.0;

    let velLon = 0;
    let velLat = 0;
    let dragging = false;
    let dragMoved = false;
    let dragStart = { x: 0, y: 0, lon: 0, lat: 0 };

    let dpr = 1;
    let viewW = 0;
    let viewH = 0;
    let active = false;
    let animT = 0;
    let landData = sharedLandData;
    let landSourceLabel = sharedLandData
      ? `Natural Earth 110m (${sharedLandData.totalRings} massas)`
      : "Carregando Natural Earth 110m...";
    let rafUnreg = null;
    let fallbackRafId = null;
    let lastTs = 0;

    // Cache offscreen para o fundo estrelado + gradientes (evita recriação 60×/s!)
    let bgCacheCanvas = null;
    let cachedGradR = 0;
    let cachedAtmoGrad = null;
    let cachedRimGrad = null;

    let markers = [];
    let compiledArcs = [];
    let projectedMarkers = [];
    let hoveredMarker = null;

    let sunInfo = computeSubsolarVec3(new Date());
    let lastSunTs = performance.now();

    const stars = Array.from({ length: 72 }, (_, i) => ({
      x: ((i * 197.3) % 100) / 100,
      y: ((i * 313.7) % 100) / 100,
      r: 0.6 + (i % 3) * 0.45,
      a: 0.25 + (i % 5) * 0.13,
    }));

    loadNaturalEarthLand().then((loaded) => {
      if (loaded && loaded.totalRings) {
        landData = loaded;
        landSourceLabel = `Natural Earth 110m (${loaded.totalRings} massas)`;
        if (active) render();
      } else {
        landSourceLabel = "Mapa vetorial indisponível";
      }
    });

    function getMaxDpr(width) {
      const mode = window.JarvisRAF?.getMode?.() || "equilibrado";
      if (mode === "eco") return 1.0;
      if (mode === "maximo") return width > 1300 ? 1.5 : 2.0;
      return width > 1200 ? 1.15 : 1.35;
    }

    function rebuildBackgroundCache() {
      if (!viewW || !viewH) return;
      bgCacheCanvas = document.createElement("canvas");
      bgCacheCanvas.width = Math.max(1, Math.round(viewW));
      bgCacheCanvas.height = Math.max(1, Math.round(viewH));
      const bctx = bgCacheCanvas.getContext("2d");
      if (!bctx) return;
      const bg = bctx.createRadialGradient(
        viewW * 0.5, viewH * 0.5, 20,
        viewW * 0.5, viewH * 0.5, Math.max(viewW, viewH) * 0.72
      );
      bg.addColorStop(0, "#081C3A");
      bg.addColorStop(0.65, "#050D22");
      bg.addColorStop(1, "#030714");
      bctx.fillStyle = bg;
      bctx.fillRect(0, 0, viewW, viewH);

      for (let i = 0; i < stars.length; i++) {
        const st = stars[i];
        bctx.fillStyle = `rgba(232, 244, 255, ${st.a.toFixed(2)})`;
        bctx.beginPath();
        bctx.arc(st.x * viewW, st.y * viewH, st.r, 0, Math.PI * 2);
        bctx.fill();
      }
      cachedGradR = 0;
    }

    function resize() {
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return false;
      const nextDpr = Math.min(window.devicePixelRatio || 1, getMaxDpr(rect.width));
      const w = Math.round(rect.width * nextDpr);
      const h = Math.round(rect.height * nextDpr);
      const sizeChanged = Math.abs(rect.width - viewW) > 1 || Math.abs(rect.height - viewH) > 1;
      dpr = nextDpr;
      viewW = rect.width;
      viewH = rect.height;
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      if (sizeChanged || !bgCacheCanvas) {
        rebuildBackgroundCache();
      }
      return true;
    }

    function rotateVec(v, cosY, sinY, cosX, sinX) {
      const x1 = v.x * cosY + v.z * sinY;
      const z1 = -v.x * sinY + v.z * cosY;
      const y2 = v.y * cosX - z1 * sinX;
      const z2 = v.y * sinX + z1 * cosX;
      return { x: x1, y: y2, z: z2 };
    }

    // Adiciona o contorno recortado de um anel diretamente ao Path2D / contexto atual (batching por cor!)
    function appendClippedRingSubpath(vecs, cx, cy, R, cosY, sinY, cosX, sinX) {
      const n = vecs.length;
      if (n < 3) return false;

      let anyFront = false;
      const rx = new Float32Array(n);
      const ry = new Float32Array(n);
      const rz = new Float32Array(n);
      for (let i = 0; i < n; i++) {
        const v = vecs[i];
        const x1 = v.x * cosY + v.z * sinY;
        const z1 = -v.x * sinY + v.z * cosY;
        const y2 = v.y * cosX - z1 * sinX;
        const z2 = v.y * sinX + z1 * cosX;
        rx[i] = x1;
        ry[i] = y2;
        rz[i] = z2;
        if (z2 > 0) anyFront = true;
      }
      if (!anyFront) return false;

      let started = false;
      let firstX = 0;
      let firstY = 0;
      let pendingExit = null;

      function emitPoint(px, py) {
        if (!started) {
          ctx.moveTo(px, py);
          firstX = px;
          firstY = py;
          started = true;
        } else {
          ctx.lineTo(px, py);
        }
      }

      function emitHorizonArc(aOut, aIn) {
        let delta = aIn - aOut;
        while (delta > Math.PI) delta -= Math.PI * 2;
        while (delta < -Math.PI) delta += Math.PI * 2;
        const steps = Math.max(2, Math.ceil(Math.abs(delta) / 0.16));
        for (let s = 1; s < steps; s++) {
          const ang = aOut + (delta * s) / steps;
          emitPoint(cx + Math.cos(ang) * R, cy + Math.sin(ang) * R);
        }
      }

      for (let i = 0; i < n; i++) {
        const j = (i + 1) % n;
        const ax = rx[i], ay = ry[i], az = rz[i];
        const bx = rx[j], by = ry[j], bz = rz[j];
        const aIn = az >= 0;
        const bIn = bz >= 0;

        if (aIn && bIn) {
          if (!started) emitPoint(cx + ax * R, cy - ay * R);
          emitPoint(cx + bx * R, cy - by * R);
        } else if (aIn && !bIn) {
          if (!started) emitPoint(cx + ax * R, cy - ay * R);
          const t = az / Math.max(1e-6, az - bz);
          const hx = ax + (bx - ax) * t;
          const hy = ay + (by - ay) * t;
          const inv = 1 / Math.max(1e-6, Math.hypot(hx, hy));
          const sx = cx + hx * inv * R;
          const sy = cy - hy * inv * R;
          emitPoint(sx, sy);
          pendingExit = Math.atan2(sy - cy, sx - cx);
        } else if (!aIn && bIn) {
          const t = az / (az - bz);
          const hx = ax + (bx - ax) * t;
          const hy = ay + (by - ay) * t;
          const inv = 1 / Math.max(1e-6, Math.hypot(hx, hy));
          const sx = cx + hx * inv * R;
          const sy = cy - hy * inv * R;
          const enterAng = Math.atan2(sy - cy, sx - cx);
          if (pendingExit !== null) {
            emitHorizonArc(pendingExit, enterAng);
            pendingExit = null;
          }
          emitPoint(sx, sy);
          emitPoint(cx + bx * R, cy - by * R);
        }
      }

      if (pendingExit !== null && started) {
        const firstAng = Math.atan2(firstY - cy, firstX - cx);
        emitHorizonArc(pendingExit, firstAng);
      }

      if (started) {
        ctx.closePath();
        return true;
      }
      return false;
    }

    function drawSolarTerminator(cx, cy, R, sunCam) {
      const lenXY = Math.hypot(sunCam.x, sunCam.y);
      const ref = Math.abs(sunCam.z) < 0.9 ? { x: 0, y: 0, z: 1 } : { x: 1, y: 0, z: 0 };
      let ux = sunCam.y * ref.z - sunCam.z * ref.y;
      let uy = sunCam.z * ref.x - sunCam.x * ref.z;
      let uz = sunCam.x * ref.y - sunCam.y * ref.x;
      const uLen = Math.max(1e-6, Math.hypot(ux, uy, uz));
      ux /= uLen; uy /= uLen; uz /= uLen;

      const vx = sunCam.y * uz - sunCam.z * uy;
      const vy = sunCam.z * ux - sunCam.x * uz;
      const vz = sunCam.x * uy - sunCam.y * ux;

      if (lenXY < 0.04) {
        if (sunCam.z < 0) {
          ctx.fillStyle = "rgba(2, 6, 18, 0.56)";
          ctx.beginPath();
          ctx.arc(cx, cy, R, 0, Math.PI * 2);
          ctx.fill();
        }
        return;
      }

      const termPts = [];
      const steps = 48;
      for (let i = 0; i <= steps; i++) {
        const th = (i / steps) * Math.PI * 2;
        const c = Math.cos(th);
        const s = Math.sin(th);
        const px = ux * c + vx * s;
        const py = uy * c + vy * s;
        const pz = uz * c + vz * s;
        if (pz >= -0.015) {
          termPts.push({ x: cx + px * R, y: cy - py * R });
        }
      }
      if (termPts.length < 3) return;

      const nightDirAng = Math.atan2(sunCam.y, -sunCam.x);
      const perpAng = nightDirAng + Math.PI / 2;
      const perpX = Math.cos(perpAng);
      const perpY = Math.sin(perpAng);
      termPts.sort((p1, p2) => ((p1.x - cx) * perpX + (p1.y - cy) * perpY) - ((p2.x - cx) * perpX + (p2.y - cy) * perpY));

      const first = termPts[0];
      const last = termPts[termPts.length - 1];
      const aEnd = Math.atan2(last.y - cy, last.x - cx);
      const aStart = Math.atan2(first.y - cy, first.x - cx);

      ctx.beginPath();
      ctx.moveTo(first.x, first.y);
      for (let i = 1; i < termPts.length; i++) ctx.lineTo(termPts[i].x, termPts[i].y);

      let dCw = aStart - aEnd;
      while (dCw <= 0) dCw += Math.PI * 2;
      const midCw = aEnd + dCw * 0.5;
      const dotNightCw = Math.cos(midCw) * (-sunCam.x) + Math.sin(midCw) * (sunCam.y);
      ctx.arc(cx, cy, R + 1, aEnd, aStart, dotNightCw < 0);
      ctx.closePath();
      ctx.fillStyle = "rgba(3, 8, 22, 0.54)";
      ctx.fill();

      ctx.beginPath();
      ctx.moveTo(first.x, first.y);
      for (let i = 1; i < termPts.length; i++) ctx.lineTo(termPts[i].x, termPts[i].y);
      ctx.strokeStyle = "rgba(255, 181, 71, 0.24)";
      ctx.lineWidth = 4.0;
      ctx.stroke();
    }

    function compileArcs(rawArcs) {
      const steps = 26;
      return rawArcs.map((arc) => {
        const pts3d = [];
        for (let i = 0; i <= steps; i++) {
          const t = i / steps;
          const elev = 1.0 + Math.sin(t * Math.PI) * 0.23;
          const v = slerpLatLon(arc.fromLat, arc.fromLon, arc.toLat, arc.toLon, t);
          pts3d.push({ x: v.x * elev, y: v.y * elev, z: v.z * elev });
        }
        return { color: arc.color, label: arc.label, pts3d };
      });
    }

    function setData(nextMarkers = [], nextArcs = null) {
      markers = Array.isArray(nextMarkers) ? nextMarkers.slice() : [];
      let rawArcs;
      if (Array.isArray(nextArcs)) {
        rawArcs = nextArcs.slice();
      } else {
        const focus = markers.find((m) => m.type === "focus") || { lat: -23.55, lon: -46.63 };
        const dallas = markers.find((m) => m.type === "dallas") || { lat: 32.7767, lon: -96.7970 };
        rawArcs = [
          { fromLat: focus.lat, fromLon: focus.lon, toLat: dallas.lat, toLon: dallas.lon, color: "#22D3EE", label: "Corredor Brasil ↔ Dallas/TX" },
          { fromLat: dallas.lat, fromLon: dallas.lon, toLat: 37.77, toLon: -122.42, color: "#A78BFA", label: "Dallas ↔ Silicon Valley" },
          { fromLat: dallas.lat, fromLon: dallas.lon, toLat: 51.51, toLon: -0.13, color: "#38BDF8", label: "Dallas ↔ Londres" },
          { fromLat: focus.lat, fromLon: focus.lon, toLat: -23.55, toLon: -46.63, color: "#34F5A0", label: "Bahia ↔ São Paulo (B3)" },
        ];
        const iss = markers.find((m) => m.type === "iss");
        if (iss) {
          rawArcs.push({ fromLat: focus.lat, fromLon: focus.lon, toLat: iss.lat, toLon: iss.lon, color: "#FFB547", label: "Link Orbital ISS" });
        }
      }
      compiledArcs = compileArcs(rawArcs);
      if (active) render();
    }

    function flyTo(latDeg, lonDeg, zoomTarget = 1.15) {
      // Mantém rotLon normalizado perto do alvo para rotação pelo menor arco
      rotLon = (((rotLon + Math.PI) % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2) - Math.PI;
      targetLon = -normalizeLonDeg(lonDeg) * DEG;
      targetLat = Math.max(-68 * DEG, Math.min(68 * DEG, latDeg * DEG));
      targetZoom = Math.max(0.75, Math.min(1.65, zoomTarget));
      flyActive = true;
      autoRotate = false;
    }

    function ensureGlobeGradients(cx, cy, R) {
      if (Math.abs(R - cachedGradR) < 0.8 && cachedAtmoGrad && cachedRimGrad) return;
      cachedGradR = R;
      cachedAtmoGrad = ctx.createRadialGradient(cx, cy, R * 0.86, cx, cy, R * 1.32);
      cachedAtmoGrad.addColorStop(0, "rgba(34, 211, 238, 0.36)");
      cachedAtmoGrad.addColorStop(0.42, "rgba(56, 189, 248, 0.16)");
      cachedAtmoGrad.addColorStop(0.78, "rgba(167, 139, 250, 0.05)");
      cachedAtmoGrad.addColorStop(1, "rgba(5, 10, 24, 0)");

      cachedRimGrad = ctx.createRadialGradient(cx, cy, R * 0.72, cx, cy, R);
      cachedRimGrad.addColorStop(0, "rgba(0,0,0,0)");
      cachedRimGrad.addColorStop(0.84, "rgba(34, 211, 238, 0.10)");
      cachedRimGrad.addColorStop(1, "rgba(34, 211, 238, 0.44)");
    }

    function drawGlobe(cx, cy, R) {
      const cosY = Math.cos(rotLon);
      const sinY = Math.sin(rotLon);
      const cosX = Math.cos(rotLat);
      const sinX = Math.sin(rotLat);
      const sunCam = rotateVec(sunInfo.vec, cosY, sinY, cosX, sinX);
      ensureGlobeGradients(cx, cy, R);

      // 1) Halo atmosférico externo multicamada (em cache!)
      ctx.fillStyle = cachedAtmoGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.32, 0, Math.PI * 2);
      ctx.fill();

      // 2) Esfera oceânica iluminada pela posição real do Sol
      const ocean = ctx.createRadialGradient(
        cx + sunCam.x * R * 0.42,
        cy - sunCam.y * R * 0.42,
        R * 0.08,
        cx,
        cy,
        R * 1.05
      );
      ocean.addColorStop(0, "#0F4C75");
      ocean.addColorStop(0.46, "#08294B");
      ocean.addColorStop(0.84, "#05142C");
      ocean.addColorStop(1, "#030A1A");

      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fillStyle = ocean;
      ctx.fill();
      ctx.clip();

      // 3) Grade esférica pré-computada em UMA única chamada stroke()
      ctx.beginPath();
      for (let l = 0; l < GRATICULE_LINES.length; l++) {
        const line = GRATICULE_LINES[l];
        let started = false;
        for (let i = 0; i < line.length; i++) {
          const v = line[i];
          const x1 = v.x * cosY + v.z * sinY;
          const z1 = -v.x * sinY + v.z * cosY;
          const y2 = v.y * cosX - z1 * sinX;
          const z2 = v.y * sinX + z1 * cosX;
          if (z2 > 0) {
            const sx = cx + x1 * R;
            const sy = cy - y2 * R;
            if (!started) { ctx.moveTo(sx, sy); started = true; }
            else ctx.lineTo(sx, sy);
          } else {
            started = false;
          }
        }
      }
      ctx.strokeStyle = "rgba(56, 189, 248, 0.12)";
      ctx.lineWidth = 0.8;
      ctx.stroke();

      // 4) Continentes reais Natural Earth agrupados em 7 lotes por cor (7 fills em vez de 127!)
      if (landData && landData.buckets) {
        ctx.lineWidth = 1.05;
        for (let b = 0; b < landData.buckets.length; b++) {
          const bucket = landData.buckets[b];
          ctx.beginPath();
          let drawnAny = false;
          for (let r = 0; r < bucket.rings.length; r++) {
            if (appendClippedRingSubpath(bucket.rings[r], cx, cy, R, cosY, sinY, cosX, sinX)) {
              drawnAny = true;
            }
          }
          if (drawnAny) {
            ctx.fillStyle = bucket.fill;
            ctx.fill();
            ctx.strokeStyle = bucket.stroke;
            ctx.stroke();
          }
        }
      }

      // 5) Terminador real de Dia & Noite
      drawSolarTerminator(cx, cy, R, sunCam);

      // 6) Luzes douradas sutis de metrópoles no lado noturno
      ctx.fillStyle = "rgba(255, 206, 108, 0.78)";
      ctx.beginPath();
      for (let i = 0; i < NIGHT_CITY_VECS.length; i++) {
        const cv = NIGHT_CITY_VECS[i];
        const sunDot = cv.x * sunInfo.vec.x + cv.y * sunInfo.vec.y + cv.z * sunInfo.vec.z;
        if (sunDot > -0.02) continue;
        const r = rotateVec(cv, cosY, sinY, cosX, sinX);
        if (r.z < 0.08) continue;
        const sx = cx + r.x * R;
        const sy = cy - r.y * R;
        ctx.moveTo(sx + 1.6, sy);
        ctx.arc(sx, sy, 1.6, 0, Math.PI * 2);
      }
      ctx.fill();

      // 7) Brilho Fresnel interno da atmosfera (em cache!)
      ctx.fillStyle = cachedRimGrad;
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fill();

      ctx.restore();

      // Borda luminosa da esfera
      ctx.strokeStyle = "rgba(34, 211, 238, 0.58)";
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.stroke();

      // Anel orbital fino ao redor do globo
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(-0.26);
      ctx.strokeStyle = "rgba(52, 245, 160, 0.24)";
      ctx.setLineDash([4, 6]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.ellipse(0, 0, R * 1.18, R * 0.34, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.restore();

      // 8) Arcos geodésicos 3D pré-computados com pulsos luminosos
      for (let aIdx = 0; aIdx < compiledArcs.length; aIdx++) {
        const arc = compiledArcs[aIdx];
        const pts = arc.pts3d;
        ctx.beginPath();
        let started = false;
        for (let i = 0; i < pts.length; i++) {
          const r = rotateVec(pts[i], cosY, sinY, cosX, sinX);
          if (r.z > -0.02) {
            const sx = cx + r.x * R;
            const sy = cy - r.y * R;
            if (!started) { ctx.moveTo(sx, sy); started = true; }
            else ctx.lineTo(sx, sy);
          } else {
            started = false;
          }
        }
        ctx.strokeStyle = arc.color + "b0";
        ctx.lineWidth = 1.7;
        ctx.stroke();

        // Pulso viajante interpolado sobre os pontos pré-computados
        const pulseT = (animT * 0.36 + aIdx * 0.27) % 1;
        const pIdx = Math.min(pts.length - 1, Math.floor(pulseT * (pts.length - 1)));
        const rp = rotateVec(pts[pIdx], cosY, sinY, cosX, sinX);
        if (rp.z > 0) {
          const px = cx + rp.x * R;
          const py = cy - rp.y * R;
          ctx.fillStyle = arc.color + "55";
          ctx.beginPath();
          ctx.arc(px, py, 6.8, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = "#FFFFFF";
          ctx.beginPath();
          ctx.arc(px, py, 2.7, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // 9) Marcadores 3D pulsantes clicáveis ordenados por profundidade Z
      projectedMarkers = [];
      for (let i = 0; i < markers.length; i++) {
        const m = markers[i];
        const elev = m.type === "iss" ? 1.11 : 1.015;
        const v = latLonToVec3(m.lat, m.lon, elev);
        const r = rotateVec(v, cosY, sinY, cosX, sinX);
        if (r.z < -0.02) continue;
        projectedMarkers.push({ ...m, _x: cx + r.x * R, _y: cy - r.y * R, _z: r.z });
      }
      projectedMarkers.sort((a, b) => a._z - b._z);

      for (let i = 0; i < projectedMarkers.length; i++) {
        const m = projectedMarkers[i];
        const col = MARKER_COLORS[m.type] || "#22D3EE";
        const isPriority = m.type === "focus" || m.type === "dallas" || m.type === "iss";
        const isHover = hoveredMarker && hoveredMarker.label === m.label;
        const wave = (animT * 0.85 + Math.abs(m.lat) * 0.05) % 1;
        const sonarR = (isPriority ? 7 : 5) + wave * (isPriority ? 14 : 10);

        ctx.strokeStyle = col;
        ctx.globalAlpha = (1 - wave) * (isHover ? 0.95 : 0.65);
        ctx.lineWidth = isHover ? 2.2 : 1.4;
        ctx.beginPath();
        ctx.arc(m._x, m._y, sonarR, 0, Math.PI * 2);
        ctx.stroke();

        ctx.globalAlpha = 1;
        ctx.fillStyle = col;
        ctx.beginPath();
        ctx.arc(m._x, m._y, isPriority ? 4.8 : 3.6, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#FFFFFF";
        ctx.beginPath();
        ctx.arc(m._x, m._y, 1.7, 0, Math.PI * 2);
        ctx.fill();

        if (isPriority || isHover) {
          ctx.font = "700 11px Oxanium, 'Segoe UI', sans-serif";
          const txt = m.label.slice(0, 26);
          const tw = ctx.measureText(txt).width + 14;
          const bx = m._x + 10;
          const by = m._y - 10;
          ctx.fillStyle = "rgba(5, 10, 24, 0.88)";
          ctx.strokeStyle = col + "cc";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.roundRect(bx, by - 10, tw, 20, 6);
          ctx.fill();
          ctx.stroke();
          ctx.fillStyle = "#E8F4FF";
          ctx.textBaseline = "middle";
          ctx.fillText(txt, bx + 7, by);
        }
      }
    }

    function render() {
      if (!resize()) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      if (bgCacheCanvas) {
        ctx.drawImage(bgCacheCanvas, 0, 0, viewW, viewH);
      } else {
        ctx.fillStyle = "#050A18";
        ctx.fillRect(0, 0, viewW, viewH);
      }

      const cx = viewW * 0.5;
      const cy = viewH * 0.50;
      const R = Math.min(viewW, viewH) * 0.40 * zoom;
      drawGlobe(cx, cy, R);

      ctx.font = "600 11px Oxanium, monospace";
      ctx.fillStyle = "rgba(159, 179, 209, 0.88)";
      ctx.textBaseline = "bottom";
      const lonDeg = normalizeLonDeg(-rotLon / DEG);
      const latDeg = rotLat / DEG;
      ctx.fillText(
        `${landSourceLabel} • DIA/NOITE ${sunInfo.utcLabel} • LAT ${latDeg.toFixed(1)}° LON ${lonDeg.toFixed(1)}° • ${projectedMarkers.length}/${markers.length} MARCADOR(ES)`,
        12,
        viewH - 10
      );
    }

    function step(dt, nowTs) {
      animT += dt;
      if ((nowTs - lastSunTs) > 30000) {
        lastSunTs = nowTs;
        sunInfo = computeSubsolarVec3(new Date());
      }
      zoom += (targetZoom - zoom) * Math.min(1, dt * 6);
      if (flyActive) {
        let dLon = targetLon - rotLon;
        while (dLon > Math.PI) dLon -= Math.PI * 2;
        while (dLon < -Math.PI) dLon += Math.PI * 2;
        rotLon += dLon * Math.min(1, dt * 4.8);
        rotLat += (targetLat - rotLat) * Math.min(1, dt * 4.8);
        if (Math.abs(dLon) < 0.008 && Math.abs(targetLat - rotLat) < 0.008) {
          flyActive = false;
        }
      } else if (!dragging) {
        if (Math.abs(velLon) > 0.0005 || Math.abs(velLat) > 0.0005) {
          rotLon += velLon * dt;
          rotLat = Math.max(-72 * DEG, Math.min(72 * DEG, rotLat + velLat * dt));
          velLon *= Math.pow(0.08, dt);
          velLat *= Math.pow(0.08, dt);
        } else if (autoRotate) {
          rotLon += dt * 0.13;
        }
      }
    }

    function start() {
      active = true;
      if (window.JarvisRAF && typeof window.JarvisRAF.register === "function") {
        if (!rafUnreg) {
          rafUnreg = window.JarvisRAF.register(
            "gods-eye-globe",
            (dt, now, meta) => {
              if (!active) return;
              const calm = meta && typeof meta.calmFactor === "number" ? meta.calmFactor : 1.0;
              step(dt * calm, now);
              render();
            },
            { scope: "gods-eye" }
          );
        }
        render();
        return;
      }
      if (fallbackRafId === null) {
        lastTs = performance.now();
        const fallbackLoop = (ts) => {
          if (!active || document.hidden) { fallbackRafId = null; return; }
          fallbackRafId = requestAnimationFrame(fallbackLoop);
          const dt = Math.min(0.05, Math.max(0.008, (ts - lastTs) / 1000));
          lastTs = ts;
          step(dt, ts);
          render();
        };
        fallbackRafId = requestAnimationFrame(fallbackLoop);
      }
    }

    function stop() {
      active = false;
      if (rafUnreg) {
        rafUnreg();
        rafUnreg = null;
      }
      if (fallbackRafId !== null) {
        cancelAnimationFrame(fallbackRafId);
        fallbackRafId = null;
      }
    }

    function pickMarker(mx, my) {
      for (let i = projectedMarkers.length - 1; i >= 0; i--) {
        const m = projectedMarkers[i];
        if (Math.hypot(m._x - mx, m._y - my) <= 18) return m;
      }
      return null;
    }

    canvas.addEventListener("pointerdown", (ev) => {
      dragging = true;
      dragMoved = false;
      flyActive = false;
      autoRotate = false;
      velLon = 0;
      velLat = 0;
      dragStart = { x: ev.clientX, y: ev.clientY, lon: rotLon, lat: rotLat };
      canvas.setPointerCapture?.(ev.pointerId);
      canvas.style.cursor = "grabbing";
    });
    canvas.addEventListener("pointermove", (ev) => {
      const rect = canvas.getBoundingClientRect();
      const mx = ev.clientX - rect.left;
      const my = ev.clientY - rect.top;
      if (dragging) {
        const dx = ev.clientX - dragStart.x;
        const dy = ev.clientY - dragStart.y;
        if (Math.hypot(dx, dy) > 3) dragMoved = true;
        const prevLon = rotLon;
        const prevLat = rotLat;
        rotLon = dragStart.lon + dx * 0.0075;
        rotLat = Math.max(-72 * DEG, Math.min(72 * DEG, dragStart.lat + dy * 0.0065));
        velLon = (rotLon - prevLon) * 28;
        velLat = (rotLat - prevLat) * 28;
        return;
      }
      const hit = pickMarker(mx, my);
      hoveredMarker = hit;
      canvas.style.cursor = hit ? "pointer" : "grab";
      if (hit && tooltipEl) {
        tooltipEl.innerHTML = `<strong>${escapeHtml(hit.label)}</strong><br/>${escapeHtml(hit.detail || "")}`;
        tooltipEl.style.left = `${Math.min(rect.width - 210, mx + 14)}px`;
        tooltipEl.style.top = `${Math.max(10, my - 12)}px`;
        tooltipEl.classList.remove("hidden");
        if (selectedEl) selectedEl.textContent = `${hit.label}: ${hit.detail || ""}`;
      } else if (tooltipEl) {
        tooltipEl.classList.add("hidden");
      }
    });
    canvas.addEventListener("pointerup", (ev) => {
      if (dragging && !dragMoved) {
        const rect = canvas.getBoundingClientRect();
        const hit = pickMarker(ev.clientX - rect.left, ev.clientY - rect.top);
        if (hit) {
          flyTo(hit.lat, hit.lon, 1.22);
          if (selectedEl) selectedEl.textContent = `Focado: ${hit.label} — ${hit.detail || ""}`;
          if (typeof onSelectMarker === "function") onSelectMarker(hit);
        }
      }
      dragging = false;
      canvas.style.cursor = hoveredMarker ? "pointer" : "grab";
    });
    canvas.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      targetZoom = Math.max(0.72, Math.min(1.75, targetZoom * (ev.deltaY > 0 ? 0.92 : 1.09)));
    }, { passive: false });

    window.addEventListener("resize", () => { if (active) render(); });

    return {
      start,
      stop,
      render,
      setData,
      flyTo,
      toggleAutoRotate: () => { autoRotate = !autoRotate; return autoRotate; },
      resetView: () => { flyActive = false; autoRotate = true; targetZoom = 1.0; rotLon = 64 * DEG; rotLat = 12 * DEG; },
      isRunning: () => rafUnreg !== null || fallbackRafId !== null,
      getStats: () => ({
        markers: markers.length,
        visibleMarkers: projectedMarkers.length,
        arcs: compiledArcs.length,
        landRings: landData ? landData.totalRings : 0,
        autoRotate,
        zoom: Number(zoom.toFixed(2)),
      }),
    };
  }

  window.JarvisHUD.createGodsEyeGlobe = createGodsEyeGlobe;
})();
