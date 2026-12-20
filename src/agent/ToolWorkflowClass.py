import json
import time
from typing import Any

from src.models.ToolConversationClass import ToolConversation, ToolReply, ToolTurn
from src.configuration.PromptCatalogClass import PromptCatalog
from src.storage.StorageSystemClass import StorageSystem

from .executionTelemetry import (
    EmptyResponseTermination, NewToolExecutionTelemetry, RecordResponse, RecordToolBatch, ResponseWasTruncated,
)
from .legacyToolWorkflow import LEGACY_UNPHASED_MAX_ITERATIONS
from .requestPolicy import CallWithRetries
from .toolDispatch import (
    TOOL_BATCH_ROLLBACK_MESSAGE,
    TOOL_INSPECT_READ_REQUIRED_MESSAGE,
    TOOL_READ_NAMES,
    ExecuteToolCallBatch,
    GetReadOnlyToolSchema,
    GetToolCallId,
    GetToolModeSystemPrompt,
    GetToolSchemaName,
    SerializeToolResult,
)


TOOL_INSPECT_MAX_ITERATIONS = 10
TOOL_PLAN_MAX_ITERATIONS = 10
FIRST_TOOL_REFERENCE_PLAN_VERSION = 23
FIRST_EXPLICIT_EVENT_DECISION_VERSION = 24
FIRST_TOOL_REFERENCE_AUDIT_VERSION = 25
TOOL_AUDIT_ROUNDS = 1
TOOL_TOTAL_MAX_ITERATIONS = 70


