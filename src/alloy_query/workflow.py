from pydantic import JsonValue

from .phrase_spans import service as phrase_spans
from .temper_alias import service as temper_alias
from .length_units import service as length_units
from .mill_lookup import service as mill_lookup
from .quote_intake import service as quote_intake
from .documents import read_scenario
from .receipt import seal
from .review_slip import build as build_review, compare_slips

STAGES = {
    "phrase_spans": phrase_spans,
    "temper_alias": temper_alias,
    "length_units": length_units,
    "mill_lookup": mill_lookup,
    "quote_intake": quote_intake,
}
CASE_FIELDS = set(["mill_stock", "min_mm", "query", "shape"])


class WorkflowError(ValueError):
    def __init__(self, code, stage=None, fields=None):
        super().__init__(code)
        self.payload = dict(code=code, stage=stage, fields=fields or [])
        self.code = code
        self.fields = self.payload["fields"]


def known_fields():
    return sorted(CASE_FIELDS)


def run(
    values: dict[str, JsonValue], *, stop_at: str | None = None, summary: bool = False
):
    if difference := sorted(CASE_FIELDS ^ values.keys()):
        raise WorkflowError(
            "INVALID_DOCUMENT",
            fields=[
                dict(field=k, kind="missing" if k in CASE_FIELDS else "unexpected")
                for k in difference
            ],
        )
    if stop_at is not None and stop_at not in STAGES:
        raise WorkflowError("UNKNOWN_STAGE", stop_at)
    records, document = [], values.copy()
    for stage in STAGES:
        record = probe(stage, document)
        records.append(record)
        document.update(record["data"])
        if stage == stop_at:
            break
    review = build_review(document) if stage == "quote_intake" else None
    receipt = seal(
        values,
        records,
        record["data"],
        completed=stage == "quote_intake",
        review=review,
    )
    return (
        {key: receipt[key] for key in ("result", "receipt_sha256", "completed")}
        if summary
        else receipt
    )


def review_slip(values: dict[str, JsonValue]):
    """运行完整流水线并返回技术复核单及其对账结果。"""

    receipt = run(values)
    return {
        "review": receipt["review"],
        "reconciliation": receipt["review"]["reconciliation"],
        "result": receipt["result"],
        "receipt_sha256": receipt["receipt_sha256"],
    }


def compare_reviews(original: dict, amendment: dict):
    """比较补充前后的复核单，确认问题只减不增。"""

    before = run(original)["review"]
    after = run(amendment)["review"]
    return {
        "before": before,
        "after": after,
        "changes": compare_slips(before, after),
    }


def probe(name, values=None):
    if name not in STAGES:
        raise WorkflowError("UNKNOWN_STAGE", name)
    if values is None:
        return run(read_scenario("regular"), stop_at=name)["stages"][-1]
    try:
        return STAGES[name].inspect(values)
    except ValueError as exc:
        raise WorkflowError(
            "STAGE_INPUT_REJECTED", name, getattr(exc, "fields", [])
        ) from exc
