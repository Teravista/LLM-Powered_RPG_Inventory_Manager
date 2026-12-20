import json
import time

from src.adapters.jsonInventoryResponse import DecodeStorageResponse
from src.configuration.runCatalogs import LoadRunCatalogs

from .executionTelemetry import EmptyResponseTermination, NewExecutionTelemetry, RecordExecutionFailure, RecordResponse
from .requestPolicy import ActiveRequestDeadlineError, CallWithRetries


JSON_AUDIT_ROUNDS = 1


# Build the response budget message for the selected JSON phase.
#
# @param phase Current phase name for diagnostics and telemetry.
# @param executionTelemetry Counters and response metadata collected for this event.
# @return value - Get json phase notice.
def _GetJsonPhaseNotice(
    phase,
    executionTelemetry,
):
    if phase == "inspect":
        phaseNumber = 1
    elif phase == "plan":
        phaseNumber = 2
    elif phase.startswith("audit_"):
        phaseNumber = 2 + int(phase.split("_", 1)[1])
    else:
        phaseNumber = 5
    return (
        "\n\nJSON PHASE\n"
        f"Current phase: {phase}, phase {phaseNumber} of 5. "
        "Complete only this phase and keep output concise.\n"
        f"Model requests used in this scenario: {executionTelemetry.get('model_requests', 0)}."
    )
# _GetJsonPhaseNotice


# Detect a truncated or refused structured response.
#
# @param adapter Provider adapter scoped to this case.
# @return value - Get structured output termination.
def _GetStructuredOutputTermination(adapter):
    metadata = getattr(adapter, "last_response_metadata", {})
    if metadata.get("finish_reason") == "length" or metadata.get("stop_reason") == "max_tokens":
        return "structured_output_truncated"
    if (
        metadata.get("refusal")
        or metadata.get("finish_reason") == "content_filter"
        or metadata.get("stop_reason") == "refusal"
    ):
        return "structured_output_refusal"
    return None
# _GetStructuredOutputTermination


# Collect structured-output failure details for classification.
#
# @param error Provider or input error to classify.
# @return value - Get structured output exception text.
def _GetStructuredOutputExceptionText(error):
    parts = [str(error)]
    body = getattr(error, "body", None)
    if body is not None:
        parts.append(str(body))
    response = getattr(error, "response", None)
    if response is not None:
        responseText = getattr(response, "text", None)
        if responseText:
            parts.append(str(responseText))
    return " ".join(parts).lower()
# _GetStructuredOutputExceptionText


# Map provider exceptions to the existing termination categories.
#
# @param error Provider or input error to classify.
# @return value - Classify structured output exception.
def _ClassifyStructuredOutputException(error):
    errorText = _GetStructuredOutputExceptionText(error)
    schemaTerms = (
        "json_schema",
        "json schema",
        "response_format",
        "response format",
        "structured output",
        "output_config",
        "output config",
    )
    unsupportedTerms = (
        "not supported",
        "does not support",
        "unsupported",
        "not compatible",
    )
    if any(term in errorText for term in schemaTerms) and any(
        term in errorText for term in unsupportedTerms
    ):
        return "structured_output_unsupported_model"

    schemaErrorTerms = (
        "invalid schema",
        "schema validation",
        "schema must",
        "additionalproperties",
        "additional properties",
        "invalid response_format",
        "invalid response format",
        "invalid output_config",
        "invalid output config",
    )
    if any(term in errorText for term in schemaErrorTerms):
        return "structured_output_provider_schema_error"
    return "error"
# _ClassifyStructuredOutputException


