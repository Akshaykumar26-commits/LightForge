# Deploying LightForge

LightForge ships as one Docker image that serves the web UI and the API on the same port. The
repository includes a workflow that publishes `main` to a free [Hugging Face Space](https://huggingface.co/docs/hub/spaces-sdks-docker)
after every merge. Other hosts that run Docker (Render, Fly.io, Railway, your own server) can use
the same image; see the table at the end.

## One-time setup on Hugging Face (about 5 minutes)

These steps need your own Hugging Face account; nothing here can be done for you.

1. Create an account at huggingface.co and open **New Space**.
2. Name it (for example `lightforge`), choose **Docker** as the SDK and **Blank** as the template,
   keep the free **CPU basic** hardware, and make it **Public**.
3. Go to **Settings, Access Tokens** and create a token with **Write** access. Copy it once.
4. In the GitHub repository open **Settings, Secrets and variables, Actions**:
   - **Secrets** tab: add `HF_TOKEN` with the token.
   - **Variables** tab: add `HF_SPACE` with `your-hf-username/lightforge`.
5. Open **Actions, Deploy to Hugging Face, Run workflow** (or merge anything to `main`).

The Space builds the image (a few minutes the first time) and appears at
`https://<your-hf-username>-lightforge.hf.space`. Until step 4 is done the workflow prints
"skipping deployment" and succeeds, so it is safe to keep in the repository.

## What to expect from the free tier

- 2 vCPU and 16 GB of memory. The sample shapes at 28 voxels take 3 to 25 seconds on a 12-thread
  laptop (see the README); with 2 vCPUs expect several times longer. This has not been measured on
  a Space yet, so check it after the first deployment.
- The Space goes to sleep after a period without visitors and takes about a minute to wake up.
- Disk is not persistent. Uploads and results live in `/tmp` and are also deleted after
  `LIGHTFORGE_RETENTION_HOURS` (6 by default).
- Jobs run one at a time. When more than `LIGHTFORGE_MAX_PENDING` are waiting, the server answers
  `503`, and each visitor is limited to 20 jobs and 60 uploads per hour.

## Settings

Set environment variables in the Space under **Settings, Variables and secrets**. They are listed in
the README. The image already sets `LIGHTFORGE_TRUSTED_PROXIES=1`, which is right behind
Hugging Face's proxy. If you put the container directly on the internet, set it to `0`; otherwise a
visitor could forge the `X-Forwarded-For` header to dodge the per-client limits.

## Checking a deployment

```powershell
curl https://<your-hf-username>-lightforge.hf.space/health
curl https://<your-hf-username>-lightforge.hf.space/samples
```

Then open the URL, load the Block sample and press **Make it lighter**.

## Other hosts

| Host | How |
|---|---|
| Render | New **Web Service** from the GitHub repo, runtime **Docker**; it supplies `PORT`. Free instances sleep and have 0.1 CPU, so use a paid one for real use. |
| Fly.io | `fly launch` in the repository root (it detects the Dockerfile), then set `internal_port = 7860`. |
| Your own server | `docker build -t lightforge .` then `docker run -d -p 7860:7860 --restart unless-stopped lightforge`. Put HTTPS in front (Caddy or nginx) and set `LIGHTFORGE_TRUSTED_PROXIES=1`. |
