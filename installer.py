#!/usr/bin/env python3
"""Install/update the Java robot workspace and its separately maintained companion tools."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import signal
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import urllib.error
import zipfile

OWNER = 'LJMOO7'
REPOSITORIES = ('2026CampClaude', 'field-pather', 'sim-controller-bridge',
                'robot-sim-tools', '1208-robot-documentation')
HERE = Path(__file__).resolve().parent
STATE = '.2026campclaude'  # the installer's own folder in the workspace


class InstallError(RuntimeError):
    pass


def say(message, file=None):
    stream = file if file is not None else sys.stdout
    encoding = getattr(stream, 'encoding', None)
    if encoding:
        # Windows redirected consoles can still use cp1252. Escape display-only
        # characters there; keep real filesystem and Git arguments as Unicode.
        message = str(message).encode(encoding, errors='backslashreplace').decode(encoding)
    print(message, file=stream, flush=True)


def run(command, cwd=None, env=None, capture=False, timeout=600):
    command = [str(x) for x in command]
    if not capture:
        say('> ' + ' '.join(shlex.quote(x) for x in command))
    try:
        result = subprocess.run(command, cwd=cwd, env=env, text=True,
                                stdout=subprocess.PIPE if capture else None,
                                stderr=subprocess.PIPE if capture else None, timeout=timeout,
                                encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError(f'Could not run {command[0]}: {exc}') from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or '').strip() if capture else ''
        raise InstallError(f'{command[0]} exited with code {result.returncode}. {detail}')
    return result.stdout.strip() if capture else ''


def git(path, *arguments):
    env = dict(os.environ, GIT_TERMINAL_PROMPT='0')
    return run(['git', '-c', 'core.quotePath=false', '-C', path, *arguments], env=env, capture=True, timeout=180)


def windows_powershell_environment(**extra):
    """PowerShell 7 passes on its own module path, and Windows PowerShell then can't find commands like Get-FileHash."""
    return {**{key: value for key, value in os.environ.items() if key.upper() != 'PSMODULEPATH'}, **extra}


