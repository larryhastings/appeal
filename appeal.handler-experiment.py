#!/usr/bin/env python3
"""Hand-written handler experiment; independent of the Appeal package.

    python3 appeal.handler-experiment.py           # demonstration
    python3 appeal.handler-experiment.py --test    # self-contained tests

Required/optional positionals, options, recursive converters, *args, fixed-width
trailing operands, and a command-tree experiment with precommands and defaults.
Includes forward option sharing and mutual sharing among precommand eras.
Unbounded opargs are rejected during discovery, including nested repetition.
Includes nested-mapping input and config/argv overlay with trailing reservation.
Overlay of config-supplied repeated collections remains unsupported.
No full compiler, long-option attached values,
command cycling or Option/MultiOption lifecycle.

Discovery, mapping, usage, and completion use the SAME handlers.
Mapper scans words once; allocation fills Invocations directly, without replay.
Options awaiting repeated parents retain their occurrences until allocation.
Handlers supply initial-set/delta count descriptions; discovery prepares them
once. Command entry and converter entry can share a parameter handler.
Signatures are used only to assemble/check Python calls, not to create handlers.
"""

from collections import deque
from math import inf
from collections.abc import Mapping
import inspect
import sys
import unittest


MISSING = object()


class CompletionWord(str):
    "An empty operand whose identity marks the word being completed."


COMPLETION_WORD = CompletionWord('')


class Cursor:
    "A position over shared words, with at most one attached oparg to consume."
    def __init__(self, source):
        self.source = source
        self.offset = 0
        self.attached = MISSING
        self.options_ended = False

    def __len__(self):
        return len(self.source) - self.offset + (self.attached is not MISSING)

    @property
    def position(self):
        return self.offset - (self.attached is not MISSING)

    def __getitem__(self, index):
        if index != 0:
            raise IndexError('only the next word is addressable')
        if self.attached is not MISSING:
            return self.attached
        return self.source[self.position]

    def popleft(self):
        word = self[0]
        if self.attached is not MISSING:
            self.attached = MISSING
        else:
            self.offset += 1
        return word

class InputError(ValueError):
    pass


class DefinitionError(ValueError):
    pass


class OperandCounts:
    "A finite beginning, followed by deltas from each successive maximum."
    def __init__(self, initial, deltas=()):
        self.initial = frozenset(initial)
        self.deltas = frozenset(deltas)
        if any(type(n) is not int or n < 0 for n in self.initial):
            raise DefinitionError('operand counts need nonnegative initial counts')
        if self.deltas and not self.initial:
            raise DefinitionError('operand-count deltas need an initial anchor')
        if any(type(n) is not int or n <= 0 for n in self.deltas):
            raise DefinitionError('operand-count deltas must be positive integers')
        self.anchor = max(self.initial, default=0)
        self.period = max(self.deltas, default=0)
        self.first = min(self.initial, default=inf)
        self.limit = inf if self.deltas else self.anchor

    def __contains__(self, count):
        if type(count) is not int or count < 0:
            return False
        if count <= self.anchor:
            return count in self.initial
        return bool(self.period and
                    (count - self.anchor - 1) % self.period + 1 in self.deltas)


NO_OPERANDS = OperandCounts((0,))
ONE_OPERAND = OperandCounts((1,))


class Frame:
    "One execution of a handler; its output can outlive this frame."
    def __init__(self, path, output=MISSING, oparg=False, parent=None):
        self.path = path
        self.output = output
        self.oparg = oparg
        self.parent = parent


class CallContext:
    "Balance call entry and exit without hiding an exception from the body."
    def __init__(self, executor, function, counts):
        self.executor = executor
        self.function = function
        self.counts = counts

    def __enter__(self):
        self.executor.enter_call(self.function, self.counts)

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            self.executor.leave_call()
        return False


class Executor:
    def __init__(self):
        self.frame = None

    def visit(self, handler, path=(), output=MISSING, oparg=False):
        previous = self.frame
        frame = Frame(path, output, oparg, previous)
        self.frame = frame
        try:
            handler(self)
            return frame.output
        finally:
            self.frame = previous

    def call(self, function, *, counts):
        return CallContext(self, function, counts)

    def leave_call(self):
        # Returning from a handler does not execute the user's callable.
        pass


class Call:
    "Python binding and the operand counts supplied by its handler."
    def __init__(self, function, counts):
        self.counts = OperandCounts(*counts)
        self.function = function
        self.signature = inspect.signature(function)
        if any(p.kind is p.VAR_KEYWORD
               for p in self.signature.parameters.values()):
            raise DefinitionError('**kwargs is outside this experiment')


class Option:
    "A single destination and callback, shared by all its option spellings."
    def __init__(self, path, handler):
        self.path = path
        self.handler = handler
        self.takes_opargs = False


class Discovery(Executor):
    def __init__(self):
        super().__init__()
        self.calls = {}
        self.options = {}
        self.option_paths = set()
        self.active = set()
        self.repeat_paths = set()
        self.trailing_width = 0

    def visit(self, handler, path=(), output=MISSING, oparg=False):
        if handler in self.active:
            raise DefinitionError('recursive handler cycle')
        self.active.add(handler)
        try:
            return super().visit(handler, path, output, oparg)
        finally:
            self.active.remove(handler)

    def enter_call(self, function, counts):
        self.calls[self.frame.path] = Call(function, counts)
        self.frame.output = self.calls[self.frame.path].counts

    def positional(self, name, handler, *, required=True):
        path = self.frame.path + (name,)
        self.visit(handler, path)

    def trailing_operand(self, name, handler, *, required=True):
        if any(self.frame.path[:len(path)] == path for path in self.option_paths):
            raise DefinitionError('trailing operands inside options are not prototyped')
        counts = self.visit(handler, self.frame.path + (name,))
        if counts.deltas or len(counts.initial) != 1 or counts.first == 0:
            raise DefinitionError('trailing operands must have fixed positive width')
        width = counts.first
        if not required and width != 1:
            raise DefinitionError('optional multiword trailing operands are not prototyped')
        self.trailing_width += width

    def repeat(self, name, handler):
        parameter = self.calls[self.frame.path].signature.parameters[name]
        if parameter.kind is not parameter.VAR_POSITIONAL:
            raise DefinitionError(f'{name} is not a *args parameter')
        path = self.frame.path + (name,)
        owner = max((p for p in self.option_paths if path[:len(p)] == p),
                    key=len, default=())
        if owner:
            raise DefinitionError(
                f'{".".join(owner)}: unbounded opargs are not allowed '
                f'(*{".".join(path)})')
        if any(path[:len(previous)] != previous for previous in self.repeat_paths):
            raise DefinitionError('sibling repetitions are not allowed')
        self.repeat_paths.add(path)
        counts = self.visit(handler, path)
        if counts.limit == 0:
            raise DefinitionError(f'*{name} element consumed no input')

    def map_option(self, name, spellings, handler):
        path = self.frame.path + (name,)
        option = Option(path, handler)
        self.option_paths.add(path)
        for spelling in spellings:
            previous = self.options.get(spelling)
            if previous is not None:
                raise DefinitionError(
                    f'{spelling} is declared twice: '
                    f'{".".join(previous.path)} and {".".join(path)}')
            self.options[spelling] = option
        option.takes_opargs = self.visit(handler, path).limit != 0

    def value(self, converter):
        self.frame.output = ONE_OPERAND

    def literal(self, value):
        self.frame.output = NO_OPERANDS


class Deferred:
    def __init__(self):
        self.result = MISSING

    def resolve(self):
        if self.result is MISSING:
            self.result = self.evaluate()
        return self.result


def resolve(value):
    return value.resolve() if isinstance(value, Deferred) else value


class Conversion(Deferred):
    def __init__(self, converter, text, path):
        super().__init__()
        self.converter = converter
        self.text = text
        self.path = path

    def evaluate(self):
        try:
            return self.converter(self.text)
        except (ValueError, TypeError) as error:
            raise InputError(f'{".".join(self.path)}: {error}') from None


class Invocation(Deferred):
    "One prospective Python call. Omission stays omission."
    def __init__(self, call):
        super().__init__()
        self.call = call
        self.values = {}
        self.prepared = None

    def arguments(self):
        args, kwargs = [], {}
        gap = False
        for p in self.call.signature.parameters.values():
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD):
                if p.name not in self.values:
                    gap = True
                elif not gap:
                    args.append(self.values[p.name])
                elif p.kind is p.POSITIONAL_ONLY:
                    raise InputError(f'unfilled positional gap before {p.name}')
                else:
                    kwargs[p.name] = self.values[p.name]
            elif p.kind is p.VAR_POSITIONAL:
                values = self.values.get(p.name, ())
                if gap and values:
                    raise InputError(f'unfilled positional gap before *{p.name}')
                args.extend(values)
            elif p.name in self.values:
                kwargs[p.name] = self.values[p.name]
        return args, kwargs

    def validate(self):
        if self.prepared is not None:
            return
        args, kwargs = self.arguments()
        try:
            self.call.signature.bind(*args, **kwargs)
        except TypeError as error:
            raise InputError(str(error)) from None
        for value in (*args, *kwargs.values()):
            if isinstance(value, Invocation):
                value.validate()
        self.prepared = args, kwargs

    def evaluate(self):
        self.validate()
        args, kwargs = self.prepared
        return self.call.function(*(resolve(v) for v in args),
                                  **{k: resolve(v) for k, v in kwargs.items()})


class OptionOccurrence:
    "One supplied option, including those still awaiting a repeated parent."
    def __init__(self, option, position):
        self.option = option
        self.position = position
        self.value = MISSING


class OptionAttachments:
    "Resolve owners in order; preview writes stay separate until apply()."
    def __init__(self, program, root, repetitions=None):
        self.program = program
        self.root = root
        self.repetitions = repetitions
        self.updates = {}

    def owner(self, path, position):
        invocation = self.root
        prefix = ()
        for name in path:
            prefix += (name,)
            if prefix in self.program.repeat_paths:
                if self.repetitions is None:
                    return None
                instances = self.repetitions.get((invocation, prefix), ())
                if not instances:
                    raise InputError(f'{".".join(prefix)}: option requires an element')
                instance = next(i for i in instances if i.accepts(position))
                invocation = instance.value
                continue
            updates = self.updates.setdefault(invocation, {})
            value = updates.get(name, invocation.values.get(name, MISSING))
            if value is MISSING:
                if prefix in self.program.option_paths:
                    raise InputError(f'specify {".".join(prefix)} before its sub-options')
                value = updates[name] = Invocation(self.program.calls[prefix])
            invocation = value
        return invocation

    def attach(self, occurrence):
        parent = self.owner(occurrence.option.path[:-1], occurrence.position)
        if parent is None:
            return False
        self.updates.setdefault(parent, {})[occurrence.option.path[-1]] = occurrence.value
        return True

    def apply(self):
        for invocation, values in self.updates.items():
            invocation.values.update(values)
        self.updates.clear()


class OptionScanner:
    "Recognize options once; their handlers consume opargs without dash checks."
    @property
    def options_ended(self):
        return self.words.options_ended

    def scan_options(self):
        while self.words and not self.options_ended:
            word = self.words[0]
            if word == '--':
                self.words.popleft()
                self.words.options_ended = True
                return
            binding = self.bindings.get(word)
            if (binding is None and len(word) > 2 and word.startswith('-')
                    and not word.startswith('--') and word[:2] in self.bindings):
                self.words.popleft()
                self.consume_bundle(word)
                continue
            if binding is None:
                if not word.startswith('-') or word == '-':
                    return
                try:
                    float(word)
                except ValueError:
                    raise InputError(f'unknown option {word}') from None
                return
            self.words.popleft()
            self.consume_option(binding)

    def consume_bundle(self, word):
        for index in range(1, len(word)):
            spelling = '-' + word[index]
            binding = self.bindings.get(spelling)
            if binding is None:
                raise InputError(f'unknown option {spelling} in {word!r}')
            if binding.option.takes_opargs:
                if index + 1 < len(word):
                    self.words.attached = word[index + 1:]
                self.consume_option(binding)
                return
            self.consume_option(binding)


class ArgumentRequest:
    "Per-run grouping and supplied values, referring to prepared static counts."
    def __init__(self, path, counts, *, children=None, supplied=MISSING):
        self.path = path
        self.counts = counts
        self.needed = counts.first
        self.children = children
        self.supplied = supplied
        self.required = True
        self.repeated = False
        self.trailing = False
        self.literal = MISSING


class ArgumentRequests(Executor):
    "Ask handlers for positional requests, retaining config values and converters."
    def __init__(self, program, supplied=MISSING):
        super().__init__()
        self.program = program
        self.supplied = supplied

    def enter_call(self, function, counts):
        self.frame.output = ArgumentRequest(self.frame.path,
            self.program.calls[self.frame.path].counts, children=[], supplied=self.supplied)

    def leave_call(self):
        request = self.frame.output
        if isinstance(request.supplied, Invocation) and request.supplied.values:
            request.needed = sum(child.needed for child in request.children)

    def positional(self, name, handler, *, required=True):
        parent = self.supplied
        self.supplied = parent.values.get(name, MISSING) if isinstance(parent, Invocation) else MISSING
        try:
            request = self.visit(handler, self.frame.path + (name,))
        finally:
            self.supplied = parent
        request.required = required
        if not required:
            request.needed = 0
        self.frame.output.children.append(request)

    def repeat(self, name, handler):
        self.positional(name, handler)
        self.frame.output.children[-1].repeated = True
        self.frame.output.children[-1].needed = 0

    def trailing_operand(self, name, handler, *, required=True):
        self.positional(name, handler, required=required)
        self.frame.output.children[-1].trailing = True

    def map_option(self, name, spellings, handler):
        pass

    def value(self, converter):
        self.frame.output = ArgumentRequest(self.frame.path, ONE_OPERAND, supplied=self.supplied)
        self.frame.output.needed = int(self.supplied is MISSING)
        self.frame.output.converter = converter

    def literal(self, value):
        self.frame.output = ArgumentRequest(self.frame.path, NO_OPERANDS, children=[])
        self.frame.output.literal = value


class Operand:
    "A positional word and its original location, retained after scanning."
    def __init__(self, text, position, options=True):
        self.text = text
        self.position = position
        self.options = options


class RepeatedInstance:
    "An actual repeated value and the option positions belonging to it."
    def __init__(self, value, end, previous_end=None, last=False):
        self.value = value
        self.end = end
        self.previous_end = previous_end
        self.last = last

    def accepts(self, position):
        return ((self.previous_end is None or position > self.previous_end)
                and (self.last or position <= self.end))


class ArgumentAllocation:
    "Distribute recorded operands directly into the calls that need them."
    def __init__(self, mapper):
        self.mapper = mapper
        self.root = mapper.root
        self.repetitions = {}
        self.instances = []

    def allocate(self, request, operands):
        self.assign_call(request, operands, self.root)

    def call(self, request, supplied):
        if (request.children is not None and request.literal is MISSING
                and not isinstance(supplied, Invocation)):
            return Invocation(self.mapper.program.calls[request.path])
        return supplied

    def assign_call(self, request, operands, invocation):
        trailing = [c for c in request.children if c.trailing]
        body = [c for c in request.children if not c.trailing]
        required = sum(c.needed for c in trailing)
        if len(operands) < required:
            raise InputError(f'trailing operands require {required} words')
        optional_budget = max(0, len(operands) - required - sum(c.needed for c in body))
        widths = []
        for child in trailing:
            extra = min(child.counts.limit - child.needed, optional_budget)
            width = child.needed + extra
            optional_budget -= extra
            widths.append(width)
        count = sum(widths)
        body_operands = operands[:-count] if count else operands
        suffix_operands = operands[-count:] if count else ()
        self.assign_children(body, body_operands, invocation)
        offset = 0
        for child, width in zip(trailing, widths):
            self.assign_parameter(child, suffix_operands[offset:offset + width], invocation)
            offset += width

    def assign_parameter(self, request, operands, parent):
        name = request.path[-1]
        previous = parent.values.get(name, MISSING)
        conjured = isinstance(previous, Invocation) or any(
            occurrence.option.path[:len(request.path)] == request.path
            and all(instance.accepts(occurrence.position) for instance in self.instances)
            for occurrence in self.mapper.pending)
        if not operands and request.children is None and previous is not MISSING:
            return
        if operands or request.required or conjured:
            previous = self.call(request, previous)
            if isinstance(previous, Invocation):
                parent.values[name] = previous
            value = self.assign_instance(request, operands, previous)
            parent.values[name] = value

    def assign_instance(self, request, operands, supplied=MISSING):
        if request.literal is not MISSING:
            return request.literal
        if request.children is not None:
            invocation = self.call(request, supplied)
            self.assign_call(request, operands, invocation)
            return invocation
        if not operands:
            raise InputError(f'missing operand {".".join(request.path)}')
        operand, = operands
        if operand.text is COMPLETION_WORD:
            raise CompletionBoundary(request.path, request.converter, options=operand.options)
        return Conversion(request.converter, operand.text, request.path)

    def assign_children(self, children, operands, parent):
        offset = 0
        for child in children:
            remaining = len(operands) - offset
            if child.repeated:
                instances = []
                self.repetitions[parent, child.path] = instances
                values = parent.values.setdefault(child.path[-1], [])
                while offset < len(operands):
                    width = min(child.counts.limit, len(operands) - offset)
                    if not width:
                        raise DefinitionError(f'*{child.path[-1]} element consumed no input')
                    words = operands[offset:offset + width]
                    value = self.call(child, MISSING)
                    previous_end = instances[-1].end if instances else None
                    instance = RepeatedInstance(value, words[-1].position, previous_end,
                                                last=offset + width == len(operands))
                    instances.append(instance)
                    values.append(value)
                    self.instances.append(instance)
                    try:
                        value = self.assign_instance(child, words, value)
                    finally:
                        self.instances.pop()
                    values[-1] = instance.value = value
                    offset += width
            else:
                width = min(child.counts.limit, remaining)
                self.assign_parameter(child, operands[offset:offset + width], parent)
                offset += width
        if offset != len(operands):
            operand = operands[offset]
            if operand.text is COMPLETION_WORD:
                raise CompletionBoundary(options=operand.options)
            raise InputError(f'unexpected operand {operand.text!r}')


class OptionBinding:
    "An option's fixed destination, even when encountered in another era."
    def __init__(self, option, era):
        self.option = option
        self.era = era


class Mapper(OptionScanner):
    "Scan words once, then allocate operands into prospective Python calls."
    def __init__(self, program, words, *, root=MISSING):
        self.program = program
        self.words = words if isinstance(words, Cursor) else Cursor(tuple(words))
        self.root = Invocation(program.calls[()]) if root is MISSING else root
        self.attachments = OptionAttachments(program, self.root)
        self.active = {}
        self.occurrences = []
        self.pending = deque()
        self.repetitions = {}
        self.operands = []
        self.request = None
        self.allocated = False
        bindings = {option: OptionBinding(option, self)
                    for option in dict.fromkeys(program.options.values())}
        self.bindings = {name: bindings[option] for name, option in program.options.items()}

    def map(self, *, terminal=True):
        self.request = ArgumentRequests(self.program, self.root).visit(self.program.handler)
        while True:
            self.scan_options()
            if not terminal and len(self.operands) == self.request.counts.limit:
                break
            if not self.words:
                break
            self.operands.append(Operand(self.words[0], self.words.position,
                                         not self.options_ended))
            self.words.popleft()
        self.allocate()
        return self

    def allocate(self):
        allocation = ArgumentAllocation(self)
        allocation.allocate(self.request, self.operands)
        self.repetitions = allocation.repetitions
        self.allocated = True
        self.attachments.repetitions = self.repetitions
        while self.pending:
            occurrence = self.pending.popleft()
            self.attachments.attach(occurrence)
        self.attachments.apply()

    def consume_option(self, binding):
        option, owner = binding.option, binding.era
        for length in range(1, len(option.path)):
            prefix = option.path[:length]
            if prefix in owner.program.option_paths and prefix not in owner.active:
                raise InputError(f'specify {".".join(prefix)} before its sub-options')
        for path in tuple(owner.active):
            if path[:len(option.path)] == option.path:
                del owner.active[path]
        occurrence = OptionOccurrence(option, self.words.position)
        # The handler describes bounded opargs. It consumes them here once,
        # without interpreting dashes or executing any user converters.
        occurrence.value = OptionInput(owner.program, self.words).visit(
            option.handler, option.path, oparg=True)
        owner.active[option.path] = occurrence
        owner.occurrences.append(occurrence)
        if not owner.attachments.attach(occurrence):
            owner.pending.append(occurrence)
        owner.attachments.apply()

    def validate(self):
        self.root.validate()
        for occurrence in self.occurrences:
            if isinstance(occurrence.value, Invocation):
                occurrence.value.validate()

    def execute(self):
        self.validate()
        for occurrence in self.occurrences:
            resolve(occurrence.value)
        return self.root.resolve()


