"""Tests for dropping undeclared parameters on the deploy.py change-set path.

Feature: deploy-undeclared-parameters

The change-set path (``TemplateDeployer._cfn_deploy_packaged``) sends only the
parameters the template declares and warns about the rest. This file covers:

    - ``_read_declared_parameter_names``: reads the names in the template's
      top-level ``Parameters`` section (YAML with short-form tags, or JSON).
    - ``_split_declared_parameters``: splits samconfig parameters into kept
      and dropped, preserving order and values.
    - ``_get_undeclared_parameter_warning``: builds the one-line warning text
      (names only, never values).

    - Change-set flow tests: ``_cfn_deploy_packaged`` against a mock
      CloudFormation client (filtering, warning output, malformed templates).

Requirements: 7.8, 7.10
"""
import os
import sys
from unittest.mock import patch

import pytest
from hypothesis import given, settings, strategies as st

# Add cli/ to path so deploy.py can resolve its relative imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'cli'))

from deploy import (
    _get_undeclared_parameter_warning,
    _read_declared_parameter_names,
    _split_declared_parameters,
)
from tests.test_deploy_cfn_formatting import (
    SMALL_TEMPLATE,
    base_deploy_params,
    make_cfn_client,
    make_deployer,
)


# ---------------------------------------------------------------------------
# _read_declared_parameter_names
# ---------------------------------------------------------------------------

class TestReadDeclaredParameterNames:
    """``_read_declared_parameter_names`` returns names or raises ValueError."""

    def test_names_returned_in_template_order(self):
        template = (
            "Parameters:\n"
            "  ProjectId:\n    Type: String\n"
            "  Prefix:\n    Type: String\n"
            "  AlphaOption:\n    Type: String\n"
        )
        assert _read_declared_parameter_names(template) == [
            'ProjectId', 'Prefix', 'AlphaOption'
        ]

    def test_short_form_tags_parse(self):
        template = (
            "Parameters:\n"
            "  Prefix:\n    Type: String\n"
            "  Env:\n    Type: String\n"
            "Resources:\n"
            "  Topic:\n"
            "    Type: AWS::SNS::Topic\n"
            "    Properties:\n"
            "      TopicName: !Sub ${Prefix}-${Env}-topic\n"
            "      DisplayName: !Ref Prefix\n"
        )
        assert _read_declared_parameter_names(template) == ['Prefix', 'Env']

    def test_json_text_parses(self):
        template = (
            '{"Parameters": {"Prefix": {"Type": "String"},'
            ' "ProjectId": {"Type": "String"}}, "Resources": {}}'
        )
        assert _read_declared_parameter_names(template) == [
            'Prefix', 'ProjectId'
        ]

    def test_no_parameters_section_returns_empty_list(self):
        template = "Resources:\n  Topic:\n    Type: AWS::SNS::Topic\n"
        assert _read_declared_parameter_names(template) == []

    def test_empty_parameters_mapping_returns_empty_list(self):
        assert _read_declared_parameter_names("Parameters: {}\n") == []

    @pytest.mark.parametrize(
        'template',
        [
            pytest.param("Parameters:\nResources: {}\n", id='parameters-null'),
            pytest.param("Parameters: [a, b]\n", id='parameters-list'),
            pytest.param("just a string\n", id='scalar-top-level'),
            pytest.param("- a\n- b\n", id='list-top-level'),
            pytest.param("key: [unclosed\n", id='invalid-yaml'),
        ],
    )
    def test_malformed_template_raises_value_error(self, template):
        with pytest.raises(ValueError):
            _read_declared_parameter_names(template)


# ---------------------------------------------------------------------------
# _split_declared_parameters
# ---------------------------------------------------------------------------

