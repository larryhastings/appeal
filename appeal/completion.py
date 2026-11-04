#!/usr/bin/env python3
#
# appeal/completion.py
# Part of Appeal 1.0.
# Copyright 2021-2026 by Larry Hastings
#
# Shell completion: the shell scripts, the completion tables built from
# a plan, the completer that answers a reentry (_APPEAL_COMPLETE), and
# the reentry protocol.  Lazy--imported only when completion is asked for.
#
# What completion supports: it classifies tokens with the engine's own
# rules (is_option_token, parse_short_options--one scanner, shared) and
# walks the words before the cursor tolerantly through the tables for command
# boundaries and value positions. Option availability comes from a partial
# structural scan by the real engine, including repeated-instance ownership.
# It never runs a
# converter, so it can't offer values a converter would compute; for an
# operand it stands down and the shell's file completion takes over.

from . import backend, frontend
from _collections import deque
import os
import sys
from . import AppealConfigurationError, UsageError, _r, escaped


_BASH_COMPLETION_SCRIPT = """\
_appeal_{ident}_completion() {{
    local IFS=$'\\n'
    COMPREPLY=( $( COMP_WORDS="${{COMP_WORDS[*]}}" \\
                   COMP_CWORD=$COMP_CWORD \\
                   _APPEAL_COMPLETE=bash {prog} ) )
    return 0
}}
complete -o default -F _appeal_{ident}_completion {prog}
"""


_ZSH_COMPLETION_SCRIPT = """\
_appeal_{ident}_completion() {{
    local -a completions
    completions=("${{(@f)$(COMP_WORDS="${{(pj:\\n:)words}}" \\
                          COMP_CWORD=$((CURRENT-1)) \\
                          _APPEAL_COMPLETE=zsh {prog})}}")
    if (( ${{#completions}} )) && [ -n "${{completions[1]}}" ]; then
        compadd -a completions
    else
        _files
    fi
}}
compdef _appeal_{ident}_completion {prog}
"""


_FISH_COMPLETION_SCRIPT = """\
function _appeal_{ident}_completion
    set -lx _APPEAL_COMPLETE fish
    set -lx COMP_WORDS (commandline -co | string collect)
    set -lx COMP_CWORD (commandline -ct)
    set -l response ({prog})
    if set -q response[1]
        printf '%s\\n' $response
    else
        __fish_complete_path (commandline -ct)
    end
end
complete --command {prog} --no-files \\
    --arguments "(_appeal_{ident}_completion)"
"""


