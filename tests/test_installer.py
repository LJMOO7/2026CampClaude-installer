import hashlib
import io
import json
import os
import ssl
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import urllib.error

import installer


def command(*arguments, cwd=None):
    return subprocess.run([str(x) for x in arguments], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.remotes = self.base / 'remotes'
        self.seed = self.base / 'seed'
        self.remotes.mkdir()
        command('git', 'init', '-b', 'main', self.seed)
        command('git', 'config', 'user.name', 'Installer Tests', cwd=self.seed)
        command('git', 'config', 'user.email', 'installer-test@example.invalid', cwd=self.seed)
        (self.seed / 'README.md').write_text('initial\n')
        command('git', 'add', '.', cwd=self.seed)
        command('git', 'commit', '-m', 'initial', cwd=self.seed)
        for name in installer.REPOSITORIES:
            command('git', 'clone', '--bare', self.seed, self.remotes / (name + '.git'))
        self.workspace = self.base / "workspace with spaces & team's files 測試"
        # Keep canonical public origin URLs, but redirect transport to local fixtures.
        self.environ = patch.dict(os.environ, {
            'GIT_CONFIG_COUNT': '1',
            'GIT_CONFIG_KEY_0': 'url.' + self.remotes.as_uri() + '/.insteadOf',
            'GIT_CONFIG_VALUE_0': 'https://github.com/LJMOO7/',
        })
        self.environ.start()
        self.addCleanup(self.environ.stop)

    def update_remote(self, name):
        path = self.base / ('update-' + name)
        command('git', 'clone', self.remotes / (name + '.git'), path)
        command('git', 'config', 'user.name', 'Installer Tests', cwd=path)
        command('git', 'config', 'user.email', 'installer-test@example.invalid', cwd=path)
        (path / 'README.md').write_text('updated\n')
        command('git', 'commit', '-am', 'remote update', cwd=path)
        command('git', 'push', 'origin', 'main', cwd=path)
        return command('git', 'rev-parse', 'HEAD', cwd=path)

    def test_clone_then_fast_forward_all_repositories(self):
        first = installer.synchronize(self.workspace)
        new = self.update_remote('field-pather')
        second = installer.synchronize(self.workspace)
        self.assertNotEqual(first['field-pather'], new)
        self.assertEqual(second['field-pather'], new)
        self.assertEqual(len(second), 5)

    def test_dirty_last_checkout_stops_before_updating_first_checkout(self):
        first = installer.synchronize(self.workspace)
        self.update_remote('2026CampClaude')
        work = self.workspace / '1208-robot-documentation/draft.txt'
        work.write_text('keep my work\n')
        with self.assertRaisesRegex(installer.InstallError, 'uncommitted or untracked'):
            installer.synchronize(self.workspace)
        self.assertEqual(command('git', 'rev-parse', 'HEAD', cwd=self.workspace / '2026CampClaude'), first['2026CampClaude'])
        self.assertEqual(work.read_text(), 'keep my work\n')

    def test_unpublished_commits_are_not_reset(self):
        installer.synchronize(self.workspace)
        path = self.workspace / '2026CampClaude'
        command('git', 'config', 'user.name', 'Installer Tests', cwd=path)
        command('git', 'config', 'user.email', 'installer-test@example.invalid', cwd=path)
        (path / 'README.md').write_text('unpublished\n')
        command('git', 'commit', '-am', 'local work', cwd=path)
        head = command('git', 'rev-parse', 'HEAD', cwd=path)
        with self.assertRaisesRegex(installer.InstallError, 'unpublished/diverged'):
            installer.synchronize(self.workspace)
        self.assertEqual(command('git', 'rev-parse', 'HEAD', cwd=path), head)

    def test_wrong_branch_is_not_switched(self):
        installer.synchronize(self.workspace)
        path = self.workspace / 'field-pather'
        command('git', 'switch', '-c', 'my-work', cwd=path)
        with self.assertRaisesRegex(installer.InstallError, 'not on main'):
            installer.synchronize(self.workspace)
        self.assertEqual(command('git', 'branch', '--show-current', cwd=path), 'my-work')

    def test_non_repository_and_wrong_origin_are_preserved(self):
        path = self.workspace / '2026CampClaude'
        path.mkdir(parents=True)
        (path / 'personal.txt').write_text('keep')
        with self.assertRaisesRegex(installer.InstallError, 'not a Git checkout'):
            installer.synchronize(self.workspace)
        self.assertEqual((path / 'personal.txt').read_text(), 'keep')
        (path / 'personal.txt').unlink()
        path.rmdir()
        installer.synchronize(self.workspace)
        command('git', 'remote', 'set-url', 'origin', 'https://github.com/someone/other.git', cwd=path)
        with self.assertRaisesRegex(installer.InstallError, 'not the expected'):
            installer.synchronize(self.workspace)

    def test_nested_workspace_rejected(self):
        with self.assertRaisesRegex(installer.InstallError, 'outside existing Git checkouts'):
            installer.synchronize(self.seed / 'nested')


class SafetyAndLauncherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_zip_traversal_and_symbolic_links_rejected(self):
        for name in ('../outside', '..\\outside'):
            path = self.root / 'bad.zip'
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr(name, 'outside')
            with self.assertRaises(installer.InstallError):
                installer.safe_extract(path, self.root / 'extract')
        self.assertFalse((self.root / 'outside').exists())
        with zipfile.ZipFile(path, 'w') as z:
            entry = zipfile.ZipInfo('symlink')
            entry.external_attr = 0o120777 << 16
            z.writestr(entry, '/outside')
        with self.assertRaisesRegex(installer.InstallError, 'symbolic link'):
            installer.safe_extract(path, self.root / 'extract')

    def test_tar_escaping_link_rejected(self):
        path = self.root / 'bad.tar.gz'
        with tarfile.open(path, 'w:gz') as source:
            entry = tarfile.TarInfo('escape')
            entry.type = tarfile.SYMTYPE
            entry.linkname = '../../outside'
            source.addfile(entry)
        with self.assertRaises(installer.InstallError):
            installer.safe_extract(path, self.root / 'extract')

    def test_unchanged_app_bundle_is_detected_without_replacing_it(self):
        built = self.root / 'Built.app'
        installed = self.root / 'Installed.app'
        built.mkdir()
        installed.mkdir()
        (built / 'app').write_bytes(b'same executable')
        (installed / 'app').write_bytes(b'same executable')
        self.assertTrue(installer.same_bundle(built, installed))
        (installed / 'app').write_bytes(b'changed executable')
        self.assertFalse(installer.same_bundle(built, installed))

    def test_bad_download_does_not_replace_old_file(self):
        target = self.root / 'jdk.zip'
        target.write_bytes(b'old file')
        wanted = hashlib.sha256(b'good new file').hexdigest()
        with patch('urllib.request.urlopen', return_value=io.BytesIO(b'corrupt')):
            with self.assertRaisesRegex(installer.InstallError, 'Checksum'):
                installer.download('https://example.invalid/jdk', target, wanted)
        self.assertEqual(target.read_bytes(), b'old file')
        self.assertFalse(target.with_name('jdk.zip.part').exists())

    def test_downloads_keep_tls_verification_enabled(self):
        with patch('urllib.request.urlopen', return_value=io.BytesIO(b'ok')) as network:
            with installer.http_open('https://example.invalid') as response:
                self.assertEqual(response.read(), b'ok')
        context = network.call_args.kwargs['context']
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_verified_download_is_reused_without_network(self):
        target = self.root / 'jdk.zip'
        target.write_bytes(b'verified')
        with patch('urllib.request.urlopen') as network:
            installer.download('https://example.invalid/jdk', target, hashlib.sha256(b'verified').hexdigest())
            network.assert_not_called()

    def test_java_version_is_checked_not_assumed(self):
        home = self.root / 'jdk'
        (home / 'bin').mkdir(parents=True)
        (home / 'bin' / ('java.exe' if os.name == 'nt' else 'java')).touch()
        with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, '', 'openjdk version "17.0.17"')):
            self.assertTrue(installer.java17(home))
        with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0, '', 'openjdk version "25.0.1"')):
            self.assertFalse(installer.java17(home))
        with patch('installer.java17', return_value=False):
            with self.assertRaisesRegex(installer.InstallError, 'Java 17'):
                installer.find_java(self.root, requested=home)

    def test_official_github_jdk_fallback_when_vendor_api_is_blocked(self):
        name = 'OpenJDK17U-jdk_x64_windows_hotspot_17.0.17_10.zip'
        checksum = 'a' * 64
        release = {'assets': [
            {'name': name, 'browser_download_url': 'https://github.com/vendor/jdk.zip'},
            {'name': name + '.sha256.txt', 'browser_download_url': 'https://github.com/vendor/jdk.sha256.txt'},
        ]}
        blocked = urllib.error.HTTPError('https://api.adoptium.net', 403, 'Forbidden', {}, None)
        with patch('installer.http_open', side_effect=[blocked, io.BytesIO(json.dumps(release).encode()), io.BytesIO(checksum.encode())]):
            package = installer.jdk_package('windows', 'x64')
        self.assertEqual(package['name'], name)
        self.assertEqual(package['checksum'], checksum)

    def test_portable_jdk_is_extracted_and_selected_when_no_java17_exists(self):
        state = self.root / 'state'
        state.mkdir()
        package = self.root / 'fixture.zip'
        with zipfile.ZipFile(package, 'w') as output:
            output.writestr('jdk-17/release', 'JAVA_VERSION="17.0.17"')
        metadata = [{'binary': {'package': {'name': 'jdk.zip', 'link': 'https://example.invalid/jdk.zip', 'checksum': '0' * 64}}}]

        def supply_download(_url, target, _checksum):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(package.read_bytes())

        def is_downloaded_java(home):
            return 'jdk-stage-' in str(home) and (Path(home) / 'release').is_file()

        with patch('sys.platform', 'win32'), patch('shutil.which', return_value=None), \
             patch('installer.java17', side_effect=is_downloaded_java), \
             patch('installer.download', side_effect=supply_download), \
             patch('installer.http_open', return_value=io.BytesIO(json.dumps(metadata).encode())):
            home = installer.find_java(state)
        self.assertEqual(home, state / 'jdk/jdk-17')
        self.assertTrue((home / 'release').is_file())

    def test_unicode_paths_can_be_logged_to_legacy_windows_consoles(self):
        binary = io.BytesIO()
        stream = io.TextIOWrapper(binary, encoding='cp1252', errors='strict')
        installer.say('workspace 測試 & files', file=stream)
        self.assertIn('workspace \\u6e2c\\u8a66 & files', binary.getvalue().decode('cp1252'))

    def test_windows_launchers_quote_paths_and_use_utf8_bom(self):
        workspace = self.root / "team's workspace & robot"
        workspace.mkdir()
        with patch('sys.platform', 'win32'):
            installer.launchers(workspace, workspace / 'jdk', workspace / 'Bridge.exe')
        text = (workspace / 'Start-Simulator.ps1').read_text(encoding='utf-8-sig')
        self.assertIn("team''s workspace & robot", text)
        self.assertTrue((workspace / 'Start-Simulator.ps1').read_bytes().startswith(b'\xef\xbb\xbf'))
        self.assertNotIn(b'\r\r\n', (workspace / 'Start-Simulator.cmd').read_bytes())

    def test_mac_launchers_are_syntactically_valid_with_quoted_paths(self):
        if os.name == 'nt':
            self.skipTest('Bash syntax is checked on macOS')
        workspace = self.root / "team's workspace & robot"
        workspace.mkdir()
        with patch('sys.platform', 'darwin'):
            installer.launchers(workspace, workspace / 'jdk')
        self.assertTrue((workspace / 'Uninstall-2026CampClaude.command').is_file())
        for path in workspace.glob('*.command'):
            command('bash', '-n', path)
            self.assertTrue(os.access(path, os.X_OK))

    def test_install_builds_without_running_the_tests(self):
        with patch('installer.synchronize'), patch('installer.find_java', return_value=self.root / 'jdk'), \
             patch('installer.launchers'), patch('installer.run') as run, patch('sys.platform', 'darwin'), \
             patch('shutil.which', return_value='git'):  # on Windows, pretending to be a Mac hides git.exe
            installer.main(['--workspace', str(self.root), '--skip-bridge'])
        arguments = [str(value) for value in run.call_args.args[0]]
        self.assertIn('assemble', arguments)
        self.assertIn('simulateExternalJavaRelease', arguments)
        self.assertFalse({'build', 'check', 'test'} & set(arguments))

    def test_skipping_the_bridge_keeps_the_record_of_the_installed_one(self):
        installer.update_record(self.root, bridge='/somewhere/Bridge', cloned=['field-pather'])
        with patch('installer.synchronize'), patch('installer.find_java', return_value=self.root / 'jdk'), \
             patch('installer.launchers'), patch('installer.run'), patch('sys.platform', 'darwin'), \
             patch('shutil.which', return_value='git'):  # on Windows, pretending to be a Mac hides git.exe
            installer.main(['--workspace', str(self.root), '--skip-bridge'])
        self.assertEqual(installer.read_record(self.root)['bridge'], '/somewhere/Bridge')
        self.assertEqual(installer.read_record(self.root)['cloned'], ['field-pather'])

    def test_windows_powershell_does_not_get_the_module_path_of_powershell_7(self):
        with patch.dict(os.environ, {'PSModulePath': 'C:/Program Files/PowerShell/7/Modules', 'KEPT': 'yes'}):
            environment = installer.windows_powershell_environment(EXTRA='1')
        self.assertNotIn('PSMODULEPATH', [key.upper() for key in environment])
        self.assertEqual((environment['KEPT'], environment['EXTRA']), ('yes', '1'))

    def test_sync_only_never_installs_a_jdk_or_bridge(self):
        with patch('installer.synchronize', return_value={}), patch('installer.find_java') as java, patch('installer.install_bridge') as bridge:
            self.assertEqual(installer.main(['--workspace', str(self.root), '--sync-only']), 0)
            java.assert_not_called()
            bridge.assert_not_called()


if __name__ == '__main__':
    unittest.main()
