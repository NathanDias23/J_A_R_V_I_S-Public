"""Benchmark de latência real (ou simulada via --dry-run) de TTFT e TTFA do J.A.R.V.I.S.

Mede p50 e p95 de:
- TTFT (Time-To-First-Token): tempo até o primeiro fragmento limpo de resposta do LLM
  (já filtrado de blocos de raciocínio <think>/<thinking>).
- TTFA (Time-To-First-Audio): tempo até os primeiros bytes de áudio da primeira sentença
  serem sintetizados pelo motor TTS (sem reproduzir nos alto-falantes).

Uso com suas chaves (.env + config.json):
    python scripts/benchmark_latency.py --runs 10 --tts-engine auto

Uso offline simulado (zero rede, zero .env, zero áudio real):
    python scripts/benchmark_latency.py --dry-run --runs 5
"""

from __future__ import annotations

import argparse
import io
import json
import math
import statistics
import sys
import threading
import time
import wave
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.ack import SentenceStreamBuffer  # noqa: E402
from core.config import JarvisConfig, load_config  # noqa: E402
from core.llm import MultiProviderLLMRouter  # noqa: E402
from core.llm_types import LLMMessage, LLMResponse  # noqa: E402
from core.prompts import build_jarvis_system_prompt  # noqa: E402
from core.security import redact_pii_and_secrets  # noqa: E402
from core.version import APP_VERSION, VERSION_TAG  # noqa: E402
from voice.controller import VoiceController  # noqa: E402
from voice.speech_prep import sanitize_text_for_speech  # noqa: E402

DEFAULT_PROMPT = "Explique em duas frases curtas o status operacional do sistema."


@dataclass(frozen=True)
class LatencySample:
    run_index: int
    success: bool
    provider: str
    model: str
    tts_engine: str
    ttft_ms: float | None
    first_sentence_ms: float | None
    ttfa_ms: float | None
    total_ms: float
    audio_bytes: int = 0
    response_chars: int = 0
    error: str = ""


def percentile(values: list[float], p: float) -> float | None:
    """Calcula percentil p (0..100) com interpolação linear padrão (R-7)."""
    if not values:
        return None
    if not (0.0 <= p <= 100.0):
        raise ValueError(f"Percentil fora do intervalo [0, 100]: {p}")
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (p / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] + (ordered[hi] - ordered[lo]) * frac


def summarize_metric(values: list[float]) -> dict[str, float | int | None]:
    """Resume uma série de latências em ms (count, min, p50, p95, max, mean)."""
    if not values:
        return {"count": 0, "min_ms": None, "p50_ms": None, "p95_ms": None, "max_ms": None, "mean_ms": None}
    return {
        "count": len(values),
        "min_ms": round(min(values), 2),
        "p50_ms": round(percentile(values, 50.0) or 0.0, 2),
        "p95_ms": round(percentile(values, 95.0) or 0.0, 2),
        "max_ms": round(max(values), 2),
        "mean_ms": round(statistics.fmean(values), 2),
    }


