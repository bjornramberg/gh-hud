# gh-hud

A self-hosted GitHub profile HUD, generated nightly by GitHub Actions and
committed back to your profile repo as a plain image — no third-party badge
service, nothing to sign up for, no secrets to configure.

![gh-hud stats dashboard](stats.png)

> Example: the dashboard below, regenerated nightly from live public data
> for [@bjornramberg](https://github.com/bjornramberg). The committed
> [`stats.png`](stats.png) **is** that nightly picture — copy this repo's
> workflow into your own profile repo and yours takes over from there.

The generator is `generate_stats.py`: it renders `stats.png`, a 1280×720
dark dashboard — header pills, isometric contribution voxels, language
donut, and stars/PRs/streak/repos cards — using Pillow (pinned) and the
bundled JetBrains Mono fonts.

## Quick start

Copy these into your profile repository (`<username>/<username>`), keeping
the same layout:

```
generate_stats.py
requirements.txt
assets/fonts/                  # JetBrains Mono Regular + Bold (OFL)
.github/workflows/update-stats.yml
```

Embed the image in your profile `README.md`:

```markdown
![GitHub stats](stats.png)
```

Push, then either wait for the nightly run (04:00 UTC) or trigger it manually
under *Actions → Update profile stats → Run workflow*. The workflow uses the
built-in `GITHUB_TOKEN` — no secrets to configure. (Note: GitHub only allows
manually dispatching a workflow that already exists on the default branch,
so the first run happens after the files land on `main`.)

From then on, Actions refreshes `stats.png` every night and commits it back —
your profile always shows fresh numbers.

## Run it locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

.venv/bin/python generate_stats.py --mock          # offline preview, dummy data
.venv/bin/python generate_stats.py --username octocat
# or, with gh logged in / GITHUB_TOKEN set:
.venv/bin/python generate_stats.py                 # defaults to $GITHUB_REPOSITORY_OWNER
```

Options: `--username`, `--output stats.png`, `--mock`/`--demo`,
`--top-languages N` (default 6).

## How the dashboard is built

One GraphQL query (`contributionCalendar`, PR totals by state, issues, owned
public repos with stars/languages/`starredAt` history) feeds pure-Pillow
drawing at 2× supersampling, downscaled to a crisp 1280×720 PNG:

- **Isometric voxels** — each day is a 3-face prism on a ground platform;
  height = commits, face colours from the GitHub 5-step green scale
  (`0 / 1–3 / 4–6 / 7–9 / 10+`), with legend.
- **Language donut** — byte share across your non-fork public repos, in each
  language's official GitHub colour; remainder shown as the dark segment.
- **Metric cards** — stars (with a tasteful per-month bar strip underneath:
  one vertical bar per month over the last 12 months, height = new stars
  gained that month, busiest month full-height — e.g. 5 new in January vs a
  max of 10 in June renders January at half of June's height), PRs with
  merged-% pill, current streak with max streak, public/active repo count.
  Note: GitHub forbids the workflow's built-in `GITHUB_TOKEN` from listing
  *who* starred you, so in Actions the monthly counts are derived from
  nightly snapshots of the star total in `star-history.json` (committed
  alongside the image; one point per run, created automatically on the
  first run). Run locally with a personal token and the bars use real
  per-star timestamps instead — seed `star-history.json` from such a run
  if you want full history in CI from day one.

## Fonts (bundled, deterministic)

JetBrains Mono (Regular + Bold) ships in `assets/fonts/` under the SIL Open
Font License (see `assets/fonts/OFL.txt`), so CI and local rendering match
pixel-for-pixel with no system-font dependency. To swap fonts, drop
replacement `.ttf` files with the same names into `assets/fonts/` (keep the
OFL notice if you redistribute them), or delete the bundled files to fall
back to DejaVu Sans Mono.

## Customisation

- **Palette / layout** — constants at the top of `generate_stats.py`
  (`BG`, `CARD`, `GREEN_SCALE`, `ACCENTS`, dimensions…).
- **Schedule** — edit the `cron` in `.github/workflows/update-stats.yml`.
- **Username** — defaults to the repository owner; override with
  `GH_HUD_USERNAME` (the legacy `FLAIR_USERNAME` is still accepted) or
  `--username`.
- **Languages shown** — `--top-languages N` (1–8).

## Privacy & tokens

Only public data is queried, using the workflow's built-in `GITHUB_TOKEN`
(read-only for public data; the workflow asks for `contents: write` solely
so Actions can commit the refreshed image). Committed images are refreshed
nightly; if you run it locally with a personal token, only public
contributions/repos are included. There is no telemetry and no third-party
service involved at any point.

## Contributing

Issues and pull requests are welcome. Before opening a PR, make sure the
offline preview still renders:

```bash
.venv/bin/python generate_stats.py --mock --output /tmp/stats.png
```

## License

MIT — see [LICENSE](LICENSE). Bundled JetBrains Mono is under the
[SIL Open Font License](assets/fonts/OFL.txt).
