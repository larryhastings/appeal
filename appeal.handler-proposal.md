# Appeal: generated handlers and shared executors

## The proposal

Compile an Appeal application into readable Python functions that describe its
command-line structure. Use those same functions to map command-line input,
describe usage, complete an unfinished command line, and construct calls from
configuration.

A handler describes what exists: a call, its parameters, its options, and its
children. An executor decides what to do with that description. The handler
never asks which executor it received.

The purpose is not merely to replace interpretation with generated Python.
The purpose is to give Appeal one description of its grammar, so that parsing,
completion, usage, and configuration cannot quietly acquire different
interpretations of the same declaration. Generated source makes that description
inspectable and gives tracebacks somewhere useful to point.

This is a proposed architecture, supported by
[the standalone experiment](appeal.handler-experiment.py). It is not a rewrite
of production Appeal. The experiment has handwritten handlers and working
executors; compiling arbitrary Python signatures into those handlers remains
to be done.

## What a handler looks like

Consider this application:

```python
def int_float(i: int, f: float):
    return i, f

@app.command()
def cmd(name, pair: int_float, extra: int_float = None, *, verbose=False):
    return name, pair, extra, verbose
```

Its generated description would have this shape:

```python
def value_string(e):
    e.value(str)

def value_int(e):
    e.value(int)

def value_float(e):
    e.value(float)

def flag_true(e):
    e.literal(True)

def handle_int_float(e):
    with e.call(int_float, counts=((2,), ())):
        parameters_int_float(e)

def parameters_int_float(e):
    e.positional("i", value_int)
    e.positional("f", value_float)

def handle_cmd(e):
    with e.call(cmd, counts=((3, 5), ())):
        parameters_cmd(e)

def parameters_cmd(e):
    e.map_option("verbose", ("--verbose", "-v"), flag_true)
    e.positional("name", value_string)
    e.positional("pair", handle_int_float)
    e.positional("extra", handle_int_float, required=False)
```

These are ordinary functions. Calling a handler does not call the user's
converter. The executor may enter a child handler immediately, remember it for
later, or collect facts about it.

For example, usage visits the verbose handler to discover that it consumes no
opargs. Command-line processing registers its spellings and visits it when the
option occurs. Configuration visits it when the corresponding mapping key is
present. None of those choices appears in the handler.

The parameter handler belongs to the function, not to its registration as a
command. If `int_float` is also a command, its command entry opens a call and
visits `parameters_int_float`. Converter use opens a child call and visits that
same parameter handler, without entering the command's dispatch or era code.
The entry owns the `with e.call(...)`; the parameter handler does not open a
second Invocation for the same function. Exiting a call describes its completion,
not permission to execute user code. Failed visits restore the executor's frame
without masking the original exception with a completion check.

The `counts` argument is a pair: an initial set of accepted operand counts,
then a set of repeating deltas. These tuples are constants in the handwritten
handlers, standing in for facts a compiler would compute once. The example
accepts three or five operands, not four. Repeated trios use `((0,), (3,))`;
repeated instances accepting one or three operands use `((0,), (1, 3))`.
(Larry reaffirmed the initial-set/delta representation, not a min/max interval.)

Starting at the initial set's maximum, add the deltas; then add them to the
new maximum, and so on. Thus the second repeated example accepts
0, 1, 3, 4, 6, 7, ... . Empty deltas describe a finite set. The representation
supports an empty accepted set as well. Its first accepted count and finite
limit, where one exists, are useful allocation facts, but do not replace its
holes with an interval.

The handler tree follows the converter tree. It preserves call boundaries rather
than flattening every converter into one long sequence of terminal arguments.
Repetition and trailing operands are explicit operations in the description;
they do not become hand-written parsing loops in generated code.

Commands, subcommands, precommands, and defaults have handlers too. A command
handler can describe an era, end it, register subcommands, then request dispatch:

