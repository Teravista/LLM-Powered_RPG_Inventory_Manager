import importlib

from .responseMetadata import GetAnthropicResponseMetadata
from .modelRequestLimits import MAX_OUTPUT_TOKENS


REQUEST_TIMEOUT_SECONDS = 200


# Translate Anthropic requests and expose metadata from the latest provider response.
class AnthropicAdapter:
    # Initialize the adapter for the configured endpoint and model.
    #
    # @param api_key Credential supplied to the selected provider.
    # @param model_name Model identifier supplied to the provider.
    # @param max_tokens Provider output token limit per response.
    def __init__(
        self,
        api_key,
        model_name,
        max_tokens=MAX_OUTPUT_TOKENS,
    ):
        Anthropic = importlib.import_module("anthropic").Anthropic
        self.client = Anthropic(api_key=api_key, max_retries=0)
        self.modelName_ = model_name
        self.maxTokens_ = max_tokens
        self.last_response_metadata = {}
    # __init__

    # Request text or a structured response using the existing provider adapter interface.
    #
    # @param system_prompt System instructions for the model request.
    # @param prompt User instructions for this phase.
    # @param response_schema Optional wire schema for the final model response.
    # @return str - Model response text for the requested phase.
    def request_json(
        self,
        system_prompt,
        prompt,
        response_schema=None,
    ):
        request = {
            "model": self.modelName_,
            "max_tokens": self.maxTokens_,
            "system": system_prompt,
            "messages": [{"role": "user", "content": prompt}],
            "timeout": REQUEST_TIMEOUT_SECONDS,
        }
        if response_schema is not None:
            request["output_config"] = {
                "format": {
                    "type": "json_schema",
                    "schema": response_schema["schema"],
                },
            }
        response = self.client.messages.create(**request)
        self.last_response_metadata = GetAnthropicResponseMetadata(response)
        return response.content[0].text or ""
    # request_json

    # Send a tool-mode conversation using the existing provider adapter interface.
    #
    # @param system_prompt System instructions for the model request.
    # @param messages Messages.
    # @param tools_schema Tool definitions in the selected provider's format.
    # @return Any - Native provider response with assistant text and tool calls.
    def request_tool_turn(
        self,
        system_prompt,
        messages,
        tools_schema,
    ):
        response = self.client.messages.create(
            model=self.modelName_,
            max_tokens=self.maxTokens_,
            system=system_prompt,
            messages=messages,
            tools=tools_schema,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        self.last_response_metadata = GetAnthropicResponseMetadata(response)
        return response
    # request_tool_turn
