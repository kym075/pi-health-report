#!/usr/bin/env python3
"""Measure real subprocess wall time using fictional data only."""

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', type=int, default=100_000)
    parser.add_argument('--runs', type=int, default=3)
    parser.add_argument('--output', type=Path, default=Path('benchmark.json'))
    args = parser.parse_args()
    if not 1 <= args.rows <= 1_000_000 or not 1 <= args.runs <= 100:
        parser.error('rows: 1..1000000; runs: 1..100')
    with tempfile.TemporaryDirectory(prefix='pi-health-bench-') as tmp:
        source, report = Path(tmp) / 'synthetic.csv', Path(tmp) / 'report.html'
        subprocess.run([sys.executable, str(ROOT / 'tools/generate_sample.py'),
                        str(source), '--rows', str(args.rows)], check=True)
        with source.open(newline='') as stream:
            assert sum(1 for _ in csv.reader(stream)) - 1 == args.rows
        seconds = []
        for _ in range(args.runs):
            start = time.perf_counter()
            result = subprocess.run([sys.executable, str(ROOT / 'pi_health_report.py'),
                                     str(source), '-o', str(report)],
                                    capture_output=True, text=True, check=True)
            seconds.append(time.perf_counter() - start)
            assert f'有効行: {args.rows:,}' in result.stdout
            html = report.read_text(encoding='utf-8')
            assert html.count('<svg ') == 3
            assert f'Valid rows: {args.rows:,}' in html
        data = {
            'measured_at_utc': datetime.now(timezone.utc).isoformat(),
            'python': platform.python_version(), 'os': platform.system(),
            'architecture': platform.machine(), 'synthetic': True,
            'rows': args.rows, 'seconds': seconds,
            'median_seconds': statistics.median(seconds),
            'csv_bytes': source.stat().st_size, 'html_bytes': report.stat().st_size,
            'scope': 'Subprocess startup, CSV read/validation/sort, full SVG rendering and HTML write. Excludes sample generation and browser rendering.',
        }
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
