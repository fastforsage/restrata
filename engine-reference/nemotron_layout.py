#!/usr/bin/env python3
"""Validate the reported ggml-org Nemotron Lightning Q4_0 header, not inference.

This deliberately supports only the observed 52-block artifact layout. It checks
header metadata and tensor descriptors, not tensor bytes, hashes, math or GPU.
"""
import argparse
import collections
import json
import math
import pathlib
import sys

ARCH = 'nemotron_h_moe'
ATTENTION = (5, 12, 19, 26, 33, 42)
MOE = (1, 3, 6, 8, 10, 13, 15, 17, 20, 22, 24, 27, 29, 31, 34, 36, 38, 40, 43, 45, 47, 49, 51)
MAMBA = tuple(i for i in range(52) if i not in ATTENTION and i not in MOE)


class LayoutError(ValueError):
    pass


def inspect(meta, tensors):
    def expect(key, expected):
        val = meta.get(key)
        if type(val) is not type(expected) or val != expected:
            raise LayoutError(f'{key}: expected {expected!r}, got {val!r}')

    expect('general.architecture', ARCH)
    prefix = ARCH + '.'
    for key, val in {
        'block_count': 52, 'embedding_length': 2688, 'context_length': 262144,
        'attention.head_count': 32, 'attention.key_length': 128, 'attention.value_length': 128,
        'expert_count': 128, 'expert_used_count': 6, 'expert_group_count': 1,
        'expert_group_used_count': 1, 'expert_shared_count': 1,
        'expert_feed_forward_length': 1856, 'expert_shared_feed_forward_length': 3712,
        'expert_weights_norm': True, 'ssm.conv_kernel': 4, 'ssm.group_count': 8,
        'ssm.inner_size': 4096, 'ssm.state_size': 128, 'ssm.time_step_rank': 64,
        'vocab_size': 131072, 'rope.dimension_count': 84,
    }.items():
        expect(prefix + key, val)
    expect(prefix + 'attention.head_count_kv', [2 if i in ATTENTION else 0 for i in range(52)])
    expect(prefix + 'feed_forward_length', [1856 if i in MOE else 0 for i in range(52)])
    for key, val in [('expert_weights_scale', 2.5), ('attention.layer_norm_rms_epsilon', 1e-5),
                     ('attention.layer_norm_epsilon', 1e-5), ('rope.freq_base', 10000.0)]:
        actual = meta.get(prefix + key)
        if isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isclose(actual, val, rel_tol=1e-6):
            raise LayoutError(f'{prefix + key}: expected {val}, got {actual!r}')
    expect(prefix + 'rope.scaling.finetuned', False)
    for key, val in [('tokenizer.ggml.model', 'gpt2'), ('tokenizer.ggml.pre', 'pixtral'),
                     ('tokenizer.ggml.bos_token_id', 1), ('tokenizer.ggml.eos_token_id', 11),
                     ('tokenizer.ggml.add_bos_token', False), ('tokenizer.ggml.add_eos_token', False)]:
        expect(key, val)
    if not isinstance(meta.get('tokenizer.chat_template'), str) or not meta['tokenizer.chat_template']:
        raise LayoutError('missing tokenizer.chat_template')

    by_name = {}
    for t in tensors:
        if t.name in by_name:
            raise LayoutError(f'duplicate tensor {t.name}')
        by_name[t.name] = t
    used = set()
    def tensor(name, shape, kind):
        t = by_name.get(name)
        if t is None:
            raise LayoutError(f'missing tensor {name}')
        if list(t.shape) != shape or t.type_name != kind:
            raise LayoutError(f'{name}: expected {shape} {kind}, got {list(t.shape)} {t.type_name}')
        used.add(name)

    for name, shape, kind in [('token_embd.weight', [2688, 131072], 'Q8_0'),
                              ('output.weight', [2688, 131072], 'Q8_0'),
                              ('output_norm.weight', [2688], 'F32')]:
        tensor(name, shape, kind)
    for i in range(52):
        p = f'blk.{i}.'
        tensor(p + 'attn_norm.weight', [2688], 'F32')
        if i in MAMBA:
            entries = [('ssm_a', [1, 64], 'F32'), ('ssm_d', [1, 64], 'F32'),
                       ('ssm_conv1d.bias', [6144], 'F32'), ('ssm_conv1d.weight', [4, 6144], 'F32'),
                       ('ssm_dt.bias', [64], 'F32'), ('ssm_in.weight', [2688, 10304], 'Q8_0'),
                       ('ssm_norm.weight', [512, 8], 'F32'), ('ssm_out.weight', [4096, 2688], 'Q8_0')]
        elif i in ATTENTION:
            entries = [('attn_q.weight', [2688, 4096], 'Q8_0'), ('attn_k.weight', [2688, 256], 'Q8_0'),
                       ('attn_v.weight', [2688, 256], 'Q8_0'), ('attn_output.weight', [4096, 2688], 'Q8_0')]
        else:
            entries = [('exp_probs_b.bias', [128], 'F32'), ('ffn_gate_inp.weight', [2688, 128], 'F32'),
                       ('ffn_up_exps.weight', [2688, 1856, 128], 'Q4_0'),
                       ('ffn_down_exps.weight', [1856, 2688, 128], 'Q4_0'),
                       ('ffn_up_shexp.weight', [2688, 3712], 'Q8_0'),
                       ('ffn_down_shexp.weight', [3712, 2688], 'Q8_0')]
        for name, shape, kind in entries:
            tensor(p + name, shape, kind)
    extra = sorted(set(by_name) - used)
    if extra:
        raise LayoutError(f'unsupported extra tensors: {extra[:8]}')
    return {'architecture': ARCH, 'blocks': 52, 'mamba_blocks': len(MAMBA),
            'moe_blocks': len(MOE), 'attention_blocks': len(ATTENTION),
            'attention_indices': list(ATTENTION),
            'tensor_types': dict(sorted(collections.Counter(t.type_name for t in tensors).items())),
            'warning': 'Header descriptors only: tensor bytes, SHA-256, inference and MI50 are not validated.'}


