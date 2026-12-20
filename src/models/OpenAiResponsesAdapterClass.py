from openai.types.chat import ChatCompletionMessage

from .modelRequestLimits import MAX_OUTPUT_TOKENS
from .OpenAiClientAdapterClass import JSON_REQUEST_TIMEOUT_SECONDS, REQUEST_TIMEOUT_SECONDS


# Run one case through OpenAI Responses while exposing the benchmark's existing adapter interface.
class OpenAiResponsesAdapter:
    # Keep native output items in memory so stateless tool turns can replay the full history.
    #
    # @param client Configured OpenAI SDK client.
    # @param modelId Provider model identifier.
    # @param reasoningEffort Reasoning setting shared by all phases.
    def __init__(self, client, modelId: str, reasoningEffort: str):
        self.client_ = client.with_options(max_retries=0)
        self.modelId_ = modelId
        self.reasoningEffort_ = reasoningEffort
        self.outputByResponseId_ = {}
        self.last_response_metadata = {}
    # __init__


    # Convert the phase history into ordered Responses input items.
    #
    # @param messages Workflow messages, including local tool results.
    # @param systemPrompt System instructions sent in the request's instructions field.
    # @return list - Input items for this turn of this phase.
    def _BuildInput(self, messages: list, systemPrompt: str) -> list:
        items = []
        for index, message in enumerate(messages):
            role = message["role"]
            if index == 0 and role == "system" and message["content"] == systemPrompt:
                continue
            if role == "assistant":
                # Preserve native calls, reasoning items, and assistant phases in their original order.
                items.extend(self.outputByResponseId_[message["response_id"]])
            elif role == "tool":
                items.append({
                    "type": "function_call_output", "call_id": message["tool_call_id"],
                    "output": message["content"],
                })
            else:
                items.append(message)
        return items
    # _BuildInput


    # Issue one request and translate completion status and token counts for the shared reports.
    #
    # @param systemPrompt Instructions for this request.
    # @param inputs Plain text or ordered conversation items.
    # @param timeout Provider request deadline in seconds.
    # @param options Phase-specific tool or structured-output fields.
    # @return Response - SDK response with the native output items.
    def _Request(self, systemPrompt, inputs, timeout, **options):
        if self.reasoningEffort_ == "none":
            options["temperature"] = 0.0
        response = self.client_.responses.create(
            model=self.modelId_, instructions=systemPrompt, input=inputs, store=False,
            reasoning={"effort": self.reasoningEffort_}, max_output_tokens=MAX_OUTPUT_TOKENS,
            timeout=timeout, **options,
        )
        if response.status not in {"completed", "incomplete"} or response.error:
            code = getattr(response.error, "code", None)
            raise RuntimeError(f"OpenAI Responses returned status {response.status} (error code {code}).")

        # Translate refusal and length signals before the workflow decides whether to apply any calls.
        finishReason = "stop"
        refusal = None
        for item in response.output:
            if item.type == "function_call":
                finishReason = "tool_calls"
            elif item.type == "message":
                for part in item.content:
                    if part.type == "refusal":
                        refusal = part.refusal
        if response.status == "incomplete":
            finishReason = getattr(response.incomplete_details, "reason", None)
            if finishReason == "max_output_tokens":
                finishReason = "length"
            elif finishReason != "content_filter":
                raise RuntimeError(f"OpenAI Responses returned an incomplete response ({finishReason}).")

        # The reporter uses the same usage keys for both OpenAI endpoints.
        usage = {}
        if response.usage is not None:
            usage = {
                "prompt_tokens": response.usage.input_tokens,
                "completion_tokens": response.usage.output_tokens,
                "total_tokens": response.usage.total_tokens,
                "prompt_tokens_details": response.usage.input_tokens_details.model_dump(exclude_none=True),
                "completion_tokens_details": response.usage.output_tokens_details.model_dump(exclude_none=True),
            }
        self.last_response_metadata = {
            "response_id": response.id, "model": response.model, "created": response.created_at,
            "finish_reason": finishReason, "refusal": refusal, "usage": usage,
        }
        return response
    # _Request


    # Request a text phase or a final state constrained by the selected JSON schema.
    #
    # @param system_prompt Instructions for this phase.
    # @param prompt User input for the phase.
    # @param response_schema Optional schema chosen by the benchmark.
    # @return str - Model output text.
    def request_json(self, system_prompt, prompt, response_schema=None):
        options = {}
        if response_schema is not None:
            options["text"] = {"format": {
                "type": "json_schema", "name": response_schema["name"],
                "strict": True, "schema": response_schema["schema"],
            }}
        response = self._Request(system_prompt, prompt, JSON_REQUEST_TIMEOUT_SECONDS, **options)
        return response.output_text
    # request_json


    # Send the current phase's tool definitions and expose the model's calls to local dispatch.
    #
    # @param system_prompt Instructions for the current tool phase.
    # @param messages History held by the workflow.
    # @param tools_schema Local function definitions selected for this phase.
    # @return ChatCompletionMessage - Workflow-compatible text and ordered function calls.
    def request_tool_turn(self, system_prompt, messages, tools_schema):
        tools = []
        for tool in tools_schema:
            function = {"type": "function", **tool["function"]}
            function.setdefault("strict", False)
            tools.append(function)
        inputs = self._BuildInput(messages, system_prompt)
        response = self._Request(
            system_prompt, inputs, REQUEST_TIMEOUT_SECONDS,
            tools=tools, include=["reasoning.encrypted_content"],
        )

        # Only the public reply and opaque response ID enter the benchmark transcript.
        self.outputByResponseId_[response.id] = response.output
        calls = []
        for item in response.output:
            if item.type == "function_call":
                calls.append({
                    "id": item.call_id, "type": "function",
                    "function": {"name": item.name, "arguments": item.arguments},
                })
        return ChatCompletionMessage.model_validate({
            "role": "assistant", "content": response.output_text or None,
            "tool_calls": calls, "refusal": self.last_response_metadata["refusal"],
            "response_id": response.id,
        })
    # request_tool_turn
