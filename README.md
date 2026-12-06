# NSS JEE Cell Portal

An online test-series portal for JEE preparation (Physics, Chemistry, Mathematics).

- **Students** take timed exams (single correct, multiple correct with partial marking, numerical) and see their results, rank and per-question time analysis.
- **Volunteers** design question papers and save them as drafts.
- **Admin** reviews volunteer papers, publishes them into a quiz slot, and sees all results and rankings.

It is a plain Python server with an SQLite database. There is nothing to install apart from Python itself.

---

## Roles

| Role | What they can do |
|------|------------------|
| **Student** | Registers on the site. Attempts live quizzes. Sees score, rank, solutions and scorecard **only after the quiz end time**. |
| **Volunteer** | Created by the admin. Designs papers (one by one, or by JSON/CSV upload), saves drafts, submits them for review. Cannot publish, set dates, or see students and results. |
| **Admin** | Creates volunteer accounts. Reviews papers, publishes them to a quiz slot (start, end, duration) or returns them with a note. Sees all results, rankings and candidates. |

### Paper workflow

```
Volunteer creates paper (DRAFT)
        |
        v  Submit for Admin Review
   AWAITING REVIEW  ---- Return with note ----> back to DRAFT
        |
        v  Admin: Publish to Slot (start / end / duration)
   PUBLISHED  ->  UPCOMING -> LIVE -> ENDED  ->  results unlock for students
```

---

## Files and what each one does

| File | Purpose |
|------|---------|
| `app.py` | **The server. This is the file you run.** Web server, all API routes, scorecards, CSV export, automatic cleanup. |
| `db.py` | Creates and upgrades the SQLite tables on startup. |
| `auth.py` | Password hashing, login sessions and cookies. |
| `scoring.py` | Grades answers and calculates rankings and percentiles. |
| `index.html` | The page shell for the website. |
| `app.js` | The whole front-end (student, admin and volunteer screens). |
| `styles.css` | All styling. |
| `jee_portal.db` | The SQLite database (created automatically if missing). **Do not commit this.** |

---

## Requirements

- **Python 3.10 or newer.**
- No `pip install` needed. The project uses only the Python standard library.

---

## Setup and first run

### 1. Folder layout

`app.py` serves the website from a folder called **`static`** next to it. Put the three front-end files there:

```
your-project/
├── app.py
├── db.py
├── auth.py
├── scoring.py
├── README.md
└── static/
    ├── index.html
    ├── app.js
    ├── styles.css
    └── logos/            (optional: logo images used by index.html)
```

The `uploads/` folder (question diagrams) and `jee_portal.db` are created automatically on first run.

### 2. Start the server

```bash
python3 app.py
```

Then open **http://127.0.0.1:8080** in your browser.

On the first run with no database, the server:
1. creates `jee_portal.db` with all the tables, and
2. creates **one admin account** (and nothing else, no demo data).

Default first admin login:

```
Email:    admin@jeeportal.in
Password: Admin@123
```

**Change this password straight away** with the *Password* button in the top bar. Or set your own before the first start (see below).

### 3. Your `index.html` must contain these elements

`app.js` draws everything into these ids, so they must exist in `static/index.html`:

```html
<header id="top-nav">
  <nav id="nav-links"></nav>
  <div id="nav-user"></div>
</header>
<main id="main-content"></main>
<div id="modal-root" class="modal-backdrop hidden"></div>
<div id="toast-root" class="toast-container"></div>

<link rel="stylesheet" href="./styles.css">
<script src="./app.js"></script>
```

> If your `index.html` still mentions Supabase, `config.js`, `api.js` or a "Setup Required" banner, that is leftover from an older version. This portal does not use Supabase, so those lines can be removed.

---

## Configuration (environment variables)

All optional. Set them before starting, for example `PORT=9000 python3 app.py`.

| Variable | Default | Meaning |
|----------|---------|---------|
| `PORT` | `8080` | Port the server listens on. |
| `HOST` | `127.0.0.1` | Use `0.0.0.0` to accept connections from other machines. |
| `JEE_DB_PATH` | `./jee_portal.db` | Where the database file lives. |
| `JEE_UPLOADS_DIR` | `./uploads` | Where question diagrams are stored. |
| `JEE_ADMIN_EMAIL` | `admin@jeeportal.in` | Email of the first admin (only used when the database is empty). |
| `JEE_ADMIN_PASSWORD` | `Admin@123` | Password of the first admin (only used when the database is empty). |
| `JEE_ENV` | (empty) | Set to `production` to get a warning if the default admin password is still in use. |
| `JEE_COOKIE_SECURE` | (empty) | Set to `1` to mark login cookies `Secure` (use when served over HTTPS). |
| `JEE_DEBUG` | (empty) | Set to any value to enable extra debug output. |

Example for a first start with your own admin:

