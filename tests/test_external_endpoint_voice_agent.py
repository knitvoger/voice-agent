"""Offline external-CE sample contracts using the published Projects SDK."""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import os
import shutil
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from azure.ai.projects import AIProjectClient
from azure.core.credentials import AccessToken
from azure.core.exceptions import HttpResponseError
from azure.core.pipeline.transport import HttpResponse, HttpTransport

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = ROOT / "samples/external_endpoint_voice_agent"
SPEC = importlib.util.spec_from_file_location(
    "external_ce_sample", SAMPLE_DIR / "sample.py"
)
sample = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sample)
ENDPOINT = "https://sample.services.ai.azure.com/api/projects/sample"
NAME = "voice-external-0123456789abcdef"
ARM_ID = (
    "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.CognitiveServices/"
    "accounts/account/projects/sample/connections/Customer-CE"
)
ENVIRONMENT = {
    "PYTHON_DOTENV_DISABLED": "1",
    "EXTERNAL_CE_CONNECTION_ID": "customer-ce",
}


class OfflineCredential:
    def get_token(self, *scopes, **kwargs):
        return AccessToken("offline-test-token", 4102444800)


class OfflineResponse(HttpResponse):
    def __init__(self, request, status, payload):
        super().__init__(request, None)
        self.status_code = status
        self.reason = "offline response"
        self.content_type = "application/json"
        self.headers = {"Content-Type": self.content_type}
        self._body = json.dumps(payload).encode()

    def body(self):
        return self._body

    def text(self, encoding=None):
        return self._body.decode(encoding or "utf-8")

    def json(self):
        return json.loads(self._body)


class OfflineTransport(HttpTransport):
    def __init__(self, handler):
        self.handler = handler
        self.requests = []

    def open(self):
        pass

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def send(self, request, **kwargs):
        self.requests.append(request)
        status, payload = self.handler(request)
        return OfflineResponse(request, status, payload)


def version(body):
    return {
        "object": "agent.version",
        "id": "agent-version-id",
        "name": NAME,
        "version": "7",
        "created_at": 1700000000,
        **body,
    }


def client(transport):
    return AIProjectClient(
        ENDPOINT,
        OfflineCredential(),
        allow_preview=True,
        transport=transport,
        retry_total=0,
    )


