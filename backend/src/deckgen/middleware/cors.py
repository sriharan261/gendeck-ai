"""CORS configuration constants.

The CORSMiddleware itself is added in main.py; this module holds the shared
CORS header list so it can be referenced from tests and the Caddyfile notes.
"""

ALLOWED_METHODS = ["GET", "POST", "DELETE"]
ALLOWED_HEADERS = ["Content-Type", "X-Deckgen-Client", "Last-Event-ID"]
EXPOSED_HEADERS = ["X-Request-Id"]
MAX_AGE = 86400  # 24 hours preflight cache
