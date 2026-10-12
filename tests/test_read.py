from big import test
from big.builtin import load
import pathlib

# big >= 0.15: load() returns the imported module; the repo root
# is its package parent (pathlib.Path(module.__file__).parents[1]).
appeal_dir = pathlib.Path(load('appeal').__file__).parents[1]

import appeal
import big.all as big
import datetime
try:
    from dataclasses import dataclass
except ImportError:
    # Python 3.6: the CSV corpus record is a dataclass, so the
    # read_csv tests can't run there.  Counted out loud below,
    # never silently skipped.
    dataclass = None
import csv
import os
import perky
try:
    import tomli
except ImportError:
    # Python 3.6: modern tomli wheels don't reach back that far.
    # The two TOML-shaped tests self-report below.
    tomli = None
import unittest

os.chdir(appeal_dir / "tests")




class TestReadMapping(unittest.TestCase):

    def test_perky_basics(self):
        app = appeal.Appeal()

        def darth_vader(darth, vader):
            return (darth_vader, darth, vader)

        @app.flattened()
        def platformer(spyro, sparx):
            return (platformer, spyro, sparx)

        def test(a, b, c, d, e:darth_vader, f:platformer):
            return (test, a, b, c, d, e, f)

        mapping = perky.load("read_corpus/perkytest1.pky")
        got = app.read_mapping(test, mapping)

        expected = (
            test,
            "yes it's a",
            "oh my it's b",
            "\nc has a whole bunch of text!\nit's multi-line!\n   this line is indented!\n",
            ' I think d is quoted! ',
            (
                darth_vader,
                'Join me',
                'And together we will rule the galaxy',
            ),
            (
                platformer,
                'Race you to Dragon Shores!',
                'Bzzzz, bzz-bzzzzz-bz-bz-BZZZZZ-bzz-bzz!',
            )
        )

        self.assertEqual(expected, got)

    def test_perky_multioption_1(self):
        app = appeal.Appeal()
        def darth_vader(darth, vader):
            return (darth_vader, darth, vader)

        @app.flattened()
        def platformer(spyro, sparx):
            return (platformer, spyro, sparx)

        class test(appeal.MultiOption):
            def __init__(self, default):
                self.values = []
            def option(self, a, b, c, d, e:darth_vader, f:platformer):
                self.values.append((self.__class__, a, b, c, d, e, f))
            def __call__(self):
                return self.values

        mapping = perky.load("read_corpus/multiperky1.pky", root=[])
        got = app.read_mapping(test, mapping)

        expected = [
            (
                test,
                "yes it's a",
                "oh my it's b",
                "\nc has a whole bunch of text!\nit's multi-line!\n   this line is indented!\n",
                ' I think d is quoted! ',
                (
                    darth_vader,
                    'Join me',
                    'And together we will rule the galaxy',
                ),
                (
                    platformer,
                    'Race you to Dragon Shores!',
                    'Bzzzz, bzz-bzzzzz-bz-bz-BZZZZZ-bzz-bzz!',
                ),
            ),

            (
                test,
                "SECOND yes it's a",
                "SECOND oh my it's b",
                "\nSECOND\nc has a whole bunch of text!\nit's multi-line!\n   this line is indented!\n",
                ' SECOND I think d is quoted! ',
                (
                    darth_vader,
                    'SECOND Join me',
                    'SECOND And together we will rule the galaxy',
                ),
                (
                    platformer,
                    'SECOND Race you to Dragon Shores!',
                    'SECOND Bzzzz, bzz-bzzzzz-bz-bz-BZZZZZ-bzz-bzz!',
                )
            )
        ]
        self.assertEqual(expected, got)


    def test_perky_multioption_2(self):
        app = appeal.Appeal()

        class platformer(appeal.MultiOption):
            def __init__(self, default):
                self.values = []
            def option(self, spyro, sparx):
                self.values.append((self.__class__, spyro, sparx))
            def __call__(self):
                return self.values


        def test(a, b, c, d, e:platformer):
            return (test, a, b, c, d, e)

        mapping = perky.load("read_corpus/multiperky2.pky")
        got = app.read_mapping(test, mapping)

        expected = (
            test,
            "yes it's a",
            "oh my it's b",
            "\nc has a whole bunch of text!\nit's multi-line!\n   this line is indented!\n",
            ' I think d is quoted! ',
            [
                (
                    platformer,
                    'Hey Sparx!',
                    'Hey Spyro!',
                ),
                (
                    platformer,
                    'Hey Sparx go jump in a lake and drown!',
                    'Spyro I hate you!',
                )
            ]
        )
        self.assertEqual(expected, got)

    def test_perky_multioption_3(self):
        app = appeal.Appeal()

        class array_of_ints(appeal.MultiOption):
            def __init__(self, default):
                self.values = []
            def option(self, i:int):
                self.values.append((self.__class__, i))
            def __call__(self):
                return self.values

        class platformer(appeal.MultiOption):
            def __init__(self, default):
                self.values = []
            def option(self, ints:array_of_ints):
                self.values.append((self.__class__, ints))
            def __call__(self):
                return self.values


        def test(a, b, c, d, e:platformer):
            return (test, a, b, c, d, e)

        mapping = perky.load("read_corpus/multiperky3.pky")
        # Mapping input is typed, including inside nested Option methods.
        # The former fold-leaf shortcut silently parsed these strings as int.
        with self.assertRaises(appeal.DataError):
            app.read_mapping(test, mapping)
        mapping['e'] = [[int(value) for value in row] for row in mapping['e']]
        got = app.read_mapping(test, mapping)

        expected = (
            test,
            "yes it's a",
            "oh my it's b",
            "\nc has a whole bunch of text!\nit's multi-line!\n   this line is indented!\n",
            ' I think d is quoted! ',
            [
                (
                    platformer,
                    [
                        (array_of_ints, 1),
                        (array_of_ints, 2),
                    ]
                ),
                (
                    platformer,
                    [
                        (array_of_ints, 3),
                        (array_of_ints, 4),
                    ]
                ),
                (
                    platformer,
                    [
                        (array_of_ints, 5),
                        (array_of_ints, 6),
                    ]
                ),
            ]
        )
        self.assertEqual(expected, got)

    def test_toml_1(self):
        if tomli is None:
            print('test_toml_1 not run (tomli unavailable on this Python)')
            return
        app = appeal.Appeal()

        def darth_vader(darth, vader):
            return (darth_vader, darth, vader)

        @app.flattened()
        def platformer(spyro, sparx):
            return (platformer, spyro, sparx)

        def test(a, b, c, d, e:darth_vader, f:platformer):
            return (test, a, b, c, d, e, f)

        with open("read_corpus/tomltest1.toml", "rt") as f:
            text = f.read()
        mapping = tomli.loads(text)

        got = app.read_mapping(test, mapping)

        expected = (
            test,
            "yes it's a",
            "oh my it's b",
            "c has a whole bunch of text!\nit's multi-line!\nthis line is indented!",
            3.14159,
            (
                darth_vader,
                'Join me',
                'And together we will rule the galaxy',
            ),
            (
                platformer,
                'Race you to Dragon Shores!',
                'Bzzzz, bzz-bzzzzz-bz-bz-BZZZZZ-bzz-bzz!',
            ),
        )

        self.assertEqual(expected, got)


    def test_toml_2(self):
        if tomli is None:
            print('test_toml_2 not run (tomli unavailable on this Python)')
            return
        # what's the difference between test_toml_1 and test_toml_2?
        # test.d has an annotation of "float", which was a thing I had to handle.
        app = appeal.Appeal()

        def darth_vader(darth, vader):
            return (darth_vader, darth, vader)

        @app.flattened()
        def platformer(spyro, sparx):
            return (platformer, spyro, sparx)

        def test(a, b, c, d:float, e:darth_vader, f:platformer):
            return (test, a, b, c, d, e, f)

        with open("read_corpus/tomltest1.toml", "rt") as f:
            text = f.read()
        mapping = tomli.loads(text)

        got = app.read_mapping(test, mapping)

        expected = (
            test,
            "yes it's a",
            "oh my it's b",
            "c has a whole bunch of text!\nit's multi-line!\nthis line is indented!",
            3.14159,
            (
                darth_vader,
                'Join me',
                'And together we will rule the galaxy',
            ),
            (
                platformer,
                'Race you to Dragon Shores!',
                'Bzzzz, bzz-bzzzzz-bz-bz-BZZZZZ-bzz-bzz!',
            ),
        )

        self.assertEqual(expected, got)


