# Statistics API Submission

How follower totals, views, likes, replies and optional feed post insights get into the statistics dashboard. For setup, see the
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

Deploy support for `InstagramDay.followers` in statistics-api before enabling this publisher's submissions.
Older servers reject the new field with HTTP 422. Update the dashboard to display follower history.

## When data is sent

| Command | Sends |
|---|---|
| `submit` | Once, without contacting Instagram. Exit code 1 when it fails or when the settings are missing |
| `sync`, `stats` | Once after refreshing local figures. Both exit with code 1 if collection or submission fails. `stats` also displays the saved account report. |
| `stats --offline` | Never. Reads only the confirmed account's local figures. |
| `listen` | After its first round, then every hour. A failure is logged as a warning and recording continues |

No other command sends anything. There is no retry: the API updates existing rows, so the next run repairs a failed one.
When both settings are empty, `sync` and `stats` only update local figures and `listen` logs once that nothing will be
submitted. When only one is set, every command stops with an error.

`sync`, `stats` and `listen` also report failures, which the dashboard shows until the next stored run.

- A failed follower read leaves existing readings intact and does not stop media collection or submission.
  The error report distinguishes it from failed media and follows the submission because a stored run clears errors.
- A failed optional insight read leaves the last dated reading available and ordinary collection and submission continue.
- When login fails, only the error report is sent. `listen` continues collecting every 15 minutes and checks
  for submission every hour. A rejected submission leaves the local readings available for the next run.

