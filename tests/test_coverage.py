#!/usr/bin/env python3
#
# tests/test_coverage.py
# The 100%-coverage completion suite (2026-07-11): tests for
# branches the feature suites exercise only in subprocesses (the
# REPL, completion reentry), only in emitted copies (the borrowed
# big trio's edge strategies--which Appeal SHIPS in every
# standalone script, so our copies deserve behavior pins of their
# own), or not at all (error branches, rare shapes).  3.6-clean.

from big import test
from big.builtin import load

load('appeal')

import contextlib
import io
import os
import sys

import appeal
from appeal import (
    Appeal, AppealConfigurationError, AppealDataError, AppealError,
    UsageError, build_plan,
    )
import appeal



def _lines(blocks):
    "A corpus entry's blocks as Markdown lines (the pins predate nodes)."
    from appeal.presentation import markdown
    text = markdown(blocks)
    return text.split('\n') if text else []


def _blocks(text):
    "Markdown text as big's blocks, for a hand-built corpus."
    from big.markdown import parse
    return parse(text).blocks

def both(fn, argv, decorations=None):
    "One engine: build the Converter in memory and run it; errors as text."
    import appeal
    from appeal.backend import build_converters
    plan = build_plan(fn, decorations=decorations)
    word = plan.name.replace('_', '-')
    cls = build_converters([plan])[plan.key]
    try:
        return ('ok', appeal.execute({word: cls}, [word] + list(argv)))
    except AppealDataError as e:
        return ('usage', str(e))


# ---------------------------------------------------------------------
# the borrowed trio: Appeal ships these copies in every standalone
# script, so their edge branches get behavior pins here

def test_merge_columns_strategies():
    from appeal.presentation import merge_columns, OverflowStrategy as OS

    # a mid-column overflow distinguishes the strategies: INTRUDE
    # resumes the neighbors immediately after the wide line;
    # DELAY holds them until the overflow is fully past
    mid_a = (['a1', 'wwwwwwwwwwww', 'a3'], 4, 8)
    col_b = (['b1', 'b2', 'b3'], 3, 6)
    intrude = merge_columns(mid_a, col_b, overflow_strategy=OS.INTRUDE_ALL)
    delay = merge_columns(mid_a, col_b, overflow_strategy=OS.DELAY_ALL)
    assert intrude == ('a1       b1\nwwwwwwwwwwww\n'
                       'a3       b2\n         b3')
    assert delay == ('a1\nwwwwwwwwwwww\na3       b1\n'
                     '         b2\n         b3')

    # the synced copy's default strategy is RAISE
    try:
        merge_columns(mid_a, col_b)
        assert False, 'expected OverflowError'
    except OverflowError as e:
        assert 'overflow in column 0' in str(e)

    # overflow_before/_after pad around the overflow under DELAY
    padded = merge_columns(mid_a, col_b, overflow_strategy=OS.DELAY_ALL,
                           overflow_before=1, overflow_after=1)
    assert padded == ('a1\nwwwwwwwwwwww\na3\n         b1\n'
                      '         b2\n         b3')

    # invalid strategy refuses by name
    try:
        merge_columns(mid_a, col_b, overflow_strategy='sideways')
        assert False, 'expected ValueError'
    except ValueError as e:
        assert 'overflow_strategy' in str(e)

    # no columns at all refuses; an empty column renders empty
    try:
        merge_columns()
        assert False, 'expected ValueError'
    except ValueError as e:
        assert 'no columns' in str(e)
    assert merge_columns(([], 4, 8)) == ''

    # column_separator
    assert merge_columns((['x'], 1, 3), (['y'], 1, 3),
                         column_separator='|') == 'x  |y'


def test_wrap_words_edges():
    from appeal.presentation import wrap_words

    # no words at all refuses
    try:
        wrap_words([])
        assert False, 'expected ValueError'
    except ValueError:
        pass

    # an over-long word overflows its line alone
    long = 'x' * 50
    wrapped = wrap_words(['a', long, 'b'], margin=10)
    assert long in wrapped

    # two-space sentence separation survives wrapping
    text = wrap_words('One.\n\nTwo words here.'.split() + ['\n\n', 'Next.'],
                      margin=76)
    assert 'Next.' in text

    # explicit newlines and multiple paragraphs
    text = wrap_words(['para', '\n\n', 'break'], margin=20)
    assert text == 'para\n\nbreak'


def test_normalize_indents_validation():
    from appeal.presentation import wrap_words

    # indents: single str, tuple of str, and refusals by type
    assert wrap_words(['a', 'b'], margin=20, indent='  ').startswith('  a')
    assert wrap_words(['a', 'b'], margin=20,
                      indent=('* ', '  ')).startswith('* a')
    for bad in (42, ['ok', 42]):
        try:
            wrap_words(['a'], margin=20, indent=bad)
            assert False, 'expected TypeError'
        except TypeError as e:
            assert 'indent' in str(e)
    # an indent wider than the margin refuses
    try:
        wrap_words(['a'], margin=4, indent='      ')
        assert False, 'expected ValueError'
    except ValueError:
        pass
    # linebreaks are forbidden in indents
    try:
        wrap_words(['a'], margin=20, indent='x\ny')
        assert False, 'expected ValueError'
    except ValueError:
        pass
    # bytes flavor: the whole trio speaks bytes too
    got = wrap_words([b'one', b'two'], margin=20, indent=b'> ')
    assert got == b'> one two'


def test_split_text_with_code_edges():
    from appeal.presentation import split_text_with_code

    # code blocks survive; blank-heavy input; trailing code
    text = 'Prose here.\n\n    code line one\n    code line two\n\nMore.'
    words = split_text_with_code(text)
    assert '    code line one' in words
    # empty-ish input yields a single empty word (the synced
    # copy's actual behavior, pinned)
    assert split_text_with_code('') == ['']
    assert split_text_with_code('\n\n\n') == ['']
    words = split_text_with_code('ends with code:\n\n    tail()')
    assert words[-1] == '    tail()'


def test_format_definition_list_edges():
    from appeal.presentation import format_definition_list

    # empty pairs; a definition with its own paragraphs; a term
    # wider than its column (hang rule)
    assert format_definition_list([], 40) == ''
    out = format_definition_list(
        [('short', 'one\n\ntwo'),
         ('a-very-long-term-indeed', 'wrapped text follows here')],
        40)
    assert 'a-very-long-term-indeed' in out
    assert 'two' in out


# ---------------------------------------------------------------------
# the REPL, in-process: stdin is a script, stdout is captured

def test_repl_in_process():
    app = Appeal(name='calc')
    @app.command()
    def add(x: int, y: int):
        print(x + y)
    @app.command()
    def bail(code: int):
        return code

    def drive(lines, **kwargs):
        stdin = sys.stdin
        out = io.StringIO()
        sys.stdin = io.StringIO(''.join(line + '\n' for line in lines))
        try:
            with contextlib.redirect_stdout(out):
                result = app.repl(**kwargs)
        finally:
            sys.stdin = stdin
        return result, out.getvalue()

    # commands run; usage errors print politely; quit leaves
    result, out = drive(['add 1 2', 'add nope 2', 'zzz', '', 'quit'],
                        banner='hi!')
    assert result is None
    assert 'hi!' in out and '3' in out
    assert 'invalid value' in out
    assert 'unknown command' in out

    # EOF (stdin exhausted) leaves too; custom prompt
    result, out = drive(['add 2 3'], prompt='% ')
    assert '5' in out

    # a result PRINTS and the conversation continues (a REPL
    # that exited when a calculator returned 3 would be
    # obnoxious); only quit/exit/EOF leave
    result, out = drive(['bail 3', 'add 1 1'])
    assert result is None
    assert '3' in out and '2' in out

    # exit works like quit
    result, out = drive(['exit'])
    assert result is None

    # THE SESSION SURVIVES (ruled 2026-09-03, the Sol review):
    # a CommandError, an ordinary bug, -h's sys.exit, even a ^C
    # raised mid-command all print and CONTINUE
    @app.command()
    def sad():
        raise appeal.CommandError('the command said no')
    @app.command()
    def buggy():
        raise RuntimeError('oops')
    @app.command()
    def interrupted():
        raise KeyboardInterrupt
    import io as _io
    stderr = sys.stderr
    err = _io.StringIO()
    sys.stderr = err
    try:
        result, out = drive(['sad', 'buggy', '-h', 'interrupted',
                             'add 4 4', 'quit'])
    finally:
        sys.stderr = stderr
    assert 'error: the command said no' in out, out
    assert 'RuntimeError: oops' in err.getvalue()   # traceback, stderr
    assert 'usage:' in out                          # -h printed its page
    assert '8' in out, out                          # ...and we kept going

    # the Processor's repr is for debugging, not the REPL's output
    # (the Sol review's original symptom)
    with contextlib.redirect_stdout(io.StringIO()):
        p = app.process(['add', '1', '1'])
    assert repr(p).startswith('<Processor result=')
    assert '<Processor' not in out


# ---------------------------------------------------------------------
# completion reentry, in-process: the environment IS the protocol

def test_completion_reentry_in_process():
    from appeal import completion_reentry, completion_script

    def completer(words, prefix):
        assert words == ['x']
        return [prefix + 'lpha', prefix + 'rid']

    def reenter(env):
        old = dict(os.environ)
        os.environ.update(env)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = completion_reentry(completer, 'prog')
        finally:
            os.environ.clear()
            os.environ.update(old)
        return code, out.getvalue()

    # no env: not a reentry
    code, out = reenter({})
    assert code is None and out == ''

    # bash-style reentry: candidates, one per line
    # couriers NEWLINE-join the words (so args with spaces survive)
    code, out = reenter({'_APPEAL_COMPLETE': 'bash',
                         'COMP_WORDS': 'prog\nx\na', 'COMP_CWORD': '2'})
    assert code == 0
    assert out.splitlines() == ['alpha', 'arid']

    # the source_* requests print the courier
    for shell in ('bash', 'zsh', 'fish'):
        code, out = reenter({'_APPEAL_COMPLETE': f'source_{shell}'})
        assert code == 0
        assert 'prog' in out
        # and the standalone courier text generator agrees on shape
        assert completion_script(shell, 'prog')

    # an unknown shell refuses by name
    try:
        completion_script('powershell', 'prog')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'powershell' in str(e)


def test_completion_word_boundaries_and_prog_quoting():
    # Med 8: the shell hands over its words with the QUOTE CHARACTERS
    # still attached ("New York" as one element), so the reentry runs
    # them back through a shell lexer--boundaries survive AND the
    # quotes come off.  The program name is shell-quoted in the
    # emitted courier (no breakage/injection).
    import shlex
    from appeal import completion_reentry, completion_script, _split_arg_string

    # the lexer strips quotes, keeps a word with a space whole, and
    # tolerates the half-typed current word's unterminated quote
    assert _split_arg_string('p "New York" fo') == ['p', 'New York', 'fo']
    assert _split_arg_string('p "New Yo') == ['p', 'New Yo']
    assert _split_arg_string("p 'a b'") == ['p', 'a b']

    seen = []
    def completer(before, prefix):
        seen.append((before, prefix))
        return []

    def reenter(env):
        old = dict(os.environ)
        os.environ.update(env)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                completion_reentry(completer, 'p')
        finally:
            os.environ.clear()
            os.environ.update(old)
        return seen[-1]

    # bash/zsh: the quoted word arrives WITH its quotes (as bash's
    # COMP_WORDS really holds it); it stays one word, unquoted, and
    # the trailing empty word (cursor after a space) gives ''
    for mode in ('bash', 'zsh'):
        got = reenter({'_APPEAL_COMPLETE': mode,
                       'COMP_WORDS': 'p\n"New York"\n', 'COMP_CWORD': '2'})
        assert got == (['New York'], ''), (mode, got)
    # fish: same, its current-token text rides in COMP_CWORD
    got = reenter({'_APPEAL_COMPLETE': 'fish',
                   'COMP_WORDS': 'p\n"New York"\nfo', 'COMP_CWORD': 'fo'})
    assert got == (['New York'], 'fo'), got
    # empty COMP_WORDS means no words at all (not [''])
    got = reenter({'_APPEAL_COMPLETE': 'bash',
                   'COMP_WORDS': '', 'COMP_CWORD': '0'})
    assert got == ([], ''), got

    # prog is shell-quoted: a hostile name can't inject when sourced
    nasty = 'x";rm -rf ~;"'
    q = shlex.quote(nasty)
    for shell in ('bash', 'zsh', 'fish'):
        script = completion_script(shell, nasty)
        assert q in script, (shell, script)
        assert 'rm -rf ~;"' not in script.replace(q, ''), shell
    # the reentry invocation and the completion registration both
    # carry the quoted form
    bash = completion_script('bash', 'my prog')
    assert "_APPEAL_COMPLETE=bash 'my prog'" in bash, bash
    assert bash.rstrip().endswith("'my prog'"), bash


# ---------------------------------------------------------------------
# run()'s remaining branches

def test_run_branches():
    # run() is the polite middle: process() raises, run() returns the
    # exit code, main() exits (Larry, 2026-09-17).  Only main() defaults
    # args to sys.argv[1:]; run() and process() require them.
    app = Appeal(name='prog', default_mappings=None)
    seen = []
    @app.command()
    def ok(): return 0
    @app.command()
    def text(): return 'a string'
    @app.command()
    def weird(): raise Weird('pop')
    class Weird(Exception):
        pass
    assert app.run(['ok']) == 0
    # a non-int, non-None result means success
    assert app.run(['text']) == 0
    # a foreign non-appeal exception propagates
    try:
        app.run(['weird'])
        assert False, 'expected Weird'
    except Weird:
        pass
    for call in (app.run, app.process, appeal.Processor(app)):
        try:
            call()
            assert False, 'args are required'
        except TypeError:
            pass


def test_plan_reprs_and_walkers():
    from appeal.frontend import Terminal
    def pt(x: int, y: int):
        return (x, y)
    def cmd(a, spot: pt = None, *, verbose=False):
        return (a, spot, verbose)
    plan = build_plan(cmd)
    # every record class reprs
    assert 'Plan' in repr(plan)
    assert 'Slot' in repr(plan.slots[0])
    assert 'Terminal' in repr(plan.slots[0].child)
    assert repr(plan.options[0]) == '<Flag -v/--verbose -> verbose>'
    # sole_terminal_slot: a two-terminal child has no sole slot
    assert plan.slots[1].child.sole_terminal_slot() is None
    # count_terminals recurses through nonterminals
    assert plan.count_terminals() == 3


def test_completion_table_repeat_group_completions():
    # a *args group whose converter carries completions: the
    # repeat position offers the converter's candidates
    from appeal.completion import completion_table
    def color(hue):
        return hue
    color.completions = lambda prefix: ('red', 'green')
    def paint(*hues: color):
        return hues
    table = completion_table(build_plan(paint))
    assert table['repeat'] is color
    assert appeal.completions(build_plan(paint), [], '') == ['green', 'red']
    # ...and the tuple-of-str contract refuses lists by name
    def loud(hue):
        return hue
    loud.completions = lambda prefix: ['not', 'a', 'tuple']
    def paint2(*hues: loud):
        return hues
    try:
        appeal.completions(build_plan(paint2), [], '')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'tuple of str' in str(e)


def test_schema_branches():
    from appeal.schema import mcp_input_schema

    class Fancy(appeal.Option):
        def __init__(self, default):
            self.value = default
        def option(self, x: int):
            self.value = x
        def __call__(self):
            return self.value

    def sub(host, port: int = 8080):
        """
        A server.

        # Arguments
        host
        : The host name.
        """
        return (host, port)

    def cmd(plain, num: int, *rest: str, flag=False,
            level: int = 0, tags: appeal.accumulator[str] = (),
            env: appeal.mapping[str, str] = None,
            where: sub = None, fancy: Fancy = 0):
        """
        Does things.

        # Arguments
        plain
        : An untyped operand.

        # Options
        flag
        : A boolean.
        """
        return plain
    describe = mcp_input_schema(build_plan(cmd))
    p = describe['properties']
    assert p['plain']['type'] == 'string'
    assert p['plain']['description'] == 'An untyped operand.'
    assert p['rest']['type'] == 'array'
    assert p['rest']['items'] == {'type': 'string'}
    assert p['flag']['type'] == 'boolean'
    assert p['flag']['description'] == 'A boolean.'
    # the vocabulary mapping() is a FOLD (reads occurrences),
    # so its MCP shape is an array; dict[K,V]'s 'mapping' kind
    # is the object (pinned in test_39's territory)
    assert p['env']['type'] == 'object'   # mapping -> a dict
    assert p['level']['type'] == 'integer'
    # a scalar-acceptable group (min 1): both shapes, like the reader
    assert {'type': 'string'} in p['where']['anyOf']
    assert p['where']['anyOf'][1]['type'] == 'object'
    assert 'host' in p['where']['anyOf'][1]['properties']
    assert p['tags']['type'] == 'array'

    # app.schema() with a global command covers the set flavor
    app = Appeal(name='s')
    @app.global_command()
    def top(*, trace=False):
        return trace
    @app.command()
    def go(x: int, *, where: sub = None):
        return x
    # schema(format, version): BOTH required, no defaults (ruled
    # 2026-09-03)--the caller names the format and the version of it
    # they can consume, as plain strings.  'appeal' versions are ours;
    # 'mcp' versions are the protocol's date-stamped revisions.
    try:
        app.schema()
        assert False, 'expected TypeError (no defaults)'
    except TypeError:
        pass
    try:
        app.schema('appeal')
        assert False, 'expected TypeError (version has no default)'
    except TypeError:
        pass
    try:
        app.schema('yaml', '1')
        assert False, 'expected AppealConfigurationError'
    except appeal.AppealConfigurationError as e:
        assert "'appeal'" in str(e) and "'mcp'" in str(e), e
    for fam, bad in (('appeal', '9.9'), ('mcp', '1999-12-31')):
        try:
            app.schema(fam, bad)
            assert False, 'expected AppealConfigurationError'
        except appeal.AppealConfigurationError as e:
            assert bad in str(e) and 'renders' in str(e), e
    js = app.schema('mcp', '2024-11-05')
    for word, entry in js.items():
        assert entry['type'] == 'object' and 'properties' in entry, (word, entry)
    described = app.schema('appeal', '1.0')
    assert described['global']['options']
    assert any(o.get('group') for o in
               described['commands']['go']['options'])


def test_man_page_edges():
    app = Appeal(name='dotty', version='1.0',
                 doc=".starts with a dot, troff-hostile.\n\n"
                     "First paragraph.\n\nSecond paragraph.\n")
    @app.precommand()
    def top(*, trace=False):
        pass
    @app.command()
    def plain(x):
        """
        Has a summary and prose of its own.

        Sub prose paragraph.
        """
    @app.command()
    def bare():
        pass
    text = app.documentation('troff')
    assert '\\&.starts' in text            # leading-dot escape
    assert text.count('.PP') >= 2           # paragraph breaks
    assert 'Sub prose paragraph.' in text   # sub DESCRIPTION prose


def test_read_bool_flag_nullary():
    from appeal import read_mapping
    def loud():
        return 'LOUD'
    def cmd(*, flag=False, mode: loud = 'quiet'):
        return (flag, mode)
    # a mapping holds a boolean as a bool constant, nothing else
    # (Larry, 2026-09-11); a nullary option reads a boolean too (True
    # calls the converter, False keeps the default)
    assert read_mapping(cmd, {'flag': True, 'mode': True}) == (True, 'LOUD')
    assert read_mapping(cmd, {'flag': False, 'mode': False}) == (False, 'quiet')
    for bad in (1, 'off', 'maybe'):
        try:
            read_mapping(cmd, {'flag': bad})
            assert False, 'expected AppealDataError'
        except AppealDataError as e:
            assert str(e) == f"'flag' expected True or False, not {bad!r}", e


def test_read_option_kinds():
    from appeal import read_mapping
    def pairfn(a: int, b: int):
        return (a, b)
    def wh(x: int, *, deep: int = 0):
        return (x, deep)
    def cmd(*, spot: pairfn = None, where: wh = None):
        return (spot, where)
    # a multi-operand value reads a sequence of exactly its arity;
    # an option group reads a sub-mapping (its own options too).
    # (list[T]/dict[K,V]'s accumulate/mapping kinds are pinned in
    # test_39's territory--accumulator()/mapping() are folds.)
    got = read_mapping(cmd, {'spot': [1, 2], 'where': {'x': 5, 'deep': 3}})
    assert got == ((1, 2), (5, 3)), got
    for bad, complaint in (({'spot': 5}, 'sequence of 2'),
                           ({'spot': [1]}, 'sequence of 2')):
        try:
            read_mapping(cmd, bad)
            assert False, 'expected AppealDataError for %r' % (bad,)
        except AppealDataError as e:
            assert complaint in str(e), (bad, str(e))


def test_read_fold_options():
    from appeal import read_mapping

    class Bump(appeal.MultiOption):
        def __init__(self, default):
            self.n = 0
        def option(self):
            self.n += 1
        def __call__(self):
            return self.n

    class Where(appeal.MultiOption):
        def __init__(self, default):
            self.spots = []
        def option(self, x: int, y: int):
            self.spots.append((x, y))
        def __call__(self):
            return self.spots

    def cmd(*, bump: Bump = 0, where: Where = None):
        return (bump, where)
    # arity 0 folds read a count; arity-k folds a sequence of k-sequences
    got = read_mapping(cmd, {'bump': 3, 'where': [[1, 2], [3, 4]]})
    assert got == (3, [(1, 2), (3, 4)]), got
    assert read_mapping(cmd, {}) == (0, None)
    for bad, complaint in (({'bump': 'x'}, 'count'),
                           ({'where': 9}, 'sequence of occurrences'),
                           ({'where': [[1]]}, "'y' is next")):
        try:
            read_mapping(cmd, bad)
            assert False, 'expected AppealDataError for %r' % (bad,)
        except AppealDataError as e:
            assert complaint in str(e), (bad, str(e))


def test_read_fold_top_level():
    from appeal import read_mapping

    class Where(appeal.MultiOption):
        def __init__(self, default):
            self.rows = []
        def option(self, x: int, y: int = 0):
            self.rows.append((x, y))
        def __call__(self):
            return self.rows

    # an Option as the callable itself: occurrences read as
    # mappings OR sequences (defaults fill)
    got = read_mapping(Where, [[1, 2], [3], {'x': 5, 'y': 6}])
    assert got == [(1, 2), (3, 0), (5, 6)], got
    try:
        read_mapping(Where, 5)
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert 'sequence' in str(e) and 'occurrences' in str(e), e
    try:
        read_mapping(Where, [7])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert 'mapping or a sequence' in str(e), e


def test_read_group_shapes():
    from appeal import read_mapping
    def pairfn(a: int, b: int):
        return (a, b)
    def one(v: int, w: int = 0):
        return (v, w)

    def rpt(*nums: int):
        return nums
    assert read_mapping(rpt, {'nums': [1, 2]}) == (1, 2)
    try:
        read_mapping(rpt, {'nums': 5})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert 'sequence' in str(e), e
    def rpt2(*pts: pairfn):
        return pts
    assert read_mapping(rpt2, {'pts': [[1, 2], [3, 4]]}) == ((1, 2), (3, 4))

    # a required trailing operand (reserved past an absorbing group)
    # reads by name
    def _rest(*rest):
        return rest
    def trail(front: _rest, k):
        return (front, k)
    assert read_mapping(trail, {'front': [1, 2], 'k': 'v'}) == ((1, 2), 'v')

    # a required group with nothing present: defaults throughout,
    # and ITS required parameters complain by path
    def need(g: one):
        return g
    try:
        read_mapping(need, {})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert "'v'" in str(e) and 'g' in str(e), e
    def dont(g: one = None):
        return g
    assert read_mapping(dont, {}) is None
    # a scalar feeds a group that can take exactly one; a group
    # that needs two refuses it
    assert read_mapping(dont, {'g': 5}) == (5, 0)
    def two(g: pairfn):
        return g
    try:
        read_mapping(two, {'g': 5})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert 'mapping or a sequence' in str(e), e
    try:
        read_mapping(two, 5)
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert 'read_mapping needs a mapping' in str(e), e


def test_read_sequence_shapes():
    from appeal import read_iterable, read_csv
    def pairfn(a: int, b: int):
        return (a, b)
    def f(a: int, g: pairfn, b: int = 5):
        return (a, g, b)
    # nested groups read from a sequence element; absent tail
    # slots take their defaults
    assert read_iterable(f, [[1, [2, 3]], (), [4, [5, 6], 7]]) == \
        [(1, (2, 3), 5), (4, (5, 6), 7)]
    def two(a: int, b: int):
        return (a, b)
    for rows, complaint in (([[1]], 'ran out'),
                            ([[1, 2, 3]], 'leftover')):
        try:
            read_iterable(two, rows)
            assert False, 'expected AppealDataError'
        except AppealDataError as e:
            assert complaint in str(e), (rows, str(e))
    # position-feeding can't reach a trailing operand or keyword-only
    # names (v1's corpus)
    def _absorb(*xs):
        return xs
    def trail(front: _absorb, k):        # k is a reserved trailing operand
        return (front, k)
    def opt(a, *, k=1):
        return (a, k)
    def kw(a, **kwargs):
        return a
    for fn in (trail, opt, kw):
        try:
            read_iterable(fn, [['x']])
            assert False, 'expected AppealConfigurationError'
        except AppealConfigurationError as e:
            assert 'position-feed' in str(e), e
    # csv: empty reader reads nothing; unlisted headings keep their
    # names, and unknown parameter names are rejected when reading a row
    assert read_csv(two, iter([])) == []
    assert read_csv(two, iter([['x', 'y'], ['1', '2']])) == [(1, 2)]
    got = read_csv(two, iter([['A', 'B'], ['1', '2']]),
                   first_row_map={'A': 'a', 'B': 'b'})
    assert got == [(1, 2)], got
    try:
        read_csv(two, iter([['A', 'Z'], ['1', '2']]), first_row_map={'A': 'a'})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert "'Z'" in str(e), e


def test_help_ambiguous_three_ways():
    # the same parameter name documented differently in THREE
    # sibling grammars: once ambiguous, later conflicts stand down
    def red(n):
        "Red.\n\n# Arguments\nn\n: Red's n.\n"
        return n
    def green(n):
        "Green.\n\n# Arguments\nn\n: Green's n.\n"
        return n
    def blue(n):
        "Blue.\n\n# Arguments\nn\n: Blue's n.\n"
        return n
    def cmd(a: red, b: green, c: blue):
        return (a, b, c)
    from appeal.presentation import merge_docs
    merged = merge_docs(build_plan(cmd))
    assert merged is not None


def test_man_page_double_blank():
    # two blank lines in a row: the empty chunk between them is
    # skipped, not rendered as an empty paragraph
    app = Appeal(name='gappy', version='1.0')
    @app.global_command()
    def top(*, trace=False):
        """
        Summary.

        First paragraph.


        Second paragraph after a double blank.
        """
    text = app.documentation('troff')
    assert 'Second paragraph after a double blank.' in text


def test_schema_leaf_fallbacks():
    # an operand whose converter isn't a JSON type: 'string'; a
    # multi-operand value option: 'array' (dict[K,V]'s 'object'
    # is pinned in test_39's territory)
    import pathlib
    from appeal.schema import mcp_input_schema
    def pairfn(a: int, b: int):
        return (a, b)
    class Segments:                     # a scalar-acceptable *args group
        def __init__(self, *parts): self.parts = parts
    def cmd(p: pathlib.Path, s: Segments, *, spot: pairfn = None):
        return (p, s, spot)
    describe = mcp_input_schema(build_plan(cmd))
    props = describe['properties']
    # a Path is a leaf (Larry, 2026-09-09): one string, no grammar
    assert props['p'] == {'type': 'string'}
    # a scalar-acceptable *args group: the describe offers the string
    # AND the object, like the reader
    assert props['s']['anyOf'][0] == {'type': 'string'}
    assert props['spot']['type'] == 'array'
    # an option metavar rename rides along as 'usage'
    from appeal.frontend import Decorations
    from appeal.schema import describe as describe
    def q(*, level: int = 0):
        return level
    d = Decorations()
    d.add_usage(q, 'level', 'LVL')
    opt = describe(build_plan(q, decorations=d))['options'][0]
    assert (opt['name'], opt['usage']) == ('level', 'LVL')
    # a repeat slot with a strict group child: array of objects
    def pt2(x: int, y: int):
        return (x, y)
    def paint(*spots: pt2):
        return spots
    spots = mcp_input_schema(build_plan(paint))['properties']['spots']
    assert spots['type'] == 'array'
    assert set(spots['items']['properties']) == {'x', 'y'}


def test_plan_unbounded_counts():
    # an unbounded plan: the valid counts BELOW unbounded_from, and
    # everything from there up.  A bare *args takes anything at all
    def infinite(*args):
        return args
    plan = build_plan(infinite)
    assert plan.valid_counts == set() and plan.unbounded_from == 0
    assert plan.minimum == 0 and plan.maximum is None