class OptionInput(Executor):
    "Visit an option's handler once, consuming its bounded opargs literally."
    def __init__(self, program, words):
        super().__init__()
        self.program = program
        self.words = words

    def enter_call(self, function, counts):
        self.frame.output = Invocation(self.program.calls[self.frame.path])

    def map_option(self, name, spellings, handler):
        pass

    def positional(self, name, handler, *, required=True):
        if self.words or required:
            path = self.frame.path + (name,)
            self.frame.output.values[name] = self.visit(handler, path, oparg=True)

    def value(self, converter):
        if not self.words:
            raise InputError(f'missing operand {".".join(self.frame.path)}')
        if self.words[0] is COMPLETION_WORD:
            raise CompletionBoundary(self.frame.path, converter, options=False)
        self.frame.output = Conversion(converter, self.words.popleft(), self.frame.path)

    def literal(self, value):
        self.frame.output = value


class CompletionBoundary(Exception):
    "Possible destinations of the unfinished word; never executes converters."
    def __init__(self, path=None, converter=None, *, options=False, values=None, spellings=None):
        if values is None:
            values = {path: converter} if path is not None else {}
        self.values = values
        self.options = options
        self.spellings = spellings

    def result(self, bindings, prefix, commands=()):
        if self.spellings is None:
            options = tuple(available_options(bindings, prefix)) if self.options else ()
        else:
            options = tuple(name for name in self.spellings if name.startswith(prefix))
        commands = tuple(name for name in commands if name.startswith(prefix))
        return CompletionResult(self.values, options, prefix, commands)


class Completion(Mapper):
    "Scan once; ask allocation where the unfinished operand could land."
    def operand_variants(self):
        # The cursor can be an option instead of a new positional operand.
        yield self.operands[:-1]
        for future in range(self.program.trailing_width + 1):
            yield self.operands + [Operand('', len(self.words.source) + i)
                                   for i in range(future)]

    def preview(self, operands):
        allocation = ArgumentAllocation(self)
        allocation.root = Invocation(self.program.calls[()])
        boundary = CompletionBoundary(options=not self.options_ended)
        try:
            allocation.allocate(self.request, operands)
        except CompletionBoundary as reached:
            boundary = reached
        attachments = OptionAttachments(self.program, allocation.root, allocation.repetitions)
        for occurrence in self.pending:
            attachments.attach(occurrence)
        return boundary, attachments

    def allocate(self):
        cursor = next((word for word in self.operands if word.text is COMPLETION_WORD), None)
        if cursor is None:
            return super().allocate()
        values = {}
        spellings = set()
        errors = []
        found = False
        # Every preview uses the same allocator, never a second token parser.
        for operands in self.operand_variants():
            try:
                boundary, attachments = self.preview(operands)
            except InputError as error:
                errors.append(error)
                continue
            found = True
            values.update(boundary.values)
            if boundary.options:
                spellings.update(available_options(self.bindings, '', cursor.position,
                                                   previews={self: attachments}))
        if not found:
            if errors:
                raise errors[0]
            raise DefinitionError('completion cursor was not reached')
        raise CompletionBoundary(values=values, options=bool(spellings),
                                 spellings=tuple(name for name in self.bindings if name in spellings))


class CompletionResult:
    "Possible value destinations and option spellings, not shell-formatted text."
    def __init__(self, values, options, prefix, commands=()):
        self.values = values
        self.options = options
        self.prefix = prefix
        self.commands = commands


def available_options(bindings, prefix, position=None, *, previews=None):
    "Sub-options require an actual parent option occurrence, not a trial parse."
    for name, binding in bindings.items():
        if not name.startswith(prefix):
            continue
        owner, path = binding.era, binding.option.path
        if not all(path[:n] not in owner.program.option_paths or path[:n] in owner.active
                   for n in range(1, len(path))):
            continue
        if (previews is not None and owner in previews
                and any(path[:n] in owner.program.repeat_paths for n in range(1, len(path)))):
            try:
                previews[owner].owner(path[:-1], position)
            except InputError:
                continue
        yield name


class Usage(Executor):
    def enter_call(self, function, counts):
        self.frame.output = []

    def positional(self, name, handler, *, required=True):
        parts = self.visit(handler, self.frame.path + (name,))
        text = ' '.join(parts)
        self.frame.output.append(text if required else f'[{text}]')

    def repeat(self, name, handler):
        parts = self.visit(handler, self.frame.path + (name,))
        self.frame.output.append('[' + ' '.join(parts) + ']...')

    def trailing_operand(self, name, handler, *, required=True):
        self.positional(name, handler, required=required)

    def map_option(self, name, spellings, handler):
        parts = self.visit(handler, self.frame.path + (name,))
        text = ' '.join(['|'.join(spellings)] + parts)
        self.frame.output.append(f'[{text}]')

    def value(self, converter):
        self.frame.output = [f'<{".".join(self.frame.path)}>']

    def literal(self, value):
        self.frame.output = []


class TypedConversion(Conversion):
    "A config leaf, deferred like a CLI conversion but already typed."
    numeric_types = {int: (int,), float: (int, float), complex: (int, float, complex)}

    def evaluate(self):
        expected = self.numeric_types.get(self.converter)
        if expected is not None:
            if isinstance(self.text, bool) or not isinstance(self.text, expected):
                raise InputError(f'{".".join(self.path)}: expected {self.converter.__name__}')
        if self.converter is bool and not isinstance(self.text, bool):
            raise InputError(f'{".".join(self.path)}: expected a boolean')
        if self.converter is str:
            # Match the mapping reader's identity terminal: do not stringify
            # typed config values just because a CLI leaf defaults to str.
            return self.text
        return super().evaluate()


class Configuration(Executor):
    "Run the same handlers over nested mappings, producing ordinary Invocations."
    def __init__(self, program, *, allow_repeated=True):
        super().__init__()
        self.program = program
        self.allow_repeated = allow_repeated
        self.data = MISSING
        self.used = set()

    def read(self, handler, data, path=()):
        previous = self.data, self.used
        self.data, self.used = data, set()
        try:
            return self.visit(handler, path)
        finally:
            self.data, self.used = previous

    def enter_call(self, function, counts):
        if self.data is MISSING:
            self.data = {}
        if not isinstance(self.data, Mapping):
            raise InputError(f'{".".join(self.frame.path) or "configuration"}: expected a mapping')
        self.frame.output = Invocation(self.program.calls[self.frame.path])

    def leave_call(self):
        unknown = self.data.keys() - self.used
        if unknown:
            raise InputError(f'{".".join(self.frame.path) or "configuration"}: '
                             f'unknown keys {sorted(map(repr, unknown))}')

    def positional(self, name, handler, *, required=True):
        self.used.add(name)
        if name in self.data or required:
            value = self.read(handler, self.data.get(name, MISSING), self.frame.path + (name,))
            if value is not MISSING:
                self.frame.output.values[name] = value

    def map_option(self, name, spellings, handler):
        self.positional(name, handler, required=False)

    def trailing_operand(self, name, handler, *, required=True):
        self.positional(name, handler, required=required)

    def repeat(self, name, handler):
        self.used.add(name)
        if name not in self.data:
            return
        if not self.allow_repeated:
            raise DefinitionError('overlay of configured repeated collections is not prototyped')
        values = self.data[name]
        if not isinstance(values, (list, tuple)):
            raise InputError(f'{".".join(self.frame.path + (name,))}: expected a list or tuple')
        self.frame.output.values[name] = [
            self.read(handler, value, self.frame.path + (name,)) for value in values]

    def value(self, converter):
        if self.data is MISSING:
            self.frame.output = MISSING
        else:
            self.frame.output = TypedConversion(converter, self.data, self.frame.path)

    def literal(self, value):
        # This experiment's literal handlers describe flags. Typed input sets
        # their boolean value; False is not parsed as text or treated as absent.
        if not isinstance(value, bool):
            raise DefinitionError('config literals other than boolean flags are not prototyped')
        self.frame.output = TypedConversion(bool, self.data, self.frame.path)


class Program:
    def __init__(self, handler):
        self.handler = handler
        discovery = Discovery()
        discovery.visit(handler)
        self.calls = discovery.calls
        self.options = discovery.options
        self.option_paths = discovery.option_paths
        self.repeat_paths = discovery.repeat_paths
        self.trailing_width = discovery.trailing_width

    def parse(self, words, *, config=MISSING):
        root = MISSING
        if config is not MISSING:
            root = Configuration(self, allow_repeated=False).read(self.handler, config)
        plan = Mapper(self, words, root=root)
        plan.map()
        plan.validate()
        return plan

    def run(self, words, *, config=MISSING):
        return self.parse(words, config=config).execute()

    def from_mapping(self, mapping):
        invocation = Configuration(self).read(self.handler, mapping)
        invocation.validate()
        return invocation

    def usage(self, name='tool'):
        return ' '.join([name] + Usage().visit(self.handler))

    def complete(self, words, prefix=''):
        "Complete one word at end of input; words excludes that unfinished word."
        mapper = Completion(self, (*words, COMPLETION_WORD))
        try:
            mapper.map()
        except CompletionBoundary as boundary:
            return boundary.result(mapper.bindings, prefix)
        raise DefinitionError('completion cursor was not reached')


class Era:
    def __init__(self, handler, program, terminal, share, immediate):
        self.handler = handler
        self.program = program
        self.terminal = terminal
        self.share = share
        self.immediate = immediate
        bindings = {option: OptionBinding(option, self)
                    for option in dict.fromkeys(program.options.values())}
        self.bindings = {name: bindings[option] for name, option in program.options.items()}


class OptionAvailability:
    "The same availability calculation for discovery, usage, and live parsing."
    def __init__(self, eras, inherited):
        self.bindings = dict(inherited)
        self.carry_dashdash = not eras or any(era.share for era in eras)
        self.forwarded = dict(inherited) if not eras or eras[-1].share else {}
        for era in eras:
            for name, binding in era.bindings.items():
                if name in self.bindings and self.bindings[name] is not binding:
                    raise DefinitionError(f'option {name} has two available destinations')
                self.bindings[name] = binding
                if era.share:
                    self.forwarded[name] = binding


class CommandFrame:
    def __init__(self):
        self.commands = {}
        self.default = None
        self.parser = None
        self.terminal = False
        self.eras = []
        self.era_index = 0
        self.scope = None
        self.parts = []
        self.lines = []


class CommandTraversal:
    "Command handlers control the traversal, just like converter handlers."
    def __init__(self, program):
        self.program = program
        self.frame = None
        self.inherited = {}

    def new_frame(self, handler):
        return CommandFrame()

    def scope(self):
        if self.frame.scope is None:
            self.frame.scope = OptionAvailability(self.frame.eras, self.inherited)
        return self.frame.scope

    def visit_child(self, handler):
        inherited = self.inherited
        self.inherited = self.scope().forwarded
        try:
            return self.visit(handler)
        finally:
            self.inherited = inherited

    def visit(self, handler):
        previous = self.frame
        self.frame = self.new_frame(handler)
        try:
            handler(self)
            return self.frame
        finally:
            self.frame = previous

    def map_command(self, name, handler):
        if name in self.frame.commands:
            raise DefinitionError(f'duplicate command {name}')
        self.frame.commands[name] = handler

    def map_default(self, handler):
        if self.frame.default is not None:
            raise DefinitionError('duplicate default handler')
        self.frame.default = handler


class CommandDiscovery(CommandTraversal):
    def __init__(self, program):
        super().__init__(program)
        self.active = set()

    def visit(self, handler):
        if handler in self.active:
            raise DefinitionError('recursive command handler cycle')
        self.active.add(handler)
        try:
            frame = super().visit(handler)
            if frame.scope is None:
                frame.scope = OptionAvailability(frame.eras, self.inherited)
            self.program.commands[handler] = tuple(frame.eras)
            return frame
        finally:
            self.active.remove(handler)

    def era(self, handler, *, terminal=False, share=False, immediate=False):
        if self.frame.scope is not None:
            raise DefinitionError('declare eras before commands')
        if handler not in self.program.eras:
            self.program.eras[handler] = Program(handler)
        description = self.program.eras[handler]
        if not terminal and (description.trailing_width or description.repeat_paths):
            raise DefinitionError('variable-width precommand eras are not prototyped')
        self.frame.eras.append(Era(handler, description, terminal, share, immediate))

    def end_era(self):
        pass

    def map_command(self, name, handler):
        super().map_command(name, handler)
        self.visit_child(handler)

    def map_default(self, handler):
        super().map_default(handler)
        self.visit_child(handler)

    def dispatch(self):
        pass


class CommandMapper(CommandTraversal):
    parser_type = Mapper

    def __init__(self, program, words):
        super().__init__(program)
        self.words = Cursor(tuple(words))
        self.execution = Execution()

    def map(self):
        self.visit(self.program.handler)
        if self.words:
            raise InputError(f'unexpected operand {self.words[0]!r}')

    def new_frame(self, handler):
        frame = CommandFrame()
        frame.eras = []
        for description in self.program.commands[handler]:
            era = self.parser_type(description.program, self.words)
            era.share = description.share
            era.immediate = description.immediate
            frame.eras.append(era)
        frame.scope = OptionAvailability(frame.eras, self.inherited)
        for era in frame.eras:
            era.bindings = frame.scope.bindings
        return frame

    def era(self, handler, *, terminal=False, share=False, immediate=False):
        state = self.frame.eras[self.frame.era_index]
        self.frame.era_index += 1
        self.frame.parser = state
        self.frame.terminal = terminal
        self.execution.staged.append(state)

    def end_era(self):
        parser = self.frame.parser
        parser.map(terminal=self.frame.terminal)

    def dispatch(self):
        self.words.options_ended &= self.scope().carry_dashdash
        if not self.words:
            if self.frame.default is None:
                raise InputError('a command is required')
            self.visit_child(self.frame.default)
            return
        name = self.words.popleft()
        handler = self.frame.commands.get(name)
        if handler is None:
            raise InputError(f'unknown command {name!r}')
        self.visit_child(handler)


class Execution:
    "Prepared eras and the one structural failure that stopped mapping."
    def __init__(self):
        self.staged = deque()
        self.problem = None

    def execute(self):
        results = []
        deferred = deque()
        while self.staged:
            era = self.staged.popleft()
            if not era.immediate:
                deferred.append(era)
                continue
            result = era.execute()
            results.append(result)
            if isinstance(result, int) and not isinstance(result, bool) and result:
                return results
        if self.problem is not None:
            raise self.problem
        for era in deferred:
            era.validate()
        while deferred:
            results.append(deferred.popleft().execute())
        return results


class CommandUsage(CommandTraversal):
    def new_frame(self, handler):
        frame = CommandFrame()
        frame.eras = self.program.commands[handler]
        frame.scope = OptionAvailability(frame.eras, self.inherited)
        for name, binding in self.inherited.items():
            parts = Usage().visit(binding.option.handler, binding.option.path)
            frame.parts.append('[' + ' '.join([name] + parts) + ' (shared)]')
        return frame

    def era(self, handler, *, terminal=False, share=False, immediate=False):
        self.frame.parts.extend(Usage().visit(handler))

    def end_era(self):
        pass

    def map_command(self, name, handler):
        super().map_command(name, handler)
        child = self.visit_child(handler)
        for line in child.lines or [child.parts]:
            self.frame.lines.append(self.frame.parts + [name] + line)

    def map_default(self, handler):
        super().map_default(handler)
        child = self.visit_child(handler)
        for line in child.lines or [child.parts]:
            self.frame.lines.append(self.frame.parts + line + ['(default)'])

    def dispatch(self):
        pass


class CommandCompletionResult(Exception):
    def __init__(self, boundary, bindings, commands=()):
        self.boundary = boundary
        self.bindings = bindings
        self.commands = commands


class CommandCompletion(CommandMapper):
    parser_type = Completion

    def end_era(self):
        try:
            super().end_era()
        except CompletionBoundary as boundary:
            raise CommandCompletionResult(boundary, self.scope().bindings) from None

    def dispatch(self):
        if self.words and self.words[0] is COMPLETION_WORD:
            boundary = CompletionBoundary(options=not self.words.options_ended)
            raise CommandCompletionResult(boundary, self.scope().bindings,
                                          tuple(self.frame.commands))
        super().dispatch()


class CommandProgram:
    def __init__(self, handler):
        self.handler = handler
        self.eras = {}
        self.commands = {}
        CommandDiscovery(self).visit(handler)

    def run(self, words):
        plan = CommandMapper(self, words)
        try:
            plan.map()
        except InputError as error:
            plan.execution.problem = error
        return plan.execution.execute()

    def usage(self, name='tool'):
        frame = CommandUsage(self).visit(self.handler)
        return '\n'.join(' '.join([name] + line)
                         for line in frame.lines or [frame.parts])

    def complete(self, words, prefix=''):
        mapper = CommandCompletion(self, (*words, COMPLETION_WORD))
        try:
            mapper.map()
        except CommandCompletionResult as result:
            return result.boundary.result(result.bindings, prefix, result.commands)
        raise DefinitionError('command completion cursor was not reached')


# The "generated" part: handwritten, straight-line descriptions.
# None of these functions branches on executor type or token contents.

def value_string(e):
    e.value(str)


def value_int(e):
    e.value(int)


def value_float(e):
    e.value(float)


def flag_true(e):
    e.literal(True)


def int_float(i: int, f: float):
    return i, f


def handle_int_float(e):
    with e.call(int_float, counts=((2,), ())):
        parameters_int_float(e)


def parameters_int_float(e):
    e.positional('i', value_int)
    e.positional('f', value_float)


def rectangle(start: int_float, end: int_float):
    return start, end


def handle_rectangle(e):
    with e.call(rectangle, counts=((4,), ())):
        parameters_rectangle(e)


def parameters_rectangle(e):
    e.positional('start', handle_int_float)
    e.positional('end', handle_int_float)


def command(name, pair: int_float, extra: int_float = None, *,
            verbose=False, limit=10, bounds: rectangle = None):
    return dict(name=name, pair=pair, extra=extra,
                verbose=verbose, limit=limit, bounds=bounds)


def handle_command(e):
    with e.call(command, counts=((3, 5), ())):
        parameters_command(e)


def parameters_command(e):
    e.map_option('verbose', ('--verbose', '-v'), flag_true)
    e.map_option('limit', ('--limit', '-l'), value_int)
    e.map_option('bounds', ('--bounds', '-b'), handle_rectangle)
    e.positional('name', value_string)
    e.positional('pair', handle_int_float)
    e.positional('extra', handle_int_float, required=False)


def connection(host='localhost', *, timeout=5.0):
    return host, timeout


def handle_connection(e):
    with e.call(connection, counts=((0, 1), ())):
        parameters_connection(e)


def parameters_connection(e):
    e.map_option('timeout', ('--timeout', '-t'), value_float)
    e.positional('host', value_string, required=False)


def fetch(conn: connection = None):
    return conn


def handle_fetch(e):
    with e.call(fetch, counts=((0, 1), ())):
        parameters_fetch(e)


def parameters_fetch(e):
    e.positional('conn', handle_connection, required=False)


def total(label, *numbers: int, verbose=False):
    return label, numbers, verbose


def handle_total(e):
    with e.call(total, counts=((1,), (1,))):
        parameters_total(e)


def parameters_total(e):
    e.map_option('verbose', ('--verbose', '-v'), flag_true)
    e.positional('label', value_string)
    e.repeat('numbers', value_int)


def pairs(*values: int_float, verbose=False):
    return values, verbose


def handle_pairs(e):
    with e.call(pairs, counts=((0,), (2,))):
        parameters_pairs(e)


def parameters_pairs(e):
    e.map_option('verbose', ('--verbose', '-v'), flag_true)
    e.repeat('values', handle_int_float)


def word(s, *, bold=False):
    return s, bold


def handle_word(e):
    with e.call(word, counts=((1,), ())):
        parameters_word(e)


def parameters_word(e):
    e.map_option('bold', ('--bold',), flag_true)
    e.positional('s', value_string)


