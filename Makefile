.PHONY: serve data standings

serve: ## Start the development server (PORT=8000 by default)
	python3 scripts/serve.py $(PORT)

data: ## Full data refresh: matches, results, standings, broadcasters, badges, icons (SEASON=YYYY-YYYY optional)
	python3 scripts/update_data.py $(SEASON)

standings: ## Refresh standings, broadcasters, badge tones, WebP badges and Home Screen icons only
	python3 scripts/update_data.py --standings-only
