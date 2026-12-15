"""Smoke scripts: manual checks against real servers, LLM or cloud storage. Not part of the app's flow.

Importing this package sends their Langfuse traces to environment "smoke" (pick "default" in the Langfuse
environment filter to see only real use). A value already set in the shell wins.
"""

import os

os.environ.setdefault("LANGFUSE_TRACING_ENVIRONMENT", "smoke")
