# Configuration and Scheduling

Where the settings come from, and how to run the tool from a scheduler. For the meaning of each variable, see
[README.md](../README.md#setup).

## Where settings come from

Every command reads its settings from two places:

1. Environment variables that are already set. They win, even when they are empty.
2. `.env` in the project folder. It fills in the rest.

The tool finds `.env` from any working directory, so these do the same in the project folder:

```bat
start.bat stats --offline
uv run instagram-publisher stats --offline
```

A missing `.env` is not an error in itself. The tool then reports the first required variable that is not set.

`stats` logs in to refresh the follower count and live media. It submits once when both
`IGP_STATISTICS_API_URL` and `IGP_STATISTICS_API_KEY` are set. Leave both empty for local collection.
`stats --offline` still loads the settings but only reads saved results for the account that confirmed
`IG_USERNAME`. Use it while `listen` is running to avoid an extra refresh and submission.

- **Relative paths** in `DB_PATH` and `SESSION_PATH` depend on the folder you start the tool from, not on the location of
  `.env`. Use absolute paths to start it from another folder. Otherwise it creates a second, empty database there.
- **Special characters:** `$` and `${…}` in a value are kept as they are and never replaced by other variables. Put a
  password with `$` or `#` in single quotes.
- **Changes** in `.env` take effect at the next start. Restart `listen` after a change.

## Running from a scheduler

Run `sync` at the interval you want. It reads the numbers once and submits them if statistics-api is configured.

| Setting | Value |
|---|---|
| Working directory | The project folder |
| Command | `uv run instagram-publisher sync` |

- Run `start.bat login` once first. `login` is the only command that may ask for input.
- Use either a scheduled `sync` or `listen`, not both. They read and submit the same numbers.
- Exit code 0 means success and 1 means failure, including a failed follower reading or partial media update.
- The numbers of a story are only read during its first 24 hours, so run `sync` several times a day.

## Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| `DB_PATH is not set`, or the same for another variable | It is missing or empty in `.env`, `.env` is not in the project folder, or an empty environment variable hides it |
| `stats --offline` says the name has not been confirmed | Check `IG_USERNAME` and `DB_PATH`, then run `start.bat login`. Use an absolute database path. |
| `failed to remove file … instagram-publisher.exe` from uv | uv wants to reinstall the project, for example after a change in `pyproject.toml`, while `listen` is running. Stop `listen` and run the command again. |

## Code

`settings.py` holds the path of `.env` (`ENV_FILE`) and checks the values. `main()` in `cli.py` loads the file with
`python-dotenv` before every command.

The tests must never see the real `.env`, because it holds the real account and API key. The fixture `env_file` in
`tests/conftest.py` therefore points `ENV_FILE` to a temporary folder for every test.
