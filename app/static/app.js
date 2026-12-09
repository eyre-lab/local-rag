'use strict';

// All document, user and model text is inserted as text, never parsed as HTML.
const byId = (id) => document.getElementById(id);
const state = { config: null, documents: [], selected: null, session: null, busy: false, connected: false, visible: 60, filter: '', timer: null, toastTimer: null, hasMessages: false };
const ui = Object.fromEntries(['document-list','document-search','document-count','all-documents','refresh-documents','scope-title','scope-description','connection-status','connection-label','question','send','question-form','messages','welcome','alert','alert-text','reconnect','thinking','thinking-title','thinking-detail','new-chat','tutorial','followup-actions','page-followup','chat-scroll'].map((id) => [id, byId(id)]));

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content !== undefined && content !== null) node.textContent = String(content);
  return node;
}
function titleFor(doc) {
  if (!doc) return '全部文档';
  const path = String(doc.original_path || doc.path || doc.doc_id || '未命名文档');
  return doc.title || path.replaceAll('\\', '/').split('/').pop();
}
function selectedDocument() { return state.documents.find((doc) => doc.doc_id === state.selected) || null; }
function toast(message) {
  const node = byId('toast'); node.textContent = message; node.hidden = false;
  clearTimeout(state.toastTimer); state.toastTimer = setTimeout(() => { node.hidden = true; }, 4200);
}
function connection(label, kind = '') {
  ui['connection-label'].textContent = label;
  ui['connection-status'].className = 'connection' + (kind ? ' ' + kind : '');
}
function showAlert(message, reconnect = true) {
  ui['alert-text'].textContent = message; ui.alert.hidden = false; ui.reconnect.hidden = !reconnect;
}
function clearAlert() { ui.alert.hidden = true; }
function scrollToBottom() {
  requestAnimationFrame(() => {
    if (window.matchMedia('(max-width: 540px)').matches) {
      if (state.hasMessages) ui.thinking.hidden ? ui.messages.lastElementChild?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }) : ui.thinking.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    } else ui['chat-scroll'].scrollTop = ui['chat-scroll'].scrollHeight;
  });
}
function syncControls() {
  ui.send.disabled = state.busy || !state.connected || !ui.question.value.trim();
  ui['new-chat'].disabled = state.busy;
  ui['refresh-documents'].disabled = state.busy || !state.config;
  ui['all-documents'].disabled = state.busy;
  ui['document-search'].disabled = state.busy;
  document.querySelectorAll('.document-item, [data-followup], .retry-button').forEach((button) => { button.disabled = state.busy; });
  ui['question-form'].setAttribute('aria-busy', String(state.busy));
}
function beginBusy(title, detail) {
  state.busy = true; ui.thinking.hidden = false; ui['thinking-title'].textContent = title;
  ui['thinking-detail'].textContent = detail; const began = Date.now();
  clearInterval(state.timer);
  state.timer = setInterval(() => {
    const seconds = Math.floor((Date.now() - began) / 1000);
    ui['thinking-detail'].textContent = detail + (seconds >= 5 ? `（已等待 ${seconds} 秒）` : '');
  }, 1000);
  connection('正在处理', 'busy'); syncControls();
}
function endBusy() {
  state.busy = false; clearInterval(state.timer); ui.thinking.hidden = true;
  connection(state.connected ? '本地服务已连接' : '连接待恢复', state.connected ? '' : 'offline'); syncControls();
}

class RequestError extends Error {
  constructor(message, code = 0, requestId = '', detail = '') { super(message); this.code = code; this.requestId = requestId; this.detail = detail; }
}
async function request(path, options = {}) {
  let response;
  try { response = await fetch(path, { cache: 'no-store', ...options }); }
  catch (_) { throw new RequestError('暂时无法连接本地服务。请确认启动窗口仍在运行，再点击重试。'); }
  let data;
  try { data = await response.json(); }
  catch (_) { throw new RequestError('服务返回了无法识别的内容，请检查启动窗口或重新连接。', response.status); }
  if (!response.ok && !(data.status === 'unavailable' && typeof data.answer === 'string')) {
    const messages = { 404: '会话或接口不存在。服务可能已经重启，请重新开始对话。', 422: '问题或文档范围无效。请重新选择文档，并检查问题是否为空或超过长度限制。', 413: '请求内容过长，请缩短问题后重试。', 503: '本地问答服务暂不可用。请检查 Ollama、模型和索引目录，再点击重试。' };
    throw new RequestError(messages[response.status] || '请求未能完成，请稍后重试或查看启动终端。', response.status, data.request_id || '', typeof data.error === 'string' ? data.error : '');
  }
  return data;
}
function post(path, payload = {}) { return request(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }); }

