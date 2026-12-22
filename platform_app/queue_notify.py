"""Pub/Sub is a wake-up transport; PostgreSQL remains the durable work queue."""
import os
import logging

log=logging.getLogger(__name__)
class QueueNotifier:
    def __init__(self, topic=None, client=None):
        self.topic=topic if topic is not None else os.getenv("INGESTION_TOPIC","")
        self.client=client
    def notify(self,tenant,job):
        if not self.topic: return False
        try:
            if self.client is None:
                from google.cloud import pubsub_v1
                self.client=pubsub_v1.PublisherClient()
            future=self.client.publish(self.topic,job.encode("ascii"),tenant=tenant)
            def completed(done):
                try: done.result()
                except Exception: log.warning("Ingestion notification failed; durable polling will recover")
            future.add_done_callback(completed)
            return True
        except Exception:
            # Queue insert already committed. Periodic DB sweeper will recover it.
            log.warning("Ingestion notification failed; durable polling will recover")
            return False
