#!/usr/bin/env python3
"""Remove what the 2026CampClaude installer added. Work that exists only on this computer is kept."""
from __future__ import annotations

import argparse
from fnmatch import fnmatch
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import time

from installer import InstallError, REPOSITORIES, STATE, git, origin_matches, read_record, say, \
    windows_powershell_environment

LAUNCHERS = ('Start-Simulator', 'Start-Scenario-Report', 'Open-Team-Guide', 'Open-Controller-Bridge',
             'Uninstall-2026CampClaude')
# Ignored by Git and made again by a build or a simulator run. Anything else Git ignores, such as
# logs, exists only here, so it is moved out before its folder is deleted.
REBUILT = ('build', 'bin', '.gradle', '__pycache__', '*.py[cod]', 'node_modules', 'ctre_sim', 'networktables.json',
           'networktables.json.bck', 'hs_err_pid*.log', '.DS_Store', 'Thumbs.db')
PAGE = ('src/main/deploy/pather.html', 'src/main/deploy/pather.js', 'src/main/deploy/pather-fields',
        'src/main/deploy/field-picker.version')
BRIDGE_ID = 'org.simcontrollerbridge.app'


def reason_to_keep(path, name):
    """Why deleting this checkout could lose something, or None if all of it is on GitHub."""
    if path.is_symlink() or not path.is_dir():
        return 'it is not a normal folder'
    if not shutil.which('git'):
        return 'Git is missing, so it could not be checked for unsaved work'
    try:
        if (Path(git(path, 'rev-parse', '--show-toplevel')).resolve() != path.resolve()
                or not origin_matches(git(path, 'config', '--get', 'remote.origin.url'), name)):
            return 'it is not a copy of the team repository'
        if git(path, 'status', '--porcelain'):
            return 'it has changes that are not committed'
        if any(not line.startswith('H') for line in git(path, 'ls-files', '-v').splitlines()):
            return 'Git was told to overlook changes to some of its files'
        if git(path, 'stash', 'list'):
            return 'it has stashed changes'
        if git(path, 'worktree', 'list', '--porcelain').count('worktree ') > 1:
            return 'another working folder depends on it'
        ahead = int(git(path, 'rev-list', '--count', 'HEAD', '--branches', '--tags', '--not', '--remotes=origin'))
        if ahead:
            return f'it has {ahead} commit(s) that are not on GitHub'
    except (InstallError, ValueError) as error:
        return f'it could not be checked for unsaved work ({error})'
    return None


def local_files(path):
    """Ignored files in a checkout that nothing would make again."""
    entries = [entry[3:].rstrip('/') for entry in git(path, 'status', '--porcelain', '--ignored', '-z').split('\0')
               if entry.startswith('!! ')]
    version = path / 'src/main/deploy/field-picker.version'
    own_page = version.is_file() and 'local copy' in version.read_text(encoding='utf-8', errors='replace')
    return [entry for entry in entries
            if not any(fnmatch(entry.rsplit('/', 1)[-1], pattern) for pattern in REBUILT)
            and (own_page or entry not in PAGE)]


def save_local_files(path, saved):
    for entry in local_files(path):
        source, target = path / entry, saved / path.name / entry
        if not os.path.lexists(source):
            raise InstallError(f'Could not save {source}, so {path} was not deleted.')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))


def remove_tree(path):
    """Delete a folder. Renaming it first means a folder that is in use stays whole."""
    moved = path.with_name(f'.removing-{path.name}-{os.getpid()}')
    try:
        path.rename(moved)
    except OSError as error:
        raise InstallError(f'Could not remove {path}: {error}. Close VS Code, the simulator and the bridge, '
                           'then run the uninstaller again.') from error

    def make_writable(function, name, _error):
        os.chmod(name, stat.S_IWRITE | stat.S_IREAD)  # Git marks its files read-only, which blocks Windows.
        function(name)

    target, handler = str(moved), {}
    if os.name == 'nt':
        target = '\\\\?\\' + target  # Lets Windows delete paths longer than 260 characters.
        handler = {'onexc' if sys.version_info >= (3, 12) else 'onerror': make_writable}
    try:
        shutil.rmtree(target, **handler)
    except OSError as error:
        raise InstallError(f'Could not finish deleting {moved}: {error}. Delete that folder yourself.') from error