# Own the staged inventory, diagnostics, and phase sequence for one tool-mode event.
class ToolWorkflow:
    # Prepare the event's execution resources. Stage storage when Run starts.
    #
    # @param adapter Provider adapter scoped to this case.
    # @param promptCatalog Resolved run prompts used throughout the event.
    # @param useAnthropicFormat Whether to use Anthropic conversation blocks.
    def __init__(
        self,
        adapter: Any,
        promptCatalog: PromptCatalog,
        useAnthropicFormat: bool,
    ) -> None:
        self.adapter_ = adapter
        self.promptCatalog_ = promptCatalog
        self.useAnthropicFormat_ = useAnthropicFormat
        self.telemetry_ = NewToolExecutionTelemetry()
        self.reasoning_ = ""
    # __init__

    # Inspect, plan, audit, and execute an inventory event within one request budget.
    #
    # @param storageSystem Original inventory published only after complete execution.
    # @param eventText Scenario event supplied to the model.
    # @param toolsSchema Resolved provider-native inventory and reference tool definitions.
    # @param systemPrompt Base instructions for this event.
    # @return tuple - Error text or None, diagnostic transcript, and execution counters.
    def Run(
        self,
        storageSystem: StorageSystem,
        eventText: str,
        toolsSchema: list[dict],
        systemPrompt: str,
    ) -> tuple:
        systemPrompt += "\n\n" + GetToolModeSystemPrompt(toolsSchema, self.promptCatalog_)
        stagedStorage = StorageSystem(storageSystem.GetStateJson())
        readTools = GetReadOnlyToolSchema(toolsSchema)

        # Require an inventory read before accepting the model's inspection.
        inspection, error = self._Inspect(systemPrompt, eventText, stagedStorage, readTools)
        if error is not None:
            return error, self.reasoning_, self.telemetry_

        self.telemetry_["phase_artifacts"]["inspection"] = inspection
        toolDefinitions = json.dumps(toolsSchema, ensure_ascii=False, separators=(",", ":"))
        plan, error = self._Plan(systemPrompt, eventText, inspection, stagedStorage, readTools, toolDefinitions)
        if error is not None:
            return error, self.reasoning_, self.telemetry_
        self.telemetry_["phase_artifacts"]["plan"] = plan

        auditedPlan, error = self._Audit(systemPrompt, eventText, inspection, plan, toolDefinitions)
        if error is not None:
            return error, self.reasoning_, self.telemetry_
        self.telemetry_["phase_artifacts"]["audited_plan"] = auditedPlan

        # Only successful completion of execution publishes the staged inventory.
        error = self._Execute(systemPrompt, eventText, auditedPlan, storageSystem, stagedStorage, toolsSchema)
        return error, self.reasoning_, self.telemetry_
    # Run

    # Inspect the inventory with read-only tools and return the completed inspection.
    #
    # @param systemPrompt Instructions shared by inspection and execution.
    # @param eventText Scenario event supplied to the model.
    # @param stagedStorage Working inventory exposed to the read tools.
    # @param readTools Provider-native definitions for the available getters.
    # @return tuple - Inspection text and an error message if the phase failed.
    def _Inspect(
        self,
        systemPrompt: str,
        eventText: str,
        stagedStorage: StorageSystem,
        readTools: list[dict],
    ) -> tuple:
        prompt = self.promptCatalog_.GetPrompt("TOOL_MODE_INSPECT_PROMPT_TEMPLATE").format(event=eventText)
        prompt += GetPhaseBudgetNotice("inspect", TOOL_INSPECT_MAX_ITERATIONS, 0, self.telemetry_)
        conversation = ToolConversation(systemPrompt, prompt, self.useAnthropicFormat_)
        hasInventoryRead = False

        for turnNumber in range(1, TOOL_INSPECT_MAX_ITERATIONS + 1):
            turn, error, empty = self._RequestTurn(
                conversation, readTools, "inspect", f"turn {turnNumber}", f"Inspect, Turn {turnNumber}",
            )
            if error is not None:
                return "", error
            if not turn.calls:
                if empty:
                    self.telemetry_["termination"] = EmptyResponseTermination(self.adapter_)
                    return "", "Tool phase 'inspect' returned no content."
                if hasInventoryRead:
                    return turn.content or "", None

                conversation.AddUserMessage(TOOL_INSPECT_READ_REQUIRED_MESSAGE)
                conversation.AddUserMessage(GetPhaseBudgetUpdate("inspect", TOOL_INSPECT_MAX_ITERATIONS, self.telemetry_))
                self.reasoning_ += TOOL_INSPECT_READ_REQUIRED_MESSAGE + "\n"
                continue

            # Process read results in the order the model requested them.
            outcomes, _ = self._ApplyToolCalls(conversation, stagedStorage, turn.calls, TOOL_READ_NAMES)
            if any(
                outcome["name"] == "GetAllEntities"
                and isinstance(outcome["result"], dict)
                and outcome["result"].get("success") is True
                for outcome in outcomes
            ):
                hasInventoryRead = True
            conversation.AddUserMessage(GetPhaseBudgetUpdate("inspect", TOOL_INSPECT_MAX_ITERATIONS, self.telemetry_))

            # Keep the extra budget text present in historical OpenAI-compatible traces.
            if not self.useAnthropicFormat_:
                conversation.AddUserMessage(GetPhaseBudgetUpdate("legacy", LEGACY_UNPHASED_MAX_ITERATIONS, self.telemetry_))

        self.telemetry_["termination"] = "max_turns"
        return "", "Tool phase 'inspect' exceeded its turn limit."
    # _Inspect

    # Build a plan with the full tool reference and allow optional reads against staged storage.
    #
    # @param systemPrompt Inventory rules used throughout the event.
    # @param eventText Scenario to plan in event order.
    # @param inspection Facts already collected from storage.
    # @param stagedStorage Current inventory available to planning getters.
    # @param readTools Getters available to the planning phase.
    # @param toolDefinitions Full tool reference shared with the audit.
    # @return tuple - Completed plan and an optional error.
    def _Plan(
        self,
        systemPrompt: str,
        eventText: str,
        inspection: str,
        stagedStorage: StorageSystem,
        readTools: list[dict],
        toolDefinitions: str,
    ) -> tuple[str, str | None]:
        template = self.promptCatalog_.GetPrompt("TOOL_MODE_PLAN_PROMPT_TEMPLATE")

        # Archived benchmarks planned in one text-only request.
        if self.promptCatalog_.version < FIRST_TOOL_REFERENCE_PLAN_VERSION:
            prompt = template.format(event=eventText, inspection=inspection)
            prompt += GetPhaseBudgetNotice("plan", 1, 0, self.telemetry_)
            return self._RequestTextPhase(systemPrompt, prompt, "plan", "Plan")

        prompt = template.format(
            event=eventText, inspection=inspection, tool_definitions=toolDefinitions,
        )
        prompt += GetPhaseBudgetNotice("plan", TOOL_PLAN_MAX_ITERATIONS, 0, self.telemetry_)
        conversation = ToolConversation(systemPrompt, prompt, self.useAnthropicFormat_)
        allowedNames = {GetToolSchemaName(tool) for tool in readTools}

        for turnNumber in range(1, TOOL_PLAN_MAX_ITERATIONS + 1):
            turn, error, empty = self._RequestTurn(
                conversation, readTools, "plan", f"turn {turnNumber}", f"Plan, Turn {turnNumber}",
            )
            if error is not None:
                return "", error
            if not turn.calls:
                if empty:
                    self.telemetry_["termination"] = EmptyResponseTermination(self.adapter_)
                    return "", "Tool phase 'plan' returned no content."
                return turn.content or "", None

            # Enforce the advertised getters even if a provider returns an unlisted call.
            self._ApplyToolCalls(conversation, stagedStorage, turn.calls, allowedNames)
            conversation.AddUserMessage(GetPhaseBudgetUpdate("plan", TOOL_PLAN_MAX_ITERATIONS, self.telemetry_))

        self.telemetry_["termination"] = "max_turns"
        return "", "Tool phase 'plan' exceeded its turn limit."
    # _Plan

    # Audit the proposed operations before handing them to execution.
    #
    # @param systemPrompt Inventory rules used throughout the event.
    # @param eventText Scenario used to check the plan for completeness.
    # @param inspection Facts collected from storage.
    # @param candidatePlan Proposed execution steps to audit.
    # @param toolDefinitions Same provider-native tool reference supplied to the planner.
    # @return tuple - Audited plan and an optional error.
    def _Audit(
        self,
        systemPrompt: str,
        eventText: str,
        inspection: str,
        candidatePlan: str,
        toolDefinitions: str,
    ) -> tuple[str, str | None]:
        for auditRound in range(1, TOOL_AUDIT_ROUNDS + 1):
            phase = f"audit_{auditRound}"
            prompt = self.promptCatalog_.GetPrompt("TOOL_MODE_AUDIT_PROMPT_TEMPLATE").format(
                event=eventText, inspection=inspection, candidate_plan=candidatePlan, tool_definitions=toolDefinitions,
            )
            prompt += GetPhaseBudgetNotice(phase, TOOL_AUDIT_ROUNDS, auditRound - 1, self.telemetry_)
            auditReply, error = self._RequestTextPhase(systemPrompt, prompt, phase, f"Audit {auditRound}")
            if error is not None:
                return "", error
            # Approval keeps the planner's exact operations and arguments for execution.
            if self.promptCatalog_.version >= FIRST_TOOL_REFERENCE_AUDIT_VERSION and auditReply.strip() == "APPROVE":
                continue
            candidatePlan = auditReply
        return candidatePlan, None
    # _Audit

    # Request a text-only phase and record its result under the shared request budget.
    #
    # @param systemPrompt Inventory rules supplied to the model.
    # @param prompt Formatted instructions for the phase.
    # @param phase Key for response telemetry.
    # @param transcriptLabel Phase label used in the case log.
    # @return tuple - Response text and an optional error.
    def _RequestTextPhase(
        self,
        systemPrompt: str,
        prompt: str,
        phase: str,
        transcriptLabel: str,
    ) -> tuple[str, str | None]:
        print(f"  -> Tool phase {phase}... ", end="", flush=True)
        started = time.time()
        response, error = CallWithRetries(
            lambda: self.adapter_.request_json(systemPrompt, prompt),
            f"Tool phase {phase}",
            executionTelemetry=self.telemetry_,
            maxModelRequests=TOOL_TOTAL_MAX_ITERATIONS,
        )
        duration = time.time() - started
        print(f"took {duration:.2f}s")
        if error:
            self.telemetry_["termination"] = "error"
            return "", f"API Error during tool phase '{phase}': {error}"

        empty = RecordResponse(self.telemetry_, self.adapter_, duration, response, [])
        self.telemetry_["responses"][-1]["phase"] = phase
        self.reasoning_ += f"--- Tool Phase: {transcriptLabel} ---\n{response or ''}\n\n"
        if ResponseWasTruncated(self.adapter_):
            self.telemetry_["termination"] = "length_limit_reached"
            return "", f"Tool phase '{phase}' reached the provider length limit."
        if empty:
            self.telemetry_["termination"] = EmptyResponseTermination(self.adapter_)
            return "", f"Tool phase '{phase}' returned no content."
        return response, None
    # _RequestTextPhase

    # Run the audited operations on staged storage and publish the completed event.
    #
    # @param systemPrompt Instructions shared by inspection and execution.
    # @param eventText Scenario event supplied to the model.
    # @param auditedPlan Final operation plan selected by the audit.
    # @param storageSystem Original inventory to update after completion.
    # @param stagedStorage Working inventory that can be discarded on failure.
    # @param toolsSchema Provider-native definitions used by this phase.
    # @return str - Execution error when the staged event cannot be committed.
    # @return None - The event was committed or rolled back for inventory scoring.
    def _Execute(
        self,
        systemPrompt: str,
        eventText: str,
        auditedPlan: str,
        storageSystem: StorageSystem,
        stagedStorage: StorageSystem,
        toolsSchema: list[dict],
    ) -> str | None:
        prompt = self.promptCatalog_.GetPrompt("TOOL_MODE_EXECUTE_PROMPT_TEMPLATE").format(
            event=eventText, audited_plan=auditedPlan,
        )
        prompt += GetPhaseBudgetNotice("execute", TOOL_TOTAL_MAX_ITERATIONS, 0, self.telemetry_)
        conversation = ToolConversation(systemPrompt, prompt, self.useAnthropicFormat_)
        executionTools = {GetToolSchemaName(tool) for tool in toolsSchema}

        while self.telemetry_["model_requests"] < TOOL_TOTAL_MAX_ITERATIONS:
            turnNumber = self.telemetry_["iterations"] + 1
            turn, error, empty = self._RequestTurn(
                conversation, toolsSchema, "execute", f"iteration {turnNumber}", f"Execute, Iteration {turnNumber}",
            )
            if error is not None:
                return error
            if not turn.calls:
                if empty:
                    self.telemetry_["termination"] = EmptyResponseTermination(self.adapter_)
                    return "Tool phase 'execute' returned no content."

                return self._FinishEvent(turn.content or "", storageSystem, stagedStorage)

            outcomes, batchFailed = self._ApplyToolCalls(conversation, stagedStorage, turn.calls, executionTools)
            if batchFailed and stagedStorage.state != storageSystem.state:
                # Dispatch has restored the start of this batch. Any remaining differences
                # are earlier turns' work. Discard those too if this batch included a write.
                if any(outcome["name"] not in TOOL_READ_NAMES for outcome in outcomes):
                    failed = next(
                        outcome for outcome in outcomes
                        if isinstance(outcome["result"], dict) and outcome["result"].get("success") is False
                    )
                    result = failed["result"]
                    self.telemetry_["termination"] = "event_rolled_back"
                    self.telemetry_["event_rollback"] = {
                        "reason": "failed_write_batch", "tool": failed["name"], "code": result["code"],
                    }
                    self.reasoning_ += f"Event rolled back after {failed['name']} failed: {result['message']}\n"
                    return None
            conversation.AddUserMessage(GetPhaseBudgetUpdate("execute", TOOL_TOTAL_MAX_ITERATIONS, self.telemetry_))

        self.telemetry_["termination"] = "max_turns"
        return "Tool phase 'execute' reached the model iteration limit."
    # _Execute

    # Publish a completed event once, or discard the private working inventory.
    #
    # @param completion Final execution reply with the model's decision.
    # @param storageSystem Live inventory, still holding the original IDs.
    # @param stagedStorage Working inventory containing the successful tool calls.
    # @return str - Failure diagnostic if a required decision is missing or invalid.
    # @return None - The event reached a valid terminal decision.
    def _FinishEvent(
        self,
        completion: str,
        storageSystem: StorageSystem,
        stagedStorage: StorageSystem,
    ) -> str | None:
        self.telemetry_["phase_artifacts"]["execution_completion"] = completion
        if self.promptCatalog_.version >= FIRST_EXPLICIT_EVENT_DECISION_VERSION:
            decision = completion.partition("\n")[0].strip()
            if decision == "ROLLBACK":
                self.telemetry_["termination"] = "event_rolled_back"
                self.telemetry_["event_rollback"] = {"reason": "model_requested"}
                return None
            if decision != "COMMIT":
                self.telemetry_["termination"] = "invalid_event_decision"
                return "Tool execution ended without a valid COMMIT or ROLLBACK decision. No changes were saved."

        storageSystem.LoadState(stagedStorage.GetStateJson())
        self.telemetry_["staged_state_committed"] = True
        self.telemetry_["termination"] = "model_completed"
        return None
    # _FinishEvent

    # Send a tool turn, record the native response, and reject a truncated reply.
    #
    # @param conversation Message history for the current phase.
    # @param toolsSchema Definitions exposed to the provider for this request.
    # @param phase Phase key included in the benchmark telemetry.
    # @param requestLabel Turn label used for progress and retries.
    # @param transcriptLabel Phase and turn label kept in the diagnostic output.
    # @return tuple - Parsed turn, error when unsuccessful, and empty-response flag.
    def _RequestTurn(
        self,
        conversation: ToolConversation,
        toolsSchema: list[dict],
        phase: str,
        requestLabel: str,
        transcriptLabel: str,
    ) -> tuple[ToolTurn | None, str | None, bool]:
        label = f"Tool phase {phase}, {requestLabel}"
        print(f"  -> {label}... ", end="", flush=True)
        started = time.time()
        response, error = CallWithRetries(
            lambda: conversation.RequestTurn(self.adapter_, toolsSchema),
            label,
            executionTelemetry=self.telemetry_,
            maxModelRequests=TOOL_TOTAL_MAX_ITERATIONS,
        )
        if error:
            self.telemetry_["termination"] = "error"
            return None, error, False

        duration = time.time() - started
        print(f"took {duration:.2f}s")
        turn = conversation.RecordAssistantTurn(response, transcriptLabel)
        self.reasoning_ += turn.transcript
        empty = RecordResponse(self.telemetry_, self.adapter_, duration, turn.content, turn.calls)
        self.telemetry_["responses"][-1]["phase"] = phase
        if ResponseWasTruncated(self.adapter_):
            self.telemetry_["termination"] = "length_limit_reached"
            return turn, f"Tool phase '{phase}' reached the provider length limit.", empty
        return turn, None, empty
    # _RequestTurn

    # Apply a batch to staged storage and append provider-native tool replies.
    #
    # @param conversation Message history that will receive the replies.
    # @param stagedStorage Working inventory, restored by dispatch on a failed call.
    # @param calls Native tool calls from one assistant response.
    # @param allowedToolNames Tool names permitted in this phase.
    # @return tuple - Ordered call outcomes and whether dispatch rolled back the batch.
    def _ApplyToolCalls(
        self,
        conversation: ToolConversation,
        stagedStorage: StorageSystem,
        calls: list[Any],
        allowedToolNames: set[str],
    ) -> tuple[list[dict], bool]:
        outcomes, batchFailed = ExecuteToolCallBatch(stagedStorage, calls, allowedToolNames=allowedToolNames)
        RecordToolBatch(self.telemetry_, batchFailed)

        replies = []
        for outcome in outcomes:
            name = outcome["name"]
            content = SerializeToolResult(outcome["model_result"])
            self.reasoning_ += f"Tool output [{name}]: {content}\n"
            replies.append(ToolReply(GetToolCallId(outcome["tool_call"]), name, content))
        rollbackMessage = None
        if batchFailed:
            rollbackMessage = TOOL_BATCH_ROLLBACK_MESSAGE
        conversation.AddToolReplies(replies, rollbackMessage)
        return outcomes, batchFailed
    # _ApplyToolCalls


