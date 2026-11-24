#!/usr/bin/env python3
"""One-shot jobs for Pi host systemd timers; partition measurements by JST day."""

import argparse
from contextlib import contextmanager
import csv
from datetime import date, datetime, timedelta, timezone
import fcntl
import os
from pathlib import Path
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import collect_pi_metrics as collector
import pi_health_report as reporter


@contextmanager
def data_lock(root):
    """Serialize collector/report jobs, including manual manager invocations."""
    root = Path(root)
    for directory in (root, root / 'csv', root / 'reports'):
        if directory.is_symlink():
            raise ValueError(f'保存ディレクトリにシンボリックリンクは使用できません: {directory}')
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(root / '.pi-health.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield root


def utc_instant(now=None):
    instant = now if now is not None else datetime.now(timezone.utc)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError('日時にはタイムゾーンが必要です')
    return instant.astimezone(timezone.utc)


def collect_locked(root, instant, disk_path):
    day = instant.astimezone(ZoneInfo('Asia/Tokyo')).date()
    path = root / 'csv' / f'{day.isoformat()}.csv'
    collector.collect_once(path, disk_path, now=instant)
    print(f'計測保存: {path} (日付: Asia/Tokyo、CSV日時: UTC)')
    return path


def collect_daily(root, *, now=None, disk_path='/'):
    with data_lock(root) as root:
        return collect_locked(root, utc_instant(now), disk_path)


def generate_day(root, day):
    """Generate into the reports directory, then atomically replace on success.

    Caller must hold data_lock. Missing source files are intentionally skipped.
    """
    source = root / 'csv' / f'{day.isoformat()}.csv'
    output = root / 'reports' / f'{day.isoformat()}.html'
    if not source.exists():
        print(f'スキップ (CSVなし): {source}')
        return None
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, prefix='.pi-health-report-',
                                         suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
        status = reporter.main([str(source), '--strict', '--timezone', 'Asia/Tokyo',
                                '--report-date', day.isoformat(), '-o', str(temporary)])
        if status != 0:
            raise ValueError(f'{day}: HTML生成に失敗しました (終了コード {status})')
        with temporary.open('rb') as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f'日別HTML更新: {output}')
    return output


def refresh_locked(root, targets):
    failed = False
    for target in targets:
        try:
            generate_day(root, target)
        except (OSError, ValueError) as error:
            failed = True
            print(f'日別HTMLエラー ({target}): {error}', file=sys.stderr)
    return 2 if failed else 0


def update_reports(root, *, now=None, target_date=None):
    with data_lock(root) as root:
        day = utc_instant(now).astimezone(ZoneInfo('Asia/Tokyo')).date()
        targets = (target_date,) if target_date is not None else (day - timedelta(days=1), day)
        return refresh_locked(root, targets)


def save_report_hour(path, hour):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='ascii', dir=path.parent,
                                         prefix='.pi-health-state-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(hour + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run_tick(root, *, now=None, disk_path='/'):
    """Save first, then refresh on the first successful sample of each JST hour.

    One lock covers the whole sequence. A failed refresh leaves the hour pending
    so the next five-minute invocation can retry; reboot/delayed starts catch up.
    """
    with data_lock(root) as root:
        instant = utc_instant(now)
        local = instant.astimezone(ZoneInfo('Asia/Tokyo'))
        collect_locked(root, instant, disk_path)
        state = root / '.pi-health-report-hour'
        hour = local.strftime('%Y-%m-%dT%H:00%z')
        if state.exists() and state.read_text(encoding='ascii').strip() == hour:
            return 0
        day = local.date()
        status = refresh_locked(root, (day - timedelta(days=1), day))
        if status == 0:
            save_report_hour(state, hour)
        return status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path,
                        default=Path(__file__).resolve().parent / 'local-data')
    commands = parser.add_subparsers(dest='command', required=True)
    collect = commands.add_parser('collect', help='Collect one sample into its JST-day CSV')
    collect.add_argument('--disk-path', default='/')
    tick = commands.add_parser('tick', help='Save a sample, then refresh pending hourly HTML')
    tick.add_argument('--disk-path', default='/')
    report = commands.add_parser('report', help='Refresh yesterday and today, preserving other dates')
    report.add_argument('--date', type=date.fromisoformat, help='Regenerate only this JST day instead')
    args = parser.parse_args(argv)
    try:
        if args.command == 'tick':
            return run_tick(args.data_dir, disk_path=args.disk_path)
        if args.command == 'collect':
            collect_daily(args.data_dir, disk_path=args.disk_path)
            return 0
        return update_reports(args.data_dir, target_date=args.date)
    except (OSError, ValueError, csv.Error, ZoneInfoNotFoundError) as error:
        print(f'日別処理エラー: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