def words(*words: word):
    return words


def handle_words(e):
    with e.call(words, counts=((0,), (1,))):
        parameters_words(e)


def parameters_words(e):
    e.repeat('words', handle_word)


def sources(*paths):
    return paths


def handle_sources(e):
    with e.call(sources, counts=((0,), (1,))):
        parameters_sources(e)


def parameters_sources(e):
    e.repeat('paths', value_string)


def copy(src: sources, dest, *, verbose=False, output=None, bounds=None, conn=None):
    return dict(src=src, dest=dest, verbose=verbose, output=output,
                bounds=bounds, conn=conn)


def handle_copy(e):
    with e.call(copy, counts=((1,), (1,))):
        parameters_copy(e)


def parameters_copy(e):
    e.map_option('verbose', ('--verbose', '-v'), flag_true)
    e.map_option('output', ('--output', '-o'), value_string)
    e.map_option('bounds', ('--bounds',), handle_rectangle)
    e.map_option('conn', ('--connect',), handle_connection)
    e.positional('src', handle_sources)
    e.trailing_operand('dest', value_string)


def copy_with_mode(src: sources, destination, mode='normal', *, note=None):
    return dict(src=src, destination=destination, mode=mode, note=note)


def handle_copy_with_mode(e):
    with e.call(copy_with_mode, counts=((1,), (1,))):
        parameters_copy_with_mode(e)


def parameters_copy_with_mode(e):
    e.map_option('note', ('--note',), value_string)
    e.positional('src', handle_sources)
    e.trailing_operand('destination', value_string)
    e.trailing_operand('mode', value_string, required=False)


def command_copy_with_mode(e):
    e.era(handle_copy_with_mode, terminal=True)
    e.end_era()


def handle_copy_tool(e):
    e.map_command('copy', command_copy_with_mode)
    e.dispatch()


def global_settings(*, verbose=False):
    return ('globals', verbose)


def handle_global_settings(e):
    with e.call(global_settings, counts=((0,), ())):
        parameters_global_settings(e)


def parameters_global_settings(e):
    e.map_option('verbose', ('--verbose', '-v'), flag_true)


def commit(*, message=''):
    return ('commit', message)


def handle_commit(e):
    with e.call(commit, counts=((0,), ())):
        parameters_commit(e)


def parameters_commit(e):
    e.map_option('message', ('--message', '-m'), value_string)


def status(*, verbose=False):
    return ('status', verbose)


def handle_status(e):
    with e.call(status, counts=((0,), ())):
        parameters_status(e)


def parameters_status(e):
    e.map_option('verbose', ('--verbose', '-v'), flag_true)


def remote_settings(*, region='local'):
    return ('remote', region)


def handle_remote_settings(e):
    with e.call(remote_settings, counts=((0,), ())):
        parameters_remote_settings(e)


def parameters_remote_settings(e):
    e.map_option('region', ('--region',), value_string)


def push(destination, *, force=False):
    return ('push', destination, force)


def handle_push(e):
    with e.call(push, counts=((1,), ())):
        parameters_push(e)


def parameters_push(e):
    e.map_option('force', ('--force', '-f'), flag_true)
    e.positional('destination', value_string)


def default_status():
    return ('default',)


def handle_default_status(e):
    with e.call(default_status, counts=((0,), ())):
        parameters_default_status(e)


def parameters_default_status(e):
    pass


def command_commit(e):
    e.era(handle_commit, terminal=True)
    e.end_era()


def command_status(e):
    e.era(handle_status, terminal=True)
    e.end_era()


def command_push(e):
    e.era(handle_push, terminal=True)
    e.end_era()


def command_default(e):
    e.era(handle_default_status, terminal=True)
    e.end_era()


def command_remote(e):
    e.era(handle_remote_settings)
    e.end_era()
    e.map_command('push', command_push)
    e.map_command('status', command_status)
    e.map_default(command_default)
    e.dispatch()


def handle_tool(e):
    e.era(handle_global_settings)
    e.end_era()
    e.map_command('commit', command_commit)
    e.map_command('status', command_status)
    e.map_command('remote', command_remote)
    e.map_default(command_default)
    e.dispatch()


def handle_shared_tool(e):
    e.era(handle_global_settings, share=True)
    e.end_era()
    e.map_command('commit', command_commit)
    e.map_command('push', command_push)
    e.dispatch()


# Test-fixture construction helpers. A real compiler supplies these constants;
# these helpers only assemble the handful of parameterized handwritten fixtures.
class CountReader(Executor):
    def enter_call(self, function, counts):
        self.frame.output = counts

    def positional(self, *args, **kwargs):
        pass

    repeat = trailing_operand = map_option = positional

    def value(self, converter):
        self.frame.output = ((1,), ())

    def literal(self, value):
        self.frame.output = ((0,), ())


def handler_counts(handler):
    return CountReader().visit(handler)


def shift_counts(counts, offset):
    initial, deltas = counts
    return tuple(n + offset for n in initial), deltas


def repeat_counts(counts):
    initial, deltas = counts
    if deltas:
        # An unbounded inner instance greedily takes all the remaining words.
        return tuple(sorted({0, *initial})), deltas
    # Full-width instances precede one possibly partial final instance.
    return (0,), tuple(n for n in initial if n)


def suffix_counts(counts):
    # Fixture shape: repeated body, one required suffix, one optional suffix.
    # For one word the optional slot stays empty; otherwise both slots fill.
    initial, deltas = shift_counts(counts, 2)
    return tuple(sorted({1, *initial})), deltas


class HandlerProtocolTests(unittest.TestCase):
    def test_finite_and_periodic_counts_keep_holes(self):
        finite = OperandCounts((1, 3))
        repeated = OperandCounts((0,), (1, 3))
        self.assertEqual([n for n in range(11) if n in finite], [1, 3])
        self.assertEqual([n for n in range(11) if n in repeated], [0, 1, 3, 4, 6, 7, 9, 10])
        self.assertNotIn(-1, repeated)
        self.assertNotIn(1.0, repeated)
        self.assertEqual(finite.limit, 3)
        self.assertEqual(repeated.limit, inf)

    def test_initial_set_can_precede_a_different_periodic_tail(self):
        counts = OperandCounts((0, 2, 5), (2, 4))
        self.assertEqual([n for n in range(16) if n in counts], [0, 2, 5, 7, 9, 11, 13, 15])
        self.assertIn(1000000001, counts)
        self.assertNotIn(1000000000, counts)

    def test_bad_count_descriptions_are_rejected(self):
        self.assertFalse(any(n in OperandCounts(()) for n in range(10)))
        for initial, deltas in (((), (1,)), ((-1,), ()), ((1.5,), ()),
                                ((0,), (0,)), ((0,), (-1,))):
            with self.subTest(initial=initial, deltas=deltas), self.assertRaises(DefinitionError):
                OperandCounts(initial, deltas)

    def test_declared_counts_match_handwritten_grammars(self):
        handlers = (handle_int_float, handle_rectangle, handle_command,
                    handle_connection, handle_fetch, handle_total, handle_pairs,
                    handle_word, handle_words, handle_sources, handle_copy,
                    handle_copy_with_mode)
        for handler in handlers:
            program = Program(handler)
            counts = program.calls[()].counts
            for n in range(25):
                with self.subTest(handler=handler.__name__, count=n):
                    try:
                        program.parse(['1'] * n)
                    except InputError:
                        accepted = False
                    else:
                        accepted = True
                    self.assertEqual(accepted, n in counts)

    def test_trios_and_gapped_elements_keep_their_patterns(self):
        def trio(a, b, c):
            return a, b, c
        def trio_handler(e):
            with e.call(trio, counts=((3,), ())):
                e.positional('a', value_string)
                e.positional('b', value_string)
                e.positional('c', value_string)
        def gapped(a, pair=None):
            return a, pair
        def gapped_handler(e):
            with e.call(gapped, counts=((1, 3), ())):
                e.positional('a', value_string)
                e.positional('pair', handle_int_float, required=False)
        for handler in (trio_handler, gapped_handler, handle_int_float):
            program = AllocationTests().program(handler)
            counts = program.calls[()].counts
            for n in range(31):
                with self.subTest(handler=handler.__name__, count=n):
                    try:
                        program.parse(['1'] * n)
                    except InputError:
                        accepted = False
                    else:
                        accepted = True
                    self.assertEqual(accepted, n in counts)

    def test_counts_are_prepared_once_and_shared_between_runs(self):
        program = Program(handle_copy_with_mode)
        counts = program.calls[()].counts
        original = OperandCounts.__init__
        def forbidden(*args, **kwargs):
            self.fail('mapping reconstructed static counts')
        try:
            OperandCounts.__init__ = forbidden
            first = program.parse(['A', 'B', 'C'])
            second = program.parse([], config={'destination': 'backup'})
            program.complete(['A'])
        finally:
            OperandCounts.__init__ = original
        self.assertIs(first.request.counts, counts)
        self.assertIs(second.request.counts, counts)
        self.assertNotEqual(first.request.needed, second.request.needed)
        self.assertIsNot(first.root, second.root)
        self.assertEqual(first.execute()['src'], ('A',))
        self.assertEqual(second.execute()['destination'], 'backup')

    def test_nested_and_parameterized_count_descriptions_match_allocation(self):
        programs = [RepeatedOwnershipTests.program(pair=pair, trailing=trailing)
                    for pair in (False, True) for trailing in (False, True)]
        programs += [NestedRepetitionTests.program(element=element, trailing=trailing)
                     for element in (handle_word, handle_int_float)
                     for trailing in (False, True)]
        programs += [NestedTrailingTests.wrap(handle_copy_with_mode, optional=optional,
                                              outer_suffix=outer_suffix)
                     for optional in (False, True) for outer_suffix in (False, True)]
        for index, program in enumerate(programs):
            counts = program.calls[()].counts
            for n in range(21):
                with self.subTest(program=index, count=n):
                    try:
                        program.parse(['1'] * n)
                    except InputError:
                        accepted = False
                    else:
                        accepted = True
                    self.assertEqual(accepted, n in counts)

    def test_command_and_converter_share_parameters_not_command_entry(self):
        entries = []
        def pair_command(e):
            entries.append('command entry')
            with e.call(int_float, counts=((2,), ())):
                parameters_int_float(e)
        def pair_branch(e):
            e.era(pair_command, terminal=True)
            e.end_era()
        def rectangle_branch(e):
            e.era(handle_rectangle, terminal=True)
            e.end_era()
        def tool(e):
            e.map_command('pair', pair_branch)
            e.map_command('rectangle', rectangle_branch)
            e.dispatch()
        program = CommandProgram(tool)
        entries.clear()
        self.assertEqual(program.run(['rectangle', '1', '2', '3', '4']),
                         [((1, 2.0), (3, 4.0))])
        self.assertEqual(entries, [])
        self.assertEqual(program.run(['pair', '5', '6']), [(5, 6.0)])
        self.assertEqual(entries, ['command entry'])
        converter = Program(handle_rectangle)
        self.assertEqual(set(converter.calls), {(), ('start',), ('end',)})
        self.assertIs(converter.calls['start',].function, int_float)
        self.assertEqual(converter.from_mapping({'start': {'i': 1, 'f': 2.0},
                                                'end': {'i': 3, 'f': 4.0}}).resolve(),
                         ((1, 2.0), (3, 4.0)))
        self.assertIn(('start', 'i'), converter.complete([]).values)

    def test_exception_unwinds_visits_without_finalizing_incomplete_call(self):
        class Broken(Exception):
            pass
        def child(e):
            with e.call(int_float, counts=((2,), ())):
                raise Broken('original failure')
        def handler(e):
            with e.call(rectangle, counts=((4,), ())):
                e.positional('start', child)
        executor = Usage()
        with self.assertRaisesRegex(Broken, 'original failure'):
            executor.visit(handler)
        self.assertIsNone(executor.frame)
        self.assertEqual(executor.visit(handle_int_float), ['<i>', '<f>'])

    def test_config_call_exit_checks_unknown_keys_without_masking_body_errors(self):
        program = Program(handle_int_float)
        with self.assertRaisesRegex(InputError, 'unknown keys'):
            program.from_mapping({'i': 1, 'f': 2.0, 'other': 3})
        with self.assertRaisesRegex(InputError, 'expected a mapping'):
            program.from_mapping(3)


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        self.program = Program(handle_command)

    def test_required_and_omitted_optional_arguments(self):
        parsed = self.program.parse(['sample', '3', '2.5'])
        self.assertEqual(set(parsed.root.values), {'name', 'pair'})
        self.assertEqual(parsed.execute(), dict(name='sample', pair=(3, 2.5),
                         extra=None, verbose=False, limit=10, bounds=None))

    def test_optional_recursive_argument(self):
        result = self.program.run(['sample', '3', '2.5', '7', '8.5'])
        self.assertEqual(result['extra'], (7, 8.5))

    def test_options_before_between_and_after_operands(self):
        result = self.program.run(['-v', 'sample', '3', '--limit', '8', '2.5', '-v'])
        self.assertTrue(result['verbose'])
        self.assertEqual(result['pair'], (3, 2.5))
        self.assertEqual(result['limit'], 8)

    def test_recursive_option_operands(self):
        result = self.program.run(['--bounds', '1', '2.5', '3', '4.5',
                                   'sample', '5', '6.5'])
        self.assertEqual(result['bounds'], ((1, 2.5), (3, 4.5)))

    def test_missing_and_partial_groups(self):
        for words in ([], ['sample'], ['sample', '1'],
                      ['sample', '1', '2', '3'], ['--bounds', '1', '2', '3']):
            with self.subTest(words=words), self.assertRaises(InputError):
                self.program.run(words)

    def test_optional_group_is_not_skipped_to_fill_later_optional(self):
        def target(pair=None, last=0):
            return pair, last
        def handler(e):
            with e.call(target, counts=((0, 2, 3), ())):
                e.positional('pair', handle_int_float, required=False)
                e.positional('last', value_int, required=False)
        with self.assertRaisesRegex(InputError, 'pair.f'):
            Program(handler).run(['1'])

    def test_unknown_options_and_surplus_operands(self):
        for words in (['--wat'], ['sample', '1', '2', '3', '4', '5']):
            with self.subTest(words=words), self.assertRaises(InputError):
                self.program.run(words)

    def test_negative_operands_and_end_of_options(self):
        result = self.program.run(['--', '-name', '-3', '-2.5'])
        self.assertEqual((result['name'], result['pair']), ('-name', (-3, -2.5)))
        self.assertEqual(self.program.run(['sample', '-3', '-2.5'])['pair'],
                         (-3, -2.5))

    def test_duplicate_destinations_rejected_before_parsing(self):
        def nested(e):
            with e.call(connection, counts=((0, 1), ())):
                e.map_option('timeout', ('--verbose',), value_float)
                e.positional('host', value_string, required=False)
        def conflicting(e):
            with e.call(command, counts=((0, 1), ())):
                e.map_option('verbose', ('--verbose',), flag_true)
                e.positional('pair', nested)
        with self.assertRaisesRegex(DefinitionError, 'declared twice'):
            Program(conflicting)

    def test_conjuring_and_early_nested_options(self):
        program = Program(handle_fetch)
        empty = program.parse([])
        self.assertNotIn('conn', empty.root.values)
        self.assertIsNone(empty.execute())
        for words, expected in ((['--timeout', '10'], ('localhost', 10.0)),
                                (['--timeout', '10', 'server'], ('server', 10.0)),
                                (['server', '--timeout', '10'], ('server', 10.0))):
            with self.subTest(words=words):
                self.assertEqual(program.run(words), expected)

    def test_conjuring_does_not_invent_required_operands(self):
        def required(host, *, timeout=5.0):
            return host, timeout
        def child(e):
            with e.call(required, counts=((1,), ())):
                e.map_option('timeout', ('--timeout',), value_float)
                e.positional('host', value_string)
        def handler(e):
            with e.call(fetch, counts=((0, 1), ())):
                e.positional('conn', child, required=False)
        with self.assertRaisesRegex(InputError, 'conn.host'):
            Program(handler).run(['--timeout', '10'])

    def test_nested_options_reuse_call_while_its_handler_is_running(self):
        def connect(host, port=22, *, timeout=5.0):
            return host, port, timeout
        def child(e):
            with e.call(connect, counts=((1, 2), ())):
                e.map_option('timeout', ('--timeout',), value_float)
                e.positional('host', value_string)
                e.positional('port', value_int, required=False)
        def handler(e):
            with e.call(fetch, counts=((0, 1, 2), ())):
                e.positional('conn', child, required=False)
        program = Program(handler)
        self.assertEqual(program.run(['server', '--timeout', '9', '2200']),
                         ('server', 2200, 9.0))
        self.assertEqual(program.run(['server', '--timeout', '9']),
                         ('server', 22, 9.0))

    def test_discarded_recursive_options_are_still_called(self):
        calls = []
        def convert(i, f):
            calls.append((i, f))
            return i, f
        def pair(e):
            with e.call(convert, counts=((2,), ())):
                e.positional('i', value_int)
                e.positional('f', value_float)
        def target(*, pair=None):
            return pair
        def handler(e):
            with e.call(target, counts=((0,), ())):
                e.map_option('pair', ('--pair',), pair)
        parsed = Program(handler).parse(['--pair', '1', '2', '--pair', '3', '4'])
        self.assertEqual(calls, [])
        self.assertEqual(parsed.execute(), (3, 4.0))
        self.assertEqual(calls, [(1, 2.0), (3, 4.0)])

    def test_nullary_converter_option_is_not_an_omitted_value(self):
        calls = []
        def make():
            calls.append('make')
            return 42
        def child(e):
            with e.call(make, counts=((0,), ())):
                pass
        def target(*, answer=None):
            return answer
        def handler(e):
            with e.call(target, counts=((0,), ())):
                e.map_option('answer', ('--answer',), child)
        program = Program(handler)
        self.assertIsNone(program.run([]))
        self.assertEqual(calls, [])
        self.assertEqual(program.run(['--answer']), 42)
        self.assertEqual(calls, ['make'])

    def test_suboptions_attach_to_announced_option(self):
        def target(*, conn=None):
            return conn
        def handler(e):
            with e.call(target, counts=((0,), ())):
                e.map_option('conn', ('--connect',), handle_connection)
        program = Program(handler)
        self.assertEqual(program.run(['--connect']), ('localhost', 5.0))
        self.assertEqual(program.run(['--connect', 'server', '--timeout', '9']),
                         ('server', 9.0))
        with self.assertRaisesRegex(InputError, 'before its sub-options'):
            program.run(['--timeout', '9'])

    def test_repeated_options_validate_all_and_keep_last(self):
        self.assertEqual(self.program.run(['-l', '2', '-l', '3',
                                         'sample', '1', '2'])['limit'], 3)
        with self.assertRaisesRegex(InputError, 'limit'):
            self.program.run(['-l', 'bad', '-l', '3', 'sample', '1', '2'])

    def test_parse_and_usage_do_not_execute_user_code(self):
        events = []
        def convert(text):
            events.append(('convert', text))
            return int(text)
        def target(a=5, *, n=0):
            events.append(('call', a, n))
            return a, n
        def leaf(e):
            e.value(convert)
        def handler(e):
            with e.call(target, counts=((0, 1), ())):
                e.map_option('n', ('-n',), leaf)
                e.positional('a', leaf, required=False)
        program = Program(handler)
        self.assertEqual(program.usage(), 'tool [-n <n>] [<a>]')
        parsed = program.parse(['-n', '1', '-n', '2'])
        self.assertEqual(events, [])
        self.assertNotIn('a', parsed.root.values)
        self.assertEqual(parsed.execute(), (5, 2))
        self.assertEqual(events, [('convert', '1'), ('convert', '2'), ('call', 5, 2)])

    def test_usage_retains_recursive_optional_boundaries(self):
        self.assertEqual(self.program.usage(),
            'tool [--verbose|-v] [--limit|-l <limit>] '
            '[--bounds|-b <bounds.start.i> <bounds.start.f> '
            '<bounds.end.i> <bounds.end.f>] '
            '<name> <pair.i> <pair.f> [<extra.i> <extra.f>]')

    def test_shared_program_has_independent_invocations(self):
        first = self.program.parse(['-l', '1', 'a', '2', '3'])
        second = self.program.parse(['-l', '4', 'b', '5', '6'])
        self.assertIsNot(first.root, second.root)
        self.assertIsNot(first.root.values['pair'], second.root.values['pair'])
        self.assertEqual(second.execute()['limit'], 4)
        self.assertEqual(first.execute()['limit'], 1)

    def test_repeat_leaves_and_empty_repeat(self):
        program = Program(handle_total)
        self.assertEqual(program.run(['sum']), ('sum', (), False))
        self.assertEqual(program.run(['sum', '-1', '2', '-v', '3']),
                         ('sum', (-1, 2, 3), True))
        self.assertEqual(program.run(['sum', '-v']), ('sum', (), True))
        self.assertEqual(program.usage('total'),
                         'total [--verbose|-v] <label> [<numbers>]...')

    def test_repeat_recursive_converters(self):
        program = Program(handle_pairs)
        self.assertEqual(program.run([]), ((), False))
        self.assertEqual(program.run(['1', '2.5', '3', '4.5']),
                         (((1, 2.5), (3, 4.5)), False))
        self.assertEqual(program.usage('pairs'),
                         'pairs [--verbose|-v] [<values.i> <values.f>]...')

    def test_global_options_inside_and_between_repeat_elements(self):
        program = Program(handle_pairs)
        for words in (['-v', '1', '2', '3', '4'],
                      ['1', '-v', '2', '3', '4'],
                      ['1', '2', '-v', '3', '4'],
                      ['1', '2', '3', '4', '-v']):
            with self.subTest(words=words):
                self.assertEqual(program.run(words),
                                 (((1, 2.0), (3, 4.0)), True))

    def test_partial_repeat_element_is_an_error(self):
        for words in (['1'], ['1', '2', '3'], ['1', '-v']):
            with self.subTest(words=words), self.assertRaisesRegex(InputError, 'values.f'):
                Program(handle_pairs).run(words)

    def test_repeat_nested_converters_have_distinct_children(self):
        def target(*rectangles):
            return rectangles
        def handler(e):
            with e.call(target, counts=((0,), (4,))):
                e.repeat('rectangles', handle_rectangle)
        parsed = Program(handler).parse(['1', '2', '3', '4', '5', '6', '7', '8'])
        first, second = parsed.root.values['rectangles']
        self.assertIsNot(first.values['start'], second.values['start'])
        self.assertEqual(parsed.execute(),
                         (((1, 2.0), (3, 4.0)), ((5, 6.0), (7, 8.0))))

    def test_repeat_conversion_deferred_and_bad_values_rejected(self):
        parsed = Program(handle_total).parse(['sum', '1', 'bad'])
        with self.assertRaisesRegex(InputError, 'numbers'):
            parsed.execute()

    def test_empty_element_cannot_loop_forever(self):
        def empty():
            return 42
        def child(e):
            with e.call(empty, counts=((0,), ())):
                pass
        def target(*items):
            return items
        def handler(e):
            with e.call(target, counts=((0,), ())):
                e.repeat('items', child)
        with self.assertRaisesRegex(DefinitionError, 'consumed no input'):
            Program(handler).run(['anything'])

    def test_repeated_options_announce_next_instance(self):
        program = Program(handle_words)
        for argv, expected in (([], ()),
                               (['hello'], (('hello', False),)),
                               (['--bold', 'hello'], (('hello', True),)),
                               (['hello', '--bold', 'world'],
                                (('hello', False), ('world', True))),
                               (['--bold', 'hello', 'world'],
                                (('hello', True), ('world', False))),
                               (['--bold', '--bold', 'hello'], (('hello', True),))):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv), expected)
        self.assertEqual(program.usage('words'), 'words [[--bold] <words.s>]...')

    def test_four_repeated_option_positions(self):
        program = Program(handle_words)
        for argv, bold_index in ((['--bold', 'a', 'b', 'c'], 0),
                                 (['a', '--bold', 'b', 'c'], 1),
                                 (['a', 'b', '--bold', 'c'], 2),
                                 (['a', 'b', 'c', '--bold'], 2)):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv),
                                 tuple((word, index == bold_index)
                                       for index, word in enumerate('abc')))

    def test_repeated_option_with_no_elements_is_an_error(self):
        program = Program(handle_words)
        for argv in (['--bold'], ['--bold', '--bold']):
            with self.subTest(argv=argv), self.assertRaisesRegex(InputError, 'requires an element'):
                program.run(argv)

    def test_trailing_options_preserve_nested_element_operands(self):
        def wrapper(inner):
            return inner
        def child(e):
            with e.call(wrapper, counts=((1,), ())):
                e.positional('inner', handle_word)
        def target(*items):
            return items
        def handler(e):
            with e.call(target, counts=((0,), (1,))):
                e.repeat('items', child)
        self.assertEqual(Program(handler).run(['a', 'b', '--bold']),
                         (('a', False), ('b', True)))

    def test_partial_element_is_not_rescued_by_trailing_options(self):
        def child(a, b, *, bold=False):
            return a, b, bold
        def element(e):
            with e.call(child, counts=((2,), ())):
                e.map_option('bold', ('--bold',), flag_true)
                e.positional('a', value_string)
                e.positional('b', value_string)
        def target(*items):
            return items
        def handler(e):
            with e.call(target, counts=((0,), (2,))):
                e.repeat('items', element)
        with self.assertRaisesRegex(InputError, 'items.b'):
            Program(handler).run(['a', 'b', 'c', '--bold'])

    def test_trailing_value_options_still_validate_discarded_occurrences(self):
        def item(s, *, weight=0):
            return s, weight
        def child(e):
            with e.call(item, counts=((1,), ())):
                e.map_option('weight', ('--weight',), value_int)
                e.positional('s', value_string)
        def target(*items):
            return items
        def handler(e):
            with e.call(target, counts=((0,), (1,))):
                e.repeat('items', child)
        program = Program(handler)
        self.assertEqual(program.run(['--weight', '2', 'a', '--weight', '3']),
                         (('a', 3),))
        with self.assertRaisesRegex(InputError, 'items.weight'):
            program.run(['a', '--weight', 'bad', '--weight', '3'])

    def test_required_destination_with_interleaved_options(self):
        program = Program(handle_copy)
        for argv in (['a', 'b', 'destination'],
                     ['a', '--verbose', 'b', 'destination'],
                     ['a', '--output', 'log.txt', 'b', 'destination'],
                     ['a', 'b', 'destination', '--output', 'log.txt'],
                     ['a', 'b', 'destination', '--verbose']):
            with self.subTest(argv=argv):
                result = program.run(argv)
                self.assertEqual((result['src'], result['dest']),
                                 (('a', 'b'), 'destination'))
                self.assertEqual(result['verbose'], '--verbose' in argv)
                self.assertEqual(result['output'],
                                 'log.txt' if '--output' in argv else None)

    def test_reservation_runs_recursive_option_handlers(self):
        result = Program(handle_copy).run(
            ['a', '--bounds', '1', '2.5', '3', '4.5', 'b', 'dest'])
        self.assertEqual(result['src'], ('a', 'b'))
        self.assertEqual(result['dest'], 'dest')
        self.assertEqual(result['bounds'], ((1, 2.5), (3, 4.5)))

    def test_reservation_uses_actual_optional_oparg_consumption(self):
        program = Program(handle_copy)
        result = program.run(['a', 'dest', '--connect'])
        self.assertEqual((result['src'], result['dest'], result['conn']),
                         (('a',), 'dest', ('localhost', 5.0)))
        result = program.run(['a', 'dest', '--connect', 'server', '--timeout', '9'])
        self.assertEqual((result['src'], result['dest'], result['conn']),
                         (('a',), 'dest', ('server', 9.0)))

    def test_unbounded_option_operands_rejected_during_discovery(self):
        def numbers(*values):
            return values
        def option(e):
            with e.call(numbers, counts=((0,), (1,))):
                e.repeat('values', value_int)
        def target(src, dest, *, numbers=None):
            return src, dest, numbers
        def handler(e):
            with e.call(target, counts=((1,), (1,))):
                e.map_option('numbers', ('--numbers',), option)
                e.positional('src', handle_sources)
                e.trailing_operand('dest', value_string)
        with self.assertRaisesRegex(DefinitionError, 'numbers: unbounded opargs'):
            Program(handler)

    def test_reservation_preserves_dashdash_and_raw_option_operands(self):
        program = Program(handle_copy)
        result = program.run(['--output', '--verbose', 'a', '--', '-destination'])
        self.assertEqual((result['src'], result['dest'], result['output']),
                         (('a',), '-destination', '--verbose'))
        self.assertFalse(result['verbose'])

    def test_reservation_with_multiple_and_recursive_trailing_operands(self):
        def target(src, point, label):
            return src, point, label
        def handler(e):
            with e.call(target, counts=((3,), (1,))):
                e.positional('src', handle_sources)
                e.trailing_operand('point', handle_int_float)
                e.trailing_operand('label', value_string)
        program = Program(handler)
        self.assertEqual(program.run(['a', 'b', '3', '4.5', 'dest']),
                         (('a', 'b'), (3, 4.5), 'dest'))
        self.assertEqual(program.usage('copy'),
                         'copy [<src.paths>]... <point.i> <point.f> <label>')

    def test_reservation_shortages_and_empty_sources(self):
        program = Program(handle_copy)
        for argv in ([], ['--verbose'], ['--output', 'log.txt'], ['--output']):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                program.run(argv)
        result = program.run(['destination'])
        self.assertEqual((result['src'], result['dest']), ((), 'destination'))

    def test_reservation_does_not_run_or_duplicate_user_conversions(self):
        events = []
        def convert(text):
            events.append(('convert', text))
            return text
        def option(value):
            events.append(('option', value))
            return value
        def leaf(e):
            e.value(convert)
        def child(e):
            with e.call(option, counts=((1,), ())):
                e.positional('value', leaf)
        def target(src, dest, *, output=None):
            return src, dest, output
        def handler(e):
            with e.call(target, counts=((1,), (1,))):
                e.map_option('output', ('--output',), child)
                e.positional('src', handle_sources)
                e.trailing_operand('dest', leaf)
        parsed = Program(handler).parse(['a', '--output', 'log', 'dest'])
        self.assertEqual(events, [])
        self.assertEqual(parsed.execute(), (('a',), 'dest', 'log'))
        self.assertEqual(events, [('convert', 'log'), ('option', 'log'),
                                  ('convert', 'dest')])

    def test_cursor_consumes_shared_source_without_copying_it(self):
        source = ('a', 'b', 'dest')
        cursor = Cursor(source)
        self.assertIs(cursor.source, source)
        self.assertEqual(cursor.popleft(), 'a')
        self.assertEqual(cursor.position, 1)
        self.assertEqual(len(cursor), 2)
        self.assertEqual([cursor.popleft(), cursor.popleft()], ['b', 'dest'])

    def test_trailing_operand_does_not_complete_a_partial_repeat_element(self):
        def target(src, dest):
            return src, dest
        def handler(e):
            with e.call(target, counts=((1,), (2,))):
                e.positional('src', handle_pairs)
                e.trailing_operand('dest', value_string)
        with self.assertRaisesRegex(InputError, 'src.values.f'):
            Program(handler).run(['1', 'dest'])

    def test_trailing_element_option_does_not_bind_to_reserved_destination(self):
        def target(src, dest):
            return src, dest
        def handler(e):
            with e.call(target, counts=((1,), (1,))):
                e.positional('src', handle_words)
                e.trailing_operand('dest', value_string)
        self.assertEqual(Program(handler).run(['a', 'b', 'dest', '--bold']),
                         ((('a', False), ('b', True)), 'dest'))

    def test_variable_width_trailing_operand_is_explicitly_unsupported(self):
        def target(src, dest):
            return src, dest
        def handler(e):
            with e.call(target, counts=((0,), (1,))):
                e.positional('src', handle_sources)
                e.trailing_operand('dest', handle_connection)
        with self.assertRaisesRegex(DefinitionError, 'fixed positive width'):
            Program(handler)

    def test_repeated_option_can_announce_before_earlier_global_operand(self):
        def target(label, *words):
            return label, words
        def handler(e):
            with e.call(target, counts=((1,), (1,))):
                e.positional('label', value_string)
                e.repeat('words', handle_word)
        self.assertEqual(Program(handler).run(['--bold', 'label', 'hello']),
                         ('label', (('hello', True),)))


