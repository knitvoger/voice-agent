"""Stateless Hosted HTTP echo: no model, history, tools, or customer data storage."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator

from azure.ai.agentserver.invocations import InvocationAgentServerHost
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

logger = logging.getLogger(__name__)
app = InvocationAgentServerHost()


def input_text(body: bytes) -> str:
    """Normalize the Voice Live transcription body without retaining call state."""
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        payload = body.decode("utf-8", errors="strict")
    if isinstance(payload, dict):
        payload = payload.get("input", payload.get("message"))
    if not isinstance(payload, str) or not payload.strip():
        raise ValueError("Expected nonempty text input")
    return payload


async def echo_events(text: str) -> AsyncIterator[str]:
    """Emit one independent invocation's normal text and terminal SSE lifecycle."""
    for event in (
        {"type": "output_audio_transcription.delta", "delta": "Echo: " + text},
        {"type": "output_audio_transcription.done", "text": "Echo: " + text},
        {"type": "done"},
    ):
        yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
        await asyncio.sleep(0)


@app.invoke_handler
async def handle_invocation(request: Request) -> Response:
    """Echo this request only; the SDK owns session authentication and HTTP lifecycle."""
    try:
        text = input_text(await request.body())
    except (ValueError, UnicodeDecodeError):
        return JSONResponse({"error": "Expected nonempty text input"}, status_code=400)
    logger.info("Echo invocation accepted; input_characters=%d", len(text))
    return StreamingResponse(
        echo_events(text),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run()