# Request one JSON workflow phase using its configured response contract.
#
# @param adapter Provider adapter scoped to this case.
# @param systemPrompt System instructions for the model request.
# @param prompt User instructions for this phase.
# @param phase Current phase name for diagnostics and telemetry.
# @param executionTelemetry Counters and response metadata collected for this event.
# @param responseSchema Optional wire schema for the final model response.
# @return tuple - Provider text and empty-response flag after any retries.
def RequestJsonPhase(
    adapter,
    systemPrompt,
    prompt,
    phase,
    executionTelemetry,
    responseSchema=None,
):
    print(f"  -> JSON phase {phase}... ", end="", flush=True)
    requestStarted = time.time()
    requestPrompt = {"value": prompt + _GetJsonPhaseNotice(phase, executionTelemetry) + (
        "\n\nRESPONSE BUDGET\n"
        "Keep reasoning concise. Return only the requested phase result; avoid repetition "
        "and unnecessary explanation so the response fits the time budget."
    )}

    # Add concise-response guidance before a timeout retry.
    def ShortenAfterTimeout():
        requestPrompt["value"] += (
            "\n\nPREVIOUS ATTEMPT TIMEOUT\n"
            "Previous attempt exceeded its response time limit. Shorten reasoning substantially, "
            "skip narration, and return only the minimum valid result required for this phase."
        )
    # ShortenAfterTimeout

    # Send the phase request with its selected output schema.
    #
    # @return value - Send the phase request with its selected output schema.
    def MakeRequest():
        if responseSchema is None:
            return adapter.request_json(systemPrompt, requestPrompt["value"])
        return adapter.request_json(
            systemPrompt,
            requestPrompt["value"],
            response_schema=responseSchema,
        )
    # MakeRequest

    response, error = CallWithRetries(
        MakeRequest,
        f"JSON phase {phase}",
        timeoutSeconds=410,
        executionTelemetry=executionTelemetry,
        retryNonRateLimitErrors=False,
        onTimeout=ShortenAfterTimeout,
        raiseLastException=True,
    )
    if error:
        raise RuntimeError(error)
    duration = time.time() - requestStarted
    print(f"took {duration:.2f}s")
    emptyResponse = RecordResponse(
        executionTelemetry,
        adapter,
        duration,
        response,
        [],
    )
    executionTelemetry["responses"][-1]["phase"] = phase
    executionTelemetry["responses"][-1]["structured_output"] = responseSchema is not None
    if responseSchema is not None:
        executionTelemetry["responses"][-1]["response_schema_version"] = responseSchema["version"]
    return response or "", emptyResponse
# RequestJsonPhase


# Validate and decode the final state against the resolved schemas.
#
# @param responseText Raw model output to decode into inventory.
# @param initialState Inventory snapshot before processing the event.
# @param runCatalogs Prompt and schema files resolved during benchmark startup.
# @return dict - Inventory state validated against the current run's schemas.
def _DecodeFinalState(
    responseText,
    initialState,
    runCatalogs,
):
    """Validate and decode the response using the already resolved run schemas."""
    return DecodeStorageResponse(
        responseText,
        initialState,
        responseSchema=runCatalogs.schemas.jsonResponse["schema"],
        storageSchema=runCatalogs.storage,
    )
# _DecodeFinalState


