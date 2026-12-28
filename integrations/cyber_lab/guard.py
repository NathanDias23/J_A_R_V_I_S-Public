"""Trava obrigatória de perímetro do Laboratório de Cibersegurança (somente alvos locais autorizados)."""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urlparse

_ALLOWED_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_CONTAINER_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")


class LabTargetGuard:
    """Garante de forma inegociável que o Lab WSL atue APENAS em localhost / loopback / containers locais.

    Qualquer IP público, endereço LAN externo ou domínio externo é bloqueado imediatamente.
    """

    @staticmethod
    def _is_strictly_loopback_host(host: str) -> bool:
        low = (host or "").strip().lower().strip("[]")
        if not low:
            return False
        if low in _ALLOWED_LOOPBACK_HOSTS:
            return True
        try:
            ip = ipaddress.ip_address(low)
            return bool(ip.is_loopback)
        except ValueError:
            pass
        # Domínios externos são rejeitados diretamente sem tentar resolver fora de localhost
        if low.endswith(".localhost"):
            return True
        try:
            infos = socket.getaddrinfo(low, None, proto=socket.IPPROTO_TCP)
            if not infos:
                return False
            for info in infos:
                addr = info[4][0].split("%")[0]
                if not ipaddress.ip_address(addr).is_loopback:
                    return False
            return True
        except OSError:
            return False

    @classmethod
    def validate_http_target(cls, raw_target: str) -> tuple[bool, str]:
        """Valida URL/host para auditoria defensiva local (somente http/https em loopback)."""
        clean = (raw_target or "").strip()
        if not clean:
            return False, "Alvo vazio. Informe uma URL local (ex.: http://127.0.0.1:8765 ou http://localhost:3000)."
        if "://" not in clean:
            clean = f"http://{clean}"
        try:
            parsed = urlparse(clean)
        except ValueError as exc:
            return False, f"URL malformada: {exc}"
        if parsed.scheme.lower() not in {"http", "https"}:
            return False, f"Esquema bloqueado no Lab: '{parsed.scheme}'."
        host = (parsed.hostname or "").strip().lower()
        if not cls._is_strictly_loopback_host(host):
            return (
                False,
                f"TRAVA DE SEGURANÇA ATIVADA: alvo externo '{host}' BLOQUEADO. "
                "O Lab WSL opera exclusivamente em alvos locais autorizados (127.0.0.1 / localhost / ::1).",
            )
        return True, clean

    @classmethod
    def validate_container_name(cls, name: str) -> tuple[bool, str]:
        clean = (name or "").strip()
        if not clean or not _CONTAINER_NAME_RE.match(clean):
            return False, "Nome de container Docker local inválido."
        return True, clean
