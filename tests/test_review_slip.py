from copy import deepcopy

import pytest

from alloy_query.workflow import compare_reviews, review_slip
from alloy_query.documents import read_scenario


def inquiry(query):
    return {
        "query": query,
        "min_mm": 2500,
        "shape": "square",
        "mill_stock": deepcopy(read_scenario("regular")["mill_stock"]),
    }


def slip(query):
    return review_slip(inquiry(query))["review"]


def fields(review):
    return [item["field"] for item in review["items"]]


def test_complete_inquiry_needs_no_review_slip():
    review = slip("6063-T5 square 2.5m")
    assert review["status"] == "ready"
    assert review["needed"] is False
    assert review["questions"] == []
    assert review["open_fields"] == []
    assert fields(review) == ["grade", "temper", "length"]
    assert review["plan"]["mode"] == "none"
    assert review["plan"]["slip_count"] == 0


def test_every_item_carries_a_verbatim_quote_from_the_sentence():
    review = slip("6063-T5 square 2.5m")
    query = review["inquiry"]
    for item in review["items"]:
        assert item["source"], item["field"]
        for span in item["source"]:
            assert query[span["start"] : span["end"]] == span["raw"]
    assert review["reconciliation"]["traceable"] is True
    assert review["reconciliation"]["source_mismatches"] == []


def test_absent_field_has_no_invented_specification():
    review = slip("6063 square 2.5m")
    temper = next(item for item in review["items"] if item["field"] == "temper")
    assert temper["status"] == "open"
    assert temper["issue"] == "missing"
    assert temper["origin"] == "absent"
    assert temper["source"] == []
    # 缺失项的提问只说“未提及”，不得编造原句没有的调质。
    assert "T5" not in temper["question"]
    assert "T6" not in temper["question"]
    assert review["open_fields"] == ["temper"]


def test_conflicting_values_are_quoted_as_choices_from_the_sentence():
    review = slip("6063 6061-T5 square 2.5m")
    grade = next(item for item in review["items"] if item["field"] == "grade")
    assert grade["status"] == "open"
    assert grade["issue"] == "multiple"
    assert grade["options"] == ["6063", "6061"]
    assert all(option in review["inquiry"] for option in grade["options"])
    question = grade["question"]
    assert "6063" in question and "6061" in question
    assert review["reconciliation"]["traceable"] is True


def test_question_never_cites_a_spec_outside_the_sentence():
    review = slip("6063-T5 square 2.5m 2.7m")
    for question in review["questions"]:
        for token in question["options"]:
            assert token in review["inquiry"]
    assert review["reconciliation"]["traceable"] is True


def test_confirmed_values_are_retained_even_when_another_item_is_open():
    review = slip("6063 square 2.5m")
    retained = {entry["field"]: entry for entry in review["retained"]}
    assert set(retained) == {"grade", "length"}
    assert retained["grade"]["raw"] == "6063"
    assert retained["length"]["value"] == 2500
    assert review["resolved_fields"] == ["grade", "length"]
    assert review["open_fields"] == ["temper"]


def test_one_unclear_item_returns_the_whole_slip():
    review = slip("6063 square 2.5m")
    assert review["status"] == "returned"
    assert review["returned"] is True
    assert review["desk"] == "technical-review"
    assert len(review["questions"]) == 1


def test_multiple_open_items_become_one_slip_with_one_customer_round():
    review = slip("square 2.5m")
    assert review["open_fields"] == ["grade", "temper"]
    assert len(review["questions"]) == 2
    plan = review["plan"]
    assert plan["mode"] == "combined"
    assert plan["slip_count"] == 1
    assert plan["question_count"] == 2
    assert plan["customer_rounds"] == 1
    assert plan["first_ask"] == "same-day"
    assert plan["decided_by"] == "system"


def test_answering_one_item_removes_only_that_question():
    before = slip("square 2.5m")
    assert before["questions"]  # 两项都在
    change = compare_reviews(inquiry("square 2.5m"), inquiry("6063 square 2.5m"))[
        "changes"
    ]
    assert change["resolved_fields"] == ["grade"]
    assert change["remaining_fields"] == ["temper"]
    assert change["questions_before"] == 2
    assert change["questions_after"] == 1
    assert change["questions_added"] == 0
    assert change["monotonic"] is True


