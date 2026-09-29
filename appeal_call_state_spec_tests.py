"""Executable call-state design examples; not yet part of the official suite.

Run on Python 3.8+ (positional-only syntax is part of the specification):
    PYTHONPATH=../big:../perky python3 appeal_call_state_spec_tests.py -v

These assert the semantics agreed with Larry. All examples now pass. Spies
preserve the declared signature and capture the actual Python call, so explicit
defaults cannot hide behind an otherwise correct return value.
"""

import functools
import unittest

import appeal


def observe(function):
    @functools.wraps(function)
    def observed(*args, **kwargs):
        observed.calls.append((args, kwargs.copy()))
        return function(*args, **kwargs)

    observed.calls = []
    return observed


def command_app(function, config=None):
    app = appeal.Appeal(name='tool', default_mappings=None,
                        config=config, doc='', stylesheet=False)
    app.command()(function)
    return app


def bruiser_spy():
    @observe
    def bruiser(a: int, b: int, c: int, d=0, e=0):
        return a, b, c, d, e

    return bruiser


class OmissionTests(unittest.TestCase):
    def test_argv_omits_unsupplied_positional_and_keyword_defaults(self):
        @observe
        def demo(value='fallback', *, verbose=False):
            return value, verbose

        app = command_app(demo)
        self.assertEqual(app.process(['demo']).result, ('fallback', False))
        self.assertEqual(demo.calls, [((), {})])

    def test_mapping_omits_unsupplied_positional_and_keyword_defaults(self):
        @observe
        def demo(value='fallback', *, verbose=False):
            return value, verbose

        self.assertEqual(appeal.read_mapping(demo, {}), ('fallback', False))
        self.assertEqual(demo.calls, [((), {})])

    def test_iterable_omits_unsupplied_trailing_default(self):
        @observe
        def demo(first: int, second=20):
            return first, second

        self.assertEqual(appeal.read_iterable(demo, [['10']]), [(10, 20)])
        self.assertEqual(demo.calls, [((10,), {})])

    def test_explicit_none_is_not_omission(self):
        @observe
        def demo(value=None):
            return value

        self.assertIsNone(appeal.read_mapping(demo, {'value': None}))
        self.assertEqual(demo.calls, [((None,), {})])

    def test_named_value_after_omitted_default_uses_keyword(self):
        @observe
        def demo(first=10, second=20):
            return first, second

        self.assertEqual(appeal.read_mapping(demo, {'second': 50}), (10, 50))
        self.assertEqual(demo.calls, [((), {'second': 50})])


class OverlayTests(unittest.TestCase):
    def test_partial_config_completes_argv_positionally(self):
        bruiser = bruiser_spy()
        app = command_app(bruiser, {'bruiser': {'c': 50}})
        self.assertEqual(app.process(['bruiser', '10', '30']).result,
                         (10, 30, 50, 0, 0))
        self.assertEqual(bruiser.calls, [((10, 30, 50), {})])

    def test_argv_replaces_config_before_call_assembly(self):
        bruiser = bruiser_spy()
        app = command_app(bruiser, {'bruiser': {'c': 50}})
        self.assertEqual(app.process(['bruiser', '10', '30', '70']).result,
                         (10, 30, 70, 0, 0))
        self.assertEqual(bruiser.calls, [((10, 30, 70), {})])

    def test_overridden_config_value_is_not_converted(self):
        bruiser = bruiser_spy()
        app = command_app(bruiser, {'bruiser': {'c': 'not an integer'}})
        self.assertEqual(app.process(['bruiser', '10', '30', '70']).result,
                         (10, 30, 70, 0, 0))
        self.assertEqual(bruiser.calls, [((10, 30, 70), {})])

    def test_config_does_not_shift_the_meaning_of_argv_positions(self):
        bruiser = bruiser_spy()
        app = command_app(bruiser, {'bruiser': {'b': 50}})
        app.process(['bruiser', '10', '30', '70'])
        self.assertEqual(bruiser.calls, [((10, 30, 70), {})])

    def test_late_config_values_cannot_slide_into_missing_early_parameters(self):
        bruiser = bruiser_spy()
        app = command_app(bruiser, {'bruiser': {'c': 50, 'd': 80, 'e': 100}})
        with self.assertRaisesRegex(appeal.AppealDataError, r'(missing|required).*a'):
            app.process(['bruiser'])
        self.assertEqual(bruiser.calls, [])

    def test_complete_mapping_prefers_args_for_contiguous_parameters(self):
        bruiser = bruiser_spy()
        self.assertEqual(appeal.read_mapping(bruiser, {'c': 50, 'b': 30, 'a': 10}),
                         (10, 30, 50, 0, 0))
        self.assertEqual(bruiser.calls, [((10, 30, 50), {})])


