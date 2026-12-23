"""Tests for the source zip limit check in create_repo.py.

Covers ``RepositoryCreator._check_zip_limits`` (entry count, declared member
size, and running total, all read from the central directory) and
``RepositoryCreator._source_download_cap``. Also pins the zipfile behavior the
declared-size check relies on: a central directory size patched below the real
size makes ``read()`` fail, and one patched above it reads only the real data.

Zips are built in memory with small limits. No AWS, network, or git access.
"""
import io
import os
import struct
import sys
import warnings
import zipfile
from types import SimpleNamespace
from unittest import mock
from unittest.mock import MagicMock

import pytest
from hypothesis import given, settings, strategies as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'cli'))
import create_repo  # noqa: E402
from create_repo import (  # noqa: E402
    RepositoryCreator,
    ZipLimitExceededError,
    DEFAULT_SOURCE_LIMITS,
    SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES,
)
from tests.s3_fakes import get_object_serving_bytes  # noqa: E402

HUGE = 10 ** 9


def make_creator(max_members=HUGE, max_member_bytes=HUGE, max_total_bytes=HUGE):
    """Build a creator without ``__init__`` and give it explicit limits."""
    creator = RepositoryCreator.__new__(RepositoryCreator)
    creator.source_limits = {
        'max_members': max_members,
        'max_member_bytes': max_member_bytes,
        'max_total_bytes': max_total_bytes,
    }
    return creator


def fake_zip(sizes, names=None):
    """Return a stand-in for an open zip whose ``filelist`` has the given sizes."""
    entries = []
    for index, size in enumerate(sizes):
        name = names[index] if names else f"f{index}.txt"
        info = zipfile.ZipInfo(name)
        info.file_size = size
        entries.append(info)
    return SimpleNamespace(filelist=entries)


def build_zip(entries, compression=zipfile.ZIP_STORED):
    """Build an in-memory zip from ``(name, data)`` pairs and return the bytes."""
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        # Two entries with the same name make zipfile warn "Duplicate name"
        warnings.filterwarnings("ignore", message="Duplicate name")
        with zipfile.ZipFile(buffer, 'w', compression) as zip_file:
            for name, data in entries:
                zip_file.writestr(name, data)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# At the limit passes, one over fails (3.6, 3.7, 3.8)
# ---------------------------------------------------------------------------

LIMIT_CASES = [
    pytest.param(
        {'max_members': 3},
        [0, 0, 0],
        [0, 0, 0, 0],
        "zip has 4 entries; the limit is 3 (repositories.source_limits.max_members)",
        id="max_members",
    ),
    pytest.param(
        {'max_member_bytes': 10},
        [10],
        [11],
        "zip member 'f0.txt' is 11 bytes; the limit is 10 "
        "(repositories.source_limits.max_member_bytes)",
        id="max_member_bytes",
    ),
    pytest.param(
        {'max_total_bytes': 20},
        [10, 10],
        [10, 11],
        "zip entries total at least 21 bytes; the limit is 20 "
        "(repositories.source_limits.max_total_bytes)",
        id="max_total_bytes",
    ),
]


class TestLimitBoundaries:
    @pytest.mark.parametrize("limits, at_limit, over_limit, message", LIMIT_CASES)
    def test_value_equal_to_limit_passes(self, limits, at_limit, over_limit, message):
        creator = make_creator(**limits)
        creator._check_zip_limits(fake_zip(at_limit))

    @pytest.mark.parametrize("limits, at_limit, over_limit, message", LIMIT_CASES)
    def test_value_over_limit_raises_with_message(self, limits, at_limit, over_limit, message):
        creator = make_creator(**limits)
        with pytest.raises(ZipLimitExceededError) as exc_info:
            creator._check_zip_limits(fake_zip(over_limit))
        assert str(exc_info.value) == message

    def test_real_zip_at_and_over_member_limit(self):
        creator = make_creator(max_member_bytes=10)
        with zipfile.ZipFile(io.BytesIO(build_zip([("a.txt", b"x" * 10)]))) as zip_ref:
            creator._check_zip_limits(zip_ref)
        with zipfile.ZipFile(io.BytesIO(build_zip([("a.txt", b"x" * 11)]))) as zip_ref:
            with pytest.raises(ZipLimitExceededError):
                creator._check_zip_limits(zip_ref)