```python
def handle_tool(e):
    e.era(handle_globals, share=True)
    e.end_era()
    e.map_command("commit", handle_commit_command)
    e.map_command("push", handle_push_command)
    e.map_default(handle_default_command)
    e.dispatch()

def handle_commit_command(e):
    e.era(handle_commit, terminal=True)
    e.end_era()
```

An era is the portion of processing belonging to a precommand or command call.
Ending one tells the executor about a structural boundary; it does not require
executing user code at that moment.

## Shared facts, not independent interpretations

Discovery visits the handlers to collect facts needed by more than one
executor: call signatures, parameter paths, option spellings, repetition
boundaries, and the count descriptions supplied by the handlers. It prepares
each count description once alongside the call's binding information; it does
not calculate counts by walking the parameter tree. It also rejects invalid
declarations before input processing begins, including zero-width repeated
elements that could not make progress.

One option spelling identifies one declared parameter within the command where
it is available. Two distinct converters cannot shadow each other's options
according to their position on the command line. Multiple instances of the
same repeated converter are instances of one declaration, not competing
declarations. (Larry explicitly rejected position-dependent option shadowing.)

The production compiler must implement Appeal's option-naming rules: reserve
explicit mappings first, then allocate default mappings. The prototype uses
explicit spellings; it does not yet implement that compiler.

Some stored facts are unavoidable. A spelling index is useful; so is knowing
how much input a trailing parameter needs. The architectural test is whether
those facts support the common description, or grow into another independently
interpreted grammar. This proposal does not promise to eliminate trees or
metadata. It promises to eliminate competing accounts of what those trees mean.

Compiled handlers and discovery facts belong to the application. Mutable input
state and Invocations belong to an individual run. A bound receiver belongs to
the Invocation, not to a shared compiled description. This separation permits
simultaneous calls without making one call's arguments or option state visible
to another. Thread-safe publication and no-GIL stress testing remain production
work, not demonstrated properties of this experiment.

## Mapping input into calls

Command-line processing has one input scan. During that scan it records
positional operands, consumes opargs, and builds the calls whose identities are
already known. It then allocates positional operands and attaches options whose
parents depended on that allocation. Finally, it validates and executes the
calls.

An Invocation represents a future Python call. Its arguments are stored by
parameter name; its children can themselves be Invocations. Raw values retain
their converters without running them during mapping. Omitted values remain
omitted, allowing Python defaults to do their normal job.

Most calls can be created as soon as they are encountered. Repeated calls are
different: until operands are allocated, we may not know how many instances
exist or which instance owns an option. Those uncertainties are represented
explicitly instead of being resolved speculatively and corrected later.

The prototype divides the work as follows:

| Component | Responsibility |
|---|---|
| `ArgumentRequests` | Visit a handler and record the nested requests for positional input. |
| `Mapper` | Coordinate the scan, call construction, allocation, and option attachment. |
| `OptionInput` | Visit a supplied option's handler and consume its bounded opargs literally. |
| `ArgumentAllocation` | Assign recorded operands to requests, creating repeated instances as needed. |
| `OptionAttachments` | Attach pending option occurrences to their actual parents, in command-line order. |
| `Invocation` | Prepare a Python call's argument layout and resolve it when execution is allowed. |

The request tree is temporary and per-input, but it does preserve grammar
structure, and the allocator interprets that structure. This is one derived
tree and one allocator, shared by parsing and completion—not the elimination
of tree interpretation. There is no second command-line parser or CLI replay
instruction stream.

Requests reference the prepared count descriptions rather than recursively
recomputing their static counts. Configuration can change how many operands a
particular call still needs; that is per-run information and is computed when
the request is built. It does not alter the shared count description or erase
a configured parameter's CLI slot. The request tree still gets built on each
run. Whether that remaining structure earns its keep is an architectural
question, not something a new name settles.

