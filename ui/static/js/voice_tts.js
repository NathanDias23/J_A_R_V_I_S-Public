/**
 * J.A.R.V.I.S. v7.0 — Módulo de Voz: Streaming TTS por Sentença, Prefetch, Push-to-Talk, Barge-In & Headset Mode
 */
(() => {
  "use strict";
  window.JarvisHUD = window.JarvisHUD || {};

  function createVoiceModule(deps) {
    const {
      $,
      apiJson,
      authHeaders,
      applyState,
      setAudioEnergy,
      showToast,
      flashCoreBadge,
      getCore3d,
      getLastStatus,
      sendCommand,
    } = deps;

    let speechSessionId = 0;
    let activePlaybackSessionTag = null;
    let streamedTtsStreamId = null;
    let streamedTtsQueue = [];
    let streamedTtsRunning = false;
    let streamedTtsDone = false;
    let headsetMode = false;

    let mediaRecorder = null;
    let recordedChunks = [];
    let isRecording = false;
    let pttCancelledByUser = false;
    let localSpeaking = false;
    let localCooldownUntilMs = 0;
    let gatedRecorder = null;
    let gatedChunks = [];
    let isGatedRecording = false;
    let gatedOnStateChange = null;
    const gateListeners = new Set();

    // Web Audio AnalyserNode para volume real (microfone do navegador e reprodução TTS)
    let audioCtx = null;
    let micSourceNode = null;
    let micAnalyserNode = null;
    let micTimeDomainBuf = null;
    let micRmsUnreg = null;

    let playerSourceNode = null;
    let playerAnalyserNode = null;
    let playerTimeDomainBuf = null;
    let playerRmsUnreg = null;
    let webSpeechDecayUnreg = null;
    let webSpeechEnvelope = 0.08;

    function ensureAudioContext() {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return null;
      if (!audioCtx) {
        try {
          audioCtx = new Ctx();
        } catch (_) {
          return null;
        }
      }
      if (audioCtx.state === "suspended") {
        audioCtx.resume().catch(() => {});
      }
      return audioCtx;
    }

    function computeRmsLevel(analyser, buf, gain = 3.2) {
      if (!analyser || !buf) return 0.08;
      analyser.getByteTimeDomainData(buf);
      let sumSq = 0;
      for (let i = 0; i < buf.length; i++) {
        const norm = (buf[i] - 128) / 128;
        sumSq += norm * norm;
      }
      const rms = Math.sqrt(sumSq / buf.length);
      return Math.max(0.06, Math.min(1.0, rms * gain));
    }

    function detachMicAnalyser() {
      if (micRmsUnreg) {
        micRmsUnreg();
        micRmsUnreg = null;
      }
      try { micSourceNode?.disconnect(); } catch (_) {}
      try { micAnalyserNode?.disconnect(); } catch (_) {}
      micSourceNode = null;
      micAnalyserNode = null;
      micTimeDomainBuf = null;
    }

    function attachMicAnalyser(stream) {
      detachMicAnalyser();
      const ctx = ensureAudioContext();
      if (!ctx || !stream) {
        setAudioEnergy(0.55, "mic");
        return;
      }
      try {
        micSourceNode = ctx.createMediaStreamSource(stream);
        micAnalyserNode = ctx.createAnalyser();
        micAnalyserNode.fftSize = 256;
        micAnalyserNode.smoothingTimeConstant = 0.72;
        micSourceNode.connect(micAnalyserNode);
        micTimeDomainBuf = new Uint8Array(micAnalyserNode.fftSize);
        if (window.JarvisRAF && typeof window.JarvisRAF.register === "function") {
          micRmsUnreg = window.JarvisRAF.register(
            "voice-mic-rms",
            () => {
              if (!micAnalyserNode || !micTimeDomainBuf) return;
              const lvl = computeRmsLevel(micAnalyserNode, micTimeDomainBuf, 4.2);
              setAudioEnergy(lvl, "mic");
            },
            { scope: "global", minIntervalMs: 32 }
          );
        }
      } catch (_) {
        setAudioEnergy(0.55, "mic");
      }
    }

    function stopPlayerAnalyserLoop() {
      if (playerRmsUnreg) {
        playerRmsUnreg();
        playerRmsUnreg = null;
      }
    }

    function startPlayerAnalyserLoop(player) {
      stopPlayerAnalyserLoop();
      const ctx = ensureAudioContext();
      if (!ctx || !player) {
        setAudioEnergy(0.68, "tts");
        return;
      }
      try {
        if (!player._jarvisMediaSource) {
          playerSourceNode = ctx.createMediaElementSource(player);
          playerAnalyserNode = ctx.createAnalyser();
          playerAnalyserNode.fftSize = 256;
          playerAnalyserNode.smoothingTimeConstant = 0.70;
          playerSourceNode.connect(playerAnalyserNode);
          playerAnalyserNode.connect(ctx.destination);
          player._jarvisMediaSource = playerSourceNode;
          player._jarvisAnalyser = playerAnalyserNode;
        } else {
          playerSourceNode = player._jarvisMediaSource;
          playerAnalyserNode = player._jarvisAnalyser;
        }
        if (!playerTimeDomainBuf && playerAnalyserNode) {
          playerTimeDomainBuf = new Uint8Array(playerAnalyserNode.fftSize);
        }
        if (window.JarvisRAF && typeof window.JarvisRAF.register === "function") {
          playerRmsUnreg = window.JarvisRAF.register(
            "voice-tts-rms",
            () => {
              if (!playerAnalyserNode || !playerTimeDomainBuf || player.paused) return;
              const lvl = computeRmsLevel(playerAnalyserNode, playerTimeDomainBuf, 3.6);
              setAudioEnergy(lvl, "tts");
            },
            { scope: "global", minIntervalMs: 32 }
          );
        }
      } catch (_) {
        setAudioEnergy(0.68, "tts");
      }
    }

    function stopWebSpeechEnvelope() {
      if (webSpeechDecayUnreg) {
        webSpeechDecayUnreg();
        webSpeechDecayUnreg = null;
      }
      webSpeechEnvelope = 0.08;
    }

    function startWebSpeechEnvelope() {
      stopWebSpeechEnvelope();
      webSpeechEnvelope = 0.56;
      if (window.JarvisRAF && typeof window.JarvisRAF.register === "function") {
        webSpeechDecayUnreg = window.JarvisRAF.register(
          "voice-webspeech-env",
          (dt) => {
            webSpeechEnvelope = Math.max(0.24, webSpeechEnvelope - dt * 1.45);
            setAudioEnergy(webSpeechEnvelope, "tts");
          },
          { scope: "global", minIntervalMs: 40 }
        );
      }
    }

    function getCooldownMs() {
      const st = getLastStatus?.();
      const raw = Number(st?.audio_gate?.post_speech_cooldown_ms ?? st?.voice?.audio_gate?.post_speech_cooldown_ms ?? 650);
      return Number.isFinite(raw) && raw >= 150 ? raw : 650;
    }

    function emitGateChange() {
      const info = isAudioGateBlocked();
      gateListeners.forEach((fn) => {
        try { fn(info); } catch (_) {}
      });
    }

    function isAudioGateBlocked() {
      const now = Date.now();
      const srv = getLastStatus?.()?.audio_gate || getLastStatus?.()?.voice?.audio_gate || null;
      if (localSpeaking || srv?.speaking) {
        return { blocked: true, reason: "speaking", remainingMs: getCooldownMs() };
      }
      if (now < localCooldownUntilMs) {
        return { blocked: true, reason: "post_speech_cooldown", remainingMs: Math.max(0, localCooldownUntilMs - now) };
      }
      if (srv?.mic_blocked) {
        return {
          blocked: true,
          reason: srv.block_reason || "post_speech_cooldown",
          remainingMs: Number(srv.remaining_cooldown_ms || 0),
        };
      }
      return { blocked: false, reason: "open", remainingMs: 0 };
    }

    function onGateChange(fn) {
      if (typeof fn === "function") gateListeners.add(fn);
      return () => gateListeners.delete(fn);
    }

    function notifyPlaybackGate(eventType, sessionTag, text = "") {
      if (eventType === "start") {
        localSpeaking = true;
        localCooldownUntilMs = 0;
        if (isGatedRecording) stopGatedRecording(true);
        emitGateChange();
      } else if (eventType === "end") {
        localSpeaking = false;
        const cd = getCooldownMs();
        localCooldownUntilMs = Date.now() + cd;
        emitGateChange();
        setTimeout(() => emitGateChange(), cd + 40);
      }
      const body = JSON.stringify({
        event: eventType,
        session_id: sessionTag || "hud_browser",
        text: String(text || "").slice(0, 600),
      });
      fetch("/api/voice/playback", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body,
        keepalive: true,
      }).catch(() => {});
    }

    window.addEventListener("beforeunload", () => {
      if (activePlaybackSessionTag && navigator.sendBeacon) {
        try {
          navigator.sendBeacon(
            "/api/voice/playback",
            new Blob([JSON.stringify({ event: "end", session_id: activePlaybackSessionTag })], { type: "application/json" })
          );
        } catch (_) {}
      }
    });

    function splitTextForTtsChunks(text, maxLen = 420) {
      const cleaned = String(text || "").replace(/\s+/g, " ").trim();
      if (!cleaned) return [];
      if (cleaned.length <= maxLen) return [cleaned];
      const sentences = cleaned.split(/(?<=[.!?…:;])\s+/);
      const chunks = [];
      let cur = "";
      for (const s of sentences) {
        if (s.length > maxLen) {
          if (cur) { chunks.push(cur); cur = ""; }
          const words = s.split(" ");
          let part = "";
          for (const w of words) {
            if ((part + " " + w).trim().length <= maxLen) part = (part + " " + w).trim();
            else { if (part) chunks.push(part); part = w; }
          }
          if (part) chunks.push(part);
        } else if ((cur + " " + s).trim().length <= maxLen) {
          cur = (cur + " " + s).trim();
        } else {
          if (cur) chunks.push(cur);
          cur = s;
        }
      }
      if (cur) chunks.push(cur);
      return chunks;
    }

    function stopAllSpeech() {
      speechSessionId += 1;
      streamedTtsQueue = [];
      streamedTtsRunning = false;
      streamedTtsDone = false;
      streamedTtsStreamId = null;
      stopPlayerAnalyserLoop();
      stopWebSpeechEnvelope();
      const prevTag = activePlaybackSessionTag;
      activePlaybackSessionTag = null;
      const player = $("jarvis-audio-player");
      if (player) {
        player.pause();
        player.removeAttribute("src");
      }
      if ("speechSynthesis" in window) {
        try { window.speechSynthesis.cancel(); } catch (_) {}
      }
      setAudioEnergy(0.08, "idle");
      if (prevTag) notifyPlaybackGate("end", prevTag);
      fetch("/api/voice/stop", { method: "POST", headers: authHeaders() }).catch(() => {});
    }

    function cancelListening() {
      pttCancelledByUser = true;
      if (isRecording) stopRecording();
      if (isGatedRecording) stopGatedRecording(true);
      detachMicAnalyser();
      stopAllSpeech();
      applyState("idle", "Escuta cancelada.", { force: true });
    }

    function enqueueStreamedSentence(streamId, sentence, doneFlag) {
      const lastStatus = getLastStatus();
      if (lastStatus?.voice?.mode === "text" || lastStatus?.voice?.tts_engine === "none") return;
      if (streamedTtsStreamId !== streamId) {
        streamedTtsStreamId = streamId;
        streamedTtsQueue = [];
        streamedTtsDone = false;
      }
      if (sentence && sentence.trim()) {
        const fetchPromise = apiJson("/api/voice/speak", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: sentence.trim() }),
        });
        streamedTtsQueue.push({ text: sentence.trim(), promise: fetchPromise });
      }
      if (doneFlag) streamedTtsDone = true;
      if (!streamedTtsRunning && streamedTtsQueue.length > 0) {
        drainStreamedTtsQueue(streamId);
      }
    }

    async function drainStreamedTtsQueue(streamId) {
      const player = $("jarvis-audio-player");
      if (!player) return;
      streamedTtsRunning = true;
      const mySession = ++speechSessionId;
      const tag = `hud_stream_${mySession}`;
      activePlaybackSessionTag = tag;
      notifyPlaybackGate("start", tag, "streaming");
      applyState("speaking", "Respondendo em streaming neural...");

      try {
        while (mySession === speechSessionId) {
          if (!streamedTtsQueue.length) {
            if (streamedTtsDone || streamedTtsStreamId !== streamId) break;
            await new Promise((r) => setTimeout(r, 80));
            continue;
          }
          const item = streamedTtsQueue.shift();
          const res = await item.promise.catch(() => ({ ok: false }));
          if (mySession !== speechSessionId) break;
          if (!res || !res.ok || !res.audio_url) continue;
          await new Promise((resolve) => {
            player.src = res.audio_url;
            startPlayerAnalyserLoop(player);
            player.onended = () => { stopPlayerAnalyserLoop(); resolve(); };
            player.onerror = () => { stopPlayerAnalyserLoop(); resolve(); };
            player.play().catch(() => { stopPlayerAnalyserLoop(); resolve(); });
          });
        }
      } finally {
        streamedTtsRunning = false;
        if (activePlaybackSessionTag === tag) activePlaybackSessionTag = null;
        notifyPlaybackGate("end", tag);
        if (mySession === speechSessionId) {
          setAudioEnergy(0.08);
          applyState("idle", "Pronto.");
        }
      }
    }

    function speakBrowserTTS(text) {
      if (!("speechSynthesis" in window) || !text) return;
      const mySession = ++speechSessionId;
      const tag = `hud_web_${mySession}`;
      activePlaybackSessionTag = tag;
      notifyPlaybackGate("start", tag, text);
      window.speechSynthesis.cancel();
      const chunks = splitTextForTtsChunks(text, 280);
      let idx = 0;

      function finish() {
        stopWebSpeechEnvelope();
        if (activePlaybackSessionTag === tag) activePlaybackSessionTag = null;
        notifyPlaybackGate("end", tag);
        setAudioEnergy(0.08, "idle");
        applyState("idle", "Pronto.");
      }

      function nextUtter() {
        if (mySession !== speechSessionId || idx >= chunks.length) {
          finish();
          return;
        }
        const u = new SpeechSynthesisUtterance(chunks[idx++]);
        u.lang = "pt-BR";
        u.rate = 1.06;
        u.onstart = () => { startWebSpeechEnvelope(); applyState("speaking", "Respondendo em voz..."); };
        u.onboundary = () => { webSpeechEnvelope = 0.72 + Math.random() * 0.22; };
        u.onend = () => nextUtter();
        u.onerror = () => nextUtter();
        window.speechSynthesis.speak(u);
      }
      nextUtter();
    }

    async function speakResponseFull(text, allowBrowserFallback = true) {
      const mySession = ++speechSessionId;
      const player = $("jarvis-audio-player");
      const chunks = splitTextForTtsChunks(text, 420);
      if (!chunks.length || !player) return;

      const tag = `hud_tts_${mySession}`;
      activePlaybackSessionTag = tag;
      notifyPlaybackGate("start", tag, text);
      applyState("speaking", "Sintetizando resposta neural...");

      const fetchChunk = (chunkText) =>
        apiJson("/api/voice/speak", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: chunkText }),
        });

      try {
        let nextPromise = fetchChunk(chunks[0]);
        for (let i = 0; i < chunks.length; i++) {
          if (mySession !== speechSessionId) return;
          const res = await nextPromise;
          if (i + 1 < chunks.length && mySession === speechSessionId) {
            nextPromise = fetchChunk(chunks[i + 1]);
          }
          if (mySession !== speechSessionId) return;
          if (!res.ok || !res.audio_url) {
            if (allowBrowserFallback && $("browser-tts-toggle")?.checked) {
              speakBrowserTTS(chunks.slice(i).join(" "));
              return;
            }
            break;
          }

          await new Promise((resolve) => {
            player.src = res.audio_url;
            startPlayerAnalyserLoop(player);
            applyState("speaking", `Transmitindo voz (${i + 1}/${chunks.length})...`);
            player.onended = () => { stopPlayerAnalyserLoop(); resolve(); };
            player.onerror = () => { stopPlayerAnalyserLoop(); resolve(); };
            player.play().catch(() => { stopPlayerAnalyserLoop(); resolve(); });
          });
        }
      } catch (_) {
      } finally {
        if (activePlaybackSessionTag === tag) activePlaybackSessionTag = null;
        notifyPlaybackGate("end", tag);
        if (mySession === speechSessionId) {
          setAudioEnergy(0.08);
          applyState("idle", "Pronto.");
        }
      }
    }

    async function triggerHandsFreeListen() {
      stopAllSpeech();
      const c3d = getCore3d();
      if (c3d) c3d.triggerShockwave();
      flashCoreBadge("🎤 ESCUTANDO — PODE FALAR, SENHOR!", 2800);
      try {
        const res = await apiJson("/api/voice/listen-now", { method: "POST" });
        if (!res.ok) showToast(res.message || res.error || "Não foi possível abrir o microfone.");
      } catch (err) {
        showToast(`Erro ao iniciar escuta: ${err.message}`);
      }
    }

    async function triggerBargeIn() {
      stopAllSpeech();
      const c3d = getCore3d();
      if (c3d) c3d.triggerShockwave();
      flashCoreBadge("⚡ INTERROMPIDO — PODE FALAR, SENHOR!", 2400);
      try {
        const res = await apiJson("/api/voice/barge-in", { method: "POST" });
        if (res.ok) showToast("Barge-In acionado: ouvindo você agora!");
      } catch (err) {
        showToast(`Falha no barge-in: ${err.message}`);
      }
    }

    async function toggleHeadsetMode() {
      headsetMode = !headsetMode;
      const res = await apiJson("/api/voice/headset-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: headsetMode }),
      });
      if (res.ok) {
        headsetMode = Boolean(res.headset_mode);
        $("headset-mode-btn")?.classList.toggle("active", headsetMode);
        showToast(headsetMode ? "🎧 Modo Fone ativo (Barge-In ultrarrápido)." : "🔊 Modo Alto-Falante (Anti-eco reforçado).");
      }
    }

    async function startRecording() {
      if (isRecording) return;
      if (!navigator.mediaDevices?.getUserMedia) {
        showToast("Microfone indisponível neste navegador.");
        return;
      }
      try {
        stopAllSpeech();
        pttCancelledByUser = false;
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        recordedChunks = [];
        mediaRecorder = new MediaRecorder(stream);
        mediaRecorder.ondataavailable = (ev) => { if (ev.data.size > 0) recordedChunks.push(ev.data); };
        mediaRecorder.onstop = async () => {
          detachMicAnalyser();
          stream.getTracks().forEach((t) => t.stop());
          if (pttCancelledByUser) {
            pttCancelledByUser = false;
            return;
          }
          const blob = new Blob(recordedChunks, { type: mediaRecorder.mimeType || "audio/webm" });
          if (blob.size < 400) {
            applyState("idle", "Pronto.");
            return;
          }
          applyState("thinking", "Transcrevendo áudio...");
          try {
            const res = await fetch("/api/voice/transcribe", {
              method: "POST",
              headers: authHeaders({ "X-Audio-Filename": "ptt.webm", "X-Manual-PTT": "1" }),
              body: blob,
            });
            const data = await res.json();
            if (data.ok && data.text) {
              sendCommand(data.text);
            } else {
              showToast(data.error || "Não foi possível transcrever.");
              applyState("idle", "Pronto.");
            }
          } catch (err) {
            showToast(`Erro na transcrição: ${err.message}`);
            applyState("idle", "Pronto.");
          }
        };
        mediaRecorder.start();
        isRecording = true;
        attachMicAnalyser(stream);
        $("ptt-btn")?.classList.add("recording");
        if ($("ptt-label")) $("ptt-label").textContent = "Gravando";
        applyState("listening", "Gravando sua voz...");
      } catch (err) {
        showToast(`Permissão de microfone negada: ${err.message}`);
      }
    }

    function stopRecording() {
      if (!isRecording || !mediaRecorder) return;
      isRecording = false;
      detachMicAnalyser();
      setAudioEnergy(0.08, "idle");
      $("ptt-btn")?.classList.remove("recording");
      if ($("ptt-label")) $("ptt-label").textContent = "Segurar";
      try { mediaRecorder.stop(); } catch (_) {}
    }

    // Gravação com Duplex Guard estrito (Comms Dock HQ): bloqueia durante SPEAKING + cooldown pós-fala
    async function startGatedRecording({ onTranscript, onStateChange } = {}) {
      if (isGatedRecording) return false;
      const localCheck = isAudioGateBlocked();
      if (localCheck.blocked) {
        onStateChange?.("blocked", localCheck);
        showToast(
          localCheck.reason === "speaking"
            ? "Duplex Guard: aguarde o J.A.R.V.I.S. terminar de falar."
            : `Duplex Guard: cooldown anti-eco (${localCheck.remainingMs} ms).`,
          2200
        );
        return false;
      }
      // Confirma também no AudioGate do backend antes de abrir o microfone
      try {
        const srv = await apiJson("/api/voice/gate");
        const g = srv?.audio_gate;
        if (g?.mic_blocked || g?.speaking) {
          const info = {
            blocked: true,
            reason: g.block_reason || (g.speaking ? "speaking" : "post_speech_cooldown"),
            remainingMs: Number(g.remaining_cooldown_ms || 0),
          };
          onStateChange?.("blocked", info);
          showToast(`Duplex Guard ativo (${info.reason}) — microfone bloqueado para zero auto-escuta.`, 2400);
          return false;
        }
      } catch (_) {}

      if (!navigator.mediaDevices?.getUserMedia) {
        showToast("Microfone indisponível neste navegador.");
        return false;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        gatedChunks = [];
        gatedOnStateChange = onStateChange || null;
        let cancelledByGate = false;
        gatedRecorder = new MediaRecorder(stream);
        gatedRecorder._markCancelled = () => { cancelledByGate = true; };
        gatedRecorder.ondataavailable = (ev) => { if (ev.data.size > 0) gatedChunks.push(ev.data); };
        gatedRecorder.onstop = async () => {
          detachMicAnalyser();
          stream.getTracks().forEach((t) => t.stop());
          if (cancelledByGate || isAudioGateBlocked().blocked) {
            onStateChange?.("blocked", isAudioGateBlocked());
            return;
          }
          const blob = new Blob(gatedChunks, { type: gatedRecorder.mimeType || "audio/webm" });
          if (blob.size < 400) {
            onStateChange?.("idle");
            applyState("idle", "Pronto.");
            return;
          }
          onStateChange?.("transcribing");
          applyState("thinking", "Transcrevendo áudio (Duplex Guard)...");
          try {
            const res = await fetch("/api/voice/transcribe", {
              method: "POST",
              headers: authHeaders({ "X-Audio-Filename": "hq_comms.webm", "X-Respect-Gate": "1" }),
              body: blob,
            });
            const data = await res.json();
            if (data.blocked) {
              onStateChange?.("blocked", { blocked: true, reason: data.block_reason || "echo", remainingMs: data.remaining_cooldown_ms || 0 });
              showToast(data.error || "Duplex Guard descartou possível eco.", 2600);
              applyState("idle", "Pronto.");
              return;
            }
            if (data.ok && data.text) {
              onStateChange?.("idle");
              if (typeof onTranscript === "function") onTranscript(data.text);
              else sendCommand(data.text);
            } else {
              onStateChange?.("idle");
              showToast(data.error || "Não foi possível transcrever.");
              applyState("idle", "Pronto.");
            }
          } catch (err) {
            onStateChange?.("idle");
            showToast(`Erro na transcrição: ${err.message}`);
            applyState("idle", "Pronto.");
          }
        };
        gatedRecorder.start();
        isGatedRecording = true;
        attachMicAnalyser(stream);
        onStateChange?.("recording");
        applyState("listening", "Gravando (Comms Dock • Duplex Guard)...");
        return true;
      } catch (err) {
        onStateChange?.("idle");
        showToast(`Permissão de microfone negada: ${err.message}`);
        return false;
      }
    }

    function stopGatedRecording(cancelled = false) {
      if (!isGatedRecording || !gatedRecorder) return;
      isGatedRecording = false;
      detachMicAnalyser();
      setAudioEnergy(0.08, "idle");
      if (cancelled && typeof gatedRecorder._markCancelled === "function") {
        gatedRecorder._markCancelled();
      }
      try { gatedRecorder.stop(); } catch (_) {}
      if (cancelled) gatedOnStateChange?.("blocked", isAudioGateBlocked());
    }

    function bind() {
      $("handsfree-btn")?.addEventListener("click", triggerHandsFreeListen);
      $("barge-in-btn")?.addEventListener("click", triggerBargeIn);
      $("headset-mode-btn")?.addEventListener("click", toggleHeadsetMode);
      const ptt = $("ptt-btn");
      ptt?.addEventListener("mousedown", startRecording);
      ptt?.addEventListener("mouseup", stopRecording);
      ptt?.addEventListener("touchstart", (e) => { e.preventDefault(); startRecording(); });
      ptt?.addEventListener("touchend", (e) => { e.preventDefault(); stopRecording(); });
      $("stop-speech-btn")?.addEventListener("click", () => { stopAllSpeech(); showToast("Fala silenciada."); });
    }

    return {
      stopAllSpeech,
      cancelListening,
      enqueueStreamedSentence,
      speakBrowserTTS,
      speakResponseFull,
      triggerHandsFreeListen,
      triggerBargeIn,
      toggleHeadsetMode,
      startRecording,
      stopRecording,
      startGatedRecording,
      stopGatedRecording,
      isAudioGateBlocked,
      onGateChange,
      isStreamedVoiceActive: () => streamedTtsRunning || streamedTtsDone,
      bind,
    };
  }

  window.JarvisHUD.createVoiceModule = createVoiceModule;
})();
