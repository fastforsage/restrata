#!/usr/bin/env python3
import pathlib
import subprocess
import tempfile
root = pathlib.Path(__file__).resolve().parent.parent
patch = root / 'dev/patch-granite-reference.py'
with tempfile.TemporaryDirectory() as d:
    source = pathlib.Path(d) / 'src/models/mamba-base.cpp'
    source.parent.mkdir(parents=True)
    source.write_text('''    ggml_tensor * zxBCdt = build_lora_mm(model.layers[il].ssm_in, cur, model.layers[il].ssm_in_s);
        xBC = ggml_silu(ctx0, xBC);
        y = ggml_reshape_2d(ctx0, y, d_inner, n_seq_tokens * n_seqs);
''')
    subprocess.run(['python3', str(patch), d], check=True)
    text = source.read_text()
    assert all(f'"{n}"' in text for n in ('mamba_proj', 'mamba_conv', 'mamba_norm'))
    p = subprocess.run(['python3', str(patch), d], capture_output=True)
    assert p.returncode != 0
print('Granite reference instrumentation tests passed')