Every option occurrence is retained, including occurrences later replaced.
An occurrence can have its own Invocation before its repeated parent is known.
Pending occurrences include sub-options as well as their parent options.
After allocation, a shared positional-ownership rule identifies the parent
instance; attachment does not hunt through unrelated instances for a convenient
match.

Conjuring uses the same machinery. Supplying an option of an optional converter
can require that converter's Invocation to exist even though no positional
operand requested it. Allocation creates the required child calls within that
Invocation. Conjuring constructs call state; it does not prematurely execute
the converter or copy its defaults into the argument dictionary.

Once mapping is complete, an Invocation prepares its Python argument layout
once. Parameter kinds determine what goes in positional arguments and what goes
in keyword arguments. Required omissions and unresolved positional-only gaps
are errors. Conversion and user calls happen only after structural preparation.

## Commands, eras, and execution

One command-line cursor is shared across the selected command tree.
`CommandMapper` enters the appropriate handlers, maps their eras, and chooses
the next command. It does not hand slices of the remaining command line to
independent parsers.

The per-call state for an entered command's precommand eras is created together.
That lets an option belong to a later precommand even when the option occurs
early in the input. A shared availability calculation determines which
spellings are visible and preserves their original destination. Usage and
completion use that calculation too.

In the prototype, eras within a command group make their options available to
one another. An era marked `share=True` forwards its options into child
commands. Inherited options continue beyond a command when its final era
shares; a handler with no eras introduces no such boundary. These are explicit
prototype policies to inspect, not an assertion that every detail has received
a separate ruling.

Mapping proceeds across eras before ordinary user execution.
(Larry required one consistent mapping approach across all eras, rather than
an optional lookahead path alongside a direct parser.)

Execution owns a queue of entered eras and, if mapping stopped on a structural
error, that error. Immediate eras are handled first. If they do not halt
execution, the saved error is raised, or the ordinary calls are structurally
validated and executed in era order. Completed work is removed from its queue;
later execution does not infer completion from an unrelated flag.

This allows an already-recognized immediate help handler to take precedence
over a later ordinary error without teaching generated handlers about help.
It does not mean searching beyond the first scan error to find an otherwise
unseen help option. The experiment's immediate halt convention is a nonzero
integer return, excluding booleans; it does not yet implement the full ordinary
command return protocol or command cycling.

## Other uses of the same handlers

Usage visits the grammar without reading input. It records optional and
required operands, converter grouping, options, and command structure. The
experiment implements this basic rendering. A production help renderer would
add documentation and presentation without defining another argument grammar.

Completion uses the mapper with a distinguished unfinished word. It never
calls user converters. Within an oparg, the option handler determines the value
being completed; dash-looking text remains an oparg, not an option candidate.

A positional completion can be less definite. The cursor may eventually
belong to a repeated operand or to a reserved suffix, depending on how many
words follow it. Completion therefore explores possible operand counts through
the same allocator and combines the resulting possibilities. It also previews
option attachments so that an apparently available sub-option is not suggested
for an instance lacking its parent option.

Those previews do not mutate already-recorded option calls. The input prefix
is scanned once, not reparsed for every candidate. Nevertheless, completion
can allocate several temporary call trees: at most `trailing_width + 2`
attempts at a positional cursor, covering the prefix without that operand and
zero through `trailing_width` future operands. That bounds the number of
attempts, not the total work regardless of input size. The claim is one scan,
not one allocation. This is the most intricate remaining part of the prototype
and deserves particular scrutiny.

Configuration visits the same converter handlers using mapping keys instead of
command-line words. It builds the same kind of Invocation, preserves typed
values, and reports unknown keys. A partial configuration can leave required
parameters unfilled for subsequent command-line input. CLI overlay updates
those very Invocations by parameter name; it does not build a parallel call
tree and merge converted results afterward.

