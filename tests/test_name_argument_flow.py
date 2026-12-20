"""Flow tests for the name argument check in the main() functions of cli/.
Feature: name-argument-validation
Covers config.py, deploy.py, and delete.py main(): an invalid prefix, project_id,
or stage_id exits with status 1 before any git, AWS, or file access.
These tests need no AWS, git, or network access.
Also covers the headless comparison of skeleton names with the arguments in
run_headless_mode.
Requirements: 8.5, 8.6, 8.7, 8.9
"""
import copy
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

import config  # noqa: E402
import delete  # noqa: E402
import deploy  # noqa: E402
from tests.test_name_length_flow import (  # noqa: E402
    ALL_THREE_PARAMETERS,
    _make_headless_args,
    _run_headless,
    _valid_skeleton,
)


class TestConfigMainRejects:
    """config.py main() rejects an invalid name argument in every mode."""

    @pytest.mark.parametrize('flags', [[], ['--skeleton'], ['--headless']],
                             ids=['interactive', 'skeleton', 'headless'])
    def test_invalid_prefix_exits_before_any_side_effect(self, flags):
        argv = ['config.py', 'pipeline', 'bad/name', 'myapp', 'dev'] + flags
        with patch.object(sys, 'argv', argv), \
                patch('config.Git') as mock_git, \
                patch('config.ConfigManager') as mock_config_manager, \
                patch('config.DefaultsLoader') as mock_defaults_loader, \
                patch('config.os.makedirs') as mock_makedirs:
            with pytest.raises(SystemExit) as exc_info:
                config.main()

        assert isinstance(exc_info.value.code, str)
        assert exc_info.value.code.startswith('Error: prefix ')
        mock_git.headless_git_pull.assert_not_called()
        mock_git.prompt_git_pull.assert_not_called()
        mock_config_manager.assert_not_called()
        mock_defaults_loader.assert_not_called()
        mock_makedirs.assert_not_called()


class TestConfigMainAccepts:
    """config.py main() lets valid arguments through to the selected mode."""

    def test_valid_arguments_reach_run_skeleton_mode(self):
        argv = ['config.py', 'pipeline', 'acme', 'myapp', 'dev', '--skeleton']
        with patch.object(sys, 'argv', argv), \
                patch('config.run_skeleton_mode', return_value=0) as mock_skeleton:
            config.main()

        mock_skeleton.assert_called_once()


class TestDeployMainRejects:
    """deploy.py main() rejects an invalid name argument before git or deployer."""

    @pytest.mark.parametrize('flags', [[], ['--headless']],
                             ids=['interactive', 'headless'])
    def test_invalid_project_id_exits_before_git_and_deployer(self, flags):
        argv = ['deploy.py', 'pipeline', 'acme', 'bad/name', 'dev'] + flags
        with patch.object(sys, 'argv', argv), \
                patch('deploy.Git') as mock_git, \
                patch('deploy.TemplateDeployer') as mock_deployer:
            with pytest.raises(SystemExit) as exc_info:
                deploy.main()

        assert isinstance(exc_info.value.code, str)
        assert exc_info.value.code.startswith('Error: project_id ')
        mock_git.headless_git_pull.assert_not_called()
        mock_git.prompt_git_pull.assert_not_called()
        mock_deployer.assert_not_called()


class TestDeleteMainRejects:
    """delete.py main() rejects an invalid name argument before banner or destroyer."""

    def test_invalid_stage_id_exits_before_banner_and_destroyer(self):
        argv = ['delete.py', 'pipeline', 'acme', 'myapp', '..']
        with patch.object(sys, 'argv', argv), \
                patch('delete.StackDestroyer') as mock_destroyer, \
                patch('delete.Colorize.box_error') as mock_box_error:
            with pytest.raises(SystemExit) as exc_info:
                delete.main()

        assert isinstance(exc_info.value.code, str)
        assert exc_info.value.code.startswith('Error: stage_id ')
        mock_box_error.assert_not_called()
        mock_destroyer.assert_not_called()


