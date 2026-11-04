#!/usr/bin/env python3
#
# appeal/backend.py
# Part of Appeal 1.0.
#
# The back end: consumes the Plan.  build_converters turns Plans into the
# live Converter subclasses; the Engine runs a command line
# through them (parcel + convert + dispatch).  The front end
# (appeal/frontend.py) produces the Plan.

import sys as _sys
from _collections import deque

from . import converters, frontend
from . import (quoted, escaped, painted, _r, ConfigurationError,
               AppealError, DataError, UsageError, did_you_mean)


class DeferredValue:
    "Input-specific conversion record: resolve() makes its value available."
    __slots__ = ()

    def __call__(self):
        self.resolve()
        return self.value


class ConverterError(DataError):
    "A child converter rejected its input; the CLI translates this to UsageError."


class Invocation:
    """One prospective Python call, supplied by parameter name.

    Each call owns its mapping; supplied Python objects are not copied.
    Omission is absence, never an inserted default. A *args parameter holds
    a sequence; extra keywords are individual mapping entries, not a dict
    stored under the **kwargs parameter's name. The shared Plan owns routing.

    Values can be ordinary objects, deferred input records, or child
    Invocations. Execution resolves temporary arguments, not these entries.
    'plan_self' is the receiver for a method Plan, separate from supplied input.
    """

    def __init__(invocation, plan, *, self=None):
        invocation.plan = plan
        invocation._arguments = {}
        invocation.plan_self = self

    def __getitem__(self, name):
        return self._arguments[name]

    def __setitem__(self, name, value):
        if (not isinstance(name, str)
                or (name not in self.plan.named_parameters and not self.plan.var_keyword)):
            raise KeyError(name)
        self._arguments[name] = value

    def __delitem__(self, name):
        del self._arguments[name]

    def __iter__(self):
        return iter(self._arguments)

    def __len__(self):
        return len(self._arguments)

    def __contains__(self, name):
        return name in self._arguments

    def get(self, name, default=None):
        return self._arguments.get(name, default)

    def setdefault(self, name, default=None):
        if name not in self:
            self[name] = default
        return self[name]

    def keys(self):
        return self._arguments.keys()

    def items(self):
        return self._arguments.items()

    def values(self):
        return self._arguments.values()

    def update(*args, **kwargs):
        # Positional-only receiver/source without requiring Python 3.8 syntax:
        # keywords such as 'self' and 'other' are supplied parameter names.
        if not 1 <= len(args) <= 2:
            raise TypeError('update expects at most one positional source')
        self = args[0]
        other = args[1] if len(args) == 2 else ()
        entries = other.items() if hasattr(other, 'items') else other
        for name, value in entries:
            self[name] = value
        for name, value in kwargs.items():
            self[name] = value

    def _gap(self, missing, following):
        raise DataError(
            f"positional gap: {_r(missing)} is omitted before {_r(following)}",
            param=missing)

    def _bindings(self):
        """Yield (keyword, value), using None for positional delivery.

        Validation and assembly share these rules. No converters run here.
        After an omitted positional default, later values must use keywords;
        positional-only values and nonempty *args cannot cross that gap.
        """
        values = self._arguments
        gap = None
        for parameter in self.plan.signature.parameters.values():
            name, kind = parameter.name, parameter.kind
            if kind is frontend.VAR_POSITIONAL:
                repeated = values.get(name, ())
                if repeated and gap is not None:
                    self._gap(gap, name)
                for value in repeated:
                    yield None, value
                continue
            if kind is frontend.VAR_KEYWORD:
                continue
            if name not in values:
                if parameter.default is frontend.empty:
                    raise DataError(f"missing argument {_r(name)}", param=name)
                if kind in (frontend.POSITIONAL_ONLY, frontend.POSITIONAL_OR_KEYWORD):
                    gap = gap or name
                continue
            value = values[name]
            if kind in (frontend.POSITIONAL_ONLY, frontend.POSITIONAL_OR_KEYWORD):
                if gap is None:
                    yield None, value
                elif kind is frontend.POSITIONAL_ONLY:
                    self._gap(gap, name)
                else:
                    yield name, value
            else:
                assert kind is frontend.KEYWORD_ONLY
                yield name, value
        for name, value in values.items():
            if name not in self.plan.named_parameters:
                yield name, value

    def child(self, name):
        """Retrieve or open one positional child call; never execute it.

        Mapping lookup itself never creates children. A supplied concrete
        value cannot also be a child call; repeated children are supplied
        explicitly as the *args parameter's sequence.
        """
        slot = self.plan.slots_by_name.get(name)
        if slot is None or slot.repeat or isinstance(slot.child, frontend.Terminal):
            raise KeyError(name)
        if name not in self:
            self[name] = Invocation(slot.child)
        value = self[name]
        if not isinstance(value, Invocation):
            raise DataError(f"parameter {_r(name)} already has a supplied value",
                            param=name)
        return value

    def _invocations(self):
        "Yield (parameter name, Invocation) pairs, including those in *args."
        parameters = self.plan.signature.parameters
        for name, value in self._arguments.items():
            parameter = parameters.get(name)
            if parameter is not None and parameter.kind is frontend.VAR_POSITIONAL:
                for item in value:
                    if isinstance(item, Invocation):
                        yield name, item
            elif isinstance(value, Invocation):
                yield name, value

    def _populate(self):
        "Create missing required Invocations throughout the call tree."
        for slot in self.plan.slots:
            # CLI promotion does not change Python's default/omission rules.
            if (slot.default is frontend.NO_DEFAULT and not slot.repeat
                    and not isinstance(slot.child, frontend.Terminal)):
                if slot.name not in self:
                    self.child(slot.name)
        for name, invocation in self._invocations():
            invocation._populate()

    def validate(self):
        "Check the current call tree without modifying it or running converters."
        for binding in self._bindings():
            pass
        for name, invocation in self._invocations():
            try:
                invocation.validate()
            except DataError as error:
                raise DataError(f"{error} (at {name})",
                                param=error.param) from None

    def prepare(self):
        "Open missing required calls, then validate the tree without executing it."
        self._populate()
        self.validate()

    def __call__(self):
        """Prepare and execute, retaining the original call-construction state.

        Resolve inputs in parameter declaration order, including *args elements
        in their supplied order, followed by extra keywords in insertion order.
        Every call prepares again: the mapping and its children remain mutable,
        so an earlier preparation is not a cached promise of readiness.
        """
        self.prepare()

        def resolve(value):
            if isinstance(value, DeferredValue):
                return value()
            if isinstance(value, Invocation):
                try:
                    return value()
                except (ValueError, TypeError) as error:
                    name = getattr(value.plan.callable, '__name__', 'converter')
                    raise ConverterError(
                        f"not a valid {escaped(name)}: {escaped(error or name)}") from None
            return value

        args, kwargs = [], {}
        for keyword, value in self._bindings():
            if keyword is None:
                args.append(value)
            else:
                kwargs[keyword] = value
        for index, value in enumerate(args):
            args[index] = resolve(value)
        for name, value in kwargs.items():
            kwargs[name] = resolve(value)
        return self.plan(self.plan_self, args, kwargs)

class ArgumentInstruction:
    """
    A positional operand.  A leading-dash token here is an OPTION.  A
    trailing Argument (a bounded parameter after an absorbing group) instead
    draws from its owner's end-pocket. Invocation chooses Python delivery.
    """
    __slots__ = ('owner', 'name', 'converter', 'required', 'slot', 'trailing',
                 'repeat')
    def __init__(self, owner, name, converter, *, required, trailing=False,
                 repeat=False):
        self.owner = owner
        self.name = name
        self.converter = converter
        self.required = required
        self.slot = name
        self.trailing = trailing
        self.repeat = repeat


class OptionInstruction:
    """
    Registers all of an option's `strings` against an already-built owner.
    The converter is always explicit (pulled from the callable's annotation)
    and tells the runtime how the option behaves: `bool` -> a flag (presence,
    stores `not default`, no oparg); a MultiOption class -> accumulate; a
    Converter class -> a converter-group option; anything else -> a value
    option (`--units F`: raw-grab one oparg, convert).  One binding is shared
    across the strings (so -v and --verbose feed the same MultiOption).
    """
    __slots__ = ('owner', 'name', 'converter', 'strings', 'rule')
    def __init__(self, owner, name, converter, strings, rule):
        self.owner = owner
        self.name = name
        self.converter = converter
        self.strings = strings
        self.rule = rule                # the plan's OptionRule: default,
                                        # presence value, fold shape
    def register(self, processor, overwrite=True):
        conv = self.converter
        owner = Owner(self.owner)
        if conv is bool:
            binding = LiveBinding(owner, self.name, self.rule.present, self.rule)
        elif isinstance(conv, type) and issubclass(conv, Converter):
            binding = GroupBinding(owner, self.name, conv, self.strings,
                                   self.rule)
        else:
            binding = ValueBinding(owner, self.name, conv, self.rule)
        for string in self.strings:
            if overwrite or string not in processor.handlers:
                processor.handlers[string] = binding


