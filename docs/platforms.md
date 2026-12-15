# Platform support plan

This doc plans support for Linux, Claude Desktop, and Windows, in that order. For each one it lists what has to change, how to test it, and when it counts as done. Linux support is in the code and passes in a container, but has not been tried with real signed-in accounts. Native Windows installs and runs from PowerShell and passes CI, but has not been tried with real signed-in accounts either. Claude Desktop has not started. The code locations below were taken from `bin/acm`, `bin/acm-statusline`, and `install.sh` on 2026-11-03, and the Windows ones on 2026-12-07.

## The order follows cost and what blocks each step

Linux comes first because it costs the least. Claude Code on Linux keeps its token in `.credentials.json` inside the config folder, so each account folder already holds its own. acm uses only the Python standard library and POSIX calls, and two of the macOS-only spots already have a Linux branch. Linux also covers Windows users who run Claude Code inside WSL 2, before native Windows support exists.

Claude Desktop comes second, but it is blocked upstream. Reports say the Code tab of Claude Desktop does not follow `CLAUDE_CONFIG_DIR`, so acm has no way to start it on a picked account.[1] The step starts by checking whether that has changed. If it has not, the step stays blocked and Windows goes ahead without waiting.

Windows comes last because it changes the most. The shared folder is built from symbolic links, session lookup reads other processes, the statusline wrapper is a shell script, and the publisher session runs in tmux. Each of these needs a Windows version.

## Linux runs in a container and waits for a test with real accounts

### What was there already

- `proc_info` reads a session's environment from `/proc/<pid>/environ`. On macOS it uses `sysctl`, and that branch only runs on macOS.
- `fd_path` reads the real path of an open file from `/proc/self/fd`. On macOS it uses `F_GETPATH`.
- Each account's Claude Code keeps `.credentials.json` in its own folder, such as `~/.claude-cl2`. acm never reads it.
- `bin/acm` needs only Python 3.9 and its standard library, and `bin/acm-statusline` uses only POSIX shell and jq.

### What changed for Linux

| Where | macOS | Linux |
|---|---|---|
| `session_cwds` | Reads each session's working folder with `lsof -d cwd` | Reads the link `/proc/<pid>/cwd` |
| `running_sessions`, `claude_pids`, setup's IDE check | `ps -axo pid=,ppid=,uid=,etime=,comm=` | The same options work with procps `ps`. A shell script named `claude` shows as `claude` in `comm`[2] |
| `APP_SUPPORT` for VS Code family settings | `~/Library/Application Support` | `$XDG_CONFIG_HOME`, or `~/.config` |
| `JETBRAINS_DIR`, `JETBRAINS_PLUGINS_DIR` | Config and plugins both in `~/Library/Application Support/JetBrains/<IDE>` | Config in `~/.config/JetBrains/<IDE>`, plugins in `~/.local/share/JetBrains/<IDE>` |
| `jetbrains_running` | Looks for the launcher inside an `.app` bundle | Looks for the launcher name alone, such as `idea` |
| `shell_rc` | `.zshrc`, or `.bash_profile` for bash because Terminal opens a login shell | `.zshrc`, or `.bashrc` for bash because most terminals open a non-login shell |
| claude, codex, and agy lookup | `/opt/homebrew/bin`, `/usr/local/bin`, `~/.local/bin` | `/usr/bin` added for distribution packages |
| `TMUX_INSTALL`, `setup_tmux` | Offers `brew install tmux` | Names `sudo apt install tmux` or the distribution's package manager, and leaves it to you, since it needs root |
| `install.sh` | Builds `/Applications/ACM.app`, quits it with `osascript`, suggests `brew install jq` | Skips the app as if `--no-app` were given, never touches `/Applications`, and suggests the package manager for python3 and jq |

The menu bar app is not built for Linux. `acm status` shows the same accounts, and `acm status --json` gives the same data the app reads. Limit notifications use OSC 9 as before. Terminals that ignore it show nothing, as other macOS terminals already do.

### What was tested

- The CI `linux` job on `ubuntu-latest` runs the syntax checks and the unit tests. Tests for the Linux branches run on both systems, and the `/proc` one only on Linux.
- In a Debian container with Python 3.9, procps, jq, git, and tmux, a fake `claude` that only answers `--version` stood in for Claude Code.[2] From an empty home, `install.sh` skipped the app, `acm setup --yes` added the shell function to `~/.bashrc`, and `acm add cl2` made the second account folder.
- A fake session started with `CLAUDE_CONFIG_DIR=~/.claude-cl2` showed in `acm status` as one session on `cl2`, with its working folder from `/proc`.
- With a VS Code extension folder and a JetBrains plugin folder in place, setup wrote `~/.config/Code/User/settings.json` and the IntelliJ settings file under `~/.config/JetBrains`. In bash, `claude` went through acm. `acm setup --undo` removed all three.

