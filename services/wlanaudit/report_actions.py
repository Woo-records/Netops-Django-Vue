"""Delete selected audit report files with an explicit directory boundary."""
from datetime import datetime
import os
from pathlib import Path
import re
import stat

from report_paths import parse_report_name


def _selected_names(directory_fd, body):
    if not isinstance(body, dict):
        raise ValueError('请求格式错误')
    scope = body.get('scope')
    if scope is None:
        names = body.get('files')
        if not isinstance(names, list) or not names:
            raise ValueError('请选择要删除的报告')
        if len(names) > 500:
            raise ValueError('单次最多删除 500 个报告文件')
        if any(parse_report_name(name) is None for name in names):
            raise ValueError('报告文件名非法')
        return list(dict.fromkeys(names))
    if scope == 'day':
        value, fmt, regex = str(body.get('date', '')), '%Y-%m-%d', r'[0-9]{4}-[0-9]{2}-[0-9]{2}'
    elif scope in ('month', 'before_month'):
        value, fmt, regex = str(body.get('month', '')), '%Y-%m', r'[0-9]{4}-[0-9]{2}'
    else:
        raise ValueError('删除范围非法')
    if not re.fullmatch(regex, value):
        raise ValueError('日期格式非法')
    try:
        datetime.strptime(value, fmt)
    except ValueError:
        raise ValueError('日期不存在') from None
    compact = value.replace('-', '')
    names = []
    for name in os.listdir(directory_fd):
        match = parse_report_name(name)
        if not match:
            continue
        date = match.group(1)
        if (scope == 'day' and date == compact
                or scope == 'month' and date[:6] == compact
                or scope == 'before_month' and date[:6] < compact):
            names.append(name)
    return sorted(names)


def delete_reports(directory, body):
    """Validate the whole request first, then return exact per-file outcomes."""
    root = Path(directory)
    if not root.is_absolute():
        raise ValueError('报告目录必须为绝对路径')
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, 'O_NOFOLLOW', 0)
    directory_fd = os.open(str(root), flags)
    try:
        names = _selected_names(directory_fd, body)
        deleted, missing, errors = [], [], []
        for name in names:
            try:
                info = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    errors.append({'file': name, 'msg': '不是普通报告文件，未删除'})
                    continue
                # A pinned directory + validated basename cannot traverse out of reports.
                os.unlink(name, dir_fd=directory_fd)
                deleted.append(name)
            except FileNotFoundError:
                missing.append(name)
            except OSError:
                errors.append({'file': name, 'msg': '文件删除失败，请检查报告目录权限'})
        return {'ok': True, 'deleted': deleted, 'missing': missing, 'errors': errors,
                'deleted_count': len(deleted), 'requested_count': len(names)}
    finally:
        os.close(directory_fd)
