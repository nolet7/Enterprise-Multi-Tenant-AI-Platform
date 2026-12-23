"""LangSmith opt-in metadata trace. No prompt, output, tenant ID or source text."""
import os
import queue
import threading
import logging
from datetime import datetime, timezone
from uuid import uuid4

TRACE_PERMISSION = "langsmith-metadata"

class MetadataTracer:
    def __init__(self, client=None, enabled=None):
        self.enabled = (os.getenv("PLATFORM_LANGSMITH_METADATA") == "1") if enabled is None else enabled
        self.client = client
        self.project = os.getenv("LANGSMITH_PROJECT", "lsk-platform-metadata")
        self.queue = queue.Queue(maxsize=256)
        self.worker = None
        if self.enabled:
            if client is None:
                from langsmith import Client
                from urllib3.util.retry import Retry
                if not os.getenv("LANGSMITH_API_KEY"):
                    raise ValueError("Metadata tracing requires LANGSMITH_API_KEY")
                self.client = Client(auto_batch_tracing=False, timeout_ms=2000,
                                     retry_config=Retry(total=0), omit_traced_runtime_info=True,
                                     hide_metadata=True)
            self.worker = threading.Thread(target=self._run, daemon=True)
            self.worker.start()

    def emit(self, policy, started, sources, input_tokens, output_tokens, success):
        if not self.enabled or not policy["external_allowed"] or TRACE_PERMISSION not in policy["allowed_models"]:
            return
        # Fixed schema: no arbitrary strings or sensitive source identifiers.
        trace_id = uuid4()
        event = dict(id=trace_id, name="grounded-query", run_type="chain", project_name=self.project,
                     start_time=started, end_time=datetime.now(timezone.utc),
                     inputs={"source_count": int(sources)},
                     outputs={"success": bool(success), "input_tokens": int(input_tokens),
                              "output_tokens": int(output_tokens)})
        try:
            self.queue.put_nowait(event)
            # A queued ID is a correlation handle, not proof of external delivery.
            return str(trace_id)
        except queue.Full:
            logging.getLogger(__name__).warning("metadata_trace_queue_full")

    def _run(self):
        while True:
            event = self.queue.get()
            try:
                if event is None:
                    return
                self.client.create_run(**event)
            except Exception:
                logging.getLogger(__name__).warning("metadata_trace_delivery_failed")
            finally:
                self.queue.task_done()

    def close(self):
        if self.worker:
            try:
                self.queue.put_nowait(None)
            except queue.Full:
                return
            self.worker.join(timeout=3)
