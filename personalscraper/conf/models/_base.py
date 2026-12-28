"""Base model for all config models.

All models use ``extra='forbid'`` to catch typos and prevent accidental secret
placement in the config file.
"""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, model_validator


class _StrictModel(BaseModel):
    """Base model that forbids extra fields.

    All concrete config models inherit from this to catch typos early and
    prevent secrets from being accidentally placed in config.json5.

    Attributes:
        retired_keys: The keys of the section that nothing reads any more. A file written before
            their removal still holds them: they are ignored, never refused, and left in the file.
    """

    model_config = ConfigDict(extra="forbid")

    retired_keys: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="before")
    @classmethod
    def _ignore_retired_keys(cls, data: object) -> object:
        """Drop the section's retired keys before validation.

        Args:
            data: The raw section.

        Returns:
            The section without its retired keys; anything else, an unknown key included, is left to
            validation.
        """
        if not cls.retired_keys or not isinstance(data, dict):
            return data
        return {key: value for key, value in data.items() if key not in cls.retired_keys}
