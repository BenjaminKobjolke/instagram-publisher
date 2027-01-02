# Publishing and Tracking

How the tool posts images and videos to Instagram, shares existing posts, downloads saved collections, and records
followers, views, likes, replies and available feed post insights.
For setup, the command overview and the warning about the private API, see the [README](../README.md).

Not everything here has been seen with a real account yet, see [Not yet confirmed](#not-yet-confirmed).

## How the commands work together

| Command | Runs | Asks Instagram for | Writes |
|---|---|---|---|
| `login` | Once | A login, or a check of the saved session | Session file, `accounts` |
| `link-history --from OLD_NAME` | Once | Nothing | Nothing; with `--apply` the account number in `posts` |
| `publish <file or folder> --as <type>` | Until all files are posted | A login, then one upload per file, or one for a whole carousel | Session file, `accounts`, `posts` |
| `publish <link> --as story`, `publish <link or file> --as repost` | Once | A login, then the details of the post and one share | Session file, `accounts`, `reposts` |
| `sync-collections <path> [--limit N]` | One collection per run | A login, then the collection list, the selected collection's posts and missing media | Session file, collection folder with photos, videos and captions |
| `sync` | Once, then submits once if configured | A login, the follower total, the live stories with their viewers and chats, the newest own feed posts, and up to two feed post insight reads | Session file, `accounts`, `posts`, `follower_counts`, `replies`, `totals`, `post_insights`, `post_insight_attempts` |
| `listen` | Until Ctrl-C, submits every hour if configured | The same as `sync`, every 15 minutes | The same as `sync` |
| `stats` | Once, then prints the account report | The same as `sync` | The same as `sync` |
| `stats --offline` | Once | Nothing, reads the database only | Nothing |
| `submit` | Once | Nothing, sends the database figures to statistics-api | Nothing |

`publish --dry-run` does not log in either. Commands that use the database create it when it is
missing and upgrade earlier versions. See [Accounts and renames](#accounts-and-renames). Collection downloads use
the session and the files in the destination.

`sync` reads the media of the signed-in account that are still live: stories for 24 hours, feed posts for 30 days. If no
story is live, it does not read the chats. Every refresh reads the follower count, the list of live stories and the 30
newest posts once, because they also show what was posted in the Instagram app.

### Posts made in the app

`sync`, `listen` and online `stats` record stories, Reels, photos and carousels that were not posted with `publish`. From
then on they are treated like published files: counters, replies, insights, `stats` and submission.

| | Example |
|---|---|
| Name with a caption: its first 40 characters and the short code | `Sunset at the beach [DhHpkwuNMXD]` |
| Name without a caption, and of every story | `App post (video) [DhHpkwuNMXD]`, `App story (photo) [DhHpkwuNMXD]` |
| Path | `https://www.instagram.com/p/DhHpkwuNMXD/` |

- A story is found while it is live, a feed post while it is among the 30 newest and at most 30 days old. It does not matter
  whether `listen` was running when it was posted.
- **The first reading is not always an increase.** It counts for its day only if the post was made on the same UTC day.
  Otherwise it is only the starting point, so that a Reel from two weeks ago does not add all its views to today. The totals
  of the post are complete.
- **A deleted post is no failure.** When a post from the app is no longer listed, the log says
  `Post from the app is no longer listed`, and its last numbers stay. The same happens when it leaves the 30 newest posts.
- If the list of stories cannot be read, the log says `Stories from the app not searched`. Known stories are still updated.
- `publish` and `listen` can run at the same time. Whichever records a post first, the path and hash of the file win.
- Posts shared with `publish <link> --as story` are stories like any other, so they appear here too.
- Posts by somebody else that name the account as a co-author are not recorded.
- Posts from the app share the two insight reads per refresh with published files.
- `publish` does not recognize a file that was posted in the app, because Instagram does not provide its hash.
- **Reposts made in the app are not tracked**, see [Reposts made in the app](#reposts-made-in-the-app).

### Results

Both forms of `stats` show only posts linked to the confirmed account in `IG_USERNAME`, oldest first.
The header shows the latest successful follower reading and its observation time in the local time zone.

```text
Instagram: @myaccount
Followers: 1,284
Last updated: 2026-12-28 14:32
```

Before the first reading the header says `Followers: not synced yet`. A failed follower read leaves the
previous count and time in place. Media updates continue. Online `stats` warns and exits with code 1 on a
failed refresh or submission, showing saved data when the name is confirmed.

`listen` waits 15 minutes after each round, also after a failed one. Reading more often could get the account flagged as
automated. For the same reason aiograpi waits 1 to 3 seconds between requests.

If statistics-api is configured, `sync` and `stats` submit after collection, and `listen` submits every hour. See
[STATISTICS_API.md](STATISTICS_API.md).

Results are printed to stdout. Everything else is logged to stderr, one JSON object per line. `listen` prints nothing to
stdout, its results are in the log.

## Publishing

`--as` is required and says what `publish` makes out of the source:

| `--as` | Takes | Makes |
|---|---|---|
| `reel` | Videos | One Reel per video |
| `photo` | Images | One feed photo per image |
| `carousel` | A folder with 2 to 20 images | One feed post with all images |
| `story` | Images and videos | One story per file |
| `story` | A link | A share in your story, see [Reposting](#reposting) |
| `repost` | A link or a downloaded file | A repost, see [Reposting](#reposting) |

A link with `reel`, `photo` or `carousel` is an error with exit code 2. This is what happens with files:

1. Take the given file, or list the files of the given folder, sorted by filename. In a folder, subfolders, `.txt`
   files, names starting with `.`, `Thumbs.db` and `desktop.ini` are ignored.
2. Check every file: format, match with `--as`, size, video length and caption. If one cannot be posted, stop. The
   error names all of them. For a carousel, check the number of images as well.
3. Log in. This confirms the account number, also after a rename.
4. Compare the SHA-256 hash of each file with all posts of the same account and the same kind. Skip a file whose post is
   still live or that equals an earlier file in the folder. Stop if a file was posted longer ago, unless `--again` is given.
   The same image can therefore be posted once as a story and once to the feed. A carousel is compared as a whole:
   the same images in the same order. Its images can still be posted one by one.
5. Shrink the videos that are too large and make a thumbnail for every video. If one fails, nothing is posted.
6. Post one file at a time and record it before sending the next. With `--ai-label`, also check the label of the Reel
   that was just recorded, see [AI label](#ai-label).

`--dry-run` leaves out step 3 and stops after step 4. It uses the account that last confirmed the name in `IG_USERNAME`.
It marks files for step 5 with `(will be shrunk)` and shows the start of each caption. Files that would stop the run are
listed as `repeat` and the exit code stays 0, see below.

Publishing stops at the first error, because continuing would break the order. There is no automatic retry: after a
timeout the file may already be online. Check in Instagram, then run the same command again to continue with the files
that were not recorded. If the last file did go online, move it out of the folder first, otherwise it is posted twice.
If a carousel did go online, do not run the command again: the whole folder is one post.

### AI label

`publish <video or folder> --as reel --ai-label` sends the two fields that the Instagram app sends when the author turns on
the AI label: `gen_ai_detection_method` with the value `SELF_DISCLOSURE_FLOW`, and `is_gen_ai_self_disclosure`. They belong
to the one Reel. The label of the whole account, `account_set_ai_info` in aiograpi, is not touched.

The Reel is recorded and printed as `posted` first. Then its details are read once. If they do not name
`SELF_DISCLOSURE_FLOW`, or cannot be read, the run stops with exit code 3 and one of these errors:

```text
clip.mp4 is online as media 123 without the AI label. Set it in the Instagram app and do not publish the file again
clip.mp4 is online as media 123, but its AI label could not be checked: … Check it in the Instagram app and do not publish the file again
```

The remaining files of a folder are not posted. Run the same command again to continue with them: the recorded Reel is
skipped, and its label is not checked again. All exit codes are in the [README](../README.md#ai-label).

Code 3 can be a false alarm, so look at the Reel in the app first:

- The label may show up only some time after the upload. The tool does not wait or ask again.
- Instagram can also label a video by itself, for example because of its metadata. It then names another method, such as
  `C2PA_METADATA`, which the check does not accept.

Where the fields come from, in case Instagram changes them:

- The request for a Reel in the decompiled Android app 454.0.0.54.77, in
  [instagram-analysis](https://github.com/akitaonrails/instagram-analysis)
- [instagram-ai-plugin](https://github.com/proyecto26/instagram-ai-plugin), which read them from Instagram's web client and
  reports a Reel of 2026-11-13 that kept the label

This tool has not posted a labeled Reel yet, see [Not yet confirmed](#not-yet-confirmed).

### Files that were posted before

The hash depends only on the content, not on the name or folder. The most recent post of the same content decides. A story
counts as live for 24 hours, a Reel, photo or carousel for 30 days:

| Last posted | `publish` | `publish --again` |
|---|---|---|
| Never | Posts it | Posts it |
| Still live | Skips it | Skips it |
| Earlier | Posts nothing, also none of the other files | Posts it |

- The error names every such file: `Nothing was posted. Already posted before: 1.jpg on 2026-12-20 14:30. Add --again to
  post them anyway`.
- `--dry-run` shows `repeat  1.jpg  (already posted on 2026-12-20 14:30)`, and with `--again`
  `post  1.jpg  (already posted on 2026-12-20 14:30)`.
- After an error halfway, the same command with `--again` continues: files that were posted and recorded are skipped.
- A carousel is listed by the name of its folder, for example `posted  holiday photos`. Renaming the folder makes no
  difference. Adding, removing or reordering images makes it a new post.
- A file that was exported, resized or compressed again has another hash and counts as new. Posts made in the app and
  reposts are not compared.

### Commands from earlier versions

Earlier versions had `--as post`, posted stories without `--as`, and had a separate `repost` command. All three now end
with exit code 2, so update scripts and scheduled tasks:

| Before | Now |
|---|---|
| `publish <path>` | `publish <path> --as story` |
| `publish <path> --as post` with images | `publish <path> --as photo` |
| `publish <path> --as post` with videos | `publish <path> --as reel` |
| `repost <link or file>` | `publish <link or file> --as repost` |
| `repost <link> --as story` | `publish <link> --as story` |
| `repost <file> --as story` | `publish <link> --as story`; with the file, it is uploaded as your own story |

A folder with both images and videos can no longer go to the feed in one run. Put them into separate folders. The
database needs no change, and files that were posted with `--as post` are still recognized.

### Progress

Each step is logged, with the elapsed time every 10 seconds while a file is being shrunk or sent. Example, without the
`time` and `level` fields:

```
{"message": "Shrinking video", "file": "clip.mp4"}
{"message": "Video shrunk", "file": "clip.mp4", "size_mb": 10.5}
{"message": "Sending to Instagram", "file": "clip.mp4"}
{"message": "Sending to Instagram, still running", "file": "clip.mp4", "seconds": 10}
```

## Reposting

`publish` with a link, or with `--as repost`, shares an existing post or Reel that Instagram lets the account share. Its author stays credited.

| Option | Result | Output |
|---|---|---|
| `--as repost` | A repost, like with the Repost button in the app | `reposted  DhHpkwuNMXD  by jamesclear` |
| `--as story` with a link | The post as a sticker on a black background in your story | `shared to story  DhHpkwuNMXD  by jamesclear` |
| `--dry-run` | Nothing is shared | `repost  DhHpkwuNMXD` or `story  DhHpkwuNMXD` |

1. Read the short code from the link. Links with `/p/`, `/reel/`, `/reels/` and `/tv/` work, also with a user name before
   that part. Share links (`/share/…`) do not: open them in a browser and copy the address they lead to.
   For a file from `sync-collections` or yt-dlp, the code is the 11 characters in brackets right before the extension,
   as in `20261226_jamesclear [DhHpkwuNMXD].mp4`. The file itself is not read or uploaded.
   This works only with `--as repost`. With `--as story` the file is uploaded as your own story.
2. Log in.
3. Stop if this tool already shared the post the same way from this account. `--again` skips this check.
4. Look up the post, share it once and remember the time.

`--dry-run` does only step 1 and shows an earlier share, for example `(already shared on 2026-12-25 14:30)`. For that it
uses the account that last confirmed the name in `IG_USERNAME`.

- **Use only files that were downloaded from Instagram.** IDs of YouTube videos look the same, so the tool cannot tell
  them apart. Such a file normally ends with `MediaNotFound`.
- **Delete everything from the `?` on in the link.** Windows splits the command at an `&`, even in quotes, before
  `start.bat` starts. The post is then shared, but Windows runs the rest of the link as a command, prints an error such as
  `'igsh' is not recognized` and returns exit code 1.
- **The check knows only what this tool shared**, not reposts made in the app. A repost and a story of the same post count
  separately. A story counts even after its 24 hours.
- **There is no automatic retry.** After an error that says `It may be online anyway`, check in Instagram before you run
  the command again. The tool has not remembered that share.
- **Reposts have no statistics.** `stats` does not list them. If statistics-api is configured, `sync`, `listen` and
  `submit` send what was reposted and when, without views, likes and replies. See
  [STATISTICS_API.md](STATISTICS_API.md#what-is-sent).
- **Posts shared to your story** appear as stories once `sync` finds them, see [Posts made in the app](#posts-made-in-the-app).
- To undo a repost, use the app. `--again` does not replace the earlier one.

### Reposts made in the app

**Tracking them currently does not work and is not implemented.** The tool knows only reposts made with
`publish --as repost`. One made with the Repost button in the app is missing in `stats`, in statistics-api and in the
dashboard, and `publish --as repost` does not notice that the post was already reposted.

The reason is that no confirmed way to list the own reposts is known. State of the search on 2027-01-02:

- aiograpi 2.1.25 and instagrapi 3.2.26 can create a repost, but have no method that lists them.
- The decompiled Android app has a Reposts tab, but its request was not traced.
- One candidate was found and never tried: the [gallery-ai](https://github.com/CrimsonGlory/gallery-ai) fork of gallery-dl
  reads the Reposts tab of the website with the GraphQL query `PolarisProfileRepostsTabContentRefetchQuery`, in
  `user_reposts` in `gallery_dl/extractor/instagram.py`.

Before it could be used, a test on a real account would have to show that the website accepts the session of this tool, and that
the answer contains the time of the repost. The time of the original post must not be used instead. The ID of such a query
can also change whenever Instagram updates its website.

## Downloading saved collections

Run `start.bat sync-collections "D:\path\to\saved collections"` to save missing posts from one named collection.
Each run reads the signed-in account's collection list. Collections without a local folder go first, in Instagram's
order. Among collections with folders, the oldest folder modification date goes first. The command creates the
selected folder if needed and updates its date before reading any posts, so a failed listing still takes its turn.

The command replaces characters Windows forbids with underscores, removes trailing dots and spaces, and prefixes
reserved or empty names with an underscore. If names match after those changes and ignoring case, the command adds
the collection ID in brackets. A renamed collection goes into a folder with its new name, and the old folder remains.

A file name starts with the local download date in `YYYYMMDD` format and ends with the post code in brackets, as in
`20261226_jamesclear [DhHpkwuNMXD].mp4`. Album files are numbered from `01`. A post with a caption gets one UTF-8
`.txt` file beside its first media file. Use a downloaded file with
`publish --as repost` to share the original post. When you upload the files yourself with `--as reel`, `photo` or
`carousel`, the caption file is used.

A later turn checks that collection's folder for files with the same bracketed post code, ignoring the date and
author in the file name. Any matching media file counts as the post being present. If you remove all its media files,
the post can be downloaded again even if its caption is still there. A post saved in two collections goes into both
folders.

Each run attempts up to five missing posts. To change the limit, use a whole number of at least 1, for example
`start.bat sync-collections "D:\path\to\saved collections" --limit 20`. An album counts as one attempt, and failed
downloads use up an attempt. A post with no media links is reported as failed without using an attempt.
The command reads the selected collection page by page, skipping posts it already has. It stops at the limit
without requesting another page. If nothing is missing, it reads every page of the selected collection.

The command prints one line per saved photo or video, such as
`downloaded  Recipes  20261226_jamesclear [DhHpkwuNMXD].mp4`. It then prints a summary such as
`Recipes: 5 posts downloaded, 0 failed, limit reached` or `Recipes: 2 posts downloaded, 0 failed`.
When the account has no collections, it prints `no collections found` and exits successfully.
A failed download logs a warning. A list error stops the run. The exit code is 0 for success, 1 for a failed post
or list error, 2 for a missing path argument or invalid limit, and 130 if you interrupt the run.

A collection with 300 missing posts needs at least 60 turns at the default limit. You can use a scheduler to repeat
the command with the same destination. A high `--limit` or very frequent runs can make enough requests that
Instagram flags the account as automated. Press Ctrl-C to interrupt a run. The command stages each post while
downloading its media, so completed posts are available when the collection gets its next turn.

## Captions

Only Reels, photos and carousels have a caption, with at most 2200 characters. For each file:

1. If `beach.instagram.txt` exists for `beach.jpg`, its content is the caption, even when it is empty. It must be UTF-8.
2. Otherwise the same applies to `beach.txt`.
3. Otherwise the text of `--caption` is used, or no caption without that option.

A carousel uses the caption of its first image. Text files of the other images are not read.

For stories, text files are not read, and `--caption` is an error, as it is for reposts.

## Photos

aiograpi prepares every photo before the upload: it scales it down, converts it to JPEG and fills transparent areas with
white. It also cuts off the edges, evenly on both sides, when the photo is outside these formats (width to height):

| | Tallest | Widest |
|---|---|---|
| Photo or carousel | 4:5 | 1.91:1 |
| Story | 9:16 | 1.91:1 |

A 9:16 photo therefore loses its top and bottom in the feed. These rules are from the source of aiograpi 2.1.25. What
Instagram itself does with a story photo that is not 9:16 is [not yet confirmed](#not-yet-confirmed).

## Videos

Every video needs `ffmpeg` and `ffprobe` on the `PATH`, also a small one, because its length is measured and its first
frame becomes the thumbnail.

| | Story | Reel |
|---|---|---|
| Longest video | 60 seconds | 15 minutes |
| Largest file without shrinking | 100 MB | 100 MB |

Videos that are too long are rejected, not split. Larger files are shrunk. The copy is written to a temporary folder and
deleted after the run. The original stays unchanged, and its path and hash are recorded, so the next run skips it.

The copy is H.264 with AAC sound. Its short side has at most 1080 pixels, and smaller videos are not enlarged. The bitrate
limit follows from the length, so that the copy stays below 100 MB.

Carousels take no videos: aiograpi would need MoviePy for them, which is not installed.

## What the numbers mean

The follower total comes from the signed-in account's profile. The tool never requests the follower list.
SQLite keeps the last successful count per account and UTC day, including decreases and zero. Days without
a reading stay unknown. Renaming the account keeps these readings with its permanent account number.

| | Story | Photo or carousel | Reel |
|---|---|---|---|
| Views | People who viewed it | `-`, Instagram does not provide them here | Plays, one person can count several times |
| Likes | Viewers who liked it | Likes | Likes |
| Replies | Text replies and emoji reactions sent as messages, each one counted | Comments | Comments |

- **Story replies** are searched in the 20 newest chats, in the 10 newest messages of each, and in the 20 newest message
  requests. Replies are missed when many other messages arrive between two rounds.
- **Privacy:** the tool stores the text of story replies in the local database, but not who sent them. `stats` shows only
  replies that consist of emoji. Viewers and people who liked are only counted. Message texts are never logged.
- **Feed posts** are read from the 30 newest posts of the account. An older published one is
  reported as `Post not found among the newest posts of the account`, counts as failed and keeps its last numbers.

### Feed post insights

Instagram provides per-post insights to professional accounts. The signed-in account must own the tracked Reel, photo
or carousel, and Instagram may return only some measurements. Each `sync`, online `stats` or `listen` refresh saves the
ordinary counters first. It then tries up to two separate insight reads for live, recorded posts found on the
same page of 30 posts. Posts never tried come first, followed by those tried least recently, with newer posts first on
ties. Each post can be tried once per hour, including failed attempts. The cooldown is saved in SQLite and carries over
to the next command or restart. The request budget counts calls to aiograpi's insights method.

Both versions of `stats` show the latest successful reading below its post with the UTC time when Publisher received
it. A newer refresh can update the ordinary counters while the earlier insight time stays visible. A measured zero is
shown and an unavailable figure is omitted. Each newer reading replaces the whole set of measurements for its UTC day.
An empty or failed read keeps the last successful reading. An access or service error stops insight reads for that round
while ordinary statistics and configured submission continue.

| Measurement | What Publisher uses |
|---|---|
| Accounts reached | The reported reach count. A Reel's views count plays separately. |
| Saves and shares | Explicit aggregate counts. A share rate alone leaves shares unavailable. |
| Profile visits and new follows from this post | Counts attributed to that post. The account's follower total is separate. |
| Reposts by others | An explicit aggregate repost count. |
| Average watch time | An explicit average in milliseconds, shown in seconds in `stats`. |

These are supported when the corresponding measurements arrive. The exact figures available on the live account
still need a comparison with Instagram's Overview, Engagement and Audience tabs. Publisher leaves out skip and interaction
rates, traffic sources, audience splits by follower status, age, country and gender, views over time, retention and
when people liked the Reel. It does not derive these from account totals or from the daily gains.

Insight storage and submission contain only validated aggregates and their observation time. Raw responses and
individual audience information are excluded. The warning for an unavailable reading is generic. At `LOG_LEVEL=DEBUG`,
insight diagnostics contain recognized field groups and value types only.

Local collection and display are available with sharing off. See the [Statistics API rollout and
rollback steps](STATISTICS_API.md#enable-or-disable-insight-sharing).

### Why the numbers are totals per day

Instagram gives only the current total and no time per view or like. The tool therefore stores one row per post and day
with the totals so far. A later round on the same day replaces the row. A day starts at midnight UTC.

The increase of a day is what exceeds the highest value of any earlier day. It is worked out for each post, and for
views, likes and replies separately. A number that drops and recovers is therefore not counted twice:

| | Day 1 | Day 2 | Day 3 | Day 4 |
|---|---|---|---|---|
| Total | 100 | 0 | 100 | 105 |
| Increase | 100 | 0 | 0 | 5 |

- **Withdrawn likes and deleted comments:** Instagram gives only the total, so new ones that replace them do not count
  until the total passes its earlier peak.
- **A number that was once too high** hides later increases until the total passes it.
- **Only the last reading of each day is kept.** A higher one earlier on the same day is forgotten.
- **Unknown views** count as 0.
- **Posts from the app** can start with a reading that is no increase, see [Posts made in the app](#posts-made-in-the-app).

`stats` shows the newest row of each post. Rows stay in the database after a post is no longer live.

## Login and session file

The first login sends the user name and password and saves the session to `SESSION_PATH`. Later runs reuse that session,
so Instagram sees the same device each time. If Instagram rejects the session, the tool logs in again with the password.

- **The session file is a login secret.** Whoever has it can use the account without the password. Never share or commit
  it. Git ignores `session*.json` in this repository; give a file with another name a place outside of it.
- **Each account needs its own file.** Before anything is posted or read, the tool asks Instagram whose account is signed
  in and compares its current name with `IG_USERNAME`, ignoring upper and lower case. If they differ, it stops and leaves
  the session file unchanged; `listen` logs the error and tries again in the next round. For a saved session this is the one request that checks the session anyway. After a login
  with the password it is one more.
- **After you rename the account, keep the file.** Update `IG_USERNAME` and run `start.bat login`, see
  [Accounts and renames](#accounts-and-renames).
- Deleting the file makes the next login look like a new device, and Instagram may ask for a confirmation.
- Only `login` prompts. The other commands stop with a message when Instagram wants a code.

## Accounts and renames

Instagram gives every account a permanent number. The tool stores it with each post and finds posts by it, never by name.
Commands that use posting history record which number the current name belongs to after login. That costs no extra
request.

### After a rename

1. Update `IG_USERNAME`. Keep `SESSION_PATH` and the key for statistics-api.
2. Run `start.bat login` and restart `listen` if it is running.

Files that are still live are skipped as before, `sync` keeps updating earlier posts, and `submit` keeps sending them.
`publish`, `sync`, `stats` and `listen` also confirm the new name themselves. `publish --dry-run` and `submit` cannot,
because they do not contact Instagram:

- If the database contains posts, reposts or follower readings, an unconfirmed name stops these commands
  with instructions to run `start.bat login`. `stats --offline` always needs a confirmed account.
- They do not notice a rename by themselves. If another account now has your old name and `IG_USERNAME` still contains it,
  they use your account until a login shows the difference.

### Upgrading a database from an earlier version

Earlier versions stored only the name. The first command that opens such a database, also `stats`, adds the account number
as an empty column. This happens completely or not at all, and posts, replies and totals stay as they are. An earlier
version of the tool can no longer open the file afterwards, so copy it first if you may want to go back.

Databases that already have account numbers gain any missing `reposts`, `follower_counts`, `post_insights` and
`post_insight_attempts` tables and the column `posts.title` in the same transaction, even on a dry run or offline report. Existing links remain valid. Here too, an earlier version can no longer open the file.

The tool does not guess whose posts these are, because a name can change its owner. You link each name once:

```bat
start.bat login
start.bat link-history --from OLD_NAME
start.bat link-history --from OLD_NAME --apply
```

Without `--apply` the command only shows what it would do:

```
from  old_name  (stored as 'old_name')
to    new_name  (account number 1234567890)
12 posts to link, nothing changed yet. Add --apply to link
```

- The target is always the account in `IG_USERNAME`, and a login must have confirmed it. If the account was renamed before
  the upgrade, enter its new name there and pass the old one with `--from`. If not, both names are the same.
- All posts under the name are linked, also expired ones. Upper and lower case and blanks around the name do not matter.
- **Check the account before you add `--apply`.** There is no command to undo it, so copy the database if you are not
  sure. Applying it again to the same account changes nothing. If one of the posts already belongs to another account,
  nothing is linked.
- **Every old name must be linked**, also those of accounts you do not use at the moment. Until then `publish`,
  `publish --dry-run`, `sync`, online `stats` and `submit` cannot publish or submit figures. `listen` logs a
  warning every round and continues once all are linked. `login`, `link-history` and `--dry-run` of a share still work.
  `stats --offline` shows only the confirmed account's linked posts.
- For a name of another account, set `IG_USERNAME`, `IG_PASSWORD` and `SESSION_PATH` to that account, then log in and
  link.
- If you can no longer log in to that account, its posts cannot be linked. Choose a new `DB_PATH` then. The new database
  is empty: files that are still live are not recognized and could be posted again, and their numbers are no longer
  updated.

## aiograpi calls

Used with aiograpi 2.1.25. The shared session and regular Instagram operations are in `instagram_client.py`.
The three collection operations are in `collection_client.py`, the check of the AI label is in `ai_label.py`.

| Purpose | Call |
|---|---|
| Load and save the session | `load_settings`, `dump_settings` |
| Log in | `login` |
| Whose account is signed in | `account_info` |
| Post a photo story | `photo_upload_to_story` |
| Post a video story | `video_upload_to_story` |
| Post a photo to the feed | `photo_upload` |
| Post a Reel | `clip_upload`, with the AI label in `extra_data` |
| Check the AI label of a Reel | `private_request("media/<id>/info/")`, because `media_info_v1` drops the label |
| Post a carousel | `album_upload` |
| Find the post to share | `media_pk_from_code` (offline), `media_info_v1` |
| Repost | `media_note_create` |
| Share a post to the story | `media_share_to_story`, which also makes the black background |
| Views and likes of a story | `private_request("media/<id>/list_reel_media_viewer/")`, all pages, counting the viewers and their `has_liked` |
| Feed posts with their views, likes and comments | `user_medias_paginated_v1`, one page of 30 posts |
| Live stories | `user_stories_v1` |
| Optional insights of a feed post | `insights_media`, using its numeric media ID |
| Story replies | `direct_threads` and `direct_pending_inbox`, messages of the type `reel_share` |
| List saved collections | `private_request("collections/list/")`, with pagination |
| List the posts in a collection | `collection_medias_v1_chunk`, one page at a time |
| Download a saved photo or video | `video_download_by_url`, using the links from each page |

## Database

SQLite file at `DB_PATH`. The tool upgrades a database from its own earlier version, see
[Accounts and renames](#accounts-and-renames). It rejects any other schema instead of changing it.

| Table | Columns | Key |
|---|---|---|
| `accounts` | `account_id`, `username` | `account_id` |
| `posts` | `media_id`, `account`, `kind`, `file_path`, `sha256`, `posted_at`, `account_id`, `title` | `media_id` |
| `replies` | `media_id`, `reply_id`, `text` | `media_id`, `reply_id` |
| `totals` | `media_id`, `day`, `views`, `likes`, `replies` | `media_id`, `day` |
| `reposts` | `account_id`, `kind`, `code`, `reposted_at` | `account_id`, `kind`, `code` |
| `follower_counts` | `account_id`, `day`, `followers`, `observed_at` | `account_id`, `day` |
| `post_insights` | `media_id`, `day`, `observed_at`, `metrics_json` | `media_id`, `day` |
| `post_insight_attempts` | `media_id`, `attempted_at` | `media_id` |

- `media_id` is Instagram's number of the post, without the user ID that some answers append.
- `account_id` is Instagram's permanent number of the account. In `posts` it is empty until an old post is linked.
- `username` is the name at the last login, in lower case. It is empty when another account has taken over the name.
- `account` is the name at the time of posting. It is only a label and does not change after a rename.
- `kind` is `story`, or `post` for Reels, photos and carousels. For a carousel, `file_path` is the folder and `sha256`
  covers all images in order. `posted_at` is in Unix seconds, `day` is a UTC date such as `2026-12-25`.
- For a post made in the app, `sha256` is empty, `file_path` is its link and `title` the name to show. `title` is empty for
  published files.
- `views` is empty when Instagram provides none.
- `reposts` has one row per post, account and way of sharing, with the time of the last share. `kind` is `repost` or
  `story` there, `code` is the short code from the link, and `reposted_at` is in Unix seconds.
- `replies` holds story replies only. Comments are only counted, in `totals`.

## Troubleshooting

| Message or symptom | Cause and fix |
|---|---|
| `A two-factor code is needed` | Run `start.bat login --code <code>` with the current code of your authenticator app or SMS |
| `Instagram asks for a confirmation` | Run `start.bat login` and enter the code that Instagram sends. If it asks again, confirm the login in the Instagram app first. |
| `IG_PASSWORD is wrong` | Correct it in `.env`. Put a password with `$` or `#` in single quotes. |
| `Instagram asks to wait` | Instagram limits or blocks the action for now. Stop `listen` and wait some hours before you try again. |
| `Instagram asks for a new password` | Change it in the Instagram app, then update `IG_PASSWORD` |
| `The session file … is damaged` | Delete it and run `start.bat login` |
| `Instagram is signed in as …, but IG_USERNAME is …` | The session belongs to another account, or the account was renamed. See [Login and session file](#login-and-session-file). |
| `Instagram did not say which account is signed in` | Nothing was posted or read. Try again later. If it stays, update aiograpi with `update.bat`. |
| `Instagram sent an unusable …` | Instagram changed an answer. Update aiograpi with `update.bat`. |
| Other messages such as `ClientUnknownError: …` | Errors of aiograpi or the network. Check the connection and try again. |
| `Nothing was posted. Fix or remove these files` | Convert, shorten or remove the named files, then run `publish` again |
| `… a reel needs a video`, `… a photo needs an image`, `… a carousel needs …` | The files do not match `--as`. Use the right type, or remove the named files from the folder. See [Publishing](#publishing). |
| `Already posted before: …` after `publish` | Remove the named files from the folder, or add `--again` to post them once more |
| `videos need ffmpeg and ffprobe` | Install ffmpeg, open a new terminal and check that both start |
| `Stopped at …` | See [Publishing](#publishing): check in Instagram before you run `publish` again |
| `… is online as media … without the AI label`, `… but its AI label could not be checked` | The Reel **was** posted. Set or check the label in the Instagram app. Do not post it again. See [AI label](#ai-label). |
| `Not a link to an Instagram post or Reel, and not a file` | Copy the link of a single post. Links to profiles, stories and other sites do not work. For a file, check the path. |
| `The file name does not end with the ID of an Instagram post in brackets` | The file was renamed or not downloaded with yt-dlp. Use the link of the post instead. |
| `Share links are not supported` | Open the link in a browser and copy the address it leads to |
| `… was already reposted on …`, `… was already shared to story on …` | This tool shared the post before, and nothing was shared now. Add `--again` to do it anyway. |
| `MediaNotFound: …` | The post was deleted, your account may not see it, or the file was not downloaded from Instagram. Nothing was shared. |
| `Instagram sent no usable details of the post` | Nothing was shared. Try again later. If it stays, update aiograpi with `update.bat`. |
| `… It may be online anyway` after sharing a post | See [Reposting](#reposting): check in Instagram before you run `publish` again |
| `… but the tool could not remember it` | The post **was** shared. Do not run the command again, and check whether the file at `DB_PATH` can be written. |
| `'igsh' is not recognized` or similar after `publish` with a link | The link had an `&`. The post was probably shared, so check in Instagram. Next time delete everything from the `?` on. |
| `The database has an unknown schema` | `DB_PATH` points to the database of another tool or of a newer version of this one. Choose another file. |
| `The database has posts that are not linked to an account yet` | The database is from an earlier version. Link every listed name, see [Accounts and renames](#accounts-and-renames). |
| `IG_USERNAME '…' has not been confirmed yet` | Run `start.bat login` once, for example after a rename |
| `No posts are stored under '…'` | The name after `--from` is wrong. The message lists the names that can be linked. |
| `Posts stored under '…' already belong to account …` | They are linked to another account, and nothing was changed. Check whether `IG_USERNAME` is the account that owns the posts. |
| `Post from the app is no longer listed` | The post was deleted, or it left the 30 newest posts. Its last numbers stay. Nothing to do. |
| `Stories from the app not searched` | The list of live stories could not be read. The next round tries again. If it stays, update aiograpi with `update.bat`. |
| A repost made in the app is missing | Not supported, see [Reposts made in the app](#reposts-made-in-the-app) |
| `not synced yet` in `stats` | Run `sync` while the post is live |
| Story replies are missing | See [What the numbers mean](#what-the-numbers-mean). With `LOG_LEVEL=DEBUG`, `sync` logs the types of the messages it read, without their text. |

## Not yet confirmed

These points are assumptions in the code. No run with a real account has confirmed them yet:

- The shape of `reel_share`, the part of a message that marks it as a story reply
- 60 seconds as the longest story video
- 15 minutes as the longest Reel
- 100 MB as the largest video file
- That a story photo that is not 9:16 is center-cropped
- Carousels, and 20 as the most images in one
- Both ways to share a post, and which posts Instagram lets an account share
- The AI label of `--ai-label`: the fields for sending it, and that it can be read back right after the upload
- Downloading saved collections with `sync-collections` has only been checked offline.
- Finding posts that were made in the app, and that the list of live stories is complete

## Not supported

- Videos in carousels
- The AI label for photos, carousels and stories
- Notes
- Naming collection downloads by the date the post was saved. Instagram does not provide that date.
- Downloading automatic collections such as “All posts”
- Deleting local files when posts or collections are removed in Instagram
- Stickers, links and mentions in stories, except the shared post of `publish <link> --as story`
- Views, likes and replies of reposts
- Text on a repost, another background or sticker position, undoing a repost, several links or files at once
- Tracking or recognizing reposts that were made in the app, see [Reposts made in the app](#reposts-made-in-the-app)
- A proxy setting
- Two-factor codes generated from a stored seed
- Views of photo posts
- Splitting long videos
- Realtime events; `listen` asks every 15 minutes instead

## Code

All in `src/instagram_publisher/`: `cli.py` (command dispatch and output), `cli_parser.py` (arguments and help),
`publisher.py` (posting), `ai_label.py` (check of the AI label), `reposter.py` (sharing existing posts),
`collector.py` (`sync` and `listen`), `submitter.py` (`submit`),
`collection_client.py` (saved collections and media requests), `collection_sync.py` (saving collection files),
`instagram_client.py` (aiograpi), `own_media.py` (own stories and feed posts), `story_viewers.py` (views and likes of a story),
`story_replies.py` (validation of replies),
`store.py` (SQLite), `store_schema.py` (tables and upgrade),
`account_history.py` (account numbers and `link-history`), `confirmed_login.py` (login that saves the account number),
`models.py` (typed records), `settings.py` (`.env` values), `constants.py` (limits),
`app_logger.py` (log), `errors.py` (expected failures and the messages for errors of aiograpi).

File listing and checks, the hash and repeat check, progress messages and ffmpeg are in
[`publisher-library`](../../publisher-library/README.md), which the other publishers use too.
