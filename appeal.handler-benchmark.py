#!/usr/bin/env python3
"""Compare generated source and composed closures for the handler experiment.

Run with the interpreter to measure:
    python3 appeal.handler-benchmark.py

No production Appeal imports or edits. Input descriptions are captured from
the hand-written handlers, outside the timed construction measurements.
"""

import importlib.util
import sys
import time


def experiment():
    path = __file__.rsplit('/', 1)[0] + '/appeal.handler-experiment.py'
    spec = importlib.util.spec_from_file_location('handler_experiment', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Description:
    def __init__(self):
        self.operations = []


class RecordedCall:
    def __init__(self, recorder, function, counts):
        self.recorder = recorder
        self.parent = recorder.current
        self.body = Description()
        recorder.record('call', function, self.body, counts=counts)

    def __enter__(self):
        self.recorder.current = self.body

    def __exit__(self, exc_type, exc_value, traceback):
        self.recorder.current = self.parent
        return False


class Recorder:
    "Capture the existing protocol, without adding another grammar."
    def __init__(self):
        self.descriptions = {}
        self.current = None

    def capture(self, handler):
        if handler not in self.descriptions:
            description = Description()
            self.descriptions[handler] = description
            previous = self.current
            self.current = description
            handler(self)
            self.current = previous
        return self.descriptions[handler]

    def record(self, method, *args, **kwargs):
        self.current.operations.append((method, args, kwargs))

    def call(self, function, *, counts):
        return RecordedCall(self, function, counts)

    def positional(self, name, handler, *, required=True):
        self.record('positional', name, self.capture(handler), required=required)

    def repeat(self, name, handler):
        self.record('repeat', name, self.capture(handler))

    def trailing_operand(self, name, handler, *, required=True):
        self.record('trailing_operand', name, self.capture(handler), required=required)

    def map_option(self, name, spellings, handler):
        self.record('map_option', name, spellings, self.capture(handler))

    def value(self, converter):
        self.record('value', converter)

    def literal(self, value):
        self.record('literal', value)


def operation_closure(method, args, kwargs):
    # Dispatch happens once, during construction. The resulting callbacks do
    # ordinary method calls: no getattr or instruction decoding at run time.
    if method == 'call':
        function, body = args
        counts = kwargs['counts']
        def operation(e):
            with e.call(function, counts=counts):
                body(e)
    elif method == 'positional':
        name, handler = args
        required = kwargs['required']
        def operation(e):
            e.positional(name, handler, required=required)
    elif method == 'repeat':
        name, handler = args
        def operation(e):
            e.repeat(name, handler)
    elif method == 'trailing_operand':
        name, handler = args
        required = kwargs['required']
        def operation(e):
            e.trailing_operand(name, handler, required=required)
    elif method == 'map_option':
        name, spellings, handler = args
        def operation(e):
            e.map_option(name, spellings, handler)
    elif method == 'value':
        converter, = args
        def operation(e):
            e.value(converter)
    elif method == 'literal':
        value, = args
        def operation(e):
            e.literal(value)
    else:
        raise ValueError(method)
    return operation


def compose(operations):
    def handler(e):
        for operation in operations:
            operation(e)
    return handler


def build_closures(roots):
    handlers = {}
    def build(description):
        if description not in handlers:
            operations = []
            for method, args, kwargs in description.operations:
                args = tuple(build(arg) if isinstance(arg, Description) else arg
                             for arg in args)
                operations.append(operation_closure(method, args, kwargs))
            handlers[description] = compose(tuple(operations))
        return handlers[description]
    return [build(root) for root in roots]


def source_text(roots):
    names = {}
    namespace = {}
    lines = []
    def binding(value):
        if isinstance(value, Description):
            return names[value]
        name = f'constant_{len(namespace)}'
        namespace[name] = value
        return name
    def discover(description):
        if description in names:
            return
        names[description] = f'handler_{len(names)}'
        for method, args, kwargs in description.operations:
            for arg in args:
                if isinstance(arg, Description):
                    discover(arg)
    for root in roots:
        discover(root)
    for description, name in names.items():
        lines.append(f'def {name}(e):')
        for method, args, kwargs in description.operations:
            if method == 'call':
                function, body = args
                lines.append(f'    with e.call({binding(function)}, counts={binding(kwargs["counts"])}):')
                lines.append(f'        {binding(body)}(e)')
                continue
            operands = [binding(arg) for arg in args]
            operands.extend(f'{key}={binding(value)}' for key, value in kwargs.items())
            lines.append(f'    e.{method}({", ".join(operands)})')
        if not description.operations:
            lines.append('    pass')
    return '\n'.join(lines) + '\n', namespace, [names[root] for root in roots]


def build_source(roots):
    source, namespace, names = source_text(roots)
    code = compile(source, '<appeal-handler-benchmark>', 'exec')
    exec(code, namespace)
    return [namespace[name] for name in names]


BUILDERS = {'closures': build_closures, 'source': build_source}


def fixture(module, case, count=1):
    original = getattr(module, 'handle_' + case)
    # Independent graphs approximate N independent commands. This does not
    # pretend to measure subcommand dispatch; this benchmark times call handlers.
    roots = [Recorder().capture(original) for _ in range(count)]
    argv = {'total': ['sample', '1', '2', '3', '-v'],
            'copy': ['a', '--output', 'log', '--bounds', '1', '2', '3', '4', 'dest']}
    return roots, original, argv[case]


def verify(module):
    for name in ('command', 'fetch', 'total', 'pairs', 'words', 'copy'):
        original = getattr(module, 'handle_' + name)
        roots = [Recorder().capture(original)]
        for builder in BUILDERS.values():
            rebuilt, = builder(roots)
            reference = module.Program(original)
            candidate = module.Program(rebuilt)
            assert candidate.usage() == reference.usage()
            prefixes = {
                'command': [[], ['--bounds', '1'], ['sample', '1', '2']],
                'fetch': [[], ['--timeout', '10']],
                'total': [[], ['sample', '1']],
                'pairs': [[], ['1'], ['1', '-v', '2']],
                'words': [[], ['a', '--bold']],
                'copy': [[], ['a'], ['a', '--output'], ['a', '--']],
            }[name]
            for words in prefixes:
                a, b = reference.complete(words), candidate.complete(words)
                assert (a.values, a.options) == (b.values, b.options)
    for case in ('total', 'copy'):
        roots, original, argv = fixture(module, case)
        for builder in BUILDERS.values():
            handler, = builder(roots)
            assert module.Program(handler).run(argv) == module.Program(original).run(argv)


def child(mode, case, count):
    module = experiment()
    roots, original, argv = fixture(module, case, count)
    if mode == 'baseline':
        return
    handlers = BUILDERS[mode](roots)
    programs = [module.Program(handler) for handler in handlers]
    programs[0].run(argv)


def main():
    import gc
    import json
    import platform
    import random
    import statistics
    import subprocess
    import timeit

    module = experiment()
    verify(module)
    rng = random.Random(20261013)
    results = {'python': sys.version, 'executable': sys.executable,
               'platform': platform.platform(), 'in_process_us': {}, 'process_ms': {}}

    def measure_jobs(jobs, output, scale, rounds=11):
        samples = {name: [] for name in jobs}
        loops = {}
        for name, job in jobs.items():
            # timeit disables cyclic GC; restore it explicitly for realistic
            # construction lifetimes, including generated function globals.
            timer = timeit.Timer(job, setup=gc.enable)
            number = 1
            while timer.timeit(number) < 0.025:
                number *= 2
            loops[name] = number
        for _ in range(rounds):
            order = list(jobs)
            rng.shuffle(order)
            for name in order:
                gc.collect()
                elapsed = timeit.Timer(jobs[name], setup=gc.enable).timeit(loops[name])
                samples[name].append(elapsed / loops[name] * scale)
        for name, values in samples.items():
            output[name] = {'median': statistics.median(values),
                            'min': min(values), 'max': max(values)}

    for case, count in (('total', 1), ('copy', 1), ('copy', 100)):
        roots, original, argv = fixture(module, case, count)
        jobs = {}
        for name, builder in BUILDERS.items():
            jobs[f'{case}/{count}/{name}/construct'] = lambda b=builder: b(roots)
            def discover(b=builder):
                return [module.Program(h) for h in b(roots)]
            jobs[f'{case}/{count}/{name}/construct+discover'] = discover
        measure_jobs(jobs, results['in_process_us'], 1e6)

    roots, original, argv = fixture(module, 'copy')
    jobs = {}
    for name, handler in [('handwritten', original)] + [
            (name, builder(roots)[0]) for name, builder in BUILDERS.items()]:
        program = module.Program(handler)
        jobs[f'copy/{name}/parse+execute'] = lambda p=program: p.run(argv)
        jobs[f'copy/{name}/usage'] = program.usage
        jobs[f'copy/{name}/completion'] = lambda p=program: p.complete(['a'])
    measure_jobs(jobs, results['in_process_us'], 1e6)

    # Fresh processes, warm filesystem caches. Include interpreter and common
    # harness baselines. Subtracting medians is an estimate, not perfect isolation.
    commands = {'python-noop': [sys.executable, '-c', 'pass']}
    for count in (1, 100):
        for mode in ('baseline', 'closures', 'source'):
            commands[f'copy/{count}/{mode}'] = [sys.executable, __file__, '--child',
                                               mode, 'copy', str(count)]
    samples = {name: [] for name in commands}
    for command in commands.values():
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
    for _ in range(41):
        order = list(commands)
        rng.shuffle(order)
        for name in order:
            started = time.perf_counter()
            subprocess.run(commands[name], check=True, stdout=subprocess.DEVNULL)
            samples[name].append((time.perf_counter() - started) * 1000)
    for name, values in samples.items():
        quartiles = statistics.quantiles(values, n=4)
        results['process_ms'][name] = {'median': statistics.median(values),
                                       'q1': quartiles[0], 'q3': quartiles[2]}
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    if sys.argv[1:2] == ['--child']:
        child(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    else:
        main()
