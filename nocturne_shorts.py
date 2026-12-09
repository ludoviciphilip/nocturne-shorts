#!/usr/bin/env python3
"""Nocturne Files: daily upload of the channel's Shorts through the official YouTube Data API v3
(no browser automation, no simulated clicks).

Commands (run with .venv/bin/python nocturne_shorts.py <cmd>):
  auth          authorize the channel once (opens the Google login in the browser; writes token.json)
  scan          builds/updates the posting folder (QUEUE_DIR) in order, from the editor's Shorts registry
                (shorts_queue/build_queue.py: CASES, SHORTS, schedule), and adds new files to fila.json
  sync          reads the channel's uploads: marks as 'posted' every Short whose title is already there
                (including ones scheduled by hand) and finds the link of each long episode (eps.json)
  status        queue overview and next slots
  run [--max N] [--dry] [--at ISO,ISO]
                sync + uploads the next N pending Shorts (default: config per_day) as PRIVATE with a
                scheduled publish time in the next free slots (config slots), never before the long
                episode is public (not_before). Uploaded files move to QUEUE_DIR/sent/. Logged in log.txt.
  skip <text> / unskip <text>   remove/return Shorts whose id contains <text>
  longo <projDir> --at ISO [--case KEY] [--dry]
                uploads a finished long episode (build/*_final.mp4) as PRIVATE scheduled for --at, with the
                title, description and thumbnail A from <projDir>/description.txt; refuses if the title is
                already on the channel. Captions: YouTube's automatic ones. A/B tests and end screens: Studio.
Local files (never committed): client_secret.json, token.json, config.json, fila.json, eps.json, log.txt.
"""
import argparse
import datetime as dt
import difflib
import json
import os
import re
import shutil
import sys
import time
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
EDITOR = Path(os.environ.get('NOCTURNE_EDITOR', Path.home() / 'Projects' / 'agente-editor'))
REGISTRY = EDITOR / 'shorts_queue' / 'build_queue.py'
QUEUE_DIR = EDITOR / 'shorts_queue' / 'postar'
CFG = HERE / 'config.json'
FILA = HERE / 'fila.json'
EPS = HERE / 'eps.json'
LOG = HERE / 'log.txt'
SCOPES = ['https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube.readonly']

DEFAULT_CFG = {
    'per_day': 2,                      # 1-2 a day (mass uploads risk the repetitive-content policy)
    'slots': ['08:00', '20:00'],
    'utc_offset': -3,
    'min_lead_hours': 3,
    'start_from': '2026-12-04T20:00',  # registry slots before this were posted by hand
    'category_id': '24',               # Entertainment
    'language': 'en',
    'made_for_kids': False,
    'synthetic_media': False,          # YouTube "altered or synthetic content" flag (the description already discloses the synthetic voice)
    'no_link_text': 'on the Nocturne Files channel',
}


def log(msg):
    line = f'[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}'
    print(line, flush=True)
    with LOG.open('a', encoding='utf-8') as f:
        f.write(line + '\n')


def load(p, default):
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else default


def save(p, obj):
    tmp = p.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(p)


def cfg():
    c = dict(DEFAULT_CFG)
    c.update(load(CFG, {}))
    if not CFG.exists():
        save(CFG, c)
    return c


def tz(c):
    return dt.timezone(dt.timedelta(hours=c['utc_offset']))


def norm(s):
    s = unicodedata.normalize('NFKD', (s or '').lower())
    s = ''.join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()


def slug(s, n=48):
    return norm(s).replace(' ', '-')[:n].strip('-')


# ---------- registry -> ordered folder ----------
def registry():
    """CASES / NOTE / SHORTS / schedule() from the editor's build_queue.py (single source of Shorts metadata)"""
    src = REGISTRY.read_text(encoding='utf-8')
    ns = {'__file__': str(REGISTRY), '__name__': 'registry'}
    sys_argv, sys.argv = sys.argv, [str(REGISTRY)]
    try:
        exec(compile(src[:src.index('\nq = []')], str(REGISTRY), 'exec'), ns)
    finally:
        sys.argv = sys_argv
    return ns


def find_source(ns, rel):
    """the Short's file: project folder, published-projects folder, or the old queue copy"""
    for base in (Path(ns['P']), Path(ns['P']) / '_postados'):
        f = base / rel
        if f.exists():
            return f
    return None


