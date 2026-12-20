"""Unit tests for the prefix, project_id, and stage_id name rule in cli/lib/atlantis.py.

Feature: name-argument-validation

Covers Utils.is_valid_name_argument, Utils.get_name_argument_errors, and
Utils.exit_on_name_argument_errors. These tests need no AWS, git, or network access.
"""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import click
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

from config import ConfigManager, get_skeleton_name_mismatches  # noqa: E402
from delete import StackDestroyer  # noqa: E402
from lib.atlantis import NAME_ARGUMENT_PATTERN, NAME_ARGUMENT_RULE_TEXT, Utils  # noqa: E402

POSITIONS = ('prefix', 'project_id', 'stage_id')

VALID_NAMES = ['acme', 'my-app', 'a', '0abc', 'test', 'pipeline', 'storage', 'network']

INVALID_NAMES = [
    'bad/name', 'bad\\name', '..', '/tmp/x', 'c:', 'Acme', 'my_app',
    'my.app', 'my app', '-acme', 'acme\n',
]

HOSTILE_VALUE = 'ev\x1b[31mil\n'

LOWER_DIGITS = 'abcdefghijklmnopqrstuvwxyz0123456789'

# Fixed base directory that need not exist. Used instead of tmp_path to avoid
# Hypothesis's function-scoped fixture health check.
BASE_DIR = Path('/tmp/ascs-name-argument-base')


def _errors_with(position, value):
    """Call get_name_argument_errors with value in one position and valid names elsewhere."""
    kwargs = {'prefix': 'acme', 'project_id': 'myapp', 'stage_id': 'dev'}
    kwargs[position] = value
    return Utils.get_name_argument_errors(**kwargs)


class TestValidNames:
    @pytest.mark.parametrize('position', POSITIONS)
    @pytest.mark.parametrize('value', VALID_NAMES)
    def test_valid_name_returns_no_errors(self, position, value):
        assert _errors_with(position, value) == []


class TestInvalidNames:
    @pytest.mark.parametrize('position', POSITIONS)
    @pytest.mark.parametrize('value', INVALID_NAMES)
    def test_invalid_name_gives_one_message_for_that_argument(self, position, value):
        errors = _errors_with(position, value)
        assert len(errors) == 1
        assert errors[0].startswith(f"{position} ")


class TestEmptyAndOmitted:
    @pytest.mark.parametrize('value', ['', None])
    def test_empty_or_none_prefix_is_reported(self, value):
        errors = Utils.get_name_argument_errors(value, 'myapp', 'dev')
        assert len(errors) == 1
        assert errors[0].startswith('prefix ')

    @pytest.mark.parametrize('value', ['', None])
    def test_empty_or_none_project_id_is_reported(self, value):
        errors = Utils.get_name_argument_errors('acme', value, 'dev')
        assert len(errors) == 1
        assert errors[0].startswith('project_id ')

    @pytest.mark.parametrize('value', [None, 'default'])
    def test_omitted_stage_id_is_not_reported(self, value):
        assert Utils.get_name_argument_errors('acme', 'myapp', value) == []

    def test_stage_id_defaults_to_omitted(self):
        assert Utils.get_name_argument_errors('acme', 'myapp') == []

    def test_empty_stage_id_is_reported(self):
        errors = Utils.get_name_argument_errors('acme', 'myapp', '')
        assert len(errors) == 1
        assert errors[0].startswith('stage_id ')


class TestMessageOrder:
    def test_all_three_invalid_gives_three_messages_in_order(self):
        errors = Utils.get_name_argument_errors('Bad', 'bad/name', '..')
        assert [e.split(' ', 1)[0] for e in errors] == ['prefix', 'project_id', 'stage_id']

    def test_two_invalid_gives_two_messages_in_order(self):
        errors = Utils.get_name_argument_errors('Bad', 'myapp', '..')
        assert [e.split(' ', 1)[0] for e in errors] == ['prefix', 'stage_id']

        errors = Utils.get_name_argument_errors('acme', 'my_app', '..')
        assert [e.split(' ', 1)[0] for e in errors] == ['project_id', 'stage_id']


