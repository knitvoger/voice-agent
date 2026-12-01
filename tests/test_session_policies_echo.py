"""Offline SDK HTTP checks for the stateless, concurrency-safe echo Hosted Agent."""

import asyncio
import importlib.util
import json
import stat
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from azure.core.exceptions import ResourceNotFoundError

pytest.importorskip(
    "azure.ai.agentserver.invocations",
    reason="Install samples/session_prewarming_and_sharing/echo_agent/requirements.txt for Hosted echo tests.",
)

ROOT = Path(__file__).resolve().parents[1] / "samples/session_prewarming_and_sharing"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


echo = load("policy_echo", ROOT / "echo_agent/main.py")
deployment = load("policy_echo_deploy", ROOT / "deploy_echo.py")


class EchoTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_sdk_asgi_concurrent_requests_have_independent_outputs(self):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=echo.app), base_url="http://test"
        ) as client:
            texts = ["caller one", "caller two", "你好，世界", "line one\nline two"]
            responses = await asyncio.gather(
                *(client.post("/invocations", json={"input": text}) for text in texts)
            )
        for text, response in zip(texts, responses):
            self.assertEqual(response.status_code, 200)
            events = [
                json.loads(line[6:])
                for line in response.text.splitlines()
                if line.startswith("data: ")
            ]
            self.assertEqual(
                events,
                [
                    {
                        "type": "output_audio_transcription.delta",
                        "delta": "Echo: " + text,
                    },
                    {
                        "type": "output_audio_transcription.done",
                        "text": "Echo: " + text,
                    },
                    {"type": "done"},
                ],
            )

    async def test_invalid_input_is_rejected_without_private_payload(self):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=echo.app), base_url="http://test"
        ) as client:
            for payload in (
                {"input": [], "secret": "private"},
                {"input": ""},
                ["wrong"],
            ):
                response = await client.post("/invocations", json=payload)
                self.assertEqual(response.status_code, 400)
                self.assertNotIn("private", response.text)

    def test_artifact_contains_only_regular_source_files_and_compatible_definition(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            artifact = Path(directory) / "code.zip"
            self.assertEqual(len(deployment.package(artifact)), 64)
            with zipfile.ZipFile(artifact) as archive:
                self.assertEqual(archive.namelist(), ["main.py", "requirements.txt"])
                for entry in archive.infolist():
                    self.assertTrue(stat.S_ISREG(entry.external_attr >> 16))
                    self.assertEqual(
                        archive.read(entry),
                        (ROOT / "echo_agent" / entry.filename).read_bytes(),
                    )
        body = deployment.definition().as_dict()
        self.assertEqual(
            body["protocol_versions"], [{"protocol": "invocations", "version": "2.0.0"}]
        )
        self.assertEqual(
            body["code_configuration"]["dependency_resolution"], "remote_build"
        )
        self.assertNotIn("environment_variables", body)

    def test_deploy_checkpoints_and_verifies_exact_new_version(self):
        project = SimpleNamespace(agents=MagicMock())
        project.agents.get.side_effect = ResourceNotFoundError("absent")
        accepted = {}

        def create(**kwargs):
            accepted.update(kwargs)
            return SimpleNamespace(version="7")

        def stored(**kwargs):
            self.assertEqual(kwargs, {"agent_name": "new-echo", "agent_version": "7"})
            body = deployment.definition().as_dict()
            body["code_configuration"]["content_hash"] = accepted["code_zip_sha256"]
            return SimpleNamespace(
                as_dict=lambda: {
                    "status": "active",
                    "definition": body,
                    "metadata": accepted["metadata"],
                }
            )

        project.agents.create_version_from_code.side_effect = create
        project.agents.get_version.side_effect = stored
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            output = Path(directory) / "deployment.json"
            result = deployment.deploy(
                project,
                "new-echo",
                output,
                "https://example.services.ai.azure.com/api/projects/test",
            )
            self.assertTrue(result["readback_verified"])
            self.assertEqual(json.loads(output.read_text())["version"], "7")
            with self.assertRaises(FileExistsError):
                deployment.deploy(project, "new-echo", output, "unused")
        self.assertEqual(project.agents.create_version_from_code.call_count, 1)
        self.assertFalse(project.agents.delete.called)

    def test_uncertain_deploy_retains_original_artifact_and_does_not_retry(self):
        project = SimpleNamespace(agents=MagicMock())
        project.agents.get.side_effect = ResourceNotFoundError("absent")
        project.agents.create_version_from_code.side_effect = TimeoutError("uncertain")
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            output = Path(directory) / "deployment.json"
            with self.assertRaises(TimeoutError):
                deployment.deploy(
                    project,
                    "new-echo",
                    output,
                    "https://example.services.ai.azure.com/api/projects/test",
                )
            report = json.loads(output.read_text())
            self.assertFalse(report["readback_verified"])
            self.assertEqual(report["agent_name"], "new-echo")
            self.assertTrue(output.with_suffix(".zip").is_file())
        self.assertEqual(project.agents.create_version_from_code.call_count, 1)
        self.assertFalse(project.agents.delete.called)


if __name__ == "__main__":
    unittest.main()
