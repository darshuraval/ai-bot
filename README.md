# AI desktop bot

An assistant for your Windows PC, powered by Google's Gemini.

## Setup

Run these in PowerShell from this folder.

```powershell
python -m venv venv
```

```powershell
venv\Scripts\python -m pip install -r requirements.txt
```

Set your Gemini API key, then open a new terminal so it takes effect:

```powershell
setx GEMINI_API_KEY "your-key-here"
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
  Approval covers commands, files, apps, mouse/keyboard, and sending file
  contents or screenshots to Google. Declining cancels that task.
- Access remains approved until you exit. `--yes` grants it at startup without
  prompting; only use this if you intend to authorize all of those actions.
- Stop a task with Ctrl+C, or move the mouse into a screen corner.
- Your requests, command results, accessed file contents and screenshots go to
  Google.

## Settings

- Models: set `GEMINI_MODELS` to a comma-separated list.
  `venv\Scripts\python list_models.py` shows what your key can use.

## Tests

```powershell
venv\Scripts\python -m unittest -v
```
