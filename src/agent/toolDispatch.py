import copy
import json

from src.dnd.dndRuleCatalog import LookupDndReference, SearchLocalDndReference


TOOL_READ_NAMES = {
    "GetAllEntities",
    "GetInventory",
    "GetItemDetails",
    "GetEntity",
    "ListItems",
    "GetItemQuantity",
    "HasItem",
    "GetAllPlayers",
    "GetAllNPCs",
    "SearchLocalDndReference",
    "LookupDndReference",
}


DND_REFERENCE_TOOLS = {
    "SearchLocalDndReference": SearchLocalDndReference,
    "LookupDndReference": LookupDndReference,
}


TOOL_BATCH_ROLLBACK_MESSAGE = (
    "One or more tool calls in your previous response failed. The entire tool-call batch "
    "was rolled back, so none of its storage changes were applied. Review every returned "
    "tool outcome, then read the current storage state with GetAllEntities or GetInventory "
    "before retrying or deciding your next action."
)


TOOL_INSPECT_READ_REQUIRED_MESSAGE = (
    "Inspection is not complete because GetAllEntities has not succeeded yet. Read current "
    "storage with GetAllEntities, then inspect every relevant inventory before returning your inspection."
)


# Read the tool name from either provider call format.
#
# @param toolCall Native invocation requested by the model.
# @return value - Get tool call name.
def GetToolCallName(toolCall):
    if isinstance(toolCall, dict):
        return toolCall.get("name") or toolCall.get("function", {}).get("name")
    return getattr(toolCall, "name", None) or getattr(getattr(toolCall, "function", None), "name", None)
# GetToolCallName


# Read the raw arguments from either provider call format.
#
# @param toolCall Native invocation requested by the model.
# @return value - Get tool call arguments.
def GetToolCallArguments(toolCall):
    if isinstance(toolCall, dict):
        return toolCall.get("input", toolCall.get("function", {}).get("arguments", {}))
    if hasattr(toolCall, "input"):
        return toolCall.input
    return getattr(getattr(toolCall, "function", None), "arguments", {})
# GetToolCallArguments


# Read the call identifier used to associate a reply.
#
# @param toolCall Native invocation requested by the model.
# @return value - Get tool call id.
def GetToolCallId(toolCall):
    if isinstance(toolCall, dict):
        return toolCall.get("id")
    return getattr(toolCall, "id", None)
# GetToolCallId


# Format a compact result for the modern tool loop.
#
# @param result Result.
# @return value - Serialize tool result.
def SerializeToolResult(result):
    if isinstance(result, dict) and result.get("success") is True:
        result = {
            key: value
            for key, value in result.items()
            if key not in {"code", "message"}
        }
    if isinstance(result, (dict, list)):
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    if result is not None:
        return str(result)
    else:
        return "Action completed successfully"
# SerializeToolResult


# Read the tool name declared by a model-facing schema.
#
# @param toolSchema One tool definition as seen by the provider.
# @return value - Get tool schema name.
def GetToolSchemaName(toolSchema):
    if not isinstance(toolSchema, dict):
        return None
    return toolSchema.get("name") or toolSchema.get("function", {}).get("name")
# GetToolSchemaName


# Expose the storage and reference reads available during inspection.
#
# @param toolsSchema Tool definitions in the selected provider's format.
# @return value - Get read only tool schema.
def GetReadOnlyToolSchema(toolsSchema):
    return [tool for tool in toolsSchema if GetToolSchemaName(tool) in TOOL_READ_NAMES]
# GetReadOnlyToolSchema


# Include D&D guidance only when the reference tools are attached.
#
# @param toolsSchema Tool definitions in the selected provider's format.
# @param promptCatalog Prompt text resolved before executing the case.
# @return value - D&D lookup guidance is included only when the D&D tools are attached.
def GetToolModeSystemPrompt(
    toolsSchema,
    promptCatalog,
):
    """D&D lookup guidance is included only when the D&D tools are attached."""
    toolNames = {
        tool.get("name") or tool.get("function", {}).get("name")
        for tool in toolsSchema
    }
    return promptCatalog.GetPrompt(
        "SYSTEM_PROMPT_TOOL_MODE",
        includeDndTools="SearchLocalDndReference" in toolNames,
    )
