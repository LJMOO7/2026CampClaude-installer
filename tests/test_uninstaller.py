import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import installer
import test_installer
import uninstaller
from test_installer import command

ROBOT = '2026CampClaude'


class UninstallTests(unittest.TestCase):
    def setUp(self):
        test_installer.RepositoryTests.setUp(self)
        self.home = self.base / 'home'
        self.home.mkdir()
        for patcher in (patch.dict(os.environ, {'APPDATA': str(self.home / 'AppData')}),
                        patch('pathlib.Path.home', return_value=self.home)):
            patcher.start()
            self.addCleanup(patcher.stop)
        start = os.getcwd()
        self.addCleanup(os.chdir, start)

    def install(self):
        installer.synchronize(self.workspace)
        jdk = self.workspace / installer.STATE / 'jdk'
        jdk.mkdir()
        (jdk / 'release').write_text('17')
        installer.launchers(self.workspace, jdk, self.workspace / 'bridge')

    def uninstall(self, *arguments, answers=None):
        """Run it, answering its questions in order; with no answers, pass --yes."""
        output = io.StringIO()
        flags = list(arguments) + ([] if answers is not None or '--dry-run' in arguments else ['--yes'])
        with redirect_stdout(output), patch('builtins.input', side_effect=answers or EOFError):
            self.code = uninstaller.main(['--workspace', str(self.workspace), *flags])
        return output.getvalue()

    def commit(self, path):
        command('git', 'config', 'user.name', 'Installer Tests', cwd=path)
        command('git', 'config', 'user.email', 'installer-test@example.invalid', cwd=path)
        command('git', 'commit', '-am', 'local work', cwd=path)

    def ignore(self, path, *patterns):
        (path / '.git/info/exclude').write_text('\n'.join(patterns) + '\n')

    def test_everything_installed_is_removed_and_other_files_stay(self):
        self.install()
        (self.workspace / 'another project').mkdir()
        (self.workspace / 'notes.txt').write_text('mine')
        self.uninstall()
        self.assertEqual(sorted(p.name for p in self.workspace.iterdir()), ['another project', 'notes.txt'])

    def test_unsaved_work_is_never_deleted(self):
        def edited(path):
            (path / 'README.md').write_text('edited\n')

        def untracked(path):
            (path / 'New.java').write_text('new')

        def unpushed(path):
            edited(path)
            self.commit(path)

        def unpushed_branch(path):
            command('git', 'switch', '-c', 'idea', cwd=path)
            unpushed(path)
            command('git', 'switch', 'main', cwd=path)

        def stashed(path):
            edited(path)
            command('git', '-c', 'user.name=T', '-c', 'user.email=t@example.invalid', 'stash', cwd=path)

        def hidden_edit(path):
            command('git', 'update-index', '--assume-unchanged', 'README.md', cwd=path)
            edited(path)

        def other_origin(path):
            command('git', 'remote', 'set-url', 'origin', 'https://github.com/someone/other.git', cwd=path)

        def not_git(path):
            shutil.move(str(path / '.git'), str(self.base / 'moved-git'))

        for change in (edited, untracked, unpushed, unpushed_branch, stashed, hidden_edit, other_origin, not_git):
            with self.subTest(change.__name__):
                self.install()
                path = self.workspace / ROBOT
                change(path)
                before = sorted(p.relative_to(path) for p in path.rglob('*'))
                self.assertIn('This will be kept', self.uninstall())
                self.assertEqual(sorted(p.relative_to(path) for p in path.rglob('*')), before)
                self.assertFalse((self.workspace / 'field-pather').exists())
                installer.shutil.rmtree(self.workspace, onerror=lambda f, p, e: (os.chmod(p, 0o700), f(p)))

    def test_logs_are_moved_out_and_build_output_is_not(self):
        self.install()
        path = self.workspace / ROBOT
        self.ignore(path, 'logs/', 'build/', 'simgui.json')
        for name in ('logs/match.wpilog', 'build/robot.jar', 'simgui.json'):
            (path / name).parent.mkdir(exist_ok=True)
            (path / name).write_text(name)
        self.assertIn('logs', self.uninstall('--dry-run'))
        self.uninstall()
        self.assertFalse(path.exists())
        saved, = self.workspace.glob('2026CampClaude-saved-files-*')
        self.assertEqual((saved / ROBOT / 'logs/match.wpilog').read_text(), 'logs/match.wpilog')
        self.assertTrue((saved / ROBOT / 'simgui.json').is_file())
        self.assertFalse((saved / ROBOT / 'build').exists())

    def test_a_folder_from_before_the_installer_needs_its_own_yes(self):
        self.workspace.mkdir()
        path = self.workspace / ROBOT
        command('git', 'clone', f'https://github.com/LJMOO7/{ROBOT}.git', path)
        self.install()
        self.assertIn('were here before', self.uninstall())
        self.assertTrue(path.is_dir())
        self.install()
        self.uninstall(answers=['n', 'y'])
        self.assertTrue(path.is_dir())
        self.install()
        self.uninstall(answers=['y', 'y'])
        self.assertFalse(path.exists())

    def test_dry_run_no_and_no_answer_remove_nothing(self):
        self.install()
        before = sorted(self.workspace.rglob('*'))
        self.uninstall('--dry-run')
        self.uninstall(answers=['n'])
        self.uninstall(answers=[])
        self.assertEqual(sorted(self.workspace.rglob('*')), before)

    def test_work_added_while_the_questions_are_open_is_kept(self):
        self.install()
        work = self.workspace / ROBOT / 'New.java'

        def answer(_question):
            work.write_text('new')
            return 'y'

        with redirect_stdout(io.StringIO()), patch('builtins.input', side_effect=answer):
            with self.assertRaisesRegex(installer.InstallError, 'not committed'):
                uninstaller.main(['--workspace', str(self.workspace)])
        self.assertEqual(work.read_text(), 'new')
        self.assertTrue((self.workspace / installer.STATE / 'installed.json').is_file())

    def test_a_folder_without_an_installation_is_left_alone(self):
        self.workspace.mkdir()
        command('git', 'clone', f'https://github.com/LJMOO7/{ROBOT}.git', self.workspace / ROBOT)
        with self.assertRaisesRegex(installer.InstallError, 'Nothing installed'):
            self.uninstall()
        self.assertTrue((self.workspace / ROBOT / 'README.md').is_file())

    def test_a_launcher_the_user_wrote_is_kept(self):
        self.install()
        suffix = '.cmd' if sys.platform == 'win32' else '.command'
        mine = self.workspace / ('Start-Simulator' + suffix)
        mine.write_text('echo mine\n')
        self.uninstall()
        self.assertEqual(mine.read_text(), 'echo mine\n')

    def test_bridge_is_removed_and_its_settings_only_when_asked(self):
        if sys.platform == 'win32':
            bridge = self.base / 'Tools/SimControllerBridge.exe'
            binary = bridge
            settings = self.home / 'AppData/Sim Controller Bridge'
        else:
            bridge = self.base / 'Apps/Sim Controller Bridge.app'
            binary = bridge / 'Contents/MacOS/SimControllerBridge'
            settings = self.home / 'Library/Application Support/Sim Controller Bridge'
        settings.mkdir(parents=True)
        for answers, kept in ((None, True), (['n', 'y'], True), (['y', 'y'], False)):
            self.install()
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_text('app')
            (self.base / bridge.parent.name / 'mine.txt').write_text('mine')
            installer.update_record(self.workspace, bridge=str(bridge))
            real = subprocess.run
            with patch('uninstaller.subprocess.run', side_effect=lambda c, *a, **k: real(c, *a, **k) if c[0] != 'defaults' else None):
                self.uninstall(answers=answers)
            self.assertFalse(bridge.exists())
            self.assertTrue((bridge.parent / 'mine.txt').is_file())
            self.assertEqual(settings.is_dir(), kept)

    def test_a_recorded_path_that_is_not_the_bridge_is_not_removed(self):
        self.install()
        other = self.base / 'Important'
        other.mkdir()
        installer.update_record(self.workspace, bridge=str(other))
        self.uninstall()
        self.assertTrue(other.is_dir())

    @unittest.skipIf(os.name == 'nt', 'Uses a Unix program')
    def test_only_programs_inside_the_folder_are_stopped(self):
        folder = self.base / 'jdk'
        folder.mkdir()
        shutil.copy('/bin/sleep', folder / 'java')
        if sys.platform == 'darwin':
            subprocess.run(['codesign', '--force', '--sign', '-', folder / 'java'], capture_output=True)
        inside = subprocess.Popen([folder / 'java', '30'])
        outside = subprocess.Popen(['/bin/sleep', '30'])
        try:
            self.assertEqual(uninstaller.running_programs(folder), [inside.pid])
            # Reap it as its real parent would, so it does not linger in the process list.
            with patch('uninstaller.time.sleep', side_effect=lambda _: inside.poll()):
                uninstaller.stop_programs(folder)
            self.assertIsNotNone(inside.wait(5))
            self.assertIsNone(outside.poll())
        finally:
            for process in (inside, outside):
                process.kill()
                process.wait()


if __name__ == '__main__':
    unittest.main()
