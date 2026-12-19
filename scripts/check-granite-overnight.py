#!/usr/bin/env python3
"""Bounded, unattended Granite diagnostics. Answers require human review."""
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

PROMPTS = [
    ('english', 'Explain why the sky looks blue in two short sentences.', 96),
    ('russian', 'Объясни по-русски, почему небо голубое, в двух коротких предложениях.', 128),
    ('arithmetic', 'Вычисли 17 умножить на 23. Покажи вычисление и итог.', 96),
    ('code', 'Write a short Python function that returns the sum of even integers in a list.', 160),
    ('long', 'Write a clear, structured explanation of how a computer program runs, including memory, CPU, and operating system.', 256),
]


def text_tool(service, image, model, operation, value):
    p = subprocess.run(['docker', 'run', '--rm', '--volumes-from', service + ':ro',
                        '--entrypoint', '/usr/local/bin/granite-text', image, model, operation, value],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=300)
    if p.returncode:
        raise RuntimeError(f'text tool {operation} failed: {p.stderr[-3000:]}')
    return p.stdout.strip()


class Engine:
    def __init__(self, service, image, model, name, logdir, tag, max_context=512, request_timeout=3600, prompt_batch=None):
        self.log = open(logdir / f'{tag}-protocol.log', 'w', buffering=1)
        self.err = open(logdir / f'{tag}-stderr.log', 'w', buffering=1)
        self.queue = queue.Queue()
        self.request_timeout = request_timeout
        self.proc = subprocess.Popen(['docker', 'run', '-i', '--rm', '--name', name,
             '--device=/dev/kfd', '--device=/dev/dri', '--volumes-from', service + ':ro',
             '-e', 'RESTRATA_EXPERIMENTAL_GRANITE=1', '--entrypoint', '/usr/local/bin/strata-poly',
             image, '--model', model, '--serve', '--max-context', str(max_context), '--window', '1', '--no-draft']
             + (['--prompt-batch', str(prompt_batch)] if prompt_batch is not None else []),
             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True, bufsize=1)
        def reader():
            try:
                for line in self.proc.stdout:
                    self.log.write(line)
                    self.queue.put(line.strip())
            finally:
                self.queue.put(None)
        self.reader = threading.Thread(target=reader, daemon=True)
        self.reader.start()

    def request(self, ids, limit):
        self.proc.stdin.write(f'GEN {limit} temperature=0 {ids}\n')
        self.proc.stdin.flush()
        deadline = time.monotonic() + self.request_timeout
        tokens, resume = [], None
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0: raise RuntimeError('request deadline exceeded')
            try: line = self.queue.get(timeout=remaining)
            except queue.Empty: raise RuntimeError('request deadline exceeded')
            if line is None: raise RuntimeError('engine exited before DONE; inspect stderr')
            p = line.split()
            if not p: continue
            if p[0] == 'ERR': raise RuntimeError(line)
            if p[0] == 'RESUME':
                if len(p) != 2 or resume is not None: raise RuntimeError('invalid RESUME')
                resume = int(p[1])
            elif p[0] == 'T':
                if len(p) != 2 or int(p[1]) < 0: raise RuntimeError('invalid token')
                tokens.append(int(p[1]))
            elif p[0] == 'DONE':
                if len(p) < 6 or resume is None or int(p[1]) != len(tokens) or not 1 <= len(tokens) <= limit or p[5] not in ('length', 'stop'):
                    raise RuntimeError('incomplete or abnormal DONE: ' + line)
                return tokens, resume, p[5]

    def close(self):
        try:
            if self.proc.poll() is None:
                self.proc.stdin.write('QUIT\n'); self.proc.stdin.flush()
                # The engine's input reader waits for EOF even after receiving QUIT.
                self.proc.stdin.close()
                self.proc.wait(timeout=120)
            if self.proc.returncode:
                raise RuntimeError(f'engine exited with status {self.proc.returncode}; inspect stderr')
        finally:
            if self.proc.poll() is None:
                self.proc.kill(); self.proc.wait()
            self.reader.join(timeout=5)
            self.err.close()
            if not self.reader.is_alive():
                self.log.close()


def main(service, gpu, cpu, model, name, folder, prefix_only=False):
    folder = Path(folder)
    report = folder / 'answers.txt'
    def say(s):
        print(s, flush=True)
        with report.open('a', encoding='utf-8') as f: print(s, file=f)
    prompts = []
    for label, text, limit in (PROMPTS[:1] if prefix_only else PROMPTS):
        ids = text_tool(service, cpu, model, 'prompt', text)
        if not re.fullmatch(r'\d+(?:,\d+)*', ids): raise RuntimeError(f'invalid tokenized prompt: {label}')
        if len(ids.split(',')) + limit >= 512: raise RuntimeError(f'prompt too long: {label}')
        prompts.append((label, text, limit, ids))
    say('Text prompts use model chat template and greedy decoding; answers require human review.')
    engine = Engine(service, gpu, model, name, folder, 'warm')
    try:
        label, text, limit, ids = prompts[0]
        first, _, _ = engine.request(ids, 1)
        # Deliberately extend a previously evaluated prompt; report actual resume.
        extended = ids + ',' + str(first[0])
        warm, resume, warm_finish = engine.request(extended, 12)
        say(f'prefix warm: resume={resume} finish={warm_finish} ids={warm}')
        for label, text, limit, ids in ([] if prefix_only else prompts):
            say(f'\n[{label}] prompt: {text}')
            tokens, reused, finish = engine.request(ids, limit)
            answer = text_tool(service, cpu, model, 'decode', ','.join(map(str, tokens)))
            say(f'[{label}] {len(tokens)} tokens, finish={finish}, resume={reused}:\n{answer}')
    finally:
        engine.close()
    fresh = Engine(service, gpu, model, name, folder, 'fresh')
    try:
        cold, fresh_resume, cold_finish = fresh.request(extended, 12)
        say(f'prefix fresh: resume={fresh_resume} finish={cold_finish} ids={cold}')
    finally:
        fresh.close()
    if not resume:
        say('PREFIX INCONCLUSIVE: no prefix was reused, so restoration was not exercised.')
    elif warm != cold or warm_finish != cold_finish:
        raise RuntimeError('reused-prefix result differs from a fresh process')
    else:
        say('PREFIX PASS: reused-prefix tokens match a fresh process (logits not compared).')
    say('Completed; answer quality, accuracy and language need manual review.')


if __name__ == '__main__':
    try:
        if len(sys.argv) not in (7, 8) or (len(sys.argv) == 8 and sys.argv[7] != '--prefix-only'):
            raise ValueError('usage: check-granite-overnight.py SERVICE GPU_IMAGE CPU_IMAGE MODEL NAME LOGDIR [--prefix-only]')
        main(*sys.argv[1:7], prefix_only=len(sys.argv) == 8)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        sys.exit(f'overnight check failed: {e}')
