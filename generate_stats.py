#!/usr/bin/env python3
"""gh-hud dashboard — render a 1280x720 dark GitHub stats card (PNG).

Layout (GitHub Dark Dimmed palette, JetBrains Mono, flat/minimalist):
  header bar with status pills · isometric contribution voxel chart ·
  top-languages donut · four metric cards (stars / PRs / streak / repos) ·
  footer. Rendered at 2x with Pillow and downscaled for crisp edges.

Usage:
  python generate_stats.py --username bjornramberg --output stats.png
  python generate_stats.py --mock --output stats.png     # offline preview

Token resolution: $GITHUB_TOKEN / $GH_TOKEN, else `gh auth token`.
Requires Pillow (see requirements.txt) and the bundled JetBrains Mono
fonts in assets/fonts/ (OFL — see assets/fonts/OFL.txt). Falls back to a
system monospace font if the bundled files are missing.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import random
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass, field

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover - friendly hint for first-time users
    raise SystemExit("Pillow is required:  pip install -r requirements.txt")

VERSION = "2.0"

# --------------------------------------------------------------------------
# Palette — GitHub Dark Dimmed / Tokyo-Night inspired
# --------------------------------------------------------------------------
BG = (13, 17, 23)          # #0d1117 canvas
CARD = (22, 27, 34)        # #161b22 card
CARD_ALT = (19, 24, 33)
BORDER = (48, 54, 61)      # #30363d
TEXT = (240, 246, 252)     # #f0f6fc
MUTED = (139, 148, 158)    # #8b949e
FAINT = (99, 110, 123)

GREEN_SCALE = [            # (label, min commits, color)
    ("0", 0, (22, 27, 34)),
    ("1-3", 1, (14, 68, 41)),      # #0e4429
    ("4-6", 4, (0, 109, 50)),      # #006d32
    ("7-9", 7, (38, 166, 65)),     # #26a641
    ("10+", 10, (57, 211, 83)),    # #39d353
]
ACCENTS = [(49, 120, 198), (222, 165, 132), (53, 114, 165),
           (0, 173, 216), (241, 224, 90), (88, 101, 242)]  # TS/Rust/Py/Go/JS/...

W, H = 1280, 720
SCALE = 2  # supersampling factor


def hx(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def shade(color: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, round(c * factor))) for c in color)


def green_for(count: int) -> tuple[int, int, int]:
    chosen = GREEN_SCALE[0][2]
    for _label, minimum, color in GREEN_SCALE:
        if count >= minimum:
            chosen = color
    return chosen


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------
@dataclass
class Language:
    name: str
    size: int
    color: tuple[int, int, int]


@dataclass
class ProfileData:
    username: str
    weeks: list[list[tuple[str, int]]]          # (date, count) per day
    total_contributions: int
    current_streak: int
    longest_streak: int
    active_days: int
    total_days: int
    pr_total: int
    pr_merged: int
    pr_open: int
    issues: int
    stars: int
    star_history: list[int] = field(default_factory=list)  # cumulative, ~12 pts
    stars_by_month: list[int] = field(default_factory=list)  # new stars/month, last 12
    repo_count: int = 0
    active_repos: int = 0
    languages: list[Language] = field(default_factory=list)
    lang_total: int = 1


def compute_streaks(weeks) -> tuple[int, int, int, int]:
    days = [c for wk in weeks for _d, c in wk]
    longest = run = 0
    for c in days:
        run = run + 1 if c > 0 else 0
        longest = max(longest, run)
    current = 0
    for c in reversed(days):
        if c == 0:
            if current == 0:
                continue
            break
        current += 1
    return current, longest, sum(1 for c in days if c > 0), len(days)


# --------------------------------------------------------------------------
# Fetching (GitHub GraphQL)
# --------------------------------------------------------------------------
QUERY = """
query($login: String!) {
  user(login: $login) {
    login
    pullRequests(first: 1) { totalCount }
    merged: pullRequests(states: MERGED, first: 1) { totalCount }
    openPrs: pullRequests(states: OPEN, first: 1) { totalCount }
    issues(first: 1) { totalCount }
    repositories(first: 1, ownerAffiliations: OWNER) { totalCount }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
    repos: repositories(first: 100, ownerAffiliations: OWNER, isFork: false,
                        orderBy: {field: STARGAZERS, direction: DESC}) {
      nodes {
        nameWithOwner
        stargazerCount
        pushedAt
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
        stargazers(first: 100, orderBy: {field: STARRED_AT, direction: ASC}) {
          edges { starredAt }
        }
      }
    }
  }
}
"""

# The Actions (integration) GITHUB_TOKEN may not list `stargazers`
# ("Resource not accessible by integration"); QUERY_NO_STARGAZERS is the
# fallback used then; star history is retried via REST (see below).
_STARGAZERS_BLOCK = """        stargazers(first: 100, orderBy: {field: STARRED_AT, direction: ASC}) {
          edges { starredAt }
        }
