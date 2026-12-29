"""CevirKazan web dashboard, designed for Render's free web service.

This is an independent adaptation of an Android APK. The third-party API is
unofficial/unverified: opt in with SHELL_API_ENABLED=true only if permitted.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from collections import deque
from pathlib import Path

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field

try:
    import psycopg
except ImportError:
    psycopg = None

APP_SECRET = os.getenv('APP_SECRET', '')
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', '')
if len(APP_SECRET) < 24 or len(ADMIN_PASSWORD) < 12:
    raise RuntimeError('APP_SECRET (>=24 chars) and ADMIN_PASSWORD (>=12 chars) are required')
API_ENABLED = os.getenv('SHELL_API_ENABLED', 'false').lower() == 'true'
DATABASE_URL = os.getenv('DATABASE_URL', '')
SQLITE_PATH = os.getenv('SQLITE_PATH', '/tmp/cevirkazan.db')
BASE = 'https://shellmobileapi.extra360connect.com'
COUNTRY_ID = 'eb09e594-b301-ec11-a85d-000d3a229408'
serializer = URLSafeTimedSerializer(APP_SECRET, salt='ck-session-v1')
cipher = Fernet(base64.urlsafe_b64encode(hashlib.sha256(APP_SECRET.encode()).digest()))
app = FastAPI(title='ÇevirKazan Web', docs_url=None, redoc_url=None)
pending = {}   # temporary OTP values, intentionally lost on service restart
workers = {}   # polling tasks are non-persistent on free Render
progress = {}
querying = set()
activity = deque(maxlen=150)
login_attempts = {}
last_claim = {}
ACCOUNT_TTL_SECONDS = 15 * 60  # Temporary encrypted storage; no external database required.


def now():
    return int(time.time())


def log(message):
    # Never log secrets, access tokens, SMS values, full API bodies or phone numbers.
    activity.appendleft({'time': time.strftime('%H:%M:%S', time.localtime()), 'message': message})


def connect():
    if DATABASE_URL:
        if psycopg is None:
            raise RuntimeError('psycopg is needed for DATABASE_URL')
        return psycopg.connect(DATABASE_URL, connect_timeout=8)
    return sqlite3.connect(SQLITE_PATH, timeout=10)


def initialize_db():
    db = connect()
    try:
        cur = db.cursor()
        cur.execute('CREATE TABLE IF NOT EXISTS accounts (phone TEXT PRIMARY KEY, data TEXT NOT NULL)')
        cur.close()
        db.commit()
    finally:
        db.close()


def query(sql, args=(), fetch=False):
    db = connect()
    try:
        if DATABASE_URL:
            sql = sql.replace('?', '%s')
        cur = db.cursor()
        cur.execute(sql, args)
        rows = cur.fetchall() if fetch else None
        cur.close()
        db.commit()
        return rows
    finally:
        db.close()


def save(account):
    phone = account['phone']
    account.setdefault('expires_at', now() + ACCOUNT_TTL_SECONDS)
    ciphertext = cipher.encrypt(json.dumps(account, ensure_ascii=False).encode()).decode()
    query('INSERT INTO accounts (phone,data) VALUES (?,?) ON CONFLICT(phone) DO UPDATE SET data=excluded.data', (phone, ciphertext))


def get_account(phone):
    rows = query('SELECT data FROM accounts WHERE phone=?', (phone,), True)
    if not rows:
        raise HTTPException(404, 'Hesap bulunamadı')
    try:
        account = json.loads(cipher.decrypt(rows[0][0].encode()).decode())
    except Exception:
        raise HTTPException(409, 'Oturum anahtarı değişti; kayıt çözülemiyor')
    # Older records receive a short lifetime when first accessed.
    if not account.get('expires_at'):
        account['expires_at'] = now() + ACCOUNT_TTL_SECONDS
        save(account)
    if int(account['expires_at']) <= now():
        query('DELETE FROM accounts WHERE phone=?', (phone,))
        raise HTTPException(410, '15 dakikalık oturum süresi doldu. Hesap silindi.')
    return account


def normalize_phone(value):
    phone = re.sub(r'[^0-9]', '', str(value))
    if phone.startswith('90') and len(phone) == 12:
        phone = phone[2:]
    if phone.startswith('0') and len(phone) == 11:
        phone = phone[1:]
    if not re.fullmatch(r'5\d{9}', phone):
        raise HTTPException(422, '10 haneli Türkiye cep telefonu numarası girin')
    return phone


def require_session(request, mutation=False):
    raw = request.cookies.get('ck_session', '')
    try:
        data = serializer.loads(raw, max_age=2592000)
        if not data.get('remember') and int(time.time()) - int(data.get('issued', 0)) > 43200:
            raise SignatureExpired('Oturum süresi doldu')
    except (BadSignature, SignatureExpired):
        raise HTTPException(401, 'Yönetici girişi gerekli')
    if mutation and not hmac.compare_digest(str(data.get('csrf', '')), request.headers.get('x-csrf-token', '')):
        raise HTTPException(403, 'Güvenlik doğrulaması başarısız')
    return data


def ensure_api():
    if not API_ENABLED:
        raise HTTPException(503, 'Shell API bağlantısı kapalı. Yetkili kullanım için SHELL_API_ENABLED=true ayarlayın.')


class LoginIn(BaseModel):
    password: str
    remember: bool = False


class OtpIn(BaseModel):
    phone: str
    device_id: str = Field(default='', max_length=150)


class VerifyIn(BaseModel):
    phone: str
    otp: str = Field(min_length=4, max_length=12)


class PhoneIn(BaseModel):
    phone: str


class TargetIn(BaseModel):
    phone: str
    target: str = Field(min_length=1, max_length=40)


class SettingsIn(BaseModel):
    phone: str
    target: str = Field(min_length=1, max_length=40)
    interval_seconds: int = Field(ge=10, le=3600)
    max_checks: int = Field(ge=1, le=10000)


TARGETS = ('50', '100', '250', '500', '750', '1000')
# Accept a single whole TL amount. Reject mixed amounts and conditions with numbers.
AMOUNT = re.compile(
    r'[^\d₺%]*?(?<![\w.,%+−-])'
    r'(?:(?:₺|tl)\s*(?P<prefix>1\.000|[0-9]+)(?:[,.]00)?(?!\w)'
    r'|(?P<suffix>1\.000|[0-9]+)(?:[,.]00)?\s*(?:₺|tl)(?!\w))'
    r'[^\d₺%]*'
)


def award_matches_target(name: str, target: str) -> bool:
    if target not in TARGETS:
        return False
    label = str(name).strip().casefold()
    if label == target:
        return True
    match = AMOUNT.fullmatch(label)
    if not match:
        return False
    return (match['prefix'] or match['suffix']).replace('.', '') == target


def valid_award_id(awards, award_id):
    return bool(award_id.strip()) and sum(a['id'] == award_id for a in awards) == 1


def provider_won(value):
    return str(value).strip().casefold() in ('true', '1')


class ClaimIn(BaseModel):
    target: str = Field(min_length=1, max_length=40)
    phone: str
    award_id: str = Field(min_length=1, max_length=150)


async def shell_post(path, body, access_token=''):
    headers = {
        'Accept': 'application/json', 'Accept-Language': 'tr-TR',
        'Content-Type': 'application/json; charset=UTF-8',
        'User-Agent': 'CevirKazanWeb/1.0',
        'Authorization': 'Bearer ' + access_token if access_token else 'Bearer',
    }
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(22.0, connect=8.0), follow_redirects=False) as client:
            response = await client.post(BASE + path, json=body, headers=headers)
        if response.status_code == 429:
            # Respect the provider's retry delay; do not issue requests during cooldown.
            raw_retry = response.headers.get('Retry-After', '')
            try:
                retry_after = max(30, min(3600, int(raw_retry)))
            except ValueError:
                retry_after = 120
            raise HTTPException(429, 'API hız sınırına ulaşıldı.', headers={'Retry-After': str(retry_after)})
        if response.status_code in (401, 403):
            raise HTTPException(response.status_code, 'API oturumu geçersiz veya yetkisiz')
        if response.status_code >= 400:
            raise HTTPException(502, f'API HTTP {response.status_code}')
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError('Unexpected response')
    except httpx.TimeoutException:
        raise HTTPException(504, 'Shell API zaman aşımı: sağlayıcı zamanında yanıt vermedi.')
    except httpx.ConnectError:
        raise HTTPException(502, 'Shell API sunucusuna bağlantı kurulamadı (DNS, TLS veya ağ erişimi).')
    except httpx.RequestError:
        raise HTTPException(502, 'Shell API ağ bağlantısında hata oluştu.')
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(502, 'Shell API JSON yanıtı geçersiz')
    result = data.get('result') or {}
    if str(result.get('isSuccess')).lower() != 'true':
        msg = str(result.get('errorMessage') or 'API isteği başarısız')[:160]
        raise HTTPException(400, msg)
    return ((data.get('response') or {}).get('data') or {})


async def fresh_token(account):
    out = await shell_post('/api/Token/GetToken', {
        'authValue': account['auth_value'], 'customerID': account['customer_id'],
        'deviceID': account['device_id'],
    })
    token = out.get('accessToken')
    if not token:
        raise HTTPException(502, 'API accessToken döndürmedi')
    account['access_token'] = token
    save(account)
    return token


async def fetch_game(account):
    payload = {'customerID': account['customer_id'], 'deviceID': account['device_id'], 'gamificationType': 1}
    if not account.get('access_token'):
        await fresh_token(account)
    try:
        data = await shell_post('/api/Gamification/GetGamification', payload, account['access_token'])
    except HTTPException as exc:
        if exc.status_code not in (401, 403):
            raise
        await fresh_token(account)
        data = await shell_post('/api/Gamification/GetGamification', payload, account['access_token'])
    awards = data.get('awardList') or []
    return {
        'name': str(data.get('name') or 'Oyun'),
        'play_status': play_flag(data.get('playStatus')),
        'message': str(data.get('playStatusMessage') or ''),
        'total': data.get('totalPlayCount'),
        'limit': data.get('totalPlayLimit'),
        'remaining': data.get('totalRemainingPlayCount'),
        'awards': [
            {'id': str(a.get('id') or ''), 'name': str(a.get('name') or 'Ödül'), 'won': provider_won(a.get('isWon'))}
            for a in awards if isinstance(a, dict)
        ],
    }


def classify_awards(awards, target):
    """Provider awardList is a status list, not proof of a new spin outcome."""
    won = [a for a in awards if provider_won(a.get('won'))]
    targets = [a for a in won if award_matches_target(a.get('name', ''), target)]
    ignored = [a for a in won if not award_matches_target(a.get('name', ''), target)]
    return targets, ignored


def play_flag(value):
    text = str(value).strip().lower()
    if text in ('1', 'true'):
        return True
    if text in ('0', 'false'):
        return False
    return None


def rights_notice(game):
    message = str(game.get('message') or '').casefold()
    if 'sa75' in message or 'haklarınızın tamamını kullandınız' in message:
        if str(game.get('remaining', '')).isdigit() and int(game['remaining']) > 0:
            return 'Hak sayacı ve oyun mesajı çelişiyor. Kullanılabilir hak doğrulanamadı.'
        return 'Sağlayıcı hakların bittiğini bildiriyor.'
    if str(game.get('remaining')) == '0':
        return 'Kalan oyun hakkı yok.'
    if game.get('play_status') is False:
        return 'Sağlayıcı şu anda oyuna izin vermiyor.'
    return ''


def stop_reason(game):
    notice = rights_notice(game)
    if notice:
        return notice
    if any(a.get('won') for a in game['awards']):
        return 'Kazanım kaydı bulundu. Talep durumu doğrulanmadı.'
    return ''


def game_view(account):
    game = account.get('last_game')
    if not game:
        return None
    target = account.get('target', '')
    targets, ignored = classify_awards(game['awards'], target)
    if targets:
        result = 'Hedef kazanıldı · Talep onayı ayrı'
    elif ignored:
        result = 'Hedef dışı kazanım · POMPA talep göndermedi'
    elif any(award_matches_target(a['name'], target) for a in game['awards']):
        result = 'Hedef listede · Kazanım yok'
    else:
        result = 'Hedef listede yok'
    return {**game, 'target': target, 'stop_reason': stop_reason(game),
            'target_status': result, 'rights_notice': rights_notice(game),
            'awards': [dict(a, matches=award_matches_target(a['name'], target),
                            valid_id=valid_award_id(game['awards'], a['id']))
                       for a in game['awards']]}


def remember_game(phone, account, game):
    latest = get_account(phone)
    if latest.get('expires_at') != account.get('expires_at') or latest.get('device_id') != account.get('device_id'):
        raise HTTPException(409, 'Hesap oturumu değişti')
    previous = latest.get('last_game') or {}
    latest['last_game'] = dict(game, previous_remaining=previous.get('remaining'), observed_at=now())
    save(latest)
    return game_view(latest)


async def monitor(phone):
    """Stop on a reported win or exhausted play rights."""
    log('Hedef ödül takibi başlatıldı.')
    checked = 0
    status = progress[phone] = dict(checked=0, next_at=None, limited=False)
    cooldown = 120
    try:
        while True:
            try:
                account = get_account(phone)
            except HTTPException as exc:
                if exc.status_code in (404, 410):
                    log('Oturumun süresi doldu veya hesap silindi; takip durdu.')
                    break
                raise
            target = account.get('target', '').strip()
            interval = max(10, min(3600, int(account.get('interval_seconds', 30))))
            limit = max(1, min(10000, int(account.get('max_checks', 10))))
            if checked >= limit:
                log('Sorgu sınırına ulaşıldı; takip durdu.')
                break
            try:
                status.update(next_at=None, limited=False)
                data = await fetch_game(account)
                checked += 1
                view = remember_game(phone, account, data)
                targets, ignored = classify_awards(data['awards'], target)
                if ignored:
                    descriptions = ', '.join(a['name'][:45] for a in ignored[:4])
                    log(f'Hedef dışı kazanım: {descriptions}. Talep gönderilmedi.')
                if targets:
                    descriptions = ', '.join(a['name'][:45] for a in targets[:4])
                    if any(valid_award_id(data['awards'], a['id']) for a in targets):
                        log(f'HEDEF EŞLEŞTİ: {descriptions}. Talep için onay bekleniyor.')
                    else:
                        log(f'{descriptions} kazanıldı. Ödül kimliği doğrulanamadı, talep gönderilmedi.')
                    break
                if view['stop_reason']:
                    log(f"{view['stop_reason']} Takip durdu.")
                    break
                log(f'Kontrol {checked}/{limit}: kazanım bildirilmedi.')
                cooldown = 120
            except HTTPException as exc:
                if exc.status_code == 429:
                    retry = int((exc.headers or {}).get('Retry-After', '120'))
                    cooldown = min(3600, max(retry, cooldown))
                    log(f'API 429: hız sınırı. {cooldown} saniye bekleniyor; istek gönderilmeyecek.')
                    status.update(checked=checked, next_at=now()+cooldown, limited=True)
                    await asyncio.sleep(cooldown)
                    cooldown = min(3600, cooldown * 2)
                    continue
                if exc.status_code in (401, 403):
                    log(f'Yetkilendirme hatası HTTP {exc.status_code}; takip durdu.')
                    break
                checked += 1
                log(f'Kontrol {checked}/{limit}: API HTTP {exc.status_code} hatası.')
            if checked >= limit:
                log('Sorgu sınırına ulaşıldı; takip durdu.')
                break
            status.update(checked=checked, next_at=now()+interval, limited=False)
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        log('Takip durduruldu.')
        raise
    finally:
        progress.pop(phone, None)
        workers.pop(phone, None)


@app.on_event('startup')
async def startup():
    initialize_db()
    log('Kontrol paneli hazır. Ücretsiz Render uykuya geçebilir.')


@app.on_event('shutdown')
async def shutdown():
    for task in list(workers.values()):
        task.cancel()
    if workers:
        await asyncio.gather(*workers.values(), return_exceptions=True)


@app.get('/')
async def home():
    return FileResponse(Path(__file__).parent / 'static' / 'index.html')


@app.get('/static/{name}')
async def static_asset(name: str):
    if name not in ('style.css', 'app.js', 'manifest.webmanifest'):
        raise HTTPException(404)
    return FileResponse(Path(__file__).parent / 'static' / name)


@app.get('/health')
async def health():
    return {'status': 'ok'}


@app.post('/api/login')
async def login(data: LoginIn, request: Request):
    key = (request.client.host if request.client else 'unknown')
    attempts = [t for t in login_attempts.get(key, []) if now() - t < 900]
    if len(attempts) >= 8:
        raise HTTPException(429, 'Çok fazla deneme; daha sonra tekrar deneyin')
    correct = hmac.compare_digest(hashlib.sha256(data.password.encode()).digest(), hashlib.sha256(ADMIN_PASSWORD.encode()).digest())
    if not correct:
        attempts.append(now())
        login_attempts[key] = attempts
        raise HTTPException(401, 'Hatalı yönetici şifresi')
    login_attempts.pop(key, None)
    csrf = secrets.token_urlsafe(24)
    response = JSONResponse({'ok': True, 'csrf': csrf})
    remember = bool(data.remember)
    payload = {'csrf': csrf, 'remember': remember, 'issued': now()}
    cookie_options = {'httponly': True, 'secure': os.getenv('COOKIE_SECURE', 'true').lower() == 'true', 'samesite': 'strict'}
    if remember:
        cookie_options['max_age'] = 2592000
    response.set_cookie('ck_session', serializer.dumps(payload), **cookie_options)
    return response


@app.post('/api/logout')
async def logout(request: Request):
    require_session(request, True)
    response = JSONResponse({'ok': True})
    response.delete_cookie('ck_session')
    return response


@app.get('/api/state')
async def state(request: Request):
    session = require_session(request)
    rows = query('SELECT phone FROM accounts ORDER BY phone', fetch=True)
    valid_accounts = []
    for (phone,) in rows:
        try:
            valid_accounts.append(get_account(phone))
        except HTTPException as exc:
            if exc.status_code not in (404, 410):
                raise
    return {
        'csrf': session['csrf'], 'api_enabled': API_ENABLED,
        'persistent': bool(DATABASE_URL), 'server_time': now(),
        'accounts': [{'phone': a['phone'][-4:].rjust(10, '*'), 'key': a['phone'], 'running': a['phone'] in workers, 'progress': progress.get(a['phone']), 'game': game_view(a), 'target': a.get('target', ''), 'interval_seconds': a.get('interval_seconds', 30), 'max_checks': a.get('max_checks', 10), 'expires_at': a.get('expires_at')} for a in valid_accounts],
        'logs': list(activity),
    }


@app.post('/api/otp')
async def send_otp(data: OtpIn, request: Request):
    require_session(request, True)
    ensure_api()
    phone = normalize_phone(data.phone)
    if phone in pending and now() - pending[phone]['sent'] < 60:
        raise HTTPException(429, 'SMS göndermek için 60 saniye bekleyin')
    device_id = data.device_id.strip() or str(uuid.uuid4())
    if not data.device_id.strip():
        # Web client identifies itself honestly as a Render-hosted web interface;
        # the provider can reject registrations not supported by its API.
        try:
            result = await shell_post('/api/Device/CreateOrUpdateDevice', {
            'appVersion': '1.1.0', 'customerID': '', 'deviceBrand': 'Web',
            'deviceModel': 'Render Cloud', 'deviceNotificationPermission': False,
            'deviceType': 1, 'operatingSystemVersion': 'Web', 'pushToken': '',
            'timeZoneOffSet': 'GMT+3:00', 'userDeviceLanguage': 'tr', 'deviceID': device_id,
            })
        except HTTPException as exc:
            raise HTTPException(exc.status_code, 'Cihaz kaydı başarısız: ' + str(exc.detail)) from exc
        device_id = str(result.get('deviceID') or device_id)
    try:
        response = await shell_post('/api/Login/SendLoginOTP', {
            'deviceID': device_id, 'mobilePhoneCountryID': COUNTRY_ID,
            'mobilePhoneNumber': phone, 'recaptchaV3Response': '',
        })
    except HTTPException as exc:
        raise HTTPException(exc.status_code, 'SMS isteği başarısız: ' + str(exc.detail)) from exc
    otp_data = response.get('otpData')
    if not otp_data:
        raise HTTPException(502, 'SMS yanıtı doğrulama oturumu (otpData) içermiyor. Gönderim doğrulanamadı.')
    pending[phone] = {'device_id': device_id, 'otp_data': otp_data, 'sent': now()}
    log('SMS doğrulama kodu istendi.')
    return {'ok': True, 'message': 'SMS isteği API tarafından kabul edildi. Kodun gelmesini bekleyin.'}


@app.post('/api/verify')
async def verify(data: VerifyIn, request: Request):
    require_session(request, True)
    ensure_api()
    phone = normalize_phone(data.phone)
    p = pending.get(phone)
    if not p or now() - p['sent'] > 300:
        raise HTTPException(400, 'SMS oturumu bulunamadı veya süresi doldu')
    info = await shell_post('/api/Login/Login', {
        'deviceID': p['device_id'], 'mobilePhoneCountryID': COUNTRY_ID,
        'mobilePhoneNumber': phone, 'otp': data.otp, 'otpData': p['otp_data'],
    })
    customer = info.get('customer') or {}
    customer_id = str(customer.get('id') or customer.get('customerID') or customer.get('customerId') or '')
    auth_value = str(info.get('authValue') or '')
    if not auth_value or not customer_id:
        raise HTTPException(502, 'API müşteri kimliği veya authValue döndürmedi')
    account = {'phone': phone, 'device_id': p['device_id'], 'customer_id': customer_id, 'auth_value': auth_value, 'access_token': '', 'expires_at': now() + ACCOUNT_TTL_SECONDS}
    await fresh_token(account)
    pending.pop(phone, None)
    log('Yeni hesap güvenli oturum kasasına eklendi.')
    return {'ok': True}


@app.post('/api/game')
async def game(data: PhoneIn, request: Request):
    require_session(request, True)
    ensure_api()
    phone = normalize_phone(data.phone)
    account = get_account(phone)
    cached = game_view(account)
    if cached and (cached['stop_reason'] or phone in workers):
        return cached
    if phone in workers or phone in querying:
        raise HTTPException(409, 'Sorgu devam ediyor')
    querying.add(phone)
    try:
        return remember_game(phone, account, await fetch_game(account))
    finally:
        querying.discard(phone)


@app.post('/api/claim')
async def claim(data: ClaimIn, request: Request):
    require_session(request, True)
    ensure_api()
    phone = normalize_phone(data.phone)
    if now() - last_claim.get(phone, 0) < 10:
        raise HTTPException(429, 'İki ödül talebi arasında en az 10 saniye olmalı')
    account = get_account(phone)
    if data.target != account.get("target"):
        raise HTTPException(409, "Hedef değişti. Durumu tekrar sorgulayın.")
    cached = game_view(account)
    if not cached or not any(a['matches'] and a['won'] and a['valid_id'] and a['id'] == data.award_id
                             for a in cached['awards']):
        raise HTTPException(400, 'Kayıtlı sonuçta bu hedef kazanımı doğrulanmadı')
    if phone in workers or phone in querying:
        raise HTTPException(409, 'İşlem devam ediyor')
    querying.add(phone)
    try:
        return await confirm_award(phone, account, data)
    finally:
        querying.discard(phone)


async def confirm_award(phone, account, data):
    current = await fetch_game(account)
    matched = [award for award in current['awards'] if award['id'] == data.award_id]
    if not data.award_id.strip() or len(matched) != 1:
        raise HTTPException(400, 'Ödül kimliği eksik veya benzersiz değil')
    if get_account(phone).get('target') != account.get('target'):
        raise HTTPException(409, 'Hedef değişti. Durumu tekrar sorgulayın.')
    if not award_matches_target(matched[0]['name'], account.get('target', '')):
        raise HTTPException(400, 'Bu ödül seçtiğiniz hedefle eşleşmiyor')
    if not matched[0]['won']:
        raise HTTPException(400, 'Ödül henüz kazanılmış görünmüyor')
    last_claim[phone] = now()
    result = await shell_post('/api/Gamification/ClaimGameAward', {
        'customerAwardID': data.award_id,
        'customerID': account['customer_id'], 'deviceID': account['device_id'],
    }, account['access_token'])
    if phone in workers:
        workers[phone].cancel()
    query('DELETE FROM accounts WHERE phone=?', (phone,))
    log('Ödül talebi kabul edildi; geçici hesap kaydı silindi.')
    return {'ok': True, 'message': 'Ödül talebi kabul edildi. Hesap kaydı silindi.', 'result': {'status': 'sent'}}


@app.post('/api/target')
async def set_target(data: TargetIn, request: Request):
    require_session(request, True)
    phone = normalize_phone(data.phone)
    if phone in workers:
        raise HTTPException(409, 'Hedefi değiştirmek için önce takibi durdurun')
    target = data.target.strip()
    if target not in TARGETS:
        raise HTTPException(422, 'Belirli bir hedef ödül girin')
    account = get_account(phone)
    account['target'] = target
    save(account)
    log('Hedef ödül ayarlandı.')
    return {'ok': True, 'target': target}


@app.post('/api/settings')
async def set_settings(data: SettingsIn, request: Request):
    require_session(request, True)
    phone = normalize_phone(data.phone)
    if phone in workers:
        raise HTTPException(409, 'Ayarları değiştirmek için önce takibi durdurun')
    target = data.target.strip()
    if target not in TARGETS:
        raise HTTPException(422, 'Listeden geçerli bir hedef ödül seçin')
    account = get_account(phone)
    account.update(target=target, interval_seconds=data.interval_seconds, max_checks=data.max_checks)
    save(account)
    log('Hedef ödül ve takip aralığı/kotası kaydedildi.')
    return {'ok': True, 'target': target, 'interval_seconds': data.interval_seconds, 'max_checks': data.max_checks}


@app.post('/api/start')
async def start(data: PhoneIn, request: Request):
    require_session(request, True)
    ensure_api()
    phone = normalize_phone(data.phone)
    account = get_account(phone)
    if not account.get('target', '').strip():
        raise HTTPException(422, 'Takibe başlamadan önce hedef ödülü seçin')
    if phone in querying:
        raise HTTPException(409, 'Sorgu devam ediyor')
    cached = game_view(account)
    if cached and cached['stop_reason']:
        raise HTTPException(409, cached['stop_reason'])
    if phone not in workers:
        workers[phone] = asyncio.create_task(monitor(phone))
    return {'ok': True}


@app.post('/api/stop')
async def stop(data: PhoneIn, request: Request):
    require_session(request, True)
    phone = normalize_phone(data.phone)
    if phone in workers:
        workers[phone].cancel()
    return {'ok': True}


@app.post('/api/delete')
async def delete_account(data: PhoneIn, request: Request):
    require_session(request, True)
    phone = normalize_phone(data.phone)
    if phone in workers:
        workers[phone].cancel()
    query('DELETE FROM accounts WHERE phone=?', (phone,))
    log('Hesap kasadan silindi.')
    return {'ok': True}
