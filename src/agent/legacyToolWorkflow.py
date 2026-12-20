import json
import time

from .executionTelemetry import EmptyResponseTermination, NewToolExecutionTelemetry, RecordResponse, ResponseWasTruncated
from .requestPolicy import CallWithRetries
from .toolDispatch import DND_REFERENCE_TOOLS, GetToolCallArguments, GetToolCallId, GetToolCallName, GetToolModeSystemPrompt, ToolError


LEGACY_UNPHASED_MAX_ITERATIONS = 70


LEGACY_PHASELESS_PROMPT_VERSION = 7


LEGACY_PHASELESS_STORAGE_TOOL_VERSION = 7


# Choose the prompt used for historical tool runs.
#
# @param toolsSchema Tool definitions in the selected provider's format.
# @param promptCatalog Prompt text resolved before executing the case.
# @return value - Get legacy tool mode system prompt.
def _GetLegacyToolModeSystemPrompt(
    toolsSchema,
    promptCatalog,
):
    if promptCatalog.version < LEGACY_PHASELESS_PROMPT_VERSION:
        return GetToolModeSystemPrompt(toolsSchema, promptCatalog)
    toolNames = {
        tool.get("name") or tool.get("function", {}).get("name")
        for tool in toolsSchema
    }
    prompt = (
        "Use the provided tools to interact with the StorageSystem based on the Event. "
        "Read current storage as needed, then call mutation tools to reflect every valid inventory change. "
        "If the event is impossible, do not mutate storage and reply with the reason. "
        "When transferring an item, remove it from the giver and add it to the receiver without duplicating it. "
        "Continue using tools until storage reflects the event, then finish with a concise nonempty response without tool calls."
    )
    if "SearchLocalDndReference" in toolNames:
        prompt += promptCatalog.GetPrompt("DND_LOOKUP_ENFORCEMENT")
        prompt += promptCatalog.GetPrompt("DND_REFERENCE_GUIDANCE")
    return prompt
# _GetLegacyToolModeSystemPrompt


# Replay the historical unphased workflow with immediate mutations.
#
# @param adapter Provider adapter scoped to this case.
# @param storageSystem Inventory storage owned by this case.
# @param eventText Scenario event supplied to the model.
# @param systemPrompt System instructions for the model request.
# @param toolsSchema Tool definitions in the selected provider's format.
# @param promptCatalog Prompt text resolved before executing the case.
# @return tuple - Error or None, diagnostic text, and archived execution telemetry.
def RunLegacyToolWorkflow(
    adapter,
    storageSystem,
    eventText,
    systemPrompt,
    toolsSchema,
    promptCatalog,
):
    """Legacy unphased tool-mode execution for archived schemas below ST7.

    The model loops freely calling tools until it returns a content-only
    response. Mutations commit directly to storage in call order; a failed call
    does not roll anything back. This reproduces pre-V7 behavior for
    version-ablation runs.
    """
    systemPrompt += "\n\n" + _GetLegacyToolModeSystemPrompt(toolsSchema, promptCatalog)
    executionTelemetry = NewToolExecutionTelemetry()
    executionTelemetry["staged_state_committed"] = True
    aiReasoning = ""
    try:
        userPromptTemplate = promptCatalog.GetPrompt("TOOL_MODE_USER_PROMPT_TEMPLATE")
    except ValueError:
        userPromptTemplate = "Event: {event}"
    userPrompt = userPromptTemplate.format(event=eventText)
    messages = [{"role": "user", "content": userPrompt}]

    for turn in range(LEGACY_UNPHASED_MAX_ITERATIONS):
        print(f"  -> Legacy tool loop, turn {turn + 1}... ", end="", flush=True)
        turnStart = time.time()
        responseMessage, error = CallWithRetries(
            lambda: adapter.request_tool_turn(systemPrompt, messages, toolsSchema),
            f"Legacy tool loop, turn {turn + 1}",
            executionTelemetry=executionTelemetry,
            maxModelRequests=LEGACY_UNPHASED_MAX_ITERATIONS,
        )
        print(f"took {time.time() - turnStart:.2f}s")
        if error:
            executionTelemetry["termination"] = "error"
            return f"API Error during legacy tool loop: {error}", aiReasoning, executionTelemetry
        if ResponseWasTruncated(adapter):
            executionTelemetry["termination"] = "length_limit_reached"
            return "Legacy tool loop reached the provider length limit.", aiReasoning, executionTelemetry

        content = getattr(responseMessage, "content", None) or ""
        toolCalls = getattr(responseMessage, "tool_calls", None) or []
        aiReasoning += f"--- Legacy Tool Loop: Turn {turn + 1} ---\n{content}\n\n"
        emptyResponse = RecordResponse(executionTelemetry, adapter, time.time() - turnStart, content, toolCalls)
        messages.append(responseMessage.model_dump(exclude_unset=True))

        if not toolCalls:
            executionTelemetry["termination"] = "model_completed"
            return None, aiReasoning, executionTelemetry
        if emptyResponse:
            executionTelemetry["termination"] = EmptyResponseTermination(adapter)
            return "Legacy tool loop returned an empty response.", aiReasoning, executionTelemetry

        # Legacy semantics: each call commits directly; failures do not roll back.
        for toolCall in toolCalls:
            toolName = GetToolCallName(toolCall)
            rawArguments = GetToolCallArguments(toolCall)
            try:
                if isinstance(rawArguments, str):
                    args = json.loads(rawArguments)
                else:
                    args = rawArguments
            except (json.JSONDecodeError, TypeError) as error:
                args = None
                result = ToolError("invalid_tool_arguments", f"Tool arguments are not valid JSON: {error}")
            if args is not None:
                args = _UpdateLegacyToolArguments(toolName, args)
                dndHandler = DND_REFERENCE_TOOLS.get(toolName)
                if dndHandler is not None:
                    try:
                        result = dndHandler(**args)
                    except Exception as error:
                        result = ToolError("tool_exception", f"Tool '{toolName}' failed: {error}")
                elif hasattr(storageSystem, toolName):
                    try:
                        result = getattr(storageSystem, toolName)(**args)
                    except Exception as error:
                        result = ToolError("tool_exception", f"Tool '{toolName}' failed: {error}")
                else:
                    result = ToolError("unknown_tool", f"Tool '{toolName}' does not exist.")
            messages.append({
                "role": "tool",
                "tool_call_id": GetToolCallId(toolCall),
                "content": json.dumps(result),
            })

    executionTelemetry["termination"] = "max_turns"
    return "Legacy tool loop reached the model iteration limit.", aiReasoning, executionTelemetry
# RunLegacyToolWorkflow


# Translate archived tool argument names into the current storage signature.
#
# @param toolName Tool identifier in the selected model-facing schema.
# @param args Args.
# @return value - Update legacy tool arguments.
def _UpdateLegacyToolArguments(
    toolName,
    args,
):
    if not isinstance(args, dict):
        return args
    args = dict(args)
    entityTypeMap = {"players": "player", "NPCs": "npc"}
    if isinstance(args.get("entityType"), str) and args["entityType"] in entityTypeMap:
        args["entityType"] = entityTypeMap[args["entityType"]]
    if toolName == "GetPlayerInventory" and "player_id" in args and "entityId" not in args:
        args["entityId"] = args.pop("player_id")
    if toolName == "GetNPCInventory" and "npc_id" in args and "entityId" not in args:
        args["entityId"] = args.pop("npc_id")
    # v1 AddEntity had no entityName; current storage requires one.
    if toolName == "AddEntity" and "entityName" not in args:
        args["entityName"] = args.get("entityId")
    return args
# _UpdateLegacyToolArguments