class ExternalEndpointSampleTests(unittest.TestCase):
    def test_definition_has_only_external_reference_and_speech_configuration(self):
        definition = sample.build_body("customer-ce", "en-US-AvaNeural")["definition"]
        self.assertEqual(definition["kind"], "voice")
        self.assertEqual(definition["sub_protocol"], "realtime")
        self.assertEqual(
            definition["conversation_engine"],
            {"type": "external_endpoint", "project_connection_id": "customer-ce"},
        )
        self.assertFalse(definition["store"])
        self.assertEqual(definition["output_modalities"], ["audio"])
        self.assertEqual(
            definition["audio"]["input"]["transcription"]["model"], "azure-speech"
        )
        for direction in ("input", "output"):
            self.assertEqual(
                definition["audio"][direction]["format"],
                {"type": "audio/pcm", "rate": 24000},
            )
        for field in (
            "model",
            "model_type",
            "instructions",
            "reasoning",
            "tools",
            "handoff",
            "headers",
        ):
            self.assertNotIn(field, definition)

    def test_build_body_does_not_mutate_shared_template(self):
        sample.build_body(ARM_ID, "custom-voice")
        expected = json.loads((SAMPLE_DIR / "agent.example.json").read_text())
        self.assertEqual(sample.build_body("customer-ce", "en-US-AvaNeural"), expected)

    def test_invalid_connection_references_are_rejected(self):
        for value in (
            "",
            " ",
            "wss://ce.example.com/ce",
            "https://ce.example.com",
            "customer-ce\n",
            "/connections/ce",
            ARM_ID.replace("/projects/sample", ""),
            ARM_ID.replace(
                "Microsoft.CognitiveServices", "Microsoft.MachineLearningServices"
            ),
            ARM_ID + "/extra",
            "ce?key=secret",
            "ce#fragment",
            "a" * 2049,
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                sample.build_body(value, "voice")

    def test_blank_voice_is_rejected(self):
        with self.assertRaises(ValueError):
            sample.build_body("customer-ce", " ")

    def test_project_endpoint_validation(self):
        self.assertEqual(sample.project_endpoint(ENDPOINT + "/"), ENDPOINT)
        for value in (
            "http://sample/api/projects/sample",
            "https://user:secret@sample/api/projects/sample",
            "https://sample:8443/api/projects/sample",
            "https://sample/api/projects/",
            "https://sample/api/projects/p/agents",
            ENDPOINT + "?",
            ENDPOINT + "#fragment",
            ENDPOINT + "\n",
            "https:///api/projects/sample",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                sample.project_endpoint(value)

    def test_released_sdk_preserves_reference_on_wire_and_pinned_readback(self):
        for reference in ("Customer-CE", ARM_ID):
            with self.subTest(reference=reference):
                body = sample.build_body(reference, "voice")

                def handler(request, body=body):
                    parsed = urlsplit(request.url)
                    self.assertEqual(parsed.query, "api-version=v1")
                    if request.method == "POST":
                        self.assertEqual(
                            parsed.path, f"/api/projects/sample/agents/{NAME}/versions"
                        )
                        self.assertEqual(json.loads(request.body), body)
                    else:
                        self.assertEqual(request.method, "GET")
                        self.assertEqual(
                            parsed.path,
                            f"/api/projects/sample/agents/{NAME}/versions/7",
                        )
                    return 200, version(body)

                transport = OfflineTransport(handler)
                with (
                    client(transport) as project,
                    patch.object(sample.uuid, "uuid4") as uuid,
                    redirect_stdout(io.StringIO()),
                ):
                    uuid.return_value.hex = "0123456789abcdef0000000000000000"
                    self.assertEqual(sample.create_agent(project, body, ENDPOINT), NAME)
                self.assertEqual(
                    [r.method for r in transport.requests], ["POST", "GET"]
                )

    def test_readback_rejects_missing_changed_or_fallback_engine(self):
        body = sample.build_body("customer-ce", "voice")
        for field, value in (
            ("conversation_engine", None),
            (
                "conversation_engine",
                {"type": "hosted_agent", "name": "hosted", "version": "1"},
            ),
            (
                "conversation_engine",
                {"type": "external_endpoint", "project_connection_id": "other"},
            ),
            ("sub_protocol", "live"),
            ("kind", "prompt"),
            ("model", "gpt-realtime"),
            ("model_type", "managed"),
        ):
            with self.subTest(field=field, value=value):
                definition = copy.deepcopy(body["definition"])
                definition[field] = value
                with self.assertRaises(RuntimeError):
                    sample.verify_engine(
                        definition, body["definition"]["conversation_engine"]
                    )

    def test_uncertain_create_is_not_retried_and_prints_cleanup(self):
        transport = OfflineTransport(
            lambda request: (
                500,
                {"error": {"code": "ServerError", "message": "uncertain"}},
            )
        )
        output = io.StringIO()
        with (
            client(transport) as project,
            redirect_stdout(output),
            self.assertRaises(HttpResponseError),
        ):
            sample.create_agent(
                project, sample.build_body("customer-ce", "voice"), ENDPOINT
            )
        self.assertEqual(len(transport.requests), 1)
        self.assertRegex(
            output.getvalue(), r"python sample.py delete voice-external-[0-9a-f]{16}"
        )

    def test_delete_uses_marker_and_removes_only_voice_agent(self):
        body = sample.build_body("customer-ce", "voice")

        def handler(request):
            self.assertEqual(
                urlsplit(request.url).path, f"/api/projects/sample/agents/{NAME}"
            )
            if request.method == "GET":
                return 200, {"name": NAME, "versions": {"latest": version(body)}}
            self.assertEqual(request.method, "DELETE")
            return 200, {"name": NAME, "object": "agent.deleted", "deleted": True}

        transport = OfflineTransport(handler)
        with client(transport) as project, redirect_stdout(io.StringIO()):
            sample.delete_agent(project, NAME)
        self.assertEqual([r.method for r in transport.requests], ["GET", "DELETE"])

    def test_delete_refuses_foreign_names_before_any_request(self):
        transport = OfflineTransport(lambda request: self.fail("Unexpected request"))
        with client(transport) as project:
            for name in (
                "customer-ce",
                "voice-external-short",
                NAME + "/other",
                NAME + "\n",
            ):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    sample.delete_agent(project, name)
        self.assertFalse(transport.requests)

    def test_delete_refuses_missing_or_foreign_marker(self):
        for marker in (None, {}, {"sample": "other"}):
            with self.subTest(marker=marker):
                body = sample.build_body("customer-ce", "voice")
                body["metadata"] = marker
                transport = OfflineTransport(
                    lambda request, body=body: (
                        200,
                        {"name": NAME, "versions": {"latest": version(body)}},
                    )
                )
                with client(transport) as project, self.assertRaises(ValueError):
                    sample.delete_agent(project, NAME)
                self.assertEqual([r.method for r in transport.requests], ["GET"])

    def test_delete_already_absent_is_idempotent(self):
        transport = OfflineTransport(
            lambda request: (404, {"error": {"code": "NotFound", "message": "absent"}})
        )
        with client(transport) as project, redirect_stdout(io.StringIO()):
            sample.delete_agent(project, NAME)
        self.assertEqual([r.method for r in transport.requests], ["GET"])

    def test_dry_run_needs_no_endpoint_credentials_or_network(self):
        output = io.StringIO()
        with (
            patch.dict(os.environ, ENVIRONMENT, clear=True),
            patch.object(sample, "DefaultAzureCredential") as credential,
            patch.object(sample, "AIProjectClient") as project,
            redirect_stdout(output),
        ):
            sample.main(["create", "--dry-run"])
        credential.assert_not_called()
        project.assert_not_called()
        self.assertEqual(
            json.loads(output.getvalue()),
            sample.build_body("customer-ce", "en-US-AvaNeural"),
        )

    def test_delete_cli_does_not_require_connection_configuration(self):
        with (
            patch.dict(
                os.environ,
                {
                    "PYTHON_DOTENV_DISABLED": "1",
                    "AZURE_VOICE_AGENTS_ENDPOINT": ENDPOINT,
                },
                clear=True,
            ),
            patch.object(sample, "DefaultAzureCredential"),
            patch.object(sample, "AIProjectClient") as project,
            patch.object(sample, "delete_agent") as delete,
        ):
            sample.main(["delete", NAME])
        self.assertEqual(project.call_args.kwargs["retry_total"], 0)
        delete.assert_called_once_with(
            project.return_value.__enter__.return_value, NAME
        )

    def test_connection_template_contains_one_supported_header(self):
        properties = json.loads((SAMPLE_DIR / "connection.example.json").read_text())[
            "properties"
        ]
        self.assertEqual(properties["category"], "CustomKeys")
        self.assertEqual(properties["authType"], "CustomKeys")
        self.assertEqual(set(properties["credentials"]["keys"]), {"x-api-key"})
        self.assertTrue(properties["target"].startswith("wss://"))
        self.assertFalse(properties["isSharedToAll"])

    def test_csharp_dry_run_matches_python_for_both_reference_forms(self):
        dll = ROOT / "samples/CSharp/bin/Debug/net8.0/VoiceAgentSamples.dll"
        dotnet = shutil.which("dotnet")
        if not dotnet or not dll.is_file():
            self.skipTest("Build samples/CSharp first to check cross-language parity.")
        for reference in ("Customer-CE", ARM_ID):
            with self.subTest(reference=reference):
                result = subprocess.run(
                    [dotnet, str(dll), "external-endpoint", "create", "--dry-run"],
                    env={
                        **os.environ,
                        "EXTERNAL_CE_CONNECTION_ID": reference,
                        "VOICE_NAME": "custom-voice",
                    },
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(
                    json.loads(result.stdout),
                    sample.build_body(reference, "custom-voice"),
                )


if __name__ == "__main__":
    unittest.main()
