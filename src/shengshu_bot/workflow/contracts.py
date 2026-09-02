"""Conservative structured control-flow checks, shared by every loading entry."""
from .expressions import ExpressionEvaluator


def outcomes(steps):
    result={'fallthrough'}
    for node in steps:
        if 'fallthrough' not in result:break
        result.remove('fallthrough')
        if node.type=='if':
            result |= outcomes(node.children.get('then',())) | outcomes(node.children.get('else',()))
        elif node.type=='while':
            # A loop may execute zero times. break/continue never escape its scope.
            result |= {'fallthrough'} | (outcomes(node.children.get('body',())) & {'return','fail'})
        elif node.type in {'return','fail','break','continue'}:result.add(node.type)
        else:result.add('fallthrough')
    return result


def return_errors(workflow, variables):
    expected=(workflow.interface or {}).get('outputs',{})
    errors=[]
    paths=outcomes(workflow.steps)
    if expected and ('return' not in paths or 'fallthrough' in paths):
        errors.append(f'{workflow.name}: 声明了返回字段，但缺少可达返回或存在未返回的正常路径；请补全 return')
    def visit(steps):
        for node in steps:
            if node.type=='return':
                provided=(node.data.get('value') or {}).get('outputs',{})
                if set(expected)!=set(provided):
                    errors.append(f'{workflow.name}/{node.id}: 返回字段与接口不一致；需要 {list(expected)}')
                for key in set(expected)&set(provided):
                    try:
                        kind=expected[key]['type']
                        actual=ExpressionEvaluator.result_types(provided[key],variables)
                        if not actual<=({'integer','float'} if kind=='float' else {kind}):
                            errors.append(f'{workflow.name}/{node.id}/outputs.{key}: 需要 {kind}')
                    except (ValueError,TypeError) as exc:errors.append(f'{workflow.name}/{node.id}/outputs.{key}: {exc}')
            for children in node.children.values():visit(children)
    visit(workflow.steps)
    return errors
