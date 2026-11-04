#!/usr/bin/env python3
"""Handler2: handlers run twice; input positions connect the two executions.

    python3 appeal.handler2-experiment.py
    python3 appeal.handler2-experiment.py --test

Standalone, handwritten handlers. Only parity tests import production Appeal.
This checkpoint covers calls, options, recursive conversion, repetition,
trailing operands, repeated-instance ownership, commands, subcommands, per-set
cycling, precommands, option
sharing, usage, completion, Option/MultiOption lifetimes, nested mapping input,
and CLI/config overlay. Immediate eras run before ordinary eras and may halt
before retrying failed preparation. Named inputs and explicit build sections govern
usage, completion display names, and configuration lookup.
"""

from collections import deque
import sys
import unittest


MISSING = object()
RAW = object()


class CompletionWord(str):
    "Identity marks the unfinished operand, including when used as an oparg."


COMPLETION_WORD = CompletionWord('')


class InputError(ValueError):
    pass


class MissingCommand(InputError):
    pass


class CommandError(Exception):
    def __init__(self, message, *, exit_code=1):
        super().__init__(message)
        self.exit_code = exit_code


def default_wrapper(callable):
    return callable()


class DefinitionError(ValueError):
    pass


class ArgumentCounts:
    "Accepted counts, followed by deltas from each successive maximum."
    def __init__(self, argument_counts=(0,), var_positional_argument_counts=()):
        self.argument_counts = frozenset(argument_counts)
        self.var_positional_argument_counts = frozenset(var_positional_argument_counts)

    def __contains__(self, count):
        if count in self.argument_counts:
            return True
        if not self.var_positional_argument_counts:
            return False
        offset = count - max(self.argument_counts)
        period = max(self.var_positional_argument_counts)
        return (offset > 0
                and (offset - 1) % period + 1 in self.var_positional_argument_counts)


class ConfigSection:
    "A dictionary and the keys read by calls sharing that section."
    def __init__(self, values=MISSING, *, check_unknown=True, allow_scalar=False):
        self.values = values
        self.check_unknown = check_unknown
        self.used = set()
        self.children = {}
        self.scalar_used = False
        self.allow_scalar = allow_scalar

    def read(self, name):
        self.used.add(name)
        if self.values is MISSING:
            return MISSING
        if not isinstance(self.values, dict):
            raise InputError('expected a configuration dictionary')
        return self.values.get(name, MISSING)

    def enter(self, name):
        if name not in self.children:
            self.children[name] = ConfigSection(self.read(name))
        return self.children[name]

    def read_argument(self, name):
        if not self.allow_scalar or self.values is MISSING or isinstance(self.values, dict):
            return self.read(name)
        if self.scalar_used:
            raise InputError('multiple configured arguments require a dictionary')
        self.scalar_used = True
        return self.values

    def validate(self):
        "Check this section only; the mapper owns the selected-section traversal."
        if self.scalar_used:
            return
        if self.values is not MISSING:
            if not isinstance(self.values, dict):
                raise InputError('expected a configuration dictionary')
            unknown = self.values.keys() - self.used
            if self.check_unknown and unknown:
                raise InputError(f'unknown keys {sorted(unknown, key=repr)!r}')


class Argument:
    "A named input requested by a handler during mapping."
    def __init__(self, name, configured):
        self.name = name
        self.configured = configured


def repeated(name):
    return isinstance(name, str) and name.startswith('*')


class Option:
    "Fresh receiver per occurrence; the surviving receiver produces the value."
    def option(self, *args, **kwargs):
        raise NotImplementedError

    def __call__(self):
        raise NotImplementedError


class MultiOption(Option):
    "One receiver per owning call and destination, not per occurrence."


class Executor:
    "The outer era context owns its boundary; nested build contexts do not."
    context_depth = 0
    era_exit = None

    def __enter__(self):
        self.context_depth += 1
        return self

    def __exit__(self, exception_type, exception, traceback):
        self.context_depth -= 1
        if not self.context_depth and self.era_exit is not None:
            finish = self.era_exit
            self.era_exit = None
            finish(exception)
        return False


class Discovery(Executor):
    "Visit declarations without reading input or constructing user objects."
    def __init__(self, root=None, path=(), repeat_scope=()):
        self.root = root if root is not None else self
        self.path = path
        self.repeat_scope = repeat_scope
        self.repeated = False
        self.takes_input = False
        self.section = None
        self.config_keys = set()
        self.parameter_count = 0
        self.requires_input = False
        self.absorbs = False
        self.pending_optional_parameters = set()
        self.fixed_argument_slots = 0
        self.repeated_argument_slots = 0
        if root is None:
            self.options = {}
            self.repeat_paths = {}
            self.active = set()
            self.completion_trial_limit = 0
            self.promoted_parameters = set()
            self.option_descriptions = []
            self.option_argument_counts = {}

    def visit(self, handler):
        if handler in self.root.active:
            raise DefinitionError('recursive handler cycle')
        self.root.active.add(handler)
        try:
            return handler(self)
        finally:
            self.root.active.remove(handler)

    def derive_argument_counts(self, handler):
        "Measure one finite beginning and one full period with the allocator."
        def accepts(count):
            return Mapper.accepts_argument_count(
                handler, count, path=self.path, options=self.root.options,
                promoted_parameters=self.root.promoted_parameters)

        boundary = self.fixed_argument_slots
        period = self.repeated_argument_slots
        accepted = [accepts(n) for n in range(boundary + 2 * period + 1)]
        if period:
            # A zero-instance optional converter can leave a positional gap at
            # the boundary. Anchor at an accepted count, not an absent call.
            boundary = next(n for n in range(boundary, boundary + period + 1)
                            if accepted[n])
        self.argument_counts = frozenset(n for n in range(boundary + 1) if accepted[n])
        self.var_positional_argument_counts = frozenset(
            n for n in range(1, period + 1) if accepted[boundary + n])
        if self.root is self:
            for description, option_handler in self.option_descriptions:
                description.derive_argument_counts(option_handler)
                counts = self.option_argument_counts[description.path]
                counts.argument_counts = description.argument_counts
                counts.var_positional_argument_counts = description.var_positional_argument_counts
            self.option_descriptions.clear()

    def build(self, function, section=None):
        self.section = section
        return self

    def instantiate(self, cls):
        if not issubclass(cls, Option):
            raise DefinitionError('instantiate requires an Option subclass')
        return Option()  # A non-executing stand-in, not an uninitialized user object.

    def __call__(self):
        return MISSING

    def argument(self, name, config_name=None):
        self.takes_input = True
        self.config_keys.add(name if config_name is None else config_name)
        return RAW

    def positional(self, name, handler, *, required=True):
        if name is None:
            name = self.parameter_count
        self.parameter_count += 1
        path = self.path + (name,)
        if repeated(name):
            paths = self.root.repeat_paths.setdefault(self.repeat_scope, [])
            if any(path[:len(p)] != p for p in paths):
                raise DefinitionError('sibling repetitions are not allowed')
            paths.append(path)
        if callable(handler):
            child = Discovery(self.root, path, self.repeat_scope)
            child.visit(handler)
            if repeated(name):
                self.config_keys.add(name.lstrip('*'))
            elif child.section is not None:
                self.config_keys.add(child.section)
            else:
                self.config_keys.update(child.config_keys)
            self.takes_input |= child.takes_input
            requires_input = child.requires_input
            absorbs = child.absorbs
            pending = child.pending_optional_parameters
            fixed_slots = child.fixed_argument_slots
            repeated_slots = child.repeated_argument_slots
        else:
            if handler is None:
                self.config_keys.add(name.lstrip('*') if repeated(name) else name)
            self.takes_input = True
            requires_input = True
            absorbs = False
            pending = set()
            fixed_slots = 1
            repeated_slots = 0
            if self.root.repeat_paths.get(self.repeat_scope) and not repeated(name):
                # Include fixed slots inside repeated converters too: their
                # own suffixes can change the cursor's eventual destination.
                self.root.completion_trial_limit += 1
        if repeated(name):
            if not absorbs:
                if not fixed_slots:
                    raise DefinitionError('repeated converter consumes no input')
                repeated_slots, fixed_slots = fixed_slots, 0
            self.fixed_argument_slots += fixed_slots
            self.repeated_argument_slots = repeated_slots
            self.absorbs = True
            self.pending_optional_parameters.clear()
            return
        self.fixed_argument_slots += fixed_slots
        if repeated_slots:
            self.repeated_argument_slots = repeated_slots
        if required and requires_input:
            self.requires_input = True
            if not self.absorbs:
                self.root.promoted_parameters.update(self.pending_optional_parameters)
                self.pending_optional_parameters.clear()
        if absorbs:
            # A later operand reserves from the end; it does not force the
            # absorbing converter's optional arguments or repetition to fill.
            self.absorbs = True
            self.pending_optional_parameters.clear()
        elif not self.absorbs:
            self.pending_optional_parameters.update(pending)
            if not required:
                self.pending_optional_parameters.add(path)

    def option(self, name, spellings, handler, *, required=False):
        path = self.path + (name,)
        for spelling in spellings:
            if not (isinstance(spelling, str) and spelling.startswith('-')
                    and ((len(spelling) == 2 and spelling[1] in
                          'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789')
                         or (len(spelling) >= 4 and spelling.startswith('--')))):
                raise DefinitionError(f'{spelling!r} is not a legal option string')
            if spelling in self.root.options:
                raise DefinitionError(f'duplicate option {spelling}')
            self.root.options[spelling] = None
        child = Discovery(self.root, path, path)
        child.visit(handler)
        self.root.option_descriptions.append((child, handler))
        counts = ArgumentCounts()
        self.root.option_argument_counts[path] = counts
        config_keys = ((child.section,) if child.section is not None
                       else tuple(child.config_keys) or (name,))
        self.config_keys.update(config_keys)
        declaration = self.path, name, handler, child.takes_input, config_keys, counts
        for spelling in spellings:
            self.root.options[spelling] = declaration

    def var_positional(self):
        if self.repeated:
            return False
        self.repeated = True
        return True


class CLI(Executor):
    "One actual call, with input assignments prepared by its Mapper."
    def __init__(self, handler, root=None, parent=None, *, optional=False, oparg=False):
        self.handler = handler
        self.root = root if root is not None else self
        self.parent = parent
        self.command_call = False
        self.optional = optional
        self.oparg = oparg
        self.active = False
        self.end = None
        self.function = None
        self.args = []
        self.kwargs = {}
        self.parameters = {}
        self.parameter_iterator = None
        self.current_parameter = None
        self.options = {}
        self.input_names = {}
        self.required = set()
        self.result = MISSING
        self.running = False
        self.repeat_finished = False
        self.option_type = None
        self.option_object = None
        self.option_from_argv = False
        self.multi_options = {}
        self.final_value = MISSING
        self.configured = {}
        self.literal_value = MISSING
        self.leaf_name = None
        self.omitted_positional = False

    def activate(self, position=None):
        call = self
        while call is not None:
            call.active = True
            if position is not None and (call.end is None or position > call.end):
                call.end = position
            call = call.parent

    def enabled(self):
        call = self
        while call is not None:
            if call.optional and not call.active:
                return False
            call = call.parent
        return True

    def requires_positional(self, name):
        if name not in self.required:
            return False
        call = self
        while call is not None:
            if call.optional:
                return False
            call = call.parent
        return True

    def run(self):
        if self.result is MISSING:
            if self.running:
                raise DefinitionError('recursive execution of a prepared call')
            self.running = True
            try:
                self.result = self.handler(self)
                if self.function is None and self.literal_value is not MISSING:
                    if not isinstance(self.result, bool) or not isinstance(self.literal_value, bool):
                        raise InputError('configured flag requires a boolean')
                    self.result = self.literal_value
            finally:
                self.running = False
        return self.result

    def build(self, function, section=None):
        self.function = function.option if isinstance(function, Option) else function
        self.parameter_iterator = iter(self.parameters.items())
        self.advance_parameter()
        return self

    def instantiate(self, cls):
        return self.option_object

    @staticmethod
    def construct_option(cls):
        return cls()

    def call_function(self):
        return self.function(*self.args, **self.kwargs)

    def finalize(self):
        "Only the surviving occurrence is asked for its final value."
        if self.final_value is MISSING:
            receiver = self.run()
            try:
                self.final_value = receiver() if self.option_type is not None else receiver
            except (InputError, DefinitionError):
                raise
            except (ValueError, TypeError) as error:
                raise InputError(str(error)) from None
        return self.final_value

    def option(self, name, spellings, handler, *, required=False):
        # Occurrences are encountered through input, not declaration order.
        pass

    def validate_required_options(self, requirements):
        if not self.enabled():
            return
        for name, spellings in requirements.items():
            if name not in self.options:
                raise InputError('missing option ' + ' or '.join(spellings))

    def advance_parameter(self):
        self.current_parameter = next(self.parameter_iterator, None)

    def argument(self, name, config_name=None):
        parameter, child = self.current_parameter
        if repeated(parameter):
            if self.configured.get(parameter):
                return self.configured[parameter][0]
            position = child[0]
            self.root.execute_through(position)
            return self.root.text(position)
        if isinstance(child, CLI):
            raise InputError(f'missing argument {name}')
        if child is MISSING:
            if parameter in self.configured:
                return self.configured[parameter]
            return MISSING
        position = child
        self.root.execute_through(position)
        if self.root.entry(position) != (self, parameter):
            raise DefinitionError('prepared argument destination disagrees with handler')
        return self.root.text(position)

    def positional(self, name, handler, *, required=True):
        actual_name, child = self.current_parameter
        if name is None:
            name = actual_name
        if actual_name != name:
            raise DefinitionError(f'expected parameter {actual_name}, got {name}')
        if repeated(name):
            if self.omitted_positional:
                raise InputError(f'unfilled positional gap before {name}')
            configured = self.configured.get(name)
            if configured:
                prepared = configured.popleft()
                self.args.append(prepared.run() if callable(handler) else prepared)
                return
            prepared = child.popleft()
            if not callable(handler):
                self.root.execute_through(prepared)
                if self.root.entry(prepared) != (self, name):
                    raise DefinitionError('prepared repetition disagrees with handler')
                self.args.append(self.root.text(prepared))
            else:
                self.args.append(prepared.run())
            return
        if not isinstance(child, CLI):
            if child is MISSING and name not in self.configured:
                if required:
                    raise InputError(f'missing argument {self.input_names.get(name, name)}')
                self.advance_parameter()
                self.omitted_positional = True
                return
            value = self.argument(name) if handler is None else handler
        elif required or child.active:
            value = child.run()
        else:
            self.advance_parameter()
            self.omitted_positional = True
            return
        if self.omitted_positional:
            raise InputError(f'unfilled positional gap before {name}')
        self.advance_parameter()
        self.args.append(value)

    def var_positional(self):
        if self.repeat_finished:
            return False
        name, children = self.current_parameter
        if not repeated(name):
            raise DefinitionError('handler requested a repetition at the wrong parameter')
        if self.configured.get(name) or children:
            return True
        self.advance_parameter()
        self.repeat_finished = True
        return False

    def __call__(self):
        # A converter may own options occurring after its positional operands.
        # Complete those occurrences before calling it; input playback later
        # encounters the same cached executors, never a second conversion.
        for name, occurrences in self.options.items():
            for occurrence in occurrences:
                occurrence.run()
            self.kwargs[name] = occurrences[-1].finalize()
        if self is self.root:
            self.execute_through((len(self.argv), 0))
        try:
            if (self.leaf_name in self.configured
                    and self.parameters[self.leaf_name] is MISSING):
                value = self.configured[self.leaf_name]
                expected = next((types for function, types in (
                    (int, (int,)), (float, (int, float)), (complex, (int, float, complex)))
                    if self.function is function), None)
                if expected is not None and (isinstance(value, bool) or not isinstance(value, expected)):
                    raise InputError(f'expected {self.function.__name__} in configuration')
                if self.function is bool and not isinstance(value, bool):
                    raise InputError('expected boolean in configuration')
                if self.function is str:
                    self.result = value
                    return value
            self.result = self.call_function()
            if self.option_type is not None:
                self.result = self.option_object
            return self.result
        except (InputError, DefinitionError):
            raise
        except (ValueError, TypeError) as error:
            if self.command_call:
                raise
            raise InputError(str(error)) from None

    def entries(self):
        for index, entry in enumerate(self.consumed):
            if isinstance(entry, dict):
                for offset, item in entry.items():
                    yield (index, offset), item
            else:
                yield (index, 0), entry

    def entry(self, position):
        index, offset = position
        return self.consumed[index][offset] if offset else self.consumed[index]

    def text(self, position):
        index, offset = position
        word = self.argv[index]
        return word[offset:] if offset else word

    def execute_through(self, position):
        while self.next_event is not None and self.next_event[0] <= position:
            _, entry = self.next_event
            self.next_event = next(self.playback, None)
            if isinstance(entry, CLI) and entry.root is self and not entry.running:
                entry.run()


class ArgumentCountCLI(CLI):
    "Check ordinary argument assembly without running application code."
    @staticmethod
    def construct_option(cls):
        return Option()

    def call_function(self):
        return None

    def finalize(self):
        return self.run()

    def validate_required_options(self, requirements):
        # This executor measures positional counts, independent of whether
        # the user has supplied the required keyword-only parameters.
        pass


class Mapper(Executor):
    "Prepare calls and linear destinations while the handlers execute."
    def __init__(self, handler, root=None, parent=None, path=(), *,
                 optional=False, oparg=False, collecting=True, options=None,
                 config=MISSING, promoted_parameters=(), call_type=CLI):
        self.root = root if root is not None else self
        self.path = path
        self.collecting = collecting
        self.layout = []
        self.repeated = False
        self.config = config if isinstance(config, ConfigSection) else ConfigSection(config)
        self.section = MISSING
        if root is not None:
            call_type = type(self.root.cli)
        self.cli = call_type(handler, self.root.cli if root is not None else None,
                       parent, optional=optional, oparg=oparg)
        self.cli.path = path
        if root is None:
            self.cursor_accepts_options = None
            self.cursor_scanner = None
            self.promoted_parameters = promoted_parameters
            self.option_lookup = {spelling: (self, declaration)
                                  for spelling, declaration in options.items()}
            self.pending_required_arguments = {}
            self.required_options = {}
            self.operands = []
            self.attached = MISSING
            self.source = self
            self.pending_config_options = deque()
            self.config_sections = set()

    @property
    def index(self):
        return self.source.offset

    @index.setter
    def index(self, value):
        self.source.offset = value

    def build(self, function, section=None):
        self.select_config(section)
        self.cli.function = function.option if isinstance(function, Option) else function
        return self

    def select_config(self, section):
        # Command discovery selects each era's section before its handler runs.
        # build() reuses that selection rather than descending a second time.
        if self.section is not MISSING:
            if self.section != section:
                raise DefinitionError('a call cannot select two configuration sections')
            return
        self.section = section
        if section is not None:
            self.config = self.config.enter(section)
            if self.config.values is not MISSING:
                self.cli.activate()
        self.root.config_sections.add(self.config)

    def instantiate(self, cls):
        self.cli.option_type = cls
        # An argv option first describes its inputs, then collects them as a
        # unit. That delay in collection must not delay constructing Option.
        if (self.root.partial or (not self.collecting and not self.cli.oparg)
                or issubclass(cls, MultiOption)):
            # MultiOption ownership is unknown until repeated operands are
            # allocated. finish() constructs the real, shared receiver.
            return Option()
        self.cli.option_object = self.cli.construct_option(cls)
        return self.cli.option_object

    def __call__(self):
        return self.cli

    def option(self, name, spellings, handler, *, required=False):
        if required:
            self.root.required_options.setdefault(self.cli, {})[name] = spellings
        if isinstance(self.config.values, dict) and self.config.values:
            config_keys = self.root.option_lookup[spellings[0]][1][4]
            self.root.pending_config_options.append((self.cli, name, handler, self.config, config_keys))

    def config_for(self, name):
        return self.config.read(name.lstrip('*') if isinstance(name, str) else name)

    def var_positional(self):
        if self.repeated:
            return False
        self.repeated = True
        return True

    def argument(self, name, config_name=None):
        key = name if config_name is None else config_name
        return Argument(name, self.config.read_argument(key))

    def positional(self, name, handler, *, required=True):
        if name is None:
            name = len(self.cli.parameters)
        if not self.root.mapping_only and self.path + (name,) in self.root.promoted_parameters:
            required = True
        if repeated(name):
            configured = handler.configured if isinstance(handler, Argument) else self.config_for(name)
            self.cli.input_names[name] = handler.name if isinstance(handler, Argument) else name.lstrip('*')
            children = deque()
            self.cli.parameters[name] = children
            self.layout.append((self.cli, name))
            self.cli.repeat_handler = handler if callable(handler) else None
            self.cli.repeat_path = self.path + (name,)
            self.cli.repeat_config = self.config
            if configured is not MISSING:
                if not isinstance(configured, (list, tuple)):
                    raise InputError(f'{name}: expected a list or tuple')
                self.cli.activate()
                prepared_config = self.cli.configured[name] = deque()
                if not callable(handler):
                    prepared_config.extend(configured)
                else:
                    for value in configured:
                        child = Mapper(handler, self.root, self.cli, self.cli.repeat_path,
                                       collecting=False, config=ConfigSection(value, allow_scalar=True))
                        handler(child)
                        prepared_config.append(child.cli)
            return
        if callable(handler):
            child = Mapper(handler, self.root, self.cli, self.path + (name,),
                           optional=not required, oparg=self.cli.oparg, collecting=self.collecting,
                           config=self.config)
            self.cli.parameters[name] = child.cli
            handler(child)
            self.layout.extend(child.layout)
            return
        if handler is None:
            handler = self.argument(name)
        if not isinstance(handler, Argument):
            raise DefinitionError('positional expects a handler, None, or argument()')
        if self.collecting:
            # Scan now; allocation assigns the collected operands afterwards.
            self.root.operand()
        configured = handler.configured
        self.cli.input_names[name] = handler.name
        self.cli.leaf_name = name
        if configured is not MISSING:
            self.cli.configured[name] = configured
            self.cli.activate()
        destination = self.cli, name
        self.cli.parameters[name] = MISSING
        if required:
            self.cli.required.add(name)
            if configured is MISSING:
                self.root.pending_required_arguments[destination] = None
        self.layout.append(destination)

    def map(self, argv, *, partial=False, mapping_only=False):
        self.partial = partial
        self.mapping_only = mapping_only
        self.argv = self.cli.argv = tuple(argv)
        self.consumed = self.cli.consumed = [None] * len(self.argv)
        self.index = 0
        self.dashes = True
        self.cli.handler(self)
        while self.operand() is not MISSING:
            pass
        self.allocate(self.layout, self.operands)
        self.finish(partial=partial)
        self.validate_config()
        return self.cli

    @classmethod
    def accepts_argument_count(cls, handler, count, *, path=(), options,
                               promoted_parameters=()):
        "Validate plain operands without constructing or calling user objects."
        mapper = cls(handler, path=path, options=options,
                     promoted_parameters=promoted_parameters, call_type=ArgumentCountCLI)
        try:
            call = mapper.map(('argument',) * count)
            call.run()
        except InputError:
            return False
        return True

    def finish(self, *, partial=False):
        "Attach occurrences after every era has finished scanning shared input."
        for position, entry in self.cli.entries():
            if isinstance(entry, CLI) and entry.root is self.cli:
                owner = self.owner(entry.owner_path, position)
                entry.parent = owner
                owner.options.setdefault(entry.option_name, []).append(entry)
                owner.activate()
                if not partial:
                    self.construct_shared_option(owner, entry)
        while self.pending_config_options:
            owner, name, handler, value, config_keys = self.pending_config_options.popleft()
            if name in owner.options:
                # The occurrence replaces its entire config input, not merely
                # the leaves supplied on argv. Recognize those keys without
                # reading inside or validating the discarded subtree.
                for key in config_keys:
                    value.read(key)
                continue
            child = Mapper(handler, self, owner, owner.path + (name,),
                           optional=True, collecting=False, config=value)
            child.cli.option_name = name
            handler(child)
            if child.cli.function is None:
                configured = value.read(name)
                if configured is MISSING:
                    continue
                child.cli.literal_value = configured
                child.cli.activate()
            if not child.cli.active:
                continue
            owner.options[name] = [child.cli]
            owner.activate()
            if not partial:
                self.construct_shared_option(owner, child.cli)
        self.check_required_arguments(partial=partial)
        if not partial:
            for call, requirements in self.required_options.items():
                call.validate_required_options(requirements)
        self.cli.playback = iter(self.cli.entries())
        self.cli.next_event = next(self.cli.playback, None)
        return self.cli

    def validate_config(self):
        for section in self.config_sections:
            section.validate()

    def check_required_arguments(self, *, partial):
        cursor = next(((index, 0) for index, word in enumerate(self.argv)
                       if word is COMPLETION_WORD), None) if partial else None
        for call, name in self.pending_required_arguments:
            if not call.enabled():
                continue
            if partial:
                # Completion may stop inside an unfinished repeated instance,
                # but cannot leave one unfinished BEFORE the cursor. Later
                # words cannot fill that hole without changing the allocation.
                instance = call
                while instance is not None:
                    if instance.path and repeated(instance.path[-1]):
                        break
                    instance = instance.parent
                if (cursor is None or instance is None or instance.end is None
                        or instance.end >= cursor):
                    continue
            raise InputError(f'missing argument {call.input_names[name]}')

    def construct_shared_option(self, owner, occurrence):
        if occurrence.option_type is not None and occurrence.option_object is None:
            name = occurrence.option_name
            if name not in owner.multi_options:
                owner.multi_options[name] = occurrence.construct_option(occurrence.option_type)
            occurrence.option_object = owner.multi_options[name]

    def assign(self, position, destination):
        index, offset = position
        if offset:
            self.consumed[index][offset] = destination
        else:
            self.consumed[index] = destination
        call, name = destination
        if not repeated(name):
            call.parameters[name] = position
        self.pending_required_arguments.pop(destination, None)
        call.activate(position)

    def is_option(self, word):
        "Use the same dash-digit decision for operands and optional opargs."
        if not word.startswith('-') or word in ('-', '--'):
            return False
        if not word.startswith('--') and (word[1].isdigit() or word[1] == '.'):
            for letter in word[1:]:
                declaration = self.option_lookup.get('-' + letter)
                if declaration is None:
                    try:
                        float(word)
                    except ValueError:
                        return True
                    return False
                if declaration[1][3]:
                    return True         # the rest is an attached oparg
            return True
        return True

    def oparg_boundary(self):
        if self.attached is not MISSING or self.index == len(self.argv):
            return False
        word = self.argv[self.index]
        return self.dashes and (word == '--' or self.is_option(word))

    def literal(self, required=True):
        if self.attached is not MISSING:
            position = self.attached
            self.attached = MISSING
            return position
        if self.index == len(self.argv):
            return MISSING
        if not required and self.oparg_boundary():
            return MISSING
        position = self.index, 0
        self.index += 1
        return position

    def operand(self):
        command = getattr(self, 'command_mapper', None)
        if command is None:
            return self.scan_operand()
        if command.root.scan_error is not None:
            return MISSING
        try:
            return self.scan_operand()
        except InputError as error:
            command.root.retain_scan_error(error)
            return MISSING

    def scan_operand(self):
        while self.index < len(self.argv):
            index = self.index
            word = self.argv[index]
            self.index += 1
            if self.dashes and word == '--':
                self.consumed[index] = '--'
                self.dashes = False
                continue
            if self.dashes and self.is_option(word):
                if word in self.option_lookup:
                    self.scan_option(word, (index, 0))
                elif word.startswith('--') and '=' in word:
                    spelling, _, value = word.partition('=')
                    if spelling not in self.option_lookup:
                        raise InputError(f'unknown option {spelling}')
                    if not self.option_lookup[spelling][1][3]:
                        raise InputError(f'option {spelling} takes no oparg')
                    offset = len(spelling) + 1
                    self.consumed[index] = {2: None, offset: None}
                    self.attached = index, offset
                    self.scan_option(spelling, (index, 2))
                elif not word.startswith('--') and len(word) > 2:
                    self.consumed[index] = {}
                    for offset, letter in enumerate(word[1:], 1):
                        spelling = '-' + letter
                        if spelling not in self.option_lookup:
                            raise InputError(f'unknown option {spelling} in {word}')
                        position = index, offset
                        self.consumed[index][offset] = None
                        takes_input = self.option_lookup[spelling][1][3]
                        if takes_input and offset + 1 < len(word):
                            self.consumed[index][offset + 1] = None
                            self.attached = index, offset + 1
                        self.scan_option(spelling, position)
                        if takes_input:
                            break
                else:
                    raise InputError(f'unknown option {word}')
                continue
            position = index, 0
            if hasattr(self, 'command_mapper'):
                self.command_mapper.root.reach(self)
            if word is COMPLETION_WORD:
                self.cursor_accepts_options = True
                self.cursor_scanner = self
            self.operands.append(position)
            return position
        return MISSING

    def scan_option(self, spelling, position):
        target, declaration = self.option_lookup[spelling]
        if hasattr(target, 'command_mapper'):
            target.command_mapper.root.reach(target)
        path, name, handler, takes_input, config_keys, counts = declaration
        # An inherited option still belongs to its original era. Its input
        # is collected here, using the current command's dash state/options.
        occurrence = Mapper(handler, target, path=path + (name,), oparg=True,
                            collecting=False)
        occurrence.cli.owner_path = path
        occurrence.cli.option_name = name
        occurrence.cli.option_from_argv = True
        index, offset = position
        if offset:
            self.consumed[index][offset] = occurrence.cli
        else:
            self.consumed[index] = occurrence.cli
        handler(occurrence)
        # All option shapes use the same collection and allocation path.
        # A valid count is a boundary at which the next oparg is optional;
        # between valid counts, required opargs still consume dashes literally.
        operands = []
        maximum = None if counts.var_positional_argument_counts else max(counts.argument_counts)
        while maximum is None or len(operands) < maximum:
            required = len(operands) not in counts
            operand = self.literal(required=required)
            if operand is MISSING:
                break
            if self.argv[operand[0]] is COMPLETION_WORD:
                # An inherited option belongs to target, not this scanner's era.
                target.cursor_accepts_options = not required
                target.cursor_scanner = self
            operands.append(operand)
        target.allocate(occurrence.layout, operands)
        # A flag explicitly present on argv wins over its configured value.
        occurrence.cli.literal_value = MISSING

    def allocate(self, layout, operands):
        repeat = next((i for i, (_, name) in enumerate(layout) if repeated(name)), None)
        if repeat is None:
            if len(operands) > len(layout):
                raise InputError(f'unexpected operand {self.cli.text(operands[len(layout)])!r}')
            for position, destination in zip(operands, layout):
                self.assign(position, destination)
            return
        for position, destination in zip(operands[:repeat], layout[:repeat]):
            self.assign(position, destination)
        remaining = operands[repeat:]
        suffix = layout[repeat + 1:]
        width = min(len(remaining), len(suffix))
        required = sum(call.requires_positional(name) for call, name in suffix)
        occupied = []
        for destination in suffix:
            call, name = destination
            mandatory = call.requires_positional(name)
            if mandatory or width - len(occupied) > required:
                occupied.append(destination)
            required -= mandatory
        for position, destination in zip(remaining[len(remaining) - width:], occupied):
            self.assign(position, destination)
        middle = remaining[:len(remaining) - width]
        owner, name = layout[repeat]
        prepared = owner.parameters[name]
        if owner.repeat_handler is None:
            for position in middle:
                self.assign(position, (owner, name))
                prepared.append(position)
            return
        while middle:
            handler = owner.repeat_handler
            child = Mapper(handler, self, owner, owner.repeat_path, collecting=False,
                           oparg=owner.oparg,
                           config=owner.repeat_config)
            handler(child)
            nested = any(repeated(n) for _, n in child.layout)
            width = len(middle) if nested else min(len(middle), len(child.layout))
            if not width:
                raise DefinitionError('repeated converter consumes no input')
            self.allocate(child.layout, middle[:width])
            prepared.append(child.cli)
            middle = middle[width:]

    def owner(self, path, position):
        # Ownership is resolved during mapping, before execution consumes the
        # repeated parameters. Use those prepared calls, not a second child index.
        call = self.cli
        for name in path:
            if repeated(name):
                instances = call.parameters[name]
                if not instances:
                    raise InputError(f'{name}: option requires an instance')
                call = next((child for child in instances if position <= child.end), instances[-1])
            elif isinstance(call.parameters.get(name), CLI):
                call = call.parameters[name]
            else:
                occurrences = call.options.get(name, ())
                if not occurrences or not occurrences[-1].option_from_argv:
                    raise InputError(f'specify {name} before its sub-options on this instance')
                call = occurrences[-1]
        return call

    def is_oparg(self, position):
        owner, _ = self.cli.entry(position)
        return owner.oparg

    def completion(self, position, prefix):
        owner, name = self.cli.entry(position)
        scanner = self.cursor_scanner
        in_option = not self.cursor_accepts_options
        values = {}
        self.completion_names = {}
        if in_option or not (scanner.dashes and (prefix == '--' or scanner.is_option(prefix))):
            path = owner.path + (name,)
            converter = str
            if name == owner.leaf_name and owner.function in (str, int, float, complex, bool):
                path = owner.path
                converter = owner.function
            values[path] = converter
            self.completion_names[path] = owner.input_names[name]
        options = () if in_option else scanner.available_options(position, prefix)
        return values, options

    def available_options(self, position, prefix):
        if not self.dashes:
            return ()
        spellings = []
        for spelling, (target, declaration) in self.option_lookup.items():
            if not spelling.startswith(prefix):
                continue
            path = declaration[0]
            try:
                target.owner(path, position)
            except (InputError, KeyError):
                continue
            spellings.append(spelling)
        return tuple(spellings)


