# Call-state design working notes

Started September 24, 2026, at 4036e9e. Historical design discussion followed
by implementation checkpoints; the current-status summary below supersedes
older TODO labels and design decisions in the chronological notes.
This is not the general delta-review report.

## Current review status — October 12, 2026

- Delta review E01–E09: addressed. E02 and E07 were explicitly reverified and
  closed with permanent regression tests; E08 was implemented in sibling big.
- Recursive Option.option signatures: implemented through shared Plans and
  Invocations. Option owns a fresh receiver per occurrence and finalizes only
  the last; MultiOption owns one shared receiver and finalizes once. Both use
  __init__(default), option(...), and __call__(). MultiOption is permanent,
  NOT a deprecated alias. Earlier alias decisions below are superseded.
- Readability work implemented: Invocation interface, consumed/deferred work
  queues, _EraState.scan, parsing diagnostics on _ParseState, _queue_default,
  and staged/_StagedCall names. The whole-function traversal readability pass
  is complete: _run_node is now _scan_node, with comments explaining the scan
  sequence. It retains ran_a_command and no return value.
- Still open: the broader config/argv guided review.
- Input-reader cleanup batch and CSV data-loss fixes are implemented; the
  explicit **kwargs policy is documented/tested, and unlisted CSV headings
  again retain their names. These are completed items, not pending proposals.
- Migration audit: execution/CLI documentation batch completed below; the full
  0.6.4 public API inventory remains open, especially constructor/decorator
  controls, readers, presentation APIs, and remaining converter details.
- No new production behavior was approved or changed by the documentation
  batch. Future possible lost features or unsettled semantics need discussion.

### Fixed review queue — October 12, 2026

Larry requested a concrete, fully enumerated queue rather than discovering one
new task on every "commit and next". The previous next-items WERE generated
during ongoing inspection, not drawn from an undisclosed complete list. This
queue replaces the broad outstanding-work headings. It is the remaining scope
of this pass, not a claim that every possible bug in Appeal has been found.
No implementation in this queue is approved merely by being listed. Discuss
semantic choices and substantial shapes; batch straightforward fixes/docs.
Any later discovery must be explicitly added, not silently extend the review.

The numbered order below is the order we will examine the items; Q identifiers
are stable references, not execution order. First resolve the small known range
regression and bring the specification tests into the normal suite. Then make
the namespace change before restructuring the implementation. Review Plan
construction before its runtime consumers, settle reader and converter behavior,
and finish with one consolidated migration-documentation batch.

1. Q01 — Range validation and NaN. CLOSED October 12.
    Follow-up ruling: reject all non-finite float inputs, before range checking
    or clamping, even with infinite bounds. Uses math.isfinite only for floats
    (including subclasses), so large integers are not coerced to float.
    Tests cover signed/case-varied NaN/inf/infinity, overflow text, typed inputs,
    config, both readers and argv, with and without clamping; finite behavior
    and arbitrarily large integer bounds remain unchanged.
    Range validation now requires start <= value <= stop for acceptance.
    Clamping still handles ordered out-of-range values, but rejects NaN rather
    than selecting an arbitrary bound. Regression tests cover direct conversion,
    typed validation, mapping/iterable readers, and argv, with and without clamp.
    Full test suite and all 18 standalone call-state specification tests pass.

2. Q08 — Put the call-state specification under the normal test runner. CLOSED October 12.
    Accounted for all 18 examples in tests/test_invocation.py, adding four tests
    and strengthening existing assertions. Removed the redundant standalone file
    and its packaging exclusion. Positional-only declarations remain guarded and
    use exec so older interpreters can parse the test module. Full suite passes,
    including 89 Invocation tests; existing CI already runs this module.

3. Q16 — Separate public package exports from internal implementation names. CLOSED October 12.
    frontend, backend and converters are explicitly eager, ordinary submodules.
    ParseState, EraState, StagedCall, ConfigSection and their helpers now live in
    backend; helpers combining Plans live in frontend. Module-level implementation
    classes/functions in the three core modules use ordinary names; class-private
    methods retain underscores. Internal callers qualify cross-module references.
    No new modules or compatibility aliases for relocated internals were added.
    A separate proposal to put an Appeal instance's internals under app._core
    was discussed and deferred: not part of this release's review queue.
    Deliberate public exports, including Option, validators, option classifiers,
    and public construction helpers remain on appeal. Optional features stay lazy.
    The iterator snippet moved verbatim to backend, with updated refresh commands;
    both snippet checks pass. The full suite passes, including 90 Invocation tests
    and a fresh-process namespace/eager-import test.
    Branch-coverage comparison against committed 9396bd6: both report 99%, with
    exactly 36 missed statements and 18 partial branches. No new coverage gaps;
    the iterator snippet's existing gaps moved from __init__ to backend. The
    temporary baseline worktree was removed after comparison.
    Smoke benchmark: 100 fresh-process samples per case, five warmups, pinned to
    the same CPU. Raw medians before/after (ms): Python 8.980/8.905, import
    12.011/12.095, grep 14.204/14.215, git commit 14.859/14.892. After subtracting
    each run's interpreter baseline: import 3.031/3.191, grep 5.224/5.311,
    git 5.879/5.987. Small differences, no substantial end-to-end regression.

4. Q02 — Stop inspecting a converter's signature repeatedly. CLOSED October 12.
    Larry explicitly chose a process-lifetime cache in frontend.signature,
    superseding the proposed build-local lifetime: finish modifying signatures
    before handing callables to Appeal. Successful reads are cached by identity,
    retaining the callable to prevent id reuse; no hashing/equality assumptions,
    no invalidation or Build plumbing. Concurrent misses share the installed
    result via setdefault. Failed reads are not cached.
    Tests verify one read per callable across commands/apps, bound versus unbound
    methods (including wrappers), unhashable callable objects and explicit
    signatures, classes and inspect fallback, first-read retention after mutation,
    and independent registration declarations. README documents the lifetime rule.

5. Q06 — Untangle SignaturePlan construction. CLOSED October 12.
    Construction remains on SignaturePlan, not an external builder. Its 31-line
    constructor calls ordinary-named methods to read/distribute declarations,
    add positional/variadic/option parameters, consume **kwargs declarations,
    validate leftovers, and reserve trailing arguments before Plan initialization
    and analysis. Removed the unused aimed_usage set.
    Build is renamed PlanConstructionContext throughout the frontend. The new
    SignaturePlanConstructionContext holds a reference to it plus the current
    signature's temporary work; no inheritance, copied shared-context fields,
    retained context on the Plan, or external construction class. TuplePlan and
    ElementsPlan still construct themselves without additional context classes.
    Existing recursion, Plan reuse, declaration precedence and parsing rules are
    preserved. Added tests for shared versus isolated child contexts, consumption
    of dotted/extra declarations, inherited documentation, and reference ownership.
    Full suite passes, including 98 Invocation tests. Coverage remains 99%.
    Interleaved smoke benchmark against committed 5b49b49: 100 fresh-process
    samples per case, five warmups, one pinned CPU. Before/after raw medians (ms):
    Python 9.599/9.507, import 12.863/13.090, grep 15.232/15.305, git 16.043/16.122.
    After subtracting each interpreter baseline: import 3.264/3.583,
    grep 5.633/5.798, git 6.444/6.614. About +0.17 ms incremental CLI overhead;
    no optimization or alternate fast path added. Temporary baseline worktree
    removed after comparison.

6. Q07 — Option-finalization refactoring CANCELLED by Larry.
    Larry rejected scoped options: within one command/subcommand an option
    spelling must identify exactly one parameter, not select its destination
    by operand position. Do not polish or preserve that rejected behavior.
    Removal remains outstanding, separate from this cancelled cleanup.
    Finish the remaining finite queue, then independently audit behavior and
    approval evidence against a frozen revision. The resulting tree is a
    prototype, not a release-ready or design-verified implementation. Tests and
    comments claiming rulings are not evidence of Larry's approval.

7. Q03 — Remove the obsolete callable-wiring pass. CLOSED October 12.
    Removed Converter.converter, fixup_converters/_fixup_children,
    child_converters, the generated child-wiring hook, and build_converters'
    second walk. The only reader of the copied callable was its own wiring
    guard. Generated classes retain their Plans; Invocation calls through the
    Plan. Terminal/ArgumentInstruction and binding converter fields remain live
    and unchanged. Updated the tour and added a regression test covering nested
    function/class converters, repeated calls, and the absence of duplicate
    callable state. Full suite passes, including 99 Invocation tests.