def completion_table(plan):
    """
    The completion table for one command (see
    complete_command for the shape).  Plain data plus
    converter references, plus the source Plan for structural option scanning.
    """
    options = {}
    option_counts = {}
    values = {}
    hidden = set()                      # recognized, never offered: the
                                        # table keeps a hidden option's
                                        # grammar so the words already typed
                                        # scan right (Astra D06); the offer
                                        # filters it out
    for owner, o in plan.all_options():
        if o.restriction == 'hidden':
            hidden.update(o.strings)
        entry = o.table_entry(windowed=owner.windowed)
        kind = entry[1]
        base = kind[2:] if kind[:2] in ('w:', 's:') else kind
        if base in ('flag', 'nullary'):
            # flags consume nothing; a flag entry's [2] is the
            # value presence stores, never an operand count
            nargs = 0
        elif len(entry) > 3:
            # folds and groups carry (minimum, maximum); the parser
            # consumes greedily to the maximum, so completion does too
            nargs = entry[3]
        else:
            nargs = entry[2] if len(entry) > 2 else 1
        repeatable = (base in ('multi', 'fold')
                      or kind[:2] in ('w:', 's:'))
        for s in o.strings:
            options[s] = (o.key, nargs, repeatable)
        option_counts[o.key] = (o.child.operand_counts
                               if isinstance(o, (frontend.GroupOption, frontend.Fold))
                               else frozenset((nargs,)))
        if nargs:
            values[o.key] = o.operand_converters

    operands = []
    repeat = [None]

    def terminal_count(p):
        n = 0
        for s in p.slots:
            n += 1 if isinstance(s.child, frontend.Terminal) else terminal_count(s.child)
        return n

    def walk(p):
        for s in p.slots:
            child = s.child
            if isinstance(child, frontend.Terminal):
                if s.repeat:
                    repeat[0] = child.converter
                else:
                    operands.append(child.converter)
                continue
            if s.repeat:
                # Sub-options repeat along with their enclosing positional
                # converter, even though their own Plan isn't windowed.
                for _, rule in child.all_options():
                    for spelling in rule.strings:
                        key, nargs, _ = options[spelling]
                        options[spelling] = key, nargs, True
            # a nonterminal that carries completions speaks for its
            # sole operand: `hue: color` completes with color's
            # completions, even though color's grammar wraps a str
            # terminal.  (Build validation guarantees the "sole".)
            if (getattr(child.callable, 'completions', None) is not None
                    and terminal_count(child) == 1):
                if s.repeat:
                    repeat[0] = child.callable
                else:
                    operands.append(child.callable)
                continue
            walk(child)

    walk(plan)
    return {
        'plans': (plan,),
        'completion_trial_limit': sum(plan.count_pattern()),
        'options': options,
        'option_counts': option_counts,
        'help': tuple(plan.help_option_strings()),
        'values': values,
        'operands': tuple(operands),
        'verbatim': plan.verbatim_sites(),
        'hidden': frozenset(hidden),
        'repeat': repeat[0],
        'minimum': plan.minimum,
        'maximum': plan.maximum,
    }


def head_completion_table(plans):
    """
    The head's completion table: every era's, merged in order
    (Larry, 2026-09-22: the head is one linear run, and the schema
    and the help tables walk every era--so does completion, which
    read the last precommand alone).  Options, values, and hidden
    strings union (a string has one owner across the head);
    operands concatenate, and verbatim positions shift by the
    operands of the eras before; the first era with a *args takes
    the rest of the line, so its repeat converter is the head's and
    the eras after it contribute no positions; minimum sums, maximum
    sums or is None once any era's is.
    """
    plans = tuple(plans)
    options, values, hidden, operands = {}, {}, set(), []
    option_counts = {}
    singles, run, repeat = set(), None, None
    minimum, maximum = 0, 0
    for plan in plans:
        table = completion_table(plan)
        options.update(table['options'])
        option_counts.update(table['option_counts'])
        values.update(table['values'])
        hidden.update(table['hidden'])
        if repeat is None:
            offset = len(operands)
            operands.extend(table['operands'])
            here, there = table['verbatim']
            singles.update(offset + i for i in here)
            if there is not None:
                run = offset + there
            repeat = table['repeat']
        minimum += table['minimum']
        maximum = (None if maximum is None or table['maximum'] is None
                   else maximum + table['maximum'])
    return {
        'plans': plans,
        'completion_trial_limit': sum(sum(plan.count_pattern()) for plan in plans),
        'options': options,
        'option_counts': option_counts,
        'help': (),
        'values': values,
        'operands': tuple(operands),
        'verbatim': (frozenset(singles), run),
        'hidden': frozenset(hidden),
        'repeat': repeat,
        'minimum': minimum,
        'maximum': maximum,
    }


def completion_set_table(node):
    """
    The completion table for a multi-command program (see
    complete_command_set for the shape), read off the command tree
    from `node` down (Larry, 2026-09-24: one tree--no flat copy of
    the sets): every visible command's table, a set's entry nesting
    its own; the head's eras merged; whether the root cycles.
    """
    def entry_for(child):
        table = completion_table(child.plan)
        if not child._has_commands:
            return table
        return {
            'parent': table,
            'commands': {word: entry_for(child._children[word])
                         for word in child._visible_table()},
            'repeat': child._node_repeat,
            'required': not child._default_valid,
        }
    head_plans = node._head_plans()
    head = head_completion_table(head_plans) if head_plans else None
    return {
        'commands': {word: entry_for(node._children[word])
                     for word in node._visible_table()},
        'global': head,
        'minimum': head['minimum'] if head is not None else 0,
        'repeat': node.repeat,
        'required': not node._default_valid,
    }


