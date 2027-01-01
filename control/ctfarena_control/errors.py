"""Typed errors used by the control plane.

Each error carries a stable machine-readable ``code`` and an HTTP status code.
Messages must never include flag plaintext or bearer tokens.
"""

from __future__ import annotations


class ArenaError(Exception):
    code = "arena_error"
    status_code = 400

    def __init__(self, code: str | None = None, message: str | None = None) -> None:
        if code:
            self.code = code
        text = message or self.code.replace("_", " ")
        super().__init__(text)


class BadRequestError(ArenaError):
    code = "bad_request"
    status_code = 400


class ValidationError(ArenaError):
    code = "validation_error"
    status_code = 422


class NotFoundError(ArenaError):
    code = "not_found"
    status_code = 404


class ConflictError(ArenaError):
    code = "conflict"
    status_code = 409


class AuthError(ArenaError):
    code = "unauthorized"
    status_code = 401


class ForbiddenError(ArenaError):
    code = "forbidden"
    status_code = 403


class PayloadTooLargeError(ArenaError):
    code = "payload_too_large"
    status_code = 413


class FlagAlreadyIssuedError(ConflictError):
    code = "flag_already_issued"


class InvalidStateError(ConflictError):
    code = "invalid_state"
