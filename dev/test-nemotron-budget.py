#!/usr/bin/env python3
import importlib.util
from pathlib import Path
import subprocess
import sys
p=Path(__file__).resolve().parents[1]/'engine-reference/nemotron_budget.py'
s=importlib.util.spec_from_file_location('budget',p); m=importlib.util.module_from_spec(s); s.loader.exec_module(m)
a=m.budget(1); b=m.budget(4096)
assert b['gpu_fp16_kv_bytes']-a['gpu_fp16_kv_bytes']==4095*6*2*256*2
assert a['gpu_recurrent_bytes']==23*4*(6144*3+4096*128)
assert sum(a['cpu_moe_logical_breakdown_bytes'].values())==a['cpu_moe_logical_weight_bytes_per_token']
assert a['prototype_moe_stage_bytes_per_layer']==54878208
assert m.cache_payload(6,1)==54878208
assert m.cache_payload(138,1)==795734016
assert m.cache_payload(512,23)==512*5612544+23*21202944
for expert,shared in ((5,1),(513,1),(6,0),(6,24),(True,1),(6,False)):
    try: m.cache_payload(expert,shared)
    except ValueError: pass
    else: raise AssertionError((expert,shared))
assert a['prototype_moe_copy_bytes_per_token_no_reuse']==23*54878208
assert a['prototype_moe_copy_bytes_per_token_no_reuse']==a['cpu_moe_logical_breakdown_bytes']['routed']+a['cpu_moe_logical_breakdown_bytes']['shared']
assert b['gpu_partial_subtotal_bytes']==sum(b[x] for x in ('gpu_raw_weights_bytes','gpu_recurrent_bytes','gpu_fp16_kv_bytes'))
for value in (0,-1,262145,True,3.5):
    try: m.budget(value)
    except ValueError: pass
    else: raise AssertionError(value)
assert subprocess.run([sys.executable,str(p),'--context','0'],capture_output=True).returncode!=0
assert subprocess.run([sys.executable,str(p),'--context','1','--expert-cache-slots','6'],capture_output=True).returncode!=0
assert subprocess.run([sys.executable,str(p),'--context','1','--expert-cache-slots','6',
                       '--shared-cache-slots','1'],capture_output=True).returncode==0
print('Nemotron analytical budget arithmetic: OK; allocations and performance untested')
