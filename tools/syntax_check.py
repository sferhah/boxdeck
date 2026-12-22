"""Syntax-check Python files on the receiver (its Python has no py_compile module)."""
import sys

bad = 0
for path in sys.argv[1:]:
    try:
        compile(open(path, encoding="utf-8").read(), path, "exec")
    except SyntaxError as e:
        print("SYNTAX ERROR %s:%s: %s" % (path, e.lineno, e.msg))
        bad += 1
sys.exit(1 if bad else 0)
