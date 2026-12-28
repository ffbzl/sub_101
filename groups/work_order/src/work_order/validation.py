"""Input validation and time helpers shared by the module."""

from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from typing import Any, Sequence

from .errors import InvalidRequestError

EMPLOYEE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,23}$")

MAX_SIGNATURE_LENGTH = 512
MAX_TITLE_LENGTH = 120
MAX_DESCRIPTION_LENGTH = 4000
MAX_NOTE_LENGTH = 1000
MAX_RECORD_CONTENT_LENGTH = 2000
MAX_RESOLUTION_LENGTH = 2000
MAX_ACTOR_ID_LENGTH = 128
MAX_ACTOR_NAME_LENGTH = 64
MAX_DEPARTMENT_LENGTH = 48
MAX_SKILL_LENGTH = 32
MAX_SKILLS = 20
MAX_PARTS = 50
MAX_PART_NAME_LENGTH = 80
MAX_PART_UNIT_LENGTH = 16
MAX_NAME_CHARS = 32


def clean_single_line(
    value: Any,
    field: str,
    *,
    min_len: int = 1,
    max_len: int = 200,
) -> str:
    """Collapse whitespace and reject empty/oversized/control-containing text."""

    if not isinstance(value, str):
        raise InvalidRequestError(f"{field} must be a string")
    collapsed = " ".join(value.strip().split())
    if len(collapsed) < min_len or len(collapsed) > max_len:
        raise InvalidRequestError(
            f"{field} length must be between {min_len} and {max_len} characters"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in collapsed):
        raise InvalidRequestError(f"{field} contains control characters")
    return collapsed


def clean_multiline(
    value: Any,
    field: str,
    *,
    min_len: int = 0,
    max_len: int = MAX_RECORD_CONTENT_LENGTH,
) -> str:
    """Normalize CRLF, trim outer whitespace and reject disallowed controls."""

    if not isinstance(value, str):
        raise InvalidRequestError(f"{field} must be a string")
    text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) < min_len or len(text) > max_len:
        raise InvalidRequestError(
            f"{field} length must be between {min_len} and {max_len} characters"
        )
    for ch in text:
        code = ord(ch)
        if (code < 32 and ch not in ("\n", "\t")) or code == 127:
            raise InvalidRequestError(f"{field} contains control characters")
    return text


def optional_single_line(
    value: Any,
    field: str,
    *,
    max_len: int = 200,
) -> str | None:
    if value is None:
        return None
    return clean_single_line(value, field, min_len=1, max_len=max_len)


def require_signature(value: Any, field: str = "signature") -> str:
    """Keep the model signature verbatim (no case folding or trimming)."""

    if not isinstance(value, str) or not value.strip():
        raise InvalidRequestError(f"{field} must be a non-empty string")
    if len(value) > MAX_SIGNATURE_LENGTH:
        raise InvalidRequestError(
            f"{field} must be at most {MAX_SIGNATURE_LENGTH} characters"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise InvalidRequestError(f"{field} contains control characters")
    return value


def require_employee_id(value: Any, field: str = "employee_id") -> str:
    if not isinstance(value, str) or not EMPLOYEE_ID_RE.fullmatch(value):
        raise InvalidRequestError(
            f"{field} must be 2-24 letters/digits/underscore/hyphen "
            "and start with a letter or digit"
        )
    return value


def require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise InvalidRequestError(f"{field} must be a boolean")
    return value


def require_int(
    value: Any,
    field: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidRequestError(f"{field} must be an integer")
    if minimum is not None and value < minimum:
        raise InvalidRequestError(f"{field} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise InvalidRequestError(f"{field} must be <= {maximum}")
    return value


def require_positive_int(value: Any, field: str) -> int:
    return require_int(value, field, minimum=1)


def require_finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidRequestError(f"{field} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise InvalidRequestError(f"{field} must be a finite number")
    return result


def optional_finite_number(value: Any, field: str) -> float | None:
    if value is None:
        return None
    return require_finite_number(value, field)


def require_positive_quantity(value: Any, field: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidRequestError(f"{field} must be a positive finite number")
    if not math.isfinite(float(value)) or float(value) <= 0:
        raise InvalidRequestError(f"{field} must be a positive finite number")
    return value


def clean_skills(value: Any, field: str = "skills") -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise InvalidRequestError(f"{field} must be an array of strings")
    result: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        cleaned = clean_single_line(
            item, f"{field}[{index}]", min_len=1, max_len=MAX_SKILL_LENGTH
        )
        if cleaned in seen:
            continue
        seen.add(cleaned)
        result.append(cleaned)
    if len(result) > MAX_SKILLS:
        raise InvalidRequestError(f"{field} contains more than {MAX_SKILLS} entries")
    return result


def clean_department(value: Any, field: str = "department") -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidRequestError(f"{field} must be a string or null")
    if not value.strip():
        return None
    return clean_single_line(value, field, min_len=1, max_len=MAX_DEPARTMENT_LENGTH)


def parse_iso_datetime(value: Any, field: str) -> datetime:
    """Parse an ISO-8601 timestamp; naive values are interpreted as UTC."""

    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as exc:
            raise InvalidRequestError(f"{field} must be an ISO-8601 timestamp") from exc
    else:
        raise InvalidRequestError(f"{field} must be an ISO-8601 timestamp")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_datetime(value: datetime) -> str:
    """Render a UTC timestamp with millisecond precision."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def enum_value(value: Any, field: str, allowed: Sequence[str]) -> str:
    """Accept an enum, its string value, or a plain string in ``allowed``."""

    raw = getattr(value, "value", value)
    if not isinstance(raw, str) or raw not in allowed:
        raise InvalidRequestError(
            f"{field} must be one of: {', '.join(allowed)}"
        )
    return raw
