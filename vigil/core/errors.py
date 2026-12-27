"""Domain-level exceptions with user-safe messages."""

from __future__ import annotations


class VigilError(Exception):
    """Base error for predictable, user-facing failures."""

    def __init__(self, message: str = "Something went wrong.") -> None:
        super().__init__(message)
        self.message = message


class UserError(VigilError):
    """The request cannot be completed; the message is safe to show."""


class AccessDenied(UserError):
    """The actor is not allowed to perform this command."""


class HierarchyError(UserError):
    """Discord role hierarchy, ownership or immunity prevents the action."""


class ValidationError(UserError):
    """A configuration value is invalid."""


class ConfigurationError(VigilError):
    """Required configuration is missing or inconsistent."""


class SanctionError(VigilError):
    """A moderation or automated sanction could not be applied."""


class JailError(SanctionError):
    """The jail subsystem could not complete an operation."""


class MuteError(SanctionError):
    """The mute subsystem could not complete an operation."""


class LockdownError(VigilError):
    """A channel lockdown could not be applied or reverted."""


class NotFoundError(UserError):
    """Requested entity does not exist."""
