import importlib

from .responseMetadata import GetOpenAiResponseMetadata
from .modelRequestLimits import MAX_OUTPUT_TOKENS


HTTP_TIMEOUT = (10, 400)
JSON_HTTP_TIMEOUT = (10, 400)


# Expose the function name and arguments from a local tool invocation.
class _HttpFunction:
    # Capture the tool function returned by the HTTP endpoint.
    #
    # @param function_data Native function payload received from the HTTP endpoint.
    def __init__(self, function_data):
        self.name = function_data.get("name")
        self.arguments = function_data.get("arguments", {})
    # __init__

    # Expose the native message shape expected by tool-mode callers.
    #
    # @param exclude_unset Provider-compatible option accepted by the HTTP response wrapper.
    # @return dict - Provider-shaped record passed into the conversation history.
    def model_dump(self, exclude_unset=True):
        return {"name": self.name, "arguments": self.arguments}
    # model_dump


# Associate a local tool invocation with the ID needed for its reply.
class _HttpToolCall:
    # Capture a tool invocation and its correlation identifier.
    #
    # @param tool_call_data Native invocation payload received from the HTTP endpoint.
    def __init__(self, tool_call_data):
        self.id = tool_call_data.get("id")
        self.function = _HttpFunction(tool_call_data.get("function", {}))
    # __init__

    # Expose the native message shape expected by tool-mode callers.
    #
    # @param exclude_unset Provider-compatible option accepted by the HTTP response wrapper.
    # @return dict - Provider-shaped record passed into the conversation history.
    def model_dump(self, exclude_unset=True):
        return {
            "id": self.id,
            "function": self.function.model_dump(exclude_unset=exclude_unset),
        }
    # model_dump


# Retain a local assistant message in the shape expected by the tool conversation.
class _HttpMessage:
    # Capture the assistant payload used by the tool conversation.
    #
    # @param message_data Native message payload received from the HTTP endpoint.
    def __init__(self, message_data):
        self.messageData_ = message_data
        self.content = message_data.get("content", "")
        self.tool_calls = [_HttpToolCall(toolCall) for toolCall in message_data.get("tool_calls", [])]
    # __init__

    # Expose the native message shape expected by tool-mode callers.
    #
    # @param exclude_unset Provider-compatible option accepted by the HTTP response wrapper.
    # @return dict - Provider-shaped record passed into the conversation history.
    def model_dump(self, exclude_unset=True):
        return self.messageData_
    # model_dump


# Own communication with the local OpenAI-compatible HTTP endpoint for one case.
class OpenAiHttpAdapter:
    # Initialize the adapter for the configured endpoint and model.
    #
    # @param api_url Local chat completions endpoint.
    # @param model_name Model identifier supplied to the provider.
    def __init__(
        self,
        api_url,
        model_name,
    ):
        self.apiUrl_ = api_url
        self.modelName_ = model_name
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
        requests = importlib.import_module("requests")
        payload = {
            "model": self.modelName_,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.0,
        }
        if response_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_schema["name"],
                    "strict": True,
                    "schema": response_schema["schema"],
                },
            }
        response = requests.post(self.apiUrl_, json=payload, timeout=JSON_HTTP_TIMEOUT)
        response.raise_for_status()
        responseData = response.json()
        self.last_response_metadata = GetOpenAiResponseMetadata(responseData)
        return responseData.get("choices", [{}])[0].get("message", {}).get("content", "")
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
        requests = importlib.import_module("requests")
        payload = {
            "model": self.modelName_,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "messages": messages,
            "tools": tools_schema,
            "tool_choice": "auto",
            "temperature": 0.0,
        }
        response = requests.post(self.apiUrl_, json=payload, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        responseData = response.json()
        self.last_response_metadata = GetOpenAiResponseMetadata(responseData)
        message_data = responseData["choices"][0]["message"]
        return _HttpMessage(message_data)
    # request_tool_turn
