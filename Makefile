# Common tasks. `make help` lists them.
# The tests use their own database (created on first run): they empty their tables.
DATABASE_URL ?= postgresql://hl7bridge:local-only@localhost:55432/hl7bridge_test
TF := terraform -chdir=infra/aws
LOCAL_API := http://localhost:8000
# The local stack's key, from compose.yaml (not a secret).
LOCAL_API_KEY := local-dev-key

.PHONY: help up down test demo lambda init plan deploy api-key smoke destroy

help: ## list the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

up: ## start Postgres, the API (:8000) and the MLLP listener (:2575) in Docker
	docker compose up -d --build --wait

down: ## stop the local stack (the database keeps its data in a Docker volume)
	docker compose down

test: ## lint, then every test (needs `make up` for the database tests)
	uv run ruff check .
	uv run ruff format --check .
	DATABASE_URL=$(DATABASE_URL) uv run pytest

demo: ## send the sample messages to the local stack over HTTP and MLLP
	uv run hl7-bridge send samples/adt_a01_admit.hl7 samples/adt_a08_update.hl7 --to $(LOCAL_API) --api-key $(LOCAL_API_KEY)
	uv run hl7-bridge send samples/adt_a03_discharge.hl7 samples/bad_missing_patient_id.hl7 --to mllp://localhost:2575
	curl -s -H "X-API-Key: $(LOCAL_API_KEY)" '$(LOCAL_API)/dead-letters' | python3 -m json.tool

lambda: ## build build/lambda.zip
	./scripts/build_lambda.sh

init: ## terraform init with infra/aws/backend.hcl
	$(TF) init -backend-config=backend.hcl

plan: lambda ## show what a deploy would change
	$(TF) plan

deploy: lambda ## deploy to AWS (asks for confirmation)
	$(TF) apply

api-key: ## print the deployed API key
	@aws secretsmanager get-secret-value --secret-id "$$($(TF) output -raw api_key_secret_arn)" --query SecretString --output text

smoke: ## send a sample admit to the deployed API
	API_KEY="$$($(MAKE) -s api-key)" uv run hl7-bridge send samples/adt_a01_admit.hl7 --to "$$($(TF) output -raw api_url)"

destroy: lambda ## delete everything `deploy` created (asks for confirmation)
	$(TF) destroy
