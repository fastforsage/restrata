#!/usr/bin/env python3
"""Check three sequential serve responses, A/B/A, from a single engine process."""
import sys


def check(lines):
    requests = []
    tokens = []
    resumes = []
    resume = None
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        if parts[0] == 'ERR':
            raise ValueError(line.strip())
        if parts[0] == 'RESUME':
            if len(parts) != 2 or resume is not None:
                raise ValueError('malformed or duplicate RESUME')
            resume = int(parts[1])
        elif parts[0] == 'T':
            if len(parts) != 2 or int(parts[1]) < 0:
                raise ValueError('malformed token')
            tokens.append(int(parts[1]))
        elif parts[0] == 'DONE':
            if len(parts) < 6 or resume is None or int(parts[1]) != len(tokens):
                raise ValueError('incomplete response or token count mismatch')
            if parts[5] not in ('length', 'stop') or not 1 <= len(tokens) <= 8:
                raise ValueError('unexpected finish or token count')
            requests.append((tokens, parts[5]))
            resumes.append(resume)
            tokens = []
            resume = None
    if len(requests) != 3 or tokens or resume is not None:
        raise ValueError('expected exactly three complete responses')
    for name, (values, finish), reused in zip(('A1', 'B', 'A2'), requests, resumes):
        print(f'{name}: {",".join(map(str, values))} finish={finish} resume={reused}')
    if requests[0] != requests[2]:
        raise ValueError('A responses differ after B')
    print('A1 == A2: tokens and finish match. Diagnostic only: logits and other lifecycle paths not checked.')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2:
            raise ValueError('usage: check-granite-lifecycle.py serve.log')
        with open(sys.argv[1], encoding='utf-8', errors='replace') as f:
            check(f)
    except (OSError, ValueError) as e:
        sys.exit(f'lifecycle check failed: {e}')
