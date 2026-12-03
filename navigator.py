# /// script
# requires-python = ">=3.15"
# ///
"""Movie navigator data: fetch a pool of films from poiskkino.dev and mark what you have watched.

fetch  reads the API (token from POISKKINO_TOKEN or the macOS keychain item "poiskkino.dev")
       by year spans, halving a span that needs more than the 10 pages a query the free plan serves,
       and writes <data>/films.jsonl
build  joins <data>/films.jsonl with <data>/watched.txt and writes the page's data into <out>:
       data.json (the board) and details/NN.json (film cards, loaded when a card opens)
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

API = "https://api.poiskkino.dev/v1.4/movie"
MAX_PAGES_PER_QUERY = 10
PAGE_SIZE = 250
# film cards are split into this many files by film id, so a card loads one small file
DETAIL_SHARDS = 64
TOP_ACTORS = 8
# genres left out of the pool: a film with any of them is dropped by build
EXCLUDED_GENRES = frozenset({"концерт", "аниме"})
# a film whose only production country is one of these is dropped; co-productions stay in
EXCLUDED_SOLE_COUNTRIES = frozenset({"Казахстан", "Кыргызстан"})
FIELDS = (
    "id", "name", "alternativeName", "year", "rating", "votes", "genres", "countries", "movieLength", "type",
    "description", "shortDescription", "slogan", "ageRating", "persons", "poster", "videos",
)
# keys of a pool record that go to the card files, not to the board
DETAIL_KEYS = ("d", "sd", "sl", "age", "dir", "act", "tr")
YOUTUBE_ID = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:embed/|watch\?v=|v/)|youtu\.be/)([\w-]{11})")


@dataclass(frozen=True)
class FilmId:
    value: int

    def __post_init__(self) -> None:
        if self.value <= 0:
            raise ValueError(f"film id must be positive, got {self.value}")


@dataclass(frozen=True)
class MyVote:
    value: int

    def __post_init__(self) -> None:
        if not 1 <= self.value <= 10:
            raise ValueError(f"vote must be 1..10, got {self.value}")


@dataclass(frozen=True)
class PoolQuery:
    min_rating: float
    min_votes: int
    year_from: int
    year_to: int

    def __post_init__(self) -> None:
        if not 0 < self.min_rating < 10:
            raise ValueError(f"min rating must be in (0, 10), got {self.min_rating}")
        if self.min_votes < 0:
            raise ValueError(f"min votes must be >= 0, got {self.min_votes}")
        if self.year_from > self.year_to:
            raise ValueError(f"year range is empty: {self.year_from}..{self.year_to}")

    def span(self, year_from: int, year_to: int) -> "PoolQuery":
        return PoolQuery(self.min_rating, self.min_votes, year_from, year_to)

    def params(self, page: int) -> list[tuple[str, str]]:
        p = [
            ("page", str(page)),
            ("limit", str(PAGE_SIZE)),
            ("type", "movie"),
            ("type", "cartoon"),
            ("rating.kp", f"{self.min_rating}-10"),
            ("votes.kp", f"{self.min_votes}-1000000000"),
            ("year", f"{self.year_from}-{self.year_to}"),
            ("sortField", "votes.kp"),
            ("sortType", "-1"),
        ]
        return p + [("selectFields", f) for f in FIELDS]


def read_token() -> str:
    token = os.environ.get("POISKKINO_TOKEN", "").strip()
    if token:
        return token
    res = subprocess.run(
        ["security", "find-generic-password", "-s", "poiskkino.dev", "-w"],
        capture_output=True, text=True, encoding="utf-8",
    )
    if res.returncode != 0 or not res.stdout.strip():
        sys.exit(
            "no token: get one from the @poiskkinodev_bot Telegram bot, then set POISKKINO_TOKEN\n"
            'or add it to the keychain: security add-generic-password -a "$USER" -s poiskkino.dev -w'
        )
    return res.stdout.strip()


def get_page(token: str, query: PoolQuery, page: int) -> dict:
    url = f"{API}?{urllib.parse.urlencode(query.params(page))}"
    req = urllib.request.Request(url, headers={"X-API-KEY": token, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:500]
        sys.exit(f"poiskkino.dev answered {e.code} on page {page}: {body}")


def trailer(videos: dict | None) -> str:
    """The YouTube id of the first trailer, or an empty string"""
    for t in (videos or {}).get("trailers") or []:
        m = YOUTUBE_ID.search(t.get("url") or "")
        if m:
            return m.group(1)
    return ""


def people(persons: list[dict], profession: str, limit: int) -> list[str]:
    """Names of a film's people in one profession, in the API's order; a person with no name is skipped"""
    names = [p.get("name") or p.get("enName") for p in persons if p.get("enProfession") == profession]
    return [n for n in names if n][:limit]


def compact(doc: dict) -> dict:
    rating = doc.get("rating") or {}
    votes = doc.get("votes") or {}
    persons = doc.get("persons") or []
    film = {
        "id": FilmId(int(doc["id"])).value,
        "n": doc.get("name") or doc.get("alternativeName") or "",
        "en": doc.get("alternativeName") or "",
        "y": doc.get("year"),
        "kp": round(float(rating.get("kp") or 0), 2),
        "kv": int(votes.get("kp") or 0),
        "im": round(float(rating.get("imdb") or 0), 1),
        "iv": int(votes.get("imdb") or 0),
        "g": [g["name"] for g in doc.get("genres") or []],
        "c": [c["name"] for c in doc.get("countries") or []],
        "len": doc.get("movieLength"),
        "t": doc["type"],
        "p": (doc.get("poster") or {}).get("previewUrl") or "",
        "d": doc.get("description") or "",
        "sd": doc.get("shortDescription") or "",
        "sl": doc.get("slogan") or "",
        "age": doc.get("ageRating"),
        "dir": people(persons, "director", len(persons)),
        "act": people(persons, "actor", TOP_ACTORS),
        "tr": trailer(doc.get("videos")),
    }
    return film


def fetch_range(token: str, query: PoolQuery) -> list[dict]:
    first = get_page(token, query, 1)
    pages = int(first["pages"])
    if pages > MAX_PAGES_PER_QUERY:
        if query.year_from == query.year_to:
            raise RuntimeError(
                f"{query.year_from}: {first['total']} films need {pages} pages, "
                f"the plan serves {MAX_PAGES_PER_QUERY}; raise --min-votes or --min-rating"
            )
        mid = (query.year_from + query.year_to) // 2
        return fetch_range(token, query.span(query.year_from, mid)) + fetch_range(token, query.span(mid + 1, query.year_to))
    films = [compact(d) for d in first["docs"]]
    for page in range(2, pages + 1):
        films += [compact(d) for d in get_page(token, query, page)["docs"]]
    print(f"{query.year_from}-{query.year_to}: {len(films)} films, {pages} requests", file=sys.stderr)
    return films


def fetch(query: PoolQuery, data: Path) -> None:
    token = read_token()
    films: list[dict] = []
    start = query.year_from
    while start <= query.year_to:
        end = min(query.year_to, start + 9 - start % 10 if start >= 2000 else start + 19 - start % 20)
        films += fetch_range(token, query.span(start, end))
        start = end + 1
    data.mkdir(parents=True, exist_ok=True)
    out = data / "films.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for film in films:
            f.write(json.dumps(film, ensure_ascii=False) + "\n")
    print(f"wrote {len(films)} films to {out}", file=sys.stderr)


def read_watched(path: Path) -> dict[FilmId, MyVote | None]:
    watched: dict[FilmId, MyVote | None] = {}
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return watched
    for item in text.split(","):
        film, _, vote = item.strip().partition(":")
        watched[FilmId(int(film))] = MyVote(int(vote)) if vote else None
    return watched


def keep(film: dict) -> bool:
    if EXCLUDED_GENRES.intersection(film["g"]):
        return False
    return not (len(film["c"]) == 1 and film["c"][0] in EXCLUDED_SOLE_COUNTRIES)


def build(data: Path, out: Path) -> None:
    watched_file = data / "watched.txt"
    watched = read_watched(watched_file) if watched_file.exists() else {}
    board: list[dict] = []
    shards: list[dict[str, dict]] = [{} for _ in range(DETAIL_SHARDS)]
    # split on "\n" only: str.splitlines() also breaks on U+2028, which descriptions contain
    for line in (data / "films.jsonl").read_text(encoding="utf-8").split("\n"):
        if not line:
            continue
        film = json.loads(line)
        if not keep(film):
            continue
        fid = FilmId(film["id"])
        card = {k: film.pop(k) for k in DETAIL_KEYS if k in film}
        card = {k: v for k, v in card.items() if v}
        if card:
            shards[fid.value % DETAIL_SHARDS][str(fid.value)] = card
        if not film.get("p"):
            film.pop("p", None)
        if fid in watched:
            film["w"] = 1
            vote = watched[fid]
            if vote is not None:
                film["my"] = vote.value
        board.append(film)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "data.json").open("w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(json.dumps(x, ensure_ascii=False) for x in board) + "\n]\n")
    details = out / "details"
    if details.exists():
        shutil.rmtree(details)
    details.mkdir()
    for i, shard in enumerate(shards):
        (details / f"{i:02d}.json").write_text(json.dumps(shard, ensure_ascii=False), encoding="utf-8")
    seen = sum(1 for x in board if x.get("w"))
    print(f"wrote {len(board)} films ({seen} watched) and {DETAIL_SHARDS} card files to {out}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=Path("data"), help="folder with films.jsonl and watched.txt (default: data)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="read the film pool from poiskkino.dev into <data>/films.jsonl")
    f.add_argument("--min-rating", type=float, default=6.5)
    f.add_argument("--min-votes", type=int, default=10000)
    f.add_argument("--year-from", type=int, default=1920)
    f.add_argument("--year-to", type=int, default=2026)
    b = sub.add_parser("build", help="write the page's data from the pool and the watched list")
    b.add_argument("--out", type=Path, required=True, help="folder the page is served from")
    args = ap.parse_args()
    if args.cmd == "fetch":
        fetch(PoolQuery(args.min_rating, args.min_votes, args.year_from, args.year_to), args.data)
    else:
        build(args.data, args.out)


if __name__ == "__main__":
    main()
