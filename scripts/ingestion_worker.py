"""Durable tenant-scoped ingestion worker, operated with a tenant-admin token."""
import os
import signal
import time
import httpx

def main():
    url=os.getenv("PLATFORM_URL","http://127.0.0.1:8000")
    token=os.environ["PLATFORM_TOKEN"]
    stop=False
    def shutdown(*_):
        nonlocal stop
        stop=True
    signal.signal(signal.SIGTERM,shutdown)
    signal.signal(signal.SIGINT,shutdown)
    with httpx.Client(base_url=url,headers={"Authorization":"Bearer "+token},timeout=90,trust_env=False) as client:
        while not stop:
            try:
                response=client.post("/v1/ingestion-jobs/process")
                response.raise_for_status()
                print("Ingestion worker:",response.json()["status"],flush=True)
            except httpx.HTTPError:
                print("Ingestion worker: API request failed",flush=True)
            time.sleep(3)
if __name__=="__main__": main()
