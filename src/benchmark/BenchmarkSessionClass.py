import json
import time
from collections.abc import Callable
from datetime import datetime
from typing import TextIO

from src.models.modelRegistry import ModelRunInfo
from src.configuration.runCatalogs import RunCatalogs
from src.agent.requestPolicy import (
    CONFIGURATION_FAILURE_CATEGORIES, PROVIDER_FAILURE_CATEGORIES, ActiveRequestDeadlineError, ClassifyRequestFailure,
)
from src.metrics.inventoryMetrics import CalculateBenchmarkMetrics
from src.metrics.benchmarkReporting import BuildRunSummary, RunStatus, WriteRunReport
from src.storage.StorageSystemClass import StorageSystem

from .scenarioFiles import PROJECT_ROOT, BenchmarkScenario
from .stateComparison import GetIdentityItemNames, NormalizeStateForComparison


LOGS_DIRECTORY = PROJECT_ROOT / "benchmarkResults"


# Identify a confirmed provider failure using metadata from the actual exception.
#
# @param aiError Error description returned by the model callback, if any.
# @param executionTelemetry Model termination and request details.
# @return bool - True for a timeout, connection failure, throttling, or provider outage.
def IsServerIssue(
    aiError: str | None,
    executionTelemetry: dict,
) -> bool:
    if executionTelemetry.get("termination") != "error" or not aiError:
        return False

    failure = executionTelemetry.get("request_failure", {})
    return failure.get("category") in PROVIDER_FAILURE_CATEGORIES
# IsServerIssue


