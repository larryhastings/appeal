"""No-op CLI adapters for cli_bench.py; each invocation is a fresh process."""
import sys

library, scenario, mode, *argv = sys.argv[1:]
if library == 'baseline':
    raise SystemExit
if mode == 'profile':
    import time
    started = time.perf_counter_ns()

if library == 'appeal':
    import appeal as parser_library
elif library == 'argparse':
    import argparse as parser_library
elif library == 'click':
    import click as parser_library
elif library in ('docopt', 'docopt-ng'):
    import docopt as parser_library
elif library == 'fire':
    import fire as parser_library

if mode == 'profile':
    imported = time.perf_counter_ns()
if scenario == 'import':
    print(parser_library.__file__)
    raise SystemExit

def record(*values):
    # Timed mode does no work and produces no output. Verification mode proves
    # the correct callback ran with the same values and defaults in each adapter.
    if mode == 'verify':
        print(repr(values))

def grep(pattern, *files, verbose=False):
    record('grep', pattern, tuple(files), verbose)

global_values = ('.', False, 'auto')

def global_options(*, repo='.', quiet=False, color='auto'):
    global global_values
    global_values = (repo, quiet, color)

def commit(*, message='', amend=False, all=False):
    record('commit', global_values, message, amend, all)

def push(*, remote='origin', branch='main', force=False):
    record('push', global_values, remote, branch, force)

def status(*, short=False, verbose=False, ignored=False):
    record('status', global_values, short, verbose, ignored)

commands = {'commit': commit, 'push': push, 'status': status}
specs = {
    'commit': [('message', ''), ('amend', False), ('all', False)],
    'push': [('remote', 'origin'), ('branch', 'main'), ('force', False)],
    'status': [('short', False), ('verbose', False), ('ignored', False)],
}

if library == 'appeal':
    app = parser_library.Appeal(name=scenario)
    if scenario == 'grep':
        app.precommand()(grep)
    else:
        app.precommand()(global_options)
        for name, function in commands.items():
            app.command(name)(function)
    def run():
        try:
            app.main(argv)
        except SystemExit as exc:
            if exc.code not in (None, 0):
                raise

elif library == 'argparse':
    app = parser_library.ArgumentParser(prog=scenario)
    if scenario == 'grep':
        app.add_argument('-v', '--verbose', action='store_true')
        app.add_argument('pattern')
        app.add_argument('files', nargs='*')
    else:
        app.add_argument('--repo', default='.')
        app.add_argument('--quiet', action='store_true')
        app.add_argument('--color', default='auto')
        sub = app.add_subparsers(dest='command', required=True)
        for name, options in specs.items():
            child = sub.add_parser(name)
            for option, default in options:
                child.add_argument('--' + option, **(
                    {'action': 'store_true'} if default is False else
                    {'default': default}))
    def run():
        values = vars(app.parse_args(argv))
        if scenario == 'grep':
            grep(values['pattern'], *values['files'], verbose=values['verbose'])
        else:
            global_options(**{key: values.pop(key) for key in ('repo', 'quiet', 'color')})
            commands[values.pop('command')](**values)

elif library == 'click':
    click = parser_library
    if scenario == 'grep':
        def click_grep(pattern, files, verbose):
            grep(pattern, *files, verbose=verbose)
        app = click.command(name='grep')(
            click.argument('pattern')(
                click.argument('files', nargs=-1)(
                    click.option('-v', '--verbose', is_flag=True)(click_grep))))
    else:
        app = click.group(name='git')(
            click.option('--repo', default='.')(
                click.option('--quiet', is_flag=True)(
                    click.option('--color', default='auto')(global_options))))
        for name, options in specs.items():
            function = commands[name]
            for option, default in reversed(options):
                function = click.option('--' + option, default=default,
                                        is_flag=default is False)(function)
            app.add_command(click.command(name=name)(function))
    def run():
        app.main(args=argv, prog_name=scenario, standalone_mode=False)

elif library in ('docopt', 'docopt-ng'):
    if scenario == 'grep':
        doc = '''Usage: grep [options] <pattern> [<files>...]

Options:
  -h --help      Show help.
  -v --verbose   Verbose output.
'''
    else:
        doc = '''Usage:
  git [--repo=<path>] [--quiet] [--color=<when>] commit [--message=<text>] [--amend] [--all]
  git [--repo=<path>] [--quiet] [--color=<when>] push [--remote=<name>] [--branch=<name>] [--force]
  git [--repo=<path>] [--quiet] [--color=<when>] status [--short] [--verbose] [--ignored]

Options:
  -h --help          Show help.
  --repo=<path>      Repository [default: .].
  --quiet            Quiet mode.
  --color=<when>     Color policy [default: auto].
  --message=<text>   Commit message.
  --amend            Amend commit.
  --all              Stage tracked files.
  --remote=<name>    Remote [default: origin].
  --branch=<name>    Branch [default: main].
  --force            Force push.
  --short            Short output.
  --verbose          Verbose status.
  --ignored          Show ignored files.
'''
    def run():
        values = parser_library.docopt(doc, argv=argv)
        if scenario == 'grep':
            grep(values['<pattern>'], *values['<files>'], verbose=values['--verbose'])
        else:
            global_options(repo=values['--repo'], quiet=values['--quiet'], color=values['--color'])
            name = next(name for name in commands if values[name])
            kwargs = {}
            for option, default in specs[name]:
                key = '--' + option
                value = values[key]
                kwargs[option] = default if value is None else value
            commands[name](**kwargs)

elif library == 'fire':
    class Git:
        def __init__(self, repo='.', quiet=False, color='auto'):
            global_options(repo=repo, quiet=quiet, color=color)
        def commit(self, message='', amend=False, all=False):
            commit(message=message, amend=amend, all=all)
        def push(self, remote='origin', branch='main', force=False):
            push(remote=remote, branch=branch, force=force)
        def status(self, short=False, verbose=False, ignored=False):
            status(short=short, verbose=verbose, ignored=ignored)
    def run():
        parser_library.Fire(grep if scenario == 'grep' else Git,
                            command=argv, name=scenario)

if mode == 'profile':
    built = time.perf_counter_ns()
run()
if mode == 'profile':
    done = time.perf_counter_ns()
    print(imported - started, built - imported, done - built)
