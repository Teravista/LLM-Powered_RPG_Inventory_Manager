import concurrent.futures
import re
import threading
import time
from collections.abc import Callable
from typing import Any


RATE_LIMIT_FALLBACK_SECONDS = 15.0


RATE_LIMIT_SAFETY_BUFFER_SECONDS = 1.0


PROVIDER_FAILURE_CATEGORIES = frozenset({
    "provider_timeout", "provider_connection", "provider_rate_limit", "provider_unavailable",
})
CONFIGURATION_FAILURE_CATEGORIES = frozenset({"authentication_error", "configuration_error"})


# The local deadline expired without a worker result, so the provider outcome is unknown.
class ActiveRequestDeadlineError(Exception):
    # Attach the request and its telemetry so the caller can record the incomplete case.
    #
    # @param requestLabel Operation name used in diagnostics.
    # @param timeoutSeconds Benchmark wait limit in seconds.
    # @param executionTelemetry Counters recorded before the deadline, or None.
    def __init__(
        self,
        requestLabel: str,
        timeoutSeconds: float,
        executionTelemetry: dict | None = None,
    ) -> None:
        self.requestLabel = requestLabel
        self.timeoutSeconds = timeoutSeconds
        self.executionTelemetry = executionTelemetry
        super().__init__(f"{requestLabel} did not finish within {timeoutSeconds:g} seconds. Provider outcome is unknown.")
    # __init__


# Classify an actual request exception without inferring its cause from retry text.
#
# @param error Exception raised by the provider transport, SDK, or adapter setup.
# @return dict - Error category and non-sensitive status metadata for the case report.
def ClassifyRequestFailure(error: Exception) -> dict:
    response = getattr(error, "response", None)
    statusCode = getattr(error, "status_code", None)
    if statusCode is None:
        statusCode = getattr(response, "status_code", None)
    if isinstance(statusCode, str) and statusCode.isdecimal():
        statusCode = int(statusCode)
    if type(statusCode) is not int:
        statusCode = None

    # SDKs can wrap a transport timeout or connection failure in their own exception.
    exceptionTypes = {(base.__module__.split(".")[0], base.__name__) for base in type(error).__mro__}
    timeoutTypes = {
        ("openai", "APITimeoutError"), ("anthropic", "APITimeoutError"),
        ("httpx", "TimeoutException"), ("requests", "Timeout"),
    }
    connectionTypes = {
        ("openai", "APIConnectionError"), ("anthropic", "APIConnectionError"),
        ("httpx", "NetworkError"), ("requests", "ConnectionError"),
    }
    category = "execution_error"
    if isinstance(error, ActiveRequestDeadlineError):
        category = "active_request_deadline"
    elif statusCode in {401, 403}:
        category = "authentication_error"
    elif statusCode in {408, 504}:
        category = "provider_timeout"
    elif statusCode == 429:
        category = "provider_rate_limit"
    elif statusCode is not None and 500 <= statusCode <= 599:
        category = "provider_unavailable"
    elif statusCode is not None and 400 <= statusCode <= 499:
        category = "configuration_error"
    elif isinstance(error, TimeoutError) or exceptionTypes & timeoutTypes:
        category = "provider_timeout"
    elif isinstance(error, ConnectionError) or exceptionTypes & connectionTypes:
        category = "provider_connection"
    elif ("google", "DefaultCredentialsError") in exceptionTypes:
        category = "configuration_error"
    elif ("google", "RefreshError") in exceptionTypes:
        category = "authentication_error"

    return {"category": category, "status_code": statusCode, "exception_type": type(error).__name__}
# ClassifyRequestFailure


# Find a rate limit status in a provider error payload.
#
# @param value Value.
# @return true - The response contains a throttling status.
# @return false - No throttling status was found.
def _ContainsRateLimitStatus(value):
    if isinstance(value, dict):
        return any(
            (str(key).lower() == "code" and str(item) == "429")
            or _ContainsRateLimitStatus(item)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_ContainsRateLimitStatus(item) for item in value)
    return False