class CompletionTests(unittest.TestCase):
    def test_required_optional_and_recursive_positionals(self):
        program = Program(handle_command)
        for words, path, converter in (
                ([], ('name',), str),
                (['sample'], ('pair', 'i'), int),
                (['sample', '1'], ('pair', 'f'), float),
                (['sample', '1', '2'], ('extra', 'i'), int),
                (['sample', '1', '2', '3'], ('extra', 'f'), float)):
            with self.subTest(words=words):
                result = program.complete(words)
                self.assertEqual(result.values, {path: converter})
                self.assertIn('--verbose', result.options)

    def test_completed_positionals_still_allow_options(self):
        result = Program(handle_command).complete(['sample', '1', '2', '3', '4'])
        self.assertEqual(result.values, {})
        self.assertIn('--limit', result.options)

    def test_opargs_do_not_offer_options_even_for_dash_prefix(self):
        program = Program(handle_command)
        for words, path, converter in (
                (['--limit'], ('limit',), int),
                (['--bounds'], ('bounds', 'start', 'i'), int),
                (['--bounds', '1'], ('bounds', 'start', 'f'), float),
                (['--bounds', '1', '2'], ('bounds', 'end', 'i'), int),
                (['--bounds', '1', '2', '3'], ('bounds', 'end', 'f'), float)):
            with self.subTest(words=words):
                result = program.complete(words, '--v')
                self.assertEqual(result.values, {path: converter})
                self.assertEqual(result.options, ())
                self.assertEqual(result.prefix, '--v')

    def test_prefix_filters_spellings_not_values(self):
        result = Program(handle_command).complete([], '--v')
        self.assertEqual(result.options, ('--verbose',))
        self.assertEqual(result.values, {('name',): str})

    def test_end_of_options_and_raw_double_dash_oparg(self):
        program = Program(handle_copy)
        for words in (['--'], ['a', '--']):
            result = program.complete(words, '--v')
            self.assertEqual(result.options, ())
            self.assertEqual(set(result.values), {('src', 'paths'), ('dest',)})
        result = program.complete(['a', '--output', '--'])
        self.assertIn('--verbose', result.options)

    def test_repeat_boundaries_and_interleaved_options(self):
        program = Program(handle_pairs)
        for words, path in (([], ('values', 'i')),
                            (['1'], ('values', 'f')),
                            (['1', '-v'], ('values', 'f')),
                            (['1', '2'], ('values', 'i'))):
            with self.subTest(words=words):
                self.assertEqual(set(program.complete(words).values), {path})
        for words in ([], ['a'], ['a', '--bold']):
            result = Program(handle_words).complete(words)
            self.assertEqual(result.values, {('words', 's'): str})
            self.assertEqual(result.options, ('--bold',))

    def test_conjuring_and_parent_option_availability(self):
        result = Program(handle_fetch).complete(['--timeout', '10'])
        self.assertEqual(result.values, {('conn', 'host'): str})
        program = Program(handle_copy)
        self.assertNotIn('--timeout', program.complete(['a']).options)
        result = program.complete(['a', '--connect'])
        self.assertEqual(result.values, {('conn', 'host'): str})
        self.assertEqual(result.options, ())  # optional oparg is greedy, too
        result = program.complete(['a', '--connect', 'server'])
        self.assertIn('--timeout', result.options)
        self.assertEqual(program.complete(['a', '--connect', 'server', '--timeout']).values,
                         {('conn', 'timeout'): float})

    def test_trailing_destination_and_additional_sources(self):
        program = Program(handle_copy)
        for words in ([], ['a'], ['a', '--output', 'log.txt', 'b']):
            with self.subTest(words=words):
                result = program.complete(words)
                self.assertEqual(result.values,
                                 {('dest',): str, ('src', 'paths'): str})
                self.assertIn('--verbose', result.options)
        self.assertEqual(program.complete(['a', '--bounds', '1']).values,
                         {('bounds', 'start', 'f'): float})

    def test_multiple_trailing_operands_and_partial_sources(self):
        def target(src, pair, label):
            return src, pair, label
        def handler(e):
            with e.call(target, counts=((3,), (1,))):
                e.positional('src', handle_sources)
                e.trailing_operand('pair', handle_int_float)
                e.trailing_operand('label', value_string)
        program = Program(handler)
        self.assertEqual(set(program.complete([]).values),
                         {('src', 'paths'), ('pair', 'i')})
        self.assertEqual(set(program.complete(['1', '2']).values),
                         {('src', 'paths'), ('pair', 'i'), ('pair', 'f'), ('label',)})
        def paired(e):
            with e.call(copy, counts=((1,), (2,))):
                e.positional('src', handle_pairs)
                e.trailing_operand('dest', value_string)
        result = Program(paired).complete(['1'])
        self.assertEqual(result.values, {('src', 'values', 'f'): float})

    def test_bounded_optional_opargs_keep_the_cursor(self):
        def numbers(first, second, third=0):
            return first, second, third
        def option(e):
            with e.call(numbers, counts=((2, 3), ())):
                e.positional('first', value_int)
                e.positional('second', value_int)
                e.positional('third', value_int, required=False)
        def target(src, dest, *, numbers=None):
            return src, dest, numbers
        def handler(e):
            with e.call(target, counts=((1,), (1,))):
                e.map_option('numbers', ('--numbers',), option)
                e.positional('src', handle_sources)
                e.trailing_operand('dest', value_string)
        for suffix, name in (([], 'first'), (['1'], 'second'), (['1', '2'], 'third')):
            words = ['a', 'dest', '--numbers', *suffix]
            result = Program(handler).complete(words)
            self.assertEqual(result.values, {('numbers', name): int})
            self.assertEqual(result.options, ())

    def test_no_conversions_or_user_calls_and_no_shared_request_state(self):
        def forbidden(*args, **kwargs):
            self.fail('completion executed user code')
        def value(e):
            e.value(forbidden)
        def target(src, dest, *, option=None):
            return forbidden()
        def handler(e):
            with e.call(target, counts=((1,), (1,))):
                e.map_option('option', ('--option',), value)
                e.positional('src', handle_sources)
                e.trailing_operand('dest', value)
        program = Program(handler)
        result = program.complete(['--option', 'bad', '--option', 'worse', 'a'])
        self.assertIs(result.values[('dest',)], forbidden)
        self.assertEqual(program.complete(['--']).options, ())
        self.assertEqual(program.complete([]).options, ('--option',))

    def test_malformed_complete_words_are_not_swallowed(self):
        with self.assertRaisesRegex(InputError, 'unknown option'):
            Program(handle_command).complete(['--unknown'])
        with self.assertRaisesRegex(InputError, 'before its sub-options'):
            Program(handle_copy).complete(['--timeout', '10'])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.program = CommandProgram(handle_tool)

    def test_precommand_and_selected_command(self):
        self.assertEqual(self.program.run(['--verbose', 'commit', '--message', 'hello']),
                         [('globals', True), ('commit', 'hello')])
        self.assertEqual(self.program.run(['status']),
                         [('globals', False), ('status', False)])

    def test_same_option_spelling_in_separate_commands(self):
        self.assertEqual(self.program.run(['status', '--verbose']),
                         [('globals', False), ('status', True)])
        self.assertEqual(self.program.run(['--verbose', 'status']),
                         [('globals', True), ('status', False)])
        with self.assertRaisesRegex(InputError, 'unknown option'):
            self.program.run(['commit', '--verbose'])

    def test_nested_precommand_and_subcommand(self):
        self.assertEqual(self.program.run(['remote', '--region', 'west',
                                          'push', 'origin', '--force']),
                         [('globals', False), ('remote', 'west'), ('push', 'origin', True)])

    def test_defaults_only_for_absent_command(self):
        self.assertEqual(self.program.run([]), [('globals', False), ('default',)])
        self.assertEqual(self.program.run(['remote']),
                         [('globals', False), ('remote', 'local'), ('default',)])
        with self.assertRaisesRegex(InputError, 'unknown command'):
            self.program.run(['typo'])
        with self.assertRaisesRegex(InputError, 'unknown command'):
            self.program.run(['remote', 'typo'])

    def test_command_names_do_not_steal_opargs_or_positionals(self):
        self.assertEqual(self.program.run(['commit', '--message', 'status']),
                         [('globals', False), ('commit', 'status')])
        self.assertEqual(self.program.run(['remote', 'push', 'status']),
                         [('globals', False), ('remote', 'local'), ('push', 'status', False)])

    def test_dashdash_resets_at_unshared_command_boundaries(self):
        self.assertEqual(self.program.run(['--', 'remote', 'push', 'origin', '--force']),
                         [('globals', False), ('remote', 'local'), ('push', 'origin', True)])
        result = self.program.complete(['--', 'remote', 'push'])
        self.assertEqual(result.values, {('destination',): str})
        self.assertEqual(result.options, ('--force', '-f'))
        self.assertEqual(self.program.complete(['--']).commands, ('commit', 'status', 'remote'))
        self.assertEqual(self.program.complete(['--']).options, ())

    def test_command_completion_and_option_boundaries(self):
        result = self.program.complete([])
        self.assertEqual(result.commands, ('commit', 'status', 'remote'))
        self.assertEqual(result.options, ('--verbose', '-v'))
        self.assertEqual(self.program.complete([], 'co').commands, ('commit',))
        result = self.program.complete(['remote'])
        self.assertEqual(result.commands, ('push', 'status'))
        self.assertEqual(result.options, ('--region',))
        result = self.program.complete(['commit'])
        self.assertEqual(result.commands, ())
        self.assertEqual(result.options, ('--message', '-m'))
        result = self.program.complete(['commit', '--message'])
        self.assertEqual(result.values, {('message',): str})
        self.assertEqual(result.options, ())
        result = self.program.complete(['remote', '--region'])
        self.assertEqual(result.values, {('region',): str})
        self.assertEqual(result.commands, ())

    def test_usage_visits_every_branch_and_default(self):
        lines = self.program.usage().splitlines()
        self.assertEqual(len(lines), 6)
        self.assertTrue(any(' remote [--region <region>] push ' in line for line in lines))
        self.assertTrue(any(' commit [--message|-m <message>]' in line for line in lines))
        self.assertEqual(sum(line.endswith('(default)') for line in lines), 2)

    def test_staging_order_and_read_only_consumers(self):
        events = []
        def number(value):
            events.append(('convert', value))
            return int(value)
        def number_handler(e):
            e.value(number)
        def pre(number):
            events.append(('pre', number))
        def pre_handler(e):
            with e.call(pre, counts=((1,), ())):
                e.positional('number', number_handler)
        def leaf(number):
            events.append(('leaf', number))
        def leaf_handler(e):
            with e.call(leaf, counts=((1,), ())):
                e.positional('number', number_handler)
        def child(e):
            e.era(leaf_handler, terminal=True)
            e.end_era()
        def root(e):
            e.era(pre_handler)
            e.end_era()
            e.map_command('go', child)
            e.dispatch()
        program = CommandProgram(root)
        program.usage()
        self.assertEqual(program.complete(['1']).commands, ('go',))
        self.assertEqual(program.complete([]).values, {('number',): number})
        program.complete(['1', 'go'])
        self.assertEqual(events, [])
        with self.assertRaises(InputError):
            program.run(['1', 'wrong'])
        self.assertEqual(events, [])
        program.run(['1', 'go', '2'])
        self.assertEqual(events, [('convert', '1'), ('pre', 1), ('convert', '2'), ('leaf', 2)])

    def test_multiple_precommands_leave_command_selection_until_after_operands(self):
        def label(value):
            return value
        def handler(e):
            with e.call(label, counts=((1,), ())):
                e.positional('value', value_string)
        def root(e):
            e.era(handler)
            e.end_era()
            e.era(handler)
            e.end_era()
            e.map_command('status', command_status)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.run(['status', 'second', 'status']),
                         ['status', 'second', ('status', False)])
        self.assertEqual(program.complete(['status']).values, {('value',): str})

    def test_existing_repeat_and_trailing_completion_work_inside_a_command(self):
        def child(e):
            e.era(handle_copy, terminal=True)
            e.end_era()
        def root(e):
            e.map_command('copy', child)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.run(['copy', 'a', 'dest'])[0]['src'], ('a',))
        self.assertEqual(set(program.complete(['copy', 'a']).values),
                         {('src', 'paths'), ('dest',)})

    def test_reject_duplicate_commands_and_recursive_declarations(self):
        def duplicate(e):
            e.map_command('go', command_status)
            e.map_command('go', command_commit)
            e.dispatch()
        with self.assertRaisesRegex(DefinitionError, 'duplicate command'):
            CommandProgram(duplicate)
        def cyclic(e):
            e.map_command('again', cyclic)
            e.dispatch()
        with self.assertRaisesRegex(DefinitionError, 'cycle'):
            CommandProgram(cyclic)

    def test_missing_commands_and_surplus_operands(self):
        def root(e):
            e.map_command('status', command_status)
            e.dispatch()
        with self.assertRaisesRegex(InputError, 'command is required'):
            CommandProgram(root).run([])
        with self.assertRaisesRegex(InputError, 'unexpected operand'):
            self.program.run(['status', 'commit'])


