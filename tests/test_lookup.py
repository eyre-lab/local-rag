"""Fixed decision returns exercise topic discovery; no model quality claims."""
import json

from app.graph import Agent
from app.index import ROOT, load_chunks
from app.schemas import Rewrite, TopicMatch


class TopicClient:
    mode = 'fixed_topic_match_fixture'

    def __init__(self, match=True):
        self.config = json.loads((ROOT/'config.json').read_text(encoding='utf-8'))
        self.match = match
        self.calls = 0

    def structured(self, schema, system, user, timeout):
        self.calls += 1
        payload = json.loads(user)
        if schema is TopicMatch:
            return TopicMatch(matched_ids=[payload['candidates'][0]['chunk_id']] if self.match else [], reason='固定主题判断'), {'fixed':True}
        if schema is Rewrite:
            return Rewrite(query='补充检索关键词'), {'fixed':True}
        raise AssertionError('Content discovery must not call fact generation or Support')


class TopicIndex:
    snapshot = 'fixed-topic-source-snapshot'

    def __init__(self):
        self.chunk = next(c for c in load_chunks() if c['version']=='v2' and c['section'].endswith(' > 重试配置'))

    def search(self, query, versions, k):
        return [self.chunk]


def test_lookup_publishes_only_actual_source_and_locations():
    client = TopicClient()
    result = Agent(TopicIndex(), client).ask('这里有没有重试配置的介绍？', 'v2', log_dir=None)
    assert result['status'] == 'answered' and result['answer_kind'] == 'lookup'
    assert result['llm_calls'] == client.calls == 1
    assert result['citations'][0]['quote'] in TopicIndex().chunk['text']
    assert result['citations'][0]['section'].endswith(' > 重试配置')


def test_lookup_missing_topic_rewrites_once_and_stops():
    client = TopicClient(False)
    result = Agent(TopicIndex(), client).ask('这里有没有不存在的功能？', 'v2', log_dir=None)
    assert result['status'] == 'insufficient_evidence'
    assert result['rewrites'] == 1 and result['llm_calls'] == client.calls == 3
    assert result['citations'] == []
