from starlette.responses import PlainTextResponse


class RequestBodyLimitMiddleware:
    """Reject HTTP bodies over max_bytes, including chunked requests without Content-Length."""

    def __init__(self, app, *, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        content_length = None
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    content_length = int(value)
                except ValueError:
                    content_length = None
                break
        if content_length is not None:
            if content_length > self.max_bytes:
                response = PlainTextResponse("Request body too large.", status_code=413)
                await response(scope, receive, send)
                return
            # Size is already known, so stream the body without holding it in memory.
            await self.app(scope, receive, send)
            return
        buffered = []
        received = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                buffered.append(message)
                break
            if message["type"] != "http.request":
                buffered.append(message)
                continue
            body = message.get("body", b"")
            received += len(body)
            if received > self.max_bytes:
                response = PlainTextResponse("Request body too large.", status_code=413)
                await response(scope, receive, send)
                return
            buffered.append(message)
            if not message.get("more_body", False):
                break
        pending = buffered

        async def replay_receive():
            if pending:
                return pending.pop(0)
            return await receive()

        await self.app(scope, replay_receive, send)