8. Q04 — Separate static registration analysis from per-call binding. CLOSED October 12.
    build_class now walks the Plan once, storing InstructionTemplate and
    RepeatTemplate descriptions on the generated class. Converter.register binds
    fresh instructions to each invocation without rewalking the Plan. Removed
    the now-unused Converter instruction factories. handlers_of uses a small
    OptionRegistry and register_options, not a scratch Engine or operand stack.
    Engine shares the registry initialization; both paths use the existing
    instruction binding methods. No new parsing rules or scoped-option-specific
    abstractions. Existing scoped-option behavior is still present pending its
    separate removal. Added isolation/option-only registration regression
    coverage; the tour describes the new structure.

9. Q05 — Give _fill_argument a readable structure. Design proposal.
    Location: backend.py, Engine._fill_argument (about 120 lines).
    It mixes reserved trailing values, greedy option operands, ordinary leaf
    operands, repeated-child termination, early-created children, and config
    Invocation reuse. Separate those responsibilities into named operations while
    leaving their ordering visible. Reuse the existing ownership/Invocation model;
    no new parser and no new argument-consumption semantics.

10. Q09 — Decide/document nested converter input in iterable/CSV rows.
    Location: load.py, _Reader.child/sequence; old README 'read_iterable'.
    0.6.4 docs explicitly describe flat rows for nested converters; v1 expects one
    nested item per converter. For pair(a:int,b:int) and command(p:pair,x:int), v1
    rejects [1,2,3] but accepts [[1,2],3]. CSV cannot directly express that nested
    item. Establish whether to keep the new shape or restore flat-row behavior.
    An old-checkout execution probe currently fails inside CharmAssembler with an
    unexpected usage_name keyword; do not present that as a successful old-runtime
    comparison. The old documented promise is nevertheless clear.

11. Q10 — Decide what an empty first_row_map means.
    Location: load.py, read_csv; old Appeal.read_csv.
    Old code used truthiness: {} selected positional reading. V1 checks None:
    {} selects heading-name reading with no renames. With headings ['b','a'],
    row ['B','A'], and callable(a,b), v1 produces ('A','B'); old dispatch would
    feed positions ('B','A'). Choose and document, without guessing from content.
    This was deliberately left unchanged when restoring unlisted heading names.

12. Q14 — Finish the converter/default migration matrix. Bounded verification batch.
    Compare ordinary annotation-free defaults: str/int/float/bool/complex, None,
    empty and nonempty list/tuple, and a custom-class instance; positional versus
    keyword-only. Check explicit @option annotation/default overrides, accumulator
    element conversion, mapping key/value conversion, and validate's inferred versus
    explicit type. Existing Option lifecycle, mapping token syntax, counter rename,
    boolean Validator fixes, split behavior and negative ranges are settled, not
    reopened. Use old source/tests when old runtime probes fail and disclose that
    limitation. Record each difference as intentional/documented or a concrete
    regression; no catch-all compatibility layer.

13. Q11 — Document automatic-option callback migration. Documentation batch.
    Location: frontend.py, default_options/default_long_option/default_short_option
    and _PolicyRegistrar; old README callback API.
    The old callbacks received (app, callable, name, annotation, default); v1 sends
    (registrar, callable, name) and permits spelling registration, not annotation
    or default overrides. Give an actual old/new callback example and explain
    declaring overrides explicitly. No speculative compatibility adapter.

14. Q12 — Finish constructor-setting migration documentation. Documentation batch.
    Exact remaining old arguments: help, parent, log_events, option_space_oparg,
    short_option_equals_oparg, short_option_concatenated_oparg.
    Explain current help/default_mappings controls and child registration; distinguish
    removed controls from already-fixed parsing policy. Check whether old controls
    actually worked (option_space_oparg=False explicitly refused in old code).
    Keep the settled literal short-option equals rule. Do not restore switches.

15. Q13 — Finish method/decorator migration documentation. Documentation batch.
    Exact remaining surfaces: usage, version, error, compute_usage, render_docstring,
    format_positional_parameter, option_signature, processor, command_method, and
    app_class(bind_method=...). Describe current help flags/print_version/error
    raising and class registration where applicable; identify removed introspection
    and lifecycle entry points without inventing drop-in replacements. Distinguish
    public documented entry points from old compiler implementation methods.
    New feature requests uncovered here require a separate explicit decision.

16. Q15 — Reconcile stale comments/docs after the refactors. Documentation batch.
    Concrete examples: Appeal.__init__ still says config is 'Options only, never
    positionals'; README calls read_iterable an 'argv-style list' without explaining
    the outer row iterable; generated-converter comments refer to removed standalone
    compilation and reading callables off annotations; tests mention removed reader
    wrappers. Correct these along with Q03/Q09/Q11–Q14, and finish the migration
    checklist instead of leaving a perpetual generic 'inventory open' label.

E01–E09 and the approved recursive Option work are closed. Historical calibration
questions about pending work and config child construction were resolved by the
Invocation and consumed-queue changes; they are not additional outstanding tasks.
Snippet refresh is complete in Appeal 91a8867 and big 25ad4b2. The pre-existing
big tests/test_all.py modification and unrelated untracked files were not committed.

## Agreed semantics

- Omitted Python defaults remain omitted from the actual call.
- Explicit None is a supplied value, not an absence marker.
- Config supplies partial, named assignments, including positional parameters.
- Argv retains its declared positional interpretation regardless of config.
- Argv wins before value conversion and Python call assembly.
- Prefer args for the contiguous supplied positional prefix. Named values after
  an omitted default can use kwargs if their Python parameter kind permits it.
- Config may name positional-only parameters; final delivery is positional.
- Reject unresolved positional-only gaps instead of injecting default values.
- Argv and mapping/config input contribute to the same call-state machinery.
- Preserve deferred conversion, immediate-action precedence, nested-call identity,
  and existing option occurrence/override semantics.

## Executable specification

The former appeal_call_state_spec_tests.py is now consolidated into
tests/test_invocation.py. Signature-preserving wrappers record actual args and
kwargs, so Python defaults cannot mask unwanted explicitly supplied arguments.
All examples exercise public entry points, not just Invocation directly.
Run python3 tests/test_all.py; no separate specification command is needed.

Coverage accounting for the 18 original examples (test names below are in
tests/test_invocation.py):

| Original example | Permanent test (without test_ prefix) |
| --- | --- |
| Argv omits positional/keyword defaults | argv_omits_defaults |
| Mapping omits positional/keyword defaults | mapping_omits_positional_and_keyword_defaults |
| Iterable omits trailing default | mapping_and_rows_leave_python_defaults_omitted |
| Mapping explicit None is supplied | mapping_explicit_none_is_not_omission |
| Named value after omitted default uses keyword | mapping_and_rows_leave_python_defaults_omitted |
| Partial config completes argv | partial_config_and_argv_use_declared_positions |
| Argv replaces valid config | partial_config_and_argv_use_declared_positions |
| Overridden invalid config is not converted | partial_config_and_argv_use_declared_positions |
| Config does not shift argv positions | partial_config_and_argv_use_declared_positions |
| Late config cannot fill missing early parameters | late_values_do_not_fill_earlier_required_parameters |
| Complete mapping delivers contiguous positional values | mapping_delivers_contiguous_parameters_in_declaration_order |
| Config names required positional-only parameter | config_completes_required_positional_only_parameters |
| Argv fills positional-only config gap | positional_only_config_names_and_unresolved_gaps |
| Mapping rejects positional-only gap | positional_only_config_names_and_unresolved_gaps |
| Overlay rejects positional-only gap | positional_only_config_names_and_unresolved_gaps |
| Absent nested call stays absent | nested_call_is_absent_or_shared_by_both_inputs |
| Config alone activates nested call without defaults | nested_call_is_absent_or_shared_by_both_inputs |
| Argv and config fill one nested call | nested_call_is_absent_or_shared_by_both_inputs |

## Starting implementation (before this work)

- frontend.signature already reads positional-only kinds. SignaturePlan lowers
  positional-only and positional-or-keyword parameters into Slot objects that
  no longer retain that distinction. Retain the original parameter metadata at
  this boundary; do not inspect the callable again at execution.
- backend.Converter owns args/kwargs plus parsing-related state. The generated
  register method creates instructions targeting this object. _fill_argument
  appends defaults, child objects, or deferred value records into args; list
  lengths also participate in parsing/window bookkeeping.
