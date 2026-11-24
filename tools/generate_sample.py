#!/usr/bin/env python3
"""Generate deterministic fictional data; never reads device metrics."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--rows', type=int, default=288)
    args = parser.parse_args()
    if not 1 <= args.rows <= 1_000_000:
        parser.error('--rows must be between 1 and 1000000')
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with args.output.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['timestamp', 'cpu_temp_c', 'memory_percent', 'disk_percent'])
        for i in range(args.rows):
            timestamp = (start + timedelta(minutes=5 * i)).isoformat().replace('+00:00', 'Z')
            writer.writerow([timestamp, f'{47 + 8 * math.sin(i / 20):.2f}',
                             f'{42 + 12 * math.sin(i / 31):.2f}',
                             f'{30 + (i % 1000) / 100:.2f}'])


if __name__ == '__main__':
    main()
