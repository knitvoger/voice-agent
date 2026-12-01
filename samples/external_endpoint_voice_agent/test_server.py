"""Auth and real Bridge integration checks; run with the pinned server environment."""

import copy
from unittest.mock import AsyncMock, patch

import pytest
import server
from server_smoke import DirectConnect, validate_uri
from starlette.testclient import TestClient, WebSocketDenialResponse

KEY = "offline-test-key-not-a-real-credential"
IDENTITY = (server.SESSION_HEADER, b"0123456789abcdef0123456789abcdef")
HEADERS = {"x-api-key": KEY, IDENTITY[0].decode(): IDENTITY[1].decode()}


@pytest.mark.parametrize(
    "mode,header,value",
    [
        ("api-key", b"x-api-key", KEY.encode()),
        ("bearer", b"authorization", ("bEaReR " + KEY).encode()),
    ],
)
@pytest.mark.asyncio
async def test_ingress_accepts_exact_credential_and_preserves_call_identity(
    mode, header, value
):
    downstream = AsyncMock()
    app = server.ExternalEndpointIngress(downstream, api_key=KEY, mode=mode)
    scope = {
        "type": "websocket",
        "path": server.CE_PATH,
        "headers": [(header, value), IDENTITY],
    }
    expected = copy.deepcopy(scope)
    receive, send = AsyncMock(), AsyncMock()
    await app(scope, receive, send)
    downstream.assert_awaited_once_with(expected, receive, send)
    receive.assert_not_awaited()


@pytest.mark.parametrize(
    "headers,status",
    [
        ([IDENTITY], 401),
        ([(b"x-api-key", b"wrong"), IDENTITY], 401),
        ([(b"authorization", ("Bearer " + KEY).encode()), IDENTITY], 401),
        ([(b"x-api-key", KEY.encode()), (b"X-API-KEY", KEY.encode()), IDENTITY], 401),
        (
            [
                (b"x-api-key", KEY.encode()),
                (b"authorization", b"Bearer other"),
                IDENTITY,
            ],
            401,
        ),
        ([(b"x-api-key", KEY.encode())], 400),
        ([(b"x-api-key", KEY.encode()), IDENTITY, IDENTITY], 400),
        (
            [(b"x-api-key", KEY.encode()), (server.SESSION_HEADER, b"bad\r\nidentity")],
            400,
        ),
    ],
)
@pytest.mark.asyncio
async def test_ingress_rejects_before_protocol_admission(headers, status):
    downstream = AsyncMock()
    app = server.ExternalEndpointIngress(downstream, api_key=KEY)
    scope = {
        "type": "websocket",
        "path": server.CE_PATH,
        "headers": headers,
        "extensions": {"websocket.http.response": {}},
    }
    receive, send = AsyncMock(), AsyncMock()
    await app(scope, receive, send)
    downstream.assert_not_awaited()
    assert send.await_args_list[0].args[0]["status"] == status


@pytest.mark.asyncio
async def test_rejection_without_denial_extension_still_does_not_accept():
    app = server.ExternalEndpointIngress(AsyncMock(), api_key=KEY)
    send = AsyncMock()
    await app(
        {"type": "websocket", "path": server.CE_PATH, "headers": []}, AsyncMock(), send
    )
    send.assert_awaited_once_with({"type": "websocket.close", "code": 1008})


@pytest.mark.parametrize(
    "key,mode",
    [
        ("", "api-key"),
        ("\nkey", "api-key"),
        ("密钥", "api-key"),
        ("x" * 4090, "api-key"),
        (KEY, "anonymous"),
    ],
)
def test_invalid_configuration_fails_before_loading_runtime(key, mode):
    with patch.object(server, "load_bridge_module") as load, pytest.raises(ValueError):
        server.create_app(key, mode=mode)
    load.assert_not_called()


def test_loader_refuses_wrong_revision():
    with (
        patch.object(server.subprocess, "run") as run,
        pytest.raises(ValueError, match="BRIDGE_COMMIT"),
    ):
        run.return_value.stdout = "unreviewed-main"
        server.load_bridge_module("voice_runtime.py")


@pytest.mark.parametrize(
    "uri",
    [
        "ws://example.com/voice_conversation_engine",
        "ws://localhost/voice_conversation_engine",
        "ws://10.0.0.1/voice_conversation_engine",
        "wss://user:key@example.com/voice_conversation_engine",
        "wss://example.com/other",
        "wss://example.com/voice_conversation_engine#fragment",
    ],
)
def test_probe_rejects_unsafe_urls_even_with_loopback_flag(uri):
    with pytest.raises(ValueError):
        validate_uri(uri, allow_insecure_loopback=True)