class TestRuleText:
    def test_rule_text_matches_requirements(self):
        assert NAME_ARGUMENT_RULE_TEXT == (
            "must contain only lowercase letters, digits, and dashes, "
            "must not start with a dash, and must not be empty"
        )

    @pytest.mark.parametrize('position', POSITIONS)
    def test_message_is_name_followed_by_rule_text(self, position):
        errors = _errors_with(position, 'Bad/Name')
        assert errors == [f"{position} {NAME_ARGUMENT_RULE_TEXT}"]


class TestNoValueInMessage:
    @pytest.mark.parametrize('position', POSITIONS)
    def test_message_does_not_contain_value_or_control_characters(self, position):
        errors = _errors_with(position, HOSTILE_VALUE)
        assert len(errors) == 1
        for message in errors:
            assert HOSTILE_VALUE not in message
            assert '\x1b' not in message
            assert '\n' not in message


class TestIsValidNameArgument:
    @pytest.mark.parametrize('value', [None, '', 123, b'acme', MagicMock()])
    def test_non_matching_or_non_str_input_returns_false(self, value):
        assert Utils.is_valid_name_argument(value) is False

    def test_valid_name_returns_true(self):
        assert Utils.is_valid_name_argument('my-app') is True

    def test_trailing_newline_returns_false(self):
        assert Utils.is_valid_name_argument('acme\n') is False


class TestExitOnErrors:
    def test_valid_input_returns_none_and_does_not_log(self):
        with patch('lib.atlantis.Log') as mock_log:
            result = Utils.exit_on_name_argument_errors('acme', 'myapp', 'dev')
        assert result is None
        mock_log.error.assert_not_called()

    def test_invalid_input_exits_with_error_lines_and_logs_each(self):
        with patch('lib.atlantis.Log') as mock_log:
            with pytest.raises(SystemExit) as exc_info:
                Utils.exit_on_name_argument_errors('Bad', 'bad/name', '..')

        code = exc_info.value.code
        assert isinstance(code, str)
        lines = code.split('\n')
        assert len(lines) == 3
        assert all(line.startswith('Error: ') for line in lines)
        assert [line[len('Error: '):] for line in lines] == [
            f"prefix {NAME_ARGUMENT_RULE_TEXT}",
            f"project_id {NAME_ARGUMENT_RULE_TEXT}",
            f"stage_id {NAME_ARGUMENT_RULE_TEXT}",
        ]
        assert mock_log.error.call_count == 3
        logged = [call.args[0] for call in mock_log.error.call_args_list]
        assert logged == [line[len('Error: '):] for line in lines]

    def test_single_invalid_argument_logs_once(self):
        with patch('lib.atlantis.Log') as mock_log:
            with pytest.raises(SystemExit) as exc_info:
                Utils.exit_on_name_argument_errors('acme', 'myapp', 'Dev')
        assert exc_info.value.code == f"Error: stage_id {NAME_ARGUMENT_RULE_TEXT}"
        assert mock_log.error.call_count == 1


name_or_none = st.one_of(st.none(), st.text())

# Mix of plain text and text drawn mostly from the valid alphabet plus characters
# that matter to the rule, so valid values are generated often.
oracle_values = st.one_of(
    st.text(),
    st.text(alphabet=LOWER_DIGITS + '-/._\\\nA '),
)


def _oracle_is_valid(value):
    """Independent check written with string membership, not the regex."""
    return (
        value != ''
        and value[0] in LOWER_DIGITS
        and all(c in LOWER_DIGITS + '-' for c in value)
    )


class TestNeverRaises:
    """**Validates: Requirements 8.4**"""

    @given(prefix=name_or_none, project_id=name_or_none, stage_id=name_or_none)
    @settings(max_examples=100)
    def test_get_name_argument_errors_never_raises(self, prefix, project_id, stage_id):
        result = Utils.get_name_argument_errors(prefix, project_id, stage_id)
        assert isinstance(result, list)


class TestOracle:
    """**Validates: Requirements 8.4**"""

    @given(value=oracle_values)
    @settings(max_examples=100)
    def test_prefix_message_present_exactly_when_oracle_says_invalid(self, value):
        errors = Utils.get_name_argument_errors(value, 'myapp', 'dev')
        has_prefix_message = any(e.startswith('prefix ') for e in errors)
        assert has_prefix_message == (not _oracle_is_valid(value))


