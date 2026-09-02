import ast
import inspect
import textwrap
from pathlib import Path

from shengshu_bot.workflow import NodeTypeRegistry, WorkflowExecutor


def test_executor_direct_parameters_are_registered():
    tree=ast.parse(textwrap.dedent(inspect.getsource(WorkflowExecutor._execute_node)))
    registry=NodeTypeRegistry()
    for statement in tree.body[0].body:
        if not isinstance(statement,ast.If) or not isinstance(statement.test,ast.Compare):continue
        condition=statement.test
        if not isinstance(condition.left,ast.Name) or condition.left.id!='kind':continue
        if not isinstance(condition.comparators[0],ast.Constant):continue
        node_type=condition.comparators[0].value
        descriptor=registry.get(node_type)
        allowed={f.name for f in descriptor.fields}
        used=set()
        for child in ast.walk(statement):
            if isinstance(child,ast.Call) and isinstance(child.func,ast.Attribute) and child.func.attr=='get':
                if ast.unparse(child.func.value)=='node.data' and child.args and isinstance(child.args[0],ast.Constant):used.add(child.args[0].value)
            if isinstance(child,ast.Subscript) and ast.unparse(child.value)=='node.data' and isinstance(child.slice,ast.Constant):used.add(child.slice.value)
        assert used<=allowed,(node_type,used-allowed)


def test_document_snapshot_and_node_parameter_names():
    root=Path(__file__).resolve().parents[1]
    old=root/'specs/003-atomic-workflow-language';new=root/'specs/004-visual-workflow-editor'
    assert all((new/p.relative_to(old)).is_file() for p in old.rglob('*') if p.is_file())
    # spec04 is a historical snapshot; new parameters belong in the current guide.
    html=(root/'specs/005-workflow-reuse-orchestration/yaml-configuration-guide.html').read_text(encoding='utf-8')
    for node in NodeTypeRegistry().list():
        assert node.type in html
        for field in node.fields:assert field.name in html,(node.type,field.name)
