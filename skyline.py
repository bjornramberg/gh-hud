#!/usr/bin/env python3
"""gh-hud (skyline) — a night-skyline GitHub profile generator.

Fetches a user's public GitHub contributions / repos / languages and renders
two dependency-free SVGs:

  skyline.svg  every day of the last year as a tower in a night city.
               Tower height ~= sqrt(contributions that day); lit windows
               grow denser with activity. Warm amber windows on teal towers.
  stats.svg    totals, streaks, a 52-week activity chart and top languages.

Usage (in CI the token comes from the workflow):
  GITHUB_TOKEN=... python3 skyline.py --username bjornramberg --out profile-skyline
Local preview without a token (uses `gh auth token` if available, else --demo):
  python3 skyline.py --username bjornramberg
  python3 skyline.py --demo
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import urllib.request
import xml.sax.saxutils as sax

# --------------------------------------------------------------------------
# Palette — night city: deep blue sky, teal towers by intensity, amber windows
# --------------------------------------------------------------------------
LEVELS = [  # (left face, right face, roof) per intensity level 0..4
    ("#0c1524", "#09101c", "#122036"),  # 0 — empty plaza
    ("#17384a", "#102836", "#26536b"),  # 1
    ("#14505c", "#0c3841", "#1f6f74"),  # 2
    ("#0f766e", "#0b5954", "#2aa198"),  # 3
    ("#0d9488", "#0a6e68", "#3ec6b8"),  # 4
]
LIT_FRACTION = [0.0, 0.25, 0.45, 0.65, 0.85]
WINDOW_COLORS = ["#fbbf24", "#fde68a", "#f59e0b", "#fff3c4"]
BG = "#0b1120"
MUTED = "#8ea0b5"
FAINT = "#5b6b82"


def level_for(count: int) -> int:
    if count <= 0:
        return 0
    if count <= 2:
        return 1
    if count <= 5:
        return 2
    if count <= 10:
        return 3
    return 4


def esc(text) -> str:
    return sax.escape(str(text), {'"': "&quot;"})


def fmt(n: int) -> str:
    return f"{n:,}"


def hash01(*parts) -> float:
    """Deterministic 0..1 from arbitrary parts (stable across runs)."""
    h = hashlib.md5("|".join(str(p) for p in parts).encode()).digest()
    return int.from_bytes(h[:4], "big") / 0xFFFFFFFF


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
QUERY = """
query($login: String!) {
  user(login: $login) {
    login
    name
    repositories(first: 1, ownerAffiliations: OWNER) { totalCount }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays { date contributionCount }
        }
      }
    }
    repos: repositories(first: 100, ownerAffiliations: OWNER, isFork: false,
                        orderBy: {field: STARGAZERS, direction: DESC}) {
      nodes {
        nameWithOwner
        stargazerCount
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          totalSize
          edges { size node { name color } }
        }
      }
    }
  }
}
"""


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


def fetch_live(username: str) -> dict:
    tok = token()
    if not tok:
        raise SystemExit(
            "No GitHub token found. Set GITHUB_TOKEN/GH_TOKEN, log in with "
            "`gh auth login`, or use --demo for an offline preview.")
    body = json.dumps({"query": QUERY, "variables": {"login": username}}).encode()
    req = urllib.request.Request(
        "https://api.github.com/graphql", data=body, method="POST",
        headers={"Authorization": f"Bearer {tok}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "gh-hud-skyline"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as e:  # noqa: B902 - surface GitHub's message
        raise SystemExit(f"GitHub API HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}")
    if payload.get("errors"):
        raise SystemExit(f"GitHub GraphQL errors: {payload['errors']}")
    return normalize(payload["data"]["user"])


def normalize(user: dict) -> dict:
    cal = user["contributionsCollection"]["contributionCalendar"]
    weeks = [[(d["date"], int(d["contributionCount"])) for d in w["contributionDays"]]
             for w in cal["weeks"]]
    languages: dict[str, list] = {}  # name -> [bytes, color]
    stars = 0
    for repo in user["repos"]["nodes"]:
        stars += int(repo.get("stargazerCount") or 0)
        lang = repo.get("languages") or {}
        for edge in lang.get("edges", []):
            node = edge["node"]
            entry = languages.setdefault(node["name"], [0, node.get("color") or "#8b949e"])
            entry[0] += int(edge["size"])
    return {
        "login": user["login"],
        "weeks": weeks,
        "total": int(cal["totalContributions"]),
        "repo_count": int(user["repositories"]["totalCount"]),
        "stars": stars,
        "languages": sorted(((n, b, c) for n, (b, c) in languages.items()),
                            key=lambda t: -t[1])[:5],
        "lang_total": sum(b for b, _c in languages.values()) or 1,
    }


def fetch_demo(username: str) -> dict:
    """Plausible synthetic year (seeded) so the design can be previewed offline."""
    rng = random.Random(20261213)
    today = dt.date.today()
    start = today - dt.timedelta(days=today.weekday() + 364)
    weeks, day = [], start
    burst_until = -1
    for w in range(53):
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
    langs = [("Go", 482_000, "#00add8"), ("Rust", 210_000, "#dea584"),
             ("Python", 148_000, "#3572A5"), ("QML", 61_000, "#44a51c"),
             ("Bash", 38_000, "#89e051")]
    total = sum(c for wk in weeks for _, c in wk)
    return {"login": username, "weeks": weeks, "total": total,
            "repo_count": 42, "stars": 318, "languages": langs,
            "lang_total": sum(b for _n, b, _c in langs)}


def streaks(weeks) -> tuple[int, int, int]:
    """(current, longest, active_days) from a flat, date-sorted day list."""
    days = [c for wk in weeks for _, c in wk]
    longest = run = 0
    for c in days:
        run = run + 1 if c > 0 else 0
        longest = max(longest, run)
    current = 0
    for c in reversed(days):
        if c == 0:
            if current == 0:
                continue  # today may not have landed yet
            break
        current += 1
    return current, longest, sum(1 for c in days if c > 0)


# --------------------------------------------------------------------------
# Skyline
# --------------------------------------------------------------------------
TOWER_W, DEPTH_X, DEPTH_Y = 18.0, 6.0, -11.0  # front width, receding offset


def tower(x: float, y: float, h: float, level: int, seed: str) -> str:
    """One tower at front-bottom-left (x, y): front face, right (depth)
    face and a slanted roof. Rows recede up-right by (DEPTH_X, DEPTH_Y)."""
    left, right, roof = LEVELS[level]
    w, dx, dy = TOWER_W, DEPTH_X, DEPTH_Y
    if level == 0 or h <= 8:
        return (f'<polygon points="{x:.0f},{y - h:.0f} {x + w:.0f},{y - h:.0f} '
                f'{x + w + dx:.0f},{y - h + dy:.0f} {x + dx:.0f},{y - h + dy:.0f}" '
                f'fill="{roof}" stroke="#24344d" stroke-width="0.6"/>'
                f'<rect x="{x:.0f}" y="{y - h:.0f}" width="{w:.0f}" height="{h:.0f}" fill="{left}"/>')
    parts = [
        f'<rect x="{x:.0f}" y="{y - h:.0f}" width="{w:.0f}" height="{h:.0f}" fill="{left}"/>',
        f'<polygon points="{x + w:.0f},{y:.0f} {x + w + dx:.0f},{y + dy:.0f} '
        f'{x + w + dx:.0f},{y + dy - h:.0f} {x + w:.0f},{y - h:.0f}" fill="{right}"/>',
        f'<polygon points="{x:.0f},{y - h:.0f} {x + w:.0f},{y - h:.0f} '
        f'{x + w + dx:.0f},{y - h + dy:.0f} {x + dx:.0f},{y - h + dy:.0f}" fill="{roof}"/>',
    ]
    # Windows: two columns on the front face, denser/brighter with level.
    rows = max(1, min(7, int(h // 17)))
    for r in range(rows):
        wy = y - h + 7 + r * ((h - 12) / rows if rows > 1 else 0)
        for c, wx in enumerate((x + 3.5, x + 10.5)):
            if hash01(seed, r, c) >= LIT_FRACTION[level]:
                if h < 52:
                    continue
                fill, opacity = "#08111d", "0.55"
            else:
                fill = WINDOW_COLORS[int(hash01(seed, "col", r, c) * len(WINDOW_COLORS)) % len(WINDOW_COLORS)]
                opacity = "0.95"
            parts.append(f'<rect x="{wx:.0f}" y="{wy:.0f}" width="4.5" height="6" '
                         f'fill="{fill}" opacity="{opacity}"/>')
    if level == 4:
        parts.append(f'<line x1="{x:.0f}" y1="{y - h:.0f}" x2="{x + w:.0f}" y2="{y - h:.0f}" '
                     f'stroke="#5eead4" stroke-width="1.4" opacity="0.8"/>')
    return "".join(parts)


def render_skyline(data: dict) -> str:
    weeks = data["weeks"]
    ncols = len(weeks)
    W, H = 1200, 520
    spacing = 20.0          # one week step along the street
    origin_x = 52.0
    front_y = 442.0         # baseline of the front (last) weekday row

    def tile(wi: int, di: int) -> tuple[float, float]:
        # di 0 = back row, di 6 = front row; rows recede up-right.
        return (origin_x + wi * spacing + di * -DEPTH_X * -1,
                front_y + (di - 6) * (-DEPTH_Y))

    # Ground/street parallelogram under the whole grid.
    fl = tile(0, 6); fr = tile(ncols - 1, 6); bk = tile(0, 0)
    ground = (f"{fl[0] - 16:.0f},{fl[1] + 10:.0f} {fr[0] + TOWER_W + DEPTH_X + 16:.0f},{fr[1] + 10:.0f} "
              f"{fr[0] + TOWER_W + DEPTH_X + 16 + (bk[0] - fl[0]):.0f},{bk[1] + 10:.0f} "
              f"{bk[0] - 16:.0f},{bk[1] + 10:.0f}")

    # Distant skyline silhouette behind the city (deterministic skyline).
    rng = random.Random(7)
    distant, dx = [], 0.0
    while dx < W:
        bw2, bh2 = rng.uniform(26, 64), rng.uniform(22, 68)
        distant.append(f'<rect x="{dx:.0f}" y="{bk[1] - bh2:.0f}" width="{bw2:.0f}" '
                       f'height="{bh2:.0f}" fill="#0d1a2e" opacity="0.55"/>')
        dx += bw2 + rng.uniform(2, 10)

    # Back rows first (di 0 -> 6), left to right within a row.
    body = []
    for di in range(7):
        for wi, week in enumerate(weeks):
            if di >= len(week):
                continue
            date, count = week[di]
            x, y = tile(wi, di)
            h = 5.0 if count == 0 else min(175.0, 10 + (count ** 0.5) * 26)
            body.append(tower(x, y, h, level_for(count), date))

    # Month labels along the front edge, where the month rolls over.
    labels, prev_month = [], None
    for wi, week in enumerate(weeks):
        if not week:
            continue
        month = week[0][0][:7]
        if month != prev_month:
            x, y = tile(wi, 6)
            name = dt.date.fromisoformat(week[0][0]).strftime("%b")
            labels.append(f'<text x="{x + TOWER_W / 2:.0f}" y="{y + 30:.0f}" font-size="12" '
                          f'fill="{FAINT}" text-anchor="middle">{name}</text>')
            prev_month = month

    # Stars: three twinkle groups (CSS animation runs in SVG-as-image).
    rng = random.Random(42)
    stars = [[], [], []]
    for i in range(130):
        sx, sy = rng.uniform(8, W - 8), rng.uniform(8, 330)
        r = rng.uniform(0.7, 1.9)
        op = rng.uniform(0.25, 0.95)
        stars[i % 3].append(f'<circle cx="{sx:.0f}" cy="{sy:.0f}" r="{r:.1f}" '
                            f'fill="#e2e8f0" opacity="{op:.2f}"/>')

    title = esc(data["login"])
    updated = dt.date.today().strftime("%d %b %Y")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="GitHub contributions as a night skyline for {title}">
<title>Contribution skyline — {title}</title>
<defs>
<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
<stop offset="0" stop-color="#030612"/><stop offset="0.55" stop-color="#0a1128"/><stop offset="1" stop-color="#16233d"/>
</linearGradient>
<radialGradient id="glow" cx="0.5" cy="0.5" r="0.5">
<stop offset="0" stop-color="#5eead4" stop-opacity="0.20"/><stop offset="1" stop-color="#5eead4" stop-opacity="0"/>
</radialGradient>
<radialGradient id="moonglow" cx="0.5" cy="0.5" r="0.5">
<stop offset="0" stop-color="#fef9c3" stop-opacity="0.35"/><stop offset="1" stop-color="#fef9c3" stop-opacity="0"/>
</radialGradient>
<clipPath id="frame"><rect width="{W}" height="{H}"/></clipPath>
<mask id="moonmask"><rect width="{W}" height="{H}" fill="white"/><circle cx="1068" cy="74" r="27" fill="black"/></mask>
</defs>
<style>
text {{ font-family: Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; }}
@keyframes tw {{ 0%,100% {{ opacity:.35; }} 50% {{ opacity:1; }} }}
.t0 {{ animation: tw 3.2s ease-in-out infinite; }}
.t1 {{ animation: tw 4.1s ease-in-out infinite; animation-delay: 1.1s; }}
.t2 {{ animation: tw 5.3s ease-in-out infinite; animation-delay: 2.2s; }}
</style>
<rect width="{W}" height="{H}" fill="url(#sky)"/>
<g clip-path="url(#frame)">
<circle cx="1052" cy="86" r="82" fill="url(#moonglow)"/>
<circle cx="1052" cy="86" r="32" fill="#fef9c3" mask="url(#moonmask)"/>
<g class="t0">{''.join(stars[0])}</g><g class="t1">{''.join(stars[1])}</g><g class="t2">{''.join(stars[2])}</g>
{''.join(distant)}
<polygon points="{ground}" fill="#0a1322" stroke="#22334f" stroke-width="1.2"/>
{''.join(body)}
{''.join(labels)}
</g>
<text x="48" y="60" font-size="32" font-weight="700" fill="#f1f5f9">Contribution Skyline</text>
<text x="48" y="88" font-size="15" fill="{MUTED}">@{title} · every tower is a day · height = commits · lit windows = activity</text>
<text x="48" y="{H - 20}" font-size="12" fill="{FAINT}">Generated by gh-hud · refreshed nightly · {updated}</text>
<text x="{W - 48}" y="{H - 20}" font-size="12" fill="{FAINT}" text-anchor="end">taller towers, brighter windows — busier days</text>
</svg>
"""


