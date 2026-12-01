"""External endpoint microphone client contracts without audio hardware or Azure calls."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from azure.ai.projects import models

SAMPLE_DIR = (
    Path(__file__).resolve().parents[1] / "samples/external_endpoint_voice_agent"
)
SPEC = importlib.util.spec_from_file_location(
    "external_ce_voice_client", SAMPLE_DIR / "voice_client.py"
)
client = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(SAMPLE_DIR), *sys.path]):
    SPEC.loader.exec_module(client)

ENDPOINT = "https://sample.services.ai.azure.com/api/projects/sample"
NAME = "voice-external-0123456789abcdef"


class AudioDevicesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.module = MagicMock(paInt16=8, paContinue=0)
        self.device = self.module.PyAudio.return_value
        self.output, self.input = MagicMock(), MagicMock()
        self.device.open.side_effect = [self.output, self.input]
        self.audio = client.AudioDevices(self.module)
        self.addCleanup(self.audio.close)

    async def test_opens_pcm16_mono_24khz_devices_and_releases_both(self):
        self.audio.start()
        calls = self.device.open.call_args_list
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertEqual(call.kwargs["format"], self.module.paInt16)
            self.assertEqual(call.kwargs["rate"], 24_000)
            self.assertEqual(call.kwargs["channels"], 1)
            self.assertEqual(call.kwargs["frames_per_buffer"], 480)
            self.assertFalse(call.kwargs["start"])
        self.assertTrue(calls[0].kwargs["output"])
        self.assertTrue(calls[1].kwargs["input"])
        self.audio.close()
        for stream in (self.input, self.output):
            stream.start_stream.assert_called_once()
            stream.stop_stream.assert_called_once()
            stream.close.assert_called_once()
        self.device.terminate.assert_called_once()

    async def test_partial_device_start_failure_releases_open_stream(self):
        self.device.open.side_effect = [self.output, OSError("No microphone")]
        with self.assertRaises(OSError):
            self.audio.start()
        self.audio.close()
        self.output.stop_stream.assert_called_once()
        self.output.close.assert_called_once()
        self.device.terminate.assert_called_once()

    async def test_cleanup_continues_if_one_stream_fails_to_stop(self):
        self.audio.start()
        self.input.stop_stream.side_effect = OSError("device disconnected")
        with self.assertRaises(OSError):
            self.audio.close()
        self.input.close.assert_called_once()
        self.output.stop_stream.assert_called_once()
        self.output.close.assert_called_once()
        self.device.terminate.assert_called_once()

    async def test_playback_retains_partial_chunks_but_interrupt_clears_all(self):
        self.audio.enqueue_output(b"abcdefgh")
        data, status = self.audio._play(None, 2)
        self.assertEqual(data, b"abcd")
        self.assertEqual(status, self.module.paContinue)
        self.audio.interrupt()
        self.assertEqual(self.audio._play(None, 3)[0], b"\0" * 6)
        self.audio.enqueue_output(b"xy")
        self.assertEqual(self.audio._play(None, 2)[0], b"xy\0\0")

    async def test_capture_is_scheduled_and_bounded_and_stops_after_close(self):
        self.audio._capture(b"pcm")
        await asyncio.sleep(0)
        self.assertEqual(await self.audio.microphone.get(), b"pcm")
        for value in range(25):
            self.audio._enqueue_input(bytes([value]))
        self.assertEqual(self.audio.microphone.qsize(), 20)
        self.assertEqual(await self.audio.microphone.get(), b"\x05")
        self.audio.close()
        size = self.audio.microphone.qsize()
        self.audio._capture(b"late")
        self.audio._enqueue_input(b"already scheduled")
        await asyncio.sleep(0)
        self.assertEqual(self.audio.microphone.qsize(), size)


class EventHandlerTests(unittest.TestCase):
    def setUp(self):
        self.audio = MagicMock()
        self.handler = client.EventHandler(self.audio)

    def test_sdk_decoded_audio_is_not_decoded_twice(self):
        event = models.RealtimeServerEventResponseAudioDelta(
            response_id="response-1",
            item_id="item-1",
            output_index=0,
            content_index=0,
            delta=b"\x00\x01\xff\xfe",
        )
        self.handler.handle(event)
        self.audio.enqueue_output.assert_called_once_with(b"\x00\x01\xff\xfe")

    def test_raw_audio_event_accepts_both_realtime_event_spellings(self):
        for kind in ("response.audio.delta", "response.output_audio.delta"):
            with self.subTest(kind=kind):
                self.audio.reset_mock()
                self.handler.handle(
                    {"type": kind, "delta": base64.b64encode(b"pcm").decode()}
                )
                self.audio.enqueue_output.assert_called_once_with(b"pcm")

    def test_barge_in_flushes_playback_and_discards_late_interrupted_audio(self):
        self.handler.handle({"type": "response.created", "response": {"id": "old"}})
        with redirect_stdout(io.StringIO()):
            self.handler.handle({"type": "input_audio_buffer.speech_started"})
        self.audio.interrupt.assert_called_once()
        self.handler.handle(
            {
                "type": "response.output_audio.delta",
                "response_id": "old",
                "delta": "YQ==",
            }
        )
        self.audio.enqueue_output.assert_not_called()
        self.handler.handle({"type": "response.created", "response": {"id": "new"}})
        self.handler.handle(
            {
                "type": "response.output_audio.delta",
                "response_id": "new",
                "delta": "Yg==",
            }
        )
        self.audio.enqueue_output.assert_called_once_with(b"b")
        # A second interruption must not allow a late packet from the first
        # interrupted response to return to the speaker.
        self.audio.reset_mock()
        with redirect_stdout(io.StringIO()):
            self.handler.handle({"type": "input_audio_buffer.speech_started"})
        for response_id in ("old", "new"):
            self.handler.handle(
                {
                    "type": "response.output_audio.delta",
                    "response_id": response_id,
                    "delta": "YQ==",
                }
            )
        self.audio.enqueue_output.assert_not_called()

    def test_displays_recognition_and_agent_transcripts(self):
        output = io.StringIO()
        with redirect_stdout(output):
            for kind, text in (
                ("conversation.item.input_audio_transcription.completed", "Hello"),
                ("response.output_audio_transcript.done", "A story"),
            ):
                self.handler.handle({"type": kind, "transcript": text})
        self.assertEqual(output.getvalue(), "You: Hello\nAgent: A story\n")

    def test_endpoint_error_is_not_swallowed(self):
        with self.assertRaisesRegex(RuntimeError, r"denied.*Not authorized"):
            self.handler.handle(
                {
                    "type": "error",
                    "error": {"code": "denied", "message": "Not authorized"},
                }
            )


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_readiness_waits_for_both_events_and_surfaces_errors(self):
        connection = SimpleNamespace(
            recv=AsyncMock(
                side_effect=[
                    {"type": "session.created"},
                    {"type": "session.created"},
                    {"type": "session.updated"},
                ]
            )
        )
        handler = client.EventHandler(MagicMock())
        await client.wait_until_ready(connection, handler)
        self.assertEqual(connection.recv.await_count, 3)
        connection.recv.side_effect = [
            {"type": "error", "error": {"message": "denied"}}
        ]
        with self.assertRaisesRegex(RuntimeError, "denied"):
            await client.wait_until_ready(connection, handler)

    async def test_stream_uploads_pcm_and_cancels_sender_when_receive_loop_ends(self):
        sent = asyncio.Event()

        async def append(*, audio):
            self.assertEqual(audio, b"microphone pcm")
            sent.set()

        async def events():
            await sent.wait()
            yield {"type": "response.output_audio.delta", "delta": "YQ=="}

        class Connection:
            input_audio_buffer = SimpleNamespace(append=AsyncMock(side_effect=append))

            def __aiter__(self):
                return events()

        audio = MagicMock(microphone=asyncio.Queue())
        audio.microphone.put_nowait(b"microphone pcm")
        before = asyncio.all_tasks()
        await asyncio.wait_for(
            client.stream_audio(Connection(), audio, client.EventHandler(audio)), 1
        )
        audio.enqueue_output.assert_called_once_with(b"a")
        self.assertEqual(asyncio.all_tasks(), before)

    async def test_stream_failure_or_cancellation_always_drains_other_task(self):
        for error in (RuntimeError("receive failed"), asyncio.CancelledError()):
            with self.subTest(error=type(error).__name__):
                started = asyncio.Event()
                stopped = asyncio.Event()

                async def sender(*args, started=started, stopped=stopped):
                    started.set()
                    try:
                        await asyncio.Future()
                    finally:
                        stopped.set()

                async def receiver(*args, started=started, error=error):
                    await started.wait()
                    raise error

                with (
                    patch.object(client, "send_microphone", sender),
                    patch.object(client, "receive_events", receiver),
                    self.assertRaises(type(error)),
                ):
                    await client.stream_audio(MagicMock(), MagicMock(), MagicMock())
                self.assertTrue(stopped.is_set())

    async def test_run_uses_saved_agent_and_closes_audio_on_disconnect_or_setup_error(
        self,
    ):
        # asyncio.TimeoutError is a separate exception class on Python 3.10.
        timeout = asyncio.TimeoutError("not ready")  # noqa: UP041
        for setup_error in (None, timeout):
            with self.subTest(setup_error=setup_error):
                credential = MagicMock()
                project = MagicMock()
                connection = MagicMock()
                project.voice_agents.realtime.connect.return_value.__aenter__.return_value = connection
                credential_factory, project_factory = MagicMock(), MagicMock()
                credential_factory.return_value.__aenter__.return_value = credential
                project_factory.return_value.__aenter__.return_value = project
                devices = MagicMock()
                with (
                    patch.dict(sys.modules, {"pyaudio": MagicMock()}),
                    patch.object(client, "DefaultAzureCredential", credential_factory),
                    patch.object(client, "AIProjectClient", project_factory),
                    patch.object(client, "AudioDevices", return_value=devices),
                    patch.object(
                        client, "wait_until_ready", AsyncMock(side_effect=setup_error)
                    ),
                    patch.object(client, "stream_audio", AsyncMock()) as stream,
                    redirect_stdout(io.StringIO()),
                ):
                    if setup_error:
                        with self.assertRaisesRegex(RuntimeError, "within 60 seconds"):
                            await client.run_client(ENDPOINT, NAME)
                        devices.start.assert_not_called()
                        stream.assert_not_awaited()
                    else:
                        await client.run_client(ENDPOINT, NAME)
                        devices.start.assert_called_once()
                        stream.assert_awaited_once()
                devices.close.assert_called_once()
                project_factory.assert_called_once_with(
                    endpoint=ENDPOINT, credential=credential, allow_preview=True
                )
                kwargs = project.voice_agents.realtime.connect.call_args.kwargs
                self.assertEqual(kwargs["agent_name"], NAME)
                self.assertRegex(kwargs["agent_session_id"], r"^[0-9a-f]{32}$")
                connection.session.update.assert_not_called()
                connection.input_audio_buffer.commit.assert_not_called()
                project.voice_agents.realtime.connect.return_value.__aexit__.assert_awaited_once()

    async def test_invalid_endpoint_is_rejected_before_credentials_or_audio(self):
        with (
            patch.object(client, "DefaultAzureCredential") as credential,
            self.assertRaises(ValueError),
        ):
            await client.run_client("http://localhost/api/projects/project", NAME)
        credential.assert_not_called()


class CommandTests(unittest.TestCase):
    def test_cli_and_env_file_use_this_samples_endpoint_setting(self):
        for explicit in (None, ENDPOINT + "-override"):
            with (
                patch.dict(
                    os.environ, {"AZURE_VOICE_AGENTS_ENDPOINT": ENDPOINT}, clear=True
                ),
                patch.object(client, "load_dotenv") as load,
                patch.object(client, "run_client", AsyncMock()) as run,
            ):
                args = ["--agent-name", NAME]
                if explicit:
                    args += ["--project-endpoint", explicit]
                client.main(args)
            load.assert_called_once_with(SAMPLE_DIR / ".env")
            run.assert_awaited_once_with(explicit or ENDPOINT, NAME)

    def test_client_setup_has_no_reference_to_subagent_sample(self):
        for name in (
            "voice_client.py",
            "requirements-client.txt",
            "sample.py",
            "README.md",
        ):
            with self.subTest(file=name):
                self.assertNotIn("subagent/client", (SAMPLE_DIR / name).read_text())


if __name__ == "__main__":
    unittest.main()
