#!/usr/bin/env python3
#
# appeal/load.py
# Part of Appeal 1.0.
# Copyright 2021-2026 by Larry Hastings
#
# read_mapping and read_iterable: the third and fourth consumers of
# the Plan tree.  The same signature that defines a command-line
# grammar reads a config file: parameters pull values by name from a
# mapping (or by position from a sequence), converters apply, groups
# recurse into sub-mappings/sub-sequences. Supplied values enter an Invocation;
# absent parameters remain absent so Python applies its own defaults.
#
# Input syntax is independent of the command-line grammar. Invocation owns the
# shared Python call assembly for these readers and the CLI backend.
# _Reader first builds and checks the nested call structure, then resolves
# supplied values. Each row is its own call, not part of a batch transaction.
#
# Converter mappings are nested by default. @app.flattened() explicitly
# places a converter's fields at its parent's level; input shape is never
# guessed from whichever keys happen to be present.

from collections.abc import Mapping, Sequence

from .frontend import build_plan
from .frontend import Terminal, NO_DEFAULT, Plan, Nullary, Value, Slot
from .converters import boolean, Validator
from .backend import Invocation, DeferredValue
from . import (
    AppealConfigurationError, AppealDataError, is_option, _r, escaped,
    )


class ConfigValue(DeferredValue):
    "A typed config assignment, converted only if it survives argv overlay."

    def __init__(self, target, raw, path, strict):
        self.target = target
        self.raw = raw
        self.path = path
        self.strict = strict
        self.done = False

    def resolve(self):
        if self.done:
            return
        target = self.target
        try:
            if isinstance(target, Slot):
                self.value = _convert(target.child.converter, self.raw, self.path)
            elif target.is_flag:
                _read_bool(self.raw, self.path)
                self.value = target.present
            else:
                reader = _Reader(self.strict)
                value = reader.option(target, self.raw, self.path)
                self.value = value()
        except (AppealDataError, ValueError, TypeError) as error:
            param = error.param if isinstance(error, AppealDataError) else None
            raise AppealDataError(f"config: {error}",
                                  param=param or target.name) from None
        self.done = True


def _fail(message, path):
    # the error carries the innermost parameter's name as its param
    # (structural provenance: the config layer names the key it
    # blames from this, never from the message text)
    where = f" (at {path})" if path else ""
    param = path.rpartition('.')[2] if path else None
    raise AppealDataError(f"{message}{where}", param=param)


def _sub(path, name):
    return f'{path}.{name}' if path else name


def _is_sequence(value):
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes))


def _read_bool(value, path):
    """
    A flag read from a mapping (a config file, read_mapping): a bool
    constant, True or False, and nothing else (Larry, 2026-09-11)--
    the boolean LANGUAGE is for text sources.
    """
    if isinstance(value, bool):
        return value
    _not_a_constant(value, path)


_LEAF_TYPES = {int: ('an int', (int,)),
               float: ('a float', (int, float)),
               complex: ('a complex', (int, float, complex))}


def _is_path_class(converter):
    return converter in _path_classes()


def _path_classes():
    import sys
    pathlib = sys.modules.get('pathlib')
    if pathlib is None:
        return ()
    return tuple(getattr(pathlib, name) for name in
                 ('PurePath', 'PurePosixPath', 'PureWindowsPath',
                  'Path', 'PosixPath', 'WindowsPath'))


def _wrong_type(label, value, path):
    param = path.rpartition('.')[2] if path else None
    raise AppealDataError(f"{_r(path)} expected {label}, not {_r(value)}",
                          param=param)


def _not_a_constant(value, path):
    # Larry's wording (2026-09-11): the key first, no "(at ...)" suffix
    param = path.rpartition('.')[2] if path else None
    raise AppealDataError(f"{_r(path)} expected True or False, not {_r(value)}",
                          param=param)


