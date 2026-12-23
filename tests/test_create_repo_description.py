"""Tests for the repository description in create_repo.py.

Covers ``RepositoryCreator._repository_description()`` and how
``_create_repository_codecommit()`` and ``_create_repository_github()`` pass
it to the provider. Both providers get the same text, the text never holds
control characters, and a long source is cut to 200 characters.

Nothing here calls AWS, GitHub, or the network: ``codecommit_client`` and
``GitHubUtils.create_repo`` are mocks.

Feature: 0-0-23-create-repo-py-zip-source-hardening (requirements 9.1 to 9.3, 11.9)
"""

import sys
import unicodedata
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

import create_repo
from create_repo import RepositoryCreator

REPO_NAME = "acme-test-repo"
SEEDED_PREFIX = "Repository seeded from "
NO_SOURCE_TEXT = "Repository created by create_repo.py"


def _make_creator(provider, source):
    """Build a RepositoryCreator without running ``__init__`` (no AWS session).

    Args:
        provider: ``'codecommit'`` or ``'github'``.
        source: The source string, or None for no source.

    Returns:
        A creator with mock clients, ready for ``_create_repository()``.
    """
    creator = RepositoryCreator.__new__(RepositoryCreator)
    creator.repo_name = REPO_NAME
    creator.provider = provider
    creator.source = source
    creator.tags = [{"Key": "Environment", "Value": "test"}]
    creator.codecommit_client = MagicMock()
    creator.codecommit_client.create_repository.return_value = {
        "repositoryMetadata": {"cloneUrlHttp": "https://example.invalid/repo"}
    }
    creator.get_repository = MagicMock(
        return_value={"repositoryMetadata": {"url": "https://example.invalid/repo"}}
    )
    return creator


def _create_and_get_description(provider, source):
    """Run the provider's create step and return the description it passed.

    Args:
        provider: ``'codecommit'`` or ``'github'``.
        source: The source string, or None.

    Returns:
        The description argument given to the provider call.
    """
    creator = _make_creator(provider, source)
    with mock.patch.object(create_repo.GitHubUtils, 'create_repo', return_value=True) as gh_create, \
            mock.patch.object(create_repo.click, 'echo'), \
            mock.patch.object(create_repo, 'Log'):
        if provider == 'codecommit':
            creator._create_repository_codecommit()
            kwargs = creator.codecommit_client.create_repository.call_args.kwargs
            assert kwargs['repositoryName'] == REPO_NAME
            return kwargs['repositoryDescription']
        creator._create_repository_github()
        args = gh_create.call_args.args
        assert args[0] == REPO_NAME
        assert args[1] is True
        assert len(args) == 3
        return args[2]


PROVIDERS = pytest.mark.parametrize("provider", ["codecommit", "github"])


class TestRepositoryDescription:
    """Requirements 9.1 to 9.3 and 11.9, for both providers."""

    @PROVIDERS
    def test_source_gives_seeded_text(self, provider):
        source = "s3://my-bucket/starters/app.zip"
        assert _create_and_get_description(provider, source) == f"{SEEDED_PREFIX}{source}"

    @PROVIDERS
    @pytest.mark.parametrize("source", [None, ""])
    def test_no_source_gives_created_by_text(self, provider, source):
        assert _create_and_get_description(provider, source) == NO_SOURCE_TEXT

    @PROVIDERS
    def test_control_characters_become_single_spaces(self, provider):
        source = "s3://bucket/a\nb\t\tc\x1b[31md.zip"
        description = _create_and_get_description(provider, source)
        assert description == f"{SEEDED_PREFIX}s3://bucket/a b c [31md.zip"
        assert not any(unicodedata.category(ch) == 'Cc' for ch in description)

    @PROVIDERS
    def test_long_source_is_cut_to_200_characters(self, provider):
        source = "s3://bucket/" + "x" * 288  # 300 characters
        assert len(source) == 300
        description = _create_and_get_description(provider, source)
        assert len(description) == 200
        assert description.endswith("...")
        assert description == (SEEDED_PREFIX + source)[:197] + "..."

    @PROVIDERS
    def test_description_of_exactly_200_characters_is_not_cut(self, provider):
        source = "y" * (200 - len(SEEDED_PREFIX))
        description = _create_and_get_description(provider, source)
        assert description == SEEDED_PREFIX + source
        assert len(description) == 200

    @PROVIDERS
    @pytest.mark.parametrize("source", [None, "s3://bucket/app.zip"])
    def test_literal_asdf_is_never_passed(self, provider, source):
        assert "asdf" not in _create_and_get_description(provider, source)

    def test_github_description_is_third_positional_argument(self):
        creator = _make_creator('github', "s3://bucket/app.zip")
        with mock.patch.object(create_repo.GitHubUtils, 'create_repo', return_value=True) as gh_create, \
                mock.patch.object(create_repo.click, 'echo'), \
                mock.patch.object(create_repo, 'Log'):
            creator._create_repository_github()
        gh_create.assert_called_once_with(
            REPO_NAME, True, f"{SEEDED_PREFIX}s3://bucket/app.zip"
        )
