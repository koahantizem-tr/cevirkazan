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
