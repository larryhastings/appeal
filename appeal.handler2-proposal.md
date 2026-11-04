# Appeal handler2: let the handlers do the work

## The proposal

Generate ordinary Python handlers and execute them with different executors.
Mapper prepares the association between command-line words and calls; CLI runs
the same handlers to convert those words and make the calls. The handlers remain
in charge in both passes. They are not translated into another grammar tree
that an independent engine interprets.

This is a second, separate proposal and
[standalone prototype](appeal.handler2-experiment.py). It does not replace or
modify the original handler experiment or production Appeal. The current
prototype demonstrates argument construction, option handling, linear
allocation, commands and precommands, option sharing, usage, completion,
Option/MultiOption lifetimes, nested configuration, and CLI/config overlay.
Immediate eras can halt before ordinary execution or a retry of failed preparation.
Configuration routing across commands remains unimplemented.

The success criterion is clarity, not a particular class count or a few
milliseconds. Nevertheless, an executor should own its working state. A new
record class needs an independent reason to exist; it is not the default answer
to finding three attributes that travel together.

## The generated Python

For this application:

```python
def int_float(i: int, f: float):
    return i, f

@app.command()
def cmd(a, b: int_float, c=None, *, verbose=False, number=0):
    return 'cmd', a, b, c, verbose, number
```

the handlers look like this:

```python
def handle_true(e):
    return True

def handle_i(e):
    with e.build(int):
        e.positional(None, e.argument('i'))
        return e()

def handle_f(e):
    with e.build(float):
        e.positional(None, e.argument('f'))
        return e()

def handle_b(e):
    with e.build(int_float, 'b'):
        e.positional(None, handle_i)
        e.positional(None, handle_f)
        return e()

def handle_number(e):
    with e.build(int):
        e.positional(None, e.argument('number'))
        return e()

def handle_cmd(e):
    with e.build(cmd):
        e.option('verbose', ('--verbose', '-v'), handle_true)
        e.option('number', ('--number', '-n'), handle_number)
        e.positional(None, e.argument('a'))
        e.positional(None, handle_b)
        e.positional(None, e.argument('c'), required=False)
        return e()
```

Each nested converter receives its own executor. `build` identifies its callable
and scopes the construction of that call. `positional` adds a parameter, either
from raw input or from a nested handler's result. The first argument to
`positional` can be `None`: the executor gives that Python argument an internal
ordinal, not a fabricated name. `argument(name, config_name=None)` requests raw
input and supplies its display name. The optional second positional argument
overrides the config key; by default the display name is also the config key.
For example, `argument('count', 'inner')` displays count but reads inner.
During mapping it returns an `Argument` containing the display name and
configured fallback. Input positions are assigned separately by allocation. `positional` receives
that information directly, with no intermediate `waiting` attribute. Usage
observes the name; execution receives the actual input value.

An option-free single-value converter chain needs a name only at the leaf. A
branching converter explicitly enters its config section with `build`, as `b`
does above. The handwritten handlers express the naming decisions a compiler
will eventually make using v1's outermost-single-operand rule. The experiment
has no signature compiler yet. Test-fixture factories such as `scalar` abbreviate
repeated handwritten leaf handlers; they are not executor naming heuristics.

During CLI execution, `e()` calls the function with the executor's ordinary
`.args` list and `.kwargs` dictionary. Mapper's `e()` returns the prepared CLI
executor without calling the function. Return values travel through Python
returns, not an external frame's output field.

There is only one input-reading operation. Its context determines whether
dash-prefixed words are recognized as options or consumed literally as required
opargs. Optional opargs use ordinary option recognition.
(Larry explicitly rejected separate argument and oparg interfaces.)

## Definition discovery and the two input passes

The handwritten experiment has one non-executing declaration traversal when a
`Program` is created. It collects the option-spelling lookup and rejects duplicate
spellings, converter cycles, sibling repetitions, and repetition inside opargs.
It also records whether an option consumes input, needed for short bundles.
It does not retain a grammar tree or construct user objects.

This traversal includes the representative visit to a repeated converter needed
to discover its options. It happens once at program construction, not once per
command line or once per short-option occurrence. A real compiler remains future
work; this experiment does not pretend that handwritten handlers came from one.

For each input, Mapper runs the handlers and creates their subordinate CLI
executors. It records destinations and input positions. Once allocation and
option ownership are settled, it checks required input before ordinary CLI execution. Mapper
does not execute ordinary user converters. Option receiver construction is the
explicit exception described below; `option()` and finalization still wait for
CLI execution.

CLI then runs the handlers with those prepared executors. A positional operation
takes the next prepared parameter entry and verifies its name. Nested handlers
produce values normally. Option occurrences execute through their prepared
executors, and successful results are retained so the same occurrence is never
converted twice.

The root CLI owns the completed input record and playback position. It does not
retain the Mapper or require a Mapper to execute user code. Subordinate CLI
executors have links to their parent and root; there are no external call-frame
records to swap in and out.

Input positions are `(argv_index, character_offset)`. Offset zero identifies
the whole token; an attached oparg identifies the start of its text within the
token. A bundle's `consumed` entry is a dictionary keyed by character offsets,
in source order. For `-vj12`, offsets 1 and 2 identify the option occurrences,
and offset 3 identifies the destination of `12`. Text comes directly from argv;
there is no separate attached-text lookup or one-based bundle index adjustment.

## Commands and eras

A command wrapper handles the command-specific structure; the converter handler
continues to describe the callable. The same callable can therefore be used as a
converter elsewhere without bringing along command dispatch.

```python
@app.precommand()
def global_settings(*, verbose=False):
    return 'globals', verbose

@app.command()
def commit(*, message=None):
    return 'commit', message
```

The handwritten command wrappers are:

