"""Bounded per-process admission and streaming request-size protection."""
import asyncio
from starlette.responses import JSONResponse

class AdmissionGuard:
    def __init__(self, app, max_active=64, max_body=600000, on_reject=None):
        if max_active < 1 or max_body < 1:
            raise ValueError("Invalid admission limits")
        self.app, self.max_active, self.max_body = app, max_active, max_body
        self.active = 0
        self.on_reject = on_reject or (lambda status: None)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] in ("/healthz", "/readyz", "/metrics"):
            return await self.app(scope, receive, send)

        async def reject(status, detail):
            self.on_reject(status)
            await JSONResponse({"detail": detail}, status_code=status,
                               headers={"Retry-After": "1"} if status == 503 else {})(scope, receive, send)

        # No await between checking and increasing: each event loop owns its count.
        if self.active >= self.max_active:
            return await reject(503, "Service busy")
        self.active += 1
        try:
            lengths = [v for k,v in scope["headers"] if k == b"content-length"]
            if lengths and (len(lengths) != 1 or not lengths[0].isdigit() or len(lengths[0]) > 12
                            or int(lengths[0]) > self.max_body):
                return await reject(413, "Request too large")
            data = bytearray()
            try:
                async with asyncio.timeout(10):
                    while True:
                        msg = await receive()
                        if msg["type"] == "http.disconnect":
                            return
                        chunk=msg.get("body", b"")
                        if len(data)+len(chunk)>self.max_body:
                            return await reject(413, "Request too large")
                        data.extend(chunk)
                        if not msg.get("more_body", False):
                            break
            except TimeoutError:
                return await reject(408, "Request body timeout")
            delivered = False

            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": bytes(data), "more_body": False}
                return await receive()

            await self.app(scope, replay, send)
        finally:
            self.active -= 1