class TestSplitDeclaredParameters:
    """``_split_declared_parameters`` returns ``(kept, dropped)``."""

    def test_order_and_values_preserved(self):
        params = {
            'DeployBucket': 'b',
            'Prefix': 'acme',
            'CodeCommitBranch': 'dev',
            'ProjectId': 'myapp',
        }

        kept, dropped = _split_declared_parameters(
            params, ['ProjectId', 'Prefix']
        )

        assert list(kept.items()) == [('Prefix', 'acme'), ('ProjectId', 'myapp')]
        assert dropped == ['DeployBucket', 'CodeCommitBranch']

    def test_all_declared_drops_nothing(self):
        params = {'Prefix': 'acme', 'ProjectId': 'myapp'}

        kept, dropped = _split_declared_parameters(
            params, ['ProjectId', 'Prefix']
        )

        assert kept == params
        assert dropped == []

    def test_empty_declared_list_drops_everything(self):
        params = {'Prefix': 'acme', 'ProjectId': 'myapp'}

        kept, dropped = _split_declared_parameters(params, [])

        assert kept == {}
        assert dropped == ['Prefix', 'ProjectId']

    def test_empty_params_returns_empty_results(self):
        assert _split_declared_parameters({}, ['Prefix']) == ({}, [])

    @settings(max_examples=100)
    @given(
        params=st.dictionaries(
            st.text(alphabet='ABCDEFabcdef', min_size=1, max_size=6),
            st.text(max_size=8),
            max_size=8,
        ),
        declared=st.lists(
            st.text(alphabet='ABCDEFabcdef', min_size=1, max_size=6),
            max_size=8,
        ),
    )
    def test_split_partitions_params_without_changing_values(
        self, params, declared
    ):
        """Every key lands in exactly one result, in samconfig order.

        **Validates: Requirements 7.8**
        """
        kept, dropped = _split_declared_parameters(params, declared)

        assert set(kept) | set(dropped) == set(params)
        assert set(kept).isdisjoint(dropped)
        assert all(kept[key] == params[key] for key in kept)
        assert all(key in declared for key in kept)
        assert all(key not in declared for key in dropped)
        assert list(kept) == [key for key in params if key in kept]
        assert dropped == [key for key in params if key in dropped]


# ---------------------------------------------------------------------------
# _get_undeclared_parameter_warning
# ---------------------------------------------------------------------------

class TestGetUndeclaredParameterWarning:
    """``_get_undeclared_parameter_warning`` builds the one-line warning."""

    def test_names_listed_in_given_order(self):
        text = _get_undeclared_parameter_warning(
            ['DeployBucket', 'CodeCommitBranch', 'ServiceRolePath'],
            'pipeline', 'acme', 'myapp', 'test',
        )

        assert (
            'DeployBucket, CodeCommitBranch, ServiceRolePath' in text
        )

    def test_command_includes_stage(self):
        text = _get_undeclared_parameter_warning(
            ['DeployBucket'], 'pipeline', 'acme', 'myapp', 'test'
        )

        assert text.endswith('./cli/config.py pipeline acme myapp test')

    @pytest.mark.parametrize('stage_id', [None, '', 'default'])
    def test_command_omits_stage_when_not_a_real_stage(self, stage_id):
        text = _get_undeclared_parameter_warning(
            ['DeployBucket'], 'storage', 'acme', 'myapp', stage_id
        )

        assert text.endswith('./cli/config.py storage acme myapp')

    def test_text_is_single_line_without_warning_label(self):
        text = _get_undeclared_parameter_warning(
            ['DeployBucket'], 'pipeline', 'acme', 'myapp', 'test'
        )

        assert '\n' not in text
        assert not text.startswith('Warning:')

    def test_only_names_appear_never_values(self):
        params = {'DeployBucket': 'secret-bucket-123', 'Prefix': 'acme'}
        _, dropped = _split_declared_parameters(params, ['Prefix'])

        text = _get_undeclared_parameter_warning(
            dropped, 'pipeline', 'acme', 'myapp', 'test'
        )

        assert 'DeployBucket' in text
        assert 'secret-bucket-123' not in text


# ---------------------------------------------------------------------------
# Change-set flow tests
# ---------------------------------------------------------------------------
# These tests run ``TemplateDeployer._cfn_deploy_packaged`` against a mock
# CloudFormation client and a template file in ``tmp_path``. No AWS or network
# access is used.

