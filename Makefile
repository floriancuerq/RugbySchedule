.PHONY: serve data standings

serve: ## Start the development server (PORT=8000 by default)
	python3 scripts/serve.py $(PORT)

data: ## Full data refresh: fixtures, results, standings, badges (SEASON=YYYY-YYYY optional)
	python3 scripts/update_data.py $(SEASON)

standings: ## Refresh standings, badge tones and WebP badges only
	python3 scripts/update_data.py --standings-only
