#!/usr/bin/env python3
"""Full-template HTTP tool routes with a replay engine, NOT real inference."""
import pathlib
import shutil
import subprocess
import sys
import tempfile
root=pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv)!=3: raise SystemExit('usage: test-nemotron-routes.py <PolyStrata checkout> <template.jinja>')
source=pathlib.Path(sys.argv[1]).resolve(); template=pathlib.Path(sys.argv[2]).resolve()
with tempfile.TemporaryDirectory() as d:
    tmp=pathlib.Path(d)
    for name in ('serve','tools','strata_control','strata_cli'):
        shutil.copytree(source/'terminal'/name,tmp/'terminal'/name)
    for patch in ('poly-granite-tokenizer.patch','poly-nemotron-chat.patch','poly-nemotron-stop.patch'):
        subprocess.run(['git','apply','--check',str(root/patch)],cwd=tmp,check=True)
        subprocess.run(['git','apply',str(root/patch)],cwd=tmp,check=True)
    sys.path[:0]=[str(tmp/'terminal'),str(tmp/'terminal/tools')]
    from serve.frontend import ChatTemplate
    from serve import test_tool_routes as routes
    routes.TEMPLATE=ChatTemplate(template)
    assert routes.TEMPLATE.compact_think
    script='Проверю.</think>\n\n'+routes.call('write_file',path='out.txt',content='Привет')
    result=routes.Routes(methodName='runTest').read(script)
    assert len(result)==6
    for (api,stream),(finish,calls,text) in result.items():
        assert calls==[('write_file',{'path':'out.txt','content':'Привет'})],(api,stream,calls)
        assert text=='',(api,stream,text)
        if api=='chat': assert finish=='tool_calls',(api,stream,finish)
        if api=='anthropic': assert finish=='tool_use',(api,stream,finish)
    script=('План.</think>\n\n'+routes.call('todo_write',todos='[{"content":"проверка","status":"pending"}]')+
            '\n'+routes.call('write_file',path='out.txt',content='Готово'))
    result=routes.Routes(methodName='runTest').read(script)
    for key,(_,calls,text) in result.items():
        assert calls==[('todo_write',{'todos':[{'content':'проверка','status':'pending'}]}),
                       ('write_file',{'path':'out.txt','content':'Готово'})],(key,calls)
        assert text=='',(key,text)
    result=routes.Routes(methodName='runTest').read('План.</think>\n\nОбычный ответ.')
    for key,(_,calls,text) in result.items():
        assert calls==[] and text=='Обычный ответ.',(key,calls,text)
print('NVIDIA template + replay engine: Chat, Responses and Anthropic tool calls streamed/non-streamed OK; no actual model')