DECLARES_PREFIX_PROJECT_ID = (
    "Parameters:\n"
    "  Prefix:\n    Type: String\n"
    "  ProjectId:\n    Type: String\n"
    "Resources:\n"
    "  MyBucket:\n    Type: AWS::S3::Bucket\n"
)

UNDECLARED_OVERRIDES = (
    'DeployBucket=secret-bucket-123 Prefix=acme '
    'CodeCommitBranch=feature-x ProjectId=myapp'
)


def run_flow(tmp_path, template_text, parameter_overrides,
             is_headless=False, confirm_changeset=False):
    """Run ``_cfn_deploy_packaged`` with ``deploy.ConsoleAndLog`` and ``deploy.Log`` patched.

    Args:
        tmp_path: pytest ``tmp_path`` fixture for the template file.
        template_text: Text written to the resolved template file.
        parameter_overrides: Raw ``parameter_overrides`` string from the samconfig.
        is_headless: Value for the deployer's ``override_confirm_changeset``.
        confirm_changeset: Value for ``confirm_changeset`` in the deploy params.

    Returns:
        dict: Keys ``result`` (exit code), ``cfn`` (mock client), ``deployer``, ``template_path``,
        ``console`` (patched ``ConsoleAndLog``), and ``log`` (patched ``Log``).
    """
    deployer = make_deployer(override_confirm_changeset=is_headless)
    cfn = make_cfn_client(has_changes=True)
    deployer.aws_session.get_client.return_value = cfn
    template_path = tmp_path / 'template-resolved.yml'
    template_path.write_text(template_text)
    deploy_params = base_deploy_params(
        parameter_overrides=parameter_overrides,
        confirm_changeset=confirm_changeset,
    )

    with patch('time.sleep'):
        with patch('deploy.ConsoleAndLog') as console:
            with patch('deploy.Log') as log:
                with patch('deploy.click.confirm', return_value=True):
                    result = deployer._cfn_deploy_packaged(
                        template_path, deploy_params
                    )

    return {
        'result': result,
        'cfn': cfn,
        'deployer': deployer,
        'template_path': template_path,
        'console': console,
        'log': log,
    }


def expected_warning(dropped):
    """Build the warning text for the ``make_deployer()`` identity."""
    return _get_undeclared_parameter_warning(
        dropped, 'pipeline', 'acme', 'myapp', 'default'
    )


