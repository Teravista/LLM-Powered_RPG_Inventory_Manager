from copy import deepcopy
from typing import Any


NON_AUTHORITATIVE_ITEM_FIELDS = (
    "description", "tags", "properties", "type", "combinableWith", "consumable", "equipped", "origin",
)


# Identify item names whose stable IDs participate in benchmark equality.
#
# @param states Inventory snapshots considered together for one benchmark case.
# @return set[str] - Repeated names for which every record carries a nonempty ID.
def GetIdentityItemNames(states: tuple[dict, ...]) -> set[str]:
    records = {}

    # Compare identity only when the same name occurs across the selected snapshots.
    for state in states:
        for entity in state.get("entities", {}).values():
            if not isinstance(entity, dict) or not isinstance(entity.get("inventory"), dict):
                continue
            for itemName, item in entity["inventory"].items():
                records.setdefault(itemName, []).append(item)

    return {
        itemName for itemName, items in records.items()
        if len(items) > 1 and all(
            isinstance(item, dict) and isinstance(item.get("itemId"), str) and item["itemId"].strip()
            for item in items
        )
    }
# GetIdentityItemNames


# Copy and normalize an inventory snapshot using the benchmark PASS/FAIL rules.
#
# @param state Inventory state to copy before removing non-authoritative fields.
# @param identityItemNames Names that retain their item IDs, or None to infer from this state.
# @return Any - Independent copy for equality comparison and diagnostic output.
def NormalizeStateForComparison(
    state: Any,
    identityItemNames: set[str] | None = None,
) -> Any:
    normalizedState = deepcopy(state)
    if not isinstance(normalizedState, dict):
        return normalizedState

    if identityItemNames is None:
        identityItemNames = GetIdentityItemNames((normalizedState,))

    # Ignore optional metadata while preserving ownership, quantities, and selected IDs.
    for entity in normalizedState.get("entities", {}).values():
        if not isinstance(entity, dict) or not isinstance(entity.get("inventory"), dict):
            continue

        entity.pop("entityId", None)
        entity.pop("location", None)
        if entity.get("flags") == {}:
            entity.pop("flags", None)

        for itemName, item in entity["inventory"].items():
            if not isinstance(item, dict):
                continue

            for fieldName in NON_AUTHORITATIVE_ITEM_FIELDS:
                item.pop(fieldName, None)
            if itemName not in identityItemNames:
                item.pop("itemId", None)
            item.setdefault("quantity", 1)

    return normalizedState
# NormalizeStateForComparison
