#!/usr/bin/env python3
#
# appeal -- Appeal 1.0, the ground-up rewrite of the 0.6 line.
# Copyright 2021-2026 by Larry Hastings
#
# (In the engineering docs the rewrite is nicknamed "v2" and the
# 0.6 line "v1".)  The 0.6 source--and the old argument_grouping.py
# parameter grouper it shipped with--lives on this branch's history.
#
# The spec of record is appeal.grammar.md; the design rationale
# is appeal.proposal.md.

"""
Appeal: give Appeal your function's signature, get a command-line
interface.
"""

__version__ = '1.0'

# build and render are imported LAZILY (see the module __getattr__ below
# and the local imports in the methods that use them): `import appeal`
# pulls in only the stdlib-only core, so it's near bare-Python speed;
# big and inspect load only when you actually build or render (Larry's
# ruling 2026-08-16).

# ============================================================
# The parse / convert / dispatch / execute core.  Everything
# needed to convert, dispatch, and execute a command line lives
# here; rendering, building, and completion stay lazy.
# ============================================================

import sys

# Appeal REQUIRES big (ruled 2026-08-06; Larry confirmed 2026-09-18) for
# its help/usage rendering.  NB: this core imports NOTHING from big at
# import time--the parse/convert/dispatch core is stdlib-only, so plain
# `import appeal` is near bare-Python speed.  big is imported lazily: the
# rendering lives in appeal/presentation.py, and an error message (style
# markup, since 2026-09-12) pulls in big.stylesheet to be built.


# an era's share (Larry's design, 2026-09-08): which neighboring eras
# recognize its options.  FORWARDS: the next era; BACKWARDS: the previous
# one; True: both; False: neither; PRECOMMAND: both, but only among the
# precommand eras--never across the first command word.  precommand()
# spells share=False as PRECOMMAND and share=True as True; command()
# spells share=True as FORWARDS.
FORWARDS = 'forwards'
BACKWARDS = 'backwards'
PRECOMMAND = 'precommand'


def _subject(subject: str = ''):
    # the -h/--help operand, named for the usage line ([<SUBJECT>]);
    # a one-operand converter's docstring documents its operand, so
    # this is the -h row's text (Larry, 2026-09-19)
    """
    Print usage and documentation, about this program, or optionally
    about a specific subject.  A subject can be a command name or a
    topic.
    """
    return subject


def run_nothing():
    """
    The stock default for a command that has subcommands: when the
    line stops at the command and names none of them, the command's
    body has run, and nothing else happens (Larry, 2026-09-18:
    subcommands are never required; a node's own @default() replaces
    this).
    """
    pass


def _vet_default(callable, words):
    """
    A default handler is called with the command words that reach its
    node, splatted (Larry, 2026-09-18): nothing at the root, 'db'
    under db, 'db', 'splunk' under db's splunk--so one handler can
    serve several nodes, and hand the words straight to app.help().
    Refused, by name, when its positional parameters can't take
    exactly that many (`*args` takes any); a keyword-only parameter
    without a default is refused too.  Never a string.
    """
    if not builtins_callable(callable):
        raise AppealConfigurationError(
            f"default must be a callable, not {_r(callable)}")
    from .frontend import signature, empty
    name = getattr(callable, '__name__', repr(callable))
    required = 0
    accepted = 0
    for p in signature(callable).parameters.values():
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD):
            accepted += 1
            if p.default is empty:
                required += 1
        elif p.kind is p.VAR_POSITIONAL:
            accepted = None
        elif p.kind is p.KEYWORD_ONLY and p.default is empty:
            raise AppealConfigurationError(
                f"default {_r(name)} requires {_r(p.name)}, which nothing "
                f"supplies")
    n = len(words)
    if required > n or (accepted is not None and accepted < n):
        if not words:
            reach = 'no arguments'
        elif None in words:             # an anonymous node: depth known, word not
            reach = f"{n} word{'s' if n > 1 else ''}"
        else:
            reach = ' '.join(_r(w) for w in words)
        takes = ('any number' if accepted is None
                 else f'{required}' if required == accepted
                 else f'{required} to {accepted}')
        raise AppealConfigurationError(
            f"default {_r(name)} takes {takes}; here it is called with "
            f"{reach} (the command words that reach it)")


builtins_callable = callable


def _defined_in_class(callable):
    """
    Was this function defined in a class body (so its first parameter
    is the instance), or is it a class?  Read off __qualname__--
    Python's own record of where a function was defined--never off
    the parameter names.
    """
    if not builtins_callable(callable):
        return False                    # not a function at all: vet it now
    if isinstance(callable, type):
        return True
    parts = getattr(callable, '__qualname__', '').split('.')
    return len(parts) >= 2 and parts[-2] != '<locals>'


def quoted(text, role=None):
    """
    A token from the command line, quoted for an error message:
    repr's quoting, the text escaped for Markdown, and--when role is
    given--wearing that role inside the quotes, so the word is painted
    as it is on the usage line (Larry, 2026-09-12: color inside the
    quotes, the whole family).  Error messages are Markdown (Larry,
    2026-09-21); the token is a span in the role, `[--x]{.option
    .quoted}`: painted as typed, never a reference (a span in the
    argument or option role ALONE names a parameter).
    """
    r = repr(str(text))
    inner = escaped(r[1:-1])
    if role is not None:
        inner = f'[{inner}]{{.{role} .quoted}}'
    return r[0] + inner + r[0]


def painted(text, role):
    """
    Text for an error message, painted in a role as it is on the usage
    line but not quoted: a placeholder, `<C>`.  Markdown, like quoted():
    a span in the role, marked .quoted so it is paint, not a reference.
    """
    return f'[{escaped(text)}]{{.{role} .quoted}}'


_PUNCTUATION = frozenset('!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~')


def escaped(text):
    """
    Text of unknown provenance, made safe to drop into an error
    message: a backslash before every ASCII punctuation character
    (CommonMark: exactly those may be escaped), so the text reads
    back as itself.
    """
    return ''.join('\\' + c if c in _PUNCTUATION else c for c in str(text))


def _r(value):
    "repr(value), escaped: the {x!r} of an error message."
    return escaped(repr(value))


def did_you_mean(word, candidates, role):
    """
    The suggestion tail for an unknown-name error: " (did you
    mean 'x'?)" when something in candidates is close, '' when
    nothing is; the suggestion wears `role`.  difflib's gestalt
    matching--the stdlib's public answer (git hand-rolls
    Damerau-Levenshtein, clap uses Jaro-Winkler; on names this
    short they all agree).
    """
    import difflib
    matches = [quoted(m, role) for m in
               difflib.get_close_matches(word, list(candidates), n=2)]
    if not matches:
        return ''
    if len(matches) == 1:
        return f" (did you mean {matches[0]}?)"
    return f" (did you mean {matches[0]} or {matches[1]}?)"


# --8<-- snipped from big.itertools (Larry's): PushbackIterator (verbatim),
# IteratorContext and iterator_context (trimmed to what the dispatcher
# uses: the class's length/countdown/__repr__ are dropped).  Appeal's
# runtime never imports big (the success path pays nothing for it), so
# they live here.  Edit them in big, re-snip here.  PushbackIterator is
# big's code under big's tests: not measured here.
class PushbackIterator:                                 # pragma: no cover
    """
    Wraps any iterator, letting you push items to be yielded first.

    The PushbackIterator constructor accepts one argument, an iterable.
    When you iterate over the PushbackIterator instance, it yields values
    from that iterable.  You may also pass in None, in which case the
    PushbackIterator is created in an "exhausted" state.

    PushbackIterator also supports a push(o) method, which "pushes"
    that object onto the iterator.  If any objects have been pushed onto
    the iterator, they're yielded first, before attempting to yield
    from the wrapped iterator.  Pushed values are yielded in
    last-in-first-out order, like a stack.

    Example: you have a pushback iterator J, and you call J.push(3)
    followed by J.push('x').  The next two times you iterate over
    J, it will yield 'x', followed by 3.

    When the wrapped iterable is exhausted--or if you passed in None to
    the constructor--you can still call push to add new items, at which
    point the PushbackIterator can be iterated over again.

    PushbackIterator also supports a next(default=None) method,
    like Python's builtin next function, as well as a __bool__ method
    returning true if the iterator is not exhausted.

    It's explicitly supported to push values that were never yielded by
    the wrapped iterator.  If you create J = PushbackIterator(range(1, 20)),
    you may still call J.push(33), or J.push('xyz'), or J.push(None), etc.
    """

    __slots__ = ('i', 'stack')

    def __init__(self, iterable=None):
        if (iterable is not None) and (not hasattr(iterable, '__next__')):
            iterable = iter(iterable)
        self.i = iterable
        self.stack = []

    def __iter__(self):
        return self

    def push(self, o):
        """
        Pushes a value into the iterator's internal stack.
        When a PushbackIterator is iterated over, and there are
        any pushed values, the top value on the stack will be popped
        and yielded.  PushbackIterator only yields from the
        iterator it wraps when this internal stack is empty.
        """
        self.stack.append(o)

    def __next__(self):
        if self.stack:
            return self.stack.pop()
        if self.i is not None:
            try:
                return next(self.i)
            except StopIteration:
                self.i = None
        raise StopIteration

    def next(self, default=None):
        """
        Equivalent to next(PushbackIterator),
        but won't raise StopIteration.
        If the iterator is exhausted, returns
        the "default" argument.
        """
        if self.stack:
            return self.stack.pop()
        if self.i is not None:
            try:
                return next(self.i)
            except StopIteration:
                self.i = None
        return default

    def __bool__(self):
        if self.stack:
            return True
        if self.i is not None:
            try:
                o = next(self.i)
                self.push(o)
                return True
            except StopIteration:
                self.i = None
        return False

    def __repr__(self):
        return f"<{self.__class__.__name__} i={self.i} stack={self.stack}>"


class IteratorContext:
    "Context object yielded by big.iterator_context."

    def __init__(self, iterator, start, index, is_first, is_last, previous, current, next):
        self._iterator = iterator
        self._length = None

        self.start = start
        self.index = index
        self.is_first = is_first
        self.is_last = is_last

        if not is_first:
            self.previous = previous
        self.current = current
        if not is_last:
            self.next = next


def iterator_context(iterator, start=0):
    """
    Wraps any iterator, yielding values with a helpful context object.

    Wraps any iterator.  Yields (ctx, o), where o is a value
    yielded by iterable, and ctx is a "context" variable of type
    IteratorContext containing metadata about the iteration.

    ctx supports the following attributes:

    * ctx.countdown contains the "opposite" value of ctx.index.
      The values yielded by ctx.countdown are the same as
      ctx.index but in reversed order.  If start is 0,
      and the iterator yields four items, ctx.index will
      be 0, 1, 2, and 3 in that order, and ctx.countdown
      will be 3, 2, 1, and 0 in that order.  If start is 3,
      and the iterator yields four items, ctx.index will
      be 3, 4, 5, and 6 in that order, and ctx.countdown
      will be 6, 5, 4, and 3 in that order.  ctx.countdown
      requires the iterator to support __len__; if it doesn't,
      ctx.countdown will be undefined, and accessing it will
      raise AttributeError (so hasattr(ctx, 'countdown') tells
      you whether it's available).
    * ctx.current contains the current value yielded by the
      iterator.   (The same as the 'o' value in the
      yielded tuple).
    * ctx.index contains the index of this value.  The first
      time the iterator yields a value, this will be "start";
      the second time, it will be start + 1, etc.
    * ctx.is_first is true for the first value yielded
      and false otherwise.
    * ctx.is_last is true for the last value yielded
      and false otherwise.  (If the iterator only yields
      one value, is_first and is_last will both be true.)
    * ctx.length contains the total number of items that
      will be yielded.  ctx.length requires the iterator to
      support __len__; if it doesn't, ctx.length will be
      undefined, and accessing it will raise AttributeError
      (so hasattr(ctx, 'length') tells you whether it's
      available).
    * ctx.next contains the next value to be yielded by this
      iterator if is_last is False.  If is_last is True,
      ctx.next will be undefined, and accessing it will
      raise AttributeError.
    * ctx.previous contains the previous value yielded, if
      is_first is false.  If is_first is true, ctx.previous
      will be undefined, and accessing it will raise
      AttributeError.
    """
    index = start

    # a fresh local sentinel--NOT the module's exported "undefined"
    # singleton, which is a public value users could legitimately
    # iterate over.
    previous = current = next = sentinel = object()
    is_first = True
    is_last = False

    i = iter(iterator)

    # what's *this* doing here?
    # this saves us an "if" statement in the main loop.
    # also, I suspect using a for loop that you immediately
    # break out of is cheaper than "try: next = next(i)".
    for next in i:
        break

    for o in i:
        previous = current
        current = next
        next = o

        ctx = IteratorContext(iterator, start, index, is_first, False, previous, current, next)

        yield (ctx, current)
        index += 1
        is_first = False

    # if the iterator yielded *any* values, yield the final one.
    # compared by identity: asking the value's __eq__ would let a
    # promiscuous __eq__ (e.g. unittest.mock.ANY) claim to be the
    # sentinel, silently swallowing the final value.
    if next is not sentinel:
        ctx = IteratorContext(iterator, start, index, is_first, True, current, next, sentinel)
        yield (ctx, next)
# --8<-- end of the big.itertools snippet


class AppealError(Exception):
    """
    The umbrella: every exception Appeal raises derives from it
    (v1's AppealBaseException role), so `except AppealError` means
    "anything Appeal raised".  It also has one job of its own:
    raise it FROM YOUR COMMAND for a runtime failure that should
    stop the program with a polite message but *without* usage
    (the command line was fine)--main() prints `error: ...` and
    exits 1.

    The message is Markdown (Larry, 2026-09-21): `**bold**`, `code`,
    `[text]{.role}` spans, paragraphs, lists--whatever you write
    renders through the same pipeline as help.  In a UsageError
    raised from a command, `[src]{.argument}` and `[region]{.option}`
    name that command's parameters and render as the usage line
    spells them.  Data goes in a code span or through escaped().
    str() is the plain text; .markdown is the source; .document is
    big's tree; render(sheet) paints it.  Appeal never wraps a
    message--the terminal does.  The Markdown is parsed on
    construction, so malformed markup raises a ConfigurationError
    where the message was written.
    """
    def __init__(self, message, *args):
        super().__init__(message, *args)
        self._markdown = message
        self._document = _message_document(message)

    @property
    def markdown(self):
        "The message as written."
        return self._markdown

    @property
    def document(self):
        "The message parsed: big's MarkdownDocument."
        return self._document

    def __str__(self):
        from .presentation import message_markup, resolve_stylesheet
        return resolve_stylesheet(False).render(message_markup(self._document))

    def render(self, sheet):
        "The message painted through a stylesheet."
        from .presentation import message_markup
        return sheet.render(message_markup(self._document))

    def _resolve(self, plan):
        """
        The message's references--[c]{.argument}, [region]{.option}--
        name the parameters of the command that raised: resolved
        here, once, where Appeal catches the error at its dispatch
        boundary (where the usage trailer attaches).  Until then
        str() shows a reference as its name.  A name the command
        lacks is a ConfigurationError quoting the message.  None: no
        plan, nothing to reference.  Resolving twice is a no-op: a
        resolved reference is text, not a span.
        """
        from .presentation import (merge_docs, no_references,
                                   resolve_reference_spans)
        where = f"error message {_r(self._markdown)}"
        lookup = (merge_docs(plan)['references'](where) if plan is not None
                  else no_references)
        resolve_reference_spans(self._document.blocks, lookup, where)


def _message_document(message):
    # an error's Markdown, parsed when the error is made (Larry,
    # 2026-09-21: early, so a malformed message fails where it was
    # written)
    if not isinstance(message, str):
        raise AppealConfigurationError(
            f"an error message is a string of Markdown, not {_r(message)}")
    from big.markdown import parse
    try:
        document = parse(message)
    except ValueError as e:
        raise AppealConfigurationError(
            f"malformed Markdown in an error message, {_r(message)}: "
            f"{escaped(e)}") from e
    return document


class ConfigurationError(AppealError):
    """
    Raised at *build* time: the program's signature doesn't make
    sense.  Always names the offender.  A bug, so main() lets it
    raise.
    """


class DataError(AppealError):
    """
    The data handed to the program is wrong--whatever its
    provenance: a config mapping, a mapping or CSV row being read,
    or (the most common data of all) the command line.  Carries
    the command's usage text when there is one to show.
    """
    def __init__(self, message, usage=None, param=None):
        super().__init__(message)
        # usage: the error's TRAILER--a callable usage(file) -> str that
        # renders what prints under the message (a `usage: <line>`, or a
        # base-help page) for that output stream, or None.  Attached at
        # the dispatch boundary (see _run_node); the catchers (run(),
        # the REPL) call it with their error stream.
        self.usage = usage
        # the parameter/option name the error is ABOUT, when one
        # is knowable--structural provenance, so callers (the
        # config layer) can attribute errors by identity instead
        # of grepping the message
        self.param = param


class UsageError(DataError):
    """
    The command line specifically is wrong.  Printing it shows
    the message and the command's usage.  The tokens the message
    names wear the roles they wear on the usage line (see quoted);
    text of unknown provenance in it is escaped.
    """


class CommandError(AppealError):
    """
    Raise FROM YOUR COMMAND to fail with a message and a chosen
    exit code--parsing succeeded, the work itself went wrong.
    main() prints `error: message` (no usage: the command line
    was fine) and exits with .exit_code; process() lets it
    propagate.  (v1 documented exactly this contract for
    AppealCommandError but never wired the catch; restored and
    wired, ruled 2026-08-05; Larry confirmed 2026-09-17: main() is a
    wrapper over process(), which catches nothing, so a program with
    its own main catches this itself.)
    """
    def __init__(self, message, exit_code=1):
        super().__init__(message)
        self.exit_code = exit_code


# the old prefixed names (0.6.4 called them exactly that--"old
# names"--and kept them as aliases; ruled again 2026-07-25, Larry
# confirmed 2026-09-19: the unprefixed spellings are canonical,
# appeal.UsageError; AppealError stays the base, and no child ever
# gets the prefix back)
AppealUsageError = UsageError
AppealDataError = DataError
AppealConfigurationError = ConfigurationError
AppealCommandError = CommandError
AppealBaseException = AppealError