# ---------------------------------------------------------------------------
# Headless: skeleton names must match the arguments (Req 5, 8.9)
# ---------------------------------------------------------------------------
MISMATCH_HEADING = 'Error: skeleton file does not match the arguments:'


def _run_headless_with_spies(skeleton, parameters, args=None, **kwargs):
    """Run _run_headless and also return spies for the calls that must not happen.

    Args:
        skeleton: Skeleton dict returned by the mocked file read.
        parameters: Template parameters dict.
        args: Namespace for run_headless_mode.
        **kwargs: Passed through to _run_headless (for example extra_patches).

    Returns:
        Tuple of (mock_save, mock_git, mock_build, fake_path).
    """
    fake_path = MagicMock(spec=Path)
    fake_path.exists.return_value = True
    mock_build = MagicMock(return_value={'deployments': {'dev': {'deploy': {'parameters': {}}}}})
    extra = {
        'config.ConfigManager.get_skeleton_file_path': MagicMock(return_value=fake_path),
        'config.ConfigManager.build_config_headless': mock_build,
    }
    extra.update(kwargs.pop('extra_patches', {}) or {})
    mock_save, mock_git = _run_headless(
        skeleton, parameters, args=args, extra_patches=extra, **kwargs
    )
    return mock_save, mock_git, mock_build, fake_path


def _with_override(skeleton, key, value):
    """Return a copy of skeleton with one parameter_overrides entry set (None removes it)."""
    result = copy.deepcopy(skeleton)
    overrides = result['deployments']['dev']['deploy']['parameters']['parameter_overrides']
    if value is None:
        overrides.pop(key, None)
    else:
        overrides[key] = value
    return result


class TestHeadlessMismatch:
    """A skeleton name that differs from its argument exits 1 and writes nothing."""

    @pytest.mark.parametrize('param, argument_name', [
        ('Prefix', 'prefix'),
        ('ProjectId', 'project_id'),
        ('StageId', 'stage_id'),
    ])
    def test_mismatch_exits_with_line_and_writes_nothing(self, param, argument_name):
        skeleton = _with_override(_valid_skeleton(), param, 'other')

        with pytest.raises(SystemExit) as exc_info:
            _run_headless_with_spies_capture(skeleton, dict(ALL_THREE_PARAMETERS))

        code = exc_info.value.code
        assert isinstance(code, str)
        assert code.startswith(MISMATCH_HEADING)
        assert (f"  Parameter '{param}' in the skeleton file does not match "
                f"the {argument_name} argument.") in code.splitlines()
        assert 'other' not in code


def _run_headless_with_spies_capture(skeleton, parameters, args=None):
    """Run headless mode, assert on the spies even when SystemExit is raised, then re-raise."""
    fake_path = MagicMock(spec=Path)
    fake_path.exists.return_value = True
    mock_build = MagicMock()
    mock_save = MagicMock()
    mock_git = MagicMock()
    extra = {
        'config.ConfigManager.get_skeleton_file_path': MagicMock(return_value=fake_path),
        'config.ConfigManager.build_config_headless': mock_build,
        'config.ConfigManager.save_config': mock_save,
        'config.Git': mock_git,
    }
    try:
        _run_headless(skeleton, parameters, args=args, extra_patches=extra)
    except SystemExit:
        mock_build.assert_not_called()
        mock_save.assert_not_called()
        mock_git.headless_git_commit_and_push.assert_not_called()
        fake_path.unlink.assert_not_called()
        raise


