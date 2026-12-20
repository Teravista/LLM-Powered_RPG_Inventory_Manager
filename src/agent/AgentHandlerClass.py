from collections.abc import Callable

from src.configuration.runCatalogs import RunCatalogs
from src.storage.StorageSystemClass import StorageSystem

from .jsonWorkflow import RunJsonWorkflow
from .legacyToolWorkflow import (
    LEGACY_PHASELESS_PROMPT_VERSION,
    LEGACY_PHASELESS_STORAGE_TOOL_VERSION,
    RunLegacyToolWorkflow,
)
from .ToolWorkflowClass import ToolWorkflow


# Run inventory events using the settings and provider selected at startup.
class AgentHandler:
    # Bind the resolved catalogs and adapter factory for one benchmark run.
    #
    # @param runCatalogs Prompt and schema files already resolved for the run.
    # @param createAdapter Factory that creates a fresh provider adapter for a case.
    # @param useAnthropicFormat Whether tool requests use Anthropic content blocks.
    # @param toolsSchema Provider-native tool definitions, empty for JSON mode.
    # @param systemPrompt Base inventory instructions for the selected prompt version.
    def __init__(
        self,
        runCatalogs: RunCatalogs,
        createAdapter: Callable,
        useAnthropicFormat: bool,
        toolsSchema: list[dict],
        systemPrompt: str,
    ) -> None:
        self.runCatalogs_ = runCatalogs
        self.createAdapter_ = createAdapter
        self.useAnthropicFormat_ = useAnthropicFormat
        self.toolsSchema_ = toolsSchema
        self.systemPrompt_ = systemPrompt
    # __init__

    # Dispatch a case to the workflow selected by its mode and catalog versions.
    #
    # @param eventText Scenario event supplied to the model.
    # @param storageSystem Starting inventory to update according to the selected workflow.
    # @return tuple - Error text or None, diagnostic transcript, and execution counters.
    def ProcessEvent(
        self,
        eventText: str,
        storageSystem: StorageSystem,
    ) -> tuple:
        adapter = self.createAdapter_()

        if not self.toolsSchema_:
            return RunJsonWorkflow(
                adapter, storageSystem, eventText, self.systemPrompt_, runCatalogs=self.runCatalogs_,
            )

        # Preserve the immediate-mutation workflow for archived tool experiments.
        if (
            self.runCatalogs_.prompts.version < LEGACY_PHASELESS_PROMPT_VERSION
            or self.runCatalogs_.schemas.storageVersion < LEGACY_PHASELESS_STORAGE_TOOL_VERSION
        ):
            return RunLegacyToolWorkflow(
                adapter, storageSystem, eventText, self.systemPrompt_, self.toolsSchema_, self.runCatalogs_.prompts,
            )

        workflow = ToolWorkflow(adapter, self.runCatalogs_.prompts, self.useAnthropicFormat_)
        return workflow.Run(storageSystem, eventText, self.toolsSchema_, self.systemPrompt_)
    # ProcessEvent
