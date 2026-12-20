import html
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Dict, List, Literal


RunStatus = Literal["in_progress", "completed", "interrupted", "incomplete"]


# Average the available scores for one metric variant.
#
# @param cases Scored scenarios included in this run report.
# @param variant Variant.
# @param field Field.
# @return str - Display value used when rendering the report.
def _Average(
    cases: List[Dict[str, Any]],
    variant: str,
    field: str,
) -> float:
    values = [
        case["metrics"][variant][field]
        for case in cases
        if case.get("metrics", {}).get(variant) is not None
    ]
    if values:
        return round(sum(values) / len(values), 2)
    else:
        return 0.0
# _Average


# Sum provider input, output, and cached input usage.
#
# @param cases Scenarios with any available request and response telemetry.
# @return dict - Totals for known input, output, and cached input tokens.
def _TokenUsageTotals(cases: List[Dict[str, Any]]) -> Dict[str, int]:
    totals = {"input": 0, "output": 0, "cache_hit": 0}
    for case in cases:
        for response in case.get("execution", {}).get("responses") or []:
            usage = response.get("usage") or {}
            totals["input"] += int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0)
            totals["output"] += int(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0)
            promptDetails = usage.get("prompt_tokens_details") or {}
            totals["cache_hit"] += int(
                promptDetails.get("cached_tokens", usage.get("cache_read_input_tokens", 0)) or 0
            )
    return totals
# _TokenUsageTotals


# Estimate cost using the configured comparison rates.
#
# @param tokenUsage Input, output, and cached tokens counted across responses.
# @param pricing USD comparison rates per million tokens.
# @return float - Estimated cost in USD.
# @return None - No comparison rates were configured.
def _ComparisonCost(
    tokenUsage: Dict[str, int],
    pricing: Dict[str, float] | None,
) -> float | None:
    if not pricing:
        return None
    cachedInput = min(tokenUsage["input"], tokenUsage["cache_hit"])
    standardInput = tokenUsage["input"] - cachedInput
    cost = (
        standardInput * pricing["input"]
        + tokenUsage["output"] * pricing["output"]
        + cachedInput * pricing["cache_hit"]
    ) / 1_000_000
    return round(cost, 6)
# _ComparisonCost


# Choose the display class for a score percentage.
#
# @param score Score.
# @return str - Display value used when rendering the report.
def _ScoreClass(score: float) -> str:
    if score >= 80:
        return "good"
    if score >= 50:
        return "partial"
    return "poor"
# _ScoreClass


# Format elapsed seconds for the HTML report.
#
# @param seconds Elapsed time in seconds.
# @return str - Display value used when rendering the report.
def _FormatDuration(seconds: float) -> str:
    minutes, remainingSeconds = divmod(seconds, 60)
    if minutes:
        return f"{int(minutes)}m {remainingSeconds:.2f}s"
    return f"{remainingSeconds:.2f}s"
# _FormatDuration


# Read the reported termination with a fallback for older records.
#
# @param case Scored scenario and its execution metadata.
# @return str - Display value used when rendering the report.
def _TerminationKey(case: Dict[str, Any]) -> str:
    execution = case.get("execution", {})
    termination = execution.get("termination", "unknown")
    if termination != "unknown":
        return termination
    responses = [
        response
        for response in execution.get("responses") or []
        if response.get("phase") != "sanity"
    ]
    if responses:
        finalResponse = responses[-1]
    else:
        finalResponse = {}
    if finalResponse.get("finish_reason") == "length" or finalResponse.get("stop_reason") == "max_tokens":
        return "length_limit_reached"
    return termination
# _TerminationKey


