#!/usr/bin/env python3
"""Check that the Granite prototype stays opt-in and its upstream patch applies.

This is not a numerical model test.  GPU and full-logit parity remain required.
"""
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
upstream = Path(sys.argv[1]).resolve()
for patch in ('gfx906-restrata.patch', 'poly-tuning.patch', 'poly-rocblas-gemm.patch',
              'poly-hipfix.patch', 'poly-granite.patch'):
    subprocess.run(['git','apply','--check',str(root/patch)], cwd=upstream, check=True)
    subprocess.run(['git','apply',str(root/patch)], cwd=upstream, check=True)
engine = (upstream/'engine/src/poly/engine.cpp').read_text()
assert 'RESTRATA_EXPERIMENTAL_GRANITE' in engine
assert 'o.graphs = false; o.window = 1; o.draft = false; o.prompt_batch = std::min(o.prompt_batch, 32);' in engine
assert 'for(int i=0;i<n;i++)' in (root/'poly-granite/granite.cpp').read_text()
assert 'architecture->s == "granitehybrid"' in engine
assert 'granite_ff_fallback ? "feed_forward_length" : "expert_feed_forward_length"' in engine
src = (root/'poly-granite/granite.cpp').read_text()
for required in ('granite_mamba_step(', 'attention_scale_', 'residual_scale_',
                 'embed_scale_', 'logits_divisor_', 'route_rows_card(n,0,1.f',
                 'only the inspected Granite 4.0 H Small geometry is supported',
                 'unexpected attention layer pattern'):
    assert required in src, required
print('Granite prototype patch applies and remains explicitly opt-in (not numerical validation)')
