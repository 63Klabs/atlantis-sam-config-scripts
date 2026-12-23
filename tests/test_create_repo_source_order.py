"""Order and cleanup tests for ``RepositoryCreator.create_and_seed_repository``.

With a source, the script downloads and checks the zip first, then creates the
repository, creates the branches, seeds, and merges. A failure before the
repository exists exits 1 and calls none of the repository steps or cleanup
handlers. A failure after preparation removes the extracted directory, and on
GitHub still goes through the cleanup handler once.

Nothing here calls AWS, GitHub, the network, or git. The repository steps are
mocks attached to one parent ``Mock`` so the call order can be asserted. The
preparation failure tests run the real ``_download_and_extract`` against a
mocked S3 client and small ``source_limits``.

Feature: create-repo-py-zip-source-hardening

Validates: Requirements 1.1 to 1.7, 2.2, 11.2
"""
import io
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest import mock
from unittest.mock import MagicMock, Mock, call

import botocore.exceptions
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

import create_repo
from create_repo import RepositoryCreator
from tests.s3_fakes import FakeBody, get_object_serving_bytes

PROVIDERS = ["codecommit", "github"]

# The five methods that must not run when preparation fails (requirement 1.3)
FORBIDDEN_AFTER_PREPARATION_FAILURE = [
    "_create_repository",
    "_create_dev_test_branches",
    "_seed_repository",
    "_handle_github_seeding_failure",
    "_delete_codecommit_repository",
]


@pytest.fixture(autouse=True)
def quiet_output():
    """Patch ``Log`` and ``click.echo`` so tests print and log nothing.

    Yields:
        MagicMock: Holds ``log`` and ``echo`` for assertions.
    """
    with mock.patch.object(create_repo, "Log") as log, \
            mock.patch.object(create_repo.click, "echo") as echo:
        yield MagicMock(log=log, echo=echo)


def _make_creator(provider: str, source_type: str = "s3") -> RepositoryCreator:
    """Build a creator without ``__init__`` and without AWS clients.

    Args:
        provider (str): ``'codecommit'`` or ``'github'``.
        source_type (str): ``'s3'`` or ``'github'``.

    Returns:
        RepositoryCreator: Instance with real flow methods and mock clients.

    Example:
        >>> creator = _make_creator("github")
    """
    creator = RepositoryCreator.__new__(RepositoryCreator)
    creator.repo_name = "acme/test-repo"
    creator.provider = provider
    creator.source = "s3://invalid-bucket/seed.zip"
    creator.source_type = source_type
    creator.profile = None
    creator.skip_test_merge = False
    creator.cleanup_on_failure = False
    creator.test_branch_updated = False
    creator._github_clone_dir = None
    creator.s3_client = MagicMock()
    creator.s3_client_anonymous = MagicMock()
    creator.is_bucket_public = MagicMock(return_value=False)
    return creator


def _attach_steps(creator: RepositoryCreator, extracted_dir: str = None) -> Mock:
    """Attach the flow steps to one parent mock so call order is recorded.

    Args:
        creator (RepositoryCreator): Creator to change.
        extracted_dir (str): Value ``_download_and_extract`` returns. When
            ``None``, ``_download_and_extract`` is left as the real method.

    Returns:
        Mock: Parent whose ``mock_calls`` list every step in call order.

    Example:
        >>> parent = _attach_steps(creator, "/tmp/seed-dir")
    """
    parent = Mock()
    if extracted_dir is not None:
        parent._download_and_extract.return_value = extracted_dir
        creator._download_and_extract = parent._download_and_extract
    for name in ("_create_repository", "_create_dev_test_branches", "_seed_repository",
                 "_merge_dev_to_test", "_skip_test_merge_notice",
                 "_handle_github_seeding_failure", "_delete_codecommit_repository"):
        setattr(creator, name, getattr(parent, name))
    return parent


def _called_names(parent: Mock) -> list:
    """Return the names of the steps called on ``parent``, in order.

    Args:
        parent (Mock): Parent from ``_attach_steps``.

    Returns:
        list: Method names, for example ``['_create_repository']``.
    """
    return [c[0] for c in parent.mock_calls]


@pytest.fixture
def extracted_dir():
    """Create a real directory that stands for the extracted source.

    Yields:
        str: Path of the directory. Removed after the test if still present.
    """
    path = tempfile.mkdtemp(prefix="order-test-")
    (Path(path) / "file.txt").write_text("content")
    yield path
    import shutil
    shutil.rmtree(path, ignore_errors=True)