class Program:
    "Discover a declaration once; each input gets fresh Mapper/CLI executors."
    def __init__(self, handler):
        self.handler = handler
        discovery = Discovery()
        discovery.visit(handler)
        discovery.derive_argument_counts(handler)
        self.options = discovery.options
        self.argument_counts = discovery.argument_counts
        self.var_positional_argument_counts = discovery.var_positional_argument_counts
        self.option_argument_counts = discovery.option_argument_counts
        self.promoted_parameters = discovery.promoted_parameters
        self.completion_trial_limit = discovery.completion_trial_limit

    def prepare(self, argv, *, config=MISSING):
        return Mapper(self.handler, options=self.options, config=config,
                      promoted_parameters=self.promoted_parameters).map(argv)

    def run(self, argv, *, config=MISSING):
        return self.prepare(argv, config=config).run()

    def from_mapping(self, config):
        return Mapper(self.handler, options=self.options, config=config).map([], mapping_only=True)

    def usage(self):
        executor = Usage(promoted_parameters=self.promoted_parameters)
        self.handler(executor)
        return ' '.join(executor.parts)

    def complete(self, argv, prefix='', *, config=MISSING):
        "argv contains complete words; prefix is the unfinished next word."
        return Completion(self, prefix, config).complete(argv)


class Completion:
    "Try possible continuations and combine the real mapper's answers."
    def __init__(self, program, prefix, config):
        self.program = program
        self.prefix = prefix
        self.config = config
        self.result = {'values': {}, 'names': {}, 'options': ()}
        self.allow_options = False

    def map(self, argv):
        program = self.program
        mapper = Mapper(program.handler, options=program.options, config=self.config,
                        promoted_parameters=program.promoted_parameters)
        mapper.map(argv, partial=True)
        return mapper

    def add_options(self, options):
        self.result['options'] = tuple(dict.fromkeys((*self.result['options'], *options)))

    def collect(self, mapper, position):
        "Return true when more future operands cannot add destinations."
        candidates, available = mapper.completion(position, self.prefix)
        self.result['values'].update(candidates)
        self.result['names'].update(mapper.completion_names)
        # A longer continuation can create a repeated instance owning options.
        self.add_options(available)
        self.allow_options |= mapper.cursor_accepts_options
        return False

    def trailing_options(self, mapper, position):
        return mapper.available_options(position, self.prefix)

    def complete(self, argv):
        argv = tuple(argv)
        position = len(argv), 0
        found = False
        problem = None
        for future_count in range(self.program.completion_trial_limit + 1):
            trial = argv + (COMPLETION_WORD,) + ('future',) * future_count
            try:
                mapper = self.map(trial)
            except InputError as error:
                if problem is None:
                    problem = error
                # Zero-positional handlers cannot accept a hypothetical operand,
                # but their options are still useful completion candidates.
                if not future_count:
                    try:
                        mapper = self.map(argv)
                    except InputError as error:
                        problem = error
                        continue
                    found = True
                    self.add_options(self.trailing_options(mapper, position))
                continue
            found = True
            if self.collect(mapper, position):
                break
        if self.allow_options:
            # A hypothetical operand can create a new repeated instance. Also
            # consider options trailing the existing last instance, without it.
            try:
                mapper = self.map(argv)
            except InputError:
                pass
            else:
                self.add_options(self.trailing_options(mapper, position))
        if not found and problem is not None:
            raise problem
        return self.result


class Usage(Executor):
    "Handlers describe usage directly; no input or user conversion is needed."
    def __init__(self, path=(), promoted_parameters=()):
        self.parts = []
        self.repeated = False
        self.path = path
        self.promoted_parameters = promoted_parameters
        self.parameter_count = 0

    def build(self, function, section=None):
        return self

    def instantiate(self, cls):
        return Option()

    def __call__(self):
        return ' '.join(self.parts)

    def argument(self, name, config_name=None):
        return name

    def positional(self, name, handler, *, required=True):
        if name is None:
            name = self.parameter_count
        self.parameter_count += 1
        path = self.path + (name,)
        required |= path in self.promoted_parameters
        if callable(handler):
            child = Usage(path, self.promoted_parameters)
            handler(child)
            text = ' '.join(child.parts)
        else:
            display = name.lstrip('*') if handler is None else handler
            text = '<' + display + '>'
        if repeated(name):
            text = '[' + text + ']...'
        elif not required:
            text = '[' + text + ']'
        self.parts.append(text)

    def option(self, name, spellings, handler, *, required=False):
        child = Usage(self.path + (name,), self.promoted_parameters)
        handler(child)
        text = ' '.join(('|'.join(spellings), *child.parts))
        self.parts.append(text if required else '[' + text + ']')

    def var_positional(self):
        if self.repeated:
            return False
        self.repeated = True
        return True


class EraSelection:
    "Run one era's inline handler with the supplied executor, without dispatch."
    def __init__(self, executor, index):
        self.executor = executor
        self.index = index

    def era(self, *, share=False, immediate=False):
        selected = self.index == 0
        self.index -= 1
        return self.executor if selected else None

    def command(self, name, handler):
        pass

    def default(self, handler):
        pass

    def dispatch(self, *, repeat=False):
        pass


class CommandDiscovery:
    "Visit command wrappers; retain declarations, not per-input call state."
    def __init__(self, handler, catalog, inherited=None, active=None):
        self.catalog = catalog
        self.active = set() if active is None else active
        self.inherited = {} if inherited is None else inherited
        self.eras = []
        self.commands = {}
        self.default_handler = None
        self.repeat = False
        if handler in self.active:
            raise DefinitionError('recursive command handler cycle')
        self.active.add(handler)
        try:
            handler(self)
            if self.default_handler is not None and not self.commands:
                raise DefinitionError('default command requires named commands')
            required_after = bool(self.commands and self.default_handler is None)
            for description, _, _ in reversed(self.eras):
                if required_after:
                    description.promoted_parameters.update(description.pending_optional_parameters)
                required_after |= description.requires_input
            for index, (description, _, _) in enumerate(self.eras):
                def era_handler(executor, index=index):
                    handler(EraSelection(executor, index))
                description.derive_argument_counts(era_handler)
            self.completion_trial_limit = max(
                (description.completion_trial_limit for description, _, _ in self.eras),
                default=0)
            preceding = self.eras if self.commands or self.default_handler is not None else self.eras[:-1]
            if any(description.var_positional_argument_counts for description, _, _ in preceding):
                raise DefinitionError('repeating precommands are not prototyped')
            available = dict(self.inherited)
            forwarded = dict(self.inherited)
            for description, share, immediate in self.eras:
                for spelling, declaration in description.options.items():
                    if spelling in available:
                        raise DefinitionError(f'duplicate option {spelling}')
                    available[spelling] = declaration
                    if share:
                        forwarded[spelling] = declaration
            self.catalog[handler] = self
            for child in (*self.commands.values(), self.default_handler):
                if child is not None:
                    description = CommandDiscovery(child, catalog, forwarded, self.active)
                    self.completion_trial_limit = max(self.completion_trial_limit,
                                                     description.completion_trial_limit)
        finally:
            self.active.remove(handler)

    def era(self, *, share=False, immediate=False):
        if self.commands or self.default_handler is not None:
            raise DefinitionError('declare eras before commands')
        description = Discovery()
        def finish(error):
            if error is not None:
                return
            self.eras.append((description, share, immediate))
        description.era_exit = finish
        return description

    def command(self, name, handler):
        if name in self.commands:
            raise DefinitionError(f'duplicate command {name}')
        self.commands[name] = handler

    def default(self, handler):
        if self.default_handler is not None:
            raise DefinitionError('duplicate default command')
        self.default_handler = handler

    def dispatch(self, *, repeat=False):
        self.repeat = repeat


class CommandMapper:
    "A command executor owns its eras; children share only the input record."
    def __init__(self, handler, catalog, root=None, inherited=None, *, config=MISSING,
                 wrapper=default_wrapper, path=(), parent=None, default=False):
        self.handler = handler
        self.path = path
        self.catalog = catalog
        self.root = self if root is None else root
        self.parent = parent
        self.default_call = default
        self.source = self if root is None or default else root
        if default:
            # Defaults receive the command path, not leftover user input.
            # Keep that small input local; staging/execution still belong to
            # the application root, exactly like a named command's calls.
            self.argv = path
            self.consumed = [None] * len(path)
            self.offset = 0
        self.repeat = catalog[handler].repeat
        self.commands = {}
        self.default_handler = None
        self.eras = []
        self.era_index = 0
        self.children = []
        self.config = ConfigSection(config, check_unknown=False) if root is None else root.config
        self.pending_era = None
        self.dispatched = False
        self.available = dict(inherited or {})
        self.forwarded = dict(self.available)
        self.cli = CommandCLI(handler, self.root.cli if root is not None else None)
        self.cli.path = path
        if root is None:
            self.cli.wrapper = wrapper
            self.staged = []
            self.validated_config_sections = set()
            self.ordered_eras = []
            self.rightmost_era = None
            self.scan_error = None
        for description, share, immediate in catalog[handler].eras:
            mapper = Mapper(None, options=description.options, config=self.config,
                            promoted_parameters=description.promoted_parameters)
            mapper.select_config(description.section)
            mapper.cli.mapped = False
            mapper.cli.command_call = True
            mapper.immediate = immediate
            mapper.command = self.cli
            mapper.command_mapper = self
            mapper.era_index = len(self.eras)
            mapper.order = len(self.root.ordered_eras)
            self.root.ordered_eras.append(mapper)
            self.cli.root.has_immediate |= immediate
            mapper.source = self.source
            self.available.update(mapper.option_lookup)
            if share:
                self.forwarded.update(mapper.option_lookup)
            self.eras.append(mapper)
            self.cli.eras.append(mapper.cli)
        for mapper in self.eras:
            mapper.option_lookup = self.available

    def reach(self, mapper):
        if self.rightmost_era is None or mapper.order > self.rightmost_era.order:
            self.rightmost_era = mapper

    def retain_scan_error(self, error):
        if self.scan_error is None:
            self.scan_error = self.rightmost_era, error

    def raise_scan_error(self, mapper=None):
        if self.scan_error is not None:
            owner, error = self.scan_error
            if mapper is None or owner is mapper:
                if owner is not None:
                    owner.command.contextualize(error)
                raise error

    def map(self, argv, *, partial=False, execute_immediate=False):
        self.argv = tuple(argv)
        self.consumed = [None] * len(self.argv)
        self.offset = 0
        self.partial = partial
        self.command_cursor = None
        self.pending_command = None
        try:
            self.scan()
            if self.scan_error is None and self.offset != len(self.argv):
                raise InputError(f'unexpected operand {self.argv[self.offset]!r}')
        except InputError as error:
            self.retain_scan_error(error)
        for index, mapper in enumerate(self.staged):
            try:
                mapper.finish(partial=partial)
            except InputError as error:
                mapper.command.contextualize(error)
                raise
            self.raise_scan_error(mapper)
            mapper.cli.mapped = True
            self.validate_config(mapper, remaining=self.staged[index + 1:])
            if execute_immediate and mapper.immediate:
                mapper.command.run_era(mapper.era_index)
        self.raise_scan_error()
        return self.cli

    def validate_config(self, mapper, *, remaining=()):
        try:
            for section in mapper.config_sections - self.validated_config_sections:
                # A shared section is complete only after its last reader has
                # attached configured options. Independent sections validate
                # with their own era, before an immediate handler executes.
                if any(section in later.config_sections for later in remaining):
                    continue
                section.validate()
                self.validated_config_sections.add(section)
        except InputError as error:
            mapper.command.contextualize(error)
            raise

    def scan(self):
        for mapper in self.eras:
            mapper.partial = self.root.partial
            mapper.mapping_only = False
            mapper.argv = mapper.cli.argv = self.source.argv
            mapper.consumed = mapper.cli.consumed = self.source.consumed
            mapper.dashes = True
        try:
            self.handler(self)
            if not self.dispatched:
                self.dispatch()
        except (InputError, CommandError) as error:
            self.cli.contextualize(error)
            raise

    def finish_era(self, *, remaining=False):
        mapper = self.pending_era
        if mapper is None:
            return
        self.pending_era = None
        if remaining:
            while mapper.operand() is not MISSING:
                pass
        mapper.allocate(mapper.layout, mapper.operands)

    def era(self, *, share=False, immediate=False):
        self.finish_era()
        mapper = self.eras[self.era_index]
        self.era_index += 1
        if self.era_index > 1:
            mapper.dashes = self.eras[self.era_index - 2].dashes
        self.root.staged.append(mapper)
        self.root.reach(mapper)
        self.pending_era = mapper
        return mapper

    def command(self, name, handler):
        self.commands[name] = handler

    def default(self, handler):
        self.default_handler = handler

    def dispatch(self, *, repeat=False):
        # After fixed precommand operands, scan options up to the command word.
        # An unbounded final era never reaches a command boundary.
        descriptions = self.catalog[self.handler].eras
        unbounded = bool(descriptions and descriptions[-1][0].var_positional_argument_counts)
        self.finish_era(remaining=unbounded)
        self.dispatched = True
        if self.root.scan_error is not None:
            return
        if self.default_call:
            # A default may accept all, some, or none of the path words.
            # Unused path words are not another command line to dispatch.
            return
        # A command without a precommand still needs this input-facing executor.
        scanner = self.eras[-1] if self.eras else Mapper(None, options={})
        if not self.eras:
            scanner.source = self.root
            scanner.argv = scanner.cli.argv = self.root.argv
            scanner.consumed = scanner.cli.consumed = self.root.consumed
            scanner.option_lookup = self.available
            scanner.dashes = True
        self.scanner = scanner
        while True:
            position = self.root.pending_command
            self.root.pending_command = None
            if position is None:
                position = scanner.operand()
                if position is not MISSING:
                    # It names a command, not another parameter in this era.
                    scanner.operands.pop()
            if position is MISSING:
                if self.root.scan_error is not None:
                    return
                if self.root.partial or self.children or not self.commands:
                    return
                if self.default_handler is None:
                    error = MissingCommand('no command specified')
                    self.cli.contextualize(error)
                    self.root.scan_error = None, error
                    return
                self.select(self.default_handler, self.path, default=True)
                return
            name = self.root.argv[position[0]]
            if name is COMPLETION_WORD:
                self.root.command_cursor = self
                self.root.consumed[position[0]] = ('command', None)
                return
            handler = self.commands.get(name) if not self.children or self.repeat else None
            if handler is None:
                required = self.commands and not self.children and self.default_handler is None
                if self.parent is not None and not required:
                    # Leave the word for the parent's dispatch loop. Options
                    # preceding it have already gone to this command's era.
                    # Do not tokenize it again: after --, even another --
                    # is a literal command word, not a fresh option marker.
                    self.root.pending_command = position
                    return
                error = InputError(f'unknown command {name!r}')
                self.cli.contextualize(error)
                self.root.scan_error = None, error
                return
            self.root.consumed[position[0]] = ('command', name)
            self.select(handler, self.path + (name,))
            if self.root.command_cursor is not None:
                return

    def select(self, handler, path, *, default=False):
        child = CommandMapper(handler, self.catalog, self.root, self.forwarded,
                              path=path, parent=self, default=default)
        self.children.append(child)
        self.cli.children.append(child.cli)
        if child.eras:
            self.root.reach(child.eras[0])
        # New command, new option-recognition state, even with shared options.
        child.scan()

    def command_candidates(self):
        "Deepest available set first; required descent cannot be bypassed."
        names = {}
        command = self
        while command is not None:
            if not command.children or command.repeat:
                names.update(dict.fromkeys(command.commands))
            if command.commands and not command.children and command.default_handler is None:
                break
            command = command.parent
        return names


class CommandCLI:
    "Execute each selected era inside the application's wrapper."
    def __init__(self, handler, root=None):
        self.handler = handler
        self.root = self if root is None else root
        self.eras = []
        self.era_index = 0
        self.children = []
        self.result = MISSING
        self.results = []
        self.has_immediate = False
        self.executing_immediate = False

    def contextualize(self, error):
        if not hasattr(error, 'command_path'):
            error.command_path = self.path
            error.command_handler = self.handler

    def run(self):
        if self.result is MISSING:
            self.run_immediate_eras()
            self.run_non_immediate_eras()
        return self.result

    def run_immediate_eras(self):
        if self.has_immediate:
            self.executing_immediate = True
            self.visit()

    def run_non_immediate_eras(self):
        self.executing_immediate = False
        self.visit()
        self.result = self.results
        return self.result

    def visit(self):
        self.era_index = 0
        self.dispatched = False
        self.handler(self)
        if not self.dispatched:
            self.dispatch()

    def era(self, *, share=False, immediate=False):
        executor = self.eras[self.era_index]
        self.era_index += 1
        if immediate != self.root.executing_immediate:
            return None
        if not executor.mapped:
            return None
        # Replay just this era inside the application wrapper. Returning None
        # skips its body in the outer traversal, so it executes exactly once.
        index = self.era_index - 1
        self.run_era(index)
        return None

    def run_era(self, index):
        executor = self.eras[index]
        def callable():
            self.handler(EraSelection(executor, index))
            return executor.result
        try:
            value = self.root.wrapper(callable)
        except (InputError, CommandError) as error:
            self.contextualize(error)
            raise
        self.root.results.append(value)

    def command(self, name, handler):
        pass

    def default(self, handler):
        pass

    def dispatch(self, *, repeat=False):
        self.dispatched = True
        for child in self.children:
            child.visit()


class CommandProgram:
    def __init__(self, handler, *, wrapper=default_wrapper):
        self.handler = handler
        self.wrapper = wrapper
        self.catalog = {}
        discovery = CommandDiscovery(handler, self.catalog)
        self.completion_trial_limit = discovery.completion_trial_limit

    def prepare(self, argv, *, config=MISSING):
        return CommandMapper(self.handler, self.catalog, config=config, wrapper=self.wrapper).map(argv)

    def run(self, argv, *, config=MISSING):
        mapper = CommandMapper(self.handler, self.catalog, config=config, wrapper=self.wrapper)
        mapper.map(argv, execute_immediate=True)
        return mapper.cli.run_non_immediate_eras()

    def usage(self):
        executor = CommandUsage(self.catalog)
        executor.visit(self.handler)
        return '\n'.join(executor.lines)

    def complete(self, argv, prefix='', *, config=MISSING):
        return CommandCompletion(self, prefix, config).complete(argv)


class CommandCompletion(Completion):
    "Locate the command or era at the cursor; reuse ordinary completion."
    def __init__(self, program, prefix, config):
        super().__init__(program, prefix, config)
        self.result['commands'] = ()

    def map(self, argv):
        mapper = CommandMapper(self.program.handler, self.program.catalog, config=self.config)
        mapper.map(argv, partial=True)
        return mapper

    def collect(self, mapper, position):
        cursor = mapper.command_cursor
        if cursor is not None:
            self.result['commands'] = tuple(name for name in cursor.command_candidates()
                                            if name.startswith(self.prefix))
            self.add_options(cursor.scanner.available_options(position, self.prefix))
            return True
        destination, _ = mapper.consumed[position[0]]
        era = next(era for era in mapper.staged if era.cli is destination.root)
        return super().collect(era, position)

    def trailing_options(self, mapper, position):
        current = mapper
        while current.children:
            current = current.children[-1]
        if current.eras:
            return current.eras[-1].available_options(position, self.prefix)
        return ()


class CommandUsage:
    "Visit every command branch using the same wrappers and converter handlers."
    def __init__(self, catalog, prefix=()):
        self.catalog = catalog
        self.parts = list(prefix)
        self.lines = []

    def visit(self, handler):
        self.descriptions = iter(self.catalog[handler].eras)
        handler(self)
        if not self.lines:
            self.lines.append(' '.join(self.parts))

    def era(self, *, share=False, immediate=False):
        description, _, _ = next(self.descriptions)
        executor = Usage(promoted_parameters=description.promoted_parameters)
        def finish(error):
            if error is not None:
                return
            self.parts.extend(executor.parts)
        executor.era_exit = finish
        return executor

    def command(self, name, handler):
        child = CommandUsage(self.catalog, (*self.parts, name))
        child.visit(handler)
        self.lines.extend(child.lines)

    def default(self, handler):
        child = CommandUsage(self.catalog, self.parts)
        child.visit(handler)
        self.lines.extend(line + ' (default)' for line in child.lines)

    def dispatch(self, *, repeat=False):
        pass


class Appeal:
    "Prototype application boundary; handler stands in for compiled declarations."
    def __init__(self, handler, *, name='tool', wrapper=default_wrapper):
        self.program = CommandProgram(handler, wrapper=wrapper)
        self.name = name
        self.templates = {
            'help': ('usage: {usage}\n\n{summary}\n\n{doc}\n\n'
                     '## Arguments\n{arguments}\n\n## Options\n{options}\n\n'
                     '## Commands\n{commands}\n\n## Topics\n{topics}\n'),
            'default': 'error: {error}\n\nusage: {usage}\n\n# Commands:\n{commands}\n',
            'usage': 'error: {error}\n\nusage: {usage}\n',
            'error': 'error: {error}\n',
        }

    def process(self, argv, *, config=MISSING):
        results = self.program.run(argv, config=config)
        return results[-1] if results else None

    def run(self, argv=None, *, config=MISSING):
        try:
            self.process(sys.argv[1:] if argv is None else argv, config=config)
        except SystemExit as error:
            if error.code is None:
                return 0
            if isinstance(error.code, int):
                return error.code
            print(error.code, file=sys.stderr)
            return 1
        except InputError as error:
            self.diagnostic('default' if isinstance(error, MissingCommand) else 'usage', error)
            return 2
        except CommandError as error:
            self.diagnostic('error', error)
            return error.exit_code
        return 0

    def main(self, argv=None, *, config=MISSING):
        raise SystemExit(self.run(argv, config=config))

    def usage(self, handler=None, path=()):
        handler = self.program.handler if handler is None else handler
        description = self.program.catalog[handler]
        parts = [self.name, *path]
        for index, (era, _, _) in enumerate(description.eras):
            executor = Usage(promoted_parameters=era.promoted_parameters)
            handler(EraSelection(executor, index))
            parts.extend(executor.parts)
        if description.commands:
            parts.append('<COMMAND>' if description.default_handler is None else '[<COMMAND>]')
        return ' '.join(parts)

    def diagnostic(self, template, error):
        text = self.render(template, error=error,
                           handler=getattr(error, 'command_handler', None),
                           path=getattr(error, 'command_path', ()))
        if text:
            print(text, file=sys.stderr)

    def render(self, template='help', *, error='', handler=None, path=()):
        from big import markdown
        from big.stylesheet import join_styles, strip_styles
        from big.text import wrap_words

        handler = self.program.handler if handler is None else handler
        description = self.program.catalog[handler]

        def commands():
            return [markdown.Paragraph([markdown.Text(name)])
                    for name in description.commands]

        # Handwritten handlers carry no help corpus yet. Keep the help layout
        # and its field vocabulary, without inventing descriptions from code.
        fields = {'error': lambda: str(error),
                  'usage': lambda: self.usage(handler, path),
                  'commands': commands,
                  'summary': lambda: '', 'doc': lambda: [],
                  'arguments': lambda: [], 'options': lambda: [], 'topics': lambda: []}
        document = template_document(self.templates[template], fields)
        if not document.blocks:
            return ''
        words = markdown.layout_document(markdown.split_styles_document(
            markdown.style_document(document)))
        return strip_styles(join_styles(wrap_words(words, raw=strip_styles))).rstrip()


