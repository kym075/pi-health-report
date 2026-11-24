"""Static unit contract tests; never contact a running systemd manager."""

import configparser
from pathlib import Path
import shlex
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SystemdTests(unittest.TestCase):
    def unit(self, name):
        path = ROOT / 'systemd' / name
        self.assertTrue(path.exists(), f'{name} must exist')
        config = configparser.ConfigParser(interpolation=None)
        config.optionxform = str
        config.read(path)
        return config

    def test_service_templates_have_no_host_identity_and_protect_other_files(self):
        for job, command in (('collect', 'tick'), ('report', 'report')):
            with self.subTest(job=job):
                service = self.unit(f'pi-health-{job}.service.in')['Service']
                self.assertEqual(service['Type'], 'oneshot')
                self.assertEqual(service['User'], '@RUN_USER@')
                self.assertEqual(service['WorkingDirectory'], '@PROJECT_DIR@')
                self.assertEqual(shlex.split(service['ExecStart']), [
                    '/usr/bin/python3', '@PROJECT_DIR@/manage_pi_reports.py', command])
                self.assertEqual(service['ReadWritePaths'], '@PROJECT_DIR@/local-data')
                self.assertEqual(service['ProtectHome'], 'read-only')
                self.assertEqual(service['ProtectSystem'], 'strict')
                self.assertEqual(service['UMask'], '0077')

    def test_timers_use_jst_calendar_and_persist_across_reboots(self):
        self.assertFalse((ROOT / 'systemd/pi-health-report.timer').exists())
        schedules = {'collect': '*-*-* *:00/5:00 Asia/Tokyo'}
        for job, schedule in schedules.items():
            with self.subTest(job=job):
                timer = self.unit(f'pi-health-{job}.timer')
                self.assertEqual(timer['Timer']['OnCalendar'], schedule)
                self.assertEqual(timer['Timer']['Persistent'], 'true')
                self.assertEqual(timer['Timer']['Unit'], f'pi-health-{job}.service')
                self.assertEqual(timer['Install']['WantedBy'], 'timers.target')


if __name__ == '__main__':
    unittest.main()
