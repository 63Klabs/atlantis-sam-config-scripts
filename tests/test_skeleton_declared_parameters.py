"""Tests that the generated skeleton holds only the template's declared parameters.

Feature: skeleton-declared-parameters

Covers ``ConfigManager.generate_skeleton()`` in cli/config.py:

- the keys of ``parameter_overrides`` equal the template's parameter names,
  in template order, whatever the defaults and the samconfig contain
- the value precedence of each declared parameter
- undeclared keys from every source are dropped
- declared parameters with an empty definition do not raise
- the other skeleton sections are unchanged

The tests build ``ConfigManager`` with ``__new__`` and patch the file, git, and
AWS touching methods, so they need no AWS, git, or network access.
"""

import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

from hypothesis import given, settings
from hypothesis import strategies as st

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

from config import ConfigManager  # noqa: E402

# Stage-derived keys that calculate_stage_defaults() always produces.
STAGE_DERIVED_KEYS = ['CodeCommitBranch', 'RepositoryBranch', 'DeployEnvironment']

# Names that no generated template declares, used as undeclared extras.
EXTRA_NAMES = ['DeployBucket', 'ServiceRolePath', 'LegacyOption', 'ExtraThing']


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_samconfig(stage_id, parameter_overrides):
    """Build a samconfig dict holding parameter_overrides for one stage.

    Args:
        stage_id: Stage that holds the parameter_overrides.
        parameter_overrides: Parameter overrides to store for the stage.

    Returns:
        Dict shaped like the result of ``ConfigManager.read_samconfig()``.

    Example:
        >>> _make_samconfig('dev', {'A': 'b'})['deployments']['dev']['deploy']['parameters']
        {'parameter_overrides': {'A': 'b'}}
    """
    return {
        'atlantis': {'deploy': {'parameters': {}}},
        'deployments': {
            stage_id: {
                'deploy': {
                    'parameters': {'parameter_overrides': dict(parameter_overrides)}
                }
            }
        },
    }


def _run_skeleton(parameters, defaults_overrides=None, samconfig_overrides=None,
                  stage_id='dev', verbose=False, defaults_atlantis=None,
                  editable_tags=None, template_file='template-pipeline.yml',
                  infra_type='pipeline'):
    """Run ``generate_skeleton()`` with every external dependency patched.

    Args:
        parameters: Template ``parameters`` dict (name to definition).
        defaults_overrides: ``parameter_overrides`` of the defaults hierarchy.
        samconfig_overrides: ``parameter_overrides`` of the existing samconfig
            stage. None means there is no existing samconfig.
        stage_id: Stage id of the manager. Defaults to 'dev'.
        verbose: Whether to include ``_parameter_metadata``.
        defaults_atlantis: ``atlantis`` section of the defaults hierarchy.
        editable_tags: Return value of the patched ``get_user_editable_tags``.
        template_file: Template argument passed to ``generate_skeleton()``.
        infra_type: Infrastructure type of the manager.

    Returns:
        The skeleton dict returned by ``generate_skeleton()``.

    Example:
        >>> skeleton = _run_skeleton({'Foo': {'Default': 'bar'}})
        >>> skeleton['deployments']['dev']['deploy']['parameters']['parameter_overrides']
        {'Foo': 'bar'}
    """
    with patch.object(ConfigManager, '__init__', lambda self, *a, **kw: None):
        manager = ConfigManager.__new__(ConfigManager)
    manager.prefix = 'acme'
    manager.project_id = 'myapp'
    manager.stage_id = stage_id
    manager.infra_type = infra_type
    manager.settings = {'tag_keys': []}
    manager.defaults = {'atlantis': {}, 'parameter_overrides': {}}

    samconfig = None
    if samconfig_overrides is not None:
        samconfig = _make_samconfig(stage_id, samconfig_overrides)

    defaults_data = {
        'atlantis': dict(defaults_atlantis or {}),
        'parameter_overrides': dict(defaults_overrides or {}),
    }

    with patch.object(manager, 'read_samconfig', return_value=samconfig), \
         patch.object(manager, 'get_settings_dir', return_value=Path('/fake/settings')), \
         patch.object(manager, 'get_stack_name',
                      return_value=f'acme-myapp-{stage_id}-{infra_type}'), \
         patch.object(manager, 'get_user_editable_tags',
                      return_value=editable_tags if editable_tags is not None else {}), \
         patch('config.DefaultsLoader') as mock_loader_class:
        mock_loader_class.return_value = MagicMock(
            load_defaults=MagicMock(return_value=defaults_data)
        )
        return manager.generate_skeleton(
            template_file=template_file,
            parameter_groups=[],
            parameters=parameters,
            verbose=verbose,
        )


def _get_overrides(skeleton, stage_id='dev'):
    """Return the ``parameter_overrides`` of a skeleton's stage.

    Args:
        skeleton: Skeleton dict from ``generate_skeleton()``.
        stage_id: Stage to read. Defaults to 'dev'.

    Returns:
        The ``parameter_overrides`` dict of that stage.

    Example:
        >>> _get_overrides(_run_skeleton({}))
        {}
    """
    return skeleton['deployments'][stage_id]['deploy']['parameters']['parameter_overrides']


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