```python
def command_commit(e):
    era = e.era()
    if era:
        with era:
            handle_commit(era)

def command_tool(e):
    era = e.era(share=True)
    if era:
        with era:
            handle_globals(era)
    e.command('commit', command_commit)
    e.default(command_commit)
    e.dispatch()
```

`handle_globals` and `handle_commit` use `build`, `option`, and `positional`
just like the earlier handlers. `era()` supplies the next executor in declaration
order; the wrapper calls the handler itself. The era
declaration therefore neither takes nor stores that handler.
There is no `terminal` flag. The command executor completes the preceding era's
operand allocation when another era begins or dispatch starts. If the wrapper
returns without dispatching, the command executor scans the remaining input,
including late options, and finishes allocation. Unaccepted operands are errors.
An era does not need to know whether it will be followed by a subcommand.
Command names do not steal required
positional arguments or opargs. Defaults apply only when the command is absent,
not when it is unknown. Registering a default without named commands at that
node is a definition error, checked after its declarations have been visited
(Larry, October 29, 2026). A default wrapper with no eras allows the parent command
to stand alone without an additional call.

Named commands without an explicit default require a command. Discovery promotes
preceding optional operands to required, and local usage ends in `<COMMAND>`.
An explicit default makes the command optional: it does not cause promotion,
and usage ends in `[<COMMAND>]`. The same rule applies at every subcommand level.
With no named commands there is no implicit default to execute and no missing-command
error. There is no `valid` setting. (Larry's November 2026 decision supersedes
the former distinction between required top-level commands and optional subcommands.)

The command Mapper creates subordinate era Mappers before scanning their input.
Thus an option belonging to a later precommand can appear before the first
precommand's positional operand. Peer precommands share their available
options. `share=True` additionally makes that era's options available in child
commands. Their occurrences still belong to their original era; they do not
become child-command parameters. Collisions among simultaneously available
spellings are definition errors. Unshared parent and child commands can each
declare the same spelling.

Every era uses the same argv tuple, `consumed` list, and
input offset. The command Mapper itself owns this shared state—there is no
separate cursor or command-frame record. Each converter Mapper still owns its
own positional allocation and prepared calls.

CLI runs the command wrappers again over their prepared eras. The era context
completes that era's call before dispatch enters the child command. An option
supplied late can therefore affect its earlier precommand without executing the
child command first. Immediate eras are selected first, as described below.

