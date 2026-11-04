"""The application-policy rulings shared by Appeal and handler2."""
import contextlib
import io
import pathlib
import runpy
import unittest

from big import test
from big.builtin import load
appeal = load('appeal')


class PolicyTests(unittest.TestCase):
    def app(self, **kwargs):
        return appeal.Appeal(name='tool', default_mappings=None, stylesheet=False, **kwargs)

    def test_return_values_match_handler2(self):
        prototype = runpy.run_path(str(pathlib.Path(appeal.__file__).parent.parent /
                                       'appeal.handler2-experiment.py'))
        for value in (None, False, True, 0, 42, -7, 'words', {'count': 42}):
            with self.subTest(value=value):
                def command():
                    return value
                app = self.app()
                app.command()(command)
                def handler(e):
                    era = e.era()
                    if era:
                        with era:
                            with era.build(command) as call:
                                call()
                other = prototype['Appeal'](handler)
                self.assertIs(app.process(['command']), value)
                self.assertIs(other.process([]), value)
                self.assertEqual(app.run(['command']), other.run([]))
                self.assertEqual(app.run(['command']), 0)

    def test_wrapper_includes_recursive_conversion(self):
        events = []
        def integer(text):
            events.append('convert')
            return int(text)
        def pair(x: integer, y: float):
            events.append('pair')
            return x, y
        def wrapper(callable):
            events.append('enter')
            result = callable()
            events.append('leave')
            return result
        app = self.app(wrapper=wrapper)
        @app.command()
        def go(value: pair):
            events.append('go')
            return value
        self.assertEqual(app.process(['go', '2', '3.5']), (2, 3.5))
        self.assertEqual(events, ['enter', 'convert', 'pair', 'go', 'leave'])

    def test_wrapper_covers_precommands_and_default(self):
        events = []
        def wrapper(callable):
            events.append('wrapper')
            return callable()
        app = self.app(wrapper=wrapper)
        @app.precommand()
        def pre():
            events.append('pre')
            return 42
        @app.command()
        def go():
            events.append('go')
            return 7
        @app.default()
        def fallback():
            events.append('default')
            return 9
        self.assertEqual(app.process([]), 9)
        self.assertEqual(events, ['wrapper', 'pre', 'wrapper', 'default'])
        events.clear()
        self.assertEqual(app.process(['go']), 7)
        self.assertEqual(events, ['wrapper', 'pre', 'wrapper', 'go'])

    def test_wrapper_translates_failure(self):
        def wrapper(callable):
            try:
                return callable()
            except OSError as error:
                raise appeal.CommandError(str(error), exit_code=5) from error
        app = self.app(wrapper=wrapper)
        @app.command()
        def go():
            raise OSError('disk problem')
        app.templates['error'] = 'Failure: {error}'
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            with self.assertRaises(appeal.CommandError):
                app.process(['go'])
            self.assertEqual(output.getvalue(), '')
            self.assertEqual(app.run(['go']), 5)
        self.assertEqual(output.getvalue(), 'Failure: disk problem\n')

    def test_explicit_exit_and_unexpected_exceptions(self):
        for error in (SystemExit(42), SystemExit(None), ValueError('bug'),
                      TypeError('bug'), RuntimeError('bug'),
                      appeal.ConfigurationError('bug'), appeal.AppealError('bug')):
            app = self.app()
            @app.command()
            def go():
                raise error
            output = io.StringIO()
            with self.subTest(error=error), contextlib.redirect_stderr(output):
                with self.assertRaises(type(error)):
                    app.process(['go'])
                if isinstance(error, SystemExit):
                    self.assertEqual(app.run(['go']), error.code or 0)
                else:
                    with self.assertRaises(type(error)):
                        app.run(['go'])
            self.assertEqual(output.getvalue(), '')

    def test_missing_subcommand_uses_local_template_data(self):
        app = self.app()
        @app.command()
        def remote():
            self.fail('ordinary command must not run after structural failure')
        @app.command('remote').command()
        def add():
            "Add a remote."
        app.templates['default'] = '{usage}\n\n{commands}'
        out = io.StringIO()
        with contextlib.redirect_stderr(out):
            self.assertEqual(app.run(['remote']), 2)
        self.assertEqual(out.getvalue(), 'tool remote <COMMAND>\n\nadd  Add a remote.\n')

    def test_empty_templates_do_not_change_status(self):
        app = self.app()
        @app.command()
        def go(n: int):
            raise appeal.CommandError('failed', 6)
        for key, argv, status in (('default', [], 2), ('usage', ['go', 'bad'], 2),
                                  ('error', ['go', '1'], 6)):
            app.templates[key] = ''
            out = io.StringIO()
            with self.subTest(key=key), contextlib.redirect_stderr(out):
                self.assertEqual(app.run(argv), status)
            self.assertEqual(out.getvalue(), '')

    def test_template_data_is_not_reparsed(self):
        from appeal.presentation import template_document
        from big.markdown import Text
        document = template_document('**{error}**', {'error': lambda: '*literal* <HOST>'})
        self.assertEqual(document.blocks[0].children[0].children, [Text('*literal* <HOST>')])
        with self.assertRaises(appeal.ConfigurationError):
            template_document('{unknown}', {})
        with self.assertRaises(appeal.ConfigurationError):
            template_document('inline {commands}', {'commands': lambda: []})

    def test_template_fields_are_lazy_and_app_local(self):
        from appeal.presentation import template_document
        template_document('{error}', {'error': lambda: 'oops',
                          'commands': lambda: self.fail('unused field evaluated')})
        app, other = self.app(), self.app()
        child = app.command('child')
        app.templates['usage'] = '{error}'
        self.assertIs(app.templates, child.templates)
        self.assertNotEqual(app.templates, other.templates)

    def test_default_controls_promotion_at_both_levels(self):
        for nested in (False, True):
            for default in (False, True):
                app = self.app()
                if nested:
                    @app.command()
                    def group(host='localhost'):
                        return host
                    node = app.command('group')
                    prefix = ['group']
                else:
                    @app.precommand()
                    def group(host='localhost'):
                        return host
                    node, prefix = app, []
                @node.command()
                def go():
                    return 'go'
                if default:
                    @node.default()
                    def fallback(*words):
                        return 'fallback'
                with self.subTest(nested=nested, default=default):
                    self.assertEqual(app.process(prefix + ['server', 'go']), 'go')
                    if default:
                        self.assertEqual(app.process(prefix), 'fallback')
                    else:
                        with self.assertRaises(appeal.DataError):
                            app.process(prefix)
                        with self.assertRaises(appeal.DataError):
                            app.process(prefix + ['go'])

    def test_commandless_app_and_forbidden_default(self):
        app = self.app()
        self.assertIsNone(app.process([]))
        self.assertEqual(app.run([]), 0)
        @app.default()
        def fallback():
            pass
        with self.assertRaises(appeal.ConfigurationError):
            app.process([])

    def test_dashdash_resets_at_commands_even_with_shared_options(self):
        for shared in (False, True):
            app = self.app()
            @app.precommand(share=shared)
            def global_options(*, verbose=False):
                pass
            @app.command(share=shared)
            def group(*, quiet=False):
                pass
            @app.command('group').command()
            def go(*, flag=False):
                return flag
            with self.subTest(shared=shared):
                self.assertTrue(app.process(['--', 'group', '--', 'go', '--flag']))

    def test_dashdash_persists_across_precommand_eras(self):
        app = self.app()
        seen = []
        @app.precommand()
        def first(a):
            seen.append(a)
        @app.precommand()
        def second(b, *, verbose=False):
            seen.append(b)
        self.assertIsNone(app.process(['--', '-x', '--verbose']))
        self.assertEqual(seen, ['-x', '--verbose'])

    def test_required_subcommand_cannot_pop_to_ancestor(self):
        app = self.app(repeat=True)
        @app.command()
        def group():
            self.fail('missing subcommand is a structural error')
        @app.command('group').command()
        def child():
            pass
        @app.command()
        def other():
            self.fail('required child cannot be bypassed')
        with self.assertRaises(appeal.UsageError):
            app.process(['group', 'other'])


def run_tests(run=None):
    (run or test.run)(name='appeal application policy', module=__name__)


if __name__ == '__main__':
    run_tests()
    test.finish()
