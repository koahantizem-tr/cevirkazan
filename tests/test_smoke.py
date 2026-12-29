import os
os.environ['APP_SECRET'] = 'test-not-for-production-secret-with-32-characters'
os.environ['ADMIN_PASSWORD'] = 'test-password-not-for-production'
os.environ['COOKIE_SECURE'] = 'false'
from fastapi.testclient import TestClient
from app import app


def test_health_and_login():
    with TestClient(app) as client:
        assert client.get('/health').json()['status'] == 'ok'
        assert client.get('/api/state').status_code == 401
        response = client.post('/api/login', json={'password': 'test-password-not-for-production'})
        assert response.status_code == 200
        csrf = response.json()['csrf']
        assert client.get('/api/state').status_code == 200
        assert client.post('/api/stop', json={'phone': '5551234567'}).status_code == 403
        assert client.post('/api/stop', json={'phone': '5551234567'}, headers={'X-CSRF-Token': csrf}).status_code == 200


def test_target_matches(monkeypatch):
    monkeypatch.setenv('APP_SECRET', 'test-secret-long-enough-for-tests')
    monkeypatch.setenv('ADMIN_PASSWORD', 'test-password-long')
    import importlib, app
    app = importlib.reload(app)
    assert app.award_matches_target('500 TL', '500')
    assert not app.award_matches_target('1500 TL', '500')
    assert not app.award_matches_target('50 TL', '500')
    assert not app.award_matches_target('1.000 TL', '500')


def test_settings_validation():
    from app import SettingsIn, award_matches_target
    from pydantic import ValidationError
    assert SettingsIn(phone='5551234567', target='50', interval_seconds=10, max_checks=10000).max_checks == 10000
    try:
        SettingsIn(phone='5551234567', target='50', interval_seconds=0.05, max_checks=1000)
        assert False, 'Limits should be enforced'
    except ValidationError:
        pass
    assert award_matches_target('50 TL', '50')
    assert not award_matches_target('150 TL', '50')


def test_request_count_bounds():
    from app import SettingsIn
    from pydantic import ValidationError
    for count in (1, 100, 1000, 10000):
        assert SettingsIn(phone='5551234567', target='500', interval_seconds=10, max_checks=count).max_checks == count
    for count in (0, 10001):
        try:
            SettingsIn(phone='5551234567', target='500', interval_seconds=10, max_checks=count)
        except ValidationError:
            pass
        else:
            assert False, 'out-of-range request count accepted'


def test_award_selection_ui_and_legacy_target():
    from pathlib import Path
    html = (Path(__file__).parent.parent/'static/index.html').read_text()
    js = (Path(__file__).parent.parent/'static/app.js').read_text()
    for value in ('50', '100', '250', '500', '750', '1000'):
        assert f'<option value="{value}">' in html
    assert 'function normalizeTarget' in js


def test_otp_progress_ui():
    from pathlib import Path
    html = Path('static/index.html').read_text()
    js = Path('static/app.js').read_text()
    assert 'id="otpStatus"' in html and 'aria-live="polite"' in html
    assert "Kod gönderiliyor…" in js
    assert "Cihaz kaydı başarısız" in Path('app.py').read_text()


def test_live_feed_and_backoff_ui():
    from pathlib import Path
    py=Path('app.py').read_text()
    js=Path('static/app.js').read_text()
    html=Path('static/index.html').read_text()
    assert 'def classify_awards' in py
    assert "response.headers.get('Retry-After'" in py
    assert "await asyncio.sleep(cooldown)" in py
    assert "}},5000);" in js
    assert '<details class="settings-card">' in html


def test_pompa_brand_and_remember():
    from pathlib import Path
    html=Path('static/index.html').read_text()
    js=Path('static/app.js').read_text()
    py=Path('app.py').read_text()
    assert '<b>POMPA</b>' in html
    assert '<svg' in html and 'id="remember"' in html
    assert 'BARINDIRMA' not in html and 'id="notice"' not in html
    assert "remember: bool = False" in py and 'max_age=2592000' in py
    assert "remember:$('remember').checked" in js


def test_temporary_session_policy():
    from pathlib import Path
    py=Path('app.py').read_text()
    js=Path('static/app.js').read_text()
    assert 'ACCOUNT_TTL_SECONDS = 15 * 60' in py
    assert "'expires_at': now() + ACCOUNT_TTL_SECONDS" in py
    assert "int(account['expires_at']) <= now()" in py
    assert "log('Ödül talebi kabul edildi; geçici hesap kaydı silindi.')" in py
    assert "toast(out.message);currentGame=null;await load()" in js


