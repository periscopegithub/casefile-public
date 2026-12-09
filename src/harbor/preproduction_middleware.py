from collections import OrderedDict
from hashlib import sha256
from time import monotonic

from fastapi import HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from harbor.config import Settings
from harbor.personal_gate import require_loopback
from harbor.preproduction_gate import require_remote_transport


class PreproductionMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, settings: Settings):
        super().__init__(app)
        self.settings = settings
        self.windows: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self.global_window = (monotonic(), 0)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        try:
            if self.settings.deployment_profile == "preproduction":
                require_remote_transport(request, self.settings)
                if request.url.path.rstrip("/") in {
                    "/api/personal-ai/connect",
                    "/api/personal-ai/callback",
                    "/api/personal-ai/test",
                }:
                    raise HTTPException(404, "Not found")
            else:
                require_loopback(request, callback=True)
                if str(request.base_url).rstrip("/") != self.settings.preproduction_console_origin:
                    raise HTTPException(403, "Use the configured local connection console")
                if request.url.path.startswith("/api/") and not (
                    request.url.path in {"/api/config", "/api/session"}
                    or request.url.path.startswith("/api/personal-ai/")
                ):
                    raise HTTPException(404, "Not found")
            if (
                request.url.path.startswith("/api/")
                and request.method not in {"GET", "HEAD", "OPTIONS"}
                and request.headers.get("x-casefile-release")
                != self.settings.preproduction_release_id
            ):
                raise HTTPException(409, "Maintenance: application releases differ; reload later")
            self.limit(request)
            response = await call_next(request)
        except HTTPException as exc:
            response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        response.headers.update(
            {
                "Cache-Control": "private, no-store",
                "CDN-Cache-Control": "no-store",
                "Vercel-CDN-Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "X-Robots-Tag": "noindex, nofollow",
            }
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            f"connect-src 'self' {self.settings.supabase_url}; "
            "frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        return response

    def limit(self, request: Request) -> None:
        key = sha256(request.headers.get("authorization", "anonymous").encode()).hexdigest()
        current = monotonic()
        global_start, global_count = self.global_window
        if current - global_start >= 60:
            global_start, global_count = current, 0
        self.global_window = (global_start, global_count + 1)
        if global_count >= 600:
            raise HTTPException(429, "Application busy; wait before trying again")
        start, count = self.windows.pop(key, (current, 0))
        if current - start >= 60:
            start, count = current, 0
        self.windows[key] = (start, count + 1)
        while len(self.windows) > 1024:
            self.windows.popitem(last=False)
        if count >= 180:
            raise HTTPException(429, "Too many requests; wait before trying again")
