#!/usr/bin/env python3
"""Synthetic reconstruction of the reported GGUF header; no model weights."""
import copy
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

spec = importlib.util.spec_from_file_location('nemotron_layout', Path(__file__).resolve().parents[1] / 'engine-reference/nemotron_layout.py')
layout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layout)


def fixture():
    a = {5, 12, 19, 26, 33, 42}
    m = {1, 3, 6, 8, 10, 13, 15, 17, 20, 22, 24, 27, 29, 31, 34, 36, 38, 40, 43, 45, 47, 49, 51}
    vals = {'block_count':52, 'embedding_length':2688, 'context_length':262144,
            'attention.head_count':32, 'attention.key_length':128, 'attention.value_length':128,
            'attention.head_count_kv':[2 if i in a else 0 for i in range(52)],
            'feed_forward_length':[1856 if i in m else 0 for i in range(52)],
            'expert_count':128, 'expert_used_count':6, 'expert_group_count':1,
            'expert_group_used_count':1, 'expert_shared_count':1, 'expert_feed_forward_length':1856,
            'expert_shared_feed_forward_length':3712, 'expert_weights_norm':True, 'expert_weights_scale':2.5,
            'attention.layer_norm_rms_epsilon':9.999999747378752e-6,
            'attention.layer_norm_epsilon':9.999999747378752e-6,
            'ssm.conv_kernel':4, 'ssm.group_count':8, 'ssm.inner_size':4096,
            'ssm.state_size':128, 'ssm.time_step_rank':64, 'vocab_size':131072,
            'rope.dimension_count':84, 'rope.freq_base':10000.0, 'rope.scaling.finetuned':False}
    meta = {'nemotron_h_moe.'+k:v for k,v in vals.items()}
    meta.update({'general.architecture':'nemotron_h_moe', 'tokenizer.ggml.model':'gpt2',
                 'tokenizer.ggml.pre':'pixtral', 'tokenizer.ggml.bos_token_id':1,
                 'tokenizer.ggml.eos_token_id':11, 'tokenizer.ggml.add_bos_token':False,
                 'tokenizer.ggml.add_eos_token':False, 'tokenizer.chat_template':'synthetic template'})
    tensors = []
    def add(name, shape, kind): tensors.append(SimpleNamespace(name=name, shape=shape, type_name=kind))
    add('token_embd.weight', [2688,131072], 'Q8_0')
    add('output.weight', [2688,131072], 'Q8_0')
    add('output_norm.weight', [2688], 'F32')
    for i in range(52):
        p = f'blk.{i}.'
        add(p+'attn_norm.weight', [2688], 'F32')
        if i in a:
            entries = [('attn_q.weight',[2688,4096],'Q8_0'),('attn_k.weight',[2688,256],'Q8_0'),
                       ('attn_v.weight',[2688,256],'Q8_0'),('attn_output.weight',[4096,2688],'Q8_0')]
        elif i in m:
            entries = [('exp_probs_b.bias',[128],'F32'),('ffn_gate_inp.weight',[2688,128],'F32'),
                       ('ffn_up_exps.weight',[2688,1856,128],'Q4_0'),('ffn_down_exps.weight',[1856,2688,128],'Q4_0'),
                       ('ffn_up_shexp.weight',[2688,3712],'Q8_0'),('ffn_down_shexp.weight',[3712,2688],'Q8_0')]
        else:
            entries = [('ssm_a',[1,64],'F32'),('ssm_d',[1,64],'F32'),('ssm_conv1d.bias',[6144],'F32'),
                       ('ssm_conv1d.weight',[4,6144],'F32'),('ssm_dt.bias',[64],'F32'),
                       ('ssm_in.weight',[2688,10304],'Q8_0'),('ssm_norm.weight',[512,8],'F32'),
                       ('ssm_out.weight',[4096,2688],'Q8_0')]
        for n, shape, kind in entries: add(p+n, shape, kind)
    return meta, tensors


class LayoutTests(unittest.TestCase):
    def setUp(self): self.meta, self.tensors = fixture()
    def test_reported_layout(self):
        report = layout.inspect(self.meta, self.tensors)
        self.assertEqual((report['mamba_blocks'], report['moe_blocks'], report['attention_blocks']), (23,23,6))
        self.assertEqual(len(self.tensors), 401)
    def test_wrong_geometry_and_tokenizer(self):
        for key, value in [('nemotron_h_moe.attention.key_length', 84), ('nemotron_h_moe.expert_weights_scale', 1.0),
                           ('tokenizer.ggml.pre', 'default'), ('tokenizer.ggml.eos_token_id', 1)]:
            with self.subTest(key=key):
                meta = copy.deepcopy(self.meta); meta[key] = value
                with self.assertRaises(layout.LayoutError): layout.inspect(meta, self.tensors)
    def test_layer_map_wrong(self):
        self.meta['nemotron_h_moe.feed_forward_length'][0] = 1856
        with self.assertRaises(layout.LayoutError): layout.inspect(self.meta, self.tensors)
    def test_missing_duplicate_extra(self):
        for ts in (self.tensors[:-1], self.tensors+[self.tensors[0]],
                   self.tensors+[SimpleNamespace(name='blk.52.mtp',shape=[1],type_name='F32')]):
            with self.assertRaises(layout.LayoutError): layout.inspect(self.meta, ts)
    def test_storage_ranges_and_alignment(self):
        t = lambda name, shape, kind, offset: SimpleNamespace(name=name, shape=shape, type_name=kind, offset=offset)
        valid = [t('q4', [32,2], 'Q4_0', 0), t('q8', [32], 'Q8_0', 64), t('f32', [2], 'F32', 128)]
        result = layout.inspect_storage(512, 64, 32, valid)
        self.assertEqual(result['tensor_bytes'], 36 + 34 + 8)
        for altered in ([t('x',[32,2],'Q4_0',0),t('y',[32],'Q8_0',32)],
                        [t('x',[33],'Q4_0',0)], [t('x',[32],'Q8_0',1)],
                        [t('x',[32],'Q8_0',448)], [t('x',[32],'Q6_K',0)],
                        [t('x',[0],'F32',0)]):
            with self.assertRaises(layout.LayoutError): layout.inspect_storage(512, 64, 32, altered)
        for file_size, data_start, alignment in [(10, 32, 32), (100, 17, 32), (100, 0, 0)]:
            with self.assertRaises(layout.LayoutError): layout.inspect_storage(file_size, data_start, alignment, valid)

    def test_wrong_type_shape(self):
        for field, val in [('type_name', 'Q4_K'), ('shape', [64])]:
            ts = copy.deepcopy(self.tensors)
            next(t for t in ts if t.name == 'blk.1.ffn_up_exps.weight').__setattr__(field, val)
            with self.assertRaises(layout.LayoutError): layout.inspect(self.meta, ts)


if __name__ == '__main__': unittest.main()
