"""
Build TEST_CASES_SUMMARY.md from the authored scenario collections.
Each row lists the case ID, difficulty, goal, category, expected outcome,
operation count, starting entity count, authorship, and source file.

A draft case needs an id, complexity, and goal. The Filled column marks cases
that contain all four fields required for generation (operationCount, initial,
expected, and event).

The scenario collections use five categories:
- "Basic Action" covers simple actions such as drinking a potion or dropping an item.
- "Function Use" exercises specific tools such as TransferItem and SetEntityField.
- "Logic Limit" tests reasoning across interdependent inventory changes.
- "D&D Knowledge" requires game rules to determine the expected outcome.
- "Absolute Limit" tests large inventories and long sequences of operations.

Usage:
    python -m utilityScripts.generateTestCaseSummary
"""
import json
from pathlib import Path

TEST_CASE_FILES = [
    "benchmarkData/TestScenarios_easy.json",
    "benchmarkData/TestScenarios_complex.json",
    "benchmarkData/TestScenarios_function_use.json",
    "benchmarkData/TestScenarios_logic_limit.json",
    "benchmarkData/TestScenarios_dnd_knowledge.json",
    "benchmarkData/TestScenarios_absolute_limiteds.json",
]

OUTPUT_FILE = "TEST_CASES_SUMMARY.md"

REQUIRED_TO_BE_FILLED = ("operationCount", "initial", "expected", "event")


# Read scenario definitions into rows for the case index.
#
# @param filePath File path.
# @return iterator - Scenario rows with authored metadata and fixture readiness.
def LoadCases(filePath: Path):
    cases = json.loads(filePath.read_text(encoding="utf-8"))
    for case in cases:
        isFilled = all(field in case for field in REQUIRED_TO_BE_FILLED)
        if "initial" in case:
            startingEntityCount = len(case["initial"]["entities"])
        else:
            startingEntityCount = "-"
        completionMark = "✗"
        if isFilled:
            completionMark = "✔"
        yield {
            "source_file": filePath.name,
            "id": case["id"],
            "complexity": case["complexity"],
            "goal": case["goal"],
            "category": case.get("category", "-"),
            "expected_action_result": case.get("expectedActionResult", "-"),
            "operation_count": case.get("operationCount", "-"),
            "starting_entity_count": startingEntityCount,
            "is_ai": case.get("aiGenerated", "-"),
            "is_filled": completionMark,
        }
# LoadCases


# Render scenario summary rows as a Markdown table.
#
# @param rows Rows.
# @return value - Render scenario summary rows as a Markdown table.
def RenderMarkdownTable(rows):
    header = "| Filled | Case | Difficulty | Goal | Category | Expected | Operation Count | Starting Entities | Is AI | Source File |"
    separator = "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
    lines = [header, separator]
    for row in rows:
        lines.append(
            f"| {row['is_filled']} | {row['id']} | {row['complexity']} | {row['goal']} | {row['category']} | "
            f"{row['expected_action_result']} | {row['operation_count']} | {row['starting_entity_count']} | "
            f"{row['is_ai']} | {row['source_file']} |"
        )
    return "\n".join(lines)
# RenderMarkdownTable


# Build the case index from the authored benchmark definitions.
def Main():
    projectRoot = Path(__file__).resolve().parents[1]
    rows = []
    for relativePath in TEST_CASE_FILES:
        filePath = projectRoot / relativePath
        rows.extend(LoadCases(filePath))

    table = RenderMarkdownTable(rows)
    content = (
        "# Test Case Summary\n\n"
        f"Generated from {len(TEST_CASE_FILES)} file(s), {len(rows)} case(s) total. "
        "Regenerate with `python -m utilityScripts.generateTestCaseSummary`.\n\n"
        f"{table}\n"
    )
    (projectRoot / OUTPUT_FILE).write_text(content, encoding="utf-8")
    print(f"Wrote {len(rows)} cases to {OUTPUT_FILE}")
# Main


if __name__ == "__main__":
    Main()