def describe(ns, case, line):
    C, NOTE = ns['CASES'][case], ns['NOTE']
    tail = C.get('tail', 'Narration uses a synthetic voice; scenes are 3D reconstructions.')
    return f"{line}\n\nFull case ▶ {{LINK}}\n\n{NOTE.get(case, '')}\n{tail}\n\n{C.get('hash', ns['HASH'])}".replace('\n\n\n', '\n\n')


def cmd_scan(a):
    c = cfg()
    ns = registry()
    QUEUE_DIR.mkdir(parents=True, exist_ok=True)
    F = load(FILA, {'items': []})
    have = {it['id'] for it in F['items']}
    old_copies = EDITOR / 'shorts_queue' / 'videos'
    start = dt.datetime.fromisoformat(c['start_from'])
    new, missing = 0, []
    for i, (t, (case, rel, title, line)) in enumerate(ns['schedule'](), 1):
        if t < start or rel in have:
            continue
        f = find_source(ns, rel)
        if f is None:   # project slimmed: the queue copy may be the only file left
            cands = list(old_copies.glob(f'{i:02d}_{t:%m%d_%H%M}_{case}.mp4')) if old_copies.exists() else []
            f = cands[0] if cands else None
        if f is None:
            missing.append(f'{t:%m-%d %H:%M} {case} {title}')
            continue
        C = ns['CASES'][case]
        name = f'{i:03d}_{case}_{slug(title)}.mp4'
        dst = QUEUE_DIR / name
        if not dst.exists():
            shutil.copyfile(f, dst)
        tags = list(dict.fromkeys(C['tags'] + ns['BASE_TAGS']))
        while len(', '.join(tags)) > 480:
            tags.pop()
        meta = {'title': title, 'case': case, 'case_name': C['name'], 'description': describe(ns, case, line), 'tags': tags,
                'not_before': (dt.datetime.fromisoformat(C['pub']) + dt.timedelta(hours=1)).isoformat(timespec='minutes')}
        (QUEUE_DIR / name).with_suffix('.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
        F['items'].append({'id': rel, 'order': i, 'file': str(dst), 'status': 'pending', **meta})
        have.add(rel); new += 1
    F['items'].sort(key=lambda x: x['order'])
    save(FILA, F)
    print(f'queue: {len(F["items"])} Shorts ({new} new) in {QUEUE_DIR}')
    for m in missing:
        print('  MISSING (no file left):', m)


# ---------- API ----------
def service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    tok = HERE / 'token.json'
    if not tok.exists():
        sys.exit('no token.json: run `nocturne_shorts.py auth` first')
    creds = Credentials.from_authorized_user_file(str(tok), SCOPES)
    if not creds.valid:
        creds.refresh(Request())
        tok.write_text(creds.to_json(), encoding='utf-8')
    return build('youtube', 'v3', credentials=creds, cache_discovery=False)


def cmd_auth(a):
    from google_auth_oauthlib.flow import InstalledAppFlow
    cs = HERE / 'client_secret.json'
    if not cs.exists():
        sys.exit(f'missing {cs}: download the OAuth client (type "Desktop app") from Google Cloud and save it with this name')
    flow = InstalledAppFlow.from_client_secrets_file(str(cs), SCOPES)
    creds = flow.run_local_server(port=0, prompt='consent', open_browser=True)
    (HERE / 'token.json').write_text(creds.to_json(), encoding='utf-8')
    os.chmod(HERE / 'token.json', 0o600)
    ch = service().channels().list(part='snippet', mine=True).execute()['items'][0]
    log(f'authorized on channel: {ch["snippet"]["title"]} ({ch["id"]})')


def channel_uploads(yt):
    """all of the channel's videos (private/scheduled too, since the caller is the owner), with duration"""
    ch = yt.channels().list(part='contentDetails', mine=True).execute()['items'][0]
    pl = ch['contentDetails']['relatedPlaylists']['uploads']
    out, tok = [], None
    while True:
        r = yt.playlistItems().list(part='snippet,status', playlistId=pl, maxResults=50, pageToken=tok).execute()
        for it in r['items']:
            out.append({'id': it['snippet']['resourceId']['videoId'], 'title': it['snippet']['title'],
                        'privacy': (it.get('status') or {}).get('privacyStatus')})
        tok = r.get('nextPageToken')
        if not tok:
            break
    for k in range(0, len(out), 50):
        ids = ','.join(u['id'] for u in out[k:k + 50])
        for v in yt.videos().list(part='contentDetails', id=ids).execute()['items']:
            m = re.match(r'P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?', v['contentDetails']['duration'])
            d, h, mi, s = (int(x or 0) for x in m.groups())
            secs = ((d * 24 + h) * 60 + mi) * 60 + s
            next(u for u in out if u['id'] == v['id'])['secs'] = secs
    return out


def same_title(a, b):
    na, nb = norm(a), norm(b)
    return bool(na and nb) and (na == nb or difflib.SequenceMatcher(a=na, b=nb).ratio() >= 0.9)


def cmd_sync(a, yt=None):
    yt = yt or service()
    ups = channel_uploads(yt)
    F = load(FILA, {'items': []})
    marked = 0
    for it in F['items']:
        if it['status'] in ('pending', 'error'):
            u = next((u for u in ups if same_title(it['title'], u['title'])), None)
            if u:
                it.update(status='posted', video_id=u['id'], note=f'already on the channel (sync): {u["title"]}'); marked += 1
                move_sent(it)
    # long episodes: videos over 3 min whose title contains the case's search term (the part after "|" in our titles)
    E = load(EPS, {})
    longs = [u for u in ups if u.get('secs', 0) > 180]
    for case, name in sorted({(it['case'], it['case_name']) for it in F['items']}):
        if E.get(case, {}).get('fixed'):
            continue
        key = norm(re.sub(r"^the |'s encrypted notes$", '', name.lower()))
        hit = [u for u in longs if key and key in norm(u['title'])]
        if hit:
            E[case] = {'video_id': hit[-1]['id'], 'title': hit[-1]['title']}   # oldest upload with that name
    save(EPS, E); save(FILA, F)
    print(f'sync: {len(ups)} videos on the channel ({len(longs)} long); {marked} Shorts marked as already posted; episodes with link: {len(E)}')
    return ups


def move_sent(it):
    f = Path(it['file'])
    if f.exists() and f.parent == QUEUE_DIR:
        sent = QUEUE_DIR / 'sent'
        sent.mkdir(exist_ok=True)
        for g in (f, f.with_suffix('.json')):
            if g.exists():
                shutil.move(str(g), str(sent / g.name))
        it['file'] = str(sent / f.name)


def free_slots(c, F, after, n):
    """the next n free slots at or after `after` (aware datetime)"""
    taken = {it['publish_at'] for it in F['items'] if it.get('publish_at')}
    out, day = [], after.date()
    while len(out) < n:
        used = sum(1 for x in taken if x.startswith(day.isoformat()))
        for s in c['slots']:
            hh, mm = map(int, s.split(':'))
            t = dt.datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz(c))
            if t >= after and t.isoformat() not in taken and used < c['per_day']:
                out.append(t); taken.add(t.isoformat()); used += 1
                if len(out) == n:
                    break
        day += dt.timedelta(days=1)
    return out


