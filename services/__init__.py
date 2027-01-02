"""Service layer: all business logic and SQL live here, never in the UI."""


class ServiceError(Exception):
    """Raised by services for expected, user-facing problems.

    The ``message`` is safe to show directly to the librarian.
    """


class OperationCancelled(Exception):
    """Raised when a user cancels a long-running streaming operation."""
