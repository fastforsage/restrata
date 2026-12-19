#!/usr/bin/env python3
"""Validate Granite GGUF extraction/chat rendering and emit oracle comparison vectors."""
import json
import sys
import tempfile
from pathlib import Path
sys.path.insert(0, '/workspace/terminal')
sys.path.insert(0, '/workspace/terminal/tools')
from strata_tokenizer import Tokenizer, extract
from serve.frontend import ChatTemplate

CASES = [
    'Hello, world! 17 times 23 = 391.',
    'Объясни по-русски, почему небо голубое.',
    "It's I'M we're DON'T they'll", '1 12 123 1234 2026123456',
    'a\n\n  b\t c\r\n', ' café cafe\u0301 naïve élève',
    'Кириллица: Ёж, й, е\u0308; Україна', '中文 日本語 한국어',
    'العربية हिंदी', '🐈🚀 👩\u200d💻 🇷🇺',
    'def f(x):\n    return x % 2 == 0\n',
    '<|end_of_text|> <|start_of_role|>user<|end_of_role|>hello<|end_of_text|>',
    '   whitespace    ', 'one\u00a0two\u2003three',
]
if len(sys.argv) != 2: sys.exit('usage: granite-tokenizer-vectors.py MODEL')
tok = Tokenizer.from_gguf(sys.argv[1])
if tok.pre != 'dbrx' or tok.ignore_merges: sys.exit(f'unsupported tokenizer settings: pre={tok.pre!r}')
with tempfile.TemporaryDirectory(prefix='granite-tokenizer-') as tmp:
    cfg = extract(sys.argv[1], tmp)
    pack = Tokenizer.from_dir(Path(tmp) / 'tokenizer')
    if cfg['pre'] != 'dbrx' or cfg['ignore_merges'] or 'DBRX' not in cfg['pre_pattern_source']:
        sys.exit('invalid DBRX tokenizer pack metadata')
    if pack.special_ids != tok.special_ids: sys.exit('special token IDs changed on pack reload')
    for special in ('<|start_of_role|>', '<|end_of_role|>', '<|end_of_text|>'):
        ids = pack.encode(special, parse_special=True)
        if len(ids) != 1: sys.exit(f'Granite control marker is not a single token: {special}')
    end = pack.encode('<|end_of_text|>', parse_special=True)[0]
    stop_ids = {pack.special_ids[k] for k in ('tokenizer.ggml.eos_token_id', 'tokenizer.ggml.eot_token_id',
                                               'tokenizer.ggml.eom_token_id') if k in pack.special_ids}
    if end not in stop_ids: sys.exit('Granite end-of-text is not a declared stop ID; refusing API probe')
    path = Path(tmp) / 'tokenizer/chat_template.jinja'
    if not path.is_file(): sys.exit('model chat template missing from GGUF')
    template = ChatTemplate(path)
    special_kwargs = {name: pack.decode([pack.special_ids[key]]) for name, key in (
        ('bos_token', 'tokenizer.ggml.bos_token_id'), ('eos_token', 'tokenizer.ggml.eos_token_id'))
        if key in pack.special_ids}
    for messages in ([{'role': 'user', 'content': 'What is the largest ocean on Earth?'}],
                     [{'role': 'system', 'content': 'Answer briefly.'},
                      {'role': 'user', 'content': 'Привет, что такое вода?'}]):
        rendered = template.render(messages, add_generation_prompt=True, **special_kwargs)
        if ('<|start_of_role|>user<|end_of_role|>' not in rendered or
            '<|start_of_role|>assistant<|end_of_role|>' not in rendered or '<|end_of_text|>' not in rendered):
            sys.exit('rendered chat template lacks Granite role or end-of-text markers')
        CASES.append(rendered)
    # Inspect the real GGUF template without claiming output parity with HF.
    # Continue to API diagnostics even if a template lacks one optional feature.
    try:
        sample_tool = {'type': 'function', 'function': {'name': 'granite_probe_tool',
                       'description': 'probe', 'parameters': {'type': 'object', 'properties': {}}}}
        sample_doc = {'doc_id': 1, 'title': 'probe', 'text': 'GRANITE_DOCUMENT_PROBE_8431', 'source': ''}
        rich = template.render([{'role': 'user', 'content': 'probe'}], tools=[sample_tool],
                               documents=[sample_doc], add_generation_prompt=True, **special_kwargs)
        print('TOKENIZER TEMPLATE FEATURES: tool_name=' + str('granite_probe_tool' in rich) +
              ' documents=' + str('GRANITE_DOCUMENT_PROBE_8431' in rich), flush=True)
    except Exception as exc:
        print('TOKENIZER TEMPLATE FEATURES: render error=' + str(exc)[:300], flush=True)
    rows = []
    for text in CASES:
        for flag in (False, True):
            original = tok.encode(text, parse_special=flag)
            ids = pack.encode(text, parse_special=flag)
            if ids != original: sys.exit('tokenizer changed when extracted and reloaded')
            rows.append({'text': text, 'special': flag, 'ids': ids})
    print('TOKENIZER PACK: dbrx extracted/reloaded; control and declared stop IDs checked; model chat template rendered', flush=True)
    print('TOKENIZER_VECTORS ' + json.dumps(rows, ensure_ascii=True))