class PreOptionInstruction:
    "Registers a conjure: fire before the converter exists to summon one."
    __slots__ = ('owner', 'string', 'name', 'slot', 'converter_cls',
                 'converter', 'factory', 'chain', 'rule')
    def __init__(self, owner, string, name, slot, converter_cls, rule,
                 converter=None, factory=None, chain=None):
        self.owner = owner
        self.string = string
        self.name = name
        self.slot = slot
        self.converter_cls = converter_cls
        self.rule = rule                    # the child plan's OptionRule
        self.converter = converter          # set -> a value option (forward
                                            # oparg); None -> a flag (conjure)
        self.factory = factory              # set -> a fold option (counter/
                                            # accumulator/mapping on the group)
        self.chain = chain                  # set -> the option lives on a
                                            # NESTED positional-slot group; the
                                            # chain is [(slot, cls), ...] from
                                            # this converter down to that group
    def register(self, processor, overwrite=True):
        if not overwrite and self.string in processor.handlers:
            return                          # first-wins (announce-first)
        # the owner is conjured (a chain of them for a nested group); the
        # option itself is the ORDINARY binding of its kind (Astra R09)
        if self.chain is not None:
            target = Chain(self.chain, processor.conjured, self.owner)
        else:
            target = Conjure(self.slot, self.converter_cls, processor.conjured,
                              self.owner)
        if self.rule.child is not None:
            binding = GroupBinding(target, self.name, converter_for(self.rule.child),
                                   (self.string,), self.rule)
        elif self.converter is not None:
            binding = ValueBinding(target, self.name, self.converter, self.rule)
        else:
            binding = LiveBinding(target, self.name, self.rule.present, self.rule)
        processor.handlers[self.string] = binding


class RepeatInstruction:
    "A *args template ([PreOption?, Argument]) re-laid before each element."
    __slots__ = ('items', 'requires_previous')
    def __init__(self, items):
        self.items = items
        self.requires_previous = False


class InstructionTemplate:
    "An instruction's fixed constructor arguments, without an invocation owner."
    def __init__(self, instruction, *args, **kwargs):
        self.instruction = instruction
        self.args = args
        self.kwargs = kwargs

    def bind(self, owner):
        return self.instruction(owner, *self.args, **self.kwargs)

    def register_options(self, owner, target):
        if self.instruction in (OptionInstruction, PreOptionInstruction):
            self.bind(owner).register(target, overwrite=False)


class RepeatTemplate:
    "Repeated instructions whose mutable instances belong to one parser."
    def __init__(self, items):
        self.items = tuple(items)

    def bind(self, owner):
        return RepeatInstruction([item.bind(owner) for item in self.items])

    def register_options(self, owner, target):
        for item in self.items:
            item.register_options(owner, target)


class OptionRegistry:
    "Option bindings and the child instances they may create before operands."
    def __init__(self, conjured=None):
        self.handlers = {}
        self.conjured = {} if conjured is None else conjured


def own_shape(converter_cls):
    """
    A converter's own options and required leaf operands, off its plan.
    Returns (name -> option strings, [required operand name, ...]).
    """
    plan = converter_cls.plan
    options = {o.name: list(o.strings) for o in plan.options}
    operands = [s.name for s in plan.slots if s.required and not s.repeat]
    return options, operands


def capacity(converter_cls):
    "How many operands a group option's converter takes: its plan's slots."
    maximum = converter_cls.plan.maximum
    return float('inf') if maximum is None else maximum


def count_list(counts, unbounded_from=None, deltas=()):
    """
    Render valid counts as '1 or 3' / '1, 2, or 4'; an unbounded
    plan's as '2 or more' / '0, or 2 or more' (Larry's wording).
    """
    nums = sorted(counts)
    if deltas and unbounded_from is None:
        anchor, period = max(nums), max(deltas)
        nums.extend(anchor + cycle * period + delta
                    for cycle in range(3) for delta in sorted(deltas))
        return ', '.join(map(str, nums)) + f', ... (repeating every {period})'
    if unbounded_from is not None:
        tail = f"{unbounded_from} or more"
        if not nums:
            return tail
        return ', '.join(map(str, nums)) + f", or {tail}"
    if len(nums) == 1:
        return str(nums[0])
    if len(nums) == 2:
        return f"{nums[0]} or {nums[1]}"
    return ', '.join(map(str, nums[:-1])) + f", or {nums[-1]}"


def takes_many(binding):
    "Does this option take more than one oparg?"
    if isinstance(binding, GroupBinding):
        return capacity(binding.converter_cls) > 1
    if isinstance(binding, ValueBinding) and isinstance(binding.converter, tuple):
        return len(binding.converter) - 1 > 1       # (constructor, *leaves)
    return False


def is_option_token(tok, get_classifiers):
    """
    The scanner's one rule for a dash token: is it an option?  A lone
    '-' and '--' aren't. A dash followed by a digit or dot is potentially
    numeric. A dash+digit token is ambiguous--short options
    (-243 == -2 -4 -3) or a negative number (Larry's heuristic,
    2026-08-24): if it carves fully as a short-option bundle against
    the current short-option classifiers it's options; else if it's a valid
    float it's an operand; else it's an option (so the real parse raises the honest
    "unknown option").  Shared by the engine and completion, so they
    can't disagree (Astra R11). Ask get_classifiers() only for the ambiguous
    numeric-looking case; ordinary operands and option names need no lookup.
    float() only classifies: retain the original text, including underscores.
    Overflow is accepted; the actual converter owns representation and range.
    Letter-leading spellings such as -inf and -nan do not get this fallback.
    """
    if not tok.startswith('-') or tok in ('-', '--'):
        return False
    if not tok.startswith('--') and (tok[1].isdigit() or tok[1] == '.'):
        try:
            for _ in parse_short_options(tok, get_classifiers()):
                pass
            return True
        except UsageError:
            return not is_float(tok)
    return True


def is_float(text):
    "Does text parse as a Python float? (the negative-number heuristic's test.)"
    try:
        float(text)
        return True
    except ValueError:
        return False


def parse_short_options(s, classifiers):
    """
    Carve a short-option token (-v, -vd, -uFILE) into (option, arg)
    pairs, one per short option, yielded left to right.  classifiers
    is a sequence of three containers of option CHARS: the options
    taking no oparg (these bundle), exactly one, and two or more.

    arg is the option's attached oparg (a string), or None--meaning
    the oparg(s), if the option takes any, are the following words on
    the command line.  (A short option can't attach an EMPTY oparg;
    only --long= can spell that.)  An oparg option's arg is the whole
    rest of the token, ending the bundle. Any further opargs are taken
    from subsequent words, regardless of whether the first was attached.

    classifiers is re-read for every char, and each pair is yielded
    before the next char is classified--on purpose: invoking one
    option can map the next (-me: -m enters a group that registers
    -e), so the caller may rewrite the contents of classifiers
    mid-carve.  A char in none of the three is an unknown option:
    UsageError.  (The up-front
    ValueErrors are caller bugs: this function only accepts a
    short-option token.)
    """
    l = list(s)
    l.reverse()
    if (l[-1] != '-') or (len(l) == 1):
        raise ValueError(f'parse_short_options: invalid short option {_r(s)}')
    l.pop()
    if l[-1] == '-':
        raise ValueError(f"parse_short_options: can't handle long option {_r(s)}")

    while l:
        option = l.pop()
        flag, oparg, opargs = classifiers
        if option in flag:
            arg = None
        elif option in oparg or option in opargs:
            l.reverse()
            arg = ''.join(l) or None
            l.clear()
        else:
            raise UsageError(f"unknown option {quoted('-' + option, 'option')}")
        yield (option, arg)


def operand_list(toks):
    "Join rendered operand placeholders: '<A>, <B> and <C>'."
    if len(toks) <= 1:
        return ''.join(toks)
    return ' '.join(toks[:-1]) + ' and ' + toks[-1]


def availability_message(owner):
    """
    A summoned converter starved for operands: the option that summoned it
    isn't available until its group's required operands are supplied.  Built
    from the starved converter itself -- it knows its own options and operands
    -- and spelled as the usage line spells them (Larry, 2026-09-24: through
    the plan, under the nearest name the slot it was summoned for lends).
    """
    from big.stylesheet import strip_styles
    options, operands = own_shape(type(owner))
    plan = type(owner).plan
    # every summoned instance records the slot it was conjured for
    parent_cls, slot_name = owner._conjured_for
    slot = next(s for s in parent_cls.plan.slots if s.name == slot_name)
    rename = parent_cls.plan.slot_rename(slot)
    required = [painted(strip_styles(' '.join(units)), 'argument')
                for units, req, trailing, repeat
                in plan.usage_operand_items('argument', rename, options=False)
                if req and not repeat]
    # the summon IS an option invoke, and every conjure binding writes
    # its own option's kwarg on the spot--so when kwargs is non-empty,
    # its first key is the option the user actually typed.  (A chain-
    # summoned middle level has no kwargs at all: generic message.)
    spoken = None
    for name in owner.invocation:
        if name not in options:
            continue
        strings = options[name]
        spoken = next((s for s in strings if s.startswith('--')), strings[0])
        break
    ops = operand_list(required)
    if spoken:
        return (f"{quoted(spoken, 'option')} only becomes available if you "
                f"specify {ops}")
    return f"expected {ops}" if ops else "expected an argument"


class Raw(DeferredValue):
    """
    A leaf operand or oparg as the scanner found it: the text and its
    converter.  Conversion happens at EXECUTE time, in token order (the
    engine's `pending` list)--the scan runs no user code.
    """
    __slots__ = ('converter', 'text', 'name', 'value', 'done')
    def __init__(self, converter, text, name):
        self.converter = converter
        self.text = text
        self.name = name
        self.done = False
    def resolve(self):
        if not self.done:
            self.value = converters.convert(self.converter, self.text, self.name)
            self.done = True


