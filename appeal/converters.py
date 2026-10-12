#!/usr/bin/env python3
#
# appeal/converters.py
# Part of Appeal 1.0.
#
# The converter vocabulary: the Option protocol, convert(), and the
# built-in converter factories (split, validate, validate_range, counter,
# file, optional, accumulator, mapping).  Low-level -- depends only on the
# exceptions.

import math
import sys
from . import quoted, escaped, _r, ConfigurationError, DataError, UsageError


def convert(converter, text, name):
    """
    Run a terminal converter over one operand.  A ValueError or
    TypeError from the converter becomes a UsageError naming
    the parameter and the offending text.  (Appeal-internal: the
    engine's per-operand conversion primitive.  The usage line is
    attached later, at the dispatch boundary--see _scan_node.)
    """
    try:
        return converter(text)
    except (ValueError, TypeError) as e:
        if getattr(converter, 'sentence', False):
            # a converter whose refusal reads as a sentence on its own
            # (the boolean language; Larry's wording, 2026-09-11)
            raise UsageError(f"invalid value for {quoted(name, 'argument')}: "
                             f"{quoted(text)} {escaped(e)}",
                             param=name) from None
        converter_name = getattr(converter, '__name__', 'converter')
        detail = str(e) or f'not a valid {converter_name}'
        raise UsageError(
            f"invalid value for {quoted(name, 'argument')}: "
            f"{quoted(text)} ({escaped(detail)})",
            param=name) from None


class Option:
    """
    Subclass to define an option with custom behavior. The protocol:

      * __init__(default) -- initialize a fresh object for each occurrence;
      * option(...)   -- called once per occurrence, in
        command-line order; its signature defines the option's
        full recursive grammar (nested converters, defaults, *args,
        and keyword-only options, just like any other converter);
      * __call__()    -- (zero args) finalizes only the surviving object,
        producing the value passed to the parent. Validate each occurrence
        in option(); discarded objects are never called for their result.

    An Option may be given any number of times (ruled 2026-07-09,
    Larry confirmed 2026-09-18: repetition is the norm--getopt,
    argparse, click; a plain option's last occurrence wins).  If the option
    is never given, the class is never instantiated: the parameter's
    default passes through untouched.
    """
    def __init__(self, default):
        pass

    def option(self):
        raise NotImplementedError

    def __call__(self):
        raise NotImplementedError


class MultiOption(Option):
    """An Option sharing one object across occurrences, rendered once at the end.

    __init__(default) runs once; option(...) receives every occurrence in
    command-line order. Counters and accumulators use this lifetime.
    """


def is_multioption(annotation):
    return isinstance(annotation, type) and issubclass(annotation, MultiOption)


def is_option(annotation):
    "Is this annotation an Option subclass?"
    return isinstance(annotation, type) and issubclass(annotation, Option)