### Still to check

1. On a real Linux machine or VM, sign in to two Claude accounts and two Codex accounts. Run `acm doctor`, start sessions with `claude` and `codex` through the shell function, check `acm status`, and publish one artifact through the publisher session. Note the result with the date and versions in a footnote.
2. Where Claude Code keeps session scratchpads on Linux. The publisher guard allows reads under `/tmp/claude-<uid>`, the macOS location. If Linux uses another folder, the publisher session cannot read artifacts it fetched there, which fails closed.
3. A JetBrains IDE on real Linux, since the plugin folder under `~/.local/share` comes from JetBrains' documented layout and was only faked in the container.
4. WSL 2 once. If it works, the README and the guide say so. If it does not, this doc records what broke. VS Code with the WSL extension keeps settings in `~/.vscode-server`, which setup does not handle yet.

## Claude Desktop waits until the Code tab follows a config folder

The Code tab of Claude Desktop runs Claude Code sessions, but reports say it ignores `CLAUDE_CONFIG_DIR`.[1] acm picks an account by choosing the config folder a session starts with. It never swaps login tokens, so there is no workaround that keeps that rule.

### Check first

1. Read issue #30031 and the Claude Desktop release notes for news on config folders or multiple accounts.
2. Start Claude Desktop with `CLAUDE_CONFIG_DIR` set, for example with `open --env CLAUDE_CONFIG_DIR=$HOME/.claude-cl2 -a Claude`. Start a session in the Code tab and see which account and which `projects` folder it uses.

If neither shows a change, record the date and the Desktop version here and move on to Windows. On 2026-11-04, issue #30031 was still open with no comment after 2026-10-27, so the relaunch test was skipped and this step stays blocked. Windows went ahead on 2026-12-07 without waiting for it.

### If the Code tab follows the variable

- Add `acm desktop`, which picks a Claude account and starts Claude Desktop with that account's `CLAUDE_CONFIG_DIR`. Add the same choice to "New Session…" in the menu bar app.
- Desktop sessions get no statusline, so their usage comes only from the `/usage` poll. Check that the poll interval is short enough for an account used only from Desktop.
- Count Desktop sessions as running sessions. Check which process holds `CLAUDE_CONFIG_DIR` and whether `running_sessions` can tell it apart from the CLI.
- Only one Desktop app can run at a time, so a second account cannot run beside the first. Write down how switching works, or whether it needs a restart.

### Done when

A session started with `acm desktop` runs on the picked account, shares `~/.claude` with CLI sessions, and shows up in `acm status`.

## Windows starts with WSL and then goes native

### WSL 2 comes with Linux

Inside WSL 2, Claude Code and Codex are Linux programs, so the Linux step already covers them. The only Windows-specific work there is the editor case. VS Code with the WSL extension keeps settings in `~/.vscode-server`, and JetBrains IDEs on Windows keep settings on the Windows side. Setup should report these as remaining steps instead of guessing.

### Native Windows installs and runs from PowerShell

`install.ps1` installs acm, and `acm setup` puts PowerShell functions for `claude` and `codex` in the profile, so typing `claude` in PowerShell starts on the picked account as it does in zsh. It has passed CI but not yet a test with real signed-in accounts. The base below is what every command runs on, and the parts after it connect acm to PowerShell and Claude Code.

| Part | macOS and Linux | Native Windows now |
|---|---|---|
| File locks | `fcntl.flock` | `msvcrt.locking`, tried again until it holds, so it waits like `flock` |
| Starting claude and codex | exec replaces acm with the tool | acm runs the tool as a child in the same console, leaves Ctrl+C to it, and exits with its exit code. `os.exec*` on Windows starts the tool and ends acm at once, so the shell takes the console back while the tool still runs |
| Background children | Their own session, and `stop_group` signals the whole group | A new process group with no console window. `taskkill /T` ends the tree |
| Shared folder | Symbolic links | Folders are linked with junctions, which need no admin rights. Files still need symbolic links, which Windows allows only with Developer Mode on or in an admin shell. Without that, each file shows as a problem at launch and in `acm sync`, and the account keeps working with its own copy missing |
| Session lookup | `ps`, the environment from `sysctl` or `/proc`, the working folder from `lsof` or `/proc` | A kernel32 snapshot gives pid, parent, and name, and `GetProcessTimes` the running time. Reading another process's environment would mean reading its memory, so the account comes from the acm run recorded in `~/.acm/run` above the session. A session started without acm shows with no account, and no working folder is shown. claude and codex that acm starts from Python without a record, such as polls, are not counted as sessions |
| Text encoding | UTF-8 | acm runs itself again in Python's UTF-8 mode. Otherwise Python reads and writes text in the system code page, which garbles labels and the tools' output |
| Saving JSON | `os.replace` | Tried again for up to a second while another process has the file open, since Windows refuses to replace it then |

