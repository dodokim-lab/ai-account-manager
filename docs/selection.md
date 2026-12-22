# Account selection and usage

This doc covers which account acm picks for each session and where it collects the usage behind that choice. Read it when you change thresholds or a pick is not what you expected. Picks and usage for Codex accounts have their own section at the end.

## Quick start

1. Run `acm poll --force` to read usage for every account now.
2. Run `acm status` to see each account's usage and per-model weekly limits.
3. Run `acm pick` to see the account it would pick and its score. To start with a different model, add the model, as in `acm pick --model fable`.

## acm picks the account with the highest score

The default selection mode `usage` scores each account and picks the highest. The score is the 5h headroom times the weekly pace ratio. For an account with no 5h limit, the 5h part counts as 100. The weekly pace ratio is the remaining weekly headroom divided by the fraction of time left until the reset. A ratio of 1 means enough is left to use at an even pace until the reset.

An account with a lot left close to its reset gets a ratio above 1 and is used first. That share is lost if it is not used before the reset. An account at Week 70% that resets in two hours is used before an account at Week 40% with six days left. Even right before a reset, the ratio counts at most 10 times. An account that used a lot ahead of pace gets a ratio below 1 and moves back.

Among accounts within 5 points of the top score, acm picks the one with fewer running sessions. If the session counts are equal too, it picks the higher score. Accounts at 5h usage of 95% or more, or Week usage of 98% or more, are left out of picks. If every account is left out, acm compares what is really left up to 100% instead, picks the account with the most, and warns. An account that Codex reports it cannot use now, or one already at 100%, is picked only when no account has anything left. Then acm picks the one whose limit resets first, so a session started there works once that window resets. `acm pick` shows the picked account like `Week 3% · score 124 · running 4`. Running sessions count only top-level claude processes started by your user. The account is told by that process's `CLAUDE_CONFIG_DIR`. acm reads environment variables from the kernel, separate from the arguments, instead of from `ps` output. So a `KEY=value` inside an argument does not confuse it.

`acm mode rr` switches to round robin, which picks in turn regardless of usage. Environment variables change the thresholds.

| Environment variable | Default | Meaning |
|---|---|---|
| `ACM_FIVE_HOUR_CAP` | 95 | Leave an account out of picks at this 5h usage or more |
| `ACM_SEVEN_DAY_CAP` | 98 | Leave an account out of picks at this Week usage or per-model weekly usage or more |
| `ACM_USAGE_BAND` | 5 | Within this many points of the top score, pick the account with fewer running sessions |
| `ACM_POLL_INTERVAL` | 300 | How often to read usage for each account, in seconds. Codex accounts use it too |
| `ACM_RESERVE_FIVE_HOUR_CAP` | 70 | 5h usage at which the primary account leaves automatic picks |
| `ACM_RESERVE_SEVEN_DAY_CAP` | 85 | Week usage at which the primary account leaves automatic picks |

The separate rules for the primary account are in [Artifact collection and screen control](publisher.md).

## A per-model weekly limit counts only for sessions on that model

Besides Week, `/usage` lists weekly limits that apply to one model only, such as `Current week (Fable)` or `Current week (Sonnet only)`. acm guesses the model this session will use and checks that model's limit along with Week. The tighter of the two sets the weekly pace ratio. If that limit is at 98% or more, the account is left out of picks. Limits for other models are only shown.

acm guesses the model in the same order Claude Code uses to choose it.

- `--model` passed as in `acm --model fable`
- The environment variable `ANTHROPIC_MODEL`
- `model` in `.claude/settings.local.json` and `.claude/settings.json` in the working folder, then in `~/.claude/settings.json`
- If none of these is set, the model of the session the statusline saw last

A model changed with `/model` inside a session cannot be known at launch. The last line of `acm status` shows which model acm compares against now.

## acm collects usage from the statusline and /usage

