"""Probe external CE authentication and real Bridge frames, without Foundry or audio."""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit

import websockets
from server import CE_PATH, auth_header, load_bridge_module
from websockets.exceptions import InvalidStatus


class DirectConnect(websockets.connect):
    """Never forward a credential across an upgrade redirect."""

    def process_redirect(self, exc: Exception) -> Exception:
        return exc


def validate_uri(uri: str, *, allow_insecure_loopback: bool = False) -> None:
    target = urlsplit(uri)
    local_ws = False
    if allow_insecure_loopback and target.scheme == "ws":
        try:
            local_ws = ipaddress.ip_address(target.hostname or "").is_loopback
        except ValueError:
            pass
    if (
        target.scheme != "wss"
        and not local_ws
        or not target.hostname
        or target.port == 0
        or target.username is not None
        or target.password is not None
        or target.fragment
        or any(character.isspace() for character in uri)
        or target.path != CE_PATH
    ):
        raise ValueError(
            "Use WSS at /voice_conversation_engine; only explicit loopback tests may use WS."
        )


def frame(kind: str, **fields: object) -> str:
    return json.dumps(
        {
            "type": kind,
            "id": "m_" + uuid.uuid4().hex,
            "ts": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            **fields,
        }
    )


async def require_rejection(uri: str, headers: dict[str, str]) -> None:
    try:
        async with DirectConnect(
            uri,
            additional_headers=headers,
            proxy=None,
            open_timeout=10,
            close_timeout=5,
        ):
            raise RuntimeError("The endpoint accepted a missing/invalid credential.")
    except InvalidStatus as error:
        if error.response.status_code not in (401, 403):
            raise RuntimeError(
                "The endpoint did not reject the credential as an authentication failure."
            ) from None


async def run(uri: str, api_key: str, *, mode: str = "api-key") -> None:
    name, value = auth_header(api_key, mode)
    validator_module = load_bridge_module("scripts/smoke_test.py")
    call_id = uuid.uuid4().hex
    identity = {"X-VoiceLive-Engine-Session-Id": call_id}
    await require_rejection(uri, identity)
    await require_rejection(uri, {**identity, name.decode(): value.decode() + "-wrong"})
    headers = {**identity, name.decode(): value.decode()}
    async with DirectConnect(
        uri, additional_headers=headers, proxy=None, open_timeout=10, close_timeout=5
    ) as socket:
        async with asyncio.timeout(30):
            await socket.send(
                frame(
                    "session.start",
                    protocol_version="1.0",
                    reconnect=False,
                    response_timeouts={
                        "first_output_ms": 10_000,
                        "idle_ms": 10_000,
                        "max_duration_ms": 30_000,
                    },
                )
            )
            if json.loads(await socket.recv()).get("type") != "session.ready":
                raise RuntimeError("The CE did not become ready.")
            response_ids = set()
            for turn in range(2):
                item_id = f"in_probe_{turn}"
                await socket.send(
                    frame(
                        "user.message",
                        item_id=item_id,
                        content=[{"type": "input_text", "text": "Hello"}],
                    )
                )
                validator = validator_module.ResponseValidator()
                while True:
                    event = json.loads(await socket.recv())
                    if event.get("type") == "response.created" and event.get(
                        "in_reply_to"
                    ) != [item_id]:
                        raise RuntimeError("Input/response correlation mismatch.")
                    if validator.consume(event):
                        break
                if (
                    validator.completed_text != validator_module.EXPECTED_STORY
                    or validator.streamed_text != validator.completed_text
                    or validator.frames.count("response.output_text.delta") != 30
                    or validator.response_id in response_ids
                ):
                    raise RuntimeError(
                        "Expected a distinct correlated thirty-word story response."
                    )
                response_ids.add(validator.response_id)
            await socket.send(frame("session.end", reason="validation_complete"))
    print(
        "PASS: missing/wrong keys rejected; Bridge ready, two correlated streamed turns, session end."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uri", default="ws://127.0.0.1:8088" + CE_PATH)
    parser.add_argument(
        "--allow-insecure-loopback",
        action="store_true",
        help="Test WS only on a literal loopback IP.",
    )
    args = parser.parse_args()
    validate_uri(args.uri, allow_insecure_loopback=args.allow_insecure_loopback)
    asyncio.run(
        run(
            args.uri,
            os.getenv("EXTERNAL_CE_API_KEY", ""),
            mode=os.getenv("EXTERNAL_CE_AUTH_MODE", "api-key"),
        )
    )


if __name__ == "__main__":
    main()