- _config_vet resolves names but rejects scalar positional config. _config_apply
  traverses args by index, applies options directly, or invokes load._read_group
  separately for a child argv did not instantiate.
- load._read_group_args and _read_sequence independently build positional lists,
  add defaults, and convert/invoke children. _read_group calls plan.callable
  directly rather than the Plan's calling-convention hook.
- backend.Converter.__call__ finishes its records and invokes Plan(args, kwargs,
  bound). MethodPlan and BoundInnerPlan already own specialized calling rules.

## Original proposed shape (superseded by the Invocation decision below)

CallState represents one prospective invocation of one Plan. It owns supplied
parameter assignments, not a prematurely assembled Python args/kwargs pair.
Its Plan supplies parameter identity, declaration order, kind, defaults, and
converter metadata. Assignments carry source/provenance and deferred values;
absence is represented by no assignment. Nested calls are child CallStates,
created only when input or required-converter policy calls for them.

The existing backend.Converter should evolve toward this role, rather than
permanently coexist with a second mirror of its args/kwargs. Move parser-only
progress (counts, windows, reservations) to parser state as necessary. The two
structures answer different questions: tokens consumed versus parameters supplied.

Input readers address parameters identified by the Plan. CLI option recognition
retains the selected OptionRule as well as its destination: two spellings may
have distinct converters or policies while feeding the same Python parameter.
Config resolves its names against that same metadata and feeds the same state.
Retain resolved assignments rather than vetting them again at execution.

Responsibilities/method vocabulary, not final API:

- supply(parameter, deferred_value, source): resolve source precedence at the
  destination. Reuse existing repeatable-option semantics; don't reduce every
  occurrence to a last-write-wins dictionary assignment.
- child(parameter): retrieve/create this parameter occurrence's nested call
  state, so argv and config feed the same eventual invocation.
- check_complete(): check supplied/omitted structure without invoking converters;
  diagnose missing required parameters and impossible positional gaps.
- arguments(): after deferred resolution, emit the longest contiguous supplied
  positional prefix, allowed later named values, and explicit keyword-only input.
  Never append a late positional value across a missing earlier parameter.
- invoke(bound): use the Plan's existing calling-convention hook.

This is one invocation tree, not a parallel grammar tree. Shared Plans may have
many runtime occurrences, including repeated uses of the same converter.

## Implementation boundaries to investigate next

1. Requiredness currently surfaces during argv filling. Config can now satisfy a
   missing positional parameter: completeness must be judged on the assembled
   state, still within structural scanning and before ordinary user code runs.
   Preserve immediate-action precedence. Do not blanket-ignore scan errors.
2. Supplied config must not change argv operand positions. Trace command-boundary
   and repeated-window handling before changing when a missing operand is raised.
3. A nonempty *args following an omitted fixed parameter cannot be passed without
   occupying that parameter's position. The no-default-injection rule implies a
   gap error here too; illustrate and confirm this before encoding new policy.
4. Explicit decorator default overrides may differ from Python defaults. Preserve
   their intended semantics; distinguish policy-supplied values from materializing
   the callable's own default. Consult Larry if the contracts conflict.
5. Whole-option argv precedence must remain whole-option, even when the option's
   value is itself a nested call. Do not automatically merge every nested mapping.

First implementation slice: ordinary function calls, defaults/absence and exact
args/kwargs assembly. Extend the same representation to nested calls; do not leave
a permanent legacy mapping call-builder alongside it. Broader dispatch refactoring
and unrelated delta repairs remain subsequent work.

## Implementation checkpoint — September 25, 2026

Larry selected the name Invocation, independent of Converter. Preserve cheapsig
Signature and kind objects on Plan, with Python positional min/max and required
keyword-only names alongside; use math.inf for Python's unbounded positional max.

Work starts from b4268b8, preserving Fable's removal of module-level re imports.
The first slice adds appeal/invocation.py and moves mapping/row final call assembly
to it. Plan retains the effective Python Signature (bound self excluded) and
precomputed Python arity metadata. Container Plans have synthetic element
signatures. No runtime signature inspection is added.

Invocation presently binds RESOLVED values. Deferred records, source-priority
merging, and the nested per-call tree remain the next slice. The CLI backend's
Converter/args representation is not migrated yet. Do not mistake this checkpoint
for completion of the agreed end-to-end overlay design.

Mapping and row readers no longer pass omitted defaults. Positional gaps are
checked by Invocation, and method/container invocation goes through Plan's hook.
The official suite includes tests/test_invocation.py (15 tests). The separate
18-example design suite now passes nine cases; three failures and six errors
remain in the unmigrated argv/config paths.

Source inspection resolved the decorator-default question: @option(default=...)
changes option GRAMMAR, not the value passed when the option is absent. Therefore
no separate default-override input layer was introduced. A regression test checks
that omission continues to use the Python callable's default.

Validation: official suite passes; import appeal does not load re or inspect.
A test runs 1,000 independent Invocations against one shared Plan in a thread
pool. This interpreter has its GIL enabled; no no-GIL certification is claimed.

## Second implementation checkpoint — argv/config migration

The CLI backend now writes named values into Invocation. Converter remains a
parser frame: its operand-progress count and trailing reservations describe
scanning, not Python argument-list length. It no longer owns args/kwargs or
inserts omitted defaults. ArgumentInstruction no longer carries a default it
would need to insert.

Config keys resolve once, before scanning, to a Slot or OptionRule plus the
owning positional slots. Config seeds deferred values into the Invocation
tree; argv replaces those destinations without shifting operand positions.
Required-option checking consults that same state, not a parallel set of
rule IDs. Positional child calls share an Invocation whether config or argv
opens them first. This removes the separate pending-child construction route
from _config_apply. The head-config owner lookup now includes immediate
positional parameter names, rather than flattening nested option names.

Python call completeness is checked without invoking converters. Config can
satisfy missing positional input, including positional-only parameters, but
cannot slide later values into earlier required positions. Config still cannot
address *args windows. Repeatable options retain whole-option argv precedence.

The 18 public-API design examples pass. The official suite includes 26
Invocation/overlay tests, including exact args/kwargs observations, required
nested input, immediate actions preceding config conversion, repeatable-option
replacement, and nested precommand config ownership. Old tests that explicitly
required positional config to fail now test acceptance/argv precedence.

Larry reaffirmed that every argv option occurrence must validate, even when a
later occurrence replaces its value. The engine's ordered pending records are
retained separately from Invocation's winning assignments. Existing validate()
tests still pass; a new test records conversion calls and verifies both valid
occurrences run, an invalid earlier occurrence fails, and overridden config
does not run. Config overlay is intentionally different from argv occurrence
validation.

Remaining boundary: standalone mapping/row readers use Invocation for binding
but eagerly convert values and call nested converters while reading. Config
option values also still use those readers when their deferred record resolves.
This checkpoint does not claim a fully deferred structured-input tree or a
public MCP Invocation API. The broader dispatch/readability review remains
later work. No changes were made to big.

## Third implementation checkpoint — structured-input call trees

load._Reader now owns mapping/sequence traversal. Its mapping(), sequence(),
and child() methods build Invocations and deferred input records without
calling converters. call() checks the nested binding structure, then finish()
resolves supplied values and invokes through each Plan. The old independent
_read_child and _read_group_args routes are gone.

