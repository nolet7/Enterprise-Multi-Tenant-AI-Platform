"""Independent worker: Pub/Sub notification plus durable fallback sweep."""
import os
import signal
import time
import logging
import re
from platform_app.main import app

log=logging.getLogger(__name__)
def run_once(token, subscriber=None, subscription=None):
    # A failed publish, deleted message or expired lease is repaired by this sweep.
    result=app.state.process_ingestion(token)
    if not subscriber: return result
    try:
        response=subscriber.pull(request={"subscription":subscription,"max_messages":1},timeout=5)
    except Exception:
        return result
    for item in response.received_messages:
        try:
            job=item.message.data.decode("ascii")
            if re.fullmatch(r"[a-f0-9]{32}",job):
                app.state.process_ingestion(token,job)
            # The job ledger is authoritative, including failed attempts.
            subscriber.acknowledge(request={"subscription":subscription,"ack_ids":[item.ack_id]},timeout=5)
        except Exception:
            log.warning("Ingestion delivery incomplete; message may redeliver")
    return result

def main():
    token=os.environ["PLATFORM_TOKEN"]
    subscription=os.getenv("INGESTION_SUBSCRIPTION","")
    subscriber=None
    if subscription:
        from google.cloud import pubsub_v1
        subscriber=pubsub_v1.SubscriberClient()
    stop=False
    def shutdown(*_):
        nonlocal stop
        stop=True
    signal.signal(signal.SIGTERM,shutdown)
    signal.signal(signal.SIGINT,shutdown)
    try:
        while not stop:
            try:
                result=run_once(token,subscriber,subscription)
                app.state.recover_workflow(token)
                app.state.process_studio_evaluation(token)
                app.state.deliver_action(token)
                if result["status"]=="idle": time.sleep(2)
            except Exception:
                log.warning("Worker processing failed; will retry")
                time.sleep(5)
    finally:
        if subscriber: subscriber.close()
        app.state.close_worker()
if __name__=="__main__": main()
