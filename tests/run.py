"""Run the test suite: python tests/run.py   (exit code 0 only if everything passed)

Besides failing tests, a file or socket left open (ResourceWarning) fails the run: Python only
reports those when the object is cleaned up, outside any test, so unittest alone would let them by."""
import gc
import os
import sys
import unittest
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
leaks = []


def _unraisable(info):
    leaks.append("%s: %s" % (type(info.exc_value).__name__, info.exc_value))


def main():
    sys.path.insert(0, HERE)
    sys.unraisablehook = _unraisable
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        suite = unittest.defaultTestLoader.discover(HERE)
        # warnings=None: keep the filter above (the runner would otherwise reset it to "default")
        result = unittest.TextTestRunner(verbosity=1, warnings=None).run(suite)
        gc.collect()
    for leak in leaks:
        print("LEAK", leak)
    ok = result.wasSuccessful() and not leaks
    print("OK" if ok else "FAILED (%d leak(s))" % len(leaks) if result.wasSuccessful() else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
