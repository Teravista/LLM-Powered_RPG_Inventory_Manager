from collections import defaultdict
from typing import Any, Dict, Tuple


Placement = Tuple[str, str, str, str]


# Read the entity records from a state snapshot.
#
# @param state Inventory snapshot or record being examined.
# @return Dict[str, Any] - Read the entity records from a state snapshot.
def _EntityRecords(state: Dict[str, Any]) -> Dict[str, Any]:
    entities = state.get("entities", {})
    if not isinstance(entities, dict):
        return {}
    return {
        entityId: entity.get("entityType")
        for entityId, entity in entities.items()
        if isinstance(entity, dict)
    }
# _EntityRecords


# Count occurrences of each item name across the snapshots.
#
# @param states Inventory snapshots included in the comparison.
# @return Dict[str, int] - Count occurrences of each item name across the snapshots.
def _ItemNameCounts(states: tuple[Dict[str, Any], ...]) -> Dict[str, int]:
    counts = defaultdict(int)
    for state in states:
        stateCounts = defaultdict(int)
        entities = state.get("entities", {})
        if not isinstance(entities, dict):
            continue
        for entity in entities.values():
            if not isinstance(entity, dict):
                continue
            inventory = entity.get("inventory", {})
            if not isinstance(inventory, dict):
                continue
            for itemName in inventory:
                stateCounts[itemName] += 1
        for itemName, count in stateCounts.items():
            counts[itemName] = max(counts[itemName], count)
    return counts
# _ItemNameCounts


# Find repeated names that can be compared using their item IDs.
#
# @param states Inventory snapshots included in the comparison.
# @param counts Totals grouped by the associated identifier.
# @return set[str] - Find repeated names that can be compared using their item IDs.
def _ItemNamesWithStableIds(
    states: tuple[Dict[str, Any], ...],
    counts: Dict[str, int],
) -> set[str]:
    stableNames = set()
    for itemName, count in counts.items():
        if count < 2:
            continue
        found = []
        for state in states:
            for entity in state.get("entities", {}).values():
                if not isinstance(entity, dict):
                    continue
                item = entity.get("inventory", {}).get(itemName)
                if isinstance(item, dict):
                    found.append(item.get("itemId"))
        if found and all(isinstance(itemId, str) and itemId.strip() for itemId in found):
            stableNames.add(itemName)
    return stableNames
# _ItemNamesWithStableIds


# Index normalized inventory records by their placement.
#
# @param state Inventory snapshot or record being examined.
# @param duplicateItemNames Names whose placement records need stable item IDs.
# @param includeDescriptions Whether descriptions participate in this comparison variant.
# @return Dict[Placement, Any] - Index normalized inventory records by their placement.
def _InventoryRecords(
    state: Dict[str, Any],
    duplicateItemNames: set[str],
    includeDescriptions: bool = True,
) -> Dict[Placement, Any]:
    records = {}
    entities = state.get("entities", {})
    if not isinstance(entities, dict):
        return records
    for entityId, entity in entities.items():
        if not isinstance(entity, dict):
            continue
        entityType = entity.get("entityType", "unknown")
        inventory = entity.get("inventory", {})
        if not isinstance(inventory, dict):
            continue
        for itemName, itemState in inventory.items():
            if isinstance(itemState, dict):
                itemState = dict(itemState)
                itemState.pop("tags", None)
                itemState.pop("properties", None)
                itemState.pop("type", None)
                itemState.pop("combinableWith", None)
                itemState.pop("consumable", None)
                itemState.pop("equipped", None)
                itemState.pop("origin", None)
                if not includeDescriptions:
                    itemState.pop("description", None)
                itemState.setdefault("quantity", 1)
                if itemName not in duplicateItemNames:
                    itemState.pop("itemId", None)
            if itemName in duplicateItemNames and isinstance(itemState, dict):
                itemId = itemState.get("itemId")
            else:
                itemId = None
            records[(entityType, entityId, itemId, itemName)] = itemState
    return records
# _InventoryRecords


# Count entities, players, NPCs, and inventory entries.
#
# @param state Inventory snapshot or record being examined.
# @param records Records.
# @return Dict[str, int] - Count entities, players, NPCs, and inventory entries.
def _StateCounts(
    state: Dict[str, Any],
    records: Dict[Placement, Any],
) -> Dict[str, int]:
    entities = state.get("entities", {})
    if not isinstance(entities, dict):
        entities = {}
    return {
        "entities": len(entities),
        "players": sum(
            isinstance(entity, dict) and entity.get("entityType") == "player"
            for entity in entities.values()
        ),
        "NPCs": sum(
            isinstance(entity, dict) and entity.get("entityType") == "npc"
            for entity in entities.values()
        ),
        "items": len(records),
    }
# _StateCounts


