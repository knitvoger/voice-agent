"""Create a Voice Agent with independent Hosted Session prewarming/sharing policies."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from azure.ai.projects import AIProjectClient
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

MODES = ("none", "prewarming", "sharing", "both")
SAMPLE = "voice-agent-session-policies"
PREFIX = "voice-policies-"


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Set {name} before running this sample.")
    return value


def project_endpoint() -> str:
    endpoint = required_env("AZURE_VOICE_AGENTS_ENDPOINT").rstrip("/")
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
        or not re.fullmatch(r"/api/projects/[^/]+", parsed.path)
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "Use https://<account>.services.ai.azure.com/api/projects/<project>."
        )
    return endpoint


def build_body(
    mode: str, hosted_name: str, hosted_version: str, voice: str
) -> dict[str, Any]:
    """Use a wire mapping: released SDKs need not expose the new policy models yet."""
    if mode not in MODES:
        raise ValueError(f"Choose a mode from {MODES}.")
    if not hosted_name.strip() or not re.fullmatch(r"[1-9][0-9]*", hosted_version):
        raise ValueError(
            "Supply HOSTED_AGENT_NAME and a positive numeric HOSTED_AGENT_VERSION (not latest)."
        )
    if not voice.strip():
        raise ValueError("VOICE_NAME must not be empty.")
    engine: dict[str, Any] = {
        "type": "hosted_agent",
        "name": hosted_name,
        "version": hosted_version,
    }
    if mode in {"prewarming", "both"}:
        engine["session_prewarming"] = {"type": "auto"}
    if mode in {"sharing", "both"}:
        engine["session_sharing"] = {"type": "auto"}
    return {
        "description": "Voice Agent with independent Hosted Session policies",
        "metadata": {"sample": SAMPLE},
        "definition": {
            "kind": "voice",
            "sub_protocol": "realtime",
            "conversation_engine": engine,
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "transcription": {"model": "azure-speech", "language": "en-US"},
                    "turn_detection": {
                        "type": "server_vad",
                        "threshold": 0.5,
                        "prefix_padding_ms": 300,
                        "silence_duration_ms": 500,
                    },
                },
                "output": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "voice": voice,
                    "voice_type": "azure-standard",
                },
            },
            "output_modalities": ["audio"],
            "store": False,
        },
    }


def verify_engine(actual: dict[str, Any], expected: dict[str, Any]) -> None:
    """Check the pinned target and both policies, including disabled ones."""
    if any(actual.get(key) != expected[key] for key in ("type", "name", "version")):
        raise RuntimeError(
            "Stored Hosted Agent target differs from the requested target."
        )
    for key in ("session_prewarming", "session_sharing"):
        # The service may represent a disabled policy by omission or explicit null.
        if actual.get(key) != expected.get(key):
            raise RuntimeError(f"Stored {key} differs from the requested policy.")


def create_agent(project: AIProjectClient, body: dict[str, Any], endpoint: str) -> str:
    name = PREFIX + uuid.uuid4().hex[:16]
    print(f"Voice agent: {name}", flush=True)
    print(
        f"Cleanup (also after an uncertain create): python sample.py delete {name}",
        flush=True,
    )
    # No automatic CREATE retry: an uncertain response could already have created a version.
    created = project.agents.create_version(agent_name=name, body=body)
    stored = project.agents.get_version(agent_name=name, agent_version=created.version)
    verify_engine(
        stored.definition.as_dict().get("conversation_engine") or {},
        body["definition"]["conversation_engine"],
    )
    print(f"Created and read back {name}:{created.version}. Agent retained.")
    print("Policies are saved; no warm/shared allocation has been verified.")
    print(
        "Talk: ../subagent/client/.venv/bin/python ../subagent/client/voice_client.py "
        f"--project-endpoint {shlex.quote(endpoint)} "
        f"--agent-name {name}"
    )
    return name


def delete_agent(project: AIProjectClient, name: str) -> None:
    if not re.fullmatch(PREFIX + r"[0-9a-f]{16}", name):
        raise ValueError(
            "Delete accepts only the exact voice-policies-<16 hex digits> name printed by this sample."
        )
    try:
        agent = project.agents.get(agent_name=name)
    except ResourceNotFoundError:
        print(f"Voice agent already absent: {name}")
        return
    if (agent.versions.latest.metadata or {}).get("sample") != SAMPLE:
        raise ValueError(
            "Refusing to delete an agent without this sample's metadata marker."
        )
    project.agents.delete(agent_name=name)
    print(f"Deleted voice agent: {name}. Hosted Agent unchanged.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser(
        "create", help="Create one new voice wrapper; leave the Hosted Agent unchanged."
    )
    create.add_argument("mode", choices=MODES)
    create.add_argument(
        "--dry-run",
        action="store_true",
        help="Print JSON without credentials or network calls.",
    )
    delete = commands.add_parser(
        "delete", help="Delete only a voice wrapper created by this sample."
    )
    delete.add_argument("agent_name")
    args = parser.parse_args(argv)
    load_dotenv(Path(__file__).with_name(".env"))
    body = None
    if args.command == "create":
        body = build_body(
            args.mode,
            required_env("HOSTED_AGENT_NAME"),
            required_env("HOSTED_AGENT_VERSION"),
            os.getenv("VOICE_NAME", "en-US-AvaNeural").strip(),
        )
        if args.dry_run:
            print(json.dumps(body, indent=2))
            return
    endpoint = project_endpoint()
    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(
            endpoint=endpoint, credential=credential, allow_preview=True, retry_total=0
        ) as project,
    ):
        if body is not None:
            create_agent(project, body, endpoint)
        else:
            delete_agent(project, args.agent_name)


if __name__ == "__main__":
    main()
