import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType


PROMPTS_DIRECTORY = Path(__file__).resolve().parents[2] / "prompts"
LEGACY_TEMPLATE_FALLBACKS = {
    "TOOL_MODE_INSPECT_PROMPT_TEMPLATE": "TOOL_MODE_USER_PROMPT_TEMPLATE",
    "TOOL_MODE_PLAN_PROMPT_TEMPLATE": "TOOL_MODE_USER_PROMPT_TEMPLATE",
    "TOOL_MODE_AUDIT_PROMPT_TEMPLATE": "TOOL_MODE_USER_PROMPT_TEMPLATE",
    "TOOL_MODE_EXECUTE_PROMPT_TEMPLATE": "TOOL_MODE_USER_PROMPT_TEMPLATE",
    "JSON_MODE_INSPECT_PROMPT_TEMPLATE": "JSON_MODE_USER_PROMPT_TEMPLATE",
    "JSON_MODE_PLAN_PROMPT_TEMPLATE": "JSON_MODE_USER_PROMPT_TEMPLATE",
    "JSON_MODE_AUDIT_PROMPT_TEMPLATE": "JSON_MODE_USER_PROMPT_TEMPLATE",
    "JSON_MODE_PRODUCE_PROMPT_TEMPLATE": "JSON_MODE_USER_PROMPT_TEMPLATE",
}
ITEM_GUIDANCE_KEYS = ("ITEM_FIELD_GUIDANCE", "ITEM_FREE_FORM_GUIDANCE")
DND_GUIDANCE_KEYS = ("DND_LOOKUP_ENFORCEMENT", "DND_REFERENCE_GUIDANCE")


# Own the prompt text resolved for a single run, including archived prompt fallbacks.
@dataclass(frozen=True)
class PromptCatalog:
    version: int
    prompts_: Mapping[str, str]

    # Return the selected prompt with its applicable guidance appended.
    #
    # @param name Key in the resolved prompt catalog.
    # @param includeDndTools Whether the tool-mode request includes D&D lookup tools.
    # @return str - The full prompt for the current request.
    def GetPrompt(
        self,
        name: str,
        includeDndTools: bool = True,
    ) -> str:
        try:
            prompt = self.prompts_[name]
            if name == "TEST_BASE_SYSTEM_PROMPT":
                prompt += "".join(self.prompts_[key] for key in ITEM_GUIDANCE_KEYS)
            if name == "SYSTEM_PROMPT_TOOL_MODE" and includeDndTools:
                prompt += "".join(self.prompts_[key] for key in DND_GUIDANCE_KEYS)
            return prompt
        except KeyError as error:
            raise ValueError(f"Unknown prompt: {name}") from error
    # GetPrompt


# Load and validate one prompt catalog before starting a benchmark.
#
# @param version Archived prompt version, or None for the active file.
# @return PromptCatalog - Read-only prompt text and the version in the file.
def LoadPromptCatalog(version: int | None = None) -> PromptCatalog:
    path = PROMPTS_DIRECTORY / "prompts.json"
    if version is not None:
        path = PROMPTS_DIRECTORY / "archive" / f"prompts_v{version}.json"

    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"Prompt catalog is unavailable: {path.name}") from error
    if not isinstance(catalog, dict):
        raise ValueError(f"Prompt catalog must contain a JSON object: {path.name}")

    resolvedVersion = catalog.get("generalPromptsVersion", catalog.get("general_prompts_version"))
    if type(resolvedVersion) is not int or resolvedVersion < 1:
        raise ValueError("Prompt catalog version must be a positive integer")
    if version is not None and version != resolvedVersion:
        raise ValueError(f"Prompt catalog version does not match {path.name}")
    prompts = catalog.get("prompts")
    if not isinstance(prompts, dict) or any(not isinstance(value, str) or not value for value in prompts.values()):
        raise ValueError("Every catalog prompt must be a non-empty string")

    # Archived experiments used fewer phases and delegated missing text to older templates.
    if version is not None:
        for key, fallback in LEGACY_TEMPLATE_FALLBACKS.items():
            prompts.setdefault(key, prompts.get(fallback, ""))
        for key in ITEM_GUIDANCE_KEYS + DND_GUIDANCE_KEYS:
            prompts.setdefault(key, "")

    return PromptCatalog(resolvedVersion, MappingProxyType(prompts))
# LoadPromptCatalog