class Nullary(DeferredValue):
    "A zero-argument converter as a flag (--north): CALLED at execute time."
    __slots__ = ('constructor', 'value', 'done')
    def __init__(self, constructor):
        self.constructor = constructor
        self.done = False
    def resolve(self):
        if not self.done:
            self.value = self.constructor()
            self.done = True


class Multi(DeferredValue):
    "A (constructor, *leaves) option value, built at execute time."
    __slots__ = ('constructor', 'leaves', 'name', 'value', 'done')
    def __init__(self, constructor, leaves, name):
        self.constructor = constructor
        self.leaves = leaves                    # _Raw records, already pending
        self.name = name
        self.done = False
    def resolve(self):
        if self.done:
            return
        for leaf in self.leaves:
            leaf.resolve()
        args = [leaf.value for leaf in self.leaves]
        if self.constructor is tuple:
            self.value = tuple(args)
        else:
            try:                                # the converter body's own
                self.value = self.constructor(*args)   # ValueError/TypeError
            except (ValueError, TypeError) as e:       # is a polite usage error
                name = getattr(self.constructor, '__name__', 'converter')
                raise UsageError(f"not a valid {escaped(name)}: "
                                 f"{escaped(str(e) or name)}") from None
        self.done = True


class Fold(DeferredValue):
    """
    Occurrences of an Option, each represented by an ordinary Invocation.
    MultiOption shares a receiver; Option keeps only the latest receiver.
    Both render once, after all occurrences have been accepted.
    """
    __slots__ = ('factory', 'default', 'name', 'instance', 'occurrences',
                 'value', 'shared', 'done')
    def __init__(self, factory, default, name):
        self.factory = factory
        self.default = default
        self.name = name
        self.instance = None
        self.occurrences = []
        self.shared = converters.is_multioption(factory)
        self.done = False
    def resolve(self):
        if self.done:
            return
        for occurrence in self.occurrences:     # idempotent: a partial
            occurrence.resolve()                # resolve finishes here
        if self.instance is None and self.shared:
            self.instance = self.factory(self.default)
        if self.instance is None:
            self.value = self.default
        else:
            self.value = self.instance()
        self.done = True


class FoldOccurrence:
    "One occurrence of a fold option: its opargs, applied at execute time."
    __slots__ = ('fold', 'invocation', 'done', 'pending')
    def __init__(self, fold, invocation, pending=None):
        self.fold = fold
        self.invocation = invocation
        self.done = False
        self.pending = pending
        fold.occurrences.append(self)
    def resolve(self):
        if self.done:
            return
        fold = self.fold
        if not fold.shared or fold.instance is None:
            fold.instance = fold.factory(fold.default)
        self.invocation.plan_self = fold.instance
        try:
            self.invocation()
        except (ValueError, TypeError) as e:    # wrap the option body's error
            raise UsageError(f"{escaped(fold.name)}: {escaped(e)}")
        self.done = True


class Owner:
    "An option's owner: a converter instance that already exists."
    __slots__ = ('instance',)
    def __init__(self, instance):
        self.instance = instance
    def resolve(self, processor):
        return self.instance


class PreviousInstance:
    "A sub-option may use the previous instance only if no next one follows."
    def __init__(self, owner, repeat):
        self.owner = owner
        self.repeat = repeat

    def resolve(self, processor):
        self.repeat.requires_previous = True
        return self.owner.resolve(processor)


class Conjure:
    """
    An option's owner, conjured on demand: the converter for `slot`,
    built on its defaults the first time one of its options is named
    (before any operand starts it) and stashed by slot so the slot's
    Argument picks it up.  Marked _summoned: if it then starves for
    operands, the option wasn't available yet.
    """
    __slots__ = ('slot', 'converter_cls', 'conjured', 'parent')
    def __init__(self, slot, converter_cls, conjured, parent):
        self.slot = slot
        self.converter_cls = converter_cls
        self.conjured = conjured        # the REGISTERING era's stash: an
                                        # option shared into another era
                                        # still conjures for its own era's
                                        # fill to pick up
        self.parent = parent           # whose slot this fills
    def resolve(self, processor):
        key = type(self.parent), self.slot
        obj = self.conjured.get(key)
        if obj is None:
            obj = self.converter_cls()
            obj.pending = self.parent.pending
            obj._summoned = True
            obj._conjured_for = (type(self.parent), self.slot)
            self.conjured[key] = obj
        return obj


class Chain:
    """
    An option's owner on a NESTED positional-slot group (grandparent
    -> parent -> enfant_terrible.flag): conjure/get every level from
    the top, each stashed by its slot so each level's Argument picks
    its instance up during normal filling; the deepest is the owner.
    """
    __slots__ = ('chain', 'conjured', 'parent')
    def __init__(self, chain, conjured, parent):
        self.chain = chain                  # [(slot_name, converter_cls), ...]
        self.conjured = conjured            # the registering era's stash
        self.parent = parent               # the top of the chain's parent
    def resolve(self, processor):
        owner = None
        parent = type(self.parent)
        for slot_name, cls in self.chain:
            key = parent, slot_name
            obj = self.conjured.get(key)
            if obj is None:
                obj = cls()
                obj.pending = self.parent.pending
                obj._summoned = True
                obj._conjured_for = (parent, slot_name)
                self.conjured[key] = obj
            owner = obj
            parent = cls
        return owner


class LiveBinding:
    """
    A flag: invoke -> set the plan's presence value on the owner;
    `--flag=true`/`false` sets that literal boolean, anything else
    is refused.  ONE implementation whoever the owner is--a live
    instance, or one conjured by naming the option (Astra R09: the
    conjured path once stored `value == 'true'` unchecked).
    """
    __slots__ = ('target', 'name', 'present', 'rule')
    def __init__(self, target, name, present, rule):
        self.target = target
        self.name = name
        self.present = present          # the plan's presence value (not default)
        self.rule = rule                # the OptionRule this binding is: its
                                        # identity outlives the spelling typed
    def invoke(self, processor, value=None, spelling=None):
        owner = self.target.resolve(processor)
        values = owner.invocation
        if value is None:
            values[self.name] = self.present
            return
        try:                                        # the boolean language
            values[self.name] = converters.boolean(value)    # (Larry, 2026-09-11)
        except ValueError as e:
            raise UsageError(
                f"option {quoted(spelling or self.name, 'option')}: "
                f"{quoted(value)} isn't a boolean, {escaped(e)}") from None


class ValueBinding:
    """
    Invoke -> one leaf oparg (`--units F`), or a multi-oparg option whose
    converter is a `(constructor, leaf1, leaf2, ...)` tuple (`--where X Y`,
    `--coord 3 4`): raw-grab one oparg per leaf, record each, and build the
    value at execute -- `tuple(args)` for a tuple option, else
    `constructor(*args)`.  A bare `(constructor,)` is a nullary converter:
    presence CALLS it, at execute.
    """
    __slots__ = ('target', 'name', 'converter', 'rule')
    def __init__(self, target, name, converter, rule):
        self.rule = rule
        self.target = target
        self.name = name
        self.converter = converter
    def invoke(self, processor, value=None, spelling=None):
        owner = self.target.resolve(processor)
        values = owner.invocation
        conv = self.converter
        name = spelling or self.name
        if isinstance(conv, tuple):
            values[self.name] = self._multi(processor, owner, conv, value, name)
            return
        if value is None:
            if processor.peek() is None:
                raise UsageError(f"option {quoted(name, 'option')} requires a value")
            value = processor.advance()                 # raw: no option check
        # value options convert per occurrence: a repeated option
        # validates EVERY value (ruled 2026-08-16, "not called validate for
        # nothing"; Larry confirmed 2026-09-18), last wins.
        values[self.name] = processor._cv(owner, conv, value, self.name)
    def _multi(self, processor, owner, conv, value, name):
        constructor, leaves = conv[0], conv[1:]
        if not leaves:                                  # a nullary converter
            if value is not None:                       # (--north): presence IS
                raise UsageError(                       # the value; '=' is refused
                    f"option {quoted(name, 'option')} doesn't take a value")
            return processor._record(Nullary(constructor), owner.pending)
        texts = [value] if value is not None else []    # =value/attached is first
        while len(texts) < len(leaves):
            if processor.peek() is None:
                raise UsageError(
                    f"option {quoted(name, 'option')} requires {len(leaves)} values")
            texts.append(processor.advance())           # raw grab
        leaves = [processor._cv(owner, leaf, text, self.name)
                  for leaf, text in zip(leaves, texts)]
        return processor._record(Multi(constructor, leaves, self.name), owner.pending)


class GroupBinding:
    """
    Invoke -> a converter-group option (`--e1: extras`).  Build the child
    converter, store it as the option's value, and register ITS options so
    the shared child options (--verbose/--label) now bind to this instance.
    Siblings fall out of the flat table: --e2 re-registers them at e2.  No
    summon -- a shared option before any --e1/--e2 has no handler (error).
    """
    __slots__ = ('owner', 'name', 'converter_cls', 'strings', 'rule')
    def __init__(self, owner, name, converter_cls, strings=(), rule=None):
        self.rule = rule
        self.owner = owner
        self.name = name
        self.converter_cls = converter_cls
        self.strings = strings
    def invoke(self, processor, value=None, spelling=None):
        owner = self.owner.resolve(processor)
        if value is not None and not capacity(self.converter_cls):
            raise UsageError(
                f"option {quoted(spelling or self.name, 'option')} doesn't take a value")
        instance = self.converter_cls()
        instance.parent = owner
        instance.pending = owner.pending
        instance._optarg = True
        if value is not None:
            instance._attached = value              # literal first oparg
        instance._optarg_root = self.converter_cls
        instance._opt_display = spelling or next(   # name what the user typed;
            (s for s in self.strings if not s.startswith('--')),  # else fall back
            self.strings[0] if self.strings else self.name)       # to a short form
        if isinstance(self.rule, frontend.Fold):
            fold = owner.invocation.get(self.name)
            if not isinstance(fold, Fold):
                fold = Fold(self.rule.converters[0], self.rule.default, self.name)
                owner.invocation[self.name] = fold
            occurrence = FoldOccurrence(fold, instance.invocation, owner.pending)
            processor.stack.append(occurrence)
        else:
            owner.invocation[self.name] = instance.invocation
        processor.enter(instance)                   # register its options