For an account with a running session, Claude Code passes `rate_limits` to the statusline, and `acm-statusline` writes it to `~/.acm/usage/<account>.json`. For every signed-in account, acm runs `claude -p /usage` in the background with that account's Claude Code every 5 minutes and writes the result to `~/.acm/poll/<account>.json`. This command does not call a model, so it used 0 input and 0 output tokens and cost $0. Each run took 3.8 seconds.[1] For each window, acm uses the more recent value. Per-model weekly limits come only from `/usage`.

Picks do not wait for polls. When you start a session or the menu bar app asks for status and an account is due for a poll, acm starts `acm poll` in the background and picks right away with the values it has. An account with no session does not gain usage unless it is used outside this Mac. So picking with values a few minutes old gives the same result.

To see current values, run `acm status --poll` or press the refresh button in the menu bar window. acm then reads every account first and shows the result when the reads are done. It skips an account read within the last 60 seconds, so pressing the button many times does not use up the usage API's request limit.

If `/usage` fails, acm waits 7 minutes 30 seconds. Each further failure multiplies the wait by 1.5, up to 30 minutes. A failure other than 429 may be an expired token, so acm starts the token refresh described in [Accounts](accounts.md). If another usage tool calls the same usage API often, the two share its request limit and you get 429s. Keep only one such tool on.[2] `/usage` output is text for people, so a Claude Code update can change it. In a usage line, acm reads the part that starts with `resets` and skips parts it does not know, such as `day 7 of 7`.[19] If the usage lines are there but acm still cannot read the weekly usage, it reports that the format changed and tells you to run `acm upgrade`. It starts no token refresh for this failure, because a new token does not help. The message also stays in the menu bar window and in `acm status` while a session on that account records usage. Per-model weekly limits come only from `/usage`, so they stop moving until acm is updated. Run `acm doctor` after you update Claude Code.

## The statusline tag lists every Claude account's usage

`acm-statusline` puts a tag with the account's label in front of your statusline. With two or more Claude accounts, the tag also lists the usage of each one, so any session shows where the other accounts stand.

```
[work · cl1 62% · cl2 5/66%] <your statusline>
```

One number is the weekly usage. Two numbers are 5h and Week. A `?` after the number means the newest record of that account is over an hour old. The numbers follow the same rules as `acm status`: the more recent of the statusline record and the `/usage` poll wins for each window, a window past its reset counts as 0, and a 5h window not seen for a day is left out. Per-model weekly limits and Codex accounts are not in the tag. The list adds about 0.1 seconds to each statusline run.[14]

`acm statusline-usage off` leaves only the label, and `acm statusline-usage on` brings the list back.

Claude Code cuts a statusline line that is wider than the terminal, and the tag makes the first line wider. So `acm-statusline` folds a line that does not fit, at its spaces, onto more rows. A narrow terminal, such as one sized to a phone, then shows the whole statusline. A line that fits is left as it is, and a word wider than the row is not split. The fold uses the width Claude Code gives the statusline command. When the terminal changes size, the fold changes at the next statusline update, not at once. Until then Claude Code shows the lines it already has, cut or folded for the old width. `refreshInterval` in `statusLine` makes Claude Code run the command again every N seconds, so the fold follows the size without input. acm does not set it, because every open session then runs the statusline command all the time.[16]

## A verified Ultra account shows no 5h limit

A verified Ultra account has no 5-hour limit, so acm treats its 5h as no limit, not as 0%. When the Max 20x plan became Ultra on 2026-10-30, Anthropic started verifying Ultra accounts automatically from account and billing history and removed the 5-hour limit for verified accounts.[3] If Settings > Usage and the `/usage` output have no Current session line, the account is verified.[4]

If neither the statusline nor `/usage` has shown a 5h window for more than a day, acm treats the account as having no 5-hour limit. Accounts with a limit also lose 5h from the statusline input when the window resets. So one missing window does not mean no limit. acm reads a window past its reset time as 0%.[5]

