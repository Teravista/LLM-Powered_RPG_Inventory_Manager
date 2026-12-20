import json
import sys
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR.parent))
from src.adapters.storageStateSchema import StorageSchemaFields
from src.benchmark.scenarioFiles import BENCHMARK_DATA_DIRECTORY, SCENARIOS_DIRECTORY

BASE_PATH = SCENARIOS_DIRECTORY
EASY_SCENARIOS_PATH = BENCHMARK_DATA_DIRECTORY / "TestScenarios_easy.json"
COMPLEX_SCENARIOS_PATH = BENCHMARK_DATA_DIRECTORY / "TestScenarios_complex.json"
SCENARIO_PATHS = [
    EASY_SCENARIOS_PATH,
    COMPLEX_SCENARIOS_PATH,
    BENCHMARK_DATA_DIRECTORY / "TestScenarios_function_use.json",
    BENCHMARK_DATA_DIRECTORY / "TestScenarios_logic_limit.json",
    BENCHMARK_DATA_DIRECTORY / "TestScenarios_dnd_knowledge.json",
    BENCHMARK_DATA_DIRECTORY / "TestScenarios_absolute_limiteds.json",
]
MAX_INLINE_LENGTH = 120
VALID_COMPLEXITIES = {"low", "medium", "high"}
VALID_ENTITY_TYPES = {"player", "npc"}
REQUIRED_FIELDS = ("operationCount", "initial", "expected", "event")
STORAGE_FIELDS = StorageSchemaFields()


# Remove runtime identifiers from an authored fixture snapshot.
#
# @param state Inventory snapshot or record being examined.
# @return value - Remove runtime identifiers from an authored fixture snapshot.
def StripStorageIds(state):
    for entity in state.get("entities", {}).values():
        if not isinstance(entity, dict):
            continue
        entity.pop("entityId", None)
        for item in entity.get("inventory", {}).values():
            if isinstance(item, dict):
                item.pop("itemId", None)
    return state
# StripStorageIds


# Check entity and item records before writing a fixture.
#
# @param state Inventory snapshot or record being examined.
# @param caseId Case id.
# @param stateName State name.
def ValidateState(
    state,
    caseId,
    stateName,
):
    if not isinstance(state, dict) or set(state) != {"entities"}:
        raise ValueError(f"{caseId}/{stateName} must contain only 'entities'")
    if not isinstance(state["entities"], dict):
        raise ValueError(f"{caseId}/{stateName} entities must be an object")
    for entityName, entity in state["entities"].items():
        if not isinstance(entityName, str) or not entityName.strip():
            raise ValueError(f"{caseId}/{stateName} has an invalid entity name")
        if not isinstance(entity, dict):
            raise ValueError(f"{caseId}/{stateName}/{entityName} must be an object")
        if not all(field in entity for field in STORAGE_FIELDS["required_entity_fields"]):
            raise ValueError(f"{caseId}/{stateName}/{entityName} is missing required entity fields")
        if entity.get("entityName") != entityName:
            raise ValueError(f"{caseId}/{stateName}/{entityName} has a mismatched entityName")
        if entity.get("entityType") not in VALID_ENTITY_TYPES:
            raise ValueError(f"{caseId}/{stateName}/{entityName} has an invalid entityType")
        if not isinstance(entity.get("inventory"), dict):
            raise ValueError(f"{caseId}/{stateName}/{entityName} must have an inventory object")
        for itemName, item in entity["inventory"].items():
            if not isinstance(item, dict) or not all(field in item for field in STORAGE_FIELDS["required_item_fields"]):
                raise ValueError(f"{caseId}/{stateName}/{entityName}/{itemName} must have a description")
# ValidateState


