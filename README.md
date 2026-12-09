# Nocturne Shorts

Uploads and schedules the Shorts of the **Nocturne Files** YouTube channel through the official **YouTube Data API v3**: no browser automation, no simulated clicks. Each Short goes up as a **private video with a scheduled publish time**, with title, description (linking the full episode) and tags. A systemd user timer runs it once a day.

Site, privacy policy and terms: https://ludoviciphilip.github.io/nocturne-shorts/

> Personal tool of the channel owner. It only uploads to its owner's own channel.

## How it works
- The posting folder (`~/Projects/agente-editor/shorts_queue/postar/`) holds the Shorts **in posting order** (`NNN_case_title.mp4` + a `.json` with title, description, tags and `not_before`).
- `scan` fills that folder from the editor's Shorts registry (`shorts_queue/build_queue.py`).
- `run` first runs `sync` (marks Shorts already on the channel, including ones scheduled by hand, and finds each long episode's link), then uploads the day's Shorts into the next free slots (08:00 and 20:00, two a day), never before the long episode is public. Uploaded files move to `postar/sent/`.

## Setup (once)
1. https://console.cloud.google.com → **New project** ("Nocturne Shorts").
2. **APIs & Services → Library → YouTube Data API v3 → Enable.**
3. **Google Auth Platform / OAuth consent screen:** type **External**, app name "Nocturne Shorts", your e-mail,
   home page `https://ludoviciphilip.github.io/nocturne-shorts/`,
   privacy policy `https://ludoviciphilip.github.io/nocturne-shorts/privacy.html`,
   terms `https://ludoviciphilip.github.io/nocturne-shorts/terms.html`.
   Under **Audience**, click **Publish app** ("In production"); otherwise Google expires the authorization every 7 days. The app stays "unverified", which is fine for personal use: on authorization click **Advanced → Go to Nocturne Shorts (unsafe)**.
4. **Credentials → Create credentials → OAuth client ID → Desktop app** → download the JSON and save it as `client_secret.json` in this folder.
5. `.venv/bin/python nocturne_shorts.py auth` → choose the account and the **Nocturne Files** channel (brand account).

```
uv venv .venv && uv pip install --python .venv/bin/python google-api-python-client google-auth-oauthlib
.venv/bin/python nocturne_shorts.py scan          # fill the ordered posting folder
.venv/bin/python nocturne_shorts.py sync          # mark what is already on the channel, find episode links
.venv/bin/python nocturne_shorts.py status        # queue and next slots
.venv/bin/python nocturne_shorts.py run --dry     # what would go up today, without uploading
.venv/bin/python nocturne_shorts.py run           # upload + schedule today's Shorts (the timer does this)
.venv/bin/python nocturne_shorts.py skip <text>   # take Shorts out of the queue
cp systemd/nocturne-shorts.* ~/.config/systemd/user/ && systemctl --user enable --now nocturne-shorts.timer
```

- `config.json`: `per_day`, `slots`, `start_from`, category, language, `synthetic_media` flag.
- `eps.json`: link of each long episode (found by name on the channel). If it picks the wrong video, fix `video_id` and set `"fixed": true`.
- The "Related video" field of a Short is not available in the API: the episode link goes in the description.
- Quota: one upload costs about 1,600 of the 10,000 free daily units; two a day is far below the limit.

Local files never committed: `client_secret.json`, `token.json`, `config.json`, `fila.json`, `eps.json`, `log.txt`.

MIT License.

## Long episodes

```
.venv/bin/python nocturne_shorts.py longo <projectDir> --at 2026-12-11T18:00 --case zodiac [--dry]
```

Uploads `build/*_final.mp4` as **private, scheduled** for `--at`, with the title, description and thumbnail A
read from `<projectDir>/description.txt`. It refuses if a video with that title is already on the channel.
Captions are left to YouTube's automatic ones; thumbnail A/B tests and end screens are not in the API and stay in Studio.