def template_document(template, fields):
    "Parse presentation first; insert literal or structured data, never Markdown source."
    from string import Formatter
    from big import markdown

    formatter = Formatter()

    def pieces(text):
        try:
            result = list(formatter.parse(text))
        except ValueError as error:
            raise DefinitionError(f'invalid template: {error}') from None
        for _, name, spec, conversion in result:
            if name is not None and (name not in fields or spec or conversion):
                raise DefinitionError(f'invalid template field {name!r}')
        return result

    pieces(template)  # Validate even fields in Markdown attributes, not just Text.
    resolved = {}

    def value(name):
        if name not in resolved:
            resolved[name] = fields[name]()
        return resolved[name]

    def text_value(text):
        output = []
        for literal, name, _, _ in pieces(text):
            output.append(literal)
            if name is not None:
                replacement = value(name)
                if not isinstance(replacement, str):
                    raise DefinitionError(f'{{{name}}} must occupy its own paragraph')
                output.append(replacement)
        return ''.join(output)

    def substitute(node):
        if (isinstance(node, markdown.Paragraph) and len(node.children) == 1
                and isinstance(node.children[0], markdown.Text)):
            parts = pieces(node.children[0].text)
            if len(parts) == 1:
                literal, name, _, _ = parts[0]
                if not literal and name is not None:
                    replacement = value(name)
                    if isinstance(replacement, list):
                        return replacement
        if isinstance(node, markdown.Node):
            return type(node)(*(substitute(getattr(node, field)) for field in node._fields))
        if isinstance(node, list):
            output = []
            for child in node:
                replacement = substitute(child)
                output.extend(replacement if isinstance(replacement, list) else [replacement])
            return output
        if isinstance(node, str):
            return text_value(node)
        return node

    return substitute(markdown.parse(template))


def prepare(handler, argv):
    return Program(handler).prepare(argv)


def run(handler, argv):
    return prepare(handler, argv).run()


# Handwritten stand-ins for generated functions.
def scalar(converter, name, config_name=None):
    "Test-fixture shorthand for a generated, named leaf handler."
    def handler(e):
        with e.build(converter):
            e.positional(None, e.argument(name, config_name))
            return e()
    return handler


def pair_arguments(section):
    "Test-fixture shorthand for a generated section-specific pair handler."
    def handler(e):
        with e.build(int_float, section):
            e.positional('i', scalar(int, 'i'))
            e.positional('f', scalar(float, 'f'))
            return e()
    return handler


def handle_true(e):
    return True


def handle_int(e):
    with e.build(int):
        e.positional(None, e.argument('s'))
        return e()


def handle_float(e):
    with e.build(float):
        e.positional(None, e.argument('s'))
        return e()


def handle_string(e):
    with e.build(str):
        e.positional(None, e.argument('s'))
        return e()


def int_float(i: int, f: float):
    return i, f


def handle_int_float(e):
    with e.build(int_float):
        e.positional('i', scalar(int, 'i'))
        e.positional('f', scalar(float, 'f'))
        return e()


def cmd(a, b: int_float, c=None, *, verbose=False, number=0):
    return 'cmd', a, b, c, verbose, number


def handle_cmd(e):
    with e.build(cmd):
        e.option('verbose', ('--verbose', '-v'), handle_true)
        e.option('number', ('--number', '-n'), scalar(int, 'number'))
        e.positional('a', None)
        e.positional('b', pair_arguments('b'))
        e.positional('c', None, required=False)
        return e()


def sources(*paths):
    return paths


def handle_sources(e):
    with e.build(sources):
        while e.var_positional():
            e.positional('*paths', e.argument('paths'), required=False)
        return e()


def copy(src, destination, mode='normal'):
    return src, destination, mode


def handle_copy(e):
    with e.build(copy):
        e.positional('src', handle_sources)
        e.positional('destination', None)
        e.positional('mode', None, required=False)
        return e()


def word(s, *, bold=False):
    return s, bold


def handle_word(e):
    with e.build(word):
        e.option('bold', ('--bold', '-b'), handle_true)
        e.positional('s', None)
        return e()


def words(*words):
    return words


def handle_words(e):
    with e.build(words):
        while e.var_positional():
            e.positional('*words', handle_word, required=False)
        return e()


def global_settings(*, verbose=False):
    return 'globals', verbose


def handle_globals(e):
    with e.build(global_settings):
        e.option('verbose', ('--verbose', '-v'), handle_true)
        return e()


def commit(*, message=None):
    return 'commit', message


def handle_commit(e):
    with e.build(commit):
        e.option('message', ('--message', '-m'), scalar(str, 'message'))
        return e()


def command_commit(e):
    era = e.era()
    if era:
        with era:
            handle_commit(era)


def command_copy(e):
    era = e.era()
    if era:
        with era:
            handle_copy(era)


def command_words(e):
    era = e.era()
    if era:
        with era:
            handle_words(era)


def command_remote(e):
    e.command('commit', command_commit)
    e.default(command_commit)
    e.dispatch()


def command_tool(e):
    era = e.era(share=True)
    if era:
        with era:
            handle_globals(era)
    e.command('commit', command_commit)
    e.command('copy', command_copy)
    e.command('words', command_words)
    e.command('remote', command_remote)
    e.default(command_commit)
    e.dispatch()


class NamedInputsTests(unittest.TestCase):
    def test_collapsed_chain_has_no_intermediate_config_names(self):
        events = []
        def wrapped(inner):
            events.append(('wrapped', inner))
            return inner + 1
        def command(count):
            events.append(('command', count))
            return count
        def handle_integer(e):
            with e.build(int) as call:
                call.positional(None, call.argument('count'))
                return call()
        def handle_wrapped(e):
            with e.build(wrapped) as call:
                call.positional(None, handle_integer)
                return call()
        def handler(e):
            with e.build(command) as call:
                call.positional(None, handle_wrapped)
                return call()
        program = Program(handler)
        self.assertEqual(program.usage(), '<count>')
        result = program.complete([])
        self.assertEqual(list(result['names'].values()), ['count'])
        self.assertEqual(list(result['values'].values()), [int])
        call = program.prepare([], config={'count': 12})
        self.assertEqual(events, [])
        self.assertEqual(call.run(), 13)
        self.assertEqual(events, [('wrapped', 12), ('command', 13)])
        self.assertEqual(program.run(['20'], config={'count': 'bad'}), 21)
        with self.assertRaises(InputError):
            program.run([], config={'count': {'inner': 12}})
        with self.assertRaises(InputError):
            program.run([], config={'inner': 12})

    def test_options_keep_explicit_section_and_separate_config_name(self):
        def wrapped(inner, *, scale=1):
            return inner * scale
        def command(count):
            return count
        def handle_integer(e):
            with e.build(int) as call:
                call.positional(None, call.argument('count', 'inner'))
                return call()
        def handle_scale(e):
            with e.build(int) as call:
                call.positional(None, call.argument('scale'))
                return call()
        def handle_wrapped(e):
            with e.build(wrapped, 'count') as call:
                call.option('scale', ('--scale',), handle_scale)
                call.positional(None, handle_integer)
                return call()
        def handler(e):
            with e.build(command) as call:
                call.positional(None, handle_wrapped)
                return call()
        program = Program(handler)
        config = {'count': {'inner': 12, 'scale': 3}}
        self.assertEqual(program.run([], config=config), 36)
        self.assertEqual(program.run(['5', '--scale', '4'], config=config), 20)
        self.assertEqual(program.usage(), '[--scale <scale>] <count>')
        self.assertEqual(list(program.complete([], config=config)['names'].values()), ['count'])
        self.assertEqual(list(program.complete(['--scale'], config=config)['names'].values()), ['scale'])
        with self.assertRaises(InputError):
            program.run([], config={'count': 12})
        with self.assertRaises(InputError):
            program.run(['5'], config={'count': {'count': 12}})

    def test_branch_section_is_entered_explicitly(self):
        def point(x, y):
            return x, y
        def command(location):
            return location
        def handle_x(e):
            with e.build(int) as call:
                call.positional(None, call.argument('x'))
                return call()
        def handle_y(e):
            with e.build(int) as call:
                call.positional(None, call.argument('y'))
                return call()
        def handle_point(e):
            with e.build(point, 'point') as call:
                call.positional(None, handle_x)
                call.positional(None, handle_y)
                return call()
        def handler(e):
            with e.build(command) as call:
                call.positional(None, handle_point)
                return call()
        program = Program(handler)
        self.assertEqual(program.run([], config={'point': {'x': 10, 'y': 20}}), (10, 20))
        self.assertEqual(program.run(['30'], config={'point': {'y': 20}}), (30, 20))
        self.assertEqual(program.usage(), '<x> <y>')
        self.assertEqual(list(program.complete([])['names'].values()), ['x'])
        self.assertEqual(list(program.complete(['30'])['names'].values()), ['y'])
        with self.assertRaises(InputError):
            program.run([], config={'location': {'x': 10, 'y': 20}})

    def test_multiple_unnamed_direct_inputs_and_optional_omission(self):
        def command(a, b='default'):
            return a, b
        def handler(e):
            with e.build(command) as call:
                call.positional(None, call.argument('first'))
                call.positional(None, call.argument('second'), required=False)
                return call()
        program = Program(handler)
        self.assertEqual(program.run(['a']), ('a', 'default'))
        self.assertEqual(program.run(['a', 'b']), ('a', 'b'))
        self.assertEqual(program.run([], config={'first': 'a', 'second': 'b'}), ('a', 'b'))
        self.assertEqual(program.usage(), '<first> [<second>]')
        with self.assertRaises(InputError):
            program.run([], config={'second': 'b'})

    def test_duplicate_display_names_keep_distinct_destinations(self):
        def command(a, b):
            return a, b
        def handler(e):
            with e.build(command) as call:
                call.positional(None, scalar(int, 'value', 'a'))
                call.positional(None, scalar(float, 'value', 'b'))
                return call()
        program = Program(handler)
        self.assertEqual(program.run([], config={'a': 1, 'b': 2.5}), (1, 2.5))
        first, second = program.complete([]), program.complete(['1'])
        self.assertEqual(list(first['names'].values()), ['value'])
        self.assertEqual(list(second['names'].values()), ['value'])
        self.assertNotEqual(set(first['values']), set(second['values']))
        self.assertEqual(list(first['values'].values()), [int])
        self.assertEqual(list(second['values'].values()), [float])

    def test_oparg_name_and_config_override(self):
        def command(*, number=0):
            return number
        def handle_number(e):
            with e.build(int) as call:
                call.positional(None, call.argument('count', 'number'))
                return call()
        def handler(e):
            with e.build(command) as call:
                call.option('number', ('-n',), handle_number)
                return call()
        program = Program(handler)
        self.assertEqual(program.run([], config={'number': 4}), 4)
        self.assertEqual(program.run(['-n7'], config={'number': 4}), 7)
        self.assertEqual(program.usage(), '[-n <count>]')
        self.assertEqual(list(program.complete(['-n'])['names'].values()), ['count'])

    def test_repetition_uses_leaf_display_name_and_config_key(self):
        def word(s, *, bold=False):
            return s, bold
        def handle_word(e):
            with e.build(word) as call:
                call.option('bold', ('--bold',), handle_true)
                call.positional(None, call.argument('words', 's'))
                return call()
        def handler(e):
            with e.build(words) as call:
                while call.var_positional():
                    call.positional('*words', handle_word, required=False)
                return call()
        program = Program(handler)
        self.assertEqual(program.run(['a', '--bold', 'b']), (('a', False), ('b', True)))
        self.assertEqual(program.from_mapping({'words': [{'s': 'a', 'bold': True}]}).run(),
                         (('a', True),))
        self.assertIn('<words>', program.usage())
        self.assertEqual(list(program.complete(['a'])['names'].values()), ['words'])


class CommandTests(unittest.TestCase):
    def test_default_requires_named_commands(self):
        def fallback(e):
            pass
        def invalid(e):
            e.default(fallback)
            e.dispatch()
        def nested(e):
            e.command('group', invalid)
            e.dispatch()
        for handler in (invalid, nested):
            with self.assertRaisesRegex(DefinitionError, 'requires named commands'):
                CommandProgram(handler)
        def valid(e):
            e.default(fallback)
            e.command('go', fallback)
            e.dispatch()
        program = CommandProgram(valid)
        self.assertEqual(program.run([]), [])
        self.assertEqual(program.run(['go']), [])

    def test_same_handler_in_two_eras_needs_no_handler_registration(self):
        def command(e):
            era = e.era()
            if era:
                with era:
                    handle_string(era)
            era = e.era()
            if era:
                with era:
                    handle_string(era)
        program = CommandProgram(command)
        self.assertEqual(program.run(['first', 'second']), ['first', 'second'])
        self.assertEqual(program.usage(), '<s> <s>')
        self.assertEqual(program.complete(['first'])['values'], {(): str})

    def test_precommand_and_commands(self):
        program = CommandProgram(command_tool)
        self.assertEqual(program.run(['-v', 'commit', '-m', 'hello']),
                         [('globals', True), ('commit', 'hello')])
        self.assertEqual(program.run(['copy', 'A', 'B', 'C']),
                         [('globals', False), (('A',), 'B', 'C')])
        self.assertEqual(program.run(['words', 'a', '-b', 'b', 'c']),
                         [('globals', False), (('a', False), ('b', True), ('c', False))])

    def test_shared_options_early_and_late(self):
        program = CommandProgram(command_tool)
        for argv in (['-v', 'commit'], ['commit', '-v'], ['remote', '-v', 'commit'],
                     ['remote', 'commit', '-v']):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv), [('globals', True), ('commit', None)])

    def test_dashdash_resets_even_when_options_are_shared(self):
        program = CommandProgram(command_tool)
        self.assertEqual(program.run(['--', 'remote', '--', 'commit', '-v', '-m', '--']),
                         [('globals', True), ('commit', '--')])
        self.assertEqual(program.run(['--', 'words', '--', '--', '-b']),
                         [('globals', False), (('--', False), ('-b', False))])

    def test_defaults_and_unknown_commands(self):
        program = CommandProgram(command_tool)
        self.assertEqual(program.run([]), [('globals', False), ('commit', None)])
        self.assertEqual(program.run(['remote']), [('globals', False), ('commit', None)])
        for argv in (['typo'], ['remote', 'typo']):
            with self.assertRaisesRegex(InputError, 'unknown command'):
                program.run(argv)
        self.assertEqual(program.run(['commit', '-m', 'remote']),
                         [('globals', False), ('commit', 'remote')])

    def test_options_do_not_leak_without_sharing(self):
        def root(e):
            era = e.era()
            if era:
                with era:
                    handle_globals(era)
            e.command('commit', command_commit)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.run(['-v', 'commit']), [('globals', True), ('commit', None)])
        with self.assertRaisesRegex(InputError, 'unknown option'):
            program.run(['commit', '-v'])

    def test_same_spelling_in_distinct_commands(self):
        def leaf(e):
            era = e.era()
            if era:
                with era:
                    handle_globals(era)
        def root(e):
            era = e.era()
            if era:
                with era:
                    handle_globals(era)
            e.command('go', leaf)
            e.dispatch()
        self.assertEqual(CommandProgram(root).run(['go', '-v']),
                         [('globals', False), ('globals', True)])

    def test_early_later_precommand_option_and_literal_command_operand(self):
        def first(value):
            return 'first', value
        def first_handler(e):
            with e.build(first):
                e.positional('value', None)
                return e()
        def root(e):
            era = e.era()
            if era:
                with era:
                    first_handler(era)
            era = e.era()
            if era:
                with era:
                    handle_globals(era)
            e.command('commit', command_commit)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.run(['-v', 'commit', 'commit']),
                         [('first', 'commit'), ('globals', True), ('commit', None)])

    def test_shared_opargs_and_bundles(self):
        def pre(*, number=0, verbose=False):
            return number, verbose
        def handle_pre(e):
            with e.build(pre):
                e.option('number', ('-n',), scalar(int, 'number'))
                e.option('verbose', ('-v',), handle_true)
                return e()
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    handle_pre(era)
            e.command('commit', command_commit)
            e.dispatch()
        self.assertEqual(CommandProgram(root).run(['commit', '-vn12', '-mhello']),
                         [(12, True), ('commit', 'hello')])

    def test_prepare_has_one_input_record_and_no_user_calls(self):
        events = []
        def function(s):
            events.append(s)
            return s
        def handler(e):
            with e.build(function):
                e.positional('s', None)
                return e()
        def leaf(e):
            era = e.era()
            if era:
                with era:
                    handler(era)
        def root(e):
            era = e.era()
            if era:
                with era:
                    handler(era)
            e.command('go', leaf)
            e.dispatch()
        program = CommandProgram(root)
        call = program.prepare(['a', 'go', 'b'])
        self.assertEqual(events, [])
        self.assertIs(call.eras[0].consumed, call.children[0].eras[0].consumed)
        self.assertIs(call.eras[0].argv, call.children[0].eras[0].argv)
        self.assertEqual(call.run(), ['a', 'b'])
        self.assertEqual(call.run(), ['a', 'b'])
        self.assertEqual(events, ['a', 'b'])
        with self.assertRaises(InputError):
            program.run(['a', 'go'])
        self.assertEqual(events, ['a', 'b'])

    def test_command_definition_errors(self):
        def duplicate(e):
            e.command('go', command_commit)
            e.command('go', command_copy)
            e.dispatch()
        def recursive(e):
            e.command('go', recursive)
            e.dispatch()
        def collision(e):
            era = e.era(share=True)
            if era:
                with era:
                    handle_globals(era)
            e.command('go', same_options)
            e.dispatch()
        def same_options(e):
            era = e.era()
            if era:
                with era:
                    handle_globals(era)
        def variable(e):
            era = e.era()
            if era:
                with era:
                    handle_words(era)
            e.command('go', command_commit)
            e.dispatch()
        for handler in (duplicate, recursive, collision, variable):
            with self.subTest(handler=handler), self.assertRaises(DefinitionError):
                CommandProgram(handler)


class CommandConfigurationTests(unittest.TestCase):
    def test_validate_sections_after_all_configured_options_are_attached(self):
        events = []
        def settings(*, verbose=False):
            events.append(('settings', verbose))
        def commit(*, message=None):
            events.append(('commit', message))
        def child(e):
            era = e.era()
            if era:
                with era:
                    with era.build(commit, 'commit') as call:
                        call.option('message', ('--message',), scalar(str, 'message'))
                        call()
        def root(e):
            era = e.era()
            if era:
                with era:
                    with era.build(settings) as call:
                        call.option('verbose', ('--verbose',), handle_true)
                        call()
            # Sharing a selected section must also wait for every reader.
            era = e.era()
            if era:
                with era:
                    with era.build(settings, 'commit') as call:
                        call.option('verbose', ('--local-verbose',), handle_true)
                        call()
            e.command('commit', child)
            e.dispatch()
        program = CommandProgram(root)
        config = {'commit': {'message': 'hello', 'verbose': True},
                  'unselected': {'ignored': True}}
        checked = []
        original = ConfigSection.validate
        def validate(section):
            checked.append(section)
            return original(section)
        ConfigSection.validate = validate
        try:
            call = program.prepare(['commit'], config=config)
        finally:
            ConfigSection.validate = original
        self.assertEqual(events, [])
        self.assertEqual(len(checked), 2)
        self.assertEqual(len(set(checked)), 2)
        call.run()
        self.assertEqual(events, [('settings', False), ('settings', True), ('commit', 'hello')])
        events.clear()
        program.complete(['commit'], config=config)
        self.assertEqual(events, [])
        config['commit']['typo'] = 1
        with self.assertRaisesRegex(InputError, 'unknown keys.*typo'):
            program.prepare(['commit'], config=config)
        self.assertEqual(events, [])

    def test_immediate_config_validation_stays_local_on_preparation_failure(self):
        events = []
        def help(*, help=False):
            events.append('help')
            if help:
                raise SystemExit(0)
        def commit(*, message=None):
            events.append('commit')
        def child(e):
            era = e.era()
            if era:
                with era:
                    with era.build(commit, 'commit') as call:
                        call.option('message', ('--message',), scalar(str, 'message'))
                        call()
        def root(e):
            era = e.era(immediate=True, share=True)
            if era:
                with era:
                    with era.build(help) as call:
                        call.option('help', ('--help',), handle_true)
                        call()
            e.command('commit', child)
            e.dispatch()
        program = CommandProgram(root)
        for config in ({'commit': {'message': 'hello'}},
                       {'commit': {'typo': 'bad'}}, {'commit': None}):
            events.clear()
            with self.subTest(config=config), self.assertRaises(SystemExit):
                program.run(['--help', 'commit'], config=config)
            self.assertEqual(events, ['help'])
        events.clear()
        with self.assertRaises(InputError):
            program.run(['commit'], config={'commit': {'typo': 'bad'}})
        self.assertEqual(events, ['help'])

    @staticmethod
    def program(events):
        def settings(*, verbose=False):
            events.append('settings')
            return verbose
        def identity(*, number=0):
            events.append('identity')
            return number
        def copy(source, destination, *, overwrite=False):
            events.append('copy')
            return source, destination, overwrite
        def copy_command(e):
            era = e.era()
            if era:
                with era:
                    with era.build(copy, 'copy') as call:
                        call.option('overwrite', ('--overwrite',), handle_true)
                        call.positional('source', None)
                        call.positional('destination', None)
                        call()
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    with era.build(settings, 'settings') as call:
                        call.option('verbose', ('-v',), handle_true)
                        call()
            era = e.era(share=True)
            if era:
                with era:
                    with era.build(identity, 'identity') as call:
                        call.option('number', ('-n',), scalar(int, 'number'))
                        call()
            e.command('copy', copy_command)
            e.default(copy_command)
            e.dispatch()
        return CommandProgram(root)

    def test_sections_precommands_and_cli_precedence(self):
        events = []
        program = self.program(events)
        config = {'settings': {'verbose': True}, 'identity': {'number': 12},
                  'copy': {'destination': 'backup', 'overwrite': True},
                  'unused': {'anything': object()}}
        call = program.prepare(['copy', 'a'], config=config)
        self.assertEqual(events, [])
        self.assertEqual(call.run(), [True, 12, ('a', 'backup', True)])
        self.assertEqual(events, ['settings', 'identity', 'copy'])
        self.assertEqual(program.run(['copy', 'a', 'b', '-n3'], config=config),
                         [True, 3, ('a', 'b', True)])
        self.assertEqual(config['identity'], {'number': 12})
        self.assertEqual(config['copy']['destination'], 'backup')

    def test_missing_sections_and_explicit_false(self):
        program = self.program([])
        for config in (MISSING, {}, {'settings': {}, 'copy': {}}):
            self.assertEqual(program.run(['copy', 'a', 'b'], config=config),
                             [False, 0, ('a', 'b', False)])
        self.assertEqual(program.run(['copy', 'a', 'b', '-v', '--overwrite'],
                                    config={'settings': {'verbose': False},
                                            'copy': {'overwrite': False}}),
                         [True, 0, ('a', 'b', True)])

    def test_default_command_uses_its_section(self):
        self.assertEqual(self.program([]).run([], config={
            'copy': {'source': 'a', 'destination': 'b'}}),
            [False, 0, ('a', 'b', False)])

    def test_bad_selected_sections_fail(self):
        for config in (None, {'copy': None}, {'copy': {'typo': 1}},
                       {'identity': {'typo': 1}}):
            with self.subTest(config=config), self.assertRaises(InputError):
                self.program([]).run(['copy', 'a', 'b'], config=config)

    def test_completion_uses_config_without_converting_it(self):
        events = []
        program = self.program(events)
        config = {'identity': {'number': 'not an integer'},
                  'copy': {'destination': 'backup'}}
        self.assertEqual(program.complete(['copy', 'a'], config=config)['values'],
                         {('destination',): str})
        self.assertIn('copy', program.complete([], config=config)['commands'])
        self.assertIn('-n', program.complete(['copy', 'a', 'b'], config=config)['options'])
        program.usage()
        self.assertEqual(events, [])

    def test_later_precommand_option_uses_section_even_when_seen_early(self):
        def pair(a, b=0):
            return a, b
        def pair_handler(e):
            with e.build(pair, 'pair') as call:
                call.positional('a', scalar(int, 'a'))
                call.positional('b', scalar(int, 'b'), required=False)
                return call()
        def settings(*, pair=None):
            return pair
        def root(e):
            era = e.era()
            if era:
                with era:
                    handle_string(era)
            era = e.era()
            if era:
                with era:
                    with era.build(settings, 'settings') as call:
                        call.option('pair', ('--pair',), pair_handler)
                        call()
        program = CommandProgram(root)
        self.assertEqual(program.run(['--pair', '3', '4', 'prefix'],
                                    config={'settings': {'pair': {'b': 9}}}),
                         ['prefix', (3, 4)])
        self.assertEqual(program.run(['prefix', '--pair', '3'],
                                    config={'settings': {'pair': {'b': 9}}}),
                         ['prefix', (3, 0)])

    def test_build_section_in_single_program_and_nested_converter(self):
        def connection(host='localhost', *, timeout=1):
            return host, timeout
        def connection_handler(e):
            with e.build(connection, 'network') as call:
                call.option('timeout', ('--timeout',), scalar(int, 'timeout'))
                call.positional('host', None, required=False)
                return call()
        def command(conn=None):
            return conn
        def handler(e):
            with e.build(command, 'command') as call:
                call.positional('conn', connection_handler, required=False)
                return call()
        program = Program(handler)
        self.assertEqual(program.run([], config={'command': {
            'network': {'host': 'remote', 'timeout': 5}}}), ('remote', 5))
        self.assertIsNone(program.run([], config={'command': {}}))
        self.assertEqual(program.run(['remote'], config={}), ('remote', 1))

    def test_unselected_command_config_is_not_examined(self):
        def selected(e):
            era = e.era()
            if era:
                with era:
                    with era.build(copy, 'copy') as call:
                        call.positional('src', handle_sources)
                        call.positional('destination', None)
                        call.positional('mode', None, required=False)
                        call()
        def bad(e):
            era = e.era()
            if era:
                with era:
                    with era.build(str, 'bad') as call:
                        call.positional(None, call.argument('s'))
                        call()
        def root(e):
            e.command('copy', selected)
            e.command('bad', bad)
            e.dispatch()
        self.assertEqual(CommandProgram(root).run(['copy', 'a'], config={'bad': None}),
                         [((), 'a', 'normal')])

    def test_nested_section_paths_also_apply_to_cli_option_occurrences(self):
        def pair(a, b=0):
            return a, b
        def pair_handler(e):
            with e.build(pair, 'values') as call:
                call.positional('a', scalar(int, 'a'))
                call.positional('b', scalar(int, 'b'), required=False)
                return call()
        def connection(*, pair=None):
            return pair
        def connection_handler(e):
            with e.build(connection, 'network') as call:
                call.option('pair', ('--pair',), pair_handler)
                return call()
        def command(conn=None):
            return conn
        def handler(e):
            with e.build(command, 'command') as call:
                call.positional('conn', connection_handler, required=False)
                return call()
        config = {'command': {'network': {'values': {'a': 2, 'b': 9}}}}
        program = Program(handler)
        self.assertEqual(program.run([], config=config), (2, 9))
        self.assertEqual(program.run(['--pair', '3'], config=config), (3, 0))
        self.assertEqual(program.complete(['--pair'], config=config)['values'],
                         {('conn', 'pair', 'a'): int})

    def test_nested_commands_select_sections_without_implicit_name_descent(self):
        def leaf(e):
            era = e.era()
            if era:
                with era:
                    with era.build(commit, 'commit-settings') as call:
                        call.option('message', ('-m',), scalar(str, 'message'))
                        call()
        def remote(e):
            e.command('commit', leaf)
            e.dispatch()
        def root(e):
            e.command('remote', remote)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.run(['remote', 'commit'],
                                    config={'commit-settings': {'message': 'configured'}}),
                         [('commit', 'configured')])
        self.assertEqual(program.run(['remote', 'commit', '-m', 'cli'],
                                    config={'commit-settings': {'message': 'configured'}}),
                         [('commit', 'cli')])


