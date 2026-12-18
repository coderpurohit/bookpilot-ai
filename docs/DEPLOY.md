# Deploying BookPilot AI

BookPilot has two parts:

| Part | What it is | Where it can run |
|------|------------|------------------|
| **Frontend** | React + Vite single-page app (`frontend/`) | Anywhere that serves static files: **Vercel**, or the backend itself |
| **Backend** | FastAPI (`backend/`), port 8000 | **Your Windows PC only** |

The backend can't run on Vercel. It needs things that a serverless platform doesn't have:

- **Tesseract OCR**: a native program, used for scanned pages.
- **EPUBCheck**: needs Java, runs for minutes.
- **Playwright KDP automation**: a real, visible browser window that you sign in to yourself.
- **Ollama**: a local LLM on your GPU.
- **Long jobs**: book writing runs for up to about 2 hours, and it uses WebSockets and local files (SQLite, `data/`).

So the setup is: the frontend is on Vercel, the backend runs on your PC, and a Cloudflare Tunnel gives the
PC a public HTTPS address.

```
Browser ──► https://<your-app>.vercel.app   (static UI)
   │
   └──► https://<random>.trycloudflare.com  ──tunnel──►  http://127.0.0.1:8000  (BookPilot backend on your PC)
                                                              └─► Ollama, Tesseract, EPUBCheck, KDP browser
```

> **Fully local use needs none of this.** Run `scripts\start.ps1` and open http://127.0.0.1:8000.
> The backend serves the built UI itself.

---

## 1. Backend on your PC

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

Allow the Vercel site to call the API by adding a line to `.env` in the project root. Use a
comma-separated list and no trailing slash:

```
BOOKPILOT_CORS_ORIGINS=https://your-app.vercel.app,http://localhost:5173,http://127.0.0.1:5173
```

BookPilot also refuses any host name it does not know, so a tunnel's name must be allowed too:

```
BOOKPILOT_ALLOWED_HOSTS=something-random.trycloudflare.com
```

Restart the backend after you change `.env`.

## 2. Cloudflare Tunnel (public HTTPS for the backend)

Install it once:

```powershell
winget install Cloudflare.cloudflared
```

Quick tunnel. It needs no account, and you get a new random URL every time you start it:

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

It prints a URL such as `https://something-random.trycloudflare.com`. That is your backend URL.
The tunnel carries both HTTP and WebSockets (`wss://`).

For a URL that stays the same, use a named tunnel on a domain you own in Cloudflare:
`cloudflared tunnel login`, then `cloudflared tunnel create bookpilot`, then
`cloudflared tunnel route dns bookpilot api.yourdomain.com`, then
`cloudflared tunnel run --url http://127.0.0.1:8000 bookpilot`.

> **Security: read this before you start a tunnel.** BookPilot has no login of its own, and it can read your
> manuscripts and start KDP actions on your account. The Vercel site is public and `VITE_API_URL` is built
> into its JavaScript, so anyone who opens the site can find the tunnel URL and use your BookPilot: the URL
> cannot be kept secret. `BOOKPILOT_CORS_ORIGINS` does not prevent this; it only restricts browsers.
> Connect the site to your PC only with a login in front of the tunnel. Otherwise use BookPilot locally.

Quick-tunnel URLs change on every start: each time, `VITE_API_URL` must be updated and the site redeployed.
A named tunnel keeps its URL.

## 3. Frontend on Vercel

1. Push the repository to GitHub (see step 4).
2. In Vercel, go to **Add New → Project → Import** and pick the repository.
3. Set **Root Directory** to `frontend`. The Framework Preset is **Vite**, and `frontend/vercel.json`
   already sets the build command, the output folder `dist`, and the SPA rewrites.
4. Under **Environment Variables**, add `VITE_API_URL` = your backend URL, e.g.
   `https://something-random.trycloudflare.com`, with no trailing slash. The app derives the
   WebSocket URL (`wss://…/ws`) from it.
5. Deploy. Then put the Vercel URL in `BOOKPILOT_CORS_ORIGINS` (step 1) and restart the backend.

`VITE_API_URL` is baked in at build time. If the tunnel URL changes (quick tunnels change on every
start), update the variable in Vercel and **Redeploy**. A named tunnel avoids this.

If `VITE_API_URL` is empty, the UI calls the same origin. That is how the local app on
http://127.0.0.1:8000 and the Vite dev server (`npm run dev`, which proxies `/api` and `/ws`) work.

## 4. GitHub

The project is a local git repository. `.gitignore` keeps out `.env`, `data/` (manuscripts, the
database, the KDP browser profile with your Amazon cookies, KDP screenshots, logs), `.venv`,
`node_modules`, build output and `tools/epubcheck`.

1. Create an **empty private** repository on github.com (no README or .gitignore), e.g. `bookpilot`.
2. Push from the project folder:

```powershell
git remote add origin https://github.com/<your-user>/bookpilot.git
```

```powershell
git branch -M main
```

```powershell
git push -u origin main
```

Before every push, check that no secrets are staged:

```powershell
git status --short
```