It is unverified whether `/usage` shows the 5h line for an account with a limit that has not been used for more than a day. Even if it does not, 5h usage is 0% during that time, so picks stay nearly the same. For accounts with no limit, the pick exclusion and the primary account reserve thresholds also look only at Week. How the display leaves the 5h spot empty is in [Menu bar and widget](app.md).

## A session that hits a limit moves to another account

When a session stops at a limit, the `StopFailure` hook records it in `~/.acm/limited/`. Hook output does not reach the session, so the hook itself cannot move the session.[6] acm does it instead. It stays in the terminal as the parent of claude, and when the record shows that its claude hit a limit, it picks an account to continue on. If there is one, acm closes the session and reopens it there in the same terminal. The reopened session starts with a prompt that tells the model to finish the turn the limit cut off. Session history is in the shared folder that every account uses, so the context carries over.[7] Options such as the model, the permission mode, and system prompt files carry over too. If a prompt file was deleted in the meantime, acm says so and reopens the session without it, because claude does not start when the file is missing.[20] `acm setup` adds the hook to `~/.claude/settings.json` with the `rate_limit` matcher.

In a test against a fake server, the session was reopened on the other account within a few seconds of the limit screen coming up. The first request of the reopened session carried the continue prompt and the earlier conversation.[17] A real limit has not been tried yet.

acm stays as the parent only of a session started in a terminal, with the hook in place and two or more Claude accounts. It does not for `-p`, for claude subcommands such as `claude mcp`, or for a session the IDE extension starts. Ctrl-C still reaches claude alone, and Ctrl-Z suspends both, so `fg` brings the session back. `ACM_HANDOFF=0` turns this off, and acm then becomes claude as before. Scheduled prompts made inside the session live in its process, so they end when acm closes it.

If there is nowhere to go, acm leaves the session as it is and says why in an iTerm notification. The limit screen stays up, so you can still choose one of its options. For a session acm does not supervise, the hook shows an iTerm notification instead. Close that session and type `acm resume` in any terminal. It reopens the most recently limited session on another account.

```bash
acm resume                # the most recent session stopped by a limit, on another account
acm resume 9e8ce742       # pick by session ID. For sessions with a limit record, a prefix is enough
acm resume -a cl1        # choose the account to continue on
```

acm picks the account to continue on with the same score as a new session, but skips the accounts below.

- The limited account itself, and acm accounts signed in to the same Claude account as it
- Accounts near a limit
- The primary account past the reserve thresholds of 5h 70% or Week 85%, while another account has room
- Accounts signed out because polling failed and still failed after a token refresh
- For a session acm moves, an account it left at a limit in the last 30 minutes. Usage records can lag behind a limit, and without this two limited accounts would pass the session back and forth

For a new session, acm starts on an account near its limit even when every account is blocked. Limit handoff does not. If there is nowhere to go, it starts nothing and reports each account's usage and reset time. A continued session that stops again right away is no use. The primary account keeps Week 15% for publishing artifacts, but a session stopped at its limit is worth more than that headroom. So when the primary account is the only one left, the session continues there up to the near-limit caps. Primary account sessions started before 85% rarely use up the remaining 15%, so acm does not tell you to move them ahead of time.

When you hit the weekly limit, Claude Code asks you to choose one of three options: stop and wait, continue when the limit resets, or switch to usage credits. A session acm moves is closed before you choose. Otherwise, to continue the session, choose the first and close it. The third is billed separately, outside your subscription.[8]

If the other account is in a different organization, the continued session cannot use its earlier thinking. Claude Code shows "Claude can't use thinking from another organization". The next response is slower and uses more tokens because it rereads the session. The thinking is not deleted, so reopening on the original account uses it again.[7] The conversation cache is also per account, so it is rebuilt from scratch.[9]

`acm resume` changes to the folder where the session was opened and starts `claude --resume`. If the same session is still open, it does not start, because the histories would mix. If the model answered in a session more than 2 minutes after the limit, acm assumes it continued on that account after the reset and drops it from the list to continue. A change to the history alone does not count, because closing a session writes to it too, and a limit message is not an answer.[15] So a session closed long after it stopped can still be continued. If there are sessions not yet continued, `acm status` reports how many.

