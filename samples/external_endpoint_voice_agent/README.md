# Voice Agent with an external conversation engine

Create a Foundry Voice Agent that uses your **existing customer-hosted
conversation engine (CE)** over WSS, without deploying a Foundry Hosted Agent.
Foundry resolves a project Connection; Voice Live connects directly to that
Connection's external target and supplies managed speech recognition, turn
detection, speech synthesis, and interruption handling. Your CE owns the model,
instructions, tools, business logic, and conversation state.

This sample creates and reads back the Voice Agent in Python or C#, then uses
the repository's existing voice clients. It does **not** implement or deploy a CE
server, create a Hosted Agent, or provision Speech/networking/RBAC resources.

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
- Python 3.10+ for the Python path, or .NET 8+ for C#. Microphone playback also
  needs the [shared client's audio setup](../subagent/client/README.md#install).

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

Python and C# use the same [agent body](agent.example.json). The external source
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

### Python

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

### C#

From the repository root, in PowerShell:

```powershell
cd samples/CSharp
dotnet restore --configfile NuGet.Config
dotnet build --no-restore
az login

$env:FOUNDRY_PROJECT_ENDPOINT = "https://<account>.services.ai.azure.com/api/projects/<project>"
$env:EXTERNAL_CE_CONNECTION_ID = "customer-ce"
# Optional: $env:VOICE_NAME = "en-US-AvaNeural"

dotnet run --no-build -- external-endpoint create --dry-run
dotnet run --no-build -- external-endpoint create
```

The [C# implementation](../CSharp/Sample_VoiceAgentExternalEndpoint.cs) uses the
published 3.0.0 Projects/Agents packages' protocol overload to preserve the same
wire JSON, verifies the exact saved version, and uses the same ownership marker,
unique naming, retry, and cleanup rules. C# reads process environment variables,
not the Python `.env`. Neither creation command contacts the CE to prove that it
works; Connection authorization/resolution also happens when a call starts.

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

For a file/text-based .NET voice call, reuse the
[existing C# client](../CSharp/README.md) with
`FOUNDRY_VOICE_AGENT_NAME` set to the printed name, then `dotnet run --no-build`.
It does not change/delete the existing Agent, but **that client explicitly sets
`store=true` per session**, persisting test transcripts and audio. It saves raw
response PCM and does not play through speakers; it is not the privacy-equivalent
alternative to the default Python call. Only use it when that persistence is
intended. No Voice Agent model variable is needed in existing-agent mode.

WebRTC, SIP/telephony, GPT Live (`sub_protocol: live`), and the retired preview
voice routes are not supported by this external CE integration. Use the normal
Foundry Voice Agent Realtime WebSocket route, not a direct public Voice Live
request carrying internal routing/bootstrap headers.

## 4. Clean up

From the Python sample directory:

```bash
python sample.py delete <printed-voice-agent-name>
```

Or from `samples/CSharp`:

```powershell
dotnet run --no-build -- external-endpoint delete <printed-voice-agent-name>
```

Both implementations accept only the sample's name format and check its saved
metadata marker before deleting the Agent. An already-absent Agent is harmless.
They never delete the Connection or external CE. If you created the Connection
solely for this exercise and no other caller uses it, remove that exact resource
separately after calls have ended:

```bash
az rest --method delete --url "$CE_CONNECTION_URL" --output none
```

## Validation and deployment boundary

From the repository root, after building C# if available:

```bash
python -m unittest discover -s tests -p 'test_external_endpoint_voice_agent.py' -v
```

These offline checks cover payload/reference preservation through the published
SDK, pinned-version readback, cleanup safeguards, no-retry behavior, dry-run,
and Python/C# JSON parity. They use a mocked HTTP transport and do not create a
Connection or prove real IAM, networking, DNS/TLS, Speech quota, or CE behavior.
No emulator, custom database index, or cloud test configuration is required.

Before a rollout, the environment owner must verify the deployed Voice Live
receiver and Vienna sender/contract, the same-project Connection and matching
backend credential, real caller Connection permissions, permitted public
egress/TLS, Speech capacity, and an actual audio call including interruption,
reconnect/rejection, and cleanup. The commands above are setup instructions,
not a claim that any resource has been created or a service has been deployed.