class MapperAuthorityTests(unittest.TestCase):
    def test_each_word_and_attached_oparg_is_consumed_once(self):
        mapper = Mapper(MakeJobsTests.program(), ['-vj4', 'all'])
        consumed = []
        original = Cursor.popleft
        def record(cursor):
            value = original(cursor)
            consumed.append(value)
            return value
        try:
            Cursor.popleft = record
            mapper.map()
        finally:
            Cursor.popleft = original
        self.assertEqual(consumed, ['-vj4', '4', 'all'])
        self.assertEqual(mapper.execute(), (('all',), 4, True))

    def test_config_fallback_is_retained_in_the_original_call(self):
        program = Program(handle_copy)
        root = Configuration(program).read(program.handler, {'dest': 'backup'})
        mapper = Mapper(program, [], root=root)
        mapper.map()
        self.assertIs(mapper.root, root)
        self.assertEqual(mapper.execute()['dest'], 'backup')

    def test_whole_command_mapping_constructs_but_never_executes_calls(self):
        program = CommandProgram(handle_tool)
        mapper = CommandMapper(program, ['remote', '--region', 'west', 'push', 'origin', '-f'])
        invocation, conversion = Invocation.evaluate, Conversion.evaluate
        def forbidden(*args, **kwargs):
            self.fail('mapping executed user code')
        try:
            Invocation.evaluate = Conversion.evaluate = forbidden
            mapper.map()
        finally:
            Invocation.evaluate, Conversion.evaluate = invocation, conversion
        self.assertFalse(mapper.words)
        self.assertEqual(len(mapper.execution.staged), 3)
        self.assertTrue(all(era.allocated for era in mapper.execution.staged))

    def test_execution_cannot_read_or_scan_tokens(self):
        program = CommandProgram(handle_shared_tool)
        mapper = CommandMapper(program, ['commit', '-mhello', '--verbose'])
        mapper.map()
        getitem, scan = Cursor.__getitem__, OptionScanner.scan_options
        def forbidden(*args, **kwargs):
            self.fail('execution inspected the command line')
        try:
            Cursor.__getitem__ = OptionScanner.scan_options = forbidden
            self.assertEqual(mapper.execution.execute(),
                             [('globals', True), ('commit', 'hello')])
        finally:
            Cursor.__getitem__, OptionScanner.scan_options = getitem, scan

    def test_python_argument_layout_is_prepared_once_per_call(self):
        program = Program(handle_copy)
        mapper = Mapper(program, ['--connect', 'host', '--timeout', '7', 'src', 'dest'])
        mapper.map()
        prepared = []
        original = Invocation.arguments
        def record(invocation):
            prepared.append(invocation)
            return original(invocation)
        try:
            Invocation.arguments = record
            mapper.validate()
            self.assertEqual(mapper.execute()['conn'], ('host', 7.0))
        finally:
            Invocation.arguments = original
        self.assertEqual(len(prepared), len(set(prepared)))
        self.assertGreater(len(prepared), 1)

    def test_nested_options_attach_to_the_same_option_invocation(self):
        mapper = Mapper(Program(handle_copy),
                        ['--connect', 'host', '--timeout', '7', 'src', 'dest'])
        mapper.map()
        connection, timeout = mapper.occurrences
        self.assertIs(connection.value.values['timeout'], timeout.value)
        self.assertIs(mapper.root.values['conn'], connection.value)
        self.assertFalse(mapper.pending)
        self.assertEqual(mapper.execute()['conn'], ('host', 7.0))

    def test_era_resets_and_forward_sharing_happen_during_mapping(self):
        for handler, words, expected in (
                (handle_tool, ['--', 'status', '-v'], [('globals', False), ('status', True)]),
                (handle_shared_tool, ['commit', '-v'], [('globals', True), ('commit', '')])):
            with self.subTest(words=words):
                mapper = CommandMapper(CommandProgram(handler), words)
                mapper.map()
                self.assertFalse(mapper.words)
                self.assertTrue(all(era.words is mapper.words
                                    for era in mapper.execution.staged))
                self.assertEqual(mapper.execution.execute(), expected)


class PendingOptionTests(unittest.TestCase):
    def test_zero_operand_literal_request_needs_no_converter_invocation(self):
        def target(value):
            return value
        def handler(e):
            with e.call(target, counts=((0,), ())):
                e.positional('value', flag_true)
        self.assertIs(Program(handler).run([]), True)

    @staticmethod
    def program(converter=str):
        def word(s, *, bold=False, color='black'):
            return s, bold, color
        def color(e):
            e.value(converter)
        def element(e):
            with e.call(word, counts=((1,), ())):
                e.map_option('bold', ('--bold',), flag_true)
                e.map_option('color', ('--color',), color)
                e.positional('s', value_string)
        def handler(e):
            with e.call(words, counts=((0,), (1,))):
                e.repeat('words', element)
        return Program(handler)

    def test_multiple_options_await_each_repeated_instance(self):
        mapper = Mapper(self.program(),
                        ['--bold', '--color', 'red', 'a', '--color', 'blue', '--bold', 'b'])
        mapper.map()
        self.assertFalse(mapper.pending)
        self.assertEqual(len(mapper.occurrences), 4)
        self.assertEqual(mapper.execute(), (('a', True, 'red'), ('b', True, 'blue')))

    def test_discarded_pending_occurrences_still_convert_in_order(self):
        converted = []
        def convert(text):
            converted.append(text)
            return int(text)
        mapper = Mapper(self.program(convert), ['--color', '1', '--color', '2', 'a'])
        mapper.map()
        self.assertEqual(converted, [])
        self.assertEqual(mapper.execute(), (('a', False, 2),))
        self.assertEqual(converted, ['1', '2'])
        with self.assertRaises(InputError):
            self.program(convert).run(['--color', 'bad', '--color', '2', 'a'])

    def test_trailing_options_never_construct_a_phantom_instance(self):
        program = self.program()
        call = program.calls[('words',)]
        created = []
        original = Invocation.__init__
        def record(invocation, description):
            original(invocation, description)
            if description is call:
                created.append(invocation)
        try:
            Invocation.__init__ = record
            mapper = Mapper(program, ['a', 'b', '--color', 'blue', '--bold'])
            mapper.map()
        finally:
            Invocation.__init__ = original
        self.assertEqual(created, mapper.root.values['words'])
        self.assertEqual(len(created), 2)
        self.assertEqual(mapper.execute(), (('a', False, 'black'), ('b', True, 'blue')))

    def test_pending_options_without_any_instance_fail(self):
        with self.assertRaisesRegex(InputError, 'option requires an element'):
            self.program().run(['--bold', '--color', 'red'])

    def test_option_inside_a_multiword_instance_attaches_to_that_instance(self):
        def pair(a, b, *, bold=False):
            return a, b, bold
        def element(e):
            with e.call(pair, counts=((2,), ())):
                e.map_option('bold', ('--bold',), flag_true)
                e.positional('a', value_string)
                e.positional('b', value_string)
        def handler(e):
            with e.call(words, counts=((0,), (2,))):
                e.repeat('words', element)
        self.assertEqual(Program(handler).run(['a', '--bold', 'b', 'c', 'd']),
                         (('a', 'b', True), ('c', 'd', False)))

    def test_suboptions_wait_with_their_option_for_a_repeated_parent(self):
        def word(s, *, conn=None):
            return s, conn
        def element(e):
            with e.call(word, counts=((1,), ())):
                e.map_option('conn', ('--connect',), handle_connection)
                e.positional('s', value_string)
        def handler(e):
            with e.call(words, counts=((0,), (1,))):
                e.repeat('words', element)
        mapper = Mapper(Program(handler),
                        ['--connect', 'host', '--timeout', '7', 'a', 'b'])
        mapper.map()
        connection, timeout = mapper.occurrences
        self.assertIs(connection.value.values['timeout'], timeout.value)
        self.assertIs(mapper.root.values['words'][0].values['conn'], connection.value)
        self.assertEqual(mapper.execute(), (('a', ('host', 7.0)), ('b', None)))

    def test_option_handler_is_visited_once_per_occurrence(self):
        visits = []
        def option(e):
            visits.append(True)
            e.value(str)
        def handler(e):
            with e.call(copy_with_mode, counts=((1,), (1,))):
                e.map_option('note', ('--note',), option)
                e.positional('src', handle_sources)
                e.trailing_operand('destination', value_string)
                e.trailing_operand('mode', value_string, required=False)
        program = Program(handler)
        visits.clear()  # Discovery visits the declaration, not an occurrence.
        self.assertEqual(program.run(['A', '--note', 'one', '--note', 'two', 'B'])['note'], 'two')
        self.assertEqual(visits, [True, True])

    def test_completion_scans_words_and_option_occurrences_once(self):
        program = Program(handle_copy_with_mode)
        consumed = []
        original = Cursor.popleft
        def record(cursor):
            value = original(cursor)
            consumed.append(value)
            return value
        try:
            Cursor.popleft = record
            result = program.complete(['A', '--note', 'memo'])
        finally:
            Cursor.popleft = original
        self.assertEqual(consumed, ['A', '--note', 'memo', COMPLETION_WORD])
        self.assertEqual(set(result.values), {('src', 'paths'), ('destination',), ('mode',)})
        self.assertEqual(result.options, ('--note',))


class RepeatedOwnershipTests(unittest.TestCase):
    def test_conjuring_populates_required_children_only_on_the_selected_instance(self):
        def defaults():
            return 3
        def extra(d, *, bold=False):
            return d, bold
        def word(s, extra=None):
            return s, extra
        def hd(e):
            with e.call(defaults, counts=((0,), ())):
                pass
        def he(e):
            with e.call(extra, counts=((0,), ())):
                e.map_option('bold', ('--bold',), flag_true)
                e.positional('d', hd)
        def hw(e):
            with e.call(word, counts=((1,), ())):
                e.positional('s', value_string)
                e.positional('extra', he, required=False)
        def handler(e):
            with e.call(words, counts=((0,), (1,))):
                e.repeat('words', hw)
        program = Program(handler)
        self.assertEqual(program.run(['--bold', 'a', 'b']),
                         (('a', (3, True)), ('b', None)))
        self.assertEqual(program.run(['a', '--bold', 'b']),
                         (('a', None), ('b', (3, True))))
        self.assertEqual(program.run(['a', 'b', '--bold']),
                         (('a', None), ('b', (3, True))))

    @staticmethod
    def program(*, trailing=False, pair=False):
        element_counts = ((2 if pair else 1,), ())
        repeated_counts = ((0,), (2 if pair else 1,))
        trailing_counts = shift_counts(repeated_counts, 1)
        def connection(host, *, timeout=0):
            return host, timeout
        def conn(e):
            with e.call(connection, counts=((1,), ())):
                e.map_option('timeout', ('--timeout',), value_int)
                e.positional('host', value_string)
        def word(s, t='', *, conn=None):
            return (s, t, conn) if pair else (s, conn)
        def element(e):
            with e.call(word, counts=element_counts):
                e.map_option('conn', ('--conn',), conn)
                e.positional('s', value_string)
                if pair:
                    e.positional('t', value_string)
        def repeated(e):
            with e.call(words, counts=repeated_counts):
                e.repeat('words', element)
        if not trailing:
            return Program(repeated)
        def target(items, destination):
            return items, destination
        def handler(e):
            with e.call(target, counts=trailing_counts):
                e.positional('items', repeated)
                e.trailing_operand('destination', value_string)
        return Program(handler)

    def test_larrys_three_cases(self):
        program = self.program()
        self.assertEqual(program.run(['--conn', 'host', '--timeout', '7', 'a', 'b']),
                         (('a', ('host', 7)), ('b', None)))
        with self.assertRaisesRegex(InputError, 'before its sub-options'):
            program.run(['--conn', 'host', 'a', '--timeout', '7', 'b'])
        self.assertEqual(program.run(['--conn', 'host', 'a', '--timeout', '7']),
                         (('a', ('host', 7)),))

    def test_both_options_between_elements_or_after_final_element(self):
        program = self.program()
        self.assertEqual(program.run(['a', '--conn', 'host', '--timeout', '7', 'b']),
                         (('a', None), ('b', ('host', 7))))
        self.assertEqual(program.run(['a', '--conn', 'host', '--timeout', '7']),
                         (('a', ('host', 7)),))

    def test_parent_must_precede_suboption_on_the_same_instance(self):
        with self.assertRaisesRegex(InputError, 'before its sub-options'):
            self.program().run(['--conn', 'one', 'a', '--timeout', '7', '--conn', 'two', 'b'])

    def test_last_instance_cannot_borrow_a_previous_instances_connection(self):
        with self.assertRaisesRegex(InputError, 'before its sub-options'):
            self.program().run(['--conn', 'host', 'a', 'b', '--timeout', '7'])

    def test_suboption_inside_a_multiword_instance_keeps_that_instance(self):
        self.assertEqual(self.program(pair=True).run(
            ['--conn', 'host', 'a', '--timeout', '7', 'b', 'c', 'd']),
            (('a', 'b', ('host', 7)), ('c', 'd', None)))

    def test_suboption_after_reserved_suffix_targets_last_repeated_instance(self):
        self.assertEqual(self.program(trailing=True).run(
            ['--conn', 'host', 'a', 'dest', '--timeout', '7']),
            ((('a', ('host', 7)),), 'dest'))
        with self.assertRaisesRegex(InputError, 'before its sub-options'):
            self.program(trailing=True).run(
                ['--conn', 'host', 'a', 'b', 'dest', '--timeout', '7'])

    def test_replaced_parents_keep_their_own_suboptions(self):
        mapper = Mapper(self.program(), ['--conn', 'one', '--timeout', '3',
                                         '--conn', 'two', '--timeout', '7', 'a'])
        mapper.map()
        first, timeout1, second, timeout2 = mapper.occurrences
        self.assertIs(first.value.values['timeout'], timeout1.value)
        self.assertIs(second.value.values['timeout'], timeout2.value)
        self.assertEqual(mapper.execute(), (('a', ('two', 7)),))
        with self.assertRaises(InputError):
            self.program().run(['--conn', 'one', '--timeout', 'bad', '--conn', 'two', 'a'])

    def test_completion_checks_existing_suboptions_against_positional_owners(self):
        with self.assertRaisesRegex(InputError, 'before its sub-options'):
            self.program().complete(['--conn', 'host', 'a', '--timeout', '7', 'b'])
        result = self.program().complete(['--conn', 'host', 'a', '--timeout', '7'])
        self.assertEqual(result.values, {})  # Adding a word would move timeout to it.
        self.assertIn('--timeout', result.options)  # Another trailing timeout is legal.

    def test_completion_offers_only_suboptions_with_a_possible_owner(self):
        program = self.program()
        self.assertIn('--timeout', program.complete(['--conn', 'host']).options)
        self.assertIn('--timeout', program.complete(['--conn', 'host', 'a']).options)
        self.assertNotIn('--timeout', program.complete(['--conn', 'host', 'a', 'b']).options)

    def test_attachment_previews_do_not_mutate_option_invocations(self):
        mapper = Completion(self.program(), ['--conn', 'host', '--timeout', '7', COMPLETION_WORD])
        with self.assertRaises(CompletionBoundary):
            mapper.map()
        connection = mapper.occurrences[0].value
        self.assertNotIn('timeout', connection.values)
        self.assertEqual(len(mapper.pending), 2)

    def test_immediate_help_can_precede_a_deferred_ownership_error(self):
        events = []
        def settings(*, help=False):
            events.append(help)
            return 1 if help else None
        def global_handler(e):
            with e.call(settings, counts=((0,), ())):
                e.map_option('help', ('--help',), flag_true)
        word_handler = self.program().handler
        def command(e):
            e.era(word_handler, terminal=True)
            e.end_era()
        def root(e):
            e.era(global_handler, share=True, immediate=True)
            e.end_era()
            e.map_command('words', command)
            e.dispatch()
        program = CommandProgram(root)
        argv = ['words', '--conn', 'host', 'a', '--timeout', '7', 'b']
        self.assertEqual(program.run([*argv, '--help']), [1])
        self.assertEqual(events, [True])
        with self.assertRaisesRegex(InputError, 'before its sub-options'):
            program.run(argv)
        self.assertEqual(events, [True, False])

    def test_positional_ownership_against_an_independent_model(self):
        import random
        program = self.program()
        rng = random.Random(617)
        atoms = [('a',), ('b',), ('--conn', 'one'), ('--conn', 'two'),
                 ('--timeout', '3'), ('--timeout', '7'), ('--timeout', 'bad')]

        def expected(items):
            words = [atom[0] for atom in items if len(atom) == 1]
            connections = [None for _ in words]
            before = 0
            for atom in items:
                if len(atom) == 1:
                    before += 1
                    continue
                if not words:
                    return None
                index = min(before, len(words) - 1)
                if atom[0] == '--conn':
                    connections[index] = (atom[1], 0)
                else:
                    if connections[index] is None:
                        return None
                    try:
                        timeout = int(atom[1])
                    except ValueError:
                        return None
                    connections[index] = (connections[index][0], timeout)
            return tuple(zip(words, connections))

        for _ in range(6000):
            items = rng.choices(atoms, k=rng.randrange(9))
            argv = [word for atom in items for word in atom]
            try:
                actual = program.run(argv)
            except InputError:
                actual = None
            self.assertEqual(actual, expected(items), argv)


