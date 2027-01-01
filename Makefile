.PHONY: serve data standings results check

serve: ## Start the development server (PORT=8000 by default)
	python3 scripts/serve.py $(PORT)

data: ## Full data refresh: matches, results, standings, broadcasters, badges, icons (SEASON=YYYY-YYYY optional)
	python3 scripts/update_data.py $(SEASON)

standings: ## Refresh standings, broadcasters, badge tones, WebP badges and Home Screen icons only
	python3 scripts/update_data.py --standings-only

results: ## Add missing final scores and standings of recent matches
	python3 scripts/update_results.py

check: ## List missing final scores and stale standings (no network request)
	python3 scripts/update_results.py --check
