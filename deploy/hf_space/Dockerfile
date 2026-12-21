# Public demo on Hugging Face Spaces (CPU Basic: 2 vCPU, 16 GB). Build context = the folder made by
# scripts.build_space, not the repository: it adds the prebuilt RAG index, demo invoices and samples.
FROM python:3.11-slim

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /home/user/app

# CPU torch instead of the CUDA build pinned in requirements.txt
COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --user torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu \
 && grep -v -e '^torch' -e 'download.pytorch.org' requirements.txt > /tmp/req.txt \
 && pip install --no-cache-dir --user -r /tmp/req.txt

# Retrieval models baked into the image, so a cold start does not download 4.5 GB
RUN python -c "from huggingface_hub import snapshot_download as d; \
d('BAAI/bge-m3', ignore_patterns=['onnx/*', 'imgs/*']); d('BAAI/bge-reranker-v2-m3')"

COPY --chown=user . .

# Secrets set in the Space settings: OPENAI_BASE_URL, OPENAI_API_KEY, OPENAI_MODEL, DEMO_ACCESS_CODE
ENV SHOP_TAX_ID=9900000001 \
    DEMO_MAX_TURNS_PER_DAY=150 \
    RAG_DEVICE=cpu \
    ACCEPT_IMAGES=0 \
    SAMPLES_DIR=samples

EXPOSE 7860
CMD ["sh", "start.sh"]