def plan(c, F, n):
    """pending Shorts in folder order, each with the first free slot >= max(now + lead, not_before)"""
    now = dt.datetime.now(tz(c)) + dt.timedelta(hours=c['min_lead_hours'])
    G = {'items': [dict(x) for x in F['items']]}
    out = []
    for it in [x for x in G['items'] if x['status'] == 'pending' and Path(x['file']).exists()]:
        nb = dt.datetime.fromisoformat(it['not_before']).replace(tzinfo=tz(c))
        s = free_slots(c, G, max(now, nb), 1)[0]
        it['publish_at'] = s.isoformat()
        out.append((it['id'], s.isoformat()))
        if len(out) == n:
            break
    return out


def upload(yt, it, publish_at, c, E):
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    ep = E.get(it['case'], {})
    link = f'https://youtu.be/{ep["video_id"]}' if ep.get('video_id') else c['no_link_text']
    body = {'snippet': {'title': it['title'][:100], 'description': it['description'].replace('{LINK}', link)[:5000],
                        'tags': it['tags'], 'categoryId': c['category_id'],
                        'defaultLanguage': c['language'], 'defaultAudioLanguage': c['language']},
            'status': {'privacyStatus': 'private',
                       'publishAt': dt.datetime.fromisoformat(publish_at).astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z'),
                       'selfDeclaredMadeForKids': c['made_for_kids'], 'containsSyntheticMedia': c['synthetic_media']}}
    media = MediaFileUpload(it['file'], mimetype='video/mp4', chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part='snippet,status', body=body, media_body=media)
    resp, tries = None, 0
    while resp is None:
        try:
            _, resp = req.next_chunk()
        except HttpError as e:
            if e.resp.status in (500, 502, 503, 504) and tries < 5:
                tries += 1; time.sleep(2 ** tries); continue
            raise
    return resp