"""
QUERY_NO_STARGAZERS = QUERY.replace(_STARGAZERS_BLOCK, "")
assert QUERY_NO_STARGAZERS != QUERY, "stargazers block not found in QUERY"


def token() -> str:
    for var in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(var):
            return os.environ[var]
    if shutil.which("gh"):
        out = subprocess.run(["gh", "auth", "token"], capture_output=True,
                             text=True, timeout=15)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    return ""


def _graphql(query: str, tok: str, username: str) -> dict:
    body = json.dumps({"query": query, "variables": {"login": username}}).encode()
    req = urllib.request.Request(
        "https://api.github.com/graphql", data=body, method="POST",
        headers={"Authorization": f"Bearer {tok}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "gh-hud-dashboard"})
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"GitHub API HTTP {e.code}: "
                         f"{e.read().decode('utf-8', 'replace')[:400]}")


def _only_stargazers_forbidden(errors: list) -> bool:
    return bool(errors) and all(
        "stargazers" in (e.get("path") or []) for e in errors)


def fetch_live(username: str) -> ProfileData:
    tok = token()
    if not tok:
        raise SystemExit("No GitHub token: set GITHUB_TOKEN/GH_TOKEN, use "
                         "`gh auth login`, or run with --mock.")
    payload = _graphql(QUERY, tok, username)
    errors = payload.get("errors") or []
    star_dates = None
    if errors and _only_stargazers_forbidden(errors):
        # e.g. the workflow's built-in GITHUB_TOKEN in GitHub Actions:
        # retry without GraphQL `stargazers`, then try the REST endpoint
        # for per-month new-star counts (snapshots cover it if that also fails).
        print("note: token cannot list GraphQL stargazers; retrying via "
              "REST for star history", file=sys.stderr)
        payload = _graphql(QUERY_NO_STARGAZERS, tok, username)
        errors = payload.get("errors") or []
        if not errors:
            star_dates = fetch_star_dates_rest(
                tok, payload["data"]["user"]["repos"]["nodes"])
            print(f"note: REST stargazers returned {len(star_dates)} dates",
                  file=sys.stderr)
    if errors:
        raise SystemExit(f"GitHub GraphQL errors: {errors}")
    return normalize(payload["data"]["user"], star_dates)


def fetch_star_dates_rest(tok: str, repos: list) -> list[str]:
    """Starred-at months via REST (fallback when GraphQL `stargazers` is
    forbidden for the token, e.g. the Actions GITHUB_TOKEN). Best effort:
    returns whatever was collected before any failure."""
    dates: list[str] = []
    for repo in repos:
        full = repo.get("nameWithOwner")
        if not full or not (repo.get("stargazerCount") or 0):
            continue
        url = f"https://api.github.com/repos/{full}/stargazers?per_page=100"
        for _page in range(10):  # cap 1000 stars per repo
            if not url:
                break
            req = urllib.request.Request(
                url, headers={"Authorization": f"Bearer {tok}",
                              "Accept": "application/vnd.github.star+json",
                              "Content-Type": "application/json",
                              "X-GitHub-Api-Version": "2022-11-28",
                              "User-Agent": "gh-hud-dashboard"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    items = json.load(resp)
                    link = resp.headers.get("Link", "")
            except Exception as e:  # HTTPError, timeout, bad JSON...
                print(f"note: REST stargazers failed for {full}: {e}",
                      file=sys.stderr)
                return dates
            for item in items:
                if item.get("starred_at"):
                    dates.append(item["starred_at"][:7])  # YYYY-MM
            url = next((part.split(";")[0].strip().strip("<>")
                        for part in link.split(",")
                        if 'rel="next"' in part), None)
            if len(dates) >= 5000:
                return dates
    return dates


def last_12_months(today: dt.date | None = None) -> list[dt.date]:
    """First-of-month dates for the last 12 months, ascending."""
    today = today or dt.date.today()
    out, year, month = [], today.year, today.month
    for _ in range(12):
        out.append(dt.date(year, month, 1))
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    return list(reversed(out))


def normalize(user: dict, star_dates_override: list[str] | None = None) -> ProfileData:
    cal = user["contributionsCollection"]["contributionCalendar"]
    weeks = [[(d["date"], int(d["contributionCount"])) for d in w["contributionDays"]]
             for w in cal["weeks"]]
    current, longest, active, ndays = compute_streaks(weeks)

    languages: dict[str, list] = {}
    stars, star_dates = 0, []
    cutoff = dt.date.today() - dt.timedelta(days=365)
    active_repos = 0
    for repo in user["repos"]["nodes"]:
        stars += int(repo.get("stargazerCount") or 0)
        if str(repo.get("pushedAt") or "")[:10] >= cutoff.isoformat():
            active_repos += 1
        for edge in (repo.get("languages") or {}).get("edges", []):
            node = edge["node"]
            entry = languages.setdefault(
                node["name"], [0, hx(node["color"]) if node.get("color") else ACCENTS[0]])
            entry[0] += int(edge["size"])
        for edge in (repo.get("stargazers") or {}).get("edges", []):
            if edge.get("starredAt"):
                star_dates.append(edge["starredAt"][:7])  # YYYY-MM
    langs = [Language(n, b, c) for n, (b, c) in
             sorted(languages.items(), key=lambda kv: -kv[1][0])]

    if star_dates_override is not None:
        star_dates = list(star_dates_override)

    month_keys = [d.strftime("%Y-%m") for d in last_12_months()]
    stars_by_month = ([sum(1 for d in star_dates if d == m) for m in month_keys]
                      if star_dates else [])

    # Cumulative stars per month over the last 12 months (real history).
    # Empty when the token cannot list stargazers (Actions GITHUB_TOKEN):
    # (monthly counts then come from nightly snapshots).
    history = []
    if star_dates:
        star_dates.sort()
        months = [d.strftime("%Y-%m") for d in last_12_months()]
        running, idx = 0, 0
        for month in months:
            while idx < len(star_dates) and star_dates[idx] <= month:
                running += 1
                idx += 1
            history.append(running)
        # Stars earned before the window count as the starting baseline.
        if history and history[0] == 0 and star_dates[0] < months[0]:
            history = [sum(1 for d in star_dates if d <= m) for m in months]

    return ProfileData(
        username=user["login"], weeks=weeks,
        total_contributions=int(cal["totalContributions"]),
        current_streak=current, longest_streak=longest,
        active_days=active, total_days=ndays,
        pr_total=int(user["pullRequests"]["totalCount"]),
        pr_merged=int(user["merged"]["totalCount"]),
        pr_open=int(user["openPrs"]["totalCount"]),
        issues=int(user["issues"]["totalCount"]),
        stars=stars, star_history=history, stars_by_month=stars_by_month,
        repo_count=int(user["repositories"]["totalCount"]),
        active_repos=active_repos,
        languages=langs,
        lang_total=sum(l.size for l in langs) or 1,
    )


def fetch_mock(username: str) -> ProfileData:
    """Realistic seeded dummy data — identical shape to the live path."""
    rng = random.Random(20261213)
    today = dt.date.today()
    start = today - dt.timedelta(days=today.weekday() + 364)
    weeks, day, burst_until = [], start, -1
    for _ in range(53):
        week = []
        for dow in range(7):
            idx = (day - start).days
            if idx > burst_until and rng.random() < 0.03:
                burst_until = idx + rng.randint(4, 12)
            base = 1.2 if dow in (5, 6) else 5.0
            if idx <= burst_until:
                base *= 2.6
            count = 0 if rng.random() < 0.28 else max(1, round(rng.gauss(base, base * 0.55)))
            week.append((day.isoformat(), max(0, int(count))))
            day += dt.timedelta(days=1)
        weeks.append(week)
    current, longest, active, ndays = compute_streaks(weeks)
    langs = [Language("Go", 482_000, hx("#00ADD8")), Language("Rust", 210_000, hx("#dea584")),
             Language("Python", 148_000, hx("#3572A5")), Language("TypeScript", 92_000, hx("#3178c6")),
             Language("Makefile", 61_000, hx("#8b949e")), Language("Bash", 38_000, hx("#89e051"))]
    history, total = [], 120
    for _ in range(12):
        total += rng.randint(4, 22)
        history.append(total)
    return ProfileData(
        username=username, weeks=weeks,
        total_contributions=sum(c for wk in weeks for _d, c in wk),
        current_streak=current, longest_streak=longest, active_days=active,
        total_days=ndays, pr_total=342, pr_merged=289, pr_open=7, issues=96,
        stars=history[-1], star_history=history,
        stars_by_month=[history[0] - 120] + [b - a for a, b in zip(history, history[1:])],
        repo_count=42, active_repos=17,
        languages=langs, lang_total=sum(l.size for l in langs))


# --------------------------------------------------------------------------
# Rendering (Pillow, supersampled 2x)
# --------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def load_font(size: int, bold: bool = False):
    name = "JetBrainsMono-Bold.ttf" if bold else "JetBrainsMono-Regular.ttf"
    bundled = os.path.join(SCRIPT_DIR, "assets", "fonts", name)
    path = bundled if os.path.exists(bundled) else None
    if path is None:  # system fallbacks, in deterministic preference order
        for cand in ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold
                     else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
                     "/usr/share/fonts/TTF/DejaVuSansMono.ttf"):
            if os.path.exists(cand):
                path = cand
                break
    return ImageFont.truetype(path, size * SCALE) if path else ImageFont.load_default()


class Canvas:
    def __init__(self, data: ProfileData, top_languages: int):
        self.data = data
        self.top_languages = top_languages
        self.img = Image.new("RGB", (W * SCALE, H * SCALE), BG)
        self.d = ImageDraw.Draw(self.img)
        self._fonts: dict[tuple[int, bool], ImageFont.ImageFont] = {}

    def font(self, size: int, bold: bool = False):
        key = (size, bold)
        if key not in self._fonts:
            self._fonts[key] = load_font(size, bold)
        return self._fonts[key]

    def xy(self, x, y):
        return (x * SCALE, y * SCALE)

    def box(self, xyxy, fill=CARD, outline=BORDER, radius=12, width=1):
        x0, y0, x1, y1 = (v * SCALE for v in xyxy)
        self.d.rounded_rectangle([x0, y0, x1, y1], radius=radius * SCALE,
                                 fill=fill, outline=outline, width=width * SCALE)

    def text(self, x, y, s, size=14, fill=TEXT, bold=False, anchor="la"):
        self.d.text(self.xy(x, y), s, font=self.font(size, bold), fill=fill, anchor=anchor)

    def text_width(self, s, size=14, bold=False):
        return self.d.textlength(s, font=self.font(size, bold)) / SCALE

    def poly(self, pts, fill, outline=None):
        scaled = [(x * SCALE, y * SCALE) for x, y in pts]
        self.d.polygon(scaled, fill=fill, outline=outline)

    # -- pieces ------------------------------------------------------------
    def octocat(self, x, y, s=34):
        """Minimal octocat head: ears, round head, eyes (flat white)."""
        d = self.d
        cx, cy = x + s / 2, y + s / 2
        d.polygon([self.xy(x + 3, y + 8), self.xy(x + 9, y + 2), self.xy(x + 13, y + 7)],
                  fill=TEXT)
        d.polygon([self.xy(x + s - 3, y + 8), self.xy(x + s - 9, y + 2), self.xy(x + s - 13, y + 7)],
                  fill=TEXT)
        d.ellipse([(x + 4) * SCALE, (y + 6) * SCALE, (x + s - 4) * SCALE, (y + s - 2) * SCALE], fill=TEXT)
        for ex in (x + s * 0.38, x + s * 0.62):
            d.ellipse([(ex - 2.2) * SCALE, (cy - 1) * SCALE, (ex + 2.2) * SCALE, (cy + 3.4) * SCALE], fill=BG)

    def pill(self, right_x, y, label, dot_color=None, size=12):
        h = 28
        tw = self.text_width(label, size, bold=True) + (20 if dot_color else 0)
        w = tw + 28
        x = right_x - w
        self.d.rounded_rectangle([x * SCALE, y * SCALE, right_x * SCALE, (y + h) * SCALE],
                                 radius=h * SCALE // 2, fill=(33, 39, 47), outline=BORDER,
                                 width=SCALE)
        tx = x + 14
        if dot_color:
            self.d.ellipse([(tx) * SCALE, (y + h / 2 - 4) * SCALE,
                            (tx + 8) * SCALE, (y + h / 2 + 4) * SCALE], fill=dot_color)
            tx += 20
        self.d.text(self.xy(tx, y + h / 2), label, font=self.font(size, bold=True),
                    fill=TEXT, anchor="lm")
        return x

    def header(self):
        y, h = 24, 60
        self.box((24, y, 1256, y + h))
        self.octocat(44, y + 13)
        title = f"@{self.data.username.upper()} // GITHUB STATS"
        self.text(92, y + h / 2, title, size=19, bold=True, anchor="lm")
        now = dt.datetime.now(dt.timezone.utc).strftime("%d %b %Y").upper()
        x2 = self.pill(1236, y + 16, f"PYTHON RENDERED // v{VERSION}")
        self.pill(x2 - 12, y + 16, f"AUTOMATED NIGHTLY // SYNCED: {now}",
                  dot_color=(57, 211, 83))

    def card_title(self, x, y, label):
        self.text(x + 20, y + 18, label, size=14, bold=True, fill=TEXT)

    def iso_chart(self, x, y, w, h):
        """Isometric voxel chart of the contribution calendar."""
        weeks = self.data.weeks
        tw, th = 19.0, 7.0
        ox, oy = x + 84, y + 102  # centre of the (0,0) back cell
        # Ground platform under the whole grid.
        n = len(weeks)
        back = (ox, oy); right = (ox + (n - 1) * tw / 2, oy + (n - 1) * th / 2)
        front = (ox + (n - 7) * tw / 2, oy + (n + 5) * th / 2)
        left = (ox - 6 * tw / 2, oy + 6 * th / 2)
        self.poly([(back[0], back[1] - th / 2 - 3), (right[0] + tw / 2 + 3, right[1]),
                   (front[0], front[1] + th / 2 + 3), (left[0] - tw / 2 - 3, left[1])],
                  fill=(24, 31, 41), outline=(58, 68, 82))
        cells = []
        for wi, week in enumerate(weeks):
            for di, (_date, count) in enumerate(week):
                cells.append((wi + di, wi, di, count))
        for _s, wi, di, count in sorted(cells):
            cx = ox + (wi - di) * tw / 2
            cy = oy + (wi + di) * th / 2
            color = green_for(count)
            height = 0 if count == 0 else min(36.0, 4 + math.sqrt(count) * 6)
            top_c = cy - height
            n = (cx, top_c - th / 2); e = (cx + tw / 2, top_c)
            s = (cx, top_c + th / 2); wst = (cx - tw / 2, top_c)
            if height == 0:
                self.poly([n, e, s, wst], fill=(29, 37, 48), outline=(66, 76, 90))
                continue
            wb = (cx - tw / 2, cy); sb = (cx, cy + th / 2); eb = (cx + tw / 2, cy)
            self.poly([wst, s, sb, wb], fill=color)                       # left
            self.poly([s, e, eb, sb], fill=shade(color, 0.62))           # right
            self.poly([n, e, s, wst], fill=shade(color, 1.22))           # top (brightest)
        # Caption + legend on the card's bottom edge.
        d = self.data
        caption = (f"{d.total_contributions:,} Commits // {d.current_streak}-Day Streak "
                   f"// Total PRs: {d.pr_total:,}")
        self.text(x + 20, y + h - 24, caption, size=12, fill=MUTED)
        lx = x + w - 20
        for label, _minimum, color in reversed(GREEN_SCALE):
            lw = self.text_width(label, size=11) + 18
            lx -= lw
            self.d.rectangle([lx * SCALE, (y + h - 21) * SCALE,
                              (lx + 10) * SCALE, (y + h - 11) * SCALE],
                             fill=color, outline=BORDER, width=SCALE)
            self.text(lx + 14, y + h - 23, label, size=11, fill=MUTED)
            lx -= 10

    def donut(self, x, y, w, h):
        langs = self.data.languages[:self.top_languages]
        cx, cy, r_out, r_in = x + 158, y + 196, 102, 60
        total = self.data.lang_total or 1
        # Underlay for the "everything else" remainder.
        self.d.pieslice([(cx - r_out) * SCALE, (cy - r_out) * SCALE,
                         (cx + r_out) * SCALE, (cy + r_out) * SCALE],
                        start=0, end=360, fill=(33, 38, 45))
        start = -90.0
        for i, lang in enumerate(langs):
            frac = lang.size / total
            sweep = max(2.0, frac * 360 - 2.0)  # 2° gap = crisp separation
            color = lang.color if lang.color else ACCENTS[i % len(ACCENTS)]
            self.d.pieslice([(cx - r_out) * SCALE, (cy - r_out) * SCALE,
                             (cx + r_out) * SCALE, (cy + r_out) * SCALE],
                            start=start, end=start + sweep, fill=color)
            start += frac * 360
        self.d.ellipse([(cx - r_in) * SCALE, (cy - r_in) * SCALE,
                        (cx + r_in) * SCALE, (cy + r_in) * SCALE], fill=CARD)
        self.text(cx, cy, f"{len(langs)} LANGS", size=11, fill=MUTED, anchor="mm")
        ly = y + 94
        for i, lang in enumerate(langs):
            color = lang.color if lang.color else ACCENTS[i % len(ACCENTS)]
            pct = lang.size / total * 100
            self.d.ellipse([(x + 302) * SCALE, (ly - 1) * SCALE,
                            (x + 318) * SCALE, (ly + 15) * SCALE], fill=color)
            self.text(x + 330, ly + 7, f"{lang.name} ({pct:.0f}%)", size=15, anchor="lm")
            ly += 42

    def month_bars(self, x, y, w, h, values):
        """One vertical bar per month: height = new stars that month,
        scaled so the busiest month is full height, coloured in the same
        green scale as the contribution voxels (brightest near the peak).
        Faint nub for zero months, tiny month initials underneath."""
        if not values:
            return
        months = last_12_months()
        slot = w / len(values)
        bw = max(6, int(slot * 0.55))
        bottom = y + h
        peak = max(values) or 1
        # baseline
        self.d.rectangle([x * SCALE, bottom * SCALE, (x + w) * SCALE,
                          (bottom + 1) * SCALE], fill=(48, 54, 61))
        for i, v in enumerate(values):
            bh = max(2.0, round(v / peak * h)) if v > 0 else 2.0
            bx = x + i * slot + (slot - bw) / 2
            if v == 0:
                color = (49, 58, 72)
            else:
                # Same green scale as the contribution voxels, stepped by
                # share of the busiest month: brightest at/near the peak.
                frac = v / peak
                if frac >= 0.75:
                    color = GREEN_SCALE[4][2]   # #39d353
                elif frac >= 0.45:
                    color = GREEN_SCALE[3][2]   # #26a641
                elif frac >= 0.2:
                    color = GREEN_SCALE[2][2]   # #006d32
                else:
                    color = GREEN_SCALE[1][2]   # #0e4429
            self.d.rounded_rectangle(
                [bx * SCALE, (bottom - bh) * SCALE, (bx + bw) * SCALE,
                 bottom * SCALE],
                radius=min(3, bh / 2) * SCALE, fill=color)
            letter = months[i].strftime("%b")[0] if i < len(months) else ""
            self.text(bx + bw / 2, bottom + 8, letter, size=9, fill=FAINT,
                      anchor="mm")

    def star_icon(self, x, y, r=8):
        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * math.pi / 5
            rad = r if i % 2 == 0 else r * 0.45
            pts.append((x + rad * math.cos(ang), y + rad * math.sin(ang)))
        self.poly(pts, fill=(240, 200, 90))

    def fork_icon(self, x, y):
        c = (57, 211, 83)
        for cx, cy in ((x, y), (x + 14, y), (x + 7, y + 16)):
            self.d.ellipse([(cx - 4) * SCALE, (cy - 4) * SCALE,
                            (cx + 4) * SCALE, (cy + 4) * SCALE], outline=c, width=2 * SCALE)
        self.d.line([(x) * SCALE, (y + 4) * SCALE, (x) * SCALE, (y + 9) * SCALE,
                     (x + 7) * SCALE, (y + 12) * SCALE], fill=c, width=2 * SCALE)
        self.d.line([(x + 14) * SCALE, (y + 4) * SCALE, (x + 14) * SCALE, (y + 9) * SCALE,
                     (x + 7) * SCALE, (y + 12) * SCALE], fill=c, width=2 * SCALE)

    def flame_icon(self, x, y):
        self.poly([(x + 7, y), (x + 13, y + 8), (x + 12, y + 15),
                   (x + 7, y + 18), (x + 2, y + 15), (x + 2, y + 8)],
                  fill=(240, 140, 40))
        self.poly([(x + 7, y + 8), (x + 10, y + 12), (x + 7, y + 16), (x + 4, y + 12)],
                  fill=(240, 200, 90))

    def cube_icon(self, x, y):
        self.poly([(x + 7, y), (x + 14, y + 4), (x + 7, y + 8), (x, y + 4)], fill=(88, 101, 242))
        self.poly([(x, y + 4), (x + 7, y + 8), (x + 7, y + 15), (x, y + 11)], fill=(70, 80, 190))
        self.poly([(x + 7, y + 8), (x + 14, y + 4), (x + 14, y + 11), (x + 7, y + 15)], fill=(55, 65, 160))

    def metric_card(self, x, y, w, h, label, value, sub, pill_text=None,
                    pill_color=(14, 68, 41), icon=None):
        self.box((x, y, x + w, y + h))
        lx = x + 20
        if icon == "star":
            self.star_icon(lx + 8, y + 27)
            lx += 24
        elif icon == "fork":
            self.fork_icon(lx + 4, y + 24)
            lx += 30
        elif icon == "flame":
            self.flame_icon(lx + 2, y + 18)
            lx += 22
        elif icon == "cube":
            self.cube_icon(lx + 2, y + 20)
            lx += 22
        self.text(lx, y + 20, label, size=12, bold=True, fill=MUTED)
        self.text(x + 20, y + 44, value, size=40, bold=True)
        if pill_text:
            pw = self.text_width(pill_text, size=11, bold=True) + 22
            self.d.rounded_rectangle([(x + 20) * SCALE, (y + 94) * SCALE,
                                      (x + 20 + pw) * SCALE, (y + 118) * SCALE],
                                     radius=12 * SCALE, fill=pill_color)
            self.text(x + 31, y + 106, pill_text, size=11, bold=True, anchor="lm")
            if sub:
                self.text(x + 20, y + 126, sub, size=12, fill=MUTED)
        elif sub:
            self.text(x + 20, y + 100, sub, size=13, fill=MUTED)

    def bottom_row(self):
        y, h, gap = 476, 150, 16
        w = (1232 - 3 * gap) // 4
        d = self.data
        xs = [24 + i * (w + gap) for i in range(4)]

        # Card 1 — stars + new-stars-per-month bars (one bar per month,
        # busiest month full height, e.g. 5 in Jan vs max 10 in Jun -> Jan
        # renders at half of Jun's height).
        self.metric_card(xs[0], y, w, h, "STARS RECEIVED", f"{d.stars:,}", "",
                         icon="star")
        self.month_bars(xs[0] + 20, y + 94, w - 40, 32, d.stars_by_month)

        # Card 2 — PRs + merged pill
        merged_pct = round(d.pr_merged / d.pr_total * 100) if d.pr_total else 0
        self.metric_card(xs[1], y, w, h, "PULL REQUESTS", f"{d.pr_total:,}",
                         f"{d.pr_merged:,} merged · {d.pr_open:,} open",
                         pill_text=f"{merged_pct}% MERGED", icon="fork")

        # Card 3 — streak
        unit = "DAY" if d.current_streak == 1 else "DAYS"
        self.metric_card(xs[2], y, w, h, "CURRENT STREAK", f"{d.current_streak} {unit}",
                         "", icon="flame")
        self.text(xs[2] + 20, y + 104, f"Max Streak: {d.longest_streak} days",
                  size=13, fill=MUTED)

        # Card 4 — repositories (rank alternative)
        self.metric_card(xs[3], y, w, h, "REPOSITORIES", f"{d.repo_count:,}",
                         f"{d.active_repos} pushed in the last year",
                         pill_text="ACTIVE REPOS" if d.active_repos else "PUBLIC REPOS",
                         pill_color=(23, 43, 77), icon="cube")

    def footer(self):
        self.text(24, 656, "Source: api.github.com • Updated nightly via GitHub Actions workflow",
                  size=12, fill=FAINT)
        self.text(1256, 656, f"@{self.data.username}", size=12, fill=FAINT, anchor="ra")

    def render(self) -> Image.Image:
        self.header()
        mid_y, mid_h = 100, 360
        left_w = 608
        self.box((24, mid_y, 24 + left_w, mid_y + mid_h))
        self.card_title(24, mid_y, "CONTRIBUTION ACTIVITY (LAST 12 MONTHS)")
        self.iso_chart(24, mid_y, left_w, mid_h)
        self.box((24 + left_w + 16, mid_y, 1256, mid_y + mid_h))
        self.card_title(24 + left_w + 16, mid_y, "TOP LANGUAGES")
        self.donut(24 + left_w + 16, mid_y, 608, mid_h)
        self.bottom_row()
        self.footer()
        return self.img.resize((W, H), Image.LANCZOS)


# --------------------------------------------------------------------------
# Star-history snapshots — persisted nightly totals used for the
# per-month new-star bars when per-star timestamps are unavailable
# when the token cannot list individual stargazers (Actions GITHUB_TOKEN
# forbids both GraphQL `stargazers` and the REST endpoint). The workflow
# commits star-history.json alongside stats.png, so the series accumulates
# one point per run; seed it once from a personal-token run for full history.
# --------------------------------------------------------------------------
def load_star_snapshots(path: str) -> list[tuple[str, int]]:
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return []
    snaps = {}
    for entry in raw if isinstance(raw, list) else []:
        try:
            snaps[str(entry["date"])] = int(entry["stars"])
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(snaps.items())


def monthly_new_stars(snaps: list[tuple[str, int]]) -> list[int]:
    """New stars per month for the last 12 months, from cumulative-total
    snapshots: each month's value is its last snapshot minus the previous
    month's (the pre-window snapshot, if any, seeds the first month)."""
    if not snaps:
        return []
    months = last_12_months()
    cum = []
    for m in months:
        month_end = (dt.date.today() if m == months[-1]
                     else dt.date(m.year, m.month + 1, 1) - dt.timedelta(days=1))
        vals = [s for d, s in snaps if d <= month_end.isoformat()]
        cum.append(vals[-1] if vals else 0)
    prev_vals = [s for d, s in snaps if d < months[0].isoformat()]
    prev = prev_vals[-1] if prev_vals else 0
    out = []
    for c in cum:
        out.append(max(0, c - prev))
        prev = c
    return out


