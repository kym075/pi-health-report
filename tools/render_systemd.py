#!/usr/bin/env python3
"""Render host-specific systemd units into ignored local-data; never install them."""

import argparse
import os
from pathlib import Path
import pwd
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def render_units(project, user):
    project = Path(project).resolve()
    if user == 'root' or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user):
        raise ValueError('root以外の有効な実行ユーザー名が必要です')
    if not re.fullmatch(r'/[A-Za-z0-9_./-]+', str(project)):
        raise ValueError('配置先は空白・%を含まないASCIIの絶対パスにしてください')
    if not (project / 'manage_pi_reports.py').is_file():
        raise ValueError('配置先に manage_pi_reports.py がありません')
    output = project / 'local-data' / 'systemd'
    for directory in (project / 'local-data', output):
        if directory.is_symlink():
            raise ValueError('生成先にシンボリックリンクは使用できません')
        directory.mkdir(mode=0o700, exist_ok=True)
    paths = []
    for name in ('pi-health-collect.service', 'pi-health-report.service', 'pi-health-collect.timer'):
        source = ROOT / 'systemd' / (name + '.in' if name.endswith('.service') else name)
        content = source.read_text(encoding='utf-8').replace('@RUN_USER@', user).replace('@PROJECT_DIR@', str(project))
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=output,
                                             prefix='.pi-health-unit-', suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            path = output / name
            os.replace(temporary, path)
            paths.append(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return paths


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-dir', type=Path, default=ROOT)
    parser.add_argument('--user', default=pwd.getpwuid(os.getuid()).pw_name)
    args = parser.parse_args(argv)
    try:
        paths = render_units(args.project_dir, args.user)
    except (OSError, ValueError) as error:
        print(f'ユニット生成エラー: {error}', file=sys.stderr)
        return 2
    for path in paths:
        print(f'生成: {path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