# _ContainsRateLimitStatus


# Recognize a throttled request from provider status or text.
#
# @param error Provider or input error to classify.
# @return true - This is a rate-limit response.
# @return false - The response represents another kind of failure.
def _IsRateLimitError(error):
    statusCode = getattr(error, "status_code", None)
    response = getattr(error, "response", None)
    if statusCode == 429 or getattr(response, "status_code", None) == 429:
        return True
    if _ContainsRateLimitStatus(getattr(error, "body", None)):
        return True
    message = str(error).lower()
    return "429" in message and (
        "rate limit" in message or "quota" in message or "resource_exhausted" in message
    )
# _IsRateLimitError


# Parse a provider delay into seconds.
#
# @param value Value.
# @return float - Parsed delay in seconds.
# @return None - The value does not contain a supported delay.
def _DurationSeconds(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    match = re.fullmatch(
        r"\s*([0-9]+(?:\.[0-9]+)?)\s*s(?:econds?)?\s*",
        str(value),
        re.IGNORECASE,
    )
    if match:
        return float(match.group(1))
    else:
        return None
# _DurationSeconds


# Collect retry delays from nested provider details.
#
# @param value Value.
# @return value - Structured retry delays.
def _StructuredRetryDelays(value):
    delays = []
    if isinstance(value, dict):
        for key, item in value.items():
            keyName = str(key).lower().replace("_", "").replace("-", "")
            if keyName in {"retrydelay", "retryafter"}:
                delay = _DurationSeconds(item)
                if delay is not None:
                    delays.append(delay)
            delays.extend(_StructuredRetryDelays(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            delays.extend(_StructuredRetryDelays(item))
    return delays
# _StructuredRetryDelays


# Choose the longest supplied delay plus a safety margin.
#
# @param error Provider or input error to classify.
# @return value - Rate limit retry seconds.
def _RateLimitRetrySeconds(error):
    delays = _StructuredRetryDelays(getattr(error, "body", None))
    response = getattr(error, "response", None)
    headers = getattr(response, "headers", {}) or {}
    for headerName in ("retry-after", "Retry-After"):
        if headerName in headers:
            delay = _DurationSeconds(headers[headerName])
            if delay is not None:
                delays.append(delay)
    for match in re.finditer(
        r"retry\s+in\s+([0-9]+(?:\.[0-9]+)?)\s*s",
        str(error),
        re.IGNORECASE,
    ):
        delays.append(float(match.group(1)))
    if not delays:
        return RATE_LIMIT_FALLBACK_SECONDS
    return max(delays) + RATE_LIMIT_SAFETY_BUFFER_SECONDS
# _RateLimitRetrySeconds


# Send one request and publish the worker's outcome for the benchmark thread.
#
# @param makeRequest Callback that sends one provider request attempt.
# @param future Handoff that the benchmark can cancel before the worker starts.
def _ExecuteRequest(
    makeRequest: Callable[[], Any],
    future: concurrent.futures.Future,
) -> None:
    if not future.set_running_or_notify_cancel():
        return

    try:
        response = makeRequest()
    except BaseException as error:
        future.set_exception(error)
    else:
        future.set_result(response)
# _ExecuteRequest


# Run one provider request under the existing retry and timeout budget.
#
# Retry only after the worker finishes. An expired wait raises ActiveRequestDeadlineError
# so the benchmark can stop before another request or case is sent.
#
# @param makeRequest Callback that sends one provider request attempt.
# @param label Operation name displayed in retry and timeout diagnostics.
# @param timeoutSeconds Maximum wait for a provider attempt, in seconds.
# @param attempts Maximum number of attempts for the request.
# @param executionTelemetry Counters and response metadata collected for this event.
# @param maxModelRequests Request budget for the event, including retries.
# @param retryNonRateLimitErrors Whether to retry errors beyond rate limiting.
# @param timeoutAttempts Maximum attempts permitted after timeout errors.
# @param onTimeout Optional callback to prepare another attempt after a timeout.
# @param raiseLastException Whether to propagate the final provider exception.
# @return tuple - Provider result and error text, with None for the unavailable value.
def CallWithRetries(
    makeRequest,
    label,
    timeoutSeconds=410,
    attempts=6,
    executionTelemetry=None,
    maxModelRequests=None,
    retryNonRateLimitErrors=True,
    timeoutAttempts=2,
    onTimeout=None,
    raiseLastException=False,
):
    for attempt in range(attempts):
        if (
            executionTelemetry is not None
            and maxModelRequests is not None
            and executionTelemetry["model_requests"] >= maxModelRequests
        ):
            executionTelemetry["request_failure"] = {"category": "request_limit"}
            return None, f"Model request limit of {maxModelRequests} reached"
        # An attempted provider request spends budget even when it times out.
        if executionTelemetry is not None:
            executionTelemetry["model_requests"] += 1

        if attempt > 0:
            print(f"\n    [~] Retrying {label}, attempt {attempt + 1}/{attempts}...", end="", flush=True)

        # A daemon worker can finish normally without holding up process exit if the wait expires.
        future = concurrent.futures.Future()
        worker = threading.Thread(target=_ExecuteRequest, args=(makeRequest, future), daemon=True)
        worker.start()
        completed, _ = concurrent.futures.wait((future,), timeout=timeoutSeconds)
        if not completed:
            # Cancellation prevents a queued call from starting. A running transport may still finish later.
            future.cancel()
            deadlineError = ActiveRequestDeadlineError(label, timeoutSeconds, executionTelemetry)
            if executionTelemetry is not None:
                executionTelemetry["request_failure"] = ClassifyRequestFailure(deadlineError)
            raise deadlineError

        try:
            response = future.result()
            if executionTelemetry is not None:
                executionTelemetry.pop("request_failure", None)
            return response, None
        except Exception as error:
            failure = ClassifyRequestFailure(error)
            if executionTelemetry is not None:
                executionTelemetry["request_failure"] = failure
            print(f"\n    [!] Error on {label}, attempt {attempt + 1} failed: {error}", end="", flush=True)
            timeoutError = failure["category"] == "provider_timeout"
            if timeoutError and attempt + 1 >= timeoutAttempts:
                if raiseLastException:
                    raise
                return None, f"Failed after {attempts} retries (Timeout): {error}"
            if timeoutError and onTimeout is not None and attempt + 1 < timeoutAttempts:
                onTimeout()
            rateLimited = _IsRateLimitError(error)
            canRetryWithinBudget = (
                executionTelemetry is None
                or maxModelRequests is None
                or executionTelemetry["model_requests"] < maxModelRequests
            )
            if not canRetryWithinBudget:
                return None, f"Model request limit of {maxModelRequests} reached"
            if (
                attempt == attempts - 1
                or (not rateLimited and not retryNonRateLimitErrors and not timeoutError)
            ):
                if raiseLastException:
                    raise
                return None, f"Failed after {attempts} retries: {error}"
            if rateLimited:
                retryDelay = _RateLimitRetrySeconds(error)
                if executionTelemetry is not None:
                    executionTelemetry["rate_limit_retries"] += 1
                    executionTelemetry["rate_limit_wait_seconds"] = round(
                        executionTelemetry["rate_limit_wait_seconds"] + retryDelay,
                        2,
                    )
                print(
                    f"\n    [!] Rate limited on {label}; waiting {retryDelay:.2f}s "
                    "before retrying same request.",
                    end="",
                    flush=True,
                )
                time.sleep(retryDelay)

    return None, f"Failed after {attempts} retries"
# CallWithRetries
