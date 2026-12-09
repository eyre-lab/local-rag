"""Whole-chunk context selection with a conservative UTF-8 byte upper bound."""
import json


def fit_chunks(chunks, versions, config):
    # Byte-level fallback BPE has at most one token per byte. Reserve room for
    # role/schema/system overhead and output; this is deliberately conservative.
    cap = max(256, config['num_ctx'] - config['num_predict'] - 1600)
    chosen, dropped, used, chars = [], [], 0, 0
    queues = [[c for c in chunks if c['version']==v] for v in versions]
    while any(queues):
        for queue in queues:
            if not queue:
                continue
            c = queue.pop(0)
            cost = len(json.dumps({k:c[k] for k in ('chunk_id','version','section','text')},ensure_ascii=False).encode('utf-8'))
            if used+cost <= cap and chars+len(c['text']) <= config['evidence_char_budget']:
                chosen.append(c); used+=cost; chars+=len(c['text'])
            else:
                dropped.append(c['chunk_id'])
    return chosen, {'budget_byte_upper_bound':cap,'selected_bytes':used,'selected_chars':chars,'dropped_ids':dropped,
                    'note':'Conservative byte bound for document content; full request also contains question, system and schema.'}
