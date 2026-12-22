"""Unit tests for get_validation_error_lines() in cli/config.py.

Feature: skeleton-declared-parameters

Covers the lines of the headless ``Error: validation failed:`` message:
empty input, constraint-only failures, undeclared parameter failures built
through the real validate_all_parameters(), and the single trailing hint.

Requirements: 7.4, 7.5
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

from config import (
    ConfigManager,
    UNDECLARED_PARAMETER_HINT,
    get_validation_error_lines,
)

HEADER_LINE = "Error: validation failed:"
HINT_TEXT = (
    "Remove the undeclared parameters from the skeleton file, "
    "or rerun config.py with --skeleton to create a new one."
)


def _create_config_manager():
    """Create a ConfigManager instance with mocked __init__ to avoid AWS calls."""
    with patch.object(ConfigManager, "__init__", lambda self, *args, **kwargs: None):
        return ConfigManager.__new__(ConfigManager)


def _make_skeleton(parameter_overrides):
    """Build a one-stage skeleton holding the given parameter_overrides."""
    return {
        "deployments": {
            "dev": {
                "deploy": {
                    "parameters": {"parameter_overrides": parameter_overrides}
                }
            }
        }
    }


class TestGetValidationErrorLines:
    """Test the lines built from validation failures."""

    def test_empty_input_returns_empty_list(self):
        """No failures produce no lines at all, not even the header."""
        assert get_validation_error_lines([]) == []

    def test_constraint_only_input_keeps_current_format_without_hint(self):
        """Constraint failures use the existing line format and add no hint."""
        failures = [
            {"parameter": "Prefix", "value": "TOOLONGPREFIX", "reason": "Too long"},
            {"parameter": "StageId", "value": "", "reason": "Too short"},
        ]

        lines = get_validation_error_lines(failures)

        assert lines == [
            HEADER_LINE,
            "  Parameter 'Prefix' value 'TOOLONGPREFIX': Too long",
            "  Parameter 'StageId' value '': Too short",
        ]
        assert not any(HINT_TEXT in line for line in lines)

    def test_undeclared_failure_from_validate_all_parameters_names_only_the_parameter(self):
        """An undeclared failure built by the real validator never shows the value."""
        cm = _create_config_manager()
        skeleton = _make_skeleton({"DeployBucket": "secret-bucket-123"})

        failures = cm.validate_all_parameters(skeleton, {"Prefix": {"Type": "String"}})
        lines = get_validation_error_lines(failures)

        assert lines[0] == HEADER_LINE
        assert lines[1] == "  Parameter 'DeployBucket' is not declared by the template."
        assert not any("secret-bucket-123" in line for line in lines)

    def test_several_undeclared_and_one_constraint_keep_order_and_single_hint(self):
        """Input order is kept and the hint is the last line, once, with two-space indent."""
        cm = _create_config_manager()
        skeleton = _make_skeleton({
            "DeployBucket": "secret-bucket-123",
            "Prefix": "BAD_PREFIX",
            "CodeCommitBranch": "dev",
            "ServiceRolePath": "/svc/",
        })
        parameters = {"Prefix": {"Type": "String", "AllowedPattern": "^[a-z]+$"}}

        failures = cm.validate_all_parameters(skeleton, parameters)
        lines = get_validation_error_lines(failures)

        assert len(lines) == 6
        assert lines[0] == HEADER_LINE
        assert lines[1] == "  Parameter 'DeployBucket' is not declared by the template."
        assert lines[2].startswith("  Parameter 'Prefix' value 'BAD_PREFIX': ")
        assert lines[3] == "  Parameter 'CodeCommitBranch' is not declared by the template."
        assert lines[4] == "  Parameter 'ServiceRolePath' is not declared by the template."
        assert lines[5] == "  " + HINT_TEXT
        assert sum(1 for line in lines if HINT_TEXT in line) == 1
        assert not any("secret-bucket-123" in line for line in lines)


class TestUndeclaredParameterHint:
    """Test the hint constant."""

    def test_hint_matches_requirement_text(self):
        """The hint is the literal text from requirement 2.4."""
        assert UNDECLARED_PARAMETER_HINT == (
            "Remove the undeclared parameters from the skeleton file, "
            "or rerun config.py with --skeleton to create a new one."
        )
