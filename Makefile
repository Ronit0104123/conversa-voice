.PHONY: setup dev backend frontend keys check-keys test smoke evals lint build phone ci hooks

# One-time install of backend (uv) and frontend (npm) dependencies.
setup:
	cd backend && uv sync
	cd frontend && npm install
	@test -f .env || cp .env.example .env
	@$(MAKE) -s hooks
	@echo "\n✓ Installed. Next: 'make keys' (optional, for live models) then 'make dev'."

# Run voice backend (:7860) and website (:3000) together. Ctrl-C stops both.
dev:
	@echo "→ Website  http://localhost:3000\n→ Dashboard http://localhost:3000/dashboard\n→ API      http://localhost:7860/api/config\n"
	@trap 'kill 0' INT TERM; \
	(cd backend && uv run python -m app.server) & \
	(cd frontend && npm run dev -- -p 3000) & \
	wait

backend:
	cd backend && uv run python -m app.server

frontend:
	cd frontend && npm run dev -- -p 3000

# Prompt for, verify and save provider API keys into .env
keys:
	cd backend && uv run python scripts/setup_keys.py

check-keys:
	cd backend && uv run python scripts/setup_keys.py --check

# Real phone number via Twilio (see docs/ARCHITECTURE.md → Phone calls)
phone:
	@test -n "$(HOST)" || (echo "usage: make phone HOST=your-subdomain.ngrok.app" && exit 1)
	cd backend && TWILIO_PUBLIC_HOST=$(HOST) uv run python -m app.server

test:
	cd backend && uv run pytest -q

# Live checks against the running server: every endpoint + a real WebRTC call
smoke:
	cd backend && uv run python scripts/smoke_test.py

# Simulated-caller evals (needs OPENAI_API_KEY; e.g. ARGS="--runs 1 --only confirms")
evals:
	cd backend && uv run python -m app.evals evals/cod_confirmation.yaml $(ARGS)
	cd backend && uv run python -m app.evals evals/lead_qualification.yaml $(ARGS)

lint:
	cd frontend && npx eslint src && npx tsc --noEmit

build:
	cd frontend && npm run build

# What CI requires before a merge to main, minus the smoke test (that needs a
# running server: make backend, then make smoke). Needs a reachable MongoDB.
ci:
	cd backend && REQUIRE_MONGODB=1 uv run pytest -q
	cd frontend && npx eslint src && npx tsc --noEmit && npm run build

# Block direct pushes to main (changes go through a pull request and CI).
# Copied into the shared hooks folder, so every worktree gets it.
hooks:
	@cp .githooks/pre-push "$$(git rev-parse --git-common-dir)/hooks/pre-push"
	@chmod +x "$$(git rev-parse --git-common-dir)/hooks/pre-push"
	@echo "✓ pre-push hook installed: direct pushes to main are blocked"