# why not just annotate with big.parse_timestamp_3339Z?
# that takes a keyword argument, which appeal dutifully
# maps to an option.
def datestamp(date):
    return big.parse_timestamp_3339Z(date)

# go-faster stripe, saves up to 25% of runtime
_vote = appeal.validate_range(0, 5)
def vote(vote):
    return _vote(int(vote))

def nested_vote(q):
    return vote(q)

if dataclass is not None:
    @dataclass
    class AkaliSkinVote:
        voter_id: str
        vote_time: datestamp
        poll_id: str
        vote_Original: vote
        vote_Nurse: nested_vote
        vote_Blood_Moon: vote
        vote_Silverfang: vote
        vote_Headhunter: vote
        vote_Sashimi: vote
        vote_K_DA: vote
        vote_Project: vote
        vote_True_Damage: vote
        vote_K_DA_All_Out: vote
        vote_Crime_City_Nightmare: vote
        vote_Star_Guardian: vote
        vote_Stinger: vote
        vote_Infernal: vote
        vote_All_Star: vote
        vote_Prestige_K_DA: vote

    def akali_skin_vote_fn(
        voter_id: str,
        vote_time: datestamp,
        poll_id: str,
        *votes: vote):
        return (AkaliSkinVote, voter_id, vote_time, poll_id, votes)


    class TestReadCSV(unittest.TestCase):

        def setUp(self):
            with open("read_corpus/starvote_ballots_best_akali_skins.csv", "rt") as f:
                text = f.read().split("\n")
            self.csv_reader = csv.reader(text)

            self.row0 = AkaliSkinVote(
                voter_id='9szh13efc4',
                vote_time=datetime.datetime(2022, 8, 10, 9, 25, 51),
                poll_id='4tyx27ks',
                vote_Original=4,
                vote_Nurse=3,
                vote_Blood_Moon=3,
                vote_Silverfang=3,
                vote_Headhunter=2,
                vote_Sashimi=4,
                vote_K_DA=5,
                vote_Project=2,
                vote_True_Damage=3,
                vote_K_DA_All_Out=5,
                vote_Crime_City_Nightmare=4,
                vote_Star_Guardian=5,
                vote_Stinger=2,
                vote_Infernal=1,
                vote_All_Star=4,
                vote_Prestige_K_DA=5)

        def test_read_csv(self):
            app = appeal.Appeal()
            results = app.read_csv(AkaliSkinVote, self.csv_reader)
            self.assertEqual(len(results), 669)
            self.assertEqual(results[0], self.row0)

        def test_read_csv_var_positional(self):
            app = appeal.Appeal()
            results = app.read_csv(akali_skin_vote_fn, self.csv_reader)
            self.assertEqual(len(results), 669)
            row0 = akali_skin_vote_fn(
                '9szh13efc4',
                datetime.datetime(2022, 8, 10, 9, 25, 51),
                '4tyx27ks',
                4,
                3,
                3,
                3,
                2,
                4,
                5,
                2,
                3,
                5,
                4,
                5,
                2,
                1,
                4,
                5)

            self.assertEqual(results[0], row0)

        def test_read_csv_by_name(self):
            first_row_map = {
                'voterID': 'voter_id',
                'voteTime': 'vote_time',
                'pollID': 'poll_id',
                'Original': 'vote_Original',
                'Nurse': 'vote_Nurse',
                'Blood Moon': 'vote_Blood_Moon',
                'Silverfang': 'vote_Silverfang',
                'Headhunter': 'vote_Headhunter',
                'Sashimi': 'vote_Sashimi',
                'K/DA': 'vote_K_DA',
                'Project': 'vote_Project',
                'True Damage': 'vote_True_Damage',
                'K/DA All Out': 'vote_K_DA_All_Out',
                'Crime City Nightmare': 'vote_Crime_City_Nightmare',
                'Star Guardian': 'vote_Star_Guardian',
                'Stinger': 'vote_Stinger',
                'Infernal': 'vote_Infernal',
                'All-Star': 'vote_All_Star',
                'Prestige K/DA': 'vote_Prestige_K_DA',
            }
            app = appeal.Appeal()
            results = app.read_csv(AkaliSkinVote, self.csv_reader, first_row_map=first_row_map)
            self.assertEqual(len(results), 669)
            self.assertEqual(results[0], self.row0)

