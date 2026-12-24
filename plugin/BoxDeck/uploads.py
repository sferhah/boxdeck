"""A file sent by the browser, in pieces (the web server keeps each request in memory). The token that
allows the pieces is given once the root password was checked."""
from __future__ import annotations
import secrets

from .core import Json

PIECE = 8 * 1024 * 1024  # the largest piece


class Incoming(object):
    """One file at a time. begins: how such a file starts; wrong: what to say if it doesn't."""

    def __init__(self, begins: bytes, wrong: str) -> None:
        self.begins, self.wrong = begins, wrong
        self.path, self.token, self.size, self.done = "", "", 0, 0

    def open(self, path: str, size: int) -> Json:
        with open(path, "wb"):
            pass
        self.path, self.token, self.size, self.done = path, secrets.token_urlsafe(18), size, 0
        return {"token": self.token, "piece": PIECE // 2}

    def close(self) -> None:
        self.token, self.size, self.done = "", 0, 0

    def owns(self, token: object) -> bool:
        return bool(self.token) and isinstance(token, str) and secrets.compare_digest(token.encode(), self.token.encode())

    def add(self, at: int, data: bytes) -> int:
        """The next piece; gives how much is there. A piece sent again is taken once."""
        if at + len(data) == self.done and data:
            return self.done
        if at != self.done or len(data) > PIECE or at + len(data) > self.size:
            raise ValueError("A piece of the file is missing: start again")
        if at == 0 and not data.startswith(self.begins):
            raise ValueError(self.wrong)
        with open(self.path, "ab") as f:
            f.write(data)
        self.done += len(data)
        return self.done

    def whole(self, token: object) -> str:
        """The file's path, once all of it is there."""
        if not self.owns(token) or self.done != self.size:
            raise ValueError("The file has not arrived whole: start again")
        return self.path
