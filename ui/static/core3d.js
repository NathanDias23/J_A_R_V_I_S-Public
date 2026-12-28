/**
 * J.A.R.V.I.S. — Motor Holográfico 3D Vivo (WebGL Hardware-Accelerated + Ondas Harmônicas do Protótipo)
 * - Transição suave de cor, forma, velocidade, anéis harmônicos e partículas em todos os 6 estados:
 *   idle (#22D3EE), listening (#34F5A0), thinking (#A78BFA), speaking (#FFB547), acting (#F472B6), error (#FF4D6D)
 * - Reage em tempo real ao volume de áudio (AnalyserNode no navegador e SSE audio.level no Python)
 * - Duas ondas de choque radiais expansivas para palmas / wake word
 * - Integrado ao loop único window.JarvisRAF (60 FPS em Equilibrado, pausa 100% quando oculto)
 * - Interação 3D completa preservada: arrastar 360°, parallax suave, zoom por scroll, Explodir 3D e clique para falar
 */
(() => {
  "use strict";

  const STATE_PROFILES = {
    idle: {
      primary:   [0.133, 0.827, 0.933], // #22D3EE
      secondary: [0.350, 0.650, 1.000],
      accent:    [0.655, 0.545, 0.980],
      speed: 0.78,
      waveAmp: 0.48,
      harmonicA: 3.0,
      harmonicB: 5.0,
      sphereScale: 0.355,
      ringExpand: 0.00,
      particleSpread: 1.00,
      jitter: 0.00,
      bloom: 0.44,
    },
    listening: {
      primary:   [0.204, 0.961, 0.627], // #34F5A0
      secondary: [0.133, 0.827, 0.933],
      accent:    [0.520, 1.000, 0.820],
      speed: 1.48,
      waveAmp: 1.42,
      harmonicA: 4.0,
      harmonicB: 6.0,
      sphereScale: 0.385,
      ringExpand: 0.08,
      particleSpread: 1.14,
      jitter: 0.00,
      bloom: 0.68,
    },
    thinking: {
      primary:   [0.655, 0.545, 0.980], // #A78BFA
      secondary: [0.133, 0.827, 0.933],
      accent:    [0.957, 0.447, 0.714],
      speed: 2.65,
      waveAmp: 0.86,
      harmonicA: 5.0,
      harmonicB: 7.0,
      sphereScale: 0.340,
      ringExpand: -0.05,
      particleSpread: 0.92,
      jitter: 0.00,
      bloom: 0.58,
    },
    speaking: {
      primary:   [1.000, 0.710, 0.278], // #FFB547
      secondary: [1.000, 0.880, 0.560],
      accent:    [0.957, 0.447, 0.714],
      speed: 1.62,
      waveAmp: 1.72,
      harmonicA: 3.0,
      harmonicB: 5.0,
      sphereScale: 0.390,
      ringExpand: 0.06,
      particleSpread: 1.12,
      jitter: 0.00,
      bloom: 0.72,
    },
    acting: {
      primary:   [0.957, 0.447, 0.714], // #F472B6
      secondary: [0.133, 0.827, 0.933],
      accent:    [1.000, 0.710, 0.278],
      speed: 2.30,
      waveAmp: 1.08,
      harmonicA: 6.0,
      harmonicB: 4.0,
      sphereScale: 0.365,
      ringExpand: 0.16,
      particleSpread: 1.24,
      jitter: 0.00,
      bloom: 0.62,
    },
    error: {
      primary:   [1.000, 0.302, 0.427], // #FF4D6D
      secondary: [1.000, 0.710, 0.278],
      accent:    [1.000, 0.480, 0.560],
      speed: 2.95,
      waveAmp: 1.25,
      harmonicA: 7.0,
      harmonicB: 3.0,
      sphereScale: 0.350,
      ringExpand: 0.04,
      particleSpread: 1.18,
      jitter: 1.00,
      bloom: 0.68,
    },
  };

  function resolveProfile(state) {
    const k = String(state || "idle").toLowerCase();
    if (STATE_PROFILES[k]) return STATE_PROFILES[k];
    if (k === "wake_detected") return STATE_PROFILES.listening;
    if (k === "executing") return STATE_PROFILES.acting;
    if (k === "alert") return STATE_PROFILES.error;
    return STATE_PROFILES.idle;
  }

  // ==================== SHADER 1: ESFERA DE PLASMA 3D + DUAS ONDAS DE CHOQUE ====================
  const QUAD_VS = `
    attribute vec2 aPos;
    varying vec2 vUv;
    void main() {
      vUv = aPos;
      gl_Position = vec4(aPos, 0.0, 1.0);
    }
  `;

  const CORE_FS = `
    precision mediump float;
    varying vec2 vUv;
    uniform vec2 uRes;
    uniform float uTime;
    uniform float uAudio;
    uniform float uZoom;
    uniform vec2 uRot;
    uniform vec3 uPrimary;
    uniform vec3 uSecondary;
    uniform vec3 uAccent;
    uniform float uShock1;
    uniform float uShock2;
    uniform float uSphereR;
    uniform float uBloom;
    uniform float uJitter;

    mat2 rot2(float a) {
      float s = sin(a), c = cos(a);
      return mat2(c, -s, s, c);
    }

    float plasma3D(vec3 p, float t) {
      float v = 0.0;
      v += sin(p.x * 4.5 + t * 1.4) * cos(p.y * 4.2 - t * 1.1);
      v += sin(p.y * 6.0 + p.z * 5.2 + t * 1.7) * 0.55;
      v += cos(p.z * 7.5 - p.x * 5.8 - t * 1.3) * 0.35;
      return v;
    }

    void main() {
      vec2 aspect = vec2(uRes.x / max(1.0, uRes.y), 1.0);
      vec2 p = vUv * aspect * uZoom;
      if (uJitter > 0.01) {
        p.x += sin(uTime * 38.0 + p.y * 14.0) * 0.008 * uJitter;
      }
      float r = length(p);
      float ang = atan(p.y, p.x);

      // Halo atmosférico suave com bloom reativo ao estado e volume
      vec3 col = vec3(0.0);
      float halo = exp(-r * 2.25) * (uBloom + uAudio * 0.34);
      col += mix(uPrimary, uAccent, smoothstep(0.18, 0.96, r)) * halo;

      // Retículo holográfico circular de alta precisão
      float ringOuter = exp(-abs(r - (0.86 + uAudio * 0.03)) * 130.0) * 0.30;
      float ringMid   = exp(-abs(r - (0.70 + uAudio * 0.02)) * 110.0) * 0.16;
      float crossH    = exp(-abs(p.y) * 260.0) * smoothstep(0.95, 0.38, abs(p.x)) * 0.11;
      float crossV    = exp(-abs(p.x) * 260.0) * smoothstep(0.95, 0.38, abs(p.y)) * 0.11;
      col += uPrimary * (ringOuter + ringMid + crossH + crossV);

      // Esfera 3D analítica de plasma neural com deformação harmônica suave por áudio
      float harmonicDeform = (sin(ang * 3.0 + uTime * 2.4) * 0.012 + cos(ang * 5.0 - uTime * 3.1) * 0.008) * uAudio;
      float sphereR = uSphereR + uAudio * 0.055 + sin(uTime * 2.6) * 0.007 + harmonicDeform;
      if (r < sphereR) {
        float z = sqrt(max(0.0, sphereR * sphereR - r * r));
        vec3 n = normalize(vec3(p, z));
        vec3 rn = n;
        rn.xz = rot2(uRot.x + uTime * 0.38) * rn.xz;
        rn.yz = rot2(uRot.y + sin(uTime * 0.28) * 0.24) * rn.yz;

        float pl = plasma3D(rn * 1.72, uTime);
        float veins = pow(1.0 - abs(sin(pl * 2.15)), 4.0);
        float fresnel = pow(1.0 - max(0.0, n.z), 2.3);
        float coreFlare = exp(-r * 7.2) * (1.30 + uAudio * 0.78);

        vec3 sphereCol = mix(uAccent * 0.32, uPrimary, fresnel * 0.85 + 0.26);
        sphereCol += uPrimary * veins * 0.65;
        sphereCol += uSecondary * pow(veins, 2.2) * 0.56;
        sphereCol += mix(vec3(1.0), uSecondary, 0.38) * coreFlare;
        sphereCol += uPrimary * pow(fresnel, 3.8) * (0.95 + uAudio * 0.45);
        col += sphereCol;
      } else {
        float rimGlow = exp(-(r - sphereR) * 12.5) * (0.68 + uAudio * 0.48);
        col += mix(uPrimary, uSecondary, 0.25) * rimGlow;
      }

      // Onda de choque 1 e 2 (Duas Palmas / Wake Word / Transição)
      if (uShock1 > 0.005) {
        float sRad1 = (1.0 - uShock1) * 1.35 + 0.20;
        float sRing1 = exp(-abs(r - sRad1) * 34.0) * uShock1;
        col += mix(uPrimary, vec3(1.0), 0.45) * sRing1 * 1.45;
      }
      if (uShock2 > 0.005) {
        float sRad2 = (1.0 - uShock2) * 1.35 + 0.20;
        float sRing2 = exp(-abs(r - sRad2) * 28.0) * uShock2;
        col += mix(uSecondary, vec3(1.0), 0.35) * sRing2 * 1.25;
      }

      float alpha = clamp(max(col.r, max(col.g, col.b)) * 1.15, 0.0, 1.0);
      gl_FragColor = vec4(col, alpha);
    }
  `;

  // ==================== SHADER 2: GEOMETRIA 3D (ONDAS HARMÔNICAS, ANÉIS, MALHA E PARTÍCULAS) ====================
  const GEO_VS = `
    attribute vec3 aPos;
    attribute vec3 aColor;
    attribute float aSize;
    uniform mat4 uMvp;
    uniform float uDpr;
    varying vec3 vColor;
    varying float vDepth;
    void main() {
      vec4 clip = uMvp * vec4(aPos, 1.0);
      gl_Position = clip;
      vColor = aColor;
      float zNorm = clamp(1.35 - clip.z * 0.20, 0.35, 1.30);
      vDepth = zNorm;
      gl_PointSize = max(1.6, aSize * uDpr * zNorm);
    }
  `;

  const LINE_FS = `
    precision mediump float;
    varying vec3 vColor;
    varying float vDepth;
    uniform float uAlpha;
    void main() {
      gl_FragColor = vec4(vColor * vDepth, uAlpha * vDepth);
    }
  `;

  const PARTICLE_FS = `
    precision mediump float;
    varying vec3 vColor;
    varying float vDepth;
    void main() {
      vec2 d = gl_PointCoord - vec2(0.5);
      float dist = length(d);
      if (dist > 0.5) discard;
      float glow = pow(1.0 - dist * 2.0, 2.2);
      gl_FragColor = vec4(mix(vColor, vec3(1.0), glow * 0.58), glow * 0.94 * vDepth);
    }
  `;

  // ==================== UTILITÁRIOS DE MATRIZ 4x4 ====================
  function mat4Multiply(a, b) {
    const out = new Float32Array(16);
    for (let i = 0; i < 4; i++) {
      const a0 = a[i], a1 = a[i + 4], a2 = a[i + 8], a3 = a[i + 12];
      out[i]      = a0 * b[0]  + a1 * b[1]  + a2 * b[2]  + a3 * b[3];
      out[i + 4]  = a0 * b[4]  + a1 * b[5]  + a2 * b[6]  + a3 * b[7];
      out[i + 8]  = a0 * b[8]  + a1 * b[9]  + a2 * b[10] + a3 * b[11];
      out[i + 12] = a0 * b[12] + a1 * b[13] + a2 * b[14] + a3 * b[15];
    }
    return out;
  }

  function mat4Perspective(fovRad, aspect, near, far) {
    const f = 1.0 / Math.tan(fovRad / 2);
    const nf = 1 / (near - far);
    return new Float32Array([
      f / aspect, 0, 0, 0,
      0, f, 0, 0,
      0, 0, (far + near) * nf, -1,
      0, 0, 2 * far * near * nf, 0,
    ]);
  }

  function mat4Scale(s) {
    return new Float32Array([s, 0, 0, 0, 0, s, 0, 0, 0, 0, s, 0, 0, 0, 0, 1]);
  }

  function mat4Translate(x, y, z) {
    return new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, y, z, 1]);
  }

  function mat4RotateX(a) {
    const c = Math.cos(a), s = Math.sin(a);
    return new Float32Array([1, 0, 0, 0, 0, c, s, 0, 0, -s, c, 0, 0, 0, 0, 1]);
  }

  function mat4RotateY(a) {
    const c = Math.cos(a), s = Math.sin(a);
    return new Float32Array([c, 0, -s, 0, 0, 1, 0, 0, s, 0, c, 0, 0, 0, 0, 1]);
  }

  function mat4RotateZ(a) {
    const c = Math.cos(a), s = Math.sin(a);
    return new Float32Array([c, s, 0, 0, -s, c, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  }

  function compileProgram(gl, vsSrc, fsSrc) {
    const vs = gl.createShader(gl.VERTEX_SHADER);
    gl.shaderSource(vs, vsSrc);
    gl.compileShader(vs);
    if (!gl.getShaderParameter(vs, gl.COMPILE_STATUS)) return null;

    const fs = gl.createShader(gl.FRAGMENT_SHADER);
    gl.shaderSource(fs, fsSrc);
    gl.compileShader(fs);
    if (!gl.getShaderParameter(fs, gl.COMPILE_STATUS)) return null;

    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return null;
    return prog;
  }

  // ==================== GERADORES DE GEOMETRIA 3D ====================
  function buildRingGeometry(radius, segments, withTicks) {
    const pts = [];
    for (let i = 0; i < segments; i++) {
      const a0 = (i / segments) * Math.PI * 2;
      const a1 = ((i + 1) / segments) * Math.PI * 2;
      pts.push(
        Math.cos(a0) * radius, Math.sin(a0) * radius, 0,
        Math.cos(a1) * radius, Math.sin(a1) * radius, 0
      );
      if (withTicks && i % 4 === 0) {
        const inner = radius * (i % 12 === 0 ? 0.91 : 0.95);
        pts.push(
          Math.cos(a0) * inner, Math.sin(a0) * inner, 0,
          Math.cos(a0) * radius, Math.sin(a0) * radius, 0
        );
      }
    }
    return new Float32Array(pts);
  }

  function buildGeodesicSphereLines(radius) {
    const pts = [];
    const latSteps = 8;
    const lonSteps = 16;
    for (let i = 1; i < latSteps; i++) {
      const phi = (i / latSteps) * Math.PI;
      const y = Math.cos(phi) * radius;
      const r = Math.sin(phi) * radius;
      for (let j = 0; j < lonSteps; j++) {
        const t0 = (j / lonSteps) * Math.PI * 2;
        const t1 = ((j + 1) / lonSteps) * Math.PI * 2;
        pts.push(Math.cos(t0) * r, y, Math.sin(t0) * r, Math.cos(t1) * r, y, Math.sin(t1) * r);
      }
    }
    for (let j = 0; j < lonSteps; j += 2) {
      const theta = (j / lonSteps) * Math.PI * 2;
      const ct = Math.cos(theta), st = Math.sin(theta);
      for (let i = 0; i < latSteps; i++) {
        const p0 = (i / latSteps) * Math.PI;
        const p1 = ((i + 1) / latSteps) * Math.PI;
        pts.push(
          ct * Math.sin(p0) * radius, Math.cos(p0) * radius, st * Math.sin(p0) * radius,
          ct * Math.sin(p1) * radius, Math.cos(p1) * radius, st * Math.sin(p1) * radius
        );
      }
    }
    return new Float32Array(pts);
  }

  // ==================== CLASSE PRINCIPAL DO NÚCLEO 3D VIVO ====================
  class JarvisCore3D {
    constructor(canvas, options = {}) {
      this.canvas = canvas;
      this.onCoreClick = options.onCoreClick || null;
      this.state = "idle";
      this.audioLevel = 0.08;
      this.targetAudio = 0.08;
      this.shock1 = 0.0;
      this.shock2 = 0.0;
      this._shock2Delay = 0.0;

      // Valores interpolados suavemente (zero saltos bruscos entre estados!)
      const p0 = STATE_PROFILES.idle;
      this.curPrimary   = new Float32Array(p0.primary);
      this.curSecondary = new Float32Array(p0.secondary);
      this.curAccent    = new Float32Array(p0.accent);
      this.curSpeed = p0.speed;
      this.curWaveAmp = p0.waveAmp;
      this.curHarmA = p0.harmonicA;
      this.curHarmB = p0.harmonicB;
      this.curSphereR = p0.sphereScale;
      this.curRingExpand = p0.ringExpand;
      this.curParticleSpread = p0.particleSpread;
      this.curJitter = p0.jitter;
      this.curBloom = p0.bloom;

      // Controle de desempenho adaptativo (eco | equilibrado | maximo)
      this.perfMode = "equilibrado";
      this.fpsCap = 60;
      this.maxDpr = 1.5;
      this.activeWaveRings = 20;
      this.activeParticles = 240;
      this.paused = false;
      this._usesSharedRaf = false;
      this._unregisterRaf = null;

      // Interação 3D da câmera
      this.yaw = 0.0;
      this.pitch = 0.18;
      this.baseYaw = 0.0;
      this.basePitch = 0.18;
      this.hoverYaw = 0.0;
      this.hoverPitch = 0.0;
      this.zoom = 1.0;
      this.targetZoom = 1.0;
      this.explode = 0.0;
      this.targetExplode = 0.0;
      this.isDragging = false;
      this.dragMoved = false;
      this.lastPointer = { x: 0, y: 0 };
      this.loc = null;

      this.time = 0;
      this.lastFrameTs = performance.now();
      this.gl = null;
      this.useWebGL = false;

      this._initWebGL();
      this._bindContextEvents();
      this._bindInteraction();
      this._observeResize();
    }

    setPerformanceMode(mode) {
      const m = String(mode || "equilibrado").toLowerCase();
      this.perfMode = m === "ultra" ? "maximo" : m;
      if (this.perfMode === "eco") {
        this.fpsCap = 30;
        this.maxDpr = 1.0;
        this.activeWaveRings = 10;
        this.activeParticles = 120;
      } else if (this.perfMode === "maximo") {
        this.fpsCap = 60;
        this.maxDpr = 2.0;
        this.activeWaveRings = 28;
        this.activeParticles = 360;
      } else {
        this.perfMode = "equilibrado";
        this.fpsCap = 60;
        this.maxDpr = 1.5;
        this.activeWaveRings = 20;
        this.activeParticles = 240;
      }
      this.resize();
    }

    setState(state) {
      const k = String(state || "idle").toLowerCase();
      if (STATE_PROFILES[k]) this.state = k;
      else if (k === "wake_detected") this.state = "listening";
      else if (k === "executing") this.state = "acting";
      else if (k === "alert") this.state = "error";
      else this.state = "idle";
    }

    setAudioLevel(level) {
      this.targetAudio = Math.max(0.05, Math.min(1.0, Number(level) || 0.08));
    }

    triggerShockwave(count = 1) {
      this.shock1 = 1.0;
      if (count >= 2) {
        this._shock2Delay = 0.18;
      }
    }

    setExplodeFactor(val) {
      this.targetExplode = Math.max(0.0, Math.min(1.0, Number(val) || 0.0));
    }

    applyGesture(frame) {
      if (!frame || typeof frame !== "object") return;
      const g = String(frame.gesture || "idle");
      if (g === "fist_reset") {
        this.baseYaw = 0.0;
        this.basePitch = 0.18;
        this.targetZoom = 1.0;
        this.targetExplode = 0.0;
        this.triggerShockwave(1);
        return;
      }
      if (g === "wave_wake") {
        this.triggerShockwave(2);
        return;
      }
      if (typeof frame.dx === "number") this.baseYaw += frame.dx * 0.45;
      if (typeof frame.dy === "number") {
        this.basePitch = Math.max(-1.1, Math.min(1.1, this.basePitch + frame.dy * 0.35));
      }
      if (typeof frame.zoom === "number" && frame.zoom > 0) {
        this.targetZoom = Math.max(0.76, Math.min(1.32, 1.0 / Math.max(0.75, Math.min(1.4, frame.zoom))));
      }
      if (typeof frame.explode === "number") {
        this.setExplodeFactor(frame.explode);
      }
    }

    _initWebGL() {
      const gl = this.canvas.getContext("webgl", {
        alpha: true,
        antialias: true,
        powerPreference: "default",
        preserveDrawingBuffer: false,
      });
      if (!gl) {
        this.useWebGL = false;
        return;
      }
      const progCore = compileProgram(gl, QUAD_VS, CORE_FS);
      const progLine = compileProgram(gl, GEO_VS, LINE_FS);
      const progPart = compileProgram(gl, GEO_VS, PARTICLE_FS);
      if (!progCore || !progLine || !progPart) {
        this.useWebGL = false;
        return;
      }

      this.gl = gl;
      this.useWebGL = true;
      this.progCore = progCore;
      this.progLine = progLine;
      this.progPart = progPart;

      this.loc = {
        core: {
          aPos: gl.getAttribLocation(progCore, "aPos"),
          uRes: gl.getUniformLocation(progCore, "uRes"),
          uTime: gl.getUniformLocation(progCore, "uTime"),
          uAudio: gl.getUniformLocation(progCore, "uAudio"),
          uZoom: gl.getUniformLocation(progCore, "uZoom"),
          uRot: gl.getUniformLocation(progCore, "uRot"),
          uPrimary: gl.getUniformLocation(progCore, "uPrimary"),
          uSecondary: gl.getUniformLocation(progCore, "uSecondary"),
          uAccent: gl.getUniformLocation(progCore, "uAccent"),
          uShock1: gl.getUniformLocation(progCore, "uShock1"),
          uShock2: gl.getUniformLocation(progCore, "uShock2"),
          uSphereR: gl.getUniformLocation(progCore, "uSphereR"),
          uBloom: gl.getUniformLocation(progCore, "uBloom"),
          uJitter: gl.getUniformLocation(progCore, "uJitter"),
        },
        line: {
          aPos: gl.getAttribLocation(progLine, "aPos"),
          aColor: gl.getAttribLocation(progLine, "aColor"),
          aSize: gl.getAttribLocation(progLine, "aSize"),
          uMvp: gl.getUniformLocation(progLine, "uMvp"),
          uAlpha: gl.getUniformLocation(progLine, "uAlpha"),
          uDpr: gl.getUniformLocation(progLine, "uDpr"),
        },
        part: {
          aPos: gl.getAttribLocation(progPart, "aPos"),
          aColor: gl.getAttribLocation(progPart, "aColor"),
          aSize: gl.getAttribLocation(progPart, "aSize"),
          uMvp: gl.getUniformLocation(progPart, "uMvp"),
          uDpr: gl.getUniformLocation(progPart, "uDpr"),
        },
      };

      this.quadBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quadBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]), gl.STATIC_DRAW);

      // 5 anéis giroscópicos CAD 3D
      this.ringConfigs = [
        { radius: 1.54, tiltX: 1.18, tiltY: 0.25, speed: 0.42, colorKey: "secondary", alpha: 0.85, ticks: true },
        { radius: 1.44, tiltX: -1.05, tiltY: 0.72, speed: -0.36, colorKey: "primary", alpha: 0.82, ticks: true },
        { radius: 1.28, tiltX: 0.62, tiltY: -1.12, speed: 0.50, colorKey: "accent", alpha: 0.72, ticks: false },
        { radius: 1.12, tiltX: -0.52, tiltY: -0.84, speed: -0.62, colorKey: "secondary", alpha: 0.78, ticks: false },
        { radius: 1.68, tiltX: 0.14, tiltY: 0.08, speed: 0.18, colorKey: "primary", alpha: 0.38, ticks: true },
      ];
      this.ringBuffers = this.ringConfigs.map((cfg) => {
        const verts = buildRingGeometry(cfg.radius, 112, cfg.ticks);
        const buf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        gl.bufferData(gl.ARRAY_BUFFER, verts, gl.STATIC_DRAW);
        return { buf, count: verts.length / 3 };
      });

      const sphereVerts = buildGeodesicSphereLines(0.92);
      this.sphereBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.sphereBuf);
      gl.bufferData(gl.ARRAY_BUFFER, sphereVerts, gl.STATIC_DRAW);
      this.sphereCount = sphereVerts.length / 3;

      // Ondas harmônicas luminosas inspiradas no jarvis-prototipo.html (buffer pré-alocado na GPU!)
      this.maxWaveRings = 28;
      this.waveSegments = 64;
      this.waveLineVerts = new Float32Array(this.maxWaveRings * this.waveSegments * 2 * 3);
      this.waveBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.waveBuf);
      gl.bufferData(gl.ARRAY_BUFFER, this.waveLineVerts, gl.DYNAMIC_DRAW);

      // 360 partículas orbitais + 9 pontos de brilho (flares) estilo protótipo
      this.maxParticles = 360;
      this.flareCount = 9;
      this.totalPointSlots = this.maxParticles + this.flareCount;
      this.particlesMeta = Array.from({ length: this.maxParticles }, (_, i) => ({
        radius: 0.98 + (i % 9) * 0.095,
        theta: (i / this.maxParticles) * Math.PI * 2 * 5,
        phi: Math.acos(2 * ((i * 0.6180339887) % 1) - 1),
        speed: (0.22 + (i % 7) * 0.075) * (i % 2 === 0 ? 1 : -1),
        size: 1.8 + (i % 4) * 1.15,
        kind: i % 3,
      }));
      this.particlePosData = new Float32Array(this.totalPointSlots * 3);
      this.particleColData = new Float32Array(this.totalPointSlots * 3);
      this.particleSizeData = new Float32Array(this.totalPointSlots);
      for (let i = 0; i < this.maxParticles; i++) {
        this.particleSizeData[i] = this.particlesMeta[i].size;
      }
      for (let i = 0; i < this.flareCount; i++) {
        this.particleSizeData[this.maxParticles + i] = 10.5 + (i % 3) * 2.2;
      }

      this.partPosBuf = gl.createBuffer();
      this.partColBuf = gl.createBuffer();
      this.partSizeBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.partSizeBuf);
      gl.bufferData(gl.ARRAY_BUFFER, this.particleSizeData, gl.STATIC_DRAW);

      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE);
    }

    _bindContextEvents() {
      this.canvas.addEventListener("webglcontextlost", (e) => {
        e.preventDefault();
        this.useWebGL = false;
      });
      this.canvas.addEventListener("webglcontextrestored", () => {
        this._initWebGL();
        this.resize();
      });
    }

    _bindInteraction() {
      const c = this.canvas;
      c.style.cursor = "grab";

      c.addEventListener("pointerdown", (e) => {
        this.isDragging = true;
        this.dragMoved = false;
        this.lastPointer = { x: e.clientX, y: e.clientY };
        c.style.cursor = "grabbing";
        c.setPointerCapture?.(e.pointerId);
      });

      c.addEventListener("pointermove", (e) => {
        const rect = c.getBoundingClientRect();
        if (this.isDragging) {
          const dx = e.clientX - this.lastPointer.x;
          const dy = e.clientY - this.lastPointer.y;
          if (Math.hypot(dx, dy) > 4) this.dragMoved = true;
          this.baseYaw += dx * 0.011;
          this.basePitch = Math.max(-1.1, Math.min(1.1, this.basePitch + dy * 0.011));
          this.lastPointer = { x: e.clientX, y: e.clientY };
        } else if (rect.width > 0 && rect.height > 0) {
          this.hoverYaw = ((e.clientX - rect.left) / rect.width - 0.5) * 0.35;
          this.hoverPitch = ((e.clientY - rect.top) / rect.height - 0.5) * 0.25;
        }
      });

      c.addEventListener("pointerleave", () => {
        if (!this.isDragging) {
          this.hoverYaw = 0.0;
          this.hoverPitch = 0.0;
        }
      });

      const endDrag = () => {
        if (this.isDragging && !this.dragMoved) {
          this.triggerShockwave(2);
          if (typeof this.onCoreClick === "function") this.onCoreClick();
        }
        this.isDragging = false;
        c.style.cursor = "grab";
      };
      c.addEventListener("pointerup", endDrag);
      c.addEventListener("pointercancel", () => { this.isDragging = false; c.style.cursor = "grab"; });

      c.addEventListener("wheel", (e) => {
        e.preventDefault();
        this.targetZoom = Math.max(0.76, Math.min(1.28, this.targetZoom + Math.sign(e.deltaY) * 0.05));
      }, { passive: false });
    }

    _observeResize() {
      this.resize();
      if (typeof ResizeObserver !== "undefined") {
        new ResizeObserver(() => this.resize()).observe(this.canvas);
      } else {
        window.addEventListener("resize", () => this.resize());
      }
    }

    resize() {
      const rect = this.canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const dpr = Math.min(window.devicePixelRatio || 1, this.maxDpr);
      const targetW = Math.max(200, Math.round(rect.width * dpr));
      const targetH = Math.max(200, Math.round(rect.height * dpr));
      if (this.canvas.width !== targetW || this.canvas.height !== targetH) {
        this.canvas.width = targetW;
        this.canvas.height = targetH;
        if (this.gl) this.gl.viewport(0, 0, targetW, targetH);
      }
    }

    start() {
      if (this._started) return;
      this._started = true;
      if (window.JarvisRAF && typeof window.JarvisRAF.register === "function") {
        this._usesSharedRaf = true;
        this._unregisterRaf = window.JarvisRAF.register(
          "core3d",
          (dt, _now, meta) => {
            if (this.paused) return;
            const calm = meta && typeof meta.calmFactor === "number" ? meta.calmFactor : 1.0;
            this._renderFrame(dt * calm);
          },
          { scope: "core" }
        );
        return;
      }

      this._rafId = null;
      this._tickFn = (nowTs) => {
        this._rafId = null;
        if (this.paused || document.hidden) {
          this.lastFrameTs = nowTs;
          return;
        }
        const minDeltaMs = 1000 / this.fpsCap;
        const elapsedMs = nowTs - this.lastFrameTs;
        if (elapsedMs >= minDeltaMs) {
          const dt = Math.min(0.06, elapsedMs / 1000);
          this.lastFrameTs = nowTs;
          this._renderFrame(dt);
        }
        this._scheduleNext();
      };
      this._onVisibilityChange = () => {
        if (document.hidden) this._cancelLoop();
        else if (!this.paused) this._scheduleNext();
      };
      document.addEventListener("visibilitychange", this._onVisibilityChange);
      if (!this.paused && !document.hidden) this._scheduleNext();
    }

    _scheduleNext() {
      if (this._usesSharedRaf) return;
      if (this._rafId == null && !this.paused && !document.hidden && this._tickFn) {
        this._rafId = requestAnimationFrame(this._tickFn);
      }
    }

    _cancelLoop() {
      if (this._rafId != null) {
        cancelAnimationFrame(this._rafId);
        this._rafId = null;
      }
    }

    setPaused(flag) {
      const next = Boolean(flag);
      if (this.paused === next) return;
      this.paused = next;
      if (next) {
        this._cancelLoop();
      } else {
        this.lastFrameTs = performance.now();
        this.resize();
        this._scheduleNext();
      }
    }

    _lerpVec3(cur, target, k) {
      cur[0] += (target[0] - cur[0]) * k;
      cur[1] += (target[1] - cur[1]) * k;
      cur[2] += (target[2] - cur[2]) * k;
    }

    _renderFrame(dt) {
      const target = resolveProfile(this.state);
      const kColor = Math.min(1, dt * 4.8);
      const kShape = Math.min(1, dt * 5.2);

      this._lerpVec3(this.curPrimary, target.primary, kColor);
      this._lerpVec3(this.curSecondary, target.secondary, kColor);
      this._lerpVec3(this.curAccent, target.accent, kColor);

      this.curSpeed += (target.speed - this.curSpeed) * kShape;
      this.curWaveAmp += (target.waveAmp - this.curWaveAmp) * kShape;
      this.curHarmA += (target.harmonicA - this.curHarmA) * kShape;
      this.curHarmB += (target.harmonicB - this.curHarmB) * kShape;
      this.curSphereR += (target.sphereScale - this.curSphereR) * kShape;
      this.curRingExpand += (target.ringExpand - this.curRingExpand) * kShape;
      this.curParticleSpread += (target.particleSpread - this.curParticleSpread) * kShape;
      this.curJitter += (target.jitter - this.curJitter) * kShape;
      this.curBloom += (target.bloom - this.curBloom) * kColor;

      this.time += dt * this.curSpeed;
      this.audioLevel += (this.targetAudio - this.audioLevel) * Math.min(1, dt * 11.0);

      if (this.shock1 > 0.001) this.shock1 = Math.max(0, this.shock1 - dt * 1.25);
      if (this._shock2Delay > 0) {
        this._shock2Delay = Math.max(0, this._shock2Delay - dt);
        if (this._shock2Delay === 0) this.shock2 = 1.0;
      }
      if (this.shock2 > 0.001) this.shock2 = Math.max(0, this.shock2 - dt * 1.15);

      const desiredYaw = this.baseYaw + this.hoverYaw;
      const desiredPitch = Math.max(-1.2, Math.min(1.2, this.basePitch + this.hoverPitch));
      this.yaw += (desiredYaw - this.yaw) * Math.min(1, dt * 6.0);
      this.pitch += (desiredPitch - this.pitch) * Math.min(1, dt * 6.0);
      this.zoom += (this.targetZoom - this.zoom) * Math.min(1, dt * 6.0);
      this.explode += (this.targetExplode - this.explode) * Math.min(1, dt * 5.5);

      if (!this.useWebGL || !this.gl || !this.loc) {
        this._renderFallback2D();
        return;
      }

      const gl = this.gl;
      const lc = this.loc.core;
      const ll = this.loc.line;
      const lp = this.loc.part;
      const w = this.canvas.width;
      const h = this.canvas.height;
      const dpr = Math.min(window.devicePixelRatio || 1, this.maxDpr);
      const effExplode = Math.max(0, this.explode + this.curRingExpand);

      gl.viewport(0, 0, w, h);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE);

      // 1) Esfera Volumétrica 3D de Plasma + Bloom + Duas Ondas de Choque
      gl.useProgram(this.progCore);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.quadBuf);
      gl.enableVertexAttribArray(lc.aPos);
      gl.vertexAttribPointer(lc.aPos, 2, gl.FLOAT, false, 0, 0);

      gl.uniform2f(lc.uRes, w, h);
      gl.uniform1f(lc.uTime, this.time);
      gl.uniform1f(lc.uAudio, this.audioLevel);
      gl.uniform1f(lc.uZoom, this.zoom);
      gl.uniform2f(lc.uRot, this.yaw, this.pitch);
      gl.uniform3fv(lc.uPrimary, this.curPrimary);
      gl.uniform3fv(lc.uSecondary, this.curSecondary);
      gl.uniform3fv(lc.uAccent, this.curAccent);
      gl.uniform1f(lc.uShock1, this.shock1);
      gl.uniform1f(lc.uShock2, this.shock2);
      gl.uniform1f(lc.uSphereR, this.curSphereR);
      gl.uniform1f(lc.uBloom, this.curBloom);
      gl.uniform1f(lc.uJitter, this.curJitter);
      gl.drawArrays(gl.TRIANGLES, 0, 6);

      // Matriz Câmera 3D Perspectiva
      const aspect = w / Math.max(1, h);
      const proj = mat4Perspective(0.76, aspect, 0.1, 20.0);
      const view = mat4Multiply(
        mat4Translate(0, 0, -4.35 * this.zoom),
        mat4Multiply(mat4RotateX(this.pitch), mat4RotateY(this.yaw))
      );
      const vp = mat4Multiply(proj, view);

      // 2) Anéis Harmônicos Luminosos (jarvis-prototipo.html) + Malha Geodésica + 5 Anéis Giroscópicos 3D
      gl.useProgram(this.progLine);
      gl.uniform1f(ll.uDpr, dpr);
      if (ll.aSize >= 0) gl.disableVertexAttribArray(ll.aSize);
      if (ll.aColor >= 0) gl.disableVertexAttribArray(ll.aColor);
      gl.enableVertexAttribArray(ll.aPos);

      // 2a) Ondas Harmônicas do Protótipo em 3D (reagem ao estado + volume real de áudio!)
      const rings = Math.min(this.maxWaveRings, this.activeWaveRings);
      const segs = this.waveSegments;
      const baseR = 1.06 + this.audioLevel * 0.14 + this.curRingExpand * 0.4;
      const amp = this.curWaveAmp * (0.45 + this.audioLevel * 1.15);
      const t = this.time;
      let ptr = 0;
      for (let i = 0; i < rings; i++) {
        const zOff = ((i / Math.max(1, rings - 1)) - 0.5) * (0.44 + effExplode * 0.65);
        const dir = i % 2 === 0 ? 1 : -1;
        const rotOff = t * 0.14 * dir;
        let prevX = 0, prevY = 0;
        for (let k = 0; k <= segs; k++) {
          const hAng = (k / segs) * Math.PI * 2;
          const r =
            baseR *
            (1.0 +
              amp *
                (0.055 * Math.sin(this.curHarmA * hAng + t * 1.3 + i * 0.4) +
                  0.035 * Math.sin(this.curHarmB * hAng - t * 1.9 + i) +
                  0.02 * Math.sin(2.0 * hAng + t + i * 2.1)));
          const an = hAng + rotOff;
          const x = r * Math.cos(an);
          const y = r * Math.sin(an);
          if (k > 0) {
            this.waveLineVerts[ptr++] = prevX;
            this.waveLineVerts[ptr++] = prevY;
            this.waveLineVerts[ptr++] = zOff;
            this.waveLineVerts[ptr++] = x;
            this.waveLineVerts[ptr++] = y;
            this.waveLineVerts[ptr++] = zOff;
          }
          prevX = x;
          prevY = y;
        }
      }
      gl.uniformMatrix4fv(ll.uMvp, false, vp);
      gl.uniform1f(ll.uAlpha, 0.20 + this.audioLevel * 0.18);
      if (ll.aColor >= 0) gl.vertexAttrib3fv(ll.aColor, this.curPrimary);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.waveBuf);
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, this.waveLineVerts.subarray(0, ptr));
      gl.vertexAttribPointer(ll.aPos, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.LINES, 0, ptr / 3);

      // 2b) Malha Geodésica Interna
      const sphereModel = mat4Multiply(
        mat4Scale(1.0 + effExplode * 0.28 + this.audioLevel * 0.06),
        mat4Multiply(mat4RotateY(t * 0.26), mat4RotateX(t * 0.15))
      );
      gl.uniformMatrix4fv(ll.uMvp, false, mat4Multiply(vp, sphereModel));
      gl.uniform1f(ll.uAlpha, 0.22 + this.audioLevel * 0.18 + effExplode * 0.18);
      if (ll.aColor >= 0) gl.vertexAttrib3fv(ll.aColor, this.curPrimary);
      gl.bindBuffer(gl.ARRAY_BUFFER, this.sphereBuf);
      gl.vertexAttribPointer(ll.aPos, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.LINES, 0, this.sphereCount);

      // 2c) 5 Anéis Giroscópicos 3D
      const colorMap = {
        primary: this.curPrimary,
        secondary: this.curSecondary,
        accent: this.curAccent,
      };
      this.ringConfigs.forEach((cfg, idx) => {
        const rb = this.ringBuffers[idx];
        const ringScale = 1.0 + effExplode * (0.18 + idx * 0.08) + this.audioLevel * 0.04;
        const zSep = effExplode * ((idx - 2) * 0.22);
        const jitterA = this.curJitter > 0.01 ? Math.sin(t * 28.0 + idx * 1.9) * 0.05 * this.curJitter : 0;
        const m = mat4Multiply(
          mat4Translate(0, 0, zSep),
          mat4Multiply(
            mat4Scale(ringScale),
            mat4Multiply(
              mat4RotateX(cfg.tiltX + Math.sin(t * 0.25 + idx) * 0.08 + jitterA),
              mat4Multiply(mat4RotateY(cfg.tiltY + t * cfg.speed * 0.45), mat4RotateZ(t * cfg.speed))
            )
          )
        );
        gl.uniformMatrix4fv(ll.uMvp, false, mat4Multiply(vp, m));
        gl.uniform1f(ll.uAlpha, cfg.alpha * 0.85);
        if (ll.aColor >= 0) gl.vertexAttrib3fv(ll.aColor, colorMap[cfg.colorKey]);
        gl.bindBuffer(gl.ARRAY_BUFFER, rb.buf);
        gl.vertexAttribPointer(ll.aPos, 3, gl.FLOAT, false, 0, 0);
        gl.drawArrays(gl.LINES, 0, rb.count);
      });

      // 3) Partículas Orbitais 3D + 9 Flares Orbitais Brilhantes (protótipo)
      const pCount = Math.min(this.maxParticles, this.activeParticles);
      for (let i = 0; i < pCount; i++) {
        const pm = this.particlesMeta[i];
        const th = pm.theta + t * pm.speed;
        const ph = pm.phi + Math.sin(t * 0.45 + i) * 0.07;
        const rad = pm.radius * this.curParticleSpread * (1.0 + this.audioLevel * 0.14 + effExplode * 0.45);
        const sPhi = Math.sin(ph);
        this.particlePosData[i * 3]     = Math.cos(th) * sPhi * rad;
        this.particlePosData[i * 3 + 1] = Math.cos(ph) * rad;
        this.particlePosData[i * 3 + 2] = Math.sin(th) * sPhi * rad;

        const c = pm.kind === 0 ? this.curPrimary : (pm.kind === 1 ? this.curSecondary : this.curAccent);
        this.particleColData[i * 3]     = c[0];
        this.particleColData[i * 3 + 1] = c[1];
        this.particleColData[i * 3 + 2] = c[2];
      }
      // 9 flares luminosos orbitando o anel harmônico (como no jarvis-prototipo.html)
      for (let f = 0; f < this.flareCount; f++) {
        const idx = pCount + f;
        const hAng = t * (0.34 + f * 0.045) + f * 2.4;
        const rFlare = baseR * (1.02 + 0.08 * amp * Math.sin(t * 2.0 + f));
        this.particlePosData[idx * 3]     = rFlare * Math.cos(hAng);
        this.particlePosData[idx * 3 + 1] = rFlare * Math.sin(hAng);
        this.particlePosData[idx * 3 + 2] = Math.sin(hAng * 1.5 + t) * 0.25;

        this.particleColData[idx * 3]     = Math.min(1, this.curPrimary[0] + 0.3);
        this.particleColData[idx * 3 + 1] = Math.min(1, this.curPrimary[1] + 0.3);
        this.particleColData[idx * 3 + 2] = Math.min(1, this.curPrimary[2] + 0.3);
        this.particleSizeData[idx] = (9.5 + (f % 3) * 2.0) * (1.0 + this.audioLevel * 0.35);
      }

      const drawPts = pCount + this.flareCount;
      gl.useProgram(this.progPart);
      gl.uniformMatrix4fv(lp.uMvp, false, vp);
      gl.uniform1f(lp.uDpr, dpr);

      gl.bindBuffer(gl.ARRAY_BUFFER, this.partPosBuf);
      gl.bufferData(gl.ARRAY_BUFFER, this.particlePosData.subarray(0, drawPts * 3), gl.DYNAMIC_DRAW);
      gl.enableVertexAttribArray(lp.aPos);
      gl.vertexAttribPointer(lp.aPos, 3, gl.FLOAT, false, 0, 0);

      gl.bindBuffer(gl.ARRAY_BUFFER, this.partColBuf);
      gl.bufferData(gl.ARRAY_BUFFER, this.particleColData.subarray(0, drawPts * 3), gl.DYNAMIC_DRAW);
      gl.enableVertexAttribArray(lp.aColor);
      gl.vertexAttribPointer(lp.aColor, 3, gl.FLOAT, false, 0, 0);

      gl.bindBuffer(gl.ARRAY_BUFFER, this.partSizeBuf);
      gl.bufferData(gl.ARRAY_BUFFER, this.particleSizeData.subarray(0, drawPts), gl.DYNAMIC_DRAW);
      gl.enableVertexAttribArray(lp.aSize);
      gl.vertexAttribPointer(lp.aSize, 1, gl.FLOAT, false, 0, 0);

      gl.drawArrays(gl.POINTS, 0, drawPts);
    }

    // Fallback 2D fiel ao jarvis-prototipo.html caso WebGL não esteja disponível
    _renderFallback2D() {
      const ctx = this.canvas.getContext("2d");
      if (!ctx) return;
      const w = this.canvas.width, h = this.canvas.height, cx = w / 2, cy = h / 2;
      const R = Math.min(w, h) * 0.25;
      const cR = Math.round(this.curPrimary[0] * 255);
      const cG = Math.round(this.curPrimary[1] * 255);
      const cB = Math.round(this.curPrimary[2] * 255);
      const rgba = (o) => `rgba(${cR},${cG},${cB},${o})`;

      ctx.clearRect(0, 0, w, h);
      ctx.save();
      ctx.globalCompositeOperation = "lighter";

      const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 1.7);
      grad.addColorStop(0, rgba(0.24 + this.audioLevel * 0.18));
      grad.addColorStop(1, rgba(0));
      ctx.fillStyle = grad;
      ctx.fillRect(cx - R * 1.7, cy - R * 1.7, R * 3.4, R * 3.4);

      const amp = this.curWaveAmp * (0.55 + this.audioLevel * 1.1);
      const rings = Math.min(24, this.activeWaveRings);
      for (let i = 0; i < rings; i++) {
        ctx.strokeStyle = rgba(i % 5 === 0 ? 0.62 : 0.18);
        ctx.lineWidth = i % 5 === 0 ? 1.8 : 1.0;
        ctx.beginPath();
        for (let k = 0; k <= 72; k++) {
          const ang = (k / 72) * Math.PI * 2;
          const r =
            R *
            (1 +
              amp *
                (0.055 * Math.sin(this.curHarmA * ang + this.time * 1.3 + i * 0.4) +
                  0.035 * Math.sin(this.curHarmB * ang - this.time * 1.9 + i) +
                  0.02 * Math.sin(2 * ang + this.time + i * 2.1)));
          const rot = ang + this.time * 0.12 * (i % 2 ? 1 : -1);
          const px = cx + r * Math.cos(rot);
          const py = cy + r * Math.sin(rot);
          if (k === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.stroke();
      }
      ctx.restore();
    }
  }

  window.JarvisCore3D = JarvisCore3D;
})();