def cmd_run(a):
    c = cfg()
    F = load(FILA, {'items': []})
    n = a.max or c['per_day']
    if a.dry:
        for iid, s in plan(c, F, n):
            print(f'[dry] {s}  {iid}')
        return
    yt = service()
    cmd_sync(a, yt)
    F = load(FILA, {'items': []})
    byid = {it['id']: it for it in F['items']}
    if a.at:
        pend = [it for it in F['items'] if it['status'] == 'pending' and Path(it['file']).exists()]
        P = [(it['id'], dt.datetime.fromisoformat(x).replace(tzinfo=tz(c)).isoformat()) for it, x in zip(pend, a.at.split(','))]
    else:
        P = plan(c, F, n)
    E = load(EPS, {})
    for iid, s in P:
        cur = byid[iid]
        try:
            r = upload(yt, cur, s, c, E)
            cur.update(status='scheduled', video_id=r['id'], publish_at=s, uploaded_at=dt.datetime.now().isoformat(timespec='seconds'))
            move_sent(cur)
            log(f'scheduled {s}: {iid} -> https://youtu.be/{r["id"]} ("{cur["title"]}")')
        except Exception as e:
            msg = str(e)[:300]
            cur.update(status='error', error=msg)
            log(f'ERROR {iid}: {msg}')
            if 'quotaExceeded' in msg or 'uploadLimitExceeded' in msg:
                cur['status'] = 'pending'
                log('daily quota/upload limit reached: the rest waits until tomorrow'); save(FILA, F); break
        save(FILA, F)


# ---------- long episodes ----------
def read_package(proj):
    """title, description and thumbnail A from the editor's <proj>/description.txt"""
    txt = (proj / 'description.txt').read_text(encoding='utf-8')
    lines = txt.splitlines()
    title = next(lines[i + 1].strip() for i, l in enumerate(lines) if l.startswith('TITLE'))
    k = next(i for i, l in enumerate(lines) if 'DESCRIÇÃO' in l or 'DESCRIPTION' in l)
    while k + 1 < len(lines) and (not lines[k + 1].strip() or set(lines[k + 1].strip()) == {'='}):
        k += 1
    desc = '\n'.join(lines[k + 1:]).strip()
    m = re.search(r'^A:\s*(\S+\.(?:jpg|png))', txt, re.M)
    thumb = proj / 'thumbs' / m.group(1) if m else None
    return title, desc, thumb


def small_thumb(f):
    """the API takes thumbnails up to 2 MB: re-encode as JPEG if needed"""
    if f.stat().st_size < 2_000_000:
        return f
    import subprocess
    out = HERE / 'thumb_upload.jpg'
    for q in (3, 5, 8):
        subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', str(f), '-vf', 'scale=1280:-2', '-q:v', str(q), str(out)], check=True)
        if out.stat().st_size < 2_000_000:
            return out
    sys.exit('thumbnail still over 2 MB')