# Read and validate the configured authored benchmark cases.
#
# @return value - Read and validate the configured authored benchmark cases.
def LoadScenarios():
    scenarios = []
    for scenariosPath in SCENARIO_PATHS:
        if not scenariosPath.exists():
            continue
        with scenariosPath.open("r", encoding="utf-8") as scenariosFile:
            scenarios.extend(
                case for case in json.load(scenariosFile)
                if all(field in case for field in REQUIRED_FIELDS)
            )
    for case in scenarios:
        if case.get("complexity") not in VALID_COMPLEXITIES:
            raise ValueError(
                f"{case.get('id', 'Unknown case')} complexity must be one of "
                f"{sorted(VALID_COMPLEXITIES)}"
            )
        StripStorageIds(case["initial"])
        StripStorageIds(case["expected"])
        ValidateState(case.get("initial"), case.get("id", "Unknown case"), "initial")
        ValidateState(case.get("expected"), case.get("id", "Unknown case"), "expected")
    return sorted(scenarios, key=lambda case: int(str(case["id"]).split("_")[-1]))
# LoadScenarios


# Format scenario data with compact entries and readable nesting.
#
# @param value Value.
# @param indent Indent.
# @return value - Format scenario data with compact entries and readable nesting.
def FormatJson(
    value,
    indent=0,
):
    compact = json.dumps(value, separators=(",", ":"))
    # item dicts (identified by itemId) always stay inline regardless of length
    if isinstance(value, dict) and "itemId" in value:
        return compact
    if len(compact) <= MAX_INLINE_LENGTH:
        return compact

    if isinstance(value, dict):
        if not value:
            return "{}"
        pieces = []
        childIndent = " " * (indent + 2)
        for key, childValue in value.items():
            childText = FormatJson(childValue, indent + 2)
            pieces.append(f'{childIndent}{json.dumps(key)}: {childText}')
        return "{\n" + ",\n".join(pieces) + "\n" + (" " * indent) + "}"

    if isinstance(value, list):
        if not value:
            return "[]"
        pieces = []
        childIndent = " " * (indent + 2)
        for childValue in value:
            pieces.append(f"{childIndent}{FormatJson(childValue, indent + 2)}")
        return "[\n" + ",\n".join(pieces) + "\n" + (" " * indent) + "]"

    return compact
# FormatJson


# Rewrite an authored scenario file in place using the fixture formatter.
#
# For cases with all required fields, remove runtime entityId and itemId
# values from both the initial and expected inventories before formatting.
#
# @param jsonPath Path to the authored JSON collection.
def WriteJsonFile(jsonPath):
    if not jsonPath.exists():
        return
    with jsonPath.open("r", encoding="utf-8") as jsonFile:
        data = json.load(jsonFile)
    for case in data:
        if all(field in case for field in REQUIRED_FIELDS):
            StripStorageIds(case["initial"])
            StripStorageIds(case["expected"])
    with jsonPath.open("w", encoding="utf-8") as jsonFile:
        jsonFile.write(FormatJson(data) + "\n")
# WriteJsonFile

# Normalize the source collections and rebuild the individual case folders.
def GenerateScenarios():
    scenarios = LoadScenarios()
    for scenariosPath in SCENARIO_PATHS:
        WriteJsonFile(scenariosPath)
    BASE_PATH.mkdir(parents=True, exist_ok=True)
    for case in scenarios:
        caseDir = BASE_PATH / case['id']
        caseDir.mkdir(parents=True, exist_ok=True)

        metadata = {
            "id": case["id"],
            "aiGenerated": case["aiGenerated"],
            "complexity": case["complexity"],
            "goal": case["goal"],
            "expectedActionResult": case["expectedActionResult"],
            "operationCount": case["operationCount"],
        }
        with (caseDir / 'metadata.json').open('w', encoding='utf-8') as f:
            f.write(FormatJson(metadata) + "\n")
        
        with (caseDir / 'initial_state.json').open('w', encoding='utf-8') as f:
            f.write(FormatJson(case['initial']) + "\n")
            
        with (caseDir / 'expected_final_state.json').open('w', encoding='utf-8') as f:
            f.write(FormatJson(case['expected']) + "\n")
            
        with (caseDir / 'event.txt').open('w', encoding='utf-8') as f:
            f.write(case['event'])
# GenerateScenarios
            
if __name__ == '__main__':
    GenerateScenarios()
    print("Scenarios generated successfully.")