# --8<-- start big license --8<--
_big_license = """
big
Copyright 2022-2026 Larry Hastings
All rights reserved.

Permission is hereby granted, free of charge, to any person obtaining a
copy of this software and associated documentation files (the "Software"),
to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense,
and/or sell copies of the Software, and to permit persons to whom the
Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included
in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR
THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""
# --8<-- end big license --8<--

# --8<-- start big toy_multisplit --8<--
# --8<-- requires big license --8<--

def _toy_multisplit_as_pairs(segments, empty):
    # segments alternates non-separator and separator strings,
    # always starting and ending with a (possibly empty)
    # non-separator string.  pair each non-separator string
    # with its subsequent separator--appending the always-empty
    # trailing separator--to make the keep=True 2-tuple form.
    segments.append(empty)
    return list(zip(segments[::2], segments[1::2]))


def toy_multisplit(s, separators):
    """
    A toy version of multisplit.

    s should be str or bytes.  separators should be a list or
    tuple of str (or bytes, matching s); if separators is itself
    a single str or bytes, every character (or byte) in it is a
    separator.  separators must be non-empty and must not contain
    the empty string.

    Returns a list of 2-tuples of

        (string, separator)

    where string is a (possibly empty) substring of s containing
    no separators, and separator is the separator that followed
    it.  The final 2-tuple's separator is always the empty string.
    Splitting is greedy: at each position, the longest matching
    separator wins.  The result is identical to

        list(multisplit(s, separators, keep=True, separate=True))

    Why use this instead of multisplit?  It has no startup time.
    It's also available as a snippet.
    """
    if not isinstance(separators, (list, tuple)):
        separators = [separators[i:i+1] for i in range(len(separators))]
    # assert separators
    if isinstance(s, bytes):
        empty = b''
    else:
        empty = ''
    # assert empty not in separators

    # special-cased only one separator,
    # for PEDAL TO THE MEDAL HYPER-SPEED
    if len(separators) == 1:
        segments = []
        sep = separators[0]
        length = len(sep)
        while s:
            index = s.find(sep)
            if index == -1:
                segments.append(s)
                s = None
                break
            segments.append(s[:index])
            segments.append(sep)
            index2 = index + length
            s = s[index2:]
        if s is not None:
            segments.append(s)
        return _toy_multisplit_as_pairs(segments, empty)

    # separators_by_length is a list of tuples:
    #    (length, bucket_of_separators_of_that_length)
    #
    # we add a bucket for every length, including 0.
    # (makes the algorithm easier.)
    longest_separator = max([len(sep) for sep in separators])
    separators_by_length = []
    for i in range(longest_separator, -1, -1):
        separators_by_length.append((i, set()))

    # store each separator in the correct bucket,
    # for separators of that length.
    for sep in separators:
        separators_by_length[longest_separator - len(sep)][1].add(sep)

    # strip out empty buckets.
    # there may not be any separators in every length bucket.
    # for example, if your separators are
    #     ['X', 'Y', 'ABC', 'XYZ', ]
    # then you don't have any separators of length 2.
    # (also, we should never have any separators of length 0).
    s2 = [t for t in separators_by_length if t[1]]
    separators_by_length = s2

    # confirm: we shouldn't have any separators of length 0.
    # separators_by_length is sorted, with buckets containing
    # longer separators appearing earlier.  so the bucket with
    # the shortest separators is last.  the length of those
    # separators should be > 0.

    # assert separators_by_length[-1][0]

    segments = []
    word = []

    def flush_word():
        if not word:
            segments.append(empty)
            return
        segments.append(empty.join(word))
        word.clear()

    longest_separator_length = separators_by_length[0][0]
    while s:
        substring = s
        for length, separators_set in separators_by_length:
            substring = substring[:length]
            # print(f"substring={substring!r} separators_set={separators_set!r}")
            if substring in separators_set:
                flush_word()
                segments.append(substring)
                s = s[length:]
                break
        else:
            # slice on a bytes object gives you back a bytes object.
            # s[0] on a bytes object gives you back an int.
            word.append(s[:1])
            s = s[1:]
    flush_word()

    return _toy_multisplit_as_pairs(segments, empty)

# --8<-- end big toy_multisplit --8<--

def split(*separators, strip=False):
    """
    Creates a converter that splits a string on the separators,
    with big.multisplit's semantics: all separators split in one
    pass (longest match wins), and adjacent separators count as
    one.  With no separators, splits on whitespace.  strip=True
    also strips leading and trailing separators from the string.
    """
    for separator in separators:
        if not (isinstance(separator, str) and separator):
            raise ConfigurationError(
                f"split() separators must be nonempty strings, "
                f"not {_r(separator)}")

    if not separators:
        def split(value):
            return value.split()
    else:
        def split(value):
            # The snippet retains every separator. Collapse adjacent ones,
            # preserving empty boundary fields unless strip was requested.
            texts = [text for text, _ in toy_multisplit(value, separators)]
            last = len(texts) - 1
            values = [text for i, text in enumerate(texts)
                      if text or i == 0 or i == last]
            if strip:
                if values and not values[0]:
                    del values[0]
                if values and not values[-1]:
                    values.pop()
            return values
    split.recipe = True
    return split


class Validator:
    """Convert then validate, or validate a value already converted by a reader.

    Subclasses implement validate(value), returning the accepted value (possibly
    adjusted, e.g. clamped) or raising ValueError. It must not reconvert input.
    """
    recipe = True

    def __init__(self, converter):
        self.converter = converter

    def __call__(self, value):
        return self.validate(self.converter(value))

    def validate(self, value):
        raise NotImplementedError


class ChoiceValidator(Validator):
    __name__ = 'validate'

    def __init__(self, converter, values):
        super().__init__(converter)
        self.values = values
        self.sentence = converter is boolean

    def validate(self, value):
        if value not in self.values:
            allowed = ', '.join(repr(v) for v in self.values)
            raise ValueError(f"must be one of {allowed}")
        return value

    def completions(self, prefix):
        return tuple(s for s in map(str, self.values) if s.startswith(prefix))


def validate(*values, type=None):
    """
    Creates a converter that only accepts the given values.  The
    operand is converted with `type` (default: the type of the
    values, which must be homogeneous) and must equal one of them.
    """
    if not values:
        raise ConfigurationError("validate() requires at least one value")
    if type is None:
        types = {v.__class__ for v in values}
        if len(types) > 1:
            raise ConfigurationError(
                f"validate() called with non-homogeneous values "
                f"{_r(values)}; pass type= to disambiguate")
        type = values[0].__class__

    if type is bool:
        type = boolean          # CLI text uses the boolean language, not truthiness
    return ChoiceValidator(type, values)


class RangeValidator(Validator):
    __name__ = 'validate_range'

    def __init__(self, converter, start, stop, clamp):
        super().__init__(converter)
        self.start = start
        self.stop = stop
        self.clamp = clamp

    def validate(self, value):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("must be finite")
        if self.start <= value <= self.stop:
            return value
        if self.clamp:
            if value < self.start:
                return self.start
            if value > self.stop:
                return self.stop
        # Unordered values such as NaN cannot be clamped to a nearest bound.
        raise ValueError(f"must be in range {self.start}..{self.stop}")


def validate_range(start, stop=None, *, type=None, clamp=False):
    """
    Creates a converter that checks start <= value <= stop.  With
    one argument, the range runs between zero and that bound, inclusive.
    clamp=True pins
    out-of-range values to the nearest bound instead of erroring.
    Non-finite floats (NaN and either infinity) are rejected even when
    clamping is enabled or the bounds are infinite.
    """
    if stop is None:
        start, stop = start.__class__(0), start
        if start > stop:
            start, stop = stop, start
    if type is None:
        type = start.__class__

    return RangeValidator(type, start, stop, clamp)


_TRUTHY = frozenset(('true', 'yes', 'on', '1'))
_FALSY = frozenset(('false', 'no', 'off', '0'))


def boolean(text):
    """
    The boolean language (Larry, 2026-09-11, click's): true/yes/on/1
    and false/no/off/0, any case; nothing else--never truthiness,
    under which bool('false') is True.  Every boolean read from TEXT
    goes through here: a `bool` operand, a required boolean option's
    oparg, `--flag=VALUE`, a boolean Literal/validate, a row of
    read_iterable/read_csv.  (A mapping--config, read_mapping--holds a
    boolean as a bool constant instead, and nothing else.)
    """
    lowered = text.strip().lower()
    if lowered in _TRUTHY:
        return True
    if lowered in _FALSY:
        return False
    raise ValueError("expected true/false, yes/no, on/off, or 1/0")
boolean.sentence = True         # its refusal reads without parentheses


def verbatim(text):
    """
    The operand exactly as the shell handed it over, whatever it looks
    like.  A verbatim slot takes the next token without asking whether
    it's an option, so `count: verbatim` accepts -5 and `*args: verbatim`
    takes the rest of the line for another program (tron run ...):

        @app.command()
        def run(*args: verbatim): ...

    The rule (Larry, 2026-09-09): once a verbatim *args has taken its
    first token, nothing later on the line is an option, and `--` is
    taken like any other token.  Before that, `--` is the usual marker.
    """
    return text


def counter(delta=1, clamp=None):
    """
    Creates a repeatable flag-like option that accumulates: it starts
    at the parameter's own default, and every occurrence adds `delta`.
    The classic is `-v -v -v` with the default `delta=1`, giving 3.

    `delta` needn't be a number--anything the running value supports
    with `+` works, so `counter('ba')` on a parameter defaulting to
    'a' spells 'a', 'aba', 'ababa'.

    `clamp` (default None: no clamping) is a BARRIER the value stops
    on, approached from either side--so it caps a counter that climbs
    (`counter(1, 2)` gives 1, 2, 2, 2...) and floors one that falls
    (`counter(-1, 0)` stops dead at 0).  No direction to declare, and
    nothing numeric assumed when you don't use it.
    """

    class Counter(MultiOption):
        recipe = True

        def __init__(self, default):
            self.value = default

        def option(self):
            value = self.value
            new_value = value + delta
            if clamp is not None:
                # the barrier: pin the value when this step would
                # carry it ACROSS clamp, whichever way it's heading
                is_greater = (value <= clamp) and (new_value > clamp)
                is_less = (value >= clamp) and (new_value < clamp)
                if is_greater or is_less:
                    new_value = clamp
            self.value = new_value

        def __call__(self):
            return self.value
    Counter.__name__ = 'counter'
    return Counter


class ProcessStream:
    """
    The safe wrapper file() puts around a process-standard stream
    (sys.stdin or sys.stdout, spelled '-' on the command line).
    Everything delegates to the stream, so it reads and writes
    like the file it stands in for--but close() FLUSHES and goes
    inert, and so does leaving a `with` block.  The stream
    belongs to the process, not to one command line; your
    function gets one uniform contract: whatever file() hands
    you, you may close.
    """
    def __init__(self, stream):
        self._stream = stream
        self._closed = False

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def __iter__(self):
        return iter(self._stream)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        # close() promises a flush--an inert close that skipped
        # it would silently lose buffered output
        if not self._closed:
            self._closed = True
            try:
                self._stream.flush()
            except (OSError, ValueError):
                pass

    @property
    def closed(self):
        return self._closed

    def __repr__(self):
        return f'<ProcessStream {self._stream!r}>'


def file(mode='r', *, buffering=-1, encoding=None, errors=None,
         newline=None, opener=None):
    """
    Creates a converter that opens its argument with open(),
    passing these arguments along (open()'s parameters, spelled
    out; closefd is omitted because it's only legal for file
    descriptors, and this converter always opens a path).

    '-' means the process-standard stream instead: sys.stdin for
    reading modes, sys.stdout for writing modes ('b' modes get
    the .buffer layer), wrapped in ProcessStream so close() is
    safe.  '-' with a '+' mode refuses--the standard streams
    aren't read-write.  (And /dev/stderr needs no convention:
    it's a path, so the ordinary open() branch handles it.)
    """
    reads = 'r' in mode and '+' not in mode
    writes = (('w' in mode or 'a' in mode or 'x' in mode)
              and '+' not in mode)

    def file_converter(value):
        if value == '-':
            if reads:
                stream = sys.stdin
            elif writes:
                stream = sys.stdout
            else:
                raise ValueError(
                    f"can't open '-' with mode {_r(mode)} (the "
                    f"standard streams aren't read-write)")
            if 'b' in mode:
                stream = stream.buffer
            return ProcessStream(stream)
        try:
            return open(value, mode, buffering=buffering,
                        encoding=encoding, errors=errors,
                        newline=newline, opener=opener)
        except OSError as e:
            raise ValueError(
                f"can't open {_r(value)}: {e.strerror or e}") from None
    file_converter.__name__ = 'file'
    if opener is None:
        file_converter.recipe = True
    return file_converter


class Subscriptable(type):
    """
    v1's crazy science magic, restored for Python 3.6:
    accumulator[int] parameterizes via a metaclass __getitem__,
    because __class_getitem__ (PEP 560) only exists from 3.7.
    The metaclass serves every version, so it's the ONLY spelling.
    """
    def __getitem__(cls, types):
        return cls._parameterize(types)


def accumulator_option(types):
    "accumulator[...]'s option(): one operand per type, appended."
    names = [f'v{i}' for i in range(len(types))]
    params = ', '.join(f'{n}: _t{i}' for i, n in enumerate(names))
    namespace = {f'_t{i}': t for i, t in enumerate(types)}
    payload = names[0] if len(names) == 1 else f'({", ".join(names)})'
    exec(f'def option(self, {params}):\n'
         f'    self.values.append({payload})', namespace)
    return namespace['option']


class accumulator(MultiOption, metaclass=Subscriptable):
    """
    A repeatable option collecting values into a list.  Subscript
    for types: accumulator[int] collects ints; accumulator[int, str]
    collects (int, str) tuples, two operands per occurrence.

    list[T] is sugar for accumulator[T]--one repeatable-list
    mechanism, spelled either way.
    """

    def __init__(self, default):
        self.values = list(default) if default else []

    def option(self, value):
        self.values.append(value)

    def __call__(self):
        return self.values

    @classmethod
    def _parameterize(cls, types):
        if not isinstance(types, tuple):
            types = (types,)
        sub = Subscriptable('accumulator', (cls,),
                             {'option': accumulator_option(types)})
        sub.recipe = True
        return sub


class mapping(MultiOption, metaclass=Subscriptable):
    """
    A repeatable option collecting KEY=VALUE pairs into a dict:
    --define KEY=VALUE.  ONE operand per occurrence, split on the
    first '='.  Subscript for the halves' types: mapping[str, int]
    maps strs to ints.

    dict[K, V] is sugar for mapping[K, V]--one repeatable-dict
    mechanism, spelled either way; the config layer reads it from a
    dict, the command line from KEY=VALUE tokens.
    """
    # the reader (config layer) hands these a whole dict, not a
    # sequence of occurrences; the two halves' converters live on
    # the parameterized subclass (below), invisible to the fold's
    # single-operand protocol but caught by the recipe fingerprint.
    mapping = True
    _key_converter = staticmethod(str)
    _value_converter = staticmethod(str)

    def __init__(self, default):
        self.values = dict(default) if default else {}

    def option(self, item):
        key_text, equals, value_text = item.partition('=')
        if not equals:
            raise ValueError(f"{_r(item)}: expected KEY=VALUE")
        key = self._key_converter(key_text)
        if key in self.values:
            raise ValueError(f"key {_r(key_text)} defined more than once")
        self.values[key] = self._value_converter(value_text)

    def __call__(self):
        return self.values

    @classmethod
    def _parameterize(cls, types):
        if not isinstance(types, tuple) or len(types) != 2:
            raise TypeError("mapping[...] needs exactly a key type and "
                            "a value type (one KEY=VALUE per occurrence)")
        key_type, value_type = types
        sub = Subscriptable('mapping', (cls,),
                             {'_key_converter': staticmethod(key_type),
                              '_value_converter': staticmethod(value_type)})
        sub.recipe = True
        return sub
