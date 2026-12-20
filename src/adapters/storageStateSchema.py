import json
from pathlib import Path


SCHEMA_PATH = Path(__file__).with_name("StorageStateSchema.json")


# Read the canonical inventory schema.
#
# @return dict - Inventory definitions and their required fields.
def LoadStorageSchema():
    with SCHEMA_PATH.open("r", encoding="utf-8") as schemaFile:
        return json.load(schemaFile)
# LoadStorageSchema


# Extract the allowed and required fields for inventory validation.
#
# @return value - Extract the allowed and required fields for inventory validation.
def StorageSchemaFields():
    schema = LoadStorageSchema()
    entity = schema["$defs"]["entity"]
    item = schema["$defs"]["item"]
    return {
        "entity_fields": tuple(entity["properties"]),
        "required_entity_fields": tuple(entity["required"]),
        "item_fields": tuple(item["properties"]),
        "required_item_fields": tuple(item["required"]),
    }
# StorageSchemaFields
