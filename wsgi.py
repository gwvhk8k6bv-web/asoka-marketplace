"""WSGI entry point for Render / Gunicorn."""
from asoka_app import app, init_db

# Create or migrate the SQLite database when the service starts.
init_db()
