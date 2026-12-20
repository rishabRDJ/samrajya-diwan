import os

_TEST_ENV = {
    "APP_ENV": "test",
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_NAME": "diwan",
    "DB_USER": "diwan",
    "DB_PASSWORD": "diwan",
    "MONGO_URI": "mongodb://localhost:27017/diwan",
    "REDIS_URL": "redis://localhost:6379",
    "DWARPAL_API_URL": "http://localhost:3001",
    "SYSTEM_API_KEY": "test-token",
    "DARBAR_APP_URL": "http://localhost:3000",
    "CORS_ORIGINS": "http://localhost:3000",
    "FYERS_APP_ID": "test-fyers",
}

for key, value in _TEST_ENV.items():
    os.environ.setdefault(key, value)
