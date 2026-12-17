import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Tuple

import json5

from .configuration import MONTH_NAMES, SEAT_SPECS, WEEKDAY_NAMES
from .train_policy import RESPONSE_SAFE_EMU_PREFIXES


_MISSING_SEAT_TYPES_WARNED: set[str] = set()


def _display_stock(value: str) -> str:
    return value if value else "--"


def _stock_available(value: str) -> bool:
    return value not in {"", "--", "无", "*", "0"}


def _is_terminal_order_failure(message: Any) -> bool:
    text = str(message or "")
    terminal_markers = (
        "没有足够的票",
        "余票不足",
        "出票失败",
        "占座失败",
        "排队失败",
        "订单提交失败",
        "取消排队",
    )
    if any(marker in text for marker in terminal_markers):
        return True
    return False


def _resolve_submit_seat_code(seat_label: str, ticket: Dict[str, Any]) -> str:
    """Return the order seat code for a label.

    Standing tickets are submitted as either second class ("O") or hard seat
    ("1"). Which one applies is a property of the train's seat inventory, not
    of its prefix: after the 2026 reform T/K may be EMUs while older dates
    still schedule conventional trains. Read the response's seat-type codes
    first and fall back to the prefix only when a legacy/mock response omits
    them.
    """

    if seat_label != "无座":
        return SEAT_SPECS[seat_label].submit_code
    raw_codes = ticket.get("seat_types")
    codes = raw_codes.strip().upper() if isinstance(raw_codes, str) else ""
    if "O" in codes:
        return "O"
    if "1" in codes:
        return "1"
    train_code = str(ticket.get("station_train_code") or "").upper()
    warning_key = str(ticket.get("train_no") or train_code or "unknown")
    if warning_key not in _MISSING_SEAT_TYPES_WARNED:
        _MISSING_SEAT_TYPES_WARNED.add(warning_key)
        logging.warning("%s 缺少有效席别代码，无座提交码按字头回退；请核对 12306 官方余票", train_code or warning_key)
    return "O" if train_code[:1] in RESPONSE_SAFE_EMU_PREFIXES else "1"


def _format_queue_date(train_date: str) -> str:
    parsed = datetime.strptime(train_date, "%Y-%m-%d")
    return (
        f"{WEEKDAY_NAMES[parsed.weekday()]} {MONTH_NAMES[parsed.month]} {parsed.day:02d} "
        f"{parsed.year} 00:00:00 GMT+0800 (中国标准时间)"
    )


def _build_passenger_strings(passengers: List[Dict[str, Any]]) -> Tuple[str, str]:
    passenger_ticket_list = []
    old_passenger_list = []
    for passenger in passengers:
        seat_type = passenger.get("seat_type")
        passenger_type = passenger.get("passenger_type") or "1"
        ticket_type = passenger.get("ticket_type") or passenger_type
        name = passenger.get("passenger_name") or ""
        id_type = passenger.get("passenger_id_type_code") or ""
        id_no = passenger.get("passenger_id_no") or ""
        mobile = passenger.get("mobile_no") or ""
        all_enc = passenger.get("allEncStr") or passenger.get("allEncstr") or ""
        fields = [seat_type, "0", ticket_type, name, id_type, id_no, mobile, "N"]
        if all_enc:
            fields.append(all_enc)
        passenger_ticket_list.append(",".join(str(item) for item in fields))
        old_passenger_list.append(f"{name},{id_type},{id_no},{passenger_type}_")
    return "_".join(passenger_ticket_list), "".join(old_passenger_list)


def _message_from_payload(payload: Dict[str, Any]) -> str:
    messages = payload.get("messages")
    if isinstance(messages, list) and messages:
        return str(messages[0])
    if isinstance(messages, str) and messages:
        return messages
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("errMsg", "msg", "message"):
            if data.get(key):
                return str(data[key])
    for key in ("message", "result_message"):
        if payload.get(key):
            return str(payload[key])
    return str(payload)


def _extract_js_object(text: str, variable_name: str) -> str:
    start = text.find(variable_name)
    if start == -1:
        return ""
    brace_start = text.find("{", start)
    if brace_start == -1:
        return ""
    depth = 0
    quote = ""
    escaped = False
    for index in range(brace_start, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[brace_start : index + 1]
    return ""


def _parse_js_object(text: str) -> Dict[str, Any]:
    """Parse an embedded JavaScript object without treating it as JSON text.

    Current initDc pages are often strict JSON, so keep that inexpensive path
    first. Variant pages use JSON5 features (single-quoted strings, unquoted
    keys and ``undefined``). Only a bare ``undefined`` outside a quoted string
    is converted to JSON5's portable ``null`` equivalent.
    """

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        try:
            parsed = json5.loads(_replace_bare_undefined(text))
        except (TypeError, ValueError) as exc:
            raise ValueError("JavaScript 对象不是可解析的 JSON/JSON5 对象") from exc
    if not isinstance(parsed, dict):
        raise ValueError("JavaScript 对象根节点必须是对象")
    return parsed


def _is_js_identifier_char(value: str) -> bool:
    return value.isalnum() or value in {"_", "$"}


def _replace_bare_undefined(text: str) -> str:
    """Replace only the JavaScript token ``undefined`` outside strings/comments."""

    result: List[str] = []
    index = 0
    quote = ""
    while index < len(text):
        char = text[index]
        if quote:
            result.append(char)
            if char == "\\" and index + 1 < len(text):
                index += 1
                result.append(text[index])
            elif char == quote:
                quote = ""
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
            result.append(char)
            index += 1
            continue
        # JSON5 comments are not data tokens. Preserve them exactly so the
        # parser can handle them, rather than changing words inside a comment.
        if char == "/" and index + 1 < len(text) and text[index + 1] == "/":
            end = text.find("\n", index + 2)
            if end == -1:
                result.append(text[index:])
                break
            result.append(text[index:end])
            index = end
            continue
        if char == "/" and index + 1 < len(text) and text[index + 1] == "*":
            end = text.find("*/", index + 2)
            if end == -1:
                result.append(text[index:])
                break
            end += 2
            result.append(text[index:end])
            index = end
            continue
        if text.startswith("undefined", index):
            before = text[index - 1] if index else ""
            after_index = index + len("undefined")
            after = text[after_index] if after_index < len(text) else ""
            if not _is_js_identifier_char(before) and not _is_js_identifier_char(after):
                result.append("null")
                index = after_index
                continue
        result.append(char)
        index += 1
    return "".join(result)
