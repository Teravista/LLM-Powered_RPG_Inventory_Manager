import argparse
import sys

from src.models.modelRegistry import AdapterKind, MODEL_CONFIGS, ResolveModel
from src.agent.AgentHandlerClass import AgentHandler
from src.agent.requestPolicy import ActiveRequestDeadlineError
from src.configuration.EnvironmentSettingsClass import LoadEnvironment
from src.configuration.runCatalogs import LoadRunCatalogs
from src.benchmark.BenchmarkSessionClass import BenchmarkSession
from src.benchmark.scenarioFiles import ReadScenario, ScenarioSelectionError, SelectScenarios, WaitBetweenCases


APPLICATION_ID = "LLM-Powered RPG Inventory Manager v1.0.0"
DEFAULT_MODEL_KEY = "gemma-4-e4b"
DEFAULT_RUN_MODE = "tools"
DEFAULT_START_CASE = None
DEFAULT_END_CASE = None
DEFAULT_CASE_NUMBER = None
DEFAULT_INCLUDE_DND_TOOLS = True
DEFAULT_PROMPT_VERSION = None
DEFAULT_STORAGE_TOOL_VERSION = None
EXECUTION_ERROR_EXIT_CODE = 1
UNRESOLVED_REQUEST_EXIT_CODE = 124
INTERRUPTED_EXIT_CODE = 130

# Parse the benchmark launch options.
#
# A missing prompt or tool version selects the active catalog. An explicit number
# selects an archived version using the existing catalog rules.
#
# @param argv Argument list, or None to read the process command line.
# @return argparse.Namespace - Parsed benchmark and model options.
def ParseArguments(
    argv: list[str] | None = None,
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Evaluate one model against generated inventory scenarios.",
        epilog=(
            "Runs containing only scored answers exit with 0, even when answers are wrong. "
            f"Any configuration error, provider failure, or runner crash gives exit code {EXECUTION_ERROR_EXIT_CODE}."
        ),
    )
    parser.add_argument("--model", choices=MODEL_CONFIGS, default=DEFAULT_MODEL_KEY)

    # A single case can have a suffix such as 20_1 and takes the place of a start case.
    scenarioSelection = parser.add_mutually_exclusive_group()
    scenarioSelection.add_argument("--case", dest="caseNumber", default=DEFAULT_CASE_NUMBER)
    scenarioSelection.add_argument("--start-case", type=int, default=DEFAULT_START_CASE)
    parser.add_argument("--end-case", type=int, default=DEFAULT_END_CASE)

    # Preserve the existing modes and archive-selection flags for scripts and editor tasks.
    parser.add_argument("--mode", choices=("tools", "json"), default=DEFAULT_RUN_MODE)
    parser.add_argument(
        "--no-dnd", dest="includeDndTools", action="store_false", default=DEFAULT_INCLUDE_DND_TOOLS,
        help="Run tool mode without the D&D reference tools attached.",
    )
    parser.add_argument(
        "--prompt-version", type=int, default=DEFAULT_PROMPT_VERSION,
        help="Load prompts from prompts/archive/prompts_vN.json instead of the live catalog.",
    )
    parser.add_argument(
        "--tool-version", type=int, default=DEFAULT_STORAGE_TOOL_VERSION,
        help="Load storage tools from schemas_archive/AiToolsSchemas_vN.json; below 7, tool mode runs the legacy unphased free loop.",
    )

    return parser.parse_args(argv)
# ParseArguments


