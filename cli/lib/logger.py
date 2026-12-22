#!/usr/bin/env python3

VERSION = "v0.1.1/2026-12-22"
# Developed by Chad Kluck with AI assistance from Amazon Q Developer

"""
Logger functions for command line cli.

Logs are written to <repository root>/cli/logs/script-<name>.log by default,
regardless of the current directory. The repository root is the parent of the
cli/ directory that contains this file.

Usage Example:

from lib.logger import ScriptLogger, ConsoleAndLog

# Setup logger at the start of your script
ScriptLogger.setup('your-script-name')

# ConsoleAndLog can be used to display the SAME message to BOTH the console and log file
ConsoleAndLog.info("Starting process...")
try:
    # do something
    pass
except Exception as e:
    ConsoleAndLog.error("Process failed", e)
"""

import logging
import sys
from pathlib import Path
from typing import Optional, Callable, Union

# The repository root is the parent of the cli/ directory that holds this file
# (<root>/cli/lib/logger.py). This is the same anchor as Git.get_repo_root(),
# duplicated here because gitops.py imports Log from this module, so importing
# Git here would be circular. tests/test_logger_log_dir.py checks that the two
# stay equal.
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LOG_DIR = REPO_ROOT / "cli" / "logs"

class ScriptLogger:
    _instance = None
    _ERROR_MSG = "Logger not initialized. Call ScriptLogger.setup() first"
    
    def __init__(self):
        raise RuntimeError("Use ScriptLogger.setup() or ScriptLogger.get_logger()")
    
    @classmethod
    def setup(cls, script_name: str, log_dir: Optional[Union[str, Path]] = None) -> logging.Logger:
        """Initialize the logger for a specific script.

        The first call in a process creates the log directory, adds the file and
        console handlers, and fixes the log path. Later calls return the same
        logger and ignore their arguments. The directory never depends on the
        current working directory.

        Args:
            script_name (str): Name of the script (e.g., 'deploy', 'build'). The log
                file is named script-<script_name>.log.
            log_dir (str | Path, optional): Directory for the log file.
                None uses DEFAULT_LOG_DIR (<repository root>/cli/logs).
                An absolute path is used as given.
                A relative path is joined to the repository root (REPO_ROOT), not
                to the current directory. ~ and environment variables are not
                expanded. Defaults to None.

        Returns:
            logging.Logger: The configured logger instance.

        Raises:
            OSError: If the log directory cannot be created, for example
                PermissionError on a read-only checkout, or FileExistsError when
                a file exists at that path.

        Example:
            First call in a process, from any current directory:

            >>> logger = ScriptLogger.setup('deploy')
            >>> logger.handlers[0].baseFilename == str(DEFAULT_LOG_DIR / 'script-deploy.log')
            True
        """
        if cls._instance is None:
            if log_dir is None:
                log_path = DEFAULT_LOG_DIR
            else:
                log_path = Path(log_dir)
                if not log_path.is_absolute():
                    log_path = REPO_ROOT / log_path
            log_path.mkdir(parents=True, exist_ok=True)
            
            logger = logging.getLogger(script_name)
            logger.setLevel(logging.INFO)
            
            if not logger.handlers:
                cls._add_handlers(logger, log_path, script_name)
            
            cls._instance = logger
        
        return cls._instance
    
    @classmethod
    def _add_handlers(cls, logger: logging.Logger, log_path: Path, script_name: str) -> None:
        """Add file and console handlers to the logger"""
        # File handler with detailed formatting
        file_handler = logging.FileHandler(log_path / f"script-{script_name}.log")
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(
            logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        )
        logger.addHandler(file_handler)
        
        # Console handler with simplified formatting
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(logging.Formatter('%(message)s'))
        logger.addHandler(console_handler)
    
    @classmethod
    def get_logger(cls) -> Optional[logging.Logger]:
        """Get the configured logger instance"""
        return cls._instance

class Log:
    @classmethod
    def _get_file_only_logger(cls) -> logging.Logger:
        """Get a logger instance that only writes to file"""
        logger = ScriptLogger.get_logger()
        if not logger:
            raise RuntimeError(ScriptLogger._ERROR_MSG)
        
        # Create a new logger for file-only logging
        file_only_logger = logging.getLogger(f"{logger.name}_file_only")
        
        # If handlers already exist, return the logger
        if file_only_logger.handlers:
            return file_only_logger
            
        # Copy the file handler from the main logger
        for handler in logger.handlers:
            if isinstance(handler, logging.FileHandler):
                # Create a new file handler with the same configuration
                file_handler = logging.FileHandler(handler.baseFilename)
                file_handler.setLevel(handler.level)
                file_handler.setFormatter(handler.formatter)
                file_only_logger.addHandler(file_handler)
                break
        
        file_only_logger.setLevel(logging.INFO)
        return file_only_logger

    @classmethod
    def info(cls, message: str) -> None:
        """Log an info message to file only"""
        logger = cls._get_file_only_logger()
        logger.info(message)

    @classmethod
    def warning(cls, message: str, e: Optional[Exception] = None) -> None:
        """Log a warning message to file only"""
        logger = cls._get_file_only_logger()
        if e:
            logger.warning(f"{message} ERR: {str(e)}")
        else:
            logger.warning(message)

    @classmethod
    def error(cls, message: str, e: Optional[Exception] = None) -> None:
        """Log an error message to file only"""
        logger = cls._get_file_only_logger()
        if e:
            logger.error(f"{message} ERR: {str(e)}")
        else:
            logger.error(message)

class ConsoleAndLog:
    @staticmethod
    def _log_message(level_func: Callable, message: str, e: Optional[Exception] = None) -> None:
        """Generic logging function"""
        logger = ScriptLogger.get_logger()
        if not logger:
            raise RuntimeError(ScriptLogger._ERROR_MSG)
        
        if e:
            level_func(f"{message} ERR: {str(e)}")
        else:
            level_func(message)
    
    @classmethod
    def info(cls, message: str) -> None:
        """Log an info message"""
        logger = ScriptLogger.get_logger()
        if not logger:
            raise RuntimeError(ScriptLogger._ERROR_MSG)
        cls._log_message(logger.info, message)
    
    @classmethod
    def warning(cls, message: str, e: Optional[Exception] = None) -> None:
        """Log a warning message"""
        logger = ScriptLogger.get_logger()
        if not logger:
            raise RuntimeError(ScriptLogger._ERROR_MSG)
        cls._log_message(logger.warning, message, e)
    
    @classmethod
    def error(cls, message: str, e: Optional[Exception] = None) -> None:
        """Log an error message"""
        logger = ScriptLogger.get_logger()
        if not logger:
            raise RuntimeError(ScriptLogger._ERROR_MSG)
        cls._log_message(logger.error, message, e)

# Convenience functions
def log_info(message: str) -> None:
    """Convenience function for info logging"""
    ConsoleAndLog.info(message)

def log_warn(message: str, e: Optional[Exception] = None) -> None:
    """Convenience function for warning logging"""
    ConsoleAndLog.warning(message, e)

def log_error(message: str, e: Optional[Exception] = None) -> None:
    """Convenience function for error logging"""
    ConsoleAndLog.error(message, e)
