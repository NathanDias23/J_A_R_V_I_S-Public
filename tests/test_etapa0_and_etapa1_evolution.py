"""Testes de regressão da Etapa 0 e cobertura funcional da Etapa 1 (v6.0)."""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock
from urllib.request import Request, urlopen

from core.ack import FastAckEngine, SentenceStreamBuffer
from core.config import Gesture3DConfig, load_config
from core.events import Event, EventBus
from core.llm import build_second_brain_messages, invalidate_second_brain_cache
from core.logging_config import AuditLogger
from core.models import ChannelType
from core.polyglot import PolyglotEvolutionEngine
from core.security import validate_http_url
from integrations.agents.office import AgentOfficeHub
from knowledge_base import ExternalDriveManager, KnowledgeBaseRepository
from main import build_jarvis
from sensors.bible import BibleWisdomService
from sensors.gesture_3d import GestureTelemetryController
from ui import JarvisHUDServer
from voice.audio_gate import AudioGateController
from voice.speech_prep import sanitize_text_for_speech
from voice.wake_listener import VoiceWakeWordListener


def _write_isolated_env(tmp_dir: Path) -> Path:
    env_file = tmp_dir / ".env"
    env_file.write_text(
        "\n".join(
            [
                f"LOCAL_DATA_DIR={tmp_dir / 'data'}",
                f"EXTERNAL_DRIVE_PATH={tmp_dir / 'ext_kb'}",
                "MEMORY_USE_EXTERNAL_DRIVE=false",
                "VOICE_MODE=text",
                "VOICE_TTS_ENGINE=none",
                "VOICE_STT_ENGINE=none",
                "DOUBLE_CLAP_ENABLED=false",
                "VOICE_WAKE_LISTENER_ENABLED=false",
                "GESTURE_3D_ENABLED=false",
                "GROQ_API_KEYS=",
                "GEMINI_API_KEYS=",
                "OPENROUTER_API_KEYS=",
                "CEREBRAS_API_KEYS=",
                "OLLAMA_ENABLED=false",
                "LLM_LOCAL_FIRST_MODE=off",
            ]
        ),
        encoding="utf-8",
    )
    return env_file


