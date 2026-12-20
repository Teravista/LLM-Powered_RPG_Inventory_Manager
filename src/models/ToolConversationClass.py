import json
from dataclasses import dataclass
from typing import Any


# The workflow uses the same response fields regardless of the provider's message format.
@dataclass(frozen=True)
class ToolTurn:
    content: str | None
    calls: list[Any]
    transcript: str


# A serialized tool reply with the call identity needed by the provider.
@dataclass(frozen=True)
class ToolReply:
    callId: str | None
    name: str
    content: str


# Own the native message history for one phase of a modern tool workflow.
class ToolConversation:
    # Begin a conversation using the selected provider's system message convention.
    #
    # @param systemPrompt System instructions for this phase.
    # @param userPrompt First user message for this phase.
    # @param useAnthropicFormat Whether the adapter expects Anthropic message blocks.
    def __init__(
        self,
        systemPrompt: str,
        userPrompt: str,
        useAnthropicFormat: bool,
    ) -> None:
        self.systemPrompt_ = systemPrompt
        self.useAnthropicFormat_ = useAnthropicFormat
        self.messages_ = []
        if not useAnthropicFormat:
            self.messages_.append({"role": "system", "content": systemPrompt})
        self.AddUserMessage(userPrompt)
    # __init__

    # Send the current phase history using the existing adapter request API.
    #
    # @param adapter Adapter scoped to the current case.
    # @param toolsSchema Model-visible definitions allowed for this request.
    # @return Any - Native provider response.
    def RequestTurn(
        self,
        adapter: Any,
        toolsSchema: list[dict],
    ) -> Any:
        return adapter.request_tool_turn(self.systemPrompt_, self.messages_, toolsSchema)
    # RequestTurn

    # Retain the native assistant message and describe it for the workflow.
    #
    # @param response Native reply from the adapter.
    # @param turnLabel Existing diagnostic label for the phase and turn.
    # @return ToolTurn - Text, tool calls, and a diagnostic transcript.
    def RecordAssistantTurn(
        self,
        response: Any,
        turnLabel: str,
    ) -> ToolTurn:
        transcript = f"\n--- Tool Phase: {turnLabel} ---\n"

        if self.useAnthropicFormat_:
            self.messages_.append({"role": "assistant", "content": response.content})
            calls = [block for block in response.content if block.type == "tool_use"]
            textBlocks = [block.text for block in response.content if block.type == "text"]
            transcript += "".join(f"Thought: {text}\n" for text in textBlocks)
            return ToolTurn("".join(textBlocks), calls, transcript)

        message = response.model_dump(exclude_unset=True)
        self.messages_.append(message)
        transcript += json.dumps(message, indent=2) + "\n"
        return ToolTurn(getattr(response, "content", None), getattr(response, "tool_calls", None) or [], transcript)
    # RecordAssistantTurn

    # Append a user instruction such as the remaining request budget.
    #
    # @param content Text to include with the next request.
    def AddUserMessage(self, content: str) -> None:
        self.messages_.append({"role": "user", "content": content})
    # AddUserMessage

    # Append all replies in call order and encode rollback feedback for the provider.
    #
    # @param replies Results from the staged tool batch.
    # @param rollbackMessage Recovery instruction, or None when all calls succeeded.
    def AddToolReplies(
        self,
        replies: list[ToolReply],
        rollbackMessage: str | None,
    ) -> None:
        if self.useAnthropicFormat_:
            blocks = []
            for reply in replies:
                block = {"type": "tool_result", "tool_use_id": reply.callId, "content": reply.content}
                if rollbackMessage is not None:
                    block["is_error"] = True
                blocks.append(block)
            if rollbackMessage is not None:
                blocks.append({"type": "text", "text": rollbackMessage})
            self.messages_.append({"role": "user", "content": blocks})
            return

        for reply in replies:
            self.messages_.append({
                "role": "tool", "tool_call_id": reply.callId, "name": reply.name, "content": reply.content,
            })
        if rollbackMessage is not None:
            self.AddUserMessage(rollbackMessage)
    # AddToolReplies
