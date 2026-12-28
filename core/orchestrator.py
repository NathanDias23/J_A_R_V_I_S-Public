"""Orquestrador principal do JARVIS: ciclo de vida, estados HUD, memória, LLM, skills e confirmações."""

from __future__ import annotations

import logging
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from core.ack import FastAckEngine
from core.config import JarvisConfig
from core.events import Event, EventBus
from core.logging_config import AuditLogger, shutdown_logging
from core.models import (
    ActionResult,
    AssistantResponse,
    AssistantState,
    ChannelType,
    PendingConfirmation,
    UserRequest,
    utc_now,
)
from core.permissions import PermissionPolicy
from core.router import IntentRouter, normalize_text, parse_user_request
from core.version import VERSION_TAG

_CONFIRM_TOKENS = {
    "s",
    "sim",
    "confirmo",
    "confirmar",
    "pode executar",
    "executar",
    "autorizo",
    "ok",
    "yes",
}
_CANCEL_TOKENS = {
    "n",
    "nao",
    "cancelar",
    "cancela",
    "abortar",
    "aborta",
    "parar",
    "no",
}
_EXECUTING_SKILLS = {
    "pc_control",
    "spotify_control",
    "research_knowledge",
    "gods_eye",
    "agents_maestri",
    "polyglot_evolution",
    "business_growth",
}
_LOCAL_CHANNELS: frozenset[ChannelType] = frozenset(
    {ChannelType.TERMINAL, ChannelType.HUD, ChannelType.VOICE}
)
_REMOTE_DENIED_SKILLS: frozenset[str] = frozenset(
    {
        "pc_control",
        "mausbot_automation",
        "polyglot_evolution",
        "cyber_lab_wsl",
        "spotify_control",
    }
)
_REMOTE_APPROVE_RE = re.compile(r"^(?:aprovar|liberar)\s+remoto\s+(rem-[a-f0-9]+)$")
_REMOTE_DENY_RE = re.compile(r"^(?:negar|recusar|cancelar)\s+remoto\s+(rem-[a-f0-9]+)$")
_REMOTE_PILOT_OR_MUTATION_RE = re.compile(
    r"\b(?:pilot|rotina|armar|desarmar|ativar|desativar|input|desktop)\b"
)


@dataclass
class SkillExecutionContext:
    """Contexto injetado nas skills para acesso limpo aos módulos do sistema."""

    config: JarvisConfig
    event_bus: EventBus
    permissions: PermissionPolicy
    audit_logger: AuditLogger
    memory: Any
    knowledge_base: Any
    pc_controller: Any
    sensors: dict[str, Any]
    voice: Any
    router: IntentRouter
    llm: Any = None
    spotify: Any = None
    sub_agents: Any = None
    background: Any = None
    clap_detector: Any = None
    maestri: Any = None
    polyglot: Any = None
    triage: Any = None
    email_connector: Any = None
    whatsapp_connector: Any = None
    doctor: Any = None
    audio_gate: Any = None
    wake_listener: Any = None
    office: Any = None
    business: Any = None
    gesture_3d: Any = None
    scheduler: Any = None
    self_evolution: Any = None
    mausbot: Any = None
    cyber_lab: Any = None
    multi_ai: Any = None
    hands_free: Any = None
    openjarvis: Any = None
    openultron: Any = None


