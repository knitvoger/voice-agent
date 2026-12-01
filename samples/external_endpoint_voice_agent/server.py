"""Authenticate an external WSS ingress around the pinned Basic Python Bridge sample."""

from __future__ import annotations

import argparse
import hmac
import importlib.util
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

# Pin application lifecycle code as well as the upstream uv.lock dependency graph.
BRIDGE_COMMIT = "e5653078a35b84776cf6796e97036ee552f94c2d"
BRIDGE_SAMPLE = "samples/python/hosted-agents/bring-your-own/conversation_engine/basic/src/voice-live-bridge-basic-python"
BRIDGE_CHECKOUT = Path(__file__).with_name(".bridge") / "foundry-samples"
CE_PATH = "/voice_conversation_engine"
SESSION_HEADER = b"x-voicelive-engine-session-id"
logger = logging.getLogger(__name__)


def load_bridge_module(filename: str) -> ModuleType:
    """Use a reviewed upstream checkout, never download executable code at startup."""
    try:
        commit = subprocess.run(
            ["git", "-C", str(BRIDGE_CHECKOUT), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        if commit != BRIDGE_COMMIT:
            raise ValueError("The Bridge checkout does not match BRIDGE_COMMIT.")
        subprocess.run(
            [
                "git",
                "-C",
                str(BRIDGE_CHECKOUT),
                "diff",
                "--exit-code",
                "HEAD",
                "--",
                BRIDGE_SAMPLE,
            ],
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError(
            "Prepare the clean pinned Bridge checkout as described in README.md."
        ) from error
    directory = BRIDGE_CHECKOUT / BRIDGE_SAMPLE
    # Upstream uses sibling imports; this is a dedicated server/probe process.
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))
    spec = importlib.util.spec_from_file_location(
        "external_ce_" + Path(filename).stem, directory / filename
    )
    if spec is None or spec.loader is None:
        raise ValueError("The pinned Bridge module is unavailable.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def auth_header(api_key: str, mode: str) -> tuple[bytes, bytes]:
    """Resolve exactly one external-service credential; never a Foundry token."""
    if (
        not api_key.strip()
        or len(api_key) > 4089
        or any(character < " " or character > "~" for character in api_key)
    ):
        raise ValueError(
            "EXTERNAL_CE_API_KEY must be nonempty printable ASCII, at most 4089 characters."
        )
    if mode == "api-key":
        return b"x-api-key", api_key.encode("ascii")
    if mode == "bearer":
        return b"authorization", ("Bearer " + api_key).encode("ascii")
    raise ValueError("EXTERNAL_CE_AUTH_MODE must be api-key or bearer.")


class ExternalEndpointIngress:
    """Expose only readiness and authenticated CE; preserve the upstream lifecycle."""

    def __init__(self, app: Any, *, api_key: str, mode: str = "api-key") -> None:
        self.app = app
        self.header, self.credential = auth_header(api_key, mode)

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http":
            ready = scope.get("path") == "/readiness" and scope.get("method") == "GET"
            if ready:
                await self.app(scope, receive, send)
            else:
                await send(
                    {"type": "http.response.start", "status": 404, "headers": []}
                )
                await send({"type": "http.response.body", "body": b"not found"})
            return
        if scope["type"] != "websocket":
            return
        if scope.get("path") != CE_PATH:
            await self._reject(scope, receive, send, 404)
            return
        headers = [(name.lower(), value) for name, value in scope.get("headers", [])]
        credentials = [
            (name, value)
            for name, value in headers
            if name in {b"x-api-key", b"authorization"}
        ]
        valid = len(credentials) == 1 and credentials[0][0] == self.header
        if valid:
            value = credentials[0][1]
            if self.header == b"authorization" and value[:7].lower() == b"bearer ":
                value = b"Bearer " + value[7:]
            valid = hmac.compare_digest(value, self.credential)
        if not valid:
            # Do not log request headers, URLs, credentials or transcript content.
            logger.info("Rejected an unauthenticated external CE upgrade.")
            await self._reject(scope, receive, send, 401)
            return
        identities = [value for name, value in headers if name == SESSION_HEADER]
        if len(identities) != 1 or not re.fullmatch(
            rb"[A-Za-z0-9._-]{1,128}", identities[0]
        ):
            await self._reject(scope, receive, send, 400)
            return
        # The call ID is correlation, not authentication. Stateless story output can
        # start a fresh attachment safely; upstream isolates tasks per connection.
        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(scope: dict, receive: Any, send: Any, status: int) -> None:
        await receive()  # Consume websocket.connect, without accepting the upgrade.
        if "websocket.http.response" in scope.get("extensions", {}):
            await send(
                {
                    "type": "websocket.http.response.start",
                    "status": status,
                    "headers": [],
                }
            )
            await send(
                {"type": "websocket.http.response.body", "body": b"CE upgrade rejected"}
            )
        else:
            await send({"type": "websocket.close", "code": 1008})


def create_app(api_key: str, *, mode: str = "api-key", **host_options: Any) -> Any:
    """Keep Bridge callbacks, scheduling, correlation, cancellation and cleanup upstream."""
    auth_header(api_key, mode)  # Fail closed before loading the protocol runtime.
    runtime = load_bridge_module("voice_runtime.py")
    app = runtime.create_app(**host_options)
    app.add_middleware(ExternalEndpointIngress, api_key=api_key, mode=mode)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Use 0.0.0.0 only behind your trusted TLS ingress.",
    )
    parser.add_argument("--port", type=int, default=8088)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    app = create_app(
        os.getenv("EXTERNAL_CE_API_KEY", ""),
        mode=os.getenv("EXTERNAL_CE_AUTH_MODE", "api-key"),
    )
    app.run(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
