"""`self.http`: requests against a server on this machine, and what may be said about a failed one."""
import asyncio
import time

import pytest
from aiohttp import web

from LevityDash.lib.plugins import history
from LevityDash.lib.plugins.web.http import Http, HttpError, redactUrl, retryAfter


async def _serve(handler, use):
	app = web.Application()
	app.router.add_route('*', '/{tail:.*}', handler)
	runner = web.AppRunner(app)
	await runner.setup()
	site = web.TCPSite(runner, '127.0.0.1', 0)
	await site.start()
	http = Http(type('P', (), {'name': 'P'})())
	try:
		return await use(http, f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}')
	finally:
		await http.close()
		await runner.cleanup()


def run(handler, use):
	return asyncio.run(_serve(handler, use))


def test_method_headers_query_body_and_login_arrive():
	async def handler(request):
		return web.json_response({
			'method': request.method, 'token': request.headers.get('X-Token'), 'agent': request.headers['User-Agent'],
			'q': request.query.get('q'), 'body': await request.json(), 'auth': request.headers.get('Authorization', '')[:6],
		})

	answer = run(handler, lambda http, url: http.json(
		f'{url}/x', method='post', headers={'X-Token': 't'}, params={'q': '1'}, body={'a': 1}, auth=('u', 'p')))
	assert answer == {'method': 'POST', 'token': 't', 'agent': 'LevityDash', 'q': '1', 'body': {'a': 1}, 'auth': 'Basic '}


def test_json_is_read_whatever_type_the_server_names():
	async def handler(request):
		return web.Response(text='{"a": 1}', content_type='text/html')
	assert run(handler, lambda http, url: http.json(url)) == {'a': 1}


def test_an_answer_is_kept_without_its_query(monkeypatch):
	kept = []
	monkeypatch.setattr(history, 'recordRaw', lambda plugin, name, data: kept.append(name))

	async def handler(request):
		return web.json_response({})

	async def use(http, url):
		await http.json(f'{url}/a?key=secret')
		await http.json(f'{url}/a', record=False)
		await http.json(f'{url}/a', record='status')
	run(handler, use)
	assert len(kept) == 2 and 'secret' not in kept[0] and kept[1] == 'status'


def test_a_refusal_carries_its_status_and_its_wait_but_no_secret():
	async def handler(request):
		return web.Response(status=429, text='key secret123 is over its limit', headers={'Retry-After': '120'})
	with pytest.raises(HttpError) as caught:
		run(handler, lambda http, url: http.json(f'{url}/v1?key=secret123'))
	assert caught.value.status == 429 and caught.value.retryAfter == 120
	assert 'secret123' not in str(caught.value) and 'secret123' in caught.value.body


def test_no_answer_no_json_and_no_server():
	async def slow(request):
		await asyncio.sleep(5)

	async def page(request):
		return web.Response(text='<html>')
	with pytest.raises(HttpError, match='no answer in 0.1 s'):
		run(slow, lambda http, url: http.json(url, timeout=0.1))
	with pytest.raises(HttpError, match='not JSON'):
		run(page, lambda http, url: http.json(url))
	with pytest.raises(HttpError):
		run(page, lambda http, url: http.json('http://127.0.0.1:9/?key=secret'))
	with pytest.raises(HttpError) as caught:
		run(page, lambda http, url: http.json('nonsense?key=secret'))
	assert 'secret' not in str(caught.value)


def test_what_a_url_looks_like_in_the_log():
	assert redactUrl('https://me:pw@host.example:8443/cal/0123456789abcdef0123456789abcdef/basic.ics?token=x') == 'https://host.example:8443/cal/…/basic.ics?…'
	assert redactUrl('http://pi.local/data/aircraft.json') == 'http://pi.local/data/aircraft.json'


def test_retry_after_in_all_its_spellings():
	now = time.time()
	assert retryAfter({'Retry-After': '30'}) == 30
	assert 100 <= retryAfter({'x-ratelimit-reset': str(int(now) + 120)}) <= 125
	assert 100 <= retryAfter({'x-ratelimit-reset': str(int(now * 1000) + 120000)}) <= 125
	assert retryAfter({'Retry-After': 'Wed, 21 Oct 2026 07:28:00 GMT'}, now=1792567680 - 60) == 60
	assert retryAfter({'Retry-After': '999999'}) == 86400
	assert retryAfter({'Retry-After': 'soon'}) is None and retryAfter({}) is None and retryAfter(None) is None
