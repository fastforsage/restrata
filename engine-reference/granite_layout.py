#!/usr/bin/env python3
"""Inspect Granite Hybrid GGUF layout. Header-only; NOT an inference backend.

The reader is taken from the pinned PolyStrata runtime, not a separate GGUF
implementation. This validates a conservative subset of tensor shapes, not
numerical correctness or kernel support; passing it never enables model loading.
"""
import argparse
import collections
import json
import math
import pathlib
import sys

ARCH = 'granitehybrid'
# These are GGUF type names, NOT a promise that an eventual backend supports them.
FLOAT_TYPES = {'F32'}
MATRIX_TYPES = {'F32', 'F16', 'BF16', 'Q4_0', 'Q4_K', 'Q5_K', 'Q6_K', 'Q8_0'}


class LayoutError(ValueError):
    pass


def inspect(metadata, tensors):
    if metadata.get('general.architecture') != ARCH:
        raise LayoutError('expected general.architecture=granitehybrid')
    prefix = ARCH + '.'

    def value(name, default=None):
        return metadata.get(prefix + name, default)

    def positive(name, default=None):
        v = value(name, default)
        if type(v) is not int or v <= 0:
            raise LayoutError(f'{name}: expected positive integer, got {v!r}')
        return v

    n = positive('block_count')
    emb = positive('embedding_length')
    heads = positive('attention.head_count')
    experts = positive('expert_count')
    used = positive('expert_used_count')
    expert_ff = positive('expert_feed_forward_length', value('feed_forward_length'))
    shared_ff = positive('expert_shared_feed_forward_length')
    inner = positive('ssm.inner_size')
    state = positive('ssm.state_size')
    ssm_heads = positive('ssm.time_step_rank')
    groups = positive('ssm.group_count')
    width = positive('ssm.conv_kernel')
    if n > 1024 or heads > 4096 or experts > 4096 or emb > 131072:
        raise LayoutError('unreasonably large model geometry')
    if used > experts or emb % heads or inner % ssm_heads or ssm_heads % groups or inner % groups:
        raise LayoutError('inconsistent expert, attention or Mamba head/group geometry')
    eps = value('attention.layer_norm_rms_epsilon')
    if not isinstance(eps, (float, int)) or isinstance(eps, bool) or not math.isfinite(eps) or eps <= 0:
        raise LayoutError('invalid RMS epsilon')
    kv = value('attention.head_count_kv')
    if type(kv) is int:
        kv = [kv] * n
    if not isinstance(kv, list) or len(kv) != n:
        raise LayoutError('attention.head_count_kv must have one value per block')
    if any(type(k) is not int or k < 0 or (k and heads % k) for k in kv):
        raise LayoutError('bad attention.head_count_kv value')
    by_name = {}
    for t in tensors:
        if t.name in by_name:
            raise LayoutError(f'duplicate tensor {t.name}')
        by_name[t.name] = t
    used_names = set()

    def tensor(name, shape, kinds, optional=False, alternatives=()):
        t = by_name.get(name)
        if t is None:
            if optional:
                return False
            raise LayoutError(f'missing tensor {name}')
        used_names.add(name)
        if list(t.shape) not in (list(shape), *[list(a) for a in alternatives]):
            raise LayoutError(f'{name}: shape {list(t.shape)}, expected {list(shape)}')
        if t.type_name not in kinds:
            raise LayoutError(f'{name}: unexpected type {t.type_name}')
        return True

    vocab = positive('vocab_size', len(metadata.get('tokenizer.ggml.tokens', [])))
    tensor('token_embd.weight', [emb, vocab], MATRIX_TYPES)
    tensor('output_norm.weight', [emb], FLOAT_TYPES)
    tensor('output.weight', [emb, vocab], MATRIX_TYPES, optional=True)
    head_dim = emb // heads
    mamba_count = attention_count = 0
    for i, k in enumerate(kv):
        p = f'blk.{i}.'
        for norm in ('attn_norm.weight', 'ffn_norm.weight'):
            tensor(p + norm, [emb], FLOAT_TYPES)
        tensor(p + 'ffn_gate_inp.weight', [emb, experts], MATRIX_TYPES)
        for name, shape in [('ffn_gate_exps.weight', [emb, expert_ff, experts]),
                            ('ffn_up_exps.weight', [emb, expert_ff, experts]),
                            ('ffn_down_exps.weight', [expert_ff, emb, experts]),
                            ('ffn_gate_shexp.weight', [emb, shared_ff]),
                            ('ffn_up_shexp.weight', [emb, shared_ff]),
                            ('ffn_down_shexp.weight', [shared_ff, emb])]:
            tensor(p + name, shape, MATRIX_TYPES)
        if not k:
            mamba_count += 1
            channels = inner + 2 * groups * state
            tensor(p+'ssm_in.weight', [emb, inner+channels+ssm_heads], MATRIX_TYPES)
            tensor(p+'ssm_conv1d.weight', [width, channels], FLOAT_TYPES)
            tensor(p+'ssm_conv1d.bias', [channels], FLOAT_TYPES, optional=True)
            tensor(p+'ssm_dt.bias', [ssm_heads], FLOAT_TYPES)
            for name in ('ssm_a', 'ssm_d'):
                tensor(p+name, [1, ssm_heads], FLOAT_TYPES, alternatives=([ssm_heads],))
            tensor(p+'ssm_norm.weight', [inner], FLOAT_TYPES, alternatives=([inner//groups, groups],))
            tensor(p+'ssm_out.weight', [inner, emb], MATRIX_TYPES)
        else:
            attention_count += 1
            for name, shape in [('attn_q.weight', [emb, heads*head_dim]),
                                ('attn_k.weight', [emb, k*head_dim]),
                                ('attn_v.weight', [emb, k*head_dim]),
                                ('attn_output.weight', [heads*head_dim, emb])]:
                tensor(p+name, shape, MATRIX_TYPES)
            for name, size in [('attn_q.bias', heads*head_dim), ('attn_k.bias', k*head_dim),
                               ('attn_v.bias', k*head_dim), ('attn_output.bias', emb)]:
                tensor(p+name, [size], FLOAT_TYPES, optional=True)
    unexamined = sorted(set(by_name)-used_names)
    return {'architecture': ARCH, 'blocks': n, 'mamba_blocks': mamba_count,
            'attention_blocks': attention_count, 'kv_heads_by_layer': kv,
            'embedding': emb, 'attention_heads': heads, 'experts': experts,
            'active_experts': used, 'expert_ff': expert_ff, 'shared_ff': shared_ff,
            'ssm': {'inner': inner, 'state': state, 'heads': ssm_heads, 'groups': groups, 'conv_width': width},
            'tensor_types': dict(sorted(collections.Counter(t.type_name for t in tensors).items())),
            'unexamined_tensors': unexamined,
            'warning': 'Header layout check only: execution, supported quants and tensor contents are NOT validated.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('gguf', type=pathlib.Path)
    parser.add_argument('--reader-dir', type=pathlib.Path, default=pathlib.Path('/workspace/terminal/tools'))
    args = parser.parse_args()
    sys.path.insert(0, str(args.reader_dir))
    try:
        from gguf_reader import GGUFFile
        gg = GGUFFile(args.gguf)
        print(json.dumps(inspect(gg.metadata, gg.tensors), ensure_ascii=False, indent=2))
    except (ImportError, OSError, ValueError) as e:
        print(f'Granite layout: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
