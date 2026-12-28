"""Skill para controlar o módulo de voz (modo texto/híbrido/voz, volume e velocidade)."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from skills.base import BaseSkill

_VOLUME_RE = re.compile(r"^(?:volume(?:\s+da)?\s+voz|ajustar\s+volume)\s+(\d+(?:[.,]\d+)?)%?$")
_RATE_RE = re.compile(r"^(?:velocidade(?:\s+da)?\s+voz|ajustar\s+velocidade)\s+(\d+)$")
_CLAP_SENS_RE = re.compile(r"^sensibilidade\s+(?:das\s+|de\s+)?(?:duas\s+)?palmas?\s+(\d+(?:[.,]\d+)?)%?$")
_ENGINE_RE = re.compile(
    r"^(?:usar|trocar|definir)\s+(?:voz|tts)\s+(elevenlabs|fish\s*audio|fish_audio|edge_tts|edge|neural|windows_sapi|windows|pyttsx3|auto|none|silenciosa)$"
)


class VoiceControlSkill(BaseSkill):
    name = "voice_control"
    description = "Controla modo texto/híbrido/voz, volume e velocidade do sintetizador de voz."
    priority = 45
    examples = (
        "status voz",
        "modo hibrido",
        "modo texto",
        "volume voz 80",
        "velocidade voz 190",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if text in {
            "status voz",
            "status da voz",
            "modo texto",
            "modo hibrido",
            "modo voz",
            "ativar voz",
            "desativar voz",
            "silenciar voz",
            "ativar duas palmas",
            "ativar palmas",
            "desativar duas palmas",
            "desativar palmas",
            "status palmas",
            "status duas palmas",
            "ativar escuta continua",
            "ativar wake word",
            "ativar ei jarvis",
            "desativar escuta continua",
            "desativar wake word",
            "desativar ei jarvis",
            "status escuta continua",
            "status wake word",
        }:
            return 0.96
        if _VOLUME_RE.match(text) or _RATE_RE.match(text) or _ENGINE_RE.match(text) or _CLAP_SENS_RE.match(text):
            return 0.95
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        text = request.normalized_text
        voice = context.voice

        if text in {"status voz", "status da voz"}:
            return ActionResult(success=True, message=f"Módulo de voz: {voice.status_summary()}.")

        clap = getattr(context, "clap_detector", None)
        if text in {"status palmas", "status duas palmas"}:
            if clap is None:
                return ActionResult(success=False, message="Detector de duas palmas não inicializado.")
            st = clap.status_dict()
            state_lbl = "OUVINDO" if st["running"] else ("HABILITADO (pausado)" if st["enabled"] else "DESATIVADO")
            return ActionResult(
                success=True,
                message=(
                    f"Detector de Duas Palmas: {state_lbl} | sensibilidade={int(st['sensitivity']*100)}% "
                    f"| janela={st['min_gap_ms']}-{st['max_gap_ms']}ms | ativações={st['triggers_count']}."
                ),
                data={"clap": st},
            )

        if text in {"ativar duas palmas", "ativar palmas"}:
            if clap is None:
                return ActionResult(success=False, message="Detector de duas palmas não inicializado.")
            ok, msg = clap.set_enabled(True)
            return ActionResult(success=ok, message=msg, data={"clap": clap.status_dict()})

        if text in {"desativar duas palmas", "desativar palmas"}:
            if clap is None:
                return ActionResult(success=False, message="Detector de duas palmas não inicializado.")
            ok, msg = clap.set_enabled(False)
            return ActionResult(success=ok, message=msg, data={"clap": clap.status_dict()})

        if match := _CLAP_SENS_RE.match(text):
            if clap is None:
                return ActionResult(success=False, message="Detector de duas palmas não inicializado.")
            raw_num = float(match.group(1).replace(",", "."))
            ok, msg = clap.set_sensitivity(raw_num)
            return ActionResult(success=ok, message=msg, data={"clap": clap.status_dict()})

        wake_listener = getattr(context, "wake_listener", None)
        if text in {"ativar escuta continua", "ativar wake word", "ativar ei jarvis"}:
            if wake_listener is None:
                return ActionResult(success=False, message="Listener de wake-word contínua não inicializado.")
            ok, msg = wake_listener.set_enabled(True)
            return ActionResult(success=ok, message=msg, data={"wake_listener": wake_listener.status_dict()})

        if text in {"desativar escuta continua", "desativar wake word", "desativar ei jarvis"}:
            if wake_listener is None:
                return ActionResult(success=False, message="Listener de wake-word contínua não inicializado.")
            ok, msg = wake_listener.set_enabled(False)
            return ActionResult(success=ok, message=msg, data={"wake_listener": wake_listener.status_dict()})

        if text in {"status escuta continua", "status wake word"}:
            if wake_listener is None:
                return ActionResult(success=False, message="Listener de wake-word contínua não inicializado.")
            st = wake_listener.status_dict()
            lbl = "OUVINDO" if st["running"] else "DESATIVADA"
            return ActionResult(
                success=True,
                message=f"Escuta contínua ('Ei, {st['wake_word'].upper()}'): {lbl} | ativações={st['triggers_count']}.",
                data={"wake_listener": st},
            )

        if text in {"modo texto", "desativar voz", "silenciar voz"}:
            ok, msg = voice.set_mode("text")
            return ActionResult(success=ok, message=msg)

        if text in {"modo hibrido", "ativar voz"}:
            ok, msg = voice.set_mode("hybrid")
            return ActionResult(success=ok, message=msg)

        if text == "modo voz":
            ok, msg = voice.set_mode("voice")
            return ActionResult(success=ok, message=msg)

        if match := _VOLUME_RE.match(text):
            raw_num = float(match.group(1).replace(",", "."))
            ok, msg = voice.set_volume(raw_num)
            return ActionResult(success=ok, message=msg)

        if match := _RATE_RE.match(text):
            rate = int(match.group(1))
            ok, msg = voice.set_rate(rate)
            return ActionResult(success=ok, message=msg)

        if match := _ENGINE_RE.match(text):
            raw_eng = match.group(1).strip().replace(" ", "_")
            aliases = {
                "windows": "windows_sapi",
                "silenciosa": "none",
                "fishaudio": "fish_audio",
                "edge": "edge_tts",
                "neural": "edge_tts",
            }
            ok, msg = voice.set_tts_engine(aliases.get(raw_eng, raw_eng))
            return ActionResult(success=ok, message=msg)

        return ActionResult(success=False, message="Comando de voz não reconhecido.")