# ---------------------------------------------------------------------------
# What counts as an entry (3.5)
# ---------------------------------------------------------------------------

class TestEntriesCounted:
    def test_directory_entries_count_toward_max_members(self):
        creator = make_creator(max_members=3)
        data = build_zip([("src/", b""), ("src/sub/", b""), ("src/a.txt", b"a")])
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            creator._check_zip_limits(zip_ref)

        data = build_zip([("src/", b""), ("src/sub/", b""), ("docs/", b""), ("src/a.txt", b"a")])
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            with pytest.raises(ZipLimitExceededError, match="4 entries"):
                creator._check_zip_limits(zip_ref)

    def test_duplicate_names_count_twice(self):
        creator = make_creator(max_members=2)
        data = build_zip([("a.txt", b"1"), ("a.txt", b"2")])
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            assert len(zip_ref.filelist) == 2
            creator._check_zip_limits(zip_ref)

        data = build_zip([("a.txt", b"1"), ("a.txt", b"2"), ("a.txt", b"3")])
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            with pytest.raises(ZipLimitExceededError, match="3 entries"):
                creator._check_zip_limits(zip_ref)

    def test_github_style_root_entry_counts(self):
        creator = make_creator(max_members=2)
        data = build_zip([("repo-main/", b""), ("repo-main/a.txt", b"a"), ("repo-main/b.txt", b"b")])
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            with pytest.raises(ZipLimitExceededError, match="3 entries"):
                creator._check_zip_limits(zip_ref)

        data = build_zip([("repo-main/", b""), ("repo-main/a.txt", b"a")])
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            creator._check_zip_limits(zip_ref)


# ---------------------------------------------------------------------------
# Order of checks (3.6)
# ---------------------------------------------------------------------------

class TestFirstViolation:
    def test_count_is_reported_before_member_size(self):
        creator = make_creator(max_members=3, max_member_bytes=10, max_total_bytes=20)
        with pytest.raises(ZipLimitExceededError, match="max_members"):
            creator._check_zip_limits(fake_zip([50, 50, 50, 50]))

    def test_member_is_reported_before_total_for_the_same_entry(self):
        creator = make_creator(max_member_bytes=10, max_total_bytes=5)
        with pytest.raises(ZipLimitExceededError, match="max_member_bytes"):
            creator._check_zip_limits(fake_zip([11]))

    def test_total_is_reported_when_no_member_is_over(self):
        creator = make_creator(max_member_bytes=10, max_total_bytes=15)
        with pytest.raises(ZipLimitExceededError, match="max_total_bytes"):
            creator._check_zip_limits(fake_zip([10, 6]))

    def test_entries_are_checked_in_filelist_order(self):
        # The second entry crosses the total before the third is over the member limit
        creator = make_creator(max_member_bytes=10, max_total_bytes=15)
        with pytest.raises(ZipLimitExceededError, match="max_total_bytes"):
            creator._check_zip_limits(fake_zip([10, 6, 11]))


# ---------------------------------------------------------------------------
# Escaping (3.8)
# ---------------------------------------------------------------------------

class TestMemberNameEscaping:
    def test_control_characters_in_member_name_are_escaped(self):
        creator = make_creator(max_member_bytes=10)
        name = "big\x1b[31m.bin"
        with pytest.raises(ZipLimitExceededError) as exc_info:
            creator._check_zip_limits(fake_zip([11], names=[name]))
        message = str(exc_info.value)
        assert "\\x1b" in message
        assert "\x1b" not in message


# ---------------------------------------------------------------------------
# Download cap (4.6)
# ---------------------------------------------------------------------------

class TestSourceDownloadCap:
    def test_default_limits_give_278921216(self):
        creator = RepositoryCreator.__new__(RepositoryCreator)
        creator.source_limits = dict(DEFAULT_SOURCE_LIMITS)
        assert creator._source_download_cap() == 278_921_216

    def test_class_level_default_is_used_without_init(self):
        creator = RepositoryCreator.__new__(RepositoryCreator)
        assert creator._source_download_cap() == 278_921_216

    def test_cap_follows_max_total_bytes_override(self):
        creator = make_creator(max_total_bytes=1000)
        assert creator._source_download_cap() == 1000 + SOURCE_ZIP_DOWNLOAD_MARGIN_BYTES