class TestHeadlessPasses:
    """Values that need no comparison, or that match, continue to save_config."""

    def test_empty_prefix_passes(self):
        skeleton = _with_override(_valid_skeleton(), 'Prefix', '')
        mock_save, _, _, _ = _run_headless_with_spies(skeleton, dict(ALL_THREE_PARAMETERS))
        mock_save.assert_called_once()

    def test_missing_prefix_passes(self):
        skeleton = _with_override(_valid_skeleton(), 'Prefix', None)
        mock_save, _, _, _ = _run_headless_with_spies(skeleton, dict(ALL_THREE_PARAMETERS))
        mock_save.assert_called_once()

    def test_undeclared_stage_id_with_differing_value_passes(self):
        skeleton = _with_override(_valid_skeleton(), 'StageId', 'other')
        parameters = {'Prefix': {}, 'ProjectId': {}}
        mock_save, _, _, _ = _run_headless_with_spies(skeleton, parameters)
        mock_save.assert_called_once()

    def test_matching_values_pass(self):
        mock_save, mock_git, mock_build, fake_path = _run_headless_with_spies(
            _valid_skeleton(), dict(ALL_THREE_PARAMETERS)
        )
        mock_save.assert_called_once()
        mock_build.assert_called_once()
        mock_git.headless_git_commit_and_push.assert_called_once()
        fake_path.unlink.assert_called_once()


class TestHeadlessOmittedStage:
    """An omitted stage with a non-empty skeleton StageId asks for the fourth argument."""

    def test_omitted_stage_with_stage_id_in_skeleton_exits_with_hint(self):
        skeleton = _valid_skeleton()
        skeleton['deployments']['default'] = skeleton['deployments'].pop('dev')
        skeleton['deployments']['default']['deploy']['parameters'][
            'parameter_overrides']['StageId'] = 'test'
        args = _make_headless_args(stage_id=None)

        with pytest.raises(SystemExit) as exc_info:
            _run_headless_with_spies_capture_default(skeleton, args)

        code = exc_info.value.code
        assert code.startswith(MISMATCH_HEADING)
        lines = code.splitlines()
        stage_line = "  Parameter 'StageId' in the skeleton file does not match the stage_id argument."
        assert stage_line in lines
        assert lines[lines.index(stage_line) + 1] == '  Pass stage_id as the fourth argument.'


def _run_headless_with_spies_capture_default(skeleton, args):
    """Like _run_headless_with_spies_capture, with ConfigManager.stage_id patched to 'default'."""
    with patch.object(config.ConfigManager, 'stage_id', 'default', create=True):
        # _run_headless patches stage_id to 'dev' inside; patch it again via extra_patches.
        fake_path = MagicMock(spec=Path)
        fake_path.exists.return_value = True
        mock_build = MagicMock()
        mock_save = MagicMock()
        extra = {
            'config.ConfigManager.stage_id': 'default',
            'config.ConfigManager.get_skeleton_file_path': MagicMock(return_value=fake_path),
            'config.ConfigManager.build_config_headless': mock_build,
            'config.ConfigManager.save_config': mock_save,
        }
        try:
            _run_headless(skeleton, dict(ALL_THREE_PARAMETERS), args=args, extra_patches=extra)
        except SystemExit:
            mock_build.assert_not_called()
            mock_save.assert_not_called()
            fake_path.unlink.assert_not_called()
            raise


class TestHeadlessValidationFirst:
    """The existing validation exit comes first and the comparison does not run."""

    def test_validation_failure_exits_without_comparison(self):
        skeleton = _with_override(_valid_skeleton(), 'Prefix', 'other')
        failures = [{'parameter': 'ProjectId', 'value': 'myapp', 'reason': 'bad value'}]
        mock_mismatches = MagicMock(return_value=[])

        with pytest.raises(SystemExit) as exc_info:
            _run_headless(
                skeleton, dict(ALL_THREE_PARAMETERS),
                validation_failures=failures,
                extra_patches={'config.get_skeleton_name_mismatches': mock_mismatches},
            )

        assert 'validation failed' in str(exc_info.value)
        mock_mismatches.assert_not_called()


# ---------------------------------------------------------------------------
# Interactive prompts (Requirements 6.1 to 6.5, 8.10)
# ---------------------------------------------------------------------------

from lib.atlantis import NAME_ARGUMENT_RULE_TEXT, Utils  # noqa: E402

# (parameter name, instance attribute, original value, valid typed value)
TYPED_VALUE_CASES = [
    ('Prefix', 'prefix', 'acme', 'newprefix'),
    ('ProjectId', 'project_id', 'myapp', 'newapp'),
    ('StageId', 'stage_id', 'dev', 'beta'),
]


