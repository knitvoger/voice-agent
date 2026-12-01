// Copyright (c) Microsoft Corporation. All rights reserved.
// Licensed under the MIT License.

using System;
using System.ClientModel;
using System.ClientModel.Primitives;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using Azure.AI.Projects;
using Azure.Identity;

#pragma warning disable AAIP001
#pragma warning disable AAIP002

namespace Azure.AI.Projects.Agents.Samples;

/// <summary>Use an existing project Connection as the Voice Agent's external CE.</summary>
public static class Sample_VoiceAgentExternalEndpoint
{
    private const string Sample = "voice-agent-external-endpoint";
    private const string Prefix = "voice-external-";
    private const string ConnectionReference =
        @"(?:[A-Za-z0-9][A-Za-z0-9_.-]*|/subscriptions/[^/\s?#]+/resourceGroups/[^/\s?#]+/providers/" +
        @"Microsoft\.CognitiveServices/accounts/[^/\s?#]+/projects/[^/\s?#]+/connections/[^/\s?#]+)";

    public static JsonObject BuildBody(string connectionId, string voice)
    {
        if (connectionId.Length > 2048 || !Regex.IsMatch(connectionId,
            @"\A" + ConnectionReference + @"\z", RegexOptions.IgnoreCase))
            throw new ArgumentException("Supply a Connection name or full same-project Connection ARM ID, not a URL.");
        if (string.IsNullOrWhiteSpace(voice))
            throw new ArgumentException("VOICE_NAME must not be empty.");

        // Both languages load the same body, including PCM, STT, VAD and storage defaults.
        string template = Path.Combine(AppContext.BaseDirectory, "external_endpoint_agent.json");
        JsonObject body = JsonNode.Parse(File.ReadAllText(template))!.AsObject();
        body["definition"]!["conversation_engine"]!["project_connection_id"] = connectionId;
        body["definition"]!["audio"]!["output"]!["voice"] = voice;
        return body;
    }

    public static void VerifyEngine(JsonNode definition, JsonNode expected)
    {
        if (definition["kind"]?.GetValue<string>() != "voice"
            || definition["sub_protocol"]?.GetValue<string>() != "realtime"
            || !JsonNode.DeepEquals(definition["conversation_engine"], expected)
            || !string.IsNullOrEmpty(definition["model"]?.GetValue<string>())
            || !string.IsNullOrEmpty(definition["model_type"]?.GetValue<string>()))
            throw new InvalidOperationException("Stored definition differs from the requested external conversation engine.");
    }

    public static async Task<string> CreateAgentAsync(AgentAdministrationClient agents, JsonObject body)
    {
        string name = Prefix + Guid.NewGuid().ToString("N")[..16];
        Console.WriteLine($"Voice agent: {name}");
        Console.WriteLine($"Cleanup (also after an uncertain create): dotnet run -- external-endpoint delete {name}");
        // The protocol overload preserves the new subtype even before typed SDK support.
        using BinaryContent content = BinaryContent.Create(BinaryData.FromString(body.ToJsonString()));
        ClientResult created = await agents.CreateAgentVersionAsync(
            name, content, foundryFeatures: "VoiceAgents=V1Preview");
        string version = JsonNode.Parse(created.GetRawResponse().Content)!["version"]!.GetValue<string>();
        ClientResult readback = await agents.GetAgentVersionAsync(name, version, options: new RequestOptions());
        JsonNode definition = JsonNode.Parse(readback.GetRawResponse().Content)!["definition"]!;
        VerifyEngine(definition, body["definition"]!["conversation_engine"]!);
        Console.WriteLine($"Created and read back {name}:{version}. Agent retained.");
        Console.WriteLine("This verifies saved configuration, not backend connectivity or audio.");
        Console.WriteLine($"To use the existing .NET voice client, set FOUNDRY_VOICE_AGENT_NAME={name}.");
        return name;
    }

    public static async Task DeleteAgentAsync(AgentAdministrationClient agents, string name)
    {
        if (!Regex.IsMatch(name, @"\Avoice-external-[0-9a-f]{16}\z"))
            throw new ArgumentException("Delete accepts only the exact voice-external-<16 hex digits> name printed by this sample.");
        ClientResult result;
        try
        {
            result = await agents.GetAgentAsync(name, options: new RequestOptions());
        }
        catch (ClientResultException error) when (error.Status == 404)
        {
            Console.WriteLine($"Voice agent already absent: {name}");
            return;
        }
        JsonNode stored = JsonNode.Parse(result.GetRawResponse().Content)!;
        if (stored["versions"]?["latest"]?["metadata"]?["sample"]?.GetValue<string>() != Sample)
            throw new InvalidOperationException("Refusing to delete an agent without this sample's metadata marker.");
        await agents.DeleteAgentAsync(name);
        Console.WriteLine($"Deleted voice agent: {name}. Connection and external service unchanged.");
    }

    private static string RequiredEnv(string name)
    {
        string value = Environment.GetEnvironmentVariable(name)?.Trim() ?? "";
        return value.Length > 0 ? value : throw new ArgumentException($"Set {name} before running this sample.");
    }

    public static async Task<int> RunAsync(string[] args)
    {
        if (args.Length == 1 && args[0] is "--help" or "-h")
        {
            Console.WriteLine("""
                dotnet run -- external-endpoint create [--dry-run]
                dotnet run -- external-endpoint delete <printed-voice-agent-name>

                Creation: EXTERNAL_CE_CONNECTION_ID, optional VOICE_NAME.
                Cloud operations: FOUNDRY_PROJECT_ENDPOINT and DefaultAzureCredential.
                --dry-run prints JSON without authentication or network calls.
                See ../external_endpoint_voice_agent/README.md for Connection setup and prerequisites.
                """);
            return 0;
        }
        bool create = args.Length is 1 or 2 && args[0] == "create";
        bool delete = args.Length == 2 && args[0] == "delete";
        if ((!create && !delete) || (create && args.Length == 2 && args[1] != "--dry-run"))
            throw new ArgumentException("Use external-endpoint --help for usage.");

        JsonObject? body = create ? BuildBody(
            RequiredEnv("EXTERNAL_CE_CONNECTION_ID"),
            Environment.GetEnvironmentVariable("VOICE_NAME")?.Trim() ?? "en-US-AvaNeural") : null;
        if (create && args.Length == 2)
        {
            Console.WriteLine(body!.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
            return 0;
        }

        string endpointText = RequiredEnv("FOUNDRY_PROJECT_ENDPOINT").TrimEnd('/');
        if (!Uri.TryCreate(endpointText, UriKind.Absolute, out Uri? endpoint)
            || endpoint.Scheme != "https" || endpoint.UserInfo.Length > 0 || !endpoint.IsDefaultPort
            || !Regex.IsMatch(endpoint.AbsolutePath, @"\A/api/projects/[^/]+\z")
            || endpointText.Contains('?') || endpointText.Contains('#') || endpointText.Any(char.IsWhiteSpace))
            throw new ArgumentException("Use https://<account>.services.ai.azure.com/api/projects/<project>.");

        AIProjectClient client = new(endpoint, new DefaultAzureCredential(), new AIProjectClientOptions
        {
            // An uncertain CREATE could already have created a version; do not retry it.
            RetryPolicy = new ClientRetryPolicy(maxRetries: 0)
        });
        if (create)
            await CreateAgentAsync(client.AgentAdministrationClient, body!);
        else
            await DeleteAgentAsync(client.AgentAdministrationClient, args[1]);
        return 0;
    }
}
