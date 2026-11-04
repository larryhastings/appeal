"""Reproducible, local-checkout CLI startup benchmark; no network or installs.

python3 tools/cli_bench.py --rounds 150 --profile-rounds 40 --cpu 2
Outputs cli-bench-results.json and cli-bench-results.md in this directory.
"""
import argparse
import ast
import datetime
import json
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import sysconfig
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SRC = ROOT.parent
LIBRARIES = ['appeal', 'argparse', 'click', 'docopt', 'docopt-ng', 'fire']
PATHS = [ROOT, SRC / 'big', SRC / 'click/src', SRC / 'python-fire', SRC / 'termcolor/src']
CHECKOUTS = {'appeal': ROOT, 'big': SRC / 'big', 'click': SRC / 'click',
             'docopt': SRC / 'docopt', 'docopt-ng': SRC / 'docopt-ng',
             'fire': SRC / 'python-fire', 'termcolor': SRC / 'termcolor'}
GLOBALS = ['--repo', 'project', '--quiet', '--color', 'always']
CASES = {
    'grep': ('grep', ['needle', 'alpha.txt', 'beta.txt', '--verbose'],
             ('grep', 'needle', ('alpha.txt', 'beta.txt'), True)),
    'commit': ('git', GLOBALS + ['commit', '--message', 'benchmark', '--amend', '--all'],
               ('commit', ('project', True, 'always'), 'benchmark', True, True)),
    'push': ('git', GLOBALS + ['push', '--remote', 'upstream', '--branch', 'topic', '--force'],
             ('push', ('project', True, 'always'), 'upstream', 'topic', True)),
    'status': ('git', GLOBALS + ['status', '--short', '--verbose', '--ignored'],
               ('status', ('project', True, 'always'), True, True, True)),
}
EXTRA_CHECKS = [
    ('grep', ['needle'], ('grep', 'needle', (), False)),
    ('grep', ['needle', '-v'], ('grep', 'needle', (), True)),
    ('grep', ['needle', 'one.txt'], ('grep', 'needle', ('one.txt',), False)),
    ('git', ['commit'], ('commit', ('.', False, 'auto'), '', False, False)),
    ('git', ['push'], ('push', ('.', False, 'auto'), 'origin', 'main', False)),
    ('git', ['status'], ('status', ('.', False, 'auto'), False, False, False)),
]

def environment(library):
    env = os.environ.copy()
    for key in ('PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONPROFILEIMPORTTIME',
                'PYTHONTRACEMALLOC', 'PYTHONPYCACHEPREFIX', 'PYTHONDONTWRITEBYTECODE',
                '_APPEAL_COMPLETE', '_GREP_COMPLETE', '_GIT_COMPLETE'):
        env.pop(key, None)
    # Identical search paths for all libraries except the mutually exclusive
    # docopt module. No -S or -O: use ordinary optimized-build Python startup.
    docroot = SRC / ('docopt' if library == 'docopt' else 'docopt-ng')
    env['PYTHONPATH'] = os.pathsep.join(str(p) for p in [*PATHS, docroot])
    env['PYTHONHASHSEED'] = '0'
    return env

def command(library, scenario, mode, argv):
    return [sys.executable, str(HERE / 'cli_bench_case.py'), library, scenario, mode, *argv]

def invoke(cmd, env):
    start = time.perf_counter_ns()
    result = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=20)
    elapsed = time.perf_counter_ns() - start
    if result.returncode:
        raise RuntimeError(f'{cmd!r}: {result.returncode}\n{result.stdout}\n{result.stderr}')
    return elapsed, result.stdout, result.stderr

def quantile(values, q):
    ordered = sorted(values)
    index = (len(ordered) - 1) * q
    lo = int(index)
    return ordered[lo] + (ordered[min(lo + 1, len(ordered) - 1)] - ordered[lo]) * (index - lo)

def summary(values):
    return {name: value / 1e6 for name, value in {
        'median_ms': statistics.median(values), 'p10_ms': quantile(values, .1),
        'p90_ms': quantile(values, .9), 'mean_ms': statistics.mean(values)}.items()}

