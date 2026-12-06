---
name: claude-code-wrapped
description: Build a Spotify Wrapped style year-in-review of the user's Claude Code usage from their local ~/.claude data (messages, tokens, streaks, models, tools, projects, the words they type). Use when the user asks for their Claude Code Wrapped, a year in review, or a recap of their Claude Code stats.
---

# Claude Code Wrapped

You turn the data Claude Code already keeps on this computer into an animated, story-style recap: one HTML file, opened in the browser. The script does the counting. You write the story bits (era names, a few one-liners) and open the result.

`SKILL_DIR` below means the folder this file lives in. If the user pasted the GitHub link and the skill is not installed yet, clone it first:

```bash
git clone --depth 1 https://github.com/adityabatra072/claude-code-wrapped ~/.claude/skills/claude-code-wrapped
```

Needs Python 3.8+ and nothing else. Work in `~/claude-code-wrapped-out/` (create it).

## 1. Scan

```bash
python3 SKILL_DIR/scripts/wrapped.py scan --out ~/claude-code-wrapped-out/raw-main.json
```

- Reads `~/.claude` (or `$CLAUDE_CONFIG_DIR`). Pass `--claude-dir` if theirs lives elsewhere.
- Defaults to the current year. In January, ask whether they mean last year and pass `--year`.
- Big histories take a minute. It prints progress to stderr.

## 2. Other computers (ask once, don't block)

Ask in one line whether they use Claude Code on another machine too. If yes, they copy `scripts/wrapped.py` there, run `python3 wrapped.py scan --label "Work laptop"`, and bring the `raw-*.json` file back into `~/claude-code-wrapped-out/`. If they say no or don't answer, carry on.

## 3. First build

```bash
python3 SKILL_DIR/scripts/wrapped.py build ~/claude-code-wrapped-out/raw-*.json \
  --data-out ~/claude-code-wrapped-out/data.json --out ~/claude-code-wrapped-out/wrapped.html
```

## 4. Write the story

Read `data.json`. Look at `eras`, `projects`, `sessions`, `biggest_day.log`, `first_prompts`, `tools`, `bash`, `vocab`, `club`, `models`. Then write `~/claude-code-wrapped-out/story.json`:

```json
{
  "name": "optional, only if the user told you their name",
  "eras": [{"name": "The Great Rewrite", "blurb": "Moving the billing API from Express to Hono, one route at a time."}],
  "lines": {"slash": "You typed /clear 412 times. Fresh starts are a lifestyle."},
  "club": {"role": "night-shift lead"}
}
```

- `eras`: one entry per item in `data.json` eras, same order. Name each era in 1 to 3 words based on what the projects were about. The blurb is one sentence, under 110 characters, and names the real projects.
- `lines`: at most four extra one-liners, keyed by card: `msgs tokens streak big clock artist evo tools genre albums tracks vocab slash words club orbit vs money`. Only use them when the data shows something funny or specific (a repeated command, a time of day, a weird model). Skip `lines` when nothing stands out.
- Every number you write must come from `data.json`. Don't invent facts.
- Voice: short, dry, a friend roasting them a little. No em dashes, no emoji, no hype words.

## 5. Final build and open

```bash
python3 SKILL_DIR/scripts/wrapped.py build ~/claude-code-wrapped-out/raw-*.json \
  --story ~/claude-code-wrapped-out/story.json --out ~/claude-code-wrapped-out/wrapped.html
```

Open it: `open` on macOS, `xdg-open` on Linux, `start ""` on Windows.

## 6. Tell them

Give the file path and the controls: tap or arrow keys to move, Space to pause, M for sound, hold to peek. Mention that the file includes bits of their own prompts, project names and session titles. To share it, they can build a copy with `--public`, which keeps the numbers and drops all of that.

## If something looks off

- No `stats-cache.json`: the scan falls back to transcripts. Claude Code deletes transcripts after `cleanupPeriodDays` (30 by default), so older months may look empty. Say so instead of guessing.
- Cards skip themselves when there isn't enough data (no titled sessions, one project, no MCP servers). That's expected.
