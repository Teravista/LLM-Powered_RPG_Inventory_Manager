from typing import Any


# Read provider metadata from an object or a dictionary.
#
# @param value Value.
# @return dict - Read provider metadata from an object or a dictionary.
def _AsDict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump(exclude_none=True)
    return {}
# _AsDict


# Extract usage and completion metadata from an OpenAI-compatible reply.
#
# @param response Response.
# @return dict - Extract usage and completion metadata from an OpenAI-compatible reply.
def GetOpenAiResponseMetadata(response: Any) -> dict:
    responseData = _AsDict(response)
    choices = responseData.get("choices") or []
    if choices:
        choice = _AsDict(choices[0])
    else:
        choice = {}
    message = _AsDict(choice.get("message"))
    return {
        "response_id": responseData.get("id"),
        "model": responseData.get("model"),
        "created": responseData.get("created"),
        "system_fingerprint": responseData.get("system_fingerprint"),
        "finish_reason": choice.get("finish_reason"),
        "refusal": message.get("refusal"),
        "usage": _AsDict(responseData.get("usage")),
        "raw_choice_metadata": {
            key: value
            for key, value in choice.items()
            if key != "message"
        },
    }
# GetOpenAiResponseMetadata


# Extract usage and completion metadata from an Anthropic reply.
#
# @param response Response.
# @return dict - Extract usage and completion metadata from an Anthropic reply.
def GetAnthropicResponseMetadata(response: Any) -> dict:
    responseData = _AsDict(response)
    return {
        "response_id": responseData.get("id"),
        "model": responseData.get("model"),
        "stop_reason": responseData.get("stop_reason"),
        "stop_sequence": responseData.get("stop_sequence"),
        "usage": _AsDict(responseData.get("usage")),
        "raw_response_metadata": {
            key: value
            for key, value in responseData.items()
            if key != "content"
        },
    }
# GetAnthropicResponseMetadata