# the converter vocabulary (appeal/converters.py) -- the Option protocol,
# convert(), and the built-in factories.  Eager: it depends only on the
# exceptions above, so re-exporting here is cycle-free and gives the engine
# and the public API their names.
from .converters import (
    Option, MultiOption, is_option, is_multioption,
    split, validate, validate_range, counter, file,
    accumulator, mapping, verbatim, boolean,
    )


# v1's name for a repeatable Option--which is now every Option

# NOTE: StrictOption (an Option given AT MOST ONCE, else "specified more than
# once") was removed 2026-08-22 -- no demonstrable demand, no precedent in
# argparse/click (both last-wins by default).  To restore: re-add the
# `class StrictOption(Option)` + `is_strict_option`, make is_multioption exclude
# it, and set kind='fold1' in build for a strict Option (the fold1 handling
# downstream is still in place).


import os
import sys


##
## Themes (Larry's design, 2026-08-06): a theme is DATA--a dict
## of StyleSheet entries covering the Markdown concepts and
## appeal's role vocabulary (program, command, option, argument,
## oparg, summary, error).  Colors are palette-independent NAMES
## (red, dark_red, light_red, orange, ...); the palette maps
## them to escapes, so every theme works over every palette.  A
## COMPLETE help stylesheet is the composition
##
##     markdown_defaults | transforms | palette | StyleSheet(theme)
##
## (resolve_stylesheet builds exactly that), and
## Appeal(stylesheet=) takes such a composition and uses it
## VERBATIM.  Painting happens strictly AFTER layout: roles ride
## the baked pieces as style markup, measured styles-stripped,
## resolved by whichever sheet the destination stream deserves.
##
## The colors below are the theme lab's strawmen--Larry's red
## pen has the last word (tools/theme_lab.py is the bench).
##

# appeal_theme: the default.  Designed against the ANSI 16
# (terminal light/dark modes remap those for legibility, so it
# looks right on both).
# the four corners: warm = red/orange/yellow, cool =
# blue/green/cyan, purple in both.  light_* themes use dark_
# colors (dark ink on a light page); dark_* themes use light_.

# (big format_definition_list requires removed 2026-08-15: the
# runtime deflist path is wrap_words' own render_deflist; nothing
# calls format_definition_list any more.  Appeal still imports it
# for the borrowed-trio tests.)
##
## Templates (Larry's single-template model, ruled 2026-08-01).
## ONE template string defines the help page: six {sections}--
## usage, summary, doc, options, arguments, commands--all
## required.  The template establishes the ORDER of the page
## (the Markdown pivot, ruled 2026-08-05); the text between
## placeholders is each section's header, written in MARKDOWN
## ('## Options' by default)--the docstring's own heading
## decoration is input spelling, stripped by the scanner; the
## template dresses the page.  usage is special: not Markdown,
## rendered and wrapped separately.  Empty sections are
## suppressed, header and all.
##

##
## help machinery: assembles and lays out the page (imports big).
##

##
## the converter vocabulary
##
## v1's converter vocabulary: split, validate, validate_range,
## counter, accumulator, mapping.  All semantics probed against
## shipping v1 0.6.4.  Factory *products* carry a `recipe = True`
## marker so build.py recognizes them as vocabulary terminals.
##


split.factory = "split(':')"


validate.factory = "validate('red', 'green')"


validate_range.factory = "validate_range(0, 10)"


counter.factory = "counter()"


file.factory = "file()"


# ====================================================================
#  The data-driven back-end engine.  The work-item
#  classes wear an `Instruction` suffix; the self.X factory methods on
#  Converter keep the bare names.
# ====================================================================


# ---- the converter base --------------------------------------------


# ---- the engine ----------------------------------------------------


# theming (themes are DATA--resolve_stylesheet composes them) and
# the build surface is re-exported LAZILY via __getattr__
# below, so accessing appeal.appeal_theme / appeal.build / etc. still
# works but doesn't cost anything until you touch it.

# every exception, both spellings (the prefixed forms are the
# real names--they're what tracebacks show, v1's rendering kept)


import os as _os
import sys as _sys


# LAZY RE-EXPORTS: appeal.build / appeal.compile_plan / appeal.appeal_theme
# / ... still work, but import their (heavy) home module only on first
# access, so plain `import appeal` stays stdlib-only.  (Internal uses
# take a local import at the call site.)
_LAZY_REEXPORTS = {
    'Decorations': 'frontend', 'build_plan': 'frontend',
    'default_options': 'frontend', 'default_long_option': 'frontend',
    'default_short_option': 'frontend',
    'strip_first_argument_from_signature': 'frontend',
    'strip_self_from_signature': 'frontend',
    'appeal_theme': 'presentation', 'ruled_headings': 'presentation',
    'uncolored_theme': 'presentation', 'plain_theme': 'presentation',
    'dark_cool_theme': 'presentation', 'dark_warm_theme': 'presentation',
    'light_cool_theme': 'presentation', 'light_warm_theme': 'presentation',
    'resolve_stylesheet': 'presentation', 'help_stylesheet': 'presentation',
    'completions': 'completion', 'completions_set': 'completion',
    'complete_command': 'completion', 'complete_command_set': 'completion',
    'completion_reentry': 'completion', 'completion_script': 'completion',
    '_split_arg_string': 'completion',
    'read_csv': 'load', 'read_iterable': 'load', 'read_mapping': 'load',
    'describe': 'schema', 'describe_set': 'schema',
    'mcp_input_schema': 'schema', 'run_mcp': 'mcp',
}


def __getattr__(name):
    spec = _LAZY_REEXPORTS.get(name)
    if spec is None:
        raise AttributeError(
            f"module {_r(__name__)} has no attribute {_r(name)}")
    import importlib
    modname, attr = spec if isinstance(spec, tuple) else (spec, name)
    value = getattr(importlib.import_module('.' + modname, __name__), attr)
    globals()[name] = value    # cache: future access is a plain global
    return value


# "not supplied" sentinel for Appeal(default_options=...)--distinct
# from an explicit None (which means "no default options at all"),
# and lets the signature default stay lazy (no build import at load)
_DEFAULT_OPTIONS = object()

# @app.option(default=...) "not supplied" sentinel--stands in for
# inspect.Parameter.empty in the SIGNATURE default, so `import appeal`
# needn't import inspect (~7ms); option() converts it back at call
# time (build's convention is inspect.Parameter.empty).
_UNSET = object()


class _LazyInspect:
    "inspect, imported on first attribute access--keeps it off `import appeal`."
    def __getattr__(self, name):
        import inspect
        globals()['_inspect'] = inspect     # replace the proxy: real from now on
        return getattr(inspect, name)


_inspect = _LazyInspect()

# featherweight stand-ins for the fast path: signature (microsecond) and
# MethodType minted from a bound method (`types` would cost the fast path
# an import), so registration + dispatch never trip the lazy real-inspect
# proxy.  getdoc etc. stay on _inspect (help).
_MethodType = type((lambda self: None).__get__(object()))


def _stamp_decoration(plan, entry):
    "Stamp the operand-placeholder shape onto a plan tree (see _build)."
    from .frontend import Terminal
    plan.decoration = entry
    for s in plan.slots:
        if not isinstance(s.child, Terminal):
            _stamp_decoration(s.child, entry)
    for o in plan.options:
        if o.child is not None:
            _stamp_decoration(o.child, entry)


def _promote_before_required(plans, lowest):
    """
    The head's precommands are one linear run for arity (Larry,
    2026-09-22): a required operand in a later precommand promotes
    every optional operand before it, across the eras, exactly as a
    required operand promotes a converter group's defaults ahead of it
    within one signature.  `first(a, b=None)` then `second(c, d=None)`
    reads `<A> <B> <C> [<D>]`--b can't be skipped, c must be filled--
    and `pp 1` is missing b, not c.  `lowest` is what follows the run:
    0 when a required <COMMAND> does (the set's default isn't a valid
    way to run the program), so every optional operand is promoted;
    unbounded when nothing required follows.  Right to left, each
    era's shallowest required optionality carries into the era before
    it; a plan that moves is un-shared (its converter subtrees may be
    memoized) and re-analyzed.
    """
    for plan in reversed(plans):
        flag = [False]
        returned = plan.promote(0, lowest, False, flag)     # detect
        if flag[0]:
            plan.unshare(set())
            plan.promote(0, lowest, True, [False])          # apply
            plan.reanalyze()
        lowest = returned


def _merge_era_options(plans):
    """
    One owner per option string across the whole head: the precommand
    eras share their options with each other (`foo -q --version` works
    no matter which precommand maps which), and a string two eras both
    owned would bind by position--refused (Larry, 2026-09-03; the rule
    outlives the merged era).  A string
    the user WROTE twice--a long (from a parameter name) or an explicit
    @app.option claim--in two precommands is a build error naming both.
    An AUTO-proposed short yields instead: explicit claims trump it,
    and among autos the first-declared era keeps the letter and later
    ones simply go without--the same rule the letters already follow
    inside one plan.
    """
    written = {}                        # string the user wrote -> plan
    autos = []                          # (plan, option, short), era order
    for plan in plans:
        seen = set()
        for owner, option in plan.all_options():
            if id(option) in seen:
                # a shared rule revisited (all_options dedupes plans,
                # but belt and braces--the frontend twin's rule)
                continue   # pragma: no cover
            seen.add(id(option))
            auto = () if option.explicit else option.auto_shorts
            for s in tuple(option.strings):
                if s in auto:
                    autos.append((plan, option, s))
                    continue
                prior = written.get(s)
                if prior is None:
                    written[s] = plan
                    continue
                if prior is plan:       # scoped within one era: ruled there
                    continue
                raise AppealConfigurationError(
                    f"option {_r(s)} is declared by two precommands "
                    f"({_r(prior.name)} and {_r(plan.name)}); an option string "
                    f"needs one owner across the precommands")
    claimed = dict(written)
    for plan, option, s in autos:
        prior = claimed.get(s)
        if prior is None or prior is plan:
            claimed[s] = plan
            continue
        option.strings = tuple(t for t in option.strings if t != s)
    return plans


def _line_trailer(node, usage_units):
    """
    A UsageError trailer (see UsageError.usage): renders `usage: <line>`
    for the output stream it's handed, wrapped at whole units exactly
    as a help page's usage line is (the integration tests caught it
    unwrapped, 2026-09-10)--the node's stylesheet is the app's spec,
    so color is decided against that stream (a tty gets color, a pipe
    plain), and its margin is the width.
    """
    def trailer(file):
        from .presentation import render_baked_help, help_margin
        return render_baked_help(
            (('usage', 'usage: ', tuple(usage_units)),),
            help_margin(node.margin, file), file=file,
            stylesheet=node.stylesheet,
            plain_stylesheet=node.plain_stylesheet).rstrip('\n')
    return trailer


def _global_trailer(node):
    """
    What an error outside any command's era wears (Larry's rule,
    2026-09-09): the program's usage line--and, when the program has
    commands, a pointer to the list of them (Larry, 2026-09-18).
    """
    root = node.root
    if root._table():
        return _overview_trailer(root)
    return _line_trailer(root, root._program_usage_units())


def _unknown_command(word, sets):
    """
    The error for a command word no set claimed, suggesting the
    closest command from any of `sets`--the ones the first pass
    consulted, deepest first, the root last (Larry, 2026-09-24): a
    match from a set below the root says whose it is.
    """
    import difflib
    pool = {}
    for node in sets:
        for candidate in node._visible_table():
            pool.setdefault(candidate, node)
    matches = difflib.get_close_matches(word, list(pool), n=2)
    def spell(match):
        node = pool[match]
        text = quoted(match, 'command')
        if node is not node.root:
            text += f" of {quoted(node._prog(), 'command')}"
        return text
    if not matches:
        hint = ''
    elif len(matches) == 1:
        hint = f" (did you mean {spell(matches[0])}?)"
    else:
        hint = f" (did you mean {spell(matches[0])} or {spell(matches[1])}?)"
    return UsageError(f"unknown command {quoted(word, 'command')}{hint}")


def _overview_trailer(node):
    """
    A UsageError trailer for a command set: the set's usage line, then
    one line pointing at its list of commands--what an unknown command
    earns (Larry, 2026-09-18, after hg: the list itself can scroll the
    error off the screen).  The pointer names the best way in: the
    `help` command, else `--help`, else `-h`, else nothing.
    """
    def trailer(file):
        text = _line_trailer(node, node._head_usage_units())(file)
        hint = node._help_hint()
        if hint:
            from big.markdown import parse
            from .presentation import message_markup, resolve_stylesheet
            sheet = resolve_stylesheet(node.stylesheet, file,
                                       node.plain_stylesheet)
            text += '\n' + sheet.render(message_markup(parse(hint)))
        return text
    return trailer


def _config_vet(plan, table_words, config, command_plan_for,
                strict=True):
    """
    Config's stage 1: resolve a section's keys against its plan
    (Larry, 2026-09-11: the config mirrors the CONVERTER tree as it
    mirrors the command tree--nested only, no flat keys).  At a level,
    a key names an option of that plan (by its config key), or a
    positional parameter whose converter is a group, whose value is
    then a mapping addressing THAT group's options, and so on down.
    Returns [(rule, raw value, path of steps to its owner, dotted
    path), ...]--the placements _config_apply makes and the required
    check consults.  Anything else refuses, naming what the key is (a
    config file is end-user input, so loudness is AppealDataError);
    strict=False (ruled 2026-08-29, Larry confirmed 2026-09-18: the
    rc-file-adaptation case)
    instead SKIPS every key that can't layer: take what's mine, ignore
    the rest.
    """
    from .frontend import Terminal
    from collections.abc import Mapping
    out = []

    def walk(plan, mapping, steps, path):
        options = {}
        for o in plan.options:
            options.setdefault(o.config_key, o)
        index = 0
        slots = {}
        for slot in plan.slots:
            here = None if (slot.repeat or index is None) else index
            if not slot.repeat and index is not None:
                index += 1
            if slot.repeat:
                index = None
            slots[slot.name] = (slot, here)
        for key, value in mapping.items():
            where = f'{path}.{key}' if path else key
            rule = options.get(key)
            if rule is not None:
                out.append((rule, value, steps, where))
                continue
            slot, here = slots.get(key, (None, None))
            if slot is not None and not isinstance(slot.child, Terminal):
                if not isinstance(value, Mapping):
                    if not strict:
                        continue
                    raise AppealDataError(
                        f"config: {_r(where)} is a converter group; its "
                        f"section must be a mapping, not {_r(value)}",
                        param=key)
                if here is None:
                    raise AppealConfigurationError(
                        f"config: {_r(where)} is a converter behind a `*args` "
                        f"slot; a mapping can't say which window")
                walk(slot.child, value, steps + (('slot', slot, here),), where)
                continue
            if not strict:
                continue
            if slot is not None:
                raise AppealDataError(
                    f"config: {_r(where)} is a positional argument; config "
                    f"supplies only options", param=key)
            # say where the key actually lives, if anywhere
            owner = _config_owner_of(plan, key)
            if owner is not None:
                raise AppealDataError(
                    f"config: {_r(key)} is an option of {_r(owner)}; put it "
                    f"in the {_r(owner)} section", param=key)
            for word in table_words:
                try:
                    p = command_plan_for(word)
                except Exception:
                    continue            # a command that can't build is no help
                if any(s.name == key for s in p.slots):
                    raise AppealDataError(
                        f"config: {_r(key)} is a positional argument "
                        f"of {_r(word)}; config supplies only options",
                        param=key)
                if any(o.config_key == key
                       for owner, o in p.all_options()):
                    raise AppealDataError(
                        f"config: {_r(key)} is an option of {_r(word)}; "
                        f"put it in the {_r(word)} section", param=key)
            raise AppealDataError(
                f"config: {_r(key)} isn't an option here", param=key)

    walk(plan, config, (), '')
    return out


def _config_owner_of(plan, key):
    """
    The dotted section a nested converter's option would live in
    (`g` for main(g: group)'s option), for the refusal of a flat key;
    None when no converter beneath declares it.
    """
    from .frontend import Terminal
    for slot in plan.slots:
        if isinstance(slot.child, Terminal):
            continue
        if any(o.config_key == key for o in slot.child.options):
            return slot.name
        deeper = _config_owner_of(slot.child, key)
        if deeper is not None:
            return f'{slot.name}.{deeper}'
    for o in plan.options:
        if o.child is not None:
            if any(i.config_key == key for i in o.child.options):
                return o.config_key
            deeper = _config_owner_of(o.child, key)
            if deeper is not None:
                return f'{o.config_key}.{deeper}'
    return None


def _config_apply(conv, table, plan, config, plan_for, strict=True):
    """
    Layer a config section onto a parsed converter: defaults < config <
    argv, atomic per option.  Keys are vetted (_config_vet), which
    also says where each value goes: the era's converter for its own
    options; the argv-built nested instance for a nested group's
    option; else the nearest owner argv never built--which collects
    every key aimed at it and is built ONCE, from one by-name mapping,
    by load's reader (Astra D01: rebuilt per key, each build discarded
    the last).  A value argv already set is never converted (Astra
    D02).  Nothing is re-serialized as a command line (Astra R02).  A
    false flag is ABSENT (the documented policy); conversion failures
    carry 'config:' provenance and name the key.
    """
    from .frontend import Nullary
    from .load import _option_value, _read_group, _read_bool
    pending = {}            # an owner argv never built -> its mapping
    for rule, raw, steps, where in _config_vet(plan, frozenset(table), config,
                                               plan_for, strict):
        name = rule.name
        try:
            holder = conv
            for k, (kind, node, index) in enumerate(steps):
                instance = holder.args[index]
                if isinstance(instance, Converter):
                    holder = instance               # argv built it: descend
                    continue
                # argv didn't build this level: this key joins the mapping
                # the owner is built from, by name, nested by the rest of
                # the path; defaults for everything else
                mapping = {name: raw}
                for _, later, _ in reversed(steps[k + 1:]):
                    mapping = {later.name: mapping}
                entry = pending.setdefault(
                    (id(holder), id(node)), (holder, node, index, {}))
                _merge_mapping(entry[3], mapping)
                break
            else:
                if name in holder.kwargs:
                    continue                        # argv wins, whole: the
                                                    # config value never converts
                if rule.is_flag:
                    if not _read_bool(raw, where):
                        continue                # false: absent, default stays
                    holder.kwargs[name] = rule.present
                elif isinstance(rule, Nullary):
                    if not _read_bool(raw, where):
                        continue
                    holder.kwargs[name] = rule.converters[0]()
                else:
                    holder.kwargs[name] = _option_value(rule, raw, where, strict)
        except (AppealDataError, ValueError, TypeError) as e:
            # the reader names the innermost parameter it blamed
            param = e.param if isinstance(e, AppealDataError) else None
            raise AppealDataError(f"config: {e}",
                                  param=param or name) from None
    for holder, node, index, mapping in pending.values():
        try:
            built = _read_group(node.child, mapping, node.name, strict)
        except (AppealDataError, ValueError, TypeError) as e:
            param = e.param if isinstance(e, AppealDataError) else None
            raise AppealDataError(f"config: {e}",
                                  param=param or node.name) from None
        holder.args[index] = built