def read_record(workspace):
    """What earlier runs installed here; the uninstaller works from this."""
    try:
        record = json.loads((workspace / STATE / 'installed.json').read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def update_record(workspace, **changes):
    state = workspace / STATE
    state.mkdir(exist_ok=True)
    temporary = state / 'installed.json.part'
    temporary.write_text(json.dumps({**read_record(workspace), **changes}, indent=2) + '\n', encoding='utf-8')
    temporary.replace(state / 'installed.json')


def origin_matches(url, name):
    allowed = {f'https://github.com/{OWNER}/{name}', f'git@github.com:{OWNER}/{name}',
               f'ssh://git@github.com/{OWNER}/{name}'}
    url = url.strip().rstrip('/')
    if url.lower().endswith('.git'):
        url = url[:-4]
    return url.lower() in {value.lower() for value in allowed}


def preflight_repository(path, name):
    if not path.exists():
        return
    if path.is_symlink() or not path.is_dir():
        raise InstallError(f'{path} is not a normal checkout directory; leave it intact and choose another workspace.')
    try:
        top = Path(git(path, 'rev-parse', '--show-toplevel')).resolve()
    except InstallError as exc:
        raise InstallError(f'{path} already exists but is not a Git checkout. Nothing was overwritten.') from exc
    if top != path.resolve() or not origin_matches(git(path, 'config', '--get', 'remote.origin.url'), name):
        raise InstallError(f'{path} is not the expected {OWNER}/{name} checkout. Nothing was overwritten.')
    if git(path, 'status', '--porcelain'):
        raise InstallError(f'{path} has uncommitted or untracked work. Commit/stash/move it, then rerun; the installer never discards it.')
    if git(path, 'branch', '--show-current') != 'main':
        raise InstallError(f'{path} is not on main. Switch it yourself or choose another workspace.')


def synchronize(workspace):
    workspace.mkdir(parents=True, exist_ok=True)
    try:
        git(workspace, 'rev-parse', '--show-toplevel')
    except InstallError:
        pass
    else:
        raise InstallError('Choose a workspace outside existing Git checkouts, for example ~/Github.')
    # Check all existing worktrees before changing any of them.
    for name in REPOSITORIES:
        preflight_repository(workspace / name, name)
    for name in REPOSITORIES:
        destination = workspace / name
        url = f'https://github.com/{OWNER}/{name}.git'
        if not destination.exists():
            stage = Path(tempfile.mkdtemp(prefix=f'.{name}-clone-', dir=workspace))
            try:
                run(['git', 'clone', '--branch', 'main', '--single-branch', url, stage], timeout=180)
                stage.rename(destination)
                # Recorded at once, so a folder that was already here is never mistaken for ours.
                update_record(workspace, cloned=sorted({name, *read_record(workspace).get('cloned', [])}))
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
        else:
            say(f'Fetching {name}...')
            git(destination, 'fetch', 'origin', 'main')
    # Refuse unpublished or diverged commits before fast-forwarding any checkout.
    for name in REPOSITORIES:
        destination = workspace / name
        ahead = int(git(destination, 'rev-list', '--count', 'origin/main..HEAD'))
        if ahead:
            raise InstallError(f'{destination} has {ahead} unpublished/diverged commit(s). Resolve them yourself; no reset or merge was attempted.')
    revisions = {}
    for name in REPOSITORIES:
        destination = workspace / name
        git(destination, 'merge', '--ff-only', 'origin/main')
        revisions[name] = git(destination, 'rev-parse', 'HEAD')
        say(f'{name}: {revisions[name][:12]}')
    update_record(workspace, repositories=revisions)
    return revisions


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def http_open(request, timeout=30):
    context = ssl.create_default_context()
    # Python.org macOS installs may not have run Install Certificates.command.
    # Add Apple's root bundle while keeping certificate and hostname checks enabled.
    roots = Path('/etc/ssl/cert.pem')
    if sys.platform == 'darwin' and roots.is_file():
        context.load_verify_locations(cafile=str(roots))
    if isinstance(request, str):
        request = urllib.request.Request(request, headers={'User-Agent': '2026CampClaude-installer/1.0'})
    return urllib.request.urlopen(request, timeout=timeout, context=context)


def download(url, target, expected=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if expected and target.is_file() and digest(target) == expected.lower():
        return
    temporary = target.with_name(target.name + '.part')
    try:
        say(f'Downloading {target.name}...')
        request = urllib.request.Request(url, headers={'User-Agent': '2026CampClaude-installer'})
        with http_open(request) as response, temporary.open('wb') as output:
            shutil.copyfileobj(response, output)
        if expected and digest(temporary) != expected.lower():
            raise InstallError(f'Checksum verification failed for {target.name}; it was not installed.')
        temporary.replace(target)
    finally:
        if temporary.exists():
            temporary.unlink()


def safe_extract(archive, destination):
    destination.mkdir(parents=True, exist_ok=True)
    base = destination.resolve()

    def inside(name):
        candidate = (base / name.replace('\\', '/')).resolve()
        if candidate != base and base not in candidate.parents:
            raise InstallError(f'Unsafe archive path: {name}')

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as source:
            for entry in source.infolist():
                inside(entry.filename)
                if stat.S_ISLNK(entry.external_attr >> 16):
                    raise InstallError('Unexpected symbolic link in ZIP archive.')
            source.extractall(destination)
    else:
        with tarfile.open(archive) as source:
            for entry in source.getmembers():
                inside(entry.name)
                if entry.isdev() or entry.isfifo():
                    raise InstallError('Unexpected device in JDK archive.')
                if entry.issym():
                    inside(str(Path(entry.name).parent / entry.linkname))
                elif entry.islnk():
                    inside(entry.linkname)
            # Paths and links are checked above, including on older Python versions.
            source.extractall(destination, **({'filter': 'data'} if sys.version_info >= (3, 12) else {}))


def java17(home):
    home = Path(home)
    executable = home / 'bin' / ('java.exe' if os.name == 'nt' else 'java')
    if not executable.is_file():
        return False
    try:
        result = subprocess.run([str(executable), '-version'], capture_output=True, text=True, timeout=15)
        return result.returncode == 0 and bool(re.search(r'version "17(?:[.\"])', result.stderr + result.stdout))
    except (OSError, subprocess.TimeoutExpired):
        return False


def jdk_package(system, architecture):
    url = f'https://api.adoptium.net/v3/assets/latest/17/hotspot?architecture={architecture}&image_type=jdk&os={system}&vendor=eclipse'
    try:
        with http_open(url) as response:
            assets = json.load(response)
        package = assets[0]['binary']['package']
        if not re.fullmatch(r'[0-9a-fA-F]{64}', package['checksum']):
            raise ValueError('Invalid JDK checksum metadata')
        return package
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        if isinstance(error, urllib.error.HTTPError):
            error.close()
        say('JDK API unavailable; trying Adoptium’s official GitHub release...')
    with http_open('https://api.github.com/repos/adoptium/temurin17-binaries/releases/latest') as response:
        release = json.load(response)
    suffix = '.zip' if system == 'windows' else '.tar.gz'
    prefix = f'OpenJDK17U-jdk_{architecture}_{system}_hotspot_'
    assets = {asset['name']: asset['browser_download_url'] for asset in release['assets']}
    names = [name for name in assets if name.startswith(prefix) and name.endswith(suffix)]
    if len(names) != 1 or names[0] + '.sha256.txt' not in assets:
        raise InstallError('No compatible official Java 17 archive found. Install WPILib 2026 and rerun.')
    name = names[0]
    with http_open(assets[name + '.sha256.txt']) as response:
        checksum = response.read().decode('ascii').strip().split()[0]
    if not re.fullmatch(r'[0-9a-fA-F]{64}', checksum):
        raise InstallError('Official JDK checksum metadata is invalid; no JDK was installed.')
    return {'name': name, 'link': assets[name], 'checksum': checksum}


def find_java(state, requested=None, allow_download=True):
    candidates = [requested] if requested else []
    if not requested:
        candidates += [os.environ.get('JAVA_HOME'), Path.home() / 'wpilib/2026/jdk',
                       Path(os.environ.get('PUBLIC', 'C:/Users/Public')) / 'wpilib/2026/jdk']
        if sys.platform == 'darwin':
            result = subprocess.run(['/usr/libexec/java_home', '-v', '17'], capture_output=True, text=True)
            if result.returncode == 0:
                candidates.append(result.stdout.strip())
        executable = shutil.which('java')
        if executable:
            result = subprocess.run([executable, '-XshowSettings:properties', '-version'], capture_output=True, text=True)
            match = re.search(r'^\s*java.home = (.+)$', result.stderr + result.stdout, re.MULTILINE)
            if match:
                candidates.append(match.group(1).strip())
        candidates += list((state / 'jdk').glob('**/release')) if (state / 'jdk').exists() else []
    for candidate in candidates:
        if candidate:
            candidate = Path(candidate).expanduser()
            if candidate.name == 'release':
                candidate = candidate.parent
            if java17(candidate):
                return candidate.resolve()
    if requested or not allow_download:
        raise InstallError('Java 17 was not found. Install WPILib 2026 or pass --java-home /path/to/jdk17.')
    system = {'darwin': 'mac', 'win32': 'windows'}.get(sys.platform)
    if not system:
        raise InstallError('Automatic JDK installation is supported on macOS and Windows only.')
    architecture = 'aarch64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x64'
    if system == 'windows':
        architecture = 'x64'  # Match WPILib's desktop JNI and the Windows bridge.
    package = jdk_package(system, architecture)
    archive = state / 'downloads' / Path(package['name']).name
    download(package['link'], archive, package['checksum'])
    stage = Path(tempfile.mkdtemp(prefix='jdk-stage-', dir=state))
    try:
        safe_extract(archive, stage)
        homes = [p.parent for p in stage.glob('**/release') if java17(p.parent)]
        if len(homes) != 1:
            raise InstallError('Downloaded archive did not contain one usable Java 17 JDK.')
        relative = homes[0].relative_to(stage)
        target = state / 'jdk'
        if target.exists():
            shutil.rmtree(target)
        stage.rename(target)
        return target / relative
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def same_bundle(left, right):
    if not right.is_dir() or right.is_symlink():
        return False
    def contents(directory):
        return {p.relative_to(directory): digest(p) for p in directory.rglob('*') if p.is_file()}
    return contents(left) == contents(right)


def close_mac_bridge(application):
    binary = application / 'Contents/MacOS/SimControllerBridge'
    result = subprocess.run(['pgrep', '-f', '^' + re.escape(str(binary)) + r'($| )'], capture_output=True, text=True)
    for value in result.stdout.split():
        say('Closing the installed controller bridge before updating it...')
        try:
            os.kill(int(value), signal.SIGTERM)
        except ProcessLookupError:
            continue
    for _ in range(50):
        if subprocess.run(['pgrep', '-f', '^' + re.escape(str(binary)) + r'($| )'], stdout=subprocess.DEVNULL).returncode:
            return
        time.sleep(.1)
    raise InstallError('Quit Sim Controller Bridge and rerun; the installed app was not replaced.')


def install_bridge(workspace, state, applications=None):
    bridge = workspace / 'sim-controller-bridge'
    if sys.platform == 'darwin':
        if not shutil.which('swiftc'):
            raise InstallError('Install Xcode Command Line Tools (xcode-select --install), then rerun.')
        run(['bash', bridge / 'macos/build-app.sh', '--no-install'], cwd=bridge)
        built = bridge / 'macos/build/Sim Controller Bridge.app'
        if not (built / 'Contents/MacOS/SimControllerBridge').is_file():
            raise InstallError('The bridge build did not produce the expected macOS app.')
        parent = Path(applications).expanduser().resolve() if applications else (
            Path('/Applications') if Path('/Applications/Sim Controller Bridge.app').exists()
            and os.access('/Applications', os.W_OK) else Path.home() / 'Applications')
        parent.mkdir(parents=True, exist_ok=True)
        destination = parent / built.name
        if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
            raise InstallError(f'{destination} is not a normal app bundle; choose another application directory.')
        if same_bundle(built, destination):
            say('The installed bridge already matches this build; keeping its running instance and permissions.')
            return destination
        close_mac_bridge(destination)
        stage = parent / '.SimControllerBridge-installing.app'
        backup = parent / '.SimControllerBridge-previous.app'
        if stage.exists() or backup.exists():
            raise InstallError(f'An earlier bridge install is unfinished in {parent}; inspect its staging/backup before rerunning.')
        shutil.copytree(built, stage)
        try:
            if destination.exists():
                destination.rename(backup)
            try:
                stage.rename(destination)
            except OSError:
                if backup.exists():
                    backup.rename(destination)
                raise
            if backup.exists():
                shutil.rmtree(backup)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
        if applications is None:
            # A changed ad-hoc signature can leave old TCC switches enabled but ineffective.
            # Custom test destinations deliberately leave the user's privacy settings alone.
            for service in ('Accessibility', 'ListenEvent'):
                try:
                    subprocess.run(['tccutil', 'reset', service, 'org.simcontrollerbridge.app'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
                except (OSError, subprocess.TimeoutExpired):
                    say('Re-grant bridge permissions in System Settings > Privacy & Security.')
        say('Bridge installed. Re-grant Accessibility and Input Monitoring if macOS asks.')
        return destination
    destination = Path(applications).expanduser().resolve() if applications else Path(os.environ['LOCALAPPDATA']) / 'Programs/Sim Controller Bridge'
    run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', HERE / 'windows-bridge.ps1',
         '-SourceRoot', bridge, '-Destination', destination, '-Cache', state / 'downloads'],
        env=windows_powershell_environment(), timeout=600)
    return destination / 'SimControllerBridge.exe'


def launchers(workspace, java, bridge=None):
    robot = workspace / '2026CampClaude'
    tools = workspace / 'robot-sim-tools'
    guide = workspace / '1208-robot-documentation/index.html'
    # A copy, so uninstalling still works after the downloaded installer folder is gone.
    uninstaller = workspace / STATE / 'uninstaller/uninstaller.py'
    uninstaller.parent.mkdir(parents=True, exist_ok=True)
    for name in ('installer.py', 'uninstaller.py'):
        shutil.copyfile(HERE / name, uninstaller.with_name(name))
    if sys.platform == 'darwin':
        files = {
            'Start-Simulator.command': f'export JAVA_HOME={shlex.quote(str(java))}\ncd {shlex.quote(str(robot))}\nexec ./gradlew simulateJava\n',
            'Start-Scenario-Report.command': f'exec {shlex.quote(sys.executable)} {shlex.quote(str(tools / "scenario-report/serve.py"))} {shlex.quote(str(robot))}\n',
            'Open-Team-Guide.command': f'exec open {shlex.quote(str(guide))}\n',
            'Uninstall-2026CampClaude.command': f'PYTHON={shlex.quote(sys.executable)}\n[ -x "$PYTHON" ] || PYTHON=python3\nexec "$PYTHON" {shlex.quote(str(uninstaller))} --workspace {shlex.quote(str(workspace))}\n',
        }
        if bridge:
            files['Open-Controller-Bridge.command'] = f'exec open {shlex.quote(str(bridge))}\n'
        for name, text in files.items():
            path = workspace / name
            path.write_text('#!/bin/bash\nset -euo pipefail\n' + text)
            path.chmod(0o755)
    else:
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        files = {
            'Start-Simulator': f'$env:JAVA_HOME = {quote(java)}\nSet-Location -LiteralPath {quote(robot)}\n& {quote(java / "bin/java.exe")} -Xmx64m -Xms64m -classpath {quote(robot / "gradle/wrapper/gradle-wrapper.jar")} org.gradle.wrapper.GradleWrapperMain simulateJava\nif ($LASTEXITCODE) {{ exit $LASTEXITCODE }}\n',
            'Start-Scenario-Report': f'& {quote(sys.executable)} {quote(tools / "scenario-report/serve.py")} {quote(robot)}\nif ($LASTEXITCODE) {{ exit $LASTEXITCODE }}\n',
            'Open-Team-Guide': f'Start-Process {quote(guide)}\n',
            'Uninstall-2026CampClaude': f'$python = {quote(sys.executable)}\nif (!(Test-Path -LiteralPath $python)) {{ $python = "python" }}\n& $python {quote(uninstaller)} --workspace {quote(workspace)}\nif ($LASTEXITCODE) {{ exit $LASTEXITCODE }}\n',
        }
        if bridge:
            files['Open-Controller-Bridge'] = f'Start-Process {quote(bridge)}\n'
        for name, text in files.items():
            (workspace / (name + '.ps1')).write_text("$ErrorActionPreference = 'Stop'\n$env:PYTHONUTF8 = '1'\n" + text, encoding='utf-8-sig')
            (workspace / (name + '.cmd')).write_bytes(('@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0' + name + '.ps1"\r\nif errorlevel 1 pause\r\n').encode('ascii'))
        # This one deletes itself. cmd reads a bracketed block in one go, so it can still finish. It ends with
        # 'exit', which closes the window: after 'exit /b', cmd looks for the deleted file and reports an error.
        name = 'Uninstall-2026CampClaude'
        (workspace / (name + '.cmd')).write_bytes(('@echo off\r\n(\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0' + name + '.ps1"\r\npause\r\nexit\r\n)\r\n').encode('ascii'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=Path.home() / 'Github')
    parser.add_argument('--sync-only', action='store_true', help='Fetch/update repositories without building/installing apps.')
    parser.add_argument('--skip-bridge', action='store_true', help='Keep the existing bridge installation.')
    parser.add_argument('--skip-build', action='store_true', help='Skip the Java build.')
    parser.add_argument('--java-home', type=Path)
    parser.add_argument('--no-jdk-download', action='store_true')
    parser.add_argument('--applications-dir', type=Path, help='Override the bridge installation directory.')
    options = parser.parse_args(argv)
    if not shutil.which('git'):
        raise InstallError('Git was not found. Run the platform launcher to set up prerequisites first.')
    if not options.sync_only and sys.platform not in ('darwin', 'win32'):
        raise InstallError('Full installation supports macOS and Windows; --sync-only is also available elsewhere.')
    workspace = options.workspace.expanduser().resolve()
    synchronize(workspace)
    if options.sync_only:
        say('Repositories are current. No apps were built or installed.')
        return 0
    state = workspace / STATE
    state.mkdir(exist_ok=True)
    java = find_java(state, options.java_home, not options.no_jdk_download)
    say(f'Using Java 17: {java}')
    env = dict(os.environ, JAVA_HOME=str(java))
    robot = workspace / '2026CampClaude'
    # Run the standard wrapper directly through Java: no cmd.exe quoting issues for
    # workspace paths containing spaces, ampersands or percent characters.
    command = [java / 'bin' / ('java.exe' if os.name == 'nt' else 'java'),
               '-Xmx64m', '-Xms64m', '-classpath', robot / 'gradle/wrapper/gradle-wrapper.jar',
               'org.gradle.wrapper.GradleWrapperMain']
    # Not 'build', which also runs the whole test suite. simulateExternalJavaRelease starts nothing: it
    # downloads and unpacks what the simulator needs, so its first start works without internet.
    tasks = [] if options.skip_build else ['assemble', 'simulateExternalJavaRelease']
    run(command + tasks + ['fetchFieldPather', '--console=plain'], cwd=robot, env=env, timeout=1200)
    bridge = None if options.skip_bridge else install_bridge(workspace, state, options.applications_dir)
    if bridge:
        update_record(workspace, bridge=str(bridge))
    launchers(workspace, java, bridge)
    update_record(workspace, java_home=str(java))
    say(f'\nInstalled in {workspace}. Use Start-Simulator and then Open-Controller-Bridge.')
    say('In the simulator GUI select DS > Turn off DS; then enable from the bridge when ready.')
    say('Field Pather: http://localhost:5800/pather.html | Reports: http://localhost:8765/ (start its launcher).')
    say('To remove all of this later, use Uninstall-2026CampClaude in the same folder.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (InstallError, OSError, ValueError, KeyboardInterrupt) as error:
        say(f'INSTALLATION STOPPED: {error}', file=sys.stderr)
        sys.exit(1)