function renderDocuments() {
  ui['document-list'].replaceChildren(); ui['document-count'].textContent = state.documents.length.toLocaleString('zh-CN');
  const selectedAll = !state.selected;
  ui['all-documents'].classList.toggle('selected', selectedAll); ui['all-documents'].setAttribute('aria-pressed', String(selectedAll));
  const filter = state.filter.toLocaleLowerCase();
  const documents = state.documents.filter((doc) => `${titleFor(doc)} ${doc.doc_id || ''} ${doc.original_path || ''}`.toLocaleLowerCase().includes(filter));
  byId('list-label').textContent = filter ? `找到 ${documents.length} 份文档` : '选择一份文档，回答更聚焦';
  if (!documents.length) {
    ui['document-list'].append(element('p', 'list-empty', state.documents.length ? '没有匹配的文档，试试其他关键词。' : state.config?.library_kind === 'pdf' ? '还没有可检索的文档。将 PDF 放入配置的输入文件夹，再点击“导入 PDF”。' : '当前论文库没有可读取的文档，请查看启动终端。'));
    return;
  }
  const fragment = document.createDocumentFragment();
  documents.slice(0, state.visible).forEach((doc) => {
    const button = element('button', 'document-item' + (doc.doc_id === state.selected ? ' selected' : ''));
    button.type = 'button'; button.disabled = state.busy; button.title = titleFor(doc); button.setAttribute('aria-pressed', String(doc.doc_id === state.selected));
    button.append(element('span', 'doc-icon', doc.source_type === 'pdf' ? '▧' : '▤'));
    const text = element('span', 'doc-text'); text.append(element('span', 'doc-name', titleFor(doc)));
    const meta = [];
    if (doc.source_type === 'pdf') { meta.push('PDF'); if (Number.isInteger(doc.page_count)) meta.push(`${doc.page_count} 页`); }
    else meta.push('论文正文');
    if (doc.version && doc.version !== 'local') meta.push(`版本 ${doc.version}`);
    if (doc.arxiv_id) meta.push(doc.arxiv_id);
    text.append(element('span', 'doc-meta', meta.join(' · '))); button.append(text, element('span', 'selected-mark', '✓'));
    button.addEventListener('click', () => selectDocument(doc.doc_id)); fragment.append(button);
  });
  if (documents.length > state.visible) {
    const more = element('button', 'text-button show-more', `再显示 60 份（剩余 ${documents.length - state.visible}）`); more.type = 'button';
    more.addEventListener('click', () => { state.visible += 60; renderDocuments(); }); fragment.append(more);
  }
  ui['document-list'].append(fragment);
}
function updateScope() {
  const doc = selectedDocument();
  ui['scope-title'].textContent = titleFor(doc); ui['scope-title'].title = titleFor(doc);
  ui['scope-description'].textContent = doc ? `仅在当前文档中查找；连续追问会沿用此范围。${doc.source_type === 'pdf' ? '引用可查看 PDF 物理页码。' : '引用显示章节与行号，不含原始 PDF 页码。'}` : '全部文档。建议先在左侧选择一份文档，减少同名内容干扰。';
  ui['page-followup'].hidden = state.config?.library_kind !== 'pdf';
  ui.question.placeholder = doc ? `询问“${titleFor(doc).slice(0, 45)}”中的内容…` : '输入问题，或先在左侧选择一份文档…';
}
function resetConversation(notify = false) {
  const oldSession = state.session; state.session = null;
  if (oldSession) post(`/sessions/${encodeURIComponent(oldSession)}/clear`).catch(() => { /* New session never inherits the old scope even if its cleanup fails. */ });
  state.hasMessages = false; ui.messages.replaceChildren(); ui.welcome.hidden = false; ui['followup-actions'].hidden = true;
  if (notify) toast('已开始新对话，先前内容不会进入下一次问答上下文。');
}
function selectDocument(id) {
  if (state.busy || id === state.selected) return;
  state.selected = id; resetConversation(); renderDocuments(); updateScope();
  toast(id ? '已切换文档，开始新的对话。' : '已切换为全部文档，开始新的对话。'); ui.question.focus();
}
function setQuestion(question) {
  ui.question.value = question; resizeQuestion(); syncControls(); ui.question.focus();
}
function resizeQuestion() { ui.question.style.height = 'auto'; ui.question.style.height = Math.min(160, Math.max(46, ui.question.scrollHeight)) + 'px'; }
function addMessage(kind) {
  state.hasMessages = true; ui.welcome.hidden = true;
  const wrapper = element('article', `message ${kind}`); wrapper.append(element('span', 'message-avatar', kind === 'user' ? '我' : '文'));
  const body = element('div', 'message-body'); const heading = element('div', 'message-heading'); heading.append(element('span', 'message-role', kind === 'user' ? '你' : '知文'));
  body.append(heading); wrapper.append(body); ui.messages.append(wrapper);
  return { wrapper, body, heading };
}
function addNotice(message) { ui.messages.append(element('p', 'system-notice', message)); }
function technicalDetails(data, elapsed) {
  const details = element('details', 'technical'); details.append(element('summary', '', '处理详情'));
  const list = element('dl');
  const entries = [['响应耗时', `${elapsed.toFixed(1)} 秒`], ['处理方式', data.response_mode === 'citation_followup' ? '回查并校验上一条原文引用' : data.response_mode === 'clarification' ? '请求补充信息' : '检索与证据判断']];
  if (Number.isInteger(data.llm_calls)) entries.push(['模型调用', `${data.llm_calls} 次`]);
  if (Number.isInteger(data.rewrites)) entries.push(['查询改写', `${data.rewrites} 次`]);
  if (data.request_id) entries.push(['请求编号', data.request_id]);
  if (data.trace_id) entries.push(['轨迹编号', data.trace_id]);
  entries.forEach(([name, value]) => list.append(element('dt', '', name), element('dd', '', value)));
  details.append(list);
  if (Array.isArray(data.trace) && data.trace.length) {
    const raw = element('details', 'technical'); raw.append(element('summary', '', '查看完整处理轨迹（开发调试）'), element('pre', '', JSON.stringify(data.trace, null, 2))); details.append(raw);
  }
  const response = element('details', 'technical');
  response.append(element('summary', '', '查看完整响应（开发调试）'), element('pre', '', JSON.stringify(data, null, 2)));
  details.append(response);
  return details;
}
function renderCitations(citations) {
  const details = element('details', 'evidence'); const summary = element('summary', '', '原文证据'); summary.append(element('span', 'evidence-count', `${citations.length} 处引用`)); details.append(summary);
  citations.forEach((citation, index) => {
    const card = element('div', 'citation');
    const doc = state.documents.find((item) => item.doc_id === citation.doc_id);
    const title = doc ? titleFor(doc) : String(citation.original_path || citation.source_path || citation.doc_id || '原文来源');
    const heading = element('div', 'citation-heading'); heading.append(element('span', 'citation-index', index + 1), element('span', 'citation-title', title)); card.append(heading);
    const tags = element('div', 'citation-location'); let section = citation.section || '未识别章节';
    if (citation.section_source === 'unknown') section = '未识别章节';
    tags.append(element('span', 'location-tag', `章节：${section}`));
    if (citation.section_source === 'font_heuristic' || citation.section_source === 'combined') tags.append(element('span', 'location-tag', '章节含字体识别结果'));
    if (Number.isInteger(citation.page_number) && citation.page_number > 0) {
      tags.append(element('span', 'location-tag', `PDF 第 ${citation.page_number} 页（物理页）`));
      if (citation.page_label != null && String(citation.page_label) !== String(citation.page_number)) tags.append(element('span', 'location-tag', `页标签：${citation.page_label}`));
    } else if (citation.source_type === 'pdf') tags.append(element('span', 'location-tag', 'PDF 页码未识别'));
    else tags.append(element('span', 'location-tag', '无 PDF 页码映射'));
    if (Number.isInteger(citation.line)) tags.append(element('span', 'location-tag', `${citation.source_type === 'pdf' ? '提取文本' : '原文'}第 ${citation.line} 行`));
    if (citation.version && citation.version !== 'local') tags.append(element('span', 'location-tag', `版本 ${citation.version}`));
    card.append(tags, element('blockquote', '', citation.quote || '未返回原文摘录'));
    if (citation.bounding_boxes?.length) card.append(element('p', 'citation-note', 'PDF 位置基于提取文本行，不代表逐字坐标。'));
    details.append(card);
  });
  return details;
}
function sourceFollowupText(citations) {
  const lines = ['上一条回答的出处：'];
  citations.forEach((citation, index) => {
    const doc = state.documents.find((item) => item.doc_id === citation.doc_id);
    const path = String(citation.original_path || citation.source_path || citation.doc_id || '未命名文档');
    const title = doc ? titleFor(doc) : path.replaceAll('\\', '/').split('/').pop();
    let section = citation.section || '未识别章节';
    if (citation.section_source === 'unknown') section = '未识别章节';
    const location = [];
    if (Number.isInteger(citation.page_number) && citation.page_number > 0) location.push(`PDF 第 ${citation.page_number} 页（物理页码）`);
    else if (citation.source_type === 'pdf') location.push('PDF 页码未识别');
    if (Number.isInteger(citation.line)) location.push(`${citation.source_type === 'pdf' ? '提取文本' : '原文'}第 ${citation.line} 行`);
    if (citation.version && citation.version !== 'local') location.push(`版本 ${citation.version}`);
    lines.push(`${index + 1}. ${title}`, `章节：${section}${['font_heuristic', 'combined'].includes(citation.section_source) ? '（含字体识别结果）' : ''}`);
    if (location.length) lines.push(location.join(' · '));
    if (index < citations.length - 1) lines.push('');
  });
  return lines.join('\n');
}
function renderAnswer(data, elapsed) {
  const message = addMessage('assistant');
  const statuses = { answered: ['找到相关证据', ''], insufficient_evidence: ['证据不足', 'warning'], need_clarification: ['需要补充信息', 'warning'], unavailable: ['服务暂不可用', 'error'] };
  const status = statuses[data.status] || ['返回状态待核对', 'warning']; message.heading.append(element('span', `result-status ${status[1]}`, status[0]));
  const displayAnswer = data.status === 'answered' && data.response_mode === 'citation_followup' && Array.isArray(data.citations) && data.citations.length ? sourceFollowupText(data.citations) : data.answer;
  message.body.append(element('p', 'message-text', displayAnswer || (data.status === 'unavailable' ? '本地模型或索引暂不可用，请查看启动终端后重试。' : '服务没有返回可显示的回答，请重新提问。')));
  const hints = { insufficient_evidence: '当前证据不足以支持答案。试着选择具体文档、加入原文关键词或补充材料；这不等于文档一定没有相关内容。', need_clarification: '请补充文档、版本或具体主题。若要追问章节或页码，先问一个内容问题，获得可回查的引用。', unavailable: '这是运行故障，不是文档无答案。请确认启动窗口、Ollama 和索引状态正常后重试。' };
  if (hints[data.status]) message.body.append(element('p', 'result-help', hints[data.status]));
  if (Array.isArray(data.citations) && data.citations.length) { message.body.append(renderCitations(data.citations)); ui['followup-actions'].hidden = false; }
  else ui['followup-actions'].hidden = true;
  message.body.append(technicalDetails(data, elapsed));
  return message;
}
function addRetry(body, question) {
  const retry = element('button', 'button secondary retry-button', '重试'); retry.type = 'button';
  retry.addEventListener('click', () => { retry.remove(); submitQuestion(question, true); }); body.append(retry);
}
function renderError(error, question) {
  const message = addMessage('assistant'); message.heading.append(element('span', 'result-status error', '请求未完成'));
  message.body.append(element('p', 'message-text', error.message));
  if (error.detail || error.requestId) {
    const details = element('details', 'technical'); details.append(element('summary', '', '故障详情'), element('pre', '', [error.detail, error.requestId ? `请求编号：${error.requestId}` : ''].filter(Boolean).join('\n'))); message.body.append(details);
  }
  addRetry(message.body, question);
}

