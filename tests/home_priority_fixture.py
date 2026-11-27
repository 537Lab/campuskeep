"""Test-only HTTP adapter: exact production home-preference branches + real Store.

AST extraction avoids inventing another preference validator/projection and avoids
activating formal RC services. This is not full rc_runtime/LocalService coverage.
"""
import ast
import copy
import hashlib
from pathlib import Path
import sys
import astra_fixture as fixture

ROOT=Path(__file__).resolve().parents[1]
source=(ROOT/'src/rc_runtime.py').read_text()
tree=ast.parse(source)
installer=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='configure')
overview=next(n for n in installer.body if isinstance(n,ast.FunctionDef) and n.name=='overview')
action=next(n for n in installer.body if isinstance(n,ast.FunctionDef) and n.name=='action')
branch=next(n for n in action.body if isinstance(n,ast.If) and ast.dump(n.test)==ast.dump(ast.parse("name == 'task_home_priority'",mode='eval').body))
locked_projection=overview.body[0]
assert isinstance(locked_projection,ast.With)
index=next(i for i,n in enumerate(locked_projection.body) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='preferences' for t in n.targets))
projection=locked_projection.body[index:index+2]
assert isinstance(projection[1],ast.For)
module=ast.parse("def production_action(wb,body):\n name=body.get('action')\n pass\ndef production_projection(wb,view):\n pass\n return view\n")
action_function,projection_function=module.body
assert isinstance(action_function,ast.FunctionDef) and isinstance(projection_function,ast.FunctionDef)
action_function.body[-1]=copy.deepcopy(branch)
projection_function.body[0:1]=copy.deepcopy(projection)
namespace={}
exec(compile(ast.fix_missing_locations(module),str(ROOT/'src/rc_runtime.py'),'exec'),namespace)
production_action=namespace['production_action']
production_projection=namespace['production_projection']

class HomePriorityFixture(fixture.AstraFixture):
    def __init__(self,root):
        super().__init__(root)
        # Explicit synthetic variants: submitted personal study without a target,
        # and an archived unknown record. Neither changes the frozen matrix.
        self.store.save_state('course_3/assignments/1008',{'personal_due':None},event='synthetic_variant')
        self.store.save_state('course_2/assignments/1013',{'status':'archived'},event='synthetic_variant')
        self.daily.wb.overview=self.state

    def state(self):
        value=production_projection(self.daily.wb,super().state())
        value['_test_home_priority']={
            'scope':'Exact production action/projection AST + Store only; NOT full RC activation/LocalService',
            'rc_runtime_sha256':hashlib.sha256(source.encode()).hexdigest(),
            'branch_ast_sha256':hashlib.sha256(ast.dump(branch).encode()).hexdigest(),
        }
        return value

    def action(self,body):
        if body.get('action')=='task_home_priority':
            self.calls.append(copy.deepcopy(body))
            return production_action(self.daily.wb,body)
        return super().action(body)

fixture.AstraFixture=HomePriorityFixture
if __name__=='__main__':fixture.serve(sys.argv[1])
