"""app.config reads the environment once, at import, so set it before any test module loads."""
import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["QUANTFLUX_API_URL"] = "https://upstream.example.com"
os.environ["QUANTFLUX_API_KEY"] = "test-key-12345"