class AllocationTests(unittest.TestCase):
    def program(self, element):
        sources_counts = repeat_counts(handler_counts(element))
        copy_counts = suffix_counts(sources_counts)
        def items(*items):
            return items
        def sources_handler(e):
            with e.call(items, counts=sources_counts):
                e.repeat('items', element)
        def copy(src, destination, mode='normal', *, note=None):
            return src, destination, mode, note
        def handler(e):
            with e.call(copy, counts=copy_counts):
                e.map_option('note', ('--note',), value_string)
                e.positional('src', sources_handler)
                e.trailing_operand('destination', value_string)
                e.trailing_operand('mode', value_string, required=False)
        return Program(handler)

    def test_pair_allocation_does_not_backtrack_to_omit_mode(self):
        program = self.program(handle_int_float)
        self.assertEqual(program.run(['1', '2.5', 'C', 'D']),
                         (((1, 2.5),), 'C', 'D', None))
        with self.assertRaisesRegex(InputError, 'src.items.f'):
            program.run(['1', 'C', 'D'])
        self.assertEqual(program.run(['C']), ((), 'C', 'normal', None))
        self.assertEqual(program.run(['C', 'D']), ((), 'C', 'D', None))

    def test_assignments_refer_to_real_token_positions(self):
        program = self.program(handle_int_float)
        words = ['1', '--note', 'N', '2.5', 'C', 'D']
        parser = Mapper(program, words)
        parser.map()
        self.assertEqual([word.position for word in parser.operands], [0, 3, 4, 5])
        child = parser.root.values['src']
        instances = parser.repetitions[child, ('src', 'items')]
        self.assertEqual([instance.end for instance in instances], [3])
        self.assertEqual(parser.execute(), (((1, 2.5),), 'C', 'D', 'N'))

    def test_allocation_cannot_read_the_token_cursor(self):
        def forbidden(*args, **kwargs):
            self.fail('allocation scanned tokens')
        class CheckedMapper(Mapper):
            def allocate(mapper):
                original = Cursor.__getitem__
                try:
                    Cursor.__getitem__ = forbidden
                    super().allocate()
                finally:
                    Cursor.__getitem__ = original
        mapper = CheckedMapper(Program(handle_copy_with_mode), ['A', 'B'])
        mapper.map()
        self.assertEqual(mapper.execute()['destination'], 'A')

    def test_mapping_cannot_execute_invocations_or_conversions(self):
        parser = Mapper(self.program(handle_int_float), ['1', '--note', 'N', '2', 'C', 'D'])
        invocation, conversion = Invocation.evaluate, Conversion.evaluate
        def forbidden(*args, **kwargs):
            self.fail('mapping executed user code')
        try:
            Invocation.evaluate = Conversion.evaluate = forbidden
            parser.map()
        finally:
            Invocation.evaluate, Conversion.evaluate = invocation, conversion
        self.assertTrue(parser.allocated)
        self.assertEqual(parser.execute(), (((1, 2.0),), 'C', 'D', 'N'))

    def test_repeated_trios_accept_only_complete_instances_before_suffix(self):
        def trio(a, b, c):
            return a, b, c
        def handler(e):
            with e.call(trio, counts=((3,), ())):
                e.positional('a', value_string)
                e.positional('b', value_string)
                e.positional('c', value_string)
        program = self.program(handler)
        for count in (0, 3, 6, 18):
            result = program.run([*map(str, range(count)), 'dest', 'mode'])
            self.assertEqual(len(result[0]), count // 3)
        for count in (1, 2, 19, 20):
            with self.subTest(count=count), self.assertRaises(InputError):
                program.run([*map(str, range(count)), 'dest', 'mode'])

    def test_optional_pair_inside_repeat_retains_greedy_gaps(self):
        def item(name, extra=None):
            return name, extra
        def handler(e):
            with e.call(item, counts=((1, 3), ())):
                e.positional('name', value_string)
                e.positional('extra', handle_int_float, required=False)
        program = self.program(handler)
        self.assertEqual(program.run(['a', 'dest', 'mode'])[0], (('a', None),))
        self.assertEqual(program.run(['a', '1', '2', 'b', 'dest', 'mode'])[0],
                         (('a', (1, 2.0)), ('b', None)))
        for body in (['a', '1'], ['a', '1', '2', 'b', '3']):
            with self.assertRaises(InputError):
                program.run([*body, 'dest', 'mode'])

    def test_completion_can_stop_inside_incomplete_planned_pair(self):
        program = self.program(handle_int_float)
        result = program.complete(['1'])
        self.assertIn(('src', 'items', 'f'), result.values)
        self.assertIn(('mode',), result.values)

    def test_shared_option_between_planned_pair_operands(self):
        leaf_handler = self.program(handle_int_float).handler
        def child(e):
            e.era(leaf_handler, terminal=True)
            e.end_era()
        def root(e):
            e.era(handle_global_settings, share=True)
            e.end_era()
            e.map_command('copy', child)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.run(['copy', '1', '--verbose', '2',
                                      '--note', 'N', 'dest', 'mode']),
                         [('globals', True), (((1, 2.0),), 'dest', 'mode', 'N')])
        result = program.complete(['copy', '1', '--verbose'])
        self.assertIn(('src', 'items', 'f'), result.values)
        self.assertIn('--verbose', result.options)

    def test_repeated_element_option_after_suffix_still_targets_last_element(self):
        program = self.program(handle_word)
        self.assertEqual(program.run(['a', 'dest', 'mode', '--bold']),
                         ((('a', True),), 'dest', 'mode', None))
        with self.assertRaisesRegex(InputError, 'requires an element'):
            program.run(['dest', 'mode', '--bold'])


class NestedRepetitionTests(unittest.TestCase):
    @staticmethod
    def program(*, trailing=False, element=handle_word):
        row_counts = shift_counts(repeat_counts(handler_counts(element)), 1)
        rows_counts = repeat_counts(row_counts)
        copy_counts = suffix_counts(rows_counts)
        def row(name, *words, color=None):
            return name, words, color
        def handle_row(e):
            with e.call(row, counts=row_counts):
                e.map_option('color', ('--color',), value_string)
                e.positional('name', value_string)
                e.repeat('words', element)
        def rows(*rows):
            return rows
        def handle_rows(e):
            with e.call(rows, counts=rows_counts):
                e.repeat('rows', handle_row)
        if not trailing:
            return Program(handle_rows)
        def copy(rows, destination, mode='normal'):
            return rows, destination, mode
        def handler(e):
            with e.call(copy, counts=copy_counts):
                e.positional('rows', handle_rows)
                e.trailing_operand('destination', value_string)
                e.trailing_operand('mode', value_string, required=False)
        return Program(handler)

    def test_greedy_nested_repetition(self):
        program = self.program(element=value_int)
        self.assertEqual(program.run([]), ())
        self.assertEqual(program.run(['first']), (('first', (), None),))
        self.assertEqual(program.run(['first', '1', '2', '3']),
                         (('first', (1, 2, 3), None),))
        with self.assertRaises(InputError):
            program.run(['first', '1', 'second', '2'])

    def test_nested_repetition_with_reserved_suffix(self):
        program = self.program(trailing=True, element=value_int)
        self.assertEqual(program.run(['dest']), ((), 'dest', 'normal'))
        self.assertEqual(program.run(['dest', 'mode']), ((), 'dest', 'mode'))
        self.assertEqual(program.run(['first', 'dest', 'mode']),
                         ((('first', (), None),), 'dest', 'mode'))
        self.assertEqual(program.run(['first', '1', '2', 'dest', 'mode']),
                         ((('first', (1, 2), None),), 'dest', 'mode'))

    def test_inner_element_options_keep_the_four_positions(self):
        program = self.program()
        for words, flags in ((['--bold', 'a', 'b', 'c'], (True, False, False)),
                             (['a', '--bold', 'b', 'c'], (False, True, False)),
                             (['a', 'b', '--bold', 'c'], (False, False, True)),
                             (['a', 'b', 'c', '--bold'], (False, False, True))):
            with self.subTest(words=words):
                self.assertEqual(program.run(['row', *words]),
                    (('row', tuple(zip(('a', 'b', 'c'), flags)), None),))

    def test_options_can_announce_both_levels_before_operands(self):
        self.assertEqual(self.program().run(['--bold', '--color', 'red', 'row', 'a']),
                         (('row', (('a', True),), 'red'),))

    def test_outer_element_option_can_follow_inner_operands(self):
        self.assertEqual(self.program().run(['row', 'a', '--color', 'red']),
                         (('row', (('a', False),), 'red'),))

    def test_options_after_reserved_suffix_reach_both_last_elements(self):
        self.assertEqual(self.program(trailing=True).run(
            ['row', 'a', 'dest', 'mode', '--bold', '--color', 'red']),
            ((('row', (('a', True),), 'red'),), 'dest', 'mode'))

    def test_option_requires_an_element_at_its_own_level(self):
        for words in (['--color', 'red'], ['--bold'], ['row', '--bold']):
            with self.subTest(words=words), self.assertRaisesRegex(InputError, 'requires an element'):
                self.program().run(words)
        with self.assertRaisesRegex(InputError, 'requires an element'):
            self.program(trailing=True).run(['row', 'dest', 'mode', '--bold'])

    def test_nested_partial_pair_is_rejected(self):
        program = self.program(trailing=True, element=handle_int_float)
        self.assertEqual(program.run(['row', '1', '2.5', 'dest', 'mode']),
                         ((('row', ((1, 2.5),), None),), 'dest', 'mode'))
        with self.assertRaises(InputError):
            program.run(['row', '1', 'dest', 'mode'])

    def test_usage_and_completion(self):
        program = self.program(trailing=True)
        self.assertIn('<rows.rows.words.s>', program.usage())
        result = program.complete(['row'])
        self.assertIn(('rows', 'rows', 'words', 's'), result.values)
        self.assertIn(('destination',), result.values)
        self.assertIn('--bold', result.options)
        self.assertIn('--color', result.options)
        self.assertEqual(program.complete(['row', '--color']).values,
                         {('rows', 'rows', 'color'): str})

    def test_sibling_repetitions_remain_illegal(self):
        def command(left, right):
            return left, right
        def handler(e):
            with e.call(command, counts=((0,), (1,))):
                e.positional('left', handle_sources)
                e.positional('right', handle_sources)
        with self.assertRaisesRegex(DefinitionError, 'sibling repetitions'):
            Program(handler)

    def test_recursive_option_opargs_on_inner_repeated_elements(self):
        def word(s, *, bounds=None):
            return s, bounds
        def handler(e):
            with e.call(word, counts=((1,), ())):
                e.map_option('bounds', ('--bounds',), handle_int_float)
                e.positional('s', value_string)
        program = self.program(trailing=True, element=handler)
        self.assertEqual(program.run(
            ['row', '--bounds', '1', '2.5', 'a', '--bounds', '3', '4.5', 'b',
             'dest', 'mode', '--bounds', '5', '6.5']),
            ((('row', (('a', (1, 2.5)), ('b', (5, 6.5))), None),), 'dest', 'mode'))
        result = program.complete(['row', '--bounds', '1'])
        self.assertEqual(result.values, {('rows', 'rows', 'words', 'bounds', 'f'): float})

    def test_discarded_inner_options_are_still_converted(self):
        converted = []
        def number(text):
            converted.append(text)
            return int(text)
        def value(e):
            e.value(number)
        def word(s, *, number=0):
            return s, number
        def handler(e):
            with e.call(word, counts=((1,), ())):
                e.map_option('number', ('--number',), value)
                e.positional('s', value_string)
        program = self.program(trailing=True, element=handler)
        self.assertEqual(program.run(
            ['row', '--number', '1', 'a', 'dest', 'mode', '--number', '2']),
            ((('row', (('a', 2),), None),), 'dest', 'mode'))
        self.assertEqual(converted, ['1', '2'])
        with self.assertRaises(InputError):
            program.run(['row', '--number', 'bad', 'a', 'dest', 'mode', '--number', '2'])

    def test_three_nested_repetitions_and_late_option(self):
        inner = self.program().handler
        def batches(*batches):
            return batches
        def handler(e):
            with e.call(batches, counts=((0,), (1,))):
                e.repeat('batches', inner)
        program = NestedTrailingTests.wrap(handler, outer_suffix=True)
        self.assertEqual(program.run(['row', 'a', 'R', '--bold']),
                         (((('row', (('a', True),), None),),), 'R'))

    def test_sibling_repetitions_inside_an_outer_repeat_are_illegal(self):
        def row(left, right):
            return left, right
        def handle_row(e):
            with e.call(row, counts=((0,), (1,))):
                e.positional('left', handle_sources)
                e.positional('right', handle_sources)
        with self.assertRaisesRegex(DefinitionError, 'sibling repetitions'):
            self.program(element=handle_row)

    def test_repeat_in_option_of_repeated_converter_is_rejected(self):
        def word(s, *, values=None):
            return s, values
        def handler(e):
            with e.call(word, counts=((1,), ())):
                e.map_option('values', ('--values',), handle_sources)
                e.positional('s', value_string)
        with self.assertRaisesRegex(DefinitionError, 'unbounded opargs'):
            self.program(element=handler)

    def test_zero_width_repeated_element_still_fails_instead_of_looping(self):
        def empty():
            return None
        def handler(e):
            with e.call(empty, counts=((0,), ())):
                pass
        for trailing in (False, True):
            words = ['row', 'unused', 'dest', 'mode'] if trailing else ['row', 'unused']
            with self.subTest(trailing=trailing), self.assertRaisesRegex(DefinitionError, 'consumed no input'):
                self.program(trailing=trailing, element=handler).run(words)


class NestedTrailingTests(unittest.TestCase):
    @staticmethod
    def wrap(handler, *, optional=False, outer_suffix=False):
        initial, deltas = handler_counts(handler)
        nested_counts = (tuple(sorted(set(initial) | ({0} if optional else set()))), deltas)
        if outer_suffix:
            nested_counts = shift_counts(nested_counts, 1)
        def copy(job=None, receipt=None):
            return (job, receipt) if outer_suffix else job
        def nested(e):
            with e.call(copy, counts=nested_counts):
                e.positional('job', handler, required=not optional)
                if outer_suffix:
                    e.trailing_operand('receipt', value_string)
        return Program(nested)

    def test_nested_copy_table_through_a_command(self):
        leaf = self.wrap(handle_copy_with_mode)
        def command(e):
            e.era(leaf.handler, terminal=True)
            e.end_era()
        def tool(e):
            e.map_command('copy', command)
            e.dispatch()
        program = CommandProgram(tool)
        cases = [(['A'], (), 'A', 'normal'),
                 (['A', 'B'], (), 'A', 'B'),
                 (['A', 'B', 'C'], ('A',), 'B', 'C'),
                 (['A', 'B', 'C', 'D'], ('A', 'B'), 'C', 'D')]
        for words, src, destination, mode in cases:
            with self.subTest(words=words):
                self.assertEqual(program.run(['copy', *words]),
                    [dict(src=src, destination=destination, mode=mode, note=None)])
        with self.assertRaises(InputError):
            program.run(['copy'])

    def test_multiple_nesting_levels_preserve_defaults_and_call_structure(self):
        program = self.wrap(self.wrap(handle_copy_with_mode).handler)
        parsed = program.parse(['A'])
        transfer = parsed.root.values['job'].values['job']
        self.assertIsInstance(transfer, Invocation)
        self.assertNotIn('mode', transfer.values)
        self.assertEqual(parsed.execute(),
                         dict(src=(), destination='A', mode='normal', note=None))

    def test_nested_and_outer_suffixes(self):
        program = self.wrap(handle_copy_with_mode, outer_suffix=True)
        for words, src, destination, mode, receipt in (
                (['A', 'R'], (), 'A', 'normal', 'R'),
                (['A', 'B', 'R'], (), 'A', 'B', 'R'),
                (['A', 'B', 'C', 'R'], ('A',), 'B', 'C', 'R')):
            with self.subTest(words=words):
                self.assertEqual(program.run(words),
                    (dict(src=src, destination=destination, mode=mode, note=None), receipt))
        with self.assertRaises(InputError):
            program.run(['R'])

    def test_optional_nested_call_stays_absent(self):
        program = self.wrap(handle_copy_with_mode, optional=True)
        parsed = program.parse([])
        self.assertNotIn('job', parsed.root.values)
        self.assertIsNone(parsed.execute())
        self.assertEqual(program.run(['A'])['destination'], 'A')

    def test_required_prefix_before_nested_transfer(self):
        def copy(label, job):
            return label, job
        def handler(e):
            with e.call(copy, counts=((2,), (1,))):
                e.positional('label', value_string)
                e.positional('job', handle_copy_with_mode)
        program = Program(handler)
        self.assertEqual(program.run(['L', 'A']),
                         ('L', dict(src=(), destination='A', mode='normal', note=None)))
        self.assertEqual(program.run(['L', 'A', 'B', 'C']),
                         ('L', dict(src=('A',), destination='B', mode='C', note=None)))
        with self.assertRaises(InputError):
            program.run(['L'])

    def test_nested_options_and_end_of_options(self):
        program = self.wrap(handle_copy_with_mode)
        for words in (['--note', 'N', 'A', 'B', 'C'],
                      ['A', '--note', 'N', 'B', 'C'],
                      ['A', 'B', 'C', '--note', 'N']):
            with self.subTest(words=words):
                self.assertEqual(program.run(words),
                    dict(src=('A',), destination='B', mode='C', note='N'))
        self.assertEqual(program.run(['A', '--', '-mode'])['mode'], '-mode')
        # An option can create the optional call, but cannot supply its destination.
        with self.assertRaises(InputError):
            self.wrap(handle_copy_with_mode, optional=True).run(['--note', 'N'])

    def test_fixed_width_converter_as_nested_suffix(self):
        def transfer(src, point):
            return src, point
        def handler(e):
            with e.call(transfer, counts=((2,), (1,))):
                e.positional('src', handle_sources)
                e.trailing_operand('point', handle_int_float)
        program = self.wrap(handler)
        self.assertEqual(program.run(['A', 'B', '3', '4.5']),
                         (('A', 'B'), (3, 4.5)))
        self.assertEqual(program.run(['3', '4.5']), ((), (3, 4.5)))
        with self.assertRaises(InputError):
            program.run(['3'])

    def test_partial_repeated_pair_is_not_repaired_by_omitting_nested_mode(self):
        program = self.wrap(AllocationTests().program(handle_int_float).handler)
        self.assertEqual(program.run(['1', '2.5', 'C', 'D']),
                         (((1, 2.5),), 'C', 'D', None))
        with self.assertRaisesRegex(InputError, 'job.src.items.f'):
            program.run(['1', 'C', 'D'])

    def test_nested_allocation_retains_original_indices(self):
        parser = Mapper(self.wrap(handle_copy_with_mode), ['A', '--note', 'N', 'B', 'C'])
        parser.map()
        self.assertEqual([word.position for word in parser.operands], [0, 3, 4])
        self.assertEqual(parser.execute(), dict(src=('A',), destination='B', mode='C', note='N'))

    def test_nested_usage_and_completion(self):
        program = self.wrap(handle_copy_with_mode)
        self.assertIn('<job.destination> [<job.mode>]', program.usage())
        self.assertEqual(set(program.complete([]).values),
                         {('job', 'destination'), ('job', 'src', 'paths')})
        self.assertEqual(set(program.complete(['A']).values),
                         {('job', 'mode'), ('job', 'destination'), ('job', 'src', 'paths')})
        self.assertEqual(program.complete(['A', '--note']).values,
                         {('job', 'note'): str})
        self.assertIn('--note', program.complete(['A']).options)
        self.assertEqual(program.complete(['A', '--']).options, ())

    def test_completion_with_inner_and_outer_suffixes(self):
        program = self.wrap(handle_copy_with_mode, outer_suffix=True)
        self.assertEqual(set(program.complete(['A']).values),
                         {('receipt',), ('job', 'destination'), ('job', 'mode'),
                          ('job', 'src', 'paths')})

    def test_option_local_repetition_before_trailing_operands_is_rejected(self):
        def command(*, job=None):
            return job
        def handler(e):
            with e.call(command, counts=((0,), ())):
                e.map_option('job', ('--job',), handle_copy_with_mode)
        with self.assertRaisesRegex(DefinitionError, 'unbounded opargs'):
            Program(handler)


