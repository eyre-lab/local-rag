"""Deterministic branch fixtures: no model inference and no vector ranking.

The documents and quote spans are real corpus data. Retrieval results and every
structured model response are deliberately fixed to exercise graph decisions.
These fixtures measure control flow only, never end-to-end model quality.
"""
from __future__ import annotations

import hashlib
import json

from .graph import Agent
from .index import ROOT, load_chunks
from .ollama_client import ToolFailure
from .schemas import Grade, Rewrite, Selections, Support


FIXTURE_NOTES = {
    "recovery": "固定首次仅返回 v1；固定判别不充分；改写后仅补 v2，验证保留旧证据并回答。",
    "no_answer": "固定两轮检索均无命中、两轮判别均不充分，验证至多改写一次后停止。",
    "bad_quote": "固定充分证据和伪造逐字引文，验证引用校验失败后不能回答。",
    "unsupported": "固定有效引文但答非所问，只选重启句而不回答重试次数，并固定语义校验 supported=false。",
    "tool_failure": "固定检索工具抛出 ToolFailure，验证 unavailable 与证据不足的区别。",
}


class FixedBranchIndex:
    """Return predetermined real chunks without embeddings or similarity search."""

    def __init__(self, name):
        if name not in FIXTURE_NOTES:
            raise ValueError(f"Unknown fixture: {name}; choose {', '.join(FIXTURE_NOTES)}")
        self.name, self.calls = name, 0
        self.chunks = [c for c in load_chunks() if c["section"].split(" > ")[-1] == "重试配置"]
        if {c["version"] for c in self.chunks} != {"v1", "v2"}:
            raise ValueError("Branch fixtures require a retry section in v1 and v2")
        identities = [(c["chunk_id"], c["source_sha"]) for c in self.chunks]
        digest = hashlib.sha256(json.dumps(identities).encode()).hexdigest()
        self.snapshot = "fixed-branch-corpus-" + digest

    def search(self, query, versions, k):
        self.calls += 1
        if self.name == "tool_failure":
            raise ToolFailure("固定分支验证：模拟本地检索工具失败；没有访问 Ollama")
        if self.name == "no_answer":
            return []
        selected_versions = set(versions)
        if self.name == "recovery":
            # The second result excludes v1 on purpose: the graph must retain it.
            selected_versions &= {"v1" if self.calls == 1 else "v2"}
        return [dict(c, score=1.0) for c in self.chunks if c["version"] in selected_versions]


class FixedBranchClient:
    mode = "fixed_branch_fixture"

    def __init__(self, name, config=None):
        self.name = name
        self.config = (config or json.loads((ROOT / "config.json").read_text(encoding="utf-8"))).copy()

    def structured(self, schema, system, user, timeout):
        payload = json.loads(user)
        if schema is Grade:
            candidates = payload["candidates"]
            covered = {c["version"] for c in candidates}
            sufficient = bool(candidates) and set(payload["versions"]) <= covered
            output = {
                "relevant_ids": [c["chunk_id"] for c in candidates],
                "sufficient": sufficient,
                "missing": "" if sufficient else "固定判别：缺少请求版本的重试章节",
                "reason": "固定返回，仅验证候选集合和条件路由，不评价模型判断能力",
            }
        elif schema is Rewrite:
            output = {"query": "重试上限 总执行次数 配置名称 两版完整章节证据"}
        elif schema is Selections:
            evidence = []
            for chunk in payload["evidence"]:
                # Use an exact authored sentence; server generates actual source metadata.
                quote = chunk["text"].split("\n\n", 1)[1].split("。", 1)[0] + "。"
                if self.name == "bad_quote":
                    quote = "这是固定返回故意编造的引文，真实原文中不存在。"
                if self.name == "unsupported":
                    quote = "修改配置后需要重启工作进程，新值仅影响重启后领取的任务。"
                evidence.append({"chunk_id": chunk["chunk_id"], "quote": quote})
            output = {"evidence": evidence}
        elif schema is Support:
            output = {
                "supported": self.name != "unsupported",
                "reason": "固定语义校验返回：重启句没有回答重试默认执行次数，答非所问" if self.name == "unsupported"
                          else "固定语义校验返回：支持；不代表真实模型语义能力",
            }
        else:
            raise ValueError(f"Unexpected fixture schema: {schema}")
        return schema.model_validate(output), {
            "fixed_response": True, "inference_performed": False,
            "fixture": self.name, "total_duration": 0,
        }


def run_fixture(name, log_dir=None):
    """Run one explicitly labelled control-flow demo and optionally save its trace."""
    index, client = FixedBranchIndex(name), FixedBranchClient(name)
    question = ("比较 AsterQueue v1 和 v2 的重试配置名称、默认值和计数方式。"
                if name == "recovery" else "AsterQueue v2 的重试配置默认总共执行几次？")
    version = None if name == "recovery" else "v2"
    result = Agent(index, client).ask(question, version, log_dir=None)
    result["fixture"] = {
        "name": name, "description": FIXTURE_NOTES[name],
        "retrieval_fixed": True, "model_responses_fixed": True,
        "real_model_inference": False, "retrieval_calls": index.calls,
    }
    if log_dir:
        from pathlib import Path
        directory = Path(log_dir)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"fixture-{name}-{result['trace_id']}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