Nested configuration is the default. Any flattened representation must be
explicit, not a try-nested-then-flat heuristic. (Larry's ruling; explicit
flattening is not implemented in this prototype.) Command/precommand config
routing and overlay of configured repeated collections remain unimplemented.

Schema generation, help, CSV readers, and MCP integration are intended consumers,
not working prototype features. They should describe or fill the same calls.
They must also acknowledge limits: an arbitrary Python converter does not
necessarily have a faithful external schema. Sharing the grammar does not
make unsupported type information appear.

## Boundary cases and their semantics

The following cases define the interesting edges of the design. They belong to
one set of rules, not alternate parser modes.

1. **Trailing operands take their share before repetition takes the surplus.**

   ```python
   def sources(*paths):
       return paths

   @app.command()
   def copy(src: sources, destination, mode="normal"):
       return src, destination, mode
   ```

   | Input after `copy` | `src` | `destination` | `mode` |
   |---|---|---|---|
   | `A` | `()` | `"A"` | `"normal"` |
   | `A B` | `()` | `"A"` | `"B"` |
   | `A B C` | `("A",)` | `"B"` | `"C"` |
   | `A B C D` | `("A", "B")` | `"C"` | `"D"` |

   Required operands remain protected. Optional trailing slots fill before
   additional operands go into the earlier repetition. Allocation still fills
   terminals left-to-right; it cannot skip an optional terminal in the middle
   merely to satisfy a later one. (Larry explicitly ruled the table above;
   production Appeal still needs the corresponding change.)

2. **Repeated converters consume complete instances.**

   ```python
   def trio(a, b, c):
       return a, b, c

   @app.command()
   def trios(*trios: trio):
       return trios
   ```

   This accepts zero, three, six, and so on, not every count between zero and
   infinity. Nineteen and twenty operands fail. Nested repetition is permitted,
   with greedy inner consumption; sibling repetitions remain illegal. There is
   no invented separator or search for an arbitrary partition that happens to
   fit, and repetition must make progress.

   Production argument-count analysis must preserve such holes. The prototype
   carries the initial-set plus repeating maximum-step/delta descriptions
   directly in its handlers; tests compare declared count sets with actual
   acceptance, including gapped repeated bodies and reserved suffixes.
   The reasoning and scope are recorded in the
   [call-state design notes](appeal_call_state_design_notes.md).
   Automatically deriving those descriptions from arbitrary signatures remains
   compiler work. They do not authorize searching for a different partition
   when greedy allocation fails.

3. **Options on repeated converters follow positional ownership.**

   ```python
   def word(s, *, bold=False):
       return s, bold

   @app.command()
   def words(*words: word):
       return words
   ```

   | Input after `words` | Bold instance |
   |---|---|
   | `--bold a b c` | `a` |
   | `a --bold b c` | `b` |
   | `a b --bold c` | `c` |
   | `a b c --bold` | `c` |

   Between completed instances, an option belongs to the next instance if one
   exists; otherwise it belongs to the final instance. An option amid the
   operands of a multiword instance belongs to that instance. With no instance
   to receive it, it is an error. The final-instance rule also applies after
   operands reserved for a suffix. (Larry confirmed positional ownership,
   including the forgiving trailing-option rule.)

4. **A sub-option needs its parent on that same repeated instance.**

   ```python
   def connection(host, *, timeout=0):
       return host, timeout

   def word(s, *, conn: connection = None):
       return s, conn

   @app.command()
   def words(*words: word):
       return words
   ```

   `a --conn host --timeout 7 b` attaches both options to `b`.
   Without `b`, both attach to `a`.

   By contrast, `--conn host a --timeout 7 b` fails: the connection belongs
   to `a`, while the timeout belongs to `b`, which has no connection.
   Removing `b` makes that input valid. A sub-option cannot borrow an earlier
   instance's parent, and its parent must have appeared before it on the
   command line. (Larry explicitly chose this interpretation.)

   This is why pending option occurrences are attached in source order after
   repeated instances are known. It also constrains completion: suggesting
   another word can be wrong if that word would move a pending sub-option to
   a parentless instance.