class Converter:
    """
    Parser frame for a generated command or converter. Its Invocation owns
    the prospective Python call; this frame owns scanning progress and work.
    Each generated subclass holds its Plan; Invocation uses that Plan to
    call the user's callable. Its compiled instruction templates supply the
    per-invocation work that register pushes through processor.prepend([...]).
    register is called by the Argument that enters this converter -- never by
    a PreOption (conjuring builds the object but defers its work).
    """
    trailing = 0                        # count of this converter's own
                                        # trailing operands (build sets it)
    _window = False                     # set on an instance built as one element
    repeat_owner = None
    parent = None
                                        # of a *args window; a starved required
                                        # operand of a window is "left over", not
                                        # a plain missing argument
    _summoned = False                   # set on an instance CONJURED by naming one
                                        # of its options (not started by an
                                        # operand); if it then starves for lack of
                                        # operands, the option wasn't yet available
    _optarg = False                     # group entered as an option's opargs:
                                        # required values are literal; optional
                                        # values stop at an option or `--`
    _attached = None                    # an attached oparg value (-j5 / --jobs=5):
                                        # feeds the group's first operand directly
    _opt_display = None                 # the option string that summoned an oparg
                                        # group ('-g'), for its count-error message
    _optarg_root = None                 # the top oparg group's class, for computing
                                        # the valid operand counts (nested groups)
    _conjured_for = None                # (parent converter class, slot name) on an
                                        # instance conjured for a positional slot:
                                        # the slot lends its name to the message

    def __init__(self):
        self.invocation = Invocation(type(self).plan)
        # Nested converters share their owning era's queue, even when another
        # era's parser encounters their options. Parsing is not ownership.
        self.pending = []
        self.operands_supplied = 0      # parser progress, NOT Python args length
        self.reserve = []               # this converter's end-pocket (trailing)

    def supply_argument(self, argument, value):
        "Record a parsed operand by destination, without inserting defaults."
        values = self.invocation
        if argument.repeat:
            values.setdefault(argument.name, []).append(value)
        else:
            values[argument.name] = value
        self.operands_supplied += 1

    def register(self, engine):
        engine.prepend([item.bind(self) for item in self.instructions])

    def register_options(self, target):
        for item in self.instructions:
            item.register_options(self, target)

    def __call__(self):
        """
        Render (execute): finish every deferred value, then invoke the
        callable--the plan's calling convention (a method takes its
        instance, an iterable group builds its container, a bound inner
        class constructs through its parent).
        """
        try:
            return self.invocation()
        except ConverterError as error:
            raise UsageError(str(error), param=error.param) from None


