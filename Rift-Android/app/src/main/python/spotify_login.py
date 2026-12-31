"""Short-lived PKCE browser handoff for the loopback Android WebView."""
import json
import requests
import re
import time
from threading import Lock
from urllib.parse import urlencode

from flask import Blueprint, jsonify, request, Response

spotify = Blueprint('spotify', __name__)
_lock = Lock()
_pending = {}


@spotify.before_request
def local_only():
    host = request.host
    if request.remote_addr != "127.0.0.1" or not re.fullmatch(r"127\.0\.0\.1:\d{1,5}", host):
        return "Local access only", 403
    if request.method == 'POST' and (not request.is_json or
            request.headers.get('Origin') != 'http://' + host):
        return "Invalid origin", 403


@spotify.after_request
def private(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Content-Security-Policy'] = "default-src 'none'; frame-ancestors 'none'"
    return response


def preview(pid):
    if not re.fullmatch('[a-zA-Z0-9]{22}', pid):
        return jsonify(error="Проверьте ссылку Spotify"), 400
    try:
        with requests.get('https://open.spotify.com/embed/playlist/' + pid,
                          timeout=(4, 8), stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError()
            buf = bytearray()
            for chunk in response.iter_content(32768):
                buf.extend(chunk)
                if len(buf) > 2000000:
                    raise ValueError()
        match = re.search(rb'(?s)<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', buf)
        pl = json.loads(match[1])['props']['pageProps']['state']['data']['entity']
        if pl['id'] != pid or not pl['trackList']:
            raise ValueError()
        items = [dict(uri=t.get('uri'), name=t.get('title'), artist=t.get('subtitle'),
                      duration_ms=t.get('duration')) if t.get('entityType') == 'track' else None
                 for t in pl['trackList']]
        return jsonify(name=pl.get('name'), items=items)
    except requests.RequestException:
        return jsonify(error="Нет соединения со Spotify. Проверьте сеть."), 502
    except (ValueError, KeyError, TypeError, AttributeError):
        return jsonify(error="Нет открытых треков. Проверьте ссылку или используйте вход или архив."), 422


@spotify.post('/api/spotify/<action>')
def login(action):
    b = request.get_json()
    if not isinstance(b, dict):
        return jsonify(error="Некорректный запрос"), 400
    if action == 'preview':
        return preview(str(b.get('id', '')))
    nonce = str(b.get('state', ''))
    if not re.fullmatch('[a-zA-Z0-9_-]{43}', nonce):
        return jsonify(error="Некорректный код входа"), 400
    with _lock:
        if action == 'authorize':
            client = str(b.get('client_id', ''))
            challenge = str(b.get('code_challenge', ''))
            if not re.fullmatch('[a-fA-F0-9]{32}', client) or not re.fullmatch('[a-zA-Z0-9_-]{43}', challenge):
                return jsonify(error="Проверьте Client ID"), 400
            _pending.clear()
            _pending.update(nonce=nonce, until=time.monotonic()+600)
            params = dict(client_id=client, response_type='code', state=nonce,
                          code_challenge_method='S256', code_challenge=challenge,
                          redirect_uri='http://' + request.host + '/spotify/callback',
                          scope='playlist-read-private' if b.get('playlist_only') else
                                'playlist-read-private user-library-read')
            return jsonify(url='https://accounts.spotify.com/authorize?' + urlencode(params))
        if _pending.get('until', 0) <= time.monotonic():
            _pending.clear()
        if _pending.get('nonce') != nonce:
            return jsonify(error="Время входа истекло. Начните заново."), 400
        if action == 'cancel':
            _pending.clear()
            return jsonify(ok=True)
        if action == 'poll':
            if 'result' not in _pending:
                return jsonify(waiting=True)
            data = _pending['result']
            _pending.clear()
            return jsonify(data)
        return jsonify(error='Неизвестный запрос'), 400


@spotify.get('/spotify/callback')
def callback():
    state = request.args.get('state', '')
    code = request.args.get('code', '')
    denied = bool(request.args.get('error'))
    with _lock:
        if (state != _pending.get('nonce') or 'result' in _pending or
                time.monotonic() >= _pending.get('until', 0) or
                not (denied or 0 < len(code) <= 4096)):
            return Response('Начните вход заново в Rift.', 400, mimetype='text/plain')
        _pending['result'] = dict(denied=True) if denied else dict(code=code)
    msg = 'Вход отменён.' if denied else 'Ответ Spotify получен.'
    return Response(msg+' Вернитесь в Rift на телефоне.', mimetype='text/plain')
