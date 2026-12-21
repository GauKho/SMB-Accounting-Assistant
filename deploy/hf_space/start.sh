#!/bin/sh
# Container entry: fresh demo ledger, API on 127.0.0.1:8000 (not exposed), page on 0.0.0.0:7860.
set -e
export HF_HUB_OFFLINE=1  # models are in the image
python -m scripts.seed_ledger --db data/ledger_demo.db --src data/synth_invoices
python api.py --demo &
# Open the page only once the API answers, so visitors see the Space loading screen, not a connection error
python -c "
import time, urllib.request
for _ in range(300):
    try:
        urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2); break
    except Exception:
        time.sleep(2)
"
# Spaces show the app in an iframe: Streamlit's XSRF cookie is blocked there and uploads fail with 403
exec streamlit run demo_ui.py --server.address 0.0.0.0 --server.port 7860 \
    --server.enableXsrfProtection false --server.enableCORS false
