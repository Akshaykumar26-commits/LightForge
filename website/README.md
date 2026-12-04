# LightForge website

The download page for LightForge: a static site (plain HTML, CSS and a little JavaScript), no build step, no
dependencies, no external fonts or scripts. It lives in `website/` and is meant to be deployed on Vercel.

```
website/
  index.html      the page
  styles.css      dark and light themes, responsive
  script.js       theme toggle, latest-release info from GitHub, before/after slider, result tabs
  theme.js        applies the saved theme before the page paints
  assets/         screenshots of the real app
  og.png          social-share image
  favicon.svg
  vercel.json     security headers (strict Content-Security-Policy) and caching
```

## How the download works

The buttons link to `https://github.com/Akshaykumar26-commits/LightForge/releases/latest/download/LightForge-Setup.exe`,
which always redirects to the installer of the newest GitHub Release, so the page never needs editing for a new
version. In the browser, `script.js` also asks the GitHub API for the latest release and fills in the version,
date, file sizes and SHA-256 checksums. If that call fails (offline, rate limit) the page keeps its defaults and
the links still work.

Releases are built by the `Windows app` workflow when a `v*` tag is pushed (see `docs/INSTALL.md`).

## Preview locally

```powershell
cd website
python -m http.server 4173
```

Open http://127.0.0.1:4173. (`vercel.json` headers are not applied by this server; the page works without them.)

## Deploy on Vercel

**Option A, from the dashboard (recommended; redeploys on every push to `main`)**

1. Sign in at vercel.com with your GitHub account and choose **Add New, Project**.
2. Import the `LightForge` repository.
3. Set **Root Directory** to `website`. Framework preset: **Other**. Leave Build Command and Output Directory empty.
4. Press **Deploy**.

**Option B, with the CLI**

```powershell
npm install --global vercel
cd website
vercel login
vercel --prod
```

When asked, link to a new project, keep the defaults, and accept that the project root is the current folder.

After the first deploy, put the real address into the two absolute URLs that social networks need: in
`index.html` change `content="/og.png"` to `content="https://YOUR-SITE.vercel.app/og.png"`.

## Keeping it honest

- Screenshots in `assets/` come from the real app (the L-bracket example). Retake them if the interface changes.
- The numbers in the results table are the README's measured values; change both together.
- The page says "tested on Windows 11" because that is where it was tested.