class CommandCyclingTests(unittest.TestCase):
    @staticmethod
    def tree(repeats, *, defaults=True, shape=None):
        "The same nested declarations in production and handwritten handlers."
        import appeal
        events = []
        app = appeal.Appeal(name='tool', repeat=repeats[0], default_mappings=None)
        if shape is None:
            shape = {'A': {'X': {'X': {}}, 'Y': {}}, 'B': {}}

        def populate(node, branches, path=()):
            handlers = {}
            def make_command(body, descend):
                def command(executor):
                    era = executor.era()
                    if era:
                        with era:
                            with era.build(body) as call:
                                call()
                    descend(executor)
                return command
            def fallback(e):
                pass
            for name, children in branches.items():
                child_path = path + (name,)
                # Do not expose the fixture's captured path as a parameter.
                def make_body(path):
                    def body():
                        events.append(path)
                    return body
                body = make_body(child_path)
                child = node.command(name, repeat=repeats[min(len(child_path), 2)])
                child(body)
                handlers[name] = make_command(body, populate(child, children, child_path))
            if branches and defaults:
                node.default()(lambda *words: None)
            def wrapper(e):
                for name, command in handlers.items():
                    e.command(name, command)
                if branches and defaults:
                    e.default(fallback)
                e.dispatch(repeat=repeats[min(len(path), 2)])
            return wrapper

        return app, CommandProgram(populate(app, shape)), events

    def test_nested_resolution_matches_production(self):
        import appeal
        import itertools
        for repeats in itertools.product((False, True), repeat=3):
            app, program, events = self.tree(repeats)
            # Includes same words at different depths, sibling cycling,
            # return through non-repeating sets, and rebasing after escape.
            for size in range(5):
                for argv in itertools.product(('A', 'X', 'Y', 'B'), repeat=size):
                    events.clear()
                    try:
                        app.process(argv)
                        accepted = True
                    except appeal.UsageError:
                        accepted = False
                    expected = list(events)
                    events.clear()
                    try:
                        program.run(argv)
                        actual = True
                    except InputError:
                        actual = False
                    with self.subTest(repeats=repeats, argv=argv):
                        self.assertEqual(actual, accepted)
                        self.assertEqual(events, expected)

    def test_required_subcommand_cannot_be_skipped(self):
        import appeal
        app, program, events = self.tree((True, True, True), defaults=False)
        for argv in (['A'], ['A', 'B'], ['A', 'X'], ['A', 'X', 'B']):
            with self.subTest(argv=argv):
                with self.assertRaises(appeal.UsageError):
                    app.process(argv)
                with self.assertRaises(InputError):
                    program.run(argv)
                self.assertEqual(events, [])
        self.assertEqual(program.complete(['A'])['commands'], ('X', 'Y'))
        self.assertEqual(program.complete(['A', 'X'])['commands'], ('X',))
        for words in (['A'], ['A', 'X'], ['A', 'X', 'X']):
            self.assertEqual(sorted(program.complete(words)['commands']),
                             [name for name in app.complete(words) if name != 'help'])
        program.run(['A', 'X', 'X', 'B'])
        self.assertEqual(events, [('A',), ('A', 'X'), ('A', 'X', 'X'), ('B',)])

    def test_original_deep_cycling_example_and_same_named_descent(self):
        shape = {'A': {'Ax': {'AxA': {}, 'AxB': {}},
                       'Ay': {'AyA': {}, 'AyB': {}}},
                 'B': {}, 'C': {'Ca': {'CaX': {}}}}
        app, program, events = self.tree((True, True, True), shape=shape)
        argv = 'A Ax AxA AxB Ay AyA AyB B C Ca CaX B'.split()
        app.process(argv)
        expected = list(events)
        events.clear()
        program.run(argv)
        self.assertEqual(events, expected)
        self.assertEqual([path[-1] for path in events], argv)
        app, program, events = self.tree((True, True, False))
        argv = ['A', 'X', 'X', 'X', 'X']
        app.process(argv)
        expected = list(events)
        events.clear()
        program.run(argv)
        self.assertEqual(events, expected)
        self.assertEqual(events, [('A',), ('A', 'X'), ('A', 'X', 'X'),
                                  ('A', 'X'), ('A', 'X', 'X')])

    def test_completion_uses_current_resolution_chain(self):
        app, program, events = self.tree((True, True, False))
        for argv in ([], ['A'], ['A', 'X'], ['A', 'X', 'X'],
                     ['A', 'X', 'X', 'X'], ['A', 'X', 'X', 'B']):
            with self.subTest(argv=argv):
                expected = [name for name in app.complete(argv) if name != 'help']
                self.assertEqual(sorted(program.complete(argv)['commands']), expected)
                self.assertEqual(events, [])

    def test_arguments_take_precedence_over_command_words(self):
        events = []
        def fixed(required, optional='default'):
            events.append(('fixed', required, optional))
        def many(*words):
            events.append(('many', words))
        def fixed_handler(e):
            era = e.era()
            if era:
                with era:
                    with era.build(fixed) as call:
                        call.positional('required', None)
                        call.positional('optional', None, required=False)
                        call()
        def many_handler(e):
            era = e.era()
            if era:
                with era:
                    with era.build(many) as call:
                        while call.var_positional():
                            call.positional('*words', None, required=False)
                        call()
        def root(e):
            e.command('fixed', fixed_handler)
            e.command('many', many_handler)
            e.dispatch(repeat=True)
        program = CommandProgram(root)
        program.run(['fixed', 'many', 'fixed', 'many', 'fixed', 'many'])
        self.assertEqual(events, [('fixed', 'many', 'fixed'), ('many', ('fixed', 'many'))])
        self.assertEqual(program.complete(['fixed', 'one'])['commands'], ())
        self.assertEqual(program.complete(['fixed', 'one', 'two'])['commands'], ('fixed', 'many'))
        self.assertEqual(program.complete(['many', 'one'])['commands'], ())

    def test_late_options_and_dashdash_are_per_occurrence(self):
        def body(*, verbose=False):
            return verbose
        def command(e):
            era = e.era()
            if era:
                with era:
                    with era.build(body) as call:
                        call.option('verbose', ('-v',), handle_true)
                        call()
        def root(e):
            e.command('go', command)
            e.dispatch(repeat=True)
        program = CommandProgram(root)
        self.assertEqual(program.run(['go', '-v', 'go', 'go', '-v']), [True, False, True])
        self.assertEqual(program.run(['--', 'go', '-v', '--', 'go', '-v']), [True, True])
        self.assertEqual(program.complete(['go'])['options'], ('-v',))
        self.assertEqual(program.complete(['go', '--'])['options'], ())
        self.assertEqual(program.complete(['go', '--', 'go'])['options'], ('-v',))
        with self.assertRaises(InputError):
            program.run(['go', '--', '--', 'go'])

    def test_default_receives_path_only_at_end_without_a_selection(self):
        import appeal
        events = []
        def fallback(*words):
            events.append(('default', words))
        def default_handler(e):
            era = e.era()
            if era:
                with era:
                    with era.build(fallback) as call:
                        while call.var_positional():
                            call.positional('*words', None, required=False)
                        call()
        def selected():
            events.append('selected')
        selected_handler = ApplicationTests.command(selected)
        def group(e):
            era = e.era()
            if era:
                with era:
                    with era.build(group_body) as call:
                        call()
            e.command('go', selected_handler)
            e.default(default_handler)
            e.dispatch(repeat=True)
        def root(e):
            e.command('group', group)
            e.command('go', selected_handler)
            e.default(default_handler)
            e.dispatch(repeat=True)
        app = appeal.Appeal(default_mappings=None, repeat=True)
        app.command('go')(selected)
        node = app.command('group', repeat=True)
        def group_body():
            pass
        node(group_body)
        node.command('go')(selected)
        node.default()(fallback)
        app.default()(fallback)
        program = CommandProgram(root)
        for argv in ([], ['group'], ['go'], ['group', 'go'],
                     ['group', 'go', 'go'], ['go', 'group']):
            events.clear()
            app.process(argv)
            expected = list(events)
            events.clear()
            program.run(argv)
            with self.subTest(argv=argv):
                self.assertEqual(events, expected)
        events.clear()
        with self.assertRaises(InputError):
            program.run(['group', 'typo'])
        self.assertEqual(events, [])

    def test_whole_line_preparation_and_ordered_conversion(self):
        events = []
        def first():
            events.append('first')
        def integer(text):
            events.append(('convert', text))
            if text == 'bad':
                raise ValueError('bad integer')
            return int(text)
        def second(value):
            events.append(('second', value))
        first_handler = ApplicationTests.command(first)
        second_handler = ApplicationTests.command(second, scalar(integer, 'value'))
        def root(e):
            e.command('first', first_handler)
            e.command('second', second_handler)
            e.dispatch(repeat=True)
        program = CommandProgram(root)
        with self.assertRaises(InputError):
            program.run(['first', 'second'])
        self.assertEqual(events, [])
        program.run(['first', 'second', '3', 'first'])
        self.assertEqual(events, ['first', ('convert', '3'), ('second', 3), 'first'])
        events.clear()
        with self.assertRaises(InputError):
            program.run(['first', 'second', 'bad', 'first'])
        self.assertEqual(events, ['first', ('convert', 'bad')])

    def test_shared_options_config_and_immediate_calls_across_cycles(self):
        def global_options(*, verbose=False):
            return 'global', verbose
        def body(*, number=0):
            return 'body', number
        def notice():
            return 'immediate'
        def command(e):
            era = e.era(immediate=True)
            if era:
                with era:
                    with era.build(notice) as call:
                        call()
            era = e.era()
            if era:
                with era:
                    with era.build(body, 'go') as call:
                        call.option('number', ('-n',), scalar(int, 'number'))
                        call()
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    with era.build(global_options) as call:
                        call.option('verbose', ('-v',), handle_true)
                        call()
            e.command('go', command)
            e.dispatch(repeat=True)
        program = CommandProgram(root)
        self.assertEqual(program.run(['go', '-n3', 'go', '-v'],
                                     config={'go': {'number': 8}}),
                         ['immediate', 'immediate', ('global', True),
                          ('body', 3), ('body', 8)])


class CommandBoundaryTests(unittest.TestCase):
    def test_optional_subcommand_and_late_parent_options(self):
        def absent(e):
            pass
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    handle_globals(era)
            e.command('copy', command_copy)
            e.default(absent)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.run([]), [('globals', False)])
        self.assertEqual(program.run(['-v']), [('globals', True)])
        self.assertEqual(program.run(['copy', 'a', '-v']),
                         [('globals', True), ((), 'a', 'normal')])
        with self.assertRaises(InputError):
            program.run(['unknown'])

    def test_returning_command_handles_late_options_and_rejects_surplus(self):
        def root(e):
            era = e.era()
            if era:
                with era:
                    handle_cmd(era)
        program = CommandProgram(root)
        self.assertEqual(program.run(['a', '1', '2', '--verbose']),
                         [('cmd', 'a', (1, 2.0), None, True, 0)])
        with self.assertRaises(InputError):
            program.run(['a', '1', '2', 'c', 'extra'])


class ApplicationTests(unittest.TestCase):
    @staticmethod
    def command(function, converter=None):
        def handler(e):
            era = e.era()
            if era:
                with era:
                    with era.build(function) as call:
                        if converter is not None:
                            call.positional('value', converter)
                        call()
        return handler

    def test_return_data_is_not_exit_status(self):
        for value in (None, 0, 42, -7, True, False, 'words', {'count': 42}):
            with self.subTest(value=value):
                app = Appeal(self.command(lambda: value))
                self.assertIs(app.process([]), value)
                self.assertEqual(app.run([]), 0)
                with self.assertRaises(SystemExit) as caught:
                    app.main([])
                self.assertEqual(caught.exception.code, 0)

    def test_system_exit_is_explicit_and_silent(self):
        from contextlib import redirect_stderr
        from io import StringIO
        def command():
            raise SystemExit(42)
        app = Appeal(self.command(command))
        with self.assertRaises(SystemExit) as caught:
            app.process([])
        self.assertEqual(caught.exception.code, 42)
        output = StringIO()
        with redirect_stderr(output):
            self.assertEqual(app.run([]), 42)
            with self.assertRaises(SystemExit) as caught:
                app.main([])
        self.assertEqual(caught.exception.code, 42)
        self.assertEqual(output.getvalue(), '')

    def test_wrapper_encloses_recursive_conversion_once(self):
        events = []
        def integer(text):
            events.append(('int', text))
            return int(text)
        def pair(i, f):
            events.append('pair')
            return i, f
        def converter(e):
            with e.build(pair) as call:
                call.positional('i', scalar(integer, 'i'))
                call.positional('f', scalar(float, 'f'))
                return call()
        def command(value):
            events.append(('command', value))
            return 42
        def wrapper(callable):
            events.append('enter')
            result = callable()
            events.append('leave')
            return result + 1
        app = Appeal(self.command(command, converter), wrapper=wrapper)
        self.assertEqual(app.process(['2', '3.5']), 43)
        self.assertEqual(events, ['enter', ('int', '2'), 'pair', ('command', (2, 3.5)), 'leave'])

    def test_wrapper_catches_conversion_failure(self):
        events = []
        def wrapper(callable):
            try:
                return callable()
            except InputError:
                events.append('caught')
                return 99
        app = Appeal(self.command(lambda value: value, scalar(int, 'value')), wrapper=wrapper)
        self.assertEqual(app.process(['bad']), 99)
        self.assertEqual(events, ['caught'])

    def test_wrapper_encloses_option_conversion_but_not_construction(self):
        events = []
        class Record(Option):
            def __init__(self):
                events.append('construct')
            def option(self, name):
                events.append(('option', name))
            def __call__(self):
                events.append('finalize')
                return 42
        def record(e):
            receiver = e.instantiate(Record)
            with e.build(receiver) as call:
                call.positional('name', None)
                return call()
        def command(*, record=None):
            events.append(('command', record))
            return record
        def root(e):
            era = e.era()
            if era:
                with era:
                    with era.build(command) as call:
                        call.option('record', ('--record',), record)
                        call()
        def wrapper(callable):
            events.append('enter')
            result = callable()
            events.append('leave')
            return result
        app = Appeal(root, wrapper=wrapper)
        self.assertEqual(events, [])
        self.assertEqual(app.process(['--record', 'a']), 42)
        self.assertEqual(events, ['construct', 'enter', ('option', 'a'),
                                  'finalize', ('command', 42), 'leave'])

    def test_wrapper_covers_precommands_and_explicit_defaults(self):
        events = []
        def pre():
            events.append('pre')
            return 10
        fallback = self.command(lambda: events.append('default') or 20)
        named = self.command(lambda: events.append('named') or 30)
        def root(e):
            era = e.era()
            if era:
                with era:
                    with era.build(pre) as call:
                        call()
            e.command('go', named)
            e.default(fallback)
            e.dispatch()
        def wrapper(callable):
            events.append('wrapper')
            return callable()
        app = Appeal(root, wrapper=wrapper)
        self.assertEqual(app.process([]), 20)
        self.assertEqual(events, ['wrapper', 'pre', 'wrapper', 'default'])
        events.clear()
        self.assertEqual(app.process(['go']), 30)
        self.assertEqual(events, ['wrapper', 'pre', 'wrapper', 'named'])

    def test_unexpected_and_definition_errors_propagate(self):
        for error in (ValueError('bug'), TypeError('bug'), RuntimeError('bug'), DefinitionError('bug')):
            def command():
                raise error
            with self.subTest(error=error), self.assertRaises(type(error)) as caught:
                Appeal(self.command(command)).run([])
            self.assertIs(caught.exception, error)

    def test_diagnostic_templates_and_statuses(self):
        from contextlib import redirect_stderr
        from io import StringIO
        for error, key, status in ((InputError('bad input'), 'usage', 2),
                                   (CommandError('failed'), 'error', 1),
                                   (CommandError('failed', exit_code=7), 'error', 7)):
            def command():
                raise error
            app = Appeal(self.command(command))
            app.templates[key] = 'Selected: {error}'
            output = StringIO()
            with redirect_stderr(output):
                with self.assertRaises(type(error)):
                    app.process([])
                self.assertEqual(output.getvalue(), '')
                self.assertEqual(app.run([]), status)
            self.assertEqual(output.getvalue(), f'Selected: {error}\n')
            app.templates[key] = ''
            output = StringIO()
            with redirect_stderr(output):
                self.assertEqual(app.run([]), status)
            self.assertEqual(output.getvalue(), '')

    def test_wrapper_can_translate_application_exceptions(self):
        def command():
            raise OSError('disk problem')
        def wrapper(callable):
            try:
                return callable()
            except OSError as error:
                raise CommandError(str(error), exit_code=5) from error
        app = Appeal(self.command(command), wrapper=wrapper)
        with self.assertRaises(CommandError) as caught:
            app.process([])
        self.assertEqual(caught.exception.exit_code, 5)

    def test_missing_subcommand_uses_local_data(self):
        from contextlib import redirect_stderr
        from io import StringIO
        leaf = self.command(lambda: None)
        def remote(e):
            e.command('add', leaf)
            e.dispatch()
        def root(e):
            e.command('remote', remote)
            e.dispatch()
        app = Appeal(root)
        output = StringIO()
        with redirect_stderr(output):
            self.assertEqual(app.run(['remote']), 2)
        self.assertEqual(output.getvalue(),
                         'error: no command specified\n\nusage: tool remote <COMMAND>\n\nCommands:\n\nadd\n')
        self.assertEqual(app.usage(), 'tool <COMMAND>')

    def test_no_commands_needs_no_default(self):
        app = Appeal(lambda e: e.dispatch())
        self.assertIsNone(app.process([]))
        self.assertEqual(app.run([]), 0)
        self.assertEqual(app.usage(), 'tool')
        def invalid(e):
            e.default(lambda e: None)
            e.dispatch()
        with self.assertRaisesRegex(DefinitionError, 'requires named commands'):
            Appeal(invalid)

    def test_default_allows_absent_but_not_unknown_command(self):
        leaf = self.command(lambda: 12)
        def group(e):
            e.default(leaf)  # Declaration order must not matter.
            e.command('go', leaf)
            e.dispatch()
        app = Appeal(group)
        self.assertEqual(app.usage(), 'tool [<COMMAND>]')
        self.assertEqual(app.process([]), 12)
        with self.assertRaisesRegex(InputError, 'unknown command'):
            app.process(['typo'])

    def test_template_data_is_not_reparsed_as_markdown(self):
        from big import markdown
        document = template_document('**{error}**', {'error': lambda: '*literal* <HOST>'})
        self.assertEqual(document.blocks[0].children[0].children,
                         [markdown.Text('*literal* <HOST>')])

    def test_templates_are_independent_and_fields_lazy(self):
        def forbidden():
            self.fail('unreferenced data must not be produced')
        template_document('only {error}', {'error': lambda: 'oops', 'commands': forbidden})
        first, second = Appeal(lambda e: None), Appeal(lambda e: None)
        first.templates['help'] = '{usage}'
        self.assertNotEqual(first.templates, second.templates)
        self.assertEqual(first.render(), 'tool')
        with self.assertRaises(DefinitionError):
            template_document('{unknown}', {})
        with self.assertRaises(DefinitionError):
            template_document('inline {commands}', {'commands': lambda: []})

    def test_required_command_promotes_optional_operand(self):
        leaf = self.command(lambda: 'done')
        def root(e):
            era = e.era()
            if era:
                with era:
                    with era.build(lambda host='localhost': host) as call:
                        call.positional('host', None, required=False)
                        call()
            e.command('go', leaf)
            e.dispatch()
        app = Appeal(root)
        description = app.program.catalog[root].eras[0][0]
        self.assertEqual(description.argument_counts, {1})
        self.assertEqual(app.usage(), 'tool <host> <COMMAND>')
        self.assertEqual(app.process(['server', 'go']), 'done')
        with self.assertRaises(MissingCommand):
            app.process(['go'])  # The required operand owns this spelling.
        self.assertIn('go', app.program.complete(['server'])['commands'])
        self.assertNotIn('go', app.program.complete([])['commands'])

    def test_explicit_default_does_not_promote_operand(self):
        leaf = self.command(lambda: 'done')
        def root(e):
            era = e.era()
            if era:
                with era:
                    with era.build(lambda host='localhost': host) as call:
                        call.positional('host', None, required=False)
                        call()
            e.command('go', leaf)
            e.default(leaf)
            e.dispatch()
        app = Appeal(root)
        self.assertEqual(app.program.catalog[root].eras[0][0].argument_counts, {0, 1})
        self.assertEqual(app.usage(), 'tool [<host>] [<COMMAND>]')
        self.assertEqual(app.process([]), 'done')
        self.assertEqual(app.process(['server']), 'done')
        self.assertEqual(app.process(['server', 'go']), 'done')

    def test_promotion_crosses_eras_into_nested_optional_parameters(self):
        def inner(a='a', b='b'):
            return a, b
        def nested(e):
            with e.build(inner) as call:
                call.positional('a', None, required=False)
                call.positional('b', None, required=False)
                return call()
        def root(e):
            era = e.era()
            if era:
                with era:
                    with era.build(lambda pair=None: pair) as call:
                        call.positional('pair', nested, required=False)
                        call()
            era = e.era()
            if era:
                with era:
                    with era.build(lambda end: end) as call:
                        call.positional('end', None)
                        call()
        app = Appeal(root)
        self.assertEqual(app.program.catalog[root].eras[0][0].argument_counts, {2})
        self.assertEqual(app.program.run(['A', 'B', 'C']), [('A', 'B'), 'C'])
        self.assertEqual(app.usage(), 'tool <a> <b> <end>')
        with self.assertRaises(InputError):
            app.process(['A', 'B'])

    def test_subcommand_default_controls_promotion_and_usage(self):
        leaf = self.command(lambda: 'done')
        for default in (False, True):
            def child(e):
                era = e.era()
                if era:
                    with era:
                        with era.build(lambda host='localhost': host) as call:
                            call.positional('host', None, required=False)
                            call()
                e.command('go', leaf)
                if default:
                    e.default(leaf)
                e.dispatch()
            def root(e):
                e.command('remote', child)
                e.dispatch()
            app = Appeal(root)
            with self.subTest(default=default):
                suffix = '[<host>] [<COMMAND>]' if default else '<host> <COMMAND>'
                self.assertEqual(app.usage(child, ('remote',)), 'tool remote ' + suffix)
                if default:
                    self.assertEqual(app.process(['remote']), 'done')
                else:
                    with self.assertRaises(InputError):
                        app.process(['remote'])
                self.assertEqual(app.process(['remote', 'server', 'go']), 'done')