class TrailingOverlayTests(unittest.TestCase):
    def test_configured_destination_is_a_fallback_not_a_removed_slot(self):
        program = Program(handle_copy)
        for words, src, dest in (([], (), 'backup'), (['A'], (), 'A'),
                                 (['A', 'B'], ('A',), 'B')):
            with self.subTest(words=words):
                result = program.run(words, config={'dest': 'backup'})
                self.assertEqual((result['src'], result['dest']), (src, dest))

    def test_optional_mode_keeps_its_cli_slot_too(self):
        program = Program(handle_copy_with_mode)
        config = {'destination': 'backup', 'mode': 'configured'}
        for words, src, destination, mode in (
                ([], (), 'backup', 'configured'),
                (['A'], (), 'A', 'configured'),
                (['A', 'B'], (), 'A', 'B'),
                (['A', 'B', 'C'], ('A',), 'B', 'C')):
            with self.subTest(words=words):
                result = program.run(words, config=config)
                self.assertEqual((result['src'], result['destination'], result['mode']),
                                 (src, destination, mode))

    def test_required_prefix_is_not_stolen_by_configured_suffix(self):
        def copy(label, src, destination):
            return label, src, destination
        def handler(e):
            with e.call(copy, counts=((2,), (1,))):
                e.positional('label', value_string)
                e.positional('src', handle_sources)
                e.trailing_operand('destination', value_string)
        program = Program(handler)
        self.assertEqual(program.run(['L'], config={'destination': 'backup'}), ('L', (), 'backup'))
        self.assertEqual(program.run(['L', 'D'], config={'destination': 'backup'}), ('L', (), 'D'))
        with self.assertRaises(InputError):
            program.run([], config={'destination': 'backup'})

    def test_nested_trailing_call_reuses_configured_invocation(self):
        program = NestedTrailingTests.wrap(handle_copy_with_mode)
        root = Configuration(program, allow_repeated=False).read(
            program.handler, {'job': {'destination': 'backup'}})
        child = root.values['job']
        plan = Mapper(program, ['A', 'B', 'C'], root=root)
        plan.map()
        parsed = plan
        self.assertIs(parsed.root.values['job'], child)
        self.assertEqual(parsed.execute(), dict(src=('A',), destination='B', mode='C', note=None))

    def test_recursive_suffix_can_be_partly_filled_from_config(self):
        def copy(src, point):
            return src, point
        def handler(e):
            with e.call(copy, counts=((2,), (1,))):
                e.positional('src', handle_sources)
                e.trailing_operand('point', handle_int_float)
        program = Program(handler)
        self.assertEqual(program.run(['3'], config={'point': {'f': 2.5}}), ((), (3, 2.5)))
        self.assertEqual(program.run(['A', '3', '4.5'], config={'point': {'f': 2.5}}),
                         (('A',), (3, 4.5)))
        with self.assertRaises(InputError):
            program.run([], config={'point': {'f': 2.5}})

    def test_partial_repeated_element_is_not_repaired_with_config_fallback(self):
        program = AllocationTests().program(handle_int_float)
        config = {'destination': 'backup', 'mode': 'configured'}
        with self.assertRaisesRegex(InputError, 'src.items.f'):
            program.run(['1', 'C', 'D'], config=config)
        self.assertEqual(program.run(['1', '2.5', 'C', 'D'], config=config),
                         (((1, 2.5),), 'C', 'D', None))

    def test_mapping_reads_call_state_without_converting_config(self):
        events = []
        def destination(value):
            events.append(value)
            if value == 'bad':
                raise ValueError('bad destination')
            return value
        def leaf(e):
            e.value(destination)
        def copy(src, destination):
            return src, destination
        def handler(e):
            with e.call(copy, counts=((1,), (1,))):
                e.positional('src', handle_sources)
                e.trailing_operand('destination', leaf)
        program = Program(handler)
        parser = program.parse(['A', 'D'], config={'destination': 'bad'})
        self.assertEqual(events, [])
        self.assertEqual(parser.execute(), (('A',), 'D'))
        self.assertEqual(events, ['D'])
        with self.assertRaises(InputError):
            program.run([], config={'destination': 'bad'})

    def test_interleaved_options_are_not_counted_as_destination_overrides(self):
        program = Program(handle_copy)
        result = program.run(['--output', 'log', '--verbose'], config={'dest': 'backup'})
        self.assertEqual((result['src'], result['dest'], result['output'], result['verbose']),
                         ((), 'backup', 'log', True))
        result = program.run(['A', '--output', 'log', 'B'], config={'dest': 'backup'})
        self.assertEqual((result['src'], result['dest']), (('A',), 'B'))


class OverlayTests(unittest.TestCase):
    @staticmethod
    def program():
        def bruiser(a, b, c, /, d=0, e=0, *, verbose=False):
            return a, b, c, d, e, verbose
        def handler(e):
            with e.call(bruiser, counts=((3, 4, 5), ())):
                e.map_option('verbose', ('--verbose',), flag_true)
                e.positional('a', value_int)
                e.positional('b', value_int)
                e.positional('c', value_int)
                e.positional('d', value_int, required=False)
                e.positional('e', value_int, required=False)
        return Program(handler)

    def test_partial_config_and_cli_fill_one_positional_only_call(self):
        program = self.program()
        config = {'c': 50, 'd': 80, 'e': 100}
        self.assertEqual(program.run(['10', '30'], config=config), (10, 30, 50, 80, 100, False))
        self.assertEqual(program.run(['10', '30', '70'], config=config), (10, 30, 70, 80, 100, False))
        with self.assertRaises(InputError):
            program.run([], config=config)
        with self.assertRaises(InputError):
            program.run(['10'], config=config)

    def test_config_does_not_make_cli_skip_an_earlier_parameter(self):
        with self.assertRaisesRegex(InputError, 'missing operand b'):
            self.program().run(['30'], config={'a': 10, 'c': 50})

    def test_mapping_root_and_nested_invocation_are_reused(self):
        program = Program(handle_command)
        root = Configuration(program).read(program.handler, {'pair': {'f': 2.5}})
        child = root.values['pair']
        plan = Mapper(program, ['sample', '3'], root=root)
        plan.map()
        parser = plan
        self.assertIs(parser.root, root)
        self.assertIs(parser.root.values['pair'], child)
        self.assertEqual(parser.execute()['pair'], (3, 2.5))

    def test_nested_cli_values_override_without_losing_other_config_values(self):
        program = Program(handle_command)
        config = {'pair': {'i': 99, 'f': 2.5}, 'limit': 8}
        result = program.run(['sample', '3'], config=config)
        self.assertEqual((result['pair'], result['limit']), ((3, 2.5), 8))
        result = program.run(['sample', '3', '4.5', '-l', '9'], config=config)
        self.assertEqual((result['pair'], result['limit']), ((3, 4.5), 9))
        self.assertEqual(config, {'pair': {'i': 99, 'f': 2.5}, 'limit': 8})

    def test_overridden_invalid_config_is_not_converted(self):
        program = self.program()
        config = {'a': 'not an integer', 'b': 30, 'c': 50, 'verbose': 'not a boolean'}
        self.assertEqual(program.run(['10', '--verbose'], config=config),
                         (10, 30, 50, 0, 0, True))
        with self.assertRaises(InputError):
            program.run([], config=config)

    def test_discarded_cli_options_still_convert(self):
        program = Program(handle_command)
        config = {'name': 'sample', 'pair': {'i': 1, 'f': 2.0}, 'limit': 10}
        with self.assertRaises(InputError):
            program.run(['-l', 'bad', '-l', '8'], config=config)

    def test_suboption_updates_configured_positional_child(self):
        program = Program(handle_fetch)
        config = {'conn': {'host': 'configured', 'timeout': 9.0}}
        self.assertEqual(program.run([], config=config), ('configured', 9.0))
        # fetch's conn is positional, so its sub-option changes the same child.
        self.assertEqual(program.run(['--timeout', '7'], config=config), ('configured', 7.0))
    def test_configured_repeated_collection_overlay_is_explicitly_unsupported(self):
        option_program = Program(handle_copy)
        with self.assertRaisesRegex(DefinitionError, 'configured repeated collections'):
            option_program.run([], config={'src': {'paths': ['A']}, 'dest': 'backup'})

    def test_defaults_remain_omitted_and_calls_are_independent(self):
        program = self.program()
        config = {'c': 50}
        first = program.parse(['10', '30'], config=config)
        second = program.parse(['20', '40'], config=config)
        self.assertNotIn('d', first.root.values)
        self.assertNotIn('e', first.root.values)
        self.assertIsNot(first.root, second.root)
        self.assertEqual(first.execute()[:3], (10, 30, 50))
        self.assertEqual(second.execute()[:3], (20, 40, 50))

    def test_unknown_config_keys_still_fail_even_with_complete_cli(self):
        with self.assertRaisesRegex(InputError, 'unknown keys'):
            self.program().run(['1', '2', '3'], config={'typo': 4})


class ConfigurationTests(unittest.TestCase):
    def test_same_handlers_build_same_calls_from_mapping_and_cli(self):
        program = Program(handle_command)
        mapping = {'name': 'sample', 'pair': {'i': 3, 'f': 2.5},
                   'verbose': True, 'limit': 8,
                   'bounds': {'start': {'i': 1, 'f': 2.0}, 'end': {'i': 3, 'f': 4.0}}}
        expected = program.run(['sample', '3', '2.5', '-v', '-l', '8',
                                '--bounds', '1', '2', '3', '4'])
        invocation = program.from_mapping(mapping)
        self.assertIsInstance(invocation, Invocation)
        self.assertNotIn('extra', invocation.values)
        self.assertEqual(invocation.resolve(), expected)

    def test_typed_false_and_omitted_defaults(self):
        program = MakeJobsTests.program()
        self.assertEqual(program.from_mapping({}).resolve(), ((), 1, False))
        self.assertEqual(program.from_mapping({'jobs': {}}).resolve(), ((), None, False))
        self.assertEqual(program.from_mapping({'jobs': {'count': 4}, 'verbose': False}).resolve(),
                         ((), 4, False))
        with self.assertRaises(InputError):
            program.from_mapping({'verbose': 'false'}).resolve()

    def test_nested_repeated_values_and_element_options(self):
        program = NestedRepetitionTests.program()
        mapping = {'rows': [
            {'name': 'first', 'words': [{'s': 'a', 'bold': True}, {'s': 'b'}]},
            {'name': 'second', 'color': 'red', 'words': [{'s': 'c', 'bold': False}]}]}
        self.assertEqual(program.from_mapping(mapping).resolve(),
                         (('first', (('a', True), ('b', False)), None),
                          ('second', (('c', False),), 'red')))

    def test_mapping_names_trailing_operands_without_allocating_words(self):
        program = NestedTrailingTests.wrap(handle_copy_with_mode)
        mapping = {'job': {'src': {'paths': ['A', 'B']}, 'destination': 'C'}}
        self.assertEqual(program.from_mapping(mapping).resolve(),
                         dict(src=('A', 'B'), destination='C', mode='normal', note=None))

    def test_no_flattening_or_silent_unknown_keys(self):
        program = Program(handle_fetch)
        with self.assertRaisesRegex(InputError, 'unknown keys'):
            program.from_mapping({'host': 'server'})
        with self.assertRaisesRegex(InputError, 'conn.*unknown keys'):
            program.from_mapping({'conn': {'typo': 1}})
        with self.assertRaisesRegex(InputError, 'expected a mapping'):
            program.from_mapping({'conn': 'server'})

    def test_required_children_can_use_their_own_defaults(self):
        def command(conn):
            return conn
        def handler(e):
            with e.call(command, counts=((0, 1), ())):
                e.positional('conn', handle_connection)
        self.assertEqual(Program(handler).from_mapping({}).resolve(), ('localhost', 5.0))

    def test_positional_only_names_work_but_missing_required_values_do_not_shift(self):
        def command(a, b, c, /):
            return a, b, c
        def handler(e):
            with e.call(command, counts=((3,), ())):
                e.positional('a', value_int)
                e.positional('b', value_int)
                e.positional('c', value_int)
        program = Program(handler)
        self.assertEqual(program.from_mapping({'c': 50, 'a': 10, 'b': 30}).resolve(), (10, 30, 50))
        with self.assertRaisesRegex(InputError, 'unfilled positional gap'):
            program.from_mapping({'c': 50})

    def test_numeric_config_values_are_typed_not_cli_strings(self):
        program = MakeJobsTests.program()
        for value in ('4', True, 4.5):
            with self.subTest(value=value), self.assertRaises(InputError):
                program.from_mapping({'jobs': {'count': value}}).resolve()

    def test_building_does_not_run_converters_and_calls_resolve_once(self):
        events = []
        def convert(value):
            events.append(value)
            return value * 2
        program = MakeJobsTests.program(converter=convert)
        first = program.from_mapping({'jobs': {'count': 3}})
        second = program.from_mapping({'jobs': {'count': 4}})
        self.assertEqual(events, [])
        self.assertEqual(first.resolve(), ((), 6, False))
        self.assertEqual(first.resolve(), ((), 6, False))
        self.assertEqual(second.resolve(), ((), 8, False))
        self.assertEqual(events, [3, 4])

    def test_input_mapping_and_lists_are_not_modified(self):
        mapping = {'targets': ['one', 'two'], 'jobs': {'count': 4}}
        program = MakeJobsTests.program()
        first, second = program.from_mapping(mapping), program.from_mapping(mapping)
        self.assertIsNot(first.values['jobs'], second.values['jobs'])
        self.assertEqual(first.resolve(), (('one', 'two'), 4, False))
        self.assertEqual(mapping, {'targets': ['one', 'two'], 'jobs': {'count': 4}})

    def test_repetition_requires_explicit_sequence_and_complete_elements(self):
        with self.assertRaisesRegex(InputError, 'list or tuple'):
            MakeJobsTests.program().from_mapping({'targets': 'one'})
        with self.assertRaisesRegex(InputError, "missing a required argument: 'f'"):
            Program(handle_pairs).from_mapping({'values': [{'i': 1}]})


class MakeJobsTests(unittest.TestCase):
    @staticmethod
    def program(*, converter=int, trailing=False):
        def count_value(e):
            e.value(converter)
        def jobs(count=None):
            return count
        def jobs_handler(e):
            with e.call(jobs, counts=((0, 1), ())):
                e.positional('count', count_value, required=False)
        def make(*targets, jobs=1, verbose=False):
            return targets, jobs, verbose
        def make_handler(e):
            with e.call(make, counts=((0,), (1,))):
                e.map_option('jobs', ('-j', '--jobs'), jobs_handler)
                e.map_option('verbose', ('-v', '--verbose'), flag_true)
                e.repeat('targets', value_string)
        if not trailing:
            return Program(make_handler)
        def command(build, destination):
            return build, destination
        def handler(e):
            with e.call(command, counts=((1,), (1,))):
                e.positional('build', make_handler)
                e.trailing_operand('destination', value_string)
        return Program(handler)

    def test_absent_bare_separate_and_attached(self):
        program = self.program()
        for words, expected in (([], ((), 1, False)),
                                (['-j'], ((), None, False)),
                                (['-j', '4'], ((), 4, False)),
                                (['-j4'], ((), 4, False)),
                                (['-j4', 'all'], (('all',), 4, False)),
                                (['all', '-j'], (('all',), None, False)),
                                (['-v', '-j4', 'all'], (('all',), 4, True))):
            with self.subTest(words=words):
                self.assertEqual(program.run(words), expected)
        absent, bare = program.parse([]), program.parse(['-j'])
        self.assertNotIn('jobs', absent.root.values)
        self.assertEqual(bare.root.values['jobs'].values, {})

    def test_optional_oparg_never_guesses_from_dashes_or_conversion(self):
        program = self.program()
        for words in (['-j', '--verbose'], ['-j', '--'], ['-j', 'all'], ['-jbad']):
            with self.subTest(words=words), self.assertRaises(InputError):
                program.run(words)
        self.assertEqual(program.run(['-j-3']), ((), -3, False))
        self.assertEqual(program.run(['-j', '-3']), ((), -3, False))

    def test_attached_equals_is_literal(self):
        with self.assertRaises(InputError):
            self.program().run(['-j=4'])
        self.assertEqual(self.program(converter=str).run(['-j=4']), ((), '=4', False))

    def test_repeated_options_validate_discarded_occurrences(self):
        converted = []
        def convert(text):
            converted.append(text)
            return int(text)
        self.assertEqual(self.program(converter=convert).run(['-j2', '-j', '4', '-j']),
                         ((), None, False))
        self.assertEqual(converted, ['2', '4'])
        with self.assertRaises(InputError):
            self.program().run(['-jbad', '-j4'])

    def test_dashdash_disables_attached_option_recognition(self):
        self.assertEqual(self.program().run(['--', '-j4']), (('-j4',), 1, False))

    def test_attached_operand_uses_existing_recursive_converter(self):
        def command(*, pair=None):
            return pair
        def handler(e):
            with e.call(command, counts=((0,), ())):
                e.map_option('pair', ('-p',), handle_int_float)
        program = Program(handler)
        self.assertEqual(program.run(['-p3', '4.5']), (3, 4.5))
        with self.assertRaises(InputError):
            program.run(['-p3'])
        self.assertEqual(program.complete(['-p3']).values, {('pair', 'f'): float})

    def test_attached_operand_and_trailing_allocation_share_original_cursor(self):
        converted = []
        def convert(text):
            converted.append(text)
            return int(text)
        program = self.program(converter=convert, trailing=True)
        parser = Mapper(program, ['-j4', 'all', 'dest'])
        parser.map()
        self.assertEqual(converted, [])
        self.assertFalse(parser.words)
        self.assertIs(parser.words.attached, MISSING)
        self.assertEqual([word.position for word in parser.operands], [1, 2])
        self.assertEqual(parser.execute(), ((('all',), 4, False), 'dest'))
        self.assertEqual(converted, ['4'])

    def test_shared_attached_option_keeps_its_owner(self):
        def jobs(count=None):
            return count
        def jobs_handler(e):
            with e.call(jobs, counts=((0, 1), ())):
                e.positional('count', value_int, required=False)
        def settings(*, jobs=1):
            return 'settings', jobs
        def settings_handler(e):
            with e.call(settings, counts=((0,), ())):
                e.map_option('jobs', ('-j',), jobs_handler)
        def child(e):
            e.era(handle_sources, terminal=True)
            e.end_era()
        def root(e):
            e.era(settings_handler, share=True)
            e.end_era()
            e.map_command('make', child)
            e.dispatch()
        self.assertEqual(CommandProgram(root).run(['make', '-j4', 'all']),
                         [('settings', 4), ('all',)])

    def test_completion_before_and_after_optional_oparg(self):
        program = self.program()
        self.assertEqual(program.complete(['-j']).values, {('jobs', 'count'): int})
        self.assertEqual(program.complete(['-j']).options, ())
        result = program.complete(['-j4'])
        self.assertEqual(result.values, {('targets',): str})
        self.assertIn('-j', result.options)
        self.assertIn('[<jobs.count>]', program.usage())

    def test_unknown_bundle_letters_and_long_attachments_are_rejected(self):
        for words in (['-vx'], ['--jobs=4'], ['-x4']):
            with self.subTest(words=words), self.assertRaises(InputError):
                self.program().run(words)

    def test_bundles_stop_at_the_first_option_taking_opargs(self):
        program = self.program()
        for words in (['-vj4'], ['-vj', '4'], ['-vvj4']):
            with self.subTest(words=words):
                self.assertEqual(program.run(words), ((), 4, True))
        self.assertEqual(program.run(['-vj']), ((), None, True))
        self.assertEqual(program.run(['-vv']), ((), 1, True))
        with self.assertRaises(InputError):
            program.run(['-jv'])
        self.assertEqual(self.program(converter=str).run(['-jv']), ((), 'v', False))

    def test_bundles_work_in_allocation_and_completion(self):
        self.assertEqual(self.program(trailing=True).run(['-vj4', 'all', 'dest']),
                         ((('all',), 4, True), 'dest'))
        self.assertEqual(self.program().complete(['-vj']).values, {('jobs', 'count'): int})
        self.assertEqual(self.program().complete(['-vj4']).values, {('targets',): str})

    def test_bundled_recursive_opargs_reuse_the_handler(self):
        def command(*, verbose=False, pair=None):
            return verbose, pair
        def handler(e):
            with e.call(command, counts=((0,), ())):
                e.map_option('verbose', ('-v',), flag_true)
                e.map_option('pair', ('-p',), handle_int_float)
        program = Program(handler)
        self.assertEqual(program.run(['-vp3', '4.5']), (True, (3, 4.5)))
        self.assertEqual(program.complete(['-vp3']).values, {('pair', 'f'): float})

    def test_cursor_consumes_attached_operand_before_next_word(self):
        cursor = Cursor(('-j4', 'all'))
        cursor.popleft()
        cursor.attached = '4'
        self.assertEqual(cursor[0], '4')
        self.assertEqual(cursor.position, 0)
        self.assertEqual(cursor.popleft(), '4')
        self.assertEqual(cursor.position, 1)
        self.assertEqual(cursor.popleft(), 'all')
        self.assertFalse(cursor)


