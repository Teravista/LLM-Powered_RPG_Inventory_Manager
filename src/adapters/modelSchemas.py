import json
from dataclasses import dataclass
from pathlib import Path


SCHEMAS_DIRECTORY = Path(__file__).resolve().parent
DND_TOOL_NAMES = {"SearchLocalDndReference", "LookupDndReference"}


# Store the parsed schema documents used by one run.
@dataclass(frozen=True)
class SchemaCatalog:
    storageVersion: int
    storageTools: list[dict]
    dndVersion: int
    dndTools: list[dict]
    jsonResponse: dict

    # Render the resolved tools using the selected adapter's message format.
    #
    # @param includeDndTools Whether to attach the optional D&D tools.
    # @param useAnthropicFormat Whether to use Anthropic's tool definition keys.
    # @return list[dict] - Definitions ready to send with a model request.
    def GetToolSchema(
        self,
        includeDndTools: bool,
        useAnthropicFormat: bool,
    ) -> list[dict]:
        # Archived files can contain D&D tools. Use the separate catalog for those.
        definitions = [
            tool for tool in self.storageTools if tool["function"]["name"] not in DND_TOOL_NAMES
        ]
        if includeDndTools:
            definitions.extend(self.dndTools)
        if not useAnthropicFormat:
            return definitions

        return [
            {
                "name": tool["function"]["name"],
                "description": tool["function"]["description"],
                "input_schema": tool["function"]["parameters"],
            }
            for tool in definitions
        ]
    # GetToolSchema


# Read a JSON schema catalog and identify a missing file by name.
#
# @param path Catalog file selected for this run.
# @return dict - Parsed schema catalog.
def ReadSchemaDocument(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"Schema catalog is unavailable: {path.name}") from error
    if not isinstance(document, dict):
        raise ValueError(f"Schema catalog must contain a JSON object: {path.name}")
    return document
# ReadSchemaDocument


# Get the declared interface version from an already parsed document.
#
# @param document Schema catalog object.
# @param key Field declaring this interface's version.
# @return int - Validated positive interface version.
def ReadVersion(
    document: dict,
    key: str,
) -> int:
    version = document.get(key)
    if type(version) is not int or version < 1:
        raise ValueError(f"{key} must be a positive integer")
    return version
# ReadVersion


# Load the model-visible tool and output schemas once for a benchmark run.
#
# @param storageVersion Archived storage tool version, or None for the active file.
# @return SchemaCatalog - Tool definitions and final JSON output schema with their versions.
def LoadSchemaCatalog(storageVersion: int | None = None) -> SchemaCatalog:
    path = SCHEMAS_DIRECTORY / "AiToolsSchemas.json"
    if storageVersion is not None:
        path = SCHEMAS_DIRECTORY / "schemas_archive" / f"AiToolsSchemas_v{storageVersion}.json"

    storage = ReadSchemaDocument(path)
    resolvedVersion = ReadVersion(storage, "storageToolsVersion")
    if storageVersion is not None and resolvedVersion != storageVersion:
        raise ValueError(f"Storage tool version does not match {path.name}")

    dnd = ReadSchemaDocument(SCHEMAS_DIRECTORY / "DndToolsSchemas.json")
    return SchemaCatalog(
        storageVersion=resolvedVersion,
        storageTools=storage["openai_tools"],
        dndVersion=ReadVersion(dnd, "dndToolsVersion"),
        dndTools=dnd["openai_tools"],
        jsonResponse=GetJsonResponseSchema(),
    )
# LoadSchemaCatalog


# Return the active JSON response schema in its request-facing form.
#
# @return dict - A version, response name, and JSON Schema object.
def GetJsonResponseSchema():
    document = ReadSchemaDocument(SCHEMAS_DIRECTORY / "AiJsonSchemas.json")
    version = ReadVersion(document, "jsonResponseSchemaVersion")
    name = document.get("name")
    schema = document.get("schema")
    if not isinstance(name, str) or not name:
        raise ValueError("JSON response schema name must be a non-empty string")
    if not isinstance(schema, dict):
        raise ValueError("JSON response schema must be an object")
    return {"version": version, "name": name, "schema": schema}
# GetJsonResponseSchema


# Keep the active-schema helpers available to existing code and unit tests.
#
# @param includeDndTools Whether the run exposes D&D reference tools.
# @return value - Get open ai tools schema.
def GetOpenAiToolsSchema(includeDndTools=True):
    return LoadSchemaCatalog().GetToolSchema(includeDndTools, useAnthropicFormat=False)
# GetOpenAiToolsSchema


# Build the active tool definitions in Anthropic format.
#
# @param includeDndTools Whether the run exposes D&D reference tools.
# @return value - Build the active tool definitions in Anthropic format.
def GetAnthropicToolsSchema(includeDndTools=True):
    return LoadSchemaCatalog().GetToolSchema(includeDndTools, useAnthropicFormat=True)
# GetAnthropicToolsSchema


# Read the active rules-tool version from its catalog.
#
# @return value - Read the active rules-tool version from its catalog.
def GetDndToolsVersion():
    return ReadVersion(ReadSchemaDocument(SCHEMAS_DIRECTORY / "DndToolsSchemas.json"), "dndToolsVersion")
# GetDndToolsVersion


# Read the active storage-tool version from its catalog.
#
# @return value - Read the active storage-tool version from its catalog.
def GetStorageToolsVersion():
    return ReadVersion(ReadSchemaDocument(SCHEMAS_DIRECTORY / "AiToolsSchemas.json"), "storageToolsVersion")
# GetStorageToolsVersion


# Read the active structured-output version.
#
# @return value - Read the active structured-output version.
def GetJsonResponseSchemaVersion():
    return GetJsonResponseSchema()["version"]
# GetJsonResponseSchemaVersion