# Describe the initial limits for a model phase.
#
# @param phase Current phase name for diagnostics and telemetry.
# @param phaseLimit Request or iteration limit for this phase.
# @param phaseUsed Iterations already used by this phase.
# @param executionTelemetry Counters and response metadata collected for this event.
# @return value - Get phase budget notice.
def GetPhaseBudgetNotice(
    phase,
    phaseLimit,
    phaseUsed,
    executionTelemetry,
):
    visiblePhaseLimit = max(1, phaseLimit - 1)
    visibleTotalLimit = max(1, TOOL_TOTAL_MAX_ITERATIONS - 1)
    visiblePhaseUsed = min(phaseUsed, visiblePhaseLimit)
    visibleTotalUsed = min(executionTelemetry.get("model_requests", 0), visibleTotalLimit)
    return (
        "\n\nITERATION BUDGET\n"
        f"Current phase: {phase}, iteration {visiblePhaseUsed + 1} of {visiblePhaseLimit}. "
        "If this phase exceeds its limit, model execution fails.\n"
        f"Overall model requests: {visibleTotalUsed} of {visibleTotalLimit}. "
        "Keep response concise and finish phase within budget."
    )
# GetPhaseBudgetNotice


# Report the remaining model requests after a turn.
#
# @param phase Current phase name for diagnostics and telemetry.
# @param phaseLimit Request or iteration limit for this phase.
# @param executionTelemetry Counters and response metadata collected for this event.
# @return value - Get phase budget update.
def GetPhaseBudgetUpdate(
    phase,
    phaseLimit,
    executionTelemetry,
):
    phaseUsed = sum(
        1 for response in executionTelemetry.get("responses", [])
        if response.get("phase") == phase
    )
    visiblePhaseLimit = max(1, phaseLimit - 1)
    visibleTotalLimit = max(1, TOOL_TOTAL_MAX_ITERATIONS - 1)
    return (
        "BUDGET UPDATE\n"
        f"Current phase: {phase}, iteration {min(phaseUsed, visiblePhaseLimit)} "
        f"of {visiblePhaseLimit}.\n"
        f"Overall model requests: "
        f"{min(executionTelemetry.get('model_requests', 0), visibleTotalLimit)} "
        f"of {visibleTotalLimit}."
    )
# GetPhaseBudgetUpdate
