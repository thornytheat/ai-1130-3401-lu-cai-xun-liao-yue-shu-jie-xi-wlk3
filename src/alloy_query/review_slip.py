"""技术复核单。

把询价裁决里的澄清指令整理成一张可直接回复客户的复核单：

* 每个待确认项都带原句出处，可回到原句逐字对账；
* 问题只引用原句出现过的规格，不新增型号；
* 已确定的牌号、调质、长度原样保留，一项不清则整单退回；
* 同一询单的多个待确认项合并为一张复核单，客户一轮即可答完；
* 复核单是纯函数，同一条补充重试不会新增问题。

复核单只读取流水线累积出来的业务文档，不依赖任何外部状态，因此
同一份询单重复复核得到同一张单；补充后重新复核只减少未决项，
没解决的不丢。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import ROUND_CEILING, Decimal
from typing import Any

LENGTH_PATTERN = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(mm|cm|m)", re.I)
GRADE_PATTERN = re.compile(r"(?<!\w)[1-8][0-9]{3}(?![0-9])")
TEMPER_PATTERN = re.compile(r"(?<!\w)(?:T[456]|F)(?!\w)", re.I)
UNIT_FACTOR = {"mm": 1, "cm": 10, "m": 1000}
FIELD_ORDER = ("grade", "temper", "length")
FIELD_LABELS = {"grade": "牌号", "temper": "调质", "length": "长度"}

POLICY = (
    "每项带原句出处并回到原句对账，问题只引用原句规格；"
    "已确定项保留，一项不清整单退回；待确认项合并为一张复核单，客户一轮作答。"
)
DESK = "technical-review"


def _ceil_mm(raw: str) -> int | None:
    matched = LENGTH_PATTERN.fullmatch(raw.strip())
    if matched is None:
        return None
    amount, unit = matched.groups()
    return int(
        (Decimal(amount) * UNIT_FACTOR[unit.lower()]).to_integral_value(
            rounding=ROUND_CEILING
        )
    )


def _canonical(kind: str, raw: str) -> str | int | None:
    if kind == "length":
        return _ceil_mm(raw)
    return raw.strip().upper()


def _field_spans(spans, kind: str) -> list[dict[str, Any]]:
    found = []
    for span in spans:
        if span.get("kind") != kind:
            continue
        raw = span.get("raw", "")
        if kind == "length" and _ceil_mm(raw) is None:
            continue
        found.append(
            {"raw": raw, "start": span.get("start"), "end": span.get("end")}
        )
    found.sort(key=lambda item: item["start"])
    return found


def _distinct_options(spans, kind: str) -> list[str]:
    options, seen = [], set()
    for span in spans:
        key = _canonical(kind, span["raw"])
        if key in seen:
            continue
        seen.add(key)
        options.append(span["raw"])
    return options


def _count_word(count: int) -> str:
    return "两" if count == 2 else str(count)


def _question(kind: str, issue: str | None, options: list[str]) -> str | None:
    label = FIELD_LABELS[kind]
    if issue == "missing":
        return f"询单未提及{label}，请补充{label}。"
    if issue == "multiple":
        if options:
            return (
                f"原句同时提到 {'、'.join(options)}"
                f"{_count_word(len(options))}个{label}，请确认使用哪一个。"
            )
        return f"原句给出多个{label}，请确认使用哪一个。"
    if issue == "below-minimum":
        if options:
            return (
                f"原句给出的{label} {options[0]} 低于可接单的最小长度，"
                "请确认可用长度。"
            )
        return f"原句给出的{label}低于可接单的最小长度，请确认可用长度。"
    return None


def _length_issue(document: Mapping[str, Any]) -> str | None:
    state = document.get("length_state")
    choices = document.get("length_choices") or []
    if state == "measured":
        return None
    if state == "short":
        return "below-minimum"
    if state == "multiple" or len(choices) > 1:
        return "multiple"
    return "missing"


def _item_source(spans, field: str, issue: str | None, value):
    if issue is not None or value is None:
        return spans
    canonical = value if field == "length" else str(value).upper()
    return [
        span for span in spans if _canonical(field, span["raw"]) == canonical
    ]


def _reply(query: str, retained: list[dict], questions: list[dict]) -> str:
    parts = [f"您好，关于询单「{query}」："]
    confirmed = "、".join(
        f"{entry['label']} {entry['raw']}" for entry in retained if entry.get("raw")
    )
    if confirmed:
        parts.append(f"已确认 {confirmed}。")
    parts.append("还需您确认：")
    for index, question in enumerate(questions, 1):
        parts.append(f"{index}）{question['text']}")
    parts.append("一次性回复以上内容即可，我们会在当天跟进。")
    return "".join(parts)


def _plan(count: int) -> dict[str, Any]:
    if count == 0:
        mode, reason = "none", "询单要素均已确定，无需技术复核。"
    elif count == 1:
        mode, reason = (
            "single",
            "仅一项待确认，复核台当天首问，客户一轮回复即可。",
        )
    else:
        mode, reason = (
            "combined",
            f"{count} 项待确认；复核台须当天首问，客户通常只答一轮，"
            "系统将同一询单合并为一张复核单，而非逐项发问，"
            "避免产生多张复核单和多轮往返。",
        )
    return {
        "mode": mode,
        "slip_count": 1 if count else 0,
        "question_count": count,
        "customer_rounds": 1 if count else 0,
        "first_ask": "same-day",
        "decided_by": "system",
        "reason": reason,
    }


def build(document: Mapping[str, Any]) -> dict[str, Any]:
    """从流水线累积文档生成技术复核单，纯函数、可重复。"""

    query = document.get("query", "")
    spans = document.get("spans") or []
    grades = list(document.get("alloy_grades") or [])
    tempers = list(document.get("tempers") or [])
    length_choices = list(document.get("length_choices") or [])
    requested_mm = document.get("requested_mm")

    values = {
        "grade": grades[0] if len(grades) == 1 else None,
        "temper": tempers[0] if len(tempers) == 1 else None,
        "length": requested_mm if document.get("length_state") == "measured" else None,
    }
    issues = {
        "grade": None if len(grades) == 1 else ("multiple" if grades else "missing"),
        "temper": None if len(tempers) == 1 else ("multiple" if tempers else "missing"),
        "length": _length_issue(document),
    }

    items = []
    for field in FIELD_ORDER:
        field_spans = _field_spans(spans, field)
        options = _distinct_options(field_spans, field)
        issue = issues[field]
        source = _item_source(field_spans, field, issue, values[field])
        item = {
            "field": field,
            "label": FIELD_LABELS[field],
            "status": "resolved" if issue is None else "open",
            "issue": issue,
            "origin": "mentioned" if field_spans else "absent",
            "value": values[field],
            "source": source,
            "source_text": " ".join(span["raw"] for span in source),
            "options": options if issue in ("multiple", "below-minimum") else [],
            "question": _question(field, issue, options),
        }
        if field == "length":
            item["choices_mm"] = length_choices
        items.append(item)

    retained = [
        {
            "field": item["field"],
            "label": item["label"],
            "value": item["value"],
            "raw": item["source"][0]["raw"]
            if item["source"]
            else (str(item["value"]) if item["value"] is not None else None),
            "source": item["source"],
        }
        for item in items
        if item["status"] == "resolved"
    ]
    questions = [
        {
            "field": item["field"],
            "label": item["label"],
            "text": item["question"],
            "options": item["options"],
            "source": item["source"],
            "origin": item["origin"],
        }
        for item in items
        if item["status"] == "open"
    ]

    returned = bool(questions)
    slip = {
        "status": "returned" if returned else "ready",
        "needed": returned,
        "desk": DESK,
        "routed_from": (document.get("handoff") or {}).get("desk"),
        "decision": document.get("decision"),
        "inquiry": query,
        "returned": returned,
        "items": items,
        "retained": retained,
        "questions": questions,
        "open_fields": [item["field"] for item in items if item["status"] == "open"],
        "resolved_fields": [
            item["field"] for item in items if item["status"] == "resolved"
        ],
        "plan": _plan(len(questions)),
        "reply_text": _reply(query, retained, questions) if returned else None,
    }
    slip["reconciliation"] = _reconcile(slip)
    return slip


def _spec_tokens(text: str) -> list[tuple[str, str]]:
    found = []
    for match in GRADE_PATTERN.finditer(text):
        found.append(("grade", match.group()))
    for match in TEMPER_PATTERN.finditer(text):
        found.append(("temper", match.group()))
    for match in LENGTH_PATTERN.finditer(text):
        found.append(("length", match.group()))
    return found


def _reconcile(slip: Mapping[str, Any]) -> dict[str, Any]:
    """回到原句逐字对账，并检查问题没有引用原句之外的规格。"""

    query = slip.get("inquiry", "")
    known = {
        (item["field"], _canonical(item["field"], span["raw"]))
        for item in slip.get("items", [])
        for span in item.get("source", [])
    }
    violations: list[dict[str, Any]] = []
    checked = 0
    for item in slip.get("items", []):
        for span in item.get("source", []):
            checked += 1
            start, end, raw = span.get("start"), span.get("end"), span.get("raw")
            within = (
                isinstance(start, int)
                and isinstance(end, int)
                and 0 <= start <= end <= len(query)
            )
            if not within or query[start:end] != raw:
                violations.append(
                    {
                        "field": item["field"],
                        "raw": raw,
                        "start": start,
                        "end": end,
                        "reason": "source-mismatch",
                    }
                )
    for question in slip.get("questions", []):
        for token_kind, token in _spec_tokens(question.get("text") or ""):
            if (token_kind, _canonical(token_kind, token)) not in known:
                violations.append(
                    {
                        "field": question["field"],
                        "raw": token,
                        "kind": token_kind,
                        "reason": "not-in-inquiry",
                    }
                )
        for option in question.get("options", []):
            if option not in query:
                violations.append(
                    {
                        "field": question["field"],
                        "raw": option,
                        "reason": "not-in-inquiry",
                    }
                )
    return {
        "source_spans_checked": checked,
        "source_mismatches": violations,
        "traceable": not violations,
        "question_count": len(slip.get("questions", [])),
        "slip_count": (slip.get("plan") or {}).get("slip_count", 0),
        "returned": bool(slip.get("returned")),
    }


def reconcile(slip: Mapping[str, Any]) -> dict[str, Any]:
    """对已生成的复核单做一次独立对账。"""

    return _reconcile(slip)


def compare_slips(previous: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    """比较补充前后的复核单，验证只减不增。"""

    order = {field: index for index, field in enumerate(FIELD_ORDER)}
    prior = set(previous.get("open_fields", []))
    now = set(current.get("open_fields", []))
    resolved = sorted(prior - now, key=order.get)
    new = sorted(now - prior, key=order.get)
    remaining = sorted(prior & now, key=order.get)
    before = len(previous.get("questions", []))
    after = len(current.get("questions", []))
    return {
        "resolved_fields": resolved,
        "remaining_fields": remaining,
        "new_fields": new,
        "questions_before": before,
        "questions_after": after,
        "questions_removed": before - after,
        "questions_added": max(after - before, 0),
        "monotonic": not new and after <= before,
        "ready": current.get("status") == "ready",
    }
