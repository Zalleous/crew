---
name: crew
description: Plan several milestones with the user, then run them unattended as separate Claude chats with crew, the milestone runner. Use for "/crew", "plan the next milestones", "run these milestones", "work on this while I'm away", or to check, pause, resume or end a run that crew started. Not for a single task that fits in this chat.
date: 2026-12-22
type: skill
tags:
  - skill
  - claude-code
  - agents
ai-first: true
---

# Crew

## For future agent

You are the main chat. You interview the user, write a plan, start it, and stop. A service without AI (`crew.service`) starts one Opus chat per milestone, each of which hands the coding to a Sonnet builder. The service decides what is done from commits and checks, waits out usage limits, sends phone alerts and feeds the Dash panels `agents`, `run` and `usage`. Source: this folder, linked from `~/.claude/skills/crew`.

Runs only on the machine that has the crew service. `crew: command not found` means the command is not installed yet: use `python3 ~/.claude/skills/crew/crew.py`, and check `systemctl --user status crew`.

Not for projects where Claude must not use git: commits are the evidence.

## 1. Interview

1. Know which project. This chat can be in any folder (the user often starts it from the phone), so do not assume the current one: if the user did not name it, ask. Then read its vault note, its `CLAUDE.md` (not loaded by itself from another folder) and its code-rules memory.
2. Ask what the user wants from this batch, then settle everything a milestone chat could stop on: choices between designs, limits, what must not change, what may be skipped. Nobody can answer once it runs.
3. Agree on the milestones and their order. Propose which ones can run at the same time, and why.

## 2. Write the plan

In `~/crew-plans/<project>/<YYYY-MM-DD>-<slug>/`:

- `decisions.md`: the user's answers, limits and standing rules, code rules included. It wins over every other file.
- `<id>.md`, one per milestone that needs design notes. Name it in that milestone's `goal`.
- `plan.toml`, not edited after the start:

```toml
project = "~/code/my-game"        # root of a git repository
name = "Light and water"
builder = "engine-builder"        # agent in <project>/.claude/agents; default "builder"
# rules = "decisions.md"          # effort = "medium"

[[milestone]]
id = "M27"
title = "Shadows"
goal = "The sun casts soft shadows on everything. Design notes: M27.md."
after = []                        # earlier milestones it needs
parallel = true                   # default false: runs alone
targets = ["frame <= 3.0 ms on the GPU machine"]   # with the checks, the only things that decide PASS or STOP
# model = "opus"                  # effort = "high"

  [[milestone.task]]
  id = "M27-T1"                   # starts with the milestone's id
  title = "Shadow map pass"
  check = "direnv exec . cmake --build build"
  # needs = "gpu"                 # one task at a time holds this name
```

What makes a plan work:

- **Checks are the proof.** A check is a shell command, run from the project root, that exits 0 only when the task works. One that passes before the work starts proves nothing. If no command can prove a task, make it a target and say what to measure.
- Two to six tasks per milestone, each one builder brief. A milestone fits one chat.
- `parallel = true` only for milestones that touch different files and do not need each other. At most two run at once, each in its own worktree, merged one at a time. Two at once use up the usage limit about twice as fast: say so.
- A check that builds pushed `main` on another host needs `needs` with a name for that host, such as `needs = "gpu"`: in a parallel milestone, crew then runs it right after the merge. A target that the chat must measure there itself keeps the milestone sequential.
- Every distinct check runs again on the milestone's last commit, so slow ones cost time twice.

## 3. Start

1. The project must be clean, on its branch, and trusted by Claude Code. `crew start` refuses otherwise. For trust, the user opens `claude` there once: never change it yourself.
2. No builder agent in the project: copy `~/.claude/skills/crew/builder.md` to `<project>/.claude/agents/`, add the project's build and test commands, commit it.
3. Show the user the milestones, the checks and what runs in parallel. Start only after they agree, since the chats commit and push:

```bash
crew start ~/crew-plans/<project>/<folder>/plan.toml
```

   While a run is active in the same project, this queues the plan: it starts by itself when everything before it has finished. To add milestones to a run, queue a plan that holds only those, with ids the run does not use. If the queued plan cannot start (uncommitted changes, for example), the user gets an alert and it keeps trying.
4. Tell the user it runs, and end your turn. Do not wait, poll or watch it: every wake-up reads this whole chat again.

## 4. While it runs

| Command | Does |
|---|---|
| `crew status` | Task by task. Use it when the user asks how it goes; Dash shows the same |
| `crew pause` | Starts nothing new; running chats finish their milestone |
| `crew resume "<message>"` | Goes on, and passes the message to the stopped chat |
| `crew resume --accept` | Takes a stopped milestone as it is and goes on |
| `crew unqueue <run id>` | Takes a queued plan out; `crew status` lists them |
| `crew end` | Stops the run and its chats, and empties that project's queue. Unmerged work stays in its worktree |

`resume --accept` and `end` are the user's call. The user can also open a milestone's chat in the Claude app and answer it there.

A usage limit needs nothing: the run goes on after the reset. On a `RESULT: STOP`, a fresh Opus judges first, and the user hears only when it says to pause. For a problem in crew itself: `journalctl --user -u crew`.

## 5. After

Read `crew status` and each milestone's final report, not the transcripts. Tell the user what passed, what was accepted and why, the cost, and what to try by hand. Record it in the vault.