def _make_prompt_manager():
    """Build a ConfigManager without running __init__, with the attributes prompt_for_parameters reads."""
    manager = config.ConfigManager.__new__(config.ConfigManager)
    manager.prefix = 'acme'
    manager.project_id = 'myapp'
    manager.stage_id = 'dev'
    return manager


def _echoed_text(mock_echo):
    """Join everything passed to click.echo into one string."""
    return '\n'.join(str(call.args[0]) for call in mock_echo.call_args_list if call.args)


class TestTypedValues:
    """A typed Prefix, ProjectId, or StageId that breaks the name rule is rejected."""

    @pytest.mark.parametrize('param_name, attribute, original, valid_value', TYPED_VALUE_CASES,
                             ids=[case[0] for case in TYPED_VALUE_CASES])
    def test_invalid_value_is_rejected_and_prompted_again(
            self, param_name, attribute, original, valid_value):
        manager = _make_prompt_manager()
        parameters = {param_name: {'Type': 'String'}}
        defaults = {'StageId': 'dev'} if param_name == 'StageId' else {}
        recorded = {}
        answers = iter(['Bad_Name', valid_value])

        def fake_prompt(*_args, **_kwargs):
            answer = next(answers)
            if answer == valid_value:
                # Second call: the rejected value must not have changed the attribute
                recorded[attribute] = getattr(manager, attribute)
            return answer

        with patch('config.Colorize.prompt', side_effect=fake_prompt), \
                patch('config.click.echo') as mock_echo:
            result = manager.prompt_for_parameters([], parameters, defaults)

        output = _echoed_text(mock_echo)
        assert f'Invalid value for {param_name}' in output
        assert f'{param_name} {NAME_ARGUMENT_RULE_TEXT}' in output
        assert f'{param_name} must contain only' in output
        assert 'Enter ? for help, ^ to exit' in output
        assert recorded[attribute] == original
        assert result == {param_name: valid_value}
        assert getattr(manager, attribute) == valid_value


class TestTypedEmpty:
    """An empty typed value is not checked against the name rule."""

    def test_dash_entry_does_not_run_name_check(self):
        manager = _make_prompt_manager()
        parameters = {'Prefix': {'Type': 'String'}}

        with patch('config.Colorize.prompt', return_value='-'), \
                patch('config.click.echo'), \
                patch.object(Utils, 'is_valid_name_argument',
                             wraps=Utils.is_valid_name_argument) as spy:
            result = manager.prompt_for_parameters([], parameters, {})

        spy.assert_not_called()
        assert result == {'Prefix': ''}


class TestNewStageName:
    """prompt_for_stage_id checks a new stage name but not a selected one."""

    LOCAL_CONFIG = {'deployments': {'test': {}, 'beta': {}}}

    def test_invalid_new_stage_name_is_prompted_again(self):
        manager = _make_prompt_manager()

        with patch.object(Utils, 'make_selection_from_list', return_value=None), \
                patch('config.Colorize.prompt', side_effect=['Bad/Stage', 'beta']) as mock_prompt, \
                patch('config.click.echo') as mock_echo:
            result = manager.prompt_for_stage_id(self.LOCAL_CONFIG)

        assert result == 'beta'
        assert mock_prompt.call_count == 2
        rule_errors = [
            call for call in mock_echo.call_args_list
            if call.args and f'stage_id {NAME_ARGUMENT_RULE_TEXT}' in str(call.args[0])
        ]
        assert len(rule_errors) == 1
        assert 'stage_id must contain' in str(rule_errors[0].args[0])
        assert manager.stage_id == 'beta'

    def test_selected_existing_stage_is_not_checked(self):
        manager = _make_prompt_manager()

        with patch.object(Utils, 'make_selection_from_list', return_value='test'), \
                patch('config.Colorize.prompt') as mock_prompt, \
                patch.object(Utils, 'is_valid_name_argument',
                             wraps=Utils.is_valid_name_argument) as spy:
            result = manager.prompt_for_stage_id(self.LOCAL_CONFIG)

        assert result == 'test'
        spy.assert_not_called()
        mock_prompt.assert_not_called()
