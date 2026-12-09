"""Small, explicit conversation state around the bounded document agent.

Only a narrowly recognised source follow-up reuses the previous citations.
It revalidates those citations and performs no model/embedding call. New topics
always invoke the agent, so an unsuccessful topic cannot expose an older answer.
"""
from __future__ import annotations

import copy
import inspect
import json
import re
import time
import uuid
from pathlib import Path

from .ollama_client import InvalidOutput, ROOT, ToolFailure
from .graph import resolve_document_scope


def validate_existing_citation(citation):
    # Import lazily: the conversation wrapper has no separate validation rules.
    from .sources import validate_existing_citation as validate
    return validate(citation)


def _plain_question(question: str) -> str:
    return re.sub(r"[\s，,。.!！?？；;：:]", "", question).lower()


def is_source_followup(question: str) -> bool:
    """Recognise referential source requests, not arbitrary new topic queries."""
    value = _plain_question(question)
    if not value or len(value) > 50:
        return False
    # These prefixes contain no topic nouns. A query such as 'Ollama在哪一页'
    # fails the full match and therefore performs fresh retrieval.
    prefix = r"(?:(?:那|那么|请问|请|告诉我|请告诉我))?(?:(?:这个|这|它|该内容|该结论|这个结论|这个说明|这段内容|这段话|上一个答案|上一条回答|刚才的回答|上述内容)(?:的|对应的|对应)?)?(?:是|具体|对应的)?"
    source = r"(?:来源(?:是什么|是哪里|在哪|在哪里)?|出处(?:是什么|是哪里|在哪|在哪里)?|页码(?:是多少|是什么)?|(?:在|出自|来自|位于|对应)(?:哪里|哪(?:个|一|几)?(?:页|章|章节)|第几(?:页|章|章节))|(?:哪(?:个|一|几)?|第几)(?:页|章|章节)|(?:对应的?)?(?:章节|页码)(?:是什么|是多少)?)(?:介绍|说明|提到|写的)?(?:呢|吗)?"
    # Generic source nouns still refer to the prior answer. A full match keeps
    # questions containing new topic nouns on the fresh-retrieval path.
    subject = r"(?:(?:在|于)?(?:(?:对应|相关)(?:的)?|这篇|这份|该)?(?:原文|原始文档|原始论文|文档|论文)(?:中|里)?(?:的)?)?"
    return bool(re.fullmatch(prefix + subject + source, value))


def is_contextual_followup(question: str) -> bool:
    value = _plain_question(question)
    if not value or len(value) > 180:
        return False
    if re.match(r"^(?:另外|换个问题|新问题|再问一个|换个话题)", value):
        return False
    if re.match(r"^(?:(?:那|那么))?(?:它|这个|该参数|该配置|该功能|该服务|上述参数|上述配置|刚才的参数|刚才的配置)", value):
        return True
    if re.match(r"^(?:那|那么)(?:默认|具体|最大|最小|配置项|如何设置|怎么设置|怎么配置|可以|还有|能否|是否)", value):
        return True
    return bool(re.fullmatch(r"(?:那|那么)?v\d+(?:\.\d+)*(?:呢|的默认值呢|的配置呢)?", value))


def format_citation(citation: dict, index=None) -> str:
    """Render stored locations without guessing PDF pages or chapter names."""
    prefix = f"[{index}] " if index is not None else ""
    original = citation.get('original_path') or citation.get('source_path') or '来源未知'
    is_pdf = citation.get('source_type') == 'pdf' or citation.get('page_number') is not None
    section = citation.get('section') or '未识别章节'
    if citation.get('section_source') == 'unknown':
        section = '未识别章节'
    elif citation.get('section_source') in ('font_heuristic', 'combined'):
        section += '（章节含字体识别结果）'
    version = citation.get('version')
    if is_pdf:
        page = citation.get('page_number')
        if isinstance(page, int) and not isinstance(page, bool) and page > 0:
            location = f"PDF {original} 第 {page} 页（PDF物理页码）"
        else:
            location = f"PDF {original}（PDF页码未识别）"
        label = citation.get('page_label')
        if label is not None and str(label) != str(page):
            location += f"；PDF页标签：{label}"
        location += f"；章节：{section}"
        if citation.get('line') is not None:
            location += f"；提取文本第 {citation['line']} 行"
    else:
        location = f"{original}；章节：{section}"
        if citation.get('line') is not None:
            location += f"；第 {citation['line']} 行"
    if version and version != 'local':
        location += f"；版本：{version}"
    return prefix + location