def completions(plan, words, prefix=''):
    """
    Candidate completions for `prefix`, given the `words` already
    typed.  Options complete on a '-' prefix; value positions ask
    the expecting converter's `completions`; anything else is the
    shell's business (empty list = no opinion = filenames).
    """
    return complete_command(completion_table(plan), words, prefix)


def completions_head(node, words, prefix=''):
    "Complete the whole precommand sequence without a following command set."
    plans = node._head_plans()
    if not plans:
        return completions(node.plan, words, prefix)
    return complete_command(head_completion_table(plans), words, prefix)


def completions_set(node, words, prefix=''):
    """
    Completion for a multi-command program, from its root node: the
    head's options and the command words before the command word;
    that command's completions after it--and under cycling, the
    resolution chain's words at each saturated boundary.
    """
    return complete_command_set(completion_set_table(node), words, prefix)


def _short_classifiers(options):
    classifiers = (set(), set(), set())
    for string, (_, nargs, _) in options.items():
        if len(string) == 2:
            classifiers[0 if not nargs else 1 if nargs == 1 else 2].add(string[1])
    return classifiers


def _completion_scan(options, words, maximum=None, boundary=None,
                     minimum=None, verbatim=(frozenset(), None), option_counts=None):
    """
    A forgiving pass over the words already typed.  options maps
    each option string to (key, nargs, repeatable).  Returns
    (used, operands, pending, force_positional, leftover):
    verbatim is the command's (singles, run) verbatim positions,
    which take a dash word as an operand (a verbatim *args once
    begun takes `--` too).
    pending is (key, nargs, remaining) when the cursor sits where
    an option's value belongs; leftover is the index where a new
    command word begins--at saturation (operands == maximum,
    cycling's boundary), or, for a set parent or the global
    command (minimum given), the first operand naming a boundary
    word once the minimum is met.  Options after saturation still
    belong to this command (the window stays open).  Never raises;
    completion must work on half-typed nonsense.
    """
    used = set()
    operands = 0
    pending = None
    force_positional = False
    option_counts = option_counts or {}
    # the short-option chars by arity, for parse_short_options: no
    # opargs (these bundle), exactly one, and two or more
    flag, oparg, opargs = _short_classifiers(options)
    def get_classifiers():
        return flag, oparg, opargs

    singles, run = verbatim
    for index, word in enumerate(words):
        if pending:
            key, nargs, remaining = pending
            optional = nargs - remaining in option_counts.get(key, ())
            if optional and (word == '--' or backend.is_option_token(word, get_classifiers)):
                pending = None
            else:
                remaining -= 1
                pending = (key, nargs, remaining) if remaining else None
                continue
        if (word == '--' and not force_positional
                and not (run is not None and operands > run)):
            force_positional = True             # for this scan, like the era
            continue
        if (force_positional or operands in singles
                or (run is not None and operands >= run)
                or not backend.is_option_token(word, get_classifiers)):
            # the scanner's own rule: a lone '-', and a negative number
            # that isn't a short bundle, are operands (Astra R11)
            if maximum is not None and operands >= maximum:
                return used, operands, pending, force_positional, index
            if (minimum is not None and boundary
                    and operands >= minimum and word in boundary):
                return used, operands, pending, force_positional, index
            operands += 1
            continue
        if word.startswith('--'):
            name = word.partition('=')[0]
            entry = options.get(name)
            if entry is None:
                continue
            key, nargs, repeatable = entry
            if not repeatable:
                used.add(name)
                used.add(key)
            remaining = nargs - int('=' in word)
            if remaining > 0:
                pending = (key, nargs, remaining)
            continue
        # a short bundle: carve it with the parser's own
        # parse_short_options, so completion can never disagree with
        # the parse. An unknown option gets no opinion at all--completion
        # never raises.
        try:
            carved = list(backend.parse_short_options(word, (flag, oparg, opargs)))
        except UsageError:
            continue
        for option, arg in carved:
            name = '-' + option
            key, nargs, repeatable = options[name]
            if not repeatable:
                used.add(name)
                used.add(key)
            remaining = nargs - int(arg is not None)
            if remaining > 0:
                pending = (key, nargs, remaining)
    return used, operands, pending, force_positional, None


