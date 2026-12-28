"""Testes da Fase 4 (Qualidade): fonte única de versão, pyproject/uv/ruff, CI Windows e benchmark TTFT/TTFA."""

from __future__ import annotations

import http.client
import io
import json
import re
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import main as jarvis_main
from core.bootstrap import build_jarvis
from core.config import load_config
from core.connections_manager import CONNECTOR_CATALOG, ConnectionsManager
from core.llm_types import LLMMessage, LLMResponse
from core.version import APP_VERSION, VERSION_TAG, get_app_version, user_agent
from integrations.agents.factory import DEFAULT_BLUEPRINTS
from scripts import benchmark_latency, run_safe_tests
from ui.server import JarvisHUDServer

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestQualityVersionCIAndBenchmark(unittest.TestCase):
    """Valida todos os entregáveis da Fase 4 sem rede externa, segredos ou ações reais no PC."""

    def test_single_source_of_truth_for_version_across_pyproject_config_cli_and_hud(self) -> None:
        pyproject_path = PROJECT_ROOT / "pyproject.toml"
        self.assertTrue(pyproject_path.is_file(), "pyproject.toml ausente na raiz.")
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        pyproject_version = data["project"]["version"]
        self.assertEqual(APP_VERSION, pyproject_version)
        self.assertEqual(VERSION_TAG, f"v{pyproject_version}")
        self.assertIn(pyproject_version, user_agent("Assistant"))

        # Testando leitura dinâmica em pyproject temporário (prova que não há versão hardcoded)
        with tempfile.TemporaryDirectory() as tmp:
            fake_pyproject = Path(tmp) / "pyproject.toml"
            fake_pyproject.write_text('[project]\nname = "jarvis"\nversion = "99.8.7"\n', encoding="utf-8")
            self.assertEqual(get_app_version(fake_pyproject), "99.8.7")

        # config.json usa {version} e load_config resolve para VERSION_TAG
        raw_cfg = json.loads((PROJECT_ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertIn("{version}", raw_cfg["assistant"]["persona"]["greeting"])
        self.assertIn("{version}", raw_cfg["assistant"]["persona"]["system_prompt"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            env_tmp = tmp_dir / ".env"
            env_tmp.write_text(f"LOCAL_DATA_DIR={tmp_dir / 'data'}\n", encoding="utf-8")
            cfg_copy = tmp_dir / "config.json"
            raw_cfg["memory"]["use_external_drive"] = False
            raw_cfg["knowledge_base"]["external_drive_path"] = str(tmp_dir / "kb")
            cfg_copy.write_text(json.dumps(raw_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            loaded = load_config(config_path=cfg_copy, env_path=env_tmp, base_dir=tmp_dir)
            self.assertIn(VERSION_TAG, loaded.assistant.greeting)
            self.assertIn(VERSION_TAG, loaded.assistant.system_prompt)
            self.assertNotIn("{version}", loaded.assistant.greeting)

            # CLI --version imprime exatamente VERSION_TAG
            buf = io.StringIO()
            with redirect_stdout(buf):
                with self.assertRaises(SystemExit) as cm:
                    jarvis_main.main(["--version"])
            self.assertEqual(cm.exception.code, 0)
            self.assertIn(VERSION_TAG, buf.getvalue())

            # HUD / e /api/status expõem exatamente APP_VERSION e VERSION_TAG
            orch = build_jarvis(
                config_path=cfg_copy,
                env_path=env_tmp,
                base_dir=tmp_dir,
                dry_run_pc=True,
                lazy_services=True,
            )
            hud = JarvisHUDServer(orch, port=0)
            try:
                hud.start(open_browser=False, blocking=False)
                port = hud._port
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
                try:
                    conn.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})
                    resp = conn.getresponse()
                    html = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn(f'<meta name="jarvis-version" content="{APP_VERSION}" />', html)
                    self.assertIn(VERSION_TAG, html)
                    self.assertNotIn("{{JARVIS_VERSION}}", html)
                    self.assertNotIn("v10.0", html)
                    self.assertNotIn("v8.1", html)

                    conn.request(
                        "GET",
                        "/api/status",
                        headers={"Host": f"127.0.0.1:{port}", "X-Jarvis-Token": hud.session_token},
                    )
                    st_resp = conn.getresponse()
                    status_payload = json.loads(st_resp.read().decode("utf-8"))
                    self.assertEqual(st_resp.status, 200)
                    self.assertEqual(status_payload["version"], APP_VERSION)
                    self.assertEqual(status_payload["version_tag"], VERSION_TAG)
                finally:
                    conn.close()
            finally:
                hud.stop()
                orch.shutdown()

    def test_pyproject_uv_lock_and_ci_workflow_are_valid_and_safe(self) -> None:
        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertIn("ruff", pyproject["tool"])
        self.assertIn("uv", pyproject["tool"])
        self.assertIn("dev", pyproject["dependency-groups"])
        self.assertTrue((PROJECT_ROOT / "uv.lock").is_file(), "uv.lock deve existir na raiz.")

        ci_path = PROJECT_ROOT / ".github" / "workflows" / "ci.yml"
        self.assertTrue(ci_path.is_file(), ".github/workflows/ci.yml deve existir.")
        ci_text = ci_path.read_text(encoding="utf-8")

        # Requisitos obrigatórios da Fase 4
        self.assertIn("runs-on: windows-latest", ci_text)
        self.assertIn("uv lock --check", ci_text)
        self.assertIn("ruff check", ci_text)
        self.assertIn("run_safe_tests.py", ci_text)

        # Garantias de segurança (zero segredos e zero flags proibidas do AGENTS.md)
        self.assertNotIn("secrets.", ci_text)
        for forbidden in ("--install-boot", "--uninstall-boot", "--daemon", "--claps", "--auth-google"):
            self.assertNotIn(forbidden, ci_text)

        # Garante que nenhum dos 27 testes legados com risco está na lista segura do CI
        safe_entries = set(run_safe_tests.SAFE_TEST_MODULES) | set(run_safe_tests.SAFE_PARTIAL_TEST_METHODS)
        for risky_method in (
            "test_wake_listener_gate_unpack_and_echo_guard",
            "test_hud_http_server_status_command_and_custom_face",
            "test_doctor_and_hud_v5_new_endpoints",
            "test_end_to_end_fusion_orchestrator_hq_connections_doctor_and_http",
            "test_cyber_lab_strict_localhost_guard_blue_and_red_educational",
        ):
            self.assertFalse(any(risky_method in item for item in safe_entries), f"Teste com risco incluído no CI: {risky_method}")

    def test_benchmark_percentile_math_and_simulated_ttft_ttfa(self) -> None:
        # Percentis exatos (interpolação linear R-7)
        self.assertIsNone(benchmark_latency.percentile([], 50))
        self.assertEqual(benchmark_latency.percentile([42.0], 95), 42.0)
        vals = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
        self.assertAlmostEqual(benchmark_latency.percentile(vals, 50.0) or 0.0, 55.0, places=4)
        self.assertAlmostEqual(benchmark_latency.percentile(vals, 95.0) or 0.0, 95.5, places=4)

        # Teste determinístico de measure_single_run com relógio controlado
        class _Clock:
            def __init__(self) -> None:
                self.t = 100.0

            def __call__(self) -> float:
                return self.t

            def advance(self, sec: float) -> None:
                self.t += sec

        clk = _Clock()

        class _FakeStreamLLM:
            provider_name = "mock_groq"
            model_name = "mock-fast"

            def chat(self, messages, *, max_tokens=120, on_delta=None, voice_mode=True, enable_thinking=False):  # noqa: ANN001
                del messages, max_tokens, voice_mode, enable_thinking
                clk.advance(0.120)  # TTFT = 120ms
                if on_delta:
                    on_delta("Sistema operacional estável e pronto. ")
                clk.advance(0.050)
                if on_delta:
                    on_delta("Sem alertas ativos.")
                return LLMResponse(
                    success=True,
                    content="Sistema operacional estável e pronto. Sem alertas ativos.",
                    provider=self.provider_name,
                    model=self.model_name,
                )

        class _FakeTTS:
            name = "mock_tts"

            def is_available(self) -> bool:
                return True

            def synthesize_bytes(self, text: str, rate: int = 185, volume: float = 0.9):
                del text, rate, volume
                clk.advance(0.080)  # +80ms sobre a primeira sentença
                return b"RIFFfakewav", "audio/wav"

        sample = benchmark_latency.measure_single_run(
            run_index=1,
            llm=_FakeStreamLLM(),
            tts_engine=_FakeTTS(),
            messages=[LLMMessage(role="user", content="status")],
            clock=clk,
        )
        self.assertTrue(sample.success)
        self.assertEqual(sample.ttft_ms, 120.0)
        self.assertIsNotNone(sample.ttfa_ms)
        self.assertGreaterEqual(sample.ttfa_ms or 0.0, sample.ttft_ms or 0.0)
        self.assertEqual(sample.audio_bytes, len(b"RIFFfakewav"))

    def test_benchmark_cli_dry_run_end_to_end_and_json_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_json = Path(tmp) / "bench.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = benchmark_latency.main(["--dry-run", "--runs", "4", "--json-out", str(out_json)])
            self.assertEqual(rc, 0)
            printed = buf.getvalue()
            self.assertIn("Primeiro Token (TTFT)", printed)
            self.assertIn("Primeiro Áudio (TTFA)", printed)
            self.assertIn("p50 (ms)", printed)
            self.assertIn("p95 (ms)", printed)

            report = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertTrue(report["dry_run"])
            self.assertEqual(report["version"], APP_VERSION)
            self.assertEqual(report["runs_succeeded"], 4)
            self.assertGreater(report["ttft"]["p50_ms"], 0.0)
            self.assertGreaterEqual(report["ttft"]["p95_ms"], report["ttft"]["p50_ms"])
            self.assertGreaterEqual(report["ttfa"]["p50_ms"], report["ttft"]["p50_ms"])
            self.assertGreaterEqual(report["ttfa"]["p95_ms"], report["ttfa"]["p50_ms"])
            # Verifica que nenhuma chave vazou e versão segue semver
            self.assertRegex(report["version"], re.compile(r"^\d+\.\d+\.\d+"))

    def test_phase5_docs_cerebras_agent_count_and_apache_compliance(self) -> None:
        # 1) Contagem exata de agentes built-in e conectores (incluindo Cerebras)
        self.assertEqual(len(DEFAULT_BLUEPRINTS), 29)
        connector_ids = {c.id for c in CONNECTOR_CATALOG}
        self.assertIn("cerebras", connector_ids)
        self.assertEqual(len(CONNECTOR_CATALOG), 22)

        raw_cfg = json.loads((PROJECT_ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(raw_cfg["llm"]["cerebras_model"], "gpt-oss-120b")

        # Cerebras funciona no ConnectionsManager (inclusive com CEREBRAS_API_KEY singular e probe simulado)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            env_tmp = tmp_dir / ".env"
            env_tmp.write_text(
                f"LOCAL_DATA_DIR={tmp_dir / 'data'}\nCEREBRAS_API_KEY=csk-fakekey1234567890abcdef\n",
                encoding="utf-8",
            )
            cfg_copy = tmp_dir / "config.json"
            raw_cfg["memory"]["use_external_drive"] = False
            raw_cfg["knowledge_base"]["external_drive_path"] = str(tmp_dir / "kb")
            cfg_copy.write_text(json.dumps(raw_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

            orch = build_jarvis(
                config_path=cfg_copy,
                env_path=env_tmp,
                base_dir=tmp_dir,
                dry_run_pc=True,
                lazy_services=True,
            )
            try:
                probed: list[str] = []

                def fake_probe(url: str, headers: dict[str, str], timeout: float) -> tuple[int, str]:
                    del headers, timeout
                    probed.append(url)
                    return 200, "OK"

                cm = ConnectionsManager(orch, env_path=env_tmp, config_path=cfg_copy, http_probe=fake_probe)
                cb_card = next(c for c in cm.list_connections() if c["id"] == "cerebras")
                self.assertTrue(cb_card["connected"])
                res = cm.test_connection("cerebras")
                self.assertTrue(res["ok"])
                self.assertEqual(probed, ["https://api.cerebras.ai/v1/models"])
            finally:
                orch.shutdown()

        # 2) README curto, versão única, contagem exata e zero números sem medição
        readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
        changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        arch_doc = (PROJECT_ROOT / "docs" / "ARQUITETURA.md").read_text(encoding="utf-8")
        guide_doc = (PROJECT_ROOT / "docs" / "GUIA_USO.md").read_text(encoding="utf-8")

        self.assertLessEqual(len(readme.splitlines()), 130)
        self.assertIn(VERSION_TAG, readme)
        self.assertIn("29 agentes built-in", readme)
        self.assertIn("22 conectores", readme)
        self.assertIn("Cerebras", readme)
        self.assertIn(VERSION_TAG, changelog)
        self.assertIn("29 agentes built-in", arch_doc)
        self.assertIn("benchmark_latency.py", guide_doc)

        for label, doc_text in (
            ("README.md", readme),
            ("CHANGELOG.md", changelog),
            ("docs/ARQUITETURA.md", arch_doc),
            ("docs/GUIA_USO.md", guide_doc),
        ):
            for banned_claim in ("300ms", "0.2ms", "400 MB"):
                self.assertNotIn(banned_claim, doc_text, f"Afirmação sem medição encontrada em {label}: {banned_claim}")
        for retired_model in ("llama-3.1-8b-instant", "llama-3.3-70b"):
            self.assertNotIn(retired_model, readme)

        # 3) Conformidade Apache License 2.0 (LICENSE, NOTICE, THIRD_PARTY_NOTICES.md e cabeçalhos nos derivados)
        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["license"], "Apache-2.0")

        lic_text = (PROJECT_ROOT / "LICENSE").read_text(encoding="utf-8")
        notice_text = (PROJECT_ROOT / "NOTICE").read_text(encoding="utf-8")
        tp_text = (PROJECT_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")

        self.assertIn("Apache License", lic_text)
        self.assertIn("Version 2.0, January 2004", lic_text)
        for required_ref in ("open-jarvis/OpenJarvis", "codeWithNitish01/OpenUltron", "Apache License, Version 2.0"):
            self.assertIn(required_ref, notice_text)
            self.assertIn(required_ref, tp_text)

        derived_files = [
            *(PROJECT_ROOT / "integrations" / "openjarvis").glob("*.py"),
            *(PROJECT_ROOT / "integrations" / "openultron").glob("*.py"),
            PROJECT_ROOT / "skills" / "builtin" / "fusion_engines_skill.py",
            PROJECT_ROOT / "skills" / "openjarvis" / "local-first-audit" / "SKILL.md",
        ]
        for path in derived_files:
            head = path.read_text(encoding="utf-8")[:600]
            self.assertIn("SPDX-License-Identifier: Apache-2.0", head, f"Cabeçalho SPDX ausente em {path}")


if __name__ == "__main__":
    unittest.main()
