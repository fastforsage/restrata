#!/usr/bin/env python3
"""Add named diagnostic-only intermediate tensors to pinned llama.cpp graph."""
import pathlib
import sys

path = pathlib.Path(sys.argv[1]) / 'src/models/mamba-base.cpp'
s = path.read_text()
markers = [
    ('    ggml_tensor * zxBCdt = build_lora_mm(model.layers[il].ssm_in, cur, model.layers[il].ssm_in_s);',
     '    cb(zxBCdt, "mamba_proj", il);'),
    ('        xBC = ggml_silu(ctx0, xBC);', '        cb(xBC, "mamba_conv", il);'),
    ('        y = ggml_reshape_2d(ctx0, y, d_inner, n_seq_tokens * n_seqs);',
     '        cb(y, "mamba_norm", il);'),
]
for source, addition in markers:
    if s.count(source) != 1 or addition in s:
        raise SystemExit(f'unexpected reference source near {source}')
    s = s.replace(source, source + '\n' + addition)
path.write_text(s)
