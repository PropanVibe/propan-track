"""Check dependency directions, resolving absolute and relative imports."""

import ast
from pathlib import Path

NATIVE = set('gi Gtk Gdk GdkPixbuf Adw GLib Gio Gsk Playerctl cairo dbus'.split())


def dependencies(tree, module):
    package = module.rpartition('.')[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split('.')
                base = '.'.join(parts[:len(parts) - node.level + 1])
                base = '.'.join(filter(None, (base, node.module)))
            else:
                base = node.module or ''
            yield node.lineno, base
            for alias in node.names:
                yield node.lineno, base + '.' + alias.name


def violations(tree, module):
    core = module.startswith('propan_track.core.')
    rules = module.startswith('propan_track.rules.') or module == 'propan_track.application'
    if module.startswith('propan_track.services.'):
        return [(line, name) for line, name in dependencies(tree, module)
                if name == 'propan_track.ui' or name.startswith('propan_track.ui.')]
    if not (core or rules):
        return []
    forbidden = ['propan_track.localization', 'gettext', 'propan_track.ui', 'propan_track.services']
    if core:
        forbidden += ['propan_track.application', 'propan_track.rules']
    return [(line, name) for line, name in dependencies(tree, module)
            if NATIVE.intersection(name.split('.'))
            or any(name == item or name.startswith(item + '.') for item in forbidden)]


def check():
    for folder in ('propan_track', 'tests', 'scripts'):
        for path in Path(folder).rglob('*.py'):
            tree = ast.parse(path.read_bytes(), str(path))
            module = '.'.join(path.with_suffix('').parts)
            for line, name in violations(tree, module):
                raise SystemExit(f'{path}:{line}: forbidden dependency {name}')


if __name__ == '__main__':
    check()
