# 2026CampClaude installer

Install or update the Team 1208 robot workspace on **macOS 13+** or **Windows 10/11 x64**. This installer fetches the newest `main` of these public repositories into one parent folder:

- [2026CampClaude](https://github.com/LJMOO7/2026CampClaude) — Java robot and simulator
- [field-pather](https://github.com/LJMOO7/field-pather) — field page and browser controls
- [sim-controller-bridge](https://github.com/LJMOO7/sim-controller-bridge) — macOS/Windows controller apps
- [robot-sim-tools](https://github.com/LJMOO7/robot-sim-tools) — reports, training and deployment tests
- [1208-robot-documentation](https://github.com/LJMOO7/1208-robot-documentation) — team guide

The robot repository keeps its Java-only source layout. Companion code stays in sibling checkouts.

## Install

Download and extract the installer ZIP from [Releases](https://github.com/LJMOO7/2026CampClaude-installer/releases/latest), or use **Code → Download ZIP** on this repository. Internet access is required. Do not run files from inside the ZIP.

### macOS

Double-click **Install.command**. If macOS blocks an unsigned downloaded script, open Terminal in the extracted folder and run:

```sh
bash Install.command
```

Apple's Command Line Tools provide Git, Python and Swift. If missing, the launcher starts their system installer; finish its dialog, then run this installer again. Python must be 3.9 or newer. The bridge is built locally and installed over an existing writable `/Applications/Sim Controller Bridge.app`, or into `~/Applications` otherwise. An identical installed build is retained without interrupting it. A changed installed copy being replaced is closed first; normal installation resets only this app’s privacy entries so the updated signature can request permissions again. Custom `--applications-dir` test installs leave global privacy settings untouched. Open it afterward and grant Accessibility and Input Monitoring if prompted; controllers themselves need neither permission.

### Windows

Double-click **Install.cmd**. It uses the Windows-provided PowerShell 5.1. If Git, Python or the native Visual C++ runtime is missing, it installs them through Microsoft's `winget` (App Installer). Git or Visual C++ runtime setup may show the standard administrator prompt. If winget is unavailable, install [Git for Windows](https://git-scm.com/download/win) and [Python 3.9+](https://www.python.org/downloads/windows/) yourself, then rerun.

The bridge is compiled natively with a checksum-verified Roslyn compiler and .NET Framework reference assemblies. **No Mac, Mono, Visual Studio or .NET SDK is required.** Windows must have .NET Framework 4.8 installed (standard on supported Windows 10/11 installations). The executable and its SDL2/ViGEm client DLLs are installed together under `%LOCALAPPDATA%\Programs\Sim Controller Bridge`. A running copy at that location is closed before replacement. The optional ViGEmBus driver is only needed for the real Driver Station; this installer does not install kernel drivers.

## What happens

1. Existing checkouts are checked for the correct origin, `main` branch and local work. Dirty, diverged or unpublished work stops installation with an explanation. Nothing is reset, stashed or force-merged.
2. Missing checkouts are cloned; existing checkouts fast-forward to current `origin/main`.
3. Java 17 is selected from WPILib, `JAVA_HOME`, or another detected installation. If unavailable, an official [Adoptium](https://adoptium.net/installation/ci-scripts/) JDK 17 is downloaded with checksum verification into the workspace. Global Java settings are unchanged.
4. The robot is built, and what the simulator needs is downloaded. The robot's tests are not run; to run them, use `./gradlew test` (Mac) or `gradlew.bat test` (Windows) in the robot folder. The Field Pather page is part of the robot repo; the separate Field Pather checkout is its source.
5. The platform's bridge is built and installed, and convenient launchers are written beside the repositories.

Default workspace: `~/Github` on either OS. Generated installer/JDK downloads and the installed commit record live under `.2026campclaude/` there. No robot is deployed or automatically enabled, and no simulator or controller bridge is automatically started. An error stops the process; completed steps remain available for a safe rerun.

## Start using it

In the workspace, double-click the `.command` (Mac) or `.cmd` (Windows) launcher:

- **Start-Simulator** — uses the selected Java 17 JDK. In Sim GUI choose **DS → Turn off DS**.
- **Open-Controller-Bridge** — opens the installed bridge. The bridge enables Teleop when it connects; keep sticks centered and disable while setting up.
- **Start-Scenario-Report** — serves the report at http://localhost:8765/.
- **Open-Team-Guide** — opens the local documentation.
- **Uninstall-2026CampClaude** — removes everything the installer added (see below).

Field Pather: http://localhost:5800/pather.html. Physical RB starts/skips points; RT is hub aim. These services run only while their programs/terminal windows are open; nothing is added to login startup.

To update later, obtain the newest installer, quit the bridge if you want to avoid interruption during its replacement, and run it again. Existing installed settings stay in their normal app support/AppData locations.

## Uninstall

Close VS Code, the simulator and the bridge, then double-click **Uninstall-2026CampClaude** in the workspace, or **Uninstall.command** (Mac) / **Uninstall.cmd** (Windows) in the extracted installer folder. It lists what it will remove and asks before it starts.

Removed:

- the project folders the installer downloaded
- the controller bridge, plus its saved settings if you say yes to that question
- the launchers, the installer's downloads, and Java if the installer downloaded it

Kept:

- any project folder with work that is not on GitHub: uncommitted or untracked files, stashes, or commits on any branch that were not pushed
- logs and other local files Git ignores, which are moved to `2026CampClaude-saved-files-<date>` in the workspace; build output is deleted
- project folders that were there before the installer, unless you say yes to a separate question. Version 1.0.0 did not record which folders it downloaded, so its folders get this question too.
- Git, Python, the Visual C++ runtime, WPILib and Gradle's shared cache, because other programs may use them

From the extracted installer folder, `python3 uninstaller.py --dry-run` shows the list and removes nothing. `--workspace` selects another workspace, and `--yes` skips the questions and keeps anything they would have asked about.

## Options

From the extracted installer folder:

```sh
python3 installer.py --workspace "/path/to/robot workspace"
python3 installer.py --workspace "/path/to/robot workspace" --sync-only
python3 installer.py --skip-bridge --skip-build
python3 installer.py --java-home "/path/to/jdk17" --no-jdk-download
```

On Windows use `python` or `py -3` in place of `python3`, or pass the same arguments to `Install.ps1`. `--sync-only` only fetches/updates source and does not require Swift or Java. `--skip-bridge` leaves an existing bridge untouched. `--skip-build` skips Java compilation. `--applications-dir` overrides the bridge installation folder (a parent Applications folder on Mac, the actual app folder on Windows).

## Verification

```sh
python3 -m unittest discover -s tests -v
```

CI runs the safety tests and real repository synchronization on both macOS and Windows. It also builds the macOS app without installing it and compiles/installs the Windows app into a temporary test directory. A full install and uninstall then runs in a temporary workspace on both. Hardware controllers and macOS privacy permission dialogs require a local check.
