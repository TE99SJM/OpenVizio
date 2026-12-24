# OpenVizio

A simple, self-hosted home screen for Vizio SmartCast TVs. OpenVizio grew out of the Family TV project and provides large app tiles, remote navigation, and a customizable Home layout.

It runs on a separate Docker host and communicates with the TV over the local network. It does not replace TV firmware. OpenVizio is independent of, and not endorsed by, Vizio.

## Status

The current source has been imported from the supplied project archive. This is a prototype, developed for a Vizio V505-H1; compatibility with other models is unverified. The app and container retain the `Family TV` / `family-tv` names.

**Casting safety:** this branch retains the YouTube casting fix: the monitor does not redirect the ambiguous app ID 1 / namespace 5. The slideshow is local to the launcher and does not change the TV’s active app. Physical TV behavior still needs testing.

## Features

- Large application tiles and an All Apps screen with search.
- Arrow/Select/Back remote navigation and mouse interaction.
- Show/hide, rename, and reorder Home tiles.
- Layout preferences saved in the current browser's local storage.
- A bundled catalog of 343 app entries with externally hosted icons.
- Server-side app launching and an automatic Home redirect monitor.

The catalog is a bundled snapshot, not a live discovery service or a guarantee that every listed app is installed, available, or launches on every TV. Live TV and HDMI tiles are currently placeholders: selecting them reports that input switching is not connected yet.

## Requirements

- Docker Engine with Docker Compose.
- A compatible Vizio SmartCast TV reachable from the Docker host.
- An existing TV pairing token. A pairing utility is not included.
- A host address reachable by the TV on port 3040.

## Setup

The example IP addresses below are documentation placeholders. Replace them with your own addresses.

1. Clone the repository:

   ```bash
   git clone https://github.com/TE99SJM/OpenVizio.git
   cd OpenVizio
   ```

2. Create a local configuration:

   ```bash
   cp .env.example .env
   ```

   Edit `.env` with your TV IP, paired token, and the URL the TV can use to reach the Docker host:

   ```dotenv
   VIZIO_HOST=192.0.2.10
   VIZIO_TOKEN=replace_with_your_paired_tv_token
   FAMILY_TV_URL=http://192.0.2.20:3040/
   ```

   `VIZIO_HOST` must be an IP address. `FAMILY_TV_URL` must use a host address reachable from the TV, not localhost. Keep `.env` private.

3. Start the service, :

   ```bash
   docker compose up -d --build
   ```

4. Open `http://YOUR_SERVER_IP:3040/` in a browser to inspect the launcher. The redirect monitor attempts to open that page on the TV when it detects Home. Opening the page on a computer does not itself display it on the TV.

5. Check service health and logs:

   ```bash
   curl http://localhost:3040/api/health
   docker compose logs --tail=100 family-tv
   ```

   A healthy HTTP service does not prove TV connectivity, a valid pairing token, or correct Home detection.

## Usage

Use arrows and Select/OK to navigate. Open Customize Home to change tile visibility, names, and order. Use All Apps to search the bundled catalog. Back returns to the previous launcher screen.

Preferences are browser-specific. A desktop browser and the TV browser maintain separate layouts. Clearing browser storage resets the saved layout. App icons are loaded from external URLs and may be unavailable offline.

## Updating and stopping

After changing Python code or the Dockerfile:

```bash
docker compose up -d --build
```

The `web/` directory is mounted read-only into the container. Refresh the page after editing frontend files or the catalog. Recreate the service after changing `.env`:

```bash
docker compose up -d --force-recreate
```

To stop the service and its redirect monitor:

```bash
docker compose stop family-tv
```

Stopping it also stops the web launcher backend.

## Source layout

| Path | Purpose |
| --- | --- |
| `server.py` | FastAPI service and redirect task lifecycle. |
| `home_redirect.py` | Active-app polling and Home redirection. |
| `web/index.html` | Launcher UI, customization, and remote navigation. |
| `web/apps.json` | Bundled application catalog. |
| `Dockerfile` | Python 3.12 container and dependencies. |
| `docker-compose.yml` | Service, configuration, port, and frontend mount. |
| `.env.example` | Placeholder configuration. |
| `*.bak-20261026-212808` | Earlier files supplied in the archive; not used by the container. |
| `archive/2026-10-26/` | Earlier recovered Python snapshots; not used by the container. |

The supplied files were retained, with machine-specific default addresses replaced by documentation placeholders. Compose now reads the TV address and launcher URL from `.env`, along with the token. No playback or redirect logic was changed in this import.

