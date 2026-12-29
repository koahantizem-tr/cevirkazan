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
