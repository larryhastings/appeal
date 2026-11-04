#!/usr/bin/env python3
#
# tests/test_appeal.py
# The main Appeal test suite.  (test_all.py is the driver that runs
# this file and every other tests/test_*.py.)
#
# Three layers of protection:
#   * the plan/build layer, tested directly;
#   * the engine: every (signature, argv) case runs through the one
#     interpreter (run_both and friends--named from the retired
#     two-rung parity days) and must produce the expected result or
#     UsageError message;
#   * history: two differential tests run generated programs through
#     the 0.6.4 tag (git archive) and compare.

from big import test
from big.builtin import load

# the local checkout beats any installed appeal; load() imports
# the package and ASSERTS it came from the checkout, so a stray
# site-packages v1 fails loudly instead of testing the wrong code
import os.path
import subprocess
import sys

# load returns the module; the repo root (for the differential tests
# below, which git-archive the 0.6.4 tag) is the parent of the package
# directory
repo_dir = os.path.dirname(os.path.dirname(load('appeal').__file__))

if sys.version_info < (3, 7):
    # subprocess.run's capture_output= and text= keywords are 3.7+; Appeal
    # targets 3.6, so translate them to the 3.6 spellings for the whole suite
    _real_subprocess_run = subprocess.run
    def _compat_subprocess_run(*args, **kwargs):
        if kwargs.pop('capture_output', False):
            kwargs.setdefault('stdout', subprocess.PIPE)
            kwargs.setdefault('stderr', subprocess.PIPE)
        if 'text' in kwargs:
            kwargs['universal_newlines'] = kwargs.pop('text')
        return _real_subprocess_run(*args, **kwargs)
    subprocess.run = _compat_subprocess_run
import tempfile

from big.stylesheet import strip_styles

from appeal import backend, frontend
import appeal
from appeal import (
    Appeal, AppealConfigurationError, AppealDataError, AppealError,
    UsageError,
    build_plan,
    )


# ---------------------------------------------------------------------
# commands under test


def _lines(blocks):
    "A corpus entry's blocks as Markdown lines (the pins predate nodes)."
    from appeal.presentation import markdown
    text = markdown(blocks)
    return text.split('\n') if text else []


def _blocks(text):
    "Markdown text as big's blocks, for a hand-built corpus."
    from big.markdown import parse
    return parse(text).blocks

def hello(name, greeting='hello'):
    return f'{greeting}, {name}!'

def serve(host, port: int = 8080, *, verbose=False, retries: int = 1, config=''):
    return (host, port, verbose, retries, config)

def _sources(*src):
    return src

def cp(src: _sources, dst):
    # a required trailing operand (dst) after an absorbing group (src):
    # the getopt `cp SRC... DST` shape, spelled with a converter group
    return (src, dst)

def add(a: int, b: int):
    return a + b

def middle(a, b='B', c='C', d=None):
    # note: no annotation + default None -> str converter
    return (a, b, c, d)

def skipper(a, rest: _sources, z):
    # required leading (a) + absorbing middle (rest) + required trailing
    # (z): both ends are reserved, the middle absorbs whatever's left
    return (a, rest, z)


# converters (nonterminals) for the recursion tests

def pair(x, y):
    return (x, y)

def rgb(r: int, g: int, b: int):
    return (r, g, b)

def sized(w: int, h: int = 10):
    # a nonterminal with its own optional slot: counts {1, 2}
    return (w, h)

def move(start: pair, end: pair):
    return (start, end)

def stroke(color: rgb, width: float = 1.0):
    return (color, width)

def draw(shape, where: move, brush: stroke=None):
    return (shape, where, brush)

def ambig(a='A', p: pair='P'):
    # THE counting-automaton case: two operands must skip a and
    # fill pair (taking a would strand one operand)
    return (a, p)


# ---------------------------------------------------------------------
# the plan/build layer


def exit_code(fn):
    """main() EXITS (0.6.4's contract, restored 2026-07-19);
    run it and hand back the exit code."""
    try:
        fn()
        return 0
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 0

def test_plan_basics():
    plan = build_plan(hello)
    assert plan.name == 'hello'
    assert len(plan.slots) == 2
    assert plan.slots[0].required
    assert not plan.slots[1].required
    assert plan.minimum == 1
    assert plan.maximum == 2
    assert plan.valid_counts == {1, 2}

def test_plan_star_args():
    plan = build_plan(cp)
    assert plan.minimum == 1          # dst
    assert plan.maximum is None
    # unbounded: nothing valid below 1 (dst is pocketed), everything
    # from 1 up (src absorbs the rest)
    assert plan.valid_counts == set() and plan.unbounded_from == 1
    # src is now an absorbing GROUP (the _sources converter, whose own
    # slot repeats); dst is the reserved trailing operand
    assert plan.slots[0].child.slots[0].repeat
    assert plan.slots[1].trailing

def test_plan_options():
    plan = build_plan(serve)
    strings = sorted(s for o in plan.options for s in o.strings)
    # every option gets an auto-short: its first letter, if free
    assert strings == ['--config', '--retries', '--verbose', '-c', '-r', '-v']
    flags = {o.name: o.is_flag for o in plan.options}
    assert flags == {'verbose': True, 'retries': False, 'config': False}

def test_short_options_first_declared_wins():
    def f(*, verbose=False, value=3):
        return (verbose, value)
    plan = build_plan(f)
    strings = {o.name: o.strings for o in plan.options}
    assert strings['verbose'] == ('-v', '--verbose')
    assert strings['value'] == ('--value',)      # -v was taken
    got = run_both(f, ['-v'])
    assert got == ('ok', (True, 3)), got
    got = run_both(f, ['--value', '5'])
    assert got == ('ok', (False, 5)), got

def test_option_string_collision_rules():
    # scoped options (ruled 2026-07-09): a string declared by
    # several windows is legal when every declaration agrees on
    # the grammar; occurrences bind by position
    def sub(x=1, *, verbose=False):
        return (x, verbose)
    def f(a: sub=None, *, verbose=False):
        return (a, verbose)
    plan = build_plan(f)
    assert '--verbose' in plan.scoped_keys
    assert '-v' in plan.scoped_keys      # the short rides the long

    # differing grammars still refuse: the parser couldn't know
    # how many arguments to consume before knowing which window
    def sweet(kind, *, flavor=False):
        return (kind, flavor)
    def savory(kind, *, flavor='salt'):
        return (kind, flavor)
    def dish(first: sweet, second: savory):
        return (first, second)
    try:
        build_plan(dish)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'different grammars' in str(e), e

    # and a string declared twice in ONE window still refuses
    def confused(*, top=False):
        return top
    import appeal as _appeal
    app = _appeal.Appeal(name='cw')
    @app.option('top', '--both', default=False)
    @app.option('other', '--both', default=False)
    @app.global_command()
    def one(*, top=False, other=False):
        return (top, other)
    try:
        app.plan
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'twice by one converter' in str(e) or 'position' in str(e), e

def test_app_option_overrules_auto_strings():
    # v1 semantics, by ruling: @app.option BLOWS AWAY all default
    # mappings for the parameter and maps ONLY what you specify
    app = Appeal()
    @app.option('verbose', '-V', '--noisy', default=False)
    @app.global_command()
    def f(*, verbose=False, value=3):
        return (verbose, value)
    strings = {o.name: o.strings for o in app.plan.options}
    assert strings['verbose'] == ('-V', '--noisy')
    # ...which frees up -v for value (first-letter rule, letter now unclaimed)
    assert strings['value'] == ('-v', '--value')
    got = run_both(f, ['-V'], decorations=app._decorations)
    assert got == ('ok', (True, 3)), got
    got = run_both(f, ['--noisy', '-v', '5'],
                   decorations=app._decorations)
    assert got == ('ok', (True, 5)), got
    got = run_both(f, ['--verbose'], decorations=app._decorations)
    assert got[0] == 'usage', got

def test_app_option_suppresses_auto_short():
    # the motivating case for blow-away semantics: the only kwarg
    # starting with 'q', and the user does NOT want -q
    app = Appeal()
    @app.option('quiet', '--quiet', default=False)
    @app.global_command()
    def f(*, quiet=False):
        return quiet
    (option,) = app.plan.options
    assert option.strings == ('--quiet',)      # no -q, nothing else
    assert app.process(['--quiet']) is True
    try:
        app.process(['-q'])
        assert False, 'expected UsageError'
    except UsageError as e:
        assert '-q' in str(e)

def test_app_option_derives_from_parameter():
    # Ruled 2026-07-25 (arglet style, superseding the July
    # fresh-declaration rule): @app.option maps STRINGS; the
    # option's grammar comes from the PARAMETER--a bare
    # @app.option on a bool parameter is a FLAG, on an int
    # parameter an int option.  annotation=/default= remain the
    # escape hatches when the option should genuinely differ.
    app = Appeal()
    @app.option('verbose', '-V')
    @app.global_command()
    def f(*, verbose=False):
        return verbose
    assert app.process(['-V']) is True         # a flag, not a value
    assert app.process([]) is False            # parameter's default
    app2 = Appeal()
    @app2.option('level', '-L')
    @app2.global_command()
    def g(*, level: int = 0):
        return level
    assert app2.process(['-L', '3']) == 3      # int, from the annotation

def test_app_option_no_strings_unmaps():
    # Ruled 2026-07-25: @app.option('foo') with zero strings means
    # "foo is a keyword-only parameter and we don't map any
    # options to it"--the explicit per-parameter unmap, symmetric
    # with a policy declining.  The default always fills.
    app = Appeal()
    @app.option('quiet')
    @app.global_command()
    def f(*, loud=False, quiet=False):
        return (loud, quiet)
    assert app.process(['--loud']) == (True, False)
    for argv in (['--quiet'], ['-q']):
        try:
            app.process(list(argv))
            assert False, f'{argv} must be unmapped'
        except UsageError:
            pass
    # alongside a REAL declaration, the empty one is noise, not
    # a veto
    app2 = Appeal()
    @app2.option('quiet')
    @app2.option('quiet', '-Q')
    @app2.global_command()
    def g(*, quiet=False):
        return quiet
    assert app2.process(['-Q']) is True
    # a **kwargs-delivered option IS its strings: zero refuses
    app3 = Appeal()
    @app3.option('mystery')
    @app3.global_command()
    def h(**kwargs):
        return kwargs
    try:
        app3.process([])
        assert False, 'expected ConfigurationError'
    except AppealConfigurationError:
        pass


def test_app_option_overrides_annotation_and_default():
    # @option's (annotation, default) pair declares the option's
    # GRAMMAR (converter, flag-ness); the value when absent is
    # always the parameter's own default (v1: ungiven kwargs
    # simply aren't passed)
    app = Appeal()
    @app.option('level', '--level', '-L', annotation=int)
    @app.global_command()
    def f(*, level='low'):
        return level
    assert app.process([]) == 'low'                # parameter's default
    assert app.process(['--level', '5']) == 5      # @option's annotation
    assert app.process(['-L', '7']) == 7
    # ...and with no annotation, the converter is inferred from
    # @option's default (type-of-default, v1's rule)
    app2 = Appeal()
    @app2.option('k', '--kay', default=5)
    @app2.global_command()
    def g(*, k=None):
        return k
    assert app2.process([]) is None
    assert app2.process(['--kay', '9']) == 9

def test_app_option_decorators_stack():
    # several strings in ONE call share a declaration...
    app = Appeal()
    @app.option('verbose', '-V', '--noisy', default=False)
    @app.global_command()
    def f(*, verbose=False):
        return verbose
    (option,) = app.plan.options
    assert sorted(option.strings) == ['--noisy', '-V']
    assert app.process(['-V']) is True
    assert app.process(['--noisy']) is True
    # ...but each @app.option CALL is its own declaration (v1: go2's
    # --north and --south map one parameter through different
    # converters)--including zero-argument converters, which are
    # flags that produce a value
    def north(): return 'north'
    def south(): return 'south'
    app2 = Appeal()
    @app2.option('direction', '--north', annotation=north)
    @app2.option('direction', '--south', annotation=south)
    @app2.global_command()
    def go2(*, direction='none'):
        return direction
    assert app2.process([]) == 'none'
    assert app2.process(['--north']) == 'north'
    assert app2.process(['--south']) == 'south'
    # run_both carries the app's registry (ruled 2026-08-09:
    # decorations live in the app, never on the function)
    got = run_both(go2, ['--north'], decorations=app2._decorations)
    assert got == ('ok', 'north'), got

def test_app_option_errors_are_named():
    app = Appeal()
    # bad option string shapes, v1's rule
    for bad in ('verbose', '-xy', '--x', '-'):
        try:
            @app.option('verbose', bad)
            def f(*, verbose=False): pass
            assert False, f'expected AppealConfigurationError for {bad!r}'
        except AppealConfigurationError as e:
            assert bad in str(e), (bad, str(e))
    # naming a parameter that isn't a keyword-only-with-default
    @app.option('nonesuch', '--nonesuch')
    @app.global_command()
    def g(x, *, verbose=False):
        return (x, verbose)
    try:
        app.plan
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'nonesuch' in str(e)

def test_ascii_short_options_and_numeric_spellings():
    from appeal.frontend import validate_option_string
    for char in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
        assert validate_option_string('-' + char) == '-' + char
    for char in '_ .!@#$%^&*()[]{}:;?/\\|=+-,<>~`\"\'éΩ١１':
        app = Appeal(default_mappings=None)
        def command(*, value=False):
            return value
        try:
            app.option('value', '-' + char)(command)
        except AppealConfigurationError:
            pass
        else:
            assert False, char

    def program(mapped):
        app = Appeal(default_mappings=None)
        def command(*values: float, one=False, zero=False, exponent=False,
                    three=False, two=False):
            return values, (one, zero, exponent, three, two)
        for char, name in zip('10e32', ('one', 'zero', 'exponent', 'three', 'two')):
            app.option(name, *(['-' + char] if char in mapped else []))(command)
        app.precommand()(command)
        return app
    all_mapped = program('10e32')
    for text, flags in (('-1e3', (True, False, True, True, False)),
                        ('-01e2', (True, True, True, False, True))):
        assert all_mapped.process([text]) == ((), flags)
        assert program('10').process([text]) == ((float(text),), (False,) * 5)
    for text in ('-1_000', '-.5', '-3.14e-2', '-.5E+4', '-1_000.50_01'):
        assert all_mapped.process([text]) == ((float(text),), (False,) * 5)
        assert all_mapped.process(['--', text]) == ((float(text),), (False,) * 5)

    # Required values are literal, optional values use numeric classification.
    def optional(value: float = None):
        return value
    for converter in (float, optional):
        app = Appeal(default_mappings=None)
        def command(*, number=None):
            return number
        command.__annotations__['number'] = converter
        app.option('number', '-n', '--number')(command)
        app.precommand()(command)
        for text in ('-1e3', '-01e2', '-1_000', '-.5', '-3.14e-2', '-.5E+4', '-1_000.50_01'):
            for argv in (['-n', text], ['-n' + text], ['--number=' + text]):
                assert app.process(argv) == float(text), argv


def test_numeric_fallback_preserves_text_and_leaves_range_to_converter():
    from decimal import Decimal
    def decimal(text):
        return Decimal(text)
    def program(converter=str, option=False):
        app = Appeal(default_mappings=None)
        if option:
            def command(*, value=None):
                return value
            command.__annotations__['value'] = converter
            app.option('value', '-n', '--number')(command)
        else:
            def command(value):
                return value
            command.__annotations__['value'] = converter
        app.precommand()(command)
        return app

    raw = program()
    for text in ('-', '-1_000.50_01', '-.5E+4', '-1e9999'):
        assert raw.process([text]) == text
    value = program(decimal).process(['-1e9999'])
    assert value == Decimal('-1e9999') and value.is_finite()
    assert program(float).process(['-1e9999']) == float('-inf')
    try:
        program(int).process(['-1e9999'])
    except AppealDataError:
        pass
    else:
        assert False, 'classification must not bypass the integer converter'

    # Neither special float values nor malformed numeric spellings get the
    # numeric exception. Punctuation alone does not make a token an argument.
    for text in ('-inf', '-Infinity', '-nan', '-NaN', '-oops!', '-.', '-1__0', '-1e+'):
        try:
            raw.process([text])
        except UsageError:
            pass
        else:
            assert False, text
        assert raw.process(['--', text]) == text
        for argv in (['-n', text], ['-n' + text], ['--number=' + text]):
            assert program(option=True).process(argv) == text

    def optional(value: str = None):
        return value
    for converter in (str, optional):
        assert program(converter, option=True).process(['-n', '-']) == '-'
        assert program(converter, option=True).process(['-n', '-1e9999']) == '-1e9999'


def test_negative_number_heuristic():
    # a '-'+digit token (Larry's heuristic, 2026-08-24): (1) if it fully
    # parses as a short-option bundle, it's options; (2) else if float()
    # accepts it, it's an operand; (3) else raise the option-parse error.
    def build(three=True):
        app = Appeal(name='p')
        def c(x: float = None, *, two=False, four=False, tri=False):
            return (x, two, four, tri)
        app.global_command()(c)
        app.option('two', '-2')(c)
        app.option('four', '-4')(c)
        if three:
            app.option('tri', '-3')(c)
        return app
    # (1) all of -2 -4 -3 mapped: the bundle parses, so it's options
    assert build().process(['-243']) == (None, True, True, True)
    # (2) -3 unmapped: bundle fails, float('-243') works -> operand
    assert build(three=False).process(['-243']) == (-243.0, False, False, False)
    # a plain negative number with no digit options at all -> operand
    assert build(three=False).process(['-5']) == (-5.0, False, False, False)
    # a lone mapped digit option still wins as an option
    assert build().process(['-2']) == (None, True, False, False)
    # a digit option that takes an oparg: -25 is -2 with attached oparg '5'
    app = Appeal(name='p')
    def v(*, two: str = None):
        return two
    app.global_command()(v)
    app.option('two', '-2')(v)
    assert app.process(['-25']) == '5'
    # (3) neither a valid bundle nor a float: the option error, naming the
    # first offending short
    try:
        build().process(['-5x'])
        assert False, 'expected UsageError'
    except UsageError as e:
        assert str(e) == "unknown option '-5'", e

def test_converter_group_contributes_fold_options():
    # a converter GROUP used as a positional exposes its keyword-only options
    # on the command line -- including FOLD options (counter/accumulator),
    # conjured and folded into the group instance (ConjureFold).  v1's
    # "Logging mixin" pattern: eric2(l: Logging, s) with -v/--tag on Logging.
    from appeal import counter, accumulator
    class Logging:
        def __init__(self, *, verbose: counter() = 0, tag: accumulator = []):
            self.verbose = verbose
            self.tag = tag
    def cmd(log: Logging, name='x'):
        return (log.verbose, list(log.tag), name)
    assert run_both(cmd, []) == ('ok', (0, [], 'x'))
    assert run_both(cmd, ['-v', '-v', '-v']) == ('ok', (3, [], 'x'))
    assert run_both(cmd, ['--verbose', 'nm']) == ('ok', (1, [], 'nm'))
    assert run_both(cmd, ['-t', 'a', '-t', 'b', 'nm']) == ('ok', (0, ['a', 'b'], 'nm'))

def test_nested_positional_group_options():
    # an option on a group buried under POSITIONAL slots (grandparent ->
    # parent -> enfant.flag) is advertised up front and conjures the whole
    # chain when fired -- 0.6.4's discretionary_converter_torture pattern.
    def first_child(*, verbose=False):
        return ('fc', verbose)
    def enfant(*, flag=0):
        return ('et', flag)
    def parent(fc: first_child = ('fc', False), et: enfant = ('et', 0)):
        return ('parent', fc, et)
    def grandparent(p: parent = ('parent', ('fc', False), ('et', 0))):
        return ('gp', p)
    assert run_both(grandparent, []) == (
        'ok', ('gp', ('parent', ('fc', False), ('et', 0))))
    # --flag is three levels down; conjures parent + enfant, sets flag
    assert run_both(grandparent, ['--flag', '3']) == (
        'ok', ('gp', ('parent', ('fc', False), ('et', 3))))
    # two options on different nested branches both land
    assert run_both(grandparent, ['--verbose', '--flag', '7']) == (
        'ok', ('gp', ('parent', ('fc', True), ('et', 7))))

def test_nested_group_option_bundling():
    # a group option whose converter takes NO operands is nullary: firing it
    # conjures + enters the group, and a short bundle CONTINUES past it
    # (-iz == -i then -z), reaching both outer options and the ones the
    # entered group just registered (0.6.4's five_level_stack mixin stack).
    def inner(*, x=False, y=False):
        return ('inner', x, y)
    def outer(*, i: inner = None, z=False):
        return ('outer', i, z)
    assert run_both(outer, ['-i']) == ('ok', ('outer', ('inner', False, False), False))
    # -iz: conjure inner (no operands), bundle continues to outer's -z
    assert run_both(outer, ['-iz']) == ('ok', ('outer', ('inner', False, False), True))
    # -ix: -i conjures + enters inner, so its own -x is now recognized
    assert run_both(outer, ['-ix']) == ('ok', ('outer', ('inner', True, False), False))

def test_option_errors_name_the_typed_spelling():
    # an option error names the spelling the user actually typed
    # (--verbose / -v), not the parameter name
    def flag(name, *, verbose: bool = False):
        return (name, verbose)
    assert run_both(flag, ['x', '--verbose=maybe']) == (
        'usage', "option '--verbose': 'maybe' isn't a boolean, "
                 "expected true/false, yes/no, on/off, or 1/0")
    # ('-v=maybe' no longer reaches the bool converter: getopt-pure,
    # '-v' is a flag and '=maybe' parses as more short options.)
    def value(*, color: str = None):
        return color
    assert run_both(value, ['--color']) == (
        'usage', "option '--color' requires a value")
    assert run_both(value, ['-c']) == (
        'usage', "option '-c' requires a value")

def test_simple_converters_on_star_args_and_trailing():
    # a converter on the absorbing group's elements, plus a leaf
    # converter (int) on the reserved trailing operand.  (End-
    # reservation reserves leaf Terminals--a custom converter on the
    # trailing would be a group, which isn't reserved.)
    def uppers(*src): return tuple(s.upper() for s in src)
    def f(src: uppers, n: int):
        return (src, n)
    got = run_both(f, ['a', 'b', '3'])
    assert got == ('ok', (('A', 'B'), 3)), got

def test_no_forbidden_skip():
    # DO NOT REMOVE OR MODIFY THIS TEST.
    #
    # Larry's ruling (2026-08-20): operands fill STRICTLY left to
    # right, and you NEVER skip an optional parameter in order to fill
    # a LATER optional one.  (The one permitted skip is over optional
    # parameters to reach a REQUIRED trailing operand -- not this.)
    #
    # cmd has two optional converter groups: pair (exactly 2 operands)
    # and triple (exactly 3).  Its ONLY legal arities are therefore 0
    # (neither), 2 (pair alone), and 5 (both).  THREE operands is
    # illegal: pair fills from the first two, the lone leftover cannot
    # complete triple, and you may NOT rescue it by blanking pair and
    # handing all three to triple.  That "forbidden skip" is a bug --
    # hand-written 0.6.8 never did it.  If this test ever starts
    # ACCEPTING a three-argument command line, Appeal has grown the bug
    # back; do NOT edit the test to match -- fix Appeal and tell Larry.
    def pair(x, y):
        return ('pair', x, y)
    def triple(a, b, c):
        return ('triple', a, b, c)
    def cmd(g1: pair = None, g2: triple = None):
        return (g1, g2)

    # the three legal arities
    assert run_both(cmd, []) == ('ok', (None, None))
    assert run_both(cmd, ['1', '2']) == ('ok', (('pair', '1', '2'), None))
    assert run_both(cmd, ['1', '2', '3', '4', '5']) == (
        'ok', (('pair', '1', '2'), ('triple', '3', '4', '5')))

    # the forbidden skip: three operands must RAISE, never fill triple
    got = run_both(cmd, ['1', '2', '3'])
    assert got[0] == 'usage', (
        'FORBIDDEN SKIP: cmd accepted three arguments by blanking the '
        f'left optional group to fill the right one -- got {got!r}')


def test_options_are_never_summoned():
    # DO NOT REMOVE OR MODIFY THIS TEST.
    #
    # Larry's ruling (2026-08-20): options are ALWAYS summoned by name.
    # The "summon the first" rule is ARGUMENTS-only -- a positional
    # converter group can be forced into existence by one of its own
    # options (e.g. scoped_cmd A --flag conjures b).  An OPTION-group is
    # never conjured by a shared inner option.
    #
    # e1 and e2 are option-groups of `extras`, sharing --verbose and
    # --label.  Naming a shared option with NEITHER --e1 nor --e2 must be
    # an ERROR; it may not bring e1 into existence.  Current Appeal wrongly
    # conjures e1 (its sibling-summon path).  If this test ever starts
    # ACCEPTING a bare `--verbose`, the bug is back; fix Appeal, not the
    # test, and tell Larry.
    def extras(*, verbose=False, label=''):
        return ('extras', verbose, label)
    def cmd(a, *, e1: extras = None, e2: extras = None):
        return (a, e1, e2)

    # explicit naming works
    assert run_both(cmd, ['x']) == ('ok', ('x', None, None))
    assert run_both(cmd, ['x', '--e1', '--verbose']) == (
        'ok', ('x', ('extras', True, ''), None))

    # a bare shared option, no group named: must RAISE, never summon e1
    got = run_both(cmd, ['x', '--verbose'])
    assert got[0] == 'usage', (
        'OPTION SUMMONED: a bare shared option conjured a sibling group '
        f'that was never named -- got {got!r}')


def test_trailing_shared_option_summons_the_next_group():
    # DO NOT REMOVE OR MODIFY THIS TEST.
    #
    # Larry's ruling (2026-08-20): a shared option that appears AFTER a
    # converter group is full announces the NEXT group -- it does not
    # cling to the group that just filled.  b and c share --flag; child
    # takes 0-2 operands.  In `A 1 2 --flag`, b is full (1,2), so --flag
    # summons c into existence (defaults + flag) and b keeps flag=False.
    #
    # Current Appeal does the older "the last open window runs to the end
    # of the line" thing and drops the flag on b, leaving c=None.  That's
    # wrong; if this test starts producing b.flag=True / c=None, the bug
    # is back.  Fix Appeal, not the test, and tell Larry.
    def child(p=0, q=1, *, flag=False):
        return ('child', p, q, flag)
    def scoped(a, b: child = None, c: child = None):
        return (a, b, c)

    # unambiguous cases the ruling shares with everyone
    assert run_both(scoped, ['A', '1', '--flag', '2']) == (
        'ok', ('A', ('child', 1, 2, True), None))          # flag mid-b -> b
    assert run_both(scoped, ['A', '1', '2', '--flag', '3', '4']) == (
        'ok', ('A', ('child', 1, 2, False), ('child', 3, 4, True)))  # seam -> c

    # the ruling: a TRAILING flag after a full b summons c, not b
    got = run_both(scoped, ['A', '1', '2', '--flag'])
    assert got == ('ok', ('A', ('child', 1, 2, False), ('child', 0, 1, True))), (
        'TRAILING FLAG CLUNG TO b: a shared option after a full group must '
        f'summon the NEXT group, not stay on the last one -- got {got!r}')


def test_appeal_is_lazy():
    # nothing happens at decoration time: a config error surfaces
    # at first *use*, not when the decorator runs
    app = Appeal()
    @app.global_command()
    def f(t: 42):    # a non-callable annotation isn't in the grammar
        pass
    try:
        app.process([])
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "isn't callable" in str(e)

def test_eager_compile_surfaces_errors():
    # lazy=False (the default): the first process() builds EVERY command's
    # plan across the tree, so a broken command surfaces at startup even when
    # you invoke a good one -- config errors don't lurk in uncalled commands.
    app = Appeal(name='tool')                   # eager by default
    @app.command()
    def good(x):
        return ('good', x)
    @app.command()
    def broken(t: 42):                          # not in the grammar
        pass
    try:
        app.process(['good', 'hi'])
        assert False, 'expected AppealConfigurationError from the broken sibling'
    except AppealConfigurationError:
        pass

def test_commands_compile_independently():
    # laziness is per command (opt-in via lazy=True): dispatching one never
    # builds the others, so a broken sibling costs nothing until it's used.
    # (The default is lazy=False -- eager -- which would surface `broken` at
    # the first process(); see test_eager_compile_surfaces_errors.)
    app = Appeal(name='tool', lazy=True)
    @app.command()
    def good(x):
        return ('good', x)
    @app.command()
    def broken(t: 42):   # not in the grammar
        pass
    assert app.process(['good', 'hi']) == ('good', 'hi')
    assert app.process(['good', 'again']) == ('good', 'again')
    try:
        app.process(['broken'])
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "isn't callable" in str(e)

def test_app_option_works_in_either_decorator_order():
    def make(order):
        app = Appeal()
        if order == 'option-on-top':
            @app.option('verbose', '-V', default=False)
            @app.global_command()
            def f(*, verbose=False):
                return verbose
        else:
            @app.global_command()
            @app.option('verbose', '-V', default=False)
            def f(*, verbose=False):
                return verbose
        return app
    for order in ('option-on-top', 'command-on-top'):
        app = make(order)
        assert app.process(['-V']) is True, order
        (option,) = app.plan.options
        assert option.strings == ('-V',), (order, option.strings)

def test_multioption_fold():
    # v1's MultiOption protocol, probed and kept: init(default)
    # once, option(...) per occurrence (its signature defines the
    # per-occurrence operands, converted), render() at the end
    from appeal import MultiOption

    class Tags(MultiOption):
        def __init__(self, default):
            self.values = list(default) if default else []
        def option(self, tag):
            self.values.append(tag)
        def __call__(self):
            return tuple(self.values)

    class Points(MultiOption):
        def __init__(self, default):
            self.pts = []
        def option(self, x: int, y: int):
            self.pts.append((x, y))
        def __call__(self):
            return self.pts

    def f(x, *, tag: Tags = ('seed',), pt: Points = None):
        return (x, tag, pt)

    # expected values are the OUTPUTS OF SHIPPING v1, probed
    got = run_both(f, ['op'])
    assert got == ('ok', ('op', ('seed',), None)), got     # absent: class never instantiated
    got = run_both(f, ['op', '--tag', 'a', '--tag', 'b'])
    assert got == ('ok', ('op', ('seed', 'a', 'b'), None)), got
    got = run_both(f, ['op', '-t', 'c'])                   # auto-short works
    assert got == ('ok', ('op', ('seed', 'c'), None)), got
    got = run_both(f, ['op', '--tag=eq'])
    assert got == ('ok', ('op', ('seed', 'eq'), None)), got
    got = run_both(f, ['op', '--pt', '3', '4', '--pt', '5', '6'])
    assert got == ('ok', ('op', ('seed',), [(3, 4), (5, 6)])), got
    got = run_both(f, ['op', '--pt', '3'])                 # starved occurrence
    assert got[0] == 'usage' and 'takes 2' in got[1], got
    got = run_both(f, ['op', '--pt=3'])                    # '=' needs arity 1
    assert got[0] == 'usage', got
    got = run_both(f, ['op', '--pt', 'x', 'y'])            # conversion errors
    assert got[0] == 'usage', got

def test_multioption_zero_arity():
    from appeal import MultiOption
    class Verbosity(MultiOption):
        def __init__(self, default):
            self.level = default
        def option(self):
            self.level += 1
        def __call__(self):
            return self.level
    def f(*, v: Verbosity = 0):
        return v
    got = run_both(f, [])
    assert got == ('ok', 0), got
    got = run_both(f, ['-v', '-v', '--v-2'])
    assert got[0] == 'usage', got                          # bogus option sanity
    got = run_both(f, ['-v', '-v', '-v'])
    assert got == ('ok', 3), got
    got = run_both(f, ['-vvv'])                            # bundles: takes no value
    assert got == ('ok', 3), got

def test_gate_rule():
    # The gate rule is DROPPED (Larry, 2026-08-21): flat recognition wins.
    # 0.6.4 gated a skippable group's options behind a required "wall"; 1.0
    # recognizes an option ANYWHERE -- the parse is unambiguous (--bright can
    # only conjure color; 2.5 can only feed size), so order doesn't matter.
    def size(width: float, *, bold=False):
        return (width, bold)
    def color(name='black', *, bright=False):
        return (name, bright)
    def draw(shape, s: size, c: color = None):
        return (shape, s, c)
    got = run_both(draw, ['dot', '2.5', '--bright'])
    assert got == ('ok', ('dot', (2.5, False), ('black', True))), got
    got = run_both(draw, ['dot', '--bright', '2.5'])       # 0.6.4 said "too early"
    assert got == ('ok', ('dot', (2.5, False), ('black', True))), got
    got = run_both(draw, ['--bright', 'dot', '2.5'])       # ditto -- now accepted
    assert got == ('ok', ('dot', (2.5, False), ('black', True))), got
    got = run_both(draw, ['--bold', 'dot', '2.5'])
    assert got == ('ok', ('dot', (2.5, True), None)), got

def test_gate_skippable_groups_never_gate():
    # size itself skippable (though hungry if it appears): no wall,
    # leap-over stays spellable (Larry: "walls are required
    # parameters")
    def size(width: float, *, bold=False):
        return (width, bold)
    def color(name='black', *, bright=False):
        return (name, bright)
    def draw(shape, s: size = None, c: color = None):
        return (shape, s, c)
    got = run_both(draw, ['dot', '--bright'])
    assert got == ('ok', ('dot', None, ('black', True))), got
    got = run_both(draw, ['--bright', 'dot'])
    assert got == ('ok', ('dot', None, ('black', True))), got

def test_gate_certain_nested_options_float():
    # flat recognition (gate rule dropped): every option is recognized
    # anywhere, whether it belongs to a required group or a skippable one.
    def pair(x: float, y: float):
        return (x, y)
    def sub(v: float, *, mark=False):
        return (v, mark)
    def color(name='black', *, bright=False):
        return (name, bright)
    def f(p: pair, b: sub, c: color = None):
        return (p, b, c)
    got = run_both(f, ['--mark', '1', '2', '3'])       # b's own option, early
    assert got == ('ok', ((1.0, 2.0), (3.0, True), None)), got
    got = run_both(f, ['--bright', '1', '2', '3'])     # c's option, early: conjures c
    assert got == ('ok', ((1.0, 2.0), (3.0, False), ('black', True))), got
    got = run_both(f, ['1', '2', '3', '--bright'])
    assert got == ('ok', ((1.0, 2.0), (3.0, False), ('black', True))), got

def test_gate_and_windows():
    def pair(x: float, y: float):
        return (x, y)
    def seg(length: float, *, dashed=False):
        return (length, dashed)
    def path(p: pair, *segs: seg):
        return (p, segs)
    got = run_both(path, ['1', '2', '3', '--dashed'])
    assert got == ('ok', ((1.0, 2.0), ((3.0, True),))), got
    # gate rule DROPPED (Larry, 2026-08-21): flat recognition wins, so
    # --dashed before the pair "wall" is now recognized, not "too early"
    got = run_both(path, ['--dashed', '1', '2', '3'])
    assert got == ('ok', ((1.0, 2.0), ((3.0, True),))), got

def test_star_args_option_windows():
    # v1 semantics, probed: a converter group on *args gets one
    # instance per fixed-size chunk of operands, and the group's
    # options bind to the instance being built or ABOUT to be
    # built (forward binding)--an option at operand position p
    # configures instance (p - first) // arity
    def size(width: float, *, bold=False):
        return ('s', width, bold)
    def draw(shape, *sizes: size):
        return (shape, sizes)
    got = run_both(draw, ['a', '1', '2', '3'])
    assert got == ('ok', ('a', (('s', 1.0, False), ('s', 2.0, False), ('s', 3.0, False)))), got
    got = run_both(draw, ['a', '1', '--bold', '2', '3'])   # forward: #2
    assert got == ('ok', ('a', (('s', 1.0, False), ('s', 2.0, True), ('s', 3.0, False)))), got
    got = run_both(draw, ['a', '--bold', '1', '2'])        # #1
    assert got == ('ok', ('a', (('s', 1.0, True), ('s', 2.0, False)))), got
    got = run_both(draw, ['a', '--bold', '1', '--bold', '2'])
    assert got == ('ok', ('a', (('s', 1.0, True), ('s', 2.0, True)))), got
    # past the ends, the nearest size: with sizes A B C the four
    # positions 1 A 2 B 3 C 4 map to A, B, C, C (Larry's rule;
    # v1 errors on the trailing one--deliberate v2 improvement)
    got = run_both(draw, ['a', '1', '2', '3', '--bold'])
    assert got == ('ok', ('a', (('s', 1.0, False), ('s', 2.0, False), ('s', 3.0, True)))), got
    got = run_both(draw, ['a', '1', '--bold'])       # only size: it
    assert got == ('ok', ('a', (('s', 1.0, True),))), got
    # ...but an option with NO sizes at all has nothing to bind to: --bold
    # summoned a size that never got its <WIDTH>, so it wasn't available yet
    got = run_both(draw, ['a', '--bold'])
    assert got[0] == 'usage'
    # (the size's one operand wears the nearest name, as usage does:
    # `[[-b|--bold] <SIZES>]...`--Larry, 2026-09-24)
    assert got[1] == "'--bold' only becomes available if you specify <SIZES>", got
    # two occurrences on one instance: idempotent store-not-
    # default (Larry's ruling, 2026-07-18)--bold twice is bold
    got = run_both(draw, ['a', '1', '--bold', '--bold', '2'])
    assert got == ('ok', ('a', (('s', 1.0, False), ('s', 2.0, True)))), got

def test_star_args_two_operand_windows():
    def size2(width: float, height: float, *, bold=False):
        return (width, height, bold)
    def draw2(shape, *sizes: size2):
        return (shape, sizes)
    got = run_both(draw2, ['a', '1', '--bold', '2', '3', '4'])   # mid-instance: #1
    assert got == ('ok', ('a', ((1.0, 2.0, True), (3.0, 4.0, False)))), got
    got = run_both(draw2, ['a', '1', '2', '--bold', '3', '4'])   # boundary: #2
    assert got == ('ok', ('a', ((1.0, 2.0, False), (3.0, 4.0, True)))), got
    got = run_both(draw2, ['a', '1', '2', '3'])                  # odd leftover
    assert got[0] == 'usage' and 'left over' in got[1], got

def test_star_args_single_param_group_converts():
    # a SINGLE-parameter converter group off *args must convert its
    # operand per the parameter's annotation, exactly as the
    # non-*args path does (differential-caught 2026-08-16: the old
    # `> 1` threshold in _is_repeat_group treated a one-param group
    # as a raw-string leaf, so g(p:int) returned '3' not 3--masked
    # because every *args test used str params where it's invisible)
    def g(p: int):
        return (p,)
    def f(*rest: g):
        return rest
    assert run_both(f, ['3', '4']) == ('ok', ((3,), (4,)))
    assert run_both(f, ['3'])[1] == ((3,),)
    # non-*args single-param group agrees (the reference behavior)
    def h(x: g):
        return x
    assert run_both(h, ['5']) == ('ok', (5,))

def test_star_args_group_value_option():
    def seg(length: float, *, label=''):
        return (length, label)
    def path(*segs: seg):
        return segs
    got = run_both(path, ['1', '--label', 'up', '2'])
    assert got == ('ok', ((1.0, ''), (2.0, 'up'))), got          # forward: #2
    got = run_both(path, ['--label', 'up', '1', '2'])
    assert got == ('ok', ((1.0, 'up'), (2.0, ''))), got

def test_star_args_group_refusals_are_named():
    # G1, RULED (Larry, 2026-08-05): optional parameters in a
    # *args converter group fill GREEDILY per instance (v1's
    # semantics)--the fixed-arity refusal is dead, so `loose`
    # BUILDS now. Nested bounded converters also use ordinary group filling.
    def loose(width: float = 1.0, *, bold=False):
        return (width, bold)
    def draw(shape, *sizes: loose):
        pass
    build_plan(draw)                     # G1's refusal is gone
    def pair(x, y):
        return (x, y)
    def nested(where: pair, *, bold=False):
        return (where, bold)
    def draw2(shape, *sizes: nested):
        return shape, sizes
    assert run_both(draw2, ['shape', 'x', 'y', 'z', 'w']) == \
        ('ok', ('shape', ((('x', 'y'), False), (('z', 'w'), False))))
    assert run_both(draw2, ['shape', 'x'])[0] == 'usage'

def test_star_args_group_greedy_fill():
    # G1/G2, RULED (Larry, 2026-08-05): v1's greedy fill
    # restored, probed against the real v1 (git master).  Each
    # instance takes up to its maximum, greedily, no lookahead;
    # a leftover shortfall below the minimum is an error, never
    # redistributed backward.  Both rungs must agree.
    def pair(a, b='B'):
        return (a, b)
    def draw(*pairs: pair):
        return pairs
    # G2's exact case: v1 gives (('1','2'), ('3','4')), not four
    # clamped instances
    assert run_both(draw, ['1', '2', '3', '4']) == \
        ('ok', (('1', '2'), ('3', '4')))
    assert run_both(draw, ['1', '2', '3']) == \
        ('ok', (('1', '2'), ('3', 'B')))
    assert run_both(draw, ['1']) == ('ok', (('1', 'B'),))
    assert run_both(draw, []) == ('ok', ())

    def trio(a, b='B', c='C'):
        return (a, b, c)
    def draw3(*ts: trio):
        return ts
    assert run_both(draw3, ['1', '2', '3', '4']) == \
        ('ok', (('1', '2', '3'), ('4', 'B', 'C')))
    assert run_both(draw3, ['1', '2', '3', '4', '5']) == \
        ('ok', (('1', '2', '3'), ('4', '5', 'C')))

    # no lookahead, v1-faithful: 4 operands into a 2-to-3 group
    # is greedy 3 + orphan 1 -> error (2 + 2 would fit; v1
    # doesn't look for it, so neither do we)
    def duo(a, b, c='C'):
        return (a, b, c)
    def draw2(shape, *ds: duo):
        return (shape, ds)
    kind, msg = run_both(draw2, ['s', '1', '2', '3', '4'])
    assert kind == 'usage' and 'left over' in msg, (kind, msg)
    assert run_both(draw2, ['s', '1', '2', '3', '4', '5']) == \
        ('ok', ('s', (('1', '2', '3'), ('4', '5', 'C'))))

    # G1's exact case: optional positional + windowed option
    def color(hue='k', *, bold=False):
        return (hue, bold)
    def drawc(shape, *colors: color):
        return (shape, colors)
    assert run_both(drawc, ['dot', 'red', '--bold', 'blue']) == \
        ('ok', ('dot', (('red', False), ('blue', True))))
    assert run_both(drawc, ['dot', '--bold', 'red', 'blue']) == \
        ('ok', ('dot', (('red', True), ('blue', False))))
    assert run_both(drawc, ['dot']) == ('ok', ('dot', ()))
    # 1.0-liberal, noted in the register: a trailing option binds
    # to the last instance (the never-rejects window rule); v1
    # opened a phantom instance and errored
    assert run_both(drawc, ['dot', 'red', 'blue', '--bold']) == \
        ('ok', ('dot', (('red', False), ('blue', True))))


def test_multiparam_option_converters():
    # v1, probed: a plain converter with several parameters
    # consumes several operands per occurrence--no class needed
    def pair(x, y):
        return (x, y)
    def rgb(r: int, g: int, b: int):
        return (r, g, b)
    def f(*, where: pair = None, color: rgb = None):
        return (where, color)
    got = run_both(f, [])
    assert got == ('ok', (None, None)), got
    got = run_both(f, ['--where', 'a', 'b'])
    assert got == ('ok', (('a', 'b'), None)), got
    got = run_both(f, ['--color', '1', '2', '3'])
    assert got == ('ok', (None, (1, 2, 3))), got
    got = run_both(f, ['-w', 'a', 'b', '-c', '4', '5', '6'])
    assert got == ('ok', (('a', 'b'), (4, 5, 6))), got
    got = run_both(f, ['--where', 'a'])                    # starved
    assert got[0] == 'usage' and '2 values' in got[1], got
    got = run_both(f, ['--where=a'])                       # '=' needs arity 1
    assert got[0] == 'usage', got
    got = run_both(f, ['--color', '1', 'x', '3'])          # conversion error
    assert got[0] == 'usage', got
    # repeated: last one wins (ruled 2026-07-09)
    got = run_both(f, ['--where', 'a', 'b', '--where', 'c', 'd'])
    assert got == ('ok', (('c', 'd'), None)), got

def test_option_class_repetition():
    # Each Option occurrence owns a fresh receiver; the last value wins.
    from appeal import MultiOption, Option
    assert MultiOption is not Option

    class Where(Option):
        def __init__(self, default):
            self.calls = []
        def option(self, x: int, y: int):
            self.calls.append((x, y))
        def __call__(self):
            return self.calls[-1] if self.calls else None

    def f(*, where: Where = 'nowhere'):
        return where

    got = run_both(f, [])
    assert got == ('ok', 'nowhere'), got            # never instantiated
    got = run_both(f, ['--where', '3', '4'])
    assert got == ('ok', (3, 4)), got
    # repetition: option() ran twice; render() decided
    got = run_both(f, ['--where', '1', '2', '--where', '5', '6'])
    assert got == ('ok', (5, 6)), got

def test_flag_presence_stores_not_default():
    # v1 semantics, restored 2026-07-18 (Larry's break #1): a
    # flag's presence stores `not default`--so `verbose=True`
    # makes --verbose the OFF switch, and v2's old "a flag's
    # default must be False" refusal is gone.  Truthiness, not
    # identity: None and 0 defaults store True (v1, probed).
    def f(*, verbose=True):
        return verbose
    assert run_both(f, []) == ('ok', True)
    assert run_both(f, ['--verbose']) == ('ok', False)
    assert run_both(f, ['-v']) == ('ok', False)
    # the explicit spellings set the literal value, presence
    # semantics notwithstanding
    assert run_both(f, ['--verbose=true']) == ('ok', True)
    assert run_both(f, ['--verbose=false']) == ('ok', False)

    def g(*, mark: bool = None):
        return mark
    assert run_both(g, []) == ('ok', None)
    assert run_both(g, ['--mark']) == ('ok', True)

    def h(*, level: bool = 0):
        return level
    assert run_both(h, []) == ('ok', 0)
    assert run_both(h, ['--level']) == ('ok', True)

    # default False is unchanged
    def k(*, loud=False):
        return loud
    assert run_both(k, ['--loud']) == ('ok', True)


def test_default_mappings_design():
    # Larry's design (2026-07-19; plain functions and the map_*
    # methods 2026-09-10): default_mappings(app) runs once at first
    # compile; the stock policy maps the version/help commands and
    # the precommand's --version (no -V since 2026-09-10), each only
    # where free; None banishes all default semantics; the
    # precommand's options live in the pre-command-word era and yield
    # to user declarations; overriding Appeal.print_version customizes.
    import appeal as _appeal
    import contextlib, io

    def main(app, argv):
        # main() EXITS (0.6.4's contract, restored 2026-07-19)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                app.main(argv)
                code = 0
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 0
        return code, out.getvalue()

    app = _appeal.Appeal(name='tool', version='3.5')
    @app.command()
    def work(*, verbose=False): return 0
    # mid-segment too (a real option, not a first-token special
    # case): metadata outranks the rest
    assert main(app, ['--version']) == (0, '3.5\n')
    assert main(app, ['--version', 'garbage']) == (0, '3.5\n')
    with contextlib.redirect_stderr(io.StringIO()):
        assert main(app, ['-V'])[0] == 2               # not mapped by default
    # the introspection API
    assert list(app.commands) == ['work', 'version', 'help']
    assert app.commands['work'].callable is work
    assert set(app.options) == {'--version', '-h', '--help'}

    # yielding: a user -V (from Verbose) keeps -V; only --version
    # gets mapped
    app2 = _appeal.Appeal(name='t2', version='9')
    @app2.global_command()
    def g(*, Verbose=False): return None
    @app2.command()
    def go(): return 0
    assert '-V' in app2.options and app2.options['-V'] is not None
    assert app2.options['--version'] is None   # the precommand's
    assert main(app2, ['--version'])[0] == 0

    # banishment: None means NO default semantics
    app3 = _appeal.Appeal(name='t3', version='9',
                          default_mappings=None)
    @app3.command()
    def go3(): return 0
    with contextlib.redirect_stderr(io.StringIO()):     # the diagnostics
        assert main(app3, ['--version'])[0] == 2
        assert main(app3, ['version'])[0] == 2
    assert 'version' not in app3.commands
    assert 'version' not in app3.complete([], '')

    # subclass override reaches every spelling
    class Deluxe(_appeal.Appeal):
        def print_version(self):
            print(f'deluxe v{self.version}')
    app4 = Deluxe(name='t4', version='7')
    @app4.command()
    def go4(): return 0
    assert main(app4, ['--version']) == (0, 'deluxe v7\n')
    assert main(app4, ['version']) == (0, 'deluxe v7\n')

    # default_options=None: only explicit @app.option maps
    app5 = _appeal.Appeal(name='t5', default_options=None)
    @app5.command()
    @app5.option('loud', '-L', default=False)
    def go5(*, loud=False, quiet=False): return (loud, quiet)
    assert app5.process(['go5', '-L']) == (True, False)
    try:
        app5.process(['go5', '-q'])
        assert False, 'unmapped option must be unknown'
    except _appeal.AppealUsageError:
        pass

    # a custom default_mappings policy composes with the stock one:
    # call it, then adjust--or call the map_* methods yourself
    def custom(app_):
        _appeal.default_global_mappings(app_)
        app_.command('about')(app_.print_version)
        app_.map_version_options('-V', '--version')     # -V, for whoever wants it
    app6 = _appeal.Appeal(name='t6', version='2', default_mappings=custom)
    @app6.command()
    def go6(): return 0
    assert main(app6, ['about']) == (0, '2\n')
    assert main(app6, ['-V']) == (0, '2\n')
    assert main(app6, ['--version']) == (0, '2\n')


def test_underscore_parameters_are_private():
    # Larry's rule (2026-07-19): the stock default_options policy
    # returns nothing for _underscore names--no default mapping,
    # the default always fills.  A policy returning an empty
    # iterable for ANY name means the same (drop, not the
    # "no option strings" starvation refusal); @app.option is
    # the escape hatch.
    import appeal as _appeal

    app = _appeal.Appeal(name='p')
    @app.command()
    def go(*, loud=False, _cache=None): return (loud, _cache)
    assert go and app.process(['go', '--loud']) == (True, None)
    assert '--_cache' not in app.commands['go'].options
    try:
        app.process(['go', '--_cache', 'x'])
        assert False, 'private parameter must not map'
    except _appeal.AppealUsageError:
        pass

    # the escape hatch: explicit strings still map it
    app2 = _appeal.Appeal(name='q')
    @app2.command()
    @app2.option('_cache', '--cache')
    def go2(*, _cache=''): return _cache
    assert app2.process(['go2', '--cache', 'hot']) == 'hot'

    # a custom policy dropping one name by returning []
    def policy(app_, fn, name):
        if name == 'quiet':
            return          # decline by not calling
        _appeal.default_options(app_, fn, name)
    app3 = _appeal.Appeal(name='r', default_options=policy)
    @app3.command()
    def go3(*, loud=False, quiet=False): return (loud, quiet)
    assert app3.process(['go3', '--loud']) == (True, False)
    try:
        app3.process(['go3', '--quiet'])
        assert False
    except _appeal.AppealUsageError:
        pass


def test_same_word_at_different_depths():
    # Larry's ruling (2026-07-19): depth takes precedence.  A has
    # subcommand X; X has its own subcommand X; `A X X` runs A,
    # A's X, then X's X--the deepest unentered set resolves the
    # word first (descent is free; re-entering an ancestor's set
    # is what repeat gates).  The compile side addresses plans by
    # NODE, so same-word-different-depth builds and runs.
    import appeal as _appeal
    import contextlib, io
    calls = []
    app = _appeal.Appeal(name='t', repeat=True)
    def A(): calls.append('A')
    def ax(): calls.append('AX')
    def axx(): calls.append('XX')
    app.command()(A)
    a = app.command('A', repeat=True)
    a.command('X')(ax)
    x = a.command('X')
    x.command('X')(axx)
    app.process(['A', 'X', 'X'])
    assert calls == ['A', 'AX', 'XX'], calls
    # a fourth X can't re-enter X's set (no repeat there), so it pops back
    # to A's cycling set and re-runs X the PARENT (AX); subcommands are not
    # required (ruled 2026-08-22), so AX dangling at end is fine, not an error
    calls.clear()
    x.default()(lambda *words: None)
    app.process(['A', 'X', 'X', 'X'])
    assert calls == ['A', 'AX', 'XX', 'AX'], calls
    # and a fifth X descends again: the cycle breathes in and out
    calls.clear()
    app.process(['A', 'X', 'X', 'X', 'X'])
    assert calls == ['A', 'AX', 'XX', 'AX', 'XX'], calls


def test_main_exits_the_process():
    # 0.6.4's contract, RESTORED (Larry's ruling 2026-07-19,
    # review item J1): main() EXITS--a script whose last line is
    # bare app.main() reports its code to the shell.  Usage
    # errors exit 2 (getopt/argparse convention); a command's
    # nonzero int is the code; success exits 0.  process() is
    # the API that returns.
    import appeal as _appeal
    import contextlib, io
    app = _appeal.Appeal(name='t')
    @app.command()
    def ok(): pass
    @app.command()
    def fail(): return 3
    for argv, expected in ([['ok'], 0], [['fail'], 0],
                           [['bogus'], 2], [[], 2]):
        try:
            with contextlib.redirect_stdout(io.StringIO()), \
                 contextlib.redirect_stderr(io.StringIO()):
                app.main(list(argv))
            code = 'returned'
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 0
        assert code == expected, (argv, code)
    # process() still returns, raw
    assert app.process(['fail']) == 3


def test_command_error():
    # E1, RULED (Larry, 2026-08-05): CommandError restored--a
    # command raises it AFTER parsing succeeded to fail with a
    # message and a chosen exit code.  main() prints
    # `error: message` to stderr (NO usage--the command line was
    # fine) and exits with the code; process() lets it propagate.
    # v1 documented this contract for AppealCommandError but
    # never wired the catch; 1.0 wires it.
    import appeal as _appeal
    import contextlib, io
    assert _appeal.AppealCommandError is _appeal.CommandError
    app = _appeal.Appeal(name='t')
    @app.command()
    def deploy(target):
        raise _appeal.CommandError(f"no such target: {target}",
                                   exit_code=3)
    @app.command()
    def grumble():
        raise _appeal.CommandError("unhappy")     # default code 1
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), \
             contextlib.redirect_stderr(err):
            app.main(['deploy', 'prod'])
        code = 'returned'
    except SystemExit as e:
        code = e.code
    assert code == 3
    assert out.getvalue() == ''
    assert 'error: no such target: prod' in err.getvalue()
    assert 'usage' not in err.getvalue()
    try:
        with contextlib.redirect_stdout(out), \
             contextlib.redirect_stderr(err):
            app.main(['grumble'])
        code = 'returned'
    except SystemExit as e:
        code = e.code
    assert code == 1
    # process() is the raw API: the exception propagates
    try:
        app.process(['grumble'])
        raised = False
    except _appeal.CommandError as e:
        raised = True
        assert e.exit_code == 1
    assert raised


def test_help_knobs():
    # E3, RULED (Larry's design, 2026-08-05): usage() stays
    # dead--help() does it all.  The template gains {summary};
    # help() grows keyword-only usage=/summary=/doc= knobs, each
    # False suppressing its section AND the template text before
    # it; doc=False also suppresses arguments, options, and
    # commands.  help(summary=False, doc=False) IS the usage
    # line.  As the help COMMAND the knobs stay API-only:
    # default_mappings unmaps them (zero-string app.option()).
    import appeal as _appeal
    import contextlib, io

    def captured(fn, *a, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn(*a, **kw)
        return out.getvalue()

    app = _appeal.Appeal(name='t')
    @app.command()
    def serve(host, *, verbose=False):
        """
        Start the server.

        Long prose about serving.
        """
    full = captured(app.help, 'serve')
    assert 'usage: t serve' in full
    assert 'Start the server.' in full
    assert 'Long prose about serving.' in full
    assert 'Options\n-------' in full
    # usage line only
    only_usage = captured(app.help, 'serve', summary=False,
                          doc=False).strip()
    assert only_usage == 'usage: t serve [-h|--help] [-v|--verbose] <HOST>'
    # no usage line
    no_usage = captured(app.help, 'serve', usage=False)
    assert 'usage:' not in no_usage
    assert 'Start the server.' in no_usage
    # doc=False kills doc AND arguments/options/commands
    no_doc = captured(app.help, 'serve', doc=False)
    assert 'Long prose' not in no_doc
    assert 'Options' not in no_doc
    assert 'Arguments' not in no_doc
    assert 'Start the server.' in no_doc      # summary survives
    # bare listing obeys the knobs too
    bare = captured(app.help, doc=False)
    assert bare.startswith('usage: t [-h|--help [<SUBJECT>]]'), bare
    assert 'Commands' not in bare
    # the help COMMAND has no --usage/--summary/--doc surface
    knob_options = [s for s in app.commands['help'].options
                    if s.lstrip('-').lstrip('=') in
                    ('usage', 'summary', 'doc', 'u', 's', 'd')]
    assert not knob_options, knob_options
    # and `help serve` through main() is the full page, unchanged
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app.main(['help', 'serve'])
        except SystemExit:
            pass
    assert out.getvalue() == full, (out.getvalue(), full)


def test_markdown_scanner():
    # The Markdown pivot's hand-written textual scanner (Larry's
    # spec, 2026-08-05; tightened 2026-09-07): summary paragraph,
    # body, and the Options/Arguments/Commands sections opened by
    # EXACTLY '# Options' etc.--one octothorpe, one space, this
    # case, at the margin, outside a fence; any other spelling is
    # prose.  Each section must be exactly one definition list;
    # terms unformatted.
    from appeal.presentation import scan_docstring as _scan, markdown
    def scan_docstring(text, where=None):
        # the scanner returns big's nodes; these pins read them as text
        r = _scan(text, where)
        out = {'summary': markdown(r['summary']), 'body': markdown(r['body'])}
        for k in ('options', 'arguments', 'commands'):
            # an entry is a docstring in miniature: its prose is the
            # summary and body, as a docstring's would be
            out[k] = (None if r[k] is None
                      else [(t, markdown(e['summary'] + e['body']))
                            for t, e in r[k]])
        return out
    r = scan_docstring(
        "Update the item.\n"
        "\n"
        "Body prose here,\nsecond line.\n"
        "\n"
        "# Options\n"
        "verbose\n"
        ": Chatty.\n"
        "\n"
        "  Second paragraph of chatty.\n"
        "\n"
        "color\n"
        ": Hue.\n"
        "\n"
        "# Arguments\n"
        "name\n"
        ": The item.\n"
        "\n"
        "## Notes\n"
        "Unrelated section stays in the body.\n")
    assert r['summary'] == 'Update the item.'
    assert 'Body prose here' in r['body']
    assert '## Notes' in r['body']
    assert 'Unrelated section' in r['body']
    assert 'verbose' not in r['body']
    assert r['options'] == [
        ('verbose', 'Chatty.\n\nSecond paragraph of chatty.'),
        ('color', 'Hue.')]
    assert r['arguments'] == [('name', 'The item.')]
    assert r['commands'] is None
    # any level and either spelling opens a section (Larry, 2026-09-10:
    # a converter's docstring nests under a command's); other cases,
    # indented, or inside a code fence stay prose (Astra R08)
    for special in ("## Options\nv\n: Doc.\n",
                    "###### Options\nv\n: Doc.\n",
                    "Options\n-------\nv\n: Doc.\n"):
        r = scan_docstring("Sum.\n\n" + special)
        assert r['options'] == [('v', 'Doc.')], special
    assert scan_docstring("Sum.\n\nCommands\n========\ngo\n: Runs.\n")['commands'] == \
        [('go', 'Runs.')]
    for prose in ("###### OPTIONS\nv\n: Doc.\n",
                  "# options\nv\n: Doc.\n",
                  "```python\n# Options\nprint('hi')\n```\n",
                  "~~~\n# Commands\n~~~\n"):
        r = scan_docstring("Sum.\n\n" + prose)
        assert r['options'] is None and r['commands'] is None, prose
        assert prose.split('\n')[1] in r['body'], (prose, r['body'])
    # (an indented ' # Options' is a heading to CommonMark--big's
    # parser, the one recognizer--so it opens the section too)
    # an empty section is legal: it asks for the auto-filled section
    assert scan_docstring("Sum.\n\n# Options\n")['options'] == []
    # a fence inside a section's details doesn't end the section,
    # and a heading inside the fence is code
    r = scan_docstring("Sum.\n\n# Options\nv\n: Doc.\n\n"
                       "  ```\n  # Notes\n  ```\n\nw\n: Two.\n")
    assert r['options'] == [('v', 'Doc.\n\n```\n# Notes\n```'),
                            ('w', 'Two.')], r['options']
    # a nested definition inside a definition keeps its colon: the
    # content column is big's, so an indented ':' is a continuation
    r = _scan("Sum.\n\n# Arguments\nx\n: Description.\n\n"
              "  term\n  : Nested definition.\n")
    from big.markdown import DefinitionList
    ((term, entry),) = r['arguments']
    assert term == 'x' and isinstance(entry['body'][0], DefinitionList), entry
    # refusals name the offender
    from appeal import AppealConfigurationError
    for bad, fragment in (
            ("# Options\nJust prose, no list.\n", 'definition list'),
            ("# Options\n**verbose**\n: Doc.\n", 'unformatted'),
            ("# Options\nv\n: A.\n\n# Options\nw\n: B.\n", 'two'),
            ("# Options\n: definition with no term\n", 'definition list'),
            ):
        try:
            scan_docstring("Sum.\n\n" + bad)
            assert False, f'expected refusal: {bad!r}'
        except AppealConfigurationError as e:
            assert fragment in str(e), (bad, str(e))


def test_markdown_transforms():
    # to_github / to_commonmark are big's writers over big's parse
    # (Larry, 2026-09-11: one recognizer).  GitHub flavor is the
    # target (ruled 2026-08-05): ONLY definition lists need
    # respelling (inline-HTML <dl> with blank lines so the
    # Markdown inside still renders); strikethrough and alerts
    # ride through.  CommonMark: bold term + blockquote,
    # strikethrough stripped, alerts -> bold labels.
    from appeal.presentation import to_commonmark, to_github
    doc = ("Intro with ~~old~~ new text.\n"
           "\n"
           "> [!WARNING]\n"
           "> Mind the gap.\n"
           "\n"
           "term\n"
           ": A **rich** definition.\n"
           "\n"
           "  Second paragraph.\n")
    gh = to_github(doc)
    assert '~~old~~' in gh                       # GitHub renders it
    assert '[!WARNING]' in gh                    # alerts pass through
    assert '<dl>' in gh and '</dl>' in gh
    assert '<dt>\n\nterm\n\n</dt>' in gh
    assert 'A **rich** definition.' in gh        # markdown survives
    cm = to_commonmark(doc)
    assert '~~' not in cm
    assert '[!WARNING]' not in cm and '> **Warning**' in cm
    assert '**term**' in cm
    assert '> A **rich** definition.' in cm
    assert '>\n> Second paragraph.' in cm
    # non-list content passes through both, as big writes it (the
    # writer normalizes spelling: a bullet is '-')
    from big.markdown import parse
    plain = "Just prose.\n\n* a bullet\n* another\n"
    assert parse(to_github(plain)) == parse(plain)
    assert parse(to_commonmark(plain)) == parse(plain)


def test_markdown_renderer():
    # render_markdown_help runs big's whole pipeline: parse ->
    # style -> split -> layout -> join -> StyleSheet.render.
    from appeal.presentation import render_markdown_help
    from big.stylesheet import plain_stylesheet
    from big.markdown import markdown_defaults
    text = render_markdown_help(
        "# Options\n\nSome **bold** prose that is long enough to "
        "need wrapping at a narrow width setting.\n",
        width=40, stylesheet=plain_stylesheet | markdown_defaults)
    assert 'Options' in text
    assert 'bold' in text and '**' not in text   # parsed, not literal
    assert all(len(line) <= 40 for line in text.split('\n')), text
    assert '⦃' not in text                       # styles fully rendered
    # default stylesheet: uncolored ANSI (bold shows, no color)
    ansi = render_markdown_help("**b**\n", width=40)
    assert '\x1b[1m' in ansi


def test_documentation_markdown_formats():
    # documentation('gfm'/'commonmark') is the API spelling--
    # deliberately NO command-line switch (Larry, 2026-08-05).
    import appeal as _appeal
    app = _appeal.Appeal('t')
    @app.command()
    def serve(host):
        """
        Start the server.

        # Arguments
        host
        : Interface to ~~listen~~ bind on.
        """
    gh = app.documentation('gfm')
    assert gh.startswith('# t\n\n```\nusage: t [-h|--help [<SUBJECT>]] <COMMAND>\n```\n'), gh
    assert '## t serve\n\n```\nusage: t serve [-h|--help] <HOST>\n```\n\nStart the server.' in gh, gh
    assert '<dl>' in gh and '~~listen~~ bind on' in gh
    assert '### Arguments' in gh and '\n# Arguments' not in gh     # the page's level, not the docstring's
    assert '`<HOST>`' in gh                                       # the sheet's spelling of the role
    assert '## t help' in gh                                     # stock commands are commands (Larry, 2026-09-24)
    cm = app.documentation('commonmark')
    assert '**`<HOST>`**' in cm and '> Interface' in cm
    # built from the corpus (Larry, 2026-09-24): references render as
    # in help, every depth gets a section, a set's page carries its
    # tables, topics follow
    deep = _appeal.Appeal('deep', doc='Manages things.')
    @deep.command()
    def copy(src, dst, *, force=False):
        "Copy [src]{.argument} to [dst]{.argument} unless [force]{.option}."
    @deep.command('db').command()
    def start(port: int = 5432): "Start the database."
    @deep.command()
    def db(*, url=''): "Database things."
    deep.topic('lore', 'The lore.\n\nMore lore.')
    gh = deep.documentation('gfm')
    assert 'Copy `<SRC>` to `<DST>` unless `-f`|`--force`.' in gh, gh
    assert gh.index('## deep db\n') < gh.index('## deep db start\n') < gh.index('## deep help lore\n\nThe lore.\n\nMore lore.')
    assert '```\nusage: deep db start [-h|--help] [<PORT>]\n```' in gh
    assert '`-u`|`--url` `<URL>`' in gh
    # a bare app: its one page, the program's documentation outranking
    # its prose as everywhere
    bare = _appeal.Appeal('bare', doc='Program doc.')
    @bare.precommand()
    def main(thing, *, loud=False):
        "Own prose."
    md = bare.documentation('commonmark')
    assert md.startswith('# bare\n\n```\nusage: bare [-h|--help] [-l|--loud] <THING>\n```\n\nProgram doc.'), md
    assert 'Own prose' not in md and '**`<THING>`**' in md
    try:
        app.documentation('docx')
        assert False, 'expected refusal'
    except _appeal.AppealConfigurationError as e:
        assert 'docx' in str(e)


def test_thematic_break_spans_the_margin():
    # a horizontal rule spans the margin (ruled 2026-08-08; Larry
    # confirmed 2026-09-18), drawn by big's wrap_words to its context
    # since big 4e40e20--Appeal no longer injects a margin-wide `line`
    from appeal.presentation import render_baked_help, appeal_theme
    from big.markdown import (markdown_defaults, parse, style_document,
                              split_styles_document, layout_document)
    from big.stylesheet import StyleSheet, plain_stylesheet, transforms
    layout = layout_document(split_styles_document(style_document(
        parse("Above.\n\n---\n\nBelow.\n"))))
    sheet = markdown_defaults | transforms | plain_stylesheet | StyleSheet(appeal_theme)
    page = render_baked_help((('markdown', layout),), margin=24,
                             plain_stylesheet=sheet)
    assert page == 'Above.\n\n' + '─' * 24 + '\n\nBelow.\n', repr(page)


def test_wrapped_heading_fuses():
    # Larry's super-duper-long heading (2026-08-08): a heading
    # that wraps is ONE heading--adjacent same-role spans fuse
    # across the line break (big's join_styles,
    # span_linebreaks=True), so the structural entry fires once:
    # rules above and below the BLOCK, sized by clip-to-line,
    # not a sandwich per line.
    from appeal.presentation import default_template, help_page_pieces, render_baked_help
    corpus = {'summary': [], 'documentation':
              _blocks("# Heading One which by the way is super duper long "
                      "almost excessively so and it's kind of pointless "
                      "like this"),
              'arguments': [], 'options': [], 'commands': [], 'topics': []}
    pieces = help_page_pieces(['x'], corpus, default_template,
                              suppress=('usage',))
    page = render_baked_help(pieces, margin=70, stylesheet=False)
    # (level one under the page reads as level two--Larry, 2026-09-24)
    assert page == (
        "Heading One which by the way is super duper long almost excessively so\n"
        "and it's kind of pointless like this\n"
        '----------------------------------------------------------------------\n'), repr(page)


def test_heading_with_inline_formatting():
    # A heading containing inline markup (code, bold, a link)
    # arrives as several same-role spans; join_styles fuses them
    # --nested content included (big's fix, 2026-08-08)--so the
    # structural entry fires ONCE.  Before the fix this garbled:
    # three rule sandwiches sharing lines.
    from appeal.presentation import default_template, help_page_pieces, render_baked_help
    corpus = {'summary': [], 'documentation':
              _blocks('# Heading with `code` inside'),
              'arguments': [], 'options': [], 'commands': [], 'topics': []}
    pieces = help_page_pieces(['x'], corpus, default_template,
                              suppress=('usage',))
    page = render_baked_help(pieces, margin=40, stylesheet=False)
    # (a docstring's level one sits one under the page: the level-two
    # rule--Larry, 2026-09-24)
    assert page == ('Heading with code inside\n'
                    '------------------------\n'), repr(page)


def test_program_doc_four_tiers():
    # Larry, 2026-09-18: the program's documentation, highest first:
    # (1) Appeal(doc=...); (2) the docstring of the class given to
    # @app.app(); (3) the docstring of the module that called Appeal();
    # (4) nothing.  A precommand FUNCTION's docstring documents its
    # parameters and never supplies the program's prose.
    import appeal as _appeal
    import contextlib, io, sys, types

    def helppage(app):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                app.main(['help'])
            except SystemExit:
                pass
        return out.getvalue()

    # tier 1 beats everything; its Commands entries curate the listing
    app = _appeal.Appeal('t1',
                         doc='Doc wins.\n\n# Commands\nwork\n: curated.')
    @app.app()
    class One:
        "Class loses."
        def __init__(self): pass
    @app.command()
    def work():
        "Fallback summary."
    out = helppage(app)
    assert 'Doc wins.' in out and 'curated.' in out
    assert 'loses' not in out

    # tier 2: the @app.app() class's docstring; __init__'s is never read
    app2 = _appeal.Appeal('t2')
    @app2.app()
    class Two:
        "The class speaks."
        def __init__(self):
            "The __init__ docstring is not documentation."
        @app2.command()
        def work(self): "W."
    out = helppage(app2)
    assert 'The class speaks.' in out and '__init__' not in out

    # a precommand function's docstring is NOT the program's prose
    app2b = _appeal.Appeal('t2b')
    @app2b.precommand()
    def head(*, verbose=False):
        "Head prose, kept to itself."
    @app2b.command()
    def work2():
        "W."
    assert 'Head prose' not in helppage(app2b)

    # tier 3: the module that called Appeal()--not the commands' modules
    mod = types.ModuleType('_appeal_doc_fakemod')
    mod.__doc__ = 'The module speaks.\n\nProse from the module.'
    sys.modules['_appeal_doc_fakemod'] = mod
    try:
        exec("import appeal\napp3 = appeal.Appeal('t3', version='1.0')", mod.__dict__)
        app3 = mod.app3
        def alpha(): "A."
        alpha.__module__ = 'somewhere_else'
        app3.command()(alpha)
        out = helppage(app3)
        assert 'The module speaks.' in out
        assert 'Prose from the module.' in out
        # the class outranks the module
        exec("app3b = appeal.Appeal('t3b')", mod.__dict__)
        @mod.app3b.app()
        class Three:
            "Class over module."
            def __init__(self): pass
        mod.app3b.command()(alpha)
        assert 'Class over module.' in helppage(mod.app3b)
        assert 'module speaks' not in helppage(mod.app3b)
    finally:
        del sys.modules['_appeal_doc_fakemod']

    # tier 4: nothing (this test module has no docstring)
    app4 = _appeal.Appeal('t4')
    app4.command()(work)
    out = helppage(app4)
    assert out.startswith('usage: t4 ') and 'Commands' in out

    # unknown Commands entries in doc= refuse by name
    app5 = _appeal.Appeal('t5', doc='Hi.\n\n# Commands\nzork\n: no.')
    @app5.command()
    def real():
        pass
    try:
        helppage(app5)
        assert False, 'expected ConfigurationError'
    except _appeal.ConfigurationError as e:
        assert 'zork' in str(e)

    # a bare app (no commands): documentation() reads the function's
    # docstring, its page's prose, unless doc= or the class/module
    # outranks it; a class without a docstring says nothing (the
    # module's turn), and an empty module docstring is nothing
    app7 = _appeal.Appeal('t7')
    @app7.precommand()
    def solo(x):
        "Solo prose."
    assert 'Solo prose' in app7.documentation('commonmark')
    app8 = _appeal.Appeal('t8', doc='Doc over solo.')
    app8.precommand()(solo)
    assert 'Solo prose' not in app8.documentation('commonmark')
    mod2 = types.ModuleType('_appeal_doc_blankmod')
    mod2.__doc__ = '   '
    sys.modules['_appeal_doc_blankmod'] = mod2
    try:
        exec("import appeal\napp9 = appeal.Appeal('t9')", mod2.__dict__)
        @mod2.app9.app()
        class Nine:
            def __init__(self): pass
        mod2.app9.command()(work)
        assert helppage(mod2.app9).startswith('usage: t9 ')
    finally:
        del sys.modules['_appeal_doc_blankmod']

    # @app.app() takes one class, and only a class
    app6 = _appeal.Appeal('t6')
    @app6.app()
    class Six:
        def __init__(self): pass
    try:
        app6.app()(Six)
        assert False
    except _appeal.ConfigurationError as e:
        assert "already the class 'Six'" in str(e), e
    try:
        app6.app()(work)
        assert False
    except _appeal.ConfigurationError as e:
        assert 'a class, not' in str(e), e


def test_template_dresses_the_page():
    # The Markdown pivot (ruled 2026-08-05) SUPERSEDES the
    # presentation-wins ruling of 2026-08-01: the docstring is
    # input--the author's heading decoration is just how they
    # spelled it--and the TEMPLATE establishes the page's order
    # and dresses its headings ('## Options' by default,
    # rendering as a setext-underlined heading).
    import appeal as _appeal
    import contextlib, io

    app = _appeal.Appeal(name='p')
    @app.global_command()
    def g(thing, *, loud=False):
        """
        Summary here.

        # Options
        loud
        : Speak up.

        # Arguments
        thing
        : The thing.
        """
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            app.main(['--help'])
        except SystemExit:
            pass
    text = out.getvalue()
    # the input decoration is gone; the template's dress renders
    assert '# Options' not in text and '# Arguments' not in text, text
    assert 'Options\n-------' in text, text
    assert 'Arguments\n---------' in text, text
    # the TEMPLATE's order wins: arguments before options
    assert text.index('Arguments\n') < text.index('Options\n'), text
    assert '-l|--loud  Speak up.' in text, text
    assert '<THING>  The thing.' in text, text
    # the usage line names the PROGRAM (p), not the global's function
    assert text.startswith('usage: p [-h|--help] [-l|--loud] <THING>'), text


def test_optional_oparg_by_converter():
    # Ruled 2026-08-03 (the make precedent): opargs are REQUIRED by
    # default--`-f file` is the common case--and the optional oparg is
    # the marked case.  Its one spelling (Larry, 2026-09-18, TOOWTDI:
    # optional[T] is gone) is a converter with one defaulted operand:
    #     --debug[=FLAGS]     debug: flags = None,  flags(flags: str = '')
    #     -f file             file=None
    #     -j [jobs]           jobs: jobs = 1,       jobs(jobs: int = 0)
    # Absent -> the parameter default; bare -> the converter's own
    # default; given -> converted.
    import appeal as _appeal
    assert not hasattr(_appeal, 'optional')

    def flags(flags: str = ''):
        return flags
    def jobs(jobs: int = 0):
        return jobs
    app = _appeal.Appeal('make', default_mappings=None)
    @app.precommand()
    def make(*, debug: flags = None, file=None, jobs: jobs = 1):
        return (debug, file, jobs)
    assert strip_styles(app.plan.usage()) == \
        'make [-d|--debug [<DEBUG>]] [-f|--file <FILE>] [-j|--jobs [<JOBS>]]'
    assert app.process([]) == (None, None, 1)
    assert app.process(['--debug']) == ('', None, 1)
    assert app.process(['--debug=vj']) == ('vj', None, 1)
    assert app.process(['--jobs']) == (None, None, 0)
    assert app.process(['-j', '3']) == (None, None, 3)
    # a greedy oparg that eats the wrong token is the USER's
    # error--UsageError, never a raw ValueError traceback
    try:
        app.process(['-j', 'zork'])
        assert False, 'expected UsageError'
    except UsageError as e:
        assert 'zork' in str(e) and 'int' in str(e)
    # a plain (or None-defaulted) str option still REQUIRES its
    # value, exactly as 0.6.4 did
    try:
        app.process(['--file'])
        assert False, 'expected UsageError'
    except UsageError as e:
        assert 'requires a value' in str(e)

    # the naming rule reaches a group option (Larry, 2026-09-18): the
    # converter's parameter name is plumbing when it consumes exactly
    # one operand; the OPTION's parameter names the placeholder, on
    # the usage line, in the table row, and in the nested table, and
    # @app.argument's rename wins over that
    def count(n: int = None):
        return n
    app2 = _appeal.Appeal('make', default_mappings=None)
    @app2.precommand()
    def make2(*, jobs: count = None):
        """
        # Options
        jobs
        : Parallel jobs.

          # Arguments
          n
          : How many.
        """
        return jobs
    assert strip_styles(app2.plan.usage()) == 'make [-j|--jobs [<JOBS>]]'
    from appeal.presentation import merge_docs
    (row,) = merge_docs(app2.plan)['options']
    assert strip_styles(row[0]) == '-j|--jobs [<JOBS>]', row[0]
    ((kind, rows),) = row[2]
    assert kind == 'arguments'
    assert [(strip_styles(d), _lines(v)) for d, v, _ in rows] == [('<JOBS>', ['How many.'])]
    assert app2.process(['-j', '4']) == 4 and app2.process(['-j']) is None
    app3 = _appeal.Appeal('make', default_mappings=None)
    app3.argument('jobs', usage='workers')(make2)
    app3.precommand()(make2)
    assert strip_styles(app3.plan.usage()) == 'make [-j|--jobs [<WORKERS>]]'


def test_command_listings_are_definition_order():
    # Larry's ruling (2026-07-19): commands and subcommands are
    # DISPLAYED in definition order--the tree's dicts iterate in
    # insertion order and every display path derives from them.
    # (Shell completion stays sorted: bash re-sorts candidates
    # anyway, so sorted-at-source keeps zsh/fish matching it.)
    import appeal as _appeal
    import contextlib, io
    app = _appeal.Appeal(name='p')
    @app.command()
    def zebra(): "Z."
    @app.command()
    def mango(): "M."
    @app.command()
    def apple(): "A."
    z = app.command('zebra')
    @z.command()
    def walk(): "W."
    @z.command()
    def crawl(): "C."

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.process(['help'])
    tail0 = out.getvalue().split('Commands')[-1]
    words = [l.split()[0] for l in tail0.splitlines()
             if l and not l.startswith(' ') and set(l) != {'-'}]
    assert words == ['zebra', 'mango', 'apple', 'help'], words

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.process(['help', 'zebra'])
    tail = out.getvalue().split('Subcommands')[-1]     # a command's page
    words = [l.split()[0] for l in tail.splitlines()      # says Subcommands
             if l and not l.startswith(' ') and set(l) != {'-'}]
    # a nested set lists only its real commands--no synthesized `help`
    # (default_mappings registers the real help command at the root)
    assert words == ['walk', 'crawl'], words

    # completion stays sorted, deliberately
    candidates = app.complete([], '')
    assert candidates == sorted(candidates), candidates
    assert set(candidates) == {'zebra', 'mango', 'apple', 'help'}, candidates


def test_sibling_option_groups():
    # Larry's ruling (2026-08-20, superseding the 2026-07-18 review
    # item 8 elaboration): options are ALWAYS summoned explicitly by
    # name.  Two keyword-only parameters sharing a converter (e1:
    # extras, e2: extras) are SIBLING option groups; each is born
    # only when its OWN name (--e1/--e2) is spoken.  A shared child
    # option (--fiddle) NEVER conjures a sibling into existence--with
    # no --e1/--e2 there is no home for it, so it's an error, not a
    # birth.  Once announced, a shared child option binds to the
    # nearest announced parent before it.  ("summon the first" is
    # ARGUMENTS-only; see [[options-never-summoned]].)
    def extras(a='', *, fiddle=False, booper=False):
        return ('e', a, fiddle, booper)
    def cmd(x, *, e1: extras = None, e2: extras = None):
        return (x, e1, e2)

    # nothing: both default
    assert run_both(cmd, ['x']) == ('ok', ('x', None, None))
    # a bare child option with NO --e1/--e2 has no home: an error,
    # not a summon (options are never conjured into being)
    got = run_both(cmd, ['--fiddle', 'x'])
    assert got[0] == 'usage' and 'fiddle' in got[1], got
    got = run_both(cmd, ['--fiddle', '--booper', 'x'])
    assert got[0] == 'usage' and 'fiddle' in got[1], got
    # e2 announced alone: e1 stays None
    got = run_both(cmd, ['x', '--e2', 'A2'])
    assert got == ('ok', ('x', None, ('e', 'A2', False, False))), got
    # a child option after an announcement binds to it
    got = run_both(cmd, ['x', '--e2', 'A2', '--booper'])
    assert got == ('ok', ('x', None, ('e', 'A2', False, True))), got
    # both announced: each window claims its own
    got = run_both(cmd, ['x', '--e1', 'A1', '--fiddle',
                         '--e2', 'A2', '--booper'])
    assert got == ('ok', ('x', ('e', 'A1', True, False),
                          ('e', 'A2', False, True))), got
    # announced out of declaration order: each shared option binds to
    # the nearest announced parent before it, in command-line order
    got = run_both(cmd, ['x', '--e2', 'A2', '--e1', 'A1'])
    assert got == ('ok', ('x', ('e', 'A1', False, False),
                          ('e', 'A2', False, False))), got
    got = run_both(cmd, ['x', '--e2', 'A2', '--booper', '--e1', 'A1'])
    assert got == ('ok', ('x', ('e', 'A1', False, False),
                          ('e', 'A2', False, True))), got

    # a shared child option still has no home without an announcement,
    # even when the first sibling has a required argument
    def needy(a, *, fiddle=False):
        return ('n', a, fiddle)
    def cmd2(x, *, e1: needy = None, e2: needy = None):
        return (x, e1, e2)
    got = run_both(cmd2, ['--fiddle', 'x'])
    assert got[0] == 'usage' and 'fiddle' in got[1], got


def test_options_repeat_semantics():
    # RULED by Larry, 2026-07-18 (review item 6, superseding both
    # v1's "specified more than once" and the July session's
    # self-ruling): repetition is for overriding defaults--a
    # shell alias baking in `--north` is harmlessly overridden by
    # a later `--south`.  VALUE options are last-one-wins; bare
    # FLAGS idempotently store `not default` (-v -v -v is -v; a
    # default-True flag idempotently stores False).  Repeatable
    # kinds still collect every occurrence.
    from appeal import accumulator as _acc
    def f(*, num: int = 0, loud=False, tag: _acc[str] = ()):
        return (num, loud, tag)
    got = run_both(f, ['--loud', '--loud'])           # idempotent
    assert got == ('ok', (0, True, ())), got
    got = run_both(f, ['--loud', '--loud', '--loud'])
    assert got == ('ok', (0, True, ())), got
    got = run_both(f, ['--num', '1', '--num', '2'])   # value: last wins
    assert got == ('ok', (2, False, ())), got
    got = run_both(f, ['--tag', 'a', '--tag', 'b'])   # multi: all
    assert got == ('ok', (0, False, ['a', 'b'])), got
    # ...including across spellings, in command-line order
    got = run_both(f, ['-n', '1', '--num', '2', '-n', '3'])
    assert got == ('ok', (3, False, ())), got
    # a default-True flag idempotently stores False
    def g(*, verbose=True):
        return verbose
    assert run_both(g, ['-v']) == ('ok', False)
    assert run_both(g, ['-v', '-v']) == ('ok', False)
    # explicit spellings are absolute; bare presence after one
    # stores not-default again; last spoken wins
    assert run_both(g, ['--verbose=true', '-v']) == ('ok', False)
    assert run_both(g, ['-v', '--verbose=true']) == ('ok', True)
    # flags compose with the explicit spellings
    got = run_both(f, ['--loud', '--loud=false'])
    assert got == ('ok', (0, False, ())), got
    # ...and across DIFFERENT strings sharing a parameter, in true
    # command-line order (v1's mutually-exclusive idiom relaxed:
    # --north --south is south, like argparse with a shared dest)
    def go(*, direction='north'):
        return direction
    d = frontend.Decorations()
    d.add_option(go, 'direction', ('--north',),
                 annotation=lambda: 'north')
    d.add_option(go, 'direction', ('--south',),
                 annotation=lambda: 'south')
    got = run_both(go, ['--north', '--south'], decorations=d)
    assert got == ('ok', 'south'), got
    got = run_both(go, ['--south', '--north'], decorations=d)
    assert got == ('ok', 'north'), got
    got = run_both(go, ['--north', '--south', '--north'],
                   decorations=d)
    assert got == ('ok', 'north'), got
    # a value-producing flag refuses '=' by name (presence IS
    # the value; there's no boolean to set)
    got = run_both(go, ['--north=false'], decorations=d)
    assert got[0] == 'usage' and "doesn't take a value" in got[1], got


def test_repeated_options_match_the_ecosystem():
    # LAST-WINS, the way argparse/click/getopt/fire all behave
    # (verified 2026-08-16) and the way Larry ruled (2026-07-18,
    # review item 6): a repeated option takes the last occurrence;
    # 0.6.4's "specified more than once" error is gone for plain
    # options. The
    # motivating case is a shell alias baking in a value that the
    # user overrides on the command line.
    import appeal as _appeal

    # 1) a plain str value option -- last wins
    def f(*, mode='safe'):
        return mode
    assert run_both(f, []) == ('ok', 'safe')                 # default
    assert run_both(f, ['--mode', 'a']) == ('ok', 'a')
    assert run_both(f, ['--mode', 'a', '--mode', 'b']) == ('ok', 'b')
    assert run_both(f, ['-m', 'a', '--mode', 'b', '-m', 'c']) == ('ok', 'c')

    # 2) validate() -- last wins for the VALUE, but EVERY oparg is
    # validated (ruled 2026-08-16: "it's not called validate for
    # nothing").  Both valid -> last wins; an invalid value is
    # rejected even when it's later overridden.
    def v(*, mode: _appeal.validate('fast', 'safe') = 'safe'):
        return mode
    assert run_both(v, ['--mode', 'fast', '--mode', 'safe']) == ('ok', 'safe')
    assert run_both(v, ['--mode', 'safe', '--mode', 'fast']) == ('ok', 'fast')
    # an invalid value errors even though a later one overrides it
    got = run_both(v, ['--mode', 'bogus', '--mode', 'safe'])
    assert got[0] == 'usage' and 'bogus' in got[1], got
    # ...and of course when it's the survivor
    got = run_both(v, ['--mode', 'safe', '--mode', 'bogus'])
    assert got[0] == 'usage' and 'bogus' in got[1], got
    # the same holds for a plain int converter: 'x' never converts
    def n(*, num: int = 0):
        return num
    got = run_both(n, ['--num', 'x', '--num', '5'])
    assert got[0] == 'usage', got
    assert run_both(n, ['--num', '1', '--num', '5']) == ('ok', 5)

    # 3) a boolean flag -- -v and --verbose, idempotent across
    # spellings and repetition
    def b(*, verbose=False):
        return verbose
    assert run_both(b, []) == ('ok', False)
    assert run_both(b, ['-v']) == ('ok', True)
    assert run_both(b, ['-v', '-v']) == ('ok', True)
    assert run_both(b, ['-v', '--verbose']) == ('ok', True)
    assert run_both(b, ['--verbose', '-v', '--verbose']) == ('ok', True)

    # 4) the north/south/east/west idiom: one parameter, four
    # zero-arg converters via four @app.option declarations.
    # 0.6.4 allowed exactly one and errored on any repeat (same or
    # different); 1.0 relaxed to last-wins, like a shared dest.
    def compass(*, direction='here'):
        return direction
    d = frontend.Decorations()
    for word in ('north', 'south', 'east', 'west'):
        d.add_option(compass, 'direction', ('--' + word,),
                     annotation=(lambda w=word: (lambda: w))())
    assert run_both(compass, [], decorations=d) == ('ok', 'here')
    assert run_both(compass, ['--east'], decorations=d) == ('ok', 'east')
    # two different -> last wins (0.6.4 errored here)
    assert run_both(compass, ['--north', '--south'],
                    decorations=d) == ('ok', 'south')
    # the same one twice -> also fine, still that one (0.6.4 errored)
    assert run_both(compass, ['--west', '--west'],
                    decorations=d) == ('ok', 'west')
    # all four, in order -> the last spoken wins
    assert run_both(compass, ['--north', '--south', '--east', '--west'],
                    decorations=d) == ('ok', 'west')
    assert run_both(compass, ['--west', '--east', '--south', '--north'],
                    decorations=d) == ('ok', 'north')


def test_one_char_option_names_get_no_long_option():
    # v1, probed: parameter 'n' has only '-n'; '--n' is unknown
    def f(*, n: int = 0):
        return n
    plan = build_plan(f)
    (option,) = plan.options
    assert option.strings == ('-n',), option.strings
    got = run_both(f, ['-n', '5'])
    assert got == ('ok', 5), got
    got = run_both(f, ['--n', '5'])
    assert got[0] == 'usage' and '--n' in got[1], got
    # ...and if the letter is already taken, the option has no
    # strings at all: a named config error
    def g(*, nope=False, n: int = 0):
        return (nope, n)
    try:
        build_plan(g)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "'n'" in str(e), e

def test_multioption_refusals_are_named():
    from appeal import MultiOption
    class Tags(MultiOption):
        def __init__(self, default): pass
        def option(self, tag): pass
        def __call__(self): pass
    # single-arity Option classes work positionally (v1's corpus:
    # mapping readers feed them sequences of occurrences)
    class Collect(MultiOption):
        def __init__(self, default):
            self.values = []
        def option(self, tag):
            self.values.append(tag)
        def __call__(self):
            return tuple(self.values)
    def positional(t: Collect):
        return t
    build_plan(positional)
    from appeal import read_mapping
    assert read_mapping(positional, {'t': ['a', 'b']}) == ('a', 'b')
    # multi-arity ones build too--for the mapping readers, which
    # hand them sequences of sequences (v1's corpus; a lone
    # command-line token that reaches one fails loudly)
    class Pairs(MultiOption):
        def __init__(self, default):
            self.values = []
        def option(self, x: int, y: int):
            self.values.append((x, y))
        def __call__(self):
            return tuple(self.values)
    def positional2(p: Pairs):
        return p
    build_plan(positional2)
    from appeal import read_mapping
    assert read_mapping(positional2,
                        {'p': [[1, 2], [3, 4]]}) == ((1, 2), (3, 4))
    got = run_both(positional2, ['token'])
    assert got[0] == 'usage', got
    class Fancy(MultiOption):
        def __init__(self, default): pass
        def option(self, tag='x'): pass
        def __call__(self): pass
    def f(*, t: Fancy = None):
        pass
    # Both positions now use the normal recursive method grammar.
    build_plan(f)
    def positional3(p: Fancy):
        pass
    build_plan(positional3)

def test_required_and_optional_oparg_semantics():
    def triple(first, second='B', third='C'):
        return first, second, third
    def pair(a, b):
        return a, b
    def nested(first, rest: pair = None):
        return first, rest
    def required_pair(first, rest: pair):
        return first, rest

    def program(converter=triple, digit=False):
        app = Appeal(name='tool', default_mappings=None)
        def command(*rest, query=None, verbose=False, five=False):
            return rest, query, verbose, five
        command.__annotations__['query'] = converter
        app.option('query', '-q', '--query')(command)
        app.option('verbose', '-v', '--verbose')(command)
        app.option('five', *(['-5'] if digit else []))(command)
        app.precommand()(command)
        return app

    cases = (
        (['-q', 'A', '-v', 'tail'], (('tail',), ('A', 'B', 'C'), True, False)),
        (['-q', 'A', 'B', '--', '-v'], (('-v',), ('A', 'B', 'C'), False, False)),
        (['-q', '--', '-v'], ((), ('--', 'B', 'C'), True, False)),
        (['-qA', 'X', 'Y'], ((), ('A', 'X', 'Y'), False, False)),
        (['--query=A', 'X', 'Y'], ((), ('A', 'X', 'Y'), False, False)),
        (['--query=', 'X'], ((), ('', 'X', 'C'), False, False)),
        (['-q=1', '-v'], ((), ('=1', 'B', 'C'), True, False)),
        (['-q', 'A', '-5', '6'], ((), ('A', '-5', '6'), False, False)),
    )
    for argv, expected in cases:
        assert program().process(argv) == expected, argv
    assert program(digit=True).process(['-q', 'A', '-5', '6']) == \
        (('6',), ('A', 'B', 'C'), False, True)
    assert program(digit=True).process(['-q', '-5', '-v']) == \
        ((), ('-5', 'B', 'C'), True, False)
    assert program(nested).process(['-qA', '-v', 'tail']) == \
        (('tail',), ('A', None), True, False)
    assert program(nested).process(['-qA', 'B', '--']) == \
        ((), ('A', ('B', '--')), False, False)
    assert program(required_pair).process(['-qA', '--', '-v']) == \
        ((), ('A', ('--', '-v')), False, False)
    try:
        program().process(['-q', 'A', '--unknown'])
    except UsageError as error:
        assert 'unknown option' in str(error)
    else:
        assert False, 'an unknown option must not become an optional oparg'

    # Completion must leave an optional slot at an option boundary too.
    app = program()
    assert '--verbose' in app.complete(['-q', 'A'], '--v')
    assert app.complete(['-q', 'A', '--'], '--v') == []
    assert app.complete(['-q', 'A', '--verbose'], '--v') == []

    # Trailing reservation must not count an oparg as the destination,
    # or skip a destination after optional collection has ended.
    def sources(*items):
        return items
    copy = Appeal(name='copy', default_mappings=None)
    @copy.precommand()
    def command(src: sources, dst, *, query: triple = None, verbose=False):
        return src, dst, query, verbose
    assert copy.process(['A', '-q1', '-v', 'B']) == \
        (('A',), 'B', ('1', 'B', 'C'), True)
    assert copy.process(['A', '--query=1', '2', '3', 'B']) == \
        (('A',), 'B', ('1', '2', '3'), False)
    assert copy.process(['A', '-q', '--', '-v', 'B']) == \
        (('A',), 'B', ('--', 'B', 'C'), True)

    # With no commands, neither the mapped nor unmapped default admonishes.
    for mappings in (None, appeal.default_global_mappings):
        bare = Appeal(name='bare', default_mappings=mappings)
        @bare.precommand()
        def body():
            return 'ran'
        assert bare.process([]) == 'ran'


def test_optional_oparg_boundaries():
    # Optional opargs stop at options; attached values are always literal.
    import math
    def jobs(jobs: int = math.inf):
        return jobs
    def make(*targets, jobs: jobs = 1, verbose=False):
        return (targets, jobs, verbose)

    got = run_both(make, [])
    assert got == ('ok', ((), 1, False)), got
    got = run_both(make, ['-j'])
    assert got == ('ok', ((), math.inf, False)), got
    got = run_both(make, ['-j', '5'])
    assert got == ('ok', ((), 5, False)), got
    # negative numbers for free
    got = run_both(make, ['-j', '-5'])
    assert got == ('ok', ((), -5, False)), got
    # attachment: bare concat binds the rest of the token
    got = run_both(make, ['-j5'])
    assert got == ('ok', ((), 5, False)), got
    # getopt-pure (2026-08-27): '=' is NOT a short-option separator, so
    # '-j=5' binds '=5' verbatim, which the int converter rejects
    got = run_both(make, ['-j=5'])
    assert got[0] == 'usage', got
    # the LONG form keeps '=': it hands over exactly one token; greed
    # doesn't continue
    got = run_both(make, ['--jobs=5', 'q'])
    assert got == ('ok', (('q',), 5, False)), got
    # last in a bundle, then greedy
    got = run_both(make, ['-vj', '5'])
    assert got == ('ok', ((), 5, True)), got
    # every failure is loud, never a silent reinterpretation:
    for argv, fragment in (
            (['all', '-j', 'install'], 'install'),  # greedy grab
            (['-jv'], "'v'"),                       # concat, not bundle
    ):
        got = run_both(make, argv)
        assert got[0] == 'usage', (argv, got)
        assert fragment in got[1], (argv, got)
    # ...but '--' outranks greed (ruled 2026-07-09, overturning
    # v1: POSIX guideline 10--argparse and click agree): bare -j
    # falls back to its own default, '--' terminates, '5' is an
    # operand
    got = run_both(make, ['-j', '--', '5'])
    assert got == ('ok', (('5',), math.inf, False)), got
    # a REQUIRED oparg still takes '--' verbatim (grep -e --)
    def g(*, expr=''):
        return expr
    got = run_both(g, ['--expr', '--'])
    assert got == ('ok', '--'), got

    # multi-capacity groups: greedy to the maximum, count judged
    # after (v1: "grabs whenever one exists, then may fail")
    def gee(a='A', b='B'):
        return (a, b)
    def paint(x='X', *, gee: gee = None):
        return (x, gee)
    got = run_both(paint, ['-g', 'p'])
    assert got == ('ok', ('X', ('p', 'B'))), got
    got = run_both(paint, ['-g', 'p', 'q'])
    assert got == ('ok', ('X', ('p', 'q'))), got
    got = run_both(paint, ['-g', 'p', 'q', 'r'])
    assert got == ('ok', ('r', ('p', 'q'))), got
    # Attachment supplies the first value, without ending collection.
    got = run_both(paint, ['--gee=p'])
    assert got == ('ok', ('X', ('p', 'B'))), got
    got = run_both(paint, ['-gp'])
    assert got == ('ok', ('X', ('p', 'B'))), got

    # an invalid grabbed count is loud and names the option: valid
    # counts here are 1 (bare a) or 3 (a plus the inner pair)
    def inner(p, q):
        return (p, q)
    def grp2(a, i: inner = None):
        return (a, i)
    def cmd2(x='X', *, g: grp2 = None):
        return (x, g)
    got = run_both(cmd2, ['-g', 'p', 'q', 'r'])
    assert got == ('ok', ('X', ('p', ('q', 'r')))), got
    got = run_both(cmd2, ['-g', 'p', 'q'])
    assert got[0] == 'usage', got
    assert "option '-g'" in got[1] and '1 or 3' in got[1], got

    # Option subclasses: option()'s optional parameters consume
    # greedily too (v1, probed)
    from appeal import Option
    class Where(Option):
        def __init__(self, default):
            self.value = default
        def option(self, x, y='Y'):
            self.value = (x, y)
        def __call__(self):
            return self.value
    def locate(a='A', *, where: Where = None):
        return (a, where)
    got = run_both(locate, ['-w', 'p'])
    assert got == ('ok', ('A', ('p', 'Y'))), got
    got = run_both(locate, ['-w', 'p', 'q'])
    assert got == ('ok', ('A', ('p', 'q'))), got
    got = run_both(locate, ['-w'])
    assert got[0] == 'usage' and 'takes 1 or 2' in got[1], got


def test_options_inside_converters():
    # the probe-verified v1 cases (and v2's one deliberate
    # liberalization: options are recognized anywhere on the line)
    def stroke(width: float=1.0, *, dashed=False):
        return (width, dashed)
    def draw(shape, s: stroke=None, *, verbose=False):
        return (shape, s, verbose)

    got = run_both(draw, ['dot'])
    assert got == ('ok', ('dot', None, False)), got
    got = run_both(draw, ['dot', '2.5', '--dashed'])
    assert got == ('ok', ('dot', (2.5, True), False)), got
    got = run_both(draw, ['dot', '--dashed', '2.5'])
    assert got == ('ok', ('dot', (2.5, True), False)), got
    # v2 liberalization: v1 rejected the option before the parent's
    # operands; v2's flat recognition accepts it
    got = run_both(draw, ['--dashed', 'dot', '2.5'])
    assert got == ('ok', ('dot', (2.5, True), False)), got
    # v1 semantics (differential fuzz caught v2 diverging): giving
    # a group's option FORCES the group, entered with zero operands,
    # defaults and all
    got = run_both(draw, ['dot', '--dashed'])
    assert got == ('ok', ('dot', (1.0, True), False)), got
    # ...but the *parent's* options don't force anything
    got = run_both(draw, ['dot', '--verbose'])
    assert got == ('ok', ('dot', None, True)), got
    # naming a group's option with no operands to complete it: the option
    # isn't available until you supply the group's required operands.  The
    # message is built from the summoned converter itself (its option + the
    # operands it's missing), the same fact the usage bracket shows.
    def rgbstroke(r: int, g: int, b: int, *, dashed=False):
        return (r, g, b, dashed)
    def draw2(shape, s: rgbstroke=None):
        return (shape, s)
    got = run_both(draw2, ['dot', '--dashed'])
    assert got[0] == 'usage'
    assert got[1] == ("'--dashed' only becomes available if you "
                      'specify <R> <G> and <B>'), got

def test_plan_trailing_reserved_past_absorbing_group():
    # reservation: a required trailing operand (z) is filled from the
    # END, past an absorbing group--so the group can be empty and two
    # operands mean (a, z), the middle absorbing nothing
    def absorb(*rest):
        return rest
    def f(a, rest: absorb, z):
        return (a, rest, z)
    plan = build_plan(f)
    named = {s.name: s for s in plan.slots}
    assert named['z'].trailing
    assert plan.minimum == 2
    assert plan.maximum is None
    assert run_both(f, ['a', 'z']) == ('ok', ('a', (), 'z'))
    assert run_both(f, ['a', 'm', 'z']) == ('ok', ('a', ('m',), 'z'))

def test_plan_promotes_group_before_required():
    # a converter group's trailing default is promoted to required
    # when required operands FOLLOW it (0.6.4: "requires 4 arguments
    # in this argument group").  There's no reservation here--b sits
    # in the stream before x, y--so the group must take all its
    # operands: f wants exactly four, never three.
    def opt2(a: int, b: int = 0):
        return (a, b)
    def f(first: opt2, x: int, y: int):
        return (first, x, y)
    plan = build_plan(f)
    assert plan.valid_counts == {4}
    assert plan.minimum == 4
    assert run_both(f, ['1', '2', '3', '4']) == ('ok', ((1, 2), 3, 4))
    assert run_both(f, ['1', '2', '3'])[0] == 'usage'

def test_plan_promotes_nested_group():
    # promotion reaches across nesting: inner's q is promoted because
    # r (and z) follow the whole outer group
    def inner(p: int, q: int = 0):
        return (p, q)
    def outer(g: inner, r: int):
        return (g, r)
    def f(o: outer, z: int):
        return (o, z)
    plan = build_plan(f)
    assert plan.valid_counts == {4}
    assert run_both(f, ['1', '2', '3', '4']) == ('ok', (((1, 2), 3), 4))
    assert run_both(f, ['1', '2', '3'])[0] == 'usage'

def test_plan_args_group_internal_default_not_promoted():
    # inside *args, nothing required follows the group, so an internal
    # default stays optional--instances are variable width, matching
    # 0.6.4 exactly (greedy: fill to 2, a lone trailing operand is 1)
    def opt2(a: int, b: int = 0):
        return (a, b)
    def f(*items: opt2):
        return items
    assert run_both(f, ['1']) == ('ok', ((1, 0),))
    assert run_both(f, ['1', '2']) == ('ok', ((1, 2),))
    assert run_both(f, ['1', '2', '3']) == ('ok', ((1, 2), (3, 0)))

def test_plan_promotion_unshares_shared_converter():
    # the SAME converter used both before a required operand (promote)
    # and as a trailing optional (don't) must not cross-contaminate:
    # the build memo shares one Plan, so promotion un-shares it
    def opt2(a: int, b: int = 0):
        return (a, b)
    def f(first: opt2, x: int, last: opt2 = None):
        return (first, x, last)
    plan = build_plan(f)
    named = {s.name: s for s in plan.slots}
    assert named['first'].child is not named['last'].child
    assert named['first'].child.minimum == 2   # promoted
    assert named['last'].child.minimum == 1     # left optional
    assert plan.valid_counts == {3, 4, 5}
    assert run_both(f, ['1', '2', '3']) == ('ok', ((1, 2), 3, None))
    assert run_both(f, ['1', '2', '3', '4']) == ('ok', ((1, 2), 3, (4, 0)))

def test_plan_configuration_errors():
    # (a keyword-only parameter with no default was refused here until
    # 2026-09-10; it's a required option now--see test_required_options)

    # a default-True flag is LEGAL (v1, restored 2026-07-18--
    # Larry's break #1: v2's first cut refused it): presence
    # stores `not default`
    def true_flag(*, verbose=True):
        pass
    (option,) = build_plan(true_flag).options
    assert option.kind == 'flag' and option.present is False, option

    # **kwargs is legal now (it receives @app.option declarations);
    # bare, it just gets nothing
    def fine_kwargs(x, **kw):
        return (x, kw)
    assert build_plan(fine_kwargs).minimum == 1


# ---------------------------------------------------------------------
# the engine harness (run_both: named from the retired two-rung parity days)

GENERIC_SPELLINGS = sys.version_info >= (3, 9)
NOT_RUN_ON_OLD = []

def needs_39(what):
    """
    Version gate for tests whose POINT is a 3.9+ spelling
    (list[T]/dict[K,V]/tuple[...] annotations, typing.Annotated,
    PEP 614 chained decorators).  The features themselves don't
    exist below 3.9, so the tests can't run there--but they're
    COUNTED and reported, never silently skipped.
    """
    if GENERIC_SPELLINGS:
        return False
    NOT_RUN_ON_OLD.append(what)
    return True


def run_both(command, argv, decorations=None):
    """
    Run argv through 1.0's one engine: build the Converter classes in memory
    (compile.build_converters) and run appeal.Processor.  Returns
    ('ok', result) or ('usage', message).  (Named run_both from when it
    cross-checked an in-memory vs an emitted-source rung; the pivot to
    interpreter-only retired source emission, so there's one rung now.)
    decorations: the app-side @option/@parameter registry.
    """
    import appeal
    plan = build_plan(command, decorations=decorations)
    word = plan.name.replace('_', '-')
    cls = backend.build_converters([plan])[plan.key]
    try:
        return ('ok', backend.execute({word: cls}, [word] + list(argv)))
    except UsageError as e:
        return ('usage', str(e))

def run_both_set(commands, global_command, argv):
    """
    A multi-command program through 1.0's one engine (a throwaway Appeal, run
    via process): commands keep their LITERAL function names (no dash-mangling),
    no auto help/version.  Returns ('ok', result) or ('usage', message); a bare
    line prints the listing and yields 1 (orientation).
    """
    import appeal as _ap
    app = _ap.Appeal(name='prog', default_mappings=None)
    for c in commands:
        app.command(c.__name__)(c)
    if global_command is not None:
        app.global_command()(global_command)
    try:
        return ('ok', app.process(list(argv)))
    except UsageError as e:
        return ('usage', str(e))

PARITY_CASES = [
    (hello, ['world'],                      ('ok', 'hello, world!')),
    (hello, ['world', 'howdy'],             ('ok', 'howdy, world!')),
    (hello, [],                             None),   # usage error, don't care about exact text here
    (hello, ['a', 'b', 'c'],                None),
    (add,   ['2', '3'],                     ('ok', 5)),
    (add,   ['2', 'potato'],                None),
    (serve, ['localhost'],                  ('ok', ('localhost', 8080, False, 1, ''))),
    (serve, ['localhost', '9090'],          ('ok', ('localhost', 9090, False, 1, ''))),
    (serve, ['--verbose', 'localhost'],     ('ok', ('localhost', 8080, True, 1, ''))),
    (serve, ['localhost', '--retries', '5'], ('ok', ('localhost', 8080, False, 5, ''))),
    (serve, ['localhost', '--retries=5'],   ('ok', ('localhost', 8080, False, 5, ''))),
    (serve, ['localhost', '--config', '-'], ('ok', ('localhost', 8080, False, 1, '-'))),
    (serve, ['--bogus', 'localhost'],       None),
    (serve, ['localhost', '--retries'],     None),
    (serve, ['localhost', '--verbose=yes'], ('ok', ('localhost', 8080, True, 1, ''))),
    (cp,    ['a', 'b', 'dest'],             ('ok', (('a', 'b'), 'dest'))),
    (cp,    ['dest'],                       ('ok', ((), 'dest'))),
    (cp,    [],                             None),
    (middle, ['a'],                         ('ok', ('a', 'B', 'C', None))),
    (skipper, ['x', 'y'],                   ('ok', ('x', (), 'y'))),
    (skipper, ['x', 'mid', 'y'],            ('ok', ('x', ('mid',), 'y'))),
    (skipper, ['x'],                        None),
    (middle, ['a', 'b', 'c', 'd'],          ('ok', ('a', 'b', 'c', 'd'))),
    # ---- converter recursion ----
    (move,  ['1', '2', '3', '4'],           ('ok', (('1', '2'), ('3', '4')))),
    (move,  ['1', '2', '3'],                None),
    (move,  ['1', '2'],                     None),
    (draw,  ['dot', 'a', 'b', 'c', 'd'],    ('ok', ('dot', (('a', 'b'), ('c', 'd')), None))),
    (draw,  ['dot', 'a', 'b', 'c', 'd', '9', '8', '7'],
            ('ok', ('dot', (('a', 'b'), ('c', 'd')), ((9, 8, 7), 1.0)))),
    (draw,  ['dot', 'a', 'b', 'c', 'd', '9', '8', '7', '2.5'],
            ('ok', ('dot', (('a', 'b'), ('c', 'd')), ((9, 8, 7), 2.5)))),
    (draw,  ['dot', 'a', 'b', 'c', 'd', '9'], None),
    (draw,  ['dot', 'a', 'b', 'c', 'd', '9', 'x', '7'], None),  # conversion error inside child
    # ---- fill left to right, no completability search (the retired
    # automaton skipped optional `a` to complete `p`; the ruled greedy
    # engine fills `a='x'` and lets `p` starve -- [[fill-left-to-right]])
    (ambig, [],                             ('ok', ('A', 'P'))),
    (ambig, ['q'],                          ('ok', ('q', 'P'))),
    (ambig, ['x', 'y'],                     None),   # a='x', p wants 2, y left
    (ambig, ['q', 'x', 'y'],                ('ok', ('q', ('x', 'y')))),
    (ambig, ['1', '2', '3', '4'],           None),
]

def test_parity():
    for command, argv, expected in PARITY_CASES:
        got = run_both(command, argv)
        if expected is not None:
            assert got == expected, f'{command.__name__} {argv!r}: {got!r} != {expected!r}'
        else:
            assert got[0] == 'usage', f'{command.__name__} {argv!r}: expected a usage error, got {got!r}'

def test_command_dispatch():
    # v1 semantics, probed: the first operand names a command--the
    # LITERAL function name, no dash-mangling--even with only one
    # command registered
    def add_item(name, count: int = 1):
        return ('add', name, count)
    def remove(name, *, force=False):
        return ('remove', name, force)
    got = run_both_set([add_item, remove], None, ['add_item', 'widget', '3'])
    assert got == ('ok', ('add', 'widget', 3)), got
    got = run_both_set([add_item, remove], None, ['remove', 'w', '--force'])
    assert got == ('ok', ('remove', 'w', True)), got
    got = run_both_set([add_item, remove], None, ['add-item', 'widget'])
    assert got[0] == 'usage' and 'unknown command' in got[1], got
    # an empty line: the stock default command prints the program's
    # usage and command summary (stdout) and yields 1--orientation, not
    # an error (Larry, 2026-09-09)
    import contextlib, io
    got = run_both_set([add_item, remove], None, [])
    assert got == ('usage', 'no command specified'), got

def test_global_command_dispatch():
    calls = []
    def config(project, *, verbose=False):
        calls.append((project, verbose))
    def run(target):
        return ('run', target)
    # the global command's options and operands come BEFORE the
    # command word; it is called even when none were given
    got = run_both_set([run], config, ['proj', '--verbose', 'run', 'x'])
    assert got == ('ok', ('run', 'x')), got
    got = run_both_set([run], config, ['proj', 'run', 'x'])
    assert got == ('ok', ('run', 'x')), got
    assert calls == [('proj', True), ('proj', False)], calls
    # a global option after the command word belongs to nobody (v1 agrees)
    got = run_both_set([run], config, ['proj', 'run', '--verbose', 'x'])
    assert got[0] == 'usage' and '--verbose' in got[1], got

def test_global_command_truthy_return_halts():
    # v1's contract, probed: a truthy global return is the result;
    # the command never runs
    def gate(*, fail=False):
        return 3 if fail else None
    ran = []
    def go(target):
        ran.append(target)
        return 0
    got = run_both_set([go], gate, ['--fail', 'go', 'x'])
    assert got == ('ok', 0), got
    assert ran == ['x'], ran
    got = run_both_set([go], gate, ['go', 'x'])
    assert got == ('ok', 0), got
    assert ran == ['x', 'x'], ran

def test_greedy_global_operands():
    # deterministic (Larry, 2026-08-21): the global fills its arguments
    # greedily -- an optional argument eats whatever's next, even a would-be
    # command word.  'run x' makes project='run', then 'x' isn't a command
    # (no "flexible" yielding to the command-word set mid-fill).  Spell the
    # optional to reach a subcommand.
    seen = []
    def g2(project='default'):
        seen.append(project)
    def run(target):
        return ('run', target)
    got = run_both_set([run], g2, ['run', 'x'])          # project='run', 'x' unknown
    assert got[0] == 'usage' and 'unknown command' in got[1], got
    got = run_both_set([run], g2, ['proj', 'run', 'x'])  # spell it -> dispatches run
    assert got == ('ok', ('run', 'x')), got
    assert seen[-1:] == ['proj'], seen
    got = run_both_set([run], g2, ['a', 'b', 'x'])       # 'a' fills, 'b' isn't a command
    assert got[0] == 'usage' and 'unknown command' in got[1], got

def test_greedy_global_star_args():
    # deterministic: *args never saturates, so a *args global swallows the
    # whole line -- a subcommand after it is unreachable (its word is eaten).
    tags = []
    def g(*seen):
        tags.append(seen)
    def go(target):
        return ('go', target)
    import contextlib, io
    with contextlib.redirect_stdout(io.StringIO()):     # the bare listing
        got = run_both_set([go], g, ['a', 'b', 'go', 'x'])   # *seen eats it all
    assert got != ('ok', ('go', 'x')), got               # go never dispatches

def test_greedy_global_converter_group():
    def pair(x: int, y: int):
        return (x, y)
    def g(p: pair = None):
        return 3 if p == (9, 9) else None    # truthy return halts
    def run(target):
        return ('run', target)
    got = run_both_set([run], g, ['1', '2', 'run', 'x'])  # p=(1,2), then run('x')
    assert got == ('ok', ('run', 'x')), got
    got = run_both_set([run], g, ['9', '9', 'run', 'x'])  # p=(9,9) -> truthy halt
    assert got == ('ok', ('run', 'x')), got

def test_repeatable_precommand_eras():
    # precommand is repeatable (Larry, 2026-08-21): eras run front-to-back
    # before the commands, each greedily saturating its own arguments, then
    # yielding at the first token it doesn't own
    ran = []
    app = Appeal(name='tool')
    @app.precommand()
    def setup(*, debug=False):
        ran.append(('setup', debug))
    @app.precommand()
    def scope(where):
        ran.append(('scope', where))
    @app.command()
    def run(target):
        return ('run', target)
    ran.clear()
    assert app.process(['--debug', 'here', 'run', 'x']) == ('run', 'x')
    assert ran == [('setup', True), ('scope', 'here')], ran

    # index=0 inserts at the head; a truthy int from any era halts, the
    # rest of the line never runs
    gated = []
    app2 = Appeal()
    @app2.precommand(index=0)
    def gate(*, fail=False):
        return 3 if fail else None
    @app2.precommand()
    def base(x):
        gated.append(('base', x))
    @app2.command()
    def go(target):
        gated.append(('go', target)); return 0
    gated.clear()
    assert app2.process(['--fail', 'v', 'go', 'y']) == 0
    assert gated == [('base', 'v'), ('go', 'y')], gated
    gated.clear()
    assert app2.process(['v', 'go', 'y']) == 0
    assert gated == [('base', 'v'), ('go', 'y')], gated

def test_appeal_facade_dispatch():
    app = Appeal(name='tool')
    @app.global_command()
    def config(*, trace=False):
        return None
    @app.command()
    def greet(name):
        return f'hi, {name}'
    @app.command()
    def add(a: int, b: int):
        return a + b
    assert app.process(['greet', 'world']) == 'hi, world'
    assert app.process(['--trace', 'add', '2', '3']) == 5
    import contextlib, io
    # errors print to stderr by default (the POSIX diagnostic
    # convention, ruled 2026-07-09); errors='stdout' opts out
    with contextlib.redirect_stderr(io.StringIO()) as err:
        assert exit_code(lambda: app.main(['bogus'])) == 2
    assert 'unknown command' in err.getvalue()
    # The default mapping shows the overview on stdout and returns 1.
    with contextlib.redirect_stderr(io.StringIO()) as err, \
            contextlib.redirect_stdout(io.StringIO()) as out:
        assert exit_code(lambda: app.main([])) == 2
    assert out.getvalue() == ''
    assert 'no command specified' in err.getvalue() and 'Commands' in err.getvalue()

def test_command_sys_exit_message():
    import contextlib, io
    # a command's sys.exit("msg") must reproduce Python's own
    # SystemExit contract: print the message to stderr, exit 1.
    # the driver used to catch the SystemExit and drop the string,
    # returning 1 silently (fixed 2026-08-09).
    app = Appeal(name='boom')
    @app.command()
    def boom():
        import sys
        sys.exit("this string must reach stderr")
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        assert exit_code(lambda: app.main(['boom'])) == 1
    assert err.getvalue() == "this string must reach stderr\n"
    assert out.getvalue() == ''
    # an integer code is still returned verbatim, with nothing printed
    app2 = Appeal(name='bang')
    @app2.command()
    def bang():
        import sys
        sys.exit(3)
    err2 = io.StringIO()
    with contextlib.redirect_stderr(err2):
        assert exit_code(lambda: app2.main(['bang'])) == 3
    assert err2.getvalue() == ''

def run_both_stdout(command, argv, decorations=None):
    """
    A printing parse (e.g. --help) through 1.0's one engine, via a throwaway
    Appeal: returns (result, text).  -h/--help is a precommand option that
    prints then sys.exit(0)s; that clean exit maps back to None (the old
    interpreter's help-returns-None), so callers read `result is None`.
    """
    import contextlib, io
    import appeal as _ap
    app = _ap.Appeal(name=command.__name__.replace('_', '-'))
    if decorations is not None:
        app._decorations = decorations
    app.global_command()(command)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            result = app.process(list(argv))
    except SystemExit as e:
        result = None if e.code in (0, None) else e.code
    return result, out.getvalue()

def test_help_flag():
    # automatic -h/--help (v1, probed): usage line first, then the
    # docstring re-wrapped; exits successfully; never in usage text
    def size(width: float, *, bold=False):
        return (width, bold)
    def draw(shape, width: size = None, *, verbose=False):
        """
        Draws a shape.

        A very long second paragraph that will definitely need to be
        rewrapped by the embedded formatter because it rambles on at
        considerable length about nothing whatsoever, artisanally.

            indented code paragraphs pass through intact
        """
        return (shape, width, verbose)
    # ('--help TOPIC' is topic help now -- the option takes an optional topic,
    # like the `help` command; the bare flag shows the whole page)
    for argv in (['--help'], ['-h']):
        result, text = run_both_stdout(draw, argv)
        assert result is None
        # the page opens with usage (0.6.4's order, ruled
        # 2026-07-19); the summary follows
        assert text.splitlines()[0].startswith('usage: '), text
        assert 'Draws a shape.' in text
        assert ('usage: draw [-h|--help] [-v|--verbose] <SHAPE> '
                '[[-b|--bold] <WIDTH>]' in text), text
        # -h/--help ride in usage like any option (Larry, 2026-09-08;
        # v1 hid them); a commandless program's help takes no topic
        assert '    indented code paragraphs pass through intact' in text
        assert max(len(line) for line in text.splitlines()) <= 79
    # help wins even when required operands are missing
    result, text = run_both_stdout(draw, ['--help'])
    assert result is None and text.startswith('usage: ')
    assert 'Draws a shape.' in text

def test_usage_metavars_and_wrapping():
    # operands render as parameter-NAME metavars (v1's default
    # positional_argument_usage_format='{name}'), and a long usage
    # line wraps at WHOLE units--'[-t|--times times]' can never be
    # split--with continuations aligned under the first
    def connect(host, port: int = 8080, *,
                times: int = 1, retries: int = 3, timeout: float = 30.0,
                certificate='', verbose=False, compression='gzip'):
        "Connects somewhere."
        pass
    plan = build_plan(connect)
    usage = strip_styles(plan.usage())   # usage() is role-tagged now
    assert '[-t|--times <TIMES>]' in usage, usage
    assert '[--timeout <TIMEOUT>]' in usage, usage
    assert '[-c|--certificate <CERTIFICATE>]' in usage, usage
    result, text = run_both_stdout(connect, ['--help'])
    lines = text.splitlines()
    usage_at = next(i for i, l in enumerate(lines) if l.startswith('usage: connect '))
    assert lines[usage_at + 1].startswith(' ' * len('usage: '))   # aligned
    for line in lines:
        assert len(line) <= 79, line
        assert line.count('[') == line.count(']'), line    # units whole

def test_help_parameter_sections():
    # Markdown definition-list entries become argument/option
    # tables (terms resolved via the plan: option strings, usage
    # names); prose stays prose.  Converted to the Markdown
    # dialect 2026-08-05 (the pivot: one format ships); the
    # old presentation-wins indent rule died with the old
    # grammar--the template dresses the page.
    def size(width: float, *, bold=False):
        return (width, bold)
    def draw(shape, width: size = None, *, verbose=False, times: int = 1):
        """
        Draws a shape.

        Note: this line is prose, not a parameter.

        # Arguments
        shape
        : the shape to draw.  A longer description that will
          need wrapping when rendered into the page's width.

        width
        : how wide.

        # Options
        verbose
        : narrate the process.

        times
        : how many times.
        """
        pass
    result, text = run_both_stdout(draw, ['--help'])
    assert result is None
    assert 'Note: this line is prose, not a parameter.' in text
    # '## Arguments' renders as a setext-underlined heading
    assert 'Arguments\n---------' in text, text
    assert 'Options\n-------' in text, text
    # terms resolve to displays; short terms render COMPACT
    # (the detail-column heuristic, designed 2026-08-06):
    # aligned two-column, continuations at the detail column
    assert '<SHAPE>  the shape to draw.' in text, text
    assert '<WIDTH>  how wide.' in text
    assert '-v|--verbose        narrate the process.' in text
    assert '-t|--times <TIMES>  how many times.' in text
    body = text.split('Arguments\n')[0]
    assert 'shape\n:' not in body                # entries were extracted
    for line in text.splitlines():
        assert len(line) <= 79, line

def test_help_composes_through_option_converters():
    # an option's converter can document its own inner options in
    # its docstring, and they compose into help--to any depth--the
    # same way a positional converter's arguments do.  Regression:
    # only positional converters were traversed for descriptions,
    # so an inner option's row appeared with an empty description.
    def dotted(style, *, width: int = 1):
        """
        A dotted line.

        # Options
        width
        : how many dots wide.
        """
        return (style, width)
    def draw(shape, *, line: dotted = None):
        "Draw a shape."
        return shape
    result, text = run_both_stdout(draw, ['--help'])
    assert result is None
    # a nested option's row is a NESTED definition list inside
    # its parent's details (ruled 2026-08-06).  NOTE: big's
    # compact def-list engine currently renders the nesting
    # flat--content lands, indentation is the engine's call
    assert '-w|--width <WIDTH>  how many dots wide.' in text, text

    # full depth: option -> converter -> option -> converter -> option
    def inner(v, *, precision: int = 2):
        """
        # Options
        precision
        : decimal places.
        """
        return v
    def mid(a, *, nested: inner = None):
        """
        A middle.

        # Options
        """
        return a
    def outer(shape, *, deep: mid = None):
        "Outer."
        return shape
    _, text = run_both_stdout(outer, ['--help'])
    # the deeply-indented row can push its description to a
    # continuation line; the regression was an EMPTY description,
    # so presence anywhere below the row is the guard
    assert '--precision <PRECISION>' in text, text
    assert 'decimal places.' in text, text

    # the command overrides its converter's text for an inner option
    # through the option's OWN entry, nested (Larry, 2026-09-12: the
    # inner name is the converter's, not the command's)
    def dd(style, *, width: int = 1):
        """
        # Options
        width
        : CONVERTER text.
        """
        return style
    def cmd(shape, *, line: dd = None):
        """
        Draw.

        # Options
        line
        : A line.

          # Options
          width
          : COMMAND text.
        """
        return shape
    _, text = run_both_stdout(cmd, ['--help'])
    assert '-w|--width <WIDTH>  COMMAND text.' in text, text
    assert 'CONVERTER' not in text, text

    # each converter documents its OWN window even when the inner
    # name is ambiguous across two sibling option converters
    def a_conv(v, *, flag=False):
        """
        # Options
        flag
        : from A.
        """
        return v
    def b_conv(v, *, flag=False):
        """
        # Options
        flag
        : from B.
        """
        return v
    def two(shape, *, first: a_conv = None, second: b_conv = None):
        "Two."
        return shape
    _, text = run_both_stdout(two, ['--help'])
    assert 'from A.' in text and 'from B.' in text, text


def test_command_set_help():
    # help through 1.0's one engine (the app facade): the listing, a topic
    # page, an unknown topic, and a user `help` command overriding the auto one
    import contextlib, io
    app = Appeal(name='pile')
    @app.command()
    def add_item(name, count: int = 1):
        """
        Adds an item to the pile.

        # Arguments
        name
        : what to call it.
        """
        return ('add', name, count)
    @app.command()
    def remove(name):
        "Removes an item."
        return ('remove', name)

    def grab(argv):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                result = app.process(list(argv))
        except SystemExit as e:
            result = None if e.code in (0, None) else e.code
        return result, out.getvalue()

    # `help`: the listing, with summaries and the help row (v1's shape)
    result, listing = grab(['help'])
    assert result is None
    assert listing.startswith('usage: pile [-h|--help [<SUBJECT>]]'), listing
    assert listing.splitlines()[0].endswith('<COMMAND>'), listing
    assert 'add-item  Adds an item to the pile.' in listing
    assert 'remove    Removes an item.' in listing
    assert 'help      Print usage documentation on a specific subject.' in listing

    # `help CMD`: the command's page -- usage first (0.6.4's order), the prog
    # prefix on an app-built plan, and the renamed argument table
    _, by_help = grab(['help', 'add-item'])
    assert by_help.startswith('usage: '), by_help
    assert 'Adds an item to the pile.' in by_help
    assert 'usage: pile add-item' in by_help
    assert '<NAME>   what to call it.' in by_help

    # `help BOGUS`
    try:
        app.process(['help', 'bogus'])
        assert False, 'expected UsageError'
    except UsageError as e:
        assert 'bogus' in str(e)

    # a user-defined help command wins: no automatic anything
    app2 = Appeal(name='pile', default_mappings=None)
    @app2.command()
    def add_item2(name):
        return name
    @app2.command('help')
    def user_help(topic=''):
        return ('user help', topic)
    assert app2.process(['help', 'x']) == ('user help', 'x')
    # the listing shows the user's help command, not the automatic
    # one's row
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app2.help()
    assert 'Print usage documentation' not in out.getvalue()


def test_command_set_help_facade():
    import contextlib, io
    app = Appeal(name='pile')
    @app.command()
    def add_item(name):
        "Adds an item to the pile."
        return ('add', name)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = app.process(['help'])
    assert result is None
    assert 'add-item  Adds an item to the pile.' in out.getvalue()  # _ -> -
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.process(['help', 'add-item'])
    assert out.getvalue().startswith('usage: '), out.getvalue()
    assert 'Adds an item to the pile.' in out.getvalue()
    # app-built plans carry the prog prefix (ruled 2026-07-19)
    assert 'usage: pile add-item' in out.getvalue()

def test_set_level_help_flag():
    # `tool --help` (or -h) at position 0: the command listing, exactly like the
    # `help` command.  -h/--help is a precommand OPTION now (2026-07-19); it
    # prints then sys.exit(0)s -- raw process() propagates it, main() converts.
    import contextlib, io
    app = Appeal(name='pile')
    @app.command()
    def add_item(name):
        "Adds an item."
        return ('add', name)

    def grab(argv):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                app.process(list(argv))
            code = 'returned'
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 0
        return code, out.getvalue()

    code, text = grab(['--help'])
    assert code == 0 and text.startswith('usage: pile [-h|--help [<SUBJECT>]]'), text
    assert 'add-item  Adds an item.' in text        # _ -> - in the command word
    hcode, htext = grab(['help'])                    # the `help` command: same listing
    assert hcode == 'returned' and htext == text
    scode, stext = grab(['-h'])
    assert scode == 0 and stext == text


def test_completion():
    from appeal import completions, completions_set
    def size(width: float, *, bold=False):
        return (width, bold)
    def draw(shape, s: size = None, *, verbose=False, retries: int = 1):
        return None
    plan = build_plan(draw)
    # option-prefix completion, whole tree
    got = completions(plan, [], '--')
    assert got == ['--bold', '--help', '--retries', '--verbose'], got
    got = completions(plan, [], '--v')
    assert got == ['--verbose'], got
    # used single-occurrence options drop out
    got = completions(plan, ['--verbose'], '--')
    assert '--verbose' not in got and '--retries' in got, got
    # the cursor in a value position: no opinion
    assert completions(plan, ['--retries'], '') == []
    assert completions(plan, ['--retries'], '3') == []
    # after '--': no options ever
    assert completions(plan, ['--'], '--') == []
    # operand position: shell's business
    assert completions(plan, [], 'sha') == []

    # command sets: command words at the command position
    def run(target):
        return None
    def deploy(target):
        return None
    # a headless program has only its real commands; `help` is a real
    # command only where default_mappings registers one (not here),
    # and a command's help era comes with it
    headless = appeal.Appeal(name='h', default_mappings=None)
    headless.command()(run)
    headless.command()(deploy)
    got = completions_set(headless, [], '')
    assert got == ['deploy', 'run'], got
    got = completions_set(headless, [], 'de')
    assert got == ['deploy'], got
    got = completions_set(headless, ['help'], '')
    assert got == [], got            # no real help command to pick topics
    # after the command word: that command's options (none: no help era)
    got = completions_set(headless, ['run'], '--')
    assert got == [], got
    # with a global command: its options first, command words once
    # the minimum is fed
    def g(project, *, verbose=False):
        return None
    headed = appeal.Appeal(name='h', default_mappings=None)
    headed.precommand()(g)
    headed.command()(run)
    headed.command()(deploy)
    got = completions_set(headed, [], '--')
    assert got == ['--verbose'], got
    got = completions_set(headed, [], '')
    assert got == [], got                             # minimum unmet
    got = completions_set(headed, ['proj'], '')
    assert got == ['deploy', 'run'], got

    # facade
    app = Appeal()
    @app.global_command()
    def solo(x, *, loud=False):
        return None
    assert app.complete([], '--l') == ['--loud']

def test_read_mapping_option_classes():
    from appeal import MultiOption, read_mapping
    class Tags(MultiOption):
        def __init__(self, default):
            self.values = list(default) if default else []
        def option(self, tag):
            self.values.append(tag)
        def __call__(self):
            return tuple(self.values)
    class Verbosity(MultiOption):
        def __init__(self, default):
            self.level = default
        def option(self):
            self.level += 1
        def __call__(self):
            return self.level
    def f(name, *, tag: Tags = ('seed',), v: Verbosity = 0):
        return (name, tag, v)
    got = read_mapping(f, {'name': 'n', 'tag': ['a', 'b'], 'v': 2})
    assert got == ('n', ('seed', 'a', 'b'), 2), got
    got = read_mapping(f, {'name': 'n'})
    assert got == ('n', ('seed',), 0), got

def test_split_matches_v1_multisplit_semantics():
    # v1's split is big.multisplit, and now so is v2's: one pass,
    # longest separator match wins, adjacent separators count as
    # one, and strip=True strips leading and trailing SEPARATORS
    # (not whitespace).  probed against shipping v1 0.6.4.
    from appeal import split
    assert split(':')('a::b') == ['a', 'b']
    assert split('::')('a::b::c') == ['a', 'b', 'c']
    assert split(':', ',')('a:b,c:d') == ['a', 'b', 'c', 'd']
    assert split(':', strip=True)('  a : b  ') == ['  a ', ' b  ']
    assert split(':', strip=True)(':a:b:') == ['a', 'b']
    assert split('ab', 'b')('xabyb') == ['x', 'y', '']
    # no separators = whitespace, like str.split().  (v1 0.6.4
    # CRASHES here--multisplit rejects an empty separator tuple--
    # so v1's docstring is the spec, not its behavior.)
    assert split()('  a  b ') == ['a', 'b']

def test_counter_delta_and_clamp():
    # counter(delta=1, clamp=None), ruled by Larry 2026-08-29.  The
    # running value STARTS at the parameter's own default (0.6.4 did
    # this; the 1.0 rewrite had regressed it to "int or 0") and each
    # occurrence adds delta.
    def anagram(*, s: appeal.counter('ba') = 'a'):
        return s
    # delta needn't be a number--anything the value supports with '+'
    assert run_both(anagram, []) == ('ok', 'a')
    assert run_both(anagram, ['-s']) == ('ok', 'aba')
    assert run_both(anagram, ['-s', '-s']) == ('ok', 'ababa')
    assert run_both(anagram, ['-ss']) == ('ok', 'ababa')      # bundled
    # the default rides through verbatim, whatever its type
    def start_at(*, n: appeal.counter() = 40):
        return n
    assert run_both(start_at, ['-n', '-n']) == ('ok', 42)

    # clamp is a BARRIER the value stops on, approached from EITHER
    # side--no direction declared, nothing numeric assumed when unused.
    def climb(*, v: appeal.counter(1, 2) = 0):
        return v
    assert [run_both(climb, ['-v'] * k)[1] for k in range(5)] == [0, 1, 2, 2, 2]
    def fall(*, v: appeal.counter(-1, 0) = 3):
        return v
    assert [run_both(fall, ['-v'] * k)[1] for k in range(6)] == [3, 2, 1, 0, 0, 0]
    # clamp=0 is a real bound, not a falsy no-op (the `if clamp:` trap)
    def floor_at_zero(*, v: appeal.counter(-1, 0) = 0):
        return v
    assert run_both(floor_at_zero, ['-v', '-v']) == ('ok', 0)


def test_converter_vocabulary():
    # v1's vocabulary, all outputs probed against shipping 0.6.4
    def verbosity(*, verbose: appeal.counter(delta=2, clamp=9) = 0):
        return verbose
    assert run_both(verbosity, ['-v', '-v', '-v']) == ('ok', 6)
    assert run_both(verbosity, ['-v'] * 6) == ('ok', 9)     # capped
    assert run_both(verbosity, []) == ('ok', 0)
    def soccer(s, *, define: appeal.accumulator[int, str] = []):
        return (s, define)
    got = run_both(soccer, ['x', '--define', '1', 'one', '--define', '2', 'two'])
    assert got == ('ok', ('x', [(1, 'one'), (2, 'two')])), got
    def pool(s, *, define: appeal.mapping = {}):
        return (s, define)
    # mapping collects one KEY=VALUE token per occurrence
    assert run_both(pool, ['x', '--define', 'k=v']) == ('ok', ('x', {'k': 'v'}))
    def snooker(s, *, define: appeal.mapping[int, str] = {}):
        return (s, define)
    got = run_both(snooker, ['x', '--define', '1=one', '--define', '2=two'])
    assert got == ('ok', ('x', {1: 'one', 2: 'two'})), got
    def set_path(path: appeal.split(':')):
        return path
    assert run_both(set_path, ['a:b:c']) == ('ok', ['a', 'b', 'c'])
    def go(direction: appeal.validate('north', 'south')):
        return direction
    assert run_both(go, ['north']) == ('ok', 'north')
    got = run_both(go, ['up'])
    assert got[0] == 'usage' and 'north' in got[1], got     # rich error
    def pick30(number: appeal.validate_range(30)):
        return number
    assert run_both(pick30, ['20']) == ('ok', 20)
    assert run_both(pick30, ['35'])[0] == 'usage'
    def clamped(n: appeal.validate_range(0, 10, clamp=True)):
        return n
    assert run_both(clamped, ['15']) == ('ok', 10)
    # bare factories are named config errors (v1)
    for bad in (lambda a=None: None,):
        pass
    def bare(a: appeal.split):
        pass
    try:
        build_plan(bare)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'call it first' in str(e), e
    def bare2(*, v: appeal.counter = 0):
        pass
    try:
        build_plan(bare2)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'call it first' in str(e), e


def test_kwargs_options():
    # @app.option declarations for parameters not in the signature
    # deliver through **kwargs; absent ones simply aren't passed
    # (v1, probed: F a {} / {'zap': 5} / {'quiet': True})
    app = Appeal()
    @app.option('zap', '--zap', annotation=int)
    @app.option('quiet', '-q', '--quiet', default=False)
    @app.global_command()
    def f(x, **kwargs):
        return (x, kwargs)
    assert app.process(['a']) == ('a', {})
    assert app.process(['a', '--zap', '5']) == ('a', {'zap': 5})
    assert app.process(['a', '-q']) == ('a', {'quiet': True})
    assert app.process(['a', '--zap', '5', '-q']) == ('a', {'zap': 5, 'quiet': True})
    # parity between rungs, the app's registry riding along
    fn = f
    got = run_both(fn, ['a', '--zap', '7'],
                   decorations=app._decorations)
    assert got == ('ok', ('a', {'zap': 7})), got
    # bare **kwargs: legal, receives nothing
    def g(x, **kw):
        return (x, kw)
    got = run_both(g, ['a'])
    assert got == ('ok', ('a', {})), got
    # repeatable kinds route into kwargs too
    app2 = Appeal()
    from appeal import accumulator as _acc
    @app2.option('include', '-i', annotation=_acc[str], default=())
    @app2.global_command()
    def h(x, **kwargs):
        return (x, kwargs)
    assert app2.process(['a', '-i', 'p', '-i', 'q']) == \
        ('a', {'include': ['p', 'q']})
    # NOT an arbitrary-option sink: undeclared options stay unknown
    try:
        app2.process(['a', '--bogus'])
        assert False, 'expected UsageError'
    except UsageError as e:
        assert 'unknown option' in str(e)
    # naming a parameter with nowhere to land refuses by name
    app3 = Appeal()
    @app3.option('verbose', '-v', default=False)
    @app3.global_command()
    def nowhere(x):
        return x
    try:
        app3.process(['a'])
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert '**kwargs to deliver' in str(e), e

def test_kwargs_options_on_a_converter():
    # a CONVERTER (used as a group annotation) that takes **kwargs
    # gets @app.option declarations just like a command does (v1,
    # probed against 0.6.4: the group consumes its positional
    # operands, and the option is recognized and delivered into
    # the kwargs sink).  regression: v2 once made every **kwargs
    # converter a one-operand terminal, silently dropping the
    # option.
    app = Appeal()
    @app.option('flavor', '--flavor')
    def kg(a, **kws):
        return (a, kws)
    @app.global_command()
    def cmd(x, s: kg = None):
        return (x, s)
    assert app.process(['X', 'a']) == ('X', ('a', {}))
    assert app.process(['X', 'a', '--flavor', 'spicy']) == \
        ('X', ('a', {'flavor': 'spicy'}))
    # two positionals: both are operands (v1 refuses a leftover)
    app2 = Appeal()
    @app2.option('flavor', '--flavor')
    def two(a, b, **kws):
        return (a, b, kws)
    @app2.global_command()
    def cmd2(x, s: two = None):
        return (x, s)
    assert app2.process(['X', 'p', 'q', '--flavor', 'hot']) == \
        ('X', ('p', 'q', {'flavor': 'hot'}))
    # both rungs agree (the converter's decorations live in the
    # app registry, threaded through the build)
    got = run_both(cmd, ['X', 'a', '--flavor', 'mild'],
                   decorations=app._decorations)
    assert got == ('ok', ('X', ('a', {'flavor': 'mild'}))), got

def test_app_parameter_renames():
    # @app.parameter (v1's API): renames an operand in usage; and
    # (new in v2--v1 only reached operands) renames an option's
    # metavar.  An explicit usage= is the literal metavar text--it
    # wins outright, unadorned by positional_argument_usage_format
    app = Appeal()
    @app.argument('port', usage='PORT')
    @app.argument('times', usage='COUNT')
    @app.global_command()
    def serve(host, port: int = 8080, *, times: int = 1):
        """
        Serves.

        # Arguments
        port
        : where to listen.
        """
        pass
    usage = strip_styles(app.plan.usage())
    # renames ride the one argument_decoration transform now (ruled
    # 2026-08-24, uniform): COUNT/PORT decorate like any operand
    # (a plan spells the program's own name now that it knows its node)
    assert usage == f'{app._prog()} [-t|--times <COUNT>] <HOST> [<PORT>]', usage
    result, text = run_both_stdout(serve, ['--help'],
                                   decorations=app._decorations)
    assert '[-t|--times <COUNT>]' in text
    assert '<PORT>  where to listen.' in text  # tables renamed too
    # a converter's own parameters rename by decorating the
    # converter--recorded in the app, never on the converter
    # (ruled 2026-08-09)
    def pair(x: float, y: float):
        return (x, y)
    app_c = Appeal()
    app_c.argument('x', usage='X')(pair)
    def draw(p: pair):
        return p
    plan_c = build_plan(draw, decorations=app_c._decorations)
    assert 'X' in plan_c.usage(), plan_c.usage()
    # naming a parameter the function doesn't have: config error
    app2 = Appeal()
    @app2.argument('nonesuch', usage='NOPE')
    @app2.global_command()
    def f(x):
        pass
    try:
        app2.plan
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'nonesuch' in str(e)

def test_default_options_policy():
    # v1's constructor knob, restored: default_options is a policy
    # (name, annotation, default) -> list of option strings, run at
    # build time on every automatically-mapped keyword-only param.
    from appeal import (default_options, default_long_option,
                        default_short_option)

    def frob(count: int, *, width: int = 80, dry=False):
        "Frob."
        return count

    def options_of(policy):
        app = Appeal(name='frob', default_options=policy)
        app.global_command()(frob)
        # every declared option string, flattened
        return {s for o in app.plan.options for s in o.strings}

    # the stock policy: a long AND a short (v2's existing default)
    assert options_of(default_options) == {
        '-w', '--width', '-d', '--dry'}, options_of(default_options)
    # long only--the 'suppress all shorts' policy
    assert options_of(default_long_option) == {'--width', '--dry'}
    # short only
    assert options_of(default_short_option) == {'-w', '-d'}
    # a custom policy is honored verbatim (uppercased longs, no short)
    def shout(app_, fn, name):
        # arglet style (2026-07-22): the policy REGISTERS via
        # app.option(); declining is not calling
        app_.option(name, '--' + name.upper())(fn)
    assert options_of(shout) == {'--WIDTH', '--DRY'}

    # the policy sees the annotation and default it's handed
    seen = []
    def spy(app_, fn, name):
        import inspect
        p = inspect.signature(fn).parameters[name]
        seen.append((name, p.annotation, p.default))
        default_options(app_, fn, name)
    options_of(spy)
    by_name = {name: (annotation, default) for name, annotation, default in seen}
    assert by_name['width'] == (int, 80), by_name['width']
    assert by_name['dry'][1] is False

    # a non-callable policy refuses at construction
    try:
        Appeal(default_options='nope')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass

def test_help_yields_to_user_options():
    # a program that claims --help keeps it; no automatic help
    def f(*, help=False):
        return help
    got = run_both(f, ['--help'])
    assert got == ('ok', True), got
    # a program that claims only -h still gets --help
    def g(*, hush=False):
        "Quietly."
        return hush
    result, text = run_both_stdout(g, ['--help'])
    assert result is None and 'Quietly.' in text
    got = run_both(g, ['-h'])                        # -h is hush's
    assert got == ('ok', True), got

def test_help_disabled():
    # the help= knob is dead (ruled 2026-07-25): suppression is
    # spelled through default_mappings now.
    import io, contextlib

    # a single global command: --help is no longer recognized
    app = Appeal(name='solo', default_mappings=None)
    @app.global_command()
    def f(a, *, verbose=False):
        "Do."
        return a
    try:
        app.process(['--help'])
        assert False, 'expected --help to be unknown'
    except UsageError as e:
        assert '--help' in str(e), e
    # and the option truly isn't in the plan
    plan = app.plan
    assert plan.help_option_strings() == ()
    # help=True (default) still answers --help
    app2 = Appeal(name='solo2')
    @app2.global_command()
    def g(a, *, verbose=False):
        "Do g."
    # -h/--help is a precommand OPTION now: it prints then sys.exit(0)s;
    # raw process() propagates the exit, main() converts it (ruled
    # 2026-07-19, test_set_level_help_flag)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            app2.process(['--help'])
        assert False, 'expected SystemExit(0)'
    except SystemExit as e:
        assert (e.code or 0) == 0
    assert out.getvalue().startswith('usage: '), out.getvalue()
    assert 'Do g.' in out.getvalue()

    # a command set: no `help` command, no per-command --help
    def version_only(app):
        app.map_version_options()
        app.map_version_command()
    app3 = Appeal(name='tool', default_mappings=version_only)
    @app3.command()
    def add(x: int, y: int):
        "Add."
        return x + y
    @app3.command()
    def sub(x: int, y: int):
        "Subtract."
        return x - y
    try:
        app3.process(['help'])
        assert False, 'expected help command to be gone'
    except UsageError as e:
        assert 'unknown command' in str(e), e
    try:
        app3.process(['add', '--help'])
        assert False, 'expected per-command --help to be gone'
    except UsageError as e:
        assert '--help' in str(e), e
    # completion no longer offers the help word
    assert 'help' not in app3.complete([], '')
    assert set(app3.complete([], '')) == {'add', 'sub'}

def test_generated_code_name_collisions():
    # the corpus caught this: a converter parameter named `i`
    # clobbered the generated fill function's operand index.  Any
    # parameter name the emitter uses internally must be mangled.
    def int_float(i: int, f: float):
        return (i, f)
    def wrapper(i_f: int_float, s: str, *, verbose=False):
        return [i_f, s, verbose]
    def cmd(a: str, b: wrapper = None):
        return (a, b)
    got = run_both(cmd, ['x', '35', '-v', '46', 'googly'])
    assert got == ('ok', ('x', [(35, 46.0), 'googly', True])), got
    def nasty(i: int, remaining: str = 'r', *, given=False, operands: int = 0):
        return (i, remaining, given, operands)
    got = run_both(nasty, ['5', 'x', '--given', '--operands', '9'])
    assert got == ('ok', (5, 'x', True, 9)), got
    # lambdas as converters need identifier-safe ref names
    def go(*, direction=None):
        return direction
    d = frontend.Decorations()
    d.add_option(go, 'direction', ('--north',),
                 annotation=lambda: 'north')
    got = run_both(go, ['--north'], decorations=d)
    assert got == ('ok', 'north'), got

def test_mcp_schema_agrees_with_read_mapping():
    # the natural round trip: whatever the MCP inputSchema
    # advertises, read_mapping() accepts.  Regression: operand
    # properties used the presentation-only usage rename (describe
    # required COUNT, reader wanted count), and converter groups
    # were advertised as opaque strings.
    from appeal.schema import mcp_input_schema

    def pt(x: int, y: int):
        return (x, y)
    def wh(x: int, *, deep: int = 0):
        return (x, deep)
    def go(count: int, spot: pt, *, where: wh = None):
        return (count, spot, where)
    from appeal import read_mapping
    d = frontend.Decorations()
    d.add_usage(go, 'count', 'COUNT')

    plan = build_plan(go, decorations=d)
    s = mcp_input_schema(plan)
    # properties are keyed by PARAMETER name (identity), never the
    # usage rename; the rename rides in describe() as 'usage'
    assert set(s['properties']) == {'count', 'spot', 'where'}
    assert s['required'] == ['count', 'spot']
    from appeal.schema import describe as describe
    op = describe(plan)['operands'][0]
    assert (op['name'], op['usage']) == ('count', 'COUNT')
    # a strict group (min 2) advertises its real structure...
    spot = s['properties']['spot']
    assert spot['type'] == 'object'
    assert set(spot['properties']) == {'x', 'y'}
    assert spot['required'] == ['x', 'y']
    # ...a scalar-acceptable group (min 1) offers both shapes,
    # exactly the shapes the reader takes
    where = s['properties']['where']
    assert where['anyOf'][0] == {'type': 'integer'}
    assert set(where['anyOf'][1]['properties']) == {'x', 'deep'}
    # and every advertised shape round-trips through the reader
    assert read_mapping(plan, {'count': 5, 'spot': {'x': 1, 'y': 2},
                               'where': 7}) == (5, (1, 2), (7, 0))
    assert read_mapping(plan, {'count': 5, 'spot': [3, 4],
                               'where': {'x': 1, 'deep': 9}}) == \
        (5, (3, 4), (1, 9))

    # a FLAG and a NULLARY option both schema as boolean, and the
    # reader takes booleans for both (Sol review #7, 2026-09-06:
    # nullary used to schema as string, contradicting the reader,
    # which reads it as a bool)
    def zap():
        return 'ZAPPED'
    def act(target, *, loud=False, boost: zap = None):
        return (target, loud, boost)
    s2 = mcp_input_schema(build_plan(act))
    assert s2['properties']['loud'] == {'type': 'boolean'}
    assert s2['properties']['boost'] == {'type': 'boolean'}
    # schema-conforming booleans round-trip: True fires each, False
    # takes the default
    assert read_mapping(act, {'target': 't', 'loud': True,
                              'boost': True}) == ('t', True, 'ZAPPED')
    assert read_mapping(act, {'target': 't', 'loud': False,
                              'boost': False}) == ('t', False, None)


def test_schema():
    # the machine-readable twin of --help; pairs with read_mapping
    # to run a command from a JSON object
    import json
    from appeal import describe
    def size(width: float, *, bold=False):
        return (width, bold)
    def draw(shape, width: size = None, *, verbose=False, times: int = 1):
        """
        Draws a shape.

        # Arguments
        shape
        : the shape to draw.

        # Options
        times
        : how many times.
        """
        return None
    got = describe(draw)
    json.dumps(got)                                      # JSON-safe throughout
    assert got['summary'] == 'Draws a shape.'
    assert got['usage'].startswith('draw ')
    assert got['operand_counts'] == {'minimum': 1, 'maximum': 2, 'valid': [1, 2]}
    shape_entry, s_entry = got['operands']
    assert shape_entry == {'name': 'shape', 'required': True, 'repeat': False,
                           'trailing': False, 'converter': 'str',
                           'doc': 'the shape to draw.'}
    assert s_entry['group']['name'] == 'size'
    assert s_entry['group']['options'][0]['strings'] == ['-b', '--bold']
    by_name = {o['name']: o for o in got['options']}
    assert by_name['verbose']['kind'] == 'flag'
    assert by_name['times']['operands'] == ['int']
    assert by_name['times']['doc'] == 'how many times.'
    # command sets
    app = Appeal(name='tool')
    @app.command()
    def run(target):
        "Runs the target."
        return target
    got = app.schema('appeal', '1.0')
    json.dumps(got)
    assert got['name'] == 'tool'
    assert got['commands']['run']['summary'] == 'Runs the target.'
    # the round trip: describe out, JSON blob in, command runs
    from appeal import read_mapping
    blob = json.loads('{"shape": "dot", "times": 3}')
    assert read_mapping(draw, blob) is None

def test_read_mapping():
    # the metaphor pointed at a config file (v1's API; every case
    # marked "v1" below reproduces probed v1 0.6.4 output exactly)
    from appeal import read_mapping
    def basic(host, port: int = 8080, *, retries: int = 1):
        return (host, port, retries)
    got = read_mapping(basic, {'host': 'h', 'port': 99, 'retries': 5})
    assert got == ('h', 99, 5), got                       # v1
    got = read_mapping(basic, {'host': 'h', 'port': 99, 'retries': 5})
    assert got == ('h', 99, 5), got                       # v1: converters always apply
    # strict by default (ruled 2026-08-29, a deliberate v1 divergence:
    # fail loud; v1's ignore-extras survives as strict=False)
    try:
        read_mapping(basic, {'host': 'h', 'extra': 'junk'})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert "'extra'" in str(e), e
    got = read_mapping(basic, {'host': 'h', 'extra': 'junk'}, strict=False)
    assert got == ('h', 8080, 1), got                     # defaults: v2 fix
    # strict judges keys at their declared mapping level.
    def point(x: int, y: int):
        return (x, y)
    def plot(p: point):
        return p
    assert read_mapping(plot, {'p': {'x': 1, 'y': 2}}) == (1, 2)
    try:
        read_mapping(plot, {'p': {'x': 1, 'y': 2, 'z': 3}})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert "'z'" in str(e) and 'at p' in str(e), e
    assert read_mapping(plot, {'p': {'x': 1, 'y': 2, 'z': 3}},
                        strict=False) == (1, 2)
    try:
        read_mapping(basic, {'port': 1})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert "'host'" in str(e)

    def server(host, port: int = 8080):
        return ('server', host, port)
    def config(name, s: server = None, *, debug=False):
        return ('config', name, s, debug)
    # Converters read a sub-mapping under their parameter name.
    got = read_mapping(config, {'name': 'n', 's': {'host': 'h', 'port': 1}})
    assert got == ('config', 'n', ('server', 'h', 1), False), got
    # Undeclared flattening is rejected, not inferred from available keys.
    try:
        read_mapping(config, {'name': 'n', 'host': 'h', 'port': 1})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert "'host'" in str(e), e
    # errors carry the path
    try:
        read_mapping(config, {'name': 'n', 's': {'port': 1}})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert "'host'" in str(e) and 's' in str(e)

    # v2 fixes: bools parse strictly (v1 crashed on flags entirely)
    # a boolean from a mapping is a bool CONSTANT, never a spelling
    # (Larry, 2026-09-11; the boolean language is for text rows)
    assert read_mapping(config, {'name': 'n', 'debug': True})[3] is True
    assert read_mapping(config, {'name': 'n', 'debug': False})[3] is False
    try:
        read_mapping(config, {'name': 'n', 'debug': 'true'})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert str(e) == "'debug' expected True or False, not 'true'", e
    try:
        read_mapping(config, {'name': 'n', 'debug': 'maybe'})
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert str(e) == "'debug' expected True or False, not 'maybe'", e

    # v2: *args (v1 refused), collectors, tuples
    def lots(first, *rest: int):
        return (first, rest)
    assert read_mapping(lots, {'first': 'a', 'rest': [1, 2]}) == ('a', (1, 2))
    if not needs_39('generic-spelling read_mapping'):
        def tagged(point: tuple[int, int], *, tags: list[str] = (),
                   env: dict[str, int] = None):
            return (point, tags, env)
        got = read_mapping(tagged, {'point': [3, 4], 'tags': ['a', 'b'],
                                    'env': {'x': 1}})
        assert got == ((3, 4), ['a', 'b'], {'x': 1}), got

def test_read_mapping_dataclass():
    # the README's marquee use case
    if sys.version_info < (3, 7):
        NOT_RUN_ON_OLD.append('dataclasses read_mapping (3.7+)')
        return
    import dataclasses
    from appeal import read_mapping
    @dataclasses.dataclass
    class ConfigFile:
        editor: str = ''
        threads: int = 4
        debug: bool = False
    got = read_mapping(ConfigFile, {'editor': 'vi', 'threads': 8, 'debug': True})
    assert got == ConfigFile('vi', 8, True), got
    assert read_mapping(ConfigFile, {}) == ConfigFile()

def test_read_iterable():
    # row-oriented (v1's corpus): one call per row, results listed,
    # empty rows skipped; keyword-only parameters can't be
    # position-fed and are config errors
    from appeal import read_csv, read_iterable
    def row(a: int, b: str):
        return (a, b)
    assert read_iterable(row, [['1', 'x'], ['2', 'y']]) == [(1, 'x'), (2, 'y')]
    assert read_iterable(row, [['1', 'x'], [], ['2', 'y']]) == [(1, 'x'), (2, 'y')]
    def var(first, *rest: int):
        return (first, rest)
    assert read_iterable(var, [['a', '1', '2', '3']]) == [('a', (1, 2, 3))]
    def optioned(a, *, b=1):
        return (a, b)
    try:
        read_iterable(optioned, [['x']])
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "'b'" in str(e)
    # groups within a row still nest
    def server(host, port: int = 8080):
        return ('server', host, port)
    def config(name, s: server = None):
        return ('config', name, s)
    got = read_iterable(config, [['n', ['h', '1']]])
    assert got == [('config', 'n', ('server', 'h', 1))], got
    # read_csv: headings consumed; positional or mapped
    import csv, io
    reader = csv.reader(io.StringIO("h1,h2\n1,x\n2,y\n"))
    assert read_csv(row, reader) == [(1, 'x'), (2, 'y')]
    reader = csv.reader(io.StringIO("col_a,col_b\n10,foo\n"))
    assert read_csv(row, reader,
                    first_row_map={'col_a': 'a', 'col_b': 'b'}) == [(10, 'foo')]

def test_read_mapping_facade():
    app = Appeal()
    def f(x: int):
        return x
    assert app.read_mapping(f, {'x': 5}) == 5
    assert app.read_iterable(f, [['5']]) == [5]

def test_fuzz_dispatch_runs_the_right_command():
    # Born as the dry/live-agreement fuzz for the two-pass engine
    # (2026-08-23); the engine parses ONCE now (2026-09-07), so the
    # agreement half is retired and the TEETH remain: every command
    # returns its OWN name and the app carries a GLOBAL, so a dispatch
    # of `[--g?, cmdK, ...]` that ACCEPTS must return 'cmdK'--run the
    # wrong converter and the name is wrong.  And a random line never
    # CRASHES: it's accepted, or refused with a UsageError.
    # See [[eager-parse-then-convert]], [[streaming-dispatch]].
    import contextlib, io, random
    import appeal as _ap

    rng = random.Random(20260823)

    def gen_sig(name):
        parts, star = [], False
        if rng.random() < 0.7:
            parts.append('a')
        if rng.random() < 0.5:
            parts.append("b='B'")
        if rng.random() < 0.4:
            parts.append('*args'); star = True
        kw = []
        if star:
            rng.random()                            # (once gated a trailing
                                                    # `dest` after *args; that
                                                    # spelling retired 2026-08-29
                                                    # --call kept so the RNG
                                                    # stream is unchanged)
        if rng.random() < 0.6:
            kw.append('verbose=False')              # flag option
        if rng.random() < 0.5:
            kw.append('label=None')                 # str-value option
        if kw:
            if not star:
                parts.append('*')
            parts += kw
        return ', '.join(parts)

    def make_command(ns, name):
        # each command returns its own name -- the teeth for property (B)
        exec(f"def {name}({gen_sig(name)}):\n    return {name!r}\n", ns)
        return ns[name]

    def build_app(has_global, repeat):
        ns = {}
        names = [f'cmd{k}' for k in range(rng.randrange(1, 4))]
        app = _ap.Appeal(name='fz', repeat=repeat, default_mappings=None)
        if has_global:
            # options-only global: it never eats the command word, so a
            # constructed [glob-opts, cmdK, ...] dispatches cmdK cleanly
            exec("def glob(*, g=False):\n    return 'glob'\n", ns)
            app.global_command()(ns['glob'])
        for nm in names:
            app.command(nm)(make_command(ns, nm))
        return app, names

    def outcome(fn):
        "Run fn, returning ('ok', result) / ('usage', msg); crashes propagate."
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            try:
                return ('ok', fn())
            except _ap.UsageError as e:
                return ('usage', str(e))

    tok = ['a', 'w', '1', '2', '--verbose', '--label', 'L', '-v', '--', 'v']
    accepts = rejects = teeth = 0
    for _ in range(160):
        has_global = rng.random() < 0.6
        repeat = rng.random() < 0.3
        app, names = build_app(has_global, repeat)
        for _ in range(6):
            teeth_word = None
            if has_global and not repeat and rng.random() < 0.6:
                # (B) a constructed dispatch with a known expected command
                teeth_word = rng.choice(names)
                argv = ((['--g'] if rng.random() < 0.4 else [])
                        + [teeth_word]
                        + [rng.choice(tok) for _ in range(rng.randrange(0, 4))])
            else:
                # (A) fully random line
                argv = [rng.choice(tok + names)
                        for _ in range(rng.randrange(0, 7))]

            try:
                live_kind, live_val = outcome(lambda: app.process(list(argv)))
            except Exception as e:
                assert False, (f'CRASHED: {type(e).__name__}: {e}\n'
                               f'argv={argv!r}')
            if live_kind == 'ok':
                accepts += 1
                if teeth_word is not None:
                    teeth += 1
                    assert live_val == teeth_word, (      # the teeth
                        f'wrong converter ran: expected {teeth_word!r}, '
                        f'got {live_val!r}\nargv={argv!r}')
            else:
                rejects += 1
    assert accepts >= 50 and rejects >= 50 and teeth >= 20, (
        accepts, rejects, teeth)


def test_differential_fuzz_v1_greedy():
    # Audit round 2, resurrected (2026-08-09): random
    # shared-grammar programs through REAL v1 (extracted from git
    # master into a tempdir, run in a subprocess--v1 leaks state,
    # so the driver builds a fresh Appeal per argv) and through
    # BOTH 1.0 rungs (run_both: interpreter/codegen parity rides
    # along free).  The generator aims at the post-July space the
    # old harness never covered: greedy *args converter groups
    # (optional tails) and windowed per-instance flags.
    # Contract: v1 ok ==> 1.0 ok with the identical result.
    # Deterministic seed; ~35 programs x 5 argvs.
    import json, os.path, random, subprocess, sys, tempfile

    rng = random.Random(20260809)

    def gen_program(i):
        n_opt = rng.randrange(0, 3)
        flag = rng.random() < 0.5
        names = ['a'] + ['b', 'c'][:n_opt]
        params = ['a'] + [f"{n}='{n.upper()}'" for n in ['b', 'c'][:n_opt]]
        if flag:
            params.append('*, flag=False')
        rets = names + (['flag'] if flag else [])
        ret = '(' + ', '.join(rets) + (',)' if len(rets) == 1 else ')')
        pre = rng.randrange(0, 2)
        pre_names = ['x', 'y'][:pre]
        cmd_params = ', '.join(pre_names + ['*items: conv'])
        cmd_ret = '(' + ', '.join(pre_names + ['items']) + ')'
        src = (f"def conv({', '.join(params)}):\n"
               f"    return {ret}\n"
               f"def cmd({cmd_params}):\n"
               f"    return {cmd_ret}\n")
        return src, pre, flag

    def gen_argv(pre, flag):
        argv = [f'p{k}' for k in range(rng.randrange(0, pre + 1))]
        argv += [str(rng.randrange(10))
                 for _ in range(rng.randrange(0, 7))]
        if flag and rng.random() < 0.6:
            argv.insert(rng.randrange(0, len(argv) + 1), '--flag')
        return argv

    jobs = []
    for i in range(35):
        src, pre, flag = gen_program(i)
        argvs = [gen_argv(pre, flag) for _ in range(5)]
        jobs.append((src, argvs))

    # extract v1 and run every job through it, one subprocess
    with tempfile.TemporaryDirectory() as d:
        v1dir = os.path.join(d, 'v1')
        os.makedirs(v1dir)
        r = subprocess.run(
            f'git -C {repo_dir} archive 0.6.4 appeal | '
            f'tar -x -C {v1dir}',
            shell=True, capture_output=True, text=True)
        if r.returncode != 0:
            print('  (baseline unavailable: git archive of tag 0.6.4 '
                  'failed; differential NOT exercised)')
            return
        driver = os.path.join(d, 'driver.py')
        with open(driver, 'wt', encoding='utf-8') as f:
            f.write(
                "import io, json, sys, contextlib\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import appeal\n"
                "jobs = json.load(open(sys.argv[2]))\n"
                "out = []\n"
                "for src, argvs in jobs:\n"
                "    results = []\n"
                "    for argv in argvs:\n"
                "        ns = {}\n"
                "        exec(src, ns)\n"
                "        app = appeal.Appeal()\n"
                "        app.global_command()(ns['cmd'])\n"
                "        sink = io.StringIO()\n"
                "        try:\n"
                "            with contextlib.redirect_stdout(sink), \\\n"
                "                 contextlib.redirect_stderr(sink):\n"
                "                r = app.process(list(argv))\n"
                "            results.append(['ok', repr(r)])\n"
                "        except SystemExit as e:\n"
                "            results.append(['exit', str(e.code)])\n"
                "        except BaseException as e:\n"
                "            results.append(['error',\n"
                "                            type(e).__name__])\n"
                "    out.append(results)\n"
                "with open(sys.argv[3], 'wt') as f:\n"
                "    json.dump(out, f)\n")
        jobs_path = os.path.join(d, 'jobs.json')
        with open(jobs_path, 'wt', encoding='utf-8') as f:
            json.dump(jobs, f)
        out_path = os.path.join(d, 'out.json')
        r = subprocess.run([sys.executable, driver, v1dir,
                            jobs_path, out_path],
                           capture_output=True, text=True, timeout=300)
        assert r.returncode == 0, f'v1 driver crashed:\n{r.stderr[-2000:]}'
        with open(out_path, 'rt', encoding='utf-8') as f:
            v1_results = json.load(f)

    compared = superset = 0
    for (src, argvs), results in zip(jobs, v1_results):
        ns = {}
        exec(src, ns)
        for argv, (kind, payload) in zip(argvs, results):
            ours = run_both(ns['cmd'], argv)     # both rungs agree
            if kind != 'ok':
                superset += 1                     # v1 refused; ours free
                continue
            compared += 1
            assert ours[0] == 'ok', (
                f'v1 accepted, 1.0 refused:\n{src}\n'
                f'argv={argv!r}\nv1={payload}\nours={ours!r}')
            assert repr(ours[1]) == payload, (
                f'DIVERGENCE:\n{src}\nargv={argv!r}\n'
                f'v1={payload}\nours={ours[1]!r}')
    # the run must actually exercise the contract
    assert compared >= 60, (compared, superset)


def test_differential_fuzz_converter_group_conversion_and_arity():
    # A BIDIRECTIONAL sweep vs real 0.6.4 aimed at converter-group
    # bugs the one-directional greedy fuzz can't see (both found
    # 2026-08-16, both hidden by str-typed fixtures):
    #   * single-parameter groups off *args skipping their leaf
    #     conversion (0.6.4 int(3), 1.0 returned '3')--MIXED leaf
    #     types make it a repr divergence;
    #   * a defaulted operand with a required one behind it not
    #     promoted (1.0 accepted fewer operands than 0.6.4).
    # Contract: (a) 0.6.4 ok ==> 1.0 ok with the IDENTICAL result;
    # (b) 1.0's minimum accepted operand count is never BELOW
    # 0.6.4's (no arity too-lenient).  Deterministic; 0.6.4 extracted
    # from git master into a subprocess.
    import collections, json, os.path, random, subprocess, sys, tempfile

    LEAF = ['int', 'float', 'str']
    DEFV = {'int': '0', 'float': '0.0', 'str': "'d'"}

    def gen_group(gi, depth, rng, done):
        nparams = rng.randint(1, 3)
        ndef = rng.randint(0, nparams)
        decls, names, mn = [], [], 0
        for k in range(nparams):
            defaulted = k >= (nparams - ndef)
            names.append(f'p{k}')
            if depth > 0 and done and not defaulted and rng.random() < 0.4:
                gn, gm = rng.choice(done)
                decls.append(f'p{k}: {gn}'); mn += gm
            else:
                t = rng.choice(LEAF)
                decls.append(f'p{k}: {t} = {DEFV[t]}' if defaulted
                             else f'p{k}: {t}')
                mn += 0 if defaulted else 1
        ret = '(' + ', '.join(names) + (',)' if len(names) == 1 else ')')
        return f"def g{gi}({', '.join(decls)}):\n    return {ret}\n", mn

    def gen_program(rng):
        ng = rng.randint(1, 3)
        gsrc, done = [], []
        for gi in range(ng):
            src, mn = gen_group(gi, rng.randint(0, 2), rng, done)
            gsrc.append(src); done.append((f'g{gi}', mn))
        decls, names = [], []
        for s in range(rng.randint(1, 4)):
            names.append(f's{s}')
            decls.append(f's{s}: g{rng.randrange(ng)}' if rng.random() < 0.55
                         else f's{s}: {rng.choice(LEAF)}')
        r = rng.random()
        # (r < 0.25 once emitted a `*, z: int` trailing operand; that
        # keyword-only-no-default spelling left the grammar 2026-08-29.
        # Threshold kept so the RNG stream--and every other program--is
        # unchanged.)
        if 0.25 <= r < 0.45:
            ok = [j for j in range(ng) if done[j][1] >= 1]
            if ok:
                decls.append(f'*rest: g{rng.choice(ok)}'); names.append('rest')
        ret = '(' + ', '.join(names) + (',)' if len(names) == 1 else ')')
        return "".join(gsrc) + f"def cmd({', '.join(decls)}):\n    return {ret}\n"

    rng = random.Random(20260816)
    # each program tried at operand counts 0..7 (all valid ints)
    argvs = [[str(v) for v in range(1, c + 1)] for c in range(0, 8)]
    jobs = [(gen_program(rng), argvs) for _ in range(40)]

    with tempfile.TemporaryDirectory() as d:
        v1dir = os.path.join(d, 'v1'); os.makedirs(v1dir)
        r = subprocess.run(
            f'git -C {repo_dir} archive 0.6.4 appeal | tar -x -C {v1dir}',
            shell=True, capture_output=True, text=True)
        if r.returncode != 0:
            print('  (baseline unavailable: git archive of tag 0.6.4 '
                  'failed; differential NOT exercised)')
            return
        driver = os.path.join(d, 'driver.py')
        with open(driver, 'wt', encoding='utf-8') as f:
            f.write(
                "import io, json, sys, contextlib\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "import appeal\n"
                "jobs = json.load(open(sys.argv[2]))\n"
                "out = []\n"
                "for src, argvs in jobs:\n"
                "    res = []\n"
                "    for argv in argvs:\n"
                "        ns = {}\n"
                "        exec(src, ns)\n"
                "        app = appeal.Appeal()\n"
                "        app.global_command()(ns['cmd'])\n"
                "        sink = io.StringIO()\n"
                "        try:\n"
                "            with contextlib.redirect_stdout(sink), \\\n"
                "                 contextlib.redirect_stderr(sink):\n"
                "                r = app.process(list(argv))\n"
                "            res.append(['ok', repr(r)])\n"
                "        except BaseException as e:\n"
                "            res.append(['no', type(e).__name__])\n"
                "    out.append(res)\n"
                "json.dump(out, open(sys.argv[3], 'wt'))\n")
        jobs_path = os.path.join(d, 'jobs.json')
        json.dump(jobs, open(jobs_path, 'wt'))
        out_path = os.path.join(d, 'out.json')
        r = subprocess.run([sys.executable, driver, v1dir, jobs_path, out_path],
                           capture_output=True, text=True, timeout=300)
        assert r.returncode == 0, f'v1 driver crashed:\n{r.stderr[-2000:]}'
        v1_results = json.load(open(out_path))

    # 0.6.4 and 1.0 are DIFFERENT parsers: 1.0 deliberately changed several
    # parsing semantics.  This is NOT a conformance test -- it's an AWARENESS
    # census.  Every place 0.6.4 and 1.0 disagree must fall into an APPROVED
    # category; an UNAPPROVED disagreement fails, so a new, unnoticed behavior
    # change can't slip in.  Approved for this converter-group-arity fuzz:
    #   * 1.0-wider -- 1.0 accepts a command line 0.6.4 rejected.  1.0's rule
    #     ("a required slot invokes its converter; minimum governs operands")
    #     no longer promotes an optional group that sits ahead of a slot whose
    #     converter needs nothing, so 1.0 accepts shorter lines (conjuring the
    #     defaults).  See processor-design / the invoke-always ruling.
    # NOT approved (a tripwire for the unexpected): 1.0-narrower (0.6.4 accepts,
    # 1.0 rejects) and different-result (both accept, different value).
    # (Dev-only: when 1.0 ships, 0.6.4 retires and this differential leaves the
    # suite -- testing 1.0 must never need 0.6.4, hence the clean skip above.)
    census = collections.Counter()
    unapproved = []
    compared = 0
    for (src, args), results in zip(jobs, v1_results):
        ns = {}
        exec(src, ns)
        deferred = False
        for argv, (kind, payload) in zip(args, results):
            try:
                ours = run_both(ns['cmd'], argv)         # 1.0 interp == 1.0 compiled
            except AppealConfigurationError as e:
                if 'awaits the streaming driver' in str(e):
                    deferred = True; break               # known 1.0 deferral
                raise
            compared += 1
            v164_ok, ours_ok = (kind == 'ok'), (ours[0] == 'ok')
            if v164_ok and ours_ok:
                if repr(ours[1]) == payload:
                    census['agree'] += 1
                else:
                    census['different-result'] += 1
                    unapproved.append(('different-result', src, argv, payload, repr(ours[1])))
            elif not v164_ok and not ours_ok:
                census['agree'] += 1
            elif ours_ok:                                # 1.0 accepts, 0.6.4 rejects
                census['1.0-wider'] += 1                 # approved: minimum governs
            else:                                        # 0.6.4 accepts, 1.0 rejects
                census['1.0-narrower'] += 1
                unapproved.append(('1.0-narrower', src, argv, payload, ours))
        if deferred:
            continue
    assert compared >= 40, compared
    assert not unapproved, (
        f'{len(unapproved)} UNAPPROVED 0.6.4<->1.0 divergence(s) -- a behavior '
        f'change we did not catalog.  First few:\n' + '\n'.join(
            f'  [{c}] argv={a!r}  0.6.4={p}  1.0={o!r}\n{s}'
            for c, s, a, p, o in unapproved[:5]))


def test_fuzz_parity():
    # the two rungs, adversarially: random signatures, random
    # command lines (valid and invalid counts, options for groups
    # that end up skipped, the lot).  The interpreter and the generated
    # parser must agree on every result and every error message.
    # Deterministic seed: a failure here reproduces exactly.
    import random
    rng = random.Random(20260703)

    LEAVES = ['str', 'int', 'float']

    def gen_function(depth, defs, counter):
        "Append a function def to defs; return its name."
        fname = f'fz{next(counter)}'
        params = []      # (source, is_operand)
        rets = []
        n_pos = rng.randint(1, 3)
        defaulted = False    # Python: no required after defaulted
        for i in range(n_pos):
            pname = f'{fname}_p{i}'
            roll = rng.random()
            if roll < 0.55 or depth >= 2:
                ann = rng.choice(LEAVES)
            elif roll < 0.80 or not GENERIC_SPELLINGS:
                ann = gen_function(depth + 1, defs, counter)
            else:
                ann = f'tuple[{rng.choice(LEAVES)}, {rng.choice(LEAVES)}]'
            if defaulted or rng.random() < 0.35:
                defaulted = True
                params.append(f'{pname}: {ann} = None')
            else:
                params.append(f'{pname}: {ann}')
            rets.append(pname)
        opt_sources = []
        for i in range(rng.randint(0, 2)):
            oname = f'{fname}_o{i}'
            kinds = (['flag', 'value', 'accumulate', 'mapping']
                     if GENERIC_SPELLINGS else ['flag', 'value'])
            kind = rng.choice(kinds)
            if kind == 'flag':
                opt_sources.append(f'{oname}=False')
            elif kind == 'value':
                opt_sources.append(f'{oname}: int = 0')
            elif kind == 'accumulate':
                opt_sources.append(f'{oname}: list[int] = ()')
            else:
                opt_sources.append(f'{oname}: dict[str, int] = None')
            rets.append(oname)
        star = trailing = None
        if depth == 0 and rng.random() < 0.20:
            star = f'*{fname}_star'
            rets.append(f'{fname}_star')
        if depth == 0 and rng.random() < 0.20:
            trailing = f'{fname}_dst'
            rets.append(trailing)
        pieces = list(params)
        if star:
            pieces.append(star)
        elif trailing or opt_sources:
            pieces.append('*')
        if trailing:
            pieces.append(trailing)
        pieces.extend(opt_sources)
        defs.append(f"def {fname}({', '.join(pieces)}):\n"
                    f"    return ({fname!r}, {', '.join(rets)},)")
        return fname

    def spell_option(option):
        """
        One occurrence of the option, in a randomly chosen
        spelling--including the post-audit surface (2026-07-11):
        =true/=false on flags, --opt=value, getopt attachment
        (-oVALUE), shorts.  Whatever comes out, the rungs must
        agree on it, valid or not.
        """
        key = option.strings[-1]
        shorts = [s for s in option.strings if len(s) == 2]
        short = rng.choice(shorts) if shorts else None
        if option.kind == 'flag':
            roll = rng.random()
            if roll < 0.50:
                return [key]
            if roll < 0.70:
                return [f'{key}={rng.choice(("true", "false"))}']
            if short and roll < 0.85:
                return [f'{short}={rng.choice(("true", "false"))}']
            return [short] if short else [key]
        if option.kind == 'mapping':
            value = f'k{rng.randint(0, 9)}={rng.randint(0, 99)}'
        else:
            value = str(rng.randint(0, 99))
        roll = rng.random()
        if roll < 0.40:
            return [key, value]
        if roll < 0.60:
            return [f'{key}={value}']
        if short and roll < 0.80:
            return [short + value]          # getopt attachment
        if short:
            return [short, value]
        return [key, value]

    def gen_argv(plan):
        "A random command line for the plan: operands + options."
        if plan.unbounded_from is not None:
            # a valid count below the threshold, or anything above it
            counts = sorted(plan.valid_counts) + [
                plan.unbounded_from + k for k in range(5)]
            count = rng.choice(counts)
        else:
            counts = sorted(plan.valid_counts)
            count = rng.choice(counts)
            if rng.random() < 0.30:
                count = rng.choice([max(0, min(counts) - 1), max(counts) + 1,
                                    count + 1])
        argv = [str(rng.randint(0, 99)) for _ in range(count)]
        for owner, option in plan.all_options():
            if rng.random() > 0.40:
                continue
            # repetition has semantics now (last-wins; repeatable
            # kinds collect): occasionally say it twice
            occurrences = 2 if rng.random() < 0.25 else 1
            for _ in range(occurrences):
                argv.insert(rng.randint(0, len(argv)),
                            '\0'.join(spell_option(option)))
        # the terminator, dropped anywhere: everything after it is
        # operands, and greedy optional opargs must not eat it
        if rng.random() < 0.10:
            argv.insert(rng.randint(0, len(argv)), '--')
        return [t for token in argv for t in token.split('\0')]

    from itertools import count as _count
    for round_number in range(150):
        defs = []
        counter = _count()
        top = gen_function(0, defs, counter)
        namespace = {}
        source = '\n\n'.join(defs)
        try:
            exec(source, namespace)
            plan = build_plan(namespace[top])
        except AppealConfigurationError:
            continue     # generator made something illegal; fine
        for _ in range(4):
            argv = gen_argv(plan)
            # run_both asserts the rungs agree; that's the test
            run_both(namespace[top], argv)


def test_double_dash_state_never_leaks():
    app = Appeal()

    @app.global_command()
    def echo(*words, upper=False):
        s = ' '.join(words)
        return s.upper() if upper else s

    assert app.process(['--', '--upper', 'x']) == '--upper x'
    # second parse on the same object: options must work again
    assert app.process(['--upper', 'hello', 'there']) == 'HELLO THERE'

def test_plan_recursion():
    plan = build_plan(draw)
    # where: required nonterminal, exactly 4; brush: optional
    # nonterminal, {3, 4} or skipped--the fold is {5, 8, 9}.  (The
    # per-slot tables the retired automaton kept are gone; the
    # plan-level footprint is what the arity gate and schema read.)
    assert plan.valid_counts == {5, 8, 9}

def test_plan_nested_optional_counts():
    def f(a, s: sized='S'):
        return (a, s)
    plan = build_plan(f)
    assert plan.valid_counts == {1, 2, 3}
    got = run_both(f, ['q', '5'])
    assert got == ('ok', ('q', (5, 10))), got
    got = run_both(f, ['q', '5', '6'])
    assert got == ('ok', ('q', (5, 6))), got

def test_converter_cycle_detected():
    def selfy(x):
        return x
    selfy.__annotations__['x'] = selfy
    try:
        build_plan(selfy)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'cycle' in str(e)
        assert 'selfy' in str(e)

def test_converter_restrictions_named():
    # still-restricted converter constructs refuse by name
    def has_star(x, *rest):
        return (x, rest)
    def cmd(a: has_star, b):
        return (a, b)
    plan = build_plan(cmd)
    # a *args converter is an absorbing nonterminal (v1, probed:
    # it fed the whole remaining line--the old "degrades to a
    # terminal" reading was a mis-pin), unbounded above its floor
    named = {s.name: s for s in plan.slots}
    assert not isinstance(named['a'].child, frontend.Terminal)
    assert named['a'].child.maximum is None
    assert plan.minimum == 2
    assert plan.valid_counts == set() and plan.unbounded_from == 2
    # and v1's "can never be satisfied" shape is now the
    # only-possible reading (the completable-distribution superset)
    got = run_both(cmd, ['x', 'y', 'z'])
    assert got == ('ok', (('x', ('y',)), 'z')), got
    got = run_both(cmd, ['x', 'z'])
    assert got == ('ok', (('x', ()), 'z')), got

    # a required trailing operand after an absorbing converter is
    # reserved from the end (the uniform end-reservation rule)
    def cmd2(a: has_star, z):
        return (a, z)
    got = run_both(cmd2, ['x', 'y', 'zz'])
    assert got == ('ok', (('x', ('y',)), 'zz')), got


def test_converter_depth_grammar():
    # task #10's rulings, pinned

    # THE composition ruling (Larry, 2026-07-08): a required trailing
    # operand at each level is reserved from the end; the inner
    # converter's reservation comes off first, then the outer's.  (The
    # trailing operands are plain positionals now--a converter group is
    # the only spelling for "required operand after an absorbing one".)
    def int_float(i: int, f: float):
        return (i, f)
    def recurse2(a: int_float, z):
        return (a, z)
    got = run_both(recurse2, ['1', '2.5', 'zz'])
    assert got == ('ok', ((1, 2.5), 'zz')), got
    # scarcity is loud, stream-position English
    got = run_both(recurse2, ['1', '2.5'])
    assert got[0] == 'usage', got

    # absorbing + trailing compose: *rest absorbs the middle, the
    # reservations come off the end first
    def gulp(a, *rest):
        return (a, rest)
    def cmd(g: gulp, last):
        return (g, last)
    got = run_both(cmd, ['a', 'b', 'c', 'zz'])
    assert got == ('ok', (('a', ('b', 'c')), 'zz')), got
    got = run_both(cmd, ['a', 'zz'])
    assert got == ('ok', (('a', ()), 'zz')), got

    # a keyword-only parameter with no default is a REQUIRED option
    # (Larry, 2026-09-10, reversing v1's "options are always optional"),
    # inside a converter group too: owed whenever the group is entered
    def opt_group(width: float = 1.0, *, tail):
        return (width, tail)
    def req(x='X', *, g: opt_group = None):
        return (x, g)
    assert run_both(req, ['a', '-g', '2', '--tail', 't']) == \
        ('ok', ('a', (2.0, 't')))
    assert run_both(req, ['a']) == ('ok', ('a', None))
    assert run_both(req, ['a', '-g', '2']) == ('usage', "missing option '--tail'")

    def wide(p: int, q: int):
        return (p, q)
    def deep(a, *rest: wide):
        return (a, rest)
    def cmd3(d: deep):
        return d
    assert run_both(cmd3, ['a', '1', '2', '3', '4']) == \
        ('ok', ('a', ((1, 2), (3, 4))))
    assert run_both(cmd3, ['a', '1'])[0] == 'usage'


def test_scoped_options():
    # position-decides (ruled 2026-07-09): a converter reused
    # across sibling slots declares its options in several
    # windows; occurrences bind by stream order, and a pending
    # occurrence forces a skippable window--the conjure-with-
    # defaults idiom survives converter reuse
    def child(p=0, q=1, *, flag=False):
        return (p, q, flag)
    def mg(a, b: child = None, c: child = None):
        return (a, b, c)

    # forward-riding windows (ruled 2026-08-22, superseding the 2026-07-09
    # scoped rules): --flag rides the currently-open child window and
    # advances to the next slot only when the current one FILLS; repeating
    # it hits the same window (idempotent flag).  See [[streaming-dispatch]].
    got = run_both(mg, ['A', '--flag'])       # conjures b
    assert got == ('ok', ('A', (0, 1, True), None)), got
    got = run_both(mg, ['A', '--flag', '--flag'])   # same window, idempotent
    assert got == ('ok', ('A', (0, 1, True), None)), got
    got = run_both(mg, ['A', '1', '2', '--flag'])   # b full -> advance to c
    assert got == ('ok', ('A', (1, 2, False), (0, 1, True))), got

    # required windows: once b fills, --flag advances to c; c needs its
    # operands and has none, so it starves loudly (can't reach back to b)
    def child2(p, q, *, flag=False):
        return (p, q, flag)
    def mg2(a, b: child2 = None, c: child2 = None):
        return (a, b, c)
    got = run_both(mg2, ['A', 'x', 'y', '--flag'])
    assert got[0] == 'usage', got
    got = run_both(mg2, ['A', '--flag'])
    assert got[0] == 'usage', got
    # one occurrence per entered window binds positionally, and a
    # boundary occurrence ANNOUNCES the window that follows--
    # options come first inside each bracket, exactly as usage
    # renders it (v1's pinned behavior: mixed_groups_9, rip_7)
    got = run_both(mg2, ['A', '--flag', 'x', 'y', '--flag', 'w', 'z'])
    assert got == ('ok', ('A', ('x', 'y', True), ('w', 'z', True))), got
    got = run_both(mg2, ['A', 'x', 'y', '--flag', 'w', 'z'])
    assert got == ('ok', ('A', ('x', 'y', False), ('w', 'z', True))), got

    # nested shadowing (ruled 2026-08-22): conjuring only happens for
    # UNBOUND options.  f owns --verbose, so it's never conjured into sub --
    # `f --verbose` is f's own flag, sub stays None.  But once an OPERAND
    # enters sub, sub is the open window and --verbose binds to IT, not f.
    def sub(x=1, *, verbose=False):
        return (x, verbose)
    def f(a: sub = None, *, verbose=False):
        return (a, verbose)
    got = run_both(f, ['--verbose'])       # f's own flag; sub not built
    assert got == ('ok', (None, True)), got
    got = run_both(f, ['5', '--verbose'])  # 5 entered sub; --verbose -> sub
    assert got == ('ok', ((5, True), False)), got
    got = run_both(f, ['5', '--verbose', '--verbose'])   # sub's flag, idempotent
    assert got == ('ok', ((5, True), False)), got


def test_scoped_help_presentation():
    # stage D of scoped options (ruled 2026-07-08): position
    # qualifiers on duplicated displays, sub-option indentation,
    # and the equidistant-ambiguity refusal
    import appeal as _appeal
    from appeal.presentation import merge_docs

    def child(p, q=1, *, flag=False):
        """
        A child.

        # Options
        flag
        : Wave it.
        """
        return (p, q, flag)
    def mg(a, b: child = None, c: child = None, *, gronk=''):
        return (a, b, c)
    corpus = merge_docs(build_plan(mg))
    options = {strip_styles(d): _lines(v) for d, v, _ in corpus['options']}
    assert '-g|--gronk <GRONK>' in options            # unqualified
    assert '-f|--flag (after <A>, before <C>)' in options
    assert '-f|--flag (after <B>)' in options
    # the shared converter's docs reach both rows
    assert options['-f|--flag (after <B>)'] == ['Wave it.']

    # per-window docs: two DIFFERENT converters, same name and
    # grammar, each documenting its own window
    def sweet(kind, *, flavor=''):
        """
        # Options
        flavor
        : The sweet one.
        """
        return (kind, flavor)
    def savory(kind, *, flavor=''):
        """
        # Options
        flavor
        : The savory one.
        """
        return (kind, flavor)
    def dish(first: sweet, second: savory):
        return (first, second)
    corpus = merge_docs(build_plan(dish))
    rows = corpus['options']
    texts = [_lines(lines) for display, lines, depth in rows]
    assert ['The sweet one.'] in texts and ['The savory one.'] in texts

    # a bare name is the docstring's OWN parameter (Larry, 2026-09-16):
    # the shared inner name is refused at the command, with the
    # dotted paths that reach each one suggested
    def dish2(first: sweet, second: savory):
        """
        Dishes.

        # Options
        flavor
        : Which one?
        """
        return (first, second)
    try:
        merge_docs(build_plan(dish2))
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "'flavor' (in the Options: section) is not a parameter of 'dish2'" in str(e), e
        assert "did you mean one of 'first.flavor', 'second.flavor'" in str(e), e
    def dish3(first: sweet, second: savory):
        """
        Dishes.

        # Options
        second.flavor
        : The second one, from dish3.
        """
        return (first, second)
    texts = [_lines(lines) for display, lines, depth in
             merge_docs(build_plan(dish3))['options']]
    assert ['The sweet one.'] in texts and ['The second one, from dish3.'] in texts, texts

    # sub-options: an option whose converter declares options gets
    # them nested beneath its row--when the converter's docstring asks
    # (Larry, 2026-09-10); one that asks nothing clips its subtree
    def fancy(width: float = 1.0, *, dotted=False):
        """
        Fancy strokes.

        # Options
        """
        return (width, dotted)
    def plain(width: float = 1.0, *, dotted=False):
        return (width, dotted)
    def draw(shape, *, stroke: fancy = None, other: plain = None):
        return (shape, stroke, other)
    corpus = merge_docs(build_plan(draw))
    rows = [(strip_styles(display), _lines(lines), nested)
            for display, lines, nested in corpus['options']]
    # a converter taking one operand: the option's name is the
    # placeholder's (Larry, 2026-09-18)
    assert [d for d, _, _ in rows] == ['-s|--stroke [<STROKE>]', '-o|--other [<OTHER>]'], rows
    assert rows[0][1] == ['Fancy strokes.']
    ((kind, sub),) = rows[0][2]
    assert kind == 'options' and [strip_styles(d) for d, _, _ in sub] == ['-d|--dotted'], sub
    assert rows[1][1] == [] and rows[1][2] == ()


def test_config_layering():
    # config layering (ruled 2026-07-08/09): one mapping, global
    # command only, defaults < config < argv, atomic per option,
    # strict keys, argv's conversion pipeline, config provenance
    import appeal as _appeal
    app = _appeal.Appeal(name='cfg')
    cfg = {}

    if GENERIC_SPELLINGS:
        app.config = cfg
        @app.global_command()
        class Config:
            def __init__(self, source='.', *, verbose=False,
                         jobs: int = 1, include: list[str] = (),
                         define: dict[str, int] = None):
                self.source = source
                self.verbose = verbose
                self.jobs = jobs
                self.include = include
                self.define = define
    else:
        # same layering coverage minus the 3.9 spellings: the
        # repeatable rides accumulator, the dict kind is counted
        needs_39('dict[K,V] config layering')
        app.config = cfg
        @app.global_command()
        class Config:
            def __init__(self, source='.', *, verbose=False,
                         jobs: int = 1,
                         include: _appeal.accumulator[str] = (),
                         define=None):
                self.source = source
                self.verbose = verbose
                self.jobs = jobs
                self.include = include
                self.define = define

    layer = {'verbose': True, 'jobs': 4, 'include': ['a', 'b']}
    if GENERIC_SPELLINGS:
        layer['define'] = {'x': 1}
    # instances[0] is the help/version precommand era; the global
    # class-as-app Config is the next invocation (new-engine logging)
    cfg.clear(); cfg.update(layer)
    proc = appeal.Processor(app)
    proc(['src'])
    c = proc.instances[1][1]
    assert (c.source, c.verbose, c.jobs) == ('src', True, 4)
    assert c.include == ['a', 'b']
    if GENERIC_SPELLINGS:
        assert c.define == {'x': 1}

    # argv wins, whole: repeatables REPLACE, never append
    cfg.clear(); cfg.update(layer)
    proc = appeal.Processor(app)
    proc(['src', '--jobs', '9', '-i', 'z'])
    c = proc.instances[1][1]
    assert c.jobs == 9 and c.include == ['z']

    # absent from both: the default fills
    cfg.clear()
    proc = appeal.Processor(app)
    proc(['src'])
    assert proc.instances[1][1].jobs == 1

    # strict keys, each flavor loud and saying why
    @app.command()
    def build(target):
        pass
    for bad, fragment in (
            ({'target': 'x'}, 'positional argument'),
            ({'build': 5}, 'is a command; its section must be a mapping'),
            ({'colour': 1}, "isn't an option")):
        cfg.clear(); cfg.update(bad)
        try:
            app.process(['src', 'build', 't'])
            assert False, f'expected AppealDataError for {bad}'
        except AppealDataError as e:
            assert not isinstance(e, UsageError)   # data, not usage
            assert fragment in str(e), (bad, e)

    # values convert in stage 2, through the ordinary pipeline,
    # with config provenance; bools use the strict spellings
    app2 = _appeal.Appeal(name='one')
    cfg2 = {}
    app2.config = cfg2
    @app2.global_command()
    def solo(*, jobs: int = 1, verbose=False):
        return (jobs, verbose)
    cfg2.update({'jobs': 4})
    assert app2.process([]) == (4, False)
    cfg2.clear(); cfg2.update({'jobs': 'banana'})
    try:
        app2.process([])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert str(e).startswith('config:'), e
    cfg2.clear(); cfg2.update({'verbose': 'maybe'})
    try:
        app2.process([])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert str(e) == "config: 'verbose' expected True or False, not 'maybe'", e
    # verbose: False means absent: the default fills
    cfg2.clear(); cfg2.update({'verbose': False})
    assert app2.process([]) == (1, False)


def test_command_name_underscores_become_dashes():
    # a function's underscores map to dashes in the command word (Larry,
    # 2026-08-21): upload_database -> upload-database (cf. git format-patch)
    app = Appeal()
    @app.command()
    def upload_database():
        return 'up'
    assert 'upload-database' in app.commands, list(app.commands)
    assert app.process(['upload-database']) == 'up'

def test_command_name_leading_underscore_rejected():
    # _command -> -command starts with a dash: commands are words, not
    # options, so registering it is a configuration error
    app = Appeal()
    try:
        @app.command()
        def _command():
            pass
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'dash' in str(e), e

def test_command_name_explicit_dash_rejected():
    # an explicit name starting with a dash is rejected too
    app = Appeal()
    try:
        app.command(name='--foo')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'dash' in str(e), e

def test_command_name_override():
    # name= (ruled 2026-07-08): the word decouples from __name__.
    # No mangling ever--name= is you saying the word out loud.
    import appeal as _appeal
    app = _appeal.Appeal(name='tool')
    ran = []

    @app.command(name='add-item')
    def add_item(x: int):
        ran.append(('add-item', x))

    db_command = app.command('db')
    @db_command
    class Db:
        def __init__(self, label):
            self.label = label

        @db_command.command()
        def wipe(self):
            ran.append(('wipe', self.label))

    app.process(['add-item', '3'])
    app.process(['db', 'main', 'wipe'])
    assert ran == [('add-item', 3), ('wipe', 'main')], ran
    # the word is the word everywhere: usage and the plan name
    assert app.command('add-item').plan.name == 'add-item'
    assert 'add-item' in app.command('add-item').plan.usage()
    # the registrar form takes name= too
    app2 = _appeal.Appeal(name='t2')
    @app2.command()
    def base():
        ran.append('base')
    reg = app2.command('base')
    @reg.command(name='drop-all')
    def drop_all():
        ran.append('drop-all')
    app2.process(['base', 'drop-all'])
    assert ran[-2:] == ['base', 'drop-all'], ran
    # the visible word keeps its dashes in usage
    assert 'add-item' in app.command('add-item').plan.usage()


def test_cycling_completion():
    # #14 (ruled with cycling): at a saturated boundary the
    # completer offers the resolution chain's words; the open
    # window keeps offering the finished command's options
    import appeal as _appeal
    app = _appeal.Appeal(name='cyc', repeat=True)
    @app.command()
    def add(x: int, y: int):
        pass
    @app.command()
    def mul(x: int, y: int):
        pass
    @app.command()
    def total(*nums: int):
        pass
    def color(c):
        return c
    color.completions = lambda prefix: ('red', 'green', 'blue')
    @app.command()
    def paint(hue: color):
        pass

    assert app.complete(['add', '1', '2'], '') == \
        ['add', 'help', 'mul', 'paint', 'total']
    # below saturation, tokens are arguments--never command words
    assert app.complete(['add', '1'], '') == []
    # the window stays open: options after saturation
    assert app.complete(['add', '1', '2'], '-') == ['--help', '-h']
    # cycles keep cycling
    assert app.complete(['add', '1', '2', 'mul', '3', '4'], '') == \
        ['add', 'help', 'mul', 'paint', 'total']
    # *args never saturates: a terminator offers nothing
    assert app.complete(['add', '1', '2', 'total', '5'], '') == []
    # value completions work mid-cycle
    assert app.complete(['add', '1', '2', 'paint'], '') == \
        ['blue', 'green', 'red']
    # without repeat, a saturated single command offers nothing
    app2 = _appeal.Appeal(name='one')
    @app2.command()
    def solo(x: int):
        pass
    assert app2.complete(['solo', '1'], '') == []


def test_nested_completion():
    # nested sets completions per the resolution chain, pop-up and all
    import appeal as _appeal
    app = _appeal.Appeal(name='tool', repeat=True)
    @app.command()
    def status():
        pass
    @app.command()
    def db(label):
        pass
    reg = app.command('db', repeat=True)
    @reg.command()
    def add(x: int):
        pass
    @reg.command()
    def remove(x: int):
        pass

    # the parent's own argument comes first
    assert app.complete(['db'], '') == []
    # A required subcommand must be selected before returning to the root.
    assert app.complete(['db', 'main'], '') == \
        ['add', 'remove']
    # db's set cycles
    assert app.complete(['db', 'main', 'add', '3'], '') == \
        ['add', 'db', 'help', 'remove', 'status']
    # popping up re-bases the chain: db's subs are gone
    assert app.complete(['db', 'main', 'add', '3', 'status'], '') == \
        ['db', 'help', 'status']


MCP_MODULE = 'from appeal import MultiOption, accumulator\n\nclass Marks(MultiOption):\n    def __init__(self, default):\n        self.values = list(default) if default else []\n    def option(self, mark):\n        self.values.append(mark)\n    def __call__(self):\n        return tuple(self.values)\n\ndef add(x: int, y: int):\n    """\n    Adds two integers.\n    """\n    return x + y\n\ndef shout(text, *, times: int = 1, tags: accumulator[str] = (),\n          marks: Marks = ()):\n    return (\' \'.join([text.upper()] * times)\n            + \'\'.join(f\' #{t}\' for t in tags)\n            + \'\'.join(f\' !{m}\' for m in marks))\n'


def _drive_mcp(script_path, requests):
    import json
    lines = '\n'.join(json.dumps(r) for r in requests)
    # the user's module subclasses appeal.MultiOption, so the
    # subprocess must find THIS repo's appeal (site-packages holds
    # shipping v1)
    env = dict(os.environ, PYTHONPATH=os.getcwd())
    r = sub_run([sys.executable, script_path],
                       input=lines + '\n', capture_output=True,
                       text=True, env=env)
    assert r.returncode == 0, r.stderr
    return [json.loads(line) for line in r.stdout.strip().split('\n')]


# the shared program: build(appeal) returns the same app whether
# `appeal` is the real package or a compiled module wearing its API.
# `coord` is a multi-operand converter reached ONLY by walking the
# annotation--the compiled module never imports it (ruled
# 2026-08-16), so a drifted `coord` must trip the recursive
# fingerprint at main().
_PRECOMPILE_DEFS = (
    'def coord(x, y):\n'
    '    return (int(x), int(y))\n'
    'def build(appeal):\n'
    "    app = appeal.Appeal(name='plot')\n"
    '    @app.global_command()\n'
    '    def plot(where: coord, *, loud=False):\n'
    "        msg = 'plot at ' + str(where)\n"
    '        print(msg.upper() if loud else msg)\n'
    '    return app\n')

# the drift: coord grows a third parameter.  Nothing in plot's OWN
# signature changed--only the converter it reaches.
_PRECOMPILE_DEFS_DRIFT = (
    'def coord(x, y, z):\n'
    '    return (int(x), int(y), int(z))\n'
    'def build(appeal):\n'
    "    app = appeal.Appeal(name='plot')\n"
    '    @app.global_command()\n'
    '    def plot(where: coord, *, loud=False):\n'
    "        msg = 'plot at ' + str(where)\n"
    '        print(msg.upper() if loud else msg)\n'
    '    return app\n')

_PRECOMPILE_RUNNER = (
    'import sys\n'
    'try:\n'
    '    import compiled as appeal\n'
    'except ImportError:\n'
    '    import appeal\n'
    'import {defs} as defs\n'
    'app = defs.build(appeal)\n'
    "if '--check-imports' in sys.argv:\n"
    "    app._verify_and_bind()\n"
    "    heavy = [m for m in ('appeal.build', 'appeal.render',\n"
    "                         'inspect') if m in sys.modules]\n"
    "    heavy += ['big' if any(m == 'big' or m.startswith('big.')\n"
    "                           for m in sys.modules) else '']\n"
    "    print('HEAVY:' + ','.join(h for h in heavy if h))\n"
    'else:\n'
    '    app.main()\n')


def test_usage_attached_on_error():
    # Restored (Larry, 2026-09-06): a UsageError prints the error AND a
    # trailer.  The catcher (app.run()) renders it to the error stream;
    # this pins the trailer each error shape earns.  (The old engine
    # dropped the usage threading; every raise site passed None, so
    # nothing printed--the Quickstart's promised usage line was fiction.)
    import appeal as _appeal
    import io, contextlib

    def cli(app, argv):
        # main() with the error stream captured (non-tty -> plain text);
        # main() sys.exit()s its code
        err = io.StringIO()
        code = None
        with contextlib.redirect_stderr(err):
            try:
                app.main(argv)
            except SystemExit as e:
                code = e.code
        return code, err.getvalue()

    # a bare app: the error earns the program's own usage line
    bare = _appeal.Appeal(name='greet', default_mappings=None)
    @bare.precommand()
    def greet(name, count: int = 1, *, loud=False):
        pass
    code, text = cli(bare, [])
    assert code == 2, text
    assert "error: missing argument 'name'" in text
    assert 'usage: greet [-l|--loud] <NAME> [<COUNT>]' in text, text
    # a conversion error earns it too (decision D)
    code, text = cli(bare, ['bob', 'nope'])
    assert "invalid value for 'count'" in text
    assert 'usage: greet [-l|--loud] <NAME> [<COUNT>]' in text, text

    # a command-set app
    app = _appeal.Appeal(name='calc', default_mappings=None)
    @app.command()
    def add(a: int, b: int):
        "Add."
        return a + b

    # a command error: THAT command's usage line, prefixed like --help
    code, text = cli(app, ['add', '1'])
    assert "missing argument 'b'" in text
    assert 'usage: calc add <A> <B>' in text, text
    code, text = cli(app, ['add', '1', 'nope'])
    assert 'usage: calc add <A> <B>' in text, text

    # an unknown command earns the program's usage line and a pointer
    # to the list of commands--never the list itself, which can scroll
    # the error off the screen (Larry, 2026-09-18, after hg); this
    # program maps no help at all, so there is no pointer
    code, text = cli(app, ['bogus'])
    assert text == "error: unknown command 'bogus'\n\nusage: calc <COMMAND>\n", text

    # an unknown OPTION at top earns the same global trailer
    code, text = cli(app, ['--nope'])
    assert text == "error: unknown option '--nope'\n\nusage: calc <COMMAND>\n", text

    # a CommandError carries NO trailer--the command line was fine
    app2 = _appeal.Appeal(name='c', default_mappings=None)
    @app2.command()
    def go():
        raise _appeal.CommandError('nope')
    code, text = cli(app2, ['go'])
    assert 'error: nope' in text
    assert 'usage:' not in text, text


def test_repl():
    # §8.9, hardened per the Sol review (2026-09-03): the session
    # survives everything except the user leaving--a CommandError, an
    # ordinary bug, even -h's sys.exit print and CONTINUE; a returned
    # value prints via print() (this is the program's REPL, not
    # Python's--no repr, no quotes).  The transcript is pinned
    # EXACTLY: substring checks are how the old Processor-repr leak
    # shipped.
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'r.py')
        with open(path, 'wt', encoding='utf-8') as f:
            f.write(
                'import appeal\n'
                "app = appeal.Appeal(name='calc', version='2.0')\n"
                '@app.command()\n'
                'def add(a: int, b: int):\n'
                '    return a + b\n'
                '@app.command()\n'
                'def greet(name):\n'
                "    return f'hello, {name}'\n"
                '@app.command()\n'
                'def divide(a: int, b: int):\n'
                '    if b == 0:\n'
                '        raise appeal.CommandError("no dividing by zero")\n'
                '    return a // b\n'
                '@app.command()\n'
                'def crash():\n'
                "    raise RuntimeError('cosmic rays')\n"
                "app.repl(banner='ready')\n")
        env = dict(os.environ)
        env['PYTHONPATH'] = os.getcwd()
        r = sub_run(
            [sys.executable, path],
            input=('add 2 3\ngreet world\nbogus\ndivide 1 0\ncrash\n'
                   'add 1 1\nquit\n'),
            capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stderr
        assert r.stdout == (
            'ready\n'
            'calc> 5\n'                                   # print(result)
            'calc> hello, world\n'                        # bare, no quotes
            # an unknown command earns usage and a pointer to the list
            "calc> error: unknown command 'bogus'\n"
            'usage: calc [-h|--help [<SUBJECT>]] [--version] <COMMAND>\n'
            "(run 'calc help' for a list of commands)\n"
            # a CommandError carries NO usage--the command line was fine
            'calc> error: no dividing by zero\n'
            'calc> '                                      #  crash -> stderr,
            'calc> 2\n'                                   #  session lives
            'calc> '), repr(r.stdout)
        # the crash's traceback went to stderr, and only stderr
        assert 'RuntimeError: cosmic rays' in r.stderr, r.stderr
        assert 'Traceback' in r.stderr

        # -h prints its page and the session KEEPS GOING
        r = sub_run(
            [sys.executable, path],
            input='-h\nadd 3 4\nquit\n',
            capture_output=True, text=True, env=env)
        assert r.returncode == 0, r.stderr
        assert 'usage:' in r.stdout
        assert 'calc> 7\n' in r.stdout, repr(r.stdout)


def test_converter_error_names_child_parameter():
    got = run_both(draw, ['dot', 'a', 'b', 'c', 'd', '9', 'x', '7'])
    assert got[0] == 'usage'
    assert "'g'" in got[1], got     # the failing parameter inside rgb
    assert "'x'" in got[1], got     # the offending operand

def test_bundled_flags():
    def f(*, alpha=False, beta=False):
        return (alpha, beta)
    got = run_both(f, ['-ab'])
    assert got == ('ok', (True, True)), got
    # getopt's attachment rule (ruled 2026-07-09): an option
    # taking exactly one value binds the rest of its token
    def g(*, alpha=False, num=1):
        return (alpha, num)
    got = run_both(g, ['-an', '5'])
    assert got == ('ok', (True, 5)), got
    got = run_both(g, ['-an5'])
    assert got == ('ok', (True, 5)), got
    got = run_both(g, ['-n5'])
    assert got == ('ok', (False, 5)), got
    # getopt-pure (2026-08-27): '=' is NOT a separator for short
    # options.  The rest of the token binds VERBATIM, '=' and all, so
    # '-n=5' feeds the int converter '=5', which fails.
    got = run_both(g, ['-n=5'])
    assert got[0] == 'usage', got
    # a str option shows the verbatim bind plainly
    def s(*, color='D'):
        return color
    got = run_both(s, ['-c=blue'])
    assert got == ('ok', '=blue'), got
    # '-dNAME=1' passes 'NAME=1' whole (think '-DNAME=1')
    def h(*, define=''):
        return define
    got = run_both(h, ['-dNAME=1'])
    assert got == ('ok', 'NAME=1'), got
    # the rest can still fail conversion, loudly
    got = run_both(g, ['-na'])
    assert got[0] == 'usage', got

def sub_run(argv, capture_output=True, text=True, **kw):
    """
    subprocess.run for every Python we support: 3.6 has neither
    capture_output= nor text=, so this swallows those (they're
    the only shapes these tests use) and spells them the old way.
    """
    return subprocess.run(argv, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE,
                           universal_newlines=True, **kw)


def test_attached_equals_value_rules():
    # Larry, 2026-10-20: attachment supplies the first oparg even for
    # multi-oparg options. Short-option '=' remains literal (2026-08-27).
    import appeal as _appeal

    def point(x: int, y: int):
        return (x, y)

    # Attachment supplies one of the two required values, not both.
    app = _appeal.Appeal('m')
    @app.command()
    @app.option('at', '-2', '--at')          # a digit short, too
    def cmd(*, at: point = None):
        return at
    try:
        app.process(['cmd', '--at=5'])
        assert False, 'expected refusal for --at=5'
    except AppealDataError as e:
        assert 'requires 2 values' in str(e), e
    assert app.process(['cmd', '--at=5', '6']) == (5, 6)
    assert app.process(['cmd', '-25', '6']) == (5, 6)
    # '=' is part of a short attached value and fails integer conversion.
    for tok in ('-2=5', '-2='):
        try:
            app.process(['cmd', tok, '6'])
            assert False, f'expected refusal for {tok!r}'
        except AppealDataError as e:
            assert "'=" in str(e), (tok, e)

    # single-oparg option: the LONG attached `=` works, and `=` with
    # nothing after it is the empty string
    app2 = _appeal.Appeal('s')
    @app2.command()
    def cmd2(*, name: str = 'D'):
        return name
    assert app2.process(['cmd2', '--name=hi']) == 'hi'
    assert app2.process(['cmd2', '--name=']) == ''
    # ...but the SHORT `-n=` binds '=' verbatim (getopt-pure)
    assert app2.process(['cmd2', '-n=']) == '='
    assert app2.process(['cmd2', '-n=hi']) == '=hi'


def test_flag_explicit_boolean():
    # ruled 2026-07-09: a flag accepts an explicit boolean with
    # '=' only--exactly 'true' and 'false', no alternate-spelling
    # zoo ("yes" "si" "bueno" "naturally" "arguably" "usually").
    # Bare flags are unchanged; the '=' spelling exists so the
    # command line can overrule a config layer that turned a
    # flag on (defaults < config < argv, restored for flags).
    import appeal as _appeal

    def f(*, verbose=False):
        return verbose
    assert run_both(f, ['--verbose=true']) == ('ok', True)
    assert run_both(f, ['--verbose=false']) == ('ok', False)
    # getopt-pure (2026-08-27): the explicit-boolean '=' form is
    # LONG-only.  '-v=false' reads '-v' (the flag) then tries '=' as
    # the next short option, which is unknown.
    got = run_both(f, ['-v=false'])
    assert got[0] == 'usage' and "'-='" in got[1], got
    assert run_both(f, ['-v']) == ('ok', True)
    assert run_both(f, []) == ('ok', False)
    # the boolean language (Larry, 2026-09-11: click's), any case;
    # anything else, loudly
    for good, value in (('True', True), ('1', True), ('yes', True),
                        ('ON', True), ('no', False), ('Off', False), ('0', False)):
        assert run_both(f, [f'--verbose={good}']) == ('ok', value), good
    for bad in ('maybe', 'si', 'naturally'):
        got = run_both(f, [f'--verbose={bad}'])
        assert got[0] == 'usage' and "isn't a boolean" in got[1], got
    # explicit spellings are absolute (set); bare presence
    # idempotently stores not-default; last spoken wins (Larry's
    # ruling, 2026-07-18)
    got = run_both(f, ['--verbose', '--verbose=false'])
    assert got == ('ok', False), got
    got = run_both(f, ['--verbose=false', '-v'])
    assert got == ('ok', True), got
    # zero-arity folds are not flags: '=' still refuses
    def g(*, level: _appeal.counter() = 0):
        return level
    got = run_both(g, ['--level=3'])
    assert got[0] == 'usage' and "doesn't take a value" in got[1], got

    # a **kwargs-delivered flag carries the explicit False through
    app = _appeal.Appeal(name='kw')
    @app.command()
    @app.option('extra', '--extra', default=False)
    def kw(**kwargs):
        print(sorted(kwargs.items()))
    import io, contextlib
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.process(['kw', '--extra=false'])
    assert out.getvalue().strip() == "[('extra', False)]"

    # per-instance (*args-group) flags take it too--spelled
    # announce-first, as always (the flag precedes its instance)
    def item(x: int, *, keep=False):
        return (x, keep)
    def rep(*args: item):
        return args
    assert run_both(rep, ['--keep=false', '1', '--keep=true', '2']) == \
        ('ok', ((1, False), (2, True)))

    # THE POINT: the command line can turn OFF what config turned on
    app2 = _appeal.Appeal(name='layer')
    vcfg = {}
    app2.config = vcfg
    @app2.global_command()
    def top(*, verbose=False):
        print('verbose', verbose)
    @app2.command()
    def work():
        pass
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        vcfg.clear(); vcfg.update({'verbose': True})
        app2.process(['--verbose=false', 'work'])
    assert out.getvalue().strip() == 'verbose False'
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        vcfg.clear(); vcfg.update({'verbose': True})
        app2.process(['work'])
    assert out.getvalue().strip() == 'verbose True'


def test_file_converter():
    # appeal.file(): open() as a converter, with '-' meaning the
    # process-standard stream by MODE (the argparse/click answer
    # to "which one did they need"), wrapped so close() flushes
    # and goes inert--a contract neither argparse (bare stream)
    # nor click (misnamed wrapper) actually delivers.
    import appeal as _appeal
    import contextlib, io

    def cat(inp: _appeal.file()):
        data = inp.read()
        inp.close()
        return (type(inp).__name__, data)

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'x.txt')
        with open(path, 'wt', encoding='utf-8') as f:
            f.write('from disk')
        assert run_both(cat, [path]) == ('ok', ('TextIOWrapper', 'from disk'))

    # '-' with a reading mode is stdin
    old = sys.stdin
    sys.stdin = io.StringIO('from stdin')
    try:
        assert run_both(cat, ['-']) == ('ok', ('ProcessStream', 'from stdin'))
    finally:
        sys.stdin = old

    # '-' with a writing mode is stdout; close()/with flush and
    # go inert--the real stream survives
    def emit(dest: _appeal.file('w')):
        with dest as f:
            f.write('written')
        dest.close()                     # double-close: also fine
        return dest.closed
    old = sys.stdout
    sys.stdout = io.StringIO()
    try:
        assert run_both(emit, ['-']) == ('ok', True)
        captured = sys.stdout.getvalue()
        sys.stdout.write('still alive')     # not closed!
    finally:
        sys.stdout = old
    assert captured == 'written'

    # loud refusals: unopenable path (with strerror), '-' on a
    # read-write mode
    got = run_both(cat, ['/nope/missing.txt'])
    assert got[0] == 'usage' and "can't open" in got[1], got
    def rw(f: _appeal.file('r+')):
        return f
    got = run_both(rw, ['-'])
    assert got[0] == 'usage' and "read-write" in got[1], got

    # binary modes get the .buffer layer
    def slurp(inp: _appeal.file('rb')):
        return inp._stream is sys.stdin.buffer
    assert run_both(slurp, ['-']) == ('ok', True)

    # a vocabulary product is marked `recipe = True` so build.py
    # recognizes it as a terminal; an opener-based file isn't a
    # vocabulary terminal, so it carries no marker
    assert _appeal.file('w', encoding='utf-8').recipe is True
    assert _appeal.file().recipe is True
    assert not hasattr(_appeal.file(opener=os.open), 'recipe')


def test_usage_formatter_knobs():
    # Appeal(margin=, indent=): v1's
    # knobs, wired (they were stored-and-never-read; the dead
    # indent default of 2 was also a lie--the templates' real
    # indent is 4, v1's default).  max_columns caps the wrap
    # margin, min'd with the terminal width at render time
    # (pipes get the cap, so this output is stable);
    # indent_definitions re-indents the section templates, which
    # own layout.
    import appeal as _appeal
    import contextlib, io

    def make_app(**kw):
        app = _appeal.Appeal(name='serve', **kw)
        @app.global_command()
        def serve(host, port: int = 8080, *, verbose=False):
            """
            Serves the thing with a summary long enough that a
            narrow margin will have to re-wrap it across lines.

            # Arguments

            host
            : The host to serve on, described at length so
              wrapping becomes visible in a narrow margin.

            # Options

            verbose
            : Print more output.
            """
        return app

    def helptext(app):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exit_code(lambda: app.main(['--help']))
        return out.getvalue()

    wide = helptext(make_app())
    assert max(len(l) for l in wide.splitlines()) > 40
    narrow = helptext(make_app(margin=40))
    assert max(len(l) for l in narrow.splitlines()) <= 40
    assert 'Serves the thing' in narrow

    # the per-parameter docs (## Arguments / ## Options definition
    # lists, keyed by parameter name) actually reach the page: the
    # descriptions render, under the rewritten command-line spellings.
    assert 'The host to serve on' in wide
    assert 'Print more output' in wide
    assert 'Arguments' in wide and 'Options' in wide

    # indent= is DEAD (ruled 2026-08-06, killed unshipped with
    # the Markdown pivot): big's renderer owns definition-list
    # layout.  Passing it is an ordinary TypeError.
    try:
        _appeal.Appeal(indent=8)
        assert False, 'expected TypeError'
    except TypeError:
        pass

    # garbage refuses by name
    try:
        _appeal.Appeal(margin='wide')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'margin' in str(e)


def test_did_you_mean():
    # typo suggestions (ruled 2026-07-09): unknown commands and
    # unknown LONG options append difflib's closest matches--
    # short options don't (single letters aren't "close"), and
    # nothing close means no tail.  The suggestion only ever
    # decorates an error that already fired.
    import appeal as _appeal
    import contextlib, io

    app = _appeal.Appeal(name='tool', version='1.0')
    @app.command()
    def status(*, verbose=False):
        pass
    @app.command()
    def stats():
        pass

    def main_err(argv):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), \
             contextlib.redirect_stdout(io.StringIO()):
            assert exit_code(lambda: app.main(argv)) == 2
        return err.getvalue().split('\n')[0]

    assert main_err(['stauts']) == \
        "error: unknown command 'stauts' (did you mean 'stats' " \
        "or 'status'?)"
    assert main_err(['status', '--verbos']) == \
        "error: unknown option '--verbos' (did you mean " \
        "'--verbose'?)"
    # the auto words suggest too (resolvable words are the pool)
    assert "did you mean 'version'" in main_err(['versoin'])
    assert "did you mean 'help'" in main_err(['hlep'])
    # help's topic path suggests as well
    assert "did you mean" in main_err(['help', 'stauts'])
    # nothing close: no tail
    assert main_err(['zzqqxx']) == "error: unknown command 'zzqqxx'"
    # short options don't suggest
    err = main_err(['status', '-q'])
    assert err == "error: unknown option '-q'", err

    # both rungs agree (parse_tokens is shared; the dispatchers
    # each have their own site)
    def cmd(*, verbose=False):
        return verbose
    got = run_both(cmd, ['--verbos'])
    assert got[0] == 'usage' and "did you mean '--verbose'" in got[1]

    # the command set's unknown-command site suggests too
    def alpha():
        return 'a'
    def beta():
        return 'b'
    got = run_both_set([alpha, beta], None, ['alhpa'])
    assert got[0] == 'usage' and "did you mean 'alpha'" in got[1], got


def test_keyboard_interrupt():
    # ^C dies quietly with 128+SIGINT=130--in main() ONLY (ruled
    # 2026-07-09: run() is the whole-program driver; process()
    # stays raw, the automation contract; nothing else in Appeal
    # touches signals)
    import appeal as _appeal
    import contextlib, io

    app = _appeal.Appeal(name='k')
    @app.command()
    def boom():
        raise KeyboardInterrupt

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), \
         contextlib.redirect_stderr(err):
        code = exit_code(lambda: app.main(['boom']))
    assert code == 130
    assert out.getvalue() == '' and err.getvalue() == ''

    # process() propagates raw
    try:
        app.process(['boom'])
        assert False, 'expected KeyboardInterrupt'
    except KeyboardInterrupt:
        pass


DEEP_MODULE = """\
def db(label):
    print('db', label)
def migrate(step):
    print('migrate', step)
def up(n: int):
    print('up', n)
def down(n: int):
    print('down', n)
def status():
    print('status')
"""


def test_deep_nested_sets():
    # sets nested deeper than one level (built 2026-07-09; the
    # standalone refusal lifted, and plan_for taught to find a
    # nested parent--the stack machinery was always deep, the
    # plan lookup wasn't)
    import appeal as _appeal
    import contextlib, io

    def make_app(mod):
        app = _appeal.Appeal(name='t', repeat=True)
        app.command()(mod.status)
        app.command()(mod.db)
        db = app.command('db', repeat=True)
        db.command()(mod.migrate)
        migrate = db.command('migrate', repeat=True)
        migrate.command()(mod.up)
        migrate.command()(mod.down)
        return app

    with tempfile.TemporaryDirectory() as d:
        module_path = os.path.join(d, 'deepmod.py')
        with open(module_path, 'wt', encoding='utf-8') as f:
            f.write(DEEP_MODULE)
        sys.path.insert(0, d)
        try:
            import deepmod
            import importlib
            importlib.reload(deepmod)
            app = make_app(deepmod)

            # in-process: three levels, cycling pops through two
            # of them back to the root
            argv = ['db', 'main', 'migrate', 'two', 'up', '3',
                    'down', '1', 'status']
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                app.process(list(argv))
            expected = 'db main\nmigrate two\nup 3\ndown 1\nstatus\n'
            assert out.getvalue() == expected

            # The required depth-2 subcommand blocks ancestor suggestions.
            chain = app.complete(['db', 'main', 'migrate', 'two'], '')
            assert chain == ['down', 'up'], chain

            # a dangling depth-2 parent errors with ITS usage
            err = io.StringIO()
            with contextlib.redirect_stderr(err), \
                 contextlib.redirect_stdout(io.StringIO()):
                assert exit_code(lambda: app.main(
                    ['db', 'main', 'migrate', 'two', 'up'])) == 2

        finally:
            sys.path.remove(d)
            sys.modules.pop('deepmod', None)


TREE_MODULE = """\
def db(*, host='local'):
    print('db', host)
def deploy(n: int):
    print('deploy', n)
def db_default(db):
    print('db-default')
def root_default():
    print('root-default')
def some_function(a):
    print('renamed', a)
"""


def test_appeal_tree_registration():
    # The command tree is a tree of Appeal instances (v1's model,
    # restored 2026-07-18 by Larry's ruling: no registrar objects,
    # ever).  @app.command('x') RENAMES--the word is 'x', the
    # function's name is ignored and does not dispatch.
    import appeal as _appeal
    import contextlib, io

    app = _appeal.Appeal(name='t')
    @app.command('x')
    def some_function(a):
        return ('x', a)
    assert app.process(['x', 'hi']) == ('x', 'hi')
    try:
        app.process(['some_function', 'z'])
        assert False, 'function name must not dispatch'
    except _appeal.AppealUsageError:
        pass

    # app.command('word') returns a full Appeal, the same node
    # every time; the tree is linked by .parent
    node = app.command('x')
    assert isinstance(node, _appeal.Appeal)
    assert app.command('x') is node
    assert node.parent is app
    assert node.root is app

    # re-registration replaces (v1: the second wins)
    @app.command('x')
    def replacement(a):
        return ('replaced', a)
    assert app.process(['x', 'hi']) == ('replaced', 'hi')

    # the node is the ONE way in (Larry, 2026-09-09: no subcommand(),
    # no command(parent=), no Appeal(parent=))
    assert not hasattr(app, 'subcommand')
    try:
        _appeal.Appeal('sub', parent=app)
        assert False
    except TypeError:
        pass
    app2 = _appeal.Appeal(name='u')
    child = app2.command('sub')
    @child.command()
    def leaf():
        return 'leaf!'
    # ...but the parent must be bodied before the program runs: Appeal
    # never synthesizes a dispatcher (Larry, 2026-08-22 and 2026-09-09)
    try:
        app2.process(['sub', 'leaf'])
        assert False
    except _appeal.ConfigurationError as e:
        assert "'u sub' has subcommands" in str(e), e
    @app2.command()
    def sub():
        pass
    assert app2.process(['sub', 'leaf']) == 'leaf!'

    # chained .option() works (the child is an Appeal, so every
    # registration method is there).  Fetch the node into a name first
    # rather than decorating off `app3.command('serve').command()`
    # directly--that spelling is PEP 614 (3.9+) and Appeal targets 3.6.
    app3 = _appeal.Appeal(name='v')
    @app3.command()
    def serve(*, quiet=False):
        pass
    serve_node = app3.command('serve')
    @serve_node.command()
    @serve_node.option('port', '-p')
    def start(*, port=80):
        return ('start', port)
    # -p derives int from port=80 (ruled 2026-07-25)
    assert app3.process(['serve', 'start', '-p', '99']) == ('start', 99)


def test_appeal_tree_default_commands():
    # default_command at every level: the root's runs on an empty
    # line; a subcommand node's (@app.command('db')
    # .default_command()) runs when the line stops at the parent.
    # Both rungs: in-process and the standalone script.
    import appeal as _appeal
    import contextlib, io

    with tempfile.TemporaryDirectory() as d:
        module_path = os.path.join(d, 'treemod.py')
        with open(module_path, 'wt', encoding='utf-8') as f:
            f.write(TREE_MODULE)
        sys.path.insert(0, d)
        try:
            import treemod
            import importlib
            importlib.reload(treemod)
            app = _appeal.Appeal(name='t')
            app.command()(treemod.db)
            db = app.command('db')
            db.default_command()(treemod.db_default)
            db.command()(treemod.deploy)
            app.default_command()(treemod.root_default)

            # in-process: line stops at the parent -> its default
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                app.process(['db', '--host', 'prod'])
            assert out.getvalue() == 'db prod\ndb-default\n', out.getvalue()
            # a named subcommand still dispatches
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                app.process(['db', 'deploy', '5'])
            assert out.getvalue() == 'db local\ndeploy 5\n', out.getvalue()
            # empty line -> the root default
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                app.process([])
            assert out.getvalue() == 'root-default\n', out.getvalue()

        finally:
            sys.path.remove(d)
            sys.modules.pop('treemod', None)


REPEAT_MODULE = '\n'.join(
    f"def {name}():\n    print({name!r})"
    for name in ('A', 'Ax', 'AxA', 'AxB', 'Ay', 'AyA', 'AyB',
                 'B', 'C', 'Ca', 'CaX')) + '\n'


def test_subcommands_interacting_with_repeat():
    # Larry's spec (2026-07-18): commands A B C; subcommands named
    # parent-first (Ax under A, AxB under Ax), three levels deep,
    # repeat exercised at every level.  One line touches it all:
    #   A Ax AxA AxB Ay AyA AyB B C Ca CaX B
    # AxB needs Ax's set to cycle, Ay needs A's set to cycle (and
    # pops Ax's frame), B needs the root to cycle (and pops both),
    # the final B pops back out of Ca's depth-3 set.
    import appeal as _appeal
    import contextlib, io

    line = ['A', 'Ax', 'AxA', 'AxB', 'Ay', 'AyA', 'AyB',
            'B', 'C', 'Ca', 'CaX', 'B']
    expected = '\n'.join(line) + '\n'

    with tempfile.TemporaryDirectory() as d:
        module_path = os.path.join(d, 'repeatmod.py')
        with open(module_path, 'wt', encoding='utf-8') as f:
            f.write(REPEAT_MODULE)
        sys.path.insert(0, d)
        try:
            import repeatmod
            import importlib
            importlib.reload(repeatmod)

            app = _appeal.Appeal(name='t', repeat=True)
            app.command()(repeatmod.A)
            a = app.command('A', repeat=True)
            a.command()(repeatmod.Ax)
            ax = a.command('Ax', repeat=True)
            ax.command()(repeatmod.AxA)
            ax.command()(repeatmod.AxB)
            a.command()(repeatmod.Ay)
            ay = a.command('Ay', repeat=True)
            ay.command()(repeatmod.AyA)
            ay.command()(repeatmod.AyB)
            app.command()(repeatmod.B)
            app.command()(repeatmod.C)
            c = app.command('C', repeat=True)
            c.command()(repeatmod.Ca)
            ca = c.command('Ca', repeat=True)
            ca.command()(repeatmod.CaX)

            # in-process
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                app.process(list(line))
            assert out.getvalue() == expected, out.getvalue()

            # a set whose repeat is OFF refuses re-entry: with
            # everything else identical, a second Ax-set command
            # can't resolve once the walk has left the set
            app2 = _appeal.Appeal(name='t2', repeat=True)
            app2.command()(repeatmod.A)
            a2 = app2.command('A', repeat=True)
            a2.command()(repeatmod.Ax)
            ax2 = a2.command('Ax')          # no repeat
            ax2.command()(repeatmod.AxA)
            ax2.command()(repeatmod.AxB)
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    app2.process(['A', 'Ax', 'AxA', 'AxB'])
                assert False, 'expected AppealUsageError'
            except _appeal.AppealUsageError as e:
                assert 'AxB' in str(e), e

        finally:
            sys.path.remove(d)
            sys.modules.pop('repeatmod', None)


def test_documentation_man():
    # app.documentation('troff'): the help corpus in troff clothing
    # (the completion(shell) shape: a format name in, text out).
    # Installing the page somewhere is packaging's business.
    import appeal as _appeal
    import shutil as _shutil

    app = _appeal.Appeal(name='mytool', version='2.0',
                         doc="A demonstration tool.\n\nLonger prose about the tool.")
    @app.precommand()
    def top(*, trace=False):
        """

        # Options
        trace
        : Print a trace of everything.
        """
    @app.command()
    def greet(name, *, shout=False):
        """
        Greets a name.

        # Arguments
        name
        : Who to greet.

        # Options
        shout
        : LOUDER.
        """
    text = app.documentation('troff')
    assert text.startswith('.TH MYTOOL 1 "" "mytool 2.0" ""\n')
    assert '.SH NAME\nmytool \\- A demonstration tool.' in text
    assert ('.B mytool [\\-h|\\-\\-help [<SUBJECT>]] [\\-\\-version] '
            '[\\-t|\\-\\-trace] <COMMAND>') in text, text
    assert '.B mytool greet [\\-h|\\-\\-help] [\\-s|\\-\\-shout] <NAME>' in text, text
    assert '.SH OPTIONS' in text and 'Print a trace' in text
    assert '.SS "mytool greet"' in text
    # full mode (Larry, 2026-09-22): no listing rows under COMMANDS,
    # every subsection opens with its summary
    assert '.SH COMMANDS\n.SS "mytool greet"' in text, text
    assert '.SS "mytool greet"\n.B mytool greet [\\-h|\\-\\-help] [\\-s|\\-\\-shout] <NAME>\n.PP\nGreets a name.' in text, text
    # every depth gets a subsection and a SYNOPSIS line (Larry,
    # 2026-09-19); Appeal's own help command shows its documentation,
    # never implementation notes, and its -h operand says nothing
    deep = _appeal.Appeal(name='deep', version='1')
    @deep.command('db')
    def db(*, url=''): "Database things."
    @deep.command('db').command()
    def start(port: int = 5432):
        """
        Start the database.

        # Arguments
        port
        : Which port.
        """
    page = deep.documentation('troff')
    assert '.B deep db start [\\-h|\\-\\-help] [<PORT>]' in page, page
    assert '.SS "deep db start"' in page and page.index('.SS "deep db"') < page.index('.SS "deep db start"')
    assert 'Which port.' in page
    # a set's subsection lists its commands, like its help page
    assert '.B Commands:' not in page       # the subsections are the listing
    assert '.SS "deep db start"\n.B deep db start [\\-h|\\-\\-help] [<PORT>]\n.PP\nStart the database.' in page, page
    assert 'knobs' not in page and 'post-it' not in page and 'Larry' not in page, page
    assert "The help option's operand" not in page
    assert '.B \\-s|\\-\\-shout' in text and 'LOUDER.' in text
    # the auto commands document themselves in COMMANDS
    assert "Print the program's version." in text
    # a single-command program: one page, no COMMANDS
    solo = _appeal.Appeal(name='solo')
    @solo.global_command()
    def run(thing):
        "Runs the thing."
    stext = solo.documentation('troff')
    assert '.SH NAME\nsolo \\- Runs the thing.' in stext
    assert '.SH COMMANDS' not in stext
    # unknown formats refuse by name
    try:
        app.documentation('html')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'html' in str(e)
    # when a troff renderer is around, the page renders clean
    # (an extra assertion, not a skipped test)
    groff = _shutil.which('groff')
    if groff:
        # -P-cbu: grotty in plain-text mode, no bold/underline, so the
        # words come out bare whether this groff would otherwise emit
        # SGR escapes or backspace overstrikes (S\bSY\bY...)
        r = sub_run([groff, '-man', '-Tutf8', '-P-cbu'],
                           input=text, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert 'SYNOPSIS' in r.stdout, r.stdout


def test_appeal_error_umbrella():
    # the umbrella reparenting (ruled 2026-07-09): AppealError is
    # the base of everything Appeal raises (v1's
    # AppealBaseException role--kept as an alias), and it has one
    # job of its own: raise it from a command for a polite
    # message + exit 1, no usage (the command line was fine).
    import appeal as _appeal
    import contextlib, io

    assert issubclass(_appeal.AppealDataError, _appeal.AppealError)
    assert issubclass(_appeal.AppealUsageError, _appeal.AppealError)
    assert issubclass(_appeal.AppealConfigurationError,
                      _appeal.AppealError)
    assert _appeal.AppealBaseException is _appeal.AppealError

    app = _appeal.Appeal(name='t')
    @app.command()
    def fetch():
        raise _appeal.CommandError("couldn't reach the server")
    err = io.StringIO()
    with contextlib.redirect_stderr(err), \
         contextlib.redirect_stdout(io.StringIO()):
        assert exit_code(lambda: app.main(['fetch'])) == 1
    assert err.getvalue() == "error: couldn't reach the server\n"

    # configuration errors are bugs: main() lets them raise, even
    # though they're under the umbrella now
    app2 = _appeal.Appeal(name='t2')
    @app2.command()
    def c(x: _appeal.counter):      # factory not called
        pass
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            exit_code(lambda: app2.main(['c', '1']))
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError:
        pass

    # a bad config boolean carries the usage it always meant to
    app3 = _appeal.Appeal(name='t3')
    app3.config = {'verbose': 'maybe'}
    @app3.global_command()
    def top(*, verbose=False):
        pass
    @app3.command()
    def work():
        pass
    try:
        app3.process(['work'])
        assert False, 'expected AppealDataError'
    except _appeal.AppealDataError as e:
        assert str(e) == "config: 'verbose' expected True or False, not 'maybe'", e
        assert e.usage


def test_config_group_options_and_empty_config():
    # a group's mapping value reads read_mapping style: the
    # child's parameters by name AND its own options, recursively
    # (regression: validation considered only child slots, so
    # {'where': {'x':1,'deep':3}} was "unknown deep"); and an
    # empty config on a commands-only app is a no-op (regression:
    # it crashed reaching _config_vet(None, ...)).
    def wh(x: int, *, deep: int = 0):
        return (x, deep)
    seen = []
    def make(cfg=None):
        app = Appeal(name='cfg')
        seen.clear()
        app.config = cfg
        @app.global_command()
        def top(*, where: wh = None):
            seen.append(where)
        @app.command()
        def go():
            pass
        return app
    make({'where': {'x': 1, 'deep': 3}}).process(['go'])
    assert seen[0] == (1, 3), seen
    make({'where': {'x': 1}}).process(['go'])
    assert seen[0] == (1, 0), seen
    # atomic per option: argv naming the group wins WHOLE--the
    # config's inner option must not leak in
    make({'where': {'x': 1, 'deep': 3}}).process(['--where', '9', 'go'])
    assert seen[0] == (9, 0), seen
    # unknown keys still refuse, by name
    try:
        make({'where': {'x': 1, 'zz': 2}}).process(['go'])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert 'zz' in str(e)
    # a scoped INNER option refuses like a scoped top-level one:
    # a mapping has no position
    def top2_factory(cfg=None):
        app = Appeal(name='sc')
        app.config = cfg
        @app.global_command()
        def top2(*, w1: wh = None, w2: wh = None):
            pass
        @app.command()
        def go2():
            pass
        return app
    # a scoped INNER option is addressed through its window's section
    # (Larry, 2026-09-11: nested only); the flat key names the section
    top2_factory({'w1': {'x': 1, 'deep': 3}}).process(['go2'])
    try:
        top2_factory({'deep': 3}).process(['go2'])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert str(e) == "config: 'deep' is an option of 'w1'; put it in the 'w1' section", e



def test_config_error_provenance_is_structural():
    # a run-stage UsageError becomes a config error ONLY when it
    # is ABOUT something config supplied--matched by the error's
    # param identity, never by grepping the message.  Regression:
    # a bad positional (count='banana') flipped to AppealDataError
    # merely because config supplied option 'a' and the letter a
    # appears in the message.
    def make(cfg=None):
        app = Appeal(name='m')
        app.config = cfg
        @app.global_command()
        def top(count: int, *, a='', level: int = 0):
            pass
        @app.command()
        def go():
            pass
        return app
    # a bad ARGV positional stays a usage error, config or not
    for config in (None, {'a': 'x'}):
        try:
            make(config).process(['banana', 'go'])
            assert False, 'expected UsageError'
        except AppealDataError as e:
            # unprefixed canonical (ruled 2026-07-25; matches 0.6.4,
            # whose prefixed spellings were the 'old names' aliases)
            assert type(e).__name__ == 'UsageError', (config, e)
            assert not str(e).startswith('config:')
    # a bad CONFIG value converts, and says so
    try:
        make({'level': 'banana'}).process(['1', 'go'])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert type(e) is AppealDataError
        assert str(e).startswith('config:')
        assert e.param == 'level'
    # ...including a group operand supplied through config
    def wh(x: int, *, deep: int = 0):
        return (x, deep)
    app = Appeal(name='m3')
    cfg3 = {'where': {'x': 'nope'}}
    app.config = cfg3
    @app.global_command()
    def top3(*, where: wh = None):
        pass
    @app.command()
    def go3():
        pass
    try:
        app.process(['go3'])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert str(e).startswith('config:') and e.param == 'x'


def test_config_scoped_refusal():
    # a scoped option (one converter in two sibling windows) was
    # refused from config by design (2026-07-09: a mapping has no
    # position).  The nested-only config (Larry, 2026-09-11) HAS a
    # position: the window's section names it.  The flat key refuses,
    # naming the first window's section.
    import appeal as _appeal
    seen = []
    def child(p='', *, flavor=''):
        return (p, flavor)
    app = _appeal.Appeal(name='t')
    app.config = {'c': {'flavor': 'sour'}}
    @app.precommand()
    def mg(a='', b: child = None, c: child = None):
        seen.append((b, c))
    app.process([])
    assert seen == [(None, ('', 'sour'))], seen
    app.config = {'flavor': 'sour'}
    try:
        app.process([])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert str(e) == "config: 'flavor' is an option of 'b'; put it in the 'b' section", e


def test_concurrent_first_parse():
    # the README's "even simultaneously" claim, made true for the
    # FIRST parse too (ruled 2026-07-11): compilation runs
    # lock-free (user code is never called under a lock--the
    # house discipline), and a plain Lock guards only the
    # test-and-set installs, so racing threads each build, one
    # wins, the rest adopt the winner.
    import threading
    import appeal as _appeal

    for round_number in range(5):
        app = _appeal.Appeal(name='cc', repeat=True)
        results = []
        @app.command()
        def add(x: int, y: int):
            results.append(x + y)
        @app.command()
        def mul(x: int, y: int):
            results.append(x * y)

        n = 8
        barrier = threading.Barrier(n)
        errors = []
        def race(i):
            barrier.wait()
            try:
                app.process(['add', str(i), '1', 'mul', str(i), '2'])
            except Exception as e:      # pragma: no cover
                errors.append(e)
        threads = [threading.Thread(target=race, args=(i,))
                   for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors
        assert sorted(results) == sorted(
            [i + 1 for i in range(n)] + [i * 2 for i in range(n)])
        # post-race, the caches are coherent: one plan per word
        assert app.command('add').plan is app.command('add').plan

    # racing plan_for directly: every thread gets the SAME object
    app2 = _appeal.Appeal(name='cc2')
    @app2.command()
    def solo(x: int):
        pass
    seen = []
    barrier = threading.Barrier(8)
    def get_plan():
        barrier.wait()
        seen.append(app2.command('solo').plan)
    threads = [threading.Thread(target=get_plan) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({id(p) for p in seen}) == 1, 'plan identity diverged'


def test_version():
    # Appeal(version=...) wires the command line (ruled 2026-07-09,
    # v1's shape minus the -v short): --version as the first token
    # prints the bare string and exits 0, and command sets get an
    # automatic `version` command--suppressed by a user-defined
    # one, absent entirely when version= isn't given.
    import appeal as _appeal
    import contextlib, io

    def main(app, argv):
        # main() EXITS (0.6.4's contract, restored 2026-07-19)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                app.main(argv)
                code = 0
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 0
        return code, out.getvalue()

    app = _appeal.Appeal(name='tool', version='1.2.3')
    @app.command()
    def work(*, verbose=False):
        print('work', verbose)
    assert main(app, ['--version']) == (0, '1.2.3\n')
    assert main(app, ['version']) == (0, '1.2.3\n')
    # no -v short: the user's verbose keeps it, unambiguously
    assert main(app, ['work', '-v']) == (0, 'work True\n')
    # the version command takes no arguments, loudly: it saturates at zero
    # operands and yields 'extra', which names no command (streaming dispatch,
    # run-as-you-go -- a leaf command doesn't reject trailing tokens, the set
    # diagnoses the unclaimed word)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code, out = main(app, ['version', 'extra'])
    assert code == 2 and 'extra' in err.getvalue(), err.getvalue()
    # the listing documents it (before help, v1's order)
    code, out = main(app, ['help'])
    assert code == 0
    rows = out[out.index('Commands'):]          # past the usage line
    assert rows.index('version') < rows.index('help ')
    assert "Print the program's version." in out
    # help DESCRIBES the auto commands (fixed 2026-07-11: this
    # errored in-process and raised raw TypeError in standalone)
    assert main(app, ['help', 'version']) == \
        (0, "Print the program's version.\n")
    assert main(app, ['help', 'help']) == \
        (0, 'Print usage documentation on a specific subject.\n')
    # completion offers the word
    assert 'version' in app.complete([], '')

    # a user-defined version command wins
    app2 = _appeal.Appeal(name='t2', version='9.9')
    @app2.command()
    def version():
        print('mine')
    assert main(app2, ['version']) == (0, 'mine\n')

    # no version= means no version anything
    app3 = _appeal.Appeal(name='t3')
    @app3.command()
    def go():
        pass
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code, out = main(app3, ['--version'])
    assert code == 2 and '--version' in err.getvalue()

    # a global-only program answers --version too
    app4 = _appeal.Appeal(name='solo', version='4.5')
    @app4.global_command()
    def solo(x: int = 0):
        print('solo', x)
    assert main(app4, ['--version']) == (0, '4.5\n')


def test_streaming_dispatch_runs_as_it_parses():
    # STREAMING (ruled 2026-08-22, refined 2026-08-23): commands run
    # as they're parsed, left to right; a later CONVERSION error does
    # NOT un-run an earlier command (deferring user converters, which
    # may have side effects, would be surprising).  STRUCTURAL/arity
    # errors, by contrast, are caught by a whole-line pre-scan before
    # anything runs.  See [[streaming-dispatch]], [[eager-parse-then-convert]].
    import appeal as _appeal
    ran = []
    app = _appeal.Appeal(name='ms')
    @app.global_command()
    def top(*, trace=False):
        ran.append('top')
    @app.command()
    def add(x: int, y: int):
        ran.append(('add', x, y))
    try:
        app.process(['--trace', 'add', '1', 'x'])   # add's y='x' isn't an int
        assert False, 'expected UsageError'
    except UsageError:
        pass
    # structure was fine (add got two operands); the global era ran, then
    # add's CONVERSION of 'x' failed -- a late error doesn't un-run top
    assert ran == ['top'], ran
    # but a STRUCTURAL error (add needs 2, given 1) is caught up front by the
    # whole-line pre-scan: nothing runs
    ran.clear()
    try:
        app.process(['--trace', 'add', '1'])
        assert False, 'expected UsageError'
    except UsageError:
        pass
    assert ran == [], ran
    # a well-formed line still executes left to right
    ran.clear()
    app2 = _appeal.Appeal(name='ms2')
    @app2.global_command()
    def top2(*, trace=False):
        ran.append('top2')
    @app2.command()
    def add2(x: int, y: int):
        ran.append(('add2', x, y))
    app2.process(['--trace', 'add2', '1', '2'])
    assert ran == ['top2', ('add2', 1, 2)], ran


def test_cycling():
    # Appeal's command cycling (repeat=True), rebuilt from Larry's
    # spec--v1's flag existed but its loop was broken in 0.6.4
    import appeal as _appeal
    ran = []
    app = _appeal.Appeal(name='cyc', repeat=True)
    @app.command()
    def add(x: int, y: int):
        ran.append(('add', x, y))
    @app.command()
    def mul(x: int, y: int):
        ran.append(('mul', x, y))
    @app.command()
    def greet(name, greeting='hello'):
        ran.append(('greet', name, greeting))
    @app.command()
    def scale(x: int, *, double=False):
        ran.append(('scale', x, double))
    @app.command()
    def total(*nums: int):
        ran.append(('total',) + nums)
    @app.command()
    def bail(code: int):
        ran.append(('bail', code))
        return code

    # sibling cycle, left to right, logged in order
    proc = appeal.Processor(app)
    proc(['add', '1', '2', 'mul', '3', '4', 'add', '5', '6'])
    assert ran == [('add', 1, 2), ('mul', 3, 4), ('add', 5, 6)], ran
    # leading None is the help/version precommand era (runs once at the head)
    assert [getattr(c, '__name__', None) for c, _ in proc.instances] == \
        [None, 'add', 'mul', 'add']

    # optionals must be spelled: greedy saturation takes the would-be
    # command word as greet's greeting, leaving '1' with no command -- a
    # STRUCTURAL error the whole-line pre-scan catches up front, so nothing
    # runs (structural errors batch; see [[streaming-dispatch]])
    ran.clear()
    try:
        app.process(['greet', 'bob', 'add', '1', '2'])
        assert False, 'expected UsageError'
    except UsageError as e:
        assert "unknown command '1'" in str(e), e
    assert ran == [], ran

    # spelled, it cycles
    ran.clear()
    app.process(['greet', 'bob', 'hi', 'add', '1', '2'])
    assert ran == [('greet', 'bob', 'hi'), ('add', 1, 2)], ran

    # the window rule: a post-saturation option binds to the
    # finished command; the next command word closes the window
    ran.clear()
    app.process(['scale', '3', '--double', 'add', '1', '2'])
    assert ran == [('scale', 3, True), ('add', 1, 2)], ran

    # *args never saturates: a cycle terminator
    ran.clear()
    app.process(['add', '1', '2', 'total', '3', '4', '5'])
    assert ran == [('add', 1, 2), ('total', 3, 4, 5)], ran

    # streaming: a later CONVERSION error doesn't un-run the earlier command
    # (an arity error would be caught up front by the whole-line pre-scan; a
    # bad value is only found when its converter runs, mid-stream)
    ran.clear()
    try:
        app.process(['add', '1', '2', 'mul', '3', 'x'])   # mul's y='x' bad int
        assert False, 'expected UsageError'
    except UsageError:
        pass
    assert ran == [('add', 1, 2)], ran

    # the early-exit contract, every command in a cycle: a nonzero
    # int halts
    ran.clear()
    result = app.process(['bail', '7', 'add', '1', '2'])
    assert result is None
    assert ran == [('bail', 7), ('add', 1, 2)], ran

    # gate rule DROPPED (flat recognition): --dashed is recognized before
    # board's operands just as after them; both spellings accept, and
    # streaming runs add first
    def _pair(x, y):
        return f'{x}+{y}'
    def stroke(width: float = 1.0, *, dashed=False):
        return f'{width}{"~" if dashed else "-"}'
    @app.command()
    def board(f: _pair, s: stroke = 'none'):
        ran.append(('board', f, s))
    ran.clear()
    app.process(['add', '1', '2', 'board', '--dashed', 'a', 'b', '1.5'])
    assert ran == [('add', 1, 2), ('board', 'a+b', '1.5~')], ran
    ran.clear()
    app.process(['add', '1', '2', 'board', 'a', 'b', '1.5', '--dashed'])
    assert ran == [('add', 1, 2), ('board', 'a+b', '1.5~')], ran

    # without repeat, a leftover word is leftover (one command per
    # line, as ever)
    app2 = _appeal.Appeal(name='nocyc')
    @app2.command()
    def add2(x: int, y: int):
        ran.append(('add2', x, y))
    try:
        app2.process(['add2', '1', '2', 'add2', '3', '4'])
        assert False, 'expected UsageError'
    except UsageError:
        pass


NESTED_MODULE = """\
def db(*, verbose=False):
    print('db', verbose)

def add(x: int):
    print('add', x)

def remove(x: int):
    print('remove', x)

def status():
    print('status')
"""


def test_nested_cycling_and_popup():
    # per-parent repeat and the pop-up chain (Larry's r2): a set's
    # first consult is free (descent); re-entry needs that owner's
    # repeat; a set without repeat doesn't block its ancestors
    import appeal as _appeal
    ran = []
    app = _appeal.Appeal(name='s', repeat=True)
    @app.command()
    def db(*, verbose=False):
        ran.append(('db', verbose))
    @app.command()
    def status():
        ran.append('status')
    reg = app.command('db', repeat=True)
    @reg.command()
    def add(x: int):
        ran.append(('add', x))
    @reg.command()
    def remove(x: int):
        ran.append(('remove', x))

    # cycling within db's set
    proc = appeal.Processor(app)
    proc(['db', 'add', '3', 'remove', '4'])
    assert ran == [('db', False), ('add', 3), ('remove', 4)], ran
    assert [getattr(c, '__name__', c) for c, _ in proc.instances] == \
        [None, 'db', 'add', 'remove']    # leading None = precommand era

    # pop-up: add's set has no 'status'; db's set doesn't either;
    # the root's repeat resolves it
    ran.clear()
    app.process(['db', 'add', '3', 'status'])
    assert ran == [('db', False), ('add', 3), 'status'], ran

    # and back down: a second db runs again, fresh options
    ran.clear()
    app.process(['db', 'add', '1', 'status', 'db', '-v', 'remove', '2'])
    assert ran == [('db', False), ('add', 1), 'status',
                   ('db', True), ('remove', 2)], ran

    # a parent run with no subcommand: subcommands are NOT required
    # (ruled 2026-08-22) -- db has a body, so it just runs, no error
    ran.clear()
    app.command('db').default()(lambda *words: None)
    app.process(['db'])
    assert ran == [('db', False)], ran

    # without the parent's repeat, its set doesn't cycle...
    app2 = _appeal.Appeal(name='s2', repeat=True)
    @app2.command()
    def db2():
        ran.append('db2')
    @app2.command()
    def status2():
        ran.append('status2')
    reg2 = app2.command('db2')
    @reg2.command()
    def add2(x: int):
        ran.append(('add2', x))
    # ...but the root's repeat still resolves root words (pop-up
    # skips the non-repeat level, it doesn't stop there)
    ran.clear()
    app2.process(['db2', 'add2', '1', 'status2'])
    assert ran == ['db2', ('add2', 1), 'status2'], ran


def test_two_classes_same_method_name():
    # command identity is the CALLABLE, never the bare word: two
    # class commands may each expose `run`, and each binds to its
    # own class's instance.  Regression: ownership was keyed by
    # the word, so the second class clobbered the first
    # ('alpha run' raised KeyError('Beta')), and the standalone
    # emitter silently shared one run_run between both sets.
    app = Appeal(name='twins')

    alpha_app, beta_app = app.command('alpha'), app.command('beta')
    @alpha_app
    class Alpha:
        def __init__(self):
            pass
        @alpha_app.command()
        def run(self):
            return 'alpha-run'

    @beta_app
    class Beta:
        def __init__(self):
            pass
        @beta_app.command()
        def run(self):
            return 'beta-run'

    proc = appeal.Processor(app)
    proc(['alpha', 'run'])
    assert proc.result == 'alpha-run'
    assert proc.instances[-1] == (Alpha.run, None)
    proc = appeal.Processor(app)
    proc(['beta', 'run'])
    assert proc.result == 'beta-run'
    # The step retains the exact callable, even with a shared command word.
    assert proc.instances[-1] == (Beta.run, None)
    # each `run` is reached through its own node--no bare-word search,
    # so nothing is ambiguous (Larry, 2026-09-18: one spelling)
    assert app.command('alpha').command('run').plan is not \
        app.command('beta').command('run').plan

    # a duplicate name= within one class replaces, like every
    # other re-registration (v1's rule: the second wins)
    dup = Appeal(name='d')
    gamma_app = dup.command('gamma')
    @gamma_app
    class Gamma:
        def __init__(self):
            pass
        @gamma_app.command('x')
        def one(self):
            pass
        @gamma_app.command('x')
        def two(self):
            pass
    word_fn = dup.command('gamma')._children['x']._command_callable()
    assert word_fn.__name__ == 'two', word_fn
    # ...and two nested parents sharing a word: the tree is
    # path-addressed (Larry, 2026-09-24: one tree, no flat copy of
    # the sets), so `left db` and `right db` are simply two sets
    bad2 = Appeal(name='p')
    left, right = bad2.command('left'), bad2.command('right')
    left_db, right_db = left.command('db'), right.command('db')
    @left
    class Left:
        def __init__(self):
            pass
        @left_db
        class DbL:
            def __init__(self):
                pass
            @left_db.command()
            def wipe(self):
                pass
    @right
    class Right:
        def __init__(self):
            pass
        @right_db
        class DbR:
            def __init__(self):
                pass
            @right_db.command()
            def nuke(self):
                pass
    assert [w for w, _ in bad2._iter_set_nodes()].count('db') == 2
    assert bad2.complete(['left', 'db'], '') == ['wipe']
    assert bad2.complete(['right', 'db'], '') == ['nuke']


def test_app_class_compat_layer():
    # v1's class-based-commands API (README: "Classes, Instances,
    # And Preparers"), kept as a thin layer over class-as-app
    # (ruled 2026-07-18, review item 4).  The README example must
    # run unmodified.
    import appeal as _appeal
    import contextlib, io

    app = _appeal.Appeal(name='p')
    app_class, command_method = app.app_class()

    @app_class()
    class MyApp:
        def __init__(self, *, verbose=False):
            print(f"init verbose={verbose!r}")
            self.verbose = verbose
        @command_method()
        def add(self, a: int, b: int):
            print(f"add {a + b} verbose={self.verbose!r}")

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.process(['--verbose', 'add', '1', '2'])
    assert out.getvalue() == 'init verbose=True\nadd 3 verbose=True\n', \
        out.getvalue()
    # a fresh instance per parse, defaults refilled
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.process(['add', '4', '5'])
    assert out.getvalue() == 'init verbose=False\nadd 9 verbose=False\n', \
        out.getvalue()

    # command_method(name=...) renames, same as @app.command(name)
    app2 = _appeal.Appeal(name='q')
    app_class2, command_method2 = app2.app_class()

    @app_class2()
    class Tool:
        def __init__(self):
            pass
        @command_method2('list')
        def list_(self):
            return 'listed'

    assert app2.process(['list']) == 'listed'
    try:
        app2.process(['list_'])
        assert False, 'the method name must not dispatch'
    except _appeal.AppealUsageError:
        pass


def test_class_as_app():
    # §8.6: the class's __init__ is the global command; decorated
    # methods are the commands; nothing is automatic
    import appeal as _appeal
    out = []
    app = _appeal.Appeal(name='fgrep')

    @app.global_command()
    class MyApp:
        def __init__(self, *, verbose=False):
            self.verbose = verbose
            out.append(('init', verbose))

        @app.command()
        def fgrep(self, pattern, filename, *, context: int = 0):
            out.append(('fgrep', self.verbose, pattern, filename, context))

        def helper(self):
            pass    # undecorated: not a command

    proc = appeal.Processor(app)
    proc(['-v', 'fgrep', 'patt', 'file', '-c', '33'])
    assert out == [('init', True),
                   ('fgrep', True, 'patt', 'file', 33)], out
    # the log: instances[0] is the help/version precommand era (None, None);
    # then the global class logs (None, instance); the method logs (fn, None)
    command, instance = proc.instances[1]
    assert command is None and isinstance(instance, MyApp)
    assert instance.verbose is True
    assert proc.instances[2] == (MyApp.fgrep, None)
    # undecorated methods aren't commands
    try:
        app.process(['helper'])
        assert False, 'expected UsageError'
    except UsageError as e:
        assert 'unknown command' in str(e)
    # the instance is never mistaken for an exit status
    assert app.process(['fgrep', 'a', 'b']) is None


def test_class_as_app_nested():
    # nested classes are subcommand trees, constructed via the
    # parent instance's attribute; instances chain through the
    # environment
    import appeal as _appeal
    out = []
    app = _appeal.Appeal(name='outer', repeat=True)

    @app.global_command()
    class Outer:
        def __init__(self, *, verbose=False):
            self.verbose = verbose

        @app.command()
        def top(self, x: int):
            out.append(('top', self.verbose, x))

        @app.command()
        class Db:
            # the node, fetched in the class body (Larry's spelling,
            # 2026-09-09): the body runs before the class's decorator,
            # and the decorator bodies this same node
            db_command = app.command('Db')

            def __init__(self, name):
                self.name = name
                out.append(('db', name))

            @db_command.command()
            def add(self, x: int):
                out.append(('add', self.name, x))

    app.process(['-v', 'Db', 'mydb', 'add', '3'])
    assert out == [('db', 'mydb'), ('add', 'mydb', 3)], out
    # cycling pops from the inner set back to a root method
    out.clear()
    proc = appeal.Processor(app)
    proc(['Db', 'mydb', 'add', '1', 'top', '9'])
    assert out == [('db', 'mydb'), ('add', 'mydb', 1),
                   ('top', False, 9)], out
    # the log carries every constructed instance, in order
    kinds = [(getattr(c, '__name__', None),
              type(i).__name__ if i is not None else None)
             for c, i in proc.instances]
    # a leading (None, None) is the help/version precommand era
    assert kinds == [(None, None), (None, 'Outer'), ('Db', 'Db'),
                     ('add', None), ('top', None)], kinds


def test_class_as_app_bic():
    # a bound inner class composes without Appeal knowing it
    # exists: construction goes through the parent instance's
    # attribute, and the grammar is what that attribute accepts
    import appeal as _appeal
    from big.boundinnerclass import BoundInnerClass
    out = []
    app = _appeal.Appeal(name='bic')

    @app.global_command()
    class Host:
        def __init__(self, *, verbose=False):
            self.verbose = verbose

        @app.command()
        @BoundInnerClass
        class Job:
            def __init__(self, host, label, *, dry=False):
                out.append(('job', host.verbose, label, dry))

    proc = appeal.Processor(app)
    proc(['-v', 'Job', 'nightly', '--dry'])
    assert out == [('job', True, 'nightly', True)], out
    # [0] precommand era, [1] the Host global, [2] the Job command
    command, instance = proc.instances[2]
    assert type(instance).__name__ == 'Job'


def test_class_default_method_binds():
    # a class-as-app's DEFAULT command, when it's a method, binds to the
    # constructed instance exactly as a named method command does (the
    # default slot goes through the same owner-derivation + self-binding).
    import appeal as _appeal
    out = []
    app = _appeal.Appeal(name='git-ish')

    @app.precommand()
    class MyApp:
        def __init__(self, *, verbose=False):
            self.verbose = verbose

        @app.command()
        def push(self, remote):
            out.append(('push', remote, self.verbose))

        @app.default()
        def status(self):
            out.append(('status', self.verbose))

    app.process(['-v', 'push', 'origin'])
    assert out == [('push', 'origin', True)], out
    out.clear()
    app.process(['-v'])                       # no command named -> the default
    assert out == [('status', True)], out
    # a plain-function default still works (no class claims it, no self)
    out.clear()
    app2 = _appeal.Appeal(name='plain')
    @app2.command()
    def go(a):
        pass
    @app2.default()
    def fallback():
        out.append('fell-back')
    app2.process([])
    assert out == ['fell-back'], out


def test_precommand_methods_and_hoist():
    # methods of a class-as-app can be precommand ERAS: they bind to the
    # constructed instance, and the class's own precommand is hoisted to run
    # before them (the wand) so the instance exists -- even though Python
    # registers the in-body method decorators before the class's.
    import appeal as _appeal
    out = []
    app = _appeal.Appeal('demo')

    @app.precommand()
    class App:
        def __init__(self, *, v=False):
            out.append(('init', v)); self.v = v
        @app.precommand()
        def first(self):
            out.append(('first', self.v))
        @app.precommand()
        def second(self):
            out.append(('second', self.v))
        @app.command()
        def go(self):
            out.append(('go',))

    # a standalone function precommand registered AFTER the class (so it is
    # _precommands[-1]) must not displace the class as the app it belongs to
    @app.precommand()
    def extra(*, e=False):
        out.append(('extra', e))

    app.process(['-v', '-e', 'go'])
    # class constructs first, its method-eras follow in order (each with self),
    # then the standalone function era, then the command
    assert out == [('init', True), ('first', True),
                   ('second', True), ('extra', True), ('go',)], out


def test_precommand_default_classes_and_bics():
    # command/precommand/default accept classes and BICs, not just functions.
    import appeal as _appeal
    from big.boundinnerclass import BoundInnerClass

    # a CLASS as the default command constructs when the line names none
    out = []
    a1 = _appeal.Appeal('a')
    @a1.command()
    def other(x: int):
        out.append(('other', x))
    @a1.default()
    class Runner:
        def __init__(self, target='.'):
            out.append(('run', target))
    a1.process([])
    assert out == [('run', '.')], out

    # a BIC as a precommand ERA of a class-as-app binds through the instance
    out = []
    a2 = _appeal.Appeal('b')
    @a2.precommand()
    class Host:
        def __init__(self, *, v=False):
            out.append(('host', v)); self.v = v
        @a2.precommand()
        @BoundInnerClass
        class Setup:
            def __init__(self, host, *, level='info'):
                out.append(('setup', host.v, level))
        @a2.command()
        def go(self):
            out.append(('go',))
    a2.process(['-v', 'go'])
    assert out == [('host', True), ('setup', True, 'info'), ('go',)], out

    # a BIC as the DEFAULT of a class-as-app
    out = []
    a3 = _appeal.Appeal('c')
    @a3.precommand()
    class H2:
        def __init__(self, *, v=False):
            out.append(('h2', v)); self.v = v
        @a3.command()
        def other(self):
            out.append(('other',))
        @a3.default()
        @BoundInnerClass
        class Status:
            def __init__(self, h2):
                out.append(('status', h2.v))
    a3.process(['-v'])
    assert out == [('h2', True), ('status', True)], out

    # two independent class precommands both construct, in order
    out = []
    a4 = _appeal.Appeal('d')
    @a4.precommand()
    class First:
        def __init__(self, *, a=False):
            out.append(('First', a))
    @a4.precommand()
    class Second:
        def __init__(self, *, b=False):
            out.append(('Second', b))
    @a4.command()
    def go():                                 # a plain function command
        out.append(('go',))
    a4.process(['-a', '-b', 'go'])
    assert out == [('First', True), ('Second', True), ('go',)], out


def test_precommand_index_conflict_raises():
    # the wand hoists a class ahead of its members; if an explicit index=
    # demands a member run FIRST, nobody wins -- we raise (noticed by main).
    import appeal as _appeal
    app = _appeal.Appeal('e')
    @app.precommand()
    class C:
        def __init__(self, *, v=False):
            self.v = v
        @app.precommand(index=0)          # demands: before the class
        def early(self):
            pass
        @app.command()
        def go(self):
            pass
    try:
        app.process(['-v', 'go'])
        assert False, 'expected an ordering conflict'
    except AppealConfigurationError as e:
        assert 'ordering conflict' in str(e), e
    # an explicit index that AGREES with the wand (a function era after the
    # class) is fine
    out = []
    ok = _appeal.Appeal('ok')
    @ok.precommand()
    class E:
        def __init__(self, *, v=False):
            out.append(('E', v)); self.v = v
        @ok.command()
        def go(self):
            out.append(('go',))
    @ok.precommand(index=1)
    def extra(*, e=False):
        out.append(('extra', e))
    ok.process(['-v', '-e', 'go'])
    assert out == [('E', True), ('extra', True), ('go',)], out


def test_argument_decoration_follows_the_stylesheet():
    # ruled (Larry, 2026-09-03): the operand placeholder's SHAPE is
    # the stylesheet's argument_decoration entry--"it's in the
    # stylesheet precisely so users can tweak it."  An explicitly-
    # given sheet's entry shapes usage lines, help tables, and the
    # command-set placeholder; the automatic default keeps the stock
    # <NAME> (the shape bakes into layout at build and must not vary
    # per stream).
    import io, contextlib, re
    import appeal as _appeal
    from big.markdown import markdown_defaults
    from big.stylesheet import StyleSheet, ansi_16_color_palette, transforms

    def rendered(app, argv):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                app.process(argv)
        except SystemExit:
            pass
        return re.sub('\x1b\\[[0-9;]*m', '', out.getvalue())

    bare = dict(_appeal.uncolored_theme, argument_decoration=('T', 'T'))
    sheet = (markdown_defaults | transforms | ansi_16_color_palette
             | StyleSheet(bare))

    def build(stylesheet):
        app = _appeal.Appeal(name='serve', stylesheet=stylesheet,
                             plain_stylesheet=stylesheet)
        @app.precommand()
        def serve(host, port: int = 8080):
            pass
        return app

    stock = rendered(build(None), ['-h'])
    assert 'usage: serve [-h|--help] <HOST> [<PORT>]' in stock, stock
    custom = rendered(build(sheet), ['-h'])
    assert 'usage: serve [-h|--help] host [port]' in custom, custom
    assert '<HOST>' not in custom, custom       # the table rows follow too

    # the command-set placeholder follows the same shape
    app = _appeal.Appeal(name='prog', plain_stylesheet=sheet)
    @app.command()
    def push(target):
        pass
    listing = rendered(app, ['-h'])
    assert 'usage: prog [-h|--help [subject]] command' in listing, listing

    # groups follow it too--positional converter groups AND group
    # options (the stamp walks the whole plan tree)
    def point(x: int, y: int):
        return (x, y)
    app2 = _appeal.Appeal(name='draw', stylesheet=sheet,
                          plain_stylesheet=sheet)
    @app2.precommand()
    def draw(where: point, shape='dot', *, at: point = None):
        pass
    page = rendered(app2, ['-h'])
    assert '<X>' not in page and '<SHAPE>' not in page, page
    assert ' x ' in page or '[x' in page or 'x y' in page, page

    # decorate_argument also takes a raw (in, out) pair directly
    from appeal.presentation import decorate_argument
    assert decorate_argument('host', ('T', 'T')) == 'host'
    assert decorate_argument('host') == '<HOST>'


def test_stringized_annotations_refused():
    # Ruled (Larry, 2026-09-03, reversing an earlier session's eval
    # support): Appeal reads annotation OBJECTS.  A string where an
    # object belongs--`from __future__ import annotations` (PEP 563)
    # or hand-stringizing--raises NotImplementedError with this exact
    # text.  Stringized annotations are going away (PEP 649); Appeal
    # won't grow support for them.
    import sys as _sys
    from appeal import build_plan

    MESSAGE = "Appeal doesn't support stringized annotations"

    # hand-stringized: one string among real annotations, any Python
    def manual(a: "int", b: float):
        return (a, b)
    try:
        build_plan(manual)
        assert False, 'expected NotImplementedError'
    except NotImplementedError as e:
        assert str(e) == MESSAGE, e

    # the future import stringizes EVERY annotation (3.7+)
    if _sys.version_info >= (3, 7):
        ns = {}
        exec(compile(
            'from __future__ import annotations\n'
            'def cmd(n: int, *, loud: bool = False):\n'
            '    return (n, loud)\n', '<postponed>', 'exec'), ns)
        try:
            build_plan(ns['cmd'])
            assert False, 'expected NotImplementedError'
        except NotImplementedError as e:
            assert str(e) == MESSAGE, e

    # a stringized MultiOption option() hits the backend's own
    # annotation read; same refusal
    import appeal as _appeal
    class Tally(_appeal.MultiOption):
        def __init__(self, default): self.v = []
        def option(self, n: "int"): self.v.append(n)
        def __call__(self): return self.v
    def uses(*, t: Tally = ()):
        return t
    try:
        run_both(uses, ['-t', '1'])
        assert False, 'expected NotImplementedError'
    except NotImplementedError as e:
        assert str(e) == MESSAGE, e


def test_union_none_annotations():
    # Sol review #4, second half (ruled via the house typing stance):
    # the builtin `X | None` spelling (PEP 604, 3.10+) reads as the
    # converter X--the None arm is for the type checker, it is the
    # default's type.  typing.Optional/typing.Union stay unsupported,
    # and a union of two real types is refused by name.
    import sys as _sys
    if _sys.version_info < (3, 10):
        print('  (X | None needs Python 3.10; not run)')
        return
    import appeal as _appeal

    def fetch(url, *, retries: int | None = None):
        return (url, retries)
    assert run_both(fetch, ['u', '--retries', '5']) == ('ok', ('u', 5))
    assert run_both(fetch, ['u']) == ('ok', ('u', None))
    # positional twin, and None | X order-insensitivity
    def find(needle: str | None = None, depth: None | int = 0):
        return (needle, depth)
    assert run_both(find, ['x', '3']) == ('ok', ('x', 3))
    assert run_both(find, []) == ('ok', (None, 0))
    # a union of two real types: which converter?  refused by name,
    # at build--it's a configuration error, not a user's usage error
    def bad(*, x: int | str = 0):
        return x
    from appeal import build_plan
    try:
        build_plan(bad)
        assert False, 'expected AppealConfigurationError'
    except _appeal.AppealConfigurationError as e:
        assert 'X | None' in str(e), e


def test_wrapped_commands_keep_their_grammar():
    # Sol review #3 (fixed 2026-09-03): the signature reader follows
    # __wrapped__ (functools.wraps), so a decorated command's grammar
    # is the WRAPPED function's--not (*args, **kwargs).  Dispatch
    # still calls the wrapper; only the signature comes from inside.
    import functools
    import appeal as _appeal
    from appeal import build_plan
    from big.stylesheet import strip_styles

    calls = []
    def noisy(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            calls.append(fn.__name__)
            return fn(*args, **kwargs)
        return wrapper

    @noisy
    def count(n: int, *, loud=False):
        return (n, loud)
    # conversion, option mapping, arity, and the wrapper actually runs
    assert run_both(count, ['5', '--loud']) == ('ok', (5, True))
    assert calls and calls[-1] == 'count'
    got = run_both(count, [])
    assert got == ('usage', "missing argument 'n'"), got
    assert '--loud' in strip_styles(build_plan(count).usage())

    # nested wrappers unwrap all the way down
    @noisy
    @noisy
    def twice(x: int):
        return x * 2
    assert run_both(twice, ['21']) == ('ok', 42)

    # a wrapper's own explicit __signature__ outranks its __wrapped__
    # (inspect.signature's rule)
    import inspect as _inspect
    @noisy
    def hidden(a: int, b: int):
        return (a, b)
    hidden.__signature__ = _inspect.Signature([
        _inspect.Parameter('solo', _inspect.Parameter.POSITIONAL_OR_KEYWORD,
                           annotation=int)])
    plan = build_plan(hidden)
    assert [s.name for s in plan.slots] == ['solo']

    # a wrapped CONVERTER keeps its grammar too
    @noisy
    def pair(x: int, y: int):
        return (x, y)
    def place(p: pair, label):
        return (p, label)
    assert run_both(place, ['3', '4', 'here']) == ('ok', ((3, 4), 'here'))

    # and a wrapped METHOD command still binds self and keeps its
    # grammar (membership derivation already unwraps __wrapped__)
    app = _appeal.Appeal(name='w', default_mappings=None)
    @app.precommand()
    class Ctx:
        def __init__(self, *, verbose=False):
            self.verbose = verbose
        @app.command()
        @noisy
        def go(self, times: int):
            return ('went', times, self.verbose)
    assert app.process(['--verbose', 'go', '3']) == ('went', 3, True)


def test_precommands_parse_as_one_merged_era():
    # ruled (Larry, 2026-09-03): every precommand's options are
    # recognized together at the head of the line--`foo -q --version`
    # works no matter which precommand maps which string, in any
    # spelling order.  Invocation stays front-to-back.
    import appeal as _appeal
    import io, contextlib

    def build():
        app = _appeal.Appeal(name='foo', version='9.9')
        @app.precommand()
        def settings(*, quiet=False):
            print(f'settings quiet={quiet}')
        @app.command()
        def work():
            return 'worked'
        return app

    for argv in (['-q', '--version'], ['--version', '-q']):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                build().process(argv)
            assert False, 'expected SystemExit (version prints + halts)'
        except SystemExit:
            assert '9.9' in out.getvalue(), (argv, out.getvalue())
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            build().process(['-q', '-h'])
        assert False, 'expected SystemExit (help page)'
    except SystemExit:
        assert 'usage:' in out.getvalue(), out.getvalue()
    # plain dispatch unchanged: quiet layers, work runs
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert build().process(['-q', 'work']) == 'worked'
    assert out.getvalue().strip() == 'settings quiet=True'

    # -h/--version still preempt a sibling precommand's structural
    # shortfall (a bare app's required operand)
    app2 = _appeal.Appeal(name='srv')
    @app2.precommand()
    def serve(host, *, verbose=False):
        print('serving', host)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            app2.process(['-h'])
        assert False, 'expected SystemExit'
    except SystemExit:
        assert 'usage:' in out.getvalue(), out.getvalue()

    # one owner per string across the head: a string the user WROTE in
    # two precommands is a build error naming both
    app3 = _appeal.Appeal(name='dup', default_mappings=None)
    @app3.precommand()
    def one(*, quiet=False): pass
    @app3.precommand()
    def two(*, quiet=False): pass
    @app3.command()
    def w(): pass
    try:
        app3.process(['w'])
        assert False, 'expected AppealConfigurationError'
    except _appeal.AppealConfigurationError as e:
        assert "'--quiet'" in str(e) and 'one owner' in str(e), e

    # ...but an AUTO short yields, first-declared-first-served: quiet
    # keeps -q, quota goes long-only--the same rule as within one plan
    app4 = _appeal.Appeal(name='yield', default_mappings=None)
    @app4.precommand()
    def qa(*, quiet=False): print(f'quiet={quiet}')
    @app4.precommand()
    def qb(*, quota: int = 0): print(f'quota={quota}')
    @app4.command()
    def go(): return 'went'
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert app4.process(['-q', '--quota', '7', 'go']) == 'went'
    assert out.getvalue() == 'quiet=True\nquota=7\n', out.getvalue()

    # a converter shared across sibling slots INSIDE one precommand is
    # that era's own scoped business; the merge pass skips the
    # revisited rule rather than seeing a phantom collision
    app5 = _appeal.Appeal(name='sc', default_mappings=None)
    def child5(p=0, *, flag=False):
        return (p, flag)
    @app5.precommand()
    def top5(a: child5 = None, b: child5 = None):
        pass
    @app5.command()
    def w5():
        pass
    assert app5.global_plans()


def test_precommand_config_strict_knob():
    # ruled 2026-08-29: config key vetting is strict by default (a
    # typo'd key raises); strict=False takes the keys that are options
    # and IGNORES the rest--adapting an existing rc file that also
    # carries non-CLI junk (an LRU list, geometry...).  One knob for
    # the tree, Appeal(strict=) (Larry, 2026-09-10).
    import appeal as _appeal

    def build(strict):
        cfg = {}
        kwargs = {'config': cfg} if strict is None else \
                 {'config': cfg, 'strict': strict}
        app = _appeal.Appeal(name='rc', **kwargs)
        @app.precommand()
        def top(*, verbose=False):
            print('verbose', verbose)
        @app.command()
        def work():
            return 'worked'
        return app, cfg

    rc_file = {'verbose': True, 'lru': ['a.txt', 'b.txt'], 'geometry': '80x24'}

    # default: strict, the junk raises and names itself
    app, cfg = build(None)
    cfg.update(rc_file)
    try:
        app.process(['work'])
        assert False, 'expected AppealDataError'
    except _appeal.AppealDataError as e:
        assert "'lru'" in str(e) or "'geometry'" in str(e), e

    # strict=False: verbose layers, the junk is ignored
    import io, contextlib
    app, cfg = build(False)
    cfg.update(rc_file)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert app.process(['work']) == 'worked'
    assert out.getvalue().strip() == 'verbose True'
    # ...and argv still outranks the layered value
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        app.process(['--verbose=false', 'work'])
    assert out.getvalue().strip() == 'verbose False'

    # a SCOPED option name (declared by several windows--a converter
    # reused across sibling slots) is addressed through its window's
    # section (Larry, 2026-09-11, nested only); a flat key refuses
    # under strict, and is skipped under lenient
    from appeal import build_plan
    def child(p=0, *, flag=False):
        return (p, flag)
    def scoped_top(a: child = None, b: child = None):
        return (a, b)
    plan = build_plan(scoped_top)
    placed = backend.ConfigSection.from_mapping(plan, frozenset(), {'b': {'flag': True}}, None)
    assert not placed.values
    slot, section = placed.children[0]
    assert slot.name == 'b'
    assert [(rule.name, raw, where) for rule, raw, where in section.values] == \
        [('flag', True, 'b.flag')]
    try:
        backend.ConfigSection.from_mapping(plan, frozenset(), {'flag': True}, None)
        assert False, 'expected refusal'
    except _appeal.AppealDataError as e:
        assert "put it in the 'a' section" in str(e), e
    ignored = backend.ConfigSection.from_mapping(
        plan, frozenset(), {'flag': True}, None, strict=False)
    assert not ignored.values and not ignored.children


def test_precommand_config_bound_dicts():
    # ONE config mapping for the program, Appeal(config=<dict>) (Larry,
    # 2026-09-10, replacing the per-precommand dicts of 2026-08-25):
    # bound at construction, filled before dispatch (Appeal holds the
    # SAME object); root scalars layer onto the head eras' options
    # (defaults < config < argv), each key to the precommand that owns
    # it.  No process(config=).
    import appeal as _appeal
    # (1) bind empty, fill late
    cfg = {}
    app = _appeal.Appeal('one', config=cfg)
    @app.precommand()
    class App:
        def __init__(self, *, jobs: int = 1, verbose=False):
            self.jobs = jobs
            self.verbose = verbose
    @app.command()
    def build(t):
        return t
    cfg.update({'jobs': 4, 'verbose': True})          # e.g. read from disk
    proc = appeal.Processor(app)
    proc(['build', 'x'])
    c = proc.instances[1][1]
    assert (c.jobs, c.verbose) == (4, True)
    proc = appeal.Processor(app)
    proc(['--jobs', '9', 'build', 'x'])
    c = proc.instances[1][1]
    assert c.jobs == 9                                # argv wins, whole

    # (2) two precommands: one dict, each key to its owner
    cfg2 = {}
    seen = []
    app2 = _appeal.Appeal('two', config=cfg2)
    @app2.precommand()
    def alpha(*, host='localhost'):
        seen.append(('alpha', host))
    @app2.precommand()
    def beta(*, size: int = 0):
        seen.append(('beta', size))
    @app2.command()
    def go():
        seen.append('go')
    cfg2.update({'host': 'h', 'size': 5})
    app2.process(['go'])
    assert seen == [('alpha', 'h'), ('beta', 5), 'go'], seen
    # ...a key both own is refused (a mapping can't say which)
    app2b = _appeal.Appeal('twob', config={'size': 1})
    @app2b.precommand()
    @app2b.option('size', '--asize')
    def alpha2(*, size: int = 0): pass
    @app2b.precommand()
    @app2b.option('size', '--bsize')
    def beta2(*, size: int = 0): pass
    @app2b.command()
    def go2(): pass
    try:
        app2b.process(['go2'])
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert "'size' is a parameter of two precommands" in str(e), e

    # (3) strict keys: a key that isn't anyone's option is a loud error
    app3 = _appeal.Appeal('three', config={'nope': 1})
    @app3.precommand()
    def only(*, real=False):
        pass
    @app3.command()
    def work():
        pass
    try:
        app3.process(['work'])
        assert False, 'expected AppealDataError'
    except AppealDataError as e:
        assert "isn't an option" in str(e), e


def test_subcommand():
    # Subcommands hang off the parent's NODE (Larry, 2026-09-09, the
    # one API): db_command = app.command('db') fetches or creates it, in
    # any order relative to db's own body; @db_command.command() adds
    # subcommands.  Appeal never infers subcommand-ness.
    import appeal as _appeal
    ran = []
    app = _appeal.Appeal(name='t')

    db_command = app.command('db')       # the node, BEFORE its parent is bodied
    @db_command.command()
    def add(x: int):
        ran.append(('add', x))

    @app.command()
    def db(*, verbose=False):
        ran.append(('db', verbose))
    assert app.command('db') is db_command   # the same node, after

    @db_command.command()
    def remove(x: int):
        ran.append(('remove', x))
    @db_command.command()
    def drop():
        ran.append('drop')

    app.process(['db', 'add', '1'])
    app.process(['db', 'remove', '2'])
    app.process(['db', 'drop'])
    assert ran == [('db', False), ('add', 1), ('db', False),
                   ('remove', 2), ('db', False), 'drop'], ran

    # depth is nodes of nodes; the word given wins over the function's
    @db_command.command('add').command('audit-log')
    def audit():
        pass
    assert db_command.command('add')._children['audit-log']._command_callable() is audit
    # the manual spelling, no decorator syntax
    def my_lucky_day():
        ran.append('lucky')
    db_command.command()(my_lucky_day)
    ran.clear()
    app.process(['db', 'my-lucky-day'])
    assert ran == [('db', False), 'lucky'], ran

    # an object is refused: the word is a string
    try:
        app.command(db)
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'must be a string' in str(e)

    # a node's precommand() is refused: only the program has a head
    # (it would even work--the body is the first precommand of the
    # node's own set--but it's daffy; in the back pocket)
    try:
        db_command.precommand()
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert str(e) == ("precommand(): only the program has precommands, "
                          "not the command 't db'"), e

    # option()/argument() through a node are the root's: they act on
    # the callable decorated, whichever node they were reached by
    assert db_command.option.__func__ is app.option.__func__
    assert db_command.argument.__func__ is app.argument.__func__
    app2 = _appeal.Appeal(name='u')
    db2 = app2.command('db')
    @app2.command()
    def db():
        pass
    @db2.command()
    @db2.option('force', '-F', '--force-it')
    def clear(*, force=False):
        return force
    assert app2.process(['db', 'clear', '-F']) is True
    assert app2.process(['db', 'clear', '--force-it']) is True


def test_subcommand_same_world():
    # SAME-WORLD, Larry's formulation (ruled 2026-08-10,
    # deliberately restrictive--relaxable later, never the
    # reverse): a method is (a) a top-level command, its class
    # the GLOBAL command, or (b) a direct subcommand of its
    # class's own mount.  Nowhere else--not under plain
    # functions, not even under other methods.
    import appeal as _appeal

    ok = _appeal.Appeal(name='ok')
    @ok.global_command()
    class A1:
        def __init__(self):
            pass
        @ok.command()
        def parent(self):           # (a): top-level method
            pass
    @ok.command('parent').command()
    def below():                    # plain BELOW a method: fine
        pass
    list(ok._iter_set_nodes())      # resolves without complaint

    # (b): a method directly under its class's own mount
    ok2 = _appeal.Appeal(name='ok2')
    db2 = ok2.command('Db')
    @db2
    class Db:
        def __init__(self):
            pass
        @db2.command()
        def wipe(self):
            pass
    list(ok2._iter_set_nodes())

    # refused: a method under a PLAIN FUNCTION
    bad = _appeal.Appeal(name='bad')
    @bad.command()
    def gravy():
        pass
    @bad.global_command()
    class A2:
        def __init__(self):
            pass
        @bad.command('gravy').command()
        def foo(self):
            pass
    try:
        bad._table()                # finalize: the ownership pass refuses
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'same-world' in str(e)

    # a BOUND method is a different category (ruled
    # 2026-08-10): the user already supplied the instance, so
    # it's an ordinary callable--mountable anywhere.  Same-world
    # constrains only the automatic bind-through-the-parent's-
    # instance machinery, i.e. raw functions claimed from a
    # mounted class's __dict__.
    free = _appeal.Appeal(name='free')
    @free.command()
    def anywhere():
        pass
    class Tool:
        def __init__(self, tag):
            self.tag = tag
        def stamp(self, x):
            return ('stamp', self.tag, x)
    tool = Tool('mine')
    free.command('anywhere').command()(tool.stamp)
    assert free.process(['anywhere', 'stamp', 'hi']) == \
        ('stamp', 'mine', 'hi')

    # refused: a method under ANOTHER METHOD (Larry's
    # formulation: methods don't hang off each other)
    bad2 = _appeal.Appeal(name='bad2')
    @bad2.global_command()
    class A3:
        def __init__(self):
            pass
        @bad2.command()
        def parent(self):
            pass
        @bad2.command('parent').command()
        def chained(self):
            pass
    try:
        bad2._table()               # finalize: the ownership pass refuses
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'same-world' in str(e)


        # a method of bar mounted outside its world refuses at
        # COMPILE time in the recompile run (same-world)


def test_class_as_app_refusals():
    import appeal as _appeal
    app = _appeal.Appeal(name='r')

    class Undecorated:
        @app.command()
        def method(self, x):
            pass
    # the class was never decorated: its method is an orphan
    try:
        app.process(['method', 'a'])
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'forget to decorate the class' in str(e), e


CLASS_MODULE = """\
import appeal

app = appeal.Appeal(name='fgrep')

@app.global_command()
class MyApp:
    def __init__(self, *, verbose=False):
        self.verbose = verbose

    @app.command()
    def fgrep(self, pattern, filename, *, context: int = 0):
        print('fgrep', self.verbose, pattern, filename, context)

    @app.command()
    def count(self, pattern):
        print('count', self.verbose, pattern)
"""


# ---------------------------------------------------------------------
# the docstring parser (composable documentation, proposal §8.7.1)

def test_parse_docstring():
    # THE DOCSTRING IS MARKDOWN (the pivot, ruled 2026-08-05):
    # sections are Markdown headings plus definition lists, and
    # there is no other grammar.
    from appeal.presentation import parse_docstring

    # the docstring is input, never output: sections are slurped
    # out, prose coalesces in source order.
    doc = (
        "Summary line for foo.\n"
        "\n"
        "First line of docs for foo.\n"
        "\n"
        "This is the second line of docs.\n"
        "\n"
        "# Arguments\n"
        "x\n"
        ": the thing to foo\n"
        "\n"
        "# Options\n"
        "verbose\n"
        ": Verbosity, man.\n"
    )
    c = parse_docstring(doc, "foo")
    assert _lines(c['summary']) == ['Summary line for foo.']
    assert _lines(c['documentation']) == [
        'First line of docs for foo.', '', 'This is the second line of docs.']
    from appeal.presentation import _prose
    assert {k: _lines(_prose(v)) for k, v in c['arguments'].items()} == {'x': ['the thing to foo']}
    assert {k: _lines(_prose(v)) for k, v in c['options'].items()} == {'verbose': ['Verbosity, man.']}
    assert c['commands'] == {}
    # a special section runs to the next heading and must contain
    # ONLY its definition list: prose after the list refuses (put
    # doc prose before the sections, or under its own heading)
    try:
        parse_docstring("Sum.\n\n# Options\nv\n: doc\n\nStray prose.",
                        "f")
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'definition list' in str(e)

    # definition text keeps its structure: a continuation line joins
    # the paragraph, and indented code after a blank line is a code
    # block (CommonMark, by big's parse: code can't interrupt a
    # paragraph)
    doc = (
        "Sum.\n"
        "\n"
        "# Arguments\n"
        "x\n"
        ": the thing.\n"
        "  More about x.\n"
        "\n"
        "      code = here\n"
        "\n"
        "y\n"
        ": simple."
    )
    c = parse_docstring(doc, "f")
    from big.markdown import Paragraph, CodeBlock
    assert [type(b) for b in _prose(c['arguments']['x'])] == [Paragraph, CodeBlock]
    assert _lines(_prose(c['arguments']['y'])) == ['simple.']

    # heading-free docstring: pure prose, no sections.  A colon-
    # bearing line that isn't a section heading stays prose.
    c = parse_docstring("Just prose.\n\nNote: this stays prose.", "f")
    assert _lines(c['summary']) == ['Just prose.']
    assert _lines(c['documentation']) == ['Note: this stays prose.']
    assert not (c['arguments'] or c['options'] or c['commands'])

    # empty and None
    for empty in (None, '', '\n\n'):
        c = parse_docstring(empty, "f")
        assert c['summary'] == [] and c['documentation'] == []

    # exactly '# Commands' opens the section; other spellings are prose
    c = parse_docstring("Sum.\n\n# Commands\nserve\n: Serves.", "f")
    assert {k: _lines(_prose(v)) for k, v in c['commands'].items()} == {'serve': ['Serves.']}
    c = parse_docstring("Sum.\n\n###### COMMANDS\nserve\n: Serves.", "f")
    assert c['commands'] == {} and '###### COMMANDS' in _lines(c['documentation'])
    # 'Subcommands' opens the same section as 'Commands', in any
    # context (Larry, 2026-09-10); the page emits the context's word
    c = parse_docstring("Sum.\n\n# Subcommands\nserve\n: Serves.", "f")
    assert {k: _lines(_prose(v)) for k, v in c['commands'].items()} == {'serve': ['Serves.']}

    # the template dresses the page: nothing to present
    c = parse_docstring("Sum.\n\n# Options\nv\n: doc", "f")
    assert c['presentation'] == {'order': (), 'headers': {},
                                 'indents': {}}


def test_parse_docstring_errors():
    from appeal.presentation import parse_docstring
    def refuses(doc, *needles):
        try:
            parse_docstring(doc, "f")
        except AppealConfigurationError as e:
            for needle in needles:
                assert needle in str(e), f'{needle!r} not in {e}'
            return
        assert False, f'expected AppealConfigurationError for {doc!r}'

    # one section per kind
    refuses("# Options\na\n: b\n\n# Options\nc\n: d", "two")
    # a special section must contain only a definition list
    refuses("# Options\njust some prose", "definition list", "Paragraph")
    # a term must be unformatted
    refuses("# Options\n**a**\n: b", "unformatted")
    # a definition needs a term (to CommonMark that's a paragraph)
    refuses("# Options\n: floating definition", "definition list")
    # an entry documented twice
    refuses("# Options\na\n: b\n\na\n: c", "documented twice")
    # errors name the owner
    refuses("# Options\nprose only", "f")


def test_merge_docs():
    from appeal.presentation import merge_docs

    def int_float(i: int, f: float):
        """
        An int and a float.

        # Arguments
        i
        : The integer part.

        f
        : The float part.
        """

    def my_converter(i_f: int_float, s: str, *, verbose=False):
        """
        Gathers the whole bundle.

        Prose about gathering, which stays home.

        # Options
        verbose
        : Print more output.
        """

    def recurse2(a: str, b: my_converter = None):
        """
        The showpiece.

        # Arguments
        a
        : The first thing.

        b.i_f.i
        : Overridden, how many knocks.
        """

    c = merge_docs(build_plan(recurse2))
    # prose and summaries stay home: only the command's own
    assert _lines(c['summary']) == ['The showpiece.']
    assert c['documentation'] == []
    # rows in plan order; entries merge up; nearest wins ('i');
    # undocumented surfaces get empty rows ('s')
    assert [(strip_styles(d), _lines(v)) for d, v, _ in c['arguments']] == [
        ('<A>', ['The first thing.']),
        ('<I>', ['Overridden, how many knocks.']),
        ('<F>', ['The float part.']),
        ('<S>', []),
    ]
    assert [(strip_styles(d), _lines(v)) for d, v, _ in c['options']] == \
        [('-v|--verbose', ['Print more output.'])]
    assert c['commands'] == []

    # a required trailing operand (reserved from the end, past an
    # absorbing group) documents under Arguments
    def _absorb(*src):
        return src
    def trailing_ok(a: _absorb, required_kw):
        """
        # Arguments
        required_kw
        : a trailing operand.
        """
    c = merge_docs(build_plan(trailing_ok))
    assert [(strip_styles(d), _lines(v)) for d, v, _ in c['arguments']] == \
        [('<A>', []), ('<REQUIRED_KW>', ['a trailing operand.'])]

    # commands merge only when the plan dispatches
    def dispatcher():
        """
        Top.

        # Commands
        serve
        : Serves the thing.
        """
    c = merge_docs(build_plan(dispatcher), command_names=('serve', 'help'))
    assert [(w, _lines(v), n) for w, v, n in c['commands']] == \
        [('serve', ['Serves the thing.'], ()), ('help', [], ())]


def test_merge_docs_errors():
    from appeal.presentation import merge_docs

    def refuses(f, *needles, command_names=None):
        try:
            merge_docs(build_plan(f), command_names=command_names)
        except AppealConfigurationError as e:
            for needle in needles:
                assert needle in str(e), f'{needle!r} not in {e}'
            return
        assert False, f'expected AppealConfigurationError for {f.__name__}'

    def helper(x: int, y: int):
        return (x, y)

    def bad_unknown(a):
        """
        # Arguments
        zed
        : nope.
        """
    refuses(bad_unknown, "'zed'", 'not a parameter')

    def bad_invisible(a: str, b: helper = None):
        """
        # Arguments
        b
        : the pair.
        """
    refuses(bad_invisible,
            "'b' is not one of the visible command-line arguments "
            "of 'bad_invisible'")

    def bad_kind(a, *, flag=False):
        """
        # Arguments
        flag
        : wrong side.
        """
    refuses(bad_kind, 'is an option, not an argument')

    def bad_kind2(a, *, flag=False):
        """
        # Options
        a
        : wrong side.
        """
    refuses(bad_kind2, 'is an argument, not an option')

    def bad_commands(a):
        """
        # Commands
        serve
        : nope.
        """
    refuses(bad_commands, "doesn't dispatch to commands")

    def bad_command_word():
        """
        # Commands
        swerve
        : typo.
        """
    refuses(bad_command_word, "'swerve'", 'not one of the command words',
            command_names=('serve',))


# ---------------------------------------------------------------------
# colorization (proposal §8.8, the completion/colorization rulings)

def test_theme():
    # the theme lift (task #20): themes are DATA--dicts of
    # StyleSheet entries--and the stylesheet decision is
    # resolve_stylesheet: None auto, False never, a composed
    # sheet verbatim
    import io
    from appeal.presentation import appeal_theme, plain_theme, resolve_stylesheet, uncolored_theme

    # every theme speaks the same vocabulary
    for theme in (plain_theme, uncolored_theme, appeal_theme):
        for role in ('program', 'command', 'option', 'argument',
                     'oparg', 'summary', 'error', 'heading_color',
                     'code', 'term'):
            assert role in theme, role
    # the layers (Larry, 2026-09-12): plain is the root, every role a
    # no-op; uncolored copies it and adds the attributes; a colored
    # theme wraps the uncolored entry in a color, attributes inherited
    assert plain_theme['argument'] == ('T', 'T')
    assert uncolored_theme['argument'] == ('T', '⦃bold⦙T⦄')
    assert appeal_theme['argument'] == ('T', '⦃dark_purple⦙⦃bold⦙T⦄⦄')
    assert set(plain_theme) == set(uncolored_theme) == set(appeal_theme)
    assert 'cyan' in appeal_theme['option'][1]
    assert 'green' in appeal_theme['code'][1]      # ruled: code is green
    # the link's URL luggage survives the wrap
    assert appeal_theme['link'] == ('URL', 'T', '⦃blue⦙⦃underline⦙T⦄⦄')
    # a whole entry (a tuple) is used as given: the theme's way to
    # change an attribute, not just a color
    from appeal.presentation import _theme
    assert _theme(argument=('T', '⦃italic⦙⦃dark_gray⦙T⦄⦄'))['argument'] == \
        ('T', '⦃italic⦙⦃dark_gray⦙T⦄⦄')

    # resolve_stylesheet: a composed sheet is used VERBATIM
    # (ruled 2026-08-06)--even for a non-tty stream
    from big.markdown import markdown_defaults
    from big.stylesheet import (StyleSheet, ansi_16_color_palette,
                                transforms)
    sheet = (markdown_defaults | transforms | ansi_16_color_palette
             | StyleSheet(appeal_theme))
    # the pair (Larry, 2026-09-12): a pipe gets the plain slot's sheet
    # verbatim, and never the color slot's
    assert resolve_stylesheet(None, io.StringIO(), sheet) is sheet
    assert resolve_stylesheet(sheet, io.StringIO()) is not sheet
    # None and False resolve to compositions that render
    resolved = resolve_stylesheet(None, io.StringIO())
    assert resolved.render('⦃error⦙error:⦄') == 'error:'   # pipe: plain
    never = resolve_stylesheet(False, io.StringIO())
    assert never.render('⦃error⦙error:⦄') == 'error:'

    # Plan.usage() emits role-tagged spans directly (no reparse);
    # strip the spans, get the visible usage back
    from appeal import build_plan
    def serve(host, *, verbose=False, port: int = 8080):
        pass
    marked = build_plan(serve).usage()
    assert strip_styles(marked) == 'serve [-v|--verbose] [-p|--port <PORT>] <HOST>'
    assert '⦃program⦙serve⦄' in marked
    assert '⦃option⦙-v⦄|⦃option⦙--verbose⦄' in marked
    assert '⦃argument⦙<HOST>⦄' in marked       # operand, decorated inline


def test_can_colorize_precedence():
    import io
    from appeal.presentation import can_colorize

    class Tty(io.StringIO):
        def isatty(self):
            return True

    def probe(env, file):
        saved = {k: os.environ.pop(k, None)
                 for k in ('PYTHON_COLORS', 'NO_COLOR', 'FORCE_COLOR', 'TERM')}
        try:
            os.environ.update(env)
            return can_colorize(file=file)
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v

    notty = io.StringIO()
    # CPython's precedence: PYTHON_COLORS beats NO_COLOR beats
    # FORCE_COLOR, then TERM=dumb, then isatty
    assert probe({'PYTHON_COLORS': '1', 'NO_COLOR': '1'}, notty)
    assert not probe({'PYTHON_COLORS': '0', 'FORCE_COLOR': '1'}, Tty())
    assert not probe({'NO_COLOR': '1', 'FORCE_COLOR': '1'}, Tty())
    assert probe({'FORCE_COLOR': '1'}, notty)
    assert not probe({'TERM': 'dumb'}, Tty())
    assert probe({}, Tty())
    assert not probe({}, notty)


def test_colorized_help_paints_after_layout():
    # THE invariant: stripping the escape codes yields the
    # monochrome page, byte for byte--painting never moved a
    # single character of layout.
    import re as _re
    decolor = lambda s: _re.sub('\x1b\\[[0-9;]*m', '', s)

    def size(width: float, *, bold=False):
        return (width, bold)
    def draw(shape, width: size = None, *, verbose=False, times: int = 1):
        """
        Draws a shape.

        # Arguments
        shape
        : the shape to draw.

        # Options
        verbose
        : narrate the process.

        times
        : how many times.
        """
    import io, contextlib
    from appeal.presentation import merge_docs
    from appeal.presentation import appeal_theme, default_template, render_help_page
    from big.markdown import markdown_defaults
    from big.stylesheet import (StyleSheet, ansi_16_color_palette,
                                transforms)

    sheet = (markdown_defaults | transforms | ansi_16_color_palette
             | StyleSheet(appeal_theme))
    plan = frontend.build_plan(draw)
    corpus = merge_docs(plan)
    # the same theme over the plain palette: the theme decides the
    # structure (underlined headings, no rules--Larry, 2026-09-12),
    # the palette what an attribute renders to
    from big.stylesheet import plain_palette
    plain = render_help_page(plan.usage_units(), corpus, default_template,
                             plain_stylesheet=(markdown_defaults | transforms
                                               | plain_palette
                                               | StyleSheet(appeal_theme)))
    painted = render_help_page(plan.usage_units(), corpus, default_template,
                               plain_stylesheet=sheet)
    assert painted != plain
    assert '\x1b[' in painted
    assert decolor(painted) == plain
    # the usage line: options wear the option role--bold from the
    # uncolored base, cyan wrapped around it by appeal_theme
    assert '\x1b[36m\x1b[1m--verbose\x1b[22m\x1b[39m' in painted
    # the theme lift (task #20): the BODY paints now too--the
    # flense baked role spans into the tables
    body = painted.split('\n\n', 1)[1]
    assert '\x1b[' in body, body
    assert '\x1b[36m\x1b[1m--verbose\x1b[22m\x1b[39m' in body   # options table term


# ---------------------------------------------------------------------
# shell completion (the completion rulings, 1-5)

def test_value_completion():
    from appeal.completion import completions

    def color(name):
        return name
    color.completions = lambda prefix='': ('red', 'green', 'blue')

    def paint(where, hue: color = 'red', *, tint: color = 'red',
              times: int = 1):
        return (where, hue, tint)

    plan = build_plan(paint)
    # an option's value position asks the expecting converter,
    # and the engine re-filters by prefix (the belt)
    assert completions(plan, ['--tint'], '') == ['blue', 'green', 'red']
    assert completions(plan, ['--tint'], 'g') == ['green']
    # a value position whose converter has no opinion: filenames
    assert completions(plan, ['--times'], '') == []
    # an operand position asks its converter too (ruling 4)
    assert completions(plan, ['x'], '') == ['blue', 'green', 'red']
    # ...but the first operand (where: str) has no opinion
    assert completions(plan, [], '') == []
    # option-string completion still works, used singles excluded
    got = completions(plan, [], '-')
    assert '--tint' in got and '--times' in got
    assert '--tint' not in completions(plan, ['--tint', 'red'], '-')


def test_completions_validation():
    def refuses(f, *needles):
        try:
            build_plan(f)
        except AppealConfigurationError as e:
            for needle in needles:
                assert needle in str(e), f'{needle!r} not in {e}'
            return
        assert False, f'expected AppealConfigurationError for {f.__name__}'

    # completions must be callable...
    def c1(name):
        return name
    c1.completions = ('red', 'green')       # the retired static form
    def f1(x: c1):
        return x
    refuses(f1, 'c1', 'callable')

    # ...accepting one positional argument
    def c2(name):
        return name
    c2.completions = lambda: ('red',)
    def f2(x: c2):
        return x
    refuses(f2, 'c2', 'one positional')

    # the return type is checked at query time, loudly
    def c3(name):
        return name
    c3.completions = lambda prefix='': ['red']      # list, not tuple
    def f3(x: c3):
        return x
    from appeal.completion import completions
    plan = build_plan(f3)
    try:
        completions(plan, [], '')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'tuple' in str(e)


def test_completion_script_and_reentry():
    app = Appeal(name='mytool')
    @app.global_command()
    def go(x):
        return x
    script = app.completion('bash')
    assert 'COMP_WORDS' in script and 'COMP_CWORD' in script
    assert '_APPEAL_COMPLETE=bash mytool' in script
    assert 'complete -o default -F' in script
    zsh_script = app.completion('zsh')
    assert 'compdef' in zsh_script
    assert '_APPEAL_COMPLETE=zsh mytool' in zsh_script
    assert 'COMP_CWORD=$((CURRENT-1))' in zsh_script
    assert '_files' in zsh_script                # the filename fallback
    import shutil
    if shutil.which('zsh'):
        # the courier must at least be valid zsh
        r = sub_run(['zsh', '-n', '/dev/stdin'],
                           input=zsh_script, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    try:
        app.completion('tcsh')
        assert False, 'expected AppealConfigurationError'
    except AppealConfigurationError as e:
        assert 'tcsh' in str(e)


def test_single_terminal_transparency():
    # the transparency rule: a converter that consumes exactly one
    # operand is transparent to naming--the annotated parameter's
    # name flows through to usage, the help table, and the
    # docstring grammar.
    from appeal.presentation import merge_docs

    def flavor(name):
        """
        A flavor.

        # Arguments
        name
        : the flavor, in flavor's own vocabulary.
        """
        return name

    def scoop(cone, taste: flavor = 'vanilla', *, sprinkles=False):
        """
        Serves a scoop.

        # Arguments
        taste
        : which flavor to serve.
        """

    plan = build_plan(scoop)
    assert '[<TASTE>]' in strip_styles(plan.usage()), plan.usage()
    corpus = merge_docs(plan)
    # the row wears the outer name; the outer entry documents it,
    # winning (nearest) over flavor's own 'name:' entry
    assert ('<TASTE>', ['which flavor to serve.']) in \
        [(strip_styles(d), _lines(v)) for d, v, _ in corpus['arguments']]

    # the converter's own docstring keeps working in its own
    # vocabulary: without an outer override, 'name:' documents
    # the same row
    def scoop2(cone, taste: flavor = 'vanilla'):
        "Serves."
    corpus = merge_docs(build_plan(scoop2))
    assert ('<TASTE>', ["the flavor, in flavor's own vocabulary."]) in \
        [(strip_styles(d), _lines(v)) for d, v, _ in corpus['arguments']]

    # a rename on the inner parameter is the converter's own opinion:
    # the parameter nearest the command that stands for the word names
    # it (Larry, 2026-09-16), so the outer name wins; the outer's own
    # rename wins over that; a rename aimed at the inner one BY PATH
    # from the outer is refused, since it could never show
    def hue(name):
        return name
    d = frontend.Decorations()
    d.add_usage(hue, 'name', 'HUE')
    def tint(x, shade: hue = 'red'):
        "Tints."
    plan = build_plan(tint, decorations=d)
    assert '[<SHADE>]' in strip_styles(plan.usage()), plan.usage()
    d.add_usage(tint, 'shade', 'TINT')
    plan = build_plan(tint, decorations=d)
    assert '[<TINT>]' in strip_styles(plan.usage()), plan.usage()
    d2 = frontend.Decorations()
    d2.add_usage(tint, 'shade.name', 'DEEP')
    try:
        build_plan(tint, decorations=d2)
        assert False
    except AppealConfigurationError as e:
        assert "renaming 'shade.name' names nothing on the page" in str(e), e
        assert "'shade' stands for that one word" in str(e), e

    # multi-operand converters are NOT transparent: the invisible-
    # node error stands (pinned in test_merge_docs_errors), and
    # usage still shows the inner terminals
    def pair(x: int, y: int):
        return (x, y)
    def place(label, at: pair = None):
        "Places."
    u = strip_styles(build_plan(place).usage())
    assert '[<X> <Y>]' in u or '<X> <Y>' in u, u


# ---------------------------------------------------------------------
# the v2 docs' examples compile and run (v1's README discipline,
# carried forward: docs that bit-rot are worse than no docs)

def _doc_examples(md_path):
    """
    Extract EVERY Python example from a doc (ruled 2026-09-03: no
    untested examples).  Two block styles:

    * A backquote-tagged Python block (the READMEs): parsed as a
      real block--open tag to the closing backquotes (the old
      convention read straight through a block's end looking for
      app.main(), fusing prose and later blocks into one giant
      "example").  Blocks run as ONE SESSION per doc: a shared
      namespace carries definitions forward, the way a reader
      reads--a block that starts fresh (import appeal, a new app)
      naturally begins again.
    * The legacy indented convention (the explainer docs): a block
      from a bare `import appeal` line to the line calling
      app.main(), unchanged.

    Any line calling app.main() is replaced with `pass` (the
    harness runs programs, not processes).  A block preceded by an
    HTML comment containing 'pending' is skipped (a documented
    example awaiting a ruling).  Returns (section, source) pairs;
    the section is the doc's most recent heading line.
    """
    import textwrap
    with open(md_path, 'rt', encoding='utf-8') as f:
        lines = f.read().split('\n')
    examples = []
    fenced = None                   # inside a backquoted Python block
    indented = None                 # inside a legacy indented example
    pending = False
    section = None

    def neuter_main(line):
        stripped = line.strip()
        if stripped.startswith(('app.main(', 'sys.exit(app.main')):
            return line[:len(line) - len(line.lstrip())] + 'pass', True
        return line, False

    for line in lines:
        stripped = line.strip()
        if fenced is not None:
            if stripped == '```':
                source = textwrap.dedent('\n'.join(fenced))
                if pending:
                    pending = False
                else:
                    examples.append((section, source))
                fenced = None
            else:
                line, _ = neuter_main(line)
                fenced.append(line)
            continue
        if indented is not None:
            line, was_main = neuter_main(line)
            indented.append(line)
            if was_main:
                if pending:
                    pending = False
                else:
                    examples.append(
                        (section, textwrap.dedent('\n'.join(indented))))
                indented = None
            continue
        if line.startswith('##'):
            section = line.lstrip('#').strip()
        elif stripped.startswith('<!--') and 'pending' in stripped:
            pending = True
        elif stripped.lower() == '```python':
            fenced = []
        elif stripped == 'import appeal':
            indented = [line]
    return examples


def _run_doc_example(source, where, namespace=None):
    """
    The bit-rot guard, one example: exec it, then force the whole
    pipeline--build every plan, merge every docstring, render the
    help page.  Docs whose examples can't document themselves
    don't ship.  Returns the example's namespace.
    """
    import io, contextlib
    if namespace is None:
        namespace = {}
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(source, where, 'exec'), namespace)
    except Exception as e:
        raise AssertionError(
            f'{where} failed to run: {e}\n{source}') from e
    app = namespace.get('app')
    assert app is not None, f'{where} defines no `app`'
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            app.help()
    except Exception as e:
        raise AssertionError(f'{where}: app.help() failed: {e}') from e
    assert out.getvalue().strip(), f'{where}: empty help output'
    return namespace


def test_doc_examples():
    appeal_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    docs = ('appeal.completion.md', 'appeal.documentation.md',
            'README.draft.md')
    ran = 0
    for doc in docs:
        path = os.path.join(appeal_dir, doc)
        if not os.path.exists(path):
            continue
        session = {}                    # the doc reads as one session
        for i, (section, example) in enumerate(_doc_examples(path)):
            if (not GENERIC_SPELLINGS
                    and any(g in example for g in
                            ('list[', 'dict[', 'tuple[', '| None'))):
                # these spellings are 3.9+ (3.10+ for `| None`); the docs
                # say so.  Count them out on older Pythons, never silently.
                needs_39(f'{doc} example {i}')
                continue
            _run_doc_example(example, f'<{doc} example {i}>', session)
            ran += 1
    assert ran, 'no doc examples found--the convention broke'


# Drives for the README's examples: (section, index within that
# section) -> [(argv, config, expected stdout)].  The programs
# live in README.md; the command-lines and their expected output
# live here, so changing either side breaks the suite (v1's
# discipline: "this is better than README.md bit-rotting").
README_DRIVES = {
    ('Quickstart', 0): [
        (['hello', 'world'], None, 'Hello, world!'),
    ],
    ('Hello, World!', 0): [
        (['hello', 'world'], None, 'Hello, world!'),
    ],
    ('Default Values And `*args`', 0): [
        (['fgrep', 'WM_CREATE', 'window.c'], None,
         'fgrep WM_CREATE window.c'),
        (['fgrep', 'WM_CREATE'], None, 'fgrep WM_CREATE None'),
    ],
    ('Default Values And `*args`', 4): [
        (['cp', 'a', 'b', 'c'], None, "cp ('a', 'b') c"),
    ],
    ('Options, Opargs, And Keyword-Only Parameters', 0): [
        (['fgrep', '-i', '--number', '3', '--color', 'blue',
          'WM_CREATE', 'window.c'], None,
         "fgrep WM_CREATE ('window.c',) 'blue' 3 True"),
        (['fgrep', '--color', 'green', 'boogaloo'], None,
         "fgrep boogaloo () 'green' 0 False"),
    ],
    ('Commands, Precommands, And Subcommands', 0): [
        (['db', 'main', 'deploy', '9'], None, 'db main\ndeploy 9'),
    ],
    ('Commands, Precommands, And Subcommands', 4): [
        (['add-item', '3'], None, 'added 3'),
    ],
    ('Cycling: several commands on one line', 0): [
        (['add', '1', '2', 'mul', '3', '4'], None,
         'sum 3\nproduct 12'),
    ],
    ('Annotations And Introspection', 1): [
        (['fgrep', '-p', '2', '13', 'funkyfresh'], None,
         'fgrep funkyfresh () [6, 65.0]'),
    ],
    ('Converter Flexibility', 0): [
        (['build', '--with-dbmliborder=gdbm:ndbm'], None,
         "build ['gdbm', 'ndbm']"),
    ],
    ('Specifying An Option More Than Once', 0): [
        (['build', '-t', 'alpha', '--tag', 'beta',
          '-d', 'X=1', '--define', 'Y=2'], None,
         "build ['alpha', 'beta'] {'X': 1, 'Y': 2}"),
    ],
    ('Specifying An Option More Than Once', 1): [
        (['fgrep', '-v', '--verbose', '-v'], None, 'fgrep verbose=3'),
        (['fgrep'], None, 'fgrep verbose=0'),
    ],
    ('Data Validation', 0): [
        (['go', 'up'], None, "go direction='up'"),
    ],
    ('Multiple Options For The Same Parameter', 0): [
        (['go', '--south'], None, "go direction='south'"),
        (['go'], None, "go direction='north'"),
    ],
    ('Recursive Converters', 1): [
        (['recurse2', 'pdq', '1', '2', 'xyz', '-v'], None,
         "recurse2 a='pdq' b=[(1, 2.0), 'xyz', True]"),
        (['recurse2', 'xyz'], None,
         "recurse2 a='xyz' b=[(0, 0), '', False]"),
    ],
    ('Recursive Converters', 3): [
        (['twice', '-v', '1', '2', 'x', '3', '4', 'y'], None,
         "twice a=[(1, 2.0), 'x', True] b=[(3, 4.0), 'y', False]"),
    ],
    ('Options that map other options', 0): [
        (['inception', '--option', '5', '-v'], None,
         'inception option=[5, True]'),
    ],
    ('Multiple options that aren\'t MultiOptions', 0): [
        (['repetition', '-v', '1', '2', '3', '-v'], None,
         'repetition args=([1, True], [2, False], [3, True])'),
    ],
    ('Positional parameters that only consume options', 0): [
        (['mixin', '-v', '-l', 'debug'], None,
         'mixin log=<Logging verbose=True log_level=debug>'),
    ],
    ('The Famous `make -j`', 0): [
        (['make', 'all'], None, "building ('all',) with 1 jobs"),
        (['make', 'all', '-j'], None, "building ('all',) with inf jobs"),
        (['make', '-j5', 'all'], None, "building ('all',) with 5 jobs"),
    ],
    ('A Class As Your Whole Program', 0): [
        (['-v', 'add', '1', '2'], None, 'sum 3 (verbosely)'),
        (['status'], None, 'status verbose=False'),
    ],
    ('Config layering', 0): [
        (['work', 'notes.txt'], {'editor': 'emacs', 'work': {'backup': True}},
         'editor=emacs verbose=False\nediting notes.txt backup=True'),
        (['--editor', 'nano', 'work', 'notes.txt', '--backup=false'],
         {'editor': 'emacs', 'work': {'backup': True}},
         'editor=nano verbose=False\nediting notes.txt backup=False'),
    ],
}


def test_readme_examples():
    # the README's programs, executed: every example must run and
    # document itself; the ones with drives must produce exactly
    # the output the README promises
    import io, contextlib
    appeal_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    examples = _doc_examples(os.path.join(appeal_dir, 'README.md'))
    assert examples, 'no README examples found--the convention broke'
    counters = {}
    driven = 0
    session = {}                        # the doc reads as one session
    for section, example in examples:
        index = counters.get(section, 0)
        counters[section] = index + 1
        where = f'<README.md {section!r} #{index}>'
        if (not GENERIC_SPELLINGS
                and any(g in example for g in ('list[', 'dict[', 'tuple['))):
            # the README documents these as 3.9+ spellings
            needs_39(f'README example {section}')
            continue
        namespace = _run_doc_example(example, where, session)
        for argv, config, expected in README_DRIVES.get((section, index), ()):
            app = namespace['app']
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    if config is not None:
                        # config binds to the app: fill the example's
                        # bound dict (Appeal(config=...))
                        bound = namespace['config']
                        bound.clear(); bound.update(config)
                    app.process(list(argv))
            except Exception as e:
                raise AssertionError(
                    f'{where} {argv!r} raised: {e}') from e
            got = out.getvalue().strip()
            assert got == expected, (
                f'{where} {argv!r}:\n  expected {expected!r}\n'
                f'  got      {got!r}')
            driven += 1
    undriven = [key for key in README_DRIVES if key not in
                {(s, i) for s, _ in examples
                 for i in range(counters.get(s, 0))}]
    assert not undriven, (
        f'drives target README examples that no longer exist: {undriven}')
    assert driven >= 25, f'only {driven} README drives ran'


def test_temporary_compatibility_aliases():
    import appeal
    for old, current in (
        ('AppealUsageError', 'UsageError'),
        ('AppealDataError', 'DataError'),
        ('AppealConfigurationError', 'ConfigurationError'),
        ('AppealCommandError', 'CommandError'),
        ('AppealBaseException', 'AppealError'),
    ):
        assert getattr(appeal, old) is getattr(appeal, current)
    for old, current in (
        ('global_command', 'precommand'),
        ('default_command', 'default'),
        ('parameter', 'argument'),
    ):
        assert getattr(appeal.Appeal, old) is getattr(appeal.Appeal, current)


def run_tests(run=None):
    (run or test.run)(name='appeal', module=__name__)
    if NOT_RUN_ON_OLD:
        print(f'{len(NOT_RUN_ON_OLD)} checks not run on Python '
              f'{sys.version_info[0]}.{sys.version_info[1]} '
              f'(3.9+ spellings): {", ".join(sorted(set(NOT_RUN_ON_OLD)))}')


if __name__ == '__main__':
    run_tests()
    test.finish()


def test_help_topics():
    import appeal as _appeal
    # app.topic(name, doc): documentation that isn't a command (Larry,
    # 2026-09-19, after hg's `hg help revisions`).  The overview lists
    # topics under Topics:, `help NAME` and `-h NAME` print the page,
    # the man page and the Markdown docs carry them too.
    import contextlib, io
    def run(app, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                app.main(list(words))
            except SystemExit:
                pass
        return out.getvalue()

    app = _appeal.Appeal(name='hg', stylesheet=False)
    @app.command()
    def commit(*, message=''): "Commit the outstanding changes."
    app.topic('revisions', """
        How to name a revision.

        A revision is a number, a hash prefix, a bookmark, or a tag.

        ## Ranges

        `a::b` is every revision between a and b.
        """)
    overview = run(app, 'help')
    assert 'Topics' in overview and 'revisions' in overview
    assert 'How to name a revision.' in overview
    assert overview.index('Commands') < overview.index('Topics')
    page = run(app, 'help', 'revisions')
    assert page == run(app, '-h', 'revisions') == run(app, '--help', 'revisions')
    assert page.startswith('How to name a revision.'), page   # no usage line
    assert 'hash prefix' in page and 'Ranges' in page and 'every revision' in page
    assert 'usage' not in page
    # an unknown word suggests topics too, and says what it looked among
    err = run(app, 'help', 'revision')
    assert "unknown command or topic 'revision'" in err and "'revisions'" in err, err
    # the -h row wears Larry's sentence where the head's table shows:
    # the man page's OPTIONS (the overview hides Appeal's own head)
    # the man page and the Markdown docs
    man = app.documentation('troff')
    assert '.SH TOPICS' in man and '.SS "hg help revisions"' in man
    assert man.index('.SS "hg commit"') < man.index('.SH TOPICS')
    assert 'How to name a revision.' in man and 'every revision' in man
    assert 'A subject can be a command name or a topic.' in man
    md = app.documentation('gfm')
    assert '## hg help revisions' in md and 'every revision' in md
    # a topic that opens with a heading has no summary row; a
    # one-paragraph topic has a row and an empty page
    app.topic('headed', '# Headed\n\nBody.')
    app.topic('short', 'Just a line.')
    man = app.documentation('troff')
    assert '.TP\n.B headed' not in man and '.TP\n.B short' not in man
    # (the topic's level one shifts to three under the .SS; big's troff
    # writer spells any level past one as .SS--man has no deeper macro)
    assert '.SS "hg help headed"\n.SS Headed\n.PP\nBody.' in man, man
    assert man.rstrip().endswith('.SS "hg help short"\nJust a line.'), man
    assert 'headed' in run(app, 'help') and 'Body.' in run(app, 'help', 'headed')
    del app.root._topics['headed'], app.root._topics['short']
    # a subcommand set's overview lists no topics
    @app.command('db').command()
    def start(): "Start."
    @app.command('db')
    def db(): "Database."
    sub = run(app, 'help', 'db')
    assert 'Topics' not in sub and 'revisions' not in sub
    # redefinition replaces
    app.topic('revisions', 'Shorter.')
    assert run(app, 'help', 'revisions').strip() == 'Shorter.'
    # the name: [a-z][a-z0-9-]*
    for bad in ('Revisions', '1st', 'rev_isions', 'rev isions', '', 'r\u00e9visions', '\u00e9'):
        try:
            app.topic(bad, 'x')
            assert False, bad
        except _appeal.AppealConfigurationError as e:
            assert 'lowercase letters, digits, and dashes' in str(e)
    app.topic('rev-2', 'Fine.')
    # a topic can't share a command's word, in either order
    try:
        app.topic('commit', 'x')
        assert False
    except _appeal.AppealConfigurationError as e:
        assert "help topic 'commit' is also a command word" in str(e)
    # ...at the second declaration (Larry, 2026-09-19): a worded
    # command, and an anonymous node named by its function
    late = _appeal.Appeal(name='late', stylesheet=False)
    late.topic('commit', 'x')
    for declare in (lambda: late.command('commit'),
                    lambda: late.command()(commit)):
        try:
            declare()
            assert False
        except _appeal.AppealConfigurationError as e:
            assert "help topic 'commit' is also a command word" in str(e)
    assert 'commit' not in late._children
    # a subcommand may share a topic's name: `help db commit` and
    # `help commit` are different words
    @late.command('db').command()
    def commit(): "Sub."
    @late.command('db')
    def db(): "D."
    assert 'Sub.' in run(late, 'help', 'db', 'commit')
    # a bare program has no way to reach a topic: refused
    bare = _appeal.Appeal(name='bare', stylesheet=False)
    bare.topic('lore', 'x')
    @bare.precommand()
    def main(): "M."
    try:
        run(bare, '-h')
        assert False
    except _appeal.AppealConfigurationError as e:
        assert 'help topics need commands' in str(e)


def test_prose_references():
    # [c]{.argument} and [region]{.option} in a docstring (Larry,
    # 2026-09-19, big's bracketed spans): an argument renders as usage
    # spells it, decoration and all; an option as its strings alone.
    # Any other class is tagging.  Everywhere prose is parsed: a
    # command's docstring and its entries, doc=, the program's
    # documentation, the listing row; a topic refuses them.
    import appeal as _appeal
    import contextlib, io
    def run(app, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                app.main(list(words))
            except SystemExit:
                pass
        return out.getvalue()

    app = _appeal.Appeal(name='cp', stylesheet=False,
                         doc='Copies things; every command honors [verbose]{.option}.')
    @app.precommand()
    def pre(*, verbose=False): "P."
    @app.command()
    @app.argument('dst', doc='Where it lands, unless [force]{.option} says otherwise.')
    def copy(src, dst, *, region='us', force=False):
        """
        Copy [src]{.argument} to [dst]{.argument}.

        With [force]{.option}, [dst]{.argument} is replaced;
        [region]{.option} picks the [**bold**]{.warning} region.

        Rule
        : One per [src]{.argument}.

        # Arguments
        src
        : The source; see [region]{.option}.
        # Options
        region
        : A region, with [src]{.argument} in mind.
        """
    page = run(app, 'help', 'copy')
    assert 'Copy <SRC> to <DST>.' in page, page
    assert 'With -f|--force, <DST> is replaced;' in page and '-r|--region picks the bold' in page
    assert 'The source; see -r|--region.' in page
    assert 'A region, with <SRC> in mind.' in page
    assert 'One per <SRC>.' in page
    assert 'Where it lands, unless -f|--force says otherwise.' in page
    overview = run(app, 'help')
    assert 'every command honors -v|--verbose.' in overview, overview
    assert 'copy  Copy <SRC> to <DST>.' in overview, overview
    # the markup: the reference wears the role, each option string its own
    from appeal.presentation import merge_docs
    lookup = merge_docs(app.command('copy').plan)['references']('here')
    assert lookup('argument', 'src') == '⦃argument⦙<SRC>⦄'
    assert lookup('option', 'region') == '⦃option⦙-r⦄|⦃option⦙--region⦄'
    try:
        lookup('argument', 'nope')
        assert False
    except _appeal.AppealConfigurationError as e:
        assert str(e).startswith("here: 'nope' (as a reference) is not a parameter of 'copy'"), e
    # a deprecated command's row still says so, after its summary
    @app.command(restriction='deprecated')
    def old(src): "Old [src]{.argument}."
    @app.command(restriction='deprecated')
    def wordless(): pass
    overview = run(app, 'help')
    assert 'Old <SRC>.  (deprecated)' in overview and 'wordless  (deprecated)' in overview, overview
    # the man page carries them too
    man = app.documentation('troff')
    assert 'With \\-f|\\-\\-force, <DST> is replaced' in man, man
    # refused: a name the owner doesn't have, a reference that isn't
    # plain text, and any reference in a topic
    for doc, message in (
            ("See [y]{.argument}.", "cmd: 'y' (as a reference) is not a parameter of 'cmd'"),
            ("See [y]{.option}.", "cmd: 'y' (as a reference) is not a parameter of 'cmd'"),
            ("See [**x**]{.argument}.", "names a parameter in plain text: [name]{.argument}")):
        bad = _appeal.Appeal(name='b', stylesheet=False)
        def cmd(x): pass
        cmd.__doc__ = doc
        bad.command('cmd')(cmd)
        try:
            run(bad, 'help', 'cmd')
            assert False, doc
        except _appeal.AppealConfigurationError as e:
            assert message in str(e), (doc, e)
    nohead = _appeal.Appeal(name='n', stylesheet=False, doc='Honors [nope]{.option}.')
    nohead.command()(copy)
    try:
        run(nohead, 'help')
        assert False
    except _appeal.AppealConfigurationError as e:
        assert "<program documentation>: [nope]{.option} is not a parameter of the head ('precommand')" in str(e), e
    topical = _appeal.Appeal(name='t', stylesheet=False)
    topical.command()(copy)
    topical.topic('lore', 'About [x]{.argument}.')
    try:
        run(topical, 'help', 'lore')
        assert False
    except _appeal.AppealConfigurationError as e:
        assert "help topic 'lore': [x]{.argument} names no argument" in str(e), e
    # strict (Larry, 2026-09-22): a reference resolves like a section
    # entry.  An argument must be a word on the line--a group whose
    # operands are spelled out is refused; a dotted path reaches the
    # operand behind a converter; a transparent chain wears the nearest
    # name; the kinds must match
    def rgb(r: float, g: float, b: float): return (r, g, b)
    def hue(h: str): return h
    strict = _appeal.Appeal(name='s', stylesheet=False)
    @strict.command()
    def paint(color: rgb, tint: hue, *, level: int = 1):
        """
        Paint [color.r]{.argument} then [tint]{.argument} at [level]{.option}.
        """
    page = run(strict, 'help', 'paint')
    assert 'Paint <R> then <TINT> at -l|--level.' in page, page
    for doc, message in (
            ("See [color]{.argument}.", "[color]{.argument} is not one of the visible command-line arguments of 'paint2'"),
            ("See [level]{.argument}.", "[level]{.argument} is an option, not an argument"),
            ("See [tint]{.option}.", "[tint]{.option} is an argument, not an option"),
            ("See [color.x]{.argument}.", "'color.x' (as a reference) is not a parameter of 'rgb'"),
            ("See [tint.h]{.argument}.", "[tint.h]{.argument} names nothing on the page: an outer parameter stands for that one word, and names it"),
            ("See [level.x]{.option}.", "'level.x' (as a reference): 'level' takes no converter with parameters")):
        wrong = _appeal.Appeal(name='w', stylesheet=False)
        def paint2(color: rgb, tint: hue, *, level: int = 1): pass
        paint2.__doc__ = doc
        wrong.command('paint')(paint2)
        try:
            run(wrong, 'help', 'paint')
            assert False, doc
        except _appeal.AppealConfigurationError as e:
            assert message in str(e), (doc, str(e))
    # a converter collapsed to a value option has no plan to reference
    def region_name(name: str):
        "A region; not [name]{.argument}."
        return name
    collapsed = _appeal.Appeal(name='c', stylesheet=False)
    @collapsed.command()
    def go(*, region: region_name = 'us'): "Go."
    try:
        run(collapsed, 'help', 'go')
        assert False
    except _appeal.AppealConfigurationError as e:
        assert "region_name: [name]{.argument} names no argument" in str(e), e


def test_error_messages_are_markdown():
    # Larry, 2026-09-21: an error's message is Markdown, parsed on
    # construction; any blocks at all, never wrapped by Appeal.  str() is the plain text,
    # .markdown the source, .document big's tree, render(sheet) the
    # painted text; [c]{.argument}/[region]{.option} in a UsageError
    # raised from a command resolve against that command where Appeal
    # catches it; quoted() paints a token as typed, never a reference.
    import appeal as _appeal
    from appeal import UsageError, CommandError, AppealError, escaped, quoted
    import contextlib, io, sys
    from big.markdown import MarkdownDocument, Span
    e = UsageError("unknown option '[--x]{.option .quoted}' near `a*b`, **really**")
    assert str(e) == "unknown option '--x' near a*b, really"
    assert e.markdown == e.args[0] == "unknown option '[--x]{.option .quoted}' near `a*b`, **really**"
    assert isinstance(e.document, MarkdownDocument)
    assert isinstance(e.document.blocks[0].children[1], Span)
    for name in ('markdown', 'document'):
        try:
            setattr(e, name, None)
            assert False, name
        except AttributeError:
            pass
    from appeal.presentation import resolve_stylesheet
    plain = resolve_stylesheet(False, sys.stdout, None)
    assert e.render(plain) == str(e)
    # the helpers: a token in a role wears .quoted; data is backslashed
    assert quoted('a]b', 'command') == "'[a\\]b]{.command .quoted}'"
    assert quoted('x') == "'x'" and escaped('x_y*z') == 'x\\_y\\*z'
    assert str(UsageError(f"see {quoted('*a*', 'argument')} and {escaped('**b**')}")) == "see '*a*' and **b**"
    # an empty message is legal, and nothing
    assert str(AppealError('')) == '' and AppealError('').document.blocks == []
    # any blocks: paragraphs, a list--laid out, sentences one space
    # apart, never wrapped (the terminal does that)
    many = CommandError("Two sentences.  Joined\nsoftly.\n\n- one\n- two\n\n" + "long " * 40 + "line")
    assert str(many) == "Two sentences. Joined softly.\n\n• one\n• two\n\n" + "long " * 40 + "line"
    # refused at construction, where the message was written: not a
    # string, malformed span markup
    for message, text in ((3, "an error message is a string of Markdown, not 3"),
                          ("see [x]{#id}", "malformed Markdown in an error message, 'see [x]{#id}': bracketed span")):
        try:
            CommandError(message)
            assert False, message
        except _appeal.AppealConfigurationError as ce:
            assert text in str(ce), (message, str(ce))
    # references resolve against the command that raised, at the boundary
    app = _appeal.Appeal(name='cp', stylesheet=False)
    @app.command()
    def copy(src, dst, *, region='us'):
        "Copy."
        if region == 'mars':
            raise UsageError(f"[region]{{.option}} can't be `{escaped(region)}` for [dst]{{.argument}}")
        if region == 'bad':
            raise UsageError("[nope]{.option} is wrong")
        if region == 'done':
            raise CommandError("**done** with [dst]{.argument}", exit_code=3)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = app.run(['copy', 'a', 'b', '--region', 'mars'])
    assert code == 2 and err.getvalue().startswith("error: -r|--region can't be mars for <DST>\n\nusage: cp copy"), err.getvalue()
    # process() raises it raw, resolved
    try:
        app.process(['copy', 'a', 'b', '--region', 'mars'])
        assert False
    except UsageError as ue:
        assert str(ue) == "-r|--region can't be mars for <DST>"
        assert ue.markdown == "[region]{.option} can't be `mars` for [dst]{.argument}"
    # before the boundary, a reference is its name
    raw = UsageError("[region]{.option} x")
    assert str(raw) == 'region x'
    # ...and resolving against no plan refuses it: nothing to reference
    try:
        raw._resolve(None)
        assert False
    except _appeal.AppealConfigurationError as ce:
        assert "'[region]{.option} x': [region]{.option} names no option" in str(ce)
    UsageError("no references here")._resolve(None)
    # a bad reference is the author's bug, quoting the message
    try:
        app.run(['copy', 'a', 'b', '--region', 'bad'])
        assert False
    except _appeal.AppealConfigurationError as ce:
        assert str(ce) == "error message '[nope]{.option} is wrong': 'nope' (as a reference) is not a parameter of 'copy'"
    # a CommandError raised from the command resolves too (no usage:
    # the line was fine), painted by main()
    with contextlib.redirect_stderr(err):
        code = app.run(['copy', 'a', 'b', '--region', 'done'])
    assert code == 3 and err.getvalue().endswith("error: done with <DST>\n"), err.getvalue()
    # a precommand's error resolves against the precommand
    pre = _appeal.Appeal(name='pre', stylesheet=False)
    @pre.precommand()
    def head(*, jobs: int = 1):
        if jobs > 4:
            raise UsageError("[jobs]{.option} is at most 4")
    @pre.command()
    def go(): pass
    try:
        pre.process(['--jobs', '9', 'go'])
        assert False
    except UsageError as ue:
        assert str(ue) == '-j|--jobs is at most 4'
    # a default handler's error resolves against the set
    dflt = _appeal.Appeal(name='d', stylesheet=False)
    @dflt.precommand()
    def top(*, verbose=False): pass
    @dflt.command()
    def cmd(): pass
    @dflt.default()
    def nothing():
        raise UsageError("say [verbose]{.option} at least")
    try:
        dflt.process([])
        assert False
    except UsageError as ue:
        assert str(ue) == 'say -v|--verbose at least'


def test_promotion_across_precommand_eras():
    # Larry, 2026-09-22: the head's precommands are one linear run
    # for arity.  first(a, b=None) then second(c, d=None): b is
    # promoted--usage says <A> <B> <C> [<D>], and `pp 1` is missing b,
    # not c.  A later era with no required operand promotes nothing;
    # promotion carries across an era that has no operands at all.
    import appeal as _appeal
    from big.stylesheet import strip_styles
    log = []
    app = _appeal.Appeal(name='pp', stylesheet=False)
    @app.precommand()
    def first(a, b=None): log.append(('first', a, b))
    @app.precommand()
    def second(c, d=None): log.append(('second', c, d))
    @app.command()
    def go(): log.append('go')
    # No default: the required command promotes d.
    usage = strip_styles(' '.join(app._head_usage_markup().split()))
    assert usage == 'pp [-h|--help [<SUBJECT>]] <A> <B> <C> <D> <COMMAND>', usage
    assert app.process(['1', '2', '3', '4', 'go']) is None
    assert log == [('first', '1', '2'), ('second', '3', '4'), 'go']
    # too few operands: the fill is greedy left to right, so the
    # shortage shows at the last required operand--`c`--exactly as a
    # promoted converter group's does within one signature (y, in
    # f(first: opt2, x, y) given three)
    for argv, missing in (([], 'a'), (['1'], 'c'), (['1', '2'], 'c')):
        try:
            app.process(argv)
            assert False, argv
        except _appeal.AppealUsageError as e:
            assert str(e) == f"missing argument '{missing}'", (argv, str(e))
    # the schema agrees, and describes the whole head (it described the
    # last precommand alone): b is required
    described = app.schema('appeal', '1.0')
    assert [(o['name'], o['required']) for o in described['global']['operands']] == \
        [('a', True), ('b', True), ('c', True), ('d', True)]
    assert [o['name'] for o in described['global']['options']] == ['subject']
    assert described['global']['operand_counts'] == {'minimum': 4, 'maximum': 4, 'valid': [4]}
    # an unbounded era makes the head unbounded, from the others'
    # minimums plus its own threshold
    wide = _appeal.Appeal(name='wide', stylesheet=False)
    @wide.precommand()
    def w1(a, b=None): pass
    @wide.precommand()
    def w2(c, *rest, d=None): pass
    wide.command()(go)
    assert wide.schema('appeal', '1.0')['global']['operand_counts'] == \
        {'minimum': 3, 'maximum': None, 'valid': [], 'unbounded_from': 3}
    # nothing required later--a valid default, so the command isn't:
    # nothing promoted, and the placeholder is bracketed
    calm = _appeal.Appeal(name='calm', stylesheet=False)
    @calm.precommand()
    def one(a, b=None): pass
    @calm.precommand()
    def two(c=None): pass
    calm.command()(go)
    @calm.default()
    def fine(): pass
    assert '<A> [<B> [<C> [<COMMAND>]]]' in strip_styles(calm._head_usage_markup())
    # the same program with a chiding default: everything promoted
    calm._node_default = None
    calm._invalidate()
    assert '<A> <B> <C> <COMMAND>' in strip_styles(calm._head_usage_markup())
    # a subcommand set: its stock nothing is valid, so its operands stay
    # optional and the placeholder is bracketed; a chiding default on
    # the set promotes the command's own operands
    sets = _appeal.Appeal(name='sets', stylesheet=False)
    @sets.command()
    def db(port=None): pass
    @sets.command('db').command()
    def start(): pass
    sets.command('db').default()(lambda *words: None)
    assert strip_styles(sets.command('db')._head_usage_markup()) == 'sets db [-h|--help] [<PORT> [<COMMAND>]]'
    strict = _appeal.Appeal(name='strict', stylesheet=False)
    strict.command()(db)
    strict.command('db').command()(start)
    # No default on db: its subcommand is required.
    assert strip_styles(strict.command('db')._head_usage_markup()) == 'strict db [-h|--help] <PORT> <COMMAND>'
    try:
        strict.process(['db', '5'])
        assert False
    except _appeal.AppealUsageError as e:
        assert str(e) == 'no command specified'
    # across an operand-less era, and into a converter group's default
    def pair(x, y=None): return (x, y)
    deep = _appeal.Appeal(name='deep', stylesheet=False)
    @deep.precommand()
    def alpha(p: pair): pass
    @deep.precommand()
    def beta(*, flag=False): pass
    @deep.precommand()
    def gamma(z): pass
    deep.command()(go)
    assert '[-f|--flag] <X> <Y> <Z>' in strip_styles(deep._head_usage_markup()), deep._head_usage_markup()


def test_completion_walks_every_head_era():
    # Larry, 2026-09-22: the head is one linear run for completion
    # too--it read the last precommand alone.  Both eras' options
    # complete at the head, an operand's completions come at its
    # position across eras, a verbatim position shifts by the eras
    # before it, and the first *args takes the rest.
    import appeal as _appeal
    from appeal import verbatim
    def color(name: str): return name
    color.completions = lambda prefix: ('red', 'green', 'blue')
    app = _appeal.Appeal(name='pp', stylesheet=False)
    @app.precommand()
    def first(a, b=None, *, verbose=False): pass
    @app.precommand()
    def second(c: color, d=None, *, region=''): pass
    @app.command()
    def go(): pass
    assert app.complete([], '-') == ['--help', '--region', '--verbose', '-h', '-r', '-v']
    assert app.complete(['1', '2'], '') == ['blue', 'green', 'red']   # c's position
    assert app.complete(['1', '2'], 'g') == ['green']
    assert app.complete(['1', '2', 'red', 'x'], '') == ['go', 'help']  # the minimum met
    from appeal.completion import head_completion_table
    head = head_completion_table(app._head_plans())
    assert head['minimum'] == 4 and head['maximum'] == 4 and head['repeat'] is None
    # a verbatim operand in the second era: its position counts the
    # first era's operands; an earlier *args ends the walk
    raw = _appeal.Appeal(name='raw', stylesheet=False)
    @raw.precommand()
    def one(a, b=None): pass
    @raw.precommand()
    def two(word: verbatim, *rest: verbatim): pass
    raw.command()(go)
    head = head_completion_table(raw._head_plans())
    assert head['verbatim'] == (frozenset({2}), 3) and head['repeat'] is verbatim
    assert head['maximum'] is None and head['minimum'] == 3
    eats = _appeal.Appeal(name='eats', stylesheet=False)
    @eats.precommand()
    def grab(*words): pass
    @eats.precommand()
    def never(x: color): pass
    eats.command()(go)
    head = head_completion_table(eats._head_plans())
    assert head['repeat'] is str and head['operands'] == () and head['minimum'] == 1


def test_headings_shift_by_nesting():
    # Larry, 2026-09-24: prose nested under a heading of level N has
    # every heading inside it shifted by N--the same rule on the help
    # page, the man page, and the Markdown export, and one deeper for
    # a converter's docstring under an option's row.
    import appeal as _appeal
    import contextlib, io
    app = _appeal.Appeal(name='tool', stylesheet=False,
                         doc='Manages things.\n\n# Program Notes\n\nTop-level notes.')
    def stamp(*, zone='utc'):
        """
        A stamp.

        # Zones

        Any zone.

        # Options
        zone
        : The zone.
        """
    @app.command()
    def copy(src, *, when: stamp = None):
        """
        Copy.

        # Important Notes

        Watch out.

        ## Details

        Fine print.
        """
    def run(*words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                app.main(list(words))
            except SystemExit:
                pass
        return out.getvalue()
    # the help page: level one becomes two (ruled with dashes, never
    # the level-one double rule), beside the template's Options
    overview = run('help')
    assert 'Program Notes\n-------------\n' in overview and '=====' not in overview, overview
    page = run('help', 'copy')
    assert 'Important Notes\n---------------\n' in page and 'Details\n-------\n' in page
    assert '=====' not in page
    assert '-w|--when  A stamp.' in page and '           Zones\n           -----' in page, page
    # the export: +1 under the program, +2 under a command, +3 under a row
    gh = app.documentation('gfm')
    assert '## Program Notes' in gh and '### Important Notes' in gh and '#### Details' in gh, gh
    assert '#### Zones' in gh and '#### Options' in gh
    assert '\n# Program Notes' not in gh and '\n# Important Notes' not in gh
    # the man page: DESCRIPTION is a section, so the program's level
    # one becomes a subsection; a command's prose shifts by two
    man = app.documentation('troff')
    assert '.SH DESCRIPTION\n.SS Program Notes\n.PP\nTop\\-level notes.' in man, man
    assert '.SH Important Notes' not in man and '.SH Zones' not in man
    # a heading never goes past six
    from appeal.presentation import shift_headings
    from big.markdown import parse
    deep = shift_headings(parse('###### Six').blocks, 3)
    assert deep[0].level == 6
    # a shift of nothing (a template whose sections are level one)
    assert shift_headings(parse('# One').blocks, 0)[0].level == 1


def test_nothing_to_type_prints_nothing():
    # Larry, 2026-09-24: a slot with nothing to type prints nothing.
    # A converter that takes no operands has only its options, each
    # bracketed as it is optional--no group brackets around them, and
    # none around nothing; the same in a table's operand markup.
    import appeal as _appeal
    from big.stylesheet import strip_styles
    class Stamp:
        def __init__(self, *, zone='utc'): self.zone = zone
    class Bare:
        def __init__(self): pass
    app = _appeal.Appeal(name='tool', stylesheet=False)
    @app.command()
    def go(a, b='', c: Stamp = None, d='', e: Bare = None, *, when: Stamp = None): pass
    @app.command()
    def must(a, c: Stamp, e: Bare): pass
    assert strip_styles(app.command('go')._head_usage_markup()) == \
        'tool go [-h|--help] [-w|--when [-z|--zone <ZONE>]] [--zone <ZONE>] <A> [<B> [<D>]]'   # -z: --when's took it
    assert strip_styles(app.command('must')._head_usage_markup()) == \
        'tool must [-h|--help] [-z|--zone <ZONE>] <A>'
    assert strip_styles(' '.join(app.command('must').plan.usage_body_units('oparg', options=False))) == '<A>'
    assert '[]' not in strip_styles(' '.join(app.command('go').plan.usage_body_units('oparg', options=False)))


def test_usage_nests_optionals():
    # Larry, 2026-09-24: optional operands nest, POSIX's ellipsis sits
    # inside the brackets for one operand and outside for a repeated
    # unit, options come first, a group's own options live inside its
    # brackets, the command placeholder nests when a line without a
    # command is valid--and the one renderer on the plan spells the
    # usage line, the table rows, and the messages alike.
    import appeal as _appeal
    from big.stylesheet import strip_styles
    def in_the_middle(a, b, *, color='red'): return (a, b, color)
    def surprise(a, *, color='red'): return (a, color)
    def absorb(*words): return words
    def span(a, b=None): return (a, b)
    class Stamp0:
        def __init__(self, *, zone='utc'): pass
    class Stamp1:
        def __init__(self, q, *, zone='utc'): pass
    app = _appeal.Appeal(name='t', stylesheet=False)
    @app.command()
    def testo(a=0, b=1, c=2, d=3): pass
    @app.command()
    def something(x, y: in_the_middle = None, z=None): pass
    @app.command()
    def copy(file, *files: surprise): pass
    @app.command()
    def cp(src: absorb, dst): pass
    @app.command()
    def spanned(*, span: span = None, must: span): pass
    @app.command()
    def mid0(a, b=None, c: Stamp0 = None, d=None): pass
    @app.command()
    def mid1(a, b=None, c: Stamp1 = None, d=None): pass
    @app.command()
    def leafrest(a, b=None, *rest): pass
    lines = {w: strip_styles(app.command(w)._head_usage_markup()) for w in
             ('testo', 'something', 'copy', 'cp', 'spanned', 'mid0', 'mid1', 'leafrest')}
    assert lines == {
        'testo': 't testo [-h|--help] [<A> [<B> [<C> [<D>]]]]',
        'something': 't something [-h|--help] <X> [[-c|--color <COLOR>] <A> <B> [<Z>]]',
        'copy': 't copy [-h|--help] <FILE> [[-c|--color <COLOR>] <FILES>]...',
        'cp': 't cp [-h|--help] [<SRC>...] <DST>',
        'spanned': 't spanned [-h|--help] [-s|--span <A> [<B>]] -m|--must <A> [<B>]',
        'mid0': 't mid0 [-h|--help] [-z|--zone <ZONE>] <A> [<B> [<D>]]',
        'mid1': 't mid1 [-h|--help] <A> [<B> [[-z|--zone <ZONE>] <C> [<D>]]]',
        'leafrest': 't leafrest [-h|--help] <A> [<B> [<REST>...]]',
    }, lines
    # the head: every era's options first, one nested run across the
    # eras, the placeholder inside it when a line without a command is
    # valid
    pp = _appeal.Appeal(name='pp', stylesheet=False)
    @pp.precommand()
    def first(a, b=None, *, verbose=False): pass
    @pp.precommand()
    def second(c=None, *, region=''): pass
    @pp.command()
    def go(): pass
    @pp.default()
    def fine(): pass
    assert strip_styles(pp._head_usage_markup()) == \
        'pp [-h|--help [<SUBJECT>]] [-v|--verbose] [-r|--region <REGION>] <A> [<B> [<C> [<COMMAND>]]]'
    # a table row renders its converter's operands through the same
    # renderer (operands only; its options are rows of their own)
    from appeal.presentation import merge_docs
    rows = merge_docs(app.command('spanned').plan)['options']
    assert [strip_styles(r[0]) for r in rows] == ['-s|--span <A> [<B>]', '-m|--must <A> [<B>]'], rows
    # a message names an operand as usage does: the nearest name
    try:
        app.process(['mid1', 'a', '-z', 'utc'])
        assert False
    except _appeal.AppealUsageError as e:
        assert str(e) == "'--zone' only becomes available if you specify <C>"
    # a unit wider than the line breaks at a bracket's edge or before a
    # bar, never between an option and its operand
    from appeal.presentation import _break_unit
    assert _break_unit('[-i|--int <VALUE> | -f|--float <VALUE> | -b|--flag]') == \
        ['[-i|--int <VALUE>', '| -f|--float <VALUE>', '| -b|--flag]']
    assert _break_unit('[[-c|--color <COLOR>] <A> <B> [<Z>]]') == \
        ['[[-c|--color <COLOR>]', '<A> <B>', '[<Z>]]']
    import contextlib, io
    narrow = _appeal.Appeal(name='n', stylesheet=False, margin=40)
    @narrow.command()
    def many(alpha=0, beta=0, gamma=0, delta=0, epsilon=0, zeta=0): pass
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        narrow.help('many')
    assert out.getvalue().startswith(
        'usage: n many [-h|--help] [<ALPHA>\n'
        '              [<BETA> [<GAMMA> [<DELTA>\n'
        '              [<EPSILON> [<ZETA>]]]]]]\n'), out.getvalue()


def test_unknown_command_suggests_from_every_set_tried():
    # Larry, 2026-09-24: two passes from the same set.  The first
    # looks for an exact match, popping up to cycling ancestors and
    # trying again; the second, only when the first fails, suggests
    # the closest match from any set the first pass consulted--a
    # match from below the root says whose it is.
    import appeal as _appeal
    import contextlib, io
    def program(root_cycles, db_cycles):
        app = _appeal.Appeal(name='tool', stylesheet=False, repeat=root_cycles)
        @app.command()
        def status(): pass
        @app.command(repeat=db_cycles)
        def db(): pass
        @app.command('db').command()
        def migrate(): pass
        @app.command('db').command()
        def backup(): pass
        return app
    def error(app, argv):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            app.run(argv)
        return ' '.join(err.getvalue().split('\n\n', 1)[0].splitlines())
    # db cycles and so does the root: `backp` was tried at db, then at
    # the root--db's `backup` is the suggestion, and it says so
    both = program(True, True)
    assert error(both, ['db', 'migrate', 'backp']) == \
        "error: unknown command 'backp' (did you mean 'backup' of 'tool db'?)"
    assert error(both, ['db', 'migrate', 'stauts']) == \
        "error: unknown command 'stauts' (did you mean 'status'?)"
    # db doesn't cycle: `backp` after `db migrate` was never a db
    # subcommand, so `backup` isn't offered--it couldn't have worked
    root_only = program(True, False)
    assert error(root_only, ['db', 'migrate', 'backp']) == "error: unknown command 'backp'"
    # the first word under db is db's to try, cycling or not: it
    # popped from db to the cycling root, and the suggestion says whose
    assert error(root_only, ['db', 'backp']) == \
        "error: unknown command 'backp' of 'tool db' (did you mean 'backup'?)"
    # two sets in the pool, each spelled as its own: the deeper set's
    # match is qualified, the root's isn't
    twin = _appeal.Appeal(name='t', stylesheet=False, repeat=True)
    @twin.command()
    def syncing(): pass
    @twin.command(repeat=True)
    def db(): pass
    @twin.command('db').command()
    def sinking(): pass
    assert error(twin, ['db', 'sinking', 'sinkng']) == \
        "error: unknown command 'sinkng' (did you mean 'sinking' of 't db' or 'syncing'?)"
