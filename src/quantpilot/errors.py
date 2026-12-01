"""Stable exception boundaries shared by the CLI and future adapters."""


class QuantPilotError(Exception):
    """Base class for expected application failures."""


class ConfigurationError(QuantPilotError):
    """Configuration cannot be read or violates the supported schema."""


class LoggingError(QuantPilotError):
    """A requested logging destination cannot be initialized."""


class DataValidationError(QuantPilotError, ValueError):
    """Input or provider data violates a domain contract."""


class DataFetchError(QuantPilotError):
    """A provider cannot satisfy a data request; this is not an empty result."""


class ProviderUnavailableError(DataFetchError):
    """A provider is unavailable or is not configured."""


class CacheError(QuantPilotError):
    """Base class for explicit cache policy, integrity and storage failures."""


class CacheCorruptError(CacheError):
    """A cache exists but violates its integrity or data contract."""


class CacheIncompatibleError(CacheError):
    """A cache uses an unsupported format or normalization version."""


class CacheUnavailableError(CacheError):
    """Storage access or atomic publication failed."""


class CacheConflictError(CacheError):
    """A concurrent writer or changed revision prevents a safe publication."""


class CachePolicyError(CacheError):
    """The selected offline/freshness/update policy cannot satisfy the request."""


class IndicatorValidationError(DataValidationError):
    """Indicator parameters, input metadata or output alignment violate the contract."""


class IndicatorCalculationError(QuantPilotError):
    """A valid indicator request cannot be computed under the fixed numeric policy."""
