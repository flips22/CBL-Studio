"""Command line: cblstudio index | seed | import | forget | compare | benchmark | gui"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from .config import Settings, load_settings


def _years(s: str | None) -> tuple[int, int] | None:
    if not s:
        return None
    m = re.fullmatch(r"\s*(\d{4})\s*(?:-\s*(\d{4}))?\s*", s)
    if not m:
        raise argparse.ArgumentTypeError("use YYYY or YYYY-YYYY, for example 2025-2026")
    a = int(m.group(1))
    return a, int(m.group(2) or a)


def _read_stdin() -> str:
    """Piped text, decoded as UTF-8 (Windows would otherwise mangle en dashes)."""
    data = sys.stdin.buffer.read()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode(sys.stdin.encoding or "cp1252", errors="replace")


def _open_cv(settings: Settings):
    from .core.localcv import LocalCV

    if not settings.localcv_path:
        sys.exit("Set localcv_path in cblstudio.toml (copy cblstudio.example.toml) or pass --localcv.")
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    if cv.index_is_stale():
        print("Note: the search index is missing or doesn't match localcv.db (it changed since). Run `cblstudio index`.")
    return cv


def cmd_index(args, settings: Settings) -> None:
    from .core.localcv import LocalCV

    if not settings.localcv_path:
        sys.exit("Set localcv_path in cblstudio.toml (copy cblstudio.example.toml) or pass --localcv.")
    from .core import cvadd

    if cvadd.missing_issues(settings):
        res = cvadd.reinject(settings)
        print(f"Put back {len(res.written['issue'])} issue(s) you added in Data management.")
    cv = LocalCV(settings.localcv_path, settings.resolved_index_path)
    if not args.no_issue_index and not cv.has_issue_index():
        print("Adding an index on cv_issue(volume_id) in localcv.db ...")
        cv.add_issue_index()
    print(f"Building {cv.index_path} ...")
    n = cv.build_index(progress=lambda c: print(f"  {c:,} volumes", end="\r"))
    print(f"\nIndexed {n:,} volumes. Full-text search: {'yes' if cv.has_fts else 'no (using LIKE)'}")
    if not args.no_credits:
        from .core.credits import build_credits, credits_path

        print(f"Building {credits_path(cv)} (the People, Characters and Teams tabs) ...")
        chars, people = build_credits(cv, progress=lambda d, t: print(f"  {d:,} of {t:,} issues", end="\r"))
        print(f"\nIndexed credits for {chars:,} characters and {people:,} people.")
    from .core import releases as rel

    if settings.resolved_releases_path.is_file():  # a new localcv.db may have issues they lacked
        from contextlib import closing

        with closing(rel.connect(settings.resolved_releases_path)) as con:
            res = rel.match(con, cv)
        if res.matched or res.unmatched:
            print(f"Weekly releases: matched {res.matched:,} more title(s), {res.unmatched:,} still not matched.")
    cv.close()


def _say(text: str) -> None:
    """Print, with characters the console can't show replaced (Windows consoles are often cp1252)."""
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(enc, "replace").decode(enc))


def cmd_addissue(args, settings: Settings) -> None:
    from .core import cvadd

    if not settings.localcv_path:
        sys.exit("Set localcv_path in cblstudio.toml (copy cblstudio.example.toml) or pass --localcv.")
    if args.reinject:
        missing = cvadd.missing_issues(settings)
        res = cvadd.reinject(settings)
        print(f"Put back {len(res.written['issue'])} of {len(missing)} missing issue(s), "
              f"{len(res.written['volume'])} volume(s), {len(res.written['publisher'])} publisher(s).")
        return
    if args.forget:
        for iid in cvadd.parse_ids(" ".join(args.ids)):
            n = cvadd.forget_issue(settings.learned_path, iid)
            print(f"4000-{iid}: {'no longer put back' if n else 'not one you added'}")
        return
    if not args.ids:
        rows = cvadd.kept_issues(settings)
        for r in rows:
            _say(f"4000-{r['id']}  {r['issue']}  {r['cover_date']}  added {r['added']}"
                 f"{'' if r['in_localcv'] else '  (missing from localcv.db)'}")
        print(f"{len(rows)} issue(s) added by hand.")
        return
    try:
        ids = cvadd.parse_ids(" ".join(args.ids))
    except ValueError as e:
        sys.exit(str(e))
    key = args.api_key or settings.comicvine_api_key
    if not key:
        sys.exit("Needs your ComicVine API key: [comicvine] api_key in cblstudio.toml, "
                 "CBLSTUDIO_COMICVINE_API_KEY, or --api-key.")
    for a in cvadd.add_issues(settings, key, ids, progress=lambda t: print(f"  {t}", end="\r")):
        print(" " * 70, end="\r")
        _say(f"4000-{a.issue_id}: {a.error}" if a.error else
             f"4000-{a.issue_id}: {a.label} {'added' if a.new else 'updated'}"
             f"{' (with its volume)' if a.new_volume else ''}")


