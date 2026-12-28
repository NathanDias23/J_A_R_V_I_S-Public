"""Testes abrangentes da evolução v7.0 (todos os 9 pilares + E2E HTTP/SSE/DOM do HUD modular)."""

from __future__ import annotations

import json
import math
import re
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

from core.events import Event, EventBus
from core.scheduler import ProactiveScheduler, compute_next_schedule_run, parse_ptbr_due_datetime
from core.setup_connectors import ConnectorSetupAssistant
from integrations.business.sources import AffiliateMarketSources
from knowledge_base import ExternalDriveManager, KnowledgeBaseRepository
from main import build_jarvis
from memory import MemoryManager
from ui import JarvisHUDServer
from ui.native_island import pin_window_always_on_top
from voice.audio_gate import AudioGateController
from voice.neural_wake import AdaptiveSpeechVad, NeuralWakeWordDetector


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


class V7FullEvolutionTests(unittest.TestCase):
    def test_01_ptbr_due_parser_and_proactive_scheduler(self) -> None:
        ref = datetime(2026, 12, 20, 10, 0, 0)
        d_tmrw = parse_ptbr_due_datetime("amanhã 13:00", now=ref)
        self.assertIsNotNone(d_tmrw)
        self.assertEqual((d_tmrw.day, d_tmrw.hour, d_tmrw.minute), (21, 13, 0))

        d_rel = parse_ptbr_due_datetime("daqui a 15 minutos", now=ref)
        self.assertEqual(d_rel, ref + timedelta(minutes=15))

        d_next = compute_next_schedule_run("todo dia 08:00", now=ref)
        self.assertIsNotNone(d_next)
        self.assertEqual((d_next.day, d_next.hour), (21, 8))

        with tempfile.TemporaryDirectory() as tmp:
            mem = MemoryManager(Path(tmp) / "mem.db")
            bus = EventBus()
            rem_events: list[Event] = []
            job_events: list[Event] = []
            bus.subscribe("reminder.due", rem_events.append)
            bus.subscribe("scheduler.job_ran", job_events.append)

            past_iso = (ref - timedelta(minutes=2)).isoformat(timespec="seconds")
            mem.add_reminder("Enviar proposta comercial", due_label="hoje 09:58", due_at=past_iso)
            mem.add_scheduled_job("briefing_matinal", "todo dia 08:00", "status", next_run_at=past_iso)

            ran_cmds: list[str] = []
            sched = ProactiveScheduler(
                memory=mem,
                command_runner=lambda c: ran_cmds.append(c) or f"ok:{c}",
                event_bus=bus,
                dry_run=True,
            )
            out1 = sched.check_once(now=ref)
            self.assertEqual(len(out1["fired_reminders"]), 1)
            self.assertEqual(len(out1["fired_jobs"]), 1)
            self.assertEqual(ran_cmds, ["status"])
            self.assertEqual(len(rem_events), 1)
            self.assertEqual(len(job_events), 1)

            # Idempotência: segunda verificação no mesmo instante não re-dispara!
            out2 = sched.check_once(now=ref)
            self.assertEqual(len(out2["fired_reminders"]), 0)
            self.assertEqual(len(out2["fired_jobs"]), 0)

    def test_02_hybrid_semantic_search_finds_conceptual_synonyms_without_exact_words(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mem = MemoryManager(tmp_path / "mem.db")
            mem.add_learning("Receita mensal de R$ 6.500 recebida via PIX do contrato", category="decisao")
            mem.add_learning("Treino de musculação às 06:30 toda terça e quinta", category="habito")

            # Consulta sem nenhuma palavra exata em comum ("quanto faturei" -> cluster financeiro -> "Receita mensal")
            hits = mem.search_learnings("quanto faturei com vendas", limit=3)
            self.assertTrue(hits)
            self.assertIn("Receita mensal", hits[0].content)

            # Também valida no Segundo Cérebro (KnowledgeBaseRepository)
            from core.config import load_config

            cfg = load_config(env_path=_write_isolated_env(tmp_path))
            kb = KnowledgeBaseRepository(ExternalDriveManager(cfg.knowledge_base))
            kb.save_entry(
                topic="negocios",
                title="Orçamento Comercial Cliente Beta",
                summary="Documento de contrato e escopo comercial enviado ao cliente.",
                content="Detalhes de entrega e prazo comercial.",
                source="usuario",
            )
            kb_hits = kb.search("proposta parceria negocios", limit=2)
            self.assertTrue(kb_hits)
            self.assertIn("Orçamento Comercial", kb_hits[0].title)

    def test_03_live_affiliate_parser_and_price_drop_history(self) -> None:
        sample_ml = {
            "results": [
                {
                    "title": "Monitor Ultrawide 29 IPS Full HD",
                    "price": 899.0,
                    "original_price": 1199.0,
                    "permalink": "https://produto.mercadolivre.com.br/MLB-123",
                }
            ]
        }
        parsed = AffiliateMarketSources.parse_mercadolivre_payload(sample_ml, niche="monitores")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["program"], "Mercado Livre Afiliados")
        self.assertAlmostEqual(parsed[0]["discount_pct"], 25.0, places=1)

        with tempfile.TemporaryDirectory() as tmp:
            mem = MemoryManager(Path(tmp) / "mem.db")
            mem.record_affiliate_offer(
                niche="tecnologia",
                title="Monitor Ultrawide 29",
                price_brl=1000.0,
                url="https://produto.mercadolivre.com.br/MLB-123",
            )
            prev = mem.get_previous_offer_price("Monitor Ultrawide 29", "https://produto.mercadolivre.com.br/MLB-123")
            self.assertEqual(prev, 1000.0)

    def test_04_multi_agent_dag_pipeline_with_qa_seal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orch = build_jarvis(env_path=_write_isolated_env(Path(tmp)), dry_run_pc=True)
            try:
                pipe_events: list[Event] = []
                orch.event_bus.subscribe("agent.pipeline.update", pipe_events.append)

                res = orch.handle_input("pipeline campanha_afiliados produtividade")
                self.assertTrue(res.success)
                self.assertIn("SELO QA", res.text.upper())
                self.assertTrue(res.data.get("qa_passed"))
                self.assertEqual(len(res.data.get("stages", [])), 3)
                self.assertTrue(Path(res.data["file_path"]).exists())
                self.assertGreaterEqual(len(pipe_events), 3)
                self.assertEqual((res.data.get("delivery") or {}).get("qa_seal"), "APROVADO (SELO QA)")
            finally:
                orch.shutdown()

    def test_05_adaptive_spectral_vad_neural_wake_and_safe_barge_in(self) -> None:
        import numpy as np

        sr = 16000
        t = np.linspace(0, 0.1, 1600, endpoint=False, dtype=np.float32)
        vad = AdaptiveSpeechVad(base_threshold=0.015)

        # Sinal de ruído grave 60Hz (ventoinha/rede elétrica) NÃO deve ser classificado como fala
        hum_60hz = 0.08 * np.sin(2.0 * math.pi * 60.0 * t)
        is_sp_hum, _ = vad.evaluate(hum_60hz, sample_rate=sr)
        self.assertFalse(is_sp_hum)

        # Sinal vocal na banda 800Hz + 1400Hz deve ser classificado como fala
        voice_sig = 0.12 * np.sin(2.0 * math.pi * 800.0 * t) + 0.08 * np.sin(2.0 * math.pi * 1400.0 * t)
        is_sp_voice, score = vad.evaluate(voice_sig, sample_rate=sr)
        self.assertTrue(is_sp_voice)
        self.assertGreater(score, 0.4)

        nw = NeuralWakeWordDetector("hey_jarvis")
        self.assertIn("vad_mode", nw.status_dict())

        # Barge-In seguro + Headset Mode
        gate = AudioGateController(post_speech_cooldown_ms=650)
        stopped_flag = {"stopped": False}
        gate.begin_speaking(text="Resposta longa do JARVIS", source="local", max_duration_s=20.0)
        self.assertTrue(gate.is_speaking())
        gate.set_headset_mode(True)
        barge = gate.request_barge_in(stop_tts_fn=lambda: stopped_flag.__setitem__("stopped", True))
        self.assertTrue(barge["interrupted"])
        self.assertTrue(stopped_flag["stopped"])
        self.assertFalse(gate.is_speaking())
        self.assertEqual(barge["cooldown_ms"], 60)

    def test_06_always_on_top_island_and_connector_setup_assistant(self) -> None:
        ok_pin, msg_pin = pin_window_always_on_top(topmost=True, borderless=True, dry_run=True)
        self.assertTrue(ok_pin)
        self.assertIn("dry-run", msg_pin.lower())

        with tempfile.TemporaryDirectory() as tmp:
            orch = build_jarvis(env_path=_write_isolated_env(Path(tmp)), dry_run_pc=True)
            try:
                items = ConnectorSetupAssistant.audit_all(orch.config, orch.sensors)
                ids = {x["id"] for x in items}
                self.assertTrue({"email", "whatsapp", "telegram", "google", "spotify", "ollama_local"}.issubset(ids))
                report = ConnectorSetupAssistant.format_audit_report(items)
                self.assertIn("ASSISTENTE DE CONECTORES", report)
            finally:
                orch.shutdown()

    def test_07_hud_modular_frontend_e2e_assets_dom_and_v7_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orch = build_jarvis(env_path=_write_isolated_env(Path(tmp)), dry_run_pc=True)
            hud = JarvisHUDServer(orch, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                base = hud.url
                headers = {"X-Jarvis-Token": hud.session_token, "Content-Type": "application/json"}

                # 1) HTML principal carrega todos os módulos JS v7.0 e contém os novos elementos DOM
                with urlopen(f"{base}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                for mod_src in (
                    "/static/core3d.js",
                    "/static/js/voice_tts.js",
                    "/static/js/island.js",
                    "/static/js/office.js",
                    "/static/app.js",
                ):
                    self.assertIn(mod_src, html)
                    with urlopen(f"{base}{mod_src}", timeout=5) as rs:
                        self.assertEqual(rs.status, 200)
                        self.assertGreater(len(rs.read()), 500)

                for required_id in (
                    "dynamic-island",
                    "island-pin-btn",
                    "office-pipeline-btn",
                    "office-pipeline-banner",
                    "agents-office-canvas",
                    "artifact-modal",
                    "barge-in-btn",
                    "headset-mode-btn",
                ):
                    self.assertRegex(html, rf'id="{re.escape(required_id)}"')

                # 2) Scheduler API: criar + listar + deletar rotina recorrente
                req_job = Request(
                    f"{base}/api/scheduler/jobs",
                    data=json.dumps(
                        {"name": "Briefing", "schedule_spec": "todo dia 08:00", "command_text": "status"}
                    ).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(req_job, timeout=5) as r:
                    job_out = json.loads(r.read().decode("utf-8"))
                self.assertTrue(job_out["ok"])
                jid = job_out["job"]["id"]

                with urlopen(f"{base}/api/scheduler/jobs", timeout=5) as r:
                    jobs_list = json.loads(r.read().decode("utf-8"))
                self.assertTrue(any(j["id"] == jid for j in jobs_list["jobs"]))

                req_del = Request(f"{base}/api/scheduler/jobs/{jid}", headers={"X-Jarvis-Token": hud.session_token}, method="DELETE")
                with urlopen(req_del, timeout=5) as r:
                    self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])

                # 3) Pipelines DAG API
                with urlopen(f"{base}/api/office/pipelines", timeout=5) as r:
                    pipes = json.loads(r.read().decode("utf-8"))
                self.assertGreaterEqual(len(pipes["pipelines"]), 3)

                req_pipe = Request(
                    f"{base}/api/office/pipeline",
                    data=json.dumps({"pipeline": "relatorio_executivo", "topic": "mensal", "auto_open": True}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(req_pipe, timeout=8) as r:
                    p_out = json.loads(r.read().decode("utf-8"))
                self.assertTrue(p_out["ok"])
                self.assertEqual(p_out["qa_seal"], "APROVADO (SELO QA)")

                # 4) Barge-In, Headset Mode, Island Pin & Connectors Audit
                for endpoint, body in (
                    ("/api/voice/headset-mode", {"enabled": True}),
                    ("/api/voice/barge-in", {}),
                    ("/api/ui/island-pin", {"topmost": True}),
                ):
                    req = Request(
                        f"{base}{endpoint}",
                        data=json.dumps(body).encode("utf-8"),
                        headers=headers,
                        method="POST",
                    )
                    with urlopen(req, timeout=5) as r:
                        self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])

                with urlopen(f"{base}/api/connectors/audit", timeout=5) as r:
                    conn_out = json.loads(r.read().decode("utf-8"))
                self.assertTrue(conn_out["ok"])
                self.assertGreaterEqual(len(conn_out["connectors"]), 6)
            finally:
                hud.stop()
                orch.shutdown()


if __name__ == "__main__":
    unittest.main()