```bash
JEE_ADMIN_EMAIL=you@school.in JEE_ADMIN_PASSWORD='Str0ngPass1' python3 app.py
```

---

## How to use it

### Admin
1. Log in with the admin account.
2. Open the **Volunteers** tab -> **+ Add Volunteer**. Enter name, email and a temporary password (min 8 characters, 1 uppercase, 1 digit) and give those details to the volunteer yourself. The portal does not send emails.
3. When a volunteer submits a paper, an "awaiting your review" banner appears on **Papers & Upload**. Open the paper, check the questions, then either:
   - **Publish to Slot**: choose when the quiz opens, closes and how long it lasts, or
   - **Return to Volunteer**: send it back with a note saying what to fix.
4. After a quiz ends, use **Results & Rankings** to see rankings and export CSV.

Admins can also create and publish papers directly, without a volunteer.

### Volunteer
1. Log in with the account the admin gave you. You land on **My Papers**.
2. **+ Design New Paper**, then add questions one by one or upload a JSON/CSV file.
3. When it is ready, click **Submit for Admin Review**. You can **Withdraw** it to edit again, and admin feedback appears on the paper if it is returned.

### Student
1. Create an account with **Create Account** on the home page.
2. Attempt quizzes from **My Quizzes** while they are live.
3. After submitting you see a confirmation. **Scores, ranks and solutions unlock when the quiz end time passes**, then show under **Past Results**.

---

## Upgrading an existing database

If you already have a `jee_portal.db` from an earlier version:

1. **Make a backup copy first.**
2. Replace the Python and front-end files and start the server.

The database upgrades itself on startup: the volunteer role and paper-status columns are added, your users are kept, and papers that were published stay published.

---

## Automatic cleanup

The server runs a cleanup once at startup and then every 6 hours. It removes:

- expired login sessions,
- question images no question uses any more (only if older than 24 hours),
- old login-attempt records kept in memory,
- the leftover SQLite log file (`jee_portal.db-wal`) is shrunk.

It never deletes quizzes, questions, attempts, answers or users. The timings are `CLEANUP_INTERVAL_S` and `ORPHAN_IMAGE_MIN_AGE_S` near the end of `app.py`.

---

## Deploying on a server

1. Copy the files to the server with the layout above, and make sure Python 3.10+ is installed.
2. Run it on the loopback address and put a reverse proxy (nginx, Caddy) with **HTTPS** in front:

   ```bash
   HOST=127.0.0.1 PORT=8080 JEE_ENV=production JEE_COOKIE_SECURE=1 \
   JEE_ADMIN_PASSWORD='Str0ngPass1' python3 app.py
   ```

   The proxy should forward the header `X-Forwarded-Proto: https`.
3. Keep it running with a service manager such as `systemd`, for example:

   ```ini
   [Unit]
   Description=NSS JEE Cell Portal
   After=network.target

   [Service]
   WorkingDirectory=/opt/jee-portal
   Environment=HOST=127.0.0.1 PORT=8080 JEE_ENV=production JEE_COOKIE_SECURE=1
   ExecStart=/usr/bin/python3 app.py
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```
4. Back up `jee_portal.db` and the `uploads/` folder regularly.

---

## Git tips

Do not commit the database, uploads or caches. Add this `.gitignore`:

```
jee_portal.db
jee_portal.db-wal
jee_portal.db-shm
uploads/
__pycache__/
*.pyc
```

---

## Security notes

- Change the default admin password.
- Serve over HTTPS in production and set `JEE_COOKIE_SECURE=1`.
- Volunteers cannot self-register: only the admin can create them.
- There is currently no "forgot password" feature. If someone forgets their password, the admin has to remove and re-create the volunteer account (their papers stay).
- Login and registration are rate-limited per IP address.

---

## API overview

All routes are under `/api` and use cookie sessions plus a CSRF header (`X-CSRF-Token`).

| Area | Routes |
|------|--------|
| Auth | `/api/auth/register`, `login`, `logout`, `me`, `change-password`, `csrf` |
| Student | `/api/quizzes`, `/api/quizzes/{id}/start`, `/api/attempts/{id}/save`, `submit`, `result`, `download`, `/api/attempts/mine` |
| Volunteer | `/api/volunteer/overview`, `/api/volunteer/quizzes/{id}/submit`, `withdraw` |
| Paper editing (admin and volunteer) | `/api/admin/quizzes`, `/api/admin/quizzes/{id}`, `.../questions`, `.../upload-paper`, `/api/admin/questions/{id}`, `/api/admin/upload-image` |
| Admin only | `/api/admin/overview`, `.../publish`, `.../return`, `.../results`, `.../results/export`, `/api/admin/students`, `/api/admin/volunteers` |

Volunteers can only reach their own draft papers on the shared paper-editing routes.
