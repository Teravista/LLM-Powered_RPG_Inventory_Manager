"""Lossless strict-output representation of the canonical inventory state.

Named maps become arrays. Optional fields use null for absence; arbitrary
objects (flags/properties) are JSON-encoded strings to avoid open schemas.
"""
import copy
import json

from .storageStateSchema import LoadStorageSchema


# Build the wire schema for complete inventory replacement.
#
# @param storageSchema Canonical schema used to decode inventory fields.
# @return dict - Structured-output schema matching the inventory decoder.
def BuildResponseSchema(storageSchema=None):
    if storageSchema is None:
        storageSchema = LoadStorageSchema()
    canonical = storageSchema["$defs"]

    # Adapt canonical fields to the provider's structured-output format.
    #
    # @param definition Canonical schema for one record type.
    # @return value - Adapt canonical fields to the provider's structured-output format.
    def GetWireFields(definition):
        result = copy.deepcopy(definition["properties"])
        for name, spec in result.items():
            if name == "inventory":
                continue
            if spec["type"] == "object":
                spec.clear()
                spec.update(type="string", description=(
                    "A JSON-encoded object preserving all keys and nested values. "
                    "Use the string '{}' for an empty object, null only when absent."
                ))
            if name not in definition["required"]:
                spec["type"] = [spec["type"], "null"]
            if name in {"entityId", "itemId"}:
                spec["description"] = (
                    "Copy the existing storage-owned ID exactly, including on a full transfer. "
                    "Use null for a new entity/item or newly split stack; never invent an ID."
                )
        return result
    # GetWireFields

    # Require all declared transport fields and reject undeclared keys.
    #
    # @param properties Properties.
    # @return value - Require all declared transport fields and reject undeclared keys.
    def MakeClosedSchema(properties):
        return {"type": "object", "properties": properties,
                "required": list(properties), "additionalProperties": False}
    # MakeClosedSchema

    itemFields = {"itemName": {"type": "string", "minLength": 1},
                   **GetWireFields(canonical["item"])}
    entityFields = GetWireFields(canonical["entity"])
    entityFields["inventory"] = {"type": "array", "items": MakeClosedSchema(itemFields)}
    return MakeClosedSchema({"entities": {"type": "array", "items": MakeClosedSchema(entityFields)}})
# BuildResponseSchema


