"""Controlador de mídia/Spotify: controle imediato via Windows + gancho para Spotify Web API."""

from __future__ import annotations

import ctypes
import logging
import platform
import webbrowser
from pathlib import Path
from urllib.parse import quote

from core.config import IntegrationsConfig
from core.logging_config import AuditLogger
from core.models import ActionResult

# Códigos virtuais de teclas de mídia do Windows (Win32)
_VK_MEDIA_NEXT_TRACK = 0xB0
_VK_MEDIA_PREV_TRACK = 0xB1
_VK_MEDIA_PLAY_PAUSE = 0xB3
_KEYEVENTF_KEYUP = 0x0002


class SpotifyController:
    """Controla reprodução local (Spotify/mídia Windows) e prepara gancho OAuth para Spotify Web API."""

    def __init__(
        self,
        integrations_config: IntegrationsConfig,
        audit_logger: AuditLogger,
        pc_controller=None,
        dry_run: bool = False,
        data_dir: Path | None = None,
    ) -> None:
        self._config = integrations_config
        self._audit = audit_logger
        self._pc = pc_controller
        self._dry_run = dry_run
        self._data_dir = (data_dir or Path("data")).resolve()
        self._sp_client = None
        self._logger = logging.getLogger("jarvis.integrations.spotify")

    def _get_spotipy_client(self):
        if self._dry_run or not self.is_api_configured():
            return None
        if self._sp_client is not None:
            return self._sp_client
        try:
            import spotipy  # type: ignore[import-not-found]
            from spotipy.oauth2 import SpotifyOAuth  # type: ignore[import-not-found]

            self._data_dir.mkdir(parents=True, exist_ok=True)
            auth = SpotifyOAuth(
                client_id=self._config.spotify_client_id,
                client_secret=self._config.spotify_client_secret,
                redirect_uri=self._config.spotify_redirect_uri,
                scope="user-read-playback-state user-modify-playback-state user-read-currently-playing",
                open_browser=False,
                cache_path=str(self._data_dir / ".spotify_cache"),
            )
            # Evita travar HUD/daemon aguardando input() interativo no stdin se ainda não há token OAuth em cache
            if not auth.get_cached_token():
                self._logger.debug("Spotify OAuth sem token em cache; usando fallback não-bloqueante.")
                return None
            self._sp_client = spotipy.Spotify(auth_manager=auth)
            return self._sp_client
        except Exception as exc:  # noqa: BLE001
            self._logger.debug("Spotify Web API indisponível (usando controle local): %s", exc)
            return None

    def is_api_configured(self) -> bool:
        return bool(self._config.spotify_client_id and self._config.spotify_client_secret)

    def status_summary(self) -> str:
        api_txt = (
            "credenciais Spotify Web API configuradas"
            if self.is_api_configured()
            else "controle local de mídia ativo (defina SPOTIFY_CLIENT_ID/SECRET no .env para API avançada)"
        )
        return f"Spotify: {api_txt}."

    def _send_media_key(self, vk_code: int, action_name: str, label: str) -> ActionResult:
        if not self._dry_run and platform.system().lower() == "windows":
            try:
                user32 = ctypes.windll.user32  # type: ignore[attr-defined]
                user32.keybd_event(vk_code, 0, 0, 0)
                user32.keybd_event(vk_code, 0, _KEYEVENTF_KEYUP, 0)
            except Exception as exc:  # noqa: BLE001
                self._logger.warning("Erro ao enviar tecla de mídia: %s", exc)
                return ActionResult(success=False, message=f"Falha ao controlar mídia: {exc}")

        self._audit.record(
            action=action_name,
            target="spotify_media",
            status="dry_run" if self._dry_run else "success",
            details=label,
        )
        return ActionResult(success=True, message=label, audit_logged=True)

    def play_pause(self) -> ActionResult:
        return self._send_media_key(_VK_MEDIA_PLAY_PAUSE, "media_play_pause", "Reprodução alternada (Play/Pause).")

    def next_track(self) -> ActionResult:
        return self._send_media_key(_VK_MEDIA_NEXT_TRACK, "media_next", "Avançando para a próxima faixa.")

    def previous_track(self) -> ActionResult:
        return self._send_media_key(_VK_MEDIA_PREV_TRACK, "media_previous", "Voltando para a faixa anterior.")

    def open_spotify(self) -> ActionResult:
        if self._pc is not None:
            res = self._pc.open_application("spotify")
            if res.success:
                return res
        if not self._dry_run:
            webbrowser.open("https://open.spotify.com")
        self._audit.record(
            action="open_spotify_web",
            target="https://open.spotify.com",
            status="dry_run" if self._dry_run else "success",
            details="Spotify Web aberto no navegador padrão.",
        )
        return ActionResult(success=True, message="Abrindo Spotify Web no navegador.", audit_logged=True)

    def search_and_open(self, query: str) -> ActionResult:
        clean = query.strip()
        if not clean:
            return self.open_spotify()

        # Tenta reproduzir diretamente via Spotify Web API se spotipy + OAuth estiverem prontos
        sp = self._get_spotipy_client()
        if sp is not None:
            try:
                res = sp.search(q=clean, type="track", limit=1)
                tracks = ((res or {}).get("tracks") or {}).get("items") or []
                if tracks:
                    track = tracks[0]
                    sp.start_playback(uris=[track["uri"]])
                    artists = ", ".join(a.get("name", "") for a in track.get("artists") or [])
                    label = f"Tocando no Spotify: {track['name']} — {artists}"
                    self._audit.record(action="spotify_api_play", target=clean, status="success", details=label)
                    return ActionResult(success=True, message=label, data={"uri": track["uri"]}, audit_logged=True)
            except Exception as exc:  # noqa: BLE001
                self._logger.debug("Fallback para Spotify Web após erro na API: %s", exc)

        url = f"https://open.spotify.com/search/{quote(clean)}"
        if not self._dry_run:
            webbrowser.open(url)
        self._audit.record(
            action="spotify_search",
            target=clean,
            status="dry_run" if self._dry_run else "success",
            details=f"Busca aberta no Spotify: {url}",
        )
        return ActionResult(
            success=True,
            message=f"Abrindo busca no Spotify para '{clean}'.",
            data={"url": url},
            audit_logged=True,
        )