def _convert(converter, value, path, text=False):
    """
    One value through its converter.  `text`: the value came from a
    row of text (read_iterable, read_csv), where a boolean is spelled
    in the boolean language; from a mapping it's a bool constant.
    """
    if converter is bool or converter is boolean:
        if isinstance(value, bool):
            return value
        if text and isinstance(value, str):
            try:
                return boolean(value)
            except ValueError as e:
                _fail(f"can't convert {value!r}, {e}", path)
        _not_a_constant(value, path)
    if converter is str and not isinstance(value, str):
        # the identity terminal: an unannotated parameter reading
        # typed data keeps the type (v1--str() would mangle a TOML
        # float into its repr)
        return value
    if not text:
        # a mapping is TYPED data (Larry, 2026-09-11): a leaf gets its
        # own type, never a string to convert--'1' for an int refuses
        expected = _LEAF_TYPES.get(converter)
        if expected is None and _is_path_class(converter):
            expected = ('a path', (str,) + _path_classes())
        if expected is not None:
            label, types = expected
            if not isinstance(value, types) or isinstance(value, bool):
                _wrong_type(label, value, path)
            return converter(value)
    try:
        if isinstance(converter, Validator):
            value = _convert(converter.converter, value, path, text)
            return converter.validate(value)
        return converter(value)
    except (ValueError, TypeError) as e:
        name = getattr(converter, '__name__', 'converter')
        why = f': {e}' if str(e) else ''
        _fail(f"can't convert {value!r} (not a valid {name}{why})",
              path)


def _atomic_option_value(o, value, path, text=False):
    "Convert an option without a child Plan; _Reader builds child calls."
    assert o.child is None
    if o.is_flag:
        return _read_bool(value, path)
    if isinstance(o, Nullary):
        return o.converters[0]() if _read_bool(value, path) else o.default
    if isinstance(o, Value):
        if len(o.converters) == 1:
            return _convert(o.converters[0], value, path, text)
        if not _is_sequence(value) or len(value) != len(o.converters) - 1:
            _fail(f"expected a sequence of {len(o.converters) - 1}", path)
        converted = [_convert(c, v, path, text)
                     for c, v in zip(o.converters[1:], value)]
        if o.converters[0] is tuple:
            return tuple(converted)
        return o.converters[0](*converted)
    if getattr(o.converters[0], 'mapping', False):
        # the mapping MultiOption (dict[K, V]'s mechanism): config
        # supplies a whole dict, not KEY=VALUE tokens, so read it as
        # one--the K/V converters live on the parameterized class
        if not isinstance(value, Mapping):
            _fail(f"expected a mapping, got {value!r}", path)
        cls = o.converters[0]
        return {_convert(cls._key_converter, k, path, text):
                _convert(cls._value_converter, v, path, text)
                for k, v in value.items()}
    # Option classes: init/option/render, driven by the mapping's
    # shapes.  arity 1: a scalar per occurrence; arity k: a
    # k-sequence; arity 0: a count.  An Option reads a sequence of
    # occurrences.
    cls = o.converters[0]
    element_converters = o.converters[1:]
    arity = len(element_converters)

    def occurrence_args(occurrence, where):
        if arity == 0:
            return ()
        if arity == 1:
            # an occurrence is a sequence of its arguments; for one
            # argument the bare value is accepted too
            if _is_sequence(occurrence) and len(occurrence) == 1:
                occurrence = occurrence[0]
            return (_convert(element_converters[0], occurrence, where, text),)
        if not _is_sequence(occurrence) or len(occurrence) != arity:
            _fail(f"expected a sequence of {arity}", where)
        return tuple(_convert(c, v, where, text)
                     for c, v in zip(element_converters, occurrence))

    if arity == 0:
        if not isinstance(value, int) or value < 0:
            _fail(f"expected a count, got {value!r}", path)
        occurrences = [()] * value
    elif _is_sequence(value):
        occurrences = list(value)
    else:
        _fail(f"expected a sequence of occurrences, got {value!r}", path)

    instance = cls()
    instance.init(o.default)
    for occurrence in occurrences:
        instance.option(*occurrence_args(occurrence, path))
    return instance()


def _vet_keys(plan, mapping, path):
    "Every key must belong to this explicitly declared mapping level."
    claimed = plan.mapping_fields
    for key in mapping:
        if key not in claimed:
            _fail(f"unrecognized key {key!r}", path)


class _InputValue(DeferredValue):
    """A supplied leaf or atomic option, not yet converted.

    Keeping its conversion arguments here lets the reader check the entire
    call structure before any user converter runs.
    """

    def __init__(self, convert, *arguments):
        self.convert = convert
        self.arguments = arguments
        self.done = False

    def resolve(self):
        if not self.done:
            self.value = self.convert(*self.arguments)
            self.done = True


