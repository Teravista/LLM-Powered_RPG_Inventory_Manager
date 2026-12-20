from dataclasses import dataclass

from src.adapters.modelSchemas import LoadSchemaCatalog, SchemaCatalog
from src.adapters.jsonInventoryResponse import BuildResponseSchema
from src.adapters.storageStateSchema import LoadStorageSchema

from .PromptCatalogClass import LoadPromptCatalog, PromptCatalog


# Hold the versions and content resolved before the first case.
@dataclass(frozen=True)
class RunCatalogs:
    prompts: PromptCatalog
    schemas: SchemaCatalog
    storage: dict


# Resolve the assets shared by the benchmark, model workflows, and JSON decoder.
#
# @param promptVersion Archived prompt version or None for the active catalog.
# @param storageToolsVersion Archived tool version or None for the active catalog.
# @return RunCatalogs - A run's prompt, wire schema, and canonical storage documents.
def LoadRunCatalogs(
    promptVersion: int | None = None,
    storageToolsVersion: int | None = None,
) -> RunCatalogs:
    prompts = LoadPromptCatalog(promptVersion)
    schemas = LoadSchemaCatalog(storageToolsVersion)
    storage = LoadStorageSchema()

    # Reject a wire schema that would disagree with the current inventory decoder.
    if schemas.jsonResponse["schema"] != BuildResponseSchema(storage):
        raise ValueError("The active JSON response schema does not match the inventory decoder")

    return RunCatalogs(prompts, schemas, storage)
# LoadRunCatalogs
