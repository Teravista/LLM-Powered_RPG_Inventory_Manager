import importlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any

from src.configuration.EnvironmentSettingsClass import PROJECT_ROOT, EnvironmentSettings

from .AnthropicAdapterClass import AnthropicAdapter
from .OpenAiHttpAdapterClass import OpenAiHttpAdapter
from .OpenAiClientAdapterClass import OpenAiClientAdapter
from .OpenAiResponsesAdapterClass import OpenAiResponsesAdapter
from .SlidingWindowRateLimiterClass import SlidingWindowRateLimiter
from .VertexAccessTokenProviderClass import VertexAccessTokenProvider


VERTEX_ENDPOINT_TEMPLATE = (
    "https://aiplatform.googleapis.com/v1/projects/{projectId}/locations/global/endpoints/openapi"
)


# Choose the actual adapter and connection setup independently of the report name.
class AdapterKind(Enum):
    OpenAiCompatible = auto()
    OpenAiResponses = auto()
    Anthropic = auto()
    LocalHttp = auto()
    Vertex = auto()


# Connect the CLI identifier to the model definition and its adapter requirements.
@dataclass(frozen=True)
class ModelRegistration:
    displayName: str
    moduleName: str
    adapterKind: AdapterKind
    apiKeySetting: str | None = None


# Keep the model details needed by benchmark reports and inter-case pacing.
@dataclass(frozen=True)
class ModelRunInfo:
    displayName: str
    rateLimiting: bool = False
    rateLimiter: SlidingWindowRateLimiter | None = field(default=None, repr=False)
    comparisonPricing: dict | None = None


# Hold the selected adapter factory and the run's provider metadata.
@dataclass(frozen=True)
class ResolvedModel:
    info: ModelRunInfo
    adapterKind: AdapterKind
    createAdapter: Callable[[], Any] = field(repr=False)


MODEL_CONFIGS = {
    "gpt-4o": ModelRegistration("Cloud_GPT_4o", 'cloudGpt4o', AdapterKind.OpenAiCompatible, "OPENAI_API_KEY"),
    "gpt-6-luna": ModelRegistration("Cloud_GPT_6_Luna", "cloudGpt6Luna", AdapterKind.OpenAiCompatible, "OPENAI_API_KEY"),
    "gpt-6.1-terra": ModelRegistration(
        "Cloud_GPT_6_1_Terra", "cloudGpt61Terra", AdapterKind.OpenAiResponses, "OPENAI_API_KEY",
    ),
    "gpt-6.2-astra": ModelRegistration(
        "Cloud_GPT_6_2_Astra", "cloudGpt62Astra", AdapterKind.OpenAiResponses, "OPENAI_API_KEY",
    ),
    "qwen": ModelRegistration("Cloud_Qwen", 'cloudQwen', AdapterKind.OpenAiCompatible, "QWEN_API_KEY"),
    "qwen-3.5-9b-together": ModelRegistration(
        "Cloud_Qwen3.5-9B-Together", 'cloudQwen35NineBTogether',
        AdapterKind.OpenAiCompatible, "TOGETHER_API_KEY",
    ),
    "claude-opus-4-7": ModelRegistration(
        "Cloud_Claude_Opus_4_7", 'cloudClaudeOpus47', AdapterKind.Anthropic, "ANTHROPIC_API_KEY",
    ),
    "claude-sonnet-5": ModelRegistration(
        "Cloud_Claude_Sonnet_5", 'cloudClaudeSonnet5', AdapterKind.Anthropic, "ANTHROPIC_API_KEY",
    ),
    "google/gemini-3.8-flash": ModelRegistration(
        "Cloud_Gemini3.8-Flash", 'cloudGemini38Flash', AdapterKind.Vertex,
    ),
    "gemini-3.1-pro-preview": ModelRegistration(
        "Cloud_Gemini3.1-Pro-Preview", 'cloudGemini31ProPreview', AdapterKind.Vertex,
    ),
    "gemma-4-26b-a4b-it": ModelRegistration(
        "Cloud_Gemma4-26B-A4B", 'cloudGemma426bA4b',
        AdapterKind.OpenAiCompatible, "GEMINI_API_KEY",
    ),
    "gemma-4-26b-a4b-it-maas": ModelRegistration(
        "Cloud_Gemma4-26B-A4B-Vertex-MaaS", 'cloudGemma426bA4bVertex', AdapterKind.Vertex,
    ),
    "gemma-4-e4b": ModelRegistration(
        "Local_Gemma4-E4B", 'localGemma4E4b', AdapterKind.LocalHttp,
    ),
    "gemma-4-e4b-it-maas": ModelRegistration(
        "Cloud_Gemma4-E4B-Vertex-MaaS", 'cloudGemma4E4bVertex', AdapterKind.Vertex,
    ),
}


