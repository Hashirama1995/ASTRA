import ast
import sys
from pathlib import Path
folder=Path(sys.argv[1]).resolve()
if folder.parent != Path(__file__).resolve().parents[2]/'04-autonomy':
    raise ValueError(folder)
tree=ast.parse((folder/'solution.py').read_text(encoding='utf-8'))
# Only accept the exact intended AST, optionally with a docstring and annotations.
expected=ast.parse("def count_words(text: str) -> int:\n return len(text.split())")
if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef):
    raise ValueError('unexpected module')
fn=tree.body[0]
if ast.get_docstring(fn) is not None:
    fn.body.pop(0)
if len(fn.args.args)==1:
    fn.args.args[0].annotation=None
    fn.returns=None
expected.body[0].args.args[0].annotation=None
expected.body[0].returns=None
if ast.dump(tree)!=ast.dump(expected):
    raise ValueError('unexpected implementation')
scope={}
exec(compile(tree,'solution.py','exec'),{'__builtins__':{'len':len}},scope)
for text,count in [('',0),('   ',0),('один',1),(' а  б\nв\t',3),('a-b',1)]:
    if scope['count_words'](text)!=count:
        raise ValueError(text)
print('5 checks passed')