def _value_candidates(converter, prefix):
    """
    A value position's candidates: the expecting converter's
    completions callable, called with the prefix (a hint--the
    filter here is the belt).  No converter, or no completions
    attribute, means no opinion.  A wrong return type raises:
    garbage on TAB is a loud signal; silently dropping candidates
    hides the bug forever.
    """
    completions = getattr(converter, 'completions', None)
    if completions is None:
        return []
    values = completions(prefix)
    where = getattr(converter, '__name__', repr(converter))
    if not isinstance(values, tuple):
        raise AppealConfigurationError(
            f"completions for {_r(where)} returned "
            f"{escaped(type(values).__name__)}, must return a tuple of str")
    out = []
    for value in values:
        if not isinstance(value, str):
            raise AppealConfigurationError(
                f"completions for {_r(where)} returned a "
                f"{escaped(type(value).__name__)}, must return a tuple of str")
        if value.startswith(prefix):
            out.append(value)
    return sorted(out)


def _pending_candidates(table, pending, prefix, used=(), words=()):
    key, nargs, remaining = pending
    value_converters = table['values'].get(key) or ()
    index = nargs - remaining
    if (index in table.get('option_counts', {}).get(key, ())
            and (prefix in ('-', '--') or backend.is_option_token(
                prefix, lambda: _short_classifiers(table['options'])))):
        return _option_candidates(table, used, prefix, words)
    converter = value_converters[index] if index < len(value_converters) else None
    return _value_candidates(converter, prefix)


def scan_prefix(table, words):
    "Return the real scanner paused at the cursor; never execute converters."
    words = deque(words)
    handlers = {}
    forced = False
    parser = None
    for plan in table['plans']:
        parser = backend.Engine(words, backend.converter_for(plan)(), dashdash=forced)
        parser.enter(parser.root)
        parser.seed(handlers)
        try:
            parser._loop(partial=True)
        except UsageError:
            return None
        handlers = parser.handlers
        forced = parser.force_positional
    return parser


def available_options(table, words):
    parser = scan_prefix(table, words)
    return set() if parser is None or parser.force_positional else set(parser.handlers)


def _option_candidates(table, used, prefix, words=()):
    hidden = table['hidden']
    available = available_options(table, words)
    candidates = [s for s, (key, nargs, repeatable)
                  in table['options'].items()
                  if s.startswith(prefix) and s not in hidden
                  and s in available
                  and s not in used and key not in used]
    candidates.extend(s for s in table.get('help', ())
                      if s.startswith(prefix))
    return sorted(set(candidates))


def _operand_candidates(table, operands, prefix, words=()):
    if any(plan.absorbs for plan in table['plans']):
        return sorted({value for converter in operand_converters(table, words)
                       for value in _value_candidates(converter, prefix)})
    slots = table['operands']
    converter = (slots[operands] if operands < len(slots)
                 else table['repeat'])
    return _value_candidates(converter, prefix)