parameter_name_strategy = st.from_regex(r'[A-Z][A-Za-z0-9]{0,11}', fullmatch=True)

parameter_value_strategy = st.text(
    alphabet=st.characters(whitelist_categories=('L', 'N')),
    min_size=0, max_size=12,
)

parameter_definition_strategy = st.fixed_dictionaries(
    {},
    optional={
        'Type': st.sampled_from(['String', 'Number', 'CommaDelimitedList']),
        'Default': parameter_value_strategy,
    },
)

stage_id_strategy = st.from_regex(r'[a-z][a-z0-9]{0,9}', fullmatch=True).filter(
    lambda value: value != 'default'
)


@st.composite
def skeleton_scenarios(draw):
    """Draw a template, defaults, samconfig, and stage for one skeleton run.

    Both override dicts take keys from the template names, the stage-derived
    names, and names the template never declares.

    Args:
        draw: Hypothesis draw function.

    Returns:
        Tuple of (parameters, defaults_overrides, samconfig_overrides, stage_id).

    Example:
        >>> # Used as ``@given(scenario=skeleton_scenarios())``
    """
    parameters = draw(st.dictionaries(
        parameter_name_strategy, parameter_definition_strategy,
        min_size=0, max_size=8,
    ))
    names = list(parameters.keys())

    key_pool = st.sampled_from(STAGE_DERIVED_KEYS + EXTRA_NAMES + names)
    # Always include some of the stage-derived names.
    required_keys = draw(st.lists(
        st.sampled_from(STAGE_DERIVED_KEYS), min_size=1, max_size=3, unique=True
    ))

    def overrides_strategy():
        return st.dictionaries(key_pool, parameter_value_strategy, max_size=10).map(
            lambda extra: {**{key: 'stub' for key in required_keys}, **extra}
        )

    defaults_overrides = draw(overrides_strategy())
    samconfig_overrides = draw(overrides_strategy())
    stage_id = draw(stage_id_strategy)
    return parameters, defaults_overrides, samconfig_overrides, stage_id


# ---------------------------------------------------------------------------
# Property: keys match the template
# ---------------------------------------------------------------------------

class TestSkeletonKeysMatchTemplate:
    """The skeleton's parameter_overrides keys equal the template's names.

    Validates: Requirements 1.1, 1.2, 1.4, 7.2
    """

    @given(scenario=skeleton_scenarios())
    @settings(max_examples=100)
    def test_keys_equal_template_parameter_names_in_order(self, scenario):
        """Keys equal the declared names in template order for any inputs."""
        # Feature: skeleton-declared-parameters
        parameters, defaults_overrides, samconfig_overrides, stage_id = scenario

        skeleton = _run_skeleton(
            parameters,
            defaults_overrides=defaults_overrides,
            samconfig_overrides=samconfig_overrides,
            stage_id=stage_id,
        )

        overrides = _get_overrides(skeleton, stage_id)
        assert list(overrides.keys()) == list(parameters.keys())


# ---------------------------------------------------------------------------
# Value precedence
# ---------------------------------------------------------------------------

class TestSkeletonValuePrecedence:
    """Each declared parameter takes its value from the right source.

    Validates: Requirements 1.3, 7.3
    """

    def test_samconfig_value_wins_over_defaults_value(self):
        """A samconfig value beats a defaults value for the same parameter."""
        skeleton = _run_skeleton(
            {'RolePath': {'Type': 'String'}},
            defaults_overrides={'RolePath': '/from-defaults/'},
            samconfig_overrides={'RolePath': '/from-samconfig/'},
        )

        assert _get_overrides(skeleton)['RolePath'] == '/from-samconfig/'

    def test_defaults_value_wins_over_stage_derived_value(self):
        """A defaults value beats the value derived from the stage."""
        skeleton = _run_skeleton(
            {'RepositoryBranch': {'Type': 'String'}},
            defaults_overrides={'RepositoryBranch': 'from-defaults'},
        )

        assert _get_overrides(skeleton)['RepositoryBranch'] == 'from-defaults'

    def test_stage_derived_value_used_when_no_other_source_has_it(self):
        """The stage-derived value is used when defaults and samconfig lack it."""
        skeleton = _run_skeleton({'RepositoryBranch': {'Type': 'String'}})

        assert _get_overrides(skeleton)['RepositoryBranch'] == 'dev'

    def test_arguments_set_prefix_project_id_and_stage_id(self):
        """Prefix, ProjectId, and StageId come from the arguments."""
        skeleton = _run_skeleton(
            {
                'Prefix': {'Type': 'String'},
                'ProjectId': {'Type': 'String'},
                'StageId': {'Type': 'String'},
            },
            defaults_overrides={
                'Prefix': 'other', 'ProjectId': 'other', 'StageId': 'other',
            },
            samconfig_overrides={
                'Prefix': 'old', 'ProjectId': 'old', 'StageId': 'old',
            },
            stage_id='dev',
        )

        overrides = _get_overrides(skeleton)
        assert overrides['Prefix'] == 'acme'
        assert overrides['ProjectId'] == 'myapp'
        assert overrides['StageId'] == 'dev'

    def test_template_default_used_when_no_source_has_the_parameter(self):
        """A declared parameter missing from every source gets its Default."""
        skeleton = _run_skeleton({'Foo': {'Type': 'String', 'Default': 'bar'}})

        assert _get_overrides(skeleton)['Foo'] == 'bar'

    def test_empty_string_used_when_no_source_and_no_default(self):
        """A declared parameter with no source and no Default becomes ''."""
        skeleton = _run_skeleton({'Foo': {'Type': 'String'}})

        assert _get_overrides(skeleton)['Foo'] == ''