# ---------------------------------------------------------------------------
# Declared size pin (11.4)
# ---------------------------------------------------------------------------

REAL_DATA = b"\x00" * (256 * 1024)
UNCOMPRESSED_SIZE_OFFSET = 24  # within the PK\x01\x02 central directory header


def zip_with_patched_declared_size(declared_size):
    """Build a deflated one-member zip and patch its central directory size."""
    raw = bytearray(build_zip([("zeros.bin", REAL_DATA)], compression=zipfile.ZIP_DEFLATED))
    header_start = raw.rfind(b"PK\x01\x02")
    assert header_start != -1
    offset = header_start + UNCOMPRESSED_SIZE_OFFSET
    raw[offset:offset + 4] = struct.pack("<I", declared_size)
    return bytes(raw)


class TestDeclaredSizePin:
    def test_unpatched_zip_declares_real_size(self):
        data = zip_with_patched_declared_size(len(REAL_DATA))
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            assert zip_ref.filelist[0].file_size == len(REAL_DATA)
            assert zip_ref.read("zeros.bin") == REAL_DATA

    def test_declared_size_below_real_size_fails_on_read(self):
        data = zip_with_patched_declared_size(100)
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            assert zip_ref.filelist[0].file_size == 100
            with pytest.raises(zipfile.BadZipFile):
                zip_ref.read("zeros.bin")

    def test_declared_size_above_real_size_reads_only_real_data(self):
        data = zip_with_patched_declared_size(1024 * 1024)
        with zipfile.ZipFile(io.BytesIO(data)) as zip_ref:
            assert zip_ref.filelist[0].file_size == 1024 * 1024
            assert zip_ref.read("zeros.bin") == REAL_DATA


# ---------------------------------------------------------------------------
# Property test (11.5)
# ---------------------------------------------------------------------------

class TestCheckZipLimitsProperty:
    @settings(max_examples=200, deadline=None)
    @given(
        sizes=st.lists(st.integers(0, 64), max_size=30),
        max_members=st.integers(1, 200),
        max_member_bytes=st.integers(1, 200),
        max_total_bytes=st.integers(1, 200),
    )
    def test_passes_exactly_when_count_largest_and_sum_are_within_limits(
            self, sizes, max_members, max_member_bytes, max_total_bytes):
        """**Validates: Requirements 3.3, 3.5, 3.6, 3.7, 11.5**"""
        creator = make_creator(max_members, max_member_bytes, max_total_bytes)
        within_limits = (
            len(sizes) <= max_members
            and max(sizes, default=0) <= max_member_bytes
            and sum(sizes) <= max_total_bytes
        )
        if within_limits:
            creator._check_zip_limits(fake_zip(sizes))
        else:
            with pytest.raises(ZipLimitExceededError):
                creator._check_zip_limits(fake_zip(sizes))


# ---------------------------------------------------------------------------
# Limit failures through the download and extraction step (3.9, 3.10, 8.3)
# ---------------------------------------------------------------------------

SOURCE_LOCATION = "s3://secret-starters-bucket/private/path/app.zip"
SOURCE_HINTS = ("secret-starters-bucket", "private/path", "app.zip")


class Reported:
    """Collects what the step prints with ``Colorize.error`` and logs with ``Log.error``."""

    def __init__(self, error_lines, log_error):
        self._error_lines = error_lines
        self._log_error = log_error

    @property
    def console(self):
        """list: The ``Colorize.error`` lines, in call order."""
        return [call.args[0] for call in self._error_lines.call_args_list]

    @property
    def logged(self):
        """list: The ``Log.error`` lines, in call order."""
        return [call.args[0] for call in self._log_error.call_args_list]


@pytest.fixture
def reported():
    """Patch output so error lines are plain text and can be read back.

    Yields:
        Reported: Console and log error lines captured while the test runs.
    """
    with mock.patch.object(create_repo.click, "echo"), \
            mock.patch.object(create_repo.Colorize, "error",
                              side_effect=lambda text: text) as error_lines, \
            mock.patch.object(create_repo.Colorize, "output_with_value",
                              side_effect=lambda text, value: f"{text} {value}"), \
            mock.patch.object(create_repo, "Log") as log:
        yield Reported(error_lines, log.error)


