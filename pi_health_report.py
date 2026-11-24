#!/usr/bin/env python3
"""Generate an offline HTML health report from explicitly supplied CSV data."""

import argparse
import csv
from datetime import date, datetime, timezone
from html import escape
import math
from pathlib import Path
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

COLUMNS = ['timestamp', 'cpu_temp_c', 'memory_percent', 'disk_percent']
METRICS = [('CPU temperature', '°C', '#ea580c'), ('Memory usage', '%', '#2563eb'),
           ('Disk usage', '%', '#059669')]


def read_csv(path, strict=False):
    """Validate rows without echoing source data; normalize and sort UTC times."""
    records, rejected = [], 0
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, None)
        if header != COLUMNS:
            raise ValueError('CSVヘッダーは ' + ','.join(COLUMNS) + ' が必要です')
        for row in reader:
            try:
                if len(row) != 4:
                    raise ValueError('列数が4ではありません')
                timestamp = datetime.fromisoformat(row[0].replace('Z', '+00:00'))
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                timestamp = timestamp.astimezone(timezone.utc)
                values = tuple(float(value) for value in row[1:])
                if not all(math.isfinite(value) for value in values):
                    raise ValueError('非有限数')
                if not -273.15 <= values[0] <= 1000:
                    raise ValueError('温度範囲外')
                if not all(0 <= value <= 100 for value in values[1:]):
                    raise ValueError('使用率範囲外')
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


def chart(records, index, label, unit, color):
    """Render a self-contained, accessible time-series SVG."""
    values = [row[index] for row in records]
    low, high = min(values), max(values)
    pad = max((high - low) * 0.1, 1)
    bottom, top = low - pad, high + pad
    start = records[0][0]
    duration = (records[-1][0] - start).total_seconds() or 1
    points = ' '.join(
        f'{65 + (row[0] - start).total_seconds() / duration * 800:.2f},'
        f'{220 - (row[index] - bottom) / (top - bottom) * 180:.2f}'
        for row in records
    )
    ticks = ''.join(
        f'<text x="55" y="{224 - n * 90}" text-anchor="end">{bottom + n * (top - bottom) / 2:.1f}</text>'
        for n in range(3)
    )
    return f'''<section><h2>{label}</h2>
<p>Min {low:.2f}{unit} · Mean {sum(values) / len(values):.2f}{unit} · Max {high:.2f}{unit}</p>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 900 275" role="img" aria-label="{label} time series">
<title>{label} ({unit})</title><path d="M65 30V220H865" fill="none" stroke="#94a3b8"/>
{ticks}<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2"/>
<circle cx="65" cy="{220 - (records[0][index] - bottom) / (top - bottom) * 180:.2f}" r="3" fill="{color}"/>
<text x="65" y="250">{escape(start.isoformat())}</text>
<text x="865" y="270" text-anchor="end">{escape(records[-1][0].isoformat())}</text></svg></section>'''


def render(records, rejected=0, *, display_timezone='UTC', report_date=None):
    zone = timezone.utc if display_timezone == 'UTC' else ZoneInfo(display_timezone)
    records = [(row[0].astimezone(zone), *row[1:]) for row in records]
    if report_date is not None and any(row[0].date() != report_date for row in records):
        raise ValueError('CSVに対象日付と異なる日の計測値が含まれています')
    heading = f'Report date: {report_date.isoformat()}' if report_date is not None else 'Offline CSV report'
    details = (f'{heading} · Time zone: {escape(display_timezone)}<br>'
               f'First measurement: {records[0][0].isoformat()}<br>'
               f'Last measurement: {records[-1][0].isoformat()}')
    charts = ''.join(chart(records, i, *metric) for i, metric in enumerate(METRICS, 1))
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<title>Pi Health Report</title><style>
body{{font-family:system-ui,sans-serif;background:#f1f5f9;color:#172033;margin:0;padding:24px}}
main{{max-width:1000px;margin:auto}}h1{{letter-spacing:-.04em}}section{{background:white;border:1px solid #cbd5e1;border-radius:14px;padding:20px;margin:20px 0}}
svg{{display:block;width:100%;height:auto}}svg text{{font-size:12px;fill:#475569}}p,footer{{line-height:1.7}}h2{{font-size:20px}}
</style></head><body><main><h1>Pi Health Report</h1>
<p>{details}<br>Valid rows: {len(records):,} · Invalid rows: {rejected:,}</p>
{charts}<footer>Visualizes only the supplied CSV. No device collection or network requests.</footer>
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