# Count cases by their model termination.
#
# @param cases Scored scenarios included in this run report.
# @return Dict[str, int] - Count cases by their model termination.
def _TerminationCounts(cases: List[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for case in cases:
        termination = _TerminationKey(case)
        counts[termination] = counts.get(termination, 0) + 1
    return counts
# _TerminationCounts


# Translate a stored termination key for display.
#
# @param termination Termination.
# @return str - Display value used when rendering the report.
def _TerminationLabel(termination: str) -> str:
    return {
        "model_completed": "Completed",
        "length_limit_reached": "Length limit",
        "empty_response": "Empty response",
        "structured_output_refusal": "Structured output refusal",
        "structured_output_truncated": "Structured output truncated",
        "structured_output_unsupported_model": "Structured output unsupported by model",
        "structured_output_provider_schema_error": "Provider rejected schema",
        "structured_output_validation_error": "Structured output validation error",
        "server_issue": "Provider failure",
        "repeated_tool_calls": "Repeated calls",
        "max_turns": "Turn limit",
        "error": "API error",
        "runner_exception": "Runner crash",
        "unknown": "Unknown",
    }.get(termination, termination.replace("_", " ").title())
# _TerminationLabel


# Format termination counts in a stable order.
#
# @param counts Totals grouped by the associated identifier.
# @return str - Display value used when rendering the report.
def _TerminationSummary(counts: Dict[str, int]) -> str:
    preferredOrder = (
        "model_completed",
        "length_limit_reached",
        "empty_response",
        "structured_output_refusal",
        "structured_output_truncated",
        "structured_output_unsupported_model",
        "structured_output_provider_schema_error",
        "structured_output_validation_error",
        "server_issue",
        "repeated_tool_calls",
        "max_turns",
        "error",
        "runner_exception",
        "unknown",
    )
    keys = [key for key in preferredOrder if counts.get(key)]
    keys.extend(key for key in counts if key not in preferredOrder and counts[key])
    return " / ".join(f"{counts[key]} {_TerminationLabel(key).lower()}" for key in keys) or "No responses"
# _TerminationSummary


# Calculate a pass rate using an explicitly defined attempted-case denominator.
#
# @param passed Number of cases that passed the benchmark comparison.
# @param attempted Number of attempted cases included in this percentage.
# @return float - Pass rate as a percentage when the denominator is positive.
# @return None - No cases were included in this percentage.
def _CalculatePassRate(
    passed: int,
    attempted: int,
) -> float | None:
    if attempted == 0:
        return None
    return round(100.0 * passed / attempted, 2)
# _CalculatePassRate


# Format a pass rate with the numerator and denominator used in its calculation.
#
# @param passed Number of passing cases.
# @param attempted Cases included in this rate.
# @param precision Number of decimal places used for display.
# @return str - Percentage and case counts, or N/A for a zero denominator.
def _FormatPassRate(
    passed: int,
    attempted: int,
    precision: int = 1,
) -> str:
    percentage = _CalculatePassRate(passed, attempted)
    if percentage is None:
        return "N/A"
    return f"{percentage:.{precision}f}% ({passed}/{attempted})"
# _FormatPassRate


# Display the mutually exclusive case outcomes, including setup and execution errors.
#
# @param totals Aggregate counts for the run.
# @return str - Readable counts for every reported outcome.
def _OutcomeSummary(totals: Dict[str, Any]) -> str:
    return (
        f"{totals['passed']} passed / {totals['failed']} incorrect / "
        f"{totals['server_issues']} provider failures / "
        f"{totals.get('configuration_errors', 0)} configuration errors / {totals['crashed']} runner crashes"
    )
# _OutcomeSummary


# Explain the denominator used by each run-level pass rate.
PASS_RATE_RULES = (
    "Overall pass rate = passed / all recorded case outcomes. "
    "Pass rate excluding provider failures = passed / (recorded outcomes - provider failures). "
    "Configuration errors, runner crashes, and incorrect model output remain counted in both denominators. "
    "Skipped, unselected, and unresolved cases are excluded. N/A means the denominator is zero."
)


# Aggregate case scores and provider accounting into the stored report format.
#
# @param modelName Display name used to group reports for this model.
# @param useTools Whether the run selected the tool workflow.
# @param startedAt ISO timestamp of the run start.
# @param durationSeconds Elapsed runtime in seconds.
# @param cases Scored scenarios included in this run report.
# @param generalPromptsVersion Prompt catalog version used by the model.
# @param storageToolsVersion Storage tool contract version.
# @param jsonResponseSchemaVersion Structured inventory response schema version.
# @param dndToolsEnabled Whether the run requested reference tools.
# @param dndToolsVersion D&D lookup contract version.
# @param rateLimiting Whether provider requests use local pacing.
# @param rateLimitWaits Seconds spent pacing requests, grouped by source.
# @param comparisonPricing Optional USD comparison rates per million tokens.
# @param selectedCases Number of cases planned at startup, or None to use the recorded count.
# @param status Whether the run is in progress, completed, interrupted, or incomplete.
# @param unresolvedCase Execution details for a case with no confirmed request outcome, if any.
# @return dict - Run metadata, aggregate scores, and the scored case records.
def BuildRunSummary(
    modelName: str,
    useTools: bool,
    startedAt: str,
    durationSeconds: float,
    cases: List[Dict[str, Any]],
    generalPromptsVersion: int,
    storageToolsVersion: int,
    jsonResponseSchemaVersion: int,
    dndToolsEnabled: bool = True,
    dndToolsVersion: int = 1,
    rateLimiting: bool = False,
    rateLimitWaits: Dict[str, float] | None = None,
    comparisonPricing: Dict[str, float] | None = None,
    selectedCases: int | None = None,
    status: RunStatus = "completed",
    unresolvedCase: dict | None = None,
) -> Dict[str, Any]:
    # Skipped fixtures did not attempt model execution and cannot affect either rate.
    cases = [case for case in cases if case["result"] not in {"SKIP", "SKIPPED"}]
    passed = sum(case["result"] == "PASS" for case in cases)
    serverIssues = sum(case["result"] == "SERVER_ISSUE" for case in cases)
    crashed = sum(case["result"] == "CRASH" for case in cases)
    configurationErrors = sum(case["result"] == "CONFIGURATION_ERROR" for case in cases)
    failed = len(cases) - passed - crashed - serverIssues - configurationErrors
    aiGenerated = sum(case.get("aiGenerated") is True for case in cases)
    humanAuthored = sum(case.get("aiGenerated") is False for case in cases)

    # Keep known work from the unresolved case without counting it as a scored outcome.
    executionCases = cases
    if unresolvedCase is not None:
        executionCases = [*cases, unresolvedCase]
    modelIterations = sum(case.get("execution", {}).get("iterations", 0) for case in executionCases)
    modelRequests = sum(
        case.get("execution", {}).get("model_requests", case.get("execution", {}).get("iterations", 0))
        for case in executionCases
    )
    toolCalls = sum(case.get("execution", {}).get("tool_calls", 0) for case in executionCases)
    emptyResponses = sum(case.get("execution", {}).get("empty_responses", 0) for case in executionCases)
    modelTerminations = _TerminationCounts(cases)
    tokenUsage = _TokenUsageTotals(executionCases)
    waitBreakdown = {
        "local_limiter": 0.0,
        "provider_429": 0.0,
        "inter_case": 0.0,
    }
    waitBreakdown.update(rateLimitWaits or {})
    waitBreakdown = {key: round(float(value), 2) for key, value in waitBreakdown.items()}
    rateLimitWaitSeconds = round(sum(waitBreakdown.values()), 2)

    mode = "json"
    if useTools:
        mode = "tools"
    attempted = len(cases)
    if selectedCases is None:
        selectedCases = len(executionCases)
    casesExcludingProviderFailures = attempted - serverIssues
    passRatePercent = _CalculatePassRate(passed, attempted)
    rateExcludingProviderFailures = _CalculatePassRate(passed, casesExcludingProviderFailures)

    summary = {
        "run": {
            "model": modelName,
            "mode": mode,
            "status": status,
            "selected_cases": selectedCases,
            "rate_limiting": rateLimiting,
            "started_at": startedAt,
            "duration_seconds": round(durationSeconds, 2),
            "pass_rate_rules": {
                "pass_rate_percent": "passed / cases * 100",
                "pass_rate_excluding_provider_failures_percent": "passed / cases_excluding_provider_failures * 100",
                "provider_failure_categories": [
                    "provider_timeout", "provider_connection", "provider_rate_limit", "provider_unavailable",
                ],
                "zero_denominator": "null",
                "skipped_cases": "excluded",
                "unresolved_cases": "excluded",
            },
            "interface_versions": {
                "general_prompts": generalPromptsVersion,
                "storage_tools": storageToolsVersion,
                "json_response_schema": jsonResponseSchemaVersion,
                "dnd_tools_enabled": dndToolsEnabled,
                "dnd_tools": dndToolsVersion,
            },
        },
        "totals": {
            "cases": len(cases),
            "passed": passed,
            "failed": failed,
            "server_issues": serverIssues,
            "configuration_errors": configurationErrors,
            "crashed": crashed,
            "pass_rate_percent": passRatePercent,
            "cases_excluding_provider_failures": casesExcludingProviderFailures,
            "pass_rate_excluding_provider_failures_percent": rateExcludingProviderFailures,
            "average_scores": {
                variant: {
                    "placement_accuracy_percent": _Average(cases, variant, "placement_accuracy_percent"),
                    "transition_accuracy_percent": _Average(cases, variant, "transition_accuracy_percent"),
                }
                for variant in ("ignoring_descriptions", "including_descriptions")
            },
            "aiGenerated": aiGenerated,
            "human_authored": humanAuthored,
            "unknown_provenance": len(cases) - aiGenerated - humanAuthored,
            "model_iterations": modelIterations,
            "model_requests": modelRequests,
            "tool_calls": toolCalls,
            "empty_model_responses": emptyResponses,
            "model_terminations": modelTerminations,
            "rate_limit_wait_seconds": rateLimitWaitSeconds,
            "rate_limit_wait_breakdown": waitBreakdown,
            "token_usage": tokenUsage,
            "comparison_pricing_usd_per_million_tokens": comparisonPricing,
            "comparison_cost_usd": _ComparisonCost(tokenUsage, comparisonPricing),
        },
        "cases": cases,
    }
    if unresolvedCase is not None:
        summary["run"]["unresolved_case"] = unresolvedCase
    return summary
# BuildRunSummary


# Render one statistic for the HTML report.
#
# @param value Value.
# @param label Label.
# @param cssClass Css class.
# @return str - Display value used when rendering the report.
def _MetricCard(
    value: str,
    label: str,
    cssClass: str = "",
) -> str:
    return (
        f'<div class="metric {cssClass}"><strong>{html.escape(value)}</strong>'
        f'<span>{html.escape(label)}</span></div>'
    )
# _MetricCard


# Format an inventory value for the comparison view.
#
# @param value Value.
# @return str - Display value used when rendering the report.
def _StateText(value: Any) -> str:
    if value is None:
        return "Missing"
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
# _StateText


# Combine a placement label and its inventory state.
#
# @param placement Placement.
# @param state Inventory snapshot or record being examined.
# @return str - Display value used when rendering the report.
def _PlacementState(
    placement: str,
    state: Any = None,
) -> str:
    if state is None:
        stateSuffix = ""
    else:
        stateSuffix = f" | {_StateText(state)}"
    return f"{placement}{stateSuffix}"
# _PlacementState


# Render expandable entity and inventory differences.
#
# @param metrics Scores and differences for the selected metric variant.
# @return str - Display value used when rendering the report.
def _BenchmarkDifferences(metrics: Dict[str, Any]) -> str:
    rows = []
    for entity in metrics.get("missing_entities", []):
        rows.append((
            "Missing entity",
            entity["entityId"],
            f"type={entity['expected_type']}",
            "Missing",
        ))
    for entity in metrics.get("extra_entities", []):
        rows.append((
            "Extra entity",
            entity["entityId"],
            "Missing",
            f"type={entity['actual_type']}",
        ))
    for entity in metrics.get("entityType_mismatches", []):
        rows.append((
            "Type mismatch",
            entity["entityId"],
            str(entity["expected"]),
            str(entity["actual"]),
        ))
    for item in metrics["misplaced_items"]:
        rows.append((
            "Misplaced",
            item["item"],
            _PlacementState(item["expected"], item.get("expected_state")),
            _PlacementState(item["actual"], item.get("actual_state")),
        ))
    for item in metrics["missing_items"]:
        if isinstance(item, dict):
            placement = item["placement"]
            expected = _PlacementState(placement, item.get("expected"))
        else:
            placement = item
            expected = placement
        rows.append(("Missing", placement, expected, "Missing"))
    for item in metrics["extra_items"]:
        if isinstance(item, dict):
            placement = item["placement"]
            current = _PlacementState(placement, item.get("actual"))
        else:
            placement = item
            current = placement
        rows.append(("Extra", placement, "Missing", current))
    for item in metrics["item_state_mismatches"]:
        rows.append((
            "State mismatch",
            item["placement"],
            _StateText(item["expected"]),
            _StateText(item["actual"]),
        ))

    if not rows:
        return ""
    differenceRows = "".join(
        f'<li><b><em>{html.escape(kind)}</em>{html.escape(label)}</b><span>Expected: <code>{html.escape(expected)}</code></span><span>Current: <code>{html.escape(current)}</code></span></li>'
        for kind, label, expected, current in rows
    )
    return f'<details class="benchmark-differences"><summary>View benchmark differences ({len(rows)})</summary><ul>{differenceRows}</ul></details>'
# _BenchmarkDifferences


# Render the placement and transition scores for one variant.
#
# @param title Title.
# @param metrics Scores and differences for the selected metric variant.
# @param note Note.
# @return str - Display value used when rendering the report.
def _ScoreSection(
    title: str,
    metrics: Dict[str, Any] | None,
    note: str,
) -> str:
    if metrics is None:
        return f'<section class="score-set"><h3>{title}</h3><p>Unavailable because case crashed.</p></section>'

    placement = metrics["placement_accuracy_percent"]
    transition = metrics["transition_accuracy_percent"]
    if metrics["transition_correct"]:
        variantResult = "PASS"
    else:
        variantResult = "FAIL"

    benchmarkDifferences = _BenchmarkDifferences(metrics)
    facts = (
        f"Correct <b>{metrics['correctly_placed_items']}</b>"
        f" / Misplaced <b>{len(metrics['misplaced_items'])}</b>"
        f" / Missing <b>{len(metrics['missing_items'])}</b>"
        f" / Extra <b>{len(metrics['extra_items'])}</b>"
        f" / State mismatches <b>{len(metrics['item_state_mismatches'])}</b>"
        f" / Entity differences <b>{len(metrics.get('missing_entities', [])) + len(metrics.get('extra_entities', [])) + len(metrics.get('entityType_mismatches', []))}</b>"
    )
    return f"""
                <section class="score-set">
                    <h3>{title}<span class="variant-result {variantResult.lower()}">{variantResult}</span><small>{note}</small></h3>
                    <div class="scores">
                        <div><label>Placement accuracy <strong>{placement:.2f}%</strong></label><div class="bar"><span class="{_ScoreClass(placement)}" style="width:{placement:.2f}%"></span></div></div>
                        <div><label>Transition accuracy <strong>{transition:.2f}%</strong></label><div class="bar"><span class="{_ScoreClass(transition)}" style="width:{transition:.2f}%"></span></div></div>
                    </div>
                    <div class="facts">{facts}</div>
                    {benchmarkDifferences}
                </section>"""
# _ScoreSection


# Render item-description diagnostics separately from the benchmark score.
#
# @param metrics Scores and differences for the selected metric variant.
# @return str - Display value used when rendering the report.
def _DescriptionScore(metrics: Dict[str, Any] | None) -> str:
    if metrics is None:
        return '<section class="description-score"><div class="description-head"><h4>Description quality</h4><span>Reference only</span></div><p>Unavailable because case crashed.</p></section>'

    placement = metrics["placement_accuracy_percent"]
    transition = metrics["transition_accuracy_percent"]
    mismatchRows = "".join(
        f"<li><b>{html.escape(mismatch['placement'])}</b><span>Expected: {html.escape(str(mismatch['expected'].get('description', '')))}</span><span>Generated: {html.escape(str(mismatch['actual'].get('description', '')))}</span></li>"
        for mismatch in metrics["item_state_mismatches"]
        if isinstance(mismatch.get("expected"), dict) and isinstance(mismatch.get("actual"), dict)
    )
    if mismatchRows:
        differences = f'<details><summary>View description differences ({len(metrics["item_state_mismatches"])})</summary><ul>{mismatchRows}</ul></details>'
    else:
        differences = '<small class="description-match">No description differences</small>'
    return f"""
        <section class="description-score">
            <div class="description-head"><h4>Description quality</h4><span>Reference only; does not affect PASS/FAIL</span></div>
            <div class="description-metrics"><div><b>{placement:.2f}%</b><span>Placement</span></div><div><b>{transition:.2f}%</b><span>Transition</span></div><div><b>{len(metrics['item_state_mismatches'])}</b><span>Differences</span></div></div>
            {differences}
        </section>"""
# _DescriptionScore


# Render one case's results with a link when the report includes its raw log.
#
# @param case Scored scenario and its execution metadata.
# @return str - Display value used when rendering the report.
def _CaseCard(case: Dict[str, Any]) -> str:
    result = case["result"]
    resultLabel = _OutcomeLabel(result)
    caseAnchor = html.escape(case["caseId"], quote=True)
    logLink = ""
    if case.get("log_file"):
        logName = html.escape(case["log_file"], quote=True)
        logLink = f'<a class="log-link" href="logs/{logName}">Open raw case log</a>'

    complexity = html.escape(str(case.get("complexity", "unknown")).title())
    provenance = case.get("aiGenerated")
    if provenance is True:
        provenanceText = "AI-generated"
    else:
        if provenance is False:
            provenanceText = "Human-authored"
        else:
            provenanceText = "Unknown provenance"
    metrics = case.get("metrics", {})
    execution = case.get("execution", {})
    iterations = execution.get("iterations", 0)
    modelRequests = execution.get("model_requests", iterations)
    toolCalls = execution.get("tool_calls", 0)
    termination = html.escape(_TerminationLabel(_TerminationKey(case)))
    return f"""
    <article id="{caseAnchor}" class="case {result.lower()}">
        <header><div><span class="case-id">{html.escape(case['caseId'])}</span><h2>{html.escape(case['goal'])}</h2></div><div class="badges"><span class="complexity">{complexity}</span><span class="provenance">{provenanceText}</span><span class="badge">{html.escape(resultLabel)}</span></div></header>
        <div class="meta"><span>Expected action: {html.escape(case['expectedActionResult'])}</span><span>Planned operations: {html.escape(str(case['operationCount']))}</span><span>Model iterations: {iterations}</span><span>Provider requests: {modelRequests}</span><span>Tool calls: {toolCalls}</span><span>Termination: {termination}</span><span>Case time: {_FormatDuration(case['duration_seconds'])}</span></div>
            {_ScoreSection('Benchmark score', metrics.get('ignoring_descriptions'), 'Authoritative; descriptions ignored')}
            {_DescriptionScore(metrics.get('including_descriptions'))}
        {logLink}
      </article>"""
# _CaseCard


# Translate the stored case outcome into a report label.
#
# @param result Stable case outcome key.
# @return str - Human-readable label for the case outcome.
def _OutcomeLabel(result: str) -> str:
    return {
        "PASS": "Passed",
        "FAIL": "Incorrect result",
        "SERVER_ISSUE": "Provider failure",
        "CONFIGURATION_ERROR": "Configuration error",
        "CRASH": "Runner crash",
    }.get(result, result)
# _OutcomeLabel


# Format a score for the overview tile, including cases that crashed before scoring.
#
# @param metrics Variant metrics, or None when they were unavailable.
# @param field Score key to read from the selected variant.
# @return str - Percentage label, or n/a when the metric is missing.
def _FormatCasePercentage(
    metrics: Dict[str, Any] | None,
    field: str,
) -> str:
    if metrics is None:
        return "n/a"
    return f"{metrics[field]:.0f}%"
# _FormatCasePercentage


# Render a case tile for the overview.
#
# @param case Scored scenario and its execution metadata.
# @return str - Display value used when rendering the report.
def _OverviewCase(case: Dict[str, Any]) -> str:
    metrics = case.get("metrics", {})
    ignoring = metrics.get("ignoring_descriptions")
    including = metrics.get("including_descriptions")
    ignoringPlacement = _FormatCasePercentage(ignoring, "placement_accuracy_percent")
    ignoringTransition = _FormatCasePercentage(ignoring, "transition_accuracy_percent")
    includingPlacement = _FormatCasePercentage(including, "placement_accuracy_percent")
    includingTransition = _FormatCasePercentage(including, "transition_accuracy_percent")
    caseId = html.escape(case["caseId"])
    operationCount = html.escape(str(case["operationCount"]))
    complexity = html.escape(str(case.get("complexity", "unknown")).upper())
    iterations = case.get("execution", {}).get("iterations", 0)
    termination = html.escape(_TerminationLabel(_TerminationKey(case)))
    resultLabel = html.escape(_OutcomeLabel(case["result"]))
    return f"""<div class="overview-tile {case['result'].lower()}"><div><b><a href="#{caseId}">{caseId}</a> <em>OP: {operationCount}</em></b><span>{resultLabel}</span></div><small>Complexity: {complexity}</small><small class="score-title">Without description:</small><div class="tile-score-labels"><span>Placement</span><span>Transition</span></div><div class="tile-score-values"><strong>{ignoringPlacement}</strong><strong>{ignoringTransition}</strong></div><small class="description-title">Description:</small><div class="tile-description-labels"><span>Placement</span><span>Transition</span></div><div class="tile-description-values"><span>{includingPlacement}</span><span>{includingTransition}</span></div><small>Time: {_FormatDuration(case['duration_seconds'])}</small><small>Iterations: {iterations}</small><small>End: {termination}</small></div>"""
# _OverviewCase


# Render the overview and group cases by expected action.
#
# @param summary Summary.
# @return str - Display value used when rendering the report.
def _OverviewSection(summary: Dict[str, Any]) -> str:
    run = summary["run"]
    totals = summary["totals"]
    statusLabel = {
        "in_progress": "In progress", "interrupted": "Interrupted", "incomplete": "Incomplete",
    }.get(run.get("status"), "Completed")
    selectedCases = run.get("selected_cases", totals["cases"])
    progress = f"{statusLabel} &middot; {totals['cases']} of {selectedCases} cases recorded"
    unresolvedCase = run.get("unresolved_case")
    unresolvedNotice = ""
    if unresolvedCase is not None:
        caseId = html.escape(unresolvedCase["caseId"])
        requestLabel = html.escape(unresolvedCase["request_label"])
        deadline = _FormatDuration(unresolvedCase["timeout_seconds"])
        unresolvedNotice = (
            f'<p class="unresolved-request"><strong>Unresolved case: {caseId}.</strong> '
            f'The local deadline for {requestLabel} expired after {deadline}. Provider status is unknown. '
            'Pass rates are provisional and use only recorded case outcomes.</p>'
        )
    overallRate = _FormatPassRate(totals["passed"], totals["cases"])
    providerExcludedRate = _FormatPassRate(totals["passed"], totals["cases"] - totals["server_issues"])
    averages = totals["average_scores"]
    expectedSuccess = [case for case in summary["cases"] if case.get("expectedActionResult") == "success"]
    expectedFailure = [case for case in summary["cases"] if case.get("expectedActionResult") == "failure"]
    outcomeGroups = "".join(
        f'<section class="overview-group"><h2>Expected {label}<span>{len(cases)} cases</span></h2><div class="overview-cases">{"".join(_OverviewCase(case) for case in cases)}</div></section>'
        for label, cases in (("success", expectedSuccess), ("failure", expectedFailure))
        if cases
    )
    model = html.escape(run["model"])
    versions = run.get("interface_versions", {})
    promptsVersion = html.escape(str(versions.get("general_prompts", "Unknown")))
    storageToolsVersion = html.escape(str(versions.get("storage_tools", "Unknown")))
    jsonSchemaVersion = html.escape(str(versions.get("json_response_schema", "Unknown")))
    dndToolsEnabled = versions.get("dnd_tools_enabled", True)
    if dndToolsEnabled:
        dndToolsLabel = f"Version {html.escape(str(versions.get('dnd_tools', 'Unknown')))}"
    else:
        dndToolsLabel = "OFF"
    noDescription = averages["ignoring_descriptions"]
    withDescription = averages["including_descriptions"]
    terminationSummary = html.escape(_TerminationSummary(_TerminationCounts(summary["cases"])))
    tokenUsage = totals.get("token_usage", {})
    comparisonCost = totals.get("comparison_cost_usd")
    if comparisonCost is None:
        comparisonCostText = "n/a"
    else:
        comparisonCostText = f"${comparisonCost:.6f}"
    if run.get("rate_limiting"):
        rateLimiting = "True"
    else:
        rateLimiting = "False"
    return (
        '<section class="overview">'
        f'<div class="overview-head"><div><h1>{model}</h1><p>{html.escape(run["mode"])} mode / {_FormatDuration(run["duration_seconds"])}</p>'
        f'<p class="run-progress">{progress}</p>{unresolvedNotice}'
        f'<div class="version-strip"><span>General Prompts <b>Version {promptsVersion}</b></span><span>Storage Tool <b>Version {storageToolsVersion}</b></span><span>JSON Schema <b>Version {jsonSchemaVersion}</b></span><span>D&D Tools <b>{dndToolsLabel}</b></span></div></div>'
        f'<div class="overview-result"><strong>{totals["passed"]}/{totals["cases"]}</strong><span>cases passed</span></div></div>'
        '<div class="run-accounting">'
        f'<div><b>{rateLimiting}</b><span>Rate limiting</span></div>'
        f'<div><b>{_FormatDuration(totals.get("rate_limit_wait_seconds", 0.0))}</b><span>Total rate-limit wait</span></div>'
        f'<div><b>{tokenUsage.get("input", 0):,}</b><span>Input tokens</span></div>'
        f'<div><b>{tokenUsage.get("output", 0):,}</b><span>Output tokens</span></div>'
        f'<div><b>{tokenUsage.get("cache_hit", 0):,}</b><span>Cache-hit tokens</span></div>'
        f'<div><b>{comparisonCostText}</b><span>Comparison cost</span></div></div>'
        '<div class="overview-numbers">'
        f'<div><b>{overallRate}</b><span>Overall pass rate</span></div>'
        f'<div><b>{providerExcludedRate}</b><span>Pass rate excluding provider failures</span></div>'
        f'<div><b>{noDescription["placement_accuracy_percent"]:.1f}/{noDescription["transition_accuracy_percent"]:.1f}</b><span>Placement / transition</span></div>'
        f'<div><b>{_OutcomeSummary(totals)}</b><span>Benchmark outcomes</span></div>'
        f'<div><b>{terminationSummary}</b><span>Model termination</span></div>'
        f'<div><b>{totals["model_iterations"]}</b><span>Total model iterations</span></div></div>'
        f'<div class="overview-secondary"><span><b>Description quality</b><small>Reference only</small></span><span><b>{withDescription["placement_accuracy_percent"]:.1f}%</b> placement</span><span><b>{withDescription["transition_accuracy_percent"]:.1f}%</b> transition</span></div>'
        f'<div class="overview-groups">{outcomeGroups}</div><p class="overview-key">{PASS_RATE_RULES}</p>'
        '<p class="overview-key">Tile scores: placement / transition.</p></section>'
    )
# _OverviewSection


# Replace one report file only after its full contents are ready.
#
# @param path Destination file in the run folder.
# @param contents Complete UTF-8 report text to publish.
def _ReplaceReportFile(path: Path, contents: str) -> None:
    temporaryPath = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporaryFile:
            temporaryPath = Path(temporaryFile.name)
            temporaryFile.write(contents)
        temporaryPath.replace(path)
    finally:
        if temporaryPath is not None:
            temporaryPath.unlink(missing_ok=True)
# _ReplaceReportFile


# Write the JSON results and their HTML view.
#
# @param runDirectory Run directory.
# @param summary Summary.
def WriteRunReport(
    runDirectory: str,
    summary: Dict[str, Any],
) -> None:
    run = summary["run"]
    totals = summary["totals"]
    averages = totals["average_scores"]

    # Archived reports can omit the raw logs retained in local runs.
    cards = "".join(_CaseCard(case) for case in summary["cases"])
    logNotice = ""
    if any(case.get("log_file") for case in summary["cases"]):
        logNotice = "Raw details are stored under <code>logs/</code>. "

    overview = _OverviewSection(summary)
    mode = html.escape(run["mode"])
    model = html.escape(run["model"])
    startedAt = html.escape(run["started_at"])
    versions = run.get("interface_versions", {})
    promptsVersion = html.escape(str(versions.get("general_prompts", "Unknown")))
    storageToolsVersion = html.escape(str(versions.get("storage_tools", "Unknown")))
    jsonSchemaVersion = html.escape(str(versions.get("json_response_schema", "Unknown")))
    dndToolsEnabled = versions.get("dnd_tools_enabled", True)
    if dndToolsEnabled:
        dndToolsLabel = f"Version {html.escape(str(versions.get('dnd_tools', 'Unknown')))}"
    else:
        dndToolsLabel = "OFF"
    provenanceSummary = f"{totals['aiGenerated']} AI-generated / {totals['human_authored']} human-authored"
    if totals["unknown_provenance"]:
        provenanceSummary += f" / {totals['unknown_provenance']} unknown"
    terminationSummary = _TerminationSummary(_TerminationCounts(summary["cases"]))
    comparisonCost = totals.get("comparison_cost_usd")
    comparisonCostText = "n/a"
    if comparisonCost is not None:
        comparisonCostText = f"${comparisonCost:.6f}"
    metrics = "".join([
        _MetricCard(str(bool(run.get("rate_limiting"))), "Rate limiting"),
        _MetricCard(_FormatDuration(totals.get("rate_limit_wait_seconds", 0.0)), "Total rate-limit wait"),
        _MetricCard(f'{totals.get("token_usage", {}).get("input", 0):,}', "Input tokens"),
        _MetricCard(f'{totals.get("token_usage", {}).get("output", 0):,}', "Output tokens"),
        _MetricCard(f'{totals.get("token_usage", {}).get("cache_hit", 0):,}', "Cache-hit tokens"),
        _MetricCard(comparisonCostText, "Comparison cost (USD)"),
        _MetricCard(f"{totals['passed']}/{totals['cases']}", "Benchmark cases passed", "good"),
        _MetricCard(_FormatPassRate(totals["passed"], totals["cases"], 2), "Overall pass rate"),
        _MetricCard(
            _FormatPassRate(totals["passed"], totals["cases"] - totals["server_issues"], 2),
            "Pass rate excluding provider failures",
        ),
        _MetricCard(_OutcomeSummary(totals), "Benchmark outcomes", "outcomes"),
        _MetricCard(
            f"{averages['ignoring_descriptions']['placement_accuracy_percent']:.2f}% / {averages['ignoring_descriptions']['transition_accuracy_percent']:.2f}%",
            "Ignoring descriptions: placement / transition",
        ),
        _MetricCard(str(totals["model_iterations"]), "Total model iterations"),
        _MetricCard(str(totals.get("model_requests", totals["model_iterations"])), "Total provider requests"),
        _MetricCard(str(totals["tool_calls"]), "Total tool calls"),
        _MetricCard(terminationSummary, "Model termination outcomes"),
        _MetricCard(_FormatDuration(run["duration_seconds"]), "Total run time"),
    ])
    descriptionSummary = (
        f'<div class="overview-secondary"><span><b>Description quality</b><small>Reference only</small></span>'
        f'<span><b>{averages["including_descriptions"]["placement_accuracy_percent"]:.2f}%</b> placement</span>'
        f'<span><b>{averages["including_descriptions"]["transition_accuracy_percent"]:.2f}%</b> transition</span></div>'
    )
    report = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{model} benchmark summary</title>
  <style>
    :root {{ color-scheme: light; --ink:#17201b; --muted:#65716a; --paper:#f3f5f1; --panel:#fff; --line:#dce2dc; --green:#16804a; --amber:#c27b0a; --red:#c53b36; }}
    * {{ box-sizing:border-box; }} body {{ margin:0; background:var(--paper); color:var(--ink); font:15px/1.5 Georgia, 'Times New Roman', serif; }}
    main {{ width:min(1180px, calc(100% - 32px)); margin:32px auto 64px; }} .hero {{ padding:28px 0 24px; border-bottom:2px solid var(--ink); }}
    h1 {{ margin:0 0 8px; font-size:clamp(30px, 5vw, 54px); font-weight:500; letter-spacing:0; }} .subtitle,.meta {{ color:var(--muted); }}
    .overview-head .run-progress {{ color:var(--ink); font-weight:700; margin:4px 0 10px; }}
    .overview-head .unresolved-request {{ color:var(--ink); border-left:3px solid var(--amber); padding-left:10px; }}
    .summary {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:1px; margin:24px 0 36px; background:var(--line); border:1px solid var(--line); }}
    .metric {{ min-height:116px; padding:18px; background:var(--panel); }} .metric strong {{ display:block; font:700 30px/1.1 Consolas, monospace; }} .metric span {{ display:block; margin-top:9px; color:var(--muted); }}
    .metric.good strong {{ color:var(--green); }} .metric.outcomes strong {{ font-size:16px; line-height:1.5; }} .section-title {{ font-size:23px; font-weight:500; }} .cases {{ display:grid; gap:14px; }}
    .overview {{ min-height:calc(100vh - 64px); display:grid; grid-template-rows:auto auto 1fr auto; gap:18px; align-content:start; padding-bottom:30px; border-bottom:2px solid var(--ink); }} .overview-head {{ display:flex; justify-content:space-between; align-items:end; gap:20px; border-bottom:2px solid var(--ink); padding-bottom:14px; }} .overview-head h1 {{ font-size:30px; }} .overview-head p {{ margin:4px 0 0; color:var(--muted); }} .version-strip {{ display:flex; flex-wrap:wrap; gap:6px 16px; margin-top:7px; color:var(--muted); font-size:11px; }} .version-strip b {{ color:var(--ink); font:700 11px Consolas,monospace; }} .overview-result {{ text-align:right; }} .overview-result strong {{ display:block; color:var(--green); font:700 40px/1 Consolas,monospace; }} .overview-result span {{ font-size:13px; }}
    .run-accounting {{ display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); border:1px solid var(--line); background:var(--line); gap:1px; }} .run-accounting>div {{ min-width:0; padding:13px; background:#eef2ed; }} .run-accounting b {{ display:block; font:700 17px Consolas,monospace; overflow-wrap:anywhere; }} .run-accounting span {{ color:var(--muted); font-size:11px; }}
    .overview-numbers {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); border:1px solid var(--line); background:var(--line); gap:1px; }} .overview-numbers>div {{ min-width:0; padding:13px; background:var(--panel); }} .overview-numbers b {{ display:block; font:700 18px Consolas,monospace; overflow-wrap:anywhere; }} .overview-numbers span {{ color:var(--muted); font-size:12px; }} .overview-secondary {{ display:flex; align-items:center; gap:22px; margin:-10px 0 0; padding:7px 10px; color:var(--muted); background:#e9ede8; border-left:3px solid #aeb8b0; font-size:11px; }} .overview-secondary span:first-child {{ margin-right:auto; }} .overview-secondary b {{ color:#465149; font:700 12px Consolas,monospace; }} .overview-secondary small {{ display:block; font-size:10px; }} .overview-groups {{ display:grid; gap:14px; }} .overview-group h2 {{ display:flex; align-items:baseline; gap:9px; margin:0 0 6px; font-size:14px; }} .overview-group h2 span {{ color:var(--muted); font:10px Consolas,monospace; font-weight:400; }} .overview-cases {{ display:grid; grid-template-columns:repeat(6,1fr); gap:8px; }}
    .overview-tile {{ min-width:0; padding:11px; background:var(--panel); border:1px solid var(--line); border-top:4px solid var(--red); }} .overview-tile.pass {{ border-top-color:var(--green); }} .overview-tile>div:first-child {{ display:flex; justify-content:space-between; gap:6px; font:12px Consolas,monospace; }} .overview-tile>div:first-child a {{ color:var(--ink); text-decoration-color:#9aa69d; text-underline-offset:3px; }} .overview-tile>div:first-child a:hover {{ color:var(--green); }} .overview-tile>div:first-child em {{ color:var(--muted); font-style:normal; font-weight:400; }} .overview-tile>div:first-child span {{ color:var(--red); font-weight:700; }} .overview-tile.pass>div:first-child span {{ color:var(--green); }} .tile-score-labels,.tile-score-values,.tile-description-labels,.tile-description-values {{ display:grid; grid-template-columns:1fr 1fr; gap:8px; }} .overview-tile .score-title {{ margin-top:7px; color:var(--ink); font-size:10px; }} .tile-score-labels {{ margin-top:2px; color:var(--muted); font-size:9px; }} .tile-score-labels span:last-child,.tile-score-values strong:last-child,.tile-description-labels span:last-child,.tile-description-values span:last-child {{ text-align:right; }} .tile-score-values {{ margin-top:1px; font:12px Consolas,monospace; }} .overview-tile small {{ display:block; margin-top:7px; color:var(--muted); }} .overview-tile .description-title {{ margin-top:6px; font-size:10px; }} .tile-description-labels {{ margin-top:2px; color:var(--muted); font-size:8px; opacity:.75; }} .tile-description-values {{ margin-top:1px; color:var(--muted); font:10px Consolas,monospace; opacity:.8; }} .overview-key {{ margin:0; color:var(--muted); font-size:12px; }}
    .case {{ padding:20px; background:var(--panel); border:1px solid var(--line); border-left:5px solid var(--red); scroll-margin-top:16px; }} .case.pass {{ border-left-color:var(--green); }}
    .case header {{ display:flex; justify-content:space-between; gap:16px; align-items:start; }} .case h2 {{ margin:2px 0 0; font-size:18px; letter-spacing:0; }}
    .case-id {{ color:var(--muted); font:12px Consolas, monospace; text-transform:uppercase; }} .badges {{ display:flex; flex-wrap:wrap; justify-content:flex-end; gap:7px; }} .badge,.provenance,.complexity {{ padding:4px 9px; border:1px solid currentColor; font:700 12px Consolas, monospace; white-space:nowrap; }} .badge {{ color:var(--red); }} .pass .badge {{ color:var(--green); }} .provenance {{ color:#365b8c; }} .complexity {{ color:#795b18; }}
    .meta,.facts {{ display:flex; flex-wrap:wrap; gap:8px 20px; margin-top:12px; font-size:13px; }} .score-set {{ margin-top:18px; padding:14px; border:1px solid var(--line); }} .score-set h3 {{ margin:0; font-size:15px; }} .score-set h3 small {{ display:block; margin-top:2px; color:var(--muted); font-weight:400; }} .variant-result {{ float:right; font:700 12px Consolas,monospace; }} .variant-result.pass {{ color:var(--green); }} .variant-result.fail {{ color:var(--red); }} .scores {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; margin-top:14px; }} details {{ margin-top:12px; font-size:12px; }} summary {{ cursor:pointer; font-weight:700; }} details ul {{ margin:8px 0 0; padding-left:18px; }} details li {{ margin-top:8px; }} details li span {{ display:block; color:var(--muted); }} .benchmark-differences {{ padding-top:10px; border-top:1px solid var(--line); }} .benchmark-differences ul {{ display:grid; gap:7px; padding:0; list-style:none; }} .benchmark-differences li {{ margin:0; padding:8px 10px; background:#f7f8f6; border-left:3px solid var(--red); }} .benchmark-differences li b {{ display:block; margin-bottom:3px; }} .benchmark-differences li em {{ display:inline-block; min-width:96px; color:var(--red); font:700 10px Consolas,monospace; font-style:normal; text-transform:uppercase; }} .benchmark-differences code {{ color:#465149; white-space:pre-wrap; overflow-wrap:anywhere; }} .description-score {{ margin:7px 0 0; padding:9px 11px; color:var(--muted); background:#f4f6f3; border:1px solid #e2e6e1; }} .description-head {{ display:flex; justify-content:space-between; align-items:baseline; gap:12px; }} .description-head h4 {{ margin:0; color:#465149; font-size:12px; }} .description-head span {{ font-size:10px; }} .description-metrics {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:1px; margin-top:7px; background:#dfe4df; border:1px solid #dfe4df; }} .description-metrics div {{ padding:6px 8px; background:#fafbf9; }} .description-metrics b {{ display:block; color:#4e5b52; font:700 13px Consolas,monospace; }} .description-metrics span {{ font-size:10px; }} .description-score details {{ margin-top:7px; }} .description-match {{ display:block; margin-top:7px; font-size:10px; }}
    label {{ display:flex; justify-content:space-between; gap:12px; font-size:13px; }} .bar {{ height:10px; margin-top:7px; overflow:hidden; background:#e8ece7; }} .bar span {{ display:block; height:100%; }} .bar .good {{ background:var(--green); }} .bar .partial {{ background:var(--amber); }} .bar .poor {{ background:var(--red); }}
    .facts {{ padding-top:13px; border-top:1px solid var(--line); }} .log-link {{ display:inline-block; margin-top:15px; color:var(--ink); font-weight:700; }} footer {{ margin-top:28px; color:var(--muted); font-size:13px; }}
    @media (max-width:800px) {{ .overview-cases {{ grid-template-columns:repeat(3,1fr); }} .overview-numbers,.run-accounting {{ grid-template-columns:repeat(2,1fr); }} }} @media (max-width:760px) {{ .summary {{ grid-template-columns:1fr; }} .scores {{ grid-template-columns:1fr; }} }} @media (max-width:440px) {{ .overview-head {{ align-items:start; }} .overview-result strong {{ font-size:30px; }} .overview-numbers,.run-accounting {{ grid-template-columns:1fr; }} .overview-secondary {{ display:grid; grid-template-columns:1fr 1fr; gap:4px 12px; }} .overview-secondary span:first-child {{ grid-column:1/-1; }} .overview-cases {{ grid-template-columns:repeat(2,1fr); }} .case header {{ display:block; }} .badge {{ display:inline-block; margin-top:10px; }} .description-head {{ display:block; }} .description-head span {{ display:block; margin-top:2px; }} }}
  </style>
</head>
<body><main>
    {overview}
    <section class="hero"><h1>Benchmark run summary</h1><div class="subtitle">{model} / {mode} mode<br>General Prompts Version {promptsVersion} / Storage Tool Version {storageToolsVersion} / JSON Schema Version {jsonSchemaVersion} / D&D Tools {dndToolsLabel}<br>Started {startedAt}<br>{provenanceSummary}</div></section>
    <section class="summary">{metrics}</section>{descriptionSummary}
  <h2 class="section-title">Case results</h2><section class="cases">{cards}</section>
    <footer>{logNotice}Machine-readable report: <a href="summary_data.json">summary_data.json</a>.</footer>
</main></body></html>"""
    runPath = Path(runDirectory)
    summaryText = json.dumps(summary, indent=2)
    _ReplaceReportFile(runPath / "summary_data.json", summaryText)
    _ReplaceReportFile(runPath / "summary.html", report)
# WriteRunReport