class Engine(OptionRegistry):
    """
    One era's scanner and executor.  parse() parcels the era's tokens
    onto its converters--structural errors (counts, unknown options, a
    starved oparg) raise here, and NO user code runs: every leaf is a
    _Raw record, every fold an occurrence list, every nullary a deferred
    call.  execute() then converts the records in token order and calls
    the root.  (Larry's three passes, 2026-09-07: parcel, scan, execute
    --the first two fused per era, since a structural error ends the
    parcel either way.)

    argv is the run's shared deque of unclaimed tokens. Scanning removes
    only this era's tokens; later eras receive the same deque. Execution
    uses the prepared records, not a saved copy of the command line.
    """
    def __init__(self, argv, root, commands=(), dashdash=False, conjured=None):
        super().__init__(conjured)
        self.words = argv              # shared deque of unclaimed tokens
        self.stack = []                 # instructions, top at the END:
                                        # push = extend(reversed(items)),
                                        # pop = pop(); only the top (and
                                        # the one beneath) is ever examined
        self.force_positional = dashdash    # `--` seen: no later token in
                                        # THIS era is an option.  Era-scoped
                                        # (Larry, 2026-09-08, click-style);
                                        # it reaches the next era only by
                                        # bleed, like the era's options
        self.verbatim_run = False       # a verbatim *args has taken its first
                                        # token: from here on nothing in this
                                        # era is an option, `--` included
        self.root = root
        self.commands = commands        # command words: the saturation boundary
        self.pending = root.pending    # this era's records, in token order
        self.entered = []               # every converter entered, in order:
                                        # each owes its required options
        self.invoked = []               # every option invocation: (the string
                                        # as typed, the binding it selected)--
                                        # the binding's rule says whether it's
                                        # deprecated (Astra D05: a spelling
                                        # isn't an identity; scope and sharing
                                        # change its owner)

    def seed(self, bled):
        """
        Options BLED from the previous era: still recognized here, still
        bound to their own era's converter.  This era's own options win a
        collision (registered first; a bled string only fills a gap).
        """
        for string, binding in bled.items():
            self.handlers.setdefault(string, binding)

    def _record(self, record, pending):
        pending.append(record)
        return record

    def _cv(self, owner, converter, text, name):
        "A leaf's record: converted at execute time, in token order."
        return self._record(Raw(converter, text, name), owner.pending)

    def resolve(self):
        "Resolve queued records; each call first resolves its own dependencies."
        for record in self.pending:
            record.resolve()

    def prepend(self, items):
        "Push work onto the top of the stack, in order (items[0] on top)."
        # flat recognition (Larry's v2 ruling): an option is recognized anywhere
        # on the line, even before its converter is entered.  Register a batch's
        # options into the handlers table eagerly, not only when they reach the
        # top of the stack, so `--dashed dot 2.5` knows --dashed before `dot` fills.
        # FIRST-wins here (overwrite=False): when sibling windows share an
        # option string, a LEADING occurrence (before any is built) binds to
        # the FIRST window -- announce-first, the interval model.  As the loop
        # advances, each window's pushed option re-registers (overwrite=True),
        # so mid/trailing occurrences track the current region.
        for item in items:
            if isinstance(item, (OptionInstruction, PreOptionInstruction)):
                item.register(self, overwrite=False)
            elif isinstance(item, RepeatInstruction):
                # a *args window's options live inside its Repeat; register them
                # too so `--dashed 1 2 3` knows --dashed before the window lays.
                for inner in item.items:
                    if isinstance(inner, (OptionInstruction,
                                          PreOptionInstruction)):
                        inner.register(self, overwrite=False)
        self.stack.extend(reversed(items))

    def peek(self):
        return self.words[0] if self.words else None

    def advance(self):
        return self.words.popleft()

    def _is_option(self, tok):
        return is_option_token(tok, self._short_classifiers)

    def _short_classifiers(self):
        """
        The classifiers for parse_short_options, from the handler
        table as it stands RIGHT NOW: the short-option chars taking no
        opargs, exactly one, and two or more.
        """
        flag = set()
        oparg = set()
        opargs = set()
        for string, binding in self.handlers.items():
            if len(string) != 2:
                continue
            if self._nullary(binding):
                flag.add(string[1])
            elif takes_many(binding):
                opargs.add(string[1])
            else:
                oparg.add(string[1])
        return [flag, oparg, opargs]

    def _owns_option(self, tok):
        "Does this option token name one of the converter's registered options?"
        if tok.startswith('--'):
            return tok.partition('=')[0] in self.handlers
        return len(tok) > 1 and ('-' + tok[1]) in self.handlers

    def _span_arity(self, binding):
        "How many space-separated opargs an option consumes (for the pocket scan)."
        assert binding is not None      # both callers null-check first
        if isinstance(binding, LiveBinding):
            return 0
        if isinstance(binding, GroupBinding):
            return capacity(binding.converter_cls)
        if isinstance(binding, ValueBinding) and isinstance(binding.converter,
                                                            tuple):
            return len(binding.converter) - 1
        return 1                        # a ValueBinding leaf

    def _option_span(self, tok, words, start):
        """
        How many tokens this option occupies (itself plus its
        space-separated opargs), or None when it's an option we don't own (a
        boundary).  The trailing-reservation scan uses it to tell operands
        apart from option machinery, so it must read a token EXACTLY as the
        parse will: a short bundle is carved by parse_short_options, and only
        its LAST option can take the following words (Astra R05: `-vo out`
        once read as a flag bundle, and `out` got reserved as the destination).
        """
        if tok.startswith('--'):
            name, eq, _ = tok.partition('=')
            binding = self.handlers.get(name)
            if binding is None:
                return None
            attached = bool(eq)
        else:
            try:
                carved = list(parse_short_options(tok, self._short_classifiers()))
            except UsageError:
                return None             # a letter we don't own: our boundary
            option, arg = carved[-1]
            binding = self.handlers['-' + option]
            attached = arg is not None
        maximum = self._span_arity(binding)
        counts = (binding.converter_cls.plan.operand_counts
                  if isinstance(binding, GroupBinding) else (maximum,))
        consumed = int(attached)
        index = start
        while consumed < maximum and index < len(words):
            word = words[index]
            if consumed in counts and (word == '--' or self._is_option(word)):
                break
            consumed += 1
            index += 1
        return 1 + index - start

    def enter(self, converter):
        """
        Register the converter's options, then reserve its trailing operands:
        the LAST N OPERANDS still in the stream, skipping options and their
        opargs.  Operand-aware (unlike a blind end-pocket), so `cp a b dst
        --verbose` reserves `dst`, not `--verbose`.  Reserved operands are
        removed from the shared deque (the front/*args fill skips them)
        and delivered to the trailing Arguments. Groups then use their normal
        instructions; Invocation handles the final Python argument binding.
        """
        converter.register(self)
        self.entered.append(converter)
        if not converter.trailing:
            return
        # Only the last N operand positions matter. Look ahead without
        # moving tokens or retaining another copy of the remaining input.
        take = deque(maxlen=converter.trailing)
        count = 0
        skip = 0
        forced = self.force_positional
        singles, run = type(converter).plan.verbatim_sites()
        words = tuple(self.words)
        for i, tok in enumerate(words):
            if skip:
                skip -= 1
                continue
            # a verbatim position takes a dash token; `--` is still the
            # marker there, until a verbatim *args has taken its first
            if not forced and tok == '--' and not (run is not None and count > run):
                forced = True
                continue
            if (forced or count in singles or (run is not None and count >= run)
                    or not self._is_option(tok)):
                take.append(i)
                count += 1
                continue
            span = self._option_span(tok, words, i + 1)
            if span is None:
                break                   # an option we don't own: our boundary
            skip = span - 1
        if not take:
            return
        reserved = type(converter).plan.reserve_count(count, local=True)
        while len(take) > reserved:
            take.popleft()
        # Walk the deque to each selected position, removing only that token.
        # Restore the untouched tokens' order with one final rotation.
        offset = 0
        for index in take:
            self.words.rotate(offset - index)
            converter.reserve.append(self.words.popleft())
            offset = index + 1
        self.words.rotate(offset - len(take))

    def parse(self):
        "Parcel the era's tokens onto the root (structural errors raise)."
        self.enter(self.root)
        self._loop()
        self.check_required()

    def check_required(self):
        """
        Every converter entered in this era owes its required options
        (Larry, 2026-09-10): a keyword-only parameter with no default.
        Structural--pass 1, before anything runs--like a missing
        argument. Both argv and config have already supplied their
        values to the owner's Invocation, under the parameter's name.
        """
        for converter in self.entered:
            missing = {}
            for rule in type(converter).plan.options:
                if rule.required and rule.name not in converter.invocation:
                    missing.setdefault(rule.name, []).append(rule.key)
            for keys in missing.values():
                # several strings feeding one parameter: name them all
                raise UsageError(
                    f"missing option "
                    f"{' or '.join(quoted(k, 'option') for k in keys)}")

    def execute(self):
        "Convert in token order, then call the root."
        self.resolve()
        return self.root()

    def prepare_next_instance(self, repeat):
        "Keep the last instance's sub-options available only as trailing options."
        expired = set()
        for binding in set(self.handlers.values()):
            attr = 'owner' if isinstance(binding, GroupBinding) else 'target'
            target = getattr(binding, attr)
            if isinstance(target, PreviousInstance) and target.repeat is repeat:
                expired.add(binding)
            elif isinstance(target, Owner):
                owner = target.instance
                while owner is not None:
                    if owner.repeat_owner is repeat:
                        setattr(binding, attr, PreviousInstance(target, repeat))
                        break
                    owner = owner.parent
        for spelling, binding in tuple(self.handlers.items()):
            if binding in expired:
                del self.handlers[spelling]
        self.prepend(repeat.items + [repeat])

    def _loop(self, *, partial=False):
        while True:
            # advance past non-Argument items, registering their options
            while self.stack and isinstance(self.stack[-1], (OptionInstruction, PreOptionInstruction)):
                self.stack.pop().register(self)

            front = self.stack[-1] if self.stack else None
            if isinstance(front, FoldOccurrence):
                self.stack.pop()
                self._record(front, front.pending)
                continue
            if isinstance(front, RepeatInstruction):
                self.stack.pop()
                self.prepare_next_instance(front)
                continue

            # Completion stops at the cursor, before asking for another
            # operand. Registrations above still establish its live options.
            if partial and not self.words:
                if not (isinstance(front, ArgumentInstruction)
                        and front.owner._attached is not None):
                    return

            # Let the oparg decide first: required inputs are literal;
            # an option boundary omits optional inputs before normal parsing
            # handles that option. This includes nested converter slots.
            if isinstance(front, ArgumentInstruction) and front.owner._optarg:
                self._fill_argument(front)
                continue

            tok = self.peek()
            if tok == '--' and not self.force_positional and not self.verbatim_run:
                # from here on nothing in this era is an option (the
                # dispatcher relays the state onward iff the era bleeds)
                self.advance(); self.force_positional = True; continue

            if isinstance(front, ArgumentInstruction) and front.converter is converters.verbatim:
                # a verbatim slot: the next token, whatever it looks like
                self._fill_argument(front)
                continue

            if (tok is not None and not self.force_positional
                    and self._is_option(tok)):
                if not self.stack and not self._owns_option(tok):
                    return          # saturated + an option we don't own: this
                                    # era/command's boundary is over -- yield it
                self._invoke_option(); continue

            if front is None:
                # saturated: this era/command owns nothing more here.  Yield
                # whatever's next (a command word, a later era's option or
                # argument, or a stray) to execute, which diagnoses it --
                # commands never start with a dash.
                return

            self._fill_argument(front)

    def _invoke_option(self):
        tok = self.advance()
        if tok.startswith('--'):                        # long: --foo or --foo=bar
            value = None
            if '=' in tok:
                tok, _, value = tok.partition('=')
            binding = self.handlers.get(tok)
            if binding is None:
                longs = [k for k in self.handlers if k.startswith('--')]
                raise UsageError(
                    f"unknown option {quoted(tok, 'option')}"
                    f"{did_you_mean(tok, longs, 'option')}")
            self.invoked.append((tok, binding))
            binding.invoke(self, value, tok)
            return
        # short: -x, a flag bundle -vd, or an attached value -uF.
        # invoking a flag can map new options (-me: -m enters a group
        # that registers -e), so after each one we rewrite the
        # classifiers' contents; the carve reads them fresh per char
        classifiers = self._short_classifiers()
        for option, arg in parse_short_options(tok, classifiers):
            opt = '-' + option
            binding = self.handlers[opt]
            self.invoked.append((opt, binding))
            if self._nullary(binding):                  # no oparg: a flag
                binding.invoke(self, spelling=opt)
                classifiers[:] = self._short_classifiers()
            else:                                       # arg attached, or None:
                binding.invoke(self, arg, opt)          # oparg(s) are next words

    @staticmethod
    def _nullary(binding):
        "Does this option take no oparg (so it can bundle: -vd)?"
        if isinstance(binding, LiveBinding):
            return True
        if isinstance(binding, GroupBinding):
            # a group option whose converter consumes NO operands (all its
            # params are options -- the Logging/five_a mixin) is nullary: it
            # conjures + enters, then the bundle continues (-me == -m then -e,
            # -e now registered by entering the group)
            return capacity(binding.converter_cls) == 0
        return False

    def _fill_argument(self, arg):
        if arg.trailing:
            group = isinstance(arg.converter, type) and issubclass(arg.converter, Converter)
            if group:
                # Release this group's reserved operands back to the shared
                # input. Its ordinary instructions do all parsing/conversion;
                # an incomplete group raises there, without trying repetition.
                width = arg.converter.plan.maximum
                values = arg.owner.reserve[:width]
                del arg.owner.reserve[:width]
                self.words.extendleft(reversed(values))
                arg.trailing = False
                return self._fill_argument(arg)
            self.stack.pop()
            if not arg.owner.reserve:               # too few operands
                if not arg.required or arg.name in arg.owner.invocation:
                    return                          # config supplied this slot
                raise UsageError(f"missing argument {quoted(arg.name, 'argument')}")
            raw = arg.owner.reserve.pop(0)
            arg.owner.supply_argument(arg, self._cv(arg.owner, arg.converter, raw, arg.name))
            return
        tok = self.peek()
        if (arg.owner._optarg and arg.owner._attached is None
                and not arg.required and tok is not None
                and not self.force_positional
                and (tok == '--' or self._is_option(tok))):
            self.stack.pop()
            if self.stack and isinstance(self.stack[-1], RepeatInstruction):
                self.stack.pop()
            return
        # a leaf converter is any one-string-in callable (str, int, split(':'),
        # ...); a group is a Converter subclass (a nested command tree)
        if not (isinstance(arg.converter, type)
                and issubclass(arg.converter, Converter)):
            if arg.owner._optarg:
                # An attached value is always literal. Optional option
                # boundaries were handled above; required opargs include --.
                if arg.owner._attached is not None:
                    raw = arg.owner._attached
                    arg.owner._attached = None
                    self.stack.pop()
                    arg.owner.supply_argument(arg, self._cv(arg.owner, arg.converter, raw, arg.name))
                    return
                if tok is None:
                    if arg.required:
                        # a required oparg starved mid-group: the grabbed count
                        # isn't a valid one -- name the option and its counts
                        root = arg.owner._optarg_root.plan
                        raise UsageError(
                            f"option {quoted(arg.owner._opt_display, 'option')} takes "
                            f"{count_list(root.valid_counts, root.unbounded_from, root.operand_counts.var_positional_argument_counts)}")
                    self.stack.pop()
                    if self.stack and isinstance(self.stack[-1], RepeatInstruction):
                        self.stack.pop()
                    return
                self.advance()
                self.stack.pop()
                arg.owner.supply_argument(arg, self._cv(arg.owner, arg.converter, tok, arg.name))
                return
            if tok is None or (not self.force_positional
                               and arg.converter is not converters.verbatim
                               and self._is_option(tok)):
                if arg.required and arg.name not in arg.owner.invocation:
                    if arg.owner._summoned and not arg.owner.operands_supplied:
                        # an option summoned this converter but no operand ever
                        # arrived: the option wasn't available yet (Case A/B)
                        raise UsageError(availability_message(arg.owner))
                    if arg.owner._window and arg.owner.operands_supplied:
                        raise UsageError(
                            f"wrong number of arguments: "
                            f"{arg.owner.operands_supplied} left over")
                    raise UsageError(f"missing argument {quoted(arg.name, 'argument')}")
                self.stack.pop()
                if self.stack and isinstance(self.stack[-1], RepeatInstruction):
                    self.stack.pop()             # end a *args of leaves -- no
                return
            self.advance()
            arg.owner.supply_argument(arg, self._cv(arg.owner, arg.converter, tok, arg.name))
            self.stack.pop()
            if (arg.converter is converters.verbatim and self.stack
                    and isinstance(self.stack[-1], RepeatInstruction)):
                self.verbatim_run = True        # a verbatim *args has begun
            return
        # a converter slot: a conjured instance, or a fresh one from an operand
        obj = self.conjured.pop((type(arg.owner), arg.slot), None)
        # (the loop invokes options before any fill sees them, so tok here
        # is an operand or None--after `--` a dash token is an operand too)
        if obj is not None and tok is None:
            # an option summoned a group but no operand arrived to start a fresh
            # element.  the top is THIS Argument; a *args window has the Repeat
            # behind it.
            if arg.repeat and len(self.stack) > 1 and isinstance(self.stack[-2], RepeatInstruction):
                # a *args window: an option past the last operand binds to the
                # NEAREST built instance, not a new window (never-rejects rule).
                for built in reversed(arg.owner.invocation.get(arg.name, ())):
                    if isinstance(built, Invocation) and built.plan is arg.converter.plan:
                        built.update(obj.invocation)
                        self.stack.pop()        # the Argument
                        self.stack.pop()        # the Repeat -- end the *args
                        return
            # no instance to bind to: the summoned shell falls through and becomes
            # the element.  If it needs operands and none arrive, its own fill
            # reports it (invoke-always; no conjurable flag).
        if obj is None and tok is None and arg.owner._attached is None:
            if arg.required:
                obj = arg.converter()                # invoke-always (ruled; Larry
                                                     # confirmed 2026-09-18): a
                                                     # required slot builds its
                                                     # shell; a starved required
                                                     # operand surfaces in its fill
            else:
                self.stack.pop()                 # nothing to build here
                if self.stack and isinstance(self.stack[-1], RepeatInstruction):
                    self.stack.pop()             # end the *args -- no phantom
                return
        if obj is None:
            obj = arg.converter()
        obj.parent = arg.owner
        obj.pending = arg.owner.pending
        # Config may already have opened this prospective call. Keep that
        # Invocation, including its untouched assignments, while argv's
        # conjured options replace any matching config values.
        if not arg.repeat:
            configured = arg.owner.invocation.get(arg.name)
            if isinstance(configured, Invocation):
                configured.update(obj.invocation)
                obj.invocation = configured
        if arg.repeat and len(self.stack) > 1 and isinstance(self.stack[-2], RepeatInstruction):
            repeat = self.stack[-2]
            if repeat.requires_previous:
                raise UsageError("sub-option has no parent option on the next repeated argument")
            obj.repeat_owner = repeat
            obj._window = True                      # a *args window element: a
                                                    # starved required operand of
                                                    # it is a leftover shortfall
        if arg.owner._optarg:                       # a nested group under an
            obj._optarg = True                      # option's oparg is part of the
            obj._attached = arg.owner._attached
            arg.owner._attached = None
            obj._optarg_root = arg.owner._optarg_root   # same greedy grab; a starve
            obj._opt_display = arg.owner._opt_display   # names the top option/counts
        arg.owner.supply_argument(arg, obj.invocation)
        self.stack.pop()
        self.enter(obj)                             # pocket + front-splice