The parts that connect acm to PowerShell and Claude Code:

| Part | macOS and Linux | Native Windows now |
|---|---|---|
| Install | `install.sh` copies `bin/acm` to `~/.local/bin` | `install.ps1` copies it there with an `acm.cmd` that runs it with `python -X utf8`. It finds Python through the py launcher first, since a bare `python` may be the Microsoft Store stub. `acm upgrade` runs `install.ps1` again, with `-NoApp` if the install went without the tray app |
| Shell function | `acm shell-init` in `.zshrc` or the bash rc file | `acm shell-init --powershell` in each PowerShell profile. The functions call Python and acm directly, because going through `acm.cmd` would let cmd.exe read `&` and `%` in the arguments. Windows PowerShell runs no profile under its default Restricted policy, so setup offers to set RemoteSigned for the user. Setup asks for the policy without the Bypass that `powershell -ExecutionPolicy Bypass -File install.ps1` hands down to every PowerShell it starts, so it sees the policy a new window gets[6] |
| Statusline wrapper | `bin/acm-statusline`, a shell script that needs `jq` | `acm statusline`, the same wrapper in Python. Claude Code runs the statusLine with Git Bash, or with PowerShell when Git Bash is missing, so the command is written in the form that shell takes, and acm runs the original statusline with the same shell.[4] Git Bash is found from the `git` on PATH. A command Git Bash runs finds Git's own `ucrt64\bin\git.exe` or `mingw64\bin\git.exe` there, one folder deeper than the `cmd\git.exe` a Windows shell finds.[6] The tests of the shell wrapper run against it too |
| Menu bar app | A SwiftUI app in `/Applications`, macOS only | A tray app in `~\.local\share\acm`, written in C# with WPF and built by `install.ps1` with the compiler in .NET Framework 4, so nothing more is installed. It has the same window and floating widget and reads the same `acm status --json`. [Menu bar and widget](app.md#on-windows-the-app-sits-in-the-notification-area) lists the differences[7] |

These features are off on native Windows. `acm setup` says so for each one instead of listing it as a step left:

- IDE plugins.
- The publisher session, which runs in tmux. Use WSL 2 to collect artifacts.
- Moving a session at its limit, which needs a terminal and POSIX signals. `acm resume` continues the session on another account.
- Antigravity usage. A signed-out agy opens its sign-in page, and what stops that during a background poll is a shell script.

### What is left for native Windows

1. The end-to-end test with real signed-in accounts on a Windows machine, the Linux one without the publisher session. A first install on a real machine, with one signed-in Claude account, got as far as setup, `acm status`, and `acm doctor`.[6] A second account, a signed-in Codex account, and sessions started through the functions are still to check.
2. Whether sessions are found when claude or codex is installed through npm. The snapshot looks for `claude.exe` and `codex.exe`, and an npm install may run as `node.exe` behind a `.cmd` file.
3. Arguments passed to a `.cmd` file such as npm's `codex.cmd` go through cmd.exe, which reads characters like `&` and `%` itself. Check whether a prompt with them reaches codex unchanged.
4. File links without Developer Mode. Either ask for Developer Mode in setup, or change the layout so only folders are linked.
5. Check that `CLAUDE_CONFIG_DIR` and `CODEX_HOME` keep each account's sign-in separate on Windows, and that `claude -p /usage` and `codex app-server` answer the same way there. The Claude Code docs say credentials go to `.credentials.json` in the config folder on Windows.[4]
6. Whether a statusline written for Git Bash keeps working if Git for Windows is installed or removed later. `acm doctor` reports a statusLine command that no longer matches, and `acm install-statusline` writes it again.
7. Where Claude Code keeps temp files on Windows, before the publisher guard can run there. `CLAUDE_TMP` is unset on Windows, so the guard would allow no scratchpad reads.
8. How Codex writes hook trust keys in `config.toml` on Windows. The paths hold backslashes, so a key is either an escaped basic string or a literal string. acm reads both and writes escaped basic strings, which TOML allows, but only test files have been checked.
9. The tray app by hand. On the first machine the window and the widget drew real usage, but nobody clicked through it.[7] Still to check: a click on the tray icon, closing the window by clicking away, dragging the widget, "New Session…", launch at login, a display scaled above 100%, more than one screen, and Windows 11.

