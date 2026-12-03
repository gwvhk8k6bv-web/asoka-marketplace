ASOKA — TEMPORARY DEMO DEPLOYMENT (Render)

This bundle is prepared for a temporary test deployment, not production.

Files:
- asoka_app.py: Flask marketplace app
- wsgi.py: initializes/migrates SQLite DB and exposes app to Gunicorn
- requirements.txt: Python dependencies, including Gunicorn
- render.yaml: Render service configuration

Render setup:
1. Put these files in a GitHub repository (repository can be private).
2. In Render, create a new Web Service and connect that repository.
3. If Render does not auto-detect render.yaml, use:
   Build command: pip install -r requirements.txt
   Start command: gunicorn --bind 0.0.0.0:$PORT wsgi:app
4. Select the Free plan for a temporary demo.
5. After deploy, open the generated onrender.com address.

IMPORTANT TEMPORARY-HOSTING LIMITATIONS:
- Free Render services sleep after 15 minutes without traffic and can take about a minute to wake.
- The free service filesystem is ephemeral. SQLite database, uploaded photos, and generated secret key can be lost when the service sleeps, restarts, or redeploys.
- Do not use real personal information, private contact details, or important accounts on this demo.
- This bundle is not a production-ready deployment. Before a public launch, migrate SQLite to a persistent database, move uploaded images to persistent/object storage, configure a stable SECRET_KEY, add CSRF protection/rate limits, and review authentication/security.

Do not upload app.db, secret.key, or the uploads folder from a local machine unless you deliberately want to expose/transfer that test data. This archive intentionally excludes them.