Entering every command or subcommand resets option recognition, regardless of
sharing. `--` is literal when consumed as a required oparg; it ends optional
oparg collection. (Larry's latest
explicit ruling supersedes the first prototype's sharing-dependent behavior.)

Command cycling is expressed by `e.dispatch(repeat=True)` in the wrapper
that declares the command set. `repeat` belongs to that set, not to each
command it contains. The default is false. For example:

```python
def command_tool(e):
    e.command('add', command_add)
    e.command('db', command_db)
    e.dispatch(repeat=True)

def command_db(e):
    era = e.era()
    if era:
        with era:
            with era.build(open_database) as call:
                call.positional('name', None)
                call()
    e.command('get', command_get)
    e.command('set', command_set)
    e.dispatch(repeat=True)
```

After a command consumes all its positional arguments, including optional
ones, the next ordinary word is a command word. Spelling a command name does
not let that word jump over an unfilled argument. An unbounded final argument
consumes the rest and never reaches another command boundary. Options after
the last positional argument still belong to the current command, until the
next command word starts a fresh command.

The deepest set gets first choice. Its first selection is descent and needs
no `repeat`; another selection from that set needs `repeat=True`. A word not
accepted there returns to the parent, then its parent, as necessary. A
non-repeating set does not block a repeating ancestor. Once an ancestor
accepts the word, the old descendant branch is no longer eligible. Equal
spellings at different depths obey this same rule; they are not an ambiguity.
A required subcommand is the exception to escape: until one is selected,
the user cannot bypass it by naming an ancestor's command.

The Mapper and CLI each keep their selected children in execution order.
Returning to a parent passes the already-classified command-word position;
it does not tokenize that word again. This matters for a literal second `--`.
There is no separate command-frame hierarchy. Completion uses the current
executor's ancestry and selection state, and does not suggest an escape past
a required subcommand. Production completion now follows the same rule;
the stale expectations that allowed escape have been replaced.

A default runs only when input ends without a selection in its set, not after
each completed cycle and not as a fallback for an unknown word. Like production,
its available arguments are the command-path words; it can accept all, some,
or none of them. Those words have a local input record, while the default's
calls use the same staging, immediate execution, wrapper, and conversion code
as named commands. Each named occurrence gets fresh call state; shared options
continue to belong to their original ancestor occurrence.

Repeating precommands are still rejected explicitly. Finite optional precommand
operands are supported and obey promotion; their values are not skipped just
because an operand spells a command name. Repetition and trailing allocation work in commands that finish
processing the input without dispatching to another command.

## Selecting and executing eras

An era is selected before its context is entered. `era()` returns the actual
executor when the body should be visited, otherwise `None`:

```python
era = e.era(immediate=True)
if era:
    with era:
        with era.build(show_help) as call:
            call.option('help', ('--help', '-h'), handle_true)
            call()
```

Ordinary eras use the same shape without `immediate=True`. There is no mock
executor for a skipped body, no separate category-selection method, and no
handler callback passed to `era()`. An empty executor is still truthy.
(Larry selected this outer-conditional shape.)

Discovery, mapping, usage, and completion visit every era body. During execution,
preparation visits eras in definition order, validates each, and executes it
if immediate. Command wrappers are subsequently visited with ordinary eras
enabled. Each era declaration advances to its corresponding
prepared executor, even when it returns `None`; skipping a body cannot shift the
association with later eras. Subcommands participate in the same execution visit:
an immediate subcommand era runs before ordinary parent eras. If the selected
command path has no immediate eras, only the ordinary execution visit is needed.

Return values never halt execution. An immediate handler can explicitly raise
`SystemExit` to terminate, for example after printing help. If it returns, later
processing continues, even if its return value is a nonzero integer.
(Larry's November 2026 decision replaces the former return-code interpretation.)

Scanning stops consuming input at its first parsing error. The command mapper
retains that error with the rightmost era reached; assigning a shared option
back to an earlier era never moves this boundary backward. For example, when
`--goober` belongs to the third precommand and `--help` to the first,
`--goober --help --unknown` leaves the error in the third era. The first immediate
era can print help and exit before that error is reported. Missing or unknown
command words are reported at dispatch, after the preceding eras.

Handlers finish describing the calls without consuming input beyond the error.
Preparation then visits eras in order, checks their inputs, reports any retained
error belonging there, and executes immediate handlers. An earlier ordinary
era's invalid input prevents a later immediate era from running. Ordinary
handlers execute only after preparation succeeds. There is no retry and no
second construction of Option objects. Scanning never searches beyond an error
for a later `--help`. (Larry's November 4 clarification supersedes the previous
discard-and-retry design.)

## Application results, policy, and diagnostics

The application boundary separates callable results from process exit status.
Successful command functions are useful as an automation interface: their values
remain data, not instructions to terminate the process.

The prototype's `Appeal(handler, name='tool', wrapper=default_wrapper)` exercises
this boundary. Its handwritten handler is a stand-in for compiler output, not a
proposal to require this positional constructor argument in production Appeal.
The lower-level `CommandProgram.run()` remains an experimental execution harness
returning the list of era results; the application interface is:

* `process(argv)` executes the selected path and returns the last executed
  precommand, command, or explicit default's result, or `None` if nothing ran.
  It prints nothing and propagates exceptions.
* `run(argv)` calls `process`. A successful return means status **0**, regardless
  of the returned data. Input errors render the `usage` template and return **2**;
  missing commands use `default` instead. `CommandError` renders `error` and
  returns its `exit_code`, **1** by default.
* `main(argv)` exits using the status from `run`.
* `SystemExit(42)` explicitly terminates command execution with status 42 and
  no diagnostic. `process` propagates it, `run` returns its status, and `main`
  exits with that status. `SystemExit(None)` means success; a non-integer exit
  value follows Python's convention of printing the value and returning 1.
* Definition/configuration errors and unexpected application exceptions are
  not caught by the application boundary; Python can print their tracebacks.
  Existing conversion failures, such as invalid text for `int`, remain input errors.

The prototype names its input and definition exceptions `InputError` and
`DefinitionError`; these play the roles of Appeal's `UsageError` and
`ConfigurationError`. `CommandError(message, exit_code=1)` is the explicit
application-error exception, not a wrapper for every unexpected exception.

The default policy is deliberately uneventful:

```python
def default_wrapper(callable):
    return callable()
```

The constructor's `wrapper` runs once around each executed precommand, command,
or explicit default. Calling its argument performs the whole recursive conversion
and command invocation, not just the final Python call. Nested converters do not
receive additional wrappers. Option objects may still be constructed during
structural mapping, as previously ruled. A custom wrapper can catch application
exceptions, translate them to `CommandError` or an input error, transform results,
or deliberately raise `SystemExit`. Merely returning an integer never exits.

The execution visitor uses the existing `EraSelection` executor to run one era
body inside the policy wrapper. It then skips that body in its outer traversal.
This keeps conversion inside the wrapper without adding callbacks or policy
branches to the generated handlers. Immediate eras execute only once, during
ordered preparation.

### Markdown templates

Each application owns an independent, mutable `templates` dictionary. Templates
are changed after construction, not through constructor arguments:

```python
app.templates['default'] = (
    'error: {error}\n\n'
    'usage: {usage}\n\n'
    '# Commands:\n'
    '{commands}\n'
)
```

The keys are `help`, `default`, `usage`, and `error`. `help` keeps the established
help-page layout. `default` is the missing-command diagnostic, **not** a default
command handler. `usage` handles input/usage errors. `error` handles explicit
`CommandError` exceptions. This design does not add a default help command or
suggest invoking one that has not been registered.

Labels such as `usage:` and headings such as `Commands:` belong to the template.
The data fields contain no such presentation. `error` and `usage` are text and
can appear inline; `commands` is a block field and occupies its own paragraph.
The help vocabulary also includes `summary`, `doc`, `arguments`, `options`, and
`topics`. The handwritten prototype has no help corpus yet: those fields are
empty rather than fabricated from implementation details. Its command summary
lists the named children; descriptions await the help corpus.

Templates are parsed as Markdown **before** data is inserted. Text values remain
literal text; structured fields insert document nodes. Thus an error message
containing asterisks or a usage operand such as `<host>` cannot accidentally
become Markdown syntax. Only referenced fields are produced. Unknown fields,
format specifiers, and inline uses of block fields are definition errors when
rendering. An empty template prints nothing without changing the failure status.
Templates initially apply application-wide; the data is local to the failing
command. Missing `remote`'s subcommand therefore shows `tool remote <COMMAND>`
and remote's children, not the root's command summary.

Option constructors may run during scanning. If help exits, ordinary option()
and finalizing __call__() methods never run. If help returns, preparation reaches
the later error without reconstructing objects. MultiOption still constructs
one receiver per owner; ordinary Option constructs one per occurrence, validates
every occurrence, and finalizes only the survivor on successful execution.
Direct `CommandProgram.prepare()` and completion do not execute immediate
handlers. Mutating configuration in an immediate handler does not reread input
already prepared; the former retry's incidental support for that is gone.

The actual converter executors implement their contexts through a small shared
`Executor` base. Nesting `build()` inside `with era` does not end the era at the
inner exit: the boundary action happens only when the outer context exits.
Exceptional exits preserve the original error and do not report a successful
call. This context bookkeeping is not a new call tree or an era record.

## Usage and completion

The usage executor runs the converter handlers directly, collecting text rather
than input. The command usage executor visits every registered command and
default through its wrapper. Neither calls user converters. Output is currently
a structural usage sketch, not a polished help renderer.

Completion accepts completed argv words and a separate unfinished-word prefix.
It inserts a distinguished string at the cursor and asks the ordinary Mapper
where that operand would go. The result reports parameter paths, basic converter
types, available option spellings, and (for a command program) command names.
The `values` mapping uses internal destinations to keep distinct inputs distinct;
the parallel `names` mapping gives their display names, observed directly from
the handlers' `argument` calls. These are completion results, not a separate
naming table used to drive execution. Usage observes those same calls.
Required opargs suppress option suggestions: dashes there are literal input.
Optional oparg boundaries allow options, using Discovery's accepted counts.
Mapper records this context on each CLI executor it constructs and propagates it
to nested converters. Parsing and completion read that same flag; completion
does not infer it by searching parents for an option-specific attribute.
Sub-option suggestions require their parent occurrence on the appropriate
instance.

For ambiguous trailing allocation, completion repeats mapping with a bounded
number of hypothetical future operands. Discovery counts fixed slots encountered
after the first repetition, including slots inside repeated converters: those
converters can have their own suffixes. This conservative trial limit is not an
accepted-argument-count interval and
does not replace the agreed initial-set/delta representation. CommandDiscovery
also computes the maximum trial limit across the command tree once; completion
uses that saved value rather than re-aggregating the catalog on each request.
Argument counts, promotion, and trial limits are static discovery facts. Which
parameter owns a cursor on a particular input is not: that is the ordinary
allocator's job. Each trial has
fresh executors and input assignments; none invokes user code or mutates a
prepared real call. Each successful trial contributes both positional and
option suggestions. A repeated instance may
exist only in a longer continuation because trailing named parameters reserve
the earlier trial's operands. Option suggestions also consider input without the
hypothetical cursor operand. This matters both for zero-operand commands and
for trailing sub-options: after `--conn host a`, another operand would start a
new repeated instance, but a trailing `--timeout` can still belong to `a`'s
connection. Both possibilities must remain available. This additional trial
does not offer options when the cursor is a required oparg.

This reuses the same scanning and allocation methods; completion has no second
parser or allocation engine. A shared `Completion` driver owns the trial loop
and result collection. `CommandCompletion` specializes only mapper creation,
command-name suggestions, and finding the relevant era; it inherits the loop.
The handler1 comparison now covers recursive
positionals and opargs, repeated pairs, multiword suffixes, nested repetition,
inner/outer suffixes, sub-option ownership, config, isolation, precommands,
inherited options, and nested command boundaries. Old expectations about greedy
optional opargs are replaced by Larry's current boundary rule, not copied.

Completion permits missing future input but not an incomplete repeated instance
before the cursor. For repeated pairs followed by a destination, after one
operand the cursor can fill the pair's second operand, not the destination.
Mapper uses its existing pending-required destinations and each repeated
instance's last assigned input position to reject that impossible trial. It
does not derive argument counts again or invoke user converters.

The preview bound covers the finite suffix positions and one repeated-body
description, including nested bodies, rather than growing with the input length.
Tests compare the bound with 16 extra future operands for 18 nested shapes at
seven input lengths, checking complete results (names and options as well as
destinations). The earlier 24-preview checks remain. Nested command tests also
check the aggregate bound. This is evidence for the supported shapes, not a
general proof for future grammar extensions.
Completing within an attached-oparg token is not implemented. Invalid completed
input produces an error rather than silently returning no suggestions.

## Option receivers

An option is optional unless its declaration says otherwise:

```python
call.option('token', ('--token', '-t'), handle_string, required=True)
```

This expresses a keyword-only parameter without a default. Once input and
config have been attached, each enabled call checks that it received its own
required options, before conversion or execution. Supplying a value is what
matters, not its truthiness. An omitted optional converter owes nothing, but
each instance of a repeated converter must receive its own option. For an
item with `name` and required `token`, `--token first a b` fails for `b`;
`--token first a b --token second` succeeds under trailing-option ownership.
An overwritten option occurrence also has to satisfy its own requirements.
Completion allows unfinished input. Operand-count derivation checks positional
assembly independently of required keyword-only values.

An Option handler uses a receiver and its actual bound method:

```python
def handle_record(e):
    record = e.instantiate(Record)
    with e.build(record):
        e.option('label', ('--label',), handle_string)
        e.positional('pair', handle_int_float)
        return e()
```

`build(record)` builds the call to `record.option`. Recursive converters,
sub-options, and omission use the ordinary handler operations. There is no
separate restricted option-method parser and no detached `self` argument.

An ordinary Option gets a fresh receiver as its occurrence is scanned. A
MultiOption gets one receiver per owning call and option destination. For an
option on a repeated converter, that owner is unknown until allocation; the
Mapper therefore uses a stand-in while scanning MultiOption opargs and constructs
the shared receiver once ownership is settled. This is still before CLI
execution. The CLI handler obtains that receiver and builds the bound method
call normally; it does not execute a stand-in method.

Every occurrence's `option()` is called, even if a later occurrence replaces it.
Only the surviving Option's `__call__` is invoked. For MultiOption, all occurrences
call `option()` on the same receiver, in occurrence order, and that receiver's
`__call__` is invoked once. Receivers are not shared across repeated owners or
separate program runs. (These are Larry's explicitly chosen lifetimes.)

Discovery, usage, and completion use non-executing stand-ins. They neither
construct user receivers nor call their methods. Normal construction during
mapping can have user-visible effects even when a later input error prevents
execution; this follows the approved construction-during-scan approach.

## Configuration and the same prepared calls

`Program.from_mapping(data)` prepares a config-only call. `Program.prepare(argv,
config=data)` and `Program.run(argv, config=data)` overlay CLI input. All three
use Mapper and the same handlers, producing the same CLI executor objects.
There is no separate config call tree or evaluator.

`build(function, section=None)` makes section selection visible in the handler:

```python
def command_copy(e):
    era = e.era()
    if era:
        with era:
            with era.build(copy, 'copy') as call:
                call.positional(None, handle_sources)
                call.positional(None, call.argument('destination'))
                call.positional(None, call.argument('mode'), required=False)
                call()
```

`CommandProgram.prepare`, `run`, and `complete` accept `config=` containing the
actual dictionary. Each era starts with that dictionary; `build(copy, 'copy')`
selects its `copy` sub-dictionary. A missing section supplies no values. A selected
function section must be a dictionary, and unknown parameter keys are errors.
Unselected sections are not validated. With `section=None`, build uses the
current configuration unchanged. Commands do not implicitly select sections by
their command names. Positional parameter identifiers do not cause any config
descent. Recursive handlers inherit the current section unchanged unless their
own build explicitly selects a further section.

The executor owns configuration access. Discovery and usage record or ignore the
section name without inspecting real data. Discovery records each era's section
and the config keys consumed by each option handler. An explicit option replaces
its configured occurrence whole: its handler receives no configured inputs.
The owning call recognizes the discarded keys without entering or converting
their values. No runtime config-path traversal is needed for argv options.
Era section selection is performed once per Mapper; the later build reuses it.
The generated handler never branches on configuration or passes dictionaries.

For `command(count: wrapped)` where `wrapped(inner: int)` has no options, the
generated leaf reads `argument('count')`, and config is `{'count': 12}`, not
`{'count': {'inner': 12}}`. Every converter still executes. If wrapped also has
an option named scale, its handler explicitly enters the count section and the
leaf can read `argument('count', 'inner')`: config is then
`{'count': {'inner': 12, 'scale': 3}}`, while usage still displays count. This
is a definite representation chosen by the handlers, not a nested-or-flat
fallback search.

Leaf handlers receive the configured scalar without stringifying it. Raw string terminals
preserve typed config objects; built-in numeric terminals check their accepted
numeric types before conversion, rejecting booleans and text masquerading as
numbers. Flags require booleans and retain `False`. Ordinary conversion is
deferred until execution, so overridden invalid fallback values are not
converted. Unknown keys and malformed nested mappings are still rejected.

Calls sharing a section also share its read-key tracking (`ConfigSection`).
Unknown-key validation happens after mapping and configured-option preparation,
so an intermediate converter cannot reject a key intended for a sibling call.
This object describes supplied configuration, not an executable grammar.

The CLI assignment wins when present. Otherwise the executor uses its named
config fallback, or leaves an optional argument omitted. Config does not remove
an input slot or redirect subsequent operands. For example:

```python
def bruiser(a, b, c, /, d=0, e=0):
    return a, b, c, d, e
```

With `{'c': 50}`, input `10 30` fills `a` and `b` and uses the fallback for `c`;
input `10 30 70` overrides `c`. No input fails for missing `a` and `b`, rather
than passing `50` as `a`. Config can address positional-only parameters by name,
but execution puts their values in the ordinary `.args` list. An omitted slot
before a later supplied value raises an unfilled-gap error.

Config supplies repeated parameters as lists or tuples, including nested
converters and their options. Configured elements precede argv elements. They
do not advance argv's named-parameter cursor or enter its trailing-operand
allocation. Each recursive element has its own mapping; a one-input converter
can also consume a scalar element. The normal handlers build those calls.
Configured repetitions are kept apart from argv repetitions until execution,
so argv option ownership cannot accidentally select a configured instance.
A config-only parent option does not authorize a CLI sub-option. The shared
ownership lookup explicitly requires an argv parent for both parsing and
completion, independent of when configured occurrences were attached.

Configured options waiting for CLI precedence to be determined are kept in
`pending_config_options`. Their fallback handlers run only if there is no CLI
occurrence. They build the same subordinate executors, including the normal
Option/MultiOption method calls, and completed entries leave the pending deque.
An argv occurrence inherits none of the replaced occurrence's omitted arguments,
sub-options, or configured repetitions. With `connection(host='localhost', *,
timeout=0)` and config `{'conn': {'host': 'configured'}}`,
`--conn --timeout 5` yields `('localhost', 5)`. Required inputs remain required.

## One record beside argv

`consumed` has exactly one outer entry per argv word. Its meaning is explicit:

| argv word | Corresponding consumed entry |
|---|---|
| A positional argument | `(executor, parameter_name)` |
| An oparg | The same kind of destination tuple |
| An option | The executor for that occurrence |
| A short bundle or attached long option | A dictionary keyed by character offset, containing occurrence executors and attached-oparg destinations |
| A structural `--` | An end-of-options marker |

For `-vn12`, offsets 1, 2, and 3 identify the verbose occurrence, the number
occurrence, and the destination for `12`. The value is read from argv at that
offset, not copied into another record. A subsequent oparg for the same option
remains at its own argv index.

Input positions use an argv index and a character offset. Allocation
fills destinations in place; it never renumbers argv. Temporary operand lists
contain positions into this record, not independent copies of option events.

An option declaration is not an occurrence. Zero, one, or several input words
may select it. Replaced occurrences remain present and are converted. The
owning executor indexes those same occurrence objects by keyword name to obtain
the final value; it does not create another account of their arguments.

## Linear allocation

Required arguments awaiting values live in `pending_required_arguments`, an
insertion-ordered dictionary keyed by `(call, parameter)`. Configured arguments
never enter it, and assigning a command-line value removes its entry. At the
end of preparation, only missing arguments belonging to enabled calls raise an
error: an unused optional converter may still have unfilled required arguments.
This replaces the former inventory of every argument used solely for validation.

Mapper records positional destinations in definition order. A repetition is
the same two-tuple shape with a starred parameter name. No special repetition
placeholder class is required.

```python
def handle_sources(e):
    with e.build(sources):
        while e.var_positional():
            e.positional('*paths', None, required=False)
        return e()
```

For mapping, the loop registers its placeholder once. The actual instances are
prepared after the surrounding operands have been apportioned. For CLI, the loop
runs once per prepared instance and then stops. Raw string repetition needs
only destinations, not a child executor for every string.

Allocation fills destinations before the repetition from the left. It identifies
the occupied suffix slots in declaration order and matches those against input
from the right. The middle is then assigned to repetition. Repeated converter
handlers run with subordinate Mappers to prepare their actual instances; nested
repetition uses this same operation again. There is no separate repeated-body
grammar interpreter.

Optional boundaries belong to the actual call executors. Supplying any input to
an optional converter activates that call, whose required arguments must then
be present. Required-input checking consults those executors and the pending
required arguments, rather than a separate annotation tree.

## Argument counts

Discovery exposes two sets, named by Larry: `argument_counts` and
`var_positional_argument_counts`. The first is a finite beginning; the second
contains offsets from its maximum. Add those offsets, then add them to the new
maximum, and continue. They are not arbitrary sums of possible instance sizes.
For example, `{0}` and `{1, 3}` accept 0, 1, 3, 4, 6, 7, 9, 10, ... but not 2.
`ArgumentCounts` stores the two sets and implements membership; it does not
contain a second implementation of allocation or count-combination rules.

Discovery asks `Mapper.accepts_argument_count()` which lengths work. That method
uses the ordinary mapper and a read-only subclass of CLI, `ArgumentCountCLI`.
It performs full structural validation and ordinary call assembly, including
positional-gap checks. Only user construction, invocation, and Option
finalization are suppressed. It does not misuse completion's partial-validation
mode or infer validity by inspecting a few internal collections.

The lengths tested have a structural bound. With no repetition, Discovery counts
all positional leaf slots and tests every length from zero through that width.
With repetition, sibling repetitions are prohibited, leaving one nested chain.
Let F be the number of fixed slots outside the innermost repeated element,
including the fixed prefixes and suffixes of enclosing repeated elements. Let W
be the full width of that innermost element. Beyond F, the bounded parts have
saturated; full innermost elements contribute W arguments each, and only the
last partial element changes acceptance. An enclosing element with repetition
absorbs its available remainder rather than creating an alternative partition.

Discovery tests lengths through F + 2W. It chooses an accepted anchor between
F and F + W, records accepted lengths through that anchor, then records accepted
offsets in the next W positions. The anchor need not be F itself: an absent
optional converter can leave a positional gap when later parameters are filled.
Choosing an accepted anchor preserves the successive-maximum representation.
This is exhaustive over a derived finite beginning and period, not extrapolation
from an arbitrary number of successful trials. Tests compare the resulting
summaries with real execution beyond the measured range, including three levels
of nested repetition.

For repeated trios followed by a required destination and optional mode, the
sets are `{1, 2}` and `{3}`, accepting 1, 2, 5, 8, ... . Neither trailing
omission nor an alternative partition rescues an incomplete trio. For the
ordinary cp example, the sets are `{1, 2}` and `{1}`.

Discovery tracks optional parameter paths that a later required operand could
promote. A required operand promotes those paths, including defaults nested in
earlier converters. A required converter that needs no input does not trigger
promotion. An absorbing converter ends the sequence: later operands reserve
from the end, rather than forcing its optional arguments or repetition to fill.
Each suffix converter still applies promotion within its own declaration.

The promoted paths are shared by Mapper, completion, and Usage. They describe
declaration positions, so repeated instances use the same facts and different
uses of a handler remain independent. Pure configuration calls retain Python's
default/omission rules rather than applying CLI promotion. Command discovery
also promotes pending optional parameters across eras when a later era needs
input, or when a named command is required. This happens before count derivation,
so parsing, completion, and usage share the promoted facts.

Counts are derived once during Program construction, not on each input.
Option handlers have separate oparg summaries in `option_argument_counts`;
their opargs do not enter the enclosing command's positional totals.
Each command era's Discovery also exposes its two sets. `EraSelection` lets
count derivation revisit one inline era through its existing command wrapper,
without running other eras or dispatching a command. Temporary option
descriptions are discarded after deriving their summaries; no second grammar
tree is retained.

These summaries describe plain positional input with no configuration or
option-triggered activation. They are not a blanket precheck for every possible
configured or option-bearing command line. Actual input still goes through the
same allocator with its actual configuration and occurrences. Discovery does
more work up front, proportional to the measured lengths and their parsing
cost; the prototype does not claim that this startup cost is negligible.

## Boundary cases

The prototype exercises the following rules. Passing these tests is evidence
for these cases, not evidence that every Appeal feature has been reproduced.

- **Promotion precedes reservation.** In `ending(first: opt2, last)`, where
  `opt2(a, b='default')`, `b` is promoted to required. Placing `ending` after a
  repeated converter does not undo that promotion: the suffix still needs three
  operands. The repetition itself can remain empty.

- **Optional trailing slots fill before repetition receives surplus.** For
  `copy(src: sources, destination, mode='normal')`, the ruled table is:

  | Input | src | destination | mode |
  |---|---|---|---|
  | `A` | `()` | `A` | `normal` |
  | `A B` | `()` | `A` | `B` |
  | `A B C` | `('A',)` | `B` | `C` |
  | `A B C D` | `('A', 'B')` | `C` | `D` |

  We do not omit `mode` to rescue an incomplete repeated pair.

- **A required outer suffix retains its operand.** If a call containing that
  `copy` converter also requires `receipt`, input `A R` gives the nested call
  destination `A` and its default mode, and gives the outer call receipt `R`.
  The linear allocator reserves required suffix slots before filling optional
  ones. It still does not backtrack to repair an incomplete repeated converter.

- **Partial converters fail.** An optional two-operand converter accepts no
  input or a complete pair; one operand starts it and fails. Repeated trios
  accept 0, 3, 6, and so on, not every count in an interval. The prototype
  enforces complete instances through allocation. Discovery derives the
  initial-set/delta descriptions using that same allocation and call assembly;
  it does not replace holes with min/max intervals.

- **Repeated options have positional owners.** With three repeated words,
  `--bold a b c`, `a --bold b c`, and `a b --bold c` affect the following word;
  `a b c --bold` affects the final word. An option within a multiword instance
  belongs to that instance. An option after a reserved suffix can still belong
  to the final repeated instance. No instance means an error.

- **A sub-option requires its parent on the same instance.**
  `--conn host a --timeout 7 b` fails if the connection belongs to `a` but the
  timeout belongs to `b`. Without `b`, the timeout belongs to the final instance
  `a` and is valid. Source-order attachment cannot borrow another instance's
  connection. These are Larry's ruled ownership semantics.

- **Conjuring activates an optional call without copying defaults.** An option
  on an optional positional converter can activate it. Its required input must
  still be present. An omitted optional host stays omitted from `.args`, allowing
  the Python default to apply.

- **Required opargs are literal; optional opargs obey dashes.** Required
  opargs consume even known option spellings and `--`. An option or active
  `--` ends optional collection; it never resumes for that occurrence.
  Optional opargs use the ordinary negative-number classification.
  That classification tries complete short-option parsing first for tokens
  beginning with a dash followed by a digit or dot, then accepts the original
  token as an argument if Python's `float()` accepts it. Underscores and numeric
  overflow are permitted; there is no finiteness check. The converter receives
  unchanged text and owns range validation. Letter-leading `-inf` and `-nan`
  do not qualify for the fallback. A lone `-` is data, not an option.
  (Larry, October 20, 2026.) These stopping rules also apply to unbounded
  opargs, superseding the earlier prohibition and consume-the-rest proposal.
  For `batch(*values)`, `-b a b -v` collects `a, b` and then handles `-v`;
  `-b a b -- tail` collects `a, b`, disables options, and leaves `tail` for
  the current command. A following command requires the same explicit boundary:
  its name alone is just another oparg. Entering that command resets dashes.
  Collection never resumes after an intervening option, including a sub-option.
  Thus `-b a --bold tail` can apply `--bold` to the final repeated instance,
  but `tail` is an argument to the enclosing command, not another batch item.

  Required inputs inside an instance remain required: if each item is a pair,
  `-b a -v` collects the pair `('a', '-v')`. After a complete pair, `-v`
  would instead end collection. Trailing named opargs are filled before
  repetition, using the same allocation as positional converters.

  Every option occurrence, finite or unbounded, collects input using its
  Discovery-derived accepted argument counts. If the current count is valid,
  the next oparg is optional; otherwise it is required. Finite options also
  stop at their maximum. The ordinary allocator then assigns these positions
  to the handler's calls. There is no separate unbounded-option allocator.
  Independent options can each repeat, as can the command's own arguments;
  sibling repetitions within any one call tree remain invalid. Completion
  uses these same counts and allocation, including reserved suffixes.

- **Bundles retain word identity.** A bundle stops interpreting letters when an
  option takes input; the rest is its first oparg. Exact registered spellings
  take precedence. `-n=3` supplies `=3`, not `3`.

- **Attachment supplies a literal first value, not a different collection mode.**
  `-q1 2 3` and `--query=1 2 3` work for a three-oparg option. Optional attached
  values are literal too. Further values follow their usual required/optional
  rules. `-j --verbose` omits an optional jobs value and processes `--verbose`;
  `-j bad` still fails integer conversion. No type-based guessing is involved.

- **Late options must be ready before their owner is called.** For a converter
  followed by another positional parameter, an option belonging to the first
  converter can appear after that later parameter. At `e()`, the CLI executor
  completes its owned option occurrences before calling the converter. Later
  playback encounters cached results. This is an explicit implementation choice
  requiring review, not a claim that all conversions follow argv order.

## Remaining design and implementation

The converter executors are `Discovery`, `Mapper`, `CLI`, and `Usage`, with
`Program` as their entry point. Their command counterparts execute the command
wrappers and own the corresponding era executors. A distinguished string marks
the completion cursor. There is no Invocation, Args, ArgumentRequest,
CommandFrame, Era record, OptionAttachments, or OptionBinding class. There is
still real bookkeeping: child calls, occurrence ownership, input positions,
optional activation, repetition, and command state. These should be judged by
whether their responsibilities are visible, not merely by counting attributes.

The next work proceeds in this order:

Larry's optional-oparg and attachment rules, adopted October 20 and implemented
in this prototype, are recorded in
[appeal.optional-opargs-proposal.md](appeal.optional-opargs-proposal.md).
The separate unbounded-oparg extension is implemented in item 5 below.

1. **Closed October 29: review redundant input indexes in the core.** `CLI.parameters` is
   now an insertion-ordered dictionary containing input positions, `MISSING`,
   child executors, or repetition deques. Execution advances an iterator started
   by `build()`; it retains the entries for configuration-source checks. The
   separate `raw` dictionary and the repetition-collection search are removed.
   Bundle positions now use character offsets, eliminating the attached-text
   dictionary and the `part - 1` indexing convention without adding a class.
   The late-option path
   at `e()` has been reviewed: mapping attaches occurrences before execution;
   the owning call resolves them before invoking its converter, and input replay
   reuses their cached results. Regression coverage checks conversion happens
   once, every repeated occurrence validates, and only the final value is passed
   to the owner. No execution change was needed. Keep handlers in charge; do not
   replace input associations with instructions for a second grammar interpreter. Saved
   errors now belong to the ordered preparation pass, as described above.
   The duplicate `CLI.children` dictionary is now removed too: option-owner
   lookup uses the child calls in `parameters`, before execution consumes any
   repeated-child deques. Fixed children remain in `parameters` after execution.

   The remaining collections have distinct jobs:
   * `consumed` records the interpretation of each argv word.
   * `parameters` supplies each call's inputs in declaration order, including
     child calls and repeated inputs. These include config-only inputs with no
     argv entry.
   * Mapper's `layout` is the flat list of destinations to allocate; `operands`
     holds the input positions awaiting that allocation. Neither is another
     copy of the input text or a second grammar tree.
   * `pending_required_arguments` contains only unfilled required destinations,
     including destinations inside optional calls that may later be activated.
     Each call's `required` set separately supplies static requiredness to the
     allocator, even after values have been assigned.
   * `options` groups occurrences by destination for validation and finalization;
     input playback instead follows `consumed` in argv order. Config-only
     occurrences have no input entry. These are distinct access needs, sharing
     the same occurrence objects.

   Configured-parent behavior is also settled: config does not make a CLI
   sub-option available before its parent option is executed. Keep `Args` in
   reserve; the current named fallback plus ordinary list works.
2. **Closed: handler1 completion comparison for supported shapes.** Added
   repeated-pair/multiword-suffix tests, wider nested-preview checks, two-precommand
   and nested-command checks, and required/optional multi-oparg boundaries.
   Fixed the impossible destination candidate after an incomplete repeated pair.
   Mid-token attached-oparg completion remains unsupported in this prototype,
   as it was before this comparison; the tests cover completion after an attached
   first oparg, not completion inside that attached value.
3. **Closed: cross-era and required-command promotion, and explicit-default rules.**
   No `valid` parameter: defining a default makes command selection optional,
   at root and subcommand levels alike. Added the application boundary, policy
   wrapper, return-data semantics, and Markdown diagnostic templates described
   above. Repeating precommands remain unsupported rather than guessed at.
4. **Closed: commands, subcommands, and per-set cycling.** Implemented the
   production dispatch rules, default command-path inputs, fresh occurrence
   state, ancestor resolution, and completion. Tests include all eight repeat
   configurations at three levels and 2,728 short command lines compared with
   production, plus the original deep cycling example, identical words at
   several depths, saturation, option windows, --, defaults, required descent,
   config, immediate calls, and conversion ordering. Required-subcommand
   completion follows execution in both the prototype and production.
5. **Closed: unbounded opargs under the optional-oparg termination rules.**
   Finite and unbounded options share collection and ordinary allocation.
   Tests cover repeated pairs, required prefixes, optional and required suffixes,
   nested repetitions, independent and nested options, attached values, negative
   numbers, unknown options, --, command cycling, current-command dash state for
   shared options, completion, config-only collections, and Option/MultiOption
   lifetimes. Configured repeated collections now support argv appends as
   described above. Production has not been changed
   to match this prototype extension in this tranche.
6. **Closed: required-option validation.** Handlers declare `required=True`
   on `option()`. Validation runs after argv/config attachment and before user
   conversion, separately for each enabled call. Tests explicitly require a
   fresh option for every repeated converter instance, including trailing
   ownership, omission, aliases, config-only repetitions, false config values,
   overwritten option occurrences, and late shared options. Completion permits
   unfinished input; usage omits optional brackets for required options.
7. Expand regression coverage and revisit the resulting architecture before
   building a signature-to-source compiler or changing production Appeal.
   The November 4 trace fixed missing repeated-option suggestions before
   trailing named parameters, in both converter and command completion.
   Their duplicated completion trial drivers are now consolidated in Completion
   and CommandCompletion. The unused Argument.position field is removed;
   actual assignments live in parameters/consumed. Config validation now checks
   selected sections once, after all eras have attached configured options;
   an earlier era no longer recursively validates a later command's section.
   Immediate recovery validates its own sections. Discovery's unused variable
   and in_option fields are removed. Completion now reuses the scanner's saved
   cursor classification rather than reconstructing required-oparg status.
   Completion now uses the scanner's classifier for negative-number prefixes.
   Inherited-option completion now uses the current scanner's option/dash state.
   Configured parents no longer enable argv sub-option completion. Explicit
   options replace their configured occurrence whole, without changing the
   generated-handler API (November 4 notes).
   With compiler work, add a test-only executor that checks handler construction
   rules, including build-before-declarations, recursively. These are generator
   invariants to test, not checks to impose on production execution. (Larry's
   decision; deferred until compiler work.)

The prototype still lacks automatic option naming, full help,
and schema. These are limitations
of this checkpoint, not decisions to remove Appeal features. There are no
concurrency or performance claims yet.

## Running the experiment

```sh
python3.14 appeal.handler2-experiment.py --test
python3 appeal.handler2-experiment.py --test
python3 appeal.handler2-experiment.py
```

The checkpoint has 225 tests, including 2,000 deterministic generated cases checked
against an independent model of repeated-flag ownership. Tests cover the sample
command, raw and converted repetition, nested repetition, suffix allocation,
sub-option ownership, conjuring, deferred conversion, bundles, commands,
precommand option sharing, command-boundary resets, usage, completion isolation,
Option/MultiOption lifetimes, config/CLI overlay, config-only nested repetition,
immediate-era selection, ordered error reporting, context boundaries,
make-style optional opargs combined with targets, suffixes, bundles, and shared
precommand options, and fresh state for successive inputs. Repeated-owner tests
also exercise sub-options inside multiword elements, after reserved suffixes,
on replaced parent options, and during completion. Section tests cover multiple
precommands, defaults, nested commands and converters, CLI precedence, malformed
selected sections, unselected sections, early options, and completion. Boundary
tests cover optional subcommands and late options without a terminal flag.
Named-input tests cover collapsed chains, explicit branching sections, separate
config keys, unnamed positional slots, optional omission, duplicate display
names, opargs, and repetition.
The original handler proposal and prototype remain
unchanged for comparison.
