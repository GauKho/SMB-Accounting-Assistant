#!/bin/sh
# api.py on 127.0.0.1:8000 inside the container (never published), Streamlit on 0.0.0.0:8501.
set -e
if [ ! -d data/rag ]; then  # first start of this container: SQLite files must live inside it, not on the mount
    mkdir -p data && cp -r /seed/rag /seed/synth_invoices data/
fi
# an LLM gateway on the host's localhost is host.docker.internal from inside the container
OPENAI_BASE_URL=$(echo "$OPENAI_BASE_URL" | sed -e 's#//localhost#//host.docker.internal#' -e 's#//127\.0\.0\.1#//host.docker.internal#')
export OPENAI_BASE_URL
python -m scripts.seed_ledger  # demo ledger from data/synth_invoices; writes nothing new if already filled
python api.py --demo &
python -c "
import time, urllib.request
for _ in range(300):
    try:
        urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2); break
    except Exception:
        time.sleep(2)
"
exec streamlit run demo_ui.py --server.address 0.0.0.0 --server.port 8501