class ImmediateTests(unittest.TestCase):
    def test_validation_precedes_later_immediate_eras(self):
        events = []
        def ordinary(required):
            events.append('ordinary')
        def early(*, help=False):
            events.append('help')
            raise SystemExit(0)
        def root(e):
            era = e.era()
            if era:
                with era:
                    with era.build(ordinary) as call:
                        call.positional('required', None)
                        call()
            era = e.era(immediate=True)
            if era:
                with era:
                    with era.build(early) as call:
                        call.option('help', ('--help',), handle_true)
                        call()
        with self.assertRaisesRegex(InputError, 'missing argument required'):
            CommandProgram(root).run(['--help'])
        self.assertEqual(events, [])

    def test_immediate_section_is_validated_before_execution(self):
        events = []
        def early(*, help=False):
            events.append('help')
            raise SystemExit(0)
        def root(e):
            era = e.era(immediate=True)
            if era:
                with era:
                    with era.build(early, 'early') as call:
                        call.option('help', ('--help',), handle_true)
                        call()
        with self.assertRaises(InputError):
            CommandProgram(root).run(['--help'], config={'early': {'unknown': 1}})
        self.assertEqual(events, [])

    def test_shared_options_never_move_the_error_boundary_backwards(self):
        events = []
        def early(note=None, *, help=False):
            events.append(('help', help))
            if help:
                raise SystemExit(0)
        def middle():
            events.append('middle')
        def late(*, goober=False):
            events.append('late')
        def root(e):
            era = e.era(share=True, immediate=True)
            if era:
                with era:
                    with era.build(early) as call:
                        call.option('help', ('--help',), handle_true)
                        # Scan while still describing the FIRST era. --goober
                        # reaches the third; --help must not undo that.
                        call.positional('note', None, required=False)
                        call()
            era = e.era()
            if era:
                with era:
                    with era.build(middle) as call:
                        call()
            era = e.era()
            if era:
                with era:
                    with era.build(late) as call:
                        call.option('goober', ('--goober',), handle_true)
                        call()
        program = CommandProgram(root)
        with self.assertRaises(SystemExit):
            program.run(['--goober', '--help', '--unknown'])
        self.assertEqual(events, [('help', True)])
        events.clear()
        with self.assertRaisesRegex(InputError, 'unknown option'):
            program.run(['--goober', '--unknown', '--help'])
        self.assertEqual(events, [('help', False)])

    def test_option_lifetimes_with_returning_or_exiting_help(self):
        for base in (Option, MultiOption):
            events = []
            class Record(base):
                def __init__(self):
                    events.append('construct')
                def option(self, name):
                    events.append(('option', name))
                def __call__(self):
                    events.append('finalize')
            def record(e):
                receiver = e.instantiate(Record)
                with e.build(receiver) as call:
                    call.positional('name', None)
                    return call()
            def early(*, help=False):
                events.append('help')
                if help:
                    raise SystemExit(0)
            def ordinary(*, record=None):
                events.append('ordinary')
            def root(e):
                era = e.era(share=True, immediate=True)
                if era:
                    with era:
                        with era.build(early) as call:
                            call.option('help', ('--help',), handle_true)
                            call()
                era = e.era()
                if era:
                    with era:
                        with era.build(ordinary) as call:
                            call.option('record', ('--record',), record)
                            call()
            program = CommandProgram(root)
            for suffix in (['--unknown'], ['--help', '--unknown'], []):
                events.clear()
                with self.subTest(base=base, suffix=suffix):
                    argv = ['--record', 'a', '--record', 'b'] + suffix
                    if suffix:
                        exception = SystemExit if '--help' in suffix else InputError
                        with self.assertRaises(exception):
                            program.run(argv)
                        self.assertNotIn('finalize', events)
                        self.assertFalse(any(isinstance(event, tuple) for event in events))
                        self.assertLessEqual(events.count('construct'),
                                             2 if base is Option else 1)
                    else:
                        program.run(argv)
                        self.assertEqual(events[-4:], [('option', 'a'), ('option', 'b'),
                                                       'finalize', 'ordinary'])
                        self.assertEqual(events.count('construct'), 2 if base is Option else 1)
                    self.assertEqual(events.count('help'), 1)
            events.clear()
            program.run(['--record', '--help'])
            self.assertIn(('option', '--help'), events)
            self.assertEqual(events.count('help'), 1)
            self.assertEqual(events[-1], 'ordinary')

    def program(self, events, *, stop=1, visits=None, exit_on_help=True):
        def ordinary():
            events.append('ordinary')
        def early(*, help=False):
            events.append(('immediate', help))
            if help and exit_on_help:
                raise SystemExit(stop)
            return stop if help else None
        def number(text):
            events.append(('convert', text))
            return int(text)
        def value(e):
            with e.build(number) as call:
                call.positional(None, call.argument('text'))
                return call()
        def command(n):
            events.append(('command', n))
        def child(e):
            era = e.era()
            if era:
                with era:
                    if visits is not None:
                        visits.append('command body')
                    with era.build(command) as call:
                        call.positional('n', value)
                        call()
        def root(e):
            era = e.era()
            if era:
                with era:
                    if visits is not None:
                        visits.append('ordinary body')
                    with era.build(ordinary) as call:
                        call()
            era = e.era(share=True, immediate=True)
            if era:
                with era:
                    if visits is not None:
                        visits.append('immediate body')
                    with era.build(early) as call:
                        call.option('help', ('--help', '-h'), handle_true)
                        call()
            e.command('run', child)
            e.dispatch()
        return CommandProgram(root)

    def test_late_shared_help_halts_before_conversion(self):
        events = []
        with self.assertRaises(SystemExit) as caught:
            self.program(events).run(['run', 'bad', '--help'])
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(events, [('immediate', True)])

    def test_without_halt_ordinary_calls_keep_their_order(self):
        events = []
        self.assertEqual(self.program(events).run(['run', '3']), [None, None, None])
        self.assertEqual(events, [('immediate', False), 'ordinary', ('convert', '3'), ('command', 3)])

    def test_help_can_halt_after_preparation_fails(self):
        for argv in (['--help'], ['--help', 'unknown'], ['run', '--help'],
                     ['run', '3', '--help', '--unknown']):
            events = []
            with self.subTest(argv=argv):
                with self.assertRaises(SystemExit):
                    self.program(events).run(argv)
                self.assertEqual(events, [('immediate', True)])

    def test_preparation_error_recurs_without_halt(self):
        events = []
        with self.assertRaisesRegex(InputError, 'unknown command'):
            self.program(events).run(['unknown'])
        self.assertEqual(events, [('immediate', False)])

    def test_options_are_constructed_once_and_help_preempts_processing(self):
        events = []
        class Record(Option):
            def __init__(self):
                events.append('construct')
            def option(self, name):
                events.append(('option', name))
            def __call__(self):
                events.append('finalize')
                return self
        def record(e):
            receiver = e.instantiate(Record)
            with e.build(receiver) as call:
                call.positional('name', None)
                return call()
        def early(*, help=False):
            events.append('immediate')
            if help:
                raise SystemExit(1)
        def ordinary(*, record=None):
            events.append('ordinary')
        def root(e):
            era = e.era(immediate=True, share=True)
            if era:
                with era:
                    with era.build(early) as call:
                        call.option('help', ('--help',), handle_true)
                        call()
            era = e.era()
            if era:
                with era:
                    with era.build(ordinary) as call:
                        call.option('record', ('--record',), record)
                        call()
        program = CommandProgram(root)
        program.run(['--record', 'a'])
        self.assertEqual(events, ['construct', 'immediate', ('option', 'a'),
                                  'finalize', 'ordinary'])
        events.clear()
        with self.assertRaisesRegex(InputError, 'unknown option'):
            program.run(['--record', 'a', '--unknown'])
        self.assertEqual(events, ['construct', 'immediate'])
        events.clear()
        with self.assertRaises(SystemExit):
            program.run(['--record', 'a', '--help', '--unknown'])
        self.assertEqual(events, ['construct', 'immediate'])

    def test_immediate_config_mutation_does_not_reprepare_input(self):
        events = []
        config = {'job': {}}
        def early():
            events.append('immediate')
            config['job']['n'] = 7
            return 'ready'
        def ordinary(n):
            events.append(('ordinary', n))
            return n
        def root(e):
            era = e.era(immediate=True)
            if era:
                with era:
                    with era.build(early) as call:
                        call()
            era = e.era()
            if era:
                with era:
                    with era.build(ordinary, 'job') as call:
                        call.positional(None, call.argument('n'))
                        call()
        with self.assertRaisesRegex(InputError, 'missing argument n'):
            CommandProgram(root).run([], config=config)
        self.assertEqual(events, ['immediate'])

    def test_immediate_execution_error_does_not_retry_preparation(self):
        visits = []
        def early():
            raise InputError('immediate failed')
        def root(e):
            era = e.era(immediate=True)
            if era:
                with era:
                    visits.append('body')
                    with era.build(early) as call:
                        call()
        program = CommandProgram(root)
        visits.clear()
        with self.assertRaisesRegex(InputError, 'immediate failed'):
            program.run([])
        self.assertEqual(visits, ['body', 'body'])  # Mapping, then execution.

    def test_scanning_does_not_search_past_an_error_for_help(self):
        events = []
        with self.assertRaisesRegex(InputError, 'unknown option'):
            self.program(events).run(['--unknown', '--help'])
        self.assertEqual(events, [])

    def test_immediate_era_errors_are_not_ignored(self):
        def help_handler(e):
            with e.build(int) as call:
                call.positional(None, call.argument('s'))
                return call()
        def root(e):
            era = e.era(immediate=True)
            if era:
                with era:
                    help_handler(era)
            e.command('commit', command_commit)
            e.dispatch()
        with self.assertRaisesRegex(InputError, 'missing argument'):
            CommandProgram(root).run([])

    def test_return_values_never_halt(self):
        for value in (True, False, 0, None, 1, -1, 42):
            events = []
            with self.subTest(value=value):
                results = self.program(events, stop=value, exit_on_help=False).run(['run', '3', '--help'])
                self.assertIs(results[0], value)
                self.assertEqual(events[-1], ('command', 3))

    def test_usage_and_completion_do_not_execute_immediate_calls(self):
        events = []
        program = self.program(events)
        self.assertIn('--help', program.usage())
        self.assertIn('--help', program.complete(['run'])['options'])
        self.assertIn('text', program.complete(['run', '--help'])['names'].values())
        self.assertEqual(events, [])
        with self.assertRaises(InputError):
            program.complete(['unknown'])

    def test_conversion_failure_is_not_suppressed_without_halt(self):
        events = []
        with self.assertRaises(InputError):
            self.program(events).run(['run', 'bad'])
        self.assertEqual(events, [('immediate', False), 'ordinary', ('convert', 'bad')])

    def test_mapping_and_execution_visit_each_body_once(self):
        events, visits = [], []
        program = self.program(events, visits=visits)
        visits.clear()  # Declaration discovery is not per-input mapping.
        call = program.prepare(['run', '3'])
        self.assertEqual(events, [])
        self.assertEqual(visits, ['ordinary body', 'immediate body', 'command body'])
        visits.clear()
        call.run()
        self.assertEqual(visits, ['immediate body', 'ordinary body', 'command body'])
        call.run()
        self.assertEqual(len(visits), 3)

    def test_nested_immediate_eras_precede_all_ordinary_eras(self):
        events = []
        def call(name):
            events.append(name)
        def root(e):
            era = e.era()
            if era:
                with era:
                    with era.build(lambda: call('ordinary parent')) as invocation:
                        invocation()
            e.command('go', child)
            e.dispatch()
        def child(e):
            era = e.era(immediate=True)
            if era:
                with era:
                    with era.build(lambda: call('immediate child')) as invocation:
                        invocation()
            era = e.era()
            if era:
                with era:
                    with era.build(lambda: call('ordinary child')) as invocation:
                        invocation()
        CommandProgram(root).run(['go'])
        self.assertEqual(events, ['immediate child', 'ordinary parent', 'ordinary child'])

    def test_actual_executor_context_finishes_only_at_outer_exit(self):
        for executor in (Discovery(), Usage()):
            events = []
            executor.era_exit = lambda error: events.append(error)
            self.assertTrue(executor)
            with executor:
                with executor.build(str) as call:
                    self.assertIs(call, executor)
                self.assertEqual(events, [])
            self.assertEqual(events, [None])
            self.assertEqual(executor.context_depth, 0)

    def test_context_unwinding_preserves_original_exception(self):
        executor = Discovery()
        events = []
        executor.era_exit = lambda error: events.append(error)
        problem = InputError('original problem')
        with self.assertRaisesRegex(InputError, 'original problem'):
            with executor:
                with executor.build(str):
                    raise problem
        self.assertEqual(events, [problem])
        self.assertEqual(executor.context_depth, 0)


class NestedAllocationTests(unittest.TestCase):
    @staticmethod
    def wrap(handler, *, receipt=False):
        def command(job, receipt=None):
            return job, receipt
        def wrapper(e):
            with e.build(command):
                e.positional('job', handler)
                if receipt:
                    e.positional('receipt', None)
                return e()
        return wrapper

    @staticmethod
    def rows(e):
        def row(name, paths, destination, mode='normal'):
            return name, paths, destination, mode
        def element(e):
            with e.build(row):
                e.positional('name', None)
                e.positional('paths', handle_sources)
                e.positional('destination', None)
                e.positional('mode', None, required=False)
                return e()
        with e.build(words):
            while e.var_positional():
                e.positional('*rows', element, required=False)
            return e()

    def test_inner_optional_suffix_and_outer_required_suffix(self):
        program = Program(self.wrap(handle_copy, receipt=True))
        for argv, expected in ((['A', 'R'], (((), 'A', 'normal'), 'R')),
                               (['A', 'B', 'R'], (((), 'A', 'B'), 'R')),
                               (['A', 'B', 'C', 'R'], ((('A',), 'B', 'C'), 'R'))):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv), expected)
        self.assertEqual(set(program.complete(['A'])['values']),
                         {('receipt',), ('job', 'destination'), ('job', 'mode'),
                          ('job', 'src', '*paths')})
        with self.assertRaises(InputError):
            program.run(['R'])

    def test_nested_repetition_has_its_own_suffix(self):
        program = Program(self.wrap(self.rows, receipt=True))
        self.assertEqual(program.run(['row', 'A', 'R']),
                         ((('row', (), 'A', 'normal'),), 'R'))
        self.assertEqual(program.run(['row', 'A', 'B', 'C', 'R']),
                         ((('row', ('A',), 'B', 'C'),), 'R'))
        self.assertEqual(set(program.complete(['row', 'A'])['values']),
                         {('receipt',), ('job', '*rows', 'destination'), ('job', '*rows', 'mode'),
                          ('job', '*rows', 'paths', '*paths')})

    def test_nested_config_can_supply_part_of_a_suffix(self):
        def transfer(paths, point):
            return paths, point
        def handler(e):
            with e.build(transfer):
                e.positional('paths', handle_sources)
                e.positional('point', pair_arguments('point'))
                return e()
        self.assertEqual(Program(handler).run(['3'], config={'point': {'f': 4.5}}),
                         ((), (3, 4.5)))

    def test_completion_trial_bound_against_longer_previews(self):
        for handler in (handle_copy, self.wrap(handle_copy, receipt=True),
                        self.rows, self.wrap(self.rows, receipt=True)):
            program = Program(handler)
            for count in range(10):
                argv = ('x',) * count
                expected = set()
                for future in range(24):
                    mapper = Mapper(handler, options=program.options)
                    try:
                        mapper.map(argv + (COMPLETION_WORD,) + ('future',) * future, partial=True)
                    except InputError:
                        continue
                    values, _ = mapper.completion((count, 0), '')
                    expected.update(values)
                with self.subTest(handler=handler, count=count):
                    self.assertEqual(set(program.complete(argv)['values']), expected)


class CompletionCoverageTests(unittest.TestCase):
    def test_inherited_oparg_uses_current_scanner_for_completion(self):
        def number(e):
            with e.build(lambda value=0: value):
                e.positional('value', scalar(float, 'number'), required=False)
                return e()
        def child(e):
            era = e.era()
            if era:
                with era:
                    with era.build(lambda **options: options) as call:
                        call.option('five', ('-5',), handle_true)
                        call()
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    with era.build(lambda **options: options) as call:
                        call.option('number', ('-n',), number)
                        call.option('verbose', ('--verbose',), handle_true)
                        call()
            e.command('go', child)
            e.dispatch()
        program = CommandProgram(root)
        for lead in ([], ['--']):
            argv = lead + ['go', '-n']
            for prefix, expected in (('-5', ('-5',)), ('--v', ('--verbose',))):
                with self.subTest(argv=argv, prefix=prefix):
                    result = program.complete(argv, prefix)
                    self.assertEqual(result['values'], {})
                    self.assertEqual(result['options'], expected)
            result = program.complete(argv, '-6')
            self.assertEqual(result['values'], {('number', 'value'): float})
            self.assertEqual(result['names'], {('number', 'value'): 'number'})
            self.assertEqual(program.run(argv + ['-5']), [{'number': 0}, {'five': True}])
            self.assertEqual(program.run(argv + ['-6']), [{'number': -6.0}, {}])

    def test_numeric_prefixes_use_scanner_classification(self):
        def handler(e):
            with e.build(lambda value, **options: value):
                for name in ('1', 'e', '3'):
                    e.option(name, ('-' + name,), handle_true)
                e.option('verbose', ('--verbose',), handle_true)
                e.positional('value', scalar(float, 'value'))
                return e()
        program = Program(handler)
        for prefix in ('-1.5', '-.5', '-1_000', '-1e9999', '-1e4', '-'):
            with self.subTest(prefix=prefix):
                result = program.complete([], prefix)
                self.assertEqual(result['values'], {('value',): float})
                self.assertEqual(result['names'], {('value',): 'value'})
        # A perfectly mapped digit/letter bundle still wins over a number.
        for prefix in ('-1', '-1e3', '--v', '--', '-inf', '-nan', '-unknown'):
            with self.subTest(prefix=prefix):
                self.assertEqual(program.complete([], prefix)['values'], {})
        self.assertEqual(program.complete([], '--v')['options'], ('--verbose',))
        self.assertIn('-1', program.complete([], '-')['options'])
        self.assertEqual(program.complete(['--'], '-1')['values'], {('value',): float})

        for required in (False, True):
            def number(e):
                with e.build(lambda value=0: value):
                    e.positional('value', scalar(float, 'value'), required=required)
                    return e()
            def options(e):
                with e.build(lambda **values: values):
                    e.option('number', ('-n',), number)
                    e.option('verbose', ('--verbose',), handle_true)
                    return e()
            program = Program(options)
            result = program.complete(['-n'], '-1.5')
            self.assertEqual(result['values'], {('number', 'value'): float})
            result = program.complete(['-n'], '--v')
            self.assertEqual(bool(result['values']), required)
            self.assertEqual(result['options'], () if required else ('--verbose',))

    def test_cursor_classification_is_retained_by_scanning(self):
        def pair(a, b=None, *, timeout=0):
            self.fail('completion executed a converter')
        def pair_handler(e):
            with e.build(pair):
                e.option('timeout', ('--timeout',), scalar(int, 'timeout'))
                e.positional('a', None)
                e.positional('b', None, required=False)
                return e()
        def handler(e):
            with e.build(sources):
                e.option('pair', ('-q', '--pair'), pair_handler)
                e.option('verbose', ('--verbose',), handle_true)
                while e.var_positional():
                    e.positional('*words', None, required=False)
                return e()
        program = Program(handler)
        for argv, accepts in (([], True), (['-q'], False), (['-q1'], True),
                              (['--pair=1'], True), (['-q', '--'], True),
                              (['-q', '1', '--timeout'], False),
                              (['-q', '1', '--timeout', '2'], True)):
            with self.subTest(argv=argv):
                mapper = Mapper(handler, options=program.options)
                mapper.map([*argv, COMPLETION_WORD], partial=True)
                self.assertIs(mapper.cursor_accepts_options, accepts)
                def forbidden():
                    self.fail('completion rescanned the prepared input')
                mapper.cli.entries = forbidden
                _, options = mapper.completion((len(argv), 0), '--v')
                self.assertEqual(options, ('--verbose',) if accepts else ())

        def child(e):
            era = e.era()
            if era:
                with era:
                    handle_sources(era)
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    with era.build(sources) as call:
                        call.option('pair', ('-q', '--pair'), pair_handler)
                        call.option('verbose', ('--verbose',), handle_true)
                        call()
            e.command('go', child)
            e.dispatch()
        commands = CommandProgram(root)
        for argv, accepts in ((['go', '-q'], False), (['go', '-q1'], True),
                              (['go', '-q1', '--timeout'], False)):
            with self.subTest(shared=argv):
                result = commands.complete(argv, '--v')
                self.assertEqual(result['options'], ('--verbose',) if accepts else ())

    def test_repeated_options_before_reserved_trailing_operands(self):
        events = []
        def connection(host, *, timeout=0):
            events.append('connection')
            return host, timeout
        def connection_handler(e):
            with e.build(connection):
                e.option('timeout', ('--timeout',), scalar(int, 'timeout'))
                e.positional('host', None)
                return e()
        def item(name, *, token, conn=None):
            events.append('item')
            return name, token, conn
        def item_handler(e):
            with e.build(item):
                e.option('token', ('--token',), scalar(str, 'token'), required=True)
                e.option('conn', ('--conn',), connection_handler)
                e.positional('name', None)
                return e()
        items = self.repeat(item_handler)
        def handler(e):
            with e.build(copy):
                e.positional('src', items)
                e.positional('destination', None)
                e.positional('mode', None, required=False)
                return e()
        def command(e):
            era = e.era()
            if era:
                with era:
                    handler(era)
        def root(e):
            e.command('copy', command)
            e.dispatch()
        direct = Program(handler)
        commands = CommandProgram(root)
        # Command wrapping must not change trial aggregation or error selection.
        for argv in ([], ['A'], ['A', 'B'], ['--token'],
                     ['--conn', 'host'], ['--'], ['--unknown']):
            for prefix in ('', '--', '--tok', 'A'):
                with self.subTest(argv=argv, prefix=prefix):
                    try:
                        expected = direct.complete(argv, prefix)
                    except InputError as error:
                        with self.assertRaises(InputError) as caught:
                            commands.complete(['copy', *argv], prefix)
                        self.assertEqual(str(caught.exception), str(error))
                    else:
                        actual = commands.complete(['copy', *argv], prefix)
                        self.assertEqual(actual.pop('commands'), ())
                        self.assertEqual(actual, expected)
        for program, lead in ((direct, []), (commands, ['copy'])):
            for argv in ([], ['A'], ['A', 'B']):
                with self.subTest(program=type(program).__name__, argv=argv):
                    result = program.complete(lead + argv, '--')
                    self.assertEqual(set(result['options']), {'--token', '--conn'})
                    self.assertEqual(program.complete(lead + argv, '--tok')['options'],
                                     ('--token',))
            # A parent can be supplied before the future repeated instance,
            # but its sub-option cannot be offered before that parent exists.
            result = program.complete(lead + ['--conn', 'host'], '--')
            self.assertIn('--timeout', result['options'])
            # Required opargs ignore dashes; -- turns options off afterwards.
            self.assertEqual(program.complete(lead + ['--token'], '--')['options'], ())
            self.assertEqual(program.complete(lead + ['--'], '--')['options'], ())
        self.assertEqual(events, [])
        self.assertEqual(direct.run(['--token', 'secret', 'A', 'B', 'C']),
                         ((('A', 'secret', None),), 'B', 'C'))

    @staticmethod
    def repeat(handler):
        def repeated_values(e):
            with e.build(sources):
                while e.var_positional():
                    e.positional('*items', handler, required=False)
                return e()
        return repeated_values

    @staticmethod
    def suffix(handler, width):
        def suffixed(e):
            with e.build(sources):
                e.positional('source', handler)
                for index in range(width):
                    e.positional('tail' + str(index), None)
                return e()
        return suffixed

    def test_multiword_suffix_and_incomplete_repeated_pair(self):
        def handler(e):
            with e.build(sources):
                e.positional('src', handle_sources)
                e.positional('pair', handle_int_float)
                e.positional('label', None)
                return e()
        program = Program(handler)
        self.assertEqual(set(program.complete([])['values']),
                         {('src', '*paths'), ('pair', 'i')})
        self.assertEqual(set(program.complete(['1', '2'])['values']),
                         {('src', '*paths'), ('pair', 'i'), ('pair', 'f'), ('label',)})
        paired = Program(self.suffix(self.repeat(handle_int_float), 1))
        self.assertEqual(paired.complete(['1'])['values'],
                         {('source', '*items', 'f'): float})
        self.assertEqual(paired.run(['1', '2', 'destination']), (((1, 2.0),), 'destination'))
        with self.assertRaises(InputError):
            paired.run(['1', 'destination'])

    def test_partial_repeat_before_command_cursor_uses_the_same_check(self):
        handler = self.suffix(self.repeat(handle_int_float), 1)
        def child(e):
            era = e.era()
            if era:
                with era:
                    handler(era)
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    handle_globals(era)
            e.command('copy', child)
            e.dispatch()
        program = CommandProgram(root)
        result = program.complete(['copy', '1', '-v'])
        self.assertEqual(result['values'], {('source', '*items', 'f'): float})
        self.assertIn('--verbose', result['options'])

    def test_multiple_precommands_before_nested_command(self):
        def settings(host, *, local=False):
            return host, local
        def settings_handler(e):
            with e.build(settings):
                e.option('local', ('--local',), handle_true)
                e.positional('host', None)
                return e()
        def group(e):
            e.command('copy', command_copy)
            e.dispatch()
        def root(e):
            era = e.era()
            if era:
                with era:
                    settings_handler(era)
            era = e.era(share=True)
            if era:
                with era:
                    handle_globals(era)
            e.command('remote', group)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.complete([])['values'], {('host',): str})
        # A command's spelling in the host slot is still the host.
        self.assertEqual(program.complete(['remote'])['commands'], ('remote',))
        self.assertIn('--local', program.complete([])['options'])
        self.assertIn('--verbose', program.complete([])['options'])
        result = program.complete(['--verbose', 'server', 'remote'])
        self.assertEqual(result['commands'], ('copy',))
        self.assertNotIn('--local', result['options'])
        self.assertIn('--verbose', result['options'])
        argv = ['server', '--', 'remote', '--', 'copy', 'A']
        result = program.complete(argv)
        self.assertIn('--verbose', result['options'])
        self.assertEqual(set(result['values']),
                         {('destination',), ('mode',), ('src', '*paths')})
        bound = program.completion_trial_limit
        program.completion_trial_limit = bound + 16
        self.assertEqual(program.complete(argv), result)

    def test_preview_bound_with_nested_repetition_and_wide_suffixes(self):
        # Extending the preview well beyond Discovery's bound must not expose
        # more destinations, names, or available options. No conversions run.
        for element in (handle_string, handle_int_float, handle_words):
            for inner_width in (0, 1, 3):
                inner = self.suffix(self.repeat(element), inner_width)
                for outer_width in (1, 4):
                    handler = self.suffix(self.repeat(inner), outer_width)
                    program = Program(handler)
                    bound = program.completion_trial_limit
                    for count in range(7):
                        argv = ['x'] * count
                        with self.subTest(element=element, inner=inner_width,
                                          outer=outer_width, count=count):
                            expected = program.complete(argv)
                            program.completion_trial_limit = bound + 16
                            try:
                                self.assertEqual(program.complete(argv), expected)
                            finally:
                                program.completion_trial_limit = bound

    def test_command_wrapping_preserves_nested_completion(self):
        handler = NestedAllocationTests.wrap(NestedAllocationTests.rows, receipt=True)
        direct = Program(handler)
        def child(e):
            era = e.era()
            if era:
                with era:
                    handler(era)
        def group(e):
            e.command('copy', child)
            e.dispatch()
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    handle_globals(era)
            e.command('remote', group)
            e.dispatch()
        commands = CommandProgram(root)
        for argv in ([], ['row'], ['row', 'A'], ['row', 'A', 'B']):
            for prefix in ('', '--v'):
                with self.subTest(argv=argv, prefix=prefix):
                    expected = direct.complete(argv, prefix)
                    result = commands.complete(['remote', 'copy', *argv], prefix)
                    self.assertEqual(result['values'], expected['values'])
                    self.assertEqual(result['names'], expected['names'])
                    self.assertEqual(result['commands'], ())
                    self.assertIn('--verbose', result['options'])
                    interleaved = commands.complete(['remote', 'copy', *argv, '-v'], prefix)
                    self.assertEqual(interleaved, result)
        self.assertIn('--verbose', commands.complete(['--', 'remote', '--', 'copy'])['options'])
        result = commands.complete(['remote', 'copy', '--'], '--v')
        self.assertEqual(result['options'], ())
        self.assertTrue(result['values'])

    def test_multiword_opargs_and_optional_boundary_completion(self):
        def values(a, b, c=None):
            return a, b, c
        def option(e):
            with e.build(values):
                e.positional('a', scalar(int, 'a'))
                e.positional('b', scalar(float, 'b'))
                e.positional('c', scalar(str, 'c'), required=False)
                return e()
        def command(*words, values=None, verbose=False):
            return words, values, verbose
        def handler(e):
            with e.build(command):
                e.option('values', ('-q', '--values'), option)
                e.option('verbose', ('-v', '--verbose'), handle_true)
                while e.var_positional():
                    e.positional('*words', None, required=False)
                return e()
        program = Program(handler)
        for argv, name, converter in ((['-q'], 'a', int),
                                      (['-q1'], 'b', float),
                                      (['--values=1'], 'b', float)):
            result = program.complete(argv, '--v')
            self.assertEqual(result['values'], {('values', name): converter})
            self.assertEqual(result['options'], ())
        self.assertEqual(program.complete(['-q1', '2'])['values'], {('values', 'c'): str})
        self.assertIn('--verbose', program.complete(['-q1', '2'], '--v')['options'])
        self.assertEqual(program.complete(['-q1', '2', '-v'])['values'], {('*words',): str})
        self.assertEqual(program.complete(['-q1', '2', '--'])['options'], ())
        # Required -- is data, not a delimiter, even during completion.
        self.assertIn('--verbose', program.complete(['-q', '--', '2'])['options'])