5. **Conjuring does not waive required arguments or supply defaults explicitly.**

   ```python
   def connection(host="localhost", *, timeout=5.0):
       return host, timeout

   @app.command()
   def fetch(conn: connection = None):
       return conn
   ```

   `fetch --timeout 2` creates a connection call and lets Python supply its
   default host. Plain `fetch` leaves `conn` omitted. If `host` had no
   default, supplying only the timeout would not make the call complete.
   Within repetition, only the instance owning the option is conjured.

6. **Opargs ignore dashes; unbounded opargs are prohibited.**

   If an option takes two required opargs and one optional oparg,
   `--foo -a --snack -c` supplies all three literally. Known options and
   `--` receive no special recognition while being consumed as opargs.

   An option's operand-consuming converter tree may not contain `*args`,
   even indirectly. Discovery rejects the declaration. (Larry's ruling:
   disallow now; retain “consume the entire remaining command line literally”
   as a possible future design.) Stopping repetition at a dash-looking word
   is not an alternative rule hidden in the implementation.

7. **Optional opargs and short bundles require no guessing.**

   A make-style `-j` can mean one job when omitted, an unspecified count when
   present without an oparg, and four jobs for `-j4` or `-j 4`.
   `-j=4` supplies the literal string `=4`; it is not another spelling of
   `-j4`. Likewise, `-j --verbose` consumes `--verbose` as its oparg and
   can fail integer conversion.

   Short bundles process flags until an option accepts an oparg, at which point
   the attached remainder is that oparg: `-vj4` means `-v` followed by
   `-j4`. An explicitly registered spelling takes precedence over splitting
   it as a bundle.

