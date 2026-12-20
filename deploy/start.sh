#!/bin/sh
# Container entry point for the cloud demo: API + dashboard behind nginx, then seed runs once.
set -e
uvicorn ops_hub.api:app --host 127.0.0.1 --port 8000 &
streamlit run ops_hub/dashboard.py --server.address 127.0.0.1 --server.port 8501 \
  --server.headless true --browser.gatherUsageStats false &
(sleep 5 && python -m scripts.seed_cloud) &
exec nginx -c /app/deploy/nginx.conf -g 'daemon off;'
