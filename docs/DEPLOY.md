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

## Go live in one step

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\go-live.ps1
```

This makes https://bookpilot-ai-mu.vercel.app work for anyone who has the password, for as long as the
window stays open and the PC stays on. It:

1. creates a random password the first time and keeps it in `.env` as `BOOKPILOT_LIVE_PASSWORD` (never in git);
2. starts a second, separate BookPilot on port 8001 with its own data in `data\live`, so visitors never see
   your own books or the KDP sign-in of your normal BookPilot;
3. opens a Cloudflare quick tunnel to it and checks that the tunnel refuses calls without the password;
4. redeploys the website with the tunnel's address, which is new every time.

**To stop:** close the window or press Ctrl+C. The site then says that BookPilot isn't running.
**To change the password:** edit the line in `.env` and start the script again.

Good to know:

- Needs `cloudflared` (`winget install Cloudflare.cloudflared`) and one `npx vercel login`.
- Give the password only to people you trust. They share one BookPilot: they see each other's books and use
  this PC's AI. If someone starts the KDP steps, the KDP browser window opens **on this PC**. Nobody can
  publish with your account unless you sign in to KDP in that window, so don't, unless you are the one using it.
- Cloudflare limits uploads through the tunnel to about 100 MB. Larger PDFs work locally.
- Sessions end after 12 hours, on sign-out, and when you change the password.
- The script watches BookPilot and the tunnel and restarts them if they stop. A new tunnel means a new address, so
  visitors must reload the page after about a minute. It also keeps the PC awake, but it cannot survive a
  shutdown, a Windows restart or a closed laptop lid.

The rest of this guide explains the parts and how to set them up by hand.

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

> **Security.** The tunnel's address is built into the public website, so it is not a secret. Never open a
> tunnel to a BookPilot without `BOOKPILOT_PASSWORD`: it can read your manuscripts and start KDP actions.
> `go-live.ps1` sets the password and checks it. By hand, put `BOOKPILOT_PASSWORD=...` in `.env` first.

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