class TestOrderWithSource:
    """Requirement 1.1: preparation, repository, branches, seed, merge."""

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_full_order_and_seed_receives_extracted_dir(self, provider, extracted_dir):
        """Steps run in the documented order and seed gets the extracted directory."""
        creator = _make_creator(provider)
        parent = _attach_steps(creator, extracted_dir)

        creator.create_and_seed_repository()

        assert _called_names(parent) == [
            "_download_and_extract",
            "_create_repository",
            "_create_dev_test_branches",
            "_seed_repository",
            "_merge_dev_to_test",
        ]
        parent._seed_repository.assert_called_once_with(extracted_dir)
        parent._handle_github_seeding_failure.assert_not_called()
        parent._delete_codecommit_repository.assert_not_called()

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_skip_test_merge_runs_the_notice_instead_of_the_merge(self, provider, extracted_dir):
        """With ``--skip-test-merge`` the notice replaces the merge, at the same place."""
        creator = _make_creator(provider)
        creator.skip_test_merge = True
        parent = _attach_steps(creator, extracted_dir)

        creator.create_and_seed_repository()

        assert _called_names(parent) == [
            "_download_and_extract",
            "_create_repository",
            "_create_dev_test_branches",
            "_seed_repository",
            "_skip_test_merge_notice",
        ]
        parent._merge_dev_to_test.assert_not_called()

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_extracted_dir_is_removed_after_success(self, provider, extracted_dir):
        """The directory is gone on normal completion even if seeding left it."""
        creator = _make_creator(provider)
        _attach_steps(creator, extracted_dir)

        creator.create_and_seed_repository()

        assert not Path(extracted_dir).exists()


class TestOrderWithoutSource:
    """Requirement 1.2: no source runs only repository and branch creation."""

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_only_create_and_branches_run(self, provider):
        """Nothing is downloaded, seeded, or merged."""
        creator = _make_creator(provider)
        creator.source = None
        creator.source_type = None
        parent = _attach_steps(creator, "/tmp/never-used")

        creator.create_and_seed_repository()

        assert _called_names(parent) == ["_create_repository", "_create_dev_test_branches"]