# ---------------------------------------------------------------------------
# Undeclared keys are dropped
# ---------------------------------------------------------------------------

class TestSkeletonDropsUndeclared:
    """Keys the template does not declare never reach the skeleton.

    Validates: Requirements 1.4
    """

    def test_undeclared_keys_from_all_sources_are_absent(self):
        """Stage-derived, defaults, and samconfig extras are all dropped."""
        skeleton = _run_skeleton(
            {'Foo': {'Type': 'String', 'Default': 'bar'}},
            defaults_overrides={'DeployBucket': 'from-defaults'},
            samconfig_overrides={'ServiceRolePath': '/from-samconfig/'},
        )

        overrides = _get_overrides(skeleton)
        assert overrides == {'Foo': 'bar'}
        for name in STAGE_DERIVED_KEYS + ['DeployBucket', 'ServiceRolePath']:
            assert name not in overrides

    def test_template_with_no_parameters_gives_empty_overrides(self):
        """A template with no parameters gives an empty parameter_overrides."""
        skeleton = _run_skeleton(
            {},
            defaults_overrides={'DeployBucket': 'from-defaults'},
            samconfig_overrides={'ServiceRolePath': '/from-samconfig/'},
        )

        assert _get_overrides(skeleton) == {}


# ---------------------------------------------------------------------------
# Empty definitions
# ---------------------------------------------------------------------------

class TestSkeletonEmptyDefinition:
    """A declared parameter with an empty definition is still declared.

    Validates: Requirements 1.1, 1.3
    """

    def test_empty_and_none_definitions_are_present_with_empty_value(self):
        """Foo: {} and Bar: None appear with '' and do not raise."""
        skeleton = _run_skeleton({'Foo': {}, 'Bar': None})

        overrides = _get_overrides(skeleton)
        assert list(overrides.keys()) == ['Foo', 'Bar']
        assert overrides['Foo'] == ''
        assert overrides['Bar'] == ''


# ---------------------------------------------------------------------------
# Other sections unchanged
# ---------------------------------------------------------------------------

class TestSkeletonOtherSectionsUnchanged:
    """The sections outside parameter_overrides keep their current content.

    Validates: Requirements 1.5
    """

    def test_other_sections_equal_expected_values(self):
        """A verbose run gives hand-written expected values for other sections."""
        template_uri = 's3://tmpl-bucket/templates/v2/template-pipeline.yml?versionId=abc123'
        role_arn = 'arn:aws:iam::123456789012:role/Pipeline-Service-Role'
        parameters = {
            'Prefix': {'Type': 'String', 'Description': 'Prefix', 'MaxLength': 8},
            'DeployEnvironment': {
                'Type': 'String',
                'Default': 'PROD',
                'AllowedValues': ['DEV', 'TEST', 'PROD'],
            },
        }

        skeleton = _run_skeleton(
            parameters,
            defaults_atlantis={
                's3_bucket': 'my-deploy-bucket',
                'region': 'us-east-1',
                'PipelineServiceRoleArn': role_arn,
            },
            editable_tags={'Owner': 'platform-team'},
            template_file=template_uri,
            verbose=True,
        )

        assert skeleton['atlantis'] == {
            'deploy': {
                'parameters': {
                    'template_file': template_uri,
                    's3_bucket': 'my-deploy-bucket',
                    'region': 'us-east-1',
                    'capabilities': 'CAPABILITY_NAMED_IAM',
                    'confirm_changeset': True,
                    'role_arn': role_arn,
                }
            }
        }
        assert skeleton['applyTemplateUpdateIfAvailable'] == 'y'

        stage = skeleton['deployments']['dev']['deploy']['parameters']
        assert stage['stack_name'] == 'acme-myapp-dev-pipeline'
        assert stage['s3_prefix'] == 'acme-myapp-dev-pipeline'
        assert stage['tags'] == {'Owner': 'platform-team'}
        assert stage['parameter_overrides'] == {
            'Prefix': 'acme',
            'DeployEnvironment': 'DEV',
        }

        assert skeleton['_parameter_metadata'] == {
            'Prefix': {'Type': 'String', 'Description': 'Prefix', 'MaxLength': 8},
            'DeployEnvironment': {
                'Type': 'String',
                'Default': 'PROD',
                'AllowedValues': ['DEV', 'TEST', 'PROD'],
            },
        }
        assert set(skeleton.keys()) == {
            'atlantis', 'applyTemplateUpdateIfAvailable', 'deployments',
            '_parameter_metadata',
        }
