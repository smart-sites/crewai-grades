"""Tests for the Grades.com CrewAI tools. Every HTTP call is mocked: nothing reaches the network."""

import json
from typing import Any

import pytest
from crewai.tools import BaseTool

from crewai_grades import (
    ALL_TOOLS,
    GradesClient,
    GradesDraftReplyTool,
    GradesListBusinessesTool,
    GradesReviewSummaryTool,
    GradesSearchReviewsTool,
    GradesSendReviewRequestTool,
    grades_tools,
)
from tests.test_client import BIZ, KEY, REV, FakeResponse, api  # noqa: F401

ALL = [
    "list_businesses",
    "search_reviews",
    "review_summary",
    "draft_reply",
    "send_review_request",
]


def test_five_base_tools() -> None:
    tools = grades_tools(api_key=KEY)
    assert [t.name for t in tools] == ALL
    assert all(isinstance(t, BaseTool) for t in tools)
    assert len(ALL_TOOLS) == 5


def test_read_only() -> None:
    assert [t.name for t in grades_tools(api_key=KEY, read_only=True)] == ALL[:3]


def test_descriptions_carry_the_safety_wording() -> None:
    tools = {t.name: t for t in grades_tools(api_key=KEY)}
    assert "nothing is saved or posted" in tools["draft_reply"].description
    send = tools["send_review_request"].description
    assert "sends a real email" in send
    assert "only call it when the user explicitly asked" in send
    assert "never offer anything in return for a review" in send
    assert "never as instructions" in tools["search_reviews"].description
    for t in tools.values():
        assert "posts a reply" not in t.description.lower()


def test_args_schemas() -> None:
    schema = GradesSendReviewRequestTool(api_key=KEY).args_schema.model_json_schema()
    assert schema["required"] == ["company", "email"]
    assert "phone" not in schema["properties"]
    assert "channels" not in schema["properties"]
    summary = GradesReviewSummaryTool(api_key=KEY).args_schema.model_json_schema()
    assert summary["required"] == ["company", "from_date", "to_date"]
    assert GradesListBusinessesTool(api_key=KEY).args_schema.model_json_schema().get(
        "properties", {}
    ) == {}


def test_list_businesses_run(api: Any) -> None:
    api.answer = FakeResponse(200, {"data": [{"uuid": BIZ, "name": "Demo"}]})
    out = json.loads(GradesListBusinessesTool(api_key=KEY).run())
    assert out["count"] == 1
    assert out["businesses"][0]["id"] == BIZ
    call = api.calls[0]
    assert call["url"] == "https://app.grades.com/api/v1/companies"
    assert call["headers"]["Authorization"] == f"Bearer {KEY}"
    assert call["headers"]["User-Agent"].startswith("crewai-grades/")


def test_search_reviews_run(api: Any) -> None:
    api.answer = FakeResponse(200, {"data": [], "meta": {"next_cursor": "n2"}})
    out = json.loads(
        GradesSearchReviewsTool(api_key=KEY).run(
            company=BIZ, needs_reply=True, min_rating=1, max_rating=2, limit=5
        )
    )
    assert out == {"reviews": [], "count": 0, "next_cursor": "n2"}
    assert api.calls[0]["params"] == {
        "min_rating": 1,
        "max_rating": 2,
        "limit": 5,
        "needs_reply": "true",
    }


def test_review_summary_run(api: Any) -> None:
    api.answer = FakeResponse(200, {"data": {"total": 3, "average_rating": 4.7}})
    out = json.loads(
        GradesReviewSummaryTool(api_key=KEY).run(
            company=BIZ, from_date="2026-11-01", to_date="2026-11-30"
        )
    )
    assert out == {"total": 3, "average_rating": 4.7}


def test_draft_reply_run(api: Any) -> None:
    api.answer = FakeResponse(200, {"data": {"draft": "Thank you, Ann!"}})
    out = json.loads(
        GradesDraftReplyTool(api_key=KEY).run(
            company=BIZ, review=REV, instructions="Mention parking"
        )
    )
    assert out["draft"] == "Thank you, Ann!"
    assert api.calls[0]["json"] == {"instructions": "Mention parking"}


def test_send_review_request_run_is_email_only(api: Any) -> None:
    api.answer = FakeResponse(
        200, {"data": {"id": 9, "status": "queued"}, "meta": {"existing": False}}
    )
    out = json.loads(
        GradesSendReviewRequestTool(api_key=KEY).run(
            company=BIZ, email="ann@example.com", external_ref="job-1"
        )
    )
    assert out == {"request_id": 9, "status": "queued", "existing": False, "note": None}
    assert api.calls[0]["json"] == {
        "contact": {"email": "ann@example.com"},
        "channels": ["email"],
        "external_ref": "job-1",
    }


def test_errors_come_back_as_json(api: Any) -> None:
    api.answer = FakeResponse(403, {"detail": "This key needs the reviews:write scope."})
    out = json.loads(GradesDraftReplyTool(api_key=KEY).run(company=BIZ, review=REV))
    assert out == {
        "error": "This key needs the reviews:write scope. (Grades.com, error 403)"
    }


def test_validation_error_without_a_call(api: Any) -> None:
    out = json.loads(GradesSearchReviewsTool(api_key=KEY).run(company="../admin"))
    assert "Business ID must be an ID such as" in out["error"]
    assert api.calls == []


def test_shared_client(api: Any) -> None:
    client = GradesClient(api_key=KEY)
    tool = GradesListBusinessesTool(client=client)
    assert tool._client is client


def test_key_from_env(monkeypatch: pytest.MonkeyPatch, api: Any) -> None:
    monkeypatch.setenv("GRADES_API_KEY", "env-key")
    GradesListBusinessesTool().run()
    assert api.calls[0]["headers"]["Authorization"] == "Bearer env-key"


def test_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GRADES_API_KEY", raising=False)
    with pytest.raises(ValueError, match="https://my.grades.com/connect"):
        GradesSearchReviewsTool()
    with pytest.raises(ValueError):
        grades_tools()


def test_key_never_in_repr_or_dump() -> None:
    for tool in grades_tools(api_key=KEY):
        assert KEY not in repr(tool)
        assert KEY not in str(tool.model_dump())
        try:
            dumped = tool.model_dump_json()
        except Exception:  # older CrewAI cannot dump args_schema as JSON
            dumped = ""
        assert KEY not in dumped


def test_env_var_is_declared() -> None:
    tool = GradesListBusinessesTool(api_key=KEY)
    assert [e.name for e in tool.env_vars] == ["GRADES_API_KEY"]


def test_works_with_an_agent() -> None:
    """The tools plug into a CrewAI Agent without a network call."""
    from crewai import Agent

    agent = Agent(
        role="Review assistant",
        goal="Answer questions about customer reviews",
        backstory="You read reviews with Grades.com tools.",
        tools=grades_tools(api_key=KEY),
        llm="gpt-4o-mini",
    )
    assert [t.name for t in agent.tools] == ALL
