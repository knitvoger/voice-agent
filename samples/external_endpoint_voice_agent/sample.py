"""Create a Voice Agent that uses an existing external conversation-engine Connection."""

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

SAMPLE = "voice-agent-external-endpoint"
PREFIX = "voice-external-"
# Accept a name or the complete Cognitive Services project Connection resource ID.
CONNECTION_REFERENCE = (
    r"(?:[A-Za-z0-9][A-Za-z0-9_.-]*|"
    r"/subscriptions/[^/\s?#]+/resourceGroups/[^/\s?#]+/providers/"
    r"Microsoft\.CognitiveServices/accounts/[^/\s?#]+/projects/[^/\s?#]+/"
    r"connections/[^/\s?#]+)"
)


def required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Set {name} before running this sample.")
    return value


def project_endpoint(value: str) -> str:
    """Validate the Foundry project URL before giving it a bearer credential."""
    endpoint = value.rstrip("/")
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
        or not re.fullmatch(r"/api/projects/[^/]+", parsed.path)
        or "?" in endpoint
        or "#" in endpoint
        or any(character.isspace() for character in endpoint)
    ):
        raise ValueError(
            "Use https://<account>.services.ai.azure.com/api/projects/<project>."
        )
    return endpoint


def build_body(connection_id: str, voice: str) -> dict[str, Any]:
    """Use shared wire JSON; no unreleased external-endpoint SDK model is needed."""
    if len(connection_id) > 2048 or not re.fullmatch(
        CONNECTION_REFERENCE, connection_id, re.IGNORECASE
    ):
        raise ValueError(
            "Supply a Connection name or full same-project Connection ARM ID, not a URL."
        )
    if not voice.strip():
        raise ValueError("VOICE_NAME must not be empty.")
    body = json.loads(
        Path(__file__).with_name("agent.example.json").read_text(encoding="utf-8")
    )
    body["definition"]["conversation_engine"]["project_connection_id"] = connection_id
    body["definition"]["audio"]["output"]["voice"] = voice
    return body


def verify_engine(definition: dict[str, Any], expected: dict[str, Any]) -> None:
    """Fail if the saved version dropped or changed the external CE selection."""
    if (
        definition.get("kind") != "voice"
        or definition.get("sub_protocol") != "realtime"
        or definition.get("conversation_engine") != expected
        or definition.get("model")
        or definition.get("model_type")
    ):
        raise RuntimeError(
            "Stored definition differs from the requested external conversation engine."
        )


def create_agent(project: AIProjectClient, body: dict[str, Any], endpoint: str) -> str:
    name = PREFIX + uuid.uuid4().hex[:16]
    print(f"Voice agent: {name}", flush=True)
    print(
        f"Cleanup (also after an uncertain create): python sample.py delete {name}",
        flush=True,
    )
    # Do not retry an uncertain create; a version may already have been saved.
    created = project.agents.create_version(agent_name=name, body=body)
    stored = project.agents.get_version(agent_name=name, agent_version=created.version)
    verify_engine(
        stored.definition.as_dict(), body["definition"]["conversation_engine"]
    )
    print(f"Created and read back {name}:{created.version}. Agent retained.")
    print("This verifies saved configuration, not backend connectivity or audio.")
    print(
        "Talk: python ../subagent/client/voice_client.py "
        f"--project-endpoint {shlex.quote(endpoint)} "
        f"--agent-name {name}"
    )
    return name


def delete_agent(project: AIProjectClient, name: str) -> None:
    """Remove only a sample-owned Voice Agent, never its Connection or backend."""
    if not re.fullmatch(PREFIX + r"[0-9a-f]{16}", name):
        raise ValueError(
            "Delete accepts only the exact voice-external-<16 hex digits> name printed by this sample."
        )
    try:
        agent = project.agents.get(agent_name=name)
    except ResourceNotFoundError:
        print(f"Voice agent already absent: {name}")
        return
    latest = agent.versions.latest
    if (latest.metadata or {}).get("sample") != SAMPLE:
        raise ValueError(
            "Refusing to delete an agent without this sample's metadata marker."
        )
    project.agents.delete(agent_name=name)
    print(f"Deleted voice agent: {name}. Connection and external service unchanged.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser(
        "create", help="Create and retain a new external-CE Voice Agent."
    )
    create.add_argument(
        "--dry-run",
        action="store_true",
        help="Print JSON without authentication or network calls.",
    )
    delete = commands.add_parser(
        "delete", help="Delete only the sample-owned Voice Agent."
    )
    delete.add_argument("agent_name")
    args = parser.parse_args(argv)
    load_dotenv(Path(__file__).with_name(".env"))
    body = None
    if args.command == "create":
        body = build_body(
            required_env("EXTERNAL_CE_CONNECTION_ID"),
            os.getenv("VOICE_NAME", "en-US-AvaNeural").strip(),
        )
        if args.dry_run:
            print(json.dumps(body, indent=2))
            return
    endpoint = project_endpoint(required_env("AZURE_VOICE_AGENTS_ENDPOINT"))
    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(
            endpoint, credential, allow_preview=True, retry_total=0
        ) as project,
    ):
        if body is not None:
            create_agent(project, body, endpoint)
        else:
            delete_agent(project, args.agent_name)


if __name__ == "__main__":
    main()
