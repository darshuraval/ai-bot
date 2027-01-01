# AI desktop assistant

A Windows PC assistant with selectable hosted and local AI providers.

## Access it from a browser, Mac, or iPhone

The repository also includes a private, installable web companion. It provides
AI chat and conversations synced through its SQLite or PostgreSQL database; it
does not control the computer hosting the service or access your screen or files.
The existing Windows desktop app retains its separate PC-control features.

The web companion uses the provider and model configured by environment
variables. Provider API keys are read only from the server environment and
never saved in the web app's database. Supported provider names are `gemini`,
`openai`, `anthropic`, `openai_compatible`, and `ollama`. A hosted service
cannot reach Ollama running only on your personal computer unless you configure
a secure, reachable endpoint.

In the web sidebar, use **AI MODEL** to choose automatic model selection or
select one available model manually. **Refresh models** fetches the current
provider model list using the server-side API key. Automatic mode starts with
`WEB_MODEL` when configured, then tries available models after model-related
HTTP 400/404/422 errors and remembers a working fallback. Manual mode keeps the
chosen model and does not switch automatically. This preference is shared by
all signed-in devices and stored in the configured database.

### Run locally with Docker

Copy `.env.example` to `.env`, replace the workspace password and session
secret with long random values, and set your provider, model, and provider API
key. Do not commit `.env` or put real keys in source control. Then run:

```sh
docker compose up --build
```

Open `http://localhost:8000`. Docker Compose keeps chat history in its named
`ai-workspace-data` volume. The web app can also run directly with
`python web_app.py` after installing `requirements-web.txt`; set
`AI_DATA_DIR` to a directory that is backed up and persists between restarts.

### Deploy a free web app with Render and Neon

The repository includes a Render Blueprint (`render.yaml`) for a free web
service. Free Render services can sleep while idle, and their local filesystem
is temporary, so connect a Neon PostgreSQL database to keep conversations
across restarts. Web conversations sync through this hosted database; the
Windows desktop app's existing local history remains on that PC.

1. Create a free PostgreSQL project in Neon and copy its connection string,
   including `sslmode=require`.
2. In Render, choose **New > Blueprint**, connect this GitHub repository, and
   deploy the `render.yaml` Blueprint. Enter the requested workspace password,
   Neon `DATABASE_URL`, provider model, and `GEMINI_API_KEY`. Render generates
   the session secret. Keep secrets in Render, never in source files.
3. Wait for the Render service to become healthy. The service is named
   `ai-bot-web`; its expected URL is `https://ai-bot-web.onrender.com` if that
   name is available. Render may require an available alternate service name
   and URL.
4. Open the HTTPS address and sign in with the workspace password.

Free plans have usage limits and may sleep while idle, so allow time for the
first request after the service wakes. Neon and Render enforce their own free
plan limits. Back up important database data.

### Build an Android APK for the hosted web app

The Android app wraps the same HTTPS workspace in a native WebView, so it
shares the web conversations. After deploying the website and creating a
GitHub Release, open **Actions > Build Android APK > Run workflow**. Enter the
deployed HTTPS URL and the existing release version without the `v` prefix
(for example, `1.0.1`). The workflow builds an installable APK and attaches it
as `AIWorkspace-android.apk` to the matching GitHub Release. Download the APK
on Android and approve installation from that source when prompted. This is
direct APK distribution, not Google Play publication.

Without Android signing secrets, the workflow creates a debug-signed APK for
sideloading. For seamless in-place updates, create a private Android release
keystore and add its base64 contents as repository secret
`ANDROID_KEYSTORE_BASE64`, with `ANDROID_KEYSTORE_PASSWORD`,
`ANDROID_KEY_ALIAS`, and `ANDROID_KEY_PASSWORD` as separate repository
secrets. Keep a secure backup of the keystore: losing it prevents signing app
updates. Without a persistent release keystore, Android may require
uninstalling the previous debug APK before installing a later build.

### Deploy on another hosting provider

Use the included `Dockerfile` on a host that supports Python containers. Set
`DATABASE_URL` to a PostgreSQL database for durable history, along with
`WEB_APP_PASSWORD`, `WEB_SESSION_SECRET`, `WEB_PROVIDER`, and `WEB_MODEL` in
the host's secret/environment settings, plus the API key for that provider.
Set `WEB_SECURE_COOKIE=true` when served over HTTPS. Without PostgreSQL, make
sure the host has durable storage mounted at `/data` and set `AI_DATA_DIR` to
its mount path. Use HTTPS and back up the database or data directory.