def test_removed_log_button_does_not_break_settings():
    from pathlib import Path
    js=Path('static/app.js').read_text()
    assert "logsRefresh').addEventListener" not in js
    assert "saveTarget').addEventListener" in js
    assert "if(err.status===401)" in js
    assert "if(!account)throw Error" in js


def test_seven_hundred_fifty_reward():
    from app import award_matches_target
    assert award_matches_target('750 TL', '750')
    assert not award_matches_target('1750 TL', '750')
    assert not award_matches_target('500 TL', '750')


def test_exact_tl_targets():
    from app import TARGETS, award_matches_target
    for target in TARGETS:
        for amount in TARGETS:
            assert award_matches_target(f'{amount} TL', target) == (amount == target)
    for label in ('750', '750 TL', '750,00 TL', '₺750', 'Yakıt 750TL', '750 TL yakıt'):
        assert award_matches_target(label, '750'), label
    for label in ('1.750 TL', '1750 TL', '750,50 TL', '7500 TL', '750 puan',
                  '750 TL alışverişe 50 TL', '750 TL + 100 TL', '750 USD', '750 TLX'):
        assert not award_matches_target(label, '750'), label
    assert award_matches_target('1.000,00 TL', '1000')
    assert not award_matches_target('750 TL', '50')


def test_provider_status_and_ids():
    from app import provider_won, classify_awards, valid_award_id
    for value in (False, None, 'false', '0', 'no', 0, ''):
        assert not provider_won(value)
    target = {'name': '750 TL', 'won': True, 'id': 'ok'}
    other = {'name': '1.750 TL', 'won': True, 'id': 'other'}
    items = [target, other, dict(target, won='false', id='bad')]
    assert classify_awards(items, '750') == ([target], [other])
    assert valid_award_id(items, 'ok')
    assert not valid_award_id(items + [target], 'ok')
    assert not valid_award_id([dict(target, id=' ')], ' ')


def test_game_and_claim_consistency(monkeypatch):
    import asyncio
    import app as panel
    import pytest
    account = dict(phone='5551234567', target='750', customer_id='c', device_id='d', access_token='fake')
    monkeypatch.setattr(panel, 'save', lambda _: None)
    monkeypatch.setattr(panel, 'get_account', lambda phone: account)
    monkeypatch.setattr(panel, 'require_session', lambda *args: None)
    monkeypatch.setattr(panel, 'ensure_api', lambda: None)
    monkeypatch.setattr(panel, 'last_claim', {})
    async def mock_status(path, *args):
        assert path.endswith('/GetGamification')
        return {'awardList': [
            {'id': 'a', 'name': '750 TL', 'isWon': 'false'},
            {'id': 'b', 'name': '1.750 TL', 'isWon': True},
            {'id': 'c', 'name': '750 TL', 'isWon': True},
            {'id': 'c', 'name': '750 TL', 'isWon': True},
            {'id': ' ', 'name': '750 TL', 'isWon': True},
        ]}
    monkeypatch.setattr(panel, 'shell_post', mock_status)
    data = asyncio.run(panel.game(panel.PhoneIn(phone=account['phone']), None))
    assert data['target'] == '750'
    assert not any(a['matches'] and a['won'] and a['valid_id'] for a in data['awards'])
    for award_id in ('a', 'b', 'c', ' '):
        with pytest.raises(panel.HTTPException) as error:
            asyncio.run(panel.claim(panel.ClaimIn(phone=account['phone'], target='750', award_id=award_id), None))
        assert error.value.status_code == 400
    with pytest.raises(panel.HTTPException) as error:
        asyncio.run(panel.claim(panel.ClaimIn(phone=account['phone'], target='50', award_id='a'), None))
    assert error.value.status_code == 409


