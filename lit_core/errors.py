class LITError(Exception):
    """Base class for errors that are safe to show to a user."""


class InvalidAOIError(LITError):
    """The area of interest is malformed or outside the permitted limits."""


class CoverageError(LITError):
    """The dataset does not cover the area of interest."""


class ProviderError(LITError):
    """An upstream service failed or returned something unusable."""


class PolicyError(LITError):
    """A request would break the zero-cost or data transfer policy."""