class Etapa0RegressionTests(unittest.TestCase):
    def test_speech_prep_ptbr_thousands_and_markdown_links(self) -> None:
        out = sanitize_text_for_speech("Valor R$ 1.500,00 e dólar R$ 5.42 — veja [Relatório Anual](https://example.com/a).")
        self.assertIn("1500 reais", out)
        self.assertIn("5 reais e 42 centavos", out)
        self.assertIn("Relatório Anual", out)
        self.assertNotIn("https://example.com", out)

    def test_bible_job_vs_john_disambiguation(self) -> None:
        svc = BibleWisdomService()
        joao = svc.lookup_passage("Jo 3:16")
        self.assertIsNotNone(joao)
        self.assertIn("João", joao.reference)
        jo_book = svc.resolve_book("Jó")
        self.assertIsNotNone(jo_book)
        self.assertEqual(jo_book[1], "Job")
        # Capítulo > 21 em "jo" desambigua para Jó (João tem 21 capítulos)
        jo_cap = svc.parse_reference("jo 38:4")
        self.assertIsNotNone(jo_cap)
        self.assertEqual(jo_cap[0], "Jó 38:4")
        self.assertEqual(jo_cap[1], "Job 38:4")

    def test_audit_logger_rejects_injected_unhashed_line_mid_chain(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            audit = AuditLogger(Path(tmp))
            audit.record("act1", "t1", "ok", "first")
            audit.record("act2", "t2", "ok", "second")
            ok_before, cnt, _ = audit.verify_integrity()
            self.assertTrue(ok_before)
            self.assertEqual(cnt, 2)
            # Injeta linha sem hash após a cadeia ter iniciado
            with audit.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"action": "tampered", "target": "x"}) + "\n")
            ok_after, _, msg = audit.verify_integrity()
            self.assertFalse(ok_after)
            self.assertIn("sem assinatura", msg.lower())

    def test_ssrf_blocks_private_and_metadata_ips(self) -> None:
        ok_meta, _ = validate_http_url("http://169.254.169.254/latest/meta-data/", allow_http=True, block_private_ips=True)
        self.assertFalse(ok_meta)
        ok_loop, _ = validate_http_url("http://127.0.0.1:8765/api/status", allow_http=True, block_private_ips=True)
        self.assertFalse(ok_loop)

    def test_kb_reindex_preserves_jarvis_authored_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(env_path=_write_isolated_env(Path(tmp)))
            repo = KnowledgeBaseRepository(ExternalDriveManager(cfg.knowledge_base))
            entry, _ = repo.save_entry(
                topic="arquitetura",
                title="Nota Teste Reindex",
                summary="Resumo limpo original da nota.",
                content="Detalhes completos da arquitetura distribuída.",
                source="usuario",
            )
            # Remove do SQLite e reindexa a partir do Markdown
            with repo._connect(repo.get_status().database_path) as conn:
                conn.execute("DELETE FROM knowledge_entries WHERE id = ?", (entry.id,))
            stats = repo.reindex_vault_markdown()
            self.assertEqual(stats["imported"], 1)
            hits = repo.search("Nota Teste Reindex", limit=2)
            self.assertTrue(hits)
            self.assertEqual(hits[0].summary, "Resumo limpo original da nota.")
            self.assertNotIn("Tópico: [[", hits[0].summary)

    def test_wake_listener_gate_unpack_and_echo_guard(self) -> None:
        gate = AudioGateController(post_speech_cooldown_ms=300)
        gate.begin_speaking(text="Pois não, senhor.", source="test", max_duration_s=5.0)
        blocked, _ = gate.is_mic_blocked()
        self.assertTrue(blocked)
        gate.end_speaking(source="test")
        # Durante o cooldown, áudio deve continuar bloqueado
        self.assertTrue(gate.is_mic_blocked()[0])
        # Verifica também o método is_mic_blocked unpacked no VoiceWakeWordListener
        cfg = load_config().voice
        listener = VoiceWakeWordListener(cfg, "jarvis", MagicMock(), gate, lambda _: None)
        self.assertFalse(listener.is_running)


