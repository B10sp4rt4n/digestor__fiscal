"""Bound uploads before persistence, queue creation and ZIP decompression."""
import json

from fastapi import HTTPException
from app.core.config import settings


async def read_upload(file, limit):
    if getattr(file, "size", None) is not None and file.size > limit:
        raise HTTPException(413, "El archivo supera el tamaño permitido.")
    chunks, size = [], 0
    while True:
        chunk = await file.read(min(65536, limit - size + 1))
        if not chunk:
            return b"".join(chunks)
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, "El archivo supera el tamaño permitido.")
        chunks.append(chunk)


class BodyLimitMiddleware:
    """Bound multipart/JSON before a parser can spool an unbounded request."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        limit = 16384 if scope.get("path", "").startswith("/auth/") else settings.UPLOAD_MAX_REQUEST_BYTES
        headers = dict(scope.get("headers", []))
        try:
            length = int(headers.get(b"content-length", b"0"))
            if length < 0:
                raise ValueError()
        except ValueError:
            return await self.reject(send, 400, "Content-Length inválido.")
        if length > limit:
            return await self.reject(send, 413, "La solicitud supera el tamaño permitido.")
        body, size = bytearray(), 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > limit:
                return await self.reject(send, 413, "La solicitud supera el tamaño permitido.")
            body.extend(message.get("body", b""))
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    @staticmethod
    async def reject(send, code, detail):
        body = json.dumps({"detail": detail}).encode()
        await send({"type": "http.response.start", "status": code,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
