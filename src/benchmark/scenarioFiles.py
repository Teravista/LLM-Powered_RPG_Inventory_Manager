import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BENCHMARK_DATA_DIRECTORY = PROJECT_ROOT / "benchmarkData"
SCENARIOS_DIRECTORY = BENCHMARK_DATA_DIRECTORY / "scenarios"
SCENARIO_FILES = ("metadata.json", "initial_state.json", "expected_final_state.json", "event.txt")
CASE_COOLDOWN_SECONDS = 30


# A requested selection cannot be satisfied by the runnable scenarios on disk.
class ScenarioSelectionError(ValueError):
    pass


# One scenario as read from disk. Only scoring uses expectedState and metadata.
@dataclass(frozen=True)
class BenchmarkScenario:
    caseId: str
    initialState: dict[str, Any]
    expectedState: dict[str, Any]
    eventText: str
    metadata: dict[str, Any]


# Read the primary numeric part of a case folder to preserve suite ordering.
#
# @param caseFolder Case folder path, including its case_N name.
# @return int - The leading case number, before any suffix such as _1.
def ScenarioNumber(caseFolder: Path) -> int:
    return int(caseFolder.name.split("_")[1])
# ScenarioNumber


# Find the complete scenarios for one case or the requested inclusive range.
#
# A range includes available scenarios between its endpoints. Only explicitly
# supplied endpoints must match a runnable primary case number.
#
# @param startCase First requested primary number, or None to start at case 1.
# @param endCase Last primary case number, or None for the rest of the suite.
# @param caseNumber Exact case identifier without the case_ prefix, or None for a range.
# @return list[str] - Names of the complete scenarios in benchmark order.
def SelectScenarios(
    startCase: int | None,
    endCase: int | None,
    caseNumber: str | None,
) -> list[str]:
    if caseNumber is not None and (startCase is not None or endCase is not None):
        raise ScenarioSelectionError("Use either --case or a case range.")

    firstNumber = 1
    if startCase is not None:
        firstNumber = startCase
    if firstNumber < 1 or (endCase is not None and endCase < 1):
        raise ScenarioSelectionError("Case numbers must be positive.")
    if endCase is not None and firstNumber > endCase:
        raise ScenarioSelectionError(f"Start case {firstNumber} cannot be after end case {endCase}.")
    if not SCENARIOS_DIRECTORY.is_dir():
        raise ScenarioSelectionError("No runnable benchmark cases were found.")

    orderedFolders = sorted(
        (folder for folder in SCENARIOS_DIRECTORY.iterdir()
         if folder.is_dir() and re.fullmatch(r"case_[0-9]+(?:_.+)?", folder.name)),
        key=ScenarioNumber,
    )
    readyFolders = []
    readyNumbers = set()

    # Keep exact ID matching for --case and primary-number matching for ranges.
    for caseFolder in orderedFolders:
        number = ScenarioNumber(caseFolder)
        if caseNumber is not None:
            if caseFolder.name != f"case_{caseNumber}":
                continue
        elif number < firstNumber or (endCase is not None and number > endCase):
            continue

        # An unfinished fixture has no expected result for the benchmark to score.
        if all((caseFolder / name).is_file() for name in SCENARIO_FILES):
            readyFolders.append(caseFolder.name)
            readyNumbers.add(number)
        else:
            print(f"[SKIP] {caseFolder.name}: scenario is not filled yet")

    if caseNumber is not None and not readyFolders:
        raise ScenarioSelectionError(f"Case {caseNumber} does not exist or is incomplete.")
    for endpoint in (startCase, endCase):
        if endpoint is not None and endpoint not in readyNumbers:
            raise ScenarioSelectionError(f"Case {endpoint} does not exist or is incomplete.")
    if not readyFolders:
        raise ScenarioSelectionError("No runnable benchmark cases were found.")

    return readyFolders
# SelectScenarios


# Load the event, inventory snapshots, and metadata for a selected scenario.
#
# @param caseFolder Name of a directory returned by SelectScenarios.
# @return BenchmarkScenario - Event inputs and separate scoring data.
# @return None - The case directory disappeared after selection.
def ReadScenario(caseFolder: str) -> BenchmarkScenario | None:
    casePath = SCENARIOS_DIRECTORY / caseFolder
    if not casePath.is_dir():
        return None

    # Use the encoding already written by the scenario generator.
    metadata = {}
    metadataPath = casePath / "metadata.json"
    if metadataPath.is_file():
        metadata = json.loads(metadataPath.read_text(encoding="utf-8"))

    initialState = json.loads((casePath / "initial_state.json").read_text(encoding="utf-8"))
    expectedState = json.loads((casePath / "expected_final_state.json").read_text(encoding="utf-8"))
    eventText = (casePath / "event.txt").read_text(encoding="utf-8")
    return BenchmarkScenario(caseFolder, initialState, expectedState, eventText, metadata)
# ReadScenario


# Pace a rate-limited benchmark between cases.
#
# @param caseIndex Zero-based index of the completed case.
# @param caseCount Number of selected cases.
# @param enabled Whether the selected model uses inter-case pacing.
# @return float - Seconds of cooldown recorded for the run summary.
def WaitBetweenCases(
    caseIndex: int,
    caseCount: int,
    enabled: bool = True,
) -> float:
    if not enabled or caseIndex >= caseCount - 1:
        return 0.0

    print(f"  Waiting {CASE_COOLDOWN_SECONDS}s before next case to reduce API rate-limit pressure...")
    time.sleep(CASE_COOLDOWN_SECONDS)
    return float(CASE_COOLDOWN_SECONDS)
# WaitBetweenCases