def operand_converters(table, words):
    "Find the cursor's possible destinations using the real structural parser."
    # A distinct string object lets us recognize the cursor in Raw records,
    # even if the user's input happens to contain the same text.
    class Cursor(str):
        pass
    cursor = Cursor('completion')
    plans = table['plans']
    # Beyond the fixed boundary and one repetition period, later operands
    # repeat destinations already encountered. These are the same structural
    # bounds used to derive accepted argument counts, not a completion grammar.
    limit = table['completion_trial_limit']
    converters = []
    for future in range(limit + 1):
        remaining = deque((*words, cursor, *('future',) * future))
        handlers = {}
        forced = False
        for plan in plans:
            parser = backend.Engine(remaining, backend.converter_for(plan)(),
                                    dashdash=forced)
            parser.enter(parser.root)
            parser.seed(handlers)
            try:
                parser._loop()
            except UsageError:
                # An unfinished call at/after the cursor is fine. A hole
                # before it is not: the parser never reaches the cursor.
                failed = True
            else:
                failed = False
            for record in parser.pending:
                if isinstance(record, backend.Raw) and record.text is cursor:
                    converter = record.converter
                    # A one-operand wrapper may provide its own completions
                    # (color(hue), for example). Preserve that public hook,
                    # rather than offering its underlying str converter.
                    owner = next((call for call in parser.entered
                                  if any(value is record for value in
                                         call.invocation.values())), None)
                    while owner is not None:
                        function = owner.invocation.plan.callable
                        if getattr(function, 'completions', None) is not None:
                            converter = function
                        owner = owner.parent
                    if not any(converter is c for c in converters):
                        converters.append(converter)
            if failed:
                break
            handlers = parser.handlers
            forced = parser.force_positional
    return converters


def complete_command(table, words, prefix=''):
    """
    Candidate completions for one command.  table:

        options    {option string: (key, nargs, repeatable)}
        help       the automatic help option strings, or ()
        values     {key: (converter, ...)}, one per option operand
        operands   (converter-or-None, ...) in flat operand order
        repeat     the *args converter, or None
        minimum,   the argument-count arity (maximum None when
        maximum    unbounded)

    Options complete when the prefix starts with '-'; value
    positions ask the expecting converter; anything else is the
    shell's business (empty list = no opinion = filenames).
    """
    used, operands, pending, force_positional, _ = _completion_scan(
        table['options'], words, verbatim=table['verbatim'],
        option_counts=table.get('option_counts'))
    if pending:
        return _pending_candidates(table, pending, prefix, used, words)
    if _verbatim_here(table, operands):
        return []       # anything goes here: no opinion
    if prefix.startswith('-') and not force_positional:
        return _option_candidates(table, used, prefix, words)
    maximum = table.get('maximum')
    if maximum is not None and operands >= maximum:
        return []       # saturated: nothing more to say here
    return _operand_candidates(table, operands, prefix, words)


def _verbatim_here(table, operands):
    "Is the cursor at a verbatim position (where a dash word is an operand)?"
    singles, run = table['verbatim']
    return operands in singles or (run is not None and operands >= run)


