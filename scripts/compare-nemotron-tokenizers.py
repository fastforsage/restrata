#!/usr/bin/env python3
"""Compare a patched PolyStrata GGUF tokenizer with a local NVIDIA tokenizer.json.

Offline and CPU-only; requires Hugging Face tokenizers and a separately patched
PolyStrata tools directory. Does not download anything or run a model. Emits
fixed synthetic text comparisons only, never user chat. Native token IDs can
differ from the pinned llama.cpp pixtral implementation.
"""
import argparse
import importlib
import json
import pathlib
import sys

CASES = ('', 'Hello world!', 'Привет, мир! 123456', 'XMLHttpRequest /var/log',
         "I'll DON'T can't", 'e\u0301 café', '日本語 中文 १२३', '🙂🌍\r\n\t',
         '<think>reason</think>answer', '<tool_call><function=lookup_weather>\n'
         '<parameter=city>\nКазань\n</parameter>\n</function></tool_call>',
         '<|im_start|>user\nHello<|im_end|>\n')


def compare(hf, candidate):
    failures=[]
    if candidate.pre!='nemotron35': failures.append(('pre',candidate.pre))
    if len(candidate.tokens)!=131072 or hf.get_vocab_size()!=131072:
        failures.append(('vocab_size',len(candidate.tokens),hf.get_vocab_size()))
    special=candidate.special_ids
    for name,text,expected in (('bos','<s>',1),('eos','<|im_end|>',11)):
        # The human-readable BOS spelling can vary after conversion; its ID is
        # checked from GGUF metadata. EOS spelling is explicitly known.
        actual=special.get('tokenizer.ggml.'+name+'_token_id')
        if actual!=expected: failures.append((name,actual,expected))
        if name=='eos' and hf.token_to_id(text)!=expected: failures.append(('hf_eos',hf.token_to_id(text)))
    for i,text in enumerate(CASES):
        expected=hf.encode(text,add_special_tokens=False).ids
        actual=candidate.encode(text,parse_special=True)
        if expected!=actual: failures.append(('encode',i,expected,actual))
        else:
            hf_text=hf.decode(expected,skip_special_tokens=False)
            got_text=candidate.decode(actual)
            if hf_text!=got_text: failures.append(('decode',i,repr(hf_text),repr(got_text)))
    return failures


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('gguf',type=pathlib.Path)
    parser.add_argument('tokenizer_json',type=pathlib.Path)
    parser.add_argument('--tools-dir',required=True,type=pathlib.Path,
                        help='PolyStrata tools directory with candidate Nemotron patch applied')
    args=parser.parse_args()
    try:
        from tokenizers import Tokenizer as HFTokenizer
        sys.path.insert(0,str(args.tools_dir.resolve()))
        module=importlib.import_module('strata_tokenizer')
        hf=HFTokenizer.from_file(str(args.tokenizer_json))
        candidate=module.Tokenizer.from_gguf(args.gguf)
        errors=compare(hf,candidate)
        print(json.dumps({'cases':len(CASES),'errors':errors,
                          'warning':'Fixed samples only: not exhaustive tokenizer, engine, generation or MI50 validation.'},
                         ensure_ascii=False,indent=2))
        return 1 if errors else 0
    except (ImportError,OSError,ValueError,RuntimeError) as exc:
        print(f'tokenizer comparison failed: {exc}',file=sys.stderr); return 2

if __name__=='__main__': sys.exit(main())
