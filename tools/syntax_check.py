"""Syntax-check Python files on the receiver (its Python has no py_compile module)."""
import sys


def main(paths: list[str]) -> int:
    bad = 0
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                compile(f.read(), path, "exec")
        except SyntaxError as e:
            print("SYNTAX ERROR %s:%s: %s" % (path, e.lineno, e.msg))
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