def _merge_mapping(into, mapping):
    "Fold a nested by-name mapping into another, deepest keys included."
    for key, value in mapping.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            _merge_mapping(into[key], value)
        else:
            into[key] = value


def _whole_program():
    # the -h converter on a program with no commands: a flag whose
    # presence means the whole program; its docstring is the -h row
    "Print usage and documentation."
    return ''


def _is_class_command(obj):
    """
    A class, or a wrapped class (e.g. big's BoundInnerClass): the
    __wrapped__ convention is functools' and wrapt's, not any one
    library's.
    """
    return isinstance(obj, type) or isinstance(
        getattr(obj, '__wrapped__', None), type)


def _refuse_orphan_method(callable):
    """
    A registered command that looks like an undecorated class's
    method: first parameter self, dotted qualname, and no class
    claimed it.  Refuse by name--parsing a string into self helps
    nobody.
    """
    if _is_class_command(callable):
        return
    try:
        from .frontend import signature
        parameters = list(signature(callable).parameters)
    except (ValueError, TypeError):
        return
    qualname = getattr(callable, '__qualname__', '')
    if parameters and parameters[0] == 'self' and '.' in qualname:
        raise AppealConfigurationError(
            f"{escaped(qualname)}: first parameter is 'self' but no class "
            f"claims this command--did you forget to decorate the "
            f"class?")


class _Line:
    "One command line's parse in progress: the steps, and the state eras relay."
    __slots__ = ('words', 'steps', 'dashdash', 'bled', 'tried', 'path', 'popped')
    def __init__(self, argv):
        self.words = PushbackIterator(argv)     # the line's tokens, consumed
                                        # era by era: an era drains what's
                                        # left, and pushes back what it
                                        # declined; a node pushes back a
                                        # word it can't own, for its parent
        self.steps = []
        self.path = []                  # the command words dispatched, root
                                        # down: what a misplaced option's
                                        # placement is judged against
        self.dashdash = False           # `--` has been seen: by the era that
                                        # just ended, or where a command word
                                        # goes.  After it a dash token is a
                                        # word, not an option, and a second
                                        # `--` is a word nobody has (one `--`
                                        # before a command word, total)
        self.bled = None                # what an era sharing FORWARDS passes
                                        # into the next: (its option handlers,
                                        # whether it saw `--`); None when the
                                        # last era shared nothing (era-scoped
                                        # `--`, Larry 2026-09-08: the next era
                                        # starts fresh unless bled into)
        self.tried = {}                 # the last era's option strings (its own
        self.popped = []                # the sets that tried the current word
                                        # and passed it up (Larry, 2026-09-24:
                                        # the second pass suggests from every
                                        # set the first pass consulted)
                                        # and what bled into it): the scope a
                                        # mistyped option in command position
                                        # suggests from, wherever it surfaces


_RESTRICTIONS = (None, 'hidden', 'deprecated')


def _vet_restriction(restriction, where):
    if restriction not in _RESTRICTIONS:
        raise AppealConfigurationError(
            f"{where}: restriction= is None, 'hidden' or 'deprecated', "
            f"not {_r(restriction)}")


def _warn_deprecated_options(invoked):
    """
    Using a deprecated option warns (Larry, 2026-09-10): the engine
    kept every invocation as (the string typed, the binding it
    selected), and the binding carries its OptionRule--so a shared
    option invoked in a neighbouring era, or a spelling two scoped
    converters both declare, is judged by the rule that actually ran,
    never by scanning plans for the spelling (Astra D05).  One line
    per spelling, on stderr.
    """
    warned = set()
    for spelling, binding in invoked:
        rule = binding.rule
        if (rule is not None and rule.restriction == 'deprecated'
                and spelling not in warned):
            warned.add(spelling)
            print(f"warning: option {spelling!r} is deprecated",
                  file=_sys.stderr)


class _Step:
    """
    One unit of execution the parcel/scan pass listed: an era (a
    precommand's converter), a command, or a set's default command.
    execute() converts its
    records in token order and calls the converter; the holder's log
    and the class-as-app env are threaded through.
    """
    __slots__ = ('kind', 'node', 'cls', 'conv', 'proc', 'plan', 'config',
                 'immediate', 'word', 'callable', 'done')
    def __init__(self, kind, node, cls, conv, proc, plan=None, config=None,
                 immediate=False, word=None, callable=None):
        self.kind = kind
        self.node = node
        self.cls = cls
        self.conv = conv
        self.proc = proc
        self.plan = plan
        self.config = config
        self.immediate = immediate
        self.word = word
        self.callable = callable
        self.done = False

    def attach_usage(self, e):
        """
        A command's error wears its usage line (deepest-command-wins),
        and its references name the command's parameters--any
        AppealError's: a CommandError names them too, it just shows
        no usage.
        """
        if isinstance(e, AppealDataError) and e.usage is None:
            node = self.node
            e.usage = _line_trailer(
                node, node._children[self.word]._head_usage_units())
        e._resolve(self.cls.plan)

    def execute(self, holder, env):
        assert not self.done
        self.done = True
        node = self.node
        cls, conv = self.cls, self.conv
        plan = cls.plan
        if plan.binds is not None:              # a method/BIC command: self is
            conv.bound = env.get(plan.binds)    # its class's instance, built by
                                                # an earlier step
        _warn_deprecated_options(self.proc.invoked)
        if self.kind == 'era':
            try:
                if self.config:
                    # a BOUND config mapping: argv parsed already; merge config
                    # for options argv didn't set, THEN invoke (argv wins, whole)
                    _config_apply(conv, node._table(), self.plan,
                                  self.config[0], node._plan_of, self.config[1])
                self.proc.resolve()             # the merged era's records
                result = conv()
            except AppealError as e:
                if isinstance(e, AppealDataError) and e.usage is None:
                    e.usage = _global_trailer(node)     # outside any command's
                e._resolve(self.plan)                   # era: global usage
                raise
            if plan.constructs is not None:     # a global class-as-app: its
                env[plan.constructs] = result   # methods bind to this
            holder.instances.append(            # eras log (None,
                (None, result                   #  instance-or-None)
                 if plan.constructs is not None else None))
            return result
        if self.kind == 'default':
            # a set's default handler answers a line that stopped at the
            # set: a usage error it raises wears the set's page--the
            # command summary at the root, the command's page (its
            # subcommands listed) below (Larry's rule, 2026-09-09)
            try:
                result = self.proc.execute()
            except AppealError as e:
                if isinstance(e, AppealDataError) and e.usage is None:
                    e.usage = _overview_trailer(node)
                e._resolve(node.plan)
                raise
            holder.instances.append((None, None))
            return result
        if self.kind == 'help':
            # a command's help era (immediate): -h present prints the
            # command's page and exits; absent, nothing--and nothing logged
            return self.proc.execute()
        if node._children[self.word]._node_restriction == 'deprecated':
            print(f"warning: command {self.word!r} is deprecated",
                  file=_sys.stderr)
        try:
            if self.config:
                # the command's config section (Larry, 2026-09-10): argv
                # parsed already; merge for options argv didn't set
                child = node._children[self.word]
                _config_apply(conv, child._table(), plan,
                              self.config[0], child._plan_of, self.config[1])
            result = self.proc.execute()
        except AppealError as e:
            self.attach_usage(e)
            raise
        if plan.constructs is not None:         # a class command: stash instance
            env[plan.constructs] = result
        instance = result if _is_class_command(self.callable) else None
        holder.instances.append((holder._command_for(self.word), instance))
        return result


class Processor:
    """
    One execution of one command line--the object app.process() hands
    back (like a subprocess.Popen: not reusable, it represents a run).
    Construct it with the app and call it with an argv to run the line
    (streaming: parse, convert, and dispatch left to right); afterward
    it carries the outcome.  app.process() is the shortcut that builds
    one, calls it, and returns it.

    result is the invoked command's return value.  instances is the
    run's execution log, appended mechanically in execution order: one
    (command, instance) pair per command run.  command is the
    registered callable--None for the global command--and instance is
    the object it constructed (None for a plain function command; the
    built instance for a class-based one).
    """
    def __init__(self, app):
        self.app = app
        self.result = None
        self.instances = []

    def __call__(self, args):
        argv = list(args)
        if not self.app.root._lazy:         # eager: build every command's plan
            self.app._compile_all()         # up front (once) so config errors
                                            # surface at startup, not on invoke
        # Larry's three passes (2026-09-07).  PARCEL+SCAN: _run_node walks
        # the whole line, parceling each era onto its converters and
        # checking structure--running NO user code--and lists the steps to
        # execute.  A structural problem anywhere ends the parcel: it's
        # NOTED, not raised yet.  Then the IMMEDIATE eras that scanned
        # clean (the metadata precommand: -h/--version) execute--they
        # outrank a problem later on the line.  Then the problem, if any,
        # is raised; else EXECUTE the rest left to right, converting each
        # step's records in token order as it runs (a later conversion
        # error doesn't un-run an earlier command; [[streaming-dispatch]]).
        line = _Line(list(argv))
        steps = line.steps
        problem = None
        try:
            self.app._run_node(line, top=True)
        except AppealDataError as e:
            problem = e
        env = {}                            # class-as-app instance store
        self.result = None
        for step in steps:                  # the immediate eras, wherever
            if not step.immediate:          # they sit (a command's help era
                continue                    # follows waiting eras), in order
            self.result = step.execute(self, env)
            if _halts(self.result):         # an immediate era halted: done
                return self.result
        if problem is not None:
            raise problem
        for step in steps:
            if step.immediate:
                continue                    # already ran
            self.result = step.execute(self, env)
            if _halts(self.result):
                break
        return self.result

    def __repr__(self):
        return (f'<Processor result={self.result!r} '
                f'({len(self.instances)} commands run)>')

    def _command_for(self, word):
        """
        The registered callable behind a word, for the instances
        log (None: the global).  A bare word naming DIFFERENT
        callables under different parents is ambiguous from here
        (the log doesn't carry their parent), so it answers None
        rather than guess wrong.
        """
        if word is None:
            return None
        command = self.app._table().get(word)
        if command is not None:
            return command
        matches = {id(fn): fn for name, node in self.app._iter_nodes()
                   for fn in (node._command_callable(),)
                   if name == word and fn is not None and node.parent is not self.app}
        if len(matches) == 1:
            (fn,) = matches.values()
            return fn
        return None

def default_command_mappings(node):
    """
    The stock per-command mappings (Larry's design, 2026-09-10): a
    command's help era maps -h and --help, minus what the command
    claims itself.  @app.command(default_mappings=) takes a function
    of the node like this one--yours may call node.map_help_options
    with other strings--or None for no per-command help.  `tool build
    -h` prints build's page and exits; a command with subcommands
    lists them (`tool db -h`), and `tool db stop -h` is stop's page--
    the path is the topic, so the option takes no oparg.
    """
    node.map_help_options()


def default_global_mappings(app):
    """
    The stock program-level mappings (Larry's design, 2026-09-10,
    replacing the factory-and-menu of 2026-07-25): -h/--help and
    --version before any command word, and the help and version
    commands--each applied at finalize only where it fits (version
    only when the app has a version string, the commands only when
    the program has commands) and only where nothing of yours is
    already there.  Appeal(default_mappings=) takes a function of the
    app like this one: write your own calling the map_* methods you
    want, or pass None for no default mappings at all.  This is the
    whole body; copy and edit.
    """
    app.map_help_options()          # -h, --help
    app.map_version_options()       # --version
    app.map_version_command()       # version   (v1's listing order:
    app.map_help_command()          # help       version before help)