# Inspect, plan, audit, and validate the complete replacement state before committing it.
#
# @param adapter Provider adapter scoped to this case.
# @param storageSystem Inventory storage owned by this case.
# @param eventText Scenario event supplied to the model.
# @param systemPrompt System instructions for the model request.
# @param jsonModePrompt Optional system instructions overriding the active JSON-mode prompt.
# @param runCatalogs Prompt and schema files resolved during benchmark startup.
# @return tuple - Error or None, diagnostic text, and event telemetry.
def RunJsonWorkflow(
    adapter,
    storageSystem,
    eventText,
    systemPrompt,
    jsonModePrompt=None,
    runCatalogs=None,
):
    # Direct callers can use the active catalogs. Benchmark startup supplies its own.
    if runCatalogs is None:
        runCatalogs = LoadRunCatalogs()
    promptCatalog = runCatalogs.prompts
    if jsonModePrompt is None:
        jsonModePrompt = promptCatalog.GetPrompt("SYSTEM_PROMPT_JSON_MODE")
    systemPrompt += "\n\n" + jsonModePrompt
    stateJson = storageSystem.GetStateJson()
    executionTelemetry = NewExecutionTelemetry()
    aiReasoning = ""
    phase = "inspect"

    try:
        inspectPrompt = promptCatalog.GetPrompt("JSON_MODE_INSPECT_PROMPT_TEMPLATE").format(
            state=stateJson,
            event=eventText,
        )
        inspection, emptyResponse = RequestJsonPhase(
            adapter, systemPrompt, inspectPrompt, phase, executionTelemetry
        )
        aiReasoning += f"--- JSON Phase: Inspect ---\n{inspection}\n\n"
        if emptyResponse:
            executionTelemetry["termination"] = EmptyResponseTermination(adapter)
            return "JSON phase 'inspect' returned no content.", aiReasoning, executionTelemetry

        phase = "plan"
        planPrompt = promptCatalog.GetPrompt("JSON_MODE_PLAN_PROMPT_TEMPLATE").format(
            state=stateJson,
            event=eventText,
            inspection=inspection,
        )
        candidatePlan, emptyResponse = RequestJsonPhase(
            adapter, systemPrompt, planPrompt, phase, executionTelemetry
        )
        aiReasoning += f"--- JSON Phase: Plan ---\n{candidatePlan}\n\n"
        if emptyResponse:
            executionTelemetry["termination"] = EmptyResponseTermination(adapter)
            return "JSON phase 'plan' returned no content.", aiReasoning, executionTelemetry

        for auditRound in range(1, JSON_AUDIT_ROUNDS + 1):
            phase = f"audit_{auditRound}"
            auditPrompt = promptCatalog.GetPrompt("JSON_MODE_AUDIT_PROMPT_TEMPLATE").format(
                state=stateJson,
                event=eventText,
                candidate_plan=candidatePlan,
                audit_round=auditRound,
                audit_rounds=JSON_AUDIT_ROUNDS,
            )
            candidatePlan, emptyResponse = RequestJsonPhase(
                adapter, systemPrompt, auditPrompt, phase, executionTelemetry
            )
            aiReasoning += (
                f"--- JSON Phase: Audit {auditRound}/{JSON_AUDIT_ROUNDS} ---\n"
                f"{candidatePlan}\n\n"
            )
            if emptyResponse:
                executionTelemetry["termination"] = EmptyResponseTermination(adapter)
                return f"JSON phase '{phase}' returned no content.", aiReasoning, executionTelemetry

        phase = "produce"
        producePrompt = promptCatalog.GetPrompt("JSON_MODE_PRODUCE_PROMPT_TEMPLATE").format(
            state=stateJson,
            event=eventText,
            audited_plan=candidatePlan,
        )
        finalOutput, emptyResponse = RequestJsonPhase(
            adapter,
            systemPrompt,
            producePrompt,
            phase,
            executionTelemetry,
            responseSchema=runCatalogs.schemas.jsonResponse,
        )
        aiReasoning += f"--- JSON Phase: Produce ---\n{finalOutput}\n"
        structuredOutputTermination = _GetStructuredOutputTermination(adapter)
        if structuredOutputTermination:
            if structuredOutputTermination == "structured_output_truncated":
                message = "JSON phase 'produce' was truncated."
            else:
                message = "JSON phase 'produce' was refused by the model or provider."
            RecordExecutionFailure(
                executionTelemetry,
                structuredOutputTermination,
                phase,
                message,
            )
            return message, aiReasoning, executionTelemetry
        if emptyResponse:
            executionTelemetry["termination"] = EmptyResponseTermination(adapter)
            return "JSON phase 'produce' returned no content.", aiReasoning, executionTelemetry

        try:
            finalState = _DecodeFinalState(finalOutput, storageSystem.state, runCatalogs)
            storageSystem.LoadState(json.dumps(finalState))
        except ValueError as error:
            message = f"JSON phase 'produce' returned invalid structured output: {error}"
            RecordExecutionFailure(
                executionTelemetry,
                "structured_output_validation_error",
                phase,
                message,
            )
            return message, aiReasoning, executionTelemetry

        executionTelemetry["termination"] = "model_completed"
        return None, aiReasoning, executionTelemetry
    except ActiveRequestDeadlineError:
        # The benchmark must stop before any more work reaches this provider.
        raise
    except Exception as error:
        if phase == "produce":
            termination = _ClassifyStructuredOutputException(error)
        else:
            termination = "error"
        message = f"API Error during JSON phase '{phase}': {error}"
        RecordExecutionFailure(executionTelemetry, termination, phase, message)
        return message, aiReasoning + str(error), executionTelemetry
# RunJsonWorkflow