# Select catalogs and prepare the benchmark session before starting the case loop.
#
# @param argv Argument list, or None to read the process command line.
# @return tuple - Initialized benchmark session and ordered scenario folder names.
def SetupRun(argv: list[str] | None = None) -> tuple[BenchmarkSession, list[str]]:
    args = ParseArguments(argv)

    # Reject invalid selections before loading provider settings or creating a report folder.
    caseFolders = SelectScenarios(args.start_case, args.end_case, args.caseNumber)

    # Resolve the same catalogs for prompts, provider requests, decoding, and reporting.
    runCatalogs = LoadRunCatalogs(args.prompt_version, args.tool_version)
    environment = LoadEnvironment()
    model = ResolveModel(args.model, environment)
    useTools = args.mode == "tools"
    print(f"\n{APPLICATION_ID}")
    print(f"=== Running {model.info.displayName} in {args.mode.upper()} mode ===")
    dndStatus = "off"
    if useTools and args.includeDndTools:
        dndStatus = "on"
    print(
        f"Adapter: {model.adapterKind.name} | Prompts: P{runCatalogs.prompts.version} "
        f"| Storage tools: ST{runCatalogs.schemas.storageVersion} "
        f"| JSON schema: JS{runCatalogs.schemas.jsonResponse['version']} "
        f"| D&D lookup: {dndStatus} (DNDV{runCatalogs.schemas.dndVersion})"
    )

    # Give the agent its tool definitions and leave scenario scoring with the benchmark.
    useAnthropicFormat = model.adapterKind is AdapterKind.Anthropic
    toolsSchema = []
    if useTools:
        toolsSchema = runCatalogs.schemas.GetToolSchema(args.includeDndTools, useAnthropicFormat)
    agent = AgentHandler(
        runCatalogs, model.createAdapter, useAnthropicFormat, toolsSchema,
        runCatalogs.prompts.GetPrompt("TEST_BASE_SYSTEM_PROMPT"),
    )

    session = BenchmarkSession(model.info, runCatalogs, useTools, args.includeDndTools, agent.ProcessEvent)
    return session, caseFolders
# SetupRun


# Execute the selected cases and save each recorded outcome before the next request.
#
# @param session Initialized benchmark session that owns scoring and output.
# @param caseFolders Ordered names of the ready scenario folders.
def RunBenchmark(
    session: BenchmarkSession,
    caseFolders: list[str],
) -> None:
    caseCount = len(caseFolders)
    interCaseWaitSeconds = 0.0

    try:
        session.WriteReport(caseCount, interCaseWaitSeconds, status="in_progress")
        for caseIndex, caseFolder in enumerate(caseFolders):
            scenario = ReadScenario(caseFolder)
            if scenario is None:
                continue

            session.EvaluateCase(scenario)
            session.WriteReport(caseCount, interCaseWaitSeconds, status="in_progress")
            interCaseWaitSeconds += WaitBetweenCases(caseIndex, caseCount, enabled=session.IsRateLimitingEnabled())

        session.WriteReport(caseCount, interCaseWaitSeconds, status="completed")
    except KeyboardInterrupt:
        session.WriteReport(caseCount, interCaseWaitSeconds, status="interrupted")
        raise
    except ActiveRequestDeadlineError:
        # Preserve the timeout exit code even if the final checkpoint cannot be saved.
        try:
            session.WriteReport(caseCount, interCaseWaitSeconds, status="incomplete")
        except Exception as reportError:
            print(f"Could not save the incomplete report: {reportError}", file=sys.stderr)
        raise
# RunBenchmark


# Launch the benchmark selected on the command line.
#
# @param argv Argument list, or None to read the process command line.
def Main(argv: list[str] | None = None) -> None:
    try:
        session, caseFolders = SetupRun(argv)
    except ScenarioSelectionError as error:
        print(f"Invalid case selection: {error}", file=sys.stderr)
        raise SystemExit(2) from None
    except ValueError as error:
        raise SystemExit(f"Configuration error: {error}") from None

    try:
        RunBenchmark(session, caseFolders)
    except KeyboardInterrupt:
        raise SystemExit(INTERRUPTED_EXIT_CODE) from None
    except ActiveRequestDeadlineError as error:
        print(f"\nBenchmark stopped with a request still unresolved: {error}", file=sys.stderr)
        raise SystemExit(UNRESOLVED_REQUEST_EXIT_CODE) from None

    # Signal recorded execution errors after the full report is saved.
    errorCount = session.GetExecutionErrorCount()
    if errorCount:
        print(
            f"Benchmark completed with execution errors in {errorCount}/{len(caseFolders)} selected cases. "
            "See the run report for details.",
            file=sys.stderr,
        )
        raise SystemExit(EXECUTION_ERROR_EXIT_CODE)
# Main


if __name__ == "__main__":
    Main()
