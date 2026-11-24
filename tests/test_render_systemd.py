"""Render deployment units with fictional identities; never install or start them."""

import configparser
import importlib.util
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def renderer():
    path = ROOT / 'tools/render_systemd.py'
    if not path.is_file():
        raise AssertionError('systemd renderer must exist')
    spec = importlib.util.spec_from_file_location('render_systemd', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RenderSystemdTests(unittest.TestCase):
    def test_generates_three_private_units_without_changing_public_templates(self):
        render = renderer()
        before = {p.name: p.read_bytes() for p in (ROOT / 'systemd').iterdir() if p.is_file()}
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / 'pi-health-report'
            project.mkdir()
            (project / 'manage_pi_reports.py').write_text('# fictional project fixture\n')
            paths = render.render_units(project, 'exampleuser')
            self.assertEqual({p.name for p in paths}, {
                'pi-health-collect.service', 'pi-health-collect.timer', 'pi-health-report.service'})
            for path in paths:
                self.assertEqual(path.parent, project / 'local-data/systemd')
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertNotIn('@PROJECT_DIR@', path.read_text())
                self.assertNotIn('@RUN_USER@', path.read_text())
            config = configparser.ConfigParser(interpolation=None)
            config.read(project / 'local-data/systemd/pi-health-collect.service')
            self.assertEqual(config['Service']['User'], 'exampleuser')
            self.assertEqual(config['Service']['WorkingDirectory'], str(project))
            self.assertEqual(shlex.split(config['Service']['ExecStart']),
                             ['/usr/bin/python3', str(project / 'manage_pi_reports.py'), 'tick'])
        self.assertEqual(before, {p.name: p.read_bytes() for p in (ROOT / 'systemd').iterdir() if p.is_file()})

    def test_rejects_unsafe_identity_paths_and_missing_project_without_output(self):
        render = renderer()
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / 'pi-health-report'
            project.mkdir()
            (project / 'manage_pi_reports.py').touch()
            for user in ('root', 'bad user', 'bad\nUser=root', '../user'):
                with self.subTest(user=user), self.assertRaises(ValueError):
                    render.render_units(project, user)
                self.assertFalse((project / 'local-data').exists())
            for name in ('project with spaces', 'project%name'):
                invalid = Path(tmp) / name
                invalid.mkdir()
                (invalid / 'manage_pi_reports.py').touch()
                with self.assertRaises(ValueError):
                    render.render_units(invalid, 'exampleuser')
                self.assertFalse((invalid / 'local-data').exists())
            with self.assertRaises(ValueError):
                render.render_units(Path(tmp) / 'missing', 'exampleuser')

    def test_cli_generates_units_for_an_explicit_fictional_user(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / 'pi-health-report'
            project.mkdir()
            (project / 'manage_pi_reports.py').touch()
            result = subprocess.run([sys.executable, str(ROOT / 'tools/render_systemd.py'),
                                     '--project-dir', str(project), '--user', 'exampleuser'],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(list((project / 'local-data/systemd').iterdir())), 3)


if __name__ == '__main__':
    unittest.main()
