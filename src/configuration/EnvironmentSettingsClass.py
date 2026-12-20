import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit

from dotenv import dotenv_values


PROJECT_ROOT = Path(__file__).resolve().parents[2]


# Own the per-run settings lookup. Process values take precedence over .env aliases.
@dataclass(frozen=True)
class EnvironmentSettings:
    processValues_: Mapping[str, str] = field(repr=False)
    fileValues_: Mapping[str, str | None] = field(repr=False)

    # Freeze both mappings with the same key casing as the host environment.
    def __post_init__(self) -> None:
        processValues = dict(self.processValues_)
        fileValues = dict(self.fileValues_)
        if os.name == "nt":
            processValues = {key.upper(): value for key, value in processValues.items()}
            fileValues = {key.upper(): value for key, value in fileValues.items()}

        object.__setattr__(self, "processValues_", MappingProxyType(processValues))
        object.__setattr__(self, "fileValues_", MappingProxyType(fileValues))
    # __post_init__

    # Read a provider setting by primary name and any supported historical names.
    #
    # @param name Current key in the environment or project .env.
    # @param aliases Alternate keys in descending preference.
    # @param default Fallback when no nonempty value is configured.
    # @return str - The selected nonempty value or the supplied default.
    # @return None - No value is available and no default was supplied.
    def Get(
        self,
        name: str,
        *aliases: str,
        default: str | None = None,
    ) -> str | None:
        for source in (self.processValues_, self.fileValues_):
            for key in (name, *aliases):
                if os.name == "nt":
                    key = key.upper()
                value = source.get(key)
                if value is not None and value.strip():
                    return value
        return default
    # Get

    # Require a credential or deployment setting for the selected model.
    #
    # @param name Required configuration key.
    # @param aliases Alternate keys accepted for this setting.
    # @return str - Configured value, kept out of errors and diagnostics.
    def Require(
        self,
        name: str,
        *aliases: str,
    ) -> str:
        value = self.Get(name, *aliases)
        if value is None:
            raise ValueError(f"Set {name} in the process environment or the project .env")
        return value
    # Require

    # Read an HTTP endpoint while keeping invalid connection values out of errors.
    #
    # @param name Current endpoint setting.
    # @param aliases Historical endpoint setting names.
    # @param default Built-in endpoint used when there is no override.
    # @return str - Valid absolute HTTP or HTTPS endpoint.
    def GetEndpoint(
        self,
        name: str,
        *aliases: str,
        default: str,
    ) -> str:
        value = self.Get(name, *aliases, default=default)
        try:
            endpoint = urlsplit(value)
            if endpoint.scheme in {"http", "https"} and endpoint.hostname and endpoint.username is None:
                return value
        except ValueError:
            pass
        raise ValueError(f"{name} must be an absolute HTTP or HTTPS URL without embedded credentials")
    # GetEndpoint


# Read the project .env once and snapshot the process environment for this launch.
#
# @param projectRoot Directory holding the optional .env file.
# @return EnvironmentSettings - Read-only settings without changes to os.environ.
def LoadEnvironment(projectRoot: Path = PROJECT_ROOT) -> EnvironmentSettings:
    processValues = dict(os.environ)
    fileValues = dotenv_values(projectRoot / ".env", encoding="utf-8")
    return EnvironmentSettings(processValues, fileValues)
# LoadEnvironment
