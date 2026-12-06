"""Domain errors. The HTTP code in each docstring is what the API layer (Phase 1) will return."""


class FieldTicketError(Exception):
    """Base class for all domain errors."""


class AccessDenied(FieldTicketError):
    """403: the actor's role does not permit this action (NFR-02)."""


class InvalidTransition(FieldTicketError):
    """409: the requested status change is not an edge of the case state model (Section 7.3)."""


class ApprovalRequired(FieldTicketError):
    """403: a gated transition was attempted without a valid ApprovalRecord (NFR-11, NFR-12)."""


class StaleVersion(FieldTicketError):
    """409: the case changed since the caller read it (optimistic concurrency)."""


class CaseNotFound(FieldTicketError):
    """404: no case with this id."""


class NotReady(FieldTicketError):
    """422: a step cannot happen yet; .problems lists what is missing."""

    def __init__(self, message: str, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.problems = problems or []


class AuditWriteError(FieldTicketError):
    """The audit event could not be written, so the originating transition is aborted (PR-17)."""
