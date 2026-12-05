# Sentinel Next.js dashboard

The dashboard is a thin review client for the FastAPI service. It does not
duplicate policy logic or access SQLite directly.

```bash
npm install
copy .env.example .env.local
npm run dev
```

The API must allow the dashboard origin through
`SENTINEL_DASHBOARD_ORIGIN`. The default is `http://localhost:3000`.
