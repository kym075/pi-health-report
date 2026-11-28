#!/usr/bin/env python3
"""Generate an offline HTML health report from explicitly supplied CSV data."""

import argparse
import csv
from datetime import date, datetime, timezone
from html import escape
from itertools import groupby
import math
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

COLUMNS = ['timestamp', 'cpu_temp_c', 'memory_percent', 'disk_percent']
DIAGNOSTIC_COLUMNS = COLUMNS + ['throttled_flags', 'cpu_percent', 'boot_id']
BOOT_ID = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')
METRICS = [('CPU temperature', '°C', '#ea580c'), ('Memory usage', '%', '#2563eb'),
           ('Disk usage', '%', '#059669')]
FLAG_LABELS = ('Undervoltage', 'ARM frequency capped', 'Throttling', 'Soft temperature limit')
GAP_THRESHOLD_SECONDS = 450


def parse_diagnostics(fields):
    flags, cpu, boot = fields
    if flags and not re.fullmatch(r'0[xX][0-9a-fA-F]{1,8}', flags):
        raise ValueError('不正なスロットリング値')
    cpu = float(cpu) if cpu else None
    if cpu is not None and not 0 <= cpu <= 100:
        raise ValueError('CPU使用率範囲外')
    if boot and not BOOT_ID.fullmatch(boot):
        raise ValueError('不正な起動識別子')
    return int(flags, 16) if flags else None, cpu, boot.lower() or None


def read_csv(path, strict=False):
    """Validate rows without echoing source data; normalize and sort UTC times."""
    records, rejected = [], 0
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, None)
        if header not in (COLUMNS, DIAGNOSTIC_COLUMNS):
            raise ValueError('CSVヘッダーは既存4列または診断付き7列が必要です')
        for row in reader:
            try:
                if len(row) != len(header):
                    raise ValueError('列数がヘッダーと一致しません')
                timestamp = datetime.fromisoformat(row[0].replace('Z', '+00:00'))
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                timestamp = timestamp.astimezone(timezone.utc)
                values = tuple(float(value) for value in row[1:4])
                if not all(math.isfinite(value) for value in values):
                    raise ValueError('非有限数')
                if not -273.15 <= values[0] <= 1000:
                    raise ValueError('温度範囲外')
                if not all(0 <= value <= 100 for value in values[1:]):
                    raise ValueError('使用率範囲外')
                if header == DIAGNOSTIC_COLUMNS:
                    values += parse_diagnostics(row[4:])
            except (ValueError, OverflowError):
                rejected += 1
                if strict:
                    raise ValueError(f'行 {reader.line_num}: 不正なデータです') from None
                continue
            records.append((timestamp, *values))
    if not records:
        raise ValueError(f'有効なデータ行がありません (不正行: {rejected})')
    records.sort(key=lambda row: row[0])
    return records, rejected


def chart(records, index, label, unit, color, *, local_stamp):
    """Render a self-contained, accessible time-series SVG."""
    values = [row[index] for row in records if row[index] is not None]
    low, high = min(values), max(values)
    pad = max((high - low) * 0.1, 1)
    bottom, top = low - pad, high + pad
    start = records[0][0]
    duration = (records[-1][0] - start).total_seconds() or 1
    traces = []
    for present, run in groupby(records, key=lambda row: row[index] is not None):
        if not present:
            continue
        points = ' '.join(
            f'{65 + (row[0] - start).total_seconds() / duration * 800:.2f},'
            f'{220 - (row[index] - bottom) / (top - bottom) * 180:.2f}' for row in run
        )
        x, y = points.split(' ', 1)[0].split(',')
        if x == '65.00':
            x = '65'
        traces.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2"/>\n'
                      f'<circle cx="{x}" cy="{y}" r="3" fill="{color}"/>')
    ticks = ''.join(
        f'<text x="55" y="{224 - n * 90}" text-anchor="end">{bottom + n * (top - bottom) / 2:.1f}</text>'
        for n in range(3)
    )
    return f'''<section><h2>{label}</h2>
<p>Min {low:.2f}{unit} · Mean {sum(values) / len(values):.2f}{unit} · Max {high:.2f}{unit}</p>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 275" role="img" aria-label="{label} time series">
<title>{label} ({unit})</title><path d="M65 30V220H865" fill="none" stroke="#94a3b8"/>
{ticks}{''.join(traces)}
<text x="65" y="250">{escape(local_stamp(start))}</text>
<text x="865" y="270" text-anchor="end">{escape(local_stamp(records[-1][0]))}</text></svg></section>'''


def flag_names(bits, empty):
    return ', '.join(label for i, label in enumerate(FLAG_LABELS) if bits & (1 << i)) or empty


def interval_list(entries):
    # Bound the number of rendered details for large imported CSVs.
    items = ''.join(f'<li>{escape(entry)}</li>' for entry in entries[:20])
    if len(entries) > 20:
        items += f'<li>{len(entries) - 20:,} more</li>'
    return f'<ul>{items}</ul>' if items else ''


