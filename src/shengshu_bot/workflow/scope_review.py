"""Read-only ownership review of flat legacy declarations; never infer from IDs."""
import ast
import copy
from .descriptors import NodeTypeRegistry


def variable_uses(raw):
    uses=[]
    def expression(value, workflow, node, field):
        if not isinstance(value,str):return
        try:tree=ast.parse(value,mode='eval')
        except SyntaxError:return
        functions={id(n.func) for n in ast.walk(tree) if isinstance(n,ast.Call)}
        for n in ast.walk(tree):
            if isinstance(n,ast.Name) and id(n) not in functions and n.id not in {'true','false','null'}:
                uses.append(dict(variable=n.id,workflow=workflow,node_id=node,field=field,access='read'))
    def visit(steps, workflow):
        for node in steps or []:
            if not isinstance(node,dict):continue
            nid=node.get('id','');kind=node.get('type')
            def use(value,field,access='write'):
                if isinstance(value,str):uses.append(dict(variable=value,workflow=workflow,node_id=nid,field=field,access=access))
            for key in {'set':['variable'],'ocr':['output','confidence_output','accepted_output'],'regex':['matched_output'],'match':['output']}.get(kind,[]):use(node.get(key),key)
            if isinstance(node.get('target'),dict):use(node['target'].get('variable'),'target.variable','read')
            if kind=='regex':
                for key,spec in (node.get('groups') or {}).items():use(spec.get('output'),f'groups.{key}.output')
            if kind in {'call','call-workflow'}:
                for key,value in (node.get('outputs') or {}).items():use(value,f'outputs.{key}')
            def fields(value, schema, prefix=''):
                for key,spec in schema.items():
                    if not isinstance(spec,dict):continue
                    val=value.get(key) if isinstance(value,dict) else None
                    path=prefix+key;typ=spec.get('type')
                    if typ=='expression':expression(val,workflow,nid,path)
                    elif typ=='expression-map' and isinstance(val,dict):
                        for k,v in val.items():expression(v,workflow,nid,path+'.'+k)
                    if spec.get('schema'):fields(val,spec['schema'],path+'.')
            try:
                descriptor=NodeTypeRegistry().get(kind)
                fields(node,{f.name:{'type':f.type,'schema':f.schema} for f in descriptor.fields})
            except (KeyError,ValueError):pass
            for branch in ('then','else','body'):visit(node.get(branch),workflow)
    for name,workflow in (raw.get('workflows') or {}).items():visit(workflow.get('steps'),name)
    return uses


def scope_review(raw):
    proposed=copy.deepcopy(raw);uses=variable_uses(raw);changes=[];issues=[]
    public={s.get('variable',k) for k,s in (raw.get('user_parameters') or {}).items()}
    for name,spec in (raw.get('variables') or {}).items():
        refs=[u for u in uses if u['variable']==name and name not in (raw['workflows'][u['workflow']].get('interface') or {}).get('inputs',{}) and name not in (raw['workflows'][u['workflow']].get('interface') or {}).get('locals',{})]
        writers={u['workflow'] for u in refs if u['access']=='write'}
        readers={u['workflow'] for u in refs}
        owner='main' if name in public or not refs else next(iter(writers)) if len(writers)==1 else None
        if owner is None and readers=={'main'}:owner='main'
        if owner is None:
            issues.append(dict(variable=name,reason='无法可靠确定归属，请选择所有者并修复跨作用域引用',references=refs))
        elif owner!='main':
            signature=proposed['workflows'][owner].get('interface') or {}
            proposed['workflows'][owner]['interface']=signature
            signature.setdefault('locals',{})[name]=spec
            del proposed['variables'][name]
            changes.append(dict(variable=name,workflow=owner,references=refs))
        if owner and readers-{owner}:
            issues.append(dict(variable=name,reason=f'归属 {owner}；其他工作流须通过输入参数访问',references=[u for u in refs if u['workflow']!=owner]))
    return dict(raw=proposed,changes=changes,issues=issues,references=uses)
