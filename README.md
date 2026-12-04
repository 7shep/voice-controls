# voice-controls

**Say "Hey Claude, …" and a [Claude Code](https://claude.com/claude-code) agent starts working, without alt-tabbing out of your game or walking back to your desk.**

I wanted to hand off tasks while mid-match, or from across the room with headphones in. This listens on your mic, picks out requests that start with "Hey Claude", and runs each one as a headless Claude Code agent. When the agent finishes, it reads you a one-sentence summary of what it did.

| You say | What happens |
| --- | --- |
| "Hey Claude, …" | A headless Claude Code agent (`claude -p`) runs that prompt with no window |
| "Hey Claude, also …" | Continues the last voice agent, with its conversation |
| "Hey Claude, note / idea / to-do …" or "remind me to …" | Appended to a markdown inbox file |
| "Hey Claude." *(pause)* | Chime, then your next sentence (within 8 s) is the request |
| "Hey Claude, show me …" or "pull up …" | The open Brain page runs that question through its Ask view |
| "Hey Claude, pin that" / "go back" / "all panels" | The open Brain page pins the panels it built, returns to Today, or shows all panels |
| "Hey Claude, agent …" or "task …" | Always starts an agent, even when Brain is the default |
| "Hey Claude, stop" / "never mind" | Does nothing (a quick way out after a mis-trigger) |

With `"default_route": "brain"`, any other request goes to the open Brain page instead of an agent. Add
`"speak": false` and nothing is read aloud: agents' results show under Brain's ask bar instead.

## How it works

```
mic ─► WebRTC VAD + openWakeWord "hey claude" model ─► Whisper on that utterance: "hey claude"? ─► claude -p "<request>"
          │                  │ didn't fire                       │ no (false trigger)                    │
     30 ms frames,        dropped, never transcribed       dropped, never logged         one-sentence summary read aloud
     ~4% of one core                                                                      when the agent finishes
```

- **Local speech recognition.** [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (`base.en`, int8, 2 CPU threads) runs on the CPU, so the GPU stays with the game. Audio never leaves your machine; only the request text goes to Claude.
- **Cheap while you talk to your squad.** A small [openWakeWord](https://github.com/dscripka/openWakeWord) model listens for "hey claude" on every frame (about 4% of one core, 0.25% of a 16-thread CPU). Whisper runs only after it fires, on that utterance (from 1.5 s before the wake word to the next pause), and the transcript must still start with "hey claude", so a false trigger does nothing. Without a wake model (`wake_model` unset), Whisper checks the first 3 seconds of every phrase instead. That costs nothing in silence but most of a core during constant voice chat (measured: 79% of one core vs 3% with the wake model).
- **Doesn't break your game.** Agents run headless with no window, so nothing takes focus. You can run several at once. Each session is saved, so `claude --resume` opens one later if you want the details.
- **Tolerates mishearings.** "Hey cloud" and "hey clawed" count as the wake phrase. Agents are told the request was dictated, so they ask instead of guessing at a misheard word.

## Requirements

- Windows 10/11 (the chimes and speech use Windows APIs)
- Python 3.9+
- [Claude Code](https://claude.com/claude-code), installed and logged in (`claude` on PATH)
- A microphone

## Setup

```powershell
git clone https://github.com/7shep/voice-controls
cd voice-controls
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python voice.py --list-devices      # find your mic
copy config.example.json config.json             # then edit it (optional)
.venv\Scripts\python voice.py                    # try it in the foreground (Ctrl+C to stop)
powershell -ExecutionPolicy Bypass -File install-startup.ps1   # then: always on, from sign-in, no window
```

Then train the wake-word model (below) for low CPU use while you talk; without it, everything still works, at a higher CPU cost. The first run downloads the Whisper model (~150 MB). Only one listener runs at a time. To stop the background one, run `.venv\Scripts\python voice.py --stop`. To undo the sign-in launch, delete "Voice controls" from `shell:startup`.

## Config

`config.json` (ignored by Git) overrides any key in `DEFAULTS` at the top of `voice.py`. `~` works in paths.

- `claude_cwd`: the folder agents start in, usually your main project. Defaults to your home folder.
- `inbox`: the markdown file for note/idea/to-do captures. Defaults to `inbox.md` next to `voice.py`.
- `input_device`: device index or name substring, such as `"Headset"`. Defaults to the system mic.
- `permission_mode`: defaults to `"auto"`. A headless agent can't ask you for approval, so auto mode's safety checks approve or block each action, and anything that would need a prompt is refused. Use `"acceptEdits"` to allow file edits only, or `null` for your normal setting (headless, that usually means read-only).
- `wake_model`: path to your `hey_claude.onnx` (relative to `voice.py`). Unset: Whisper checks every phrase, which costs more CPU.
- `wake_threshold`: wake model score (0–1) that counts as "hey claude", default 0.5. Lower it if it misses you; raise it if `voice.log` often says "wake model fired but the transcript had no wake phrase".
- `whisper_model`: `tiny.en` is lighter, `small.en` is more accurate. `whisper_threads` caps CPU use.
- `agent_timeout_s`: how long an agent may run. Defaults to 30 minutes.
- `vad_aggressiveness`: 0–3, default 3. Lower it if quiet speech is missed.
- `brain_queue`: where page commands for the open Brain page are written. Defaults to `~/.config/brain/voice.json`.
- `default_route`: `"claude"` (default) starts an agent for anything that isn't a capture or page command; `"brain"` asks the open Brain page instead.
- `speak`, `silence_ms`, `follow_window_s`: see `voice.py`.

### Training the "hey claude" wake-word model

openWakeWord trains a custom model from synthetic speech. Its training uses Piper text-to-speech, which runs only on Linux, so use its free Google Colab notebook (about an hour, no local setup):

1. Open the [openWakeWord training notebook](https://colab.research.google.com/drive/1q1oe2zOyZp7UsB3jJiQ1IFn8z5YfjwEb?usp=sharing) and sign in to Google.
2. **Runtime → Change runtime type → T4 GPU.**
3. Set the target wake word to `hey claude`. If the notebook's sample clip mispronounces it, try `hey clawd`. Leave the other settings at their defaults.
4. **Runtime → Run all**, then download the `.onnx` file it produces from the Files panel on the left.
5. Save it as `hey_claude.onnx` next to `voice.py`, set `"wake_model": "hey_claude.onnx"` in `config.json`, and restart the listener (`.venv\Scripts\python voice.py --stop`, then start it again).

On the first start with a wake model, openWakeWord downloads its shared feature models (~7 MB).

### Using it with Brain

Captures are written as `- 2026-10-28 14:05 · note · text`, the same line format as the inbox of [Brain](https://github.com/7shep/newbrain), a personal notes app. To make voice captures land in your Brain inbox and agents start in your Brain checkout, set:

```json
{ "inbox": "~/newbrain/personal-notes/inbox.md", "claude_cwd": "~/newbrain" }
```

Page commands ("show me …", "pin that", "go back", "all panels") are not sent to an agent. They are written to `brain_queue` (default `~/.config/brain/voice.json`, the last 10 requests), and every open Brain tab picks them up within a couple of seconds and acts on each one once. Brain only reads that file; it never needs Brain's token.

## Testing without a mic

```powershell
.venv\Scripts\python voice.py --dry-run --text "hey claude, note buy milk"   # routing only
.venv\Scripts\python voice.py --dry-run --wav clip.wav                       # 16 kHz mono WAV through Whisper
py -m unittest discover -s tests                                             # parsing/routing tests, no deps needed
```

## Things to know

- **Bluetooth headphones:** while any app holds a Bluetooth headset's mic open, Windows switches it to the Hands-Free profile, and game audio drops to low-quality mono. With this always listening, that's all the time. Use a separate mic or a 2.4 GHz dongle if you can.
- **Open mic in Discord:** your squad hears you say "hey claude".
- Agents can edit files and run commands in `claude_cwd`, within what auto mode allows. Point `claude_cwd` at a project you're happy to let a voice request change.
- Requests and agent IDs are logged to `voice.log` (ignored by Git). Speech without the wake phrase is never logged.

## License

[MIT](LICENSE)
