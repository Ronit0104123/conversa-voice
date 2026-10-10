import os
import uuid

os.environ["CONVERSA_SKIP_DOTENV"] = "1"


def _mongodb_uri_from_dotenv() -> str:
    """Tests ignore .env (so real API keys never leak in) except for the
    MongoDB connection string: they run against a throwaway database on it."""
    here = os.path.dirname(__file__)
    for path in (os.path.join(here, "..", "..", ".env"), os.path.join(here, "..", ".env")):
        try:
            for line in open(path):
                if line.startswith("MONGODB_URI="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
    return ""


# A unique database per run (dropped at the end), so parallel runs and the real
# `conversa` database never collide. Must be set before app modules are imported.
os.environ["MONGODB_URI"] = os.getenv("MONGODB_URI") or _mongodb_uri_from_dotenv()
os.environ["MONGODB_DB"] = f"conversa_test_{uuid.uuid4().hex[:10]}"

for _k in ("ANTHROPIC_API_KEY", "DEEPGRAM_API_KEY", "CARTESIA_API_KEY", "GROQ_API_KEY", "SARVAM_API_KEY", "ADMIN_TOKEN"):
    os.environ.pop(_k, None)


def pytest_sessionfinish(session, exitstatus):
    """Drop this run's test database."""
    uri = os.environ.get("MONGODB_URI")
    if not uri:
        return
    from pymongo import MongoClient

    with MongoClient(uri, serverSelectionTimeoutMS=5000) as client:
        client.drop_database(os.environ["MONGODB_DB"])
