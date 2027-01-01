# CLI reference — `m1_rescue.py`

`m1_rescue.py` is a single-file, Python 3.8+ tool that talks to a Xiaoyi M1 in
BOOT USB mode (`296b:0001`) over pyusb. It is a drop-in rename of the older
`救砖工具.py`: **sub-commands, parameters and exit codes are unchanged**, only
the script name differs (`python m1_rescue.py <sub-command>`).

- Defaults to the browser-based guided console (`serve`) when started without a
  sub-command: `python m1_rescue.py`.
- Terminal wizard instead of the browser: `python m1_rescue.py --cli`.
- Language: interface text follows the system locale; force it with
  `--lang zh` or `--lang en` (both are accepted before or after the sub-command).
- Machine-readable output: `--json` on any sub-command. JSON field names and
  `error_key` values are always English, independent of `--lang`.

Windows: use `py -3 m1_rescue.py ...` or `python m1_rescue.py ...`; Linux and
macOS: `python3 m1_rescue.py ...`. Never run it with `sudo`.

## Sub-commands

| Sub-command | Sends USB data? | Purpose |
|---|---|---|
| `doctor` | no | Environment self-check: OS, Python, pyusb/libusb backend, whether `296b:0001` is enumerated, permission/driver hints. Exits `0` even when the camera is absent (a camera booted in MAIN does not enumerate `296b:0001`); exits `2` only when the environment itself is unusable. |
| `selftest` | no | Gate and frame-construction self-test with in-memory fake devices. Does not import pyusb. Verifies the command whitelist, single-shot final-packet authorization, one-write framing, the verified hex frames and that firmware validation cannot be bypassed. |
| `probe` | yes (read-only frames) | Reads descriptors plus `cmd 4/0x1A` (expects `Ver-BOOTa\0`) and `cmd 1/0x20` (unlock readback; `0x00000000` is normal because `probe` does not unlock), then closes with one `0x06`. |
| `rehearse` | yes (steps 1–5, RAM only) | No-write rehearsal: probe → unlock → readback → first packet → 713 `0x02` continuation packets. Options: `--firmware PATH` (optional; auto-discovered), `--frames N` (default 713), `--dry-run`. The device ends in the data loop, so a manual power-cycle and a fresh BOOT entry are mandatory afterwards. |
| `flash` | yes (steps 1–6, step 6 writes MAIN, irreversible) | Real flash. Without `--confirm-write` it exits `2` before enumerating or opening the device and sends zero bytes. `--firmware PATH` (optional; auto-discovered), `--confirm-write`, `--dry-run`. |
| `bundle` | no | Structured status report (human text plus a `----- JSON -----` section). With `--ai` it posts the report to an OpenAI-compatible endpoint and only prints advice. Options: `--ai`, `--api-base`, `--api-key`, `--model`, `--timeout`. Prints JSON by default. |
| `wizard` | yes (asks first) | Terminal step-by-step guided wizard. Options: `--firmware`, `--lang`. |
| `serve` | yes (only after in-page confirmation) | Localhost browser console. Options: `--port` (default `18633`, automatically moved to a free port if busy), `--no-browser`, `--lang`. |
| `ai` | no directly | Multi-turn AI assistant using your own OpenAI-compatible endpoint. Options: `--api-base`, `--api-key`, `--model`, `--timeout`, `--max-turns`, `--save-config`, `--config`. |

### Firmware discovery and validation

`--firmware` accepts a `firmware.bin` file **or the official `3.2-cn.zip`
archive directly** (the zip member `firmware.bin` is read and verified without
manual extraction), or `-` is not accepted. When `--firmware` is omitted,
`rehearse`, `flash`, `wizard` and `serve` look for a single official package in
the working directory and next to the script.

Validation is hard-coded and cannot be bypassed:

- size must be exactly `11,704,832` bytes,
- SHA-256 must be `92b3f1fda39e37351432d19d0167879f477eb71713a8fbc94b3ba2141ca404e4`,
- `3.2-f3` (prefix `c3fbfc88…`), `3.1-cn` and any modified package are refused,
- there is no `--force` flag.

### Confirmation gate

- `flash` requires `--confirm-write`; without it the tool exits `2` and sends
  nothing.
- The terminal wizard requires the user to type `YES` in capitals (Enter alone
  is not enough).
- The browser console requires a checkbox plus a second confirmation dialog.
- Nothing is ever flashed automatically when a camera is plugged in.

### `--preview-state {ready,progress,writing,success,error}`

Only for taking UI screenshots of `serve`. It never touches USB. It is not part
of any user-facing guide.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | success |
| `1` | general failure |
| `2` | usage error, non-official firmware package, missing dependency, or safety-gate refusal (including `flash` without `--confirm-write`) |
| `3` | device `296b:0001` not found |
| `4` | communication / protocol error (timeout, unexpected byte, checksum or sequence mismatch) |
| `5` | cannot open the device (permissions, or WinUSB driver not bound) |

Interface language never changes an exit code. The same scenario returns the
same code under `--lang zh` and `--lang en`.

## `bundle --ai`

```bash
python m1_rescue.py bundle --ai --api-base https://api.openai.com/v1 --model gpt-4o-mini
```

- `--api-base` defaults to `OPENAI_BASE_URL` / `OPENAI_API_BASE`, else
  `https://api.openai.com/v1`.
- API key resolution order: `--api-key`, then `YI_M1_AI_API_KEY`, then
  `OPENAI_API_KEY`; with none of them and an interactive terminal the tool uses
  a hidden `getpass` prompt.
- `--model` defaults to `OPENAI_MODEL`, else `gpt-4o-mini`; `--timeout` default
  60 s.
- Responses are printed only; the tool never parses them into commands and never
  executes anything.

## `ai` — multi-turn assistant (AI-2)

```bash
python m1_rescue.py ai --api-base https://api.openai.com/v1 --model gpt-4o-mini --max-turns 20
```

- Each turn the model may request one tool. The request is shown locally first
  and only runs after the user types `y`.
- Tool whitelist: `doctor`, `probe`, `bundle`, `rehearse`. `rehearse` still needs
  its own confirmation because it sends 717 frames (RAM only).
  `flash` is never available to the AI — the AI can only explain the state and
  suggest next steps; the human confirms the flash in the browser console or
  the terminal wizard.
- `--save-config` stores `api_base` and `model` only, never the key. Keys are
  redacted in logs and in the troubleshooting card.
- Without any API key the free path still works: copy the prompt from the README
  into any free AI chat, or use the "copy troubleshooting card for AI" button on
  the error page.
