"""Errors that cross module boundaries.

The worker decides what to do with a job by the error class alone:
a RetryableError puts the job back on the queue with backoff, anything
else fails it for good.
"""


class EffortLensError(Exception):
    pass


class RetryableError(EffortLensError):
    """The outside world misbehaved. Trying again later may work."""


class LLMUnavailable(RetryableError):
    """Timeout, rate limit, 5xx or connection error from the model provider."""


class SourceUnavailable(RetryableError):
    """Timeout, rate limit or 5xx from the ticket source."""


class NotifierUnavailable(RetryableError):
    """Timeout, rate limit or 5xx from the notifier."""


class LLMInvalidOutput(EffortLensError):
    """The model answered, but not with valid labels, even after one retry.

    The ticket is stored as unscored. Retrying the job would not help.
    """


class TicketNotFound(EffortLensError):
    pass