def cmd_longo(a):
    """upload a finished long episode as PRIVATE, scheduled for --at, with its thumbnail A"""
    c = cfg()
    proj = Path(a.proj).expanduser().resolve()
    title, desc, thumb = read_package(proj)
    vids = sorted((proj / 'build').glob('*_final.mp4'))
    if not vids:
        sys.exit(f'no build/*_final.mp4 in {proj}')
    video = vids[0]
    ns = registry()
    C = ns['CASES'].get(a.case, {}) if a.case else {}
    tags = [t for t in dict.fromkeys(C.get('tags', []) + ns['BASE_TAGS']) if 'short' not in t.lower()]
    while len(', '.join(tags)) > 480:
        tags.pop()
    at = dt.datetime.fromisoformat(a.at).replace(tzinfo=tz(c))
    problems = [p for p, bad in [('title > 100 chars', len(title) > 100), ('description > 5000 chars', len(desc) > 5000),
                                 ('"<" or ">" in title/description', bool(re.search('[<>]', title + desc))),
                                 ('publish time in the past', at < dt.datetime.now(tz(c)) + dt.timedelta(minutes=30)),
                                 ('thumbnail not found', not (thumb and thumb.exists()))] if bad]
    print(f'video : {video} ({video.stat().st_size / 1e9:.2f} GB)\ntitle : {title}\nat    : {at.isoformat()}\n'
          f'thumb : {thumb}\ntags  : {", ".join(tags)}\ndesc  : {len(desc)} chars, {desc.count(chr(10)) + 1} lines')
    if problems:
        sys.exit('NOT uploading: ' + '; '.join(problems))
    if a.dry:
        return
    yt = service()
    dup = [u for u in channel_uploads(yt) if same_title(title, u['title'])]
    if dup:
        sys.exit(f'already on the channel: https://youtu.be/{dup[0]["id"]} ({dup[0]["title"]}); nothing uploaded')
    it = {'title': title, 'description': desc, 'tags': tags, 'file': str(video), 'case': a.case or ''}
    log(f'long upload started: {video.name} -> {at.isoformat()}')
    r = upload(yt, it, at.isoformat(), c, {})
    vid = r['id']
    log(f'scheduled long {at.isoformat()}: {proj.name} -> https://youtu.be/{vid} ("{title}")')
    from googleapiclient.http import MediaFileUpload
    try:
        t = small_thumb(thumb)
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(t), mimetype='image/jpeg' if t.suffix == '.jpg' else 'image/png')).execute()
        log(f'thumbnail set: {thumb.name}')
    except Exception as e:
        log(f'ERROR thumbnail for {vid}: {str(e)[:300]} (set it by hand in Studio)')
    if a.case:   # the Shorts of this case link to it right away
        E = load(EPS, {})
        E[a.case] = {'video_id': vid, 'title': title, 'fixed': True}
        save(EPS, E)


def cmd_status(a):
    c = cfg()
    F = load(FILA, {'items': []})
    from collections import Counter
    print(dict(Counter(it['status'] for it in F['items'])))
    for it in sorted((x for x in F['items'] if x['status'] == 'scheduled'), key=lambda x: x['publish_at'])[-6:]:
        print(f'  scheduled {it["publish_at"]}  {it["title"]}')
    nxt = plan(c, F, 10)
    print(f'next {len(nxt)} pending:')
    byid = {it['id']: it for it in F['items']}
    for iid, s in nxt:
        print(f'  {s[:16]}  {byid[iid]["title"]}')


def cmd_skip(a, val='skipped'):
    F = load(FILA, {'items': []})
    hit = [it for it in F['items'] if a.id in it['id']]
    for it in hit:
        it['status'] = val
    save(FILA, F); print(f'{len(hit)} item(s) -> {val}')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)
    for k in ('auth', 'scan', 'sync', 'status'):
        sp.add_parser(k)
    r = sp.add_parser('run'); r.add_argument('--max', type=int); r.add_argument('--dry', action='store_true')
    r.add_argument('--at', help='explicit times (ISO, comma-separated), e.g. 2026-12-06T08:00,2026-12-06T20:00')
    sp.add_parser('skip').add_argument('id'); sp.add_parser('unskip').add_argument('id')
    lg = sp.add_parser('longo', help='upload a finished long episode, scheduled')
    lg.add_argument('proj', help="editor project folder (with description.txt, build/*_final.mp4, thumbs/)")
    lg.add_argument('--at', required=True, help='publish time, local ISO, e.g. 2026-12-11T18:00')
    lg.add_argument('--case', help='build_queue.py CASES key (tags + Shorts link), e.g. zodiac')
    lg.add_argument('--dry', action='store_true')
    a = ap.parse_args()
    cfg()
    {'auth': cmd_auth, 'scan': cmd_scan, 'sync': cmd_sync, 'status': cmd_status, 'run': cmd_run, 'longo': cmd_longo,
     'skip': cmd_skip, 'unskip': lambda a: cmd_skip(a, 'pending')}[a.cmd](a)


if __name__ == '__main__':
    main()
