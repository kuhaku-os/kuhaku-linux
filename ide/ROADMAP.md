# Tsukuru · what comes next

Tsukuru is the workbench: you and Claude, in one project at a time, with files, preview, changes
and a terminal. Tōryō (an AI company with a director and a crew) is retired as a separate app.
What worked in it is rebuilt here, smaller. A future Tōryō, if it comes back, sits on top of
Tsukuru and hands it work; it does not run its own agents.

## Done (December 2026)

- **Now** (Ctrl J): every session at work, in every project, one line each. Red only where you are
  needed: Needs you, Done and not yet seen, Checks failed. Sessions run from a terminal or the home
  screen show as Elsewhere.
- **Plan meter**: session and weekly use of the Claude plan, from Claude Code's own reports; red
  from 90%.
- **Checks after each turn**: the project's own check command (found, or set in Changes) runs
  when the last turn ends. Auto-commit waits for it to pass. A failure says so in place, with
  Ask Claude to fix.
- **Mado comments**: comments left in Mado's Developer mode on a project's pages (its files, or the
  local server it started) show in the composer and go to the session in one click.
- Sessions: New session inside the project, rename in place (in the sidebar too), close, History (Ctrl H),
  and all sessions, closed ones too, in the sidebar. A click on the open project folds its sessions.
- **ChatGPT and Gemini beside Claude**: a new session can be with Claude, ChatGPT (OpenAI's Codex
  CLI) or Gemini (Google's Antigravity CLI, `agy`), each on its own subscription, no API keys; the
  chip beside Auto chooses.
- **Each project builds with its own AI**: Work Claude, Personal Claude, ChatGPT or Gemini, chosen
  bottom left beside your name. New sessions there use it (the chip beside Auto changes one session),
  and so does work the home screen hands over with `tsukuru --task FOLDER "what"` (`--ai` to differ).
- **Files from anywhere**: Add files (in Files) copies them in through Kūhaku's picker; @ File can
  browse the whole computer to show the AI a file.
- **One row of views**: Claude, Files, Preview, Changes, Terminal, each the whole page; no strips or
  side panels. Settings (AI, Connections, Rules) is a page too.

- **The editor helps**: problems from the project's own checkers (ruff, ShellCheck, ESLint, node) as a
  dot in the margin and a wavy line, refreshed as the AI edits; Ctrl+click or F12 goes to where a name
  is defined (Alt+Left back); select code and Ctrl K tells the AI what to change there; every change
  the AI made since its turn began shows in place, with Keep or Undo, and a dot in the file tree.

- **Parallel sessions on their own branch**: Own branch (in a new session's composer, remembered per
  project) runs it in a git worktree of its own (`~/.local/share/kuhaku/worktrees`, branch
  `tsukuru/<words>`), so sessions in one project never step on each other. Its turns are checked and
  committed there, never pushed. **Land** commits what is left, merges the project's branch in, runs
  the checks, fast-forwards the project's branch, pushes and removes the worktree; a conflict or a
  failed check stops it in place, with Ask Claude to fix. Drop throws a branch away, after asking.
  Asked again after landing, a session gets its worktree back, and its conversation with it.
- **Queue**: Ctrl+Enter (or Queue) puts a task in line; `tsukuru --queue FOLDER "what"` does it from
  anywhere. Up, Later, Hold, Drop and Pause. When there is room (the home screen's own measure: jobs
  at once, memory, the plan's limits) the next one starts on its own branch. A task like one a
  session is working on is marked so, and Give to it sends it to that session when its turn ends.
- **Helpers**: a switch per task (off by default). Claude first judges whether the task has truly
  independent parts; if so it writes its plan as numbered parts and starts them with Claude Code's
  own Agent tool, all in one reply (in the foreground), keeping the judgement and the merging. A
  part that needs what the session knows goes to a **fork** (subagent_type 'fork': the cached
  context, starts at once); one that does not to a fresh **Haiku** agent. Briefs are short and
  exact; helpers return only their result, and write big results to a file in the project, returning
  its path and a line. If the parts share files or must agree, it works as one and says why.
- **Helpers at once**: no more than Settings › AI says (4 by default), and fewer when the home
  screen's free room (memory, other sessions) or the plan's limits are short (two near the limit,
  none when there is no room); the other parts wait in line, shown as waiting, and start in the next
  batch.
- **Parallel work, in view**: helpers as quiet rows under the plan, one block per turn (job, fork or
  fresh, model, waiting, working, done, failed or not started, time), live from Claude Code's stream
  and read back from its transcripts, also those that ran in the background. Once all are done the
  block says what the split saved and spent ("about 6 min saved · 40k tokens": the helpers' summed
  time minus the wall time, tokens counted as History counts them). A page per project (the
  "branches · queued" line under its sessions) with the queue, each branch and where it stands, the
  recent splits with their time saved and tokens (and a plain word when splits keep saving little
  for what they spend), and about how much of the plan's session limit went to branches and helpers.

## From Tōryō, to rebuild here (in this order)

1. **Notes to a working session.** A PostToolUse hook hands your note to Claude after its next tool
   call, without stopping it (Tōryō's toryo_hook.py: a shell test first, so a call with no notes
   costs nothing).
2. **Second opinion before landing.** A different model (Codex CLI, or Claude with a fresh context)
   reviews the diff and ends with "Verdict: pass" or "Verdict: fail - reason". Fail blocks Land
   until you say otherwise.
3. **Questions without stopping.** Claude states what it assumes and carries on; your answer reaches
   it later. Only a question it truly cannot work around parks that task.
4. **Rules, each a switch.** No flattery, no faked success, proof of done (what was run, what it
   showed), no destructive actions without asking. Written into the session's system prompt.
5. **Night queue.** Tasks marked for tonight run within a reserve of the plan's limits, each in
   its worktree, and never merge. In the morning, Now shows what is ready to land.
6. **Numbers.** Tokens and time per session and project, from Claude Code's transcripts (Kiroku
   already counts every job; read it, do not count twice).
7. **Inbox.** Issues on the project's own private GitHub repository become queue items.
8. **Stuck work.** Sessions whose process died are marked, not left "working" forever.

## Left behind, on purpose

- An org chart (director, assistant, project manager, departments, hiring). Each layer only passed
  messages on, and every hop cost tokens and time.
- A crew from several providers in the main path. Other models are for second opinions, not for
  doing the work.
- "Cover" when credits run out. The plan meter and the night reserve make it rare; when it
  happens, the queue waits.
