"""Local Chinese interface over the same authenticated API."""

from importlib.resources import files

from starlette.responses import Response
from starlette.routing import Route

_ASSETS = files(__name__)
_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}


def asset(name, media_type):
    async def serve(_):
        return Response(_ASSETS.joinpath(name).read_bytes(), media_type=media_type, headers=_HEADERS)
    return serve


routes = [
    Route("/", asset("index.html", "text/html")),
    Route("/ui/console.css", asset("console.css", "text/css")),
    Route("/ui/console.js", asset("console.js", "text/javascript")),
]
