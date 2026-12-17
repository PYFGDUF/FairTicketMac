"""Shared, offline train code parsing and classification.

Train prefixes only describe the entered services. They
never imply a seat/berth capability; those depend on the actual order response.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Iterable, Mapping

from .input_parsing import split_multi_value_text


TRAIN_CODE_PATTERN = re.compile(r"^(?:[A-Z][0-9]{1,5}|[0-9]{1,5})$")
# 2026 rules: X/G/T/K are high-speed EMUs, D is power-concentrated, C intercity
# and S suburban. T/K only joined this family in the second batch, so they are
# deliberately excluded from prefix-only decisions below.
EMU_PREFIXES = ("X", "G", "T", "K", "D", "C", "S")
# Legacy 2014 mapping, kept for callers that still need the old EMU family.
HIGH_SPEED_PREFIXES = ("G", "D", "C")
# Safe fallback when a response carries no seat-type codes: these prefixes were
# never used by conventional trains, so treating them as EMU cannot go wrong.
RESPONSE_SAFE_EMU_PREFIXES = ("X", "G", "D", "C", "S")
# First batch of the 2026 numbering reform (confirmed by the operator).
CUTOVER_BATCH1 = date(2026, 11, 25)
_LEGACY_CONVENTIONAL_PREFIXES = ("Z", "T", "K", "Y")
_NEW_CONVENTIONAL_PREFIXES = ("Z", "N", "V", "Y")
# T/K mean 普速 before the reform and 动车组 after the second batch. Without a
# published second-batch date the honest answer is "unknown", never a guess.
_REUSED_PREFIXES = ("T", "K")


def normalize_train_codes(value: Any) -> list[str]:
    """Normalize free text while preserving order and existing list semantics."""

    if value is None:
        return []
    if isinstance(value, str):
        return [item.upper() for item in split_multi_value_text(value)]
    if isinstance(value, Iterable) and not isinstance(value, (Mapping, bytes, bytearray)):
        return [str(item).strip().upper() for item in value if str(item).strip()]
    text = str(value).strip().upper()
    return [text] if text else []


def _coerce_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def classify_train_codes(preferred: Any, as_of: Any = None) -> str | None:
    """Classify entered codes without guessing across the numbering reform.

    ``as_of`` accepts a date or ISO date string. Before 2026-11-25 T/K are
    conventional; afterwards their meaning depends on the unpublished second
    batch, so the result is ``"all"`` (mixed/unknown) rather than a guess.
    """

    trains = normalize_train_codes(preferred)
    if not trains or any(not TRAIN_CODE_PATTERN.fullmatch(code) for code in trains):
        return None
    day = _coerce_date(as_of)
    families: set[str] = set()
    for code in trains:
        prefix = code[0]
        if prefix.isdigit():
            families.add("conventional")
        elif prefix in _REUSED_PREFIXES:
            if day is not None and day < CUTOVER_BATCH1:
                families.add("conventional")
            else:
                families.add("ambiguous")
        elif prefix in _NEW_CONVENTIONAL_PREFIXES:
            families.add("conventional")
        elif prefix in EMU_PREFIXES:
            families.add("high_speed")
        elif prefix in _LEGACY_CONVENTIONAL_PREFIXES:
            # Kept for unknown legacy letters only; Y is already covered above.
            families.add("conventional")
        else:
            families.add("conventional")
    if "ambiguous" in families:
        return "all"
    return next(iter(families)) if len(families) == 1 else "all"


def train_number_hint(train_code: str, train_date: Any = None) -> str | None:
    """Explain a missing train code during the 2026 numbering transition.

    The hint only changes wording; callers must keep the entered code and the
    matching scope exactly as requested.
    """

    code = str(train_code or "").strip().upper()
    if not TRAIN_CODE_PATTERN.fullmatch(code):
        return None
    day = _coerce_date(train_date)
    if day is None:
        return None
    prefix = code[0]
    if day < CUTOVER_BATCH1:
        if prefix in ("N", "V"):
            return "N/V 字头自 2026-11-25 起启用，所选乘车日期仍使用旧车次（K/T/Z 或纯数字）"
        return None
    if prefix in _REUSED_PREFIXES or prefix.isdigit():
        return ("2026-11-25 起普速车次已改为 Z/N/V（原 T→N，原 K/无字头→V），"
                "请核对新车次；12 月下旬起 K/T 字头将转作动车组")
    return None


def is_reused_prefix(train_code: str) -> bool:
    """Whether a code uses a letter that changes meaning across the reform."""

    code = str(train_code or "").strip().upper()
    return bool(code) and code[0] in _REUSED_PREFIXES
