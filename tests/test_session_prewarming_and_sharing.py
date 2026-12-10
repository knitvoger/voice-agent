"""Offline policy/wire tests using the released Projects SDK and no Azure resources."""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import os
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
SPEC = importlib.util.spec_from_file_location(
    "session_policies_sample", ROOT / "samples/session_prewarming_and_sharing/sample.py"
)
sample = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sample)
ENDPOINT = "https://sample.services.ai.azure.com/api/projects/sample"
NAME = "voice-policies-0123456789abcdef"
ENVIRONMENT = {
    "PYTHON_DOTENV_DISABLED": "1",
    "HOSTED_AGENT_NAME": "customer-support",
    "HOSTED_AGENT_VERSION": "3",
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
        "version": "1",
        "created_at": 1700000000,
        **body,
    }


class SessionPolicyTests(unittest.TestCase):
    def test_four_independent_modes(self):
        for mode, warming, sharing in (
            ("none", False, False),
            ("prewarming", True, False),
            ("sharing", False, True),
            ("both", True, True),
        ):
            with self.subTest(mode=mode):
                body = sample.build_body(mode, "support", "3", "en-US-AvaNeural")
                definition = body["definition"]
                engine = definition["conversation_engine"]
                self.assertEqual(engine["type"], "hosted_agent")
                self.assertEqual(engine["name"], "support")
                self.assertEqual(engine["version"], "3")
                for field, enabled in (
                    ("session_prewarming", warming),
                    ("session_sharing", sharing),
                ):
                    self.assertEqual(
                        engine.get(field), {"type": "auto"} if enabled else None
                    )
                    self.assertEqual(field in engine, enabled)
                    self.assertNotIn(field, definition)
                self.assertEqual(definition["sub_protocol"], "realtime")
                self.assertFalse(definition["store"])
                self.assertNotIn("model", definition)
                self.assertNotIn("model_type", definition)

    def test_creation_wire_and_pinned_readback_for_all_modes(self):
        for mode in sample.MODES:
            with self.subTest(mode=mode):
                body = sample.build_body(mode, "support", "3", "en-US-AvaNeural")

                def handler(request, body=body):
                    path = urlsplit(request.url).path
                    if request.method == "POST":
                        self.assertEqual(
                            path, f"/api/projects/sample/agents/{NAME}/versions"
                        )
                        self.assertEqual(json.loads(request.body), body)
                        return 200, version(body)
                    self.assertEqual(request.method, "GET")
                    self.assertEqual(
                        path, f"/api/projects/sample/agents/{NAME}/versions/1"
                    )
                    return 200, version(body)

                transport = OfflineTransport(handler)
                with (
                    AIProjectClient(
                        ENDPOINT,
                        OfflineCredential(),
                        allow_preview=True,
                        transport=transport,
                        retry_total=0,
                    ) as client,
                    patch.object(sample.uuid, "uuid4") as uuid,
                    redirect_stdout(io.StringIO()),
                ):
                    uuid.return_value.hex = "0123456789abcdef0000000000000000"
                    self.assertEqual(sample.create_agent(client, body, ENDPOINT), NAME)
                self.assertEqual(
                    [r.method for r in transport.requests], ["POST", "GET"]
                )

    def test_all_nine_omitted_null_auto_roundtrips_with_released_sdk(self):
        omitted = object()
        for warming in (omitted, None, {"type": "auto"}):
            for sharing in (omitted, None, {"type": "auto"}):
                body = sample.build_body("none", "support", "3", "en-US-AvaNeural")
                engine = body["definition"]["conversation_engine"]
                for field, value in (
                    ("session_prewarming", warming),
                    ("session_sharing", sharing),
                ):
                    if value is not omitted:
                        engine[field] = value
                transport = OfflineTransport(
                    lambda request, body=body: (200, version(body))
                )
                with AIProjectClient(
                    ENDPOINT,
                    OfflineCredential(),
                    transport=transport,
                    allow_preview=True,
                ) as client:
                    result = client.agents.create_version(agent_name=NAME, body=body)
                self.assertEqual(json.loads(transport.requests[0].body), body)
                self.assertEqual(
                    result.definition.as_dict()["conversation_engine"], engine
                )

    def test_readback_detects_wrong_disabled_or_enabled_policy(self):
        for mode in sample.MODES:
            engine = sample.build_body(mode, "support", "3", "voice")["definition"][
                "conversation_engine"
            ]
            for field in (
                "type",
                "name",
                "version",
                "session_prewarming",
                "session_sharing",
            ):
                with self.subTest(mode=mode, field=field):
                    actual = copy.deepcopy(engine)
                    actual[field] = (
                        None if engine.get(field) is not None else {"type": "auto"}
                    )
                    with self.assertRaises(RuntimeError):
                        sample.verify_engine(actual, engine)
        expected = sample.build_body("none", "support", "3", "voice")["definition"][
            "conversation_engine"
        ]
        sample.verify_engine(
            {**expected, "session_prewarming": None, "session_sharing": None}, expected
        )

    def test_uncertain_create_is_not_retried_and_prints_cleanup(self):
        transport = OfflineTransport(
            lambda request: (503, {"error": {"code": "Unavailable"}})
        )
        with (
            AIProjectClient(
                ENDPOINT,
                OfflineCredential(),
                transport=transport,
                allow_preview=True,
                retry_total=0,
            ) as client,
            redirect_stdout(io.StringIO()) as output,
            self.assertRaises(HttpResponseError),
        ):
            sample.create_agent(
                client, sample.build_body("both", "support", "3", "voice"), ENDPOINT
            )
        self.assertEqual(len(transport.requests), 1)
        self.assertIn("python sample.py delete voice-policies-", output.getvalue())

    def test_delete_is_guarded_and_never_targets_hosted_agent(self):
        for marker in (None, {}, {"sample": "other"}, {"sample": sample.SAMPLE}):
            body = sample.build_body("both", "support", "3", "voice")
            body["metadata"] = marker

            def handler(request, body=body):
                self.assertEqual(
                    urlsplit(request.url).path, f"/api/projects/sample/agents/{NAME}"
                )
                if request.method == "GET":
                    return 200, {
                        "object": "agent",
                        "id": "agent-id",
                        "name": NAME,
                        "versions": {"latest": version(body)},
                    }
                self.assertEqual(request.method, "DELETE")
                return 200, {}

            transport = OfflineTransport(handler)
            with (
                AIProjectClient(
                    ENDPOINT,
                    OfflineCredential(),
                    transport=transport,
                    allow_preview=True,
                ) as client,
                redirect_stdout(io.StringIO()),
            ):
                if marker == {"sample": sample.SAMPLE}:
                    sample.delete_agent(client, NAME)
                    self.assertEqual(len(transport.requests), 2)
                else:
                    with self.assertRaises(ValueError):
                        sample.delete_agent(client, NAME)
                    self.assertEqual(len(transport.requests), 1)
                with self.assertRaises(ValueError):
                    sample.delete_agent(client, "existing-hosted-agent")

    def test_delete_missing_is_idempotent(self):
        transport = OfflineTransport(
            lambda request: (404, {"error": {"code": "NotFound"}})
        )
        with (
            AIProjectClient(
                ENDPOINT,
                OfflineCredential(),
                transport=transport,
                allow_preview=True,
            ) as client,
            redirect_stdout(io.StringIO()),
        ):
            sample.delete_agent(client, NAME)
        self.assertEqual(len(transport.requests), 1)

    def test_dry_runs_need_no_endpoint_credentials_or_network(self):
        for mode in sample.MODES:
            with (
                patch.dict(os.environ, ENVIRONMENT, clear=True),
                patch.object(
                    sample,
                    "DefaultAzureCredential",
                    side_effect=AssertionError("No credentials in dry-run"),
                ),
                patch.object(
                    sample, "AIProjectClient", side_effect=AssertionError("No network")
                ),
                redirect_stdout(io.StringIO()) as output,
            ):
                sample.main(["create", mode, "--dry-run"])
            self.assertEqual(
                json.loads(output.getvalue()),
                sample.build_body(mode, "customer-support", "3", "en-US-AvaNeural"),
            )

    def test_invalid_mode_target_and_endpoint(self):
        for mode, name, ver, voice in (
            ("warmup", "support", "1", "voice"),
            ("both", "", "1", "voice"),
            ("both", "support", "latest", "voice"),
            ("both", "support", "0", "voice"),
            ("both", "support", "-1", "voice"),
            ("both", "support", "1", ""),
        ):
            with self.assertRaises(ValueError):
                sample.build_body(mode, name, ver, voice)
        for endpoint in (
            "http://example.com/api/projects/p",
            "https://example.com",
            ENDPOINT + "?secret=x",
            ENDPOINT + "#fragment",
            "https://user:password@example.com/api/projects/p",
        ):
            with (
                patch.dict(os.environ, {"AZURE_VOICE_AGENTS_ENDPOINT": endpoint}),
                self.assertRaises(ValueError),
            ):
                sample.project_endpoint()


if __name__ == "__main__":
    unittest.main()
