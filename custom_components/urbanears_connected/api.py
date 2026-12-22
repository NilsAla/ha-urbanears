"""Async client for the local FSAPI of Urbanears Connected speakers."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
import re
from typing import Any
from urllib.parse import quote
from xml.etree.ElementTree import Element, ParseError

import aiohttp
from defusedxml import DefusedXmlException
from defusedxml import ElementTree as ET
from yarl import URL

NODE_PREFIX = "netRemote."
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)

# Longer GET_MULTIPLE requests are answered with an empty reply (measured on
# firmware 1.3.26: 371 characters work, 438 do not).
MAX_MULTI_QUERY_LENGTH = 350

# Long radio folders are loaded from the internet in blocks of 100 entries. Until
# the next block is there, the speaker answers with a timeout.
LIST_ATTEMPTS = 4
LIST_RETRY_DELAY = 0.5

NAV_PARENT = 0xFFFFFFFF
NAV_READY = {"1", "4"}
NAV_WAITING = "0"

_ILLEGAL_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")

type Value = int | str | None


class FsApiError(Exception):
    """The speaker rejected a request."""

    def __init__(self, message: str, status: str | None = None) -> None:
        """Initialize the error."""
        super().__init__(message)
        self.status = status


class FsApiConnectionError(FsApiError):
    """The speaker cannot be reached."""


class FsApiAuthError(FsApiError):
    """The PIN is wrong."""


@dataclass(frozen=True, slots=True)
class NavItem:
    """An entry of the internet radio directory."""

    key: int
    name: str
    type: int
    artwork: str | None = None

    @property
    def is_folder(self) -> bool:
        """Return if the entry can be opened."""
        return self.type == 0

    @property
    def is_station(self) -> bool:
        """Return if the entry can be played."""
        return self.type == 1

    @property
    def is_search(self) -> bool:
        """Return if the entry expects a search term."""
        return self.type == 2


def _parse_value(element: Element | None) -> Value:
    """Convert a typed FSAPI value."""
    if element is None or len(element) == 0:
        return None
    typed = element[0]
    text = typed.text or ""
    if typed.tag in ("c8_array", "array"):
        return text.strip()
    try:
        return int(text)
    except ValueError:
        return None


class FsApi:
    """Talk to one speaker."""

    def __init__(self, session: aiohttp.ClientSession, host: str, pin: str) -> None:
        """Initialize the client."""
        self._session = session
        self.host = host
        self._pin = pin
        # The web server in the speaker is tiny: never send requests in parallel.
        self._request_lock = asyncio.Lock()
        # Browsing is a stateful sequence of requests that must not interleave.
        self._nav_lock = asyncio.Lock()

    async def _fetch(self, path: str) -> str:
        """Fetch a path below /fsapi."""
        # encoded=True keeps the exact encoding: the speaker does not decode "+".
        url = URL(f"http://{self.host}/fsapi/{path}", encoded=True)
        async with self._request_lock:
            try:
                async with self._session.get(url, timeout=REQUEST_TIMEOUT) as response:
                    if response.status == 403:
                        raise FsApiAuthError("The speaker rejected the PIN")
                    if response.status != 200:
                        raise FsApiConnectionError(f"HTTP status {response.status}")
                    return (await response.read()).decode("utf-8", "replace")
            except (aiohttp.ClientError, TimeoutError) as err:
                raise FsApiConnectionError(
                    f"Cannot reach the speaker: {err or type(err).__name__}"
                ) from err

    async def _request(self, operation: str, query: str = "") -> Element:
        """Send a request and parse the reply."""
        text = await self._fetch(f"{operation}?pin={quote(self._pin, safe='')}{query}")
        try:
            return ET.fromstring(_ILLEGAL_XML.sub("", text))
        except (ParseError, DefusedXmlException) as err:
            raise FsApiError(f"Invalid reply to {operation}") from err

    @staticmethod
    def _raise_for_status(root: Element, operation: str) -> None:
        """Raise unless the speaker accepted the request."""
        if (status := root.findtext("status")) != "FS_OK":
            raise FsApiError(f"{operation} failed: {status}", status)

    async def get(self, node: str) -> Value:
        """Read one node."""
        operation = f"GET/{NODE_PREFIX}{node}"
        root = await self._request(operation)
        self._raise_for_status(root, operation)
        return _parse_value(root.find("value"))

    async def get_many(self, nodes: Iterable[str]) -> dict[str, Value]:
        """Read several nodes; nodes the speaker cannot provide are None."""
        result: dict[str, Value] = {}
        query = ""
        chunks: list[str] = []
        for node in nodes:
            result[node] = None
            part = f"&node={NODE_PREFIX}{node}"
            if query and len(query) + len(part) > MAX_MULTI_QUERY_LENGTH:
                chunks.append(query)
                query = ""
            query += part
        if query:
            chunks.append(query)
        for chunk in chunks:
            root = await self._request("GET_MULTIPLE", chunk)
            for item in root.iter("fsapiResponse"):
                node = (item.findtext("node") or "").removeprefix(NODE_PREFIX)
                if node in result and item.findtext("status") == "FS_OK":
                    result[node] = _parse_value(item.find("value"))
        return result

    async def set(self, node: str, value: int | str) -> None:
        """Write one node."""
        operation = f"SET/{NODE_PREFIX}{node}"
        root = await self._request(operation, f"&value={quote(str(value), safe='')}")
        self._raise_for_status(root, operation)

    async def get_list(
        self, node: str, *, limit: int = 100, page_size: int = 20
    ) -> list[dict[str, Any]]:
        """Read a list node page by page; stop early if the speaker does."""
        items: list[dict[str, Any]] = []
        last_key = -1
        while len(items) < limit:
            count = min(page_size, limit - len(items))
            operation = f"LIST_GET_NEXT/{NODE_PREFIX}{node}/{last_key}"
            for attempt in range(LIST_ATTEMPTS):
                if attempt:
                    await asyncio.sleep(LIST_RETRY_DELAY)
                root = await self._request(operation, f"&maxItems={count}")
                if (status := root.findtext("status")) != "FS_TIMEOUT":
                    break
            if status == "FS_LIST_END" or (status == "FS_TIMEOUT" and items):
                break
            self._raise_for_status(root, operation)
            page = root.findall("item")
            for element in page:
                item: dict[str, Any] = {"key": int(element.get("key", "0"))}
                for field in element.findall("field"):
                    item[field.get("name", "").lower()] = _parse_value(field)
                items.append(item)
            if not page or root.find("listend") is not None:
                break
            last_key = items[-1]["key"]
        return items

    # Presets

    async def get_presets(self, slots: int) -> dict[int, dict[str, Any]]:
        """Return the used preset slots, counted from 0."""
        async with self._nav_lock:
            await self.set("nav.state", 1)
            items = await self.get_list("nav.presets", limit=slots, page_size=slots)
        return {item["key"]: item for item in items if item.get("name")}

    async def select_preset(self, slot: int) -> None:
        """Play a preset."""
        async with self._nav_lock:
            await self.set("nav.state", 1)
            await self.set("nav.action.selectPreset", slot)

    async def delete_preset(self, slot: int) -> None:
        """Clear a preset."""
        async with self._nav_lock:
            await self.set("nav.state", 1)
            await self.set("nav.preset.delete", slot)

    # Internet radio directory

    async def _nav_wait(self) -> None:
        """Wait until the directory finished loading."""
        for _ in range(40):
            status = str(await self.get("nav.status"))
            if status in NAV_READY:
                return
            if status != NAV_WAITING:
                break
            await asyncio.sleep(0.25)
        raise FsApiError("The radio directory is not available", "NAV_FAILED")

    async def _nav_open(self, path: Iterable[int], term: str | None) -> None:
        """Open a folder from the root; a search folder consumes the term."""
        # Leaving and entering navigation resets the position to the root.
        await self.set("nav.state", 0)
        await self.set("nav.state", 1)
        await self._nav_wait()
        if term is not None:
            await self._nav_open_search(term)
        for key in path:
            await self.set("nav.action.navigate", key)
            await self._nav_wait()

    async def _nav_items(self, limit: int) -> list[NavItem]:
        """List the open folder."""
        return [
            NavItem(
                key=item["key"],
                name=str(item.get("name") or ""),
                type=item.get("type") or 0,
                artwork=item.get("graphicuri") or None,
            )
            for item in await self.get_list("nav.list", limit=limit)
        ]

    async def _nav_open_search(self, term: str) -> None:
        """Find the search entry one level below the root and run a search."""
        for folder in reversed(await self._nav_items(20)):
            if not folder.is_folder:
                continue
            await self.set("nav.action.navigate", folder.key)
            try:
                await self._nav_wait()
                items = await self._nav_items(20)
            except FsApiConnectionError:
                raise
            except FsApiError:
                items = []
            if search := next((item for item in items if item.is_search), None):
                await self.set("nav.searchTerm", term)
                await self.set("nav.action.navigate", search.key)
                await self._nav_wait()
                return
            await self.set("nav.action.navigate", NAV_PARENT)
            await self._nav_wait()
        raise FsApiError("The radio directory offers no search", "NAV_FAILED")

    async def browse(
        self, path: Iterable[int], term: str | None = None, *, limit: int = 200
    ) -> tuple[list[NavItem], int]:
        """Return the entries of a folder and how many there are in total."""
        async with self._nav_lock:
            await self._nav_open(path, term)
            total = await self.get("nav.numItems")
            items = await self._nav_items(limit) if total else []
        return items, max(int(total or 0), len(items))

    async def play_item(self, path: list[int], term: str | None = None) -> None:
        """Play a station from the directory."""
        async with self._nav_lock:
            await self._nav_open(path[:-1], term)
            await self.set("nav.action.selectItem", path[-1])

    async def play_search(self, term: str) -> str | None:
        """Play the best match for a station name and return its name."""
        wanted = term.strip().casefold()

        def rank(item: NavItem) -> int:
            name = item.name.casefold()
            return 0 if name == wanted else 1 if name.startswith(wanted) else 2

        async with self._nav_lock:
            await self._nav_open((), term)
            items = await self._nav_items(20) if await self.get("nav.numItems") else []
            for item in sorted(items, key=rank):
                if item.is_station:
                    await self.set("nav.action.selectItem", item.key)
                    return item.name
                if not item.is_folder or rank(item) == 2:
                    continue
                # Stations with podcasts are folders that contain the station.
                await self.set("nav.action.navigate", item.key)
                await self._nav_wait()
                for content in await self._nav_items(20):
                    if content.is_station:
                        await self.set("nav.action.selectItem", content.key)
                        return content.name
                await self.set("nav.action.navigate", NAV_PARENT)
                await self._nav_wait()
        return None
