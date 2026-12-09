"""Conversation state and provenance tests; fake RAG returns are labelled."""
import copy
import json

import pytest

from app.conversation import ChatSession, format_citation, is_source_followup
from app.ollama_client import ToolFailure


def citation(**kwargs):
    return {'chunk_id': 'pdf-chunk-1', 'source_type': 'pdf', 'source_path': 'library/manual.md',
            'original_path': 'inbox/manual.pdf', 'source_sha': 'sha', 'original_sha': 'pdf-sha',
            'version': 'v2', 'section': '配置 > 重试', 'page_number': 5, 'page_label': '3',
            'start': 100, 'end': 111, 'quote': '默认重试次数为五次。', 'line': 20, **kwargs}


class FakeAgent:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = list(responses or [])

    def ask(self, question, version=None, log_dir=None):
        self.calls.append((question, version, log_dir))
        if self.responses:
            return copy.deepcopy(self.responses.pop(0))
        return {'status': 'answered', 'answer': '固定 RAG 回答', 'reason': 'fixed_test_response',
                'citations': [citation()], 'versions': [version or 'v2'], 'trace_id': 'first-trace',
                'mode': 'fixed_test_response', 'trace': [], 'llm_calls': 3, 'rewrites': 0}


@pytest.mark.parametrize('question', ['在哪一页？', '在哪个章节？', '那这个对应的在第几页？',
                                      '来源呢？', '这个结论出自哪章？', '这个说明在哪一页？',
                                      '第几页？', '对应的在哪个章节？', '那是在哪一页？',
                                      '对应原文在哪一章节？', '原文在哪个章节？',
                                      '请问这段话在原文中哪一章？', '这份文档里的第几页？',
                                      '文档中对应哪一章节？', '上一个答案的原文在哪里？'])
def test_source_followup_revalidates_and_never_calls_model_or_embedding(monkeypatch, question):
    agent = FakeAgent()
    checked = []
    monkeypatch.setattr('app.conversation.validate_existing_citation', lambda c: checked.append(c) or c)
    session = ChatSession(agent, log_dir=None)
    session.ask('v2 的重试上限是什么？')
    result = session.ask(question)
    assert len(agent.calls) == 1 and len(checked) == 1
    assert result['status'] == 'answered'
    assert result['response_mode'] == 'citation_followup'
    assert result['llm_calls'] == result['embedding_calls'] == 0
    assert '第 5 页（PDF物理页码）' in result['answer']
    assert 'PDF页标签：3' in result['answer']
    assert '配置 > 重试' in result['answer']
    assert result['source_trace_id'] == 'first-trace'


@pytest.mark.parametrize('question', ['Ollama 在哪一页？', '另外，GPU配置在哪个章节？',
                                      '这里有没有 Kubernetes 自动扩缩容的内容？', '重试配置在哪一章？',
                                      'BERT 的原文在哪章？', '论文中的实验设置在哪一章？',
                                      '原文哪里介绍 Kubernetes？', 'Transformer 在原文哪章？',
                                      '原文中的重试配置在哪一页？'])
def test_new_topic_location_queries_do_not_reuse_previous_sources(question):
    assert not is_source_followup(question)
    agent = FakeAgent()
    session = ChatSession(agent, log_dir=None)
    session.ask('重试上限是什么？')
    result = session.ask(question)
    assert len(agent.calls) == 2
    assert agent.calls[-1][0] == question
    assert agent.calls[-1][1] is None
    assert result['response_mode'] == 'rag'


def test_no_previous_answer_and_new_topic_failure_clear_source_reuse(monkeypatch):
    good = FakeAgent().ask('fixed')
    missing = {'status': 'insufficient_evidence', 'answer': '固定无证据返回', 'citations': [], 'versions': ['v2']}
    agent = FakeAgent([good, missing])
    session = ChatSession(agent, log_dir=None)
    assert session.ask('在哪一页？')['status'] == 'need_clarification'
    assert agent.calls == []
    session.ask('重试上限？')
    session.ask('这里有没有定价内容？')
    result = session.ask('来源呢？')
    assert result['status'] == 'need_clarification' and result['citations'] == []
    assert len(agent.calls) == 2


def test_followup_preserves_topic_without_recursive_history_and_honours_new_version():
    agent = FakeAgent()
    session = ChatSession(agent, log_dir=None)
    session.ask('重试上限是什么？', 'v2')
    result = session.ask('那默认值呢？')
    assert result['context']['used_previous_topic']
    assert '前文主题问题：重试上限是什么？' in agent.calls[-1][0]
    assert agent.calls[-1][1] == 'v2'
    session.ask('它的配置项叫什么？')
    assert agent.calls[-1][0].count('前文主题问题') == 1
    assert len(agent.calls[-1][0]) < 200
    session.ask('那 v1 呢？')
    assert agent.calls[-1][1] == 'v1'
    session.ask('另外，Ollama GPU 怎么配置？')
    assert agent.calls[-1][1] is None
    assert '前文主题问题' not in agent.calls[-1][0]


