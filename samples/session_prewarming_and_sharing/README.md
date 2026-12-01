# Hosted Session prewarming and sharing

Create a Foundry Voice Agent that uses an **existing Hosted Agent** as its
conversation engine, with independently selectable session prewarming and
sharing. The Python policy creation commands do not change the Hosted Agent.
The optional echo deployment below creates a separate Hosted Agent for this demo.
This is not a hosted **subagent** or model-backed GPT Realtime/GPT Live sample.
Your Hosted Agent still owns conversation logic, model calls, history, and tools.

## The four modes

| Mode | `session_prewarming` | `session_sharing` | Eligible runtime behavior |
| --- | --- | --- | --- |
| `none` | omitted | omitted | Ordinary per-call session acquisition. |
| `prewarming` | `{"type":"auto"}` | omitted | Exclusive precreated stock, with ordinary cold fallback when appropriate. |
| `sharing` | omitted | `{"type":"auto"}` | Shared reuse/on-demand creation; no standby replenishment. |
| `both` | `{"type":"auto"}` | `{"type":"auto"}` | Sharing with standby replenishment. |

For example, `both` authors this engine inside `definition`:

```json
{
  "kind": "voice",
  "sub_protocol": "realtime",
  "conversation_engine": {
    "type": "hosted_agent",
    "name": "customer-support",
    "version": "3",
    "session_prewarming": {"type": "auto"},
    "session_sharing": {"type": "auto"}
  }
}
```

The scripts add Azure Speech input, server VAD, and PCM16 mono 24 kHz audio
output. They omit model/model-type settings: the Hosted Agent is the engine.
`store` is `false` in every mode.

Each policy accepts omission, explicit `null`, or exactly `{"type":"auto"}`.
Omission/null disables only that optimization. These scripts use omission for
disabled policies; the service preserves explicit null as a separate authoring
choice. Do not use booleans, bare strings, capacity/concurrency fields, or retired
`session_warmup` / `session_multiplexing` names. Policies belong only under the
Hosted `conversation_engine`, not at the definition root, in Hosted manifests,
in session overrides, or in `session.update`.

Saving **does not create or prewarm sessions**. Runtime discovery starts from an
eligible request; the first prewarming-enabled call can still be cold. `auto`
is not a reservation, fixed pool size, allocation guarantee, or latency SLA.
Prewarming is separate from Agent startup/model warmup. Sharing reuses a Hosted
Session/sandbox, not voice WebSockets, audio, conversation history, or model/tool
work. Standby and active Hosted sessions can incur charges.

## Optional: deploy the simple echo Hosted Agent

[`echo_agent/main.py`](echo_agent/main.py) is a small HTTP Invocations **2.0.0**
Agent using the published AgentServer SDK. Each request streams `Echo: <input>`
and the normal SSE completion events. It has no LLM, conversation history,
background generation task, tools, or mutable per-caller state. It accepts
concurrent invocations without mixing their inputs. HTTP sharing reserves slots
per invocation, not for the lifetime of a voice connection.

Use an authorized Foundry project already enabled for Hosted Agents. This
operation deploys code and incurs Hosted resource costs; it does not provision
infrastructure, grant roles, or change shared service configuration:

```bash
# After the Python setup below; select the intended project in .env first.
az login
python deploy_echo.py --output /absolute/path/to/new-echo-deployment.json
```

The script uploads a ZIP containing only `main.py` and pinned requirements using
`create_version_from_code` with Python 3.13 remote build. It creates a new unique
Agent, retains the artifact/hash/name/version, waits for Active, and checks the
code hash, Invocations protocol, idle timeout, and stateless metadata. It never
overwrites an existing Agent or automatically retries an uncertain CREATE.
Active confirms build/readback, not a successful voice invocation.

Set `HOSTED_AGENT_NAME` and `HOSTED_AGENT_VERSION` in `.env` to the values in that
report, then use the four policy modes below. No model deployment or model RBAC
is needed by echo; normal Hosted/Voice Agent permissions and Speech service
availability still apply. The Hosted idle timeout is 300 seconds, independent
of standby sizing and per-call allocation leases. Keep the Hosted Agent/version
for reuse; deleting a voice wrapper does not delete it.

## Prerequisites and availability

Before a cloud run, verify with the target environment's owner:

