import os
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'cli'))

from lib.gitops import Git  # noqa: E402

REAL_BRANCH_CHECK_MARKER = "real_branch_check"


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        f"{REAL_BRANCH_CHECK_MARKER}: run the real Git.exit_if_not_on_required_branch",
    )


@pytest.fixture(autouse=True)
def branch_check(request):
    if request.node.get_closest_marker(REAL_BRANCH_CHECK_MARKER):
        yield None
        return
    with patch.object(Git, "exit_if_not_on_required_branch", return_value=None) as mock_check:
        yield mock_check