class _Reader:
    """Build structured-input Invocation trees without running converters.

    Mapping boundaries validate names; sequences assign input positions.
    Neither operation invokes user code. Invocation owns execution and
    parameter-declaration order. A reader holds input policy, not call state.
    """

    def __init__(self, strict):
        self.strict = strict

    def child(self, plan, value, path, text=False):
        if isinstance(value, Mapping):
            # A nested mapping is typed data even inside a text row.
            return self.mapping(plan, value, path)
        if _is_sequence(value):
            return self.sequence(plan, list(value), path, text)
        if plan.minimum <= 1 and (plan.maximum is None or plan.maximum >= 1):
            return self.sequence(plan, [value], path, text)
        _fail(f"expected a mapping or a sequence, got {value!r}", path)

    def operand(self, child, value, path, text):
        if isinstance(child, Terminal):
            return _InputValue(_convert, child.converter, value, path, text)
        return self.child(child, value, path, text)

    def option(self, rule, value, path, text=False):
        if rule.child is not None:
            return self.child(rule.child, value, path, text)
        return _InputValue(_atomic_option_value, rule, value, path, text)

    def mapping(self, plan, mapping, path='', text=False, boundary=True):
        # Flat nested input borrows its parent's mapping: siblings' keys
        # belong to that parent, so only actual mapping boundaries vet keys.
        # Resolve the declared layout even when unknown keys are ignored:
        # conflicting flattened names are configuration errors, not input policy.
        plan.mapping_fields
        if self.strict and boundary:
            _vet_keys(plan, mapping, path)
        invocation = Invocation(plan)
        values = invocation
        for slot in plan.slots:
            here = _sub(path, slot.name)
            child = slot.child
            if slot.repeat:
                value = mapping.get(slot.name, ())
                if not _is_sequence(value):
                    _fail(f"expected a sequence, got {value!r}", here)
                values[slot.name] = [
                    self.operand(child, item, here, text) for item in value]
            elif isinstance(child, Plan) and child.flattened:
                if (slot.default is NO_DEFAULT
                        or child.mapping_fields.keys() & mapping.keys()):
                    values[slot.name] = self.mapping(
                        child, mapping, path, text, boundary=False)
            elif slot.name in mapping:
                values[slot.name] = self.operand(
                    child, mapping[slot.name], here, text)
            elif isinstance(child, Terminal):
                if slot.default is NO_DEFAULT:
                    _fail(f"required key {slot.name!r} is missing", path)
            elif slot.default is NO_DEFAULT:
                # Invocation supplies missing required descendants at prepare.
                invocation.child(slot.name)

        for rule in plan.options:
            if rule.child is not None and rule.child.flattened:
                if (rule.required
                        or rule.child.mapping_fields.keys() & mapping.keys()):
                    invocation[rule.name] = self.mapping(
                        rule.child, mapping, path, text, boundary=False)
            elif rule.name in mapping:
                invocation[rule.name] = (
                    self.option(rule, mapping[rule.name],
                                _sub(path, rule.name), text))
            elif rule.required:
                _fail(f"missing option {rule.name!r}", path)
        return invocation

    def sequence(self, plan, items, path='', text=False):
        trailing = [slot for slot in plan.slots if slot.trailing]
        split = len(items) - len(trailing)
        reserved = items[split:] if trailing else []
        body = items[:split] if trailing else items

        # Sequence arity is in items, not CLI tokens: a nested call takes
        # one item containing its mapping/sequence.
        slots = [slot for slot in plan.slots if not slot.trailing]
        required_after = [0] * (len(slots) + 1)
        for index in range(len(slots) - 1, -1, -1):
            required_after[index] = (
                required_after[index + 1] + bool(slots[index].required))
        invocation = Invocation(plan)
        values = invocation
        offset = 0
        for index, slot in enumerate(slots):
            here = _sub(path, slot.name)
            remaining = len(body) - offset
            if slot.repeat:
                take = max(0, remaining - required_after[index + 1])
                values[slot.name] = [
                    self.operand(slot.child, value, here, text)
                    for value in body[offset:offset + take]]
                offset += take
                continue
            if not slot.required and remaining <= required_after[index + 1]:
                continue
            if offset >= len(body):
                _fail(f"ran out of values ({slot.name!r} is next)", path)
            values[slot.name] = self.operand(
                slot.child, body[offset], here, text)
            offset += 1

        if offset < len(body):
            _fail(f"{len(body) - offset} leftover value(s)", path)
        for slot, value in zip(trailing, reserved):
            values[slot.name] = self.operand(
                slot.child, value, _sub(path, slot.name), text)
        for rule in plan.options:
            if rule.required:
                _fail(f"missing option {rule.name!r}", path)
        return invocation

def _read_group(plan, mapping, path, strict, boundary=True, text=False):
    reader = _Reader(strict)
    invocation = reader.mapping(plan, mapping, path, text, boundary)
    return invocation()


def _read_sequence(plan, items, path, strict, text=False):
    reader = _Reader(strict)
    invocation = reader.sequence(plan, items, path, text)
    return invocation()


