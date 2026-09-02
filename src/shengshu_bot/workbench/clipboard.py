"""Read-only, versioned workflow fragments. Expressions are inspected, never run."""
import ast
import copy
import json
import re

from ..workflow import NodeTypeRegistry, TaskDefinitionLoader
from ..workflow.library import WorkflowLibrary
from ..workflow.scope_review import variable_uses

FORMAT = 'shengshu-workflow-fragment'
MAX_BYTES = 2 * 1024 * 1024
META = {'note', 'color', 'detailsCollapsed', 'structureCollapsed', 'collapsedBranches', 'ocr_recipe', 'swipe_source'}


def walk(steps, scope=()):
    if not isinstance(steps, list):
        raise ValueError('节点必须为列表')
    if len(scope) > 16:
        raise ValueError('嵌套超过16层')
    for node in steps:
        if not isinstance(node, dict) or not re.fullmatch(r'[a-z0-9][a-z0-9-]*', str(node.get('id', ''))):
            raise ValueError('节点 ID 无效')
        descriptor = NodeTypeRegistry().get(node.get('type'))
        yield node, scope
        for child in ('then', 'else', 'body'):
            if child in node:
                if child not in descriptor.children:
                    raise ValueError('节点含非法分支')
                yield from walk(node[child], (*scope, (node['id'], child)))


def steps_at(raw, workflow, scope):
    steps = raw['workflows'][workflow]['steps']
    for part in scope:
        owner = next((n for n in steps if n['id'] == part['nodeId']), None)
        if owner is None or part['child'] not in NodeTypeRegistry().get(owner['type']).children:
            raise ValueError('目标分支不存在')
        steps = owner.setdefault(part['child'], [])
    return steps


def visible(raw, workflow):
    signature = raw['workflows'][workflow].get('interface') or {}
    return {**(raw.get('variables', {}) if workflow == 'main' else {}), **signature.get('inputs', {}), **signature.get('locals', {})}


def expressions(node):
    """Yield mutable locations, using the same descriptor schema as the editor."""
    def fields(value, schema):
        for key, spec in schema.items():
            if not isinstance(value, dict) or key not in value:
                continue
            if spec.get('type') == 'expression':
                yield value, key
            elif spec.get('type') == 'expression-map' and isinstance(value[key], dict):
                for name in value[key]:
                    yield value[key], name
            if spec.get('schema'):
                yield from fields(value[key], spec['schema'])
    d = NodeTypeRegistry().get(node['type'])
    yield from fields(node, {f.name: {'type': f.type, 'schema': f.schema} for f in d.fields})


def references(nodes):
    raw = {'workflows': {'fragment': {'steps': nodes}}}
    deps = {('variable', x['variable']) for x in variable_uses(raw)}
    for node, _ in walk(nodes):
        target = node.get('target') or {}
        if target.get('template'):
            deps.add(('template', target['template']))
        if node['type'] == 'call-workflow':
            deps.add(('workflow', json.dumps([node.get('task', ''), node['workflow']], ensure_ascii=False)))
        if node['type'] == 'call':
            deps.add(('extension', node['function']))
        for owner, key in expressions(node):
            if not isinstance(owner[key], str):
                continue
            tree = ast.parse(owner[key], mode='eval')
            for call in ast.walk(tree):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in {'matches', 'count', 'contains'}:
                    kind = 'scene' if call.func.id == 'contains' else 'template'
                    if call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
                        deps.add((kind, call.args[0].value))
                    else:
                        deps.add(('dynamic', node['id'] + '.' + key))
    return sorted(deps)