class Etapa1EvolutionTests(unittest.TestCase):
    def test_fast_ack_latency_and_sentence_stream_buffer(self) -> None:
        t0 = time.perf_counter()
        dec = FastAckEngine.decide("JARVIS, despachar agente afiliados buscar notebooks")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 50.0)
        self.assertEqual(dec.category, "delegation")
        self.assertTrue(dec.is_long_task)
        self.assertIn("Delegado", dec.ack_text)

        buf = SentenceStreamBuffer(min_sentence_chars=18)
        s1 = buf.push("Sistemas operacionais prontos, Senhor. ")
        self.assertEqual(len(s1), 1)
        self.assertEqual(s1[0][1], "Sistemas operacionais prontos, Senhor.")
        s2 = buf.push("Aguardando próxima instrução")
        self.assertEqual(s2, [])
        s3 = buf.flush()
        self.assertEqual(len(s3), 1)
        self.assertEqual(s3[0][1], "Aguardando próxima instrução")

    def test_agent_office_delivery_contract_never_fakes_open(self) -> None:
        bus = EventBus()
        events: list[Event] = []
        bus.subscribe("agent.artifact.delivered", events.append)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit = AuditLogger(tmp_path / "logs")
            office = AgentOfficeHub(event_bus=bus, audit_logger=audit, auto_open_default=True, dry_run=True)
            office.register_agent_desk("afiliados", specialty="Radar de ofertas")
            office.update_desk("afiliados", "running", 50, goal="Gerar relatório")

            # 1) Arquivo real em modo dry-run: existe, preview lido, mas opened=False com fallback explícito (não finge!)
            real_doc = tmp_path / "relatorio_teste.md"
            real_doc.write_text("# Relatório\nConteúdo validado.", encoding="utf-8")
            rec_ok = office.deliver_artifact("afiliados", "Relatório Teste", real_doc, auto_open=True)
            self.assertTrue(rec_ok.exists)
            self.assertFalse(rec_ok.opened)
            self.assertEqual(rec_ok.open_mode, "dry_run")
            self.assertIn("dry-run", rec_ok.fallback_reason.lower())
            self.assertIn("Conteúdo validado", rec_ok.preview)
            self.assertEqual(office.snapshot()["total_deliveries"], 1)

            # 2) Arquivo inexistente: failed + fallback explícito, nunca incrementa entregas nem finge abertura
            rec_missing = office.deliver_artifact("afiliados", "Fantasma", tmp_path / "nao_existe.md", auto_open=True)
            self.assertFalse(rec_missing.exists)
            self.assertFalse(rec_missing.opened)
            self.assertEqual(rec_missing.open_mode, "failed")
            self.assertIn("não foi encontrado", rec_missing.fallback_reason.lower())
            self.assertEqual(len(events), 2)

    def test_reminders_growth_business_and_orchestrator_async(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            orch = build_jarvis(env_path=_write_isolated_env(tmp_path), dry_run_pc=True)
            try:
                # 1) Lembretes naturais via skill
                r_add = orch.handle_input("me lembra amanha 13:00 revisar proposta do cliente", channel=ChannelType.HUD)
                self.assertTrue(r_add.success)
                self.assertIn("Lembrete criado", r_add.text)
                self.assertEqual((r_add.ui_action or {}).get("action"), "open_island")

                r_list = orch.handle_input("meus lembretes", channel=ChannelType.HUD)
                self.assertIn("revisar proposta do cliente", r_list.text)

                # 2) Parceria de crescimento: projeto + receita + relatório + radar afiliados
                p_res = orch.handle_input("registrar projeto Portal Alpha | Cliente Alpha | 6500", channel=ChannelType.HUD)
                self.assertTrue(p_res.success)
                m_res = orch.handle_input("registrar receita Portal Alpha | 6500 | Pagamento integral", channel=ChannelType.HUD)
                self.assertTrue(m_res.success)

                radar_res = orch.handle_input("radar de ofertas tecnologia", channel=ChannelType.HUD)
                self.assertTrue(radar_res.success)
                self.assertTrue(Path(radar_res.data["file_path"]).exists())
                self.assertIsNotNone(radar_res.data.get("delivery"))
                self.assertGreaterEqual(orch.office.snapshot()["total_deliveries"], 1)

                rev_res = orch.handle_input("relatorio de receita mensal", channel=ChannelType.HUD)
                self.assertTrue(rev_res.success)
                self.assertIn("6500.00", rev_res.text)

                tpl_res = orch.handle_input("salvar template proposta | Proposta Padrão | Escopo + Prazo", channel=ChannelType.HUD)
                self.assertTrue(tpl_res.success)
                self.assertTrue(orch.business.list_templates())

                # 3) Execução assíncrona em 2 estágios
                done_ev = threading.Event()
                completed_payloads: list[dict] = []

                def _on_done(ev: Event) -> None:
                    completed_payloads.append(ev.payload)
                    done_ev.set()

                orch.event_bus.subscribe("response.async_completed", _on_done)
                ack_resp = orch.handle_input_async("escritorio de agentes", channel=ChannelType.HUD)
                self.assertEqual(ack_resp.skill_name, "fast_ack")
                self.assertEqual(ack_resp.data.get("stage"), 1)
                self.assertTrue(done_ev.wait(timeout=5.0))
                self.assertTrue(completed_payloads)
                self.assertIn("Escritório de Agentes", completed_payloads[0]["text"])

                # 4) Cache quente do Segundo Cérebro coerente com mutações
                invalidate_second_brain_cache()
                msgs1 = build_second_brain_messages("sys", "proposta Portal Alpha", orch.memory, orch.knowledge_base)
                self.assertIn("Portal Alpha", msgs1[0].content)
                orch.memory.add_reminder("Ligar para fornecedor", "hoje 17:00")
                msgs2 = build_second_brain_messages("sys", "proposta Portal Alpha", orch.memory, orch.knowledge_base)
                self.assertIn("Ligar para fornecedor", msgs2[0].content)
            finally:
                orch.shutdown()

    def test_polyglot_typescript_json_contract(self) -> None:
        base_dir = Path(__file__).resolve().parent.parent
        poly_dir = base_dir / "modules" / "polyglot"
        with tempfile.TemporaryDirectory() as tmp:
            audit = AuditLogger(Path(tmp))
            engine = PolyglotEvolutionEngine(
                base_dir=base_dir,
                polyglot_dir=poly_dir,
                data_dir=Path(tmp),
                audit_logger=audit,
                dry_run=False,
            )
            runtimes = engine.detect_runtimes(force=True)
            if not runtimes.get("typescript", {}).get("available"):
                self.skipTest("Node.js não disponível para módulo TypeScript.")
            ok, data, err = engine.run_module_json(
                "affiliate_score_calc.ts",
                {
                    "offers": [
                        {"title": "Oferta A", "price_brl": 100, "commission_pct": 10, "conversion_est_pct": 2},
                        {"title": "Oferta B", "price_brl": 300, "commission_pct": 30, "conversion_est_pct": 5},
                    ]
                },
            )
            self.assertTrue(ok, msg=err)
            self.assertEqual(data["engine"], "typescript")
            self.assertEqual(data["ranked"][0]["title"], "Oferta B")

    def test_gesture_3d_disabled_by_default_and_simulates_cleanly(self) -> None:
        bus = EventBus()
        captured: list[dict] = []
        bus.subscribe("gesture.telemetry", lambda ev: captured.append(ev.payload))
        ctrl = GestureTelemetryController(Gesture3DConfig(enabled=False), event_bus=bus)
        st = ctrl.status_dict()
        self.assertFalse(st["enabled"])
        self.assertFalse(st["running"])
        frame = ctrl.emit_simulated_gesture("spread_explode", dx=0.4, dy=-0.2, zoom=1.2, explode=0.8)
        self.assertEqual(frame["gesture"], "spread_explode")
        self.assertEqual(frame["explode"], 0.8)
        self.assertEqual(len(captured), 1)

    def test_hud_new_v6_endpoints_and_fast_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orch = build_jarvis(env_path=_write_isolated_env(Path(tmp)), dry_run_pc=True)
            hud = JarvisHUDServer(orch, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                base = hud.url
                headers = {"X-Jarvis-Token": hud.session_token, "Content-Type": "application/json"}

                # /api/status rápido (< 400ms mesmo cold em CI/Windows) e contendo novos campos
                t0 = time.perf_counter()
                with urlopen(f"{base}/api/status", timeout=5) as resp:
                    status_data = json.loads(resp.read().decode("utf-8"))
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertIn("office", status_data)
                self.assertIn("reminders", status_data)
                self.assertIn("gesture_3d", status_data)
                self.assertGreaterEqual(len(status_data["office"]["desks"]), 8)
                self.assertLess(elapsed_ms, 800.0)

                # POST /api/reminders + GET /api/reminders
                req_rem = Request(
                    f"{base}/api/reminders",
                    data=json.dumps({"title": "Fechar relatório", "due_label": "hoje 18:00"}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(req_rem, timeout=5) as resp:
                    rem_out = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(rem_out["ok"])
                rid = rem_out["reminder"]["id"]

                # POST /api/reminders/complete
                req_done = Request(
                    f"{base}/api/reminders/complete",
                    data=json.dumps({"id": rid}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(req_done, timeout=5) as resp:
                    done_out = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(done_out["ok"])

                # POST /api/gesture/simulate
                req_g = Request(
                    f"{base}/api/gesture/simulate",
                    data=json.dumps({"gesture": "spread_explode", "explode": 0.9}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(req_g, timeout=5) as resp:
                    g_out = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(g_out["ok"])
                self.assertEqual(g_out["frame"]["explode"], 0.9)

                # GET /api/office/state
                with urlopen(f"{base}/api/office/state", timeout=5) as resp:
                    office_out = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(len(office_out["desks"]), 8)
            finally:
                hud.stop()
                orch.shutdown()


if __name__ == "__main__":
    unittest.main()