def _read_fold(cls, data, strict, text=False, decorations=None):
    """
    An Option subclass as the callable: the protocol, read-side--
    init(default) once, option() per occurrence (an Option reads
    a sequence of occurrences), render() produces the value.
    """
    plan = build_plan(cls.option, name=cls.__name__, method_of=cls.__name__,
                      decorations=decorations)
    # an Option reads a sequence of occurrences
    if not _is_sequence(data):
        raise AppealDataError(
            f"{escaped(cls.__name__)} repeats; read it from a sequence "
            f"of occurrences, got {escaped(type(data).__name__)}")
    reader = _Reader(strict)
    invocations = []
    for index, occurrence in enumerate(data):
        path = f'{cls.__name__}[{index}]'
        if isinstance(occurrence, Mapping):
            invocation = reader.mapping(plan, occurrence, path)
        elif _is_sequence(occurrence):
            invocation = reader.sequence(plan, list(occurrence), path, text)
        else:
            _fail(f"expected a mapping or a sequence, got "
                  f"{occurrence!r}", path)
        invocation.prepare()
        invocations.append(invocation)
    # No instance construction, init, or option call until every occurrence's
    # call structure has been checked. The receiver belongs to each Invocation.
    instance = cls()
    instance.init(None)
    for invocation in invocations:
        invocation.plan_self = instance
        invocation()
    return instance()


def read_mapping(callable, mapping, *, strict=True):
    """
    Call `callable` with values pulled from `mapping` by parameter
    name, converted per its signature--the command-line metaphor
    pointed at a config file.  Groups (converter annotations) read
    a sub-mapping under their parameter's name. @app.flattened() opts a
    converter into reading at the parent's level instead (use that app's
    reader or its built Plan). Defaults fill absent keys. An unknown key
    at the current mapping level raises (ruled 2026-08-29, Larry confirmed 2026-09-18:
    fail loud by default);
    strict=False ignores such keys instead--for reading a slice of
    somebody else's document.  An Option subclass folds: it reads
    a sequence of occurrences, option() per element.
    """
    if is_option(callable):
        return _read_fold(callable, mapping, strict)
    plan = callable if isinstance(callable, Plan) else build_plan(callable)
    if not isinstance(mapping, Mapping):
        raise AppealDataError(
            f"read_mapping needs a mapping, got {escaped(type(mapping).__name__)}")
    return _read_group(plan, mapping, '', strict)


def _reject_unfeedable(plan):
    "read_iterable/read_csv can't position-feed names (v1's corpus)."
    for slot in plan.slots:
        if slot.trailing:
            raise AppealConfigurationError(
                f"read_iterable can't position-feed keyword-only "
                f"parameter {_r(slot.name)}")
    for o in plan.options:
        raise AppealConfigurationError(
            f"read_iterable can't position-feed keyword-only "
            f"parameter {_r(o.name)}")
    if plan.var_keyword:
        raise AppealConfigurationError(
            f"read_iterable can't position-feed keyword-only "
            f"parameter {_r(plan.var_keyword)}")


def read_iterable(callable, iterable, *, strict=True):
    """
    Call `callable` once per row of `iterable`, values pulled by
    position within each row; returns the list of results.  Empty
    rows are skipped.  Keyword-only parameters (and **kwargs) can't
    be position-fed and are configuration errors (v1's corpus).
    strict= governs nested mappings inside rows, as in read_mapping.
    """
    plan = callable if isinstance(callable, Plan) else build_plan(callable)
    _reject_unfeedable(plan)
    results = []
    for row in iterable:
        if not row:
            continue
        results.append(_read_sequence(plan, list(row), '', strict, text=True))
    return results


def read_csv(callable, reader, *, first_row_map=None, strict=True):
    """
    read_iterable for csv.reader-style input: the first row is the
    headings.  Without first_row_map the headings are discarded and
    rows feed positionally; with it, each heading maps to a
    parameter name and rows feed read_mapping-style (strict= as in
    read_mapping).
    """
    plan = callable if isinstance(callable, Plan) else build_plan(callable)
    rows = iter(reader)
    try:
        headings = next(rows)
    except StopIteration:
        return []
    if first_row_map is None:
        _reject_unfeedable(plan)
        return [_read_sequence(plan, list(row), '', strict, text=True)
                for row in rows if row]
    try:
        names = [first_row_map[h] for h in headings]
    except KeyError as e:
        raise AppealDataError(
            f"read_csv: heading {_r(e.args[0])} isn't in first_row_map")
    return [_read_group(plan, dict(zip(names, row)), '', strict, text=True)
            for row in rows if row]