async function submitQuestion(question, retry = false) {
  question = String(question).trim(); if (!question || state.busy) return;
  if (!state.connected && !retry) { showAlert('本地服务尚未连接，请先点击“重新连接”。'); return; }
  if (question.length > 4000) { toast('问题最长为 4000 个字符，请缩短后重试。'); return; }
  clearAlert(); if (!retry) { const message = addMessage('user'); message.body.append(element('p', 'message-text', question)); }
  ui.question.value = ''; resizeQuestion(); const started = performance.now();
  beginBusy(state.session ? '正在检索文档与核对证据…' : '正在准备索引与本地问答…', '系统会按需检索、核对证据，最多补检一次。首次加载可能稍久。'); scrollToBottom();
  try {
    if (!state.session) { const session = await post('/sessions'); state.session = session.session_id; }
    const payload = { question }; if (state.selected) payload.doc_ids = [state.selected];
    let data;
    try { data = await post(`/sessions/${encodeURIComponent(state.session)}/messages`, payload); }
    catch (error) {
      if (error.code !== 404) throw error;
      // A 404 means the question was not run. Recover once, never repeat an
      // unknown network outcome which might already have reached the model.
      const session = await post('/sessions'); state.session = session.session_id;
      addNotice('本地服务的会话已失效，已建立新会话。请重新说明之前的主题；当前文档范围保留。');
      data = await post(`/sessions/${encodeURIComponent(state.session)}/messages`, payload);
    }
    if (data.corpus_refreshed) addNotice('检测到文档更新，后端已重置旧上下文；下面使用当前文档内容。');
    state.connected = true;
    const message = renderAnswer(data, (performance.now() - started) / 1000);
    if (data.status === 'unavailable') addRetry(message.body, question);
  } catch (error) {
    if (error.code === 0) { state.connected = false; showAlert('本地服务连接中断。恢复启动窗口中的服务后，可点击“重试”或“重新连接”。'); }
    renderError(error, question);
  }
  finally { endBusy(); scrollToBottom(); ui.question.focus({ preventScroll: true }); }
}

