"""Executor da suíte segura de testes do J.A.R.V.I.S. (CI e desenvolvimento local).

Executa exclusivamente testes auditados que NÃO tocam o PC real, a rede externa,
hardware de áudio/câmera nem arquivos/contas reais (.env, data/, D:\\JARVIS_KB, .maestri/).
Os 27 testes legados com risco de efeitos colaterais permanecem documentados em
`docs/DIAGNOSTICO.md` e são excluídos automaticamente deste executor.
"""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Módulos 100% seguros (isolados em TemporaryDirectory / HTTP simulado / loopback)
SAFE_TEST_MODULES: tuple[str, ...] = (
    "tests.test_knowledge_base_fallback",
    "tests.test_llm_and_rotation",
    "tests.test_permissions_and_pc",
    "tests.test_router_and_skills",
    "tests.test_memory_and_orchestrator",
    "tests.test_gods_eye_local_first_and_health",
    "tests.test_tool_use_voice_and_fts5",
    "tests.test_v9_bloco1_critical_fixes",
    "tests.test_v10_mega_upgrade",
    "tests.test_models_and_providers",
    "tests.test_main_cli",
    "tests.test_security_hardening",
    "tests.test_quality_and_benchmark",
    "tests.test_hud_redesign",
)

# Métodos 100% seguros dos 10 módulos legados parcialmente seguros (43 métodos auditados)
SAFE_PARTIAL_TEST_METHODS: tuple[str, ...] = (
    "tests.test_audiogate_fast_llm_native_os_and_drive_d.TestAudioGateLowLatencyNativeOSAndDriveD.test_audio_gate_blocks_clap_during_speech_and_post_speech_cooldown",
    "tests.test_audiogate_fast_llm_native_os_and_drive_d.TestAudioGateLowLatencyNativeOSAndDriveD.test_gemini_thought_signature_and_cross_provider_flatten_and_fast_gates",
    "tests.test_audiogate_fast_llm_native_os_and_drive_d.TestAudioGateLowLatencyNativeOSAndDriveD.test_hands_free_drops_echo_transcript_and_enters_wake_detected",
    "tests.test_audiogate_fast_llm_native_os_and_drive_d.TestAudioGateLowLatencyNativeOSAndDriveD.test_hud_playback_endpoint_locks_and_releases_audio_gate",
    "tests.test_audiogate_fast_llm_native_os_and_drive_d.TestAudioGateLowLatencyNativeOSAndDriveD.test_native_os_direct_vs_safe_mode_and_shortcut_ranking",
    "tests.test_audiogate_fast_llm_native_os_and_drive_d.TestAudioGateLowLatencyNativeOSAndDriveD.test_startup_banner_works_and_does_not_crash_on_agent_factory",
    "tests.test_etapa0_and_etapa1_evolution.Etapa0RegressionTests.test_audit_logger_rejects_injected_unhashed_line_mid_chain",
    "tests.test_etapa0_and_etapa1_evolution.Etapa0RegressionTests.test_kb_reindex_preserves_jarvis_authored_summary",
    "tests.test_etapa0_and_etapa1_evolution.Etapa0RegressionTests.test_speech_prep_ptbr_thousands_and_markdown_links",
    "tests.test_etapa0_and_etapa1_evolution.Etapa0RegressionTests.test_ssrf_blocks_private_and_metadata_ips",
    "tests.test_etapa0_and_etapa1_evolution.Etapa1EvolutionTests.test_agent_office_delivery_contract_never_fakes_open",
    "tests.test_etapa0_and_etapa1_evolution.Etapa1EvolutionTests.test_fast_ack_latency_and_sentence_stream_buffer",
    "tests.test_etapa0_and_etapa1_evolution.Etapa1EvolutionTests.test_gesture_3d_disabled_by_default_and_simulates_cleanly",
    "tests.test_native_clap_agents_maestri_polyglot.TestNativeClapAgentsMaestriPolyglot.test_background_task_manager_async_events",
    "tests.test_native_clap_agents_maestri_polyglot.TestNativeClapAgentsMaestriPolyglot.test_connectors_two_step_confirmation_and_take_control_mode",
    "tests.test_native_clap_agents_maestri_polyglot.TestNativeClapAgentsMaestriPolyglot.test_double_clap_detector_timing_echo_and_cooldown",
    "tests.test_native_clap_agents_maestri_polyglot.TestNativeClapAgentsMaestriPolyglot.test_hands_free_voice_cycle_records_transcribes_and_executes",
    "tests.test_native_clap_agents_maestri_polyglot.TestNativeClapAgentsMaestriPolyglot.test_maestri_bridge_sync_roles_export",
    "tests.test_openjarvis_openultron_fusion.TestOpenJarvisOpenUltronFusion.test_openjarvis_loop_guard_traces_and_skill_catalog",
    "tests.test_openjarvis_openultron_fusion.TestOpenJarvisOpenUltronFusion.test_openultron_privacy_guard_pilot_dsl_and_safety_gate",
    "tests.test_pdf_hud_and_voice.TestPDFObsidianHUDAndVoice.test_obsidian_frontmatter_moc_and_pending_sync",
    "tests.test_pdf_hud_and_voice.TestPDFObsidianHUDAndVoice.test_pure_python_pdf_generation_and_skill_command",
    "tests.test_pdf_hud_and_voice.TestPDFObsidianHUDAndVoice.test_speech_sanitizer_removes_robotic_artifacts",
    "tests.test_pdf_hud_and_voice.TestPDFObsidianHUDAndVoice.test_spotify_dry_run_and_voice_fallback_engines",
    "tests.test_security_fortress_bible_vision_and_memory.BibleMentorVisionMemoryAndSensorTests.test_bible_service_66_books_offline_devotional_and_proverb",
    "tests.test_security_fortress_bible_vision_and_memory.BibleMentorVisionMemoryAndSensorTests.test_gemini_vision_payload_and_wake_word_anti_echo",
    "tests.test_security_fortress_bible_vision_and_memory.BibleMentorVisionMemoryAndSensorTests.test_memory_fts5_diacritics_and_full_crud",
    "tests.test_security_fortress_bible_vision_and_memory.SecurityFortressTests.test_audit_logger_sha256_hash_chain_and_tamper_detection",
    "tests.test_security_fortress_bible_vision_and_memory.SecurityFortressTests.test_maestri_anti_traversal_and_telegram_sender_auth",
    "tests.test_security_fortress_bible_vision_and_memory.SecurityFortressTests.test_polyglot_scanner_and_security_file_protection",
    "tests.test_security_fortress_bible_vision_and_memory.SecurityFortressTests.test_secret_redaction_and_url_validation",
    "tests.test_security_fortress_bible_vision_and_memory.SecurityFortressTests.test_sensitive_files_blocked_even_with_full_access",
    "tests.test_v7_full_evolution.V7FullEvolutionTests.test_01_ptbr_due_parser_and_proactive_scheduler",
    "tests.test_v7_full_evolution.V7FullEvolutionTests.test_02_hybrid_semantic_search_finds_conceptual_synonyms_without_exact_words",
    "tests.test_v7_full_evolution.V7FullEvolutionTests.test_03_live_affiliate_parser_and_price_drop_history",
    "tests.test_v7_full_evolution.V7FullEvolutionTests.test_05_adaptive_spectral_vad_neural_wake_and_safe_barge_in",
    "tests.test_v8_1_hq_fullscreen.V81HqFullscreenTests.test_01_office_flow_board_stages_links_latency_and_last_delivery",
    "tests.test_v8_1_hq_fullscreen.V81HqFullscreenTests.test_02_maestri_bidirectional_status_inbox_pull",
    "tests.test_v8_habbo_evolution_and_google.V8HabboEvolutionAndGoogleTests.test_04_maestri_mirror_and_external_ai_delegation",
    "tests.test_v9_bloco2_supermodules.TestV9Bloco2SuperModules.test_bible_v2_multi_translation_theology_cross_refs_and_cache",
    "tests.test_v9_bloco2_supermodules.TestV9Bloco2SuperModules.test_gods_eye_v2_dallas_brasil_world_pillars",
    "tests.test_v9_bloco2_supermodules.TestV9Bloco2SuperModules.test_openmausbot_guard_toggle_and_two_step_confirmation",
    "tests.test_v9_bloco2_supermodules.TestV9Bloco2SuperModules.test_polyglot_expanded_11_languages_and_sql_sandbox",
)


def build_safe_suite() -> unittest.TestSuite:
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for target in (*SAFE_TEST_MODULES, *SAFE_PARTIAL_TEST_METHODS):
        suite.addTests(loader.loadTestsFromName(target))
    return suite


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Executa apenas os testes seguros (offline/sem ações reais).")
    parser.add_argument("-v", "--verbose", action="store_true", help="Exibe saída detalhada de cada teste.")
    parser.add_argument("--list", action="store_true", help="Lista alvos seguros sem executá-los.")
    args = parser.parse_args(argv)

    if args.list:
        for mod in SAFE_TEST_MODULES:
            print(mod)
        for method in SAFE_PARTIAL_TEST_METHODS:
            print(method)
        return 0

    suite = build_safe_suite()
    runner = unittest.TextTestRunner(verbosity=2 if args.verbose else 1)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
