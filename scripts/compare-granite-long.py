#!/usr/bin/env python3
"""Compare next-token top-10 on the same CPU-greedy forced prefix, not a quality verdict."""
import math
import re
import sys


def lines(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read().splitlines()


def sequence(log):
    rows = [line for line in log if line.startswith('greedy ')]
    if len(rows) != 1 or not re.fullmatch(r'greedy(?: [0-9]+){1,16}', rows[0]):
        raise ValueError('missing or invalid CPU greedy sequence')
    return [int(x) for x in rows[0].split()[1:]]


def distribution(text):
    pairs = text.split()
    if len(pairs) != 10:
        raise ValueError('expected exactly 10 probabilities')
    result = []
    for pair in pairs:
        token, probability = pair.split(':')
        token, probability = int(token), float(probability)
        if token < 0 or not math.isfinite(probability) or not 0 <= probability <= 1:
            raise ValueError('invalid token or probability')
        result.append((token, probability))
    if len({t for t, _ in result}) != 10:
        raise ValueError('duplicate token')
    return result


def compare(cpu, gpu):
    seq = sequence(cpu)
    cp = [distribution(line.split(' top ', 1)[1]) for line in cpu if re.match(r'^after \d+ top ', line)]
    gp = [distribution(line[4:]) for line in gpu if line.startswith('top ')]
    if len(cp) != len(seq) + 1 or len(gp) != len(seq):
        raise ValueError(f'wrong number of distributions: cpu={len(cp)} gpu={len(gp)} tokens={len(seq)}')
    expected_inputs = [1, 2] + seq[:-1]
    actual_inputs = [int(line.split()[1]) for line in cpu if re.match(r'^after \d+ top ', line)]
    if actual_inputs != expected_inputs or [d[0][0] for d in cp[1:]] != seq:
        raise ValueError('CPU sequence does not match its distributions')
    outputs = [line for line in gpu if re.fullmatch(r'\d+(?:,\d+)*', line)]
    if len(outputs) != 1 or [int(x) for x in outputs[0].split(',')] != seq:
        raise ValueError('GPU did not follow the complete CPU sequence')
    same = 0
    print('step  CPU top:prob     GPU top:prob     |delta prob|  top10 overlap')
    for i, (a, b) in enumerate(zip(cp[1:], gp), 1):
        same += a[0][0] == b[0][0]
        overlap = len({t for t, _ in a} & {t for t, _ in b})
        print(f'{i:>4}  {a[0][0]}:{a[0][1]:.6f}  {b[0][0]}:{b[0][1]:.6f}  '
              f'{abs(a[0][1] - b[0][1]):.6f}  {overlap}/10')
    print(f'top-1 matches: {same}/{len(seq)}; same forced history, not independent generation')
    print('Diagnostic only: no acceptance threshold or quality/lifecycle verdict.')


if __name__ == '__main__':
    try:
        if len(sys.argv) == 3 and sys.argv[1] == '--sequence':
            print(','.join(map(str, sequence(lines(sys.argv[2])))))
        elif len(sys.argv) == 3:
            compare(lines(sys.argv[1]), lines(sys.argv[2]))
        else:
            raise ValueError('usage: compare-granite-long.py [--sequence] CPU.log [GPU.log]')
    except (OSError, ValueError, IndexError) as e:
        sys.exit(f'long comparison failed: {e}')
