<p align="center">
  <img src="docs/logo.svg" width="160" alt="CBL Studio logo: a comic speech balloon holding a checked reading list">
</p>

# CBL Studio

Build comic book reading lists (`.cbl`) from a reading-order web page, pasted
text, a saved HTML page or an existing CBL. Every issue is matched against a local
ComicVine dump (`localcv.db`), and the app shows how sure each match is so you only
review the doubtful ones. It also compares lists, years, weeks, creators and
characters with your Mylar, and shares finished lists to CBL-ReadingLists as pull
requests.

This is the successor to the `CBLgenerator-localCV.py` / `textToReadingList.py`
workflow in [mylar-league](https://github.com/flips22/mylar-league).

It's a point-and-click app that runs in your browser (or in its own window), on
your computer or in Docker; a command line is there too, but you don't need it.

## Screenshots

A Marvel Guides page matched, with the timeline chart and each issue's status in
Mylar:

![A matched reading list with its timeline chart and Mylar statuses](docs/screenshots/matched-list.png)

| | |
| --- | --- |
| ![The review window with candidate volumes](docs/screenshots/review-window.png) | ![Year in Review: volumes per year compared with Mylar](docs/screenshots/year-in-review.png) |
| **Review:** the rows around it, other volumes to pick, a different issue number, or the issues a TPB collects | **Year in Review:** every volume from the years and publishers you pick, against your Mylar |
| ![Week in Review: one week's releases and their Mylar status](docs/screenshots/week-in-review.png) | ![People: a creator's issues by year](docs/screenshots/people.png) |
| **Week in Review:** one week's releases by store date, with what you have and what you don't | **People, Characters and Teams:** a creator's, character's or team's issues by year, exportable as a CBL |
| ![Saved lists: progress, exports and pull requests](docs/screenshots/saved-lists.png) | |
| **Saved lists:** every list's progress, export and pull request, to pick up again | |

## Setup

Requires [uv](https://docs.astral.sh/uv/) (it installs Python and the dependencies).

```powershell
uv sync
copy cblstudio.example.toml cblstudio.toml   # then set localcv_path
uv run cblstudio index                        # one-time search index, rerun after refreshing localcv.db
uv run cblstudio seed C:\path\to\CBL-ReadingLists   # learn from the verified lists
```

`cblstudio.example.toml` explains every setting: the paths, the publisher
blacklist, `[mylar]`, `[github]` and `[gui] password`. Your own `cblstudio.toml`
and everything in `data/` and `output/` stay out of git (see `.gitignore`).

## Docker

Everything you keep lives in one folder, `./data`, mounted at `/data`:

1. Put `localcv.db` in `./data`.
2. Choose a password: create a `.env` file next to `compose.yaml` containing
   `CBLSTUDIO_PASSWORD=...`.
3. Start it:

   ```sh
   docker compose up -d --build
   ```

4. Open http://localhost:8080, or http://<this computer's address>:8080 from
   another device, and log in.

On the first start the container writes `data/cblstudio.toml` (edit it and restart
to change settings) and builds the search and credits indexes, which takes a few
minutes; `docker compose logs -f` shows the progress. `learned.db`, exported lists
(`data/output`) and the light/dark setting are kept in `./data` too.

- **After replacing localcv.db**, rebuild the indexes: click **Rebuild indexes** in
  the banner the app shows, or run `docker compose run --rm cblstudio index`
- **Seeding** from a copy of CBL-ReadingLists placed in `./data`:
  `docker compose run --rm cblstudio seed /data/CBL-ReadingLists`
- **Mylar** on the same machine: `localhost` inside the container is the container
  itself, so set `CBLSTUDIO_MYLAR_URL=http://host.docker.internal:8090/` (and
  `CBLSTUDIO_MYLAR_API_KEY`) in a `.env` file next to `compose.yaml`, or use the
  service name if Mylar runs in the same compose file.
- **Password**: other devices on your network can open the app, and anyone who
  can could add series to your Mylar and share lists under your GitHub account, so
  it asks for `CBLSTUDIO_PASSWORD` first and won't start without one. A login lasts
  until you log out (top right) or the password changes; wrong guesses are slowed
  down. The password travels unencrypted over your network, so for HTTPS put the app
  behind your reverse proxy (Caddy, Nginx Proxy Manager, Traefik, SWAG). Don't
  forward the port to the internet; use a VPN such as Tailscale or WireGuard.
- **This computer only**: publish `127.0.0.1:8080:8080` instead of `8080:8080` in
  `compose.yaml`. Then `CBLSTUDIO_NO_PASSWORD=1` lets it start without a password.
- **Secrets** (`CBLSTUDIO_PASSWORD`, `GITHUB_TOKEN`, `CBLSTUDIO_MYLAR_API_KEY`, `CBLSTUDIO_COMICVINE_API_KEY`) go in
  the `.env` file next to `compose.yaml`, which git ignores.

**Published image.** Each push to `main` publishes `ghcr.io/flips22/cbl-studio:latest`
(and a version tag such as `v1.2.0` publishes `:1.2.0`). To use it instead of building,
put `image: ghcr.io/flips22/cbl-studio:latest` in `compose.yaml` in place of
`build: .`, and update with `docker compose pull && docker compose up -d`.

**Run as your user.** The container runs as root unless you set `PUID` and `PGID`
(in `.env`, e.g. `PUID=1000` and `PGID=1000`; 99 and 100 on Unraid). Then the app runs
as that user and the files in `./data` belong to it. Folders mapped over `/data`
from elsewhere (such as your library's reading-lists folder) are left as they are.

### Unraid

The template in [`unraid/cbl-studio.xml`](unraid/cbl-studio.xml) adds CBL Studio to
the Docker tab like any other app:

1. Copy `localcv.db` to `/mnt/user/appdata/cbl-studio/` (create the folder first).
2. In the Unraid terminal, fetch the template:

   ```sh
   wget -O /boot/config/plugins/dockerMan/templates-user/my-cbl-studio.xml \
     https://raw.githubusercontent.com/flips22/CBL-Studio/main/unraid/cbl-studio.xml
   ```

3. **Docker → Add Container**, choose **cbl-studio** under Template, set a
   **Password** (and Mylar, if you like), and click **Apply**.
4. Open it from its icon (**WebUI**). The first start builds the indexes, which takes a
   few minutes; the container's log shows the progress.

It runs as `nobody:users` (PUID 99, PGID 100), so the files in appdata stay editable
over the network. If 8080 is taken, change **WebUI port**. For Mylar use your server's
IP and Mylar's port (`localhost` is the container itself). Updates show in the Docker
tab like other containers: click **apply update**. Back up `learned.db`; the appdata
backup plugin covers it.

**localcv.db in a share of its own.** At about 3 GB, `localcv.db` and the indexes
built from it are nearly all of the app's folder, and you can always download them
again, so you may not want the appdata backup copying them each time. Make a share
for them (say `comicvine`, with the cache pool as its primary storage, since the app
does many small reads), put `localcv.db` in it, and set **ComicVine database folder**
to `/mnt/user/comicvine`. The indexes and `releases.db` are then built there, and
appdata keeps only your own files (`learned.db`, the config, exports), a few MB. Map
the folder, not the file: a newer `localcv.db` copied over a mapped file isn't seen
until the container restarts.

**Folders.** Inside the container everything is under `/data` (`./data` on your
computer):

| In `/data` | What it is |
| --- | --- |
| `localcv.db` | the ComicVine database you supply (or in `/comicvine`, below) |
| `cblstudio-index.db`, `cblstudio-credits.db` | indexes built from it (rebuilt on request) |
| `releases.db` | weekly releases, matched to localcv.db |
| `learned.db` | learned matches, saved list edits and Saved lists: back this up |
| `cblstudio-pages.db` | saved copies of followed pages (timelines, events); safe to delete |
| `cblstudio.toml` | settings, written on the first start |
| `output/` | exported `.cbl` files and `.xlsx` review sheets |
| `cblstudio-session.key`, `.nicegui/` | login cookie key and the light/dark setting |

You can map other folders over these in `compose.yaml` (commented examples are
there): your library's reading-lists folder over `/data/output`, so exported CBLs
land where Kavita, Komga or Mylar read them; a CBL-ReadingLists clone at
`/data/CBL-ReadingLists` (read-only is fine) for `seed`; or a folder of its own for
the ComicVine data at `/comicvine`: `localcv.db` is then read from there, and the
indexes and `releases.db` are kept there too (`CBLSTUDIO_LOCALCV_PATH` names another
place for `localcv.db`, inside or outside Docker).

Outside Docker, `cblstudio gui` listens on this computer only and needs no password.
`--host 0.0.0.0` opens it to your network, and then a password is needed: set
`[gui] password` in `cblstudio.toml` or `CBLSTUDIO_PASSWORD` (or pass
`--no-password` to start without one anyway).

## Use

Open the app:

```powershell
uv run cblstudio gui
```

**After you copy in a newer localcv.db**, a banner at the top of the app says the
indexes no longer match it (matching would miss new series, and People,
Characters and Teams new credits). **Rebuild indexes** rebuilds both, the same as
`uv run cblstudio index`, in a couple of minutes. Any change to localcv.db's size or
modified time counts, so a copy that kept an older date is noticed too.

The Auto / Light / Dark switch at the top right sets the screen colors (Auto
follows your system setting). Your choice is remembered in the `.nicegui` folder
of the directory you run the app from. Hovering over a table cell shows its full
text.

**Sources.** The Reading lists tab reads from four places: **Web page** (an
address), **Paste text** (one issue line per line, such as `Amazing Spider-Man
(1963) #1 - #12` or `Doctor Strange of Asgard #1 to #5`), **HTML file** (a page you
saved) and **CBL file** (an existing list to edit, below). In pasted text, a first
line without an issue number names the list ("One World Under Doom Reading Order
Checklist" becomes "One World Under Doom") unless you typed a name, and a
collected edition's contents work too: a "Collects Spider-Man: The Lost Years
#0-3, Web Of Spider-Man #117-119, ..." line becomes one line per series, named
after the book on the line above it.

**Read lists** shows each list and how every line was read. ✕ crosses a line out
and ↺ brings a skipped one back as an issue line (a one-shot listed without a
number gets "#1" suggested). Lists you don't tick aren't matched.

Or from the command line, for example the Marvel Guides One World Under Doom page,
which becomes five lists:

```powershell
uv run cblstudio import --url https://marvelguides.com/one-world-under-doom-reading-order --years 2025-2026 --era 2024-Present --name "[Marvel] {era} Part {part} {title} (MG)"
```

Pages that work well: Marvel Guides, How to Love Comics (bold issue titles; the
"(2024 series)" year is read), League of Comic Geeks event pages saved as HTML
(their year range is filled in for you), Comic Book Herald (its plain tie-in
lines count, not just the bold ones; readers' comments are ignored), and Comic
Book Reading Orders. On CBRO the "(2024)" after each title is that issue's own
year (its cover or release year), not the series' start year: it decides between
volumes of the same name (the same year scores higher than a year off), lines with
the same name dated years apart are matched separately ("Thanos #1 (2003)" and
"Thanos Vol. 4 #1 (2024)"), and the year range is filled in from those years.
A "Vol. 2" in a name also keeps its rows apart from the ones without it ("Damage
Control #4" and "Damage Control Vol. 2 #4"), on any site and in pasted text.
ComicVine doesn't number volumes, so the number doesn't pick the volume.
Reading Orders (readingorders.com) builds its page in the browser, so the issues
are read from the data the page carries rather than its text: every issue in order
(Essential and Optional alike, as under "All Issues"), with its release year used
like CBRO's. The collected edition each issue is listed in names the series' start
year ("Fantastic Four (1998) #570-588"), which picks the right Fantastic Four, and
the "(2009-2012)" in the page title is the year range. An issue numbered "#∞" is
listed as skipped; bring it back with ↺ under ComicVine's name for it (for example
"S.H.I.E.L.D.: Infinity #1"). A Reading Orders **timeline**
(readingorders.com/timeline/..., such as Batman Essentials) lists reading orders, not
issues: Read lists opens each one in turn (half a second apart, with a progress
note) and makes it a list of its own, numbered in timeline order ("Part 1 Batman:
Year One"). Match and Read lists wait until every reading order is in. Untick the
ones you don't want before matching, or merge them into one CBL. The year range is
left empty (and none is suggested after matching) so each list is named by its own
years. Followed pages, here and for CBRO events, are kept for 14 days in
`cblstudio-pages.db`, so reading the same timeline again, or reopening it from Saved
lists, takes seconds instead of downloading every page again (`page_cache_days` in
`cblstudio.toml`; 0 turns it off). The address you type is always downloaded fresh,
so new reading orders still show up.
Comics Back Issues (comicsbackissues.com) pages are tables with a row per issue; each
row's year or release date is used like CBRO's. "Amazing Spider-Man 2nd Series #1" is
matched as Amazing Spider-Man, and the year picks the volume (#1 from 1999 is the 1999
volume, #500 from 2003 the 1963 one, as on ComicVine), because ComicVine doesn't number
its volumes. "Limited Series" after a name is dropped the same way. Some of its tables
give no years (Green Lantern, Starman, Buffy, Ultimate Marvel) or leave many blank
(Avengers, Iron Man, Thor), so expect more to review there. The longest pages have over
5,000 issues and take about a minute to match.
Text a page hides from view (screen-reader labels such as "Mark ... as read") is
ignored. Redwing is an app, so save the reading
order page from your browser (scroll to the end first so the whole list loads)
and import the HTML file: the "UP NEXT" card is skipped, entries without a
number (one-shots, graphic novels) are read as #1, story markers like "[A]" are
ignored, and the site shows as "(Redwing)" in the default name. Rename it under
`[sites]` in `cblstudio.toml`, e.g. `Redwing = "RW"`. Sections such as "Background reading",
"After ..." and "Collected edition" are read but left out of matching and export
unless you tick them in the app (or pass `--include-optional`). DC Comics
collection pages (dc.com) work saved as HTML too: scroll to the end of each section
first, since DC loads the rest of a section's issues as you scroll (the app says how
many a saved page is missing); cards for whole series are listed as skipped.

**Saving a page as HTML.** Some sites block downloads by the app (Cloudflare) or
build their lists with scripts, so "Web page" can't read them: save the page in
your browser and use "HTML file". When the browser's own Save Page As leaves the
list out (it often saves the page as first sent, before scripts filled it in), use
the **Save Page WE** extension for
[Chrome](https://chromewebstore.google.com/detail/save-page-we/dhhpefjklgkmgeafimnjhojgjamoafof)
or [Firefox](https://addons.mozilla.org/firefox/addon/save-page-we/): it saves the
page as you see it, as one complete HTML file. Scroll to the end of the list before
saving so everything has loaded.

**Events on Comic Book Reading Orders.** Character pages there show an event card
("Read Infinity Gauntlet here. 51 issues") where an event fits, instead of listing
its issues. Read lists shows the cards in place and offers **Include events**: it
reads each linked event page on comicbookreadingorders.com and puts that event's
issues where its card is (marked "from Infinity Gauntlet"), leaving out sections the
event page marks as extra reading, and widens the year range to match. Only one
level is followed (an event page's own event cards stay as they are). Reading the
lists again leaves the events out; a saved list opened again from Saved lists
includes them again (fetching the event pages anew).

**Editing an existing CBL.** Choose "CBL file" and upload a .cbl (one of yours, or
from CBL-ReadingLists). Its books keep the ComicVine series and issue ids they
already have, so it opens matched as it was (the reason says "from the CBL file"),
even outside the year range; only a book whose id your localcv.db doesn't have is
matched by name or number as usual. The list keeps the CBL's own name as its file
name. Then edit it (delete, add or sort rows, review, Check Mylar) and export or
share it; sharing into the same folder replaces the file there.

You can upload several CBLs at once (one list each). Sharing lists opened from CBL
files replaces each file where it already is in the repository, as one pull request
whose description says what changed in each file.

**Compare CBLs.** The button next to Learned matches takes two .cbl files (say the
repository's version and your fix) and says what is different: books added,
removed, moved, or matched to a different ComicVine issue, with the two lists side
by side. From the command line: `uv run cblstudio compare first.cbl second.cbl --rows`.

**Publisher blacklist.** The button next to Learned matches lists the publishers
whose volumes matching never suggests (mostly foreign reprints). Take one off with
its ✕, or add more by picking from localcv.db's publishers or typing a name. Changes
are saved in `[matching] publisher_blacklist` in cblstudio.toml (its comments and
the rest of the file are kept) and used straight away, by matching and by the People,
Characters and Teams tabs.

**Merging lists.** When a page gives several lists (parts, sections), tick the ones
you want as one CBL and click **Merge ticked lists…** under them, then name the
merged list. Their issues stay in page order; the lists you didn't tick stay as
they are. Reading the lists again undoes a merge; a saved list opened again from
Saved lists is merged again the same way.

**List names.** Each matched list has a name box, filled from the "Default list
name" template: `[{publisher}] {years} Part {part} {title} ({site})`, e.g.
`[Marvel] 2012-2015 Part 6.5 World of Avengers (MG)`. {publisher} is the most
common publisher in the list, {years} your year range (or the list's own span),
and {site} a short name for the source site (MG, LoCG, HTLC, CBRO, CMRO, CBH,
CBT, CBI; add your own under `[sites]` in `cblstudio.toml`). Empty fields drop out
with their brackets. Type over a name to change it; the round-arrow button puts
the default back. On the command line, `--name` takes the same template.

**Issue numbers.** Fractions and decimals are the same issue: "1.5", "1 1/2" and
"1½" all find Avengers (1963) #1½, and "½", "1/2" and "0.5" are alike (only
halves and quarters; other slashes such as "1/12" are left alone). The CBL gets
the number as ComicVine writes it. To fix a row's number, use "Issue number" in
the review dialog: the row is matched again with the new number, shows
"(was #...)", and with "Remember" ticked future lists use the new number too.

**Replace a row with individual issues.** In the review dialog, "Replace with
individual issues" swaps a row, typically a trade paperback, for issues you type
one per line ("Avengers (1963) #167-168, 170-177"). For a collected edition the
box is filled from ComicVine's description of what it collects ("Fill from
ComicVine description" does it on demand); "vol. 1" in a description becomes
that volume's start year. The new rows take the old row's place, are matched
there, and show "(replaces ...)" in the grid; date checks don't flag them.
Tick "Remember" and that line is swapped automatically in future lists; the
remembered swaps appear, and can be deleted, under "Learned matches".

**Which rows a pick changes.** When a list has a series more than once, "Apply my
pick to" in the review dialog says which rows a volume is for: the series' rows that
aren't confirmed yet (the usual choice), only this row, or the rows you tick, confirmed
ones too. The other rows keep the match they have. A pick for only some rows is saved
with that list, not remembered for the name. Each volume shows when it came out
("Dec 1989 – Feb 1990"), as two can share a name and a start year.

**Learned matches.** A volume you pick in review is remembered for that pasted
name unless you untick "Remember the volume I pick for ..." in the dialog (then
the pick only applies to the current list). The "Learned matches" button lists
the matches you picked in review (switch off "Only matches I picked" to see the ones seeded from
verified lists too). Filter, tick rows, and delete them; deleting only affects
future matching. `uv run cblstudio forget "Name"` does the same from the
command line.

**Timeline chart.** Each matched list shows cover date against list order: green
and yellow points for matched rows, red rings for rows out of place (a short
stretch dated far from the issues on both sides, like Amazing Spider-Man (1963)
issues between 2025 issues), and red triangles along the bottom for rows with no
match. Click a point to scroll the grid to that row and select it. The arrows
under the chart step through rows with no match, rows to review, and rows out of
place; "Open in review" opens the selected row. Drag the slider under the chart
or scroll on it to zoom into long lists.

**Cover and publish dates.** The table shows each issue's cover date and its
publish (store) date; ComicVine has the store date for most issues since 2010 but
few before 2000. The chart's **Cover date / Publish date** switch picks which one
it plots (issues without a publish date use their cover date, and say so). **Sort
list** puts the whole list in cover-date or publish-date order, earliest first, or
back in the list's own order; rows without a date stay after the row they followed.
The sort is saved with your other edits. Sort after fixing "Out of place" rows: a
wrong match sorts to the wrong place and its warning disappears.

**Filtering the table.** Above each list's table, "Search this list" matches any
column; under each column header a filter box narrows that column (e.g. type
"Review" under Status, or "Marvel" under Publisher; # and Score take numbers,
with options such as "greater than" behind the filter icon). Click a header to
sort. "Clear filters" resets both. Chart clicks and the arrows still find the
right row while the table is sorted or filtered; if a filter hides that row, the
app says so. The Learned matches table has the same column filters.

**Deleting and adding lines.** The ✕ at the start of a row (or "Delete row" at the
bottom left of its review window, well away from the ✕ that closes it) strikes the
row out: it stays in the list, greyed and crossed
out, but isn't written to the CBL, counted, charted or checked. Click the undo
arrow to bring it back. "Add lines" (next to the search box) takes issues typed as
you would paste them, such as `Amazing Spider-Man (1963) #203-206`, matches them,
and puts them after the selected row or any row you choose (0 = the top). Added
rows say "(added)" next to what you typed. In the .xlsx review sheet, deleted rows
are listed struck through with the status "deleted".

**Moving a row.** In a row's review window, "Order" (left of the issue number)
holds its row number. Type where it should go and press Move (or Enter): 1 puts it
at the top, and a number past the end puts it last. Its match moves with it. In a
list sorted by date, a moved row keeps its new place when you sort back to the
list's own order.

These edits (moves and picks for only some rows too) are saved in learned.db and come back whenever you match the same
list again, after closing the app too. A list is recognized by its page address
(for pasted text and saved HTML files, by its issues), its part and its title.
Edits are replayed in the order you made them; one whose row isn't in the list any
more (the page changed) is skipped, and the app says how many. "Forget edits",
under the list's heading, removes them and matches the list again as the page has
it; your remembered picks and replacements stay.

**Sharing on GitHub.** "Share on GitHub…" in the export window opens a pull
request with the lists to [CBL-ReadingLists](https://github.com/DieselTech/CBL-ReadingLists),
from your own fork. It needs a GitHub token: a classic personal access token with
the `public_repo` scope (github.com/settings/tokens), set as `GITHUB_TOKEN` or under
`[github] token` in `cblstudio.toml`. Before anything is sent you see and can edit:
the folder (suggested from the publisher and site, with the repository's folders to
pick from; the last folder you used for that publisher and site is remembered), the
file paths, the title and the description, plus a warning when a file would replace
one already there or has the same name as a list elsewhere. When a list replaces a
file whose name is in more than one folder (like the Master Reading Order parts in
both `CBRO` and `CBRO - With Events`), you pick which one it replaces, and nothing is
sent until you have. "Open pull request" then
makes your fork if needed, brings it up to date, commits the files on a new branch
(`cblstudio/...`) and opens the request; the app shows its link. Only GitHub's web
API is used, so no git install is needed. A folder you type counts as soon as you
click away from the box (no Enter needed) and is labelled "new folder" when the
repository doesn't have it yet; the file paths in the description follow the
folder (your own edits to the description stay). Sharing a list that's already in
an open pull request offers **Update pull request #N** instead (see Saved lists).

**Checks before export.** In the app, Export first shows each list's checks:
duplicate issues (only the first is written), jumps of more than two years
between consecutive issues, rows left out because nothing matched, rows not yet
confirmed, and picks that look like collected editions. Click a flagged row to
open it in review. The same checks go into a "Checks" sheet and a per-row
column in the `.xlsx` review sheet, and the command line prints them after
matching. `NumIssues` always counts the issues actually written.

`--parse-only` shows how a page was split without matching.

To see or remove a learned match that turned out wrong:

```powershell
uv run cblstudio forget "Hulk"
uv run cblstudio forget "Hulk" --volume 2954 --yes
```

After updating CBL Studio or refreshing `localcv.db`, run `uv run cblstudio index`
again. The index includes ComicVine's alternate titles ("Adventure into Fear" for
Fear, "The Uncanny X-Men" for The X-Men), so renamed series match by name. Lists with unmatched
issues are not written as CBLs (unless `--force`); an `.xlsx` review sheet is
written instead.

## Compare a list with Mylar

After matching, **Check Mylar** (next to Open in review) asks your Mylar which of the
list's volumes it tracks and the status of each issue. The table gets a **Mylar**
column (Downloaded and Archived in green, Wanted and Snatched in amber, Not tracked
and Not in Mylar in red, anything else in grey), a summary line counts the issues by
status, and the **Not in your collection** arrows jump between the rows you don't
have yet. **Add N missing volumes to Mylar…** lists the volumes Mylar doesn't track,
all ticked, to add in one go. Mylar fetches a new series' issues in the background, so
those rows say "Mylar refreshing" until you check again a minute later.
**Mark N skipped as Wanted…** lists the list's Skipped issues, all ticked, and marks
the ones you keep Wanted (Mylar's `queueIssue`). Mylar starts searching for each one
straight away, using your download settings.

It needs `[mylar] url` and `api_key` (or `CBLSTUDIO_MYLAR_URL` and
`CBLSTUDIO_MYLAR_API_KEY`); it makes one call for your series and one per tracked
volume in the list (Mylar's `getIndex` and `getComic`), plus one per issue you mark
Wanted.

## Saved lists

Every list you match is remembered on the **Saved lists** tab: where it came from,
how far it got (matched, to review, unmatched, deleted), where it was exported and
the pull request it went into. Yellow rows still have rows to review or without a
match; the filters show just the incomplete, in-progress, exported or shared ones.

- **Open list** reads the source again exactly as it was (the page, pasted text or
  HTML file is kept, compressed, in `learned.db`), ticks that list, matches it and
  replays your saved edits and the file name you gave it.
- **Check pull requests** asks GitHub whether each one is open, merged or closed and
  how many comments it has.
- **Answering review comments:** open the list, fix it, then Export CBLs → Share on
  GitHub. When the list is already in an open pull request, the share window offers
  **Update pull request #N**: one more commit on the same branch (a renamed file's
  old path is removed), so the reviewers see the change in the same pull request.
- **Forget** removes a list from the tab; nothing changes on GitHub, and your learned
  matches and saved edits stay.

Lines you crossed out or brought back on the Read lists screen aren't kept; edits
made after matching (deleted and added rows, sorting) are.

## Year in Review

The **Year in Review** tab lists every volume that started in the years you pick,
for the publishers you pick (Marvel and DC by default), straight from `localcv.db`.
Each volume gets a type with the rules of `yearInReviewTypeMaker.py`: Print,
One-Shot, Digital, GN, TPB, HC, Reprint, or None. Reprint covers anything that
reprints or collects (in the volume's or first issue's description) and names with
Omnibus, Epic Collection, Facsimile or Collection. A volume with "Infinity Comic" in
its name (Marvel's vertical-scrolling digital comics) is **Infinity**, a type of its
own, so you can show or hide those apart from other digital series. The Types box leaves out TPB, HC
and Reprint at first, as the old `booktypes` setting did. localcv.db has no
ComicVine decks, which the old script also read; for Marvel and DC that changes
the type of 40 volumes out of 23,803.

To compare with Mylar, add your server to `cblstudio.toml` and restart the app:

```toml
[mylar]
url = "http://mylar:8090/"
api_key = "your Mylar API key"
```

Then click **Check Mylar**. The chart shows, per year, how many volumes you have
and how many are missing; click a bar to show just that year in the table. Each
column has its own filter, the search box looks in every column, and the
**Missing only** switch hides what you already have (it checks Mylar first if needed). Tick rows
and click **Add selected to Mylar**, or **Add all missing shown** to add every
missing volume the filters leave visible. Both ask before anything is added.

## Week in Review

Every issue released in one week, from the publishers you pick, with its status in
Mylar. A week runs Monday to Sunday by ComicVine's store date, so DC's Tuesday and
Marvel's Wednesday releases land together. Issues without a store date (most before
2000; about 1% of recent Marvel and DC ones) can't be placed in a week.

- **Moving around:** the arrows step a week back or forward, "Go to the week of" jumps
  to any date's week, and "This week" comes back.
- **Types** trims the issues by their volume's type, with the same rules and defaults
  as Year in Review (TPB, HC and Reprint left out).
- **Mylar** is checked when a week loads (one call for your series, one per tracked
  volume that week). The Mylar column shows each issue's status, **Missing only** hides
  the ones you have (Downloaded or Archived), and the buttons add the week's untracked
  volumes to Mylar or mark its Skipped issues Wanted (Mylar searches for those straight
  away).

## People, Characters and Teams

The **People**, **Characters** and **Teams** tabs list every volume a
creator worked on, or a character or team appears in, with the same chart, filters,
types and Mylar buttons as Year in Review. Type a name (or a ComicVine ID such as
`4005-1443` for a character, `4060-1621` for a team) and press Enter, then pick from the matches. People have a Roles
filter (Writer, Artist, Cover, ...), and blacklisted publishers (the Publisher
blacklist button on the Reading lists tab) are hidden unless you untick the box.

Here the chart counts their issues by the year those issues came out, not volumes
by start year, so a 2015 Detective Comics cover counts in 2015 rather than 1937.
Click a bar to list the volumes they have issues in that year. The **Their years**
column shows the span of their issues in each volume; **Year** is still when the
volume started.

These tabs use `cblstudio-credits.db`, built from every issue's credits in
localcv.db. `uv run cblstudio index` builds it (skip with `--no-credits`), or the
tab offers a button; it takes about a minute. An index built before the Teams tab
existed has no teams: the app asks you to rebuild it once.

**Publishers.** After you pick someone, the Publishers box lists every publisher of
their volumes, busiest first, all ticked; untick one to hide its volumes (All and
None tick or untick them all). **Add to blacklist…** puts publishers from that list
on the publisher blacklist (none are picked until you choose them), for matching too.

**Export CBL…** (next to the name, once you've picked someone) writes every issue
they appear in (characters and teams) or are credited on (people) as a reading list, from
the volumes the table shows: Types, Roles and the blacklist apply. Pick the order:
cover date, or store date (the in-store date, else the cover date, as for most
issues before 2000). The file goes to the output folder and is downloaded by the
browser too. It reads those volumes' issues from localcv.db, so it takes a second
or two (about 3 seconds for Spider-Man's 18,000 issues).

## Data management: issues localcv.db is missing

The daily updates of localcv.db sometimes miss an issue that ComicVine has. On the
**Data management** tab, type its ComicVine id (`12345`, `4000-12345` or the issue's
address; several at once is fine) and your own ComicVine API key
([comicvine.gamespot.com/api](https://comicvine.gamespot.com/api/)), then click **Add
from ComicVine**. The issue is fetched and written into localcv.db, with its volume
(and the volume's publisher when localcv.db doesn't have it); the volume's issue count
is counted again. The search and credits indexes are updated for that volume, so
matching finds the issue straight away. The key is remembered in `cblstudio.toml`
under `[comicvine] api_key` (or set `CBLSTUDIO_COMICVINE_API_KEY`).

What ComicVine sent is also kept in learned.db, so a **newly downloaded localcv.db**
can get the same issues back without asking ComicVine again: the tab shows which
ones it's missing, and **Put back** writes them. Rebuilding the indexes (the banner,
or `cblstudio index`) puts them back first, on its own. Rows the new localcv.db
already has are never replaced. **Forget selected** stops putting an issue back
(localcv.db keeps it). From the command line:

```powershell
uv run cblstudio addissue 4000-123456 4000-654321
uv run cblstudio addissue
uv run cblstudio addissue --reinject
uv run cblstudio addissue --forget 4000-123456
```

(`addissue` with no ids lists the issues added so far.)

## Weekly releases

Each week's pack on getcomics.org (`other-comics/YYYY-MM-DD-weekly-pack/`, since April
2020) lists that week's new issues under DC, Marvel, Image and Indie, the indie ones by
publisher. Before that, each publisher had its own week post: DC from January 2015,
Marvel from July 2015, Image from September 2015, and Indie from July 2018.
**Update weeks**, at the bottom of the Data management tab, reads every week since 2015
that isn't read yet, plus this week and the two before again (packs come late or get
updated). It reads a page every two seconds. The first run is about 900 pages, roughly an
hour; after that it's a few pages a week. Only the titles are read; no download link
is followed.

- **The packs** are dated Wednesdays: the page for each Wednesday is guessed, a day
  either side is tried, and the newest ones come from the site's Marvel Week listing
  with their exact dates. When none of those exist, the site's search finds packs with
  a typo in the address or an odd date. (One pack has the wrong year in both its address
  and its title, April 22, 2026, posted as 2025-04-22; the app knows its address.) A week with no pack at all is noted and tried
  again on the next update.
- **The older posts** have addresses that vary (`2015-01-07-dc-week-free-download`,
  `2018-08-01-indie-week-2`), so they're found from each publisher's listing
  (`tag/dc-week/` and so on), once, and kept in releases.db.

Each title is matched to a localcv.db issue: first among the issues ComicVine says
went on sale within six days of that week (issue number, a loose series-name match,
the section's publisher, and the start year in the page's Read Online link), then by
series name through the search index, the issue with that number dated closest to the
week. A title in the DC, Marvel or Image section is taken to be that publisher's: another
publisher's volume only matches with the name nearly exactly (a co-publication such as
The Shadow/Batman from Dynamite). A title with no issue number is #1; "Book 1 - 2" is
book 1. Of 38,440 titles from January 2015 to December 2026 (620 weeks), 37,039 (96%)
matched, between 95% and 98% in every full year. Most of the rest are issues localcv.db
doesn't have yet (the newest week or two always, until the next localcv.db), indie
magazines and collections. Those are listed under **Titles not
matched**. Click a title to search for it as in a reading list's review: volumes found
by its name, the section's publisher first, then those with that issue number on sale
around that week, each with its cover and date. Click **Use this**, or change the name or
issue number and search again. A ComicVine volume or issue link works too. If the
issue isn't in localcv.db yet, add it from ComicVine at the top of the tab and click
**Match again**. Or tick titles and type the issue to use, or mark them as having no
ComicVine issue. Your picks
are kept when matching runs again.

When localcv.db changes (a newer download, or issues added in Data management), the
titles not matched yet are matched again by themselves: releases.db notes the localcv.db
they were last tried against, and the app checks it when it opens and after you add
issues. It takes about half a minute in the background, and a message says how many
more matched. If the indexes are out of date, **Rebuild indexes** does it after the
rebuild instead, and so does `cblstudio index`.

Then:

- **Year in Review, People, Characters and Teams** get a **Releases** column (how many of
  each volume's issues were in a weekly pack) and a **Releases only** switch.
- **Week in Review** gets a **Release** column and a **Releases only** switch, and
  says how many of the pack's titles didn't match an issue (hover for the list).

Everything is kept in `releases.db` next to localcv.db (`releases_path` in
`cblstudio.toml`), a file of its own, so you can share it. Someone who gets it just runs
Update weeks for the newer weeks. The titles are stored as the site wrote them, so
matching again never reads the site. From the command line:

```powershell
uv run cblstudio releases update
uv run cblstudio releases
uv run cblstudio releases unmatched
uv run cblstudio releases match
```

(`releases` alone says what's in the file; `match --all` matches every title again,
except your picks.)

## Measure accuracy

```powershell
uv run cblstudio benchmark C:\path\to\CBL-ReadingLists --limit 200
```

For each verified CBL, the benchmark rebuilds the text a user would paste, runs
the parser and matcher, and compares issue IDs. Each list's own learned matches
are hidden while it is tested. Mistakes go to `output/benchmark-mistakes.csv`.
Add `--no-years` for the harder case where the pasted text has no start years.

## Layout

```
src/cblstudio/
  core/
    normalize.py   series names, issue numbers, dashes, ranges
    parsers/       pasted text, HTML pages (site layouts), URL fetch, CBL files to edit,
                   CBRO event links (events.py)
    localcv.py     localcv.db access + cblstudio-index.db search index
    cvadd.py       Data management: issues fetched from ComicVine into localcv.db, kept and put back
    releases.py    weekly releases: weekly pack pages read into releases.db, matched to localcv.db
    learned.py     learned matches (seeded from CBL-ReadingLists, plus your fixes) and saved list edits
    listedits.py   deleted and added rows: list keys, row names, replay
    github.py      GitHub API: fork, branch, commit, pull request
    share.py       what a shared pull request holds: folders, paths, title, description
    savedlists.py  saved lists: each list's source, progress, export and pull request
    matcher.py     candidate scoring: name, issues, years, cover dates, continuity, publisher
    validate.py    duplicates, missing IDs, time jumps
    cbl.py         read/write .cbl
    export.py      .cbl and .xlsx output
    benchmark.py   accuracy test against verified lists
    yearreview.py  Year in Review: volumes per year, types, Mylar comparison
    credits.py     the People, Characters and Teams tabs: credits index and lookups
    weekreview.py  Week in Review: a week's issues by store date, with their volume's type
    mylar.py       Mylar API client: series, issue statuses, add series, mark wanted
    auth.py        the optional password: session key, login token, slowing down guesses
  gui/app.py       NiceGUI screen: import, match, review, export, share
  gui/yearreview.py  the Year in Review, People, Characters and Teams tabs
  gui/weekreview.py  the Week in Review tab
  gui/reviewtable.py chart, table and Mylar buttons they share
  gui/savedview.py the Saved lists tab
  gui/blacklist.py the publisher blacklist window
  gui/datamgmt.py  the Data management tab (and its Weekly releases section)
  gui/indexbanner.py the "rebuild indexes" banner
  gui/theme.py     light/dark switch, chart colors, table tooltips
  gui/auth.py      login page and the password check in front of every page
  config.py        cblstudio.toml, environment variables, saving the blacklist
  cli.py
docker/            the container's start script (Dockerfile and compose.yaml at the top)
unraid/            Unraid template (cbl-studio.xml) and its icon
.github/workflows/ builds and publishes the Docker image to ghcr.io
tests/             run with: uv run pytest
```

## How matching works

Rows with the same series name form a group, and each candidate volume gets a
score, capped at 100:

| Signal | Points |
|---|---|
| Name similarity (full marks for a learned match) | 30 |
| Learned match bonus (you or a verified list confirmed this volume) | 10 |
| The issue numbers exist in the volume | 25 |
| Start year matches (or fits the list's year range) | 15 |
| Cover dates inside the year range (half credit within a year of it); when the list states each issue's year (CBRO, Comics Back Issues), that year against the cover or store year instead. A volume whose issues all came out over a year from the stated ones gets no learned points | 15 |
| Preferred publisher | 5 |
| *Second pass, for groups still in doubt:* | |
| Same series name already matched this volume elsewhere in the list | 10 |
| Cover dates sit near the confident rows before and after in the reading order | 10 |

**Collected editions lose 20 points.** Marvel often collects a mini-series as a
one-issue volume with the same name (One World Under Doom (2026), whose only
issue is titled "TPB"). A volume counts as a collection when the requested
issues are titled like one ("TPB", "HC", "Omnibus", "Vol. 2"), or when it has one
issue, shares its name with a longer volume that has the requested issues, and
is dated up to two years after them. That date window keeps real one-shots such
as Fantastic Four Annual (2014) from being mistaken for a collection of the 1963
annual, and a relaunch with several issues (Fantastic Four 2025) is never flagged.

**Runs split across renamed volumes.** A reading-order page may write
"Captain America and Bucky #628-640" for what ComicVine files as five volumes:
...and Bucky #628, ...and Hawkeye #629-632, ...and Iron Man #633-635, ...and
Namor #635.1 and ...and Black Widow #636-640. When the best volume lacks some of
a group's issues, the matcher assigns them to other volumes that have them and
are related to the name (a learned match, the same name, or a name sharing all
but its last word, for names of three or more words), with cover dates inside
the year range. Each piece becomes its own group marked for review, so you
confirm each volume once. Issues no related volume has stay unmatched.

A group is **matched** at 85+ when every issue exists and the runner-up is at
least 5 points behind, **review** at 55+, otherwise **no match**. Two volumes
with the same name and start year that both have the issues (print vs. digital,
ComicVine duplicates) always go to review unless a learned match settles it.
If one name covers two volumes in the same list (Fantastic Four #29 and the
2025 relaunch's #1-3), each source line is scored separately. Books from an
uploaded CBL keep the volume and issue their ComicVine ids name.

`localcv.db` is only read, except that `cblstudio index` adds one index on
`cv_issue(volume_id)` (skip with `--no-issue-index`).
