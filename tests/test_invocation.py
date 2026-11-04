"""Python binding semantics, independent of command-line operand parsing."""

import functools
import math
import sys
import unittest

from big import test
from big.builtin import load
load('appeal')

from appeal import backend, converters
import appeal
from appeal import frontend


def observe(function):
    @functools.wraps(function)
    def observed(*args, **kwargs):
        observed.calls.append((args, kwargs))
        return function(*args, **kwargs)
    observed.calls = []
    return observed


class InvocationTests(unittest.TestCase):
    def test_shared_option_work_belongs_to_its_era_not_its_scanner(self):
        for base in (appeal.Option, appeal.MultiOption):
            events = []
            class Record(base):
                def __init__(self, default=None):
                    events.append('construct')
                def option(self, name):
                    events.append(('option', name))
                    self.name = name
                def __call__(self):
                    events.append('finalize')
                    return self.name
            app = appeal.Appeal(name='tool', default_mappings=None)
            @app.precommand(immediate=True, share=True)
            def early(*, help=False):
                events.append(('help', help))
                if help:
                    raise SystemExit(0)
            @app.precommand()
            def ordinary(*, record: Record = None):
                events.append(('ordinary', record))
            with self.subTest(base=base):
                with self.assertRaises(SystemExit):
                    app.process(['--record', 'a', '--help', '--unknown'])
                self.assertEqual(events, [('help', True)])
                events.clear()
                with self.assertRaises(appeal.UsageError):
                    app.process(['--record', 'a', '--unknown'])
                self.assertEqual(events, [('help', False)])
                events.clear()
                app.process(['--record', 'a', '--record', 'b'])
                self.assertEqual(events[0], ('help', False))
                self.assertEqual([e for e in events if isinstance(e, tuple)],
                                 [('help', False), ('option', 'a'), ('option', 'b'),
                                  ('ordinary', 'b')])
                self.assertEqual(events.count('construct'), 2 if base is appeal.Option else 1)
                self.assertEqual(events.count('finalize'), 1)

    def test_shared_leaf_conversions_wait_for_their_own_era(self):
        events = []
        def number(text):
            events.append(('number', text))
            return int(text)
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand(immediate=True, share=True)
        def early(*, help=False):
            events.append(('help', help))
            if help:
                raise SystemExit(0)
        @app.precommand()
        def ordinary(*, n: number = 0):
            events.append(('ordinary', n))
        with self.assertRaises(SystemExit):
            app.process(['-n', 'bad', '--help'])
        self.assertEqual(events, [('help', True)])
        events.clear()
        with self.assertRaises(appeal.UsageError):
            app.process(['-n', 'bad', '-n', '3'])
        self.assertEqual(events, [('help', False), ('number', 'bad')])
        events.clear()
        app.process(['-n', '2', '-n', '3'])
        self.assertEqual(events, [('help', False), ('number', '2'),
                                  ('number', '3'), ('ordinary', 3)])

    def test_explicit_option_replaces_configured_occurrence(self):
        events = []
        def connection(host='localhost', *, timeout=0):
            events.append((host, timeout))
            return host, timeout
        app = appeal.Appeal(default_mappings=None)
        @app.command()
        def command(*, conn: connection = None):
            return conn
        for configured in ({'host': 'configured', 'timeout': 9},
                           {'host': 'configured', 'unknown': 'discarded'}, None):
            app.config = {'command': {'conn': configured}}
            self.assertEqual(app.process(['command', '--conn', '--timeout', '5']),
                             ('localhost', 5))
        app.config = {'command': {'conn': {'host': 'configured', 'timeout': 9}}}
        self.assertEqual(app.process(['command']), ('configured', 9))
        self.assertEqual(app.process(['command', '--conn']), ('localhost', 0))
        self.assertEqual(app.process(['command', '--conn', 'foo', '--conn', 'bar', '--timeout', '5']),
                         ('bar', 5))
        with self.assertRaises(appeal.UsageError):
            app.process(['command', '--timeout', '5'])
        self.assertNotIn('--timeout', app.complete(['command'], '--'))
        self.assertIn('--timeout', app.complete(['command', '--conn'], '--'))

    def test_replaced_option_does_not_inherit_required_inputs_or_repetition(self):
        def required(host, *, timeout=0):
            return host, timeout
        app = appeal.Appeal(config={'command': {'conn': {'host': 'configured'}}},
                            default_mappings=None)
        @app.command()
        def command(*, conn: required = None):
            return conn
        with self.assertRaises(appeal.UsageError):
            app.process(['command', '--conn'])
        def connection(*hosts, timeout=0):
            return hosts, timeout
        other = appeal.Appeal(config={'command': {'conn': {'hosts': ['configured'], 'timeout': 9}}},
                              default_mappings=None)
        @other.command()
        def command(*, conn: connection = None):
            return conn
        self.assertEqual(other.process(['command']), (('configured',), 9))
        self.assertEqual(other.process(['command', '--conn', '--timeout', '5']), ((), 5))
        self.assertEqual(other.process(['command', '--conn', 'new']), (('new',), 0))

    def test_configured_args_append_without_shifting_named_operands(self):
        values = {'a': '1', 'b': '2', 'c': '3', 'args': ['4', '5', '6']}
        app = appeal.Appeal(config={'command': values}, default_mappings=None)
        @app.command()
        def command(a, b, c, *args):
            return a, b, c, args
        for argv, expected in (([], ('1', '2', '3', ('4', '5', '6'))),
                               (['x', 'y'], ('x', 'y', '3', ('4', '5', '6'))),
                               (['x', 'y', 'z', 'w'], ('x', 'y', 'z', ('4', '5', '6', 'w')))):
            with self.subTest(argv=argv):
                self.assertEqual(app.process(['command', *argv]), expected)
                self.assertEqual(app.process(['command', *argv]), expected)
        self.assertEqual(values['args'], ['4', '5', '6'])

    def test_configured_repeated_converters_keep_separate_option_ownership(self):
        calls = []
        def item(name, *, token: str):
            calls.append((name, token))
            return name, token
        config = {'command': {'items': [{'name': 'old', 'token': 'configured'}]}}
        app = appeal.Appeal(config=config, default_mappings=None)
        @app.command()
        def command(*items: item):
            return items
        self.assertEqual(app.process(['command', '--token', 'new-token', 'new']),
                         (('old', 'configured'), ('new', 'new-token')))
        self.assertEqual(calls, [('old', 'configured'), ('new', 'new-token')])
        with self.assertRaises(appeal.UsageError):
            app.process(['command', 'new'])

    def test_configured_args_do_not_take_reserved_trailing_operands(self):
        def sources(*paths):
            return paths
        app = appeal.Appeal(config={'copy': {'src': {'paths': ['configured']}}},
                            default_mappings=None)
        @app.command()
        def copy(src: sources, destination, mode='normal'):
            return src, destination, mode
        self.assertEqual(app.process(['copy', 'A']), (('configured',), 'A', 'normal'))
        self.assertEqual(app.process(['copy', 'A', 'B', 'C']),
                         (('configured', 'A'), 'B', 'C'))

    def test_configured_typed_args_and_invalid_collections(self):
        app = appeal.Appeal(default_mappings=None)
        @app.command()
        def command(*numbers: int):
            return numbers
        app.config = {'command': {'numbers': [1, 2]}}
        self.assertEqual(app.process(['command', '3']), (1, 2, 3))
        for invalid in ('123', {'value': 1}, None):
            app.config = {'command': {'numbers': invalid}}
            with self.subTest(invalid=invalid), self.assertRaises(appeal.DataError):
                app.process(['command'])
        app.config = {'command': {'numbers': ['bad']}}
        with self.assertRaises(appeal.DataError) as caught:
            app.process(['command', '3'])
        self.assertIn('numbers[0]', str(caught.exception))

    def test_completion_cannot_escape_required_subcommand(self):
        for optional in (False, True):
            for repeat in (False, True):
                app = appeal.Appeal(name='tool', repeat=True, default_mappings=None)
                calls = []
                @app.command()
                def done():
                    calls.append('done')
                @app.command()
                def db():
                    calls.append('db')
                group = app.command('db', repeat=repeat)
                @group.command()
                def read():
                    calls.append('read')
                @group.command()
                def write():
                    calls.append('write')
                if optional:
                    group.default()(lambda *words: None)
                def candidates(words, prefix=''):
                    return [name for name in app.complete(words, prefix) if name != 'help']
                with self.subTest(optional=optional, repeat=repeat):
                    before = ['db', 'done', 'read', 'write'] if optional else ['read', 'write']
                    self.assertEqual(candidates(['db']), before)
                    self.assertEqual(candidates(['db'], 'd'), ['db', 'done'] if optional else [])
                    after = ['db', 'done', 'read', 'write'] if repeat else ['db', 'done']
                    self.assertEqual(candidates(['db', 'read']), after)
                    self.assertEqual(candidates(['db', 'read', 'done']), ['db', 'done'])
                    # A newly entered occurrence owes its own required child.
                    self.assertEqual(candidates(['db', 'read', 'db']), before)
                    if not optional:
                        self.assertEqual(candidates(['db', 'done']), [])
                        with self.assertRaises(appeal.UsageError):
                            app.process(['db', 'done'])
                    self.assertEqual(calls, [])

    def test_completion_allocates_repetition_and_trailing_parameters(self):
        import os
        import runpy
        prototype = runpy.run_path(os.path.join(
            os.path.dirname(os.path.dirname(appeal.__file__)),
            'appeal.handler2-experiment.py'))
        events = []
        def value(name):
            def convert(text):
                events.append(text)
                return text
            convert.completions = lambda prefix: (name,)
            return convert
        source, first, second = map(value, ('source', 'first', 'second'))
        scalar = prototype['scalar']
        for pairs, repeated_pairs in ((False, False), (True, False),
                                      (False, True), (True, True)):
            def pair(a: first, b: second):
                events.append('pair')
                return a, b
            def source_pair(a: source, b: source):
                events.append('source pair')
                return a, b
            def handle_source_pair(e):
                with e.build(source_pair):
                    e.positional('a', scalar(source, 'source'))
                    e.positional('b', scalar(source, 'source'))
                    return e()
            source_converter = source_pair if repeated_pairs else source
            source_handler = handle_source_pair if repeated_pairs else scalar(source, 'source')
            def sources(*paths: source_converter):
                events.append('sources')
                return paths
            def repeated(e):
                with e.build(sources):
                    while e.var_positional():
                        e.positional('*paths', source_handler, required=False)
                    return e()
            def handle_pair(e):
                with e.build(pair):
                    e.positional('a', scalar(first, 'first'))
                    e.positional('b', scalar(second, 'second'))
                    return e()
            if pairs:
                def copy(src: sources, tail: pair = None, *, tag=''):
                    events.append('copy')
                def handler(e):
                    with e.build(copy):
                        e.option('tag', ('--tag',), scalar(str, 'tag'))
                        e.positional('src', repeated)
                        e.positional('tail', handle_pair, required=False)
                        return e()
            else:
                def copy(src: sources, destination: first, mode: second = 'normal', *, tag=''):
                    events.append('copy')
                def handler(e):
                    with e.build(copy):
                        e.option('tag', ('--tag',), scalar(str, 'tag'))
                        e.positional('src', repeated)
                        e.positional('destination', scalar(first, 'first'))
                        e.positional('mode', scalar(second, 'second'), required=False)
                        return e()
            app = appeal.Appeal(default_mappings=None)
            app.command('copy')(copy)
            reference = prototype['Program'](handler)
            for count in range(8):
                for prefix in ('', 's', 'f'):
                    for syntax in ('plain', 'dashdash', 'option'):
                        words = ['A'] * count
                        if syntax == 'dashdash':
                            words.insert(0, '--')
                        elif syntax == 'option':
                            words[count // 2:count // 2] = ['--tag', 'payload']
                        expected = sorted({name
                            for name in reference.complete(words, prefix)['names'].values()
                            if name.startswith(prefix)})
                        with self.subTest(pairs=pairs, repeated_pairs=repeated_pairs,
                                          words=words, prefix=prefix):
                            self.assertEqual(app.complete(['copy', *words], prefix), expected)
                            self.assertEqual(events, [])

    def test_completion_tracks_each_operand_of_repeated_triples(self):
        a = appeal.validate('alpha')
        b = appeal.validate('bravo')
        c = appeal.validate('charlie')
        def trio(first: a, second: b, third: c):
            return first, second, third
        app = appeal.Appeal(default_mappings=None)
        @app.command()
        def trios(*items: trio):
            return items
        words = ['alpha', 'bravo', 'charlie'] * 3
        for count in range(9):
            with self.subTest(count=count):
                self.assertEqual(app.complete(['trios', *words[:count]], ''),
                                 [words[count]])

    def test_repeated_counts_match_actual_parsing(self):
        def trio(a, b, c):
            return a, b, c
        def trios(*items: trio):
            return items
        def pair(a, b):
            return a, b
        def one_or_three(first, rest: pair = None):
            return first, rest
        def mixed(*items: one_or_three):
            return items
        def suffixed(items: trios, destination, mode='normal'):
            return items, destination, mode
        def row(name, *pairs: pair):
            return name, pairs
        def rows(*items: row):
            return items
        for function, beginning, deltas in (
            (trios, {0}, {3}), (mixed, {0}, {1, 3}),
            (suffixed, {1, 2}, {3}),
            (rows, {0, 1}, {2}),
        ):
            app = appeal.Appeal(default_mappings=None)
            app.command('go')(function)
            counts = app.command('go').plan.operand_counts
            self.assertEqual(counts.argument_counts, beginning)
            self.assertEqual(counts.var_positional_argument_counts, deltas)
            for n in range(25):
                with self.subTest(function=function.__name__, count=n):
                    if n in counts:
                        app.process(['go'] + ['x'] * n)
                    else:
                        with self.assertRaises(appeal.UsageError):
                            app.process(['go'] + ['x'] * n)
            description = app.schema('appeal', '1.0')['commands']['go']['operand_counts']
            self.assertEqual(description['argument_counts'], sorted(beginning))
            self.assertEqual(description['var_positional_argument_counts'], sorted(deltas))
            self.assertNotIn('unbounded_from', description)
        self.assertIn(999_999_999, frontend.build_plan(trios).operand_counts)
        self.assertNotIn(1_000_000_000, frontend.build_plan(trios).operand_counts)
        counts = frontend.build_plan(trios).operand_counts
        self.assertEqual(backend.count_list(counts.argument_counts,
                         deltas=counts.var_positional_argument_counts),
                         '0, 3, 6, 9, ... (repeating every 3)')

    def test_config_collapses_option_free_wrapper_chain(self):
        calls = []
        def wrapped(inner: int):
            calls.append(inner)
            return inner + 1
        def again(value: wrapped):
            return value * 2
        app = appeal.Appeal(default_mappings=None)
        @app.command()
        def command(count: again):
            return count
        app.config = {'command': {'count': 12}}
        self.assertEqual(app.process(['command']), 26)
        self.assertEqual(calls, [12])
        calls.clear()
        app.config = {'command': {'count': 'bad'}}
        self.assertEqual(app.process(['command', '20']), 42)
        self.assertEqual(calls, [20])
        for data in ({'count': {'value': {'inner': 12}}}, {'inner': 12}):
            app.config = {'command': data}
            with self.subTest(data=data), self.assertRaises(appeal.DataError):
                app.process(['command'])

    def test_config_keeps_sections_for_options_and_multiple_parameters(self):
        def wrapped(inner: int, *, scale: int = 1):
            return inner * scale
        def point(x: int, y: int):
            return x, y
        app = appeal.Appeal(default_mappings=None)
        @app.command()
        def command(count: wrapped, location: point):
            return count, location
        app.config = {'command': {'count': {'inner': 12, 'scale': 3},
                                  'location': {'x': 1, 'y': 2}}}
        self.assertEqual(app.process(['command']), (36, (1, 2)))
        self.assertEqual(app.process(['command', '5', '--scale', '4']), (20, (1, 2)))
        for key in ('count', 'location'):
            app.config = {'command': {key: 12}}
            with self.subTest(key=key), self.assertRaises(appeal.DataError):
                app.process(['command'])

    def test_completion_uses_repeated_option_owners_without_converting(self):
        calls = []
        def timeout(value):
            calls.append(('timeout', value))
            return int(value)
        def connection(host, *, timeout: timeout = 0):
            calls.append(('connection', host))
            return host, timeout
        def word(s, *, conn: connection = None):
            calls.append(('word', s))
            return s, conn
        def words(*items: word):
            calls.append(('words',))
            return items
        for named in (False, True):
            app = appeal.Appeal(default_mappings=None)
            (app.command() if named else app.precommand())(words)
            start = ['words'] if named else []
            for text, expected in (
                ('', False),
                ('--conn host', True),
                ('--conn host a', True),
                ('--conn host a b', False),
                ('a --conn host b', True),
                ('--conn host a --timeout 7', True),
                ('--conn one --timeout 3 a --conn two b', True),
                ('--conn host a --', False),
                ('--conn host a --timeout', False),
                ('--conn host a --timeout 7 b', False),
            ):
                with self.subTest(named=named, text=text):
                    result = app.complete(start + text.split(), '--ti')
                    self.assertEqual('--timeout' in result, expected)
                    self.assertEqual(calls, [])

    def test_repeated_option_ownership_matches_handler2(self):
        import os
        import runpy
        prototype = runpy.run_path(os.path.join(
            os.path.dirname(os.path.dirname(appeal.__file__)),
            'appeal.handler2-experiment.py'))
        def connection(host, *, timeout: int = 0):
            return host, timeout
        for pair, trailing, cases in (
            (False, False, (
                '--conn host --timeout 7 a b',
                'a --conn host --timeout 7 b',
                '--conn host a --timeout 7',
                '--conn host a --timeout 7 b',
                '--timeout 7 --conn host a',
                '--conn host a b --timeout 7',
                '--conn one a --timeout 7 --conn two b',
                '--conn one --timeout 3 --conn two --timeout 7 a',
                '--conn one --timeout bad --conn two a',
            )),
            (True, False, (
                '--conn host a --timeout 7 b c d',
                'a b --conn host c --timeout 7 d',
            )),
            (False, True, (
                '--conn host a dest --timeout 7',
                '--conn host a b dest --timeout 7',
            )),
        ):
            if pair:
                def word(s, t, *, conn: connection = None):
                    return s, t, conn
            else:
                def word(s, *, conn: connection = None):
                    return s, conn
            def repeated(*items: word):
                return items
            def target(items: repeated, destination):
                return items, destination
            app = appeal.Appeal(default_mappings=None)
            app.command('words')(target if trailing else repeated)
            reference = prototype['RepeatedOwnershipTests'].program(
                pair=pair, trailing=trailing)
            if not trailing:
                for text in ('', '--conn host', '--conn host a',
                             '--conn host a b', '--conn host a b c d'):
                    with self.subTest(completion=True, pair=pair, text=text):
                        expected = '--timeout' in reference.complete(text.split())['options']
                        actual = app.complete(['words', *text.split()], '--ti')
                        self.assertEqual('--timeout' in actual, expected)
            for text in cases:
                with self.subTest(pair=pair, trailing=trailing, text=text):
                    argv = text.split()
                    try:
                        expected = reference.run(argv)
                    except prototype['InputError']:
                        with self.assertRaises(appeal.UsageError):
                            app.process(['words', *argv])
                    else:
                        self.assertEqual(app.process(['words', *argv]), expected)

    def test_repeated_flags_four_positions(self):
        def word(text, *, bold=False):
            return text, bold
        app = appeal.Appeal(default_mappings=None)
        @app.command()
        def words(*items: word):
            return items
        for argv, bold in (
            ('--bold a b c', 0), ('a --bold b c', 1),
            ('a b --bold c', 2), ('a b c --bold', 2),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(app.process(['words', *argv.split()]),
                                 tuple((word, i == bold) for i, word in enumerate('abc')))

    def test_registration_templates_bind_independent_parser_state(self):
        from collections import deque
        from unittest.mock import patch

        def connection(host='localhost', *, timeout: int = 30):
            return host, timeout

        def command(conn: connection, *files: str, verbose=False):
            return conn, files, verbose

        plan = frontend.build_plan(command)
        compiled = backend.converter_for(plan)
        first, second = compiled(), compiled()
        one = backend.Engine(deque(), first)
        two = backend.Engine(deque(), second)
        templates = compiled.instructions
        first.register(one)
        second.register(two)
        self.assertIs(compiled.instructions, templates)
        self.assertEqual(len(one.stack), len(two.stack))
        for left, right in zip(one.stack, two.stack):
            self.assertIsNot(left, right)
            if isinstance(left, backend.RepeatInstruction):
                self.assertIsNot(left.items, right.items)
                for a, b in zip(left.items, right.items):
                    self.assertIs(a.owner, first)
                    self.assertIs(b.owner, second)
            else:
                self.assertIs(left.owner, first)
                self.assertIs(right.owner, second)

        conjured = {}
        with patch.object(backend.Engine, '__init__',
                          side_effect=AssertionError('no scratch parser')), \
             patch.object(backend.ArgumentInstruction, '__init__',
                          side_effect=AssertionError('no operand work')):
            handlers = backend.handlers_of(first, conjured)
        self.assertEqual(set(handlers), set(one.handlers))
        self.assertIs(handlers['--timeout'].target.conjured, conjured)

    def test_compiled_converters_call_through_their_plans(self):
        class Point:
            def __init__(self, x: int, y: int):
                self.coordinates = x, y

        def segment(start: Point, end: Point):
            return start.coordinates, end.coordinates

        app = appeal.Appeal(default_mappings=None)

        @app.command()
        def draw(line: segment):
            return line

        plan = app.command('draw').plan
        classes = backend.build_converters([plan])
        for compiled in classes.values():
            self.assertFalse(hasattr(compiled, 'converter'))
            self.assertFalse(hasattr(compiled, 'fixup_converters'))
            self.assertFalse(hasattr(compiled, '_fixup_children'))
            self.assertIs(compiled().invocation.plan, compiled.plan)

        self.assertEqual(app.process(['draw', '1', '2', '3', '4']),
                         ((1, 2), (3, 4)))
        self.assertEqual(app.process(['draw', '5', '6', '7', '8']),
                         ((5, 6), (7, 8)))

    def test_plan_construction_context_sharing_and_child_declarations(self):
        def point(x: int, y: int):
            return x, y

        def line(start: point, end: point):
            return start, end

        construction = frontend.PlanConstructionContext()
        inside = construction.within(line)
        self.assertIs(inside.memo, construction.memo)
        self.assertIs(inside.decorations, construction.decorations)
        self.assertEqual(construction.stack, ())
        self.assertEqual(inside.stack, (line,))
        shared = inside.plan(point)
        self.assertIs(inside.under(None).plan(point), shared)

        declarations = {'x': {'usage': 'coordinate'}}
        specific = inside.under(declarations)
        self.assertIsNot(specific.memo, inside.memo)
        self.assertIs(specific.overlay, declarations)
        changed = specific.plan(point)
        self.assertIsNot(changed, shared)
        self.assertEqual(changed.slots[0].usage_name, 'coordinate')
        self.assertEqual(shared.slots[0].usage_name, 'x')
        with self.assertRaisesRegex(appeal.ConfigurationError, 'converter cycle'):
            inside.within(line)

    def test_signature_construction_consumes_declarations_without_copying_context(self):
        from unittest.mock import patch

        def pair(value: int, other: int, *, mode='plain'):
            return value, other, mode

        def command(p: pair, *, verbose=False, **extras):
            return p, verbose, extras

        app = appeal.Appeal(default_mappings=None)
        app.option('mode', '--mode', restriction='hidden')(pair)
        app.option('p.mode', '--style', config='style_setting')(command)
        app.argument('p.value', usage='number')(command)
        app.argument('p.mode', doc='Parent choice.')(command)
        app.option('tag', '--tag', annotation=int, default=0)(command)
        app.command()(command)

        contexts = {}
        read_declarations = frontend.SignaturePlan.read_declarations

        def record(plan, context, callable):
            contexts[callable] = context
            read_declarations(plan, context, callable)

        with patch.object(frontend.SignaturePlan, 'read_declarations', record):
            result = app.process(['command', '7', '8', '--style', 'blue', '--tag', '11'])
        self.assertEqual(result, ((7, 8, 'blue'), False, {'tag': 11}))
        for callable in (command, pair):
            context = contexts[callable]
            self.assertIsInstance(context.construction, frontend.PlanConstructionContext)
            self.assertIs(context.construction.decorations, app._decorations)
            self.assertFalse(hasattr(context, 'memo'))
            self.assertFalse(hasattr(context, 'decorations'))
            self.assertEqual(context.option_declarations, {})
            self.assertEqual(context.usage_names, {})
            self.assertEqual(context.child_declarations, {})

        plan = app.command('command').plan
        child = plan.slots[0].child
        self.assertEqual(child.slots[0].usage_name, 'number')
        self.assertEqual(child.doc_overrides, {'mode': 'Parent choice.'})
        self.assertEqual(child.doc_overlaid, frozenset({'mode'}))
        option = child.options_by_config_key['style_setting']
        self.assertEqual(option.strings, ('--style',))
        self.assertIsNone(option.restriction)
        self.assertEqual(plan.var_keyword, 'extras')

    def test_signature_is_read_once_across_plans_and_apps(self):
        from unittest.mock import patch

        def point(x: int, y: int):
            return x, y

        def line(start: point, end: point):
            return start, end

        with patch.object(frontend, 'read_signature',
                          wraps=frontend.read_signature) as read:
            for unused in range(2):
                app = appeal.Appeal(default_mappings=None)
                app.command()(line)
                self.assertEqual(app.process(['line', '1', '2', '3', '4']),
                                 ((1, 2), (3, 4)))
            self.assertEqual(sum(call[0][0] is point for call in read.call_args_list), 1)
            self.assertEqual(sum(call[0][0] is line for call in read.call_args_list), 1)

    def test_signature_cache_covers_callable_instances_classes_and_fallbacks(self):
        from functools import partial
        from unittest.mock import patch

        class Constructor:
            def __init__(self, value: int):
                self.value = value

        class Callable:
            def __call__(self, value: int):
                return value

        class Empty:
            pass

        def function(first, second):
            return first, second

        for callable, parameters in ((Constructor, ['value']),
                                     (Callable(), ['value']), (Empty, []),
                                     (partial(function, 1), ['second'])):
            with self.subTest(callable=callable):
                with patch.object(frontend, 'read_signature',
                                  wraps=frontend.read_signature) as read:
                    sig = frontend.signature(callable)
                    self.assertIs(frontend.signature(callable), sig)
                    self.assertEqual(list(sig.parameters), parameters)
                    read.assert_called_once_with(callable)

    def test_signature_cache_keeps_bound_and_unbound_calls_distinct(self):
        from functools import wraps

        class Receiver:
            def method(self, value: int):
                return value

            @wraps(method)
            def wrapped(self, *args, **kwargs):
                return self.method(*args, **kwargs)

        receiver = Receiver()
        for unbound, bound in ((Receiver.method, receiver.method),
                               (Receiver.wrapped, receiver.wrapped)):
            with self.subTest(method=unbound):
                whole = frontend.signature(unbound)
                supplied = frontend.signature(bound)
                self.assertEqual(list(whole.parameters), ['self', 'value'])
                self.assertEqual(list(supplied.parameters), ['value'])
                self.assertIs(frontend.signature(unbound), whole)
                self.assertIs(frontend.signature(bound), supplied)
                self.assertIs(supplied.parameters['value'].annotation, int)

    def test_signature_cache_uses_callable_identity_not_equality(self):
        import inspect

        class Callable:
            __hash__ = None

            def __init__(self, name):
                self.__signature__ = inspect.Signature([
                    inspect.Parameter(name, inspect.Parameter.POSITIONAL_OR_KEYWORD)])

            def __eq__(self, other):
                raise AssertionError('Signature caching must not compare callables')

            def __call__(self, value):
                return value

        first, second = Callable('first'), Callable('second')
        for callable, name in ((first, 'first'), (second, 'second')):
            sig = frontend.signature(callable)
            self.assertEqual(list(sig.parameters), [name])
            self.assertIs(frontend.signature(callable), sig)

    def test_signature_cache_preserves_first_successful_read(self):
        import inspect

        def command(value: int = 3):
            return value

        sig = frontend.signature(command)
        command.__annotations__ = {'value': str}
        command.__defaults__ = ('changed',)
        command.__signature__ = inspect.Signature()
        self.assertIs(frontend.signature(command), sig)
        self.assertIs(sig.parameters['value'].annotation, int)
        self.assertEqual(sig.parameters['value'].default, 3)

    def test_signature_cache_keeps_declarations_out_of_shared_signature(self):
        def command(*, value: int = 3):
            return value

        for spelling in ('--first', '--second'):
            app = appeal.Appeal(default_mappings=None)
            app.option('value', spelling, annotation=str)(command)
            app.command()(command)
            self.assertEqual(app.process(['command', spelling, 'text']), 'text')
        sig = frontend.signature(command)
        self.assertIs(sig.parameters['value'].annotation, int)
        self.assertEqual(sig.parameters['value'].default, 3)

    def test_core_modules_are_eager_and_implementation_names_stay_on_them(self):
        import os
        import subprocess
        # A fresh interpreter distinguishes eager imports from modules loaded
        # by earlier tests, including readers and help rendering.
        source = '''
import sys
import appeal
for name in ('frontend', 'backend', 'converters'):
    assert vars(appeal)[name] is sys.modules['appeal.' + name]
for name in ('ParseState', 'EraState', 'StagedCall', 'ConfigSection',
             'Invocation', 'Converter', 'Decorations', 'IteratorContext',
             'iterator_context', 'converter_for', 'build_converters', 'execute'):
    assert name not in vars(appeal), name
    assert '_' + name not in vars(appeal), name
for name in ('ParseState', 'EraState', 'StagedCall', 'ConfigSection'):
    cls = getattr(appeal.backend, name)
    assert cls.__module__ == 'appeal.backend'
    assert not hasattr(appeal.backend, '_' + name)
assert appeal.Option is appeal.converters.Option
assert appeal.MultiOption is appeal.converters.MultiOption
assert appeal.Validator is appeal.converters.Validator
assert appeal.validate_range is appeal.converters.validate_range
assert appeal.is_option is appeal.converters.is_option
assert appeal.is_multioption is appeal.converters.is_multioption
assert appeal.default_options is appeal.frontend.default_options
assert appeal.build_plan is appeal.frontend.build_plan
if sys.version_info >= (3, 7):
    for name in ('appeal.presentation', 'appeal.completion', 'appeal.load',
                 'appeal.schema', 'appeal.mcp', 'inspect', 'big.markdown'):
        assert name not in sys.modules, name
'''
        subprocess.run([sys.executable, '-c', source], check=True,
                       cwd=os.path.dirname(os.path.dirname(appeal.__file__)))

    def test_short_option_equals_is_literal_input(self):
        app = appeal.Appeal(default_mappings=None)

        @app.command()
        def text(*, value: str = ''):
            return value

        @app.command()
        def number(*, value: int = 0):
            return value

        for words in (['-v=3'], ['-v', '=3']):
            self.assertEqual(app.process(['text'] + words), '=3')
            with self.assertRaises(appeal.UsageError):
                app.process(['number'] + words)
        for words in (['-v3'], ['-v', '3'], ['--value=3']):
            self.assertEqual(app.process(['number'] + words), 3)

    def test_sequence_layout_is_lazy_and_reused_across_rows(self):
        from appeal.load import read_iterable

        def point(x: int, y: int = 9):
            return x, y

        plan = frontend.build_plan(point)
        self.assertIsNone(plan._sequence_layout)
        self.assertEqual(read_iterable(plan, [['1'], ['2', '3']]),
                         [(1, 9), (2, 3)])
        layout = plan.sequence_layout
        slots, trailing, required_after = layout
        self.assertEqual(slots, tuple(plan.slots))
        self.assertEqual(trailing, ())
        self.assertEqual(required_after, (1, 0, 0))
        self.assertEqual(read_iterable(plan, [['4']]), [(4, 9)])
        self.assertIs(plan.sequence_layout, layout)

        clone = plan.clone()
        self.assertIsNone(clone._sequence_layout)
        self.assertIsNot(clone.sequence_layout, layout)
        for original, copied in zip(slots, clone.sequence_layout[0]):
            self.assertIsNot(original, copied)
        self.assertEqual(read_iterable(clone, [['5']]), [(5, 9)])

    def test_command_phases_use_selected_child_without_rebuilding_table(self):
        from unittest.mock import patch
        def empty():
            pass
        def with_argument(value: int):
            return value
        for function in (empty, with_argument):
            with self.subTest(function=function.__name__):
                app = appeal.Appeal(name='tool')
                app.command('chosen-name')(function)
                app._compile_all()
                child = app._children['chosen-name']
                plan = child.plan
                help_plan = child._help_plan()
                with patch.object(app, '_table', side_effect=AssertionError(
                        'must not rediscover the selected command')):
                    phases = child._command_eras()
                self.assertEqual([phase.kind for phase in phases],
                                 ['command', 'help'] if function is empty
                                 else ['command', 'help', 'aoo'])
                for phase in phases:
                    self.assertEqual(phase.word, 'chosen-name')
                    self.assertIs(phase.callable, function)
                self.assertIs(phases[1].plan, help_plan)
                self.assertIs(phases[0 if function is empty else -1].plan, plan)

    def test_staged_execution_runs_once_and_preserves_kind_specific_results(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from appeal import backend
        def command():
            pass
        plan = frontend.build_plan(command)
        node = SimpleNamespace(root=SimpleNamespace(wrapper=appeal.default_wrapper), plan=plan, _children={
            'command': SimpleNamespace(_node_restriction=None)})
        for kind, entries in (('era', [(None, None)]), ('default', [(None, None)]),
                              ('help', []), ('command', [(command, None)])):
            with self.subTest(kind=kind):
                parser = SimpleNamespace(
                    root=backend.converter_for(plan)(), invoked=[],
                    execute=Mock(return_value='result'))
                call = backend.StagedCall(kind, node, parser,
                                          word='command', callable=command)
                holder = SimpleNamespace(instances=[])
                self.assertEqual(call.execute(holder, {}), 'result')
                parser.execute.assert_called_once_with()
                self.assertEqual(holder.instances, entries)
                with self.assertRaises(AssertionError):
                    call.execute(holder, {})
                parser.execute.assert_called_once_with()

                error = appeal.UsageError('failed')
                error.usage = object()
                original_usage = error.usage
                parser.execute = Mock(side_effect=error)
                call = backend.StagedCall(kind, node, parser,
                                          word='command', callable=command)
                holder.instances.clear()
                with patch.object(error, '_resolve') as resolve:
                    with self.assertRaises(appeal.UsageError) as raised:
                        call.execute(holder, {})
                    if kind == 'help':
                        resolve.assert_not_called()
                    else:
                        resolve.assert_called_once_with(plan)
                self.assertIs(raised.exception, error)
                self.assertIs(error.usage, original_usage)
                parser.execute.assert_called_once_with()
                self.assertEqual(holder.instances, [])

    def test_staged_call_captures_phase_policy_from_its_parser(self):
        from _collections import deque
        from appeal import backend
        def command():
            pass
        plan = frontend.build_plan(command)
        for immediate in (False, True):
            plan.immediate = immediate
            parser = backend.Engine(deque(), backend.converter_for(plan)())
            for kind, expected in (('era', immediate), ('help', True),
                                   ('command', False), ('default', False)):
                with self.subTest(immediate=immediate, kind=kind):
                    call = backend.StagedCall(kind, None, parser)
                    self.assertIs(call.parser, parser)
                    self.assertEqual(call.immediate, expected)
                    # This call's phase policy is fixed when it is staged.
                    plan.immediate = not immediate
                    self.assertEqual(call.immediate, expected)
                    plan.immediate = immediate

    def test_e07_config_destinations_are_resolved_once(self):
        from unittest.mock import patch
        app = appeal.Appeal(name='tool', default_mappings=None,
                            config={'count': 3})
        @app.precommand()
        def command(*, count: int = 0):
            return count
        resolve = backend.ConfigSection.from_mapping
        with patch.object(backend.ConfigSection, 'from_mapping', wraps=resolve) as spy:
            self.assertEqual(app.process([]), 3)
        self.assertEqual(spy.call_count, 1)

    def test_e07_nested_resolution_is_retained_and_overrides_stay_lazy(self):
        from unittest.mock import patch
        class CountedMapping(dict):
            reads = 0
            def items(self):
                self.reads += 1
                return super().items()
        converted = []
        invalid = object()
        def port(value):
            converted.append(value)
            if value is invalid:
                raise ValueError('invalid configured port')
            return int(value)
        def connection(*, port: port = 80):
            return port
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def command(connection: connection):
            return connection

        for raw, argv, expected in ((5432, [], 5432),
                                    (invalid, ['--port', '7000'], 7000)):
            with self.subTest(argv=argv):
                section = CountedMapping(port=raw)
                app.config = {'connection': section}
                converted.clear()
                resolve = backend.ConfigSection.from_mapping
                with patch.object(backend.ConfigSection, 'from_mapping',
                                  wraps=resolve) as spy:
                    self.assertEqual(app.process(argv), expected)
                self.assertEqual(spy.call_count, 1)
                self.assertEqual(section.reads, 1)
                self.assertEqual(converted, ['7000'] if argv else [5432])

    def test_following_phase_owns_options_recognized_early(self):
        seen = []
        def point(x: int, y: int):
            seen.append(('point', x, y))
            return x, y
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def first(name):
            seen.append(('first', name))
        @app.precommand()
        def second(*, spot: point = None):
            seen.append(('second', spot))
            return spot

        argv = ['--spot', '1', '2', 'name']
        app._scan_node(backend.ParseState(argv), top=True)
        self.assertEqual(seen, [])
        self.assertEqual(app.process(argv), (1, 2))
        self.assertCountEqual(seen, [('first', 'name'), ('point', 1, 2),
                                     ('second', (1, 2))])
        self.assertLess(seen.index(('first', 'name')),
                        seen.index(('second', (1, 2))))
        seen.clear()
        self.assertIsNone(app.process(['another']))
        self.assertEqual(seen, [('first', 'another'), ('second', None)])

    def test_deferred_steps_preserve_order_and_error_barrier(self):
        seen = []
        halt_early = False
        halt_deferred = False
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def first():
            seen.append('first')
            if halt_deferred:
                raise SystemExit(8)
        @app.precommand(immediate=True)
        def early():
            seen.append('early')
            if halt_early:
                raise SystemExit(7)
        @app.precommand()
        def second():
            seen.append('second')
        @app.precommand(immediate=True)
        def later():
            seen.append('later')
        @app.command()
        def work():
            seen.append('work')

        app.process(['work'])
        self.assertEqual(seen, ['early', 'later', 'first', 'second', 'work'])
        seen.clear()
        with self.assertRaises(appeal.UsageError):
            app.process(['unknown-command'])
        self.assertEqual(seen, ['early', 'later'])
        seen.clear()
        halt_early = True
        with self.assertRaises(SystemExit) as caught:
            app.process(['unknown-command'])
        self.assertEqual(caught.exception.code, 7)
        self.assertEqual(seen, ['early'])
        seen.clear()
        halt_early = False
        halt_deferred = True
        with self.assertRaises(SystemExit) as caught:
            app.process(['work'])
        self.assertEqual(caught.exception.code, 8)
        self.assertEqual(seen, ['early', 'later', 'first'])

    def test_option_classifiers_are_requested_only_for_ambiguous_tokens(self):
        calls = []
        def get_classifiers():
            calls.append(True)
            return {'1', '2'}, set(), set()
        for token, expected in (('value', False), ('-', False), ('--', False),
                                ('--value', True), ('-v', True)):
            self.assertEqual(backend.is_option_token(token, get_classifiers), expected)
        self.assertEqual(calls, [])
        self.assertTrue(backend.is_option_token('-12', get_classifiers))
        self.assertFalse(backend.is_option_token('-3', get_classifiers))
        self.assertTrue(backend.is_option_token('-3x', get_classifiers))
        self.assertEqual(len(calls), 3)

    def test_option_finalizes_only_after_all_occurrences(self):
        for base in (appeal.Option, appeal.MultiOption):
            for count in (1, 2, 3):
                with self.subTest(base=base.__name__, count=count):
                    events = []
                    class Record(base):
                        def __init__(self, default):
                            events.append('init')
                        def option(self, value: int):
                            events.append(('option', value))
                            self.value = value
                        def __call__(self):
                            events.append('call')
                            return self.value
                    app = appeal.Appeal(name='tool', default_mappings=None)
                    @app.precommand()
                    def command(*, record: Record = None):
                        return record
                    argv = []
                    expected = []
                    for value in range(count):
                        argv.extend(('--record', str(value)))
                        if base is appeal.Option or value == 0:
                            expected.append('init')
                        expected.append(('option', value))
                    expected.append('call')
                    self.assertEqual(app.process(argv), count - 1)
                    self.assertEqual(events, expected)

    def test_later_nested_option_does_not_hide_an_unrelated_error(self):
        for base in (appeal.Option, appeal.MultiOption):
            with self.subTest(base=base.__name__):
                class Record(base):
                    def option(self, name, *, label=None):
                        self.value = name, label
                    def __call__(self):
                        return self.value
                app = appeal.Appeal(name='tool', default_mappings=None)
                @app.precommand()
                def command(*, record: Record = None, number: int = 0):
                    return record, number
                # No promised order between unrelated converters; the bad
                # number must still be rejected, even with a later nested option.
                with self.assertRaises(appeal.UsageError):
                    app.process(['--record', 'a', '--number', 'bad',
                                 '--label', 'later'])

    def test_option_and_multioption_receiver_lifetimes(self):
        for base in (appeal.Option, appeal.MultiOption):
            with self.subTest(base=base.__name__):
                instances = []
                rendered = []
                def point(x: int, y: int):
                    return x, y
                class Record(base):
                    def __init__(self, default):
                        self.default = default
                        self.calls = []
                        self.label = None
                        instances.append(self)
                    def option(self, position: point, *, label=None):
                        self.calls.append(position)
                        if label is not None:
                            self.label = label
                    def __call__(self):
                        rendered.append(self)
                        return tuple(self.calls), self.label
                app = appeal.Appeal(name='tool', default_mappings=None)
                @app.precommand()
                def command(*, record: Record = 'omitted'):
                    return record
                self.assertEqual(app.process([]), 'omitted')
                self.assertEqual(instances, [])
                self.assertTrue(converters.is_option(Record))
                self.assertEqual(converters.is_multioption(Record),
                                 base is appeal.MultiOption)
                expected = ((((1, 2), (3, 4)), 'first')
                            if base is appeal.MultiOption else (((3, 4),), None))
                for source in ('argv', 'mapping', 'config'):
                    with self.subTest(source=source):
                        instances.clear()
                        rendered.clear()
                        data = {'record': [
                            {'position': {'x': 1, 'y': 2}, 'label': 'first'},
                            {'position': {'x': 3, 'y': 4}}]}
                        if source == 'argv':
                            result = app.process([
                                '--record', '1', '2', '--label', 'first',
                                '--record', '3', '4'])
                        elif source == 'mapping':
                            result = app.read_mapping(command, data)
                        else:
                            app.config = data
                            result = app.process([])
                        self.assertEqual(result, expected)
                        self.assertEqual(len(instances),
                                         1 if base is appeal.MultiOption else 2)
                        self.assertEqual(rendered, [instances[-1]])
                        self.assertTrue(all(i.default == 'omitted' for i in instances))
                        self.assertEqual(instances[-1].calls,
                                         [(1, 2), (3, 4)] if base is appeal.MultiOption
                                         else [(3, 4)])

    def test_discarded_option_is_validated_but_not_rendered(self):
        accepted = []
        rendered = []
        class Record(appeal.Option):
            def option(self, value: int):
                if value < 0:
                    raise ValueError('negative record')
                accepted.append(value)
                self.value = value
            def __call__(self):
                rendered.append(self.value)
                if self.value == 1:
                    raise AssertionError('discarded instance was rendered')
                return self.value
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def command(*, record: Record = None):
            return record
        with self.assertRaisesRegex(appeal.UsageError, 'negative record'):
            app.process(['--record', '-1', '--record', '2'])
        self.assertEqual(accepted, [])
        self.assertEqual(rendered, [])
        self.assertEqual(app.process(['--record', '1', '--record', '2']), 2)
        self.assertEqual(accepted, [1, 2])
        self.assertEqual(rendered, [2])

    def test_option_method_variadic_and_nested_option_grammar(self):
        class Words(appeal.Option):
            def __init__(self, default):
                self.values = []
            def option(self, first='default', *rest):
                self.values.append((first, rest))
            def __call__(self):
                return self.values
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def command(*, words: Words = None):
            return words
        self.assertEqual(app.process(['--words']), [('default', ())])
        self.assertEqual(app.process(['--words', 'a', 'b', 'c']),
                         [('a', ('b', 'c'))])
        self.assertEqual(app.process(['--words', '--']), [('default', ())])

        def details(level: int, *, tagged=False):
            return level, tagged
        class Records(appeal.MultiOption):
            def __init__(self, default):
                self.values = []
            def option(self, name, *, details: details = None):
                self.values.append((name, details))
            def __call__(self):
                return self.values
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def command(*, record: Records = None):
            return record
        expected = [('a', (3, True)), ('b', None)]
        self.assertEqual(app.process(['--record', 'a', '--details', '3', '--tagged',
                                     '--record', 'b']), expected)
        self.assertEqual(app.read_mapping(command, {'record': [
            {'name': 'a', 'details': {'level': 3, 'tagged': True}},
            {'name': 'b'}]}), expected)

    def test_option_bad_earlier_occurrence_is_not_discarded(self):
        seen = []
        class Last(appeal.Option):
            def __init__(self, default):
                self.value = default
            def option(self, value: int):
                seen.append(value)
                self.value = value
            def __call__(self):
                return self.value
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def command(*, number: Last = None):
            return number
        with self.assertRaises(appeal.UsageError):
            app.process(['--number', 'bad', '--number', '2'])
        self.assertEqual(seen, [])
        self.assertEqual(app.process(['--number', '1', '--number', '2']), 2)
        self.assertEqual(seen, [1, 2])

    def test_option_method_uses_recursive_plan_and_fresh_occurrences(self):
        events = []
        def point(x: int, y: int):
            events.append(('point', x, y))
            return x, y
        class Points(appeal.MultiOption):
            def __init__(self, default):
                events.append(('init', default))
                self.values = []
            def option(self, location: point, *, relative=False):
                events.append(('option', location, relative))
                self.values.append((location, relative))
            def __call__(self):
                events.append(('render',))
                return self.values
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def command(*, point: Points = None):
            return point
        rule = app.plan.options[0]
        self.assertIsInstance(rule.child, frontend.MethodPlan)
        self.assertIs(rule.child.callable, Points.option)
        self.assertIs(rule.child.slots[0].child.callable, point)
        self.assertEqual(rule.child.maximum, 2)
        self.assertEqual(app.process([
            '--point', '10', '20', '--relative', '--point', '30', '40']),
            [((10, 20), True), ((30, 40), False)])
        self.assertEqual([e[0] for e in events],
                         ['init', 'point', 'option', 'point', 'option', 'render'])
        events.clear()
        self.assertIsNone(app.process([]))
        self.assertEqual(events, [])
        data = {'point': [{'location': {'x': 10, 'y': 20}, 'relative': True},
                          {'location': {'x': 30, 'y': 40}}]}
        self.assertEqual(app.read_mapping(command, data),
                         [((10, 20), True), ((30, 40), False)])
        schema = app.schema('appeal', '1.0')['options'][0]['group']
        self.assertEqual(schema['operands'][0]['group']['operand_counts']['valid'], [2])
        self.assertEqual(schema['options'][0]['name'], 'relative')
        self.assertIn('--relative', app.plan.usage())
        self.assertIn('--relative', app.complete(['--point', '10', '20'], '--'))
        with self.assertRaises(appeal.UsageError):
            app.process(['--point', '1'])
        with self.assertRaises(appeal.UsageError):
            app.process(['--point=1'])

    def test_option_occurrences_validate_required_nested_options(self):
        seen = []
        class Records(appeal.MultiOption):
            def __init__(self, default):
                self.values = []
            def option(self, value: int, *, label: str):
                seen.append((value, label))
                self.values.append((value, label))
            def __call__(self):
                return self.values
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.precommand()
        def command(*, record: Records = None):
            return record
        with self.assertRaises(appeal.UsageError):
            app.process(['--record', '1', '--record', '2', '--label', 'second'])
        self.assertEqual(seen, [])
        self.assertEqual(app.process(['--record', '1', '--label', 'first',
                                     '--record', '2', '--label', 'second']),
                         [(1, 'first'), (2, 'second')])

    def test_head_counts_match_greedy_parsing(self):
        def pair(a: int, b: int):
            return a, b
        def optional_pair(p: pair = None):
            pass
        def optional_value(x='X'):
            pass
        def required_value(x):
            pass
        def rest(*values):
            return values
        def trailing(src: rest, dst):
            pass
        def absorb(*values):
            pass
        cases = (
            ((optional_pair, optional_value), [0, 2, 3], None),
            ((optional_value, optional_pair), [0, 1, 3], None),
            ((optional_pair, required_value), [3], None),
            ((optional_pair, absorb), [0], 2),
            ((absorb, optional_pair), [], 0),
            ((trailing, optional_value), [], 1),
        )
        for functions, valid, unbounded in cases:
            for with_commands in (False, True):
                with self.subTest(functions=[f.__name__ for f in functions],
                                  with_commands=with_commands):
                    app = appeal.Appeal(name='counts', default_mappings=None)
                    for function in functions:
                        app.precommand()(function)
                    if with_commands:
                        @app.command()
                        def go():
                            pass
                        @app.default()
                        def default():
                            pass
                    schema = app.schema('appeal', '1.0')
                    counts = (schema['global'] if with_commands else schema)['operand_counts']
                    self.assertEqual(counts['valid'], valid)
                    self.assertEqual(counts.get('unbounded_from'), unbounded)
                    for count in range(8):
                        allowed = count in valid or (unbounded is not None
                                                     and count >= unbounded)
                        if allowed:
                            app.process(['1'] * count)
                        else:
                            with self.assertRaises(appeal.UsageError):
                                app.process(['1'] * count)

    def test_dispatch_consumes_one_shared_deque(self):
        from _collections import deque
        from unittest.mock import patch
        from appeal import backend
        for mappings in (None, appeal.default_global_mappings):
            app = appeal.Appeal(name='tool', repeat=True,
                                default_mappings=mappings)
            @app.command()
            def go():
                pass
            engines = []
            original = backend.Engine.__init__
            def record(engine, words, *args, **kwargs):
                original(engine, words, *args, **kwargs)
                self.assertIsInstance(words, deque)
                self.assertIs(engine.words, words)
                engines.append(engine)
            argv = ['go'] * 400
            with patch.object(backend.Engine, '__init__', record):
                proc = appeal.Processor(app)
                proc(argv)
            self.assertEqual(sum(fn is go for fn, instance in proc.instances), 400)
            self.assertEqual(argv, ['go'] * 400)  # caller's input is untouched
            self.assertTrue(engines)
            words = engines[0].words
            self.assertFalse(words)
            self.assertTrue(all(engine.words is words for engine in engines))

    def test_trailing_reservation_preserves_unclaimed_token_order(self):
        from _collections import deque
        def sources(*items):
            return items
        def copy(src: sources, dst, log, *, output='', verbose=False):
            return src, dst, log, output, verbose
        cls = backend.converter_for(frontend.build_plan(copy))
        for argv, result in (
            (['same', 'same', '--output', 'not-a-destination', 'dest',
              '--verbose', 'log'],
             (('same', 'same'), 'dest', 'log', 'not-a-destination', True)),
            (['a', '-v', 'dest', '-oout', 'log'],
             (('a',), 'dest', 'log', 'out', True)),
            (['a', '--', '-dest', '--log'],
             (('a',), '-dest', '--log', '', False)),
        ):
            with self.subTest(argv=argv):
                words = deque(argv)
                engine = backend.Engine(words, cls())
                engine.parse()
                self.assertEqual(engine.execute(), result)
                self.assertFalse(words)
        # Reservation stops at an unknown option without taking that option
        # or its following words. Exercise reservation alone: a full parse
        # would correctly reject the unknown option inside the sources group.
        words = deque(['a', 'dest', '--verbose', 'log', '--unknown', 'later'])
        converter = cls()
        engine = backend.Engine(words, converter)
        engine.enter(converter)
        self.assertEqual(converter.reserve, ['dest', 'log'])
        self.assertEqual(list(words), ['a', '--verbose', '--unknown', 'later'])

    def test_named_operands_fill_before_repetition(self):
        def sources(*paths):
            return paths
        def copy(presource, src: sources, destination, mode='normal'):
            return presource, src, destination, mode
        app = appeal.Appeal(default_mappings=None)
        app.command()(copy)
        for words, expected in (
            ('A B', ('A', (), 'B', 'normal')),
            ('A B C', ('A', (), 'B', 'C')),
            ('A B C D', ('A', ('B',), 'C', 'D')),
        ):
            with self.subTest(words=words):
                self.assertEqual(app.process(['copy', *words.split()]), expected)
        for words in ([], ['A']):
            with self.assertRaises(appeal.UsageError):
                app.process(['copy', *words])
        plan = frontend.build_plan(copy)
        self.assertEqual(plan.minimum, 2)
        from appeal.presentation import resolve_stylesheet
        self.assertIn('[<MODE>]', resolve_stylesheet(False).render(plan.usage()))

    def test_optional_multiword_suffix_does_not_backtrack(self):
        def sources(*paths):
            return paths
        def pair(left, right):
            return left, right
        def copy(src: sources, destination: pair = None):
            return src, destination
        app = appeal.Appeal(default_mappings=None)
        app.command()(copy)
        for words, expected in (
            ([], ((), None)),
            (['A', 'B'], ((), ('A', 'B'))),
            (['A', 'B', 'C'], (('A',), ('B', 'C'))),
        ):
            with self.subTest(words=words):
                self.assertEqual(app.process(['copy', *words]), expected)
        with self.assertRaises(appeal.UsageError):
            app.process(['copy', 'A'])
        plan = frontend.build_plan(copy)
        self.assertEqual(plan.valid_counts, {0})
        self.assertEqual(plan.unbounded_from, 2)

    def test_multiword_suffix_uses_normal_nested_conversion(self):
        def sources(*paths):
            return paths
        def pair(left: int, right: int):
            return left, right
        def destination(coords: pair, label='default'):
            return coords, label
        def copy(first, src: sources, target: destination = None, *, verbose=False):
            return first, src, target, verbose
        app = appeal.Appeal(default_mappings=None)
        app.command()(copy)
        for words, expected in (
            (['A'], ('A', (), None, False)),
            (['A', '1', '2'], ('A', (), ((1, 2), 'default'), False)),
            (['A', '1', '--verbose', '2', 'label'],
             ('A', (), ((1, 2), 'label'), True)),
            (['A', 'B', '1', '2', 'label'],
             ('A', ('B',), ((1, 2), 'label'), False)),
            (['A', '--', '-1', '-2', '-label'],
             ('A', (), ((-1, -2), '-label'), False)),
        ):
            with self.subTest(words=words):
                self.assertEqual(app.process(['copy', *words]), expected)
        for words in (['A', '1'], ['A', 'bad', '2']):
            with self.assertRaises(appeal.UsageError):
                app.process(['copy', *words])

    def test_optional_suffix_with_options_and_config_fallbacks(self):
        def sources(*paths):
            return paths
        def copy(src: sources, destination, mode='normal', *, verbose=False):
            return src, destination, mode, verbose
        app = appeal.Appeal(default_mappings=None)
        app.command()(copy)
        for words, expected in (
            (['A'], ((), 'A', 'normal', False)),
            (['A', 'B'], ((), 'A', 'B', False)),
            (['A', 'B', 'C'], (('A',), 'B', 'C', False)),
            (['A', '--verbose', 'B'], ((), 'A', 'B', True)),
            (['A', 'B', '--verbose', 'C'], (('A',), 'B', 'C', True)),
            (['--', '-A', '-B'], ((), '-A', '-B', False)),
        ):
            with self.subTest(words=words):
                self.assertEqual(app.process(['copy', *words]), expected)
        app.config = {'copy': {'destination': 'backup', 'mode': 'slow'}}
        for words, expected in (
            ([], ((), 'backup', 'slow', False)),
            (['A'], ((), 'A', 'slow', False)),
            (['A', 'B'], ((), 'A', 'B', False)),
        ):
            with self.subTest(config=True, words=words):
                self.assertEqual(app.process(['copy', *words]), expected)


    def test_completion_and_schema_include_all_precommands(self):
        color = appeal.validate('red', 'green')
        size = appeal.validate('small', 'large')
        for with_commands in (False, True):
            with self.subTest(with_commands=with_commands):
                app = appeal.Appeal(name='tool', default_mappings=None)
                @app.precommand()
                def first(shade: color, *, alpha=False, paint: color = 'red'):
                    pass
                @app.precommand()
                def second(scale: size, *, beta=False):
                    pass
                if with_commands:
                    @app.command()
                    def go():
                        pass
                self.assertEqual(app.complete([], '--'),
                                 ['--alpha', '--beta', '--paint'])
                self.assertEqual(app.complete(['--paint'], 'g'), ['green'])
                self.assertEqual(app.complete([], 'r'), ['red'])
                self.assertEqual(app.complete(['red'], 's'), ['small'])
                self.assertEqual(app.complete(['--'], '--'), [])
                self.assertEqual(app.complete(['red', 'small'], ''),
                                 ['go'] if with_commands else [])
                schema = app.schema('appeal', '1.0')
                if with_commands:
                    schema = schema['global']
                self.assertEqual([o['name'] for o in schema['options']],
                                 ['alpha', 'paint', 'beta'])
                self.assertEqual([o['name'] for o in schema['operands']],
                                 ['shade', 'scale'])
                self.assertEqual(schema['operand_counts'],
                                 {'minimum': 2, 'maximum': 2, 'valid': [2]})
                self.assertIn('--alpha', schema['usage'])
                self.assertIn('--beta', schema['usage'])
                argv = ['--alpha', '--beta', 'red', 'small']
                app.process(argv + (['go'] if with_commands else []))

    def test_bare_metadata_options_are_in_completion_and_schema(self):
        app = appeal.Appeal(name='tool', version='1.0')
        @app.precommand()
        def command(*, verbose=False):
            pass
        self.assertEqual(app.complete([], '--'),
                         ['--help', '--verbose', '--version'])
        schema = app.schema('appeal', '1.0')
        strings = [s for option in schema['options'] for s in option['strings']]
        self.assertIn('--help', strings)
        self.assertIn('--version', strings)
        self.assertIn('--verbose', strings)

    def test_execution_log_retains_selected_callable(self):
        app = appeal.Appeal(name='tool', default_mappings=None)
        @app.command()
        def status():
            return 'root'
        @app.command()
        def branch():
            pass
        @app.command('branch').command('status')
        def nested_status():
            return 'nested'
        proc = appeal.Processor(app)
        proc(['branch', 'status'])
        self.assertEqual(proc.result, 'nested')
        self.assertEqual(proc.instances, [(branch, None), (nested_status, None)])
        proc = appeal.Processor(app)
        proc(['status'])
        self.assertEqual(proc.result, 'root')
        self.assertEqual(proc.instances, [(status, None)])

    def test_command_plan_is_shared_by_help_and_execution(self):
        import contextlib
        import io
        from unittest.mock import patch
        app = appeal.Appeal(name='tool')
        @app.command()
        def branch():
            pass
        node = app.command('branch')
        @node.command()
        def leaf(*, value=0):
            return value
        leaf_node = node.command('leaf')
        plan = leaf_node.plan
        self.assertIs(plan, leaf_node.global_plan)
        with contextlib.redirect_stdout(io.StringIO()):
            app.help('branch', 'leaf')
        self.assertIs(plan, leaf_node.plan)
        app._compile_all()
        with patch.object(leaf_node, '_build', side_effect=AssertionError('rebuilt')):
            self.assertEqual(app.process(['branch', 'leaf', '--value', '4']), 4)
        app.option('value', '--new')(leaf)
        self.assertIsNot(plan, leaf_node.plan)
        self.assertIs(leaf_node.plan, leaf_node.global_plan)
        self.assertEqual(app.process(['branch', 'leaf', '--new', '5']), 5)

    def test_same_command_word_in_different_branches_has_its_own_plan(self):
        app = appeal.Appeal(name='tool', default_mappings=None)
        nodes = []
        for word in ('left', 'right'):
            def branch():
                pass
            app.command(word)(branch)
            node = app.command(word)
            def leaf(value: int):
                return value
            node.command('leaf')(leaf)
            nodes.append(node.command('leaf'))
        self.assertIsNot(nodes[0].plan, nodes[1].plan)
        for node in nodes:
            self.assertIs(node.plan.node, node)
            self.assertIs(node.plan, node.global_plan)

    def test_shared_converter_decoration_invalidates_all_command_plans(self):
        app = appeal.Appeal(name='tool', default_mappings=None)
        def settings(*, value=0):
            return value
        @app.command()
        def left(config: settings):
            return config
        @app.command()
        def right(config: settings):
            return config
        nodes = [app.command('left'), app.command('right')]
        old = [node.plan for node in nodes]
        app.option('value', '--new')(settings)
        for node, previous in zip(nodes, old):
            self.assertIsNot(node.plan, previous)
            self.assertEqual(app.process([node.name, '--new', '8']), 8)

    def test_global_view_reuses_precommand_plan(self):
        app = appeal.Appeal(name='tool')
        @app.precommand()
        def first(*, verbose=False):
            pass
        @app.precommand()
        def last(*, count=0):
            pass
        plan = app.global_plan
        self.assertIs(plan, next(p for p in app.global_plans() if p.callable is last))
        self.assertIs(app.plan, plan)
        metadata_only = appeal.Appeal(name='metadata')
        self.assertIs(metadata_only.global_plan, metadata_only.global_plans()[0])

    def test_registration_rechecks_structure_without_rerunning_default_mappings(self):
        calls = []
        def mappings(app):
            calls.append(app)
        app = appeal.Appeal(name='tool', default_mappings=mappings)
        @app.command()
        def okay():
            return 1
        self.assertEqual(app.process(['okay']), 1)
        @app.command('missing').command()
        def leaf():
            pass
        for attempt in range(2):
            with self.assertRaisesRegex(appeal.ConfigurationError, 'no body'):
                app.process(['okay'])
            self.assertFalse(app._compiled_all)
        @app.command('missing')
        def missing():
            pass
        self.assertEqual(app.process(['okay']), 1)
        self.assertEqual(calls, [app])

    def test_config_section_retains_strictness_for_deferred_child_values(self):
        def settings(value: int = 0, *, enabled=False):
            return value, enabled
        def nested(*, config: settings = None):
            return config
        def command(child: nested):
            return child
        plan = frontend.build_plan(command)
        data = {'child': {'config': {'value': 5, 'unknown': 'ignored'}}}
        for strict in (True, False):
            section = backend.ConfigSection.from_mapping(
                plan, (), data, None, strict=strict)
            self.assertIs(section.strict, strict)
            self.assertIs(section.children[0][1].strict, strict)
            invocation = backend.Invocation(plan)
            section.apply(invocation)
            if strict:
                with self.assertRaises(appeal.DataError):
                    invocation()
            else:
                self.assertEqual(invocation(), (5, False))

    def test_mcp_calls_reuse_plans_and_have_independent_invocations(self):
        from unittest.mock import patch
        from appeal.load import _Reader
        app = appeal.Appeal(name='service')
        instances = []
        @app.flattened()
        def details(level: int, label='normal'):
            return level, label
        @app.app()
        class Service:
            def __init__(self):
                instances.append(self)
            @app.command()
            def status(self, detail: details = None):
                return self, detail
        @app.command()
        def plain(value: int):
            return value
        plans = app._visible_plans()
        app.global_plan  # finish startup compilation before forbidding rebuilds
        invocations = []
        original_mapping = _Reader.mapping
        def record(reader, plan, *args, **kwargs):
            invocation = original_mapping(reader, plan, *args, **kwargs)
            if plan is plans['status']:
                invocations.append(invocation)
            return invocation
        def serve(tools, name, version):
            schema = tools['status'][1]
            self.assertNotIn('self', schema['properties'])
            self.assertEqual(set(schema['properties']), {'level', 'label'})
            call = tools['status'][2]
            self.assertEqual(call({'level': 2}), (instances[0], (2, 'normal')))
            self.assertEqual(call({}), (instances[0], None))
            with self.assertRaises(appeal.DataError):
                call({'label': 'missing level'})
            self.assertEqual(call({'level': 3}), (instances[0], (3, 'normal')))
            self.assertEqual(tools['plain'][2]({'value': 4}), 4)
            return 0
        with patch.object(app, '_build', side_effect=AssertionError('rebuilt Plan')):
            with patch.object(_Reader, 'mapping', record):
                with patch('appeal.mcp.run_mcp', serve):
                    self.assertEqual(app.mcp(), 0)
        self.assertEqual(len(instances), 1)
        self.assertEqual(len(invocations), 3)
        self.assertEqual(len({id(call) for call in invocations}), 3)
        for call in invocations:
            self.assertIs(call.plan, plans['status'])
            self.assertIs(call.plan_self, instances[0])
        self.assertNotIn('detail', invocations[1])
        self.assertIsNot(invocations[0]['detail'], invocations[2]['detail'])

    def test_mcp_bound_inner_class_uses_original_plan_and_attribute(self):
        from unittest.mock import patch
        from big.boundinnerclass import BoundInnerClass
        app = appeal.Appeal(name='service')
        instances = []
        @app.app()
        class Service:
            def __init__(self):
                instances.append(self)
            @app.command('job')
            @BoundInnerClass
            class Job:
                def __init__(self, service, label):
                    self.service = service
                    self.label = label
        plans = app._visible_plans()
        app.global_plan
        self.assertIsInstance(plans['job'], frontend.BoundInnerPlan)
        def serve(tools, name, version):
            self.assertEqual(set(tools['job'][1]['properties']), {'label'})
            call = tools['job'][2]
            first = call({'label': 'first'})
            second = call({'label': 'second'})
            self.assertIs(first.service, instances[0])
            self.assertIs(second.service, instances[0])
            self.assertIsNot(first, second)
            self.assertEqual((first.label, second.label), ('first', 'second'))
            return 0
        with patch.object(app, '_build', side_effect=AssertionError('rebuilt Plan')):
            with patch('appeal.mcp.run_mcp', serve):
                self.assertEqual(app.mcp(), 0)

    def test_mcp_startup_uses_resolved_config_names(self):
        app = appeal.Appeal(name='service')
        calls = []
        @app.app()
        @app.option('timeout', '--timeout', config='request_timeout')
        class Service:
            def __init__(self, *, timeout: int = 30):
                calls.append(timeout)
                self.timeout = timeout
            @app.command()
            def status(self):
                return self.timeout
        instance = app._mcp_instance({'request_timeout': 10})
        self.assertIsInstance(instance, Service)
        self.assertEqual(instance.status(), 10)
        self.assertEqual(calls, [10])
        self.assertEqual(app._mcp_instance(None).timeout, 30)
        with self.assertRaises(appeal.DataError):
            app._mcp_instance({'timeout': 10})
        with self.assertRaises(appeal.DataError):
            app._mcp_instance({'request_timeout': 'bad'})
        self.assertEqual(calls, [10, 30])

    def test_mcp_startup_builds_nested_calls_and_checks_required_arguments(self):
        app = appeal.Appeal(name='service')
        events = []
        def connect(host, port: int):
            events.append('connect')
            return host, port
        @app.app()
        class Service:
            def __init__(self, connection: connect, token):
                events.append('init')
                self.connection = connection
            @app.command()
            def status(self):
                return self.connection
        config = {'connection': {'host': 'example', 'port': 22}}
        with self.assertRaises(appeal.DataError):
            app._mcp_instance(config)
        self.assertEqual(events, [])
        config['token'] = 'ready'
        instance = app._mcp_instance(config)
        self.assertEqual(instance.status(), ('example', 22))
        self.assertEqual(events, ['connect', 'init'])

    def test_validation_does_not_execute_invocations(self):
        def child(value='default'):
            raise AssertionError('validate executed child')
        def command(first: child):
            raise AssertionError('validate executed command')
        call = backend.Invocation(frontend.build_plan(command))
        call.prepare()
        call.validate()

    def test_signature_metadata_distinguishes_python_and_cli_arity(self):
        def pair(x: int, y: int):
            return x, y

        def command(location: pair, optional=None, *, token):
            return location, optional, token

        plan = frontend.build_plan(command)
        self.assertIsInstance(plan.signature, frontend.Signature)
        self.assertEqual(plan.positional_minimum, 1)
        self.assertEqual(plan.positional_maximum, 2)
        self.assertEqual(plan.required_keyword_only, ('token',))
        self.assertEqual(plan.minimum, 2)
        self.assertIs(plan.signature.parameters['token'].kind,
                      frontend.KEYWORD_ONLY)

    def test_unbounded_python_arity_is_infinity(self):
        def command(first, *rest):
            return first, rest

        plan = frontend.build_plan(command)
        self.assertEqual(plan.positional_minimum, 1)
        self.assertEqual(plan.positional_maximum, math.inf)

    def test_config_option_lookup_is_cached_and_first_declaration_wins(self):
        def command(*, timeout: int = 30, retries: int = 3):
            return timeout, retries
        decorations = frontend.Decorations()
        decorations.add_option(command, 'timeout', ('--timeout',), config='request')
        decorations.add_option(command, 'retries', ('--retries',), config='request')
        plan = frontend.build_plan(command, decorations=decorations)
        lookup = plan.options_by_config_key
        self.assertEqual(list(lookup), ['request'])
        self.assertIs(lookup['request'], plan.options[0])
        self.assertIs(plan.options_by_config_key, lookup)
        self.assertEqual(plan.clone().options_by_config_key, lookup)

    def test_config_option_lookup_tracks_final_option_selection(self):
        def command(*, timeout: int = 30):
            return timeout
        plan = frontend.build_plan(command)
        self.assertEqual(set(plan.options_by_config_key), {'timeout'})
        plan.finalize_options(None, None)
        self.assertEqual(plan.options, [])
        self.assertEqual(plan.options_by_config_key, {})

    def test_omission_and_explicit_none_are_different(self):
        @observe
        def command(value='default', *, flag=False):
            return value, flag

        plan = frontend.build_plan(command)
        absent = backend.Invocation(plan)
        self.assertEqual(absent(), ('default', False))
        explicit = backend.Invocation(plan)
        explicit['value'] = None
        self.assertEqual(explicit(), (None, False))
        self.assertEqual(command.calls, [((), {}), ((None,), {})])

    def test_parameter_order_not_input_dictionary_order(self):
        @observe
        def command(a, b, c, optional=0):
            return a, b, c, optional

        call = backend.Invocation(frontend.build_plan(command))
        call.update(c=50, a=10, b=30)
        self.assertEqual(call(), (10, 30, 50, 0))
        self.assertEqual(command.calls, [((10, 30, 50), {})])

    def test_keyword_delivery_after_omitted_default(self):
        @observe
        def command(first=10, second=20):
            return first, second

        call = backend.Invocation(frontend.build_plan(command))
        call['second'] = 50
        self.assertEqual(call(), (10, 50))
        self.assertEqual(command.calls, [((), {'second': 50})])

    def test_required_parameters_checked_before_calling(self):
        @observe
        def command(a, b, *, token):
            pass

        call = backend.Invocation(frontend.build_plan(command))
        call['b'] = 50
        with self.assertRaisesRegex(appeal.AppealDataError, "missing argument 'a'"):
            call()
        call['a'] = 10
        with self.assertRaisesRegex(appeal.AppealDataError, "missing argument 'token'"):
            call()
        self.assertEqual(command.calls, [])

    def test_variadic_values_are_kept_under_their_parameter_names(self):
        @observe
        def command(first, *rest, **extras):
            return first, rest, extras

        call = backend.Invocation(frontend.build_plan(command))
        call.update(first=1, rest=[2, 3], colour='blue')
        self.assertEqual(call(), (1, (2, 3), {'colour': 'blue'}))
        self.assertEqual(command.calls, [((1, 2, 3), {'colour': 'blue'})])

    def test_variadic_values_cannot_fill_an_omitted_parameter(self):
        def command(first=10, *rest):
            return first, rest

        call = backend.Invocation(frontend.build_plan(command))
        call['rest'] = [20]
        with self.assertRaisesRegex(appeal.AppealDataError, 'positional gap'):
            call()

    def test_reassignment_replaces_a_parameter_instead_of_duplicating_it(self):
        def command(first, **extras):
            return first, extras

        call = backend.Invocation(frontend.build_plan(command))
        call['first'] = 1
        call['first'] = 2
        self.assertEqual(call(), (2, {}))

    def test_unknown_parameter_is_not_silently_dropped(self):
        def command():
            pass

        call = backend.Invocation(frontend.build_plan(command))
        with self.assertRaises(KeyError):
            call['typo'] = 1

    @unittest.skipIf(sys.version_info < (3, 8), 'positional-only syntax needs 3.8')
    def test_positional_only_gap_and_extra_name(self):
        scope = {}
        exec('def command(first=10, second=20, /, **extras):\n'
             '    return first, second, extras\n', scope)
        plan = frontend.build_plan(scope['command'])
        self.assertIs(plan.signature.parameters['first'].kind,
                      frontend.POSITIONAL_ONLY)
        call = backend.Invocation(plan)
        call['second'] = 50
        with self.assertRaisesRegex(appeal.AppealDataError, 'positional gap'):
            call()
        call.update(first=30, other='extra keyword')
        self.assertEqual(call(), (30, 50, {'other': 'extra keyword'}))

    def test_bound_receiver_belongs_to_invocation_not_plan(self):
        class Receiver:
            def __init__(self, name):
                self.name = name

            def command(self, value):
                return self.name, value

        plan = frontend.build_plan(Receiver.command, method_of=Receiver.__qualname__)
        self.assertNotIn('self', plan.signature.parameters)
        first = backend.Invocation(plan, self=Receiver('first'))
        second = backend.Invocation(plan, self=Receiver('second'))
        first['value'] = 1
        second['value'] = 2
        self.assertEqual(first(), ('first', 1))
        self.assertEqual(second(), ('second', 2))

    def test_many_independent_calls_share_only_the_plan(self):
        from concurrent.futures import ThreadPoolExecutor

        def command(value):
            return value

        plan = frontend.build_plan(command)
        calls = [backend.Invocation(plan) for _ in range(1000)]
        for index, call in enumerate(calls):
            call['value'] = index
        with ThreadPoolExecutor(max_workers=8) as executor:
            self.assertEqual(list(executor.map(lambda c: c(), calls)),
                             list(range(1000)))
        self.assertEqual(len({id(c) for c in calls}), 1000)

    def test_mapping_and_rows_leave_python_defaults_omitted(self):
        @observe
        def command(first: int = 10, second=20):
            return first, second

        self.assertEqual(appeal.read_mapping(command, {}), (10, 20))
        self.assertEqual(appeal.read_mapping(command, {'second': 50}), (10, 50))
        self.assertEqual(appeal.read_iterable(command, [['30']]), [(30, 20)])
        self.assertEqual(command.calls, [((), {}), ((), {'second': 50}), ((30,), {})])

    def test_mapping_omits_positional_and_keyword_defaults(self):
        @observe
        def command(value='fallback', *, verbose=False):
            return value, verbose

        self.assertEqual(appeal.read_mapping(command, {}), ('fallback', False))
        self.assertEqual(command.calls, [((), {})])

    def test_mapping_explicit_none_is_not_omission(self):
        @observe
        def command(value=None):
            return value

        self.assertIsNone(appeal.read_mapping(command, {'value': None}))
        self.assertEqual(command.calls, [((None,), {})])

    def test_mapping_delivers_contiguous_parameters_in_declaration_order(self):
        @observe
        def command(a: int, b: int, c: int, d=0, e=0):
            return a, b, c, d, e

        self.assertEqual(appeal.read_mapping(command, {'c': 50, 'b': 30, 'a': 10}),
                         (10, 30, 50, 0, 0))
        self.assertEqual(command.calls, [((10, 30, 50), {})])

    def test_option_grammar_override_does_not_replace_python_default(self):
        app = appeal.Appeal(default_mappings=None)

        @app.command()
        @app.option('count', '--count', default=5)
        @observe
        def command(*, count=3):
            return count

        self.assertEqual(appeal.read_mapping(app.command('command').plan, {}), 3)
        self.assertEqual(command.calls, [((), {})])


class OverlayTests(unittest.TestCase):
    def test_explicit_empty_config_opens_nested_call(self):
        @observe
        def connection(host='localhost', *, retries=3):
            return host
        @observe
        def command(client: connection = None):
            return client
        app = self.app(command, {'command': {'client': {}}})
        self.assertEqual(app.process(['command']), 'localhost')
        self.assertEqual(connection.calls, [((), {})])
        self.assertEqual(command.calls, [(('localhost',), {})])

    def test_config_opens_required_descendants_without_inserting_defaults(self):
        @observe
        def credentials(user='guest'):
            return user
        @observe
        def connection(auth: credentials, *, retries=3):
            return auth, retries
        @observe
        def command(client: connection = None):
            return client
        app = self.app(command, {'command': {'client': {'retries': 5}}})
        self.assertEqual(app.process(['command']), ('guest', 5))
        self.assertEqual(credentials.calls, [((), {})])
        self.assertEqual(connection.calls, [(('guest',), {'retries': 5})])
        self.assertEqual(appeal.read_mapping(command, {'client': {'retries': 5}}),
                         ('guest', 5))

    def app(self, function, config=None):
        app = appeal.Appeal(name='tool', default_mappings=None,
                            config=config, doc='', stylesheet=False)
        app.command()(function)
        return app

    def test_argv_omits_defaults(self):
        @observe
        def command(value='fallback', *, verbose=False):
            return value, verbose

        self.assertEqual(self.app(command).process(['command']),
                         ('fallback', False))
        self.assertEqual(command.calls, [((), {})])

    def test_partial_config_and_argv_use_declared_positions(self):
        @observe
        def bruiser(a: int, b: int, c: int, d=0, e=0):
            return a, b, c, d, e

        app = self.app(bruiser, {'bruiser': {'c': 50}})
        self.assertEqual(app.process(['bruiser', '10', '30']),
                         (10, 30, 50, 0, 0))
        for config in ({'c': 50}, {'b': 50}, {'b': 'invalid', 'c': 'invalid'}):
            with self.subTest(config=config):
                app.config = {'bruiser': config}
                self.assertEqual(app.process(['bruiser', '10', '30', '70']),
                                 (10, 30, 70, 0, 0))
        self.assertEqual(bruiser.calls,
                         [((10, 30, 50), {})] + [((10, 30, 70), {})] * 3)

    def test_late_values_do_not_fill_earlier_required_parameters(self):
        @observe
        def bruiser(a: int, b: int, c: int, d=0, e=0):
            pass

        app = self.app(bruiser, {'bruiser': {'c': 50, 'd': 80, 'e': 100}})
        with self.assertRaisesRegex(appeal.AppealDataError, "missing.*a"):
            app.process(['bruiser'])
        self.assertEqual(bruiser.calls, [])

    def test_nested_call_is_absent_or_shared_by_both_inputs(self):
        @observe
        def connection(host='localhost', *, retries: int = 3):
            return host, retries

        @observe
        def command(client: connection = None):
            return client

        app = self.app(command)
        self.assertIsNone(app.process(['command']))
        self.assertEqual(command.calls, [((), {})])
        self.assertEqual(connection.calls, [])
        app.config = {'command': {'client': {'retries': 5}}}
        self.assertEqual(app.process(['command']), ('localhost', 5))
        self.assertEqual(app.process(['command', 'remote']), ('remote', 5))
        self.assertEqual(connection.calls,
                         [((), {'retries': 5}), (('remote',), {'retries': 5})])
        self.assertEqual(command.calls,
                         [((), {}), ((('localhost', 5),), {}),
                          ((('remote', 5),), {})])

    def test_required_nested_operands_can_come_from_config(self):
        @observe
        def point(x: int, y: int):
            return x, y

        @observe
        def command(location: point):
            return location

        app = self.app(command, {'command': {'location': {'y': 20}}})
        self.assertEqual(app.process(['command', '10']), (10, 20))
        self.assertEqual(point.calls, [((10, 20), {})])
        with self.assertRaises(appeal.AppealDataError):
            app.process(['command'])
        self.assertEqual(len(point.calls), 1)
        self.assertEqual(len(command.calls), 1)

    def test_nested_required_config_is_checked_before_any_calls(self):
        @observe
        def connection(host, *, retries=3):
            return host, retries

        @observe
        def command(client: connection = None):
            return client

        app = self.app(command, {'command': {'client': {'retries': 5}}})
        with self.assertRaisesRegex(appeal.AppealDataError, "missing.*host"):
            app.process(['command'])
        self.assertEqual(command.calls, [])
        self.assertEqual(connection.calls, [])

    @unittest.skipIf(sys.version_info < (3, 8), 'positional-only syntax')
    def test_config_completes_required_positional_only_parameters(self):
        namespace = {}
        exec('def command(a: int, b: int, c: int, /):\n'
             '    return a, b, c\n', namespace)
        command = observe(namespace['command'])
        app = self.app(command, {'command': {'c': 50}})
        self.assertEqual(app.process(['command', '10', '30']), (10, 30, 50))
        self.assertEqual(command.calls, [((10, 30, 50), {})])

    @unittest.skipIf(sys.version_info < (3, 8), 'positional-only syntax')
    def test_positional_only_config_names_and_unresolved_gaps(self):
        namespace = {}
        exec('def command(first=10, second=20, /):\n'
             '    return first, second\n', namespace)
        command = observe(namespace['command'])
        app = self.app(command, {'command': {'second': 50}})
        self.assertEqual(app.process(['command', '30']), (30, 50))
        self.assertEqual(command.calls, [((30, 50), {})])
        with self.assertRaisesRegex(appeal.AppealDataError, 'positional gap'):
            app.process(['command'])
        with self.assertRaisesRegex(appeal.AppealDataError, 'positional gap'):
            appeal.read_mapping(command, {'second': 50})
        self.assertEqual(command.calls, [((30, 50), {})])

    def test_immediate_action_precedes_invalid_config_conversion(self):
        @observe
        def command(value: int):
            return value

        app = self.app(command, {'command': {'value': 'not an integer'}})
        @app.precommand(immediate=True)
        def stop():
            raise SystemExit(7)

        with self.assertRaises(SystemExit) as caught:
            app.process(['command'])
        self.assertEqual(caught.exception.code, 7)
        self.assertEqual(command.calls, [])

    def test_argv_replaces_repeatable_option_config_whole(self):
        @observe
        def command(*, item: appeal.accumulator[int] = ()):
            return item

        app = self.app(command, {'command': {'item': [10, 20]}})
        self.assertEqual(app.process(['command']), [10, 20])
        self.assertEqual(app.process(['command', '--item', '30']), [30])

    def test_every_argv_value_is_validated_but_only_last_is_delivered(self):
        validated = []
        def number(text):
            validated.append(text)
            return int(text)

        @observe
        def command(*, count: number = 0):
            return count

        app = self.app(command, {'command': {'count': 'losing config'}})
        self.assertEqual(app.process(['command', '--count', '10',
                                      '--count', '20']), 20)
        self.assertEqual(validated, ['10', '20'])
        self.assertEqual(command.calls, [((), {'count': 20})])
        validated.clear()
        with self.assertRaises(appeal.UsageError):
            app.process(['command', '--count', 'invalid', '--count', '30'])
        self.assertEqual(validated, ['invalid'])
        self.assertEqual(len(command.calls), 1)

    def test_nested_precommand_config_uses_its_parameter_owner(self):
        @observe
        def connection(host='localhost', *, retries: int = 3):
            return host, retries

        @observe
        def before(client: connection = None):
            return client

        app = appeal.Appeal(default_mappings=None,
                            config={'client': {'retries': 5}})
        app.precommand()(before)
        app.process([])
        self.assertEqual(connection.calls, [((), {'retries': 5})])
        self.assertEqual(before.calls, [((('localhost', 5),), {})])

    def test_e02_nested_config_reaches_earlier_precommand(self):
        for strict in (True, False):
            with self.subTest(strict=strict):
                seen = []
                def options(*, count: int = 0):
                    return count
                app = appeal.Appeal(
                    name='tool', default_mappings=None, strict=strict,
                    config={'g': {'count': 3}, 'other': 8})
                @app.precommand()
                def first(g: options):
                    seen.append(('first', g))
                @app.precommand()
                def second(*, other: int = 0):
                    seen.append(('second', other))

                app.process([])
                self.assertEqual(seen, [('first', 3), ('second', 8)])
                seen.clear()
                app.process(['--count', '5'])
                self.assertEqual(seen, [('first', 5), ('second', 8)])
                seen.clear()
                app.process([])
                self.assertEqual(seen, [('first', 3), ('second', 8)])


class InvocationInterfaceTests(unittest.TestCase):
    def test_mapping_helpers_preserve_assignment_checks(self):
        def command(first=0, second=0):
            return first, second
        call = backend.Invocation(frontend.build_plan(command))
        self.assertEqual(call.get('missing', 10), 10)
        self.assertNotIn('missing', call)
        with self.assertRaises(KeyError):
            call.setdefault('missing', 10)
        with self.assertRaises(KeyError):
            call.update(missing=10)
        self.assertEqual(call.setdefault('first', 1), 1)
        self.assertEqual(call.setdefault('first', 2), 1)
        call.update([('second', 3)])
        call.update({'second': 4}, first=5)
        copy = backend.Invocation(call.plan)
        copy.update(call)
        self.assertEqual(dict(copy), {'first': 5, 'second': 4})
        self.assertEqual(list(copy.keys()), ['first', 'second'])
        self.assertEqual(list(copy.values()), [5, 4])
        self.assertEqual(list(copy.items()), [('first', 5), ('second', 4)])
        self.assertEqual(copy(), (5, 4))
        with self.assertRaises(TypeError):
            copy.update({}, {})
        def extras(**kwargs):
            return kwargs
        extra_call = backend.Invocation(frontend.build_plan(extras))
        extra_call.update(self='receiver keyword', other='source keyword')
        self.assertEqual(extra_call(),
                         {'self': 'receiver keyword', 'other': 'source keyword'})

    def test_reader_keeps_deferred_inputs_and_child_calls(self):
        from appeal.load import _Reader
        def child(value: int):
            return value * 2
        def command(first: child):
            return first
        reader = _Reader(True)
        call = reader.mapping(frontend.build_plan(command),
                              {'first': {'value': 3}})
        nested = call['first']
        deferred = nested['value']
        self.assertIsInstance(deferred, backend.DeferredValue)
        self.assertEqual(call(), 6)
        self.assertIs(call['first'], nested)
        self.assertIs(nested['value'], deferred)
        self.assertEqual(call(), 6)

    def test_declaration_order_ignores_insertion_order_and_preserves_children(self):
        events = []
        def child(value):
            events.append(value)
            return value
        def command(first: child, *, last: child = None):
            return first, last
        call = backend.Invocation(frontend.build_plan(command))
        last = backend.Invocation(frontend.build_plan(child))
        last['value'] = 'keyword'
        call['last'] = last
        first = call.child('first')
        first['value'] = 'positional'
        self.assertEqual(call(), ('positional', 'keyword'))
        self.assertEqual(events, ['positional', 'keyword'])
        events.clear()
        self.assertEqual(call(), ('positional', 'keyword'))
        self.assertEqual(events, ['positional', 'keyword'])
        self.assertIs(call['first'], first)
        self.assertIs(call['last'], last)

    def test_deferred_inputs_follow_declarations_including_variadics(self):
        events = []
        class Input(backend.DeferredValue):
            def __init__(self, label):
                self.label = label
            def resolve(self):
                events.append(self.label)
                self.value = self.label
        def command(first, *rest, last=None, **extras):
            return first, rest, last, extras
        call = backend.Invocation(frontend.build_plan(command))
        call.update(z=Input('z'), y=Input('y'), last=Input('last'),
                    rest=[Input('r1'), Input('r2')], first=Input('first'))
        self.assertEqual(call(),
                         ('first', ('r1', 'r2'), 'last', {'z': 'z', 'y': 'y'}))
        self.assertEqual(events, ['first', 'r1', 'r2', 'last', 'z', 'y'])

    def test_cli_and_mapping_execute_children_in_the_same_declaration_order(self):
        events = []
        def piece(value, *, uppercase=False):
            events.append(value)
            return value.upper() if uppercase else value
        def command(first: piece, *, last: piece = None):
            return first, last
        app = appeal.Appeal(default_mappings=None)
        app.command()(command)
        self.assertEqual(app.process(['command', '--last', 'K', 'P']),
                         ('P', 'K'))
        self.assertEqual(events, ['P', 'K'])
        events.clear()
        self.assertEqual(appeal.read_mapping(command, {
            'last': {'value': 'K'}, 'first': {'value': 'P'}}), ('P', 'K'))
        self.assertEqual(events, ['P', 'K'])

    def test_converter_failure_is_data_error_until_the_cli_boundary(self):
        def child(value):
            raise ValueError('rejected')
        def command(first: child):
            return first
        call = backend.Invocation(frontend.build_plan(command))
        call.child('first')['value'] = 'bad'
        with self.assertRaisesRegex(appeal.AppealDataError, 'not a valid child: rejected') as caught:
            call()
        self.assertNotIsInstance(caught.exception, appeal.UsageError)
        with self.assertRaises(appeal.AppealDataError) as caught:
            appeal.read_mapping(command, {'first': 'bad'})
        self.assertNotIsInstance(caught.exception, appeal.UsageError)
        app = appeal.Appeal(default_mappings=None)
        app.command()(command)
        with self.assertRaisesRegex(appeal.UsageError, 'not a valid child: rejected'):
            app.process(['command', 'bad'])

    def test_command_body_errors_are_not_converter_errors(self):
        def command():
            raise ValueError('command bug')
        call = backend.Invocation(frontend.build_plan(command))
        with self.assertRaisesRegex(ValueError, 'command bug'):
            call()

    def test_mapping_reads_do_not_create_values_or_children(self):
        def child(value='default'):
            return value
        def command(auth: child = None, **extras):
            return auth, extras
        call = backend.Invocation(frontend.build_plan(command))
        self.assertNotIn('auth', call)
        self.assertIsNone(call.get('auth'))
        with self.assertRaises(KeyError):
            call['auth']
        self.assertEqual(dict(call), {})
        call.update(colour='blue', extras='not a container')
        self.assertEqual(call(), (None, {'colour': 'blue', 'extras': 'not a container'}))
        del call['colour']
        self.assertNotIn('colour', call)
        self.assertEqual(len(call), 1)

    def test_child_lookup_and_direct_assignment_are_explicit(self):
        def credentials(user='guest'):
            return user
        def command(auth: credentials = None, other=0):
            return auth, other
        call = backend.Invocation(frontend.build_plan(command))
        child = call.child('auth')
        self.assertIs(call.child('auth'), child)
        self.assertIs(call['auth'], child)
        with self.assertRaises(KeyError):
            call.child('other')
        call['auth'] = None
        with self.assertRaises(appeal.AppealDataError):
            call.child('auth')
        self.assertEqual(call(), (None, 0))

    def test_call_prepares_automatically_and_preserves_children(self):
        @observe
        def credentials(user='guest'):
            return user
        def command(auth: credentials):
            return auth
        call = backend.Invocation(frontend.build_plan(command))
        with self.assertRaises(appeal.AppealDataError):
            call.validate()
        self.assertNotIn('auth', call)
        self.assertEqual(call(), 'guest')
        child = call['auth']
        self.assertIsInstance(child, backend.Invocation)
        self.assertEqual(dict(child), {})
        self.assertEqual(call(), 'guest')
        self.assertIs(call['auth'], child)
        self.assertEqual(credentials.calls, [((), {}), ((), {})])
        child['user'] = 'other'
        self.assertEqual(call(), 'other')

    def test_mutation_after_prepare_is_checked_before_any_child_runs(self):
        @observe
        def child(value):
            return value
        def command(first: child, second: child):
            return first, second
        call = backend.Invocation(frontend.build_plan(command))
        call.child('first')['value'] = 1
        call.child('second')['value'] = 2
        self.assertIsNone(call.prepare())
        self.assertEqual(child.calls, [])
        del call['second']['value']
        with self.assertRaises(appeal.AppealDataError):
            call()
        self.assertEqual(child.calls, [])

    def test_cloned_plan_child_lookup_uses_cloned_slots(self):
        def child(value='default'):
            return value
        def command(first: child):
            return first
        plan = frontend.build_plan(command)
        clone = plan.clone()
        call = backend.Invocation(clone)
        self.assertIs(call.child('first').plan, clone.slots[0].child)
        self.assertIsNot(clone.slots[0].child, plan.slots[0].child)


class StructuredInputTests(unittest.TestCase):
    def test_cli_promotion_does_not_supply_python_defaults(self):
        @observe
        def optional(value='default'):
            return value
        @observe
        def first(nested: optional = None):
            return nested
        def command(a: first, b):
            return a, b
        self.assertEqual(appeal.read_mapping(command, {'b': 'last'}),
                         (None, 'last'))
        self.assertEqual(first.calls, [((), {})])
        self.assertEqual(optional.calls, [])

    def test_required_default_child_preserves_conversion_order(self):
        events = []
        def first(value='default'):
            events.append('first')
            return value
        def second(value):
            events.append('second')
            return value
        def command(a: first, b: second):
            return a, b
        self.assertEqual(appeal.read_mapping(command, {'b': 'supplied'}),
                         ('default', 'supplied'))
        self.assertEqual(events, ['first', 'second'])

    def test_missing_parameter_does_not_run_an_earlier_converter(self):
        @observe
        def child(value):
            return value

        @observe
        def command(first: child, second):
            return first, second

        with self.assertRaises(appeal.AppealDataError):
            appeal.read_mapping(command, {'first': {'value': 'ready'}})
        self.assertEqual(child.calls, [])
        self.assertEqual(command.calls, [])

    def test_late_nested_error_does_not_run_earlier_child(self):
        @observe
        def child(value):
            return value

        @observe
        def command(first: child, second: child):
            return first, second

        with self.assertRaises(appeal.AppealDataError):
            appeal.read_mapping(command, {'first': {'value': 'ready'},
                                          'second': {}})
        self.assertEqual(child.calls, [])
        self.assertEqual(command.calls, [])

    def test_surplus_row_items_do_not_run_converters(self):
        @observe
        def child(value):
            return value

        @observe
        def command(first: child):
            return first

        with self.assertRaisesRegex(appeal.AppealDataError, 'leftover'):
            appeal.read_iterable(command, [[['ready'], 'extra']])
        self.assertEqual(child.calls, [])
        self.assertEqual(command.calls, [])

    def test_reader_preserves_positional_then_option_conversion_order(self):
        events = []
        def child(value):
            events.append(('child', value))
            return value

        def command(first: child, *rest: child, last: child = None):
            events.append(('command', first, rest, last))

        appeal.read_mapping(command, {
            'last': 'four', 'rest': ['two', 'three'], 'first': 'one'})
        self.assertEqual(events, [
            ('child', 'one'), ('child', 'two'),
            ('child', 'three'), ('child', 'four'),
            ('command', 'one', ('two', 'three'), 'four')])

    def test_option_occurrences_are_built_before_initializing_the_fold(self):
        events = []
        class collect(appeal.MultiOption):
            def __init__(self, default):
                events.append('init')
            def option(self, value, required):
                events.append((value, required))
            def __call__(self):
                return events

        with self.assertRaises(appeal.AppealDataError):
            appeal.read_mapping(collect, [
                {'value': 'first', 'required': 'present'}, {'value': 'second'}])
        self.assertEqual(events, [])
        self.assertEqual(appeal.read_mapping(collect, [
            {'value': 'first', 'required': 'present'}]),
            ['init', ('first', 'present')])


def run_tests(run=None):
    (run or test.run)(name='appeal invocation', module=__name__)


if __name__ == '__main__':
    run_tests()
    test.finish()