class ConfigurationTests(unittest.TestCase):
    def test_explicit_option_replaces_configured_occurrence(self):
        events = []
        def connection(host='localhost', *, timeout=0):
            events.append((host, timeout))
            return host, timeout
        def conn(e):
            with e.build(connection, 'conn'):
                e.option('timeout', ('--timeout',), scalar(int, 'timeout'))
                e.positional('host', None, required=False)
                return e()
        def handler(e):
            with e.build(lambda conn=None: conn):
                e.option('conn', ('--conn',), conn)
                return e()
        program = Program(handler)
        for configured in ({'host': 'configured', 'timeout': 9},
                           {'host': 'configured', 'unknown': 'discarded'}, None):
            config = {'conn': configured}
            self.assertEqual(program.run(['--conn', '--timeout', '5'], config=config),
                             ('localhost', 5))
        config = {'conn': {'host': 'configured', 'timeout': 9}}
        self.assertEqual(program.run([], config=config), ('configured', 9))
        self.assertEqual(program.run(['--conn'], config=config), ('localhost', 0))
        self.assertEqual(program.run(['--conn', 'foo', '--conn', 'bar', '--timeout', '5'],
                                     config=config), ('bar', 5))
        with self.assertRaises(InputError):
            program.run(['--timeout', '5'], config=config)
        events.clear()
        self.assertNotIn('--timeout', program.complete([], '--', config=config)['options'])
        self.assertIn('--timeout', program.complete(['--conn'], '--', config=config)['options'])
        self.assertEqual(events, [])

    def test_replacement_discards_required_inputs_and_configured_repetitions(self):
        def required(e):
            with e.build(lambda host: host, 'conn'):
                e.positional('host', None)
                return e()
        def repeated_hosts(e):
            with e.build(lambda *hosts: hosts, 'conn'):
                while e.var_positional():
                    e.positional('*hosts', scalar(str, 'host'), required=False)
                return e()
        def handler(e):
            with e.build(lambda conn=None: conn):
                e.option('conn', ('--conn',), converter)
                return e()
        converter = required
        with self.assertRaises(InputError):
            Program(handler).run(['--conn'], config={'conn': {'host': 'configured'}})
        converter = repeated_hosts
        program = Program(handler)
        config = {'conn': {'hosts': ['configured']}}
        self.assertEqual(program.run([], config=config), ('configured',))
        self.assertEqual(program.run(['--conn'], config=config), ())
        self.assertEqual(program.run(['--conn', 'new'], config=config), ('new',))

    def test_typed_flag_can_be_a_positional_converter(self):
        def result(flag):
            return flag
        def handler(e):
            with e.build(result):
                e.positional('flag', scalar(bool, 'flag'))
                return e()
        self.assertIs(Program(handler).from_mapping({'flag': False}).run(), False)
        self.assertEqual(Program(handle_globals).run(['-v'], config={'verbose': False}),
                         ('globals', True))

    def test_nested_mapping_matches_cli_and_preserves_false(self):
        program = Program(handle_cmd)
        config = {'a': 'a', 'b': {'i': 1, 'f': 2.5}, 'verbose': False, 'number': 4}
        self.assertEqual(program.from_mapping(config).run(),
                         ('cmd', 'a', (1, 2.5), None, False, 4))
        self.assertEqual(program.run(['a', '1', '2.5', '-n4']),
                         program.from_mapping(config).run())
        with self.assertRaisesRegex(InputError, 'boolean'):
            Program(handle_globals).from_mapping({'verbose': 'false'}).run()

    def test_positional_only_overlay_and_no_skipping(self):
        def bruiser(a, b, c, /, d=0, e=0):
            return a, b, c, d, e
        def handler(executor):
            with executor.build(bruiser):
                executor.positional('a', scalar(int, 'a'))
                executor.positional('b', scalar(int, 'b'))
                executor.positional('c', scalar(int, 'c'))
                executor.positional('d', scalar(int, 'd'), required=False)
                executor.positional('e', scalar(int, 'e'), required=False)
                return executor()
        program = Program(handler)
        config = {'c': 50, 'd': 80, 'e': 100}
        self.assertEqual(program.run(['10', '30'], config=config), (10, 30, 50, 80, 100))
        self.assertEqual(program.run(['10', '30', '70'], config=config), (10, 30, 70, 80, 100))
        with self.assertRaisesRegex(InputError, 'missing argument'):
            program.from_mapping(config)
        with self.assertRaisesRegex(InputError, 'missing argument'):
            program.run(['10', '30'], config={'a': 50})
        with self.assertRaisesRegex(InputError, 'unfilled positional gap'):
            program.run(['10', '30', '50'], config={'e': 100})

    def test_cli_overrides_bad_values_without_losing_other_config(self):
        program = Program(handle_cmd)
        config = {'a': 'old', 'b': {'i': 'invalid', 'f': 4.5}, 'number': 'invalid'}
        self.assertEqual(program.run(['new', '3', '-n7'], config=config),
                         ('cmd', 'new', (3, 4.5), None, False, 7))

    def test_numeric_inputs_are_typed_and_raw_values_are_not_stringified(self):
        for value in ('4', True, 4.5):
            with self.subTest(value=value), self.assertRaisesRegex(InputError, 'expected int'):
                Program(handle_int).from_mapping({'s': value}).run()
        marker = object()
        self.assertIs(Program(handle_string).from_mapping({'s': marker}).run(), marker)

    def test_no_flattening_or_unknown_keys(self):
        program = Program(handle_cmd)
        for config in ({'i': 1}, {'b': {'typo': 1}}, {'b': 1}):
            with self.subTest(config=config), self.assertRaises(InputError):
                program.run(['a', '1', '2'], config=config)

    def test_configured_suffix_keeps_its_input_slot(self):
        program = Program(handle_copy)
        self.assertEqual(program.run([], config={'destination': 'backup'}), ((), 'backup', 'normal'))
        self.assertEqual(program.run(['A'], config={'destination': 'backup'}), ((), 'A', 'normal'))
        self.assertEqual(program.run(['A', 'B'], config={'destination': 'backup'}), ((), 'A', 'B'))

    def test_configured_repetition_and_argv_append(self):
        program = Program(handle_words)
        mapping = {'words': [{'s': 'a', 'bold': True}, {'s': 'b', 'bold': False}]}
        first = program.from_mapping(mapping)
        second = program.from_mapping(mapping)
        self.assertEqual(first.run(), (('a', True), ('b', False)))
        self.assertEqual(second.run(), first.run())
        self.assertEqual(mapping, {'words': [{'s': 'a', 'bold': True}, {'s': 'b', 'bold': False}]})
        self.assertEqual(Program(handle_sources).from_mapping({'paths': ['a', 'b']}).run(), ('a', 'b'))
        self.assertEqual(program.run(['c'], config=mapping),
                         (('a', True), ('b', False), ('c', False)))
        self.assertEqual(program.run(['--bold', 'c'], config=mapping),
                         (('a', True), ('b', False), ('c', True)))
        with self.assertRaisesRegex(InputError, 'list or tuple'):
            program.from_mapping({'words': 'a'})

    def test_configured_args_do_not_shift_argv(self):
        def command(a, b, c, *args):
            return a, b, c, args
        def handler(e):
            with e.build(command):
                for name in ('a', 'b', 'c'):
                    e.positional(name, None)
                while e.var_positional():
                    e.positional('*args', None, required=False)
                return e()
        config = {'a': '1', 'b': '2', 'c': '3', 'args': ['4', '5', '6']}
        program = Program(handler)
        for argv, expected in (([], ('1', '2', '3', ('4', '5', '6'))),
                               (['x', 'y'], ('x', 'y', '3', ('4', '5', '6'))),
                               (['x', 'y', 'z', 'w'], ('x', 'y', 'z', ('4', '5', '6', 'w')))):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv, config=config), expected)
                self.assertEqual(program.run(argv, config=config), expected)
        self.assertEqual(config['args'], ['4', '5', '6'])
        config = {'paths': ['configured']}
        self.assertEqual(Program(handle_copy).run(['A', 'B', 'C'], config=config),
                         (('configured', 'A'), 'B', 'C'))

    def test_configured_repeat_does_not_supply_an_argv_instances_required_option(self):
        item = RequiredOptionTests.item_handler([])
        handler = CompletionCoverageTests.repeat(item)
        config = {'items': [{'name': 'old', 'token': 'configured'}]}
        program = Program(handler)
        self.assertEqual(program.run(['--token', 'new-token', 'new'], config=config),
                         (('old', 'configured'), ('new', 'new-token')))
        with self.assertRaisesRegex(InputError, 'missing option'):
            program.run(['new'], config=config)

    def test_configured_typed_repetition_and_recursive_elements(self):
        integers = Program(CompletionCoverageTests.repeat(scalar(int, 'number')))
        self.assertEqual(integers.run(['3'], config={'items': [1, 2]}), (1, 2, 3))
        for value in ('bad', True):
            with self.subTest(value=value), self.assertRaises(InputError):
                integers.run(['3'], config={'items': [value]})
        pairs = Program(CompletionCoverageTests.repeat(handle_int_float))
        config = {'items': [{'i': 1, 'f': 2.5}]}
        self.assertEqual(pairs.run(['3', '4.5'], config=config), ((1, 2.5), (3, 4.5)))
        with self.assertRaises(InputError):
            pairs.run(['3'], config=config)
        result = pairs.complete([], config=config)
        self.assertEqual(result['names'], {('*items', 'i'): 'i'})

    def test_nested_repeat_mapping_uses_same_handlers(self):
        def children_handler(e):
            with e.build(words, 'children'):
                while e.var_positional():
                    e.positional('*words', handle_word, required=False)
                return e()
        def row(name, children):
            return name, children
        def row_handler(e):
            with e.build(row):
                e.positional('name', None)
                e.positional('children', children_handler)
                return e()
        def rows_handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*rows', row_handler, required=False)
                return e()
        mapping = {'rows': [{'name': 'one', 'children': {'words': [{'s': 'a'}]}},
                            {'name': 'two', 'children': {'words': [{'s': 'b', 'bold': True}]}}]}
        self.assertEqual(Program(rows_handler).from_mapping(mapping).run(),
                         (('one', (('a', False),)), ('two', (('b', True),))))

    def test_configured_optional_child_can_be_conjured_by_option(self):
        def connection(host='localhost', *, timeout=1):
            return host, timeout
        def connection_handler(e):
            with e.build(connection, 'conn'):
                e.option('timeout', ('--timeout',), scalar(int, 'timeout'))
                e.positional('host', None, required=False)
                return e()
        def command(conn=None):
            return conn
        def handler(e):
            with e.build(command):
                e.positional('conn', connection_handler, required=False)
                return e()
        self.assertEqual(Program(handler).run(['--timeout', '3'], config={'conn': {'host': 'server'}}),
                         ('server', 3))

    def test_config_conversion_is_deferred_and_only_runs_once(self):
        events = []
        def converter(value):
            events.append(value)
            return value * 2
        def handler(e):
            with e.build(converter):
                e.positional(None, e.argument('value'))
                return e()
        call = Program(handler).from_mapping({'value': 3})
        self.assertEqual(events, [])
        self.assertEqual(call.run(), 6)
        self.assertEqual(call.run(), 6)
        self.assertEqual(events, [3])


class OptionLifecycleTests(unittest.TestCase):
    def test_config_option_uses_bound_method_and_same_finalization(self):
        for base in (Option, MultiOption):
            program, _, events = self.fixture(base)
            config = {'record': {'pair': {'i': 1, 'f': 2.5}, 'label': 'configured'}}
            call = program.from_mapping(config)
            self.assertEqual([e[0] for e in events], ['init'])
            self.assertEqual(call.run(), (((1, 2.5), 'configured'),))
            self.assertEqual([e[0] for e in events], ['init', 'option', 'finalize'])
            self.assertEqual(program.run(['-r', '3', '4'], config=config),
                             (((3, 4.0), None),))

    def fixture(self, base=Option):
        events = []
        class Record(base):
            def __init__(self):
                self.values = []
                events.append(('init', self))
            def option(self, pair, *, label=None):
                events.append(('option', self, pair, label))
                if pair[0] < 0:
                    raise ValueError('negative record')
                self.values.append((pair, label))
            def __call__(self):
                events.append(('finalize', self))
                return tuple(self.values)
        def record(e):
            receiver = e.instantiate(Record)
            with e.build(receiver, 'record'):
                e.option('label', ('--label',), scalar(str, 'label'))
                e.positional('pair', pair_arguments('pair'))
                return e()
        def command(*, record=None):
            return record
        def handler(e):
            with e.build(command):
                e.option('record', ('--record', '-r'), record)
                return e()
        return Program(handler), record, events

    def test_option_constructs_each_but_finalizes_only_survivor(self):
        program, _, events = self.fixture()
        call = program.prepare(['-r', '1', '2', '--label', 'old', '-r', '3', '4'])
        self.assertEqual([e[0] for e in events], ['init', 'init'])
        self.assertEqual(call.run(), (((3, 4.0), None),))
        self.assertEqual([e[0] for e in events], ['init', 'init', 'option', 'option', 'finalize'])
        self.assertIs(events[-1][1], events[1][1])
        call.run()
        self.assertEqual(len(events), 5)

    def test_multioption_shares_receiver_and_preserves_occurrence_order(self):
        program, _, events = self.fixture(MultiOption)
        result = program.run(['-r', '1', '2', '--label', 'a', '-r', '3', '4', '--label', 'b'])
        self.assertEqual(result, (((1, 2.0), 'a'), ((3, 4.0), 'b')))
        self.assertEqual([e[0] for e in events], ['init', 'option', 'option', 'finalize'])
        self.assertTrue(all(event[1] is events[0][1] for event in events))

    def test_replaced_option_still_validates(self):
        for base in (Option, MultiOption):
            program, _, events = self.fixture(base)
            with self.assertRaisesRegex(InputError, 'negative record'):
                program.run(['-r', '-1', '2', '-r', '3', '4'])
            self.assertNotIn('finalize', [e[0] for e in events])

    def test_description_never_constructs_or_calls_option(self):
        for base in (Option, MultiOption):
            program, _, events = self.fixture(base)
            program.usage()
            program.complete(['-r'])
            program.complete(['-r', '1', '2', '--label'])
            self.assertEqual(events, [])

    def test_multioption_is_per_repeated_owner_and_per_run(self):
        _, record, events = self.fixture(MultiOption)
        def word(s, *, record=None):
            return s, record
        def word_handler(e):
            with e.build(word):
                e.option('record', ('-r',), record)
                e.positional('s', None)
                return e()
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', word_handler, required=False)
                return e()
        program = Program(handler)
        argv = ['-r', '1', '2', 'a', '-r', '3', '4', 'b', '-r', '5', '6']
        expected = (('a', (((1, 2.0), None),)),
                    ('b', (((3, 4.0), None), ((5, 6.0), None))))
        self.assertEqual(program.run(argv), expected)
        receivers = [e[1] for e in events if e[0] == 'init']
        self.assertEqual(len(receivers), 2)
        self.assertIsNot(receivers[0], receivers[1])
        self.assertEqual(program.run(argv), expected)
        self.assertEqual(len([e for e in events if e[0] == 'init']), 4)

    def test_late_shared_multioption_finishes_before_child_command(self):
        program, _, events = self.fixture(MultiOption)
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    program.handler(era)
            e.command('commit', command_commit)
            e.dispatch()
        command = CommandProgram(root)
        command.complete(['commit', '-r'])
        self.assertEqual(events, [])
        self.assertEqual(command.run(['-r', '1', '2', 'commit', '-r', '3', '4']),
                         [(((1, 2.0), None), ((3, 4.0), None)), ('commit', None)])
        self.assertEqual([e[0] for e in events], ['init', 'option', 'option', 'finalize'])


class RequiredOptionTests(unittest.TestCase):
    @staticmethod
    def item_handler(events):
        def item(name, *, token):
            events.append((name, token))
            return name, token
        def token(text):
            events.append(('convert', text))
            return text
        def handler(e):
            with e.build(item):
                e.option('token', ('--token', '-t'), scalar(token, 'token'), required=True)
                e.positional('name', None)
                return e()
        return handler

    def test_required_option_is_structural_and_has_aliases(self):
        events = []
        program = Program(self.item_handler(events))
        with self.assertRaisesRegex(InputError, 'missing option --token or -t'):
            program.prepare(['a'])
        self.assertEqual(events, [])
        for argv in (['--token', 'secret', 'a'], ['a', '-tsecret']):
            self.assertEqual(program.run(argv), ('a', 'secret'))
        self.assertIn('--token|-t <token>', program.usage())
        self.assertNotIn('[--token', program.usage())

    def test_each_repeated_instance_owes_its_own_option(self):
        import appeal
        events = []
        item = self.item_handler(events)
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', item, required=False)
                return e()
        program = Program(handler)
        app = appeal.Appeal(default_mappings=None)
        def production_item(name, *, token: str):
            return name, token
        @app.command()
        def upload(*items: production_item):
            return items
        cases = (
            ([], ()),
            (['--token', 'first', 'a', '--token', 'second', 'b'],
             (('a', 'first'), ('b', 'second'))),
            (['--token', 'first', 'a', 'b', '--token', 'second'],
             (('a', 'first'), ('b', 'second'))),
            (['a', '--token', 'first'], (('a', 'first'),)),
            (['--token', 'first', 'a', 'b'], None),
            (['a', '--token', 'second', 'b'], None),
            (['a', 'b', '--token', 'second'], None),
            (['--token', 'first', '--token', 'second', 'a', 'b'], None),
            (['a', 'b'], None),
        )
        for argv, expected in cases:
            events.clear()
            with self.subTest(argv=argv):
                if expected is None:
                    with self.assertRaisesRegex(InputError, 'missing option'):
                        program.run(argv)
                    with self.assertRaises(appeal.UsageError):
                        app.process(['upload', *argv])
                    self.assertEqual(events, [])
                else:
                    self.assertEqual(program.run(argv), expected)
                    self.assertEqual(app.process(['upload', *argv]), expected)
        events.clear()
        self.assertIn('--token', program.complete(['a', 'b'], '--')['options'])
        self.assertEqual(events, [])
        self.assertEqual(program.argument_counts, frozenset({0}))
        self.assertEqual(program.var_positional_argument_counts, frozenset({1}))

    def test_omitted_optional_converter_owes_nothing(self):
        events = []
        item = self.item_handler(events)
        def command(item=None):
            return item
        def handler(e):
            with e.build(command):
                e.positional('item', item, required=False)
                return e()
        program = Program(handler)
        self.assertIsNone(program.run([]))
        with self.assertRaisesRegex(InputError, 'missing option'):
            program.run(['a'])
        self.assertEqual(events, [])
        self.assertEqual(program.run(['a', '-t', 'secret']), ('a', 'secret'))

    def test_false_config_values_satisfy_required_options(self):
        for converter, value in ((str, ''), (int, 0), (bool, False)):
            def command(*, token):
                return token
            def handler(e):
                with e.build(command):
                    e.option('token', ('--token',), scalar(converter, 'token'), required=True)
                    return e()
            program = Program(handler)
            with self.subTest(value=value):
                self.assertEqual(program.run([], config={'token': value}), value)
                with self.assertRaisesRegex(InputError, 'missing option'):
                    program.run([])

    def test_config_requirements_are_per_repeated_instance(self):
        events = []
        item = self.item_handler(events)
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', item, required=False)
                return e()
        program = Program(handler)
        config = {'words': [{'name': 'a', 'token': 'first'}, {'name': 'b'}]}
        with self.assertRaisesRegex(InputError, 'missing option'):
            program.from_mapping(config)
        self.assertEqual(events, [])
        config['words'][1]['token'] = 'second'
        self.assertEqual(program.from_mapping(config).run(), (('a', 'first'), ('b', 'second')))

    def test_discarded_option_occurrence_still_owes_required_suboption(self):
        events = []
        item = self.item_handler(events)
        def command(*, item=None):
            return item
        def handler(e):
            with e.build(command):
                e.option('item', ('--item',), item)
                return e()
        program = Program(handler)
        with self.assertRaisesRegex(InputError, 'missing option'):
            program.run(['--item', 'a', '--item', 'b', '--token', 'second'])
        self.assertEqual(events, [])
        self.assertEqual(program.run(['--item', 'a', '--token', 'first',
                                      '--item', 'b', '--token', 'second']), ('b', 'second'))

    def test_shared_required_option_can_be_supplied_after_command(self):
        events = []
        def globals(*, token):
            events.append(token)
            return token
        def command():
            events.append('go')
        child = ApplicationTests.command(command)
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    with era.build(globals) as call:
                        call.option('token', ('--token',), scalar(str, 'token'), required=True)
                        call()
            e.command('go', child)
            e.dispatch()
        program = CommandProgram(root)
        self.assertIn('--token', program.complete(['go'], '--')['options'])
        with self.assertRaisesRegex(InputError, 'missing option'):
            program.run(['go'])
        self.assertEqual(events, [])
        program.run(['go', '--token', 'secret'])
        self.assertEqual(events, ['secret', 'go'])


class UnboundedOpargTests(unittest.TestCase):
    @staticmethod
    def wrap(option_handler):
        def command(*words, batch=None, verbose=False):
            return words, batch, verbose
        def handler(e):
            with e.build(command):
                e.option('batch', ('-b', '--batch'), option_handler)
                e.option('verbose', ('-v', '--verbose'), handle_true)
                while e.var_positional():
                    e.positional('*words', None, required=False)
                return e()
        return handler

    def test_stops_at_option_dashdash_or_end(self):
        program = Program(self.wrap(handle_sources))
        for argv, expected in (
            ([], ((), None, False)),
            (['-b'], ((), (), False)),
            (['-b', 'a', 'b'], ((), ('a', 'b'), False)),
            (['-b', 'a', '-v', 'tail'], (('tail',), ('a',), True)),
            (['-b', 'a', '--', 'tail', '-v'], (('tail', '-v'), ('a',), False)),
            (['-ba', 'b', '-v'], ((), ('a', 'b'), True)),
            (['--batch=a', 'b'], ((), ('a', 'b'), False)),
            (['--batch=--', '-v'], ((), ('--',), True)),
            (['-b=v', '-v'], ((), ('=v',), True)),
            (['-b-v', 'a'], ((), ('-v', 'a'), False)),
            (['-b', '-1_000', '-.5', '-1e9999', '-'],
             ((), ('-1_000', '-.5', '-1e9999', '-'), False)),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv), expected)
        with self.assertRaisesRegex(InputError, 'unknown option'):
            program.run(['-b', 'a', '--typo'])

    def test_repeated_pairs_require_the_second_oparg(self):
        def pair(a, b):
            return a, b
        def pair_handler(e):
            with e.build(pair):
                e.positional('a', None)
                e.positional('b', None)
                return e()
        def pairs(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', pair_handler, required=False)
                return e()
        program = Program(self.wrap(pairs))
        self.assertEqual(program.run(['-b', 'a', '-v', 'c', '--']),
                         ((), (('a', '-v'), ('c', '--')), False))
        self.assertEqual(program.run(['-b', 'a', 'b', '-v']),
                         ((), (('a', 'b'),), True))
        self.assertEqual(program.run(['-ba', 'b', 'c', 'd']),
                         ((), (('a', 'b'), ('c', 'd')), False))
        with self.assertRaises(InputError):
            program.run(['-b', 'a'])
        self.assertEqual(program.complete(['-b', 'a'], '-')['options'], ())
        self.assertEqual(program.complete(['-b', 'a', 'b'], '-')['options'],
                         ('-b', '--batch', '-v', '--verbose'))

    def test_prefix_and_reserved_suffix_use_normal_allocation(self):
        def transfer(prefix, src, destination, mode='normal'):
            return prefix, src, destination, mode
        def option(e):
            with e.build(transfer):
                e.positional('prefix', None)
                e.positional('src', handle_sources)
                e.positional('destination', None)
                e.positional('mode', None, required=False)
                return e()
        program = Program(self.wrap(option))
        for argv, expected in (
            (['-b', 'A', 'B'], ('A', (), 'B', 'normal')),
            (['-b', 'A', 'B', 'C'], ('A', (), 'B', 'C')),
            (['-b', 'A', 'B', 'C', 'D'], ('A', ('B',), 'C', 'D')),
            (['-b', '--', '-v'], ('--', (), '-v', 'normal')),
            (['-b', 'A', 'B', '-v'], ('A', (), 'B', 'normal')),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv)[1], expected)
        self.assertEqual(program.run(['-b', 'A', 'B', '--', 'tail']),
                         (('tail',), ('A', (), 'B', 'normal'), False))
        with self.assertRaises(InputError):
            program.run(['-b', 'A'])
        # Completion includes every possible allocation of the cursor.
        self.assertEqual(set(program.complete(['-b', 'A', 'B'])['names'].values()),
                         {'paths', 'destination', 'mode'})

    def test_two_independent_unbounded_options(self):
        def command(*words, first=None, second=None):
            return words, first, second
        def handler(e):
            with e.build(command):
                e.option('first', ('-a',), handle_sources)
                e.option('second', ('-b',), handle_sources)
                while e.var_positional():
                    e.positional('*words', None, required=False)
                return e()
        program = Program(handler)
        self.assertEqual(program.run(['-a1', '2', '-b3', '4', '--', 'tail']),
                         (('tail',), ('1', '2'), ('3', '4')))
        self.assertEqual(program.run(['-a', '-b']), ((), (), ()))

    def test_repeated_converter_suboption_ends_collection(self):
        def word(text, *, bold=False):
            return text, bold
        def element(e):
            with e.build(word):
                e.option('bold', ('--bold',), handle_true)
                e.positional('text', None)
                return e()
        def batch(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', element, required=False)
                return e()
        program = Program(self.wrap(batch))
        self.assertEqual(program.run(['-b', 'a', 'b', '--bold', 'tail']),
                         (('tail',), (('a', False), ('b', True)), False))
        self.assertIn('--bold', program.complete(['-b', 'a'], '--')['options'])
        with self.assertRaises(InputError):
            program.run(['-b', '--bold'])

    def test_nested_unbounded_suboption_and_config(self):
        def batch(*values, labels=None):
            return values, labels
        def labels(e):
            with e.build(sources, 'labels'):
                while e.var_positional():
                    e.positional('*paths', None, required=False)
                return e()
        def batch_handler(e):
            with e.build(batch, 'batch'):
                e.option('labels', ('--labels',), labels)
                while e.var_positional():
                    e.positional('*values', None, required=False)
                return e()
        program = Program(self.wrap(batch_handler))
        self.assertEqual(program.run(['-b', 'a', '--labels', 'x', 'y', '-v']),
                         ((), (('a',), ('x', 'y')), True))
        self.assertEqual(program.from_mapping({'batch': {'values': ['a'],
                                                        'labels': {'paths': ['x']}}}).run(),
                         ((), (('a',), ('x',)), False))

    def test_shared_option_uses_current_commands_dash_state(self):
        def global_options(*, batch=None):
            return batch
        def command(*, verbose=False):
            return verbose
        def child(e):
            era = e.era()
            if era:
                with era:
                    with era.build(command) as call:
                        call.option('verbose', ('-v',), handle_true)
                        call()
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    with era.build(global_options) as call:
                        call.option('batch', ('-b',), handle_sources)
                        call()
            e.command('go', child)
            e.dispatch()
        program = CommandProgram(root)
        for spelling in (['-b', 'a'], ['-ba']):
            with self.subTest(spelling=spelling):
                self.assertEqual(program.run(['--', 'go', *spelling, '-v']), [('a',), True])

    def test_allocation_matches_positional_use_of_same_handler(self):
        for handler in (handle_sources, handle_copy,
                        NestedAllocationTests.wrap(handle_copy, receipt=True),
                        NestedAllocationTests.rows):
            positional = Program(handler)
            option = Program(self.wrap(handler))
            for count in range(20):
                argv = [str(i) for i in range(count)]
                try:
                    expected = positional.run(argv)
                except InputError:
                    with self.subTest(handler=handler.__name__, count=count):
                        with self.assertRaises(InputError):
                            option.run(['-b', *argv])
                else:
                    with self.subTest(handler=handler.__name__, count=count):
                        self.assertEqual(option.run(['-b', *argv])[1], expected)

    def test_termination_at_command_boundary(self):
        def second(*, verbose=False):
            return verbose
        def second_handler(e):
            era = e.era()
            if era:
                with era:
                    with era.build(second) as call:
                        call.option('verbose', ('-v',), handle_true)
                        call()
        def first(*, batch=None):
            return batch
        def first_handler(e):
            era = e.era()
            if era:
                with era:
                    with era.build(first) as call:
                        call.option('batch', ('-b',), handle_sources)
                        call()
        def root(e):
            e.command('first', first_handler)
            e.command('second', second_handler)
            e.dispatch(repeat=True)
        program = CommandProgram(root)
        self.assertEqual(program.run(['first', '-b', 'a', '--', 'second', '-v']),
                         [('a',), True])
        self.assertEqual(program.run(['first', '-b', 'a', 'second']), [('a', 'second')])

    def test_repeated_occurrences_validate_but_only_last_finalizes(self):
        for base in (Option, MultiOption):
            events = []
            class Record(base):
                def __init__(self):
                    events.append('init')
                    self.rows = []
                def option(self, *values):
                    events.append(('option', values))
                    if 'bad' in values:
                        raise ValueError('bad value')
                    self.rows.append(values)
                def __call__(self):
                    events.append('finalize')
                    return self.rows
            def record(e):
                receiver = e.instantiate(Record)
                with e.build(receiver):
                    while e.var_positional():
                        e.positional('*values', None, required=False)
                    return e()
            program = Program(self.wrap(record))
            program.usage()
            program.complete(['-b', 'a'])
            self.assertEqual(events, [])
            result = program.run(['-b', 'a', '-b', 'b', 'c'])[1]
            self.assertEqual(result, [('b', 'c')] if base is Option else [('a',), ('b', 'c')])
            self.assertEqual(events.count('init'), 2 if base is Option else 1)
            self.assertEqual(events.count('finalize'), 1)
            events.clear()
            with self.assertRaises(InputError):
                program.run(['-b', 'bad', '-b', 'good'])
            self.assertNotIn('finalize', events)


class MakeJobsTests(unittest.TestCase):
    @staticmethod
    def handler(converter=int):
        def value(e):
            with e.build(converter) as call:
                call.positional(None, call.argument('s'))
                return call()
        def jobs(count=None):
            return count
        def jobs_handler(e):
            with e.build(jobs) as call:
                call.positional('count', value, required=False)
                return call()
        def make(*targets, jobs=1, verbose=False):
            return targets, jobs, verbose
        def handler(e):
            with e.build(make) as call:
                call.option('jobs', ('-j', '--jobs'), jobs_handler)
                call.option('verbose', ('-v', '--verbose'), handle_true)
                while call.var_positional():
                    call.positional('*targets', None, required=False)
                return call()
        return handler

    def test_optional_oparg_with_targets_and_bundles(self):
        program = Program(self.handler())
        for argv, expected in (
                ([], ((), 1, False)),
                (['all', '-j'], (('all',), None, False)),
                (['-j', '4', 'all'], (('all',), 4, False)),
                (['-vj4', 'all'], (('all',), 4, True)),
                (['-vvj', '4', 'all'], (('all',), 4, True)),
                (['-vj'], ((), None, True)),
                (['-j-3'], ((), -3, False)),
                (['-j', '-3'], ((), -3, False)),
                (['--', '-j4'], (('-j4',), 1, False))):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv), expected)

    def test_opargs_never_guess_from_spelling_or_conversion(self):
        for argv in (['-j', 'all'],
                     ['-jbad'], ['-j=4'], ['-jv']):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                Program(self.handler()).run(argv)
        program = Program(self.handler(str))
        self.assertEqual(program.run(['-j=4']), ((), '=4', False))
        self.assertEqual(program.run(['-jv']), ((), 'v', False))
        self.assertEqual(program.run(['-j', '--verbose']), ((), None, True))
        self.assertEqual(program.run(['-j', '--', 'all']), (('all',), None, False))

    def test_every_occurrence_converts_even_when_bare_last_one_wins(self):
        converted = []
        def convert(text):
            converted.append(text)
            return int(text)
        call = Program(self.handler(convert)).prepare(['-j2', '-j', '4', '-j'])
        self.assertEqual(converted, [])
        self.assertEqual(call.run(), ((), None, False))
        self.assertEqual(converted, ['2', '4'])
        call.run()
        self.assertEqual(converted, ['2', '4'])
        with self.assertRaises(InputError):
            Program(self.handler()).run(['-jbad', '-j4'])

    def test_attached_oparg_with_reserved_destination(self):
        make = self.handler()
        def copy(build, destination):
            return build, destination
        def handler(e):
            with e.build(copy) as call:
                call.positional('build', make)
                call.positional('destination', None)
                return call()
        program = Program(handler)
        self.assertEqual(program.run(['-vj4', 'all', 'dest']),
                         ((('all',), 4, True), 'dest'))
        self.assertEqual(program.run(['all', 'dest', '-j']),
                         ((('all',), None, False), 'dest'))
        self.assertEqual(program.complete(['-vj'])['values'],
                         {('build', 'jobs', 'count'): int})

    def test_completion_before_and_after_attached_oparg(self):
        program = Program(self.handler())
        for argv in (['-j'], ['-vj']):
            result = program.complete(argv)
            self.assertEqual(result['values'], {('jobs', 'count'): int})
            self.assertIn('--verbose', result['options'])
        for argv in (['-j4'], ['-vj4'], ['all', '-j4']):
            result = program.complete(argv)
            self.assertEqual(result['values'], {('*targets',): str})
            self.assertIn('-j', result['options'])

    def test_required_and_optional_oparg_boundaries(self):
        def query(a, b=None, c=None):
            return a, b, c
        def query_handler(e):
            with e.build(query) as call:
                call.positional('a', None)
                call.positional('b', None, required=False)
                call.positional('c', None, required=False)
                return call()
        def command(*words, query=None, verbose=False, five=False):
            return words, query, verbose, five
        def handler(e):
            with e.build(command) as call:
                call.option('query', ('-q', '--query'), query_handler)
                call.option('verbose', ('-v', '--verbose'), handle_true)
                call.option('five', ('-5',), handle_true)
                while call.var_positional():
                    call.positional('*words', None, required=False)
                return call()
        program = Program(handler)
        for argv, expected in (
                (['-q1', '2', '3'], ((), ('1', '2', '3'), False, False)),
                (['--query=1', '2', '3'], ((), ('1', '2', '3'), False, False)),
                (['-q=1', '2'], ((), ('=1', '2', None), False, False)),
                (['--query=', '2'], ((), ('', '2', None), False, False)),
                (['-q', '--', '-v'], ((), ('--', None, None), True, False)),
                (['-q1', '--', '2', '-v'], (('2', '-v'), ('1', None, None), False, False)),
                (['-q1', '-v', '2'], (('2',), ('1', None, None), True, False)),
                (['-q', '-5'], ((), ('-5', None, None), False, False)),
                (['-q1', '-5'], ((), ('1', None, None), False, True)),
                (['-q1', '-6'], ((), ('1', '-6', None), False, False)),
                (['--query=-v'], ((), ('-v', None, None), False, False))):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv), expected)
        with self.assertRaises(InputError):
            program.run(['-q1', '--unknown'])
        self.assertEqual(program.complete(['-q'])['options'], ())
        self.assertIn('--verbose', program.complete(['-q1'])['options'])

    def test_bundled_recursive_opargs(self):
        def command(*, verbose=False, pair=None):
            return verbose, pair
        def handler(e):
            with e.build(command) as call:
                call.option('verbose', ('-v',), handle_true)
                call.option('pair', ('-p',), pair_arguments('pair'))
                return call()
        program = Program(handler)
        self.assertEqual(program.run(['-vp3', '4.5']), (True, (3, 4.5)))
        self.assertEqual(program.complete(['-vp3'])['values'], {('pair', 'f'): float})
        with self.assertRaises(InputError):
            program.run(['-vp3'])

    def test_shared_attached_option_keeps_precommand_owner(self):
        def jobs(count=None):
            return count
        def jobs_handler(e):
            with e.build(jobs) as call:
                call.positional('count', scalar(int, 'count'), required=False)
                return call()
        def settings(*, jobs=1):
            return 'settings', jobs
        def child(e):
            era = e.era()
            if era:
                with era:
                    handle_sources(era)
        def root(e):
            era = e.era(share=True)
            if era:
                with era:
                    with era.build(settings) as call:
                        call.option('jobs', ('-j',), jobs_handler)
                        call()
            e.command('make', child)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.run(['make', '-j4', 'all']),
                         [('settings', 4), ('all',)])
        self.assertEqual(program.complete(['make', '-j'])['values'],
                         {('jobs', 'count'): int})