def handlers_of(converter, conjured):
    """
    A converter's option handlers, registered ahead of its era--for an
    earlier era that shares BACKWARDS (Larry, 2026-09-08: `prog --b-opt
    aval` recognizes B's option while A's operand is still owed).  The
    bindings target the converter itself, and conjure into `conjured`,
    the stash the converter's own era will read from.
    """
    target = OptionRegistry(conjured)
    converter.register_options(target)
    return target.handlers


def unexpected(token, candidates=(), dashdash=False, owners=None):
    """
    Diagnose a token nobody claimed.  Commands never start with a dash, so a
    leading-dash leftover is a mistyped option (--verison), not a mystery
    command -- a friendlier, truthful error than "unknown command".
    `candidates` is the pool to suggest from: option strings for a dash token
    (long ones only), command words otherwise.  After `--` (dashdash) nothing
    is an option, so a dash token is an unknown command like any other.

    Two hints, never both (Larry's ruling, 2026-09-08): a MISSPELLED option
    suggests from the scope that was tried ("did you mean '--verbose'?");
    failing that, a MISPLACED one--the exact string is an option somewhere
    else in the program--says where it goes ("it goes after 'build'").
    `owners` maps every option string in the program to that placement.
    Misspelled AND misplaced is trying too hard: no hint.
    """
    if not dashdash and token.startswith('-') and token not in ('-', '--'):
        longs = [c for c in candidates if c.startswith('--')]
        hint = did_you_mean(token, longs, 'option')
        if not hint and owners and token in owners:
            return UsageError(f"option {quoted(token, 'option')} can't be used "
                              f"here; it goes {owners[token]}")
        return UsageError(f"unknown option {quoted(token, 'option')}{hint}")
    return UsageError(
        f"unknown command {quoted(token, 'command')}"
        f"{did_you_mean(token, candidates, 'command')}")


def execute(commands, argv, *, precommands=(), repeat=False):
    """
    Run a program left to right.  Any precommand ERAS run first, in order --
    each saturates its own arguments and binds its own options from the head of
    the line, then yields at the first token it doesn't own. Return values
    never halt execution. Then each command word names a command whose
    arguments follow; with `repeat`, that cycles until the line runs out.  A
    converter runs greedily to saturation, keeps binding its options (the
    window), and yields at the next command word or an option it doesn't own.
    commands maps command-word -> Converter class.
    """
    # pass 1+2: parcel and scan the whole line (structural errors raise)
    steps = []
    words = deque(argv)
    for era_cls in precommands:                 # the head eras, in order
        processor = Engine(words, era_cls(), commands)
        processor.parse()
        steps.append(processor)
    if not precommands and not words:
        raise UsageError("no command given")
    while words:
        word = words.popleft()
        converter_cls = commands.get(word)
        if converter_cls is None:
            raise unexpected(word, commands)
        processor = Engine(words, converter_cls(), commands)
        processor.parse()
        if not repeat and words:
            # a leftover option suggests from this command's options; a leftover
            # word from the command table
            tok = words[0]
            pool = processor.handlers if tok.startswith('-') else commands
            raise unexpected(tok, pool)
        steps.append(processor)
    # pass 3: execute left to right; return values are data, not exit requests.
    result = None
    for processor in steps:
        result = processor.execute()
    return result




# builtins we hard-code as a literal (the fingerprint guarantees the shape,
# so there's no need to read them off the callable at runtime)
_BUILTIN_CONVERTERS = (str, bool, int, float, complex)


def converter_classes(plans):
    """
    The distinct converters reachable from the command Plans, as an ordered
    map callable -> representative Plan (each converter's own children before
    it).  A converter is identified by its callable, so a callable reached
    from several slots/options appears once -- one converter, one entry.
    """
    found = {}

    def visit(plan):
        key = plan.key
        if key in found:
            return
        for slot in plan.slots:                 # its own converters first
            if not isinstance(slot.child, frontend.Terminal):
                visit(slot.child)
        for option in plan.options:
            if option.child is not None:
                visit(option.child)
        found[key] = plan
    for plan in plans:
        visit(plan)
    return found


# ====================================================================
#  in-memory build -- one live Converter subclass per converter
# ====================================================================
def build_converters(plans):
    """
    The compiled Converter subclasses, keyed by Plan.key.
    Each class holds its Plan; group operands/options reference their child
    class.
    """
    value_converters = converter_classes(plans)
    classes = {}
    for key, plan in value_converters.items():
        classes[key] = build_class(plan, classes)
    return classes


def build_converter(plan):
    "The single command's live Converter subclass (convenience over build_converters)."
    return build_converters([plan])[plan.key]


def converter_for(plan):
    """
    The plan's compiled Converter subclass, built ONCE: a pure function
    of the plan (the backend reads nothing else), so it lives on the
    plan and is rebuilt only when the plan is (any decoration change
    invalidates the plan).  Ruled 2026-09-07 (Astra R10).
    """
    if plan.compiled is None:
        plan.compiled = build_converter(plan)
    return plan.compiled