def make_s3_creator(zip_bytes, **limits):
    """Build a creator that downloads ``zip_bytes`` from a fake S3 client.

    Args:
        zip_bytes (bytes): Zip served by ``get_object``.
        **limits: Overrides for the three source limits.

    Returns:
        RepositoryCreator: A creator with ``_delete_codecommit_repository`` mocked.
    """
    creator = make_creator(**limits)
    creator.provider = 'codecommit'
    creator.source = SOURCE_LOCATION
    creator.source_type = 's3'
    creator.s3_client = MagicMock()
    creator.s3_client.get_object.side_effect = get_object_serving_bytes(zip_bytes)
    creator.s3_client_anonymous = MagicMock()
    creator.is_bucket_public = MagicMock(return_value=False)
    creator._delete_codecommit_repository = MagicMock()
    return creator


FAILURE_CASES = [
    pytest.param(
        {'max_members': 2},
        [("a.txt", b""), ("b.txt", b""), ("c.txt", b"")],
        "zip has 3 entries; the limit is 2 (repositories.source_limits.max_members)",
        id="max_members",
    ),
    pytest.param(
        {'max_member_bytes': 10},
        [("a.txt", b"x" * 11)],
        "zip member 'a.txt' is 11 bytes; the limit is 10 "
        "(repositories.source_limits.max_member_bytes)",
        id="max_member_bytes",
    ),
    pytest.param(
        {'max_total_bytes': 15},
        [("a.txt", b"x" * 10), ("b.txt", b"y" * 6)],
        "zip entries total at least 16 bytes; the limit is 15 "
        "(repositories.source_limits.max_total_bytes)",
        id="max_total_bytes",
    ),
]


class TestLimitFailureThroughExtractionStep:
    @pytest.mark.parametrize("limits, entries, message", FAILURE_CASES)
    def test_exits_1_with_exact_console_and_log_lines(
            self, tmp_path, reported, limits, entries, message):
        creator = make_s3_creator(build_zip(entries), **limits)

        with pytest.raises(SystemExit) as exc_info:
            creator._download_and_extract_into(str(tmp_path))

        assert exc_info.value.code == 1
        assert reported.console == [
            f"Source zip exceeds a limit: {message}. No repository was created."]
        assert reported.logged == [f"Source zip exceeds a limit: {message}"]
        creator._delete_codecommit_repository.assert_not_called()

    @pytest.mark.parametrize("limits, entries, message", FAILURE_CASES)
    def test_directory_holds_only_source_zip_after_failure(
            self, tmp_path, reported, limits, entries, message):
        creator = make_s3_creator(build_zip(entries), **limits)

        with pytest.raises(SystemExit):
            creator._download_and_extract_into(str(tmp_path))

        assert os.listdir(tmp_path) == ['source.zip']

    @pytest.mark.parametrize("limits, entries, message", FAILURE_CASES)
    def test_messages_never_contain_the_source_location(
            self, tmp_path, reported, limits, entries, message):
        creator = make_s3_creator(build_zip(entries), **limits)

        with pytest.raises(SystemExit):
            creator._download_and_extract_into(str(tmp_path))

        for line in reported.console + reported.logged:
            for hint in SOURCE_HINTS:
                assert hint not in line

    def test_directory_is_removed_through_download_and_extract(self, tmp_path, reported):
        work_dir = tmp_path / "work"
        work_dir.mkdir()
        creator = make_s3_creator(build_zip([("a.txt", b"x" * 11)]), max_member_bytes=10)

        with mock.patch.object(create_repo.tempfile, "mkdtemp", return_value=str(work_dir)):
            with pytest.raises(SystemExit) as exc_info:
                creator._download_and_extract()

        assert exc_info.value.code == 1
        assert not work_dir.exists()
        creator._delete_codecommit_repository.assert_not_called()

    def test_zip_within_limits_is_extracted(self, tmp_path, reported):
        creator = make_s3_creator(
            build_zip([("a.txt", b"x" * 10)]), max_members=1, max_member_bytes=10, max_total_bytes=10)

        creator._download_and_extract_into(str(tmp_path))

        assert (tmp_path / "a.txt").read_bytes() == b"x" * 10
        assert reported.console == []
