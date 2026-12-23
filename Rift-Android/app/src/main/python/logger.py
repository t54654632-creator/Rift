"""Централизованное логирование Rift с ротацией файлов (RotatingFileHandler)."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler

import config

_CONFIGURED = False


def setup_logging(logs_dir: str | None = None) -> logging.Logger:
    global _CONFIGURED
    root_logger = logging.getLogger("rift")
    if _CONFIGURED and root_logger.handlers:
        return root_logger

    target_dir = logs_dir or config.LOGS_DIR
    root_logger.setLevel(logging.DEBUG)
    root_logger.propagate = False

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    try:
        os.makedirs(target_dir, exist_ok=True)
        log_file = os.path.join(target_dir, "rift.log")
        fh = RotatingFileHandler(
            log_file,
            maxBytes=3 * 1024 * 1024,  # 3 МБ на файл
            backupCount=3,             # до 3 ротаций (~12 МБ максимум)
            encoding="utf-8",
        )
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(fmt)
        root_logger.addHandler(fh)
    except OSError:
        pass

    # В PyInstaller --windowed sys.stderr может быть None — не падаем при старте!
    if sys.stderr is not None:
        ch = logging.StreamHandler(sys.stderr)
        ch.setLevel(logging.INFO)
        ch.setFormatter(fmt)
        root_logger.addHandler(ch)

    _CONFIGURED = True
    return root_logger


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(f"rift.{name}")
