# Instagram Publisher

Command line tool that posts images and videos to Instagram, as stories, Reels, photos or carousels, and records follower totals,
views, likes, replies and available feed post insights in a local SQLite file. It can also share existing posts,
download photos, videos and captions from your saved collections, and submit the recorded numbers to statistics-api,
which feeds the statistics dashboard.
The sibling tool for WhatsApp status is [WhatsApp Publisher](https://github.com/BenjaminKobjolke/whatsapp-publisher).

> [!WARNING]
> This tool uses Instagram's private API through [aiograpi](https://pypi.org/project/aiograpi/), which Instagram's
> terms do not allow. Instagram can ask for confirmation, restrict or ban the account. Use it at your own risk and
> keep the poll interval of 15 minutes.

## Requirements

- Windows with [uv](https://docs.astral.sh/uv/) and Python 3.11 or 3.12
- An Instagram account
- For videos: [ffmpeg](https://ffmpeg.org/) with `ffprobe`, both on the `PATH`
- [`publisher-library`](../publisher-library/README.md), checked out next to this repository at `../publisher-library`
- The private `statistics-api-supplier-library`, checked out at `../../Intern/statistics-api-supplier-library` relative
  to this repository. Without access to it, the tool cannot be installed.

Python packages: `aiograpi`, `pydantic`, `python-dotenv`.

## Setup

1. Run `install.bat`.
2. Copy `.env.example` to `.env` and fill it in:

   | Variable | Meaning |
   |---|---|
   | `DB_PATH` | SQLite file for posts and statistics. Commands that use it create it when it is missing. |
   | `IG_USERNAME` | Your current Instagram user name, not the email address or phone number |
   | `IG_PASSWORD` | Your Instagram password. Put one with special characters such as `$` or `#` in single quotes. |
   | `SESSION_PATH` | File that keeps the login session. **It is a login secret like the password: never share or commit it.** Each account needs its own file. |
   | `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. Optional, the default is `INFO`. |

   See [Statistics API](#statistics-api-optional) for the optional submission settings.
   Relative paths depend on the folder you start the tool from, so use absolute ones
   to start it from anywhere.
   The tool reads `.env` from the project folder itself, so `uv run instagram-publisher <command>` works as well as
   `start.bat`, for example in a scheduler. A variable that is already set in the environment wins over `.env`.
   Details: [docs/CONFIGURATION.md](docs/CONFIGURATION.md).
3. Run `start.bat login`. With two-factor authentication, run `start.bat login --code <code>`.

**Another account:** change `IG_USERNAME`, `IG_PASSWORD` and `SESSION_PATH`. If the saved session belongs to another
account than `IG_USERNAME`, `login`, `publish`, `sync-collections` and `sync` stop with an error that names
the session file and leave it unchanged. `listen` logs that error every round and reads nothing.

**Renamed account:** update `IG_USERNAME` and run `start.bat login` once. Keep `SESSION_PATH`, the saved session stays
valid. Earlier posts stay with the account, because the tool stores Instagram's permanent account number with each post.

**Database from an earlier version:** its posts have only a name and no account number. Link them once, see
[below](#linking-old-posts).

## Usage

```bat
start.bat login
start.bat link-history --from OLD_NAME
start.bat publish "D:\path\to\media" --as story --dry-run
start.bat publish "D:\path\to\media" --as story
start.bat publish "D:\path\to\media\surfing.mp4" --as reel --caption "At the beach"
start.bat publish "D:\path\to\media\surfing.mp4" --as reel --ai-label
start.bat publish "D:\path\to\media\beach.jpg" --as photo --caption "At the beach"
start.bat publish "D:\path\to\holiday photos" --as carousel --caption "At the beach"
start.bat publish "https://www.instagram.com/reel/DhHpkwuNMXD/" --as repost --dry-run
start.bat publish "https://www.instagram.com/reel/DhHpkwuNMXD/" --as repost
start.bat publish "https://www.instagram.com/reel/DhHpkwuNMXD/" --as story
start.bat publish "D:\path\to\media\Video by jamesclear [DhHpkwuNMXD].mp4" --as repost
start.bat sync-collections "D:\path\to\saved collections"
start.bat sync
start.bat listen
start.bat stats
start.bat stats --offline
start.bat submit
```

| Command | What it does |
|---|---|
| `login` | Logs in, saves the session and the account number, and prints `logged in as <name>`. `--code <code>` passes a two-factor code. If Instagram sends a code by SMS or email, the command asks for it. No other command ever prompts. |
| `link-history --from OLD_NAME` | Shows which old posts would be linked to the account in `IG_USERNAME`. `--apply` links them. Does not contact Instagram. |
| `publish <source> --as <type>` | Posts a single jpg, jpeg, png or mp4 file, or all of them in a folder one after another, in filename order. Can also share an existing post. `--as` is required, see [Types](#types). `--caption <text>` sets the text of Reels, photos and carousels. `--ai-label` marks Reels as AI-generated, see [AI label](#ai-label). Stops if a file was already posted the same way earlier, or if this tool already shared the post the same way; `--again` does it anyway. `--dry-run` only checks the source and does not contact Instagram. |
| `sync-collections <path> [--limit N]` | Downloads photos, videos and captions from one saved collection per run. It attempts up to five missing posts by default and prints each saved media file followed by the collection's totals. |
| `sync` | Reads the follower total, even without posts. Updates views, likes and replies for stories from the last 24 hours and feed posts from the last 30 days, also for those made in the Instagram app. Tries to read available insights for up to two eligible feed posts. Submits once if configured. |
| `listen` | Updates the same numbers every 15 minutes until you press Ctrl-C. Submits to statistics-api every hour if configured. |
| `stats` | Runs the same refresh and optional submission as `sync`, then shows followers and posts for `IG_USERNAME`, oldest post first. |
| `stats --offline` | Shows the saved report for the confirmed account without contacting Instagram or statistics-api. |
| `submit` | Sends 30 UTC days of saved follower totals, engagement, posts and reposts from SQLite without contacting Instagram. |

### Types

| `--as` | Source | Result |
|---|---|---|
| `reel` | Video, or folder of videos | One Reel per video |
| `photo` | Image, or folder of images | One photo in the feed per image |
| `carousel` | Folder with 2 to 20 images | One post in the feed with all images, in filename order |
| `story` | Image, video, or folder of both | One story per file |
| `story` | Link to a post or Reel | Shows that post in your story, with its author credited |
| `repost` | Link to a post or Reel, or a file from `sync-collections` or yt-dlp | Reposts the original, like with the Repost button in the app. A file identifies it by the ID in brackets at the end of its name. |

If a file does not match the type, such as an image with `--as reel`, `publish` names all such files and posts nothing.

**A downloaded file with `--as story` is uploaded as your own story.** To share the original with its author credited, pass the link.

`Last updated` shows the local time of the last successful follower reading. A failed refresh or submission
leaves saved data available. Online `stats` warns, shows the available report and exits with code 1.
If the name is unconfirmed, run `start.bat login` once before using `stats --offline`.

**Run `sync` or `listen` while a story is live.** The numbers of a story are only read during its first 24 hours.

If posting fails, `publish` stops. Check in Instagram whether the last file went online, and if it did, move it out
of the folder. Then run the same command again: files that were recorded and are still live are skipped.

**Files that were posted before:** `publish` recognizes a file by its content, so renaming, moving or copying it makes no
difference. While the earlier post counts as live, the file is skipped: 24 hours for a story, 30 days for a feed post. After
that, `publish` names the file with the date of the earlier post and posts nothing. Add `--again` to post it once more, or
use `--dry-run` to check first. Stories and feed posts are compared separately.

**Delete everything from the `?` on before you pass a link to `publish`.** Windows cuts the command at an `&` in the link,
even in quotes, and runs the rest as another command. The post would be shared, but the command would look failed.

If sharing fails, check in Instagram whether the post was shared before you run `publish` again. Reposts do not appear
in `stats`. The dashboard shows what was reposted and when, but no views, likes or replies. A post that was shared in your
story appears as a story once `sync` or `listen` finds it.

**Posts made in the Instagram app** are found by `sync`, `listen` and online `stats`: stories while they are live, Reels,
photos and carousels while they are among the 30 newest posts and at most 30 days old. They are listed with the start of
their caption and their short code, such as `Sunset at the beach [DhHpkwuNMXD]`, or as `App story (photo) [DhHpkwuNMXD]`
without a caption. See [Posts made in the app](docs/PUBLISHING.md#posts-made-in-the-app).

In `stats`, `- views` means that Instagram provides no views, as for photos in the feed, and `not synced yet` means that
nothing was read so far. Emoji-only replies to stories are shown, other replies are only counted.

On a professional Instagram account, both forms of `stats` can show the latest saved feed post insights with their
original UTC observation time. Measured zeros are shown and unavailable figures are omitted.
See the [request limits and supported measurements](docs/PUBLISHING.md#feed-post-insights).

Details: [docs/PUBLISHING.md](docs/PUBLISHING.md).

## Downloading saved collections

Collections without a local folder go first, then the collection whose folder was modified longest ago. Use
`--limit N` to change the five-post limit. The summary looks like `Recipes: 5 posts downloaded, 0 failed, limit reached`.

Each run lists the account's collections, then reads the selected collection's posts page by page until it has
attempted enough missing posts. When every post is already saved locally, it still reads every page of that
collection. A collection with 300 missing posts needs at least 60 turns at the default limit. You can use a
scheduler to repeat the command with the same destination. A high `--limit` or very frequent runs can make
enough requests that Instagram flags the account as automated.

See the [publishing guide](docs/PUBLISHING.md#downloading-saved-collections) for file names, output and exit codes.

## Linking old posts

Needed once, and only if your database is from a version that did not store the account number. Until then, `publish`
(also with `--dry-run`), `sync`, online `stats`, `listen` and `submit` stop with an error that lists the names to link, or log
it. This keeps the tool from posting files twice.

1. Set `IG_USERNAME` to the current name of the account and run `start.bat login`.
2. Run `start.bat link-history --from OLD_NAME`, with the name from the error. It can be the same as the current one.
3. Check the account and the number of posts it shows, then run the same command with `--apply`. **This cannot be
   undone.**
4. Repeat this for every name in the error. For posts of another account, first change `IG_USERNAME`, `IG_PASSWORD` and
   `SESSION_PATH` to that account.

Details: [docs/PUBLISHING.md](docs/PUBLISHING.md#accounts-and-renames).

## Captions

Only Reels, photos and carousels have a caption. A UTF-8 text file with the same name next to a file replaces the text of
`--caption`: for `beach.jpg` that is `beach.instagram.txt`, or `beach.txt` if there is none. WhatsApp Publisher reads
`beach.whatsapp.txt`, so each platform can have its own text. A carousel uses the text file of its first image.
`--caption` with `--as story` or `--as repost` is an error.

## AI label

`--ai-label` turns on Instagram's AI label for each Reel of the command. It does not change the label setting of the
account. With any other type it is an error, and nothing is posted. `--dry-run` shows `(AI label)` behind each file.

After each upload the tool reads the Reel back, because Instagram can ignore the label without an error. Exit codes of
`publish`:

| Code | Meaning |
|---|---|
| 0 | Everything was posted or skipped. With `--ai-label`, Instagram confirmed the label of every Reel posted in this run. |
| 1 | Failed. The file named after `Stopped at` may be online anyway. |
| 2 | Wrong arguments, nothing was posted |
| 3 | **The Reel is online**, but without the label, or the label could not be checked. The error names the file and the media ID. |

After code 3, set the label in the Instagram app. Do not post the Reel again: it is recorded, and the same command skips
it and continues with the remaining files. A skipped Reel is not checked again.

No real upload of this tool has confirmed the label yet. Check the first one in the Instagram app.

## Statistics API (optional)

1. In the `statistics-api` checkout, create a supplier. The key is printed once:
   `tools\create_supplier.bat instagram "<name>" --all`. Use `--users=<xida user id>` instead of `--all` to limit who
   sees it.
2. Enter both values in `.env`, run `start.bat submit` and restart `listen`:

| Variable | Meaning |
|---|---|
| `IGP_STATISTICS_API_URL` | Base URL of statistics-api, for example `http://localhost/statistics-api` |
| `IGP_STATISTICS_API_KEY` | Supplier key of type `instagram`. Never commit it. |
| `IGP_SUBMIT_POST_INSIGHTS` | Optional. Defaults to `0`. Set to `1` for the intended supplier only after the [Statistics API rollout](docs/STATISTICS_API.md#enable-or-disable-insight-sharing). |

Leave both empty to switch submitting off. Use one supplier per Instagram account and keep its key after a rename.

Sent per post: media ID, story or post, file name, **complete local file path**, posting time, views, likes and number
of replies. Everyone who may see the supplier in the dashboard can read the path. Reply texts and viewers are never sent.
For posts made in the Instagram app, the start of the caption and the link are sent instead of the file name and path.
Sent per repost: short code and link of the original post, and the time it was shared.

The API must support `daily[].followers` before you enable submissions. Only the aggregate follower count is shared.
Set `IGP_SUBMIT_POST_INSIGHTS=0` and restart `listen` to stop sharing new feed post insight readings while keeping local
collection and display.
While `listen` cannot read from Instagram, it reports that to statistics-api once per hour. `sync` and `stats` report a failure
once. The dashboard shows it until the tool submits again without a failure.

Details: [docs/STATISTICS_API.md](docs/STATISTICS_API.md).

## Limits

- A file can have at most 100 MB. Larger videos are shrunk automatically, larger images are rejected. The original stays
  unchanged.
- A story video can last at most 60 seconds, a Reel at most 15 minutes. Longer ones are rejected, not split.
- A carousel can have 2 to 20 images and no videos.
- A caption can have at most 2200 characters.
- If one file cannot be posted, `publish` names it and posts nothing.
- A file that was exported or compressed again counts as new. `publish` also does not recognize a file that was posted in
  the app.
- Tracking reposts made in the app does not work. They are missing in `stats` and in the dashboard, see
  [Reposts made in the app](docs/PUBLISHING.md#reposts-made-in-the-app).
- Feed posts are updated only while they are among the 30 newest posts of the account.
- Story replies are searched only in the 20 newest chats and the 20 newest message requests.

The file size, the two durations and the 20 images are assumed and not yet confirmed by a real upload.

Exit codes: 0 success, 1 failure, 2 invalid arguments, 130 interrupted. Ctrl-C is the normal end of `listen`, which then
exits with 0.

## Development

```bat
git submodule update --init   :: contract/, test input only
tools\run_tests.bat
tools\run_integration_tests.bat
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
```

The tests never contact Instagram or a real statistics-api.

Ruff's C901 rule caps the cyclomatic complexity of production Python functions at 10.
Files under `tests/` are exempt from C901 and still receive the other lint checks.
Tickets Watcher runs `uv run ruff check .` as a code-quality gate across the checkout.
The changed-files analyzer also includes C901 in its reports.

## License

[MIT](LICENSE)