class ImmediateTests(unittest.TestCase):
    def program(self, events, *, stop=1):
        def ordinary():
            events.append('ordinary')
        def ordinary_handler(e):
            with e.call(ordinary, counts=((0,), ())):
                pass
        def early(*, help=False):
            events.append(('immediate', help))
            return stop if help else None
        def early_handler(e):
            with e.call(early, counts=((0,), ())):
                e.map_option('help', ('--help',), flag_true)
        def number(text):
            events.append(('convert', text))
            return int(text)
        def value(e):
            e.value(number)
        def command(n):
            events.append(('command', n))
        def command_handler(e):
            with e.call(command, counts=((1,), ())):
                e.positional('n', value)
        def child(e):
            e.era(command_handler, terminal=True)
            e.end_era()
        def root(e):
            e.era(ordinary_handler)
            e.end_era()
            e.era(early_handler, share=True, immediate=True)
            e.end_era()
            e.map_command('run', child)
            e.dispatch()
        return CommandProgram(root)

    def test_immediate_runs_first_but_after_later_shared_options_are_scanned(self):
        events = []
        self.assertEqual(self.program(events).run(['run', 'bad', '--help']), [1])
        self.assertEqual(events, [('immediate', True)])

    def test_without_halt_ordinary_calls_keep_their_order(self):
        events = []
        self.assertEqual(self.program(events).run(['run', '3']), [None, None, None])
        self.assertEqual(events, [('immediate', False), 'ordinary', ('convert', '3'), ('command', 3)])

    def test_immediate_can_halt_before_saved_structural_error(self):
        for words in (['--help'], ['--help', 'unknown'], ['run', '--help'],
                      ['run', '3', '--help', '--unknown']):
            events = []
            with self.subTest(words=words):
                self.assertEqual(self.program(events).run(words), [1])
                self.assertEqual(events, [('immediate', True)])

    def test_saved_error_is_not_swallowed_without_halt(self):
        events = []
        with self.assertRaises(InputError):
            self.program(events).run(['unknown'])
        self.assertEqual(events, [('immediate', False)])

    def test_bool_and_zero_do_not_halt(self):
        for result in (True, False, 0, None):
            events = []
            with self.subTest(result=result):
                self.program(events, stop=result).run(['run', '3', '--help'])
                self.assertEqual(events[-1], ('command', 3))

    def test_negative_integer_halts(self):
        events = []
        self.assertEqual(self.program(events, stop=-1).run(['--help']), [-1])
        self.assertEqual(events, [('immediate', True)])

    def test_usage_and_completion_never_execute_immediate_handlers(self):
        events = []
        program = self.program(events)
        self.assertIn('--help', program.usage())
        self.assertIn('--help', program.complete(['run']).options)
        self.assertIn(('n',), program.complete(['run', '--help']).values)
        self.assertEqual(events, [])

    def test_conversion_failure_is_not_suppressed_without_halt(self):
        events = []
        with self.assertRaises(InputError):
            self.program(events).run(['run', 'bad'])
        self.assertEqual(events, [('immediate', False), 'ordinary', ('convert', 'bad')])


class OpargRestrictionTests(unittest.TestCase):
    @staticmethod
    def program(option):
        def command(*, foo=None, snack=False):
            return foo, snack
        def handler(e):
            with e.call(command, counts=((0,), ())):
                e.map_option('foo', ('--foo',), option)
                e.map_option('snack', ('--snack',), flag_true)
        return Program(handler)

    def test_required_and_optional_opargs_ignore_dashes(self):
        def foo(a, b, c=None):
            return a, b, c
        def option(e):
            with e.call(foo, counts=((2, 3), ())):
                e.positional('a', value_string)
                e.positional('b', value_string)
                e.positional('c', value_string, required=False)
        program = self.program(option)
        self.assertEqual(program.run(['--foo', '-a', '--snack', '-c']),
                         (('-a', '--snack', '-c'), False))
        self.assertEqual(program.run(['--foo', '--', '--snack']),
                         (('--', '--snack', None), False))
        self.assertEqual(program.run(['--foo', 'a', 'b', '--snack']),
                         (('a', 'b', '--snack'), False))
        self.assertEqual(program.run(['--foo', 'a', 'b', 'c', '--snack']),
                         (('a', 'b', 'c'), True))

    def test_unbounded_opargs_hidden_in_optional_nested_converter_are_rejected(self):
        def option(value=None):
            return value
        def handler(e):
            with e.call(option, counts=((0,), (1,))):
                e.positional('value', handle_sources, required=False)
        with self.assertRaisesRegex(DefinitionError, r'foo: unbounded opargs.*foo.value.paths'):
            self.program(handler)

    def test_suboption_with_unbounded_opargs_is_rejected(self):
        def option(*, values=None):
            return values
        def handler(e):
            with e.call(option, counts=((0,), ())):
                e.map_option('values', ('--values',), handle_sources)
        with self.assertRaisesRegex(DefinitionError, 'foo.values: unbounded opargs'):
            self.program(handler)

    def test_bounded_recursive_opargs_still_ignore_option_spellings(self):
        def pair(a, b):
            return a, b
        def pair_handler(e):
            with e.call(pair, counts=((2,), ())):
                e.positional('a', value_string)
                e.positional('b', value_string)
        def option(pair, tail=None):
            return pair, tail
        def handler(e):
            with e.call(option, counts=((2, 3), ())):
                e.positional('pair', pair_handler)
                e.positional('tail', value_string, required=False)
        self.assertEqual(self.program(handler).run(['--foo', '--snack', '--', '-c']),
                         ((('--snack', '--'), '-c'), False))


class OptionalTrailingTests(unittest.TestCase):
    def test_larrys_copy_table(self):
        program = CommandProgram(handle_copy_tool)
        cases = [(['A'], (), 'A', 'normal'),
                 (['A', 'B'], (), 'A', 'B'),
                 (['A', 'B', 'C'], ('A',), 'B', 'C'),
                 (['A', 'B', 'C', 'D'], ('A', 'B'), 'C', 'D')]
        for operands, src, destination, mode in cases:
            with self.subTest(operands=operands):
                self.assertEqual(program.run(['copy', *operands]),
                    [dict(src=src, destination=destination, mode=mode, note=None)])
        with self.assertRaises(InputError):
            program.run(['copy'])

    def test_default_stays_omitted_from_invocation(self):
        parsed = Program(handle_copy_with_mode).parse(['A'])
        self.assertNotIn('mode', parsed.root.values)
        self.assertEqual(parsed.execute()['mode'], 'normal')

    def test_options_do_not_count_as_suffix_operands(self):
        program = CommandProgram(handle_copy_tool)
        for words in (['A', '--note', 'N', 'B', 'C'],
                      ['A', 'B', 'C', '--note', 'N']):
            self.assertEqual(program.run(['copy', *words]),
                             [dict(src=('A',), destination='B', mode='C', note='N')])
        self.assertEqual(program.run(['copy', 'A', '--', '-mode'])[0]['mode'], '-mode')

    def test_optional_suffix_does_not_take_required_prefix_operands(self):
        def command(label, src, destination, mode='normal'):
            return label, src, destination, mode
        def handler(e):
            with e.call(command, counts=((2,), (1,))):
                e.positional('label', value_string)
                e.positional('src', handle_sources)
                e.trailing_operand('destination', value_string)
                e.trailing_operand('mode', value_string, required=False)
        program = Program(handler)
        self.assertEqual(program.run(['label', 'dest']), ('label', (), 'dest', 'normal'))
        self.assertEqual(program.run(['label', 'dest', 'mode']), ('label', (), 'dest', 'mode'))
        self.assertEqual(program.run(['label', 'a', 'dest', 'mode']),
                         ('label', ('a',), 'dest', 'mode'))
        with self.assertRaises(InputError):
            program.run(['label'])

    def test_usage_and_completion_include_optional_suffix(self):
        program = CommandProgram(handle_copy_tool)
        self.assertIn('<destination> [<mode>]', program.usage())
        self.assertEqual(set(program.complete(['copy']).values),
                         {('destination',), ('src', 'paths')})
        self.assertEqual(set(program.complete(['copy', 'A']).values),
                         {('mode',), ('destination',), ('src', 'paths')})
        self.assertEqual(program.complete(['copy', 'A', '--note']).values,
                         {('note',): str})


class BleedTests(unittest.TestCase):
    def tool(self, precommands, leaf=handle_commit):
        def child(e):
            e.era(leaf, terminal=True)
            e.end_era()
        def root(e):
            for handler, share in precommands:
                e.era(handler, share=share)
                e.end_era()
            e.map_command('go', child)
            e.dispatch()
        return CommandProgram(root)

    def test_forward_binding_keeps_its_owner(self):
        program = self.tool([(handle_global_settings, True)])
        expected = [('globals', True), ('commit', 'hello')]
        self.assertEqual(program.run(['--verbose', 'go', '--message', 'hello']), expected)
        self.assertEqual(program.run(['go', '--message', 'hello', '--verbose']), expected)
        result = program.complete(['go'])
        self.assertIn('--verbose', result.options)
        self.assertIn('--message', result.options)
        self.assertIn('--verbose (shared)', program.usage())

    def test_later_required_precommand_option_is_available_early_and_late(self):
        def auth(*, token):
            return token
        def handler(e):
            with e.call(auth, counts=((0,), ())):
                e.map_option('token', ('--token',), value_string)
        program = self.tool([(handle_global_settings, False), (handler, True)])
        for words in (['--token', 'secret', 'go'], ['go', '--token', 'secret']):
            self.assertEqual(program.run(words), [('globals', False), 'secret', ('commit', '')])
        self.assertIn('--token', program.complete([]).options)
        self.assertEqual(program.complete(['--token']).values, {('token',): str})
        with self.assertRaises(InputError):
            program.run(['go'])

    def test_precommands_share_both_directions_without_forward_sharing(self):
        def one(label, *, first=False):
            return label, first
        def two(label, *, second=False):
            return label, second
        def a(e):
            with e.call(one, counts=((1,), ())):
                e.map_option('first', ('--first',), flag_true)
                e.positional('label', value_string)
        def b(e):
            with e.call(two, counts=((1,), ())):
                e.map_option('second', ('--second',), flag_true)
                e.positional('label', value_string)
        program = self.tool([(a, False), (b, False)])
        self.assertEqual(program.run(['--second', 'A', '--first', 'B', 'go']),
                         [('A', True), ('B', True), ('commit', '')])
        self.assertIn('--second', program.complete([]).options)
        self.assertIn('--first', program.complete(['A']).options)
        self.assertNotIn('--first', program.complete(['A', 'B', 'go']).options)
        with self.assertRaisesRegex(InputError, 'unknown option'):
            program.run(['A', 'B', 'go', '--second'])

    def test_simultaneously_available_destinations_collide(self):
        with self.assertRaisesRegex(DefinitionError, 'two available destinations'):
            self.tool([(handle_global_settings, True)], handle_status)
        with self.assertRaisesRegex(DefinitionError, 'two available destinations'):
            self.tool([(handle_global_settings, False), (handle_status, False)])
        program = self.tool([(handle_global_settings, False)], handle_status)
        self.assertEqual(program.run(['go', '--verbose']),
                         [('globals', False), ('status', True)])

    def test_shared_recursive_options_and_suboption_availability(self):
        def settings(*, bounds=None, conn=None):
            return bounds, conn
        def handler(e):
            with e.call(settings, counts=((0,), ())):
                e.map_option('bounds', ('--bounds',), handle_rectangle)
                e.map_option('conn', ('--connect',), handle_connection)
        program = self.tool([(handler, True)])
        self.assertEqual(program.run(['--connect', 'server', 'go', '--timeout', '9',
                                      '--bounds', '1', '2', '3', '4']),
                         [(((1, 2.0), (3, 4.0)), ('server', 9.0)), ('commit', '')])
        self.assertNotIn('--timeout', program.complete(['go']).options)
        self.assertIn('--timeout', program.complete(['--connect', 'server', 'go']).options)
        result = program.complete(['go', '--bounds', '1'])
        self.assertEqual(result.values, {('bounds', 'start', 'f'): float})
        self.assertEqual(result.options, ())

    def test_last_wins_but_all_occurrences_convert_on_original_era(self):
        events = []
        def number(text):
            events.append(text)
            return int(text)
        def value(e):
            e.value(number)
        def settings(*, number=0):
            events.append(('settings', number))
            return number
        def handler(e):
            with e.call(settings, counts=((0,), ())):
                e.map_option('number', ('--number',), value)
        program = self.tool([(handler, True)])
        program.usage()
        program.complete(['--number', 'bad', 'go', '--number'])
        self.assertEqual(events, [])
        self.assertEqual(program.run(['--number', '1', 'go', '--number', '2']),
                         [2, ('commit', '')])
        self.assertEqual(events, ['1', '2', ('settings', 2)])
        with self.assertRaises(InputError):
            program.run(['--number', 'bad', 'go', '--number', '2'])

    def test_shared_options_inside_trailing_mapping_do_not_mutate_live_state(self):
        events = []
        def settings(*, remote=None):
            events.append(remote)
            return remote
        def handler(e):
            with e.call(settings, counts=((0,), ())):
                e.map_option('remote', ('--remote',), handle_connection)
        def leaf(e):
            with e.call(copy, counts=((1,), (1,))):
                e.positional('src', handle_sources)
                e.trailing_operand('dest', value_string)
        program = self.tool([(handler, True)], leaf)
        plan = CommandMapper(program, ['--remote', 'host', 'go', 'a', '--timeout', '7', 'dest'])
        plan.map()
        parser = plan.execution
        self.assertEqual(events, [])
        self.assertEqual(len(parser.staged[0].occurrences), 2)
        self.assertEqual(len(parser.staged[1].occurrences), 0)
        self.assertTrue(all(era.words is plan.words for era in parser.staged))
        result = parser.execute()
        self.assertEqual(result[0], ('host', 7.0))
        self.assertEqual(events, [('host', 7.0)])
        self.assertEqual(result[1]['src'], ('a',))
        completion = program.complete(['--remote', 'host', 'go', 'a', '--timeout'])
        self.assertEqual(completion.values, {('remote', 'timeout'): float})
        self.assertEqual(events, [('host', 7.0)])

    def test_forwarding_chain_and_dashdash_policy(self):
        def bridge_settings():
            return 'bridge'
        def handler(e):
            with e.call(bridge_settings, counts=((0,), ())):
                pass
        def leaf(e):
            e.era(handle_push, terminal=True)
            e.end_era()
        def make(share):
            def bridge(e):
                e.era(handler, share=share)
                e.end_era()
                e.map_command('push', leaf)
                e.dispatch()
            def root(e):
                e.era(handle_global_settings, share=True)
                e.end_era()
                e.map_command('remote', bridge)
                e.dispatch()
            return CommandProgram(root)
        program = make(True)
        self.assertEqual(program.run(['remote', 'push', 'dest', '--verbose']),
                         [('globals', True), 'bridge', ('push', 'dest', False)])
        self.assertEqual(program.run(['--', 'remote', 'push', '--force']),
                         [('globals', False), 'bridge', ('push', '--force', False)])
        self.assertEqual(program.complete(['--', 'remote', 'push']).options, ())
        stopped = make(False)
        with self.assertRaisesRegex(InputError, 'unknown option'):
            stopped.run(['remote', 'push', 'dest', '--verbose'])
        self.assertEqual(stopped.run(['--', 'remote', 'push', 'dest', '--force']),
                         [('globals', False), 'bridge', ('push', 'dest', True)])
        self.assertNotIn('--verbose', stopped.complete(['remote', 'push']).options)
        self.assertIn('--force', stopped.complete(['--', 'remote', 'push']).options)


def demo():
    program = Program(handle_command)
    print(program.usage())
    print()
    for words in (['sample', '3', '2.5'],
                  ['-v', 'sample', '3', '-l', '8', '2.5', '7', '8.5'],
                  ['--bounds', '1', '2.5', '3', '4.5', 'sample', '5', '6.5']):
        print('tool', ' '.join(words))
        print(program.run(words))
        print()
    program = Program(handle_fetch)
    print(program.usage('fetch'))
    print('fetch --timeout 10 =>', program.run(['--timeout', '10']))
    print('fetch server --timeout 10 =>', program.run(['server', '--timeout', '10']))
    print()
    program = Program(handle_pairs)
    print(program.usage('pairs'))
    print('pairs 1 2.5 -v 3 4.5 =>', program.run(['1', '2.5', '-v', '3', '4.5']))
    print()
    program = Program(handle_words)
    print(program.usage('words'))
    print('words hello --bold world =>', program.run(['hello', '--bold', 'world']))
    print('words hello --bold =>', program.run(['hello', '--bold']))
    print()
    program = Program(handle_copy)
    print(program.usage('copy'))
    print('copy a --output log.txt b destination =>',
          program.run(['a', '--output', 'log.txt', 'b', 'destination']))
    print()
    for words, prefix in ((['a'], ''), (['a', '--output'], '--v'),
                          (['a', '--bounds', '1'], ''), (['a', '--'], '')):
        result = program.complete(words, prefix)
        print('complete:', words, 'prefix:', repr(prefix))
        print('  values:', {'.'.join(path): converter.__name__
                             for path, converter in result.values.items()})
        print('  options:', result.options)
    print()
    program = CommandProgram(handle_tool)
    print(program.usage())
    print(program.run(['--verbose', 'commit', '--message', 'hello']))
    print(program.run(['remote', '--region', 'west', 'push', 'origin']))
    for words in ([], ['remote'], ['commit', '--message']):
        result = program.complete(words)
        print('complete:', words, 'commands:', result.commands,
              'options:', result.options, 'values:', tuple(result.values))
    print()
    program = CommandProgram(handle_shared_tool)
    print('shared option before command:', program.run(['--verbose', 'commit']))
    print('shared option after command: ', program.run(['commit', '--verbose']))
    print('complete after commit:', program.complete(['commit']).options)


if __name__ == '__main__':
    if sys.argv[1:] == ['--test']:
        unittest.main(argv=[sys.argv[0]], verbosity=2)
    elif sys.argv[1:]:
        raise SystemExit(__doc__)
    else:
        demo()