def build_class(plan, classes):
    "One Converter subclass; child class references resolve through `classes`."
    # what each option's strings bind to: the rule says (its
    # engine_converter), except a GroupOption, which binds to its
    # child's Converter class--resolved through `classes`
    option_specs = [
        (o.name,
         classes[o.child.key] if o.child is not None
         else o.engine_converter,
         o.strings, o)
        for o in plan.options]

    # spellings the enclosing command owns: a windowed sub-converter's option
    # with the same spelling is positional--the command's own until an operand
    # opens the window, the window's after--so it never conjures the sub
    # (conjuring is only for UNBOUND options, ruled 2026-08-22).  A zero-
    # operand sub-converter sharing a spelling is refused at build (Larry,
    # 2026-09-18): it has no position to be told apart by.
    own_strings = {s for o in plan.options for s in o.strings}

    items = []
    for name, conv, strings, rule in option_specs:
        items.append(InstructionTemplate(
            OptionInstruction, name, conv, strings, rule))
    boundary = len(items)   # a conjurable slot's PreOption inserts here:
                            # after the last required-or-group slot (so it
                            # leaps over optional leaves to reach its slot)
    for slot in plan.slots:
        req = slot.default is frontend.NO_DEFAULT        # intrinsic, not promoted
        if isinstance(slot.child, frontend.Terminal):
            conv = slot.child.converter             # the plan's, resolved
            if slot.repeat:                         # *args of a leaf
                items.append(RepeatTemplate([
                    InstructionTemplate(ArgumentInstruction, slot.name, conv,
                                        required=False, repeat=True)]))
                boundary = len(items)
                continue
            items.append(InstructionTemplate(ArgumentInstruction, slot.name, conv,
                                             required=req,
                                             trailing=slot.trailing))
            if req:
                boundary = len(items)
            continue
        # a converter group -- reference the child class
        childcls = classes[slot.child.key]
        preopts = []
        for o in slot.child.options:        # flat recognition: the rule
            conjure = o.conjure             # says whether naming it may
            if conjure is None:             # conjure the group, and how
                continue
            for s in o.strings:
                if s in own_strings:        # shadowed: the command owns it
                    continue
                preopts.append(InstructionTemplate(PreOptionInstruction,
                    s, o.name, slot.name, childcls, o, **conjure))
        if slot.repeat:                             # windowed *args
            items.append(RepeatTemplate(
                preopts + [InstructionTemplate(
                    ArgumentInstruction, slot.name, childcls,
                    required=False, repeat=True)]))
            boundary = len(items)
            continue
        # recurse into the child's OWN positional-slot groups, so a
        # grandchild's option (--flag buried under positional slots) is
        # advertised up front -- with a chain that conjures the whole path
        # when it fires (discretionary).
        def _nest(child_plan, chain):
            for sub in child_plan.slots:
                if isinstance(sub.child, frontend.Terminal):
                    continue
                subcls = classes[sub.child.key]
                subchain = chain + [(sub.name, subcls)]
                for o in sub.child.options:
                    conjure = o.conjure
                    if conjure is None:
                        continue
                    for s in o.strings:
                        if s in own_strings:
                            continue
                        preopts.append(InstructionTemplate(PreOptionInstruction,
                            s, o.name, sub.name, subcls, o,
                            chain=subchain, **conjure))
                _nest(sub.child, subchain)
        _nest(slot.child, [(slot.name, childcls)])
        for k, pre in enumerate(preopts):           # leap over optionals
            items.insert(boundary + k, pre)
        items.append(InstructionTemplate(
            ArgumentInstruction, slot.name, childcls, required=req,
            trailing=slot.trailing))
        boundary = len(items)

    dct = {'instructions': tuple(items), 'trailing': n_trailing(plan),
           '__module__': __name__, 'plan': plan}
    return type(f'Converter_{plan.name}', (Converter,), dct)


def n_trailing(plan):
    return sum(slot.child.maximum for slot in plan.slots if slot.trailing)


# Command phases: scan into staged calls, then execute in the Processor's order.
# These objects own per-invocation state; Plans remain reusable descriptions.


def line_trailer(node, usage_units):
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
    trailer.units = tuple(usage_units)
    return trailer


def global_trailer(node):
    """
    What an error outside any command's era wears (Larry's rule,
    2026-09-09): the program's usage line--and, when the program has
    commands, a pointer to the list of them (Larry, 2026-09-18).
    """
    root = node.root
    if root._table():
        return overview_trailer(root)
    return line_trailer(root, root._program_usage_units())


def unknown_command(word, sets):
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


def overview_trailer(node):
    """
    A UsageError trailer for a command set: the set's usage line, then
    one line pointing at its list of commands--what an unknown command
    earns (Larry, 2026-09-18, after hg: the list itself can scroll the
    error off the screen).  The pointer names the best way in: the
    `help` command, else `--help`, else `-h`, else nothing.
    """
    def trailer(file):
        text = line_trailer(node, node._head_usage_units())(file)
        hint = node._help_hint()
        if hint:
            from big.markdown import parse
            from .presentation import message_markup, resolve_stylesheet
            sheet = resolve_stylesheet(node.stylesheet, file,
                                       node.plain_stylesheet)
            text += '\n' + sheet.render(message_markup(parse(hint)))
        return text
    trailer.units = tuple(node._head_usage_units())
    return trailer


class ConfigSection:
    "Resolved config input for one call, including explicitly empty sections."

    def __init__(self, strict):
        self.strict = strict
        self.values = []
        self.children = []

    def apply(self, invocation):
        """Seed config in the Invocation tree before argv scanning.

        Create missing child Invocations, not completed child values. Every
        sibling config key therefore contributes to one eventual call, whether
        argv visited that child or not. An argv-supplied option wins whole and
        its losing config value is never converted. False flags remain absent.
        """
        from .load import ConfigValue
        for target, raw, path in self.values:
            positional = isinstance(target, frontend.Slot)
            if target.name in invocation:
                continue                    # an earlier era already supplied argv
            if (not positional and raw is False
                    and (target.is_flag or isinstance(target, frontend.Nullary))):
                continue                    # false flags are absent
            if positional and target.repeat:
                invocation[target.name] = [
                    ConfigValue(target, value, f'{path}[{index}]', self.strict)
                    for index, value in enumerate(raw)]
            else:
                invocation[target.name] = ConfigValue(target, raw, path, self.strict)
        for slot, section in self.children:
            section.apply(invocation.child(slot.name))

    @classmethod
    def from_mapping(cls, plan, table_words, config, command_plan_for,
                     strict=True):
        """
        Resolve config names once, retaining destinations and unconverted values.

        Keys name options or positional parameters. Single-value, option-free
        positional wrapper chains share their outer key; other nested calls
        have their own mappings. Explicitly empty sections remain present.
        In lenient mode, ignore unknown keys and malformed nested sections.
        A repeated positional slot accepts a sequence of separate occurrences.
        Argv appends occurrences; it never reallocates the configured elements.
        """
        from collections.abc import Mapping, Sequence
        def walk(plan, mapping, path):
            section = cls(strict)
            for key, value in mapping.items():
                where = f'{path}.{key}' if path else key
                rule = plan.options_by_config_key.get(key)
                if rule is not None:
                    section.values.append((rule, value, where))
                    continue
                slot = plan.slots_by_name.get(key)
                if slot is not None and slot.repeat:
                    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
                        raise DataError(f"config: {_r(where)} expected a sequence",
                                        param=key)
                    section.values.append((slot, value, where))
                    continue
                if slot is not None and isinstance(slot.child, (frontend.Terminal, frontend.OptionValuePlan)):
                    section.values.append((slot, value, where))
                    continue
                if slot is not None:
                    value_path = slot.child.config_value_path()
                    if value_path is not None:
                        # The config key names the leaf input, not the
                        # otherwise invisible wrappers. Keep every call in
                        # the Invocation tree so argv overlays the same leaf.
                        parent = section
                        for wrapper in (slot,) + value_path[:-1]:
                            child_section = cls(strict)
                            parent.children.append((wrapper, child_section))
                            parent = child_section
                        parent.values.append((value_path[-1], value, where))
                        continue
                    if not isinstance(value, Mapping):
                        if not strict:
                            continue
                        raise DataError(
                            f"config: {_r(where)} is a converter group; its "
                            f"section must be a mapping, not {_r(value)}",
                            param=key)
                    section.children.append((slot, walk(slot.child, value, where)))
                    continue
                if not strict:
                    continue
                raise section._unknown_key(
                    plan, key, table_words, command_plan_for)
            return section

        return walk(plan, config, '')

    @staticmethod
    def _unknown_key(plan, key, table_words, command_plan_for):
        """Explain where an unrecognized config key belongs, if known."""
        owner = config_owner_of(plan, key)
        if owner is not None:
            return DataError(
                f"config: {_r(key)} is an option of {_r(owner)}; put it "
                f"in the {_r(owner)} section", param=key)

        for word in table_words:
            try:
                command_plan = command_plan_for(word)
            except Exception:
                # Failure to build another command must not replace
                # the error about this config key.
                continue

            if key in command_plan.slots_by_name:
                return DataError(
                    f"config: {_r(key)} is a positional argument "
                    f"of {_r(word)}; put it in the {_r(word)} section",
                    param=key)

            if any(option.config_key == key
                   for _, option in command_plan.all_options()):
                return DataError(
                    f"config: {_r(key)} is an option of {_r(word)}; "
                    f"put it in the {_r(word)} section", param=key)

        return DataError(
            f"config: {_r(key)} isn't an option here", param=key)


