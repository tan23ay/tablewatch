# TableWatch

Table service monitoring for restaurants, using the CCTV they already have.

Live site: https://tablewatch-one.vercel.app ([demo](https://tablewatch-one.vercel.app/app.html?demo))

- Shows which tables are free, seated, waiting for a waiter or need cleaning, with a running time for each.
- Alerts the owner's phone or computer when guests wait too long or a table stays uncleaned.
- Keeps a waiting list, counts a queue at the door, and reports guests by hour with suggested staffing.

## How it fits together

```
CCTV cameras / DVR --RTSP--> connector (PC in the restaurant) --HTTPS--> website + database --> owner's phone, laptop
```

| Folder | What it is |
| --- | --- |
| `connector/` | The app for the restaurant's PC. Finds and reads the cameras, detects people, works out table states. |
| `server/`, `api/` | Cloud API: accounts, pairing, live state, alerts. Runs on Vercel. |
| `public/` | The website. `app.html?demo` runs on sample data. |

Camera addresses and passwords stay on the restaurant's PC. The cloud receives table states and, only while somebody has the dashboard open, still pictures with detected heads pixelated. Only the newest picture per camera is kept.

## Set up a restaurant

1. Create an account on the site with an invite code.
2. On a Windows PC on the same network as the cameras, open [TableWatch.exe](https://github.com/tan23ay/tablewatch/releases/latest/download/TableWatch.exe). Press **Connect to my account**, then **Find cameras**.
3. On the site's Setup page, press **Find tables automatically**, check the result, and turn on alerts on each phone.

The PC links to the account by approval in the browser, so there is no code or key to type. The app stores its settings in `%LOCALAPPDATA%\TableWatch`.

The app is not code-signed yet, so Windows may show "Windows protected your PC" the first time. Choose **More info**, then **Run anyway**.

On Mac or Linux: `pip install -r connector/requirements.txt`, then `python connector/connector.py`.

## Deploy your own

1. Import this repository into Vercel.
2. Add a Postgres database (Storage tab, for example Neon). It must set `DATABASE_URL`. Tables are created on first use.
3. Set `INVITE_CODE`, the code customers need to create an account. Without it, sign-ups are closed.

To reset a customer's password: `DATABASE_URL=... python tools/reset_password.py owner@example.com`

## Run it with Docker

Runs the website and its own Postgres database on one computer or server. Accounts, tables and visit history are kept in the `tablewatch_data` volume, so they survive restarts and updates.

```
python tools/docker_env.py          # once: creates .env with a password and invite code
docker compose up -d --build        # http://localhost:8080
```

Back up and restore:

```
docker compose exec -T db pg_dump -U tablewatch --clean --if-exists tablewatch > backup.sql
docker compose exec -T db psql -q -U tablewatch tablewatch < backup.sql
```

`docker compose down` keeps the data; adding `-v` deletes it. Phone alerts need HTTPS on any address other than localhost, so put a proxy such as Caddy in front before giving it to customers. The Vercel site cannot use this database unless you host it somewhere reachable from the internet.

## Develop

Pushing a tag such as `v1.0.1` builds the Windows app and publishes it as a release.

```
pip install -r requirements.txt uvicorn pytest httpx
python tools/dev.py        # http://localhost:8766, invite code dev-invite, SQLite
python -m pytest tests
```

## Limits

- Detection counts people; it cannot recognise staff. Staff tap **Waiter arrived** when a table has been served, otherwise the alert goes out.
- Guests hidden behind others or far from the camera can be missed, and people who are not detected are not pixelated.
- Pictures refresh about every 3 seconds. This is not a video stream.
- Tell guests and staff that cameras are analysed, and check local privacy law before use.

### Accuracy so far

Checked by eye once a minute against four recordings (70 minutes, three tables) from one ceiling-height CCTV camera in a busy cafe area, asking whether each table was occupied or empty:

| Recording | Correct |
| --- | --- |
| 1 and 2, used while improving the rules | 72 of 79 (91%) |
| 3, one rule was added after seeing it | 42 of 57 (74%) |
| 4, never used for adjustments | 52 of 55 (95%) |

The complete app and website, run in real time on the first 15 minutes of recording 4, matched 36 of 41 checks (88%). All three waiting alerts were raised 5 minutes after guests sat down.

A second check used the 43-second, six-table [sample clip](https://www.youtube.com/watch?v=KqL5ymW3foI) from Murtaza's Workshop. TableWatch gave the same final result as the author's own system: two guests at table 3, four at table 4, the other four free. The clip is short and tidy, so this is a basic check rather than a measure of accuracy. To cover the 25-second seating rule and the waiting alert, its last seconds were repeated. `tests/test_sample_clip.py` replays the detected positions; the footage is not included.

Known gap: staff who stay at an empty table for more than about 25 seconds, for example to clean it, can be counted as guests.

Most mistakes were tables shown as seated after guests had left, when people stood close by. Results depend heavily on the camera angle and on marking each table tightly. Repeat this check at every new site.

The recordings come from the [MEVA dataset](https://mevadata.org) by Kitware Inc. and IARPA (CC BY 4.0) and are not included here.

The people detector is [YOLOX-S](https://github.com/Megvii-BaseDetection/YOLOX) (Apache 2.0), included in the Windows app.