def cmd_releases(args, settings: Settings) -> None:
    from .core import releases as rel

    if not settings.localcv_path:
        sys.exit("Set localcv_path in cblstudio.toml (copy cblstudio.example.toml) or pass --localcv.")
    path = settings.resolved_releases_path
    if args.action == "update":
        try:
            res = rel.update_releases(settings, progress=lambda t: print(f"  {t:<70}", end="\r"))
        except rel.ReleasesError as e:
            sys.exit(str(e))
        print(" " * 74, end="\r")
        print(f"Read {len(res.read)} week(s), {res.titles:,} titles: {res.match.matched:,} matched "
              f"({res.match.by_date:,} by store date, {res.match.by_name:,} by name), {res.match.unmatched:,} not.")
        if res.not_found:
            print(f"No pack found for {len(res.not_found)} week(s): {', '.join(res.not_found)}")
        if res.error:
            sys.exit(f"Stopped early: {res.error} Run it again to carry on.")
    elif args.action == "match":
        res = rel.rematch(settings, again=args.all)
        print(f"Matched {res.matched:,} title(s); {res.unmatched:,} not matched.")
    elif args.action == "unmatched":
        rows = rel.unmatched(path)
        for r in rows:
            _say(f"{r['week']}  {r['grp']:<6} {r['label'][:16]:<16} {r['title']}")
        print(f"{len(rows)} title(s) not matched.")
    st = rel.status(path)
    if args.action in ("status", "update", "match"):
        if not st.weeks:
            print(f"No weeks read yet ({path}).")
        else:
            print(f"{path}: {st.weeks:,} weeks, {st.first} to {st.last}; {st.titles:,} titles, "
                  f"{st.matched:,} matched, {st.unmatched:,} not matched"
                  + (f", {st.skipped:,} with no ComicVine issue" if st.skipped else "")
                  + (f", {st.pending:,} not tried yet (releases match)" if st.pending else "") + ".")


def cmd_seed(args, settings: Settings) -> None:
    from .core.learned import LearnedDB

    learned = LearnedDB(settings.learned_path)
    files, added = learned.seed_from_folder(Path(args.cbl_dir), progress=lambda n, p: print(f"  {n} files", end="\r"))
    aliases, sources = learned.count()
    print(f"\nRead {files} CBL files, added {added:,} matches. Learned DB now has {aliases:,} matches from {sources} sources.")
    learned.close()


def cmd_import(args, settings: Settings) -> None:
    from .core.cbl import safe_filename
    from .core.export import export_cbl, export_xlsx
    from .core.learned import LearnedDB
    from .core.matcher import Matcher
    from .core.parsers import parse_html, parse_text, parse_url
    from .core.naming import DEFAULT_TEMPLATE, default_name
    from .core.validate import check_list

    if args.url:
        result = parse_url(args.url)
    elif args.html:
        result = parse_html(Path(args.html).read_text(encoding="utf-8", errors="replace"))
    else:
        text = Path(args.text).read_text(encoding="utf-8") if args.text != "-" else _read_stdin()
        result = parse_text(text, title=Path(args.text).stem if args.text != "-" else "Reading List")

    from .core.parsers import fetch
    from .core.parsers.events import expand_events, is_timeline

    from .core.pagecache import CachedFetch

    if is_timeline(result):  # a Reading Orders timeline: only links to its reading orders
        print(f"{result.title}: a timeline of {len(result.lists)} reading orders; reading each one")
        pages = CachedFetch(fetch, settings.page_cache(), pause=0.5)
        events, added, problems = expand_events(result, pages, lambda t: print("  " + t, flush=True))
        print(f"  {pages.downloads} downloaded, {pages.hits} from saved copies")
        for p in problems:
            print(f"  couldn't read {p}")
    print(f"{result.title}: {len(result.lists)} list(s)")
    for pl in result.lists:
        skipped = sum(1 for l in pl.lines if l.kind == "skipped")
        note = "  (extra reading: left out, use --include-optional)" if pl.optional and not args.include_optional else ""
        print(f"  Part {pl.part or '-'}: {pl.title}  {pl.issue_count} issues, {skipped} lines skipped{note}")
    years = args.years or result.year_range
    if years and not args.years:
        print(f"Year range {years[0]}-{years[1]} taken from the page")
    if args.parse_only:
        return

    args.name = args.name or DEFAULT_TEMPLATE
    cv = _open_cv(settings)
    learned = LearnedDB(settings.learned_path)
    matcher = Matcher(cv, learned, settings.matching)
    out_dir = Path(args.out or settings.output_dir)
    sheets = []
    for pl in result.lists:
        if pl.optional and not args.include_optional:
            continue
        from .core.replace import apply_replacements
        lm = matcher.match_list(apply_replacements(pl, learned), years)  # remembered TPB swaps first
        c = lm.counts()
        name = default_name(lm, args.name, source=result.source, year_range=years, era=args.era or "",
                            group=result.title, sites=settings.sites, site=result.site)
        print(f"  {name}: {c['ok']} matched, {c['review']} to review, {c['miss']} unmatched")
        rep = check_list(lm)
        sheets.append((name, lm, rep))
        print(f"    checks: writes {rep.will_write} of {rep.rows} issues"
              + (f", {rep.duplicates_removed} duplicate(s) removed" if rep.duplicates_removed else ""))
        for kind in ("time_jump", "collected", "duplicate"):
            for prob in [p for p in rep.problems if p.kind == kind][:5]:
                print(f"      row {prob.row + 1}: {prob.message}")
        if c["miss"] == 0 or args.force:
            path = export_cbl(lm, out_dir, name)
            print(f"    wrote {path}")
    if args.xlsx or any(lm.counts()["miss"] for _, lm, _ in sheets):
        path = export_xlsx(sheets, out_dir / f"{safe_filename(result.title)}.xlsx")
        print(f"Review sheet: {path}")
    cv.close()
    learned.close()