def _zip_bytes(members) -> bytes:
    """Build a zip in memory.

    Args:
        members: Iterable of ``(name, bytes)`` pairs.

    Returns:
        bytes: The zip file content.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zip_file:
        for name, data in members:
            zip_file.writestr(name, data)
    return buffer.getvalue()


def _serve_zip(creator: RepositoryCreator, data: bytes) -> None:
    """Make the creator's S3 client serve ``data`` for any ``get_object``.

    Args:
        creator (RepositoryCreator): Creator to change.
        data (bytes): Object content.
    """
    creator.s3_client.get_object.side_effect = get_object_serving_bytes(data)


def _client_error() -> botocore.exceptions.ClientError:
    """Build an S3 ``NoSuchKey`` ``ClientError``."""
    return botocore.exceptions.ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "GetObject")


def _prepare_limit_failure(creator):
    """Serve a zip with more entries than ``max_members``."""
    creator.source_limits = {"max_members": 1, "max_member_bytes": 1000, "max_total_bytes": 1000}
    _serve_zip(creator, _zip_bytes([("a.txt", b"a"), ("b.txt", b"b")]))


def _prepare_client_error(creator):
    """Make ``get_object`` raise a ``ClientError``."""
    creator.s3_client.get_object.side_effect = _client_error()


def _prepare_size_exceeded(creator):
    """Serve an object whose ``ContentLength`` is over the download cap."""
    creator.s3_client.get_object.side_effect = lambda **kwargs: {
        "Body": FakeBody(b""), "ContentLength": 10 ** 12}


def _prepare_runtime_error(creator):
    """Make ``get_object`` raise a ``RuntimeError``."""
    creator.s3_client.get_object.side_effect = RuntimeError("boom")


def _prepare_unsafe_member(creator):
    """Serve a zip with a member that resolves outside the extraction directory."""
    _serve_zip(creator, _zip_bytes([("../escape.txt", b"x")]))


def _prepare_not_a_zip(creator):
    """Serve bytes that are not a zip."""
    _serve_zip(creator, b"this is not a zip file")


PREPARATION_FAILURES = {
    "limit": _prepare_limit_failure,
    "client_error": _prepare_client_error,
    "download_size_exceeded": _prepare_size_exceeded,
    "runtime_error": _prepare_runtime_error,
    "unsafe_member": _prepare_unsafe_member,
    "not_a_zip": _prepare_not_a_zip,
}


class TestPreparationFailure:
    """Requirements 1.3, 1.7, 2.2: a failed source never creates a repository."""

    @pytest.mark.parametrize("provider", PROVIDERS)
    @pytest.mark.parametrize("failure", list(PREPARATION_FAILURES))
    def test_exits_1_and_calls_none_of_the_repository_steps(self, provider, failure):
        """The real preparation exits 1 and none of the five methods runs."""
        creator = _make_creator(provider)
        PREPARATION_FAILURES[failure](creator)
        parent = _attach_steps(creator)  # _download_and_extract stays real

        created_dirs = []
        real_mkdtemp = tempfile.mkdtemp

        def recording_mkdtemp(*args, **kwargs):
            path = real_mkdtemp(*args, **kwargs)
            created_dirs.append(path)
            return path

        with mock.patch.object(create_repo.tempfile, "mkdtemp", side_effect=recording_mkdtemp):
            with pytest.raises(SystemExit) as exc_info:
                creator.create_and_seed_repository()

        assert exc_info.value.code == 1
        for name in FORBIDDEN_AFTER_PREPARATION_FAILURE:
            getattr(parent, name).assert_not_called()
        assert parent.mock_calls == []
        assert len(created_dirs) == 1
        assert not Path(created_dirs[0]).exists()


class TestFailureAfterPreparation:
    """Requirements 1.4 to 1.6, 2.2: cleanup once the repository steps start."""

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_create_repository_failure_removes_dir_and_calls_no_handler(self, provider, extracted_dir):
        """No cleanup is offered when the repository was not created by this run."""
        creator = _make_creator(provider)
        parent = _attach_steps(creator, extracted_dir)
        parent._create_repository.side_effect = SystemExit(1)

        with pytest.raises(SystemExit) as exc_info:
            creator.create_and_seed_repository()

        assert exc_info.value.code == 1
        assert not Path(extracted_dir).exists()
        parent._handle_github_seeding_failure.assert_not_called()
        parent._delete_codecommit_repository.assert_not_called()
        parent._create_dev_test_branches.assert_not_called()
        parent._seed_repository.assert_not_called()

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_create_branches_failure_removes_dir_and_github_handler_runs_once(self, provider, extracted_dir):
        """The directory is removed. Only GitHub calls the cleanup handler, once."""
        creator = _make_creator(provider)
        parent = _attach_steps(creator, extracted_dir)
        parent._create_dev_test_branches.side_effect = SystemExit(1)

        with pytest.raises(SystemExit) as exc_info:
            creator.create_and_seed_repository()

        assert exc_info.value.code == 1
        assert not Path(extracted_dir).exists()
        parent._seed_repository.assert_not_called()
        parent._merge_dev_to_test.assert_not_called()
        expected_handler_calls = 1 if provider == "github" else 0
        assert parent._handle_github_seeding_failure.call_count == expected_handler_calls
        parent._delete_codecommit_repository.assert_not_called()

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_seed_failure_calls_github_handler_once(self, provider, extracted_dir):
        """A failed seed on GitHub goes through the handler once. CodeCommit has none."""
        creator = _make_creator(provider)
        parent = _attach_steps(creator, extracted_dir)
        parent._seed_repository.side_effect = SystemExit(1)

        with pytest.raises(SystemExit) as exc_info:
            creator.create_and_seed_repository()

        assert exc_info.value.code == 1
        assert not Path(extracted_dir).exists()
        parent._merge_dev_to_test.assert_not_called()
        expected_handler_calls = 1 if provider == "github" else 0
        assert parent._handle_github_seeding_failure.call_count == expected_handler_calls

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_keyboard_interrupt_removes_dir_propagates_and_calls_no_handler(self, provider, extracted_dir):
        """``KeyboardInterrupt`` offers no cleanup but the directory is still removed."""
        creator = _make_creator(provider)
        parent = _attach_steps(creator, extracted_dir)
        parent._create_dev_test_branches.side_effect = KeyboardInterrupt()

        with pytest.raises(KeyboardInterrupt):
            creator.create_and_seed_repository()

        assert not Path(extracted_dir).exists()
        parent._handle_github_seeding_failure.assert_not_called()
        parent._delete_codecommit_repository.assert_not_called()

    @pytest.mark.parametrize("provider", PROVIDERS)
    def test_directory_already_removed_by_seed_is_not_an_error(self, provider, extracted_dir):
        """``_seed_repository`` removes the directory itself. The final removal is a no-op."""
        import shutil

        creator = _make_creator(provider)
        parent = _attach_steps(creator, extracted_dir)
        parent._seed_repository.side_effect = lambda temp_dir: shutil.rmtree(temp_dir)

        creator.create_and_seed_repository()

        assert not Path(extracted_dir).exists()
        assert parent._seed_repository.call_args == call(extracted_dir)
        parent._merge_dev_to_test.assert_called_once_with()