def _build_silent_wav_bytes(duration_ms: int = 40, sample_rate: int = 16000) -> bytes:
    """Gera bytes WAV válidos em memória para o modo --dry-run (sem hardware de áudio)."""
    frames = max(1, int(sample_rate * (duration_ms / 1000.0)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


class _DryRunLLM:
    """LLM simulado em streaming local para validar o benchmark sem rede nem chaves."""

    provider_name = "simulated_dry_run"
    model_name = "simulated-stream-v1"

    def __init__(self, *, step_delay_s: float = 0.008) -> None:
        self._step_delay_s = max(0.001, float(step_delay_s))

    def is_configured(self) -> bool:
        return True

    def chat(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        on_delta: Callable[[str], None] | None = None,
        voice_mode: bool = True,
        enable_thinking: bool = False,
    ) -> LLMResponse:
        del messages, temperature, max_tokens, voice_mode, enable_thinking
        chunks = [
            "Todos os sistemas ",
            "do núcleo operacional ",
            "estão estáveis e prontos. ",
            "Telemetria local e síntese ",
            "de voz operando normalmente.",
        ]
        for idx, chunk in enumerate(chunks):
            time.sleep(self._step_delay_s * (1.2 if idx == 0 else 0.6))
            if on_delta is not None:
                on_delta(chunk)
        return LLMResponse(
            success=True,
            content="".join(chunks),
            model=self.model_name,
            provider=self.provider_name,
        )


class _DryRunTTS:
    """TTS simulado em memória para medir TTFA no modo --dry-run sem áudio real."""

    name = "simulated_tts"

    def __init__(self, *, synth_delay_s: float = 0.012) -> None:
        self._synth_delay_s = max(0.001, float(synth_delay_s))

    def is_available(self) -> bool:
        return True

    def synthesize_bytes(self, text: str, rate: int = 185, volume: float = 0.9) -> tuple[bytes, str] | None:
        del rate, volume
        if not text.strip():
            return None
        time.sleep(self._synth_delay_s)
        return _build_silent_wav_bytes(duration_ms=40), "audio/wav"


def measure_single_run(
    *,
    run_index: int,
    llm: Any,
    tts_engine: Any,
    messages: list[LLMMessage],
    max_tokens: int = 120,
    rate: int = 185,
    volume: float = 0.9,
    clock: Callable[[], float] = time.perf_counter,
) -> LatencySample:
    """Executa uma medição completa de TTFT, primeira sentença e TTFA."""
    sentence_buffer = SentenceStreamBuffer(min_sentence_chars=22)
    t0 = clock()
    t_first_token: float | None = None
    t_first_sentence: float | None = None
    t_first_audio: float | None = None
    audio_size = 0
    tts_started = False
    tts_error = ""
    tts_thread: threading.Thread | None = None
    tts_lock = threading.Lock()

    tts_name = getattr(tts_engine, "name", "none") if tts_engine is not None else "none"
    tts_enabled = tts_engine is not None and tts_name != "none" and bool(tts_engine.is_available())

    def _run_first_tts(sentence_text: str) -> None:
        nonlocal t_first_audio, audio_size, tts_error
        spoken = sanitize_text_for_speech(sentence_text, max_chars=500)
        if not spoken:
            return
        try:
            synth = tts_engine.synthesize_bytes(spoken, rate=rate, volume=volume)
            if synth is not None and synth[0]:
                t_done = clock()
                with tts_lock:
                    t_first_audio = t_done
                    audio_size = len(synth[0])
            else:
                with tts_lock:
                    tts_error = f"Motor TTS '{tts_name}' não retornou bytes de áudio."
        except Exception as exc:  # noqa: BLE001
            with tts_lock:
                tts_error = redact_pii_and_secrets(f"Falha TTS ({tts_name}): {exc}")

    def _trigger_tts_once(sentence_text: str) -> None:
        nonlocal tts_started, t_first_sentence, tts_thread
        if tts_started:
            return
        t_first_sentence = clock()
        tts_started = True
        if not tts_enabled:
            return
        tts_thread = threading.Thread(target=_run_first_tts, args=(sentence_text,), daemon=True)
        tts_thread.start()

    def _on_delta(delta: str) -> None:
        nonlocal t_first_token
        if not delta or not delta.strip():
            return
        if t_first_token is None:
            t_first_token = clock()
        for _idx, sentence in sentence_buffer.push(delta):
            _trigger_tts_once(sentence)
            break

    try:
        resp = llm.chat(
            messages,
            max_tokens=max_tokens,
            on_delta=_on_delta,
            voice_mode=True,
            enable_thinking=False,
        )
    except Exception as exc:  # noqa: BLE001
        total_ms = round((clock() - t0) * 1000.0, 2)
        return LatencySample(
            run_index=run_index,
            success=False,
            provider=getattr(llm, "provider_name", "unknown"),
            model=getattr(llm, "model_name", "unknown"),
            tts_engine=tts_name,
            ttft_ms=None,
            first_sentence_ms=None,
            ttfa_ms=None,
            total_ms=total_ms,
            error=redact_pii_and_secrets(str(exc)),
        )

    if resp.success:
        if t_first_token is None and (resp.content or "").strip():
            t_first_token = clock()
        if not tts_started:
            flushed = sentence_buffer.flush()
            first_text = flushed[0][1] if flushed else (resp.content or "").strip()
            if first_text:
                _trigger_tts_once(first_text)

    if tts_thread is not None:
        tts_thread.join(timeout=30.0)

    t_end = clock()
    ttft_ms = round((t_first_token - t0) * 1000.0, 2) if t_first_token is not None else None
    first_sent_ms = round((t_first_sentence - t0) * 1000.0, 2) if t_first_sentence is not None else None
    ttfa_ms = round((t_first_audio - t0) * 1000.0, 2) if t_first_audio is not None else None
    total_ms = round((t_end - t0) * 1000.0, 2)

    err_parts = [p for p in (redact_pii_and_secrets(resp.error or ""), tts_error) if p]
    return LatencySample(
        run_index=run_index,
        success=bool(resp.success),
        provider=str(resp.provider or getattr(llm, "provider_name", "unknown")),
        model=str(resp.model or getattr(llm, "model_name", "unknown")),
        tts_engine=tts_name,
        ttft_ms=ttft_ms,
        first_sentence_ms=first_sent_ms,
        ttfa_ms=ttfa_ms,
        total_ms=total_ms,
        audio_bytes=audio_size,
        response_chars=len(resp.content or ""),
        error=" | ".join(err_parts),
    )


def run_benchmark(
    *,
    llm: Any,
    tts_engine: Any,
    prompt: str = DEFAULT_PROMPT,
    system_prompt: str = "",
    runs: int = 5,
    warmup: int = 0,
    max_tokens: int = 120,
    rate: int = 185,
    volume: float = 0.9,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Roda warmup + N execuções e consolida p50/p95 de TTFT, primeira sentença e TTFA."""
    if runs < 1:
        raise ValueError("--runs deve ser >= 1.")
    if warmup < 0:
        raise ValueError("--warmup deve ser >= 0.")

    sys_msg = build_jarvis_system_prompt(
        system_prompt,
        prompt,
        concise=True,
        voice_mode=True,
        deep_mode=False,
    )
    messages = [
        LLMMessage(role="system", content=sys_msg),
        LLMMessage(role="user", content=prompt),
    ]

    for w_idx in range(warmup):
        measure_single_run(
            run_index=-(warmup - w_idx),
            llm=llm,
            tts_engine=tts_engine,
            messages=messages,
            max_tokens=max_tokens,
            rate=rate,
            volume=volume,
        )

    samples: list[LatencySample] = []
    for idx in range(1, runs + 1):
        samples.append(
            measure_single_run(
                run_index=idx,
                llm=llm,
                tts_engine=tts_engine,
                messages=messages,
                max_tokens=max_tokens,
                rate=rate,
                volume=volume,
            )
        )

    ok_samples = [s for s in samples if s.success]
    ttft_values = [s.ttft_ms for s in ok_samples if s.ttft_ms is not None]
    sent_values = [s.first_sentence_ms for s in ok_samples if s.first_sentence_ms is not None]
    ttfa_values = [s.ttfa_ms for s in ok_samples if s.ttfa_ms is not None]
    total_values = [s.total_ms for s in ok_samples]

    providers_used = sorted({s.provider for s in ok_samples if s.provider})
    models_used = sorted({s.model for s in ok_samples if s.model})
    tts_name = getattr(tts_engine, "name", "none") if tts_engine is not None else "none"

    return {
        "version": APP_VERSION,
        "version_tag": VERSION_TAG,
        "dry_run": dry_run,
        "prompt": prompt,
        "runs_requested": runs,
        "warmup_runs": warmup,
        "runs_succeeded": len(ok_samples),
        "runs_failed": len(samples) - len(ok_samples),
        "providers": providers_used,
        "models": models_used,
        "tts_engine": tts_name,
        "ttft": summarize_metric(ttft_values),
        "first_sentence": summarize_metric(sent_values),
        "ttfa": summarize_metric(ttfa_values),
        "total": summarize_metric(total_values),
        "samples": [asdict(s) for s in samples],
    }


def format_report(report: dict[str, Any]) -> str:
    """Formata o relatório do benchmark em tabela legível (compatível com Markdown e terminal)."""
    mode_label = "SIMULADO (--dry-run, offline)" if report.get("dry_run") else "REAL (chaves locais)"
    providers = ", ".join(report.get("providers") or []) or "nenhum"
    models = ", ".join(report.get("models") or []) or "nenhum"
    lines = [
        f"J.A.R.V.I.S. {report.get('version_tag', VERSION_TAG)} — Benchmark de Latência (TTFT & TTFA)",
        f"Modo: {mode_label}",
        f"Execuções: {report['runs_succeeded']}/{report['runs_requested']} OK (warmup: {report['warmup_runs']})",
        f"LLM: {providers} | Modelo(s): {models} | TTS: {report.get('tts_engine', 'none')}",
        "",
        "| Métrica | Amostras | p50 (ms) | p95 (ms) | min (ms) | max (ms) | média (ms) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    def _fmt(val: float | int | None) -> str:
        return f"{val:.2f}" if isinstance(val, (int, float)) else "n/d"

    for label, key in (
        ("Primeiro Token (TTFT)", "ttft"),
        ("Primeira Sentença", "first_sentence"),
        ("Primeiro Áudio (TTFA)", "ttfa"),
        ("Total da Resposta", "total"),
    ):
        stat = report.get(key) or {}
        lines.append(
            f"| {label} | {stat.get('count', 0)} | {_fmt(stat.get('p50_ms'))} | {_fmt(stat.get('p95_ms'))} "
            f"| {_fmt(stat.get('min_ms'))} | {_fmt(stat.get('max_ms'))} | {_fmt(stat.get('mean_ms'))} |"
        )

    errors = [s["error"] for s in report.get("samples", []) if s.get("error")]
    if errors:
        lines.append("")
        lines.append("Avisos / Erros registrados:")
        for err in dict.fromkeys(errors):
            lines.append(f"- {err}")
    return "\n".join(lines)


def _resolve_live_engines(config: JarvisConfig, tts_engine_override: str | None) -> tuple[Any, Any]:
    llm = MultiProviderLLMRouter(config.llm)
    voice_ctrl = VoiceController(
        config.voice,
        wake_word=config.assistant.wake_word,
        groq_key_rotator=getattr(llm, "rotator", None),
        groq_base_url=config.llm.base_url,
    )
    requested_tts = (tts_engine_override or "auto").strip().lower()
    tts_engine = voice_ctrl._build_tts_engine(requested_tts)
    return llm, tts_engine


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="benchmark_latency",
        description=f"Mede p50 e p95 de TTFT (primeiro token) e TTFA (primeiro áudio) no J.A.R.V.I.S. {VERSION_TAG}.",
    )
    parser.add_argument("--runs", type=int, default=5, help="Número de execuções medidas (padrão: 5).")
    parser.add_argument(
        "--warmup",
        type=int,
        default=None,
        help="Execuções iniciais descartadas (padrão: 1 em modo real, 0 em --dry-run).",
    )
    parser.add_argument("--prompt", type=str, default=DEFAULT_PROMPT, help="Prompt enviado em cada rodada.")
    parser.add_argument("--max-tokens", type=int, default=120, help="Limite de tokens por rodada (padrão: 120).")
    parser.add_argument("--config", type=str, default=None, help="Caminho para o config.json.")
    parser.add_argument("--env", type=str, default=None, help="Caminho para o arquivo .env (ignorado em --dry-run).")
    parser.add_argument(
        "--tts-engine",
        type=str,
        default="auto",
        help="Motor TTS para medir TTFA: auto, edge_tts, elevenlabs, fish_audio, windows_sapi, pyttsx3 ou none.",
    )
    parser.add_argument("--json-out", type=str, default=None, help="Salva o relatório JSON completo neste caminho.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Executa medição 100%% offline com LLM e TTS simulados (não lê .env nem acessa a rede).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except OSError:
                pass

    args = _build_parser().parse_args(argv)
    if args.runs < 1:
        print("Erro: --runs deve ser >= 1.", file=sys.stderr)
        return 2
    warmup = (0 if args.dry_run else 1) if args.warmup is None else args.warmup
    if warmup < 0:
        print("Erro: --warmup deve ser >= 0.", file=sys.stderr)
        return 2

    if args.dry_run:
        llm: Any = _DryRunLLM()
        tts_engine: Any = _DryRunTTS()
        system_prompt = ""
        rate, volume = 185, 0.9
    else:
        config = load_config(config_path=args.config, env_path=args.env, base_dir=PROJECT_ROOT)
        llm, tts_engine = _resolve_live_engines(config, args.tts_engine)
        if not llm.is_configured():
            print(
                "Erro: nenhum provedor LLM configurado (verifique seu .env ou Ollama local). "
                "Para testar o script offline, use --dry-run.",
                file=sys.stderr,
            )
            return 1
        system_prompt = config.assistant.system_prompt
        rate, volume = config.voice.rate, config.voice.volume

    report = run_benchmark(
        llm=llm,
        tts_engine=tts_engine,
        prompt=args.prompt,
        system_prompt=system_prompt,
        runs=args.runs,
        warmup=warmup,
        max_tokens=args.max_tokens,
        rate=rate,
        volume=volume,
        dry_run=args.dry_run,
    )
    print(format_report(report))

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nRelatório JSON salvo em: {out_path}")

    return 0 if report["runs_succeeded"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
