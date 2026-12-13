# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from typing import Iterable

import asyncio

from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState


class ScriptWSManager:

    def __init__(self):
        self.active_connections: list[WebSocket] = []
        # 同一连接的发送必须串行：端点刚 accept 就进入 active_connections，
        # 后台的 state/log 广播协程可能与端点的初始 state/schedule 发送并发；
        # 并发 send 会抛错，被广播的清理逻辑误判为死连接并 close，
        # 端点随后在 receive_text 抛 "WebSocket is not connected"。
        self._send_locks: dict[int, asyncio.Lock] = {}

    def _send_lock(self, ws: WebSocket) -> asyncio.Lock:
        lock = self._send_locks.get(id(ws))
        if lock is None:
            lock = asyncio.Lock()
            self._send_locks[id(ws)] = lock
        return lock

    async def connect(self, ws: WebSocket, register: bool = True):
        # 等待连接
        await ws.accept()
        if register:
            self.register_connection(ws)

    def register_connection(self, ws: WebSocket) -> None:
        if ws not in self.active_connections:
            self.active_connections.append(ws)

    async def disconnect(self, ws: WebSocket):
        # 关闭时移除 ws 对象，重复调用也应安全
        if ws in self.active_connections:
            self.active_connections.remove(ws)
        self._send_locks.pop(id(ws), None)
        if ws.client_state == WebSocketState.DISCONNECTED:
            return
        try:
            # 给前端发送最后一次关闭信号
            await ws.close()
        except (RuntimeError, WebSocketDisconnect):
            return
        except Exception:
            return

    async def send_text(self, ws: WebSocket, message: str) -> bool:
        return await self._send(ws, ws.send_text, message)

    async def send_json(self, ws: WebSocket, data: dict) -> bool:
        return await self._send(ws, ws.send_json, data)

    async def broadcast(self, message: str):
        # 广播消息
        await self._broadcast(self.active_connections, lambda connection: connection.send_text(message))

    async def broadcast_state(self, data: dict):
        # 广播自身的状态
        await self._broadcast(self.active_connections, lambda connection: connection.send_json(data))

    async def broadcast_log(self, log: str):
        # 广播日志
        await self._broadcast(self.active_connections, lambda connection: connection.send_text(log))

    @staticmethod
    def _is_closed(ws: WebSocket) -> bool:
        return (ws.client_state == WebSocketState.DISCONNECTED
                or ws.application_state == WebSocketState.DISCONNECTED)

    async def _send(self, ws: WebSocket, sender, payload) -> bool:
        if self._is_closed(ws):
            await self.disconnect(ws)
            return False
        try:
            async with self._send_lock(ws):
                await sender(payload)
            return True
        except (RuntimeError, WebSocketDisconnect):
            await self.disconnect(ws)
            return False
        except Exception:
            await self.disconnect(ws)
            return False

    async def _broadcast(self, connections: Iterable[WebSocket], sender_factory) -> None:
        dead_connections: list[WebSocket] = []
        for connection in list(connections):
            if self._is_closed(connection):
                dead_connections.append(connection)
                continue
            try:
                async with self._send_lock(connection):
                    await sender_factory(connection)
            except (RuntimeError, WebSocketDisconnect):
                dead_connections.append(connection)
            except Exception:
                dead_connections.append(connection)
        for connection in dead_connections:
            await self.disconnect(connection)




