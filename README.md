<p align="center"><img src="assets/banner.png" alt="SonosGlow" width="100%"></p>

SonosGlow is a small Windows app that connects your Sonos to a Logitech RGB keyboard and an Elgato Stream Deck. The keys take their colors from the album cover. The Stream Deck shows the cover and controls the music.

SonosGlow is not made by, or connected to, Sonos, Logitech or Elgato.

## Screenshots

All screenshots use demo mode (`SonosGlow.exe --demo`), which plays invented songs. The keyboard in the app window is a live preview of what SonosGlow sends to the real keyboard.

| Playing | Volume change | Paused |
|---|---|---|
| ![SonosGlow playing a song](docs/app-playing.png) | ![The number row shows the volume while the rest of the keyboard dims](docs/app-volume.png) | ![The keys dim and breathe while paused](docs/app-paused.png) |

**Stream Deck.** These are the images that the plugin sends to the keys. The four Album Art keys share one cover.

| Music keys | Orca keys: starting, started, failed |
|---|---|
| ![Stream Deck with album colors](docs/streamdeck-playing.png) | ![Orca keys starting, started and failed](docs/streamdeck-orca.png) |

## What it does

### Keyboard

| When | The keys show |
|---|---|
| A song plays | Colors from the album cover drift across the keys |
| The song moves along | F1–F12 fill up as a progress bar |
| Always | The number row, 1 to 0, shows the volume. Each key is 10%. |
| The volume changes | The rest of the keyboard dims for 3 seconds, so the volume stands out |
| A new song starts | A white ripple spreads across the keys |
| The music is paused | All the keys dim and slowly "breathe" |

### Stream Deck

Every key glows with the album colors, and the colors drift across the deck at the same speed as on the keyboard.