## A large conversation is compacted before it moves

Before reopening a session on another account, acm reads the size of the conversation from its history. That is the tokens of the last model answer, or what the last compact left if one came after it. At 150,000 tokens or more, acm runs `claude -p /compact --resume <ID>` on the account the session moves to, then reopens the session. Every request on the new account rebuilds the conversation cache, so a smaller conversation costs less on each one. `ACM_COMPACT_TOKENS` changes the threshold. This applies to `acm resume` too.

Below the threshold, the compact costs more than it saves. A session of 50,776 tokens took 146 seconds to compact on the other account, which used 134,381 input and 16,190 output tokens with no cache reads. The first request after the compact wrote 57,803 tokens to the cache, against an estimated 95,000 without it.[18] The compact kept the session ID and left a `compact_boundary` entry and a summary in the history. Asked afterwards what it had been doing and what came next, the model answered in detail. Whether the compact pays off for sessions of 276,909 and 391,552 tokens was not measured. If the compact fails, acm says so and reopens the session as it is.

## Codex picks among Codex accounts with the same score

acm picks only among accounts of the same tool. `acm codex` picks among Codex accounts. `acm claude` and `acm` without a tool name pick among Claude accounts. The score, the exclusion thresholds, and the session count rule are the same as for Claude. Round robin also remembers the last account per tool. The primary account reserve exists for artifact publishing, so Codex has none. `acm pick codex` previews the account it would pick.

acm polls Codex usage every 5 minutes by starting `codex app-server` with that account's `CODEX_HOME`. It sends `account/read` and `account/rateLimits/read` over JSON-RPC and shuts the server down as soon as it gets the answers. It does not call a model, and each run took 0.5 to 2.0 seconds.[10] There is no other source such as the statusline, so acm uses only these poll values. On failure, it waits with the same intervals as for Claude, then reads again.

Windows differ by plan. A free plan account returned only one 30-day window.[10] acm puts a window of 5 hours or less in the 5h spot, and the most used of the longer windows in the Week spot. The other long windows also count toward the score, and the pace ratio is measured against each window's own length. For a 30-day window, the time left until reset is compared with 30 days. The display and `acm status` name this window by its length, as in `30d 100%`. A Plus account returned a 5-hour window and a 7-day window, which went into the 5h and Week spots.[11]

If Codex reports that the account cannot be used right now, acm leaves it out of picks regardless of usage. This is when `ordinaryUsageAllowed` in the response is false. Once the reset time of the window seen then passes, acm compares the account again. If the response has limit entries other than `codex`, `acm status` shows them but picks do not use them.

Running sessions count top-level `codex` processes started by your user. The account is told by that process's `CODEX_HOME`. A process without `CODEX_HOME` belongs to the default account. The app server daemon that Codex keeps in the background is not a session, so it is not counted. This was verified with codex installed by Homebrew. With an npm install, where the process name shows as `node`, sessions may not be counted.

`acm resume` continues only Claude sessions. Codex session history is shared by every account. Close the limited session and type `acm codex resume <session ID>`, and it opens on the account with the most headroom. Whether the earlier reasoning history carries over when continuing on another account is unverified.

## Antigravity usage is shown but never picked

The Antigravity CLI `agy` can hold only one account. It has no environment variable to change its config folder, and it kept using `~/.gemini` even with `GEMINI_DIR` set. Changing `HOME` requires a new sign-in, and the login data goes into a single `antigravity` entry in the macOS keychain.[12] So acm does not start agy, split it into accounts, or pick for it. It only shows agy's usage next to the other tools.

When `agy` is installed, acm reads `agy -p /usage --output-format json` every 5 minutes. The response lists groups of models that share a weekly limit, such as Gemini and Claude and GPT, with the remaining fraction and the reset time of each. acm shows the used percentage per group in the menu bar window and in `acm status`. It does not call a model, and each run took 4 to 7 seconds.[13] Nothing shows until the first read succeeds.

