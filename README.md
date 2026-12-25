# crew

The files that run `crew` on my machine, copied on 2026-12-25. Machine names, private folders and project names are replaced by examples. crew is a milestone runner for Claude Code: you plan several milestones in one chat, then crew runs each one as a separate Claude chat, checks the result and goes on to the next.

This is the real setup on NixOS (Linux), not an installer.

## Files

| Path | What it is |
|---|---|
| `skills/crew/crew.py` | The runner: the `crew` commands, the service loop and the progress feed. Python 3.11+, standard library only |
| `skills/crew/SKILL.md` | The `/crew` skill: how the main chat interviews the user, writes a plan and starts it |
| `skills/crew/milestone.md` | Instructions for each milestone chat |
| `skills/crew/builder.md` | The builder agent that writes the code, copied into each project's `.claude/agents/` |
| `skills/crew/judge.md` | Instructions for the chat that judges a milestone that stopped |
| `skills/crew/test_crew.py` | The tests |
| `skills/claude-usage/` | `usage.py` and `session_cost.py`, which crew imports for costs and usage. Keep this folder next to `crew/` |
| `nixos/crew-excerpts.nix` | The parts of my NixOS module that install crew: the command, the service, the skill link, the phone alerts and the firewall port |

The dashboard panels that show a run (`run`, `agents`, `usage`) are in [dash](https://github.com/Zalleous/dash).

## How it is set up

1. The two folders in `skills/` sit side by side, and `~/.claude/skills/crew` links to `skills/crew`, which gives Claude Code the `/crew` command.
2. A `crew` command on the PATH runs `python3 -u crew.py "$@"`.
3. A systemd user service runs `crew serve` all the time. `KillMode=process` matters: without it, a restart of the service ends the Claude chats it started.
4. Alerts go through a `brain-alert` command that takes a title and a text and posts them to ntfy.
5. The feed listens on port 8791 on every network interface. It is read-only and needs the token that crew creates in `~/.config/crew/token`. Runs are kept in `~/.local/state/crew`.

It also needs `git` and Claude Code, signed in. Projects with an `.envrc` need `direnv`.

## Use

In Claude Code, type `/crew` to plan and start a run. Then `crew status`, `crew pause`, `crew resume` and `crew end`. `SKILL.md` has the plan format and every command.

## Before you run it

- crew works unattended in auto permission mode, commits, and pushes when the branch has a remote.
- It spends your own Claude usage.
- It reads Claude Code's internal files, so a Claude Code update can break it. Used here with 2.1.358.
- `SKILL.md` uses example names (`~/crew-plans`, `my-game`, `gpu`). Change them for your setup.
- The tests use made-up chats. One more test, which reads real chats on my machine, is left out.
