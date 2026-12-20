import json
import math
import threading
import time
from collections import deque


WINDOW_SECONDS = 60.0
WAIT_SAFETY_SECONDS = 0.25


# Estimate input token usage for request pacing.
#
# @param request Request.
# @return value - Estimate input token usage for request pacing.
def EstimateOpenAiInputTokens(request):
    payload = {
        key: request[key]
        for key in ("messages", "tools", "response_format")
        if key in request
    }
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    return max(1, math.ceil(len(serialized) / 3.5) + 256)
# EstimateOpenAiInputTokens


# Own the provider quota window shared across one model's cases.
class SlidingWindowRateLimiter:
    # Prepare the request and token quotas for the local pacing window.
    #
    # @param requests_per_minute Provider request quota per minute.
    # @param input_tokens_per_minute Provider input token quota per minute.
    # @param safety_factor Fraction of the provider quota available to local pacing.
    # @param clock Monotonic time source, injectable for checking pacing.
    # @param sleep Delay callback, injectable for checking pacing.
    def __init__(
        self,
        requests_per_minute,
        input_tokens_per_minute,
        safety_factor=0.9,
        clock=time.monotonic,
        sleep=time.sleep,
    ):
        self.requestLimit_ = max(1, math.floor(requests_per_minute * safety_factor))
        self.inputTokenLimit_ = max(1, math.floor(input_tokens_per_minute * safety_factor))
        self.hardInputTokenLimit_ = input_tokens_per_minute
        self.clock_ = clock
        self.sleep_ = sleep
        self.events_ = deque()
        self.lock_ = threading.Lock()
        self.totalWaitSeconds_ = 0.0
    # __init__

    # Expire request reservations outside the active time window.
    #
    # @param now Now.
    def _Prune(self, now):
        while self.events_ and now - self.events_[0]["timestamp"] >= WINDOW_SECONDS:
            self.events_.popleft()
    # _Prune

    # Reserve provider capacity, releasing the lock while waiting.
    #
    # @param estimatedInputTokens Estimated token count to reserve for this request.
    # @param label Label.
    # @return dict - Reservation with its timestamp and estimated input token use.
    def WaitForCapacity(
        self,
        estimatedInputTokens,
        label,
    ):
        if estimatedInputTokens > self.hardInputTokenLimit_:
            raise ValueError(
                f"Estimated input for {label} is {estimatedInputTokens:,} tokens, above the "
                f"provider TPM limit of {self.hardInputTokenLimit_:,}."
            )

        while True:
            with self.lock_:
                now = self.clock_()
                self._Prune(now)
                usedTokens = sum(event["input_tokens"] for event in self.events_)
                withinRequestLimit = len(self.events_) < self.requestLimit_
                withinTokenLimit = usedTokens + estimatedInputTokens <= self.inputTokenLimit_
                oversizedButEmpty = not self.events_ and estimatedInputTokens <= self.hardInputTokenLimit_
                if withinRequestLimit and (withinTokenLimit or oversizedButEmpty):
                    reservation = {
                        "timestamp": now,
                        "input_tokens": estimatedInputTokens,
                    }
                    self.events_.append(reservation)
                    return reservation

                waitSeconds = max(
                    WAIT_SAFETY_SECONDS,
                    self.events_[0]["timestamp"] + WINDOW_SECONDS - now + WAIT_SAFETY_SECONDS,
                )
                projectedTokens = usedTokens + estimatedInputTokens

            print(
                f"\n    [~] Rate-limit wait {waitSeconds:.2f}s "
                f"(TPM {projectedTokens:,}/{self.inputTokenLimit_:,}).",
                end="",
                flush=True,
            )
            self.sleep_(waitSeconds)
            with self.lock_:
                self.totalWaitSeconds_ = round(self.totalWaitSeconds_ + waitSeconds, 2)
    # WaitForCapacity

    # Replace an estimated reservation with actual provider token usage.
    #
    # @param reservation Pacing reservation created before the provider request.
    # @param actualInputTokens Token count reported by the provider for the request.
    def Reconcile(
        self,
        reservation,
        actualInputTokens,
    ):
        if not isinstance(actualInputTokens, (int, float)) or actualInputTokens < 0:
            return
        with self.lock_:
            reservation["input_tokens"] = int(actualInputTokens)
    # Reconcile

    # Expose the cumulative wait used in benchmark reports.
    #
    # @return float - Seconds spent pacing provider requests.
    @property
    def total_wait_seconds(self):
        return self.totalWaitSeconds_
    # total_wait_seconds