8. **End-of-options state has an explicit command-boundary policy.**

   Outside opargs, the first `--` disables option recognition; later ones are
   operands until a command boundary. Entering any command or subcommand
   restores option recognition, independently of option sharing. Command names
   can still be selected after `--`. (Larry: "Click rule. Reset at every
   command/subcommand.")

   The existing prototype still carries this state according to option sharing;
   replacing that behavior and its regression expectations is pending rewrite
   work. The ruled behavior separates which options are available from whether
   option recognition is enabled. Consumption of `--` as an oparg remains literal.

9. **Configuration fills named slots; CLI input overrides those slots.**

   ```python
   @app.command()
   def bruiser(a: int, b: int, c: int, /, d=0, e=0):
       return a, b, c, d, e
   ```

   Given configuration values `c=50, d=80, e=100`, CLI operands `10 30`
   produce `bruiser(10, 30, 50, 80, 100)`. Adding `70` overrides `c`;
   it does not produce both a positional value and `c=50`. With no CLI
   operands, missing `a` and `b` are errors, not an invitation to slide
   configured values left. (Larry: allow config names, reject unresolved gaps.)

   A configured trailing destination remains a CLI slot. With a repeated
   source followed by destination configured as `backup`, no operands keep
   that fallback; `A` overrides it; `A B` assigns `A` to the source and
   `B` to destination. Configuration changes what may be omitted, not where
   supplied operands belong.

   Typed `False` stays false. Replaced configuration values need not be
   converted, but replaced CLI occurrences still undergo their required
   validation. Overlaying configured repeated collections is explicitly
   rejected for now; append-versus-replace semantics have not been decided.

10. **Repeated options validate occurrences without necessarily finalizing them.**

    Ordinary repeated options validate every occurrence and pass the final
    value to their parent. The intended `Option` lifecycle uses a new object
    for each occurrence, calls each object's `option()`, and calls
    `__call__()` only on the surviving object. `MultiOption` uses one object,
    calls its `option()` repeatedly, then finalizes it once.
    (Larry explicitly chose this distinction and surviving-only finalization.)

    Recording all occurrences makes this possible; discarding an occurrence
    from the parent's final arguments must not erase its validation work.
    The experiment does not yet implement the full Option/MultiOption
    lifecycle. It must not claim that deferred ordinary conversions alone
    demonstrate that contract.

## Generated source, debugging, and cost

Use generated source rather than closure-based instruction loops.
(Larry chose source generation, favoring implementation clarity and debugging
over a small construction-time difference.)

Emit straightforward calls like the examples above. Keep user callables and
arbitrary default objects in a supplied namespace rather than trying to encode
their meaning with `repr`. Give generated code meaningful filenames and retain
its source for inspection and tracebacks. The compiler should be boring:
signature interpretation and declaration checking should not be scattered
through its text-emission machinery.

The [construction benchmark](appeal.handler-benchmark.py) compared emitted source
with closures that loop over recorded operations. For a nine-handler recursive
example, construction plus discovery was about 85 microseconds for closures and
278–285 microseconds for source on Python 3.14/3.15: roughly 0.2 milliseconds
extra for source. Larger applications scale differently; the 900-handler case
was approximately 8.5 milliseconds versus 30–31 milliseconds.

Those are measurements of the earlier benchmark workload, not startup promises
for the current architecture. The harness does not include a finished
signature compiler, and its closure implementation does not represent every
possible closure design. No new startup-performance claim follows from the
mapping rewrite.

The optimization target is a successful command-line run, including startup.
Precompiled modules might eventually avoid compilation cost, but serializing
arbitrary callables and defaults introduces separate problems. Precompilation
is a possible benefit, not a prerequisite or justification for this design.

## Evidence and remaining work

The experiment currently passes 214 tests on Python 3.14.7 and Python 3.15.0.
Coverage includes recursive converters, grouped and nested repetition, trailing
reservation, repeated-instance option ownership, selective conjuring, command
boundaries, sharing, immediate execution, completion, and configuration overlay.
The protocol tests also exercise command/converter reuse of a parameter handler,
exception unwinding, and reuse of prepared counts without reconstructing them
during mapping or completion. One test checks 6,000 deterministic generated
inputs against an independent positional-ownership model. Source and closure
reconstruction checks also pass.

Run the standalone suite with:

```sh
python3.14 appeal.handler-experiment.py --test
python3 appeal.handler-experiment.py --test
```

Passing these tests demonstrates the exercised cases, not that every existing
Appeal feature has been reproduced or that every historical behavior was
authorized. The proposal must still survive review of both its semantics and
its implementation.

Before a production rewrite, the remaining work includes:

- A real signature-to-handler compiler, including default option allocation.
- The complete Option/MultiOption lifecycle and production converter contracts.
- Variable-width precommands and the remaining trailing-operand shapes beyond
  the prototype's supported fixed-width and single-word optional suffixes.
- Command cycling and the full ordinary execution/return protocol.
- Command/precommand configuration routing, explicit flattening, and a decision
  about overlaying configured repeated collections.
- Config-aware completion and completion within attached option tokens;
  current completion concentrates on an unfinished word at the end of argv.
- Full help, schema, and other reader integrations.
- Production startup measurements and concurrency testing.

Unbounded opargs are deliberately forbidden, not an unfinished item to enable.
Likewise, this proposal does not authorize scoped option shadowing or heuristic
configuration lookup in the name of feature parity.

The next architectural review should concentrate on three questions. Does the
temporary request tree earn its per-run construction cost and complexity, with
static count facts now supplied by handlers? Can completion's multiple
allocations remain understandable and faithful to the same ownership rules?
Does deferred-error handling preserve
immediate behavior without creating exceptions throughout ordinary execution?

The proposal earns its place only if the resulting Appeal has fewer independent
interpretations of a command, clearer call construction, and generated code
that a human can read. Replacing a Plan tree while preserving all its competing
walkers under new names would not meet that standard.
