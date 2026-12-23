"""Failures that say nothing about the code being built or the model building it."""


class InfrastructureError(RuntimeError):
    """The API or the sandbox could not be used: no network, a rejected key, Docker down."""
