import csv
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HEADER = 'timestamp,cpu_temp_c,memory_percent,disk_percent\n'


class ReportTests(unittest.TestCase):
    def run_cli(self, content, *args):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        source = Path(tmp.name) / 'input.csv'
        output = Path(tmp.name) / 'report.html'
        source.write_text(content, encoding='utf-8')
        result = subprocess.run(
            [sys.executable, str(ROOT / 'pi_health_report.py'), str(source), '-o', str(output), *args],
            capture_output=True, text=True,
        )
        return result, output

    def test_valid_csv_generates_standalone_svg_report(self):
        result, output = self.run_cli(HEADER + '2026-01-01T00:00:00Z,42,35,20\n2026-01-01T01:00:00Z,50,45,21\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        html = output.read_text()
        self.assertEqual(html.count('<svg '), 3)
        self.assertIn('46.00', html)
        self.assertIn('Valid rows: 2', html)
        self.assertNotIn('<script', html)
        self.assertNotIn('https://', html)
        self.assertNotIn('<link', html)

    def test_empty_and_header_only_csv_fail_without_output(self):
        for content in ('', HEADER):
            with self.subTest(content=content):
                result, output = self.run_cli(content)
                self.assertEqual(result.returncode, 2)
                self.assertIn('エラー', result.stderr)
                self.assertFalse(output.exists())

    def test_invalid_rows_are_skipped_and_counted(self):
        content = HEADER + '2026-01-01T00:00:00Z,42,35,20\n'
        content += 'bad,42,35,20\n2026-01-01T00:00:00Z,nan,35,20\n'
        content += '2026-01-01T00:00:00Z,42,101,20\nshort\n'
        content += '2026-01-01T00:00:00Z,42,35,20,extra\n'
        result, output = self.run_cli(content)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Invalid rows: 5', output.read_text())
        self.assertIn('5', result.stderr)

    def test_strict_mode_fails_without_output(self):
        result, output = self.run_cli(HEADER + 'bad,42,35,20\n', '--strict')
        self.assertEqual(result.returncode, 2)
        self.assertIn('行 2', result.stderr)
        self.assertFalse(output.exists())

    def test_all_invalid_csv_fails_cleanly(self):
        for row in ('short', 'bad,42,35,20', '2026-01-01,inf,35,20',
                    '2026-01-01,42,-1,20', '2026-01-01,-274,35,20'):
            with self.subTest(row=row):
                result, output = self.run_cli(HEADER + row + '\n')
                self.assertEqual(result.returncode, 2)
                self.assertFalse(output.exists())

    def test_missing_wrong_header_encoding_and_malformed_csv(self):
        for content in ('wrong,header\n1,2\n', HEADER + '"unclosed,42,35,20\n'):
            result, output = self.run_cli(content)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn('Traceback', result.stderr)
            self.assertFalse(output.exists())
        result = subprocess.run([sys.executable, str(ROOT / 'pi_health_report.py'),
                                 str(ROOT / 'does-not-exist.csv')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        with tempfile.TemporaryDirectory() as tmp:
            source, output = Path(tmp) / 'bad.csv', Path(tmp) / 'report.html'
            source.write_bytes(HEADER.encode() + b'\xff\n')
            result = subprocess.run([sys.executable, str(ROOT / 'pi_health_report.py'),
                                     str(source), '-o', str(output)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn('Traceback', result.stderr)
            self.assertFalse(output.exists())

    def test_bom_single_row_and_timezone_sorting(self):
        result, output = self.run_cli('\ufeff' + HEADER + '2026-01-01T09:00:00+09:00,40,30,20\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('2026-01-01T00:00:00+00:00', output.read_text())
        result, output = self.run_cli(HEADER + '2026-01-02,40,30,20\n2026-01-01,40,30,20\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        html = output.read_text()
        self.assertLess(html.index('2026-01-01T'), html.index('2026-01-02T'))

    def test_same_input_output_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'input.csv'
            content = HEADER + '2026-01-01,40,30,20\n'
            source.write_text(content)
            result = subprocess.run([sys.executable, str(ROOT / 'pi_health_report.py'),
                                     str(source), '-o', str(source)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(source.read_text(), content)
            alias = Path(tmp) / 'alias.html'
            alias.hardlink_to(source)
            result = subprocess.run([sys.executable, str(ROOT / 'pi_health_report.py'),
                                     str(source), '-o', str(alias)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(source.read_text(), content)

    def test_demo_generator_outputs_requested_synthetic_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'sample.csv'
            result = subprocess.run([sys.executable, str(ROOT / 'tools/generate_sample.py'),
                                     str(output), '--rows', '10'], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with output.open(newline='') as stream:
                rows = list(csv.reader(stream))
            self.assertEqual(len(rows), 11)
            self.assertEqual(rows[0], HEADER.strip().split(','))
            self.assertEqual(rows[1][0], '2026-01-01T00:00:00Z')

    def test_benchmark_records_real_execution(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'benchmark.json'
            result = subprocess.run([sys.executable, str(ROOT / 'tools/benchmark.py'),
                                     '--rows', '10', '--runs', '1', '--output', str(output)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(output.read_text())
            self.assertEqual(data['rows'], 10)
            self.assertEqual(len(data['seconds']), 1)
            self.assertGreater(data['seconds'][0], 0)
            self.assertGreater(data['html_bytes'], 0)

    def test_jst_report_date_and_all_points_are_visible(self):
        content = HEADER + '2026-01-01T15:00:00Z,40,20,10\n'
        content += '2026-01-02T03:00:00Z,50,30,20\n2026-01-02T14:55:00Z,60,40,30\n'
        result, output = self.run_cli(content, '--timezone', 'Asia/Tokyo', '--report-date', '2026-01-02')
        self.assertEqual(result.returncode, 0, result.stderr)
        html = output.read_text()
        self.assertIn('Report date: 2026-01-02', html)
        self.assertIn('Time zone: Asia/Tokyo', html)
        self.assertIn('2026-01-02T00:00:00+09:00', html)
        self.assertIn('2026-01-02T23:55:00+09:00', html)
        self.assertIn('Valid rows: 3', html)
        import re
        for points in re.findall(r'<polyline points="([^"]+)"', html):
            self.assertEqual(len(points.split()), 3)

    def test_wrong_report_date_or_timezone_fails_without_output(self):
        content = HEADER + '2026-01-01T15:00:00Z,40,20,10\n'
        for args in (('--timezone', 'Asia/Tokyo', '--report-date', '2026-01-01'),
                     ('--timezone', 'NoSuch/Zone')):
            result, output = self.run_cli(content, *args)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())
            self.assertNotIn('Traceback', result.stderr)


if __name__ == '__main__':
    unittest.main()