def adjusted_table(result):
    baseline = result['summary']['baseline/bare']['median_ms']
    rows = [
        '## Wall time above the no-op Python baseline', '',
        f'No-op `python3 -c pass`: **{baseline:.3f} ms**. Subtract this median from each workload median; git is the mean of the three command medians.', '',
        '| Library | Single handler (ms) | Globals + 3 commands (ms) | Added structure (ms) |',
        '|---|---:|---:|---:|',
        '| No-op Python (after subtraction) | 0.000 | 0.000 | — |',
    ]
    for lib in LIBRARIES:
        grep = result['summary'][f'{lib}/grep']['median_ms'] - baseline
        git = statistics.mean(result['summary'][f'{lib}/{case}']['median_ms']
                              for case in ('commit', 'push', 'status')) - baseline
        rows.append(f'| {lib} | {grep:.3f} | {git:.3f} | {git - grep:+.3f} |')
    rows += ['', 'These are differences of medians, estimating incremental wall time. They still include the shared adapter script and dispatch glue. The empty-harness median minus the no-op Python median estimates that shared cost; this table subtracts only no-op Python.', '']
    return rows

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--rounds', type=int, default=150)
    parser.add_argument('--profile-rounds', type=int, default=40)
    parser.add_argument('--cpu', type=int)
    parser.add_argument('--output', type=Path, default=HERE / 'cli-bench-results')
    args = parser.parse_args()
    if args.cpu is not None:
        os.sched_setaffinity(0, {args.cpu})  # inherited by children
    envs = {lib: environment(lib) for lib in LIBRARIES + ['baseline']}
    provenance = {}
    for name, directory in CHECKOUTS.items():
        def git(*argv):
            return subprocess.check_output(['git', '-C', str(directory), *argv], text=True).strip()
        provenance[name] = {'path': str(directory), 'commit': git('rev-parse', 'HEAD'),
                            'branch': git('branch', '--show-current'),
                            'status': git('status', '--short')}
    for lib in LIBRARIES:
        _, origin, _ = invoke(command(lib, 'import', 'timed', []), envs[lib])
        provenance.setdefault(lib, {})['import_origin'] = origin.strip()
        expected_root = (SRC / ('docopt' if lib == 'docopt' else 'docopt-ng')) if lib.startswith('docopt') else CHECKOUTS.get(lib)
        if expected_root is not None:
            assert Path(origin.strip()).is_relative_to(expected_root), (lib, origin)
        for scenario, argv, expected in [*CASES.values(), *EXTRA_CHECKS]:
            _, out, err = invoke(command(lib, scenario, 'verify', argv), envs[lib])
            assert ast.literal_eval(out.strip()) == expected, (lib, scenario, argv, out, expected)
            assert not err, (lib, err)
        print(f'Validated {lib}: {origin.strip()}', flush=True)

    tasks = [(lib, case) for lib in LIBRARIES for case in CASES]
    tasks += [('baseline', 'harness'), ('baseline', 'bare')]
    samples = {f'{lib}/{case}': [] for lib, case in tasks}
    def execute(lib, case, mode='timed'):
        if case == 'bare':
            cmd = [sys.executable, '-c', 'pass']
        elif case == 'harness':
            cmd = command('baseline', 'grep', mode, [])
        else:
            scenario, argv, _ = CASES[case]
            cmd = command(lib, scenario, mode, argv)
        return invoke(cmd, envs[lib])
    rng = random.Random(20260909)
    for _ in range(5):
        rng.shuffle(tasks)
        for lib, case in tasks:
            _, out, err = execute(lib, case)
            assert not out and not err, (lib, case, out, err)
    print('Warmup complete; timing sequential fresh processes in randomized rounds.', flush=True)
    for round_number in range(args.rounds):
        rng.shuffle(tasks)
        for lib, case in tasks:
            ns, out, err = execute(lib, case)
            assert not out and not err, (lib, case, out, err)
            samples[f'{lib}/{case}'].append(ns)
        if (round_number + 1) % 25 == 0:
            print(f'Timed {round_number + 1}/{args.rounds} rounds', flush=True)
    profiles = {f'{lib}/{case}': [] for lib in LIBRARIES for case in CASES}
    profile_tasks = [(lib, case) for lib in LIBRARIES for case in CASES]
    for _ in range(args.profile_rounds):
        rng.shuffle(profile_tasks)
        for lib, case in profile_tasks:
            _, out, err = execute(lib, case, 'profile')
            assert not err, err
            profiles[f'{lib}/{case}'].append([int(x) for x in out.split()])
    result = {
        'timestamp_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'python': sys.version, 'executable': sys.executable, 'platform': platform.platform(),
        'affinity': sorted(os.sched_getaffinity(0)),
        'python_build': {k: sysconfig.get_config_var(k) for k in ('CONFIG_ARGS', 'PY_CFLAGS', 'Py_GIL_DISABLED')},
        'rounds': args.rounds, 'profile_rounds': args.profile_rounds,
        'provenance': provenance, 'cases': CASES,
        'samples_ns': samples, 'profiles_ns': profiles,
        'summary': {key: summary(values) for key, values in samples.items()},
    }
    args.output.with_suffix('.json').write_text(json.dumps(result, indent=2) + '\n')
    rows = ['# CLI parser wall-time benchmarks', '',
            f'Python {platform.python_version()}; {platform.platform()}; CPU affinity {result["affinity"]}.', '',
            f'{args.rounds} fresh processes per cell, sequential randomized rounds; five warmup rounds.',
            'Normal Python startup, warm filesystem/bytecode caches, no parser reuse. End-to-end wall time includes process launch, interpreter startup, imports, definitions, parser construction, first parse, dispatch, and shutdown.',
            'All callbacks return None and perform no application work. Ten correctness checks per library verify dispatch, values, defaults, zero/multiple files, and both verbose spellings.', '',
            *adjusted_table(result),
            '## Raw end-to-end wall time (before subtraction)', '',
            '| Library | Grep (ms) | Commit (ms) | Push (ms) | Status (ms) | Git mean of medians (ms) |',
            '|---|---:|---:|---:|---:|---:|']
    baseline = result['summary']['baseline/bare']['median_ms']
    rows.append('| No-op Python | ' + ' | '.join([f'{baseline:.3f}'] * 5) + ' |')
    for lib in LIBRARIES:
        vals = [result['summary'][f'{lib}/{case}']['median_ms'] for case in CASES]
        rows.append('| ' + lib + ' | ' + ' | '.join(f'{v:.3f}' for v in [*vals, statistics.mean(vals[1:])]) + ' |')
    rows += ['', 'Git registers all three commands on every invocation; the Git aggregate weights each command equally.', '',
             '| Baseline | Median (ms) |', '|---|---:|']
    for case in ('bare', 'harness'):
        rows.append(f'| {case} | {result["summary"][f"baseline/{case}"]["median_ms"]:.3f} |')
    rows += ['', 'Bare = `python3 -c pass`; harness = the same adapter script exiting before any third-party import.',
             'The primary comparison subtracts the no-op Python median. Raw timings are retained above for reference.', '',
             '## Raw end-to-end variability (10th–90th percentile, ms)', '',
             '| Library | Grep | Commit | Push | Status |', '|---|---:|---:|---:|---:|']
    for lib in LIBRARIES:
        cells = [result['summary'][f'{lib}/{case}'] for case in CASES]
        rows.append('| ' + lib + ' | ' + ' | '.join(f'{s["p10_ms"]:.3f}–{s["p90_ms"]:.3f}' for s in cells) + ' |')
    rows += ['', '## Phase diagnostics (separate fresh processes, median ms)', '',
             f'{args.profile_rounds} samples per library/case. First dispatch includes lazy compilation/imports; docopt constructs its grammar during this phase. These phases are diagnostic and their medians need not sum to end-to-end medians.', '',
             '| Library | Scenario | Import | Definition/setup | First parse + dispatch |', '|---|---|---:|---:|---:|']
    for lib in LIBRARIES:
        for case in ('grep', 'commit'):
            values = profiles[f'{lib}/{case}']
            medians = [statistics.median(v[i] for v in values) / 1e6 for i in range(3)]
            rows.append('| ' + lib + ' | ' + case + ' | ' + ' | '.join(f'{v:.3f}' for v in medians) + ' |')
    rows += ['', '## Inputs', '', 'Grep: pattern, zero-or-more files, `-v|--verbose`.',
             'Git globals: `--repo`, `--quiet`, `--color`. Command options: commit (`--message`, `--amend`, `--all`); push (`--remote`, `--branch`, `--force`); status (`--short`, `--verbose`, `--ignored`).', '']
    for case, (scenario, argv, _) in CASES.items():
        rows.append(f'- {case}: `{scenario} {" ".join(argv)}`')
    rows += ['', 'The locally available `docopt-ng` checkout is used as requested. All six adapters receive identical argument tokens. Fire uses a class for git globals and methods for commands. Argparse/docopt include explicit dispatch adapters because those libraries return parsed data. Appeal and Click retain their normal help defaults.', '',
             '## Local source provenance', '', '| Project | Branch | Commit | Import source |', '|---|---|---|---|']
    for name, item in provenance.items():
        rows.append(f'| {name} | {item.get("branch", "stdlib")} | {item.get("commit", "Python " + platform.python_version())} | {item.get("import_origin", item.get("path", ""))} |')
    rows += ['', 'Working-tree status at measurement start is saved in the JSON; revisions identify the checkouts, and any uncommitted files remain part of the measured source.', '',
             '## Reproduce', '', '```sh',
             f'{sys.executable} tools/cli_bench.py --rounds {args.rounds} --profile-rounds {args.profile_rounds}' + (f' --cpu {args.cpu}' if args.cpu is not None else ''),
             '```', '', 'The adjacent JSON contains every raw timing, exact argv, Python build flags, and checkout status.']
    args.output.with_suffix('.md').write_text('\n'.join(rows) + '\n')
    print('\n'.join(rows[:20]), flush=True)
    print(f'Saved {args.output}.json and {args.output}.md', flush=True)

if __name__ == '__main__':
    main()
