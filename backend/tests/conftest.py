import os
import tempfile

# Isolated database for the whole test session — must be set before app imports.
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="conversa-test-"), "test.db")
for _k in ("ANTHROPIC_API_KEY", "DEEPGRAM_API_KEY", "CARTESIA_API_KEY"):
    os.environ.pop(_k, None)