def cmd_forget(args, settings: Settings) -> None:
    from .core.learned import LearnedDB

    learned = LearnedDB(settings.learned_path)
    rows = learned.find(args.name)
    if args.volume:
        rows = [r for r in rows if r[1] == args.volume]
    if not rows:
        print(f"No learned matches for \"{args.name}\".")
    for norm, vid, cv_name, start, source in rows:
        print(f"  {args.name!r} -> {cv_name} ({start}) volume {vid}   from {source}")
    if rows and args.yes:
        n = learned.forget(args.name, args.volume)
        print(f"Removed {n} learned match(es).")
    elif rows:
        print("Nothing removed yet. Add --yes to remove these (add --volume ID to remove just one).")
    learned.close()


def cmd_benchmark(args, settings: Settings) -> None:
    from .core import benchmark
    from .core.learned import LearnedDB
    from .core.matcher import Matcher

    cv = _open_cv(settings)
    learned = None if args.no_learned else LearnedDB(settings.learned_path)
    matcher = Matcher(cv, learned, settings.matching)
    res = benchmark.run(Path(args.cbl_dir), matcher, with_years=not args.no_years, holdout=not args.no_holdout,
                        limit=args.limit, progress=lambda n, p: print(f"  {n}: {p.name[:70]:<70}", end="\r"))
    print("\n" + res.summary())
    out = benchmark.write_mistakes(res, Path(args.report))
    print(f"Mistakes written to {out}")


def cmd_gui(args, settings: Settings) -> None:
    from .core.auth import refuse_reason

    password = "" if args.native else settings.password  # the desktop window is this computer only
    allow_open = args.no_password or os.environ.get("CBLSTUDIO_NO_PASSWORD", "").strip().lower() in ("1", "true", "yes")
    if (why := refuse_reason("127.0.0.1" if args.native else args.host, password, allow_open)):
        sys.exit(why)
    if password and allow_open:
        print("A password is set, so it's still asked for (--no-password only allows starting without one).")
    from .gui.app import run

    run(settings, native=args.native, host=args.host, port=args.port, show=not args.no_browser, password=password)