`submit` does not log in. It uses the account that last confirmed the name in `IG_USERNAME`, so run `start.bat login` once
after a rename. While the database has old posts that are not linked to an account, no figures are sent, because the sums
could be incomplete. The refresh commands report that as a failure. See [PUBLISHING.md](PUBLISHING.md#accounts-and-renames).

The API accepts 60 submissions per hour per network address, shared with all other supplier tools.

## What is sent

`POST /api/v1/instagram/runs` with the header `X-Supplier-Key`:

| Field | Content |
|---|---|
| `fetched_at` | UTC time when Publisher builds this run |
| `posts` | `media_id`, `kind` (`story`, `post` or `repost`), `file_name`, `file_path`, `posted_at`, `views`, `likes`, `replies`, and optional `insights` on feed posts |
| `daily` | `date`, `views`, `likes`, `replies`, `followers` |

- A run covers the last 30 UTC days, today included, and only the account in `IG_USERNAME`. Posts from before a rename are
  included. Neither the name nor the number of the account is sent.
- `posts` holds the posts of these days, with their latest totals. A post that was never synced is left out.
- Posts made in the Instagram app are included, see [PUBLISHING.md](PUBLISHING.md#posts-made-in-the-app). `file_name` is the
  start of the caption with the short code, such as `Sunset at the beach [DhHpkwuNMXD]`, and `file_path` is the link.
- `posts` also holds the reposts of these days that were made with `publish --as repost`, without a sync. They only show what
  was shared and when: `file_name` is the short code, `file_path` the link of the original, `views` is null, and `likes` and
  `replies` are 0, which means not measured. They do not count in `daily`. After `publish --as repost --again` only the
  latest time is sent.
- **Reposts made in the app are not sent**, see [PUBLISHING.md](PUBLISHING.md#reposts-made-in-the-app).
- The `media_id` of a repost is `repost:<short code>`, because the tool does not store Instagram's number of it. Do not
  change this format: the API would store every repost a second time.
- Posts shared with `publish <link> --as story` are sent as stories once `sync` has found them.
- `kind` is `post` for Reels, photos and carousels. For a carousel, `file_name` and `file_path` are those of the folder.
- `views` is null for photos in the feed, because Instagram provides none. In `daily` they count as 0 views.
- `followers` is the latest successful total on that UTC day. It can decrease or be zero. A missing or null
  value means no measurement and preserves any count already stored by the API. Only the aggregate is sent.
- `daily` starts with the first published file or the first reading in the window, whichever comes first. The age of a post
  from the app does not count, because nobody read the numbers before it was found.
  Even with no posts, a follower measurement starts a series. Missing readings stay null through today.
- Views, likes and replies are gains over all posts, counted on the UTC day the tool first saw them.
  Days without gains are sent as zeros so a withdrawn like can lower a day that was already sent.
- The first reading of a post from the app is a gain only on the UTC day of the post. Later it is only the starting point.
- A gain is what exceeds the highest value of any earlier day, for each post and for views, likes and replies
  separately. Totals of 100, 0, 100 and 105 give gains of 100, 0, 0 and 5. A like that is withdrawn and given again on a
  later day does not count again. For the limits of this rule, see
  [PUBLISHING.md](PUBLISHING.md#why-the-numbers-are-totals-per-day).
- The totals in `posts` are always the latest reading, so they can fall.
- Each run calculates its 30 days again from the local database. Days before that are not sent again and keep the figures
  they had.
- **`file_path` is the complete local path. Everyone who may see the supplier in the dashboard can read it.**
- **Of a post from the app, the first 40 characters of the caption are sent.** Other captions, reply texts, viewers, senders
  and the Instagram login are never sent.

For example, this account has no posts and missed one day of readings.

```json
{
  "fetched_at": "2026-12-28T13:32:00Z",
  "posts": [],
  "daily": [
    {"date": "2026-12-26", "views": 0, "likes": 0, "replies": 0, "followers": 1286},
    {"date": "2026-12-27", "views": 0, "likes": 0, "replies": 0, "followers": null},
    {"date": "2026-12-28", "views": 0, "likes": 0, "replies": 0, "followers": 1284}
  ]
}
```

Success returns HTTP 201 with `{"stored":true}`. The dashboard reads the same daily fields from
`GET /api/v1/instagram/{supplierId}/overview?days=3`.

### Feed post insight readings

When sharing is enabled, an eligible feed post, also one from the app, can include its latest saved `insights` object. The same account and
post date window still apply. The object contains `observed_at`, the original UTC response time with a trailing `Z`,
and at least one of `reach`, `saves`, `shares`, `profile_visits`, `follows`, `reposts` and `average_watch_time_ms`.
Each figure is a non-negative integer. An earlier insight reading can be sent in a later run with a newer `fetched_at`.

For example, `{"observed_at":"2026-12-27T13:32:00Z","saves":4,"follows":0}` records four saves and zero follows.
The share count is unavailable. The object contains aggregate figures only. See the [collection rules and privacy
limits](PUBLISHING.md#feed-post-insights).

The API applies the run freshness rule first. For an eligible run, a strictly newer insight observation replaces the
whole saved reading for that supplier and media ID. Omitted, older or equal readings preserve it. Insight readings
are separate from the views, likes and replies in `posts` and from all daily figures.

### Enable or disable insight sharing

1. Keep sharing off while deploying Statistics API support from #22182, commit
   `5ae80066ddaa20f87a6fb7135247e9e1242abc25` or a newer revision containing it. Let normal database initialization
   synchronize the schema, then confirm that `instagram_posts.insights_json` exists and is nullable in production.
2. With the intended Instagram account and its supplier configured, run `start.bat stats` and compare the dated local
   reading for a recent tracked Reel with the available figures in Instagram.
3. Set `IGP_SUBMIT_POST_INSIGHTS=1` in Publisher's `.env`, run `start.bat submit` and restart any running `listen`.
   Check that the authorized post list returns the figures and the original observation time. After deploying the dashboard
   update from #22183, the same values appear under **Stories and posts**.

`IGP_SUBMIT_POST_INSIGHTS` accepts `0` and `1` and defaults to `0` when absent. Set it back to `0` and restart `listen`
to stop sending insight readings. Local collection and display continue, and both SQLite and the API retain their
previously saved readings. The ordinary submission still runs for a configured supplier.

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
(`submit` and the submission after `sync` or `stats`), `store.py` (`stats`, `daily_counts`, `latest_followers`, `reposts`),
`account_history.py` (which account a name belongs to), `models.py` (`InstagramRun`), `settings.py` (settings). Sending itself is in
`statistics-api-supplier-library`.
