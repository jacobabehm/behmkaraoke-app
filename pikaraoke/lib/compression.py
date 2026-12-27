"""Smaller pages for phones on slow Wi-Fi."""

import gzip

from flask import Response, request

_WORTH_IT = 2000
_TYPES = ("text/html", "application/json")


def compress(response: Response) -> Response:
    """Gzip a page or a JSON answer. Files and streams go out as they are."""
    if (
        response.direct_passthrough
        or response.is_streamed
        or response.status_code != 200
        or response.mimetype not in _TYPES
        or "Content-Encoding" in response.headers
        or "gzip" not in request.accept_encodings
        or len(response.get_data()) < _WORTH_IT
    ):
        return response
    response.set_data(gzip.compress(response.get_data(), 5))
    response.headers["Content-Encoding"] = "gzip"
    response.vary.add("Accept-Encoding")
    return response
