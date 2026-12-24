# Status Publishing and Tracking

How the tool posts images and videos to WhatsApp status and records views, likes and replies. For setup and the command
overview, see the [README](../README.md).

## How the commands work together

| Command | Runs | Talks to WAHA through | Writes |
|---|---|---|---|
| `publish <path>` | Until all files are posted | HTTP | `posts` |
| `listen` | Until Ctrl-C | Websocket for likes and replies, HTTP for views | `views`, `reactions`, `replies` |
| `sync` | Once | HTTP | `views` |
| `stats` | Once | Nothing, reads the database only | Nothing |
| `submit` | Once | Nothing, sends the database content to statistics-api | Nothing |

`listen` is separate because WAHA has no request that returns likes. It announces each like and reply once,
over the websocket, so those sent while `listen` is not running can be lost. Views can be requested at any
time while the status is live. `listen` does so every 5 minutes, `sync` once.

`submit` and the hourly submit of `listen` are described in [STATISTICS_API.md](STATISTICS_API.md).

## Publishing

1. Take the given file, or list the files of the given folder, sorted by filename. In a folder,
   subfolders, names starting with `.`, `Thumbs.db` and `desktop.ini` are ignored.
2. Stop if any file is not jpg, jpeg, png or mp4, or is larger than 37.5 MB. The error names all of them.
   Larger mp4 files are accepted if `ffmpeg` and `ffprobe` are on the `PATH`.
3. Skip files whose SHA-256 hash matches a post from the last 24 hours, or an earlier file in the folder.
4. Check that the WAHA session is `WORKING`.
5. Shrink the mp4 files that are too large. If one fails, nothing is posted.
6. Post one file at a time and record it before sending the next.

`--dry-run` stops after step 3 and does not contact WAHA. It marks files for step 5 with `(will be shrunk)`.

Publishing stops at the first error, because continuing would break the order. There is no automatic
retry: after a timeout the file may already be online. Check the phone, then run the same command
again to continue with the files that were not recorded.

### Progress

Each step is logged to stderr, with the elapsed time every 10 seconds while a file is being shrunk or sent.
WAHA does not report a percentage. Example, without the `time` and `level` fields:

```
{"message": "Shrinking video", "file": "clip.mp4"}
{"message": "Video shrunk", "file": "clip.mp4", "size_mb": 10.5}
{"message": "Sending to WAHA", "file": "clip.mp4"}
{"message": "Sending to WAHA, still running", "file": "clip.mp4", "seconds": 10}
```

### Shrinking videos

The copy is written to a temporary folder and deleted after the run. The original stays unchanged, and its path
and hash are recorded, so the next run skips it. The copy is H.264 with AAC sound. Its short side has at most
720 pixels, and smaller videos are not enlarged. The bitrate limit follows from the duration. Videos longer than
about 11 minutes would need less than 300 kbit/s for the picture and are rejected.

## WAHA endpoints

Used with WAHA 2026.11.1, engine WEBJS.

| Purpose | Call |
|---|---|
| Session status | `GET /api/sessions/{session}` |
| Post an image | `POST /api/{session}/status/image` with a base64 `file` |
| Post a video | `POST /api/{session}/status/video` with a base64 `file` and `convert: true` |
| Viewers | `GET /api/{session}/chats/status@broadcast/messages/{id}`, field `_data.receipts.read` |
| Likes and replies | `ws://<host>/ws?session=…&events=message.reaction&events=message` |

- Videos need the Docker image `devlikeapro/waha:chrome`. `convert` makes WAHA re-encode them to H.264
  before the upload, so the tool waits up to 10 minutes for the answer.
- WAHA accepts request bodies up to 50 MB. Base64 adds a third, so a file can have 37.5 MB.
- WEBJS rejects the `contacts` field. The phone's status privacy setting decides who sees the status.
- `receipts: null` means the lookup failed. It is reported as an error, not as zero views.
- The raw message also has a `hasReaction` flag, but it does not say who reacted or with which emoji.
- A reply to a status, even a single emoji, is a normal chat message. Its `replyTo.id` is the bare message ID
  of the post. Confirmed with real replies on 2026-12-24.
- `message` reports every incoming chat message. Those that do not quote a post of this tool are dropped, and
  message texts are never logged.

Posting images, their views and a like were confirmed with real posts from 2026-12-22.

The first real video was posted on 2026-12-24: a 70.4 MB file, shrunk before sending. It appeared
as a WhatsApp status, and its views were recorded.

## Database

SQLite file at `DB_PATH`. Times are Unix seconds.

| Table | Columns | Key |
|---|---|---|
| `posts` | `message_id`, `session`, `file_path`, `sha256`, `posted_at` | `message_id` |
| `views` | `message_id`, `viewer`, `viewed_at` | `message_id`, `viewer` |
| `reactions` | `message_id`, `sender`, `emoji`, `reacted_at` | `message_id`, `sender` |
| `replies` | `message_id`, `reply_id`, `sender`, `text`, `replied_at` | `message_id`, `reply_id` |

- `message_id` is only the middle part of WAHA's `true_status@broadcast_<id>_<participant>`. The
  participant can differ between payloads (`@lid` or `@c.us`), so the full ID is not a safe key.
- Views and likes count each person once per post. Replies count every message.
- A changed reaction replaces the old one, a withdrawn one is deleted.
- Reactions and replies to statuses that this tool did not post are ignored.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Session … is SCAN_QR_CODE` or `FAILED` | Start the session in the WAHA dashboard and scan the QR code |
| `WAHA refused the websocket` | `WAHA_API_KEY` in `.env` is wrong |
| `Use "devlikeapro/waha:chrome" docker image` | WAHA runs on Chromium. Recreate the container from that image |
| `Nothing was posted. Fix or remove these files` | Convert, shrink or remove the named files, then run `publish` again |
| `install ffmpeg to have it shrunk` | Install ffmpeg, open a new terminal and check that `ffmpeg` and `ffprobe` start |
| `too long to shrink` | Cut the video into parts of at most 11 minutes |
| Views stay at 0 | Run `sync`. Viewers without read receipts are never reported |
| Likes or replies are missing | `listen` was not running when they were sent |

## Code

All in `src/instagram_publisher/`: `cli.py` (commands), `publisher.py` (posting), `video_shrinker.py` (ffmpeg),
`collector.py` (views, likes and replies), `submitter.py` (statistics API), `waha_client.py` (HTTP), `store.py` (SQLite),
`models.py` (payload validation).
