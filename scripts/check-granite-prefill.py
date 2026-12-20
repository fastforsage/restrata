#!/usr/bin/env python3
"""Short GPU comparison of experimental Granite prompt batches and single-token prefill.

Run only when the production GPU workload is stopped. Uses an existing container's
read-only model volumes and the supplied image. This is not full numerical parity.
"""
import importlib.util
import sys
import time
from pathlib import Path

spec = importlib.util.spec_from_file_location('overnight', Path(__file__).with_name('check-granite-overnight.py'))
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


def run(service, image, model, name, folder, engine_class=base.Engine):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    cycle = (1, 2, 345, 286, 1763, 662, 15818, 1454)
    prompts = [','.join(str(cycle[(i + case) % len(cycle)]) for i in range(n))
               for case, n in enumerate((31, 32, 33, 128))]
    results = {}
    for batch in (1, 32):
        engine = engine_class(service, image, model, name, folder, f'prefill-{batch}',
                              max_context=256, request_timeout=600, prompt_batch=batch)
        try:
            rows = []
            for ids in prompts:
                start = time.monotonic()
                tokens, resumed, finish = engine.request(ids, 8)
                elapsed = time.monotonic() - start
                print(f'batch={batch} prompt={len(ids.split(","))} resumed={resumed} '
                      f'seconds={elapsed:.2f} tokens={tokens} finish={finish}', flush=True)
                rows.append((tokens, finish))
            # Exercise divergent input and returning to a previously processed prompt.
            tokens, resumed, finish = engine.request(prompts[-1], 8)
            print(f'batch={batch} repeated_resume={resumed} tokens={tokens} finish={finish}', flush=True)
            rows.append((tokens, finish))
        finally:
            engine.close()
        results[batch] = rows
    if results[1] != results[32]:
        raise RuntimeError('single-token and batched outputs differ; inspect protocol logs')
    print('PASS: generated tokens and finish reasons match for these cases; '
          'not a full logits, long-context, or API comparison.', flush=True)


if __name__ == '__main__':
    try:
        if len(sys.argv) != 6:
            raise ValueError('usage: check-granite-prefill.py SERVICE IMAGE MODEL CONTAINER_NAME LOGDIR')
        run(*sys.argv[1:])
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(f'prefill check failed: {exc}')
