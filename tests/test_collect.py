"""Collector tests use fictional values, never the machine's sensors."""

import contextlib
import csv
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_collector():
    spec = importlib.util.spec_from_file_location('collector', ROOT / 'collect_pi_metrics.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.csv = Path(self.tmp.name) / 'metrics.csv'

    def test_first_collection_creates_report_compatible_row(self):
        self.assertTrue((ROOT / 'collect_pi_metrics.py').exists(), 'collector must exist')
        collector = load_collector()
        with patch.object(collector, 'read_cpu_temperature', return_value=48.125), \
             patch.object(collector, 'read_memory_percent', return_value=37.5), \
             patch.object(collector, 'read_disk_percent', return_value=29.25) as disk:
            self.assertEqual(collector.main([str(self.csv)]), 0)
            disk.assert_called_once_with('/')
        with self.csv.open(newline='') as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[0], ['timestamp', 'cpu_temp_c', 'memory_percent', 'disk_percent'])
        self.assertEqual(len(rows), 2)
        self.assertRegex(rows[1][0], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertEqual(rows[1][1:], ['48.12', '37.50', '29.25'])
        output = self.csv.with_suffix('.html')
        result = subprocess.run([sys.executable, str(ROOT / 'pi_health_report.py'),
                                 str(self.csv), '--strict', '-o', str(output)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Valid rows: 1', output.read_text())
        self.assertEqual(output.read_text().count('<svg '), 3)

    @contextlib.contextmanager
    def fake_metrics(self, collector):
        with patch.object(collector, 'read_cpu_temperature', return_value=48.125), \
             patch.object(collector, 'read_memory_percent', return_value=37.5), \
             patch.object(collector, 'read_disk_percent', return_value=29.25):
            yield

    def test_second_collection_appends_without_duplicate_header(self):
        collector = load_collector()
        with self.fake_metrics(collector):
            self.assertEqual(collector.main([str(self.csv)]), 0)
            before = self.csv.read_bytes()
            self.assertEqual(collector.main([str(self.csv)]), 0)
        self.assertTrue(self.csv.read_bytes().startswith(before))
        with self.csv.open(newline='') as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows.count(collector.COLUMNS), 1)

    def test_empty_csv_gets_header(self):
        collector = load_collector()
        self.csv.touch()
        with self.fake_metrics(collector):
            self.assertEqual(collector.main([str(self.csv)]), 0)
        with self.csv.open(newline='') as stream:
            self.assertEqual(len(list(csv.reader(stream))), 2)

    def test_acquisition_failure_leaves_existing_or_missing_csv_unchanged(self):
        collector = load_collector()
        for source in ('read_cpu_temperature', 'read_memory_percent', 'read_disk_percent'):
            for existing in (False, True):
                with self.subTest(source=source, existing=existing):
                    self.csv.unlink(missing_ok=True)
                    before = b'timestamp,cpu_temp_c,memory_percent,disk_percent\n'
                    if existing:
                        self.csv.write_bytes(before)
                    errors = io.StringIO()
                    with self.fake_metrics(collector), \
                         patch.object(collector, source, side_effect=ValueError('fixture unavailable')), \
                         contextlib.redirect_stderr(errors):
                        self.assertEqual(collector.main([str(self.csv)]), 2)
                    self.assertIn('fixture unavailable', errors.getvalue())
                    self.assertEqual(self.csv.exists(), existing)
                    if existing:
                        self.assertEqual(self.csv.read_bytes(), before)

    def test_wrong_header_is_rejected_without_modification(self):
        collector = load_collector()
        self.csv.write_text('timestamp,wrong\n2026-01-01,1\n')
        before = self.csv.read_bytes()
        errors = io.StringIO()
        with self.fake_metrics(collector), contextlib.redirect_stderr(errors):
            self.assertEqual(collector.main([str(self.csv)]), 2)
        self.assertIn('ヘッダー', errors.getvalue())
        self.assertEqual(self.csv.read_bytes(), before)

    def test_atomic_replace_failure_leaves_csv_unchanged(self):
        collector = load_collector()
        self.csv.write_text('timestamp,cpu_temp_c,memory_percent,disk_percent\n')
        before = self.csv.read_bytes()
        errors = io.StringIO()
        with self.fake_metrics(collector), \
             patch('os.replace', side_effect=OSError('fixture replace failed')), \
             contextlib.redirect_stderr(errors):
            self.assertEqual(collector.main([str(self.csv)]), 2)
        self.assertIn('fixture replace failed', errors.getvalue())
        self.assertEqual(self.csv.read_bytes(), before)
        self.assertEqual(list(self.csv.parent.iterdir()), [self.csv])

    def test_cpu_temperature_reads_millidegrees_and_reports_bad_sources(self):
        collector = load_collector()
        sensor = self.csv.with_name('fake-temperature')
        sensor.write_text('48125\n')
        self.assertAlmostEqual(collector.read_cpu_temperature(sensor), 48.125)
        for text in ('not-a-number', '', 'nan', '-273151', '1000001'):
            sensor.write_text(text)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'CPU温度'):
                collector.read_cpu_temperature(sensor)
        sensor.unlink()
        with self.assertRaisesRegex(ValueError, 'CPU温度'):
            collector.read_cpu_temperature(sensor)

    def test_memory_uses_available_and_checks_missing_or_invalid_fields(self):
        collector = load_collector()
        source = self.csv.with_name('fake-meminfo')
        source.write_text('MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 625 kB\n')
        self.assertEqual(collector.read_memory_percent(source), 37.5)
        for text in ('MemTotal: 1000 kB\n', 'MemTotal: 0 kB\nMemAvailable: 0 kB\n',
                     'MemTotal: 100 kB\nMemAvailable: 101 kB\n',
                     'MemTotal: 100 kB\nMemAvailable: -1 kB\n',
                     'MemTotal: bad kB\nMemAvailable: 10 kB\n',
                     'MemTotal: 100 MB\nMemAvailable: 10 kB\n'):
            source.write_text(text)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'メモリ'):
                collector.read_memory_percent(source)
        source.unlink()
        with self.assertRaisesRegex(ValueError, 'メモリ'):
            collector.read_memory_percent(source)

    def test_disk_uses_requested_filesystem_and_reports_failure(self):
        from collections import namedtuple
        usage = namedtuple('usage', 'total used free')
        collector = load_collector()
        with patch('shutil.disk_usage', return_value=usage(4000, 1000, 3000)) as disk:
            self.assertEqual(collector.read_disk_percent('/fake-mount'), 25.0)
            disk.assert_called_once_with('/fake-mount')
        for value in (usage(0, 0, 0), usage(100, 101, 0), usage(100, -1, 101)):
            with patch('shutil.disk_usage', return_value=value), \
                 self.assertRaisesRegex(ValueError, 'ディスク'):
                collector.read_disk_percent()
        with patch('shutil.disk_usage', side_effect=OSError('fixture mount missing')), \
             self.assertRaisesRegex(ValueError, 'fixture mount missing'):
            collector.read_disk_percent()

    def test_existing_bom_and_missing_final_newline_keep_separate_rows(self):
        collector = load_collector()
        header = ','.join(collector.COLUMNS)
        for prefix, ending in (('', '\n'), ('\ufeff', '\r\n'), ('', ''), ('', '\r')):
            with self.subTest(prefix=prefix, ending=ending):
                before = (prefix + header + '\n2026-01-01T00:00:00Z,40.00,20.00,10.00' + ending).encode()
                self.csv.write_bytes(before)
                with self.fake_metrics(collector):
                    self.assertEqual(collector.main([str(self.csv), '--disk-path', '/fake-mount']), 0)
                self.assertTrue(self.csv.read_bytes().startswith(before))
                with self.csv.open(encoding='utf-8-sig', newline='') as stream:
                    rows = list(csv.reader(stream))
                self.assertEqual(len(rows), 3)
                self.assertTrue(all(len(row) == 4 for row in rows))
                self.assertEqual(rows.count(collector.COLUMNS), 1)

    def test_invalid_csv_encoding_and_symlink_leave_target_unchanged(self):
        collector = load_collector()
        for before in (b'\xff\n', b'"unterminated'):
            self.csv.write_bytes(before)
            with self.fake_metrics(collector), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(collector.main([str(self.csv)]), 2)
            self.assertEqual(self.csv.read_bytes(), before)
        alias = self.csv.with_name('alias.csv')
        alias.symlink_to(self.csv)
        with self.fake_metrics(collector), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(collector.main([str(alias)]), 2)
        self.assertEqual(self.csv.read_bytes(), before)

    def test_collect_once_accepts_a_shared_utc_timestamp(self):
        from datetime import datetime, timezone
        collector = load_collector()
        self.assertTrue(hasattr(collector, 'collect_once'))
        instant = datetime(2026, 1, 1, 15, 0, tzinfo=timezone.utc)
        with self.fake_metrics(collector):
            collector.collect_once(self.csv, now=instant)
        with self.csv.open(newline='') as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[1][0], '2026-01-01T15:00:00Z')
        before = self.csv.read_bytes()
        with self.fake_metrics(collector), self.assertRaisesRegex(ValueError, 'タイムゾーン'):
            collector.collect_once(self.csv, now=datetime(2026, 1, 1))
        self.assertEqual(self.csv.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
