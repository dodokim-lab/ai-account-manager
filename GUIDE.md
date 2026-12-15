# acm guide

This guide covers installing and using acm, one feature per section, so read only the sections you need. For what acm is and why it exists, see the [README](README.md). The docs linked at the end go deeper into each feature.

## Install

acm runs on macOS and Linux. Linux support is new: install, setup, IDE settings, and session tracking were tested in a Debian container, but not yet with real signed-in accounts. Native Windows is new and has not been tried with real signed-in accounts. See [On Windows](#on-windows). Install these tools first.

| Tool | Needed |
|---|---|
| `python3`, `jq`, `claude` | Always |
| `swiftc` | macOS only, to build the menu bar app. The app runs on Apple silicon with macOS 14 or later. Run `./install.sh --no-app` to skip it. On Linux `install.sh` skips the app, and `acm status` shows the same accounts |
| `codex` | For Codex accounts |
| `tmux` | For artifact collection. If it is missing, `acm setup` offers to install it with Homebrew on macOS. On Linux, install it with your package manager |

If `python3`, `jq`, or `claude` is missing, `install.sh` stops and tells you how to install it. It also stops without `swiftc` when you install the app.

1. Clone the repository.

   ```bash
   git clone https://github.com/dodokim-lab/ai-account-manager.git
   cd ai-account-manager
   ```

2. Quit JetBrains IDEs and any running claude sessions. If they are running, `acm setup` leaves the IDE plugin settings and the shared folder alone and lists them as remaining steps.
3. Run `./install.sh`. It installs the CLI, the statusline wrapper, and the menu bar app, then runs `acm setup` to walk you through the rest.
4. When setup asks whether to add an account, add one and sign in with it. The default account `cl1` is your current `~/.claude`, so it needs nothing.
5. Open a new terminal and type `claude`. The shell function that setup added to your rc file sends it to `acm claude`, which starts on the Claude account with the most headroom.
6. Run `acm status` to check sign-in and usage for each account.

### On Windows

acm runs in PowerShell on native Windows. It needs Python 3.9 or later from python.org and Claude Code from its native installer. Git for Windows is optional. With it, Claude Code runs the statusline through Git Bash, and without it through PowerShell, and acm wraps the statusline to fit either. `jq` is not needed.

```powershell
git clone https://github.com/dodokim-lab/ai-account-manager.git
cd ai-account-manager
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

`install.ps1` copies acm to `~\.local\bin` with an `acm.cmd` beside it, wraps the statusline, builds the tray app, and runs `acm setup`. Setup adds the `claude` and `codex` functions to the PowerShell profile. Windows PowerShell runs no profile until scripts are allowed, so setup offers to set the RemoteSigned policy for your user. Open a new PowerShell window and type `claude`.

The tray app is the Windows form of the menu bar app: an icon in the notification area that opens the account window, and the floating widget. `install.ps1` builds it with the C# compiler that comes with Windows, so there is nothing more to install. It goes to `~\.local\share\acm\ACM.exe`, shows as ACM in the Start Menu, and starts right away. Windows puts a new icon behind the `^` arrow of the notification area. Drag it onto the taskbar to keep it in view. `.\install.ps1 -NoApp` installs without it. [Menu bar and widget](docs/app.md#on-windows-the-app-sits-in-the-notification-area) says how it differs from the macOS app.

These do not work on native Windows yet. Use WSL 2 for them.

- Artifact collection, since the publisher session runs in tmux
- Moving a session to another account at its limit. `acm resume` continues it on another account
- IDE plugins going through acm
- Antigravity usage

Folders in the account folders are linked with junctions. A file such as `settings.json` needs a symbolic link, which Windows allows only with Developer Mode on (Settings > System > For developers). Without it, acm reports each file it could not link. To remove an account folder, use Explorer or `cmd /c rmdir /s /q`. In Windows PowerShell, `Remove-Item -Recurse` may follow a junction and delete the shared files.

## Adding Claude accounts

```bash
acm add cl2                 # creates ~/.claude-cl2
acm -a cl2 auth login       # sign in with that account
acm rm cl2                  # removes it from the list, keeps the folder and its login data
```

Account ids use letters, digits, `-`, and `_`, up to 32 characters.

If you added an account with `acm add` directly, run `acm setup` after signing in. It sets up artifact collection and limit handoff, which it skipped while you had only one account.

## Adding Codex accounts

The first `acm add --codex` registers your current `~/.codex` as the default account `cx1`. If your browser is signed in to a different ChatGPT account, open the login URL in a private window.

```bash
acm add --codex cx2              # creates ~/.codex-cx2
acm -a cx2 login --device-auth   # open the URL shown and enter the code
```

## Starting sessions

```bash
acm                      # asks which tool to open
acm claude               # Claude account with the most headroom
acm -c                   # without a tool name, arguments go to claude
acm codex                # Codex account with the most headroom
acm -a personal          # pick the account yourself; starts that account's tool
acm pick [codex]         # show which account would be picked without starting
acm resume               # continue a Claude session stopped by a limit on another account, if acm did not move it
acm codex resume <ID>    # open a Codex session from any Codex account
```

acm picks only among accounts of the same tool. Put `-a` and `--rr`, which picks round robin for this launch only, before everything else. For the account you can give its id, display name, email, or the part of the email before `@`. To skip acm, type `command claude` or `command codex`.

Starting sessions from IDEs and the menu bar app is covered in [Setup](docs/setup.md). How accounts are scored and how to continue a session that hit a limit are in [Account selection and usage](docs/selection.md).

## Collecting artifacts in one account

An artifact belongs to the account its session is attached to, so artifacts scatter across accounts as you move between them. With artifact collection on, sessions on other accounts hand their artifacts to a publisher session on the primary account. When you have two or more accounts, `acm setup` shows what the publisher session is allowed to do, asks you to pick the primary account, and turns collection on.

```bash
acm publisher on         # turn on; the publisher session starts when it is needed
acm publisher status     # whether it is on, the primary account, and the session state
acm publisher off        # turn off; each session publishes under its own account again
```

Pick the account you are signed in to on claude.ai in your browser as the primary account. Otherwise you cannot open the collected artifacts. Only Claude artifacts are collected for now. Collecting Codex Sites is on the [roadmap](docs/roadmap.md).

Deleting goes through the publisher session too. Ask the session you are in to delete the artifact, then answer the question that appears in the publisher session's window. `tmux attach -t acm-publisher` shows that window from any terminal.

## Using acm with Orca

In Orca, set the Command of Claude Code to `<home>/.local/bin/acm claude`, and every Claude Code session Orca starts goes through acm's pick. Codex needs no change, because Orca types `codex` into a shell and the shell function from `acm setup` sends it through acm. [Using acm with Orca](docs/orca.md) has the install steps, how to use it from a phone, and what is still to check.

## Checking after a Claude Code update

acm depends on undocumented Claude Code behavior such as the output format of `/usage`. After you update Claude Code, run `acm doctor`. It reads every account for real and reports whether that behavior still matches. It exits with code 1 when something is off.

```bash
acm doctor              # check the Claude Code behavior acm relies on
acm upgrade             # git pull the installed repository and rerun install.sh, or install.ps1 on Windows
```

## Undoing and uninstalling

```bash
acm setup --undo           # revert the shell lines and the IDE plugin settings
./install.sh --uninstall   # also restore the statusline and remove the CLI and the app
```

On Windows, `.\install.ps1 -Uninstall` reverts the PowerShell profile lines and the statusline, quits the tray app, and removes the CLI, the app, its Start Menu entry, and its launch at login.

Both keep the account folders and `~/.acm`. They hold login data, so deleting them is your call.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `acm setup` left the IDE plugin settings as a remaining step | Quit JetBrains IDEs and run `acm setup` again |
| It says it could not move the shared folder to `~/.acm/shared` | Quit all claude sessions and run `acm sync --fix` |
| `claude` or `codex` does not go through acm | The terminal was opened before setup. Open a new one or run `exec zsh -l` |
| New Session… in the menu bar app opens no window | The first time you click it, macOS asks whether ACM may control iTerm. Allow it |

## Docs per feature

| Doc | Covers |
|---|---|
| [Setup](docs/setup.md) | What `acm setup` changes, the shell function, starting from IDEs |
| [Accounts](docs/accounts.md) | Account folder layout, the shared folder, login token refresh, Codex accounts |
| [Account selection and usage](docs/selection.md) | Selection rules and environment variables, usage collection, Ultra accounts, Codex usage, Antigravity usage |
| [Artifact collection and screen control](docs/publisher.md) | The publisher session and its scope, primary account headroom, screen control through Aside Browser |
| [Menu bar and widget](docs/app.md) | Per-tool account cards in the menu bar window, the floating widget, and the tray app on Windows |
| [Using acm with Orca](docs/orca.md) | Starting Orca's sessions through acm, reaching them from a phone, where Orca puts new worktrees, what works and what is still to check |
| [How acm differs from similar tools](docs/comparison.md) | What sets acm apart, and a comparison with claude-swap, CCS account pools, claude-limits, and Orca's account switcher |
| [Platform support plan](docs/platforms.md) | What Linux, Claude Desktop, and Windows support needs, in that order |
| [Roadmap](docs/roadmap.md) | Deferred features and why they were deferred |

## Files

| Path | Contents |
|---|---|
| `bin/acm` | The CLI. Uses only the Python 3.9 standard library |
| `bin/acm-statusline` | Statusline wrapper. Records usage, then runs your original statusline. Windows uses `acm statusline`, the same wrapper in Python |
| `app/` | SwiftUI sources of the menu bar app and `build.sh`. Built for macOS 14 or later on Apple silicon. It is ad-hoc signed, so it runs only on the Mac that built it |
| `app/windows/` | C# sources of the Windows tray app and `build.ps1`. Built on the machine that installs it, with the compiler in .NET Framework 4. `sample-status.json` is a made-up status the app can draw into pictures |
| `docs/` | Detailed docs per feature and the logo `logo.svg`. `docs/readme/` holds the README image, the social preview, and the script that draws them |
| `tests/` | Tests that run in a fake home folder. `python3 -m unittest discover -s tests` |
| `install.sh`, `install.ps1` | Install and uninstall, on macOS and Linux and on Windows |
| `~/.acm/` | State: `accounts.json`, usage per account, poll and session records, the publisher session folder. Kept at 0700 so only you can open it |