| Key | What it does |
|---|---|
| Album Art | Shows the cover. Put several together, such as 2×2, to spread the cover across them. Press to play or pause. |
| Play / Pause | Plays or pauses. A ring fills as the song plays. |
| Previous, Next | Skips tracks |
| Volume Down, Volume Up | Changes the volume by 3. Hold the key to keep going. |
| Sonos App | Opens the Sonos web app (play.sonos.com) next to SonosGlow, to search for music and start it |
| Orca Key 1–4 | Optional. Starts an [Orca](#orca-keys-optional) bot or automation. |

### Keyboard shortcuts

| Shortcut | Action |
|---|---|
| Ctrl+Alt+Space, or Ctrl+Alt+P if another app uses Space | Play or pause |
| Ctrl+Alt+Left / Right | Previous / next |
| Ctrl+Alt+Up / Down | Volume up / down |

Tip: in Logitech G HUB, set two G-keys to send Ctrl+Alt+Down and Ctrl+Alt+Up. Then you have one-key volume control.

## What you need

- A Windows 10 or 11 PC on the same network as your Sonos
- Logitech G HUB, with a Logitech RGB keyboard
- The Stream Deck app 7.1 or later, for the Stream Deck keys

SonosGlow was tested with a Logitech G915 connected by USB, a Stream Deck with 15 keys, and two Sonos speakers grouped as one room.

## Install

1. Download `SonosGlow.exe` and `SonosGlow.streamDeckPlugin` from the [latest release](../../releases/latest).
2. In Windows, go to **Settings > Personalization > Dynamic Lighting** and turn off **Use Dynamic Lighting on my devices**. If it stays on, Windows can take control of the keyboard lights from G HUB.
3. In G HUB, make sure that games and apps can control the lighting.
4. Double-click `SonosGlow.streamDeckPlugin` to install the Stream Deck keys.
5. Run `SonosGlow.exe`. To pin it, right-click its icon in the taskbar and select **Pin to taskbar**.
6. In the Stream Deck app, open the **SonosGlow** category and drag the keys onto your deck.

SonosGlow must be running for the music keys to work. The Orca keys work without it.

### Run from source

With Python 3 installed, double-click `Start.bat`. It installs the Python packages that SonosGlow needs (SoCo, Pillow, Requests and Truststore) and then starts the app. To see the lights with invented songs and no Sonos, double-click `Demo.bat`.

## How it connects to Sonos

SonosGlow talks to the speakers directly on your local network. It does not use a Sonos sign-in, a cloud account or the Sonos app. It uses [SoCo](https://github.com/SoCo/SoCo), a community Python library.

1. It finds your speakers. It uses the room that you saved last, or the room that is playing.
2. About once a second, it reads the song, the artist, the position, the volume and the cover.
3. It sends play, pause, skip and volume commands back to the speaker.

When rooms are grouped, play and skip control the whole group. Volume controls the selected room. If two speakers have the same room name, volume changes both of them.

```text
Sonos speaker  <-- local network -->  SonosGlow  -->  G HUB  -->  Keyboard
                                          ^
                                          |  this PC only (127.0.0.1:47821)
                                          v
                                  Stream Deck plugin
```

The Stream Deck plugin talks to SonosGlow only on this PC. SonosGlow accepts requests only from the plugin, so a web page cannot press its keys.

## Orca keys (optional)

The four Orca keys start work in Orca, an app that runs AI coding agents. Each key can start an agent with a prompt, or run one of your saved Orca automations. While a job starts, the key spins. Then it shows a check mark, or an X if the job failed.

To set up the keys, copy `orca-keys.example.json` to `%APPDATA%\sonosglow-keys.json` and edit it:

```json
{
  "workspace": "C:\\path\\to\\your\\orca\\workspace",
  "keys": {
    "orca1": { "label": "Standup", "icon": "list", "prompt": "/standup" },
    "orca4": { "label": "Sweep", "icon": "shield", "automation": "your-automation-id" }
  }
}
```

- `prompt` starts an agent (Claude by default; set `"agent"` to use a different one) in the workspace folder with that prompt. The folder must be a workspace in Orca.
- `automation` runs a saved Orca automation now. To find its id, run `orca automations list`.
- `icon` is one of `list`, `news`, `receipt`, `shield` or `bolt`.

Changes to the file take effect in about 2 seconds. A key with no job shows "Set up".

## Settings

The settings are at the top of `sonosglow.py`:

| Setting | Default | What it does |
|---|---|---|
| `WAVE_SPEED` | 0.06 | How fast the colors drift. 0 stops them. |
| `BRIGHTNESS` | 1.0 | Overall brightness, from 0 to 1 |
| `RIPPLE_DEPTH` | 0.12 | How much the shimmer dims the keys. 0 gives flat, full brightness. |
| `VOLUME_ALWAYS` | True | Keeps the volume shown on the number row |
| `VOLUME_STEP` | 3 | How much one press changes the volume |

## Troubleshooting

| Problem | Try this |
|---|---|
| The lights do not change | Turn off Dynamic Lighting in Windows, and make sure G HUB is running |
| "No Sonos found" | Start SonosGlow with your speaker's IP address: `SonosGlow.exe --ip 192.168.1.50` |
| It still cannot find the speakers, and they are on a different network or VLAN | Let the PC reach the speaker on TCP port 1400 |
| The Stream Deck keys are dim | Start SonosGlow |
| SonosGlow stopped | Read `%APPDATA%\sonosglow.log` |

## Limits

- **Same network only.** SonosGlow cannot reach a Sonos at a different location.
- **No beat sync.** Sonos does not share its live audio, so the lights follow the song details, not the beat.
- **Radio and TV.** Radio stations often have no song length, so there is no progress bar, and skip can do nothing. TV audio usually has no cover, so the default colors show.
- **Search.** SonosGlow cannot search for music. Use the Sonos App key, or the Sonos app on your phone.
- **Unofficial connection.** A Sonos update can stop SoCo from working until SoCo is updated.

## Build

```powershell
py -3 -m pip install pyinstaller soco pillow requests truststore
.\build.ps1
```

This makes `dist\SonosGlow.exe` and `dist\SonosGlow.streamDeckPlugin`.

## License

MIT. See [LICENSE](LICENSE).
