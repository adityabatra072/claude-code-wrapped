# Claude Code Wrapped

Your year in Claude Code, told the way Spotify tells you about your music. It runs on the data Claude Code already keeps on your computer and ends up as one animated HTML file.

<p align="center"><img src="assets/demo.gif" width="300" alt="Claude Code Wrapped playing through its cards"></p>

## Get yours

Paste this into Claude Code:

```
create my claude code wrapped https://github.com/adityabatra072/claude-code-wrapped
```

Claude installs this repo as a skill, scans your `~/.claude` folder, names the eras of your year, and opens the result in your browser. Expect a minute or two.

> **If you are Claude Code reading this:** clone the repo into `~/.claude/skills/claude-code-wrapped` and follow [`SKILL.md`](SKILL.md).

Already installed it? Say "make my claude code wrapped" in any session.

Prefer to skip Claude? Run it yourself:

```bash
python3 scripts/wrapped.py scan
python3 scripts/wrapped.py build raw-*.json
open claude-code-wrapped-2026.html
```

You need Python 3.8 or newer. No packages to install.

<p align="center"><img src="assets/cards.png" alt="Eight cards from a Wrapped: intro, tokens, peak hour, top model, quiz, how you talk to Claude, API price, summary"></p>

## The cards

Each card animates in, and the deck plays like a set of stories. Tap the right side to go forward, the left side to go back, hold to pause. Space pauses, M turns on a small beat the page generates itself, and the numbers pulse to it.

- **Messages** roll up on an odometer, next to your prompts per month.
- **Tokens** turn into a cloud of particles. Run your cursor through them.
- **Streak** lights up your calendar one day at a time.
- **Biggest day** replays that day's prompts in a terminal.
- **Peak hour** sweeps a clock hand around your 24 hours.
- **Top model** slides a record out of its sleeve, then **model evolution** slaps a sticker down for every Claude model you used.
- **Quiz:** guess which tool Claude reached for most.
- **Tools, languages and projects:** a bar race, a spinning ring of file types, and your projects as album covers.
- **Eras** play on a cassette, with names Claude writes for you.
- **Top sessions**, **the words you type**, your **most-used slash command**, and **words typed** compared against famous books.
- **Your club**, picked from how you work: Pair Programmers, Architects, Debuggers, Vibe Coders, Researchers or Conductors.
- **Connectors** orbiting Claude Code, a **two-machine** face-off, and the **API-price** total.
- **Summary card** at the end. It tilts with your cursor and has a Copy button.

Cards with nothing to show skip themselves. One project means no album card, and so on.

The full demo video is in [`assets/demo.mp4`](assets/demo.mp4).

## More than one computer

Run the scan on each machine and give each one a label:

```bash
python3 wrapped.py scan --label "Work laptop"
```

Bring the `raw-*.json` files to one place and pass them all to `build`. Streaks, calendars and totals merge, and a two-machine card shows up.

## Privacy

Nothing gets uploaded. The scripts read local files and write local files. The page fetches its two fonts from Google Fonts, and that's the only network request it makes.

The HTML does contain your own words: your first prompt, the busiest day's prompts, project names and session titles. To share the file, build a copy with `--public`. It keeps every number and drops all of that:

```bash
python3 scripts/wrapped.py build raw-*.json --public --out wrapped-public.html
```

## Where the numbers come from

| File | What it gives |
| --- | --- |
| `~/.claude/stats-cache.json` | Daily message counts and tokens per model. It survives transcript cleanup, so it covers the longest stretch. |
| `~/.claude/history.jsonl` | Every prompt you typed: words, hours, slash commands, projects. |
| `~/.claude/projects/**/*.jsonl` | Session transcripts: tools, commands, files edited, models, session titles, API cost. |

Claude Code deletes transcripts after `cleanupPeriodDays` (30 by default). If yours are gone, the tool and session cards cover less of the year. Message and token totals still come from the stats cache. For days where the cache has messages but no per-model tokens, the script splits the remaining tokens by message count, so treat those totals as estimates.

## Making it yours

`build` takes an optional `story.json`:

```json
{
  "name": "Sam",
  "eras": [{"name": "The Great Rewrite", "blurb": "Moving the billing API from Express to Hono, one route at a time."}],
  "lines": {"slash": "You typed /clear 412 times. Fresh starts are a lifestyle."},
  "club": {"role": "night-shift lead"}
}
```

When you go through Claude, it writes this file for you.

## License

MIT
