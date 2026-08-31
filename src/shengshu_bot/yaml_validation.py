"""Safe YAML parsing that rejects duplicate explicit mapping keys."""
import yaml

class DuplicateKeyError(yaml.YAMLError, ValueError):
    pass

class UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        if isinstance(node, yaml.MappingNode):
            seen = {}
            # Inspect before flattening: YAML merge defaults may be overridden explicitly.
            for key_node, _ in node.value:
                key = '<<' if key_node.tag == 'tag:yaml.org,2002:merge' else self.construct_object(key_node, deep=deep)
                try:
                    previous = seen.get(key)
                    if previous is not None:
                        raise DuplicateKeyError(f'YAML 重复键 {key!r}：首次位于第 {previous.line + 1} 行，再次位于第 {key_node.start_mark.line + 1} 行。请合并或重命名，不能使用同名键覆盖。')
                    seen[key] = key_node.start_mark
                except TypeError:
                    pass  # SafeLoader reports unsupported mapping keys.
        return super().construct_mapping(node, deep=deep)

def strict_load(text):
    return yaml.load(text, Loader=UniqueKeyLoader)
