"""Persist unhandled-exception tracebacks to a file.

Tracebacks previously went only to stdout, which is lost the moment the
console window closes -- and unreadable by anyone not watching it live. This
keeps the last few runs' failures on disk so a 500 can be diagnosed after the
fact from its error_id.

Deliberately small: this is not the full logging migration, just the one part
that makes production failures recoverable.
"""

import logging
import os
from logging.handlers import RotatingFileHandler

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
LOG_PATH = os.path.join(LOG_DIR, 'errors.log')

_logger = None


def get_logger():
    """A logger writing to logs/errors.log, created once."""
    global _logger
    if _logger is not None:
        return _logger

    logger = logging.getLogger('zenith')
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            handler = RotatingFileHandler(
                LOG_PATH, maxBytes=512 * 1024, backupCount=3, encoding='utf-8'
            )
            handler.setFormatter(logging.Formatter(
                '%(asctime)s  %(levelname)-7s  %(message)s'
            ))
            logger.addHandler(handler)
        except OSError:
            # A read-only or missing directory must not break the request.
            logger.addHandler(logging.NullHandler())

    _logger = logger
    return logger