## Validation

Import checks cover Python syntax, JavaScript syntax, JSON catalog structure and unique IDs, plus checks that Docker references the included source files. Docker build/start and physical TV behavior were not tested in this environment. Dependencies in the supplied Dockerfile are unpinned.

## License

No license has been selected. Public availability alone does not grant an open-source license. Third-party app names and externally hosted artwork belong to their respective owners.

## NAS photo slideshow and drive settings

The Home screen opens a full-screen photo slideshow automatically after **three minutes of inactivity** while the launcher is visible. The Slideshow tile opens it immediately. Press a remote key or tap to return to Home. It does not start during native video playback, casting, editing, All Apps, or when the TV/browser is off; it does not wake the TV. The photo interval is configurable (10 seconds by default).

On a phone or PC connected to your private network, open the launcher and select **Settings** (or visit `/settings.html`). Unlock it with a separate settings access token, then select a drive type and folder and click Test & save connection. The connection is shared between devices.

1. Set a strong random `SLIDESHOW_ADMIN_TOKEN` in the existing private .env (for example generate one with `openssl rand -hex 32`).
2. For a host-mounted NAS or USB drive, set `SLIDESHOW_HOST_PHOTOS` to a dedicated photo directory or directory containing multiple mounted photo drives. The Docker bind is read-only. Choose a subfolder using Browse folders.
3. For a direct SMB connection, set `SLIDESHOW_SMB_HOSTS` to a comma-separated allowlist of NAS IPv4 addresses, recreate the container, then choose SMB in Settings. Enter the host, share name, optional relative folder and a read-only SMB username/password. No privileged container or host mount is required for direct SMB. SMB2/3 via smbprotocol is used, not SMB1.
4. Recreate with `docker compose up -d --build`. On the settings page choose a TV-safe folder, enable the slideshow, and test/save. The existing settings .env and service name should remain unchanged except for the incremental parameters above.

Settings are persisted in the private Docker `slideshow-state` volume; any SMB password is stored in the settings file with mode 0600, not in web storage or Git. An administrator with access to that volume can read it. Use a separate read-only NAS account and restrict the share to photos. The settings API requires the token for browsing or changes. As with the original launcher, the displayed photos are accessible to clients on the network that can reach this service; do not expose the launcher publicly or select private folders. Use HTTPS or a trusted encrypted private network for configuring connections. The app never writes to the photo drive.

JPEG, PNG, WebP, GIF and BMP are supported as still images; oversized/malformed files are skipped. Photos are resized for TV display without changing originals. The source scans subfolders up to 2,000 photos, refreshes its index on subsequent requests, and shows a friendly status if disconnected. Native casting and the original layout storage are preserved.

The source update does not deploy itself to a TV. Test with a small dedicated photo folder first.

### Testing the slideshow without a TV

Install the Dockerfile dependencies plus Playwright for browser tests. Run `python -m unittest discover -s tests -v` for API, read-only folder, settings authentication, traversal, SMB configuration and casting-classification checks. The SMB configuration test uses a mocked scan; a real NAS still needs testing.

For the optional browser smoke test, use an isolated temporary folder with three JPEGs in a child folder named Family, a separate test state file, and a disposable settings token:

```bash
TEST_DIR="$(mktemp -d)"
mkdir -p "$TEST_DIR/photos/Family"
python - "$TEST_DIR" <<'PY2'
from PIL import Image
from pathlib import Path
import sys
for i, color in enumerate(("red", "green", "blue")):
    Image.new("RGB", (320,180), color).save(Path(sys.argv[1]) / "photos" / "Family" / f"{i}.jpg")
PY2
VIZIO_HOST=192.0.2.10 VIZIO_TOKEN=test FAMILY_TV_WEB_DIR="$PWD/web" \
SLIDESHOW_ROOT="$TEST_DIR/photos" SLIDESHOW_STATE="$TEST_DIR/state/settings.json" \
SLIDESHOW_ADMIN_TOKEN=demo-token uvicorn server:app --host 127.0.0.1 --port 18440 --lifespan off
```

In a second terminal run `CHROMIUM_PATH=/path/to/chromium python tests/browser_slideshow.py`. The test verifies the mobile drive settings, manual slideshow, three-minute timer, photo advance, remote-key exit, and idle suppression while editing. Stop the fixture server afterwards. Lifespan is disabled only for this fixture to prevent actual TV requests.