# Reject duplicate keys before constructing a decoded JSON object.
#
# @param pairs Pairs.
# @return value - Reject duplicate keys before constructing a decoded JSON object.
def _UniqueObject(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key '{key}'")
        result[key] = value
    return result
# _UniqueObject


# Reject constants outside the supported JSON format.
#
# @param value Value.
def _InvalidConstant(value):
    raise ValueError(f"non-JSON numeric constant '{value}'")
# _InvalidConstant


# Parse JSON while rejecting duplicate keys and non-finite constants.
#
# @param text Text.
# @return value - Parse JSON while rejecting duplicate keys and non-finite constants.
def _LoadJson(text):
    return json.loads(text, object_pairs_hook=_UniqueObject,
                      parse_constant=_InvalidConstant)
# _LoadJson


# Check a decoded value against the supported schema constraints.
#
# @param value Value.
# @param spec Spec.
# @param path Location in the response used in validation errors.
def _ValidateValue(
    value,
    spec,
    path,
):
    types = spec.get("type")
    if isinstance(types, list):
        types = types
    else:
        types = [types]
    matches = {
        "null": value is None, "string": isinstance(value, str),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "boolean": isinstance(value, bool), "array": isinstance(value, list),
        "object": isinstance(value, dict),
    }
    if not any(matches.get(kind, False) for kind in types):
        raise ValueError(f"{path} must have type {types}")
    if value is None:
        return
    if "enum" in spec and value not in spec["enum"]:
        raise ValueError(f"{path} has an invalid value")
    if isinstance(value, str) and spec.get("minLength", 0) > 0:
        if len(value.strip()) < spec["minLength"]:
            raise ValueError(f"{path} must be nonblank")
    if "minimum" in spec and value < spec["minimum"]:
        raise ValueError(f"{path} must be at least {spec['minimum']}")
    if isinstance(value, list):
        for index, element in enumerate(value):
            _ValidateValue(element, spec["items"], f"{path}[{index}]")
    if isinstance(value, dict):
        properties = spec.get("properties", {})
        if not set(spec.get("required", [])) <= set(value):
            raise ValueError(f"{path} is missing required fields")
        if spec.get("additionalProperties") is False and set(value) - set(properties):
            raise ValueError(f"{path} contains unsupported fields")
        for key, child in value.items():
            if key in properties:
                _ValidateValue(child, properties[key], f"{path}.{key}")
# _ValidateValue


# Decode JS3 and validate types/identity before StorageSystem commits it.
#
# @param responseText Raw model output to decode into inventory.
# @param initialState Inventory snapshot before processing the event.
# @param responseSchema Optional wire schema for the final model response.
# @param storageSchema Canonical schema used to decode inventory fields.
# @return dict - Validated inventory state ready for storage.
def DecodeStorageResponse(
    responseText,
    initialState=None,
    *,
    responseSchema=None,
    storageSchema=None,
):
    """Decode JS3 and validate types/identity before StorageSystem commits it."""
    # The benchmark passes the same response contract it sent to the provider.
    if storageSchema is None:
        storageSchema = LoadStorageSchema()
    if responseSchema is None:
        responseSchema = BuildResponseSchema(storageSchema)
    response = _LoadJson(responseText)
    _ValidateValue(response, responseSchema, "response")
    canonical = storageSchema["$defs"]
    knownEntities = set()
    knownItems = set()
    if initialState is not None:
        for entity in initialState.get("entities", {}).values():
            knownEntities.add(entity.get("entityId"))
            knownItems.update(item.get("itemId") for item in entity["inventory"].values())

    # Decode optional fields and nested object strings for inventory storage.
    #
    # @param raw Raw.
    # @param definition Canonical schema for one record type.
    # @param excluded Fields that the enclosing record provides separately.
    # @return value - Decode optional fields and nested object strings for inventory storage.
    def DecodeFields(
        raw,
        definition,
        excluded,
    ):
        result = {}
        for name, spec in definition["properties"].items():
            if name in excluded or raw[name] is None:
                continue
            value = raw[name]
            if spec["type"] == "object":
                value = _LoadJson(value)
                _ValidateValue(value, spec, name)
            result[name] = value
        return result
    # DecodeFields

    entities = {}
    usedEntities = set()
    usedItems = set()
    for rawEntity in response["entities"]:
        entity = DecodeFields(rawEntity, canonical["entity"], {"inventory"})
        name = entity["entityName"]
        entityId = entity.get("entityId")
        if name in entities:
            raise ValueError(f"duplicate entityName '{name}'")
        if entityId is not None:
            if entityId in usedEntities:
                raise ValueError(f"duplicate entityId '{entityId}'")
            if initialState is not None and entityId not in knownEntities:
                raise ValueError(f"unknown entityId '{entityId}'; use null for a new entity")
            usedEntities.add(entityId)
        inventory = {}
        for rawItem in rawEntity["inventory"]:
            itemName = rawItem["itemName"]
            if itemName in inventory:
                raise ValueError(f"duplicate itemName '{itemName}' on '{name}'")
            item = DecodeFields(rawItem, canonical["item"], set())
            itemId = item.get("itemId")
            if itemId is not None:
                if itemId in usedItems:
                    raise ValueError(f"duplicate itemId '{itemId}'")
                if initialState is not None and itemId not in knownItems:
                    raise ValueError(f"unknown itemId '{itemId}'; use null for a new item")
                usedItems.add(itemId)
            inventory[itemName] = item
        entity["inventory"] = inventory
        entities[name] = entity
    return {"entities": entities}
# DecodeStorageResponse
