"""Exercise the real launcher and menus against an isolated adb fixture."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_zythermal import LOG, shell_output

LAUNCHER = Path(__file__).resolve().parents[2] / "nl5h00x"


class ThermalEntrypoint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        launcher = self.cwd / "toolkit"
        launcher.symlink_to(LAUNCHER)
        self.adb = self.cwd / "adb"
        self.adb.write_text('''#!/bin/sh
printf '%s\\n' "$*" >> "$FIXTURE/adb.calls"
case "$1" in
    devices) printf 'List of devices attached\\n';;
    connect) printf 'connected to %s\\n' "$2";;
    -s) [ "$2" = "$EXPECTED_TARGET" ] && [ "$3" = shell ] || exit 9
        case "$4" in
            'getprop ro.product.model;'*) cat "$FIXTURE/status";;
            'getprop vendor.zy.power.tm.policy') cat "$FIXTURE/policy";;
            "su 0 setprop vendor.zy.power.tm.policy '2';"*) printf '2\\n' > "$FIXTURE/policy"; printf '__RC__=0\\n';;
            *) exit 10;;
        esac;;
    *) exit 11;;
esac
''')
        self.adb.chmod(0o755)
        (self.cwd / 'policy').write_text('')
        self.env = dict(os.environ, ADB=str(self.adb), PATH=str(self.cwd) + os.pathsep + os.environ['PATH'],
                        NL5H00X_ADB='fixture:5555', EXPECTED_TARGET='fixture:5555', FIXTURE=str(self.cwd))

    def run_cli(self, *args, stdin=''):
        return subprocess.run([str(self.cwd / 'toolkit'), *args], cwd=self.cwd, env=self.env,
                              input=stdin, capture_output=True, text=True, timeout=15)

    def test_dispatch_forwards_target_json_and_exit_status(self):
        self.env['EXPECTED_TARGET'] = 'override:5555'
        for log, expected_code in [(LOG, 0), ('', 1)]:
            with self.subTest(log=log):
                (self.cwd / 'status').write_text(shell_output(log=log))
                p = self.run_cli('thermal', '--target', 'override:5555', 'status', '--json')
                self.assertEqual(p.returncode, expected_code, p.stderr)
                self.assertEqual(json.loads(p.stdout)['brightness'], 102)

    def test_guided_menu_confirms_named_profile_and_returns(self):
        self.assertIn('[9] Thermal', self.run_cli(stdin='q\n').stdout)
        (self.cwd / 'status').write_text(shell_output())
        for answer, expected in [('n', ''), ('y', '2\n')]:
            with self.subTest(answer=answer):
                p = self.run_cli(stdin=f'9\n3\nQUIET\n{answer}\nq\nq\n')
                self.assertIn('[9] Thermal', p.stdout)
                self.assertIn('fixture:5555', p.stdout)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual((self.cwd / 'policy').read_text(), expected)

    def test_watch_and_writes_remain_strict_via_launcher(self):
        (self.cwd / 'status').write_text(shell_output(log=''))
        for args in [('watch',), ('poll', '200'), ('policy', '2'), ('brightness', '150'), ('protect', '1')]:
            with self.subTest(args=args):
                p = self.run_cli('thermal', *args)
                self.assertEqual((p.returncode, p.stdout), (1, ''))
                self.assertIn('no ZYPowerManager fan lines', p.stderr)
                if args[0] != 'watch':
                    self.assertIn('nothing written', p.stderr)
        calls = (self.cwd / 'adb.calls').read_text()
        self.assertNotIn('setprop', calls)
        self.assertNotIn('settings put', calls)

    def test_menu_renders_all_operations_without_contacting_device(self):
        p = self.run_cli('thermal', stdin='q\n')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse((self.cwd / 'adb.calls').exists())
        for label in ('Status', 'Watch', 'Fan profile', 'Brightness', 'Polling interval', 'Thermal protection'):
            self.assertIn(label, p.stdout)


if __name__ == '__main__':
    unittest.main()