# --------------------------------------------------------------------------
# Stats panel
# --------------------------------------------------------------------------
def render_stats(data: dict) -> str:
    W, H = 1200, 380
    current, longest, active = streaks(data["weeks"])
    week_totals = [sum(c for _, c in wk) for wk in data["weeks"]]
    peak = max(week_totals) or 1
    days_total = sum(len(wk) for wk in data["weeks"]) or 365

    def stat(x, y, value, label, color="#f1f5f9"):
        return (f'<text x="{x}" y="{y}" font-size="34" font-weight="700" fill="{color}">{value}</text>'
                f'<text x="{x}" y="{y + 22}" font-size="11" letter-spacing="1.2" fill="{MUTED}">{label}</text>')

    # 52-week bars on the right.
    bx, by, bw, bh = 452, 268, 700, 150
    slot = bw / len(week_totals)
    bars = []
    for i, total in enumerate(week_totals):
        hgt = max(2, total / peak * bh)
        x = bx + i * slot
        fill = "#2dd4bf" if i == len(week_totals) - 1 else "#155e63" if total < peak * 0.4 else "#0f766e"
        if total == peak:
            fill = "#f59e0b"
        bars.append(f'<rect x="{x + slot * 0.18:.1f}" y="{by - hgt:.1f}" width="{slot * 0.64:.1f}" '
                    f'height="{hgt:.1f}" rx="2" fill="{fill}"/>')

    # Languages under the headline stats (left column).
    lang_rows = []
    total_lang = data.get("lang_total") or sum(b for _, b, _ in data["languages"]) or 1
    for i, (name, size, color) in enumerate(data["languages"]):
        y = 250 + i * 20
        pct = size / total_lang * 100
        shown = name if len(name) <= 11 else name[:10] + "…"
        lang_rows.append(
            f'<circle cx="54" cy="{y - 4}" r="5" fill="{esc(color)}"/>'
            f'<text x="66" y="{y}" font-size="13" fill="#cbd5e1">{esc(shown)}</text>'
            f'<rect x="150" y="{y - 9}" width="150" height="7" rx="3.5" fill="#1e293b"/>'
            f'<rect x="150" y="{y - 9}" width="{150 * pct / 100:.0f}" height="7" rx="3.5" fill="{esc(color)}"/>'
            f'<text x="312" y="{y}" font-size="12" fill="{MUTED}">{pct:.0f}%</text>')

    updated = dt.date.today().strftime("%d %b %Y")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="GitHub stats for {esc(data['login'])}">
