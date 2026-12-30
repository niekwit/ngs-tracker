# Installation

## Requirements

- [Conda](https://docs.conda.io/) (Miniconda or Miniforge recommended)
- Python 3.11

## Install

```bash
git clone https://github.com/niekwit/ngs-tracker.git
cd ngs-tracker

conda create -n ngs-tracker python=3.11 -y
conda activate ngs-tracker
pip install -r requirements.txt
```

## Run

```bash
./run.sh
```

Then open **http://127.0.0.1:5000** in your browser.

## First launch

On first launch you are redirected to the **Settings** page to configure two paths:

| Setting | Description |
|---|---|
| **Database path** | Full path to the SQLite database file (e.g. `/data/ngs.db`) |
| **File storage path** | Directory where uploaded files are saved |

Both values are written to `~/.ngs-tracker/settings.json` and survive re-clones or moves of the repository directory. Database migrations are applied automatically on every startup — no manual steps are ever needed.

## Demo mode

Run NGS Tracker with a pre-seeded demo database to explore the interface without touching your real data:

```bash
./run.sh demo
```

This regenerates `demo.db` in the repository directory on every invocation (using realistic fictional data: research groups, researchers, projects, and workflow runs), then starts the server pointing at that database. Demo mode keeps its own settings, API key, change log and caches in `~/.ngs-tracker-demo/`, so your real settings in `~/.ngs-tracker/` are not read or modified. Demo snapshots are never synced to an rclone remote.

The demo database includes all workflow systems (Snakemake, Nextflow, CWL, Other), all run statuses, sample sheets, config files, backup records, tags, and Markdown notes — useful for screenshots and documentation.

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `NGS_PORT` | `5000` | Port to listen on |
| `NGS_HOST` | `127.0.0.1` | Bind address — use `0.0.0.0` to expose on the local network |
| `NGS_PASSWORD` | none | Password for the web interface, see [Access from other computers](#access-from-other-computers) |
| `NGS_SECRET_KEY` | a fixed value in the source code | Key that signs the session cookie. Set it to a long random value if other computers can connect. |
| `NGS_SETTINGS_DIR` | `~/.ngs-tracker` | Directory for settings, the change log and caches. The Snakemake client always reads its API key from `~/.ngs-tracker`. |

```bash
NGS_PORT=8080 ./run.sh
```

Three more variables are set by [demo mode](#demo-mode). They are meant for demos and tests:

| Variable | Description |
|---|---|
| `NGS_DB_PATH` | Database to use instead of the one in Settings. This also turns off Slack messages and [settings from the database](settings.md#settings-from-the-database). |
| `NGS_STORAGE_PATH` | Directory for uploaded files, instead of the one in Settings |
| `NGS_SNAPSHOT_DIR` | Directory for snapshots, instead of the one in Settings. This also turns off the rclone sync. |

## Internet access

NGS Tracker runs on your own computer, but parts of it need the internet:

| Connection | Made by | Used for | Without it |
|---|---|---|---|
| `cdn.jsdelivr.net` | Browser | Layout, icons, charts, and formatted notes | Pages work, but without layout and charts, and notes are shown as typed |
| `api.github.com` | Browser | Release tags of workflows with a GitHub URL | The tag list stays empty |
| `api.crossref.org` | Server | Journal names on the [Statistics](stats.md#publications-per-journal) page. The DOIs of published projects are sent. | Journals are missing |
| `slack.com` | Server | [Slack notifications](settings.md#slack-notifications), if enabled | Nothing is posted |

If rclone is configured, snapshots are also synced to its remote.

## Access from other computers

By default NGS Tracker only accepts connections from the computer it runs on. With `NGS_HOST=0.0.0.0` other computers can connect too. NGS Tracker has no user accounts, so without a password anyone on the network can view, change and delete everything. Set a password with `NGS_PASSWORD`:

```bash
NGS_HOST=0.0.0.0 NGS_PASSWORD='choose-a-password' ./run.sh
```

The browser asks for a user name and password; the user name can be anything. The [REST API](api.md) keeps using its API key instead.

Without a password, NGS Tracker shows a warning at startup, and the **Settings** page hides the API key from other computers.

```{warning}
The connection is not encrypted, so the password and API key can be read by others on an untrusted network. Use an SSH tunnel (`ssh -L 5000:127.0.0.1:5000 user@server`) or a reverse proxy with HTTPS instead. A reverse proxy on the same computer makes every visitor look local, so always set a password behind one, and let it pass on the original `Host` header.
```

Requests that another website sends through your browser are blocked, so visiting a malicious page cannot change your data.

## Troubleshooting

### `ModuleNotFoundError: No module named 'flask'` after installing

Your shell's `pip` may not belong to the `ngs-tracker` conda env (e.g. a Homebrew or system Python shadows it on `PATH`). Check with `which pip` — if it doesn't point inside `.../envs/ngs-tracker/`, reinstall using the env's Python explicitly instead of the bare `pip` command:

```bash
conda run -n ngs-tracker python -m pip install -r requirements.txt
```

### macOS: browser shows "HTTP ERROR 403 — Access ... was denied" on port 5000

On macOS Monterey and later, **AirPlay Receiver** (part of Control Center) listens on port 5000 by default and intercepts the request before it reaches NGS Tracker, returning a 403 instead of your app's page. Either:

- Run NGS Tracker on a different port: `NGS_PORT=5050 ./run.sh`, or
- Disable AirPlay Receiver in **System Settings → General → AirDrop & Handoff**.
