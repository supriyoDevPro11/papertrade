# Step 2: Deploy to Render (Blueprint)

1. Push this folder to a GitHub repo (render.yaml must be at the repo root).
2. Render dashboard → New → Blueprint → pick the repo. Render reads render.yaml and creates the API + free Postgres, both in Frankfurt.
3. When prompted, enter ADMIN_PASSWORD (your login password). FINNHUB_API_KEY can stay empty for now.
4. Wait for the deploy to go Live, then open https://<your-service>.onrender.com/health
5. Smoke test: python scripts/smoke.py https://<your-service>.onrender.com supriyo <password>
6. UptimeRobot: HTTP monitor on /health, 5 to 10 minute interval.
7. Calendar reminder: free Postgres expires 30 days after creation.