class ChatSession:
    def __init__(self, agent, log_dir=ROOT / 'runs/chat', session_id=None):
        self.agent = agent
        self.session_id = session_id or uuid.uuid4().hex[:16]
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', self.session_id):
            raise ValueError('session_id must contain only letters, digits, hyphens or underscores')
        self.log_dir = Path(log_dir) if log_dir is not None else None
        self.history: list[dict] = []
        self.turn = 0
        self.previous_question: str | None = None  # Current topic anchor, not nested history.
        self.previous_versions: list[str] = []
        self.previous_doc_ids: list[str] | None = None
        self.last_result: dict | None = None

    def _clear_topic(self):
        self.previous_question = None
        self.previous_versions = []
        self.last_result = None

    def clear(self):
        """Clear conversational context; preserve already saved audit files."""
        self.history.clear()
        self._clear_topic()
        self.previous_doc_ids = None

    @staticmethod
    def _minimal(status, answer, reason):
        return {
            'status': status, 'answer': answer, 'reason': reason, 'versions': [],
            'citations': [], 'trace': [], 'trace_id': uuid.uuid4().hex[:12],
            'rewrites': 0, 'llm_calls': 0, 'embedding_calls': 0,
        }

    def _versions_in_question(self, question):
        manifest = getattr(self.agent, 'manifest', None)
        if isinstance(manifest, dict):
            available = {d.get('version') for d in manifest.get('documents', [])}
            if available == {'local'}:
                # Product versions mentioned inside imported PDFs are query
                # terms, not versions of the local corpus itself.
                return []
        detected = re.findall(r'(?<![A-Za-z0-9_])v\d+(?:\.\d+)*(?![A-Za-z0-9_])', question, flags=re.I)
        return list(dict.fromkeys(v.lower() for v in detected))

    def _source_followup(self):
        last = self.last_result
        if not last or last.get('status') != 'answered' or not last.get('citations'):
            return self._minimal('need_clarification', '当前没有可回查的上一轮答案。请先说明要查找的内容。',
                                 'no_previous_verified_answer')
        try:
            if self.previous_doc_ids is not None and any(
                c.get('doc_id') not in self.previous_doc_ids for c in last['citations']
            ):
                raise ToolFailure('上一轮引用不属于当前所选文档范围')
            checked = [validate_existing_citation(copy.deepcopy(c)) for c in last['citations']]
        except (ToolFailure, InvalidOutput, OSError, ValueError) as exc:
            result = self._minimal('unavailable', '原文或引用已变化，无法沿用旧位置。请重新导入文档、建立索引后提问。',
                                   f'citation_revalidation_failed: {exc}')
            return result
        seen, citations = set(), []
        for c in checked:
            key = (c.get('chunk_id'), c.get('source_path'), c.get('start'), c.get('end'))
            if key not in seen:
                citations.append(c)
                seen.add(key)
        result = self._minimal('answered', '\n'.join(format_citation(c, i) for i, c in enumerate(citations, 1)),
                               'revalidated_previous_citations')
        result.update(citations=citations, versions=list(last.get('versions') or []),
                      snapshot=last.get('snapshot'), mode='verified_citation_lookup',
                      source_trace_id=last.get('source_trace_id') or last.get('trace_id'))
        result['trace'] = [{'node': 'citation_followup', 'validated_ids': [c['chunk_id'] for c in citations],
                            'model_calls': 0, 'embedding_calls': 0}]
        return result

    def ask(self, question, version=None, doc_ids=None):
        began = time.monotonic()
        if not isinstance(question, str):
            raise TypeError('question must be a string')
        question = question.strip()
        self.turn += 1
        contextual = False
        resolved = question
        selected_version = version
        selected_docs = self.previous_doc_ids
        document_message = ''
        scope_changed = False
        if doc_ids is not None:
            selected_docs, document_message = resolve_document_scope(
                doc_ids, getattr(self.agent, 'manifest', {}))
            if not document_message:
                scope_changed = selected_docs != self.previous_doc_ids
                if scope_changed:
                    self._clear_topic()
                self.previous_doc_ids = selected_docs
        anchor = self.previous_question
        if document_message:
            self._clear_topic()
            result = self._minimal('need_clarification', document_message, 'document_scope')
            response_mode = 'clarification'
        elif not question:
            result = self._minimal('need_clarification', '请输入要查询的文档内容。', 'empty_question')
            response_mode = 'clarification'
        elif is_source_followup(question):
            # A changed version is a new scope, not a reference to an old answer.
            if version and set(v.strip().lower() for v in version.split(',') if v.strip()) != set(self.previous_versions):
                result = self._minimal('need_clarification', '本次版本与上一轮不同。请说明新版本中要查找的内容。',
                                       'source_followup_scope_changed')
            else:
                result = self._source_followup()
            response_mode = 'citation_followup' if result['status'] != 'need_clarification' else 'clarification'
            resolved = anchor or question
        else:
            contextual = is_contextual_followup(question)
            in_question = self._versions_in_question(question)
            if contextual and not anchor:
                result = self._minimal('need_clarification', '这条追问缺少前文主题。请说明具体文档内容或配置名称。',
                                       'missing_followup_topic')
                response_mode = 'clarification'
            else:
                if contextual:
                    resolved = f'前文主题问题：{anchor[:600]}\n当前追问：{question}\n只回答当前追问，沿用前文主题。'
                    if selected_version is None:
                        selected_version = ','.join(in_question or self.previous_versions) or None
                elif selected_version is None and in_question:
                    # Pass explicitly so dotted versions are not shortened by
                    # older question parsers, and never inherit a previous scope.
                    selected_version = ','.join(in_question)
                try:
                    options = {}
                    if selected_docs is not None:
                        parameters = inspect.signature(self.agent.ask).parameters
                        if 'doc_ids' not in parameters and not any(
                            p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()
                        ):
                            raise ToolFailure('当前问答组件不支持文档范围过滤，已停止。')
                        options['doc_ids'] = selected_docs
                    result = self.agent.ask(resolved, selected_version, log_dir=None, **options)
                    if selected_docs is not None and result.get('status') == 'answered' and any(
                        c.get('doc_id') not in selected_docs for c in result.get('citations', [])
                    ):
                        raise ToolFailure('回答引用越出所选文档范围，已停止。')
                except (ToolFailure, InvalidOutput, OSError, ValueError) as exc:
                    result = self._minimal('unavailable', '本地问答运行失败，请检查模型服务、导入记录和索引。', str(exc))
                    result['llm_calls'] = None  # The failed call's internal count is unknown.
                response_mode = 'rag'
                if not contextual:
                    self.previous_question = question
                self.previous_versions = list(result.get('versions') or [])
        result = copy.deepcopy(result)
        result.update(session_id=self.session_id, turn=self.turn, user_question=question,
                      resolved_question=resolved, response_mode=response_mode, doc_ids=selected_docs,
                      context={'used_previous_topic': contextual, 'anchor_question': anchor if contextual else None,
                               'requested_version': version, 'effective_version': selected_version,
                               'requested_doc_ids': doc_ids, 'effective_doc_ids': selected_docs,
                               'document_scope_changed': scope_changed})
        result.setdefault('elapsed_seconds', round(time.monotonic() - began, 3))
        result.setdefault('citations', [])
        if result['status'] != 'answered':
            result['citations'] = []
        # Replace even on failure: /sources must never fall back to a previous
        # successful topic after the user has asked about something else.
        self.last_result = copy.deepcopy(result)
        self.history.append(copy.deepcopy(result))
        if self.log_dir:
            directory = self.log_dir / self.session_id
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / f'turn-{self.turn:04}.json'
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        return result
