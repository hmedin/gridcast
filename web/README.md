# gridcast web

React + TypeScript dashboard (Vite). Reads the JSON API in `api/`.

```
uv run uvicorn api.main:app --port 8000   # from the repo root
npm run dev                               # from web/, proxies /api to :8000
npm run build                             # static files in web/dist (served by nginx)
```
