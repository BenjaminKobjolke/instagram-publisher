# Statistics API Submission

How views, likes and replies get from this tool into the statistics dashboard. For setup, see the
[README](../README.md#statistics-api-optional). For how they are recorded, see
[PUBLISHING.md](PUBLISHING.md#what-the-numbers-mean).

First real submit: not done yet.

## Data flow

| Step | Project | What happens |
|---|---|---|
| 1 | `instagram-publisher` | Reads the SQLite file and sends one run |
| 2 | `statistics-api` | Checks the supplier key, stores posts and days |
| 3 | `statistics-dashboard` | Shows them at `/instagram/<supplier id>` |

The request and response shapes live in `statistics-contract`. Here it is the submodule `contract/`, used by the tests
only. One supplier (type `instagram`, one key) stands for one Instagram account. After a rename the account keeps its
supplier and key, so its history in the dashboard continues.

On the live system, release a dashboard that knows the type `instagram` before you create the first supplier of that
type.

## When data is sent

| Command | Sends |
|---|---|
| `submit` | Once, without contacting Instagram. Exit code 1 when it fails or when the settings are missing |
| `sync` | Once, after it has updated the local figures. Exit code 1 when an update or the submission fails; figures that were read stay saved |
| `listen` | After its first round, then every hour. A failure is logged as a warning and recording continues |

No other command sends anything. There is no retry: the API updates existing rows, so the next run repairs a failed one.
When both settings are empty, `sync` only updates the local figures and `listen` logs once that nothing will be
submitted. When only one is set, every command stops with an error.

`sync` and `listen` also report failures, which the dashboard shows until the next stored run:

- When some stories or posts could not be updated, the report follows the submission, because a stored run clears it.
- When `sync` cannot read anything, for example because the login failed, it sends only the report and no figures.
  `listen` still submits the figures it has.

`submit` does not log in. It uses the account that last confirmed the name in `IG_USERNAME`, so run `start.bat login` once
after a rename. While the database has old posts that are not linked to an account, no figures are sent, because the sums
could be incomplete. `sync` and `listen` report that as a failure. See [PUBLISHING.md](PUBLISHING.md#accounts-and-renames).

The API accepts 60 submissions per hour per network address, shared with all other supplier tools.

## What is sent

`POST /api/v1/instagram/runs` with the header `X-Supplier-Key`:

| Field | Content |
|---|---|
| `fetched_at` | Time of the run, UTC |
| `posts` | `media_id`, `kind` (`story`, `post` or `repost`), `file_name`, `file_path`, `posted_at`, `views`, `likes`, `replies` |
| `daily` | `date`, `views`, `likes`, `replies` |

- A run covers the last 30 UTC days, today included, and only the account in `IG_USERNAME`. Posts from before a rename are
  included. Neither the name nor the number of the account is sent.
- `posts` holds the posts published in these days, with their latest totals. A post that was never synced is left out.
- `posts` also holds the reposts of these days, without a sync. They only show what was shared and when: `file_name` is
  the short code, `file_path` the link of the original, `views` is null, and `likes` and `replies` are 0, which means not
  measured. They do not count in `daily`. After `repost --again` only the latest time is sent.
- The `media_id` of a repost is `repost:<short code>`, because the tool does not store Instagram's number of it. Do not
  change this format: the API would store every repost a second time.
- Posts shared with `repost --as story` are not sent.
- `views` is null for photos in the feed, because Instagram provides none. In `daily` they count as 0 views.
- `daily` holds what was gained on each day over all posts. A figure counts on the UTC day this tool first saw it, which
  can be later than the day it happened when neither `sync` nor `listen` was running.
- Days without gains are sent as zeros, from the first post on. This lets a withdrawn like lower a day that was already
  sent. With reposts only, `daily` is empty.
- A gain is what exceeds the highest value of any earlier day, for each post and for views, likes and replies
  separately. Totals of 100, 0, 100 and 105 give gains of 100, 0, 0 and 5. A like that is withdrawn and given again on a
  later day does not count again. For the limits of this rule, see
  [PUBLISHING.md](PUBLISHING.md#why-the-numbers-are-totals-per-day).
- The totals in `posts` are always the latest reading, so they can fall.
- Each run calculates its 30 days again from the local database. Days before that are not sent again and keep the figures
  they had.
- **`file_path` is the complete local path. Everyone who may see the supplier in the dashboard can read it.**
- Reply texts, captions, viewers, senders and the Instagram login are never sent.

## Troubleshooting

| Message | Cause and fix |
|---|---|
| `IGP_STATISTICS_API_URL and IGP_STATISTICS_API_KEY are not set` | Fill in both in `.env` |
| `Nothing submitted: The database has posts that are not linked to an account yet` | Link every listed name, see [PUBLISHING.md](PUBLISHING.md#accounts-and-renames) |
| `Nothing submitted: IG_USERNAME '…' has not been confirmed yet` | Run `start.bat login` once |
| `Statistics API rejected the run (401)` | The key is wrong. Create a new one with `tools\rotate_supplier_key.bat <supplier id>` in `statistics-api` |
| `Statistics API rejected the run (403)` | The key belongs to another supplier type |
| `Statistics API rejected the run (404)` | The URL is wrong, or this statistics-api does not have the Instagram endpoints yet |
| `Statistics API rejected the run (422)` | Tool and API disagree on the format. The message names the fields. `Must be one of: post, story` means that this statistics-api does not know reposts yet: update it |
| `Statistics API rejected the run (429)` | Too many submissions in this hour. The next run sends the data |
| `Statistics API rejected the run (500)` or `(503)` | A failure in the API. The next run sends the data |
| `Statistics API unreachable` | The URL is wrong or the server is down |

New values in `.env` take effect after a restart of `listen`.

## Changing the format

Change `statistics-contract` first, then the API and the dashboard, then this tool. Afterwards update the submodule and
commit it:

```bat
git submodule update --remote contract
```

`tests/contract/test_contract.py` checks a generated run against the contract.

## Code

In `src/instagram_publisher/`: `submitter.py` (builds and sends the run), `collector.py` (hourly submit), `cli.py`
(`submit` and the submit after `sync`), `store.py` (`stats`, `daily_counts`, `reposts`),
`account_history.py` (which account a name belongs to), `models.py` (`InstagramRun`), `settings.py` (settings). Sending itself is in
`statistics-api-supplier-library`.