# Compare the expected and observed entities and types.
#
# @param expectedState Reference inventory supplied by the benchmark fixture.
# @param finalState Observed inventory after processing the event.
# @return Dict[str, Any] - Compare the expected and observed entities and types.
def _EntityDifferences(
    expectedState: Dict[str, Any],
    finalState: Dict[str, Any],
) -> Dict[str, Any]:
    expectedEntities = expectedState.get("entities", {})
    finalEntities = finalState.get("entities", {})
    if not isinstance(expectedEntities, dict):
        expectedEntities = {}
    if not isinstance(finalEntities, dict):
        finalEntities = {}

    expectedIds = set(expectedEntities)
    finalIds = set(finalEntities)
    commonIds = expectedIds & finalIds
    return {
        "missing_entities": [
            {
                "entityId": entityId,
                "expected_type": expectedEntities[entityId].get("entityType"),
            }
            for entityId in sorted(expectedIds - finalIds)
        ],
        "extra_entities": [
            {
                "entityId": entityId,
                "actual_type": finalEntities[entityId].get("entityType"),
            }
            for entityId in sorted(finalIds - expectedIds)
        ],
        "entityType_mismatches": [
            {
                "entityId": entityId,
                "expected": expectedEntities[entityId].get("entityType"),
                "actual": finalEntities[entityId].get("entityType"),
            }
            for entityId in sorted(commonIds)
            if expectedEntities[entityId].get("entityType")
            != finalEntities[entityId].get("entityType")
        ],
    }
# _EntityDifferences


# Format a placement for the comparison report.
#
# @param placement Placement.
# @return str - Format a placement for the comparison report.
def _PlacementLabel(placement: Placement) -> str:
    entityType, entityId, itemId, itemName = placement
    return f"{entityType}/{entityId}/{itemName}"
# _PlacementLabel


# Match absent and extra placements that refer to the same item.
#
# @param missing Missing.
# @param extra Extra.
# @param expectedRecords Expected records.
# @param finalRecords Final records.
# @return value - Match absent and extra placements that refer to the same item.
def _PairMisplaced(
    missing,
    extra,
    expectedRecords,
    finalRecords,
):
    missingByName = defaultdict(list)
    extraByName = defaultdict(list)
    for placement in missing:
        missingByName[placement[3]].append(placement)
    for placement in extra:
        extraByName[placement[3]].append(placement)

    misplaced = []
    pairedMissing = set()
    pairedExtra = set()
    for itemName in sorted(set(missingByName) & set(extraByName)):
        expectedLocations = sorted(missingByName[itemName])
        actualLocations = sorted(extraByName[itemName])
        for expectedPlacement, actualPlacement in zip(expectedLocations, actualLocations):
            misplaced.append({
                "item": itemName,
                "expected": _PlacementLabel(expectedPlacement),
                "actual": _PlacementLabel(actualPlacement),
                "expected_state": expectedRecords[expectedPlacement],
                "actual_state": finalRecords[actualPlacement],
            })
            pairedMissing.add(expectedPlacement)
            pairedExtra.add(actualPlacement)

    return misplaced, missing - pairedMissing, extra - pairedExtra
# _PairMisplaced


