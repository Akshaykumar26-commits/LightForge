# Installing LightForge on Windows

LightForge runs entirely on your own computer: no Python, no Node, no account, and no internet
connection once it is installed. Your parts never leave the machine.

## Option 1: installer (recommended)

1. Download **LightForge-Setup.exe** from the project's [Releases](https://github.com/Akshaykumar26-commits/LightForge/releases) page.
2. Run it. It installs for your user only (no administrator rights needed) into
   `%LOCALAPPDATA%\Programs\LightForge` and adds a Start-menu entry; a desktop shortcut is optional.
3. Start **LightForge**. A console window opens and your browser opens at `http://127.0.0.1:8765`.

## Option 2: portable zip (no install)

1. Download **LightForge-portable.zip** from the same page and unzip it anywhere, for example onto a USB stick.
2. Open the `LightForge` folder and double-click `LightForge.exe`.

## Using it

- Close the console window to quit. The browser tab then stops working, which is expected.
- If the browser did not open, go to the address shown in the console window (normally `http://127.0.0.1:8765`).
- Starting it twice is safe: the second start just opens the browser on the running copy.
- Your uploads and results are kept in `%LOCALAPPDATA%\LightForge\data` and deleted automatically after 48 hours.

## "Windows protected your PC"

The app is not code-signed (a signing certificate costs money), so Windows SmartScreen shows a blue
warning the first time. Click **More info**, then **Run anyway**. Some antivirus programs also check a
new program for a while on first start, so the first launch can take 10 to 20 seconds. The source is
public, and `packaging/build.ps1` rebuilds exactly the same files from it.

## Uninstall

Settings, Apps, **LightForge**, Uninstall. For the portable version delete the folder. To remove saved
data as well, delete `%LOCALAPPDATA%\LightForge`.

## Building it yourself

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

Needs Python 3.12 and Node on PATH; add [Inno Setup](https://jrsoftware.org/isinfo.php) to also get the
installer. Output goes to `C:\LightForge-build` (outside the repository). Check the result with
`python packaging\smoke_test.py C:\LightForge-build\dist\LightForge\LightForge.exe`.
