# AI desktop bot

Type a command and the bot does it on your Windows PC. Simple commands run
instantly; anything else is planned by Google's Gemini.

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
venv\Scripts\python bot.py
```

Add `--yes` to skip the confirmation questions.

## Commands

| Command | What happens |
| --- | --- |
| `open notepad`, `open youtube.com` | Opens an app or website |
| `search python tutorials` | Google search |
| `type hello in notepad` | Types text |
| `press ctrl+s` | Key press |
| `scroll down`, `wait 2`, `volume mute` | As written |
| anything else | Gemini plans the steps and you approve them |
| `see <task>` | Screen mode: Gemini looks at the screen and clicks |
| `help`, `exit` | Help, quit |

Join instant commands with `and` or `then`.

## Safety

- Stop a task with Ctrl+C in the terminal, or move the mouse into a screen corner.
- Only the programs in `APPS` (in `bot.py`) can be opened.
- Screen mode sends screenshots to Google. Close anything private first.
- Screen mode asks once, then acts on its own. Watch it while it runs.

## Settings

- Models: set `GEMINI_MODELS` to a comma-separated list.
  `venv\Scripts\python list_models.py` shows what your key can use.

## Tests

```powershell
venv\Scripts\python -m unittest -v
```
