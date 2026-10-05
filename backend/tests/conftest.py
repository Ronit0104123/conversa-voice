import os
import tempfile

os.environ["CONVERSA_SKIP_DOTENV"] = "1"

# Tests run against a real, throwaway PostgreSQL (pgserver ships the binaries,
# no Docker needed). Must be configured before app modules are imported.
_tmp = tempfile.mkdtemp(prefix="conversa-test-")
try:
    import pgserver

    _pg = pgserver.get_server(os.path.join(_tmp, "pg"), cleanup_mode="stop")
    os.environ["DATABASE_URL"] = _pg.get_uri()
except ImportError:  # fall back to SQLite if the dev dependency isn't installed
    os.environ.pop("DATABASE_URL", None)
    os.environ["DB_PATH"] = os.path.join(_tmp, "test.db")

for _k in ("ANTHROPIC_API_KEY", "DEEPGRAM_API_KEY", "CARTESIA_API_KEY", "GROQ_API_KEY", "SARVAM_API_KEY"):
    os.environ.pop(_k, None)