def complete_command_set(table, words, prefix=''):
    """
    Completion for a multi-command program.  table:

        commands   {word: command table, or a nested set entry
                    {'parent': table, 'commands': {...},
                     'repeat': bool}}
        global     the global command's table, or None
        minimum    the global command's minimum argument count
        repeat     the root set cycles

    The walk mirrors the dispatcher: the global command's portion,
    then commands--and under cycling, a saturated command's
    boundary offers the resolution chain's words, while its open
    window keeps offering its options.
    """
    commands = table['commands']
    words = list(words)

    def is_set(entry):
        return 'options' not in entry

    root_words = set(commands)

    stack = [{'commands': commands, 'repeat': table.get('repeat', False),
              'required': table.get('required', False),
              'entered': False}]

    def available_sets():
        "Use the same eligible sets for word resolution and suggestions."
        for depth, frame in enumerate(reversed(stack)):
            if (depth == 0 and not frame['entered']) or frame['repeat']:
                yield frame
            if frame['required'] and not frame['entered']:
                break

    def resolvable():
        return {word for frame in available_sets() for word in frame['commands']}

    index = 0
    g = table['global']
    if g is not None:
        used, operands, pending, forced, leftover = _completion_scan(
            g['options'], words, maximum=g.get('maximum'),
            boundary=root_words, minimum=table['minimum'],
            verbatim=g['verbatim'], option_counts=g.get('option_counts'))
        if leftover is None:
            if pending:
                return _pending_candidates(g, pending, prefix, used, words)
            if _verbatim_here(g, operands):
                return []
            if prefix.startswith('-') and not forced:
                return _option_candidates(g, used, prefix, words)
            if operands >= table['minimum']:
                out = sorted(w for w in root_words
                             if w.startswith(prefix))
                return out or _operand_candidates(g, operands, prefix, words)
            return _operand_candidates(g, operands, prefix, words)
        index = leftover

    while True:
        if index >= len(words):
            # the cursor sits at a command-word boundary
            if prefix.startswith('-'):
                return []
            return sorted(w for w in resolvable()
                          if w.startswith(prefix))
        word = words[index]
        entry = target = None
        for frame in available_sets():
            if word in frame['commands']:
                entry, target = frame['commands'][word], frame
                break
        if entry is None:
            return []           # half-typed nonsense: no opinion
        while stack[-1] is not target:
            stack.pop()
        target['entered'] = True
        index += 1
        if is_set(entry):
            # a nested parent: a global command of its own little
            # set, flexible boundary
            stack.append({'commands': entry['commands'],
                          'repeat': entry.get('repeat', False),
                          'required': entry.get('required', False),
                          'entered': False})
            parent = entry['parent']
            sub_words = resolvable()
            used, operands, pending, forced, leftover = (
                _completion_scan(parent['options'], words[index:],
                                 maximum=parent.get('maximum'),
                                 boundary=sub_words,
                                 minimum=parent.get('minimum', 0),
                                 verbatim=parent['verbatim'],
                                 option_counts=parent.get('option_counts')))
            if leftover is None:
                if pending:
                    return _pending_candidates(parent, pending, prefix, used, words[index:])
                if _verbatim_here(parent, operands):
                    return []
                if prefix.startswith('-') and not forced:
                    return _option_candidates(parent, used, prefix, words[index:])
                if operands >= parent.get('minimum', 0):
                    out = sorted(w for w in sub_words
                                 if w.startswith(prefix))
                    return out or _operand_candidates(parent, operands,
                                                      prefix, words[index:])
                return _operand_candidates(parent, operands, prefix, words[index:])
            index += leftover
            continue
        # a leaf command: greedy saturation is its boundary when
        # anything could follow
        chain = resolvable()
        used, operands, pending, forced, leftover = _completion_scan(
            entry['options'], words[index:],
            maximum=entry.get('maximum') if chain else None,
            verbatim=entry['verbatim'], option_counts=entry.get('option_counts'))
        if leftover is None:
            if pending:
                return _pending_candidates(entry, pending, prefix, used, words[index:])
            if _verbatim_here(entry, operands):
                return []
            if prefix.startswith('-') and not forced:
                return _option_candidates(entry, used, prefix, words[index:])
            maximum = entry.get('maximum')
            if (chain and maximum is not None
                    and operands >= maximum):
                # saturated: the resolution chain's words complete
                # here (the open window's options handled above)
                return sorted(w for w in chain
                              if w.startswith(prefix))
            return _operand_candidates(entry, operands, prefix, words[index:])
        index += leftover