def test_valid_counts_are_exact():
    # valid_counts is SIMULATED from the fill rule, so it can't be a
    # superset of what the engine accepts (Larry's ruling, 2026-09-07:
    # a count shown to the user must be true).  The retired fold
    # called two operands valid for ambig--they fill a and starve pair.
    def pair(x, y):
        return (x, y)
    def triple(x, y, z):
        return (x, y, z)
    def ambig(a='A', p: pair='P'):
        return (a, p)
    def two_groups(g1: pair=None, g2: triple=None):
        return (g1, g2)
    def before_absorb(p: pair=None, *rest):
        return (p, rest)
    assert build_plan(ambig).valid_counts == {0, 1, 3}
    assert build_plan(two_groups).valid_counts == {0, 2, 5}
    # unbounded with a hole: one operand starves the pair even though
    # *rest could have taken it (the group is entered while operands
    # remain--no skipping)
    plan = build_plan(before_absorb)
    assert plan.valid_counts == {0} and plan.unbounded_from == 2
    # ...and the user sees the exact set, in Larry's wording
    from appeal.backend import _count_list
    assert _count_list(plan.valid_counts, plan.unbounded_from) == \
        '0, or 2 or more'
    assert _count_list(set(), 1) == '1 or more'
    app = Appeal(name='ex')
    @app.command()
    def cmd(*, g: ambig = None):
        return g
    try:
        app.process(['cmd', '-g', '1', '2'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert str(e) == "option '-g' takes 0, 1, or 3", e
    # the schema carries the threshold for an unbounded plan
    app2 = Appeal(name='sc')
    @app2.command()
    def take(p: pair=None, *rest):
        return (p, rest)
    counts = app2.schema('appeal', '1.0')['commands']['take']['operand_counts']
    assert counts == {'minimum': 0, 'maximum': None, 'valid': [0],
                      'unbounded_from': 2}, counts
    # a trailing operand behind an absorbing group that opens with an
    # optional pair: the pocketed dst shifts everything by one, and
    # the pair's hole survives the shift
    def absorb(*words):
        return words
    def opt_then_abs(p: pair=None, *rest):
        return (p, rest)
    def t(g: opt_then_abs, dst):
        return (g, dst)
    plan = build_plan(t)
    assert plan.slots[1].trailing
    assert plan.valid_counts == {1} and plan.unbounded_from == 3, \
        (plan.valid_counts, plan.unbounded_from)


def test_completion_repeat_group_carries_completions():
    # a *args GROUP converter (it has an option, so each occurrence
    # is windowed) with completions and a sole terminal: the repeat
    # position offers the converter's candidates
    from appeal.completion import completion_table
    def color(hue, *, bright=False):
        return hue
    color.completions = lambda prefix: ('red', 'green')
    def paint(*hues: color):
        return hues
    table = completion_table(build_plan(paint))
    assert table['repeat'] is color


# ---------------------------------------------------------------------
# batch 4: appeal/__init__.py--config layering shapes, Processor
# edges, registration errors, mcp/standalone entry points, repl


def test_config_vet_refusals():
    # each mis-aimed config key gets its own diagnosis
    def g1(a: int = 0, *, deep=False):
        return (a, deep)
    def g2(b: int = 0, *, deep=False):
        return (b, deep)
    app = Appeal(name='cfg')
    cfg = {}
    app.config = cfg
    @app.global_command()
    def top(src=None, *, verbose=False, x: g1 = None, y: g2 = None):
        return (src, verbose)
    @app.command()
    def go(dest, *, level: int = 0):
        return dest
    cases = (
        ({'deep': True}, AppealDataError, "put it in the 'x' section"),
        ({'go': 1}, AppealDataError, 'is a command'),
        ({'dest': 'a'}, AppealDataError, "of 'go'"),
        ({'level': 3}, AppealDataError, "option of 'go'"),
        ({'nowhere': 1}, AppealDataError, "isn't an option"),
        )
    for config, exc, complaint in cases:
        cfg.clear(); cfg.update(config)
        try:
            app.process(['go', 'd']).result
            assert False, 'expected %s for %r' % (exc.__name__, config)
        except exc as e:
            assert complaint in str(e), (config, str(e))
    # a group's section must be a mapping: refused under strict,
    # skipped under lenient
    strict = Appeal(name='cfg', config={'x': 5})
    @strict.precommand()
    def top1(x: g1 = None):
        return x
    try:
        strict.process([]).result
        assert False
    except AppealDataError as e:
        assert str(e) == ("config: 'x' is a converter group; its section "
                          "must be a mapping, not 5"), e
    lenient = Appeal(name='cfg', config={'x': 5}, strict=False)
    @lenient.precommand()
    def top2(x: g1 = None):
        return x
    assert lenient.process([]).result is None
    # the refusal names the whole dotted section, however deep, for
    # a group in a positional slot and for a group option alike
    def inner(*, a: int = 0):
        return a
    def outer(deep: inner = None):
        return deep
    def outer_option(*, deep: inner = None):
        return deep
    def unrelated(*, z: int = 0):
        return z
    positional = Appeal(name='cfg', config={'a': 1})
    @positional.precommand()
    def main_p(u: unrelated = None, o: outer = None):
        return o
    option = Appeal(name='cfg', config={'a': 1})
    @option.precommand()
    def main_o(*, o: outer_option = None):
        return o
    for probe in (positional, option):
        try:
            probe.process([])
            assert False
        except AppealDataError as e:
            assert str(e) == ("config: 'a' is an option of 'o.deep'; "
                              "put it in the 'o.deep' section"), e
    # an owner two positional slots down, argv never entering either:
    # both keys nest to it and it's built once
    def inner2(*, a: int = 0, b: int = 0):
        return (a, b)
    def outer2(deep: inner2 = None, *, c: int = 0):
        return (deep, c)
    app2 = Appeal(name='cfg', config={'o': {'deep': {'a': 1, 'b': 2}, 'c': 3}})
    @app2.precommand()
    def main2(o: outer2 = None):
        return o
    assert app2.process([]).result == ((1, 2), 3)


def test_required_shared_forward_checked_in_its_own_era():
    # Astra D03's open question, ruled (Larry, 2026-09-11): a required
    # option is owed at the end of ITS era, shared forward or not--a
    # later occurrence in the line doesn't rescue the head
    app = Appeal(name='prog', default_mappings=None, stylesheet=False)
    @app.precommand(share=True)
    def head(*, token):
        return token
    @app.command()
    def build():
        return 'built'
    assert app.process(['--token', 'abc', 'build']).result == 'built'
    try:
        app.process(['build', '--token', 'abc'])
        assert False
    except UsageError as e:
        assert "missing option '--token'" in str(e), e


def test_plain_stylesheet_knob():
    # Appeal(stylesheet=, plain_stylesheet=) (Larry, 2026-09-12): the
    # first paints a stream that wants color, the second one that
    # doesn't--each verbatim in its slot.  The tests' stdout is a
    # capture, so only the plain slot ever paints here.
    import io, contextlib, re
    from big.markdown import markdown_defaults
    from big.stylesheet import (StyleSheet, ansi_16_color_palette,
                                transforms)
    loud = (markdown_defaults | transforms | ansi_16_color_palette
            | StyleSheet(appeal.appeal_theme))
    def page(**knobs):
        app = Appeal(name='knob', default_mappings=None, **knobs)
        @app.precommand()
        def knob(target):
            "Turn it."
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            app.help()
        return out.getvalue()
    assert '\x1b[' not in page()
    assert '\x1b[' not in page(stylesheet=loud)          # the color slot: unused
    assert '\x1b[' in page(plain_stylesheet=loud)        # the plain slot: used
    assert '\x1b[' not in page(stylesheet=False, plain_stylesheet=None)
    # the error path rides the same pair
    app = Appeal(name='knob', default_mappings=None, plain_stylesheet=loud)
    @app.precommand()
    def knob(target):
        pass
    err = io.StringIO()
    app.errors = err
    try:
        app.main(['--nope'])
    except SystemExit:
        pass
    assert '\x1b[' in err.getvalue(), err.getvalue()
    # subcommand nodes copy both knobs
    app = Appeal(name='knob', default_mappings=None, stylesheet=loud,
                 plain_stylesheet=loud)
    @app.command('db')
    def db():
        pass
    @app.command('db').command()
    def migrate():
        pass
    app._compile_all()
    node = app.command('db')
    assert node.plain_stylesheet is loud and node.stylesheet is loud
    # the placeholder shape is baked into layout: two sheets that
    # disagree on argument_decoration are refused; two that agree, or
    # one alone, decide it
    bare = (markdown_defaults | transforms | ansi_16_color_palette
            | StyleSheet(dict(appeal.uncolored_theme,
                              argument_decoration=('T', 'T'))))
    decolor = lambda s: re.sub('\x1b\\[[0-9;]*m', '', s)
    assert 'usage: knob target' in decolor(page(plain_stylesheet=bare))
    assert 'usage: knob target' in decolor(page(stylesheet=bare))
    assert 'usage: knob target' in decolor(page(stylesheet=bare,
                                                plain_stylesheet=bare))
    # a sheet with no argument_decoration entry at all says nothing
    assert Appeal(name='k', plain_stylesheet=StyleSheet({}))._decoration_entry() is None
    try:
        page(stylesheet=loud, plain_stylesheet=bare)
        assert False
    except AppealConfigurationError as e:
        assert 'disagree on argument_decoration' in str(e), e


def test_composable_documentation_2026_09_12():
    # Larry's rulings on documentation composability (2026-09-12):
    # the textual model--a parent documents a child as if the child's
    # docstring were inserted as the entry's definition.
    import contextlib, io
    from big.stylesheet import strip_styles
    from appeal.presentation import merge_docs
    plain = lambda rows: [(strip_styles(d), _lines(l), [(k, plain(r)) for k, r in n])
                          for d, l, n in rows]
    def corpus(f, **decor):
        app = Appeal(name='t', stylesheet=False)
        for name, kw in decor.items():
            f = app.argument(name, **kw)(f)
        return merge_docs(build_plan(f, decorations=app._decorations))
    def refuses(f, *needles):
        try:
            merge_docs(build_plan(f))
        except AppealConfigurationError as e:
            for needle in needles:
                assert needle in str(e), f'{needle!r} not in {e}'
            return
        assert False, f'expected AppealConfigurationError for {f.__name__}'

    def option(x, y, *, color='red'):
        """
        The converter's own docs.

        # Arguments
        x
        : Converter says: x.
        y
        : Converter says: y.

        # Options
        color
        : Converter says: color.
        """
    # A1: an Options entry REPLACES the converter's docstring whole
    def a1(a, b, *, option: option = None):
        """
        A1.

        # Options
        option
        : Command says: my own words for option.
        """
    (row,) = plain(corpus(a1)['options'])
    assert row == ('-o|--option <X> <Y>', ['Command says: my own words for option.'], [])
    # A2: the entry is a docstring in miniature: its nested sections
    # document the converter, in the converter's own vocabulary
    def a2(a, b, *, option: option = None):
        """
        A2.

        # Options
        option
        : Command says: option.

          # Options
          color
          : Command says: color, rewritten.
        """
    (row,) = plain(corpus(a2)['options'])
    assert row[1] == ['Command says: option.']
    assert row[2] == [('options', [('-c|--color <COLOR>', ['Command says: color, rewritten.'], [])])]
    # A2b: the converter's name is NOT addressable flat from the parent
    def a2b(a, b, *, option: option = None):
        """
        # Options
        color
        : nope.
        """
    refuses(a2b, "'color' (in the Options: section) is not a parameter of 'a2b'",
            "did you mean 'option.color'")
    # ...and the dotted path reaches it, surgically: option's own
    # docstring stands, one row overridden
    def a2p(a, b, *, option: option = None):
        """
        # Options
        option.color
        : Command says: color, by path.
        """
    (row,) = plain(corpus(a2p)['options'])
    assert row[1] == ["The converter's own docs."]
    assert row[2][1] == ('options', [('-c|--color <COLOR>', ['Command says: color, by path.'], [])]), row
    def a2z(a, b, *, option: option = None):
        """
        # Options
        zed
        : nope.
        """
    refuses(a2z, "'zed' (in the Options: section) is not a parameter of 'a2z'")
    # a nested section under an option that takes no converter
    def a2c(a, *, flag=False):
        """
        # Options
        flag
        : A flag.

          # Options
          deeper
          : nope.
        """
    refuses(a2c, "'flag'", "takes no converter to document")
    # an Arguments entry documents the operand: no sections of its own
    def a2d(a, *, flag=False):
        """
        # Arguments
        a
        : The a.

          # Options
          deeper
          : nope.
        """
    refuses(a2d, "'a'", "an argument's entry documents the operand",
            "@app.argument('a', doc=...)")

    # B: a merged positional group's option IS in the parent's table,
    # so a flat entry documents it; the parent's own name shadows
    def stuff(x, y, *, color='red'):
        """
        Stuff.

        # Options
        color
        : Stuff says: color.
        """
    def b2(a, b, stuff: stuff):
        """
        # Options
        stuff.color
        : Command says: stuff's --color, rewritten.
        """
    assert plain(corpus(b2)['options']) == \
        [('-c|--color <COLOR>', ["Command says: stuff's --color, rewritten."], [])]
    def b2flat(a, b, stuff: stuff):
        """
        # Options
        color
        : nope: not mine.
        """
    refuses(b2flat, "'color' (in the Options: section) is not a parameter of 'b2flat'",
            "did you mean 'stuff.color'")
    def b(a, b, color, stuff: stuff):
        """
        # Options
        color
        : nope.
        """
    refuses(b, "'color'", "is an argument, not an option")

    # C: two positional colors, each documented by its own function--
    # a bare name is the command's own; the converter's is a path away
    def stuffc(x, y, color='red'):
        """
        Stuffc.

        # Arguments
        color
        : Stuffc says: color.
        """
    def c(a, b, color, stuff: stuffc):
        """
        # Arguments
        color
        : Command says: color.
        """
    assert plain(corpus(c)['arguments']) == [
        ('<A>', [], []), ('<B>', [], []), ('<COLOR>', ['Command says: color.'], []),
        ('<X>', [], []), ('<Y>', [], []), ('<COLOR>', ['Stuffc says: color.'], [])]
    # two merged siblings with the same name: neither is the parent's
    # own, and each has its path
    def c_twins(first: stuffc, second: stuffc):
        """
        # Arguments
        color
        : which?
        """
    refuses(c_twins, "'color' (in the Arguments: section) is not a parameter of 'c_twins'",
            "did you mean one of 'first.color', 'second.color'")
    def c_paths(first: stuffc, second: stuffc):
        """
        # Arguments
        first.color
        : The first.
        second.color
        : The second.
        """
    rows = plain(corpus(c_paths)['arguments'])
    assert rows[2] == ('<COLOR>', ['The first.'], []) and rows[5] == ('<COLOR>', ['The second.'], []), rows

    # the degenerate converter tree: the operand wears the OUTERMOST
    # single-positional parameter's name, on the usage line and in
    # the table alike; its documentation is the nearest that speaks
    def base_thingy(base):
        """
        # Arguments
        base
        : The basis for all thingies.
        """
    def modified_thingy(modified: base_thingy):
        """
        # Arguments
        modified
        : A modified version of a base thingy.
        """
    def cmd(thingy: modified_thingy):
        "Does something with the thingy you supply."
    plan = build_plan(cmd)
    assert strip_styles(plan.usage()) == 'cmd <THINGY>'
    assert plain(merge_docs(plan)['arguments']) == \
        [('<THINGY>', ['A modified version of a base thingy.'], [])]
    def cmd2(thingy: modified_thingy):
        """
        # Arguments
        thingy
        : The command's own words.
        """
    assert plain(corpus(cmd2)['arguments']) == [('<THINGY>', ["The command's own words."], [])]
    # ...and a converter that wrote no Arguments section documents
    # its one operand with its prose
    def modified_prose(modified: base_thingy):
        "A modified thingy, in prose."
    def cmd3(thingy: modified_prose):
        pass
    assert plain(corpus(cmd3)['arguments']) == [('<THINGY>', ['A modified thingy, in prose.'], [])]
    def cmd4(thingy: base_thingy):
        pass
    assert plain(corpus(cmd4)['arguments']) == [('<THINGY>', ['The basis for all thingies.'], [])]
    # the single-positional prose rule, plainly
    def path(path):
        "A confirmed extant path on the filesystem."
    def copy(src: path, dst: path):
        "Makes a copy of a file on disk."
    assert plain(corpus(copy)['arguments']) == [
        ('<SRC>', ['A confirmed extant path on the filesystem.'], []),
        ('<DST>', ['A confirmed extant path on the filesystem.'], [])]
    # a converter that WROTE an Arguments section (even empty) is
    # documented by it alone; and an option row keeps the prose for
    # itself--its one oparg gets nothing
    def path2(path):
        """
        A path.

        # Arguments
        """
    def copy2(src: path2):
        pass
    assert plain(corpus(copy2)['arguments']) == [('<SRC>', [], [])]
    def copy3(*, src: path = None, count: int = 0):
        pass
    assert plain(corpus(copy3)['options']) == [
        ('-s|--src <SRC>', ['A confirmed extant path on the filesystem.'], []),
        ('-c|--count <COUNT>', [], [])]
    def copy4(*, src: path2 = None):
        pass
    assert plain(corpus(copy4)['options']) == [('-s|--src <SRC>', [], [])]

    # doc=: the parent supplies the converter's docstring, read in the
    # converter's own context
    replacement = """
        Replaced stuff.

        # Arguments
        color
        : Replacement says: stuffc's color.
        """
    def c_doc(a, b, color, stuff: stuffc):
        """
        # Arguments
        color
        : Command says: color.
        """
    rows = plain(corpus(c_doc, stuff={'doc': replacement})['arguments'])
    assert rows[2] == ('<COLOR>', ['Command says: color.'], [])
    assert rows[5] == ('<COLOR>', ["Replacement says: stuffc's color."], [])
    # ...on an option too, through @app.option(doc=); writing the
    # entry as well is two definitions
    app = Appeal(name='t', stylesheet=False)
    @app.command()
    @app.option('option', '-o', '--option', doc="Doc'd option.\n\n# Options\ncolor\n: Doc'd color.")
    def odoc(a, *, option: option = None):
        pass
    (row,) = plain(merge_docs(app.command('odoc').plan)['options'])
    assert row == ('-o|--option <X> <Y>', ["Doc'd option."],
                   [('options', [('-c|--color <COLOR>', ["Doc'd color."], [])])])
    @app.command()
    @app.option('option', '-o', '--option', doc="Doc'd option.")
    def otwice(a, *, option: option = None):
        """
        # Options
        option
        : Entry too.
        """
    try:
        merge_docs(app.command('otwice').plan)
        assert False
    except AppealConfigurationError as e:
        assert "'option' is documented twice" in str(e), e
    # doc= on a plain operand is its documentation; sections there
    # have nothing to document
    def leaf(a, b):
        pass
    assert plain(corpus(leaf, a={'doc': 'The a, by doc=.'})['arguments']) == \
        [('<A>', ['The a, by doc=.'], []), ('<B>', [], [])]
    try:
        corpus(leaf, b={'doc': 'B.\n\n# Options\nx\n: nope.'})
        assert False
    except AppealConfigurationError as e:
        assert "doc= for 'b' has sections" in str(e), e
    # doc= must name a parameter, and be a string; argument() wants
    # usage= or doc=; a converter can carry the decoration itself
    try:
        corpus(leaf, zzz={'doc': 'nope'})
        assert False
    except AppealConfigurationError as e:
        assert "doc= names parameter 'zzz'" in str(e), e
    try:
        app.argument('a', doc=5)(leaf)
        assert False
    except AppealConfigurationError as e:
        assert 'must be a string' in str(e), e
    try:
        app.argument('a')
        assert False
    except AppealConfigurationError as e:
        assert 'give usage= or doc=' in str(e), e
    app2 = Appeal(name='t', stylesheet=False)
    @app2.argument('x', doc='The x, said by stuff itself.')
    def stuff2(x, y):
        pass
    @app2.command()
    def uses(s: stuff2):
        pass
    assert plain(merge_docs(app2.command('uses').plan)['arguments']) == \
        [('<X>', ['The x, said by stuff itself.'], []), ('<Y>', [], [])]
    # the whole page renders (the usage line agrees with the table)
    app3 = Appeal(name='t', stylesheet=False)
    app3.command()(cmd)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app3.main(['cmd', '--help'])
        except SystemExit:
            pass
    assert 'usage: t cmd [-h|--help] <THINGY>' in out.getvalue()
    assert '<THINGY>  A modified version of a base thingy.' in out.getvalue()


def test_underscore_only_on_optional_options():
    # Larry, 2026-09-12 (foot down): a leading underscore means
    # "ignore me", permitted ONLY on a keyword-only parameter with a
    # default.  Every other kind has to come from the command line.
    def fine(x, *, _verbose=False):
        return (x, _verbose)
    assert build_plan(fine) is not None
    def kw_required(x, *, _token): pass
    def positional(_x, y): pass
    def positional_default(x, _y=1): pass
    def var_positional(*_rest): pass
    def var_keyword(**_extra): pass
    for f, param in ((kw_required, '_token'), (positional, '_x'),
                     (positional_default, '_y'), (var_positional, '_rest'),
                     (var_keyword, '_extra')):
        try:
            build_plan(f)
            assert False, f.__name__
        except AppealConfigurationError as e:
            assert str(e) == (f"{param!r}: the \"ignore me\" leading "
                              f"underscore on a parameter name is only "
                              f"allowed for keyword-only parameters with "
                              f"default values"), e


def test_dotted_paths_2026_09_16():
    # Larry, 2026-09-16: a parameter name in @app.argument, @app.option
    # and the Arguments/Options sections may be a dotted PATH from the
    # decorated function--copy.src--walking parameter names into the
    # converters; a bare name is the function's own parameter only.
    # Nearer the command wins, whole; a path that names nothing on the
    # page is refused; it's all per use.
    from big.stylesheet import strip_styles
    from appeal.presentation import merge_docs
    plain = lambda rows: [(strip_styles(d), _lines(l), [(k, plain(r)) for k, r in n])
                          for d, l, n in rows]
    def refuses(thunk, *needles):
        try:
            thunk()
            assert False, 'expected AppealConfigurationError'
        except AppealConfigurationError as e:
            for needle in needles:
                assert needle in str(e), f'{needle!r} not in {e}'

    def path(p):
        "A confirmed extant path on the filesystem."
    def copy(src: path, dst: path):
        "Makes a copy of a file on disk."
    def edit(file: path, editor: path):
        "Edits a file on disk using a particular editor."
    def stuff(x, y, *, color='red'):
        "Stuff."
    def option(x, y, *, color='red'):
        """
        The converter's own docs.

        # Options
        color
        : Converter says: color.
        """

    def built(f, *decorations):
        app = Appeal(name='files', stylesheet=False)
        app.argument('p', usage='file')(path)
        for kind, args, kw in decorations:
            f = getattr(app, kind)(*args, **kw)(f)
        app.command()(f)
        return app, app.command(f.__name__).plan
    def usage(f, *decorations):
        return strip_styles(built(f, *decorations)[1].usage())

    # Larry's A and B: copy's own rename is outranked by workflow's,
    # and path's by both
    def workflow(copy: copy, edit: edit):
        "Copies a file, then edits a file."
    assert usage(workflow) == 'files workflow <SRC> <DST> <FILE> <EDITOR>'
    app = Appeal(name='files')
    app.argument('src', usage='fizzle')(copy)
    app.argument('copy.src', usage='boozle')(workflow)
    app.command()(workflow)
    assert strip_styles(app.command('workflow').plan.usage()) == \
        'files workflow <BOOZLE> <DST> <FILE> <EDITOR>'
    assert usage(workflow, ('argument', ('copy.src',), {'usage': 'boozle'})) == \
        'files workflow <BOOZLE> <DST> <FILE> <EDITOR>'
    # three levels down, and the middle level's own opinion outranked
    def mid(copy: copy, tag=''):
        "Mid."
    def top(mid: mid):
        "Top."
    assert usage(top, ('argument', ('mid.copy.dst',), {'usage': 'target'})) == \
        'files top <SRC> <TARGET> [<TAG>]'
    app = Appeal(name='files')
    app.argument('copy.dst', usage='mine')(mid)
    app.argument('mid.copy.dst', usage='target')(top)
    app.command()(top)
    assert strip_styles(app.command('top').plan.usage()) == 'files top <SRC> <TARGET> [<TAG>]'

    # options by path: remap, unmap; another use is untouched
    def w1(a, stuff: stuff): pass
    assert usage(w1, ('option', ('stuff.color', '--hue'), {})) == \
        'files w1 <A> [--hue <COLOR>] <X> <Y>'
    assert usage(w1, ('option', ('stuff.color',), {})) == 'files w1 <A> <X> <Y>'
    app = Appeal(name='files')
    app.option('stuff.color')(w1)
    app.command()(w1)
    @app.command()
    def w0(stuff: stuff): pass
    assert strip_styles(app.command('w1').plan.usage()) == 'files w1 <A> <X> <Y>'
    assert strip_styles(app.command('w0').plan.usage()) == 'files w0 [-c|--color <COLOR>] <X> <Y>'
    # ...and into a group OPTION's converter, and a *args window's
    def w2(a, *, option: option = None): pass
    assert usage(w2, ('option', ('option.color', '--hue'), {})) == \
        'files w2 [-o|--option [--hue <COLOR>] <X> <Y>] <A>'
    def w3(*items: stuff): pass
    assert usage(w3, ('option', ('items.color', '--hue'), {})) == \
        'files w3 [[--hue <COLOR>] <X> <Y>]...'

    # refusals: nothing there, a leaf, a chain the outer name owns, a
    # two-word parameter, a bare name that is someone else's
    refuses(lambda: usage(workflow, ('argument', ('nope.x',), {'usage': 'X'})),
            "a dotted path starts at parameter(s) 'nope', which 'workflow' doesn't have")
    refuses(lambda: usage(workflow, ('argument', ('src',), {'usage': 'X'})),
            "@argument names parameter(s) 'src', which 'workflow' doesn't have",
            "(did you mean 'copy.src'?)")
    def twins(first: copy, second: copy): pass
    refuses(lambda: usage(twins, ('argument', ('src',), {'usage': 'X'})),
            "did you mean one of 'first.src', 'second.src'")
    def counted(count: int, stuff: stuff): pass
    refuses(lambda: usage(counted, ('argument', ('count.x',), {'usage': 'X'})),
            "'count.x' reaches nothing", "'count' takes no converter with parameters")
    refuses(lambda: usage(counted, ('option', ('stuff.color.x', '--zed'), {})),
            "'color.x' reaches nothing")
    refuses(lambda: usage(workflow, ('argument', ('copy.src.p',), {'usage': 'X'})),
            "renaming 'src.p' names nothing on the page",
            "'src' stands for that one word, and names it; rename 'src' instead")
    refuses(lambda: usage(workflow, ('argument', ('copy',), {'usage': 'X'})),
            "renames 'copy', which stands for 2 words")
    refuses(lambda: usage(workflow, ('argument', ('src',), {'doc': 'X'})),
            "doc= names parameter 'src'", "(did you mean 'copy.src'?)")

    # doc= by path, read in the converter's own context; a leaf's doc
    # from above; sections aimed at a leaf refused
    app, plan = built(workflow, ('argument', ('copy.src',),
                                 {'doc': 'The source, said by workflow.'}))
    assert plain(merge_docs(plan)['arguments'])[0] == \
        ('<SRC>', ['The source, said by workflow.'], [])
    app, plan = built(w1, ('argument', ('stuff.x',), {'doc': 'The x, from w1.'}))
    assert plain(merge_docs(plan)['arguments'])[1] == ('<X>', ['The x, from w1.'], [])
    app, plan = built(w1, ('argument', ('stuff.x',), {'doc': 'X.\n\n# Options\nz\n: nope.'}))
    refuses(lambda: merge_docs(plan), "doc= for 'x' has sections")

    # docstring sections by path
    def d1(a, stuff: stuff):
        """
        # Arguments
        stuff.x
        : The x, from d1.

        # Options
        stuff.color
        : The color, from d1.
        """
    app, plan = built(d1)
    corpus = merge_docs(plan)
    assert plain(corpus['arguments'])[1] == ('<X>', ['The x, from d1.'], [])
    assert plain(corpus['options']) == [('-c|--color <COLOR>', ['The color, from d1.'], [])]
    # a dotted entry through an OPTION, carrying sections: the whole
    # docstring for that option's converter
    def d2(a, mid: mid, *, option: option = None):
        """
        # Options
        option
        : Plain words for option.

        # Arguments
        mid.copy.src
        : Deep source.
        """
    app, plan = built(d2)
    corpus = merge_docs(plan)
    assert plain(corpus['arguments'])[1] == ('<SRC>', ['Deep source.'], [])
    def d3(a, m: 'mid2' = None): pass
    def mid2(x, *, option: option = None):
        "Mid2."
    def d4(a, m: mid2):
        """
        # Options
        m.option
        : Words for option, from d4.

          # Options
          color
          : Words for color, from d4.
        """
    app, plan = built(d4)
    (row,) = plain(merge_docs(plan)['options'])
    assert row == ('-o|--option <X> <Y>', ['Words for option, from d4.'],
                   [('options', [('-c|--color <COLOR>', ['Words for color, from d4.'], [])])]), row
    # refusals in sections
    def e1(a, count: int, stuff: stuff):
        """
        # Arguments
        count.x
        : nope.
        """
    refuses(lambda: merge_docs(built(e1)[1]), "'count' takes no converter with parameters")
    def e2(a, stuff: stuff):
        """
        # Arguments
        nope.x
        : nope.
        """
    refuses(lambda: merge_docs(built(e2)[1]), "'nope' is not a parameter of 'e2'")
    def e3(a, stuff: stuff):
        """
        # Arguments
        stuff.zzz
        : nope.
        """
    refuses(lambda: merge_docs(built(e3)[1]), "'stuff.zzz' (in the Arguments: section) is not a parameter of 'stuff'")
    def e4(a, *, flag=False):
        """
        # Options
        flag.x
        : nope.
        """
    refuses(lambda: merge_docs(built(e4)[1]), "'flag' takes no converter with parameters")
    def base_thingy(base): "Base."
    def modified_thingy(modified: base_thingy): "Modified."
    def e5(thingy: modified_thingy):
        """
        # Arguments
        thingy.modified
        : nope.
        """
    refuses(lambda: merge_docs(built(e5)[1]),
            "'thingy.modified' (in the Arguments: section) documents nothing on the page")
    def e6(a, mid: mid):
        """
        # Arguments
        x
        : nope.
        """
    refuses(lambda: merge_docs(built(e6)[1]), "'x' (in the Arguments: section) is not a parameter of 'e6'")
    def e7(a, stuff: stuff):
        """
        # Arguments
        stuff.x
        : Twice.
        """
    app, plan = built(e7, ('argument', ('stuff.x',), {'doc': 'Twice.'}))
    refuses(lambda: merge_docs(plan), "'stuff.x' is documented twice")
    def e8(a, *, flag=False):
        """
        # Options
        flag
        : A flag.

          # Options
          deeper
          : nope.
        """
    refuses(lambda: merge_docs(built(e8)[1]), "'flag' takes no converter to document")
    # suggestions search through option converters too, and a section
    # step through an unknown name is refused
    def e9(a, *, option: option = None): pass
    refuses(lambda: usage(e9, ('argument', ('color',), {'usage': 'X'})),
            "(did you mean 'option.color'?)")
    def deep(a, *, option: option = None):
        "Deep."
    def e10(a, *, d: deep = None):
        """
        # Options
        color
        : nope.
        """
    refuses(lambda: merge_docs(built(e10)[1]), "(did you mean 'd.option.color'?)")
    def e11(a, stuff: stuff):
        """
        # Options
        stuff.nope.x
        : nope.
        """
    refuses(lambda: merge_docs(built(e11)[1]), "'nope' is not a parameter of 'stuff'")
    def e12(a, m: mid2, *, flag=False): pass
    refuses(lambda: usage(e12, ('argument', ('color',), {'usage': 'X'})),
            "(did you mean 'm.option.color'?)")
    refuses(lambda: usage(e12, ('argument', ('option',), {'usage': 'X'})),
            "(did you mean 'm.option'?)")
    refuses(lambda: usage(e12, ('argument', ('zzz',), {'usage': 'X'})),
            "which 'e12' doesn't have")
    def e13(a, m: mid2, *, flag=False):
        """
        # Arguments
        zzz
        : nope.
        """
    refuses(lambda: merge_docs(built(e13)[1]), "'zzz' (in the Arguments: section) is not a parameter of 'e13'")
    def two(x, *, flag=False, option: option = None):
        "Two options."
    def e14(a, m: two):
        """
        # Options
        m.option.color
        : Through the second option.
        """
    rows = plain(merge_docs(built(e14)[1])['options'])
    assert rows[1][2] == [('options', [('-c|--color <COLOR>', ['Through the second option.'], [])])], rows


def test_double_dash_before_a_command_word_is_consumed_once():
    # Larry, 2026-09-18: the first `--` is the marker; every `--` after
    # it is an ordinary token--an operand inside an era, and where a
    # command word goes, a word nobody has
    app = Appeal(name='tool', stylesheet=False)
    @app.command()
    def cmd(x='dflt'):
        return ('cmd', x)
    @app.command()
    def echo(*args):
        return list(args)
    assert app.process(['echo', '--', '--', '--', 'hello', '--', '--']).result == \
        ['--', '--', 'hello', '--', '--']
    assert app.process(['--', 'cmd']).result == ('cmd', 'dflt')
    for argv in (['--', '--', 'cmd'], ['--'] * 14 + ['cmd']):
        try:
            app.process(argv)
            assert False, argv
        except UsageError as e:
            assert str(e).startswith("unknown command '--'"), e
    # after the word, `--` is the word's own era's business
    assert app.process(['--', 'cmd', '--', '--x']).result == ('cmd', '--x')


def test_help_hint_names_the_best_way_in():
    # the pointer under a global usage trailer (Larry, 2026-09-18): the
    # `help` command, else --help, else -h, else nothing--at the root
    # and at a subcommand set alike
    def program(mappings):
        app = Appeal(name='tool', stylesheet=False, default_mappings=mappings)
        @app.command()
        def build(target): "Build."
        @app.command('db')
        def db(): "Db."
        @app.command('db').command()
        def start(): "Start."
        return app
    def err(app, argv):
        e = io.StringIO(); app.errors = e
        try:
            app.main(argv)
        except SystemExit:
            pass
        return e.getvalue().splitlines()[-1]
    def only_options(app): app.map_help_options('-h', '--help')
    def only_h(app): app.map_help_options('-h')
    cases = (
        (appeal.default_global_mappings, "(run 'tool help' for a list of commands)",
                                         "(run 'tool help db' for a list of commands)"),
        (only_options, "(run 'tool --help' for a list of commands)",
                       "(run 'tool db --help' for a list of commands)"),
        # a command node's help strings come from ITS policy
        # (default_command_mappings: -h and --help), not the program's
        (only_h, "(run 'tool -h' for a list of commands)",
                 "(run 'tool db --help' for a list of commands)"),
        (None, 'usage: tool <COMMAND>', 'usage: tool db [<COMMAND>]'),
        )
    for mappings, at_root, at_db in cases:
        app = program(mappings)
        assert err(app, ['buidl']) == at_root, (mappings, err(app, ['buidl']))
        assert err(app, ['db', 'strat']) == at_db, (mappings, err(app, ['db', 'strat']))


def test_anonymous_command_nodes():
    # Larry, 2026-09-18: app.command() with no word returns an ANONYMOUS
    # node, named by the function that bodies it--whenever that
    # happens.  Subcommands and a default may be hung on it first.
    def program(order):
        ran = []
        app = Appeal(name='t', stylesheet=False)
        stash = app.command()
        if order == 'body first':
            @stash
            def stash_body(): ran.append('stash')
        @stash.command()
        def drop(): ran.append('drop')
        @stash.default()
        @stash.command()
        def list(*words): ran.append(('list',) + words)
        if order == 'body last':
            @stash
            def stash_body(): ran.append('stash')
        return app, ran
    for order in ('body first', 'body last'):
        app, ran = program(order)
        app.process(['stash-body'])
        assert ran == ['stash', ('list', 'stash-body')], (order, ran)
        ran.clear()
        app.process(['stash-body', 'drop'])
        assert ran == ['stash', 'drop'], (order, ran)
    # the everyday order still bodies an existing node: app.command('db')
    # first, @app.command() def db() after--and the decorator's knobs
    # land on that node
    app = Appeal(name='t', stylesheet=False)
    db = app.command('db')
    @db.command()
    def start(): return 'start'
    @app.command(repeat=True, restriction='hidden', default_mappings=None)
    def db(): return 'db'
    node = app.command('db')
    assert node._node_repeat and node._node_restriction == 'hidden'
    assert node._command_mappings is None
    assert app.process(['db', 'start']).result == 'start'
    assert 'db' not in app._visible_table()
    # an anonymous node that already carries subcommands can't take an
    # existing word: that would be two nodes for one word
    app = Appeal(name='t', stylesheet=False)
    app.command('db')
    other = app.command()
    @other.command()
    def sub(): pass
    try:
        @other
        def db(): pass
        assert False
    except AppealConfigurationError as e:
        assert "command 'db' already exists under 't'" in str(e), e
    # one never bodied is refused when the program runs
    app = Appeal(name='t', stylesheet=False)
    @app.command()
    def real(): pass
    orphan = app.command()
    @orphan.command()
    def sub2(): pass
    try:
        app.process(['real'])
        assert False
    except AppealConfigurationError as e:
        assert "made with app.command() but never given a body" in str(e), e
    # a default vetted on an anonymous node knows its depth, not its word
    app = Appeal(name='t', stylesheet=False)
    anon = app.command()
    try:
        anon.default()(lambda: None)
        assert False
    except AppealConfigurationError as e:
        assert "here it is called with 1 word (the command words that reach it)" in str(e), e
    assert anon._prog() == 't ?'
    # ...and deeper: two words
    deep = app.command('a').command()
    try:
        deep.default()(lambda x, y, z: None)
        assert False
    except AppealConfigurationError as e:
        assert "takes 3; here it is called with 2 words" in str(e), e


def test_a_function_belongs_to_one_class():
    # membership by identity (ruled 2026-08-10): a function found in
    # two mounted classes has two possible selfs--refused by name
    # (Larry, 2026-09-18), never claimed by whichever came first
    app = Appeal(name='t', stylesheet=False)
    @app.command()
    def blasto(self):
        return type(self).__name__
    @app.precommand()
    class App1:
        def __init__(self): pass
        member = blasto
    @app.precommand()
    class App2:
        def __init__(self): pass
        member = blasto
    try:
        app.process(['blasto'])
        assert False
    except AppealConfigurationError as e:
        assert str(e) == ("'blasto' is a method of both 'App1' and 'App2'; "
                          "a command function belongs to one class"), e
    # the same class mounted twice (as the app and as a command) is one
    # owner, not a clash; two class precommands with their OWN methods
    # each bind their own instance
    app2 = Appeal(name='t', stylesheet=False)
    @app2.precommand()
    class One:
        def __init__(self): pass
        @app2.command()
        def first(self): return type(self).__name__
    @app2.precommand()
    class Two:
        def __init__(self): pass
        @app2.command()
        def second(self): return type(self).__name__
    assert app2.process(['first']).result == 'One'
    assert app2.process(['second']).result == 'Two'


def test_load_without_pathlib():
    # the pathlib leaves are recognized by identity via sys.modules;
    # a process that never imported pathlib has none to recognize
    import sys
    from appeal.load import _path_classes, read_mapping
    saved = sys.modules['pathlib']
    sys.modules['pathlib'] = None
    try:
        assert _path_classes() == ()
    finally:
        sys.modules['pathlib'] = saved


def test_config_inject_shapes():
    # every option kind's config shaping, through the whole
    # pipeline (defaults < config < argv)
    class Add(appeal.MultiOption):
        def __init__(self, default):
            self.total = 0
        def option(self, v: int):
            self.total += v
        def __call__(self):
            return self.total

    def pt(x: int, y: int):
        return (x, y)
    def box(w: int, h: int = 0):
        return (w, h)
    seen = []
    def make_app(cfg=None):
        app = Appeal(name='cfi')
        app.config = cfg
        @app.global_command()
        def top(*, tags: appeal.accumulator[str] = (), adds: Add = 0,
                spot: pt = None, corner: box = None, flag=False):
            seen.append((tuple(tags), adds, spot, corner, flag))
        @app.command()
        def go():
            seen.append('go')
        return app

    def drive(config):
        seen[:] = []
        make_app(config).process(['go']).result
        return seen[0]

    assert drive({'tags': ['a', 'b'], 'adds': [1, [2]],
                  'spot': [3, 4], 'corner': {'w': 5, 'h': 6},
                  'flag': True}) == \
        (('a', 'b'), 3, (3, 4), (5, 6), True)
    assert drive({'corner': [7, 8]})[3] == (7, 8)
    assert drive({'corner': 9})[3] == (9, 0)
    for config, complaint in (({'tags': 5}, 'sequence'),
                              ({'spot': 5}, 'sequence of 2'),
                              ({'corner': {'w': 1, 'zz': 2}}, 'zz')):
        try:
            drive(config)
            assert False, 'expected AppealDataError for %r' % (config,)
        except AppealDataError as e:
            assert complaint in str(e), (config, str(e))
    # and the fused main() spelling drives the same machinery
    seen[:] = []
    try:
        make_app({'flag': True}).main(['go'])
        code = 0
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
    assert code == 0 and seen[0][4] is True, (code, seen)


def test_refuse_orphan_uninspectable():
    # an uninspectable builtin: the orphan-method check shrugs
    # (build then complains its own way)
    app = Appeal(name='orph')
    app.command(name='ga')(getattr)
    try:
        app.command('ga').plan
    except Exception:
        pass


def test_registration_errors():
    # registering the same word twice REPLACES (v1, probed
    # 2026-07-18: redefinition wins, it doesn't error)
    app = Appeal(name='dup')
    app.command(name='x')(lambda: 'first')
    app.command(name='x')(lambda: 'second')
    assert app.process(['x']).result == 'second'
    app2 = Appeal(name='clash')
    @app2.global_command()
    def go():
        pass
    app2.command(name='go')(lambda: None)
    try:
        app2._table()
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'same name' in str(e)
    app3 = Appeal(name='empty')
    try:
        app3._table()
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'no commands' in str(e)
    try:
        app3.command('zzz').plan
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass


def test_plan_and_schema_properties():
    # .plan refuses a subcommand app; a global-only app's describe
    # describes the lone plan
    app = Appeal(name='props')
    @app.global_command()
    def top(x: int, *, verbose=False):
        return x
    assert app.plan is app.global_plan
    described = app.schema('appeal', '1.0')
    assert described['operands'][0]['name'] == 'x'
    # the bare-app 'mcp' flavor: one JSON Schema, keyed by the program
    js = app.schema('mcp', '2024-11-05')
    (word, entry), = js.items()
    assert entry['type'] == 'object' and 'x' in entry['properties'], js
    @app.command()
    def go():
        pass
    # app.plan is the head's plan, commands or not; a command's is on
    # its node (Larry, 2026-09-18: one spelling)
    assert app.plan is app.global_plan
    assert app.command('go').plan.name == 'go'
    app2 = Appeal(name='nope')
    @app2.command()
    def solo(dest):
        return dest
    try:
        app2.command('missing').plan
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'missing' in str(e)


def test_nested_class_repeat_and_parse_for():
    # a class command with claimed methods and repeat=True; its
    # _parse_for entry is the whole nested set, fused
    ran = []
    app = Appeal(name='nest')
    @app.command()
    def solo():
        ran.append('solo')
    db_command = app.command('db', repeat=True)
    @db_command
    class Db:
        def __init__(self, label):
            self.label = label
            ran.append(('db', label))
        @db_command.command()
        def wipe(self):
            ran.append(('wipe', self.label))
    proc = app.process(['db', 'main', 'wipe'])
    assert ran == [('db', 'main'), ('wipe', 'main')], ran
    # the instance log carries the parent class instance
    assert any(isinstance(i, Db) for c, i in proc.instances), proc.instances


def test_main_completion_reentry():
    # main() answers a shell-completion reentry before parsing
    app = Appeal(name='mainc')
    @app.command()
    def alpha(x: int):
        return x
    old_argv = sys.argv
    old_env = dict(os.environ)
    os.environ.update({'_APPEAL_COMPLETE': 'bash',
                       'COMP_WORDS': 'mainc\nal', 'COMP_CWORD': '1'})
    out = io.StringIO()
    try:
        sys.argv = ['mainc']
        with contextlib.redirect_stdout(out):
            try:
                app.main()
                code = 0
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 0
    finally:
        sys.argv = old_argv
        os.environ.clear()
        os.environ.update(old_env)
    assert code == 0
    assert 'alpha' in out.getvalue()


def test_repl_completer_and_interrupts():
    import builtins
    import readline

    captured = {}
    real_set_completer = readline.set_completer
    def capture(fn):
        captured['completer'] = fn
        real_set_completer(fn)

    def drive(app, feed_items, banner=None):
        feed = iter(feed_items)
        def fake_input(prompt=''):
            item = next(feed)
            if isinstance(item, type) and issubclass(item, BaseException):
                raise item
            return item
        old_input = builtins.input
        readline.set_completer = capture
        out = io.StringIO()
        try:
            builtins.input = fake_input
            with contextlib.redirect_stdout(out):
                app.repl(banner=banner)
        finally:
            builtins.input = old_input
            readline.set_completer = real_set_completer
        return out.getvalue()

    app = Appeal(name='rp')
    @app.command()
    def go(x: int):
        return x
    text = drive(app, [KeyboardInterrupt, 'go "', 'quit'], banner='hi')
    assert 'hi' in text
    assert 'error:' in text                    # the unbalanced quote
    # the captured completer, driven with canned readline state
    completer = captured['completer']
    old_buffer = readline.get_line_buffer
    old_begidx = readline.get_begidx
    try:
        readline.get_line_buffer = lambda: 'g'
        readline.get_begidx = lambda: 0
        assert completer('g', 0) == 'go'
        assert completer('g', 9) is None
        readline.get_line_buffer = lambda: '" g'
        readline.get_begidx = lambda: 2
        completer('g', 0)                      # shlex chokes: .split()
        app.complete = lambda words, prefix: 1 // 0
        assert completer('g', 0) is None       # completion never raises
    finally:
        del app.complete
        readline.get_line_buffer = old_buffer
        readline.get_begidx = old_begidx
    # a command whose BUILD is broken: the repl reports the
    # configuration error and keeps going
    app2 = Appeal(name='rp2')
    @app2.command()
    def broken(y: 42):
        return y
    text = drive(app2, ['broken 1', EOFError])
    assert 'configuration error:' in text


def _importable_global_app(directory, name):
    # emission refuses __main__ residents by design, so the
    # command lives in a real module
    module_path = os.path.join(directory, name + '_mod.py')
    with open(module_path, 'wt', encoding='utf-8') as f:
        f.write('def top(x: int, *, verbose=False):\n    return x\n')
    sys.path.insert(0, directory)
    try:
        import importlib
        module = importlib.import_module(name + '_mod')
    finally:
        sys.path.pop(0)
    app = Appeal(name=name)
    app.global_command()(module.top)
    return app


def test_man_page_trailing_blank():
    # prose whose lines end with blanks: the empty chunk is
    # skipped, not rendered as an empty paragraph
    from appeal.presentation import man_page
    corpus = {'summary': _blocks('S.'), 'documentation': _blocks('First.\n\n\n'),
              'arguments': [], 'options': [], 'commands': []}
    text = man_page('prog', corpus, 'prog [x]')
    assert 'First.' in text
    assert not text.rstrip().endswith('.PP')


def test_read_group_option_and_nesting_shapes():
    from appeal import read_mapping, read_iterable
    # Keys follow both declared nesting levels.
    def one(v: int, w: int = 0):
        return (v, w)
    def outer_g(g: one = None, z: int = 0):
        return (g, z)
    def f(og: outer_g = None):
        return og
    assert read_mapping(f, {'og': {'g': {'v': 5}}}) == ((5, 0), 0)
    # a repeat slot's nonterminal children, position-fed
    def pairfn(a: int, b: int):
        return (a, b)
    def rpt(*pts: pairfn):
        return pts
    assert read_iterable(rpt, [[[1, 2], [3, 4]]]) == [((1, 2), (3, 4))]
    # a group with a trailing operand (reserved past an absorbing
    # group), read from a sequence: the tail is reserved off the end
    def _absorb(*xs):
        return xs
    def tg(items: _absorb, k):
        return (items, k)
    def f2(g: tg):
        return g
    assert read_mapping(f2, {'g': ['x', 'kv']}) == (('x',), 'kv')
    def wh(x: int, *, deep: int = 0):
        return (x, deep)
    def f3(g: wh):
        return g
    assert read_mapping(f3, {'g': [5]}) == (5, 0)


# ---------------------------------------------------------------------
# batch 5: build.py--uninspectable callables, refusals by name,
# the odd converter shapes


def test_build_uninspectable_converters():
    # C callables without signatures: terminals, everywhere
    def f(x: getattr):
        return x
    plan = build_plan(f)
    from appeal.frontend import Terminal
    assert isinstance(plan.slots[0].child, Terminal)
    def g(*a: getattr):
        return a
    build_plan(g)
    def h(*, o: getattr = None):
        return o
    build_plan(h)


def test_build_kwargs_converter_is_group():
    # a **kwargs converter builds as a GROUP (v1): its positional
    # parameters are operands, and its @app.option declarations
    # deliver options into the kwargs sink (the sink is empty when
    # no options are declared)
    from appeal.frontend import Terminal
    def kw(a, **kws):
        return (a, kws)
    child = build_plan(lambda x: x, name='outer')  # sanity: a plain leaf
    assert isinstance(child.slots[0].child, Terminal)
    def f(x: kw):
        return x
    plan = build_plan(f)
    group = plan.slots[0].child
    assert not isinstance(group, Terminal)
    assert group.var_keyword == 'kws'


def test_build_option_annotation_refusals():
    def f(*, o: 42 = None):
        return o
    try:
        build_plan(f)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'callable' in str(e)
    # a multi-operand option converter with *args: refused by name
    def widen(x, y, *rest):
        return (x, y, rest)
    def g(*, o: widen = None):
        return o
    try:
        build_plan(g)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'positional' in str(e)


def test_build_option_group_via_inner_converter():
    # a converter whose parameter takes ANOTHER converter has its
    # own grammar: option-group, not a flat row
    def pairfn(a: int, b: int):
        return (a, b)
    def conv(spot: pairfn):
        return spot
    def f(*, o: conv = None):
        return o
    plan = build_plan(f)
    assert plan.options[0].kind == 'group'


def test_build_fold_leaf_shapes():
    # an Option class nested as an ELEMENT (a fold leaf): read
    # occurrences roll through option()
    from appeal import read_mapping

    class Bump(appeal.MultiOption):
        def __init__(self, default):
            self.n = 0
        def option(self):
            self.n += 1
        def __call__(self):
            return self.n

    class Move(appeal.Option):
        def __init__(self, default):
            self.spot = None
        def option(self, x: int, y: int):
            self.spot = (x, y)
        def __call__(self):
            return self.spot

    def f(b: Bump):
        return b
    assert read_mapping(f, {'b': [[], []]}) == 2
    def g(m: Move):
        return m
    assert read_mapping(g, {'m': [{'x': 1, 'y': 2}]}) == (1, 2)
    try:
        read_mapping(g, {'m': [{'x': 1}]})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert 'y' in str(e), e


def test_build_fold_element_multiparam():
    # An option method's child is a normal recursive Plan.
    def pairfn(a: int, b: int):
        return (a, b)

    class W(appeal.Option):
        def __init__(self, default):
            pass
        def option(self, spot: pairfn):
            pass
        def __call__(self):
            return None

    def f(*, w: W = None):
        return w
    plan = build_plan(f)
    assert plan.options[0].child.slots[0].child.callable is pairfn


def test_build_completions_and_probe_fallback():
    # completions on a multi-terminal converter: refused by name
    def wide(hue, shade):
        return (hue, shade)
    wide.completions = lambda prefix: ('a',)
    def f(x: wide):
        return x
    try:
        build_plan(f)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'wide' in str(e)
    # a wrapped nested class whose descriptor probe blows up:
    # the wrapper itself is the grammar
    class Inner:
        def __init__(self, n: int):
            self.n = n
    class Wrapper:
        __wrapped__ = Inner
        def __get__(self, obj, objtype=None):
            raise RuntimeError('no probe')
        def __call__(self, n: int):
            return Inner(n)
    wrapper = Wrapper()
    wrapper.__name__ = 'Inner'
    wrapper.__qualname__ = 'Wrapper.Inner'
    plan = build_plan(wrapper, name='Inner', method_of='Outer')
    assert plan.binds == 'Outer'


def test_build_repeat_group_refusals():
    # *args occurrences must be ABLE to consume an operand: an
    # all-keyword group has no positional to make progress with.
    # (An all-OPTIONAL positional builds now--greedy fill, ruled
    # 2026-08-05.)
    def hollow(*, deep=False):
        return deep
    def f(*occ: hollow):
        return occ
    try:
        build_plan(f)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass
    def lenient(a=1, *, deep=False):
        return (a, deep)
    def f2(*occ: lenient):
        return occ
    build_plan(f2)                       # G1's refusal is gone
    # a windowed group's option string clashing with the top
    # level's: position can't tell them apart--refused
    def rep(x, *, v=False):
        return (x, v)
    def g(*occ: rep, v=False):
        return occ
    try:
        build_plan(g)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass


def test_build_override_validation_and_names():
    from appeal.frontend import Decorations
    import functools
    def f(x, *, mode=''):
        return (x, mode)
    d = Decorations()
    # zero strings is LEGAL now (ruled 2026-07-25): the explicit
    # per-parameter unmap--configured, no rule, default fills
    d.add_option(f, 'mode', ())
    try:
        d.add_usage(f, 'mode', '')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass
    try:
        build_plan(functools.partial(lambda x: x))
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'name' in str(e)


def test_build_var_positional_option_class_refused():
    class Bump(appeal.Option):
        def __init__(self, default):
            pass
        def option(self):
            pass
        def __call__(self):
            return None
    def f(*occ: Bump):
        return occ
    try:
        build_plan(f)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass


def test_build_shared_converter_rule_dedupe():
    # the same converter on two slots: one child plan, one rule
    # set, visited once
    def child(p, *, o=False):
        return (p, o)
    def f(a: child, b: child):
        return (a, b)
    plan = build_plan(f)
    assert plan.slots[0].child is plan.slots[1].child


# ---------------------------------------------------------------------
# batch 6: codegen.py--emitter branches


def test_codegen_fill_name_collision():
    # two distinct converters with the same __name__: the second
    # fill function gets a numbered name
    ns1 = {}
    exec('def pt(x: int, y: int):\n    return (x, y)', ns1)
    ns2 = {}
    exec('def pt(x: str, y: str):\n    return (y, x)', ns2)
    def f(a: ns1['pt'], b: ns2['pt']):
        return (a, b)
    got = both(f, ['1', '2', 'p', 'q'])
    assert got == ('ok', ((1, 2), ('q', 'p'))), got


def test_codegen_forcing_and_flag_default():
    # a skippable group with options: giving one FORCES the group
    # (emitted both dry and live); an overridden flag keeps its
    # own default when absent
    from appeal.frontend import Decorations
    def g(a=1, *, deep=False):
        return (a, deep)
    def f(x, s: g = None, *, mode=''):
        return (x, s, mode)
    d = Decorations()
    d.add_option(f, 'mode', ('--loud',), annotation=bool,
                 default=False)
    got = both(f, ['X'], decorations=d)
    assert got == ('ok', ('X', None, '')), got
    got = both(f, ['X', '--deep'], decorations=d)
    assert got == ('ok', ('X', (1, True), '')), got
    got = both(f, ['X', '--loud', '2'], decorations=d)
    assert got == ('ok', ('X', (2, False), True)), got


def test_codegen_scoped_forcing():
    # scoped keys in the forcing condition: the interval model
    # decides whether an absent group was forced
    def g(a=1, *, deep=False):
        return (a, deep)
    def two(x: g = None, y: g = None):
        return (x, y)
    got = both(two, ['--deep', '5'])
    assert got == ('ok', ((5, True), None)), got
    got = both(two, ['--deep'])
    assert got == ('ok', ((1, True), None)), got


def test_codegen_kwargs_options():
    # @app.option declarations without matching parameters land in
    # **kwargs--and stay out of the call when absent (v1)
    from appeal.frontend import Decorations
    def f(x, **extras):
        return (x, extras)
    d = Decorations()
    d.add_option(f, 'zesty', ('--zesty',), annotation=str,
                 default=None)
    got = both(f, ['a', '--zesty', 'yes'], decorations=d)
    assert got == ('ok', ('a', {'zesty': 'yes'})), got
    got = both(f, ['a'], decorations=d)
    assert got == ('ok', ('a', {})), got


def test_codegen_option_group_counts():
    # an option group with optional operands emits a count check
    def og(x: int, y: int = 0):
        return (x, y)
    def f(*, where: og = None):
        return where
    got = both(f, ['--where', '1', '2'])
    assert got == ('ok', (1, 2)), got
    got = both(f, ['--where', '1'])
    assert got == ('ok', (1, 0)), got


# ---------------------------------------------------------------------
# batch 7: the core--the Option ABC,
# converters, themes, templates, vocabulary, streams


def test_option_abc_and_predicates():
    o = appeal.Option(None)
    for method in (o.option, o):        # render is __call__ now
        try:
            method()
            assert False, 'expected NotImplementedError'
        except NotImplementedError:
            pass


def test_windowed_option_kinds():
    # per-window merging: an Option (last-wins), flags, accumulation
    class At(appeal.Option):
        def __init__(self, default):
            self.v = default
        def option(self, v: int):
            self.v = v
        def __call__(self):
            return self.v

    def rep(x, *, at: At = None, flag=False,
            tags: appeal.accumulator[str] = ()):
        return (x, at, flag, tuple(tags))
    def f(*occ: rep):
        return occ
    got = both(f, ['a', '--at', '1', '--flag',
                   '--tags', 't1', '--tags', 't2'])
    assert got == ('ok', (('a', 1, True, ('t1', 't2')),)), got
    got = both(f, ['a', '--at', '1', '--at', '2'])   # repeatable: last wins
    assert got == ('ok', (('a', 2, False, ()),)), got


def test_converter_body_errors():
    # a converter body's ValueError is a polite usage error
    def spot(x: int, y: int):
        raise ValueError('bad combo')
    def f(*, where: spot = None):
        return where
    got = both(f, ['--where', '1', '2'])
    assert got[0] == 'usage' and 'not a valid spot' in got[1], got


def test_toy_multisplit_and_bytes_iter():
    # _toy_multisplit is snipped into the appeal core (stdlib-only, so
    # the core imports nothing from big); _iterate_over_bytes still
    # rides in for the render side
    from appeal.converters import _toy_multisplit
    from appeal.presentation import _iterate_over_bytes
    assert list(_iterate_over_bytes('ab')) == ['a', 'b']
    assert _toy_multisplit('a,b', ',') == [('a', ','), ('b', '')]
    assert _toy_multisplit(b'a,b', [b',']) == [(b'a', b','), (b'b', b'')]


def test_expand_tabs_pins():
    from appeal.presentation import expand_tabs
    assert expand_tabs('a\tb') == 'a       b'
    assert expand_tabs('nope') == 'nope'
    assert expand_tabs(b'a\tb') == b'a       b'
    assert expand_tabs('a\tb\nc\td') == 'a       b\nc       d'
    for bad in (dict(first_column=-1), dict(column=0, first_column=1),
                dict(column='x')):
        try:
            expand_tabs('a\tb', **bad)
            assert False, 'expected ValueError for %r' % (bad,)
        except ValueError:
            pass


def test_wrap_words_tabs_and_code():
    from appeal.presentation import split_text_with_code, wrap_words
    # tabs inside code lines expand at render time, on the page's
    # tab stops; prose tabs are word breaks that die on wrap
    s = 'first para\n\n    code\tline\n    x\ty\n\nlast para'
    words = split_text_with_code(s)
    text = wrap_words(words, margin=30)
    assert 'code        line' in text
    assert 'last para' in text
    got = wrap_words(split_text_with_code(b'a\n\n    c\td'), margin=20)
    assert b'c' in got
    for bad in (dict(code_indent='x'), dict(code_indent=-1)):
        try:
            split_text_with_code('s', **bad)
            assert False, 'expected an error'
        except (TypeError, ValueError):
            pass
    try:
        wrap_words(['x'], left_column=0)
        assert False, 'expected ValueError'
    except ValueError:
        pass


def test_merge_columns_more():
    from appeal.presentation import merge_columns, OverflowStrategy
    # a plain string column splits itself; tabs expand in place
    got = merge_columns(('ab\tc\nx', 6, 10), ('p\nq', 3, 5))
    assert got == 'ab      c  p\nx          q', repr(got)
    got = merge_columns((b'a\nb', 3, 5), (b'c', 3, 5))
    assert got == b'a     c\nb', repr(got)
    # adjacent overflows merge; DELAY pads after the overflow
    left = 'looooooooong1\nlooooooooong2\nshort'
    got = merge_columns((left.split('\n'), 5, 6),
                        (['r1', 'r2', 'r3'], 4, 6),
                        overflow_strategy=OverflowStrategy.DELAY_ALL,
                        overflow_after=1)
    assert got.endswith('short\n       r1\n       r2\n       r3'), repr(got)


def test_format_definition_list_more():
    from appeal.presentation import format_definition_list
    got = format_definition_list([(b'term', b'def')], margin=40)
    assert b'term' in got and b'def' in got
    got = format_definition_list([('t', 'a\tb')], margin=40)
    assert 't' in got
    got = format_definition_list([('t', 'd')], margin=40,
                                 definition_left_column=10)
    assert 'd' in got
    cases = (
        (([('t', 'd')],), dict(indent=42), TypeError),
        (([('t', 'd')],), dict(indent='a\nb'), ValueError),
        (([('t', 'd')],), dict(spacer=''), ValueError),
        (([('t', 'd')],), dict(spacer='\t'), ValueError),
        (([(42, 'd')],), {}, TypeError),
        (([('t\n', 'd')],), {}, ValueError),
        (([('t', 'd')],), dict(definition_left_column=0), ValueError),
        (([('t', 'd')],), dict(definition_left_column=2), ValueError),
        (([('t', 'd')],), dict(margin=3), ValueError),
        )
    for args, kwargs, exc in cases:
        try:
            format_definition_list(*args, **kwargs)
            assert False, 'expected %s for %r' % (exc.__name__, kwargs)
        except exc:
            pass


def test_theme_resolution_and_markup():
    from appeal.presentation import can_colorize, resolve_stylesheet
    from big.stylesheet import strip_styles
    assert can_colorize(file=object()) is False
    class FakeTTY(io.StringIO):
        def isatty(self):
            return True
    tty = FakeTTY()
    old_env = dict(os.environ)
    os.environ.pop('NO_COLOR', None)
    os.environ.pop('FORCE_COLOR', None)
    os.environ['TERM'] = 'xterm-256color'
    try:
        if can_colorize(file=tty):
            # False: no escapes even on a willing tty; None: the
            # ANSI 16 paint the error role
            assert '\x1b[' not in resolve_stylesheet(False, tty).render(
                '⦃error⦙error:⦄')
            assert '\x1b[' in resolve_stylesheet(None, tty).render(
                '⦃error⦙error:⦄')
            # the color slot's sheet is verbatim on a willing tty
            sentinel = resolve_stylesheet(None, tty)
            assert resolve_stylesheet(sentinel, tty) is sentinel
        # the plain slot's sheet is verbatim off one; the color slot's
        # never reaches a pipe
        sentinel = resolve_stylesheet(None, io.StringIO())
        assert resolve_stylesheet(None, io.StringIO(), sentinel) is sentinel
        assert resolve_stylesheet(sentinel, io.StringIO()) is not sentinel
    finally:
        os.environ.clear()
        os.environ.update(old_env)


def test_section_template_validation():
    # the single-template model (ruled 2026-08-01; {summary}
    # split out 2026-08-05; {topics} added 2026-09-19): seven
    # sections, each exactly once, nothing else in braces
    from appeal.presentation import parse_help_template
    cases = (
        'no placeholders at all',
        '{usage}\n{summary}\n{doc}\n{options}\n{arguments}\n'
        '{topics}',                                        # missing commands
        '{usage}\n{doc}\n{options}\n{arguments}\n'
        '{commands}\n{topics}',                            # missing summary
        '{usage}\n{summary}\n{doc}\n{options}\n{arguments}\n'
        '{commands}',                                      # missing topics
        '{usage}\n{summary}\n{doc}\n{options}\n{arguments}\n'
        '{commands}\n{commands}\n{topics}',                # duplicate
        '{usage}\n{summary}\n{doc}\n{options}\n{arguments}\n'
        '{commands}\n{topics}\n{zzz}',                     # unknown
        )
    for template in cases:
        try:
            parse_help_template(template)
            assert False, 'expected refusal: %r' % (template,)
        except AppealConfigurationError:
            pass
    # the parse: headers and indents fall out of the text
    parsed = parse_help_template(
        'usage: {usage}\n\n{summary}\n\n{doc}\n\nOpts:\n  {options}\n\n'
        'Args:\n  {arguments}\n\nCmds:\n  {commands}\n\nTopics:\n  {topics}')
    names = [n for n, _, _ in parsed]
    assert names == ['usage', 'summary', 'doc', 'options', 'arguments',
                     'commands', 'topics']
    by = {n: (h, i) for n, h, i in parsed}
    assert by['usage'][0] == 'usage: '
    assert by['options'][0] == '\n\nOpts:\n  '
    assert by['options'][1] == '  '


def test_vocabulary_validation():
    try:
        appeal.split('')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass
    try:
        appeal.validate()
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass
    clamped = appeal.validate_range(5, 10, clamp=True)
    assert clamped('3') == 5
    strict = appeal.validate_range(5, 10)
    try:
        strict('3')
        assert False, 'expected ValueError'
    except ValueError:
        pass
    try:
        appeal.mapping[int]
        assert False, 'expected TypeError'
    except TypeError:
        pass


def test_process_stream_edges():
    from appeal.converters import _ProcessStream
    class Cranky(io.StringIO):
        def flush(self):
            raise OSError('nope')
    ps = _ProcessStream(Cranky('a\nb\n'))
    assert list(iter(ps))
    ps.close()                      # the flush error is swallowed
    assert '_ProcessStream' in repr(ps)


# ---------------------------------------------------------------------
# batch 8: the core--token stream edges, completion internals,
# the MCP wire protocol


def test_completion_candidate_edges():
    app = Appeal(name='comp')
    @app.global_command()
    def top(*, trace=False):
        return trace
    @app.command()
    def go(x, *, level: int = 0):
        return x
    db_command = app.command('db')
    @db_command
    class Db:
        def __init__(self, label):
            self.label = label
        @db_command.command()
        def wipe(self):
            pass
    assert 'go' in app.complete([], 'g')
    assert app.complete(['go', 'a'], '') == []       # saturated
    assert app.complete(['go', '--nope'], '') == []  # unknown: no opinion
    assert '--level' in app.complete(['go'], '--le')
    assert app.complete(['go', '--level'], '') == [] # pending a value
    assert app.complete(['zzz'], '') == []           # half-typed nonsense
    assert app.complete(['zzz'], '-') == []
    assert 'wipe' in app.complete(['db', 'main'], 'w')


def test_completion_compact_short_options():
    # completion must read a compact short token the same way the parser
    # does: a flag keeps the bundle going, a value-option ends it (its
    # value attached in the same token, or--if nothing's attached--in the
    # following word).  Before the fix, completion saw only word[:2].
    app = Appeal(name='comp')
    @app.command()
    def go(x, *, verbose=False, all=False, num: int = 0):
        return x
    # a bundle of flags: BOTH are consumed, neither is re-offered.
    assert sorted(app.complete(['go', '-va'], '-')) == \
        ['--help', '--num', '-h', '-n']
    # an attached value satisfies the option--it's consumed, NOT pending,
    # so -n isn't re-offered and positionals aren't suppressed.
    assert sorted(app.complete(['go', '-n5'], '-')) == \
        ['--all', '--help', '--verbose', '-a', '-h', '-v']
    # a flag then a value-option with its value attached: both consumed.
    assert sorted(app.complete(['go', '-vn5'], '-')) == \
        ['--all', '--help', '-a', '-h']
    # a value-option with NOTHING attached opens a pending: the value is
    # the next word, so completion offers nothing here.
    assert app.complete(['go', '-vn'], '') == []
    # ...and the separated spelling behaves identically.
    assert app.complete(['go', '-n'], '') == []
    # an unknown char spoils the whole token (the parser would refuse
    # the line); completion just has no opinion about it.
    assert sorted(app.complete(['go', '-vz'], '-')) == \
        ['--all', '--help', '--num', '--verbose', '-a', '-h', '-n', '-v']


def test_parse_short_options_directly():
    from appeal.backend import parse_short_options
    from appeal import UsageError
    def carve(s):
        return list(parse_short_options(s, ('abcde', 'x', 'z')))
    assert carve('-a') == [('a', None)]
    assert carve('-abc') == [('a', None), ('b', None), ('c', None)]
    assert carve('-abxzzz') == [('a', None), ('b', None), ('x', 'zzz')]
    # An equals sign is part of a short option's attached value, not syntax.
    assert carve('-x=3') == [('x', '=3')]
    assert carve('-abx=3') == [('a', None), ('b', None), ('x', '=3')]
    assert carve('-x=') == [('x', '=')]
    assert carve('-abx') == [('a', None), ('b', None), ('x', None)]
    assert carve('-abz') == [('a', None), ('b', None), ('z', None)]
    try:
        carve('-abzq')       # multi-oparg option isn't last in the bundle
        assert False, 'expected UsageError'
    except UsageError as e:
        assert 'must be last in a bundle' in str(e)
    try:
        carve('-abq')        # q: unknown option
        assert False, 'expected UsageError'
    except UsageError as e:
        assert "unknown option '-q'" in str(e)
    # the up-front guards reject tokens that aren't short options at
    # all--caller bugs, so ValueError, not UsageError
    for bad in ('not an option', '--long', '-'):
        try:
            carve(bad)
            assert False, f'expected ValueError for {bad!r}'
        except ValueError:
            pass
    # the classifiers are re-read per char, so the caller may rewrite
    # them mid-carve--how the parser handles a bundle whose first
    # option maps its second (-me: -m enters a group registering -e)
    classifiers = [set('m'), set(), set()]
    carver = parse_short_options('-me', classifiers)
    assert next(carver) == ('m', None)
    classifiers[0].add('e')
    assert next(carver) == ('e', None)


def test_main_exit_status_rule():
    # the boundary reads a result the way backend._halts does: an exit
    # status is an int that isn't a bool.  `return True` means "it
    # worked"--it mustn't exit 1 just because True == 1.  any non-int
    # value, or no return at all, is success.
    def status_of(value):
        app = Appeal(name='status')
        @app.command()
        def go():
            return value
        try:
            app.main(['go'])
            assert False, 'main() must exit'
        except SystemExit as e:
            return e.code
    assert status_of(None) == 0
    assert status_of(0) == 0
    assert status_of(3) == 3
    assert status_of(True) == 0
    assert status_of(False) == 0
    assert status_of('hello') == 0


def test_every_theme_renders_a_link():
    # big >= 0.15 hands a Markdown link's URL to the sheet as a second
    # field ('URL', 'T', ...); every theme's link entry must accept
    # it (the five colored themes' overrides once didn't--a docstring
    # with a hyperlink crashed under any colored theme, and nothing
    # rendered one through them)
    from appeal.presentation import (
        plain_theme, uncolored_theme, appeal_theme, light_warm_theme,
        dark_warm_theme, light_cool_theme, dark_cool_theme,
        markdown_defaults, transforms)
    from big.stylesheet import ansi_truecolor_palette, StyleSheet
    from big.markdown import (parse, style_document,
                              split_styles_document, layout_document)
    from appeal.presentation import render_baked_help
    doc = layout_document(split_styles_document(style_document(
        parse('See [the docs](https://example.com/docs) for more.'))))
    for theme in (plain_theme, uncolored_theme, appeal_theme,
                  light_warm_theme, dark_warm_theme, light_cool_theme,
                  dark_cool_theme):
        sheet = (markdown_defaults | transforms | ansi_truecolor_palette
                 | StyleSheet(theme))
        text = render_baked_help((('markdown', doc),), margin=60,
                                 plain_stylesheet=sheet)
        assert 'the docs' in text, text
    # the URL rides along as luggage, so a sheet MAY show it
    sheet = (markdown_defaults | transforms | ansi_truecolor_palette
             | StyleSheet(plain_theme)
             | StyleSheet({'link': ('URL', 'T', 'T <URL>')}))
    text = render_baked_help((('markdown', doc),), margin=60,
                             plain_stylesheet=sheet)
    assert 'the docs <https://example.com/docs>' in text, text


def test_plain_rules_and_uncolored_underlines():
    # the theme decides how a heading is set (Larry, 2026-09-12):
    # plain draws rules, the one structure a palette expressing
    # nothing can show; uncolored--and so every colored theme built on
    # it--underlines instead and draws no rule.  ruled_headings() puts
    # the rules back on any theme; a colorless stream renders plain.
    from appeal.presentation import (plain_theme, uncolored_theme,
                                     appeal_theme, ruled_headings,
                                     resolve_stylesheet, render_baked_help,
                                     markdown_defaults, transforms)
    from big.markdown import (layout_document, parse,
                             split_styles_document, style_document)
    from big.stylesheet import (plain_palette, uncolored_palette,
                                ansi_16_color_palette, StyleSheet)
    import io
    layout = layout_document(split_styles_document(style_document(parse("## Options\n"))))
    def render(theme, palette):
        sheet = (markdown_defaults | transforms | palette
                 | StyleSheet(theme))
        return render_baked_help((('markdown', layout),), margin=40,
                                 plain_stylesheet=sheet)
    assert render(plain_theme, plain_palette) == 'Options\n-------\n'
    uncolored = render(uncolored_theme, uncolored_palette)
    assert uncolored == '\x1b[1m\x1b[4mOptions\x1b[24m\x1b[22m\n', repr(uncolored)
    colored = render(appeal_theme, ansi_16_color_palette)
    assert '\x1b[4m' in colored and '-------' not in colored, repr(colored)
    import re
    ruled = render(ruled_headings(appeal_theme), ansi_16_color_palette)
    assert '\x1b[4m' not in ruled, repr(ruled)
    assert re.sub('\x1b\\[[0-9;]*m', '', ruled) == 'Options\n-------\n', repr(ruled)
    assert '\x1b[34m-\x1b[39m' in ruled           # the rule wears the heading color
    pipe = resolve_stylesheet(None, io.StringIO())
    assert render_baked_help((('markdown', layout),), margin=40,
                             stylesheet=pipe) == 'Options\n-------\n'


def test_command_placeholder_wears_argument_role():
    # the set usage line's <COMMAND> placeholder is a hole to fill
    # like every other placeholder: argument decoration and argument
    # role (Larry, 2026-09-12; it wore the command role from
    # 2026-09-07, cross-referencing the listing's words below)
    app = Appeal(name='vcs', default_mappings=None)
    @app.command()
    def commit(): pass
    markup = app._head_usage_markup()
    assert markup == '⦃program⦙vcs⦄ ⦃argument⦙<COMMAND>⦄', markup


def test_defaults_inference_class_and_tuple():
    # v1's defaults inference, restored (review items I1/I2, ruled
    # 2026-09-07): an unannotated positional infers its converter
    # from the DEFAULT VALUE's type.  The scalar half never left;
    # these are the two that did.
    import pathlib
    app = Appeal(name='i1')
    @app.command()
    def build(target=pathlib.Path('out')):
        return target
    # I1: a custom-class default--the operand converts through the
    # class, so the function sees ONE type either way
    assert app.process(['build']).result == pathlib.Path('out')
    assert app.process(['build', 'src/x']).result == pathlib.Path('src/x')
    # I2: a tuple default--its length is the arity, its element
    # types the converters, and the result is a tuple
    app2 = Appeal(name='i2')
    @app2.command()
    def crop(box=(0, 2.5)):
        return box
    assert app2.process(['crop']).result == (0, 2.5)
    assert app2.process(['crop', '3', '4']).result == (3, 4.0)
    # a class with no inspectable signature takes one string, and one
    # whose constructor can't take it fails politely, at conversion,
    # naming the parameter.  range, not datetime (Larry, 2026-09-19):
    # Python 3.15 gave datetime a signature, so there Appeal reads its
    # three required operands instead--range has none on any version
    app3 = Appeal(name='fg')
    @app3.command()
    def when(at=range(1)):
        return at
    try:
        app3.process(['when', '2026-09-07'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert "invalid value for 'at'" in str(e), e


def test_dispatch_more_shapes():
    # branch audit: __init__'s one-way ifs, each pinned behaviorally.
    # -V and --version both already belong to the program's own
    # options: the version machinery mints nothing (no clobber)
    def vg(*, vflag=False, version_word=False):
        return (vflag, version_word)
    appv = Appeal(name='vt', version='9.9')
    appv.option('vflag', '-V')(vg)
    appv.option('version_word', '--version')(vg)
    appv.global_command()(vg)
    assert appv.process(['-V']).result == (True, False)
    # config replay: the synth carries no operands, so the required
    # positional's "missing argument" is the benign, swallowed case
    appc = Appeal(name='c7')
    appc.config = {'verbose': True}
    @appc.global_command()
    def top(src, *, verbose=False):
        return (src, verbose)
    assert appc.process(['hello']).result == ('hello', True)
    # documentation() skips the doc body of an undocumented command
    # (the heading still appears)
    appd = Appeal(name='doc6')
    @appd.command()
    def bare(x):
        return x
    @appd.command()
    def documented(y):
        "Does a thing."
        return y
    md = appd.documentation('gfm')
    assert 'bare' in md and 'Does a thing.' in md
    # a class registered BEFORE its member: the ordering wand has
    # nothing to move
    appo = Appeal(name='ord')
    class Db:
        def __init__(self, label):
            self.label = label
        def wipe(self):
            return ('wipe', self.label)
    appo.command(name='db')(Db)
    appo.command('db').command()(Db.wipe)
    assert appo.process(['db', 'x', 'wipe']).result == ('wipe', 'x')
    # a command() tear-off never applied: the node exists without a
    # callable, and the warm-up build simply skips it
    appt = Appeal(name='t7')
    @appt.command()
    def real(x):
        return x
    unused = appt.command('ghost')
    assert appt.process(['real', 'a']).result == 'a'
    # the global-plan cache: the era path reused on a second run
    appg = Appeal(name='gc')
    @appg.global_command()
    def gtop(*, trace=False):
        return trace
    @appg.command()
    def run():
        return 'ran'
    assert appg.process(['run']).result == 'ran'
    assert appg.process(['--trace', 'run']).result == 'ran'


def test_precommand_wand_no_move_needed():
    # branch audit: a member precommand registered AFTER its class
    # (post-hoc, not from inside the class body)--registration order
    # is already right, the wand has nothing to move
    out = []
    app = Appeal(name='wand')
    @app.precommand()
    class Aux:
        def __init__(self, *, v=False):
            out.append(('init', v))
            self.v = v
        @app.command()
        def go(self):
            out.append(('go',))
    def later(self):
        out.append(('later', self.v))
    Aux.later = later
    app.precommand()(Aux.later)
    app.process(['-v', 'go'])
    assert out == [('init', True), ('later', True), ('go',)], out


def test_global_plan_install_loser_deterministic():
    # branch audit: the losing side of the global-plan first-wins
    # install.  The threaded race test can't be counted on to lose
    # HERE specifically, so simulate it: "another thread" installs
    # while this one is still building, and the build in flight must
    # yield to the winner
    app = Appeal(name='loser')
    @app.global_command()
    def g(*, t=False):
        return t
    app._finalize()
    winner = {}
    orig_build = app._build
    def build_then_lose(*args, **kwargs):
        plan = orig_build(*args, **kwargs)
        if not winner:
            app._build = orig_build             # intercept only once
            winner['plan'] = app.global_plan    # the "other thread" installs
        return plan
    app._build = build_then_lose
    assert app.global_plan is winner['plan']


def test_trailer_contract_and_repl_data_errors():
    # branch audit: a trailer may return None ("nothing to render for
    # this stream"--the usage(file) -> str|None contract); both
    # catchers print the message and skip the trailer quietly
    app = Appeal(name='nt')
    @app.command()
    def go():
        raise appeal.AppealDataError('dry error', usage=lambda file: None)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            app.main(['go'])
        assert False, 'main() must exit'
    except SystemExit as e:
        assert e.code == 2
    app2 = Appeal(name='nt2')
    @app2.command()
    def boom():
        raise appeal.AppealDataError('repl error', usage=lambda file: None)
    @app2.command()
    def plain():
        raise appeal.AppealDataError('plain error')     # no usage at all
    out = io.StringIO()
    real_stdin = sys.stdin
    sys.stdin = io.StringIO('boom\nplain\n')
    try:
        with contextlib.redirect_stdout(out):
            app2.repl()
    finally:
        sys.stdin = real_stdin
    text = out.getvalue()
    assert 'repl error' in text and 'plain error' in text


def test_frontend_more_shapes():
    # branch audit: five frontend one-way ifs
    from appeal import build_plan
    # sole_terminal_slot skips an all-options mixin (zero terminals)
    # and keeps looking for the one terminal
    def mixin(*, deep=False):
        return deep
    def f(m: mixin, x):
        return (m, x)
    sole = build_plan(f).sole_terminal_slot()
    assert sole is not None and sole.name == 'x'
    # the long-only policy simply declines a one-char name: no long
    # form exists, and the policy mints no short
    app = Appeal(name='lo', default_options=appeal.default_long_option)
    @app.command()
    def go(x, *, v=False, verbose=False):
        return (x, v, verbose)
    assert app.process(['go', 'z', '--verbose']).result == ('z', False, True)
    try:
        app.process(['go', 'z', '-v'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert 'unknown option' in str(e), e
    # re-applying an IDENTICAL @app.option declaration is a no-op
    # (REPLs and test harnesses re-decorate freely): one rule, so
    # one listing row
    app2 = Appeal(name='re')
    def cmd(*, level: int = 0):
        return level
    app2.option('level', '--lvl')(cmd)
    app2.option('level', '--lvl')(cmd)
    app2.command()(cmd)
    assert app2.process(['cmd', '--lvl', '3']).result == 3
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app2.process(['help', 'cmd'])
    assert out.getvalue().partition('Options')[2].count('--lvl') == 1
    # a DECORATED keyword-only parameter followed by another parameter
    def cmd2(*, first: int = 0, second=False):
        return (first, second)
    app3 = Appeal(name='seq')
    app3.option('first', '--one')(cmd2)
    app3.command()(cmd2)
    assert app3.process(['cmd2', '--one', '5', '--second']).result == (5, True)
    # sibling-parents pairing: a group option carrying NONE of the
    # sibling-shared strings stays out of the pairing
    def g1(*, shared=False):
        return ('g1', shared)
    def g2(*, shared=False):
        return ('g2', shared)
    def g3(*, unique=False):
        return ('g3', unique)
    app4 = Appeal(name='sib')
    @app4.command()
    def trio(*, a: g1 = None, b: g2 = None, c: g3 = None):
        return (a, b, c)
    plan = app4.command('trio').plan
    assert [k for k, keys in plan.sibling_parents] == ['-a', '-b']
    assert app4.process(['trio', '-a', '--shared']).result == \
        (('g1', True), None, None)


def test_group_option_required_nested_counts():
    # branch audit: a group option whose converter nests a REQUIRED
    # group--the nested counts add without the optional {0}:
    # outer(a, i:inner(p,q)) -> exactly 3
    app = Appeal(name='vc')
    def inner(p, q):
        return (p, q)
    def outer(a, i: inner):
        return (a, i)
    @app.command()
    def cmd(*, g: outer = None):
        return g
    assert app.process(['cmd', '-g', '1', '2', '3']).result == ('1', ('2', '3'))
    try:
        app.process(['cmd', '-g', '1', '2'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert 'takes 3' in str(e), e


def test_chain_options_deep_shapes():
    # branch audit: options on a NESTED positional-slot group (the
    # conjure chain), through the real two-pass dispatch
    def enfant(*, count: appeal.counter() = 0, flag: int = 0):
        return (count, flag)
    def parent(et: enfant = None):
        return et
    app = Appeal(name='cf')
    @app.command()
    def grandparent(p: parent = None):
        return p
    # a chain FOLD invoked twice: the second occurrence reuses the
    # instance; the dry pass builds it too, deferring init/option
    assert app.process(['grandparent', '--count', '--count']).result == (2, 0)
    # a chain VALUE option with its value attached
    assert app.process(['grandparent', '--flag=5']).result == (0, 5)
    # a chain-summoned MIDDLE level starving on its required operand:
    # it has no kwargs (the typed option lives on the deepest level),
    # so the availability message is the generic form
    def parent2(need, et: enfant = None):
        return (need, et)
    app2 = Appeal(name='sv')
    @app2.command()
    def grandparent2(p: parent2 = None):
        return p
    try:
        app2.process(['grandparent2', '--flag', '5'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        # (parent2 takes exactly one operand--enfant takes none--so its
        # word wears the nearest name, <P>, as usage spells it)
        assert 'expected <P>' in str(e), e
    # a nested option that takes SEVERAL opargs isn't conjurable--the
    # chain pre-registration skips it, so it can't summon its group
    def pt(x: int, y: int):
        return (x, y)
    def enfant2(*, spot: pt = None):
        return spot
    def parent3(need, et: enfant2 = None):
        return (need, et)
    app3 = Appeal(name='mv')
    @app3.command()
    def grandparent3(p: parent3 = None):
        return p
    try:
        app3.process(['grandparent3', '--spot', '1', '2'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert "unknown option '--spot'" in str(e), e


def test_definition_no_space_after_colon():
    # ':definition' with no space after the colon: to big's parser (the
    # one recognizer, Larry 2026-09-11) that's a paragraph, not a
    # definition, so the section refuses--the marker is ': '
    from appeal.presentation import scan_docstring
    try:
        scan_docstring('S.\n\n# Options\nterm\n:definition text\n')
        assert False
    except AppealConfigurationError as e:
        assert 'must contain only a definition list (found Paragraph)' in str(e), e


def test_schema_more_shapes():
    # branch audit, two undescribed shapes.  describe_set without a
    # global plan (an Appeal app always synthesizes one, but the
    # function is callable without): no 'global' entry
    app = Appeal(name='cc')
    @app.command()
    def pick(*choices: appeal.validate('a', 'b')):
        return choices
    from appeal.schema import describe_set
    bare = Appeal(name='cc', default_mappings=None)
    bare.command()(pick)
    entry = describe_set(bare)
    assert 'commands' in entry and 'global' not in entry
    # ...and a *args operand through a recipe converter (validate:
    # a terminal whose name is no JSON type): an array, untyped items
    js = app.schema('mcp', '2024-11-05')
    assert js['pick']['properties']['choices'] == {'type': 'array'}


def test_multi_declaration_options_all_listed():
    # branch audit turned bug: several @app.option rules may share one
    # NAME (each call is its own rule--go2's --north/--south both map
    # `direction`); usage advertised them all but the Options section
    # listed only the first.  Every rule gets its own row.
    app = Appeal(name='md')
    def north():
        return 'north'
    def south():
        return 'south'
    def go2(*, direction='none'):
        return direction
    app.option('direction', '--north', annotation=north)(go2)
    app.option('direction', '--south', annotation=south)(go2)
    app.command()(go2)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.process(['help', 'go2'])
    text = out.getvalue()
    assert '--north' in text.partition('Options')[2]
    assert '--south' in text.partition('Options')[2]


def test_converter_type_overrides():
    # branch audit: validate(..., type=) and validate_range(..., type=)
    # are the documented explicit-type overrides, and nothing ever
    # passed them--inference ran every time
    conv = appeal.validate(1, 2, 3, type=int)
    assert conv('2') == 2
    try:
        conv('9')
        assert False, 'expected ValueError'
    except ValueError:
        pass
    rng = appeal.validate_range(0, 10, type=float)
    assert rng('2.5') == 2.5


def test_completion_repeatable_short_stays_offered():
    # branch audit: a repeatable option (a counter) isn't used up by
    # one appearance--completion must keep offering it
    app = Appeal(name='rep')
    @app.command()
    def go(x, *, verbose: appeal.counter() = 0, quiet=False):
        return (x, verbose)
    got = app.complete(['go', '-v'], '-')
    assert '-v' in got and '--verbose' in got, got
    # while the one-shot flag next to it is used up as usual
    got = app.complete(['go', '-q'], '-')
    assert '-q' not in got and '--quiet' not in got, got


def test_read_sequence_kwargs_option_stays_out():
    # branch audit: a nested group whose plan carries a **kwargs-
    # delivered @app.option, read from a SEQUENCE--a sequence can't
    # deliver options at all, and the sink must stay empty rather
    # than gaining an invented default.  (a top-level plan with
    # options is refused by read_iterable outright; only a CHILD
    # reaches _read_sequence wearing one.  The mapping read has the
    # same guard, and a test.)
    from appeal.frontend import Decorations, build_plan
    def kg(a, **kws):
        return (a, kws)
    d = Decorations()
    d.add_option(kg, 'zesty', ('--zesty',), annotation=str, default=None)
    def h(x, s: kg = None):
        return (x, s)
    plan = build_plan(h, decorations=d)
    got = appeal.read_mapping(plan, {'x': 'X', 's': ['a']})
    assert got == ('X', ('a', {})), got


def test_read_fold_mapping_occurrence_lenient():
    # branch audit: a fold (Option subclass) read from mapping-shaped
    # occurrences under strict=False--lenient reading drops the
    # unrecognized key instead of raising
    class acc(appeal.MultiOption):
        def __init__(self, default):
            self.values = []
        def option(self, a: int, b: int = 0):
            self.values.append((a, b))
        def __call__(self):
            return self.values
    data = [{'a': 1, 'b': 2, 'zzz': 'not a parameter'}]
    app = Appeal(name='fold')
    assert app.read_mapping(acc, data, strict=False) == [(1, 2)]
    try:
        app.read_mapping(acc, data)
        assert False, 'expected AppealDataError (strict default)'
    except appeal.AppealDataError as e:
        assert 'zzz' in str(e)


# ---------------------------------------------------------------------
# the Astra review's reproductions, enrolled as each fix lands
# (appeal_review_reproductions.astra.py, 2026-09-07)

def _probe(function):
    "The review's harness: one precommand, no default mappings."
    app = Appeal(name='probe', default_mappings=None)
    app.precommand()(function)
    return app


def test_astra_r01_backend_reads_only_the_plan():
    # R01 (ruled 2026-09-07: the backend reads ONLY the plan): the
    # frontend's resolution--decorator overrides, wrapper unwrapping,
    # Annotated--used to be overruled by the backend re-reading
    # __annotations__/__defaults__/__kwdefaults__ off the raw callable
    import functools
    # an @app.option annotation override survives the build
    app = Appeal(name='probe', default_mappings=None)
    @app.precommand()
    @app.option('value', '--value', annotation=int)
    def command(*, value: str = ''):
        return value
    result = app.process(['--value', '5']).result
    assert type(result) is int and result == 5
    # a functools.wraps wrapper: the wrapped function's defaults, both
    # positional (once a crash: tuple.index on the wrapper's code) and
    # the flag's presence value (once inverted: True delivered as True)
    def original(value='DEFAULT'):
        return value
    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        return original(*args, **kwargs)
    assert _probe(wrapper).process([]).result == 'DEFAULT'
    def original2(*, enabled=True):
        return enabled
    @functools.wraps(original2)
    def wrapper2(*args, **kwargs):
        return original2(*args, **kwargs)
    assert _probe(wrapper2).process(['--enabled']).result is False
    # a decorated BOUND method keeps its binding: the bound object
    # proxies __wrapped__ to the bare function, which carries self
    def decorated(function):
        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            return function(*args, **kwargs)
        return wrapper
    class Owner:
        @decorated
        def method(self, value: int):
            return value
    assert _probe(Owner().method).process(['5']).result == 5
    # an Option's option() parameter annotated Annotated[str, int]
    # converts with the LAST metadata (Appeal's rule), not the outer str
    if sys.version_info >= (3, 9):
        from typing import Annotated
        class Sum(appeal.Option):
            def __init__(self, default):
                self.value = 0
            def option(self, value: Annotated[str, int]):
                self.value += value
            def __call__(self):
                return self.value
        def total(*, total: Sum = None):
            return total
        assert _probe(total).process(['--total', '5']).result == 5


def test_astra_r03_no_user_code_before_the_line_scans():
    # R03 (ruled 2026-09-07, absolute): the parcel/scan runs NO user
    # code.  A nullary converter ran twice on a valid line (scan and
    # execute) and once on a REJECTED one; an Option subclass's __init__
    # ran during the scan.  Now: once, at execute; never on a bad line.
    events = []
    def north():
        events.append('north')
        return 'north'
    def command(*, direction: north = None):
        return direction
    assert _probe(command).process(['--direction']).result == 'north'
    assert events == ['north']
    events.clear()
    try:
        _probe(command).process(['--direction', '--unknown'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError:
        pass
    assert events == []
    class Bump(appeal.Option):
        def __init__(self, default):
            events.append('construct')
        def option(self):
            pass
        def __call__(self):
            return None
    def bumped(*, bump: Bump = None):
        return bump
    try:
        _probe(bumped).process(['--bump', '--unknown'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError:
        pass
    assert events == []


def test_astra_r10_compile_once():
    # R10 (ruled 2026-09-07): the compiled class is a pure function of
    # the plan, built ONCE and cached on it--three process() calls used
    # to compile two, three, four times cumulatively, and a module-level
    # cache keyed by each throwaway class retained them all
    from unittest.mock import patch
    from appeal import backend
    app = Appeal(name='probe', default_mappings=None)
    @app.command()
    def go(value):
        return value
    with patch.object(backend, '_build_class', wraps=backend._build_class) as build:
        app.process(['go', 'first'])
        after_first = build.call_count
        app.process(['go', 'second'])
        assert build.call_count == after_first
    assert not hasattr(backend, '_capacity_cache')   # the retainer is gone


def test_parse_once_edges():
    # the parse-once engine's corners (2026-09-07)
    # -h with a bad topic: help's own 'unknown command' (it carries the
    # overview page) wins over the line's other problems--the deeper
    # site spoke, both at parse (a malformed head era) and at execute
    app = Appeal(name='foo', version='1.0')
    @app.global_command()
    def main(src, dst):
        return (src, dst)
    @app.command()
    def commit(msg):
        return msg
    for argv in (['-h', 'nope'],            # head era malformed (src, dst)
                 ['commit', 'x', '-h', 'nope']):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                app.main(argv)
                assert False, 'main() exits'
            except SystemExit as e:
                assert e.code == 2, e.code
        text = out.getvalue() + err.getvalue()
        assert "unknown command 'nope'" in text, (argv, text)
        assert 'missing argument' not in text, (argv, text)
    # a set's DEFAULT command answers a bare line; its plan is cached
    # across runs (the compiled class lives on it)
    app2 = Appeal(name='dflt')
    @app2.command()
    def other():
        return 'other'
    @app2.default_command()
    def dflt():
        return 'default'
    assert app2.process([]).result == 'default'
    assert app2.process([]).result == 'default'       # the cached plan
    # config replay: a group value with the WRONG number of items is a
    # structural refusal--config provenance, before any conversion
    def pair(x: int, y: int):
        return (x, y)
    app3 = Appeal(name='cfg', default_mappings=None)
    app3.config = {'where': [1]}
    @app3.precommand()
    def top(*, where: pair = None):
        return where
    try:
        app3.process([])
        assert False, 'expected AppealDataError'
    except appeal.AppealDataError as e:
        assert str(e) == "config: expected a sequence of 2 (at where)", e


def test_era_share_and_immediate():
    # Larry's era model (2026-09-08): precommand(share=, immediate=);
    # command(share=).  Appeal's metadata precommand is immediate and
    # shares among the precommands like any other
    import contextlib
    # the precommand eras share with each other: the metadata era's
    # -h/--version reach the user precommand era ('foo -q --version'),
    # and stop there--never the first command
    app = Appeal(name='b', version='2.0')
    @app.precommand()
    def quiet(*, quiet=False):
        return quiet
    @app.command()
    def status(*, verbose=False):
        return verbose
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app.main(['-q', '--version'])
            assert False, 'main() exits'
        except SystemExit as e:
            assert e.code == 0
    assert out.getvalue().strip() == '2.0'
    try:
        app.process(['status', '--version'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert "unknown option '--version'" in str(e), e
    # precommand(share=True): its options are recognized in the FIRST
    # command's era too, bound to the precommand; the command's own
    # options win a collision; a second command doesn't get it
    seen = []
    app2 = Appeal(name='bl', default_mappings=None, repeat=True)
    @app2.precommand(share=True)
    def logging(*, verbose=False, level=1):
        seen.append(('logging', verbose, level))
    @app2.command()
    def one(*, level=9):
        seen.append(('one', level))
    @app2.command()
    def two():
        seen.append(('two',))
    app2.process(['one', '--verbose', '--level', '3', 'two'])
    assert seen == [('logging', True, 1), ('one', 3), ('two',)], seen
    seen.clear()
    try:
        app2.process(['one', 'two', '--verbose'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        # a cycling set is back in command position after 'two': the
        # scope tried is two's era (nothing), not the head--'--verbose'
        # is misplaced, not "did you mean '--verbose'"
        assert str(e) == "option '--verbose' can't be used here; " \
                         "it goes before the command", e
    # command(share=True): its options relay one command further--
    # through a command with no arguments-options-opargs era of its own
    seen.clear()
    app3 = Appeal(name='cb', default_mappings=None, repeat=True)
    @app3.command(share=True)
    def first(*, tag=''):
        seen.append(('first', tag))
    @app3.command(share=True)
    def relay():                        # nothing of its own: relays
        seen.append(('relay',))
    @app3.command()
    def last(*, other=False):
        seen.append(('last', other))
    @app3.command()
    def stop():
        seen.append(('stop',))
    app3.process(['first', 'relay', 'last', '--tag', 'T', '--other'])
    assert seen == [('first', 'T'), ('relay',), ('last', True)], seen
    seen.clear()
    try:                                # last doesn't share: stop can't see it
        app3.process(['first', 'last', 'stop', '--tag', 'x'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert str(e) == "option '--tag' can't be used here; " \
                         "it goes after 'first'", e
    # immediate: a user immediate era executes before the rest of the
    # line is judged, and its nonzero result halts the run
    app4 = Appeal(name='im', default_mappings=None)
    @app4.precommand(immediate=True)
    def early(*, bail=False):
        seen.append(('early', bail))
        return 3 if bail else None
    @app4.command()
    def work():
        seen.append(('work',))
    seen.clear()
    assert app4.process(['--bail', 'nonsense']).result == 3
    assert seen == [('early', True)]
    seen.clear()
    app4.process(['work'])
    assert seen == [('early', False), ('work',)]
    # an immediate era anywhere executes FIRST (a command's help era is
    # one)--here `late` runs before `waits`, though it's declared after
    app5 = Appeal(name='order', default_mappings=None)
    @app5.precommand()
    def waits(*, w=False):
        seen.append(('waits', w))
    @app5.precommand(immediate=True)
    def late(*, l=False):
        seen.append(('late', l))
    @app5.command()
    def go():
        seen.append(('go',))
    seen.clear()
    app5.process(['-w', '-l', 'go'])
    assert seen == [('late', True), ('waits', True), ('go',)], seen
    # two waiting eras in a row, both sharing among the precommands
    app8 = Appeal(name='waits', default_mappings=None)
    @app8.precommand()
    def w1(*, a=False):
        seen.append(('w1', a))
    @app8.precommand()
    def w2(*, b=False):
        seen.append(('w2', b))
    @app8.command()
    def go8():
        seen.append(('go8',))
    seen.clear()
    app8.process(['-b', '-a', 'go8'])           # either order
    assert seen == [('w1', True), ('w2', True), ('go8',)], seen
    # share= on precommand is a bool, spelled for the user
    try:
        app8.precommand(share=appeal.FORWARDS)
        assert False, 'expected AppealConfigurationError'
    except appeal.AppealConfigurationError as e:
        assert 'share= is True or False' in str(e), e
    # command(share=True) on a nested node registers the flag too
    app7 = Appeal(name='sub', default_mappings=None)
    @app7.command()
    def db():
        pass
    @app7.command('db').command(share=True)
    def migrate(*, dry=False):
        return dry
    assert app7.command('db').command('migrate').plan.share == appeal.FORWARDS
    node = app7.command('db', share=True)  # the name path stamps the node
    assert node._node_share


def test_double_dash_is_era_scoped():
    # ruled 2026-09-08 (click-style, reversing the line-wide rule of
    # 2026-09-07): `--` turns off option recognition for the rest of
    # ITS era; a later era starts fresh--unless the era shares FORWARDS,
    # in which case the `--` state relays along with its options.  So a
    # required global argument that starts with a dash doesn't cost
    # the commands after it their options:  tool -- -x stash -v
    def pair(x, y):
        return (x, y)
    app = Appeal(name='dd', default_mappings=None, repeat=True)
    seen = []
    @app.global_command()
    def head(argument): seen.append(('head', argument))
    @app.command()
    def stash(*, verbose=False): seen.append(('stash', verbose))
    @app.command()
    def commit(msg, *, amend=False): seen.append(('commit', msg, amend))
    @app.command()
    def show(p: pair): seen.append(('show', p))
    app.process(['--', '-x', 'stash', '-v'])
    assert seen == [('head', '-x'), ('stash', True)], seen
    # a command's own era: `--` then its operands, options off there only
    seen.clear()
    app.process(['a', 'commit', '--', '-m', 'show', '--', '-a', 'b'])
    assert seen == [('head', 'a'), ('commit', '-m', False),
                    ('show', ('-a', 'b'))], seen
    # `--` where a command word goes: consumed, the word dispatches, and
    # the word's eras start fresh (--amend is an option again; a dash
    # operand needs its own `--`)
    app2 = Appeal(name='dd2', default_mappings=None)
    @app2.command()
    def commit2(msg, *, amend=False):
        return (msg, amend)
    assert app2.process(['--', 'commit2', '--amend', 'x']).result == ('x', True)
    assert app2.process(['--', 'commit2', '--', '-m']).result == ('-m', False)
    # sharing carries the state: a sharing precommand's `--` reaches the
    # next era, so --flag there is an operand--and with nothing to take
    # it, one argument too many, not an unknown option
    app3 = Appeal(name='dd3', default_mappings=None)
    @app3.precommand(share=True)
    def pre(x): return x
    @app3.command()
    def cmd(*, flag=False): return flag
    try:
        app3.process(['--', '-x', 'cmd', '--flag'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert str(e) == "unexpected argument '--flag'", e
    app4 = Appeal(name='dd4', default_mappings=None)
    @app4.precommand()                              # the last: doesn't share on
    def pre4(x): return x
    @app4.command()
    def cmd4(*, flag=False): return flag
    assert app4.process(['--', '-x', 'cmd4', '--flag']).result is True


def test_astra_r04_precommand_operands_in_registration_order():
    # R04: two precommands with operands got them REVERSED (each entry
    # laid its work at the front); now registration order
    app = Appeal(name='probe', default_mappings=None)
    events = []
    @app.precommand()
    def first(x):
        events.append(('first', x))
    @app.precommand()
    def second(y):
        events.append(('second', y))
    app.process(['A', 'B'])
    assert events == [('first', 'A'), ('second', 'B')], events


def test_astra_r05_reservation_reads_short_bundles():
    # R05: the trailing-operand reservation classified `-vo out` as a
    # flag bundle occupying one token, so `out` was reserved as the
    # destination and stolen from -o.  It carves bundles with the
    # parser's own parse_short_options now.
    def sources(*src):
        return src
    def cp(src: sources, dest, *, verbose=False, output=''):
        return src, dest, verbose, output
    app = _probe(cp)
    expected = (('src',), 'dest', True, 'out')
    assert app.process(['src', 'dest', '-v', '-o', 'out']).result == expected
    assert app.process(['src', 'dest', '-vo', 'out']).result == expected
    assert app.process(['src', 'dest', '-voout']).result == expected


def test_astra_r11_completion_shares_the_option_rule():
    # R11: completion decided "is this an option?" on its own (any dash
    # token), so `-1` was an unknown short option and the operand
    # position never advanced, while the parser read it as a negative
    # number.  One rule now: is_option_token.
    def color(value):
        return value
    color.completions = lambda prefix: ('red', 'blue')
    def command(number: int, hue: color):
        return number, hue
    app = _probe(command)
    assert app.process(['-1', 'red']).result == (-1, 'red')
    assert app.complete(['1'], '') == ['blue', 'red']
    assert app.complete(['-1'], '') == ['blue', 'red']


def test_astra_r09_conjured_options_are_ordinary_options():
    # R09: the conjured-option bindings reimplemented the live ones with
    # different rules--`--flag=nonsense` before a group was entered was
    # accepted (stored False); `-vv` on a conjured counter was refused
    # ("-v takes no value") because the lexer didn't know the conjured
    # fold was nullary.  Now an owner is resolved (live, conjured, or a
    # chain) and the option is the ordinary binding of its kind.
    def mix(x='', *, flag=False):
        return x, flag
    def command(m: mix = None):
        return m
    try:
        _probe(command).process(['--flag=nonsense'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert "'nonsense' isn't a boolean" in str(e), e
    assert _probe(command).process(['--flag=true']).result == ('', True)
    assert _probe(command).process(['--flag=YES']).result == ('', True)
    def mixin(*, verbose: appeal.counter() = 0):
        return verbose
    def counted(m: mixin = None):
        return m
    app = _probe(counted)
    assert app.process(['-v', '-v']).result == 2
    assert app.process(['-vv']).result == 2


def test_astra_r02_config_reaches_its_owner():
    # R02: config replayed as synthetic argv lost values.  An option on
    # a POSITIONAL converter vetted fine but never arrived (the replay
    # merged only root kwargs); a by-name group mapping couldn't skip an
    # earlier optional operand (the serializer stopped at the first
    # missing slot).  Values are now read by name and assigned to their
    # owners.
    def logging(*, level='warn'):
        return level
    app = Appeal(name='probe', default_mappings=None)
    app.config = {'log': {'level': 'info'}}
    @app.precommand()
    def command(log: logging = None):
        return log
    assert app.process([]).result == 'info'
    assert app.process(['--level', 'debug']).result == 'debug'   # argv wins
    def group(first='A', second='B', *, flag=False):
        return first, second, flag
    app2 = Appeal(name='probe', default_mappings=None)
    app2.config = {'group': {'second': 'CONFIGURED'}}
    @app2.precommand()
    def command2(*, group: group = None):
        return group
    assert app2.process([]).result == ('A', 'CONFIGURED', False)
    # an argv-built nested instance takes the config value too (argv
    # wins for the options it set)
    def logging3(*, level='warn', color=False):
        return (level, color)
    app3 = Appeal(name='probe', default_mappings=None)
    app3.config = {'log': {'level': 'info', 'color': True}}
    @app3.precommand()
    def command3(log: logging3 = None):
        return log
    assert app3.process(['--level', 'debug']).result == ('debug', True)
    # a false flag is ABSENT (documented): the default stays
    app4 = Appeal(name='probe', default_mappings=None)
    app4.config = {'log': {'color': False, 'level': 'x'}}
    @app4.precommand()
    def command4(log: logging3 = None):
        return log
    assert app4.process([]).result == ('x', False)
    # an inner option of a group OPTION: built from the mapping when
    # argv didn't name the group; argv naming the group wins WHOLE
    # (atomic per option: the section is the option's one value)
    app6 = Appeal(name='probe', default_mappings=None)
    app6.config = {'group': {'flag': True}}
    @app6.precommand()
    def command6(*, group: group = None):
        return group
    assert app6.process([]).result == ('A', 'B', True)
    assert app6.process(['--group', 'X']).result == ('X', 'B', False)
    # the owner is found past a leaf slot and past another group slot
    def other(*, verbose=False):
        return verbose
    def stamp():
        return 'stamped'
    app7 = Appeal(name='probe', default_mappings=None)
    app7.config = {'log': {'level': 'info'}, 'mark': True}
    @app7.precommand()
    def command7(count: int = 0, o: other = None, log: logging = None,
                 *, mark: stamp = None):
        return (count, o, log, mark)
    assert app7.process([]).result == (0, None, 'info', 'stamped')
    assert app7.process(['3']).result == (3, None, 'info', 'stamped')
    # a false nullary is absent, like a false flag
    app7b = Appeal(name='probe', default_mappings=None)
    app7b.config = {'mark': False}
    @app7b.precommand()
    def command7b(*, mark: stamp = None):
        return mark
    assert app7b.process([]).result is None
    # two levels down, both unbuilt: the mapping nests to the owner
    def outer(*, inner: logging = None):
        return inner
    app8 = Appeal(name='probe', default_mappings=None)
    app8.config = {'o': {'inner': {'level': 'info'}}}
    @app8.precommand()
    def command8(*, a: other = None, o: outer = None):
        return o
    assert app8.process([]).result == 'info'
    # an owner behind a *args slot can't be addressed by a mapping
    def each(x, *, tag=''):
        return (x, tag)
    app5 = Appeal(name='probe', default_mappings=None)
    app5.config = {'items': {'tag': 'T'}}
    @app5.precommand()
    def command5(*items: each):
        return items
    try:
        app5.process([])
        assert False, 'expected AppealConfigurationError'
    except appeal.AppealConfigurationError as e:
        assert 'behind a *args' in str(e), e


def test_no_debris_ships():
    # flit builds the sdist from git's tracked-file list minus
    # pyproject's [tool.flit.sdist] excludes--so the published package
    # is "everything tracked, unless somebody said otherwise", and a
    # stray tracked file ships silently (Sol #11: debugging scripts and
    # review transcripts in the sdist).  Hold the line from both ends:
    # every tracked file must be classified--shipped (this test's
    # allowlist) or excluded (pyproject)--and the wheel must contain
    # nothing but the package.
    import subprocess
    appeal_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        proc = subprocess.run(['git', 'ls-files'], cwd=appeal_dir,
                              stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,
                              universal_newlines=True)
    except OSError:                     # no git on this machine
        proc = None
    if proc is None or proc.returncode != 0:
        print('test_no_debris_ships: sdist half not run (not a git checkout)')
        tracked = []
    else:
        tracked = proc.stdout.split()
    shipped_dirs = ('appeal/', 'tests/', '.github/')
    shipped_files = {
        '.gitignore', 'LICENSE', 'README.md', 'pyproject.toml',
        'appeal.completion.md', 'appeal.documentation.md',
        'appeal.grammar.md', 'appeal.tour.md',
    }
    with open(os.path.join(appeal_dir, 'pyproject.toml')) as f:
        pyproject = f.read()
    for path in tracked:
        if path.startswith(shipped_dirs) or path in shipped_files:
            continue
        top = path.partition('/')[0]
        assert f'"{path}"' in pyproject or f'"{top}/"' in pyproject, (
            f'{path!r} is tracked but unclassified: either it ships '
            f'(add it to this test) or it does not (exclude it in '
            f'[tool.flit.sdist])')

    try:
        from flit_core.wheel import make_wheel_in
    except ImportError:
        # 3.6: modern flit_core doesn't reach back that far
        print('test_no_debris_ships: wheel half not run (no flit_core)')
        return
    import pathlib
    import tempfile
    import zipfile
    with tempfile.TemporaryDirectory() as td:
        info = make_wheel_in(pathlib.Path(appeal_dir) / 'pyproject.toml',
                             pathlib.Path(td))
        with zipfile.ZipFile(info.file) as z:
            names = z.namelist()
    for name in names:
        # the package, and the wheel's own appeal-<version>.dist-info/
        assert name.startswith(('appeal/', 'appeal-')), (
            f'{name!r} is in the wheel but not part of the package')


def test_completion_bad_candidates_and_fish():
    from appeal import completion_reentry
    def color(hue):
        return hue
    color.completions = lambda prefix: ('ok', 42)
    def paint(*hues: color):
        return hues
    try:
        appeal.completions(build_plan(paint), [], '')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'str' in str(e)

    def reenter(env, completer):
        old = dict(os.environ)
        os.environ.update(env)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = completion_reentry(completer, 'prog')
        finally:
            os.environ.clear()
            os.environ.update(old)
        return code, out.getvalue()

    seen = []
    def completer(words, prefix):
        seen.append((words, prefix))
        return ['alpha']
    code, out = reenter({'_APPEAL_COMPLETE': 'fish',
                         'COMP_WORDS': 'prog\nx\na', 'COMP_CWORD': 'a'},
                        completer)
    assert code == 0 and 'alpha' in out
    code, out = reenter({'_APPEAL_COMPLETE': 'bash',
                         'COMP_WORDS': 'prog\nx', 'COMP_CWORD': 'zz'},
                        completer)
    assert code == 0


def test_run_mcp_protocol():
    import json as _json
    from appeal import run_mcp
    def go(arguments):
        x = arguments['x']
        if x == 'bad':
            raise AppealDataError('no good')
        return f'got {x}'
    tools = {'go': ('Go places.',
                    {'type': 'object', 'properties': {}}, go)}
    lines = [
        '',
        'not json at all',
        '{"jsonrpc": "2.0", "id": 1, "method": "initialize"}',
        '{"jsonrpc": "2.0", "method": "notifications/initialized"}',
        '{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}',
        ('{"jsonrpc": "2.0", "id": 3, "method": "tools/call", '
         '"params": {"name": "zzz"}}'),
        ('{"jsonrpc": "2.0", "id": 4, "method": "tools/call", '
         '"params": {"name": "go", "arguments": {"x": "bad"}}}'),
        ('{"jsonrpc": "2.0", "id": 5, "method": "tools/call", '
         '"params": {"name": "go", "arguments": {"x": "ok"}}}'),
        '{"jsonrpc": "2.0", "id": 6, "method": "bogus"}',
        '{"jsonrpc": "2.0", "method": "bogus/notification"}',
        ]
    old_stdin = sys.stdin
    out = io.StringIO()
    try:
        sys.stdin = io.StringIO('\n'.join(lines) + '\n')
        with contextlib.redirect_stdout(out):
            run_mcp(tools, 'prog', '1.0')
    finally:
        sys.stdin = old_stdin
    replies = [_json.loads(line) for line in out.getvalue().splitlines()]
    by_id = {r.get('id'): r for r in replies}
    assert 'result' in by_id[1]
    assert 'result' in by_id[2]
    assert 'error' in by_id[3]
    assert 'no good' in str(by_id[4]['result'])
    assert 'got ok' in str(by_id[5]['result'])
    assert 'error' in by_id[6]


# ---------------------------------------------------------------------
# batch 9: the last mile--emission ref shapes, completion corners,
# scoped strictness, text-renderer variants


def make_module(directory, name, source):
    # emission refuses __main__ residents by design, so test
    # commands live in real importable modules
    module_path = os.path.join(directory, name + '.py')
    with open(module_path, 'wt', encoding='utf-8') as f:
        f.write(source)
    sys.path.insert(0, directory)
    try:
        import importlib
        return importlib.import_module(name)
    finally:
        sys.path.pop(0)


def test_build_more_refusals():
    def hollow2(*, deep=False):
        return deep
    def f(*occ: hollow2):
        return occ
    try:
        build_plan(f)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'at least one argument' in str(e)
    def rep(x, *, verbose=False):
        return (x, verbose)
    def g(*occ: rep, verbose=False):
        return occ
    try:
        build_plan(g)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'declared both' in str(e)
    def h(*a: 42):
        return a
    try:
        build_plan(h)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass


def test_codegen_absorbing_forced_group():
    # a skippable group whose converter absorbs (*args): an option
    # of the group forces it, operands feed it, absence defaults it
    def absorb(*items: int, deep=False):
        return (items, deep)
    def f(x, s: absorb = None):
        return (x, s)
    assert both(f, ['X']) == ('ok', ('X', None))
    assert both(f, ['X', '--deep']) == ('ok', ('X', ((), True)))
    assert both(f, ['X', '1', '2']) == ('ok', ('X', ((1, 2), False)))
    # ...and scoped across sibling windows
    def two(a: absorb = None, b: absorb = None):
        return (a, b)
    assert both(two, ['--deep', '1', '2']) == ('ok', (((1, 2), True), None))
    assert both(two, ['--deep']) == ('ok', (((), True), None))


def test_child_kwargs_options_parity():
    # a converter carrying @app.option-into-**kwargs declarations,
    # used as a group: the option is recognized and delivered into
    # the sink, v1-style, on both rungs (regression: v2 once made
    # these converters terminals and dropped the option)
    from appeal.frontend import Decorations
    def kg(a, **kws):
        return (a, kws)
    d = Decorations()
    d.add_option(kg, 'zesty', ('--zesty',), annotation=str,
                 default=None)
    def h2(x, s: kg = None):
        return (x, s)
    assert both(h2, ['X', 'a'], decorations=d) == \
        ('ok', ('X', ('a', {})))
    assert both(h2, ['X', 'a', '--zesty', 'v'], decorations=d) == \
        ('ok', ('X', ('a', {'zesty': 'v'})))
    # a two-positional kwargs converter consumes both operands
    def two(a, b, **kws):
        return (a, b, kws)
    d.add_option(two, 'flavor', ('--flavor',), annotation=str,
                 default=None)
    def h3(x, s: two = None):
        return (x, s)
    assert both(h3, ['X', 'p', 'q', '--flavor', 'hot'],
                decorations=d) == \
        ('ok', ('X', ('p', 'q', {'flavor': 'hot'})))


def test_run_mcp_hardening():
    # the Sol review's finding #2 (2026-09-03): one bad call never
    # ends the session.  Expected command failures come back as tool
    # results marked isError; unexpected exceptions come back as
    # JSON-RPC internal errors; malformed and non-object requests get
    # protocol errors; version negotiation never rubber-stamps.  The
    # load-bearing regression: after EVERY failure below, a later
    # call on the SAME server still succeeds.
    import json as _json
    import appeal
    from appeal import run_mcp
    def go(arguments):
        x = arguments.get('x')
        if x == 'sad':
            raise appeal.CommandError("can't divide by zero")
        if x == 'boom':
            raise RuntimeError('cosmic rays')
        return f'got {x}'
    tools = {'go': ('Go places.',
                    {'type': 'object', 'properties': {}}, go)}
    lines = [
        # version negotiation: a supported version echoes...
        ('{"jsonrpc": "2.0", "id": 1, "method": "initialize", '
         '"params": {"protocolVersion": "2024-11-05"}}'),
        # ...an unsupported one gets the latest we DO speak
        ('{"jsonrpc": "2.0", "id": 2, "method": "initialize", '
         '"params": {"protocolVersion": "totally-unsupported"}}'),
        # a command raising CommandError: a tool result, isError
        ('{"jsonrpc": "2.0", "id": 3, "method": "tools/call", '
         '"params": {"name": "go", "arguments": {"x": "sad"}}}'),
        # an unexpected exception: internal error, loop survives
        ('{"jsonrpc": "2.0", "id": 4, "method": "tools/call", '
         '"params": {"name": "go", "arguments": {"x": "boom"}}}'),
        # malformed JSON: parse error with id null, not silence
        'this is not json',
        # valid JSON, not an object: invalid request, not a crash
        '[]',
        '5',
        # params/arguments that aren\'t objects: invalid params
        '{"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": []}',
        ('{"jsonrpc": "2.0", "id": 6, "method": "tools/call", '
         '"params": {"name": "go", "arguments": [1, 2]}}'),
        # THE REGRESSION: after all of the above, the server still serves
        ('{"jsonrpc": "2.0", "id": 7, "method": "tools/call", '
         '"params": {"name": "go", "arguments": {"x": "ok"}}}'),
        ]
    old_stdin = sys.stdin
    out = io.StringIO()
    try:
        sys.stdin = io.StringIO('\n'.join(lines) + '\n')
        with contextlib.redirect_stdout(out):
            assert run_mcp(tools, 'prog', '1.0') == 0
    finally:
        sys.stdin = old_stdin
    replies = [_json.loads(line) for line in out.getvalue().splitlines()]
    by_id = {}
    nulls = []
    for r in replies:
        if r.get('id') is None:
            nulls.append(r)
        else:
            by_id[r['id']] = r
    assert by_id[1]['result']['protocolVersion'] == '2024-11-05'
    assert by_id[2]['result']['protocolVersion'] == '2024-11-05'
    r3 = by_id[3]['result']
    assert r3['isError'] and "can't divide by zero" in r3['content'][0]['text']
    assert by_id[4]['error']['code'] == -32603
    assert 'RuntimeError' in by_id[4]['error']['message']
    codes = sorted(r['error']['code'] for r in nulls)
    assert codes == [-32700, -32600, -32600], codes
    assert by_id[5]['error']['code'] == -32602
    assert by_id[6]['error']['code'] == -32602
    assert by_id[7]['result']['content'][0]['text'] == 'got ok'


def test_mcp_class_global_method_tools():
    # a class-based program: __init__ constructs at startup,
    # method tools dispatch bound (in-process, EOF stdin)
    app = Appeal(name='svc')
    @app.global_command()
    @app.option('tag', '--tag', config='service_tag')
    class Svc:
        def __init__(self, *, tag=''):
            self.tag = tag
        @app.command()
        def ping(self):
            return 'pong ' + self.tag
        @app.command()
        class Sub:
            # a leaf class command (class-as-namespace): its tool
            # plan constructs through the parent instance
            def __init__(self, n: int):
                self.n = n
    old_stdin = sys.stdin
    out = io.StringIO()
    try:
        sys.stdin = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = app.mcp(config={'service_tag': 'T'})
    finally:
        sys.stdin = old_stdin
    assert code == 0


def test_runtime_token_and_set_edges():
    def loud():
        return 'LOUD'
    def gm(*, mode: loud = 'quiet'):
        return mode
    got = both(gm, ['--mode=x'])
    assert got == ('usage', "option '--mode' doesn't take a value"), got


def test_run_themed_errors():
    from appeal import UsageError
    class FakeTTY(io.StringIO):
        def isatty(self):
            return True
    old_env = dict(os.environ)
    os.environ.pop('NO_COLOR', None)
    os.environ.pop('FORCE_COLOR', None)
    os.environ['TERM'] = 'xterm-256color'
    tty = FakeTTY()
    app = Appeal(name='prog', default_mappings=None, errors=tty)
    @app.command()
    def bad():
        # usage is a trailer callable usage(file) -> str
        raise UsageError('nope', lambda file: 'usage: prog x')
    try:
        # stylesheet=None: auto--the fake tty (and willing TERM)
        # gets appeal_theme over the ANSI 16
        code = app.run(['bad'])
    finally:
        os.environ.clear()
        os.environ.update(old_env)
    text = tty.getvalue()
    assert code == 2 and 'error:' in text and '\x1b[' in text


def test_wrap_words_variants():
    from appeal.presentation import split_text_with_code, wrap_words
    w = split_text_with_code('p one\n\n    c\td\n    e', code_indent=4)
    got = wrap_words(w, margin=24, code_indent='   ', indent='  ',
                     left_column=3)
    assert got == '  p one\n\n       c      d\n       e', repr(got)
    # tab-indented code lines
    w2 = split_text_with_code('\tcode tabbed\n\tmore')
    got = wrap_words(w2, margin=30)
    assert got == '        code tabbed\n        more', repr(got)
    # prose tab words wrap at the margin and die with the line
    w3 = split_text_with_code('word\ta word\tb word\tc word\td')
    got = wrap_words(w3, margin=12)
    assert got == 'word    a\nword    b\nword    c\nword    d', repr(got)
    try:
        split_text_with_code('s', code_indent=True)
        assert False, 'expected TypeError'
    except TypeError:
        pass


def test_merge_columns_overflow_shapes():
    from appeal.presentation import merge_columns, OverflowStrategy
    # adjacent overflows merge into one region
    c1 = ['loooooooooooong1', 'x', 'loooooooooooong2']
    got = merge_columns((c1, 4, 6), (['r1', 'r2', 'r3'], 4, 6),
                        overflow_strategy=OverflowStrategy.DELAY_ALL,
                        overflow_before=1, overflow_after=1)
    assert 'r3' in got
    # an overflow on the last line pads the tail
    c2 = ['a', 'loooooooooooongtail']
    got = merge_columns((c2, 4, 6), (['r1', 'r2'], 4, 6),
                        overflow_strategy=OverflowStrategy.DELAY_ALL,
                        overflow_after=2)
    assert got.rstrip().endswith('r2'), repr(got)


def test_format_definition_list_tab_definition():
    from appeal.presentation import format_definition_list
    got = format_definition_list(
        [('t', 'alpha\tbeta gamma delta epsilon zeta')], margin=30)
    assert got == ('  t  alpha   beta gamma delta\n'
                   '     epsilon zeta'), repr(got)


def test_completion_more_corners():
    # a plain command reached through a set with no global
    app2 = Appeal(name='c3')
    @app2.command()
    def solo(x, *, level: int = 0):
        return x
    assert app2.complete(['solo'], '') == []
    got = app2.complete(['solo'], '-')
    assert '--level' in got and '--help' in got
    # a global command's value option pending; a dash at the
    # command boundary offers the global's options
    app3 = Appeal(name='c4')
    @app3.global_command()
    def top(*, level: int = 0):
        return 0
    @app3.command()
    def run2(x):
        return x
    assert app3.complete(['--level'], '') == []
    assert app3.complete([], '-') == ['--help', '--level', '-h', '-l']
    assert app3.complete(['run2'], 'x') == []
    # a nested parent's own options and pending values
    app4 = Appeal(name='c5')
    db4 = app4.command('db')
    @db4
    class Db:
        def __init__(self, label, *, tag=''):
            self.label = label
        @db4.command()
        def wipe(self):
            pass
    got = app4.complete(['db'], '-')
    assert '--tag' in got, got
    assert app4.complete(['db', '--tag'], '') == []


def test_run_mcp_ping():
    import json as _json
    from appeal import run_mcp
    old_stdin = sys.stdin
    out = io.StringIO()
    try:
        sys.stdin = io.StringIO(
            '{"jsonrpc": "2.0", "id": 7, "method": "ping"}\n')
        with contextlib.redirect_stdout(out):
            run_mcp({}, 'prog')
    finally:
        sys.stdin = old_stdin
    reply = _json.loads(out.getvalue())
    assert reply['id'] == 7 and reply['result'] == {}


def test_section_template_more_fails():
    # a custom template reorders the page; suppression still
    # holds (no commands -> no Cmds: section)
    from appeal.presentation import render_help_page
    template = ('usage: {usage}\n\nOpts:\n  {options}\n\n'
                '{summary}\n\n{doc}\n\nArgs:\n  {arguments}\n\n'
                'Cmds:\n  {commands}\n\nTopics:\n  {topics}')
    corpus = {'summary': _blocks('Sum.'), 'documentation': _blocks('Prose.'),
              'arguments': [('a', _blocks('doc a'), ())],
              'options': [('-x', [], ())], 'commands': [], 'topics': []}
    page = render_help_page(['t', '[-x]', 'a'], corpus, template,
                            stylesheet=False)
    assert page.index('Opts:') < page.index('Sum.') < \
        page.index('Args:'), page
    assert 'Cmds:' not in page
    assert '-x' in page and 'a  doc a' in page


# ---------------------------------------------------------------------
# batch 10: the residue--pinned corner by corner


def test_codegen_absorbing_nonzero_minimum():
    # an absorbing skippable group whose body NEEDS an operand:
    # no forcing branch, just take-or-default
    def ab3(first: int, *rest: int, deep=False):
        return (first, rest, deep)
    def f(x, s: ab3 = None):
        return (x, s)
    assert both(f, ['X']) == ('ok', ('X', None))
    assert both(f, ['X', '1', '2']) == ('ok', ('X', (1, (2,), False)))


def test_windowed_group_kwargs_options():
    # a *args group carrying **kwargs declarations: windowed
    # delivery works (unlike a plain group's--see the parity pin)
    from appeal.frontend import Decorations
    def rep(x, *, deep=False, **kws):
        return (x, deep, kws)
    d = Decorations()
    d.add_option(rep, 'zesty', ('--zesty',), annotation=str,
                 default=None)
    def f(*occ: rep):
        return occ
    got = both(f, ['a', '--zesty', 'v'], decorations=d)
    assert got == ('ok', (('a', False, {'zesty': 'v'}),)), got


def test_short_option_equals_refusal():
    def loud():
        return 'LOUD'
    def gm(*, mode: loud = 'quiet'):
        return mode
    got = both(gm, ['-m=x'])
    assert got == ('usage', "option '-m' doesn't take a value"), got


def test_completion_internals_direct():
    from appeal import complete_command, complete_command_set
    from appeal.completion import completion_table, completion_set_table
    def go(x, *, level: int = 0):
        return x
    t = completion_table(build_plan(go))
    assert complete_command(t, ['a'], '') == []      # saturated
    # (the set tables are read off a program's tree: these have no head)
    def program(*, repeat=False, precommand=None):
        app = Appeal(name='p', default_mappings=None, repeat=repeat)
        if precommand is not None:
            app.precommand()(precommand)
        app.command()(go)
        return app
    st = completion_set_table(program())
    assert complete_command_set(st, ['go'], 'x') == []
    assert complete_command_set(st, [], '-') == []
    def gtop(g1, *, trace=False):
        return g1
    st2 = completion_set_table(program(precommand=gtop))
    assert complete_command_set(st2, ['op', 'go'], 'x') == []
    assert complete_command_set(st2, ['op', 'go', 'a'], '') == []
    # cycling: a saturated command's tail offers the next word
    st3 = completion_set_table(program(repeat=True))
    assert complete_command_set(st3, ['go', 'a'], 'g') == ['go']


def test_wrap_words_final_pins():
    from appeal.presentation import split_text_with_code, wrap_words
    # empty words are skipped; a prose tab wraps and dies
    assert wrap_words(['a', '', 'b'], margin=10) == 'a b'
    assert wrap_words(['aaaaaaa', '\t', 'bbbb'], margin=10) == \
        'aaaaaaa\nbbbb'
    # code_indent without indent
    w = split_text_with_code('p\n\n    c\te', code_indent=4)
    assert wrap_words(w, margin=20, code_indent='  ') == 'p\n\n      c e'
    # tabs riding code lines land on the page's stops
    for s, expected in (('    a\t\tb', '    a           b'),
                        ('    \tx after', '        x after'),
                        ('    aa\tbb\n    c d e f g h',
                         '    aa  bb\n    c d e f g h')):
        got = wrap_words(split_text_with_code(s), margin=14)
        assert got == expected, (s, repr(got))


def test_definition_list_fussy_tab():
    from appeal.presentation import format_definition_list
    got = format_definition_list(
        [('t', 'aa\tbb cc dd ee ff gg')], margin=24,
        definition_left_column=8)
    assert got == '  t    aa      bb cc dd\n       ee ff gg', repr(got)
    # page-absolute tabs: the definition renders in place
    got = format_definition_list([('t', 'aa\tbb')], margin=30,
                                 definition_relative_tabs=False)
    assert 'aa' in got and 'bb' in got, repr(got)


def test_wrap_words_leading_tab_stream():
    # tabs at the start of a line: only a hand-built stream gets
    # here--the stop advances from the line's start, no wrap check
    from appeal.presentation import wrap_words
    got = wrap_words(['\t', 'x'], margin=20)
    assert got == '        x', repr(got)


def test_build_origin_carrying_instance():
    # an INSTANCE with __origin__ (not a GenericAlias, which
    # pre-3.11 masquerades as a type): every predicate declines,
    # and the leaf check refuses by name
    class FakeGeneric:
        __origin__ = set
        def __call__(self, v):
            return v
    def f(*, o: FakeGeneric() = None):
        return o
    try:
        build_plan(f)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'generic' in str(e), e


def test_windowed_option_before_first_window():
    # a windowed option spoken before the first window's operand:
    # it clamps to the first window (v1's float-free heritage)
    def rep(x, *, vol: int = 0):
        return (x, vol)
    def f(a, *occ: rep):
        return (a, occ)
    got = both(f, ['--vol', '5', 'A', 'w1', 'w2'])
    assert got == ('ok', ('A', (('w1', 5), ('w2', 0)))), got


def test_completion_boundary_and_help():
    from appeal import complete_command_set
    from appeal.completion import completion_set_table
    def go(x, *, level: int = 0):
        return x
    def gtop2(g1, g2=None, *, trace=False):
        return (g1, g2)
    # the global's minimum met, next word names a command: the
    # boundary splits the scan there
    with_head = Appeal(name='p', default_mappings=None)
    with_head.precommand()(gtop2)
    with_head.command()(go)
    with_head.default()(lambda: None)   # a valid default: g2 isn't promoted
    st = completion_set_table(with_head)
    got = complete_command_set(st, ['op', 'go'], '-')
    assert '--level' in got, got
    # a set with no real `help` command doesn't complete `help` topics:
    # the synthesized help word is gone, default_mappings is the only
    # source of a help command now
    headless = Appeal(name='p', default_mappings=None)
    headless.command()(go)
    st2 = completion_set_table(headless)
    assert complete_command_set(st2, ['help', 'go'], '-') == []
    assert complete_command_set(st2, ['help', 'zzz'], 'x') == []
    assert complete_command_set(st2, ['help'], 'g') == []


def test_entry_points_default_to_sys_argv():
    # main/process/parse all take `args`, defaulting to sys.argv[1:]
    # when None (the border reads the real command line); an
    # explicit args list bypasses sys.argv entirely
    app = Appeal(name='ep')
    @app.command()
    def go(x: int):
        return x
    saved = sys.argv
    try:
        sys.argv = ['ep', 'go', '5']
        assert app.process(['go', '5']).result == 5
        try:
            app.main()
            code = 0
        except SystemExit as e:
            code = e.code
        assert code == 5                    # go's nonzero int IS the code
        sys.argv = ['ep']                      # a different command line
        assert app.process(['go', '9']).result == 9   # explicit wins, no sys.argv
    finally:
        sys.argv = saved


# ---------------------------------------------------------------------
# The branch-coverage completion tests (2026-07-16): black-box tests
# closing the partial branches the statement-coverage push left.
# Larry's rule for these: no pragmas, no white-box internals-forcing.
# 34 of 46 partial branches closed below; the WALL-LIST--the 12 that
# would need a pragma or internals-forcing, with why--so `coverage
# --branch` reads 99% by design, not neglect:
#
#   __init__.py 109->126   _config_vet(command_plan_for=None) with an
#                          unknown key: all three callers pass plan_for
#   __init__.py 621->619   indent= re-indents a FRESH default_templates
#                          copy at construction; all three keys present
#   build.py    936->826   all five Parameter kinds `continue`; the
#                          not-VAR_KEYWORD fall-through is dead

def test_branch_schema_and_read_edges():
    from appeal.schema import mcp_input_schema
    from appeal.load import read_mapping

    # a *args converter with parameters is a per-instance GROUP,
    # exactly as the non-*args path treats it (single-parameter
    # included--a lone int-typed param must still convert its
    # operand; differential-caught 2026-08-16).  Its items describe is
    # the group's, so a one-str-param converter reads as the group's
    # anyOf (string, or the by-name object).
    def conv(s):
        return s
    def f(*tags: conv):
        return tags
    s = mcp_input_schema(build_plan(f))
    assert s['properties']['tags']['type'] == 'array', s
    # a one-str-param converter is a DEGENERATE single-operand group:
    # transparent, so items is the leaf type (string), not the object
    assert s['properties']['tags']['items'] == {'type': 'string'}, s

    # a flag config value that's neither str, bool, nor 0/1 refuses
    def g(*, dry=False):
        return dry
    try:
        read_mapping(build_plan(g), {'dry': 3.5})
        assert False, 'expected AppealDataError'
    except AppealDataError:
        pass

    # a **kwargs-delivered option absent from the mapping is OMITTED
    # (not defaulted)--both in read_mapping and in the group-sequence
    # filler
    def h(a, *, real: int = 1, **kw):
        return (a, real, kw)
    d = appeal.Decorations()
    d.add_option(h, 'extra', ('--extra',),
                 annotation=str, default=None)
    assert read_mapping(build_plan(h, decorations=d),
                        {'a': 'x'}) == ('x', 1, {})

    def gconv(u: int = 0, *, gopt: int = 1, **gkw):
        return (u, gopt, gkw)
    d.add_option(gconv, 'gextra', ('--gextra',),
                 annotation=str, default=None)
    def h2(a, *, where: gconv = None):
        return (a, where)
    got = read_mapping(build_plan(h2, decorations=d),
                       {'a': 'x', 'where': [5]})
    assert got == ('x', (5, 1, {})), got


def test_schema_degenerate_group_transparent():
    from appeal.schema import mcp_input_schema
    # a single-operand chain collapses to the innermost leaf (0.6.4's
    # degenerate annotation tree; ruled 2026-08-16): a: mything ->
    # otherthing -> int schemas as a plain integer, not an object
    def otherthing(i: int):
        return i
    def mything(o: otherthing):
        return o
    def cmd(a: mything, name: str):
        return (a, name)
    props = mcp_input_schema(build_plan(cmd))['properties']
    assert props['a'] == {'type': 'integer'}, props
    assert props['name'] == {'type': 'string'}, props
    # a group that takes MORE than one operand is not degenerate: it
    # keeps its structure (anyOf scalar-or-object)
    def point(x: int, y: int = 0):
        return (x, y)
    def c2(p: point):
        return p
    entry = mcp_input_schema(build_plan(c2))['properties']['p']
    assert 'anyOf' in entry, entry


def test_branch_run_error_edges():
    # a data error raised inside a command reaches run() wearing the
    # usage trailer the dispatch boundary attached: error, blank, usage
    app = Appeal(name='t', default_mappings=None, stylesheet=False)
    @app.precommand()
    def d():
        raise AppealDataError('data from inside')
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = app.run([])
    assert code == 2 and err.getvalue() == 'error: data from inside\n\nusage: t\n', err.getvalue()


def test_branch_negative_number_global_operand():
    # a negative-number token is an operand even mid-scan at a
    # command boundary check (the global command's window)
    app = Appeal(name='t')
    @app.global_command()
    def glob(a: int, b: int):
        return None
    @app.command()
    def addc(x: int):
        return x
    assert app.process(['-5', '-6', 'addc', '7']).result == 7


def test_branch_completion_edges():
    from appeal.completion import completions_set
    from appeal import completion_reentry

    # a repeatable option already on the line still completes
    def f(*, tag: appeal.accumulator[str] = ()):
        return tag
    assert '--tag' in appeal.completions(build_plan(f), ['--tag', 'x'], '--')

    # fish reentry with an EMPTY current token (cursor after a space)
    seen = []
    old = dict(os.environ)
    os.environ.update({'_APPEAL_COMPLETE': 'fish',
                       'COMP_WORDS': 'p\nx', 'COMP_CWORD': ''})
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            completion_reentry(lambda b, p: seen.append((b, p)) or [], 'p')
    finally:
        os.environ.clear()
        os.environ.update(old)
    assert seen == [(['x'], '')], seen

    # `help <nested-set> <TAB>`: no opinion (a set has no one page)
    def db_global():
        pass
    def mig(x):
        pass
    def top():
        pass
    nested = Appeal(name='n', default_mappings=None)
    nested.command('db')(db_global)
    nested.command('db').command()(mig)
    nested.command()(top)
    assert completions_set(nested, ['help', 'db'], '') == []

    # cycling resolution: an entered, non-repeat inner set is
    # ineligible--the word resolves to the repeat root instead
    def rootcmd():
        pass
    cycling = Appeal(name='c', default_mappings=None, repeat=True)
    cycling.command('db')(db_global)
    cycling.command('db').command()(mig)
    cycling.command()(rootcmd)
    completions_set(cycling, ['db', 'mig', 'X', 'rootcmd'], '')


def test_branch_text_formatter_edges():
    from appeal.presentation import wrap_words, split_text_with_code, format_definition_list, merge_columns, OverflowStrategy, render_help_page, default_template, appeal_theme

    # code_indent=0 turns code detection off entirely
    split_text_with_code('para one\n\n    indented, not code\n',
                         code_indent=0)

    # a definition that wraps to nothing renders a bare term
    format_definition_list([('term', '')], 40)
    format_definition_list([('term', '\n')], 40)

    # bytes mode with explicit indent/spacer (the sentinels
    # untriggered)
    format_definition_list([(b'term', b'text')], 40,
                           indent=b' ', spacer=b' ')

    # two NON-adjacent overflows in one column stay separate regions
    col1 = (['WWWWWWWWWWWWWWW', 'b', 'c', 'WWWWWWWWWWWWWWW', 'e'], 4, 8)
    col2 = (['1', '2', '3', '4', '5'], 4, 10)
    merge_columns(col1, col2,
                  overflow_strategy=OverflowStrategy.INTRUDE_ALL)
    merge_columns(col1, col2,
                  overflow_strategy=OverflowStrategy.DELAY_ALL)

    # the usage line is its UNITS, structurally (no tokenizer): a bracket
    # group one unit, a required option its strings and operands, a
    # required group breaking only at the groups inside it
    from big.stylesheet import strip_styles
    def units(fn):
        return [strip_styles(u) for u in build_plan(fn).usage_units()]
    def prog(a, b=1, *, opt='', need): pass
    assert units(prog) == ['prog', '[-o|--opt <OPT>]', '-n|--need <NEED>', '<A>', '[<B>]']
    def group(x, *, deep: int = 0): pass
    def prog2(*, g: group): pass
    assert units(prog2) == ['prog2', '-g', '[-d|--deep <DEEP>]', '<G>']

    # themed table painting walks PAST a wrapped description's
    # continuation lines to find the next row
    from appeal.presentation import merge_docs
    def draw(shape, *, verbose=False, times: int = 1):
        """
        Draws.

        # Options
        verbose
        : a very long narration that will definitely need
          to be wrapped across multiple lines when rendered into
          the table column because it keeps going artisanally.
        times
        : short.
        """
    plan = build_plan(draw)
    from big.markdown import markdown_defaults
    from big.stylesheet import (StyleSheet, ansi_16_color_palette,
                                transforms)
    sheet = (markdown_defaults | transforms | ansi_16_color_palette
             | StyleSheet(appeal_theme))
    page = render_help_page(plan.usage_units(), merge_docs(plan),
                            default_template, margin=50,
                            plain_stylesheet=sheet)
    assert '\x1b[' in page


def test_branch_repl_data_error_without_usage():
    # a command raising AppealDataError with no usage: the repl
    # prints the message and prompts on
    app = Appeal(name='r')
    @app.command()
    def kaboom():
        raise AppealDataError('no usage here')
    stdin = io.StringIO('kaboom\n')
    out = io.StringIO()
    old = sys.stdin
    sys.stdin = stdin
    try:
        with contextlib.redirect_stdout(out):
            app.repl()
    finally:
        sys.stdin = old
    assert 'no usage here' in out.getvalue()


def test_branch_first_parse_race_losers():
    # the double-checked-lock LOSER branches: both threads must get
    # past the fast path before either installs.  A gate inside the
    # command's own signature probe (user code, run at build time)
    # makes the race deterministic.
    import threading
    import inspect

    def make_gate(parties=2):
        lock, count, evt = threading.Lock(), [0], threading.Event()
        def gate():
            with lock:
                count[0] += 1
                if count[0] >= parties:
                    evt.set()
            evt.wait(timeout=10)
        return gate

    class SlowSig:
        def __init__(self, gate):
            self.__name__ = 'slowsig'
            self._gate = gate
        @property
        def __signature__(self):
            self._gate()
            return inspect.Signature([inspect.Parameter(
                'a', inspect.Parameter.POSITIONAL_OR_KEYWORD)])
        def __call__(self, a):
            return a

    def race(app, argv):
        results, errors = [], []
        def runner():
            try:
                results.append(app.process(list(argv)).result)
            except Exception as e:      # pragma: no cover
                errors.append(e)
        threads = [threading.Thread(target=runner) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors
        return results

    # global-command-only app: the global-plan and single-parse
    # installs each get a loser
    app = Appeal(name='race1')
    app.global_command()(SlowSig(make_gate()))
    assert race(app, ['x']) == ['x', 'x']

    # command-set app: the set-pieces install gets a loser
    app2 = Appeal(name='race2')
    app2.global_command()(SlowSig(make_gate()))
    @app2.command()
    def go():
        return 'went'
    assert race(app2, ['y', 'go']) == ['went', 'went']


BRANCH_EDGE_MODULE = '''\
import appeal
app = appeal.Appeal(name='tool')

@app.global_command()
class Tool:
    def __init__(self, base='.', *, verbose=False):
        self.base = base

    @app.command()
    def work(self):
        'Works.'
        return self.base

class Sneaky(dict):
    'A container whose repr lies: parses fine, compares unequal.'
    def __repr__(self):
        return '{}'

class PtOpt(appeal.Option):
    def __init__(self, default):
        self.v = dict(default) if default else {}
    def option(self, k, v):
        self.v[k] = v
    def __call__(self):
        return self.v

def sneaky_default(x, *, pt: PtOpt = Sneaky({'a': 1})):
    print(x, pt)
'''


def test_degenerate_leaf_type_non_degenerate():
    # the schema's degenerate-chain collapse returns None for the
    # shapes that AREN'T a single non-repeating operand
    from appeal.schema import _degenerate_leaf_type
    one_each = {'operand_counts': {'minimum': 1, 'maximum': 1}}
    assert _degenerate_leaf_type({**one_each, 'operands': []}) is None
    assert _degenerate_leaf_type(
        {**one_each, 'operands': [{'repeat': True}]}) is None


def test_default_options_policy_proxy():
    # a custom default_options policy drives the registrar proxy:
    # zero strings unmap, annotation=/default= is refused, and
    # attribute access delegates to the app
    import appeal
    seen = {}
    def policy(proxy, callable, name):
        seen['app_name'] = proxy.name           # __getattr__ -> app
        # zero strings: unmap; the returned decorator is a no-op
        assert proxy.option(name)(callable) is callable
        try:
            proxy.option(name, '-x', annotation=int)
        except appeal.AppealConfigurationError:
            seen['refused'] = True
    app = appeal.Appeal('demo', default_options=policy)
    @app.command()
    def go(x, *, verbose=False):
        return x
    assert app.process(['go', 'z']).result == 'z'
    assert seen['app_name'] == 'demo' and seen.get('refused')


def test_oparg_name_fallbacks():
    import appeal
    from appeal import build_plan
    from big.stylesheet import strip_styles
    # a MultiOption whose option() takes several operands: each oparg
    # is named after its converter type
    class Pair(appeal.MultiOption):
        def __init__(self, default): self.v = []
        def option(self, a: int, b: int): self.v.append((a, b))
        def __call__(self): return self.v
    def cmd(*, p: Pair = []):
        return p
    assert '-p' in strip_styles(build_plan(cmd).usage())
    # a tuple[...] option: element type names (3.9+ builtin-generic spelling)
    if sys.version_info >= (3, 9):
        def cmd2(*, pt: tuple[int, int] = ()):
            return pt
        assert '--pt' in strip_styles(build_plan(cmd2).usage())


def test_backend_nested_chain_value_option_needs_value():
    # a VALUE option three levels down in a positional-group chain, fired with
    # no value after it, reports that it needs one (ConjureChainBinding's value
    # branch: the whole chain conjures, then the value is missing)
    import appeal
    from appeal.backend import build_converters
    from appeal import build_plan, execute
    def first_child(*, verbose=False):
        return verbose
    def enfant(*, flag: int = 0):
        return flag
    def parent(fc: first_child = None, et: enfant = None):
        return (fc, et)
    def grandparent(p: parent = None):
        return p
    cls = build_converters([build_plan(grandparent)])[
        build_plan(grandparent).key]
    try:
        execute({'grandparent': cls}, ['grandparent', '--flag'])
        assert False, 'expected AppealDataError'
    except appeal.AppealDataError as e:
        assert "option '--flag' requires a value" in str(e), e


def test_backend_availability_and_counts():
    import appeal
    from appeal.backend import build_converters
    from appeal import build_plan, execute
    def run(f, argv):
        plan = build_plan(f)
        word = plan.name.replace('_', '-')
        cls = build_converters([plan])[plan.key]
        try:
            return ('ok', execute({word: cls}, [word] + list(argv)))
        except appeal.AppealDataError as e:
            return ('usage', str(e))
    # _valid_counts renders a group option's valid operand counts, including
    # the optional-leaf ({0, 1}) branch: grp(a, b=0) accepts 1 or 2
    def grp(a: int, b: int = 0):
        return (a, b)
    def f1(*, g: grp = None, tail=''):
        return g
    assert run(f1, ['-g']) == ('usage', "option '-g' takes 1 or 2")
    # _own_shape skips a RepeatInstruction: a *args-bearing group summoned by
    # its own option, starved of its fixed operand, names that operand
    def sub(first: int, *rest: int, tag=False):
        return (first, rest, tag)
    def d3(g: sub = None, tail=''):
        return g
    assert run(d3, ['--tag']) == \
        ('usage', "'--tag' only becomes available if you specify <FIRST>")
    # _own_shape reads a PreOptionInstruction (a nested-group chain); when the
    # starved converter typed no option of its own, the hint is 'expected ...'
    def leaf(x: int, *, flag=False):
        return (x, flag)
    def mid(a: int, inner: leaf = None):
        return (a, inner)
    def d5(m: mid = None, tail=''):
        return m
    assert run(d5, ['--flag']) == ('usage', 'expected <A>')
    # a group's single-oparg VALUE option whose string the command ALSO owns
    # is shadowed (the command's own wins) when building the group's PreOptions
    def vgrp(x: int, *, level: str = 'info'):
        return (x, level)
    def owns_level(g: vgrp = None, *, level: str = 'info'):
        return (g, level)
    assert run(owns_level, ['--level', 'debug', '5']) == ('ok', ((5, 'info'), 'debug'))
    # the same shadow at a NESTED subchain level (grandparent -> parent -> leaf)
    def leaf2(x: int, *, flag=False):
        return (x, flag)
    def mid2(inner: leaf2 = None, *, flag=False):
        return (inner, flag)
    def owns_flag(m: mid2 = None, *, flag=False):
        return (m, flag)
    assert run(owns_flag, ['--flag']) == ('ok', (None, True))


def test_frontend_signature_resolution():
    from appeal.frontend import signature, build_plan
    def fn(x):
        pass
    signature(fn)                              # a plain function
    class C:
        def m(self, x):
            pass
    signature(C().m)                           # a bound method
    class Plain:
        pass
    assert len(signature(Plain).parameters) == 0   # plain class: no params
    class CallInst:
        def __call__(self, x):
            pass
    signature(CallInst())                      # a callable instance
    # subtree_option_keys: every option key in the tree
    def cmd(a, *, v=False):
        pass
    assert '-v' in build_plan(cmd).subtree_option_keys()


def test_frontend_parameter_dunders():
    from appeal.frontend import empty, Parameter
    assert repr(empty) == '<empty>'                      # _Empty.__repr__
    k = Parameter.KEYWORD_ONLY
    assert repr(k) == 'KEYWORD_ONLY'                     # _Kind.__repr__
    # _Kind.__lt__: orders by ordinal for another kind, else NotImplemented
    assert isinstance(Parameter.POSITIONAL_ONLY
                      < Parameter.KEYWORD_ONLY, bool)
    assert k.__lt__(5) is NotImplemented
    assert "Parameter 'x'" in repr(Parameter('x', k))    # Parameter.__repr__


def test_frontend_reachable_edges():
    import sys
    from appeal.frontend import (_resolve, build_plan, Plan,
                                 dereference_annotated, _is_repeat_group)
    # _resolve: a __func__-bearing object with no proxied __code__ and no
    # __self__ (a classmethod object) -> (underlying func, skip-first)
    def plain(cls, x):
        return x
    func, skip = _resolve(classmethod(plain))
    assert func is plain and skip is True
    # _resolve: a class defining __new__ (with params) but not __init__
    class NewOnly:
        def __new__(cls, x):
            return super().__new__(cls)
    fn, drop = _resolve(NewOnly)
    assert drop is True
    # sole_terminal_slot: a plan with a terminal AND a nested group that
    # itself has a terminal has more than one operand -> not transparent
    def inner(x: int):
        return x
    def outer(a: int, b: inner = None):
        return (a, b)
    top = build_plan(outer)
    assert top.sole_terminal_slot() is None
    # clone recurses into nested-group (Plan) slot children
    assert isinstance(top.clone(), Plan)
    # dereference_annotated short-circuits when 'typing' isn't imported
    saved = sys.modules.pop('typing', None)
    try:
        assert dereference_annotated(int) is int
    finally:
        if saved is not None:
            sys.modules['typing'] = saved
    # _is_repeat_group: a recipe vocabulary product (split()) is a terminal,
    # not a repeat group
    from appeal import split
    assert _is_repeat_group(split()) is False
    # extra_overrides merges into (empty) decoration overrides for a param
    def f(x, y=1):
        return (x, y)
    try:
        build_plan(f, extra_overrides={'x': []})
    except Exception as e:
        assert 'x' in str(e)      # reaches the merge loop, then refuses 'x'


def test_frontend_reachable_edges_2():
    import appeal
    from appeal.frontend import build_plan
    from appeal.load import read_mapping
    # table_entry for a nullary option (a zero-arg converter as a flag)
    def north():
        return 'N'
    def cmd(*, direction: north = None):
        return direction
    app = appeal.Appeal('c')
    app(cmd)
    assert '--direction' in app.complete(['c'], '--dir')
    # a completion callable whose inspect.signature() raises (a bare builtin)
    # is tolerated: the structural check treats it as unknown-arity
    class BadCompl:
        completions = staticmethod(range)
    def uses(a: BadCompl = None):
        return a
    try:
        build_plan(uses)
    except appeal.AppealConfigurationError as e:
        assert 'consumes' in str(e)   # signature unreadable -> arity check path
    # a fold used as a POSITIONAL, fed a scalar (not a list) through the read
    # driver, wraps it as a single occurrence
    def cmd2(tags: appeal.accumulator[str] = []):
        return tags
    assert read_mapping(build_plan(cmd2), {'tags': 'solo'}) == ['solo']
    # a zero-width group option whose string the command also owns is
    # refused (Larry, 2026-09-18: no position could tell them apart);
    # the remedy is a remap by path, and then both are reachable
    def zg(*, flag=False):
        return flag
    def cmd3(x: zg = None, *, flag=False):
        return (x, flag)
    try:
        build_plan(cmd3)
        assert False
    except AppealConfigurationError as e:
        assert str(e) == ("option '--flag' is declared by 'cmd3' and by its "
                          "converter 'zg' (through 'x'); remap one, e.g. "
                          "@app.option('x.flag', '--x-flag')"), e
    app3 = appeal.Appeal(name='t', stylesheet=False)
    app3.option('x.flag', '--x-flag')(cmd3)
    app3.command()(cmd3)
    assert app3.process(['cmd3', '--flag']).result == (None, True)
    assert app3.process(['cmd3', '--x-flag']).result == (True, False)


def test_backend_more_errors():
    import appeal
    from appeal.backend import build_converter, build_converters
    from appeal import build_plan, execute
    def both2(fn, argv):
        plan = build_plan(fn)
        word = plan.name.replace('_', '-')
        cls = build_converters([plan])[plan.key]
        try:
            return ('ok', execute({word: cls}, [word] + list(argv)))
        except appeal.AppealDataError as e:
            return ('usage', str(e))
    # build_converter: the single-plan convenience wrapper
    def solo(x):
        return x
    assert build_converter(build_plan(solo)) is not None
    # an unknown short option inside a bundle
    def f(*, x=False, v=False):
        pass
    assert both2(f, ['-xq'])[0] == 'usage'
    # a group option at end of line needs its operand
    def host(name, *, port=22):
        return (name, port)
    def g(*, where: host = None):
        pass
    assert both2(g, ['--where'])[0] == 'usage'
    # a fold (accumulator) option at end needs a value
    def h(*, tag: appeal.accumulator[str] = ()):
        pass
    assert both2(h, ['--tag'])[0] == 'usage'

    # -- conjured converter-group fold/value options, value-count errors --
    from appeal import accumulator, MultiOption
    # a conjured VALUE option at end of line requires its value
    class HasName:
        def __init__(self, *, name: str = ''):
            self.name = name
    def cn(gg: HasName, x='x'):
        return x
    assert both2(cn, ['--name']) == ('usage', "option '--name' requires a value")
    # a conjured 0-oparg fold (counter) refuses an attached =value
    class HasVerbose:
        def __init__(self, *, verbose: appeal.counter() = 0):
            self.verbose = verbose
    def cv(gg: HasVerbose, x='x'):
        return x
    assert both2(cv, ['--verbose=3']) == \
        ('usage', "option '--verbose' doesn't take a value")
    # a conjured multi-oparg fold given too few values ('N values' wording)
    class HasPt:
        def __init__(self, *, pt: accumulator[int, int] = []):
            self.pt = pt
    def cp(gg: HasPt, x='x'):
        return x
    assert both2(cp, ['--pt', '1']) == \
        ('usage', "option '--pt' takes 2")
    # a fold with an OPTIONAL oparg tail: minimum met at end-of-line breaks
    # out cleanly (no error) rather than demanding the optional operand
    class Pair(MultiOption):
        def __init__(self, default):
            self.v = []
        def option(self, a, b=''):
            self.v.append((a, b))
        def __call__(self):
            return self.v
    class HasPair:
        def __init__(self, *, pr: Pair = []):
            self.pr = pr
    def cpr(gg: HasPair, x='x'):
        return x
    assert both2(cpr, ['--pr', 'A']) == ('ok', 'x')
    # a fold buried in a NESTED positional chain: too few values, and the
    # optional-tail break--the ordinary MultiBinding, owner conjured
    # through the chain (one implementation, one message: Astra R09)
    def enfant(*, pt: accumulator[int, int] = []):
        return pt
    def parent(e: enfant = None):
        return e
    def gp(p: parent = None, y='y'):
        return (p, y)
    assert both2(gp, ['--pt', '1']) == \
        ('usage', "option '--pt' takes 2")
    def enfant2(*, pr: Pair = []):
        return pr
    def parent2(e: enfant2 = None):
        return e
    def gp2(p: parent2 = None, y='y'):
        return (p, y)
    assert both2(gp2, ['--pr', 'A']) == ('ok', ([('A', '')], 'y'))

    # a multi-operand group used as an OPTION can't take an attached =value
    def point(x: int, y: int):
        return (x, y)
    def _absorb(*rest):
        return rest
    def opt_group(items: _absorb, tail, *, at: point = None):
        return (at, tail)
    assert both2(opt_group, ['-a=1', 'T']) == \
        ('usage', "option '-a' takes several values; it must be last in "
                  "a bundle with its values as separate words")
    # the trailing-reservation scan spans a multi-operand group option
    # (GroupBinding) and a one-operand group option with a default
    # to find the trailing operand past them (tail is reserved from the end)
    assert both2(opt_group, ['-a', '1', '2', 'T']) == ('ok', ((1, 2), 'T'))
    def maybe(v: str = None):
        return v
    def opt_group2(items: _absorb, tail, *, at: maybe = None):
        return (at, tail)
    assert both2(opt_group2, ['-a', '1', '2', 'T'])[0] in ('ok', 'usage')
    # a group whose constructor raises ValueError is a polite usage error
    # ('not a valid <group>') rather than a traceback
    class Picky:
        def __init__(self, x):
            if x == 'no':
                raise ValueError("nope")
            self.x = x
    def uses_picky(p: Picky, y='y'):
        return (p.x, y)
    assert both2(uses_picky, ['no']) == ('usage', 'not a valid Picky: nope')


def test_trailing_reservation_scan_option_kinds():
    # enter()'s reservation scan skips options of every binding kind
    # (and their opargs) to find the trailing operand at the end; an
    # option the converter doesn't own is the scan's boundary.  Driven
    # through a converter-group trailing (the surviving spelling).
    import appeal
    from appeal import build_plan, execute
    from appeal.backend import build_converters
    def run(fn, argv):
        plan = build_plan(fn)
        word = plan.name.replace('_', '-')
        cls = build_converters([plan])[plan.key]
        try:
            return ('ok', execute({word: cls}, [word] + list(argv)))
        except appeal.AppealDataError as e:
            return ('usage', str(e))
    def absorb(*rest):
        return rest
    def cmd(front: absorb, dst, *, flag=False, name: str = '',
            tally: appeal.counter() = 0, tags: appeal.accumulator = []):
        return (front, dst, flag, name, tally, tags)
    # a flag (span 0), a leaf value option, a counter and an accumulator
    # (MultiBindings), a long '--opt=value', all skipped to reserve dst
    got = run(cmd, ['a', '--flag', '--name', 'N', '-t',
                    '--tags', 'x', '--name=M', 'DST'])
    assert got[0] == 'ok' and got[1][1] == 'DST', got
    # '--' encountered mid-scan
    got = run(cmd, ['a', '--', 'DST'])
    assert got[0] == 'ok' and got[1][1] == 'DST', got
    # an option the converter doesn't own is the scan boundary: a long
    # one, then a short one (each then a real "unknown option" error)
    assert run(cmd, ['a', 'DST', '--bogus'])[0] == 'usage'
    assert run(cmd, ['a', 'DST', '-Z'])[0] == 'usage'


def test_backend_execute_edges():
    import appeal
    from appeal.backend import build_converters
    def mk(fn):
        plan = build_plan(fn)
        return plan.name.replace('_', '-'), build_converters(
            [plan])[plan.key]
    def setup(*, verbose=False): return ('setup', verbose)
    def halt(*, stop=False): return 3 if stop else None
    def go(x): return ('go', x)
    _, setup_cls = mk(setup)
    _, halt_cls = mk(halt)
    word, go_cls = mk(go)
    # a precommand era runs first, binds its option, then the command runs
    assert appeal.execute({word: go_cls}, ['-v', word, 'X'],
                          precommands=[setup_cls]) == ('go', 'X')
    # a precommand returning a nonzero int halts the line
    assert appeal.execute({word: go_cls}, ['--stop', word, 'X'],
                          precommands=[halt_cls]) == 3
    # no precommands and no argv: nothing to do
    try:
        appeal.execute({}, [])
        assert False, 'expected UsageError'
    except appeal.UsageError as e:
        assert 'no command given' in str(e)
    # an unknown command word
    try:
        appeal.execute({word: go_cls}, ['bogus'])
        assert False, 'expected UsageError'
    except appeal.UsageError as e:
        assert 'unknown command' in str(e)


def test_backend_option_value_errors():
    # a flag with a non-bool attached value
    def a(*, flag=False): return flag
    status, msg = both(a, ['--flag=x'])
    assert status == 'usage' and 'true' in msg and 'false' in msg, (status, msg)
    # a counter takes no value: the LONG '--count=5' is refused with
    # "doesn't take a value"; the SHORT '-c=5' is getopt-pure, so '='
    # parses as an unknown short option
    def cnt(*, count: appeal.counter() = 0): return count
    status, msg = both(cnt, ['--count=5'])
    assert status == 'usage' and "doesn't take a value" in msg, (status, msg)
    status, msg = both(cnt, ['-c=5'])
    assert status == 'usage' and "'-='" in msg, (status, msg)
    # a value option at end of line has nothing to consume
    def b(*, name: str = ''): return name
    status, msg = both(b, ['--name'])
    assert status == 'usage' and 'requires a value' in msg, (status, msg)
    # a multi-value (two-operand converter) option: too few values,
    # and '='-packing refused
    def twovals(x: int, y: int):
        return (x, y)
    def e(*, at=None):
        return at
    e.__annotations__['at'] = twovals
    status, msg = both(e, ['--at'])
    assert status == 'usage' and 'requires 2 values' in msg, (status, msg)
    status, msg = both(e, ['--at=1'])
    assert status == 'usage' and "not '='" in msg, (status, msg)


def test_init_internal_edges():
    import appeal
    from appeal.frontend import Plan
    app = appeal.Appeal('p')
    @app.global_command()
    def g(x):
        pass
    proc = app.process(['z'])
    assert all(command is None for command, instance in proc.instances)
    # a command node with no body and no children: no callable
    empty = app.command('empty')
    assert empty._command_callable() is None
    # _sub_defaults over a subcommand set that has a default
    app2 = appeal.Appeal('q')
    db = app2.command('db')
    @db.command()
    def migrate():
        pass
    @db.default()
    def dbdefault(*words):
        pass
    assert [n._node_default for _, n in app2._iter_set_nodes()] == [dbdefault]


def test_reachable_grind_more():
    import appeal, io, contextlib
    from appeal import AppealConfigurationError as CE
    from big.stylesheet import strip_styles
    # a subcommand under a node that never gets a body -> compile error
    app = appeal.Appeal('y')
    @app.command('ghost').command()
    def s():
        pass
    @app.command()
    def real():
        pass
    try:
        app.process(['real']); assert False, 'expected CE'
    except CE:
        pass
    # mcp() refuses nested subcommands
    app2 = appeal.Appeal('w')
    d2 = app2.command('db')
    @d2.command()
    def mig():
        pass
    @app2.command()
    def db():
        pass
    try:
        app2.mcp(); assert False, 'expected CE'
    except CE as e:
        assert "nested subcommands aren't in mcp()" in str(e), e
    # documentation() with both a doc= and a command table
    app3 = appeal.Appeal('e', doc="Program prose here.")
    @app3.command()
    def c():
        "C."
    assert 'Program prose here' in app3.documentation('commonmark')
    # a bare listing with a doc override
    app4 = appeal.Appeal('f', doc="Override prose.")
    @app4.command()
    def cc():
        "CC."
    o = io.StringIO()
    with contextlib.redirect_stdout(o):
        app4.help()
    assert 'Override prose' in strip_styles(o.getvalue())


def test_reachable_grind_config_doc_version():
    import appeal, io, contextlib
    from appeal import default_global_mappings
    # a config value that fails conversion is reported as config: ...
    app = appeal.Appeal('a', default_mappings=None)
    app.config = {'jobs': 'notanint'}
    @app.global_command()
    def g(*, jobs: int = 1):
        return jobs
    try:
        app.process([]).result
        assert False, 'expected AppealDataError'
    except appeal.AppealDataError as e:
        assert 'config:' in str(e)
    # documentation() for a global-only program (no command table)
    app2 = appeal.Appeal('b')
    @app2.global_command()
    def gg(x):
        "Doc prose."
    assert 'Doc prose' in app2.documentation('commonmark')
    # a version-only default_mappings: the version precommand branch
    def version_only(app):
        app.map_version_options()
        app.map_version_command()
    app3 = appeal.Appeal('c', version='1.0', default_mappings=version_only)
    @app3.command()
    def cmd():
        "C."
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app3.main(['--version'])
        except SystemExit:
            pass
    assert out.getvalue().strip() == '1.0'


def test_reachable_grind_completion_docs():
    import appeal
    # completion builds table_entry for each option kind
    def twovals(x: int, y: int): return (x, y)
    def a(*, at=None): pass
    a.__annotations__['at'] = twovals
    app = appeal.Appeal('a'); app.command()(a)
    assert '--at' in app.complete(['a'], '--')          # value, multi
    def host(name, *, port=22): return (name, port)
    def b(*srv: host): pass
    app2 = appeal.Appeal('b'); app2.command()(b)
    assert '--port' in app2.complete(['b'], '--')        # windowed group option
    def opts(*, verbose=False): return verbose
    def c(*, o: opts = None): pass
    app3 = appeal.Appeal('c'); app3.command()(c)
    app3.complete(['c'], '--')                            # nullary group option
    # documentation(): global-only (no command table) and table+doc
    app4 = appeal.Appeal('d')
    @app4.global_command()
    def g(x):
        "Prose."
    assert app4.documentation('troff').startswith('.TH')
    app5 = appeal.Appeal('e', doc="Program prose.")
    @app5.command()
    def cmd():
        "C."
    assert 'Program prose' in app5.documentation('troff')


def test_init_reachable_edges():
    import appeal, io, contextlib
    from appeal.frontend import build_plan, Plan
    app = appeal.Appeal('p')
    @app.global_command()
    def g(x):
        "Global doc."
    assert isinstance(app.plan, Plan)                 # root .plan -> global
    def cmd(a, *, v=False):
        pass
    assert '-v' in [o.key for _, o in build_plan(cmd).all_options()]
    # tier 1: doc= overrides the program prose in the listing
    a2 = appeal.Appeal('q', doc="Override.\n\nProse here.")
    @a2.command()
    def c():
        "C."
    o = io.StringIO()
    with contextlib.redirect_stdout(o):
        a2.help()
    assert 'Override' in o.getvalue()
    # a set with no head at all: an empty corpus for the listing
    a2b = appeal.Appeal('q2', default_mappings=None)
    @a2b.command()
    def c2():
        "C2."
    o2 = io.StringIO()
    with contextlib.redirect_stdout(o2):
        a2b.help()
    assert 'C2.' in o2.getvalue()
    # a precommand's docstring documents its parameters, never the
    # program (Larry, 2026-09-18): its prose is not the listing's
    a3 = appeal.Appeal('r')
    @a3.precommand()
    def gg(x):
        "Global derived prose."
    @a3.command()
    def d():
        "D."
    o3 = io.StringIO()
    with contextlib.redirect_stdout(o3):
        a3.help()
    assert 'Global derived prose' not in o3.getvalue()


def test_init_empty_node_paths():
    # a command word named but never bound (and with no subcommands) is a
    # node with no body -- reachable through the public API
    import appeal
    Cfg = appeal.AppealConfigurationError
    app = appeal.Appeal('x')
    @app.command()
    def real(a):
        pass
    app.command('ghost')                 # creates the node, never binds it
    try:
        app.command('ghost').plan            # asking for its plan is an error
        assert False, 'expected AppealConfigurationError'
    except Cfg as e:
        assert "no command named 'ghost'" in str(e), e
    # the program-prose scan skips a bodyless child
    app2 = appeal.Appeal('y')
    @app2.command()
    def go(a):
        "Go prose."
    app2.command('empty')                # bodyless child, skipped by the scan
    assert 'Go prose' in app2.documentation('commonmark')


def test_error_usage_rendered_clean():
    # a config error carries a STYLED usage string; both main() and the REPL
    # must render it (colored on a tty, stripped otherwise), never print the
    # raw role markup.  Also covers the REPL's usage-print line.
    import appeal, io, contextlib, builtins
    cfg = {'jobs': 'notanint'}
    app = appeal.Appeal('r')
    app.config = cfg
    @app.precommand()
    def top(*, jobs: int = 1):
        pass
    @app.command()
    def work():
        return 'ok'
    # main(): the usage line is present and clean (captured -> non-tty -> plain)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            app.main(['work'])
        except SystemExit:
            pass
    # config errors are era errors: the PROGRAM usage line (decision B,
    # 2026-09-06), which carries the precommand's own --jobs option
    assert 'usage: r ' in out.getvalue(), out.getvalue()
    assert '--jobs' in out.getvalue(), out.getvalue()
    assert '⦃' not in out.getvalue(), out.getvalue()   # no role markup
    # the REPL: same styled-usage handling, against stdout
    lines = iter(['work'])
    def fake_input(prompt=''):
        try:
            return next(lines)
        except StopIteration:
            raise EOFError
    orig = builtins.input
    builtins.input = fake_input
    o = io.StringIO()
    try:
        with contextlib.redirect_stdout(o):
            app.repl()
    finally:
        builtins.input = orig
    assert 'error:' in o.getvalue() and 'usage: r ' in o.getvalue()
    assert '⦃' not in o.getvalue(), o.getvalue()


def test_init_more_reachable_edges():
    import appeal, io, contextlib
    Cfg = appeal.AppealConfigurationError
    # _plan on the root returns the global plan directly
    app = appeal.Appeal('x')
    @app.command()
    def go(a):
        pass
    assert app.plan is app.global_plan
    # a BARE app (global command via @app, empty command table) whose tier-1
    # doc= override replaces the derived program prose
    bare = appeal.Appeal('b', doc="Overridden summary.\n\nBody paragraph.\n")
    @bare
    def solo(x):
        "Original summary."
    o = io.StringIO()
    with contextlib.redirect_stdout(o):
        bare.help()
    assert 'Overridden summary' in o.getvalue()
    # _mcp_instance: a non-class program with config refuses (nothing to
    # construct); with no config it simply returns None
    fn_app = appeal.Appeal('c')
    @fn_app
    def prog(x):
        pass
    try:
        fn_app._mcp_instance({'k': 1})
        assert False
    except Cfg as e:
        assert 'no class to construct' in str(e)
    assert fn_app._mcp_instance(None) is None
    # plan_for resolves a nested subcommand by deep walk (matches[0])
    nested = appeal.Appeal('n')
    sub = nested.command('db')
    @sub.command()
    def add(a):
        pass
    @nested.command()
    def db():
        pass
    assert nested.command('db').command('add').plan is not None
    # option() on a bound app method (help's knobs) refuses an unknown param
    knobs = appeal.Appeal('k')
    @knobs.command()
    def go(a):
        pass
    try:
        knobs.option('nope', '-x')(knobs.help)
        assert False
    except Cfg as e:
        assert "no parameter 'nope'" in str(e)
    # option() on the bound help/version precommand allows only help/version
    try:
        knobs.option('bogus', '-b')(knobs._metadata_precommand)
        assert False
    except Cfg as e:
        assert 'precommand has no parameter' in str(e)
    # mcp() on a BARE app (no command table) serves the global plan itself;
    # closed stdin makes the server loop return at once
    import io as _io, sys as _sys
    bareapp = appeal.Appeal('bare')
    @bareapp
    def prog(x: int):
        "A prog."
    saved = _sys.stdin
    _sys.stdin = _io.StringIO("")
    try:
        bareapp.mcp()
    finally:
        _sys.stdin = saved


def test_init_config_layering_edges():
    import appeal
    DataErr = appeal.AppealDataError
    # a converter with an optional parameter is a group OPTION (kind='group');
    # config may feed it a dict, and a dict omitting an optional child slot
    # stops synthesizing tokens at the gap
    def grp(x: int, y: int = 0):
        return (x, y)
    app = appeal.Appeal('cfg')
    at_cfg = {}
    app.config = at_cfg
    @app.global_command()
    class Config:
        def __init__(self, src='.', *, at: grp = None):
            self.src = src
            self.at = at
    @app.command()
    def build(t):
        pass
    at_cfg.clear(); at_cfg.update({'at': {'x': 5}})
    proc = app.process(['s', 'build', 't'])
    assert proc.instances[1][1].at == (5, 0)   # y defaulted, no token for it
    at_cfg.clear(); at_cfg.update({'at': {'x': 5, 'y': 9}})
    proc = app.process(['s', 'build', 't'])
    assert proc.instances[1][1].at == (5, 9)
    # an unknown config key triggers the "where does it live?" search; a table
    # command whose plan fails to BUILD (here two indistinguishable zero-operand
    # groups) is skipped, and the search still reports the key isn't an option
    lazy = appeal.Appeal('cfg2', lazy=True)
    lazy.config = {'unknownkey': 1}
    @lazy.global_command()
    class C2:
        def __init__(self, *, verbose=False):
            self.verbose = verbose
    @lazy.command()
    def good(t):
        pass
    def fancy(*, dotted=False):
        return dotted
    @lazy.command('bad')
    def bad_cmd(a: fancy = None, b: fancy = None):
        pass
    try:
        lazy.process(['good', 't'])
        assert False
    except DataErr as e:
        assert "isn't an option" in str(e)
    # a group option's converter raising ValueError at its (deferred) render
    # reads politely as a config error, exactly as the command line does --
    # not a raw traceback
    def grp2(x: int, *, flag=False):
        if x < 0:
            raise ValueError("must be non-negative")
        return (x, flag)
    app2 = appeal.Appeal('cfg3')
    app2.config = {'at': {'x': -5}}
    @app2.global_command()
    class Config2:
        def __init__(self, *, at: grp2 = None):
            self.at = at
    @app2.command()
    def go(t):
        pass
    try:
        app2.process(['go', 't']).result
        assert False
    except DataErr as e:
        assert str(e) == 'config: must be non-negative'


def test_help_collapses_blank_line_runs():
    # a code block in a docstring can preserve two blank lines in a row, which
    # render_baked_help collapses (\n\n\n -> \n\n) so help output never shows a
    # gaping gap
    import appeal, io, contextlib
    from big.stylesheet import strip_styles
    app = appeal.Appeal('p')
    @app.command()
    def go(x):
        """Summary.

        Example:

        ```
        line one


        line two
        ```

        Done.
        """
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.help('go')
    assert '\n\n\n' not in strip_styles(out.getvalue()), out.getvalue()


def test_presentation_fiddly_reachable():
    import appeal, io, contextlib
    from big.stylesheet import strip_styles
    # a bare multi-command line prints the terse command listing
    app = appeal.Appeal('pile')
    @app.command()
    def add(item): "Add."
    @app.command()
    def rm(item): "Remove."
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            app.main([])
        except SystemExit:
            pass
    assert 'no command specified' in strip_styles(out.getvalue())
    # parse_help_template: non-whitespace before a {section} resets the
    # section's indent to '' (a complete template, all six sections)
    from appeal.presentation import parse_help_template
    parse_help_template(
        'usage: {usage}\n\n{summary}\n\n{doc}\n\n'
        '## Arguments\n{arguments}\n\n## Options\n{options}\n\n'
        '## Commands\nX{commands}\n\n## Topics\n{topics}\n')
    # a def-list with a formatted term in PROSE is big's business: it
    # renders (only a special section insists on plain terms)
    from appeal.presentation import render_markdown_help
    assert 'term' in render_markdown_help("term *x*\n: def\n")
    # a shared converter option at slot 0 (nothing before it, an
    # argument after) qualifies with '(before <ARG>)' -- the after-only
    # branch of the position qualifier
    from appeal.frontend import build_plan
    from appeal.presentation import merge_docs
    def fancy(width, *, dotted=False):
        return (width, dotted)
    def draw(a: fancy = None, mid: int = 0, b: fancy = None):
        return (a, mid, b)
    quals = [strip_styles(d) for d, _, _ in merge_docs(build_plan(draw))['options']]
    assert any('(before <MID>)' in q for q in quals), quals
    assert any('(after <MID>)' in q for q in quals), quals
    # a nested group inside an option: option_subtree recurses into the
    # option's converter's own group operand
    def inner(x: int):
        return x
    def outer(a: inner, *, flag=False):
        return a
    app2 = appeal.Appeal('n')
    @app2.command()
    def cmd(*, opt: outer = None):
        return opt
    o2 = io.StringIO()
    with contextlib.redirect_stdout(o2):
        app2.help('cmd')
    text = strip_styles(o2.getvalue())
    assert '-o|--opt' in text and '-f|--flag' in text, text
    assert text.index('-o|--opt') < text.index('-f|--flag'), text


def test_internal_helpers_direct():
    # _count_list: 1 / 2 / 3+ count renderings
    from appeal.backend import _count_list
    assert _count_list({1}) == '1'
    assert _count_list({1, 3}) == '1 or 3'
    assert _count_list({1, 2, 4}) == '1, 2, or 4'
    # render_markdown_help(width=None) measures the terminal
    from appeal.presentation import render_markdown_help
    assert 'hi' in render_markdown_help("**hi**", width=None)
    # help_stylesheet() is resolve_stylesheet(None, None)
    from appeal.presentation import help_stylesheet
    help_stylesheet()


def test_init_misconfig_and_edges():
    import appeal
    from appeal import Appeal, AppealConfigurationError as CE
    # constructor validation
    try:
        Appeal('x', default_mappings=5); assert False
    except CE:
        pass
    try:
        Appeal('x', errors=5); assert False
    except CE:
        pass
    # command(): a non-str command word
    app = Appeal('p')
    try:
        app.command(5); assert False
    except CE:
        pass
    # plan_for a word that isn't a command
    try:
        app.command('ghost').plan; assert False
    except CE:
        pass


def test_default_mappings_refusals():
    from appeal import AppealConfigurationError
    app = Appeal(name='r')
    # an option string is validated like any other
    try:
        app.map_help_options('h')
        assert False, 'expected refusal'
    except AppealConfigurationError as e:
        assert "'h'" in str(e), e
    # only the program maps version options and the two commands
    node = app.command('db')
    for call in (lambda: node.map_version_options(),
                 lambda: node.map_help_command(),
                 lambda: node.map_version_command()):
        try:
            call()
            assert False, 'expected refusal'
        except AppealConfigurationError as e:
            assert "only the program maps these, not the command 'r db'" in str(e), e
    # default_mappings= is a function or None
    try:
        Appeal(name='r2', default_mappings='help')
        assert False, 'expected refusal'
    except AppealConfigurationError as e:
        assert 'default_mappings' in str(e), e


def test_docstring_section_refusals():
    import appeal
    from appeal.presentation import parse_docstring
    # (an empty section is legal since 2026-09-10: it asks for the
    # auto-filled section)
    assert parse_docstring("S.\n\n# Arguments\n", 'x')['requested'] == {'arguments'}
    for doc, needle in [
        ("S.\n\n# Arguments\n   stray indented line\n", "definition list"),
    ]:
        try:
            parse_docstring(doc, 'x')
            assert False, 'expected refusal'
        except appeal.AppealConfigurationError as e:
            assert needle in str(e), (doc, str(e))


def test_help_margin_bad_stream():
    from appeal.presentation import help_margin
    class BadTTY:
        def isatty(self): raise ValueError('nope')
    assert help_margin(None, BadTTY()) == 79   # isatty error -> fallback 79


def test_help_margin_modes():
    # margin: an explicit int wraps at exactly that width; None
    # measures--a tty's real width, else 79 for stable captured output
    from appeal.presentation import help_margin
    import io
    class TTY(io.StringIO):
        def isatty(self): return True
    assert help_margin(50, io.StringIO()) == 50      # int: exact, non-tty
    assert help_margin(50, TTY()) == 50              # int: exact, tty
    assert help_margin(None, io.StringIO()) == 79    # None: non-tty -> 79
    assert isinstance(help_margin(None, TTY()), int)  # None: tty -> measured


def run_tests(run=None):
    (run or test.run)(name='appeal coverage suite', module=__name__)


if __name__ == '__main__':
    run_tests()
    test.finish()


def test_astra_r07_documentation_has_occurrence_identity():
    # R07: a row's identity is the OCCURRENCE, not the parameter
    # name--two sibling converters each documenting their own x
    # keep their own text (the second used to overwrite the first),
    # and one converter used twice (the frontend shares its plan)
    # documents both uses
    from appeal.presentation import merge_docs
    def left(x, y):
        "Left.\n\n# Arguments\nx\n: LEFT X\n"
        return x, y
    def right(x, y):
        "Right.\n\n# Arguments\nx\n: RIGHT X\n"
        return x, y
    def command(a: left, b: right):
        return a, b
    rows = merge_docs(build_plan(command))['arguments']
    assert [_lines(lines) for display, lines, depth in rows] == \
        [['LEFT X'], [], ['RIGHT X'], []]
    def twice(a: left, b: left):
        return a, b
    rows = merge_docs(build_plan(twice))['arguments']
    assert [_lines(lines) for display, lines, depth in rows] == \
        [['LEFT X'], [], ['LEFT X'], []]
    # a bare name at the command is the command's own parameter only;
    # the inner ones are reached by path (Larry, 2026-09-16)
    def both(a: left, b: right):
        "Both.\n\n# Arguments\nx\n: Whose?\n"
        return a, b
    try:
        merge_docs(build_plan(both))
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "did you mean one of 'a.x', 'b.x'" in str(e), e
    def both2(a: left, b: right):
        "Both.\n\n# Arguments\nb.x\n: RIGHT X, from both2.\n"
        return a, b
    rows = merge_docs(build_plan(both2))['arguments']
    assert [_lines(lines) for display, lines, depth in rows] == \
        [['LEFT X'], [], ['RIGHT X, from both2.'], []]


def test_astra_r12_bad_tool_name_keeps_serving():
    # R12: a malformed params.name (not a string) is a -32602 reply,
    # not a crash that ends the session
    import contextlib, io, json
    from unittest.mock import patch
    from appeal.mcp import run_mcp
    requests = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
         'params': {'name': []}},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'ping'},
    ]
    incoming = io.StringIO(''.join(json.dumps(r) + '\n' for r in requests))
    out = io.StringIO()
    with patch.object(sys, 'stdin', incoming), contextlib.redirect_stdout(out):
        run_mcp({}, 'probe')
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r['id'] for r in replies] == [1, 2], replies
    assert replies[0]['error']['code'] == -32602, replies


def test_astra_r08_tables_are_nodes_and_the_scanner_knows_code():
    # R08: generated tables are built as big DefinitionList nodes,
    # so a definition list the TEMPLATE adds no longer steals a
    # row's term (the old Markdown round trip matched terms by
    # traversal order and ran out); the docstring scanner knows
    # code fences and big's definition content column; the
    # CommonMark transforms leave code alone
    import contextlib, io
    from appeal.presentation import (default_template, scan_docstring,
                                     to_commonmark, merge_docs, markdown)
    from big.markdown import parse, DefinitionList
    app = Appeal(name='probe')
    @app.precommand()
    def command(x):
        return x
    app.templates = default_template.replace(
        '## Arguments\n', '## Arguments\n\nlegend\n: A legend.\n\n')
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.help()
    assert 'legend' in out.getvalue() and '<X>' in out.getvalue(), \
        out.getvalue()
    # two sub-options nest under their declaring option, in one list
    def fancy(width: float = 1.0, *, dotted=False, dashed=False):
        "Fancy.\n\n# Options\ndotted\n: Dots.\n\ndashed\n: Dashes.\n"
        return (width, dotted, dashed)
    def draw(shape, *, stroke: fancy = None):
        return (shape, stroke)
    app2 = Appeal(name='probe')
    app2.precommand()(draw)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app2.help()
    text = out.getvalue()
    assert text.index('--dotted') < text.index('--dashed'), text
    rows = merge_docs(build_plan(draw))['options']
    (row,) = rows
    ((kind, sub),) = row[2]
    assert kind == 'options' and [_lines(lines) for _, lines, _ in sub] == [['Dots.'], ['Dashes.']], rows
    # a fenced '# Options' is code, not a section
    scanned = scan_docstring(
        'Summary.\n\n```python\n# Options\nprint("hello")\n```')
    assert scanned['options'] is None and '# Options' in markdown(scanned['body'])
    # a nested definition list inside a definition is a node of its own
    scanned = scan_docstring('Summary.\n\n# Arguments\nx\n: Description.\n\n'
                             '  term\n  : Nested definition.\n')
    ((term, entry),) = scanned['arguments']
    assert term == 'x' and isinstance(entry['body'][0], DefinitionList), entry
    # a section ends at the next heading, setext included
    scanned = scan_docstring('Summary.\n\n# Options\nv\n: Doc.\n\n'
                             'Notes\n-----\nProse.\n')
    assert [(t, markdown(e['summary'])) for t, e in scanned['options']] == [('v', 'Doc.')]
    body = markdown(scanned['body'])
    assert 'Notes' in body and 'Prose.' in body
    # a wide gap after the ':' is big's indented code
    scanned = scan_docstring('Summary.\n\n# Options\nv\n:      code\n')
    assert [(t, markdown(e['body'])) for t, e in scanned['options']] == [('v', '```\n code\n```')], scanned['options']
    # inline code and fenced code pass through the CommonMark writer verbatim
    assert to_commonmark('Use `~~literal~~`.') == 'Use `~~literal~~`.'
    doc = 'Gone ~~here~~.\n\n```\n~~kept~~\nterm\n: not a list\n```\n'
    assert to_commonmark(doc) == \
        'Gone here.\n\n```\n~~kept~~\nterm\n: not a list\n```', \
        to_commonmark(doc)


def test_unknown_option_hints_misspelled_then_misplaced():
    # Larry's ruling (2026-09-08): a mistyped option suggests from the
    # scope that was tried--the head eras for an option in command
    # position (the bug: it used to suggest from the command table,
    # which has no options, so a mistyped PROGRAM option got nothing),
    # the command's own era after a command word.  Failing that, an
    # EXACT option string that lives elsewhere in the program is
    # misplaced, and the hint says where it lives.  Misspelled AND
    # misplaced gets no hint (trying too hard).
    app = Appeal(name='t')
    @app.global_command()
    def g(*, verbose=False, trace=False): pass
    @app.command()
    def build(*, verify=False, jobs: int = 1): pass
    @app.command()
    def deploy(*, verify=False, region='', trace=False): pass
    @app.command()
    def db(): pass
    @app.command('db').command()
    def add(*, force=False): pass
    def win(x, *, flag=False): return (x, flag)
    @app.command()
    def pair(a: win, b: win): pass      # one string, two windows, one owner
    app._child('ghost')                 # a bodyless node: not a command
    def err(argv):
        try:
            app.process(argv)
        except appeal.AppealUsageError as e:
            return str(e)
        assert False, f'expected AppealUsageError for {argv!r}'
    # misspelled: the scope tried
    assert err(['--verbos']) == \
        "unknown option '--verbos' (did you mean '--verbose'?)"
    assert err(['--hepl']) == "unknown option '--hepl' (did you mean '--help'?)"
    assert err(['build', '--verbos']) == \
        "unknown option '--verbos' (did you mean '--verify'?)"
    # misplaced: the exact string lives elsewhere; the error says where
    # it goes (Larry's placement wording)
    assert err(['build', '--verbose']) == \
        "option '--verbose' can't be used here; it goes before the command"
    assert err(['--jobs', 'build']) == \
        "option '--jobs' can't be used here; it goes after 'build'"
    assert err(['build', '--region']) == \
        "option '--region' can't be used here; it goes after 'deploy'"
    assert err(['--verify', 'build']) == \
        "option '--verify' can't be used here; it goes after 'build' " \
        "or 'deploy'"
    assert err(['build', '--force']) == \
        "option '--force' can't be used here; it goes after 'db add'"
    assert err(['--flag', 'build']) == \
        "option '--flag' can't be used here; it goes after 'pair'"
    assert err(['build', '--trace']) == \
        "option '--trace' can't be used here; it goes before the " \
        "command, or after 'deploy'"
    # a close in-scope match wins over an exact one elsewhere
    assert err(['build', '--version']) == \
        "unknown option '--version' (did you mean '--verify'?)"
    # misspelled and misplaced: nothing
    assert err(['build', '--regio']) == "unknown option '--regio'"
    assert err(['--zzz']) == "unknown option '--zzz'"


def test_commandless_help_takes_no_topic():
    # Larry (2026-09-08): a program with no commands (grep) has no help
    # topics, so -h/--help take no oparg--`grep -h foo` used to read foo
    # as a topic and say "unknown command 'foo'".  default_mappings
    # remaps help through the ordinary app.option machinery: a
    # zero-argument converter makes the option a nullary flag whose
    # presence yields the whole-program topic.
    import contextlib, io
    def run(app, argv):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()):
                return ('result', app.process(argv).result)
        except SystemExit as e:
            return ('exit', e.code, out.getvalue().splitlines()[0])
    app = Appeal(name='grep')
    @app.global_command()
    def grep(pattern, *files, ignore_case=False):
        return (pattern, files, ignore_case)
    page = ('exit', 0,
            'usage: grep [-h|--help] [-i|--ignore-case] <PATTERN> [<FILES>...]')
    assert run(app, ['-h']) == page
    assert run(app, ['-h', 'foo']) == page             # foo isn't a topic
    assert run(app, ['--help', 'foo']) == page
    try:
        app.process(['--help=foo'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert str(e) == "option '--help' doesn't take a value", e
    assert run(app, ['help']) == ('result', ('help', (), False))
    # a program WITH commands keeps the optional topic
    tool = Appeal(name='tool')
    @tool.command()
    def build(target):
        return target
    assert run(tool, ['-h', 'build'])[2] == 'usage: tool build [-h|--help] <TARGET>'
    assert run(tool, ['--help=build'])[2] == 'usage: tool build [-h|--help] <TARGET>'
    # app.option(annotation=, default=) on the precommand is honored
    # (it used to record only the strings): a commandful program may
    # make its help a bare flag too
    def whole(): return ''
    tool2 = Appeal(name='tool2')
    @tool2.command()
    def build2(target):
        return target
    tool2.option('help', '-h', '--help', annotation=whole)(
        tool2._metadata_precommand)
    assert run(tool2, ['-h', 'build2'])[2] == 'usage: tool2 [-h|--help] <COMMAND>'


def test_option_stacks_per_string_annotations():
    # Larry (2026-09-08): several @app.option declarations for ONE
    # parameter, each its own rule with its own converter--the value
    # is whatever the last-given option's converter produced
    app = Appeal(name='t')
    def test(*, value=False):
        return value
    app.option('value', '-i', '--int', annotation=int)(test)
    app.option('value', '-f', '--float', annotation=float)(test)
    app.option('value', '-s', '--str', annotation=str)(test)
    app.option('value', '-b', '--flag', annotation=bool)(test)
    app.command()(test)
    assert app.process(['test']).result is False
    assert app.process(['test', '-i', '3']).result == 3
    assert app.process(['test', '-f', '3.0']).result == 3.0
    assert app.process(['test', '-s', 'abc']).result == 'abc'
    assert app.process(['test', '-b']).result is True
    assert app.process(['test', '--flag']).result is True
    assert app.process(['test', '--int=4']).result == 4
    assert app.process(['test', '-i', '3', '-s', 'x']).result == 'x'
    try:
        app.process(['test', '-i', '3.0'])
        assert False, 'expected AppealUsageError'
    except appeal.AppealUsageError as e:
        assert "invalid value for 'value': '3.0'" in str(e), e
    # every rule is advertised, in declaration order
    import contextlib, io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.help('test')
    text = out.getvalue()
    assert text.index('-i|--int <VALUE>') < text.index('-f|--float <VALUE>') \
        < text.index('-s|--str <VALUE>') < text.index('-b|--flag'), text
    # one string declared twice for one parameter is a build error
    app2 = Appeal(name='t2')
    def test2(*, value=False):
        return value
    app2.option('value', '-f', '--float', annotation=float)(test2)
    app2.option('value', '-f', '--flag', annotation=bool)(test2)
    app2.command()(test2)
    try:
        app2.process(['test2'])
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "option '-f' is declared twice" in str(e), e


def test_precommand_share_defaults():
    # Larry (2026-09-08): each precommand is its own era, and the
    # precommand eras share their options with each other (share=False,
    # the default: PRECOMMAND on the era--FORWARDS into the next
    # precommand era, BACKWARDS into the previous, never across the
    # first command word).  share=True forces both directions, so the
    # last precommand's options reach the first command.  A share with
    # no neighbor on that side is harmless.
    from appeal import FORWARDS, BACKWARDS, PRECOMMAND
    def misplaced(app, argv):
        try:
            app.process(argv)
        except appeal.AppealUsageError as e:
            return str(e)
        assert False, f'expected AppealUsageError for {argv!r}'
    def resolved(app):
        return [(e.share, e.forwards, e.backwards) for e in app._head_eras()]
    # no user precommands: the metadata era has no neighbor, so --version
    # stops before the first command
    app = Appeal(name='a', version='1.0')
    @app.command()
    def go(): return 'went'
    assert app.process(['go']).result == 'went'
    assert misplaced(app, ['go', '--version']) == \
        "option '--version' can't be used here; it goes before the command"
    assert resolved(app) == [(PRECOMMAND, False, False)]
    # one user precommand: the two share (foo -q --version prints the
    # version); neither reaches the command
    import contextlib, io
    app1 = Appeal(name='b', version='2.0')
    seen = []
    @app1.precommand()
    def quiet(*, quiet=False): seen.append(('quiet', quiet))
    @app1.command()
    def go1(): seen.append('go1')
    assert resolved(app1) == [(PRECOMMAND, True, False), (PRECOMMAND, False, True)]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app1.process(['-q', '--version'])
            assert False, 'main exits'
        except SystemExit:
            pass
    assert out.getvalue().strip() == '2.0'
    assert misplaced(app1, ['go1', '--quiet']) == \
        "option '--quiet' can't be used here; it goes before the command"
    # two user precommands, either order of options--and BACKWARDS is
    # what lets a later precommand's option precede an earlier one's
    # operand (the merged era's one real use, kept: `prog --beta aval`)
    app2 = Appeal(name='c', default_mappings=None)
    seen.clear()
    @app2.precommand()
    def first(aval): seen.append(('first', aval))
    @app2.precommand()
    def second(*, beta=False): seen.append(('second', beta))
    @app2.command()
    def go2(): seen.append('go2')
    assert resolved(app2) == [(PRECOMMAND, True, False), (PRECOMMAND, False, True)]
    app2.process(['--beta', 'x', 'go2'])
    assert seen == [('first', 'x'), ('second', True), 'go2'], seen
    seen.clear()
    app2.process(['x', '--beta', 'go2'])
    assert seen == [('first', 'x'), ('second', True), 'go2'], seen
    assert misplaced(app2, ['x', 'go2', '--beta']) == \
        "option '--beta' can't be used here; it goes before the command"
    # share=True on the last precommand: its options reach the command
    app3 = Appeal(name='d', default_mappings=None)
    seen.clear()
    @app3.precommand()
    def alpha(*, alpha=False): seen.append(('alpha', alpha))
    @app3.precommand(share=True)
    def leak(*, beta=False): seen.append(('leak', beta))
    @app3.command()
    def go3(*, gamma=False): seen.append('go3')  # takes something: the
    assert resolved(app3) == [(PRECOMMAND, True, False), (True, True, True)]
    app3.process(['go3', '--beta'])                # share can land
    assert seen == [('alpha', False), ('leak', True), 'go3'], seen
    # what an era shares forwards is its whole table--its own options
    # and those shared into it--so alpha's option rides along with leak's
    seen.clear()
    app3.process(['go3', '--alpha'])
    assert seen == [('alpha', True), ('leak', False), 'go3'], seen


def test_help_reaches_subcommands_by_word_path():
    # Larry (2026-09-08): help(*topic)--`myprog help db stop` reaches a
    # subcommand's page by the words as typed on the line.  -h keeps a
    # single-word topic: its argument is never split into a path.
    import contextlib, io
    tool = Appeal(name='tool', version='1.0')
    @tool.command()
    def db(*, url=''):
        "Database things."
    db_command = tool.command('db')
    @db_command.command()
    def stop(force=False):
        "Stop the database."
    @db_command.command()
    def start():
        "Start it."
    @db_command.command()
    def re_start():
        "Restart it."
    def page(argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                tool.process(argv)
            except SystemExit:
                pass
        return out.getvalue().splitlines()
    def refused(argv):
        try:
            tool.process(argv)
        except appeal.AppealUsageError as e:
            return str(e)
        assert False, f'expected AppealUsageError for {argv!r}'
    # the shallow page lists the subcommands (git-style)...
    lines = page(['help', 'db'])
    assert lines[0] == 'usage: tool db [-h|--help] [-u|--url <URL>] [<COMMAND>]', lines
    assert any(l.startswith('stop ') for l in lines), lines
    # ...and the path reaches the subcommand's own page
    lines = page(['help', 'db', 'stop'])
    assert lines[0] == 'usage: tool db stop [-h|--help] [<FORCE>]', lines
    assert 'Stop the database.' in lines, lines
    assert page(['help', 'db', 're-start'])[0] == 'usage: tool db re-start [-h|--help]'
    # ONE spelling, the dash form (Larry, 2026-09-16): the underscore
    # one is a stranger, suggested back in its proper form
    assert refused(['help', 'db', 're_start']) == \
        "unknown command 're_start' of 'tool db' (did you mean 're-start' or 'start'?)"
    # a bad word names where it went wrong, with a suggestion from there
    assert refused(['help', 'db', 'stpo']) == \
        "unknown command 'stpo' of 'tool db' (did you mean 'stop'?)"
    assert refused(['help', 'db', 'stop', 'x']) == \
        "unknown command 'x' of 'tool db stop'"
    assert refused(['help', 'dbb']) == "unknown command 'dbb' (did you mean 'db'?)"
    # -h takes one word, never a path
    assert page(['-h', 'db'])[0] == 'usage: tool db [-h|--help] [-u|--url <URL>] [<COMMAND>]'
    assert refused(['-h', 'db stop']) == "unknown command 'db stop'"
    # the API spelling
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        tool.help('db', 'stop')
    assert out.getvalue().splitlines()[0] == 'usage: tool db stop [-h|--help] [<FORCE>]'


def test_command_era_relay_rules():
    # Larry's relay rules, confirmed 2026-09-08: a command that takes
    # nothing is one era, and it relays what was shared into it iff its
    # own share says so; a command that takes something is a command
    # era that ALWAYS relays into its own arguments-options-opargs era,
    # and that era shares onward iff the command's share says so.  So
    # @app.command(share=True) lets a parent's options reach its
    # subcommands, either way.
    seen = []
    def make(db_share, db_takes_something):
        seen.clear()
        app = Appeal(name='tool', default_mappings=None)
        @app.precommand(share=True)         # the head reaches the first command
        def head(*, verbose=False): seen.append(('head', verbose))
        if db_takes_something:
            @app.command(share=db_share)
            def db(*, url=''): seen.append(('db', url))
        else:
            @app.command(share=db_share)
            def db(): seen.append(('db',))
        @app.command('db').command()
        def stop(*, force=False): seen.append(('stop', force))
        return app
    def run(app, argv):
        app.process(argv)
        return list(seen)
    def refused(app, argv):
        try:
            app.process(argv)
        except appeal.AppealUsageError as e:
            return str(e)
        assert False, f'expected AppealUsageError for {argv!r}'
    # db's own option reaches stop's era when db shares
    assert run(make(True, True), ['db', '--url', 'X', 'stop', '--url', 'Y']) == \
        [('head', False), ('db', 'Y'), ('stop', False)]
    # ...and doesn't when it doesn't; the refusal judges by STOP's era
    assert refused(make(False, True), ['db', 'stop', '--url', 'Y']) == \
        "option '--url' can't be used here; it goes after 'db', " \
        "but before any subcommand"
    # the head's option relays through db's arguments-options-opargs
    # era to stop
    assert run(make(True, True), ['db', 'stop', '--verbose']) == \
        [('head', True), ('db', ''), ('stop', False)]
    # ...and through a bare command era that shares
    assert run(make(True, False), ['db', 'stop', '--verbose']) == \
        [('head', True), ('db',), ('stop', False)]
    # a bare command era that doesn't share stops the relay
    assert refused(make(False, False), ['db', 'stop', '--verbose']) == \
        "option '--verbose' can't be used here; it goes before the command"


def test_per_command_help_era():
    # Larry (2026-09-08): every command gets a help era right after its
    # command era--immediate, sharing FORWARDS into the command's
    # arguments-options-opargs era--so `tool build -h` prints build's
    # page and exits without running anything, `tool db stop -h` is
    # stop's page (the path is the topic: no oparg), and `tool build
    # lib -h` works with -h after the operands.  default_mappings= on
    # the command is the policy (default_command_mappings()); None
    # turns it off; the command's own strings win.
    import contextlib, io
    seen = []
    def make(**kw):
        seen.clear()
        tool = Appeal(name='tool', version='1.0', **kw)
        @tool.precommand()
        def quiet(*, quiet=False): seen.append(('quiet', quiet))
        @tool.command()
        def build(target, *, jobs: int = 1): seen.append(('build', target, jobs))
        @tool.command()
        def db(*, url=''): seen.append(('db', url))
        @tool.command('db').command()
        def stop(*, force=False): seen.append(('stop', force))
        @tool.command()
        def bare(): seen.append(('bare',))
        return tool
    def page(app, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                app.process(argv)
            except SystemExit as e:
                assert e.code in (0, None), e.code
                return out.getvalue().splitlines()[0]
        assert False, f'expected help to exit for {argv!r}'
    def refused(app, argv):
        try:
            app.process(argv)
        except appeal.AppealUsageError as e:
            return str(e)
        assert False, f'expected AppealUsageError for {argv!r}'
    tool = make()
    assert page(tool, ['build', '-h']) == \
        'usage: tool build [-h|--help] [-j|--jobs <JOBS>] <TARGET>'
    assert seen == [], seen                  # nothing ran, target missing or not
    assert page(tool, ['build', 'lib', '--help']) == \
        'usage: tool build [-h|--help] [-j|--jobs <JOBS>] <TARGET>'
    assert page(tool, ['db', 'stop', '-h']) == \
        'usage: tool db stop [-h|--help] [-f|--force]'
    assert page(tool, ['-q', 'db', '--url', 'x', 'stop', '-h']) == \
        'usage: tool db stop [-h|--help] [-f|--force]'
    assert seen == [], seen                  # quiet and db never ran
    assert page(tool, ['db', '-h']) == \
        'usage: tool db [-h|--help] [-u|--url <URL>] [<COMMAND>]'
    assert page(tool, ['bare', '-h']) == 'usage: tool bare [-h|--help]'
    assert refused(tool, ['build', '--help=x']) == \
        "option '--help': 'x' isn't a boolean, expected true/false, yes/no, on/off, or 1/0"
    # a structural problem BEFORE the help era wins: the parcel stopped
    assert refused(tool, ['bulid', '-h']) == \
        "unknown command 'bulid' (did you mean 'build'?)"
    # ...but one after it doesn't: help outranks a missing operand
    assert page(tool, ['build', '-h', '--jobs']) == \
        'usage: tool build [-h|--help] [-j|--jobs <JOBS>] <TARGET>'
    # the command's own strings win: only the free one is mapped
    tool2 = Appeal(name='t2')
    @tool2.command()
    def go(*, h=False): return h
    assert tool2.process(['go', '-h']).result is True
    assert page(tool2, ['go', '--help']) == 'usage: t2 go [--help] [-h]'
    # default_mappings=None on the command: no help era at all
    tool3 = Appeal(name='t3')
    @tool3.command(default_mappings=None)
    def silent(x): return x
    assert refused(tool3, ['silent', '-h']) == "unknown option '-h'"  # x owed
    assert refused(tool3, ['silent', 'x', '-h']) == \
        "option '-h' can't be used here; it goes before the command"
    assert 'help' not in tool3._children['silent']._plans
    # a subset, on the fetch and on a node's command()
    tool4 = Appeal(name='t4')
    def only_long(node):
        node.map_help_options('--help')
    @tool4.command(default_mappings=only_long)
    def alpha(): pass
    tool4.command('beta', default_mappings=only_long)(lambda: None)
    @tool4.command('alpha').command(default_mappings=only_long)
    def deep(): pass
    for argv in (['alpha', '--help'], ['beta', '--help'], ['alpha', 'deep', '--help']):
        assert page(tool4, argv).startswith('usage: t4 '), argv
    for argv in (['alpha', '-h'], ['beta', '-h'], ['alpha', 'deep', '-h']):
        assert refused(tool4, argv) == \
            "option '-h' can't be used here; it goes before the command", argv
    try:
        tool4.command('gamma').map_help_options('x')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "'x'" in str(e), e
    # the app-level blanket switch turns per-command help off too
    tool5 = make(default_mappings=None)       # the blanket switch
    assert refused(tool5, ['build', 'lib', '-h']) == "unknown option '-h'"


def test_one_word_too_many():
    # Larry (2026-09-08): a word after a command that took all it can is
    # an unexpected ARGUMENT wearing that command's usage line--whether
    # or not the word happens to be a command's name (it used to be
    # "unknown command 'show' (did you mean 'show'?)", and "unknown
    # command 'extra'" on a program with no commands at all).  Only
    # where subcommands are expected is a stray word an unknown command.
    import contextlib, io
    def error(app, argv):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            try:
                app.main(argv)
                assert False, 'main exits'
            except SystemExit as e:
                assert e.code == 2, e.code
        return err.getvalue().splitlines()[:3]
    g = Appeal(name='grep')
    @g.global_command()
    def grep(pattern, *, ignore_case=False): return pattern
    assert error(g, ['pat', 'extra']) == [
        "error: unexpected argument 'extra'", '',
        'usage: grep [-h|--help] [-i|--ignore-case] <PATTERN>']
    t = Appeal(name='tool')
    @t.command()
    def commit(msg, *, amend=False): return (msg, amend)
    @t.command()
    def show(p): return p
    @t.command()
    def db(): pass
    @t.command('db').command()
    def push(): pass
    assert error(t, ['commit', 'hello', 'show']) == [
        "error: unexpected argument 'show'", '',
        'usage: tool commit [-h|--help] [-a|--amend] <MSG>']
    assert error(t, ['commit', 'hello', 'extra']) == [
        "error: unexpected argument 'extra'", '',
        'usage: tool commit [-h|--help] [-a|--amend] <MSG>']
    assert error(t, ['db', 'push', 'extra']) == [
        "error: unexpected argument 'extra'", '',
        'usage: tool db push [-h|--help]']
    # where subcommands are expected, a stray word IS an unknown command
    assert error(t, ['db', 'psuh']) == [
        "error: unknown command 'psuh' of 'tool db' (did you mean 'push'?)", '',
        'usage: tool db [-h|--help] [<COMMAND>]']
    # a dash token is still an option problem, with the program usage
    assert error(t, ['commit', 'hello', '--nope'])[0] == \
        "error: unknown option '--nope'"


def test_listing_row_is_the_whole_first_paragraph():
    # Larry (2026-09-09): a command's listing row is its docstring's
    # first PARAGRAPH, wrapped in the table's right column--not its
    # first line, which cut a source-wrapped paragraph mid-sentence
    import contextlib, io
    app = Appeal(name='tron', default_mappings=None)
    @app.command()
    def archive():
        """
        Shelve sessions: they drop from the list and stop auto-resuming
        on start, but their transcripts are kept and restore brings them
        back.

        More prose, not in the listing.
        """
    @app.command()
    def build():
        "Build the image if needed."
    from appeal.presentation import summary
    assert summary(archive) == ("Shelve sessions: they drop from the list and "
                                "stop auto-resuming on start, but their "
                                "transcripts are kept and restore brings them "
                                "back.")
    assert summary(build) == 'Build the image if needed.'
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.help()
    text = out.getvalue()
    assert 'brings them back.' in text and 'More prose' not in text, text
    # the right column wraps at the margin, the term column stays put
    rows = [l for l in text.splitlines() if 'archive' in l or l.startswith('  ')]
    assert rows[0].startswith('archive  Shelve sessions'), rows
    assert all(len(l) <= 79 for l in text.splitlines()), text


def test_default_command_and_subcommand_handlers():
    # Larry's design (2026-09-09): a program given no command runs its
    # default command after the head eras--stock: print the program's
    # usage and command summary (orientation, exit 1, not an error);
    # @app.default() replaces it.  A line stopping at a command with
    # subcommands runs that command's default after its body:
    # @db_command.default() on the node (db_command = app.command('db')),
    # stock nothing--subcommands are never required, and there is no
    # program-wide knob (Larry, 2026-09-18).  Handlers are callables
    # with no arguments; never strings.
    import contextlib, io
    def cli(app, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                app.main(argv)
                code = 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()
    ran = []
    def make(**kw):
        ran.clear()
        app = Appeal(name='tool', **kw)
        @app.global_command()
        def tool(*, verbose=False): ran.append(('tool', verbose))
        @app.command()
        def db(): ran.append('db')
        @app.command('db').command()
        def stop(): ran.append('stop')
        @app.command()
        def status(): ran.append('status'); return 0
        return app
    # the stock default command: the polite refusal, exit 2, after the
    # head has run (Larry, 2026-09-22: the command is required)
    code, out, err = cli(make(), [])
    assert code == 2 and out == '', out
    assert err.startswith('error: no command specified\n\nusage: tool ') and \
        err.rstrip().endswith("(run 'tool help' for a list of commands)"), err
    assert ran == [('tool', False)]
    # @app.default(): a real command, run after the head
    app = make()
    app.default()(lambda: ran.append('menu'))
    assert cli(app, ['-v'])[0] == 0 and ran == [('tool', True), 'menu'], ran
    # subcommands are optional by default: db alone just runs db (the
    # stock default for a command is run_nothing)
    app = make()
    assert cli(app, ['db'])[0] == 0 and ran == [('tool', False), 'db'], ran
    assert app.command('db')._default is appeal.run_nothing
    assert cli(app, ['db', 'stop'])[0] == 0 and ran[-1] == 'stop'
    # a node's default requires subcommands if it wants to: raise
    app = make()
    @app.command('db').default()
    def need_one(db):
        raise UsageError('no subcommand specified')
    code, out, err = cli(app, ['db'])
    assert code == 2, err
    assert err == ('error: no subcommand specified\n\n'
                   'usage: tool db [-h|--help] [<COMMAND>]\n'
                   "(run 'tool help db' for a list of commands)\n"), err
    assert ran == [('tool', False), 'db'], ran
    # ...and a command with no subcommands never consults a default
    assert cli(app, ['status'])[0] == 0
    # per command: the node's own default, decorated before OR after the
    # command itself is bodied
    app = Appeal(name='t2')
    db_command = app.command('db')
    @db_command.default()
    def db_menu(*words): ran.append(('db-menu',) + words)
    @db_command.command()
    def start(): ran.append('start')
    @app.command()
    def db(): ran.append('db')
    ran.clear()
    assert cli(app, ['db'])[0] == 0 and ran == ['db', ('db-menu', 'db')], ran
    ran.clear()
    assert cli(app, ['db', 'start'])[0] == 0 and ran == ['db', 'start'], ran
    # the words that reach the node, splatted (Larry, 2026-09-18): one
    # handler serves every depth, and hands them to help; a handler
    # whose positionals don't fit its node is refused, at decoration
    # for a function, at build for a method
    app8 = Appeal(name='t8', stylesheet=False)
    @app8.command('db')
    def db8(): ran.append('db8')
    @app8.command('db').command('splunk')
    def splunk(): ran.append('splunk')
    @app8.command('db').command('splunk').command()
    def deep(): pass
    def show(*words):
        ran.append(words)
        app8.help(*words)
    app8.default()(show)
    app8.command('db').default()(show)
    app8.command('db').command('splunk').default()(show)
    ran.clear()
    code, out, err = cli(app8, [])
    assert ran == [()] and out.startswith('usage: t8 '), (ran, out)
    ran.clear()
    code, out, err = cli(app8, ['db', 'splunk'])
    assert ran == ['db8', 'splunk', ('db', 'splunk')], ran
    assert out.startswith('usage: t8 db splunk '), out
    @app8.command('db').default()
    def named(db): ran.append(db)
    ran.clear()
    cli(app8, ['db'])
    assert ran == ['db8', 'db'], ran
    for handler in (lambda: None, lambda a, b: None):
        try:
            app8.command('db').default()(handler)
            assert False
        except AppealConfigurationError as e:
            assert "here it is called with 'db' (the command words that reach it)" in str(e), e
    try:
        app8.default()(lambda a: None)
        assert False
    except AppealConfigurationError as e:
        assert "takes 1; here it is called with no arguments" in str(e), e
    try:
        app8.default()(lambda *, k: None)
        assert False
    except AppealConfigurationError as e:
        assert "requires 'k', which nothing supplies" in str(e), e
    def loose(*words, **extra): ran.append(words)
    app8.command('db').default()(loose)
    ran.clear()
    cli(app8, ['db'])
    assert ran == ['db8', ('db',)], ran
    # a defaulted positional counts as accepted, not required: it can
    # take the word, and it can serve the root too
    def lenient(db='db'): ran.append(db)
    app8.command('db').default()(lenient)
    app8.default()(lenient)
    ran.clear()
    cli(app8, ['db'])
    cli(app8, [])
    assert ran == ['db8', 'db', 'db'], ran
    # a node with subcommands or a default and no body is refused when
    # the program runs (Appeal never synthesizes the parent)
    app = Appeal(name='t3')
    cache = app.command('cache')
    @cache.command()
    def clear(): pass
    try:
        app.process(['cache'])
        assert False
    except AppealConfigurationError as e:
        assert "'t3 cache' has subcommands or a default but no body" in str(e), e
    # *args/**kwargs are fine (nothing is required); a default that
    # needs an argument is refused when its plan builds
    app4 = Appeal(name='t4')
    @app4.command()
    def go4(): pass
    app4.default()(lambda *a, **k: None)
    assert app4.process([]).result is None
    app5 = Appeal(name='t5')
    @app5.command()
    def go5(): pass
    try:
        @app5.default()
        def needy(x): pass
        assert False
    except AppealConfigurationError as e:
        assert "default 'needy' takes 1; here it is called with no arguments" in str(e), e
    # ...at decoration (Larry, 2026-09-18), strings too
    try:
        app5.default()('status')
        assert False
    except AppealConfigurationError as e:
        assert 'must be a callable' in str(e), e
    # a method default that needs an argument is refused when its plan
    # builds, which is where its owner is known
    app7 = Appeal(name='t7')
    @app7.precommand()
    class Seven:
        def __init__(self): pass
        @app7.command()
        def go7(self): pass
        @app7.default()
        def needy7(self, x): pass
    try:
        app7.process([])
        assert False
    except AppealConfigurationError as e:
        assert "default 'needy7' takes 1; here it is called with no arguments" in str(e), e
    # the stock nothing is a function whose body is `pass`
    assert appeal.run_nothing() is None
    # a handler's error that already wears usage keeps it
    app6 = Appeal(name='t6')
    @app6.command()
    def go6(): pass
    app6.default()(lambda: (_ for _ in ()).throw(
        appeal.AppealUsageError('custom', usage=lambda file: 'MINE')))
    code, out, err = cli(app6, [])
    assert code == 2 and err == 'error: custom\n\nMINE\n', err




def test_verbatim():
    # Larry's design (2026-09-09): appeal.verbatim takes the next token
    # whatever it looks like.  Once a verbatim *args has taken its
    # first token nothing later is an option and `--` is taken too;
    # before that, `--` is the usual marker.  A single verbatim slot
    # takes one token and the scan resumes.  The help era runs first,
    # so `run -h` is help and `run -- -h` passes -h along.
    import contextlib, io
    from appeal import verbatim
    assert verbatim('--x') == '--x'
    app = Appeal(name='tron')
    @app.command()
    def run(*args: verbatim): return list(args)
    def files(file, *files: verbatim): return [file, *files]
    @app.command()
    def cp(files: files, destination, *, verbose=False):
        return (files, destination, verbose)
    @app.command()
    def add(count: verbatim, *, quiet=False): return (count, quiet)
    @app.command()
    def ex(*, cmd: verbatim = ''): return cmd
    def got(argv):
        return app.process(argv).result
    # the whole line, options and `--` included, once begun
    assert got(['run', 'a', '-h', '--', '-x', '--verbose']) == \
        ['a', '-h', '--', '-x', '--verbose']
    assert got(['run', '-x', 'a']) == ['-x', 'a']    # a dash token begins it
    assert got(['run', '--', '-h']) == ['-h']         # `--` first: the marker
    assert got(['run', '--', '--']) == ['--']         # ...once
    assert got(['run']) == [] and got(['run', '--']) == []
    # inside a converter, with a trailing operand reserved from the end
    assert got(['cp', 'a', '-b', 'c', 'dest']) == (['a', '-b', 'c'], 'dest', False)
    assert got(['cp', '--verbose', 'a', '--', 'c', 'dest']) == (['a', 'c'], 'dest', True)
    assert got(['cp', 'a', '--', '--', 'dest']) == (['a', '--'], 'dest', False)
    # a single verbatim slot: one token, then options again
    assert got(['add', '-5']) == ('-5', False)
    assert got(['add', '-5', '--quiet']) == ('-5', True)
    assert got(['add', '--', '-5']) == ('-5', False)
    try:
        got(['add'])
        assert False
    except UsageError as e:
        assert str(e) == "missing argument 'count'", e
    # a verbatim oparg takes `--` (an ordinary oparg declines it)
    assert got(['ex', '--cmd', '-x']) == '-x'
    assert got(['ex', '--cmd', '--']) == '--'
    # help still comes first
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app.main(['run', '-h'])
        except SystemExit as e:
            assert e.code == 0
    assert out.getvalue().startswith('usage: tron run [-h|--help] [<ARGS>...]'), out.getvalue()
    # completion stands down at a verbatim position; elsewhere it speaks
    assert app.complete(['run'], '-') == []
    assert app.complete(['run', 'a'], '-') == []
    assert app.complete(['add'], '-') == []
    assert app.complete(['add', 'x'], '-') == ['--help', '--quiet', '-h', '-q']
    assert app.complete(['cp', 'a', 'b'], '-') == []
    assert app.complete(['cp'], '-') == ['--help', '--verbose', '-h', '-v']
    # the positions, through nesting: files' run begins after one operand
    assert app.command('run').plan.verbatim_sites() == (set(), 0)
    assert app.command('cp').plan.verbatim_sites() == (set(), 1)
    assert app.command('add').plan.verbatim_sites() == ({0}, None)
    assert app.command('ex').plan.verbatim_sites() == (set(), None)
    # a plain *args, and a nested absorber, end the walk with no run
    def pair(a, b): return (a, b)
    def rest(x, *more): return (x, more)
    @app.command()
    def plain(p: pair, *more): pass
    @app.command()
    def nested(r: rest, q: verbatim = ''): pass
    @app.command()
    def single_in(p: pair, n: verbatim, *more): pass
    assert app.command('plain').plan.verbatim_sites() == (set(), None)
    assert app.command('nested').plan.verbatim_sites() == (set(), None)
    assert app.command('single-in').plan.verbatim_sites() == ({2}, None)
    # a program with a global verbatim *args: the head era's own
    # completion table carries the positions too
    solo = Appeal(name='solo')
    @solo.global_command()
    def solo_main(first, *args: verbatim): return (first, list(args))
    assert solo.process(['a', '-b', '--', 'c']).result == ('a', ['-b', '--', 'c'])
    assert solo.complete(['a'], '-') == []
    assert solo.complete([], '-') == ['--help', '-h']
    # ...and in a program WITH commands: the global command's line, and
    # a parent command's, stand down at their verbatim positions too
    both = Appeal(name='both')
    @both.global_command()
    def both_main(*args: verbatim): pass
    @both.command()
    def sub(): pass
    assert both.complete(['x'], '-') == []
    tree = Appeal(name='tree')
    db_command = tree.command('db')
    @tree.command()
    def db(label: verbatim): pass
    @db_command.command()
    def wipe(): pass
    assert tree.complete(['db'], '-') == []
    assert tree.complete(['db', '-x'], 'w') == ['wipe']


def test_exclusive_options_feed_one_parameter():
    # Larry's answer to mutually exclusive groups (2026-09-09): two
    # option strings feeding one parameter ARE the exclusivity--one
    # parameter holds one value, the last given wins, and each
    # alternative brings its own grammar.  Usage shows them as a
    # choice.  Classes are groups like the equivalent functions (the
    # bug fixed the same day): the leaves of the annotation tree are
    # a stated list--str, int, float, bool, complex--never introspected;
    # everything else is, argument or option alike.
    from big.stylesheet import strip_styles
    def json_format(*, indent: int = 0): return ('json', indent)
    def yaml_format(): return ('yaml',)
    class Json:
        def __init__(self, *, indent: int = 0): self.indent = indent
    class Yaml:
        pass
    app = Appeal(name='t')
    @app.command()
    @app.option('format', '--json', annotation=json_format)
    @app.option('format', '--yaml', annotation=yaml_format)
    def export(*, format=None, verbose=False): return format
    @app.command()
    @app.option('format', '--json', annotation=Json)
    @app.option('format', '--yaml', annotation=Yaml)
    def export2(*, format=None): return format
    @app.command()
    def export3(*, format: Json = None): return format
    @app.command()
    def watch(*, c: complex = None): return c
    got = lambda argv: app.process(argv).result
    assert got(['export']) is None
    assert got(['export', '--json']) == ('json', 0)
    assert got(['export', '--json', '--indent', '2']) == ('json', 2)
    assert got(['export', '--yaml']) == ('yaml',)
    assert got(['export', '--json', '--yaml']) == ('yaml',)      # last wins
    assert got(['export', '--yaml', '--json', '-i', '3']) == ('json', 3)
    try:
        got(['export', '--yaml', '--indent', '2'])
        assert False
    except UsageError as e:
        assert 'unknown option' in str(e) or "can't be used" in str(e), e
    assert strip_styles(app.command('export').plan.usage()) == \
        't export [--yaml | --json [-i|--indent <INDENT>]] [-v|--verbose]'
    # the class spellings
    assert got(['export2', '--json', '--indent', '2']).indent == 2
    assert isinstance(got(['export2', '--yaml']), Yaml)
    assert got(['export3', '--format']).indent == 0
    assert got(['export3', '--format', '-i', '4']).indent == 4
    assert strip_styles(app.command('export3').plan.usage()) == \
        't export3 [-f|--format [-i|--indent <INDENT>]]'
    # complex is a leaf: one token, converted--as an option AND an argument
    assert got(['watch', '-c', '-3j']) == -3j
    assert strip_styles(app.command('watch').plan.usage()) == 't watch [-c <C>]'
    @app.command()
    def watch2(c: complex): return c
    assert got(['watch2', '3j']) == 3j
    # a class that isn't a leaf is introspected wherever it appears
    class Pair:
        def __init__(self, a: int, b: int): self.pair = (a, b)
    @app.command()
    def pairs(p: Pair, *, q: Pair = None): return (p.pair, q and q.pair)
    assert got(['pairs', '1', '2', '-q', '3', '4']) == ((1, 2), (3, 4))


def test_path_classes_are_leaves():
    # Larry, 2026-09-09: pathlib's six classes--exactly those, never a
    # subclass--take one string: their (*args, **kwargs) joins
    # segments, it isn't a grammar.  Argument and option alike.  And
    # pathlib is never imported for this: the check peeks at
    # sys.modules, where a Path annotation guarantees it already is.
    import pathlib, subprocess, sys
    from big.stylesheet import strip_styles
    app = Appeal(name='t')
    @app.command()
    def f(path: pathlib.Path, pure: pathlib.PurePath, *,
          out: pathlib.PosixPath = None, win: pathlib.PureWindowsPath = None):
        return (path, pure, out, win)
    assert strip_styles(app.command('f').plan.usage()) == \
        't f [-o|--out <OUT>] [-w|--win <WIN>] <PATH> <PURE>'
    got = app.process(['f', 'a', 'b', '--out', 'x', '--win', 'm']).result
    assert got == (pathlib.Path('a'), pathlib.PurePath('b'),
                   pathlib.PosixPath('x'), pathlib.PureWindowsPath('m'))
    # a user subclass is introspected like any class: its keyword-only
    # parameter is an option, as the user meant it
    class Tagged(type(pathlib.Path())):
        def __init__(self, *parts, tag: str = ''):
            super().__init__(*parts)
            self.tag = tag
    @app.command()
    def g(p: Tagged): return (str(p), p.tag)
    assert strip_styles(app.command('g').plan.usage()) == \
        't g [-t|--tag <TAG>] [<P>...]'
    assert app.process(['g', 'a', '--tag', 'x']).result == ('a', 'x')
    try:
        app.process(['f', 'a', 'b', 'c'])
        assert False
    except UsageError as e:
        assert str(e) == "unexpected argument 'c'", e
    code = ("import sys; sys.path.insert(0, %r)\n"
            "import appeal\n"
            "app = appeal.Appeal(name='t')\n"
            "@app.command()\n"
            "def f(x: int): return x\n"
            "assert app.process(['f', '3']).result == 3\n"
            "sys.stdout.write(repr('pathlib' in sys.modules))\n"
            % os.path.dirname(os.path.dirname(os.path.abspath(appeal.__file__))))
    proc = subprocess.run([sys.executable, '-c', code], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == 'False', proc.stdout


def test_required_options():
    # Larry, 2026-09-10 (parity review item 4), reversing v1's "options
    # are always optional": a keyword-only parameter with no default is
    # a REQUIRED option.  The check is structural--pass 1, at the era's
    # end, before anything runs, like a missing argument--and -h still
    # wins.  Usage shows it unbracketed; the schema lists it as
    # required; the readers refuse a mapping without it.
    import contextlib, io
    from big.stylesheet import strip_styles
    from appeal import read_mapping
    from appeal.schema import mcp_input_schema, describe
    ran = []
    app = Appeal(name='t')
    @app.global_command()
    def main(*, verbose=False): ran.append(('main', verbose))
    @app.command()
    def deploy(target, *, region, dry_run=False):
        ran.append('deploy'); return (target, region, dry_run)
    def pair(a, *, unit): return (a, unit)
    @app.command()
    def measure(p: pair, *, scale: int = 1): return (p, scale)
    @app.command()
    @app.option('token', '-T', '--token')
    def login(*, token): return token
    def json_format(*, indent: int = 0): return ('json', indent)
    def yaml_format(): return ('yaml',)
    @app.command()
    @app.option('format', '--json', annotation=json_format)
    @app.option('format', '--yaml', annotation=yaml_format)
    def export(*, format): return format
    got = lambda argv: app.process(argv).result
    def refused(argv):
        ran.clear()
        try:
            app.process(argv)
            assert False, argv
        except UsageError as e:
            return str(e)
    # usage: unbracketed, alternatives too
    assert strip_styles(app.command('deploy').plan.usage()) == \
        't deploy -r|--region <REGION> [-d|--dry-run] <TARGET>'
    assert strip_styles(app.command('measure').plan.usage()) == \
        't measure [-s|--scale <SCALE>] -u|--unit <UNIT> <P>'
    assert strip_styles(app.command('login').plan.usage()) == 't login -T|--token <TOKEN>'
    assert strip_styles(app.command('export').plan.usage()) == \
        't export --yaml | --json [-i|--indent <INDENT>]'
    # given, in any order relative to the operands
    assert got(['deploy', 'prod', '--region', 'eu']) == ('prod', 'eu', False)
    assert got(['deploy', '--region', 'eu', 'prod', '-d']) == ('prod', 'eu', True)
    assert got(['measure', '3', '--unit', 'cm']) == (('3', 'cm'), 1)
    assert got(['login', '-T', 'x']) == 'x'
    assert got(['export', '--yaml']) == ('yaml',)
    # missing: refused before the global command runs (structural)
    assert refused(['deploy', 'prod']) == "missing option '--region'"
    assert ran == [], ran
    assert refused(['-v', 'deploy', 'prod']) == "missing option '--region'"
    assert ran == [], ran
    assert refused(['measure', '3']) == "missing option '--unit'"
    assert refused(['login']) == "missing option '--token'"
    assert refused(['export']) == "missing option '--yaml' or '--json'"
    # ...wearing the command's usage
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            app.main(['deploy', 'prod'])
        except SystemExit as e:
            assert e.code == 2
    assert err.getvalue().startswith(
        "error: missing option '--region'\n\nusage: t deploy [-h|--help] -r|--region"), err.getvalue()
    # -h still wins
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app.main(['deploy', 'prod', '-h'])
        except SystemExit as e:
            assert e.code == 0
    assert out.getvalue().startswith('usage: t deploy [-h|--help] -r|--region'), out.getvalue()
    # a group never entered owes nothing
    def opt_group(width: float = 1.0, *, tail): return (width, tail)
    @app.command()
    def maybe(x='X', *, g: opt_group = None): return (x, g)
    assert got(['maybe', 'a']) == ('a', None)
    assert refused(['maybe', 'a', '-g', '2']) == "missing option '--tail'"
    # a precommand's config supplies it
    cfg = Appeal(name='c')
    settings = {}
    cfg.config = settings
    @cfg.precommand()
    def head(*, token): ran.append(('head', token))
    @cfg.command()
    def go(): ran.append('go')
    ran.clear()
    try:
        cfg.process(['go']); assert False
    except UsageError as e:
        assert str(e) == "missing option '--token'", e
    settings['token'] = 'from-file'
    ran.clear()
    cfg.process(['go'])
    assert ran == [('head', 'from-file'), 'go'], ran
    ran.clear()
    cfg.process(['--token', 'typed', 'go'])
    assert ran == [('head', 'typed'), 'go'], ran
    # schema: required, no default
    d = describe(app.command('deploy').plan)
    (region,) = [o for o in d['options'] if o['name'] == 'region']
    assert region['required'] is True and 'default' not in region
    assert mcp_input_schema(app.command('deploy').plan)['required'] == ['target', 'region']
    # the readers: a mapping without it is refused, by path
    assert read_mapping(deploy, {'target': 'p', 'region': 'eu'}) == ('p', 'eu', False)
    try:
        read_mapping(deploy, {'target': 'p'})
        assert False
    except AppealDataError as e:
        assert "missing option 'region'" in str(e), e
    try:
        read_mapping(measure, {'p': ['3']})
        assert False
    except AppealDataError as e:
        assert "missing option 'unit'" in str(e), e


def test_config_tree():
    # Larry, 2026-09-10 (parity review item 12): ONE mapping for the
    # whole program, Appeal(config=), whose shape mirrors the command
    # tree.  At each level a scalar feeds an option by parameter name;
    # a mapping under a command word is that command's section, all
    # the way down.  Positional parameters are also accepted by name.
    # A command word wins a collision;
    # @app.option(config=) gives the option another key.  One strict
    # knob for the tree.  Precedence unchanged: defaults < config <
    # line, atomic per option.
    seen = []
    cfg = {'verbose': True, 'jobs': 4,
           'deploy': {'region': 'eu', 'db': {'port': 5433}}}
    app = Appeal(name='t', config=cfg)
    @app.global_command()
    def main(*, verbose=False, jobs: int = 1): seen.append(('main', verbose, jobs))
    @app.command()
    def deploy(target, *, region='us'): seen.append(('deploy', target, region))
    @app.command('deploy').command()
    def db(*, port: int = 5432): seen.append(('db', port))
    @app.command()
    def status(): seen.append('status')
    def run(argv):
        seen.clear()
        app.process(argv)
        return list(seen)
    assert run(['deploy', 'prod']) == [('main', True, 4), ('deploy', 'prod', 'eu')]
    assert run(['deploy', 'prod', 'db']) == \
        [('main', True, 4), ('deploy', 'prod', 'eu'), ('db', 5433)]
    assert run(['--jobs', '2', 'deploy', '--region', 'ap', 'prod', 'db', '--port', '1']) == \
        [('main', True, 2), ('deploy', 'prod', 'ap'), ('db', 1)]
    assert run(['status']) == [('main', True, 4), 'status']
    # the same object: fill it later
    cfg['deploy']['region'] = 'apac'
    assert run(['deploy', 'prod'])[1] == ('deploy', 'prod', 'apac')
    # refusals, each saying what the key is
    def refused(mapping, argv=('deploy', 'prod', 'db')):
        app.config = mapping
        try:
            app.process(list(argv))
            assert False, mapping
        except AppealDataError as e:
            assert not isinstance(e, UsageError)
            return str(e)
    assert refused({'nope': 1}) == "config: 'nope' isn't an option here"
    assert refused({'deploy': 5}) == \
        "config: 'deploy' is a command; its section must be a mapping, not 5"
    assert refused({'target': 'x'}) == \
        "config: 'target' is a positional argument of 'deploy'; put it in the 'deploy' section"
    assert refused({'region': 'eu'}) == \
        "config: 'region' is an option of 'deploy'; put it in the 'deploy' section"
    assert refused({'deploy': {'port': 1}}) == \
        "config: 'port' is an option of 'db'; put it in the 'db' section"
    app.config = {'deploy': {'target': 'x'}}
    assert run(['deploy']) == [('main', False, 1), ('deploy', 'x', 'us')]
    assert run(['deploy', 'prod']) == [('main', False, 1), ('deploy', 'prod', 'us')]
    assert refused({'deploy': {'db': 'x'}}) == \
        "config: 'db' is a command; its section must be a mapping, not 'x'"
    # a section for a command the line never names is never vetted
    app.config = {'deploy': {'nope': 1}}
    assert run(['status']) == [('main', False, 1), 'status']
    # lenient: one knob for the tree
    app.config = {'lru': [1], 'jobs': 3, 'deploy': {'junk': 1, 'region': 'x'}}
    app.strict = False
    assert run(['deploy', 'prod']) == [('main', False, 3), ('deploy', 'prod', 'x')]
    app.strict = True
    # a command word wins a collision with an option; @app.option(config=)
    # gives the option its own key
    tree = Appeal(name='c', config={'status': {'color': True}, 'status_flag': True,
                                    'extra_key': 'E'})
    @tree.global_command()
    @tree.option('status', '--status', config='status_flag')
    @tree.option('extra', '--extra', config='extra_key')      # into **kwargs
    def top(*, status=False, **kwargs): seen.append(('top', status, kwargs))
    @tree.command()
    def status2(*, color=False): seen.append(('status', color))
    tree.command('status')(status2)
    seen.clear()
    tree.process(['status'])
    assert seen == [('top', True, {'extra': 'E'}), ('status', True)], seen
    # a program with no head at all (no global command, no automatic
    # help): a root scalar has no owner
    bare = Appeal(name='b', config={'x': 1}, default_mappings=None)
    @bare.command()
    def only(): pass
    try:
        bare.process(['only'])
        assert False
    except AppealDataError as e:
        assert str(e) == "config: 'x' isn't an option here", e
    bare.strict = False
    bare.process(['only'])
    # a required option satisfied from its command's section
    req = Appeal(name='r', config={'push': {'remote': 'origin'}})
    @req.command()
    def push(*, remote): seen.append(('push', remote))
    seen.clear()
    req.process(['push'])
    assert seen == [('push', 'origin')], seen
    req.config = {}
    try:
        req.process(['push'])
        assert False
    except UsageError as e:
        assert str(e) == "missing option '--remote'", e


def test_literal_and_choice_completion():
    # Larry, 2026-09-10 (parity review item 16): Literal['red', 'blue']
    # means validate('red', 'blue')--recognized through the sys.modules
    # probe, never an import of typing--and validate offers its closed
    # set to tab completion.  Everywhere an annotation goes: argument,
    # option, @app.option's annotation=, *args, inside a converter.
    import typing
    app = Appeal(name='t')
    @app.command()
    def paint(color: typing.Literal['red', 'blue'], *,
              level: typing.Literal[1, 2, 3] = 1): return (color, level)
    @app.command()
    @app.option('mode', '-m', '--mode', annotation=typing.Literal['fast', 'slow'])
    def run(*, mode='fast'): return mode
    @app.command()
    def many(*shades: typing.Literal['light', 'dark']): return shades
    got = lambda argv: app.process(argv).result
    assert got(['paint', 'red']) == ('red', 1)
    assert got(['paint', 'blue', '--level', '3']) == ('blue', 3)
    assert got(['run', '-m', 'slow']) == 'slow'
    assert got(['many', 'light', 'dark', 'light']) == ('light', 'dark', 'light')
    for argv, message in ((['paint', 'green'], "invalid value for 'color': 'green' (must be one of 'red', 'blue')"),
                          (['paint', 'red', '--level', '4'], "invalid value for 'level': '4' (must be one of 1, 2, 3)"),
                          (['paint', 'red', '--level', 'x'], "invalid value for 'level': 'x'")):
        try:
            got(argv)
            assert False, argv
        except UsageError as e:
            assert str(e).startswith(message), (argv, str(e))
    # completion: the choices, filtered by the prefix
    assert app.complete(['paint'], '') == ['blue', 'red']
    assert app.complete(['paint'], 'r') == ['red']
    assert app.complete(['paint', 'red', '--level'], '') == ['1', '2', '3']
    assert app.complete(['run', '-m'], 's') == ['slow']
    assert app.complete(['many', 'light'], 'd') == ['dark']
    assert appeal.validate('a', 'b').completions('') == ('a', 'b')
    # mixed types are validate's refusal, by name
    try:
        @app.command()
        def mixed(x: typing.Literal['a', 1]): pass
        app.command('mixed').plan
        assert False
    except AppealConfigurationError as e:
        assert 'non-homogeneous' in str(e), e


def test_async_commands_are_refused():
    # Larry, 2026-09-10 (parity review item 26): an `async def` command
    # or converter is refused when its plan builds--never run for them.
    # Called, it returned an unawaited coroutine and did nothing.
    import asyncio
    app = Appeal(name='t')
    async def fetch_async(url): return ('fetched', url)
    @app.command()
    def fetch(url): return asyncio.run(fetch_async(url))     # the wrapper
    assert app.process(['fetch', 'u']).result == ('fetched', 'u')
    app.command()(fetch_async)
    try:
        app.process(['fetch-async', 'u'])
        assert False
    except AppealConfigurationError as e:
        assert str(e) == ("'fetch_async' is a coroutine function; wrap it "
                          "in a plain function that calls asyncio.run()"), e
    # a converter, and an async generator, and a method
    app2 = Appeal(name='t2')
    async def slow(text): return text
    @app2.command()
    def use(x: slow): pass
    try:
        app2.process(['use', 'a'])
        assert False
    except AppealConfigurationError as e:
        assert "'slow' is a coroutine function" in str(e), e
    app3 = Appeal(name='t3')
    @app3.command()
    async def stream():
        yield 1
    try:
        app3.process(['stream'])
        assert False
    except AppealConfigurationError as e:
        assert "'stream' is a coroutine function" in str(e), e
    app4 = Appeal(name='t4')
    @app4.global_command()
    class App:
        def __init__(self): pass
        @app4.command()
        async def go(self): pass
    try:
        app4.process(['go'])
        assert False
    except AppealConfigurationError as e:
        assert "'go' is a coroutine function" in str(e), e


def test_restriction_hidden_and_deprecated():
    # Larry, 2026-09-10 (parity review item 19): restriction=None |
    # 'hidden' | 'deprecated' on command() and option().  Hidden: still
    # works, shown nowhere.  Deprecated: shown with a note, warns on use.
    import contextlib, io
    from big.stylesheet import strip_styles
    ran = []
    app = Appeal(name='t')
    @app.global_command()
    @app.option('debug', '--debug-dump', restriction='hidden')
    @app.option('verbose', '-v', '--verbose')
    @app.option('verbose', '--loud', restriction='deprecated')
    def main(*, verbose=False, debug=False): ran.append(('main', verbose, debug))
    @app.command()
    @app.option('secret', '-S', '--secret', restriction='hidden')
    @app.option('old_flag', '--old-flag', restriction='deprecated')
    def sync(*, secret='', old_flag=False):
        """Sync things.

        # Options
        secret
        : Not for you.

        old_flag
        : The old way.
        """
        ran.append(('sync', secret, old_flag))
    @app.command('sync-all', restriction='deprecated')
    def sync_all():
        "Sync everything (old spelling)."
        ran.append('sync-all')
    @app.command(restriction='hidden')
    def dump_plan():
        "Developer switch."
        ran.append('dump-plan')
    def run(argv):
        ran.clear()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            app.process(argv)
        return list(ran), err.getvalue()
    # everything still works; deprecated use warns, once per spelling
    assert run(['--debug-dump', 'dump-plan']) == ([('main', False, True), 'dump-plan'], '')
    assert run(['sync', '-S', 'x']) == ([('main', False, False), ('sync', 'x', False)], '')
    assert run(['--loud', 'sync-all']) == \
        ([('main', True, False), 'sync-all'],
         "warning: option '--loud' is deprecated\nwarning: command 'sync-all' is deprecated\n")
    assert run(['sync', '--old-flag', '--old-flag']) == \
        ([('main', False, False), ('sync', '', True)], "warning: option '--old-flag' is deprecated\n")
    assert run(['-v', 'sync']) == ([('main', True, False), ('sync', '', False)], '')
    # usage: hidden absent, deprecated present
    assert strip_styles(app.global_plan.usage()) == 't [--loud | -v|--verbose]'
    assert strip_styles(app.command('sync').plan.usage()) == 't sync [--old-flag]'
    # the listing and the help page
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.help()
    page = out.getvalue()
    assert 'dump-plan' not in page and '--debug-dump' not in page
    assert 'sync-all  Sync everything (old spelling).  (deprecated)' in page, page
    assert 'dump-plan' in app.commands       # commands is everything, hidden included
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.help('sync')
    page = out.getvalue()
    assert '--secret' not in page and 'Not for you' not in page
    assert '--old-flag (deprecated)' in page, page
    # completion never offers a hidden entry; the schema omits it
    assert app.complete([], '') == ['help', 'sync', 'sync-all']
    assert app.complete([], '-') == ['--help', '--loud', '--verbose', '-h', '-v']
    assert app.complete(['sync'], '-') == ['--help', '--old-flag', '-h']
    described = app.schema('appeal', '1.0')
    assert sorted(described['commands']) == ['help', 'sync', 'sync-all']
    names = {o['name']: o for o in described['commands']['sync']['options']}
    assert 'secret' not in names and names['old_flag']['deprecated'] is True
    assert 'deprecated' not in names['help'] if 'help' in names else True
    # did-you-mean never names a hidden command
    try:
        app.process(['dump-plam'])
        assert False
    except UsageError as e:
        assert 'did you mean' not in str(e), e
    # inside a converter group, used positionally AND as a group option:
    # a converter's @app.option declarations apply wherever it's used
    # (the README's promise; group options were built undecorated until
    # 2026-09-10, by accident), restrictions included
    @app.option('quiet', '--quiet', restriction='hidden')
    @app.option('legacy', '--legacy', restriction='deprecated')
    def tune(level: int = 0, *, quiet=False, legacy=False):
        """
        Tune it.

        # Options
        """
        return (level, quiet, legacy)
    @app.command()
    def play(t: tune, *, alt: tune = None): return (t, alt)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert app.process(['play', '3', '--quiet', '--legacy']).result == \
            ((3, True, True), None)
        assert app.process(['play', '3', '--alt', '4', '--quiet', '--legacy']).result == \
            ((3, False, False), (4, True, True))
    # the deprecated inner option warned, once per line, to stderr
    assert err.getvalue() == "warning: option '--legacy' is deprecated\n" * 2, err.getvalue()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.help('play')
    page = out.getvalue()
    assert '--quiet' not in page and page.count('--legacy (deprecated)') == 2, page
    assert strip_styles(app.command('play').plan.usage()) == \
        't play [-a|--alt [--legacy] [<ALT>]] [--legacy] [<T>]'
    # hidden subcommands stay out of completion too
    tree = Appeal(name='s')
    db_command = tree.command('db')
    @tree.command()
    def db(): pass
    @db_command.command()
    def start(): pass
    @db_command.command(restriction='hidden')
    def nuke(): pass
    assert tree.complete(['db'], '') == ['start']
    assert tree.process(['db', 'nuke']).result is None
    # vetted
    for bad in (app.command, app.option):
        try:
            bad('x', restriction='secret')
            assert False
        except AppealConfigurationError as e:
            assert "restriction= is None, 'hidden' or 'deprecated'" in str(e), e


def test_nested_documentation_across_option_edges():
    # Larry, 2026-09-10: the edge decides.  A converter reached through
    # an ARGUMENT merges its rows into the parent's tables; one reached
    # through an OPTION nests: the option's row is the converter's
    # whole docstring, then its own Arguments and Options blocks--only
    # the ones its docstring asked for (a heading, empty or not); a
    # converter that asked for nothing clips its subtree.  Headings of
    # any level open a section; an empty section is legal.
    import contextlib, io
    from big.stylesheet import strip_styles
    from appeal.presentation import merge_docs
    app = Appeal(name='tool', stylesheet=False)
    def color(hue, *, saturation=1, value=1):
        """
        Defines a color.

        More about colors.

        # Arguments
        hue
        : The hue, in degrees.

        # Options
        """
    def text(s, color: color):
        """
        Some text in a color.

        ## Arguments

        ## Options
        color.value
        : Overridden at text.
        """
    def quiet(q, *, loud=False):
        "Asks for nothing: clipped."
    @app.command()
    def render(renderer, *, text: text = None, q: quiet = None, bold=False):
        """
        Renders some text.

        # Options
        bold
        : Make it bold.
        """
    corpus = merge_docs(app.command('render').plan)
    plain = lambda rows: [(strip_styles(d), _lines(l), [(k, plain(r)) for k, r in n])
                          for d, l, n in rows]
    assert plain(corpus['arguments']) == [('<RENDERER>', [], [])]
    rows = plain(corpus['options'])
    assert [r[0] for r in rows] == ['-t|--text <S> <COLOR>', '-q <Q>', '-b|--bold'], rows
    # the option row: the converter's whole docstring, then its blocks
    assert rows[0][1] == ['Some text in a color.']
    (args_kind, args), (opts_kind, opts) = rows[0][2]
    assert args_kind == 'arguments' and opts_kind == 'options'
    # color merged into text across the argument edge (transparent: <COLOR>)
    assert args == [('<S>', [], []), ('<COLOR>', ['The hue, in degrees.'], [])]
    assert opts == [('-s|--saturation <SATURATION>', [], []),
                    ('-v|--value <VALUE>', ['Overridden at text.'], [])]
    # quiet asked for nothing: its summary is the row, its subtree clipped
    assert rows[1] == ('-q <Q>', ['Asks for nothing: clipped.'], [])
    assert rows[2] == ('-b|--bold', ['Make it bold.'], [])
    # a group with prose after the summary carries it, and blocks only
    # where asked (color's Arguments, nothing for Options... asked empty)
    @app.command()
    def paint(*, c: color = None): pass
    (row,) = plain(merge_docs(app.command('paint').plan)['options'])
    assert row[1] == ['Defines a color.', '', 'More about colors.'], row
    assert [k for k, _ in row[2]] == ['arguments', 'options']
    # the parent documenting the option REPLACES the converter's
    # docstring whole (Larry, 2026-09-12: options replace): its
    # blocks go too, unless the entry writes its own sections
    @app.command()
    def paint2(*, c: color = None):
        """
        Paints.

        # Options
        c
        : My own words.
        """
    (row,) = plain(merge_docs(app.command('paint2').plan)['options'])
    assert row[1] == ['My own words.'] and row[2] == [], row
    @app.command()
    def paint3(*, c: color = None):
        """
        Paints.

        # Options
        c
        : My own words.

          # Options
          value
          : My words for value.
        """
    (row,) = plain(merge_docs(app.command('paint3').plan)['options'])
    assert row[1] == ['My own words.'], row
    assert row[2] == [('options', [('-s|--saturation <SATURATION>', [], []),
                                   ('-v|--value <VALUE>', ['My words for value.'], [])])], row
    # the page: nested headings beneath the row (big lays them out)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.help('render')
    page = out.getvalue()
    assert '-t|--text <S> <COLOR>' in page and 'The hue, in degrees.' in page, page
    assert page.index('Some text in a color.') < page.index('The hue, in degrees.')
    # clipped from the tables (the usage line still shows it)
    assert '--loud' not in page[page.index('Options\n-------'):], page
    # the man page carries the blocks too
    troff = app.documentation('troff')
    assert '.RS' in troff and '.B Arguments:' in troff and '.RE' in troff, troff
    # the mini-usage: operands only, optional and repeat shapes, a
    # non-transparent nested converter spelled out
    def pair(a, b): pass
    def shapes(first, p: pair, *rest, count: int = 1): pass
    assert strip_styles(' '.join(app.command('render').plan.options[0].child.usage_body_units('oparg', options=False))) == '<S> <COLOR>'
    @app.command()
    def draw(*, s: shapes = None): pass
    (row,) = merge_docs(app.command('draw').plan)['options']
    assert strip_styles(row[0]) == '-s <FIRST> <A> <B> [<REST>...]', row
    def opt(x=1): pass
    @app.command()
    def draw2(*, o: opt = None): pass
    (row,) = merge_docs(app.command('draw2').plan)['options']
    assert strip_styles(row[0]) == '-o [<O>]', row       # the option names its one operand
    # a group with no operands at all: just its strings
    def knobs(*, fast=False): pass
    @app.command()
    def draw3(*, k: knobs = None): pass
    (row,) = merge_docs(app.command('draw3').plan)['options']
    assert strip_styles(row[0]) == '-k', row


def test_argument_edges_always_merge():
    # Larry, 2026-09-10, the dark corner: the "asked for it" gate is
    # only at option edges.  The SAME color converter (rgb nested
    # inside it, color writing no sections) used two ways: as an
    # argument, rgb's entries climb through color into render's table;
    # as an option, color clips them--its row is its summary, nothing
    # beneath--though the usage line still spells the grammar out.
    import contextlib, io
    app = Appeal(name='tool', stylesheet=False)
    def rgb(r: float, g: float, b: float):
        """
        A trio of color float values, defining one RGB color.

        # Arguments
        r
        : The value of the red component of this color.
        g
        : The value of the green component of this color.
        b
        : The value of the blue component of this color.
        """
        return (r, g, b)
    def color(hue: rgb, *, saturation: float = 1, value: float = 1):
        """
        An RGB color, further influenced by saturation and value.
        """
        return (hue, saturation, value)
    @app.command()
    def render(text, color: color):
        """
        Render text with a color.
        """
    @app.command()
    def render2(text, *, color: color):
        """
        Render text with a color, given as an option.
        """
    def page(word):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            app.help(word)
        return out.getvalue()
    assert page('render') == """\
usage: tool render [-h|--help] <TEXT> [-s|--saturation <SATURATION>]
                   [-v|--value <VALUE>] <R> <G> <B>

Render text with a color.

Arguments
---------

<TEXT>
<R>     The value of the red component of this color.
<G>     The value of the green component of this color.
<B>     The value of the blue component of this color.

Options
-------

-h|--help                     Print this command's usage and documentation.
-s|--saturation <SATURATION>
-v|--value <VALUE>
"""
    assert page('render2') == """\
usage: tool render2 [-h|--help] -c|--color [-s|--saturation <SATURATION>]
                    [-v|--value <VALUE>] <R> <G> <B> <TEXT>

Render text with a color, given as an option.

Arguments
---------

<TEXT>

Options
-------

-h|--help               Print this command's usage and documentation.
-c|--color <R> <G> <B>  An RGB color, further influenced by saturation and
                        value.
"""




def test_default_long_option_is_lowercased():
    # 0.6.4's rule, restored (Larry, 2026-09-10): the default long
    # option is the parameter name lowercased, underscores to dashes;
    # a capital letter asks for the capital SHORT (-U).  @app.option
    # keeps whatever spelling it's given.
    from big.stylesheet import strip_styles
    app = Appeal(name='t')
    @app.command()
    def sync(*, Update=False, Dry_Run=False, verbose=False, Verbose_Mode=False):
        return (Update, Dry_Run, verbose, Verbose_Mode)
    assert strip_styles(app.command('sync').plan.usage()) == \
        't sync [-U|--update] [-D|--dry-run] [-v|--verbose] [-V|--verbose-mode]'
    assert app.process(['sync', '-U', '--dry-run', '-V']).result == (True, True, False, True)
    try:
        app.process(['sync', '--Update'])
        assert False
    except UsageError as e:
        assert str(e).startswith("unknown option '--Update'"), e
    @app.command()
    @app.option('Update', '--Update')
    def exact(*, Update=False): return Update
    assert strip_styles(app.command('exact').plan.usage()) == 't exact [--Update]'
    assert app.process(['exact', '--Update']).result is True
    # the long-only and short-only policies agree
    from appeal import default_long_option, default_short_option
    app2 = Appeal(name='t2', default_options=default_long_option)
    @app2.command()
    def go(*, Dry_Run=False): pass
    assert strip_styles(app2.command('go').plan.usage()) == 't2 go [--dry-run]'


def test_map_methods():
    # Larry's design (2026-09-10): the four map_* methods are the
    # building blocks; default_global_mappings calls all four; a
    # custom function calls the ones you want; or pass None and call
    # them yourself.  Each applies at finalize only where it fits and
    # only where nothing of yours is already there--per PARAMETER and
    # per WORD, so declaring --help yourself gets no -h added.
    import contextlib, io
    from big.stylesheet import strip_styles
    def usage(app):
        app._finalize()
        return strip_styles(app._head_usage_markup())
    # the stock set, no -V
    app = Appeal(name='t', version='1')
    @app.command()
    def go(): pass
    assert usage(app) == 't [-h|--help [<SUBJECT>]] [--version] <COMMAND>'
    assert list(app.commands) == ['go', 'version', 'help']       # v1's order
    # None plus direct calls, at module level, before any command exists
    app2 = Appeal(name='t2', version='1', default_mappings=None)
    app2.map_version_options('-V', '--version')
    app2.map_version_command('about')
    app2.map_help_options('--help')
    @app2.command()
    def go2(): pass
    assert usage(app2) == 't2 [--help [<SUBJECT>]] [-V|--version] <COMMAND>'   # help first, always
    assert list(app2.commands) == ['go2', 'about']
    # the user's --help declaration owns the parameter: no -h sneaks in
    app3 = Appeal(name='t3')
    @app3.command()
    def go3(): pass
    app3.option('help', '--help')(app3._metadata_precommand)
    assert usage(app3) == 't3 [--help [<SUBJECT>]] <COMMAND>'
    # a user option holding -h keeps it; the policy maps the rest
    app4 = Appeal(name='t4')
    @app4.global_command()
    def main4(*, hosts=''): pass
    @app4.command()
    def go4(): pass
    assert usage(app4) == 't4 [--help [<SUBJECT>]] [-h|--hosts <HOSTS>] <COMMAND>'
    # a taken command word stays the user's
    app5 = Appeal(name='t5', version='1')
    @app5.command()
    def version():
        "Mine."
        return 'mine'
    @app5.command()
    def go5(): pass
    assert app5.process(['version']).result == 'mine'
    # no version string: no version mappings; no commands: no help
    # command, but the option rides for a global-only program
    app6 = Appeal(name='t6')
    @app6.global_command()
    def main6(x): pass
    assert usage(app6) == 't6 [-h|--help] <X>'
    assert 'help' not in app6.commands
    # per-command policy: a function of the node, or None; a node's own
    # map_help_options call wins over the policy
    def only_long(node):
        node.map_help_options('--help')
    app7 = Appeal(name='t7')
    @app7.command(default_mappings=only_long)
    def alpha(): pass
    @app7.command(default_mappings=None)
    def beta(): pass
    @app7.command()
    def gamma(): pass
    app7.command('gamma').map_help_options('-H')
    assert strip_styles(app7.command('alpha').plan.usage()) == 't7 alpha'
    assert strip_styles(app7._children['alpha']._help_plan().usage()) == 't7 alpha [--help]'
    assert app7._children['beta']._help_plan() is None
    assert strip_styles(app7._children['gamma']._help_plan().usage()) == 't7 gamma [-H]'


def test_default_long_and_short_option():
    # Larry, 2026-09-10: the building blocks of default_options are
    # public--default_long_option and default_short_option--so a custom policy
    # composes them; several calls for one parameter accumulate into
    # one rule (one option, two strings), exactly what the stock
    # policy produces by calling both.
    from big.stylesheet import strip_styles
    from appeal import default_long_option, default_short_option
    def mine(app, callable, name):
        # long options for everything; shorts only for lowercase names
        default_long_option(app, callable, name)
        if name.islower():
            default_short_option(app, callable, name)
    app = Appeal(name='t', default_options=mine)
    @app.command()
    def sync(*, Dry_Run=False, verbose=False, x=False):
        return (Dry_Run, verbose, x)
    assert strip_styles(app.command('sync').plan.usage()) == \
        't sync [--dry-run] [-v|--verbose] [-x]'
    assert app.process(['sync', '--dry-run', '-v', '-x']).result == (True, True, True)
    # the same strings as the stock policy, in the stock order
    stock = Appeal(name='s')
    @stock.command()
    def sync2(*, Dry_Run=False, x=False): pass
    assert strip_styles(stock.command('sync2').plan.usage()) == 's sync2 [-D|--dry-run] [-x]'
    assert [o.strings for o in stock.command('sync2').plan.options] == \
        [('-D', '--dry-run'), ('-x',)]


def test_subcommands_heading_and_hanging_indent():
    # Larry, 2026-09-10: a command's page says Subcommands where the
    # overview says Commands--the template's heading reworded, ATX or
    # setext, a heading worded otherwise left alone; every page shows
    # its tables; a wrapped usage line hangs under the first thing
    # after the program span (span + 1, or 8 for a span of 16+).
    import contextlib, io
    from appeal.presentation import _reword_heading
    from big.markdown import parse
    assert _reword_heading('\n## Commands\n', 'Commands', 'Subcommands') == '\n## Subcommands\n'
    assert parse(_reword_heading('\nCommands\n--------\n', 'Commands', 'Subcommands')) == \
        parse('## Subcommands')
    assert _reword_heading('\n## Cmds\n', 'Commands', 'Subcommands') == '\n## Cmds\n'
    app = Appeal(name='t', stylesheet=False, doc='The program.')
    app.templates = ('usage: {usage}\n\n{summary}\n\n{doc}\n\n'
                     'Arguments\n---------\n{arguments}\n\nOptions\n-------\n{options}\n\n'
                     'Commands\n--------\n{commands}\n\n'
                     'Topics\n------\n{topics}\n')
    @app.precommand()
    def main(*, verbose=False):
        """
        # Options
        verbose
        : Say more.
        """
    db_command = app.command('db')
    @app.command()
    def db(*, url=''):
        "Database things."
    @db_command.command()
    def start(): "Start it."
    def page(*topic):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            app.help(*topic)
        return out.getvalue()
    assert page() == """\
usage: t [-h|--help [<SUBJECT>]] [-v|--verbose] <COMMAND>

The program.

Options
-------

-h|--help [<SUBJECT>]  Print usage and documentation, about this program, or
                       optionally about a specific subject.  A subject can be a
                       command name or a topic.
-v|--verbose           Say more.

Commands
--------

db    Database things.
help  Print usage documentation on a specific subject.
"""
    assert page('db') == """\
usage: t db [-h|--help] [-u|--url <URL>] [<COMMAND>]

Database things.

Options
-------

-h|--help       Print this command's usage and documentation.
-u|--url <URL>

Subcommands
-----------

start  Start it.
"""
    # the hanging indent: a short program span hangs at its width + 1;
    # a long one at 8
    short = Appeal(name='ab', stylesheet=False)
    @short.global_command()
    def s(alpha_one, alpha_two, alpha_three, alpha_four, alpha_five, alpha_six): pass
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        short.help()
    assert out.getvalue().startswith(
        'usage: ab [-h|--help] <ALPHA_ONE> <ALPHA_TWO> <ALPHA_THREE> <ALPHA_FOUR>\n'
        '          <ALPHA_FIVE> <ALPHA_SIX>\n'), out.getvalue()
    long = Appeal(name='a-very-long-program-name', stylesheet=False)
    @long.global_command()
    def l(alpha_one, alpha_two, alpha_three, alpha_four, alpha_five, alpha_six): pass
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        long.help()
    assert out.getvalue().startswith(
        'usage: a-very-long-program-name [-h|--help] <ALPHA_ONE> <ALPHA_TWO>\n'
        '               <ALPHA_THREE> <ALPHA_FOUR> <ALPHA_FIVE> <ALPHA_SIX>\n'), out.getvalue()


def test_config_locates_before_converting():
    # Astra's delta review, D01-D03 (2026-09-10) under the nested,
    # typed config (Larry, 2026-09-11): config takes each key to its
    # destination FIRST.  A value argv already set is never converted
    # (argv wins, whole, without running the loser's converter); an
    # owner argv never built is built ONCE from one mapping holding
    # every key aimed at it; the required check gets the rules the
    # vet resolved, so a config key mapped under another name, or
    # aimed at a nested owner, satisfies a required option.
    def app_for(config=None):
        return Appeal(name='probe', config=config, doc='',
                      default_mappings=None, stylesheet=False)
    # D01: both keys reach one unbuilt owner, whichever order
    def group(*, first: int = 0, second: int = 0): return (first, second)
    for config in ({'g': {'first': 1, 'second': 2}}, {'g': {'second': 2, 'first': 1}}):
        app = app_for(config)
        @app.precommand()
        def main(g: group = None): return g
        assert app.process([]).result == (1, 2), config
    # D01: the nested value converts once (a user converter is called
    # on the mapping's value as it is)
    calls = []
    def number(value):
        calls.append(value); return int(value)
    def group2(*, count: number = 0): return count
    app = app_for({'g': {'count': 3}})
    @app.precommand()
    def main2(g: group2 = None): return g
    assert app.process([]).result == 3 and calls == [3], calls
    # D02: argv wins without touching the config value
    app = app_for({'count': 'not-an-integer'})
    @app.precommand()
    def main3(*, count: int = 0): return count
    assert app.process(['--count', '4']).result == 4
    calls.clear()
    app = app_for({'count': 3})
    @app.precommand()
    def main4(*, count: number = 0): return count
    assert app.process(['--count', '4']).result == 4 and calls == ['4'], calls
    # D03: the config alias satisfies a required option
    app = app_for({'token_value': 'secret'})
    @app.precommand()
    @app.option('token', '--token', config='token_value')
    def main5(*, token): return token
    assert app.process([]).result == 'secret'
    # D03: an entered nested owner's required option, from its section
    def group3(label, *, token): return (label, token)
    app = app_for({'g': {'token': 'secret'}})
    @app.precommand()
    def main6(g: group3): return g
    assert app.process(['label']).result == ('label', 'secret')
    # a required bool is a VALUE option (Larry, 2026-09-11), so config
    # False is a value, not an absence: it satisfies the option
    app = app_for({'flag': False})
    @app.precommand()
    def main7(*, flag: bool): return flag
    assert app.process([]).result is False
    # an unbuilt owner two levels down: the sections nest to it; a bad
    # value in it fails with config: provenance and the dotted path
    def inner(*, a: int = 0, b: int = 0): return (a, b)
    def outer(*, deep: inner = None, c: int = 0): return (deep, c)
    app = app_for({'o': {'deep': {'a': 1, 'b': 2}, 'c': 3}})
    @app.precommand()
    def main8(o: outer = None): return o
    assert app.process([]).result == ((1, 2), 3)
    app = app_for({'o': {'deep': {'a': 'x', 'b': 2}}})
    @app.precommand()
    def main9(o: outer = None): return o
    try:
        app.process([])
        assert False
    except AppealDataError as e:
        assert str(e) == "config: 'o.deep.a' expected an int, not 'x'", e
    # a mapping is typed: a leaf gets its own type, never a string
    app = app_for({'count': '3'})
    @app.precommand()
    def main10(*, count: int = 0): return count
    try:
        app.process([])
        assert False
    except AppealDataError as e:
        assert str(e) == "config: 'count' expected an int, not '3'", e
    from appeal import read_mapping
    def leaves(i: int, f: float, s: str, c: complex): return (i, f, s, c)
    assert read_mapping(leaves, {'i': 1, 'f': 2, 's': 'x', 'c': 3}) == (1, 2.0, 'x', (3+0j))
    for bad, message in (({'i': True}, "'i' expected an int, not True"),
                         ({'i': 1.5}, "'i' expected an int, not 1.5"),
                         ({'f': 'x'}, "'f' expected a float, not 'x'"),
                         ({'c': 'x'}, "'c' expected a complex, not 'x'")):
        full = {'i': 1, 'f': 2.0, 's': 'x', 'c': 3}
        full.update(bad)
        try:
            read_mapping(leaves, full)
            assert False, bad
        except AppealDataError as e:
            assert str(e) == message, (bad, str(e))
    import pathlib
    def paths(p: pathlib.Path): return p
    assert read_mapping(paths, {'p': 'x'}) == pathlib.Path('x')
    assert read_mapping(paths, {'p': pathlib.Path('y')}) == pathlib.Path('y')
    try:
        read_mapping(paths, {'p': 5})
        assert False
    except AppealDataError as e:
        assert str(e) == "'p' expected a path, not 5", e


def test_command_paths_come_from_the_tree():
    # Astra's delta review, D04 (2026-09-10): a command's help era, the
    # dispatcher's depth, and the misplaced-option placements used to
    # recover the command path by splitting _prog()'s display text--
    # which isn't a reversible encoding.  A program named 'python -m
    # demo', or a command word with a space, broke `go --help` with
    # "unknown command '-m'".  Paths now come from the tree (_words).
    import contextlib, io
    app = Appeal(name='python -m demo', doc='', stylesheet=False)
    @app.command()
    def go(): return 'ok'
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app.process(['go', '--help'])
            assert False
        except SystemExit as e:
            assert e.code == 0, e.code                  # explicitly 0, not None
    assert out.getvalue().startswith('usage: python -m demo go [-h|--help]'), out.getvalue()
    app2 = Appeal(name='probe', doc='', stylesheet=False)
    @app2.command('two words')
    def go2(): return 'ok'
    assert app2.process(['two words']).result == 'ok'
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            app2.process(['two words', '--help'])
            assert False
        except SystemExit as e:
            assert e.code == 0
    assert app2.command('two words')._words() == ('two words',)
    db_command = app2.command('db')
    assert db_command.command('stop')._words() == ('db', 'stop')
    # the misplaced-option placement still names the path in words
    @app2.command()
    def db(): pass
    @db_command.command()
    def stop(*, force=False): pass
    try:
        app2.process(['db', 'stop', 'x', '--force'])
    except UsageError as e:
        pass
    try:
        app2.process(['--force', 'db', 'stop'])
        assert False
    except UsageError as e:
        assert str(e) == "option '--force' can't be used here; it goes after 'db stop'", e
    # -h / --version exit 0 explicitly, through process() too
    with contextlib.redirect_stdout(io.StringIO()):
        for argv in (['-h'], ['go', '-h']):
            try:
                app.process(argv)
                assert False
            except SystemExit as e:
                assert e.code == 0, (argv, e.code)
    v = Appeal(name='v', version='1', stylesheet=False)
    @v.command()
    def c(): pass
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            v.process(['--version'])
            assert False
        except SystemExit as e:
            assert e.code == 0


def test_deprecation_is_judged_by_the_binding_that_ran():
    # Astra's delta review, D05 (2026-09-10): a spelling isn't an
    # option's identity--scope and sharing change its owner--so the
    # engine keeps (spelling, binding) per invocation and the binding's
    # rule decides.  Two scoped converters declaring --flag, only the
    # first deprecated: the second's invocation doesn't warn.  A
    # deprecated precommand option shared forward and invoked in the
    # command's era: warns.
    import contextlib, io
    app = Appeal(name='probe', doc='', default_mappings=None, stylesheet=False)
    @app.option('flag', '--flag', restriction='deprecated')
    def first(x, *, flag=False): return (x, flag)
    def second(y, *, flag=False): return (y, flag)
    @app.precommand()
    def main(a: first, b: second): return (a, b)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert app.process(['1', '2', '--flag']).result == (('1', False), ('2', True))
    assert err.getvalue() == '', err.getvalue()
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert app.process(['--flag', '1', '2']).result == (('1', True), ('2', False))
    assert err.getvalue() == "warning: option '--flag' is deprecated\n", err.getvalue()
    app2 = Appeal(name='probe', doc='', default_mappings=None, stylesheet=False)
    @app2.precommand(share=True)
    @app2.option('flag', '--flag', restriction='deprecated')
    def main2(*, flag=False): return None
    @app2.command()
    def go(): return 'ok'
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert app2.process(['go', '--flag']).result == 'ok'
    assert err.getvalue() == "warning: option '--flag' is deprecated\n", err.getvalue()


def test_hidden_options_are_recognized_by_completion():
    # Astra's delta review, D06 (2026-09-10): hiding an option removed
    # it from completion's table entirely, so a typed `--secret value`
    # lost its arity and shifted the operand positions.  The table
    # keeps the grammar; only the offer leaves the option out.
    app = Appeal(name='probe', doc='', default_mappings=None, stylesheet=False)
    @app.command()
    @app.option('secret', '--secret', restriction='hidden')
    def go(color: appeal.validate('red', 'blue'), *, secret='', loud=False):
        return (color, secret)
    assert app.process(['go', '--secret', 'value', 'red']).result == ('red', 'value')
    assert app.complete(['go'], '--') == ['--loud']
    assert app.complete(['go', '--secret', 'value'], '') == ['blue', 'red']
    assert app.complete(['go', '--secret', 'value', '--loud'], '') == ['blue', 'red']


def test_boolean_literal_reads_its_own_spellings():
    # Astra's delta review, D09 (2026-09-10): Literal[True, False]
    # lowered to validate(True, False), whose conversion was bool(text)--
    # so 'false' meant True and 'garbage' was accepted, while Literal[False]
    # rejected the very 'False' its completions offered.  A boolean
    # choice now reads 'true'/'false' in any case, and nothing else.
    import typing
    app = Appeal(name='probe', doc='', default_mappings=None, stylesheet=False)
    @app.command()
    def go(value: typing.Literal[False]): return value
    @app.command()
    def either(value: typing.Literal[True, False]): return value
    assert app.complete(['go'], '') == ['False']
    assert app.process(['go', 'False']).result is False
    assert app.process(['go', 'false']).result is False
    assert app.process(['either', 'True']).result is True
    assert app.process(['either', 'FALSE']).result is False
    for argv, needle in ((['either', 'garbage'], "'garbage' expected true/false, yes/no, on/off, or 1/0"),
                         (['go', 'True'], "must be one of False")):
        try:
            app.process(argv)
            assert False, argv
        except UsageError as e:
            assert needle in str(e), (argv, str(e))
    assert appeal.validate(True, False).completions('') == ('True', 'False')


def test_code_fences_close_by_commonmark_rules():
    # Astra's delta review, D07 (2026-09-10): Appeal's own fence
    # tracking disagreed with big's parser--a longer closing fence
    # wasn't recognized by the text transforms (so strikethrough
    # stripping corrupted code), and a would-be closer with trailing
    # text ended a block it shouldn't have (so '# Options' inside code
    # opened a section).  Both now follow CommonMark: the closer is
    # the same character, at least as long, whitespace only after.
    from appeal.presentation import to_commonmark, scan_docstring
    from big.markdown import parse, CodeBlock
    source = '~~~\n~~literal~~\n~~~~\n'
    assert parse(to_commonmark(source)) == parse(source)
    source = '```\n```not-a-close\n# Options\nnot metadata\n```\n'
    assert isinstance(parse(source).blocks[0], CodeBlock)
    assert scan_docstring(source)['options'] is None
    # a backtick fence whose info string is followed by code; a
    # strikethrough outside the fence still strips
    source = '```python\n~~x~~\n```\n~~gone~~\n'
    assert to_commonmark(source) == '```python\n~~x~~\n```\n\ngone'


def test_the_boolean_language():
    # Larry, 2026-09-11: one boolean language, click's--true/yes/on/1,
    # false/no/off/0, any case, nothing else--everywhere Appeal reads
    # a boolean from text: a bool operand (truthiness made 'false'
    # True), --flag=VALUE (only 'true'/'false' before), a boolean
    # choice, config.  And a required boolean option--a keyword-only
    # bool with no default--can't be a flag: it takes an oparg.
    from big.stylesheet import strip_styles
    from appeal import boolean, read_mapping
    for text, value in (('true', True), ('Yes', True), ('ON', True), ('1', True),
                        ('false', False), ('No', False), ('off', False), ('0', False)):
        assert boolean(text) is value, text
    try:
        boolean('goforit')
        assert False
    except ValueError as e:
        assert str(e) == "expected true/false, yes/no, on/off, or 1/0"
    app = Appeal(name='t', stylesheet=False)
    @app.command()
    def pos(x: bool): return x
    @app.command()
    def flag(*, quiet=False): return quiet
    @app.command()
    def need(*, force: bool): return force
    got = lambda argv: app.process(argv).result
    assert got(['pos', 'false']) is False and got(['pos', 'On']) is True
    assert got(['flag', '--quiet=off']) is False and got(['flag', '--quiet=1']) is True
    assert got(['flag', '--quiet']) is True
    # the required boolean: an option with an oparg, unbracketed in usage
    assert strip_styles(app.command('need').plan.usage()) == 't need -f|--force <FORCE>'
    assert got(['need', '--force', 'yes']) is True
    assert got(['need', '-f', 'no']) is False
    assert got(['need', '--force=0']) is False
    for argv, needle in ((['pos', 'yeahmaniwannadoit'],
                          "invalid value for 'x': 'yeahmaniwannadoit' expected true/false, yes/no, on/off, or 1/0"),
                         (['flag', '--quiet=goforit'],
                          "option '--quiet': 'goforit' isn't a boolean, expected true/false, yes/no, on/off, or 1/0"),
                         (['need', '--force', 'maybe'], "invalid value for 'force'"),
                         (['need'], "missing option '--force'")):
        try:
            got(argv)
            assert False, argv
        except UsageError as e:
            assert needle in str(e), (argv, str(e))
    # the readers and the schema agree
    # a mapping takes a bool constant only; a text row speaks the language
    from appeal import read_iterable, read_csv
    assert read_mapping(need, {'force': False}) is False
    assert read_mapping(pos, {'x': True}) is True
    for source in ({'force': 'off'}, {'force': 1}):
        try:
            read_mapping(need, source)
            assert False, source
        except AppealDataError as e:
            assert str(e) == f"'force' expected True or False, not {source['force']!r}", e
    assert read_iterable(pos, [['yes'], ['0'], ['Off']]) == [True, False, False]
    assert read_csv(pos, iter([['x'], ['no'], ['ON']])) == [False, True]
    assert read_csv(pos, iter([['x'], ['no']]), first_row_map={'x': 'x'}) == [False]
    try:
        read_iterable(pos, [['goforit']])
        assert False
    except AppealDataError as e:
        assert str(e) == "can't convert 'goforit', expected true/false, yes/no, on/off, or 1/0 (at x)", e
    from appeal.schema import mcp_input_schema
    assert mcp_input_schema(app.command('need').plan)['properties']['force'] == {'type': 'boolean'}
    assert mcp_input_schema(app.command('pos').plan)['properties']['x'] == {'type': 'boolean'}


def test_docstrings_are_parsed_by_big():
    # Larry, 2026-09-11 (Astra D07): one recognizer of Markdown, big's.
    # A heading opens a section only when its text is exactly one
    # plain word from the menu: formatting or extra words make it
    # prose.  A man page row whose docs start with a code block keeps
    # the block (no .PP to trim).
    from appeal.presentation import scan_docstring, markdown, man_page
    for prose in ('# *Options*\n', '# Options *now*\n', '# Options and more\n',
                  '#\n'):
        r = scan_docstring('Sum.\n\n' + prose + 'v\n: Doc.\n')
        assert r['options'] is None, prose
    r = scan_docstring('Sum.\n\n# Options\nv\n: Doc.\n')
    assert [(t, markdown(e['summary'])) for t, e in r['options']] == [('v', 'Doc.')]
    corpus = {'summary': _blocks('S.'), 'documentation': [],
              'arguments': [('<X>', _blocks('    code first\n\nThen prose.'), ())],
              'options': [], 'commands': []}
    text = man_page('prog', corpus, 'prog x')
    assert '.EX\ncode first\n.EE' in text and 'Then prose.' in text, text
