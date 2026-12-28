"""For a check script that does the person's part in its own test service, such as setting it up or choosing a theme.

Neyvia takes that only from its own window, which every browser names in two headers; a program sends neither and is refused with
403. own_window(base) gives that window's headers, for a service the check started. Never for the Neyvia a person uses: there a
script stays a program. own_window.mjs is the same for Node.
"""
from __future__ import annotations

from urllib.parse import urlsplit

INSTALLED = {47880, 47881, 47926}


def own_window(base: str) -> dict[str, str]:
    url = urlsplit(base)
    if url.hostname not in {"127.0.0.1", "localhost", "::1"} or not url.port or url.port in INSTALLED:
        raise ValueError(f"{url.scheme}://{url.netloc} is not a check's own test service")
    return {"Origin": f"{url.scheme}://{url.netloc}", "Sec-Fetch-Site": "same-origin"}
