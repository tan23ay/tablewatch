# TableWatch

Live table status and phone alerts for restaurants, read from the CCTV they already have.

Live site: https://tablewatch-one.vercel.app ([demo](https://tablewatch-one.vercel.app/demo/))

- **Green** tables are free, **red** are seated with a running timer, **amber** need cleaning.
- The owner's phone or laptop gets an alert when guests wait too long for a waiter, or a table sits uncleaned.
- A waitlist, a queue counter and a weekly footfall report with suggested staffing.

## How it fits together

```
CCTV cameras / DVR --RTSP--> connector (PC in the restaurant) --HTTPS--> website + database --> owner's phone, laptop
```

| Folder | What it is |
| --- | --- |
| `connector/` | Runs in the restaurant. Reads the cameras, finds people, works out table states. |
| `server/`, `api/` | Cloud API: accounts, pairing, live state, alerts. Runs on Vercel. |
| `public/` | The website. `public/demo/` is a simulation that needs no camera. |

Camera addresses and passwords stay on the restaurant's PC. The cloud receives table states and, only while somebody has the dashboard open, still pictures with detected heads pixelated. Only the newest picture per camera is kept.

## Connect a restaurant

1. Create an account on the site with an invite code.
2. On a Windows PC on the same network as the cameras, install [Python](https://www.python.org/downloads/) 3.11 or newer, download this repository, and double-click `connector/start.bat`. On Mac or Linux: `pip install -r requirements.txt`, then `python connector.py setup` and `python connector.py run` inside `connector/`.
3. Enter the site address, a pairing code from the site's Setup page, and the camera's IP address and password. Hikvision, Dahua, CP Plus and Tapo are built in; any other camera works with its RTSP address.
4. On the Setup page, tap the corners of each table's area and turn on alerts on each phone.

`python connector.py test` shows what the detector sees on each camera.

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

```
pip install -r requirements.txt uvicorn pytest httpx
python tools/dev.py        # http://localhost:8766, invite code dev-invite, SQLite
python -m pytest tests
```

## Limits

- Detection counts people; it cannot recognise staff. An extra person who stands at a table briefly and leaves is taken as the waiter. Staff can correct any table with a tap.
- Guests hidden behind others or far from the camera can be missed, and people who are not detected are not pixelated.
- Pictures refresh about every 3 seconds. This is not a video stream.
- Tell guests and staff that cameras are analysed, and check local privacy law before use.

The people detector is [YOLOX-S](https://github.com/Megvii-BaseDetection/YOLOX) (Apache 2.0), downloaded on first run.