# GetToolModeSystemPrompt


# Make a model-visible failure result.
#
# @param code Code.
# @param message Message.
# @return value - Tool error.
def ToolError(
    code,
    message,
):
    return {"success": False, "code": code, "message": message}
# ToolError


# Dispatch one validated call against the working inventory.
#
# @param storageSystem Inventory storage owned by this case.
# @param toolName Tool identifier in the selected model-facing schema.
# @param rawArguments Arguments returned by the model as an object or JSON text.
# @param allowedToolNames Optional set of tools allowed during the current phase.
# @return tuple - Structured tool result and failure flag.
def _ExecuteStorageTool(
    storageSystem,
    toolName,
    rawArguments,
    allowedToolNames=None,
):
    try:
        if isinstance(rawArguments, str):
            args = json.loads(rawArguments)
        else:
            args = rawArguments
    except (json.JSONDecodeError, TypeError) as error:
        return ToolError("invalid_tool_arguments", f"Tool arguments are not valid JSON: {error}"), True

    if not isinstance(args, dict):
        return ToolError("invalid_tool_arguments", "Tool arguments must be a JSON object."), True
    if allowedToolNames is not None and toolName not in allowedToolNames:
        return ToolError("tool_not_allowed", f"Tool '{toolName}' is not allowed in this phase."), True
    if not isinstance(toolName, str) or not toolName:
        return ToolError("unknown_tool", f"Tool '{toolName}' does not exist."), True

    dndHandler = DND_REFERENCE_TOOLS.get(toolName)
    if dndHandler is not None:
        try:
            result = dndHandler(**args)
        except Exception as error:
            return ToolError("tool_exception", f"Tool '{toolName}' failed: {error}"), True
        result = copy.deepcopy(result)
        failed = isinstance(result, dict) and result.get("success") is False
        return result, failed

    if not hasattr(storageSystem, toolName):
        return ToolError("unknown_tool", f"Tool '{toolName}' does not exist."), True

    try:
        result = getattr(storageSystem, toolName)(**args)
    except Exception as error:
        return ToolError("tool_exception", f"Tool '{toolName}' failed: {error}"), True

    result = copy.deepcopy(result)
    failed = isinstance(result, dict) and result.get("success") is False
    return result, failed
# _ExecuteStorageTool


# Apply calls in order and restore the previous staged state if any call fails.
#
# @param storageSystem Inventory storage owned by this case.
# @param toolCalls Ordered tool invocations from a provider response.
# @param allowedToolNames Optional set of tools allowed during the current phase.
# @return tuple - Ordered outcomes and whether the batch rolled back.
def ExecuteToolCallBatch(
    storageSystem,
    toolCalls,
    allowedToolNames=None,
):
    stateBeforeBatch = storageSystem.GetStateJson()
    outcomes = []
    batchFailed = False

    for toolCall in toolCalls:
        toolName = GetToolCallName(toolCall)
        result, failed = _ExecuteStorageTool(
            storageSystem,
            toolName,
            GetToolCallArguments(toolCall),
            allowedToolNames=allowedToolNames,
        )
        outcomes.append({
            "tool_call": toolCall,
            "name": toolName,
            "result": result,
        })
        batchFailed = batchFailed or failed

    if batchFailed:
        storageSystem.LoadState(stateBeforeBatch)
        for outcome in outcomes:
            outcome["model_result"] = {
                "batch_committed": False,
                "message": TOOL_BATCH_ROLLBACK_MESSAGE,
                "tool_outcome": outcome["result"],
            }
    else:
        for outcome in outcomes:
            outcome["model_result"] = outcome["result"]

    return outcomes, batchFailed
# ExecuteToolCallBatch
