#!/usr/bin/env python3
"""Varied long-context retrieval and recurrent-state diagnostics. Not an acceptance benchmark."""
import importlib.util
import random
import re
import subprocess
import sys
import time
from pathlib import Path

spec = importlib.util.spec_from_file_location('overnight', Path(__file__).with_name('check-granite-overnight.py'))
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

# Bounded for the MI50; actual tokenizer lengths are printed. Each size is
# tested at three target positions with independently generated distractors.
SIZES = (40, 120, 240)
POSITIONS = ('start', 'middle', 'end')
ADJECTIVES = ('amber', 'silent', 'silver', 'northern', 'dry', 'hidden', 'distant', 'brisk', 'ancient')
OBJECTS = ('sensor', 'notebook', 'beacon', 'compass', 'sample', 'cable', 'archive', 'valve', 'battery')
LOCATIONS = ('laboratory', 'station', 'harbor', 'warehouse', 'observatory', 'island', 'valley')


def make_case(count, position, lang):
    if count < 3 or position not in POSITIONS or lang not in ('en', 'ru'):
        raise ValueError('invalid case')
    rng = random.Random(1109 + count * 17 + POSITIONS.index(position))
    target = {'start': 1, 'middle': count // 2, 'end': count - 2}[position]
    rows = []
    for i in range(count):
        code = f'ZX-{(i * 104729 + count * 4099) % 900000 + 100000:06d}'
        adj, obj, loc = rng.choice(ADJECTIVES), rng.choice(OBJECTS), rng.choice(LOCATIONS)
        rows.append(f'Record {i:04d}: code {code}; the {adj} {obj} was logged at the {loc}; '
                    f'batch {rng.randrange(1000, 10000)} and shelf {rng.randrange(10, 99)}.')
        if i == target: expected = code
    if lang == 'ru':
        intro = 'Прочитай записи. В каждой записи есть код. Не угадывай код по соседним строкам.\n'
        question = f'\nКакой точный код указан в записи Record {target:04d}? Ответь только кодом.'
    else:
        intro = 'Read the records. Each record has its own code. Do not use a neighboring code.\n'
        question = f'\nWhat exact code is listed in Record {target:04d}? Answer with only that code.'
    return intro + '\n'.join(rows) + question, expected


def run(service, gpu, cpu, model, name, folder, engine_class=base.Engine, text_tool=base.text_tool,
        sizes=SIZES, positions=POSITIONS):
    folder = Path(folder)
    report = folder / 'stress-summary.txt'
    def say(text):
        print(text, flush=True)
        with report.open('a', encoding='utf-8') as f: print(text, file=f)
    exact = same = reused_count = total = 0
    for size in sizes:
        for position in positions:
            lang = 'ru' if position == 'middle' else 'en'
            records = size
            # Adapt to tokenization; never silently claim an untested length.
            for _ in range(4):
                prompt, expected = make_case(records, position, lang)
                ids = text_tool(service, cpu, model, 'prompt', prompt)
                if not re.fullmatch(r'\d+(?:,\d+)*', ids): raise RuntimeError('invalid tokenized prompt')
                count = len(ids.split(','))
                if count <= 7800: break
                records = max(3, int(records * 7400 / count))
            else:
                raise RuntimeError(f'cannot fit case within 7800 tokens: {count}')
            total += 1
            tag = f'stress-{size}-{position}'
            (folder / f'{tag}-prompt.txt').write_text(prompt, encoding='utf-8')
            say(f'\n=== case={tag} language={lang} records={records} prompt_tokens={count} expected={expected} ===')
            start = time.monotonic()
            warm = engine_class(service, gpu, model, name, folder, tag + '-warm',
                                max_context=count + 64, request_timeout=7200)
            try:
                a1, resume1, finish1 = warm.request(ids, 24)
                answer = text_tool(service, cpu, model, 'decode', ','.join(map(str, a1)))
                # Reuse an evaluated prompt, then switch to an unrelated request and back.
                extended = ids + ',' + str(a1[0])
                w, resume_w, finish_w = warm.request(extended, 12)
                b, resume_b, finish_b = warm.request('345,286,1763', 8)
                a2, resume2, finish2 = warm.request(ids, 24)
            finally:
                warm.close()
            say(f'A1 answer={answer!r} finish={finish1} resume={resume1}; expected={expected}')
            if expected.upper() in answer.upper(): exact += 1
            else: say('RETRIEVAL NO EXACT MATCH (inspect answer; not automatically an engine fault)')
            say(f'A/B/A equal={(a1, finish1) == (a2, finish2)} B={b} B_resume={resume_b} A2_resume={resume2}')
            if (a1, finish1) != (a2, finish2):
                raise RuntimeError(f'{tag}: A/B/A mismatch')
            fresh = engine_class(service, gpu, model, name, folder, tag + '-fresh',
                                 max_context=count + 64, request_timeout=7200)
            try:
                c, resume_c, finish_c = fresh.request(extended, 12)
            finally:
                fresh.close()
            if resume_c != 0: raise RuntimeError(f'{tag}: fresh process unexpectedly resumed')
            if (w, finish_w) != (c, finish_c):
                say(f'warm={w} fresh={c}; finish warm={finish_w} fresh={finish_c}')
                raise RuntimeError(f'{tag}: warm/fresh continuation mismatch')
            same += 1
            if resume_w >= count - 1:
                reused_count += 1
                state = 'PASS'
            else:
                state = 'INCONCLUSIVE (not enough reused prefix)'
            say(f'{state}: continuation equal; reused={resume_w}/{count}; '
                f'elapsed={time.monotonic() - start:.1f}s')
    say(f'\nSUMMARY cases={total} answer_contains_expected={exact}/{total} '
        f'continuation_equal={same}/{total} long_prefix_reused={reused_count}/{total}.')
    say('Exact retrieval is a small manual-review probe; logits, arbitrary contexts and production lifecycle remain unverified.')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 7:
            raise ValueError('usage: check-granite-stress.py SERVICE GPU_IMAGE CPU_IMAGE MODEL NAME LOGDIR')
        run(*sys.argv[1:])
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
        sys.exit(f'stress check failed: {e}')