def inspect_storage(file_size, data_start, alignment, tensors):
    """Validate descriptor extents only; not contents, checksums or execution.

    GGUF offsets are relative to the aligned data section. This strict check is
    a prototype for the one observed unsplit Q4_0 artifact, not a generic GGUF
    validator. It intentionally rejects aliases and unknown tensor encodings.
    """
    if (type(file_size) is not int or type(data_start) is not int or
            type(alignment) is not int or alignment <= 0 or alignment % 8 or
            data_start < 0 or data_start > file_size or data_start % alignment):
        raise LayoutError('invalid GGUF data section or alignment')
    block = {'F32': (1, 4), 'Q4_0': (32, 18), 'Q8_0': (32, 34)}
    spans = []
    for t in tensors:
        if t.type_name not in block:
            raise LayoutError(f'{t.name}: unknown tensor type {t.type_name}')
        if not t.shape or any(type(n) is not int or n <= 0 for n in t.shape):
            raise LayoutError(f'{t.name}: invalid tensor shape')
        count, size = block[t.type_name]
        if t.shape[0] % count:
            raise LayoutError(f'{t.name}: quantized row is not block aligned')
        if type(t.offset) is not int or t.offset < 0 or t.offset % alignment:
            raise LayoutError(f'{t.name}: invalid or unaligned tensor offset')
        length = size * (t.shape[0] // count) * math.prod(t.shape[1:])
        start = data_start + t.offset
        end = start + length
        if end > file_size:
            raise LayoutError(f'{t.name}: tensor extends beyond file')
        spans.append((start, end, t.name))
    spans.sort()
    for prev, current in zip(spans, spans[1:]):
        if prev[1] > current[0]:
            raise LayoutError(f'overlapping tensors: {prev[2]} and {current[2]}')
    return {'checked_tensors': len(spans), 'data_start': data_start,
            'tensor_bytes': sum(end - start for start, end, _ in spans),
            'warning': 'Descriptor extents only: payload, hash and numerical correctness are not verified.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('gguf', type=pathlib.Path)
    parser.add_argument('--reader-dir', type=pathlib.Path, default=pathlib.Path('/workspace/terminal/tools'))
    args = parser.parse_args()
    sys.path.insert(0, str(args.reader_dir))
    try:
        from gguf_reader import GGUFFile
        gg = GGUFFile(args.gguf)
        report = inspect(gg.metadata, gg.tensors)
        report["storage"] = inspect_storage(args.gguf.stat().st_size, gg.data_start, gg.alignment, gg.tensors)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except (ImportError, OSError, ValueError) as exc:
        print(f'Nemotron layout: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
