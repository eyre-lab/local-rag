"""Rebuild the public, self-authored AsterQueue evaluation annotations.

Topics, not paraphrases, define the development/test split. Documents are
retrieval inputs shared by both splits; cases are never training data for Qwen.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.index import ROOT, read_source

DATASET_PATH = ROOT / 'eval/v2/dataset.json'


def build_dataset(corpus_dir=ROOT/'corpus'):
    corpus_dir = Path(corpus_dir)
    sources = {v: read_source(corpus_dir/f'{v}.md') for v in ('v1','v2')}
    cases = []

    def gold(version, section):
        source = sources[version]
        marker = f'## {section}\n\n'
        start = source.index(marker) + len(marker)
        end = source.find('\n## ', start)
        if end < 0:
            end = len(source)
        quote = source[start:end].rstrip()
        return {'doc_id':f'asterqueue-{version}', 'version':version, 'section':section,
                'quote':quote, 'start':start, 'end':start+len(quote),
                'source_sha':hashlib.sha256(source.encode('utf-8')).hexdigest()}

    def add(group, split, kind, question, version, facts=(), refs=(), status='answered', conversation=None):
        number = sum(c['group']==group for c in cases)+1
        required = [{'name':f'fact-{i+1}', 'alternatives':[f] if isinstance(f,str) else list(f)} for i,f in enumerate(facts)]
        c = {'id':f'{group}-{number:02}', 'group':group, 'split':split, 'type':kind,
             'question':question, 'version':version, 'answerable':status=='answered',
             'expected_status':status, 'required_facts':required,
             'gold_evidence':[gold(v,s) for v,s in refs], 'source_kind':'self_authored_synthetic_technical_manual',
             'annotation_method':'Codex authored against exact source spans; owner review pending; not independently human labelled'}
        if conversation:
            c['conversation'] = conversation
            c['conversation_assertions'] = {'response_mode':'citation_followup','llm_calls':0,'embedding_calls':0}
        cases.append(c)

    # All retry count, migration and related paraphrases stay in development.
    for v in ('v1','v2'):
        key = 'retry.max_retries' if v=='v1' else 'retry.max_attempts'
        ref=[(v,'重试配置')]
        rows = [
            (f'AsterQueue {v} 控制重试上限的完整配置键是什么？',[key]),
            (f'AsterQueue {v} 的 {key} 默认值是多少？',[key,'3' if v=='v1' else '5']),
            (f'AsterQueue {v} 的重试计数是否包含首次执行？',
             [('首次执行不计入','不包含首次') if v=='v1' else ('包含首次执行','包含首次')]),
            (f'AsterQueue {v} 怎样设置成失败后不重试？',[key,'0' if v=='v1' else '1']),
            (f'AsterQueue {v} 的 {key} 允许什么整数范围？',['0','10'] if v=='v1' else ['1','12']),
            (f'AsterQueue {v} 的重试上限超出允许范围会报什么错误码？',['E_CONFIG_101' if v=='v1' else 'E_CONFIG_202']),
            (f'AsterQueue {v} 在什么条件下停止本任务的重试？',['成功',('达到次数上限','达到总执行次数上限')]),
            (f'AsterQueue {v} 最终执行失败的任务进入哪里？',['死信队列']),
            (f'AsterQueue {v} 修改重试配置后需要做什么，新值影响哪些任务？',['重启工作进程','重启后领取的任务']),
        ]
        for q,facts in rows:
            add('retry_migration','dev','version_term',q,v,facts,ref)
    migration = [
        ('AsterQueue v2 还允许 retry.max_retries 旧配置吗？',['retry.max_retries','移除']),
        ('AsterQueue v2 配置文件出现旧重试键会怎样？',['启动失败','E_CONFIG_201']),
        ('从 v1 迁移到 v2，旧重试值为3，要保持最多执行次数，新值应是多少？',['retry.max_attempts','4']),
        ('迁移到 AsterQueue v2 并保持旧执行上限时，新配置与旧值的换算规则是什么？',[('旧值加 1','旧值加1')]),
        ('AsterQueue v2 如何采用新的默认重试行为？',['删除旧键','5']),
        ('修改 AsterQueue v2 迁移配置后应如何核对尝试次数？',['重启工作进程','测试任务','尝试次数']),
    ]
    for q,facts in migration:
        add('retry_migration','dev','migration',q,'v2',facts,[('v2','迁移与废弃配置')])
    for q in ['比较 AsterQueue v1 和 v2 的重试配置键、默认值及首次执行计数。',
              'AsterQueue v1 与 v2 的重试上限名称和计数语义有哪些差异？']:
        add('retry_migration','dev','comparison',q,'v1,v2',
            ['retry.max_retries','retry.max_attempts','3','5','额外重试','总执行次数'], [('v1','重试配置'),('v2','重试配置')])
    for v in ('v1','v2'):
        q=f'AsterQueue {v} 的重试默认值是多少？'
        add('retry_migration','dev','conversation',q,v,refs=[(v,'重试配置')],conversation=[q,'对应哪个章节？'])

    backoff = {
        'v1':[
            ('AsterQueue v1 重试等待间隔通过什么键配置、默认几秒？',['retry.delay_seconds','2']),
            ('AsterQueue v1 的重试间隔允许什么整数范围？',['0','60']),
            ('AsterQueue v1 使用固定间隔还是指数退避？',['固定间隔']),
            ('AsterQueue v1 有没有指数退避开关或随机抖动参数？',['没有指数退避开关','没有随机抖动参数']),
            ('AsterQueue v1 的重试间隔从什么时候开始计时？',['本次执行结束','不包含任务执行时间']),
            ('AsterQueue v1 改变等待间隔是否改变最多执行次数？',['不会改变最多执行次数'])],
        'v2':[
            ('AsterQueue v2 基础退避间隔的配置键和默认值是什么？',['retry.base_delay_seconds','1']),
            ('AsterQueue v2 退避等待上限的配置键和默认值是什么？',['retry.max_delay_seconds','8']),
            ('AsterQueue v2 前四次重试间隔依次为多少？',['1','2','4','8']),
            ('AsterQueue v2 默认失败重试采用什么退避规则？',['指数退避','2','8']),
            ('AsterQueue v2 退避策略是否带随机抖动？',['没有随机抖动']),
            ('AsterQueue v2 的两个退避参数需要满足什么约束？',['正整数','上限不得小于基础间隔']),
            ('AsterQueue v2 的重试间隔从哪一刻开始，是否包含执行时间？',['上次执行结束','不包含任务执行时间']),
            ('AsterQueue v2 的退避设置会不会改变总执行次数上限？',['不改变总执行次数上限'])]}
    for v,rows in backoff.items():
        for q,facts in rows:
            add('backoff','dev','direct',q,v,facts,[(v,'退避策略')])
    for q in ['AsterQueue v2 企业版一年多少钱？','AsterQueue v1 的商业授权按多少用户收费？',
              'AsterQueue v2 企业订阅有哪些套餐？','AsterQueue v1 能否提供购买折扣和续费报价？']:
        add('missing_commercial','dev','unanswerable',q,'v2' if 'v2' in q else 'v1',status='insufficient_evidence')
    for q in ['请比较 AsterQueue 两个版本的重试配置。','请对比 AsterQueue 的默认值差异。']:
        add('clarify_ambiguous','dev','clarification',q,None,status='need_clarification')

    # Test topics do not include development's retry/migration/backoff facts.
    for v in ('v1','v2'):
        rows = [
            (f'AsterQueue {v} 的单次任务超时默认是多少秒？',['30' if v=='v1' else '20']),
            (f'AsterQueue {v} 单次任务执行超时的完整配置键是什么？',['worker.timeout_seconds']),
            (f'AsterQueue {v} 每次执行的超时计时是否独立？',[('每次执行都独立计时','每次执行独立计时')]),
            (f'AsterQueue {v} 一次任务超时被计成什么结果？',[('一次失败','记为一次失败')]),
            (f'AsterQueue {v} 的 worker.timeout_seconds 是否限制排队等待时间？',[('不限制任务在队列里的等待时间','不限制排队等待时间')]),
            (f'AsterQueue {v} 的 worker.timeout_seconds 是否表示所有重试的累计时限？',[('不表示所有重试的总耗时','不表示所有重试的累计时限')]),
            (f'AsterQueue {v} 的超时秒数允许什么整数范围？',['1','300']),
            (f'AsterQueue {v} 的处理函数有外部请求时，还应配置什么超时？',['客户端超时']),
        ]
        for q,facts in rows:
            add('timeout','test','direct',q,v,facts,[(v,'超时设置')])
    add('timeout','test','comparison','比较 AsterQueue v1 与 v2 的单次任务默认超时秒数。','v1,v2',
        ['30','20'],[('v1','超时设置'),('v2','超时设置')])
    for v in ('v1','v2'):
        rows=[
            (f'AsterQueue {v} 的入队去重键名是什么？',['task.idempotency_key']),
            (f'AsterQueue {v} 默认去重窗口为多少小时？',['24' if v=='v1' else '48']),
            (f'AsterQueue {v} 的去重窗口从什么时候开始？',['首次成功入队']),
            (f'AsterQueue {v} 判断去重键时是否区分大小写？',['区分大小写']),
            (f'AsterQueue {v} 不提供幂等键时是否进行入队去重？',[('不会做入队去重','不去重')]),
            (f'AsterQueue {v} 采用什么投递语义？',['至少一次投递']),
            (f'AsterQueue {v} 是否保证恰好一次执行？',[('未承诺恰好一次执行','不等于恰好一次执行')]),
        ]
        for q,facts in rows:
            add('idempotency','test','direct',q,v,facts,[(v,'幂等与重复投递')])
    deployment=[
        ('v1','AsterQueue v1 服务默认监听地址是什么？',['server.host','127.0.0.1']),
        ('v1','AsterQueue v1 服务默认端口是多少？',['server.port','7301']),
        ('v1','AsterQueue v1 启动服务进程和工作进程的先后顺序是什么？',['先运行','asterqueue server','再运行','asterqueue worker']),
        ('v1','AsterQueue v1 配置文件中的相对路径以哪里为基准？',['配置文件所在目录']),
        ('v1','AsterQueue v1 提交演示任务前应确认什么状态？',['ready']),
        ('v2','AsterQueue v2 服务默认端口是多少？',['server.port','7302']),
        ('v2','AsterQueue v2 启动服务进程的完整命令是什么？',['asterqueue server --config config.yaml']),
        ('v2','AsterQueue v2 启动工作进程的完整命令是什么？',['asterqueue worker --config config.yaml']),
    ]
    for v,q,facts in deployment:
        add('deployment','test','direct',q,v,facts,[(v,'本地部署' if v=='v1' else '本地部署与排障')])
    diagnostic=[
        ('AsterQueue v1 的 E_CONN_001 表示什么，先检查哪些地方？',['无法连接服务','服务已启动','地址和端口']),
        ('AsterQueue v1 死信任务中保留哪两类排障信息？',['原始任务 ID','最后一次错误摘要']),
        ('AsterQueue v1 用什么命令查看死信队列？',['asterqueue deadletters list']),
        ('AsterQueue v1 修复业务错误后如何重放任务，记录会怎样？',['asterqueue deadletters replay TASK_ID','新的执行记录']),
    ]
    for q,facts in diagnostic:
        add('diagnostics','test','direct',q,'v1',facts,[('v1','故障排查')])
    for q in ['AsterQueue v2 如何配置 Kubernetes HPA 自动扩缩容？',
              'AsterQueue v1 的 Kafka 消息桥接参数是什么？',
              'AsterQueue v2 的量子加密算法如何选择？']:
        add('missing_features','test','unanswerable',q,'v1' if 'v1' in q else 'v2',status='insufficient_evidence')
    add('clarify_unknown_version','test','clarification','AsterQueue v9 的超时默认值是多少？','v9',status='need_clarification')
    q='AsterQueue v2 的 worker.timeout_seconds 默认是多少秒？'
    add('timeout','test','conversation',q,'v2',refs=[('v2','超时设置')],conversation=[q,'在哪个章节？'])
    assert len(cases)==96, len(cases)
    return {'schema_version':2,'name':'asterqueue-source-grounded-v2','purpose':'public development and evaluation examples; not a held-out research benchmark',
            'source_kind':'self_authored_synthetic_technical_manual','annotation_status':'machine_authored_source_verified_owner_review_pending',
            'split_protocol':'Topic groups are disjoint. Related retry and migration facts remain together. No fine-tuning or model training performed.',
            'source_hashes':{f'{v}.md':hashlib.sha256(s.encode()).hexdigest() for v,s in sources.items()},
            'counts':{'total':len(cases),'dev':sum(c['split']=='dev' for c in cases),'test':sum(c['split']=='test' for c in cases)},
            'cases':cases}


if __name__=='__main__':
    data=build_dataset()
    DATASET_PATH.parent.mkdir(parents=True,exist_ok=True)
    DATASET_PATH.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(data['counts']))
