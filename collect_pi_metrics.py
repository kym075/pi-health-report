#!/usr/bin/env python3
"""Collect one Raspberry Pi host measurement into a report-compatible CSV."""

import argparse
import csv
from datetime import datetime, timezone
import io
import os
import shutil
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from pi_health_report import BOOT_ID, COLUMNS, DIAGNOSTIC_COLUMNS


def read_cpu_temperature(path=Path('/sys/class/thermal/thermal_zone0/temp')):
    """Read Linux thermal-zone millidegrees, not a container fallback value."""
    try:
        millidegrees = int(path.read_text(encoding='ascii').strip())
        if not -273150 <= millidegrees <= 1000000:
            raise ValueError('センサー値が許容範囲外です')
        return millidegrees / 1000
    except (OSError, ValueError, UnicodeError) as error:
        raise ValueError(f'CPU温度を取得できません ({path}): {error}') from None


def read_memory_percent(path=Path('/proc/meminfo')):
    """Use (MemTotal - MemAvailable) / MemTotal, including reclaimable RAM."""
    try:
        fields = {}
        for line in path.read_text(encoding='ascii').splitlines():
            parts = line.split()
            if not parts or parts[0] not in ('MemTotal:', 'MemAvailable:'):
                continue
            if len(parts) != 3 or parts[2] != 'kB' or parts[0] in fields:
                raise ValueError('MemTotal/MemAvailable の形式が不正です')
            fields[parts[0]] = int(parts[1])
        if not {'MemTotal:', 'MemAvailable:'} <= fields.keys():
            raise ValueError('MemTotal または MemAvailable がありません')
        total, available = fields['MemTotal:'], fields['MemAvailable:']
        if total <= 0 or not 0 <= available <= total:
            raise ValueError('MemTotal/MemAvailable の値が不正です')
        return (total - available) / total * 100
    except (OSError, ValueError, UnicodeError) as error:
        raise ValueError(f'メモリ使用率を取得できません ({path}): {error}') from None


def read_disk_percent(path='/'):
    """Report used / total; the path defaults to the Pi host root filesystem."""
    try:
        usage = shutil.disk_usage(path)
        if usage.total <= 0 or not 0 <= usage.used <= usage.total:
            raise ValueError('容量の値が不正です')
        return usage.used / usage.total * 100
    except (OSError, ValueError) as error:
        raise ValueError(f'ディスク使用率を取得できません ({path}): {error}') from None


def read_throttled_flags():
    """Read optional firmware flags without elevating privileges."""
    try:
        result = subprocess.run(['vcgencmd', 'get_throttled'], capture_output=True,
                                encoding='ascii', check=True, timeout=2)
        match = re.fullmatch(r'throttled=(0[xX][0-9a-fA-F]{1,8})', result.stdout.strip())
        return int(match[1], 16) if match else None
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None


def read_cpu_counters(path):
    with path.open(encoding='ascii') as stream:
        fields = stream.readline().split()
    if len(fields) < 9 or fields[0] != 'cpu':
        raise ValueError('不正なCPUカウンター')
    # guest and guest_nice are already included in user and nice.
    values = tuple(int(field) for field in fields[1:9])
    if min(values) < 0:
        raise ValueError('負のCPUカウンター')
    return values


def read_cpu_percent(path=Path('/proc/stat')):
    try:
        before = read_cpu_counters(path)
        time.sleep(1)
        after = read_cpu_counters(path)
        delta = [end - start for start, end in zip(before, after)]
        total = sum(delta)
        if total <= 0 or min(delta) < 0:
            return None
        return (total - delta[3] - delta[4]) / total * 100
    except (OSError, ValueError):
        return None


def read_boot_id(path=Path('/proc/sys/kernel/random/boot_id')):
    try:
        value = path.read_text(encoding='ascii').strip()
        return value.lower() if BOOT_ID.fullmatch(value) else None
    except (OSError, UnicodeError):
        return None


def read_diagnostics():
    flags = read_throttled_flags()
    cpu = read_cpu_percent()
    return (hex(flags) if flags is not None else '',
            f'{cpu:.2f}' if cpu is not None else '', read_boot_id() or '')


def collect_once(path, disk_path='/', now=None):
    """Atomically append one measurement with a caller-shared UTC timestamp."""
    path = Path(path)
    instant = now if now is not None else datetime.now(timezone.utc)
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError('収集日時にはタイムゾーンが必要です')
    instant = instant.astimezone(timezone.utc)
    temporary = None
    try:
        if path.is_symlink():
            raise ValueError('CSVの出力先にシンボリックリンクは使用できません')
        existing = path.read_bytes() if path.exists() else b''
        payload = io.StringIO(newline='')
        writer = csv.writer(payload)
        if existing:
            reader = csv.reader(io.StringIO(existing.decode('utf-8-sig'), newline=''), strict=True)
            header = next(reader, None)
            if header not in (COLUMNS, DIAGNOSTIC_COLUMNS):
                raise ValueError('CSVヘッダー不一致: 既存4列または診断付き7列が必要です')
            if header == COLUMNS:
                writer.writerow(DIAGNOSTIC_COLUMNS)
                try:
                    for old in reader:
                        if len(old) != len(COLUMNS):
                            raise ValueError('列数が不正です')
                        writer.writerow([*old, '', '', ''])
                except (ValueError, csv.Error) as error:
                    raise ValueError(f'旧CSVの移行を中止しました (行 {reader.line_num}): {error}。'
                                     '元のCSVは変更していません。READMEの「旧CSVが壊れている場合」を参照してください。') from None
                existing = b''
        else:
            writer.writerow(DIAGNOSTIC_COLUMNS)
        values = [read_cpu_temperature(), read_memory_percent(), read_disk_percent(disk_path)]
        row = [instant.strftime('%Y-%m-%dT%H:%M:%SZ'),
               *(f'{value:.2f}' for value in values), *read_diagnostics()]
        writer.writerow(row)
        with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent,
                                         prefix='.pi-health-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(existing)
            if existing and not existing.endswith((b'\n', b'\r')):
                stream.write(b'\n')
            stream.write(payload.getvalue().encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path, help='Private destination CSV')
    parser.add_argument('--disk-path', default='/', help='Host filesystem path (default: /)')
    args = parser.parse_args(argv)
    try:
        collect_once(args.csv, args.disk_path)
    except (OSError, ValueError, UnicodeError, csv.Error) as error:
        print(f'収集エラー: {error}', file=sys.stderr)
        return 2
    print(f'1行記録しました: {args.csv}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
