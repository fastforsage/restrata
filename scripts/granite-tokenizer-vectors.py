#!/usr/bin/env python3
"""Create tokenizer ID vectors for comparison to the pinned llama.cpp oracle."""
import json
import sys
sys.path.insert(0, '/workspace/terminal/tools')
from strata_tokenizer import Tokenizer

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
if tok.pre != 'dbrx': sys.exit(f'expected dbrx, got {tok.pre!r}')
rows = [{'text': text, 'special': flag, 'ids': tok.encode(text, parse_special=flag)}
        for text in CASES for flag in (False, True)]
print('TOKENIZER_VECTORS ' + json.dumps(rows, ensure_ascii=True))