def running_programs(folder):
    prefixes = tuple({str(folder) + os.sep, str(folder.resolve()) + os.sep})
    listing = subprocess.run(['ps', '-xo', 'pid=,comm='], capture_output=True, text=True, errors='replace').stdout
    rows = (line.strip().split(None, 1) for line in listing.splitlines())
    return [int(row[0]) for row in rows if len(row) == 2 and row[1].startswith(prefixes)]


def stop_programs(folder):
    """Stop programs whose own executable is inside this folder, and no others."""
    if sys.platform == 'win32':
        script = ('Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($env:UNINSTALL_FOLDER, '
                  '[StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { Stop-Process -Id $_.Id -Force; '
                  '[void]$_.WaitForExit(5000) }')
        subprocess.run(['powershell.exe', '-NoProfile', '-Command', script], timeout=60,
                       env=windows_powershell_environment(UNINSTALL_FOLDER=str(folder) + os.sep))
        return
    for process in running_programs(folder):
        try:
            os.kill(process, signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _ in range(50):
        if not running_programs(folder):
            return
        time.sleep(.1)
    raise InstallError(f'A program in {folder} is still running. Quit it, then run the uninstaller again.')


def installed_bridge(record):
    """The recorded bridge, only if that path still holds the bridge."""
    if not record.get('bridge'):
        return None
    bridge = Path(record['bridge'])
    if bridge.name == 'Sim Controller Bridge.app':
        ours = not bridge.is_symlink() and (bridge / 'Contents/MacOS/SimControllerBridge').is_file()
    else:
        ours = bridge.name == 'SimControllerBridge.exe' and bridge.is_file()
    return bridge if ours else None


def remove_bridge(bridge):
    if bridge.suffix == '.app':
        stop_programs(bridge)
        remove_tree(bridge)
        if bridge.parent in (Path('/Applications'), Path.home() / 'Applications'):
            for service in ('Accessibility', 'ListenEvent'):
                subprocess.run(['tccutil', 'reset', service, BRIDGE_ID], capture_output=True, timeout=15)
        return
    folder = bridge.parent
    stop_programs(folder)
    # The folder may have been chosen by hand, so delete only the files the installer put there.
    for pattern in ('SimControllerBridge.exe', 'Nefarius.ViGEm.Client.dll', 'SDL2.dll', 'README-SDL.txt',
                    'vigem-*-LICENSE*', 'microsoft.net.compilers.toolset-*-LICENSE*'):
        for file in folder.glob(pattern):
            file.unlink()
    if not any(folder.iterdir()):
        folder.rmdir()


def bridge_settings():
    base = Path(os.environ['APPDATA']) if sys.platform == 'win32' else Path.home() / 'Library/Application Support'
    folder = base / 'Sim Controller Bridge'
    return folder if folder.is_dir() and not folder.is_symlink() else None


def our_launchers(workspace):
    found = []
    for name in LAUNCHERS:
        for suffix, mark in (('.command', '#!/bin/bash\nset -euo pipefail\n'),
                             ('.ps1', "$ErrorActionPreference = 'Stop'\n$env:PYTHONUTF8 = '1'\n"),
                             ('.cmd', f'-File "%~dp0{name}.ps1"')):
            path = workspace / (name + suffix)
            if path.is_file() and not path.is_symlink() and mark in path.read_text(encoding='utf-8-sig', errors='replace'):
                found.append(path)
    return found


def ask(question):
    try:
        return input(question + ' ').strip().lower() in ('y', 'yes')
    except EOFError:
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=Path.home() / 'Github')
    parser.add_argument('--dry-run', action='store_true', help='Show what would be removed, then stop.')
    parser.add_argument('--yes', action='store_true',
                        help='Do not ask. Bridge settings and folders the installer is not known to have made are kept.')
    options = parser.parse_args(argv)
    workspace = options.workspace.expanduser().resolve()
    state = workspace / STATE
    if state.is_symlink() or not state.is_dir():
        raise InstallError(f'Nothing installed was found in {workspace}. If you chose another folder, pass --workspace "that folder".')
    os.chdir(Path.home())  # Windows cannot delete a folder that a program is working in.

    record = read_record(workspace)
    cloned = record.get('cloned', [])
    bridge, shortcuts = installed_bridge(record), our_launchers(workspace)
    remove, unsure, keep = [], [], []
    for name in REPOSITORIES:
        path = workspace / name
        if not os.path.lexists(path):
            continue
        reason = reason_to_keep(path, name)
        if reason:
            keep.append((path, reason))
        else:
            (remove if name in cloned else unsure).append(path)

    say('This will be removed:')
    for path in remove:
        say(f'  {path}')
    if bridge:
        say(f'  {bridge}')
    for path in shortcuts:
        say(f'  {path}')
    say(f'  {state} (downloads, and Java if the installer downloaded it)')
    for path in remove + unsure:
        extra = local_files(path)
        if extra:
            say(f'Moved out of {path.name} first if it is deleted, because they exist only here: {", ".join(extra)}')
    if keep:
        say('This will be kept:')
        for path, reason in keep:
            say(f'  {path}: {reason}')
    if unsure:
        say('These were here before the installer, or came from an older version of it:')
        for path in unsure:
            say(f'  {path}')
    if options.dry_run:
        say('Nothing was removed.')
        return 0

    settings = bridge_settings() if bridge else None
    forget_settings = False
    if not options.yes:
        if unsure and ask('Delete those folders too? Everything in them is on GitHub. [y/N]'):
            remove += unsure
        if settings:
            forget_settings = ask(f'Delete your saved bridge settings too ({settings})? [y/N]')
        if not ask('Close VS Code, the simulator and the bridge. Uninstall now? [y/N]'):
            say('Nothing was removed.')
            return 0

    problems = []

    def step(action, *arguments):
        try:
            action(*arguments)
        except (InstallError, OSError, subprocess.SubprocessError) as error:
            problems.append(str(error))

    saved = workspace / time.strftime('2026CampClaude-saved-files-%Y%m%d-%H%M%S')

    def remove_repository(path):
        reason = reason_to_keep(path, path.name)  # It may have changed while the questions were open.
        if reason:
            raise InstallError(f'{path} was kept: {reason}.')
        save_local_files(path, saved)
        remove_tree(path)
        say(f'Removed {path}')

    if (state / 'jdk').is_dir():
        step(stop_programs, state / 'jdk')
    if bridge:
        step(remove_bridge, bridge)
    if forget_settings:
        step(remove_tree, settings)
        if sys.platform == 'darwin':
            subprocess.run(['defaults', 'delete', BRIDGE_ID], capture_output=True)
    for path in remove:
        step(remove_repository, path)
    if saved.exists():
        say(f'Your logs and other local files are in {saved}')
    if problems:
        # The record and the uninstall shortcut stay, so it can be run again.
        raise InstallError('Some things are still here:\n  ' + '\n  '.join(problems))
    for path in shortcuts:
        step(path.unlink)
    step(remove_tree, state)
    if problems:
        raise InstallError('Some things are still here:\n  ' + '\n  '.join(problems))
    say('Uninstalled. Git, Python, WPILib and other shared programs were left alone.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (InstallError, OSError, ValueError, KeyboardInterrupt) as error:
        say(f'UNINSTALL STOPPED: {error}', file=sys.stderr)
        sys.exit(1)