def fragment_export(raw, layout, workflow, ids, source):
    selected = set(ids)
    entries = [(n, s) for n, s in walk(raw['workflows'][workflow]['steps']) if n['id'] in selected and not any(p[0] in selected for p in s)]
    if not entries:
        raise ValueError('请先选择节点')
    if len({s for _, s in entries}) != 1:
        raise ValueError('跨分支复制请选择共同容器')
    nodes = copy.deepcopy([n for n, _ in entries])
    node_ids = {n['id'] for n, _ in walk(nodes)}
    variables = visible(raw, workflow)
    dependencies = []
    for kind, name in references(nodes):
        spec = variables.get(name) if kind == 'variable' else raw.get('templates', {}).get(name) if kind == 'template' else None
        dependencies.append({'key': kind + ':' + name, 'kind': kind, 'name': name, 'spec': copy.deepcopy(spec)})
    fragment = {'format': FORMAT, 'version': 1, 'source': {**source, 'workflow': workflow}, 'nodes': nodes,
                'layout': {nid: {k: copy.deepcopy(v) for k, v in layout.get('nodes', {}).get(nid, {}).items() if k in META} for nid in node_ids},
                'dependencies': dependencies}
    check_fragment(fragment)
    return fragment


def check_fragment(fragment):
    if not isinstance(fragment, dict) or fragment.get('format') != FORMAT or fragment.get('version') != 1:
        raise ValueError('不是受支持的工作流片段版本')
    if len(json.dumps(fragment, ensure_ascii=False).encode()) > MAX_BYTES:
        raise ValueError('剪贴板片段超过2 MiB')
    entries = list(walk(fragment.get('nodes')))
    if not entries or len(entries) > 2000:
        raise ValueError('片段应包含1至2000个节点')
    if len({n['id'] for n, _ in entries}) != len(entries):
        raise ValueError('片段节点 ID 重复')
    if not isinstance(fragment.get('source'), dict) or not isinstance(fragment.get('layout'), dict) or not isinstance(fragment.get('dependencies'), list):
        raise ValueError('片段元数据无效')
    for meta in fragment['layout'].values():
        if not isinstance(meta, dict): raise ValueError('节点展示信息必须为映射')
        if 'color' in meta and not re.fullmatch(r'#[0-9a-fA-F]{6}', str(meta['color'])): raise ValueError('节点颜色无效')
        for key in ('detailsCollapsed', 'structureCollapsed'):
            if key in meta and type(meta[key]) is not bool: raise ValueError('折叠状态必须为布尔值')
        if 'note' in meta and not isinstance(meta['note'], str): raise ValueError('备注必须是字符串')
        if 'collapsedBranches' in meta and (not isinstance(meta['collapsedBranches'], list) or any(x not in ('then', 'else', 'body') for x in meta['collapsedBranches'])): raise ValueError('折叠分支无效')


def diagnostics(raw, root, library_root):
    try:
        task = TaskDefinitionLoader().load_raw(raw, root)
        WorkflowLibrary(library_root, {task.id: task}).validate(task)
        return []
    except (ValueError, OSError, KeyError, TypeError) as exc:
        def stable_path(match):
            try:
                workflow, tail = match.group(1), match.group(2)
                value = raw['workflows'][workflow]
                for field, index in re.findall(r'(steps|then|else|body)\[(\d+)\]', tail):
                    value = value[field][int(index)]
                return workflow + '/' + str(value['id'])
            except (KeyError, IndexError, TypeError): return match.group(0)
        # Inserting before an already-invalid node changes its array index, not its error.
        return [re.sub(r'workflows\.([^\s.\[\]]+)\.(steps\[\d+\](?:\.(?:then|else|body)\[\d+\])*)', stable_path, str(e)) for e in getattr(exc, 'errors', [str(exc)])]


