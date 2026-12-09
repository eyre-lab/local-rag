"""Control-flow and exact-citation tests; all model returns are fixed fixtures."""
import json

import pytest

from app.fixtures import FixedBranchClient, FixedBranchIndex, run_fixture
from app.graph import Agent, resolve_scope, validate_citations
from app.index import ROOT, load_chunks, read_source
from app.ollama_client import InvalidOutput
from app.schemas import Draft, Selections


def test_missing_version_retrieval_recovers_and_retains_first_evidence(tmp_path):
    result = run_fixture("recovery", tmp_path)
    assert result["mode"] == "fixed_branch_fixture"
    assert result["fixture"]["real_model_inference"] is False
    assert result["status"] == "answered"
    assert result["rewrites"] == 1
    assert result["llm_calls"] == 5
    retrieval = [e for e in result["trace"] if e["node"] == "retrieval"]
    assert len(retrieval) == 2
    assert {c["version"] for c in retrieval[0]["hits"]} == {"v1"}
    assert {c["version"] for c in retrieval[1]["hits"]} == {"v2"}
    assert retrieval[1]["retained_ids"] == [retrieval[0]["hits"][0]["chunk_id"]]
    assert {c["version"] for c in result["citations"]} == {"v1", "v2"}
    for citation in result["citations"]:
        source = read_source(ROOT / citation["source_path"])
        assert source[citation["start"]:citation["end"]] == citation["quote"]
    saved = list(tmp_path.glob("fixture-recovery-*.json"))
    assert len(saved) == 1
    assert json.loads(saved[0].read_text(encoding="utf-8"))["fixture"]["model_responses_fixed"]


def test_no_answer_exhausts_one_rewrite_and_preserves_question():
    result = run_fixture("no_answer")
    assert result["status"] == "insufficient_evidence"
    assert result["rewrites"] == 1
    assert result["llm_calls"] == 3
    assert result["citations"] == []
    queries = [e["query"] for e in result["trace"] if e["node"] == "retrieval"]
    assert len(queries) == 2 and result["question"] in queries[1]
    assert "限定版本：v2" in queries[1]


def test_default_version_and_ambiguous_comparison_are_resolved_before_tools():
    manifest = json.loads((ROOT / "corpus/manifest.json").read_text(encoding="utf-8"))
    versions, message = resolve_scope("AsterQueue 的重试默认值是多少？", None, manifest)
    assert versions == ["v2"] and message == ""
    index, client = FixedBranchIndex("recovery"), FixedBranchClient("recovery")
    result = Agent(index, client).ask("比较 AsterQueue 两个版本的重试默认值。", log_dir=None)
    assert result["status"] == "need_clarification"
    assert index.calls == result["llm_calls"] == 0
    assert resolve_scope("比较 v1 和 v2 的重试配置", None, manifest)[0] == ["v1", "v2"]
    assert resolve_scope("从 v1 迁移到 v2", "v2", manifest)[0] == ["v2"]
    assert resolve_scope("v1怎么设置重试？", None, manifest)[0] == ["v1"]
    assert resolve_scope("v9怎么设置重试？", None, manifest)[0] == []


@pytest.mark.parametrize("name", ["bad_quote", "unsupported"])
def test_invalid_or_unsupported_draft_never_becomes_an_answer(name):
    result = run_fixture(name)
    assert result["status"] == "insufficient_evidence"
    assert result["rewrites"] == 1
    assert result["llm_calls"] <= 7
    assert result["citations"] == []
    if name == "bad_quote":
        assert any(e["node"] == "validation_error" for e in result["trace"])
    else:
        checks = [e["parsed"] for e in result["trace"] if e["node"] == "llm" and e["schema"] == "Support"]
        assert len(checks) == 2 and all(not c["supported"] for c in checks)


def test_tool_failure_is_unavailable_without_retry_or_model_call():
    result = run_fixture("tool_failure")
    assert result["status"] == "unavailable"
    assert result["rewrites"] == result["llm_calls"] == 0
    assert result["citations"] == []
    assert "固定分支验证" in result["reason"]


def test_prior_draft_is_cleared_when_second_generation_fails():
    # A previously parsed draft must not survive a later generation error via
    # StateGraph's merge semantics and accidentally reach verification again.
    from app.schemas import Support

    class SecondDraftFails(FixedBranchClient):
        def __init__(self):
            super().__init__("unsupported")
            self.drafts = self.support_checks = 0

        def structured(self, schema, system, user, timeout):
            if schema is Selections:
                self.drafts += 1
                if self.drafts == 2:
                    raise InvalidOutput("固定第二次生成失败")
            if schema is Support:
                self.support_checks += 1
            return super().structured(schema, system, user, timeout)

    client = SecondDraftFails()
    result = Agent(FixedBranchIndex("unsupported"), client).ask("AsterQueue v2 的重试默认值是多少？", "v2", log_dir=None)
    assert result["status"] == "insufficient_evidence"
    assert client.drafts == 2 and client.support_checks == 1
    assert result["llm_calls"] == 6
    assert result["citations"] == []


def test_rejects_quote_from_unselected_chunk_and_missing_requested_version():
    chunks = [c for c in load_chunks() if c["section"].endswith(" > 重试配置")]
    v1, v2 = sorted(chunks, key=lambda c: c["version"])
    quote = v1["text"].split("\n\n", 1)[1].split("。", 1)[0] + "。"
    draft = Draft.model_validate({"claims": [{"claim": "固定回答", "evidence": [{"chunk_id": v1["chunk_id"], "quote": quote}]}]})
    with pytest.raises(InvalidOutput, match="上下文之外"):
        validate_citations(draft, [v2], ["v1", "v2"])
    with pytest.raises(InvalidOutput, match="全部请求版本"):
        validate_citations(draft, [v1, v2], ["v1", "v2"])


def test_invalid_fixture_name_is_not_silently_accepted():
    with pytest.raises(ValueError, match="Unknown fixture"):
        run_fixture("not-a-fixture")


def test_malformed_rewrite_consumes_the_single_attempt_and_stops():
    from app.schemas import Rewrite

    class BrokenRewrite(FixedBranchClient):
        def structured(self, schema, system, user, timeout):
            if schema is Rewrite:
                raise InvalidOutput('invalid JSON schema output')
            return super().structured(schema, system, user, timeout)

    index = FixedBranchIndex('no_answer')
    result = Agent(index, BrokenRewrite('no_answer')).ask('AsterQueue v2 重试默认值？', 'v2', log_dir=None)
    assert result['status'] == 'insufficient_evidence'
    assert result['reason'] == 'invalid_rewrite'
    assert result['rewrites'] == 1 and result['llm_calls'] == 2 and index.calls == 1
