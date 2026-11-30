# PIXELFORGE

A free, fully local image enhancement studio built with Django. No AI or machine-learning models, no paid APIs, no cloud services, no accounts. Everything is classical image processing with OpenCV, Pillow and NumPy.

## Run it

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Open http://127.0.0.1:8000/ and drop an image on the Studio page.

## How it works

1. **Decode**: Pillow reads the file, applies EXIF rotation and converts embedded colour profiles to sRGB.
2. **Analyse**: OpenCV and NumPy measure brightness, contrast, tonal range, clipping, saturation, colour cast (CIELAB), sharpness (Laplacian variance), noise (Immerkaer estimator) and JPEG blockiness, then combine them into a 0-100 quality score.
3. **Plan**: a rule engine compares each measurement with a fixed threshold. Every rule, triggered or not, is listed in the "Algorithm choices" tab.
4. **Enhance**: only the needed algorithms run, in a fixed order: denoise (non-local means or bilateral), near-neutral white balance, levels stretch, gamma, shadow/highlight curve, CLAHE, saturation, Lanczos upscale, unsharp mask.
5. **Verify and encode**: the output is analysed again, so the quality change is measured, not estimated. A lossless PNG is stored.

Each step is timed with `time.perf_counter()` around the algorithm call only. The pipeline panel shows the library, the exact call with its real parameters, the measured before/after effect and the real duration. The job page polls the server while the worker thread runs, so steps appear live.

## Features

- Before/after slider, side-by-side and hold-to-flip views
- Image analysis with histograms and per-component scores
- Downloads: PNG, JPEG and WebP (quality slider), original file, JSON pipeline report
- History with search, filter, pagination, delete and "run again" with a different strength
- Strength presets: Subtle, Balanced, Strong

## Run on GitHub

1. Create a repository and push this folder (`git init && git add . && git commit -m "PIXELFORGE" && git remote add origin <url> && git push -u origin main`).
2. **CI:** `.github/workflows/ci.yml` runs `manage.py check` and the test suite on every push.
3. **Run it online with Codespaces:** on the repo page choose Code, then Codespaces, then Create. `.devcontainer/devcontainer.json` installs the requirements, migrates the database and starts the server. Open the forwarded port 8000 when VS Code offers it. GitHub Pages cannot host this app because Pages serves static files only.

## Deploy on Vercel

1. Push to GitHub, then in Vercel choose Add New, Project, and import the repo. Leave the framework preset on Other. No build command is needed.
2. Add environment variables: `DJANGO_SECRET_KEY` (any long random string). Optional: `VERCEL_SUPPORT_LARGE_REQUEST_BODY=1` raises the upload limit from 4 MB to 18 MB (Vercel public beta).
3. Deploy. Vercel detects Django from `manage.py` and loads `config.wsgi.application`. No `vercel.json` and no `api/` folder are needed (adding a catch-all rewrite breaks routing). `config/wsgi.py` creates the temporary database on cold start, and Vercel serves static files from its CDN.

Behaviour on Vercel, by design:

- **Temporary storage.** Database and images live in `/tmp`. They are cleared when the instance restarts, and a different instance will not see them. If a result link shows "not found", upload again. Download what you want to keep.
- **No live polling.** Vercel can freeze threads after a response, so each image is processed inside the upload request. The job page opens already finished, with the full pipeline and timings.
- **Big photos are shrunk in your browser.** Vercel rejects request bodies over 4.5 MB, so files above the limit are re-encoded as JPEG in the page (full size first, then fewer pixels) before upload. Your original file is untouched. Upload errors from the host (413, 403, timeouts) now show as a message on the page.
- **Smaller limits.** 4 MB upload and 16 megapixels by default (both overridable with `PIXELFORGE_MAX_UPLOAD_BYTES` and `PIXELFORGE_MAX_PIXELS`).
- For durable storage later, move the database to Postgres and images to object storage.

Locally, the same code runs with a background thread and live progress. Set `PIXELFORGE_SYNC=1` to force in-request processing anywhere.

## Layout

```
config/                 Django project settings and root URLs
studio/engine/          analysis.py, planner.py, ops.py, pipeline.py, imageio.py
studio/runner.py        background threads locally, in-request processing on serverless
config/wsgi.py          WSGI entry point (also creates the temp DB on Vercel)
studio/views.py         pages, JSON API, downloads
studio/templates/       base, index, job, history
studio/static/          CSS and JavaScript (no CDN, no web fonts)
```

## Limits and notes

- Limits live in `config/settings.py`: 30 MB upload, 36 megapixels, non-local means only up to 3 MP (larger images use the faster bilateral filter).
- Classical methods cannot recover detail that is not in the file. Severe blur and blown highlights are only partly improved.
- Uploaded files are stored under `media/`. Delete them from the History page.
- `SECRET_KEY` and `DEBUG` are set for local use. Change them before exposing the app to a network.