class TestPathContainment:
    """**Validates: Requirements 8.4**"""

    @given(value=st.from_regex(NAME_ARGUMENT_PATTERN, fullmatch=True))
    @settings(max_examples=100)
    def test_accepted_value_stays_inside_base_directory(self, value):
        assert Utils.get_name_argument_errors(value, value, value) == []
        base = BASE_DIR.resolve()
        samconfig_path = (BASE_DIR / 'samconfigs' / value / value).resolve()
        skeleton_path = (BASE_DIR / 'local-init' / f"{value}-{value}.json").resolve()
        assert samconfig_path.is_relative_to(base)
        assert skeleton_path.is_relative_to(base)


# ---------------------------------------------------------------------------
# _validate_args on ConfigManager and StackDestroyer
# ---------------------------------------------------------------------------
PREFIX_MESSAGE = f"prefix {NAME_ARGUMENT_RULE_TEXT}"
STAGE_ID_MESSAGE = f"stage_id {NAME_ARGUMENT_RULE_TEXT}"


def _make_instance(cls, infra_type, prefix, project_id, stage_id):
    """Build cls without running __init__ (no AWS) and set every attribute _validate_args reads."""
    instance = cls.__new__(cls)
    instance.infra_type = infra_type
    instance.prefix = prefix
    instance.project_id = project_id
    instance.stage_id = stage_id
    return instance


class TestConfigManagerValidateArgs:
    """**Validates: Requirements 8.8**"""

    def test_invalid_prefix_raises_usage_error_with_prefix_message(self):
        manager = _make_instance(ConfigManager, 'pipeline', 'bad/name', 'myapp', 'dev')
        with pytest.raises(click.UsageError) as exc_info:
            manager._validate_args()
        assert exc_info.value.message == PREFIX_MESSAGE

    def test_bad_infra_type_keeps_existing_message(self):
        manager = _make_instance(ConfigManager, 'bogus', 'bad/name', 'myapp', 'dev')
        with pytest.raises(click.UsageError) as exc_info:
            manager._validate_args()
        assert exc_info.value.message.startswith('Invalid infra_type. Must be one of')

    def test_service_role_with_bad_project_id_keeps_service_role_message(self):
        manager = _make_instance(ConfigManager, 'service-role', 'acme', 'bad/name', 'default')
        with pytest.raises(click.UsageError) as exc_info:
            manager._validate_args()
        assert exc_info.value.message.startswith('project_id must be one of')
        assert NAME_ARGUMENT_RULE_TEXT not in exc_info.value.message

    def test_default_stage_with_valid_names_does_not_raise(self):
        manager = _make_instance(ConfigManager, 'pipeline', 'acme', 'myapp', 'default')
        manager._validate_args()


class TestStackDestroyerValidateArgs:
    """**Validates: Requirements 8.8**"""

    def test_invalid_stage_id_raises_usage_error_with_stage_id_message(self):
        destroyer = _make_instance(StackDestroyer, 'pipeline', 'acme', 'myapp', '..')
        with pytest.raises(click.UsageError) as exc_info:
            destroyer._validate_args()
        assert exc_info.value.message == STAGE_ID_MESSAGE

    def test_bad_infra_type_keeps_existing_message(self):
        destroyer = _make_instance(StackDestroyer, 'bogus', 'acme', 'myapp', '..')
        with pytest.raises(click.UsageError) as exc_info:
            destroyer._validate_args()
        assert exc_info.value.message.startswith('Invalid infra_type. Must be one of')

    def test_valid_names_do_not_raise(self):
        destroyer = _make_instance(StackDestroyer, 'pipeline', 'acme', 'myapp', 'dev')
        destroyer._validate_args()


PREFIX_LINE = "Parameter 'Prefix' in the skeleton file does not match the prefix argument."
PROJECT_ID_LINE = "Parameter 'ProjectId' in the skeleton file does not match the project_id argument."
STAGE_ID_LINE = "Parameter 'StageId' in the skeleton file does not match the stage_id argument."
STAGE_HINT_LINE = "Pass stage_id as the fourth argument."

DECLARED_PARAMETERS = {'Prefix': {}, 'ProjectId': {}, 'StageId': {}}