Once published at an HTTPS URL, open it in Safari on iPhone and choose **Share
> Add to Home Screen**. On Mac, use the browser's **Add to Dock** or install-app
option when available. It also works as a regular website on desktop browsers.

### Publish a GitHub release manually

Open **Actions > Publish release > Run workflow**, enter a new version such as
`v1.2.3`, and run it. GitHub Actions builds the Windows `.exe`, publishes the web container to
GitHub Container Registry as `ghcr.io/darshuraval/ai-bot-web:<version>` and
`latest`, and attaches the `.exe` to a GitHub Release. The container image is
not a running website; deploy it to Render or another host using the
instructions above. GitHub may make the new container package private by
default; adjust its package access or configure your host to pull it. Once the
website is deployed, run **Build Android APK** for the same release version to
attach the Android app.

## Setup

Run these in PowerShell from this folder.

```powershell
python -m venv venv
```

```powershell
venv\Scripts\python -m pip install -r requirements.txt
```

## Run

```powershell
venv\Scripts\python desktop_app.py
```

This opens the native Windows interface. The original terminal interface is
still available with `venv\Scripts\python bot.py`.

## Using it

Ask in plain words using the message box. It can answer questions, run
PowerShell, read and write files, open apps and use the screen. It works step
by step, shows its activity, and remembers the conversation until you start a
new one or exit.

On first use, open **Settings** and choose a provider. The app supports Google
Gemini, OpenAI, Anthropic Claude, custom OpenAI-compatible endpoints, and local
Ollama. Enter an API key if required, refresh the model list, choose a model,
and save. Custom endpoints should use an OpenAI-compatible `/v1` API.

**Chat history** reopens saved conversations. In **Settings > Memory**, choose
manual summaries, automatic summaries, or both; the automatic trigger and
estimated context budget are configurable. Saved summaries from other chats
are included with prompts by default; turn this off in Memory settings to keep
conversation context separate. Only summaries are shared, never full transcripts.
Settings and history stay in the main window; deleting a chat or saved key uses
an inline confirmation.

Each assistant answer has a **Copy answer** action. The chat's **More** menu can
copy the latest answer or full conversation, export a text file, and open the
working folder where relative file paths resolve. **Retry** appears after a
failed request. Temporary provider errors are retried automatically. Keyboard
shortcut **Ctrl+Shift+C** copies the chat.

**Settings > Usage** shows locally recorded daily (UTC) and weekly requests and
provider-reported token counts by model. Daily and weekly request warning caps
are configurable per provider/model. Requests continue after a cap and display
a warning. Account-level provider quotas are not fetched; most providers do
not expose them through ordinary model API keys.

Settings, conversation history, memory summaries, and usage data are stored in
the local `data\` folder, which is excluded from Git. API keys entered in
Settings are encrypted for the current Windows user with DPAPI. Environment
variable keys are still supported.

The app only opens a confirmation dialog when requesting full PC access or
when closing during an active task.
The access prompt supports **Y** to allow, **N** or **Esc** to decline, and
Tab/Enter for keyboard navigation. Provider API keys are configured separately
in **Settings**; they are not entered in the access prompt.

```text
You> what is taking up space in my Downloads folder?
You> write a python script that renames my photos by date
You> see why this error is on my screen
```

These run instantly, without the AI: `open notepad`, `open youtube.com`,
`search python tutorials`, `type hello in notepad`, `press ctrl+s`,
`scroll down`, `wait 2`, `volume mute`.

## Safety

- Before the AI first acts, it asks once for full PC access for this session.
  Approval covers commands, files, apps, mouse/keyboard, and sending content
  or screenshots to the selected provider. Declining cancels that task.
- Access remains approved until you exit. `--yes` grants it at startup without
  prompting; only use this if you intend to authorize all of those actions.
- In the terminal interface, Ctrl+C stops a task. Moving the mouse into a
  screen corner triggers the PyAutoGUI failsafe for desktop actions.
- Your requests, command results, accessed file contents and screenshots go
  to the selected provider.

## Settings

Provider credentials entered in the UI are encrypted in `data\credentials.dpapi`.
Model settings are in `data\settings.json`; chats, memory and usage are in
`data\assistant.sqlite3`. To delete app data, exit the app and remove the
specific files in `data\`.

## Tests

```powershell
venv\Scripts\python -m unittest -v
```