function applyConfig(config) {
  if (!['corpus', 'pdf'].includes(config.library_kind)) throw new RequestError('无法确认当前文档库类型，请重新连接或检查服务版本。');
  state.config = config; document.title = `${config.title || '知文'} · 文档问答`;
  byId('library-hint').textContent = config.library_kind === 'corpus' ? '论文库 · 提供章节与行号，无原始 PDF 页码。' : '个人 PDF · 放入配置的输入文件夹后导入，具体路径见使用教程。';
  ui['refresh-documents'].textContent = config.library_kind === 'corpus' ? '↻ 刷新列表' : '＋ 导入 PDF';
  byId('tutorial-library').textContent = config.library_kind === 'corpus' ? '当前为 QASPER 论文库。左侧搜索论文标题并选中，或用“全部文档”跨论文检索。在大论文库中，先选论文通常更容易找到准确证据。“刷新列表”只更新列表，不会重新建立全部索引。' : '当前为个人 PDF 库。把 PDF 放入配置的输入文件夹（路径见下方第 4 步），点击左侧“导入 PDF”，完成后选择文件提问；点击“全部文档”可跨文件检索。';
  byId('input-directory').textContent = config.input_directory || 'inbox';
  byId('tutorial-mode-switch').textContent = config.library_kind === 'corpus' ? '论文库和个人 PDF 使用独立入口与索引，不会自动混合。在当前论文库页面放入 PDF 不会自动导入；请使用项目 README 中的 PDF 模式启动命令。' : '论文库和个人 PDF 使用独立入口与索引，不会自动混合。“导入 PDF”会更新当前个人库并清空会话上下文；若要询问公开论文，请切换到论文库启动入口。';
  byId('tutorial-language').hidden = config.library_kind !== 'corpus';
  byId('welcome-note').textContent = config.library_kind === 'corpus' ? '当前为英文论文库，建议使用英文关键词提问。章节与行号可回查，无原始 PDF 页码。' : 'PDF 在本机预处理并保存物理页码。扫描图片需先做 OCR，再导入带文本层的 PDF。';
  const sample = document.querySelector('[data-example="specific"]');
  sample.querySelector('strong').textContent = config.library_kind === 'corpus' ? 'What languages are the model transferred to?' : '这里是否提到了超时配置？';
  sample.querySelector('span:last-child').firstChild.textContent = config.library_kind === 'corpus' ? '选择示例论文并填入问题 ' : '把“超时配置”换成你关心的主题 ';
}
async function loadDocuments() {
  const result = await request('/documents');
  if (!Array.isArray(result.documents)) throw new RequestError('文档列表格式不正确，请检查服务版本。');
  state.documents = result.documents.filter((doc) => typeof doc.doc_id === 'string');
  if (state.selected && !state.documents.some((doc) => doc.doc_id === state.selected)) { state.selected = null; resetConversation(); toast('先前选中的文档已不在当前文档库，已切换为全部文档。'); }
  renderDocuments(); updateScope();
}
async function connect() {
  if (state.busy) return;
  clearAlert(); beginBusy('正在连接本地文档库…', '正在读取文档列表，不会重新向量化已有语料。');
  try {
    const config = await request('/ui/config'); applyConfig(config); await loadDocuments(); state.connected = true;
  } catch (error) { state.connected = false; showAlert(error.message); ui['document-list'].replaceChildren(element('p', 'list-empty', '文档列表尚未载入。请确认服务运行后重新连接。')); }
  finally { endBusy(); }
}
async function refreshDocuments() {
  if (state.busy || !state.config) return;
  if (state.config.library_kind === 'pdf' && !window.confirm('将扫描 inbox 中的 PDF、预处理并更新索引，同时重置当前会话。首次导入或新增内容较多时可能需要几分钟。现在开始？')) return;
  clearAlert(); const pdf = state.config.library_kind === 'pdf';
  beginBusy(pdf ? '正在导入 PDF 与更新索引…' : '正在刷新文档列表…', pdf ? '正在本地提取文本、保存页码并准备检索，请保持页面和启动窗口开启。' : '只读取已有文档列表，不重建向量索引。');
  try {
    if (pdf) { await post('/ingest'); resetConversation(); }
    await loadDocuments(); state.connected = true;
    toast(pdf ? 'PDF 导入完成，已开启新对话。' : '文档列表已刷新。');
  } catch (error) { showAlert(error.message); }
  finally { endBusy(); }
}

