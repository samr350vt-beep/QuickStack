"""An import inside a function makes that name local to the whole function, so using it above the
import fails, even when the file imports it at the top. Python only finds out when it runs."""

import ast
import glob
import os
import unittest

QS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'qs')


def used_too_early(source):
    """[(function, name, line)] for names used above the function's own import of them."""
    found = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, ast.FunctionDef):
            continue
        own, todo = [], list(fn.body)
        while todo:                                    # not into nested functions: they run later
            node = todo.pop()
            if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            own.append(node)
            todo.extend(ast.iter_child_nodes(node))
        first = {}
        for n in own:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    name = a.asname or a.name.split('.')[0]
                    first[name] = min(n.lineno, first.get(name, n.lineno))
        found += [(fn.name, n.id, n.lineno) for n in own if isinstance(n, ast.Name)
                  and isinstance(n.ctx, ast.Load) and n.lineno < first.get(n.id, 0)]
    return found


class LateImports(unittest.TestCase):
    def test_finds_one(self):
        self.assertEqual(used_too_early('import a\ndef f():\n    a.b()\n    import a\n'), [('f', 'a', 3)])

    def test_none_in_quickstack(self):
        for path in sorted(glob.glob(os.path.join(QS, '*.py'))):
            with open(path, encoding='utf-8') as f:
                self.assertEqual(used_too_early(f.read()), [], os.path.basename(path))


if __name__ == '__main__':
    unittest.main()