def completion_script(shell, prog):
    """
    The shell function that wires `prog <TAB>` to the reentry
    protocol.  Source its output (or install it in the shell's
    completion directory).  The shell's own filename completion is
    the fallback when the program has no opinion: bash via
    `-o default`, zsh via `_files`, fish via __fish_complete_path.
    (zsh needs compsys loaded--the standard
    `autoload -U compinit && compinit`.)

    Every courier serializes the words the shell is completing as a
    NEWLINE-joined string (a newline can't occur inside a single
    command-line word), so arguments that contain spaces survive
    intact--the reentry splits on newlines, not whitespace.  prog
    is shell-quoted so an odd or hostile program name can't break
    (or inject into) the sourced script.
    """
    import shlex
    ident = ''.join(c if c.isalnum() else '_' for c in prog)
    prog = shlex.quote(prog)
    if shell == 'bash':
        return _BASH_COMPLETION_SCRIPT.format(ident=ident, prog=prog)
    if shell == 'zsh':
        return _ZSH_COMPLETION_SCRIPT.format(ident=ident, prog=prog)
    if shell == 'fish':
        return _FISH_COMPLETION_SCRIPT.format(ident=ident, prog=prog)
    raise AppealConfigurationError(
        f"unsupported completion shell {_r(shell)} "
        f"(supported: 'bash', 'zsh', 'fish')")


def _split_arg_string(string):
    """
    Split a command line into words the way a shell would, tolerating
    an unterminated quote or escape at the very end--the word the
    user is mid-typing (`prog "New Yo<TAB>`), which a strict parse
    would reject.  The partial token is kept as-is.

    (This is Click's split_arg_string, adopted: the shell hands the
    reentry its word array with the quote CHARACTERS still attached,
    so a plain split would leave `"New York"` quoted; a shell lexer
    recovers the logical value.  shlex is stdlib.)
    """
    import shlex
    lex = shlex.shlex(string, posix=True)
    lex.whitespace_split = True
    lex.commenters = ''
    out = []
    try:
        out.extend(lex)
    except ValueError:
        # end-of-string mid-quote/escape: keep the partial token
        # (it's in lex.token, not yet emitted)
        out.append(lex.token)
    return out


def completion_reentry(completer, prog):
    """
    Answer an _APPEAL_COMPLETE reentry, if this invocation is one:
    prints the candidates (or the sourcing script) and returns an
    exit code.  Returns None if this isn't a reentry.  The caller
    gates on empty argv--the shell's data travels in COMP_WORDS /
    COMP_CWORD, never argv, so a real reentry is always a bare
    invocation.
    """
    import os
    mode = os.environ.get('_APPEAL_COMPLETE')
    if not mode:
        return None
    if mode.startswith('source'):
        shell = mode.partition('_')[2] or 'bash'
        print(completion_script(shell, prog))
        return 0
    # The couriers NEWLINE-join the shell's words so each stays its
    # own line; but the shell hands them over with the QUOTE
    # CHARACTERS still attached ("New York" arrives as one word,
    # literally quoted), so we run the reconstructed line back
    # through a shell lexer to recover the logical value (New York,
    # unquoted).  _split_arg_string tolerates the half-typed current
    # word's unterminated quote.  Because each shell word is on its
    # own line, the lexer's tokens line up with the shell's own word
    # count, so COMP_CWORD still indexes them.
    raw = os.environ.get('COMP_WORDS', '')
    words = _split_arg_string(raw)
    if mode == 'fish':
        # fish can't cheaply produce a word INDEX; its courier
        # sends the current token's TEXT in COMP_CWORD instead
        # (commandline -ct: empty when the cursor follows a space).
        prefix = os.environ.get('COMP_CWORD', '')
        if prefix:
            prefix = _split_arg_string(prefix)[0]
        before = words[1:]
        if prefix and before and before[-1] == prefix:
            before = before[:-1]
    else:
        # bash and zsh answer identically: the courier normalizes
        # the shell's own variables into COMP_WORDS/COMP_CWORD
        # (zsh's 1-based CURRENT becomes 0-based COMP_CWORD in
        # the courier).  A cword past the last token--the cursor
        # sits at a fresh, empty word--yields an empty prefix.
        try:
            cword = int(os.environ.get('COMP_CWORD', '0') or 0)
        except ValueError:
            cword = 0
        before = words[1:cword]
        prefix = words[cword] if 0 <= cword < len(words) else ''
    for candidate in completer(before, prefix):
        print(candidate)
    return 0
