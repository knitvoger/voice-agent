"""Deploy a new stateless echo Hosted Agent using the supported code-ZIP API."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from azure.ai.projects import AIProjectClient, models
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

SOURCE = Path(__file__).with_name("echo_agent")


def package(destination: Path) -> str:
    """Bundle only the echo source and pinned requirements; preserve regular-file mode."""
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in ("main.py", "requirements.txt"):
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, (SOURCE / name).read_bytes())
    return hashlib.sha256(destination.read_bytes()).hexdigest()


def definition() -> models.HostedAgentDefinition:
    """Declare HTTP Invocations 2.0.0 without models, secrets, or infrastructure settings."""
    return models.HostedAgentDefinition(
        cpu="1",
        memory="2Gi",
        protocol_versions=[
            models.ProtocolVersionRecord(protocol="invocations", version="2.0.0")
        ],
        session_configuration=models.SessionConfiguration(idle_timeout_seconds=300),
        code_configuration=models.CodeConfiguration(
            runtime="python_3_13",
            entry_point=["python", "main.py"],
            dependency_resolution="remote_build",
        ),
    )


def deploy(
    project: AIProjectClient, name: str, output: Path, endpoint: str
) -> dict[str, Any]:
    """Create one new Agent, checkpoint its version, and verify bounded build/readback."""
    if output.exists():
        raise FileExistsError(
            "Choose a fresh deployment report; do not overwrite an earlier attempt."
        )
    try:
        project.agents.get(agent_name=name)
    except ResourceNotFoundError:
        pass
    else:
        raise ValueError(
            "Choose a new echo Agent name; existing Agents are never changed."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    artifact = output.with_suffix(".zip")
    digest = package(artifact)
    metadata = {
        "enableVnextExperience": "true",
        "voiceLiveCompatible": "true",
        "voiceLiveInvocationState": "stateless",
        "sample": "voice-agent-session-policies-echo",
    }
    report: dict[str, Any] = {
        "project_endpoint": endpoint,
        "agent_name": name,
        "artifact": str(artifact.resolve()),
        "code_sha256": digest,
        "metadata": metadata,
        "readback_verified": False,
    }
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"Creating Hosted echo {name}; retain {output} even if CREATE is uncertain.",
        flush=True,
    )
    with artifact.open("rb") as code:
        resource = project.agents.create_version_from_code(
            agent_name=name,
            definition=definition(),
            code=code,
            code_zip_sha256=digest,
            description="Stateless deterministic HTTP echo for Voice Agent session policies",
            metadata=metadata,
        )
    report["version"] = resource.version
    output.write_text(json.dumps(report, indent=2) + "\n")
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        stored = project.agents.get_version(
            agent_name=name, agent_version=resource.version
        ).as_dict()
        report["status"] = stored.get("status")
        output.write_text(json.dumps(report, indent=2) + "\n")
        print(f"{name}:{resource.version} status={report['status']}", flush=True)
        if report["status"] == "active":
            expected = definition().as_dict()
            observed = stored["definition"]
            for key in ("protocol_versions", "session_configuration", "cpu", "memory"):
                if observed.get(key) != expected[key]:
                    raise RuntimeError(f"Hosted readback differs at {key}")
            if (
                observed["code_configuration"].get("content_hash") != digest
                or stored.get("metadata") != metadata
            ):
                raise RuntimeError(
                    "Hosted code hash or metadata differs from the deployment request"
                )
            report["readback_verified"] = True
            output.write_text(json.dumps(report, indent=2) + "\n")
            return report
        if report["status"] == "failed":
            raise RuntimeError(
                "Remote build failed; preserve this version and inspect Foundry build logs."
            )
        time.sleep(5)
    raise TimeoutError(
        "Hosted build exceeded 600 seconds; inspect the saved version without replaying CREATE."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--agent-name", default="voice-policies-echo-" + uuid.uuid4().hex[:12]
    )
    args = parser.parse_args()
    load_dotenv(Path(__file__).with_name(".env"))
    endpoint = os.environ["AZURE_VOICE_AGENTS_ENDPOINT"].strip().rstrip("/")
    with (
        DefaultAzureCredential() as credential,
        AIProjectClient(
            endpoint=endpoint,
            credential=credential,
            allow_preview=True,
            retry_total=0,
        ) as project,
    ):
        report = deploy(project, args.agent_name, args.output, endpoint)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