class RepeatedOwnershipTests(unittest.TestCase):
    @staticmethod
    def program(*, pair=False, trailing=False):
        def connection(host, *, timeout=0):
            return host, timeout
        def connection_handler(e):
            with e.build(connection) as call:
                call.option('timeout', ('--timeout',), scalar(int, 'timeout'))
                call.positional('host', None)
                return call()
        def word(s, t='', *, conn=None):
            return (s, t, conn) if pair else (s, conn)
        def element(e):
            with e.build(word) as call:
                call.option('conn', ('--conn',), connection_handler)
                call.positional('s', None)
                if pair:
                    call.positional('t', None)
                return call()
        def repeated(e):
            with e.build(words) as call:
                while call.var_positional():
                    call.positional('*words', element, required=False)
                return call()
        def target(items, destination):
            return items, destination
        def handler(e):
            with e.build(target) as call:
                call.positional('items', repeated)
                call.positional('destination', None)
                return call()
        return Program(handler if trailing else repeated)

    def test_suboption_inside_multiword_instance(self):
        self.assertEqual(self.program(pair=True).run(
            ['--conn', 'host', 'a', '--timeout', '7', 'b', 'c', 'd']),
            (('a', 'b', ('host', 7)), ('c', 'd', None)))

    def test_suboption_after_reserved_suffix(self):
        program = self.program(trailing=True)
        self.assertEqual(program.run(['--conn', 'host', 'a', 'dest', '--timeout', '7']),
                         ((('a', ('host', 7)),), 'dest'))
        with self.assertRaises(InputError):
            program.run(['--conn', 'host', 'a', 'b', 'dest', '--timeout', '7'])

    def test_parent_cannot_be_borrowed_or_declared_later(self):
        for argv in (
                ['--conn', 'one', 'a', '--timeout', '7', '--conn', 'two', 'b'],
                ['--conn', 'host', 'a', 'b', '--timeout', '7']):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                self.program().run(argv)

    def test_replaced_parents_keep_their_suboptions(self):
        program = self.program()
        self.assertEqual(program.run(['--conn', 'one', '--timeout', '3',
                                      '--conn', 'two', '--timeout', '7', 'a']),
                         (('a', ('two', 7)),))
        with self.assertRaises(InputError):
            program.run(['--conn', 'one', '--timeout', 'bad', '--conn', 'two', 'a'])

    def test_completion_does_not_move_suboption_to_unrelated_instance(self):
        program = self.program()
        with self.assertRaises(InputError):
            program.complete(['--conn', 'host', 'a', '--timeout', '7', 'b'])
        result = program.complete(['--conn', 'host', 'a', '--timeout', '7'])
        self.assertEqual(result['values'], {})
        self.assertIn('--timeout', result['options'])

    def test_completion_only_offers_suboptions_with_a_possible_owner(self):
        program = self.program()
        self.assertIn('--timeout', program.complete(['--conn', 'host'])['options'])
        self.assertIn('--timeout', program.complete(['--conn', 'host', 'a'])['options'])
        self.assertNotIn('--timeout', program.complete(['--conn', 'host', 'a', 'b'])['options'])
        self.assertEqual(program.complete(['--conn', 'host', 'a'], '--ti')['options'],
                         ('--timeout',))
        self.assertEqual(program.complete(['--conn', 'host', 'a', '--'])['options'], ())
        self.assertEqual(program.complete(['--conn', 'host', 'a', '--timeout'])['options'], ())

    def test_command_completion_keeps_trailing_suboptions(self):
        handler = self.program().handler
        def child(e):
            era = e.era()
            if era:
                with era:
                    handler(era)
        def root(e):
            e.command('words', child)
            e.dispatch()
        program = CommandProgram(root)
        self.assertIn('--timeout', program.complete(['words', '--conn', 'host', 'a'])['options'])
        self.assertNotIn('--timeout', program.complete(['words', '--conn', 'host', 'a', 'b'])['options'])
        self.assertEqual(program.complete(['words', '--conn', 'host', 'a', '--timeout'])['options'], ())
        with self.assertRaises(InputError):
            program.complete(['words', '--conn', 'host', 'a', '--timeout', '7', 'b'])

    def test_conjuring_required_children_only_on_selected_instance(self):
        created = []
        def defaults():
            created.append(3)
            return 3
        def extra(d, *, bold=False):
            return d, bold
        def word(s, extra=None):
            return s, extra
        def hd(e):
            with e.build(defaults) as call:
                return call()
        def he(e):
            with e.build(extra) as call:
                call.option('bold', ('--bold',), handle_true)
                call.positional('d', hd)
                return call()
        def hw(e):
            with e.build(word) as call:
                call.positional('s', None)
                call.positional('extra', he, required=False)
                return call()
        def handler(e):
            with e.build(words) as call:
                while call.var_positional():
                    call.positional('*words', hw, required=False)
                return call()
        program = Program(handler)
        for argv, expected in (
                (['--bold', 'a', 'b'], (('a', (3, True)), ('b', None))),
                (['a', '--bold', 'b'], (('a', None), ('b', (3, True)))),
                (['a', 'b', '--bold'], (('a', None), ('b', (3, True))))):
            with self.subTest(argv=argv):
                created.clear()
                prepared = program.prepare(argv)
                self.assertEqual(created, [])
                self.assertEqual(prepared.run(), expected)
                self.assertEqual(created, [3])


class DescriptionTests(unittest.TestCase):
    def test_malformed_completed_words_are_not_silently_ignored(self):
        for program, argv in ((Program(handle_cmd), ['--unknown']),
                              (CommandProgram(command_tool), ['typo']),
                              (CommandProgram(command_tool), ['commit', '--unknown'])):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                program.complete(argv)

    def test_completion_with_config_does_not_convert_fallbacks(self):
        program = Program(handle_cmd)
        self.assertEqual(program.complete(['a'], config={'b': {'i': 'bad', 'f': 2.5}})['values'],
                         {('b', 'i'): int})

    def test_make_jobs_optional_oparg(self):
        def jobs(value=None):
            return value
        def jobs_handler(e):
            with e.build(jobs):
                e.positional('value', scalar(int, 'value'), required=False)
                return e()
        def make(*, jobs=1, verbose=False):
            return jobs, verbose
        def handler(e):
            with e.build(make):
                e.option('jobs', ('--jobs', '-j'), jobs_handler)
                e.option('verbose', ('--verbose', '-v'), handle_true)
                return e()
        program = Program(handler)
        for argv, expected in (([], (1, False)), (['-j'], (None, False)),
                               (['-j4'], (4, False)), (['-vj4'], (4, True)),
                               (['-v', '-j'], (None, True))):
            with self.subTest(argv=argv):
                self.assertEqual(program.run(argv), expected)
        self.assertEqual(program.run(['-j', '--verbose']), (None, True))
        self.assertEqual(program.run(['-j', '--']), (None, False))
        for argv in (['-j=4'],):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                program.run(argv)
        self.assertEqual(program.complete(['-j'])['values'], {('jobs', 'value'): int})
        self.assertIn('[-j', program.usage().replace('--jobs|', ''))

    def test_usage_does_not_execute_user_code(self):
        def forbidden(s):
            self.fail('description called a converter')
        def handler(e):
            with e.build(forbidden):
                e.positional('s', None)
                return e()
        self.assertEqual(Program(handler).usage(), '<s>')
        self.assertIn('--verbose|-v', Program(handle_cmd).usage())
        self.assertIn('[<paths>]...', Program(handle_copy).usage())
        self.assertIn('[<mode>]', Program(handle_copy).usage())

    def test_command_usage_visits_branches_and_defaults(self):
        lines = CommandProgram(command_tool).usage().splitlines()
        self.assertEqual(len(lines), 6)
        self.assertTrue(any(' remote commit ' in line for line in lines))
        self.assertEqual(sum(line.endswith('(default)') for line in lines), 2)

    def test_completion_for_arguments_and_opargs(self):
        program = Program(handle_cmd)
        self.assertEqual(program.complete([])['values'], {('a',): str})
        self.assertEqual(program.complete(['a'])['values'], {('b', 'i'): int})
        self.assertEqual(program.complete(['a', '1'])['values'], {('b', 'f'): float})
        self.assertEqual(program.complete(['-n'], '--'),
                         {'values': {('number',): int}, 'names': {('number',): 'number'}, 'options': ()})
        self.assertEqual(program.complete([], '--v'),
                         {'values': {}, 'names': {}, 'options': ('--verbose',)})

    def test_completion_reuses_suffix_allocation(self):
        program = Program(handle_copy)
        self.assertEqual(set(program.complete([])['values']),
                         {('destination',), ('src', '*paths')})
        self.assertEqual(set(program.complete(['A'])['values']),
                         {('destination',), ('mode',), ('src', '*paths')})
        self.assertEqual(program.run(['A', 'B']), ((), 'A', 'B'))

    def test_repeated_converter_completion_and_dashdash(self):
        program = Program(handle_words)
        self.assertEqual(program.complete(['a'])['values'], {('*words', 's'): str})
        self.assertIn('--bold', program.complete([])['options'])
        self.assertEqual(program.complete(['--'], '-b')['options'], ())
        self.assertEqual(program.complete(['--'], '-b')['values'], {('*words', 's'): str})

    def test_zero_operand_options_are_suggested(self):
        self.assertEqual(Program(handle_globals).complete([]),
                         {'values': {}, 'names': {}, 'options': ('--verbose', '-v')})

    def test_suboption_completion_requires_parent(self):
        def connect(host, *, timeout=0):
            return host, timeout
        def connection(e):
            with e.build(connect):
                e.option('timeout', ('--timeout',), scalar(int, 'timeout'))
                e.positional('host', None)
                return e()
        def command(*, conn=None):
            return conn
        def handler(e):
            with e.build(command):
                e.option('conn', ('--conn',), connection)
                return e()
        program = Program(handler)
        self.assertEqual(program.complete([])['options'], ('--conn',))
        self.assertIn('--timeout', program.complete(['--conn', 'host'])['options'])

    def test_completion_is_isolated_and_nonconverting(self):
        events = []
        def integer(s):
            events.append(s)
            return int(s)
        def handler(e):
            with e.build(integer):
                e.positional(None, e.argument('s'))
                return e()
        program = Program(handler)
        call = program.prepare(['12'])
        before = dict(call.parameters), list(call.consumed)
        program.complete([])
        program.complete(['bad'])
        program.usage()
        self.assertEqual(events, [])
        self.assertEqual(before, (dict(call.parameters), list(call.consumed)))
        self.assertEqual(call.run(), 12)
        self.assertEqual(events, ['12'])

    def test_command_completion(self):
        program = CommandProgram(command_tool)
        self.assertEqual(program.complete([])['commands'], ('commit', 'copy', 'words', 'remote'))
        self.assertEqual(program.complete([], 'co')['commands'], ('commit', 'copy'))
        self.assertEqual(program.complete(['remote'])['commands'], ('commit',))
        self.assertIn('-v', program.complete(['remote'])['options'])
        self.assertEqual(program.complete(['commit', '-m']),
                         {'values': {('message',): str}, 'names': {('message',): 'message'},
                          'options': (), 'commands': ()})
        self.assertEqual(set(program.complete(['copy', 'A'])['values']),
                         {('destination',), ('mode',), ('src', '*paths')})
        self.assertIn('-v', program.complete(['--', 'remote', 'commit', '-m', 'text'])['options'])
        self.assertEqual(program.complete(['--'])['options'], ())

    def test_completion_before_required_precommand_operand(self):
        def handler(e):
            with e.build(str):
                e.positional(None, e.argument('s'))
                return e()
        def root(e):
            era = e.era()
            if era:
                with era:
                    handler(era)
            e.command('commit', command_commit)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.complete([])['values'], {(): str})
        self.assertEqual(program.complete(['label'])['commands'], ('commit',))


class PromotionTests(unittest.TestCase):
    @staticmethod
    def opt2(e):
        def opt2(a, b='default'):
            return a, b
        with e.build(opt2):
            e.positional('a', None)
            e.positional('b', None, required=False)
            return e()

    @staticmethod
    def ending(e):
        def ending(first, last):
            return first, last
        with e.build(ending):
            e.positional('first', PromotionTests.opt2)
            e.positional('last', None)
            return e()

    @staticmethod
    def handler(e):
        with e.build(lambda src, end: (src, end)):
            e.positional('src', handle_sources)
            e.positional('end', PromotionTests.ending)
            return e()

    def test_internal_promotion_applies_inside_reserved_suffix(self):
        program = Program(self.handler)
        self.assertEqual(program.promoted_parameters, {('end', 'first', 'b')})
        for argv in ([], ['A'], ['A', 'B']):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                program.prepare(argv)
        self.assertEqual(program.run(['A', 'B', 'C']), ((), (('A', 'B'), 'C')))
        self.assertEqual(program.run(['A', 'B', 'C', 'D']), (('A',), (('B', 'C'), 'D')))
        self.assertEqual(program.usage(), '[<paths>]... <a> <b> <last>')

    def test_promotion_is_local_to_each_use_of_a_handler(self):
        standalone = Program(self.opt2)
        required = Program(self.ending)
        self.assertEqual(standalone.promoted_parameters, set())
        self.assertEqual(standalone.run(['A']), ('A', 'default'))
        self.assertEqual(required.promoted_parameters, {('first', 'b')})
        self.assertEqual(required.usage(), '<a> <b> <last>')
        self.assertEqual(standalone.usage(), '<a> [<b>]')

    def test_config_only_keeps_python_defaults(self):
        call = Program(self.ending).from_mapping({'a': 'A', 'last': 'C'})
        self.assertEqual(call.run(), (('A', 'default'), 'C'))
        self.assertEqual(Program(self.handler).run(['A', 'B'], config={'last': 'C'}),
                         ((), (('A', 'B'), 'C')))

    def test_conjurable_required_converter_does_not_promote(self):
        def conjurable(e):
            with e.build(lambda value='conjured': value):
                e.positional('value', None, required=False)
                return e()
        def handler(e):
            with e.build(lambda first, last: (first, last)):
                e.positional('first', self.opt2)
                e.positional('last', conjurable)
                return e()
        program = Program(handler)
        self.assertEqual(program.promoted_parameters, set())
        self.assertEqual(program.run(['A']), (('A', 'default'), 'conjured'))

    def test_later_required_operand_promotes_optional_converter_and_its_defaults(self):
        def handler(e):
            with e.build(lambda first=None, last=None: (first, last)):
                e.positional('first', self.opt2, required=False)
                e.positional('last', None)
                return e()
        program = Program(handler)
        self.assertEqual(program.promoted_parameters, {('first',), ('first', 'b')})
        self.assertEqual(program.usage(), '<a> <b> <last>')
        for argv in ([], ['A'], ['A', 'B']):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                program.prepare(argv)
        self.assertEqual(program.run(['A', 'B', 'C']), (('A', 'B'), 'C'))

    def test_repeated_body_gets_internal_promotion(self):
        def handler(e):
            with e.build(lambda *items: items):
                while e.var_positional():
                    e.positional('*items', self.ending, required=False)
                return e()
        program = Program(handler)
        self.assertEqual(program.promoted_parameters, {('*items', 'first', 'b')})
        self.assertEqual(program.run([]), ())
        self.assertEqual(program.run(list('ABCDEF')),
                         ((('A', 'B'), 'C'), (('D', 'E'), 'F')))
        self.assertEqual(program.usage(), '[<a> <b> <last>]...')

    def test_outer_suffix_does_not_promote_absorbing_child_optionals(self):
        def handler(e):
            with e.build(lambda copy, receipt: (copy, receipt)):
                e.positional('copy', handle_copy)
                e.positional('receipt', None)
                return e()
        program = Program(handler)
        self.assertEqual(program.promoted_parameters, set())
        self.assertEqual(program.run(['A', 'R']), (((), 'A', 'normal'), 'R'))

    def test_command_usage_and_execution_share_promotion(self):
        def root(e):
            era = e.era()
            if era:
                with era:
                    self.handler(era)
        program = CommandProgram(root)
        self.assertEqual(program.usage(), '[<paths>]... <a> <b> <last>')
        with self.assertRaises(InputError):
            program.run(['A', 'B'])
        self.assertEqual(program.run(['A', 'B', 'C']), [((), (('A', 'B'), 'C'))])


class ArgumentCountsTests(unittest.TestCase):
    @staticmethod
    def fixed(required, optional=0):
        def handler(e):
            with e.build(lambda *values: values):
                for index in range(required + optional):
                    e.positional(str(index), None, required=index < required)
                return e()
        return handler

    @staticmethod
    def repeat(handler):
        def repeated_handler(e):
            with e.build(lambda *values: values):
                while e.var_positional():
                    e.positional('*items', handler, required=False)
                return e()
        return repeated_handler

    @staticmethod
    def surround(handler, prefix=0, suffix=0, *, optional=False):
        def wrapper(e):
            with e.build(lambda *values: values):
                for index in range(prefix):
                    e.positional('prefix' + str(index), None)
                e.positional('body', handler, required=not optional)
                for index in range(suffix):
                    e.positional('suffix' + str(index), None, required=index == 0)
                return e()
        return wrapper

    def assert_counts(self, handler, argument_counts, var_positional_argument_counts=()):
        program = Program(handler)
        self.assertEqual(program.argument_counts, set(argument_counts))
        self.assertEqual(program.var_positional_argument_counts,
                         set(var_positional_argument_counts))
        return program

    def test_finite_counts_and_optional_converter(self):
        self.assert_counts(handle_cmd, {3, 4})
        self.assert_counts(self.fixed(2), {2})
        self.assert_counts(self.surround(self.fixed(2), optional=True), {0, 2})
        counts = ArgumentCounts({0, 2})
        self.assertNotIn(1, counts)
        self.assertNotIn(-1, counts)

    def test_deltas_advance_from_the_successive_maximum(self):
        def body(e):
            with e.build(lambda a, pair=None: (a, pair)):
                e.positional('a', None)
                e.positional('pair', self.fixed(2), required=False)
                return e()
        program = self.assert_counts(self.repeat(body), {0}, {1, 3})
        counts = ArgumentCounts(program.argument_counts, program.var_positional_argument_counts)
        self.assertEqual([n for n in range(11) if n in counts],
                         [0, 1, 3, 4, 6, 7, 9, 10])
        self.assertIn(1_000_000_000, counts)
        self.assertNotIn(1_000_000_001, counts)

    def test_repeated_trios_and_reserved_suffix(self):
        self.assert_counts(self.repeat(self.fixed(3)), {0}, {3})
        handler = self.surround(self.repeat(self.fixed(3)), suffix=2)
        self.assert_counts(handler, {1, 2}, {3})
        self.assert_counts(handle_copy, {1, 2}, {1})

    def test_nested_repetition_and_promotion(self):
        body = self.surround(self.repeat(self.fixed(2)), prefix=1)
        self.assert_counts(self.repeat(body), {0, 1}, {2})
        self.assert_counts(PromotionTests.ending, {3})
        self.assert_counts(PromotionTests.handler, {3}, {1})
        self.assert_counts(NestedAllocationTests.wrap(handle_copy, receipt=True),
                           {2, 3}, {1})
        self.assert_counts(NestedAllocationTests.rows, {0, 2, 3}, {1})

    def test_option_counts_do_not_enter_parent_counts(self):
        program = self.assert_counts(handle_cmd, {3, 4})
        flag = program.option_argument_counts[('verbose',)]
        number = program.option_argument_counts[('number',)]
        self.assertEqual(flag.argument_counts, {0})
        self.assertEqual(number.argument_counts, {1})
        self.assertEqual(number.var_positional_argument_counts, set())

    def test_counting_never_constructs_or_calls_user_objects(self):
        def forbidden(*args, **kwargs):
            self.fail('count discovery executed user code')
        class Record(Option):
            __init__ = forbidden
            __call__ = forbidden
            option = forbidden
        def record(e):
            receiver = e.instantiate(Record)
            with e.build(receiver):
                e.positional('name', None)
                return e()
        def handler(e):
            with e.build(forbidden):
                e.option('record', ('--record',), record)
                e.positional('value', scalar(forbidden, 'value'))
                return e()
        program = self.assert_counts(handler, {1})
        self.assertEqual(program.option_argument_counts[('record',)].argument_counts, {1})

    def test_call_assembly_gaps_are_checked_by_the_real_executor(self):
        # Allocation can leave an optional absorbing converter absent while
        # filling a later parameter. The ordinary call assembler rejects that
        # positional gap, and count discovery must do the same.
        handler = self.surround(self.repeat(self.fixed(1)), suffix=1, optional=True)
        program = self.assert_counts(handler, {2}, {1})
        with self.assertRaisesRegex(InputError, 'unfilled positional gap'):
            program.run(['A'])
        self.assertEqual(program.run(['A', 'B']), ((('A',),), 'B'))

    def test_three_nested_repetitions_keep_the_innermost_period(self):
        handler = self.repeat(self.fixed(3))
        for _ in range(2):
            handler = self.repeat(self.surround(handler, prefix=1, suffix=2))
        program = Program(handler)
        counts = ArgumentCounts(program.argument_counts, program.var_positional_argument_counts)
        self.assertIn(3, counts.var_positional_argument_counts)
        for count in range(50):
            try:
                program.run(['word'] * count)
            except InputError:
                accepted = False
            else:
                accepted = True
            self.assertEqual(count in counts, accepted, count)

    def test_command_eras_are_counted_without_dispatch_or_execution(self):
        def root(e):
            era = e.era(immediate=True)
            if era:
                with era:
                    PromotionTests.ending(era)
            era = e.era()
            if era:
                with era:
                    handle_copy(era)
        program = CommandProgram(root)
        first, second = [description for description, _, _ in program.catalog[root].eras]
        self.assertEqual(first.argument_counts, {3})
        self.assertEqual(first.var_positional_argument_counts, set())
        self.assertEqual(second.argument_counts, {1, 2})
        self.assertEqual(second.var_positional_argument_counts, {1})
        self.assertEqual(first.option_descriptions, [])
        self.assertEqual(second.option_descriptions, [])

    def test_command_completion_uses_discovered_aggregate(self):
        def child(e):
            era = e.era()
            if era:
                with era:
                    handle_copy(era)
        def root(e):
            e.command('copy', child)
            e.dispatch()
        program = CommandProgram(root)
        self.assertEqual(program.completion_trial_limit, 2)
        def forbidden_values():
            self.fail('completion recomputed an aggregate over the catalog')
        class Catalog(dict):
            def values(self):
                return forbidden_values()
        program.catalog = Catalog(program.catalog)
        self.assertIn('copy', program.complete([])['commands'])
        self.assertIn(('mode',), program.complete(['copy', 'A'])['values'])

    def test_inputs_do_not_recompute_static_count_facts(self):
        single = Program(handle_copy)
        commands = CommandProgram(command_tool)
        original = Discovery.derive_argument_counts
        def forbidden(*args):
            self.fail('input processing repeated count discovery')
        Discovery.derive_argument_counts = forbidden
        try:
            single.run(['A'])
            single.complete(['A'])
            commands.complete([])
            commands.run(['commit'])
        finally:
            Discovery.derive_argument_counts = original

    def test_count_bound_matches_execution_beyond_first_period(self):
        for width in (1, 2, 3):
            for prefix in (0, 1, 2):
                for suffix in (0, 1, 2):
                    for optional in (False, True):
                        body = self.surround(self.repeat(self.fixed(width)),
                                             prefix, suffix, optional=optional)
                        for handler in (body, self.repeat(body)):
                            program = Program(handler)
                            counts = ArgumentCounts(program.argument_counts,
                                                    program.var_positional_argument_counts)
                            anchor = prefix + suffix
                            self.assertGreaterEqual(max(counts.argument_counts), anchor)
                            self.assertLessEqual(max(counts.argument_counts), anchor + width)
                            self.assertIn(width, counts.var_positional_argument_counts)
                            for count in range(anchor + 6 * width + 2):
                                try:
                                    program.run(['word'] * count)
                                except InputError:
                                    accepted = False
                                else:
                                    accepted = True
                                self.assertEqual(count in counts, accepted,
                                    (width, prefix, suffix, optional, handler, count))

    def test_empty_repeated_element_is_rejected(self):
        with self.assertRaisesRegex(DefinitionError, 'consumes no input'):
            Program(self.repeat(self.fixed(0)))


