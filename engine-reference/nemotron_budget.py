#!/usr/bin/env python3
"""Logical payload budget of the *disabled* Lightning draft, not a VRAM fit test.

Assumes the one observed geometry and native Q8_0/Q4_0/F32 storage, a single
sequence, fp16 KV, CPU-routed MoE, and no tensor repacking. Excludes allocator
alignment, GPU scratch, runtime, driver, caches, mapped-page residency,
communication and real performance. The model is not loaded or validated.
"""
import argparse
import json


def cache_payload(expert_slots, shared_slots):
    """Raw payload only, matching the isolated fixed-geometry cache prototype."""
    if type(expert_slots) is not int or not 6 <= expert_slots <= 512:
        raise ValueError('expert cache slots must be an integer in [6, 512]')
    if type(shared_slots) is not int or not 1 <= shared_slots <= 23:
        raise ValueError('shared cache slots must be an integer in [1, 23]')
    return expert_slots*5612544 + shared_slots*21202944


def budget(context):
    if type(context) is not int or not 1 <= context <= 262144:
        raise ValueError('context must be an integer in [1, 262144]')
    def q8(rows,cols):
        assert cols%32==0
        return rows*(cols//32)*34
    def q4(rows,cols):
        assert cols%32==0
        return rows*(cols//32)*18
    output=q8(131072,2688)+2688*4
    norms=52*2688*4
    mamba=23*(q8(10304,2688)+q8(2688,4096)+
               4*(2*64+6144+4*6144+64+4096))
    attention=6*(q8(4096,2688)+2*q8(256,2688)+q8(2688,4096))
    recurrent=23*4*(6144*3+4096*128)
    kv=context*6*2*256*2
    # CPU diagnostic: each selected expert's Q4 rows, shared expert's Q8
    # rows, router's F32 rows and bias once per token and layer.
    routed=23*6*(q4(1856,2688)+q4(2688,1856))
    shared=23*(q8(3712,2688)+q8(2688,3712))
    router=23*(2688*128*4+128*4)
    return {'context':context,'gpu_raw_weights_bytes':output+norms+mamba+attention,
            'gpu_recurrent_bytes':recurrent,'gpu_fp16_kv_bytes':kv,
            'gpu_partial_subtotal_bytes':output+norms+mamba+attention+recurrent+kv,
            'cpu_moe_logical_weight_bytes_per_token':routed+shared+router,
            'cpu_moe_logical_breakdown_bytes':{'routed':routed,'shared':shared,'router':router},
            'prototype_moe_stage_bytes_per_layer':(routed+shared)//23,
            'prototype_moe_copy_bytes_per_token_no_reuse':routed+shared,
            'warning':'Analytical raw payloads only: not actual allocations, disk IO, measured speed or a fit guarantee.'}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--context',required=True,type=int)
    p.add_argument('--expert-cache-slots',type=int)
    p.add_argument('--shared-cache-slots',type=int)
    args=p.parse_args()
    try:
        out=budget(args.context)
        if (args.expert_cache_slots is None)!=(args.shared_cache_slots is None):
            raise ValueError('expert and shared cache slots must be supplied together')
        if args.expert_cache_slots is not None:
            out['prototype_cache_payload_bytes']=cache_payload(args.expert_cache_slots,args.shared_cache_slots)
            out['gpu_partial_plus_prototype_cache_bytes']=out['gpu_partial_subtotal_bytes']+out['prototype_cache_payload_bytes']
        print(json.dumps(out,indent=2))
    except ValueError as e: p.error(str(e))

if __name__=='__main__': main()
