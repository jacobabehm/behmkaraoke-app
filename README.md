# BehmKaraoke

Karaoke at home. One screen shows the lyrics, and guests pick songs from their phones by scanning a code. Runs on Linux and Windows.

![The performer screen with the controls open next to it](docs/screenshot.png)

- **Songs from YouTube:** search from any phone, and videos without on-screen lyrics are filtered out.
- **Your own karaoke versions:** give it an artist and a title. It removes the voice from the original recording, times the lyrics to it, and keeps the singer as a quiet guide vocal you can turn up.
- **Live key changes**, and favorites that remember the key each singer sings in.
- **One window:** the performer screen, with the controls in a drawer. A projector or TV can show the performer screen too.
- **Between singers:** built-in music and backgrounds, or Spotify (Linux).
- **Backup:** singers, favorites, history, settings and BehmKaraoke versions in one file for another computer.

## Install on Windows 10 or 11

1. Choose **Code > Download ZIP** above, and unpack it.
2. Open the folder `scripts`, then `windows`, and double-click **Install.cmd**. Windows may ask for permission a few times.
3. Open **BehmKaraoke** from the Start menu.

For making your own karaoke versions, also run this in PowerShell (about 1.5 GB):

```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\BehmKaraoke\scripts\windows\install-karaoke-maker.ps1"
```

The Windows version is new. It has been tried in a virtual machine, not yet with a second display or a real sound system.

## Install on Linux

You need [uv](https://docs.astral.sh/uv/), ffmpeg, Chromium, a JavaScript runtime (Node.js or Deno) and, to filter out videos without lyrics, tesseract with its English data. On Arch or Omarchy:

```bash
sudo pacman -S --needed uv ffmpeg chromium nodejs tesseract tesseract-data-eng
mkdir -p ~/BehmKaraoke
cd ~/BehmKaraoke
curl -fL https://github.com/jacobabehm/behmkaraoke-app/archive/refs/heads/main.tar.gz | tar xz --strip-components=1
uv sync --locked
scripts/behmkaraoke-launch.sh
```

`scripts/install-karaoke-maker.sh` adds the tools for making your own karaoke versions (about 900 MB). Choosing displays needs Hyprland.

If phones cannot connect, allow port 5555 in your firewall. With ufw: `sudo ufw allow 5555/tcp`.

## Updates

**Settings > System > Updates** says when there is a new version and installs it. Songs, settings and the lineup stay. If something goes wrong, the version you had comes back. Installing a new download over the old one works too.

## Good to know

- Set a host PIN in **Settings > Host controls**. Until you do, only the karaoke computer has the host controls, and phones are guests.
- Songs are kept in `pikaraoke-songs` in your home folder.
- You are responsible for having the right to use the songs you download or make.

## Credits and license

BehmKaraoke is a changed version of [PiKaraoke](https://github.com/vicwomg/pikaraoke) by Vic Wong and its contributors, made in December 2026 from version 1.23.0. It has a new interface, the karaoke maker, favorites, backup and its own Windows version; much of the engine underneath is still theirs.

It is free software under the [GNU General Public License, version 3](LICENSE), and comes without any warranty. The visuals are drawn by [Butterchurn](https://github.com/jberg/butterchurn) (MIT). The fonts Adwaita Sans and Saira are under the SIL Open Font License. Built-in music by Kevin MacLeod ([incompetech.com](https://incompetech.com)), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