class TestChangeSetFiltersUndeclaredParameters:
    """``_cfn_deploy_packaged`` sends only declared parameters (R4)."""

    def test_filters_to_declared_parameters_in_samconfig_order(self, tmp_path):
        flow = run_flow(
            tmp_path, DECLARES_PREFIX_PROJECT_ID, UNDECLARED_OVERRIDES
        )

        assert flow['result'] == 0
        cs_kwargs = flow['cfn'].create_change_set.call_args.kwargs
        assert cs_kwargs['Parameters'] == [
            {'ParameterKey': 'Prefix', 'ParameterValue': 'acme'},
            {'ParameterKey': 'ProjectId', 'ParameterValue': 'myapp'},
        ]

    def test_warning_names_dropped_keys_in_order_without_values(self, tmp_path):
        flow = run_flow(
            tmp_path, DECLARES_PREFIX_PROJECT_ID, UNDECLARED_OVERRIDES
        )

        flow['console'].warning.assert_called_once()
        text = flow['console'].warning.call_args.args[0]
        assert 'DeployBucket, CodeCommitBranch' in text
        assert text == expected_warning(['DeployBucket', 'CodeCommitBranch'])
        assert 'secret-bucket-123' not in text
        assert 'feature-x' not in text

    def test_headless_warning_goes_once_to_stderr_and_log(
        self, tmp_path, capsys
    ):
        flow = run_flow(
            tmp_path, DECLARES_PREFIX_PROJECT_ID, UNDECLARED_OVERRIDES,
            is_headless=True,
        )

        captured = capsys.readouterr()
        warning_lines = [
            line for line in captured.err.splitlines()
            if line.startswith('Warning: ')
        ]
        assert flow['result'] == 0
        assert len(warning_lines) == 1
        assert len(captured.err.splitlines()) == 1
        assert 'Warning:' not in captured.out
        flow['log'].warning.assert_called_once_with(
            expected_warning(['DeployBucket', 'CodeCommitBranch'])
        )
        flow['console'].warning.assert_not_called()

    def test_interactive_warning_uses_console_and_log(self, tmp_path, capsys):
        flow = run_flow(
            tmp_path, DECLARES_PREFIX_PROJECT_ID, UNDECLARED_OVERRIDES,
            is_headless=False, confirm_changeset=True,
        )

        flow['console'].warning.assert_called_once_with(
            expected_warning(['DeployBucket', 'CodeCommitBranch'])
        )
        assert 'Warning:' not in capsys.readouterr().err

    def test_nothing_dropped_gives_no_warning_and_unchanged_kwargs(
        self, tmp_path, capsys
    ):
        flow = run_flow(
            tmp_path, DECLARES_PREFIX_PROJECT_ID, 'Prefix=acme ProjectId=myapp',
            is_headless=True,
        )

        cs_kwargs = flow['cfn'].create_change_set.call_args.kwargs
        assert flow['result'] == 0
        flow['console'].warning.assert_not_called()
        flow['log'].warning.assert_not_called()
        assert capsys.readouterr().err == ''
        assert cs_kwargs == {
            'StackName': 'acme-myapp-test-pipeline',
            'ChangeSetName': cs_kwargs['ChangeSetName'],
            'ChangeSetType': 'UPDATE',
            'Capabilities': ['CAPABILITY_NAMED_IAM'],
            'Parameters': [
                {'ParameterKey': 'Prefix', 'ParameterValue': 'acme'},
                {'ParameterKey': 'ProjectId', 'ParameterValue': 'myapp'},
            ],
            'Tags': [{'Key': 'Project', 'Value': 'acme'}],
            'TemplateBody': DECLARES_PREFIX_PROJECT_ID,
        }

    def test_template_without_parameters_drops_everything(self, tmp_path):
        flow = run_flow(tmp_path, SMALL_TEMPLATE, 'Env=test Prefix=acme')

        assert flow['result'] == 0
        cs_kwargs = flow['cfn'].create_change_set.call_args.kwargs
        assert cs_kwargs['Parameters'] == []
        flow['console'].warning.assert_called_once_with(
            expected_warning(['Env', 'Prefix'])
        )
        assert 'Env, Prefix' in flow['console'].warning.call_args.args[0]

    def test_summary_lists_declared_parameters_only(self, tmp_path, capsys):
        template = (
            "Parameters:\n  Prefix:\n    Type: String\n"
            "Resources:\n  MyBucket:\n    Type: AWS::S3::Bucket\n"
        )

        run_flow(tmp_path, template, 'Prefix=acme Extra=x')

        out = capsys.readouterr().out
        summary_lines = [
            line for line in out.splitlines() if 'Parameter overrides' in line
        ]
        assert len(summary_lines) == 1
        assert 'Prefix' in summary_lines[0]
        assert 'Extra' not in summary_lines[0]


class TestChangeSetRejectsUnreadableTemplate:
    """A template whose parameters cannot be read stops before any AWS call."""

    @pytest.mark.parametrize(
        'template_text',
        [
            pytest.param('key: [unclosed\n', id='unparsable-yaml'),
            pytest.param('Parameters: [a, b]\n', id='malformed-parameters'),
        ],
    )
    def test_returns_1_without_aws_calls_and_names_the_file(
        self, tmp_path, template_text
    ):
        flow = run_flow(tmp_path, template_text, UNDECLARED_OVERRIDES)

        cfn = flow['cfn']
        assert flow['result'] == 1
        cfn.describe_stacks.assert_not_called()
        cfn.create_change_set.assert_not_called()
        flow['deployer'].s3_client.upload_file.assert_not_called()
        flow['console'].error.assert_called_once()
        assert str(flow['template_path']) in flow['console'].error.call_args.args[0]
        flow['console'].warning.assert_not_called()
