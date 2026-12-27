"""`Http`: the small HTTP client a plugin gets as `self.http`.

Any method, headers, query, body and login, with a timeout on the whole request. A failure is an `HttpError` whose text
is safe to log: no query, no login and no long path segment, since those are where services put their tokens. A JSON
answer is kept in the history as a raw response, unless the call says `record=False`.

	status = await self.http.json('http://meter.local/status')
	await self.http.json(url, method='POST', body={'query': '...'}, headers={'Authorization': f'Bearer {token}'})
	page = await self.http.text(url, auth=('user', password))
"""
import asyncio
import json
import time
from email.utils import parsedate_to_datetime
from typing import Any, Mapping, Optional, Tuple
from urllib.parse import urlsplit

import aiohttp

from LevityDash.lib.plugins import history

__all__ = ['Http', 'HttpError', 'redactUrl', 'retryAfter']

#: Seconds a request may take, whatever it is stuck in.
TIMEOUT = 15.0
USER_AGENT = 'LevityDash'
#: A path segment longer than this is taken for a token (a private calendar link, a webhook) and not logged.
LONGEST_SEGMENT = 24
MAX_RETRY = 86400.0


def redactUrl(url: Any) -> str:
	"""`url` as it may be logged: scheme, host, port and path; the query, the login and long path segments left out."""
	try:
		parts = urlsplit(str(url))
		host, port = parts.hostname or '', parts.port
	except ValueError:
		return '(unreadable URL)'
	path = '/'.join('…' if len(segment) > LONGEST_SEGMENT else segment for segment in parts.path.split('/'))
	return f'{parts.scheme}://{host}{f":{port}" if port else ""}{path}{"?…" if parts.query else ""}'


def retryAfter(headers: Optional[Mapping[str, str]], now: Optional[float] = None) -> Optional[float]:
	"""Seconds a server asks to be left alone for: `Retry-After` (seconds or a date) or `x-ratelimit-reset`, else None."""
	if headers is None:
		return None
	now = time.time() if now is None else now
	for name in ('Retry-After', 'x-ratelimit-reset'):
		value = str(headers.get(name) or '').strip()
		if not value:
			continue
		try:
			seconds = float(value)
		except ValueError:
			try:
				seconds = parsedate_to_datetime(value).timestamp() - now
			except (TypeError, ValueError):
				continue
		else:
			if seconds != seconds:
				continue
			if seconds > 1e12:  # a reset given as epoch milliseconds
				seconds = seconds / 1000.0 - now
			elif seconds > 1e9:  # ... or as an epoch time, not a wait
				seconds -= now
		return min(MAX_RETRY, max(0.0, seconds))
	return None


class HttpError(Exception):
	"""A request that did not give what was asked. `str()` is safe to log. `status` is None when no answer came."""

	def __init__(self, message: str, status: Optional[int] = None, headers: Optional[Mapping[str, str]] = None, body: str = ''):
		super().__init__(message)
		self.status = status
		self.headers = headers
		#: The start of the answer, for a plugin to look at. Not in the message: an answer may repeat a token.
		self.body = body

	@property
	def retryAfter(self) -> Optional[float]:
		return retryAfter(self.headers)


class Http:
	"""One plugin's client. The session is made on first use, on the plugin's loop, and closed when the plugin stops."""

	def __init__(self, plugin: Any):
		self.plugin = plugin
		self._session: Optional[aiohttp.ClientSession] = None

	async def json(self, url: str, *, record: bool | str = True, **kwargs) -> Any:
		"""The answer read as JSON, whatever content type the server gives it.

		`record` keeps it in the history: False for what should not be stored, a name when one address answers several
		questions.
		"""
		text = await self.text(url, **kwargs)
		try:
			data = json.loads(text)
		except ValueError as e:
			raise HttpError(f'{redactUrl(url)}: the answer is not JSON ({e})', status=200, body=text[:300]) from None
		if record:
			history.recordRaw(self.plugin, record if isinstance(record, str) else redactUrl(url), data)
		return data

	async def text(self, url: str, **kwargs) -> str:
		return (await self.request(url, **kwargs))[2]

	async def request(self, url: str, *, method: str = 'GET', params: Optional[Mapping[str, Any]] = None,
			headers: Optional[Mapping[str, str]] = None, body: Any = None, auth: Optional[Tuple[str, str]] = None,
			timeout: float = TIMEOUT, verifyTls: bool = True) -> tuple[int, Mapping[str, str], str]:
		"""`(status, headers, text)` of a good (2xx) answer. Anything else raises `HttpError`.

		`body` is sent as JSON when it is a mapping or a list, and as it is when it is text or bytes. `verifyTls=False` is
		for a device on your own network with a certificate it signed itself.
		"""
		options: dict = {'params': params, 'headers': headers, 'timeout': aiohttp.ClientTimeout(total=timeout)}
		if isinstance(body, (str, bytes)):
			options['data'] = body
		elif body is not None:
			options['json'] = body
		if auth is not None:
			options['auth'] = aiohttp.BasicAuth(*auth)
		if not verifyTls:
			options['ssl'] = False
		where = redactUrl(url)
		if self._session is None or self._session.closed:
			self._session = aiohttp.ClientSession(headers={'User-Agent': USER_AGENT})
		try:
			async with self._session.request(method.upper(), url, **options) as response:
				text = await response.text(errors='replace')
				if not 200 <= response.status < 300:
					raise HttpError(f'{where}: {response.status} {response.reason or ""}'.rstrip(), response.status, response.headers.copy(), text[:300])
				return response.status, response.headers.copy(), text
		except asyncio.TimeoutError:
			raise HttpError(f'{where}: no answer in {timeout:g} s') from None
		except (aiohttp.ClientConnectionError, OSError) as e:
			raise HttpError(f'{where}: {e or type(e).__name__}') from None
		except aiohttp.ClientError as e:  # its text can hold the whole URL
			raise HttpError(f'{where}: {type(e).__name__}') from None

	async def close(self) -> None:
		session, self._session = self._session, None
		if session is not None:
			await session.close()
