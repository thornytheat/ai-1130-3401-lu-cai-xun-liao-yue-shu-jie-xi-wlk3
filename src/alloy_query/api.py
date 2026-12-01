from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, JsonValue

from .comparison import compare
from .documents import DocumentError, read_scenario
from .receipt import verify
from .review_slip import POLICY as REVIEW_POLICY
from .workflow import (
    STAGES,
    WorkflowError,
    compare_reviews,
    probe,
    review_slip,
    run,
)

app = FastAPI(title="铝材询料约束解析", version="1.0.0")


class Amendment(BaseModel):
    original: dict[str, JsonValue]
    amendment: dict[str, JsonValue]


@app.exception_handler(WorkflowError)
async def report_error(_, error):
    return JSONResponse(
        status_code=404 if error.code == "UNKNOWN_STAGE" else 422,
        content={"detail": error.payload},
    )


@app.get("/healthz")
def health():
    return {"status": "ready", "version": app.version}


@app.get("/api/scenarios/{name}")
def scenario(name: Literal["regular", "exception", "unclear"]):
    return {"case": name, "values": read_scenario(name)}


@app.exception_handler(DocumentError)
async def unavailable_sample(_, error):
    return JSONResponse({"detail": str(error)}, status_code=503)


@app.get("/api/demo/{name}")
def demo(name: Literal["regular", "exception", "unclear"]):
    return run(read_scenario(name), summary=True)


app.post("/api/run")(run)


@app.post("/api/compare")
def compare_documents(document: Amendment):
    return compare(document.original, document.amendment)


@app.post("/api/review")
def review(values: dict[str, JsonValue]):
    return review_slip(values)


@app.get("/api/review/schema")
def review_schema():
    return {
        "stage": "review_slip",
        "policy": REVIEW_POLICY,
        "input": sorted(["mill_stock", "min_mm", "query", "shape"]),
        "fields": {
            "status": ["ready", "returned"],
            "items": "牌号、调质、长度三项，各带 status/issue/source/options/question",
            "retained": "已确定项，原样保留",
            "questions": "待确认项，合并为一张复核单",
            "plan": "复核台裁决：单据数、问题数、客户应答轮次",
            "reply_text": "可直接回复客户的整段文字",
            "reconciliation": "回到原句的对账结果",
        },
    }


@app.post("/api/review/compare")
def compare_review_documents(document: Amendment):
    return compare_reviews(document.original, document.amendment)


@app.post("/api/verify")
def check_receipt(document: dict[str, dict[str, JsonValue]]):
    try:
        return verify(document.get("receipt", {}), document.get("source"))
    except (KeyError, ValueError, TypeError) as error:
        raise HTTPException(422, "决策单格式错误") from error


def read_stage(name):
    def inspect(document: dict[str, dict[str, JsonValue] | None]):
        return probe(name, document.get("values"))

    return inspect


for stage, service in STAGES.items():
    app.add_api_route(
        f"/api/{stage}/schema", service.schema, methods=["GET"], tags=[stage]
    )
    app.add_api_route(
        f"/api/{stage}/inspect", read_stage(stage), methods=["POST"], tags=[stage]
    )