else:
    print('TestReadCSV not run on Python 3.6 (the corpus record is a dataclass, 3.7+)')

class TestValidatedInput(unittest.TestCase):

    def test_validator_converts_then_validates_but_validate_does_not_convert(self):
        events = []
        def convert(value):
            events.append(('convert', value))
            return int(value)
        class Positive(appeal.Validator):
            def validate(self, value):
                events.append(('validate', value))
                if value <= 0:
                    raise ValueError('must be positive')
                return value
        validator = Positive(convert)
        self.assertEqual(validator('3'), 3)
        self.assertEqual(events, [('convert', '3'), ('validate', 3)])
        events.clear()
        self.assertEqual(validator.validate(4), 4)
        self.assertEqual(events, [('validate', 4)])
        with self.assertRaisesRegex(ValueError, 'must be positive'):
            validator('0')
        with self.assertRaises(NotImplementedError):
            appeal.Validator(int).validate(1)

    def test_custom_validator_uses_shared_reader_protocol(self):
        class Positive(appeal.Validator):
            def validate(self, value):
                if value <= 0:
                    raise ValueError('must be positive')
                return value
        validator = Positive(int)
        def command(value: validator):
            return value
        self.assertEqual(appeal.read_mapping(command, {'value': 3}), 3)
        for raw in ('3', True, 0):
            with self.assertRaises(appeal.DataError):
                appeal.read_mapping(command, {'value': raw})
        self.assertEqual(appeal.read_iterable(command, [['3']]), [3])
        app = appeal.Appeal(name='probe')
        app.command()(command)
        self.assertEqual(app.process(['command', '3']).result, 3)

    def test_range_validator_contract_and_clamping(self):
        validator = appeal.validate_range(1, 3)
        self.assertIsInstance(validator, appeal.Validator)
        self.assertIsInstance(appeal.validate(1, 2), appeal.Validator)
        self.assertEqual(validator.__name__, 'validate_range')
        self.assertEqual(validator('2'), 2)
        self.assertEqual(validator.validate(1), 1)
        self.assertEqual(validator.validate(3), 3)
        for value in (0, 4):
            with self.assertRaisesRegex(ValueError, 'must be in range 1..3'):
                validator.validate(value)
        clamp = appeal.validate_range(1, 3, clamp=True)
        self.assertEqual(clamp('0'), 1)
        self.assertEqual(clamp('4'), 3)
        self.assertEqual(clamp.validate(0), 1)
        self.assertEqual(clamp.validate(4), 3)
        self.assertEqual(appeal.validate_range(3)('0'), 0)

    def test_range_validator_rejects_nonfinite_floats(self):
        inputs = ('nan', '+NaN', '-NAN', 'inf', '+INF', '-inf',
                  'Infinity', '+infinity', '-INFINITY', '  inf  ',
                  '1e9999', '-1e9999')
        for start, stop in ((0.0, 1.0), (float('-inf'), float('inf'))):
            for clamp in (False, True):
                validator = appeal.validate_range(start, stop, clamp=clamp)

                def command(value: validator):
                    self.fail('Non-finite input must not reach the command')

                app = appeal.Appeal(name='probe', default_mappings=None)
                app.command()(command)
                for text in inputs:
                    with self.subTest(bounds=(start, stop), clamp=clamp, text=text):
                        value = float(text)
                        with self.assertRaisesRegex(ValueError, 'must be finite'):
                            validator(text)
                        with self.assertRaisesRegex(ValueError, 'must be finite'):
                            validator.validate(value)
                        with self.assertRaises(appeal.DataError):
                            appeal.read_mapping(command, {'value': value})
                        with self.assertRaises(appeal.DataError):
                            appeal.read_iterable(command, [[text]])
                        with self.assertRaises(appeal.UsageError):
                            app.process(['command', '--', text])
                        app.config = {'command': {'value': value}}
                        with self.assertRaises(appeal.DataError):
                            app.process(['command'])

    def test_range_validator_finite_check_preserves_other_numeric_inputs(self):
        class Float(float):
            pass

        for clamp in (False, True):
            with self.subTest(clamp=clamp):
                validator = appeal.validate_range(0.0, 1.0, clamp=clamp)
                for value in (0.0, 0.5, 1.0, Float(0.5)):
                    self.assertIs(validator.validate(value), value)
                for value in (Float('nan'), Float('inf'), Float('-inf')):
                    with self.assertRaisesRegex(ValueError, 'must be finite'):
                        validator.validate(value)
                for text, endpoint in (('-1.0', 0.0), ('2.0', 1.0)):
                    if clamp:
                        self.assertEqual(validator(text), endpoint)
                    else:
                        with self.assertRaisesRegex(ValueError, 'must be in range'):
                            validator(text)
                # Do not coerce arbitrary-sized integers to float for this check.
                bound = 10 ** 1000
                integer = appeal.validate_range(-bound, bound, clamp=clamp)
                self.assertEqual(integer.validate(bound), bound)
                self.assertEqual(integer.validate(-bound), -bound)

    def test_range_validator_typed_and_text_sources(self):
        for clamp in (False, True):
            validator = appeal.validate_range(1, 3, clamp=clamp)
            def command(value: validator):
                return value
            self.assertEqual(appeal.read_mapping(command, {'value': 2}), 2)
            for raw in ('2', True, False, None):
                with self.assertRaises(appeal.DataError):
                    appeal.read_mapping(command, {'value': raw})
            self.assertEqual(appeal.read_iterable(command, [['2']]), [2])
            if clamp:
                self.assertEqual(appeal.read_mapping(command, {'value': 10}), 3)
            else:
                with self.assertRaises(appeal.DataError):
                    appeal.read_mapping(command, {'value': 10})
            config = {'value': 2}
            app = appeal.Appeal(name='probe', config=config, default_mappings=None)
            @app.precommand()
            def configured(*, value: validator = 1):
                return value
            self.assertEqual(app.process([]).result, 2)
            config['value'] = '2'
            with self.assertRaises(appeal.DataError):
                app.process([])
            self.assertEqual(app.process(['--value', '3']).result, 3)

    def test_composed_validators_convert_once_and_run_both_checks(self):
        events = []
        def convert(value):
            events.append(value)
            return int(value)
        validator = appeal.validate_range(0, 10,
            type=appeal.validate(5, 20, type=convert))
        def command(value: validator):
            return value
        self.assertEqual(appeal.read_mapping(command, {'value': 5}), 5)
        self.assertEqual(events, [5])
        events.clear()
        with self.assertRaisesRegex(appeal.DataError, 'must be one of 5, 20'):
            appeal.read_mapping(command, {'value': 7})
        self.assertEqual(events, [7])
        events.clear()
        with self.assertRaisesRegex(appeal.DataError, 'must be in range 0..10'):
            appeal.read_mapping(command, {'value': 20})
        self.assertEqual(events, [20])

    def boolean_choices(self, *values):
        choices = [appeal.validate(*values),
                   appeal.validate(*values, type=bool),
                   appeal.validate(*values, type=appeal.boolean)]
        try:
            from typing import Literal
        except ImportError:
            pass
        else:
            choices.append(Literal[values])
        return choices

    def test_typed_boolean_choices_in_mappings(self):
        for annotation in self.boolean_choices(True, False):
            def command(choice: annotation):
                return choice
            for value in (True, False):
                self.assertIs(appeal.read_mapping(command, {'choice': value}), value)
            for value in ('true', 'false', 0, 1, None, [], {}):
                with self.subTest(annotation=annotation, value=value):
                    with self.assertRaises(appeal.DataError) as error:
                        appeal.read_mapping(command, {'choice': value})
                    self.assertEqual(error.exception.param, 'choice')

    def test_boolean_membership_is_checked_after_type(self):
        for annotation in self.boolean_choices(False):
            def command(choice: annotation):
                return choice
            self.assertIs(appeal.read_mapping(command, {'choice': False}), False)
            with self.assertRaisesRegex(appeal.DataError, 'must be one of False'):
                appeal.read_mapping(command, {'choice': True})
            with self.assertRaisesRegex(appeal.DataError, 'expected True or False'):
                appeal.read_mapping(command, {'choice': 0})

    def test_boolean_choices_in_config_and_repeated_cli_options(self):
        for annotation in self.boolean_choices(True, False):
            config = {'choice': False}
            app = appeal.Appeal(name='probe', config=config, default_mappings=None)
            @app.precommand()
            def command(*, choice: annotation = True):
                return choice
            self.assertIs(app.process([]).result, False)
            self.assertIs(app.process(['--choice', 'yes']).result, True)
            config['choice'] = 'false'
            with self.assertRaises(appeal.DataError):
                app.process([])
            # An argv override still prevents conversion of losing config.
            self.assertIs(app.process(['--choice', 'no']).result, False)
            with self.assertRaises(appeal.UsageError):
                app.process(['--choice', 'garbage', '--choice', 'false'])

    def test_boolean_choices_in_text_readers(self):
        for annotation in self.boolean_choices(True, False):
            def command(choice: annotation):
                return choice
            self.assertEqual(appeal.read_iterable(command,
                [['false'], ['YES'], ['0'], ['on']]), [False, True, False, True])
            self.assertEqual(appeal.read_csv(command,
                [['Choice'], ['false'], ['TRUE']],
                first_row_map={'Choice': 'choice'}), [False, True])
            with self.assertRaises(appeal.DataError):
                appeal.read_iterable(command, [['garbage']])

    def test_validation_preserves_other_underlying_converters(self):
        def command(choice: appeal.validate(1, 2)):
            return choice
        self.assertEqual(appeal.read_mapping(command, {'choice': 2}), 2)
        for value in ('2', True):
            with self.assertRaises(appeal.DataError):
                appeal.read_mapping(command, {'choice': value})
        with self.assertRaisesRegex(appeal.DataError, 'must be one of 1, 2'):
            appeal.read_mapping(command, {'choice': 3})
        self.assertEqual(appeal.read_iterable(command, [['2']]), [2])
        converted = []
        def uppercase(value):
            converted.append(value)
            return value.upper()
        def custom(choice: appeal.validate('YES', type=uppercase)):
            return choice
        self.assertEqual(appeal.read_mapping(custom, {'choice': 'yes'}), 'YES')
        self.assertEqual(converted, ['yes'])


