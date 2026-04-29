"""WebSocket connection manager — one instance shared across the app."""
from __future__ import annotations
import json
from fastapi import WebSocket


class ConnectionManager:
    def __init__(self) -> None:
        self._conns: dict[str, list[WebSocket]] = {}

    async def connect(self, match_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._conns.setdefault(match_id, []).append(ws)

    def disconnect(self, match_id: str, ws: WebSocket) -> None:
        conns = self._conns.get(match_id, [])
        if ws in conns:
            conns.remove(ws)

    async def broadcast(self, match_id: str, data: dict) -> None:
        conns = self._conns.get(match_id, [])
        if not conns:
            return
        msg = json.dumps(data, ensure_ascii=False)
        dead: list[WebSocket] = []
        for ws in list(conns):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(match_id, ws)

    def has_connections(self, match_id: str) -> bool:
        return bool(self._conns.get(match_id))

    async def close_all(self, match_id: str, code: int = 4001, reason: str = "match aborted") -> None:
        conns = self._conns.pop(match_id, [])
        for ws in conns:
            try:
                await ws.close(code=code, reason=reason)
            except Exception:
                pass


manager = ConnectionManager()
