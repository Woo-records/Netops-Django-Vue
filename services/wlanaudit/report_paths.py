"""Strict historical filename compatibility with a real directory boundary."""
from datetime import datetime
import os
from pathlib import Path
import re

FILE_RE = re.compile(r'report_([0-9]{8})_?([0-9]{6})\.(html|pdf|csv)\Z', re.ASCII)


def parse_report_name(name):
    match = FILE_RE.fullmatch(name) if isinstance(name, str) else None
    if not match:
        return None
    try:
        datetime.strptime(match.group(1) + match.group(2), '%Y%m%d%H%M%S')
    except ValueError:
        return None
    return match


def report_path(directory, name, must_exist=True):
    if parse_report_name(name) is None:
        raise ValueError('Invalid report name')
    root = Path(directory).resolve()
    path = root / name
    if path.is_symlink() or path.resolve().parent != root:
        raise ValueError('Report escapes report directory')
    if must_exist and not path.is_file():
        raise FileNotFoundError(name)
    return path


def open_report(directory, name):
    path = report_path(directory, name)
    fd = os.open(str(path), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    return os.fdopen(fd, 'rb')
