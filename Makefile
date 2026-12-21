.PHONY: serve data standings
serve: ## Run the local dev server on http://localhost:8000
	python3 scripts/serve.py $(PORT)
data:  ## Refresh data.json from TheSportsDB
	python3 scripts/update_data.py $(SEASON)
standings: ## Refresh only the standings (fast, ~2 s)
	python3 scripts/update_data.py --standings-only