- An existing, active Hosted Agent version in the **same Foundry project**,
  with a supported voice integration. This sample pins a numeric version, not
  `latest` or a draft. Start with the
  [Hosted conversation-engine guide](https://learn.microsoft.com/en-us/azure/foundry/how-to/voice-first-with-hosted-agent).
  The `conversation_engine` configuration field does not itself require the
  dedicated `voice_conversation_engine` protocol. Compatible legacy Bridge
  `invocations_ws` and HTTP `invocations` integrations retain their existing
  protocol-specific eligibility; an arbitrary HTTP app is not a voice engine.
- A Vienna/Foundry deployment accepting the nested policies, and a matching
  Voice Live deployment honoring sharing and prewarming **independently**.
  Merged PRs, advisory validation, and successful saves do not prove regional
  runtime support. Contract sources:
  [Vienna PR 2355151](https://msdata.visualstudio.com/Vienna/_git/vienna/pullrequest/2355151)
  and [Voice Live PR 47636](https://dev.azure.com/speedme/TextToSpeech/_git/voice-agent-orchestrator/pullrequest/47636).
- Entra ID authentication (`az login` / `DefaultAzureCredential`), project
  permissions for Voice Agent lifecycle and target invocation, and the supported
  same-creator AAD scope for sharing. This is not cross-creator authorization or
  delegated end-user identity handling.
- Operational session-pool configuration/protocol gates, workload identity/RBAC,
  networking, Hosted capacity, model permissions/quota, and supported Hosted
  idle-timeout settings. HTTP sharing requires Invocations **2.0.0** and the
  existing `voiceLiveInvocationState` metadata declaration `stateless` or
  `session_self_managed`. Bridge follows its own eligibility rules, not that
  HTTP-only requirement. Ineligible targets can retain ordinary acquisition.
- For pool operators: the existing Cosmos coordination container's required
  `/partition_key`, TTL settings, and composite indexes, including
  `used_slots DESC, created_at ASC, id ASC`. Preserve other indexes and verify
  index readiness. Compare the **target environment's** deployment templates
  and deployed configuration, not just an emulator fixture. Sample users do
  not need to create their own Cosmos database.
- A concurrency-safe Hosted Agent. State/history must be isolated per call, not
  just per shared Hosted Session ID: connection-local state for Bridge, trusted
  call context (`voice_call_id`) for self-managed HTTP. Preserve interruption,
  cancellation, correlation, timeouts, and cleanup. Local HTTP interruption
  does not prove remote work stopped. Sharing cannot certify application state
  isolation.

The sample provisions no infrastructure. Offline tests inject an in-memory HTTP
transport; they create no emulator, indexes, role assignments, or cloud resources.
They prove serialization/handling, **not deployment readiness**. Missing target
prerequisites need a separately authorized scoped change and deployed-state
verification. Verify infrastructure and deploy policy-aware receivers/workers
before Vienna opt-in and new wrapper versions. No cloud deployment or live
allocation validation is implied by adding these samples.

## Python

Python 3.10+ is required. From this directory:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` with the project endpoint, existing `HOSTED_AGENT_NAME`, and exact
numeric `HOSTED_AGENT_VERSION`. The script loads `.env` beside `sample.py`;
process environment variables take precedence. `VOICE_NAME` defaults to
`en-US-AvaNeural`; choose a supported Azure Speech voice for your target.

Inspect all four requests without credentials, an endpoint, or network calls:

```bash
python sample.py create none --dry-run
python sample.py create prewarming --dry-run
python sample.py create sharing --dry-run
python sample.py create both --dry-run
```

Then authenticate and run **one chosen mode** to create a wrapper:

```bash
az login
python sample.py create both
```

The sample creates a unique `voice-policies-<16 hex digits>` name, prints it and
its cleanup command **before** CREATE, and reads back the exact new version. It
checks the pinned target and both enabled/disabled policies. The wrapper is
retained; failed/uncertain CREATE or failed readback also leaves the printed
name available for inspection/cleanup. CREATE is not retried. The Hosted Agent
is not modified.

Released Python Projects SDK 2.11.0 has no typed policy properties. This uses
`agents.create_version(agent_name=..., body={...})`, the SDK's raw JSON overload,
to send policies unchanged while retaining SDK authentication/routing. Do not
pass unknown policy keywords to an older typed constructor and assume they
were sent.

## Converse and verify actual allocation

Use the [shared microphone client](../subagent/client/README.md) for the created
wrapper. Install its separate dependencies, including PortAudio/PyAudio.
From this directory, using the client's environment:

```bash
../subagent/client/.venv/bin/python ../subagent/client/voice_client.py \
  --project-endpoint "https://<account>.services.ai.azure.com/api/projects/<project>" \
  --agent-name voice-policies-0123456789abcdef
```

Substitute the printed name. The client uses saved settings without
`session.update` and does not load this sample's `.env`, so pass the endpoint.
Use headphones; Ctrl+C disconnects.

Audio success is **not** evidence of warm/shared allocation. For an authorized
smoke, have the environment owner inspect allocation source and Hosted Session
IDs. Two overlapping calls under the supported identity can exercise sharing:
give each a different marker, then check recall, interruption, and disconnect
do not mix calls. This is not an isolation certification or benchmark. Do not
infer sharing from latency or JSON readback.

## Cleanup and offline tests

Disconnect clients, then use the **exact printed voice-wrapper name**:

```bash
python sample.py delete voice-policies-0123456789abcdef
```

The script restricts deletion to the sample's name format and verifies the latest
version's `sample` metadata marker. Already absent is a no-op. Do not add
unrelated versions to these disposable wrappers. Deletion leaves the Hosted
Agent and its versions intact; it does not immediately drain backend-owned
shared/standby inventory. Those sessions follow existing idle/retirement rules;
explicit drain requires the environment owner's authorized workflow.

From the repository root, install the test dependencies and run both suites:

```bash
python -m pip install \
  -r samples/session_prewarming_and_sharing/requirements.txt \
  -r samples/session_prewarming_and_sharing/echo_agent/requirements.txt \
  "httpx==0.28.1" "pytest>=9.0,<10"
python -m pytest -q \
  tests/test_session_prewarming_and_sharing.py \
  tests/test_session_policies_echo.py
```

The Hosted echo's in-memory SDK ASGI tests cover concurrent exact echoes, input validation,
artifact contents, deployment readback, and uncertain-CREATE checkpointing.
They need no Azure credentials; if the optional AgentServer SDK is absent,
the echo-specific module is explicitly skipped.

Tests cover all four modes, omission/null/auto wire round-trips through the
released SDK, pinned readback, mismatches, credential-free dry-run, uncertain
CREATE, and guarded cleanup. These checks do not validate actual allocation, target
RBAC/networking, Cosmos readiness, concurrency isolation, live cancellation,
or billing.