class TestSkeletonMismatches:
    """**Validates: Requirements 8.9**"""

    def test_prefix_mismatch_gives_exact_line(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'other', 'ProjectId': 'myapp', 'StageId': 'dev'},
            DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == [PREFIX_LINE]

    def test_project_id_mismatch_gives_exact_line(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'acme', 'ProjectId': 'other', 'StageId': 'dev'},
            DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == [PROJECT_ID_LINE]

    def test_stage_id_mismatch_gives_exact_line(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'acme', 'ProjectId': 'myapp', 'StageId': 'other'},
            DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == [STAGE_ID_LINE]

    def test_all_three_mismatched_gives_three_lines_in_order(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'x', 'ProjectId': 'y', 'StageId': 'z'},
            DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == [PREFIX_LINE, PROJECT_ID_LINE, STAGE_ID_LINE]

    def test_matching_values_give_empty_list(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'acme', 'ProjectId': 'myapp', 'StageId': 'dev'},
            DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == []

    def test_empty_skeleton_values_give_empty_list(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': '', 'ProjectId': '', 'StageId': ''},
            DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == []

    def test_missing_skeleton_values_give_empty_list(self):
        lines = get_skeleton_name_mismatches(
            {}, DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == []

    def test_none_skeleton_values_give_empty_list(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': None, 'ProjectId': None, 'StageId': None},
            DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == []

    def test_undeclared_parameters_are_not_compared(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'x', 'ProjectId': 'y', 'StageId': 'z'},
            {}, 'acme', 'myapp', 'dev')
        assert lines == []

    def test_only_declared_parameters_are_compared(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'x', 'ProjectId': 'y', 'StageId': 'z'},
            {'ProjectId': {}}, 'acme', 'myapp', 'dev')
        assert lines == [PROJECT_ID_LINE]

    @pytest.mark.parametrize('omitted_stage', [None, 'default'])
    def test_omitted_stage_with_skeleton_stage_id_gives_line_then_hint(self, omitted_stage):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'acme', 'ProjectId': 'myapp', 'StageId': 'test'},
            DECLARED_PARAMETERS, 'acme', 'myapp', omitted_stage)
        assert lines == [STAGE_ID_LINE, STAGE_HINT_LINE]

    @pytest.mark.parametrize('omitted_stage', [None, 'default'])
    def test_omitted_stage_with_empty_skeleton_stage_id_gives_empty_list(self, omitted_stage):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'acme', 'ProjectId': 'myapp', 'StageId': ''},
            DECLARED_PARAMETERS, 'acme', 'myapp', omitted_stage)
        assert lines == []

    @pytest.mark.parametrize('bad_values', [None, [], ['Prefix'], 'Prefix', 42])
    def test_non_dict_parameter_values_give_empty_list(self, bad_values):
        lines = get_skeleton_name_mismatches(
            bad_values, DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == []

    def test_parameters_none_gives_empty_list(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 'x', 'ProjectId': 'y', 'StageId': 'z'},
            None, 'acme', 'myapp', 'dev')
        assert lines == []

    def test_non_str_skeleton_value_is_reported(self):
        lines = get_skeleton_name_mismatches(
            {'Prefix': 123}, DECLARED_PARAMETERS, 'acme', 'myapp', 'dev')
        assert lines == [PREFIX_LINE]

    @pytest.mark.parametrize('position', POSITIONS)
    def test_no_line_contains_either_value(self, position):
        skeleton_key = {'prefix': 'Prefix', 'project_id': 'ProjectId', 'stage_id': 'StageId'}[position]
        skeleton_values = {'Prefix': 'acme', 'ProjectId': 'myapp', 'StageId': 'dev'}
        skeleton_values[skeleton_key] = HOSTILE_VALUE
        arguments = {'prefix': 'acme', 'project_id': 'myapp', 'stage_id': 'dev'}
        arguments[position] = 'sec\x1b[0mret\n'

        lines = get_skeleton_name_mismatches(
            skeleton_values, DECLARED_PARAMETERS,
            arguments['prefix'], arguments['project_id'], arguments['stage_id'])

        assert len(lines) == 1
        for line in lines:
            assert HOSTILE_VALUE not in line
            assert arguments[position] not in line
            assert '\x1b' not in line
            assert '\n' not in line

    def test_no_line_contains_value_when_stage_omitted(self):
        lines = get_skeleton_name_mismatches(
            {'StageId': HOSTILE_VALUE}, DECLARED_PARAMETERS, 'acme', 'myapp', None)
        assert lines == [STAGE_ID_LINE, STAGE_HINT_LINE]
        for line in lines:
            assert HOSTILE_VALUE not in line
            assert '\x1b' not in line
