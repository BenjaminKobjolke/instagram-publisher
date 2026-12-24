# Instagram Publisher

A local command line tool for viewing recorded Instagram story and post statistics. This
intermediate version provides the `stats` command; login, publication, and collection arrive in
later tickets.

## Setup

Install Python 3.11 or 3.12 and [uv](https://docs.astral.sh/uv/), then run `install.bat`. Copy
`.env.example` to `.env` and set:

- `DB_PATH` to a new local SQLite database path. The old WhatsApp database schema is not migrated;
  use a fresh path.
- `LOG_LEVEL` to `DEBUG`, `INFO`, `WARNING`, or `ERROR` (defaults to `INFO`).

## Usage

Run `start.bat stats` to show posts oldest first. Each row displays the local posting time, kind,
file name, and latest recorded cumulative views, likes, and replies. A `-` view count means
Instagram did not provide views; `0` is a known zero; `not synced yet` means no totals were
collected. Story rows may include stored emoji-only replies. Private text replies are counted but
never printed.

The command exits with 0 on success, 1 for a configuration or database error, 2 for invalid
arguments, and 130 when interrupted.
