# trofeo-lcd

PC status + Claude / Codex usage dashboard for the **Thermalright Trofeo Vision 9.16"** LCD (USB `0416:5408`, 1920 x 462).

**Website:** https://geniuskey.github.io/trofeo-lcd/

![cards layout](docs/assets/preview-cards.png)

A small Python app that drives the panel directly over USB. It shows CPU, GPU, memory, network and disk stats, and how fast you are using up your Claude Code and OpenAI Codex limits. No vendor software or cloud service needed.

The USB protocol is ported from [haven80/trofeo-lcd-rs](https://github.com/haven80/trofeo-lcd-rs).

## Layouts

Each file in `layouts/` is one dashboard.

| Name | Contents |
|---|---|
| `cards` (default) | Clock, CPU, GPU, memory (RAM, VRAM, drives), network & disk, Claude, Codex as seven cards |
| `ai` | Focused on Claude and Codex usage, with hourly token charts |
| `system` | Hardware only, with 5-minute history graphs |
| `classic` | The original design. Clock, 3x2 metric tiles, Claude and Codex cards |

**ai**

![ai layout](docs/assets/preview-ai.png)

**system**

![system layout](docs/assets/preview-system.png)

**classic**

![classic layout](docs/assets/preview-classic.png)

## Requirements

- Windows 11 (uses the bundled fonts Bahnschrift, Segoe UI Variable, Segoe Fluent Icons)
- Python 3.13+ and [uv](https://docs.astral.sh/uv/)
- Optional: NVIDIA GPU for GPU stats (NVML)
- Optional: Claude Code and/or Codex CLI signed in on the same PC

## Usage

```
uv sync
uv run dashboard.py                   # drive the LCD (rotated 180 degrees by default)
uv run dashboard.py --no-rotate       # if your panel is mounted the other way up
uv run dashboard.py --preview a.png   # save one frame to PNG and exit
```

Run without a console window: `start.vbs`. To start at login, put a shortcut to it in the Startup folder (`Win+R` -> `shell:startup`).

### Choosing a layout

Put a `settings.json` in the project folder. It is re-read when it changes, so edits apply while the app is running. With several layouts, they rotate every `cycle` seconds.

```json
{"layout": "cards,ai", "cycle": 20}
```

Command-line options override `settings.json`:

```
uv run dashboard.py --layout classic
uv run dashboard.py --layout all --preview a.png   # a-cards.png, a-classic.png, ...
```

| Option | Description |
|---|---|
| `--layout NAMES` | Comma-separated layouts or `all` |
| `--cycle SECONDS` | Seconds per layout when several are selected |
| `--preview FILE.png` | Render one frame per selected layout and exit |
| `--no-rotate` | Do not rotate the picture 180 degrees |
| `--interval SECONDS` | Seconds between LCD updates (default: 1; longer gaps may cause the panel to go blank between frames) |

## Reading the screen

- The white tick on each usage bar shows how much of the reset window has passed. If the bar is ahead of the tick, you are using quota faster than it refills.
- If the current pace will hit the limit before the reset, the card shows `limit in ~1h 20m`.
- Red and orange are only used for warnings (RAM, VRAM and drive capacity, GPU temperature, AI limits). High CPU or GPU load does not change color.

## Data sources

- **PC:** psutil, NVML (NVIDIA GPU)
- **Claude:** OAuth token from `~/.claude/.credentials.json` -> `api.anthropic.com/api/oauth/usage` (5-hour, weekly and per-model usage, server severity). Today's hourly tokens from `~/.claude/projects/**/*.jsonl`
- **Codex:** `token_count` events in `~/.codex/sessions/**/rollout-*.jsonl` (rate limits, tokens)

Everything is read locally. The only network call is Claude's usage endpoint.

## Screenshots

The images above use demo data. To regenerate them:

```
uv run docs/screenshots.py
```

## Disclaimer

Independent hobby project, not affiliated with Thermalright, Anthropic or OpenAI.