# Calculate one comparison variant from indexed snapshots.
#
# @param initial Comparison records from before the event.
# @param expected Comparison records for the authored result.
# @param final Comparison records for the observed result.
# @param initialEntities Initial entities.
# @param expectedEntities Expected entities.
# @param finalEntities Final entities.
# @param operationCount Number of operations recorded in the scenario metadata.
# @param expectedActionResult Authored classification of the action's intended result.
# @return Dict[str, Any] - Calculate one comparison variant from indexed snapshots.
def _CalculateVariant(
    initial: Dict[Placement, Any],
    expected: Dict[Placement, Any],
    final: Dict[Placement, Any],
    initialEntities: Dict[str, Any],
    expectedEntities: Dict[str, Any],
    finalEntities: Dict[str, Any],
    operationCount: Any,
    expectedActionResult: str,
) -> Dict[str, Any]:
    expectedKeys = set(expected)
    finalKeys = set(final)
    commonKeys = expectedKeys & finalKeys
    correct = {key for key in commonKeys if expected[key] == final[key]}
    stateMismatches = commonKeys - correct
    missing = expectedKeys - finalKeys
    extra = finalKeys - expectedKeys
    misplaced, missing, extra = _PairMisplaced(missing, extra, expected, final)

    placementDenominator = len(expectedKeys | finalKeys)
    if placementDenominator == 0:
        placementAccuracy = 100.0
    else:
        placementAccuracy = 100.0 * len(correct) / placementDenominator

    allKeys = set(initial) | expectedKeys | finalKeys
    expectedChanged = {key for key in allKeys if initial.get(key) != expected.get(key)}
    actualChanged = {key for key in allKeys if initial.get(key) != final.get(key)}
    affected = expectedChanged | actualChanged

    allEntityIds = set(initialEntities) | set(expectedEntities) | set(finalEntities)
    expectedChangedEntities = {
        entityId
        for entityId in allEntityIds
        if initialEntities.get(entityId) != expectedEntities.get(entityId)
    }
    actualChangedEntities = {
        entityId
        for entityId in allEntityIds
        if initialEntities.get(entityId) != finalEntities.get(entityId)
    }
    affectedEntities = expectedChangedEntities | actualChangedEntities

    if expectedActionResult == "failure":
        if isinstance(operationCount, int) and operationCount > 0:
            planned = operationCount
        else:
            planned = 1
        actualChangeCount = len(actualChanged) + len(actualChangedEntities)
        transitionAccuracy = 100.0 * max(0.0, 1.0 - (actualChangeCount / planned))
        transitionCorrect = actualChangeCount == 0
    else:
        correctTransitions = sum(final.get(key) == expected.get(key) for key in affected)
        correctEntityTransitions = sum(
            finalEntities.get(entityId) == expectedEntities.get(entityId)
            for entityId in affectedEntities
        )
        affectedCount = len(affected) + len(affectedEntities)
        if not affectedCount:
            transitionAccuracy = 100.0
        else:
            transitionAccuracy = 100.0 * (correctTransitions + correctEntityTransitions) / affectedCount
        transitionCorrect = final == expected and finalEntities == expectedEntities

    return {
        "placement_accuracy_percent": round(placementAccuracy, 2),
        "transition_accuracy_percent": round(transitionAccuracy, 2),
        "transition_correct": transitionCorrect,
        "expected_changed_positions": len(expectedChanged) + len(expectedChangedEntities),
        "actual_changed_positions": len(actualChanged) + len(actualChangedEntities),
        "correctly_placed_items": len(correct),
        "misplaced_items": misplaced,
        "missing_items": [
            {
                "placement": _PlacementLabel(key),
                "expected": expected[key],
                "actual": None,
            }
            for key in sorted(missing)
        ],
        "extra_items": [
            {
                "placement": _PlacementLabel(key),
                "expected": None,
                "actual": final[key],
            }
            for key in sorted(extra)
        ],
        "item_state_mismatches": [
            {
                "placement": _PlacementLabel(key),
                "expected": expected[key],
                "actual": final[key],
            }
            for key in sorted(stateMismatches)
        ],
    }
# _CalculateVariant


# Score the initial, expected, and observed inventory states.
#
# @param initialState Inventory snapshot before processing the event.
# @param expectedState Reference inventory supplied by the benchmark fixture.
# @param finalState Observed inventory after processing the event.
# @param operationCount Number of operations recorded in the scenario metadata.
# @param expectedActionResult Authored classification of the action's intended result.
# @return dict - Snapshot counts and metrics for both comparison variants.
def CalculateBenchmarkMetrics(
    initialState: Dict[str, Any],
    expectedState: Dict[str, Any],
    finalState: Dict[str, Any],
    operationCount: Any,
    expectedActionResult: str,
) -> Dict[str, Any]:
    itemNameCounts = _ItemNameCounts((initialState, expectedState, finalState))
    identityItemNames = _ItemNamesWithStableIds(
        (initialState, expectedState, finalState), itemNameCounts
    )
    initial = _InventoryRecords(initialState, identityItemNames)
    expected = _InventoryRecords(expectedState, identityItemNames)
    final = _InventoryRecords(finalState, identityItemNames)
    initialEntities = _EntityRecords(initialState)
    expectedEntities = _EntityRecords(expectedState)
    finalEntities = _EntityRecords(finalState)
    initialWithoutDescriptions = _InventoryRecords(
        initialState, identityItemNames, includeDescriptions=False
    )
    expectedWithoutDescriptions = _InventoryRecords(
        expectedState, identityItemNames, includeDescriptions=False
    )
    finalWithoutDescriptions = _InventoryRecords(
        finalState, identityItemNames, includeDescriptions=False
    )

    entityDifferences = _EntityDifferences(expectedState, finalState)
    metrics = {
        "counts": {
            "initial": _StateCounts(initialState, initial),
            "expected": _StateCounts(expectedState, expected),
            "final": _StateCounts(finalState, final),
        },
        "ignoring_descriptions": _CalculateVariant(
            initialWithoutDescriptions,
            expectedWithoutDescriptions,
            finalWithoutDescriptions,
            initialEntities,
            expectedEntities,
            finalEntities,
            operationCount,
            expectedActionResult,
        ),
        "including_descriptions": _CalculateVariant(
            initial,
            expected,
            final,
            initialEntities,
            expectedEntities,
            finalEntities,
            operationCount,
            expectedActionResult,
        ),
    }
    for variant in ("ignoring_descriptions", "including_descriptions"):
        metrics[variant].update(entityDifferences)
    return metrics
# CalculateBenchmarkMetrics
