"""Microphone client for this sample's saved external-endpoint Voice Agent."""

from __future__ import annotations

import argparse
import asyncio
import base64
import os
import sys
import threading
import uuid
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import aiohttp
from azure.ai.projects.aio import AIProjectClient
from azure.ai.projects.aio.operations import AsyncRealtimeConnection, ServerEvent
from azure.core.exceptions import AzureError
from azure.identity.aio import DefaultAzureCredential
from dotenv import load_dotenv
from sample import project_endpoint

SAMPLE_RATE = 24_000
FRAMES_PER_BUFFER = 480  # 20 ms of PCM16 mono audio.


class AudioDevices:
    """Keep blocking device work on PortAudio's threads, not the SDK receive loop."""

    def __init__(self, module: Any) -> None:
        self.module = module
        self.loop = asyncio.get_running_loop()
        self.microphone: asyncio.Queue[bytes] = asyncio.Queue(maxsize=20)
        self.playback = bytearray()
        self.lock = threading.Lock()
        self.closed = False
        self.resources = ExitStack()
        self.device = module.PyAudio()
        self.resources.callback(self.device.terminate)

    def start(self) -> None:
        for direction, callback in (
            ("output", self._play),
            ("input", self._capture),
        ):
            stream = self.device.open(
                format=self.module.paInt16,
                channels=1,
                rate=SAMPLE_RATE,
                frames_per_buffer=FRAMES_PER_BUFFER,
                stream_callback=callback,
                start=False,
                **{direction: True},
            )
            self.resources.callback(stream.close)
            self.resources.callback(stream.stop_stream)
            stream.start_stream()

    def _capture(self, data: bytes, *_: Any) -> tuple[None, int]:
        if not self.closed:
            self.loop.call_soon_threadsafe(self._enqueue_input, bytes(data))
        return None, self.module.paContinue

    def _enqueue_input(self, data: bytes) -> None:
        if self.closed:
            return
        # Retain recent microphone audio if the sender temporarily falls behind.
        if self.microphone.full():
            self.microphone.get_nowait()
        self.microphone.put_nowait(data)

    def _play(self, _data: Any, frames: int, *_: Any) -> tuple[bytes, int]:
        size = frames * 2
        with self.lock:
            data = bytes(self.playback[:size])
            del self.playback[:size]
        return data.ljust(size, b"\0"), self.module.paContinue

    def enqueue_output(self, data: bytes) -> None:
        with self.lock:
            self.playback.extend(data)

    def interrupt(self) -> None:
        with self.lock:
            self.playback.clear()

    def close(self) -> None:
        self.closed = True
        self.interrupt()
        self.resources.close()


class EventHandler:
    def __init__(self, audio: AudioDevices) -> None:
        self.audio = audio
        self.response_id: str | None = None
        self.interrupted_responses: set[str] = set()

    def handle(self, event: ServerEvent) -> str:
        payload = event if isinstance(event, dict) else event.as_dict()
        kind = str(payload.get("type", ""))
        if kind == "response.created":
            self.response_id = payload["response"]["id"]
        elif kind in {"response.audio.delta", "response.output_audio.delta"}:
            response_id = payload.get("response_id")
            if response_id in self.interrupted_responses:
                return kind
            self.response_id = response_id
            # SDK audio models expose decoded PCM bytes; raw events use base64.
            data = getattr(event, "delta", payload.get("delta", b""))
            self.audio.enqueue_output(
                base64.b64decode(data, validate=True) if isinstance(data, str) else data
            )
        elif kind == "input_audio_buffer.speech_started":
            if self.response_id:
                self.interrupted_responses.add(self.response_id)
            self.audio.interrupt()
            print("Listening...")
        elif kind == "conversation.item.input_audio_transcription.completed":
            print(f"You: {payload.get('transcript', '')}")
        elif kind in {
            "response.audio_transcript.done",
            "response.output_audio_transcript.done",
        }:
            print(f"Agent: {payload.get('transcript', '')}")
        elif kind == "error":
            error = payload.get("error") or {}
            raise RuntimeError(
                f"Voice endpoint error ({error.get('code', 'unknown')}): "
                f"{error.get('message', 'Request failed.')}"
            )
        return kind


async def wait_until_ready(
    connection: AsyncRealtimeConnection, handler: EventHandler
) -> None:
    ready: set[str] = set()
    while ready != {"session.created", "session.updated"}:
        kind = handler.handle(await connection.recv())
        if kind in {"session.created", "session.updated"}:
            ready.add(kind)


async def send_microphone(
    connection: AsyncRealtimeConnection, audio: AudioDevices
) -> None:
    while True:
        await connection.input_audio_buffer.append(audio=await audio.microphone.get())


async def receive_events(
    connection: AsyncRealtimeConnection, handler: EventHandler
) -> None:
    async for event in connection:
        handler.handle(event)


async def stream_audio(
    connection: AsyncRealtimeConnection, audio: AudioDevices, handler: EventHandler
) -> None:
    tasks = [
        asyncio.create_task(send_microphone(connection, audio)),
        asyncio.create_task(receive_events(connection, handler)),
    ]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run_client(endpoint: str, agent_name: str) -> None:
    endpoint = project_endpoint(endpoint)
    try:
        import pyaudio
    except ImportError as error:
        raise RuntimeError(
            "Install PortAudio and this sample's requirements-client.txt; "
            "see the microphone setup in README.md."
        ) from error

    async with (
        DefaultAzureCredential() as credential,
        AIProjectClient(
            endpoint=endpoint, credential=credential, allow_preview=True
        ) as project,
        project.voice_agents.realtime.connect(
            agent_name=agent_name, agent_session_id=uuid.uuid4().hex
        ) as connection,
    ):
        audio = AudioDevices(pyaudio)
        try:
            handler = EventHandler(audio)
            # Use the saved Agent's speech/VAD settings. Do not send session.update,
            # commit input manually, or send external-service credentials here.
            try:
                await asyncio.wait_for(
                    wait_until_ready(connection, handler), timeout=60
                )
            except asyncio.TimeoutError as error:  # noqa: UP041 - Separate type on Python 3.10.
                raise RuntimeError(
                    "The Voice Agent did not become ready within 60 seconds. "
                    "Check the project's external-endpoint support and Connection."
                ) from error
            audio.start()
            print(f"Connected to {agent_name}. Speak first; Ctrl+C disconnects.")
            await stream_audio(connection, audio, handler)
        finally:
            audio.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-name", required=True)
    parser.add_argument(
        "--project-endpoint", help="Overrides AZURE_VOICE_AGENTS_ENDPOINT."
    )
    args = parser.parse_args(argv)
    load_dotenv(Path(__file__).with_name(".env"))
    endpoint = args.project_endpoint or os.getenv("AZURE_VOICE_AGENTS_ENDPOINT", "")
    asyncio.run(run_client(endpoint, args.agent_name))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nDisconnected.")
    except (
        AzureError,
        ValueError,
        RuntimeError,
        OSError,
        aiohttp.ClientError,
    ) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