def diagnostics_summary(records, daily, local_stamp):
    extended = len(records[0]) == len(DIAGNOSTIC_COLUMNS)
    if not extended and not daily:
        return ''
    output = ['<section><h2>Diagnostics</h2>']
    if extended:
        latest = records[-1][4]
        current = 'Unavailable' if latest is None else flag_names(latest, 'None active')
        history = 'Unavailable' if latest is None else flag_names(latest >> 16, 'None set')
        output.append(f'<p>Latest sample — current flags: {current}<br>History flags: {history}</p>')
        baseline, new, reboots = [], [], []
        previous_boot = last_flags_at = None
        seen = 0
        comparable = False
        boot_samples = 0
        for instant, group in groupby(records, key=lambda row: row[0]):
            boots = {}
            for _, _, _, _, flags, _, boot in group:
                if boot is not None:
                    bits = boots.setdefault(boot, None)
                    if flags is not None:
                        boots[boot] = (bits or 0) | ((flags >> 16) & 0xf)
            if len(boots) != 1:
                continue
            boot, history_bits = next(iter(boots.items()))
            boot_samples += 1
            if previous_boot is not None and previous_boot[1] != boot:
                reboots.append(f'{local_stamp(previous_boot[0])} → {local_stamp(instant)}')
                last_flags_at = None
                seen = 0
            previous_boot = instant, boot
            if history_bits is None:
                continue
            newly_set = history_bits & ~seen
            if last_flags_at is None:
                if newly_set:
                    baseline.append(f'{local_stamp(instant)}: {flag_names(newly_set, "")}')
            else:
                comparable = True
                if newly_set:
                    new.append(f'{local_stamp(last_flags_at)} → {local_stamp(instant)}: '
                               f'{flag_names(newly_set, "")}')
            seen |= history_bits
            last_flags_at = instant
        new_status = f'{len(new):,}' if comparable else 'Not enough comparable samples'
        output.append(f'<p>New history flags: {new_status} (observation intervals, not incident counts)</p>')
        output.append(interval_list(new))
        output.append(f'<p>Already set at first observation: {len(baseline):,} (timing unknown)</p>')
        output.append(interval_list(baseline))
        boot_status = f'{len(reboots):,}' if boot_samples >= 2 else 'Not enough comparable samples'
        output.append(f'<p>Boot changes observed: {boot_status}</p>')
        output.append(interval_list(reboots))
    if daily:
        gaps = [f'{local_stamp(left[0])} → {local_stamp(right[0])}'
                for left, right in zip(records, records[1:])
                if (right[0] - left[0]).total_seconds() > GAP_THRESHOLD_SECONDS]
        gap_status = f'{len(gaps):,}' if len(records) >= 2 else 'Not enough samples'
        output.append(f'<p>Possible sampling gaps: {gap_status} (more than 7m 30s between recorded samples)</p>')
        output.append(interval_list(gaps))
    return ''.join(output) + '</section>'


def render(records, rejected=0, *, display_timezone='UTC', report_date=None):
    zone = timezone.utc if display_timezone == 'UTC' else ZoneInfo(display_timezone)
    # read_csv returns sorted UTC instants. Only labels and dates are local.
    def local_stamp(instant):
        return instant.astimezone(zone).isoformat()

    if report_date is not None and any(row[0].astimezone(zone).date() != report_date for row in records):
        raise ValueError('CSVに対象日付と異なる日の計測値が含まれています')
    heading = f'Report date: {report_date.isoformat()}' if report_date is not None else 'Offline CSV report'
    details = (f'{heading} · Time zone: {escape(display_timezone)}<br>'
               f'First measurement: {local_stamp(records[0][0])}<br>'
               f'Last measurement: {local_stamp(records[-1][0])}')
    charts = ''.join(chart(records, i, *metric, local_stamp=local_stamp) for i, metric in enumerate(METRICS, 1))
    if len(records[0]) == len(DIAGNOSTIC_COLUMNS) and any(row[5] is not None for row in records):
        charts += chart(records, 5, 'CPU usage', '%', '#7c3aed', local_stamp=local_stamp)
    summary = diagnostics_summary(records, report_date is not None, local_stamp)
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>Pi Health Report</title><style>
body{{font-family:system-ui,sans-serif;background:#f1f5f9;color:#172033;margin:0;padding:24px}}
main{{max-width:1000px;margin:auto}}h1{{letter-spacing:-.04em}}section{{background:white;border:1px solid #cbd5e1;border-radius:14px;padding:20px;margin:20px 0}}
svg{{display:block;width:100%;height:auto}}svg text{{font-size:12px;fill:#475569}}p,footer{{line-height:1.7}}h2{{font-size:20px}}
</style></head><body><main><h1>Pi Health Report</h1>
<p>{details}<br>Valid rows: {len(records):,} · Invalid rows: {rejected:,}</p>
{summary}{charts}<footer>Visualizes only the supplied CSV. No device collection or network requests.</footer>
</main></body></html>'''


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path, help='UTF-8 CSV file')
    parser.add_argument('-o', '--output', type=Path, default=Path('report.html'))
    parser.add_argument('--strict', action='store_true', help='Fail on the first invalid row')
    parser.add_argument('--timezone', default='UTC', help='Display time zone, e.g. Asia/Tokyo')
    parser.add_argument('--report-date', type=date.fromisoformat, help='Require every row to belong to this local date')
    args = parser.parse_args(argv)
    try:
        if (args.csv.resolve() == args.output.resolve()
                or (args.output.exists() and args.csv.samefile(args.output))):
            raise ValueError('入力と出力には異なるパスを指定してください')
        records, rejected = read_csv(args.csv, args.strict)
        args.output.write_text(render(records, rejected, display_timezone=args.timezone,
                                      report_date=args.report_date), encoding='utf-8')
        if rejected:
            print(f'警告: 不正行 {rejected} 行をスキップしました', file=sys.stderr)
    except (OSError, ValueError, csv.Error, UnicodeError, ZoneInfoNotFoundError) as error:
        print(f'エラー: {error}', file=sys.stderr)
        return 2
    print(f'HTML生成完了: {args.output} (有効行: {len(records):,})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