def test_replaying_the_same_supplement_adds_no_new_questions():
    first = compare_reviews(inquiry("square 2.5m"), inquiry("6063-T5 square 2.5m"))
    second = compare_reviews(inquiry("square 2.5m"), inquiry("6063-T5 square 2.5m"))
    assert first == second
    assert first["changes"]["questions_added"] == 0
    assert first["changes"]["ready"] is True


def test_unresolved_items_survive_a_partial_supplement():
    change = compare_reviews(
        inquiry("6063-T5-T6 square 2.5m 2.7m"),
        inquiry("6063-T5 square 2.5m 2.7m"),
    )["changes"]
    assert change["resolved_fields"] == ["temper"]
    assert change["remaining_fields"] == ["length"]
    assert change["questions_added"] == 0
    assert change["ready"] is False


def test_full_supplement_clears_the_slip():
    change = compare_reviews(inquiry("6063 square"), inquiry("6063-T5 square 2.5m"))[
        "changes"
    ]
    assert change["remaining_fields"] == []
    assert change["questions_after"] == 0
    assert change["monotonic"] is True
    assert change["ready"] is True


def test_short_length_question_stays_within_the_sentence():
    review = slip("6063-T5 square 1.5m")
    length = next(item for item in review["items"] if item["field"] == "length")
    assert length["issue"] == "below-minimum"
    assert length["options"] == ["1.5m"]
    assert "1.5m" in length["question"]
    assert review["reconciliation"]["traceable"] is True


def test_review_is_deterministic_for_the_same_inquiry():
    assert slip("square 2.5m") == slip("square 2.5m")


def test_unclear_length_reaches_review_instead_of_crashing_the_pipeline():
    # 回归：requested_mm=None 曾让 mill_lookup / quote_intake 契约拒绝整条流水线。
    review = slip("6063-T5 square")
    assert review["status"] == "returned"
    assert review["open_fields"] == ["length"]
    length = next(item for item in review["items"] if item["field"] == "length")
    assert length["origin"] == "absent"


def test_full_run_embeds_a_review_slip_that_can_be_verified(client):
    values = inquiry("6063-T5 square 2.5m")
    run = client.post("/api/run", json=values).json()
    assert run["review"]["status"] == "ready"
    confirm = client.post("/api/verify", json={"receipt": run, "source": values})
    assert confirm.status_code == 200
    assert confirm.json()["valid"] is True


def test_review_endpoints_build_and_compare_slips(client):
    unclear = inquiry("square 2.5m")
    answered = inquiry("6063-T5 square 2.5m")
    built = client.post("/api/review", json=unclear)
    assert built.status_code == 200
    assert built.json()["review"]["status"] == "returned"
    assert built.json()["reconciliation"]["traceable"] is True
    compared = client.post(
        "/api/review/compare", json={"original": unclear, "amendment": answered}
    )
    assert compared.status_code == 200
    change = compared.json()["changes"]
    assert change["monotonic"] is True
    assert change["questions_added"] == 0
    assert change["ready"] is True
    schema = client.get("/api/review/schema")
    assert schema.status_code == 200
    assert schema.json()["stage"] == "review_slip"


def test_reply_text_is_ready_to_send_and_keeps_confirmed_values():
    review = slip("6063 square 2.5m")
    reply = review["reply_text"]
    assert "6063" in reply
    assert "2.5m" in reply
    assert "调质" in reply
    assert reply.count("？") == 0


def test_unclear_sample_is_a_returned_slip_that_is_traceable(client):
    values = read_scenario("unclear")
    built = client.post("/api/review", json=values)
    assert built.status_code == 200
    review = built.json()["review"]
    assert review["status"] == "returned"
    assert review["open_fields"] == ["temper", "length"]
    assert built.json()["reconciliation"]["traceable"] is True
    decision = client.post("/api/run", json=values).json()["result"]["decision"]
    assert decision == "clarify"
