from .responseMetadata import GetOpenAiResponseMetadata
from .modelRequestLimits import MAX_OUTPUT_TOKENS


REQUEST_TIMEOUT_SECONDS = 400
JSON_REQUEST_TIMEOUT_SECONDS = 400


# Own one case's SDK client, with optional run-level pacing and credential refresh.
class OpenAiClientAdapter:
    # Initialize the adapter for the configured endpoint and model.
    #
    # @param client OpenAI-compatible SDK client.
    # @param model_name Model identifier supplied to the provider.
    # @param rate_limiter Optional pacing owner shared across the benchmark cases.
    # @param credential_provider Optional callback used to refresh the provider token.
    # @param completionOptions Model-specific generation settings shared by text and tool requests.
    def __init__(
        self,
        client,
        model_name,
        rate_limiter=None,
        credential_provider=None,
        completionOptions=None,
    ):
        if hasattr(client, "with_options"):
            self.client = client.with_options(max_retries=0)
        else:
            self.client = client
        self.modelName_ = model_name
        self.rateLimiter_ = rate_limiter
        self.credentialProvider_ = credential_provider
        if completionOptions is None:
            completionOptions = {"max_tokens": MAX_OUTPUT_TOKENS, "temperature": 0.0}
        self.completionOptions_ = dict(completionOptions)
        self.last_response_metadata = {}
    # __init__

    # Apply pacing and refresh credentials before sending an SDK request.
    #
    # @param request Request.
    # @param label Label.
    # @return value - Apply pacing and refresh credentials before sending an SDK request.
    def _Request(
        self,
        request,
        label,
    ):
        reservation = None
        if self.rateLimiter_ is not None:
            from .SlidingWindowRateLimiterClass import EstimateOpenAiInputTokens

            reservation = self.rateLimiter_.WaitForCapacity(
                EstimateOpenAiInputTokens(request),
                label,
            )
        if self.credentialProvider_ is not None:
            self.client.api_key = self.credentialProvider_()
        response = self.client.chat.completions.create(**request)
        self.last_response_metadata = GetOpenAiResponseMetadata(response)
        if reservation is not None:
            usage = self.last_response_metadata.get("usage", {})
            actualInputTokens = usage.get("prompt_tokens", usage.get("input_tokens"))
            self.rateLimiter_.Reconcile(reservation, actualInputTokens)
        return response
    # _Request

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
            **self.completionOptions_,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "timeout": JSON_REQUEST_TIMEOUT_SECONDS,
        }
        if response_schema is not None:
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_schema["name"],
                    "strict": True,
                    "schema": response_schema["schema"],
                },
            }
        response = self._Request(request, "JSON request")
        return response.choices[0].message.content or ""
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
        request = {
            "model": self.modelName_,
            **self.completionOptions_,
            "messages": messages,
            "tools": tools_schema,
            "tool_choice": "auto",
            "timeout": REQUEST_TIMEOUT_SECONDS,
        }
        response = self._Request(request, "tool request")
        return response.choices[0].message
    # request_tool_turn
