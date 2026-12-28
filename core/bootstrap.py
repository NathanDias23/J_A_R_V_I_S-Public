"""Fábricas modulares de inicialização (Composition Root v10.0) com suporte a Lazy Init."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.background import BackgroundTaskManager
from core.config import JarvisConfig, load_config
from core.daemon import JarvisResidentDaemon
from core.doctor import JarvisDoctor
from core.events import EventBus
from core.llm import MultiProviderLLMRouter
from core.logging_config import AuditLogger, setup_logging
from core.models import ChannelType
from core.orchestrator import JarvisOrchestrator
from core.permissions import PermissionPolicy
from core.polyglot import PolyglotEvolutionEngine
from core.router import IntentRouter
from core.scheduler import ProactiveScheduler
from core.self_evolution import SelfEvolutionEngine
from integrations.agents import AgentFactory, AgentOfficeHub
from integrations.business import BusinessGrowthHub
from integrations.channels import TelegramBotChannel
from integrations.cyber_lab import CyberSecurityLabEngine
from integrations.google import GoogleWorkspaceFacade
from integrations.maestri import MaestriBridge
from integrations.mausbot import MausBotConfig, OpenMausBotAdapter
from integrations.messaging import CommunicationTriageHub, EmailConnector, WhatsAppConnector
from integrations.spotify import SpotifyController
from integrations.windows import WindowsPCController
from knowledge_base import ExternalDriveManager, KnowledgeBaseRepository
from memory import MemoryManager
from sensors import (
    BibleWisdomService,
    FinanceSensor,
    GestureTelemetryController,
    GodsEyeSensor,
    ResilientHttpClient,
    SystemStatusSensor,
    WeatherSensor,
    WebResearchSensor,
)
from skills.base import SkillRegistry
from skills.builtin import register_builtin_skills
from ui import JarvisHUDServer
from voice import (
    AudioGateController,
    DoubleClapDetector,
    HandsFreeVoiceCoordinator,
    VoiceController,
    VoiceWakeWordListener,
)


class _VoiceDispatchBridge:
    """Ponte limpa entre callbacks de áudio (palmas/wake-word) e o orquestrador."""

    def __init__(self) -> None:
        self._orchestrator: JarvisOrchestrator | None = None

    def bind(self, orchestrator: JarvisOrchestrator) -> None:
        self._orchestrator = orchestrator

    def on_double_clap(self) -> None:
        if self._orchestrator is not None:
            self._orchestrator.trigger_double_clap()

    def on_wake_word(self, inline_cmd: str) -> None:
        if self._orchestrator is not None:
            self._orchestrator.dispatch_wake_command(inline_cmd)


@dataclass
class CoreBundle:
    """Dependências centrais: configuração, barramento, segurança, memória, KB, LLM e router."""

    config: JarvisConfig
    event_bus: EventBus
    permissions: PermissionPolicy
    audit_logger: AuditLogger
    storage_manager: ExternalDriveManager
    knowledge_base: KnowledgeBaseRepository
    memory: MemoryManager
    llm: MultiProviderLLMRouter
    background: BackgroundTaskManager
    router: IntentRouter
    multi_ai: Any = None


@dataclass
class IntegrationsBundle:
    """Adaptadores externos, sensores, escritório de agentes, negócios, Maestri e Lab WSL."""

    pc_controller: WindowsPCController
    spotify: SpotifyController
    sub_agents: AgentFactory
    office: AgentOfficeHub
    maestri: MaestriBridge
    polyglot: PolyglotEvolutionEngine
    email_connector: EmailConnector
    whatsapp_connector: WhatsAppConnector
    sensors: dict[str, Any]
    triage: CommunicationTriageHub
    business: BusinessGrowthHub
    gesture_3d: GestureTelemetryController
    self_evolution: SelfEvolutionEngine
    mausbot: OpenMausBotAdapter
    cyber_lab: CyberSecurityLabEngine
    openjarvis: Any = None
    openultron: Any = None


@dataclass
class VoiceBundle:
    """Subsistema de voz: AudioGate duplex, TTS/STT, detector de palmas e wake-word."""

    audio_gate: AudioGateController
    voice: VoiceController
    clap_detector: DoubleClapDetector
    wake_listener: VoiceWakeWordListener
    bridge: _VoiceDispatchBridge


@dataclass
class UIBundle:
    """Camada de apresentação local: servidor HUD, daemon residente opcional e bot Telegram."""

    hud_server: JarvisHUDServer
    daemon: JarvisResidentDaemon | None = None
    telegram_bot: TelegramBotChannel | None = None


def build_core(
    config_path: str | Path | None = None,
    env_path: str | Path | None = None,
    base_dir: str | Path | None = None,
    console_verbose: bool = False,
) -> CoreBundle:
    """Constrói os componentes fundamentais de núcleo, memória, KB, LLM e skills."""
    config = load_config(config_path=config_path, env_path=env_path, base_dir=base_dir)
    setup_logging(config.logs_dir, level=config.log_level, console_verbose=console_verbose)

    event_bus = EventBus()
    permissions = PermissionPolicy(config.pc_control)
    audit_logger = AuditLogger(config.logs_dir)

    storage_manager = ExternalDriveManager(config.knowledge_base)
    knowledge_base = KnowledgeBaseRepository(storage_manager)
    memory = MemoryManager(
        database_path=config.memory.database_path,
        short_term_limit=config.memory.short_term_limit,
        storage_manager=storage_manager if config.memory.use_external_drive else None,
        database_filename=config.memory.database_filename,
    )

    llm_client = MultiProviderLLMRouter(config.llm)
    background = BackgroundTaskManager(event_bus=event_bus, max_workers=4)

    registry = SkillRegistry()
    register_builtin_skills(registry)
    registry.discover_custom_skills(config.base_dir / "skills" / "custom")
    router = IntentRouter(skills=registry.list_skills())

    multi_ai = None
    try:
        from core.multi_ai import MultiAIOrchestrator

        multi_ai = MultiAIOrchestrator(llm_router=llm_client, event_bus=event_bus)
    except ImportError:
        multi_ai = None

    return CoreBundle(
        config=config,
        event_bus=event_bus,
        permissions=permissions,
        audit_logger=audit_logger,
        storage_manager=storage_manager,
        knowledge_base=knowledge_base,
        memory=memory,
        llm=llm_client,
        background=background,
        router=router,
        multi_ai=multi_ai,
    )


def build_integrations(
    core: CoreBundle,
    *,
    dry_run_pc: bool = False,
    lazy_services: bool = False,
) -> IntegrationsBundle:
    """Constrói controladores de SO, sensores, escritório multi-agente e super-módulos."""
    config = core.config

    pc_controller = WindowsPCController(
        pc_config=config.pc_control,
        permissions=core.permissions,
        audit_logger=core.audit_logger,
        dry_run=dry_run_pc,
        base_dir=config.base_dir,
    )
    spotify = SpotifyController(
        integrations_config=config.integrations,
        audit_logger=core.audit_logger,
        pc_controller=pc_controller,
        dry_run=dry_run_pc,
        data_dir=config.data_dir,
    )

    sub_agents = AgentFactory(storage_path=config.data_dir / "agents_registry.json")
    office = AgentOfficeHub(
        event_bus=core.event_bus,
        audit_logger=core.audit_logger,
        pc_controller=pc_controller,
        auto_open_default=config.business.auto_open_delivered_artifacts,
        dry_run=dry_run_pc,
    )
    office.sync_from_factory(sub_agents)

    maestri = MaestriBridge(
        config=config.integrations,
        project_dir=config.base_dir,
        dry_run=dry_run_pc,
    )
    if not lazy_services:
        maestri.mirror_office_state(office.snapshot())
    core.event_bus.subscribe(
        "agent.office.update",
        lambda _ev: maestri.mirror_office_state(office.snapshot()),
    )

    polyglot = PolyglotEvolutionEngine(
        base_dir=config.base_dir,
        polyglot_dir=config.daemon.polyglot_dir,
        data_dir=config.data_dir,
        audit_logger=core.audit_logger,
        dry_run=dry_run_pc,
    )
    email_connector = EmailConnector(
        config=config.integrations,
        audit_logger=core.audit_logger,
        dry_run=dry_run_pc,
    )
    whatsapp_connector = WhatsAppConnector(
        config=config.integrations,
        audit_logger=core.audit_logger,
        dry_run=dry_run_pc,
    )

    http_client = ResilientHttpClient(timeout_seconds=config.sensors.http_timeout_seconds)
    finance_sensor = FinanceSensor(http_client)
    weather_sensor = WeatherSensor(
        http_client,
        default_city=config.sensors.default_city,
        cache_path=config.data_dir / "weather_cache.json",
    )
    web_research_sensor = WebResearchSensor(http_client)
    bible_service = BibleWisdomService(
        http_client,
        default_translation=config.bible.default_translation,
        api_token=config.bible.api_token,
        storage_manager=core.storage_manager if config.bible.cache_in_external_drive else None,
        fallback_cache_dir=config.data_dir / "bible_cache",
    )
    mausbot = OpenMausBotAdapter(
        config=MausBotConfig(
            enabled=config.mausbot.enabled,
            api_url=config.mausbot.api_url,
            app_path=config.mausbot.app_path,
            require_confirmation=config.mausbot.require_confirmation,
            allow_desktop_input=config.mausbot.allow_desktop_input,
            timeout_seconds=config.mausbot.timeout_seconds,
        ),
        permissions=core.permissions,
        audit_logger=core.audit_logger,
        pc_controller=pc_controller,
        dry_run=dry_run_pc,
    )
    cyber_lab = CyberSecurityLabEngine(
        base_dir=config.base_dir,
        audit_logger=core.audit_logger,
        wsl_distro=config.cyber_lab.wsl_distro,
        dry_run=dry_run_pc,
    )
    google_facade = GoogleWorkspaceFacade(config.integrations)
    gods_eye_sensor = GodsEyeSensor(
        config=config.gods_eye,
        http_client=http_client,
        weather_sensor=weather_sensor,
        finance_sensor=finance_sensor,
        web_research_sensor=web_research_sensor,
        currency_pairs=config.sensors.currency_pairs,
        memory=core.memory,
    )
    sensors: dict[str, Any] = {
        "http": http_client,
        "bible": bible_service,
        "finance": finance_sensor,
        "weather": weather_sensor,
        "web_research": web_research_sensor,
        "gods_eye": gods_eye_sensor,
        "system": SystemStatusSensor(disk_path=config.base_dir),
        "google": google_facade,
    }

    triage_hub = CommunicationTriageHub(
        email_connector=email_connector,
        whatsapp_connector=whatsapp_connector,
        google_facade=google_facade,
        memory=core.memory,
        knowledge_base=core.knowledge_base,
        config=config,
    )
    business_hub = BusinessGrowthHub(
        memory=core.memory,
        knowledge_base=core.knowledge_base,
        web_research=web_research_sensor,
        pc_controller=pc_controller,
        audit_logger=core.audit_logger,
        office=office,
        polyglot=polyglot,
        http_client=http_client,
        default_currency=config.business.default_currency,
        affiliate_niches=config.business.affiliate_niches,
        auto_open_artifacts=config.business.auto_open_delivered_artifacts,
        dry_run=dry_run_pc,
    )

    gesture_3d = GestureTelemetryController(
        config=config.gesture_3d,
        event_bus=core.event_bus,
    )
    if config.gesture_3d.enabled and not lazy_services:
        gesture_3d.start()

    self_evolution = SelfEvolutionEngine(
        base_dir=config.base_dir,
        audit_logger=core.audit_logger,
        llm=core.llm,
        web_research=web_research_sensor,
        knowledge_base=core.knowledge_base,
        maestri=maestri,
        office=office,
        event_bus=core.event_bus,
        data_dir=config.data_dir,
        dry_run=dry_run_pc,
    )

    # Lazy import dos adaptadores v10.1 (OpenJarvis Core & OpenUltron Engine) — zero custo extra no boot
    openjarvis = None
    try:
        from integrations.openjarvis import OpenJarvisAdapter, OpenJarvisConfig

        openjarvis = OpenJarvisAdapter(
            config=OpenJarvisConfig(
                enabled=config.openjarvis.enabled,
                local_engine_url=config.openjarvis.local_engine_url,
                default_preset=config.openjarvis.default_preset,
                trace_store_enabled=config.openjarvis.trace_store_enabled,
                loop_guard_max_identical=config.openjarvis.loop_guard_max_identical,
                loop_guard_poll_budget=config.openjarvis.loop_guard_poll_budget,
                skills_dir=config.openjarvis.skills_dir,
            ),
            base_dir=config.base_dir,
            data_dir=config.data_dir,
            llm=core.llm,
            audit_logger=core.audit_logger,
            event_bus=core.event_bus,
        )
    except Exception:  # noqa: BLE001
        openjarvis = None

    openultron = None
    try:
        from integrations.openultron import OpenUltronAdapter, OpenUltronConfig

        openultron = OpenUltronAdapter(
            config=OpenUltronConfig(
                enabled=config.openultron.enabled,
                pilot_require_confirmation=config.openultron.pilot_require_confirmation,
                allow_desktop_input=config.openultron.allow_desktop_input,
                pilot_max_rounds=config.openultron.pilot_max_rounds,
                pilot_idle_timeout_seconds=config.openultron.pilot_idle_timeout_seconds,
                privacy_scrubber_enabled=config.openultron.privacy_scrubber_enabled,
                omniroute_url=config.openultron.omniroute_url,
                nvidia_api_key=config.openultron.nvidia_api_key,
                nvidia_model=config.openultron.nvidia_model,
            ),
            data_dir=config.data_dir,
            permissions=core.permissions,
            audit_logger=core.audit_logger,
            pc_controller=pc_controller,
            llm=core.llm,
            dry_run=dry_run_pc,
        )
    except Exception:  # noqa: BLE001
        openultron = None

    return IntegrationsBundle(
        pc_controller=pc_controller,
        spotify=spotify,
        sub_agents=sub_agents,
        office=office,
        maestri=maestri,
        polyglot=polyglot,
        email_connector=email_connector,
        whatsapp_connector=whatsapp_connector,
        sensors=sensors,
        triage=triage_hub,
        business=business_hub,
        gesture_3d=gesture_3d,
        self_evolution=self_evolution,
        mausbot=mausbot,
        cyber_lab=cyber_lab,
        openjarvis=openjarvis,
        openultron=openultron,
    )


def build_voice(
    core: CoreBundle,
    *,
    lazy_services: bool = False,
) -> VoiceBundle:
    """Constrói o subsistema de áudio, TTS/STT, detector de palmas e listener de wake-word."""
    config = core.config
    bridge = _VoiceDispatchBridge()

    audio_gate = AudioGateController(
        post_speech_cooldown_ms=config.voice.post_speech_cooldown_ms,
    )
    audio_gate.register_self_phrase(config.voice.double_clap_greeting)

    voice = VoiceController(
        voice_config=config.voice,
        wake_word=config.assistant.wake_word,
        groq_key_rotator=core.llm.groq_rotator,
        groq_base_url=config.llm.base_url,
        audio_gate=audio_gate,
    )

    clap_detector = DoubleClapDetector(
        voice_config=config.voice,
        event_bus=core.event_bus,
        on_double_clap=bridge.on_double_clap,
        audio_gate=audio_gate,
    )
    audio_gate.attach_clap_detector(clap_detector)

    wake_listener = VoiceWakeWordListener(
        voice_config=config.voice,
        wake_word=config.assistant.wake_word,
        voice_controller=voice,
        audio_gate=audio_gate,
        on_wake=bridge.on_wake_word,
        event_bus=core.event_bus,
    )

    # Em modo lazy (ex.: --cmd, --doctor, --install-boot) nunca inicia threads de microfone
    _ = lazy_services
    return VoiceBundle(
        audio_gate=audio_gate,
        voice=voice,
        clap_detector=clap_detector,
        wake_listener=wake_listener,
        bridge=bridge,
    )


def build_ui(
    orchestrator: JarvisOrchestrator,
    *,
    hud_port: int | None = None,
    with_daemon: bool = False,
    with_telegram: bool = False,
) -> UIBundle:
    """Constrói o servidor Neural HUD e, opcionalmente, o daemon residente e o canal Telegram."""
    telegram_bot = (
        TelegramBotChannel(orchestrator.config.integrations) if with_telegram else None
    )
    hud_server = JarvisHUDServer(orchestrator, port=hud_port)
    daemon = (
        JarvisResidentDaemon(
            orchestrator=orchestrator,
            hud_server=hud_server,
            clap_detector=orchestrator.clap_detector,
            telegram_bot=telegram_bot,
        )
        if with_daemon
        else None
    )
    return UIBundle(hud_server=hud_server, daemon=daemon, telegram_bot=telegram_bot)


def build_jarvis(
    config_path: str | Path | None = None,
    env_path: str | Path | None = None,
    base_dir: str | Path | None = None,
    dry_run_pc: bool = False,
    console_verbose: bool = False,
    lazy_services: bool = False,
) -> JarvisOrchestrator:
    """Monta todas as dependências do JARVIS usando fábricas modulares e lazy init opcional."""
    core = build_core(
        config_path=config_path,
        env_path=env_path,
        base_dir=base_dir,
        console_verbose=console_verbose,
    )
    integrations = build_integrations(
        core,
        dry_run_pc=dry_run_pc,
        lazy_services=lazy_services,
    )
    voice_bundle = build_voice(core, lazy_services=lazy_services)

    orchestrator = JarvisOrchestrator(
        config=core.config,
        event_bus=core.event_bus,
        permissions=core.permissions,
        audit_logger=core.audit_logger,
        memory=core.memory,
        knowledge_base=core.knowledge_base,
        pc_controller=integrations.pc_controller,
        sensors=integrations.sensors,
        voice=voice_bundle.voice,
        router=core.router,
        llm=core.llm,
        spotify=integrations.spotify,
        sub_agents=integrations.sub_agents,
        background=core.background,
        clap_detector=voice_bundle.clap_detector,
        maestri=integrations.maestri,
        polyglot=integrations.polyglot,
        triage=integrations.triage,
        email_connector=integrations.email_connector,
        whatsapp_connector=integrations.whatsapp_connector,
        audio_gate=voice_bundle.audio_gate,
        wake_listener=voice_bundle.wake_listener,
        office=integrations.office,
        business=integrations.business,
        gesture_3d=integrations.gesture_3d,
        self_evolution=integrations.self_evolution,
        mausbot=integrations.mausbot,
        cyber_lab=integrations.cyber_lab,
        multi_ai=core.multi_ai,
        openjarvis=integrations.openjarvis,
        openultron=integrations.openultron,
    )

    voice_bundle.bridge.bind(orchestrator)

    doctor = JarvisDoctor(orchestrator)
    hands_free = HandsFreeVoiceCoordinator(orchestrator=orchestrator)
    scheduler = ProactiveScheduler(
        memory=core.memory,
        command_runner=lambda cmd: orchestrator.handle_input(
            cmd,
            channel=ChannelType.HUD,
            user_id="scheduler",
        ),
        event_bus=core.event_bus,
        audit_logger=core.audit_logger,
        voice=voice_bundle.voice,
        poll_interval_seconds=5.0,
        dry_run=dry_run_pc,
    )

    orchestrator.attach_runtime_services(
        doctor=doctor,
        hands_free=hands_free,
        scheduler=scheduler,
        multi_ai=core.multi_ai,
    )

    if not lazy_services:
        scheduler.start()
        if core.config.voice.wake_word_listener_enabled:
            voice_bundle.wake_listener.start()

    return orchestrator