ui['question-form'].addEventListener('submit', (event) => { event.preventDefault(); submitQuestion(ui.question.value); });
ui.question.addEventListener('input', () => { resizeQuestion(); syncControls(); });
ui.question.addEventListener('keydown', (event) => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!ui.send.disabled) submitQuestion(ui.question.value); } });
ui['document-search'].addEventListener('input', () => { state.filter = ui['document-search'].value.trim(); state.visible = 60; renderDocuments(); });
ui['all-documents'].addEventListener('click', () => selectDocument(null));
ui['new-chat'].addEventListener('click', () => { if (!state.busy) { resetConversation(true); ui.question.focus(); } });
ui['refresh-documents'].addEventListener('click', refreshDocuments); ui.reconnect.addEventListener('click', connect);
document.querySelectorAll('[data-followup]').forEach((button) => button.addEventListener('click', () => setQuestion(button.dataset.followup)));
document.querySelectorAll('[data-example]').forEach((button) => button.addEventListener('click', () => {
  if (state.busy) return;
  if (button.dataset.example === 'source') { setQuestion('对应原文在哪一章节？'); toast('先获得一条有引用的回答，再追问出处。'); return; }
  if (state.config?.library_kind === 'corpus') {
    const sample = state.documents.find((doc) => doc.doc_id === 'qasper-2002-07306');
    if (sample) selectDocument(sample.doc_id);
    setQuestion('What languages are the model transferred to?');
  } else setQuestion('这里是否提到了超时配置？');
}));
function openTutorial() { if (!ui.tutorial.open) ui.tutorial.showModal(); }
function closeTutorial() { ui.tutorial.close(); }
byId('open-tutorial').addEventListener('click', openTutorial); byId('welcome-tutorial').addEventListener('click', openTutorial);
byId('close-tutorial').addEventListener('click', closeTutorial); byId('tutorial-done').addEventListener('click', () => { closeTutorial(); ui.question.focus(); });
ui.tutorial.addEventListener('click', (event) => { if (event.target === ui.tutorial) { const rect = ui.tutorial.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) closeTutorial(); } });
connect();