def test_probe_allows_verified_wss_and_explicit_literal_loopback_only():
    validate_uri("wss://example.com/voice_conversation_engine?api-version=1")
    validate_uri(
        "ws://127.0.0.1:8088/voice_conversation_engine", allow_insecure_loopback=True
    )
    with pytest.raises(ValueError):
        validate_uri("ws://127.0.0.1:8088/voice_conversation_engine")
    error = RuntimeError("redirect")
    assert DirectConnect.process_redirect(None, error) is error


def bridge_helpers():
    # Reuse the pinned sample's existing protocol assertions and controlled
    # streaming fixture. This test-only producer block is not deployment setup.
    return server.load_bridge_module("tests/test_voice_runtime.py")


@pytest.mark.parametrize(
    "mode,headers",
    [
        ("api-key", HEADERS),
        (
            "bearer",
            {
                "authorization": "Bearer " + KEY,
                IDENTITY[0].decode(): IDENTITY[1].decode(),
            },
        ),
    ],
)
def test_real_sdk_readiness_two_turns_and_authentication(mode, headers):
    helpers = bridge_helpers()
    with TestClient(
        server.create_app(KEY, mode=mode, configure_observability=None)
    ) as client:
        assert client.get("/readiness").status_code == 200
        assert client.post("/invocations").status_code == 404
        with (
            pytest.raises(WebSocketDenialResponse) as denied,
            client.websocket_connect(server.CE_PATH),
        ):
            pytest.fail("Unauthenticated upgrade accepted")
        assert denied.value.status_code == 401
        with (
            pytest.raises(WebSocketDenialResponse) as legacy,
            client.websocket_connect("/invocations_ws", headers=headers),
        ):
            pytest.fail("Legacy endpoint exposed")
        assert legacy.value.status_code == 404
        with client.websocket_connect(server.CE_PATH, headers=headers) as ws:
            assert helpers.start(ws)["type"] == "session.ready"
            previous = None
            for item_id in ("in_first", "in_second"):
                helpers.send_user(ws, item_id, "hello")
                events = helpers.receive_until(ws, "response.done")
                helpers.assert_story_response(events)
                assert events[0]["in_reply_to"] == [item_id]
                assert events[0]["response_id"] != previous
                previous = events[0]["response_id"]
            ws.send_json(helpers.frame("session.end", reason="validation_complete"))


@pytest.mark.parametrize(
    "kind", ["user.barge_in", "response.cancelled", "response.timeout"]
)
def test_authenticated_control_events_cancel_active_work_and_allow_next_turn(kind):
    helpers = bridge_helpers()
    app = server.create_app(KEY, configure_observability=None)
    blocked = helpers.BlockingScript(first_chunk="A streamed reply.")
    helpers.block_next_output(app, blocked)
    with (
        TestClient(app) as client,
        client.websocket_connect(server.CE_PATH, headers=HEADERS) as ws,
    ):
        helpers.start(ws)
        helpers.send_user(ws, "in_cancel", "hello")
        response_id = helpers.receive_type(ws, "response.created")["response_id"]
        helpers.receive_type(ws, "response.output_text.delta")
        fields = {"response_id": response_id}
        fields.update(
            {"stage": "idle"} if kind == "response.timeout" else {"heard_text": "A"}
        )
        ws.send_json(helpers.frame(kind, **fields))
        assert blocked.cancelled.wait(2)
        helpers.send_user(ws, "in_next", "hello")
        events = helpers.receive_until(ws, "response.done")
        assert not any(event.get("response_id") == response_id for event in events)
        helpers.assert_story_response(events)
        assert events[0]["in_reply_to"] == ["in_next"]


def test_stateless_reconnect_and_independent_connections():
    helpers = bridge_helpers()
    with TestClient(server.create_app(KEY, configure_observability=None)) as client:
        for reconnect in (False, True):
            with (
                client.websocket_connect(server.CE_PATH, headers=HEADERS) as first,
                client.websocket_connect(server.CE_PATH, headers=HEADERS) as second,
            ):
                first.send_json(
                    helpers.frame(
                        "session.start",
                        protocol_version="1.0",
                        reconnect=reconnect,
                        response_timeouts={
                            "first_output_ms": 30_000,
                            "idle_ms": 30_000,
                            "max_duration_ms": 120_000,
                        },
                    )
                )
                assert first.receive_json()["type"] == "session.ready"
                helpers.start(second)
                helpers.send_user(first, "in_a", "one")
                helpers.send_user(second, "in_b", "two")
                a = helpers.receive_until(first, "response.done")
                b = helpers.receive_until(second, "response.done")
                helpers.assert_story_response(a)
                helpers.assert_story_response(b)
                assert a[0]["in_reply_to"] == ["in_a"]
                assert b[0]["in_reply_to"] == ["in_b"]
                assert a[0]["response_id"] != b[0]["response_id"]
