"""Shared validation types."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class CheckResult:
    check_name: str
    passed: bool
    severity: Severity
    expected: str | None = None
    actual: str | None = None
    field: str | None = None
    message: str | None = None
