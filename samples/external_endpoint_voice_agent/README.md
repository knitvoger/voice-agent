# Voice Agent with an external conversation engine

Create a Foundry Voice Agent that uses a **customer-hosted conversation engine
(CE)** over WSS, without deploying a Foundry Hosted Agent. Use your existing CE
or start the authenticated Python reference server below.
Foundry resolves a project Connection; Voice Live connects directly to that
Connection's external target and supplies managed speech recognition, turn
detection, speech synthesis, and interruption handling. Your CE owns the model,
instructions, tools, business logic, and conversation state.

This sample includes an external CE authentication/launch wrapper around an
existing Bridge implementation, a protocol smoke client, and Python Voice Agent
creation/readback/cleanup. It reuses the repository's existing voice client.
It does **not** deploy cloud resources or provision TLS, Speech, networking or RBAC.

## Availability and prerequisites

This sample targets the stable **`v1` Realtime WebSocket** contract introduced by
[Vienna PR 2459874](https://dev.azure.com/msdata/Vienna/_git/vienna/pullrequest/2459874)
and [Voice Live PR 47754](https://dev.azure.com/speedme/TextToSpeech/_git/voice-agent-orchestrator/pullrequest/47754).
At the December 1, 2026 check, the Voice Live PR was completed and the Vienna PR
was still active. A merged PR is not evidence that your region has been deployed.
Use a project whose service deployment supports both sides. Receiver support
must be deployed before Vienna enables the external route. Successful agent
creation alone does not validate Connection use or backend connectivity.

You need:

- An Azure AI Foundry project endpoint:
  `https://<account>.services.ai.azure.com/api/projects/<project>`.
- Azure CLI (`az login`) or another `DefaultAzureCredential` identity with
  Voice Agent create/read/delete and invocation access. The caller opening a
  voice session must also have both
  `Microsoft.CognitiveServices/accounts/projects/connections/read` and
  `Microsoft.CognitiveServices/accounts/projects/connections/listsecrets/action`
  at the **project** scope. Creating a Connection separately requires
  `Microsoft.CognitiveServices/accounts/projects/connections/write`.
  Having agent access alone does not grant Connection use. Use an Entra identity
  for the call; a Foundry account API key is not the external-service credential.
- A CE implementing the existing **Bridge message protocol `1.0`**, reachable
  from Voice Live at a public `wss://` URL with a trusted, matching TLS
  certificate, and authenticated at upgrade with your external-service API key.
  A normal HTTP/Responses/chat-completions API, MCP endpoint, or arbitrary echo
  WebSocket is not a CE. Add a CE adapter in your own service when necessary.
- Azure Speech recognition/TTS availability and capacity in the target
  environment. No Voice Agent reasoning-model deployment is needed; any CE
  model/credentials remain the CE owner's responsibility.
- Python 3.10+ for Voice Agent management. The optional reference CE server
  requires **Python 3.13, Git and uv**, matching its pinned upstream lockfile.
  Microphone playback needs the [shared client's audio setup](../subagent/client/README.md#install).

The CE must authenticate **every** upgrade and implement `session.start` /
`session.ready` (or `session.rejected`), user turns, correlated streamed text,
response completion, interruption/cancellation including `heard_text`, timeout
terminals, and session cleanup. Do not block its receive loop on a model call.
Isolate state by authenticated integration and
`X-VoiceLive-Engine-Session-Id`, which is stable across reconnects within a call,
not an authorization token. Restore state safely or explicitly reject reconnect.
See the [CE protocol and lifecycle design](https://dev.azure.com/speedme/TextToSpeech/_git/voice-agent-orchestrator?path=/docs/external_conversation_engine_and_voice_live_bridge.md&version=GBmain).

Localhost, private/link-local/reserved addresses, Private Link/VNet-only targets,
untrusted certificates, redirects, and customer HTTP proxies are not supported.
Voice Live checks DNS answers and actual socket destinations on each connect
and reconnect. Public custom ports and fixed, non-secret query parameters are
supported, subject to the deployment's egress policy. Do not put credentials in
the URL or turn off TLS/destination protections to make a local test work.

## 0. Start an external Bridge server

Skip this section if you already have an authenticated public CE endpoint.
For a reproducible reference, [server.py](server.py) wraps the existing
[Basic Python Bridge sample](https://github.com/microsoft-foundry/foundry-samples/tree/main/samples/python/hosted-agents/bring-your-own/conversation_engine/basic).
It deliberately does not copy or reimplement its protocol state machine. For an
existing streaming business handler, also see [Adapter Mode](https://github.com/microsoft-foundry/foundry-samples/tree/main/samples/python/hosted-agents/bring-your-own/conversation_engine/adapter_mode).

### Prepare the pinned runtime once

From this sample directory, in Bash:

```bash
git clone --filter=blob:none --sparse https://github.com/microsoft-foundry/foundry-samples.git .bridge/foundry-samples
git -C .bridge/foundry-samples switch --detach e5653078a35b84776cf6796e97036ee552f94c2d
git -C .bridge/foundry-samples sparse-checkout set samples/python/hosted-agents/bring-your-own/conversation_engine/basic
CE_BRIDGE_DIR=".bridge/foundry-samples/samples/python/hosted-agents/bring-your-own/conversation_engine/basic/src/voice-live-bridge-basic-python"
uv sync --frozen --python 3.13 --project "$CE_BRIDGE_DIR"
```

Use a new `.bridge/foundry-samples` directory; do not replace an existing checkout
or discard its changes. These commands download public source and dependencies,
not cloud resources. `.bridge/` is Git-ignored. Runtime code is pinned to commit
`e5653078a35b84776cf6796e97036ee552f94c2d`; its `uv.lock` pins the full server/test
environment, including public Invocations `1.3.0b1` and Core `2.3.0b2`.
The wrapper refuses a different commit or tracked changes in that sample.
It never downloads executable code at startup. No private feed, local SDK wheel,
Foundry identity, model deployment or Hosted Agent registration is required.

The runtime produces a fixed thirty-word story for each text turn, not an LLM
answer. The upstream implementation retains readiness, streaming, response/input
correlation, interruption, cancellation, timeout, `heard_text` synchronization,
bounded response tasks, and shutdown/disconnect cleanup. Only the external
admission boundary is added here. The pinned sample's upstream tests and license
remain in its checkout. To customize business logic, maintain/review your own
runtime version rather than silently editing this pinned dependency.

### Start the authenticated local server

Choose a high-entropy service key using your secret manager. Enter it without
placing the value in shell history, then start the server:

```bash
read -rsp "External CE API key: " EXTERNAL_CE_API_KEY
export EXTERNAL_CE_API_KEY
export EXTERNAL_CE_AUTH_MODE="api-key"
uv run --frozen --project "$CE_BRIDGE_DIR" python server.py --host 127.0.0.1 --port 8088
```

The default mode requires exactly one `x-api-key` header. For the Connection's
`Authorization: Bearer <key>` form, use `EXTERNAL_CE_AUTH_MODE=bearer` instead;
`EXTERNAL_CE_API_KEY` still contains only the opaque key, without `Bearer `.
The server validates credentials before accepting the WebSocket, rejects missing,
wrong, duplicate or conflicting credentials, and requires one
`X-VoiceLive-Engine-Session-Id` header. That ID provides correlation, not authority.
Only `/voice_conversation_engine` and unauthenticated `GET /readiness` are exposed;
`/invocations_ws`, HTTP invocation and other SDK routes are not public.
The key is never read from a query parameter or client text.

The reference story server is stateless: each physical attachment has isolated
protocol tasks and no business history to restore. A reconnect may start another
attachment with the same logical call ID, but does not resume a partial story or
replay output. A stateful replacement must restore its committed state or
explicitly reject reconnect; this wrapper adds no durable store or replay.

### Check the real local protocol

In a second terminal, set `CE_BRIDGE_DIR` as above and enter/export the same key
and authentication mode. Then run:

```bash
uv run --frozen --project "$CE_BRIDGE_DIR" python server_smoke.py \
  --uri ws://127.0.0.1:8088/voice_conversation_engine --allow-insecure-loopback
```

The probe first requires missing/wrong keys to fail the upgrade, then verifies
`session.ready`, two distinct correlated responses, thirty streamed text deltas
per story, `response.done` and session-end submission. It reports no credentials
or transcript text. It makes no Foundry calls and does not synthesize audio.
The explicit insecure flag permits **only literal loopback IPs** for this local
test. Other targets require WSS with normal certificate verification. The probe
disables environment proxies and rejects redirects before forwarding a key.

### Publish through your existing TLS ingress

For Voice Live, the local address above is **not** a usable Connection target.
Deploy the same pinned runtime and wrapper in your own hosting environment and
place it behind a trusted public TLS/WebSocket ingress. Use `--host 0.0.0.0` only
on the controlled backend interface as required by that hosting environment.
Keep its raw HTTP port inaccessible from untrusted networks; the application
does not terminate TLS itself. No gateway/tunnel/cloud deployment is performed
by this sample.

Your ingress must serve a matching trusted certificate, preserve WebSocket
upgrade, the single selected authentication header and the engine-session header,
and route the exact CE path without a redirect. Keep gateway/header/body tracing
from capturing keys or transcripts. Do not rely on a new tunnel's anonymous
access as authentication: the application must still check its key. Configure
the secret in the hosting platform's secret store, not in source files or the
Voice Agent definition. Do not use the Hosted-oriented sample's `azd deploy`
instructions for this external route.

Verify the public route before creating the Connection:

```bash
uv run --frozen --project "$CE_BRIDGE_DIR" python server_smoke.py \
  --uri wss://ce.example.com/voice_conversation_engine
```

Then use that exact WSS URL and matching key in the Connection below. This checks
only the probe-to-CE route; a successful public probe still does not establish
Voice Live's actual egress, regional rollout, authorization, Speech capacity or
audio-path readiness. Those require the real voice call in section 3.

## 1. Create a project Connection

The Connection holds the **complete WSS URL and exactly one credential**.
It must be created in the **same project as the Voice Agent**, not at account
scope, in another project, or merely shared from elsewhere.

From this directory, in Bash:

```bash
az login
export AZURE_SUBSCRIPTION_ID="<subscription-id>"
export AZURE_RESOURCE_GROUP="<resource-group>"
export AZURE_AI_ACCOUNT_NAME="<account>"
export AZURE_AI_PROJECT_NAME="<project>"
export EXTERNAL_CE_CONNECTION_ID="customer-ce"

CE_PROJECT_ARM_ID="/subscriptions/$AZURE_SUBSCRIPTION_ID/resourceGroups/$AZURE_RESOURCE_GROUP/providers/Microsoft.CognitiveServices/accounts/$AZURE_AI_ACCOUNT_NAME/projects/$AZURE_AI_PROJECT_NAME"
CE_CONNECTION_ARM_ID="$CE_PROJECT_ARM_ID/connections/$EXTERNAL_CE_CONNECTION_ID"
CE_CONNECTION_URL="https://management.azure.com$CE_CONNECTION_ARM_ID?api-version=2025-06-01"

az rest --method get --url "$CE_CONNECTION_URL" \
  --query '{name:name,target:properties.target,authType:properties.authType}'
```

For a new name, the GET should return **404**. Only continue in that case.
If the Connection already exists, inspect and intentionally reuse it or choose
a different name; the following PUT is a create-or-update API and can overwrite
an existing Connection. Resolve authentication/authorization errors before
continuing; they are not evidence that a Connection is absent.

Prepare the request locally:

```bash
cp connection.example.json connection.local.json
chmod 600 connection.local.json
```

Open `connection.local.json` in an editor. Replace `properties.target` with your
CE's exact WSS route (including any required fixed query) and replace the
placeholder key with the **same external-service API key accepted by your CE**.
The supplied [template](connection.example.json) uses:

```json
{
  "category": "CustomKeys",
  "authType": "CustomKeys",
  "target": "wss://ce.example.com/voice_conversation_engine",
  "credentials": { "keys": { "x-api-key": "<external-service-api-key>" } }
}
```

These are fields inside `properties`; keep the outer object from the template.
`CustomKeys` is a generic Connection, not an MCP Connection. Do not add a
second key such as `api-version` or `Content-Type` to `credentials.keys`.

Create and read back only non-secret fields:

```bash
az rest --method put --url "$CE_CONNECTION_URL" \
  --body @connection.local.json --output none --only-show-errors

az rest --method get --url "$CE_CONNECTION_URL" \
  --query '{id:id,name:name,target:properties.target,authType:properties.authType,owner:properties.createdByWorkspaceArmId}'
```

The service verifies actual project ownership when it resolves the Connection.
Do not invoke `listsecrets` merely to print credentials. The local credential
file is ignored by Git; keep it private, do not use CLI `--debug` with secrets,
and remove it securely according to your environment's policy when no longer
needed. Creating this Connection does not deploy or configure the CE ingress.

### Other supported authentication forms

Use **one**, not several, of these alternatives in `properties`:

| Connection authentication | Stored credential | Header sent to your CE |
| --- | --- | --- |
| `category: CustomKeys`, `authType: CustomKeys` (template) | `credentials.keys: {"x-api-key": "<key>"}` | `x-api-key: <key>` |
| `category: CustomKeys`, `authType: CustomKeys` | `credentials.keys: {"Authorization": "Bearer <key>"}` | `Authorization: Bearer <key>` |
| `category: ApiKey`, `authType: ApiKey` | `credentials: {"key": "<key>"}` | `x-api-key: <key>` |

Header names are case-insensitive. CustomKeys must contain exactly one supported
header. No anonymous mode, arbitrary headers, automatic Entra/OAuth token
acquisition, token refresh, or forwarding of the caller's Foundry token is
provided. The Bearer form is an opaque **external-service key**, not an
instruction to acquire a token. New calls resolve updated Connection values;
existing calls and their reconnects retain the original snapshot.

## 2. Create and verify the Voice Agent

The sample uses this [agent body](agent.example.json). The external source
contains only:

```json
"conversation_engine": {
  "type": "external_endpoint",
  "project_connection_id": "customer-ce"
}
```

Prefer the bare Connection **name**. A full same-project Cognitive Services
project Connection ARM ID is also accepted and preserved on readback. The server
checks its authorized project scope. Do not supply a WSS URL, inline secret,
`headers`, Hosted Agent name/version, `session_prewarming`, or `session_sharing`
inside this closed object. There are no Hosted sessions or pools on this path.
Do not add `model`, `model_type`, `instructions`, `reasoning`, tools, or handoffs
to the Voice Agent; those belong in your CE. `sub_protocol: realtime` is a
**Voice Agent definition** field, not a CE setting.

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r samples/external_endpoint_voice_agent/requirements.txt
cd samples/external_endpoint_voice_agent

export AZURE_VOICE_AGENTS_ENDPOINT="https://<account>.services.ai.azure.com/api/projects/<project>"
export EXTERNAL_CE_CONNECTION_ID="customer-ce"
# Optional: export VOICE_NAME="en-US-AvaNeural"

python sample.py create --dry-run
python sample.py create
```

You can instead copy `.env.example` to `.env` beside `sample.py` and edit it.
The sample uses published `azure-ai-projects[voice]>=2.11.0` with its raw JSON
creation overload because the released SDK need not have the new external CE
subtype. It reads back the **exact newly created version** and checks that the
external selection and original Connection reference were not dropped/changed.
No local SDK build or private package is needed.

Creation prints a unique `voice-external-<16 hex digits>` name and its cleanup
command **before** the request, and retains the Agent. It disables automatic
request retries: if creation has an uncertain outcome, inspect/clean up that
printed name before trying again. `--dry-run` makes no credential or network
calls and does not require the project endpoint.

Creation does not contact the CE to prove that it works; Connection
authorization/resolution also happens when a call starts.

## 3. Talk through the saved Agent

Use the existing Python microphone client without changing the saved definition.
From the repository root, install its dependencies after the platform-specific
[PortAudio setup](../subagent/client/README.md#install):

```bash
python -m pip install -r samples/subagent/client/requirements.txt
python samples/subagent/client/voice_client.py \
  --project-endpoint "$AZURE_VOICE_AGENTS_ENDPOINT" \
  --agent-name "<printed-voice-agent-name>"
```

If you configured creation through `.env`, pass that file's endpoint value
explicitly here; loading it in Python does not export it to your shell. The
creation script also prints a client command with the actual endpoint filled in,
to run from the Python sample directory.

Use a headset. Speak first, check the recognized text and the CE's spoken reply,
then talk over the reply to exercise interruption. The saved audio formats are
PCM16 mono, 24 kHz. Press Ctrl+C to disconnect. The sample sets `store: false`:
Foundry conversation/audio storage is disabled by default, but the client prints
transcripts and the external CE receives text and may have its own logging and
retention policies. Use only data approved for that service.

WebRTC, SIP/telephony, GPT Live (`sub_protocol: live`), and the retired preview
voice routes are not supported by this external CE integration. Use the normal
Foundry Voice Agent Realtime WebSocket route, not a direct public Voice Live
request carrying internal routing/bootstrap headers.

## 4. Clean up

From the Python sample directory:

```bash
python sample.py delete <printed-voice-agent-name>
```

The sample accepts only its own name format and checks the saved
metadata marker before deleting the Agent. An already-absent Agent is harmless.
It never deletes the Connection or external CE. If you created the Connection
solely for this exercise and no other caller uses it, remove that exact resource
separately after calls have ended:

```bash
az rest --method delete --url "$CE_CONNECTION_URL" --output none
```

## Validation and deployment boundary

From the repository root:

```bash
python -m unittest discover -s tests -p 'test_external_endpoint_voice_agent.py' -v
```

These offline checks cover payload/reference preservation through the published
SDK, pinned-version readback, cleanup safeguards, no-retry behavior, and dry-run.
They use a mocked HTTP transport and do not create a Connection or prove real
IAM, networking, DNS/TLS, Speech quota, or CE behavior.
No emulator, custom database index, or cloud test configuration is required.

For the optional server, from this sample directory after the pinned setup:

```bash
uv run --frozen --project "$CE_BRIDGE_DIR" python -m pytest -q test_server.py
(cd "$CE_BRIDGE_DIR" && uv run --frozen python -m pytest -q)
```

The wrapper tests use the real installed SDK and pinned Bridge runtime for
authenticated sessions, cancellation/barge-in, timeout, stateless reconnect,
connection isolation and cleanup. The controlled streaming fixture blocks a
producer only during tests to make cancellation deterministic; it is not runtime
configuration or a deployment prerequisite. Synthetic auth-rejection cases do
not start the protocol runtime. In-process Host tests use the SDK-supported
`configure_observability=None` to avoid reinitializing process-wide exporters;
the actual server retains the SDK's default telemetry configuration. This is
not a deployment prerequisite. Upstream tests remain unchanged. The separate
local WebSocket smoke above exercises an actual listening server; neither kind
of local check is a deployed Voice Live/audio E2E test.

Before a rollout, the environment owner must verify the deployed Voice Live
receiver and Vienna sender/contract, the same-project Connection and matching
backend credential, real caller Connection permissions, permitted public
egress/TLS, Speech capacity, and an actual audio call including interruption,
reconnect/rejection, and cleanup. The commands above are setup instructions,
not a claim that any resource has been created or a service has been deployed.