def fragment_preview(raw, layout, fragment, workflow, scope, index, mappings, source, root, library_root, extensions=(), scenes=()):
    check_fragment(fragment)
    next_raw, next_layout = copy.deepcopy(raw), copy.deepcopy(layout)
    nodes = copy.deepcopy(fragment['nodes'])
    destination = steps_at(next_raw, workflow, scope)
    if type(index) is not int or not 0 <= index <= len(destination):
        raise ValueError('目标插入位置已失效')
    same_document = all(fragment['source'].get(k) == source.get(k) for k in ('document', 'kind', 'origin'))
    same_scope = same_document and fragment['source'].get('workflow') == workflow
    declarations = visible(next_raw, workflow)
    specs = {d['key']: d.get('spec') for d in fragment['dependencies'] if isinstance(d, dict) and 'key' in d}
    issues, renames = [], {}

    def issue(key, kind, name, message, options=(), spec=None):
        issues.append(dict(key=key, kind=kind, name=name, message=message, options=list(options), spec=spec))

    # Recompute references: clipboard dependency lists are untrusted, not authoritative.
    for kind, name in references(nodes):
        key = kind + ':' + name
        choice = mappings.get(key) or {}
        mapped = choice.get('target', name)
        spec = specs.get(key) or {}
        if kind == 'variable':
            options = [n for n, s in declarations.items() if not spec.get('type') or s.get('type') == spec.get('type')]
            if same_scope and name in declarations and (not spec.get('type') or spec['type'] == declarations[name].get('type')) and not choice:
                continue
            if choice.get('mode') == 'create':
                definition = choice.get('definition', spec)
                if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', str(mapped)) or mapped in declarations or not isinstance(definition, dict) or not definition.get('type'):
                    issue(key, kind, name, '新变量名必须有效且未被占用', options, spec)
                    continue
                if spec.get('type') and definition['type'] != spec['type']:
                    issue(key, kind, name, '新变量类型必须与来源一致', options, spec)
                    continue
                if workflow == 'main':
                    owner = next_raw.setdefault('variables', {})
                else:
                    owner = next_raw['workflows'][workflow].setdefault('interface', {}).setdefault('locals', {})
                owner[mapped] = copy.deepcopy(definition)
                declarations[mapped] = owner[mapped]
            elif not choice or mapped not in options:
                issue(key, kind, name, '请选择兼容变量或创建局部变量', options, spec)
                continue
            renames[(kind, name)] = mapped
        elif kind == 'template':
            options = list(next_raw.get('templates', {}))
            if not (same_document and name in options) and (not choice or mapped not in options):
                issue(key, kind, name, '请映射目标模板；缺失素材请先到任务与素材中补齐', options, spec)
                continue
            renames[(kind, name)] = mapped
        elif kind == 'workflow':
            task_id, w = json.loads(name)
            if task_id:
                try:
                    library = WorkflowLibrary(library_root)
                    target = library.resolve(task_id)
                    library.validate(target, w)
                except (ValueError, OSError, KeyError) as exc:
                    issue(key, 'validation', task_id + '/' + w, str(exc))
                continue  # Caller argument bindings are also checked by full validation below.
            if same_document and w in next_raw['workflows'] and not choice:
                continue
            if not choice or mapped not in next_raw['workflows']:
                issue(key, kind, w, '请确认本地调用在目标文档中的工作流', next_raw['workflows'])
                continue
            renames[(kind, name)] = mapped
        elif kind == 'extension':
            if mapped not in extensions:
                issue(key, kind, name, '目标环境缺少此视觉扩展，请先配置', extensions)
            else:
                renames[(kind, name)] = mapped
        elif kind == 'scene':
            if mapped not in scenes:
                issue(key, kind, name, '目标环境缺少此场景，请先配置', scenes)
            else:
                renames[(kind, name)] = mapped
        elif not choice.get('confirmed'):
            issue(key, kind, name, '动态素材/场景引用无法静态确定，请检查后确认')

    class Rename(ast.NodeTransformer):
        def visit_Call(self, node):
            # Function names are not variable references, even when a variable has the same name.
            node.args = [self.visit(x) for x in node.args]
            if isinstance(node.func, ast.Name) and node.func.id in {'matches', 'count', 'contains'} and node.args and isinstance(node.args[0], ast.Constant):
                kind = 'scene' if node.func.id == 'contains' else 'template'
                node.args[0].value = renames.get((kind, node.args[0].value), node.args[0].value)
            return node

        def visit_Name(self, node):
            node.id = renames.get(('variable', node.id), node.id)
            return node

    by_id = {n['id']: n for n, _ in walk(nodes)}
    for use in variable_uses({'workflows': {'fragment': {'steps': nodes}}}):
        # Expressions are mapped through AST below; these paths are direct variable bindings.
        if use['access'] != 'write' and use['field'] != 'target.variable':
            continue
        node = by_id[use['node_id']]
        path = use['field'].split('.')
        owner = node
        for part in path[:-1]:
            owner = owner[part]
        owner[path[-1]] = renames.get(('variable', use['variable']), use['variable'])
    id_map = {}
    used = {n['id'] for w in next_raw['workflows'].values() for n, _ in walk(w['steps'])}
    for node, path in walk(nodes):
        if len(scope) + len(path) > 16:
            raise ValueError('粘贴后嵌套超过16层')
        for owner, key in expressions(node):
            if isinstance(owner[key], str):
                tree = ast.parse(owner[key], mode='eval')
                changed = Rename().visit(copy.deepcopy(tree))
                if ast.dump(tree) != ast.dump(changed):
                    owner[key] = ast.unparse(changed)
        if node.get('target', {}).get('template'):
            name = node['target']['template']
            node['target']['template'] = renames.get(('template', name), name)
        if node['type'] == 'call-workflow' and not node.get('task'):
            key = json.dumps(['', node['workflow']], ensure_ascii=False)
            node['workflow'] = renames.get(('workflow', key), node['workflow'])
        if node['type'] == 'call':
            node['function'] = renames.get(('extension', node['function']), node['function'])
        old = node['id']
        new, suffix = old + '-copy', 2
        while new in used:
            new, suffix = old + '-copy-' + str(suffix), suffix + 1
        used.add(new)
        id_map[old] = new
        meta = {k: copy.deepcopy(v) for k, v in fragment['layout'].get(old, {}).items() if k in META}
        for field in ('ocr_recipe', 'swipe_source'):
            if field in meta:
                key = field + ':' + old
                choice = mappings.get(key) or {}
                if choice.get('mode') == 'detach':
                    del meta[field]
                elif choice.get('mode') == 'map':
                    meta[field] = choice.get('value')
                elif not same_document:
                    issue(key, 'source', old, '跨文档来源关联需重新关联或解除（实际节点参数保留）')
        if 'swipe_source' in meta:
            s = meta['swipe_source']
            if not isinstance(s, dict) or set(s) != {'file', 'version'} or not re.fullmatch(r'swipes/[a-z0-9][a-z0-9-]*\.yaml', str(s.get('file', ''))) or not re.fullmatch('[0-9a-f]{64}', str(s.get('version', ''))) or not (root / s['file']).resolve().is_relative_to(root.resolve()) or not (root / s['file']).is_file():
                issue('swipe_source:' + old, 'source', old, '滑动来源无效，请重新关联或解除')
        if 'ocr_recipe' in meta and mappings.get('ocr_recipe:' + old, {}).get('mode') == 'map':
            from ..yaml_validation import strict_load
            recipe_ids = set()
            for path in root.glob('ocr/*.yaml'):
                if not path.resolve().is_relative_to(root.resolve()): continue
                try:
                    recipe = strict_load(path.read_text(encoding='utf-8')) or {}
                    recipe_ids.add(str(recipe.get('id') or path.stem))
                except ValueError: continue
            if not isinstance(meta['ocr_recipe'], str) or meta['ocr_recipe'] not in recipe_ids:
                issue('ocr_recipe:' + old, 'source', old, '目标 OCR 配方不存在，请重新关联或解除')
        next_layout.setdefault('nodes', {})[new] = meta
    # Rename after traversing, so nested source paths remain stable throughout the walk.
    for node, _ in walk(nodes):
        node['id'] = id_map[node['id']]
    destination[index:index] = nodes
    existing = diagnostics(raw, root, library_root)
    new_errors = [e for e in diagnostics(next_raw, root, library_root) if e not in existing]
    if not issues:
        for i, error in enumerate(new_errors):
            issue('validation:' + str(i), 'validation', '', error)
    return {'raw': next_raw if not issues else None, 'layout': next_layout if not issues else None,
            'insertedIds': [n['id'] for n in nodes], 'issues': issues, 'existingDiagnostics': existing}