def record_star_snapshot(path: str, stars: int) -> list[tuple[str, int]]:
    today = dt.date.today()
    snaps = [(d, s) for d, s in load_star_snapshots(path)
             if d != today.isoformat()
             and d >= (today - dt.timedelta(days=370)).isoformat()]
    snaps.append((today.isoformat(), int(stars)))
    snaps.sort()
    with open(path, "w", encoding="utf-8") as fh:
        json.dump([{"date": d, "stars": s} for d, s in snaps], fh, indent=2)
        fh.write("\n")
    return snaps


# --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--username", default=os.environ.get("GH_HUD_USERNAME") or os.environ.get("FLAIR_USERNAME")
                    or os.environ.get("GITHUB_REPOSITORY_OWNER") or "bjornramberg",
                    help="GitHub username (default: $GH_HUD_USERNAME / repo owner)")
    ap.add_argument("--output", default="stats.png", help="output PNG path")
    ap.add_argument("--mock", "--demo", action="store_true", dest="mock",
                    help="offline preview with seeded dummy data (no token/API)")
    ap.add_argument("--top-languages", type=int, default=6,
                    help="languages shown in the donut/legend (default 6)")
    ap.add_argument("--history-file",
                    default=os.path.join(SCRIPT_DIR, "star-history.json"),
                    help="star-total snapshots file (default: star-history.json "
                         "next to this script; written on live runs)")
    args = ap.parse_args()

    data = fetch_mock(args.username) if args.mock else fetch_live(args.username)
    if not args.mock:
        snaps = record_star_snapshot(args.history_file, data.stars)
        if not data.stars_by_month:
            data.stars_by_month = monthly_new_stars(snaps)
    img = Canvas(data, max(1, min(8, args.top_languages))).render()
    out_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(out_dir, exist_ok=True)
    img.save(args.output)
    print(f"wrote {args.output} ({W}x{H}) — @{data.username}: "
          f"{data.total_contributions:,} contributions, {data.stars} stars, "
          f"{data.pr_total} PRs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
