#!/usr/bin/env python3
"""Bounded long-context/state checks, with warm-vs-fresh generation comparison."""
import importlib.util
import os
import re
import sys
import time
from pathlib import Path

spec = importlib.util.spec_from_file_location('overnight', Path(__file__).with_name('check-granite-overnight.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def context_sizes(value):
    if not re.fullmatch(r'[0-9]+(?:,[0-9]+){0,3}', value):
        raise ValueError('GRANITE_CONTEXTS must be 1–4 comma-separated integers')
    sizes = list(map(int, value.split(',')))
    if any(n < 32 or n > 8192 for n in sizes) or len(set(sizes)) != len(sizes):
        raise ValueError('context sizes must be unique and between 32 and 8192')
    return sizes


def run(service, gpu, model, name, folder, sizes, engine_class=module.Engine):
    folder = Path(folder)
    report = folder / 'deep-summary.txt'
    def say(text):
        print(text, flush=True)
        with report.open('a', encoding='utf-8') as f: print(text, file=f)
    inconclusive = 0
    for n in sizes:
        say(f'\n=== context {n} tokens (synthetic IDs, context cap {n + 32}) ===')
        # Fixed known-valid IDs, not a language-quality prompt. Distinct intervening
        # request prevents the A/B/A check from being merely identical consecutive requests.
        cycle = [1, 2, 345, 286, 1763, 662, 15818, 1454]
        prefix = ','.join(str(cycle[i % len(cycle)]) for i in range(n))
        start = time.monotonic()
        warm = engine_class(service, gpu, model, name, folder, f'deep-{n}-warm',
                            max_context=n + 32, request_timeout=7200)
        try:
            a1, resume1, end1 = warm.request(prefix, 8)
            extended = prefix + ',' + str(a1[0])
            reused, resume2, end2 = warm.request(extended, 8)
            b, resume_b, end_b = warm.request('345,286,1763', 8)
            a2, resume3, end3 = warm.request(prefix, 8)
            say(f'warm A1: tokens={a1} resume={resume1} finish={end1}')
            say(f'warm A+1: tokens={reused} resume={resume2} finish={end2}')
            say(f'warm B: tokens={b} resume={resume_b} finish={end_b}')
            say(f'warm A2: tokens={a2} resume={resume3} finish={end3}')
        finally:
            warm.close()
        if (a1, end1) != (a2, end3):
            raise RuntimeError(f'context {n}: A/B/A output differs')
        fresh = engine_class(service, gpu, model, name, folder, f'deep-{n}-fresh',
                             max_context=n + 32, request_timeout=7200)
        try:
            cold, cold_resume, cold_end = fresh.request(extended, 8)
            say(f'fresh A+1: tokens={cold} resume={cold_resume} finish={cold_end}')
        finally:
            fresh.close()
        if cold_resume != 0:
            raise RuntimeError(f'context {n}: fresh process unexpectedly reused prefix')
        if (reused, end2) != (cold, cold_end):
            raise RuntimeError(f'context {n}: reused output differs from fresh output')
        if resume2 < n - 1:
            say(f'INCONCLUSIVE context={n}: reused only {resume2} tokens; long-prefix restore not established')
            inconclusive += 1
        else:
            say(f'PASS context={n}: A/B/A and warm/fresh tokens match; reused={resume2}; '
                f'elapsed={time.monotonic() - start:.1f}s')
    say(f'Finished contexts={sizes}, inconclusive={inconclusive}. Synthetic inputs; logits, model quality, '
        'larger contexts and other lifecycle paths remain unverified.')


def retrieval(service, gpu, cpu, model, name, folder, engine_class=module.Engine, text_tool=module.text_tool):
    """One natural-language retrieval probe; exact match is informative, not a benchmark."""
    folder = Path(folder)
    filler = ('В архиве хранятся описания экспедиций, списки оборудования и отчёты наблюдений. '
              'Эти сведения приведены для контекста и не содержат искомого кода. ')
    prompt = ('Запомни точный секретный код для вопроса в конце: COBALT-7429.\n' + filler * 70 +
              '\nКакой точный секретный код был указан в начале? Ответь только кодом.')
    ids = text_tool(service, cpu, model, 'prompt', prompt)
    if not re.fullmatch(r'\d+(?:,\d+)*', ids):
        raise RuntimeError('invalid retrieval prompt tokens')
    count = len(ids.split(','))
    if not 512 <= count <= 6000:
        raise RuntimeError(f'unexpected retrieval prompt length: {count}')
    print(f'\n=== real Russian retrieval prompt: {count} tokens ===', flush=True)
    engine = engine_class(service, gpu, model, name, folder, 'deep-retrieval',
                          max_context=count + 64, request_timeout=7200)
    try:
        tokens, resume, finish = engine.request(ids, 32)
        answer = text_tool(service, cpu, model, 'decode', ','.join(map(str, tokens)))
    finally:
        engine.close()
    match = 'COBALT-7429' in answer.upper()
    summary = (f'RETRIEVAL {"MATCH" if match else "NO EXACT MATCH"}: prompt_tokens={count} '
               f'resume={resume} finish={finish} answer={answer!r} (manual review required)')
    print(summary, flush=True)
    with (folder / 'deep-summary.txt').open('a', encoding='utf-8') as f: print(summary, file=f)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 7:
            raise ValueError('usage: check-granite-deep.py SERVICE GPU_IMAGE CPU_IMAGE MODEL NAME LOGDIR')
        service, gpu, cpu, model, name, folder = sys.argv[1:]
        run(service, gpu, model, name, folder, context_sizes(os.environ.get('GRANITE_CONTEXTS', '256,1024,2048')))
        retrieval(service, gpu, cpu, model, name, folder)
    except (OSError, RuntimeError, ValueError) as e:
        sys.exit(f'deep check failed: {e}')
