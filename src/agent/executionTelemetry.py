# Initialize the counters and response history for one event.
#
# @return value - New execution telemetry.
def NewExecutionTelemetry():
    return {
        "iterations": 0,
        "model_requests": 0,
        "tool_calls": 0,
        "empty_responses": 0,
        "rate_limit_retries": 0,
        "rate_limit_wait_seconds": 0.0,
        "termination": "unknown",
        "responses": [],
    }
# NewExecutionTelemetry


# Add tool batch and staging fields to event telemetry.
#
# @return value - New tool execution telemetry.
def NewToolExecutionTelemetry():
    telemetry = NewExecutionTelemetry()
    telemetry.update({
        "tool_batches_rolled_back": 0,
        "staged_state_committed": False,
        "phase_artifacts": {},
    })
    return telemetry
# NewToolExecutionTelemetry


# Record the completed response and its provider metadata.
#
# @param executionTelemetry Counters and response metadata collected for this event.
# @param adapter Provider adapter scoped to this case.
# @param duration Response duration in seconds.
# @param content Content.
# @param toolCalls Ordered tool invocations from a provider response.
# @return true - The response had neither text nor tool calls.
# @return false - The response included text or a tool invocation.
def RecordResponse(
    executionTelemetry,
    adapter,
    duration,
    content,
    toolCalls,
):
    toolCallCount = len(toolCalls)
    emptyResponse = not content and toolCallCount == 0
    executionTelemetry["iterations"] += 1
    executionTelemetry["tool_calls"] += toolCallCount
    executionTelemetry["empty_responses"] += int(emptyResponse)
    responseTelemetry = {
        "iteration": executionTelemetry["iterations"],
        "duration_seconds": round(duration, 2),
        "tool_calls": toolCallCount,
        "empty_response": emptyResponse,
    }
    responseTelemetry.update(getattr(adapter, "last_response_metadata", {}))
    executionTelemetry["responses"].append(responseTelemetry)
    return emptyResponse
# RecordResponse


# Record one processed batch and any rollback.
#
# @param executionTelemetry Counters and response metadata collected for this event.
# @param batchFailed Whether at least one call failed and the batch was rolled back.
def RecordToolBatch(
    executionTelemetry,
    batchFailed,
):
    executionTelemetry["responses"][-1]["tool_batch_rolled_back"] = batchFailed
    if batchFailed:
        executionTelemetry["tool_batches_rolled_back"] += 1
# RecordToolBatch


# Distinguish an empty response from a provider length limit.
#
# @param adapter Provider adapter scoped to this case.
# @return value - Empty response termination.
def EmptyResponseTermination(adapter):
    if ResponseWasTruncated(adapter):
        return "length_limit_reached"
    return "empty_response"
# EmptyResponseTermination


# Read the provider-specific length limit marker.
#
# @param adapter Provider adapter scoped to this case.
# @return true - The provider reported an output length limit.
# @return false - The provider did not report a length limit.
def ResponseWasTruncated(adapter):
    metadata = getattr(adapter, "last_response_metadata", {})
    return metadata.get("finish_reason") == "length" or metadata.get("stop_reason") == "max_tokens"
# ResponseWasTruncated


# Attach the phase and reason to a failed event.
#
# @param executionTelemetry Counters and response metadata collected for this event.
# @param termination Termination.
# @param phase Current phase name for diagnostics and telemetry.
# @param message Message.
def RecordExecutionFailure(
    executionTelemetry,
    termination,
    phase,
    message,
):
    executionTelemetry["termination"] = termination
    executionTelemetry["failure"] = {
        "category": termination,
        "phase": phase,
        "message": message,
    }
# RecordExecutionFailure
