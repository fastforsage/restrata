#!/usr/bin/env python3
"""Independent HF tokenizers vs candidate on a synthetic vocabulary only."""
import importlib.util
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
from tokenizers import AddedToken, Regex, Tokenizer as HFTokenizer, models, pre_tokenizers
root=pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv)!=2: raise SystemExit('usage: test-nemotron-tokenizer-hf.py <PolyStrata checkout>')
source=pathlib.Path(sys.argv[1])
# Transcribed from NVIDIA's published tokenizer.json, not from the candidate.
pattern=(r'[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]*[\p{Ll}\p{Lm}\p{Lo}\p{M}]+'
         r'|[^\r\n\p{L}\p{N}]?[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]+[\p{Ll}\p{Lm}\p{Lo}\p{M}]*'
         r'|\p{N}| ?[^\s\p{L}\p{N}]+[\r\n/]*|\s*[\r\n]+|\s+(?!\S)|\s+')
with tempfile.TemporaryDirectory() as d:
    tmp=pathlib.Path(d)
    for name in ('terminal/tools/strata_tokenizer.py','terminal/serve/frontend.py',
                 'terminal/serve/models.py','terminal/serve/server.py'):
        target=tmp/name; target.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(source/name,target)
    for patch in ('poly-granite-tokenizer.patch','poly-nemotron-tokenizer.patch'):
        subprocess.run(['git','apply',str(root/patch)],cwd=tmp,check=True)
    spec=importlib.util.spec_from_file_location('candidate',tmp/'terminal/tools/strata_tokenizer.py')
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    assert mod.NEMOTRON35_PATTERN==pattern
    vocabulary=list(mod.BYTE_TO_UNICODE.values())+['123','hello','ĠHello','XML','Http','WORLD','can',"'t",'Ġhello']
    assert len(set(vocabulary))==len(vocabulary)
    hf=HFTokenizer(models.BPE(vocab={t:i for i,t in enumerate(vocabulary)},merges=[],ignore_merges=True))
    hf.pre_tokenizer=pre_tokenizers.Sequence([pre_tokenizers.Split(Regex(pattern),behavior='isolated'),
                                              pre_tokenizers.ByteLevel(add_prefix_space=False,use_regex=False)])
    candidate=mod.Tokenizer(vocabulary,[],pre='nemotron35')
    cases=['hello 12345', 'XMLHttp WORLD', "I can't", 'e\u0301 café', 'Привет, мир! 2026',
           '中文 日本語 १२३', ' \n\t🌍///', 'Hello WORLD', "'s 't 'LL"]
    rng=random.Random(1843); alphabet=['A','b','ǅ','é','\u0301','Ж','中','1','2','3',' ','\n','/','!',"'",'🌍']
    cases+=[''.join(rng.choice(alphabet) for _ in range(rng.randrange(0,80))) for _ in range(500)]
    for text in cases:
        actual=candidate.encode(text,parse_special=False); expected=hf.encode(text,add_special_tokens=False).ids
        assert actual==expected,(repr(text),actual,expected)
    # Ordered BPE merges, competing pairs and direct whole-piece lookup.
    vocab2=vocabulary+['ab','bc','abc','abcd']
    merges=['b c','a b','ab c','abc d']
    hf2=HFTokenizer(models.BPE(vocab={t:i for i,t in enumerate(vocab2)},
                              merges=[tuple(x.split()) for x in merges],ignore_merges=True))
    hf2.pre_tokenizer=hf.pre_tokenizer
    candidate2=mod.Tokenizer(vocab2,merges,pre='nemotron35')
    more=cases+['abc','abcd','abbc',' cabcd','abc123']
    for text in more:
        actual=candidate2.encode(text,parse_special=False); expected=hf2.encode(text,add_special_tokens=False).ids
        assert actual==expected,(repr(text),actual,expected)
    # Existing vocabulary IDs, special and non-special added-token literals.
    vocab3=vocab2+['<think>','</think>','<|im_start|>','<|im_end|>']
    hf3=HFTokenizer(models.BPE(vocab={t:i for i,t in enumerate(vocab3)},
                              merges=[tuple(x.split()) for x in merges],ignore_merges=True))
    hf3.pre_tokenizer=hf.pre_tokenizer
    hf3.add_tokens([AddedToken('<think>',special=False,normalized=False),
                    AddedToken('</think>',special=False,normalized=False)])
    hf3.add_special_tokens([AddedToken('<|im_start|>',special=True,normalized=False),
                            AddedToken('<|im_end|>',special=True,normalized=False)])
    kinds=[1]*len(vocab2)+[4,4,3,3]
    candidate3=mod.Tokenizer(vocab3,merges,kinds,pre='nemotron35')
    marked=['<think>abc</think>', '<|im_start|>user\nПривет<|im_end|>',
            '<think><|im_start|>123</think><|im_end|>']
    for text in marked:
        actual=candidate3.encode(text,parse_special=True); expected=hf3.encode(text,add_special_tokens=False).ids
        assert actual==expected,(repr(text),actual,expected)
    # Unlike HF's direct encoding, parse_special=False deliberately treats
    # control literals as text; user-defined thinking markers still match.
    assert candidate3.encode('<think>',parse_special=False)==[len(vocab2)]
    assert candidate3.encode('<|im_end|>',parse_special=False)!=[len(vocab2)+3]
    print(f'Candidate vs HF tokenizers: {len(cases)+len(more)} ordinary plus {len(marked)} marked synthetic strings match; real vocabulary untested')
