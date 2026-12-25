# Instagram Publisher

A command line tool that logs in to Instagram, publishes images and videos as stories or feed posts,
and shows locally recorded statistics. This intermediate version provides the `login`, `publish` and
`stats` commands; collection arrives in later tickets.

## Setup

Install Python 3.11 or 3.12 and [uv](https://docs.astral.sh/uv/), then run `install.bat`. Videos
also need `ffmpeg` and `ffprobe` on the `PATH`. Copy `.env.example` to `.env` and set:

- `DB_PATH` to a new local SQLite database path. The old WhatsApp database schema is not migrated;
  use a fresh path.
- `IG_USERNAME` and `IG_PASSWORD` to your Instagram login. Put a password with special characters
  such as `$` or `#` in single quotes.
- `SESSION_PATH` to the file that keeps the login session, as an absolute path. It is a login secret
  like the password: never share or commit it. When you change `IG_USERNAME`, choose another file.
- `LOG_LEVEL` to `DEBUG`, `INFO`, `WARNING`, or `ERROR` (defaults to `INFO`).

All values except `LOG_LEVEL` are required by every command.

## Usage

Run `start.bat login` to log in to Instagram, or `start.bat login --code <code>` with two-factor
authentication. It prints `logged in as <user name>` and saves the session, so that Instagram sees
the same device next time. When Instagram sends a confirmation code by SMS or email, the command
asks for it; no other command ever prompts.

Run `start.bat publish <path>` to post one image or video, or all files of a folder in filename
order, as stories. Add `--dry-run` first to see what would be posted without contacting Instagram.

- `--as post` posts to the feed instead; videos become Reels.
- `--caption <text>` sets the caption of feed posts. A UTF-8 text file with the same name next to a
  file, such as `beach.txt` for `beach.jpg`, replaces it.
- Files that were already posted the same way are skipped. Videos above 100 MB are shrunk first.
- One unusable file rejects the whole run before anything is posted.

If a run stops at a file, check Instagram before the next run: the file may be online anyway.

Run `start.bat stats` to show posts oldest first. Each row displays the local posting time, kind,
file name, and latest recorded cumulative views, likes, and replies. A `-` view count means
Instagram did not provide views; `0` is a known zero; `not synced yet` means no totals were
collected. Story rows may include stored emoji-only replies. Private text replies are counted but
never printed.

Each command exits with 0 on success, 1 for a configuration, database or Instagram error, 2 for
invalid arguments, and 130 when interrupted.