class PositionalOnlyTests(unittest.TestCase):
    def test_config_name_targets_a_positional_only_parameter(self):
        @observe
        def bruiser(a: int, b: int, c: int, /):
            return a, b, c

        app = command_app(bruiser, {'bruiser': {'c': 50}})
        self.assertEqual(app.process(['bruiser', '10', '30']).result, (10, 30, 50))
        self.assertEqual(bruiser.calls, [((10, 30, 50), {})])

    def test_argv_can_fill_a_positional_only_gap_in_config(self):
        @observe
        def demo(first=10, second=20, /):
            return first, second

        app = command_app(demo, {'demo': {'second': 50}})
        self.assertEqual(app.process(['demo', '30']).result, (30, 50))
        self.assertEqual(demo.calls, [((30, 50), {})])

    def test_mapping_rejects_unresolved_positional_only_gap(self):
        @observe
        def demo(first=10, second=20, /):
            return first, second

        with self.assertRaisesRegex(appeal.AppealDataError,
                                    r'(?i)(gap|missing.*first|first.*(missing|omitted))'):
            appeal.read_mapping(demo, {'second': 50})
        self.assertEqual(demo.calls, [])

    def test_overlay_rejects_unresolved_positional_only_gap(self):
        @observe
        def demo(first=10, second=20, /):
            return first, second

        app = command_app(demo, {'demo': {'second': 50}})
        with self.assertRaisesRegex(appeal.AppealDataError,
                                    r'(?i)(gap|missing.*first|first.*(missing|omitted))'):
            app.process(['demo'])
        self.assertEqual(demo.calls, [])


class NestedCallTests(unittest.TestCase):
    def connection_example(self, config=None):
        @observe
        def make_connection(host='localhost', *, retries: int = 3):
            return host, retries

        @observe
        def demo(connection: make_connection = None):
            return connection

        return command_app(demo, config), demo, make_connection

    def test_absent_nested_call_stays_absent(self):
        app, demo, make_connection = self.connection_example()
        self.assertIsNone(app.process(['demo']).result)
        self.assertEqual(make_connection.calls, [])
        self.assertEqual(demo.calls, [((), {})])

    def test_config_alone_activates_nested_call_without_passing_defaults(self):
        app, demo, make_connection = self.connection_example(
            {'demo': {'connection': {'retries': 5}}})
        self.assertEqual(app.process(['demo']).result, ('localhost', 5))
        self.assertEqual(make_connection.calls, [((), {'retries': 5})])
        self.assertEqual(demo.calls, [((('localhost', 5),), {})])

    def test_argv_and_config_fill_one_nested_call(self):
        app, demo, make_connection = self.connection_example(
            {'demo': {'connection': {'retries': 5}}})
        self.assertEqual(app.process(['demo', 'example.com']).result,
                         ('example.com', 5))
        self.assertEqual(make_connection.calls,
                         [(('example.com',), {'retries': 5})])
        self.assertEqual(demo.calls, [((('example.com', 5),), {})])


if __name__ == '__main__':
    unittest.main()