def cmd_compare(args, settings: Settings) -> None:
    from .core.cbldiff import cbl_changes, compare_rows, read_books

    texts = []
    for f in (args.first, args.second):
        try:
            texts.append(Path(f).read_text(encoding="utf-8-sig"))
        except OSError as e:
            sys.exit(f"Can't read {f}: {e}")
    try:
        (_, old), (_, new) = read_books(texts[0]), read_books(texts[1])
    except ValueError as e:
        sys.exit(f"Can't read a file: {e}")
    print(f"{Path(args.first).name} ({len(old)} books) -> {Path(args.second).name} ({len(new)} books)")
    changes = cbl_changes(texts[0], texts[1])
    if not changes:
        print("No difference.")
        return
    # Plain characters: a Windows console may not have "→", curly quotes or "…".
    print("\n".join(changes).translate(str.maketrans({"→": "->", "“": '"', "”": '"', "…": "..."})))
    if args.rows:
        print()
        for r in compare_rows(old, new):
            if r.status == "same":
                continue
            left = f"{r.old_pos:>4} {r.old.label()}" if r.old else ""
            right = f"{r.new_pos:>4} {r.new.label()}" if r.new else ""
            print(f"{r.status:<8} {left:<50} | {right}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="cblstudio", description="Build .cbl reading lists matched to ComicVine.")
    ap.add_argument("--config", type=Path, help="path to cblstudio.toml")
    ap.add_argument("--localcv", type=Path, help="path to localcv.db (overrides the config)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("index", help="build the volume search index (run after refreshing localcv.db)")
    p.add_argument("--no-issue-index", action="store_true", help="don't add the cv_issue(volume_id) index")
    p.add_argument("--no-credits", action="store_true",
                   help="skip the credits index used by the People and Characters tabs")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("seed", help="learn matches from a folder of verified .cbl files")
    p.add_argument("cbl_dir", help="e.g. your clone of CBL-ReadingLists")
    p.set_defaults(func=cmd_seed)

    p = sub.add_parser("import", help="parse a page or text, match it, and write CBLs")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--url")
    src.add_argument("--html", help="a saved HTML page")
    src.add_argument("--text", help="a text file, or - for stdin")
    p.add_argument("--years", type=_years, help="year range of the event, e.g. 2025-2026")
    p.add_argument("--era", help="value for {era} in --name")
    p.add_argument("--name", default=None,
                   help='file name template; fields {publisher} {years} {part} {title} {site} {era} {group}. '
                        'Default: "[{publisher}] {years} Part {part} {title} ({site})"')
    p.add_argument("--out", help="output folder (default from config)")
    p.add_argument("--xlsx", action="store_true", help="always write the .xlsx review sheet")
    p.add_argument("--force", action="store_true", help="write CBLs even with unmatched issues")
    p.add_argument("--parse-only", action="store_true", help="only show how the source was split")
    p.add_argument("--include-optional", action="store_true",
                   help="also match background / after / collected-edition sections")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("forget", help="show or remove learned matches for a series name")
    p.add_argument("name", help='series name as pasted, e.g. "Hulk"')
    p.add_argument("--volume", type=int, help="only the match to this ComicVine volume ID")
    p.add_argument("--yes", action="store_true", help="remove them (otherwise just list them)")
    p.set_defaults(func=cmd_forget)

    p = sub.add_parser("compare", help="say what is different between two .cbl files")
    p.add_argument("first", help="e.g. the repository's version")
    p.add_argument("second", help="e.g. your fixed version")
    p.add_argument("--rows", action="store_true", help="also list every differing row, side by side")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("addissue", help="add issues localcv.db is missing, from ComicVine (Data management)")
    p.add_argument("ids", nargs="*", help="issue ids: 12345, 4000-12345 or the issue's ComicVine address; "
                                          "none lists the issues added so far")
    p.add_argument("--api-key", help="your ComicVine API key (default: [comicvine] api_key)")
    p.add_argument("--reinject", action="store_true",
                   help="put the issues added so far into localcv.db where it doesn't have them "
                        "(after downloading a new one; `index` does this too)")
    p.add_argument("--forget", action="store_true", help="stop putting these issues back")
    p.set_defaults(func=cmd_addissue)

    p = sub.add_parser("releases", help="weekly releases: read the weekly packs into releases.db (Data management)")
    p.add_argument("action", nargs="?", default="status", choices=["update", "match", "status", "unmatched"],
                   help="update: read the weeks not read yet and match them; match: match the titles that "
                        "aren't matched yet (after a new localcv.db); status (default); unmatched: list them")
    p.add_argument("--all", action="store_true", help="with match: match every title again (not your picks)")
    p.set_defaults(func=cmd_releases)

    p = sub.add_parser("benchmark", help="measure accuracy against verified .cbl files")
    p.add_argument("cbl_dir")
    p.add_argument("--limit", type=int, help="only the first N files")
    p.add_argument("--no-years", action="store_true", help="leave start years out of the pasted text (harder)")
    p.add_argument("--no-holdout", action="store_true", help="let each list use its own learned matches")
    p.add_argument("--no-learned", action="store_true", help="ignore learned matches entirely")
    p.add_argument("--report", default="output/benchmark-mistakes.csv")
    p.set_defaults(func=cmd_benchmark)

    p = sub.add_parser("gui", help="open the app")
    p.add_argument("--native", action="store_true", help="open in a desktop window instead of the browser")
    p.add_argument("--host", default="127.0.0.1",
                   help="address to listen on; 127.0.0.1 is this computer only, 0.0.0.0 is every network "
                        "(the Docker image uses that, inside the container)")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--no-browser", action="store_true", help="don't open a browser tab on start")
    p.add_argument("--no-password", action="store_true",
                   help="allow listening on the network without a password (set one with CBLSTUDIO_PASSWORD "
                        "or [gui] password instead)")
    p.set_defaults(func=cmd_gui)

    args = ap.parse_args(argv)
    settings = load_settings(args.config)
    if args.localcv:
        settings.localcv_path = args.localcv
    args.func(args, settings)


if __name__ == "__main__":
    main()
