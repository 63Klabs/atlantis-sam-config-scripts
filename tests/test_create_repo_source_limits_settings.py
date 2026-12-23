"""Tests for the ``repositories.source_limits`` setting in create_repo.py.

``_resolve_source_limits()`` validates the setting and returns the effective
limits for the source zip. These tests call it directly with every row of the
settings table in the design. They use no AWS, network, or GitHub access.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

import create_repo  # noqa: E402
from create_repo import (  # noqa: E402
    DEFAULT_SOURCE_LIMITS,
    SOURCE_LIMITS_SETTING,
    _resolve_source_limits,
)

LIMIT_KEYS = ["max_members", "max_member_bytes", "max_total_bytes"]
BAD_VALUES = ["10", 1.5, True, False, 0, -1]


def _with_limits(limits):
    """Build settings that hold ``limits`` under ``repositories.source_limits``."""
    return {"repositories": {"source_limits": limits}}


class TestDefaults:
    """Missing settings use the defaults (requirement 4.1)."""

    @pytest.mark.parametrize("settings", [
        {},
        {"repositories": {}},
        {"repositories": {"provider": "github"}},
        {"repositories": {"source_limits": {}}},
    ])
    def test_missing_settings_return_defaults(self, settings):
        assert _resolve_source_limits(settings) == dict(DEFAULT_SOURCE_LIMITS)

    def test_default_values(self):
        assert dict(DEFAULT_SOURCE_LIMITS) == {
            "max_members": 10_000,
            "max_member_bytes": 25 * 1024 * 1024,
            "max_total_bytes": 250 * 1024 * 1024,
        }

    def test_returns_a_plain_dict(self):
        assert type(_resolve_source_limits({})) is dict


class TestOverrides:
    """Valid overrides replace only the keys they name (requirement 4.1)."""

    def test_partial_override_keeps_other_defaults(self):
        limits = _resolve_source_limits(_with_limits({"max_members": 50}))
        assert limits["max_members"] == 50
        assert limits["max_member_bytes"] == DEFAULT_SOURCE_LIMITS["max_member_bytes"]
        assert limits["max_total_bytes"] == DEFAULT_SOURCE_LIMITS["max_total_bytes"]

    @pytest.mark.parametrize("key", LIMIT_KEYS)
    def test_each_key_above_its_default_is_accepted(self, key):
        raised = DEFAULT_SOURCE_LIMITS[key] * 10
        limits = _resolve_source_limits(_with_limits({key: raised}))
        assert limits[key] == raised
        for other in LIMIT_KEYS:
            if other != key:
                assert limits[other] == DEFAULT_SOURCE_LIMITS[other]

    def test_all_keys_can_be_overridden_together(self):
        overrides = {"max_members": 1, "max_member_bytes": 2, "max_total_bytes": 3}
        assert _resolve_source_limits(_with_limits(overrides)) == overrides

    def test_values_below_the_defaults_are_accepted(self):
        assert _resolve_source_limits(_with_limits({"max_members": 1}))["max_members"] == 1


class TestInvalidValues:
    """Bad values are rejected with a message that names the key (4.3)."""

    def test_unknown_key_is_rejected_and_named(self):
        with pytest.raises(ValueError) as excinfo:
            _resolve_source_limits(_with_limits({"max_files": 5}))
        message = str(excinfo.value)
        assert "'max_files'" in message
        assert SOURCE_LIMITS_SETTING in message
        for key in LIMIT_KEYS:
            assert key in message

    def test_unknown_key_is_reported_before_a_bad_value(self):
        with pytest.raises(ValueError) as excinfo:
            _resolve_source_limits(_with_limits({"max_members": 0, "max_files": 5}))
        assert "'max_files'" in str(excinfo.value)

    @pytest.mark.parametrize("key", LIMIT_KEYS)
    @pytest.mark.parametrize("value", BAD_VALUES, ids=repr)
    def test_bad_value_names_the_key(self, key, value):
        with pytest.raises(ValueError) as excinfo:
            _resolve_source_limits(_with_limits({key: value}))
        message = str(excinfo.value)
        assert f"{SOURCE_LIMITS_SETTING}.{key}" in message
        assert message.startswith("Invalid setting ")
        assert "\n" not in message

    def test_bad_value_is_not_echoed(self):
        with pytest.raises(ValueError) as excinfo:
            _resolve_source_limits(_with_limits({"max_members": "secret-value"}))
        assert "secret-value" not in str(excinfo.value)

    def test_only_the_first_bad_value_is_reported(self):
        settings = _with_limits({"max_total_bytes": 0, "max_members": 0})
        with pytest.raises(ValueError) as excinfo:
            _resolve_source_limits(settings)
        message = str(excinfo.value)
        assert f"{SOURCE_LIMITS_SETTING}.max_members" in message
        assert "max_total_bytes" not in message


class TestWrongContainerTypes:
    """A non-object ``repositories`` or ``source_limits`` is rejected."""

    @pytest.mark.parametrize("value", [[], "x"], ids=repr)
    def test_repositories_must_be_an_object(self, value):
        with pytest.raises(ValueError) as excinfo:
            _resolve_source_limits({"repositories": value})
        assert str(excinfo.value) == "Invalid setting repositories: must be an object"

    @pytest.mark.parametrize("value", [[], 5], ids=repr)
    def test_source_limits_must_be_an_object(self, value):
        with pytest.raises(ValueError) as excinfo:
            _resolve_source_limits(_with_limits(value))
        assert str(excinfo.value) == (
            "Invalid setting repositories.source_limits: must be an object"
        )


class TestDefaultsAreNotShared:
    """Changing a returned dict never changes ``DEFAULT_SOURCE_LIMITS``."""

    def test_changing_the_result_leaves_the_defaults_alone(self):
        before = dict(DEFAULT_SOURCE_LIMITS)
        limits = _resolve_source_limits({})
        limits["max_members"] = 1
        limits["extra"] = 2
        assert dict(DEFAULT_SOURCE_LIMITS) == before
        assert _resolve_source_limits({}) == before

    def test_changing_an_override_result_leaves_the_defaults_alone(self):
        before = dict(DEFAULT_SOURCE_LIMITS)
        limits = _resolve_source_limits(_with_limits({"max_members": 50}))
        limits["max_member_bytes"] = 1
        assert dict(DEFAULT_SOURCE_LIMITS) == before

    def test_each_call_returns_a_new_dict(self):
        assert _resolve_source_limits({}) is not _resolve_source_limits({})

    def test_defaults_mapping_is_read_only(self):
        with pytest.raises(TypeError):
            DEFAULT_SOURCE_LIMITS["max_members"] = 1


class TestInitChecksSettings:
    """``RepositoryCreator.__init__()`` checks the setting (requirements 4.2 to 4.4).

    AWSSessionManager, boto3, and DefaultsLoader are patched, so no AWS
    session, network, or settings file is used.
    """

    @staticmethod
    def _build(settings, provider=None):
        """Build a creator with ``settings`` and return what was patched.

        Returns:
            A dict with 'creator' (or None when __init__ exited), 'exc' (the
            SystemExit or None), and the mocks 'echo', 'colorize', 'log',
            'github', 's3', and 'codecommit'.
        """
        s3 = MagicMock(name='s3_client')
        codecommit = MagicMock(name='codecommit_client')
        clients = {'s3': s3, 'codecommit': codecommit}
        with patch.object(create_repo, 'AWSSessionManager') as session, \
                patch.object(create_repo, 'boto3'), \
                patch.object(create_repo, 'DefaultsLoader') as loader, \
                patch.object(create_repo, 'Colorize') as colorize, \
                patch.object(create_repo, 'Log') as log, \
                patch.object(create_repo, 'GitHubUtils') as github, \
                patch.object(create_repo.click, 'echo') as echo:
            session.return_value.get_client.side_effect = (
                lambda service, *args, **kwargs: clients[service])
            loader.return_value.load_settings.return_value = settings
            loader.return_value.load_defaults.return_value = {}
            colorize.error.side_effect = lambda text: f"ERROR:{text}"
            creator = None
            exc = None
            try:
                creator = create_repo.RepositoryCreator('my-repo', provider=provider)
            except SystemExit as e:
                exc = e
        return {
            'creator': creator, 'exc': exc, 'echo': echo, 'colorize': colorize,
            'log': log, 'github': github, 's3': s3, 'codecommit': codecommit,
        }

    @pytest.mark.parametrize("settings, expected", [
        (_with_limits({"max_members": 0}),
         "Invalid setting repositories.source_limits.max_members: "
         "must be a whole number greater than 0"),
        (_with_limits({"max_files": 5}),
         "Invalid setting repositories.source_limits: unknown key 'max_files'"),
        (_with_limits([]),
         "Invalid setting repositories.source_limits: must be an object"),
    ], ids=["bad-value", "unknown-key", "not-an-object"])
    def test_invalid_setting_exits_with_one_error_and_one_log_line(self, settings, expected):
        result = self._build(settings)
        assert result['creator'] is None
        assert result['exc'] is not None
        assert result['exc'].code == 1
        result['colorize'].error.assert_called_once()
        message = result['colorize'].error.call_args.args[0]
        assert message.startswith(expected)
        result['echo'].assert_called_once_with(f"ERROR:{message}")
        result['log'].error.assert_called_once_with(message)

    def test_github_cli_checks_do_not_run_before_the_settings_check(self):
        settings = {"repositories": {"provider": "github",
                                     "source_limits": {"max_members": -1}}}
        result = self._build(settings, provider='github')
        assert result['exc'].code == 1
        result['github'].is_installed.assert_not_called()
        result['github'].is_authenticated.assert_not_called()

    def test_non_object_repositories_is_named_and_raises_no_attribute_error(self):
        # An AttributeError would escape _build() and fail this test
        result = self._build({"repositories": []})
        assert result['exc'].code == 1
        result['colorize'].error.assert_called_once()
        message = result['colorize'].error.call_args.args[0]
        assert message == "Invalid setting repositories: must be an object"
        result['log'].error.assert_called_once_with(message)

    def test_valid_override_is_stored_on_the_creator(self):
        overrides = {"max_members": 50, "max_total_bytes": 1024}
        result = self._build(_with_limits(overrides))
        assert result['exc'] is None
        assert result['creator'].source_limits == {
            "max_members": 50,
            "max_member_bytes": DEFAULT_SOURCE_LIMITS["max_member_bytes"],
            "max_total_bytes": 1024,
        }
        result['colorize'].error.assert_not_called()

    def test_missing_setting_stores_the_defaults(self):
        result = self._build({})
        assert result['exc'] is None
        assert result['creator'].source_limits == dict(DEFAULT_SOURCE_LIMITS)

    @pytest.mark.parametrize("settings", [
        _with_limits({"max_members": 0}),
        {"repositories": []},
        _with_limits({"max_members": 5}),
    ], ids=["invalid", "non-object", "valid"])
    def test_no_s3_or_codecommit_method_is_called(self, settings):
        result = self._build(settings)
        assert result['s3'].mock_calls == []
        assert result['codecommit'].mock_calls == []
