import json
import uuid
from typing import Any, Dict, Optional

from src.adapters.storageStateSchema import StorageSchemaFields


# Own current inventory state and implement the stable model-facing tool contract.
class StorageSystem:
    VALID_ENTITY_TYPES = ("player", "npc")
    VALID_ENTITY_FIELDS = ("location", "flags")
    _SCHEMA_FIELDS = StorageSchemaFields()
    VALID_ENTITY_FIELDS = tuple(
        field for field in _SCHEMA_FIELDS["entity_fields"]
        if field not in {"entityId", "entityName", "entityType", "inventory"}
    )
    VALID_ITEM_FIELDS = _SCHEMA_FIELDS["item_fields"]

    # Initialize the inventory from a validated snapshot or start with empty storage.
    #
    # @param initial_state Optional serialized inventory to load at construction.
    def __init__(self, initial_state: str | None = None):
        """
        initial_state: JSON string representing the initial storage state.
        If None, initializes an empty state.
        """
        self.state = {"entities": {}}
        if initial_state:
            self.LoadState(initial_state)
    # __init__

    # Validate a complete inventory snapshot before replacing live state.
    #
    # @param stateJson Serialized inventory snapshot to validate and load.
    def LoadState(self, stateJson: str):
        try:
            state = json.loads(stateJson)
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON state provided: {error}")

        # Publish the new snapshot only after every entity and item has been validated.
        self._ValidateState(state)
        self.state = state
    # LoadState

    # Validate inventory records and supply missing storage identifiers.
    #
    # @param state Inventory snapshot or record being examined.
    @classmethod
    def _ValidateState(cls, state: Any) -> None:
        if not isinstance(state, dict) or set(state) != {"entities"}:
            raise ValueError("State must be an object containing only 'entities'.")
        entities = state["entities"]
        if not isinstance(entities, dict):
            raise ValueError("State 'entities' must be an object.")
        itemIds = set()
        entityIds = set()
        for entityName, entity in entities.items():
            if not isinstance(entityName, str) or not entityName.strip():
                raise ValueError("Every entity name must be a non-empty string.")
            if not isinstance(entity, dict):
                raise ValueError(f"Entity '{entityName}' must be an object.")
            if entity.get("entityName") != entityName:
                raise ValueError(f"Entity '{entityName}' must contain matching entityName.")
            entityId = entity.get("entityId")
            if entityId is None:
                entityId = cls._NewId("entity")
                entity["entityId"] = entityId
            if not isinstance(entityId, str) or not entityId.strip():
                raise ValueError(f"Entity '{entityName}' must have a non-empty entityId.")
            if entityId in entityIds:
                raise ValueError(f"entityId '{entityId}' must be globally unique.")
            entityIds.add(entityId)
            if entity.get("entityType") not in cls.VALID_ENTITY_TYPES:
                raise ValueError(
                    f"Entity '{entityId}' must have entityType 'player' or 'npc'."
                )
            if not isinstance(entity.get("inventory"), dict):
                raise ValueError(f"Entity '{entityId}' must have an inventory object.")
            for itemName, item in entity["inventory"].items():
                if not isinstance(itemName, str) or not itemName.strip():
                    raise ValueError(f"Entity '{entityId}' has an invalid item name.")
                if not isinstance(item, dict):
                    raise ValueError(f"Item '{itemName}' on entity '{entityId}' must be an object.")
                if set(item) - set(cls.VALID_ITEM_FIELDS):
                    raise ValueError(f"Item '{itemName}' on entity '{entityId}' has unknown fields.")
                itemId = item.get("itemId")
                if itemId is None:
                    itemId = cls._NewId("item")
                    item["itemId"] = itemId
                if not isinstance(itemId, str) or not itemId.strip():
                    raise ValueError(f"Item '{itemName}' on entity '{entityId}' must have a non-empty itemId.")
                if itemId in itemIds:
                    raise ValueError(f"itemId '{itemId}' must be globally unique.")
                itemIds.add(itemId)
                fieldError = cls._ValidateItemFields(item)
                if fieldError:
                    raise ValueError(fieldError["message"])
    # _ValidateState

    # Serialize the inventory for staging, reports, and direct clients.
    #
    # @return str - JSON snapshot of the current inventory.
    def GetStateJson(self) -> str:
        return json.dumps(self.state, indent=4)
    # GetStateJson

    # Returns every entity ID and its type.
    #
    # @return dict - Structured inventory result or a tool validation error.
    def GetAllEntities(self) -> Dict[str, Any]:
        """Returns every entity ID and its type."""
        entities = {
            entityName: {
                "entityId": entity["entityId"],
                "entityName": entity["entityName"],
                "entityType": entity["entityType"],
            }
            for entityName, entity in self.state["entities"].items()
        }
        return self._Result(
            True,
            "entities_retrieved",
            "Entities retrieved.",
            entities=entities,
        )
    # GetAllEntities

    # Read the entity summaries for one supported entity type.
    #
    # @param entityType Entity type.
    # @return Dict[str, Any] - Read the entity summaries for one supported entity type.
    def _GetAllEntitiesOfType(self, entityType: str) -> Dict[str, Any]:
        entities = [
            entity["entityId"]
            for entityName, entity in self.state["entities"].items()
            if entity["entityType"] == entityType
        ]
        return self._Result(
            True,
            "entities_retrieved",
            f"Entities of type '{entityType}' retrieved.",
            entities=entities,
        )
    # _GetAllEntitiesOfType

    # Returns the IDs of every entity with entityType 'player'.
    #
    # @return dict - Structured inventory result or a tool validation error.
    def GetAllPlayers(self) -> Dict[str, Any]:
        """Returns the IDs of every entity with entityType 'player'."""
        return self._GetAllEntitiesOfType("player")
    # GetAllPlayers

    # Returns the IDs of every entity with entityType 'npc'.
    #
    # @return dict - Structured inventory result or a tool validation error.
    def GetAllNPCs(self) -> Dict[str, Any]:
        """Returns the IDs of every entity with entityType 'npc'."""
        return self._GetAllEntitiesOfType("npc")
    # GetAllNPCs

    # Create a storage identifier for a newly tracked record.
    #
    # @param prefix Prefix.
    # @return str - Create a storage identifier for a newly tracked record.
    @staticmethod
    def _NewId(prefix: str) -> str:
        return f"{prefix}-{uuid.uuid4()}"
    # _NewId

    # Build a structured tool result with the stable status and message fields.
    #
    # @param success Success.
    # @param code Code.
    # @param message Message.
    # @param data Data.
    # @return Dict[str, Any] - Build a structured tool result with the stable status and message fields.
    @staticmethod
    def _Result(
        success: bool,
        code: str,
        message: str,
        **data: Any,
    ) -> Dict[str, Any]:
        return {"success": success, "code": code, "message": message, **data}
    # _Result

    # Check that a tool argument contains non-whitespace text.
    #
    # @param value Value.
    # @param argumentName Argument name.
    # @return dict - Failure for missing or blank text.
    # @return None - The text is valid for this operation.
    @classmethod
    def _InvalidStringResult(
        cls,
        value: Any,
        argumentName: str,
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(value, str) or not value.strip():
            return cls._Result(
                False,
                "invalid_argument",
                f"{argumentName} must be a non-empty string.",
            )
        return None
    # _InvalidStringResult

    # Reject unsupported entity types.
    #
    # @param entityType Entity type.
    # @return dict - Failure for an unknown type.
    # @return None - The entity type is supported.
    @classmethod
    def _InvalidEntityTypeResult(cls, entityType: Any) -> Optional[Dict[str, Any]]:
        if entityType not in cls.VALID_ENTITY_TYPES:
            return cls._Result(
                False,
                "invalid_entityType",
                "entityType must be exactly 'player' or 'npc'.",
            )
        return None
    # _InvalidEntityTypeResult

    # Check item metadata before writing it into storage.
    #
    # @param fields Fields.
    # @return dict - Failure for an invalid metadata field.
    # @return None - The item fields can be stored.
    @classmethod
    def _ValidateItemFields(cls, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if "itemId" in fields:
            error = cls._InvalidStringResult(fields["itemId"], "itemId")
            if error:
                return error
        if "description" in fields:
            error = cls._InvalidStringResult(fields["description"], "itemDescription")
            if error:
                return error
        if "type" in fields:
            error = cls._InvalidStringResult(fields["type"], "type")
            if error:
                return error
        if "quantity" in fields:
            quantity = fields["quantity"]
            if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
                return cls._Result(False, "invalid_argument", "quantity must be a positive integer.")
        if "tags" in fields:
            tags = fields["tags"]
            if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
                return cls._Result(False, "invalid_argument", "tags must be a list of strings.")
        if "properties" in fields:
            if not isinstance(fields["properties"], dict):
                return cls._Result(False, "invalid_argument", "properties must be an object.")
        if "combinableWith" in fields:
            combinableWith = fields["combinableWith"]
            if not isinstance(combinableWith, list) or not all(isinstance(name, str) for name in combinableWith):
                return cls._Result(False, "invalid_argument", "combinableWith must be a list of strings.")
        if "consumable" in fields and not isinstance(fields["consumable"], bool):
            return cls._Result(False, "invalid_argument", "consumable must be a boolean.")
        if "equipped" in fields and not isinstance(fields["equipped"], bool):
            return cls._Result(False, "invalid_argument", "equipped must be a boolean.")
        if "origin" in fields:
            error = cls._InvalidStringResult(fields["origin"], "origin")
            if error:
                return error
        return None
    # _ValidateItemFields

    # Reject an invalid or unknown identifier before accessing inventory.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @return dict - Failure for an unknown or invalid identifier.
    # @return None - The entity is valid and exists.
    def _EntityError(self, entityId: Any) -> Optional[Dict[str, Any]]:
        validationError = self._InvalidStringResult(entityId, "entityId")
        if validationError:
            return validationError
        if not any(entity.get("entityId") == entityId for entity in self.state["entities"].values()):
            return self._Result(
                False,
                "entity_not_found",
                f"Entity '{entityId}' was not found.",
            )
        return None
    # _EntityError

    # Find the inventory key for a stable entity identifier.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @return str - Find the inventory key for a stable entity identifier.
    def _EntityKey(self, entityId: str) -> str:
        for entityName, entity in self.state["entities"].items():
            if entity.get("entityId") == entityId:
                return entityName
        raise KeyError(entityId)
    # _EntityKey

    # Adds a new player or NPC with an empty inventory.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param entityType Entity type.
    # @param entityName Entity display name and inventory map key.
    # @return dict - Structured inventory result or a tool validation error.
    def AddEntity(
        self,
        entityId: Optional[str] = None,
        entityType: str = "player",
        entityName: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Adds a new player or NPC with an empty inventory."""
        validationError = self._InvalidEntityTypeResult(entityType)
        if validationError:
            return validationError
        validationError = self._InvalidStringResult(entityId, "entityId")
        if entityId is None:
            entityId = self._NewId("entity")
        elif validationError:
            return validationError
        entities = self.state["entities"]
        if entityId in entities:
            return self._Result(
                False,
                "entity_already_exists",
                f"Entity '{entityId}' already exists.",
            )
        validationError = self._InvalidStringResult(entityName, "entityName")
        if validationError:
            return validationError

        entities[entityName] = {"entityId": entityId, "entityName": entityName, "entityType": entityType, "inventory": {}}
        return self._Result(True, "entity_added", f"Entity '{entityId}' was added as {entityType}.")
    # AddEntity

    # Removes an existing player or NPC and their complete inventory.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @return dict - Structured inventory result or a tool validation error.
    def RemoveEntity(self, entityId: str) -> Dict[str, Any]:
        """Removes an existing player or NPC and their complete inventory."""
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError

        del self.state["entities"][self._EntityKey(entityId)]
        return self._Result(True, "entity_removed", f"Entity '{entityId}' was removed.")
    # RemoveEntity

    # Returns the type and inventory of a specific entity.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @return dict - Structured inventory result or a tool validation error.
    def GetInventory(self, entityId: str) -> Dict[str, Any]:
        """Returns the type and inventory of a specific entity."""
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        entity = self.state["entities"][self._EntityKey(entityId)]
        return self._Result(
            True,
            "inventory_retrieved",
            f"Inventory retrieved for entity '{entityId}'.",
            entityType=entity["entityType"],
            entityId=entity["entityId"],
            entityName=entity["entityName"],
            inventory=entity["inventory"],
        )
    # GetInventory

    # Legacy wrappers, callable only when the runner exposes the v1 tool schema.
    # Removed from the model-facing catalog in Storage Tool V7; retained here so
    # archived v1 schemas remain executable during version-ablation runs.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @return dict - Structured inventory result or a tool validation error.
    def GetPlayerInventory(self, entityId: str) -> Dict[str, Any]:
        """Legacy v1 wrapper: GetInventory restricted to entities of type player."""
        return self._LegacyTypedInventory(entityId, "player")
    # GetPlayerInventory

    # Legacy v1 wrapper: GetInventory restricted to entities of type npc.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @return dict - Structured inventory result or a tool validation error.
    def GetNPCInventory(self, entityId: str) -> Dict[str, Any]:
        """Legacy v1 wrapper: GetInventory restricted to entities of type npc."""
        return self._LegacyTypedInventory(entityId, "npc")
    # GetNPCInventory

    # Apply the player or NPC restriction from an archived tool version.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param expectedType Expected type.
    # @return Dict[str, Any] - Apply the player or NPC restriction from an archived tool version.
    def _LegacyTypedInventory(
        self,
        entityId: str,
        expectedType: str,
    ) -> Dict[str, Any]:
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        entity = self.state["entities"][self._EntityKey(entityId)]
        if entity["entityType"] != expectedType:
            return self._Result(
                False,
                "entity_wrong_type",
                f"Entity '{entityId}' is type '{entity['entityType']}', expected '{expectedType}'.",
            )
        return self.GetInventory(entityId)
    # _LegacyTypedInventory

    # Returns non-inventory entity fields: entityType, location, and flags.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @return dict - Structured inventory result or a tool validation error.
    def GetEntity(self, entityId: str) -> Dict[str, Any]:
        """Returns non-inventory entity fields: entityType, location, and flags."""
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        entity = self.state["entities"][self._EntityKey(entityId)]
        return self._Result(
            True,
            "entity_retrieved",
            f"Entity '{entityId}' retrieved.",
            entityType=entity["entityType"],
            entityId=entity["entityId"],
            entityName=entity["entityName"],
            location=entity.get("location"),
            flags=entity.get("flags", {}),
        )
    # GetEntity

    # Returns the list of item names owned by an entity.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @return dict - Structured inventory result or a tool validation error.
    def ListItems(self, entityId: str) -> Dict[str, Any]:
        """Returns the list of item names owned by an entity."""
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        return self._Result(
            True,
            "items_listed",
            f"Items listed for entity '{entityId}'.",
            itemNames=list(inventory.keys()),
        )
    # ListItems

    # Report the number of units of an item owned by the entity.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param itemName Exact name used to find an item in its owner inventory.
    # @return dict - Structured inventory result or a tool validation error.
    def GetItemQuantity(
        self,
        entityId: str,
        itemName: str,
    ) -> Dict[str, Any]:
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        validationError = self._InvalidStringResult(itemName, "itemName")
        if validationError:
            return validationError

        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        if itemName not in inventory:
            return self._Result(
                False,
                "item_not_found",
                f"Item '{itemName}' was not found on entity '{entityId}'.",
            )
        quantity = inventory[itemName].get("quantity", 1)
        return self._Result(
            True,
            "item_quantity_retrieved",
            f"Entity '{entityId}' has {quantity} of '{itemName}'.",
            quantity=quantity,
        )
    # GetItemQuantity

    # Check whether the entity owns at least the requested quantity.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param itemName Exact name used to find an item in its owner inventory.
    # @param quantity Number of units involved in this operation.
    # @return dict - Structured inventory result or a tool validation error.
    def HasItem(
        self,
        entityId: str,
        itemName: str,
        quantity: int = 1,
    ) -> Dict[str, Any]:
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        validationError = self._InvalidStringResult(itemName, "itemName")
        if validationError:
            return validationError
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            return self._Result(False, "invalid_argument", "quantity must be a positive integer.")

        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        if itemName in inventory:
            ownedQuantity = inventory[itemName].get("quantity", 1)
        else:
            ownedQuantity = 0
        hasItem = ownedQuantity >= quantity
        ownershipLabel = "does not have"
        if hasItem:
            ownershipLabel = "has"
        return self._Result(
            True,
            "item_presence_checked",
            f"Entity '{entityId}' {ownershipLabel} at least {quantity} of '{itemName}'.",
            has_item=hasItem,
        )
    # HasItem

    # Return the inventory record for the selected name and owner.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param itemName Exact name used to find an item in its owner inventory.
    # @return dict - Structured inventory result or a tool validation error.
    def GetItemDetails(
        self,
        entityId: str,
        itemName: str,
    ) -> Dict[str, Any]:
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        validationError = self._InvalidStringResult(itemName, "itemName")
        if validationError:
            return validationError

        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        if itemName not in inventory:
            return self._Result(
                False,
                "item_not_found",
                f"Item '{itemName}' was not found on entity '{entityId}'.",
            )
        return self._Result(
            True,
            "item_found",
            f"Item '{itemName}' was found on entity '{entityId}'.",
            item=inventory[itemName],
        )
    # GetItemDetails

    # Adds an item to an entity's inventory. quantity, itemType, tags, properties,
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param itemName Exact name used to find an item in its owner inventory.
    # @param itemDescription Item description.
    # @param itemId Stable inventory identifier for the selected item.
    # @param quantity Number of units involved in this operation.
    # @param itemType Item type.
    # @param tags Tags.
    # @param properties Properties.
    # @param combinableWith Combinable with.
    # @param consumable Consumable.
    # @param equipped Equipped.
    # @param origin Origin.
    # @return dict - Structured inventory result or a tool validation error.
    def AddItem(
        self,
        entityId: str,
        itemName: str,
        itemDescription: str,
        itemId: Optional[str] = None,
        quantity: Optional[int] = None,
        itemType: Optional[str] = None,
        tags: Optional[list] = None,
        properties: Optional[dict] = None,
        combinableWith: Optional[list] = None,
        consumable: Optional[bool] = None,
        equipped: Optional[bool] = None,
        origin: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Adds an item to an entity's inventory. quantity, itemType, tags, properties,
        combinableWith, consumable, equipped, and origin are optional;
        when omitted the stored item only carries description, preserving prior behavior.
        Returns a structured operation result.
        """
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        if itemId is None:
            itemId = self._NewId("item")
        for value, argumentName in (
            (itemName, "itemName"),
            (itemDescription, "itemDescription"),
        ):
            validationError = self._InvalidStringResult(value, argumentName)
            if validationError:
                return validationError

        optionalFields: Dict[str, Any] = {"itemId": itemId}
        if quantity is not None:
            optionalFields["quantity"] = quantity
        if itemType is not None:
            optionalFields["type"] = itemType
        if tags is not None:
            optionalFields["tags"] = tags
        if properties is not None:
            optionalFields["properties"] = properties
        if combinableWith is not None:
            optionalFields["combinableWith"] = combinableWith
        if consumable is not None:
            optionalFields["consumable"] = consumable
        if equipped is not None:
            optionalFields["equipped"] = equipped
        if origin is not None:
            optionalFields["origin"] = origin
        fieldError = self._ValidateItemFields(optionalFields)
        if fieldError:
            return fieldError

        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        if any(
            item.get("itemId") == itemId
            for entity in self.state["entities"].values()
            for item in entity["inventory"].values()
            if isinstance(item, dict)
        ):
            return self._Result(False, "itemId_already_exists", f"itemId '{itemId}' already exists.")
        inventory[itemName] = {"description": itemDescription, **optionalFields}
        return self._Result(
            True,
            "item_added",
            f"Item '{itemName}' was added to entity '{entityId}'.",
        )
    # AddItem

    # Removes an item from an entity's inventory. When quantity is omitted, the
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param itemName Exact name used to find an item in its owner inventory.
    # @param quantity Number of units involved in this operation.
    # @return dict - Structured inventory result or a tool validation error.
    def RemoveItem(
        self,
        entityId: str,
        itemName: str,
        quantity: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Removes an item from an entity's inventory. When quantity is omitted, the
        entire item entry is removed, preserving prior behavior. When quantity is
        given, it is decremented from the item's tracked quantity (implicitly 1
        when untracked), removing the entry entirely once it reaches zero.
        Returns a structured operation result.
        """
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        validationError = self._InvalidStringResult(itemName, "itemName")
        if validationError:
            return validationError

        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        if itemName not in inventory:
            return self._Result(
                False,
                "item_not_found",
                f"Item '{itemName}' was not found on entity '{entityId}'.",
            )

        if quantity is None:
            del inventory[itemName]
            return self._Result(
                True,
                "item_removed",
                f"Item '{itemName}' was removed from entity '{entityId}'.",
            )

        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            return self._Result(False, "invalid_argument", "quantity must be a positive integer.")

        item = inventory[itemName]
        currentQuantity = item.get("quantity", 1)
        if quantity > currentQuantity:
            return self._Result(
                False,
                "insufficient_item_quantity",
                f"Entity '{entityId}' only has {currentQuantity} of '{itemName}'.",
            )
        if quantity == currentQuantity:
            del inventory[itemName]
        else:
            item["quantity"] = currentQuantity - quantity
        return self._Result(
            True,
            "item_removed",
            f"Removed {quantity} of '{itemName}' from entity '{entityId}'.",
        )
    # RemoveItem

    # Updates one or more fields (description, quantity, type, tags, properties) of an owned item.
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param itemName Exact name used to find an item in its owner inventory.
    # @param fields Fields.
    # @return dict - Structured inventory result or a tool validation error.
    def UpdateItem(
        self,
        entityId: str,
        itemName: str,
        **fields: Any,
    ) -> Dict[str, Any]:
        """Updates one or more fields (description, quantity, type, tags, properties) of an owned item."""
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        validationError = self._InvalidStringResult(itemName, "itemName")
        if validationError:
            return validationError

        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        if itemName not in inventory:
            return self._Result(
                False,
                "item_not_found",
                f"Item '{itemName}' was not found on entity '{entityId}'.",
            )
        if not fields:
            return self._Result(False, "invalid_argument", "At least one field must be provided to update.")
        unknownFields = set(fields) - set(self.VALID_ITEM_FIELDS)
        if unknownFields:
            return self._Result(
                False,
                "invalid_argument",
                f"Unknown item field(s): {', '.join(sorted(unknownFields))}.",
            )
        fieldError = self._ValidateItemFields(fields)
        if fieldError:
            return fieldError

        inventory[itemName].update(fields)
        return self._Result(
            True,
            "item_updated",
            f"Item '{itemName}' was updated on entity '{entityId}'.",
        )
    # UpdateItem

    # Moves an owned item, or a tracked partial quantity of it, from one entity to another.
    #
    # @param fromEntityId Identifier of the entity giving an item.
    # @param toEntityId Identifier of the entity receiving an item.
    # @param itemName Exact name used to find an item in its owner inventory.
    # @param quantity Number of units involved in this operation.
    # @return dict - Structured inventory result or a tool validation error.
    def TransferItem(
        self,
        fromEntityId: str,
        toEntityId: str,
        itemName: str,
        quantity: int,
    ) -> Dict[str, Any]:
        """Moves an owned item, or a tracked partial quantity of it, from one entity to another."""
        for entityId in (fromEntityId, toEntityId):
            entityError = self._EntityError(entityId)
            if entityError:
                return entityError
        validationError = self._InvalidStringResult(itemName, "itemName")
        if validationError:
            return validationError
        if fromEntityId == toEntityId:
            return self._Result(False, "invalid_argument", "fromEntityId and toEntityId must be different.")

        sourceInventory = self.state["entities"][self._EntityKey(fromEntityId)]["inventory"]
        if itemName not in sourceInventory:
            return self._Result(
                False,
                "item_not_found",
                f"Item '{itemName}' was not found on entity '{fromEntityId}'.",
            )
        destinationInventory = self.state["entities"][self._EntityKey(toEntityId)]["inventory"]
        sourceItem = sourceInventory[itemName]

        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            return self._Result(False, "invalid_argument", "quantity must be a positive integer.")
        currentQuantity = sourceItem.get("quantity", 1)
        if quantity > currentQuantity:
            return self._Result(
                False,
                "insufficient_item_quantity",
                f"Entity '{fromEntityId}' only has {currentQuantity} of '{itemName}'.",
            )

        if quantity == currentQuantity:
            del sourceInventory[itemName]
        else:
            sourceItem["quantity"] = currentQuantity - quantity

        if itemName in destinationInventory:
            destinationInventory[itemName]["quantity"] = (
                destinationInventory[itemName].get("quantity", 1) + quantity
            )
        else:
            movedItem = dict(sourceItem)
            movedItem["quantity"] = quantity
            if quantity < currentQuantity:
                movedItem["itemId"] = self._NewId("item")
            destinationInventory[itemName] = movedItem
        return self._Result(
            True,
            "item_transferred",
            f"Moved {quantity} of '{itemName}' from '{fromEntityId}' to '{toEntityId}'.",
        )
    # TransferItem

    # Validate a mutable entity field before applying an update.
    #
    # @param fieldName Entity or inventory field to validate or update.
    # @param value Value.
    # @return dict - Failure for an invalid entity field or value.
    # @return None - The field can be updated.
    @classmethod
    def _ValidateEntityField(
        cls,
        fieldName: str,
        value: Any,
    ) -> Optional[Dict[str, Any]]:
        if fieldName == "location":
            return cls._InvalidStringResult(value, "value")
        if fieldName == "flags" and not isinstance(value, dict):
            return cls._Result(False, "invalid_argument", "value must be an object when fieldName is 'flags'.")
        return None
    # _ValidateEntityField

    # Sets an entity-level field: 'location' (string) or 'flags' (object).
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param fieldName Entity or inventory field to validate or update.
    # @param value Value.
    # @return dict - Structured inventory result or a tool validation error.
    def SetEntityField(
        self,
        entityId: str,
        fieldName: str,
        value: Any,
    ) -> Dict[str, Any]:
        """Sets an entity-level field: 'location' (string) or 'flags' (object)."""
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        if fieldName not in self.VALID_ENTITY_FIELDS:
            return self._Result(
                False,
                "invalid_argument",
                f"fieldName must be one of: {', '.join(self.VALID_ENTITY_FIELDS)}.",
            )
        validationError = self._ValidateEntityField(fieldName, value)
        if validationError:
            return validationError

        self.state["entities"][self._EntityKey(entityId)][fieldName] = value
        return self._Result(True, "entity_field_set", f"Set '{fieldName}' on entity '{entityId}'.")
    # SetEntityField

    # Consumes one unit each of item_a and item_b owned by an entity and adds the
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param item_a First source item name in the model-facing tool schema.
    # @param item_b Second source item name in the model-facing tool schema.
    # @param resultItemName Result item name.
    # @param resultItemDescription Result item description.
    # @param resultItemId Result item id.
    # @param resultQuantity Result quantity.
    # @param result_itemType Category of the combined item in the tool schema.
    # @param resultTags Result tags.
    # @param resultProperties Result properties.
    # @return dict - Structured inventory result or a tool validation error.
    def CombineItems(
        self,
        entityId: str,
        item_a: str,
        item_b: str,
        resultItemName: str,
        resultItemDescription: str,
        resultItemId: Optional[str] = None,
        resultQuantity: Optional[int] = None,
        result_itemType: Optional[str] = None,
        resultTags: Optional[list] = None,
        resultProperties: Optional[dict] = None,
    ) -> Dict[str, Any]:
        """
        Consumes one unit each of item_a and item_b owned by an entity and adds the
        model-decided result item in their place. item_a and item_b may be the same
        name when the entity owns at least two of it. A same-name existing result
        item is overwritten, matching AddItem's overwrite behavior.
        """
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        if resultItemId is None:
            resultItemId = self._NewId("item")
        for value, argumentName in (
            (item_a, "item_a"),
            (item_b, "item_b"),
            (resultItemName, "resultItemName"),
            (resultItemDescription, "resultItemDescription"),
        ):
            validationError = self._InvalidStringResult(value, argumentName)
            if validationError:
                return validationError

        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        if item_a not in inventory:
            return self._Result(False, "item_not_found", f"Item '{item_a}' was not found on entity '{entityId}'.")
        if item_a == item_b:
            currentQuantity = inventory[item_a].get("quantity", 1)
            if currentQuantity < 2:
                return self._Result(
                    False,
                    "insufficient_item_quantity",
                    f"Entity '{entityId}' needs two of '{item_a}' to combine it with itself.",
                )
        elif item_b not in inventory:
            return self._Result(False, "item_not_found", f"Item '{item_b}' was not found on entity '{entityId}'.")

        for consumedItemName in (item_a, item_b):
            removeResult = self.RemoveItem(entityId, consumedItemName, quantity=1)
            if not removeResult["success"]:
                return removeResult

        return self.AddItem(
            entityId,
            resultItemName,
            resultItemDescription,
            itemId=resultItemId,
            quantity=resultQuantity,
            itemType=result_itemType,
            tags=resultTags,
            properties=resultProperties,
        )
    # CombineItems

    # Marks an ordinary owned item as used. consumed is required: true removes
    #
    # @param entityId Stable identifier for the entity in storage.
    # @param itemName Exact name used to find an item in its owner inventory.
    # @param consumed Whether the use removes one unit from inventory.
    # @return dict - Structured inventory result or a tool validation error.
    def UseItem(
        self,
        entityId: str,
        itemName: str,
        consumed: bool,
    ) -> Dict[str, Any]:
        """
        Marks an ordinary owned item as used. consumed is required: true removes
        one unit exactly like RemoveItem(entityId, itemName, quantity=1), while
        false leaves the item unchanged and only reports success. This method does
        not infer consumability, modify nested properties, consume patches, or
        create result items.
        """
        entityError = self._EntityError(entityId)
        if entityError:
            return entityError
        validationError = self._InvalidStringResult(itemName, "itemName")
        if validationError:
            return validationError
        if not isinstance(consumed, bool):
            return self._Result(False, "invalid_argument", "consumed must be a boolean.")

        inventory = self.state["entities"][self._EntityKey(entityId)]["inventory"]
        if itemName not in inventory:
            return self._Result(
                False,
                "item_not_found",
                f"Item '{itemName}' was not found on entity '{entityId}'.",
            )
        if not consumed:
            return self._Result(True, "item_used", f"Item '{itemName}' was used by entity '{entityId}'.")
        return self.RemoveItem(entityId, itemName, quantity=1)
    # UseItem
