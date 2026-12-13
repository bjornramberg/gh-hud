# gh-hud

A self-hosted GitHub profile HUD, generated nightly by GitHub Actions and
committed back to your profile repo as a plain image — no third-party badge
service, nothing to sign up for, no secrets to configure.

![gh-hud stats dashboard](stats.png)

> Example: the dashboard below, regenerated nightly from live public data
> for [@bjornramberg](https://github.com/bjornramberg). The committed
> [`stats.png`](stats.png) **is** that nightly picture — copy this repo's
> workflow into your own profile repo and yours takes over from there.

Two generators live here; pick one (or run both):

| Generator | Output | Dependencies |
|---|---|---|
| `generate_stats.py` | `stats.png` — 1280×720 dark dashboard: header pills, isometric contribution voxels, language donut, stars/PRs/streak/repos cards | Pillow (pinned) + bundled JetBrains Mono |
| `skyline.py` | `profile-skyline/skyline.svg` + `stats.svg` — contributions as a night-city skyline with a stats panel | None (stdlib only) |

## Quick start (dashboard)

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

## Quick start (skyline)

Copy `skyline.py` and `.github/workflows/skyline.yml` instead, and embed:

```markdown
![Contribution skyline](profile-skyline/skyline.svg)
![GitHub stats](profile-skyline/stats.svg)
```

![Contribution skyline example](profile-skyline/skyline.svg)

> Example: `skyline.py` output for the same live data — every tower is a
> day, height is contributions, lit windows grow denser with activity.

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

For the skyline generator (no dependencies at all):

```bash
python3 skyline.py --demo                          # offline preview, dummy data
python3 skyline.py --username octocat              # uses gh auth / $GITHUB_TOKEN
```

## How the dashboard is built

One GraphQL query (`contributionCalendar`, PR totals by state, issues, owned
public repos with stars/languages/`starredAt` history) feeds pure-Pillow
drawing at 2× supersampling, downscaled to a crisp 1280×720 PNG:

- **Isometric voxels** — each day is a 3-face prism on a ground platform;
  height = commits, face colours from the GitHub 5-step green scale
  (`0 / 1–3 / 4–6 / 7–9 / 10+`), with legend.
- **Language donut** — byte share across your non-fork public repos, in each
  language's official GitHub colour; remainder shown as the dark segment.
- **Metric cards** — stars (with a real cumulative star-history sparkline
  built from `starredAt` timestamps), PRs with merged-% pill, current streak
  with max streak, public/active repo count.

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
- **Schedule** — edit the `cron` in `.github/workflows/update-stats.yml`
  (dashboard) or `.github/workflows/skyline.yml` (skyline).
- **Username** — defaults to the repository owner; override with
  `GH_HUD_USERNAME` (the legacy `FLAIR_USERNAME` is still accepted) or
  `--username`.
- **Languages shown** — `--top-languages N` (1–8).

## Privacy & tokens

Only public data is queried, using the workflow's built-in `GITHUB_TOKEN`
(read-only for public data; the workflows ask for `contents: write` solely
so Actions can commit the refreshed image). Committed images are refreshed
nightly; if you run a generator locally with a personal token, only public
contributions/repos are included. There is no telemetry and no third-party
service involved at any point.

## Contributing

Issues and pull requests are welcome. Before opening a PR, make sure both
offline previews still render:

```bash
.venv/bin/python generate_stats.py --mock --output /tmp/stats.png
python3 skyline.py --demo --out /tmp/profile-skyline
```

## License

MIT — see [LICENSE](LICENSE). Bundled JetBrains Mono is under the
[SIL Open Font License](assets/fonts/OFL.txt).