# Derive the Vertex endpoint after validating the deployment identifier.
#
# @param environment Settings loaded for this launch.
# @return str - The selected project's global Vertex OpenAI-compatible endpoint.
def ResolveVertexEndpoint(environment: EnvironmentSettings) -> str:
    projectId = environment.Require("VERTEX_PROJECT_ID", "GOOGLE_CLOUD_PROJECT")
    if re.fullmatch(r"[a-z0-9][a-z0-9-]*", projectId) is None:
        raise ValueError("VERTEX_PROJECT_ID must contain lowercase letters, digits, or hyphens")
    return VERTEX_ENDPOINT_TEMPLATE.format(projectId=projectId)
# ResolveVertexEndpoint


# Bind the selected model to an adapter factory and run-level resources.
#
# Validate the selected connection settings at startup. SDK clients and chat
# state are created per case, while provider pacing and token refresh are shared.
#
# @param modelKey Identifier selected in the CLI.
# @param environment Per-run environment snapshot.
# @return ResolvedModel - Provider adapter factory and metadata for benchmarking.
def ResolveModel(
    modelKey: str,
    environment: EnvironmentSettings,
) -> ResolvedModel:
    registration = MODEL_CONFIGS[modelKey]
    definition = importlib.import_module(f"src.models.profiles.{registration.moduleName}")
    modelId = definition.MODEL_NAME
    endpoint = getattr(definition, "API_BASE_URL", None)
    rateLimiting = bool(getattr(definition, "RATE_LIMITING_ENABLED", False))
    rateLimiter = getattr(definition, "RATE_LIMITER", None)
    comparisonPricing = getattr(definition, "COMPARISON_PRICING_USD_PER_MILLION_TOKENS", None)

    # Read just the credentials and overrides for the selected connection.
    apiKey = None
    if registration.apiKeySetting is not None:
        apiKey = environment.Require(registration.apiKeySetting)
    if modelKey == "qwen-3.5-9b-together":
        endpoint = environment.GetEndpoint("TOGETHER_BASE_URL", "base_url", default=endpoint)
        modelId = environment.Get("TOGETHER_MODEL", "model", default=modelId)
    if registration.adapterKind is AdapterKind.LocalHttp:
        endpoint = environment.GetEndpoint("LM_STUDIO_API_URL", default=definition.API_URL)

    tokenProvider = None
    if registration.adapterKind is AdapterKind.Vertex:
        endpoint = ResolveVertexEndpoint(environment)
        credentialsFile = environment.Get("GOOGLE_APPLICATION_CREDENTIALS")
        credentialsPath = None
        if credentialsFile is not None:
            credentialsPath = PROJECT_ROOT / Path(credentialsFile).expanduser()
            if not credentialsPath.is_file():
                raise ValueError("GOOGLE_APPLICATION_CREDENTIALS must point to an existing file")
        tokenProvider = VertexAccessTokenProvider(credentialsPath=credentialsPath)

    # Create a fresh adapter for an event using the connection resolved at startup.
    #
    # @return Any - Provider adapter scoped to the case.
    def CreateAdapter() -> Any:
        if registration.adapterKind is AdapterKind.Anthropic:
            return AnthropicAdapter(apiKey, modelId)

        if registration.adapterKind is AdapterKind.LocalHttp:
            return OpenAiHttpAdapter(endpoint, modelId)

        # Vertex refresh remains lazy so setup and --help do not contact a provider.
        clientKey = apiKey
        if tokenProvider is not None:
            clientKey = tokenProvider()
        createClient = importlib.import_module("openai").OpenAI
        client = createClient(api_key=clientKey, base_url=endpoint)
        if registration.adapterKind is AdapterKind.OpenAiResponses:
            return OpenAiResponsesAdapter(client, modelId, definition.REASONING_EFFORT)

        return OpenAiClientAdapter(
            client, modelId, rate_limiter=rateLimiter, credential_provider=tokenProvider,
            completionOptions=getattr(definition, "CHAT_COMPLETION_OPTIONS", None),
        )
    # CreateAdapter

    info = ModelRunInfo(registration.displayName, rateLimiting, rateLimiter, comparisonPricing)
    return ResolvedModel(info, registration.adapterKind, CreateAdapter)
# ResolveModel
