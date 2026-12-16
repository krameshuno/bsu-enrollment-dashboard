#!/usr/bin/env bash
# Runs inside the Hugging Face Space: serve the dashboard and keep it in step with GitHub.
cd "$HOME/app"
pip install --user --quiet -r requirements.txt || true
(
  while true; do
    sleep 900                                  # every 15 minutes: new data and code
    git fetch --quiet --depth 1 origin main && git reset --quiet --hard origin/main
  done
) &
export APP_HOST=huggingface
exec python -m streamlit run app.py \
  --server.port 7860 --server.address 0.0.0.0 --server.headless true \
  --server.enableXsrfProtection false --browser.gatherUsageStats false