class TestFlattenedMapping(unittest.TestCase):

    def test_nested_by_default_and_no_field_fallback(self):
        def connect(host, port: int):
            return host, port
        def command(connection: connect):
            return connection
        app = appeal.Appeal()
        self.assertEqual(app.read_mapping(command, {
            'connection': {'host': 'example', 'port': 22}}), ('example', 22))
        with self.assertRaises(appeal.DataError):
            app.read_mapping(command, {'host': 'example', 'port': 22})
        for strict in (True, False):
            with self.assertRaises(appeal.DataError):
                app.read_mapping(command, {
                    'connection': {'host': 'example'}, 'port': 22}, strict=strict)

    def test_flattened_is_explicit_and_app_local(self):
        app = appeal.Appeal()
        def connect(host, port: int):
            return host, port
        original_attributes = dict(connect.__dict__)
        self.assertIs(app.flattened()(connect), connect)
        self.assertEqual(connect.__dict__, original_attributes)
        def command(connection: connect):
            return connection
        flat = {'host': 'example', 'port': 22}
        nested = {'connection': flat}
        self.assertEqual(app.read_mapping(command, flat), ('example', 22))
        with self.assertRaises(appeal.DataError):
            app.read_mapping(command, nested)
        with self.assertRaises(appeal.DataError):
            app.read_mapping(command, dict(flat, connection=flat))
        other = appeal.Appeal()
        self.assertEqual(other.read_mapping(command, nested), ('example', 22))
        with self.assertRaises(appeal.DataError):
            other.read_mapping(command, flat)
        with self.assertRaises(appeal.DataError):
            appeal.read_mapping(command, flat)
        self.assertFalse(hasattr(app, 'unnested'))

    def test_flattened_optional_and_required_calls(self):
        app = appeal.Appeal()
        events = []
        @app.flattened()
        def connect(host, port: int = 22):
            events.append(host)
            return host, port
        def command(connection: connect = None):
            return connection
        self.assertIsNone(app.read_mapping(command, {}))
        self.assertEqual(events, [])
        self.assertEqual(app.read_mapping(command, {'host': 'example'}),
                         ('example', 22))
        events.clear()
        with self.assertRaises(appeal.DataError):
            app.read_mapping(command, {'port': 23})
        self.assertEqual(events, [])
        def required(connection: connect):
            return connection
        with self.assertRaises(appeal.DataError):
            app.read_mapping(required, {})

    def test_flattened_required_call_can_use_its_own_defaults(self):
        app = appeal.Appeal()
        @app.flattened()
        def connect(host='example', port: int = 22):
            return host, port
        def command(connection: connect):
            return connection
        self.assertEqual(app.read_mapping(command, {}), ('example', 22))

    def test_flattening_stops_at_undecorated_child(self):
        app = appeal.Appeal()
        def credentials(user, password):
            return user, password
        @app.flattened()
        def connect(host, auth: credentials):
            return host, auth
        def command(connection: connect):
            return connection
        self.assertEqual(app.read_mapping(command, {
            'host': 'example', 'auth': {'user': 'u', 'password': 'p'}}),
            ('example', ('u', 'p')))
        with self.assertRaises(appeal.DataError):
            app.read_mapping(command, {'host': 'example', 'user': 'u', 'password': 'p'})
        app.flattened()(credentials)
        self.assertEqual(app.read_mapping(command, {
            'host': 'example', 'user': 'u', 'password': 'p'}),
            ('example', ('u', 'p')))

    def test_flattened_name_collisions_are_configuration_errors(self):
        app = appeal.Appeal()
        @app.flattened()
        def connect(host, port: int):
            return host, port
        def command(host, connection: connect):
            return host, connection
        for strict in (True, False):
            with self.assertRaisesRegex(appeal.ConfigurationError,
                                        'flattened mapping key'):
                app.read_mapping(command, {'host': 'example', 'port': 22},
                                 strict=strict)
        def siblings(first: connect, second: connect):
            return first, second
        with self.assertRaises(appeal.ConfigurationError):
            app.read_mapping(siblings, {'host': 'example', 'port': 22})

    def test_flattened_keyword_only_converter(self):
        app = appeal.Appeal()
        @app.flattened()
        def connect(host, *, secure=False):
            return host, secure
        def command(*, connection: connect = None):
            return connection
        self.assertIsNone(app.read_mapping(command, {}))
        self.assertEqual(app.read_mapping(command, {'host': 'example', 'secure': True}),
                         ('example', True))
        with self.assertRaises(appeal.DataError):
            app.read_mapping(command, {'connection': {'host': 'example'}})

    def test_repeated_children_keep_their_sequence_boundary(self):
        app = appeal.Appeal()
        @app.flattened()
        def connect(host, port: int):
            return host, port
        def command(*connections: connect):
            return connections
        self.assertEqual(app.read_mapping(command, {'connections': [
            {'host': 'a', 'port': 1}, {'host': 'b', 'port': 2}]}),
            (('a', 1), ('b', 2)))

    def test_split_uses_vendored_multisplit(self):
        from unittest.mock import patch
        from appeal import converters

        for strip in (False, True):
            converter = appeal.split(':', '::', ',', strip=strip)
            self.assertEqual(converter.__name__, 'split')
            self.assertTrue(converter.recipe)
            with patch.object(converters, 'toy_multisplit',
                              wraps=converters.toy_multisplit) as splitter:
                self.assertEqual(converter('::a,,b:'),
                                 ['a', 'b'] if strip else ['', 'a', 'b', ''])
                splitter.assert_called_once_with('::a,,b:', (':', '::', ','))
            self.assertEqual(converter(''), [] if strip else [''])
            self.assertEqual(converter('::,:'), [] if strip else ['', ''])
            whitespace = appeal.split(strip=strip)
            self.assertEqual(whitespace.__name__, 'split')
            self.assertTrue(whitespace.recipe)
            with patch.object(converters, 'toy_multisplit',
                              side_effect=AssertionError('whitespace uses str.split')):
                self.assertEqual(whitespace('  a\tb\n'), ['a', 'b'])

    def test_validate_range_single_positive_bound_is_inclusive(self):
        for clamp in (False, True):
            converter = appeal.validate_range(5, clamp=clamp)
            for value in (0, 3, 5):
                self.assertEqual(converter(str(value)), value)
            for value, endpoint in ((-1, 0), (6, 5)):
                if clamp:
                    self.assertEqual(converter(str(value)), endpoint)
                else:
                    with self.assertRaises(ValueError):
                        converter(str(value))

    def test_validate_range_single_negative_bound(self):
        for bound in (-10, -10.0):
            for clamp in (False, True):
                with self.subTest(bound=bound, clamp=clamp):
                    converter = appeal.validate_range(bound, clamp=clamp)

                    def command(value: converter):
                        return value

                    for value in (-10, -5, 0):
                        self.assertEqual(converter(str(value)), value)
                        self.assertEqual(appeal.read_mapping(command,
                            {'value': value}), value)
                    for value, expected in ((-11, -10), (1, 0)):
                        if clamp:
                            self.assertEqual(converter(str(value)), expected)
                            self.assertEqual(appeal.read_mapping(command,
                                {'value': value}), expected)
                        else:
                            with self.assertRaises(ValueError):
                                converter(str(value))
                            with self.assertRaises(appeal.DataError):
                                appeal.read_mapping(command, {'value': value})

        # Only the single-bound shorthand orders its bounds automatically.
        with self.assertRaises(ValueError):
            appeal.validate_range(0, -10)('-5')
        self.assertEqual(appeal.validate_range(0, -10, clamp=True)('-5'), 0)

    def test_mapping_kwargs_does_not_accept_undeclared_keys(self):
        calls = []

        def command(name, **attributes):
            calls.append((name, attributes))
            return name, attributes

        data = {'name': 'widget', 'color': 'blue'}
        with self.assertRaises(appeal.DataError) as caught:
            appeal.read_mapping(command, data)
        self.assertEqual(str(caught.exception), "unrecognized key 'color'")
        self.assertEqual(calls, [])
        self.assertEqual(appeal.read_mapping(command, data, strict=False),
                         ('widget', {}))

        app = appeal.Appeal()
        app.option('color', '--color', annotation=str)(command)
        for strict in (True, False):
            self.assertEqual(app.read_mapping(command, data, strict=strict),
                             ('widget', {'color': 'blue'}))
        with self.assertRaises(appeal.DataError):
            app.read_mapping(command, dict(data, typo='ignored'))
        self.assertEqual(app.read_mapping(command, dict(data, typo='ignored'),
                                          strict=False),
                         ('widget', {'color': 'blue'}))

    def test_path_conversion_resolves_path_classes_once(self):
        import pathlib
        from unittest.mock import patch
        from appeal import load as input_module

        def command(path: pathlib.Path):
            return path

        with patch.object(input_module, '_path_classes',
                          wraps=input_module._path_classes) as classes:
            self.assertEqual(appeal.read_mapping(command, {'path': 'example'}),
                             pathlib.Path('example'))
        self.assertEqual(classes.call_count, 1)
        with self.assertRaises(appeal.DataError):
            appeal.read_mapping(command, {'path': 42})

    def test_row_readers_reuse_policy_without_reusing_call_state(self):
        from unittest.mock import patch
        from appeal import load as input_module

        def command(x: int, y: int = 9):
            return x, y

        for source in ('iterable', 'positional_csv', 'mapped_csv'):
            with self.subTest(source=source):
                with patch.object(input_module, '_Reader',
                                  wraps=input_module._Reader) as readers:
                    rows = [['1', '2'], ['3']]
                    if source == 'iterable':
                        result = appeal.read_iterable(command, rows)
                    else:
                        headings = [['X', 'Y']]
                        mapping = {'X': 'x', 'Y': 'y'} if source == 'mapped_csv' else None
                        result = appeal.read_csv(command, headings + rows,
                                                 first_row_map=mapping)
                self.assertEqual(result, [(1, 2), (3, 9)])
                readers.assert_called_once_with(True)

    def test_csv_unlisted_headings_keep_their_names(self):
        def person(name, age: int):
            return name, age

        for strict in (True, False):
            self.assertEqual(appeal.read_csv(person,
                [['Full Name', 'age'], ['Ada', '37']],
                first_row_map={'Full Name': 'name'}, strict=strict),
                [('Ada', 37)])
        rows = [['Full Name', 'age', 'notes'], ['Ada', '37', 'extra']]
        with self.assertRaisesRegex(appeal.DataError, "unrecognized key 'notes'"):
            appeal.read_csv(person, rows, first_row_map={'Full Name': 'name'})
        self.assertEqual(appeal.read_csv(person, rows,
            first_row_map={'Full Name': 'name'}, strict=False), [('Ada', 37)])
        with self.assertRaisesRegex(appeal.DataError,
                "columns 1 and 2 both map to parameter 'name'"):
            appeal.read_csv(person, [['Full Name', 'name']],
                            first_row_map={'Full Name': 'name'})

    def test_mapped_csv_rejects_surplus_values_as_each_row_arrives(self):
        for strict in (True, False):
            with self.subTest(strict=strict):
                calls = []

                def point(x: int, y: int = 9):
                    calls.append((x, y))
                    return x, y

                def rows():
                    yield ['X', 'Y']
                    yield ['1', '2']
                    self.assertEqual(calls, [(1, 2)])
                    yield []
                    yield ['3', '4', '999']
                    self.fail('must stop reading after the invalid row')

                with self.assertRaisesRegex(appeal.DataError,
                        r'read_csv: row 4 has 3 values but only 2 headings'):
                    appeal.read_csv(point, rows(), strict=strict,
                                    first_row_map={'X': 'x', 'Y': 'y'})
                self.assertEqual(calls, [(1, 2)])
                self.assertEqual(appeal.read_csv(point,
                    [['X', 'Y'], ['5']], strict=strict,
                    first_row_map={'X': 'x', 'Y': 'y'}), [(5, 9)])

    def test_mapped_csv_rejects_duplicate_destinations_before_reading_rows(self):
        def point(x: int):
            self.fail('must not invoke a command with duplicate destinations')

        for headings in (['X', 'X'], ['X', 'Other X']):
            for strict in (True, False):
                with self.subTest(headings=headings, strict=strict):
                    def rows():
                        yield headings
                        self.fail('must reject headings before reading data rows')

                    with self.assertRaises(appeal.DataError) as caught:
                        appeal.read_csv(point, rows(), strict=strict,
                            first_row_map={'X': 'x', 'Other X': 'x'})
                    self.assertEqual(str(caught.exception),
                        "read_csv: columns 1 and 2 both map to parameter 'x'")

        # Without a heading map, headings do not assign parameter names.
        def pair(x: int, y: int):
            return x, y
        self.assertEqual(appeal.read_csv(pair,
            [['X', 'X'], ['1', '2']]), [(1, 2)])

    def test_app_readers_preserve_flattened_declarations(self):
        app = appeal.Appeal()
        @app.flattened()
        def connect(host, port: int):
            return host, port
        def command(connection: connect):
            return connection
        self.assertEqual(app.read_csv(command,
            [['Host', 'Port'], ['example', '22']],
            first_row_map={'Host': 'host', 'Port': 'port'}), [('example', 22)])
        def wrapper(connection: connect):
            return connection
        def row(item: wrapper):
            return item
        self.assertEqual(app.read_iterable(row,
            [[{'host': 'example', 'port': 22}]]), [('example', 22)])
        class Collect(appeal.Option):
            def __init__(self, default):
                self.items = []
            def option(self, connection: connect):
                self.items.append(connection)
            def __call__(self):
                return self.items
        self.assertEqual(app.read_mapping(Collect,
            [{'host': 'example', 'port': 22}]), [('example', 22)])

    def test_mcp_schema_and_reader_agree(self):
        from appeal.schema import mcp_input_schema
        app = appeal.Appeal()
        @app.flattened()
        def connect(host, port: int):
            return host, port
        @app.command()
        def command(connection: connect):
            return connection
        plan = app.command('command').plan
        schema = mcp_input_schema(plan)
        self.assertEqual(set(schema['properties']), {'host', 'port'})
        self.assertEqual(schema['required'], ['host', 'port'])
        self.assertEqual(appeal.read_mapping(plan, {'host': 'example', 'port': 22}),
                         ('example', 22))
        self.assertEqual(app.process(['command', 'example', '22']).result,
                         ('example', 22))
        self.assertEqual(plan.clone().mapping_fields, plan.mapping_fields)

    def test_optional_flattened_schema_requires_fields_only_when_present(self):
        from appeal.schema import mcp_input_schema
        app = appeal.Appeal()
        @app.flattened()
        def connect(host, port: int):
            return host, port
        @app.command()
        def command(*, connection: connect = None):
            return connection
        schema = mcp_input_schema(app.command('command').plan)
        self.assertEqual(set(schema['properties']), {'host', 'port'})
        self.assertEqual(schema['required'], [])
        self.assertEqual(schema['allOf'], [{
            'if': {'anyOf': [{'required': ['host']}, {'required': ['port']}]},
            'then': {'required': ['host', 'port']},
        }])


def run_tests(run=None):
    (run or test.run)(name='appeal read', module=__name__)


if __name__ == "__main__":
    run_tests()
    test.finish()
