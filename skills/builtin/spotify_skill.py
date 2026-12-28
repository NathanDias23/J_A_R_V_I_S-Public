"""Skill de controle de música e Spotify."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from skills.base import BaseSkill

_SPOTIFY_SEARCH_RE = re.compile(
    r"^(?:tocar|colocar|buscar|ouvir)\s+(.+?)\s+no\s+spotify$"
)


class SpotifyControlSkill(BaseSkill):
    name = "spotify_control"
    description = "Controla música/Spotify (tocar, pausar, avançar, voltar e abrir busca)."
    priority = 25
    examples = (
        "tocar música",
        "pausar música",
        "próxima música",
        "tocar lo-fi no spotify",
        "status spotify",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if text in {
            "tocar musica",
            "pausar musica",
            "pausar",
            "play",
            "pause",
            "continuar musica",
            "proxima musica",
            "pular musica",
            "avancar musica",
            "musica anterior",
            "voltar musica",
            "abrir spotify",
            "status spotify",
        }:
            return 0.96
        if _SPOTIFY_SEARCH_RE.match(text):
            return 0.96
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        spotify = context.spotify
        if spotify is None:
            return ActionResult(success=False, message="Adaptador Spotify não inicializado.")

        text = request.normalized_text
        if text == "status spotify":
            return ActionResult(success=True, message=spotify.status_summary())
        if text == "abrir spotify":
            return spotify.open_spotify()
        if text in {"tocar musica", "pausar musica", "pausar", "play", "pause", "continuar musica"}:
            return spotify.play_pause()
        if text in {"proxima musica", "pular musica", "avancar musica"}:
            return spotify.next_track()
        if text in {"musica anterior", "voltar musica"}:
            return spotify.previous_track()
        if match := _SPOTIFY_SEARCH_RE.match(text):
            raw_query = request.cleaned_text
            raw_m = re.match(r"^(?:tocar|colocar|buscar|ouvir)\s+(.+?)\s+no\s+spotify$", raw_query, re.IGNORECASE)
            query = raw_m.group(1).strip() if raw_m else match.group(1).strip()
            return spotify.search_and_open(query)

        return ActionResult(success=False, message="Comando de música não reconhecido.")
