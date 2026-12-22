"""Tests for the log directory resolution in cli/lib/logger.py.

Covers where ScriptLogger.setup() writes the log file for the default, absolute,
and relative log_dir cases, regardless of the current directory, and that the
file-only logger follows the main logger. No AWS, network, or git commands are
used.

Requirements: 1.1, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 4.1, 4.2, 4.3, 4.4
"""

import ast
import logging
import shutil
import uuid
from pathlib import Path

import pytest

from lib.gitops import Git
from lib.logger import DEFAULT_LOG_DIR, REPO_ROOT, Log, ScriptLogger


class _LoggerTracker:
    """Record the script names and directories a test creates for teardown."""

    def __init__(self):
        """Start with no recorded names or directories."""
        self.names = []
        self.dirs = []

    def new_name(self, label: str) -> str:
        """Return a unique script name and record it for cleanup.

        Args:
            label: Short text that says which test asked for the name.

        Returns:
            A name of the form test-logdir-<label>-<8 hex characters>.
        """
        name = f"test-logdir-{label}-{uuid.uuid4().hex[:8]}"
        self.names.append(name)
        return name

    def register_dir(self, path) -> None:
        """Record a directory to remove during teardown.

        Args:
            path: Directory to delete with its contents when the test ends.
        """
        self.dirs.append(Path(path))


@pytest.fixture
def fresh_logger():
    """Give a test an uninitialized ScriptLogger and clean up after it.

    Yields an object with new_name(label), which returns a unique script name,
    and register_dir(path), which records a directory to remove. Teardown
    removes and closes the handlers on <name> and <name>_file_only, deletes
    <repository root>/cli/logs/script-<name>.log, removes every registered
    directory, and restores ScriptLogger._instance.
    """
    saved_instance = ScriptLogger._instance
    ScriptLogger._instance = None
    tracker = _LoggerTracker()
    try:
        yield tracker
    finally:
        for name in tracker.names:
            for logger_name in (name, f"{name}_file_only"):
                logger = logging.getLogger(logger_name)
                # Remove the handler, then close it, so the file can be deleted on Windows
                for handler in list(logger.handlers):
                    logger.removeHandler(handler)
                    handler.close()
            (DEFAULT_LOG_DIR / f"script-{name}.log").unlink(missing_ok=True)
        for directory in tracker.dirs:
            shutil.rmtree(directory, ignore_errors=True)
        ScriptLogger._instance = saved_instance


def _file_handler(logger: logging.Logger) -> logging.FileHandler:
    """Return the first FileHandler on a logger.

    Args:
        logger: Logger whose handlers are searched.

    Returns:
        The first logging.FileHandler in logger.handlers.

    Raises:
        StopIteration: If the logger has no FileHandler.
    """
    return next(h for h in logger.handlers if isinstance(h, logging.FileHandler))


def test_default_dir_from_cli_directory(fresh_logger, monkeypatch):
    """Check that setup() from cli/ logs to the default directory and creates no cli/cli/logs."""
    name = fresh_logger.new_name("from-cli")
    monkeypatch.chdir(REPO_ROOT / "cli")

    logger = ScriptLogger.setup(name)

    log_file = DEFAULT_LOG_DIR / f"script-{name}.log"
    assert Path(_file_handler(logger).baseFilename) == log_file
    assert log_file.exists()
    stray_dir = REPO_ROOT / "cli" / "cli" / "logs"
    assert not stray_dir.exists(), f"Stray log directory was created: {stray_dir}"


def test_default_dir_from_outside_repository(fresh_logger, monkeypatch, tmp_path):
    """Check that setup() from outside the repository logs to the default directory and leaves the current directory empty."""
    name = fresh_logger.new_name("outside")
    assert REPO_ROOT not in tmp_path.resolve().parents
    monkeypatch.chdir(tmp_path)

    logger = ScriptLogger.setup(name)

    assert Path(_file_handler(logger).baseFilename) == DEFAULT_LOG_DIR / f"script-{name}.log"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("as_type", [str, Path], ids=["str", "Path"])
def test_absolute_log_dir_used_as_given(fresh_logger, tmp_path, as_type):
    """Check that an absolute log_dir, as str or Path, is used as given."""
    name = fresh_logger.new_name("absolute")
    abs_dir = tmp_path / "abs-logs"

    logger = ScriptLogger.setup(name, as_type(abs_dir))

    assert Path(_file_handler(logger).baseFilename) == abs_dir / f"script-{name}.log"
    assert not (DEFAULT_LOG_DIR / f"script-{name}.log").exists()


def test_relative_log_dir_resolves_under_repo_root(fresh_logger, monkeypatch, tmp_path):
    """Check that a relative log_dir resolves under the repository root, not the current directory."""
    name = fresh_logger.new_name("relative")
    relative = f"cli/logs/test-relative-{uuid.uuid4().hex[:8]}"
    fresh_logger.register_dir(REPO_ROOT / relative)
    monkeypatch.chdir(tmp_path)

    logger = ScriptLogger.setup(name, relative)

    assert Path(_file_handler(logger).baseFilename) == REPO_ROOT / relative / f"script-{name}.log"
    assert list(tmp_path.iterdir()) == []


def test_file_only_log_uses_main_log_file(fresh_logger, tmp_path):
    """Check that Log.info writes to the same file as the main logger."""
    name = fresh_logger.new_name("file-only")
    marker = f"marker-{uuid.uuid4().hex}"

    main_logger = ScriptLogger.setup(name, tmp_path)
    Log.info(marker)

    file_only_logger = logging.getLogger(f"{name}_file_only")
    file_handlers = [h for h in file_only_logger.handlers if isinstance(h, logging.FileHandler)]
    main_file = _file_handler(main_logger).baseFilename
    assert len(file_handlers) == 1
    assert file_handlers[0].baseFilename == main_file
    assert marker in Path(main_file).read_text(encoding="utf-8")


def test_default_dir_matches_git_repo_root():
    """Check that DEFAULT_LOG_DIR equals the Git repository root plus cli/logs."""
    assert DEFAULT_LOG_DIR == Git.get_repo_root() / "cli" / "logs"
    assert (REPO_ROOT / "cli" / "lib" / "logger.py").is_file()


def test_logger_imports_only_standard_library():
    """Check that logger.py imports only logging, sys, pathlib, and typing, so it cannot import gitops."""
    source = (REPO_ROOT / "cli" / "lib" / "logger.py").read_text(encoding="utf-8")
    imported = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "logger.py must not use relative imports"
            imported.add((node.module or "").split(".")[0])
    assert imported <= {"logging", "sys", "pathlib", "typing"}