Signed out, agy prints a sign-in URL, opens it in the browser with the `open` command it finds on PATH, and waits.[13] A background poll must not open a browser, so acm puts an `open` and an `xdg-open` that do nothing in `~/.acm/agy-shim` first on PATH. It stops agy as soon as the sign-in message appears and tries again after 6 hours. Run `agy` once yourself to sign in.

## Footnotes

[1] 2026-11-02, Claude Code 2.1.316. On two accounts, `claude -p "/usage" --output-format json` reported `usage` tokens of 0 and `total_cost_usd` of 0. The output format was checked in the `/usage` code of the same version.

[2] 2026-10-30. Removing a menu bar plugin that called the same API every 2 minutes stopped the 429s on the default account.

[3] Anthropic help article "What is the Ultra plan?" https://support.claude.com/en/articles/17728952-what-is-the-ultra-plan

[4] On 2026-11-01, the usage API response for the default account had `five_hour` as null. On 2026-11-02, the `/usage` output of both accounts had no Current session line.

[5] The Claude Code statusline docs say "Claude Code drops a window once its resets_at time passes". https://code.claude.com/docs/en/statusline

[6] The `StopFailure` section of the Claude Code hooks docs. The input has `session_id`, `cwd`, `transcript_path`, and `error`, and the output is not used except for `terminalSequence`. https://code.claude.com/docs/en/hooks

[7] 2026-11-03, Claude Code 2.1.316. A haiku session on the default account was told to remember a code word, then recorded as limited. `acm resume` refused while the session was open. After the session was closed, `acm resume` picked the second account and opened it there. Asked for the code word there, it answered correctly, and the other-organization thinking notice appeared before the answer.

[8] 2026-11-03, Claude Code 2.1.316. Only one session on the second account had `ANTHROPIC_BASE_URL` pointed at a local fake server. The fake server answered with a `rate_limit_error` 429 and a weekly limit `rejected` header. The session showed "You've hit your weekly limit" and three options, and the hook left a record in `~/.acm/limited/`. From the record, `acm resume` reopened the session on the default account. It ran inside tmux, so the iTerm notification was not seen. Whether a real limit behaves the same is unverified.

[9] Other tools that switch accounts mid-session also say they rebuild the conversation cache on the first request after the switch. See the Limitations section of the claude-swap README and the CCS Account Pools docs. https://github.com/realiti4/claude-swap , https://docs.ccs.kaitran.ca/features/pool

[10] 2026-11-03, codex-cli 0.165.0. On a free plan default account, `initialize` through the `account/rateLimits/read` response took 0.5 to 2.0 seconds. In the response, `primary` had `windowDurationMins` 43200 and `usedPercent` 100, `secondary` was null, and `ordinaryUsageAllowed` was false.

[11] 2026-11-03, codex-cli 0.166.0. On an account upgraded from free to Plus, `acm status` showed 5h and Week. The 5h reset was five hours away, and the Week reset seven days away.

[12] 2026-11-03, agy 1.4.8. Even with `GEMINI_DIR` changed, it read `~/.gemini`. Changing `HOME` to a temp folder made it ask for sign-in again. The keychain entry name was checked, but its contents were not opened. The changelog of 1.4.12, released the same day, also said nothing about accounts or config folders. The `AGY_ACCOUNT` in the executable is a variable that picks the account of a CLI attached as a plugin. It is unrelated to agy sign-in.

[13] 2026-11-04, agy 1.4.12. `/usage` reported 0 input and output tokens and took 4.1 to 7.2 seconds. With `HOME` pointed at an empty folder, agy printed "Authentication required" and the sign-in URL, and a fake `open` placed first on PATH received that URL.

[14] 2026-11-05, Claude Code 2.1.318, jq 1.8.2, macOS 15.7.1. Five runs of the wrapper with two Claude accounts took 1.008 seconds with the list and 0.470 seconds with the wrapper from before it.