class JarvisOrchestrator:
    """Núcleo executivo do assistente JARVIS com máquina de estados em tempo real."""

    def __init__(
        self,
        config: JarvisConfig,
        event_bus: EventBus,
        permissions: PermissionPolicy,
        audit_logger: AuditLogger,
        memory: Any,
        knowledge_base: Any,
        pc_controller: Any,
        sensors: dict[str, Any],
        voice: Any,
        router: IntentRouter,
        llm: Any = None,
        spotify: Any = None,
        sub_agents: Any = None,
        background: Any = None,
        clap_detector: Any = None,
        maestri: Any = None,
        polyglot: Any = None,
        triage: Any = None,
        email_connector: Any = None,
        whatsapp_connector: Any = None,
        doctor: Any = None,
        audio_gate: Any = None,
        wake_listener: Any = None,
        office: Any = None,
        business: Any = None,
        gesture_3d: Any = None,
        scheduler: Any = None,
        self_evolution: Any = None,
        mausbot: Any = None,
        cyber_lab: Any = None,
        multi_ai: Any = None,
        openjarvis: Any = None,
        openultron: Any = None,
    ) -> None:
        self.config = config
        self.event_bus = event_bus
        self.permissions = permissions
        self.audit_logger = audit_logger
        self.memory = memory
        self.knowledge_base = knowledge_base
        self.pc_controller = pc_controller
        self.sensors = sensors
        self.voice = voice
        self.router = router
        self.llm = llm
        self.spotify = spotify
        self.sub_agents = sub_agents
        self.background = background
        self.clap_detector = clap_detector
        self.maestri = maestri
        self.polyglot = polyglot
        self.triage = triage
        self.email_connector = email_connector
        self.whatsapp_connector = whatsapp_connector
        self.doctor = doctor
        self.audio_gate = audio_gate
        self.wake_listener = wake_listener
        self.office = office
        self.business = business
        self.gesture_3d = gesture_3d
        self.scheduler = scheduler
        self.self_evolution = self_evolution
        self.mausbot = mausbot
        self.cyber_lab = cyber_lab
        self.multi_ai = multi_ai
        self.hands_free: Any = None
        self.openjarvis = openjarvis
        self.openultron = openultron

        self._logger = logging.getLogger("jarvis.orchestrator")
        self._lock = threading.RLock()
        self._pending_confirmations: dict[str, PendingConfirmation] = {}
        self._remote_local_approvals: dict[str, dict[str, Any]] = {}
        self._state: AssistantState = AssistantState.IDLE
        self._state_detail: str = "Sistemas operacionais."
        self._active_requests = 0

        self._context = SkillExecutionContext(
            config=config,
            event_bus=event_bus,
            permissions=permissions,
            audit_logger=audit_logger,
            memory=memory,
            knowledge_base=knowledge_base,
            pc_controller=pc_controller,
            sensors=sensors,
            voice=voice,
            router=router,
            llm=llm,
            spotify=spotify,
            sub_agents=sub_agents,
            background=background,
            clap_detector=clap_detector,
            maestri=maestri,
            polyglot=polyglot,
            triage=triage,
            email_connector=email_connector,
            whatsapp_connector=whatsapp_connector,
            doctor=doctor,
            audio_gate=audio_gate,
            wake_listener=wake_listener,
            office=office,
            business=business,
            gesture_3d=gesture_3d,
            scheduler=scheduler,
            self_evolution=self_evolution,
            mausbot=mausbot,
            cyber_lab=cyber_lab,
            multi_ai=multi_ai,
            openjarvis=openjarvis,
            openultron=openultron,
        )

    def attach_runtime_services(
        self,
        *,
        doctor: Any = None,
        hands_free: Any = None,
        scheduler: Any = None,
        multi_ai: Any = None,
    ) -> None:
        """Anexa serviços de runtime de forma pública e segura (sem mutar _context externamente)."""
        if doctor is not None:
            self.doctor = doctor
            self._context.doctor = doctor
        if hands_free is not None:
            self.hands_free = hands_free
            self._context.hands_free = hands_free
        if scheduler is not None:
            self.scheduler = scheduler
            self._context.scheduler = scheduler
        if multi_ai is not None:
            self.multi_ai = multi_ai
            self._context.multi_ai = multi_ai

    def trigger_double_clap(self) -> None:
        """Aciona a escuta hands-free quando o detector acústico registra duas palmas."""
        if self.hands_free is not None:
            self.hands_free.trigger_async(source="double_clap")
        else:
            self.set_state(AssistantState.WAKE_DETECTED, "Duas palmas detectadas — ouvindo você!")

    def dispatch_wake_command(self, inline_cmd: str) -> None:
        """Roteia comando inline da wake-word pelo BackgroundTaskManager ou inicia escuta hands-free."""
        clean = (inline_cmd or "").strip()
        if clean:
            if self.background is not None:
                self.background.submit(
                    title=f"Wake-word: {clean[:48]}",
                    category="voice_wake",
                    fn=lambda: self.handle_input(clean, channel=ChannelType.VOICE).text,
                )
            else:
                self.handle_input(clean, channel=ChannelType.VOICE)
        elif self.hands_free is not None:
            self.hands_free.trigger_async(source="wake_word")

    @property
    def state(self) -> AssistantState:
        return self._state

    @property
    def state_detail(self) -> str:
        return self._state_detail

    def set_state(self, state: AssistantState, detail: str = "") -> None:
        """Atualiza o estado dinâmico do JARVIS e notifica HUD/subscribers via EventBus."""
        with self._lock:
            self._state = state
            self._state_detail = detail or state.value
            current_detail = self._state_detail
        self.event_bus.publish(
            Event(
                name="state.changed",
                payload={"state": state.value, "detail": current_detail},
                source="orchestrator",
            )
        )

    def get_pending_confirmation_summary(self, user_id: str = "local_user") -> dict[str, Any] | None:
        with self._lock:
            pending = self._pending_confirmations.get(user_id)
            if pending is None:
                return None
            if pending.expires_at and utc_now() > pending.expires_at:
                self._pending_confirmations.pop(user_id, None)
                return None
            return {
                "action_id": pending.action_id,
                "action_type": pending.action_type,
                "target": pending.target,
                "summary": pending.summary,
            }

    def startup_banner(self) -> str:
        """Retorna um resumo objetivo do estado inicial do sistema ao subir o JARVIS."""
        kb_status = self.knowledge_base.get_status()
        storage_label = (
            f"HD externo conectado ({kb_status.active_root})"
            if kb_status.using_external_drive
            else f"Fallback local ativo ({kb_status.active_root})"
        )
        apps_count = len(self.config.pc_control.apps)
        dirs_count = len(self.config.pc_control.allowed_directories)
        skills_count = len(self.router.skills)
        voice_status = self.voice.status_summary()

        llm_label = "offline (adicione GROQ_API_KEYS no .env)"
        if self.llm is not None:
            rep = self.llm.status_report()
            if rep.get("configured"):
                llm_label = f"{rep['provider']}/{rep['model']} ({rep['healthy_keys']}/{rep['total_keys']} chaves)"

        agents_count = len(self.sub_agents.list_agents()) if self.sub_agents is not None else 0
        maestri_ok = (
            "conectado"
            if (self.maestri is not None and self.maestri.is_canvas_connected())
            else ("instalado" if (self.maestri is not None and self.maestri.resolve_app_path()) else "standby")
        )
        clap_txt = (
            "ativo"
            if (self.clap_detector is not None and self.clap_detector.running)
            else ("pronto" if (self.clap_detector is not None and self.clap_detector.enabled) else "desativado")
        )

        return (
            f"{self.config.assistant.greeting}\n"
            f"- Cérebro LLM: {llm_label}\n"
            f"- Segundo Cérebro / HD: {storage_label}\n"
            f"- Controle local: {apps_count} apps | {dirs_count} pastas | Agentes: {agents_count} | Maestri: {maestri_ok}\n"
            f"- Skills: {skills_count} | Voz: {voice_status} | Duas Palmas: {clap_txt}\n"
            f"Use 'ajuda', 'jarvis doctor', '--daemon' (serviço nativo) ou '--hud --native --claps' para o HUD {VERSION_TAG}."
        )

    def handle_input(
        self,
        raw_text: str,
        channel: ChannelType = ChannelType.TERMINAL,
        user_id: str = "local_user",
    ) -> AssistantResponse:
        """Processa uma entrada do usuário do início ao fim com estados dinâmicos e resiliência."""
        if not raw_text or not raw_text.strip():
            return AssistantResponse(
                text=f"Aguardando instrução, {self.config.assistant.user_title}. Diga 'ajuda' se precisar.",
                success=True,
                skill_name="core",
                should_speak=False,
                state=AssistantState.IDLE,
            )

        with self._lock:
            self._active_requests += 1
        ack = FastAckEngine.decide(raw_text, user_title=self.config.assistant.user_title)
        self.event_bus.publish(
            Event(
                name="response.ack",
                payload={
                    "ack": ack.ack_text,
                    "category": ack.category,
                    "is_long_task": ack.is_long_task,
                    "speak_ack": ack.speak_ack,
                    "channel": channel.value,
                    "user_id": user_id,
                },
                source="orchestrator",
            )
        )
        self.set_state(AssistantState.THINKING, ack.ack_text)
        try:
            request = parse_user_request(
                raw_text=raw_text,
                wake_word=self.config.assistant.wake_word,
                channel=channel,
                user_id=user_id,
            )

            # 1) Verifica e consome atomicamente confirmação pendente para ações sensíveis (sem TOCTOU)
            with self._lock:
                pending = self._pending_confirmations.pop(user_id, None)
            if pending is not None:
                confirmation_response = self._process_pending_confirmation(request, pending)
                if confirmation_response is not None:
                    return self._finalize_response(request, confirmation_response)

            # 1.5) Comandos de aprovação/negação LOCAL de solicitações vindas de canais remotos
            remote_cmd_resp = self._handle_remote_approval_command(request)
            if remote_cmd_resp is not None:
                return self._finalize_response(request, remote_cmd_resp)

            # 2) Se política exigir wake word explícito no terminal
            if (
                channel == ChannelType.TERMINAL
                and self.config.assistant.require_wake_word_in_terminal
                and not request.wake_word_detected
            ):
                self.set_state(AssistantState.IDLE, "Aguardando palavra de ativação.")
                return AssistantResponse(
                    text=(
                        f"Modo de ativação estrito ativo. Chame por '{self.config.assistant.name}' "
                        "no início do comando (ex.: 'JARVIS, ajuda')."
                    ),
                    success=True,
                    skill_name="wake_guard",
                    should_speak=False,
                    state=AssistantState.IDLE,
                )

            self.event_bus.publish(
                Event(
                    name="request.received",
                    payload={
                        "raw_text": request.raw_text,
                        "cleaned_text": request.cleaned_text,
                        "wake_word_detected": request.wake_word_detected,
                        "channel": request.channel.value,
                        "user_id": request.user_id,
                    },
                    source="orchestrator",
                )
            )

            # 3) Chamada apenas pela palavra de ativação ("JARVIS")
            if request.wake_word_detected and not request.cleaned_text:
                response = AssistantResponse(
                    text=f"Sim, {self.config.assistant.user_title}. Em que posso ajudar?",
                    success=True,
                    skill_name="wake_activation",
                )
                return self._finalize_response(request, response)

            # 3.5) Rotinas de voz Zero-LLM do OpenUltron (cada passo auditado via handle_input)
            if self.openultron is not None and not getattr(self, "_running_ultron_routine", False):
                if channel in _LOCAL_CHANNELS:
                    self._running_ultron_routine = True
                    try:
                        routine_res = self.openultron.try_run_voice_routine(
                            request.normalized_text,
                            lambda step_cmd: self.handle_input(step_cmd, channel=channel, user_id=user_id),
                        )
                    finally:
                        self._running_ultron_routine = False
                    if routine_res is not None:
                        response = AssistantResponse(
                            text=str(routine_res.get("message", "Rotina concluída.")),
                            success=bool(routine_res.get("ok", True)),
                            skill_name="openultron_routine",
                            data=routine_res,
                        )
                        return self._finalize_response(request, response)

            # 4) Roteamento de intenção
            route_match = self.router.route(request)
            if route_match is None:
                response = AssistantResponse(
                    text=(
                        f"Não identifiquei um comando exato para essa solicitação, {self.config.assistant.user_title}. "
                        "Use 'ajuda' para consultar os comandos locais ou configure GROQ_API_KEYS no .env para conversa livre."
                    ),
                    success=False,
                    skill_name="fallback",
                )
                return self._finalize_response(request, response)

            # 4.5) Segurança Fase 3: canais remotos (ex.: Telegram) têm Pilot, arquivos e ações no PC negados por padrão
            if channel not in _LOCAL_CHANNELS and self._is_remote_restricted(route_match.skill.name, request):
                denied_resp = self._queue_remote_action_for_local_approval(request, route_match.skill)
                return self._finalize_response(request, denied_resp)

            # 5) Transição visual para 'executing' em comandos de ação/controle/pesquisa
            if route_match.skill.name in _EXECUTING_SKILLS:
                self.set_state(AssistantState.EXECUTING, f"Executando: {route_match.skill.name}")
            else:
                self.set_state(AssistantState.THINKING, f"Processando: {route_match.skill.name}")

            # 6) Execução protegida da skill
            try:
                result: ActionResult = route_match.skill.execute(request, self._context)
            except Exception as exc:  # noqa: BLE001 — isolamento de falhas por skill
                self._logger.exception("Falha inesperada na skill '%s': %s", route_match.skill.name, exc)
                self.event_bus.publish(
                    Event(
                        name="skill.error",
                        payload={"skill": route_match.skill.name, "error": str(exc)},
                        source="orchestrator",
                    )
                )
                response = AssistantResponse(
                    text=(
                        f"Houve uma falha interna no módulo '{route_match.skill.name}', "
                        "mas o núcleo permanece estável. Verifique o log para detalhes."
                    ),
                    success=False,
                    skill_name=route_match.skill.name,
                    data={"error": str(exc)},
                )
                return self._finalize_response(request, response)

            # 7) Armazena confirmação pendente se a ação for sensível
            if result.requires_confirmation and result.pending_confirmation is not None:
                pending_action = result.pending_confirmation
                if pending_action.expires_at is None:
                    pending_action.expires_at = utc_now() + timedelta(minutes=2)
                with self._lock:
                    self._pending_confirmations[user_id] = pending_action

            ui_action = result.data.get("ui_action") if isinstance(result.data, dict) else None
            response = AssistantResponse(
                text=result.message,
                success=result.success,
                skill_name=route_match.skill.name,
                data=result.data,
                requires_confirmation=result.requires_confirmation,
                ui_action=ui_action if isinstance(ui_action, dict) else None,
            )
            return self._finalize_response(request, response)
        finally:
            should_reset = False
            with self._lock:
                self._active_requests = max(0, self._active_requests - 1)
                if self._active_requests == 0 and self._state != AssistantState.IDLE:
                    should_reset = True
            if should_reset:
                self.set_state(AssistantState.IDLE, "Pronto.")

    @staticmethod
    def _is_remote_restricted(skill_name: str, request: UserRequest) -> bool:
        """Indica se a skill/comando envolve Pilot, arquivos ou controle do PC (negados por padrão em canais remotos)."""
        if skill_name in _REMOTE_DENIED_SKILLS:
            return True
        if skill_name == "fusion_engines" and _REMOTE_PILOT_OR_MUTATION_RE.search(request.normalized_text or ""):
            return True
        return False

    def _queue_remote_action_for_local_approval(self, request: UserRequest, skill: Any) -> AssistantResponse:
        """Bloqueia ação local vinda de canal remoto e cria pendência aprovável SOMENTE por canal local."""
        approval_id = f"rem-{uuid.uuid4().hex[:8]}"
        entry = {
            "approval_id": approval_id,
            "request": request,
            "skill": skill,
            "skill_name": skill.name,
            "raw_text": request.raw_text,
            "requester_channel": request.channel.value,
            "requester_user": request.user_id,
            "expires_at": utc_now() + timedelta(minutes=5),
        }
        with self._lock:
            self._remote_local_approvals[approval_id] = entry

        self.audit_logger.record(
            action="remote_action_denied",
            target=f"{skill.name}:{request.raw_text[:100]}",
            status="denied_pending_local_approval",
            details=f"Ação local negada por padrão no canal remoto '{request.channel.value}'. Código local: {approval_id}.",
            user_id=request.user_id,
            channel=request.channel.value,
        )
        self.event_bus.publish(
            Event(
                name="security.remote_approval_required",
                payload={
                    "approval_id": approval_id,
                    "channel": request.channel.value,
                    "user_id": request.user_id,
                    "skill": skill.name,
                    "command": request.raw_text[:160],
                },
                source="orchestrator",
            )
        )
        return AssistantResponse(
            text=(
                f"Acesso negado por segurança: ações de Pilot, arquivos e controle do PC são bloqueadas por padrão "
                f"em canais remotos ({request.channel.value}). "
                f"Para liberar esta solicitação ({approval_id}), confirme localmente no terminal ou HUD com: "
                f"'aprovar remoto {approval_id}' (ou 'negar remoto {approval_id}')."
            ),
            success=False,
            skill_name="remote_security_guard",
            requires_confirmation=False,
            data={"approval_id": approval_id, "blocked_skill": skill.name, "remote_denied": True},
        )

    def _handle_remote_approval_command(self, request: UserRequest) -> AssistantResponse | None:
        """Processa 'aprovar remoto <id>' ou 'negar remoto <id>' exigindo canal estritamente LOCAL."""
        norm = normalize_text(request.cleaned_text or request.raw_text)
        m_app = _REMOTE_APPROVE_RE.match(norm)
        m_den = _REMOTE_DENY_RE.match(norm)
        if not m_app and not m_den:
            return None

        approval_id = (m_app or m_den).group(1)  # type: ignore[union-attr]
        if request.channel not in _LOCAL_CHANNELS:
            self.audit_logger.record(
                action="remote_self_approval_blocked",
                target=approval_id,
                status="denied",
                details=f"Tentativa de aprovar/negar '{approval_id}' via canal remoto '{request.channel.value}' bloqueada.",
                user_id=request.user_id,
                channel=request.channel.value,
            )
            return AssistantResponse(
                text=(
                    "Acesso negado: aprovação de solicitações remotas exige confirmação local "
                    "diretamente no terminal ou no HUD autenticado."
                ),
                success=False,
                skill_name="remote_security_guard",
            )

        with self._lock:
            entry = self._remote_local_approvals.pop(approval_id, None)
        if entry is None:
            return AssistantResponse(
                text=f"Solicitação remota '{approval_id}' não encontrada ou já processada.",
                success=False,
                skill_name="remote_security_guard",
            )
        if utc_now() > entry["expires_at"]:
            self.audit_logger.record(
                action="remote_approval_expired",
                target=approval_id,
                status="expired",
                details="Solicitação remota expirada antes da confirmação local.",
                user_id=request.user_id,
                channel=request.channel.value,
            )
            return AssistantResponse(
                text=f"Solicitação remota '{approval_id}' expirou por segurança.",
                success=False,
                skill_name="remote_security_guard",
            )

        if m_den:
            self.audit_logger.record(
                action="remote_approval_denied",
                target=f"{entry['skill_name']}:{entry['raw_text'][:100]}",
                status="cancelled",
                details=f"Negada localmente por {request.user_id} ({request.channel.value}).",
                user_id=request.user_id,
                channel=request.channel.value,
            )
            return AssistantResponse(
                text=f"Solicitação remota '{approval_id}' negada e descartada localmente.",
                success=True,
                skill_name="remote_security_guard",
            )

        self.audit_logger.record(
            action="remote_approval_granted",
            target=f"{entry['skill_name']}:{entry['raw_text'][:100]}",
            status="approved_locally",
            details=(
                f"Solicitação de {entry['requester_user']} ({entry['requester_channel']}) "
                f"liberada localmente por {request.user_id} ({request.channel.value})."
            ),
            user_id=request.user_id,
            channel=request.channel.value,
        )
        orig_req: UserRequest = entry["request"]
        skill = entry["skill"]
        local_req = UserRequest(
            raw_text=orig_req.raw_text,
            cleaned_text=orig_req.cleaned_text,
            normalized_text=orig_req.normalized_text,
            channel=request.channel,
            user_id=request.user_id,
            wake_word_detected=orig_req.wake_word_detected,
        )
        result: ActionResult = skill.execute(local_req, self._context)
        if result.requires_confirmation and result.pending_confirmation is not None:
            pending_action = result.pending_confirmation
            if pending_action.expires_at is None:
                pending_action.expires_at = utc_now() + timedelta(minutes=2)
            with self._lock:
                self._pending_confirmations[request.user_id] = pending_action
        return AssistantResponse(
            text=f"[Solicitação remota {approval_id} liberada localmente] {result.message}",
            success=result.success,
            skill_name=skill.name,
            data={**(result.data or {}), "approved_remote_id": approval_id},
            requires_confirmation=result.requires_confirmation,
        )

    def _process_pending_confirmation(
        self,
        request: UserRequest,
        pending: PendingConfirmation,
    ) -> AssistantResponse | None:
        """Processa confirmação ou cancelamento de uma ação sensível pendente."""
        now = utc_now()
        if pending.expires_at and now > pending.expires_at:
            with self._lock:
                self._pending_confirmations.pop(request.user_id, None)
            self.audit_logger.record(
                action=pending.action_type,
                target=pending.target,
                status="expired",
                details="Confirmação expirada sem resposta dentro do tempo limite.",
                user_id=request.user_id,
                channel=request.channel.value,
            )
            return None

        token = normalize_text(request.cleaned_text or request.raw_text)
        if token in _CONFIRM_TOKENS:
            self.set_state(AssistantState.EXECUTING, f"Executando ação confirmada: {pending.action_type}")
            try:
                result = pending.execute_callback()
            except Exception as exc:  # noqa: BLE001
                self._logger.exception("Erro ao executar ação confirmada '%s': %s", pending.action_type, exc)
                return AssistantResponse(
                    text=f"Falha ao concluir a ação confirmada: {exc}",
                    success=False,
                    skill_name="confirmation_handler",
                )
            ui_action = result.data.get("ui_action") if isinstance(result.data, dict) else None
            return AssistantResponse(
                text=result.message,
                success=result.success,
                skill_name="confirmation_handler",
                data=result.data,
                ui_action=ui_action if isinstance(ui_action, dict) else None,
            )

        if token in _CANCEL_TOKENS:
            self.audit_logger.record(
                action=pending.action_type,
                target=pending.target,
                status="cancelled",
                details="Ação sensível cancelada pelo usuário.",
                user_id=request.user_id,
                channel=request.channel.value,
            )
            return AssistantResponse(
                text=f"Ação cancelada: {pending.summary}",
                success=True,
                skill_name="confirmation_handler",
            )

        # Novo comando diferente: descarta confirmação anterior para não travar a conversa
        self.audit_logger.record(
            action=pending.action_type,
            target=pending.target,
            status="abandoned",
            details="Confirmação descartada porque o usuário enviou um novo comando.",
            user_id=request.user_id,
            channel=request.channel.value,
        )
        return None

    def _finalize_response(
        self,
        request: UserRequest,
        response: AssistantResponse,
    ) -> AssistantResponse:
        """Persiste o turno na memória, dispara eventos e aciona TTS quando configurado."""
        try:
            self.memory.record_turn(
                user_text=request.raw_text,
                assistant_text=response.text,
                skill_name=response.skill_name,
                channel=request.channel.value,
            )
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Falha ao registrar turno na memória: %s", exc)

        if response.ui_action:
            self.event_bus.publish(
                Event(
                    name="ui.action",
                    payload=response.ui_action,
                    source="orchestrator",
                )
            )

        if response.should_speak and self.voice is not None:
            try:
                if request.channel in {ChannelType.HUD, ChannelType.TELEGRAM}:
                    # No HUD, devolve o texto imediatamente e o navegador reproduz; no Telegram não fala no PC local
                    pass
                else:
                    self.set_state(AssistantState.SPEAKING, "Respondendo em voz...")
                    self.voice.speak_if_enabled(response.text)
            except Exception as exc:  # noqa: BLE001
                self._logger.warning("Falha não-crítica na saída de voz: %s", exc)

        self.event_bus.publish(
            Event(
                name="response.generated",
                payload={
                    "skill": response.skill_name,
                    "success": response.success,
                    "requires_confirmation": response.requires_confirmation,
                    "text": response.text,
                    "audio_id": response.audio_id,
                    "ui_action": response.ui_action,
                },
                source="orchestrator",
            )
        )
        return response

    def handle_input_async(
        self,
        raw_text: str,
        channel: ChannelType = ChannelType.HUD,
        user_id: str = "local_user",
    ) -> AssistantResponse:
        """Estágio 1 imediato (<400ms): devolve ACK curto e executa a tarefa longa em worker assíncrono."""
        ack = FastAckEngine.decide(raw_text, user_title=self.config.assistant.user_title)
        self.event_bus.publish(
            Event(
                name="response.ack",
                payload={
                    "ack": ack.ack_text,
                    "category": ack.category,
                    "is_long_task": True,
                    "speak_ack": ack.speak_ack,
                    "channel": channel.value,
                    "user_id": user_id,
                    "async_mode": True,
                },
                source="orchestrator",
            )
        )

        def _worker() -> dict[str, Any]:
            final_resp = self.handle_input(raw_text, channel=channel, user_id=user_id)
            payload = {
                "text": final_resp.text,
                "success": final_resp.success,
                "skill_name": final_resp.skill_name,
                "requires_confirmation": final_resp.requires_confirmation,
                "pending_confirmation": self.get_pending_confirmation_summary(user_id),
                "ui_action": final_resp.ui_action,
                "channel": channel.value,
                "user_id": user_id,
            }
            self.event_bus.publish(
                Event(
                    name="response.async_completed",
                    payload=payload,
                    source="orchestrator",
                )
            )
            return payload

        job_id = ""
        if self.background is not None:
            rec = self.background.submit(
                title=f"Tarefa: {raw_text.strip()[:56]}",
                category=ack.category,
                fn=lambda: str(_worker().get("text", "Concluído.")),
            )
            job_id = rec.task_id
        else:
            threading.Thread(target=_worker, daemon=True, name="jarvis-async-turn").start()

        return AssistantResponse(
            text=ack.ack_text,
            success=True,
            skill_name="fast_ack",
            should_speak=ack.speak_ack,
            state=AssistantState.EXECUTING,
            data={
                "stage": 1,
                "ack": ack.ack_text,
                "category": ack.category,
                "async_job_id": job_id,
            },
        )

    def shutdown(self) -> None:
        """Libera recursos abertos (agendador, microfone, fila background, gestual 3D e handlers de log) com segurança."""
        if self.scheduler is not None:
            try:
                self.scheduler.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.gesture_3d is not None:
            try:
                self.gesture_3d.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.clap_detector is not None:
            try:
                self.clap_detector.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.wake_listener is not None:
            try:
                self.wake_listener.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.background is not None:
            try:
                self.background.shutdown()
            except Exception:  # noqa: BLE001
                pass
        if self.openjarvis is not None:
            try:
                self.openjarvis.close()
            except Exception:  # noqa: BLE001
                pass
        shutdown_logging()
