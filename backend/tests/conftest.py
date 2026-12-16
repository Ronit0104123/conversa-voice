import os
import uuid

import pytest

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

for _k in ("DEEPGRAM_API_KEY", "AZURE_SPEECH_KEY", "AZURE_SPEECH_REGION", "OPENAI_API_KEY", "ADMIN_TOKEN"):
    os.environ.pop(_k, None)


def _mongo_reachable() -> bool:
    uri = os.environ.get("MONGODB_URI")
    if not uri:
        return False
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    try:
        with MongoClient(uri, serverSelectionTimeoutMS=4000) as client:
            client.admin.command("ping")
        return True
    except PyMongoError:
        return False


def pytest_configure(config):
    config.addinivalue_line("markers", "db: needs the MongoDB at MONGODB_URI (skipped when unreachable)")
    config._mongo_ok = _mongo_reachable()


def pytest_collection_modifyitems(config, items):
    if config._mongo_ok:
        return
    if os.getenv("REQUIRE_MONGODB") == "1":
        # CI runs with a MongoDB service: a missing database there is a broken
        # setup, not a reason to pass with the database tests skipped.
        raise pytest.UsageError(f"REQUIRE_MONGODB=1 but MongoDB at {os.environ.get('MONGODB_URI')!r} is not reachable")
    skip = pytest.mark.skip(reason="MongoDB at MONGODB_URI is not reachable")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


def pytest_sessionfinish(session, exitstatus):
    """Drop this run's test database."""
    if not getattr(session.config, "_mongo_ok", False):
        return
    from pymongo import MongoClient

    with MongoClient(os.environ["MONGODB_URI"], serverSelectionTimeoutMS=5000) as client:
        client.drop_database(os.environ["MONGODB_DB"])