def test_tracking_countdown(monkeypatch):
    import asyncio
    import app as panel
    phone = '5551234567'
    account = dict(target='750', interval_seconds=10, max_checks=2)
    monkeypatch.setattr(panel, 'save', lambda _: None)
    monkeypatch.setattr(panel, 'get_account', lambda _: account)
    monkeypatch.setattr(panel, 'now', lambda: 100)
    replies = iter([None, {'awards': []}, {'awards': []}])
    waits = []

    async def fetch(_):
        result = next(replies)
        if result is None:
            raise panel.HTTPException(429, headers={'Retry-After': '150'})
        return result

    async def sleep(delay):
        waits.append((delay, panel.progress[phone].copy()))

    monkeypatch.setattr(panel, 'fetch_game', fetch)
    monkeypatch.setattr(panel.asyncio, 'sleep', sleep)
    asyncio.run(panel.monitor(phone))
    assert waits == [(150, dict(checked=0, next_at=250, limited=True)),
                     (10, dict(checked=1, next_at=110, limited=False))]
    assert phone not in panel.progress


def test_stop_on_won_or_exhausted_and_reuse_result(monkeypatch):
    import asyncio
    import pytest
    import app as panel
    phone = '5551234567'
    data = panel.PhoneIn(phone=phone)
    monkeypatch.setattr(panel, 'require_session', lambda *args: None)
    monkeypatch.setattr(panel, 'ensure_api', lambda: None)
    for response in [
        dict(message='Tüm haklar kullanıldı (SA75)', remaining=1, awards=[]),
        dict(remaining=0, awards=[]),
        dict(remaining=1, awards=[dict(id='x', name='500 TL', won=True)]),
        dict(remaining=1, awards=[dict(id='x', name='750 TL', won=True)]),
    ]:
        account = dict(target='750', max_checks=100, phone=phone)
        calls = []
        async def fetch(_):
            calls.append(1)
            return response
        async def no_sleep(_):
            raise AssertionError('unexpected next poll')
        monkeypatch.setattr(panel.asyncio, 'sleep', no_sleep)
        monkeypatch.setattr(panel, 'fetch_game', fetch)
        monkeypatch.setattr(panel, 'get_account', lambda _: account.copy())
        monkeypatch.setattr(panel, 'save', account.update)
        asyncio.run(panel.monitor(phone))
        result = asyncio.run(panel.game(data, None))
        assert result['stop_reason']
        if response['awards']:
            assert result['awards'][0]['name'] == response['awards'][0]['name']
        with pytest.raises(panel.HTTPException) as exc:
            asyncio.run(panel.start(data, None))
        assert exc.value.status_code == 409
        assert len(calls) == 1


def test_rights_are_separate_from_awards():
    from app import game_view, play_flag, stop_reason
    assert play_flag('false') is False and play_flag('0') is False
    assert play_flag(True) is True and play_flag(None) is None
    assert stop_reason(dict(play_status=False, remaining=1, awards=[]))
    game = dict(message='Haklarınız bitti (SA75)', remaining=1, play_status=False,
                awards=[dict(id='x', name='750 TL', won=False)])
    view = game_view(dict(target='750', last_game=game))
    assert 'çelişiyor' in view['rights_notice']
    assert view['remaining'] == 1 and 'Kazanım yok' in view['target_status']
    game['awards'] = []
    assert 'listede yok' in game_view(dict(target='750', last_game=game))['target_status']


def test_non_target_never_triggers_claim_or_another_check(monkeypatch):
    import asyncio
    import pytest
    import app as panel
    phone = '5551234567'
    account = dict(phone=phone, target='750', last_game=dict(remaining=1, awards=[]))
    calls = []
    async def status(path, *args):
        assert path.endswith('/GetGamification')
        calls.append(path)
        return dict(totalRemainingPlayCount=0, playStatus='false',
                    awardList=[dict(id='small', name='50 TL', isWon=True),
                               dict(id='large', name='750 TL', isWon=False)])
    account.update(customer_id='test', device_id='example', access_token='mock')
    monkeypatch.setattr(panel, 'shell_post', status)
    monkeypatch.setattr(panel, 'require_session', lambda *args: None)
    monkeypatch.setattr(panel, 'ensure_api', lambda: None)
    monkeypatch.setattr(panel, 'get_account', lambda _: account.copy())
    monkeypatch.setattr(panel, 'save', account.update)
    asyncio.run(panel.monitor(phone))
    game = asyncio.run(panel.game(panel.PhoneIn(phone=phone), None))
    assert game['previous_remaining'] == 1 and game['remaining'] == 0
    assert 'Hedef dışı' in game['target_status'] and game['play_status'] is False
    for award_id in ('small', 'large'):
        with pytest.raises(panel.HTTPException) as exc:
            asyncio.run(panel.claim(panel.ClaimIn(phone=phone, target='750', award_id=award_id), None))
        assert exc.value.status_code == 400
    assert len(calls) == 1
