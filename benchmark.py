#!/usr/bin/env python3
#
# benchmark.py -- how fast is Appeal, right now, on this machine?
#
# Run it from the checkout:  python3 benchmark.py
# It measures the appeal package sitting next to it (never an installed
# one), on any Python 3.6+.  Everything is a wall-clock median; the
# whole-process numbers include Python's own startup and shutdown, which
# is why a bare interpreter is measured alongside for reference.

import os
import statistics
import subprocess
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)

import appeal
assert appeal.__file__.startswith(here), appeal.__file__


def serve(host, port: int = 8080, *, verbose=False, retries: int = 1):
    return (host, port, verbose, retries)

ARGV = ['--verbose', '--retries', '3', 'example.com', '9000']


def make():
    app = appeal.Appeal(name='serve')
    app.global_command()(serve)
    return app


def in_process():
    "Build plus first parse (cold), then parses of the built app (warm)."
    start = time.perf_counter()
    app = make()
    app.process(ARGV)
    cold = time.perf_counter() - start

    warm = []
    for _ in range(2000):
        start = time.perf_counter()
        app.process(ARGV)
        warm.append(time.perf_counter() - start)
    return cold, statistics.median(warm)


IMPORT_ONLY = (
    "import sys, time\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "start = time.perf_counter()\n"
    "import appeal\n"
    "sys.stdout.write(repr(time.perf_counter() - start))\n"
)

WHOLE_PROGRAM = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import appeal\n"
    "def serve(host, port: int = 8080, *, verbose=False, retries: int = 1):\n"
    "    return (host, port, verbose, retries)\n"
    "app = appeal.Appeal(name='serve')\n"
    "app.global_command()(serve)\n"
    "app.process(['--verbose', '--retries', '3', 'example.com', '9000'])\n"
)


def subprocess_seconds(code, runs=30):
    "Wall-clock time of a fresh interpreter running `code`, median of runs."
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        proc = subprocess.run([sys.executable, '-c', code, here],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True)
        times.append(time.perf_counter() - start)
        assert proc.returncode == 0, proc.stderr
    return statistics.median(times), proc.stdout


def main():
    print('Appeal', appeal.__version__, 'at', here)
    print('Python', sys.version.split()[0], 'at', sys.executable)
    print()

    cold, warm = in_process()
    imports = []
    for _ in range(30):
        _, text = subprocess_seconds(IMPORT_ONLY, runs=1)
        imports.append(float(text))
    bare, _ = subprocess_seconds('pass')
    whole, _ = subprocess_seconds(WHOLE_PROGRAM)

    rows = [
        ('import appeal (fresh process)', statistics.median(imports)),
        ('build + first parse', cold),
        ('warm parse (median of 2000)', warm),
        ('', None),
        ('whole process: bare python', bare),
        ('whole process: import + build + parse', whole),
        ('  Appeal\'s share of that', whole - bare),
    ]
    width = max(len(label) for label, _ in rows)
    for label, seconds in rows:
        if seconds is None:
            print()
            continue
        if seconds < 0.001:
            figure = '{:8.1f} us'.format(seconds * 1e6)
        else:
            figure = '{:8.2f} ms'.format(seconds * 1e3)
        print('{:<{width}}  {}'.format(label, figure, width=width))


if __name__ == '__main__':
    main()