def test_source_changed_returns_unavailable_and_drops_old_citations(monkeypatch):
    def changed(_):
        raise ToolFailure('PDF fingerprint changed')
    monkeypatch.setattr('app.conversation.validate_existing_citation', changed)
    agent = FakeAgent()
    session = ChatSession(agent, log_dir=None)
    session.ask('v2 重试上限？')
    result = session.ask('在哪一页？')
    assert result['status'] == 'unavailable'
    assert result['citations'] == []
    assert '重新导入' in result['answer']
    assert len(agent.calls) == 1
    assert session.ask('来源呢？')['status'] == 'need_clarification'


def test_missing_context_and_clear_reset_without_overwriting_audit(tmp_path):
    agent = FakeAgent()
    session = ChatSession(agent, tmp_path, session_id='test-session')
    assert session.ask('它的配置项叫什么？')['status'] == 'need_clarification'
    session.ask('v2 重试上限？')
    session.clear()
    assert session.history == [] and session.last_result is None
    assert session.previous_question is None and session.previous_versions == []
    assert session.ask('来源呢？')['status'] == 'need_clarification'
    files = sorted((tmp_path / 'test-session').glob('*.json'))
    assert [p.name for p in files] == ['turn-0001.json', 'turn-0002.json', 'turn-0003.json']
    saved = json.loads(files[-1].read_text(encoding='utf-8'))
    assert saved['session_id'] == 'test-session' and saved['turn'] == 3
    assert saved['response_mode'] == 'clarification'


def test_location_formatter_never_guesses_a_page_or_section():
    text = format_citation({'source_type': 'pdf', 'original_path': 'scan.pdf'})
    assert 'PDF页码未识别' in text and '未识别章节' in text
    assert '第 1 页' not in text
    markdown = format_citation({'source_path': 'manual.md', 'section': '重试配置', 'line': 7}, 1)
    assert markdown == '[1] manual.md；章节：重试配置；第 7 行'


def test_source_followup_cannot_silently_change_version(monkeypatch):
    monkeypatch.setattr('app.conversation.validate_existing_citation', lambda c: c)
    session = ChatSession(FakeAgent(), log_dir=None)
    session.ask('重试上限？', 'v2')
    result = session.ask('在哪一页？', 'v1')
    assert result['status'] == 'need_clarification' and result['citations'] == []
    assert result['reason'] == 'source_followup_scope_changed'


def test_session_id_cannot_escape_log_directory(tmp_path):
    with pytest.raises(ValueError, match='session_id'):
        ChatSession(FakeAgent(), tmp_path, session_id='../outside')


def test_local_pdf_library_does_not_turn_product_version_mentions_into_scope():
    agent = FakeAgent()
    agent.manifest = {'documents': [{'version': 'local'}]}
    session = ChatSession(agent, log_dir=None)
    session.ask('文档里产品 v2 的重试配置在哪？')
    assert agent.calls[-1][1] is None
    session.ask('产品 v1 的重试配置在哪？', version='local')
    assert agent.calls[-1][1] == 'local'
    session.ask('产品 v2 的重试配置在哪？', version='v2')
    assert agent.calls[-1][1] == 'v2'


def test_pdf_chapter_formatter_distinguishes_outline_from_font_inference():
    guessed = format_citation(citation(section_source='font_heuristic'))
    combined = format_citation(citation(section_source='combined'))
    outline = format_citation(citation(section_source='outline'))
    unknown = format_citation(citation(section_source='unknown'))
    assert '章节含字体识别结果' in guessed and '章节含字体识别结果' in combined
    assert '章节含字体识别结果' not in outline
    assert '未识别章节' in unknown and '配置 > 重试' not in unknown


def test_followup_uses_shared_real_source_hash_validation(tmp_path):
    import hashlib

    text = '## 超时配置\n\n单次任务超时默认值为三十秒。\n'
    source = tmp_path / 'manual.md'
    source.write_text(text, encoding='utf-8')
    quote = '单次任务超时默认值为三十秒。'
    start = text.index(quote)
    c = {'chunk_id': 'real-source-check', 'doc_id': 'real-source-check', 'version': 'v2',
         'section': '超时配置', 'source_path': str(source),
         'source_sha': hashlib.sha256(text.encode('utf-8')).hexdigest(),
         'start': start, 'end': start + len(quote), 'quote': quote, 'line': 3}
    response = {'status': 'answered', 'answer': quote, 'versions': ['v2'],
                'citations': [c], 'trace_id': 'test-real-hash', 'mode': 'fixed_test_response'}
    agent = FakeAgent([response])
    session = ChatSession(agent, log_dir=None)
    session.ask('超时默认值是多少？')
    assert session.ask('来源呢？')['status'] == 'answered'
    source.write_text(text.replace('三十', '二十'), encoding='utf-8')
    result = session.ask('来源呢？')
    assert result['status'] == 'unavailable' and result['citations'] == []
    assert len(agent.calls) == 1