class Appeal:
    """
    The v2 API surface, matching v1's shape:

      * @app.command() functions are *subcommands*: the first
        operand on the line names one (literally--the function's
        name, no mangling), even when only one is registered.
      * @app.global_command() is the command with no name: its
        options and operands come before the command word.  With
        no @app.command()s at all, it owns the whole line--that's
        how you spell a program without subcommands.

    Decoration only records; the plans are built and compiled at
    first use (see "Laziness and late binding" in the grammar doc).
    """
    def __init__(self, name=None, *,
                 config=None,
                 default_mappings=default_global_mappings,
                 default_options=_DEFAULT_OPTIONS,
                 doc=None,
                 errors=None,
                 lazy=False,
                 margin=None,
                 plain_stylesheet=None,
                 repeat=False,
                 script=_sys.argv[0],
                 strict=True,
                 stylesheet=None,
                 version=None):
        from .frontend import Decorations
        self.name = name
        # the module that called Appeal(): its docstring is the program's
        # documentation when nothing outranks it (Larry, 2026-09-18).
        # Read off the calling frame, skipping Appeal's own frames (a
        # subclass's __init__, a node's construction); ~40ns
        frame = _sys._getframe(1)
        while frame is not None and frame.f_globals.get('__name__') == __name__:
            frame = frame.f_back
        self._module = frame.f_globals.get('__name__') if frame else None
        self._class_app = None      # the class given to @app.app()
        # config (Larry, 2026-09-10): ONE mapping for the whole tree,
        # bound here and filled before main() (Appeal holds the same
        # object).  Its shape mirrors the command tree: at each level a
        # scalar feeds an option by parameter name (at the root,
        # whichever head era owns it), and a mapping under a command
        # word is that command's section, nesting all the way down.
        # Options only, never positionals.  strict: an unknown key is
        # a loud error; False takes what layers and ignores the rest
        # (an rc file that also holds keys for a newer version).
        self.config = config
        self.strict = strict
        # the command tree (v1's model, restored 2026-07-18 by
        # Larry's ruling): a tree of Appeal instances, one per
        # command word, linked by .parent.  A node's _impl is its
        # command function--for a node with children, that
        # function is the global command of its own little set.
        # The flat views (_commands, _subs, ...) are read-only,
        # derived from this tree.
        self.parent = None        # set by _child(): the node's parent
        self._children = {}       # command word -> child Appeal
        self._topics = {}         # help topic name -> its Markdown (the
                                  # root's; Larry, 2026-09-19, after hg)
        self._anonymous = []      # app.command() nodes not yet named by a
                                  # body (Larry, 2026-09-18); refused at
                                  # finalize if still nameless
        self._impl = None         # this node's command function
        self._precommands = []    # ordered precommand eras (the head; _impl
                                  # tracks the primary until dispatch runs them all)
        self._precommand_explicit = set()  # ids given an explicit index=
        self._precommand_flags = {}        # id(callable) -> (share,
                                           #   immediate), the era flags
                                           # given to subcommand(), applied
                                           # when the path resolves
                                           # mapping (filled by the user later)
        self._node_default = None # this node's default command
        self._node_default_valid = True   # @default(valid=): a line stopping
                                          # here is a valid way to run the program
        self._node_repeat = False # this node's set cycles
        self._node_restriction = None   # 'hidden' / 'deprecated' (Larry,
                                        # 2026-09-10): command(restriction=)
        self._help_strings = None       # a command node's help-era strings,
                                        # once map_help_options ran on it
        self._mapping_requests = []     # the root's map_* calls, applied at
                                        # finalize in order, where they fit
        self._requested_params = set()  # precommand parameters a request
                                        # mapped (a later request may remap
                                        # them; the user's are untouchable)
        self._node_share = False  # this command's options are shared FORWARDS
        self._command_mappings = default_command_mappings  # the help era's policy
        # whether Appeal supplies automatic help (v1's knob): the
        # per-command -h/--help option AND, for a program with
        # commands, the `help` command.  help=False suppresses all
        # of it--the program answers -h/--help only if it declares
        # them itself.  (A command that defines its own help still
        # wins even when help=True; this is the blanket off switch.)
        # the v1 help= knob is dead (ruled 2026-07-25; Larry confirmed
        # 2026-09-17): default_mappings is the policy switch.  Want the
        # stock mappings minus one?  Write the ones you want by hand:
        # there's no un-mapping API yet (a wrapper that calls
        # default_global_mappings and then unmaps is the API we haven't
        # designed).
        self._help_enabled = default_mappings is not None
        # eager plan compilation (Larry, 2026-08-24): unless lazy, the first
        # process()/main() builds every command's plan across the tree, so a
        # ConfigurationError anywhere surfaces at startup rather than only when
        # that command happens to be invoked.  _compiled_all guards the once.
        self._lazy = lazy
        self._compiled_all = False
        # the option-string policy (v1's knob, restored): a callable
        # (name, annotation, default) -> list of option strings, run
        # at build time on every automatically-mapped keyword-only
        # parameter.  The stock policy adds a long and a short;
        # default_long_option drops the short, default_short_option
        # drops the long, or supply your own.  Its output--the
        # strings--are computed at build time.
        if default_options is _DEFAULT_OPTIONS:
            # not supplied -> the stock policy (lazy: importing build
            # is deferred until an Appeal is actually constructed)
            from .frontend import default_options as default_options
        if default_options is not None and not callable(default_options):
            raise AppealConfigurationError(
                f"default_options must be callable or None, "
                f"not {_r(default_options)}")
        self.default_options = default_options
        # the program-level defaults pass (Larry's design,
        # 2026-07-19): default_mappings(app) runs ONCE, at first
        # compile, after all registration--the stock policy maps
        # the `help` and `version` commands and the precommand's
        # -V/--version, each only if not already mapped.  None:
        # no default semantics at all.  Rhymes with
        # default_options: that one derives a parameter's strings,
        # this one decides the program's default mappings.
        if default_mappings is not None and not callable(default_mappings):
            raise AppealConfigurationError(
                f"default_mappings must be callable or None, "
                f"not {_r(default_mappings)}")
        self.default_mappings = default_mappings
        self._finalized = False
        self._precommand_options = {}   # param -> (strings...)
        self._precommand_overrides = {} # param -> (annotation, default) from
                                        # app.option(annotation=, default=)
        # EVERYTHING @app.option/@app.parameter expressed, keyed
        # by the decorated callable (ruled 2026-08-09, Larry confirmed
        # 2026-09-18: Appeal
        # never modifies objects the user owns--decoration writes
        # it down HERE and moves on).  One registry per tree.
        self._decorations = Decorations()
        # how an operand renders in usage lines and help tables is
        # the `argument_decoration` stylesheet transform (host ->
        # <HOST>), not a constructor knob--restyle it there.
        # argv[0], captured HERE at the outer edge (its default is
        # read once, when this module is imported) rather than
        # sniffed from sys.argv deep in the machinery--so the
        # program name is a controllable input, not ambient state.
        # _prog() derives the displayed name from its basename;
        # name=, if given, overrides it outright.
        self.script = script
        # the file object main() prints error messages to,
        # default sys.stderr (the POSIX diagnostic convention, so
        # pipelines reading this program's stdout stay clean;
        # sys.stdout is v1's behavior).  Like print(file=None),
        # None resolves at error time.  Requested help always
        # prints to stdout.
        if errors is not None and not hasattr(errors, 'write'):
            raise AppealConfigurationError(
                f"errors= must be a writable file object "
                f"(sys.stderr, sys.stdout, ...), not {_r(errors)}")
        self.errors = errors
        # cycling is PER NODE (ruled 2026-08-22; Larry confirmed
        # 2026-09-17): `repeat` on a node means its
        # own set may cycle -- run more than one command from it.  The root's
        # set is the top-level commands; a command's set is its subcommands.
        # Not inherited: each node's repeat governs only its own set.  The root
        # seeds its _node_repeat from the program-level repeat= here.
        self.repeat = repeat
        self._node_repeat = repeat
        # the pair (Larry, 2026-09-12): stylesheet paints a stream that
        # wants color, plain_stylesheet one that doesn't; None is the
        # stock composition for that slot, a sheet is used VERBATIM in
        # it, stylesheet=False is never any color.  The environment
        # always wins (resolve_stylesheet via can_colorize).
        self.stylesheet = stylesheet
        self.plain_stylesheet = plain_stylesheet
        self.version = version
        # the program's documentation, tier 1 of four (Larry,
        # 2026-09-18): doc= beats the @app.app() class's docstring
        # beats the constructing module's docstring beats nothing
        self.doc = doc
        # the help formatter's knob (v1's, wired 2026-07-09):
        # margin is the wrap width.  None (the default) measures: a
        # tty gets its real width, a non-tty (pipe/capture) gets 79,
        # so redirected output is stable.  A positive int wraps at
        # exactly that width, tty or not.  (indent= died unshipped
        # with the Markdown pivot, 2026-08-06: big's renderer owns
        # the definition-list layout.)
        if margin is not None and (not isinstance(margin, int)
                                   or margin <= 0):
            raise AppealConfigurationError(
                f"margin must be None or a positive int, not {_r(margin)}")
        self.margin = margin
        # the help template: ONE string, six {sections}, its headings
        # Markdown, yours to replace.  Loaded lazily (it lives in render, which
        # pulls big/markdown) so a successful dispatch never imports render.
        self._templates = None
        # NO lock (ruled 2026-08-22; Larry confirmed 2026-09-17): builds are idempotent and cache installs
        # are atomic (setdefault / attribute assignment), so racing first-parses
        # each build and one install wins -- see _init_caches.
        self._method_owner = {}   # id(callable) -> owning class's env key
        self._init_caches()

    @property
    def templates(self):
        "The help template; loaded from render lazily (off the fast path)."
        if self._templates is None:
            from .presentation import default_template
            self._templates = default_template
        return self._templates

    @templates.setter
    def templates(self, value):
        self._templates = value

    def _init_caches(self):
        # lock-free lazy caches (ruled 2026-08-22, Larry confirmed 2026-09-17: no Lock).  Builds are
        # idempotent (same callable -> equivalent artifact), and dict.setdefault
        # / attribute assignment are atomic (GIL, and PEP 703 free-threaded), so
        # racing first-parses each build and one install wins -- the rest
        # harmlessly discard.  The dict caches are eager-{} so there's no
        # None-then-{} check-and-set to race.
        self._plans = {}          # {id(node): Plan}, filled per word
        self._global_plan = None  # scalar
        self._era_plans = None    # the head eras' plans, built once (the
                                  # compiled class lives on each plan)

    def _invalidate(self):
        # registration under a node changes every ancestor's
        # compiled artifacts (they embed the descendants); a
        # node's own descendants embed nothing of it, so down
        # the tree nothing staling
        node = self
        while node is not None:
            node._plans = {}
            node._global_plan = None
            node._era_plans = None
            node = node.parent

    # ------------------------------------------------------------
    # the command tree: registration
    # ------------------------------------------------------------

    def _refuse_topic_word(self, word):
        """
        A command word on the root can't be a help topic's name, and
        the refusal comes at the second declaration whichever came
        first (Larry, 2026-09-19): here when the command is second,
        in topic() when the topic is.
        """
        if self is self.root and word in self._topics:
            raise AppealConfigurationError(
                f"help topic {_r(word)} is also a command word")

    def _child(self, word):
        "Fetch-or-create the child Appeal for a command word."
        node = self._children.get(word)
        if node is None:
            self._refuse_topic_word(word)
            node = self._new_node(word)
            self._children[word] = node
            self._invalidate()
        return node

    def _new_node(self, word):
        """
        A child Appeal for a command word--or for none yet, when
        app.command() was called without one (Larry, 2026-09-18): an
        anonymous node, named by the function that bodies it.  A
        subcommand node is a full Appeal; the program knobs are the
        root's, copied as processed values.
        """
        node = Appeal(word)
        node.parent = self
        for attr in ('_help_enabled', 'default_options',
                     'default_mappings',
                     'script', 'errors', 'repeat', 'stylesheet',
                     'plain_stylesheet', 'margin', '_templates'):    # the BACKING field, not the
            setattr(node, attr, getattr(self, attr))  # `templates` property
                                                # -- copying the property would
                                                # force render's lazy import
        node.version = None
        node._finalized = True      # the ROOT runs the pass
        node._decorations = self.root._decorations
        node._method_owner = self._method_owner
        return node

    def __call__(self, callable):
        """
        Calling an Appeal node with a callable sets the node's
        command function (v1): `@app.command('sync-all')`
        decorates through here, so the command word is the node's
        name and the function's own name is ignored.  An anonymous
        node (app.command() with no word) takes its word from the
        function here, and joins its parent's table (Larry,
        2026-09-18).  On the root it sets the global command.
        Decorating again replaces.
        """
        parent = self.parent
        if parent is not None and self.name is None:
            word = parent._command_word(None, callable)
            parent._anonymous.remove(self)
            existing = parent._children.get(word)
            if existing is not None:
                # the word is already a node (app.command('db') came
                # first): a bare anonymous node--@app.command() on the
                # function, nothing hung on it--bodies THAT node, the
                # knobs it was given landing there; one that already
                # carries subcommands or a default is a second node for
                # one word, refused
                if self._children or self._node_default is not None:
                    raise AppealConfigurationError(
                        f"command {_r(word)} already exists under "
                        f"{_r(parent._prog())}; use app.command({_r(word)}) "
                        f"to reach it")
                existing._node_repeat = existing._node_repeat or self._node_repeat
                existing._node_share = existing._node_share or self._node_share
                if self._command_mappings is not default_command_mappings:
                    existing._command_mappings = self._command_mappings
                if self._node_restriction is not None:
                    existing._node_restriction = self._node_restriction
                return existing(callable)
            parent._refuse_topic_word(word)
            self.name = word
            parent._children[word] = self
            parent._invalidate()
        self._impl = callable
        self._invalidate()
        return callable

    @property
    def root(self):
        "The tree's root Appeal--the program."
        node = self
        while node.parent is not None:
            node = node.parent
        return node

    # ------------------------------------------------------------
    # the public introspection API (Larry's design, 2026-07-19):
    # queryable by default_mappings callbacks and anyone else
    # ------------------------------------------------------------

    @property
    def commands(self):
        """
        Read-only mapping: command word -> the child Appeal node,
        in definition order.  The node IS the configuration
        object: .callable is its function, .commands its
        subcommands, .options its option table, .plan its Plan.
        """
        import types as _types
        return _types.MappingProxyType(self._children)

    @property
    def callable(self):
        """
        This node's command function (spelled like plan.callable
        one layer down; ruled 2026-07-25, Larry confirmed 2026-09-17).
        On the root, the
        global command; on a child, the function bound to its
        word.  None if never bound.
        """
        return self._impl

    @property
    def options(self):
        """
        Read-only mapping: option string -> the OptionRule that
        owns it, declaration order, converters' nested options
        included.  On the root: every string mapped in the
        precommand+global era.  Compiles what it needs, lazily,
        like .plan.
        """
        import types as _types
        table = {}
        plan = None
        if self._impl is not None:
            plan = self.plan
        if plan is not None:
            for owner, o in plan.all_options():
                for s in o.strings:
                    table.setdefault(s, o)
        for param, strings in self.root._precommand_options.items():
            for s in strings:
                table.setdefault(s, None)
        return _types.MappingProxyType(table)

    @property
    def plan(self):
        """
        This node's Plan (Larry, 2026-09-18, one spelling): the root's
        is the global plan--the head--and a command's is the command's:
        `app.plan`, `app.command('db').plan`, `app.command('db')
        .command('start').plan`.  Built at first request.
        """
        self.root._finalize()
        if self.parent is None:
            return self.global_plan
        return self.root._plan_for_node(self, self.name)

    def _finalize(self):
        """
        Run the root's default_mappings pass exactly once, at
        first compile--whatever triggered it.  It never re-runs;
        mappings changed afterward are the changer's business.
        """
        root = self.root
        if root._finalized:
            return
        root._finalized = True      # first: registrations inside
                                    # must not recurse
        if root.default_mappings is not None:
            root.default_mappings(root)
        root._apply_mapping_requests()
        # help is on iff something actually mapped it (an option on the
        # precommand, or a help command)
        root._help_enabled = bool(root._precommand_options.get('help')
                                  or 'help' in root._children)
        root._derive_method_owners()
        root._refuse_bodyless_parents()
        root._vet_topics()

    def _vet_topics(self):
        """
        Topics need a command set to be reached through (a bare
        program has no `help` command, and its -h takes no subject).
        (A topic sharing a command's word was refused when the second
        of the two was declared.)
        """
        root = self.root
        assert not root._topics.keys() & root._children.keys()  # refused at declaration
        if root._topics and not root._has_commands:
            raise AppealConfigurationError(
                "help topics need commands: a program with none has no "
                "help command, and its -h takes no topic")

    def _apply_mapping_requests(self):
        """
        Apply the root's map_* requests in call order, each only where
        it fits and only where nothing of the user's is already there
        (Larry, 2026-09-10): an option parameter the user declared on
        the precommand is theirs entirely; a string one of their own
        options took stays theirs; a command word already registered
        stays theirs.  Version mappings need a version string; the two
        commands need a program with commands.
        """
        for kind, value in self._mapping_requests:
            if kind in ('help_options', 'version_options'):
                name = kind[:-len('_options')]
                if name == 'version' and self.version is None:
                    continue
                if (name in self._precommand_options
                        and name not in self._requested_params):
                    continue                    # the user's parameter
                # strings the user's options hold, or another precommand
                # parameter does, stay theirs; a later request for the same
                # parameter replaces an earlier one's strings
                taken = {s for s, rule in self.options.items()
                         if rule is not None}
                taken.update(s for p, strings in self._precommand_options.items()
                             if p != name for s in strings)
                free = [o for o in value if o not in taken]
                if free:
                    self.option(name, *free)(self._metadata_precommand)
                    self._requested_params.add(name)
                continue
            if not self.commands or value in self.commands:
                continue
            if kind == 'help_command':
                self.command(value)(self.help)
                # help()'s usage=/summary=/doc= knobs are API, not
                # command-line surface: the zero-string option() is the
                # explicit unmap (Larry, 2026-08-05; confirmed 2026-09-17)
                self.option('usage')(self.help)
                self.option('summary')(self.help)
                self.option('doc')(self.help)
            elif self.version is not None:      # 'version_command'
                self.command(value)(self.print_version)

    def _request_mapping(self, kind, value):
        if self.parent is not None:
            raise AppealConfigurationError(
                f"{kind[:-len('_options')] if kind.endswith('_options') else kind}"
                f": only the program maps these, not the command "
                f"{_r(self._prog())}")
        self._mapping_requests.append((kind, value))
        self._invalidate()

    def map_help_options(self, *options):
        """
        Map the help option: -h and --help by default, or exactly the
        strings given.  On the program (the root), applied at finalize
        where it fits; on a command node, the strings its help era maps
        (minus what the command claims), in place of the node's
        default_mappings policy.
        """
        from .frontend import validate_option_string
        for o in options:
            validate_option_string(o)
        options = options or ('-h', '--help')
        if self.parent is not None:
            self._help_strings = options
            self._invalidate()
            return
        self._request_mapping('help_options', options)

    def map_version_options(self, *options):
        "Map the version option: --version by default, or exactly these."
        from .frontend import validate_option_string
        for o in options:
            validate_option_string(o)
        self._request_mapping('version_options', options or ('--version',))

    def map_help_command(self, command='help'):
        "Map the help command, for a program with commands."
        self._request_mapping('help_command', self._command_word(command))

    def map_version_command(self, command='version'):
        "Map the version command, for a program with commands and a version."
        self._request_mapping('version_command', self._command_word(command))

    def _refuse_bodyless_parents(self):
        """
        `db_command = app.command('db')` may be decorated with subcommands
        and a default before `db` itself is bodied--but by the time the
        program runs, it must be (Larry, 2026-09-09; the no-pure-
        dispatcher ruling of 2026-08-22: Appeal never synthesizes the
        parent).
        """
        for word, node in self._iter_nodes():
            if (node._impl is None
                    and (node._children or node._node_default is not None)):
                raise AppealConfigurationError(
                    f"command {_r(node._prog())} has subcommands or a default "
                    f"but no body: decorate a function with "
                    f"@app.command({_r(word)}) (Appeal never synthesizes one)")
        # an anonymous node never named: nothing on the line can reach
        # it, and nothing it was given can run
        for parent in (self,) + tuple(node for _, node in self._iter_nodes()):
            for node in parent._anonymous:
                raise AppealConfigurationError(
                    f"a command of {_r(parent._prog())} was made with "
                    f"app.command() but never given a body: decorate a "
                    f"function with it, which names it")

    def print_version(self):
        "Print the program's version."
        print(self.root.version)

    def _help_topic_page(self, words, suppress=frozenset()):
        """
        help(*words)'s command-page path.  One word names a direct
        command; several walk the tree from the root, `help db stop`.  A word that
        isn't a command where it stands refuses naming that place,
        with a suggestion from its table; the trailer is that set's
        overview.
        """
        root = self.root
        table = root._table()
        topic = words[0]
        from .presentation import help_margin, render_help_page
        if len(words) == 1:
            if topic == 'help':
                print('Print usage documentation on a specific subject.')
                return
            if topic in root._topics:
                # a help topic (Larry, 2026-09-19): its Markdown is the
                # page--no usage line, there is nothing to type
                from .presentation import topic_corpus
                print(render_help_page(
                    (), topic_corpus(topic, root._topics[topic]),
                    root.templates,
                    margin=help_margin(root.margin, _sys.stdout),
                    file=_sys.stdout, stylesheet=root.stylesheet,
                    plain_stylesheet=root.plain_stylesheet,
                    suppress=set(suppress) | {'usage'}).rstrip('\n'))
                return
            fn = table.get(topic)
            if getattr(fn, '__func__', None) is Appeal.print_version:
                # a stock command describes itself with its summary
                print(_inspect.getdoc(fn))
                return
            if topic not in table:
                kind = 'command or topic' if root._topics else 'command'
                known = [*root._visible_table(), *root._topics]
                err = UsageError(f"unknown {kind} {quoted(topic, 'command')}"
                                 f"{did_you_mean(topic, known, 'command')}")
                err.usage = _overview_trailer(root)     # the overview page
                raise err
            node = root._children[topic]
            parent = node.parent
        else:
            # a word path: each word must be a command of the set before it
            node = root
            for word in words:
                parent = node
                node_table = parent._table()
                if word not in node_table:
                    where = (f" of {quoted(parent._prog(), 'command')}"
                             if parent is not root else '')
                    err = UsageError(f"unknown command {quoted(word, 'command')}{where}"
                                     f"{did_you_mean(word, parent._visible_table(), 'command')}")
                    err.usage = _overview_trailer(parent)
                    raise err
                node = parent._children[word]
            topic = word
        # render the topic's page directly from plans (the one engine has no
        # baked-help compile step).  A topic that is itself a command SET shows
        # its subcommand listing (like `prog topic --help`); a leaf shows its
        # command page.
        if node is not None and node._table():
            from .presentation import summary as _summary, command_set_corpus
            node_table = node._table()
            entries = node._listing_entries()
            # add the auto `help` row unless the set already registers one
            corpus = command_set_corpus(
                node.global_plan, node._head_plans(), entries,
                doc=node._page_doc(), topics=node._page_topics())
            text = render_help_page(
                node._head_usage_units(),
                corpus, node.templates, margin=help_margin(node.margin, _sys.stdout),
                file=_sys.stdout, stylesheet=node.stylesheet,
                plain_stylesheet=node.plain_stylesheet,
                suppress=suppress,
                subcommands=node.parent is not None).rstrip('\n')
        else:
            from .presentation import page_corpus
            plan = root._plan_for_node(node, topic)
            text = render_help_page(
                node._head_usage_units(),
                page_corpus(plan, node._head_plans()),
                root.templates,
                margin=help_margin(root.margin, _sys.stdout),
                file=_sys.stdout, stylesheet=root.stylesheet,
                plain_stylesheet=root.plain_stylesheet,
                suppress=suppress).rstrip('\n')
        print(text)

    def _metadata_precommand(self, *, help=None, version=False):
        """
        The stage ahead of the global command: program metadata.
        Its options live in the precommand+global era and unmap at
        the first command word.  Absent from the grammar entirely
        when default_mappings mapped nothing to it.  Map options
        onto it the ordinary way:
        app.map_help_options('-h', '--help').
        """
        if version:
            self.print_version()
            _sys.exit(0)                    # explicitly: a success, not None
        if help is not None:                # '' is the bare page; a word
            self.help(*([help] if help else []))              # is one topic
            _sys.exit(0)

    def _command_callable(self):
        """
        This node's command function, or None for a word that was
        named but never bodied.  Never synthesized: a parent that was
        only ever chained through is refused at finalize (Larry's
        no-pure-dispatcher ruling, 2026-08-22).
        """
        return self._impl

    def _iter_set_nodes(self):
        "Every descendant, any depth, that parents a nested set."
        for word, node in self._iter_nodes():
            if node._children:
                yield word, node

    def _iter_nodes(self):
        "Every descendant, any depth, with the word that names it."
        for word, node in self._children.items():
            yield word, node
            yield from node._iter_nodes()

    # -- the flat views: read-only, derived from the tree

    @property
    def _has_commands(self):
        "Does this node have at least one command (a child with a body)?"
        return any(node._command_callable() is not None
                   for node in self._children.values())

    @property
    def _global(self):
        return self._impl

    @property
    def _default(self):
        """
        The handler for a line that stops at this node: the node's own
        (@node.default()), else the stock--at the root, the polite
        refusal (Larry, 2026-09-22, reversing 2026-09-09's orientation
        page: the command is required, so its absence is an error like
        any missing operand's); at a command, nothing (Larry,
        2026-09-18: a local decision, never a program-wide knob).
        """
        if self._node_default is not None:
            return self._node_default
        return self._require_command if self is self.root else run_nothing

    def _require_command(self):
        # the stock root default: a usage error, which the dispatch
        # boundary dresses in the overview trailer (the usage line and
        # the pointer at the command list)
        raise UsageError("no command specified")

    @staticmethod
    def _command_word(name, callable=None):
        """
        The command word for a registration: an explicit name verbatim, else
        the function name with underscores turned to dashes (upload_database
        -> upload-database, like git's format-patch/range-diff).  A command
        word can never start with a dash -- that's an option's shape -- so a
        leading dash, whether from name='--foo' or a function named _command
        (-> -command), is a configuration error.
        """
        word = name if name is not None else callable.__name__.replace('_', '-')
        if word.startswith('-'):
            raise AppealConfigurationError(
                f"a command name can't start with a dash: {_r(word)} "
                f"(commands are words, not options)")
        return word

    def command(self, name=None, *, repeat=False, share=False,
                default_mappings=_UNSET, restriction=None):
        """
        @app.command() registers a command under the callable's name with
        underscores turned to dashes (upload_database -> upload-database).
        app.command('db')
        returns the child Appeal for the word 'db', creating it
        if needed--the command tree is a tree of Appeal instances
        (v1).  Use the child as a decorator to set the command's
        function while saying the word out loud
        (`@app.command('sync-all')`: dashes welcome, the
        function's name is ignored), or keep going: `.command()`
        attaches subcommands (the parent runs first, like a
        global command of its own little set),
        `.default()` picks what runs when the line stops at the
        parent--and every other Appeal method is there,
        because the child IS an Appeal.  repeat=True makes the
        node's set cycle: after a subcommand's arguments, the
        next token may name another one.  default_mappings= is the
        command's help-era policy (Larry, 2026-09-08; a function of
        the node since 2026-09-10): the stock default_command_mappings
        maps -h/--help onto the command when it hasn't claimed them;
        None turns the command's help off.
        """
        _vet_restriction(restriction, 'command()')
        if name is not None:
            # the node comes back--decorator AND chaining handle
            if not isinstance(name, str):
                raise AppealConfigurationError(
                    f"command(): the command word must be a "
                    f"string, not {_r(name)}")
            node = self._child(self._command_word(name))
            if repeat and not node._node_repeat:
                node._node_repeat = True
                self._invalidate()
            if share and not node._node_share:
                node._node_share = True
                self._invalidate()
            if default_mappings is not _UNSET:
                node._command_mappings = default_mappings
                self._invalidate()
            if restriction is not None:
                node._node_restriction = restriction
                self._invalidate()
            return node
        # no word: an anonymous node, named by the function that bodies
        # it (Larry, 2026-09-18)--so `@app.command()` on a function is
        # this node called with it, and `stash = app.command()` is a
        # node to hang subcommands and a default on before OR after
        node = self._new_node(None)
        node._node_repeat = repeat
        node._node_share = share
        if default_mappings is not _UNSET:
            node._command_mappings = default_mappings
        node._node_restriction = restriction
        self._anonymous.append(node)
        return node

    def topic(self, name, doc):
        """
        Add a help topic: `help NAME` (and `-h NAME`) prints DOC, and
        the program's overview lists it under Topics.  A topic is
        documentation that isn't a command--hg's `hg help revisions`.

        NAME is a word matching [a-z][a-z0-9-]*, and can't also be a
        command word.  DOC is Markdown, dedented like a docstring:
        its first paragraph is the summary shown in the listing, the
        rest is the page.  Naming a topic again replaces it.
        """
        # the name is checked without `re`: importing it costs the
        # success path ~3 ms (the 2026-09-25 benchmark caught the
        # module-level import; Appeal's core stays stdlib-light)
        if not (name and name[0].isascii() and name[0].islower()
                and all(c.isascii() and (c.islower() or c.isdigit() or c == '-')
                        for c in name)):
            raise AppealConfigurationError(
                f"help topic {_r(name)}: a topic's name is lowercase "
                f"letters, digits, and dashes, starting with a letter")
        root = self.root
        if name in root._children:
            raise AppealConfigurationError(
                f"help topic {_r(name)} is also a command word")
        root._topics[name] = doc

    def _page_topics(self):
        """
        The help topics an overview lists: the program's, at the root;
        a subcommand set's overview lists none.
        """
        return self._topics if self is self.root else {}

    def _visible_table(self):
        "The command table without the hidden words (Larry, 2026-09-10)."
        return {w: c for w, c in self._table().items()
                if self._children[w]._node_restriction != 'hidden'}

    def _visible_plans(self):
        "Every visible command's Plan (schema and completion read these)."
        return {word: self._children[word].plan for word in self._visible_table()}

    def _listing_entries(self):
        """
        The command listing's (word, summary) rows, the summary as
        blocks--the command's merged one, so its references render
        (Larry, 2026-09-19)--for the visible words, a deprecated one's
        summary saying so.
        """
        from .presentation import has_references, merge_docs, scan_docstring
        from big.markdown import Paragraph, Text
        rows = []
        for word, child in self._children.items():
            if word not in self._visible_table():
                continue
            # the docstring's own summary, cheaply; a summary that
            # references a parameter needs the command's plan to
            # render it, and only then is the plan built
            doc = _inspect.getdoc(child._command_callable()) or ''
            blocks = list(scan_docstring(doc, word)['summary'])
            if has_references(blocks):
                blocks = list(merge_docs(child.plan)['summary'])
            if child._node_restriction == 'deprecated':
                if blocks:
                    blocks[0].children.append(Text(' (deprecated)'))
                else:
                    blocks = [Paragraph([Text('(deprecated)')])]
            rows.append((word, blocks))
        return rows

    def default(self, *, valid=True):
        """
        The command run when the line stops at this node--for the
        root, a line naming no command (replacing the stock one,
        which reports that no command was given); for a subcommand
        node (db_command = app.command('db'); @db_command.default()),
        a line ending at the parent (replacing the stock nothing).
        Called with the command words that reach the node, splatted--
        none at the root, 'db' under db--so `def show(*words):
        app.help(*words)` serves any node (Larry, 2026-09-18).  Never
        a string.

        valid (Larry, 2026-09-22) says whether a line that stops here
        is a valid way to run the program.  True: the command is
        optional--usage brackets it, `[<COMMAND>]`, and nothing before
        it is promoted to required on its account.  False: the handler
        is there to chide--usage shows `<COMMAND>` unbracketed, a
        required operand, so every optional operand before it is
        promoted.  The stock root default is valid=False; a
        subcommand set's stock nothing is valid=True.
        """
        def decorator(callable):
            # vetted here, at decoration, for a function or a lambda:
            # its positionals must take the node's words.  A function
            # defined in a class body is a method-to-be, whose self
            # isn't an argument, and a class's __init__ may bind an
            # outer instance: those are vetted when the plan builds,
            # which knows the owner.
            if not _defined_in_class(callable):
                _vet_default(callable, self._words())
            self._node_default = callable
            self._node_default_valid = valid
            self._invalidate()
            return callable
        return decorator
    default_command = default           # the old spelling (deprecated)

    @property
    def _default_valid(self):
        """
        Is a line that stops at this node a valid way to run the
        program?  The handler's word (@default(valid=)); the stock
        root handler says no, a set's stock nothing says yes.
        """
        if self._node_default is not None:
            return self._node_default_valid
        return self is not self.root

    def precommand(self, *, index=-1, share=False, immediate=False):
        """
        Register a precommand era.  A class here is class-as-app (its __init__
        is the era's grammar; its methods/inner classes bind to the instance).
        REPEATABLE (Larry, 2026-08-21): each call inserts an era; index -1
        appends, 0 heads, they run front-to-back before the commands.

        Config is the program's one mapping, Appeal(config=): its root
        scalars feed the head eras' options (Larry, 2026-09-10,
        replacing the per-precommand config= of 2026-08-25).

        The era flags (Larry's design, 2026-09-08).  Each precommand is
        an era of its own, and the precommand eras share their options
        with each other: every precommand's options are recognized in
        the precommand eras before and after it, so `foo -q --version`
        and `foo --b-opt aval` both work whichever precommand owns
        which string--and none of them reach the first command.  That
        is share=False, the default (PRECOMMAND on the era).
        share=True shares the era's options FORWARDS as well--into the
        first command's eras (and, via a command's own share=True, on
        through it).  immediate=True: the era executes before the line
        is judged--how -h/--help/--version outrank a malformed line.
        Appeal's own metadata precommand is immediate=True.
        """
        if self.parent is not None:
            # it would even work--a node's body is the first precommand of
            # its own little set, and more could follow it--but it's daffy
            # from the user's side (Larry, 2026-09-09).  In the back pocket.
            raise AppealConfigurationError(
                f"precommand(): only the program has precommands, not the "
                f"command {_r(self._prog())}")
        if not isinstance(share, bool):
            raise AppealConfigurationError(
                f"precommand(): share= is True or False, not {_r(share)}")
        def decorator(callable):
            if index == -1:
                self._precommands.append(callable)
            else:
                self._precommands.insert(index, callable)
                self._precommand_explicit.add(id(callable))
            self._precommand_flags[id(callable)] = (
                True if share else PRECOMMAND, immediate)
            self._impl = self._precommands[-1]
            self._invalidate()
            return callable
        return decorator
    global_command = precommand         # transitional alias for the old name

    def app(self):
        """
        Register a class as the program (Larry, 2026-09-18: the
        spelling for class-as-app).  The class's __init__ is the head
        era's grammar; its @app.command() methods are the commands, its
        nested classes subcommand nodes; and its docstring is the
        program's documentation, outranked only by Appeal(doc=).
        Under the covers, a precommand.  One class per program.
        """
        def decorator(cls):
            if not isinstance(cls, type):
                raise AppealConfigurationError(
                    f"app(): a class, not {_r(cls)}--a function is a "
                    f"precommand: @app.precommand()")
            if self._class_app is not None:
                raise AppealConfigurationError(
                    f"app(): the program is already the class "
                    f"{_r(self._class_app.__name__)}")
            self._class_app = cls
            return self.precommand()(cls)
        return decorator

    def _node_at(self, path):
        "The node at a word path (a sequence of command words)."
        node = self.root
        for word in path:
            node = node._children[word]
        return node

    def _derive_method_owners(self):
        """
        Membership derivation (ruled 2026-08-10, Larry confirmed
        2026-09-18): a registered
        command function found--by IDENTITY--in the __dict__ of a
        mounted class is that class's method command; self binds
        to the instance constructed at the class's mount.  Not
        signature-sniffing: two explicit declarations (the class
        mounted, the function registered) plus membership,
        deterministically combined.  Enforces SAME-WORLD (Larry's
        formulation, 2026-08-10): a method is either (a) a
        top-level command, its class being the GLOBAL command, or
        (b) a direct subcommand of its class's own mount, the
        class being a command (or subcommand) itself.  Nowhere
        else--methods don't hang off each other.
        """
        owners = self._method_owner
        classes = []                    # (cls, mount node)
        seen = set()
        def own(fn, key):
            # one class per function (Larry, 2026-09-18): a function found
            # in two mounted classes has two possible selfs, so it's
            # refused by name rather than claimed by whichever came first
            prior = owners.get(id(fn))
            if prior is not None and prior != key:
                names = sorted(k.rsplit('.', 1)[-1] for k in (prior, key))
                raise AppealConfigurationError(
                    f"{_r(fn.__name__)} is a method of both {_r(names[0])} and "
                    f"{_r(names[1])}; a command function belongs to one class")
            owners[id(fn)] = key
        def add_class(fn, mount):
            # a class mounted in ANY slot (precommand era, command, default);
            # dedup so a class that is both _impl and a precommand counts once
            if (fn is not None and _is_class_command(fn)
                    and id(fn) not in seen):
                seen.add(id(fn))
                classes.append((fn, mount))
        add_class(self._impl, self)     # the global command (incl bare @app)
        def find(node):
            for pre in node._precommands:
                add_class(pre, node)    # a class precommand era
            add_class(node._node_default, node)
            for child in node._children.values():
                add_class(child._impl, child)
                find(child)
        find(self)
        for cls, mount in classes:
            target = getattr(cls, '__wrapped__', cls)
            members = {id(m) for m in target.__dict__.values()}
            key = cls.__qualname__
            def claim(node):
                for child in node._children.values():
                    fn = child._impl
                    # class members too: a nested (or bound
                    # inner) class found in the parent's dict
                    # constructs through the parent instance's
                    # attribute--BIC composes without Appeal
                    # knowing
                    if fn is not None and id(fn) in members:
                        own(fn, key)
                        # class members too: a nested class
                        # constructs from its owner's instance,
                        # which exists only at the owner's mount
                        if child.parent is not mount:
                            where = (child.parent.name
                                     or '<the top level>')
                            place = ('the top level'
                                     if mount is self else
                                     f"{key!r}'s own mount")
                            raise AppealConfigurationError(
                                f"{_r(fn.__name__)} is a method of "
                                f"{_r(key)}, but it's mounted under "
                                f"{_r(where)}; a method mounts only "
                                f"at {place} (the same-world "
                                f"rule)")
                    claim(child)
                # a node's DEFAULT command may itself be a method of the
                # class (same slot-agnostic membership as a command)
                dfn = node._node_default
                if dfn is not None and id(dfn) in members:
                    own(dfn, key)
                # a precommand ERA may also be a method/inner class of the
                # class (the class's own precommand isn't in its own __dict__,
                # so it never self-claims)
                for pre in node._precommands:
                    if pre is not None and id(pre) in members:
                        own(pre, key)
            claim(self)

    def option(self, name, *options, annotation=None,
               default=_UNSET, config=None, restriction=None, doc=None):
        """
        Additional decorator for @command functions: maps only the
        strings you specify for one keyword-only parameter,
        blowing away the default mappings (so naming just the long
        suppresses the auto short).  The option's grammar--
        converter, flag-ness--comes from the PARAMETER (ruled
        2026-07-25, arglet style): its annotation, else
        type(default), else str.  annotation=/default= override
        that when the option should genuinely differ from the
        parameter.  Stack several to accumulate strings; each call
        is its own rule.
        """
        # build's "not specified" marker is frontend.empty (the same singleton
        # build compares against); convert here at call time.
        from .frontend import empty
        _vet_restriction(restriction, 'option()')
        if default is _UNSET:
            default = empty
        if annotation is None:
            annotation = empty
        def decorator(callable):
            if (isinstance(callable, _MethodType)
                    and isinstance(callable.__self__, Appeal)
                    and callable.__func__
                        is type(callable.__self__)._metadata_precommand):
                # the bound precommand: Python mints a fresh bound
                # object per attribute access, so attribute-marking
                # can't stick--record in the app's own table
                if name not in ('version', 'help'):
                    raise AppealConfigurationError(
                        f"option: the precommand has no parameter "
                        f"{_r(name)} (only 'help' and 'version')")
                root = callable.__self__.root
                root._precommand_options[name] = tuple(options)
                root._precommand_overrides[name] = (annotation, default)
                root._invalidate()
                return callable
            if (isinstance(callable, _MethodType)
                    and isinstance(callable.__self__, Appeal)):
                # a bound app method registered as a command
                # (help's knobs, ruled 2026-08-05): bound methods
                # mint a fresh object per attribute access, but
                # they hash by (instance, function), so the
                # registry's key still finds them.  Cheap
                # validation off the code object (rule 2: no
                # inspect.signature at decoration time).
                code = callable.__func__.__code__
                named = code.co_argcount + code.co_kwonlyargcount
                if name not in code.co_varnames[1:named]:
                    raise AppealConfigurationError(
                        f"option: {escaped(callable.__func__.__name__)} has "
                        f"no parameter {_r(name)}")
                root = callable.__self__.root
                root._decorations.add_option(
                    callable, name, options,
                    annotation=annotation, default=default, config=config,
                    restriction=restriction)
                root._invalidate()
                return callable
            self.root._decorations.add_option(
                callable, name, options,
                annotation=annotation, default=default, config=config,
                restriction=restriction)
            if doc is not None:
                # the docstring this callable supplies for the converter
                # behind the option (Larry, 2026-09-12)
                self.root._decorations.add_doc(callable, name, doc)
            self._invalidate()
            return callable
        return decorator

    def complete(self, words, prefix=''):
        """
        Candidate completions for the partial word `prefix`, given
        the `words` already typed.  Shell integration scripts call
        this; an empty list means "no opinion" (operand values are
        the shell's business).
        """
        from .completion import completions, completions_set
        if not self._table():
            return completions(self.plan, words, prefix)
        return completions_set(self, words, prefix)

    def _overview_text(self, file, suppress=frozenset()):
        """
        The base help page rendered for `file` (color and width decided
        against it) and RETURNED, not printed--the command overview for
        a set, the --help page for a bare app.  help() prints it to
        stdout; an unknown command's trailer renders it to the error
        stream (see _overview_trailer).
        """
        from .presentation import (render_help_page, help_margin)
        table = self._table()
        if table:
            from .presentation import command_set_corpus
            entries = self._listing_entries()
            corpus = command_set_corpus(
                self.global_plan, self._head_plans(), entries,
                doc=self._page_doc(), topics=self._page_topics())
            return render_help_page(
                self._head_usage_units(),
                corpus, self.templates,
                margin=help_margin(self.margin, file),
                file=file, stylesheet=self.stylesheet,
                plain_stylesheet=self.plain_stylesheet,
                suppress=suppress,
                subcommands=self.parent is not None).rstrip('\n')
        from .presentation import (page_corpus, parse_docstring,
                                   plans_references, resolve_references)
        corpus = page_corpus(self.plan, self._head_plans())
        override = self.root.doc
        if override is not None:
            # tier 1 overrides a bare app's prose too; the
            # signature-bound sections stay with the command
            parsed = resolve_references(
                parse_docstring(override, '<program documentation>'),
                plans_references(self._head_plans(), '<program documentation>'),
                '<program documentation>')
            corpus['summary'] = parsed['summary']
            corpus['documentation'] = parsed['documentation']
        return render_help_page(
            self._head_usage_units(), corpus, self.templates,
            margin=help_margin(self.margin, file),
            file=file, stylesheet=self.stylesheet,
            plain_stylesheet=self.plain_stylesheet,
            suppress=suppress).rstrip('\n')

    def _program_usage_units(self):
        """
        The program's usage LINE markup--the trailer content for an
        era-level error (a bad program-wide option) and an unknown
        option: the command-set line for a set, the plan's usage for a
        bare app.
        """
        return self._head_usage_units()

    def help(self, *subject, usage=True, summary=True, doc=True):
        """
        Print usage documentation on a specific subject.

        A subject can be a command name or a topic.  With no subject,
        prints the program's overview: its usage line, its
        documentation, and its lists of commands and topics.  With a
        command's words, `help db stop`, prints that command's page:
        its usage line, its documentation, and its arguments and
        options.  With a topic's name, `help revisions`, prints that
        topic.
        """
        # (The docstring is the help command's own documentation: its
        # first paragraph is the listing row.)  This method IS the help
        # command, and -h/--help reach it through the precommand with
        # one word; subclass and override to customize every spelling
        # at once.  The knobs (Larry's design, 2026-08-05): usage=False
        # leaves out the usage line, summary=False the summary,
        # doc=False the prose and the arguments/options/commands
        # sections; they are API-only--default_mappings unmaps them.
        suppress = set()
        if not usage:
            suppress.add('usage')
        if not summary:
            suppress.add('summary')
        if not doc:
            suppress.update(('doc', 'arguments', 'options',
                             'commands'))
        suppress = frozenset(suppress)
        if subject:
            return self._help_topic_page(list(subject), suppress)
        print(self._overview_text(_sys.stdout, suppress))
        # returns None: help is a COMMAND implementation now
        # (ruled 2026-07-25; Larry confirmed 2026-09-17), and a command's return value is its
        # exit status--text would sys.exit(text).  Capture stdout
        # for the text.

    def documentation(self, format):
        """
        The program's documentation rendered in the named format--
        the grammar describing itself in one more dialect, like
        completion(shell).  Formats (ruled 2026-08-05; Larry confirmed
        2026-09-17): 'gfm'
        (GitHub-flavored Markdown: definition lists as
        inline-HTML <dl>, everything else GitHub renders
        natively), 'commonmark' (pure CommonMark: definition
        lists as bold term + blockquote, strikethrough stripped,
        alerts as bold-labelled blockquotes), 'troff' (a man(1)
        page).  Unknown formats refuse by name.  Returns the
        text; where it goes is the caller's business--there is
        deliberately NO command-line switch for this: wire it up
        yourself if you want one.
        """
        if format not in ('gfm', 'commonmark', 'troff'):
            raise AppealConfigurationError(
                f"documentation format {_r(format)} isn't supported "
                f"(only 'gfm', 'commonmark', and 'troff', for now)")
        from .presentation import (command_set_corpus, man_page,
                                   markdown_export, page_corpus)
        prog = self._prog()
        version = str(self.version) if self.version is not None else None
        table = self._table()
        if not table:
            # a bare app: the function is the program, and its page is
            # its own (doc= or the class's or module's docstring
            # outranking its prose, as everywhere)
            corpus = page_corpus(self.plan, self._head_plans())
            override = self._program_doc()
            if override is not None:
                from .presentation import parse_docstring
                parsed = parse_docstring(override, '<program documentation>')
                corpus['summary'] = parsed['summary']
                corpus['documentation'] = parsed['documentation']
            if format == 'troff':
                return man_page(prog, corpus, self._head_usage_markup(),
                                version=version)
            return markdown_export(prog, corpus, self._head_usage_markup(),
                                   format)
        entries = self._listing_entries()
        corpus = command_set_corpus(
            self.global_plan, self._head_plans(), entries,
            doc=self._page_doc(), listing=False,
            topics=self._page_topics())
        # a section per command at EVERY depth, in tree order, each
        # after its parent (Larry, 2026-09-19): the corpus its help
        # page renders--a set's listing, a leaf's tables--in the
        # dialect asked for
        pages = []
        def walk(node, words):
            # every visible command, the stock help and version included
            # (Larry, 2026-09-24: "they're valid commands, the
            # documentation documents valid commands"--reversing my
            # 2026-08-05 exclusion of them from the Markdown exports)
            for word in node._visible_table():
                child = node._children[word]
                path = words + (word,)
                if child._table():
                    page = command_set_corpus(
                        child.global_plan, child._head_plans(),
                        child._listing_entries(),
                        doc=child._page_doc(), topics=child._page_topics())
                else:
                    page = page_corpus(child.plan, child._head_plans())
                pages.append((' '.join(path), child._head_usage_markup(), page))
                walk(child, path)
        walk(self, ())
        from .presentation import topic_corpus
        topics = [(name, topic_corpus(name, doc))
                  for name, doc in self._topics.items()]
        if format == 'troff':
            return man_page(prog, corpus, self._head_usage_markup(),
                            command_pages=pages, version=version,
                            topics=topics)
        return markdown_export(prog, corpus, self._head_usage_markup(),
                               format, command_pages=pages, topics=topics)

    def schema(self, format, version):
        """
        The program's machine-readable schema.  Both parameters are
        required--name the format AND the version of it you can
        consume (they're plain strings):

            app.schema('appeal', '1.0')
            app.schema('mcp', '2024-11-05')

        'appeal' is the full description: every command's usage,
        operands, options with their spellings, arities, defaults,
        and docs--the machine-readable twin of --help, pairing with
        read_mapping().  Its version is Appeal's own (additions may
        not bump it; breaking changes will).

        'mcp' is standard JSON Schema (type/properties/required),
        one per command keyed by command word, the projection an MCP
        client validates tool arguments against; its versions are
        the MCP protocol's date-stamped revisions.  Lossy on
        purpose: JSON Schema can't spell option strings or arity
        windows--'appeal' is the lossless form.
        """
        from .schema import (_APPEAL_VERSIONS, _MCP_VERSIONS,
                             describe, describe_set, mcp_input_schema)
        table = self._table()
        if format == 'appeal':
            if version not in _APPEAL_VERSIONS:
                raise AppealConfigurationError(
                    f"schema(): unknown 'appeal' schema version "
                    f"{_r(version)}; this Appeal renders "
                    f"{', '.join(map(repr, _APPEAL_VERSIONS))}")
            if not table:
                return describe(self.plan)
            return describe_set(self)
        if format == 'mcp':
            if version not in _MCP_VERSIONS:
                raise AppealConfigurationError(
                    f"schema(): unknown 'mcp' schema version "
                    f"{_r(version)}; this Appeal renders "
                    f"{', '.join(map(repr, _MCP_VERSIONS))}")
            if not table:
                return {self._prog(): mcp_input_schema(self.plan)}
            return {word: mcp_input_schema(self._children[word].plan)
                    for word in table}
        raise AppealConfigurationError(
            f"schema(): unknown format {_r(format)}; the formats are "
            f"'appeal' and 'mcp'")

    def read_mapping(self, callable, mapping, *, strict=True):
        "v1's API: call `callable` with values pulled from `mapping`."
        from .load import read_mapping
        self._finalize()
        return read_mapping(callable, mapping, strict=strict)

    def read_iterable(self, callable, iterable, *, strict=True):
        "v1's API: call `callable` once per row; returns the results."
        from .load import read_iterable
        self._finalize()
        return read_iterable(callable, iterable, strict=strict)

    def read_csv(self, callable, reader, *, first_row_map=None, strict=True):
        "v1's API: read_iterable for csv.reader input (see read_csv)."
        from .load import read_csv
        self._finalize()
        return read_csv(callable, reader, first_row_map=first_row_map,
                        strict=strict)

    def unnested(self):
        """
        v1 compat marker: the decorated converter reads its keys
        from the enclosing mapping level.  v2 reads both the nested
        and flat spellings anyway, so this is a no-op.
        """
        def decorator(callable):
            return callable
        return decorator

    def argument(self, parameter_name, *, usage=None, doc=None):
        """
        Additional decorator for @command functions (and converters):
        usage= renames one parameter in usage lines and help tables--
        on an operand, the shown name; on an option, the metavar
        (`[-t|--times <COUNT>]`); reaches both, despite the name.
        doc= supplies the docstring for the converter behind the
        parameter, read exactly as that converter's own would be
        (Larry, 2026-09-12)--or, for a plain operand, its
        documentation.
        """
        if usage is None and doc is None:
            raise AppealConfigurationError(
                f"argument({_r(parameter_name)}): give usage= or doc=")
        def decorator(callable):
            if usage is not None:
                self.root._decorations.add_usage(callable,
                                                 parameter_name, usage)
            if doc is not None:
                self.root._decorations.add_doc(callable,
                                               parameter_name, doc)
            self._invalidate()
            return callable
        return decorator

    parameter = argument    # the older spelling, kept as an alias

    def app_class(self):
        """
        v1's class-based-commands API, as a compatibility layer
        over class-as-app: returns (app_class, command_method).
        Decorate the class with @app_class() and its methods with
        @command_method(); the class's __init__ is the global
        command, Appeal constructs the instance, and the methods
        late-bind to it--v1's documented contract, new machinery.
        """
        def app_class_decorator():
            def decorator(cls):
                self.precommand()(cls)
                return cls
            return decorator
        def command_method(name=None):
            # a method registers exactly like @app.command() in a
            # class body; adoption claims it when the class runs
            # through @app_class()
            return self.command(name)
        return app_class_decorator, command_method

    # ---- first use: build and compile, one command at a time ----
    #
    # Laziness extends *per command*: dispatching (or examining)
    # one command never builds the others.  A config error in
    # command B surfaces when B is first used, not before.

    def _table(self):
        "The {command word: callable} table.  Cheap: no inspection."
        self._finalize()
        # words are unique by construction (keys of self._children), so no
        # collision check is needed; a bodyless node contributes nothing
        table = {word: node._command_callable()
                 for word, node in self._children.items()
                 if node._command_callable() is not None}
        if self._global is not None and self._global.__name__ in table:
            raise AppealConfigurationError(
                f"the precommand {_r(self._global.__name__)} has the "
                f"same name as a command")
        if not table and self._global is None:
            raise AppealConfigurationError(
                "no commands: use @app.command() or @app.precommand()")
        return table

    def _build(self, callable, **kwargs):
        """
        build_plan() a top plan and stamp it with the app's help
        policy.  Every top plan the app renders funnels through here.
        """
        from .frontend import build_plan
        # the policy registers via the registrar-proxy's
        # app.option() (arglet style, Larry's design 2026-07-22);
        # build constructs the proxy around the real app
        plan = build_plan(callable,
                     default_options=self.root.default_options,
                     app=self.root,
                     decorations=self.root._decorations, **kwargs)
        plan.auto_help = self._help_enabled
        entry = self._decoration_entry()
        if entry is not None:
            _stamp_decoration(plan, entry)
        return plan

    def _decoration_entry(self):
        """
        The operand-placeholder SHAPE this app renders (ruled Larry,
        2026-09-03: the argument_decoration stylesheet entry is
        tweakable--"it's in the stylesheet precisely so users can
        tweak it").  An explicitly-given sheet's entry wins; the
        stock compositions (None, and stylesheet=False) keep the
        stock <NAME>.  The shape bakes into layout at build time and
        must not vary per stream, so when BOTH sheets are given they
        must agree on it.
        """
        entries = []
        for sheet in (self.stylesheet, self.plain_stylesheet):
            if sheet is None or sheet is False:
                continue
            entry = sheet.get('argument_decoration')
            pair = (None if entry is None
                    else tuple(entry.args) + (entry.replacement,))
            entries.append((pair, entry))
        if not entries:
            return None
        if len(entries) == 2 and entries[0][0] != entries[1][0]:
            raise AppealConfigurationError(
                "stylesheet and plain_stylesheet disagree on "
                "argument_decoration; the placeholder shape is baked "
                "into layout, so both sheets must give the same one")
        return entries[0][1]

    def _plan_of(self, word):
        "A table word's Plan: the config vet's lookup."
        return self._children[word].plan

    def _plan_for_node(self, node, word):
        "The node's Plan, cached by NODE (words can repeat)."
        plan = self._plans.get(id(node))
        if plan is None:
            callable = node._command_callable()
            if callable is None:
                raise AppealConfigurationError(
                    f"no command named {_r(word)}")
            owner = self._method_owner.get(id(callable))
            if owner is None:
                _refuse_orphan_method(callable)
            plan = self._build(callable, name=word, method_of=owner)
            plan.node = node
            plan.share = FORWARDS if node._node_share else False
            if node._has_commands and not node._default_valid:
                # a required subcommand follows the command's operands
                # (Larry, 2026-09-22): its optionals are promoted
                _promote_before_required([plan], 0)
            plan = self._plans.setdefault(id(node), plan)
        return plan

    def _default_plan(self):
        "This set's default command's Plan, cached with the node's plans."
        plan = self._plans.get('default')
        if plan is None:
            owner = self._method_owner.get(id(self._default))
            if owner is None:                   # a self-method no class
                _refuse_orphan_method(self._default)   # claimed: refuse
            plan = self._build(self._default, method_of=owner)
            plan.node = self
            n = len(self._words())
            if plan.minimum > n or (plan.maximum is not None
                                    and plan.maximum < n):
                # the handler is called with the words that reach the
                # node (Larry, 2026-09-18); a method's self is bound
                reach = (' '.join(_r(w) for w in self._words())
                         if n else 'no arguments')
                raise AppealConfigurationError(
                    f"default {_r(plan.name)} takes {plan.minimum}"
                    f"{'' if plan.maximum == plan.minimum else ' or more' if plan.maximum is None else f' to {plan.maximum}'}"
                    f"; here it is called with {reach} (the command words "
                    f"that reach it)")
            plan = self._plans.setdefault('default', plan)
        return plan

    def _compile_all(self):
        """
        Eagerly build every command's plan across the whole tree (unless the
        app is lazy), so a ConfigurationError anywhere -- a bad annotation, an
        option a later one stomps on -- surfaces now, at first process()/
        main(), instead of lurking until someone invokes that command.  Runs
        once per root.
        """
        from .backend import converter_for
        root = self.root
        if root._compiled_all:
            return
        root._compiled_all = True
        root._finalize()
        for plan in root.global_plans():                # the head eras
            converter_for(plan)
        def visit(node):
            for word, child in list(node._children.items()):
                if child._command_callable() is not None:
                    converter_for(node._plan_for_node(child, word))
                visit(child)
        visit(root)

    def _page_doc(self):
        """
        The prose a set's overview page shows: at the root, the
        program's documentation ('' when there is none--the head
        precommands' docstrings never stand in); at a subcommand set,
        None, so the page reads the parent command's own docstring.
        """
        if self is self.root:
            return self._program_doc() or ''
        return None

    def _program_doc(self):
        """
        The program's documentation, four tiers (Larry, 2026-09-18),
        highest first: the doc= constructor argument; the docstring of
        the class given to @app.app(); the docstring of the module that
        called Appeal(); nothing.  A precommand FUNCTION's docstring
        documents its parameters and never supplies the program's
        prose.  Returns None when nobody has anything to say.
        """
        root = self.root
        if root.doc is not None:
            return root.doc
        if root._class_app is not None:
            d = _inspect.getdoc(root._class_app)
            if d and d.strip():
                return d
        module = _sys.modules.get(root._module) if root._module else None
        d = getattr(module, '__doc__', None)
        if d and d.strip():
            import textwrap as _textwrap
            return _textwrap.dedent(d).strip('\n')
        return None

    def _prog(self):
        "The program name; for a subcommand set, the word path to it (tool db)."
        if self.parent is not None:
            return f'{self.parent._prog()} {self.name or "?"}'
        return self.name or _os.path.basename(self.script) or 'program'

    def _help_hint(self):
        """
        "(run 'tool help db' for a list of commands)": the best way to
        this set's listing--the `help` command with this node's words,
        else this set's `--help`, else its `-h` (Larry, 2026-09-18)--or
        '' when none of the three is mapped.
        """
        root = self.root
        if 'help' in root._table():
            run = ' '.join((root._prog(), 'help') + self._words())
        else:
            if self is root:
                strings = root._precommand_options.get('help', ())
            else:
                plan = self._help_plan()
                strings = (tuple(s for _, o in plan.all_options()
                                 for s in o.strings) if plan else ())
            if '--help' in strings:
                run = f'{self._prog()} --help'
            elif '-h' in strings:
                run = f'{self._prog()} -h'
            else:
                return ''
        return f"(run {quoted(run, 'command')} for a list of commands)"

    def _words(self):
        """
        The command words from the root down to this node, as a tuple:
        () for the root, ('db', 'stop') for tool's db's stop.  The
        structure the tree already has--never recovered by splitting
        _prog()'s display text, which is not a reversible encoding (a
        program named 'python -m demo', a word with a space; Astra
        D04, 2026-09-10).
        """
        if self.parent is None:
            return ()
        return self.parent._words() + (self.name,)      # None: anonymous

    def _option_placements(self, path):
        """
        Every option string in the program -> where it goes, in words,
        for the misplaced-option error ("option '--jobs' can't be used
        here; it goes after 'build'").  The head eras' options go before
        the command; a command's (subcommands included, by their word
        path) go after it--and when that command is an ancestor of where
        the option surfaced (`path`, the words dispatched so far), the
        option went too far: "after 'db', but before any subcommand"
        (Larry, 2026-09-08).  Built on demand--only an error asks.
        """
        places = {}                     # string -> {where: True}, in order:
                                        # where is None (a program option)
                                        # or the command's word tuple
        def claim(plan, where):
            for owner, o in plan.all_options():
                for s in o.strings:
                    places.setdefault(s, {})[where] = True
        for plan in self.global_plans():
            claim(plan, None)                       # None: a program option
        def walk(node):
            for word, child in node._children.items():
                if child._command_callable() is None:
                    continue
                claim(self._plan_for_node(child, word), child._words())
                walk(child)
        walk(self)
        path = tuple(path)
        owners = {}
        for s, where in places.items():
            phrases = []
            if None in where:
                phrases.append('before the command')
            commands = [w for w in where if w is not None]
            # the option's command was dispatched and the line went on into
            # one of its subcommands: the option went too far
            deep = [w for w in commands
                    if path[:len(w)] == w and len(path) > len(w)]
            flat = [quoted(' '.join(w), 'command') for w in commands if w not in deep]
            phrases.extend(f"after {quoted(' '.join(w), 'command')}, but before any subcommand"
                           for w in deep)
            if flat:
                phrases.append('after ' + ' or '.join(flat))
            owners[s] = '; or '.join(phrases) if deep else ', or '.join(phrases)
        return owners

    def _head_usage_markup(self):
        "The usage LINE for this node's program, space-joined (the man page)."
        return ' '.join(self._head_usage_units())

    def _head_plans(self):
        """
        The plans whose options and operands make this node's usage
        line, in era order--and whose tables its help page shows, so
        a row exists for every option the line does (Larry,
        2026-09-19).  At the root: every head era, the metadata
        precommand's -h/--help/--version first, then each precommand
        registered.  At a command node: its help era, then the
        command's own plan.
        """
        if self.parent is None:
            return self.global_plans()
        return [p for p in (self._help_plan(), self.global_plan)
                if p is not None]

    def _head_usage_units(self):
        """
        The usage line for this node's program, as UNITS: the program
        name; every head era's independent options, in era order, the
        metadata precommand's -h/--help/--version first (Larry,
        2026-09-08: they aren't special enough to break the rules; v1
        hid them); then the head's operands as ONE nested run across
        the eras (Larry, 2026-09-24: the head is one linear run, and an
        option is never predicated on an optional operand of another
        era); then, when this node dispatches commands, the <COMMAND>
        placeholder--inside the run's brackets when a line without a
        command is valid (a command can't be given without every
        optional operand before it: no guessing at words), after them
        when the command is required (which promoted them all).  A
        subcommand set's line shows its own command's options and
        operands the same way.
        """
        from big.stylesheet import style, escape_styles
        from .frontend import nest_units
        units = [style('program', escape_styles(self._prog()))]
        plans = self._head_plans()
        for plan in plans:
            units.extend(plan.usage_option_units())
        items = [item for plan in plans for item in plan.usage_operand_items()]
        if self._table():
            # the placeholder is a hole to fill, like every other
            # placeholder: argument decoration AND argument role (Larry,
            # 2026-09-12, trying it; it wore the command role from
            # 2026-09-07 to cross-reference the listing below)
            from .presentation import decorate_argument
            text = style('argument', decorate_argument('command',
                                                       self._decoration_entry()))
            items.append(([text], not self._default_valid, False, False))
        units.extend(nest_units(items))
        return units

    def _precommand_plan(self):
        """
        The precommand's mini plan, built from what
        default_mappings mapped to it.  None when nothing is.
        The closure is marked stock when the app doesn't override
        the precommand family.
        """
        mapped = self.root._precommand_options
        if not mapped:
            return None
        app = self.root
        # empty strings = the explicit unmap (ruled
        # 2026-07-25): treated as not mapped at all
        want_v = bool(mapped.get('version'))
        want_h = bool(mapped.get('help'))
        # the closures mirror Appeal.precommand's signature: the topic
        # converts through _subject, a one-operand converter with a
        # default (bare -h gives ''--the bare page; Larry, 2026-09-18:
        # the one spelling of an optional oparg), version=False is a
        # flag.  The parameter is named `subject` for the usage line
        # ([-h|--help [<SUBJECT>]]); the user-facing mapping name stays
        # 'help'
        # the closures' docstrings document their parameters, like any
        # precommand's: --version's row (the -h row's text is its
        # operand's converter's, _subject)
        if want_v and want_h:
            def precommand(*, subject: _subject = None, version=False):
                """
                # Options
                version
                : Print the program's version.
                """
                app._metadata_precommand(help=subject, version=version)
        elif want_v:
            def precommand(*, version=False):
                """
                # Options
                version
                : Print the program's version.
                """
                app._metadata_precommand(version=version)
        else:
            def precommand(*, subject: _subject = None):
                app._metadata_precommand(help=subject)
        from .frontend import empty
        overrides = app.root._precommand_overrides
        if want_v:
            annotation, default = overrides.get('version', (empty, empty))
            app.root._decorations.add_option(precommand, 'version',
                                             mapped['version'],
                                             annotation=annotation,
                                             default=default)
        if want_h:
            annotation, default = overrides.get('help', (empty, empty))
            if annotation is empty and not app.root._has_commands:
                # a program with no commands (grep): -h/--help take no
                # topic.  A zero-argument converter makes the option a
                # flag whose presence yields the whole-program topic
                # (Larry, 2026-09-08); absent, help stays None
                annotation, default = _whole_program, None
            app.root._decorations.add_option(precommand, 'subject',
                                             mapped['help'],
                                             annotation=annotation,
                                             default=default)
        app.root._precommand_flags[id(precommand)] = (PRECOMMAND, True)
        plan = self._build(precommand, name=self.root._prog())
        plan.node = self
        return plan

    @property
    def global_plan(self):
        self._finalize()
        plan = self._global_plan
        if plan is None:
            pre = self._precommand_plan() if self.parent is None else None
            if self.parent is not None:
                # a command node's own command: the parent's plan for it,
                # method owner and all (the integration tests caught a
                # <SELF> operand in a method command's usage, 2026-09-10)
                plan = self.parent._plan_for_node(self, self.name)
            elif self._global is not None:
                plan = self._build(self._global)
                plan.node = self
                plan.pre_plan = pre
            elif pre is not None:
                # no global command: the precommand IS the global
                # plan--its options scan the pre-word segment and
                # it runs (a no-op when nothing was given) first
                plan = pre
            if plan is not None:
                if self._global_plan is None:
                    self._global_plan = plan
                plan = self._global_plan
        return plan

    def global_plans(self):
        """
        The ordered head eras' plans (Larry's repeatable precommand, 2026-08-21):
        the help/version precommand at the head (when default_mappings mapped
        anything to it), then each precommand the user registered, front-to-back.
        Empty when there's no head at all.  Each precommand is an era of its
        own; its share (PRECOMMAND by default) resolves against its
        neighbors when the eras are built (_head_eras).  One owner per
        option string across the whole head--see _merge_era_options.
        """
        self._finalize()
        if self._era_plans is not None:
            return self._era_plans
        plans = []
        if self.parent is None:
            pre = self._precommand_plan()
            if pre is not None:
                plans.append(pre)
        for era in self._ordered_precommands():
            owner = self._method_owner.get(id(era))
            if owner is None:                       # a self-method no class
                _refuse_orphan_method(era)          # claimed: refuse by name
            plan = self._build(era, method_of=owner)
            plan.node = self
            plans.append(plan)
        flags = self.root._precommand_flags
        for plan in plans:
            plan.share, plan.immediate = flags.get(
                id(plan.callable), (PRECOMMAND, False))
        _merge_era_options(plans)               # one owner per string
        from .frontend import _PROMOTE_INF
        _promote_before_required(               # one linear run for arity,
            plans, 0 if (self._has_commands     # ending in a required
                         and not self._default_valid)  # <COMMAND> or not
            else _PROMOTE_INF)
        self._era_plans = plans
        return self._era_plans

    def _ordered_precommands(self):
        """
        Registration order, with one adjustment (Larry's wand, 2026-08-25):
        a class precommand runs before any precommand that is a member (method,
        inner class, or BIC) of that class -- a member can't get its instance
        until the class has built it.  Minimal perturbation of registration
        order: a class currently sitting after one of its own members is moved
        to just before its first member.
        """
        order = list(self._precommands)
        owners = self._method_owner
        explicit = self._precommand_explicit
        name = lambda p: getattr(p, '__name__', repr(p))
        for cls in [p for p in order if _is_class_command(p)]:
            key = getattr(cls, '__qualname__', None)
            members = [i for i, p in enumerate(order)
                       if p is not cls and owners.get(id(p)) == key]
            if not members:
                continue
            first = min(members)
            ci = order.index(cls)
            if ci > first:
                # the wand must move the class ahead of its member.  If an
                # explicit index= asked for that member (or the class) to sit
                # where it is, we can't honor both -- nobody wins, we raise
                # (Larry, 2026-08-25).  A purely registration-order clash (no
                # explicit index) hoists silently.
                if (id(cls) in explicit
                        or any(id(order[i]) in explicit
                               for i in members if i < ci)):
                    raise AppealConfigurationError(
                        f"precommand ordering conflict: {_r(name(cls))} builds "
                        f"the instance its member {_r(name(order[first]))} "
                        f"needs, so it must run first, but an explicit index= "
                        f"places the member ahead of it")
                order.pop(ci)
                order.insert(first, cls)
        return order

    def process(self, args):
        """
        Parse args and invoke the command.  Catches nothing.  Returns
        the Processor for this run: its .result is the command's return
        value, .instances the execution log.  (A shortcut for
        Processor(app)(args); see Processor.)  Config is bound to the
        app via Appeal(config=...).  Only main() defaults args to
        sys.argv[1:] (Larry, 2026-09-17).
        """
        processor = Processor(self)
        processor(args)
        return processor

    def run(self, args):
        """
        Parse and execute, print errors the polite way, RETURN the exit
        code (the middle of the three: process() raises, main() exits).
        Usage and data errors print `error: ...` to self.errors (default
        sys.stderr--the POSIX diagnostic convention, so pipelines
        reading stdout stay clean; resolved at error time, so
        redirecting sys.stderr works) with the usage trailer, and
        return 2; a CommandError prints its message alone and returns
        its exit code; a help/version precommand's sys.exit becomes its
        code; ^C returns 130; a command's nonzero int return is the
        code; anything else is 0.  Errors are painted through the
        program's stylesheet pair, as help is.
        """
        def error_stream():
            # None resolves at error time, not at call time (tests
            # and callers redirect sys.stderr)
            return self.errors if self.errors is not None else _sys.stderr

        def sheet():
            # render is imported lazily--only when an error actually
            # prints, so the success path (and `import appeal`)
            # never pays big's ~40ms
            from .presentation import resolve_stylesheet
            return resolve_stylesheet(self.stylesheet, error_stream(),
                                      self.plain_stylesheet)

        def error_prefix():
            from .presentation import style
            return sheet().render(style('error', 'error:'))

        def print_trailer(trailer):
            # trailer is a callable usage(file) -> str: it renders itself
            # (colored on a tty, plain otherwise, wrapped to the stream)
            # for the error stream--errors ride the pipeline too
            # (2026-08-06).  A blank line sets it off from the error
            # (Larry, 2026-09-09)
            text = trailer(error_stream())
            if text:
                print(file=error_stream())
                print(text, file=error_stream())

        try:
            result = Processor(self)(list(args))    # the command's return
        except SystemExit as e:
            # the precommand exits (program metadata: --version, help);
            # run()'s contract is to RETURN the exit code.  Appeal's own
            # exits carry an int (0, explicitly--Astra D04); a user's
            # sys.exit(message) is a message--Python prints it to stderr
            # and exits 1; reproduce that half of the contract too.
            code = e.code
            if isinstance(code, int):
                return code
            print(code, file=error_stream())
            return 1
        except KeyboardInterrupt:
            # a process ended by SIGINT dies quietly with 128+SIGINT
            # (the shell already echoed ^C).  ONLY here (ruled
            # 2026-07-09, Larry confirmed 2026-09-18): run() is the
            # whole-program driver;
            # process() stays raw--Appeal is an argument processor,
            # not an environment
            return 130
        except AppealDataError as e:
            print(f"{error_prefix()} {e.render(sheet())}", file=error_stream())
            # the dispatch boundary attaches a trailer to every data
            # error that escapes a run (2026-09-06)
            assert e.usage is not None
            print_trailer(e.usage)
            return 2
        except AppealConfigurationError:
            raise               # a bug in the program: traceback
        except CommandError as e:
            # the command failed on purpose: message, its chosen
            # code, no usage (the command line was fine)
            print(f"{error_prefix()} {e.render(sheet())}", file=error_stream())
            return e.exit_code
        except AppealError as e:
            print(f"{error_prefix()} {e.render(sheet())}", file=error_stream())
            return 1
        # the same reading as backend._halts: an exit status is an int
        # that isn't a bool.  True/False are answers, not verdicts--a
        # command returning True ("it worked") mustn't exit 1.  Any
        # other value, or none at all, is success.
        if isinstance(result, int) and not isinstance(result, bool):
            return result
        return 0

    class Era:
        """
        One era of a command line--the private API the dispatcher
        parcels by (Larry, 2026-09-08).  kind: 'head' (a precommand
        era), 'command' (the command word itself--no plan when the
        command takes something; the command's plan when it takes
        nothing), 'help' (the command's help era: -h/--help), 'aoo'
        (the command's arguments-options-opargs era).  plan: the one
        plan the era parses, or None.  share: which neighboring eras
        recognize this era's options--FORWARDS, BACKWARDS, True (both),
        False (neither), or PRECOMMAND (both, but only among
        precommand eras); resolve() settles it against the actual
        neighbors into .forwards/.backwards.  A share with no neighbor
        on that side is harmless.  immediate: executes first, before
        the line is judged.  word/callable: the command, for the step
        and its usage trailer.
        """
        __slots__ = ('kind', 'plan', 'share', 'immediate', 'forwards',
                     'backwards', 'word', 'callable')
        def __init__(self, kind, plan=None, *, share=False, immediate=False,
                     word=None, callable=None):
            self.kind = kind
            self.plan = plan
            self.share = share
            self.immediate = immediate
            self.forwards = self.backwards = False
            self.word = word
            self.callable = callable

        def resolve(self, precommand_before, precommand_after):
            "Settle share against the neighbors: which precommand eras exist."
            share = self.share
            if share == PRECOMMAND:
                self.forwards = precommand_after
                self.backwards = precommand_before
            else:
                self.forwards = share is True or share == FORWARDS
                self.backwards = share is True or share == BACKWARDS
            return self

    def _head_eras(self):
        "The head eras, one per precommand plan, their shares resolved."
        plans = self.global_plans()
        return [self.Era('head', plan, share=plan.share,
                         immediate=plan.immediate)
                .resolve(i > 0, i < len(plans) - 1)
                for i, plan in enumerate(plans)]

    def _help_plan(self):
        """
        This command node's help-era plan: a flag whose presence prints
        the node's page (the node's word path is the topic, so no
        oparg) and exits.  None when the node's policy maps nothing:
        default_mappings=None on the command, the app's
        default_mappings=None, or
        every string already claimed by the command's own options.
        """
        plan = self._plans.get('help')
        if plan is None:
            root = self.root
            if self.parent is None or not root._help_enabled:
                return None
            own = root._plan_for_node(self, self.name)
            claimed = {s for owner, o in own.all_options() for s in o.strings}
            if self._help_strings is None and self._command_mappings is not None:
                self._command_mappings(self)     # the node's policy: it calls
                                                 # map_help_options, or doesn't
            strings = [s for s in (self._help_strings or ()) if s not in claimed]
            if not strings:
                return None
            node = self
            path = self._words()
            def help(*, help=False):
                """
                # Options
                help
                : Print this command's usage and documentation.
                """
                if help:
                    root.help(*path)
                    _sys.exit(0)
            help.__qualname__ = f'help({" ".join(path)})'
            root._decorations.add_option(help, 'help', strings)
            plan = self._build(help, name=self._prog())
            plan.node = self
            plan.share, plan.immediate = FORWARDS, True
            plan = self._plans.setdefault('help', plan)
        return plan

    def _command_eras(self, word):
        """
        The eras a command word opens: the command era (the word; the
        command's plan too when it takes nothing), its help era, and
        its arguments-options-opargs era when it takes something.
        Relay (Larry's rules): a bare command era relays what was
        shared into it iff the command's own share says so; a command
        taking something always relays into its help and
        arguments-options-opargs eras, and that last era shares onward
        iff the command's share says so.
        """
        node = self._children[word]
        callable = self._table()[word]
        plan = self._plan_for_node(node, word)
        takes = bool(plan.slots or plan.options)
        eras = [self.Era('command', None if takes else plan,
                         share=FORWARDS if takes else plan.share,
                         word=word, callable=callable)]
        help_plan = node._help_plan()
        if help_plan is not None:
            eras.append(self.Era('help', help_plan, immediate=True,
                                 share=FORWARDS, word=word, callable=callable))
        if takes:
            eras.append(self.Era('aoo', plan, share=plan.share,
                                 word=word, callable=callable))
        return [era.resolve(False, False) for era in eras]

    def _parcel_era(self, era, line, table, conv=None, conjured=None,
                    ahead=None, config=None):
        """
        Parcel one era's tokens onto its converter, list its step, relay
        what it shares FORWARDS (its options, and the `--` state).  The
        era takes the rest of the line and gives back what it declined
        (the next era's tokens, or the command word).  conv/conjured: the head builds its
        converters and conjure stashes ahead of time, so that `ahead`--
        the next era's (converter, stash), given when this era shares
        BACKWARDS--can have its handlers registered here before this
        era parses.  A structural error raises wearing the right usage
        trailer.
        """
        if era.plan is None:                    # the word of a command that
            return                              # takes something: no tokens of
                                                # its own, and it always relays
                                                # into its help/aoo eras
        cls = converter_for(era.plan)
        if conv is None:
            conv = cls()
        handlers, dashdash = line.bled or ({}, False)   # shared forwards into here
        tokens = list(line.words)               # the rest of the line
        proc = backend.Engine(tokens, conv, table,
                              dashdash=dashdash, conjured=conjured)
        if era.kind == 'head':
            step = _Step('era', self, cls, conv, proc, plan=era.plan,
                         config=config, immediate=era.immediate)
        elif era.kind == 'help':
            step = _Step('help', self, cls, conv, proc, immediate=True,
                         word=era.word)
        else:
            step = _Step('command', self, cls, conv, proc, plan=era.plan,
                         word=era.word, callable=era.callable,
                         config=config)
        try:
            proc.enter(conv)
            proc.seed(handlers)
            if ahead is not None:               # the next era, shared back
                proc.seed(backend.handlers_of(*ahead))
            proc._loop()
            supplied = frozenset()
            if step.config:
                # config KEY vetting is structural -- fire its refusals
                # in the scan (the value merge is at execute).  What it
                # resolved feeds the required check: the RULES the mapping
                # supplies--never the raw key names (Astra D03, 2026-09-10).
                # (A required option is never a flag--a required bool takes
                # an oparg--so a false flag's absence can't be in question.)
                owner = self if era.kind == 'head' else self._children[era.word]
                vetted = _config_vet(step.plan, frozenset(owner._table()),
                                     step.config[0], owner._plan_of,
                                     step.config[1])
                supplied = frozenset(id(rule) for rule, *_ in vetted)
            proc.check_required(supplied)
        except AppealDataError as e:
            if era.kind == 'head':
                # an era-level error (a bad program-wide option, a config
                # value) wears global usage: the program's usage and its
                # command summary.  It's born in the scan, before any
                # deeper site can speak--help's own errors happen at
                # execute, in pass 2
                assert e.usage is None
                e.usage = _global_trailer(self)
                e._resolve(self.plan)
            else:
                step.attach_usage(e)
            raise
        for tok in reversed(tokens[proc.consumed:]):
            line.words.push(tok)                # what the era declined
        line.dashdash = proc.force_positional
        line.bled = ((proc.handlers, proc.force_positional) if era.forwards
                     else None)
        line.tried = proc.handlers
        line.steps.append(step)

    def _split_config(self, mapping):
        """
        One level of the config tree (Larry, 2026-09-10): the keys that
        name this node's command words are those commands' sections--a
        command wins a collision with an option, always--and must be
        mappings; everything else is this level's own (options, and
        whatever _config_vet will refuse).  Returns (own, sections).
        """
        own, sections = {}, {}
        if not mapping:
            return own, sections            # the common case: no import
        from collections.abc import Mapping
        table = self._table()
        for key, value in mapping.items():
            if key in table:
                if not isinstance(value, Mapping):
                    raise AppealDataError(
                        f"config: {_r(key)} is a command; its section must "
                        f"be a mapping, not {_r(value)}")
                sections[key] = value
            else:
                own[key] = value
        return own, sections

    def _head_config(self, own):
        """
        Parcel the root's own config keys onto the head eras' plans:
        each key to the one plan owning that option (two owning it is
        a configuration error); a key nobody owns goes to the last
        plan, whose vetting names what it is (or ignores it, lenient).
        Returns {id(plan): mapping}, only for plans given something.
        """
        plans = self.global_plans()
        owners = {}
        for plan in plans:
            for _, o in plan.all_options():
                if o.config_key in own:
                    other = owners.setdefault(o.config_key, plan)
                    if other is not plan:
                        raise AppealConfigurationError(
                            f"config: {_r(o.config_key)} is an option of two "
                            f"precommands, {_r(other.name)} and {_r(plan.name)}")
        per_plan = {}
        for key, value in own.items():
            plan = owners.get(key)
            if plan is None:
                if not plans:
                    if self.strict:
                        raise AppealDataError(
                            f"config: {_r(key)} isn't an option here")
                    continue
                plan = plans[-1]
            per_plan.setdefault(id(plan), {})[key] = value
        return per_plan

    def _run_node(self, line, top, sections=None):
        """
        Parcel and scan one set node's eras--its head eras, then the
        eras each command word opens--appending the steps to execute;
        recurse for subcommands.  Runs no user code: converters are
        instantiated (Appeal's classes) and tokens are parceled onto
        them as records.  Returns whether a command word of THIS node
        was parceled; a word the node can't own is pushed back for its
        parent.  A structural error raises (the caller notes it: pass 2
        raises it after the immediate eras run).  sections: this node's
        command words' config sections (the root splits its own).
        """
        self._finalize()
        steps = line.steps
        table = self._table()
        strict = self.root.strict

        # the head: converters and conjure stashes built ahead, so an era
        # whose successor shares BACKWARDS can register the successor's
        # handlers before it parses
        eras = self._head_eras()
        per_plan = {}
        if top:
            own, sections = self._split_config(self.root.config or {})
            per_plan = self._head_config(own)
        heads = [(era, converter_for(era.plan)(), {}) for era in eras]
        for ctx, (era, conv, stash) in iterator_context(heads):
            ahead = None
            if not ctx.is_last and ctx.next[0].backwards:
                ahead = ctx.next[1:]                # the successor's conv, stash
            mapping = per_plan.get(id(era.plan))
            self._parcel_era(era, line, table, conv, stash, ahead,
                             (mapping, strict) if mapping else None)

        dispatched = False              # did a command word of THIS node run?
        for word in line.words:
            if word == '--' and not line.dashdash:
                # the first `--` is the marker; every `--` after it is an
                # ordinary token (Larry, 2026-09-18).  Here, where a
                # command word goes, that makes a later `--` a word nobody
                # has: it falls through to the unknown-command diagnosis.
                # The marker forces nothing beyond this position--click's
                # rule: the word's own eras start fresh (Larry, 2026-09-08)
                line.dashdash = True
                continue
            if word not in table:
                if not top:
                    line.words.push(word)       # a parent may own it
                    line.popped.append(self)    # ...this set tried and passed
                    return dispatched
                else:
                    dash = word.startswith('-') and not line.dashdash
                    if not dash and not table:
                        # a program with no commands: one word too many
                        err = UsageError(f"unexpected argument {quoted(word, 'argument')}")
                    elif dash:
                        err = _unexpected(word, line.tried, line.dashdash,
                                          self.root._option_placements(line.path))
                    else:
                        # the second pass (Larry, 2026-09-24): the first
                        # tried the word at every set it popped up
                        # through; the closest match comes from any of them
                        err = _unknown_command(word, line.popped + [self])
                    # outside any command's era: global usage (the overview
                    # page when there are commands, the usage line alone
                    # when there aren't)
                    err.usage = _global_trailer(self)
                    raise err
            line.popped.clear()                       # a word found: a fresh chain
            depth = len(self._words())                # root: 0
            line.path[depth:] = [word]                # this set's word, replacing
                                                      # a cycling set's previous
            child = self._children[word]
            own, subsections = child._split_config(sections.get(word, {}))
            for era in self._command_eras(word):
                self._parcel_era(
                    era, line, table,
                    config=(own, strict) if own and era.plan is not None
                    else None)
            dispatched = True

            # recurse into the command's subcommand node: it may dispatch a
            # subcommand OR (the line stops at the parent) run that node's
            # default command -- so recurse even at end-of-line when a default
            # is waiting.  Every command has a child node (lazy registration);
            # only enter one that actually has subcommands or a default.
            if child._has_commands or child._node_default is not None:
                child._run_node(line, top=False, sections=subsections)
            if not self._node_repeat and line.words:
                # this set doesn't cycle: the leftover word goes up to an
                # ancestor whose set does (the parent's loop re-dispatches it);
                # at the top with nothing to claim it, it's unexpected
                if not top:
                    return dispatched
                tok = next(line.words)
                dash = tok.startswith('-') and not line.dashdash
                deepest = self.root._node_at(line.path)
                if dash:
                    # an option nobody owned: the last era's strings suggest
                    err = _unexpected(tok, line.tried, line.dashdash,
                                      self.root._option_placements(line.path))
                    err.usage = _global_trailer(self)
                elif deepest._has_commands:
                    # the deepest command dispatched has subcommands, and this
                    # isn't one of them
                    err = UsageError(
                        f"unknown command {quoted(tok, 'command')} of "
                        f"{quoted(deepest._prog(), 'command')}"
                        f"{did_you_mean(tok, deepest._visible_table(), 'command')}")
                    err.usage = _overview_trailer(deepest)
                else:
                    # the deepest command took all it can: one word too many
                    # (that the word happens to be a command's is no help to
                    # the user--Larry, 2026-09-08)
                    err = UsageError(f"unexpected argument {quoted(tok, 'argument')}")
                    err.usage = _line_trailer(self,
                                              deepest._head_usage_units())
                raise err

        if not dispatched:
            # the line stopped at this node without naming a subcommand of
            # it: the node's default handler runs, after the head eras (the
            # root) or after the parent's body (below)--the stock root one
            # prints the program's usage and command summary (Larry,
            # 2026-09-09); a command's stock one does nothing (Larry,
            # 2026-09-18: subcommands are never required).  A handler
            # applies only where there are subcommands to be missing.
            # (It runs in pass 3 like any command, so what came before it
            # on the line--the global command included--has already run.)
            # The stock nothing schedules nothing: the parent's result
            # stands as the run's.
            if self._has_commands and self._default is not run_nothing:
                dcls = converter_for(self._default_plan())
                dconv = dcls()
                # the line is spent: the loop ran out of words (a word this
                # node can't own was pushed back and returned before this).
                # The handler's operands are the command words that reach
                # this node (Larry, 2026-09-18); none of them is a boundary
                assert not line.words
                dproc = backend.Engine(list(self._words()), dconv, ())
                dproc.parse()
                steps.append(_Step('default', self, dcls, dconv, dproc))
        return dispatched

    def main(self, args=None):
        """
        Parse-and-execute with polite error handling, then EXIT
        the process with the result--0.6.4's contract, restored
        2026-07-19 (Larry's ruling, review item J1): a script
        whose last line is bare `app.main()` reports its exit
        code to the shell.  Usage errors exit 2 (the getopt/
        argparse convention); a command's nonzero int return is
        the exit code; success exits 0.  Want the code returned
        instead?  That's run(); raw exceptions, process().  This is the
        one place args defaults to sys.argv[1:] (Larry, 2026-09-17).
        """
        import os as _os
        if args is None:
            args = _sys.argv[1:]
            if '_APPEAL_COMPLETE' in _os.environ and not args:
                # a shell-completion reentry: bare args, mode in the
                # environment.  Answer it instead of parsing.
                from .completion import completion_reentry
                _sys.exit(completion_reentry(
                    lambda words, prefix: self.complete(words, prefix),
                    self._prog()))
        _sys.exit(self.run(args))

    def _mcp_instance(self, config):
        """
        Construct-once, the class-as-app half of MCP: the global
        class's __init__ runs at server startup, fed by config
        under the layering rules (strict keys, global-command
        options only), and every method tool binds to the one
        instance.  Returns the instance, or None when the global
        command isn't a class.  A required __init__ positional has
        no coverage (config supplies only options), so it refuses
        here--at startup, not mid-call.
        """
        from .load import read_mapping
        table = self._table()
        global_plan = self.global_plan
        if not (table and global_plan is not None
                and global_plan.constructs is not None):
            if config is not None:
                raise AppealConfigurationError(
                    "mcp(): config feeds a class-based program's "
                    "`__init__` at server startup; this program has "
                    "no class to construct")
            return None
        _config_vet(global_plan, frozenset(table), config or {},
                    command_plan_for=self._plan_of)
        return read_mapping(global_plan, config or {})

    def _mcp_bound_plan(self, word, plan, instance):
        """
        The plan a tool call reads through.  A method command
        rebuilds from the method bound to the startup instance
        (self is gone from the signature, so read_mapping drives
        it like any function); everything else reads as-is.
        """
        if plan.binds is None:
            return plan
        if instance is None:   # pragma: no cover -- method commands
            # exist only under a class global, whose instance always
            # constructs at startup; belt and braces
            raise AppealConfigurationError(
                f"{_r(word)}: bound to {_r(plan.binds)}, and no startup "
                f"instance provides it")
        if plan.constructs is not None:
            # a bound inner class: construction goes through the
            # parent instance's attribute (BIC composes)
            return self._build(getattr(instance, plan.name), name=plan.name)
        return self._build(plan.callable.__get__(instance), name=plan.name)

    def mcp(self, *, config=None, version=None):
        """
        Serve this program's commands as MCP tools--the Model
        Context Protocol's stdio transport, stdlib only.  Each
        command becomes a tool: its docstring summary is the
        description, its signature the input schema, and calls
        arrive as mappings through the read driver (the same
        rules as read_mapping: converters always apply, defaults
        fill absences).  A class-based program constructs its
        instance ONCE, at server startup: config feeds __init__
        (the layering rules), and method tools dispatch bound.
        Runs until stdin closes.
        """
        from .load import read_mapping
        from .mcp import run_mcp
        from .presentation import summary
        from .schema import mcp_input_schema
        table = self._table()
        if any(True for _ in self._iter_set_nodes()):
            raise AppealConfigurationError(
                "nested subcommands aren't in mcp(); give the "
                "command a flat name instead (name='db add')")
        instance = self._mcp_instance(config)
        if not table:
            commands = {self._prog(): self.global_plan}
        else:
            commands = self._visible_plans()
        tools = {}
        for word, plan in commands.items():
            bound = self._mcp_bound_plan(word, plan, instance)
            tools[word] = (summary(plan.callable) or '',
                           mcp_input_schema(bound),
                           lambda arguments, p=bound:
                               read_mapping(p, arguments))
        return run_mcp(tools, self._prog(),
                       str(version or self.version or '0'))

    def repl(self, *, prompt=None, banner=None):
        """
        §8.9: an interactive mode for any Appeal program--read a
        line, split it, feed it through the parser exactly as a
        command line, execute, loop.  Tab completion is the same
        machinery the shells use.  EOF (^D) or `quit` leaves.
        Returns None.
        """
        import shlex as _shlex
        prog = self._prog()
        prompt = prompt if prompt is not None else f'{prog}> '
        try:
            import readline as _readline

            def completer(text, state):
                buffer = _readline.get_line_buffer()
                try:
                    words = _shlex.split(buffer[:_readline.get_begidx()])
                except ValueError:
                    words = buffer[:_readline.get_begidx()].split()
                try:
                    candidates = self.complete(words, text)
                except Exception:
                    candidates = []
                return candidates[state] if state < len(candidates) else None

            _readline.set_completer(completer)
            _readline.set_completer_delims(' \t')
            _readline.parse_and_bind('tab: complete')
        except ImportError:      # pragma: no cover -- no readline
            pass
        if banner is not None:
            print(banner)
        # errors ride the pipeline here too: color them (or strip, off a tty)
        # exactly as main() does, against stdout (where the REPL prints)
        from .presentation import resolve_stylesheet, style
        sheet = resolve_stylesheet(self.stylesheet, _sys.stdout,
                                   self.plain_stylesheet)
        while True:
            try:
                line = input(prompt)
            except EOFError:
                print()
                return
            except KeyboardInterrupt:
                print()
                continue
            try:
                words = _shlex.split(line)
            except ValueError as e:
                print(f'error: {e}')
                continue
            if not words:
                continue
            if words == ['quit'] or words == ['exit']:
                return
            # the session survives everything except the user leaving
            # (ruled 2026-09-03, the Sol review; Larry confirmed
            # 2026-09-18): a command's failure,
            # its bugs, and the help machinery's sys.exit all print
            # and CONTINUE--quit and ^D are the only doors out.
            try:
                result = self.process(words).result
            except AppealDataError as e:
                print(f"{sheet.render(style('error', 'error:'))} "
                      f"{e.render(sheet)}")
                # the dispatch boundary attaches a trailer to every
                # escaping data error (restored 2026-09-06); a falsy
                # one here is an off-contract usage= from user code,
                # and that crashes loudly rather than being absorbed
                assert e.usage is not None
                text = e.usage(_sys.stdout)         # the REPL prints to stdout
                if text:
                    print(text)
            except AppealConfigurationError as e:
                print(f"{sheet.render(style('error', 'configuration error:'))} "
                      f"{e.render(sheet)}")
            except AppealError as e:
                # CommandError and kin: the command said no.  Its exit
                # code means nothing to a session that isn't exiting.
                print(f"{sheet.render(style('error', 'error:'))} {e.render(sheet)}")
            except SystemExit:
                pass        # -h/--version printed their page already
            except KeyboardInterrupt:
                print()
            except Exception:
                # an ordinary bug in a command: the traceback is the
                # useful part--print it like Python's own REPL would
                import traceback
                traceback.print_exc()
            else:
                # a value the command RETURNED, printed exactly as
                # print() would (ruled, Larry confirmed 2026-09-18: this is the program's REPL,
                # not Python's--no repr, no quotes)
                if result is not None:
                    print(result)

    def completion(self, shell):
        """
        The shell function text that wires this program's name to
        tab completion--source it, or install it in the shell's
        completion directory.  The zero-effort spelling sources it
        directly:

            eval "$(env _APPEAL_COMPLETE=source_bash mytool)"
        """
        from .completion import completion_script
        return completion_script(shell, self._prog())


# the back end (appeal/backend.py): the Plan consumer -- build_converters
# and the Engine.  Imported here at the end so its `from . import`
# of the exceptions/vocabulary above resolves; gives the dispatch methods
# their names.  The Engine is NOT re-exported (it's internal machinery, not
# public API); the dispatch methods reach it as backend.Engine.
from . import backend
from .backend import (
    execute, build_converters, converter_for,
    _halts, _unexpected, Converter,
    )


# these lines run ONLY on Python 3.6, where coverage never runs; the
# real-3.6 test runs exercise them (hence the pragma on the if below)
if _sys.version_info < (3, 7):      # pragma: no cover
    # module-level __getattr__ (PEP 562) is 3.7+; on 3.6 it's never called,
    # so `from appeal import build_plan` (and the other lazy re-exports) would
    # fail.  Bind them eagerly here instead--at the cost of importing their
    # modules now, which on this legacy interpreter is a fair trade.
    for _name in _LAZY_REEXPORTS:
        globals()[_name] = __getattr__(_name)
