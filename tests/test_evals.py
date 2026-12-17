"""No network, credentials or paid completions needed to test the grading gate."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from ashby.tools import WRITE_TOOLS
from evals import grader, runner
from evals.fake_server import application_history, candidate_search
from evals.workspace import APPLICATIONS, CANDIDATES, HISTORIES

CASE = {
    "name": "test",
    "prompt": "find",
    "structural_checks": {"tools_called": ["list_jobs"]},
    "judge": {"rubric": "correct?"},
    "reference": "Synthetic ground truth",
}


def result():
    return runner.CaseResult(
        "test",
        "find",
        "answer",
        [runner.ToolCall("list_jobs", {}, "job data")],
        stop_reason="end_turn",
    )


def fake_client(monkeypatch):
    client = MagicMock()
    client.messages.create.return_value.stop_reason = "end_turn"
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=lambda: client))
    return client


@pytest.mark.parametrize(
    "answer",
    [
        "invalid",
        'prose {"score":4}',
        '{"score":true}',
        '{"score":9}',
        '{"score":3.1}',
        '{"score":0}',
        '{"reasoning":"no score"}',
    ],
)
def test_invalid_required_judge_fails(monkeypatch, answer):
    client = fake_client(monkeypatch)
    client.messages.create.return_value.content = [SimpleNamespace(type="text", text=answer)]
    assert not grader.grade(CASE, result()).overall_pass
    assert CASE["reference"] in client.messages.create.call_args.kwargs["messages"][0]["content"]


def test_tool_success_and_completion_required(monkeypatch):
    client = fake_client(monkeypatch)
    client.messages.create.return_value.content = [SimpleNamespace(type="text", text='{"score":4}')]
    case = result()
    case.stop_reason = "max_tokens"
    assert not grader.grade(CASE, case).overall_pass
    case.stop_reason = "end_turn"
    case.tool_calls[0].is_error = True
    assert not grader.grade(CASE, case).overall_pass
    client.messages.create.assert_not_called()
    case.tool_calls.append(runner.ToolCall("list_jobs", {}, "evidence"))
    assert grader.grade(CASE, case).overall_pass


async def test_eval_model_cannot_request_writes(monkeypatch, write_access):
    client = fake_client(monkeypatch)
    client.messages.create.side_effect = [
        SimpleNamespace(
            stop_reason="tool_use",
            content=[
                SimpleNamespace(type="tool_use", id="t", name="upload_candidate_file", input={})
            ],
        ),
        SimpleNamespace(
            stop_reason="end_turn", content=[SimpleNamespace(type="text", text="done")]
        ),
    ]
    assert not WRITE_TOOLS & {t["name"] for t in runner._anthropic_tools()}
    monkeypatch.setattr(runner, "dispatch", lambda *_: pytest.fail("should never dispatch"))
    report = await runner.run_case(CASE)
    assert report.tool_calls[0].is_error
    assert report.stop_reason == "end_turn"


def test_fake_search_history_and_archive_reasons():
    assert not candidate_search(
        {"email": CANDIDATES[0]["primaryEmailAddress"]["value"], "name": CANDIDATES[1]["name"]}
    )["results"]
    assert APPLICATIONS[0]["archiveReason"]["id"] == "ar_comp"
    assert APPLICATIONS[1]["archiveReason"]["id"] == "ar_timing"
    assert [row["title"] for row in HISTORIES["a_03"]] == ["Onsite", "Offer", "Archived"]
    first = application_history({"applicationId": "a_01", "limit": 1})
    second = application_history(
        {"applicationId": "a_01", "limit": 1, "cursor": first["nextCursor"]}
    )
    assert first["results"][0]["title"] == "Onsite" and second["results"][0]["title"] == "Offer"


def test_judge_must_finish(monkeypatch):
    client = fake_client(monkeypatch)
    client.messages.create.return_value = SimpleNamespace(
        content=[SimpleNamespace(type="text", text='{"score":5}')], stop_reason="max_tokens"
    )
    assert not grader.grade(CASE, result()).overall_pass


def test_fake_creation_filters_apply_before_pagination():
    from evals.fake_server import application_list, candidate_list

    for listing in (application_list, candidate_list):
        assert listing({"createdBefore": 1, "limit": 1})["results"] == []
        assert listing({"createdAfter": 1, "limit": 1})["moreDataAvailable"]