### How it is tested

The CI `windows` job on `windows-latest` runs the unit tests. Tests that need a POSIX shell, tmux, `ps`, or signals are skipped there. `WindowsBranches` checks the Windows decisions with a fake process table and runs on every system. `NativeWindows` runs only on Windows and calls the real junctions, process snapshot, and child runs. The time zone package `tzdata` is installed only for the tests, since Windows has no time zone database. Without it, acm reads `/usage` reset times in local time. The tests point `APPDATA` into the fake home and never ask PowerShell where its profile is, because PowerShell may name the real Documents folder whatever `USERPROFILE` says.[6] The first full run passed with 85 of 179 tests skipped.[3]

The same job runs `install.ps1` in a fake home with a `claude` that only answers `--version`. It checks that setup wrote both PowerShell profiles, adds an account, loads the functions, runs the statusLine command through Git Bash, and runs `acm upgrade --no-pull`. A last step opens Windows PowerShell, loads the profile setup wrote, and finds the `claude` and `codex` functions and `acm` on PATH.[5]

The job also builds the tray app with `app\windows\build.ps1` and has it draw `app/windows/sample-status.json` into pictures, which lays out the window and the widget once in light and dark. The install in the fake home builds and starts the app, `acm upgrade --no-pull` replaces it while it runs, and a last step runs `install.ps1 -Uninstall` and checks that the CLI, the app, and the Start Menu entry are gone while `~/.acm` stays. `WindowsBranches` checks that the upgrade passes `-NoApp` only for an install that chose it.

### Done when

- On native Windows, `claude` and `codex` typed in PowerShell start on the picked account, the accounts share one `~/.claude` or `~/.codex`, and `acm status` shows usage.
- The README and the guide say which features native Windows lacks and that WSL 2 has them.

## Footnotes

[1] anthropics/claude-code issue #30031 and its comments. It was still open as of the 2026-10-27 comment. https://github.com/anthropics/claude-code/issues/30031

[2] 2026-11-04, Docker image `python:3.9-slim` (Debian) on aarch64 with procps, jq, git, and tmux added. Claude Code itself was not installed, so the session and IDE checks used fake commands and folders.

[3] 2026-12-07, GitHub Actions `windows-latest` with Python 3.12.10, commit ec799fc. The first run found that the Codex hook trust mirror put Windows paths into TOML strings without escaping them, which ec799fc fixed.

[4] Claude Code docs, read on 2026-12-07: the Windows configuration section of https://code.claude.com/docs/en/statusline and the credential management section of https://code.claude.com/docs/en/authentication

[5] 2026-12-07, GitHub Actions `windows-latest`, commit bef6038. Earlier runs found two problems, both fixed: Windows PowerShell started from PowerShell 7 could not load its own modules, and it reported an empty `$PROFILE` when started under `install.ps1`.

[6] 2026-12-15, Windows 10 with Windows PowerShell 5.1, Python 3.13 from the Microsoft Store, Git for Windows 2.56.1 installed outside Program Files, Claude Code 2.1.345, and one signed-in Claude account. The install found three problems, all fixed. Setup read Bypass from the install command and left the Restricted policy, so new windows did not load the profile. `acm` run from Git Bash did not find Git Bash, so `acm doctor` there reported the statusLine command as not matching. The unit tests, run on that machine, took acm's lines out of the real PowerShell profile.

[7] 2026-12-15, the machine of footnote 6: Windows 10 22H2 on one 2560x1440 screen at 100% scale, the C# compiler 4.8.9363.0 of .NET Framework 4.8, Claude Code 2.1.345, one signed-in Claude account with no 5-hour limit and one signed-out Codex account. `install.ps1` built and started the app, and the widget and the window showed the same usage as `acm status`. Starting `ACM.exe` a second time opened the window of the running app. Installing again quit the running app and started the new build. An app started from the install window kept that window's environment, which belonged to a Claude Code session, so the install now starts it through Explorer, and the app then ran as a child of Explorer. A window opened while another program held the focus never got the focus and so never closed on a click elsewhere. The app now also watches for a click outside the window, which has not been tried by hand.
