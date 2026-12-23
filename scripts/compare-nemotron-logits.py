#!/usr/bin/env python3
"""Compare forced-token LOGIT records from two Nemotron diagnostic drivers.

Examples / thresholds are intentionally not presets for model acceptance.
The same model, token sequence, row list, precision and environment must be
verified independently. Coverage depends on the rows actually supplied; no model acceptance is implied.
"""
import argparse
import math
import sys
from pathlib import Path


def load(path):
    records = []
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        if not line.startswith('LOGIT '):
            continue
        fields=line.split()
        if len(fields)!=6:
            raise ValueError('malformed LOGIT record')
        p,pos,token,row=map(int,fields[1:5]); value=float(fields[5])
        if p not in (0,1) or pos<0 or not 0<=token<131072 or not 0<=row<131072 or not math.isfinite(value):
            raise ValueError('invalid LOGIT record')
        records.append(((p,pos,token,row),value))
    if not records:
        raise ValueError('no LOGIT records')
    return records


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('reference'); p.add_argument('candidate')
    p.add_argument('--atol',required=True,type=float); p.add_argument('--rtol',required=True,type=float)
    args=p.parse_args()
    if not all(math.isfinite(x) and x>=0 for x in (args.atol,args.rtol)):
        p.error('tolerances must be finite and nonnegative')
    try:
        left,right=load(args.reference),load(args.candidate)
        if len(left)!=len(right) or any(a[0]!=b[0] for a,b in zip(left,right)):
            raise ValueError('record order, count, tokens or logit rows differ')
        bad=[]; max_abs=0.0
        for (key,a),(_,b) in zip(left,right):
            diff=abs(a-b); max_abs=max(max_abs,diff)
            if diff>args.atol+args.rtol*abs(a): bad.append((key,a,b,diff))
        print(f'rows={len(left)} max_abs={max_abs:.9g} mismatches={len(bad)}')
        for key,a,b,diff in bad[:10]:
            print(f'mismatch pass={key[0]} pos={key[1]} token={key[2]} row={key[3]} ref={a:.9g} candidate={b:.9g} abs={diff:.9g}')
        print('Coverage depends on supplied rows; not generation or model acceptance.')
        return 1 if bad else 0
    except (OSError,ValueError) as exc:
        print(f'comparison error: {exc}',file=sys.stderr)
        return 2

if __name__=='__main__':
    raise SystemExit(main())