def config_owner_of(plan, key):
    """
    The dotted section a nested converter's option would live in
    (`g` for main(g: group)'s option), for the refusal of a flat key;
    None when no converter beneath declares it.
    """
    for slot in plan.slots:
        if isinstance(slot.child, frontend.Terminal):
            continue
        if key in slot.child.options_by_config_key:
            return slot.name
        deeper = config_owner_of(slot.child, key)
        if deeper is not None:
            return f'{slot.name}.{deeper}'
    for o in plan.options:
        if o.child is not None:
            if key in o.child.options_by_config_key:
                return o.config_key
            deeper = config_owner_of(o.child, key)
            if deeper is not None:
                return f'{o.config_key}.{deeper}'
    return None


def is_class_command(obj):
    """
    A class, or a wrapped class (e.g. big's BoundInnerClass): the
    __wrapped__ convention is functools' and wrapt's, not any one
    library's.
    """
    return isinstance(obj, type) or isinstance(
        getattr(obj, '__wrapped__', None), type)


class ParseState:
    "Parsing context: remaining words, staged calls, and state shared by phases."
    __slots__ = ('words', 'staged', 'dashdash', 'bled', 'tried', 'path', 'popped')
    def __init__(self, argv):
        self.words = deque(argv)        # one shared store of unclaimed tokens
        self.staged = deque()
        self.path = []                  # the command words dispatched, root
                                        # down: what a misplaced option's
                                        # placement is judged against
        self.dashdash = False           # `--` has been seen: by the era that
                                        # just ended, or where a command word
                                        # goes.  After it a dash token is a
                                        # word, not an option, and a second
                                        # `--` is a word nobody has (one `--`
                                        # before a command word, total)
        self.bled = None                # option handlers shared FORWARDS;
                                        # independent of the command's -- state
        self.tried = {}                 # last phase's own and inherited options
        self.popped = []                # nodes that passed an unrecognized word
                                        # to their parent; all supply suggestions

    def unrecognized_word(self, node, word):
        "Diagnose a word that no node accepted as a command."
        dash = word.startswith('-') and not self.dashdash
        if not dash and not node._has_commands:
            error = UsageError(f"unexpected argument {quoted(word, 'argument')}")
        elif dash:
            error = unexpected(word, self.tried, self.dashdash,
                                node.root._option_placements(self.path))
        else:
            # Include subcommand nodes that rejected the word before the
            # traversal returned to this node: the best suggestion may be there.
            error = unknown_command(word, self.popped + [node])
        error.usage = global_trailer(node)
        error.node = node
        return error

    def unexpected_remainder(self, node, token):
        "Diagnose input left after a non-repeating command has finished."
        deepest = node.root._node_at(self.path)
        if token.startswith('-') and not self.dashdash:
            error = unexpected(token, self.tried, self.dashdash,
                                node.root._option_placements(self.path))
            error.usage = global_trailer(node)
        elif deepest._has_commands:
            # The selected command accepts subcommands, but not this word.
            error = UsageError(
                f"unknown command {quoted(token, 'command')} of "
                f"{quoted(deepest._prog(), 'command')}"
                f"{did_you_mean(token, deepest._visible_table(), 'command')}")
            error.usage = overview_trailer(deepest)
        else:
            # A complete command cannot accept another operand, even if that
            # operand happens to name one of its siblings.
            error = UsageError(f"unexpected argument {quoted(token, 'argument')}")
            error.usage = line_trailer(node, deepest._head_usage_units())
        error.node = node if token.startswith('-') and not self.dashdash else deepest
        return error


def warn_deprecated_options(invoked):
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


class EraState:
    """One parsing phase's state for this command-line invocation.

    Era describes the phase; this object owns its argument collector and the
    children summoned by options before their positional arguments are scanned.
    Neighboring phases can therefore borrow its handlers before scan() runs.
    Scanning queues a StagedCall; it never executes user converters.
    """
    def __init__(self, node, era, config=None):
        self.node = node
        self.era = era
        self.config = config
        self.converter = converter_for(era.plan)()
        self.conjured = {}

    def handlers(self):
        "Options available before this phase starts scanning."
        return handlers_of(self.converter, self.conjured)

    def _staged_call(self, parser):
        era = self.era
        if era.kind == 'head':
            return StagedCall('era', self.node, parser)
        if era.kind == 'help':
            return StagedCall('help', self.node, parser, word=era.word)
        return StagedCall('command', self.node, parser,
                           word=era.word, callable=era.callable)

    def _apply_config(self):
        if not self.config:
            return
        # Install deferred config values before scanning. Argv replaces them
        # at the ordinary destinations, without converting overwritten values.
        era = self.era
        owner = self.node if era.kind == 'head' else self.node._children[era.word]
        section = ConfigSection.from_mapping(
            era.plan, frozenset(owner._table()), self.config,
            owner._plan_of, self.node.root.strict)
        section.apply(self.converter.invocation)

    def _attach_usage(self, error, call):
        if self.era.kind == 'head':
            # Precommand failures belong to the program's usage, not a
            # command whose parsing hasn't started yet.
            assert error.usage is None
            error.usage = global_trailer(self.node)
            error._resolve(self.node.plan)
        else:
            call.attach_usage(error)

    def scan(self, state, commands, *, following=None):
        handlers = state.bled or {}
        parser = Engine(state.words, self.converter, commands,
                                dashdash=state.dashdash, conjured=self.conjured)
        call = self._staged_call(parser)
        try:
            self._apply_config()
            parser.enter(self.converter)
            parser.seed(handlers)
            if following is not None and following.era.backwards:
                parser.seed(following.handlers())
            parser._loop()
            parser.check_required()
            self.converter.invocation.prepare()
        except DataError as error:
            self._attach_usage(error, call)
            raise
        state.dashdash = parser.force_positional
        state.bled = parser.handlers if self.era.forwards else None
        state.tried = parser.handlers
        state.staged.append(call)


class StagedCall:
    """
    One unit of execution the parcel/scan pass listed: an era (a
    precommand's converter), a command, or a set's default command.
    execute() converts its
    records in token order and calls the converter; the holder's log
    and the class-as-app env are threaded through.
    """
    __slots__ = ('kind', 'node', 'parser',
                 'immediate', 'word', 'callable', 'done')
    def __init__(self, kind, node, parser, *, word=None, callable=None):
        self.kind = kind
        self.node = node
        self.parser = parser
        # Capture the phase's execution policy when staging the call. A default
        # or ordinary command does not inherit precommand immediacy.
        self.immediate = (kind == 'help' or
                          (kind == 'era' and parser.root.invocation.plan.immediate))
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
        e.node = self.node._children[self.word]
        if isinstance(e, DataError) and e.usage is None:
            node = self.node
            e.usage = line_trailer(
                node, node._children[self.word]._head_usage_units())
        e._resolve(self.parser.root.invocation.plan)

    def execute(self, holder, env):
        """Prepare, execute once, then record a successful result."""
        assert not self.done
        self.done = True

        invocation = self.parser.root.invocation
        if invocation.plan.binds is not None:
            # A previous call constructed the receiver for this method.
            invocation.plan_self = env.get(invocation.plan.binds)

        warn_deprecated_options(self.parser.invoked)
        if self.kind == 'command':
            command = self.node._children[self.word]
            if command._node_restriction == 'deprecated':
                print(f"warning: command {self.word!r} is deprecated",
                      file=_sys.stderr)

        try:
            result = self.node.root.wrapper(self.parser.execute)
        except AppealError as error:
            self._attach_execution_error(error)
            raise

        self._record_result(holder, env, result)
        return result

    def _attach_execution_error(self, error):
        """Give a failure the usage context belonging to this kind of call."""
        error.node = self.node
        if self.kind == 'help':
            return
        if self.kind == 'command':
            self.attach_usage(error)
            return
        if self.kind == 'era':
            trailer = global_trailer
            plan = self.parser.root.invocation.plan
        else:  # default handler: describe the node, not the handler's signature
            trailer = overview_trailer
            plan = self.node.plan
        if isinstance(error, DataError) and error.usage is None:
            error.usage = trailer(self.node)
        error._resolve(plan)

    def _record_result(self, holder, env, result):
        """Keep constructed receivers for later calls and append the log entry."""
        if self.kind == 'help':
            return
        if self.kind == 'default':
            holder.instances.append((None, None))
            return

        plan = self.parser.root.invocation.plan
        if plan.constructs is not None:
            env[plan.constructs] = result
        if self.kind == 'era':
            instance = result if plan.constructs is not None else None
            entry = (None, instance)
        else:  # ordinary command: retain the exact registered callable
            instance = result if is_class_command(self.callable) else None
            entry = (self.callable, instance)
        holder.instances.append(entry)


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

# --8<-- start big iterator context --8<--
# --8<-- requires big license --8<--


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

    @property
    def length(self):
        if self._length is None:
            try:
                self._length = len(self._iterator)
            except TypeError:
                # "undefined" means the same thing for every ctx
                # attribute: it's absent, and hasattr() probes work
                raise AttributeError('length') from None
        return self._length

    @property
    def countdown(self):
        if self._length is None:
            try:
                self._length = len(self._iterator)
            except TypeError:
                raise AttributeError('countdown') from None
        return self.start + self._length - (1 + self.index - self.start)

    def __repr__(self):
        fields = []
        for name in ('previous', 'current', 'next'):
            if hasattr(self, name):
                fields.append(f"{name}={getattr(self, name)!r}")
        s = ", ".join(fields)
        return f'IteratorContext(iterator={self._iterator!r}, start={self.start!r}, index={self.index!r}, is_first={self.is_first!r}, is_last={self.is_last!r}, {s})'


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


# --8<-- end big iterator context --8<--
