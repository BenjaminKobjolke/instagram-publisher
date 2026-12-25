# Instagram Publisher

Command line tool that posts images and videos to Instagram, as stories or to the feed, and records their views, likes
and replies in a local SQLite file. The sibling tool for WhatsApp status is
[WhatsApp Publisher](https://github.com/BenjaminKobjolke/whatsapp-publisher).

> [!WARNING]
> This tool uses Instagram's private API through [aiograpi](https://pypi.org/project/aiograpi/), which Instagram's
> terms do not allow. Instagram can ask for confirmation, restrict or ban the account. Use it at your own risk and
> keep the poll interval of 15 minutes.

## Requirements

- Windows with [uv](https://docs.astral.sh/uv/) and Python 3.11 or 3.12
- An Instagram account
- For videos: [ffmpeg](https://ffmpeg.org/) with `ffprobe`, both on the `PATH`

Python packages: `aiograpi`, `pydantic`.

## Setup

1. Run `install.bat`.
2. Copy `.env.example` to `.env` and fill it in:

   | Variable | Meaning |
   |---|---|
   | `DB_PATH` | SQLite file for posts and statistics. It is created when it is missing. |
   | `IG_USERNAME` | Your Instagram user name |
   | `IG_PASSWORD` | Your Instagram password. Put one with special characters such as `$` or `#` in single quotes. |
   | `SESSION_PATH` | File that keeps the login session. **It is a login secret like the password: never share or commit it.** Choose another file when you change `IG_USERNAME`. |
   | `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` or `ERROR`. Optional, the default is `INFO`. |

   Every command needs all variables except `LOG_LEVEL`. Relative paths depend on the folder you start the tool from,
   so use absolute ones to start it from anywhere.
3. Run `start.bat login`. With two-factor authentication, run `start.bat login --code <code>`.

## Usage

```bat
start.bat login
start.bat publish "D:\path\to\media" --dry-run
start.bat publish "D:\path\to\media"
start.bat publish "D:\path\to\media\beach.jpg" --as post --caption "At the beach"
start.bat sync
start.bat listen
start.bat stats
```

| Command | What it does |
|---|---|
| `login` | Logs in, saves the session and prints `logged in as <name>`. `--code <code>` passes a two-factor code. If Instagram sends a code by SMS or email, the command asks for it. No other command ever prompts. |
| `publish <path>` | Posts a single jpg, jpeg, png or mp4 file, or all of them in a folder one after another, in filename order. Without options they become stories. `--as post` posts to the feed instead, where videos become Reels. `--caption <text>` sets the text of feed posts. `--dry-run` only lists the files and does not contact Instagram. |
| `sync` | Updates the views, likes and replies of stories from the last 24 hours and feed posts from the last 30 days once. |
| `listen` | Repeats `sync` every 15 minutes until you press Ctrl-C. |
| `stats` | Prints the latest recorded views, likes and replies per post, oldest first, without contacting Instagram. |

**Run `sync` or `listen` while a story is live.** The numbers of a story are only read during its first 24 hours.

If posting fails, `publish` stops. Check in Instagram whether the last file went online, and if it did, move it out
of the folder. Then run the same command again: files that were recorded and are still live are skipped.

In `stats`, `- views` means that Instagram provides no views, as for photos in the feed, and `not synced yet` means that
nothing was read so far. Emoji-only replies to stories are shown, other replies are only counted.

Details: [docs/PUBLISHING.md](docs/PUBLISHING.md).

## Captions

Only feed posts have a caption. A UTF-8 text file with the same name next to a file, such as `beach.txt` for
`beach.jpg`, replaces the text of `--caption`. `--caption` without `--as post` is an error.

## Limits

- A file can have at most 100 MB. Larger videos are shrunk automatically, larger images are rejected. The original stays
  unchanged.
- A story video can last at most 60 seconds, a feed video at most 15 minutes. Longer ones are rejected, not split.
- A caption can have at most 2200 characters.
- If one file cannot be posted, `publish` names it and posts nothing.
- A file is not posted twice the same way while it counts as live: 24 hours for a story, 30 days for a feed post.
- Feed posts are updated only while they are among the 30 newest posts of the account.
- Story replies are searched only in the 20 newest chats and the 20 newest message requests.

The size and the two durations are assumed and not yet confirmed by a real upload.

Exit codes: 0 success, 1 failure, 2 invalid arguments, 130 interrupted. Ctrl-C is the normal end of `listen`, which then
exits with 0.

## Development

```bat
tools\run_tests.bat
tools\run_integration_tests.bat
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
```

The tests never contact Instagram.

## License

[MIT](LICENSE)