[15] 2026-11-05, Claude Code 2.1.318. A session was recorded as limited and closed with `/exit` 137 seconds later. Closing appended `cost-state`, `file-history-snapshot`, and `last-prompt` entries, which carry no time, and changed the file's modified time. Before this fix acm compared only that time, so `acm status` and `acm resume` no longer listed the session. Histories written by 2.1.296 and 2.1.316 hold a limit message as an `assistant` entry with the model `<synthetic>`, `isApiErrorMessage` true, and `error` `rate_limit`. acm reads the last 256 KB of the history and counts only an `assistant` entry from a real model.

[16] 2026-11-05, Claude Code 2.1.318, jq 1.8.2, tmux 3.8, macOS 15.7.1. In a terminal 48 columns wide, a statusline line of 44 characters showed whole, and a line of 45 showed 43 characters and `…`. With `padding` 3 in `statusLine`, a cut line took 38 columns. The statusline command received `COLUMNS=48` and `LINES=24`, and could not open `/dev/tty`. Widening the terminal to 80 columns redrew the same text and did not run the command again. With the fold, a two-line statusline behind the tag showed on four rows at 48 columns with nothing cut, and on its two rows at 140 columns. Thirty runs of the wrapper took 1.456 seconds without `COLUMNS` and 1.511 seconds with a line folded at 48 columns. With `refreshInterval` 3, the statusline folded within 6 seconds of narrowing the terminal with no key pressed, and went back to its two rows within 5 seconds of widening it. Ten runs of the wrapper around that two-line statusline command took 3.303 seconds, and ten runs of the command alone took 2.283 seconds.

[17] 2026-11-08, Claude Code 2.1.319, tmux 3.8, Python 3.9.6, macOS 15.7.1. acm's state folder was a temporary one, and the hook was set in the test folder's project settings. A fake server at `ANTHROPIC_BASE_URL` answered `/v1/messages` with a weekly limit 429, as in footnote 8. A session started with `acm -a` on the second account showed the limit screen with its three options, and the hook recorded the claude pid and the pid of acm above it. A SIGTERM sent by hand to claude on that screen closed it in 0.9 seconds with exit code 143, and the terminal was back in canonical mode. Through acm, the session was reopened on the default account with `--resume` and the continue prompt, and the fake server's first answer reached the screen. With the 429 turned back on, the session on the default account kept its limit screen, because it had left the second account less than 30 minutes before. In an interactive zsh, Ctrl-Z suspended acm and claude, and `fg` brought the session back. Pressing Ctrl-C twice ended claude, and acm exited with claude's exit code 0. The compact, forced with `ACM_COMPACT_TOKENS=0` against the fake server, wrote a `compact_boundary` entry in 4.2 seconds.

[18] 2026-11-06, Claude Code 2.1.318. A copy made with `--fork-session` of a session stopped at the weekly limit on the second account was compacted on the default account with claude-fable-5-1. The 95,000 tokens without a compact is an estimate, not a measurement. Before that, a haiku session compacted headless in a scratch folder finished the remaining three steps of a five-step task when told to continue.

[19] 2026-12-12, Claude Code 2.1.341. On two Ultra accounts, `claude -p /usage` printed the all-models line as `Current week (all models): 60% used · day 7 of 7 · resets Dec 13 at 8am (Asia/Seoul)`. The `Fable` line had no `day` part. acm 0.3.0 expected `resets` right after `% used`, so every poll failed. The last poll that worked was 14 hours old on one account and 3.4 days old on the other. Sessions were running on both accounts, so the failure reason was hidden. The `Fable` gauges showed 65% and 16% while `/usage` reported 71% and 51%. With the changed parser, the same output read as Week 48% and 60%, with both reset times.

[20] 2026-12-22, Claude Code 2.1.354. `claude -p` with `--append-system-prompt-file` or `--system-prompt-file` pointing at a path that does not exist printed `Append system prompt file not found` or `System prompt file not found` and exited with code 1. Interactive sessions were not tried.