Invocation.resolve_values() understands declared *args/**kwargs entries and
otherwise treats each parameter as one value. It preserves the reader's
insertion order (positional children before options), including repeated child
calls, without giving the binding layer knowledge of mapping or CSV syntax.
The CLI retains its existing resolution order and every-occurrence validation.

Standalone Option/MultiOption reads build and check all occurrence Invocations
before constructing/initializing the fold. Each occurrence binds its receiver
on its own Invocation. Config child-option values use the same reader when
they survive argv replacement; overridden config remains unexamined.

The official Invocation suite now contains 31 tests. Added checks prove that
missing later parameters, malformed later child calls, and surplus row items
do not run earlier converters; successful reads preserve conversion order;
and malformed fold bindings do not run init().

Scope: binding/structural validation precedes conversion; this is not a
transactional guarantee for arbitrary converter failures. Atomic option
payloads (including fold/mapping values) still validate within their deferred
conversion. Rows execute one at a time, not as an all-or-nothing batch. No
public Invocation API or no-GIL certification is claimed.

## Fourth checkpoint — review corrections

Two reproduced inconsistencies are fixed: an explicitly empty nested config
mapping now opens its call, and a config-created call supplies required child
converters whose own parameters may all have defaults. _ConfigSection now
retains a tree of explicit sections rather than flattening input into leaf
assignments and owner paths. Empty sections cannot disappear in that lowering.

Invocation.child() opens one child; supply_required_children() supplies the
required descendants. Config and structured readers use that same construction
rule. Requiredness here is intrinsic Python requiredness, not the CLI's promoted
Slot.required flag. No user converter runs during construction. The structured
reader preserves conversion order by opening an omitted required child in its
declared position before preparing descendants.

Invocation._bindings() is the shared validation/binding iterator. check_complete()
consumes it without assembling Python argument containers, then checks nested
calls. arguments() collects those bindings only at a call boundary. No stale
argument-container cache is introduced; validation and assembly still each
check binding rules against the then-current values.

Verification: the full official suite passes (36 Invocation tests), as do all
18 design examples. Added tests cover explicit empty config, required defaulted
descendants, conversion order, CLI promotion versus Python omission, and a
guard proving check_complete() never calls arguments(). Importing appeal still
does not import re or inspect. No commits or changes to big were made.

## Interface revision — September 27, 2026

Invocation and DeferredValue now live in backend.py; invocation.py is removed.
Larry's saved version (including __call__ and method-order edits) is backed up
at /tmp/appeal_invocation_saved_ARTKj97U/invocation.py. The __call__ spelling and
public call methods at the end of the class are retained.

Invocation is a dict-like mapping of supplied names to values. Storage is one
private dictionary; extra keywords are entries alongside declared parameters,
not a nested public **kwargs-container entry. A keyword matching that container
name is therefore unambiguous. Plan.named_parameters and slots_by_name support
binding and child(name) lookup without per-access option-list scans. Plan.clone
rebuilds its slot index to reference the cloned slots.

Mapping lookup/get/membership never creates values. child(name) explicitly
opens a nested positional call and refuses to replace a concrete value. Normal
assignment can replace a child with a concrete value. Repeated child calls are
supplied as the *args sequence, not via child(). An unknown name without a
**kwargs sink raises KeyError on assignment. One name denotes one destination;
assigning it again replaces the previous value rather than manufacturing
duplicate Python bindings. Every argv occurrence is still independently
validated by the backend's ordered records.

prepare() supplies missing required child calls and validates. validate()
does not mutate or convert, returning None or raising a specific DataError.
__call__ always prepares, including when an earlier explicit prepare succeeded:
the mapping/descendants remain mutable, and no stale readiness cache is trusted.
Config no longer eagerly prepares descendants before argv scanning.

resolve_values(), keyword_values(), and the backend option_values() wrapper
are gone. Execution builds temporary resolved arguments without replacing
stored deferred records or child Invocations. The initial ordering switch was
removed in the September 28 correction below. Deferred records may cache their
individual conversion, but child calls execute again on each call.

All production callers and Invocation tests now use the new interface.
Historical checkpoint descriptions above document prior iterations, not the
current API.

The initial MutableMapping inheritance was removed after measurement showed
roughly 0.8 ms additional import time. Invocation now implements its required
mapping operations directly, with update/setdefault using __setitem__ so they
cannot bypass parameter-name checks. Fresh import appeal loads neither
collections nor collections.abc (and still neither re nor inspect).

## Single execution policy — September 28, 2026

Larry explicitly rejected compatibility with incidental implementation behavior.
Invocation.__call__ takes no resolver or ordering parameters. It prepares the
whole call tree, assembles arguments, resolves them in parameter declaration
order, and calls through the Plan. *args elements retain sequence order; extra
keywords follow declared parameters in insertion order. arguments() likewise
no longer has a separate supplied-values mode, which had served the removed
execution branch.

The reader's finish/call wrappers and the backend's finish dispatcher are gone.
DeferredValue has a single callable protocol (resolve, then return value), and
_Fold participates in it instead of requiring special handling by Invocation.
Config option conversion calls its deferred record or Invocation directly.

Child converter ValueError/TypeError failures become a source-independent
_ConverterError (DataError). The CLI frame translates that error to UsageError;
Invocation itself does not choose behavior based on the input source. Root
command-body exceptions are not mistaken for converter-input errors.

The CLI's separate occurrence queue remains: every option occurrence validates
in token order, regardless of which value is finally delivered. Tests cover
that explicit semantic requirement, not a prior implementation's incidental
keyword-first child execution. The suite now includes 48 Invocation tests,
including CLI/mapping declaration-order agreement, reversed insertion order,
variadic inputs, converter error boundaries, and command-body exceptions.

## Approved TODO: full converter signatures for Option.option()

Larry explicitly requests implementing this feature. It is outstanding, not
an optional suggestion or an accepted limitation of Appeal 1.0.

Custom Option.option() methods must support the normal converter grammar,
including keyword-only options and annotations that introduce nested converters
consuming multiple arguments. The current positional-leaf-only restriction in
Signature.operand_converters / Fold.converters_of is unfinished functionality.

Start by leveraging the existing parser, Plan, and Invocation machinery rather
than building a parallel implementation. Larry expects reuse to make this a
small change; implementation scope has not yet been established. Each occurrence
can have its own call state while sharing the receiving Option instance. Verify
argument and nested-option ownership across repeated occurrences, invocation
order, and validation of every occurrence.

Implementation has not started.

## Decision: retain MultiOption temporarily; maintain migration documentation

Larry explicitly approved MultiOption as a temporary alias for Option. Do not
remove it as part of compatibility cleanup. Announce future removal no sooner
than one year after the month following the 1.0 release month (October 2026
release would mean November 2027 at earliest; actual release date is not set
by this example).

README.draft.md now has an "Upgrading from 0.6.4" section, expanded from the
existing migration notes. Outstanding: audit the complete 0.6.4 public API
against 1.0, verify existing migration claims, and document all API changes.
Keep this section current as individual review decisions are made. Do not
claim the current inventory is exhaustive. Other compatibility decisions,
obsolete internal distinctions, config/argv review, and outstanding delta-review
findings remain on the review queue.

## Decision implemented: explicit flattened mappings

Larry ruled: converter mappings are nested by default, rename unnested() to
flattened(), and remove the automatic nested-or-flat heuristic. No unnested
alias is retained. Decorations are app-local; Plan records the declaration and
caches the accepted mapping names/parameter paths. Readers use that declared
layout, never fall back based on input shape, and schema generation exposes
the same flattened properties. App readers now pass their decorations into
plan construction (including CSV and Option occurrence readers).

Optional flattened calls retain defaults until a field is supplied; once
supplied, required fields are validated. Required calls may use their own
Python defaults. Flattening stops at undecorated boundaries; repeated children
retain their sequence. Conflicting flattened names raise ConfigurationError,
including with strict=False. strict=False ignores unknown input; it does not
enable layout guessing. The existing nested-only config-overlay contract and
CLI syntax remain unchanged.

Migration guidance and the grammar document were updated. Tests cover explicit
nesting, no per-field fallback, app isolation, partial calls, recursive explicit
flattening, collisions, keyword-only converters, repeated children, app CSV and
iterable readers, Option occurrence mappings, and MCP schema/reader agreement.

## Decision implemented: grouped temporary compatibility API

Larry retained global_command under the MultiOption removal policy, explaining
that his projects rely on these affordances to run under both 0.6.4 and 1.0.
The existing method aliases and app_class adapter are grouped at the end of
Appeal; module aliases immediately follow, before backend import. The draft
migration section documents the group together and states the shared
release-relative removal policy. No warnings or behavior changes were added.
unnested remains removed as separately ruled. Converters use canonical names
internally, permitting the public compatibility names to live in __init__.

Retained: MultiOption, is_multioption, global_command, default_command,
parameter, app_class, and the five old exception names. Larry subsequently
approved removal of the unreachable FoldOnce class and selection branch;
that cleanup is implemented, including obsolete restoration comments.
Public compatibility aliases remain unchanged. Remaining review queue includes
full Option.option() signatures (approved feature), config/argv call-state
tour, the migration inventory audit, and all outstanding delta-review findings.

## Config review: reuse the Plan's parameter lookup

Approved and implemented: _config_vet now uses plan.slots_by_name instead of
reconstructing the same dictionary on each config-section visit. No semantics
changed; the Plan remains responsible for this shared lookup.

Approved and implemented: removed the single-caller _config_apply wrapper.
The caller invokes section.apply directly; its explanatory docstring now lives
on _ConfigSection.apply, which owns the behavior.

Approved and implemented: Plan.options_by_config_key owns the config-name to
option lookup, cached on first use after option selection. Config vetting,
nested-owner diagnostics, and head-era config routing reuse it. First-declared
option wins, preserving existing semantics. Clones start with an empty cache;
option-policy removal invalidates it (and the mapping-fields cache). Tests
cover renamed/shared config keys, cache reuse, cloning, and policy removal.

Approved and implemented: MCP class startup retains _config_vet's resolved
section, applies it to an Invocation, and executes that call. It no longer
throws away the resolution and reinterprets config with read_mapping. This
fixes config= option-name overrides at startup and uses CLI config semantics.
Regression tests cover renamed keys, omitted defaults, invalid values,
nested constructor calls, completeness before user-code execution, and the
MCP entry point. Full suite and 18 design tests pass (52 Invocation tests).

Approved and implemented: MCP method tools reuse their existing Plans instead
of rebuilding from bound methods. Removed _mcp_bound_plan. Each tool callback
builds a fresh Invocation tree through the structured-data reader, supplies
the startup instance as plan_self, and invokes it. Schema generation uses the
same original Plan. BoundInnerPlan already owns descriptor binding, including
the original attribute name when a command was renamed.

Tests forbid Plan rebuilding during MCP setup/calls and verify receiver
identity, retained flattened declarations, separate root and child call states,
defaults after a previous call, recovery after invalid input, plain function
tools, and renamed bound-inner-class tools. No argument state lives on the
shared Plan; the startup receiver remains intentionally shared.

Approved and implemented: _config_vet is now the classmethod
_ConfigSection.from_mapping. CLI and MCP callers and direct construction tests
use that name. Recursive construction uses cls(); validation and application
semantics are unchanged. Full suite and all 18 design tests pass.

Approved and implemented: each _ConfigSection retains strictness at
construction, including recursively constructed sections. apply(invocation)
uses that stored policy for deferred config conversion; callers no longer
repeat it. A regression test covers strict and lenient handling of unknown
keys inside a deferred option value under a nested config section.

## Delta review E09 resolved: typed validation

Approved and implemented: validate() now produces a small callable _Validated
record retaining the underlying converter and allowed values. CLI calls parse
text then check membership. The structured-data reader applies its existing
source-aware conversion rules to the retained converter, then checks membership,
without parsing typed booleans as text or converting a value twice. Literal
uses the same factory, so both spellings receive the repair.

Typed boolean choices now accept True/False and reject strings, integers,
None, and containers as DataError. Text readers and argv retain the boolean
language. Tests cover singleton membership, config override precedence,
validation of overwritten argv occurrences, CSV, iterable input, numeric
typed-source rules, and one call to custom converters. Both original E09
reproductions pass, as do the full suite and all 18 call-state design tests.

## Approved Validator base-class design (supersedes _Validated)

Larry rejected both the one-off _Validated reader branch and hiding a protocol
on function attributes. He approved a public Validator base class: .converter
retains conversion, __call__ converts then validates, and validate accepts an
already-converted value and returns the accepted/adjusted value or raises
ValueError. Implemented with _ChoiceValidator and _RangeValidator, returned by
the existing validate and validate_range factories. Removed _Validated/check.
The reader has one isinstance(Validator) path, also usable by user subclasses.

Both factories preserve argument signatures and callable behavior; their
returned objects are now documented as Validator instances rather than
functions. Conversion is not duplicated, including composed validators.
The base contains no boolean special case; validate's factory selects the
existing boolean text converter, recognized by existing typed-reader rules.
New tests exercise custom subclasses, both range bounds, clamping, typed and
text sources, config overrides, and composed validation. Migration and API
documentation explicitly describe the approved return-type change.

## Delta review E01 resolved: one command Plan per node

Larry approved giving each command node one shared Plan. The node now owns
its command Plan; help, execution, config lookup, schema and other consumers
use node.plan, rather than independently caching a Plan on its parent.
global_plan on a child is the same object. On the root, global_plan reuses
the matching Plan in the cached head-era sequence instead of rebuilding it.
Distinct nodes with the same command word retain distinct Plans.

Declaration changes invalidate the whole tree because shared converters can
appear in unrelated commands. Eager compilation and structural checks run
again, but default-mapping callbacks run only once. Method ownership is
established before those callbacks inspect Plans. Changing only a child's
help-option spellings clears only its help Plan. Invocation state remains
per-call, not on the shared Plan.

Five regression tests cover identity through help/execution, late option
changes, same-name commands, shared converter changes, root head identity,
and repeated structural failure after registration. Both original E01
reproductions and all 18 call-state design tests pass, along with the full
suite (60 Invocation tests). The stricter rechecks exposed a draft README
example missing its parent command's body; the example now declares it.

Still queued: E02/E07 semantic verification; E03, E04, E05, E06; big's E08;
the execution-loop readability work; full Option.option signatures; and the
remaining migration inventory. E09 is resolved above. Continue one item at
a time, without treating this Plan ownership change as resolving those items.

## Delta review E04 resolved: execution log preserves callable identity

Larry approved logging the callable already stored on the execution step.
_Step.execute now appends self.callable directly; Processor._command_for and
its tree search are removed. Global/default logging semantics are unchanged.
A new regression covers a nested command sharing a top-level command's word.
The existing two-class same-method-name test now verifies the precise method
in each log, replacing its old expectation of an ambiguous None. The full
suite, original E04 reproduction, and 18 call-state design tests pass.
The separate suggestion to simplify step node ownership remains for the
execution-structure review; this change only fixes logging.

## Delta review E05 resolved: all precommands in completion and schema

Larry approved using the full precommand sequence whether or not subcommands
follow. Bare-program completion now uses head_completion_table through
completions_head. Appeal-format schema shares describe_head with describe_set;
each head Plan is described once, and the selected primary description supplies
the name/summary. Bare schemas keep their existing top-level shape. MCP's
single-call projection is unchanged.

_head_plans also includes a callable attached directly with @app (which has
no precommand registration), preserving that callable's completion while
including metadata options. The downloader integration expectation now includes
its formerly omitted --version. New tests cover both command-set and bare
programs, all options, pending option values, operand completion across eras,
--, schema operands/counts/usage, and help/version metadata options.

The full suite (63 Invocation tests), both original E05 reproductions, and all
18 call-state design tests pass. E03's separate greedy operand-count issue is
still queued; this change reuses the existing head-count calculation.

## Delta review E06 resolved: shared deque input

Larry chose deque from _collections instead of big.types.linked_list after
measuring import costs. One deque now holds the unclaimed command-line tokens.
_Line and every era Engine share it; claiming a token removes it. Removed the
per-era drain/copy/slice/pushback cycle, Engine's argv/pos/end/consumed accounting,
the extra input list copies in Processor, and the unused snipped PushbackIterator.
The backend.execute entry point uses the same shared-deque design. Default
handlers receive a separate deque of synthetic command-path arguments; handler
discovery's scratch Engine receives an empty deque, not another input copy.

Trailing reservation scans without modifying the input, remembering only the
last N eligible operand positions in a bounded deque. It skips options and
their operands, honors -- and verbatim, and stops at unknown options as before.
It then rotates to and removes selected tokens, restoring the remaining order.
No saved copy of later commands is retained. Lookahead itself is still necessary
for trailing operands; this repair does not claim to eliminate all scanning.

Tests verify deque identity across 400 repeated commands with and without
default mappings, caller input preservation, multiple trailing operands,
duplicate values, interspersed/attached options, --, and reservation boundaries.
E06's white-box repro now checks identity instead of summing lengths of what is
now the same storage. Full suite (65 Invocation tests), updated E06 repro,
and 18 design tests pass. A nine-sample median warm-run check (no mappings)
measured 100/1,000/10,000 zero-argument commands at 0.471/4.823/59.319 ms.
No old-version timing comparison was made. No commits made.

## Delta review E03 resolved: shared greedy count analysis

Larry approved reusing the existing argument-count analysis for the head.
Plan.analyze and analyze_head_counts now use one frontend count enumerator,
_analyze_operand_counts. The head's fill walks its Plans in order, using each
Plan's existing greedy_body and reserving its trailing operands at that era,
not inventing alternative distributions among precommands. The first absorber
sets the saturation point; subsequent eras must accept the remaining zero.
schema.py now only serializes the resulting counts; its Cartesian-sum
_head_counts implementation is removed. No synthetic compiled command is built.

Regression tests compare schema counts with actual parsing for counts 0-7,
with and without subcommands: optional pairs, earlier optional scalar values,
promotion before required operands, absorbers, and trailing reservation.
The original E03 repro, full suite (66 Invocation tests), and all 18 design
tests pass. A post-commit packaging test caught the newly tracked design notes
and standalone design tests as unclassified; pyproject.toml now excludes both
development files from source distributions, consistent with existing policy.

## Delta review E08 resolved in big: three explicit rule verbs

Larry preferred separate verbs to a width-policy parameter and approved the
breaking change: the only callers are big and Appeal; there is no installed
base. big.text.wrap_words now treats ('rule', pattern) as available-width
unconditionally, ('rule previous', pattern) as preceding-paragraph width,
and ('rule next', pattern) as the following paragraph's overline. Markdown
headings emit rule previous below their text; thematic breaks retain rule.
No whitespace inference or compatibility fallback remains for plain rule.
Pending overlines retain paragraph width even when a full-width rule follows.

Updated big's docstring/README and added direct str/bytes instruction tests
plus tight-list and nested-blockquote rendering regressions. big's 66 text
tests and 98 Markdown tests pass; Appeal's full suite and original E08 and
wrapped-heading control reproductions pass. big's full suite has four
pre-existing failures in its untracked/in-progress cmdline tests: verified
the same four failures after loading HEAD's text/markdown in memory, without
changing the files. Existing big/tests/test_all.py changes were left alone.
No commits made for this item.

## Option.option recursive grammar: initial implementation and ordering discussion

Larry approved replacing the mini-handler with normal recursive Plans, not a
larger bespoke parser. Current uncommitted changes build a MethodPlan child for
Fold and enter it through GroupBinding; every occurrence gets an Invocation
bound to the shared Option instance at execution. MultiBinding, _fold_shape,
Fold.converters_of, and Fold.leaf are removed. Positional Option annotations use
OptionValuePlan (method grammar plus instance lifecycle). Structured input uses
the ordinary recursive reader and the same occurrence lifecycle. Updated the
old tests which enforced the positional-only restriction and diagnostic wording.
Typed mapping input now rejects numeric strings inside nested Option methods;
the former leaf closure bypassed the normal typed-source checks.

The full suite and 18 design tests passed with 70 Invocation tests, BUT a new
ordering probe then exposed a design issue. With
  --record a --number bad --label later
where label belongs to Record.option and number is int, resolving the Record
occurrence currently converts label and calls option before rejecting number.
The occurrence marker is placed after its positional operands, but its nested
options can still be supplied later. Invocation correctly resolves all its
arguments; the execution queue incorrectly treats the occurrence as ready.

Added test_option_later_nested_value_cannot_jump_an_earlier_error as an ordinary
failing regression (not skipped). Do not call this feature complete or commit
it as finished. Need a shared execution-scheduling design for deferred calls
whose inputs appear later, preserving raw conversion order and occurrence order;
do not add an Option-specific parser or a late-error skip workaround. Discuss
the required scheduling extension with Larry before proceeding.

### Discussion resolved: ordering and separate Option lifetimes

The preceding scheduling concern and proposed failing regression are superseded.
Larry does not require a total command-line ordering of unrelated conversions.
Children must finish before parents; overwritten occurrences are still fully
processed; MultiOption receives occurrences in order; execution of a command or
precommand finishes before the next. No new scheduler is needed merely to keep
a later nested conversion from preceding an unrelated conversion error. Replaced
the overreaching regression with a test that checks rejection without asserting
the order of unrelated side effects.

Larry approved restoring the distinction: Option constructs a fresh receiver
per occurrence, calls option(), and renders through __call__() for every
occurrence, retaining only the last result. MultiOption shares one receiver and
renders once after all occurrences. It is a permanent subclass, not a deprecated
alias. Both use __init__(default), replacing init(default) without a compatibility
fallback. The built-in counter, accumulator, and mapping inherit MultiOption.

Both lifetimes use the same recursive method Plan, Invocation, and occurrence
execution path. Added identity/state-isolation and rendering tests across argv,
mapping, and config input, plus validation failure in an overwritten occurrence's
__call__. Updated existing accumulating test fixtures to explicitly use
MultiOption and documented the constructor and repetition changes in the draft
README's migration section. No commits made for this work yet.

Verification: the full suite passes (including 73 Invocation tests and all
266 corpus cases); all 18 standalone call-state specification tests pass.
git diff --check passes.

### Follow-up ruling: finalize only the surviving Option (B)

Larry changed the finalization contract: an overwritten Option still has its
arguments converted and option() called, but its __call__() must not run.
Two occurrences therefore execute init, option, init, option, call. MultiOption
is unchanged: init, option, option, call on one shared receiver. Both lifetimes
now finalize at the same point, after processing all occurrences. Per-occurrence
validation belongs in option(); nested converters necessarily still execute to
supply that method's arguments. This supersedes the earlier render-every-object
decision and regression above.

Updated lifecycle tests across argv, mapping, and config; added exact call-order
checks for one, two, and three occurrences of both classes. The discarded-object
test now verifies option() validation is retained while a discarded __call__()
that would raise is never invoked. Updated the protocol and migration docs.

### Repeated-option profile: eliminate unused short-option classification

After commit a973486, the repeated-accumulator benchmark was about three times
slower than the former leaf-only mini-handler. Larry explicitly rejected a
special fast path, but authorized fixing straightforward waste. cProfile of
100 parses with 1,000 occurrences each showed 100,000 _short_classifiers calls:
the engine rebuilt short-option sets even for --value, though is_option_token
only needs them for ambiguous dash+digit tokens. This consumed about 9% of the
profiled runtime. The shared scanner now requests classifiers lazily; completion
uses the same callable interface. No classification cache or invalidation state.

Pinned-CPU smoke timings before/after this small fix (Python 3.14.7, medians of
nine blocks): 1 occurrence 32.64/30.64 us; 100 occurrences 682.35/615.28 us;
1,000 occurrences 6519.08/5931.77 us. This recovers roughly 9-10% for repeated
options; it does not erase the cost of the full recursive machinery. Remaining
profile time is distributed among scanning, frame/instruction construction,
Invocation preparation, and execution. No other performance changes made.

### Execution-loop review: consume work and defer ordinary steps

Larry approved a deferred queue. _Line.steps is now a deque; Processor consumes
it while executing immediate actions and moving ordinary steps to a local
deferred deque. After the saved structural-error check, it consumes that deque
without consulting immediate again. Completed actions no longer remain in the
pending collection. _Step.done remains its existing execution-once assertion,
not a scheduling filter. No new scheduler class or execution mode.

Added a regression with interleaved immediate and ordinary precommands: each
phase preserves order, structural errors prevent deferred execution, an early
halt outranks the saved error, and a deferred halt stops the remaining work.

### _run_node review: phase-owned parsing state

Larry approved _EraState and specifically preferred state.scan(...) to __call__.
The object owns one era's argument collector, early-created children, and config
mapping. handlers() exposes options to an earlier phase; scan() applies config,
scans, attaches usage to errors, relays shared handlers, and schedules a _Step.
The former _parcel_era function is removed. _run_node creates all head states
before scanning them, then passes the following state by name instead of slicing
(era, converter, stash) tuples. Command markers with no Plan are explicitly
skipped. Help phases receive no command config, preserving the existing policy.
_Step no longer stores config: config application belongs to scanning, not
execution. No new module, inheritance hierarchy, or alternate parser path.

Added a regression where an earlier precommand accepts a later precommand's
nested option: the value reaches the later call, conversion waits for execution,
and a second process() has fresh state. Existing tests cover help/config/error
handling, sharing directions, subcommands, and defaults.

### _run_node review: diagnostics belong to the line's parsing context

Larry approved moving the two diagnostic branches onto _Line. unrecognized_word
constructs the error for a word no node accepted; unexpected_remainder handles
input left after a non-repeating command. Both return exceptions with the same
message, suggestions, and usage context as before. _run_node retains the actual
raise sites and decisions to return input to a parent. It no longer formats
errors or chooses usage pages while traversing commands. Also repaired the
interleaved tried/popped field comments so each field's purpose is readable.

This makes the main loop's progression clearer: recognize a word, scan the
selected command, descend, then decide whether repetition can continue. The
default-handler construction at the end is still an inline block; this change
does not claim the whole function's readability review is complete.

### _run_node review: queue the default handler by name

Larry approved _queue_default(line), preferring "queue" to "schedule" because
there is no time-based scheduling. _run_node retains the visible decision:
if no command was selected, queue the default. The new method owns eligibility,
the default Plan's parser construction, and appending the execution step.
Command-path words still supply the handler's operands. The no-op default still
queues nothing and leaves the preceding result intact. No behavior change.

### Traversal flag and return value

Larry chose ran_a_command rather than dispatched or selected_command. All
callers ignore _run_node's return value, so early exits now use bare return
and the final boolean return is removed. The flag only guards queuing the
default. _queue_default's line parameter is still under discussion: it asserts
that words is empty and appends to steps, but consumes no remaining argv.

### Parsing-context names

Larry chose _ParseState with local name state, staged for its execution queue,
and _StagedCall for the queued objects. Applied throughout production code and
the direct scan test; per-phase locals are era_state/era_states so they cannot
shadow the whole parse state. _queue_default still accepts the whole state,
as approved. The earlier _Line/_Step names in these notes are historical.

## Delta review E02 closed: nested config routing verified

Both original E02 reproductions now pass: nested config reaches the earlier
precommand in strict mode, and is not silently discarded in lenient mode.
_head_config routes by each Plan's immediate option config keys and positional
parameter names, rather than flattening nested leaf option names. Thus the
section named g belongs to the precommand declaring g, not to the last one.
No production change was needed; the preceding rewrite already fixed E02.

Added permanent regression coverage with two precommands under both strictness
settings. It checks routing of nested and ordinary config to their respective
owners, argv overriding the nested value, and a subsequent invocation returning
to the configured value without leaked state. The older permanent test used
only one precommand and did not exercise the original routing failure.

E02 is no longer outstanding. This does not close E07's separate work-count
verification or any other remaining delta-review item.

## Delta review E07 closed: config destinations are retained

The original work-count probe patched _config_vet, which no longer exists.
Ported its one-option assertion into the permanent suite using the current
_ConfigSection.from_mapping entry point: one resolution per configured call,
not a second resolution during execution. Added a nested-section probe counting
the source mapping's items() visits as well: one visit, including when argv
overrides its value. A custom converter verifies one conversion of a surviving
config value and zero conversions of invalid config replaced by argv.

Source inspection confirms the ownership: from_mapping retains resolved Slot
and OptionRule objects; apply installs ConfigValue records referencing those
objects in the Invocation. ConfigValue.resolve uses its retained target rather
than re-running config destination lookup. The prior call-state rewrite already
fixed E07; no production changes needed. Full suite (80 Invocation tests) and
all 18 call-state specification tests pass. E07 is no longer outstanding.

## Migration audit: old process/main kwargs input

Inspected and exercised the separate 0.6.4 checkout. process(args, kwargs) and
main(args, kwargs) forwarded the mapping to Processor, but the CLI compiler
emitted no mapping lookups. Only CharmMappingCompiler emitted those instructions.
Probes confirmed that kwargs neither replaced an option default nor supplied a
missing required operand; unknown keys were ignored. read_mapping worked.
The old README omitted kwargs from both documented signatures, and no tests
exercised it. Its original purpose is unknown; unfinished plumbing is an
inference, not a historical fact.

Larry approved documenting removal without restoring this nonfunctional input.
Updated the draft migration section and narrowed the statement about main():
it still runs and exits, but its accepted arguments are not unchanged. This
closes this individual migration question, not the full migration inventory.

## Migration audit: return values that halt execution

0.6.4's Appeal.execute stopped on any truthy result. Current _halts accepts
only nonzero integers, explicitly excluding bool. Larry approved documenting
this difference without changing behavior. Added examples distinguishing True,
nonempty strings/dicts, 1, and 0 to the draft migration section.

## Migration audit: usage-error reporting

0.6.4 Processor.main printed usage-error diagnostics and help to stdout, then
called sys.exit(-1). Current main reports diagnostics and usage to stderr by
default (overridable via errors=), exiting with status 2. Larry approved a draft
migration note covering both changes, without changing behavior. Explicit help
requests are distinguished from usage errors.

## Batched migration documentation audit

Larry authorized batching verified documentation changes into one commit rather
than requesting approval for each factual bullet. This bounded execution/CLI
pass includes the pending usage-error note, explicit process(argv), conversion
timing across repeated commands, repeated ordinary options, the version shortcut,
counter keyword renames, and mapping's two-operands-to-KEY=VALUE syntax change.

Executed matching probes in the local 0.6.4 and current checkouts: repeated
--count is rejected versus last-wins; a later int conversion failure prevents
all old execution but not an earlier current command; lone -v prints the old
version but is unknown by default now; old/new mapping and counter spellings
produce matching values. The explicit-argv and version-mapping APIs were also
checked in source. No public documentation was inferred from an untested
assumption that process(None) previously worked.

Corrected two misleading draft claims: the streaming section said scanning and
command execution interleaved, and the migration section presented Theme as a
0.6.4 API, although that checkout defines no Theme. Removed the latter bullet
rather than treating an intermediate rewrite API as a shipped compatibility
break. Verified the version remapping recipe through a default_mappings callback:
request the standard mappings first, then the explicit version spellings. A bare
map_version_options call before the default callback runs is overwritten by its
later version request; the published recipe accounts for this existing behavior.
Replaced the vague dict splitting migration note with the actual old
mapping[K,V] signature and equivalent command lines. The inventory remains
explicitly non-exhaustive; this batch does not close the broader API audit.

Verification: full test suite passes, including the draft README examples.
No production or test files changed in this documentation batch.

## Staged-call review: remove redundant class and Plan fields

Larry approved changing the private _StagedCall interface. Removed cls and plan
arguments and stored attributes: the call's Invocation already owns its Plan,
and the parser frame already determines its class. Call construction, execution,
and command/precommand error resolution now use that single Plan source. Default
handler error presentation still deliberately uses the command node's Plan, as
before. No compatibility wrapper or new abstraction.

## Staged-call review: complete constructor audit

Larry requested auditing redundant inputs together, rather than one field per
discussion. _StagedCall now accepts kind, node, parser, and keyword-only word
and callable. Removed the separate converter argument/reference (parser.root
already owns it), renamed proc to parser, and removed the immediate argument.
Immediacy is captured at construction from phase kind and the precommand Plan;
ordinary/default calls remain non-immediate, even if the Plan is marked otherwise.
Precommands now use the same parser.execute() operation as other staged calls,
instead of spelling out its resolve/root-call implementation separately.

Retained kind and node for phase-specific execution/diagnostics, word for the
selected command spelling, callable for exact registered logging identity (E04),
done for the execute-once assertion, and the captured immediate policy consumed
by Processor. None is replaced by re-resolving a callable or command identity.
Added a phase-policy regression covering all four kinds and snapshot behavior.

## Staged-call review: one execution flow

Larry approved separating execution from phase-specific failure presentation and
result recording. execute() now binds the method receiver, issues warnings,
executes the parser at one site, annotates AppealError through
_attach_execution_error(), and records success through _record_result(). Help
errors remain untouched; defaults retain the node overview; command errors use
their existing usage context. Constructed receivers and registered-callable log
identity are preserved. No class hierarchy or new execution mode.

Correction to the proposed example: the old precommand log expression ALWAYS
produced a tuple, (None, instance-or-None). I misread the comma/conditional
layout as permitting bare None; the existing suite caught that mistake during
implementation. The new method uses an explicit instance local and tuple, and
the regression verifies the actual original behavior for all four call kinds,
single execution, preserved existing error usage, and no log entry on failure.

## Command-phase construction belongs to the selected child

Larry approved moving _command_eras() onto the selected child node. _run_node
already resolved that child; construction now reads its name, registered callable,
Plan, and help Plan directly, rather than looking the child up again and rebuilding
the parent's entire command table to retrieve the callable. Registration stores
each node under its own name, including explicitly named commands. Added a test
for nullary and argument-taking commands with help enabled, checking phase shape,
command spelling, Plan/callable identity, and no parent-table reconstruction.

## Node traversal: final readability pass

Renamed _run_node to _scan_node, including its callers and direct regression
test. The docstring follows the traversal: precommands, selected command
arguments, subcommands, then the default when no command was selected. Short
comments explain ancestor handoff, repeated command paths, and descent at end
of input. Processor's overview now describes scanning and deferred execution
without the historical parcel terminology. Kept the traversal inline and
ran_a_command unchanged; no control-flow or behavior changes.

## Config construction: separate rejected-key diagnostics

Larry approved extracting _ConfigSection._unknown_key() from from_mapping().
The builder retains strictness decisions and valid assignment construction;
the new static method returns the error explaining where a rejected key belongs,
or the existing unknown-key error. Nested-option and other-command searches keep
their original order and messages, including skipping commands whose Plans fail
to build. Positional-name checks reuse slots_by_name. No new state or input
semantics; existing config-diagnostic tests cover the extracted branches.

## Structured-input sequence layout belongs to the Plan

Larry approved caching the row-independent layout used by _Reader.sequence.
Plan.sequence_layout lazily retains ordinary slots, trailing slots, and suffix
required counts as tuples. The reader now only splits and assigns each row;
CLI-only users do not compute this layout. Plan.clone clears the cache so a
clone's layout refers to its own slots. Assignment rules are unchanged, including
counting a nested call as one input item rather than its CLI operand count.
Added a regression for lazy construction, reuse across rows and reader calls,
omitted defaults, and clone independence.

## Mapped CSV rows must not silently discard surplus values

Larry approved rejecting rows longer than the headings when first_row_map is
used. Check each row as it arrives, before zip can discard values; no advance
scan or rollback. Earlier rows may already have executed, and shorter rows
retain the existing missing-parameter/default behavior. The error identifies
the row (headings count as row 1) and both lengths. This applies in strict and
lenient modes: strict governs unknown mapping keys, not unnamed surplus values.
Tests exercise both modes, earlier execution, stopping at the bad row, empty
row numbering, and a shorter row using its default. Draft documentation updated.

## Mapped CSV headings must have distinct destinations

Larry approved rejecting duplicate destination names after translating headings
through first_row_map. The error names both column numbers and their shared
parameter. This catches repeated headings as well as distinct headings mapped
to the same parameter, in strict and lenient modes, before reading data rows.
Unmapped positional CSV input continues to ignore heading names. Added tests
for both collision forms, both strictness modes, no consumption of data rows,
and unchanged positional CSV behavior. Draft documentation updated.

## Positional CSV reuses the iterable reader

Larry approved delegating read_csv's unmapped branch to read_iterable after
consuming the headings. It passes the already-built Plan and remaining row
iterator, preserving strictness, empty-row skipping, text conversion, and
per-row execution without rebuilding the Plan. Removed the duplicate parameter
check and row-processing loop; mapped CSV handling is unchanged.

## One reader per operation, separate Invocations per row

Larry approved removing _read_group and _read_sequence. read_mapping now builds
and calls its Invocation directly. read_iterable and mapped read_csv each create
one _Reader holding strictness, then build and execute a separate Invocation for
each row. Reader policy is reused; call state is not. Positional CSV continues
to delegate to read_iterable. No conversion or execution-order changes.

## Batched input-path cleanup

Larry clarified the review workflow: batch straightforward fixes and readability
cleanup rather than requesting approval for each small edit. Continue to discuss
new semantic decisions and substantial design changes before implementing them.

Reviewed load.py and the config-section builder together. Path conversion now
retrieves path classes once per value and uses the frontend's existing list of
supported class names, without importing pathlib or permanently caching it.
Removed the single-use _is_path_class and _vet_keys wrappers; mapping validation
uses the field lookup it already obtained. Removed values aliases of Invocation,
made build-then-call explicit in config and top-level Option reading, and moved
invariant Option-method shape checks outside the occurrence loop. Replaced an
always-raising options loop with an explicit first-option check. The config
builder no longer retests an already-excluded Terminal case, and its docstring
now describes retained input and strictness directly.

No input-policy changes. Added regressions for one path-class lookup per converted
path and one reader per multi-row operation with independent row defaults. Full
suite (including 34 reader tests) and all 18 call-state specification tests pass.
The broader review and migration inventory remain open; this closes the small
cleanup batch, not the entire project review.

## Mapping input does not implicitly feed arbitrary **kwargs

Larry agreed to retain the existing policy: **kwargs alone does not declare
accepted mapping fields. Unknown keys raise in strict mode and are ignored in
lenient mode. Explicitly declared options can still deliver values through
**kwargs. No demonstrated use case justified weakening unknown-key checks merely
because Invocation can store extra keywords. Documented the policy and added a
regression covering strict rejection before execution, lenient omission, and
explicit option delivery with either strictness setting. No behavior change.

## CSV heading maps only need to list changed names

Larry approved restoring 0.6.4's treatment of headings omitted from first_row_map:
keep the heading as the parameter name. The former exhaustive-map requirement is
removed. Unknown resulting keys still obey mapping strictness when a data row is
read; duplicate destinations and surplus row values remain errors. Added tests
for mixed renamed/unchanged headings, unknown keys in both modes, and collisions
between renamed and unchanged headings. Updated the old exhaustive-map test to
check an actual unknown row key. None still selects positional reading; the
existing v1 behavior of an empty dict selecting name-based reading is unchanged.

## Short-option equals signs are literal, deliberately

Larry confirmed that -n=3 means -n followed by the value =3, not 3. Treating
the equals sign as optional separator syntax would guess at user intent.
Kept the parser unchanged, documented the rule in syntax and migration sections,
and added tests for literal attached values (including bundles and a lone equals
sign), separate-value equivalence, integer rejection, and long-option separators.

## Removed callable binding decorators

Larry approved documenting removal of bind_appeal() and bind_processor(), not
restoring them without a concrete use case. In 0.6.4 these supplied the relevant
framework object as the callable's first argument. An app can instead be captured
from the enclosing scope; there is no direct replacement for receiving the active
Processor during execution. The old class-command implementation used the latter
internally, but current class commands do not need either decorator. Added both
removals and migration guidance to the upgrade guide. Documentation only.

## Help-setting migration documentation batch

Larry requested documentation only, not restoration of old help controls.
Documented fixed margin versus the former terminal-width cap, stylesheet
argument_decoration versus the old format string, and no direct replacement for
usage_indent_definitions. Checked big's Markdown defaults and runtime definition
layout: the definition column is selected by _deflist_column, not a stylesheet
indent entry. Stylesheets style terms but do not supply that old layout control.
The four sorting/append-missing settings were stored but unused in 0.6.4; their
removal does not remove working behavior. Corrected draft claims that existing
readers, argument/parameter, app_class, and option annotation/default controls
were new APIs. No production changes. The full migration inventory remains open.

## Single negative bound in validate_range

Larry approved restoring the 0.6.4 bound ordering for validate_range(-10):
the inclusive interval is -10..0, not the reversed 0..-10. Only single-bound
calls reorder the generated endpoints; explicit two-bound calls are unchanged.
Added integer and float regressions for endpoints, interior values, rejection,
and clamping through both text conversion and typed mapping input. Updated the
converter docstring to describe the single-bound shorthand accurately.

Confirmed the endpoint decision against the 0.6.4 README: both bounds are
inclusive so clamping can return either endpoint as a valid value, particularly
for floats. Larry approved retaining that behavior. Added the rationale to the
draft and an explicit positive-bound regression: validate_range(5) includes 5.

## Restore the authoritative toy_multisplit snippet

Larry rejected the proposed replacement splitting algorithm. Restored big's
start/end snippet markers and the required license snippet, copying both blocks
verbatim from the sibling checkout's big/text.py. split delegates to the vendored
toy_multisplit; separator recognition and ordering remain the snippet's job.
Kept Appeal's existing handling of adjacent separators and boundary stripping
outside the snippet. Both closures are literally named split, and the choice
between whitespace and explicit separators happens once in the factory.
Updated the internal test import to the snippet's actual toy_multisplit name;
no compatibility alias for the old private spelling. Added delegation, whitespace,
empty-input, boundary, and closure-name tests. Compared 16,380 generated inputs
against the previous implementation and verified both snippet blocks match big
exactly. No big.text runtime import or independent replacement splitter.

## Refresh borrowed code with big.snip

Larry requires borrowed big code to stay refreshable with python3 -m big.snip,
not manual extraction. Kept snippets in their existing modules. In big.itertools,
split out the complete iterator-context implementation as 'big iterator context';
the old 'big iterator context and filter' region now requires it, so extraction
by the old name still includes both. Added a dependency-extraction regression in
big. No iterator algorithm changes in big.

Replaced Appeal's trimmed iterator helpers and informal markers with the full
snippet and license using big.snip apply, then ran big.snip sync on both Appeal
destinations. Both report unchanged on repeated sync; check also succeeds.
The complete IteratorContext restores length/countdown/repr from upstream rather
than maintaining a locally trimmed fork. Added exact refresh and read-only check
commands to README.draft.md. Preserve unrelated big working-tree changes.
