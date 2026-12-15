#!/usr/bin/env python3
import copy
import importlib.util
import pathlib
import unittest
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location('granite_layout', pathlib.Path(__file__).resolve().parents[1]/'engine-reference/granite_layout.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def fixture():
    vals = {'block_count': 2, 'embedding_length': 8, 'attention.head_count': 2, 'attention.head_count_kv': [0,1],
            'expert_count': 4, 'expert_used_count': 2, 'feed_forward_length': 6,
            'expert_shared_feed_forward_length': 3, 'ssm.inner_size': 16, 'ssm.state_size': 3,
            'ssm.time_step_rank': 4, 'ssm.group_count': 1, 'ssm.conv_kernel': 4,
            'attention.layer_norm_rms_epsilon': 1e-5, 'vocab_size': 20}
    meta = {'general.architecture': 'granitehybrid', **{'granitehybrid.'+k:v for k,v in vals.items()}}
    ts = []
    def add(name, shape, kind='F32'): ts.append(SimpleNamespace(name=name, shape=shape, type_name=kind))
    add('token_embd.weight',[8,20], 'Q4_K'); add('output_norm.weight',[8])
    for i in range(2):
        p=f'blk.{i}.'
        for n in ['attn_norm.weight','ffn_norm.weight']: add(p+n,[8])
        for name,shape in [('ffn_gate_inp.weight',[8,4]),('ffn_gate_exps.weight',[8,6,4]),
                           ('ffn_up_exps.weight',[8,6,4]),('ffn_down_exps.weight',[6,8,4]),
                           ('ffn_gate_shexp.weight',[8,3]),('ffn_up_shexp.weight',[8,3]),('ffn_down_shexp.weight',[3,8])]: add(p+name,shape)
        if i==0:
            for name,shape in [('ssm_in.weight',[8,42]),('ssm_conv1d.weight',[4,22]),('ssm_dt.bias',[4]),
                               ('ssm_a',[1,4]),('ssm_d',[1,4]),('ssm_norm.weight',[16]),('ssm_out.weight',[16,8])]: add(p+name,shape)
        else:
            for name,shape in [('attn_q.weight',[8,8]),('attn_k.weight',[8,4]),('attn_v.weight',[8,4]),('attn_output.weight',[8,8])]: add(p+name,shape)
    return meta, ts

class TestLayout(unittest.TestCase):
    def test_mixed_layer_geometry_and_expert_fallback(self):
        meta, ts = fixture()
        r=m.inspect(meta,ts)
        self.assertEqual((r['mamba_blocks'],r['attention_blocks'],r['expert_ff']), (1,1,6))
        self.assertEqual(r['unexamined_tensors'],[])
        self.assertIn('NOT validated',r['warning'])
    def test_rejects_missing_kv_array_and_wrong_arch(self):
        meta,ts=fixture(); meta['granitehybrid.attention.head_count_kv']=None
        with self.assertRaises(m.LayoutError): m.inspect(meta,ts)
        meta,ts=fixture(); meta['general.architecture']='granitemoehybrid'
        with self.assertRaises(m.LayoutError): m.inspect(meta,ts)
    def test_rejects_wrong_shape_missing_or_duplicated_tensor(self):
        meta,ts=fixture(); ts[3].shape=[99]
        with self.assertRaises(m.LayoutError): m.inspect(meta,ts)
        meta,ts=fixture(); ts=[t for t in ts if t.name!='blk.0.ssm_in.weight']
        with self.assertRaises(m.LayoutError): m.inspect(meta,ts)
        meta,ts=fixture(); ts.append(copy.copy(ts[0]))
        with self.assertRaises(m.LayoutError): m.inspect(meta,ts)
    def test_unexamined_tensors_are_not_silently_ignored(self):
        meta,ts=fixture(); ts.append(SimpleNamespace(name='blk.0.unknown.weight',shape=[1],type_name='F32'))
        self.assertEqual(m.inspect(meta,ts)['unexamined_tensors'],['blk.0.unknown.weight'])
    def test_rejects_invalid_geometry(self):
        meta,ts=fixture(); meta['granitehybrid.ssm.group_count']=3
        with self.assertRaises(m.LayoutError): m.inspect(meta,ts)

if __name__ == '__main__': unittest.main()
