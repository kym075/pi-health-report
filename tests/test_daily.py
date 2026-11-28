"""Daily scheduling tests use fictional sensor values and dates only."""

import contextlib
import csv
from datetime import date, datetime, timezone
import importlib.util
import io
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
HEADER = 'timestamp,cpu_temp_c,memory_percent,disk_percent\n'


def load_daily():
    spec = importlib.util.spec_from_file_location('daily', ROOT / 'manage_pi_reports.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / 'local-data'
        fixture = patch('collect_pi_metrics.read_diagnostics', return_value=(
            '0x0', '12.00', '11111111-1111-4111-8111-111111111111'))
        self.addCleanup(fixture.stop)
        fixture.start()

    def test_collection_uses_jst_date_but_keeps_utc_csv_timestamps(self):
        self.assertTrue((ROOT / 'manage_pi_reports.py').exists(), 'daily manager must exist')
        daily = load_daily()
        instants = [datetime(2026, 1, 1, 14, 59, 59, tzinfo=timezone.utc),
                    datetime(2026, 1, 1, 15, 0, 0, tzinfo=timezone.utc)]
        with patch.object(daily.collector, 'read_cpu_temperature', return_value=45.5), \
             patch.object(daily.collector, 'read_memory_percent', return_value=35.0), \
             patch.object(daily.collector, 'read_disk_percent', return_value=25.0) as disk:
            for instant in instants:
                daily.collect_daily(self.data, now=instant)
            self.assertEqual(disk.call_args.args, ('/',))
        for filename, expected in [('2026-01-01.csv', '2026-01-01T14:59:59Z'),
                                   ('2026-01-02.csv', '2026-01-01T15:00:00Z')]:
            with (self.data / 'csv' / filename).open(newline='') as stream:
                rows = list(csv.reader(stream))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0], HEADER.strip().split(',') + ['throttled_flags', 'cpu_percent', 'boot_id'])
            self.assertEqual(rows[1][0], expected)
            self.assertEqual(rows[1][4], '0x0')
        self.assertTrue((self.data / '.pi-health.lock').exists())

    def write_day(self, day, lines):
        directory = self.data / 'csv'
        directory.mkdir(parents=True, exist_ok=True)
        source = directory / f'{day}.csv'
        source.write_text(HEADER + '\n'.join(lines) + '\n')
        return source

    def test_hourly_report_rereads_all_current_day_rows(self):
        daily = load_daily()
        self.assertTrue(hasattr(daily, 'update_reports'))
        lines = ['2026-01-01T15:00:00Z,40,20,10',
                 '2026-01-02T03:00:00Z,50,30,20']
        self.write_day('2026-01-02', lines)
        noon = datetime(2026, 1, 2, 3, 0, 15, tzinfo=timezone.utc)
        self.assertEqual(daily.update_reports(self.data, now=noon), 0)
        output = self.data / 'reports/2026-01-02.html'
        self.assertIn('Valid rows: 2', output.read_text())
        lines.append('2026-01-02T06:00:00Z,60,40,30')
        self.write_day('2026-01-02', lines)
        three_pm = datetime(2026, 1, 2, 6, 0, 15, tzinfo=timezone.utc)
        self.assertEqual(daily.update_reports(self.data, now=three_pm), 0)
        html = output.read_text()
        self.assertIn('Valid rows: 3', html)
        self.assertIn('Report date: 2026-01-02', html)
        self.assertIn('Time zone: Asia/Tokyo', html)
        self.assertIn('2026-01-02T00:00:00+09:00', html)
        self.assertIn('2026-01-02T15:00:00+09:00', html)
        points = re.findall(r'<polyline points="([^"]+)"', html)
        self.assertEqual(len(points), 3)
        self.assertEqual([len(group.split()) for group in points], [3, 3, 3])
        self.assertEqual(list(output.parent.glob('*.tmp')), [])

    def test_midnight_finalizes_previous_day_and_preserves_older_reports(self):
        daily = load_daily()
        previous = ['2025-12-31T15:00:00Z,40,20,10', '2026-01-01T14:00:00Z,45,25,15']
        self.write_day('2026-01-01', previous)
        daily.update_reports(self.data, now=datetime(2026, 1, 1, 14, 0, 15, tzinfo=timezone.utc))
        old_report = self.data / 'reports/2025-12-31.html'
        old_report.write_text('older report must stay')
        previous.append('2026-01-01T14:55:00Z,60,40,30')
        self.write_day('2026-01-01', previous)
        self.write_day('2026-01-02', ['2026-01-01T15:00:00Z,41,21,11'])
        midnight = datetime(2026, 1, 1, 15, 0, 15, tzinfo=timezone.utc)
        self.assertEqual(daily.update_reports(self.data, now=midnight), 0)
        previous_html = (self.data / 'reports/2026-01-01.html').read_text()
        self.assertIn('Valid rows: 3', previous_html)
        self.assertIn('2026-01-01T23:55:00+09:00', previous_html)
        self.assertIn('Valid rows: 1', (self.data / 'reports/2026-01-02.html').read_text())
        self.assertEqual(old_report.read_text(), 'older report must stay')
        daily.update_reports(self.data, now=midnight)
        self.assertEqual((self.data / 'reports/2026-01-01.html').read_text(), previous_html)

    def test_failed_generation_keeps_previous_html_and_cleans_same_dir_temp(self):
        daily = load_daily()
        self.write_day('2026-01-02', ['2026-01-01T15:00:00Z,40,20,10'])
        output = self.data / 'reports/2026-01-02.html'
        output.parent.mkdir()
        output.write_text('previous successful report')
        now = datetime(2026, 1, 2, tzinfo=timezone.utc)

        def fail_after_partial_write(argv):
            temporary = Path(argv[argv.index('-o') + 1])
            self.assertEqual(temporary.parent, output.parent)
            self.assertTrue(temporary.name.endswith('.tmp'))
            temporary.write_text('partial report must not replace old report')
            return 2

        with patch.object(daily.reporter, 'main', side_effect=fail_after_partial_write), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(daily.update_reports(self.data, now=now), 2)
        self.assertEqual(output.read_text(), 'previous successful report')
        self.assertEqual(list(output.parent.iterdir()), [output])

    def test_invalid_today_preserves_old_report_and_previous_day_still_updates(self):
        daily = load_daily()
        self.write_day('2026-01-01', ['2026-01-01T14:55:00Z,45,25,15'])
        output = self.data / 'reports/2026-01-02.html'
        output.parent.mkdir()
        output.write_text('keep current report')
        for row in ('bad,40,20,10', '2026-01-01T14:59:59Z,40,20,10'):
            self.write_day('2026-01-02', [row])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(daily.update_reports(self.data, now=datetime(2026, 1, 1, 15, 0, 15, tzinfo=timezone.utc)), 2)
            self.assertEqual(output.read_text(), 'keep current report')
            self.assertIn('23:55:00+09:00', (self.data / 'reports/2026-01-01.html').read_text())

    def test_previous_failure_does_not_block_current_report(self):
        daily = load_daily()
        self.write_day('2026-01-01', ['bad,40,20,10'])
        self.write_day('2026-01-02', ['2026-01-01T15:00:00Z,40,20,10'])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(daily.update_reports(self.data, now=datetime(2026, 1, 2, tzinfo=timezone.utc)), 2)
        self.assertIn('Valid rows: 1', (self.data / 'reports/2026-01-02.html').read_text())

    def test_cli_can_regenerate_an_explicit_past_day_and_reports_collect_failure(self):
        daily = load_daily()
        self.assertTrue(hasattr(daily, 'main'))
        self.write_day('2026-01-02', ['2026-01-01T15:00:00Z,40,20,10'])
        self.assertEqual(daily.main(['--data-dir', str(self.data), 'report', '--date', '2026-01-02']), 0)
        self.assertTrue((self.data / 'reports/2026-01-02.html').exists())
        with patch.object(daily.collector, 'read_cpu_temperature', side_effect=ValueError('fixture sensor missing')), \
             contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(daily.main(['--data-dir', str(self.data), 'collect']), 2)
        self.assertIn('fixture sensor missing', errors.getvalue())
        self.assertEqual(len(list((self.data / 'csv').glob('*.csv'))), 1)

    def test_full_previous_day_has_all_288_five_minute_samples(self):
        from datetime import timedelta
        daily = load_daily()
        start = datetime(2026, 1, 1, 15, tzinfo=timezone.utc)
        lines = [(start + timedelta(minutes=5 * i)).strftime('%Y-%m-%dT%H:%M:%SZ')
                 + f',{40 + i / 100:.2f},20.00,10.00' for i in range(288)]
        self.write_day('2026-01-02', lines)
        self.assertEqual(daily.update_reports(self.data, now=datetime(2026, 1, 2, 15, 0, 15, tzinfo=timezone.utc)), 0)
        output = self.data / 'reports/2026-01-02.html'
        html = output.read_text()
        self.assertIn('Valid rows: 288', html)
        self.assertIn('2026-01-02T23:55:00+09:00', html)
        self.assertEqual([len(group.split()) for group in re.findall(r'<polyline points="([^"]+)"', html)], [288] * 3)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)

    def test_fsync_or_replace_failure_preserves_html(self):
        daily = load_daily()
        self.write_day('2026-01-02', ['2026-01-01T15:00:00Z,40,20,10'])
        output = self.data / 'reports/2026-01-02.html'
        output.parent.mkdir()
        output.write_text('keep old HTML')
        for operation in ('os.fsync', 'os.replace'):
            with self.subTest(operation=operation), \
                 patch(operation, side_effect=OSError('fixture save failure')), \
                 contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(daily.update_reports(self.data, now=datetime(2026, 1, 2, tzinfo=timezone.utc)), 2)
            self.assertEqual(output.read_text(), 'keep old HTML')
            self.assertEqual(list(output.parent.iterdir()), [output])

    def test_missing_csv_skips_without_erasing_report_and_naive_time_is_rejected(self):
        daily = load_daily()
        directory = self.data / 'reports'
        directory.mkdir(parents=True)
        old = directory / '2026-01-01.html'
        old.write_text('keep report despite missing CSV')
        self.assertEqual(daily.update_reports(self.data, now=datetime(2026, 1, 2, tzinfo=timezone.utc)), 0)
        self.assertEqual(old.read_text(), 'keep report despite missing CSV')
        with self.assertRaisesRegex(ValueError, 'タイムゾーン'):
            daily.collect_daily(self.data, now=datetime(2026, 1, 2))
        self.assertEqual(list((self.data / 'csv').glob('*.csv')), [])

    def test_report_process_waits_for_collection_lock(self):
        import subprocess
        daily = load_daily()
        script = "import sys; import manage_pi_reports as d; print('ready', flush=True); sys.exit(d.main(['--data-dir', sys.argv[1], 'report']))"
        with daily.data_lock(self.data):
            process = subprocess.Popen([sys.executable, '-c', script, str(self.data)],
                                       cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(lambda: process.poll() is None and process.kill())
            self.assertEqual(process.stdout.readline().strip(), 'ready')
            with self.assertRaises(subprocess.TimeoutExpired):
                process.communicate(timeout=0.15)
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0, stderr)
        self.assertIn('CSVなし', stdout)

    def test_tick_saves_before_hourly_report_and_does_not_repeat_within_hour(self):
        daily = load_daily()
        self.assertTrue(hasattr(daily, 'run_tick'))
        instants = [datetime(2026, 1, 2, 5, 55, tzinfo=timezone.utc),
                    datetime(2026, 1, 2, 6, 0, tzinfo=timezone.utc),
                    datetime(2026, 1, 2, 6, 5, tzinfo=timezone.utc)]
        snapshots = []
        real_generate = daily.generate_day

        def observe(root, day):
            source = root / 'csv' / f'{day}.csv'
            if source.exists():
                with source.open(newline='') as stream:
                    snapshots.append((day, list(csv.reader(stream))[-1][0]))
            return real_generate(root, day)

        with patch.object(daily.collector, 'read_cpu_temperature', return_value=45.5), \
             patch.object(daily.collector, 'read_memory_percent', return_value=35.0), \
             patch.object(daily.collector, 'read_disk_percent', return_value=25.0), \
             patch.object(daily, 'generate_day', side_effect=observe):
            for instant in instants:
                self.assertEqual(daily.run_tick(self.data, now=instant), 0)
        self.assertEqual([stamp for _, stamp in snapshots],
                         ['2026-01-02T05:55:00Z', '2026-01-02T06:00:00Z'])
        output = self.data / 'reports/2026-01-02.html'
        self.assertIn('Valid rows: 2', output.read_text())
        self.assertIn('2026-01-02T15:00:00+09:00', output.read_text())
        self.assertNotIn('15:05:00+09:00', output.read_text())
        with (self.data / 'csv/2026-01-02.csv').open(newline='') as stream:
            self.assertEqual(len(list(csv.reader(stream))), 4)

    def test_tick_collection_failure_never_generates_html(self):
        daily = load_daily()
        self.assertTrue(hasattr(daily, 'run_tick'))
        with patch.object(daily.collector, 'collect_once', side_effect=ValueError('fixture save failed')), \
             patch.object(daily, 'generate_day') as generate:
            with self.assertRaisesRegex(ValueError, 'fixture save failed'):
                daily.run_tick(self.data, now=datetime(2026, 1, 2, tzinfo=timezone.utc))
        generate.assert_not_called()
        self.assertEqual(list((self.data / 'reports').glob('*.html')), [])

    def test_tick_cli_runs_pipeline_and_midnight_finalizes_previous_day(self):
        daily = load_daily()
        self.write_day('2026-01-01', ['2026-01-01T14:55:00Z,45,25,15'])
        midnight = datetime(2026, 1, 1, 15, tzinfo=timezone.utc)
        real_instant = daily.utc_instant
        with patch.object(daily.collector, 'read_cpu_temperature', return_value=45.5), \
             patch.object(daily.collector, 'read_memory_percent', return_value=35.0), \
             patch.object(daily.collector, 'read_disk_percent', return_value=25.0), \
             patch.object(daily, 'utc_instant', side_effect=lambda now=None: real_instant(midnight)):
            self.assertEqual(daily.main(['--data-dir', str(self.data), 'tick']), 0)
        self.assertIn('2026-01-01T23:55:00+09:00', (self.data / 'reports/2026-01-01.html').read_text())
        self.assertIn('2026-01-02T00:00:00+09:00', (self.data / 'reports/2026-01-02.html').read_text())
        state = self.data / '.pi-health-report-hour'
        self.assertEqual(state.read_text().strip(), '2026-01-02T00:00+0900')
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)

    def test_tick_retries_failed_hour_on_next_successful_measurement(self):
        daily = load_daily()
        now = datetime(2026, 1, 2, 6, tzinfo=timezone.utc)
        with patch.object(daily.collector, 'read_cpu_temperature', return_value=45.5), \
             patch.object(daily.collector, 'read_memory_percent', return_value=35.0), \
             patch.object(daily.collector, 'read_disk_percent', return_value=25.0):
            with patch.object(daily.reporter, 'main', return_value=2), \
                 contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(daily.run_tick(self.data, now=now), 2)
            self.assertFalse((self.data / '.pi-health-report-hour').exists())
            from datetime import timedelta
            self.assertEqual(daily.run_tick(self.data, now=now + timedelta(minutes=5)), 0)
        self.assertIn('Valid rows: 2', (self.data / 'reports/2026-01-02.html').read_text())
        self.assertEqual(list(self.data.rglob('*.tmp')), [])


if __name__ == '__main__':
    unittest.main()