# Own one run's scoring and reporting. Each case gets independent storage;
# the selected model callback keeps its existing provider and pacing behavior.
class BenchmarkSession:
    # Start reporting a run using its resolved model and catalogs.
    #
    # @param model Model name, pacing, and pricing used for benchmark reports.
    # @param runCatalogs Prompt and schema assets resolved by startup.
    # @param useTools Whether this run uses inventory tool calls.
    # @param includeDndTools Whether the run requests the reference tools.
    # @param processEvent Agent operation that receives the event and case inventory.
    def __init__(
        self,
        model: ModelRunInfo,
        runCatalogs: RunCatalogs,
        useTools: bool,
        includeDndTools: bool,
        processEvent: Callable[[str, StorageSystem], tuple],
    ) -> None:
        self.modelName_ = model.displayName
        self.processEvent_ = processEvent
        self.useTools_ = useTools
        self.includeDndTools_ = includeDndTools
        self.caseSummaries_ = []
        self.unresolvedCase_: dict | None = None

        # Keep pacing totals scoped to the current benchmark, even if a limiter is reused.
        self.rateLimiting_ = model.rateLimiting
        self.rateLimiter_ = model.rateLimiter
        self.comparisonPricing_ = model.comparisonPricing
        self.localWaitAtStart_ = getattr(self.rateLimiter_, "total_wait_seconds", 0.0)

        # Report the same versions the model workflow received from startup.
        self.promptVersion_ = runCatalogs.prompts.version
        self.storageToolsVersion_ = runCatalogs.schemas.storageVersion
        self.jsonResponseSchemaVersion_ = runCatalogs.schemas.jsonResponse["version"]
        self.dndToolsVersion_ = runCatalogs.schemas.dndVersion

        # Keep the timestamp and version tags, then reserve a folder for this process.
        self.startedAt_ = datetime.now().astimezone()
        self.startedClock_ = time.perf_counter()
        modeLabel = f"Tools-{useTools}__DND-{includeDndTools}"
        runTimestamp = self.startedAt_.strftime("%Y-%m-%d_at_%H-%M-%S")
        runFolder = (
            f"{runTimestamp}_{modeLabel}__P{self.promptVersion_}__ST{self.storageToolsVersion_}"
            f"__JS{self.jsonResponseSchemaVersion_}__DNDV{self.dndToolsVersion_}"
        )
        modelLogDirectory = (LOGS_DIRECTORY / self.modelName_).absolute()
        modelLogDirectory.mkdir(parents=True, exist_ok=True)
        self.logDirectory_ = modelLogDirectory / runFolder
        suffix = 2
        while True:
            try:
                self.logDirectory_.mkdir()
                break
            except FileExistsError:
                self.logDirectory_ = modelLogDirectory / f"{runFolder}__{suffix}"
                suffix += 1

        self.rawLogsDirectory_ = self.logDirectory_ / "logs"
        self.rawLogsDirectory_.mkdir()
        print(f"Run report directory: {self.logDirectory_}", flush=True)
        print(f"Starting Evaluation for {self.modelName_}. Mode: {modeLabel}.")
        print("-" * 50)
    # __init__


    # Report whether the main loop should pause between cases.
    #
    # @return bool - True for a model with inter-case cooldown enabled.
    def IsRateLimitingEnabled(self) -> bool:
        return self.rateLimiting_
    # IsRateLimitingEnabled


    # Count recorded cases where configuration, provider, or runner errors prevented scoring a model answer.
    #
    # @return int - Number of cases with an execution error in this run.
    def GetExecutionErrorCount(self) -> int:
        return sum(case["result"] in {"CONFIGURATION_ERROR", "SERVER_ISSUE", "CRASH"} for case in self.caseSummaries_)
    # GetExecutionErrorCount


    # Run one case and record its outcome and detailed report data.
    #
    # The callback receives only the event and starting inventory. A callback or
    # scoring exception records a crash for this case so the root can continue.
    #
    # @param scenario Loaded case with model inputs and separate scoring data.
    def EvaluateCase(self, scenario: BenchmarkScenario) -> None:
        metadata = {
            "caseId": scenario.caseId,
            "goal": scenario.metadata.get("goal", "No benchmark goal provided"),
            "aiGenerated": scenario.metadata.get("aiGenerated"),
            "complexity": scenario.metadata.get("complexity", "unknown"),
            "expectedActionResult": scenario.metadata.get("expectedActionResult", "unknown"),
            "operationCount": scenario.metadata.get("operationCount", "Unknown"),
        }
        print(
            f"[{scenario.caseId}] {metadata['goal']} | Complexity: {metadata['complexity']} "
            f"| Expected action: {metadata['expectedActionResult']} | Planned operations: {metadata['operationCount']}"
        )
        storage = StorageSystem(json.dumps(scenario.initialState))
        initialState = json.loads(storage.GetStateJson())
        caseStarted = time.perf_counter()

        try:
            # Let the existing agent change storage before comparing against the expected state.
            aiError, aiReasoning, executionTelemetry = self.processEvent_(scenario.eventText, storage)
            print(
                f"  Model iterations: {executionTelemetry['iterations']} | "
                f"Tool calls: {executionTelemetry['tool_calls']} | "
                f"Termination: {executionTelemetry['termination']}"
            )
            finalState = json.loads(storage.GetStateJson())
            self._RecordCompletedCase(
                scenario, metadata, initialState, finalState, aiError, aiReasoning, executionTelemetry, caseStarted,
            )
        except ActiveRequestDeadlineError as error:
            # Keep diagnostics for the request whose result is still unknown.
            execution = dict(error.executionTelemetry or {})
            execution["termination"] = "active_request_deadline"
            self.unresolvedCase_ = {
                "caseId": scenario.caseId,
                "result": "UNRESOLVED",
                "request_label": error.requestLabel,
                "timeout_seconds": error.timeoutSeconds,
                "provider_status": "unknown",
                "execution": execution,
            }
            raise
        except Exception as error:
            self._RecordCrash(metadata, error, caseStarted)
    # EvaluateCase


    # Save both reports and announce the result when the run finishes or is interrupted.
    #
    # @param caseCount Total number of ready cases originally selected.
    # @param interCaseWaitSeconds Cooldown time completed by the root loop.
    # @param status Whether this is a progress save or the final report.
    def WriteReport(
        self,
        caseCount: int,
        interCaseWaitSeconds: float,
        status: RunStatus = "completed",
    ) -> None:
        # Attribute each form of waiting to the same buckets used in archived reports.
        localWaitSeconds = max(0.0, getattr(self.rateLimiter_, "total_wait_seconds", 0.0) - self.localWaitAtStart_)
        providerWaitSeconds = sum(
            case.get("execution", {}).get("rate_limit_wait_seconds", 0.0) for case in self.caseSummaries_
        )
        if self.unresolvedCase_ is not None:
            providerWaitSeconds += self.unresolvedCase_["execution"].get("rate_limit_wait_seconds", 0.0)
        summary = BuildRunSummary(
            self.modelName_,
            self.useTools_,
            self.startedAt_.isoformat(timespec="seconds"),
            time.perf_counter() - self.startedClock_,
            self.caseSummaries_,
            self.promptVersion_,
            self.storageToolsVersion_,
            self.jsonResponseSchemaVersion_,
            dndToolsEnabled=self.includeDndTools_,
            dndToolsVersion=self.dndToolsVersion_,
            rateLimiting=self.rateLimiting_,
            rateLimitWaits={
                "local_limiter": localWaitSeconds,
                "provider_429": providerWaitSeconds,
                "inter_case": interCaseWaitSeconds,
            },
            comparisonPricing=self.comparisonPricing_,
            selectedCases=caseCount,
            status=status,
            unresolvedCase=self.unresolvedCase_,
        )
        WriteRunReport(str(self.logDirectory_), summary)
        if status != "in_progress":
            print("-" * 50)
            totals = summary["totals"]
            if status == "interrupted":
                print(f"Interrupted after {totals['cases']} of {caseCount} cases recorded.")
            if status == "incomplete":
                print(f"Incomplete after {totals['cases']} of {caseCount} cases recorded.")
            print(f"Results: {totals['passed']}/{totals['cases']} Passed")
            print(f"Human-readable summary: {self.logDirectory_ / 'summary.html'}", flush=True)
    # WriteReport


    # Score a completed model invocation and write its summary and raw log.
    #
    # @param scenario Loaded case used to compute expected inventory changes.
    # @param metadata Case fields shared by the summary and raw log.
    # @param initialState Initialized inventory, including IDs assigned before execution.
    # @param finalState Inventory snapshot after the callback returned.
    # @param aiError Model error text, if any.
    # @param aiReasoning Model output captured for the raw log.
    # @param executionTelemetry Model calls, timing, and termination details.
    # @param caseStarted Monotonic start time used to measure case duration.
    def _RecordCompletedCase(
        self,
        scenario: BenchmarkScenario,
        metadata: dict,
        initialState: dict,
        finalState: dict,
        aiError: str | None,
        aiReasoning: str,
        executionTelemetry: dict,
        caseStarted: float,
    ) -> None:
        # Compare the same fields as the original harness and score both metric variants.
        identityNames = GetIdentityItemNames((scenario.initialState, scenario.expectedState, finalState))
        expectedComparison = NormalizeStateForComparison(scenario.expectedState, identityNames)
        actualComparison = NormalizeStateForComparison(finalState, identityNames)
        passedComparison = actualComparison == expectedComparison
        # A rejected event must preserve the real starting inventory, including storage-generated IDs.
        expectsRejection = metadata["expectedActionResult"] == "failure" and scenario.initialState == scenario.expectedState
        if expectsRejection or executionTelemetry["termination"] == "event_rolled_back":
            executionTelemetry["initial_state_preserved"] = finalState == initialState
            passedComparison = passedComparison and executionTelemetry["initial_state_preserved"]
        metrics = CalculateBenchmarkMetrics(
            scenario.initialState, scenario.expectedState, finalState,
            metadata["operationCount"], metadata["expectedActionResult"],
        )

        # A failed request cannot pass simply because a rejected action left state unchanged.
        failureCategory = executionTelemetry.get("request_failure", {}).get("category")
        if IsServerIssue(aiError, executionTelemetry):
            result = "SERVER_ISSUE"
        elif aiError and failureCategory in CONFIGURATION_FAILURE_CATEGORIES:
            result = "CONFIGURATION_ERROR"
        elif aiError and executionTelemetry.get("termination") == "error":
            result = "CRASH"
        elif aiError or not passedComparison:
            result = "FAIL"
        else:
            result = "PASS"

        print(f"[{result}] {scenario.caseId}")
        if result == "FAIL":
            if executionTelemetry.get("initial_state_preserved") is False:
                print("  The final inventory differs from the initialized inventory after an expected rollback.")
            if actualComparison != expectedComparison:
                print(f"  Expected: {json.dumps(expectedComparison)}")
                print(f"  Got:      {json.dumps(actualComparison)}")
        if aiError:
            print(f"  Execution error: {aiError}")

        self._PrintMetrics(metrics)
        logFileName = f"{scenario.caseId}_{result}.log"
        caseSummary = {
            **metadata,
            "result": result,
            "duration_seconds": round(time.perf_counter() - caseStarted, 2),
            "metrics": {
                "ignoring_descriptions": metrics["ignoring_descriptions"],
                "including_descriptions": metrics["including_descriptions"],
            },
            "counts": metrics["counts"],
            "execution": executionTelemetry,
            "log_file": logFileName,
        }

        # Keep the raw report format readable by existing thesis utilities.
        with (self.rawLogsDirectory_ / logFileName).open("w", encoding="utf-8") as logFile:
            logFile.write(f"=== TEST CASE: {scenario.caseId} ===\nRESULT: {result}\n\n")
            logFile.write("--- BENCHMARK METADATA ---\n")
            self._WriteCaseMetadata(logFile, metadata)
            self._WriteVersions(logFile, addSpacing=True)
            logFile.write(f"--- MODEL EXECUTION TELEMETRY ---\n{json.dumps(executionTelemetry, indent=2)}\n\n")
            logFile.write(f"--- INPUT EVENT ---\n{scenario.eventText}\n\n")
            logFile.write(f"--- INITIAL STATE ---\n{json.dumps(initialState, indent=2)}\n\n")
            logFile.write(f"--- EXPECTED STATE ---\n{json.dumps(scenario.expectedState, indent=2)}\n\n")
            logFile.write(f"--- FINAL STATE ---\n{json.dumps(finalState, indent=2)}\n\n")
            logFile.write(f"--- BENCHMARK STATE METRICS ---\n{json.dumps(metrics, indent=2)}\n\n")
            logFile.write(f"--- AI REASONING / OUTPUT ---\n{aiReasoning}\n\n")
            if aiError:
                logFile.write(f"--- AI EXECUTION ERRORS ---\n{aiError}\n\n")
            if executionTelemetry.get("initial_state_preserved") is False:
                logFile.write("--- FAILED ROLLBACK CHECK ---\nThe full INITIAL STATE and FINAL STATE differ.\n\n")
            if actualComparison != expectedComparison:
                logFile.write("--- FAILED COMPARISON (Stripped Descriptions) ---\n")
                logFile.write(f"EXPECTED:\n{json.dumps(expectedComparison, indent=2)}\n\n")
                logFile.write(f"GOT:\n{json.dumps(actualComparison, indent=2)}\n\n")

        # Publish the case only once the raw log referenced by the report is ready.
        self.caseSummaries_.append(caseSummary)
    # _RecordCompletedCase


    # Record an exception raised while creating the adapter or scoring the case.
    #
    # @param metadata Case fields shared by the summary and raw log.
    # @param error Exception from the callback or scoring path.
    # @param caseStarted Monotonic start time used to measure case duration.
    def _RecordCrash(
        self,
        metadata: dict,
        error: Exception,
        caseStarted: float,
    ) -> None:
        caseId = metadata["caseId"]
        errorText = str(error)
        failure = ClassifyRequestFailure(error)
        result = "CRASH"
        termination = "runner_exception"
        if failure["category"] in PROVIDER_FAILURE_CATEGORIES:
            result = "SERVER_ISSUE"
            termination = "error"
        elif failure["category"] in CONFIGURATION_FAILURE_CATEGORIES:
            result = "CONFIGURATION_ERROR"
            termination = "error"
        print(f"[{result}] {caseId}: {errorText}")
        logFileName = f"{caseId}_{result}.log"
        caseSummary = {
            **metadata,
            "result": result,
            "duration_seconds": round(time.perf_counter() - caseStarted, 2),
            "metrics": {"ignoring_descriptions": None, "including_descriptions": None},
            "counts": {},
            "execution": {
                "iterations": 0,
                "tool_calls": 0,
                "empty_responses": 0,
                "termination": termination,
                "request_failure": failure,
                "responses": [],
            },
            "log_file": logFileName,
            "error": errorText,
        }

        with (self.rawLogsDirectory_ / logFileName).open("w", encoding="utf-8") as logFile:
            logFile.write(f"=== TEST CASE: {caseId} ===\nRESULT: {result}\n\n")
            self._WriteCaseMetadata(logFile, metadata)
            self._WriteVersions(logFile, addSpacing=False)
            logFile.write(f"{errorText}\n")

        self.caseSummaries_.append(caseSummary)
    # _RecordCrash


    # Write the case fields present in both existing log variants.
    #
    # @param logFile Open output file for the case.
    # @param metadata Case metadata read from the scenario.
    def _WriteCaseMetadata(
        self,
        logFile: TextIO,
        metadata: dict,
    ) -> None:
        logFile.write(f"GOAL: {metadata['goal']}\n")
        logFile.write(f"AI GENERATED: {metadata['aiGenerated']}\n")
        logFile.write(f"COMPLEXITY: {metadata['complexity']}\n")
        logFile.write(f"EXPECTED ACTION RESULT: {metadata['expectedActionResult']}\n")
        logFile.write(f"PLANNED OPERATIONS: {metadata['operationCount']} (informational only)\n")
    # _WriteCaseMetadata


    # Write the catalog versions selected for the run.
    #
    # @param logFile Open output file for the case.
    # @param addSpacing Whether to use the completed case log's section spacing.
    def _WriteVersions(
        self,
        logFile: TextIO,
        addSpacing: bool,
    ) -> None:
        logFile.write(f"GENERAL PROMPTS VERSION: {self.promptVersion_}\n")
        logFile.write(f"STORAGE TOOL VERSION: {self.storageToolsVersion_}\n")
        if addSpacing:
            logFile.write("\n")
        logFile.write(f"JSON RESPONSE SCHEMA VERSION: {self.jsonResponseSchemaVersion_}\n")
        logFile.write(f"DND TOOLS ENABLED: {self.includeDndTools_}\n")
        logFile.write(f"DND TOOLS VERSION: {self.dndToolsVersion_}\n")
        if addSpacing:
            logFile.write("\n")
    # _WriteVersions


    # Print snapshot counts and the two metric variants after scoring a case.
    #
    # @param metrics Scores and snapshot counts produced by the existing calculator.
    def _PrintMetrics(self, metrics: dict) -> None:
        counts = metrics["counts"]
        print(
            f"  Counts E/P/NPC/Items: initial {counts['initial']['entities']}/"
            f"{counts['initial']['players']}/{counts['initial']['NPCs']}/{counts['initial']['items']}, "
            f"expected {counts['expected']['entities']}/{counts['expected']['players']}/"
            f"{counts['expected']['NPCs']}/{counts['expected']['items']}, "
            f"final {counts['final']['entities']}/{counts['final']['players']}/"
            f"{counts['final']['NPCs']}/{counts['final']['items']}"
        )

        for label, metricKey in (
            ("Ignoring descriptions", "ignoring_descriptions"),
            ("Including descriptions", "including_descriptions"),
        ):
            caseMetrics = metrics[metricKey]
            print(
                f"  {label}: Placement {caseMetrics['placement_accuracy_percent']:.2f}% | "
                f"Transition {caseMetrics['transition_accuracy_percent']:.2f}% | "
                f"Correct/Misplaced/Missing/Extra/State: {caseMetrics['correctly_placed_items']}/"
                f"{len(caseMetrics['misplaced_items'])}/{len(caseMetrics['missing_items'])}/"
                f"{len(caseMetrics['extra_items'])}/{len(caseMetrics['item_state_mismatches'])}"
            )
    # _PrintMetrics