class Handler2Tests(unittest.TestCase):
    def test_optional_multiword_suffix_does_not_backtrack(self):
        def pair(left, right):
            return left, right
        def handle_pair(e):
            with e.build(pair):
                e.positional('left', None)
                e.positional('right', None)
                return e()
        def copy(src, destination=None):
            return src, destination
        def handler(e):
            with e.build(copy):
                e.positional('src', handle_sources)
                e.positional('destination', handle_pair, required=False)
                return e()
        program = Program(handler)
        for words, expected in (
            ([], ((), None)),
            (['A', 'B'], ((), ('A', 'B'))),
            (['A', 'B', 'C'], (('A',), ('B', 'C'))),
        ):
            with self.subTest(words=words):
                self.assertEqual(program.run(words), expected)
        with self.assertRaises(InputError):
            program.run(['A'])

    def test_named_operands_fill_before_repetition(self):
        def copy(presource, src, destination, mode='normal'):
            return presource, src, destination, mode
        def handler(e):
            with e.build(copy):
                e.positional('presource', None)
                e.positional('src', handle_sources)
                e.positional('destination', None)
                e.positional('mode', None, required=False)
                return e()
        program = Program(handler)
        for words, expected in (
            ('A B', ('A', (), 'B', 'normal')),
            ('A B C', ('A', (), 'B', 'C')),
            ('A B C D', ('A', ('B',), 'C', 'D')),
        ):
            with self.subTest(words=words):
                self.assertEqual(program.run(words.split()), expected)
        for words in ([], ['A']):
            with self.assertRaises(InputError):
                program.run(words)

    def test_numeric_fallback_preserves_text_and_leaves_range_to_converter(self):
        from decimal import Decimal
        raw = Program(scalar(str, 'value'))
        for text in ('-', '-1_000.50_01', '-.5E+4', '-1e9999'):
            self.assertEqual(raw.run([text]), text)
        value = Program(scalar(Decimal, 'value')).run(['-1e9999'])
        self.assertEqual(value, Decimal('-1e9999'))
        self.assertTrue(value.is_finite())
        self.assertEqual(Program(scalar(float, 'value')).run(['-1e9999']), float('-inf'))
        with self.assertRaises(InputError):
            Program(scalar(int, 'value')).run(['-1e9999'])

        def command(*, value=None):
            return value
        def handler(e):
            with e.build(command):
                e.option('value', ('-n', '--number'), scalar(str, 'value'))
                return e()
        required = Program(handler)
        for text in ('-inf', '-Infinity', '-nan', '-NaN', '-oops!', '-.', '-1__0', '-1e+'):
            with self.subTest(text=text):
                with self.assertRaises(InputError):
                    raw.run([text])
                self.assertEqual(raw.run(['--', text]), text)
                for argv in (['-n', text], ['-n' + text], ['--number=' + text]):
                    self.assertEqual(required.run(argv), text)
        for text in ('-', '-1e9999'):
            self.assertEqual(required.run(['-n', text]), text)
            self.assertEqual(Program(MakeJobsTests.handler(str)).run(['-j', text]),
                             ((), text, False))

    def test_short_options_are_ascii_letters_and_digits(self):
        for char in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
            def handler(e):
                with e.build(dict):
                    e.option('flag', ('-' + char,), handle_true)
                    return e()
            self.assertEqual(Program(handler).run(['-' + char]), {'flag': True})
        for char in '_ .!@#$%^&*()[]{}:;?/\\|=+-,<>~`\"\'éΩ١１':
            def handler(e):
                with e.build(dict):
                    e.option('flag', ('-' + char,), handle_true)
                    return e()
            with self.subTest(char=char), self.assertRaises(DefinitionError):
                Program(handler)

    def test_float_spellings_and_digit_bundles(self):
        def command(*values, one=False, zero=False, exponent=False, three=False, two=False):
            return values, (one, zero, exponent, three, two)
        def handler(e):
            with e.build(command):
                for char, name in zip('10e32', ('one', 'zero', 'exponent', 'three', 'two')):
                    e.option(name, ('-' + char,), handle_true)
                while e.var_positional():
                    e.positional('*values', scalar(float, 'values'), required=False)
                return e()
        program = Program(handler)
        self.assertEqual(program.run(['-1e3']), ((), (True, False, True, True, False)))
        self.assertEqual(program.run(['-01e2']), ((), (True, True, True, False, True)))
        for text in ('-1_000', '-.5', '-3.14e-2', '-.5E+4', '-1_000.50_01'):
            with self.subTest(text=text):
                self.assertEqual(program.run([text]), ((float(text),), (False,) * 5))
        for text in ('-1e3', '-01e2', '-.5E+4', '-1_000.50_01'):
            for argv in (['-j', text], ['-j' + text], ['--jobs=' + text]):
                with self.subTest(argv=argv):
                    result = Program(MakeJobsTests.handler(float)).run(argv)
                    self.assertEqual(result, ((), float(text), False))

    def test_option_owners_use_prepared_parameter_calls(self):
        def word(text, *, bold=False):
            return text, bold
        def element(e):
            with e.build(word):
                e.option('bold', ('--bold',), handle_true)
                e.positional('text', None)
                return e()
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', element, required=False)
                return e()
        program = Program(handler)
        mapper = Mapper(handler, options=program.options)
        call = mapper.map(['a', '--bold', 'b', '--bold'])
        first, second = call.parameters['*words']
        self.assertIs(mapper.owner(('*words',), (0, 0)), first)
        self.assertIs(mapper.owner(('*words',), (1, 0)), second)
        self.assertIs(mapper.owner(('*words',), (3, 0)), second)
        self.assertEqual(second.options['bold'], [call.consumed[1], call.consumed[3]])
        self.assertEqual(call.run(), (('a', False), ('b', True)))
        self.assertFalse(call.parameters['*words'])
        self.assertEqual(call.run(), (('a', False), ('b', True)))

        # Fixed children use the same parameter mapping and survive playback.
        mapper = Mapper(handle_int_float, options={})
        call = mapper.map(['1', '2.5'])
        child = call.parameters['i']
        self.assertIs(mapper.owner(('i',), (0, 0)), child)
        self.assertEqual(call.run(), (1, 2.5))
        self.assertIs(call.parameters['i'], child)

    def test_parameters_retain_input_positions_and_config_fallback(self):
        program = Program(scalar(int, 'count'))
        for argv, config, expected, position in (
            (['7'], MISSING, 7, (0, 0)),
            ([], {'count': 12}, 12, MISSING),
            (['7'], {'count': 'overridden'}, 7, (0, 0)),
        ):
            with self.subTest(argv=argv, config=config):
                call = program.prepare(argv, config=config)
                self.assertEqual(call.parameters, {0: position})
                self.assertEqual(call.run(), expected)
                self.assertEqual(call.parameters, {0: position})
                self.assertIsNone(call.current_parameter)
                self.assertEqual(call.run(), expected)
        with self.assertRaisesRegex(InputError, 'expected int in configuration'):
            program.run([], config={'count': '12'})

    def test_pending_required_arguments_only_tracks_unfilled_slots(self):
        def command(first, second, optional=None):
            return first, second, optional
        def handler(e):
            with e.build(command):
                e.positional('first', e.argument('first'))
                e.positional('second', e.argument('second'))
                e.positional('optional', e.argument('optional'), required=False)
                return e()
        mapper = Mapper(handler, options={})
        call = mapper.map([], partial=True)
        self.assertEqual(list(mapper.pending_required_arguments),
                         [(call, 'first'), (call, 'second')])
        mapper = Mapper(handler, options={}, config={'second': 'configured'})
        call = mapper.map(['supplied'])
        self.assertEqual(mapper.pending_required_arguments, {})
        self.assertEqual(call.run(), ('supplied', 'configured', None))

    def test_pending_required_arguments_checks_optional_converter_activation(self):
        def connection(host, *, secure=False):
            return host, secure
        def child(e):
            with e.build(connection):
                e.option('secure', ('--secure',), handle_true)
                e.positional('host', e.argument('host'))
                return e()
        def command(conn=None):
            return conn
        def handler(e):
            with e.build(command):
                e.positional('conn', child, required=False)
                return e()
        program = Program(handler)
        mapper = Mapper(handler, options=program.options)
        call = mapper.map([])
        self.assertEqual(list(mapper.pending_required_arguments),
                         [(call.parameters['conn'], 'host')])
        self.assertIsNone(call.run())
        with self.assertRaisesRegex(InputError, 'missing argument host'):
            program.prepare(['--secure'])
        self.assertEqual(program.run(['--secure', 'example']), ('example', True))

    def test_mapper_passes_oparg_context_to_nested_calls(self):
        for oparg in (False, True):
            with self.subTest(oparg=oparg):
                mapper = Mapper(handle_int_float, options={}, oparg=oparg)
                call = mapper.map(['1', '2.5'])
                self.assertEqual(call.oparg, oparg)
                for position in ((0, 0), (1, 0)):
                    owner, _ = call.entry(position)
                    self.assertIsNot(owner, call)
                    self.assertEqual(owner.oparg, oparg)
                    self.assertEqual(mapper.is_oparg(position), oparg)
                self.assertEqual(call.run(), (1, 2.5))

    def test_mapper_argument_returns_named_input_without_side_channel(self):
        requests = []
        def handler(e):
            with e.build(int):
                argument = e.argument('value')
                requests.append(argument)
                e.positional('s', argument)
                return e()
        mapper = Mapper(handler, options={}, oparg=True)
        call = mapper.map(['12'])
        self.assertEqual([argument.name for argument in requests], ['value'])
        self.assertEqual(call.parameters, {'s': (0, 0)})
        self.assertEqual(call.consumed, [(call, 's')])

        requests.clear()
        call = Mapper(handler, options={}, oparg=True).map([], partial=True)
        self.assertEqual(call.parameters, {'s': MISSING})
        self.assertEqual(call.consumed, [])

        requests.clear()
        mapper = Mapper(handler, options={}, collecting=False, config={'value': 12})
        call = mapper.map([], mapping_only=True)
        self.assertEqual(call.parameters, {'s': MISSING})
        self.assertEqual([argument.configured for argument in requests], [12])
        self.assertEqual(call.configured, {'s': 12})

    def test_named_input_assignment_after_repetition(self):
        def handler(e):
            with e.build(copy):
                e.positional('src', handle_sources)
                e.positional('destination', e.argument('destination'))
                e.positional('mode', None, required=False)
                return e()
        call = Program(handler).prepare(['A', 'B', 'C'])
        self.assertEqual(call.parameters['destination'], (1, 0))
        self.assertEqual(call.consumed[1], (call, 'destination'))
        self.assertEqual(call.run(), (('A',), 'B', 'C'))

    def test_larrys_example(self):
        self.assertEqual(run(handle_cmd, ['a', '1', '2.5']), ('cmd', 'a', (1, 2.5), None, False, 0))
        self.assertEqual(run(handle_cmd, ['-v', 'a', '1', '-n', '4', '2.5', 'c']),
                         ('cmd', 'a', (1, 2.5), 'c', True, 4))

    def test_optional_and_extra_arguments(self):
        self.assertEqual(run(handle_cmd, ['a', '1', '2', 'c'])[3], 'c')
        for argv in ([], ['a'], ['a', '1'], ['a', '1', '2', 'c', 'extra']):
            with self.subTest(argv=argv), self.assertRaises(InputError):
                run(handle_cmd, argv)

    def test_mapping_does_not_call_user_code(self):
        events = []
        def convert(s):
            events.append(s)
            return s
        def handler(e):
            with e.build(convert):
                e.positional(None, e.argument('s'))
                return e()
        call = prepare(handler, ['hello'])
        self.assertEqual(events, [])
        self.assertEqual(call.run(), 'hello')
        self.assertEqual(call.run(), 'hello')
        self.assertEqual(events, ['hello'])

    def test_structural_failure_precedes_conversion(self):
        events = []
        def convert(s):
            events.append(s)
            return s
        def leaf(e):
            with e.build(convert):
                e.positional(None, e.argument('s'))
                return e()
        def handler(e):
            with e.build(int_float):
                e.positional('i', leaf)
                e.positional('f', leaf)
                return e()
        with self.assertRaises(InputError):
            run(handler, ['one'])
        self.assertEqual(events, [])

    def test_indexed_input_and_bundle(self):
        call = prepare(handle_cmd, ['-vn12', 'a', '1', '2'])
        consumed = call.consumed
        self.assertEqual(len(consumed), 4)
        self.assertEqual(len(consumed[0]), 3)
        self.assertIsInstance(consumed[0][1], CLI)
        self.assertIsInstance(consumed[0][2], CLI)
        self.assertEqual(consumed[0][3], (consumed[0][2], 0))
        self.assertEqual(list(consumed[0]), [1, 2, 3])
        self.assertEqual(consumed[0][2].parameters, {0: (0, 3)})
        self.assertEqual(call.text((0, 3)), '12')
        self.assertEqual(consumed[1], (call, 'a'))
        self.assertEqual(call.run(), ('cmd', 'a', (1, 2.0), None, True, 12))

    def test_bundle_positions_are_character_offsets(self):
        for word, offset, text, expected in (
            ('-n12', 2, '12', 12),
            ('-vn-3', 3, '-3', -3),
            ('-vvn12', 4, '12', 12),
        ):
            with self.subTest(word=word):
                call = prepare(handle_cmd, [word, 'a', '1', '2'])
                position = (0, offset)
                owner, name = call.entry(position)
                self.assertEqual(owner.parameters[name], position)
                self.assertEqual(call.text(position), text)
                positions = [p for p, _ in call.entries()]
                self.assertEqual(positions, sorted(positions))
                self.assertEqual(call.run()[-1], expected)

    def test_whole_token_lookup_preserves_completion_marker(self):
        call = prepare(scalar(str, 'word'), [COMPLETION_WORD])
        self.assertIs(call.text((0, 0)), COMPLETION_WORD)

    def test_opargs_ignore_dashes(self):
        self.assertEqual(run(handle_cmd, ['-n', '-3', 'a', '1', '2'])[-1], -3)
        for text in ('--', '--verbose', '=3'):
            with self.subTest(text=text), self.assertRaises(InputError):
                run(handle_cmd, ['-n', text, 'a', '1', '2'])

    def test_replaced_occurrences_still_convert(self):
        self.assertEqual(run(handle_cmd, ['-n1', '-n2', 'a', '1', '2'])[-1], 2)
        with self.assertRaises(InputError):
            run(handle_cmd, ['-nbad', '-n2', 'a', '1', '2'])

    def test_dashdash_and_unknown_options(self):
        self.assertEqual(run(handle_copy, ['--', '--', '-x']), ((), '--', '-x'))
        with self.assertRaises(InputError):
            run(handle_cmd, ['--unknown', 'a', '1', '2'])

    def test_ruled_copy_table(self):
        cases = [('A', ((), 'A', 'normal')), ('A B', ((), 'A', 'B')),
                 ('A B C', (('A',), 'B', 'C')), ('A B C D', (('A', 'B'), 'C', 'D'))]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(run(handle_copy, text.split()), expected)
        with self.assertRaises(InputError):
            run(handle_copy, [])

    def test_repeated_options_four_positions(self):
        for argv, target in ((['--bold', 'a', 'b', 'c'], 0),
                             (['a', '--bold', 'b', 'c'], 1),
                             (['a', 'b', '--bold', 'c'], 2),
                             (['a', 'b', 'c', '--bold'], 2)):
            with self.subTest(argv=argv):
                self.assertEqual(run(handle_words, argv),
                                 tuple((word, i == target) for i, word in enumerate('abc')))
        with self.assertRaises(InputError):
            run(handle_words, ['--bold'])

    def test_trios(self):
        def trio(a, b, c):
            return a, b, c
        def element(e):
            with e.build(trio):
                e.positional('a', None)
                e.positional('b', None)
                e.positional('c', None)
                return e()
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', element, required=False)
                return e()
        for n in (0, 3, 6, 18):
            self.assertEqual(len(run(handler, list(map(str, range(n))))), n // 3)
        for n in (1, 2, 19, 20):
            with self.subTest(n=n), self.assertRaises(InputError):
                run(handler, list(map(str, range(n))))

    def test_optional_recursive_group_cannot_be_partially_omitted(self):
        def command(pair=None):
            return pair
        def handler(e):
            with e.build(command):
                e.positional('pair', pair_arguments('pair'), required=False)
                return e()
        self.assertIsNone(run(handler, []))
        self.assertEqual(run(handler, ['1', '2']), (1, 2.0))
        with self.assertRaises(InputError):
            run(handler, ['1'])

    def test_gapped_repetition(self):
        def item(name, extra=None):
            return name, extra
        def element(e):
            with e.build(item):
                e.positional('name', None)
                e.positional('extra', pair_arguments('extra'), required=False)
                return e()
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', element, required=False)
                return e()
        for n in range(13):
            with self.subTest(n=n):
                if n % 3 == 2:
                    with self.assertRaises(InputError):
                        run(handler, ['1'] * n)
                else:
                    run(handler, ['1'] * n)

    def test_nested_repetition(self):
        def row(name, items):
            return name, items
        def element(e):
            with e.build(row):
                e.positional('name', None)
                e.positional('items', handle_sources)
                return e()
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', element, required=False)
                return e()
        self.assertEqual(run(handler, ['row', 'a', 'b']), (('row', ('a', 'b')),))
        self.assertEqual(run(handler, []), ())

    def test_repeat_option_after_reserved_suffix(self):
        def handler(e):
            with e.build(copy):
                e.positional('src', handle_words)
                e.positional('destination', None)
                e.positional('mode', None, required=False)
                return e()
        self.assertEqual(run(handler, ['a', 'dest', 'mode', '--bold']),
                         ((('a', True),), 'dest', 'mode'))
        with self.assertRaises(InputError):
            run(handler, ['dest', 'mode', '--bold'])

    @staticmethod
    def connection_handler():
        def connection(host='localhost', *, timeout=5):
            return host, timeout
        def handler(e):
            with e.build(connection):
                e.option('timeout', ('--timeout',), scalar(int, 'timeout'))
                e.positional('host', None, required=False)
                return e()
        return handler

    def test_late_option_is_ready_before_its_owner_is_called(self):
        connection = self.connection_handler()
        def command(conn, tail):
            return conn, tail
        def handler(e):
            with e.build(command):
                e.positional('conn', connection)
                e.positional('tail', None)
                return e()
        self.assertEqual(run(handler, ['host', 'tail', '--timeout', '9']),
                         (('host', 9), 'tail'))
        self.assertEqual(run(handler, ['--timeout', '9', 'host', 'tail']),
                         (('host', 9), 'tail'))

    def test_late_options_convert_once_before_their_owner(self):
        events = []

        def timeout(value):
            events.append(('timeout', value))
            return int(value)

        def connection(host, *, timeout=5):
            events.append(('connection', host, timeout))
            return host, timeout

        def command(conn, tail):
            events.append(('command', conn, tail))
            return conn, tail

        def handle_connection(e):
            with e.build(connection):
                e.option('timeout', ('--timeout',), scalar(timeout, 'timeout'))
                e.positional('host', None)
                return e()

        def handler(e):
            with e.build(command):
                e.positional('conn', handle_connection)
                e.positional('tail', None)
                return e()

        program = Program(handler)
        for argv in (
            ['--timeout', '7', 'host', 'tail', '--timeout', '9'],
            ['host', 'tail', '--timeout', '7', '--timeout', '9'],
        ):
            with self.subTest(argv=argv):
                events.clear()
                call = program.prepare(argv)
                self.assertEqual(events, [])
                self.assertEqual(call.run(), (('host', 9), 'tail'))
                self.assertEqual(events, [
                    ('timeout', '7'), ('timeout', '9'),
                    ('connection', 'host', 9),
                    ('command', ('host', 9), 'tail'),
                ])

        events.clear()
        with self.assertRaises(InputError):
            program.run(['host', 'tail', '--timeout', 'bad', '--timeout', '9'])
        self.assertEqual(events, [('timeout', 'bad')])

    def test_conjuring_optional_converter(self):
        connection = self.connection_handler()
        def command(conn=None):
            return conn
        def handler(e):
            with e.build(command):
                e.positional('conn', connection, required=False)
                return e()
        self.assertIsNone(run(handler, []))
        self.assertEqual(run(handler, ['--timeout', '9']), ('localhost', 9))

    def test_repeated_suboptions_need_parent_on_same_instance(self):
        connection = self.connection_handler()
        def word(s, *, conn=None):
            return s, conn
        def element(e):
            with e.build(word):
                e.option('conn', ('--conn',), connection)
                e.positional('s', None)
                return e()
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', element, required=False)
                return e()
        self.assertEqual(run(handler, ['--conn', 'host', '--timeout', '7', 'a', 'b']),
                         (('a', ('host', 7)), ('b', None)))
        self.assertEqual(run(handler, ['a', '--conn', 'host', '--timeout', '7', 'b']),
                         (('a', None), ('b', ('host', 7))))
        self.assertEqual(run(handler, ['--conn', 'host', 'a', '--timeout', '7']),
                         (('a', ('host', 7)),))
        with self.assertRaises(InputError):
            run(handler, ['--conn', 'host', 'a', '--timeout', '7', 'b'])
        with self.assertRaises(InputError):
            run(handler, ['--timeout', '7', '--conn', 'host', 'a'])

    def test_multiword_option_with_attached_first_oparg(self):
        def command(*, pair=None):
            return pair
        def handler(e):
            with e.build(command):
                e.option('pair', ('-p',), pair_arguments('pair'))
                return e()
        call = prepare(handler, ['-p3', '4'])
        self.assertEqual(call.run(), (3, 4.0))
        option, first = call.consumed[0].values()
        self.assertIs(first[0], option.parameters['i'])
        self.assertEqual(call.consumed[1], (option.parameters['f'], 0))

    def test_option_occurrences_are_distinct_but_run_once(self):
        events = []
        def record(s):
            events.append(s)
            return s
        def value(e):
            with e.build(record):
                e.positional(None, e.argument('s'))
                return e()
        def command(a, *, item=None):
            return a, item
        def handler(e):
            with e.build(command):
                e.option('item', ('--item',), value)
                e.positional('a', None)
                return e()
        call = prepare(handler, ['--item', 'one', 'a', '--item', 'two'])
        self.assertEqual(events, [])
        self.assertIsNot(call.consumed[0], call.consumed[3])
        self.assertEqual(call.run(), ('a', 'two'))
        self.assertEqual(events, ['one', 'two'])

    def test_definition_errors(self):
        def duplicate(e):
            with e.build(cmd):
                e.option('verbose', ('-x',), handle_true)
                e.option('number', ('-x',), scalar(int, 'number'))
                return e()
        with self.assertRaisesRegex(DefinitionError, 'duplicate'):
            Program(duplicate)
        def siblings(e):
            with e.build(int_float):
                e.positional('i', handle_sources)
                e.positional('f', handle_sources)
                return e()
        with self.assertRaisesRegex(DefinitionError, 'sibling'):
            Program(siblings)
        with self.assertRaisesRegex(DefinitionError, 'sibling'):
            Program(UnboundedOpargTests.wrap(siblings))

    def test_raw_repetition_needs_no_element_executors(self):
        call = prepare(handle_sources, ['a', 'b', 'c'])
        self.assertEqual(call.consumed, [(call, '*paths')] * 3)
        self.assertEqual(list(call.parameters['*paths']), [(0, 0), (1, 0), (2, 0)])
        self.assertEqual(call.run(), ('a', 'b', 'c'))

    def test_optional_suffix_does_not_repair_a_partial_repeated_pair(self):
        def pairs(e):
            with e.build(sources):
                while e.var_positional():
                    e.positional('*paths', pair_arguments('*paths'), required=False)
                return e()
        def handler(e):
            with e.build(copy):
                e.positional('src', pairs)
                e.positional('destination', None)
                e.positional('mode', None, required=False)
                return e()
        self.assertEqual(run(handler, ['D']), ((), 'D', 'normal'))
        self.assertEqual(run(handler, ['D', 'M']), ((), 'D', 'M'))
        self.assertEqual(run(handler, ['1', '2', 'D', 'M']), (((1, 2.0),), 'D', 'M'))
        with self.assertRaises(InputError):
            run(handler, ['1', 'D', 'M'])

    def test_zero_progress_repetition_fails(self):
        def empty():
            return None
        def element(e):
            with e.build(empty):
                return e()
        def handler(e):
            with e.build(words):
                while e.var_positional():
                    e.positional('*words', element, required=False)
                return e()
        with self.assertRaisesRegex(DefinitionError, 'consumes no input'):
            run(handler, ['a'])

    def test_repeated_flag_ownership_against_independent_model(self):
        import random
        rng = random.Random(214)
        program = Program(handle_words)
        for _ in range(2000):
            argv = rng.choices(('a', 'b', '--bold', '-b'), k=rng.randrange(10))
            positional = [s for s in argv if not s.startswith('-')]
            if not positional and argv:
                with self.assertRaises(InputError):
                    program.run(argv)
                continue
            bold = [False] * len(positional)
            before = 0
            for word in argv:
                if word.startswith('-'):
                    bold[min(before, len(positional) - 1)] = True
                else:
                    before += 1
            self.assertEqual(program.run(argv), tuple(zip(positional, bold)), argv)

    def test_discovery_is_not_repeated_for_each_input(self):
        program = Program(handle_cmd)
        original = Discovery.visit
        def forbidden(*args):
            self.fail('input processing repeated declaration discovery')
        try:
            Discovery.visit = forbidden
            first = program.prepare(['-vn3', 'a', '1', '2'])
            second = program.prepare(['b', '3', '4'])
            self.assertEqual(first.run()[-2:], (True, 3))
            self.assertEqual(second.run()[-2:], (False, 0))
        finally:
            Discovery.visit = original
        self.assertIsNot(first.consumed, second.consumed)


if __name__ == '__main__':
    if sys.argv[1:] == ['--test']:
        unittest.main(argv=[sys.argv[0]], verbosity=2)
    elif sys.argv[1:]:
        raise SystemExit(__doc__)
    else:
        print(run(handle_cmd, ['-vn12', 'hello', '3', '4.5']))
        for argv in ('A', 'A B', 'A B C', 'A B C D'):
            print('copy', argv, '=>', run(handle_copy, argv.split()))