<title>GitHub stats — {esc(data['login'])}</title>
<defs>
<linearGradient id="panel" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="#0d1526"/><stop offset="1" stop-color="#0a101d"/>
</linearGradient>
</defs>
<style>text {{ font-family: Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; }}</style>
<rect width="{W}" height="{H}" rx="18" fill="url(#panel)" stroke="#22334f"/>
<text x="48" y="52" font-size="24" font-weight="700" fill="#f1f5f9">GitHub, by the numbers</text>
<text x="48" y="76" font-size="13" fill="{MUTED}">@{esc(data['login'])} · public activity · updated {updated}</text>
<line x1="430" y1="44" x2="430" y2="340" stroke="#1e293b" stroke-width="1"/>
{stat(48, 128, fmt(data['total']), "CONTRIBUTIONS · 365D")}
{stat(232, 128, f"{current}d", "CURRENT STREAK", "#2dd4bf")}
{stat(48, 196, f"{longest}d", "LONGEST STREAK")}
{stat(232, 196, f"{active}/{days_total}", "ACTIVE DAYS")}
{''.join(lang_rows)}
<text x="452" y="76" font-size="13" font-weight="600" fill="#e2e8f0">Contributions per week</text>
<text x="{W - 48}" y="76" font-size="12" fill="{MUTED}" text-anchor="end">peak week: {peak} · ★ {fmt(data['stars'])} · {fmt(data['repo_count'])} public repos</text>
{''.join(bars)}
<line x1="{bx}" y1="{by}" x2="{bx + bw}" y2="{by}" stroke="#334155" stroke-width="1"/>
<text x="{bx}" y="{by + 24}" font-size="11" fill="{FAINT}">52 weeks ago</text>
<text x="{bx + bw}" y="{by + 24}" font-size="11" fill="{FAINT}" text-anchor="end">this week</text>
<text x="48" y="{H - 16}" font-size="11" fill="{FAINT}">Top languages by bytes across public repos (left) · generated by gh-hud, refreshed nightly</text>
</svg>
"""


# --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--username", default=os.environ.get("GH_HUD_USERNAME") or os.environ.get("FLAIR_USERNAME")
                    or os.environ.get("GITHUB_REPOSITORY_OWNER") or "bjornramberg",
                    help="GitHub username (default: $GH_HUD_USERNAME / repo owner)")
    ap.add_argument("--out", default="profile-skyline", help="output directory")
    ap.add_argument("--demo", action="store_true", help="synthetic data, no network/token")
    args = ap.parse_args()

    data = fetch_demo(args.username) if args.demo else fetch_live(args.username)
    if not data["weeks"]:
        raise SystemExit(f"No contribution data returned for {args.username}")
    os.makedirs(args.out, exist_ok=True)
    for name, svg in (("skyline.svg", render_skyline(data)),
                      ("stats.svg", render_stats(data))):
        path = os.path.join(args.out, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(svg)
        print(f"wrote {path} ({len(svg) / 1024:.0f} KiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
